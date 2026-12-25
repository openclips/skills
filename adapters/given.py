"""A file as a person gives it to an Agent Tool: opened, checked and made plain, before anything has a price."""
from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path

import cv2
import numpy as np

from adapters import audio, personal

MOST = 60_000_000              # the pixels of the largest photo that is taken, so that this computer keeps its memory
HEAVIEST = 2_000_000_000       # the bytes of the largest file that is read, where a model sets no limit of its own
HDR = ("smpte2084", "arib-std-b67")   # the brightness curves of a clip in HDR colours
UNREAD = ("the file cannot be opened as a picture", "Give a JPEG, PNG, WebP or HEIC photo.")
UNSEEN = ("the file cannot be opened as a clip", "Give an MP4 or MOV file that plays on this computer.")


class Unusable(ValueError):
    """A file, or a call, that cannot be used: the rule, and what to do about it. `field` names the option that it is about,
    when that is not the file. `ask` is a question that only the person can answer, such as one about their rights, and `with_`
    holds the options of the call that follows it, with None for one that does not belong to it."""

    def __init__(self, rule: str, fix: str, *, field: str | None = None, ask: str | None = None, with_: dict | None = None):
        super().__init__(rule)
        self.rule, self.fix, self.field, self.ask, self.with_ = rule, fix, field, ask, with_


def is_clip(blob: bytes) -> bool:
    """Whether these first bytes open a film."""
    return blob[:4] == b"\x1aE\xdf\xa3" or (blob[4:8] in (b"ftyp", b"moov", b"wide", b"mdat") and not personal.is_heic(blob)
                                            and blob[8:12] != b"avif")


def is_picture(blob: bytes) -> bool:
    """Whether these first bytes open a picture of a kind that every tool takes."""
    return blob.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")) or (blob[:4] == b"RIFF" and blob[8:12] == b"WEBP") or personal.is_heic(blob)


def ending(blob: bytes) -> str:
    return "png" if blob.startswith(b"\x89PNG") else "webp" if blob.startswith(b"RIFF") else "jpg"


def _of_another_screen(photo) -> bool:
    """Whether the colours of a photo need a conversion for the web. A profile that cannot be read, or that belongs to
    another kind of picture, is no reason to refuse a photo that opens."""
    from PIL import ImageCms

    profile = photo.info.get("icc_profile")
    if not profile or photo.mode in ("L", "LA") or photo.mode.startswith("I"):
        return False
    try:
        space = ImageCms.ImageCmsProfile(io.BytesIO(profile)).profile.xcolor_space.strip()
        return space == ("CMYK" if photo.mode == "CMYK" else "RGB") and personal._is_wide(profile)
    except Exception:
        return False


def upright(blob: bytes) -> bytes:
    """A photo as people see it: turned the way it was held, in the colours of the web and 8 bits. The same bytes when it
    is that already."""
    from PIL import Image, ImageCms, ImageOps

    try:
        if personal.is_heic(blob):
            blob = personal.from_heic(blob)
        with Image.open(io.BytesIO(blob)) as photo:
            if photo.format in ("PNG", "WEBP") and getattr(photo, "is_animated", False):
                raise Unusable("the picture moves, and only its first frame would be left", "Save the frame that you want as a picture of its own.")
            if photo.width * photo.height > MOST:
                raise Unusable(f"the photo has {photo.width} x {photo.height} pixels, more than this command takes",
                               f"Give a copy with at most {MOST // 1_000_000} megapixels.")
            profile, other = photo.info.get("icc_profile"), _of_another_screen(photo)
            if photo.mode in ("RGB", "L", "RGBA", "LA") and not other and photo.getexif().get(0x0112, 1) == 1:
                return blob
            photo = ImageOps.exif_transpose(photo)
            if photo.mode.startswith("I"):   # grey in 16 bits
                photo = Image.fromarray((np.asarray(photo).astype(np.uint32) / 257).round().astype(np.uint8))
            clear = photo.convert("RGBA").getchannel("A") if "A" in photo.getbands() or "transparency" in photo.info else None
            if other:
                flat = photo if photo.mode == "CMYK" else photo.convert("RGB")
                photo = ImageCms.profileToProfile(flat, ImageCms.ImageCmsProfile(io.BytesIO(profile)), ImageCms.createProfile("sRGB"),
                                                  outputMode="RGB")
            photo, out = photo.convert("RGB"), io.BytesIO()
            if clear is not None:
                photo.putalpha(clear)
            photo.info.clear()
            photo.save(out, "PNG")
            return out.getvalue()
    except Unusable:
        raise
    except Exception:
        raise Unusable(*UNREAD) from None


def opened(blob: bytes) -> np.ndarray:
    """The pixels of a picture, in 8 bits, with its transparency when it has one."""
    picture = cv2.imdecode(np.frombuffer(blob, np.uint8), cv2.IMREAD_UNCHANGED)
    if picture is None:
        raise Unusable(*UNREAD)
    if picture.dtype != np.uint8:
        picture = (picture / 257).astype(np.uint8)
    return cv2.cvtColor(picture, cv2.COLOR_GRAY2BGR) if picture.ndim == 2 else picture


def _ratio(said: object) -> float:
    """A rate or a shape as ffprobe writes it, `30000/1001` or `64:45`. 0 when it says nothing."""
    over, _, under = str(said or "").replace(":", "/").partition("/")
    try:
        return float(over) / float(under or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _shown(path: Path, stream: int, start: float) -> tuple[list[float], float]:
    """When each frame that is shown comes, in seconds from the start of the file, and how long the last one stays.
    A clip that was cut without being written anew still holds the frames before the cut, and nobody sees those."""
    told = audio._run_ffprobe(["-v", "error", "-select_streams", str(stream), "-show_entries", "packet=pts_time,dts_time,duration_time,flags",
                               "-of", "json", str(path)], timeout=300).stdout
    found = []
    for packet in json.loads(told or "{}").get("packets") or ():
        at = next((packet[key] for key in ("pts_time", "dts_time") if packet.get(key) not in (None, "N/A")), None)
        if at is not None and "D" not in packet.get("flags", ""):
            lasts = packet.get("duration_time")
            found.append((float(at) - start, float(lasts) if lasts not in (None, "N/A") else 0.0))
    found.sort()
    return [at for at, _ in found], found[-1][1] if found else 0.0


def shown(path: Path) -> list[float]:
    """When each frame of a film without sound comes, in seconds from its start as the file has it."""
    return _shown(path, 0, 0.0)[0]


def _off(times: list[float], fps: float) -> float:
    """The largest error in seconds when the frames are counted and not timed: how far the picture and the sound of a
    clip run apart for whoever takes its frames as even."""
    return max(abs(at - n / fps) for n, at in enumerate(times))


def answered(blob: bytes) -> np.ndarray:
    """The pixels of a picture that the service made. When it is damaged, that is no fault of the person's file."""
    try:
        return opened(blob)
    except Unusable:
        raise Unusable("the picture that the service sent is damaged", "Report this fault. The paid file is kept.") from None


def measured(path: Path) -> dict:
    """A clip as it plays: width and height as people see them (`stored` is what the file holds, and `turned` says that it
    lies on its side there), the frames that are shown, its rate, the seconds from its first frame to the end of its last,
    whether it has sound, and the `matrix` of its colours, which a player guesses when the file does not name it. `steady`
    says that frame n stands at n / fps, counted from the start of the file, to within one frame."""
    try:
        info = json.loads(audio._run_ffprobe(["-v", "error", "-show_entries",
                                              "stream=index,codec_type,width,height,sample_aspect_ratio,avg_frame_rate,r_frame_rate,"
                                              "color_transfer,color_space:stream_side_data=rotation"
                                              ":stream_disposition=attached_pic:format=start_time", "-of", "json", str(path)]).stdout or "{}")
        streams = info.get("streams") or []
        film = next(s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic"))
        start = (info.get("format") or {}).get("start_time")
        times, lasts = _shown(path, int(film["index"]), float(start) if start not in (None, "N/A") else 0.0)
        width, height = int(film["width"]), int(film["height"])
        if min(width, height, len(times)) < 1:
            raise ValueError("it holds no picture")
        told = [rate for name in ("avg_frame_rate", "r_frame_rate") if (rate := _ratio(film.get(name))) > 0]
        between = (times[-1] - times[0]) / (len(times) - 1) if len(times) > 1 else 0.0
        seconds = times[-1] - times[0] + (lasts or between or 1 / (told or [25.0])[0])
        fps = next((rate for rate in told if _off(times, rate) <= 1.05 / rate), 0.0)
        steady = fps > 0
        fps = fps or len(times) / seconds
        turned = any(abs(int(side.get("rotation") or 0)) % 180 == 90 for side in film.get("side_data_list") or ())
        seen = max(1, round(width * (_ratio(film.get("sample_aspect_ratio")) or 1.0))), height
        matrix = film.get("color_space")
        if matrix in (None, "unknown", "reserved"):
            matrix = "bt709" if max(width, height) >= 1280 or min(width, height) >= 720 else "smpte170m"
    except (StopIteration, KeyError, ValueError, RuntimeError, OSError, subprocess.SubprocessError):
        raise Unusable(*UNSEEN) from None
    return {"width": seen[turned], "height": seen[not turned], "stored": {"width": width, "height": height}, "turned": turned, "frames": len(times),
            "fps": round(fps, 3), "seconds": round(seconds, 3), "steady": steady, "hdr": film.get("color_transfer") in HDR,
            "matrix": matrix, "sound": any(s.get("codec_type") == "audio" for s in streams)}
