"""Find the lines of words that somebody set on a film: where each one stands, and from when to when. No letters are read.

A label on a bottle is a line of letters too, and it belongs to the scene. What was set on the picture gives itself away:
the picture behind it moves and it does not, or it comes and goes in the middle of a shot, or it goes on over a cut. A line
that shows none of the three, such as one that came with a cut and stands on a still picture, is not told: a clean label in a
still shot looks the same."""
from __future__ import annotations

from collections.abc import Iterable

import cv2
import numpy as np

PACE = 5.0                     # how many times a second the film is looked at
LOCKED = 0.86                  # and a line that was set on the film has this much in common, as it does not move at all
KEEPS = 0.62                   # so much of its strokes a line has in common from one look to the next
LEAST = 3                      # a line that stands for fewer looks is not told
ABSENT = 0.4                   # a line that had this much of its strokes there before was only harder to see, such as a label in a dim moment
CONTRAST = 62                  # how much lighter or darker than what is around it a stroke is, of 255
# How much the picture beside a line has usually changed since the line came, of 255. On 25 December 2026 it was below 4 beside
# every label on 20 films, and above the second number beside most set lines. Between the two only crisp letters count.
MOVED, MOVES = 3.0, 5.0


def _strokes(picture: np.ndarray) -> list[np.ndarray]:
    """The thin light strokes of a picture, and the thin dark ones."""
    short = min(picture.shape[:2])
    grey = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(short * 0.036) | 1,) * 2)
    return [(cv2.morphologyEx(grey, how, kernel) > CONTRAST).astype(np.uint8) for how in (cv2.MORPH_TOPHAT, cv2.MORPH_BLACKHAT)]


def _lines(strokes: np.ndarray) -> list[tuple[int, int, int, int]]:
    """What looks like a line of letters: left, top, right, bottom."""
    high, wide = strokes.shape
    short = min(high, wide)
    _, _, boxes, _ = cv2.connectedComponentsWithStats(strokes, connectivity=8)
    parts = sorted((int(x), int(y), int(w), int(h)) for x, y, w, h, area in boxes[1:]
                   if 0.0085 * short < h < 0.12 * short and w < 7 * h and area > 0.13 * w * h)
    lines: list[list[tuple[int, int, int, int]]] = []
    for part in parts:
        x, y, w, h = part
        best = None
        for line in lines:
            tall = sorted(p[3] for p in line)[len(line) // 2]
            last = line[-1]
            foot = np.median([p[1] + p[3] for p in line[-6:]])
            level = abs(y + h - foot) < 0.34 * max(tall, h) or abs(y + h / 2 - (last[1] + last[3] / 2)) < 0.3 * max(tall, h)
            if level and 0.4 < h / tall < 2.5 and x - max(p[0] + p[2] for p in line[-3:]) < 0.95 * max(tall, h):
                best = line
        if best is None:
            lines.append([part])
        else:
            best.append(part)
    out = []
    for line in lines:
        left, right = line[0][0], max(p[0] + p[2] for p in line)
        top, bottom = min(p[1] for p in line), max(p[1] + p[3] for p in line)
        tall = bottom - top
        part = strokes[top:bottom, left:right]
        across = part[int(tall * 0.3):max(int(tall * 0.8), int(tall * 0.3) + 1)]
        count = float(np.median((np.diff(across.astype(np.int8), axis=1) == 1).sum(axis=1)))
        if len(line) >= 4 and right - left >= 2.4 * tall and count >= 5 and 0.55 < count * tall / (right - left) < 4.5 and 0.14 < part.mean() < 0.62:
            out.append((left, top, right, bottom))
    return out


def _same(one: np.ndarray, two: np.ndarray) -> float:
    return float((one & two).sum() / max(1, one.sum(), two.sum()))


def _ring(box: tuple[int, int, int, int], shape: tuple[int, int]) -> tuple[slice, slice]:
    left, top, right, bottom = box
    tall = bottom - top
    return slice(max(0, top - tall), min(shape[0], bottom + tall)), slice(max(0, left - tall), min(shape[1], right + tall))


def _beside(picture: np.ndarray, strokes: np.ndarray, where: tuple[slice, slice]) -> np.ndarray:
    """The picture around a line without the letters and their soft shadow, small, as numbers with gaps."""
    grey = cv2.cvtColor(picture[where], cv2.COLOR_BGR2GRAY).astype(np.float32)
    reach = max(3, grey.shape[0] // 8 | 1)
    grey[cv2.dilate(strokes[where], np.ones((reach, reach), np.uint8)) > 0] = np.nan
    return grey


def _off(one: np.ndarray, two: np.ndarray) -> float:
    """How much the picture around a line has moved, over most of it: a spoon that passes beside a label is not the scene. When it
    only gets darker or lighter, as in a fade, nothing has moved, so the light is evened out first."""
    there = np.isfinite(one) & np.isfinite(two)
    if there.sum() < 0.1 * there.size:
        return 0.0
    before, now = one[there], two[there]
    spread = float(before.std())
    gain = float(np.clip(((before - before.mean()) * (now - now.mean())).mean() / spread ** 2, 0.0, 1.5)) if spread > 2 else 1.0
    gap = np.abs(now - (now.mean() + gain * (before - before.mean())))
    if spread <= 2:   # an even ground: a change of its light is all that there is to see
        return 0.0
    return min(float(gap.mean()), 2.5 * float(np.median(gap)))


def _flat(picture: np.ndarray, strokes: np.ndarray, box: tuple[int, int, int, int]) -> tuple[float, float]:
    """How much the colour differs inside the letters, and how far their feet stand from one level line, in shares of their height."""
    left, top, right, bottom = box
    inside = cv2.erode(strokes[top:bottom, left:right], np.ones((3, 3), np.uint8)) > 0
    grey = cv2.cvtColor(picture[top:bottom, left:right], cv2.COLOR_BGR2GRAY)
    spread = float(np.percentile(grey[inside], 90) - np.percentile(grey[inside], 10)) if inside.sum() > 20 else 99.0
    _, _, parts, _ = cv2.connectedComponentsWithStats(strokes[top:bottom, left:right], connectivity=8)
    feet = [(x + w / 2, y + h) for x, y, w, h, area in parts[1:] if h > 0.3 * (bottom - top)]
    if len(feet) < 4:
        return spread, 1.0
    slope = np.polyfit([x for x, _ in feet], [y for _, y in feet], 1)[0]
    return spread, abs(slope) * (right - left) / (bottom - top)


def _letter(strokes: np.ndarray) -> float:
    """How high the usual letter of a line is, in pixels: a small one, where the line has small ones. The soft edge of a letter
    makes its strokes higher than it is by about a pixel and a half."""
    _, _, parts, _ = cv2.connectedComponentsWithStats(strokes, connectivity=8)
    return max(1.0, float(np.percentile([h for _, _, _, h, _ in parts[1:] if h > 0.25 * strokes.shape[0]] or [strokes.shape[0]], 30)) - 1.5)


def found(frames: Iterable[np.ndarray], cuts: list[float]) -> tuple[list[dict], list[dict]]:
    """The lines that were set on the film: `box` in shares of the picture (left, top, right, bottom), `start`, `end`, and `why`
    they count. The second list has the lines that belong to the scene as far as anybody can tell, such as a label. `frames`
    come `PACE` times a second, one after another, so that a long film does not fill the memory."""
    live: list[dict] = []
    done: list[dict] = []
    past: list[list[np.ndarray]] = []   # the strokes of the last two looks, to see whether a new line was there already
    count, high, wide = 0, 1, 1
    for n, picture in enumerate(frames):
        count, (high, wide) = n + 1, picture.shape[:2]
        both = _strokes(picture)
        here = [(kind, box) for kind, strokes in enumerate(both) for box in _lines(strokes)]
        for line in live:
            left, top, right, bottom = line["box"]
            now = both[line["kind"]][top:bottom, left:right]
            if (alike := _same(line["strokes"], now)) >= KEEPS:
                line["alike"].append(alike)
                line["last"], line["seen"] = n, line["seen"] + 1
                ring = _beside(picture, both[line["kind"]], line["ring"])
                line["moved"].append(_off(line["beside"], ring))
            elif n - line["last"] >= 2:
                now = _beside(picture, both[line["kind"]], line["ring"])
                still = float(np.nanmean(np.abs(line["beside"] - now))) < 5.0 if np.isfinite(line["beside"] - now).any() else False   # only the line has gone, and not the light
                line["over"], line["left"] = True, still and (alike < ABSENT or any(kind == line["kind"] and _shares(box, line["box"]) > 0.5 for kind, box in here))
        done += [line for line in live if line.get("over")]
        live = [line for line in live if not line.get("over")]
        for kind, box in here:
            left, top, right, bottom = box
            if any(line["kind"] == kind and _shares(line["box"], box) > 0.5 and line["last"] == n for line in live):
                continue
            where = _ring(box, picture.shape[:2])
            # Where another line stood a moment ago, one caption has taken the place of the other.
            instead = any(line["kind"] == kind and n - line["last"] <= 2 and _shares(line["box"], box) > 0.5 for line in [*live, *done])
            new = {"kind": kind, "box": box, "strokes": both[kind][top:bottom, left:right].copy()}
            live.append({**new, "first": n, "last": n, "seen": 1, "moved": [], "alike": [],
                         "ring": where, "beside": _beside(picture, both[kind], where), "flat": _flat(picture, both[kind], box), "letter": _letter(both[kind][top:bottom, left:right]),
                         "new": len(past) == 2 and _same(both[kind][top:bottom, left:right], past[0][kind][top:bottom, left:right]) < (KEEPS if instead else ABSENT)})
        past = [*past[-1:], both]
    step = 1 / PACE
    out = []
    for line in sorted(done + live, key=lambda line: (line["first"], line["box"][1])):
        if line["seen"] < LEAST:
            continue
        start, end = line["first"] * step, (line["last"] + 1) * step
        over = [cut for cut in cuts if start + 1.5 * step < cut < end - 1.5 * step]
        comes = line["first"] > 0 and line["new"] and not any(abs(cut - start) <= 1.6 * step for cut in cuts)
        goes = line["last"] < count - 1 and line.get("left") and not any(abs(cut - end) <= 1.6 * step for cut in cuts)
        spread, slope = line["flat"]
        locked, moved = float(np.median(line["alike"])), float(np.median(line["moved"]))
        why = None
        if over and slope < 0.2 and locked >= LOCKED - 0.14:   # on a light picture the letters run into what is behind them, and that changes
            why = "cut"
        elif locked >= LOCKED and slope < 0.2:   # what moves with the scene is never so still
            why = "behind" if moved >= MOVES or moved >= MOVED and spread < 15 and locked > 0.93 else \
                "comes" if (comes or goes) and spread < 30 else None
        left, top, right, bottom = line["box"]
        out.append({"box": [round(v, 4) for v in (left / wide, top / high, right / wide, bottom / high)], "letter": round(line["letter"] / high, 5), "start": round(start, 2), "end": round(end, 2), "why": why,
                    "told": [round(float(v), 3) for v in (moved, spread, slope, locked)], "kind": line["kind"]})
    good = [line for line in out if line["why"]]
    return [line for line in good if not any(_twin(line, other) for other in good)], [line for line in out if not line["why"]]


def _twin(line: dict, other: dict) -> bool:
    """Whether another line is the same one seen better: the soft shadow of light letters looks like dark ones."""
    if other is line or min(line["end"], other["end"]) - max(line["start"], other["start"]) < 0.5 * (line["end"] - line["start"]) \
            or _shares(line["box"], other["box"]) < 0.6:
        return False
    wide, other_wide = line["box"][2] - line["box"][0], other["box"][2] - other["box"][0]
    return (other_wide, -other["kind"], -other["start"]) > (wide, -line["kind"], -line["start"])


def _shares(one: tuple, two: tuple) -> float:
    wide, high = min(one[2], two[2]) - max(one[0], two[0]), min(one[3], two[3]) - max(one[1], two[1])
    if wide <= 0 or high <= 0:
        return 0.0
    return wide * high / min((one[2] - one[0]) * (one[3] - one[1]), (two[2] - two[0]) * (two[3] - two[1]))
