"""The picture on which a person confirms their brand: logo, colours and type together, on a light ground and on a dark one."""
from __future__ import annotations

import textwrap
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from adapters import paths, pictures

WIDE, HIGH, FOOT, EDGE = 640, 500, 190, 44
SOFT, PAGE, INK = (112, 114, 120), (246, 246, 244), (24, 25, 28)


def _rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _font(file: str, px: int, weight: int) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(paths.fonts_dir() / file), px)
    axes = font.get_variation_axes()
    font.set_variation_by_axes([min(one["maximum"], max(one["minimum"], weight)) if b"eight" in one["name"] else one["default"] for one in axes])
    return font


def wide(file: str, weight: int) -> float:
    """How wide a line stands in one of our fonts, to hold two of them against each other."""
    return _font(file, 200, weight).getlength("The quick brown fox jumps over 13 lazy dogs and asks")


def _light(colour: tuple[int, int, int]) -> float:
    return pictures._srgb_rel_lum(*colour)


def _contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    one, two = sorted((_light(a), _light(b)), reverse=True)
    return (one + .05) / (two + .05)


def _panel(brand: dict, ground: tuple[int, int, int], words: tuple[int, int, int], logo: np.ndarray | None) -> Image.Image:
    sheet = Image.new("RGB", (WIDE, HIGH), ground)
    pen = ImageDraw.Draw(sheet)
    if logo is not None:
        shown = logo if brand.get("tile") else pictures.on_ground(logo, ground, _rgb(brand["on"]))
        k = min(380 / shown.shape[1], 104 / shown.shape[0])
        shown = cv2.resize(shown, (max(1, round(shown.shape[1] * k)), max(1, round(shown.shape[0] * k))), interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
        mark = Image.fromarray(cv2.cvtColor(shown, cv2.COLOR_BGRA2RGBA))
        sheet.paste(mark, (EDGE, EDGE + (104 - mark.height) // 2), mark)
    else:
        pen.text((EDGE, EDGE + 34), "no logo yet", font=_font("inter-variable.ttf", 26, 500), fill=SOFT)
    head = _font(brand["file"], 50, brand["weight"])
    for many in range(34, 12, -1):
        lines = textwrap.wrap(brand["sample"], many) or ["The headline of a film"]
        if max(pen.textlength(line, font=head) for line in lines) <= WIDE - 2 * EDGE:
            break
    for n, line in enumerate(lines[:2]):
        pen.text((EDGE, 190 + n * 60), line, font=head, fill=words)
    ask = _font(brand["file"], 28, max(600, brand["weight"]))
    x = EDGE
    if not brand["accent"]:
        across = pen.textlength("No main colour yet", font=ask) + 48
        pen.rounded_rectangle((x, 372, x + across, 436), 14, outline=SOFT, width=2)
        pen.text((x + 24, 386), "No main colour yet", font=ask, fill=SOFT)
        return sheet
    for colour, said in ((brand["accent"], "Your main colour"), (brand.get("or"), "or this one?")):
        if colour:
            fill = _rgb(colour)
            on = max(((255, 255, 255), (17, 17, 17)), key=lambda one: _contrast(one, fill))
            across = pen.textlength(said, font=ask) + 48
            pen.rounded_rectangle((x, 372, x + across, 436), 14, fill=fill, outline=words if abs(_light(fill) - _light(ground)) < .04 else None, width=2)
            pen.text((x + 24, 386), said, font=ask, fill=on)
            x += across + 16
    return sheet


def drawn(brand: dict, logo: Path | None) -> bytes:
    """The card as PNG. `brand` holds `accent`, `ink` (the dark one), `paper` (the light one), `others`, `or` for a second good answer to the main colour, the `file` and `weight` of our
    font, the ground `on` which the site shows the logo, a `sample` in its words, and `type`, the one line that names both fonts."""
    mark = pictures._decode_rgba(logo.read_bytes()) if logo else None
    ink, paper = _rgb(brand["ink"]), _rgb(brand["paper"])
    sheet = Image.new("RGB", (2 * WIDE, HIGH + FOOT), PAGE)
    sheet.paste(_panel(brand, paper, ink, mark), (0, 0))
    sheet.paste(_panel(brand, ink, paper, mark), (WIDE, 0))
    pen, small = ImageDraw.Draw(sheet), _font("inter-variable.ttf", 19, 500)
    x, y = EDGE, HIGH + 28
    rows = [*([("main", brand["accent"])] if brand["accent"] else []), ("light", brand["paper"]), ("dark", brand["ink"]), *((f"also {n}", one) for n, one in enumerate(brand["others"][:4], 1))]
    for name, colour in rows:
        pen.rounded_rectangle((x, y, x + 62, y + 62), 10, fill=_rgb(colour), outline=(205, 205, 202))
        pen.text((x + 72, y + 8), name, font=small, fill=SOFT)
        pen.text((x + 72, y + 32), colour, font=small, fill=INK)
        x += 172
    pen.text((EDGE, y + 92), brand["type"], font=_font("inter-variable.ttf", 21, 500), fill=INK)
    return cv2.imencode(".png", cv2.cvtColor(np.asarray(sheet), cv2.COLOR_RGB2BGR))[1].tobytes()
