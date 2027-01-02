"""Find captions that are part of a picture already, before anything has a price: rows of light strokes that stand in the
middle of the picture, at one height, and change while the picture goes on. No letters are read here.

Tried on 25 December 2026 on our own films, and tuned on the same ones: 36 of 37 with captions were found, also Korean and
Cyrillic ones, and none of the 39 without was taken for one, among them films with labels, a dashboard and a title. The one
that was missed is in Hindi. Dark words on a light plate, and captions at one side, are not looked for."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from adapters import audio

PACE, LONGEST = 5, 120         # how many frames a second are looked at, and the seconds from the start
SIDE = 480                     # how wide the copy is that is looked at
WINDOW, SHARE, CHANGES = 12, 0.36, 2   # in some window of so many seconds, a row stands in this share of the frames and changes so often
OTHER = 0.45                   # two rows that have less than this in common are two texts


def _rows(picture: np.ndarray) -> tuple[list[tuple[int, int, int, int]], np.ndarray]:
    """What looks like a row of letters around the middle of a picture: top, bottom, left and right. Also its light strokes."""
    high, wide = picture.shape[:2]
    short, light = min(high, wide), picture.max(axis=2)   # white and yellow alike
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (int(short * 0.034) | 1,) * 2)
    strokes = ((cv2.morphologyEx(light, cv2.MORPH_TOPHAT, kernel) > 70) & (light > 175)).astype(np.uint8)
    _, _, boxes, _ = cv2.connectedComponentsWithStats(strokes, connectivity=8)
    parts = [tuple(int(v) for v in b) for b in boxes[1:] if 0.016 * short < b[3] < 0.09 * short and b[2] < 9 * b[3] and b[4] > 0.14 * b[2] * b[3]]
    found = set()
    for one in parts:
        middle = one[1] + one[3] / 2
        row = sorted(b for b in parts if abs(b[1] + b[3] / 2 - middle) < 0.36 * max(one[3], b[3]) and 0.45 < b[3] / one[3] < 2.2)
        runs = [[row[0]]]
        for b in row[1:]:
            if b[0] - max(q[0] + q[2] for q in runs[-1]) < 1.1 * max(b[3], one[3]):
                runs[-1].append(b)
            else:
                runs.append([b])
        for run in runs:
            left, right = min(b[0] for b in run), max(b[0] + b[2] for b in run)
            top, bottom = min(b[1] for b in run), max(b[1] + b[3] for b in run)
            tall = bottom - top
            if not 2.2 * tall <= right - left <= 0.96 * wide or abs((left + right) / 2 - wide / 2) > 0.035 * wide or tall > 0.11 * short:
                continue
            part = strokes[top:bottom, left:right]
            across = part[int(tall * 0.35):max(int(tall * 0.75), int(tall * 0.35) + 1)]
            count = float(np.median((np.diff(across.astype(np.int8), axis=1) == 1).sum(axis=1)))
            if count >= 4 and 0.7 < count * tall / (right - left) < 4.5 and 0.16 < part.mean() < 0.62:   # as many strokes as letters have
                found.add((top, bottom, left, right))
    kept: list[tuple[int, int, int, int]] = []
    for row in sorted(found, key=lambda r: r[2] - r[3]):
        if all(row[1] <= other[0] + 3 or row[0] >= other[1] - 3 for other in kept):
            kept.append(row)
    return kept, strokes


def found(film: Path) -> float | None:
    """The second at which a film shows captions of its own, or None when none are found in it."""
    small = film.with_name("look.mp4")
    audio._run_ffmpeg(["-y", "-v", "error", "-t", str(LONGEST), "-i", str(film), "-map", "0:v:0", "-an", "-vf",
                       f"fps={PACE}:start_time=0,scale=trunc({SIDE}/2)*2:trunc({SIDE}/dar/2)*2,setsar=1,format=yuv420p",
                       "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", str(small)])
    reader, looked = cv2.VideoCapture(str(small)), []
    while (got := reader.read())[0]:
        rows, strokes = _rows(got[1])
        looked.append([(row, np.packbits(strokes[max(0, row[0] - 3):row[1] + 3])) for row in rows] if rows else [])
        high, wide = strokes.shape
    reader.release()
    if not looked:
        return None
    for lower in sorted({round(row[1] / high, 2) for rows in looked for row, _ in rows}):
        here = [next(((row, bits) for row, bits in rows if abs(row[1] / high - lower) < 0.02), None) for rows in looked]
        for start in range(0, max(1, len(here) - WINDOW * PACE + 1), PACE):
            window = [one for one in here[start:start + WINDOW * PACE]]
            there = [one for one in window if one]
            if len(there) < max(3, SHARE * len(window)):
                continue
            # A short clip may have only two captions: then one change is enough, when a row stands there most of the time.
            if sum(_other(a, b, wide) for a, b in zip(there, there[1:])) >= (1 if len(there) >= 0.5 * len(window) else CHANGES):
                return _clearest(here, start, wide) / PACE
    return None


def _clearest(here: list, start: int, wide: int) -> float:
    """The place in the middle of the time in which one text stands, so that whoever looks there sees it whole: the first
    that stands for three looks or more and is not still growing, or else the longest."""
    runs, n = [], start
    while n < len(here):
        if here[n] is None:
            n += 1
            continue
        end = n + 1
        while end < len(here) and here[end] is not None and not _other(here[end - 1], here[end], wide):
            end += 1
        runs.append((n, end, max(row[3] - row[2] for row, _ in here[n:end])))
        n = end
    usual = sorted(width for _, _, width in runs)[len(runs) // 2]
    n, end, _ = next((run for run in runs if run[1] - run[0] >= 3 and run[2] >= 0.8 * usual), max(runs, key=lambda run: run[1] - run[0]))
    return (n + end - 1) / 2


def _other(one: tuple, two: tuple, wide: int) -> bool:
    """Whether two rows at one height are two texts, by the strokes that they share."""
    (a, bits_a), (b, bits_b) = one, two
    top, bottom = min(a[0], b[0]), max(a[1], b[1])

    def sheet(row, bits) -> np.ndarray:
        out = np.zeros((bottom - top + 6, wide), bool)
        high = row[1] - max(0, row[0] - 3) + 3
        plain = np.unpackbits(bits)
        plain = plain[:len(plain) // wide * wide].reshape(-1, wide)[:high].astype(bool)
        at = max(0, row[0] - 3) - (top - 3)
        at = max(0, at)
        out[at:at + len(plain)] = plain[:len(out) - at]
        return out
    first, second = sheet(a, bits_a), sheet(b, bits_b)
    return (first & second).sum() < OTHER * max(1, (first | second).sum())
