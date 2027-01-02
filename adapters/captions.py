"""Draw the words of a finished video on it, in one pass on this computer: check the file before it has a price, hand out
its sound alone, and set the captions once the transcript is there. Nothing here opens a network, and nothing is paid.

The film is decoded, drawn on and written with the time stamps that it came with. No frame is added, dropped or moved,
nothing is made even on the way, and the sound is copied. `caption_words.py` holds the words, the phrases and the lines."""
from __future__ import annotations

import functools
import io
import json
import math
import tempfile
import wave
from pathlib import Path

import cv2
import numpy as np
import yaml

from adapters import audio, caption_doubts, caption_file, caption_find, caption_place, caption_times, caption_words, given, paths, words_here

Unusable = given.Unusable
MADE = "transcript"            # what the paid part gives, for the answer that has to say that it cannot be used
SUFFIX = "captions"
MARK = "Captions drawn on it"  # stands in the file's own comment, so that a second set is never drawn over the first
FONT = "tiktok-sans.ttf"       # drawn for words on a phone. It has Latin with every accent, Cyrillic and Greek
AXES = {"opsz": 36, "wdth": 100, "slnt": 0}
WHITE, GOLD = (255, 255, 255), (255, 214, 74)
# The looks. `later` is how strong a word stands at least that is not said yet, `now` the colour of the word that is being
# said. `auto` is clean, and plate for a clip whose ground is too light or too restless for words without one.
STYLES = {
    "clean": {"weight": 680, "later": 0.75, "now": None, "plate": 0.0},
    "word": {"weight": 760, "later": 1.0, "now": GOLD, "plate": 0.0},
    "plate": {"weight": 620, "later": 1.0, "now": None, "plate": 0.84},
}
FINE = 3                       # each letter is drawn this many times larger and brought down, for its edge
STEPS = (0.75, 0.8, 0.85, 0.9, 0.95, 1.0)   # how strong the words that come next can stand: the first that can be read ahead
READ, LIGHT_GROUND = 3.0, 1.75  # the contrast that a dimmed word needs, as large letters do, and the one below which even white is lost
RESTLESS, OFTEN = 0.2, 0.2    # how much the ground changes from letter to letter before it is restless, and in which share of the time
LEADING, ROOM = 1.2, 0.98      # from line to line in letter sizes, and how much of the width a line may fill
# By shape: the letter size as a share of the shorter measure, and the widest line as a share of the width.
SETTING = {"tall": (0.061, 0.70), "square": (0.056, 0.80), "wide": (0.062, 0.62)}
NUMBERS = 24                   # how many numbers the answer lists
SETTING_MOST = 0.90            # no line is ever wider than this share of the picture
FEWEST = 240                   # below this many pixels on the short side no letter can be read
SIZES = (1.0, 0.92, 0.85)      # how small the letters of a clip may get, so that they stand off a face and off the text of the apps
QUIET = 0.004                  # a sound that never gets louder than this share of full scale is silence
HZ = 16000                     # what a recogniser listens at
EVERYWHERE = ("aac", "mp3", "ac3", "eac3", "alac")   # the sounds that every player plays from an MP4
LIGHT = {"arib-std-b67": 0.75, "smpte2084": 0.58}   # white paper in an HDR film: full white would glare
# Codes that a transcript may be asked for, by the letters that the language is written in. Only these three can be drawn.
READS = frozenset("af az be bg bs ca cs cy da de el en es et eu fi fo fr gl ha haw hr ht hu id is it jw kk la lb ln lt lv mg mi mk ms mt nl nn no oc "
                  "pl pt ro ru sk sl sn so sq sr su sv sw tg tk tl tr tt uk uz vi yo".split())
OTHERS = {"Devanagari": "hi mr ne sa", "Arabic": "ar fa ur ps sd", "Chinese": "zh yue", "Japanese": "ja", "Korean": "ko", "Hebrew": "he yi",
          "Bengali": "bn as", "Tamil": "ta", "Telugu": "te", "Thai": "th", "Gujarati": "gu", "Punjabi": "pa", "Kannada": "kn", "Malayalam": "ml",
          "Sinhala": "si", "Khmer": "km", "Lao": "lo", "Burmese": "my", "Tibetan": "bo", "Amharic": "am", "Armenian": "hy", "Georgian": "ka"}
SAY_SCRIPT = "Only Latin, Cyrillic and Greek letters can be drawn, so stop here when the speech is written in others, such as Hindi or Arabic."
SAY_MUTE = "Nobody seems to speak in this video: it sounds like music alone. The transcript is paid also when it finds no words, so ask the person before the yes."
SAY_QUIET = "Nobody seems to speak in this video: it sounds like music alone. A model that hears no words can invent some, so read each caption."
SAY_TWICE = "This video seems to show captions already, such as at {at}, and new ones would be drawn over them. Is there a version without them?"


# --- the letters -----------------------------------------------------------------------------------

@functools.lru_cache(maxsize=4)
def _face_file(name: str) -> tuple[bytes, dict, list, int, list[str]]:
    """A font of the Kit: its bytes, the glyph of each character, its lookups of pairs, its units, and its axes in order."""
    from fontTools.ttLib import TTFont

    blob = (paths.fonts_dir() / name).read_bytes()
    font = TTFont(io.BytesIO(blob), lazy=True)
    table = font["GPOS"].table
    wanted = {n for f in table.FeatureList.FeatureRecord if f.FeatureTag == "kern" for n in f.Feature.LookupListIndex}
    lookups = [[getattr(sub, "ExtSubTable", sub) for sub in table.LookupList.Lookup[n].SubTable] for n in sorted(wanted)]
    return blob, font.getBestCmap(), lookups, font["head"].unitsPerEm, [axis.axisTag for axis in font["fvar"].axes]


@functools.lru_cache(maxsize=8192)
def _pair(name: str, left: str, right: str) -> float:
    """How far two letters move together or apart, in letter sizes. The drawing library knows only the old way in which a
    font says it, and the fonts of the Kit use the new one."""
    _, glyphs, lookups, units, _ = _face_file(name)
    one, two = glyphs.get(ord(left)), glyphs.get(ord(right))
    if one is None or two is None:
        return 0.0
    moved = 0
    for subtables in lookups:
        for sub in subtables:
            if one not in sub.Coverage.glyphs:
                continue
            if sub.Format == 1:
                pairs = sub.PairSet[sub.Coverage.glyphs.index(one)].PairValueRecord
                value = next((pair.Value1 for pair in pairs if pair.SecondGlyph == two), None)
                if value is None:
                    continue
            else:
                value = sub.Class1Record[sub.ClassDef1.classDefs.get(one, 0)].Class2Record[sub.ClassDef2.classDefs.get(two, 0)].Value1
            moved += getattr(value, "XAdvance", 0) or 0
            break
    return moved / units


def lacks(text: str) -> str:
    """The characters of a text that the font does not have."""
    glyphs = _face_file(FONT)[1]
    return "".join(dict.fromkeys(c for c in text if not c.isspace() and ord(c) not in glyphs))


class Type:
    """The font at one size and weight. A width is in pixels of the picture."""

    def __init__(self, px: float, weight: int):
        from PIL import ImageFont

        self.px = px
        self.font = ImageFont.truetype(io.BytesIO(_face_file(FONT)[0]), max(1, round(px * FINE)), layout_engine=ImageFont.Layout.BASIC)
        self.font.set_variation_by_axes([{**AXES, "wght": weight}[axis] for axis in _face_file(FONT)[4]])
        self.steps: dict[str, list[float]] = {}

    def places(self, text: str) -> list[float]:
        """Where each letter of a text stands, and where the text ends, in fine pixels."""
        if text not in self.steps:
            at, out = 0.0, []
            for n, c in enumerate(text):
                at += _pair(FONT, text[n - 1], c) * self.px * FINE if n else 0.0
                out.append(at)
                at += self.font.getlength(c)
            self.steps[text] = [*out, at]
        return self.steps[text]

    def width(self, text: str) -> float:
        return self.places(text)[-1] / FINE

    def mask(self, text: str, x: float, y: float, size: tuple[int, int]) -> np.ndarray:
        """A text whose first letter starts at x on the base line y, as coverage from 0 to 1 on a picture of `size`."""
        from PIL import Image, ImageDraw

        sheet = Image.new("L", (size[0] * FINE, size[1] * FINE), 0)
        pen = ImageDraw.Draw(sheet)
        for c, at in zip(text, self.places(text)):
            pen.text((x * FINE + at, y * FINE), c, font=self.font, fill=255, anchor="ls")
        return cv2.resize(np.asarray(sheet), size, interpolation=cv2.INTER_AREA).astype(np.float32) / 255


@functools.lru_cache(maxsize=4)
def _type(px: float, weight: int) -> Type:
    return Type(px, weight)


# --- where words may stand ----------------------------------------------------------------------------

def _shape(width: int, height: int) -> str:
    return "tall" if width / height < 0.72 else "wide" if width / height > 1.35 else "square"


@functools.lru_cache(maxsize=32)
def area(width: int, height: int) -> tuple[float, float, float, float, float]:
    """The part of a picture that no app lays anything over, from the sizes in `packs/`: left, top, right and bottom in
    pixels, the same on both sides, so that the words stay in the middle. All apps that show this shape count at once,
    because nobody says where the video goes. The last number is how low the words may go when a face fills all of an
    upright picture: the lower edge that every app but the strictest one keeps free."""
    boxes = []
    for path in sorted((paths.packs_dir() / "sizes").glob("*.yaml")):
        for name, size in ((yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("sizes") or {}).items():
            wide, high = size["px"]
            if name != "thumbnail":   # a still that is shown very small
                left, top, right, bottom = size["safe"]
                boxes.append((abs(math.log(wide / high) - math.log(width / height)), (left / wide, top / high, right / wide, bottom / high)))
    near = min(off for off, _ in boxes)
    fit = [box for off, box in boxes if off < near + 0.01]
    left, top, right, bottom = max(b[0] for b in fit), max(b[1] for b in fit), min(b[2] for b in fit), min(b[3] for b in fit)
    side = max(left, 1 - right)
    lower = [b[3] for b in fit if b[3] > bottom + 0.001] if _shape(width, height) == "tall" else []
    return side * width, top * height, (1 - side) * width, bottom * height, (min(lower) if lower else bottom) * height


def smaller(film: Path, width: int, height: int) -> tuple[Path, list[float]]:
    """A small copy of the film that has every frame of it, to look at, and the time of each frame."""
    wide = 480 if width <= height else 640
    out = film.with_name("small.mp4")
    audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-map", "0:v:0", "-an", "-vf",
                       f"scale={wide}:{max(2, round(wide * height / width / 2) * 2)},setsar=1,format=yuv420p", "-fps_mode", "passthrough",
                       "-enc_time_base", audio.own_clock(), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", str(out)], timeout=1800)
    return out, given.shown(out)


def _looked(small: Path):
    """The frames of the small copy, one after another."""
    reader = cv2.VideoCapture(str(small))
    try:
        while (got := reader.read())[0]:
            yield got[1]
    finally:
        reader.release()


def _alike(one: np.ndarray, two: np.ndarray) -> float:
    """How much the shapes of two pictures stand in the same places: 1 for all of them."""
    return float((one * two).sum() / math.sqrt(float((one ** 2).sum() * (two ** 2).sum()) + 1e-3))


def _tones(one: np.ndarray, two: np.ndarray) -> float:
    """How much of two pictures has the same colours, wherever they stand."""
    first, second = (np.bincount(((look // 43).astype(int) @ (36, 6, 1)).ravel(), minlength=216) for look in (one, two))
    return float(np.minimum(first, second).sum() / max(1, first.sum()))


FLASH_FRAMES = 8
CUT_ALIKE, CUT_CLEAR, CUT_BLENDED, CUT_LIGHT, CUT_TONES = 0.3, 0.45, 0.8, 5.0, 0.6    # measured on the nine films of two live tests


def cuts(small: Path, times: list[float]) -> list[float]:
    """When one shot ends and the next begins: from one frame to the next, or the next but one when the frames are
    blended, nothing stands where it stood, while the frames on one side of it are alike. In a whip of the camera the
    likeness goes and comes by degrees, and a flash or a lightning changes the light and leaves the shapes."""
    past: list[tuple[np.ndarray, np.ndarray]] = []
    left: dict[int, np.ndarray] = {}   # the shapes before a break, until it is known whether they come back
    flashes: set[int] = set()
    likeness: dict[int, list[float]] = {1: [], 2: []}
    tones: list[float] = []
    change: dict[int, list[float]] = {1: [], 2: []}
    for frame in _looked(small):
        look = cv2.resize(frame, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
        grey = look.mean(axis=2)
        shape = grey - cv2.GaussianBlur(grey, (0, 0), 4)
        for wide in (1, 2):
            before = past[-wide] if len(past) >= wide else (look, shape)
            likeness[wide].append(_alike(shape, before[1]))
            change[wide].append(float(np.abs(look - before[0]).mean()))
        tones.append(_tones(look, past[-1][0]) if past else 1.0)
        now = len(likeness[1]) - 1
        left = {n: kept for n, kept in left.items() if now - n <= FLASH_FRAMES}
        if back := {n for n, kept in left.items() if _alike(shape, kept) > CUT_BLENDED}:   # there and back again: neither is a cut
            flashes |= {*back, now}
            left = {n: kept for n, kept in left.items() if n not in back}
        if likeness[1][-1] < CUT_BLENDED and past:
            left[now] = past[-1][1]
        past = [*past[-1:], (look, shape)]
    step, count = likeness[1], min(len(likeness[1]), len(times))
    found: list[int] = []
    for n in sorted(set(range(1, count)) - flashes):
        for wide in (1, 2):
            last = n + wide - 1
            if last >= count or (found and n - found[-1] < 3) or change[wide][last] < CUT_LIGHT:
                continue
            alike = likeness[wide][last]
            sides = [side for side in (step[max(1, n - 3):n], step[last + 1:last + 4]) if side]
            blended = wide == 1 or max(step[n], step[last]) < CUT_BLENDED
            calm = [min(side) - alike for side in sides]
            # From a still picture into a fast one: a whip of the camera when the colours stay, and another shot when they do not.
            clear = calm and max(calm) > CUT_CLEAR and (min(calm) > CUT_CLEAR / 2 or tones[n] < CUT_TONES)
            if (alike < CUT_ALIKE or alike < 2 * CUT_ALIKE and tones[n] < CUT_TONES) and blended and clear and (wide == 1 or all(min(side) > CUT_BLENDED for side in sides)):
                found.append(n)
                break
    return [times[n] for n in found]


# --- drawing --------------------------------------------------------------------------------------------

def _blur(mask: np.ndarray, sigma: float) -> np.ndarray:
    return cv2.GaussianBlur(mask, (0, 0), max(0.4, sigma))


def _over(top: np.ndarray, colour: tuple[int, int, int], under: np.ndarray, ground: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """One colour with its coverage over what is drawn already: the new coverage and the new colours."""
    both = top + under * (1 - top)
    share = (top / np.maximum(both, 1e-4))[..., None]
    return both, np.array(colour, np.float32) * share + ground * (1 - share)


def _fitting(caption: dict, look: dict, px: float, width: int) -> Type:
    """The letters of one caption: smaller than the others only for one very long word, or a long line that a person made."""
    px = caption.get("px", px)
    letters = _type(px, look["weight"])
    widest = max(letters.width(" ".join(line)) for line in caption["lines"])
    most = width * SETTING_MOST
    return letters if widest <= most else Type(px * most / widest, look["weight"])


def _edge(caption: dict, look: dict, px: float, width: int) -> float:
    """Where the lower edge of the letters stands in the sheet of a caption, from its top."""
    px = _fitting(caption, look, px, width).px
    return math.ceil(px * 1.1) + px * (0.80 + LEADING * (len(caption["lines"]) - 1) + 0.24)


def layout(caption: dict, look: dict, px: float, width: int) -> dict:
    """One caption, set: the coverage of each word (`masks`), what lies under them (`ground`) in its colour (`dark`).
    The sheet has the picture's full width."""
    letters, lines = _fitting(caption, look, px, width), caption["lines"]
    px, step = letters.px, letters.px * LEADING
    pad = math.ceil(px * 1.1)
    base = pad + px * 0.80
    size = width, math.ceil(base + step * (len(lines) - 1) + px * 0.24 + pad)
    masks, rows = [], []
    for n, line in enumerate(lines):
        text = " ".join(line)
        x, y, done = (width - letters.width(text)) / 2, base + n * step, 0
        rows.append((x, y, letters.width(text)))
        for word in line:
            masks.append(letters.mask(word, x + letters.places(text)[done] / FINE, y, size))
            done += len(word) + 1
    whole = np.clip(np.sum(masks, axis=0), 0, 1)
    dark: tuple[int, int, int] = (0, 0, 0)
    if look["plate"]:
        ground, dark = _plate(rows, px, size) * look["plate"], (14, 15, 18)
    else:   # a tight shadow for the edge, and a wide one that lowers a bright picture without looking like a box
        ground = 1 - (1 - 0.62 * np.clip(1.5 * _blur(np.roll(whole, max(1, round(px * 0.025)), axis=0), px * 0.055), 0, 1)) \
            * (1 - 0.50 * np.clip(1.9 * _blur(whole, px * 0.34), 0, 1))
    return {"masks": masks, "ground": ground, "dark": dark, "px": px}


def _plate(rows: list[tuple[float, float, float]], px: float, size: tuple[int, int]) -> np.ndarray:
    """One dark ground for all lines, with round corners outside and inside. Lines of nearly one length get one width, so
    that no small step shows."""
    sheet = np.zeros((size[1] * FINE, size[0] * FINE), np.float32)
    across, up, down = px * 0.42, px * 0.98, px * 0.42
    wide = [w for _, _, w in rows]
    if max(wide) - min(wide) < 2.6 * px:
        wide = [max(wide)] * len(wide)
    for n, (_, y, _) in enumerate(rows):
        left, right = (size[0] - wide[n]) / 2 - across, (size[0] + wide[n]) / 2 + across
        top = y - up if n == 0 else y - LEADING * px + down   # it starts where the line above ends
        sheet[round(top * FINE):round((y + down) * FINE), max(0, round(left * FINE)):round(right * FINE)] = 1
    soft = _blur(sheet, px * 0.17 * FINE)
    return cv2.resize(np.clip((soft - 0.5) * px * 0.42 * FINE + 0.5, 0, 1), size, interpolation=cv2.INTER_AREA)


def stills(caption: dict, look: dict, later: float = 1.0, light: float = 1.0, waits: bool = False) -> list[np.ndarray]:
    """The pictures of one caption that is set, one for each word as it is said, or a single one when nothing changes.
    `later` is how strong the words stand that are not said yet, the same for the whole caption. With `waits` one comes
    first in which no word is said."""
    masks, out = caption["masks"], []
    for said in range(-1 if waits else 0, len(masks)) if later < 1 or look["now"] else (0,):
        cover, colours = caption["ground"], np.zeros((*masks[0].shape, 3), np.float32) + np.array(caption["dark"], np.float32)
        for n, mask in enumerate(masks):
            colour = look["now"] if look["now"] and n == said else WHITE
            cover, colours = _over(mask * (later if n > said else 1.0), colour, cover, colours)
        out.append(np.dstack([np.clip(colours * light, 0, 255)[..., ::-1], cover * 255]).round().astype(np.uint8))
    return out


def _linear(value: np.ndarray) -> np.ndarray:
    return np.where(value <= 0.04045, value / 12.92, ((value + 0.055) / 1.055) ** 2.4)


def grounds(small: Path, times: list[float], captions: list[dict], look: dict, px: float, pieces: list[dict], width: int) -> list[dict]:
    """What is really behind each caption, in every frame in which it stands: `later`, how strong the words that come next
    have to be so that they can be read ahead in the worst of its frames, whether the ground is `white` most of the
    time, and how `restless` it is. A letter is seen against the picture a little beside it, where the shadow has thinned."""
    found: list[list[tuple[np.ndarray, float]]] = [[] for _ in captions]
    ready: list[dict | None] = [None] * len(captions)
    first = {one["caption"]: one["top"] for one in reversed(pieces)}
    at_caption = 0
    for at, picture in zip(times, _looked(small)):
        while at_caption < len(captions) and captions[at_caption]["end"] <= at:
            ready[at_caption] = None
            at_caption += 1
        if at_caption == len(captions):
            break
        if captions[at_caption]["start"] > at:
            continue
        n, scale = at_caption, picture.shape[1] / width
        if ready[n] is None:
            ready[n] = _beside(layout(captions[n], look, px, width), scale)
        here, top = ready[n], round(next((one["top"] for one in reversed(pieces) if one["caption"] == n and one["start"] <= at), first[n]) * scale)
        grey = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255
        strip = grey[max(0, top):top + here["shade"].shape[0]]
        shade = here["shade"][max(0, -top):][:strip.shape[0]]
        lit = strip * (1 - shade)
        words = [lit[ring[max(0, -top):][:strip.shape[0]]] for ring in here["rings"]]
        behind = np.array([np.percentile(word, 75) if word.size else 0.0 for word in words])   # the lighter part of what is there
        fine = strip - cv2.GaussianBlur(strip, (0, 0), max(1.0, here["px"] * 0.5))
        found[n].append((behind, float(np.sqrt((fine[here["near"][max(0, -top):][:strip.shape[0]]] ** 2).mean()))))
    out = []
    for frames in found:
        if not frames:
            out.append({"later": STEPS[0], "white": False, "restless": 0.0})
            continue
        behind = np.array([b for b, _ in frames])
        contrast = {step: (_linear(step + (1 - step) * behind) + 0.05) / (_linear(behind) + 0.05) for step in STEPS}
        later = next((step for step in STEPS if contrast[step].min() >= READ), 1.0)
        out.append({"later": later, "white": float(np.median(contrast[1.0].min(axis=1))) < LIGHT_GROUND,
                    "restless": float(np.median([r for _, r in frames])), "least": round(float(contrast[later].min()), 2)})
    return out


def _beside(sheet: dict, scale: float) -> dict:
    """A caption at the size of the small copy: the ring around each word in which its letters are told from the ground."""
    size = max(1, round(sheet["ground"].shape[1] * scale)), max(1, round(sheet["ground"].shape[0] * scale))
    px = sheet["px"] * scale
    rings, near = [], np.zeros((size[1], size[0]), bool)
    whole = cv2.resize(np.clip(np.sum(sheet["masks"], axis=0), 0, 1), size, interpolation=cv2.INTER_AREA)
    for mask in sheet["masks"]:
        letters = (cv2.resize(mask, size, interpolation=cv2.INTER_AREA) > 0.3).astype(np.uint8)
        far, close = (cv2.dilate(letters, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * max(1, round(px * k)) + 1,) * 2)) for k in (0.20, 0.05))
        ring = (far > 0) & (close == 0) & (whole < 0.2)
        rings.append(ring)
        near |= far > 0
    return {"shade": cv2.resize(sheet["ground"], size, interpolation=cv2.INTER_AREA), "rings": rings, "near": near, "px": px}


def setting(width: int, height: int, size: float = 1.0) -> tuple[float, float]:
    """The letter size and the widest line for a picture, in its pixels."""
    share, line = SETTING[_shape(width, height)]
    left, _, right, *_ = area(width, height)
    return share * size * min(width, height), min(line * width, right - left) * ROOM


def set_captions(words: list[dict], options: dict, width: int, height: int, language: str | None, size: float = 1.0, one_line: bool = False) -> list[dict]:
    """The captions of a film, in phrases and lines that fit its picture."""
    px, room = setting(width, height, size)
    letters = _type(px, STYLES["clean" if options["style"] == "auto" else options["style"]]["weight"])
    return caption_words.phrases(words, lambda text: letters.width(text) / room, language, one_line)


def _sheets(captions: list[dict], pieces: list[dict], later: float, look: dict, px: float, facts: dict, folder: Path) -> tuple[Path, int, int]:
    """Every picture of every caption as a file, with a list that says when each one comes. Also where the strip that they
    fill stands in the film, and how high it is, in stored pixels."""
    width, height, light = facts["width"], facts["height"], LIGHT.get(facts["transfer"], 1.0)
    top = max(0, min(one["top"] for one in pieces)) // 2 * 2
    ends = [one["top"] + math.ceil(_edge(captions[one["caption"]], look, px, width) + px * 1.2) for one in pieces]
    high = min(height - top, math.ceil((min(height, max(ends)) - top) / 2) * 2)
    lines, now = ["ffconcat version 1.0"], 0.0
    cv2.imwrite(str(folder / "none.png"), np.zeros((high, facts["across"], 4), np.uint8))

    def show(name: str, until: float) -> None:
        nonlocal now
        if until - now >= 0.001:
            lines.extend([f"file {name}", "option framerate 1000", f"duration {until - now:.3f}"])   # else the times snap to 1/25 s
            now = until

    for n, caption in enumerate(captions):
        mine = [one for one in pieces if one["caption"] == n]
        words = [w["start"] for w in caption["words"]]
        waits = words[0] - caption["start"] > 0.1   # it stands there before its first word is said, so no word is lit yet
        pictures = stills(layout(caption, look, px, width), look, later, light, waits)
        changes = ([caption["start"]] if waits and len(pictures) > 1 else []) + [caption["start"] if k == 0 and not waits else at for k, at in enumerate(words)]
        for one in mine:
            show("none.png", one["start"])   # before the caption, and where it waits behind a cut for a face to pass
            for k, picture in enumerate(pictures):
                until = one["end"] if k == len(pictures) - 1 else min(one["end"], changes[k + 1])
                if until - now < 0.001:
                    continue
                name = f"c{n}-{k}-{one['top']}.png"
                if not (folder / name).is_file():
                    sheet = np.zeros((high, width, 4), np.uint8)
                    a, b = max(0, one["top"] - top), min(high, one["top"] - top + picture.shape[0])
                    sheet[a:b] = picture[a + top - one["top"]:b + top - one["top"]]   # it can begin above the picture
                    if facts["across"] != width:
                        sheet = cv2.resize(sheet, (facts["across"], high), interpolation=cv2.INTER_AREA)
                    cv2.imwrite(str(folder / name), sheet, [cv2.IMWRITE_PNG_COMPRESSION, 1])
                show(name, until)
    show("none.png", now + 1.0)
    (folder / "list.txt").write_text("\n".join([*lines, "file none.png"]) + "\n", encoding="utf-8")
    return folder / "list.txt", top, high


def _told(film: Path) -> dict:
    """What the file says of its picture that has to stay as it is, and whether it holds captions."""
    info = json.loads(audio._run_ffprobe(["-v", "error", "-show_entries", "stream=codec_type,codec_name,pix_fmt,color_transfer,color_range,color_space:"
                                          "stream_disposition=attached_pic:format_tags=comment", "-of", "json", str(film)]).stdout or "{}")
    streams = info.get("streams") or []
    picture = next(s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic"))
    tags = (info.get("format") or {}).get("tags") or {}
    return {"transfer": picture.get("color_transfer"), "deep": "10" in str(picture.get("pix_fmt")) or "12" in str(picture.get("pix_fmt")),
            "full": picture.get("color_range") == "pc" or str(picture.get("pix_fmt")).startswith("yuvj"),
            "named": picture.get("color_space") not in (None, "unknown", "reserved"),
            "sound": next((s.get("codec_name") for s in streams if s.get("codec_type") == "audio"), None),
            "track": any(s.get("codec_type") == "subtitle" for s in streams), "ours": MARK in str(tags.get("comment") or "")}


def _draw(film: Path, sheets: tuple[Path, int, int], facts: dict, out: Path, only: int | None = None) -> bool:
    """Lay the captions on the film. The film's own frames carry the time, and each takes the caption that stands then.
    Its sound is copied. `only` so many frames are drawn to see whether it can be done. Whether the sound had to be written anew, because the new file cannot hold it as it was."""
    listed, top, _ = sheets
    deep = facts["deep"]
    range_ = "pc" if facts["full"] else "tv"
    same = f"colorspace={facts['matrix']}:range={range_}" if facts["named"] else "colorspace=unknown:range=" + ("pc" if facts["full"] else "unknown")
    table = "bt2020" if facts["matrix"].startswith("bt2020") else facts["matrix"]   # `scale` of an older ffmpeg knows only this name
    graph = (f"[1:v]format=rgba,scale=out_color_matrix={table}:out_range={range_},format=yuva420p{'10le' if deep else ''},setparams={same}[words];"
             f"[0:v:0]format=yuv420p{'10le' if deep else ''}[film];"
             f"[film][words]overlay=0:{top}:format=yuv420{'p10' if deep else ''}:eof_action=pass:repeatlast=0[v]")
    quick = facts["frames"] * facts["width"] * facts["height"] > 1800 * 1920 * 1080
    how = ["-c:v", "libx265", "-crf", "17", "-preset", "fast", "-tag:v", "hvc1", "-x265-params", "log-level=error"] if deep \
        else ["-c:v", "libx264", "-crf", "16", "-preset", "faster" if quick else "medium"]
    ends = ["-map_metadata", "-1", "-map_chapters", "-1", "-metadata", f"comment={MARK}", "-movflags", "+faststart", str(out)]
    sounds = [["-c:a", "copy"], ["-c:a", "aac", "-b:a", "256k"]]
    if out.suffix == ".mp4" and facts["sound_as"] not in EVERYWHERE:   # an MP4 takes it, and many players then stay silent
        sounds = sounds[1:]
    for sound in sounds:
        try:
            audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-f", "concat", "-safe", "0", "-i", str(listed), "-filter_complex", graph,
                               "-map", "[v]", *(["-frames:v", str(only)] if only else ["-map", "0:a:0"]), *how, "-fps_mode", "passthrough", "-enc_time_base", audio.own_clock(), *sound, *ends], timeout=7200)
            return sound[1] != "copy"
        except RuntimeError as err:
            fault = err
    raise Unusable(f"the captions could not be drawn ({str(fault)[-160:]})", "The transcript is kept. Give an MP4 copy of the video, and report this fault.")


# --- the two halves of the tool ------------------------------------------------------------------------------

def _sound(film: Path, most: float | None = None) -> tuple[bytes, float, float]:
    """The sound of a film as it leaves, in one channel and from the start of the film, so that a word's time is the film's
    own. Also its seconds and its loudest moment, from 0 to 1. Of a film that is too long, only a little more than `most`
    is read, because the rest would fill the memory for nothing."""
    out = film.with_name("sound.wav")
    try:
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-map", "0:a:0", "-vn", *(["-t", str(most + 2)] if most else []), "-af", "aresample=async=1:first_pts=0", "-ac", "1",
                           "-ar", str(HZ), "-c:a", "pcm_s16le", "-map_metadata", "-1", "-fflags", "+bitexact", str(out)])
        with wave.open(str(out)) as told:
            heard = np.frombuffer(told.readframes(told.getnframes()), np.int16)
    except (RuntimeError, wave.Error, EOFError):
        raise Unusable("the sound of the video cannot be read", "Give an MP4 or MOV file that plays with sound on this computer.") from None
    return out.read_bytes(), len(heard) / HZ, float(np.abs(heard.astype(np.int32)).max()) / 32768 if len(heard) else 0.0


def _drawable(film: Path, facts: dict, told: dict) -> None:
    """Refuse a film on which nothing can be drawn, before anything is paid. A few frames are tried."""
    fix = "Give an ordinary MP4 (H.264, standard colors) with an even width and height."
    if facts["stored"]["width"] % 2 or facts["stored"]["height"] % 2:
        raise Unusable(f"the video has {facts['width']} x {facts['height']} pixels, and a video that every player shows needs even numbers", fix)
    empty = film.with_name("none.png")
    cv2.imwrite(str(empty), np.zeros((16, facts["stored"]["height" if facts["turned"] else "width"], 4), np.uint8))
    film.with_name("list.txt").write_text(f"file {empty.name}\nduration 1\nfile {empty.name}\n", encoding="utf-8")
    try:
        _draw(film, (film.with_name("list.txt"), 0, 16), facts | told | {"sound_as": told["sound"]}, film.with_name("tried.mov"), only=5)   # a file of one frame of 4K in 10 bit cannot be written
    except Unusable:
        raise Unusable("the picture of the video is kept in a form on which nothing can be drawn here", fix) from None


def _language(code: str | None) -> str | None:
    """The code of the language that is spoken, or None to let the transcript find it."""
    if code in (None, "auto"):
        return None
    if code in READS:
        return code
    for script, codes in OTHERS.items():
        if code.split("-")[0].lower() in codes.split():
            raise Unusable(f"the captions would be in {script} letters, and no font here has them", "Nothing was paid. Use another captions program for this video.")
    short = code.replace("_", "-").split("-")[0].lower()
    if short in ("cnr", "me", "bhs", "sh"):
        raise Unusable(f"`{code}` is not a language that the transcript knows", "Use hr for Latin letters, or sr for Serbian.")
    raise Unusable(f"`{code}` is not a language code that can be used", f"Use {short}." if short in READS else "Use a code of two letters such as en, es, de or sr, or leave it out.")


def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The video, checked before any price, and its sound, which is all that leaves. `takes` is what the model's record
    says that it takes."""
    if not given.is_clip(blob):
        raise Unusable("the file is not a video that can be opened", "Give an MP4, MOV or WebM file with speech in it.")
    language = _language(options.get("language"))
    names = caption_words.names_of(options.get("names"))
    if options.get("names") and not names:
        raise Unusable("`--names` holds no name", 'Write them with commas between, such as "OpenClips, Kora Linen".')
    if options.get("words"):
        _file(options["words"])
    if odd := lacks("".join(n["name"] for n in names)):
        raise Unusable(f"the font has no letter for {' '.join(odd[:8])} in `--names`", "Write the name in Latin, Cyrillic or Greek letters.")
    with tempfile.TemporaryDirectory(prefix="openclips-look-") as folder:
        film = Path(folder) / "film.mp4"
        film.write_bytes(blob)
        facts = given.measured(film)
        told = _told(film)
        if told["ours"]:
            raise Unusable("this video has captions already, drawn by this command", "Give the original. Another style, place or name for it costs nothing more.")
        if told["track"]:
            raise Unusable("this video has captions already, as a track that a player can show", "Turn them on in the player, or give a copy without that track.")
        if not facts["sound"]:
            raise Unusable("the video has no sound, so there is no speech to write", "Give the version with sound.")
        if min(facts["width"], facts["height"]) < FEWEST:
            raise Unusable(f"the video has {facts['width']} x {facts['height']} pixels, too few to read letters on", "Give a larger copy of it.")
        _drawable(film, facts, told)
        most = (takes.get("audio") or {}).get("max_seconds")
        sound, seconds, loudest = _sound(film, most)
        mute = caption_times.only_music(film.with_name("sound.wav")) if loudest >= QUIET else False
        shows = caption_find.found(film) if facts["seconds"] and loudest >= QUIET else None
    if most and seconds > most:
        raise Unusable(f"the transcript takes at most {most / 60:g} minutes, and this video has {max(seconds, facts['seconds']) / 60:.1f}", "Cut it into parts, and give each part by itself.")
    if loudest < QUIET:
        raise Unusable("the sound of the video is silent, so there is no speech to write", "Give the version with sound.")
    return {"blob": blob, "ending": "mov" if blob[8:12] == b"qt  " else "mp4", "kind": "clip",
            "gives": ("mov", "mp4") if blob[8:12] == b"qt  " and str(told["sound"]).startswith("pcm") else ("mp4", "mov"),
            "sends": {"blob": sound, "ending": "wav", "as": "audio", "said": "only its sound, and the picture stays here",
                      "job": {"seconds": round(seconds, 3), **({"language": language} if language else {})}},
            "beside": ("srt",), "doubt": SAY_TWICE.format(at=_clock(shows)) if shows is not None else None,
            "warnings": [SAY_QUIET] * mute if options.get("where") == "computer" else [*([SAY_MUTE] if mute else []), *([] if language else [SAY_SCRIPT])]}


def here(sound: bytes, options: dict) -> dict:
    """The transcript, made on this computer and for nothing, in the form of the paid one."""
    return {"blob": json.dumps(words_here.heard(sound, _language(options.get("language")), READS), ensure_ascii=False).encode()}


def finish(source: bytes, answer: bytes, options: dict, ending: str) -> dict:
    """The video with its captions and the SRT file beside it, what was `measured`, and what the answer says of them."""
    heard, own_ears = json.loads(answer), options.get("where") == "computer"
    language = _language(options.get("language")) or caption_words.code_of(heard.get("language"))
    with tempfile.TemporaryDirectory(prefix="openclips-captions-") as held:
        folder = Path(held)
        film, out = folder / "film.mp4", folder / f"out.{ending}"
        film.write_bytes(source)
        facts = given.measured(film)
        told = _told(film)
        _sound(film)
        said = audio.believable(heard.get("words") or [], folder / "sound.wav")
        language = language or caption_words.guessed(said)   # the service does not always name it
        words = caption_words.spoken(said, language)
        words = caption_times.on_sound(words, caption_times.levels(folder / "sound.wav"))
        if not words:
            raise Unusable("nobody speaks in this video as far as the transcript can hear, so there is nothing to write",
                           "Check that it is the right file. For words on a video without speech, use a tool that sets text.")
        if odd := [c for c in lacks("".join(w["word"] for w in words)) if c.isalpha()]:
            raise Unusable(f"the speech is written in letters that no font here has, such as {' '.join(odd[:5])}",
                           "The words with their times are in the file named here. Use them in a captions program that draws this script.")
        gone = lacks("".join(w["word"] for w in words))
        words = [{**w, "word": kept} for w in words if (kept := "".join(c for c in w["word"] if c not in gone))]
        words = caption_words.going_on(words)
        words, twice = caption_doubts.as_spoken(words, language)
        names, changes, doubts, own, lost = caption_words.names_of(options.get("names")), [], [], None, {}
        if options.get("words"):   # the person's own file is the last word on what is said, so no name is looked for in it
            file = _file(options["words"])
            own, names, twice, lost = caption_file.merged(words, file, language), [], [], caption_file.differs(words, file, language)
            words = [w for one in own for w in one["words"]]
        else:
            words, changes, doubts = caption_words.named(words, names, language)
            texts = caption_words.fold(" ".join(w["word"] for w in words))
            twice = [one for one in twice if caption_words.fold(one["says"]) in texts]   # not the ones that `names` has answered
        facts |= {"transfer": told["transfer"], "deep": told["deep"], "full": told["full"], "named": told["named"], "sound_as": told["sound"],
                  "across": facts["stored"]["height" if facts["turned"] else "width"]}
        small, times = smaller(film, facts["width"], facts["height"])
        shots = cuts(small, times)
        wanted, style = options["style"], "clean" if options["style"] == "auto" else options["style"]
        spans = [(one["start"] - 0.3, one["end"] + 0.5) for one in own or set_captions(words, {"style": style}, facts["width"], facts["height"], language)]
        seen = caption_place.faces(_looked(small), times, spans, shots) if options["place"] == "auto" else [[] for _ in times]
        view = {"facts": facts, "seen": seen, "times": times, "cuts": shots, "language": language, "place": options["place"]}
        placed = _placed(words, own, style, view)
        behind = grounds(small, times, placed["captions"], STYLES[style], placed["px"], placed["pieces"], facts["width"])
        hard = _hard(placed["captions"], behind)
        if hard and wanted == "auto":
            style = "plate"
            placed = _placed(words, own, style, view)
        look, captions = STYLES[style], placed["captions"]
        # One strength for the whole clip, the one that its most difficult phrase needs: two side by side read as a mistake.
        later = max(look["later"], *(one["later"] for one in behind)) if look["later"] < 1 else 1.0
        anew = _draw(film, _sheets(captions, placed["pieces"], later, look, placed["px"], facts, folder), facts, out)
        now = given.measured(out)
        told_ = _said(facts, now, captions, words, language, options, names, changes, doubts, placed["pieces"], anew, style, hard,
                        {"twice": twice, "signs": [] if own else caption_doubts.signs(words, language), "rushed": caption_words.rushed(captions), "unshown": gone, **lost}, later)
        if (last := times[-1] + 0.02) < captions[-1]["start"]:   # the sound goes on when the picture has ended
            rest = " ".join(word for one in captions if one["start"] > last for line in one["lines"] for word in line)
            told_["warnings"].insert(0, f"The picture ends at {_clock(last)} and the voice goes on, so \"{rest[:80]}\" stands in the SRT file and on no picture.")
        if own_ears:
            told_["warnings"] = [*filter(None, [words_here.weak(language)]), *told_["warnings"]]
            if options.get("language") in (None, "auto"):
                others = [words_here.NAMES.get(code, code) for code in heard.get("unsure") or ()]
                told_["said"].append(f"The language was heard as {words_here.NAMES.get(language or '', 'one that has no name here')}.")
                told_["warnings"] = [*([f"It is not certain which language is spoken. It was taken for {words_here.NAMES.get(language or '', language)}, and it can be {' or '.join(others)}. When that is wrong, "
                                        "make the same call with --language and its code."] if others else []), *told_["warnings"]]
        return {"blob": out.read_bytes(), "ending": ending, "suffix": SUFFIX, "beside": {"srt": caption_words.srt(captions).encode()}, "older": True, **told_}


def _file(named: str) -> list[dict]:
    """The captions of a file that the person changed, when they can be drawn."""
    file = caption_file.read(named)
    if odd := lacks("".join(word for one in file for line in one["lines"] for word in line)):
        raise Unusable(f"the font has no letter for {' '.join(odd[:8])} in the file of `--words`", "Leave these signs out, and write in Latin, Cyrillic or Greek letters.")
    return file


def _placed(words: list[dict], own: list[dict] | None, style: str, view: dict) -> dict:
    """The captions of a film in one style, set, ended with their shots, and in their places. When a face or the text of an
    app is in the way, one line is tried instead of two, and then smaller letters for the whole clip: whatever breaks
    fewest rules. Captions that a person set (`own`) keep their lines."""
    facts, best = view["facts"], None
    width, height, look = facts["width"], facts["height"], STYLES[style]
    left, *edges = area(width, height)
    top, low, lowest = (edges[n] / height for n in (0, 2, 3))

    def tried(captions: list[dict], px: float) -> dict:
        captions = caption_words.timed([{key: value for key, value in one.items() if key != "px"} for one in captions], view["cuts"])
        for one in captions:
            widest = max(_type(px, look["weight"]).width(" ".join(line)) for line in one["lines"])
            if widest > width - 2 * left:
                one["px"] = px * (width - 2 * left) / widest
        boxes = [{"width": max(_fitting(one, look, px, width).width(" ".join(line)) for line in one["lines"]) / width,
                  "height": one.get("px", px) * (0.98 + LEADING * (len(one["lines"]) - 1)) / height} for one in captions]
        pieces, wrong = caption_place.settled(captions, boxes, view["seen"], view["times"], view["cuts"], (top, low, lowest), view["place"])
        return {"captions": captions, "pieces": pieces, "px": px, "wrong": wrong}

    for size, less in zip(SIZES, (0.0, 0.25, 1.0)):
        px = setting(width, height, size)[0]
        first = own or set_captions(words, {"style": style}, width, height, view["language"], size)
        ways = [tried(first, px)]
        if ways[0]["wrong"] and own is None:
            bad = {one["caption"] for one in ways[0]["pieces"] if one["bad"]}
            again = [new for n, one in enumerate(first) for new in (_lined(one, style, width, height, view["language"], size) if n in bad else [one])]
            ways.append(tried(again, px))
        for way in ways:
            if best is None or way["wrong"] + less < best["score"] - 1e-6:
                best = way | {"score": way["wrong"] + less}
        if best["wrong"] <= less or view["place"] != "auto":
            break
    for one in best["pieces"]:
        one["top"] = round(one["lower"] * height - _edge(best["captions"][one["caption"]], look, best["px"], width))
    return best


def _lined(caption: dict, style: str, width: int, height: int, language: str | None, size: float) -> list[dict]:
    """A caption of two lines as captions of one line each, when none of them is a single word or gone in a blink."""
    if len(caption["lines"]) < 2:
        return [caption]
    out = set_captions(caption["words"], {"style": style}, width, height, language, size, one_line=True)
    starts = [one["words"][0]["start"] for one in out] + [caption["end"]]
    fine = all(len(one["words"]) > 1 and len(one["lines"]) == 1 and b - a >= 0.9 and caption_words.speed(one["words"], b - a) < 22 for one, a, b in zip(out, starts, starts[1:]))
    return [{"words": one["words"], "lines": one["lines"]} for one in out] if fine else [caption]


def _hard(captions: list[dict], behind: list[dict]) -> str | None:
    """Why white words with a shadow are not enough for this clip: its ground is `light` or `restless` for a good part of
    the time in which words stand on it. None when they are."""
    lasts = [one["end"] - one["start"] for one in captions]
    share = {why: sum(s for s, one in zip(lasts, behind) if is_so(one)) / max(sum(lasts), 0.01)
             for why, is_so in (("light", lambda one: one["white"]), ("restless", lambda one: one["restless"] > RESTLESS))}
    return next((why for why in ("light", "restless") if share[why] >= OFTEN), None)


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


LOOK_SAID = {"clean": "clean, white letters with a soft shadow", "word": "word, with the spoken word in yellow", "plate": "plate, white letters on a dark ground"}


def _said(before: dict, now: dict, captions: list[dict], words: list[dict], language: str | None, options: dict, names: list[dict], changes: list[dict],
          doubts: list[dict], pieces: list[dict], anew: bool, style: str, hard: str | None, open_: dict, later: float) -> dict:
    wanted, covered = options["style"], [one["start"] for one in pieces if one["on"]]
    deep = [one["face"] if one["face"] is not None else one["start"] for one in pieces if one["deep"]]
    said = [f"{len(captions)} captions from {len(words)} words, and the same words as an SRT file.",
            f"The picture keeps its {now['width']} x {now['height']} pixels and {now['frames']} frames" + ("." if anew else ", and the sound is the original's own.")]
    said.append(f"The style is {LOOK_SAID[style]}." + (" The words that are not said yet are a little dimmer." if later < 0.97 else ""))
    if hard and wanted == "auto":
        said.append(f"The ground under the words is {'very light' if hard == 'light' else 'restless'} in this video, so they stand on a dark plate.")
    for name in dict.fromkeys(c["written"] for c in changes):
        heard = list(dict.fromkeys(c["heard"] for c in changes if c["written"] == name))
        said.append(f"{name} is written as you gave it, where the transcript had {' and '.join(heard[:3])}.")
    warnings = []
    if counts := caption_words.counted(words, language):
        listed = ", ".join(f"{int(one['at'] // 60)}:{int(one['at'] % 60):02} {one['text']}" for one in counts[:NUMBERS])
        warnings.append(f"Ask the person to read these numbers, because one can be misheard: {listed}" + (f", and {len(counts) - NUMBERS} more." if len(counts) > NUMBERS else "."))
    if clocks := caption_doubts.clocks(words):
        listed = ", ".join(f"{_clock(one['at'])} {one['says']}" for one in clocks[:NUMBERS])
        pairs = ", ".join(dict.fromkeys(f"{one['says']}={one['could']}" for one in clocks[:NUMBERS]))
        warnings.append(f"Written as a time of day, and each can be a price: {listed}. Ask the person. For a price, add it to --names like this, "
                        f"with the currency if you know it: \"{pairs}\". Leave out what is a time. It costs nothing.")
    for one in open_["twice"][:4]:
        ways = " or ".join(one["could"])
        warnings.append(f"At {_clock(one['at'])} it says \"{one['says']}\", in words, because that can be {ways}. Ask the person. For {one['could'][0]}, add "
                        f"\"{one['says']}={one['could'][0]}\" to --names, and for another reading write that. It costs nothing.")
    for one in open_["signs"][:5]:
        number, line = caption_words.standing(captions, one["word"])
        why = "Listen whether the voice asks there" if one["why"] == "question" else "Written like that it means \"still\", and without the accent \"even so\""
        warnings.append(f"At {_clock(one['at'])}, in caption {number} and from line {line} of the SRT file, it says \"{one['says']}\". It could be \"{one['could']}\". {why}.")
    if fast := open_["rushed"]:
        warnings.append(f"At {', '.join(_clock(one['start']) for one in fast[:4])} the speech is faster than people can read, so the caption there stands only a moment. "
                        "The words are all there. A shorter wording in the SRT file helps.")
    for one in open_.get("gone", [])[:4]:
        warnings.append(f"At {_clock(one['at'])} the voice says \"{one['words'][:60]}\", and the file of --words has no words for it, so no caption stands there. "
                        "Put them back when that was not meant.")
    if unshown := open_.get("unshown"):
        warnings.append(f"The font has no sign for {' '.join(unshown[:6])}, so it was left out. Say it in words in the SRT file when it matters.")
    if moved := open_.get("moved"):
        warnings.append(f"The times in the file of --words are not used, because each caption follows the voice. {len(moved)} were changed there, the first at "
                        f"{_clock(moved[0]['at'])}. Only words, commas and line breaks count.")
    if anew:
        warnings.append(f"The sound was written anew as AAC, because many players do not play {before['sound_as']} sound from an MP4.")
    if (now["frames"], now["width"], now["height"]) != (before["frames"], before["width"], before["height"]):
        warnings.append(f"It has {now['frames']} frames at {now['width']} x {now['height']}, and the original has {before['frames']} at "
                        f"{before['width']} x {before['height']}. Report this fault.")
    for name in dict.fromkeys(d["name"] for d in doubts):
        mine = [d for d in doubts if d["name"] == name]
        for heard in list(dict.fromkeys(d["heard"] for d in mine))[:2]:
            at = [_clock(d["at"]) for d in mine if d["heard"] == heard]
            all_ = "" if len(at) == 1 else f" That one correction puts {'both' if len(at) == 2 else f'all {len(at)}'} places right."
            warnings.append(f"At {', '.join(at[:-1])}{' and ' if len(at) > 1 else ''}{at[-1]} it says {heard}. If that is {name}, add \"{heard}={name}\" to --names.{all_} "
                            "It costs nothing.")
    text = caption_words.fold("".join(w["word"] for w in words))
    for name in names:
        if name["heard"]:   # a correction that changed nothing: "15000" was given, and "15,000" stands there
            if not any(c["written"].startswith(name["name"]) for c in changes) and name["heard"].casefold() != name["name"].casefold():
                warnings.append(f"\"{name['heard']}\" does not stand in these captions like that, so {name['name']} was not put anywhere. Copy the words from the SRT file as they stand there.")
            continue
        if caption_words.fold(name["name"]) not in text and not any(name["name"] in (d["name"], c.get("written")) for d in doubts for c in changes or [{}]):
            warnings.append(f"{name['name']} was not heard in this video, and nothing in it sounds like it.")
    if hard and wanted in ("clean", "word"):
        warnings.append(f"The ground under the words is {'very light' if hard == 'light' else 'restless'} in this video. With --style plate they "
                        "are easier to read, and it costs nothing.")
    if covered:
        warnings.append(f"At {', '.join(map(_clock, covered[:4]))} a face fills the picture and a caption stands on it. Look there, or try another --place.")
    if deep:
        warnings.append(f"At {', '.join(map(_clock, deep[:4]))} a face fills the picture, so the caption stands under the chin. TikTok and Shorts keep "
                        "that place free, and Instagram can lay its own text over it.")
    others = {"clean": ("the spoken word in color", {"style": "word"}), "word": ("without color, calmer", {"style": "clean"}),
              "plate": ("without the dark plate", {"style": "clean"})}[style]
    also = []
    for name in list(dict.fromkeys(d["name"] for d in doubts))[:3]:
        heard = next(d["heard"] for d in doubts if d["name"] == name)
        also.append({"what": f"With {heard} written as {name}", "options": {"names": f"{options['names']}, {heard}={name}"}})
    accents = {one["says"]: one["could"] for one in open_["signs"] if one["why"] == "accent"}
    if accents:
        pairs = ", ".join(f"{says}={could}" for says, could in accents.items())
        also.append({"what": f"With {' and '.join(accents.values())} without the accent", "options": {"names": ", ".join(filter(None, (options.get("names"), pairs)))}})
    also.append({"what": "With any word, number or comma changed: edit this SRT file, save it, and run this", "options": {"words": "@srt"}})
    also.append({"what": f"The same captions, {others[0]}", "options": others[1]})
    if style != "plate":
        also.append({"what": "The same captions on a dark plate, for a busy or very bright picture", "options": {"style": "plate"}})
    return {"measured": {**{key: now[key] for key in ("width", "height", "frames", "fps", "seconds", "sound")},
                         "from": {key: before[key] for key in ("width", "height", "frames", "fps", "seconds")},
                         "captions": len(captions), "words": len(words), "style": style, "language": language, "names": changes, "numbers": counts},
            "said": said, "warnings": warnings, "also": also}
