"""The little server that shows one film in the browser of the person who sits at this computer.

It answers on 127.0.0.1 only, and only a request that names it (`Host`) and knows the secret in the address: a
page of another site that finds the port gets nothing. It gives out files by their exact names, so there is no
folder to list and no path to climb. It writes nothing itself: what a person types, and a photo that they choose,
goes to the `Desk`.

The film is not trusted. A scene may hold any script, and it stands in the page of the person who writes notes. So
the film has a secret of its own, under which there is nothing but its files, and each of them is sent as a page
without an origin (`FILM_RULES`): its scripts have no cookie, no storage and no way into the page around them.

`answer` is the whole of it as a function of a request, so it can be tried without a port."""
from __future__ import annotations

import hmac
import json
import os
import re
import socketserver
import threading
import time
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import NamedTuple, Protocol
from urllib.parse import parse_qs, unquote, urlsplit

HERE = "127.0.0.1"
MOST_BYTES = 8_192      # the longest note: a few sentences
MOST_FILE = 32 * 1024 * 1024                                                   # the largest photo or logo
MOST = {"notes": MOST_BYTES, "change": 131_072, "file": MOST_FILE}             # what the page may send, and how much of it
KINDS = {"notes": "application/json", "change": "application/json", "file": "application/octet-stream"}   # a form of another site can send none of these
PIECE = 262_144
LOOK_S = 0.4            # how often a server looks whether it should stop
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".wasm": "application/wasm", ".css": "text/css; charset=utf-8",
         ".json": "application/json", ".ttf": "font/ttf", ".otf": "font/otf", ".woff2": "font/woff2",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
         ".svg": "image/svg+xml", ".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".webm": "video/webm",
         ".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4"}   # a browser plays H.264 out of a .mov when it is told so
# A scene may run any script, as it may when the film is drawn, but in a box: no origin, no other window, no form, and
# nothing loaded but the files of the film. `'self'` would not do: Safari knows no self of a page without an origin.
FILM_RULES = ("sandbox allow-scripts; default-src {film} data: blob: 'unsafe-inline' 'unsafe-eval'; frame-src 'none'; object-src 'none'; "
              "form-action 'none'; frame-ancestors {page}")
AS_A_PAGE = {"document", "iframe", "frame", "embed", "object"}   # what a browser says when it opens a file as a page (`Sec-Fetch-Dest`)
SAFE = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
        "Cross-Origin-Opener-Policy": "same-origin"}
# A page without an origin is a stranger to its own files, so they are open to whoever knows the secret of the film.
FILM = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "cross-origin",
        "Access-Control-Allow-Origin": "*", "Access-Control-Expose-Headers": "Content-Length, Content-Range"}


class NoPort(OSError):
    """This computer lets nothing listen on a port, not even for itself."""


class Desk(Protocol):
    """What the server shows, and who takes the notes and the changes."""

    secret: str                                                # of the page and the notes
    film_secret: str                                           # and of the film, which must not know the other one
    files: Mapping[str, Path]                                  # each file of the film, by the name under which it is asked for
    sounds: Mapping[str, Path]                                 # what the page itself plays

    def onward(self) -> str | None: ...                        # the address of the film that the person made from this one, while it is shown
    def page(self, film: str | None) -> str: ...               # the page itself, or the one for another size of the film
    def now(self) -> dict: ...                                 # what the open page asks for again and again
    def write(self, wish: dict) -> tuple[int, dict]: ...       # a note that is added, changed or taken away
    def change(self, wish: dict) -> tuple[int, dict]: ...      # what the person filled in: the film is made anew
    def take(self, blob: bytes, field: str) -> tuple[int, dict]: ...   # a photo or a logo for one of the fields


class Reply(NamedTuple):
    status: int
    headers: dict[str, str]
    body: bytes = b""
    file: tuple[Path, int, int] | None = None                  # a file, where to start in it, and how many bytes


def _say(status: int, told: dict | None = None, **headers: str) -> Reply:
    body = json.dumps(told, ensure_ascii=False).encode() if told is not None else b""
    return Reply(status, {**SAFE, "Content-Type": TYPES[".json"], "Cache-Control": "no-store", **headers}, body)


def answer(desk: Desk, port: int, method: str, target: str, headers: Mapping[str, str], body: bytes = b"") -> Reply:
    """The answer to one request. `headers` have names in small letters."""
    names = {f"{HERE}:{port}", f"localhost:{port}"}
    if headers.get("host", "").lower() not in names:   # a name of another site that was pointed at this computer
        return _say(403)
    asked = urlsplit(target)
    secret, _, name = unquote(asked.path).lstrip("/").partition("/")
    given = secret.encode("utf-8", "replace")
    if hmac.compare_digest(given, desk.film_secret.encode()):
        path = desk.files.get(name) if method in ("GET", "HEAD") else None
        if path and headers.get("sec-fetch-dest") in AS_A_PAGE and not name.endswith("/index.html"):
            path = None   # only the film itself is a page: what keeps its scripts in (`video_engine._BOX`) stands in that one
        here = [f"http://{one}" for one in sorted(names)]
        rules = FILM_RULES.format(film=" ".join(f"{one}/{desk.film_secret}/" for one in here), page=" ".join(here))
        return _file(path, headers.get("range", ""), {**FILM, "Content-Security-Policy": rules}) if path else _say(404)
    if not hmac.compare_digest(given, desk.secret.encode()):
        return _say(404)
    if "/" not in asked.path.lstrip("/"):   # the page asks for its files beside itself, so its address ends with a stroke
        return _say(308, Location=f"/{desk.secret}/")
    if method == "POST":
        return _write(desk, names, name, asked.query, headers, body)
    if method not in ("GET", "HEAD"):
        return _say(405, Allow="GET, HEAD, POST")
    if name == "" and (theirs := desk.onward()):
        return _say(303, Location=theirs)
    if name == "":
        film = (parse_qs(asked.query).get("film") or [None])[0]
        return Reply(200, {**SAFE, "Content-Type": TYPES[".html"], "Cache-Control": "no-store",
                           "Content-Security-Policy": "frame-ancestors 'none'"}, desk.page(film).encode())
    if name == "notes":
        return _say(200, desk.now())
    path = desk.sounds.get(name)
    return _file(path, headers.get("range", ""), SAFE) if path else _say(404)


def _write(desk: Desk, names: set[str], name: str, query: str, headers: Mapping[str, str], body: bytes) -> Reply:
    if name not in MOST:
        return _say(404)
    origin = headers.get("origin")
    if origin is not None and origin not in {f"http://{one}" for one in names}:
        return _say(403)
    if headers.get("content-type", "").partition(";")[0].strip().lower() != KINDS[name]:
        return _say(415)
    if len(body) > MOST[name]:
        return _say(413, {"why": "This note is too long. Make it shorter." if name == "notes" else
                          f"This file is larger than {MOST_FILE // 1_048_576} MB. Save it smaller and choose it again." if name == "file" else "This is too much at once. Change fewer things."})
    if name == "file":
        return _say(*desk.take(body, (parse_qs(query).get("field") or [""])[0]))
    try:
        wish = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        wish = None
    if not isinstance(wish, dict):
        return _say(400)
    return _say(*(desk.change if name == "change" else desk.write)(wish))


def most(desk: Desk, target: str) -> int:
    """How much of a request is read before anything is known of it. Only who has the secret of the page may send more than a note."""
    secret, _, name = unquote(urlsplit(target).path).lstrip("/").partition("/")
    return MOST.get(name, MOST_BYTES) if hmac.compare_digest(secret.encode("utf-8", "replace"), desk.secret.encode()) else MOST_BYTES


def _file(path: Path, wanted: str, rules: dict[str, str]) -> Reply:
    """A file, or the part of it that a player asks for. Without parts no browser can jump in a video."""
    try:
        size = path.stat().st_size
    except OSError:
        return _say(404)
    headers = {**rules, "Content-Type": TYPES.get(path.suffix.lower(), "application/octet-stream"), "Accept-Ranges": "bytes",
               "Cache-Control": "private, max-age=600"}
    part = re.fullmatch(r"bytes=(\d{0,15})-(\d{0,15})", wanted.strip())
    if not part or not (part[1] or part[2]):
        return Reply(200, headers, file=(path, 0, size))
    first = int(part[1]) if part[1] else max(0, size - int(part[2]))
    last = min(size - 1, int(part[2])) if part[1] and part[2] else size - 1
    if first >= size or last < first:
        return Reply(416, {**headers, "Content-Range": f"bytes */{size}"})
    return Reply(206, {**headers, "Content-Range": f"bytes {first}-{last}/{size}"}, file=(path, first, last - first + 1))


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"   # there it would let two servers share one port
    request_queue_size = 64                 # a browser asks for all clips and fonts of a film at once, and five may wait otherwise

    def __init__(self, port: int, desk: Desk):
        super().__init__((HERE, port), _Request)
        self.desk, self.asked = desk, time.monotonic()

    def server_bind(self) -> None:
        """Without the look for this computer's name, which can ask the network and wait for it."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def handle_error(self, request, client_address) -> None:
        """A browser that goes away in the middle of a file is no fault."""


class _Request(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    server: _Server

    def version_string(self) -> str:
        return "OpenClips"

    def log_message(self, *_) -> None:
        """The address holds the secret, so no request is written down."""

    def _do(self) -> None:
        self.server.asked = time.monotonic()
        headers = {name.lower(): value for name, value in self.headers.items()}
        body, told, limit = b"", headers.get("content-length", ""), most(self.server.desk, self.path)
        if self.command == "POST":
            if not told.isdigit():
                return self._send(_say(411), close=True)
            body = self.rfile.read(min(int(told), limit + 1))
        elif told not in ("", "0"):
            self.close_connection = True   # a body that nobody reads must not pass for the next request
        try:
            reply = answer(self.server.desk, self.server.server_address[1], self.command, self.path, headers, body)
        except Exception:   # what went wrong is not for a stranger on this computer
            reply = _say(500, {"why": "Something went wrong here. Ask your agent to open the preview again."})
        self._send(reply, close=len(body) > limit)

    do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_OPTIONS = do_PATCH = _do

    def _send(self, reply: Reply, *, close: bool = False) -> None:
        length = reply.file[2] if reply.file else len(reply.body)
        self.send_response(reply.status)
        for name, value in {**reply.headers, "Content-Length": str(length), **({"Connection": "close"} if close else {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command == "HEAD":
            return
        if not reply.file:
            self.wfile.write(reply.body)
            return
        path, first, left = reply.file
        with path.open("rb") as held:
            held.seek(first)
            while left > 0 and (piece := held.read(min(PIECE, left))):
                self.wfile.write(piece)
                left -= len(piece)
        if left:   # the file is shorter than it was: the browser must not wait for the rest
            self.close_connection = True


def serve(desk: Desk, *, port: int, ready: Callable[[int], None], stop: Callable[[], bool], quiet_s: float, most_s: float) -> None:
    """Show the film until `stop` says so, until nobody has asked for anything for `quiet_s`, or for `most_s` at
    most. `port` is the one to take if it is free, so that a page that is open already goes on, and `ready` hears
    which one it is before anything is answered there."""
    server = None
    until = time.monotonic() + (3.0 if port else 0.0)
    while server is None:
        try:
            server = _Server(port, desk)
        except OSError as no:
            if port and time.monotonic() < until:   # the server before this one is still going away
                time.sleep(0.1)
            elif port:
                port = 0
            else:
                raise NoPort(str(no)) from None
    began, thread = time.monotonic(), threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    try:
        ready(server.server_address[1])
        thread.start()
        while not stop() and time.monotonic() - server.asked < quiet_s and time.monotonic() - began < most_s:
            time.sleep(LOOK_S)
    finally:
        if thread.is_alive():
            server.shutdown()
        server.server_close()
