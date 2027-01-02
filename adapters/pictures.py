"""A bound picture as a request carries it: the approved file, or a smaller copy of it.

A model's record says how large a picture may be when it is sent (`takes.pictures.side`, the
longest side in pixels, and `takes.pictures.bytes`, the most bytes of the file), and the same for
the picture that a clip starts on (`takes.first_frame`). A picture inside both limits leaves as
the file that was approved, byte for byte. A larger one leaves as a copy that is made here, the
same copy each time: its long side at the limit, as a JPEG. The request on record still names the
approved file and its fingerprint; the estimate says what leaves in its place and how large the
whole request is.

Where and with which phone a photo was taken never leaves: a photo that says so leaves as the same picture without it.

A provider's adapter reads every bound picture through `read`, and weighs a request through
`weigh`, so the estimate and the send cannot disagree.
"""
from __future__ import annotations

import base64
import hashlib
import math
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from adapters import personal, renderer

AS_IS, COPY = "the file itself", "a smaller JPEG copy"   # what leaves in a bound picture's place
CLEAN = "the same picture without the place and the phone it was taken with"
QUALITIES = (90, 80, 70, 60)   # the JPEG qualities that are tried, the best first
SMALLEST = 256                 # no copy is made smaller than this on its long side
SVG_RASTER_HEIGHT = 512        # default transparent PNG height in pixels when rasterizing an SVG brand mark
KINDS = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"RIFF", "image/webp"))


class TooLarge(ValueError):
    """A picture that cannot be sent inside the limits of the model's record."""


def limits(record: dict, first_frame: bool = False) -> tuple[int | None, int | None]:
    """How large a picture may be sent to a model, by its record: its longest side and its bytes.
    The picture that a clip starts on has its own limits where the record gives them."""
    takes = record.get("takes") or {}
    rules = takes.get("pictures") or {}
    own = takes.get("first_frame") if first_frame and isinstance(takes.get("first_frame"), dict) else {}
    return (own.get("side", rules.get("side")), own.get("bytes", rules.get("bytes")))


def kind(blob: bytes, path: Path) -> str:
    """The media type of a picture's bytes, by how they start."""
    for start, name in KINDS:
        if blob.startswith(start):
            return name
    return {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
            ".heic": "image/heic"}.get(path.suffix.lower(), "application/octet-stream")


_KEPT: dict[tuple, tuple] = {}   # what was fitted in this process, by the file's fingerprint and the limits: a copy is small
KEEP = 64


def _fitted(blob: bytes, sha256: str, side: int | None, most: int | None) -> tuple[bytes | None, tuple[int, int] | None, str]:
    """The copy of a picture that leaves in its place, its pixels, and what it is: (None, size, AS_IS) when the
    file itself is inside the limits. The same bytes and limits give the same copy."""
    key = (sha256, side, most)
    if key not in _KEPT:
        if len(_KEPT) >= KEEP:
            _KEPT.clear()
        try:
            clean = personal.picture(blob)
        except personal.Unreadable as no:
            raise TooLarge(f"{no}; save it as a JPEG and name that file") from None
        copy, size = _fit(clean, side, most)
        _KEPT[key] = (copy, size, COPY) if copy is not None else ((None, size, AS_IS) if clean == blob else (clean, size, CLEAN))
    return _KEPT[key]


def _fit(blob: bytes, side: int | None, most: int | None) -> tuple[bytes | None, tuple[int, int] | None]:
    import cv2   # only a picture that is bound to a request needs it: every other call starts without it
    import numpy as np
    raw = np.frombuffer(blob, np.uint8)
    picture = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
    if picture is None:   # a kind that this machine cannot open: it leaves as it is, or not at all
        if most is not None and len(blob) > most:
            raise TooLarge(f"it is {len(blob)} bytes, the model takes {most} for one picture, and this machine cannot make a smaller copy of its kind")
        return None, None
    height, width = picture.shape[:2]
    if (side is None or max(width, height) <= side) and (most is None or len(blob) <= most):
        return None, (width, height)
    if picture.ndim == 3 and picture.shape[2] == 4:   # a clear ground becomes white: a JPEG has none
        if picture.dtype != np.uint8:
            picture = (picture / 257).astype(np.uint8)
        alpha = picture[:, :, 3:4].astype(np.float32) / 255
        picture = (picture[:, :, :3].astype(np.float32) * alpha + 255 * (1 - alpha)).astype(np.uint8)
    else:   # read once more as a viewer shows it: upright, by the turn that a camera wrote into the file, and in sRGB
        picture = cv2.imdecode(np.frombuffer(personal.in_srgb(blob), np.uint8), cv2.IMREAD_COLOR)
        height, width = picture.shape[:2]
    long_ = min(side or max(width, height), max(width, height))
    while True:
        scale = long_ / max(width, height)
        small = picture if scale >= 1 else cv2.resize(picture, (max(1, round(width * scale)), max(1, round(height * scale))),
                                                      interpolation=cv2.INTER_AREA)
        for quality in QUALITIES:
            copy = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()
            if most is None or len(copy) <= most:
                return copy, (small.shape[1], small.shape[0])
        if long_ <= SMALLEST:
            raise TooLarge(f"no copy of it down to {SMALLEST} px is under the {most} bytes that the model takes for one picture")
        long_ = max(SMALLEST, long_ * 3 // 4)


def read(folder: Path, picture: dict, limit: tuple[int | None, int | None] = (None, None)) -> tuple[bytes, str, dict]:
    """A bound picture as it leaves: its bytes, their media type, and what the estimate says of
    it. The file must be the one that was approved: another file under its name never leaves."""
    path = Path(folder) / picture["file"]
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != picture["sha256"]:
        raise ValueError(f"{picture['file']} changed after its estimate was approved")
    try:
        copy, size, what = _fitted(blob, picture["sha256"], *limit)
    except TooLarge as no:
        raise TooLarge(f"{picture['file']} cannot be sent: {no}") from None
    sent = blob if copy is None else copy
    said = {"file": picture["file"], "bytes": len(sent), "px": list(size) if size else None,
            "as": what}
    return sent, kind(sent, path), said


def data_url(folder: Path, picture: dict, limit: tuple[int | None, int | None] = (None, None)) -> str:
    sent, media, _ = read(folder, picture, limit)
    return f"data:{media};base64," + base64.b64encode(sent).decode()


def weight(folder: Path, bound: list[tuple[dict, tuple[int | None, int | None]]]) -> dict:
    """How large a request is as it leaves: each bound picture in the base64 text that carries
    it. `bound` is each picture with its limits. The words of the request are left out: they
    add a few thousand bytes, and an estimate must be the same before its words are written."""
    said = [read(folder, picture, limit)[2] for picture, limit in bound]
    return {"bytes": sum(4 * ((p["bytes"] + 2) // 3) for p in said), "pictures": said}


_SVG_NAMED_COLOURS: dict[str, tuple[int, int, int, int]] = {
    "black": (0, 0, 0, 255),
    "white": (255, 255, 255, 255),
    "red": (0, 0, 255, 255),
    "green": (0, 128, 0, 255),
    "blue": (255, 0, 0, 255),
    "yellow": (0, 255, 255, 255),
    "cyan": (255, 255, 0, 255),
    "magenta": (255, 0, 255, 255),
    "gray": (128, 128, 128, 255),
    "grey": (128, 128, 128, 255),
    "orange": (0, 165, 255, 255),
    "purple": (128, 0, 128, 255),
    "currentcolor": (0, 0, 0, 255),
}


def _svg_natural_size(svg_blob: bytes) -> tuple[float, float] | None:
    text = svg_blob.decode("utf-8", errors="ignore")
    head = re.search(r"<svg\b[^>]*>", text, re.S)
    if not head:
        return None
    sides = [
        re.search(rf"""(?<![\w-]){side}\s*=\s*["']\s*([\d.]+)(?:px)?\s*["']""", head.group(0))
        for side in ("width", "height")
    ]
    box = re.search(r"""viewBox\s*=\s*["']\s*[-\d.eE]+[\s,]+[-\d.eE]+[\s,]+([\d.eE]+)[\s,]+([\d.eE]+)""", head.group(0))
    if all(sides):
        found = float(sides[0].group(1)), float(sides[1].group(1))
    elif box:
        found = float(box.group(1)), float(box.group(2))
    else:
        return None
    return found if min(found) > 0 else None


def _svg_html_page(width: int, height: int) -> str:
    return (
        "<!doctype html>\n"
        '<html>\n<head>\n<meta charset="utf-8" />\n'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'self\' \'unsafe-inline\' data: blob:" />\n'
        "<style>\n"
        "* { margin: 0; padding: 0; box-sizing: border-box; }\n"
        f"html, body, #root {{ width: {width}px; height: {height}px; background: transparent; overflow: hidden; }}\n"
        "img { width: 100%; height: 100%; object-fit: contain; display: block; }\n"
        "</style>\n</head>\n<body>\n"
        f'<div id="root" data-composition-id="main" data-start="0" data-duration="1" data-width="{width}" data-height="{height}">\n'
        '  <img src="logo.svg" alt="" />\n'
        "</div>\n"
        "<script>\n"
        "window.__timelines = { main: { seek: function() {}, pause: function() {}, duration: function() { return 1; } } };\n"
        "</script>\n</body>\n</html>\n"
    )


def _parse_svg_colour(
    raw: str | None,
    opacity: float = 1.0,
    gradients: dict[str, dict] | None = None,
) -> tuple[int, int, int, int] | None:
    if raw is None:
        return (0, 0, 0, max(0, min(255, round(255 * opacity))))
    val = raw.strip()
    low = val.lower()
    if not low or low in ("none", "transparent"):
        return None
    if low.startswith("url("):
        m_ref = re.search(r"#([^)\s'\"]+)", val)
        if m_ref and gradients and m_ref.group(1) in gradients:
            stops = gradients[m_ref.group(1)].get("stops") or ()
            if stops:
                # Blend first & last stop for solid fallback (linear gradient fill uses full stops separately)
                c0 = stops[0][1]
                c1 = stops[-1][1]
                b = round((c0[0] + c1[0]) * 0.5)
                g = round((c0[1] + c1[1]) * 0.5)
                r = round((c0[2] + c1[2]) * 0.5)
                a = round(((c0[3] + c1[3]) * 0.5) * opacity)
                return (b, g, r, max(0, min(255, a)))
        return None
    val = low
    if val in _SVG_NAMED_COLOURS:
        b, g, r, a = _SVG_NAMED_COLOURS[val]
        return (b, g, r, max(0, min(255, round(a * opacity))))
    if val.startswith("#"):
        hex_part = val[1:]
        if len(hex_part) in (3, 4):
            hex_part = "".join(ch * 2 for ch in hex_part)
        if len(hex_part) == 6 and all(ch in "0123456789abcdef" for ch in hex_part):
            r, g, b = (int(hex_part[i:i + 2], 16) for i in (0, 2, 4))
            return (b, g, r, max(0, min(255, round(255 * opacity))))
        if len(hex_part) == 8 and all(ch in "0123456789abcdef" for ch in hex_part):
            r, g, b, a = (int(hex_part[i:i + 2], 16) for i in (0, 2, 4, 6))
            return (b, g, r, max(0, min(255, round(a * opacity))))
    rgb_match = re.fullmatch(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)", val)
    if rgb_match:
        r = max(0, min(255, round(float(rgb_match.group(1)))))
        g = max(0, min(255, round(float(rgb_match.group(2)))))
        b = max(0, min(255, round(float(rgb_match.group(3)))))
        a_mul = float(rgb_match.group(4)) if rgb_match.group(4) is not None else 1.0
        return (b, g, r, max(0, min(255, round(255 * a_mul * opacity))))
    return (0, 0, 0, max(0, min(255, round(255 * opacity))))


def _svg_num(raw: str | None, span: float = 1.0, default: float = 0.0) -> float:
    if raw is None:
        return default
    clean = raw.strip()
    if not clean:
        return default
    if clean.endswith("%"):
        try:
            return float(clean[:-1]) * span / 100.0
        except ValueError:
            return default
    clean = re.sub(r"[a-zA-Z]+$", "", clean)
    try:
        return float(clean)
    except ValueError:
        return default


def _sample_svg_arc(
    x0: float,
    y0: float,
    rx: float,
    ry: float,
    phi_deg: float,
    large_arc: int,
    sweep: int,
    x1: float,
    y1: float,
    steps: int = 12,
) -> list[tuple[float, float]]:
    import math
    if abs(x0 - x1) < 1e-9 and abs(y0 - y1) < 1e-9:
        return []
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-9 or ry < 1e-9:
        return [(x1, y1)]
    phi = math.radians(phi_deg % 360.0)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x0 - x1) / 2.0, (y0 - y1) / 2.0
    x1p = cos_p * dx2 + sin_p * dy2
    y1p = -sin_p * dx2 + cos_p * dy2
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
    num = max(0.0, rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p)
    den = max(1e-12, rx * rx * y1p * y1p + ry * ry * x1p * x1p)
    coef = math.sqrt(num / den) * (-1.0 if bool(large_arc) == bool(sweep) else 1.0)
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)
    cx = cos_p * cxp - sin_p * cyp + (x0 + x1) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y0 + y1) / 2.0

    def _ang(ux: float, uy: float, vx: float, vy: float) -> float:
        dot = ux * vx + uy * vy
        mag = max(1e-12, math.hypot(ux, uy) * math.hypot(vx, vy))
        c = max(-1.0, min(1.0, dot / mag))
        ang = math.acos(c)
        return -ang if (ux * vy - uy * vx) < 0 else ang

    vx0, vy0 = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx1, vy1 = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = _ang(1.0, 0.0, vx0, vy0)
    dtheta = _ang(vx0, vy0, vx1, vy1)
    if not sweep and dtheta > 0:
        dtheta -= 2.0 * math.pi
    elif sweep and dtheta < 0:
        dtheta += 2.0 * math.pi
    pts: list[tuple[float, float]] = []
    for s_i in range(1, steps + 1):
        th = theta1 + dtheta * (s_i / float(steps))
        ct, st = math.cos(th), math.sin(th)
        px = cos_p * rx * ct - sin_p * ry * st + cx
        py = sin_p * rx * ct + cos_p * ry * st + cy
        pts.append((px, py))
    return pts


def _sample_svg_path(d: str) -> list[list[tuple[float, float]]]:
    """Full SVG path sampler supporting M/L/H/V/C/S/Q/T/A/Z (upper & lower) without crashing on malformed runs."""
    tokens = re.findall(r"[MmLlHhVvCcSsQqTtAaZz]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d)
    polys: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    x = y = sx = sy = 0.0
    last_cx = last_cy = 0.0
    last_qx = last_qy = 0.0
    prev_cmd = ""
    cmd = ""
    i = 0

    def _nums(n: int) -> list[float] | None:
        if i + n > len(tokens):
            return None
        out: list[float] = []
        for k in range(n):
            tok_k = tokens[i + k]
            if tok_k.isalpha():
                return None
            out.append(float(tok_k))
        return out

    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                if cur:
                    cur.append((sx, sy))
                    polys.append(cur)
                    cur = []
                x, y = sx, sy
                prev_cmd = cmd
            continue
        if cmd in ("M", "m"):
            vals = _nums(2)
            if vals is None:
                i += 1
                continue
            nx, ny = vals
            x, y = (x + nx, y + ny) if cmd == "m" else (nx, ny)
            if cur:
                polys.append(cur)
            cur = [(x, y)]
            sx, sy = x, y
            prev_cmd = cmd
            cmd = "l" if cmd == "m" else "L"
            i += 2
        elif cmd in ("L", "l"):
            vals = _nums(2)
            if vals is None:
                i += 1
                continue
            nx, ny = vals
            x, y = (x + nx, y + ny) if cmd == "l" else (nx, ny)
            cur.append((x, y))
            prev_cmd = cmd
            i += 2
        elif cmd in ("H", "h"):
            vals = _nums(1)
            if vals is None:
                i += 1
                continue
            x = x + vals[0] if cmd == "h" else vals[0]
            cur.append((x, y))
            prev_cmd = cmd
            i += 1
        elif cmd in ("V", "v"):
            vals = _nums(1)
            if vals is None:
                i += 1
                continue
            y = y + vals[0] if cmd == "v" else vals[0]
            cur.append((x, y))
            prev_cmd = cmd
            i += 1
        elif cmd in ("C", "c"):
            vals = _nums(6)
            if vals is None:
                i += 1
                continue
            if cmd == "c":
                x1, y1, x2, y2, ex, ey = x + vals[0], y + vals[1], x + vals[2], y + vals[3], x + vals[4], y + vals[5]
            else:
                x1, y1, x2, y2, ex, ey = vals
            for step in range(1, 9):
                t = step / 8.0
                mt = 1.0 - t
                px = mt**3 * x + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * ex
                py = mt**3 * y + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * ey
                cur.append((px, py))
            last_cx, last_cy = x2, y2
            x, y = ex, ey
            prev_cmd = cmd
            i += 6
        elif cmd in ("S", "s"):
            vals = _nums(4)
            if vals is None:
                i += 1
                continue
            if prev_cmd in ("C", "c", "S", "s"):
                x1, y1 = 2.0 * x - last_cx, 2.0 * y - last_cy
            else:
                x1, y1 = x, y
            if cmd == "s":
                x2, y2, ex, ey = x + vals[0], y + vals[1], x + vals[2], y + vals[3]
            else:
                x2, y2, ex, ey = vals
            for step in range(1, 9):
                t = step / 8.0
                mt = 1.0 - t
                px = mt**3 * x + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * ex
                py = mt**3 * y + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * ey
                cur.append((px, py))
            last_cx, last_cy = x2, y2
            x, y = ex, ey
            prev_cmd = cmd
            i += 4
        elif cmd in ("Q", "q"):
            vals = _nums(4)
            if vals is None:
                i += 1
                continue
            if cmd == "q":
                x1, y1, ex, ey = x + vals[0], y + vals[1], x + vals[2], y + vals[3]
            else:
                x1, y1, ex, ey = vals
            for step in range(1, 9):
                t = step / 8.0
                mt = 1.0 - t
                px = mt**2 * x + 2 * mt * t * x1 + t**2 * ex
                py = mt**2 * y + 2 * mt * t * y1 + t**2 * ey
                cur.append((px, py))
            last_qx, last_qy = x1, y1
            x, y = ex, ey
            prev_cmd = cmd
            i += 4
        elif cmd in ("T", "t"):
            vals = _nums(2)
            if vals is None:
                i += 1
                continue
            if prev_cmd in ("Q", "q", "T", "t"):
                x1, y1 = 2.0 * x - last_qx, 2.0 * y - last_qy
            else:
                x1, y1 = x, y
            ex, ey = (x + vals[0], y + vals[1]) if cmd == "t" else (vals[0], vals[1])
            for step in range(1, 9):
                t = step / 8.0
                mt = 1.0 - t
                px = mt**2 * x + 2 * mt * t * x1 + t**2 * ex
                py = mt**2 * y + 2 * mt * t * y1 + t**2 * ey
                cur.append((px, py))
            last_qx, last_qy = x1, y1
            x, y = ex, ey
            prev_cmd = cmd
            i += 2
        elif cmd in ("A", "a"):
            vals = _nums(7)
            if vals is None:
                i += 1
                continue
            rx, ry, phi_deg, large_arc, sweep, ex, ey = vals
            if cmd == "a":
                ex, ey = x + ex, y + ey
            cur.extend(_sample_svg_arc(x, y, rx, ry, phi_deg, int(round(large_arc)), int(round(sweep)), ex, ey))
            x, y = ex, ey
            prev_cmd = cmd
            i += 7
        else:
            i += 1
    if cur:
        polys.append(cur)
    return polys


def _parse_svg_css_classes(root: ET.Element) -> dict[str, dict[str, str]]:
    """Extract `.class { prop: val; }` rules from any `<style>` blocks in an SVG."""
    rules: dict[str, dict[str, str]] = {}
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] != "style":
            continue
        css_text = re.sub(r"/\*.*?\*/", "", "".join(elem.itertext()), flags=re.S)
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css_text):
            selectors, body = m.group(1), m.group(2)
            props: dict[str, str] = {}
            for decl in body.split(";"):
                if ":" in decl:
                    sk, sv = decl.split(":", 1)
                    if sk.strip():
                        props[sk.strip()] = sv.strip()
            if not props:
                continue
            for sel in selectors.split(","):
                sel_c = sel.strip()
                for cm in re.finditer(r"\.([A-Za-z_][\w-]*)", sel_c):
                    rules.setdefault(cm.group(1), {}).update(props)
    return rules


def _parse_svg_gradients(root: ET.Element) -> dict[str, dict]:
    """Extract `<linearGradient>` and `<radialGradient>` stop colors & geometry from `<defs>`."""
    grads: dict[str, dict] = {}
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag not in ("linearGradient", "radialGradient"):
            continue
        gid = elem.attrib.get("id")
        if not gid:
            continue
        stops: list[tuple[float, tuple[int, int, int, int]]] = []
        for child in elem:
            if child.tag.rsplit("}", 1)[-1] != "stop":
                continue
            st_attrs = dict(child.attrib)
            for decl in child.attrib.get("style", "").split(";"):
                if ":" in decl:
                    sk, sv = decl.split(":", 1)
                    st_attrs[sk.strip()] = sv.strip()
            off_raw = st_attrs.get("offset")
            off = _svg_num(off_raw, 1.0, 0.0 if not stops else 1.0)
            if off_raw and off_raw.strip().endswith("%"):
                off = max(0.0, min(1.0, off))
            stop_op = _svg_num(st_attrs.get("stop-opacity"), 1.0, 1.0)
            col = _parse_svg_colour(st_attrs.get("stop-color", "#000000"), opacity=stop_op)
            if col is not None:
                stops.append((max(0.0, min(1.0, off)), col))
        if stops:
            stops.sort(key=lambda item: item[0])
            grads[gid] = {
                "kind": tag,
                "x1": elem.attrib.get("x1"),
                "y1": elem.attrib.get("y1"),
                "x2": elem.attrib.get("x2"),
                "y2": elem.attrib.get("y2"),
                "units": elem.attrib.get("gradientUnits", "objectBoundingBox"),
                "stops": stops,
            }
    return grads


def _rasterize_svg_rgba(svg_blob: bytes, width: int, height: int) -> bytes:
    """Pure offline fallback rasterizer producing a 4-channel RGBA PNG when headless Chromium is unavailable.

    Supports `<style>` CSS classes, `<linearGradient>`/`<radialGradient>` `url(#id)` fills, complete SVG path
    commands (including smooth cubic `S/s`, quadratic `T/t`, and arcs `A/a`), and even-odd compound subpath holes.
    """
    import cv2
    import numpy as np

    canvas = np.zeros((height, width, 4), dtype=np.uint8)
    clean_xml = re.sub(r"<!DOCTYPE[^>]*>", "", svg_blob.decode("utf-8", errors="ignore"), flags=re.I | re.S)
    try:
        root = ET.fromstring(clean_xml)
    except ET.ParseError:
        return cv2.imencode(".png", canvas)[1].tobytes()

    css_classes = _parse_svg_css_classes(root)
    gradients = _parse_svg_gradients(root)

    vb_raw = root.attrib.get("viewBox")
    if vb_raw and len(parts := re.split(r"[\s,]+", vb_raw.strip())) == 4:
        try:
            min_x, min_y, vb_w, vb_h = (float(v) for v in parts)
        except ValueError:
            min_x, min_y, vb_w, vb_h = 0.0, 0.0, float(width), float(height)
    else:
        min_x, min_y = 0.0, 0.0
        vb_w = max(1.0, _svg_num(root.attrib.get("width"), float(width), float(width)))
        vb_h = max(1.0, _svg_num(root.attrib.get("height"), float(height), float(height)))
    scale = min(width / max(1e-6, vb_w), height / max(1e-6, vb_h))
    pad_x = (width - vb_w * scale) / 2.0
    pad_y = (height - vb_h * scale) / 2.0

    def pt(vx: float, vy: float) -> tuple[int, int]:
        return round((vx - min_x) * scale + pad_x), round((vy - min_y) * scale + pad_y)

    def _blend_mask(mask: np.ndarray, fill_raw: str | None, fill_col: tuple[int, int, int, int] | None, op: float) -> None:
        if fill_col is None:
            return
        ys, xs = np.where(mask > 0)
        if len(xs) == 0:
            return
        m_alpha = (mask[ys, xs].astype(np.float32) / 255.0)
        grad_ref = None
        if isinstance(fill_raw, str) and fill_raw.strip().lower().startswith("url("):
            m_id = re.search(r"#([^)\s'\"]+)", fill_raw)
            if m_id and m_id.group(1) in gradients:
                grad_ref = gradients[m_id.group(1)]
        if grad_ref and grad_ref["kind"] == "linearGradient" and len(grad_ref["stops"]) >= 2:
            if grad_ref["units"] == "userSpaceOnUse":
                gx1, gy1 = pt(_svg_num(grad_ref["x1"], vb_w, 0.0), _svg_num(grad_ref["y1"], vb_h, 0.0))
                gx2, gy2 = pt(_svg_num(grad_ref["x2"], vb_w, vb_w), _svg_num(grad_ref["y2"], vb_h, 0.0))
            else:
                bx0, bx1 = float(xs.min()), float(xs.max())
                by0, by1 = float(ys.min()), float(ys.max())
                gx1 = bx0 + _svg_num(grad_ref["x1"], 1.0, 0.0) * max(1.0, bx1 - bx0)
                gy1 = by0 + _svg_num(grad_ref["y1"], 1.0, 0.0) * max(1.0, by1 - by0)
                gx2 = bx0 + _svg_num(grad_ref["x2"], 1.0, 1.0) * max(1.0, bx1 - bx0)
                gy2 = by0 + _svg_num(grad_ref["y2"], 1.0, 0.0) * max(1.0, by1 - by0)
            dx, dy = float(gx2 - gx1), float(gy2 - gy1)
            denom = dx * dx + dy * dy
            if denom > 1e-6:
                t = np.clip(((xs.astype(np.float32) - gx1) * dx + (ys.astype(np.float32) - gy1) * dy) / denom, 0.0, 1.0)
            else:
                t = np.zeros(len(xs), dtype=np.float32)
            c0 = np.array(grad_ref["stops"][0][1], dtype=np.float32)
            c1 = np.array(grad_ref["stops"][-1][1], dtype=np.float32)
            rgba = c0[None, :] * (1.0 - t[:, None]) + c1[None, :] * t[:, None]
            src_a = np.clip((rgba[:, 3] / 255.0) * op * m_alpha, 0.0, 1.0)
            src_bgr = rgba[:, :3]
        else:
            src_a = np.clip((fill_col[3] / 255.0) * m_alpha, 0.0, 1.0)
            src_bgr = np.broadcast_to(np.array(fill_col[:3], dtype=np.float32), (len(xs), 3))

        dst_bgr = canvas[ys, xs, :3].astype(np.float32)
        dst_a = canvas[ys, xs, 3].astype(np.float32) / 255.0
        out_a = src_a + dst_a * (1.0 - src_a)
        safe_a = np.where(out_a > 1e-6, out_a, 1.0)
        out_bgr = (src_bgr * src_a[:, None] + dst_bgr * (dst_a * (1.0 - src_a))[:, None]) / safe_a[:, None]
        canvas[ys, xs, :3] = np.clip(out_bgr, 0, 255).astype(np.uint8)
        canvas[ys, xs, 3] = np.clip(out_a * 255.0, 0, 255).astype(np.uint8)

    def attrs_with_style(elem: ET.Element, inherited: dict[str, str]) -> dict[str, str]:
        merged = dict(inherited)
        cls_attr = elem.attrib.get("class", "")
        for cname in cls_attr.split():
            if cname in css_classes:
                merged.update(css_classes[cname])
        for k, v in elem.attrib.items():
            if k not in ("style", "class"):
                merged[k] = v
        for decl in elem.attrib.get("style", "").split(";"):
            if ":" in decl:
                sk, sv = decl.split(":", 1)
                merged[sk.strip()] = sv.strip()
        return merged

    def walk(elem: ET.Element, inherited: dict[str, str]) -> None:
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag in ("defs", "clipPath", "mask", "linearGradient", "radialGradient", "style", "title", "desc", "metadata"):
            return
        st = attrs_with_style(elem, inherited)
        op = max(0.0, min(1.0, _svg_num(st.get("opacity"), 1.0, 1.0) * _svg_num(st.get("fill-opacity"), 1.0, 1.0)))
        fill_raw = st.get("fill")
        fill = _parse_svg_colour(fill_raw, opacity=op, gradients=gradients)
        stroke_raw = st.get("stroke")
        stroke_op = max(0.0, min(1.0, _svg_num(st.get("opacity"), 1.0, 1.0)))
        stroke = _parse_svg_colour(stroke_raw, opacity=stroke_op, gradients=gradients) if stroke_raw else None
        sw = max(1, round(_svg_num(st.get("stroke-width"), vb_w, 1.0) * scale))

        if tag == "rect":
            rx = _svg_num(st.get("x"), vb_w, 0.0)
            ry = _svg_num(st.get("y"), vb_h, 0.0)
            rw = _svg_num(st.get("width"), vb_w, 0.0)
            rh = _svg_num(st.get("height"), vb_h, 0.0)
            if rw > 0 and rh > 0:
                p0, p1 = pt(rx, ry), pt(rx + rw, ry + rh)
                if fill is not None:
                    mask = np.zeros((height, width), dtype=np.uint8)
                    cv2.rectangle(mask, p0, p1, 255, thickness=-1, lineType=cv2.LINE_AA)
                    _blend_mask(mask, fill_raw, fill, op)
                if stroke is not None:
                    mask_s = np.zeros((height, width), dtype=np.uint8)
                    cv2.rectangle(mask_s, p0, p1, 255, thickness=sw, lineType=cv2.LINE_AA)
                    _blend_mask(mask_s, stroke_raw, stroke, stroke_op)
        elif tag == "circle":
            cx = _svg_num(st.get("cx"), vb_w, 0.0)
            cy = _svg_num(st.get("cy"), vb_h, 0.0)
            r = _svg_num(st.get("r"), min(vb_w, vb_h), 0.0)
            if r > 0:
                c_pt, rad = pt(cx, cy), max(1, round(r * scale))
                if fill is not None:
                    mask = np.zeros((height, width), dtype=np.uint8)
                    cv2.circle(mask, c_pt, rad, 255, thickness=-1, lineType=cv2.LINE_AA)
                    _blend_mask(mask, fill_raw, fill, op)
                if stroke is not None:
                    mask_s = np.zeros((height, width), dtype=np.uint8)
                    cv2.circle(mask_s, c_pt, rad, 255, thickness=sw, lineType=cv2.LINE_AA)
                    _blend_mask(mask_s, stroke_raw, stroke, stroke_op)
        elif tag == "ellipse":
            cx = _svg_num(st.get("cx"), vb_w, 0.0)
            cy = _svg_num(st.get("cy"), vb_h, 0.0)
            erx = _svg_num(st.get("rx"), vb_w, 0.0)
            ery = _svg_num(st.get("ry"), vb_h, 0.0)
            if erx > 0 and ery > 0:
                c_pt = pt(cx, cy)
                axes = (max(1, round(erx * scale)), max(1, round(ery * scale)))
                if fill is not None:
                    mask = np.zeros((height, width), dtype=np.uint8)
                    cv2.ellipse(mask, c_pt, axes, 0, 0, 360, 255, thickness=-1, lineType=cv2.LINE_AA)
                    _blend_mask(mask, fill_raw, fill, op)
                if stroke is not None:
                    mask_s = np.zeros((height, width), dtype=np.uint8)
                    cv2.ellipse(mask_s, c_pt, axes, 0, 0, 360, 255, thickness=sw, lineType=cv2.LINE_AA)
                    _blend_mask(mask_s, stroke_raw, stroke, stroke_op)
        elif tag in ("polygon", "polyline") and st.get("points"):
            nums = [float(n) for n in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", st["points"])]
            pts_arr = np.array([pt(nums[j], nums[j + 1]) for j in range(0, len(nums) - 1, 2)], dtype=np.int32)
            if len(pts_arr) >= 2:
                if tag == "polygon" and fill is not None and len(pts_arr) >= 3:
                    mask = np.zeros((height, width), dtype=np.uint8)
                    cv2.fillPoly(mask, [pts_arr], 255, lineType=cv2.LINE_AA)
                    _blend_mask(mask, fill_raw, fill, op)
                if stroke is not None:
                    mask_s = np.zeros((height, width), dtype=np.uint8)
                    cv2.polylines(mask_s, [pts_arr], isClosed=(tag == "polygon"), color=255, thickness=sw, lineType=cv2.LINE_AA)
                    _blend_mask(mask_s, stroke_raw, stroke, stroke_op)
        elif tag == "line":
            p0 = pt(_svg_num(st.get("x1"), vb_w, 0.0), _svg_num(st.get("y1"), vb_h, 0.0))
            p1 = pt(_svg_num(st.get("x2"), vb_w, 0.0), _svg_num(st.get("y2"), vb_h, 0.0))
            if stroke is not None:
                mask_s = np.zeros((height, width), dtype=np.uint8)
                cv2.line(mask_s, p0, p1, 255, thickness=sw, lineType=cv2.LINE_AA)
                _blend_mask(mask_s, stroke_raw, stroke, stroke_op)
        elif tag == "path" and st.get("d"):
            subpaths = _sample_svg_path(st["d"])
            fill_polys = [
                (sub, np.array([pt(vx, vy) for vx, vy in sub], dtype=np.int32))
                for sub in subpaths
                if len(sub) >= 3
            ]
            if fill is not None and fill_polys:
                fill_rule = str(st.get("fill-rule") or "nonzero").strip().lower()
                mask = np.zeros((height, width), dtype=np.uint8)
                if fill_rule == "evenodd" or len(fill_polys) == 1:
                    cv2.fillPoly(mask, [p for _, p in fill_polys], 255, lineType=cv2.LINE_AA)
                else:
                    # Exact SVG default `nonzero` winding rule: same-winding overlaps (like `t` crossbar) union
                    # cleanly, while opposite-winding glyph counters (O, D, A, R, e) punch out transparent holes.
                    winding = np.zeros((height, width), dtype=np.int16)
                    for raw_sub, poly in fill_polys:
                        area2 = sum(
                            raw_sub[k][0] * raw_sub[(k + 1) % len(raw_sub)][1]
                            - raw_sub[(k + 1) % len(raw_sub)][0] * raw_sub[k][1]
                            for k in range(len(raw_sub))
                        )
                        sign = 1 if area2 >= 0 else -1
                        sub_m = np.zeros((height, width), dtype=np.uint8)
                        cv2.fillPoly(sub_m, [poly], 255, lineType=cv2.LINE_AA)
                        winding[sub_m >= 128] += sign
                    mask[winding != 0] = 255
                _blend_mask(mask, fill_raw, fill, op)
            if stroke is not None:
                mask_s = np.zeros((height, width), dtype=np.uint8)
                for sub in subpaths:
                    pts_arr = np.array([pt(vx, vy) for vx, vy in sub], dtype=np.int32)
                    if len(pts_arr) >= 2:
                        cv2.polylines(mask_s, [pts_arr], isClosed=False, color=255, thickness=sw, lineType=cv2.LINE_AA)
                _blend_mask(mask_s, stroke_raw, stroke, stroke_op)

        child_inherited = {k: st[k] for k in ("fill", "stroke", "stroke-width", "opacity", "fill-opacity") if k in st}
        for child in elem:
            walk(child, child_inherited)

    walk(root, {})
    return cv2.imencode(".png", canvas)[1].tobytes()


def rasterize_svg(
    svg_blob: bytes,
    *,
    size: tuple[float, float] | None = None,
    height: int = SVG_RASTER_HEIGHT,
) -> bytes:
    """Rasterize an SVG brand mark to a transparent high-resolution PNG preserving aspect ratio.

    Uses `adapters.renderer.stills` (headless browser snapshot) when available or mocked by tests,
    and falls back to an offline RGBA vector rasterizer when headless rendering is sealed or absent.
    """
    natural = size if (size and min(size) > 0) else _svg_natural_size(svg_blob)
    target_h = max(1, int(height))
    if natural and natural[1] > 0:
        target_w = min(4096, max(1, round(target_h * (float(natural[0]) / float(natural[1])))))
    else:
        target_w = target_h

    if renderer.can_draw_stills():
        with tempfile.TemporaryDirectory() as scratch:
            root_dir = Path(scratch)
            comp = root_dir / "comp"
            comp.mkdir()
            (comp / "logo.svg").write_bytes(svg_blob)
            (comp / "index.html").write_text(_svg_html_page(target_w, target_h), encoding="utf-8")
            try:
                drawn = renderer.stills(comp, [0.0], root_dir / "stills")
                files_out = drawn.get("files") or ()
                if files_out:
                    png_blob = Path(files_out[0]).read_bytes()
                    if png_blob.startswith(b"\x89PNG\r\n\x1a\n"):
                        return png_blob
            except renderer.Failed:
                pass

    return _rasterize_svg_rgba(svg_blob, target_w, target_h)


# --- Static creative engine pixel operations (logo draw-gate, dead-band check, fit & compositor) ---

_MONO_CHROMA_MAX = 0.20
_ICON_MAX_ASPECT = 1.3
_WCAG_RECOLOR_TARGET = 4.5
_WCAG_PILL_TARGET = 3.0
_EDGE_HI = 0.22
_TEXT_RISK = 0.16
_COVERAGE_RISK = 0.05


def _srgb_rel_lum(r: float, g: float, b: float) -> float:
    def _lin(c: float) -> float:
        x = max(0.0, min(1.0, c / 255.0))
        return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _wcag_contrast(l1: float, l2: float) -> float:
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _decode_rgba(blob: bytes):
    import cv2
    import numpy as np
    arr = np.frombuffer(blob, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
    if img is None or img.ndim < 2:
        return None
    if img.dtype == np.uint16:
        img = (img / 257.0).astype(np.uint8)
    if img.ndim == 2:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
    elif img.shape[2] == 3:
        img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
    return img


def inspect_logo(blob: bytes) -> dict:
    """Evaluate a raster brand logo for the AI draw-gate and pixel-true code compositor.

    Mirrors production OpenClips `isLightLogo` / `isFlipSafeDarkMono` / border-plate thresholds:
    - `is_light`: mean BT.601 luma > 190 and mean HSV saturation < 0.20
    - `is_dark_mono`: mean BT.601 luma < 85 and >= 92% of solid pixels have chroma < 0.20
    - `draw_logo_safe`: True only when the mark is neither light-only nor dark-monochrome
      (light and dark-mono marks route to `logoWillComposite=True` so models never garble or lose them).
    """
    import numpy as np
    bgra = _decode_rgba(blob)
    if bgra is None:
        return {"ok": False, "draw_logo_safe": False, "is_light": False, "is_dark_mono": False,
                "is_icon_shaped": False, "has_strippable_border": False, "paste_trustworthy": False}
    h, w = bgra.shape[:2]
    b = bgra[:, :, 0].astype(np.float32)
    g = bgra[:, :, 1].astype(np.float32)
    r = bgra[:, :, 2].astype(np.float32)
    a = bgra[:, :, 3]
    solid = a >= 128
    solid_n = int(solid.sum())
    if solid_n < 16:
        return {"ok": False, "width": w, "height": h, "draw_logo_safe": False, "is_light": False,
                "is_dark_mono": False, "is_icon_shaped": False, "has_strippable_border": False, "paste_trustworthy": False}
    rs, gs, bs = r[solid], g[solid], b[solid]
    luma = 0.299 * rs + 0.587 * gs + 0.114 * bs
    mx = np.maximum(np.maximum(rs, gs), bs)
    mn = np.minimum(np.minimum(rs, gs), bs)
    chroma = (mx - mn) / 255.0
    hsv_sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1.0), 0.0)
    mean_luma = float(luma.mean())
    mean_sat = float(hsv_sat.mean())
    mono_frac = float((chroma < _MONO_CHROMA_MAX).mean())
    is_light = mean_luma > 190.0 and mean_sat < 0.20
    is_dark_mono = mean_luma < 85.0 and mono_frac >= 0.92
    aspect = float(w) / max(1.0, float(h))
    is_icon_shaped = (1.0 / _ICON_MAX_ASPECT) <= aspect <= _ICON_MAX_ASPECT

    # 8-point border sample (4 corners + 4 edge midpoints) for opaque uniform-border plate detection
    pts = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1), (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2)]
    opaque_border = [bgra[py, px, :3].astype(np.float32) for px, py in pts if int(bgra[py, px, 3]) >= 250]
    has_strippable = False
    if len(opaque_border) >= 3:
        arr_b = np.stack(opaque_border, axis=0)
        has_strippable = float(arr_b.std(axis=0).max()) <= 40.0

    # Two-tone knockout plate guard (opaque colored/dark tile containing white lettering)
    opaque_frac = float((a >= 250).mean())
    dark_share = float(((chroma < _MONO_CHROMA_MAX) & (luma < 85.0)).mean())
    light_share = float(((chroma < _MONO_CHROMA_MAX) & (luma > 190.0)).mean())
    is_two_tone_plate = opaque_frac >= 0.60 and (
        (dark_share >= 0.40 and light_share >= 0.01) or (light_share >= 0.40 and dark_share >= 0.01)
    )

    draw_logo_safe = not is_light and not is_dark_mono
    return {
        "ok": True,
        "width": int(w),
        "height": int(h),
        "aspect": round(aspect, 3),
        "mean_luma": round(mean_luma, 1),
        "mean_sat": round(mean_sat, 3),
        "mono_frac": round(mono_frac, 3),
        "is_light": bool(is_light),
        "is_dark_mono": bool(is_dark_mono),
        "is_icon_shaped": bool(is_icon_shaped),
        "has_strippable_border": bool(has_strippable),
        "is_two_tone_plate": bool(is_two_tone_plate),
        "paste_trustworthy": bool(not has_strippable),
        "draw_logo_safe": bool(draw_logo_safe),
    }


def measure_dead_band(blob: bytes) -> dict | None:
    """Detect an unintended flat empty horizontal strip along the bottom edge of a photographic still.

    Direct Python/NumPy port of OpenClips `measureBottomDeadBand` (`single-pass-dead-band.ts`).
    """
    import cv2
    import numpy as np
    arr = np.frombuffer(blob, np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None or bgr.ndim != 3:
        return None
    h, w = bgr.shape[:2]
    if w < 1 or h < 2:
        return None
    luma = 0.299 * bgr[:, :, 2].astype(np.float32) + 0.587 * bgr[:, :, 1].astype(np.float32) + 0.114 * bgr[:, :, 0].astype(np.float32)
    n = min(w, 256)
    xs = [min(w - 1, int(((i + 0.5) * w) / n)) for i in range(n)]

    def _row(y: int) -> np.ndarray:
        vals = np.empty(n, dtype=np.float32)
        for idx, x in enumerate(xs):
            lo, hi = max(0, x - 1), min(w - 1, x + 1)
            vals[idx] = float(luma[y, lo:hi + 1].mean())
        return vals

    run = 0
    while run < h and float(_row(h - 1 - run).std()) < 3.0:
        run += 1
    cut = h - run

    def _reading(band: bool, edge_std: float, cut_cov: float, framed: bool) -> dict:
        return {
            "band": bool(band),
            "fraction": round(run / h, 3),
            "edge_std": round(float(edge_std), 1),
            "cut_coverage": round(float(cut_cov), 2),
            "framed": bool(framed),
            "width": int(w),
            "height": int(h),
        }

    if run == 0 or cut == 0:
        return _reading(False, 0.0, 0.0, False)

    k = max(3, round(h * 0.01))
    kb = min(k, run)
    below = np.zeros(n, dtype=np.float32)
    for y in range(cut, cut + kb):
        below += _row(y) / kb

    edge_std = 0.0
    crosses = np.zeros(n, dtype=bool)
    for y in range(cut - 1, max(-1, cut - k - 1), -1):
        v = _row(y)
        edge_std = max(edge_std, float(v.std()))
        crosses |= (np.abs(v - below) > 12.0)
    cut_cov = float(crosses.mean())

    strip_luma = float(below.mean())
    side_depth = max(1, round(w * 0.005))
    top_depth = min(max(1, round(h * 0.005)), cut)
    left_m = float((np.abs(luma[:cut, :side_depth].mean(axis=1) - strip_luma) <= 12.0).mean()) if cut > 0 else 0.0
    right_m = float((np.abs(luma[:cut, w - side_depth:].mean(axis=1) - strip_luma) <= 12.0).mean()) if cut > 0 else 0.0
    top_vals = np.array([float(luma[:top_depth, x].mean()) for x in xs], dtype=np.float32)
    top_m = float((np.abs(top_vals - strip_luma) <= 12.0).mean()) if top_depth > 0 else 0.0
    framed = left_m >= 0.90 and right_m >= 0.90 and top_m >= 0.90
    band = (run / h) >= 0.08 and edge_std >= 20.0 and cut_cov >= 0.75 and not framed
    return _reading(band, edge_std, cut_cov, framed)


def fit_canvas(blob: bytes, target_px: tuple[int, int]) -> bytes:
    """Resize and cleanly center-crop a raster still to exact `(width, height)` PNG bytes."""
    import cv2
    import numpy as np
    tw, th = int(target_px[0]), int(target_px[1])
    img = cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("cannot decode raster image for fit_canvas")
    sh, sw = img.shape[:2]
    if sw == tw and sh == th:
        ok, out = cv2.imencode(".png", img)
        if ok:
            return out.tobytes()
    scale = max(tw / max(1, sw), th / max(1, sh))
    nw, nh = max(tw, round(sw * scale)), max(th, round(sh * scale))
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_LANCZOS4
    resized = cv2.resize(img, (nw, nh), interpolation=interp)
    x0 = max(0, (nw - tw) // 2)
    y0 = max(0, (nh - th) // 2)
    cropped = resized[y0:y0 + th, x0:x0 + tw]
    ok, out = cv2.imencode(".png", cropped)
    if not ok:
        raise RuntimeError("failed to encode fitted canvas PNG")
    return out.tobytes()


def _trim_rgba(bgra):
    import numpy as np
    h, w = bgra.shape[:2]
    ys, xs = np.where(bgra[:, :, 3] >= 24)
    if len(xs) == 0 or len(ys) == 0:
        return bgra
    pad = max(1, round(min(w, h) * 0.02))
    x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + 1 + pad)
    y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + 1 + pad)
    return bgra[y0:y1, x0:x1].copy()


def _recolor_mono(bgra, rgb: tuple[int, int, int]):
    import numpy as np
    out = bgra.copy()
    r = out[:, :, 2].astype(np.float32)
    g = out[:, :, 1].astype(np.float32)
    b = out[:, :, 0].astype(np.float32)
    a = out[:, :, 3]
    chroma = (np.maximum(np.maximum(r, g), b) - np.minimum(np.minimum(r, g), b)) / 255.0
    mask = (a > 12) & (chroma < _MONO_CHROMA_MAX)
    out[mask, 2] = rgb[0]
    out[mask, 1] = rgb[1]
    out[mask, 0] = rgb[2]
    return out


def opened(blob: bytes):
    """A picture with its transparency as numbers, also out of an icon file, of which the largest picture counts. None when it is none."""
    import io
    import numpy as np
    from PIL import Image
    if not blob:
        return None
    if (found := _decode_rgba(blob)) is not None:
        return found
    try:
        with Image.open(io.BytesIO(blob)) as picture:
            return np.asarray(picture.convert("RGBA"))[:, :, [2, 1, 0, 3]].copy()
    except (OSError, ValueError, SyntaxError):
        return None


def oklab(rgb):
    """Colours, whose last axis is red, green and blue from 0 to 255, in OKLab: there a distance is about what an eye sees."""
    import numpy as np
    c = np.asarray(rgb, np.float32) / 255
    c = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)
    lms = np.cbrt(c @ np.array([[.4122214708, .5363325363, .0514459929], [.2119034982, .6806995451, .1073969566], [.0883024619, .2817188376, .6299787005]], np.float32).T)
    return lms @ np.array([[.2104542553, .7936177850, -.0040720468], [1.9779984951, -2.4285922050, .4505937099], [.0259040371, .7827717662, -.8086757660]], np.float32).T


def on_ground(bgra, ground: tuple[int, int, int], own: tuple[int, int, int] = (255, 255, 255)):
    """A logo as it reads on a ground, with a transparent rest. `own` is the ground on which its owner shows it: what is seen no
    better there needs no help. Black or white parts that would be lost turn over, and so does a logo of one single colour. No other
    part changes, however pale it is, and neither does what a colour holds, such as white letters in a red box. A logo that has a
    lost part all the same gets a quiet plate in its own ground."""
    import cv2
    import numpy as np
    solid, parts, near = bgra[:, :, 3] > 60, bgra[:, :, :3].astype(np.float32), np.ones((5, 5), np.uint8)

    def stands_out(picture, on) -> object:
        c = picture[:, :, :3].astype(np.float32) / 255
        c = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)
        lum, light = .0722 * c[:, :, 0] + .7152 * c[:, :, 1] + .2126 * c[:, :, 2], _srgb_rel_lum(*on)
        return (np.maximum(lum, light) + .05) / (np.minimum(lum, light) + .05)

    def groups(mask) -> tuple:
        """The pieces of a mask, and how much of the edge of each is something else of the logo."""
        count, names = cv2.connectedComponents(mask.astype(np.uint8))
        ring = cv2.dilate(names.astype(np.float32), near).astype(np.int32) * ~mask
        return count, names, np.bincount(ring.ravel(), weights=solid.ravel(), minlength=count) / np.maximum(1, np.bincount(ring.ravel(), minlength=count))

    home, spread, tone = stands_out(bgra, own), parts.max(axis=2) - parts.min(axis=2), parts.mean(axis=2)
    counts = solid & (home >= 2.2)
    if counts.sum() < .35 * solid.sum():     # white on a pale photo: all of it is the logo
        counts = solid
    whole = max(1, int(counts.sum()))

    def unseen(picture, least: float = 2.2) -> object:
        """What an eye loses on the ground: it is about as light, and no other colour either, as red on a dark grey still is."""
        there = stands_out(picture, ground)
        hue = np.linalg.norm((oklab(picture[:, :, 2::-1]) - oklab(np.array(ground)))[:, :, 1:], axis=2)
        return counts & (there < least) & (there < .85 * home) & ((hue < .19) | (there < 1.5) | (least > 2.2))

    def lost(picture) -> float:
        """How much of the logo is lost. A part in the very colour of the ground is gone for everybody, and counts for more."""
        gone = unseen(picture)
        _, names, held = groups(gone)
        gone &= (held < .8)[names]
        same = gone & (np.linalg.norm(oklab(picture[:, :, 2::-1]) - oklab(np.array(ground)), axis=2) < .05)
        return float(gone.sum() + 3 * same.sum()) / whole

    plain = solid & (spread < 24)      # black, white and what lies between: a pale blue is a colour
    hole = solid & (np.abs(parts - np.array(own[::-1], np.float32)).max(axis=2) < 26)      # its own ground shows in it
    out, bright = bgra.copy(), solid & ~hole & ~plain
    if bright.sum() > .85 * max(1, (solid & ~hole).sum()) and float(parts[bright].std(axis=0).max()) < 26:      # one colour, and no other
        if unseen(bgra, 3.0)[bright].mean() < .5:
            return bgra
        out[:, :, :3] = 250 if _srgb_rel_lum(*ground) < .2 else 17
        out[hole, 3] = 0
        return out
    if lost(bgra) < .08:
        return bgra
    count, names, held = groups(plain)
    gone = np.bincount(names.ravel(), weights=unseen(bgra).ravel(), minlength=count) > 0
    turns = plain & (held < .5)[names] & gone[names]     # it stands on the ground itself, and not inside a colour
    soft = (bgra[:, :, 3] > 0) & ~solid & (spread < 60) & (cv2.dilate(turns.astype(np.uint8), near) > 0)
    turned = np.where(tone < 100, 250, np.where(tone > 190, 17, 255 - tone)).astype(np.uint8)
    out[turns | soft, :3] = turned[turns | soft, None]
    if lost(out) < .15:
        return out
    pad = max(6, round(max(bgra.shape[0] * .3, bgra.shape[1] * .07)))     # as much room on each side, and no tight box around a long name
    plate = np.zeros((bgra.shape[0] + 2 * pad, bgra.shape[1] + 2 * pad, 4), np.uint8)
    _round(plate, round(pad * .6), own)
    over, inner = bgra[:, :, 3:].astype(np.float32) / 255, plate[pad:-pad, pad:-pad]
    inner[:, :, :3] = np.round(bgra[:, :, :3] * over + inner[:, :, :3] * (1 - over)).astype(np.uint8)
    return plate


def _round(bgra, corner: int, colour: tuple[int, int, int]) -> None:
    """Fill a picture with one colour, with round corners."""
    import cv2
    (h, w), tone = bgra.shape[:2], (*reversed(colour), 255)
    for a, b in (((corner, 0), (w - corner - 1, h - 1)), ((0, corner), (w - 1, h - corner - 1))):
        cv2.rectangle(bgra, a, b, tone, -1)
    for x in (corner, w - corner - 1):
        for y in (corner, h - corner - 1):
            cv2.circle(bgra, (x, y), corner, tone, -1, cv2.LINE_AA)


def _region_metrics(bgr, x0: int, y0: int, x1: int, y1: int) -> dict:
    import numpy as np
    bh, bw = bgr.shape[:2]
    x0 = max(1, min(bw - 2, int(x0)))
    x1 = max(x0 + 1, min(bw - 1, int(x1)))
    y0 = max(1, min(bh - 2, int(y0)))
    y1 = max(y0 + 1, min(bh - 1, int(y1)))
    patch = bgr[y0:y1, x0:x1].astype(np.float32)
    luma = (0.299 * patch[:, :, 2] + 0.587 * patch[:, :, 1] + 0.114 * patch[:, :, 0]) / 255.0
    gx = np.abs(np.diff(luma, axis=1, prepend=luma[:, :1]))
    gy = np.abs(np.diff(luma, axis=0, prepend=luma[:1, :]))
    edge = gx + gy
    mx = patch.max(axis=2)
    mn = patch.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1.0), 0.0)
    mean_rgb = patch.reshape(-1, 3).mean(axis=0)
    # Check 2x4 sub-tiles so a single headline tail or card border poking into one side isn't averaged away
    ph, pw = edge.shape[:2]
    max_tile_cov = float((edge > _EDGE_HI).mean())
    if ph >= 8 and pw >= 16:
        r_mid = ph // 2
        c_step = max(1, pw // 4)
        for ry0, ry1 in ((0, r_mid), (r_mid, ph)):
            for ci in range(4):
                cx0 = ci * c_step
                cx1 = pw if ci == 3 else min(pw, (ci + 1) * c_step)
                if cx1 > cx0 and ry1 > ry0:
                    cov = float((edge[ry0:ry1, cx0:cx1] > _EDGE_HI).mean())
                    if cov > max_tile_cov:
                        max_tile_cov = cov
    return {
        "edge_density": float(edge.mean()),
        "edge_coverage": float((edge > _EDGE_HI).mean()),
        "max_tile_coverage": max_tile_cov,
        "variance": float(luma.var()),
        "bright_frac": float((luma > 0.85).mean()),
        "sat_mean": float(sat.mean()),
        "mean_luma": float(luma.mean()),
        "ground_rel_lum": _srgb_rel_lum(float(mean_rgb[2]), float(mean_rgb[1]), float(mean_rgb[0])),
    }


def _box_overlap_area(a: list[int] | tuple[int, int, int, int], b: list[int] | tuple[int, int, int, int]) -> int:
    ix0 = max(a[0], b[0])
    iy0 = max(a[1], b[1])
    ix1 = min(a[2], b[2])
    iy1 = min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0
    return int((ix1 - ix0) * (iy1 - iy0))


def detect_text_boxes(bgr, *, min_contrast: float = 34.0) -> list[list[int]]:
    """Detect high-contrast typography, italic serif headlines, badges, and crisp UI/card-header regions with pure OpenCV.

    Zero external OCR dependencies (~5-15 ms on 1080x1350 stills). Preserves thin 1-2px italic serif strokes
    while dropping isolated 1px sensor grain so `composite_logo` avoids placing brand marks on headlines or pills.
    """
    import cv2
    import numpy as np

    if bgr is None or bgr.ndim != 3:
        return []
    bh, bw = bgr.shape[:2]
    if bw < 64 or bh < 64:
        return []
    max_dim = max(bw, bh)
    scale = min(1.0, 960.0 / float(max_dim))
    if scale < 1.0:
        sw, sh = max(64, round(bw * scale)), max(64, round(bh * scale))
        work = cv2.resize(bgr, (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        sw, sh = bw, bh
        work = bgr

    gray = cv2.cvtColor(work, cv2.COLOR_BGR2GRAY)
    grad_k = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    grad = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, grad_k)
    stroke = (grad >= float(min_contrast)).astype(np.uint8) * 255
    # Remove isolated 1-2px sensor speckles without eroding thin italic serif stems (avoid 2x2 MORPH_OPEN)
    n_cc, labels, stats, _ = cv2.connectedComponentsWithStats(stroke, connectivity=8)
    if n_cc > 1:
        tiny = stats[:, cv2.CC_STAT_AREA] < 3
        tiny[0] = False
        if bool(tiny.any()):
            stroke[tiny[labels]] = 0

    # Dilate primarily horizontally so adjacent characters merge into crisp word/line boxes
    kx = max(9, round(sw * 0.018))
    ky = max(3, round(sh * 0.005))
    dil_k = cv2.getStructuringElement(cv2.MORPH_RECT, (kx, ky))
    merged = cv2.dilate(stroke, dil_k, iterations=1)

    contours, _ = cv2.findContours(merged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_w = max(12, round(sw * 0.022))
    min_h = max(7, round(sh * 0.010))
    pad = max(6, round(min(bw, bh) * 0.010))
    inv = 1.0 / scale
    boxes: list[list[int]] = []
    canvas_area = float(sw * sh)
    for cnt in contours:
        rx, ry, rw, rh = cv2.boundingRect(cnt)
        if rw < min_w or rh < min_h:
            continue
        if (rw * rh) > 0.45 * canvas_area:
            continue
        roi_stroke = stroke[ry:ry + rh, rx:rx + rw]
        density = float(roi_stroke.mean()) / 255.0
        if density < 0.04 or density > 0.90:
            continue
        roi_gray = gray[ry:ry + rh, rx:rx + rw]
        spread = float(np.percentile(roi_gray, 95) - np.percentile(roi_gray, 5))
        if spread < 45.0:
            continue
        x0 = max(0, round(rx * inv) - pad)
        y0 = max(0, round(ry * inv) - pad)
        x1 = min(bw, round((rx + rw) * inv) + pad)
        y1 = min(bh, round((ry + rh) * inv) + pad)
        boxes.append([int(x0), int(y0), int(x1), int(y1)])
    return boxes


def _draw_rounded_pill(canvas_bgr, box: tuple[int, int, int, int], rgb: tuple[int, int, int], alpha: float) -> None:
    import cv2
    import numpy as np
    x0, y0, x1, y1 = box
    bh, bw = canvas_bgr.shape[:2]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(bw, x1), min(bh, y1)
    pw, ph = x1 - x0, y1 - y0
    if pw <= 2 or ph <= 2:
        return
    rad = max(4, min(pw // 2, ph // 2, round(min(pw, ph) * 0.28)))
    mask = np.zeros((ph, pw), dtype=np.uint8)
    cv2.rectangle(mask, (rad, 0), (pw - rad - 1, ph - 1), 255, -1)
    cv2.rectangle(mask, (0, rad), (pw - 1, ph - rad - 1), 255, -1)
    for cx, cy in ((rad, rad), (pw - rad - 1, rad), (rad, ph - rad - 1), (pw - rad - 1, ph - rad - 1)):
        cv2.circle(mask, (cx, cy), rad, 255, -1, lineType=cv2.LINE_AA)
    a_f = (mask.astype(np.float32) / 255.0) * float(alpha)
    roi = canvas_bgr[y0:y1, x0:x1].astype(np.float32)
    fill = np.array([rgb[2], rgb[1], rgb[0]], dtype=np.float32)
    blended = roi * (1.0 - a_f[:, :, None]) + fill[None, None, :] * a_f[:, :, None]
    canvas_bgr[y0:y1, x0:x1] = np.clip(blended, 0, 255).astype(np.uint8)


def _boxes_overlap(a: list[int] | tuple[int, int, int, int], b: list[int] | tuple[int, int, int, int]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _detect_centered_layout(text_boxes: list[list[int]], bw: int, bh: int) -> bool:
    """True when prominent detected typography forms horizontally centered line(s) on the canvas."""
    if not text_boxes or bw <= 0 or bh <= 0:
        return False
    # Exclude giant photo/foliage contours and full-width edge bands before grouping text words into lines
    word_boxes = [
        b for b in text_boxes
        if (b[3] - b[1]) <= bh * 0.14
        and not (b[0] <= 2 and b[2] >= bw - 2)
    ]
    if not word_boxes:
        return False
    sorted_boxes = sorted(word_boxes, key=lambda b: (b[1], b[0]))
    lines: list[list[int]] = []
    max_word_gap = max(24.0, bw * 0.12)
    for b in sorted_boxes:
        bx0, by0, bx1, by1 = b
        bh_b = max(1, by1 - by0)
        b_cy = (by0 + by1) * 0.5
        merged = False
        for ln in lines:
            lh_l = max(1, ln[3] - ln[1])
            l_cy = (ln[1] + ln[3]) * 0.5
            same_row = abs(b_cy - l_cy) <= max(bh * 0.025, min(bh_b, lh_l) * 0.75)
            close_x = (bx0 - ln[2]) <= max_word_gap and (ln[0] - bx1) <= max_word_gap
            if same_row and close_x:
                ln[0] = min(ln[0], bx0)
                ln[1] = min(ln[1], by0)
                ln[2] = max(ln[2], bx1)
                ln[3] = max(ln[3], by1)
                merged = True
                break
        if not merged:
            lines.append([bx0, by0, bx1, by1])

    # Keep only text-line-proportioned spans that are not glued to one canvas border
    clean_lines = [
        ln for ln in lines
        if (ln[2] - ln[0]) >= bw * 0.18
        and (ln[3] - ln[1]) <= bh * 0.16
        and ((ln[2] - ln[0]) / max(1.0, float(ln[3] - ln[1]))) >= 1.5
        and not ((ln[0] <= 2) != (ln[2] >= bw - 2))
    ]
    if not clean_lines:
        return False
    centered_lines = [
        ln for ln in clean_lines
        if abs(((ln[0] + ln[2]) * 0.5) - (bw * 0.5)) <= bw * 0.085
        and abs(ln[0] - (bw - ln[2])) <= bw * 0.16
    ]
    return len(centered_lines) >= max(1, (len(clean_lines) + 1) // 2)


def _apply_soft_logo_shadow(canvas_bgr, scaled_bgra, box: list[int], dark_shadow: bool = True) -> None:
    """Render a subtle soft optical drop-shadow behind a transparent monochrome mark without a boxy pill."""
    import cv2
    import numpy as np
    bh, bw = canvas_bgr.shape[:2]
    x0, y0, x1, y1 = box
    lh, lw = scaled_bgra.shape[:2]
    pad = max(8, round(min(lw, lh) * 0.25))
    sx0, sy0 = max(0, x0 - pad), max(0, y0 - pad)
    sx1, sy1 = min(bw, x1 + pad), min(bh, y1 + pad)
    pw, ph = sx1 - sx0, sy1 - sy0
    if pw <= 2 or ph <= 2:
        return
    mask = np.zeros((ph, pw), dtype=np.float32)
    ox = x0 - sx0
    oy = y0 - sy0 + max(1, round(lh * 0.04))
    ry0, ry1 = max(0, oy), min(ph, oy + lh)
    rx0, rx1 = max(0, ox), min(pw, ox + lw)
    ay0, ax0 = ry0 - oy, rx0 - ox
    if ry1 > ry0 and rx1 > rx0:
        mask[ry0:ry1, rx0:rx1] = scaled_bgra[ay0:ay0 + (ry1 - ry0), ax0:ax0 + (rx1 - rx0), 3].astype(np.float32) / 255.0
    k = max(5, (round(lh * 0.28) // 2) * 2 + 1)
    blurred = cv2.GaussianBlur(mask, (k, k), 0)
    strength = np.clip(blurred * 0.42, 0.0, 0.48)[:, :, None]
    roi = canvas_bgr[sy0:sy1, sx0:sx1].astype(np.float32)
    shadow_col = np.array([10.0, 10.0, 12.0] if dark_shadow else [248.0, 248.0, 246.0], dtype=np.float32)
    canvas_bgr[sy0:sy1, sx0:sx1] = np.clip(roi * (1.0 - strength) + shadow_col[None, None, :] * strength, 0, 255).astype(np.uint8)


def _corner_variants_for(
    name: str,
    *,
    sl: int,
    st: int,
    sr: int,
    sb: int,
    mid_x: int,
    target_w: int,
    target_h: int,
    inset_x: int,
    inset_y: int,
    tuck_x: int,
    tuck_y: int,
    upper_text_top: int | None,
) -> list[list[int]]:
    if name == "top-right":
        primary = [sr - inset_x - target_w, st + inset_y, sr - inset_x, st + inset_y + target_h]
        tucked = [sr - tuck_x - target_w, st + tuck_y, sr - tuck_x, st + tuck_y + target_h]
    elif name == "top-left":
        primary = [sl + inset_x, st + inset_y, sl + inset_x + target_w, st + inset_y + target_h]
        tucked = [sl + tuck_x, st + tuck_y, sl + tuck_x + target_w, st + tuck_y + target_h]
    elif name == "bottom-left":
        primary = [sl + inset_x, sb - inset_y - target_h, sl + inset_x + target_w, sb - inset_y]
        tucked = [sl + tuck_x, sb - tuck_y - target_h, sl + tuck_x + target_w, sb - tuck_y]
    elif name == "bottom-right":
        primary = [sr - inset_x - target_w, sb - inset_y - target_h, sr - inset_x, sb - inset_y]
        tucked = [sr - tuck_x - target_w, sb - tuck_y - target_h, sr - tuck_x, sb - tuck_y]
    elif name == "top-center":
        primary = [mid_x, st + inset_y, mid_x + target_w, st + inset_y + target_h]
        tucked = [mid_x, st + tuck_y, mid_x + target_w, st + tuck_y + target_h]
        variants = [primary]
        # When a centered headline begins well below the top safe margin, offer an optically balanced header slot above it;
        # when it starts tight against the top safe margin, lead with the tucked position for maximum breathing room.
        if upper_text_top is not None:
            gap = max(24, round(target_h * 0.90))
            max_y = min(st + round((sb - st) * 0.14), upper_text_top - gap - target_h)
            if max_y > st + inset_y + 12:
                aligned_y = st + inset_y + round((max_y - (st + inset_y)) * 0.55)
                variants.insert(0, [mid_x, aligned_y, mid_x + target_w, aligned_y + target_h])
            elif (upper_text_top - (st + inset_y + target_h)) < round(target_h * 0.7) and tucked != primary:
                return [tucked, primary]
        if tucked != primary:
            variants.append(tucked)
        return variants
    else:  # bottom-center
        primary = [mid_x, sb - inset_y - target_h, mid_x + target_w, sb - inset_y]
        tucked = [mid_x, sb - tuck_y - target_h, mid_x + target_w, sb - tuck_y]
    return [primary] if primary == tucked else [primary, tucked]


def _parse_hex_rgb(raw: str | None) -> tuple[int, int, int] | None:
    if not isinstance(raw, str):
        return None
    clean = raw.strip().lstrip("#")
    if len(clean) == 6 and all(c in "0123456789abcdefABCDEF" for c in clean):
        return (int(clean[0:2], 16), int(clean[2:4], 16), int(clean[4:6], 16))
    return None


def composite_logo(
    canvas_blob: bytes,
    logo_blob: bytes,
    *,
    corner: str = "auto",
    safe_box: list[int] | None = None,
    avoid_boxes: list[list[int]] | None = None,
    exclude_corners: list[str] | tuple[str, ...] | None = None,
    avoid_text: bool = True,
    max_width_pct: float = 0.22,
    max_height_pct: float = 0.085,
    pill_bg: str | tuple[int, int, int] | None = None,
) -> tuple[bytes, dict]:
    """Composite a pixel-true raster brand logo onto `canvas_blob` with text-mask, corner calmness & contrast protection.

    1. Trims transparent margin cleanly and inspects monochrome / light / two-tone properties.
    2. Avoids detected faces (via `adapters.face`), caller `avoid_boxes` (e.g. platform covered zones),
       and high-contrast typography / badge / card-border regions (`detect_text_boxes`).
    3. Scores candidate corners (plus compact edge-tucked variants and center-margin fallbacks when all
       primary corners collide) by text clearance + sub-tile calmness + contrast, honoring explicit
       `corner` when unobstructed and not excluded via `exclude_corners`.
    4. Applies contrast-aware legibility rescue:
       - Dark monochrome on dark corner -> crisp off-white recolor (`rgb(245, 245, 245)`)
       - Light monochrome on light corner -> crisp obsidian recolor (`rgb(22, 22, 22)`)
       - Multi-color or busy/low-contrast corner -> compact subtle opposite-tone rounded pill hugging mark
    Returns `(png_bytes, info_dict)` where `info_dict` includes `paste_box`, `corner`, `contrast_ratio`,
    `aid_applied`, `text_overlap_frac`, `text_boxes_count`, and `ranked_corners`.
    """
    import cv2
    import numpy as np
    from adapters import face as face_adapter

    bgr = cv2.imdecode(np.frombuffer(canvas_blob, np.uint8), cv2.IMREAD_COLOR)
    logo_raw = _decode_rgba(logo_blob)
    if bgr is None or logo_raw is None:
        raise ValueError("cannot decode canvas or logo image for composite_logo")
    bh, bw = bgr.shape[:2]
    info = inspect_logo(logo_blob)
    trimmed = _trim_rgba(logo_raw)
    lh, lw = trimmed.shape[:2]
    if lw < 1 or lh < 1:
        raise ValueError("logo has zero opaque dimensions")

    short_side = min(bw, bh)
    if safe_box and len(safe_box) == 4:
        sl, st, sr, sb = [int(v) for v in safe_box]
    else:
        mx = max(16, round(bw * 0.04))
        my = max(16, round(bh * 0.04))
        sl, st, sr, sb = mx, my, bw - mx, bh - my
    sl, st = max(8, sl), max(8, st)
    sr, sb = min(bw - 8, sr), min(bh - 8, sb)
    fw, fh = max(32, sr - sl), max(32, sb - st)

    aspect = lw / max(1.0, lh)
    if info.get("is_icon_shaped"):
        target_h = max(24, round(bh * min(0.075, max_height_pct)))
        target_w = round(target_h * aspect)
    elif aspect > 4.0:
        # Wide wordmark: protect legibility height floor while staying inside max width
        target_w = round(bw * min(0.28, max(max_width_pct, 0.24)))
        target_h = max(22, round(target_w / aspect))
        target_w = min(round(fw * 0.34), round(target_h * aspect))
    else:
        target_w = round(bw * max(0.08, min(0.32, max_width_pct)))
        target_h = round(target_w / aspect)
        cap_h = max(24, round(bh * max_height_pct))
        if target_h > cap_h:
            target_h = cap_h
            target_w = max(18, round(target_h * aspect))
    target_w = max(18, min(fw - 8, int(target_w)))
    target_h = max(16, min(fh - 8, int(target_h)))

    scaled = cv2.resize(trimmed, (target_w, target_h), interpolation=cv2.INTER_AREA if target_w < lw else cv2.INTER_LANCZOS4)
    # Compute ink relative luminance & fast luma from solid pixels
    solid = scaled[:, :, 3] >= 128
    if solid.any():
        ink_r = float(scaled[:, :, 2][solid].mean())
        ink_g = float(scaled[:, :, 1][solid].mean())
        ink_b = float(scaled[:, :, 0][solid].mean())
    else:
        ink_r = ink_g = ink_b = 128.0
    ink_rel_lum = _srgb_rel_lum(ink_r, ink_g, ink_b)
    ink_fast_lum = (0.299 * ink_r + 0.587 * ink_g + 0.114 * ink_b) / 255.0

    # Gather blocked avoid boxes (detected face + caller avoid_boxes, e.g. YouTube timestamp badge)
    blocked: list[list[int]] = []
    pad_avoid = max(8, round(short_side * 0.02))
    try:
        face_box = face_adapter.detect_face_box(bgr)
    except Exception:
        face_box = None
    if isinstance(face_box, dict) and all(k in face_box for k in ("x", "y", "w", "h")):
        fx, fy, fw_f, fh_f = int(face_box["x"]), int(face_box["y"]), int(face_box["w"]), int(face_box["h"])
        blocked.append([max(0, fx - pad_avoid), max(0, fy - pad_avoid), min(bw, fx + fw_f + pad_avoid), min(bh, fy + fh_f + pad_avoid)])
    for box in avoid_boxes or ():
        if isinstance(box, (list, tuple)) and len(box) == 4:
            blocked.append([int(v) for v in box])

    text_boxes = detect_text_boxes(bgr) if avoid_text else []
    centered_layout = _detect_centered_layout(text_boxes, bw, bh)
    upper_text_boxes = [b for b in text_boxes if b[1] >= st and b[1] < st + round(fh * 0.45) and (b[2] - b[0]) >= bw * 0.14]
    upper_text_top = min((b[1] for b in upper_text_boxes), default=None)

    inset_x = max(12, round(short_side * 0.02)) if safe_box else 0
    inset_y = max(12, round(short_side * 0.02)) if safe_box else 0
    tuck_x = max(6, round(short_side * 0.008)) if safe_box else 0
    tuck_y = max(6, round(short_side * 0.008)) if safe_box else 0
    mid_x = sl + max(0, (fw - target_w) // 2)

    primary_names = ("top-center", "top-right", "top-left", "bottom-center", "bottom-left", "bottom-right") if centered_layout else ("top-right", "top-left", "bottom-left", "bottom-right")
    fallback_names = () if centered_layout else ("top-center", "bottom-center")
    all_names = primary_names + fallback_names
    requested_raw = str(corner or "auto").strip().lower()
    excluded = {str(c).strip().lower() for c in (exclude_corners or ()) if isinstance(c, str) and c.strip()}

    can_recolor = (not info.get("is_two_tone_plate")) and (bool(info.get("is_light")) or bool(info.get("is_dark_mono")))
    logo_area = float(max(1, target_w * target_h))
    scored: dict[str, tuple[float, bool, float, list[int], dict]] = {}
    for cname in all_names:
        best_tuple: tuple[float, bool, float, list[int], dict] | None = None
        variants = _corner_variants_for(
            cname,
            sl=sl, st=st, sr=sr, sb=sb, mid_x=mid_x,
            target_w=target_w, target_h=target_h,
            inset_x=inset_x, inset_y=inset_y, tuck_x=tuck_x, tuck_y=tuck_y,
            upper_text_top=upper_text_top,
        )
        for v_idx, cand in enumerate(variants):
            overlaps = any(_boxes_overlap(cand, av) for av in blocked)
            txt_area = sum(_box_overlap_area(cand, tb) for tb in text_boxes)
            txt_frac = min(1.0, float(txt_area) / logo_area)
            m = _region_metrics(bgr, cand[0], cand[1], cand[2], cand[3])
            contrast_pen = 0.0 if can_recolor else 0.25 * (1.0 - min(1.0, abs(m["mean_luma"] - ink_fast_lum) * 2.0))
            bottom_bias = 0.04 if cname.startswith("bottom") else 0.0
            if cname.endswith("center"):
                if centered_layout:
                    center_bias = -0.12 if cname == "top-center" else -0.10
                elif requested_raw == cname:
                    center_bias = 0.0
                else:
                    center_bias = 0.14
            else:
                center_bias = 0.0
            tuck_bias = 0.015 if v_idx > 0 else 0.0
            score = (
                3.0 * m["edge_density"]
                + 1.6 * m["max_tile_coverage"]
                + 2.0 * m["variance"]
                + 0.05 * m["sat_mean"]
                + 4.5 * txt_frac
                + contrast_pen
                + bottom_bias
                + center_bias
                + tuck_bias
            )
            tup = (score, overlaps, txt_frac, cand, m)
            # Only switch from primary inset to tucked variant if it genuinely reduces overlap or busyness
            if best_tuple is None:
                best_tuple = tup
            elif (not overlaps and best_tuple[1]) or (overlaps == best_tuple[1] and score + 0.04 < best_tuple[0]):
                best_tuple = tup
        assert best_tuple is not None
        scored[cname] = best_tuple

    def _rank_key(c: str) -> tuple[int, int, float]:
        sc, hit, txt_f, _, _ = scored[c]
        if centered_layout:
            tie_bonus = -0.03 if c == "top-center" else (-0.02 if c == "bottom-center" else 0.0)
        else:
            tie_bonus = -0.015 if c == "top-right" else 0.0
        heavy_txt = 1 if txt_f >= 0.08 else 0
        return (1 if hit else 0, heavy_txt, sc + tie_bonus)

    eligible_primary = [c for c in primary_names if c not in excluded]
    eligible_fallback = [c for c in fallback_names if c not in excluded]
    eligible_all = eligible_primary + eligible_fallback
    if not eligible_all:
        eligible_all = list(primary_names)
        eligible_primary = list(primary_names)

    # Prefer unobstructed, text-free primary slots; open center fallbacks only when every primary corner collides
    clean_primary = [c for c in eligible_primary if not scored[c][1] and scored[c][2] < 0.08]
    if clean_primary:
        auto_pool = clean_primary
    else:
        clean_any = [c for c in eligible_all if not scored[c][1] and scored[c][2] < 0.08]
        if clean_any:
            auto_pool = clean_any
        else:
            unblocked = [c for c in eligible_all if not scored[c][1]]
            auto_pool = unblocked or eligible_all

    requested_corner = requested_raw if requested_raw in scored else "auto"
    chosen_corner = requested_corner
    corner_overridden = False
    if chosen_corner != "auto":
        _, hit, txt_f, _, _ = scored[chosen_corner]
        # Honor an explicit non-auto slot unless excluded, blocked by a face/UI zone, or heavily colliding with text
        if chosen_corner in excluded or hit or (avoid_text and txt_f >= 0.20):
            chosen_corner = min(auto_pool, key=_rank_key)
            corner_overridden = chosen_corner != requested_corner
    else:
        chosen_corner = min(auto_pool, key=_rank_key)

    ranked_corners = sorted(eligible_all, key=_rank_key)
    _, _, chosen_txt_frac, box, metrics = scored[chosen_corner]
    ground_lum = metrics["ground_rel_lum"]
    contrast = _wcag_contrast(ink_rel_lum, ground_lum)
    aid_applied = "none"

    can_recolor_mono = (not info.get("is_two_tone_plate")) and (bool(info.get("is_light")) or bool(info.get("is_dark_mono")))
    if can_recolor_mono and contrast < _WCAG_RECOLOR_TARGET:
        light_lum = _srgb_rel_lum(245, 245, 245)
        dark_lum = _srgb_rel_lum(22, 22, 22)
        light_c = _wcag_contrast(light_lum, ground_lum)
        dark_c = _wcag_contrast(dark_lum, ground_lum)
        if light_c >= dark_c and light_c > contrast + 0.4:
            scaled = _recolor_mono(scaled, (245, 245, 245))
            ink_rel_lum = light_lum
            contrast = light_c
            aid_applied = "recolor-light"
        elif dark_c > light_c and dark_c > contrast + 0.4:
            scaled = _recolor_mono(scaled, (22, 22, 22))
            ink_rel_lum = dark_lum
            contrast = dark_c
            aid_applied = "recolor-dark"

    out_bgr = bgr.copy()
    pill_box: list[int] | None = None
    explicit_rgb = pill_bg if isinstance(pill_bg, tuple) else _parse_hex_rgb(pill_bg)
    needs_pill = (explicit_rgb is not None) or (contrast < _WCAG_PILL_TARGET) or (
        not can_recolor_mono and metrics["edge_density"] > 0.14 and contrast < 5.0
    )
    if needs_pill:
        if explicit_rgb is not None:
            fill_rgb = explicit_rgb
        else:
            # Choose high-contrast opposite tone hugging the logo cleanly
            light_c = _wcag_contrast(ink_rel_lum, _srgb_rel_lum(248, 248, 246))
            dark_c = _wcag_contrast(ink_rel_lum, _srgb_rel_lum(16, 18, 22))
            fill_rgb = (248, 248, 246) if light_c >= dark_c else (16, 18, 22)
        pad_x = max(10, round(target_h * 0.34))
        pad_y = max(6, round(target_h * 0.22))
        # Keep logo centered cleanly inside pill without leaving safe_box
        shift_x = 0
        if box[0] - pad_x < sl:
            shift_x = sl - (box[0] - pad_x)
        elif box[2] + pad_x > sr:
            shift_x = sr - (box[2] + pad_x)
        shift_y = 0
        if box[1] - pad_y < st:
            shift_y = st - (box[1] - pad_y)
        elif box[3] + pad_y > sb:
            shift_y = sb - (box[3] + pad_y)
        box = [box[0] + shift_x, box[1] + shift_y, box[2] + shift_x, box[3] + shift_y]
        pill_box = [box[0] - pad_x, box[1] - pad_y, box[2] + pad_x, box[3] + pad_y]
        _draw_rounded_pill(out_bgr, tuple(pill_box), fill_rgb, alpha=0.90)
        contrast = _wcag_contrast(ink_rel_lum, _srgb_rel_lum(*fill_rgb))
        aid_applied = "pill"
    elif can_recolor_mono and (metrics["edge_density"] > 0.08 or contrast < 6.5):
        _apply_soft_logo_shadow(out_bgr, scaled, box, dark_shadow=(ink_rel_lum > 0.35))
        if aid_applied == "none":
            aid_applied = "soft-shadow"

    x0, y0, x1, y1 = box
    a_ch = scaled[:, :, 3:4].astype(np.float32) / 255.0
    roi = out_bgr[y0:y1, x0:x1].astype(np.float32)
    fg = scaled[:, :, :3].astype(np.float32)
    out_bgr[y0:y1, x0:x1] = np.clip(roi * (1.0 - a_ch) + fg * a_ch, 0, 255).astype(np.uint8)
    ok, png_out = cv2.imencode(".png", out_bgr)
    if not ok:
        raise RuntimeError("failed to encode composited logo PNG")
    return png_out.tobytes(), {
        "corner": chosen_corner,
        "requested_corner": requested_corner,
        "corner_overridden": corner_overridden,
        "paste_box": [int(x0), int(y0), int(x1), int(y1)],
        "pill_box": pill_box,
        "logo_width": int(target_w),
        "logo_height": int(target_h),
        "contrast_ratio": round(float(contrast), 2),
        "aid_applied": aid_applied,
        "edge_density": round(float(metrics["edge_density"]), 3),
        "text_overlap_frac": round(float(chosen_txt_frac), 3),
        "text_boxes_count": int(len(text_boxes)),
        "centered_layout": bool(centered_layout),
        "ranked_corners": ranked_corners,
    }


LETTERBOX_LUMA_MAX = 8.0
LETTERBOX_MIN_FRAC = 0.03
LETTERBOX_MIN_HEIGHT = 64


def detect_letterbox_bands(
    source: bytes | Path | str,
    *,
    luma_max: float = LETTERBOX_LUMA_MAX,
    min_frac: float = LETTERBOX_MIN_FRAC,
    min_height: int = LETTERBOX_MIN_HEIGHT,
) -> dict:
    """Scan an image for full-width near-black letterbox bands at top or bottom.

    Flags when contiguous top or bottom rows with full-width mean grey <= `luma_max` (and 95th
    percentile <= `luma_max * 2.5`) exceed `min_frac` of image height on images >= `min_height` px.
    """
    import cv2
    import numpy as np

    try:
        if isinstance(source, (bytes, bytearray)):
            buf = np.frombuffer(source, dtype=np.uint8)
            img = cv2.imdecode(buf, cv2.IMREAD_GRAYSCALE)
        else:
            img = cv2.imread(str(source), cv2.IMREAD_GRAYSCALE)
    except Exception:
        return {"flagged": False, "top_frac": 0.0, "bottom_frac": 0.0}
    if img is None or img.ndim != 2:
        return {"flagged": False, "top_frac": 0.0, "bottom_frac": 0.0}
    h, w = int(img.shape[0]), int(img.shape[1])
    if h < int(min_height) or w < 32:
        return {"flagged": False, "top_frac": 0.0, "bottom_frac": 0.0}

    row_mean = img.mean(axis=1)
    row_p95 = np.percentile(img, 95, axis=1)
    # Require both near-black mean and uniformly dark across the full width (avoids dark-ground illustrations
    # that still hold bright elements inside top/bottom margins).
    is_black_row = (row_mean <= float(luma_max)) & (row_p95 <= float(luma_max) * 2.5)
    # Guard against entirely solid-black synthetic placeholder images (non-black interior must exist).
    if bool(np.all(is_black_row)):
        return {"flagged": False, "top_frac": 0.0, "bottom_frac": 0.0}

    top_rows = 0
    for dark in is_black_row:
        if dark:
            top_rows += 1
        else:
            break
    bot_rows = 0
    for dark in is_black_row[::-1]:
        if dark:
            bot_rows += 1
        else:
            break

    top_frac = round(top_rows / float(h), 4)
    bottom_frac = round(bot_rows / float(h), 4)
    flagged = (top_frac > float(min_frac)) or (bottom_frac > float(min_frac))
    out: dict = {"flagged": flagged, "top_frac": top_frac, "bottom_frac": bottom_frac}
    if flagged:
        edges = []
        if top_frac > float(min_frac):
            edges.append(f"top {top_frac * 100:.1f}%")
        if bottom_frac > float(min_frac):
            edges.append(f"bottom {bottom_frac * 100:.1f}%")
        out["reason"] = f"full-width near-black letterbox band detected ({', '.join(edges)} of frame height)"
    return out


def _decode_bgr_opaque(blob: bytes, *, context: str):
    """Decode raster image bytes to upright 8-bit 3-channel BGR, compositing alpha on white."""
    import cv2
    import numpy as np

    if not isinstance(blob, (bytes, bytearray)) or not blob:
        raise ValueError(f"empty image bytes for {context}")
    raw = np.frombuffer(blob, np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_UNCHANGED)
    if img is None:
        raise ValueError(f"cannot decode image bytes for {context}")
    if img.ndim == 3 and img.shape[2] == 4:
        if img.dtype == np.uint16:
            img = (img / 257).astype(np.uint8)
        elif img.dtype != np.uint8:
            img = np.clip(img, 0, 255).astype(np.uint8)
        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
        bgr = np.clip(img[:, :, :3].astype(np.float32) * alpha + 255.0 * (1.0 - alpha), 0, 255).astype(np.uint8)
    else:
        bgr = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if bgr is None or bgr.ndim != 3 or bgr.shape[0] <= 0 or bgr.shape[1] <= 0:
        raise ValueError(f"invalid decoded image shape for {context}")
    return bgr


def images_to_pdf(image_blobs: list[bytes], *, jpeg_quality: int = 94) -> bytes:
    """Pack a non-empty list of raster image blobs into a valid PDF 1.4 multi-page document.

    Pure Python stdlib + OpenCV writer (`$0`, zero extra dependencies). Each image becomes one
    full-bleed page sized to its exact pixel dimensions in PDF points (`72 pt/in`, exact aspect
    ratio preserved for LinkedIn Document carousels). RGBA images composite cleanly over white.
    """
    import cv2

    if not image_blobs:
        raise ValueError("images_to_pdf requires at least one image")
    quality = max(1, min(100, int(jpeg_quality)))

    pages: list[tuple[int, int, bytes]] = []
    for idx, blob in enumerate(image_blobs):
        bgr = _decode_bgr_opaque(blob, context=f"images_to_pdf[{idx}]")
        h, w = int(bgr.shape[0]), int(bgr.shape[1])
        ok, enc = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:
            raise RuntimeError(f"failed to encode JPEG for PDF page {idx}")
        pages.append((w, h, enc.tobytes()))

    page_ids = [3 + i * 3 for i in range(len(pages))]
    objects: list[tuple[int, bytes]] = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (
            2,
            f"<< /Type /Pages /Kids [{' '.join(f'{pid} 0 R' for pid in page_ids)}] /Count {len(pages)} >>".encode("ascii"),
        ),
    ]
    for i, (w, h, jpg) in enumerate(pages):
        page_id = 3 + i * 3
        img_id = 4 + i * 3
        content_id = 5 + i * 3
        objects.append((
            page_id,
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] "
                f"/Resources << /XObject << /Im0 {img_id} 0 R >> >> /Contents {content_id} 0 R >>"
            ).encode("ascii"),
        ))
        objects.append((
            img_id,
            (
                f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpg)} >>\nstream\n"
            ).encode("ascii") + jpg + b"\nendstream",
        ))
        draw_cmd = f"q\n{w} 0 0 {h} 0 0 cm\n/Im0 Do\nQ\n".encode("ascii")
        objects.append((
            content_id,
            f"<< /Length {len(draw_cmd)} >>\nstream\n".encode("ascii") + draw_cmd + b"\nendstream",
        ))

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for obj_id, body in objects:
        offsets.append(len(out))
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    total_entries = len(offsets) + 1
    out.extend(f"xref\n0 {total_entries}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {total_entries} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


_CALM_ZONE_SPECS: tuple[tuple[str, tuple[float, float, float, float]], ...] = (
    ("top", (0.05, 0.04, 0.95, 0.34)),
    ("bottom", (0.05, 0.66, 0.95, 0.96)),
    ("left", (0.04, 0.08, 0.44, 0.92)),
    ("right", (0.56, 0.08, 0.96, 0.92)),
    ("top-center", (0.22, 0.04, 0.78, 0.30)),
    ("top-left", (0.04, 0.04, 0.44, 0.32)),
    ("top-right", (0.56, 0.04, 0.96, 0.32)),
    ("bottom-center", (0.22, 0.70, 0.78, 0.96)),
)


def _extract_dominant_hex(bgr, *, max_colors: int = 3, min_dist: float = 38.0) -> list[str]:
    """Deterministic quantized RGB histogram returning up to `max_colors` distinct `#rrggbb` hexes."""
    import cv2
    import numpy as np

    h, w = bgr.shape[:2]
    scale = min(1.0, 96.0 / float(max(w, h)))
    if scale < 1.0:
        small = cv2.resize(bgr, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
    else:
        small = bgr
    rgb = small[:, :, ::-1].reshape(-1, 3)
    if len(rgb) == 0:
        return []
    q = (rgb >> 3).astype(np.int32)
    keys = (q[:, 0] << 10) | (q[:, 1] << 5) | q[:, 2]
    uniq_keys, counts = np.unique(keys, return_counts=True)
    order = np.lexsort((uniq_keys, -counts))

    picked: list[tuple[float, float, float]] = []
    for idx in order[:24]:
        k = uniq_keys[idx]
        mean_c = rgb[keys == k].mean(axis=0)
        cand = (float(mean_c[0]), float(mean_c[1]), float(mean_c[2]))
        if all(
            math.sqrt((cand[0] - p[0]) ** 2 + (cand[1] - p[1]) ** 2 + (cand[2] - p[2]) ** 2) >= min_dist
            for p in picked
        ):
            picked.append(cand)
            if len(picked) >= max_colors:
                break
    return [f"#{round(r):02x}{round(g):02x}{round(b):02x}" for r, g, b in picked]


def describe_image_local(blob: bytes) -> dict:
    """`$0` deterministic local visual analyzer for Cast images and References.

    Computes geometry, grayscale polarity, dominant hex palette, YuNet face detection, calmest
    text/logo zones (by Laplacian/Sobel edge energy and face clearance), recommended light/dark
    theme, and a concise `< 120`-char one-line summary with zero paid API calls.
    """
    import cv2
    import numpy as np
    from adapters import face as face_adapter

    bgr = _decode_bgr_opaque(blob, context="describe_image_local")
    height, width = int(bgr.shape[0]), int(bgr.shape[1])
    cut = math.gcd(width, height)
    shape = f"{width // cut}:{height // cut}"
    stands = "tall" if height > width else "wide" if width > height else "square"

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    mean_luma = round(float(gray.mean()), 1)
    if mean_luma >= 165.0:
        polarity = "light"
    elif mean_luma <= 95.0:
        polarity = "dark"
    else:
        polarity = "mixed"
    recommended_theme = "light" if polarity == "light" else "dark"

    dominant_hex = _extract_dominant_hex(bgr, max_colors=3)

    try:
        raw_face = face_adapter.detect_face_box(bgr)
    except Exception:
        raw_face = None
    face_box: dict | None = (
        dict(raw_face) if isinstance(raw_face, dict) and all(k in raw_face for k in ("x", "y", "w", "h")) else None
    )
    has_face = face_box is not None

    face_norm: tuple[float, float, float, float] | None = None
    if face_box is not None:
        fx, fy = float(face_box["x"]), float(face_box["y"])
        fw, fh = float(face_box["w"]), float(face_box["h"])
        pad_x, pad_y = fw * 0.10, fh * 0.12
        face_norm = (
            max(0.0, (fx - pad_x) / width),
            max(0.0, (fy - pad_y) / height),
            min(1.0, (fx + fw + pad_x) / width),
            min(1.0, (fy + fh + pad_y) / height),
        )

    work_scale = min(1.0, 360.0 / float(max(width, height)))
    if work_scale < 1.0:
        work_gray = cv2.resize(
            gray,
            (max(16, round(width * work_scale)), max(16, round(height * work_scale))),
            interpolation=cv2.INTER_AREA,
        )
    else:
        work_gray = gray
    wh, ww = int(work_gray.shape[0]), int(work_gray.shape[1])

    zone_scores: list[tuple[int, float, int, str]] = []
    for idx, (zname, (zx0, zy0, zx1, zy1)) in enumerate(_CALM_ZONE_SPECS):
        px0 = max(0, min(ww - 2, int(round(zx0 * ww))))
        py0 = max(0, min(wh - 2, int(round(zy0 * wh))))
        px1 = max(px0 + 2, min(ww, int(round(zx1 * ww))))
        py1 = max(py0 + 2, min(wh, int(round(zy1 * wh))))
        roi = work_gray[py0:py1, px0:px1]
        lap_var = float(cv2.Laplacian(roi, cv2.CV_32F).var())
        gx = cv2.Sobel(roi, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(roi, cv2.CV_32F, 0, 1, ksize=3)
        grad_mean = float(np.hypot(gx, gy).mean())
        luma_var = float(roi.astype(np.float32).var())

        face_overlap = 0.0
        if face_norm is not None:
            ix0 = max(zx0, face_norm[0])
            iy0 = max(zy0, face_norm[1])
            ix1 = min(zx1, face_norm[2])
            iy1 = min(zy1, face_norm[3])
            if ix1 > ix0 and iy1 > iy0:
                zone_area = max(1e-6, (zx1 - zx0) * (zy1 - zy0))
                face_overlap = ((ix1 - ix0) * (iy1 - iy0)) / zone_area

        busy = (lap_var / 1000.0) + (grad_mean / 40.0) + (luma_var / 2500.0) + (10.0 * face_overlap)
        zone_scores.append((1 if face_overlap > 0.02 else 0, round(busy, 6), idx, zname))

    zone_scores.sort()
    calm_zones = [zname for _, _, _, zname in zone_scores[:4]]

    face_note = "face detected" if has_face else "no face"
    summary = f"{shape} {stands} {polarity} image ({width}x{height}), {face_note}, calm zones: {', '.join(calm_zones[:3])}"
    if len(summary) >= 120:
        summary = summary[:116].rstrip(", ") + "..."

    return {
        "width": width,
        "height": height,
        "shape": shape,
        "stands": stands,
        "polarity": polarity,
        "mean_luma": mean_luma,
        "dominant_hex": dominant_hex,
        "has_face": has_face,
        "face_box": face_box,
        "calm_zones": calm_zones,
        "recommended_theme": recommended_theme,
        "summary": summary,
    }


def crop_zoom(
    src_path: str | Path,
    dst_path: str | Path,
    *,
    cx: float,
    top: float,
    width: float,
    target_size: tuple[int, int] | None = None,
) -> dict:
    """Deterministically crop a zoom-in region from `src_path`, preserving aspect ratio and
    resizing back to source (or `target_size`) pixels with Lanczos. Writes `dst_path` and a
    sibling `.box.json` file so a later `paste_zoom` composites back with zero pixel drift."""
    import json
    import cv2
    import numpy as np

    src = Path(src_path)
    dst = Path(dst_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    img = cv2.imdecode(np.frombuffer(personal.in_srgb(src.read_bytes()), np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"cannot decode source image: {src}")
    H, W = img.shape[:2]
    out_w, out_h = target_size if target_size else (W, H)
    cw = max(16, min(W, int(round(W * max(0.15, min(1.0, float(width)))))))
    ch = max(16, int(round(cw * (out_h / max(1, out_w)))))
    if ch > H:
        ch = H
        cw = max(16, min(W, int(round(ch * (out_w / max(1, out_h))))))
    x0 = max(0, min(W - cw, int(round(W * float(cx) - cw / 2.0))))
    y0 = max(0, min(H - ch, int(round(H * float(top)))))
    box = [int(x0), int(y0), int(x0 + cw), int(y0 + ch)]
    cropped = cv2.resize(img[y0:y0 + ch, x0:x0 + cw], (out_w, out_h), interpolation=cv2.INTER_LANCZOS4)
    if not cv2.imwrite(str(dst), cropped):
        raise OSError(f"failed to write cropped image: {dst}")
    meta = {
        "box": box,
        "src_size": [W, H],
        "out_size": [out_w, out_h],
        "cx": round(float(cx), 4),
        "top": round(float(top), 4),
        "width": round(float(width), 4),
    }
    box_file = dst.with_suffix(".box.json")
    box_file.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def paste_zoom(
    wide_path: str | Path,
    close_path: str | Path,
    box: list[int] | tuple[int, int, int, int] | str | Path,
    dst_path: str | Path,
    *,
    feather: float = 0.03,
) -> Path:
    """Deterministically composite an edited close-up (`close_path`) back into the wide frame
    (`wide_path`) at `box` (`[x0, y0, x1, y1]` or `.box.json` path) with a soft feathered edge.
    Leaves 100% of pixels outside `box` untouched — zero AI background drift."""
    import json
    import cv2
    import numpy as np

    wide_p = Path(wide_path)
    close_p = Path(close_path)
    dst = Path(dst_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(box, (str, Path)):
        raw_meta = json.loads(Path(box).read_text(encoding="utf-8"))
        coords = list(raw_meta["box"])
        src_size = tuple(raw_meta.get("src_size") or ())
    else:
        coords = [int(v) for v in box]
        src_size = ()
    x0, y0, x1, y1 = (int(coords[0]), int(coords[1]), int(coords[2]), int(coords[3]))
    wide = cv2.imread(str(wide_p), cv2.IMREAD_COLOR)
    close = cv2.imread(str(close_p), cv2.IMREAD_COLOR)
    if wide is None:
        raise ValueError(f"cannot decode wide image: {wide_p}")
    if close is None:
        raise ValueError(f"cannot decode close image: {close_p}")
    H, W = wide.shape[:2]
    if len(src_size) == 2 and (int(src_size[0]), int(src_size[1])) != (W, H):
        sx, sy = W / max(1, int(src_size[0])), H / max(1, int(src_size[1]))
        x0, y0, x1, y1 = (
            int(round(x0 * sx)),
            int(round(y0 * sy)),
            int(round(x1 * sx)),
            int(round(y1 * sy)),
        )
    x0 = max(0, min(W - 2, x0))
    y0 = max(0, min(H - 2, y0))
    x1 = max(x0 + 2, min(W, x1))
    y1 = max(y0 + 2, min(H, y1))
    cw, ch = x1 - x0, y1 - y0
    resized = cv2.resize(close, (cw, ch), interpolation=cv2.INTER_LANCZOS4)
    f = max(0, int(round(min(cw, ch) * max(0.0, min(0.25, float(feather))))))
    out = wide.copy()
    if f > 0 and cw > 2 * f + 2 and ch > 2 * f + 2:
        mask = np.zeros((ch, cw), dtype=np.float32)
        mask[f:ch - f, f:cw - f] = 1.0
        ksize = max(3, (f * 2) | 1)
        mask = cv2.GaussianBlur(mask, (ksize, ksize), sigmaX=max(1.0, f / 2.0))
        alpha = mask[:, :, None]
        blended = (
            resized.astype(np.float32) * alpha
            + out[y0:y1, x0:x1].astype(np.float32) * (1.0 - alpha)
        )
        out[y0:y1, x0:x1] = np.clip(np.round(blended), 0, 255).astype(np.uint8)
    else:
        out[y0:y1, x0:x1] = resized
    if not cv2.imwrite(str(dst), out):
        raise OSError(f"failed to write pasted image: {dst}")
    return dst


def still_address(path: Path, *, long_side: int = 720, quality: int = 82, clear: bool = False) -> str:
    """A small copy of a picture as a data address, for a page that holds its own pictures. `clear` keeps the ground of a
    logo as it is, where a photo needs none."""
    import base64

    import cv2

    img = _decode_rgba(path.read_bytes()) if clear else cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"not a picture: {path.name}")
    scale = long_side / max(img.shape[:2])
    if scale < 1.0:
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    if clear:
        return "data:image/png;base64," + base64.b64encode(cv2.imencode(".png", img)[1].tobytes()).decode("ascii")
    blob = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])[1].tobytes()
    return "data:image/jpeg;base64," + base64.b64encode(blob).decode("ascii")
