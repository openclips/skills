"""The font shelf of the kit, as the core uses it. A font is a file in a desktop form with a
record: its family and styles, its licence, the letters it covers, its source, its checksum and
its nearest font on the shelf. No output depends on a font that a machine happens to have.

A font's file is on this machine when it lies on the shelf, or in the workspace's own folder of
kept downloads, with the checksum of its record: a file with other bytes is not that font. A font
that has a record and no file is downloaded once, before a page is drawn, from the source in
its record, through the one network adapter; the request carries nothing of the user's. When
the download fails, the nearest font of the shelf is set, as the records name it, and the caller
warns with both names. No engine chooses a font.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from adapters import network
from core import data
from core.workspace import Workspace

KEPT = ".fonts"   # the workspace's folder of downloaded font files; the core writes nothing outside the workspace


def _is(path: Path, record: dict) -> bool:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest() == record["sha256"]
    except OSError:
        return False


def file(ws: Workspace, record: dict) -> Path | None:
    """The file of a font on this machine, or None when it has none with the record's checksum."""
    for path in (data.fonts_dir() / record["file"], ws.path(KEPT, record["file"])):
        if _is(path, record):
            return path
    return None


def here(ws: Workspace, names: list[str]) -> list[dict]:
    """For each font, whether its file is on this machine, with where it would come from."""
    out = []
    for name in dict.fromkeys(names):
        record = data.font(name)
        path = file(ws, record) if record else None
        out.append({"font": name, "family": (record or {}).get("family"), "here": path is not None,
                    "file": f"{data.kit_dir().name}/fonts/{record['file']}" if record else None,
                    "source": (record or {}).get("source"), "nearest": (record or {}).get("nearest")})
    return out


def fetch(ws: Workspace, record: dict) -> tuple[Path | None, str]:
    """Download a font's file from the source in its record, once, and keep it in the workspace
    when its checksum is the record's. Returns the file, or None with what went wrong."""
    try:
        blob = network.fetch(record["source"])
    except network.Failed as e:
        return None, f"it could not be downloaded ({e})"
    if hashlib.sha256(blob).hexdigest() != record["sha256"]:
        return None, "the file at its source does not have the checksum of its record, so it was not kept"
    return ws.write(ws.path(KEPT, record["file"]), blob), ""


def choose(ws: Workspace, name: str, download: bool = True) -> dict:
    """The font that is set where `name` is asked for: `name` itself when its file is here or
    can be downloaded, else the nearest font of the shelf that has a file. The answer holds the
    record that is set, its file, whether it was downloaded now, and a warning with both names
    when another font takes its place. `set` is None when no font of the chain has a file."""
    record = data.font(name)
    if record is None:   # the plan check refuses it first: a font with no record has no source and no nearest font
        return {"asked": name, "set": None, "file": None, "downloaded": False,
                "warning": f"The font {name} is not set: the font shelf has no record of it."}
    path, downloaded, why = file(ws, record), False, "its file is not on this machine"
    if path is None and download:
        path, why = fetch(ws, record)
        downloaded = path is not None
    if path is not None:
        return {"asked": name, "set": record, "file": path, "downloaded": downloaded, "warning": None}
    tried, at = [name], record
    while at.get("nearest") and at["nearest"] not in tried:   # the records name the nearest font; a circle ends
        tried.append(at["nearest"])
        at = data.font(at["nearest"])
        if at is None:
            break
        if (path := file(ws, at)) is not None:
            return {"asked": name, "set": at, "file": path, "downloaded": False,
                    "warning": f"The font {record['family']} ({name}) is not set: {why}. Its nearest font on the shelf, "
                               f"{at['family']} ({at['font']}), is set instead."}
    return {"asked": name, "set": None, "file": None, "downloaded": False,
            "warning": f"The font {record['family']} ({name}) is not set: {why}, and no font of the shelf that stands near it has a file."}


def lacks(record: dict, text: str) -> list[str]:
    """The letters of a text that a font does not cover: a browser would set them in a font of
    the machine, and say nothing."""
    runs = [(int(a, 16), int(b, 16)) for a, b in (run.split("-") for run in record["covers"])]
    return sorted({letter for letter in text if not letter.isspace() and not any(a <= ord(letter) <= b for a, b in runs)})


def face(record: dict) -> dict:
    """A font as a page loads it: its family, its file's name, its style and the weights it holds."""
    style = record["styles"][0]
    low, high = style["weight"]
    return {"family": record["family"], "file": record["file"], "style": style["style"], "low": low, "high": high}
