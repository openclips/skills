"""The picture beside the report of `review-an-ad`: a frame for each finding that can be seen, with its number, what the networks
cover drawn over it, and a frame around the words in question. An ad without a finding is shown from its first to its last frame."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from adapters import ad_measure, paths

HIGH, MOST = 760, 8            # how high each frame is, and how many there are
GROUND, INK, SOFT, MARK = (20, 21, 24), (244, 243, 239), (160, 162, 168), (255, 196, 61)


def _type(px: int, weight: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(paths.fonts_dir() / "inter-variable.ttf"), px)
    axes = font.get_variation_axes()
    font.set_variation_by_axes([weight if b"eight" in axis["name"] else axis["default"] for axis in axes])
    return font


def _frame(film: Path, at: float, wide: int) -> Image.Image:
    frame = ad_measure.seen_at(film, at, (wide, HIGH))
    return Image.fromarray(cv2.cvtColor(frame if frame is not None else np.zeros((HIGH, wide, 3), np.uint8), cv2.COLOR_BGR2RGB)).convert("RGBA")


def drawn(film: Path, known: dict, found: list[dict], zones: dict[str, list]) -> bytes:
    """The sheet as JPEG."""
    size, end = known["film"], known["film"]["seconds"]
    wide = max(1, round(HIGH * size["width"] / size["height"]))
    seen = [one for one in found if one["at"] is not None and (one.get("until") or one["how"] == "read" or one.get("boxes"))][:MOST]
    if seen:
        shown = [{"at": one["box_at"] if "box_at" in one else one["at"] + min(0.5 * ((one.get("until") or one["at"]) - one["at"]), 1.5), "title": f"{one['n']}. {one['area']}", "boxes": one.get("boxes") or [],
                  "zones": one["area"] == "Safe zones"} for one in seen]
    else:
        shown = [{"at": end * n / 5 if n < 5 else end - 0.1, "title": "", "boxes": [], "zones": False} for n in range(6)]
    gap, foot, columns = 28, 84, 2 if wide > HIGH and len(shown) > 1 else len(shown) if len(shown) <= 5 else -(-len(shown) // 2)
    rows = -(-len(shown) // columns)
    sheet = Image.new("RGB", (gap + columns * (wide + gap), gap + rows * (HIGH + foot)), GROUND)
    pen = ImageDraw.Draw(sheet)
    for n, one in enumerate(shown):
        left, top = gap + n % columns * (wide + gap), gap + n // columns * (HIGH + foot)
        frame = _frame(film, one["at"], wide)
        if one["zones"]:
            over = Image.new("RGBA", frame.size, (0, 0, 0, 0))
            for boxes in list(zones.values()):
                for a, b, c, d in boxes:
                    ImageDraw.Draw(over).rectangle((a * wide, b * HIGH, c * wide, d * HIGH), fill=(20, 21, 24, 120))
            frame = Image.alpha_composite(frame, over)
        for a, b, c, d in one["boxes"]:
            ImageDraw.Draw(frame).rounded_rectangle((a * wide - 8, b * HIGH - 8, c * wide + 8, d * HIGH + 8), 8, outline=(*MARK, 255), width=4)
        sheet.paste(frame.convert("RGB"), (left, top))
        time = f"{int(one['at'] // 60)}:{one['at'] % 60:04.1f}"
        if one["title"]:
            pen.text((left, top + HIGH + 14), one["title"], font=_type(24, 650), fill=INK)
            pen.text((left, top + HIGH + 44), time, font=_type(20, 450), fill=SOFT)
        else:
            pen.text((left, top + HIGH + 14), time, font=_type(20, 450), fill=SOFT)
    ok, out = cv2.imencode(".jpg", cv2.cvtColor(np.asarray(sheet), cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])
    return out.tobytes()
