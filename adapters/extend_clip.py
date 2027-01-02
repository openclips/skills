"""Make a finished clip longer: send its last seconds to a model that draws what comes next, and join the new part to the
clip so that nobody sees where. Nothing here opens a network, and nothing here is paid.

The model gives back the new part alone, at a rate of its own. Seen in paid runs on 25 December 2026: its first frame shows the
clip's last one again, a little darker, and every fourth frame is a copy of the one before it with a step of double width
soon after, so a calm move of the camera starts to stutter. It can cut to another shot in spite of the request, and then the
person hears where. Its colours are off by a little, and the same in all
its frames. So the repeated frame tells how the colours go back, and is then left out, each copy is taken away
and a frame is drawn into the wide step beside it, and the light goes from the clip's own to the new part's in two seconds.
What the person gave stays frame for frame as it was."""
from __future__ import annotations

import collections
import json
import math
import re
import subprocess
import tempfile
import wave
from pathlib import Path

import cv2
import numpy as np

from adapters import audio, captions, change_clip, given, video_measure

Unusable = given.Unusable
MADE = "new part"
SLOW = True
SHORT = {name: change_clip.SHORT[name] for name in ("720p", "1080p")}   # the model has 4K as well. Its price was never seen to fit there, so it is not used
TRIED = "720p", (16 / 9, 9 / 16)   # what was run with the real model
QUICK = 31                 # pictures a second. A clip with more gets new seconds with half as many, each shown twice
SLOWEST = 20
LEAST, MOST = 1.0, 30.0    # the new seconds that can be asked for
TAIL_S = 4                 # so many seconds of the clip go along at least. The service counts two thirds of the new ones in any case
SEEN = 480                 # the longer side at which movement is measured
HZ = 48000
EASE_S = 2.0               # how long the light takes from the clip's own to the new part's
HOLE_S = 0.1               # so much sound may be missing at the end of a clip before it counts as a silence of its own
FADE_S = 0.12              # how long the two sounds overlap
JOIN = -1.0                # the place of a frame between the clip and the new part
LARGEST = 1920 * 1080 * 30 * 300   # pixels in all frames of the clip, five minutes in 1080p. A larger one would fill the memory of a small computer after it was paid
SAYS = re.compile(r"(?<!sign )(?<!label )(?<!it )(?<!text )\b(?:says?|saying|shouts?|whispers?|sagt|ruft|dice|grita|dit|kaže|kaze|viče)\b(?! nothing| nichts| nada| rien| ništa)"
                  r"|\b(?:tells?|asks?|answers?|fragt|pregunta|pita|odgovara)\b[^.]*(?:[\"“„«]|\s')\s*\w|\bvoice\s?-?over\b", re.I)


# --- before the price

def _wish(options: dict) -> str:
    what = " ".join(str(options.get("what") or "").split())
    if len(re.findall(r"\w", what)) < 3:
        raise Unusable("the wish is a sentence that says what happens next", 'Look at the last picture of the clip and say what goes on, such as "She sets the pot down and looks up".', field="what")
    if len(what) > change_clip.WORDS:
        raise Unusable(f"the wish has at most {change_clip.WORDS} letters", "Say what happens next in a sentence or two.", field="what")
    for pattern, rule, fix in change_clip._NEVER:
        if pattern.search(what):
            raise Unusable(rule, fix, field="what")
    if SAYS.search(what):
        raise Unusable("this command puts no words into anybody's mouth", "Say what happens without speech. For a person who talks to the camera, use a tool for talking heads.", field="what")
    return what


def _seconds(options: dict) -> float:
    try:
        seconds = round(float(str(options.get("seconds")).lower().replace(",", ".").strip().removesuffix("s").strip()), 2)
    except ValueError:
        seconds = 0.0
    if not LEAST <= seconds <= MOST:   # also for a number that is none
        raise Unusable(f"the new seconds are a number from {LEAST:g} to {MOST:g}", "Give how many seconds are added, not how long the whole clip becomes. For a clip of 10 seconds that shall have 15, that is 5.", field="seconds")
    return seconds


def settled(blob: bytes, options: dict, takes: dict) -> dict:
    """What a call pays for, in one spelling."""
    what, seconds = _wish(options), _seconds(options)
    with tempfile.TemporaryDirectory(prefix="openclips-look-") as folder:
        facts = change_clip._measured(blob, Path(folder) / "old.mp4")
        rate = change_clip._even(Path(folder) / "old.mp4", facts)[0]
    # What is paid for is the whole seconds that the model makes. Three of its four are cut here, for nothing.
    return {"what": what.strip(" .!"), "seconds": str(_made(seconds, rate, takes)[0]), "size": _drawn_at(facts, options["size"]),
            "sound": "auto" if facts["sound"] and options["sound"] == "auto" else "none"}


def asked_of_model(what: str, sound: bool) -> str:
    """The request in the way that the model follows best: that it goes on, then what happens, then what stays."""
    what = what if what[-1] in ".!?" else f"{what}."
    return (f"Extend this video. The same shot goes on from its last frame as one unbroken take, with no cut, no change of the framing by a jump and no fade. {what} "
            "The people, their faces, hair and clothes, the objects, the place, the light, the colours, all words and logos stay as they are in "
            "the clip, and no new mark, logo or writing appears on anything. The camera goes on as it moves now, and every movement keeps its pace. "
            + ("The sound of the place goes on as it is, with no music and with nobody speaking." if sound else "Nobody speaks."))


def _pace(rate: float) -> tuple[float, int]:
    """How many pictures a second the new part gets, and how often each is shown. The clip keeps its own rate."""
    times = max(1, math.ceil(rate / QUICK))
    return rate / times, times


def _made(seconds: float, rate: float, takes: dict) -> tuple[int, int]:
    """The whole seconds that the model has to make for so many new ones, and how many new frames the person gets."""
    limits, own = takes.get("video") or {}, _pace(rate)[0]
    fps, want = limits.get("fps") or rate, max(1, round(seconds * own))
    ask, most = max(limits.get("new_min_seconds", 1), math.ceil(round(want / fps, 3))), limits.get("new_max_seconds", math.inf)
    if ask > most:
        raise Unusable(f"a clip with {rate:g} pictures a second can get at most {int(most * fps / own)} new seconds at once", "Ask for fewer. The longer clip can be made longer again.", field="seconds")
    return ask, want


def _drawn_at(facts: dict, asked: str) -> str:
    """The size to draw at. One that is larger than the clip would cost more and be made small again."""
    sizes, short = list(SHORT), min(facts["width"], facts["height"])
    own = next((name for name in sizes if SHORT[name] >= short * 0.98), sizes[-1])
    return own if asked not in sizes or sizes.index(asked) > sizes.index(own) else asked


def _plan(many: int, first: int, rate: float, seconds: float, takes: dict) -> dict:
    """What is sent and asked for: `tail`, how many of the last frames leave (at the rate of the new part), `ask`, the whole
    seconds that the model makes, and `want`, how many new frames the person gets. The model plays at its own rate, so a clip
    with 30 pictures a second goes to it slowed down and comes back quickened, with every picture kept."""
    limits = takes.get("video") or {}
    fps, step = limits.get("fps") or rate, limits.get("frame_step") or 1
    own, times = _pace(rate)
    ask, want = _made(seconds, rate, takes)
    have, shot = many // times, (many - first) // times
    fewest = (math.ceil(limits.get("min_seconds", 0) * fps) + step - 2) // step * step + 1
    if have < fewest:
        raise Unusable(f"a clip with {rate:g} pictures a second has at least {math.ceil(fewest / own * 10) / 10:g} seconds, and this one has {many / rate:.1f}", "Give a longer clip, because the new part is drawn from its last seconds.")
    here = shot if shot >= fewest else have   # the last shot alone, so that the cut before it does not come again
    tail = min(here, int(max(TAIL_S, math.ceil(ask * 2 / 3)) * fps), int(limits.get("max_seconds", math.inf) * fps) if limits.get("max_seconds") else here)
    return {"tail": (tail - 1) // step * step + 1, "ask": ask, "want": want, "own": own, "times": times, "fps": fps}


def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The end of the clip as it goes to the model, the request, and what the price is worked out from."""
    what, seconds, warnings = _wish(options), _seconds(options), []
    with tempfile.TemporaryDirectory(prefix="openclips-look-") as folder:
        old, new = Path(folder) / "old.mp4", Path(folder) / "new.mp4"
        facts = change_clip._measured(blob, old)
        rate, even = change_clip._even(old, facts)
        if rate < SLOWEST:
            raise Unusable(f"the clip has {rate:g} pictures a second, and the new part would move in another way", f"Give a clip with at least {SLOWEST} pictures a second.")
        many = change_clip._count(old, facts, even)
        if many * facts["width"] * facts["height"] > LARGEST:
            raise Unusable(f"a clip with {facts['width']} x {facts['height']} pixels has at most {int(LARGEST / facts['width'] / facts['height'] / rate)} seconds here, and this one has {many / rate:.0f}",
                           "Give its last part, and join the rest to it afterwards.")
        small, times = captions.smaller(old, facts["width"], facts["height"])
        cuts = captions.cuts(small, times)
        _ends_well(small)
        first = min(many - 1, round((cuts[-1] - times[0]) * rate)) if cuts else 0
        plan = _plan(many, first, rate, seconds, takes)
        size, short = _drawn_at(facts, options["size"]), min(facts["width"], facts["height"])
        sound = facts["sound"] and options["sound"] == "auto"
        if SHORT[size] < short * 0.98:
            warnings.append(f"The new part is drawn at {size} and enlarged to the clip's own size, so it is softer than your part.")
        elif options["size"] == "own" and size != next(iter(SHORT)):
            warnings.append(f"The new part is drawn at {size}, so that it is as sharp as your clip. With `--size {next(iter(SHORT))}` it costs less and is softer than your part.")
        if plan["times"] > 1:
            warnings.append(f"Your clip has {rate:g} pictures a second. The new seconds have {plan['own']:g}, each shown {'twice' if plan['times'] == 2 else str(plan['times']) + ' times'}, so quick movement looks less smooth there.")
        if plan["ask"] > math.ceil(seconds):
            warnings.append(f"The price is for {plan['ask']} new seconds, because the model makes at least {plan['ask']} here and counts whole ones. You get the {seconds:g} that you asked for.")
        if options["size"] in SHORT and options["size"] != size and SHORT[options["size"]] > SHORT[size]:
            warnings.append(f"The new part is drawn at {size}, because your clip is no larger, and {options['size']} would only cost more.")
        new_here = [f"at {size}"] * (size != TRIED[0]) + ["in the shape of your clip"] * all(abs(facts["width"] / facts["height"] / shape - 1) > 0.03 for shape in TRIED[1])
        if new_here:
            warnings.append(f"Nobody has tried this command {' and '.join(new_here)} yet. Wide and upright clips (16:9 and 9:16) at 720p were tried. Look at the join with care.")
        warnings += _sound_warnings(old, many / rate) if facts["sound"] else []
        start, frames = many - plan["tail"] * plan["times"], plan["tail"]
        pick = f"trim=start_frame={start},setpts=PTS-STARTPTS,select='not(mod(n+1\\,{plan['times']}))',"
        fps, slowed = change_clip._rate(plan["fps"]), plan["fps"] / plan["own"]
        heard = ["-ss", f"{start / rate:.6f}", "-i", str(old)] if sound else []
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(old), *heard, "-map", "0:V:0", "-vf",
                           f"{even}{pick}{change_clip._plain(facts, *change_clip._within(facts, SHORT[size]))},settb=1/120000,setpts=N/({fps})/TB,fps={fps}", "-r", fps, "-frames:v", str(frames),
                           *(["-map", "1:a:0", "-af", f"atempo={slowed:.6f},apad,atrim=0:{frames / plan['fps']:.6f}", "-c:a", "aac", "-b:a", "192k"] if sound else ["-an"]),
                           "-map_metadata", "-1", *change_clip.WEB, "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(new)])
        leaves, clip = given.measured(new), new.read_bytes()
        if leaves["frames"] != frames:
            raise RuntimeError(f"{leaves['frames']} frames were written for the model, and {frames} were meant")
    said = f"only its last {frames / plan['own']:.1f} seconds" + (", with their sound" if sound else ", without sound")
    warnings.insert(0, f'What happens next is: "{what}".')
    return {"blob": blob, "ending": "mov" if blob[8:12] == b"qt  " else "mp4", "kind": "clip", "gives": ("mp4",), "warnings": warnings, "knows": {"plan": plan},
            "sends": {"blob": clip, "ending": "mp4", "as": "video", "said": said,
                      "job": {"prompt": asked_of_model(what, sound), "quality": size, "adds_seconds": plan["ask"], "sound": sound, "measured": {"seconds": round(frames / plan["fps"], 3)}}}}


def _sound_warnings(film: Path, seconds: float) -> list[str]:
    """What the person has to know of the clip's own sound before there is a price."""
    told = json.loads(audio._run_ffprobe(["-v", "error", "-select_streams", "a", "-show_entries", "stream=channels", "-of", "json", str(film)]).stdout or "{}").get("streams") or []
    times = [float(one) for one in re.findall(r"^\d[\d.]*", audio._run_ffprobe(["-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(film)], timeout=300).stdout, re.M)]
    out, over = [], (max(times) if times else 0.0) - seconds
    if over > 0.3:
        out.append(f"The sound of your clip goes on for {over:.1f} seconds after its last picture. That part is left out, because the new pictures begin there.")
    if len(told) > 1:
        out.append(f"Your clip has {len(told)} sound tracks. Only the first comes along.")
    if told and int(told[0].get("channels") or 2) > 2:
        out.append("The sound of your clip has more than two channels, and it comes back in stereo.")
    return out


def _ends_well(small: Path) -> None:
    """Refuse a clip whose end holds nothing to go on from: an empty picture, or one that has faded away."""
    lights, plain = [], []
    for frame in captions._looked(small):
        lights.append(float(frame.mean()))
        plain.append(float(frame.std()) < 5)
    if not lights:
        raise Unusable(*given.UNSEEN)
    before = max(lights[-24:-8] or lights)
    if before > 20 and lights[-1] < 0.4 * before and not all(plain[-6:]):
        raise Unusable("the clip fades to dark at its end, and the new part would go on in the dark", "Give the part before the fade.")
    if plain[-1]:
        raise Unusable("the clip ends on an empty picture, and nothing can go on from there", "Give the part before it, and add the empty end again afterwards.")


# --- after the answer

def finish(source: bytes, answer: bytes, options: dict, ending: str) -> dict:
    """The clip, frame for frame as it was, with the new part joined to it."""
    plan = options["plan"]
    with tempfile.TemporaryDirectory(prefix="openclips-finish-") as folder:
        old, new, film, out = (Path(folder) / name for name in ("old.mp4", "new.mp4", "film.mp4", "out.mp4"))
        old.write_bytes(source)
        new.write_bytes(answer)
        before, now = given.measured(old), given.measured(new)
        size, (rate, even) = change_clip._within(before), change_clip._even(old, before)
        seen, how = change_clip._small(size, SEEN), change_clip._plain
        many, step, ours = 0, plan["times"], collections.deque(maxlen=24 * plan["times"])   # a long clip would fill the memory
        for raw in change_clip._film(old, even + how(before, *seen), seen, "yuv444p"):
            ours.append(raw.reshape(3, seen[1], seen[0]))
            many += 1
        other = abs(now["width"] / now["height"] / (size[0] / size[1]) - 1) > 0.03
        if other:
            now["fit"] = _shaped(new, now, seen, size, ours[-1])
        theirs = [raw.reshape(3, seen[1], seen[0]) for raw in change_clip._film(new, how(now, *seen), seen, "yuv444p")]
        if len(theirs) < max(8, 0.9 * min(plan["want"], plan["ask"] * plan["fps"])):
            raise Unusable(f"the service sent {len(theirs)} frames, fewer than were asked for", "Report this fault. The paid file is kept.")
        skip, jump = _start(list(ours)[::-1][::step][::-1], theirs)
        order = _paced(theirs, skip, plan["want"], _step(ours[-1], theirs[skip]))
        colours = None if jump else _colours(ours[-1], theirs[max(0, skip - 1)])
        near = [_coloured(one, colours) for one in theirs[:round(EASE_S * plan["own"]) + 24]] if colours is not None else theirs
        light = _light(ours[-1], near, order, round(EASE_S * plan["own"]))
        drawn = _write(old, new, film, even + how(before, *size), how(now, *size), size, rate, order, light, step, colours)
        sound = before["sound"]
        if sound:
            _sounds(old, new if now["sound"] and options["sound"] == "auto" else None, Path(folder), many / rate, len(order) * step / rate, skip / plan["fps"], plan["own"] / plan["fps"])
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), *(["-i", str(Path(folder) / "sound.wav"), "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "256k"] if sound else ["-map", "0:v:0"]),
                           "-c:v", "copy", "-map_metadata", "-1", "-movflags", "+faststart", str(out)])
        facts, warnings = given.measured(out), []
        total, at = many + len(order) * step, many / rate
        if facts["frames"] != total:
            raise RuntimeError(f"the finished clip has {facts['frames']} frames, and {total} were written")
        small, times = captions.smaller(new, now["width"], now["height"])
        cuts = {round((cut - times[0]) * plan["fps"]) for cut in captions.cuts(small, times)} | {cut["frame"] for cut in video_measure.detect_classified_cuts(small, max_seconds=0)["cuts"] if cut["kind"] == "hard"}
        cuts = {max(range(max(1, cut - 2), min(len(theirs), cut + 3)), key=lambda n: _step(theirs[n - 1], theirs[n])) for cut in cuts if skip + 1 < cut < len(theirs) - 1}   # to the frame
        if shown := sorted({round(at + next((k for k, place in enumerate(order) if place >= cut - 0.5), len(order)) * step / rate, 1) for cut in cuts if cut < order[-1]}):
            warnings.append(f"The model did not stay in the shot: it cut at {' and '.join(f'{one:g}' for one in shown)} seconds. Tell the person. Another try needs other words in `--what`, such as fewer things to happen, and is paid again.")
        if jump:
            warnings.append(f"The new part does not begin where your clip ends, so a small jump can be seen at {at:.2f} seconds. Look at it before you use it.")
        if other:
            warnings.append(f"The model sent the new part in another shape, {now['width']} x {now['height']} pixels, and it was cut to your clip's. Look whether the framing is the same at {at:.2f} seconds.")
        if even:
            warnings.append("The clip was filmed at an uneven rate. It is even now, and every moment is where it was.")
        said = [f"It plays {facts['seconds']:.2f} seconds, {facts['width']} x {facts['height']} pixels at {facts['fps']:g} a second.",
                f"Your clip goes to {at:.2f} seconds, and the new part starts there: frame {many + 1}.",
                ("The new part has a sound of its own, and it goes over into it in an eighth of a second." if now["sound"] and options["sound"] == "auto" else "The new part is silent.") if sound else "It had no sound, and has none."]
        return {"blob": out.read_bytes(), "ending": ending, "suffix": "longer", "measured": {
            **{key: facts[key] for key in ("width", "height", "frames", "fps", "seconds", "sound")}, "from": {key: before[key] for key in ("frames", "fps", "seconds")},
            "join": {"frame": many, "second": round(at, 3)}, "new_seconds": round(len(order) * step / rate, 3), "drawn_frames": drawn}, "said": said, "warnings": warnings, "also": []}


def _shaped(new: Path, now: dict, seen: tuple[int, int], size: tuple[int, int], last: np.ndarray) -> str:
    """The filter that brings an answer of another shape to the clip's. The model either pressed the picture into its own shape,
    or drew more of the place at two sides. The one that fits the clip's last picture better is taken. It is paid for, so it
    is never thrown away for its shape."""
    want = size[0] / size[1]
    if now["width"] / now["height"] > want:
        cut = f"crop=trunc(ih*{want:.6f}/2)*2:ih,"
    else:
        cut = f"crop=iw:trunc(iw/{want:.6f}/2)*2,"
    ways = {}
    for fit in ("", cut):
        first = next(change_clip._film(new, change_clip._plain({**now, "fit": fit}, *seen), seen, "yuv444p")).reshape(3, seen[1], seen[0])
        ways[fit] = _step(last, first)
    return min(ways, key=ways.get)


def _step(one: np.ndarray, two: np.ndarray) -> float:
    """How far one frame is from the next: the mean difference of their light."""
    return float(np.abs(cv2.GaussianBlur(one[0].astype(np.float32), (0, 0), 1) - cv2.GaussianBlur(two[0].astype(np.float32), (0, 0), 1)).mean())


def _start(ours: list[np.ndarray], theirs: list[np.ndarray]) -> tuple[int, bool]:
    """How many frames at the start of the new part show the clip's last one again, and whether the first one that is left is
    much further from it than one step."""
    usual = float(np.median([_step(a, b) for a, b in zip(ours, ours[1:])])) if len(ours) > 1 else 0.0
    inside = float(np.median([_step(a, b) for a, b in zip(theirs, theirs[1:])]))
    level = lambda frame: frame - (float(frame[0].mean()) - float(ours[-1][0].mean()))   # noqa: E731   a darker copy is a copy
    apart = [_step(ours[-1].astype(np.float32), level(one.astype(np.float32))) for one in theirs[:12]]
    skip = next((n for n, one in enumerate(apart) if one > 0.7 * usual), len(apart) - 1) if usual > 0.3 else 0
    return skip, apart[skip] > 2.5 * max(usual, inside, 1.0) + 2


def _paced(theirs: list[np.ndarray], skip: int, want: int, over: float = 0.0) -> list[float]:
    """The new part in even steps: for each frame that is shown, its place among the frames that came. A place between two of
    them is a frame that has to be drawn. A frame that only repeats the one before it is taken away when a step near it is
    about twice as wide, and a frame is drawn into that step. Frames that the start lost are drawn into the widest steps as
    well. `over` is the step over the join: where that is the wide one, the first place is `JOIN`, and that frame is drawn
    between the clip's last picture and the first new one. What still trembles after that, because steps are now short and now long, is evened out over its neighbours."""
    steps = [0.0] + [_step(a, b) for a, b in zip(theirs, theirs[1:])]
    first = sorted(steps[skip + 1:skip + 13])
    if first and skip + 2 < len(theirs) and first[len(first) // 2] >= 0.3 and steps[skip + 1] < 0.3 * first[len(first) // 2] and over > 1.35 * first[len(first) // 2]:
        return [JOIN, *_paced(theirs, skip + 1, want - 1)]
    gone, between = set(), set()
    for n in range(skip + 1, len(theirs)):
        around = sorted(steps[max(skip + 1, n - 6):n + 7])
        usual = around[len(around) // 2]
        if usual < 0.3 or steps[n] > 0.3 * usual:
            continue
        near = [k for k in range(max(skip + 1, n - 3), min(len(theirs), n + 4)) if k != n and k - 1 not in between and steps[k] > 1.35 * usual]
        if near:
            gone.add(n)
            between.add(max(near, key=lambda k: steps[k]) - 1)
    kept = [n for n in range(skip, len(theirs)) if n not in gone]
    short = want - len(kept) - len(between)
    for k in sorted((k for k in range(skip + 1, len(theirs)) if k - 1 not in between and k not in gone and k - 1 not in gone and k < skip + want), key=lambda k: -steps[k])[:max(0, short)]:
        between.add(k - 1)
    order = [one for n in kept for one in ([float(n), n + 0.5] if n in between else [float(n)])][:want]
    if order and order[-1] % 1:   # nothing comes after it
        order[-1] = float(int(order[-1]))
    order = np.array(order + [float(kept[-1])] * (want - len(order)))
    # Only where the whole picture moves does an uneven step show. Behind somebody who rides through a still picture, the
    # ground would be bent by a frame that is drawn, and nobody would see what it was good for.
    whole = np.array([_moving(theirs, n) for n in range(len(theirs))])
    calm = np.interp(order, np.arange(len(theirs)), np.convolve(np.pad(whole, 4, mode="edge"), np.ones(9) / 9, "valid"))
    return np.maximum.accumulate(np.where(calm > 0.5, _evened(order, np.array(steps)), order)).tolist()


def _moving(theirs: list[np.ndarray], n: int) -> float:
    """1 when most of the picture moves around a frame, as it does when the camera moves, and 0 when only something in it does.
    It is asked of sixteen parts of the picture that hold any detail."""
    one, two = (cv2.GaussianBlur(theirs[k][0].astype(np.float32), (0, 0), 1) for k in (max(0, n - 2), min(len(theirs) - 1, n + 2)))
    high, wide = one.shape
    moved, told = 0, 0
    for row in range(4):
        for column in range(4):
            part = np.s_[row * high // 4:(row + 1) * high // 4, column * wide // 4:(column + 1) * wide // 4]
            if one[part].std() > 6:
                told += 1
                moved += float(np.abs(one[part] - two[part]).mean()) > 0.12 * float(one[part].std())
    return float(told > 0 and moved > 0.7 * told)


def _evened(order: np.ndarray, steps: np.ndarray) -> np.ndarray:
    """The places moved a little, so that what happens goes on evenly. How far things have come is added up from step to step
    and made smooth over a tenth of a second, and each frame is taken from where that says. A cut is no movement."""
    usual = float(np.median(steps[1:])) if len(steps) > 1 else 0.0
    if usual < 0.3 or len(order) < 12:   # nothing moves, so nothing can tremble
        return order
    calm = np.array([np.median(steps[max(1, n - 6):n + 7]) for n in range(len(steps))])
    way = np.cumsum(np.minimum(steps, 3 * calm + 0.5) + 0.1 * usual)
    came = np.interp(order, np.arange(len(steps)), way)
    bell = np.exp(-(np.arange(-5, 6) / 1.6) ** 2 / 2)
    even = np.convolve(np.pad(came, 5, mode="reflect", reflect_type="odd"), bell / bell.sum(), "valid")
    moved = np.interp(even, way, np.arange(len(steps)))
    moved = np.where(np.abs(moved - order) < 0.12, order, np.clip(moved, order - 1, order + 1))   # a little is not seen, and a frame that came is better than a drawn one
    near = np.round(moved)
    moved = np.where(np.abs(moved - near) < 0.07, near, np.round(moved * 8) / 8)
    moved[0], moved[-1] = order[0], order[-1]
    return np.maximum.accumulate(moved)


def _terms(light: np.ndarray, blue: np.ndarray, red: np.ndarray) -> np.ndarray:
    y, u, v = ((plane.astype(np.float32).ravel() - 128) / 64 for plane in (light, blue, red))
    return np.stack([np.ones_like(y), y, u, v, y * y, u * u, v * v, y * u, y * v, u * v], axis=1)


def _colours(last: np.ndarray, copy: np.ndarray) -> np.ndarray | None:
    """How the model's colours go back to the clip's. It turns blue and green ones a little bluer and darker and warm ones a
    little yellower, the same in every frame that it makes. Its first frame shows the clip's last one again, or the
    moment right after it, so the two tell it colour by colour. None when the two pictures are not alike."""
    one, two = (np.stack([cv2.GaussianBlur(plane.astype(np.float32), (0, 0), 1.5)[::2, ::2] for plane in frame]) for frame in (last, copy))
    off = (one - two).reshape(3, -1).T
    good = np.abs(off).max(axis=1) < 14   # an edge that moved a little says nothing of the colour
    if good.mean() < 0.8:
        return None
    terms = _terms(*two)
    for _ in range(2):   # what does not fit the rest is left out the second time
        a = terms[good]
        way = np.linalg.solve(a.T @ a + 1e-3 * len(a) * np.diag([0, 1, 1, 1, 2, 2, 2, 2, 2, 2]), a.T @ off[good])
        rest = np.abs(off - terms @ way).max(axis=1)
        good &= rest < max(2.0, 3 * float(np.median(rest)))
    return way.astype(np.float32) if np.abs(terms @ way).max() > 0.4 else None


def _coloured(frame: np.ndarray, colours: np.ndarray) -> np.ndarray:
    """A small frame with all three planes in one size, in the clip's colours."""
    more = np.clip(_terms(*frame) @ colours, -6, 6)   # a colour that the clip did not have is not driven far
    return np.clip(frame.astype(np.float32) + more.T.reshape(frame.shape), 0, 255)


def _light(last: np.ndarray, theirs: list[np.ndarray], order: list[float], ease: int) -> list[tuple[float, float, float]]:
    """What is added to the light and to both tones of each new frame, so that the first one has the clip's own and the
    difference goes away softly. The light of the first frames trembles, and that is evened out too."""
    wide = 6
    means = np.array([theirs[int(n if n != JOIN else order[1])].reshape(3, -1).mean(axis=1) for n in order[:ease + wide]], np.float64)
    if len(means) < 3:
        return []
    ends = np.pad(means, ((wide, wide), (0, 0)), mode="reflect", reflect_type="odd") if len(means) > wide else np.pad(means, ((wide, wide), (0, 0)), mode="edge")
    bell = np.exp(-(np.arange(-wide, wide + 1) / 2.5) ** 2 / 2)
    calm = np.stack([np.convolve(ends[:, k], bell / bell.sum(), "valid") for k in range(3)], axis=1)
    off = np.clip(last.reshape(3, -1).mean(axis=1) - calm[0], -12, 12)
    out = []
    for n in range(min(ease, len(means))):
        left = 0.5 + 0.5 * math.cos(math.pi * n / ease)
        out.append(tuple(np.clip(calm[n] - means[n], -4, 4) * left + off * left))
    return out


def _write(old: Path, new: Path, out: Path, how_old: str, how_new: str, size: tuple[int, int], rate: float, order: list[float],
           light: list[tuple[float, float, float]], times: int, colours: np.ndarray | None = None) -> int:
    """Write the clip and the new part as one film. Gives how many frames were drawn. Where one would be torn, the frame
    beside it stands twice."""
    theirs, drawn = change_clip._Reel(change_clip._film(new, how_new, size)), 0
    with subprocess.Popen([audio._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{size[0]}x{size[1]}", "-r", change_clip._rate(rate), "-i", "-",
                           "-vf", change_clip.NAMED, *change_clip.WEB, "-c:v", "libx264", "-preset", "medium", "-crf", "15", "-pix_fmt", "yuv420p", str(out)],
                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as run:
        try:
            for last in change_clip._film(old, how_old, size):
                run.stdin.write(last.tobytes())
            for k, place in enumerate(order):
                n, part = int(place if place != JOIN else order[1]), place % 1
                frame = theirs.get(n)
                if place == JOIN:
                    after = _lit(frame, light[k] if k < len(light) else (0.0, 0.0, 0.0), size, colours)
                    made = _between(last, after, 0.5, size)
                    drawn += made is not None
                    for _ in range(times):
                        run.stdin.write((after if made is None else made).tobytes())
                    continue
                if part:
                    made = _between(frame, theirs.get(n + 1), part, size)
                    frame, drawn = (theirs.get(n + (part >= 0.5)) if made is None else made), drawn + (made is not None)
                if colours is not None or k < len(light):
                    frame = _lit(frame, light[k] if k < len(light) else (0.0, 0.0, 0.0), size, colours)
                for _ in range(times):
                    run.stdin.write(frame.tobytes())
                theirs.forget(n)
        finally:
            run.stdin.close()
            theirs.frames.close()
    if run.returncode:
        raise RuntimeError("the finished film could not be written")
    return drawn


def _planes(size: tuple[int, int]) -> list[tuple[int, int, int]]:
    """Where each plane of a raw frame starts, and its width and height."""
    (w, h), whole = size, size[0] * size[1]
    return [(0, w, h), (whole, w // 2, h // 2), (whole + whole // 4, w // 2, h // 2)]


def _lit(frame: np.ndarray, off: tuple[float, float, float], size: tuple[int, int], colours: np.ndarray | None = None) -> np.ndarray:
    """A frame in the clip's colours, with a little more or less light and tone. Black stays black."""
    (_, w, h), (blue, cw, ch), (red, _, _) = _planes(size)
    light, u, v = frame[:w * h].reshape(h, w), frame[blue:blue + cw * ch].reshape(ch, cw), frame[red:red + cw * ch].reshape(ch, cw)
    more = np.zeros((3, ch, cw), np.float32) + np.float32(off)[:, None, None]
    if colours is not None:
        more += np.clip(_terms(cv2.resize(light, (cw, ch), interpolation=cv2.INTER_AREA), u, v) @ colours, -6, 6).T.reshape(3, ch, cw)
    noise, out = np.random.default_rng(0).random((h, w), np.float32), []   # so that a soft step of less than one leaves no bands
    up = cv2.resize(more[0], (w, h), interpolation=cv2.INTER_LINEAR)
    out.append(light + up * np.clip((light.astype(np.float32) - 16) / 40, 0, 1) + noise)
    out += [plane + part + noise[:ch, :cw] for plane, part in ((u, more[1]), (v, more[2]))]
    return np.concatenate([np.clip(plane, 0, 255).astype(np.uint8).ravel() for plane in out])


def _between(one: np.ndarray, two: np.ndarray, part: float, size: tuple[int, int]) -> np.ndarray | None:
    """The frame that lies a `part` of the way from one to the other, drawn along the way that everything takes between them.
    None when the ways there and back do not fit, because it would be torn."""
    led = change_clip._within({"width": size[0], "height": size[1]}, change_clip.LED)
    a, b = (cv2.resize(frame[:size[0] * size[1]].reshape(size[1], size[0]), led, interpolation=cv2.INTER_AREA) for frame in (one, two))
    look = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    there, back = look.calc(a, b, None), look.calc(b, a, None)
    # On the way, a point is about this part of the whole way from each side, read where it is at that moment.
    to_a, to_b = change_clip._moved(back, back * (1 - part)) * part, change_clip._moved(there, there * part) * (1 - part)
    left, right = change_clip._moved(a, to_a).astype(np.float32), change_clip._moved(b, to_b).astype(np.float32)
    apart = cv2.GaussianBlur(np.abs(left - right), (0, 0), 3)
    if float((apart > 14).mean()) > 0.02 or float(cv2.GaussianBlur(apart, (0, 0), 6).max()) > 48:   # also when it is torn in one place only
        return None
    rest = np.clip(1.6 - cv2.GaussianBlur(np.abs(a.astype(np.float32) - b), (0, 0), 2) / 2.5, 0, 1)
    whole = []
    for at, w, h in _planes(size):
        scale = np.float32([w / led[0], h / led[1]])
        sides = [change_clip._moved(frame[at:at + w * h].reshape(h, w), cv2.resize(way, (w, h)) * scale).astype(np.float32) for frame, way in ((one, to_a), (two, to_b))]
        off = cv2.resize(np.clip(apart / 14, 0, 1), (w, h))   # where the two do not agree, the nearer one stands alone: two would be a ghost
        share = (1 - part) * (1 - off) + (part < 0.5 or part == 0.5) * off
        made = sides[0] * share + sides[1] * (1 - share)
        # What is the same in both frames stands still, and is taken as it is.
        near = (one if part <= 0.5 else two)[at:at + w * h].reshape(h, w).astype(np.float32)
        still = cv2.resize(rest, (w, h))
        whole.append(np.clip(near * still + made * (1 - still) + 0.5, 0, 255).astype(np.uint8).ravel())
    return np.concatenate(whole)


# --- the sound

def _heard(film: Path, out: Path, how: str = "") -> np.ndarray:
    """The first sound track of a film from the film's start, as numbers from -1 to 1 for two channels."""
    one = audio._run_ffprobe(["-v", "error", "-select_streams", "a:0", "-show_entries", "stream=channels", "-of", "csv=p=0", str(film)]).stdout.strip() == "1"
    both = ",pan=stereo|c0=c0|c1=c0" if one else ""   # ffmpeg itself makes a mono sound quieter when it lays it on two sides
    # In numbers with a point, more channels are laid together at the loudness that they have.
    audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-map", "0:a:0", "-vn", "-af", f"aresample=async=1:first_pts=0{how},aformat=sample_fmts=fltp{both}", "-ac", "2", "-ar", str(HZ), "-c:a", "pcm_f32le", "-f", "f32le", str(out)])
    return np.fromfile(out, np.float32).reshape(-1, 2)


def _filled(sound: np.ndarray, many: int, more: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """A sound in its full length, and what would come after it. The sound of a file often ends some hundredths of a second
    before its picture, and that hole would stand at the join: it is filled with the last moment read backwards. A longer
    silence belongs to the clip, and stays."""
    sound = sound[:many]
    there = np.flatnonzero(np.abs(sound).max(axis=1) > 1e-4)
    end = int(there[-1]) + 1 if len(there) else 0
    if many - end > HOLE_S * HZ:
        return np.concatenate([sound, np.zeros((many - len(sound), 2), np.float32)]), np.zeros((more, 2), np.float32)
    end = max(0, end - 120) if end < many else end   # what fades out in the last thousandths is not mirrored
    need = many - end + more
    back = sound[max(0, end - need):end][::-1]
    after = np.concatenate([back, np.zeros((need - len(back), 2), np.float32)])
    return np.concatenate([sound[:end], after[:many - end]]), after[many - end:]


def _loud(sound: np.ndarray, share: float = 50) -> float:
    """How loud a piece is in its moments of a twentieth of a second: the usual one, or a quiet or a loud one by its `share`."""
    pieces = [float(np.sqrt((one ** 2).mean())) for one in np.array_split(sound, max(1, len(sound) // (HZ // 20))) if len(one)]
    return float(np.percentile(pieces, share)) if pieces else 0.0


def _gain(was: np.ndarray, now: np.ndarray) -> float:
    """How much louder the new sound has to begin. Its quiet moments and its loud ones both have to say so, and the smaller
    difference counts: a voice that ends after a word leaves a quiet second behind, and is no reason to turn it up."""
    ways = [np.log(_loud(was, share) / _loud(now, share)) for share in (15, 90) if min(_loud(was, share), _loud(now, share)) > 0.0005]
    if not ways or min(ways) * max(ways) <= 0:
        return 1.0
    return float(np.clip(np.exp(min(ways, key=abs)), 0.25, 4))


def _sounds(old: Path, new: Path | None, folder: Path, seconds: float, more: float, skip: float, quicker: float) -> None:
    """The clip's sound and then the new part's, as one. The last moment of the clip's own sound goes on under the first of
    the new one, read backwards, so that nothing drops out at the join, and the new one starts as loud as the old one ended."""
    fade = min(round(FADE_S * HZ), round(seconds * HZ), round(more * HZ))
    first, after = _filled(_heard(old, folder / "old.wav"), round(seconds * HZ), fade)
    second = np.zeros((round(more * HZ), 2), np.float32)
    if new is not None:
        came = _heard(new, folder / "new.wav", "" if abs(quicker - 1) < 1e-3 else f",atempo={quicker:.6f}")
        second = _filled(came[round(skip / quicker * HZ):], len(second))[0]
        ease = np.clip(np.arange(len(second)) / (EASE_S * HZ), 0, 1)[:, None]
        second = second * (_gain(first[-HZ:], second[:HZ]) ** (1 - ease)).astype(np.float32)
    up = np.sin(np.linspace(0, np.pi / 2, fade, dtype=np.float32))[:, None]
    second[:fade] = second[:fade] * up + after * up[::-1]
    whole = np.concatenate([first, second])
    with wave.open(str(folder / "sound.wav"), "wb") as told:
        told.setnchannels(2)
        told.setsampwidth(2)
        told.setframerate(HZ)
        told.writeframes((np.clip(whole, -1, 1) * 32767).astype(np.int16).tobytes())
