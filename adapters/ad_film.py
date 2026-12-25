"""Finish a short product film on this computer: find out when its action happens, set the words to it, let the last frames
rest under the end, and bring its own sound to the loudness of a finished film. Nothing here opens a network, and nothing
is paid.

One typeface, one column for every word of the film, one colour of ink that is taken from the picture. The place of the
column is measured: it is the calmest part of the free zone in every frame in which words stand there, so it is never on
the product, on its label or under a hand. Where the picture leaves no room, its empty wall is made longer, and where that
cannot be, a small plate lies under the words while they stand. The film is never made darker for them."""
from __future__ import annotations

import functools
import io
import subprocess
import tempfile
import unicodedata
from pathlib import Path

import cv2
import numpy as np
import yaml

from adapters import audio, given, paths

SIZE, FPS = (1080, 1920), 24
FONT = "inter-variable.ttf"    # Latin with every accent, Cyrillic and Greek. Its large cut is quiet beside a label
FINE = 3                       # each letter is drawn this many times larger and brought down, for its edge
LARGE, SMALLEST = 116, 60      # the letter size of the words, in pixels at this size: as large as fits, never below the second
SIZES = (116, 100, 84)         # smaller only where larger words would touch the product or a hand
CALM = 0.30                    # how restless the picture behind words may be. An edge or a hand behind them is above it
LINE, ADDRESS = 54, 46         # the two smaller lines of the end. A long address gets smaller letters, and never below TINY
TINY = 30                      # the smallest letter that a phone shows well
LEAST_S = 7.5                  # a film is not shorter than this
GROUND = 16.0                  # how far the colour behind words may be from the ground beside it, before they stand on something
NONE_DB, EVENT_DB, ABOVE_DB = -60.0, -40.0, 10.0   # a clip whose loudest tenth of a second is below the first is silent. A sound of the action reaches the second, and stands this far above the room
ROOM_DB, SHAVED_DB = -50.0, 6.0   # no sound is raised so far that the room between two clicks gets above the first, or that more than the second is cut off its peaks
END_S = 3.0                    # how long the end stands
SOFT_S = 0.42                  # how long a word takes to come
PUSH = 0.022                   # how much closer the camera goes while it rests
LIGHT, READ = (250, 244, 232), 3.5   # the light ink, and the contrast that words need against what is behind them
MOVES, FOOT = (60, 90, 120, 150, 180, 210, 240), 90   # how far a picture may move down to give its words room, and how much above its new edge is looked at, so that nothing is cut
AIR = 60
PLATE, CORNER = (34, 32), 26   # the rim of a plate around its words, and its round corners
LOOK = 3                       # movement is measured against the frame that came this many before
SKIN = 12.0, 34.0, 9.0, 38.0   # how red and how yellow skin is, from pale to dark
HELD = 0.86                    # how alike a line of print has to stay at its worst spot. Large letters did (0.85 to 0.94 in five paid clips), and lines with false letters came to 0.66 to 0.85
SCALES = 0.12, 3.0           # how large the product of the photo can stand in the film, both at the size at which they are compared
SAME, WHOLE = 20, 0.55         # so many points of the photo are found again in the film (74 to 149 in the look, 3 to 5 for another product), and this share of them at its end


# --- the letters -----------------------------------------------------------------------------------

@functools.lru_cache(maxsize=2)
def _font(name: str) -> tuple[bytes, dict, list, int, list]:
    """A font of the Kit: its bytes, the glyph of each character, its lookups of pairs, its units and its axes."""
    from fontTools.ttLib import TTFont

    blob = (paths.fonts_dir() / name).read_bytes()
    font = TTFont(io.BytesIO(blob), lazy=True)
    table = font["GPOS"].table
    wanted = {n for f in table.FeatureList.FeatureRecord if f.FeatureTag == "kern" for n in f.Feature.LookupListIndex}
    lookups = [[getattr(sub, "ExtSubTable", sub) for sub in table.LookupList.Lookup[n].SubTable] for n in sorted(wanted)]
    return blob, font.getBestCmap(), lookups, font["head"].unitsPerEm, [(a.axisTag, a.minValue, a.maxValue, a.defaultValue) for a in font["fvar"].axes]


@functools.lru_cache(maxsize=4096)
def _pair(name: str, left: str, right: str) -> float:
    """How far two letters move together or apart, in letter sizes: the drawing library does not read it from this font."""
    _, glyphs, lookups, units, _ = _font(name)
    one, two = glyphs.get(ord(left)), glyphs.get(ord(right))
    for subtables in lookups if one and two else ():
        for sub in subtables:
            if one not in sub.Coverage.glyphs:
                continue
            if sub.Format == 1:
                value = next((p.Value1 for p in sub.PairSet[sub.Coverage.glyphs.index(one)].PairValueRecord if p.SecondGlyph == two), None)
                if value is None:
                    continue
            else:
                value = sub.Class1Record[sub.ClassDef1.classDefs.get(one, 0)].Class2Record[sub.ClassDef2.classDefs.get(two, 0)].Value1
            return (getattr(value, "XAdvance", 0) or 0) / units
    return 0.0


def lacks(text: str) -> str:
    """The characters of a text that the font does not have."""
    glyphs = _font(FONT)[1]
    return "".join(dict.fromkeys(c for c in unicodedata.normalize("NFC", text) if not c.isspace() and ord(c) not in glyphs))


class Letters:
    """The font at one size and weight. Large letters stand a little closer."""

    def __init__(self, px: float, weight: int):
        from PIL import ImageFont

        blob, _, _, _, axes = _font(FONT)
        self.px, self.close = px, -0.022 if px >= SMALLEST else 0.0
        self.font = ImageFont.truetype(io.BytesIO(blob), round(px * FINE), layout_engine=ImageFont.Layout.BASIC)
        self.font.set_variation_by_axes([{"wght": weight, "opsz": min(most, max(least, px))}.get(tag, usual) for tag, least, most, usual in axes])

    def places(self, text: str) -> list[float]:
        """Where each letter stands, and where the text ends, in pixels of the film."""
        at, out = 0.0, []
        for n, c in enumerate(text):
            at += (_pair(FONT, text[n - 1], c) + self.close) * self.px if n else 0.0
            out.append(at)
            at += self.font.getlength(c) / FINE
        return [*out, at]

    def width(self, text: str) -> float:
        return self.places(text)[-1]

    def mask(self, text: str) -> tuple[np.ndarray, int]:
        """The coverage of one line, from 0 to 1, and how far below its top the base line is. Its first stem stands exactly
        on the left edge, so that lines of different sizes keep one edge."""
        from PIL import Image, ImageDraw

        pad, places = round(self.px * 0.25), self.places(text)
        size, base = (int(places[-1]) + 2 * pad, round(self.px * 1.5)), round(self.px * 1.08)
        sheet = Image.new("L", (size[0] * FINE, size[1] * FINE), 0)
        pen = ImageDraw.Draw(sheet)
        stem = self.font.getbbox(text[0], anchor="ls")[0]
        for c, at in zip(text, places):
            pen.text((round((pad + at) * FINE - stem), base * FINE), c, font=self.font, fill=255, anchor="ls")
        return cv2.resize(np.asarray(sheet), size, interpolation=cv2.INTER_AREA).astype(np.float32) / 255, base


@functools.lru_cache(maxsize=64)
def _letters(px: float, weight: int) -> Letters:
    return Letters(px, weight)


def _ways(words: list[str], count: int) -> list[list[list[str]]]:
    """Every way to break some words into this many lines."""
    if count == 1:
        return [[words]]
    return [[words[:n], *rest] for n in range(1, len(words) - count + 2) for rest in _ways(words[n:], count - 1)]


def lines(text: str, letters: Letters, most: float) -> list[str] | None:
    """A text on as few lines as fit, all nearly as long, and none of a single word when there are more than three words.
    None when it does not fit on three."""
    words = text.split()
    for count in range(1, min(3, len(words)) + 1):
        ways = _ways(words, count)
        ways = [w for w in ways if len(words) <= 3 or all(len(one) > 1 for one in w)] or ways
        best = min(ways, key=lambda w: max(letters.width(" ".join(one)) for one in w))
        if max(letters.width(" ".join(one)) for one in best) <= most:
            return [" ".join(one) for one in best]
    return None


# --- where the words stand ----------------------------------------------------------------------------

@functools.lru_cache(maxsize=1)
def free() -> tuple[int, int, int, int]:
    """The part of an upright film that no app lays anything over: what is free in every size of this shape in `packs/`."""
    boxes = [size["safe"] for path in sorted((paths.packs_dir() / "sizes").glob("*.yaml"))
             for size in ((yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("sizes") or {}).values() if tuple(size["px"]) == SIZE]
    return max(b[0] for b in boxes), max(b[1] for b in boxes), min(b[2] for b in boxes), min(b[3] for b in boxes)


def _block(rows: list[tuple[str, int, int, float]]) -> dict:
    """Some lines under one another, all from one left edge: `(text, letter size, weight, space above in pixels)`."""
    drawn, y, width = [], 0.0, 0.0
    for text, px, weight, above in rows:
        letters = _letters(px, weight)
        mask, base = letters.mask(text)
        y += above + px * 0.73   # a capital is that high
        drawn.append({"mask": mask, "x": -round(px * 0.25), "y": round(y) - base, "text": text, "px": px})
        width = max(width, letters.width(text))
    return {"rows": drawn, "width": round(width), "height": round(y)}


def said(text: str, largest: int = LARGE) -> dict | None:
    """The words of one moment, as large as they fit: on two lines, or on three smaller ones. None when they are too many."""
    left, _, right, _ = free()
    text = unicodedata.normalize("NFC", text)   # an accent that stands behind its letter would be drawn beside it
    for px in range(largest, SMALLEST - 1, -4):
        got = lines(text, _letters(px, 620), right - left)
        if got and len(got) <= (2 if px > 76 else 3):
            return _block([(one, px, 620, px * 0.38 if n else 0) for n, one in enumerate(got)])
    return None


def closing(name: str, line: str, address: str, largest: int = LARGE) -> dict | None:
    """The end: a name on one line or on two, one line and the address. None when one of them does not fit."""
    left, _, right, _ = free()
    name, line, address = (unicodedata.normalize("NFC", one) for one in (name, line, address))
    px, names = next(((px, got) for px in range(largest, SMALLEST - 1, -4) if (got := lines(name, _letters(px, 620), right - left)) and len(got) <= (1 if px > 76 else 2)), (None, []))
    broken = lines(line, _letters(LINE, 450), right - left) if line else []
    small, where = _address(address, right - left)
    if px is None or broken is None or len(broken) > 2 or address and not where:
        return None
    return _block([*((one, px, 620, px * 0.38 if n else 0) for n, one in enumerate(names)), *((one, LINE, 450, 20 if n else 42) for n, one in enumerate(broken)), *((one, small, 450, 14 if n else 40) for n, one in enumerate(where))])


def _address(address: str, most: float) -> tuple[int, list[str]]:
    """An address in letters that are as large as fit, and on two lines when even the smallest are too wide."""
    if not address:
        return TINY, []
    for px in range(ADDRESS, TINY - 1, -2):
        if _letters(px, 450).width(address) <= most:
            return px, [address]
    cuts = sorted((n for n, c in enumerate(address) if c in ".-/" and n), key=lambda n: abs(n - len(address) / 2))
    for n in cuts:
        two = [address[:n], address[n:]] if address[n] != "-" else [address[:n + 1], address[n + 1:]]
        if all(_letters(TINY, 450).width(one) <= most for one in two):
            return TINY, two
    return TINY, []


def _light(bgr: np.ndarray) -> np.ndarray:
    """How light a colour is to the eye, from 0 to 1."""
    v = np.asarray(bgr, np.float32) / 255
    v = np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
    return v[..., 0] * 0.0722 + v[..., 1] * 0.7152 + v[..., 2] * 0.2126


def _ready(frame: np.ndarray) -> dict:
    """A small frame with all that is asked of it at each place where words could stand."""
    grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
    return {"bgr": frame, "grey": grey, "edges": np.hypot(cv2.Sobel(grey, cv2.CV_32F, 1, 0), cv2.Sobel(grey, cv2.CV_32F, 0, 1)),
            "lab": cv2.cvtColor(frame.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)}


def _behind(frames: list[dict], box: tuple[int, int, int, int], scale: float) -> dict:
    """What is behind a box in these small frames: how restless it is, and its darkest and lightest broad tone."""
    x0, y0, x1, y1 = (max(0, round(v * scale)) for v in box)
    parts, grey = [f["bgr"][y0:y1, x0:x1] for f in frames], [f["grey"][y0:y1, x0:x1] for f in frames]
    step = max(float(np.percentile(f["edges"][y0:y1, x0:x1], 98)) for f in frames)
    moved = max((float(np.percentile(np.abs(g - grey[0]), 95)) for g in grey[1:]), default=0.0)
    apart = max(_on_something(f["lab"], (x0, y0, x1, y1)) for f in (frames[0], frames[len(frames) // 2], frames[-1]))
    tones = np.concatenate([_light(cv2.resize(p, (12, 8), interpolation=cv2.INTER_AREA)).ravel() for p in parts])
    return {"busy": step + 2 * moved + (1.0 if apart > GROUND else 0.0), "apart": apart, "dark": float(np.percentile(tones, 3)), "light": float(np.percentile(tones, 97)),
            "colour": np.mean([p.reshape(-1, 3).mean(0) for p in parts], axis=0)}


def _on_something(lab: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """How far the colour behind a box is from the ground of the picture beside it. A plain product is as calm as a wall, and
    only its colour says that it is none: the ground runs on to the sides or to the top of the picture, and a product does not."""
    x0, y0, x1, y1 = box
    edge = max(3, lab.shape[1] // 40)
    beside = [lab[y0:y1, :edge], lab[y0:y1, -edge:], lab[:edge, x0:x1]]
    worst = 0.0
    for part in np.array_split(lab[y0:y1, x0:x1], 4, axis=1):   # words can stand half on it
        here = np.median(part.reshape(-1, 3), axis=0)
        worst = max(worst, min(float(np.linalg.norm(here - np.median(ground.reshape(-1, 3), axis=0))) for ground in beside))
    return worst


def _ink(seen: list[dict]) -> tuple[tuple[int, int, int], float]:
    """The colour of the words, in RGB, and its smallest contrast: a light one, or a very dark tone of the picture's own
    colour, whichever is read better against all that is ever behind them."""
    dark, light = min(s["dark"] for s in seen), max(s["light"] for s in seen)
    mean = np.mean([s["colour"] for s in seen], axis=0)[::-1]
    deep = tuple(int(c) for c in np.clip(mean / max(mean.max(), 1) * 40, 8, 60))
    tone = [float(_light(np.array(c[::-1], np.float32))) for c in (LIGHT, deep)]
    on_light, on_dark = (dark + 0.05) / (tone[1] + 0.05), (tone[0] + 0.05) / (light + 0.05)
    return (deep, on_light) if on_light > on_dark else (LIGHT, on_dark)


def place(blocks: list[tuple[dict, list[dict]]], scale: float) -> dict:
    """One column for all words of the film: the left edge and the top that are calmest in every frame in which words
    stand there. High is better than low, and the left edge better than the middle."""
    left, top, right, bottom = free()
    widest, tallest = max(b["width"] for b, _ in blocks), max(b["height"] for b, _ in blocks)
    best: dict = {}
    for x in sorted({left, (left + right - widest) // 2, right - widest}):
        for y in range(top, max(top + 1, bottom - tallest), 40):
            seen = [_behind(frames, (x - 24, y - 24, x + b["width"] + 24, y + b["height"] + 24), scale) for b, frames in blocks]
            busy = max(s["busy"] for s in seen)
            cost = busy + 0.10 * (y - top) / 400 + (0.04 if x != left else 0)
            if not best or cost < best["cost"]:
                best = {"x": x, "y": y, "cost": cost, "seen": seen, "busy": busy}
    best["ink"], best["contrast"] = _ink(best["seen"])
    return best


# --- the picture ----------------------------------------------------------------------------------------

def filled(picture: np.ndarray) -> np.ndarray:
    """A picture cut to the film's shape and size."""
    high, wide = picture.shape[:2]
    scale = max(SIZE[0] / wide, SIZE[1] / high)
    new = cv2.resize(picture[..., :3], (max(SIZE[0], round(wide * scale)), max(SIZE[1], round(high * scale))),
                     interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    y, x = (new.shape[0] - SIZE[1]) // 2, (new.shape[1] - SIZE[0]) // 2
    return new[y:y + SIZE[1], x:x + SIZE[0]]


def frames_of(clip: bytes) -> tuple[list[np.ndarray], np.ndarray | None]:
    """Every frame of a clip as it came, at the rate of the film, and its sound."""
    with tempfile.TemporaryDirectory(prefix="openclips-ad-") as folder:
        path = Path(folder) / "clip.mp4"
        path.write_bytes(clip)
        facts, reader, out = given.measured(path), cv2.VideoCapture(str(path)), []
        while (got := reader.read())[0]:
            out.append(got[1])
        reader.release()
        own = audio.read_pcm(path) if facts["sound"] else None
    count = round(len(out) * FPS / facts["fps"])
    return [out[min(len(out) - 1, round(n * facts["fps"] / FPS))] for n in range(count)], own


def movement(clip: list[np.ndarray]) -> np.ndarray:
    """How much moves in each frame, also when it is only a finger. The first frames of a drawn clip often settle, so they do not count."""
    small = [cv2.GaussianBlur(cv2.cvtColor(cv2.resize(f, (180, 320), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY), (0, 0), 1.5).astype(np.float32)
             for f in clip]
    out = np.array([0.0] * LOOK + [float(np.percentile(np.abs(now - before), 99.5)) for before, now in zip(small, small[LOOK:])])
    out[:10] = np.minimum(out[:10], np.median(out))
    return out


def reading(text: str) -> float:
    """How long a line has to stand until everybody has read it, in seconds: three words a second, and a moment to find it."""
    return 0.5 + max(len(text.split()), len(text) / 6) / 3


def moments(clip: list[np.ndarray], lines_: list[str]) -> dict:
    """When the words come and go, in seconds, by what is seen. A single line comes as the action happens. Of two lines the
    first opens the film, and the second comes when the action is over. Each stands until it can be read. The end comes when
    the picture is calm."""
    count, need = len(lines_), [reading(one) for one in lines_]
    moved, last = movement(clip), len(clip) / FPS
    calm = float(np.percentile(moved, 20))
    busy = np.flatnonzero(moved > calm + max(2.0, 0.35 * (float(moved.max()) - calm))) / FPS
    if count == 2:
        over = max(need[0] + 0.35, min(4.4, max(2.4, float(max(busy[busy < 4.4], default=2.8)))))
        beats = [(0.0, over - 0.35), (over, over + max(2.0, need[1] + SOFT_S))]
    else:
        begins = min(3.0, max(1.2, float(min(busy, default=0.8)) + 0.4))
        beats = [(begins, begins + max(3.0, need[0] + SOFT_S))] if count else []
    ends = max([beats[-1][1] if beats else 2.0, min(last - 0.5, float(max(busy, default=0.0)) + 0.3)])
    # Whether something happens at once is no question of what comes later: a finger that moves first counts beside a whole arm that follows.
    first = np.flatnonzero(moved > calm + max(2.0, min(6.0, 0.35 * (float(moved.max()) - calm)))) / FPS
    return {"beats": beats, "end": round(ends + 0.1, 3), "seconds": round(max(last, ends + 0.1 + END_S, LEAST_S), 2),
            "still": not (busy > last - 0.5).any(), "starts": round(float(min(first, default=last)), 2)}


def _resting(last: np.ndarray, x: float) -> np.ndarray:
    """The last frame while it stays, `x` of the way through: the camera goes on a little closer, and starts softly."""
    near = 1 - PUSH * x * x * (3 - 2 * x)
    return cv2.warpAffine(last, np.array([[near, 0, SIZE[0] * (1 - near) / 2], [0, near, SIZE[1] * (1 - near) / 2]], np.float32), SIZE,
                          flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)


def _points(photo: np.ndarray, frame: np.ndarray) -> int:
    """How many points of the product on a photo are found again on a frame, all turned and enlarged in one way: its label,
    its edges, its marks. Another product gives a handful."""
    return _laid(photo, frame)[1]


def _laid(photo: np.ndarray, frame: np.ndarray) -> tuple[np.ndarray | None, int]:
    """How a picture has to be turned, enlarged and moved to lie on another one, both in their own pixels, and how many points say so."""
    def grey(picture, side):
        by = side / max(picture.shape[:2])
        return cv2.cvtColor(cv2.resize(picture[..., :3], None, fx=by, fy=by, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    find = cv2.SIFT_create(4000)
    (one, says), (two, told) = find.detectAndCompute(grey(photo, 1000), None), find.detectAndCompute(grey(frame, 1280), None)
    if says is None or told is None or len(told) < 2:
        return None, 0
    good = [pair[0] for pair in cv2.BFMatcher().knnMatch(says, told, k=2) if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance]
    # A place counts once on both sides. Otherwise a hundred marks of a pattern can all lie on one spot of another product.
    once: dict[tuple, cv2.DMatch] = {}
    for g in sorted(good, key=lambda g: g.distance):
        once.setdefault(tuple(np.round(two[g.trainIdx].pt).astype(int)), g)
    seen: dict[tuple, cv2.DMatch] = {}
    for g in once.values():
        seen.setdefault(tuple(np.round(one[g.queryIdx].pt).astype(int)), g)
    good = list(seen.values())
    if len(good) < 4:
        return None, 0
    turn, kept = cv2.estimateAffinePartial2D(np.float32([one[g.queryIdx].pt for g in good]), np.float32([two[g.trainIdx].pt for g in good]),
                                          method=cv2.RANSAC, ransacReprojThreshold=8)
    if turn is None or not SCALES[0] <= float(np.hypot(turn[0, 0], turn[1, 0])) <= SCALES[1]:   # nothing is drawn so small or so large
        return None, 0
    one_, two_ = 1000 / max(photo.shape[:2]), 1280 / max(frame.shape[:2])
    return np.hstack([turn[:, :2] * one_ / two_, turn[:, 2:] / two_]), int(kept.sum())


def print_held(opening: np.ndarray, clip: list[np.ndarray], rows: list[dict]) -> list[dict]:
    """Each line of print on the first frame, from the top down, with whether it is `found` again letter for letter while the
    film plays. A model draws every frame anew, and small letters turn into others that look like them. A line that is not
    found again can be false or only soft: no program here can tell which, so it is never called right."""
    high, wide = clip[0].shape[:2]
    worst: dict[int, float] = {}
    for frame in (clip[min(3, len(clip) - 1)], clip[len(clip) // 2], clip[-1]):
        turn, points = _laid(opening, frame)
        if turn is None or points < SAME:   # a hand covers it, or it is turned: this frame says nothing
            continue
        there = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
        laid = cv2.warpAffine(cv2.cvtColor(opening[..., :3], cv2.COLOR_BGR2GRAY).astype(np.float32), turn, (wide, high), flags=cv2.INTER_AREA)
        size = np.float32([opening.shape[1], opening.shape[0]])
        for n, row in enumerate(rows):
            if row["turned"]:
                continue
            ends = cv2.transform(np.float32([[np.float32(row["box"][:2]) * size], [np.float32(row["box"][2:]) * size]]), turn).reshape(2, 2)
            (x0, y0), (x1, y1) = np.floor(ends.min(0)).astype(int) - 2, np.ceil(ends.max(0)).astype(int) + 2
            step, seen = max(6, int(3 * row["high"] * opening.shape[0] * np.hypot(turn[0, 0], turn[1, 0]))), []
            for x in range(max(0, x0), max(max(0, x0) + 1, x1 - step), max(1, step // 2)):   # about three letters at a time
                part, near = laid[max(0, y0):y1, x:x + step], there[max(0, y0 - 4):y1 + 4, max(0, x - 4):x + step + 4]
                if part.size and part.std() >= 4 and near.shape[0] >= part.shape[0] and near.shape[1] >= part.shape[1]:
                    seen.append(float(cv2.matchTemplate(near, part, cv2.TM_CCOEFF_NORMED).max()))
            if seen:
                worst[n] = min(worst.get(n, 1.0), min(seen))
    return sorted(({"at": round(row["at"][1], 2), "found": worst.get(n, 0.0) >= HELD, "alike": round(worst.get(n, 0.0), 2)} for n, row in enumerate(rows)), key=lambda one: one["at"])


def hand(clip: list[np.ndarray]) -> bool:
    """Whether a hand is still in the last frame, as far as a colour can say it: the colour of skin, in one piece that comes
    in from a side or from above. In the first frame a hand is there by order, so a film in which nothing has left counts too."""
    last, first = (cv2.resize(filled(f), (180, 320), interpolation=cv2.INTER_AREA) for f in (clip[-1], clip[0]))
    def lab(f):
        return cv2.cvtColor(f.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)
    light, red, yellow = cv2.split(lab(last))
    skin = ((light > 22) & (red > SKIN[0]) & (red < SKIN[1]) & (yellow > SKIN[2]) & (yellow < SKIN[3])).astype(np.uint8)
    # Wood and leather have the colour of skin too. They lie where they lay from the first frame on, and a hand came there.
    moved = np.max([np.linalg.norm(lab(cv2.resize(filled(f), (180, 320), interpolation=cv2.INTER_AREA)) - lab(last), axis=2) for f in clip[::12]], axis=0) > 12
    count, marks, facts, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(skin, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)))
    for n in range(1, count):
        x, y, wide, high, size = facts[n]
        if size > 0.01 * skin.size and size < 0.35 * skin.size and (x == 0 or x + wide == 180 or y == 0) and float(moved[marks == n].mean()) > 0.25:
            return True
    changed = np.linalg.norm(lab(last) - lab(first), axis=2) > 12
    return float(changed.mean()) < 0.006


def product(photo: np.ndarray, clip: list[np.ndarray], printed: bool) -> dict:
    """Whether the product of the photo is the one in the film, by its print: `found` at the start and at the end, whether it is
    the `same`, and whether nothing covers it at the end (`whole`). Only print is drawn again point by point. The grain of a
    soap or the table under a cup never is, so of a product that is not `printed` nothing false is said: `same` is None then."""
    high, wide = clip[0].shape[:2]
    found = [_points(photo, clip[0]), _points(photo, filled(clip[-1]))]   # the end is looked at as it will be seen, with its sides cut off
    marked = printed and _points(photo, cv2.GaussianBlur(photo[..., :3], (0, 0), 1.2)) >= 4 * SAME
    return {"found": found, "same": min(found) >= SAME or (False if marked else None), "whole": found[1] >= WHOLE * found[0] if found[0] >= SAME else None,
            "cut": abs(wide / high / (SIZE[0] / SIZE[1]) - 1) > 0.03, "sent": [wide, high]}


def _lay(frame: np.ndarray, block: dict, spot: dict, at: float, ends: float | None) -> None:
    """Lay the words of one moment on a frame, `at` seconds after they began to come. They are gone at `ends`."""
    gone = 1.0 if ends is None else min(1.0, max(0.0, (ends - at) / 0.25))
    if "plate" in spot and (there := gone * min(1.0, max(0.0, at / 0.2))) > 0:
        mask = _plate(block["width"] + 2 * PLATE[0], block["height"] + 2 * PLATE[1])
        x, y = spot["x"] - PLATE[0], spot["y"] - PLATE[1]
        part = mask[..., None] * there
        frame[y:y + mask.shape[0], x:x + mask.shape[1]] = (frame[y:y + mask.shape[0], x:x + mask.shape[1]] * (1 - part) + np.array(spot["plate"][::-1], np.float32) * part).round().astype(np.uint8)
    for n, row in enumerate(block["rows"]):
        come = 1 - (1 - min(1.0, max(0.0, (at - 0.09 * n) / SOFT_S))) ** 3
        if come * gone <= 0:
            continue
        mask, x, y = row["mask"], spot["x"] + row["x"], spot["y"] + row["y"] + round(14 * (1 - come))
        x0, y0, x1, y1 = max(0, x), max(0, y), min(SIZE[0], x + mask.shape[1]), min(SIZE[1], y + mask.shape[0])
        part = mask[y0 - y:y1 - y, x0 - x:x1 - x, None] * come * gone
        frame[y0:y1, x0:x1] = (frame[y0:y1, x0:x1] * (1 - part) + np.array(spot["ink"][::-1], np.float32) * part).round().astype(np.uint8)


def _wall(small: list[np.ndarray], scale: float) -> int:
    """How far down the empty wall goes at the top of the picture, in pixels of the film: to the first thing that stands in it,
    hangs in it or moves through it, in any frame."""
    grey = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255 for f in small]
    edges = np.max([np.hypot(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)) for g in grey], axis=0)
    moved = np.max([np.abs(cv2.GaussianBlur(g - grey[0], (0, 0), 2)) for g in grey], axis=0)
    busy = np.flatnonzero((np.percentile(edges, 99, axis=1) > CALM / 2) | (np.percentile(moved, 99, axis=1) > 0.05))
    return max(0, round((busy[0] if len(busy) else grey[0].shape[0]) / scale) - 24)


def _foot(small: list[np.ndarray], scale: float, down: int) -> bool:
    """Whether something would lose its foot when the picture moves down: the side of a thing that stands runs upright through
    the new lower edge. The rim of a table runs across it."""
    high = round((SIZE[1] - down) * scale)
    for f in (small[0], small[-1]):
        part = cv2.GaussianBlur(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), (0, 0), 1.5)[high - round(FOOT * scale):high].astype(np.float32) / 255
        across, along = np.abs(cv2.Sobel(part, cv2.CV_32F, 1, 0)), np.abs(cv2.Sobel(part, cv2.CV_32F, 0, 1))
        if ((across > 0.12) & (across > 1.4 * along)).mean(0).max() > 0.5:
            return True
    return False


def _down(frame: np.ndarray, wall: int, down: int) -> np.ndarray:
    """A picture that stands lower: its empty wall is made longer, and as much goes at the bottom."""
    if not down:
        return frame
    return np.vstack([cv2.resize(frame[:wall], (frame.shape[1], wall + down), interpolation=cv2.INTER_CUBIC), frame[wall:frame.shape[0] - down]])


def _paper(spot: dict) -> None:
    """Give the words a plate of their own: light with dark words in a light picture, and dark with light words in a dark one."""
    mean = np.mean([seen["colour"] for seen in spot["seen"]], axis=0)[::-1]
    hue = mean / max(float(mean.max()), 1)
    if np.mean([(seen["dark"] + seen["light"]) / 2 for seen in spot["seen"]]) > 0.12:
        plate, ink = np.clip(247 * (0.88 + 0.12 * hue), 0, 255), np.clip(hue * 40, 8, 60)
    else:
        plate, ink = np.clip(hue * 34, 8, 60), np.array(LIGHT, np.float32)
    spot["plate"], spot["ink"] = tuple(int(c) for c in plate), tuple(int(c) for c in ink)
    one, two = (float(_light(np.array(c[::-1], np.float32))) + 0.05 for c in (spot["plate"], spot["ink"]))
    spot["contrast"] = max(one, two) / min(one, two)


@functools.lru_cache(maxsize=8)
def _plate(wide: int, high: int) -> np.ndarray:
    """The coverage of a plate of this size, with round corners."""
    from PIL import Image, ImageDraw
    sheet = Image.new("L", (wide * FINE, high * FINE), 0)
    ImageDraw.Draw(sheet).rounded_rectangle((0, 0, wide * FINE - 1, high * FINE - 1), CORNER * FINE, fill=255)
    return cv2.resize(np.asarray(sheet), (wide, high), interpolation=cv2.INTER_AREA).astype(np.float32) / 255


def _set(frames: list[np.ndarray], scale: float, beats: list[str], end: dict, when: dict) -> tuple[list[dict], list[tuple[dict, list[np.ndarray]]], bool]:
    """Where each moment of the film stands and how large, and whether every place is calm. One column for the whole film when it
    finds a calm place at some size. Else each moment gets the calmest one of its own: the end may stand elsewhere than the line."""
    small, ends = [_ready(f) for f in frames], when["end"]

    def during(start: float, stop: float) -> list[dict]:
        return small[min(len(small) - 1, int(start * FPS / 4)):int(stop * FPS / 4) + 2]

    def good(one: dict) -> bool:
        return one["busy"] <= CALM and one["contrast"] >= READ
    sets = [[*((said(text, largest), during(*at)) for text, at in zip(beats, when["beats"])),
             (closing(end["name"], end["line"], end["address"], largest), during(ends, when["seconds"]))] for largest in SIZES]
    tried = [(place(blocks, scale), blocks) for blocks in sets]
    if whole := next((one for one in tried if good(one[0])), None):
        return [whole[0]] * len(whole[1]), whole[1], True
    spots, blocks = [], []
    for n in range(len(sets[0])):
        ways = [(place([one[n]], scale), one[n]) for one in sets]
        spot, block = next((way for way in ways if good(way[0])), min(ways, key=lambda way: way[0]["busy"]))
        spots.append(spot)
        blocks.append(block)
    return spots, blocks, all(map(good, spots))


def draw(clip: list[np.ndarray], beats: list[str], end: dict, out: Path) -> dict:
    """Write the film without its sound: the words of `beats`, one or two, and the `end` with its three lines."""
    when = moments(clip, beats)
    last, count, total, ends = filled(clip[-1]), len(clip), round(when["seconds"] * FPS), when["end"]
    small, scale, wall, down = [cv2.resize(filled(f), (270, 480), interpolation=cv2.INTER_AREA) for f in clip[::4]], 270 / SIZE[0], 0, 0
    small.append(cv2.resize(last, (270, 480), interpolation=cv2.INTER_AREA))
    spots, blocks, clear = _set(small, scale, beats, end, when)
    if not clear and (wall := _wall(small, scale)) >= 200:   # less than that cannot be made longer without being seen
        for much in MOVES:
            if much > 0.8 * wall or _foot(small, scale, much):
                break
            moved = _set([_down(f, round(wall * scale), round(much * scale)) for f in small], scale, beats, end, when)
            if moved[2]:
                down = min(much + AIR, round(0.8 * wall))   # and a little more, so that the last line does not touch what stands below
                down = much if _foot(small, scale, down) else down
                spots, blocks, clear = _set([_down(f, round(wall * scale), round(down * scale)) for f in small], scale, beats, end, when)
                break
    for one in spots:
        if one["busy"] > CALM or one["contrast"] < READ:
            _paper(one)
    last = _down(last, wall, down)
    pipe = subprocess.Popen([audio._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{SIZE[0]}x{SIZE[1]}",
                             "-r", str(FPS), "-i", "-", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-color_primaries", "bt709",
                             "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv", "-c:v", "libx264", "-preset", "medium", "-crf", "17",
                             "-an", str(out)], stdin=subprocess.PIPE)
    for n in range(total):
        now = n / FPS
        frame = _down(filled(clip[n]), wall, down).copy() if n < count else _resting(last, (n - count + 1) / max(1, total - count))
        for (block, _), at, (start, stop) in zip(blocks, spots, when["beats"]):
            if start <= now <= stop:
                come = SOFT_S * 2 if start == 0 else 0.0   # words that open the film stand in its first frame
                _lay(frame, block, at, now - start + come, stop - start + come)
        _lay(frame, blocks[-1][0], spots[-1], now - ends, None)
        pipe.stdin.write(frame.tobytes())
    pipe.stdin.close()
    if pipe.wait():
        raise RuntimeError("the film could not be written")
    return {"seconds": round(total / FPS, 2), "beats": [[round(v, 2) for v in at] for at in when["beats"]], "end_from": round(ends, 2),
            "words": [min(at["x"] for at in spots), min(at["y"] for at in spots), max(at["x"] + b["width"] for at, (b, _) in zip(spots, blocks)),
                      max(at["y"] + b["height"] for at, (b, _) in zip(spots, blocks))],
            "smallest": min(row["px"] for b, _ in blocks for row in b["rows"]), "contrast": round(min(at["contrast"] for at in spots), 1),
            "clear": clear, "moved": down, "plates": sum("plate" in at for at in spots), "still": when["still"], "starts": when["starts"]}


# --- the sound -------------------------------------------------------------------------------------------

def sound(own: np.ndarray | None, seconds: float, out: Path) -> dict | None:
    """The clip's own sound under the film. It gets one gain: what is loud is brought to the usual loudness, and a few clicks in a quiet room stay a few clicks in a quiet room. While the last frame stays, the quiet of the
    room goes on under it, so that the sound does not break off. `event` says whether anything is heard beside the room. None
    when the clip has no sound at all."""
    size = audio.SR // 10
    if own is None or own.shape[1] < 10 * size:
        return None
    parts = 10 * np.log10(np.maximum((own[:, :own.shape[1] // size * size] ** 2).mean(0).reshape(-1, size).mean(1), 1e-12))
    loud_, room_ = float(parts.max()), float(np.percentile(parts, 20))   # one short press is enough of a sound
    if loud_ < NONE_DB:
        return None
    event = loud_ >= EVENT_DB and (loud_ - room_ >= ABOVE_DB or room_ >= EVENT_DB)   # water that runs all the time is heard, and stands above nothing
    whole = round(seconds * audio.SR)
    out_, have = np.zeros((2, whole)), min(own.shape[1], whole)
    out_[:, :have] = own[:, :have]
    if whole > have:   # the quietest half second of the clip, forwards and backwards, joined softly
        loud = np.convolve((own[:, :have] ** 2).mean(0), np.ones(5 * size) / (5 * size), "valid")[::size]
        at = int(np.argmin(loud)) * size
        room = np.concatenate([own[:, at:at + 5 * size], own[:, at:at + 5 * size][:, ::-1]], axis=1)
        room = np.tile(room, (1, (whole - have + size) // room.shape[1] + 1))[:, :whole - have + size]
        up = np.sin(np.linspace(0, np.pi / 2, size))
        room[:, :size] *= up
        out_[:, have - size:have] *= up[::-1]
        out_[:, have - size:] += room
    out_[:, :size // 5] *= np.linspace(0, 1, size // 5)
    out_[:, whole - 8 * size:] *= np.cos(np.linspace(0, np.pi / 2, 8 * size)) ** 2
    raw = out.with_name("raw.wav")
    audio.write_wav(raw, out_)
    before = audio.measure_loudness(raw)["integrated_lufs"]
    wanted = audio.DEFAULT_TARGET_LUFS - before if before is not None and np.isfinite(before) else 0.0
    peak = float(20 * np.log10(np.abs(own).max()))
    gain = min(wanted, max(0.0, min(ROOM_DB - room_, audio.DEFAULT_TRUE_PEAK_DB + SHAVED_DB - peak)) if event else 0.0)
    audio.write_wav(out, audio._apply_true_peak_limiter(out_ * audio.db2lin(gain), ceiling_db=audio.DEFAULT_TRUE_PEAK_DB, sr=audio.SR))
    return {**audio.measure_loudness(out), "event": event, "raised_db": round(float(gain), 1), "room_db": round(float(room_ + gain), 1)}
