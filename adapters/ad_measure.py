"""What a computer can say of a finished ad without guessing: its picture frame by frame, its sound, where the words stand
that somebody set on it, and what the voice does. Nothing here judges, and nothing leaves the computer."""
from __future__ import annotations

import re
import wave
from pathlib import Path

import cv2
import numpy as np

from adapters import ad_text, audio, caption_find, caption_times, captions, face, given

BLACK, FLAT = 14.0, 5.0        # a frame darker and evener than this holds no picture
STILL, STILL_PART = 0.45, 3.0  # a picture stands still while it differs by less than this from the one it began with, as a whole and in its most changed part
STILL_S = 1.2                  # a shorter stand is not told
EDGE = 0.25                    # how little two frames have in common on a true cut
SHORT_S, CALM_S = 0.5, 0.4     # how short a shot is that may be a leftover, and how long the ones beside it stand
SILENT = -50.0                 # decibels under full scale. Below it nobody hears anything on a phone
QUIET_S = 0.5
PAUSE = 0.12                   # between two words. The quietest fifth of what sounds in such gaps is the music


def _spans(marks: list[bool], times: list[float], end: float, least: float = 0.0) -> list[list[float]]:
    out, start = [], None
    for n, mark in enumerate([*marks, False]):
        if mark and start is None:
            start = n
        elif not mark and start is not None:
            a, b = times[start], times[n] if n < len(times) else end
            if b - a >= least:
                out.append([round(a, 3), round(b, 3)])
            start = None
    return out


def _bare(lines: list[dict], at: float | None = None) -> np.ndarray:
    """A small picture that is 1 everywhere but where words were set on the film, at this moment or at any."""
    out = np.ones((64, 64), np.float32)
    for line in lines:
        if at is None or line["start"] - 0.25 <= at <= line["end"] + 0.25:
            left, top, right, bottom = (round(64 * v) for v in line["box"])
            out[max(0, top - 2):bottom + 3, max(0, left - 3):right + 4] = 0
    return out


def _still(looks: list[np.ndarray], times: list[float], end: float, lines: list[dict], cuts: list[float] = ()) -> list[list[float]]:
    """Where nothing at all moves, from the first of the equal frames to the last. Captions that change over a picture that stands
    still do not make it move, so the places of the words that were set on the film are not looked at. Each shot counts for itself."""
    out, n = [], 0
    bare = _bare(lines)
    if bare.mean() < 0.4:   # words all over it: then everything counts
        bare[:] = 1
    looks = [look * bare for look in looks]
    while n < len(looks) - 1:
        k = n + 1
        while k < len(looks) and (gap := np.abs(looks[k] - looks[n])).mean() < STILL and cv2.blur(gap, (4, 4)).max() < STILL_PART:
            k += 1
        a, b = times[n], times[k] if k < len(times) else end
        if b - a >= STILL_S:
            out.append([round(a, 3), round(b, 3)])
        n = max(k, n + 1) if b - a >= STILL_S else n + 1
    joined: list[list[float]] = []
    for span in out:   # one stand can drift so slowly that it falls into two
        if joined and span[0] - joined[-1][1] < 0.05 and not any(abs(cut - span[0]) < 0.06 for cut in cuts):
            joined[-1][1] = span[1]
        else:
            joined.append(span)
    return joined


def _strays(looks: list[np.ndarray], times: list[float], end: float) -> list[list[float]]:
    """Shots of less than half a second between two that stand for a while, or at the very start: a leftover of the cut, when it is
    not meant. Both its edges have to be true cuts, on which nothing stands where it stood while the frames beside them are alike.
    A hand that shakes, a fast ride and a flash change the picture as much and are none.

    Tried on 25 December 2026 on 166 films of ours: all six leftovers in them were found, and nothing else."""
    shapes = [look - cv2.GaussianBlur(look, (0, 0), 4) for look in looks]
    alike = [1.0, *(captions._alike(one, two) for one, two in zip(shapes, shapes[1:]))]
    cuts = [n for n in range(1, len(looks)) if alike[n] < EDGE and np.abs(looks[n] - looks[n - 1]).mean() > 8
            and max([alike[k] for k in (n - 1, n + 1) if 0 < k < len(looks)] or [1.0]) > 0.55]
    edges, out = [0, *cuts], []
    for k, (a, b) in enumerate(zip(edges, edges[1:])):
        before = times[a] - times[edges[k - 1]] if k else CALM_S
        after = (times[edges[k + 2]] if k + 2 < len(edges) else end) - times[b]
        here = looks[(a + b) // 2]
        if times[b] - times[a] > SHORT_S or min(before, after) < CALM_S or here.std() < 6 or here.mean() < BLACK:   # an even picture is a flash
            continue
        whip = shapes[(a + b) // 2].std() < 0.55 * min(shapes[max(0, a - 1)].std() if a else 99.0, shapes[b].std())
        if not whip:
            out.append([round(times[a], 3), round(times[b], 3)])
    return out if len(out) <= 2 else []   # what comes again and again is meant


def _hard(span: list[float], looks: list[np.ndarray], times: list[float]) -> bool:
    """Whether the picture is gone from one frame to the next. A fade through black gets there and back by degrees."""
    a, b = (int(np.searchsorted(times, at - 1e-3)) for at in span)
    into = looks[a - 1].mean() < 0.75 * looks[max(0, a - 6)].mean() if a > 6 else False
    out = looks[b].mean() < 0.75 * looks[min(len(looks) - 1, b + 6)].mean() if b < len(looks) - 6 else False
    return not (into or out)


def picture(film: Path, facts: dict) -> dict:
    """The picture of a film: its cuts, and where it is black, stands still or shows a stray frame, in seconds. Also the words
    that were set on it, and the faces under them."""
    small, times = captions.smaller(film, facts["width"], facts["height"])
    looks, empty = [], []
    for frame in captions._looked(small):
        look = cv2.resize(frame, (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32).mean(axis=2)
        looks.append(look)
        empty.append(bool(look.mean() < BLACK and look.std() < FLAT))
    times, end = times[:len(looks)], facts["seconds"]
    dark = _spans(empty, times, end)
    shots = [cut for cut in captions.cuts(small, times)]
    wide = 720 if facts["width"] <= facts["height"] else 1280
    even = film.with_name("even.mp4")
    audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-map", "0:v:0", "-an", "-vf",
                       f"fps={ad_text.PACE:g}:start_time=0,scale={wide}:{max(2, round(wide * facts['height'] / facts['width'] / 2) * 2)},setsar=1,format=yuv420p",
                       "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", str(even)], timeout=900)
    lines, _ = ad_text.found(captions._looked(even), shots)
    spans = [(line["start"], line["end"]) for line in lines]
    seen = _middles(captions._looked(small), times, spans)
    for line in lines:
        line["face"], line["near"] = _on_face(line, seen), _on_face(line, seen, near=True)
    # A caption can go on over a gap between two shots. The picture is as black there as without it.
    under = _spans([bool(kept.mean() < BLACK and kept.std() < FLAT) for kept in (look * _bare(lines, at) for look, at in zip(looks, times))], times, end)
    dark += [span for span in under if span[1] - span[0] < 0.6 and not any(a - 0.05 <= span[0] <= b for a, b in dark)]
    dark.sort()
    return {"cuts": [round(cut, 3) for cut in shots], "black": dark, "gone": [span for span in dark if span[0] > 0.05 and span[1] < end - 0.1 and _hard(span, looks, times)], "still": [s for s in _still(looks, times, end, lines, shots) if not any(a <= s[0] and s[1] <= b + 0.05 for a, b in dark)],
            "stray": _strays(looks, times, end), "lines": [{name: line[name] for name in ("box", "letter", "start", "end", "face", "near")} for line in lines],
            "captions": caption_find.found(film)}


def moments(seen: dict, seconds: float, most: int) -> list[float]:
    """The seconds of the film that are worth a look, at most so many: the first and the last picture, every group of words that
    was set on it, the middle of each shot, and then the middle of the longest time without one."""
    black = seen["black"]
    first = next((b for a, b in black if a < 0.05), 0.0)
    last = next((a for a, b in black if b > seconds - 0.1 and a > first), seconds)
    wanted = [first + 0.05, max(first + 0.05, last - 0.15)]
    texts = sorted({round((max(one["start"], first) + min(one["end"], last)) / 2, 2) for one in seen["lines"]})
    edges = [first, *[cut for cut in seen["cuts"] if first < cut < last], last]
    shots = [(a + b) / 2 for a, b in zip(edges, edges[1:])]
    for near, ones in ((0.5, texts), (0.5, shots)):
        ones = [one for one in ones if all(abs(one - other) > near for other in wanted)]
        thin = most - len(wanted)
        if len(ones) > thin:   # more than there is room for: they are taken evenly over the film
            ones = [ones[round(n * (len(ones) - 1) / max(1, thin - 1))] for n in range(thin)] if thin else []
        for one in ones:
            if all(abs(one - other) > 0.05 for other in wanted):
                wanted.append(one)
    while len(wanted) < most:
        row = sorted(wanted)
        a, b = max(zip(row, row[1:]), key=lambda pair: pair[1] - pair[0])
        if b - a < 0.3:
            break
        wanted.append((a + b) / 2)
    return [round(one, 2) for one in sorted(wanted)]


def seen_at(film: Path, at: float, size: tuple[int, int]) -> np.ndarray | None:
    """The picture that a player shows at this second, in this size. Asked by time and not by number, because the frames of many
    films do not come at an even rate."""
    out = film.with_name("seen.png")
    for back in (0.0, 0.1, 0.3, 1.0):   # the last picture of a film can stand a little before its end
        out.unlink(missing_ok=True)
        audio._run_ffmpeg(["-y", "-v", "error", "-ss", f"{max(0.0, at - back):.3f}", "-i", str(film), "-map", "0:v:0", "-frames:v", "1", "-vf",
                           f"scale={size[0]}:{size[1]}:flags=area,setsar=1,format=rgb24", str(out)])
        if out.is_file():
            return cv2.imread(str(out), cv2.IMREAD_COLOR)
    return None


def stills(film: Path, facts: dict, at: list[float]) -> bytes:
    """A silent film in which each of these moments stands for one second, so that a reader who looks at a film evenly sees them
    and nothing else. The first stands half a second longer, and so does the last."""
    side = min(1.0, 1080 / min(facts["width"], facts["height"]))
    size = tuple(max(2, round(facts[name] * side / 2) * 2) for name in ("width", "height"))
    folder = film.with_name("stills")
    folder.mkdir()
    last = np.zeros((size[1], size[0], 3), np.uint8)
    for k, one in enumerate(at):
        last = got if (got := seen_at(film, one, size)) is not None else last
        cv2.imwrite(str(folder / f"still-{k}.jpg"), last, [cv2.IMWRITE_JPEG_QUALITY, 95])
    for n in range(10 * (len(at) + 1)):   # ten frames a second: still 1 around second 1, and so on
        (folder / f"{n:04d}.jpg").hardlink_to(folder / f"still-{min(len(at), max(1, (n + 5) // 10)) - 1}.jpg")
    out = film.with_name("stills.mp4")
    audio._run_ffmpeg(["-y", "-v", "error", "-framerate", "10", "-i", str(folder / "%04d.jpg"), "-c:v", "libx264", "-preset", "fast", "-crf", "15", "-g", "10",
                       "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)])
    return out.read_bytes()


def _middles(pictures, times: list[float], spans: list[tuple[float, float]]) -> list[tuple[float, list[tuple[float, ...]]]]:
    """The part from the eyes to the mouth of every face that is near enough to look at, five times a second while words stand on
    the film: left, top, right and bottom as shares of the picture, how low the mouth is, how high the whole face is, and whether
    the finder is sure of it."""
    if not face.available() or not spans:
        return []
    out, last = [], -1.0
    for at, picture in zip(times, pictures):
        if at - last < 0.19 or not any(a <= at <= b for a, b in spans):
            continue
        last, (high, wide) = at, picture.shape[:2]
        finder = face._create_detector(str(face.model_path()), 0.7)
        finder.setInputSize((wide, high))
        _, found = finder.detect(picture)
        here = []
        for one in found if found is not None else ():
            x, y = one[4:14:2] / wide, one[5:14:2] / high   # both eyes, the nose and both corners of the mouth
            if one[3] >= 0.08 * high:
                lip = 0.05 * one[3] / high
                here.append((float(x.min()), float(y[:2].min()) - lip, float(x.max()), float(y[3:].max()) + lip, float(y[3:].mean()), float(one[3] / high), bool(one[14] >= 0.8)))
        out.append((at, here))
    return out


def _on_face(line: dict, seen: list[tuple[float, list]], near: bool = False) -> list[float] | None:
    """From when to when a line stands on somebody's face between the eyes and the mouth, or covers the mouth with the plate that
    it stands on. On the forehead or the chin it hides nothing. With `near`, a plate that
    begins right under the mouth counts too, and so does a face that the finder is less sure of: on a face that is half covered it
    sets the mouth too high."""
    left, top, right, bottom = line["box"]
    plate = 0.3 * (bottom - top)
    on = [at for at, faces in seen if line["start"] <= at <= line["end"] and any(
        min(right, c) - max(left, a) > 0.5 * (c - a) and (min(bottom, d) - max(top, b) > 0.6 * (bottom - top) or top - plate - (0.17 * tall if near else 0) < mouth < bottom + plate)
        for a, b, c, d, mouth, tall, sure in faces if sure or near)]
    return [round(on[0], 2), round(on[-1], 2)] if on and on[-1] - on[0] >= 0.35 else None


def sound(film: Path, facts: dict) -> dict | None:
    """The sound of a film: how loud it is, where it is silent, and whether one side is empty. None when it has none."""
    if not facts["sound"]:
        return None
    told = audio._run_ffmpeg(["-hide_banner", "-nostats", "-i", str(film), "-map", "0:a:0", "-vn", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"],
                             timeout=300).stderr or ""
    whole = told[told.rfind("Summary:"):]
    loud, peak = (re.search(rf"{name}:\s+(-?[\d.]+|-inf)", whole) for name in ("I", "Peak"))
    blob, seconds, loudest = captions._sound(film)
    level = caption_times.levels(film.with_name("sound.wav"))
    times = [n / caption_times.STEP for n in range(len(level))]
    # Short dips belong to speech and music, so the level is looked at over a tenth of a second.
    soft = np.convolve(10 ** (level / 10), np.ones(10) / 10, "same") if len(level) >= 10 else 10 ** (level / 10)
    mute = loudest < captions.QUIET
    heard = np.flatnonzero(10 * np.log10(soft + 1e-9) >= SILENT)
    return {"lufs": None if mute or not loud or loud[1] == "-inf" else float(loud[1]), "peak": None if mute or not peak or peak[1] == "-inf" else float(peak[1]),
            "silent": _spans([bool(v < SILENT) for v in 10 * np.log10(soft + 1e-9)], times, min(seconds, facts["seconds"]), QUIET_S), "mute": mute, "starts": round(float(heard[0]) / caption_times.STEP, 3) if len(heard) else None,
            "seconds": round(seconds, 3), "side": _side(film), "voice": not mute and not caption_times.only_music(film.with_name("sound.wav")), "blob": blob}


def _side(film: Path) -> str | None:
    """The side of a stereo sound on which nothing is heard, or None."""
    out = film.with_name("sides.wav")
    streams = audio._run_ffprobe(["-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "csv=p=0", str(film)]).stdout or ""
    if streams.strip().strip(",") != "2":
        return None
    audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-map", "0:a:0", "-ar", "8000", "-c:a", "pcm_s16le", str(out)])
    with wave.open(str(out)) as told:
        heard = np.frombuffer(told.readframes(told.getnframes()), np.int16).reshape(-1, 2).astype(np.float64)
    left, right = (float(np.sqrt((heard[:, n] ** 2).mean())) for n in (0, 1)) if len(heard) else (0.0, 0.0)
    if max(left, right) < 30 or min(left, right) > 0.05 * max(left, right):
        return None
    return "left" if left < right else "right"


def speech(words: list[dict], wav: Path, seconds: float) -> dict:
    """What the voice does, from the words with their times and the sound: how fast it speaks, how far it stands over the music,
    and how long the film goes on after its last word."""
    level = caption_times.levels(wav)

    def of(spans: list[tuple[float, float]]) -> np.ndarray:
        parts = [level[round(a * caption_times.STEP):round(b * caption_times.STEP)] for a, b in spans]
        return np.concatenate(parts) if parts else np.zeros(0)
    said = [(w["start"], w["end"]) for w in words]
    gaps = [(a[1] + 0.06, b[0] - 0.04) for a, b in zip(said, said[1:]) if b[0] - a[1] >= PAUSE]
    talks = sum(b - a for a, b in said) + sum(min(0.5, max(0.0, b[0] - a[1])) for a, b in zip(said, said[1:]))
    voice, between = of(said), of(gaps)
    between = between[between > SILENT]   # a gap in which nothing sounds says nothing of the music
    loud = float(np.percentile(voice, 60)) if len(voice) else SILENT
    pauses = [[round(a[1], 2), round(b[0], 2)] for a, b in zip(said, said[1:]) if b[0] - a[1] >= 1.5]
    return {"words": len(words), "a_minute": round(60 * len(words) / talks) if talks > 0 else 0, "first": round(said[0][0], 2) if said else None,
            "last": round(said[-1][1], 2) if said else None, "pauses": pauses,
            "over_music": round(loud - float(np.percentile(between, 20)), 1) if len(between) >= 0.3 * caption_times.STEP else None,
            "after": round(seconds - said[-1][1], 2) if said else None}
