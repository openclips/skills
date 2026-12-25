"""The one network adapter of the core: HTTP exchange boundary, retry/download helpers, and safe
HTTPS fetching with strict SSRF protection (blocking loopback, link-local, RFC1918 private, and
internal metadata hosts).

Every HTTP socket opened by `adapters/` goes through `request` here, so tests that replace
`adapters.network.request` seal every adapter and provider at once. A call that starts paid work
is sent once and never retried blindly; reads and polls may use `retry`.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import mimetypes
import socket
import ssl
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import quote, urlparse, urlsplit, urlunsplit

FINAL_URL = "x-final-url"   # added to every response's headers: the address after any redirects
# Faults of the line, not of the request: a refused or dropped connection, a time-out, a body that broke off.
TRANSIENT = (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException)

FETCH_S = 15   # one call answers within 30 seconds, and a font is fetched inside a call
BLOCKED_HOSTS = frozenset({"localhost", "localhost.localdomain", "metadata.google.internal", "metadata"})
BLOCKED_SUFFIXES = (".local", ".internal", ".localhost", ".arpa")

# Explicit MIME types expected by upstream APIs.
MEDIA = {
    ".wav": "audio/x-wav",
    ".mp3": "audio/mpeg",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".mp4": "video/mp4",
}


class HttpError(RuntimeError):
    """A response outside 2xx. `body` is the first part of what the service said."""

    def __init__(self, status: int, url: str, body: str):
        super().__init__(f"HTTP {status} from {url.split('?')[0]}: {body[:400]}")
        self.status = status
        self.body = body


class Failed(Exception):
    """The file did not arrive: the network is closed, the address is gone, or the line broke."""


class UnsafeURL(Failed):
    """The URL is not a safe public HTTPS address (blocked for SSRF protection)."""


def wire_url(url: str) -> str:
    """An address as it goes over the line: letters such as ü and ć in its path and its name are written in signs that every
    server reads. One that is written so already stays as it is."""
    parts = urlsplit(url.strip())
    host = ".".join("xn--" + label.encode("punycode").decode() if not label.isascii() else label
                    for label in unicodedata.normalize("NFC", parts.hostname or "").lower().replace("\u3002", ".").split("."))
    user, at, _ = parts.netloc.rpartition("@")
    place = f"{user}{at}{f'[{host}]' if ':' in host else host}{f':{parts.port}' if parts.port else ''}"
    keep = "/%:@!$&'()*+,;=~-._"
    return urlunsplit((parts.scheme, place, quote(parts.path, safe=keep), quote(parts.query, safe=keep + "?[]{}|"), quote(parts.fragment, safe=keep + "?")))


def readable_host(host: str) -> str:
    """The name of a server as people write it."""
    def label(text: str) -> str:
        try:
            return text[4:].encode().decode("punycode") if text.startswith("xn--") else text
        except UnicodeError:
            return text
    return ".".join(map(label, host.split(".")))


class _Deadline:
    """One time limit for a whole answer. A limit for each read is none for a server that sends a byte now and then."""

    def __init__(self, within: float):
        self.lines: list[socket.socket] = []
        self.over = False
        self._clock = threading.Timer(within, self._end)
        self._clock.daemon = True

    def _end(self) -> None:
        self.over = True
        for line in self.lines:
            try:
                line.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def __enter__(self) -> _Deadline:
        self._clock.start()
        return self

    def __exit__(self, kind, error, _trace) -> None:
        self._clock.cancel()
        if self.over:   # what broke off is no answer, also when it looks like one
            raise TimeoutError("the server did not finish its answer in time") from error


def _connect_to(addresses: tuple[str, ...], deadline: _Deadline | None = None) -> list:
    """Handlers that open a connection to one of these addresses, whatever the name says by then: a name that was checked
    can lead somewhere else a moment later. The certificate is still checked against the name."""
    def reach(self) -> None:
        last: OSError = OSError("no address was given")
        for address in addresses:
            try:
                self.sock = socket.create_connection((address, self.port), self.timeout)
                break
            except OSError as no:
                last = no
        else:
            raise last
        if deadline:
            deadline.lines.append(self.sock)
        if isinstance(self, http.client.HTTPSConnection):
            self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host, do_handshake_on_connect=False)
            if deadline:
                deadline.lines.append(self.sock)
            self.sock.do_handshake()

    plain = type("Plain", (http.client.HTTPConnection,), {"connect": reach})
    safe = type("Safe", (http.client.HTTPSConnection,), {"connect": reach})

    class Http(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(plain, req)

    class Https(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(safe, req, context=ssl.create_default_context())
    return [Http(), Https()]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prevent urllib from automatically following HTTP redirects (returns 3xx to the caller)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read_stream(resp, *, chunk_bytes: int = 65536, max_bytes: int | None = None) -> bytes:
    """Read an HTTP response body in fixed chunks so large media transfers avoid single-call buffer stalls.
    When `max_bytes` is set, stop reading once at most `max_bytes` bytes have been buffered."""
    chunks: list[bytes] = []
    remaining = max_bytes if (max_bytes is not None and max_bytes >= 0) else None
    while True:
        if remaining is not None and remaining <= 0:
            break
        to_read = min(chunk_bytes, remaining) if remaining is not None else chunk_bytes
        chunk = resp.read(to_read)
        if not chunk:
            break
        chunks.append(chunk)
        if remaining is not None:
            remaining -= len(chunk)
    return b"".join(chunks)


def request(
    method: str,
    url: str,
    *,
    headers: dict | None = None,
    data: bytes | None = None,
    timeout: int = 180,
    follow_redirects: bool = True,
    max_bytes: int | None = None,
    addresses: tuple[str, ...] = (),
    within: float | None = None,
) -> tuple[int, dict, bytes]:
    """One HTTP exchange -> (status, headers, body). A non-2xx status is returned, not raised. With `addresses` the
    connection goes to one of those and not to what the name means now. A proxy of this computer looks names up itself.
    `within` is the time for the whole answer, where `timeout` is the one for each step of it."""
    if within is not None:
        with _Deadline(within) as deadline:
            return _exchange(method, url, headers, data, min(timeout, within), follow_redirects, max_bytes, addresses, deadline)
    return _exchange(method, url, headers, data, timeout, follow_redirects, max_bytes, addresses, None)


def _exchange(method: str, url: str, headers: dict | None, data: bytes | None, timeout: float, follow_redirects: bool, max_bytes: int | None,
              addresses: tuple[str, ...], deadline: _Deadline | None) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    more = [_NoRedirectHandler()] * (not follow_redirects) + (_connect_to(addresses, deadline) if addresses and not urllib.request.getproxies().get(urlparse(url).scheme.lower()) else [])
    opener = urllib.request.build_opener(*more).open if more else urllib.request.urlopen
    try:
        with opener(req, timeout=timeout) as r:
            return r.status, {**dict(r.headers), FINAL_URL: r.geturl()}, _read_stream(r, max_bytes=max_bytes)
    except urllib.error.HTTPError as e:
        return e.code, {**dict(e.headers or {}), FINAL_URL: e.geturl() or url}, _read_stream(e, max_bytes=max_bytes)


def call(
    method: str,
    url: str,
    *,
    headers: dict | None = None,
    payload=None,
    data: bytes | None = None,
    timeout: int = 180,
) -> dict:
    """One JSON exchange -> the decoded body. Raises HttpError outside 2xx."""
    hdrs = {"Accept": "application/json", **(headers or {})}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode()
        hdrs.setdefault("Content-Type", "application/json")
    status, _, body = request(method, url, headers=hdrs, data=data, timeout=timeout)
    if not 200 <= status < 300:
        raise HttpError(status, url, body.decode(errors="replace"))
    return json.loads(body) if body.strip() else {}


def retry(fn, *, attempts: int = 3, backoff_s: float = 4.0):
    """Run `fn`, trying again after a 5xx, a 429 or a fault of the line. Never wrap a paid submit in this."""
    for i in range(attempts):
        try:
            return fn()
        except HttpError as e:
            if (e.status < 500 and e.status != 429) or i + 1 == attempts:
                raise
        except TRANSIENT:
            if i + 1 == attempts:
                raise
        time.sleep(backoff_s * (i + 1))
    raise RuntimeError("unreachable")


def media_type(path: Path) -> str:
    return MEDIA.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def multipart(fields: dict[str, str], files: dict[str, Path | tuple[str, bytes]]) -> tuple[bytes, str]:
    """A multipart/form-data body -> (bytes, content type). A file is a path, or the name and the bytes it leaves with."""
    boundary = "----director" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    for name, given in files.items():
        path, blob = (Path(given[0]), given[1]) if isinstance(given, tuple) else (given, given.read_bytes())
        ctype = media_type(path)
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
            f'filename="{path.name}"\r\nContent-Type: {ctype}\r\n\r\n'.encode()
            + blob
            + b"\r\n"
        )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def download(
    url: str,
    dest: Path,
    *,
    headers: dict | None = None,
    tries: int = 3,
    timeout: int = 300,
) -> Path:
    """Save a finished file. The work behind it is already paid for, so a broken transfer is
    tried again and a short body is refused instead of being kept as the file."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    last = ""
    for attempt in range(tries):
        try:
            status, hdrs, body = request("GET", url, headers=headers, timeout=timeout)
        except TRANSIENT as e:
            last = f"{type(e).__name__}: {e}"
        else:
            want = int(hdrs.get("Content-Length") or 0)
            if 200 <= status < 300 and body and (not want or len(body) == want):
                dest.write_bytes(body)
                return dest
            last = f"HTTP {status}, {len(body)} of {want or '?'} bytes"
        if attempt + 1 < tries:
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"download failed after {tries} tries ({last})")


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_url(url: str, *, resolve_dns: bool = False) -> str:
    """Validate that `url` is a safe public HTTPS URL.

    Blocks non-HTTPS schemes, embedded credentials, localhost/internal hostnames, and private,
    loopback, link-local, multicast, or reserved IP addresses. When `resolve_dns=True`, also
    resolves the hostname and verifies every returned IP is public.
    """
    if not isinstance(url, str) or not url.strip():
        raise UnsafeURL("URL must be a non-empty string")
    parsed = urlparse(url)
    if parsed.scheme.lower() != "https":
        raise UnsafeURL(f"only an https address is allowed; got {url}")
    if parsed.username or parsed.password:
        raise UnsafeURL("credentials embedded in URL are forbidden")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeURL(f"URL has no host: {url}")
    if host in BLOCKED_HOSTS or any(host.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        raise UnsafeURL(f"internal or loopback host is forbidden: {host}")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if _is_forbidden_ip(ip):
            raise UnsafeURL(f"private or non-public IP address is forbidden: {host}")
    elif resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise Failed(f"DNS lookup failed for {host}: {exc}") from None
        for info in infos:
            addr = info[4][0]
            try:
                resolved_ip = ipaddress.ip_address(addr)
            except ValueError:
                continue
            if _is_forbidden_ip(resolved_ip):
                raise UnsafeURL(f"host {host} resolves to non-public IP {addr}")
    return url


def fetch(url: str, *, resolve_dns: bool = False) -> bytes:
    """The bytes at one safe public https address."""
    validate_url(url, resolve_dns=resolve_dns)
    try:
        status, _, body = request("GET", url, timeout=FETCH_S)
    except (*TRANSIENT, OSError) as e:
        raise Failed(f"{type(e).__name__}: {e}") from None
    if not 200 <= status < 300:
        raise Failed(f"HTTP {status} from {url}")
    return body
