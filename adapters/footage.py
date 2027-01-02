"""What a camera wrote: the size of a clip as it is shown, its high dynamic range, and where the person stands.

A phone writes a tall clip lying down with a turn beside it, and an iPhone writes HDR unless told not to. The
films that are made here are SDR: an HDR clip in one of them loses its colour, and the engine draws no captions
over it. So the recording is brought to SDR when it is cut, by a table that is worked out here once."""
from __future__ import annotations

import functools
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np

ROOM = 1.3          # how much larger than the film a clip is kept, for a punch-in
TABLE = 33          # the points on each side of the colour table
SDR_WHITE = 203.0   # nits: where the white of an SDR picture lies in HDR (BT.2408)
_TRANSFER = {"arib-std-b67": "hlg", "smpte2084": "pq"}
_TO_BT2020 = np.array([[0.6274, 0.3293, 0.0433], [0.0691, 0.9195, 0.0114], [0.0164, 0.0880, 0.8956]])


def shown(path: Path) -> dict:
    """`{"width", "height", "hdr"}` of a clip as a person sees it. `hdr` is `hlg`, `pq` or None. Empty when unreadable."""
    try:
        stat = Path(path).stat()
    except OSError:
        return {}
    return dict(_shown(str(path), stat.st_size, stat.st_mtime_ns))


@functools.lru_cache(maxsize=256)
def _shown(path: str, size: int, changed_ns: int) -> tuple[tuple[str, object], ...]:
    from adapters import audio

    try:
        proc = audio._run_ffprobe(["-v", "error", "-select_streams", "v:0", "-show_entries",
                                   "stream=width,height,color_transfer:stream_side_data=rotation", "-of", "json", path])
        stream = (json.loads(proc.stdout or "{}").get("streams") or [{}])[0]
        width, height = int(stream["width"]), int(stream["height"])
        turn = next((int(d["rotation"]) for d in stream.get("side_data_list") or () if "rotation" in d), 0)
    except Exception:   # no ffprobe, or no picture in the file: whoever asks goes on without
        return ()
    if turn % 180:
        width, height = height, width
    return (("width", width), ("height", height), ("hdr", _TRANSFER.get(str(stream.get("color_transfer")))))


def ready(path: Path, frame: tuple[int, int] | None) -> list[str]:
    """The ffmpeg filters that make a clip fit for a film of size `frame`: no larger than a punch-in needs, and SDR.
    A 4K clip is four times the work in every later step, and none of it is seen."""
    clip = shown(path)
    if not clip:
        return []
    w, h = kept_size(path, frame)
    size = f"{w}:{h}" if (w, h) != (clip["width"], clip["height"]) else ""
    if (hdr := clip["hdr"]):
        return [f"scale={size + ':' if size else ''}flags=bicubic:in_color_matrix=bt2020:in_range=tv,format=gbrp10le",
                f"lut3d=file={_quoted(_table(hdr))}:interp=tetrahedral",
                "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                "setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709"]
    return [f"scale={size}:flags=bicubic"] if size else []


def kept_size(path: Path, frame: tuple[int, int] | None) -> tuple[int, int]:
    """The size of a clip once it is made ready for a film of size `frame`."""
    clip = shown(path)
    w, h = clip["width"], clip["height"]
    scale = min(1.0, max(frame[0] / w, frame[1] / h) * ROOM) if frame else 1.0
    return (round(w * scale / 2) * 2, round(h * scale / 2) * 2) if scale < 0.95 else (w, h)


def lifted(size: tuple[int, int], share: float, tag: str) -> str:
    """The ffmpeg filters that move a picture up by a share of its height. What is under it goes on below, mirrored,
    ever softer and darker: the lowest part of a tall film lies under the channel's own buttons and words."""
    w, h = size
    up = max(2, round(h * share / 2) * 2)
    soft = "A*(1-Y/H)+B*(Y/H)"
    return (f"split=2[up{tag}][low{tag}];[up{tag}]crop={w}:{h - up}:0:{up}[top{tag}];"
            f"[low{tag}]crop={w}:{up}:0:{h - up},vflip,split=2[near{tag}][far{tag}];[far{tag}]gblur=sigma={max(4, h // 45)}:steps=3[mist{tag}];"
            f"[near{tag}][mist{tag}]blend=c0_expr='A*(1-Y/H)+B*(1-0.6*Y/H)*(Y/H)':c1_expr='{soft}':c2_expr='{soft}'[under{tag}];"
            f"[top{tag}][under{tag}]vstack=2")


def picture(path: Path, at: float) -> bytes | None:
    """One frame of a clip as a JPEG, as people see it. None when it cannot be taken out."""
    from adapters import audio

    proc = subprocess.run([audio._command_binary("ffmpeg"), "-v", "error", "-ss", f"{at:.3f}", "-i", str(path), "-map", "0:v:0", "-frames:v", "1", "-q:v", "2",
                           "-f", "image2pipe", "-c:v", "mjpeg", "-"], capture_output=True, timeout=60, check=False)
    return proc.stdout if proc.returncode == 0 and proc.stdout else None


def _quoted(path: Path) -> str:
    """A path as the argument of a filter: escaped once for the filter and once for the chain that it is in."""
    escaped = re.sub(r"([\\':])", r"\\\1", str(path))
    return re.sub(r"([\\'\[\],;])", r"\\\1", escaped)


def _table(hdr: str) -> Path:
    """The colour table from HLG or PQ in BT.2020 to SDR in BT.709: SDR white at 203 nits stays white, and what is
    brighter rolls off softly instead of clipping. It is kept in the temporary folder."""
    axis = np.linspace(0.0, 1.0, TABLE)
    blue, green, red = np.meshgrid(axis, axis, axis, indexing="ij")
    signal = np.stack([red, green, blue], -1).reshape(-1, 3)
    if hdr == "hlg":
        a, b, c = 0.17883277, 0.28466892, 0.55991073
        scene = np.where(signal <= 0.5, signal * signal / 3.0, (np.exp((signal - c) / a) + b) / 12.0)
        luma = np.clip(scene @ np.array([0.2627, 0.6780, 0.0593]), 1e-9, None)[:, None]
        nits = scene * luma ** 0.2 * 1000.0
    else:
        root = signal ** (1.0 / 78.84375)
        nits = 10000.0 * (np.clip(root - 0.8359375, 0.0, None) / (18.8515625 - 18.6875 * root)) ** (1.0 / 0.1593017578125)
    light = np.clip(nits / SDR_WHITE @ np.linalg.inv(_TO_BT2020).T, 0.0, None)
    knee = 0.9
    light = np.where(light <= knee, light, knee + (1.0 - knee) * (1.0 - np.exp(-(light - knee) / (1.0 - knee))))
    out = np.clip(light, 0.0, 1.0) ** (1.0 / 2.4)
    text = f"LUT_3D_SIZE {TABLE}\n" + "".join("%.6f %.6f %.6f\n" % tuple(row) for row in out)
    path = Path(tempfile.gettempdir()) / f"openclips-{hdr}-{hashlib.sha256(text.encode()).hexdigest()[:12]}.cube"
    if not path.is_file():
        part = path.with_name(f"{path.name}.{id(text)}.part")
        part.write_text(text, encoding="ascii")
        part.replace(path)
    return path


def where_the_face_is(path: Path, *, looks: int = 9) -> list[float] | None:
    """The middle of the person's face as shares of the width and the height, over the whole clip; None without a face."""
    seen = _looked_at(path, looks)
    return [round(float(v), 4) for v in np.median(np.array(seen), axis=0)[:2]] if seen else None


def chin_and_eyes(path: Path, *, looks: int = 9, parts: tuple[tuple[float, float], ...] = ()) -> tuple[float, float] | None:
    """In the `parts` (seconds) of a clip that a film uses, or in all of it: how low the chin comes and how high the eyes are, as shares of the height; None without a face. A head moves
    while it talks, so the chin is where it is for most of the clip, not in the middle of its way."""
    seen = _looked_at(path, looks, parts)
    return (round(float(np.percentile([s[2] for s in seen], 80)), 4), round(float(np.median([s[3] for s in seen])), 4)) if seen else None


def _looked_at(path: Path, looks: int, parts: tuple[tuple[float, float], ...] = ()) -> tuple[tuple[float, float, float, float], ...]:
    from adapters import face

    try:
        stat = Path(path).stat()
    except OSError:
        return ()
    return _face(str(path), stat.st_size, stat.st_mtime_ns, looks, parts) if face.available() else ()


@functools.lru_cache(maxsize=128)
def _face(path: str, size: int, changed_ns: int, looks: int, parts: tuple[tuple[float, float], ...]) -> tuple[tuple[float, float, float, float], ...]:
    """The face in each of the looks: its middle (across, down), its chin and its eyes, as shares of the picture."""
    import cv2

    from adapters import face

    film = cv2.VideoCapture(path)
    seen = []
    try:
        count = int(film.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        rate = float(film.get(cv2.CAP_PROP_FPS) or 30.0)
        used = [(a * rate, b * rate) for a, b in parts] or [(0.0, float(count))]
        whole = sum(b - a for a, b in used)
        for i in range(looks):
            into = whole * (i + 0.5) / looks   # this far into what is used
            for a, b in used:
                if into <= b - a:
                    break
                into -= b - a
            film.set(cv2.CAP_PROP_POS_FRAMES, min(count - 1, int(a + into)))
            ok, picture = film.read()
            box = face.detect_face_box(picture) if ok else None
            if box:
                high, wide = picture.shape[:2]
                seen.append(((box["x"] + box["w"] / 2.0) / wide, (box["y"] + box["h"] / 2.0) / high,
                             (box["y"] + box["h"]) / high, box["eye_y"] / high))
    finally:
        film.release()
    return tuple(seen) if len(seen) * 3 >= looks else ()   # in too few of the looks, it is not whom the clip is about


def crop_position(focus: list[float], aspect: float, box: tuple[float, float], *, eye_line: float = 0.42) -> str:
    """The CSS `object-position` that keeps `focus` in sight when a clip of `aspect` (width by height) fills `box`:
    in the middle of the width, and a little above the middle of the height, where a face belongs."""
    width, height = box
    if aspect > width / height:   # the sides are cut
        whole = height * aspect
        spare = whole - width
        at = (focus[0] * whole - width / 2.0) / spare if spare > 1.0 else 0.5
        return f"{min(1.0, max(0.0, at)) * 100:.2f}% 50%"
    whole = width / aspect
    spare = whole - height
    at = (focus[1] * whole - height * eye_line) / spare if spare > 1.0 else 0.5
    return f"50% {min(1.0, max(0.0, at)) * 100:.2f}%"
