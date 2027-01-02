"""The one door to the network for a page that we open in a browser.

A page loads from many addresses, follows redirects and asks again later, so one look at its own address keeps nothing
out. The browser therefore knows no way out but this small proxy on this computer, and it looks no name up itself. Each
connection that anything on the page wants, whatever it is for, is held against the same rules as an address that we
fetch (`brand_crawl`), and goes to the very address that was checked: a name that leads elsewhere a moment later changes
nothing. What is not public is answered with a 403, and nothing was sent there.
"""
from __future__ import annotations

import ipaddress
import selectors
import socket
import socketserver
import threading
import time
from urllib.parse import urlsplit

from adapters.research import brand_crawl

PORTS = frozenset({80, 443})      # a page is read from the web, not from whatever else listens on a public computer
HEAD_MOST = 64 * 1024
MOST = 120 * 1024 * 1024          # the bytes that one reading may bring in: a page with a film on it goes on without end
CONNECT_S, IDLE_S = 5.0, 20.0


class Door(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """`with Door() as door:` gives a browser its only proxy, `door.url`. `door.refused` lists what it was not let to."""

    daemon_threads = True
    request_queue_size = 128

    def __init__(self, ports: frozenset[int] = PORTS):
        self.ports, self.refused, self.taken = ports, [], 0
        self._known: dict[tuple[str, int], tuple[str, ...]] = {}
        super().__init__(("127.0.0.1", 0), _Line)
        self.url = f"http://127.0.0.1:{self.server_address[1]}"

    def __enter__(self) -> Door:
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return self

    def __exit__(self, *_) -> None:
        self.shutdown()
        self.server_close()

    def reach(self, host: str, port: int) -> socket.socket:
        """A line to a public address of this name, or a `ValueError` that says why there is none."""
        if port not in self.ports:
            raise ValueError(f"port {port} is not one of the web")
        name = f"[{host}]" if ":" in host else host
        brand_crawl.validate_crawl_url(f"https://{name}:{port}/", resolve_dns=False)
        if (host, port) not in self._known:
            found = brand_crawl.public_addresses(host, port)
            self._known[host, port] = tuple(sorted(found, key=lambda one: ipaddress.ip_address(one).version))
        last: OSError = OSError("no address")
        for address in self._known[host, port]:
            try:
                return socket.create_connection((address, port), CONNECT_S)
            except OSError as no:
                last = no
        raise last

    def handle_error(self, request, client_address) -> None:
        """A browser drops lines all the time, and none of them is worth a word."""


class _Line(socketserver.BaseRequestHandler):
    server: Door

    def handle(self) -> None:
        near = self.request
        near.settimeout(IDLE_S)
        head, more = self._head(near)
        first, _, rest = head.partition(b"\r\n")
        try:
            how, where, _ = first.decode("latin-1").split(" ")
            parts = urlsplit(f"//{where}" if how == "CONNECT" else where)
            if how != "CONNECT" and parts.scheme.lower() != "http":
                raise ValueError("a proxy is asked for http, or for a tunnel")
            host, port = (parts.hostname or "").rstrip("."), parts.port or (443 if how == "CONNECT" else 80)
            far = self.server.reach(host, port)
        except (ValueError, OSError) as no:
            if isinstance(no, ValueError):
                self.server.refused.append(f"{first.decode('latin-1', 'replace')[:200]}: {no}")
            near.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            return
        with far:
            if how == "CONNECT":
                near.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if more:
                    far.sendall(more)
            else:     # one request for each line: the next one of this browser may be for somebody else
                kept = [line for line in rest.split(b"\r\n") if line and not line.lower().startswith((b"proxy-", b"connection:"))]
                path = parts._replace(scheme="", netloc="", fragment="").geturl() or "/"
                far.sendall(b"\r\n".join([f"{how} {path} HTTP/1.1".encode("latin-1"), *kept, b"Connection: close", b"", b""]) + more)
            self._through(near, far)

    @staticmethod
    def _head(near: socket.socket) -> tuple[bytes, bytes]:
        got = b""
        while b"\r\n\r\n" not in got:
            part = near.recv(8192)
            if not part or len(got) > HEAD_MOST:
                raise ConnectionError("no whole request came")
            got += part
        head, _, more = got.partition(b"\r\n\r\n")
        return head, more

    def _through(self, near: socket.socket, far: socket.socket) -> None:
        with selectors.DefaultSelector() as wait:
            wait.register(near, selectors.EVENT_READ, far)
            wait.register(far, selectors.EVENT_READ, near)
            last = time.monotonic()
            while time.monotonic() - last < IDLE_S and self.server.taken < MOST:
                for key, _ in wait.select(1.0):
                    part = key.fileobj.recv(65536)
                    if not part:
                        return
                    self.server.taken += len(part)
                    key.data.sendall(part)
                    last = time.monotonic()
