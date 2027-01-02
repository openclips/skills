"""The files of a Starter Film that are too large to ship with the package. Each is fetched once from the public address
in the film's record, checked against its checksum and kept, and after that the film works without a network.

A transfer that breaks off, or that takes longer than one call may last, goes on where it stopped."""
from __future__ import annotations

import hashlib
import time
from pathlib import Path
from urllib.parse import urljoin

from adapters import env, network

PIECE = 1_000_000      # bytes asked for at a time, so that a call can stop between two pieces
LEAST = 60_000         # and on a slow line
STEP_S = 8.0           # the longest that one piece may take, all of it
TRIES = 3
MOVES = 3              # how often an address may point to another one


class NotHere(RuntimeError):
    """The file could not be fetched, or what came is not the file of the record. The text says why."""


def home() -> Path:
    return env.default_data_dir() / "films"


def _place(sha256: str, name: str) -> Path:
    return home() / f"{sha256}{Path(name).suffix.lower()}"


def _is(path: Path, sha256: str) -> bool:
    try:
        with path.open("rb") as whole:
            return hashlib.file_digest(whole, "sha256").hexdigest() == sha256
    except OSError:
        return False


def kept(sha256: str, name: str) -> Path | None:
    """The file with this checksum, when an earlier call fetched it and it is still whole."""
    path = _place(sha256, name)
    return path if _is(path, sha256) else None


def missing(size: int, sha256: str, name: str) -> int:
    """How many bytes of a file are still to come."""
    if _place(sha256, name).is_file():
        return 0
    try:
        return max(0, size - _place(sha256, name).with_suffix(".part").stat().st_size)
    except OSError:
        return size


def _piece(url: str, first: int, last: int, within: float) -> tuple[int, bytes]:
    """Some bytes of a file. An address that moved is followed here, and each new one has to be a public one too."""
    for _ in range(MOVES + 1):
        network.validate_url(url)
        status, told, body = network.request("GET", url, headers={"Range": f"bytes={first}-{last}", "User-Agent": "OpenClips/films"},
                                             timeout=within, within=within, follow_redirects=False)
        moved = next((v for k, v in told.items() if k.lower() == "location"), None) if status in (301, 302, 303, 307, 308) else None
        if not moved:
            return status, body
        url = urljoin(url, moved)
    raise OSError("the address moves too often")


def fetch(url: str, size: int, sha256: str, name: str, until: float) -> Path | None:
    """The file, or None when `until` (on the clock of `time.monotonic`) came first and the next call goes on."""
    if (path := kept(sha256, name)):
        return path
    path = _place(sha256, name)
    part, failed, piece = path.with_suffix(".part"), 0, PIECE
    part.parent.mkdir(parents=True, exist_ok=True)
    try:
        part.touch()
        while (have := part.stat().st_size) < size:
            left = until - time.monotonic()
            if left <= 0:
                return None
            try:
                status, body = _piece(url, have, min(size, have + piece) - 1, max(1.0, min(STEP_S, left)))
                why = "" if status in (200, 206) and body else f"HTTP {status}, {len(body)} bytes"
            except (*network.TRANSIENT, OSError) as no:
                why = f"{type(no).__name__}: {no}"
                piece = max(LEAST, piece // 4)       # what did not come in time comes in smaller pieces
            if why:
                failed += 1
                if failed >= TRIES:
                    raise NotHere(why[:300])
                time.sleep(failed)
                continue
            failed = 0
            with part.open("r+b") as out:     # two calls at once write the same bytes in the same place
                out.seek(have if status == 206 else 0)
                out.write(body)
        if not _is(part, sha256):
            part.unlink()
            raise NotHere("the file at this address is not the one that the film's record names")
        part.replace(path)
    except FileNotFoundError:     # another call had all of it first, and put it in its place
        return kept(sha256, name)
    return path
