"""A photo as a phone saves it, in a plan. An iPhone writes HEIC, which no browser, engine or model opens: the plan
goes on with a JPEG copy beside it, and the person's own file stays as it is."""
from __future__ import annotations

import hashlib
from pathlib import PurePosixPath

from adapters import personal
from core.answer import Refused, fault
from core.workspace import Workspace


def opened(ws: Workspace, plan: object) -> tuple[object, list[str]]:
    """The plan with each HEIC photo of the Account's folder in its place as a JPEG, and what to tell the person."""
    said: list[str] = []

    def through(value: object, where: str) -> object:
        if isinstance(value, dict):
            return {k: through(v, f"{where}.{k}" if where else str(k)) for k, v in value.items()}
        if isinstance(value, list):
            return [through(v, f"{where}[{i}]") for i, v in enumerate(value)]
        if not isinstance(value, str) or PurePosixPath(value.strip()).suffix.lower() not in personal.HEIC_ENDINGS:
            return value
        return _as_jpeg(ws, value.strip(), where, said) or value

    return through(plan, ""), list(dict.fromkeys(said))


def _as_jpeg(ws: Workspace, name: str, where: str, said: list[str]) -> str | None:
    try:
        photo = ws.path(name)
    except ValueError:
        return None   # outside the Account: the check of the plan says so
    if not photo.is_file():
        return None
    blob = photo.read_bytes()
    copy = photo.with_name(f"{photo.stem}-heic-{hashlib.sha256(blob).hexdigest()[:8]}.jpg")   # another photo under the name is another copy
    if not copy.is_file():
        try:
            ws.write(copy, personal.from_heic(blob))
        except personal.Unreadable as err:
            raise Refused(fault("file", where, "a photo is a JPEG, PNG, WebP or HEIC that can be opened", name,
                                f"{err}. Save it as a JPEG and name that file.")) from None
    said.append(f"`{name}` is a HEIC photo, which no film or model takes. The plan uses a JPEG copy of it: `{ws.rel(copy)}`.")
    return ws.rel(copy)
