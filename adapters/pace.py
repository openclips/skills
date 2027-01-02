"""How a film moves: when each stretch of movement starts, how it speeds up and slows down, and where a remake differs.

`adapters/turns.py` says when something changes and where. A remake that hits each of those seconds can still feel stiff,
because a thing that flies at one speed and stops dead arrives on time too. Here the speed itself is measured, frame by
frame, as the way that the edges of the picture travel. So it does not matter how strong the colours of a film are, and a
film can be held beside another one that shows other things. It runs on this computer, costs nothing and never raises.
"""
from __future__ import annotations

import functools
import math
from pathlib import Path

import cv2
import numpy as np

MOST_S = 120.0          # a longer film takes too long to look through
LONG = 280              # the picture is looked at with about so many pixels on its long side
FAINT = 4.0             # an edge weaker than this, in grey levels, is grain or a soft shadow
LOOK_S = 0.4            # so often two frames are laid on each other, to see whether the film was drawn
UNTOUCHED = 0.905       # in its calmer moments this much of a drawn picture stays as it is to the last grey level. Grain and a hand touch all of it
MOVES = 0.02            # a film moves from so many of its widths a second on
JOIN_S = 0.13           # two stretches this near to each other are one
PART_OF = 0.12          # a move is on while it has this share of its top speed
SHORT_S = 0.2           # a shorter one is a blink and has no shape
CALM_BESIDE = 0.4       # at a cut the frames before and after move at most this much of what the cut itself seems to
LONG_S = 2.4            # in a longer one many things move, so it has an amount and no shape
AROUND_S = 0.35         # a move of a remake is looked for so much earlier and later
OFF_S = 0.12            # what starts or ends this far off is felt
ABRUPT = 0.65           # its middle half takes less than this share of the example's time
DRAWN_OUT = 1.6
MUCH_LESS = 0.45        # of the example's distance
MUCH_MORE = 2.4
KEYS = 9                # the points of a curve that a scene gets
SHEET = "movement.jpg"
FILMED = "the picture is never still, as in filmed footage, so its speed has no shape"
_SHAPES = {
    "none": lambda u: u, "power1.in": lambda u: u ** 2, "power2.in": lambda u: u ** 3, "power3.in": lambda u: u ** 4,
    "power1.out": lambda u: 1 - (1 - u) ** 2, "power2.out": lambda u: 1 - (1 - u) ** 3, "power3.out": lambda u: 1 - (1 - u) ** 4,
    "power1.inOut": lambda u: 2 * u * u if u < .5 else 1 - (2 - 2 * u) ** 2 / 2,
    "power2.inOut": lambda u: 4 * u ** 3 if u < .5 else 1 - (2 - 2 * u) ** 3 / 2,
    "power3.inOut": lambda u: 8 * u ** 4 if u < .5 else 1 - (2 - 2 * u) ** 4 / 2,
}


def speeds(video: Path) -> tuple[np.ndarray, float]:
    """`_measured`, once for each file."""
    speed, fps, _ = _known(video)
    return speed.copy(), fps


def _known(video: Path) -> tuple[np.ndarray, float, float]:
    file = Path(video).stat()
    return _measured(str(video), file.st_mtime_ns, file.st_size)


@functools.lru_cache(maxsize=4)
def _measured(video: str, _changed: int, _size: int) -> tuple[np.ndarray, float, float]:
    """How far the edges of the picture travel from each frame to the next, in widths of the picture a second, and the
    frames a second. A film of 50 frames or more is told in pairs, so that films of any rate can be held side by side."""
    cap = cv2.VideoCapture(video)
    seek = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST)    # it follows a thing that jumps by half a hand from frame to frame
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        if not cap.isOpened() or not 1 <= fps <= 240:
            raise ValueError("no film")
        found, before, whole, same, every = [], None, None, [], max(2, round(LOOK_S * fps))
        while True:
            ok, frame = cap.read()
            if not ok or len(found) > MOST_S * fps:
                break
            by = max(1, max(frame.shape[:2]) // LONG)       # by a whole number, which is ten times as quick
            grey = cv2.cvtColor(cv2.resize(frame, (frame.shape[1] // by, frame.shape[0] // by), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
            edges = cv2.magnitude(cv2.Sobel(grey, cv2.CV_32F, 1, 0, scale=1 / 8), cv2.Sobel(grey, cv2.CV_32F, 0, 1, scale=1 / 8))
            edges[edges < FAINT] = 0
            if before is not None:
                far = seek.calc(before, grey, None)
                found.append(float((cv2.magnitude(far[..., 0], far[..., 1]) * edges).sum()) / max(1.0, float(edges.sum())) / grey.shape[1] * fps)
            if len(found) % every < 2:
                now = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                if len(found) % every and whole is not None:
                    same.append(1 - cv2.countNonZero(cv2.absdiff(now, whole)) / now.size)
                whole = now
            before = grey
    finally:
        cap.release()
    speed = np.array(found)
    if (together := int(fps // 25)) > 1:
        speed, fps = speed[:len(speed) // together * together].reshape(-1, together).mean(1), fps / together
    return speed, fps, float(np.percentile(same, 80)) if same else 0.0


def _filmed(video: Path) -> bool:
    """The speed of footage is a sum of grain, a hand and what happens: there is no curve to tell."""
    return _known(video)[2] < UNTOUCHED


def cuts_only(video: Path, cuts: list[float]) -> list[float]:
    """The cuts of a drawn film without the turns that only look like one. At a cut the picture is another one from one frame
    to the next, and calm on both sides. A page that is turned fast changes as much, but it was moving before and after."""
    try:
        speed, fps = speeds(video)
    except Exception:       # a file that cannot be read as a film
        return cuts
    return cuts if _filmed(video) else [at for at in cuts if _is_cut(speed, fps, at)]


def _is_cut(speed: np.ndarray, fps: float, at: float) -> bool:
    first = max(0, round(at * fps) - 2)
    around = speed[first:first + 3]
    if not len(around):
        return False
    top = first + int(around.argmax())
    beside = [speed[n] for n in (top - 1, top + 1) if 0 <= n < len(speed)]
    return max(beside, default=0.0) <= CALM_BESIDE * speed[top]


def _without_cuts(speed: np.ndarray, fps: float, cuts: list[float]) -> np.ndarray:
    """A cut is a new picture and no movement: its frame moves like the ones beside it."""
    calm = speed.copy()
    for at in cuts:
        middle = round(at * fps) - 1
        lone = [n for n in range(middle - 1, middle + 2) if 0 <= n < len(calm)]
        beside = [calm[n] for n in (middle - 2, middle + 2) if 0 <= n < len(calm)]
        for n in lone:
            calm[n] = min(beside, default=0.0) if calm[n] > 2 * max([*beside, MOVES]) else calm[n]
    return calm


def _stretches(speed: np.ndarray, fps: float, cuts: list[float]) -> list[tuple[float, float]]:
    """From when to when the film moves. A cut always ends one."""
    even = np.convolve(np.pad(speed, 1, mode="edge"), np.ones(3) / 3, mode="valid") if len(speed) >= 3 else speed
    found: list[list[float]] = []
    for n, moves in enumerate(even > MOVES):
        if not moves:
            continue
        start, end = n / fps, (n + 1) / fps
        if found and start - found[-1][1] <= JOIN_S and not any(found[-1][1] - 1 / fps < at <= start + 1 / fps for at in cuts):
            found[-1][1] = end
        else:
            found.append([start, end])
    return [part for a, b in found if b - a >= SHORT_S for part in _split(even, fps, a, b)]


def _split(even: np.ndarray, fps: float, start: float, end: float) -> list[tuple[float, float]]:
    """A great move that grows out of a small one that goes on all the time is a move of its own: a wall that breaks apart
    while things still fly before it. It reaches as far as the film moves at a share of its top speed."""
    first, last = round(start * fps), min(len(even), round(end * fps))
    held = even[first:last]
    if len(held) < 3:
        return [(start, end)]
    top = int(held.argmax())
    low = np.flatnonzero(held < PART_OF * held[top])
    a, b = int(max(low[low < top], default=-1)) + 1, int(min(low[low > top], default=len(held)))
    if (b - a) / fps < SHORT_S or (a + len(held) - b) / fps < 2 * SHORT_S:
        return [(start, end)]
    parts = [(start, start + a / fps), (start + b / fps, end)]
    before, after = ([one for one in _split(even, fps, *part)] if part[1] - part[0] >= SHORT_S else [] for part in parts)
    return [*before, (start + a / fps, start + b / fps), *after]


def _travelled(speed: np.ndarray, fps: float, start: float, end: float) -> tuple[np.ndarray, np.ndarray]:
    """The seconds of a stretch, and how far the film has come at each, from 0."""
    first, last = max(0, round(start * fps)), min(len(speed), round(end * fps))
    way = np.concatenate([[0.0], np.cumsum(speed[first:last]) / fps])
    return np.arange(first, first + len(way)) / fps, way


def _at(times: np.ndarray, way: np.ndarray, share: float) -> float:
    return float(np.interp(share * way[-1], way + np.arange(len(way)) * 1e-9, times))    # a way that stands still is no function


def _curve(times: np.ndarray, way: np.ndarray) -> dict:
    """A stretch as points `[second, share of the way]`, and the nearest ease that has a name."""
    start, end = _at(times, way, .01), _at(times, way, .99)
    share = lambda t: float(np.interp(t, times, way)) / way[-1]   # noqa: E731
    low, high = share(start), share(end)
    even = lambda t: (share(t) - low) / max(1e-9, high - low)   # noqa: E731
    points = [start + (end - start) * n / (KEYS - 1) for n in range(KEYS)]
    miss = {name: math.sqrt(sum((even(start + (end - start) * n / 20) - shape(n / 20)) ** 2 for n in range(21)) / 21) for name, shape in _SHAPES.items()}
    nearest = min(miss, key=miss.__getitem__)
    return {"keys": [[round(float(t), 2), round(float(even(t)), 3)] for t in points], "ease": nearest, "ease_miss": round(float(miss[nearest]), 3)}


def inside(video: Path, cuts: list[float], film_s: float) -> dict:
    """How this film moves: `{"movement": [{"from_s", "to_s", "widths", "keys", "ease"}]}`. `widths` is how far the picture
    travels, in its own widths, and `keys` are the points of the curve from 0 to 1, for `OpenClipsMoves.through` in a
    scene. A long stretch in which many things move has no curve. `unread` says why there is nothing."""
    if film_s > MOST_S:
        return {"movement": [], "unread": f"the film is longer than {MOST_S:g} s"}
    try:
        speed, fps = speeds(video)
        if _filmed(video):
            return {"movement": [], "unread": FILMED}
        cuts = [at for at in cuts if _is_cut(speed, fps, at)]
        speed, found = _without_cuts(speed, fps, cuts), []
        for start, end in _stretches(speed, fps, cuts):
            times, way = _travelled(speed, fps, start, end)
            found.append({"from_s": round(start, 2), "to_s": round(end, 2), "widths": round(float(way[-1]), 3),
                          **(_curve(times, way) if end - start <= LONG_S else {})})
        return {"movement": found}
    except Exception as e:      # a file that cannot be read as a film
        return {"movement": [], "unread": f"{type(e).__name__}: {str(e)[:160]}"}


def _against(example: tuple[np.ndarray, float], film: tuple[np.ndarray, float], start: float, end: float, bounds: tuple[float, float]) -> dict | None:
    """What a stretch of the example and the same seconds of the film have in common, or None when nothing is off."""
    low, high = max(bounds[0], start - AROUND_S), min(bounds[1], end + AROUND_S)
    (times, way), (film_times, film_way) = _travelled(*example, low, high), _travelled(*film, low, high)
    if way[-1] <= 0 or len(film_way) < 3:
        return None
    much, off = float(film_way[-1] / way[-1]), []
    if much < MUCH_LESS:
        off.append("still" if much < .1 else "less")
    elif much > MUCH_MORE:
        off.append("more")
    row = {"from_s": round(start, 2), "to_s": round(end, 2), "of_the_way": round(much, 2)}
    # Many things that move side by side have an amount together, and no shape: their curve is a straight line.
    if much >= .1 and end - start <= LONG_S and _curve(*_travelled(*example, start, end))["ease"] != "none":
        begins, ends = (_at(film_times, film_way, share) - _at(times, way, share) for share in (.05, .95))
        half, film_half = (_at(*one, .75) - _at(*one, .25) for one in ((times, way), (film_times, film_way)))
        quick = film_half / max(half, 1e-3)
        off += (["early" if begins < 0 else "late"] if abs(begins) >= OFF_S else []) + (["abrupt"] if quick < ABRUPT else ["drawn out"] if quick > DRAWN_OUT else [])
        row |= {"starts_off_s": round(begins, 2), "ends_off_s": round(ends, 2), "takes": round(quick, 2)}
    return {**row, "off": off} if off else None


def beside(example: Path, film: Path, example_cuts: list[float], film_cuts: list[float], out: Path | None = None) -> dict:
    """Where a remake moves otherwise than its example: `{"movement": [{"from_s", "to_s", "off", "of_the_way", "starts_off_s",
    "ends_off_s", "takes"}], "sheet"}`, in the order of the film. `off` holds `early`, `late`, `abrupt`, `drawn out`, `less`,
    `more` or `still`. `of_the_way` is how far the film travels for each width of the example, and `takes` how long the
    middle half of the move lasts beside the example's. `sheet` is a picture of both with their curves."""
    try:
        (one, fps), (two, film_fps) = speeds(example), speeds(film)
        if _filmed(example):
            return {"movement": [], "unread": FILMED}
        example_cuts = [at for at in example_cuts if _is_cut(one, fps, at)]
        film_cuts = [at for at in film_cuts if _is_cut(two, film_fps, at)]
        one, two = _without_cuts(one, fps, example_cuts), _without_cuts(two, film_fps, film_cuts)
        lasts = min(len(one) / fps, len(two) / film_fps)
        edges = [0.0, *sorted({*example_cuts, *film_cuts}), lasts]
        found, moves = [], _stretches(one, fps, example_cuts)
        for n, (start, end) in enumerate(moves):
            if start >= lasts - SHORT_S:
                continue
            # A move is looked for up to the next cut, and half the way to the moves before and after it.
            middle = (start + end) / 2
            bounds = (max([*(at for at in edges if at <= middle), *([(moves[n - 1][1] + start) / 2] if n else [])], default=0.0),
                      min([*(at for at in edges if at > middle), *([(end + moves[n + 1][0]) / 2] if n + 1 < len(moves) else [])], default=lasts))
            if row := _against((one, fps), (two, film_fps), start, min(end, lasts), bounds):
                found.append(row)
        answer = {"movement": found, "example_widths_s": round(float(one.mean()), 3), "film_widths_s": round(float(two.mean()), 3)}
        if found and out is not None:
            out.mkdir(parents=True, exist_ok=True)
            answer["sheet"] = str(_sheet(example, film, (one, fps), (two, film_fps), found, out / SHEET))
        return answer
    except Exception as e:
        return {"movement": [], "unread": f"{type(e).__name__}: {str(e)[:160]}"}


def notes(found: dict) -> list[str]:
    """The same in sentences, each with its second."""
    said = []
    for row in found.get("movement") or ():
        parts = []
        if "early" in row["off"] or "late" in row["off"]:
            parts.append(f"starts {abs(row['starts_off_s']):.2f} s too {'early' if 'early' in row['off'] else 'late'}")
        if "abrupt" in row["off"]:
            parts.append(f"is over in {row['takes'] * 100:.0f}% of the time, so it jerks: let it speed up and slow down for longer")
        if "drawn out" in row["off"]:
            parts.append(f"takes {row['takes']:.1f} times as long")
        if {"less", "still"} & set(row["off"]):
            parts.append("stands still" if "still" in row["off"] else f"moves only {row['of_the_way'] * 100:.0f}% of the way: larger things, longer paths, or more of them")
        if "more" in row["off"]:
            parts.append(f"moves {row['of_the_way']:.1f} times as far")
        said.append(f"From {row['from_s']:.2f} to {row['to_s']:.2f} s this film {', and '.join(parts)}.")
    return said


def _sheet(example: Path, film: Path, one: tuple[np.ndarray, float], two: tuple[np.ndarray, float], rows: list[dict], out: Path) -> Path:
    """The stretches that are off most, each with eight moments of the example over its speed, and the film's below."""
    wide, gap, curve, dark, blue, pale = 240, 6, 70, (20, 20, 20), (245, 98, 47), (255, 232, 216)
    worst = sorted(sorted(rows, key=lambda row: -len(row["off"]))[:4], key=lambda row: row["from_s"])
    parts = []
    for row in worst:
        start, end = max(0.0, row["from_s"] - .2), row["to_s"] + .2
        top = max(1e-6, *(float(speed[round(start * fps):round(end * fps) + 1].max(initial=0)) for speed, fps in (one, two)))
        for name, path, (speed, fps) in (("Example", example, one), ("Film", film, two)):
            cap = cv2.VideoCapture(str(path))
            shots = []
            for n in range(8):
                cap.set(cv2.CAP_PROP_POS_MSEC, 1000 * (start + (end - start) * n / 7))
                ok, frame = cap.read()
                shots.append(cv2.resize(frame, (wide, round(frame.shape[0] * wide / frame.shape[1])), interpolation=cv2.INTER_AREA) if ok else None)
            cap.release()
            tall = next((shot.shape[0] for shot in shots if shot is not None), wide * 9 // 16)
            band = np.full((30 + tall + curve + gap, 8 * (wide + gap), 3), 255, np.uint8)
            cv2.putText(band, f"{name}  {start:.2f} to {end:.2f} s" + (f"  {', '.join(row['off'])}" if name == "Film" else ""), (4, 21), cv2.FONT_HERSHEY_SIMPLEX, .6, dark, 1, cv2.LINE_AA)
            for n, shot in enumerate(shots):
                if shot is not None:
                    band[30:30 + tall, n * (wide + gap):n * (wide + gap) + wide] = shot[:tall]
            held = speed[round(start * fps):round(end * fps) + 1]
            foot = band.shape[0] - gap
            line = [(round(n * (band.shape[1] - gap) / max(1, len(held) - 1)), round(foot - v / top * (curve - 6))) for n, v in enumerate(held)]
            cv2.fillPoly(band, [np.array([(0, foot), *line, (line[-1][0] if line else 0, foot)], np.int32)], pale)
            cv2.polylines(band, [np.array(line or [(0, foot)], np.int32)], False, blue, 2, cv2.LINE_AA)
            parts.append(band)
    cv2.imwrite(str(out), np.vstack(parts), [cv2.IMWRITE_JPEG_QUALITY, 85])
    return out
