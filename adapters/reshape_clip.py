"""Give a finished clip other shapes for other placements, on this computer and for nothing: 9:16, 4:5, 1:1 and 16:9.

In each shot it is looked for what a viewer has to see: words that stand on the picture, faces, and the thing in front
when there is no face. A window of the new shape is laid around that. It stands still when it can, and follows softly when
the person or thing walks. Where the words or the thing need more than the window holds, the window becomes wider and the
picture stands over its own plain ground, or over a soft copy of its own edges when there is none. So nothing is cut off that somebody
has to read, and the smaller picture is the last way and not the first.

Three small models look at the pictures, all from `kit/models/`: YuNet for faces, PP-OCRv3 for rows of letters, and U2-Netp for
the thing in front. No letter is read, and nothing leaves this computer."""
from __future__ import annotations

import functools
import re
import subprocess
import tempfile
from pathlib import Path

import cv2
import numpy as np

from adapters import audio, caption_place, captions, change_clip, face, footage, given, paths, video_measure

Unusable = given.Unusable
SLOW = True
SHAPES = {"9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080), "16:9": (1920, 1080)}
NAMES = {"vertical": "9:16", "reel": "9:16", "reels": "9:16", "story": "9:16", "stories": "9:16", "tiktok": "9:16", "shorts": "9:16", "portrait": "4:5", "square": "1:1",
         "landscape": "16:9", "wide": "16:9", "horizontal": "16:9", "youtube": "16:9"}
LONGEST = 600              # seconds
LARGEST = 1920 * 1080 * 30 * LONGEST   # pixels in all frames: ten minutes of 1080p. More would take this computer hours
LOOKED, PACE, MOST = 736, 4, 1200   # the longer side of a look, how many looks a second, and how many at most
SMALL_FACE, SMALL_WORDS = 0.05, 0.018   # of the height of the picture, and of its shorter side
STANDS = 0.22              # how far from the middle of a still window its subject may go, as a share of the window
LET, LET_FACE = 1.03, 1.25   # a thing may be this much wider than the window before the picture is made smaller, and a head with the air around it
FULL = 0.92                # a window that holds this much of the picture may as well hold all of it
SOFT_S = 0.7               # how softly the window follows
GROUND = "blurred"


# --- before the work

def _formats(said: object, facts: dict | None = None) -> list[str]:
    """The shapes that were asked for, once each. `all` is every one but the clip's own."""
    out = []
    for word in re.split(r"[,;/\s]+(?:and\s+|y\s+)?", str(said or "all").strip().lower()):
        name = NAMES.get(word, word.replace("x", ":"))
        if name in ("", "and", "y"):
            continue
        if name != "all" and name not in SHAPES:
            raise Unusable(f"a format is one of {', '.join(SHAPES)}", "Name the ones that are needed with commas between, such as \"9:16, 1:1, 4:5\".", field="formats")
        own = facts["width"] / facts["height"] if facts else 0
        out += [one for one, (w, h) in SHAPES.items() if abs(w / h / own - 1) > 0.02] if name == "all" and own else [] if name == "all" else [name]
    return list(dict.fromkeys(out))


def _places(said: object, seconds: float = LONGEST) -> list[tuple[float | None, float, str]]:
    """Where a person wants the window: the second of the shot (None for all), the place of its middle from 0 to 1, and along
    which side that counts: `right` says nothing of a shape that is cut above and below. `right`, `30%`, or one for each
    shot by a second in it, such as `0=left, 4.5=70%`. One with a second wins over one without."""
    words, out = {"left": (0.0, "x"), "right": (1.0, "x"), "top": (0.0, "y"), "bottom": (1.0, "y"), "center": (0.5, "xy"), "centre": (0.5, "xy"), "middle": (0.5, "xy")}, []
    for part in str(said or "auto").lower().split(","):
        at, _, place = (word.strip() for word in part.strip().rpartition("="))
        if place == "auto" and not at:
            continue
        found, second = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", place), re.fullmatch(r"(?:(\d+):)?(\d+(?:\.\d+)?)s?", at or "0")
        value, along = words.get(place) or (float(found[1]) / 100 if found else -1, "xy")
        if not 0 <= value <= 1 or not second:
            raise Unusable("a place is left, center, right, top, bottom or a share such as 30%", 'Give one for the whole clip, such as "right", or one for each shot by a second in it, such as "0=left, 4.5=70%".', field="focus")
        when = int(second[1] or 0) * 60 + float(second[2]) if at else None
        if when is not None and when >= seconds:
            raise Unusable(f"the second of a place lies in the clip, and this one has {seconds:.1f} seconds", "Name a second that is in the shot which you mean.", field="focus")
        out.append((when, value, along))
    return sorted(out, key=lambda one: one[0] is None)


def take(blob: bytes, options: dict, takes: dict) -> dict:
    if not given.is_clip(blob):
        picture = given.is_picture(blob)
        raise Unusable("the file is a picture, and this command takes films" if picture else "the file is not a clip",
                       "Give an MP4 or MOV file. For a picture, use the free resizer at https://openclips.ai/tools/ad-aspect-ratio-resizer." if picture else "Give an MP4 or MOV file.")
    _formats(options["formats"])
    with tempfile.TemporaryDirectory(prefix="openclips-look-") as folder:
        film = Path(folder) / "old.mp4"
        film.write_bytes(blob)
        facts = given.measured(film)
    _places(options["focus"], facts["seconds"])
    if facts["frames"] * facts["width"] * facts["height"] > LARGEST:
        raise Unusable(f"a clip with {facts['width']} x {facts['height']} pixels has at most {int(LARGEST / facts['width'] / facts['height'] / facts['fps'])} seconds here, and this one has {facts['seconds']:.0f}", "Give a shorter part of it, or a copy in 1080p.")
    if facts["seconds"] > LONGEST:
        raise Unusable(f"the clip has at most {LONGEST // 60} minutes, and this one has {facts['seconds'] / 60:.1f}", "Give a shorter part of it.")
    if not _formats(options["formats"], facts):
        raise Unusable("the clip has this shape already", "Name another format.", field="formats")
    return {"blob": blob, "ending": "mov" if blob[8:12] == b"qt  " else "mp4", "kind": "clip", "gives": ("mp4",), "warnings": []}


# --- what has to be seen

@functools.lru_cache(maxsize=1)
def _finders() -> tuple:
    words = cv2.dnn.TextDetectionModel_DB(cv2.dnn.readNet(str(paths.models_dir() / "text_detection_en_ppocrv3_2023may.onnx")))
    words.setBinaryThreshold(0.3).setPolygonThreshold(0.5).setUnclipRatio(2.0).setMaxCandidates(200)
    return words, cv2.dnn.readNet(str(paths.models_dir() / "u2netp.onnx"))


def _words(frame: np.ndarray) -> list[tuple[float, float, float, float, float]]:
    """The rows of letters in a frame: left, top, right and bottom in pixels, and how sure the finder is."""
    high, wide = frame.shape[:2]
    times = LOOKED / max(high, wide)
    w, h = (max(32, round(side * times / 32) * 32) for side in (wide, high))
    finder = _finders()[0]
    finder.setInputParams(1 / 255.0, (w, h), (122.68, 116.67, 104.01))
    boxes, sure = finder.detect(cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA))
    out = []
    for box, how in zip(boxes, np.ravel(sure)):
        x, y = np.asarray(box, float)[:, 0] * wide / w, np.asarray(box, float)[:, 1] * high / h
        across, down = x.max() - x.min(), y.max() - y.min()
        if how >= 0.7 and SMALL_WORDS * min(high, wide) <= down <= 0.45 * high:
            out.append((max(0.0, x.min()), max(0.0, y.min()), min(wide, x.max()), min(high, y.max()), float(how)))
    return out


def _things(frame: np.ndarray) -> list[dict]:
    """What stands in front, each thing or person by itself and the largest first: its box, its size, and its mass from left
    to right and from top to bottom. Empty when nothing stands out."""
    look = cv2.resize(frame, (320, 320), interpolation=cv2.INTER_AREA)[:, :, ::-1].astype(np.float32) / 255
    net = _finders()[1]
    net.setInput(((look - (0.485, 0.456, 0.406)) / (0.229, 0.224, 0.225)).transpose(2, 0, 1)[None].astype(np.float32))
    mask = (net.forward(net.getUnconnectedOutLayersNames())[0][0, 0] > 0.5).astype(np.uint8)
    _, marks, facts, _ = cv2.connectedComponentsWithStats(mask)
    sizes = facts[1:, cv2.CC_STAT_AREA]
    if not len(sizes) or sizes.max() < 0.004 * mask.size:
        return []
    out = []
    for n in 1 + np.flatnonzero(sizes >= max(0.05 * sizes.max(), 0.002 * mask.size)):
        here, (x, y, w, h, size) = marks == n, facts[n]
        out.append({"size": size / mask.size, "box": (x / 320, y / 320, (x + w) / 320, (y + h) / 320), "x": _reach(here.sum(axis=0)), "y": _reach(here.sum(axis=1))})
    return sorted(out, key=lambda one: -one["size"])


def _reach(mass: np.ndarray) -> tuple[float, float, float]:
    """Where a thing begins, has its middle and ends, along one side. A thin part such as the pump of a bottle belongs to it.
    Where it runs out of the picture, as an arm does, the picture has cut it already, and only the most of it has to stay."""
    long, share = len(mass), np.cumsum(mass) / mass.sum()
    there = np.flatnonzero(mass >= 4)
    first, last = (there[0], there[-1] + 1) if len(there) else (0, long)
    if first < 3:
        first = max(first, int(np.searchsorted(share, 0.1)))
    if last > long - 3:
        last = min(last, int(np.searchsorted(share, 0.9)) + 1)
    return first / long, float(np.searchsorted(share, 0.5)) / long, last / long


def _fine(gray: np.ndarray, box: tuple) -> np.ndarray:
    x0, y0, x1, y1 = (int(v) for v in box[:4])
    part = gray[y0:y1 + 1, x0:x1 + 1].astype(np.float32)
    return part - cv2.GaussianBlur(part, (0, 0), 3)


def _stands_still(box: tuple, gray: np.ndarray, others: list[tuple[np.ndarray | None, float]]) -> bool:
    """Whether letters lie on the picture and are not part of what is filmed: they stay on their pixels while the rest moves.
    In a shot in which nothing moves, a sign counts as well, because the two cannot be told apart."""
    one = _fine(gray, box)
    for other, alike in others:
        if other is not None:
            two = _fine(other, box)
            if float((one * two).sum() / np.sqrt(float((one ** 2).sum() * (two ** 2).sum()) + 1e-3)) > alike:
                return True
    return False


def _belongs(box: tuple, things: list[dict], size: tuple[int, int]) -> bool:
    """Whether letters that move with the picture belong to the thing in front: its label, or a note that points at it. A shop
    sign behind somebody is no such thing, as long as it does not touch them."""
    wide, high = size
    x0, y0, x1, y1 = box[0] / wide, box[1] / high, box[2] / wide, box[3] / high
    return box[3] - box[1] >= 0.03 * min(size) and any(x0 < one["box"][2] + 0.03 and x1 > one["box"][0] - 0.03 and y0 < one["box"][3] + 0.03 and y1 > one["box"][1] - 0.03 for one in things[:1])


def _lasting(looks: list[dict], k: int, shot: np.ndarray, high: int) -> list[tuple]:
    """The rows of letters of a look that are there a moment before or after as well. What is seen once is a wheel or a
    crate, unless it lies still and is very clear: a quick caption stands for a third of a second. What is higher than a row
    of letters, such as a label, has to lie still and be there before and after."""
    def alike(one: tuple, two: tuple) -> bool:
        across, down = (min(one[n + 2], two[n + 2]) - max(one[n], two[n]) for n in (0, 1))
        return across > 0.4 * min(one[2] - one[0], two[2] - two[0]) and down > 0.4 * min(one[3] - one[1], two[3] - two[1]) and 0.6 < (one[3] - one[1]) / (two[3] - two[1]) < 1.6
    beside = [looks[n]["words"] for n in (k - 1, k + 1) if 0 <= n < len(looks) and shot[looks[n]["n"]] == shot[looks[k]["n"]]]
    out = []
    for box in looks[k]["words"]:
        across, down, still = box[2] - box[0], box[3] - box[1], box in looks[k]["still"]
        lasts = [any(alike(box, other) for other in look) for look in beside]
        if across >= down and down <= 0.3 * high:
            keep = any(lasts) or (box[4] >= 0.9 and across > 2 * down and still)
        else:
            keep = still and len(lasts) > 0 and all(lasts)
        if keep:
            out.append(box)
    return out


def _plain_edge(line: np.ndarray) -> bool:
    """Whether an edge of the picture is an even ground that can simply go on: one colour, or a soft run of colours."""
    soft = cv2.GaussianBlur(line[None].astype(np.float32), (0, 0), len(line) * 0.05, borderType=cv2.BORDER_REPLICATE)[0]
    return float(np.abs(line - soft).mean()) < 1.6 and float(soft.max(axis=0).max() - soft.min(axis=0).min()) < 60 and float((soft.max(axis=0) - soft.min(axis=0)).max()) < 30


def _seen(film: Path, how: str, size: tuple[int, int], many: int, rate: float, starts: list[int]) -> list[dict]:
    """What has to be seen at each look: `words` that lie on the picture, `faces`, the spread of the `thing` in front (its mass
    from left to right and from top to bottom), and which edges are `plain`. All as shares of the picture."""
    wide, high = size
    every = max(1, round(rate / PACE), -(-many // MOST))
    ends = {n - 1 for n in starts if n} | {many - 1}
    wanted = {n for n in range(many) if n % every == 0} | set(starts) | ends
    shot = np.searchsorted(np.array(starts), np.arange(many), side="right") - 1
    looks, before, last = [], None, None   # `before` is the frame right before this one, and `last` the look before it
    for n, raw in enumerate(change_clip._film(film, how, size, "bgr24")):
        frame = raw.reshape(high, wide, 3)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if n in wanted:
            same = last if last and shot[last["n"]] == shot[n] else None
            for box in (same or {}).get("open", []):
                if _stands_still(box, same["gray"], [(gray, 0.8)]):
                    same["words"].append(box)
            found = _words(frame)
            still = [box for box in found if _stands_still(box, gray, [(before if n and shot[n - 1] == shot[n] else None, 0.97), (same["gray"] if same else None, 0.8)])]
            things = _things(frame)
            near = [box for box in found if box not in still and _belongs(box, things, (wide, high))]
            look = {"n": n, "gray": gray, "words": still + near, "still": still, "open": [box for box in found if box not in still],
                    "faces": [{"x": f["x"] / wide, "y": f["y"] / high, "w": f["w"] / wide, "h": f["h"] / high, "sure": f["score"]}
                              for f in face.detect_face_boxes(frame, score_threshold=0.65) if f["h"] / high >= SMALL_FACE],
                    "things": things,
                    "plain": {"y": _plain_edge(frame[:3].mean(axis=0)) and _plain_edge(frame[-3:].mean(axis=0)), "x": _plain_edge(frame[:, :3].mean(axis=1)) and _plain_edge(frame[:, -3:].mean(axis=1))}}
            if last:
                last.pop("gray", None)
            looks.append(look)
            last = look
        before = gray
    if len(looks) < 1:
        raise Unusable(*given.UNSEEN)
    steady = caption_place._steady([look["faces"] for look in looks], np.array([shot[look["n"]] for look in looks]), 1)
    kept = [_lasting(looks, k, shot, high) for k in range(len(looks))]
    for look, faces, words in zip(looks, steady, kept):
        look["faces"] = faces or []
        look["words"] = [(x0 / wide, y0 / high, x1 / wide, y1 / high) for x0, y0, x1, y1, _ in words]
        look.pop("still", None)
        look.pop("gray", None)
        look.pop("open", None)
    return looks


def _starts(small: Path, times: list[float], many: int, rate: float, even: bool) -> list[int]:
    """The first frame of every shot. Two finders look, because each misses what the other one sees: a cut between two pictures
    of the same thing, and one between two alike colours."""
    stamps = np.array(times)
    first = {int(np.abs(stamps - cut).argmin()) for cut in captions.cuts(small, times)} | {cut["frame"] for cut in video_measure.detect_classified_cuts(small, max_seconds=0)["cuts"] if cut["kind"] == "hard" and cut["frame"] < len(times)}
    # An evened film begins with the file, and shows its first picture until the next one comes. Any other is counted by its frames.
    found = sorted(round(times[n] * rate) if even else n for n in first)
    out = [0]
    for n in found:
        if out[-1] + 3 < n < many - 2:
            out.append(n)
    return out


def _border(film: Path, facts: dict) -> str:
    """The filter that takes black lines off the sides of a picture, thin ones that a render left and the bars of a film
    that was laid into another shape. Beside a new ground they would stand as a frame around the picture. Empty when there are none."""
    if facts["width"] != facts["stored"]["height" if facts["turned"] else "width"] and not facts["turned"]:
        return ""   # its pixels are not square, so the lines of the file are not those of the picture
    reader, frames = cv2.VideoCapture(str(film)), []
    for n in np.linspace(0, max(0, facts["frames"] - 2), 12).astype(int):
        reader.set(cv2.CAP_PROP_POS_FRAMES, int(n))
        ok, frame = reader.read()
        if ok:
            frames.append(frame.max(axis=2))
    reader.release()
    if not frames:
        return ""
    most = np.max(frames, axis=0).astype(np.float32)
    high, wide = most.shape
    if (wide, high) != (facts["width"], facts["height"]):
        return ""
    sides = lambda most: (most, most[::-1], most.T, most.T[::-1])   # noqa: E731   top, bottom, left, right

    def dark(lines: np.ndarray, share: float) -> int:
        level = np.percentile(lines, share, axis=1)
        return int(np.argmax(level > 40)) if (level > 40).any() else 0
    if not any(0 < dark(lines, 90) < 0.4 * len(lines) for lines in sides(most)):
        return ""
    # Now every frame counts, and nearly the brightest point of a line: words that stand in a bar for a second are no bar.
    for raw in change_clip._film(film, "format=gray", (wide, high), "gray"):
        np.maximum(most, raw.reshape(high, wide), out=most)
    cut = []
    for lines in sides(most):
        n, empty = dark(lines, 90), dark(lines, 99.7)
        clear = 0 < n < 0.4 * len(lines) and float(np.median(lines[min(n + 2, len(lines) - 1)])) > float(np.median(lines[n - 1])) + 18
        # Between an empty bar and the picture lies hardly a line. Where more lies there, somebody wrote into the bar.
        cut.append(-(-(n + 1) // 2) * 2 if clear and n - empty <= 4 else 0)
    top, bottom, left, right = cut
    return f"crop={wide - left - right}:{high - top - bottom}:{left}:{top}," if any(cut) else ""


# --- where the window stands

def _main_faces(faces: list[dict]) -> list[dict]:
    """The people that a shot is about. A face that is much larger than the others stands alone."""
    if not faces:
        return []
    most = max(one["h"] for one in faces)
    return [one for one in faces if one["h"] >= 0.72 * most]


def _touch(one: tuple, two: tuple) -> bool:
    """Whether two boxes stand right above or beside each other, with hardly a gap and in one line."""
    gaps = [max(one[k], two[k]) - min(one[k + 2], two[k + 2]) for k in (0, 1)]
    return any(gaps[k] < 0.07 and -gaps[1 - k] > 0.6 * (two[3 - k] - two[1 - k]) for k in (0, 1))


def _need(look: dict, along: str) -> dict:
    """The stretch of the picture that has to stay, along one side: that of the words, that of the people and the thing in
    front, and where the middle of what is looked at lies."""
    k, side = (0, "w") if along == "x" else (1, "h")
    words = (min(box[k] for box in look["words"]) - 0.03, max(box[k + 2] for box in look["words"]) + 0.03) if look["words"] else None
    faces, parts, middles, core = _main_faces(look["faces"]), [], [], []
    for f in faces:
        before, after = (0.35, 0.35) if along == "x" else (0.4, 0.15)
        parts.append((f[along] - before * f[side], f[along] + (1 + after) * f[side]))
        core.append((f[along] - 0.08 * f[side], f[along] + 1.03 * f[side]))
        middles.append(sum(parts[-1]) / 2 + (0.35 * f[side] if along == "y" else 0))   # the body belongs to it, so a face stands a little high
    # Somebody who is seen from behind has no face, and is in front all the same.
    large = look["things"][0]["size"] if look["things"] else 0
    free = [one for one in look["things"] if one[along][2] - one[along][0] <= 0.8 and not any(one["box"][0] <= f["x"] + f["w"] / 2 <= one["box"][2] and one["box"][1] <= f["y"] + f["h"] / 2 <= one["box"][3] for f in look["faces"])]
    others = [one for one in free if one["size"] >= 0.3 * large]
    small = [one for one in free if one["size"] < 0.3 * large]   # such as a hand with what it holds. It stays when there is room
    for one in others:   # a bottle and its cap are one thing, also when a shining collar between them is not seen
        for piece in [piece for piece in small if _touch(one["box"], piece["box"])]:
            small.remove(piece)
            one = {**one, along: (min(one[along][0], piece[along][0]), one[along][1], max(one[along][2], piece[along][2]))}
        parts.append((one[along][0], one[along][2]))
        core.append((parts[-1][0] - 0.012, parts[-1][1] + 0.012))
        middles.append((one[along][1] + sum(parts[-1]) / 2) / 2)
    main = (max(0.0, min(a for a, _ in parts)), min(1.0, max(b for _, b in parts))) if parts else None
    middle = (min(middles) + max(middles)) / 2 if middles else look["things"][0][along][1] if look["things"] else None
    return {"words": words and (max(0.0, words[0]), min(1.0, words[1])), "main": main, "core": core and (max(0.0, min(a for a, _ in core)), min(1.0, max(b for _, b in core))), "small": (min(one[along][0] for one in small) - 0.05, max(one[along][2] for one in small) + 0.05) if small and parts else None, "middle": middle, "several": len(parts) > 1, "let": LET if others or len(faces) > 1 or not faces else LET_FACE}


def _shot_plan(looks: list[dict], first: int, last: int, along: str, least: float, rate: float, fit: str, focus: float | None) -> dict:
    """The window of one shot, wide enough that no found word is cut on the way: the window moves softly, so words that come
    where it cannot be in time need more room."""
    plan = _laid(looks, first, last, along, least, rate, fit, focus)
    for _ in range(3):
        if fit != "auto" or focus is not None or plan["wide"] >= 1:
            break
        k, cut = 0 if along == "x" else 1, 0.0
        for look in looks:
            if look["words"]:
                start = float(plan["starts"][min(look["n"] - first, len(plan["starts"]) - 1)])
                cut = max(cut, start - min(box[k] for box in look["words"]) + 0.004, max(box[k + 2] for box in look["words"]) + 0.004 - start - plan["wide"])
        if cut <= 0:
            break
        plan = _laid(looks, first, last, along, least, rate, fit, focus, at_least=min(1.0, max(plan["wide"] + 2 * cut + 0.02, 1.22 * least)))
    return plan


def _laid(looks: list[dict], first: int, last: int, along: str, least: float, rate: float, fit: str, focus: float | None, at_least: float = 0.0) -> dict:
    """The window of one shot for one shape: how `wide` it is along this side, as a share of the picture, and where it starts
    in every frame from `first` to before `last`. `why` says for what it was made wider than the shape itself."""
    needs = [_need(look, along) for look in looks]

    def both(need: dict, what: str = "main") -> tuple[float, float] | None:
        parts = [one for one in (need["words"], need[what]) if one]
        return (min(a for a, _ in parts), max(b for _, b in parts)) if parts else None
    wide, why, some = least, None, 1.22 * least   # a strip of ground that is thinner than this looks like a mistake
    if fit == "whole":
        wide, why = 1.0, "asked"
    elif fit == "auto" and focus is None:
        mains = [need["main"][1] - need["main"][0] for need in needs if need["main"]]
        words = max((need["words"][1] - need["words"][0] for need in needs if need["words"]), default=0.0)
        together = max((span[1] - span[0] for need in needs if need["words"] and (span := both(need, "core"))), default=0.0)
        thing, let = float(np.percentile(mains, 95)) if mains else 0.0, float(np.median([need["let"] for need in needs]))
        if thing > least * let:
            wide, why = max(thing + 0.035, some), "faces" if sum(need["several"] for need in needs) * 2 > len(needs) else "thing"
        if words > wide or together > wide * LET:
            wide, why = max(words, together, some), "words"
        if wide > least and along == "x" and (usual := _usual_small(needs)):   # the picture is smaller anyway, so the bottle beside the hand has its place too
            mine = [max(need["core"][1], usual[1]) - min(need["core"][0], usual[0]) for need in needs if need["core"]]
            if mine and wide < float(np.median(mine)) <= 1.4 * wide:
                wide = float(np.median(mine))
        if at_least > wide:
            wide, why = at_least, "words"
        if wide > FULL:
            wide = 1.0
    _whole(needs, wide)
    if along == "x":
        _with_small(needs, wide)
    # What has to stay in at each look. Where it is more than the window holds, the words come first.
    def fits(span: tuple | None) -> bool:
        return bool(span) and span[1] - span[0] <= wide + 1e-6
    # A shot is read in one way from its first look to its last: with the air around a head, or, where that is too much
    # somewhere, without it. Otherwise the window would go up for the air and down again for the words.
    airy = all(fits(span) for need in needs if (span := both(need)))
    spans = [next((span for span in ((both(need),) if airy else ()) + (both(need, "core"), need["words"]) if fits(span)), need["core"] or need["words"]) for need in needs]
    frames, at = last - first, np.array([look["n"] - first for look in looks])
    room = 1.0 - wide
    if focus is not None:
        return {"wide": wide, "why": why, "starts": np.full(frames, focus * room), "moves": False}
    known = [n for n, need in enumerate(needs) if need["middle"] is not None or need["words"]]
    if not known or room <= 1e-6:
        return {"wide": wide, "why": why, "starts": np.full(frames, room / 2), "moves": False}
    middles = np.array([needs[n]["middle"] if needs[n]["middle"] is not None else sum(needs[n]["words"]) / 2 for n in known])
    middles = np.array([float(np.median(middles[max(0, n - 1):n + 2])) for n in range(len(middles))])   # one wrong look moves nothing
    times = at[known]
    low = np.array([max(0.0, spans[n][1] - wide) if spans[n] else 0.0 for n in known])
    high = np.array([min(room, spans[n][0]) if spans[n] else room for n in known])
    torn = low > high   # more than the window holds: then its middle counts
    low[torn] = high[torn] = np.clip([sum(spans[n]) / 2 - wide / 2 for n in np.array(known)[torn]], 0, room)
    want = np.clip(middles - wide / 2, 0, room)
    if low.max() <= high.min() + 1e-6:
        still = float(np.clip(np.median(want), low.max(), max(low.max(), high.min())))
        if np.mean(np.abs(want - still) <= STANDS * wide) >= 0.9 or frames < rate:
            return {"wide": wide, "why": why, "starts": np.full(frames, still), "moves": False}
    path = _way(times, np.clip(want, low, high), low, high, np.array([bool(needs[n]["words"]) for n in known]), frames, wide, rate)
    return {"wide": wide, "why": why, "starts": np.clip(path, 0, room), "moves": float(path.max() - path.min()) > 0.02}


def _whole(needs: list[dict], wide: float) -> None:
    """A thing that is seen in full a moment before or after is not smaller now: the finder lost a part of it."""
    found = [(need["core"][1] - need["middle"], need["middle"] - need["core"][0]) if need["core"] and need["middle"] is not None and not need["several"] else None for need in needs]
    for n, need in enumerate(needs):
        if found[n] is None:
            continue
        near = [one for one in found[max(0, n - 3):n + 4] if one]
        after, before = (min(max(one[k] for one in near), found[n][k] + 0.08) for k in (0, 1))
        wider = max(0.0, need["middle"] - before), min(1.0, need["middle"] + after)
        if wider[1] - wider[0] > wide:
            continue
        need["core"] = min(need["core"][0], wider[0]), max(need["core"][1], wider[1])
        need["main"] = min(need["main"][0], wider[0]), max(need["main"][1], wider[1])


def _usual_small(needs: list[dict]) -> tuple[float, float] | None:
    """Where the small things beside the main one usually are in a shot. The finder loses them now and then."""
    seen = [need["small"] for need in needs if need["small"]]
    return tuple(float(one) for one in np.median(np.array(seen), axis=0)) if len(seen) >= max(1, 0.2 * len(needs)) else None


def _with_small(needs: list[dict], wide: float) -> None:
    """Move the middle so that the small things beside the main one are in the window as well, when there is room for both."""
    if not (usual := _usual_small(needs)):
        return
    for need in needs:
        if need["core"] is None:
            continue
        small = need["small"] or usual
        span = min(need["core"][0], small[0]), max(need["core"][1], small[1])
        if span[1] - span[0] <= 1.15 * wide:
            need["main"], need["middle"] = need["core"], (max(0.0, span[0]) + min(1.0, span[1])) / 2


def _way(times: np.ndarray, want: np.ndarray, low: np.ndarray, high: np.ndarray, words: np.ndarray, frames: int, wide: float, rate: float) -> np.ndarray:
    """Where the window starts in each frame, as somebody with a camera would move it: it stands as long as its subject is
    near the middle, moves on softly when it is not, and is there before the words are."""
    # Of all ways through a fine grid, the one that moves least and leaves the subject least far from the middle.
    grid = np.linspace(min(low.min(), want.min()), max(high.max(), want.max()), 121) if high.max() < 1 else np.linspace(want.min(), want.max(), 121)
    grid = np.unique(np.concatenate([grid, want]))
    off = np.clip(np.abs(grid[None] - want[:, None]) / wide - 0.08, 0, None)
    cost = 40 * off ** 2 + np.where((grid[None] < low[:, None] - 1e-6) | (grid[None] > high[:, None] + 1e-6), 100.0, 0.0)
    step = np.abs(grid[:, None] - grid[None]) / wide
    total, came = cost[0], []
    for one in cost[1:]:
        way = total[:, None] + 1.2 * step
        came.append(way.argmin(axis=0))
        total = way.min(axis=0) + one
    k = int(total.argmin())
    row = [k]
    for back in reversed(came):
        row.append(k := int(back[k]))
    every = np.arange(frames)
    path = _soft(np.interp(every, times, grid[row[::-1]]), SOFT_S * rate)
    # Words come and go between two looks, so they count from the look before to the look after. What walks is on its way.
    first, last = np.searchsorted(times, every, side="right") - 1, np.searchsorted(times, every)
    first, last = np.clip(first, 0, len(times) - 1), np.clip(last, 0, len(times) - 1)
    told = words[first] | words[last]
    floor = np.where(told, np.maximum(low[first], low[last]), np.interp(every, times, low))
    roof = np.where(told, np.minimum(high[first], high[last]), np.interp(every, times, high))
    # The window begins to move in good time. Where one thing would hold it back while the next one calls, it goes between the
    # two. All of these lines are soft, and so is the way that is made of them: a jump of the window is worse than a cut edge.
    reach = max(2, round(0.5 * rate))
    above, below = _over(floor, reach), -_over(-roof, reach)
    path = np.where(above <= below, np.clip(path, above, np.maximum(above, below)), (above + below) / 2)
    soft = 0.14 * rate
    for _ in range(24):
        path = _soft(np.where(floor <= roof, np.clip(path, floor, np.maximum(floor, roof)), path), soft)
    return path


def _over(line: np.ndarray, reach: int) -> np.ndarray:
    """A soft line that is nowhere below this one: the highest of the neighbours, evened out over as many."""
    wide = np.pad(line, 2 * reach, mode="edge")
    most = np.lib.stride_tricks.sliding_window_view(wide, 2 * reach + 1).max(axis=1)
    bell = np.hanning(2 * reach + 3)[1:-1]
    return np.convolve(most, bell / bell.sum(), "valid")


def _soft(path: np.ndarray, sigma: float) -> np.ndarray:
    reach = max(1, int(3 * sigma))
    bell = np.exp(-(np.arange(-reach, reach + 1) / sigma) ** 2 / 2)
    # What goes on at an end goes on beyond it, or somebody who walks in would be cut in the first frames.
    ends = np.pad(path, reach, mode="reflect", reflect_type="odd") if len(path) > 1 else np.pad(path, reach, mode="edge")
    return np.convolve(ends, bell / bell.sum(), "valid")


def _plans(looks: list[dict], starts: list[int], many: int, rate: float, own: float, name: str, options: dict) -> list[dict]:
    """The windows of every shot for one shape."""
    wide, high = SHAPES[name]
    along = "x" if wide / high < own else "y"
    least = min(1.0, wide / high / own if along == "x" else own / (wide / high))
    places, out = _places(options["focus"]), []
    for first, last in zip(starts, [*starts[1:], many]):
        here = [look for look in looks if first <= look["n"] < last]
        focus = next((place for at, place, side in places if along in side and (at is None or first <= int(at * rate + 1e-6) < last)), None)
        plan = _shot_plan(here, first, last, along, least, rate, options["fit"], focus)
        plain = np.array([look["plain"]["y" if along == "x" else "x"] for look in here], float)
        even = np.interp(np.arange(first, last), [look["n"] for look in here], plain)   # an end card comes in the middle of a shot, too
        even = np.clip(_soft(even, 0.2 * rate) * 1.2 - 0.1, 0, 1) if 0 < plain.mean() < 1 else even
        out.append({**plan, "first": first, "last": last, "along": along, "least": least, "even": even, "ground": "plain" if plain.mean() >= 0.95 else GROUND})
    # Strips that change their width at every cut are restless, so shots that need about the same room get the same.
    some = [plan for plan in out if plan["wide"] > plan["least"] + 1e-6 and plan["why"] != "asked"]
    for plan in some:
        like = [other["wide"] for other in some if other["wide"] <= 1.15 * plan["wide"]]
        if (wide_ := max(like)) > plan["wide"] + 1e-6:
            plan["starts"] = np.clip(plan["starts"] - (wide_ - plan["wide"]) / 2, 0, 1 - wide_)
            plan["wide"] = wide_
    return out


# --- drawing

def _planes(size: tuple[int, int]) -> list[tuple[int, int, int]]:
    (w, h), whole = size, size[0] * size[1]
    return [(0, w, h), (whole, w // 2, h // 2), (whole + whole // 4, w // 2, h // 2)]


def _part(plane: np.ndarray, x: float, y: float, w: float, h: float, to: tuple[int, int]) -> np.ndarray:
    """A part of a plane, taken between its pixels, in another size. So a slow move does not go in steps."""
    times = to[0] / w
    if times < 0.87:   # smaller: every pixel counts, or fine lines shimmer
        small = cv2.resize(plane, (max(1, round(plane.shape[1] * times)), max(1, round(plane.shape[0] * times))), interpolation=cv2.INTER_AREA)
        x, w, y, h = x * small.shape[1] / plane.shape[1], w * small.shape[1] / plane.shape[1], y * small.shape[0] / plane.shape[0], h * small.shape[0] / plane.shape[0]
        plane = small
    way = np.float64([[w / to[0], 0, x + w / to[0] / 2 - 0.5], [0, h / to[1], y + h / to[1] / 2 - 0.5]])
    return cv2.warpAffine(plane, way, to, flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)


class _Canvas:
    """One finished film: it takes the frames of the clip one by one and lays each into the new shape."""

    def __init__(self, name: str, plans: list[dict], size: tuple[int, int], rate: float, out: Path):
        self.name, self.plans, self.size, self.to, self.mist = name, plans, size, SHAPES[name], None
        self.run = subprocess.Popen([audio._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{self.to[0]}x{self.to[1]}", "-r", change_clip._rate(rate), "-i", "-",
                                     "-vf", change_clip.NAMED, *change_clip.WEB, "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-threads", "4", "-pix_fmt", "yuv420p", str(out)],
                                    stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def add(self, n: int, raw: np.ndarray) -> None:
        plan = next(one for one in self.plans if one["first"] <= n < one["last"])
        if n == plan["first"]:
            self.mist = None   # the ground of the shot before says nothing of this one, and has another size
        start, (w, h), (ow, oh) = float(plan["starts"][n - plan["first"]]), self.size, self.to
        x, y, pw, ph = (start * w, 0.0, plan["wide"] * w, float(h)) if plan["along"] == "x" else (0.0, start * h, float(w), plan["wide"] * h)
        times = min(ow / pw, oh / ph)
        shown = tuple(min(side, round(part * times / 4) * 4) for part, side in ((pw, ow), (ph, oh)))
        shown = tuple(side if side - part <= 8 else part for part, side in zip(shown, self.to))
        left, top = (ow - shown[0]) // 2 // 2 * 2, (oh - shown[1]) // 2 // 2 * 2
        out = []
        for k, ((at, sw, sh), (_, tw, th)) in enumerate(zip(_planes(self.size), _planes(self.to))):
            half, plane = 1 if k == 0 else 2, raw[at:at + sw * sh].reshape(sh, sw)
            picture = _part(plane, x / half, y / half, pw / half, ph / half, (shown[0] // half, shown[1] // half))
            if shown == self.to:
                out.append(picture.ravel())
                continue
            even, box = float(plan["even"][n - plan["first"]]), ((tw, th), left // half, top // half)
            sheet = self._goes_on(picture, *box) if even > 0 else None
            if even < 1:
                soft = self._behind(picture, k, *box)
                sheet = soft if sheet is None else np.round(even * sheet.astype(np.float32) + (1 - even) * soft).astype(np.uint8)
            sheet[top // half:top // half + picture.shape[0], left // half:left // half + picture.shape[1]] = picture
            out.append(sheet.ravel())
        self.run.stdin.write(np.concatenate(out).tobytes())

    @staticmethod
    def _goes_on(picture: np.ndarray, to: tuple[int, int], left: int, top: int) -> np.ndarray:
        """The even ground of the picture, drawn on to both sides."""
        sheet = np.zeros((to[1], to[0]), np.uint8)
        turn = left > 0   # beside the picture, and not above and below it
        body, long = (picture.T, sheet.T) if turn else (picture, sheet)
        for line, rows in ((body[:4], slice(0, left or top)), (body[-4:], slice((left or top) + body.shape[0], None))):
            soft = cv2.GaussianBlur(line.mean(axis=0)[None].astype(np.float32), (0, 0), max(2.0, body.shape[1] * 0.03), borderType=cv2.BORDER_REPLICATE)[0]
            count = long[rows].shape[0]
            if count:
                long[rows] = np.clip(soft[None] + np.random.default_rng(7).random((count, len(soft)), np.float32), 0, 255).astype(np.uint8)
        return sheet

    def _behind(self, picture: np.ndarray, k: int, to: tuple[int, int], left: int, top: int) -> np.ndarray:
        """What stands beside a picture whose edge is busy: the picture itself, turned over at its edge, very soft and a little
        darker. So a light wall goes on light and a floor goes on as a floor, and nobody takes the ground for a fault. It
        changes slowly, so that nothing flickers beside the film."""
        if self.mist is None:
            self.mist = [None] * 3
        cell = 24 if k == 0 else 12
        small = cv2.resize(picture, (max(4, picture.shape[1] // cell), max(4, picture.shape[0] // cell)), interpolation=cv2.INTER_AREA).astype(np.float32)
        beside, above = (-(-gap // cell) + 1 if gap else 0 for gap in (left, top))
        wide = np.pad(small, ((above, above), (beside, beside)), mode="reflect" if above < small.shape[0] and beside < small.shape[1] else "symmetric")
        now = cv2.GaussianBlur(wide, (0, 0), max(1.5, 0.3 * max(beside, above)), borderType=cv2.BORDER_REPLICATE)   # the wider the ground, the softer, or a face shows in it
        self.mist[k] = now if self.mist[k] is None else self.mist[k] * 0.9 + now * 0.1
        soft = 16 + (self.mist[k] - 16) * 0.72 if k == 0 else 128 + (self.mist[k] - 128) * 0.9
        # The small sheet reaches a little beyond the shape on each side, and is laid so that both edges meet.
        across, down = small.shape[1] / picture.shape[1], small.shape[0] / picture.shape[0]
        way = np.float64([[across, 0, beside - left * across + across / 2 - 0.5], [0, down, above - top * down + down / 2 - 0.5]])
        large = cv2.warpAffine(soft, way, to, flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
        return np.clip(large + np.random.default_rng(7).random(large.shape, np.float32), 0, 255).astype(np.uint8)

    def close(self) -> None:
        self.run.stdin.close()
        if self.run.wait():
            raise RuntimeError(f"the film in {self.name} could not be written")


# --- the work

def finish(source: bytes, answer: bytes, options: dict, ending: str) -> dict:
    """One finished film for each shape."""
    with tempfile.TemporaryDirectory(prefix="openclips-finish-") as folder:
        old = Path(folder) / "old.mp4"
        old.write_bytes(source)
        facts = given.measured(old)
        names, size, (rate, even) = _formats(options["formats"], facts), change_clip._within(facts), change_clip._even(old, facts)
        flat = ",".join(footage.ready(old, None)) + "," if facts["hdr"] else ""
        if bars := _border(old, facts):
            flat, (wide, high) = flat + bars, (int(part) for part in bars[5:].split(":")[:2])
            size = change_clip._within({"width": wide, "height": high})
        plain = {**facts, "matrix": "bt709"} if facts["hdr"] else facts
        many = change_clip._count(old, facts, even)
        small, times = captions.smaller(old, facts["width"], facts["height"])
        starts = _starts(small, times, many, rate, bool(even))
        seen = tuple(max(16, round(side * min(1.0, LOOKED / max(size)) / 2) * 2) for side in size)
        looks = _seen(old, even + flat + change_clip._plain(plain, *seen), seen, many, rate, starts)
        plans = {name: _plans(looks, starts, many, rate, size[0] / size[1], name, options) for name in names}
        canvases = [_Canvas(name, plans[name], size, rate, Path(folder) / f"{name.replace(':', 'x')}.mp4") for name in names]
        try:
            for n, raw in enumerate(change_clip._film(old, even + flat + change_clip._plain(plain, *size), size)):
                if n < many:
                    for canvas in canvases:
                        canvas.add(n, raw)
        finally:
            for canvas in canvases:
                canvas.close()
        files, said, warnings, measured = [], [], [], {}
        for name in names:
            tag, out = name.replace(":", "x"), Path(folder) / f"{name.replace(':', 'x')}-out.mp4"
            left_behind = change_clip._with_sound(Path(folder) / f"{tag}.mp4", old, out, facts["sound"])
            now = given.measured(out)
            if (now["width"], now["height"]) != SHAPES[name] or now["frames"] != many:
                raise RuntimeError(f"the film in {name} has {now['width']} x {now['height']} pixels and {now['frames']} frames")
            files.append({"suffix": tag, "ending": ending, "blob": out.read_bytes()})
            told, shots = _told(name, plans[name], rate)
            said.append(told)
            measured[name] = {"width": now["width"], "height": now["height"], "frames": now["frames"], "fps": now["fps"], "seconds": now["seconds"], "sound": now["sound"], "shots": shots}
            larger = max(SHAPES[name][0 if plan["along"] == "x" else 1] / (plan["wide"] * size[0 if plan["along"] == "x" else 1]) for plan in plans[name])
            if larger > 1.9:
                warnings.append(f"In {name} the picture is drawn up to {larger:.1f} times larger than it was filmed, so it is softer. A larger original gives a sharper one.")
        if left_behind:
            warnings.append(f"The original has {left_behind + 1} sound tracks. Only the first came along, because another one is of a kind that cannot be read here.")
        if even:
            left_out = len(times) - len({round(at * rate) for at in times})
            warnings.append("The clip was filmed at an uneven rate. It is even now, and every moment is where it was."
                            + (f" About {left_out} of its {facts['frames']} pictures were left out, because it has more than 60 a second in places." if left_out > 0.02 * facts["frames"] else ""))
        places = _places(options["focus"])
        for name in names if places else ():
            along = plans[name][0]["along"]
            if not any(along in side for _, _, side in places):
                warnings.append(f"In {name} the picture is cut {'above and below' if along == 'y' else 'at the sides'}, so `--focus {options['focus']}` says nothing there. Take {'top, bottom' if along == 'y' else 'left, right'} or a share such as 30%.")
        if facts["hdr"]:
            warnings.append("The clip is in HDR colors. These copies are in standard colors, which every network shows the same way.")
        wider = [name for name in names if any(plan["why"] in ("words", "faces", "thing") for plan in plans[name])]
        also = [{"what": f"Fill the frame in {', '.join(wider)}, although something is cut off at the sides", "options": {"formats": ", ".join(wider), "fit": "crop"}}] if wider else []
        return {"files": files, "said": said, "warnings": warnings, "measured": measured, "also": also}


WHY = {"words": "the words on the picture need the room", "faces": "what stands in front does not fit beside each other otherwise", "thing": "the thing in front is wider than the frame", "asked": "you asked for the whole picture"}


def _clock(frame: int, rate: float) -> str:
    seconds = frame / rate
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def _told(name: str, plans: list[dict], rate: float) -> tuple[str, list[dict]]:
    """What was done in one shape, in words, and shot by shot in numbers."""
    shots, moves, wider = [], [], {}
    for plan in plans:
        does = "wider" if plan["wide"] > plan["least"] + 1e-6 else "follows" if plan["moves"] else "stands"
        shots.append({"from": round(plan["first"] / rate, 2), "to": round(plan["last"] / rate, 2), "does": does, "shows": round(plan["wide"], 3),
                      "start": [round(float(plan["starts"][0]), 3), round(float(plan["starts"][-1]), 3)], **({"because": plan["why"], "ground": plan["ground"]} if does == "wider" else {})})
        at = _clock(plan["first"], rate)
        if does == "wider":
            wider.setdefault((plan["why"], plan["ground"]), []).append(at)
        elif does == "follows":
            moves.append(at)
    whole = len(plans) == 1
    parts = [f"the frame follows {'the subject' if whole else 'the subject in the shot' + ('s' if len(moves) > 1 else '') + ' at ' + ', '.join(moves)}"] if moves else []
    for (why, ground), at in wider.items():
        over = "its own ground, drawn on" if ground == "plain" else "a blurred copy of its edges"
        parts.append(f"{'the picture stands' if whole else 'the shot' + ('s' if len(at) > 1 else '') + ' at ' + ', '.join(at) + (' stand' if len(at) > 1 else ' stands')} over {over}, because {WHY[why]}")
    if not parts:
        parts = ["the frame is filled and stands still" + ("" if whole else " in every shot")]
    width, height = SHAPES[name]
    return f"{name} ({width} x {height}): {'; '.join(parts)}.", shots
