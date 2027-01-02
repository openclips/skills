"""What a phone writes into a photo or a clip beside the picture: where it was taken, when, and with which phone.

None of it helps a model or a film, and the place is often somebody's home. So a file of the person leaves this
machine, and goes into a film, without it: `picture` for photos, `clip` for video and sound. The picture and the sound
stay as they are, byte for byte, except a HEIC photo: hardly anything but a phone opens one, so it becomes a JPEG in the
colours of the web."""
from __future__ import annotations

import io
import json
import struct
import tempfile
from pathlib import Path

HEIC = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1")
HEIC_ENDINGS = frozenset({".heic", ".heif"})
SOUND_ENDINGS = frozenset({".m4a", ".mp3", ".aac", ".ogg", ".flac", ".wav"})
CLIP_ENDINGS = frozenset({".mov", ".mp4", ".m4v", ".3gp", ".mkv", ".webm"}) | SOUND_ENDINGS   # what may say where it was made
UPRIGHT = 1
QUALITY = 95
# What a clip may say of itself: how it is stored, and nothing of who made it, when and where.
_OF_THE_FILE = frozenset({"major_brand", "minor_version", "compatible_brands", "language", "handler_name", "vendor_id", "duration",
                          "bps", "number_of_frames", "number_of_bytes", "rotate", "alpha_mode"})
_TRACES = (b"ISO6709", b"\xa9xyz", b"com.apple.quicktime", b"com.android", b"iPhone")   # in a file that no tool here can read


class Unreadable(ValueError):
    """A photo that cannot be opened here."""


def is_heic(blob: bytes) -> bool:
    return blob[4:8] == b"ftyp" and blob[8:12] in HEIC


def picture(blob: bytes) -> bytes:
    """A photo without what the phone wrote beside it; the same bytes when there is nothing of that in it."""
    if blob.startswith(b"\xff\xd8"):
        return _jpeg(blob)
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return _png(blob)
    if blob.startswith(b"RIFF") and blob[8:12] == b"WEBP":
        return _webp(blob)
    if is_heic(blob):
        return from_heic(blob)
    if blob[:4] in (b"II*\0", b"MM\0*") or blob[4:12] in (b"ftypavif", b"ftypavis"):
        return _again(blob)
    return blob


def _again(blob: bytes) -> bytes:
    """A photo that is written anew, upright and with every pixel: its notes cannot be taken out of the file itself."""
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(blob)) as photo:
            kind, profile = photo.format, photo.info.get("icc_profile")
            upright = ImageOps.exif_transpose(photo)
            upright.info.clear()
            out = io.BytesIO()
            how = {"JPEG": ("JPEG", {"quality": QUALITY, "subsampling": 0}), "WEBP": ("WEBP", {"lossless": True})}.get(kind, ("PNG", {}))
            upright.save(out, how[0], **how[1], **({"icc_profile": profile} if profile else {}))
            return out.getvalue()
    except Exception as err:
        raise Unreadable(f"this photo cannot be sent without the place it was taken at ({type(err).__name__})") from None


def _turn(exif: bytes) -> int:
    """Which way up the camera was held, by the `Orientation` tag of an EXIF block."""
    try:
        order = {b"II": "<", b"MM": ">"}[exif[:2]]
        at = struct.unpack(order + "I", exif[4:8])[0]
        for i in range(struct.unpack(order + "H", exif[at:at + 2])[0]):
            tag, _, _, value = struct.unpack(order + "HHIH", exif[at + 2 + 12 * i:at + 12 + 12 * i])
            if tag == 0x0112:
                return value if 1 <= value <= 8 else UPRIGHT
    except (KeyError, struct.error):
        pass
    return UPRIGHT


def _jpeg(blob: bytes) -> bytes:
    """The picture's own segments, its colour profile and its turn. The second picture that an iPhone hides behind the
    first for an HDR screen goes too: ffmpeg 9 takes a file with one for something else than a JPEG."""
    kept, at, turn = [b"\xff\xd8"], 2, UPRIGHT
    while at + 4 <= len(blob) and blob[at] == 0xFF:
        mark = blob[at + 1]
        if mark == 0xFF:   # a fill byte
            at += 1
            continue
        if mark == 0xDA:   # the picture itself, up to its end mark
            end = _end_of_picture(blob, at)
            if turn != UPRIGHT:
                exif = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01" + struct.pack(">HH", turn, 0) + b"\0\0\0\0"
                kept.insert(1, b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif)
            clean = b"".join(kept) + blob[at:end]
            return blob if clean == blob else clean
        size = struct.unpack(">H", blob[at + 2:at + 4])[0]
        body = blob[at + 4:at + 2 + size]
        if mark == 0xE1 and body.startswith(b"Exif\0\0"):
            turn = _turn(body[6:])
        # APP0 is JFIF, APP2 the colour profile, APP14 how the colours are stored. The other notes are about the photo.
        if not (0xE1 <= mark <= 0xEF or mark == 0xFE) or mark == 0xEE or (mark == 0xE2 and body.startswith(b"ICC_PROFILE\0")):
            kept.append(blob[at:at + 2 + size])
        at += 2 + size
    # Cut short, or with something between its parts. Whoever opens it says what is wrong, unless it says where it was taken.
    return _again(blob) if b"Exif\0\0" in blob or b"ns.adobe.com/xap" in blob else blob


def _end_of_picture(blob: bytes, at: int) -> int:
    """Where the end mark of the first picture ends. In a progressive JPEG more tables and scans come before it."""
    while (at := blob.find(b"\xff", at + 1)) >= 0 and at + 1 < len(blob):
        if blob[at + 1] == 0xD9:
            return at + 2
        if blob[at + 1] not in (0x00, 0xFF) and not 0xD0 <= blob[at + 1] <= 0xD7 and at + 4 <= len(blob):
            at += 1 + struct.unpack(">H", blob[at + 2:at + 4])[0]
    return len(blob)


def _png(blob: bytes) -> bytes:
    kept, at = [blob[:8]], 8
    while at + 12 <= len(blob):
        end = at + 12 + struct.unpack(">I", blob[at:at + 4])[0]
        if blob[at + 4:at + 8] == b"eXIf" and _turn(blob[at + 8:end - 4]) != UPRIGHT:
            return _again(blob)
        if blob[at + 4:at + 8] not in (b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME"):
            kept.append(blob[at:end])
        if blob[at + 4:at + 8] == b"IEND":
            return b"".join(kept)
        at = end
    return blob


def _webp(blob: bytes) -> bytes:
    kept, at = [], 12
    while at + 8 <= len(blob):
        size = struct.unpack("<I", blob[at + 4:at + 8])[0]
        end = at + 8 + size + size % 2
        name, chunk = blob[at:at + 4], blob[at:end]
        if name == b"EXIF" and _turn(chunk[8:].removeprefix(b"Exif\0\0")) != UPRIGHT:
            return _again(blob)
        if name == b"VP8X":
            chunk = chunk[:8] + bytes([chunk[8] & ~0x0C]) + chunk[9:]   # it has no EXIF and no XMP any more
        if name not in (b"EXIF", b"XMP "):
            kept.append(chunk)
        at = end
    body = b"".join(kept)
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body


def from_heic(blob: bytes) -> bytes:
    """A HEIC photo as an upright JPEG in sRGB."""
    try:
        import pi_heif
        photo = pi_heif.open_heif(blob, convert_hdr_to_8bit=True)
        return _as_jpeg(photo.to_pillow(), photo.info.get("icc_profile"))
    except Exception as err:
        raise Unreadable(f"this HEIC photo cannot be opened here ({type(err).__name__})") from None


def in_srgb(blob: bytes) -> bytes:
    """A JPEG or PNG whose colours are those of another screen, such as the Display P3 of an iPhone, in sRGB: whoever
    reads its numbers and not its profile shows paler skin. Any other picture as it is."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(blob)) as photo:
            profile = photo.info.get("icc_profile")
            if photo.mode != "RGB" or not profile or not _is_wide(profile):
                return blob
            from PIL import ImageOps
            return _as_jpeg(ImageOps.exif_transpose(photo), profile)
    except Exception:   # what cannot be opened here is judged by whoever opens it
        return blob


def _is_wide(profile: bytes) -> bool:
    from PIL import ImageCms

    name = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(profile))).lower()
    return "srgb" not in name


def _as_jpeg(photo, profile: bytes | None) -> bytes:
    from PIL import Image, ImageCms

    grey = photo.mode in ("L", "LA", "I;16")
    if photo.mode in ("RGBA", "LA"):   # a clear ground becomes white: a JPEG has none, and hides nothing behind it
        photo = Image.alpha_composite(Image.new("RGBA", photo.size, "white"), photo.convert("RGBA"))
    photo = photo.convert("RGB")
    if profile and not grey and _is_wide(profile):
        photo = ImageCms.profileToProfile(photo, ImageCms.ImageCmsProfile(io.BytesIO(profile)), ImageCms.createProfile("sRGB"))
    photo.info.clear()
    out = io.BytesIO()
    photo.save(out, "JPEG", quality=QUALITY, subsampling=0)
    return out.getvalue()


def is_clip(path: Path) -> bool:
    return Path(path).suffix.lower() in CLIP_ENDINGS


def says_where(path: Path, blob: bytes | None = None) -> bool:
    """Whether a clip or a sound file says anything about who made it, when, where or with what. A file that cannot be
    read here counts as one that does when the traces of a phone are in its bytes."""
    if not is_clip(path):
        return False
    from adapters import audio

    try:
        proc = audio._run_ffprobe(["-v", "error", "-show_entries", "format_tags:stream_tags:stream=codec_type", "-of", "json", str(path)])
        found = json.loads(proc.stdout or "{}")
        streams = found.get("streams") or []
        if not found.get("format") and not streams:
            raise ValueError("nothing was read")
    except Exception:
        blob = Path(path).read_bytes() if blob is None else blob
        return any(trace in blob for trace in _TRACES)
    kinds = {s.get("codec_type") for s in streams}
    if kinds & {"data", "subtitle", "attachment"} and kinds & {"video", "audio"}:
        return True   # a track beside the film: a phone and a drone write the place there, second by second
    return any(not _plain(str(key).lower(), str(value)) for note in (found.get("format") or {}, *streams)
               for key, value in (note.get("tags") or {}).items())


def _plain(key: str, value: str) -> bool:
    return key in _OF_THE_FILE or (key == "encoder" and value.startswith(("Lavf", "Lavc"))) or not value.strip()


def clip(path: Path, blob: bytes | None = None, *, sound_only: bool = False) -> tuple[bytes, str]:
    """A clip or a sound file as it leaves, and its ending: without who made it, when, where and with what, and without
    the tracks that a phone adds. With `sound_only` the picture stays here too, since a transcript needs none of it."""
    from adapters import audio

    path, why = Path(path), "nothing was written"
    blob = path.read_bytes() if blob is None else blob
    given = path.suffix.lower()
    told = says_where(path, blob)
    drop_picture = sound_only and given in CLIP_ENDINGS - SOUND_ENDINGS
    if given not in CLIP_ENDINGS or not (told or drop_picture):
        return blob, given
    ending = ".m4a" if drop_picture else given
    streams = ["-vn", "-map", "0:a:0"] if drop_picture or given in SOUND_ENDINGS else ["-map", "0:v:0?", "-map", "0:a:0?"]
    anew = ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k"]   # a sound that the file cannot hold is written anew
    with tempfile.TemporaryDirectory(prefix="openclips-clean-") as folder:
        clean = Path(folder) / f"clean{ending}"
        for how in (["-c", "copy"], *([anew] if ending in (".m4a", ".mp4", ".mov", ".m4v") else [])):
            try:
                audio._run_ffmpeg(["-y", "-v", "error", "-i", str(path), *streams, *how, "-map_metadata", "-1", "-map_metadata:s", "-1",
                                   "-map_chapters", "-1", *(["-movflags", "+faststart"] if ending in (".m4a", ".mp4", ".mov", ".m4v") else []),
                                   str(clean)])
            except (OSError, RuntimeError) as err:
                why = str(err)
                continue
            if clean.is_file() and clean.stat().st_size:
                return clean.read_bytes(), ending
    if not told:   # nothing personal is in it: whoever gets it says what is wrong with it
        return blob, given
    raise Unreadable(f"{path.name} cannot be sent without the place it was made at ({why[-200:]})")


def plain_name(ending: str, *, sound: bool = False) -> str:
    """The name that a clip or a sound leaves under: a phone names a voice memo after the street."""
    return f"{'sound' if sound or ending in SOUND_ENDINGS else 'clip'}{ending}"
