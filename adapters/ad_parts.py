"""What the tools for finished ads share: read a film and its cuts, show it on one sheet, set a line of words where the
picture is calm, and join picture and sound. Nothing here opens a network, and nothing is paid."""
from __future__ import annotations

import functools
import json
import math
import re
import subprocess
import unicodedata
from collections.abc import Iterable, Iterator
from pathlib import Path

import cv2
import numpy as np

from adapters import audio, captions, face, given

Unusable = given.Unusable
MATRICES = ("bt709", "smpte170m", "bt470bg")   # the colours of an ordinary film, as ffmpeg calls them
LONGEST_S = 180.0              # no ad is longer, and every frame of it is looked at here
SHAPES = {"9:16": 9 / 16, "3:4": 3 / 4, "1:1": 1.0, "16:9": 16 / 9}   # the shapes in which pictures and clips are asked for
SMALL_WORDS = frozenset("a an the of in on at to for from by with and or but is are your my our no not der die das ein eine und oder mit von zu im am für el la los las un una de del en y o con por para "
                        "sin su tu le les des et ou avec pour il lo gli uno di da e i u na za sa od do po s k".split())   # they lean on the word after them
SUDDEN = 12.0                  # how much a picture changes from one frame to the next at a cut, of 255
LIGHT, DARK, PALE = (255, 252, 250), (30, 27, 25), 0.55   # the two colours of the words, and how light all of the ground is at least under dark ones
WEIGHT, LETTERS = 760, (0.106, 0.092, 0.080, 0.068)   # of the words, and their size as a share of the short side: as large as fits
LEAD = 1.12                    # from line to line, in letter sizes
SEEN = 960                     # the long side of the frames in which faces and calm places are looked for
THING = 0.42                   # an edge as strong as this under a part of the words is a thing that they lie on, unless the whole ground is like that, such as a stone wall
CALM = 0.16                    # how restless a picture may be behind words before their shadow gets darker, and twice that before they get smaller
STIRS = 5.0                    # less change than this is grain, or a picture that stands still
# Told only that the upper part has to be empty, a model pasted a bare wall over it, with a straight edge.
ROOM = "It is one single photograph from edge to edge. Its upper part is calm by nature, because the wall, the sky or the dark of this very place simply goes on up there, and heads and the product stand below it. "
MOVES = 1.2                    # how much something that moves behind words counts beside an edge that stands there
HEAD = 0.42, 0.24              # how much of a face's width and height the rest of the head takes beside and above it, also when it is seen from the side
FACE = 0.03                    # so much of the picture stays free around a face


# --- the film -------------------------------------------------------------------------------------

def film(blob: bytes, path: Path, what: str = "ad") -> dict:
    """Write the person's film to `path`, and say what it is, or why it cannot be taken."""
    if not given.is_clip(blob):
        raise Unusable(f"the {what} is a finished video", "Give an MP4 or MOV file.")
    path.write_bytes(blob)
    facts = given.measured(path)
    if facts["hdr"]:
        raise Unusable(f"the {what} is in HDR colors, and they would come back flat", "Export it in standard colors (SDR) first.")
    if facts["matrix"] not in MATRICES:
        raise Unusable(f"the {what} keeps its colors in a form that is rare in finished videos ({facts['matrix']})", "Export it as an ordinary MP4 (H.264, standard colors) first.")
    if not facts["steady"]:
        raise Unusable(f"the {what} has an uneven frame rate, so its frames cannot be counted", "Export it at a constant frame rate, such as 30, which every editor offers.")
    if facts["seconds"] > LONGEST_S:
        raise Unusable(f"the {what} has at most {LONGEST_S:g} seconds, and this one has {facts['seconds']:.0f}", "Give the ad alone, without what comes around it.")
    if min(facts["width"], facts["height"]) < captions.FEWEST:
        raise Unusable(f"the {what} is only {facts['width']} x {facts['height']} pixels", "Give the file as it was exported, not a preview.")
    return facts


def cuts(path: Path, facts: dict) -> list[float]:
    """The seconds at which one shot ends and the next begins. An ad often keeps its words while the picture behind them
    changes, so a sudden change counts here also when some shapes stay where they are."""
    small, times = captions.smaller(path, facts["width"], facts["height"])
    found = [times.index(at) for at in captions.cuts(small, times)]
    looks = [cv2.resize(one, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32) for one in captions._looked(small)]
    greys = [one.mean(axis=2) for one in looks]
    shapes = [one - cv2.GaussianBlur(one, (0, 0), 4) for one in greys]
    alike = [1.0, *(captions._alike(one, two) for one, two in zip(shapes, shapes[1:]))]
    change = [0.0, *(float(np.abs(two - one).mean()) for one, two in zip(looks, looks[1:]))]
    for n in range(2, min(len(looks), len(times)) - 2):
        sides = [*range(max(1, n - 3), n), *range(n + 1, min(len(looks), n + 4))]
        sudden = change[n] >= SUDDEN and change[n] >= 3 * max(change[k] for k in sides) and alike[n] < min(0.72, min(alike[k] for k in sides) - 0.2)
        if sudden and captions._alike(shapes[n - 1], shapes[n + 2]) < 0.8 and all(abs(n - k) > 3 for k in found):   # a flash comes back to what was there
            found.append(n)
    return [round(times[n], 3) for n in sorted(found) if 0 < times[n] < facts["seconds"]]


def frames(path: Path, size: tuple[int, int], *, fps: str | None = None, start: int = 0, seek: float = 0.0, count: int | None = None) -> Iterator[np.ndarray]:
    """The frames of a film as people see them, filled to `size`, from the frame `start` on, or from a second (`seek`), which is quicker."""
    wide, high = size
    how = ([f"fps={fps}:start_time=0"] if fps else []) + ([f"trim=start_frame={start}"] if start else []) + [
        "scale=w='max(2,round(iw*sar))':h=ih:flags=lanczos", "setsar=1", f"scale={wide}:{high}:force_original_aspect_ratio=increase:flags=lanczos", f"crop={wide}:{high}", "setsar=1", "format=bgr24"]
    pipe = subprocess.Popen([audio._command_binary("ffmpeg"), "-v", "error", *(["-ss", f"{seek:.5f}"] if seek else []), "-i", str(path), "-map", "0:V:0", "-an", "-vf", ",".join(how), "-fps_mode", "passthrough",
                             *(["-frames:v", str(count)] if count else []), "-f", "rawvideo", "-"], stdout=subprocess.PIPE)
    try:
        while len(got := pipe.stdout.read(wide * high * 3)) == wide * high * 3:
            yield np.frombuffer(got, np.uint8).reshape(high, wide, 3)
    finally:
        pipe.stdout.close()
        pipe.kill()
        pipe.wait()


def size_of(facts: dict) -> tuple[int, int]:
    """The size of a film as people see it, with even sides."""
    return tuple(max(2, facts[side] // 2 * 2) for side in ("width", "height"))


def still(path: Path, facts: dict, at: float, longest: int = 1536) -> np.ndarray:
    """One frame of a film at a second, no larger than `longest`."""
    share = min(1.0, longest / max(facts["width"], facts["height"]))
    size = tuple(max(2, round(facts[side] * share / 2) * 2) for side in ("width", "height"))
    n = min(facts["frames"] - 1, max(0, round(at * facts["fps"])))
    return next(frames(path, size, seek=max(0.0, (n - 0.5) / facts["fps"]), count=1)).copy()


def _changes(pictures: Iterable[np.ndarray]) -> list[float]:
    """How much a film changes in three frames, from each frame on, of 255. What is measured is the part that changes most."""
    greys = [cv2.GaussianBlur(cv2.cvtColor(one, cv2.COLOR_BGR2GRAY).astype(np.float32), (0, 0), 1.5) for one in pictures]
    return [float(np.percentile(np.abs(b - a), 98)) for a, b in zip(greys, greys[3:])]


def stirs(pictures: list[np.ndarray], fps: float) -> bool:
    """Whether something moves in the first half second, so that a thumb has a reason to stop."""
    small = [cv2.resize(one, (270, max(2, round(270 * one.shape[0] / one.shape[1]))), interpolation=cv2.INTER_AREA) for one in pictures[:round(0.5 * fps) + 4:max(1, round(fps / 24))]]
    return max(_changes(small), default=0.0) >= 1.5 * STIRS


def cut_head(picture: np.ndarray) -> str | None:
    """The side at which a head runs out of a picture, as far as a face tells it: hair and chin need some room beside it."""
    if not face.available():
        return None
    high, wide = picture.shape[:2]
    for one in face.detect_face_boxes(picture, score_threshold=0.84):
        if one["h"] >= 0.05 * high:
            sides = {"at the left": one["x"] - HEAD[0] * one["w"], "at the right": wide - one["x"] - (1 + HEAD[0]) * one["w"], "at the top": one["y"] - HEAD[1] * one["h"], "at the bottom": high - one["y"] - one["h"]}
            if worst := min(((room, side) for side, room in sides.items() if room < 0), default=None):
                return worst[1]
    return None


def begins(path: Path, need: float) -> float:
    """The second at which something begins to happen in a clip of which `need` seconds are used: a model often holds its first
    frame for a moment, and that is the very moment in which an ad is scrolled past. Never so late that the clip runs out."""
    facts = given.measured(path)
    small = (270, max(2, round(270 * facts["height"] / facts["width"] / 2) * 2))
    moved = _changes(frames(path, small))
    if not moved:
        return 0.0
    much = max(STIRS, 0.35 * float(np.percentile(moved, 90)))
    first = next((n for n in range(len(moved) - 3) if min(moved[n:n + 4]) > much), 0)
    return max(0.0, min(first / facts["fps"], (len(moved) + 3) / facts["fps"] - need - 0.05))


def png(picture: np.ndarray) -> bytes:
    return cv2.imencode(".png", picture)[1].tobytes()


def shape(width: int, height: int) -> str:
    """The nearest of the shapes in which pictures are drawn."""
    return min(SHAPES, key=lambda name: abs(math.log(SHAPES[name] * height / width)))


def sheet(path: Path, facts: dict, parts: list[tuple[float, float]], each: int = 3) -> bytes:
    """The whole film on one picture: a row for each shot, with its number, its seconds and frames from its start to its end."""
    high, dark = 300, (24, 24, 24)
    wide, rows = round(high * facts["width"] / facts["height"]), []
    for n, (start, stop) in enumerate(parts, 1):
        row = [cv2.copyMakeBorder(cv2.resize(still(path, facts, start + (stop - start) * share, 700), (wide, high), interpolation=cv2.INTER_AREA), 0, 0, 0, 6, cv2.BORDER_CONSTANT, value=dark)
               for share in np.linspace(0.04, 0.94, each)]
        side = np.full((high, 190, 3), dark[0], np.uint8)
        cv2.putText(side, str(n), (14, 62), cv2.FONT_HERSHEY_DUPLEX, 1.7, (255, 255, 255), 2, cv2.LINE_AA)
        for k, told in enumerate((f"{start:.2f}-{stop:.2f} s", f"{stop - start:.2f} s long")):
            cv2.putText(side, told, (14, 106 + 28 * k), cv2.FONT_HERSHEY_DUPLEX, 0.58, (205, 205, 205), 1, cv2.LINE_AA)
        rows.append(cv2.copyMakeBorder(np.hstack([side, *row]), 0, 6, 0, 0, cv2.BORDER_CONSTANT, value=dark))
    return cv2.imencode(".jpg", np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


# --- the words ------------------------------------------------------------------------------------

def plain(text: str | None) -> str:
    """A text as one person types it and another: one space at a time, and each accent on its letter."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()


def drawn_claim(shot: str) -> str | None:
    """A word that would put writing or a promise into a picture. Some words of the shared list mean wrinkles or a cure in one
    language, and something plain in English: a woman rides a bicycle."""
    from adapters import product_ad

    for words in (product_ad.WRITTEN, product_ad.PROMISED):
        if found := next((one.group(0) for one in words.finditer(shot) if one.group(0).casefold() not in ("rides", "bore", "cura", "dolor")), None):
            return found
    return None


def pauses(samples: np.ndarray, most: float) -> list[float]:
    """The seconds up to `most` at which a voice or the music stops for a moment, and a cut breaks no word."""
    size = audio.SR // 50
    levels = 10 * np.log10((samples.mean(axis=0)[:samples.shape[1] // size * size].reshape(-1, size) ** 2).mean(axis=1) + 1e-10)
    if not len(levels):
        return []
    quiet, out, start = levels < float(np.percentile(levels, 75)) - 16, [], None
    for n, still_ in enumerate([*quiet, False]):
        if still_ and start is None:
            start = n
        elif not still_ and start is not None:
            if n - start >= 4 and 0.8 < (middle := (start + n) / 100) <= most:
                out.append(round(middle, 2))
            start = None
    return out


def listed(text: str | None) -> list[str]:
    """What stands between slashes that have a space on each side."""
    return [one.strip() for one in re.split(r"\s/(?=\s)", f" {plain(text)} ")] if plain(text) else []


def slug(text: str, words: int = 5) -> str:
    """A few words as a part of a file's name, in letters that every computer keeps."""
    flat = "".join(c for c in unicodedata.normalize("NFKD", text.lower().replace("ß", "ss").replace("đ", "dj").replace("ł", "l")) if not unicodedata.combining(c))
    return "-".join(re.findall(r"[^\W_]+", re.sub(r"['’]", "", flat))[:words])[:48].strip("-")


def reading(text: str) -> float:
    """How long a line has to stand until everybody has read it, in seconds: a little over three words a second."""
    return 0.4 + max(len(text.split()), len(text) / 6) / 3.4


def _ways(words: list[str], count: int) -> list[list[list[str]]]:
    """Every way to break some words into this many lines."""
    return [[words]] if count == 1 else [[words[:n], *rest] for n in range(1, len(words) - count + 2) for rest in _ways(words[n:], count - 1)]


def _broken(text: str, px: float, weight: int, room: float, most: int) -> list[list[str]] | None:
    """A text on as few lines as fit, all nearly as long. No word stands alone on a line when there are more than three, and no
    line ends with a small word that belongs to the next one, wherever that can be."""
    letters, words = captions._type(px, weight), text.split()

    def wide(way: list[list[str]]) -> float:
        return max(letters.width(" ".join(one)) for one in way)
    for count in range(1, min(most, len(words)) + 1):
        ways = _ways(words, count)
        ways = [w for w in ways if len(words) <= 3 or all(len(one) > 1 for one in w)] or ways
        if fits := [w for w in ways if wide(w) <= room]:
            return min(fits, key=lambda w: wide(w) + 0.3 * room * sum(one[-1].casefold() in SMALL_WORDS for one in w[:-1]))
    return None


def typeset(text: str) -> str:
    """A line as a printer sets it: the marks that a keyboard makes straight are bent."""
    text = re.sub(r"(?<=\w)'(?=\w)|(?<=\w)'(?=\s|$)", "’", plain(text))
    return re.sub(r'"([^"]*)"', r"“\1”", text)


def _block(rows: list[dict], width: int) -> dict:
    """Some lines in the middle of the width, under one another. A row has its `lines` of words, their letter size `px`, their
    `weight` and the space `above` them. It gives the coverage of the letters, and of the shadow under them."""
    pad = math.ceil(rows[0]["px"] * 0.9)
    set_, y, widest = [], float(pad), 0.0
    for row in rows:
        letters = captions._type(row["px"], row["weight"])
        y += row.get("above", 0)
        for n, words in enumerate(row["lines"]):
            y += row["px"] * (LEAD if n else 0.78)
            text = " ".join(words)
            set_.append((letters, text, (width - letters.width(text)) / 2, y))
            widest = max(widest, letters.width(text))
        y += row["px"] * 0.22
    size, px = (width, math.ceil(y + pad)), rows[0]["px"]
    ink = np.clip(sum(letters.mask(text, x, base, size) for letters, text, x, base in set_), 0, 1)
    edge = np.clip(1.5 * captions._blur(np.roll(ink, max(1, round(px * 0.025)), axis=0), px * 0.05), 0, 1)
    shade = 1 - (1 - 0.55 * edge) * (1 - 0.46 * np.clip(1.8 * captions._blur(ink, px * 0.40), 0, 1))
    return {"ink": ink, "shade": shade, "pad": pad, "high": size[1] - 2 * pad, "wide": round(widest), "smallest": min(row["px"] for row in rows)}


def _room(width: int, height: int) -> float:
    left, _, right, *_ = captions.area(width, height)
    return min(right - left, 0.86 * width)


@functools.lru_cache(maxsize=64)
def line(text: str, width: int, height: int, largest: float = LETTERS[0]) -> dict | None:
    """One line of an ad, as large as it fits on two lines, or on three smaller ones, and no larger than `largest`. None when it
    is too long."""
    text = typeset(text)
    for share in (one for one in LETTERS if one <= largest):
        px = round(min(width, height) * share)
        if len(text.split()) <= 3 and share > LETTERS[2] and (one := _broken(text, round(min(width, height) * LETTERS[2]), WEIGHT, _room(width, height), 1)) and _broken(text, px, WEIGHT, _room(width, height), 1) is None:
            continue   # two or three words stand better on one line that is a little smaller than with one of them alone
        if got := _broken(text, px, WEIGHT, _room(width, height), 2 if share > 0.085 else 3):
            return _block([{"lines": got, "px": px, "weight": WEIGHT}], width)
    return None


@functools.lru_cache(maxsize=16)
def closing(name: str, said: str, address: str, width: int, height: int, smaller: int = 0) -> dict | None:
    """The end of an ad: the name as its largest words, one line under it, and where to go. `smaller` takes that many steps down
    in size. None when one of them does not fit."""
    short, rows = min(width, height), []
    for text, shares, weight, most, above in ((name, LETTERS[smaller:], WEIGHT, 2, 0.0), (said, (0.054, 0.048, 0.042)[min(smaller, 2):], 560, 2, 0.030), (address, (0.046, 0.040, 0.034)[min(smaller, 2):], 620, 1, 0.034)):
        if text := typeset(text):
            got = next(((px, lines) for px in (round(short * share) for share in shares) if (lines := _broken(text, px, weight, _room(width, height), most))), None)
            if got is None:
                return None
            rows.append({"lines": got[1], "px": got[0], "weight": weight, "above": above * short if rows else 0.0})
    return _block(rows, width) if rows else None


def set_line(text: str, seen: list[np.ndarray], width: int, height: int, where: str = "auto") -> tuple[dict, dict]:
    """A line with its place. Its letters get a little smaller before it lies on something."""
    return _set([line(text, width, height, largest) for largest in LETTERS], seen, width, height, where)


def set_end(name: str, said: str, address: str, seen: list[np.ndarray], width: int, height: int, where: str = "auto") -> tuple[dict, dict]:
    """The end with its place, in the same way: beside the product, and not on it."""
    return _set([closing(name, said, address, width, height, smaller) for smaller in range(len(LETTERS))], seen, width, height, where)


def _set(blocks: list[dict | None], seen: list[np.ndarray], width: int, height: int, where: str) -> tuple[dict, dict]:
    best = None
    for n, block in enumerate(blocks):
        if block is None or best and (block["wide"], block["high"]) == (best[1]["wide"], best[1]["high"]):
            continue
        spot = place(block, seen, width, height, where)
        cost = spot["cost"] + 0.10 * n + (0.35 if spot["on"] else 0.0)
        if best is None or cost < best[0]:
            best = cost, block, spot
        if spot["clear"] and not spot["on"] and spot["cost"] < 2 * CALM:
            break
    return best[1], best[2]


def _faces(seen: list[np.ndarray]) -> list[tuple[float, float, float, float]]:
    """Every face in these frames, as shares of the picture: left, top, right, bottom. A small one counts too, because somebody
    who comes closer starts small, and rides or walks into the words."""
    if not face.available():
        return []
    high, wide = seen[0].shape[:2]
    return [(one["x"] / wide, (one["y"] - 0.12 * one["h"]) / high, (one["x"] + one["w"]) / wide, (one["y"] + one["h"]) / high)
            for frame in seen for one in face.detect_face_boxes(frame, score_threshold=0.84) if one["h"] >= 0.022 * high]


def place(words: dict, seen: list[np.ndarray], width: int, height: int, where: str = "auto") -> dict:
    """Where a block of words stands: the calmest place of the part that no app covers, off every face in every frame, and rather
    high than low. In a wide picture it may move to a side. `where` keeps it in the upper or the lower part (`high`, `low`).
    In a wide picture `left` and `right` name the side. `seen` are smaller frames of the time in which it stands. It gives the `top`,
    how far it moves to the side (`shift`), whether it is `clear` of faces, whether it lies `on` a thing, the colour of the words (`ink`), and how much `darker`
    the ground has to be for them. On a light wall the words are dark and need nothing under them."""
    side, top, _, bottom, _ = captions.area(width, height)
    scale, faces = seen[0].shape[1] / width, _faces(seen)
    greys = [cv2.cvtColor(one, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255 for one in seen]
    edges = np.stack([np.hypot(cv2.Sobel(one, cv2.CV_32F, 1, 0), cv2.Sobel(one, cv2.CV_32F, 0, 1)) for one in greys[::2]]).max(axis=0)
    # Something that moves through the words covers them or is covered.
    soft = np.stack([cv2.GaussianBlur(one, (0, 0), 3.0) for one in greys])
    moves = np.abs(soft - np.median(soft, axis=0)).max(axis=0) if len(greys) > 2 else np.zeros_like(greys[0])
    first, last = round(top), max(round(top) + 1, round(bottom - words["high"]))
    first, last = (first, first + max(1, (last - first) // 4)) if where == "high" else (last - max(1, (last - first) // 4), last) if where == "low" else (first, last)
    room = (width - words["wide"]) / 2 - side
    shifts = [0, *(side_ * round(share * room) for share in (0.55, 0.8, 1.0) for side_ in (-1, 1))] if width > 1.35 * height and room > 0.08 * width else [0]
    shifts = [one for one in shifts if one < 0] or shifts if where == "left" else [one for one in shifts if one > 0] or shifts if where == "right" else shifts
    best: dict = {}
    for shift in shifts:
        left, right = (width - words["wide"]) / 2 + shift, (width + words["wide"]) / 2 + shift
        x0, x1 = round(left * scale), max(round(left * scale) + 2, round(right * scale))
        for y in range(first, last, max(8, height // 60)):
            a, b = round(y * scale), max(round(y * scale) + 2, round((y + words["high"]) * scale))
            # A thing under one corner of the words is as bad as one under all of them, so the worst part counts beside the whole.
            tiles = [float(np.percentile(tile, 88)) for row in np.array_split(edges[a:b, x0:x1], 3) for tile in np.array_split(row, 5, axis=1) if tile.size]
            thing = max(tiles, default=0.0)
            busy = 0.5 * float(np.percentile(edges[a:b, x0:x1], 90)) + 0.5 * thing + MOVES * float(np.percentile(moves[a:b, x0:x1], 88))
            on, beside = (sum(left < (x2 + free) * width and right > (x1_ - free) * width and y < (y2 + free) * height and y + words["high"] > (y1 - free) * height for x1_, y1, x2, y2 in faces)
                          for free in (0.0, FACE))
            cost = busy + (10.0 + on if on else 0.4 if beside else 0.0) + 0.10 * (y - top) / max(1.0, bottom - top) + (0.06 if shift else 0.0)
            if not best or cost < best["cost"]:
                light, dark = max(float(np.percentile(one[a:b, x0:x1], 90)) for one in greys), min(float(np.percentile(one[a:b, x0:x1], 8)) for one in greys)
                best = {"top": y, "shift": shift, "cost": cost, "clear": not on, "on": thing > THING and thing > 1.9 * float(np.median(tiles)), "ink": DARK if dark > PALE else LIGHT,
                        "darker": 0.0 if dark > PALE else 1.0 if light < 0.45 and busy < CALM else 1.45 if light < 0.72 else 1.9}
    return best


def lay(frame: np.ndarray, words: dict, spot: dict, strength: float) -> None:
    """Lay a block of words on a frame, between nothing (0) and all of it (1)."""
    if strength <= 0:
        return
    y = spot["top"] - words["pad"]
    a, b = max(0, y), min(frame.shape[0], y + words["ink"].shape[0])
    ink, shade = (np.roll(words[name][a - y:b - y], spot.get("shift", 0), axis=1)[:, :, None] for name in ("ink", "shade"))
    ink, shade = ink * strength, np.clip(shade * spot["darker"], 0, 0.86) * strength
    frame[a:b] = (frame[a:b] * (1 - shade) * (1 - ink) + np.float32(spot.get("ink", LIGHT)[::-1]) * ink).round().astype(np.uint8)


def comes(at: float, start: float, stop: float | None) -> float:
    """How much of some words is there at a second. Words that open a film stand in its first frame, and words without a
    `stop` stay to the end."""
    if at < start or stop is not None and at > stop:
        return 0.0
    return (1.0 if start <= 0 else min(1.0, (at - start) / 0.18)) * (1.0 if stop is None else min(1.0, (stop - at) / 0.12))


# --- writing ----------------------------------------------------------------------------------------

def rate(fps: float) -> str:
    """A rate as ffmpeg keeps it exactly: 29.97 is 30000/1001."""
    return next((f"{whole * 1000}/1001" for whole in (24, 30, 48, 60, 120) if abs(fps - whole * 1000 / 1001) < 0.002), f"{fps:g}")


def tags(matrix: str) -> list[str]:
    """The colours of a film as its file names them. A player guesses when it does not."""
    return ["-color_primaries", matrix, "-color_trc", "bt709" if matrix == "bt709" else "smpte170m", "-colorspace", matrix, "-color_range", "tv"]


def write(out: Path, pictures: Iterable[np.ndarray], size: tuple[int, int], fps: str, matrix: str, *, lossless: bool = False) -> int:
    """Write frames as a film without sound, in colours of this kind. It gives how many there were."""
    pipe = subprocess.Popen([audio._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{size[0]}x{size[1]}", "-r", fps, "-i", "-",
                             "-vf", f"scale=out_color_matrix={matrix}:out_range=tv,format=yuv420p", *tags(matrix), "-c:v", "libx264", "-preset", "veryfast" if lossless else "medium",
                             *(["-qp", "0"] if lossless else ["-crf", "16"]), "-an", str(out)], stdin=subprocess.PIPE)
    many = 0
    try:
        for picture in pictures:
            pipe.stdin.write(np.ascontiguousarray(picture).tobytes())
            many += 1
    finally:
        pipe.stdin.close()
        failed = pipe.wait()
    if failed or not many:
        raise RuntimeError("the film could not be written")
    return many


# --- the sound ----------------------------------------------------------------------------------------

def tracks(path: Path) -> dict:
    """What there is to know of the sound of a film: how many `tracks` it has, the `channels` of the first, and how many seconds
    its picture starts `late`."""
    told = json.loads(audio._run_ffprobe(["-v", "error", "-show_entries", "stream=codec_type,channels,start_time:stream_disposition=attached_pic:format=start_time", "-of", "json", str(path)]).stdout or "{}")
    streams = told.get("streams") or []
    film_ = next((one for one in streams if one["codec_type"] == "video" and not (one.get("disposition") or {}).get("attached_pic")), {})
    heard = [one for one in streams if one["codec_type"] == "audio"]
    def second(value: object) -> float:
        return float(value) if value not in (None, "N/A") else 0.0
    return {"tracks": len(heard), "channels": heard[0].get("channels", 2) if heard else 0, "late": max(0.0, second(film_.get("start_time")) - second((told.get("format") or {}).get("start_time")))}


def sound(path: Path) -> np.ndarray:
    """The first sound of a film from its first frame on, at 48 kHz, in two channels. One channel stands in both as it is."""
    facts = tracks(path)
    both = "pan=stereo|c0=c0|c1=c0," if facts["channels"] == 1 else ""
    told = audio._run_ffmpeg(["-v", "error", "-i", str(path), "-map", "0:a:0", "-vn", "-af", f"{both}aresample={audio.SR}:async=1:first_pts=0", "-ac", "2", "-f", "f32le", "-"], binary=True).stdout
    return np.frombuffer(told, np.float32).reshape(-1, 2).T.astype(np.float64)[:, round(facts["late"] * audio.SR):]


def fitted(samples: np.ndarray, count: int) -> np.ndarray:
    """A sound of exactly this many samples: cut, or with silence at its end."""
    return np.pad(samples[:, :count], ((0, 0), (0, max(0, count - samples.shape[1]))))


def loudness(samples: np.ndarray, folder: Path) -> float | None:
    """How loud a sound is over its whole length, in LUFS. A short one is measured as if it went on. None for silence."""
    if samples.shape[1] < audio.SR // 4 or float(np.abs(samples).max()) < 1e-4:
        return None
    path = folder / "loud.wav"
    audio.write_wav(path, np.tile(samples, (1, max(1, math.ceil(3 * audio.SR / samples.shape[1])))))
    got = audio.measure_loudness(path)["integrated_lufs"]
    return float(got) if got is not None and np.isfinite(got) and got > -60 else None


def fade_out(samples: np.ndarray, seconds: float = 0.012) -> np.ndarray:
    """A sound that ends without a click."""
    out, n = samples.copy(), min(samples.shape[1], round(seconds * audio.SR))
    if n:
        out[:, -n:] *= np.cos(np.linspace(0, np.pi / 2, n)) ** 2
    return out
