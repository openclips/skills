"""A photo as a phone saves it, in a plan. An iPhone writes HEIC, which no browser, engine or model opens: the plan
goes on with a JPEG copy beside it, and the person's own file stays as it is."""
from __future__ import annotations

import hashlib
from pathlib import Path, PurePosixPath

import cv2
import numpy as np

from adapters import footage, personal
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


def cut(ws: Workspace, photo: Path, shape: str, focus: tuple[float, float] = (.5, .5)) -> tuple[Path, str]:
    """A photo cut to a shape such as `9:16` around its middle or a `focus`, as a JPEG beside it, and what to tell the person. The photo
    itself, and nothing to tell, when it has that shape already."""
    blob = photo.read_bytes()
    picture = cv2.imdecode(np.frombuffer(personal.in_srgb(blob), np.uint8), cv2.IMREAD_COLOR)
    if picture is None:
        return photo, ""
    high, wide = picture.shape[:2]
    a, b = (int(n) for n in shape.split(":"))
    if abs(wide / high - a / b) <= 0.01 * a / b:
        return photo, ""
    w, h = (round(high * a / b), high) if wide / high > a / b else (wide, round(wide * b / a))
    there = "" if tuple(focus) == (.5, .5) else f"-{round(focus[0] * 100)}-{round(focus[1] * 100)}"
    copy = photo.with_name(f"{photo.stem}-{a}x{b}{there}-{hashlib.sha256(blob).hexdigest()[:8]}.jpg")
    if not copy.is_file():
        x, y = (min(max(0, round(side * at - part / 2)), side - part) for side, part, at in ((wide, w, focus[0]), (high, h, focus[1])))
        ws.write(copy, cv2.imencode(".jpg", picture[y:y + h, x:x + w], [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes())
    return copy, (f"The clip starts on this photo and is {shape}, so the film uses {'a part' if there else 'the middle'} of it: `{ws.rel(copy)}`. Look at that copy. "
                  "When something important is cut off, cut the photo yourself and give that file.")


def frame(ws: Workspace, clip: Path, at: float) -> Path | None:
    """One frame of a person's own clip, as a JPEG beside it. None when it cannot be taken out."""
    copy = clip.with_name(f"{clip.stem}-at-{round(at * 1000)}-{hashlib.sha256(clip.read_bytes()).hexdigest()[:8]}.jpg")
    if not copy.is_file():
        if not (blob := footage.picture(clip, at)):
            return None
        ws.write(copy, blob)
    return copy
