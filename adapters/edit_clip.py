"""The ordinary jobs on a video file, done on this computer and for nothing: take its sound out, make it smaller, cut parts of it, join
clips, take its sound away, or make a GIF of it.

The original is only read, also when it has many gigabytes: every step works from its path and none holds the film in memory.
What a phone writes stays right: a film that lies on its side with a turn beside it, a rate that is not even, a second sound
track that no player knows, and high dynamic range. Before a file is handed over it is measured (`_proved`): its length, its
frames, its size, and whether its sound stands where the original has it. One that does not pass is not handed over."""
from __future__ import annotations

import json
import re
import tempfile
from itertools import pairwise
from pathlib import Path

import numpy as np

from adapters import audio, change_clip, footage, given

Unusable = given.Unusable
SLOW = True
PATHS = True               # it is given the path of the file, and gives back paths (`core/agent_tools.py`, `_Files`)
JOBS = ("extract-audio", "compress", "trim", "join", "remove-audio", "gif")
# The options that belong to each job, beside `output`
TAKES = {"extract-audio": {"format"}, "compress": {"size", "quality"}, "trim": {"parts"}, "join": {"with"}, "remove-audio": set(), "gif": {"parts", "width", "size"}}
SOUNDS = {"mp3": ("libmp3lame", "-q:a", "2"), "m4a": ("aac", "-b:a", "256k"), "wav": ("pcm_s16le",)}
UNPLAYED = (None, "unknown", "none", "apac")   # sound that nothing here can read, such as the second track of an iPhone
KEEPS = ("mp4", "mov")     # the files that a cut without a new recording of the picture stays in
AS_THEY_ARE = ("h264", "hevc")
MOST_CLIPS = 40
SHAPES = (9 / 16, 4 / 5, 3 / 4, 2 / 3, 1.0, 4 / 3, 3 / 2, 16 / 9)
QUALITY = {"high": (20, None), "balanced": (23, 1080), "small": (27, 720)}   # how much is thrown away (CRF), and the longest short side
UNIT = {"kb": 1_000, "mb": 1_000_000, "gb": 1_000_000_000, "kib": 1 << 10, "mib": 1 << 20, "gib": 1 << 30}
SIDES = (2160, 1440, 1080, 720, 540, 480, 360, 270)   # the short sides that a film may be brought to, for a size
FINE = 0.045               # bits for each pixel of each frame: with fewer, a smaller picture looks better than this one
LEAST = 0.018              # and with fewer than this, the smallest picture falls apart too
SPARE = 0.985              # the share of a size that is aimed at
GIF_RATE, GIF_WIDE = 12.5, 480   # a GIF counts in hundredths of a second, so this rate is exact
GIF_LONGEST = 60.0
EDGE = 0.0005              # seconds: how far before its first frame a part begins to be read, so that no rounding loses it
CLOSE = 0.01               # seconds: a frame this near to a named moment is the one that is meant
SEAM = 0.006               # seconds: how softly sound begins and ends at a cut, so that nothing clicks
TAIL = 30.0                # seconds: a sound that goes on for longer after the picture is a mistake of the file, and no last sentence
OFF = 0.045                # seconds: how far the sound of a finished file may stand from its place
NAMED = {"smpte2084": "PQ", "arib-std-b67": "HLG"}


# --- the file as it is

def _facts(film: Path) -> dict:
    """A film as it plays (`given.measured`), with the times of its frames, which of them can be begun at, and its sound."""
    facts = given.measured(film)
    told = json.loads(audio._run_ffprobe(["-v", "error", "-show_entries", "stream=index,codec_type,codec_name,pix_fmt,color_transfer,channels,sample_rate,bits_per_raw_sample,start_time,duration:"
                                          "stream_disposition=attached_pic,default:format=start_time,duration,format_name", "-of", "json", str(film)], timeout=300).stdout or "{}")
    streams, whole = told.get("streams") or [], told.get("format") or {}
    start = _second(whole.get("start_time"))
    picture = next(s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic"))
    sounds = [s for s in streams if s.get("codec_type") == "audio"]
    good = [s for s in sounds if s.get("codec_name") not in UNPLAYED]
    sound = next((s for s in good if (s.get("disposition") or {}).get("default")), good[0] if good else None)
    out = {**facts, "long": facts["seconds"], "start": start, "stream": int(picture["index"]), "codec": picture.get("codec_name"), "pixels": str(picture.get("pix_fmt")), "transfer": picture.get("color_transfer"),
           "bytes": film.stat().st_size, "words": any(s.get("codec_type") == "subtitle" for s in streams), "tracks": len(good), "sound": None}
    if sound:
        begins = _second(sound.get("start_time")) - start
        lasts = _second(sound.get("duration")) or max(0.0, _second(whole.get("duration")) - begins)
        out["sound"] = {"stream": int(sound["index"]), "codec": sound["codec_name"], "channels": int(sound.get("channels") or 2), "starts": begins, "ends": begins + lasts,
                        "rate": int(sound.get("sample_rate") or 48000), "deep": str(sound.get("bits_per_raw_sample")) in ("24", "32") or sound["codec_name"] in ("pcm_s24le", "pcm_s24be", "pcm_s32le", "pcm_f32le")}
        if facts["seconds"] + 0.1 < begins + lasts < facts["seconds"] + TAIL:   # speech often goes on for a moment when the picture has ended
            out["long"] = begins + lasts
    return out


def _second(said: object) -> float:
    try:
        return float(said)
    except (TypeError, ValueError):
        return 0.0


def _frames(film: Path, facts: dict) -> tuple[list[float], list[bool], float]:
    """When each frame is shown, whether the film can be begun at it, and when the last one ends."""
    told = audio._run_ffprobe(["-v", "error", "-select_streams", str(facts["stream"]), "-show_entries", "packet=pts_time,dts_time,duration_time,flags", "-of", "json", str(film)], timeout=600).stdout
    found = []
    for packet in json.loads(told or "{}").get("packets") or ():
        at = next((packet[key] for key in ("pts_time", "dts_time") if packet.get(key) not in (None, "N/A")), None)
        if at is not None and "D" not in packet.get("flags", ""):
            found.append((float(at) - facts["start"], "K" in packet.get("flags", ""), _second(packet.get("duration_time"))))
    found.sort()
    times = [at for at, _, _ in found]
    return times, [key for _, key, _ in found], times[-1] + (found[-1][2] or 1 / facts["fps"])


# --- what the person asked for

def _clock(said: str, film: float) -> float:
    """A moment of a film: `75`, `7.5s`, `1:15`, `1:02:03.5` or `end`."""
    text = said.strip().lower().removesuffix("s")
    if text in ("end", ""):
        return film
    if not re.fullmatch(r"(?:\d+:){0,2}\d+(?:\.\d+)?", text):
        raise ValueError(said)
    seconds = 0.0
    for part in text.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def _parts(said: str, film: float) -> list[tuple[float, float]]:
    """The parts of a film that stay, in the order in which they are named: `0:05-0:12, 0:30-end`."""
    fix = 'Name each part by its two times, such as "0:05-0:12", with commas between several, such as "0-0:12.5, 0:30-end".'
    out = []
    for part in (one.strip() for one in re.split(r"[,;]", said) if one.strip()):
        found = re.fullmatch(r"([\d:.s\s]*?)\s*(?:-|–|—|\bto\b)\s*([\d:.s\s]*|end)", part, re.I)
        try:
            if not found or not (found[1].strip() or found[2].strip()):
                raise ValueError(part)
            begins, ends = _clock(found[1], film) if found[1].strip() else 0.0, _clock(found[2], film)
        except ValueError:
            raise Unusable(f"\"{part}\" is not a part of a video", fix, field="parts") from None
        if begins >= film or ends > film + 0.5:
            raise Unusable(f"the part {part} ends after the video, which has {_said(film)}", f"Write {found[1].strip() or '0'}-end when it goes to the end." if begins < film else fix, field="parts")
        if min(ends, film) - begins < 0.001:
            raise Unusable(f"the part {part} ends before it begins", fix, field="parts")
        out.append((begins, min(ends, film)))
    if not out:
        raise Unusable("no part is named", fix, field="parts")
    return out


def _on_frames(parts: list[tuple[float, float]], times: list[float], end: float, long: float = 0.0) -> list[dict]:
    """Each part from the frame that stands at its beginning to the last one before its end (`to`), and `until` when its sound goes
    on: a part that reaches the end of the picture keeps what is said after it."""
    out, close = [], min(CLOSE, 0.3 * (end - times[0]) / len(times))
    for begins, ends in parts:
        first = max(0, int(np.searchsorted(times, begins + close, side="right")) - 1)
        last = len(times) - 1 if ends >= end else max(first, int(np.searchsorted(times, ends - close, side="left")) - 1)
        at = 0.0 if first == 0 and begins < times[0] else times[first]
        out.append({"first": first, "last": last, "from": at, "to": (to := times[last + 1] if last + 1 < len(times) else end), "until": max(to, min(long, ends)) if last == len(times) - 1 else to})
    return out


def _bytes(said: str) -> int:
    found = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*([kmg]i?)b?(?:yte)?s?", said.strip().lower())
    if not found:
        raise Unusable(f"\"{said}\" is no size of a file", 'Write it as "10 MB" or "500 KB".', field="size")
    return int(float(found[1].replace(",", ".")) * UNIT[f"{found[2]}b"])


def _said(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f} seconds"
    return f"{int(seconds // 60)}:{seconds % 60:04.1f} minutes"


def _heavy(count: int) -> str:
    return f"{count / 1e9:.2f} GB" if count >= 1e9 else f"{count / 1e6:.1f} MB" if count >= 1e6 else f"{round(count / 1e3)} KB"


def take(path: str, options: dict, takes: dict) -> dict:
    """The file and the wish, checked before any work."""
    film, job = Path(path), options["do"]
    with film.open("rb") as begins:
        head = begins.read(64)
    if given.is_picture(head) or head[8:12] == b"avif":
        raise Unusable("the file is a picture, and this command works on videos", "Give a video, such as an MP4 or a MOV file.")
    for name in ("format", "size", "quality", "parts", "width", "with"):
        if options.get(name) is not None and name not in TAKES[job]:
            raise Unusable(f"`--{name}` does not belong to `--do {job}`", f"Leave it out. It goes with {' and '.join(f'--do {one}' for one in JOBS if name in TAKES[one])}.", field=name)
    facts = _facts(film)
    own = film.suffix.lower().lstrip(".").replace("m4v", "mp4")
    gives: tuple[str, ...] = ("mp4", "mov")
    if job in ("extract-audio", "remove-audio") and not facts["sound"]:
        raise Unusable("the video has no sound" if job == "extract-audio" else "the video has no sound already, so there is nothing to take away",
                       "Give the version with sound." if job == "extract-audio" else "Use it as it is.")
    if job == "extract-audio":
        gives = (options["format"],) if options.get("format") else ("mp3", "wav", "m4a")   # else the name in --output says which
    elif job == "remove-audio":
        gives = {"mp4": ("mp4", "mov"), "mov": ("mov", "mp4")}.get(own, (own if own in ("webm", "mkv", "avi") else "mkv",))
    elif job == "gif":
        gives = ("gif",)
        parts = _parts(options.get("parts") or "0-end", facts["seconds"])
        if (long := sum(b - a for a, b in parts)) > GIF_LONGEST:
            raise Unusable(f"a GIF of {_said(long)} would be very large, and this command makes at most {GIF_LONGEST:.0f} seconds", 'Name the part that matters, such as --parts "0:05-0:09".', field="parts")
        if options.get("width") and not (re.fullmatch(r"\d{2,4}", options["width"]) and 64 <= int(options["width"]) <= 1920):
            raise Unusable("the width of a GIF is a number of pixels from 64 to 1920", "Such as --width 480.", field="width")
    elif job == "trim":
        if not options.get("parts"):
            raise Unusable("`--do trim` needs the parts that stay", 'Name them, such as --parts "0:05-0:12", or several, such as --parts "0-0:12.5, 0:30-end".', field="parts")
        _parts(options["parts"], facts["long"])
        gives = ("mov", "mp4") if own == "mov" else gives
    elif job == "join":
        beside = [Path(one) for one in options.get("with") or ()]
        if not beside:
            raise Unusable("`--do join` needs the clips that come after this one", 'Name them in their order, such as --with "second.mp4, third.mov".', field="with")
        if len(beside) >= MOST_CLIPS:
            raise Unusable(f"at most {MOST_CLIPS} clips are joined at once", "Join some of them first, and then the results.", field="with")
        for one in beside:
            try:
                given.measured(one)
            except Unusable:
                raise Unusable(f"{one.name} cannot be opened as a video", "Give an MP4 or MOV file that plays on this computer.", field="with") from None
    elif job == "compress":
        if options.get("size") and options.get("quality"):
            raise Unusable("a video is made smaller to a size or to a quality, and not to both", "Leave --quality out to get the best picture that fits in the size.", field="quality")
        if options.get("size"):
            wanted = _bytes(options["size"])
            if facts["bytes"] <= wanted:
                raise Unusable(f"the video has {_heavy(facts['bytes'])} already, which is under {options['size']}", "Use it as it is, or name a smaller size.", field="size")
            _fitting(facts, wanted, options["size"])   # refuses a size that leaves no picture
    return {"ending": film.suffix.lower().lstrip(".") or "mp4", "kind": "clip", "gives": gives, "warnings": []}


def finish(path: str, folder: str, options: dict, ending: str) -> dict:
    """The finished file in `folder`, what was measured of it, and what the answer says."""
    film, out = Path(path), Path(folder) / f"made.{ending}"
    out.unlink(missing_ok=True)
    facts = _facts(film)
    with tempfile.TemporaryDirectory(prefix="openclips-edit-") as held:
        done = {"extract-audio": _sound_out, "compress": _smaller, "trim": _cut, "join": _joined, "remove-audio": _silent, "gif": _gif}[options["do"]](film, facts, options, out, Path(held))
    return {"path": str(out), "ending": ending, "older": False, "also": [], "warnings": [], **done}


# --- how a picture is written

PLAIN = ("-map_metadata", "-1", "-map_chapters", "-1")   # the place, the hour and the phone are nobody's business
EVEN = "async=1:min_hard_comp=0.02:first_pts=0"   # sound with gaps in it, as after many cuts, stays with its picture to the end. A larger `async` doubles the sound in ffmpeg 6.0
HEARD = f"aresample={EVEN}"
TWO = f"{HEARD}:out_chlayout=stereo:rematrix_maxval=1.0"   # surround sound in two channels, turned down so far that nothing is cut off at the top
CLOCK = ("-fps_mode", "passthrough", "-enc_time_base", "1:90000", "-video_track_timescale", "90000")   # every frame keeps its own time


def _run(*words: object, seconds: int = 7200) -> None:
    audio._run_ffmpeg(["-y", "-v", "error", *map(str, words)], timeout=seconds)


def _written(facts: dict, crf: int = 17) -> list[str]:
    """How the picture of a film is written anew so that the eye sees no difference: high dynamic range stays what it is."""
    if facts["hdr"]:
        return ["-c:v", "libx265", "-crf", str(crf + 1), "-preset", "fast", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1", "-x265-params", "log-level=error"]
    quick = facts["frames"] * facts["width"] * facts["height"] > 3600 * 1920 * 1080
    return ["-c:v", "libx264", "-crf", str(crf), "-preset", "faster" if quick else "medium", *(["-pix_fmt", "yuv420p"] if facts["pixels"] not in ("yuv420p", "yuvj420p") else [])]


def _whole_pixels(facts: dict) -> list[str]:
    """The filter that takes one line off a picture with an odd number of them, because no player shows such a film."""
    odd = facts["stored"]["width"] % 2 or facts["stored"]["height"] % 2
    return ["crop=trunc(iw/2)*2:trunc(ih/2)*2:0:0"] if odd else []


def _loud(sound: dict) -> list[str]:
    return ["-c:a", "aac", "-b:a", "384k" if sound["channels"] > 2 else "256k"]


def _sdr(film: Path, facts: dict) -> list[str]:
    """The filters that bring a film to the colours of the web, when it has others."""
    return [step for step in footage.ready(film, None)] if facts["hdr"] else []


# --- the six jobs

def _sound_out(film: Path, facts: dict, options: dict, out: Path, held: Path) -> dict:
    """The sound of a film as a file. It begins where the film begins, so that both still fit together."""
    sound, ending = facts["sound"], out.suffix[1:]
    how = list(SOUNDS[ending])
    if ending == "wav" and sound["deep"]:
        how = ["pcm_s24le"]
    same = sound["codec"] == {"m4a": "aac", "mp3": "mp3"}.get(ending) and abs(sound["starts"]) < 0.03
    even = TWO if ending == "mp3" and sound["channels"] > 2 else HEARD
    _run("-i", film, "-map", f"0:{sound['stream']}", "-vn", *(["-c:a", "copy"] if same else ["-af", even, "-c:a", *how]), *PLAIN, out)
    seconds = _length(out)
    if abs(seconds - sound["ends"]) > max(0.15, 3.5 * 1152 / sound["rate"]):   # an MP3 has whole packets, and they are long at a low rate
        raise RuntimeError(f"the sound came out {seconds:.2f} s long, and the original's ends at {sound['ends']:.2f} s")
    lag = _in_step(film, out, [(0.0, 0.0, min(seconds, sound["ends"]))])
    return {"suffix": "sound", "measured": {"seconds": round(seconds, 2), "bytes": out.stat().st_size, "off": lag},
            "said": [f"The sound of the video as {ending.upper()}, {_said(seconds)}, {_heavy(out.stat().st_size)}." + (" It is the original's own, bit by bit." if same else "")],
            "warnings": [f"The video has {facts['tracks']} sound tracks, and this is the first one that plays."] if facts["tracks"] > 1 else []}


def _silent(film: Path, facts: dict, options: dict, out: Path, held: Path) -> dict:
    """The film without its sound. The picture is copied as it is."""
    _run("-i", film, "-map", f"0:{facts['stream']}", "-c", "copy", "-an", *PLAIN, "-strict", "unofficial", *(["-movflags", "+faststart"] if out.suffix[1:] in KEEPS else []), out)
    now = _proved(out, facts, frames=facts["frames"], seconds=facts["seconds"], sound=False)
    return {"suffix": "no-sound", "measured": now, "said": [f"The video without its sound, {_said(facts['seconds'])}. The picture is the original's own, bit by bit."],
            "warnings": ["The video had subtitles as a track of their own, and they are not in this file."] if facts["words"] else []}


def _read(film: Path, parts: list[dict]) -> list[object]:
    """Each part of a film as an input of its own, so that nothing before it has to be read."""
    return [word for one in parts for word in ("-ss", f"{max(0.0, one['from'] - EDGE):.6f}", "-t", f"{one['until'] - one['from']:.6f}", "-i", film)]


def _pieces(facts: dict, parts: list[dict], picture: list[str], end: float) -> tuple[str, str]:
    """The filters that put the parts of a film behind each other, and the names of what comes out: the picture and the sound."""
    sound, lines, names = facts["sound"], [], ""
    for n, one in enumerate(parts):
        long = one["until"] - one["from"]
        lines.append(f"[{n}:{facts['stream']}]{','.join([*picture, 'null'])}[v{n}]")
        names += f"[v{n}]"
        if sound:
            soft = [f"afade=t=in:d={SEAM}"] if one["from"] > 0 else []
            soft += [f"afade=t=out:st={max(0.0, long - SEAM):.6f}:d={SEAM}"] if one["until"] < end - 0.001 else []
            lines.append(f"[{n}:{sound['stream']}]{','.join([HEARD, f'apad=whole_dur={long:.6f}', f'atrim=0:{long:.6f}', *soft])}[a{n}]")
            names += f"[a{n}]"
    return ";".join([*lines, f"{names}concat=n={len(parts)}:v=1:a={int(bool(sound))}[v]{'[a]' if sound else ''}"]), "[a]" if sound else ""


def _cut(film: Path, facts: dict, options: dict, out: Path, held: Path) -> dict:
    """Parts of a film, exactly from frame to frame. When one part begins where the film can be begun at, its picture is copied."""
    times, keys, end = _frames(film, facts)
    whole = max(end, facts["long"])
    parts = _on_frames(_parts(options["parts"], whole), times, end, whole)
    frames, starts = sum(one["last"] - one["first"] + 1 for one in parts), [float(at) for at in np.cumsum([0.0, *(one["until"] - one["from"] for one in parts)])]
    if frames == len(times) and len(parts) == 1:
        raise Unusable("this part is the whole video", "Name a shorter one.", field="parts")
    wanted = [at - one["from"] + before for one, before in zip(parts, starts) for at in times[one["first"]:one["last"] + 1]]
    seconds = starts[len(parts) - 1] + parts[-1]["to"] - parts[-1]["from"]   # of the picture
    copied = len(parts) == 1 and _copied(film, facts, parts[0], keys, wanted, out)
    if not copied:
        lines, sound = _pieces(facts, parts, _whole_pixels(facts), whole)
        _run(*_read(film, parts), "-filter_complex", lines, "-map", "[v]", *(["-map", sound] if sound else []), *_written(facts), *CLOCK, *(_loud(facts["sound"]) if sound else []),
             *PLAIN, "-movflags", "+faststart", out)
    now = _proved(out, facts, frames=frames, seconds=seconds, sound=bool(facts["sound"]), times=wanted)
    now["off"] = _in_step(film, out, [(one["from"], at, one["until"] - one["from"]) for one, at in zip(parts, starts)]) if facts["sound"] else None
    listed = ", ".join(f"{_stamp(one['from'])} to {_stamp(one['until'])}" for one in parts)
    said = [f"{'The part' if len(parts) == 1 else f'{len(parts)} parts, one behind the other,'} {listed}: {_said(starts[-1])} and {frames} frames."]
    said.append("Nothing was written anew, so the picture and the sound are the original's own." if copied else
                f"The picture was written anew so that the cut stands on the exact frame{', and it keeps its high dynamic range' if facts['hdr'] else ''}.")
    return {"suffix": "cut", "measured": {**now, "copied": copied, "parts": [{"from": round(one["from"], 3), "to": round(one["until"], 3)} for one in parts]}, "said": said}


def _stamp(second: float) -> str:
    return f"{int(second // 60)}:{second % 60:05.2f}"


def _copied(film: Path, facts: dict, part: dict, keys: list[bool], wanted: list[float], out: Path) -> bool:
    """Cut without writing the picture anew, when the part begins at a frame that needs none before it. Whether it did is counted
    afterwards: a file that has one frame more or less, or shows one at another time, is thrown away."""
    sound = facts["sound"]
    if not keys[part["first"]] or facts["codec"] not in AS_THEY_ARE or out.suffix[1:] not in KEEPS or film.suffix.lower().lstrip(".") not in (*KEEPS, "m4v"):
        return False
    if sound and sound["codec"] not in ("aac", "mp3", "ac3", "eac3", "alac") and not (out.suffix == ".mov" and sound["codec"].startswith("pcm")):
        return False
    try:
        _run("-ss", f"{part['from']:.6f}", "-t", f"{part['until'] - part['from'] - EDGE:.6f}", "-i", film, "-map", f"0:{facts['stream']}", *(["-map", f"0:{sound['stream']}"] if sound else []),
             "-c", "copy", *PLAIN, "-strict", "unofficial", "-movflags", "+faststart", out)
        _proved(out, facts, frames=len(wanted), seconds=part["to"] - part["from"], sound=bool(sound), times=wanted)
        for at in {0.0, max(0.0, part["to"] - part["from"] - 2)}:   # every frame of its two ends can be read
            told = audio._run_ffmpeg(["-v", "error", "-ss", f"{at:.3f}", "-t", "2", "-i", str(out), "-map", "0:v:0", "-f", "null", "-"], timeout=600)
            if (told.stderr or "").strip():
                raise RuntimeError(told.stderr[-200:])
        if sound:
            _in_step(film, out, [(part["from"], 0.0, part["until"] - part["from"])])
            if abs(_facts(out)["sound"]["ends"] - (part["until"] - part["from"])) > 0.1:
                raise RuntimeError("the sound does not end with the part")
        return True
    except (RuntimeError, Unusable):
        out.unlink(missing_ok=True)
        return False


def _fitting(facts: dict, most: int, said: str) -> dict:
    """How a film is written so that it fits in so many bytes: the bits a second of its picture and its sound, its short side and its rate."""
    seconds, sound = facts["long"], facts["sound"]
    beside = facts["frames"] * 16 + seconds * 500 + 6000   # what the file needs to say where each frame lies
    all_ = (most * SPARE - beside) * 8 / seconds
    heard = 0 if not sound else next((rate for least, rate in ((1_200_000, 128_000), (600_000, 96_000), (260_000, 64_000), (120_000, 40_000)) if all_ >= least), 24_000)
    left, short, wide = all_ - heard, min(facts["width"], facts["height"]), max(facts["width"], facts["height"]) / min(facts["width"], facts["height"])

    def share(side: float, rate: float) -> float:
        return left / (side * side * wide * rate)
    rates = [facts["fps"], *([facts["fps"] / 2] if facts["fps"] > 45 else [])]
    sides = [short, *(side for side in SIDES if side < short * 0.95)]
    found = next(((side, rate) for rate in rates for side in sides if share(side, rate) >= FINE and (side >= min(540, short) or rate == rates[-1])), (sides[-1], rates[-1]))
    if share(*found) < LEAST:
        need = (LEAST * sides[-1] ** 2 * wide * rates[-1] + 24_000) * seconds / 8 / SPARE + beside
        step = 1e6 if need > 1e7 else 1e5 if need > 1e6 else 1e4
        raise Unusable(f"{_said(seconds)} of video do not fit in {said} so that anybody could watch it", f"Name at least {_heavy(int(np.ceil(need / step) * step))}, or cut the video first with --do trim.", field="size")
    return {"picture": left, "sound": heard, "short": round(found[0]), "rate": found[1]}


def _smaller(film: Path, facts: dict, options: dict, out: Path, held: Path) -> dict:
    """A smaller file of a film: the best picture that fits in a size, or one quality whatever the size."""
    sound, colours = facts["sound"], _sdr(film, facts)
    short = min(facts["width"], facts["height"])

    def picture(side: int, rate: float) -> list[str]:
        w, h = (_even(facts[one] * min(1.0, side / short)) for one in ("width", "height"))
        size = [f"scale={w}:{h}:flags=lanczos", "setsar=1"] if (w, h) != (facts["stored"]["width"], facts["stored"]["height"]) or side < short else []
        size = size if (w, h) != (facts["width"], facts["height"]) or facts["width"] != facts["stored"]["height" if facts["turned"] else "width"] or w % 2 or h % 2 else []
        return ["-vf", ",".join([*colours, *size, *([f"fps={change_clip._rate(rate)}"] if rate < facts["fps"] else []), "null"])]
    ends = [*PLAIN, "-movflags", "+faststart"]
    reads = ["-i", film, "-map", f"0:{facts['stream']}"]
    hears = ["-map", f"0:{sound['stream']}", "-af", TWO if sound["channels"] > 2 else HEARD] if sound else []
    wanted, tries = _bytes(options["size"]) if options.get("size") else None, []
    if wanted:
        plan = _fitting(facts, wanted, options["size"])
        look, bits = picture(plan["short"], plan["rate"]), plan["picture"]
        quick = "faster" if facts["frames"] * plan["short"] ** 2 > 36_000 * 1080 ** 2 else "medium"
        for _ in range(4):
            how = ["-c:v", "libx264", "-preset", quick, "-b:v", round(bits), "-maxrate", round(bits * 2.5), "-bufsize", round(bits * 5), "-pix_fmt", "yuv420p", "-passlogfile", held / "pass", *CLOCK]
            if not tries:
                _run(*reads, *look, *how, "-pass", 1, "-an", "-f", "null", "-")
            _run(*reads, *hears, *look, *how, "-pass", 2, *(["-c:a", "aac", "-b:a", plan["sound"], *(["-ac", 1] if plan["sound"] < 48_000 else ["-ac", 2])] if sound else []), *ends, out)
            tries.append(out.stat().st_size)
            if tries[-1] <= wanted:
                break
            bits *= min(0.97, wanted / tries[-1] * 0.97)
        if tries[-1] > wanted:
            raise RuntimeError(f"it came out at {_heavy(tries[-1])}, over the {options['size']} that were asked for")
        side, rate = plan["short"], plan["rate"]
    else:
        crf, most = QUALITY[options.get("quality") or "balanced"]
        side, rate = min(short, most or short), facts["fps"]
        for again in (0, 4, 8):
            _run(*reads, *hears, *picture(side, rate), "-c:v", "libx264", "-preset", "medium" if facts["frames"] * side ** 2 < 36_000 * 1080 ** 2 else "faster", "-crf", crf + again,
                 "-pix_fmt", "yuv420p", *CLOCK, *(["-c:a", "aac", "-b:a", "128k", "-ac", 2] if sound else []), *ends, out)
            if out.stat().st_size < facts["bytes"] * 0.9:
                break
        else:
            raise Unusable(f"the video is packed well already: it has {_heavy(facts['bytes'])}, and it came out at {_heavy(out.stat().st_size)}", 'Name a size, such as --size "10 MB", when it has to be smaller all the same.')
    halved = rate < facts["fps"]
    now = _proved(out, facts, frames=None if halved else facts["frames"], seconds=facts["seconds"], sound=bool(sound), side=side)
    now["off"] = _in_step(film, out, [(0.0, 0.0, facts["seconds"])]) if sound else None
    said = [f"{_heavy(facts['bytes'])} became {_heavy(now['bytes'])}, {_said(facts['long'])} at {now['width']} x {now['height']} pixels."]
    if now["width"] < facts["width"]:
        said.append(f"The picture is smaller than the original's {facts['width']} x {facts['height']}, because {'fewer pixels look better at this size' if wanted else 'this quality has at most that'}.")
    if halved:
        said.append(f"It plays {now['fps']:g} pictures a second in place of {facts['fps']:g}, for the same reason.")
    if facts["hdr"]:
        said.append("The high dynamic range was brought to ordinary colors, so that it looks right on every screen.")
    soft = [f"At {round(min(now['width'], now['height']))} pixels on the short side it looks soft on a large screen. More space or a shorter part gives a clearer picture."] if wanted and side < min(480, short) else []
    return {"suffix": "small", "measured": {**now, "from": {"bytes": facts["bytes"], "width": facts["width"], "height": facts["height"], "fps": facts["fps"]}}, "said": said, "warnings": soft,
            "also": [] if wanted else [{"what": "The same with a smaller file", "options": {"quality": "small"}}] if (options.get("quality") or "balanced") != "small" else []}


def _even(value: float) -> int:
    return max(2, round(value / 2) * 2)


def _nominal(film: Path, facts: dict) -> float:
    """The rate that a film is meant to have: a phone writes 29.67 for its 30."""
    rate = min(60.0, change_clip._even(film, facts)[0])
    near = min(change_clip.RATES, key=lambda one: abs(one - rate))
    return near if abs(near / rate - 1) < 0.02 else rate


def _joined(film: Path, facts: dict, options: dict, out: Path, held: Path) -> dict:
    """Clips behind each other in one layout: the shape of the first one, the size of the largest, one rate, and one kind of sound."""
    films = [film, *(Path(one) for one in options["with"])]
    all_ = [facts, *(_facts(one) for one in films[1:])]
    shorts = [min(one["width"], one["height"]) for one in all_]
    side = max(shorts) if max(shorts) <= 1080 or min(shorts) > 1080 else 1080
    own = facts["width"] / facts["height"]
    near = next((shape for shape in SHAPES if abs(shape / own - 1) < 0.015), own)   # 1088 x 1920 is meant as 9:16
    wide, high = _even(side * max(near, 1)), _even(side * max(1 / near, 1))
    if len(set(shorts)) == 1 and abs(side - shorts[0]) < 1 and all(abs(one["width"] / one["height"] / own - 1) < 0.001 for one in all_):   # nothing has to give way
        wide, high = _even(facts["width"]), _even(facts["height"])
    rate = max(_nominal(one, told) for one, told in zip(films, all_))
    heard = any(one["sound"] for one in all_)
    lines, names, long, fitted = [], "", [], []
    for n, (one, told) in enumerate(zip(films, all_)):
        shown = _frames(one, told)[2]
        ends = max(shown, told["sound"]["ends"]) if told["sound"] and shown + 0.1 < told["sound"]["ends"] < shown + 30 else shown   # a sound that goes on keeps its last picture
        count = max(1, round(ends * rate))
        long.append(count)
        steps = [*_sdr(one, told), f"fps={change_clip._rate(rate)}:start_time=0"]
        same = abs(told["width"] / told["height"] / (wide / high) - 1) < 0.015
        fitted.append(same)
        after = [f"tpad=stop_mode=clone:stop=-1,trim=end_frame={count}", "setpts=PTS-STARTPTS", "setsar=1", "format=yuv420p", change_clip.NAMED]
        turned = "scale=iw*sar:ih,setsar=1," if told["stored"]["width"] != told["height" if told["turned"] else "width"] else ""
        matrix = "" if told["hdr"] else f"scale=in_color_matrix={change_clip.MATRICES.get(told['matrix'], 'bt709')}:out_color_matrix=bt709:out_range=tv,"
        if same:
            lines.append(f"[{n}:{told['stream']}]{','.join(steps)},{matrix}scale={wide}:{high}:flags=lanczos,{','.join(after)}[v{n}]")
        else:   # the whole clip, over a soft copy of itself
            small = f"{_even(wide / 8)}:{_even(high / 8)}"
            lines.append(f"[{n}:{told['stream']}]{','.join(steps)},{matrix}{turned}split=2[near{n}][far{n}];"
                         f"[far{n}]scale={small}:force_original_aspect_ratio=increase,crop={small},gblur=sigma={max(4, high // 110)}:steps=2,eq=brightness=-0.08,scale={wide}:{high}:flags=bicubic,setsar=1[soft{n}];"
                         f"[near{n}]scale={wide}:{high}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,setsar=1[whole{n}];"
                         f"[soft{n}][whole{n}]overlay=(W-w)/2:(H-h)/2,{','.join(after)}[v{n}]")
        names += f"[v{n}]"
        if heard:
            lasts = f"{count / rate:.6f}"
            source = f"[{n}:{told['sound']['stream']}]aresample=48000:{EVEN}{TWO.removeprefix(HEARD) if told['sound']['channels'] > 2 else ''},aformat=sample_fmts=fltp:channel_layouts=stereo,apad=whole_dur={lasts}" if told["sound"] \
                else "anullsrc=r=48000:cl=stereo,aformat=sample_fmts=fltp:channel_layouts=stereo"
            lines.append(f"{source},atrim=0:{lasts}[a{n}]")
            names += f"[a{n}]"
    lines.append(f"{names}concat=n={len(films)}:v=1:a={int(heard)}[v]{'[a]' if heard else ''}")
    listed = held / "lines.txt"
    listed.write_text(";\n".join(lines), encoding="utf-8")
    quick = sum(long) * wide * high > 3600 * 1920 * 1080
    _run(*(word for one in films for word in ("-i", one)), "-filter_complex", ";".join(lines), "-map", "[v]", *(["-map", "[a]"] if heard else []), "-r", change_clip._rate(rate),
         "-c:v", "libx264", "-crf", 17, "-preset", "faster" if quick else "medium", *change_clip.WEB, *(["-c:a", "aac", "-b:a", "256k"] if heard else []), *PLAIN, "-movflags", "+faststart", out)
    now = _proved(out, {**facts, "width": wide, "height": high}, frames=sum(long), seconds=sum(long) / rate, sound=heard)
    starts = [float(at) / rate for at in np.cumsum([0, *long])]
    now["off"] = max((_in_step(one, out, [(0.0, at, min(count / rate, told["sound"]["ends"]))]) for one, told, at, count in zip(films, all_, starts, long) if told["sound"]), default=None, key=lambda off: abs(off or 0.0))
    said = [f"{len(films)} clips in one video: {_said(now['seconds'])} at {wide} x {high} pixels and {now['fps']:g} pictures a second, in the shape of the first clip."]
    if odd := [one.name for one, same in zip(films, fitted) if not same]:
        said.append(f"{', '.join(odd[:4])} {'has' if len(odd) == 1 else 'have'} another shape, so {'it stands' if len(odd) == 1 else 'they stand'} whole over a soft copy of {'itself' if len(odd) == 1 else 'themselves'}.")
    if quiet := [one.name for one, told in zip(films, all_) if not told["sound"]] if heard else []:
        said.append(f"{', '.join(quiet[:4])} {'has' if len(quiet) == 1 else 'have'} no sound, so it is silent there.")
    if max(shorts) > side:
        said.append(f"The clips have different sizes, so the larger ones were brought down to {side} pixels on the short side.")
    levels = sorted((_level(one, told), one.name) for one, told in zip(films, all_) if told["sound"])
    uneven = [f"{levels[0][1]} is much quieter than {levels[-1][1]}, by about {levels[-1][0] - levels[0][0]:.0f} dB. The loudness of the clips was not changed."] \
        if levels and levels[-1][0] - levels[0][0] > 9 else []
    if any(one["hdr"] for one in all_):
        said.append("High dynamic range was brought to ordinary colors, so that all clips look alike.")
    return {"suffix": "joined", "measured": {**now, "starts": [round(at, 3) for at in starts[:-1]]}, "said": said, "warnings": uneven}


def _gif(film: Path, facts: dict, options: dict, out: Path, held: Path) -> dict:
    """A GIF of a film, or of parts of it, with colours of its own."""
    times, _, end = _frames(film, facts)
    parts = _on_frames(_parts(options["parts"], end), times, end) if options.get("parts") else [{"first": 0, "last": len(times) - 1, "from": 0.0, "to": end, "until": end}]
    seconds, silent = sum(one["to"] - one["from"] for one in parts), {**facts, "sound": None}
    wanted = _bytes(options["size"]) if options.get("size") else None
    width, rate = min(int(options.get("width") or GIF_WIDE), facts["width"]), GIF_RATE
    least = width * 0.6
    for _ in range(7):
        lines, _ = _pieces(silent, parts, _sdr(film, facts), end)
        lines += f";[v]fps={rate}:start_time=0,scale={_even(width)}:{_even(width * facts['height'] / facts['width'])}:flags=lanczos,setsar=1,split=2[one][two];[one]palettegen=stats_mode=diff[colours];[two][colours]paletteuse=dither=sierra2_4a:diff_mode=rectangle[g]"
        _run(*_read(film, parts), "-filter_complex", lines, "-map", "[g]", "-loop", 0, out)
        over = out.stat().st_size / wanted if wanted else 0.0
        if over <= 1:
            break
        width *= 0.96 / over ** 0.5   # its bytes go with its pixels
        if width < least and rate > 8:   # fewer pictures a second, before it gets too small to see
            width, rate = min(least, width * (rate / 8) ** 0.5), 8
        if width < 100:
            break
    if over > 1:
        raise Unusable(f"{_said(seconds)} of this video do not fit in a GIF of {options['size']}", "Name a shorter part with --parts, or more space.", field="size")
    now = given.measured(out)
    if abs(now["seconds"] - seconds) > 1.5 / rate + 0.05:
        raise RuntimeError(f"the GIF has {now['seconds']:.2f} s, and the part has {seconds:.2f} s")
    heavy = out.stat().st_size
    return {"suffix": "loop", "measured": {"width": now["width"], "height": now["height"], "frames": now["frames"], "fps": rate, "seconds": now["seconds"], "bytes": heavy},
            "said": [f"A GIF of {_said(now['seconds'])} at {now['width']} x {now['height']} pixels, {_heavy(heavy)}. It plays again and again, and it has no sound."],
            "warnings": [f"It has {_heavy(heavy)}, and many places take at most 8 to 15 MB. A shorter part with --parts, or --size \"8 MB\", makes it smaller."] if heavy > 10_000_000 and not wanted else []}


# --- whether it is right

def _level(film: Path, facts: dict) -> float:
    """How loud the loud half of a film is, in decibels, by up to a minute of it."""
    heard = _heard(film, 0.0, min(60.0, facts["sound"]["ends"]))
    parts = heard[:len(heard) // 800 * 800].reshape(-1, 800)
    return float(20 * np.log10(np.percentile(np.sqrt((parts ** 2).mean(axis=1)), 75) / 32768 + 1e-6)) if len(parts) else -120.0


def _length(sound: Path) -> float:
    return _second(audio._run_ffprobe(["-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(sound)]).stdout.strip())


def _proved(out: Path, facts: dict, *, frames: int | None, seconds: float, sound: bool, times: list[float] | None = None, side: int | None = None) -> dict:
    """What a finished film measures. It raises when that is not what it has to be, so that no wrong file is handed over."""
    now, step = given.measured(out), 1 / max(1.0, facts["fps"])
    wrong = []
    if frames is not None and now["frames"] != frames:
        wrong.append(f"{now['frames']} frames in place of {frames}")
    if abs(now["seconds"] - seconds) > max(0.05, 1.6 * step):
        wrong.append(f"{now['seconds']:.2f} s in place of {seconds:.2f}")
    if now["sound"] != sound:
        wrong.append("sound where none belongs" if now["sound"] else "no sound")
    wide = facts["width"] * (side / min(facts["width"], facts["height"]) if side else 1)
    high = facts["height"] * (side / min(facts["width"], facts["height"]) if side else 1)
    if abs(now["width"] - wide) > 2 or abs(now["height"] - high) > 2:
        wrong.append(f"{now['width']} x {now['height']} pixels in place of {wide:.0f} x {high:.0f}")
    if times is not None and not wrong:
        start = _second(json.loads(audio._run_ffprobe(["-v", "error", "-show_entries", "format=start_time", "-of", "json", str(out)]).stdout or "{}").get("format", {}).get("start_time"))
        stands, _ = given._shown(out, 0, start)
        if len(stands) == len(times) and (late := max(abs(a - b) for a, b in zip(stands, times))) > max(0.02, 0.6 * step):
            wrong.append(f"a frame {late:.3f} s from its place")
    if wrong:
        raise RuntimeError(f"the finished file has {', '.join(wrong)}")
    return {**{key: now[key] for key in ("width", "height", "frames", "fps", "seconds", "sound")}, "bytes": out.stat().st_size}


def _heard(film: Path, start: float, seconds: float) -> np.ndarray:
    """A stretch of the sound of a film, in one channel at 8 kHz, by the clock of the film: where nothing sounds yet it is silent."""
    streams = json.loads(audio._run_ffprobe(["-v", "error", "-select_streams", "a", "-show_entries", "stream=index,codec_name:stream_disposition=default", "-of", "json", str(film)]).stdout or "{}").get("streams") or []
    good = [one for one in streams if one.get("codec_name") not in UNPLAYED]
    index = next((one["index"] for one in good if (one.get("disposition") or {}).get("default")), good[0]["index"])
    told = audio._run_ffmpeg(["-v", "error", "-ss", f"{start:.6f}", "-t", f"{seconds:.6f}", "-i", str(film), "-map", f"0:{index}", "-af", f"aresample=8000:{EVEN}", "-ac", "1", "-f", "s16le", "-"], binary=True)
    return np.frombuffer(told.stdout, np.int16).astype(np.float32)


def _in_step(film: Path, out: Path, parts: list[tuple[float, float, float]]) -> float | None:
    """How far the sound of a finished file stands from its place, in seconds, at its worst part: each part as where it begins in the
    original, where in the file, and how long it is. None when it is too quiet to tell. It raises when the sound is off."""
    worst: float | None = None
    for there, here, long in parts[:12]:
        inside = max(0.0, min(long - 4.0, long * 0.4))   # not where it begins, because a cut softens that
        length = min(12.0, long - inside)
        if length < 0.4:
            continue
        one, two = _heard(film, there + inside, length), _heard(out, here + inside, length)
        size = min(len(one), len(two))
        if size < 2000 or min(np.abs(one[:size]).max(), np.abs(two[:size]).max()) < 60:
            continue
        one, two = one[:size] - one[:size].mean(), two[:size] - two[:size].mean()
        wide = 1 << int(np.ceil(np.log2(2 * size)))
        alike = np.fft.irfft(np.fft.rfft(two, wide) * np.conj(np.fft.rfft(one, wide)), wide)
        reach = min(size - 1, 8000)
        near = np.concatenate([alike[-reach:], alike[:reach + 1]])
        at = int(np.argmax(near))
        if near[at] < 0.4 * float(np.sqrt((one ** 2).sum() * (two ** 2).sum())):
            continue   # a hum or a noise says nothing of its place
        off = (at - reach) / 8000
        if worst is None or abs(off) > abs(worst):
            worst = off
    if worst is not None and abs(worst) > OFF:
        raise RuntimeError(f"the sound stands {worst:+.3f} s from its place")
    return None if worst is None else round(worst, 4)
