"""What a file is, read from its bytes and never from its name."""
from __future__ import annotations

import re

# The brands of an ISO media file that hold a still picture in HEIC or HEIF.
_HEIC = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1")
PICTURES = {"JPEG": "jpg", "PNG": "png", "WebP": "webp", "HEIC": "heic"}   # the name people know: the file's ending
SVG = "svg"   # a drawing that is kept byte for byte as an exact file, such as a logo


def svg(blob: bytes) -> bool:
    """Whether these bytes are an SVG drawing: UTF-8 text whose first element is `svg`, after
    an XML head, comments and a doctype."""
    text = blob[:4096].decode("utf-8", errors="ignore").lstrip("﻿ \t\r\n")   # a cut at 4 KB may split a letter
    while text.startswith("<?") or text.startswith("<!"):
        close = "-->" if text.startswith("<!--") else ">"
        end = text.find(close)
        if end < 0:
            return False
        text = text[end + len(close):].lstrip()
    return text.startswith("<svg") and text[4:5] in (" ", ">", "\n", "\t", "\r", "/")


# An element of an SVG drawing that sets live text: a browser sets its letters in a font of the machine, because a
# drawing shown as a picture loads no font file. With a namespace prefix too, such as `svg:text`.
_LIVE_TEXT = re.compile(r"<(?:[A-Za-z_][\w.-]*:)?(text|tspan|textPath|foreignObject)[\s/>]")


def svg_text(blob: bytes) -> bool:
    """Whether an SVG drawing holds live text: letters that a font sets, and not their outlines."""
    return bool(_LIVE_TEXT.search(re.sub(r"<!--.*?-->", "", blob.decode("utf-8", errors="ignore"), flags=re.S)))


def picture(head: bytes) -> str | None:
    """The kind of picture that these first bytes open, as a key of `PICTURES`, or None."""
    if head[:3] == b"\xff\xd8\xff":
        return "JPEG"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "PNG"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WebP"
    if head[4:8] == b"ftyp" and head[8:12] in _HEIC:
        return "HEIC"
    return None


def whole(blob: bytes) -> str | None:
    """The kind of picture that these bytes are, as a key of `PICTURES`, when the file is whole:
    its parts run, one after the other, to the end that its kind marks. None for bytes that only
    start like a picture, that are cut off, or that hold something else inside. The parts are
    walked and their sums checked; no picture is decoded."""
    kind = picture(blob[:16])
    ok = {"PNG": _whole_png, "JPEG": _whole_jpeg, "WebP": _whole_webp, "HEIC": _whole_heic}.get(kind)
    return kind if ok and ok(blob) else None


def _whole_png(blob: bytes) -> bool:
    """Every chunk is there with its checksum, from the head (IHDR) to the end (IEND)."""
    import zlib
    at, first = 8, True
    while at + 12 <= len(blob):
        length, tag = int.from_bytes(blob[at:at + 4], "big"), blob[at + 4:at + 8]
        end = at + 12 + length
        if end > len(blob) or (first and tag != b"IHDR"):
            return False
        if int.from_bytes(blob[end - 4:end], "big") != zlib.crc32(blob[at + 4:end - 4]):
            return False
        if tag == b"IEND":
            return True
        at, first = end, False
    return False


def _whole_jpeg(blob: bytes) -> bool:
    """Its segments run from the start to a frame header and a scan, and the file ends on the
    mark of its end (EOI), after which only padding may stand."""
    at, frame = 2, False
    while at + 4 <= len(blob):
        if blob[at] != 0xFF:
            return False
        mark = blob[at + 1]
        if mark == 0xFF:   # a fill byte
            at += 1
            continue
        length = int.from_bytes(blob[at + 2:at + 4], "big")
        if length < 2 or at + 2 + length > len(blob):
            return False
        frame = frame or (0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC))
        if mark == 0xDA:   # the scan: what follows is the picture's data, to the end mark
            return frame and blob.rstrip(b"\x00").endswith(b"\xff\xd9") and len(blob.rstrip(b"\x00")) > at + 2 + length + 2
        at += 2 + length
    return False


def _whole_webp(blob: bytes) -> bool:
    """The size in its RIFF head is the file's, and its chunks fill it exactly, the first being
    the picture's own (VP8, VP8L or VP8X)."""
    if int.from_bytes(blob[4:8], "little") + 8 != len(blob) or blob[12:16] not in (b"VP8 ", b"VP8L", b"VP8X"):
        return False
    at = 12
    while at + 8 <= len(blob):
        size = int.from_bytes(blob[at + 4:at + 8], "little")
        at += 8 + size + (size & 1)
    return at == len(blob) and int.from_bytes(blob[16:20], "little") > 0


def _whole_heic(blob: bytes) -> bool:
    """Its boxes fill the file exactly, from its `ftyp`, and among them stand the description of
    the picture (`meta`) and its data (`mdat`)."""
    at, kinds = 0, []
    while at + 8 <= len(blob):
        size, kind = int.from_bytes(blob[at:at + 4], "big"), blob[at + 4:at + 8]
        if size == 1:   # a large box: its size is in the next eight bytes
            size = int.from_bytes(blob[at + 8:at + 16], "big") if at + 16 <= len(blob) else 0
        elif size == 0:   # the last box runs to the end of the file
            size = len(blob) - at
        if size < 8 or at + size > len(blob):
            return False
        kinds.append(kind)
        at += size
    return at == len(blob) and kinds[:1] == [b"ftyp"] and b"meta" in kinds and b"mdat" in kinds


def size(blob: bytes) -> tuple[int, int] | None:
    """The width and the height of a picture in pixels, measured from its bytes. None for a
    kind of picture that nobody measures here yet, and for bytes that are cut off."""
    found = _size(blob)
    return found if found and min(found) > 0 else None


def _size(blob: bytes) -> tuple[int, int] | None:
    kind = picture(blob[:16])
    if kind == "PNG":
        return int.from_bytes(blob[16:20], "big"), int.from_bytes(blob[20:24], "big")
    if kind == "JPEG":
        at = 2
        while at + 9 <= len(blob) and blob[at] == 0xFF:   # walk the segments to the frame header, which holds the size
            mark, length = blob[at + 1], int.from_bytes(blob[at + 2:at + 4], "big")
            if 0xC0 <= mark <= 0xCF and mark not in (0xC4, 0xC8, 0xCC):
                return int.from_bytes(blob[at + 7:at + 9], "big"), int.from_bytes(blob[at + 5:at + 7], "big")
            at += 2 + length
    if kind == "WebP":
        form = blob[12:16]
        if form == b"VP8X":
            return int.from_bytes(blob[24:27], "little") + 1, int.from_bytes(blob[27:30], "little") + 1
        if form == b"VP8L":
            bits = int.from_bytes(blob[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if form == b"VP8 ":
            return int.from_bytes(blob[26:28], "little") & 0x3FFF, int.from_bytes(blob[28:30], "little") & 0x3FFF
    return None


def svg_size(blob: bytes) -> tuple[float, float] | None:
    """The width and the height that an SVG drawing gives itself, as a browser reads them: its
    `width` and `height` when it gives both as plain numbers, else its `viewBox`. None when it
    is no SVG, or says neither."""
    if not svg(blob):
        return None
    head = re.search(r"<svg\b[^>]*>", blob.decode("utf-8", errors="ignore"), re.S)
    if not head:
        return None
    sides = [re.search(rf"""(?<![\w-]){side}\s*=\s*["']\s*([\d.]+)(?:px)?\s*["']""", head.group(0)) for side in ("width", "height")]
    box = re.search(r"""viewBox\s*=\s*["']\s*[-\d.eE]+[\s,]+[-\d.eE]+[\s,]+([\d.eE]+)[\s,]+([\d.eE]+)""", head.group(0))
    if all(sides):
        found = float(sides[0].group(1)), float(sides[1].group(1))
    elif box:
        found = float(box.group(1)), float(box.group(2))
    else:
        return None
    return found if min(found) > 0 else None


CLIPS = {"MP4": "mp4"}   # the kinds of clip that a model makes, with the file's ending


def clip(head: bytes) -> str | None:
    """The kind of clip that these first bytes open, as a key of `CLIPS`, or None. An ISO media
    file that holds a still picture is a picture, not a clip."""
    return "MP4" if head[4:8] == b"ftyp" and head[8:12] not in _HEIC else None


def measure(blob: bytes) -> dict | None:
    """The length of a clip in seconds and the width and the height of its picture, read from
    its boxes: the movie's head (`mvhd`) and the head of its first track that has a picture
    (`tkhd`). None when the bytes are no whole clip."""
    if clip(blob[:16]) is None:
        return None
    movie = _box(blob, b"moov")
    head = _box(movie, b"mvhd") if movie is not None else None
    if head is None or len(head) < 20:
        return None
    wide = head[0] == 1
    scale = int.from_bytes(head[20:24] if wide else head[12:16], "big")
    length = int.from_bytes(head[24:32] if wide else head[16:20], "big")
    if not scale or not length:
        return None
    width = height = None
    for track in _boxes(movie, b"trak"):
        tkhd = _box(track, b"tkhd")
        if tkhd is None:
            continue
        at = 88 if tkhd[0] == 1 else 76   # the width and the height close the track's head, each in 16.16
        w, h = int.from_bytes(tkhd[at:at + 4], "big") >> 16, int.from_bytes(tkhd[at + 4:at + 8], "big") >> 16
        if w and h:
            width, height = w, h
            break
    return {"seconds": round(length / scale, 3), "width": width, "height": height}


def _boxes(blob: bytes, name: bytes):
    """Each box of this name at the top of `blob`, as its body."""
    at = 0
    while at + 8 <= len(blob):
        size, kind = int.from_bytes(blob[at:at + 4], "big"), blob[at + 4:at + 8]
        start = at + 8
        if size == 1:   # a large box gives its size in the next eight bytes
            size, start = int.from_bytes(blob[at + 8:at + 16], "big"), at + 16
        elif size == 0:   # the last box runs to the end of the file
            size = len(blob) - at
        if size < start - at or at + size > len(blob):
            return
        if kind == name:
            yield blob[start:at + size]
        at += size


def _box(blob: bytes, name: bytes) -> bytes | None:
    return next(_boxes(blob, name), None)


def movie(path) -> dict | None:
    """A finished film's length and pixels, measured from its file (`measure`), or None when it
    is no whole clip with a picture."""
    with open(path, "rb") as handle:
        found = measure(handle.read())
    return found if found and found["width"] else None


AUDIO = {"WAV": "wav", "MP3": "mp3"}   # the kinds of audio file that a model makes, with the file's ending

# MPEG Layer III bitrates (kbps) by version flag: 3 = MPEG1, 2/0 = MPEG2/2.5.
_MP3_BITRATES_V1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0)
_MP3_BITRATES_V2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0)
_MP3_RATES = {
    3: (44100, 48000, 32000),   # MPEG1
    2: (22050, 24000, 16000),   # MPEG2
    0: (11025, 12000, 8000),    # MPEG2.5
}


def audio(head: bytes) -> str | None:
    """The kind of audio file that these first bytes open, as a key of `AUDIO`, or None."""
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "WAV"
    if head[:3] == b"ID3":
        return "MP3"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return "MP3"
    return None


def measure_audio(blob: bytes) -> dict | None:
    """Measure a WAV or MP3 file from its raw bytes without external processes.

    Returns `{format, seconds, ...}` when the bytes form a valid audio container, else None.
    """
    kind = audio(blob[:16])
    if kind == "WAV":
        return _measure_wav(blob)
    if kind == "MP3":
        return _measure_mp3(blob)
    return None


def _measure_wav(blob: bytes) -> dict | None:
    if len(blob) < 44 or blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
        return None
    at = 12
    channels = sample_rate = byte_rate = None
    data_bytes = None
    while at + 8 <= len(blob):
        tag = blob[at:at + 4]
        chunk_size = int.from_bytes(blob[at + 4:at + 8], "little")
        body_start = at + 8
        body_end = body_start + chunk_size
        if tag == b"fmt " and chunk_size >= 16 and body_end <= len(blob):
            channels = int.from_bytes(blob[body_start + 2:body_start + 4], "little")
            sample_rate = int.from_bytes(blob[body_start + 4:body_start + 8], "little")
            byte_rate = int.from_bytes(blob[body_start + 8:body_start + 12], "little")
        elif tag == b"data":
            avail = max(0, len(blob) - body_start)
            data_bytes = min(chunk_size, avail) if chunk_size else avail
            break
        at = body_end + (chunk_size & 1)
    if not byte_rate or not sample_rate or not channels or not data_bytes:
        return None
    return {
        "format": "wav",
        "seconds": round(data_bytes / byte_rate, 3),
        "sample_rate": sample_rate,
        "channels": channels,
    }


def _measure_mp3(blob: bytes) -> dict | None:
    if len(blob) < 4:
        return None
    pos = 0
    if blob[:3] == b"ID3":
        if len(blob) < 10:
            return None
        tag_size = (
            ((blob[6] & 0x7F) << 21)
            | ((blob[7] & 0x7F) << 14)
            | ((blob[8] & 0x7F) << 7)
            | (blob[9] & 0x7F)
        )
        pos = 10 + tag_size
        if pos + 4 > len(blob):
            return None
    # Scan up to 4096 bytes past the ID3 tag for the first valid MPEG audio frame header.
    limit = min(len(blob) - 4, pos + 4096)
    while pos <= limit:
        b0, b1, b2 = blob[pos], blob[pos + 1], blob[pos + 2]
        if b0 == 0xFF and (b1 & 0xE0) == 0xE0:
            version = (b1 >> 3) & 0x03
            layer = (b1 >> 1) & 0x03
            br_idx = (b2 >> 4) & 0x0F
            sr_idx = (b2 >> 2) & 0x03
            if version in _MP3_RATES and layer == 1 and 1 <= br_idx <= 14 and sr_idx <= 2:
                br_kbps = (_MP3_BITRATES_V1 if version == 3 else _MP3_BITRATES_V2)[br_idx]
                sr = _MP3_RATES[version][sr_idx]
                audio_bytes = max(1, len(blob) - pos)
                seconds = round((audio_bytes * 8.0) / (br_kbps * 1000.0), 3)
                return {"format": "mp3", "seconds": seconds, "bitrate_kbps": br_kbps, "sample_rate": sr}
        pos += 1
    return None
