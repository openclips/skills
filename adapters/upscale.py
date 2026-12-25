"""Make a picture larger with nothing in it changed: check the file before it has a price, and finish the result on this
computer. Nothing here opens a network, and nothing here is paid."""
from __future__ import annotations

import cv2
import numpy as np

from adapters import given

Unusable = given.Unusable
SHORT = {"1080p": 1080, "2k": 1440, "4k": 2160}    # the short side of each size, in pixels
ENOUGH = 0.98                                      # a file this near to the size has it
FAR = 4.0                                          # above this many times, a person is told what to expect
FEWEST = 64
OFF = 0.02                                         # how far the service's own size may lie from the one asked for, on each side
APART = 8.0                                        # of 255. All good results of the live tests lay below 7, stills below 4


def target_of(width: int, height: int, size: str) -> tuple[int, int]:
    """The new width and height: the short side as asked, the shape as it was, both even."""
    times = SHORT[size] / min(width, height)
    return tuple(max(2, round(side * times / 2) * 2) for side in (width, height))


def _larger(size: str) -> str:
    bigger = [name for name in SHORT if SHORT[name] > SHORT[size]]
    return f"Use the file as it is. When it has to be larger still, ask for {' or '.join(bigger)}." if bigger else "Use the file as it is."


def fits(facts: dict, size: str) -> dict:
    """The new width and height. A file that is too small, or large enough already, is refused here."""
    width, height = facts["width"], facts["height"]
    if min(width, height) < FEWEST:
        raise Unusable(f"the file has {width} x {height} pixels, too few to make anything of", "Give a larger copy of it.")
    if min(width, height) >= SHORT[size] * ENOUGH:
        raise Unusable(f"the file has {width} x {height} pixels already, which is as large as {size}", _larger(size))
    wide, high = target_of(width, height, size)
    if wide * high > given.MOST:
        raise Unusable(f"at {size} it would have {wide} x {high} pixels, more than this command makes", "Ask for a smaller size, or cut a part out first.")
    return {"size": size, "width": wide, "height": high}


def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The picture as it goes to the model, and what the request needs to know of it. A file that is large enough, or
    that is no picture, is refused here, before any price."""
    if given.is_clip(blob):
        raise Unusable("the file is a clip, and this command makes pictures larger", "Give a picture: JPEG, PNG, WebP or HEIC. No command here makes a clip larger.")
    if not given.is_picture(blob):
        raise Unusable("the file is not a picture that can be opened", "Give a JPEG, PNG, WebP or HEIC file.")
    photo = given.upright(blob)
    picture = given.opened(photo)
    if picture.shape[2] == 4 and (picture[:, :, 3] < 250).any():
        raise Unusable("the picture has transparent parts, and they would be lost", "Put it on a ground first, such as white.")
    facts = {"height": picture.shape[0], "width": picture.shape[1]}
    facts["target"] = fits(facts, options["size"])
    return {"blob": photo, "ending": given.ending(photo), "kind": "picture", "gives": ("png", "jpg") if blob.startswith(b"\x89PNG") else ("jpg", "png"),
            "facts": facts, "mode": options["detail"]}


def apart(original: np.ndarray, new: np.ndarray) -> float:
    """How far the new picture is from the original once it is shrunk back: the mean difference of the tile that differs
    most, from 0 to 255. Fine detail and noise are smoothed away first, because an upscaler is there to change those."""
    height, width = original.shape[:2]
    small = cv2.resize(new, (width, height), interpolation=cv2.INTER_AREA)
    blur = max(1.0, min(width, height) / 240)
    off = np.abs(cv2.GaussianBlur(small, (0, 0), blur).astype(np.float32) - cv2.GaussianBlur(original, (0, 0), blur).astype(np.float32))
    return float(cv2.resize(off.mean(axis=2), (12, 12), interpolation=cv2.INTER_AREA).max())


def said_of(before: dict, now: dict, off: float) -> tuple[list[str], list[str]]:
    """What the answer says of the new size, and what a person has to look at."""
    times, warnings = min(now["width"], now["height"]) / min(before["width"], before["height"]), []
    if times > FAR:
        warnings.append(f"It is {times:.1f} times larger. Look at small letters and faces: what was not readable before is a guess now.")
    if off > APART:
        warnings.append(f"A part of it differs from the original by {off:.0f} of 255, more than a new size explains. Compare the two before you use it.")
    return [f"It went from {before['width']} x {before['height']} to {now['width']} x {now['height']} pixels."], warnings


def finish(source: bytes, answer: bytes, options: dict, ending: str) -> dict:
    """The file that the person gets, what was `measured`, and what the answer says of it."""
    original, new = given.opened(source)[:, :, :3], given.answered(answer)[:, :, :3]
    before = {"width": original.shape[1], "height": original.shape[0]}
    width, height = target_of(before["width"], before["height"], options["size"])
    if max(abs(new.shape[1] - width) / width, abs(new.shape[0] - height) / height) > OFF:
        raise Unusable(f"the service sent {new.shape[1]} x {new.shape[0]} pixels, and {width} x {height} were asked for",
                       "Report this fault. The paid file is kept.")
    if new.shape[:2] != (height, width):
        new = cv2.resize(new, (width, height), interpolation=cv2.INTER_AREA)
    now, off = {"width": width, "height": height}, apart(original, new)
    said, warnings = said_of(before, now, off)
    how = [cv2.IMWRITE_JPEG_QUALITY, 95] if ending == "jpg" else []
    return {"blob": cv2.imencode(f".{ending}", new, how)[1].tobytes(), "ending": ending, "suffix": options["size"],
            "measured": {**now, "from": before, "apart": round(off, 1)}, "said": said, "warnings": warnings, "also": []}
