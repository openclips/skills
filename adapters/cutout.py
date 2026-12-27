"""Cut out the one thing that a person names, and finish it on this computer. One model shows which thing is meant
(`adapters/cutout_mark.py`), another finds its edges, and here the two are joined: the person's own pixels, the
transparency, and what stands behind it. Nothing here opens a network, and nothing here is paid.

A model takes a file of a limited size, so it can answer with a smaller picture. Only its transparency is used:
it is brought to the size of the photo, and every pixel that is wholly the subject stays the photo's own. A pixel
on the edge holds some of the old background in its colour. That part is taken out, so that a dark wall leaves no
dark line on a white page.
"""
from __future__ import annotations

import cv2
import numpy as np

from adapters import cutout_here, cutout_mark, given

CLEAR, SOLID = 6, 246          # transparency below and above these is noise of the model, and becomes none or all
FAR, NEAR = 90, 6              # how far, in pixels of a 1000 px picture, the colour of an edge is looked for, twice
APART, KEEP = 80, 0.25        # how much the two sides of an edge differ before the photo is trusted, and what always stays of it
DIP = 0.02                     # how far the outline rises on both sides of a low point, as a share of the subject's height
BELLY = 0.25                   # what hangs lower than this between two feet, as a share of the subject's height, may rest on the ground too
LEGS = 0.45                    # a low point higher than this is a handle or a branch, and nobody takes it for a leg
LEVEL, TILT = 0.015, 0.25      # how far a low point may lie from the one line, and how steep that line may be
FOOT = 0.10                    # the lowest part of the subject's height that can touch the ground
DARK = 0.42                    # how dark the shadow is right under the subject


TILE = 1536                    # the side of the part of a photo that is worked on at once
FEWEST = 32                    # a side with fewer pixels than this is an icon and no photo
NOTHING, ALL = 0.002, 0.985    # a subject smaller or larger than this share of the photo is no cut-out
NIGHT = 0.05                   # on a ground darker than this (0 to 1, as light) a shadow cannot be seen, and none is drawn
WHITE = "#FFFFFF"
RISK = ("Two models work on it: one shows which thing is meant, and one finds its edges. When they do not agree, no finished file is made. You then get the plain "
        "cut-out with everything that stood out in the photo, and the work is paid for all the same.")
OTHER = ("Open the file below: it is the plain cut-out, with everything that the model took for the subject. If that is all right, use it. If not, make the call "
         "without its yes and with other words in --subject, such as the color, the material and the parts of the thing. That is new work with a new price.")
HELD = 0.6                     # the least share of the named thing that the cut-out has to hold
MADE = "cut-out"               # what an answer calls the paid file when it cannot be finished
LONGEST = 200                  # the characters in which the subject is named


Unusable = given.Unusable


def _colour(ground: str) -> str | None:
    """The ground as `#RRGGBB`, or None for transparency."""
    return None if ground == "transparent" else WHITE if ground == "white" else "#" + ground.lstrip("#").upper()


def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The photo as it goes to the model. What cannot be used is refused here, before any price."""
    if given.is_clip(blob):
        raise Unusable("this command takes one still picture, and the file is a video",
                       "Save one frame of the video as a picture and give that.")
    if not given.is_picture(blob):
        raise Unusable(*given.UNREAD)
    photo = given.upright(blob)
    picture = given.opened(photo)
    height, width = picture.shape[:2]
    if min(height, width) < FEWEST:
        raise Unusable(f"the picture has {width} x {height} pixels, too few to cut anything out", "Give a larger version of the photo.")
    if picture.shape[2] == 4 and float((picture[:, :, 3] < CLEAR).mean()) > 0.01:
        raise Unusable("the picture has a transparent background already", "Use the file as it is, or give the photo it was made from.")
    ending = given.ending(photo)
    if options.get("where") == "computer":
        return {"blob": photo, "ending": ending, "kind": "picture", "gives": ("png",)}
    mark = cutout_mark.sent(picture[:, :, :3])
    return {"blob": photo, "ending": ending, "kind": "picture", "gives": ("png",), "facts": {"photo": f"photo.{ending}", "shape": mark["shape"], "colour": mark["colour"]},
            "files": {f"photo.{ending}": photo, "photo-to-mark.jpg": mark["blob"]},
            "shown": [f"It keeps \u201c{' '.join(options.get('subject', '').split())}\u201d and takes everything else away.", RISK]}


def settled(blob: bytes, options: dict, takes: dict) -> dict:
    """The name of the subject in one spelling: a second space makes no second use. The model of this computer does not know
    names, so there it decides nothing."""
    if options.get("where") == "computer":
        return {}
    subject = " ".join((options.get("subject") or "").split()).rstrip(". ")
    if not 2 <= len(subject) <= LONGEST or not any(c.isalpha() for c in subject):
        raise Unusable(f"the subject is named in 2 to {LONGEST} characters", "Name the one thing as you see it in the photo, with all that belongs to it, "
                       "such as \"the black handbag with its handle\".", field="subject")
    options["subject"] = subject
    return {"subject": subject}


def request(step: str, taken: dict, options: dict) -> dict:
    """What a paid step asks for: `mark` shows which thing is meant, and `cut` finds its edges."""
    if step == "mark":
        return {"prompt": cutout_mark.asked(options["subject"], taken["facts"]["colour"]), "shape": taken["facts"]["shape"], "pictures": [{"input": "photo-to-mark.jpg"}]}
    return {"prompt": "", "pictures": [{"input": taken["facts"]["photo"]}]}


def here(photo: bytes, options: dict) -> dict:
    """The cut-out, made on this computer and for nothing: everything that stands out in the photo."""
    image = given.opened(photo)[:, :, :3]
    return {"blob": cv2.imencode(".png", np.dstack([image, cutout_here.cut(image)]))[1].tobytes()}


def _apart(alpha: np.ndarray) -> list[int]:
    """How far from the left the things stand that a cut-out holds beside each other, in percent, when there is more than one of a size that counts."""
    scale = min(1.0, 700 / max(alpha.shape))
    small = cv2.resize(alpha, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    _, _, facts, middles = cv2.connectedComponentsWithStats((small > 0.5).astype(np.uint8))
    sizes = facts[1:, cv2.CC_STAT_AREA]
    large = [n for n in range(len(sizes)) if sizes[n] > 0.06 * sizes.sum()]
    return sorted(round(100 * middles[n + 1][0] / small.shape[1]) for n in large) if len(large) > 1 else []


def _reach(shape: tuple) -> tuple[int, int]:
    """How wide the two looks for a colour are, in pixels of this picture."""
    scale = max(shape[:2]) / 1000
    return tuple(max(5, int(reach * scale)) | 1 for reach in (FAR, NEAR))


def _sides(image: np.ndarray, alpha: np.ndarray, reach: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
    """The colour of the subject and of the old background at each pixel, looked for on both sides of the edge
    (Forte, "Approximate Fast Foreground Colour Estimation", 2021)."""
    a, front, back = alpha[:, :, None], image, image
    for size in reach:
        near_a = cv2.blur(alpha, (size, size))[:, :, None]
        seen = cv2.blur(front * a, (size, size)) / (near_a + 1e-5)
        behind = cv2.blur(back * (1 - a), (size, size)) / (1 - near_a + 1e-5)
        front, back = np.clip(seen + a * (image - a * seen - (1 - a) * behind), 0, 255), behind
    return front, back


def _clean_edge(photo: np.ndarray, alpha: np.ndarray, edge: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The colours and the transparency of the edge without the old background. A model draws the edge of hair
    too wide. Where the two sides differ enough in colour, the photo itself says how much of a pixel is subject,
    and the smaller of the two answers stands. A quarter always stays, so that a thin spoke does not break into dashes.

    It works on one tile after the other, and only where there is an edge: a photo of 48 megapixels would need ten
    gigabytes at once. Each tile sees as far around itself as the looks reach, so its place makes no difference."""
    colours, tight = photo.copy(), alpha.copy()
    reach, (height, width) = _reach(photo.shape), alpha.shape
    around = sum(reach) + 2
    for y in range(0, height, TILE):
        for x in range(0, width, TILE):
            mine = (slice(y, y + TILE), slice(x, x + TILE))
            if not edge[mine].any():
                continue
            top, left = max(0, y - around), max(0, x - around)
            wide = (slice(top, y + TILE + around), slice(left, x + TILE + around))
            image, a, band = photo[wide].astype(np.float32), alpha[wide], edge[wide]
            front, back = _sides(image, a, reach)
            apart = front - back
            far = (apart ** 2).sum(axis=2)
            seen = np.clip(((image - back) * apart).sum(axis=2) / (far + 1e-3), 0, 1)
            del front, back, apart
            sure = np.clip((np.sqrt(far) - APART) / APART, 0, 1)
            a = np.where(band, a * (1 - sure) + np.maximum(np.minimum(a, seen), a * KEEP) * sure, a).astype(np.float32)
            front = _sides(image, a, reach)[0]
            here = (slice(y - top, y - top + TILE), slice(x - left, x - left + TILE))
            own = edge[mine]
            colours[mine][own] = front[here][own].round().astype(np.uint8)
            tight[mine][own] = a[here][own]
    return colours, tight


def _stands(alpha: np.ndarray) -> tuple[np.ndarray, np.ndarray] | None:
    """Where the subject touches the ground: the lowest solid pixel of each column (-1 for none), and how near to the
    ground it is, from 0 to 1. None when that cannot be told.

    Every low point of the outline may stand on the ground: a leg, a wheel, also a pedal that only hangs near it. When
    they all lie on one line, they do. When the subject stands at an angle, its legs end at different heights, and
    nothing in the outline tells the far leg from the pedal. A shadow under half of them would let the rest float. The same
    holds for someone who sits: the feet come first, and the seat rests behind them."""
    solid = alpha > 0.5
    height = alpha.shape[0]
    rows = np.flatnonzero(solid.any(axis=1))
    foot, tall = rows[-1], rows[-1] - rows[0] + 1
    lowest = np.where(solid.any(axis=0), height - 1 - np.argmax(solid[::-1], axis=0), -1)
    points, x, width = [], 0, len(lowest)
    climb = max(2.0, DIP * tall)
    side = [-1.0, *lowest.astype(float), -1.0]
    low_at, low, since = 0, -1.0, float("inf")      # the lowest point since the outline last rose, and how high it rose before
    for x, y in enumerate(side):
        if y > low:
            low_at, low = x - 1, y
        if low >= 0 and low - y >= climb:           # it rose again: that was a low point, if it also came down to it
            if low - since >= climb or since == float("inf") or since < 0:
                points.append((low_at, low))
            low, since = y, y
        since = min(since, y)
        if y <= since:
            low_at, low = x - 1, y
    points = [(x, y) for x, y in points if foot - y <= LEGS * tall]
    if not points:
        return None
    (x0, y0), (x1, y1) = points[0], points[-1]
    tilt = (y1 - y0) / (x1 - x0) if x1 != x0 else 0.0
    if abs(tilt) > TILT or any(abs(y0 + tilt * (x - x0) - y) > LEVEL * tall for x, y in points):
        return None
    ground = y0 + tilt * (np.arange(width) - x0)
    for (left, _), (right, _) in zip(points, points[1:]):   # a low belly between two feet: it may rest on the ground farther back
        between = slice(left, right + 1)
        if (lowest[between] >= 0).all() and float((ground[between] - lowest[between]).max()) < BELLY * tall:
            return None
    return lowest, np.clip(1 - np.maximum(ground - lowest, 0) / (FOOT * tall), 0, 1) * (lowest >= 0)


def _shadow(alpha: np.ndarray) -> np.ndarray | None:
    """A soft shadow where the subject stands: how dark each pixel gets, from 0 to 1. None when it cannot be told where
    it stands. It is soft, so for a large photo it is drawn small and brought to size."""
    if max(alpha.shape) > TILE * 2:
        scale = TILE * 2 / max(alpha.shape)
        small = _shadow(cv2.resize(alpha, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA))
        return None if small is None else cv2.resize(small, alpha.shape[::-1], interpolation=cv2.INTER_LINEAR)
    if (stands := _stands(alpha)) is None:
        return None
    lowest, near = stands
    height, width = alpha.shape
    rows = np.flatnonzero((alpha > 0.5).any(axis=1))
    tall = rows[-1] - rows[0] + 1
    line = np.zeros((height, width), np.float32)
    thick = max(2, round(tall * 0.012))
    for x in np.flatnonzero(near > 0):
        line[max(0, lowest[x] - thick):lowest[x] + thick, x] = near[x]

    def soft(share: float) -> np.ndarray:
        wide, high = max(1.0, tall * share), max(1.0, tall * share * 0.35)
        spread = cv2.GaussianBlur(line, (0, 0), sigmaX=wide, sigmaY=high, borderType=cv2.BORDER_CONSTANT)
        return spread / max(spread.max(), 1e-6)

    return np.clip(DARK * 0.75 * soft(0.012) + DARK * 0.55 * soft(0.05), 0, 1)


def _light(colour: str) -> float:
    """How light a colour is, from 0 to 1, as the eye weighs it."""
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _alpha(image: np.ndarray, answer: bytes) -> np.ndarray:
    """The transparency of the cut-out, at the size of the photo, from 0 to 1."""
    found = given.answered(answer)
    if found.shape[2] != 4:
        raise Unusable("the service sent a picture without transparency", "Report this fault. The paid file is kept.")
    height, width = image.shape[:2]
    mask = found[:, :, 3]
    if mask.shape != (height, width):
        mask = cv2.resize(mask, (width, height), interpolation=cv2.INTER_CUBIC if mask.shape[0] < height else cv2.INTER_AREA)
    alpha = np.clip((mask.astype(np.float32) - CLEAR) / (SOLID - CLEAR), 0, 1)
    if float((alpha > 0.5).mean()) < NOTHING:
        raise Unusable("no subject was found in the photo", "Give a photo in which the subject is larger and stands out more.")
    return alpha


def _named(image: np.ndarray, alpha: np.ndarray, marked: bytes | None, subject: str) -> dict:
    """What of the cut-out is the thing that the person named (`alpha`), how well the marked picture fitted (`measured`), and
    what the answer says of it (`said`, `warnings`). When the two pictures do not fit together, nobody knows what of the
    cut-out is the thing, and nothing is handed over."""
    if marked is None:
        raise Unusable("the picture that shows which thing is meant is gone from the Workspace", OTHER)
    laid = cutout_mark.laid(image, given.answered(marked)[:, :, :3], alpha)
    if laid["wrong"]:
        raise Unusable(f"nobody can tell which part of the cut-out is \u201c{subject}\u201d: {laid['wrong']}", OTHER)
    before = float((alpha > 0.5).mean())
    thing, openings = cutout_mark.without_false_gaps(image, alpha, laid["thing"])
    alpha, hole = cutout_mark.mended(alpha, thing)
    held, gone = cutout_mark.lacks(alpha, thing)
    if held < HELD:
        raise Unusable(f"the cut-out holds only {held:.0%} of \u201c{subject}\u201d", OTHER)
    whole = alpha > 0.5
    alpha = cutout_mark.chosen(image, alpha, thing).astype(np.float32)
    share = float((alpha > 0.5).mean())
    if share < NOTHING:
        raise Unusable(f"almost nothing of the cut-out is \u201c{subject}\u201d", OTHER)
    taken = max(0.0, 1 - share / before)
    off = cutout_mark._largest(whole & (alpha < 0.5), 20.0) if taken > 0.03 else None
    return {"alpha": alpha,
            "measured": {"taken_away": round(taken, 4), "held": round(held, 4), "outline_fits": laid["outline"], "inside_fits": laid["alike"]},
            "said": [f"The cut-out held more than the marked picture shows, {taken:.0%} of it, and that was taken away{f', the largest piece about {off}' if off else ''}. "
                     "When a part of the subject is gone there, name that part in --subject. That is new work with a new price."] if taken > 0.03 else [],
            "warnings": [*([openings] if openings else []), *([f"A part of the subject may be missing, about {gone}. Compare that place with the photo."] if gone else []),
                         *([f"The cut-out had a hole in the middle of the subject, about {hole}. It was closed with the photo's own pixels. Look there."]
                           if hole else [])]}


def finish(photo: bytes, answer: dict[str, bytes], options: dict, ending: str = "png") -> dict:
    """The file that the person gets (`blob`, its `ending`, the `suffix` of its name), what was `measured`, what the
    answer says of it (`said`), what to look at (`warnings`), and what the same photo gives for nothing (`also`). `answer` holds
    the picture that shows which thing is meant (`mark`) and the cut-out (`cut`)."""
    image = given.opened(photo)[:, :, :3]
    if options.get("where") == "computer":
        return _finished_here(image, _alpha(image, answer), options, ending)
    named = _named(image, _alpha(image, answer["cut"]), answer.get("mark"), options["subject"])
    done = stood(image, named["alpha"], options, ending)
    return {**done, "measured": {**done["measured"], **named["measured"]}, "said": [done["said"][0], *named["said"], *done["said"][1:]],
            "warnings": [*named["warnings"], *done["warnings"]]}


def _finished_here(image: np.ndarray, alpha: np.ndarray, options: dict, ending: str) -> dict:
    """The file of the free way. Nobody has checked there that the right thing was kept, so the answer says what to look for."""
    apart, done = _apart(alpha), stood(image, alpha, options, ending)
    subject = " ".join((options.get("subject") or "").split())
    told = f"The cut-out holds {len(apart)} things that stand apart, at {' and '.join(f'{one}%' for one in apart[:4])} from the left. When only one of them is wanted, take the paid way and name it." if apart else \
        f"This way keeps everything that stands out in the photo, and it does not know names. Look whether {f'only “{subject}”' if subject else 'only what is wanted'} is left."
    return {**done, "warnings": [told, *done["warnings"]]}


def stood(image: np.ndarray, alpha: np.ndarray, options: dict, ending: str = "png") -> dict:
    """The subject on its ground, with a clean edge and a shadow where that is right."""
    ground, shadow = _colour(options["ground"]), options["shadow"] == "soft"
    height, width = image.shape[:2]
    subject = float((alpha > 0.5).mean())
    if subject > ALL:
        raise Unusable("nothing was cut away: the whole photo came back as the subject",
                       "Give a photo with some room around the subject.")
    sides = {"top": alpha[0], "bottom": alpha[-1], "left": alpha[:, 0], "right": alpha[:, -1]}
    cut = [name for name, line in sides.items() if (line > 0.5).any()]
    edge = (alpha > 0) & (alpha < 1)
    colours = image.copy()
    if edge.any():
        colours, alpha = _clean_edge(image, alpha, edge)
    wanted = bool(shadow and ground and _light(ground) > NIGHT)
    dark = _shadow(alpha) if wanted and "bottom" not in cut else None   # feet outside of the photo stand nowhere in it
    drawn = dark is not None
    if ground is None:
        colours[alpha == 0] = 0
        done = np.dstack([colours, (alpha * 255).round().astype(np.uint8)])
    else:
        plain, done = np.array([int(ground[i:i + 2], 16) for i in (5, 3, 1)], np.float32), image   # the photo's own memory
        for y in range(0, height, 256):
            row = slice(y, y + 256)
            a = alpha[row][:, :, None]
            behind = plain if dark is None else plain * (1 - dark[row][:, :, None])
            done[row] = (colours[row] * a + behind * (1 - a)).round().astype(np.uint8)
    on = "on transparency" if ground is None else "on white" if ground == WHITE else f"on {ground}"
    said = [f"The subject stands {on}, in the photo's own {width} x {height} pixels."]
    also = []
    if drawn:
        said.append("A soft shadow was drawn under it.")
        also.append({"options": {"shadow": "none"}, "what": "The same without the shadow, for something that hangs or lies flat"})
    elif wanted:
        said.append("No shadow was drawn: the subject is cut off at the bottom of the photo." if "bottom" in cut else
                    "No shadow was drawn: the outline does not tell which parts stand on the ground, and a shadow under half of them "
                    "would look wrong.")
    elif shadow and ground:
        said.append("No shadow was drawn: nobody would see it on a ground this dark.")
    also.append({"options": {"ground": "white" if ground is None else "transparent"},
                 "what": "The same on white" if ground is None else "The same on transparency"})
    warnings = [] if 0.01 <= subject <= 0.95 else [f"The subject is {subject:.1%} of the photo. Look whether the right thing was cut out."]
    warnings += [f"The subject runs out of the photo at the {' and the '.join(cut)}, so it is cut off there."] if cut else []
    return {"blob": cv2.imencode(".png", done)[1].tobytes(), "ending": ending,
            "suffix": "no-background" if ground is None else ("on-white" if ground == WHITE else f"on-{ground[1:].lower()}")
            + ("" if shadow else "-no-shadow"),
            "measured": {"width": width, "height": height, "subject_share": round(subject, 4), "ground": ground or "transparent",
                         "shadow": drawn}, "said": said, "warnings": warnings, "also": also}
