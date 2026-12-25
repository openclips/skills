"""Make a clip larger: check it before it has a price, and finish the result on this computer. Nothing here is
paid, and the network is opened only to fetch the reader of small letters on its first use.

The model has faults of its own, and each is taken back here. It spoils a strip on the right and lower edge, so the clip
leaves with a strip to spoil. It turns a full yellow pale and the whole picture a shade lighter, so the broad colour of each
place is set back to the original's. And what has just left the picture, such as a caption, stays as a dark shadow for some
frames. The new frame, shrunk to the original's size, shows the shadow and the original does not: the difference is taken
out of the new frame, where it is wide and strong, or where it has the shape of what stood there before (`_Mend`). Fine
differences stay, because they are the detail that was paid for."""
from __future__ import annotations

import contextlib
import shutil
import subprocess
import tempfile
import threading
from collections import deque
from pathlib import Path

import cv2
import numpy as np

from adapters import audio, change_clip, given, network, reader, small_letters, upscale

Unusable = given.Unusable
MADE = "clip"
SLOW = True                                        # the work takes half a minute to some minutes here, so the runner does it beside the call
EDGE = 16                                          # pixels that a clip is made wider and higher by on its way: the model spoils that strip
LOOKS = 24                                         # how many frames of a clip are compared with the original
SEEN = 720                                         # the short side at which the new frames are compared with the original's, or the original's own
LETTERS = 1080                                     # and when letters are taken from the original, so that none gets softer than it is
SHIFT = 2                                          # so many frames an answer may have more or fewer, or lie beside its place
LEFT = 12                                          # frames: so long is a shadow looked for after something has left
CALM = 4                                           # frames: what stood still that long can leave a shadow
FULL = 200_000_000                                 # bytes: with less room than this, a film that could not be written means a full disk
CRISP = (8, 14, 20, 26)                            # how strongly the clip is packed for its way. The next one is for a file that is too heavy


# --- before the price

def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The clip as it goes to the model, and what the request needs to know of it. A clip that is large enough, or that
    the model does not take, is refused here, before any price. `takes` is what the model's record says that it takes."""
    size, limits = options["size"], takes.get("video") or {}
    if not given.is_clip(blob):
        raise Unusable("the file is not a clip, and this command makes clips larger", "Give an MP4 or MOV file.")
    with tempfile.TemporaryDirectory(prefix="openclips-look-") as folder:
        old, new = Path(folder) / "old.mp4", Path(folder) / "new.mp4"
        old.write_bytes(blob)
        facts = given.measured(old)
        if facts["hdr"]:
            raise Unusable("the clip is in HDR colors, and they would come back flat",
                           "Export it in standard colors (SDR) first. An iPhone does that when the clip is sent as Most Compatible.")
        if facts["matrix"] not in change_clip.MATRICES:
            raise Unusable(f"the clip keeps its colors in a form that is rare in finished clips ({facts['matrix']}), and they would come back wrong",
                           "Export it as an ordinary MP4 (H.264, standard colors) first.")
        target = upscale.fits(facts, size)
        rate, even = change_clip._even(old, facts)
        many = change_clip._count(old, facts, even)
        most, short = (limits.get("max_frames") or {}).get(size), min(facts["width"], facts["height"])
        if most and many > most:
            others = [name for name in upscale.SHORT if (limits.get("max_frames") or {}).get(name, 0) >= many and upscale.SHORT[name] > short]
            raise Unusable(f"at {size} the model takes at most {most / rate:.0f} seconds of this clip, and it has {many / rate:.1f}",
                           (f"Ask for {others[-1]}, or give" if others else "Give") + " a shorter part of it.")
        _dress(old, new, facts, rate, even, limits.get("bytes") or given.HEAVIEST)
        leaves = given.measured(new)
        if leaves["frames"] != many:
            raise RuntimeError(f"{leaves['frames']} frames were written for the model, and {many} were meant")
        warnings, unread = _letters_there(old, facts, rate, even, many, Path(folder))
        clip = new.read_bytes()
    # It is billed by its own size as it leaves.
    facts |= {"target": target, "frames": many, "fps": round(rate, 3), "seconds": round(many / rate, 3),
              "width": leaves["width"], "height": leaves["height"]}
    return {"blob": blob, "ending": "mov" if blob[8:12] == b"qt  " else "mp4", "kind": "clip", "gives": ("mp4",), "facts": facts, "warnings": warnings, "passing": unread,
            "sends": {"blob": clip, "ending": "mp4", "as": "video", "said": "its picture, without the sound" if facts["sound"] else "its picture", "job": {}}}


def _letters_there(old: Path, facts: dict, rate: float, even: str, many: int, folder: Path) -> tuple[list[str], bool]:
    """What the person hears before the price of the small letters that the reader found, and whether it could not look. The
    sentence that always stands there comes first."""
    try:
        _reachable()
        lines, _ = small_letters.looked_at(old, facts, rate, even, many, folder)
    except (given.Unusable, RuntimeError, OSError, cv2.error) as fault:
        return [f"Nobody could look for small letters in this clip, because {_why(fault)}. The model often gets them wrong. Make the same call again to have them looked for."], True
    return [f"Small letters stand in this clip: {small_letters.told(lines, facts, rate)}. Where the reader sees that the model spells them differently, or cannot tell, "
            "they are taken from the original and stay a little soft."] if lines else [], False


REACH_S = 8                    # how long the site of the reader is waited for


def _reachable() -> None:
    """The first use fetches the reader. A network that swallows a request would hold the call for minutes, so it is asked shortly first."""
    if all((reader.folder() / name).is_file() for name in reader.FILES):
        return
    out: list[Exception | None] = []

    def ask() -> None:
        try:
            network.request("HEAD", reader.HOME, timeout=REACH_S)
            out.append(None)
        except Exception as fault:
            out.append(fault)
    asked = threading.Thread(target=ask, daemon=True)    # each address of a name has its own wait, and here all have one
    asked.start()
    asked.join(REACH_S)
    if fault := out[0] if out else TimeoutError("it did not answer"):
        raise given.Unusable(f"the reader could not be fetched ({str(fault)[-120:].strip()})", "Look whether this computer reaches huggingface.co, then make the same call again.")


def _why(fault: Exception) -> str:
    return fault.rule if isinstance(fault, given.Unusable) else f"the reader stopped ({str(fault)[-120:].strip()})"


def _dress(old: Path, new: Path, facts: dict, fps: float, even: str, most: int) -> None:
    """The clip as it leaves: at an even rate, with square pixels, in the colours of the web and without its sound. A strip on
    its right and lower edge repeats the last pixels. The model draws a light band and a black line there, so it spoils the
    strip and not the picture."""
    wide, high, rate = EDGE + facts["width"] % 2, EDGE + facts["height"] % 2, change_clip._rate(fps)
    for crf in CRISP:
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(old), "-map", "0:V:0", "-an", "-vf",
                           f"{even}format=yuv444p,{change_clip._plain(facts, facts['width'], facts['height'])},pad=iw+{wide}:ih+{high}:0:0,"
                           f"fillborders=right={wide}:bottom={high}:mode=smear,format=yuv420p,settb=1/120000,setpts=N/({rate})/TB,fps={rate}",
                           "-r", rate, *change_clip.WEB, "-c:v", "libx264", "-crf", str(crf), "-movflags", "+faststart", str(new)])
        if new.stat().st_size <= most:
            return
    raise Unusable(f"the clip is too heavy for the service, which takes at most {most // 1_000_000} MB", "Give a shorter part of it.")


# --- after the answer

def finish(source: bytes, answer: bytes, options: dict, ending: str) -> dict:
    """The new picture in the original's own frames, without the spoiled strip and without what the original does not show,
    in the original's own colours, and with its own sound."""
    with tempfile.TemporaryDirectory(prefix="openclips-finish-") as folder:
        old, new, film, out = (Path(folder) / name for name in ("old.mp4", "new.mp4", "film.mp4", "out.mp4"))
        old.write_bytes(source)
        new.write_bytes(answer)
        before, now = given.measured(old), given.measured(new)
        rate, even = change_clip._even(old, before)
        many, size = change_clip._count(old, before, even), upscale.target_of(before["width"], before["height"], options["size"])
        if min(now["width"], now["height"]) < upscale.SHORT[options["size"]] * 0.9:
            raise Unusable(f"the service sent {now['width']} x {now['height']} pixels, too few for {options['size']}",
                           "Report this fault. The paid file is kept.")
        if abs(now["frames"] - many) > SHIFT:
            raise Unusable(f"the service sent {now['frames']} frames, and the original has {many}", "Report this fault. The paid file is kept.")
        part = before["width"] / (before["width"] + EDGE + before["width"] % 2), before["height"] / (before["height"] + EDGE + before["height"] % 2)
        now["fit"] = f"format=yuv444p,crop=round(iw*{part[0]:.6f}):round(ih*{part[1]:.6f}):0:0:exact=1,"
        pairs, light = _paired(old, new, before, now, even)
        kept, letters, unread = _letters_kept(old, new, before, now, rate, even, many, pairs, Path(folder))
        _redraw(old, new, film, before, now, size, rate, even, many, pairs, light, kept)
        dropped = change_clip._with_sound(film, old, out, before["sound"])
        facts = given.measured(out)
        if facts["frames"] != many:
            raise RuntimeError(f"the finished clip has {facts['frames']} frames, and {many} were written")
        off = _apart(old, out, before, facts, even, many)
        said, warnings = upscale.said_of(before, facts, off)
        said.append(f"It has {'the same ' if not even else ''}{many / rate:.1f} seconds and {many} frames" + (", with its own sound." if before["sound"] else ". It had no sound."))
        if letters:
            warnings.append(f"Small letters were taken from the original where the reader saw that the model spelled them differently, or could not tell. They are a little soft there: {letters}. "
                            "It does not find every line, so compare the labels before you publish.")
        if unread:
            warnings.append(f"The small letters were not looked after, because {unread}. The model often gets them wrong, so compare every label and sign with the original. "
                            "Make the same call again to have the clip finished anew. It pays nothing.")
        if even:
            warnings.append("The clip was filmed at an uneven rate. It is even now, and every moment is where it was.")
        if dropped:
            warnings.append(f"The original has {dropped + 1} sound tracks. Only the first came back, because another one is of a kind that cannot be read here.")
        warnings += _lost(pairs, now["frames"], rate)
        return {"blob": out.read_bytes(), "ending": ending, "suffix": options["size"], "measured": {
            **{key: facts[key] for key in ("width", "height", "frames", "fps", "seconds", "sound")},
            "from": {key: before[key] for key in ("width", "height", "frames", "fps", "seconds")},
            "apart": off}, "said": said, "warnings": warnings, "also": [], "passing": bool(unread)}


def _lost(pairs: list[int], came: int, rate: float) -> list[str]:
    """What the answer says when the service sent other frames than it got: at which second one stands twice, or was left out."""
    odd = [n for n in range(1, len(pairs)) if pairs[n] - pairs[n - 1] != 1]
    if pairs[0] == 0 and not odd and came == len(pairs):
        return []
    where = f" One stands twice or is left out at {', '.join(f'{n / rate:.1f}' for n in odd[:4])} seconds." if odd else " One is left out at the start or the end."
    return [f"The service sent {came} frames for {len(pairs)}, or not the same ones. They were laid at their own moments again.{where} Look there before you use it."]


def _letters_kept(old: Path, new: Path, before: dict, now: dict, rate: float, even: str, many: int, pairs: list[int], folder: Path) -> tuple[small_letters.Kept | None, str, str]:
    """The small letters that are taken from the original, where they stand in words, and why they could not be looked after. The
    clip is paid for, so a reader that cannot be fetched, or that breaks, must not hold it back."""
    try:
        _reachable()
        lines, large = small_letters.looked_at(old, before, rate, even, many, folder, new, now, pairs)
    except (given.Unusable, RuntimeError, OSError, cv2.error) as fault:
        return None, "", _why(fault)
    return (small_letters.Kept(lines, large), small_letters.told(lines, before, rate), "") if lines or large else (None, "", "")


def _paired(old: Path, new: Path, before: dict, now: dict, even: str) -> tuple[list[int], float]:
    """Which frame of the answer belongs to each frame of the original, and how much darker the answer is as a whole (below 0, how
    much lighter). The service can lose a frame in the middle and fill up at the end. So the pairs are looked for frame by frame,
    and they leave their row only when the pictures say so for some frames. An answer that shows another film is refused."""
    size = change_clip._small((before["width"], before["height"]), 128)   # the light of yuv420p: as "gray", ffmpeg stretches one film and not the other
    ours, theirs = (np.stack([raw[:size[0] * size[1]].reshape(size[1], size[0]) for raw in change_clip._film(path, how, size)]).astype(np.int16)
                    for path, how in ((old, even + change_clip._plain(before, *size)), (new, change_clip._plain(now, *size))))
    many, came, ways = len(ours), len(theirs), range(-SHIFT, SHIFT + 1)
    unlike = np.full((many, len(ways)), np.inf, np.float32)
    for n in range(many):
        for k, way in enumerate(ways):
            if 0 <= n + way < came:
                gap = theirs[n + way] - ours[n]
                unlike[n, k] = np.abs(gap - np.median(gap)).mean()
    unlike[~np.isfinite(unlike).any(axis=1)] = 0   # past the end of a shorter answer its last frame stands once more
    row = _row(unlike)
    best = unlike[np.arange(many), row]
    if float(np.percentile(cv2.blur(np.where(np.isfinite(best), best, 0).astype(np.float32).reshape(-1, 1), (1, 9)), 95)) > 25:
        raise Unusable("the service sent another film, or one with a hole in it", "Report this fault. The paid file is kept.")
    pairs = [min(came - 1, max(0, n + ways[k])) for n, k in enumerate(row)]
    gap = (ours - theirs[pairs]).ravel()
    near = gap[np.abs(gap - np.median(gap)) < 6]
    return pairs, float(np.clip(near.mean() if near.size else 0.0, -8, 8))


def _row(unlike: np.ndarray) -> list[int]:
    """The way through the shifts of each frame that differs least, where every change of the shift has to be worth it."""
    many, ways = unlike.shape
    middle = ways // 2
    toll = 6 * (0.5 + float(np.median(unlike.min(axis=1))))
    cost = np.where(np.isfinite(unlike), unlike, 1e4)
    steps = toll * np.abs(np.arange(ways)[:, None] - np.arange(ways)[None, :])
    total, came = cost[0] + toll * 0.5 * np.abs(np.arange(ways) - middle), []
    for n in range(1, many):
        way = total[:, None] + steps
        came.append(way.argmin(axis=0))
        total = way.min(axis=0) + cost[n]
    k = int(total.argmin())
    row = [k]
    for back in reversed(came):
        row.append(k := int(back[k]))
    row = np.array(row[::-1])
    for start, end in zip(edges := [0, *(np.flatnonzero(np.diff(row)) + 1).tolist()], [*edges[1:], many]):   # and in each stretch the pictures have to say it clearly
        beside = row[start - 1] if start else middle
        if row[start] != beside and cost[np.arange(start, end), row[start:end]].mean() > 0.7 * cost[start:end, beside].mean():
            row[start:end] = beside
    return row.tolist()


def _redraw(old: Path, new: Path, out: Path, before: dict, now: dict, size: tuple[int, int], rate: float, even: str, many: int, pairs: list[int], light: float,
            kept: small_letters.Kept | None = None) -> None:
    """Write the new clip once more in the size that was asked for, each frame mended against the original's frame of the same
    number. The frames are counted and never joined by their time."""
    small = change_clip._within(before, SEEN if kept is None else LETTERS)
    ours, theirs = change_clip._film(old, even + change_clip._plain(before, *small), small), change_clip._film(new, change_clip._plain(now, *size), size)
    mend, held, taken = _Mend(small, size, light), {}, 0
    with subprocess.Popen([audio._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{size[0]}x{size[1]}",
                           "-r", change_clip._rate(rate), "-i", "-", "-vf", change_clip.NAMED, *change_clip.WEB, "-c:v", "libx264", "-preset", "medium", "-crf", "15",
                           "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as run:
        try:
            for n in range(many):
                while taken <= pairs[n]:
                    held[taken] = next(theirs)
                    taken += 1
                held = {m: one for m, one in held.items() if m >= pairs[n] - 2 * SHIFT}   # a row can go back by some frames
                here = next(ours)
                made = mend.frame(here, held[pairs[n]])
                run.stdin.write(made if kept is None else kept.into(n, np.frombuffer(made, np.uint8), here, small, size).tobytes())
            run.stdin.close()
        except BrokenPipeError:   # it stopped, and its number says so below
            pass
        finally:
            with contextlib.suppress(OSError):
                run.stdin.close()
            ours.close()
            theirs.close()
    if run.returncode:
        if shutil.disk_usage(out.parent).free < FULL:
            raise Unusable("this computer has too little room on its disk", "Free some GB, then make the same call again. The paid file is kept, and nothing is paid again.")
        raise RuntimeError("the finished film could not be written")


def _soft(plane: np.ndarray, wide: float) -> np.ndarray:
    return cv2.GaussianBlur(plane, (0, 0), wide)


def _from(plane: np.ndarray, low: float, high: float) -> np.ndarray:
    """0 below `low`, 1 above `high`, and even in between."""
    return np.clip((plane - low) / (high - low), 0, 1)


def _around(plane: np.ndarray, reach: int, wide: float) -> np.ndarray:
    return _soft(cv2.dilate(plane, np.ones((reach, reach), np.uint8)), wide)


class _Mend:
    """Takes out of each new frame what the original does not show. It goes forward through the film, one frame after the other."""

    def __init__(self, small: tuple[int, int], size: tuple[int, int], light: float):
        self.small, self.size, self.light = small, size, light
        self.past: deque[tuple[np.ndarray, np.ndarray]] = deque(maxlen=LEFT + CALM)   # the original's last frames, a little soft, and where they stood still

    def frame(self, old: np.ndarray, new: np.ndarray) -> bytes:
        """One frame, both as the bytes of yuv420p: the original at its small size, and the new one at its full size."""
        out, at, here = [], 0, 0
        for plane in range(3):
            (w, h), (wide, high) = ((side[0] >> (plane > 0), side[1] >> (plane > 0)) for side in (self.small, self.size))
            one = old[here:here + w * h].reshape(h, w).astype(np.float32)
            two = new[at:at + wide * high].reshape(high, wide)
            shrunk = cv2.resize(two, (w, h), interpolation=cv2.INTER_AREA)
            gap = one - shrunk
            if plane == 0:
                set_right, sure = self._light(one, gap)
            else:   # a tone has half the pixels, so this is two of the original's
                set_right, sure = _soft(gap, 1.0), cv2.resize(sure, (w, h), interpolation=cv2.INTER_AREA)
            large = cv2.resize(set_right, (wide, high), interpolation=cv2.INTER_CUBIC)
            if sure.any():   # the edge of a shadow is finer than the original's pixels, so there the new detail goes too
                fine = two - cv2.resize(shrunk, (wide, high), interpolation=cv2.INTER_CUBIC).astype(np.float32)
                large -= fine * cv2.resize(sure, (wide, high), interpolation=cv2.INTER_LINEAR)
            out.append(cv2.add(two, large, dtype=cv2.CV_8U).tobytes())
            at, here = at + wide * high, here + w * h
        return b"".join(out)

    def _light(self, old: np.ndarray, gap: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """What has to be added to the light of a frame, and where a shadow is so `sure` that its edge has to go too."""
        gap = gap - self.light
        broad = _around(_from(np.abs(_soft(gap, 2.2)), 4, 8), 5, 1.5)
        shadow, sure = self._shadow(old, gap)
        return self.light + _soft(gap, 1.6) * broad * (1 - shadow) + _soft(gap, 0.7) * shadow, sure

    def _shadow(self, old: np.ndarray, gap: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Where the difference has the shape of something that stood still a moment ago and has left, from 0 to 1."""
        now = _soft(old, 0.8)
        left, most, last = np.zeros_like(now), np.zeros_like(now), np.zeros_like(now)   # the largest step, and the latest one: a cut can lie before a caption
        for ago, (was, still) in enumerate(reversed(self.past), 1):
            if ago > LEFT:
                break
            step = (was - now) * still * min(1.0, (LEFT + 1 - ago) / 5)
            far = np.abs(step)
            more = far > most
            if ago > CALM:   # what the camera moves slowly has not left
                more &= np.abs(was - self.past[CALM - ago][0]) > 0.5 * far
            left[more], most[more] = step[more], far[more]
            late = more & (far > 10) & (last == 0)
            last[late] = step[late]
        calm = np.zeros_like(now) if len(self.past) < CALM else \
            (np.maximum(np.abs(now - self.past[-CALM // 2][0]), np.abs(now - self.past[-CALM][0])) < 4).astype(np.float32)
        self.past.append((now, calm))
        one = _soft(gap, 1.0)
        size = _soft(one * one, 5) + 0.5

        def alike(two: np.ndarray) -> np.ndarray:
            return np.abs(_soft(one * two, 5)) / np.sqrt(size * (_soft(two * two, 5) + 20))
        # An edge that only got crisper differs by the shape of itself, and that is no shadow.
        shape = np.maximum(alike(_soft(left, 1.0)), alike(_soft(last, 1.0)))
        shape *= 1 - _from(alike(3 * (now - _soft(now, 1.5))) - shape, 0, 0.2)
        there, clear = _from(most, 10, 20), _from(np.abs(_soft(gap, 1.5)), 1.5, 3.5)
        return _around(there * _from(shape, 0.3, 0.6), 7, 2), _around(there * clear * _from(shape, 0.6, 0.8), 5, 1.5)


def _apart(old: Path, out: Path, before: dict, facts: dict, even: str, many: int) -> float:
    """`upscale.apart` for the frame that differs most, among some that are spread over the clip."""
    size, looks = change_clip._within(before, SEEN), set(np.linspace(0, many - 1, min(LOOKS, many)).astype(int).tolist())
    films = ((raw.reshape(3, size[1], size[0]).transpose(1, 2, 0) for n, raw in enumerate(change_clip._film(path, how, size, "yuv444p")) if n in looks)
             for path, how in ((old, even + change_clip._plain(before, *size)), (out, change_clip._plain(facts, *size))))
    return round(max(upscale.apart(np.ascontiguousarray(one), np.ascontiguousarray(two)) for one, two in zip(*films)), 1)
