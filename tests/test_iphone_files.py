"""Files as an iPhone writes them: HEIC, Display P3, a second picture for an HDR screen, and the place in all of them."""
from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageCms, ImageOps

from adapters import audio, cloud_renderer, footage, library, network, personal, pictures, video_engine
from adapters.providers import google, heygen
from core import photos, recording, timeline, tools
from tests import corekit
from tests.test_own_recording import evenly, film_a_person, studio, clip  # noqa: F401  (fixtures)

FFMPEG = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
PLACE = b"+42.4304+019.2594"   # what must never leave
GPS = {1: "N", 2: (42.0, 25.0, 49.4), 3: "E", 4: (19.0, 15.0, 33.8)}


def p3() -> bytes:
    """A wide colour profile, by the primaries of Display P3."""
    system = Path("/System/Library/ColorSync/Profiles/Display P3.icc")
    if system.is_file():
        return system.read_bytes()
    pytest.skip("no Display P3 profile on this machine")


def photo(kind: str = "JPEG", *, turn: int = 1, profile: bytes | None = None, size=(80, 60)) -> bytes:
    """A photo that says where, when and with what it was taken."""
    pixels = np.zeros((size[1], size[0], 3), np.uint8)
    pixels[:, : size[0] // 2] = (205, 131, 105)
    exif = Image.Exif()
    exif[0x010F], exif[0x0110], exif[0x0112] = "Apple", "iPhone 18 Pro Max", turn
    exif.get_ifd(0x8825).update(GPS)
    out = io.BytesIO()
    more = {"icc_profile": profile} if profile else {}
    if kind == "PNG":
        from PIL import PngImagePlugin
        notes = PngImagePlugin.PngInfo()
        notes.add_text("Location", PLACE.decode())
        more["pnginfo"] = notes
    Image.fromarray(pixels).save(out, kind, exif=exif, **({"quality": 95} if kind != "PNG" else {}), **more)
    return out.getvalue()


def with_second_picture(blob: bytes) -> bytes:
    """An iPhone JPEG for an HDR screen: an index in APP2, and a smaller picture after the end of the first."""
    index = b"MPF\0MM\0*\0\0\0\x08" + b"\0" * 40
    return blob[:2] + b"\xff\xe2" + struct.pack(">H", len(index) + 2) + index + blob[2:] + photo(size=(16, 16))


def pixels(blob: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(blob)).convert("RGB"))


@pytest.mark.parametrize("kind", ["JPEG", "PNG", "WEBP"])
def test_a_photo_leaves_without_its_place_and_with_every_pixel(kind):
    blob = photo(kind)
    clean = personal.picture(blob)
    assert b"iPhone" in blob and b"iPhone" not in clean and b"Apple" not in clean and PLACE not in clean
    assert not Image.open(io.BytesIO(clean)).getexif() and np.array_equal(pixels(clean), pixels(blob))
    assert personal.picture(clean) == clean


def test_the_second_picture_goes_and_the_turn_and_the_profile_stay():
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    blob = with_second_picture(photo(turn=6, profile=profile))
    opened = Image.open(io.BytesIO(personal.picture(blob)))
    assert dict(opened.getexif()) == {0x0112: 6} and opened.info["icc_profile"] == profile
    assert personal.picture(blob).count(b"\xff\xd8\xff") == 1 and b"MPF" not in personal.picture(blob)


def test_a_broken_photo_never_leaves_with_its_place():
    blob = photo()
    for broken in (*(blob[:end] for end in (3, 20, 200, len(blob) // 2)), blob[:2] + b"\0\0\0" + blob[2:]):
        try:
            assert b"iPhone" not in personal.picture(broken) or b"Exif" not in broken
        except personal.Unreadable:
            pass


@pytest.mark.parametrize("kind", ["PNG", "WEBP"])
@pytest.mark.parametrize("turn", [3, 6])
def test_a_photo_that_lies_on_its_side_is_stood_up(kind, turn):
    blob = photo(kind, turn=turn)
    clean = personal.picture(blob)
    assert np.array_equal(pixels(clean), np.asarray(ImageOps.exif_transpose(Image.open(io.BytesIO(blob))).convert("RGB")))
    assert b"iPhone" not in clean and not Image.open(io.BytesIO(clean)).getexif()


def test_a_heic_hides_nothing_behind_a_clear_ground_and_may_be_grey():
    clear = Image.new("RGBA", (8, 8), (255, 0, 0, 0))
    assert pixels(personal._as_jpeg(clear, None)).min() > 250
    assert pixels(personal._as_jpeg(Image.new("L", (8, 8), 90), b"a grey profile")).mean() == pytest.approx(90, abs=2)


def test_wide_colours_become_the_colours_of_the_web():
    blob = photo(profile=p3())
    skin = pixels(personal.in_srgb(blob))[30, 10]
    assert skin[0] > 212 and skin[2] < 103   # read by its numbers alone the skin is paler: 205, 131, 105
    assert personal.in_srgb(photo()) == photo()


def test_every_way_out_takes_the_place_out(tmp_path):
    blob = photo()
    (tmp_path / "me.jpg").write_bytes(blob)
    row = {"file": "me.jpg", "sha256": hashlib.sha256(blob).hexdigest()}
    sent, media, said = pictures.read(tmp_path, row, (4096, 20_000_000))
    assert b"iPhone" not in sent and media == "image/jpeg" and said["as"] == pictures.CLEAN and said["px"] == [80, 60] and said["bytes"] == len(sent)
    assert pictures.read(tmp_path, row, (40, None))[2]["as"] == pictures.COPY
    assert b"iPhone" not in library._prepare_local_image(tmp_path / "me.jpg")[0]
    part = google._bytes(tmp_path, row)
    assert part["mimeType"] == "image/jpeg" and "aVBob25l" not in part["data"]
    left, _, says = cloud_renderer._read_asset("media/me.jpg", tmp_path / "me.jpg")
    assert b"iPhone" not in left and says["sha256"] == hashlib.sha256(left).hexdigest()
    video_engine._stage_media_file(tmp_path / "me.jpg", tmp_path / "page" / "me.jpg")
    assert b"iPhone" not in (tmp_path / "page" / "me.jpg").read_bytes() and (tmp_path / "me.jpg").read_bytes() == blob
    plain = personal.picture(blob)
    (tmp_path / "plain.jpg").write_bytes(plain)
    row = {"file": "plain.jpg", "sha256": hashlib.sha256(plain).hexdigest()}
    assert pictures.read(tmp_path, row)[0] == plain and pictures.read(tmp_path, row)[2]["as"] == pictures.AS_IS


def iphone_clip(path: Path) -> Path:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=90x160:rate=30:duration=1", "-f", "lavfi", "-i",
                    "sine=frequency=300:sample_rate=48000:duration=1", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac",
                    "-metadata", f"com.apple.quicktime.location.ISO6709={PLACE.decode()}/", "-metadata", "com.apple.quicktime.model=iPhone 18 Pro Max",
                    "-movflags", "use_metadata_tags", str(path)], check=True, capture_output=True)
    return path


@FFMPEG
def test_a_clip_leaves_without_its_place_and_a_transcript_gets_the_sound_alone(tmp_path):
    clip_ = iphone_clip(tmp_path / "me.mov")
    assert PLACE in clip_.read_bytes() and personal.says_where(clip_)
    film, ending = personal.clip(clip_)
    assert PLACE not in film and b"iPhone" not in film and ending == ".mov"
    (tmp_path / "clean.mov").write_bytes(film)
    assert video_engine.probe_video(tmp_path / "clean.mov")["duration_s"] == pytest.approx(1.0, abs=0.05)
    assert personal.clip(tmp_path / "clean.mov")[0] == film   # nothing left to take out: the file itself
    sound, ending = personal.clip(clip_, sound_only=True)
    (tmp_path / "sound.m4a").write_bytes(sound)
    assert ending == ".m4a" and PLACE not in sound and len(audio.read_pcm(tmp_path / "sound.m4a", channels=1)[0]) == pytest.approx(audio.SR, rel=0.05)
    assert not footage.shown(tmp_path / "sound.m4a")
    body, _ = network.multipart({}, {"file": ("sound.m4a", sound)})
    assert sound in body and b'filename="sound.m4a"' in body
    made = audio.trim_media_segments([{"source": clip_, "in_s": 0, "out_s": 0.5}], tmp_path / "cut.mp4", fps=30)
    assert PLACE not in Path(made["file"]).read_bytes()


HEIC = Path(__file__).parent / "fixtures" / "iphone.heic"


def test_a_heic_photo_in_a_plan_goes_on_as_a_jpeg(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Me", "language": "en", "presenter_mode": "real_person", "voice": {"strategy": "native"}})["account"]
    home = ws.for_account(acc)
    home.path("inbox").mkdir(parents=True, exist_ok=True)
    shutil.copy(HEIC, home.path("inbox/IMG_2789.HEIC"))
    plan, said = photos.opened(home, {"edit": {"visuals": [{"source": "inbox/IMG_2789.HEIC"}, {"source": "inbox/gone.heic"}, {"source": "../out.heic"}]}})
    first = plan["edit"]["visuals"][0]["source"]
    assert re.fullmatch(r"inbox/IMG_2789-heic-[0-9a-f]{8}\.jpg", first)
    assert [v["source"] for v in plan["edit"]["visuals"][1:]] == ["inbox/gone.heic", "../out.heic"]
    made = home.path(first).read_bytes()
    assert made.startswith(b"\xff\xd8\xff") and pixels(made).shape == (64, 48, 3) and len(said) == 1 and "JPEG copy" in said[0]
    assert b"iPhone" not in made and home.path("inbox/IMG_2789.HEIC").read_bytes() == HEIC.read_bytes()
    home.path("inbox/bad.heic").write_bytes(HEIC.read_bytes()[:200])
    with pytest.raises(photos.Refused) as no:
        photos.opened(home, {"frame": "inbox/bad.heic"})
    assert "Save it as a JPEG" in no.value.errors[0]["fix"]


# --- captions ----------------------------------------------------------------------------------------

def selfie(monkeypatch, chin: float, eyes: float) -> None:
    monkeypatch.setattr(footage, "chin_and_eyes", lambda path, **kw: (chin, eyes))


@FFMPEG
@pytest.mark.parametrize("chin, eyes, share", [(0.693, 0.443, 0.1123), (0.507, 0.292, 0.0), (0.9, 0.6, 0.16), (0.69, 0.26, 0.02)],
                         ids=["at arm's length", "far enough", "no more than the most", "the head stays in the frame"])
def test_a_low_face_moves_up_until_the_captions_are_off_the_mouth(studio, monkeypatch, chin, eyes, share):  # noqa: F811
    selfie(monkeypatch, chin, eyes)
    tl = studio.film({"presenter": {"source": "inbox/me.mp4"}, "tight_cut": True})
    record = json.loads(next(studio.home.path("runs").glob("*/edit/recording-*.json")).read_text())
    assert record.get("lift", {}).get("inbox/me.mp4", 0.0) == pytest.approx(share, abs=0.0051)
    assert any("% higher: the captions" in w for w in studio.warnings) is (share > 0)
    assert footage.shown(studio.home.path(tl["tracks"]["visuals"][0]["source"]))["height"] == 160


def test_a_picture_moves_only_for_captions_under_the_face_and_for_the_part_in_use(tmp_path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    asked = []
    monkeypatch.setattr(footage, "shown", lambda path: {"width": 1080, "height": 1920, "hdr": None})
    monkeypatch.setattr(footage, "chin_and_eyes", lambda path, parts=(), **kw: asked.append(parts) or (0.693, 0.443))
    parts = [{"source": "inbox/me.mp4", "src_in": 2.0, "src_out": 5.0}, {"source": "inbox/me.mp4", "src_in": 7.0, "src_out": 9.0}]

    def share(box: list[int], **more) -> float:
        tl = {"canvas": {"width": 1080, "height": 1920}, "tracks": {
            "visuals": [{"recording": True, "source": "inbox/me.mp4", "start": 0.0, "end": 5.0, "framing": {"shape": "full"}}],
            "captions": [{"start": 1.0, "end": 2.0, "position": {"box": box}}], "beats": more.pop("beats", [])}, **more}
        return recording.room_for_captions(ws, tl, parts).get("inbox/me.mp4", 0.0)

    assert share([146, 1138, 934, 1240]) == pytest.approx(0.1123, abs=0.001) and asked[-1] == ((2.0, 5.0), (7.0, 9.0))
    assert share([146, 280, 934, 382]) == 0.0   # over the head there is room
    assert share([146, 1138, 934, 1240], presenter={"matte": "inbox/matte.mp4"}) == 0.0
    assert share([146, 1138, 934, 1240], beats=[{"placement": "cover", "start": 0.5, "end": 2.5}]) == 0.0


@FFMPEG
def test_a_picture_that_the_plan_places_or_that_has_no_captions_stays(studio, monkeypatch):  # noqa: F811
    selfie(monkeypatch, 0.693, 0.443)
    own = [{"id": "me", "kind": "video", "source": "inbox/me.mp4", "start": 0, "end": 10, "framing": {"shape": "full", "zoom": 1.1, "offset_px": -60}}]
    studio.film({"presenter": {"source": "inbox/me.mp4"}, "tight_cut": True, "visuals": own})
    studio.film({"presenter": {"source": "inbox/me.mp4"}, "tight_cut": True, "captions_enabled": False})
    assert not [r for r in studio.home.path("runs").glob("*/edit/recording-*.json") if "lift" in json.loads(r.read_text())]


@FFMPEG
def test_a_lifted_picture_keeps_its_size_and_goes_on_below(tmp_path):
    rows = np.repeat(np.linspace(0, 255, 160).astype(np.uint8)[:, None], 90, axis=1)
    Image.fromarray(rows).convert("RGB").save(tmp_path / "ramp.png")
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-i", str(tmp_path / "ramp.png"), "-t", "0.5", "-r", "30", "-pix_fmt", "yuv420p",
                    str(tmp_path / "ramp.mp4")], check=True, capture_output=True)
    source = str(tmp_path / "ramp.mp4")
    for name, parts in (("one", [(0, 0.3)]), ("back", [(0.2, 0.4), (0, 0.2)])):   # in one pass, and out of order
        audio.trim_media_segments([{"source": source, "in_s": a, "out_s": b} for a, b in parts], tmp_path / f"{name}.mp4", fps=30, lift={source: 0.1})
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / f"{name}.mp4"), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                             capture_output=True, check=True).stdout
        got = np.frombuffer(raw, np.uint8).reshape(160, 90)[:, 45].astype(int)
        assert abs(got[0] - 25) <= 4 and abs(got[142] - got[145]) <= 12 and got[159] < 130   # no edge where it goes on, and dark at the end


def test_the_first_word_counts_though_the_recogniser_starts_it_in_the_silence():
    words = [{"word": "Zdravo,", "start": 0.0, "end": 1.22}, {"word": "ovo", "start": 1.58, "end": 1.78}]
    cuts = [{"src_in": 0.7, "src_out": 1.2667, "at": 0.0}, {"src_in": 1.5, "src_out": 3.4, "at": 0.5667}]
    assert [(w["word"], w["start"], w["end"]) for w in timeline.remap_words_by_cuts(words, cuts)] == [("Zdravo,", 0.0, 0.52), ("ovo", 0.647, 0.847)]
    late = [{"word": "gone", "start": 3.35, "end": 3.75}]   # hardly any of it is in the film
    assert timeline.remap_words_by_cuts(late, cuts) == []


def test_a_caption_that_moves_off_a_cut_leaves_its_words_where_they_are_said():
    cues = [{"text": "ovog videa je", "start": 6.94, "end": 8.28, "words": evenly("ovog videa je", 6.94, 8.28)},
            {"text": "odrađena", "start": 8.28, "end": 9.4, "words": [{"word": "odrađena", "start": 8.28, "end": 9.4}]}]
    before, moved = timeline._shift_captions_clear_of_cuts(cues, [9.5], film_s=20.0)
    assert moved["start"] == 8.28 == moved["words"][0]["start"] and moved["end"] == 9.3 and before["end"] <= moved["start"]   # the one before is still read
    tl = {"duration_s": 20.0, "tracks": {"captions": [before, moved], "visuals": [], "beats": [], "audio": {}, "end_card": {}}, "diagnostics": {}}
    first, second = timeline.remap_timeline_by_cuts(tl, [{"src_in": 5.0, "src_out": 20.0, "at": 0.0}], trimmed_s=15.0, original_s=20.0)["tracks"]["captions"]
    assert first["end"] <= second["start"] == 3.28 == second["words"][0]["start"]


def test_no_caption_flashes_or_shows_beside_another_and_every_word_can_be_read():
    rng = np.random.default_rng(4)
    for _ in range(120):
        words, t = [], 0.0
        for i in range(24):
            t += float(rng.choice([0.0, 0.0, 0.05, 0.5]))
            long = float(rng.uniform(0.12, 0.5))
            words.append({"word": f"w{i}" + ("." if i % 7 == 6 else ""), "start": round(t, 3), "end": round(t + long, 3)})
            t += long
        cuts = sorted(float(c) for c in rng.uniform(1.0, t - 1.0, 3))
        cues = timeline._shift_captions_clear_of_cuts(timeline.chunk_captions(words, cut_times=cuts), cuts, film_s=t)
        kept, at = [], 0.0
        for a, b in zip([0.0, *(w["end"] for w in words if w["word"].endswith("."))], [*(w["end"] for w in words if w["word"].endswith(".")), t]):
            kept.append({"src_in": a, "src_out": round(b - 0.02, 3), "at": round(at, 3)})
            at += b - 0.02 - a
        tl = {"duration_s": t, "tracks": {"captions": cues, "visuals": [], "beats": [], "audio": {}, "end_card": {}}, "diagnostics": {}}
        for shown in (cues, timeline.remap_timeline_by_cuts(tl, kept, trimmed_s=at, original_s=t)["tracks"]["captions"]):
            assert all(a["end"] <= b["start"] + 1e-6 for a, b in zip(shown, shown[1:]))
            assert all(c["words"][0]["start"] <= c["end"] - 0.05 for c in shown)
            assert sum(c["end"] - c["start"] < 0.12 for c in shown) <= 2


def test_every_provider_gets_a_clean_clip_under_a_plain_name(tmp_path, monkeypatch):
    clip_ = iphone_clip(tmp_path / "Ulica Slobode 12.mov")
    sent = []
    monkeypatch.setattr(heygen, "_api_key", lambda: "k")
    monkeypatch.setattr(heygen, "_upload_asset", lambda key, blob, name, kind: sent.append((name, blob)) or "a1")
    monkeypatch.setattr(heygen.network, "call", lambda *a, **k: {"data": {"video_id": "v"}})
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(clip_), "-vn", "-metadata", "title=Ulica Slobode 12", str(tmp_path / "memo.mp3")], check=True)
    ref = lambda name: {"file": name, "sha256": hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()}  # noqa: E731
    try:
        heygen.submit({"api_id": "heygen-avatar-6", "takes": {}}, {"audio": ref("memo.mp3"), "video": ref(clip_.name), "seconds": 1}, tmp_path)
    except Exception:   # what the service answers is not this test's matter
        pass
    assert [name for name, _ in sent] == ["sound.mp3", "clip.mov"]
    assert not [name for name, blob in sent if PLACE in blob or b"iPhone" in blob or b"Slobode" in blob]


@pytest.mark.parametrize("tags", [{"title": "Ulica Slobode 12"}, {"comment": "+42.43+019.26"}, {"creation_time": "2026-12-24T16:55:06Z"}],
                         ids=["a memo named after the street", "a comment", "the time"])
@FFMPEG
def test_whatever_a_clip_says_of_its_making_is_taken_out(tmp_path, tags):
    told = [part for key, value in tags.items() for part in ("-metadata", f"{key}={value}")]
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=1", "-c:a", "aac", *told, str(tmp_path / "a.m4a")], check=True)
    assert personal.says_where(tmp_path / "a.m4a")
    (tmp_path / "b.m4a").write_bytes(personal.clip(tmp_path / "a.m4a")[0])
    assert not personal.says_where(tmp_path / "b.m4a")


def test_a_clip_that_cannot_be_checked_here_does_not_leave_with_its_place(tmp_path, monkeypatch):
    def gone(*args, **kw):
        raise FileNotFoundError("ffprobe")

    monkeypatch.setattr(audio, "_run_ffprobe", gone)
    monkeypatch.setattr(audio, "_run_ffmpeg", gone)
    (tmp_path / "a.mov").write_bytes(b"....com.apple.quicktime.location.ISO6709" + PLACE)
    with pytest.raises(personal.Unreadable):
        personal.clip(tmp_path / "a.mov")
    (tmp_path / "b.mov").write_bytes(b"nothing of a phone")
    assert personal.clip(tmp_path / "b.mov", sound_only=True) == (b"nothing of a phone", ".mov")
