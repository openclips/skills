"""Find out on this computer whether letters stand in a picture. It does not read them.

A model that draws a product from a photo can put a label on it that the real one does not have. This is a net under the
eyes of whoever compares the two pictures. It looks for rows of small parts that stand on one line, are equally high and
have one colour, and then for the strokes of letters in each row. Rows of ribs, leaves or spokes are the usual mistake, so
a few letters do not count. Handwriting, a single large word, letters on a slope and print of a few pixels are not seen."""
from __future__ import annotations

import functools

import cv2
import numpy as np

from adapters import paths

SIDE = 1600                              # the long side at which a picture is looked at
STROKES = 9, 13, 19, 27, 39, 55          # the heights of letters that are looked for, in pixels at that size
LEAST, SURE, ENOUGH = 6, 0.6, 8.0        # so many letters in rows that are this sure, and so much of both together


@functools.lru_cache(maxsize=1)
def _weights() -> np.ndarray:
    """What tells the strokes of letters from other rows: learned from text in the fonts of the Kit on our own photos."""
    return np.load(paths.models_dir() / "letters.npy", allow_pickle=False)


def _parts(grey: np.ndarray, lab: np.ndarray, high: int, dark: bool) -> np.ndarray:
    """What stands out from its ground and is about as high as a letter: its box, how strongly it stands out, its colour."""
    hat = cv2.morphologyEx(grey, cv2.MORPH_BLACKHAT if dark else cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (high, high)))
    strong = cv2.blur(cv2.dilate(hat, cv2.getStructuringElement(cv2.MORPH_RECT, (2 * high + 1, high))), (high, high))
    count, marks, facts, _ = cv2.connectedComponentsWithStats(((hat > 14) & (hat > 0.5 * strong)).astype(np.uint8), connectivity=8)
    out = []
    for n in range(1, count):
        x, y, wide, tall, size = facts[n]
        if 0.45 * high <= tall <= 1.5 * high and 0.08 * tall <= wide <= 2 * tall and size >= 0.12 * wide * tall and size > 12:
            part = marks[y:y + tall, x:x + wide] == n
            out.append((x, y, wide, tall, float(hat[y:y + tall, x:x + wide][part].mean()), *(float(v) for v in lab[y:y + tall, x:x + wide][part].mean(0))))
    return np.array(sorted(out), float).reshape(-1, 8)


def _rows(parts: np.ndarray) -> list[np.ndarray]:
    """Parts that follow one another on one line, as letters do."""
    follows: dict[int, int] = {}
    for n, (x, y, wide, tall, strength, *colour) in enumerate(parts):
        best = None
        for m in range(n + 1, len(parts)):
            other = parts[m]
            if other[0] - x > 6 * max(tall, other[3]):
                break
            most, gap = max(tall, other[3]), other[0] - (x + wide)
            if not -0.25 * most <= gap <= 1.5 * most or not 0.5 < other[3] / tall < 2 or not 0.5 < other[4] / strength < 2 \
                    or abs(other[1] + other[3] - y - tall) > 0.3 * most and abs(other[1] + other[3] / 2 - y - tall / 2) > 0.25 * most \
                    or np.linalg.norm(other[5:8] - colour) > 32:
                continue
            if best is None or gap < best[0]:
                best = gap, m
        if best:
            follows[n] = best[1]
    out = []
    for n in set(range(len(parts))) - set(follows.values()):
        row = [n]
        while row[-1] in follows:
            row.append(follows[row[-1]])
        if len(row) >= 4 and _even(parts[row]):
            out.append(parts[row])
    return out


def _even(row: np.ndarray) -> bool:
    """Whether the parts of a row stand on a line that is straight or bends a little, are equally high (or are capitals among
    small letters), and have one colour."""
    tall, base, at = row[:, 3], row[:, 1] + row[:, 3], row[:, 0] + row[:, 2] / 2
    usual = np.median(tall)
    line = np.polyval(np.polyfit(at, base, 2 if len(row) > 6 else 1), at)
    equal = max(np.mean((np.abs(tall / one - 1) < 0.12) | (np.abs(tall / (one * 1.42) - 1) < 0.12)) for one in np.unique(tall))
    colour = np.median(np.linalg.norm(row[:, 5:8] - np.median(row[:, 5:8], 0), axis=1))
    gaps = np.median(np.maximum(row[1:, 0] - row[:-1, 0] - row[:-1, 2], 0)) / usual
    return bool((np.abs(base - line) < 0.13 * usual).mean() >= 0.8 and equal >= 0.8 and colour < 14 and gaps < 1 and 0.25 < np.median(row[:, 2] / tall) < 1.5)


def _strokes(strip: np.ndarray) -> np.ndarray:
    """The directions of the edges in windows along a strip that is 32 pixels high."""
    plain = strip.astype(np.float32)
    across, down = cv2.Sobel(plain, cv2.CV_32F, 1, 0, ksize=1), cv2.Sobel(plain, cv2.CV_32F, 0, 1, ksize=1)
    size, turn = np.hypot(across, down), (np.arctan2(down, across) % np.pi) * 9 / np.pi
    low = np.floor(turn).astype(int)
    out, (y, x) = np.zeros((*strip.shape, 9), np.float32), np.indices(strip.shape)
    np.add.at(out, (y, x, low % 9), size * (1 - turn + low))
    np.add.at(out, (y, x, (low + 1) % 9), size * (turn - low))
    count = strip.shape[1] // 8
    cells = out[:, :count * 8].reshape(4, 8, count, 8, 9).sum((1, 3))
    blocks = np.concatenate([cells[:-1, :-1], cells[1:, :-1], cells[:-1, 1:], cells[1:, 1:]], 2)
    blocks = np.minimum(blocks / np.sqrt((blocks ** 2).sum(2, keepdims=True) + 100), 0.25)
    return np.array([blocks[:, n:n + 7].ravel() for n in range(0, count - 7, 2)])


def _sure(picture: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """How much a row looks like letters: above zero it does."""
    x0, y0, x1, y1 = box
    rim = int(0.2 * (y1 - y0)) + 1
    grey = cv2.cvtColor(picture[max(0, y0 - rim):y1 + rim, max(0, x0 - rim):x1 + rim], cv2.COLOR_BGR2GRAY)
    grey = cv2.resize(grey, (max(64, round(grey.shape[1] * 4 / grey.shape[0]) * 8), 32), interpolation=cv2.INTER_AREA if grey.shape[0] > 32 else cv2.INTER_CUBIC)
    low, high = np.percentile(grey, [2, 98])
    weights = _weights()
    return float((_strokes(np.clip((grey.astype(np.float32) - low) * 255 / max(20, high - low), 0, 255).astype(np.uint8)) @ weights[:-1] + weights[-1]).mean())


def rows(picture: np.ndarray) -> list[dict]:
    """The rows in a picture that look like letters, upright or `turned` to the side: how `sure`, how many `letters`, how `high`
    they are as a share of the picture's height, the middle of each `at` a share of the width and of the height, and the `box`
    of an upright one in the same shares."""
    by = SIDE / max(picture.shape[:2])
    whole = cv2.resize(picture[..., :3], None, fx=by, fy=by, interpolation=cv2.INTER_AREA if by < 1 else cv2.INTER_CUBIC)
    out = []
    for turned in (False, True):
        seen = cv2.rotate(whole, cv2.ROTATE_90_CLOCKWISE) if turned else whole
        grey, lab = cv2.cvtColor(seen, cv2.COLOR_BGR2GRAY), cv2.cvtColor(seen.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)
        found = []
        for high in STROKES:
            for dark in (True, False):
                parts = _parts(grey, lab, high, dark)
                found += [(len(row), float(np.median(row[:, 3])), int(row[:, 0].min()), int(row[:, 1].min()), int((row[:, 0] + row[:, 2]).max()), int((row[:, 1] + row[:, 3]).max()))
                          for row in (_rows(parts) if len(parts) <= 6000 else [])]
        kept: list[tuple] = []
        for one in sorted(found, key=lambda row: -row[0]):   # one row that is found at several sizes is one
            if all(min(one[4], other[4]) - max(one[2], other[2]) < 0.3 * (one[4] - one[2]) or min(one[5], other[5]) - max(one[3], other[3]) < 0.3 * (one[5] - one[3]) for other in kept):
                kept.append(one)
        high_, wide_ = seen.shape[:2]
        for letters, tall, *box in kept:
            x, y = (box[0] + box[2]) / 2 / wide_, (box[1] + box[3]) / 2 / high_
            out.append({"sure": round(_sure(seen, tuple(box)), 2), "letters": letters, "at": (round(y, 2), round(1 - x, 2)) if turned else (round(x, 2), round(y, 2)),
                        "turned": turned, "high": tall / (wide_ if turned else high_), "box": None if turned else (box[0] / wide_, box[1] / high_, box[2] / wide_, box[3] / high_)})
    return sorted(out, key=lambda row: -row["sure"])


def seen(picture: np.ndarray) -> dict | None:
    """The surest row of letters, when a picture has enough of them to be believed. None says that none were found, and not
    that there are none."""
    found = [row for row in rows(picture) if row["sure"] >= SURE]
    if sum(row["letters"] for row in found) < LEAST or sum(row["letters"] * row["sure"] for row in found) < ENOUGH:
        return None
    return {**found[0], "letters": sum(row["letters"] for row in found)}
