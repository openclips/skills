"""The live test of one Agent Tool: run it on fixed files, measure what came out, and write a report (ADR-0017).

    python tools/agent_tool_test.py upscale-image <folder> --ceiling 30 --said "<the words of the person who pays>"

`<folder>/input/cases.yaml` lists the files: `{id, file, shows, counted, args}`, `asks` for one that the tool has to ask
about, and `touches` and `light` where a tool changes a part. The script calls the command as a person's
agent does, says yes to each live price as long as the sum stays under the ceiling, and measures the finished files with
code of its own. It costs credits, except for files that were paid for before. It writes `output/`, `report.json` and
`report.md`. The column `looked at` stays open: a person or a fresh agent fills it in `eyes.yaml` ({id: words}) and runs
the script again, which pays nothing.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:   # it is started as a file, and measures with the face finder of the platform
    sys.path.insert(0, str(ROOT))
SOURCES = (ROOT / "packs" / "agent-tools", ROOT / "drafts" / "agent-tools")


def _run(*words: str) -> bytes:
    return subprocess.run([str(w) for w in words], capture_output=True, check=True, stdin=subprocess.DEVNULL).stdout


def _is_film(path: Path) -> bool:
    return path.suffix.lower() in (".mp4", ".mov")


@lru_cache(maxsize=64)
def _film(path: Path) -> dict:
    """What ffprobe says of a clip, with its frames counted one by one."""
    found = json.loads(_run("ffprobe", "-v", "error", "-count_frames", "-show_entries",
                            "stream=codec_type,width,height,nb_read_frames,r_frame_rate,duration", "-of", "json", path))["streams"]
    film = next(s for s in found if s["codec_type"] == "video")
    over, under = film["r_frame_rate"].split("/")
    return {"width": film["width"], "height": film["height"], "frames": int(film["nb_read_frames"]), "fps": int(over) / int(under),
            "sound": any(s["codec_type"] == "audio" for s in found)}


def _picture(path: Path) -> np.ndarray:
    """A picture as it is shown: upright, with its transparency."""
    raw = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if raw is not None and raw.ndim == 3 and raw.shape[2] == 4:
        return raw
    return cv2.imread(str(path), cv2.IMREAD_COLOR)


def _frames(path: Path, wanted: list[int]) -> list[np.ndarray]:
    film, out = cv2.VideoCapture(str(path)), []
    for n in range(max(wanted) + 1):
        ok, frame = film.read()
        if ok and n in wanted:
            out.append(frame)
    return out


def _pairs(old: Path, new: Path) -> list[tuple[np.ndarray, np.ndarray]]:
    """The two pictures, or eight pairs of frames spread over two clips."""
    if not _is_film(old):
        return [(_picture(old)[:, :, :3], _picture(new)[:, :, :3])]
    frames = _film(old)["frames"]
    wanted = [round(n * (frames - 1) / 7) for n in range(8)]
    return list(zip(_frames(old, wanted), _frames(new, wanted)))


def _size(path: Path) -> tuple[int, int]:
    if _is_film(path):
        film = _film(path)
        return film["width"], film["height"]
    return _picture(path).shape[1], _picture(path).shape[0]


# --- the measured checks, by their id in the data file. Each gets the original, the result and the case, and gives
# (passed, what was measured), or None when it does not apply

def png_alpha(old, new, case):
    if case["args"].get("ground", "transparent") != "transparent":
        return None
    made = _picture(new)
    if made.shape[2] != 4:
        return False, "no transparency"
    alpha = made[:, :, 3]
    return bool((alpha == 0).any() and (alpha == 255).any()), f"{(alpha == 0).mean():.1%} clear, {(alpha == 255).mean():.1%} solid"


def same_size(old, new, case):
    return _size(old) == _size(new), f"{' x '.join(map(str, _size(new)))}, the photo has {' x '.join(map(str, _size(old)))}"


def subject_found(old, new, case):
    made = _picture(new)
    if made.shape[2] != 4:
        return None
    share = float((made[:, :, 3] > 127).mean())
    return 0.01 <= share <= 0.95, f"{share:.1%} of the picture"


def pixels_kept(old, new, case):
    photo, made = _picture(old), _picture(new)
    if made.shape[2] != 4 or photo.shape[:2] != made.shape[:2]:
        return None
    solid = made[:, :, 3] == 255
    apart = np.abs(made[:, :, :3][solid].astype(int) - photo[:, :, :3][solid].astype(int))
    return bool(apart.size and apart.max() <= 2), f"largest difference {int(apart.max()) if apart.size else -1} of 255"


def ground_exact(old, new, case):
    ground = case["args"].get("ground", "transparent")
    if ground == "transparent":
        return None
    made = _picture(new)
    code = "FFFFFF" if ground == "white" else ground.lstrip("#")
    want = np.array([int(code[i:i + 2], 16) for i in (4, 2, 0)])
    exact = (made[:, :, :3] == want).all(axis=2)
    other = np.abs(made[:, :, :3].astype(int) - want).max(axis=2) > 4   # the subject, also a white one on white, and the darker part of its shadow
    rows, columns = np.flatnonzero(other.any(axis=1)), np.flatnonzero(other.any(axis=0))
    if not rows.size:
        return False, "nothing stands on the ground"
    # A soft shadow reaches a little beyond the subject. Outside of that, every pixel is the ground.
    room = int((rows[-1] - rows[0]) * 0.3)
    away = np.ones(exact.shape, bool)
    away[max(0, rows[0] - 2):rows[-1] + room, max(0, columns[0] - room):columns[-1] + room] = False
    if not away.any():
        return None
    return bool(exact[away].all()), f"{exact[away].mean():.2%} of the pixels away from the subject and its shadow are #{code.upper()}"


def size_reached(old, new, case):
    want = {"1080p": 1080, "2k": 1440, "4k": 2160}[case["args"].get("size", "1080p")]
    return min(_size(new)) >= want * 0.99, f"{' x '.join(map(str, _size(new)))}, the short side was to be {want}"


def same_shape(old, new, case):
    one, two = (w / h for w, h in (_size(old), _size(new)))
    return abs(two / one - 1) <= 0.005, f"{two:.4f}, the original has {one:.4f}"


def same_picture(old, new, case):
    """Colour and shape in each of 144 parts: a part that was drawn anew, moved or tinted shows, and noise that was cleaned does not."""
    worst = 0.0
    for one, two in _pairs(old, new):
        height, width = one.shape[:2]
        soft = max(1.0, min(height, width) / 240)
        apart = np.abs(cv2.GaussianBlur(cv2.resize(two, (width, height), interpolation=cv2.INTER_AREA), (0, 0), soft).astype(float)
                       - cv2.GaussianBlur(one, (0, 0), soft).astype(float)).mean(axis=2)
        worst = max(worst, float(cv2.resize(apart, (12, 12), interpolation=cv2.INTER_AREA).max()))
    return worst <= 8, f"the part that differs most is {worst:.1f} of 255 away"


def edges_clean(old, new, case):
    """The outermost lines on each side against the same lines of the original, enlarged."""
    worst = 0.0
    for one, two in _pairs(old, new):
        height, width = two.shape[:2]
        apart = (two.astype(float) - cv2.resize(one, (width, height), interpolation=cv2.INTER_CUBIC).astype(float)).mean(axis=2)
        deep = max(2, round(min(height, width) * 0.02))
        inside = apart[deep:-deep, deep:-deep].mean()
        for lines in (apart[:deep], apart[-deep:], apart[:, :deep].T, apart[:, -deep:].T):
            worst = max(worst, float(np.abs(lines.mean(axis=1) - inside).max()))
    return worst <= 8, f"the outer line that differs most is {worst:.1f} of 255 away"


def same_frames(old, new, case):
    if not _is_film(old):
        return None
    one, two = _film(old), _film(new)
    return one["frames"] == two["frames"] and abs(one["fps"] - two["fps"]) < 0.01, \
        f"{two['frames']} at {two['fps']:.2f} a second, the original has {one['frames']} at {one['fps']:.2f}"


def same_length(old, new, case):
    if not _is_film(old):
        return None
    one, two = (float(_run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p)) for p in (old, new))
    return abs(one - two) <= 0.1, f"{two:.2f} s, the original has {one:.2f} s"


def sound_kept(old, new, case):
    if not _is_film(old) or not _film(old)["sound"]:
        return None
    if not _film(new)["sound"]:
        return False, "no sound"
    one, two = (np.frombuffer(_run("ffmpeg", "-v", "error", "-i", p, "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"), np.int16).astype(float)
                for p in (old, new))
    n = min(one.size, two.size)
    like = float(np.corrcoef(one[:n], two[:n])[0, 1]) if n and one[:n].any() and two[:n].any() else 0.0
    return like > 0.99 and abs(one.size - two.size) < 1600, f"{like:.3f} alike, sample by sample"


def _shapes(path: Path, width: int = 320) -> np.ndarray:
    """The fine shapes of every frame, without broad light and colour."""
    film, out = cv2.VideoCapture(str(path)), []
    while True:
        ok, frame = film.read()
        if not ok:
            return np.stack(out)
        grey = cv2.cvtColor(cv2.resize(frame, (width, round(width * frame.shape[0] / frame.shape[1])), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        grey = grey.astype(np.float32)
        out.append(cv2.GaussianBlur(grey, (0, 0), 0.7) - cv2.GaussianBlur(grey, (0, 0), 5))


def _as_shown(path: Path, wanted: list[int]) -> list[np.ndarray]:
    """Frames in the colours that a player shows. OpenCV reads a clip that does not name its colours in another way than
    one that does, and the two then seem to differ."""
    film = json.loads(_run("ffprobe", "-v", "error", "-select_streams", "V:0", "-show_entries", "stream=width,height,color_space", "-of", "json", path))["streams"][0]
    named, (width, height) = film.get("color_space"), _size(path)
    matrix = named if named not in (None, "unknown", "reserved") else "bt709" if min(film["width"], film["height"]) >= 720 else "smpte170m"
    picks = "+".join(f"eq(n,{n})" for n in wanted)
    raw = _run("ffmpeg", "-v", "error", "-i", path, "-map", "0:V:0", "-vf", f"select='{picks}',scale={width}:{height}:in_color_matrix={matrix}",
               "-fps_mode", "passthrough", "-f", "rawvideo", "-pix_fmt", "bgr24", "-")
    return list(np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3))


def _lights(old: Path, new: Path) -> list[np.ndarray] | None:
    """The light of every frame of both films at the original's size, or None when they do not have the same number of them."""
    width, height = _size(old)
    width, height = width // 2 * 2, height // 2 * 2
    out = []
    for path in (old, new):
        raw = np.frombuffer(_run("ffmpeg", "-v", "error", "-i", path, "-map", "0:V:0", "-vf", f"scale={width}:{height}:flags=area,format=yuv420p", "-fps_mode", "passthrough",
                                 "-f", "rawvideo", "-"), np.uint8).reshape(-1, height * width * 3 // 2)
        out.append(raw[:, :height * width].reshape(-1, height, width))
    return out if len(out[0]) == len(out[1]) else None


def no_shadow(old, new, case):
    """What stood still in the original and then left, such as a caption, against what the new film differs by there: a
    shadow has its shape. Measured in parts of a tenth of the shorter side. On four clips of 25 December 2026 with
    captions the worst one in a hundred of the service's own answer had 5.8 to 6.7 of 255, and the repaired films had 2.3 to 3.7.
    A faint one on a short moment passes, so look at the frames in which a caption changes."""
    if not _is_film(old):
        return None
    if (films := _lights(old, new)) is None:
        return False, "another number of frames"
    one, two = ([cv2.GaussianBlur(frame.astype(np.float32), (0, 0), 1) for frame in film] for film in films)
    side, found = max(16, min(one[0].shape) // 10), []
    for n in range(8, len(one)):
        for ago in (3, 5):
            left, gap = one[n - ago] - one[n], two[n] - one[n]
            stood = np.abs(one[n - ago] - one[n - ago - 3]) < 4
            for y in range(0, left.shape[0] - side + 1, side):
                for x in range(0, left.shape[1] - side + 1, side):
                    here = np.s_[y:y + side, x:x + side]
                    if (np.abs(left[here]) > 25).mean() < 0.1 or stood[here].mean() < 0.8:
                        continue
                    a, b = left[here] - left[here].mean(), gap[here] - gap[here].mean()
                    like = float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-3))
                    found.append(abs(like) * float(b.std()) if abs(like) > 0.5 else 0.0)
    if not found:
        return None
    worst = float(np.percentile(found, 99))
    return worst <= 4.5, f"{worst:.1f} of 255 in the shape of what had left, the worst one in a hundred of {len(found)} parts"


def steady(old, new, case):
    """Where the original stands still for five frames, how much the new film moves from one frame to the next. The service's
    own answers of 25 December 2026 had 0.4 to 0.6 of 255, and the true large films 0.5 to 0.7."""
    if not _is_film(old):
        return None
    if (films := _lights(old, new)) is None:
        return False, "another number of frames"
    one, two = ([cv2.GaussianBlur(frame.astype(np.float32), (0, 0), 1) for frame in film] for film in films)
    moves = []
    for n in range(4, len(one)):
        still = np.max([np.abs(one[n - ago] - one[n]) for ago in range(1, 5)], axis=0) < 1.5
        if still.mean() > 0.01:
            moves.append(float(np.abs(two[n] - two[n - 1])[still].mean()))
    if not moves:
        return None
    return float(np.mean(moves)) <= 0.8, f"{np.mean(moves):.2f} of 255 from one frame to the next, at most {max(moves):.2f}"


def letters_right(old, new, case):
    """The small lines that can be read in the original, read again at the same place in the new film. The reader is the one of
    the platform, and the comparison is this script's own. A line of up to 20 pixels counts when it is read surely in the
    original, with four letters or more, or with a number. Letters may differ a little, because the reader errs too. A number
    has to be the same sign by sign, with its point, its percent and its currency, and one that is not is a fault by itself. A smudge
    that became a word is not seen here. Without the reader eyes decide."""
    import difflib

    from adapters import given, reader

    if not _is_film(old):
        return None
    if _film(old)["frames"] != _film(new)["frames"]:
        return False, "another number of frames"

    def parts(text: str) -> tuple[str, list[str]]:
        number = r"[^\w\s]*\d(?:[\d.,:/]*\d)?[^\w\s]*"
        return re.sub(r"\W", "", re.sub(number, "", text)).casefold(), re.findall(number, text)
    wanted = [round(n * (_film(old)["frames"] - 1) / 23) for n in range(24)]
    alike, wrong, numbers = 0, [], []
    try:
        for n, one, two in zip(wanted, _as_shown(old, wanted), _as_shown(new, wanted)):
            for corners in reader._found(one, 2240):
                if np.linalg.norm(corners[3] - corners[0]) > 27:   # with the air that the reader leaves around a line
                    continue
                (was, sure), (now, _) = reader.spelled(one, corners), reader.spelled(two, np.float32(corners * two.shape[1] / one.shape[1]))
                (letters, figures), (other, others) = parts(was), parts(now)
                if sure < 0.7 or len(letters) < 4 and not (figures and len(was) >= 2):
                    continue
                if figures != others:
                    numbers.append(f"{was!r} > {now!r} in frame {n}")
                elif difflib.SequenceMatcher(None, letters, other, autojunk=False).ratio() >= 0.85:
                    alike += 1
                else:
                    wrong.append(f"{was!r} > {now!r} in frame {n}")
    except given.Unusable:
        return None
    every = alike + len(wrong) + len(numbers)
    if not every:
        return None
    said = f": {(numbers + wrong)[:4]}" if numbers or wrong else ""
    return not numbers and len(wrong) <= 0.1 * every, f"{len(wrong) + len(numbers)} of {every} small lines are read as something else, {len(numbers)} of them in a number{said}"


def in_step(old, new, case):
    """Each frame is held against the original's frames around it. One that is clearly nearer to another moment is out of
    step. A film that was only stretched evenly has such frames at every place where one stands twice."""
    one, two = _shapes(old), _shapes(new)
    if len(one) != len(two):
        return False, f"{len(two)} frames, the original has {len(one)}"
    late = []
    for n, frame in enumerate(two):
        unlike = {m: float(np.minimum(np.abs(frame - one[m]), 12).mean()) for m in range(max(0, n - 3), min(len(one), n + 4))}
        if unlike[n] > 1.3 * min(unlike.values()) + 0.05:
            late.append(n)
    # A still picture has no moment, and grain decides there. One in a hundred is left to it, but no two in a row.
    return len(late) <= len(one) / 100 and not any(b - a == 1 for a, b in zip(late, late[1:])), f"{len(late)} of {len(one)} frames out of step{f': {late[:8]}' if late else ''}"


def rest_kept(old, new, case):
    """What the change did not touch. A case says before the run what the change may do: `touches`, the most of the picture
    that it may cover, such as 0.3, and `light: true` when it may alter the light on everything, such as a new room.
    The rest is measured part by part, away from the change:
    - its detail: in how many parts that hold something to see it is another one, such as a clock with another time
    - its colour: in how many parts that show the very same thing it moved by more than 5 (Delta E)
    The limits lie between results that were looked at on 25 December 2026. Other detail: good ones had 0 and 0.3 percent,
    two with rain and shaken water 2, and one with new words on a phone 13. Colour: five good ones had at most 1.6 percent, and a tin that became more orange 5.4.
    A large title that became another one counts as covered by the change, so `touches` has to be tight, and eyes decide."""
    may, most, alike, shift = case.get("touches", 0.5), 0.0, [], []
    wanted = [round(n * (_film(old)["frames"] - 1) / 11) for n in range(12)]
    for one, two in zip(_as_shown(old, wanted), _as_shown(new, wanted)):
        height, width = one.shape[:2]
        two, soft = cv2.resize(two, (width, height), interpolation=cv2.INTER_AREA), min(height, width) / 90
        colour = [cv2.cvtColor(cv2.GaussianBlur(f.astype(np.float32) / 255, (0, 0), soft), cv2.COLOR_BGR2LAB) for f in (one, two)]
        moved = colour[1] - colour[0]
        touched = np.linalg.norm(moved, axis=2) > 12
        most = max(most, float(touched.mean()))
        # A tint may not hide as a part of the change, so colour is judged up to where it is another one altogether, and
        # detail only where not even a channel of the colour moved.
        apart = np.abs(cv2.GaussianBlur(one, (0, 0), soft).astype(float) - cv2.GaussianBlur(two, (0, 0), soft)).max(axis=2)
        beside, near = (cv2.dilate(found.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=round(soft * 2)) > 0 for found in (touched, apart > 12))
        fine = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in (one, two)]
        fine = [cv2.GaussianBlur(f, (0, 0), 1) - cv2.GaussianBlur(f, (0, 0), 6) for f in fine]
        side = max(24, min(height, width) // 15)
        for y in range(0, height - side + 1, side // 2):
            for x in range(0, width - side + 1, side // 2):
                here = np.s_[y:y + side, x:x + side]
                strong = fine[0][here].std()
                if beside[here].any() or strong <= 4:
                    continue
                like = float(np.corrcoef(fine[0][here].ravel(), fine[1][here].ravel())[0, 1])
                if strong > 12 and not near[here].any():
                    alike.append(like)
                if like > 0.9:
                    shift.append(float(np.linalg.norm(moved[here].reshape(-1, 3).mean(axis=0))))
    other, tinted = (float(np.mean(found)) if len(found) else 0.0 for found in (np.array(alike) < 0.8, np.array(shift) > 5))
    said = f"the change covers up to {most:.0%} of the picture. {other:.1%} of {len(alike)} other parts hold other detail, and {tinted:.1%} of {len(shift)} have another colour"
    if case.get("light"):
        said += ". The colour is not judged, because the light may change"
    if len(alike) + len(shift) < 20 and most <= may:
        return None   # too little is left that could be compared, so eyes decide
    return most <= may and other <= 0.05 and (tinted <= 0.03 or bool(case.get("light"))), said


# --- captions: read from the drawn pixels, from the SRT and from `truth/`, and not from what the tool says of itself

def _cues(new: Path) -> list[dict]:
    """The lines of the SRT beside a video, with their seconds."""
    def second(text: str) -> float:
        hours, minutes, rest = text.replace(",", ".").split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(rest)
    out = []
    for block in re.split(r"\n\s*\n", new.with_suffix(".srt").read_text(encoding="utf-8-sig").strip()):
        _, times, *text = block.splitlines()
        start, end = times.split(" --> ")
        out.append({"start": second(start), "end": second(end), "text": " ".join(text), "lines": text})
    return out


def _plain(text: str) -> list[str]:
    return re.sub(r"[^\w%€$£&]+", " ", text.lower().replace("'", "").replace("’", "")).split()


def _truth(old: Path, case: dict, times: bool = False) -> list[dict] | None:
    """The spoken words, with their times where the test folder has them. With `times` only those that have some."""
    path = old.parent.parent / "truth" / f"{case['id']}.words.json"
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    if times or not (path := path.with_name(f"{case['id']}.txt")).is_file():
        return None
    return [{"word": word} for line in path.read_text(encoding="utf-8").splitlines() for word in re.sub(r"^\w+: ", "", line).split()]


def _names(case: dict) -> list[str]:
    return [name.split("=")[-1].strip() for name in str(case["args"].get("names") or "").split(",") if name.strip()]


def words_right(old, new, case):
    """Every name as it was given, and no other word than the spoken ones. What differs is listed for the person who looks:
    a price in digits is no fault where the speaker said it in words, and the script cannot tell."""
    import difflib

    said, text = _plain(" ".join(cue["text"] for cue in _cues(new))), " ".join(cue["text"] for cue in _cues(new))
    lost = [name for name in _names(case) if name not in text]
    if (truth := _truth(old, case, times=True)) is None:
        return not lost, (f"names missing: {lost}. " if lost else "every name is there. ") + "No spoken words to compare with"
    spoken = _plain(" ".join(word["word"] for word in truth))
    apart = [f"{' '.join(spoken[a:b]) or '-'} > {' '.join(said[c:d]) or '-'}"
             for what, a, b, c, d in difflib.SequenceMatcher(None, spoken, said, autojunk=False).get_opcodes() if what != "equal"]
    return not lost and len(apart) <= len(spoken) * 0.05, (f"names missing: {lost}. " if lost else "") + (f"differs: {'; '.join(apart)}" if apart else "word for word")


def words_on_time(old, new, case):
    """The start of each caption against the sound of its first word."""
    if (truth := _truth(old, case, times=True)) is None:
        return None
    late, at = [], 0
    for cue in _cues(new):
        first = (_plain(cue["text"]) or [""])[0]
        near = [n for n in range(at, len(truth)) if (_plain(truth[n]["word"]) or [""])[0] == first and abs(truth[n]["start"] - cue["start"]) < 1.5]
        if near:
            n = min(near, key=lambda n: abs(truth[n]["start"] - cue["start"]))
            late, at = [*late, cue["start"] - truth[n]["start"]], n + 1
    if not late:
        return False, "no caption could be matched to a spoken word"
    return max(map(abs, late)) <= 0.2, f"{len(late)} captions, {min(late):+.2f} to {max(late):+.2f} s from the sound"


def _drawn(old: Path, new: Path, seconds: list[float]) -> list[tuple[float, np.ndarray, np.ndarray]]:
    """At each second: the original frame, and where the new one differs from it more than a second compression does."""
    fps = _film(old)["fps"]
    wanted = sorted({round(second * fps) for second in seconds})
    out = []
    for n, one, two in zip(wanted, _frames(old, wanted), _frames(new, wanted)):
        apart = cv2.morphologyEx((np.abs(one.astype(int) - two).max(axis=2) > 48).astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        out.append((n / fps, one, apart))
    return out


def srt_matches(old, new, case):
    """Something is drawn in the middle of each line of the SRT, and nothing in the gaps between them."""
    cues = _cues(new)
    long = _film(old)["frames"] / _film(old)["fps"]
    edges = [0.0, *(edge for cue in cues for edge in (cue["start"], cue["end"])), long]
    gaps = [(a + b) / 2 for a, b in zip(edges[::2], edges[1::2]) if b - a > 0.4]
    empty = [f"{at:.1f}" for at, _, drawn in _drawn(old, new, [(cue["start"] + cue["end"]) / 2 for cue in cues]) if drawn.sum() < 60]
    full = [f"{at:.1f}" for at, _, drawn in (_drawn(old, new, gaps) if gaps else []) if drawn.sum() > 60]
    return not empty and not full, f"{len(cues)} lines and {len(gaps)} gaps" + (f", nothing drawn at {empty}" if empty else "") + (f", something drawn at {full}" if full else "")


def _both(old: Path, new: Path):
    """Every frame of two films side by side, with its number: the original, the new one, and what was drawn on it."""
    films, n = [cv2.VideoCapture(str(path)) for path in (old, new)], 0
    while True:
        (ok, one), (fine, two) = [film.read() for film in films]   # once for each frame: read inside a condition, a film runs at twice its speed
        if not (ok and fine):
            return
        yield n, one, np.abs(one.astype(np.int16) - two).max(axis=2) > 48
        n += 1


SURE, SURE_SMALL = 0.82, 0.93   # how sure the face finder has to be, and how sure of a face lower than a tenth of the picture


def _on_mouths(old: Path, new: Path) -> list[float]:
    """The seconds at which something is drawn on a mouth, looked at in every frame: by the corners of the mouth that the
    face finder gives, and only where it is sure of a face, because a hand under a chin looks like half of one, and a
    lantern or the back of a head like a small one. True faces in the test films have 0.9 and more, seen from the side 0.8.
    A face that moves fast is not found, so the eye of the person who looks is still needed."""
    from adapters import face

    fps, hit, finder = _film(old)["fps"], [], None
    for n, one, drawn in _both(old, new):
        if drawn.sum() > 60:
            small = min(1.0, 480 / one.shape[1])
            look = cv2.resize(one, None, fx=small, fy=small, interpolation=cv2.INTER_AREA)
            finder = finder or cv2.FaceDetectorYN.create(str(face.model_path()), "", (look.shape[1], look.shape[0]), 0.6, 0.3, 50)
            finder.setInputSize((look.shape[1], look.shape[0]))
            for found in (finder.detect(look)[1] if finder.detect(look)[1] is not None else ()):
                if found[14] < (SURE if found[3] >= 0.09 * look.shape[0] else SURE_SMALL):
                    continue
                left, right, height = found[10:12] / small, found[12:14] / small, found[3] / small
                reach = height * 0.07   # lips reach about this far above and below the line between their corners
                x0, x1 = sorted((left[0], right[0]))
                y0, y1 = min(left[1], right[1]) - reach, max(left[1], right[1]) + reach
                if drawn[int(max(0, y0)):int(max(0, y1)), int(max(0, x0)):int(max(0, x1))].sum() > 30:
                    hit.append(n / fps)
                    break
    return [at for at in hit if any(abs(at - other - step / fps) < 0.5 / fps for other in hit for step in (1, -1))]   # one frame alone is a blur that looks like a face


def safe_place(old, new, case):
    """No drawn pixel where TikTok or Reels lay something over an upright video, and none on a mouth in any frame."""
    wide, high = _size(old)
    zone = [0.04, 0.04, 0.96, 0.96]
    if high / wide > 1.7:   # the box that both keep free, from packs/sizes
        boxes = [yaml.safe_load((ROOT / "packs" / "sizes" / f"{name}.yaml").read_text(encoding="utf-8"))["sizes"] for name in ("tiktok", "instagram")]
        free = [next(size["safe"] for size in one.values() if size["px"] == [1080, 1920]) for one in boxes]
        zone = [max(b[0] for b in free) / 1080, max(b[1] for b in free) / 1920, min(b[2] for b in free) / 1080, min(b[3] for b in free) / 1920]
    out = []
    for at, _, drawn in _drawn(old, new, [(cue["start"] + cue["end"]) / 2 for cue in _cues(new)]):
        rows, columns = np.nonzero(drawn)
        if not rows.size:
            continue
        box = np.percentile(columns, 0.5) / wide, np.percentile(rows, 0.5) / high, np.percentile(columns, 99.5) / wide, np.percentile(rows, 99.5) / high
        if box[0] < zone[0] - 0.01 or box[1] < zone[1] - 0.01 or box[2] > zone[2] + 0.01 or box[3] > zone[3] + 0.01:
            out.append(f"{at:.1f} s ({', '.join(f'{edge:.2f}' for edge in box)})")
    mouths = _on_mouths(old, new)
    return not out and not mouths, "inside" if not out and not mouths else " ".join(filter(None, (
        f"outside the free box at {'; '.join(out)}." if out else "",
        f"on a mouth in {len(mouths)} frames, at {', '.join(sorted({f'{at:.2f}' for at in mouths}, key=float)[:8])} s." if mouths else "")))


@lru_cache(maxsize=64)
def _cuts(old: Path) -> list[float]:
    """The seconds at which a new shot begins, by the picture alone: the light and the shapes are other ones from one
    frame to the next, and they are not on the way for longer (a whip) and are not the same shapes in another light (a flash)."""
    fps, film, last, light, shape, lines = _film(old)["fps"], cv2.VideoCapture(str(old)), None, [0.0], [1.0], []
    while (got := film.read())[0]:
        small = cv2.resize(got[1], (64, 64), interpolation=cv2.INTER_AREA).astype(np.float32)
        grey = small.mean(axis=2)
        fine = (grey - cv2.blur(grey, (9, 9))).ravel()
        if last is not None:
            light.append(float(np.abs(small - last[0]).mean()))
            shape.append(float(fine @ last[1] / (np.linalg.norm(fine) * np.linalg.norm(last[1]) + 1e-3)))
        last = small, fine
        lines.append((fine / (np.linalg.norm(fine) + 1e-3)).astype(np.float16))
    same = lambda a, b: float(lines[a].astype(float) @ lines[b].astype(float)) > 0.8   # noqa: E731
    back = lambda n: any(same(n - 1, k) for k in range(n + 1, min(n + 9, len(lines)))) or any(same(n, k) for k in range(max(0, n - 9), n - 1))   # noqa: E731
    return [n / fps for n in range(1, len(shape)) if light[n] > 6 and shape[n] < 0.3
            and any(side and min(side) > shape[n] + 0.45 for side in (shape[max(1, n - 3):n], shape[n + 1:n + 4])) and not back(n)]


BLINK_S = 0.3     # Netflix wants two frames or half a second between two subtitles. Shorter than this a person sees a flicker
INSIDE_S = 1.0    # inside a sentence no pause up to this long may be empty


def no_blank_frames(old, new, case):
    """No frame without words that flickers or falls inside a sentence or a caption, looked at in every frame, and no
    caption that stands for a frame or three only on the other side of a cut."""
    fps = _film(old)["fps"]
    full = [int(cv2.morphologyEx(drawn.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)).sum()) > 60 for _, _, drawn in _both(old, new)]
    cues, truth, found = _cues(new), _truth(old, case), []
    words = [n for n, drawn in enumerate(full) if drawn]
    n = words[0] if words else len(full)
    while words and n < words[-1]:
        if full[n]:
            n += 1
            continue
        end = next(k for k in range(n, len(full)) if full[k])
        start_s, end_s = n / fps, end / fps
        inside = any(cue["start"] + 1.5 / fps < start_s and end_s < cue["end"] - 0.5 / fps for cue in cues)
        before = [w["word"] for w in truth if w["start"] < start_s] if truth and "start" in truth[0] else [cue["text"] for cue in cues if cue["start"] < start_s]
        running = bool(before) and not re.search(r"[.?!…][\"”»']*$", before[-1])
        if inside or end_s - start_s < BLINK_S or (running and end_s - start_s < INSIDE_S):
            found.append(f"no words at {start_s:.2f} to {(end - 1) / fps:.2f} s" + (", inside a caption" if inside else ", inside a sentence" if running else ""))
        n = end
    for cue in cues:
        found += [f"{cue['text'][:24]!r} stands {round((cut - cue['start']) * fps)} frames over the shot before the cut at {cut:.2f} s"
                  for cut in _cuts(old) if 0.5 / fps < cut - cue["start"] < 3.6 / fps]
    return not found, "; ".join(found) or f"{len(full)} frames, none empty between words"


# What people can read. Netflix allows 20 characters a second for adults and no subtitle under 5/6 of a second
# (partnerhelp.netflixstudios.com, articles 217350977 and 215758617). In a study with 12, 16 and 20 characters a second
# viewers followed all three (Szarkowska and Gerber-Moron, PLOS ONE 2018, 0199331), and nobody tested more. The person who
# looked at the live tests could read 22, called 25 the border, and could not read 27.5 and 29.6.
FASTEST, SHORTEST_S = 24.0, 0.8


def reads_in_time(old, new, case):
    """Every caption stands long enough for its length. Spaces and signs count, as they do in the rules for subtitles."""
    fast = [f"{cue['start']:.2f} s {cue['text']!r}: {len(cue['text']) / (cue['end'] - cue['start']):.1f} characters a second, {cue['end'] - cue['start']:.2f} s"
            for cue in _cues(new) if len(cue["text"]) / max(0.01, cue["end"] - cue["start"]) > FASTEST or cue["end"] - cue["start"] < SHORTEST_S]
    return not fast, "; ".join(fast) or f"none over {FASTEST:g} characters a second or under {SHORTEST_S:g} s"


# --- what must not be torn apart. Netflix: a noun and its article or adjective, a first and a last name, a verb and its
# subject pronoun, its auxiliary, its negation or its preposition. The lists are only for this test, and not the tool's own.
_HOLDS = {   # words that cannot stand at the end of a line, because what they need comes next
    "en": "a an the my your his her its our their this these those of to in on at by for with from into over under about and or but nor so if that because as than "
          "when while where who which what how why whose i we he she they i'm we're they're you're he's she's it's don't doesn't didn't can't won't can will "
          "would could should must may might very too not no every some any one's until before after",
    "es": "un una unos unas el la los las lo mi mis tu tus su sus nuestro nuestra este esta estos estas ese esa de del a al en con por para sin sobre entre desde "
          "hasta y e o u ni pero que si como cuando donde quien cual cuánto cuánta cuántos cuántas qué cómo cuándo dónde quién cuál porque aunque muy más no se me te "
          "le les nos os yo él ella ellos nosotros cada aún aun",
    "de": "der die das den dem des ein eine einen einem einer eines mein meine meinen meinem meiner meines dein deine deinen deinem deiner sein seine seinen seinem "
          "seiner ihr ihre ihren ihrem ihrer unser unsere unseren unserem unserer kein keine keinen keinem keiner dieser diese dieses diesen diesem in im an am auf "
          "aus bei mit nach von vom vor zu zum zur für über unter ohne durch gegen um und oder aber denn weil dass wenn als ob wie was wer wo wann warum ich du er wir "
          "nicht sehr zu jede jeder jedes jeden jedem",
}
_BACK = {"en": "of", "es": "de del", "de": ""}                    # a caption that opens with one has left its noun behind
_AFTER_NOUN = {"es": "bueno buena buenos buenas malo mala nuevo nueva viejo vieja grande grandes pequeño pequeña mejor peor mismo misma solo sola blanco blanca "
                     "negro negra rojo roja largo larga fresco fresca caliente frío fría propio propia"}
_ADVERBS = {"en": "last first just never always still only really even ever also then now", "es": "ya nunca siempre todavía también solo casi", "de": "schon noch nie immer auch nur"}
_PRONOUNS = {"en": "i you he she it we they", "es": "yo tú él ella nosotros ellos ellas", "de": "ich du er sie es wir ihr"}
_ARTICLES = {"en": "a an the my your his her its our their this that these those", "es": "un una el la los las mi tu su este esta ese esa",
             "de": "der die das den dem des ein eine einen einem einer mein meine meinen meinem meiner sein seine ihr ihre ihren ihrem unser unsere"}
_ADJECTIVE = {"en": r"(old|new|big|small|good|best|same|whole|first|last|next|wrong|right|quiet|little|long|short|great|own|only|other|single|night|\w+(ic|al|ous|ful|ive|able|ible|less))",
              "es": r"(primer|primera|buen|buena|gran|mejor|peor|nueva|nuevo|misma|mismo|otra|otro|último|última|antiguo|antigua)", "de": r"\w+(e|en|er|es|em)"}
_VERBS = {"en": "have has had get got make made buy bought take took need want see saw bring brought", "es": "tiene tengo hace hago compra compras quiero quiere",
          "de": "haben hat habe bekommen bekommt nehmen brauchen braucht machen macht kaufen"}
_WHOLE = {"en": ["as well as", "so that", "even if", "at least", "a lot of", "in front of", "each other", "of course"],
          "es": ["fin de semana", "por favor", "sin embargo", "aun así", "aún así", "así que", "por eso", "a veces", "de verdad", "todo el mundo"],
          "de": ["zum beispiel", "auf jeden fall", "so dass", "ein paar", "ein bisschen", "auf einmal"]}


def _bare(word: str) -> str:
    return word.lower().replace("’", "'").strip(".,;:!?…\"“”«»¿¡()")


def _tongue(text: str) -> str:
    """The language of a text, of the three that these lists know."""
    words = [_bare(word) for word in text.split()]
    return max(_HOLDS, key=lambda code: sum(word in _HOLDS[code].split() for word in words))


def _torn(left: list[str], right: list[str], code: str, caption: bool) -> str | None:
    """What a break between these words tears apart, or None. `caption` says that the next caption begins there."""
    if not left or not right or re.search(r"[.,;:!?…–—]$", left[-1]):
        return None
    a, b, two = _bare(left[-1]), _bare(right[0]), _bare(left[-2]) if len(left) > 1 and not re.search(r"[.,;:!?…]$", left[-2]) else ""
    lists = {name: set(table.get(code, "").split()) for name, table in
             (("holds", _HOLDS), ("back", _BACK), ("after", _AFTER_NOUN), ("adverbs", _ADVERBS), ("pronouns", _PRONOUNS), ("articles", _ARTICLES), ("verbs", _VERBS))}
    around = " ".join(_bare(word) for word in [*left[-3:], "|", *right[:3]])
    for phrase in _WHOLE.get(code, ()):
        parts = phrase.split()
        if any(f" {' '.join(parts[:k])} | {' '.join(parts[k:])} " in f" {around} " for k in range(1, len(parts))):
            return f"{phrase!r} is one thing"
    if (a == "why" and two in ("is", "that's")) or (code == "de" and a in lists["pronouns"] and two and two not in lists["holds"]):
        return None   # "which is why" and "baue ich" are whole
    if a in lists["holds"]:
        return f"{a!r} needs what comes next"
    if caption and b in lists["back"]:
        return f"{b!r} belongs to {a!r}"
    if (b in ("me", "him", "us", "them") or b == "it" and two in lists["pronouns"]) and code == "en" and a not in lists["holds"]:
        return f"{a!r} needs {b!r}"
    if b in lists["after"]:
        return f"{b!r} describes {a!r}"
    if two in lists["pronouns"] and a in lists["adverbs"]:
        return f"{two!r} waits for its verb"
    free = b not in lists["holds"] and b not in lists["back"]
    if two in lists["articles"] and re.fullmatch(_ADJECTIVE[code], a) and free and (code != "de" or right[0][:1].isupper()):
        return f"{a!r} describes {b!r}"
    if caption and a in lists["verbs"] and (b in lists["articles"] or b[:1].isdigit()):
        return f"{a!r} waits for its object"
    return None


def breaks_well(old, new, case):
    """No line and no caption ends inside something that belongs together, and none joins the end of a sentence to the
    beginning of the next one."""
    cues, truth = _cues(new), _truth(old, case)
    code, found = _tongue(" ".join(cue["text"] for cue in cues)), []
    ends = [n for n, w in enumerate(truth or ()) if re.search(r"[.?!…]$", w["word"])]
    stops, at = set(), 0   # the words of the captions after which a sentence ends in the speech, also where the transcript has a comma
    flat = [(n, k, _bare(word)) for n, cue in enumerate(cues) for k, word in enumerate(" ".join(cue["lines"]).split())]
    import difflib
    for block in difflib.SequenceMatcher(None, [_bare(w["word"]) for w in truth or ()], [word for _, _, word in flat], autojunk=False).get_matching_blocks():
        stops |= {flat[block.b + n - block.a][:2] for n in ends if block.a <= n < block.a + block.size}
    for n, cue in enumerate(cues):
        lines = [line.split() for line in cue["lines"]]
        for one, two in zip(lines, lines[1:]):
            if why := _torn(one, two, code, False):
                found.append(f"{cue['start']:.2f} s {' '.join(one)!r} / {' '.join(two)!r}: {why}")
        if n + 1 < len(cues) and (why := _torn(" ".join(cue["lines"]).split(), " ".join(cues[n + 1]["lines"]).split(), code, True)):
            found.append(f"{cue['end']:.2f} s {cue['text']!r} | {cues[n + 1]['text']!r}: {why}")
        words, begun = " ".join(cue["lines"]).split(), n > 0 and not re.search(r"[.?!…][\"”»']*$", cues[n - 1]["text"])
        for k, word in enumerate(words[:-1]):
            if not (re.search(r"[.?!…]$", word) or (n, k) in stops):
                continue
            line_ends = {sum(map(len, lines[:m + 1])) - 1 for m in range(len(lines))}
            if begun and k <= 4:
                found.append(f"{cue['start']:.2f} s {cue['text']!r}: the end of one sentence and the beginning of the next")
            elif len(lines) > 1 and k not in line_ends:
                found.append(f"{cue['start']:.2f} s {cue['text']!r}: a sentence ends in the middle of a line")
            break
    return not found, "; ".join(found) or f"{len(cues)} captions, nothing torn"


# --- numbers and signs against the spoken words

_ONES = {"en": "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen",
         "es": "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete dieciocho diecinueve veinte",
         "de": "null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn achtzehn neunzehn"}
_TENS = {"en": "twenty thirty forty fifty sixty seventy eighty ninety", "es": "veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa",
         "de": "zwanzig dreißig vierzig fünfzig sechzig siebzig achtzig neunzig"}
_BEFORE_HOUR = {"en": r"(to|past)", "de": r"(vor|nach)", "es": r"menos"}   # "ten to seven", "zehn vor sieben", "las siete menos diez"


def _worth(word: str, code: str) -> float | None:
    """What a number word below a hundred says."""
    ones, tens = _ONES[code].split(), _TENS[code].split()
    first, _, second = _bare(word).partition("-")
    if first in tens:
        return 20 + 10 * tens.index(first) + (ones.index(second) if second in ones else 0)
    return ones.index(first) if first in ones and not second else None


def numbers_as_spoken(old, new, case):
    """Where digits stand for spoken words that say something else, or that can say two things: "ten to seven" is a time
    and not 10:00 to 7:00, and "eleven ninety-nine" for a table is 1,199."""
    if (truth := _truth(old, case)) is None:
        return None
    text = " ".join(cue["text"] for cue in _cues(new))
    code, found = _tongue(text), []
    words = [w["word"] for w in truth]
    where = lambda shown: next((cue["start"] for cue in _cues(new) if shown in cue["text"]), 0.0)   # noqa: E731
    for a, link, b in zip(words, words[1:], words[2:]):
        one, two = _worth(a, code), _worth(b, code)
        if one is not None and two is not None and re.fullmatch(_BEFORE_HOUR[code], _bare(link)):
            shown = re.search(rf"\b{int(one)}(:00)?\s+\w+\s+{int(two)}(:00)?\b", text)
            if shown and ":00" in shown.group():
                found.append(f"{where(shown.group().split()[0]):.2f} s {shown.group()!r} for the spoken {a} {link} {b}")
    large = [float(re.sub(r"[.,](?=\d{3}\b)", "", n)) for n in re.findall(r"\d{1,3}(?:[.,]\d{3})+|\d{4,}", text)]
    pairs = [(a, b, _worth(a, code), _worth(b, code)) for a, b in zip(words, words[1:])]
    for a, b, one, two in pairs:   # two numbers in a row: a price with cents, or hundreds
        if one is None or two is None or one < 10 or two < 10 or re.search(r"[.,;:!?]$", a):
            continue
        shown = re.search(rf"\b{int(one)}[.,]{int(two)}\b", text)
        if shown and any(value >= 500 and not 1900 <= value <= 2100 for value in large):
            found.append(f"{where(shown.group()):.2f} s {shown.group()!r} for the spoken {a} {b}, where other amounts are over 500")
    return not found, "; ".join(found) or "every number says what was spoken"


def signs_as_spoken(old, new, case):
    """No question mark and no accent that the spoken words do not have, and none missing."""
    import difflib
    import unicodedata

    if (truth := _truth(old, case)) is None:
        return None

    def plain(word: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFD", _bare(word)) if not unicodedata.combining(c))
    shown = [(cue["start"], word) for cue in _cues(new) for word in cue["text"].split()]
    spoken, found = [w["word"] for w in truth], []
    for block in difflib.SequenceMatcher(None, [plain(w) for w in spoken], [plain(w) for _, w in shown], autojunk=False).get_matching_blocks():
        for k in range(block.size):
            said, (at, stands) = spoken[block.a + k], shown[block.b + k]
            if ("?" in stands or "¿" in stands) != ("?" in said or "¿" in said) or _bare(said) != _bare(stands):
                found.append(f"{at:.2f} s {stands!r} for {said!r}")
    return not found, "; ".join(found) or "every question mark and accent is the spoken one"


def ends_with_shot(old, new, case):
    """No caption that stands over a cut once its last word was said."""
    if (truth := _truth(old, case, times=True)) is None:
        return None
    cuts = _cuts(old)
    over = []
    cuts = [cut for n, cut in enumerate(cuts) if n + 1 == len(cuts) or cuts[n + 1] - cut > 0.3]   # a shot of a few frames is one change with the next
    for cue in _cues(new):
        spoken = max((word["end"] for word in truth if cue["start"] - 0.2 <= word["start"] < cue["end"]), default=cue["end"])
        over += [f"{cue['text'][:30]!r} over the cut at {cut:.2f} s, its last word ended at {spoken:.2f}" for cut in cuts if spoken + 0.05 < cut < cue["end"] - 0.02]
    return not over, f"{len(cuts)} cuts, none crossed in silence" if not over else "; ".join(over)


# --- several files from one film, each in another shape, and a clip that was made longer

def _made(new: Path) -> list[Path]:
    """The files of one run. A tool that gives several puts them into a folder."""
    return sorted(new.glob("*.mp4")) if new.is_dir() else [new]


SHAPES = {"9x16": (1080, 1920), "4x5": (1080, 1350), "1x1": (1080, 1080), "16x9": (1920, 1080)}


def right_sizes(old, new, case):
    found = {path.stem.rsplit("-", 1)[1]: _size(path) for path in _made(new)}
    asked = [one.strip().replace(":", "x") for one in case["args"]["formats"].split(",")]
    return sorted(found) == sorted(asked) and all(SHAPES[name] == size for name, size in found.items()), ", ".join(f"{name}: {w} x {h}" for name, (w, h) in found.items())


def frames_and_sound_kept(old, new, case):
    """Every file has the original's number of frames, its rate and its own sound."""
    told, good = [], True
    for path in _made(new):
        one, two = _film(old), _film(path)
        same = one["frames"] == two["frames"] and abs(one["fps"] - two["fps"]) < 0.01 and one["sound"] == two["sound"]
        if same and one["sound"]:
            same = sound_kept(old, path, case)[0]
        good, told = good and same, [*told, f"{path.stem.rsplit('-', 1)[1]}: {two['frames']} of {one['frames']} frames{'' if same else ', differs'}"]
    return good, ", ".join(told)


def faces_kept(old, new, case):
    """Wherever the original shows one large face that is whole, every file shows it whole, in every sixth frame."""
    from adapters import face

    wanted = list(range(0, _film(old)["frames"], 6))
    big = {}
    for n, frame in zip(wanted, _frames(old, wanted)):
        found = [f for f in face.detect_face_boxes(frame, score_threshold=0.8) if f["h"] > 0.05 * frame.shape[0]]
        high, wide = frame.shape[:2]
        whole = bool(found) and found[0]["x"] > 0.01 * wide and found[0]["y"] > 0.01 * high and found[0]["x"] + found[0]["w"] < 0.99 * wide and found[0]["y"] + found[0]["h"] < 0.99 * high
        if whole and (len(found) == 1 or found[0]["h"] > 1.6 * found[1]["h"]):
            big[n] = found[0]
    if not big:
        return None
    lost = []
    for path in _made(new):
        for n, frame in zip(big, _frames(path, list(big))):
            here = [f for f in face.detect_face_boxes(frame, score_threshold=0.6) if f["x"] > -2 and f["y"] > -2 and f["x"] + f["w"] < frame.shape[1] + 2 and f["y"] + f["h"] < frame.shape[0] + 2]
            if not here:
                lost.append(f"{path.stem.rsplit('-', 1)[1]} at {n / _film(old)['fps']:.2f} s")
    return len(lost) <= 0.02 * len(big) * len(_made(new)), f"{len(big)} frames with a face in {len(_made(new))} files, missing: {', '.join(lost[:8]) or 'none'}"


def words_kept(old, new, case):
    """`words` of a case names the seconds at which words lie on the picture, and the box of all of them as shares of the
    original. That part of the original is looked for in every file, and has to be there as a whole."""
    if not case.get("words"):
        return None
    told, good = [], True
    for one in case["words"]:
        n = round(one["at"] * _film(old)["fps"])
        (frame,), (x0, y0, x1, y1) = _frames(old, [n]), one["box"]
        high, wide = frame.shape[:2]
        part = frame[round(y0 * high):round(y1 * high), round(x0 * wide):round(x1 * wide)]
        for path in _made(new):
            (there,), best = _frames(path, [n]), -1.0
            for times in np.geomspace(0.25, 3.2, 64):
                w, h = round(part.shape[1] * times), round(part.shape[0] * times)
                if w > there.shape[1] or h > there.shape[0] or min(w, h) < 12:
                    continue
                small = 0.5 if w > 200 else 1.0   # at half the size it is as clear and four times as quick
                hay, needle = (cv2.resize(f, (max(8, round(a * small)), max(8, round(b * small))), interpolation=cv2.INTER_AREA) for f, a, b in ((there, there.shape[1], there.shape[0]), (part, w, h)))
                best = max(best, float(cv2.matchTemplate(hay, needle, cv2.TM_CCOEFF_NORMED).max()))
            good, told = good and best > 0.8, [*told, f"{one['at']} s in {path.stem.rsplit('-', 1)[1]}: {best:.2f}"]
    return good, ", ".join(told)


def own_part_kept(old, new, case):
    """Every frame of the clip stands at its place in the longer one."""
    frames = _film(old)["frames"]
    wanted = sorted({*range(0, frames, 5), frames - 1})
    apart = [float(np.abs(a.astype(int) - b.astype(int)).mean()) for a, b in zip(_as_shown(old, wanted), _as_shown(new, wanted))]
    return max(apart) < 2.5, f"largest mean difference {max(apart):.2f} of 255 in {len(wanted)} frames"


def length_asked(old, new, case):
    one, two = _film(old), _film(new)
    more = (two["frames"] - one["frames"]) / one["fps"]
    return abs(more - float(case["args"]["seconds"])) < 0.05 and _size(old) == _size(new) and abs(one["fps"] - two["fps"]) < 0.01, f"{more:.2f} s more, {' x '.join(map(str, _size(new)))} at {two['fps']:g}"


@lru_cache(maxsize=4)
def _steps(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """How far each frame is from the one before it, and the mean colour of each frame."""
    reader, steps, means, last = cv2.VideoCapture(str(path)), [0.0], [], None
    while (got := reader.read())[0]:
        small = cv2.GaussianBlur(cv2.resize(got[1], None, fx=0.4, fy=0.4, interpolation=cv2.INTER_AREA).astype(np.float32), (0, 0), 1)
        if last is not None:
            steps.append(float(np.abs(small - last).mean()))
        means.append(small.reshape(-1, 3).mean(axis=0))
        last = small
    return np.array(steps), np.array(means)


def join_moves_on(old, new, case):
    """The step over the join against the steps around it: no copy of the last picture, and no jump."""
    n, (steps, _) = _film(old)["frames"], _steps(new)
    around = np.median(np.concatenate([steps[max(1, n - 6):n], steps[n + 1:n + 7]]))
    return (around < 0.4 or 0.4 * around < steps[n]) and steps[n] < 2.5 * around + 1, f"{steps[n]:.2f}, the steps around it have {around:.2f}"


def light_goes_on(old, new, case):
    """The mean light and colour from the last frame of the clip to the first new one, against what the frames before it do."""
    n, (_, means) = _film(old)["frames"], _steps(new)
    usual = float(np.abs(np.diff(means[max(0, n - 13):n], axis=0)).max())
    jump = float(np.abs(means[n] - means[n - 1]).max())
    return jump <= max(1.0, 1.5 * usual), f"{jump:.2f} of 255 over the join, up to {usual:.2f} from frame to frame before it"


def even_movement(old, new, case):
    """The share of frames in the new part that stand still while the ones around them move."""
    n, (steps, _) = _film(old)["frames"], _steps(new)
    mine = steps[n + 1:]
    usual = np.array([np.median(mine[max(0, k - 5):k + 6]) for k in range(len(mine))])
    still = int(((mine < 0.25 * usual) & (usual > 0.6)).sum())
    return still <= 0.05 * len(mine), f"{still} of {len(mine)} new frames repeat the one before them while things move"


def one_shot(old, new, case):
    """No cut in the new part, by the picture alone."""
    at = _film(old)["frames"] / _film(old)["fps"]
    found = [cut for cut in _cuts(new) if cut > at - 0.02]
    return not found, f"cuts at {', '.join(f'{cut:.2f}' for cut in found)} s" if found else "the new part is one shot"


def no_judder(old, new, case):
    """How much the steps from frame to frame swing around their own course in the new part, against the clip's own."""
    n, (steps, _) = _film(old)["frames"], _steps(new)

    def swing(part):
        calm = np.array([part[max(0, k - 3):k + 4].mean() for k in range(len(part))])
        moves = calm > 0.8
        return float(np.median(np.abs(part - calm)[moves] / calm[moves])) if moves.sum() > 8 else 0.0
    mine, theirs = swing(steps[n + 1:]), swing(steps[max(1, n - 48):n])
    return mine < max(0.2, 1.6 * theirs), f"steps swing by {mine:.0%} of their width, those of the clip by {theirs:.0%}"


def sound_goes_on(old, new, case):
    """The loudness in steps of 50 ms around the join: no hole, and no leap that the clip itself does not have."""
    if not _film(old)["sound"]:
        return not _film(new)["sound"], "the clip has no sound, and the longer one has none"
    heard = np.frombuffer(_run("ffmpeg", "-v", "error", "-i", new, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"), np.int16).astype(float)
    loud = np.array([20 * np.log10(np.sqrt((heard[k:k + 800] ** 2).mean()) + 1) for k in range(0, len(heard) - 800, 800)])
    at = round(_film(old)["frames"] / _film(old)["fps"] * 20)
    before, here = loud[max(0, at - 20):at - 1], loud[at - 1:at + 4]
    return here.min() > before.min() - 6 and here.max() < before.max() + 6, f"{here.min():.0f} to {here.max():.0f} dB at the join, {before.min():.0f} to {before.max():.0f} in the second before it"


MEASURES = {f.__name__: f for f in (right_sizes, frames_and_sound_kept, faces_kept, words_kept, own_part_kept, length_asked, join_moves_on, light_goes_on, even_movement, one_shot, no_judder, sound_goes_on, words_right, words_on_time, srt_matches, safe_place, no_blank_frames, reads_in_time, breaks_well, numbers_as_spoken, signs_as_spoken, ends_with_shot, png_alpha, same_size, subject_found, pixels_kept, ground_exact,
                                    size_reached, same_shape, edges_clean, same_picture, same_frames, same_length, sound_kept, in_step, rest_kept, no_shadow, steady, letters_right)}


# --- the runs

def call(workspace: Path, slug: str, args: dict, *more: str) -> tuple[int, dict]:
    words = [part for name, value in args.items() for part in (f"--{name}", str(value))]
    done = subprocess.run([sys.executable, "-m", "core.cli", "--workspace", str(workspace), slug, *words, *more],
                          cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, text=True, env={**os.environ, "OPENCLIPS_DRAFT_TOOLS": "1"})
    return done.returncode, json.loads(done.stdout)


def one(case: dict, tool: dict, folder: Path, workspace: Path, left: float, said: str) -> dict:
    slug, source = tool["slug"], folder / "input" / case["file"]
    ending = case.get("ending") or (tool["output"]["format"] if len(tool["output"]["format"]) == 3 else "png" if source.suffix.lower() == ".png" else "mp4" if _is_film(source) else "jpg")
    several = any(option["name"] == "output" and option["type"] == "folder" for option in tool.get("options", []))
    target = folder / "output" / (case["id"] if several else f"{case['id']}.{ending}")
    if several:
        target.mkdir(parents=True, exist_ok=True)
    args = {"input": source, **case["args"], "output": target}
    row = {"id": case["id"], "file": case["file"], "shows": case["shows"], "counted": case["counted"], "args": case["args"],
           "command": f"openclips {slug} --input {case['file']} " + " ".join(f"--{k} {v}" for k, v in case["args"].items()), "charged": 0}
    paid: dict[str, float] = {}   # by job, because the answer that hands the file over may no longer say what it cost

    def go_on(*yes: str) -> tuple[int, dict]:
        """Call until it is no longer at work, and note from every answer what a job has cost, or may have."""
        while True:
            code, out = call(workspace, slug, args, *yes)
            if yes and (job := out.get("job")) and job["id"] not in before:
                paid[job["id"]] = job["held_usd"] if job.get("usd") is None else job["usd"]
            if out.get("state") != "running":
                return code, out

    before = {path.stem for path in workspace.glob("agent-tools/*/jobs/j_*.json")}
    code, out = go_on()
    if case.get("asks"):   # a file that the tool must ask about: nobody says yes here, and `asks` is what the question has to hold
        heard = " ".join([(out.get("next") or {}).get("ask") or "", *(error["rule"] for error in out["errors"])])
        right = case["asks"].lower() in heard.lower() and out.get("state") in ("estimate", "stopped")
        return {**row, "state": out.get("state"), "exit": code, "did": out["did"], "warnings": out["warnings"],
                "checks": {"asks": {"passed": right, "measured": heard[:400]}}}
    if out.get("state") == "estimate":
        price, usd = (out["estimate"]["rows"][0][key] for key in ("credits", "usd"))
        if price > left:
            return {**row, "state": "not run", "error": f"⚡{price} is more than the ⚡{left:g} that are left"}
        code, out = go_on("--approve", out["estimate"]["digest"], "--said", said)
        row |= {"quoted": price, "charged": round(sum(paid.values()) * price / usd, 2)}
    row |= {"state": out.get("state"), "exit": code, "did": out["did"], "warnings": out["warnings"], "model": (out.get("job") or {}).get("model"),
            "creative": (out.get("job") or {}).get("creative_id")}
    if code:
        return {**row, "error": out["errors"]}
    row["checks"] = {}
    for check in tool["checks"]:
        if (got := MEASURES[check["id"]](source, target, case)) is not None:
            row["checks"][check["id"]] = {"passed": bool(got[0]), "measured": got[1]}
    return {**row, "output": f"output/{target.name}"}


def report(tool: dict, rows: list[dict], eyes: dict) -> str:
    def cell(row: dict) -> str:
        if "checks" not in row:
            return f"**{row['state']}**: {row.get('error')}"
        bad = [f"`{name}` ({c['measured']})" for name, c in row["checks"].items() if not c["passed"]]
        return f"{len(row['checks']) - len(bad)}/{len(row['checks'])}" + (f", failed: {', '.join(bad)}" if bad else "")
    out = [f"# Live test: {tool['slug']}, {date.today().isoformat()}", "",
           f"Model: {', '.join(sorted({r['model'] for r in rows if r.get('model')})) or 'none'}. Charged in this test: "
           f"⚡{sum(r['total_charged'] for r in rows):g}.", ""]
    for counted, title in ((True, "The fixed set"), (False, "Beside the set, not counted")):
        mine = [r for r in rows if r["counted"] is counted]
        if mine:
            out += [f"## {title}", "", "| File | Shows | Command | Paid ⚡ | Measured | Looked at |", "|---|---|---|---|---|---|"]
            out += [f"| [{r['id']}]({r.get('output', '')}) | {r['shows']} | `{r['command'].strip()}` | {r['total_charged']:g} | {cell(r)} | "
                    f"{eyes.get(r['id'], '**nobody yet**')} |" for r in mine] + [""]
    return "\n".join(out)


def main() -> int:
    parse = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parse.add_argument("slug")
    parse.add_argument("folder", type=Path)
    parse.add_argument("--ceiling", type=float, required=True, help="the most credits that this start may pay")
    parse.add_argument("--said", required=True, help="the words of the person who said yes to this budget")
    parse.add_argument("--workspace", type=Path, help="where paid files are kept, so that a second start pays nothing")
    given = parse.parse_args()
    tool = yaml.safe_load(next(p for s in SOURCES if (p := s / f"{given.slug}.yaml").is_file()).read_text(encoding="utf-8"))
    if missing := [c["id"] for c in tool["checks"] if c["id"] not in MEASURES]:
        parse.error(f"no measure is written for: {', '.join(missing)}")
    folder = given.folder.resolve()
    (folder / "output").mkdir(exist_ok=True)
    cases = [{"args": {}, "counted": True, **case} for case in yaml.safe_load((folder / "input" / "cases.yaml").read_text(encoding="utf-8"))]
    eyes_file, old = folder / "eyes.yaml", folder / "report.json"
    eyes = (yaml.safe_load(eyes_file.read_text(encoding="utf-8")) or {}) if eyes_file.is_file() else {}
    before = {r["id"]: r.get("total_charged", 0) for r in json.loads(old.read_text())["runs"]} if old.is_file() else {}
    rows, left = [], given.ceiling
    for case in cases:
        row = one(case, tool, folder, (given.workspace or folder / "workspace").resolve(), left, given.said)
        left -= row["charged"]
        row["total_charged"] = row["charged"] + before.get(case["id"], 0)
        rows.append(row)
        failed = [name for name, c in row.get("checks", {}).items() if not c["passed"]]
        print(f"{row['id']}: {row['state']}, ⚡{row['charged']:g}" + (f", FAILED {', '.join(failed)}" if failed else ""), flush=True)
    counted = [r for r in rows if r["counted"]]
    passed = sum(1 for r in counted if r.get("checks") and all(c["passed"] for c in r["checks"].values()))
    old.write_text(json.dumps({"tool": given.slug, "date": date.today().isoformat(), "measured_passed": passed, "counted": len(counted),
                               "looked_at": eyes, "charged": sum(r["total_charged"] for r in rows), "runs": rows}, ensure_ascii=False, indent=2) + "\n")
    (folder / "report.md").write_text(report(tool, rows, eyes), encoding="utf-8")
    print(f"measured: {passed} of {len(counted)} in the fixed set passed. ⚡{given.ceiling - left:g} paid now")
    return 0 if passed == len(counted) else 1


if __name__ == "__main__":
    sys.exit(main())
