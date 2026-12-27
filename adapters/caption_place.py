"""Where captions stand: on one line for a whole shot, and for several where that can be, off every face in every frame,
and clear of what the apps lay over a picture. A caption moves only for a reason that a viewer sees.

All measures are shares of the picture. A caption that goes on over a cut may stand elsewhere in the new shot, because
the whole picture changes there. In the middle of a shot a move is nearly as bad as a covered chin."""
from __future__ import annotations

import cv2
import numpy as np

from adapters import face

WIDE = 320                     # the width at which faces are searched for
MOST = 1600                    # how many frames are searched at most. In a longer film some are left out, and their neighbours count
SMALL, LARGE = 0.06, 0.13      # a face lower than the first is far away. From the second on it counts in full
STEP = 0.01                    # from one place to the next that is tried
DEEP = 0.35                    # what it costs to go where one of the apps lays its own text
MOVE, AT_CUT = 0.8, 0.1        # what a move costs in the middle of a shot, and at a cut
TOUCH = 0.12                   # above this a caption stands on a face, and not beside its edge
LATE_S, PAUSE_S = 0.17, 0.38   # for a face that only passes: how much a caption may come after its first word, and the
#                                shortest pause that may then stand before it, because a shorter one flickers
PASS_S = 0.3                   # so long after a cut a face may still be on its way
SURE, SURE_SMALL = 0.86, 0.92  # how sure the finder has to be of a face at its clearest, and of one lower than a tenth of the
#                                picture: a lantern or the back of a head looks like a small face


def faces(pictures, times: list[float], spans: list[tuple[float, float]], cuts: list[float]) -> list[list[dict]]:
    """The faces in each frame in which a caption may stand. Where one is missed for a frame or two, the frames beside it
    in the same shot count."""
    if not face.available():
        return [[] for _ in times]
    wanted = [any(a <= at <= b for a, b in spans) for at in times]
    every = max(1, -(-sum(wanted) // MOST))
    after = {n for n, at in enumerate(times) if any(0 <= at - cut < 0.3 for cut in cuts)}
    found: list[list[dict] | None] = []
    for n, (picture, want) in enumerate(zip(pictures, wanted)):
        if not want or (n % every and n not in after):
            found.append(None)
            continue
        high, wide = picture.shape[:2]
        look = cv2.resize(picture, (WIDE, max(1, round(WIDE * high / wide))), interpolation=cv2.INTER_AREA) if wide > WIDE else picture
        high, wide = look.shape[:2]
        found.append([{"x": f["x"] / wide, "y": f["y"] / high, "w": f["w"] / wide, "h": f["h"] / high, "sure": f["score"]}
                      for f in face.detect_face_boxes(look, score_threshold=0.7) if f["h"] / high >= SMALL])
    found += [None] * (len(times) - len(found))
    shot = np.searchsorted(np.array(cuts), np.array(times) + 1e-4) if cuts else np.zeros(len(times), int)
    found = _steady(found, shot, every)
    out = []
    for n, here in enumerate(found):
        if here:
            out.append(here)
            continue
        near = [found[k] for k in range(max(0, n - max(2, every)), min(len(found), n + max(2, every) + 1)) if found[k] and shot[k] == shot[n]]
        out.append([f for one in near for f in one] if wanted[n] else [])
    return out


def _steady(found: list[list[dict] | None], shot: np.ndarray, every: int) -> list[list[dict] | None]:
    """The faces that are there for a while, and that the finder is sure of at least once. What is taken for one in a frame or
    two, such as a plate of noodles, is none."""
    reach = 6 * every

    def alike(one: dict, two: dict) -> bool:
        across = min(one["x"] + one["w"], two["x"] + two["w"]) - max(one["x"], two["x"])
        down = min(one["y"] + one["h"], two["y"] + two["h"]) - max(one["y"], two["y"])
        return across > 0.3 * min(one["w"], two["w"]) and down > 0.3 * min(one["h"], two["h"]) and 0.5 < one["h"] / two["h"] < 2
    out: list[list[dict] | None] = []
    for n, here in enumerate(found):
        if not here:
            out.append(here)
            continue
        near = [found[k] for k in range(max(0, n - reach), min(len(found), n + reach + 1)) if k != n and found[k] is not None and shot[k] == shot[n]]
        kept = []
        for f in here:
            same = [g for one in near for g in one if alike(f, g)]
            clearest = max([f, *same], key=lambda g: g.get("sure", 1.0)).get("sure", 1.0)
            if len(same) >= min(4, max(1, len(near) // 2)) and clearest >= (SURE if f["h"] >= 0.1 else SURE_SMALL):
                kept.append(f)
        out.append(kept)
    return out


def hidden(width: float, height: float, lowers: np.ndarray, here: list[dict]) -> np.ndarray:
    """How much of a face a caption would cover, for each lower edge. All from the brows to the mouth counts most, a cheek as
    well as an eye. The tip of the chin and the hair are only untidy, and a small face counts less."""
    worst, left, right = np.zeros(len(lowers)), (1 - width) / 2, (1 + width) / 2
    tops = lowers - height

    def share(a: float, b: float, size: float) -> np.ndarray:
        return np.clip(np.minimum(lowers, b) - np.maximum(tops, a), 0, None) / size
    for f in here:
        across = max(0.0, min(right, f["x"] + f["w"]) - max(left, f["x"])) / f["w"]
        if not across:
            continue
        y, h = f["y"], f["h"]
        counts = 0.25 + 0.75 * min(1.0, max(0.0, (h - SMALL) / (LARGE - SMALL)))
        worst = np.maximum(worst, across * counts * (share(y - 0.2 * h, y + h, h) + 10 * share(y + 0.05 * h, y + face.MOUTH[1] * h, h)))
    return worst


def _on_mouth(width: float, height: float, lowers: np.ndarray, here: list[dict]) -> np.ndarray:
    """1 for each lower edge with which a caption stands on a mouth, and 0 for the others."""
    out = np.zeros(len(lowers))
    for f in here:
        if min((1 + width) / 2, f["x"] + 0.8 * f["w"]) > max((1 - width) / 2, f["x"] + 0.2 * f["w"]):
            out = np.maximum(out, (lowers > f["y"] + (face.MOUTH[0] + 0.02) * f["h"]) & (lowers - height < f["y"] + face.MOUTH[1] * f["h"]))
    return out


def _stands(captions: list[dict], cuts: list[float]) -> list[dict]:
    """The captions, each in one piece for every shot in which it stands."""
    out = []
    for n, one in enumerate(captions):
        edges = [one["start"], *(cut - 0.002 for cut in cuts if one["start"] + 0.004 < cut < one["end"] - 0.004), one["end"]]
        for k, (a, b) in enumerate(zip(edges, edges[1:])):
            out.append({"caption": n, "start": a, "end": b, "over": k > 0, "fresh": any(abs(a - cut) < 0.01 for cut in cuts)})   # it opens a shot
    return out


def settled(captions: list[dict], boxes: list[dict], seen: list[list[dict]], times: list[float], cuts: list[float],
            bounds: tuple[float, float, float], place: str) -> tuple[list[dict], float]:
    """Where each caption stands, as pieces with `caption`, `start`, `end`, `lower` and `face` (the second at which a face made
    it leave its place, or None), and what is still wrong with it all: 0 when every rule is kept. The `start` and `end` of a
    caption are changed where a face only passes its place."""
    top, low, lowest = bounds
    pieces = _stands(captions, cuts)
    if place != "auto":
        for one in pieces:
            high = boxes[one["caption"]]["height"]
            one |= {"lower": low if place == "low" else top + high if place == "high" else (1 + high) / 2, "face": None, "on": False, "deep": False, "bad": False}
        return pieces, 0.0
    lowers = np.array(sorted({round(low - n * STEP, 4) for n in range(int((low - top) / STEP) + 1)} | {round(low + n * STEP, 4) for n in range(int((lowest - low) / STEP + 1e-6) + 1)}))
    stamps = np.array(times)
    home = int(np.argmin(np.abs(lowers - low)))
    for one in pieces:
        box = boxes[one["caption"]]
        frames = [n for n in np.nonzero((stamps >= one["start"]) & (stamps < one["end"]))[0] if seen[n]]
        each = {n: hidden(box["width"], box["height"], lowers, seen[n]) for n in frames}
        # A face that only passes, right after a cut, counts for each frame. One that stays counts by its worst.
        passing = [n for n in frames if one["fresh"] and stamps[n] < one["start"] + PASS_S]
        waits, until = not one["over"] and _may_wait(captions, one["caption"]), captions[one["caption"]]["words"][0]["start"] + LATE_S
        stays = [each[n] for n in frames if n not in passing]
        one["each"] = each
        one["worst"] = np.max(stays, axis=0) if stays else np.zeros(len(lowers))
        one["cost"] = 5 * one["worst"] + np.abs(lowers - low) + DEEP * (lowers > low + 1e-6) + np.where(lowers - box["height"] < top - 1e-6, 1e6, 0) \
            + sum(((0.15 if waits and stamps[n] < until else 1.0) * (0.06 * np.minimum(1.0, each[n]) + 0.3 * _on_mouth(box["width"], box["height"], lowers, seen[n])) for n in passing), np.zeros(len(lowers)))
    apart = np.abs(lowers[:, None] - lowers[None, :])
    best, back = pieces[0]["cost"].copy() if pieces else np.zeros(0), []
    for before, one in zip(pieces, pieces[1:]):
        cut = one["over"] or any(before["start"] < c <= one["start"] + 0.01 for c in cuts)
        step = best[:, None] + np.where(apart > 1e-6, (AT_CUT if cut else MOVE) + (0.4 if cut else 1.0) * apart, 0)
        back.append(np.argmin(step, axis=0))
        best = np.min(step, axis=0) + one["cost"]
    wrong = 0.0
    if pieces:
        at = int(np.argmin(best))
        for one, ways in zip(reversed(pieces), [*reversed(back), None]):
            one["at"] = at
            at = int(ways[at]) if ways is not None else at
    out = []
    for n, one in enumerate(pieces):
        at, caption = one["at"], captions[one["caption"]]
        if not one["over"]:
            _wait(captions, one, out[-1] if out else None, {k: values[at] for k, values in one["each"].items()}, stamps)
        moved = bool(out) and abs(lowers[at] - out[-1]["lower"]) > 1e-6 and not (one["over"] or any(out[-1]["start"] < c <= one["start"] + 0.01 for c in cuts))
        wrong += (one["worst"][at] > TOUCH) + 0.6 * (at > home) + 0.8 * moved
        why = next((float(stamps[k]) for k in sorted(one["each"]) if one["each"][k][home] > TOUCH), None)
        out.append({"caption": one["caption"], "start": one["start"], "end": one["end"], "lower": float(lowers[at]), "deep": at > home,
                    "on": bool(one["worst"][at] > 0.6), "face": why, "bad": bool(one["worst"][at] > TOUCH or at > home or moved)})
    return out, wrong


def _may_wait(captions: list[dict], n: int) -> bool:
    """Whether this caption opens a sentence, after one that is over early enough for a pause before it."""
    if not n or not captions[n - 1]["words"][-1]["word"].rstrip("\"”’»)").endswith((".", "!", "?", "…")):
        return False
    return captions[n]["words"][0]["start"] + LATE_S - PAUSE_S >= captions[n - 1]["words"][-1]["end"] + 0.05


def _wait(captions: list[dict], one: dict, before: dict | None, on: dict[int, float], stamps: np.ndarray) -> None:
    """Let a caption that opens a sentence come a moment later, when a face is just passing its place. The one before it then
    ends early enough for a pause that does not flicker. Inside a sentence nothing waits, because there no frame is empty."""
    n = one["caption"]
    caption, last = captions[n], captions[n - 1] if n else None
    until, clear = caption["words"][0]["start"] + LATE_S, one["start"]
    for k in sorted(on):
        if on[k] > TOUCH and stamps[k] < until:
            clear = float(stamps[min(k + 1, len(stamps) - 1)]) - 0.002
    if clear <= one["start"] or clear > until or last is None or before is None or not _may_wait(captions, n):
        return
    ends = min(last["end"], clear - PAUSE_S)
    if ends >= last["words"][-1]["end"] + 0.05 and ends - last["start"] >= 0.84:
        last["end"] = before["end"] = round(ends, 3)
        one["start"] = caption["start"] = round(clear, 3)
