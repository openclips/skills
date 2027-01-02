"""`upscale-video` (ADR-0017): a clip as input, its frames, its colours and its own sound, and nothing in the result that the
original does not show."""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import change_clip, given, small_letters, upscale, upscale_clip
from core import agent_tools
from tests.test_agent_tools_upscale import desk as picture_desk, films, run, told  # noqa: F401  (fixtures of the released tool)

VIDEO = "upscale-video"
pytestmark = pytest.mark.live_prices
H264 = ("-c:v", "libx264", "-pix_fmt", "yuv420p")
W, H = 320, 180
BIG, TALL = 960, 540      # what `small_size` makes of 1080p


@pytest.fixture
def desk(picture_desk):  # noqa: F811
    """The same desk, whose calls go to this tool."""
    call = picture_desk.call
    picture_desk.call = lambda path, **args: call(path, **{"slug": VIDEO, **args})
    return picture_desk


@pytest.fixture(autouse=True)
def no_reader(monkeypatch):
    """The reader is fetched from the network, so it reads nothing here, unless a test says what."""
    monkeypatch.setattr(small_letters, "_read", lambda picture, long, scale: [])
    monkeypatch.setattr(upscale_clip, "_reachable", lambda: None)


REACHABLE = upscale_clip._reachable


@pytest.fixture
def small_size(monkeypatch):
    """1080p is a quarter of its area here, so that a test takes a second and not ten."""
    monkeypatch.setattr(upscale, "SHORT", {**upscale.SHORT, "1080p": TALL})


# --- made-up films ---------------------------------------------------------------------------------------------

def write(path: Path, frames, fps="24", *more, sound=False) -> Path:
    frames = [frame if frame.ndim == 3 else np.repeat(np.clip(frame, 0, 255)[..., None], 3, axis=2) for frame in frames]
    high, wide = frames[0].shape[:2]
    tone = ("-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000", "-shortest", "-c:a", "aac") if sound else ()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{wide}x{high}", "-r", fps, "-i", "-", *tone,
                    "-vf", "scale=out_color_matrix=bt709:out_range=tv", *change_clip.WEB, *H264, "-crf", "4", *map(str, more), str(path)],
                   input=b"".join(frame.astype(np.uint8).tobytes() for frame in frames), check=True, capture_output=True)
    return path


def ground(wide=W, high=H, at=0.0) -> np.ndarray:
    """A soft picture, the same at every size, that can glide."""
    x, y = np.meshgrid(np.arange(wide) / wide * W + at, np.arange(high) / high * H)
    return 110 + 30 * np.sin(x / 19) * np.cos(y / 23) + 14 * np.sin((x + y) / 11)


def words(wide=W, high=H) -> np.ndarray:
    """Where a caption stands, from 0 to 1."""
    mask = np.zeros((high, wide), np.uint8)
    cv2.putText(mask, "TRES", (round(wide * 0.2), round(high * 0.62)), cv2.FONT_HERSHEY_SIMPLEX, wide / 160, 255, round(wide / 40), cv2.LINE_AA)
    return mask / 255.0


def grain(wide: int, high: int) -> np.ndarray:
    """Fine detail that only the new film has."""
    fine = np.random.default_rng(5).normal(0, 1, (high, wide)).astype(np.float32)
    return 6 * cv2.GaussianBlur(fine, (0, 0), 0.8) / 0.35


def answered(folder: Path, film, count: int, fps="24", name="answer.mp4") -> bytes:
    """An answer as the service sends it: a little dark, with a strip that is spoiled. `film(n, width, height)` draws it."""
    wide, high = BIG, TALL
    out = []
    for n in range(count):
        drawn = film(n, wide, high)
        whole = np.full((round(high * (H + 16) / H), round(wide * (W + 16) / W), *drawn.shape[2:]), 255.0)
        whole[:high, :wide] = drawn - 2
        out.append(np.clip(whole, 0, 255)[:whole.shape[0] // 2 * 2, :whole.shape[1] // 2 * 2])
    return write(folder / name, out, fps, "-preset", "ultrafast").read_bytes()


def light(blob: bytes, folder: Path) -> np.ndarray:
    """The light of every frame, in 0 to 255."""
    path = folder / "read.mp4"
    path.write_bytes(blob)
    seen = given.measured(path)
    size = seen["width"], seen["height"]
    return np.stack([raw.reshape(size[1], size[0]) for raw in change_clip._film(path, change_clip._plain(seen, *size), size, "gray")]).astype(np.float32)


def soft(frame: np.ndarray, wide=3.0) -> np.ndarray:
    return cv2.GaussianBlur(frame.astype(np.float32), (0, 0), wide)


# --- the command ----------------------------------------------------------------------------------------------

def test_the_two_tools_refuse_each_others_files_and_a_clip_that_is_large_enough(desk, films):  # noqa: F811
    assert "not a clip" in desk.call(desk.photo())["errors"][0]["rule"]
    assert "already" in desk.call(desk.film(films["large"]), size="1080p")["errors"][0]["rule"]
    broken = desk.home / "cut.mp4"
    broken.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 200)
    assert "opened as a clip" in desk.call(broken)["errors"][0]["rule"]
    out = desk.call(desk.film(films["small"]), output=str(desk.home / "large.png"))
    assert out["errors"][0]["field"] == "output" and ".mp4" in out["errors"][0]["fix"] and desk.service.quotes == desk.service.uploads == []


def test_a_price_is_worked_out_from_the_clip_with_nothing_sent(desk, films):  # noqa: F811
    out = desk.call(desk.film(films["small"]), size="1080p")
    (row,) = out["estimate"]["rows"]
    assert out["state"] == "estimate" and row["snapshot"] == "files" and row["credits"] == 9   # 2 s at 4.0625, rounded up
    assert out["warnings"][0] == told(VIDEO) and told(VIDEO) in out["next"]["ask"]   # said before the money
    assert "worked out here" in out["next"]["ask"] and "without the sound" in out["next"]["ask"] and desk.service.quotes == [] and desk.service.uploads == []
    assert desk.call(desk.film(films["small"]), size="4k")["estimate"]["rows"][0]["credits"] == 33
    assert desk.call(desk.film(films["fast"]), size="1080p")["estimate"]["rows"][0]["credits"] == 17   # 2 s, twice as much above 30 frames


def test_a_clip_comes_back_larger_with_its_frames_and_its_own_sound(desk, films):  # noqa: F811
    path, desk.service.measuring = desk.film(films["small"]), 2   # the service still measures the upload when it is asked
    out = desk.buy(path, size="1080p")
    assert out["state"] == "done", out
    made = Path(out["files"][0])
    assert made.name == "small-1080p.mp4"
    assert told(VIDEO) in out["warnings"]   # and again with the file
    assert desk.service.paid[0] == {"model": "p-video-upscale", "parentId": 501, "params": {"resolution": "1080p"}}
    assert list(desk.service.library[0]) == ["videoKey"]
    old, new = given.measured(path), given.measured(made)
    assert (new["width"], new["height"], new["frames"], new["fps"], new["sound"]) == (1920, 1080, old["frames"], old["fps"], True)
    sent = given.measured(desk.ws.path(out["job"]["files"][0]["file"]).parent.parent / "sent.mp4")
    assert (sent["width"], sent["height"], sent["sound"]) == (336, 196, False)
    first, large = (frame_of(clip) for clip in (path, made))   # the service spoiled 20 pixels on two edges
    apart = np.abs(large.astype(float) - cv2.resize(first, (1920, 1080), interpolation=cv2.INTER_CUBIC)).mean(axis=2)
    assert apart[:, -8:].mean() < 20 and apart[-8:].mean() < 20
    assert heard(made) == heard(path)   # the service gave it back at a tenth of its loudness


def heard(clip) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-map", "0:a", "-c", "copy", "-f", "adts", "-"], capture_output=True,
                          check=True, stdin=subprocess.DEVNULL).stdout


def frame_of(path, n=20) -> np.ndarray:
    film = cv2.VideoCapture(str(path))
    for _ in range(n + 1):
        ok, frame = film.read()
    assert ok
    return frame


def test_a_clip_without_sound_stays_without(desk, films):  # noqa: F811
    out = desk.buy(desk.film(films["mute"]))
    assert out["state"] == "done" and out["measured"]["sound"] is False and "no sound" in out["did"]


def test_a_shorter_answer_is_no_success(desk, films):  # noqa: F811
    desk.service.short = 1.0
    out = desk.buy(desk.film(films["small"]))
    assert agent_tools.code(out) == 1 and "and the original has 48" in out["errors"][0]["rule"] and "was charged" in out["did"]


def test_a_clip_too_long_for_the_size_is_told_the_size_that_fits(films):  # noqa: F811
    takes = {"video": {"max_frames": {"1080p": 1200, "2k": 600, "4k": 40}}}
    with pytest.raises(given.Unusable) as no:
        upscale_clip.take(films["small"].read_bytes(), {"size": "4k"}, takes)
    assert "at most 2 seconds" in no.value.rule and "Ask for 2k" in no.value.fix


def test_a_clip_that_was_filmed_upright_is_measured_as_it_is_seen(tmp_path, films):  # noqa: F811
    turned = tmp_path / "turned.mp4"
    run("-display_rotation", "90", "-i", films["small"], "-c", "copy", turned)
    seen = given.measured(turned)
    assert (seen["width"], seen["height"]) == (180, 320)
    facts = upscale_clip.take(turned.read_bytes(), {"size": "1080p"}, {})["facts"]
    assert (facts["width"], facts["height"]) == (196, 336) and (facts["target"]["width"], facts["target"]["height"]) == (1080, 1920)


# --- what the model leaves behind ---------------------------------------------------------------------------------

LEAVES, AFTER = 12, 6      # the caption goes with frame 12, and its shadow stays for so many frames


def caption(n: int, wide: int, high: int, shadow: float = 0.0, detail: float = 0.0) -> np.ndarray:
    """A caption that stands and then goes. Behind it the picture glides."""
    frame, mask = ground(wide, high, at=n * 0.3), words(wide, high)
    if n < LEAVES:
        frame = frame * (1 - mask) + 235 * mask
    elif n < LEAVES + AFTER:
        frame = frame - shadow * mask * (1 - (n - LEAVES) / AFTER)
    return frame + detail * grain(wide, high)


def test_the_shadow_of_a_caption_that_left_is_gone_and_the_new_detail_stays(tmp_path, small_size):
    source = write(tmp_path / "old.mp4", [caption(n, W, H) for n in range(24)]).read_bytes()
    answer = answered(tmp_path, lambda n, wide, high: caption(n, wide, high, shadow=22, detail=1), 24)
    made = light(upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")["blob"], tmp_path)
    clean = light(write(tmp_path / "clean.mp4", [caption(n, BIG, TALL) for n in range(24)], "24", "-preset", "ultrafast").read_bytes(), tmp_path)
    came = light(answer, tmp_path)[:, :TALL, :BIG]
    inside = words(BIG, TALL) > 0.9
    for n in range(LEAVES, LEAVES + AFTER):
        still_there = float((soft(clean[n]) - soft(made[n]))[inside].mean())
        assert abs(still_there) < 1.5, (n, still_there)
    assert float((soft(clean[LEAVES]) - soft(came[LEAVES]))[inside].mean()) > 15   # it was in the answer
    edge = cv2.morphologyEx(inside.astype(np.uint8), cv2.MORPH_GRADIENT, np.ones((5, 5), np.uint8)) > 0
    assert np.abs(soft(clean[LEAVES + 1], 1) - soft(made[LEAVES + 1], 1))[edge].mean() < 3   # nor its outline
    fine, away = grain(BIG, TALL), ~(cv2.dilate(inside.astype(np.uint8), np.ones((61, 61), np.uint8)) > 0)
    for n in (4, LEAVES + 1, 22):
        kept = np.corrcoef((made[n] - soft(made[n], 2))[away], (fine - soft(fine, 2))[away])[0, 1]
        there = np.corrcoef((came[n] - soft(came[n], 2))[away], (fine - soft(fine, 2))[away])[0, 1]
        assert kept > 0.93 * there > 0.5, (n, kept, there)


def test_the_live_test_sees_a_shadow_and_a_flicker(tmp_path):
    """Its measures are its own code, so they have to tell a good film from a bad one by themselves."""
    from tools import agent_tool_test as live

    old = write(tmp_path / "old.mp4", [caption(n, W, H) for n in range(24)])
    good, bad = (write(tmp_path / f"{name}.mp4", [caption(n, W * 2, H * 2, shadow=shadow) for n in range(24)]) for name, shadow in (("good", 0), ("bad", 22)))
    assert live.no_shadow(old, good, {})[0] is True and live.no_shadow(old, bad, {})[0] is False
    still = write(tmp_path / "still.mp4", [ground() for _ in range(12)])
    calm, shaky = (write(tmp_path / f"{name}.mp4", [ground(W * 2, H * 2) + step * (n % 2) for n in range(12)]) for name, step in (("calm", 0), ("shaky", 3)))
    assert live.steady(still, calm, {})[0] is True and live.steady(still, shaky, {})[0] is False


def test_what_the_original_shows_is_no_shadow(tmp_path, small_size):
    """A mark that comes for good stays, with the detail that the model gave it."""
    def film(n, wide, high):
        frame, mask = ground(wide, high), words(wide, high)
        return frame - 40 * mask * (n >= 6)
    source = write(tmp_path / "old.mp4", [film(n, W, H) for n in range(16)]).read_bytes()
    made = light(upscale_clip.finish(source, answered(tmp_path, film, 16), {"size": "1080p"}, "mp4")["blob"], tmp_path)
    inside = words(BIG, TALL) > 0.9
    assert all(abs(float((soft(made[n]) - soft(film(n, BIG, TALL).astype(np.float32)))[inside].mean())) < 2.5 for n in (3, 6, 8, 15))


def test_a_still_picture_does_not_start_to_breathe(tmp_path, small_size):
    """The original flickers as a packed clip does, and the answer is still. The repair must not carry the flicker over."""
    dice = np.random.default_rng(2)
    noise = [cv2.resize(dice.normal(0, 2.2, (H // 8 + 1, W // 8 + 1)).astype(np.float32), (W, H), interpolation=cv2.INTER_NEAREST) for _ in range(20)]
    source = write(tmp_path / "old.mp4", [ground() + noise[n] for n in range(20)]).read_bytes()
    answer = answered(tmp_path, lambda n, wide, high: ground(wide, high) + grain(wide, high), 20)
    made, old = light(upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")["blob"], tmp_path), light(source, tmp_path)

    def breath(film):
        return float(np.mean([np.abs(soft(a, 2 * film.shape[2] / 960) - soft(b, 2 * film.shape[2] / 960)).mean() for a, b in zip(film[1:], film[:-1])]))
    assert breath(old) > 1.0 > 0.25 > breath(made), (breath(old), breath(made))


def test_a_color_that_the_model_turned_pale_is_set_back(tmp_path, small_size):
    old, new = tmp_path / "old.mp4", tmp_path / "new.mp4"
    run("-f", "lavfi", "-i", "color=0xF5D000:size=320x180:rate=24", "-t", "1", *H264, old)
    run("-f", "lavfi", "-i", "color=0xF0E090:size=1008x588:rate=24", "-t", "1", *H264, new)
    done = upscale_clip.finish(old.read_bytes(), new.read_bytes(), {"size": "1080p"}, "mp4")
    out = tmp_path / "out.mp4"
    out.write_bytes(done["blob"])
    before, after = frame_of(old, 10)[90, 160].astype(int), frame_of(out, 10)[270, 480].astype(int)
    assert abs(after[0] - before[0]) < 25 < abs(0x90 - before[0])


@pytest.fixture
def as_it_came(monkeypatch):
    """The answer's own frames, not mended: the repair would paint the original's number over a frame that stands at the wrong place."""
    monkeypatch.setattr(upscale_clip._Mend, "frame", lambda self, old, new: new.tobytes())


# --- the eight faults of the last version -------------------------------------------------------------------------------

def numbered(n: int, wide=W, high=H) -> np.ndarray:
    """A frame that says its number: a bar whose length is the number."""
    frame = ground(wide, high)
    frame[: high // 3, : round(wide * (n + 1) / 64)] = 230
    return frame


def number(frame: np.ndarray) -> int:
    row = frame[frame.shape[0] // 6]
    return round(int((row > 190).sum()) * 64 / len(row)) - 1


def enlarged(sent: bytes, folder: Path, *more) -> bytes:
    """What the service makes of the clip that was sent."""
    old, new = folder / "sent.mp4", folder / "made.mp4"
    old.write_bytes(sent)
    run("-i", old, "-vf", "scale=-2:588", *more, *H264, "-preset", "ultrafast", "-crf", "8", new)
    return new.read_bytes()


def through(clip: Path, folder: Path, *more) -> tuple[dict, dict, np.ndarray]:
    """A clip on its whole way: as it was taken, as it was finished, and the numbers that its frames say."""
    taken = upscale_clip.take(clip.read_bytes(), {"size": "1080p"}, {})
    done = upscale_clip.finish(clip.read_bytes(), enlarged(taken["sends"]["blob"], folder, *more), {"size": "1080p"}, "mp4")
    return taken, done, np.array([number(frame) for frame in light(done["blob"], folder)])


def test_a_clip_that_was_cut_without_being_packed_again_comes_back(tmp_path, small_size, as_it_came):
    long = write(tmp_path / "long.mp4", [numbered(n) for n in range(48)], "24", "-g", "48", sound=True)
    trimmed = tmp_path / "trimmed.mp4"
    run("-ss", "0.5", "-i", long, "-c", "copy", trimmed)
    seen = given.measured(trimmed)
    taken, done, numbers = through(trimmed, tmp_path)
    assert seen["frames"] < 48 and taken["facts"]["frames"] == seen["frames"] == done["measured"]["frames"] == len(numbers)
    assert (np.diff(numbers) == 1).all() and numbers[-1] == 47


def test_the_two_films_are_joined_by_the_number_of_a_frame(tmp_path, small_size, as_it_came):
    """The service writes with another time base. One frame apart, a cut would show the last picture of the other shot."""
    clip = write(tmp_path / "ntsc.mp4", [numbered(n) for n in range(30)], "30000/1001", "-video_track_timescale", "90000")
    _, done, numbers = through(clip, tmp_path, "-video_track_timescale", "600", "-r", "30000/1001")
    assert numbers.tolist() == list(range(30)) and done["measured"]["fps"] == 29.97


@pytest.mark.parametrize("how", ["late", "gap"])
def test_a_picture_that_starts_late_or_has_a_gap_stays_with_its_sound(tmp_path, small_size, as_it_came, how):
    clip = tmp_path / "odd.mp4"
    whole = write(tmp_path / "whole.mp4", [numbered(n) for n in range(48)], sound=True)
    if how == "late":
        run("-i", whole, "-itsoffset", "0.5", "-i", whole, "-map", "0:a", "-map", "1:v", "-c", "copy", "-t", "2", clip)
        when = {24: 12, 36: 24}   # at one second the 12th frame is seen
    else:
        run("-i", whole, "-vf", "select=not(between(n\\,12\\,23))", "-fps_mode", "vfr", *H264, "-crf", "4", "-c:a", "copy", clip)
        when = {6: 6, 18: 11, 30: 30, 40: 40}
    _, done, numbers = through(clip, tmp_path)
    assert {n: int(numbers[n]) for n in when} == when and done["measured"]["fps"] == 24 and any("uneven" in one for one in done["warnings"])


def test_an_answer_with_other_frames_is_refused_and_one_frame_more_finds_its_place(tmp_path, small_size, as_it_came):
    clip = write(tmp_path / "old.mp4", [numbered(n) for n in range(30)])
    sent = upscale_clip.take(clip.read_bytes(), {"size": "1080p"}, {})["sends"]["blob"]
    more = enlarged(sent, tmp_path, "-vf", "scale=-2:588,tpad=start=5:start_mode=clone")
    with pytest.raises(given.Unusable, match="35 frames, and the original has 30"):
        upscale_clip.finish(clip.read_bytes(), more, {"size": "1080p"}, "mp4")
    one = enlarged(sent, tmp_path, "-vf", "scale=-2:588,tpad=start=1:start_mode=clone")
    done = upscale_clip.finish(clip.read_bytes(), one, {"size": "1080p"}, "mp4")
    assert [number(frame) for frame in light(done["blob"], tmp_path)] == list(range(30))
    other = answered(tmp_path, lambda n, wide, high: 255 - numbered(29 - n, wide, high), 30)
    with pytest.raises(given.Unusable, match="another film"):
        upscale_clip.finish(clip.read_bytes(), other, {"size": "1080p"}, "mp4")


def test_a_clip_that_starts_fast_loses_no_frame_and_hdr_is_refused(tmp_path, small_size, as_it_came, films):  # noqa: F811
    whole, uneven, hdr = write(tmp_path / "whole.mp4", [numbered(n) for n in range(60)], "60"), tmp_path / "uneven.mp4", tmp_path / "hdr.mp4"
    run("-i", whole, "-vf", "select='lt(n,30)+not(mod(n,3))'", "-fps_mode", "vfr", *H264, "-crf", "4", uneven)
    assert given.measured(uneven)["steady"] is False
    taken, done, numbers = through(uneven, tmp_path)
    assert taken["facts"]["fps"] == 60 and numbers[:30].tolist() == list(range(30)) and abs(numbers[45] - 45) <= 2
    run("-i", films["mute"], *H264, "-color_trc", "arib-std-b67", "-bsf:v", "h264_metadata=transfer_characteristics=18", hdr)
    with pytest.raises(given.Unusable, match="HDR"):
        upscale_clip.take(hdr.read_bytes(), {"size": "1080p"}, {})


def test_pixels_that_are_not_square_are_not_squeezed(tmp_path, small_size):
    clip = tmp_path / "wide.mp4"
    run("-f", "lavfi", "-i", "testsrc2=size=240x180:rate=24", "-t", "0.5", "-vf", "setsar=4/3", *H264, clip)
    taken = upscale_clip.take(clip.read_bytes(), {"size": "1080p"}, {})
    sent = tmp_path / "sent.mp4"
    sent.write_bytes(taken["sends"]["blob"])
    assert (given.measured(sent)["width"], given.measured(sent)["height"]) == (336, 196) == (taken["facts"]["width"], taken["facts"]["height"])
    done = upscale_clip.finish(clip.read_bytes(), enlarged(taken["sends"]["blob"], tmp_path), {"size": "1080p"}, "mp4")
    assert (done["measured"]["width"], done["measured"]["height"]) == (BIG, TALL) and done["measured"]["apart"] < 8


def test_an_hd_clip_that_does_not_name_its_colors_keeps_them(tmp_path):
    """A player takes it as bt709. Read as bt601, a red would turn by some steps."""
    clip = tmp_path / "hd.mp4"
    run("-f", "lavfi", "-i", "color=0xC03020:size=1280x720:rate=24", "-t", "0.3", "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", *H264,
        "-bsf:v", "h264_metadata=colour_primaries=2:transfer_characteristics=2:matrix_coefficients=2", clip)
    taken = upscale_clip.take(clip.read_bytes(), {"size": "1080p"}, {})
    answer = enlarged(taken["sends"]["blob"], tmp_path, "-vf", "scale=-2:1104")
    made = tmp_path / "out.mp4"
    made.write_bytes(upscale_clip.finish(clip.read_bytes(), answer, {"size": "1080p"}, "mp4")["blob"])
    def red(path: Path) -> np.ndarray:
        plain = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-frames:v", "1", "-vf", "crop=16:16,scale=in_color_matrix=bt709:in_range=tv", "-f", "rawvideo",
                                "-pix_fmt", "rgb24", "-"], check=True, capture_output=True, stdin=subprocess.DEVNULL).stdout
        return np.frombuffer(plain, np.uint8).reshape(-1, 3).mean(axis=0)
    for path in (tmp_path / "sent.mp4", made):
        assert given.measured(path)["matrix"] == "bt709"
        assert np.abs(red(path) - red(clip)).max() <= 3, (red(path), red(clip))   # bt601 would be 12 away


def test_a_clip_that_would_leave_too_heavy_is_packed_tighter_or_refused(tmp_path):
    noise = np.random.default_rng(1)
    clip = write(tmp_path / "noise.mp4", [noise.integers(0, 255, (H, W, 3), np.uint8) for _ in range(12)])
    whole = len(upscale_clip.take(clip.read_bytes(), {"size": "1080p"}, {})["sends"]["blob"])
    less = upscale_clip.take(clip.read_bytes(), {"size": "1080p"}, {"video": {"bytes": whole // 2}})
    assert len(less["sends"]["blob"]) <= whole // 2
    with pytest.raises(given.Unusable, match="too heavy"):
        upscale_clip.take(clip.read_bytes(), {"size": "1080p"}, {"video": {"bytes": 20_000}})


# --- small letters ---------------------------------------------------------------------------------------------------------

BOX = (60, 100, 140, 22)       # a pale label in the first frame: left, top, width, height
RED, BLUE = (60, 40, 170), (170, 60, 40)


def label(n: int, wide: int, high: int, word: str, detail: float = 0.0, ink=(40, 40, 40), speed: float = 3.0, pale: int = 228) -> np.ndarray:
    """A dark ground with a pale label that goes three pixels a frame, and a word on it."""
    by, frame = wide / W, np.repeat((ground(wide, high) * 0.6 + detail * grain(wide, high))[..., None], 3, axis=2)
    left, top, w, h = (round(v * by) for v in (BOX[0] + n * speed, *BOX[1:]))
    frame[top:top + h, left:left + w] = pale
    frame = np.ascontiguousarray(np.clip(frame, 0, 255).astype(np.uint8))
    cv2.putText(frame, word, (left + round(6 * by), top + round(15 * by)), cv2.FONT_HERSHEY_SIMPLEX, 0.42 * by, ink, max(1, round(by)), cv2.LINE_AA)
    return cv2.GaussianBlur(frame, (0, 0), 0.4 * by).astype(np.float64)


def reads(monkeypatch, old: str, new: str, misses=lambda look: False, half=lambda look: False, below=False, pale=(200, 256)) -> dict:
    """A reader that finds the pale label and spells what it is told. It can miss a look, or see the left half only, and it can
    see print `below` that it cannot spell. Gives how often each film was read."""
    looks = {"old": 0, "new": 0}

    def read(picture, long, scale):
        film = "old" if long == small_letters.SIZES["old"] else "new"
        looks[film] += 1
        low = picture.min(axis=2)
        _, _, boxes, _ = cv2.connectedComponentsWithStats(((low > pale[0]) & (low < pale[1])).astype(np.uint8))
        x, y, w, h = max((box[:4] for box in boxes[1:]), key=lambda box: box[2] * box[3], default=(0, 0, 0, 0))
        if misses(looks[film]) or w * scale < 30:
            return []
        part = half(looks[film])

        def one(top, bottom, text, sure, tall):
            right = x + w * (0.4 if part else 1)
            return {"corners": np.float32([[x, y + top * h], [right, y + top * h], [right, y + bottom * h], [x, y + bottom * h]]) * scale, "text": text, "sure": sure, "tall": tall}
        text = old if film == "old" else new
        return [one(0.1, 0.9, text[:max(3, len(text) // 2)] if part else text, 0.9, 8.0), *([one(1.2, 1.9, "", 0.0, 5.0)] if below else [])]
    monkeypatch.setattr(small_letters, "_read", read)
    return looks


def wrong_label(tmp_path, count=24, old="VITAMIN C GLOW", new="SSTANIN O OLON", **more) -> tuple[bytes, bytes]:
    return write(tmp_path / "old.mp4", [label(n, W, H, old, ink=RED) for n in range(count)]).read_bytes(), \
        answered(tmp_path, lambda n, wide, high: label(n, wide, high, new, detail=1, ink=BLUE), count, **more)


def on_label(n: int, part=(0.0, 1.0)) -> tuple[slice, slice]:
    left, top, w, h = (v * BIG / W for v in (BOX[0] + n * 3.0, *BOX[1:]))
    return np.s_[round(top) + 4:round(top + h) - 4, round(left + w * part[0]) + 6:round(left + w * part[1]) - 6]


def planes(blob: bytes, folder: Path) -> tuple[np.ndarray, np.ndarray]:
    """The light of every frame, and its blue tone in the same size."""
    path = folder / "read.mp4"
    path.write_bytes(blob)
    seen = given.measured(path)
    size = seen["width"], seen["height"]
    raw = np.stack(list(change_clip._film(path, change_clip._plain(seen, *size), size, "yuv444p"))).reshape(-1, 3, size[1], size[0]).astype(np.float32)
    return raw[:, 0], raw[:, 1]


def like(one: np.ndarray, two: np.ndarray) -> float:
    return float(np.corrcoef(one.ravel(), two.ravel())[0, 1])


@pytest.mark.parametrize("half", [lambda look: False, lambda look: look <= 2])
def test_letters_that_the_model_changed_are_the_originals_in_every_frame(tmp_path, small_size, monkeypatch, half):
    """Also when the reader misses looks, and when it saw only half of the label at first: the whole line, in light and in
    color, at the place where it stands in that frame. A place that comes and goes would blink."""
    source, answer = wrong_label(tmp_path)
    reads(monkeypatch, "VITAMIN C GLOW", "SSTANIN O OLON", misses=lambda look: look == 3, half=half)
    done = upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")
    (made, tone), (old, old_tone), came = planes(done["blob"], tmp_path), planes(source, tmp_path), light(answer, tmp_path)[:, :TALL, :BIG]
    for n in range(24):
        plain, plain_tone = (cv2.resize(one[n], (BIG, TALL), interpolation=cv2.INTER_LANCZOS4) for one in (old, old_tone))
        for part in ((0.0, 0.45), (0.45, 0.85)):
            here = on_label(n, part)
            assert like(made[n][here], plain[here]) > max(0.96, like(made[n][here], came[n][here]) + 0.05), (n, part)
            assert like(tone[n][here], plain_tone[here]) > 0.6, (n, part)
    away, fine = np.s_[TALL // 2 + 130:, :], grain(BIG, TALL)   # and nothing else became softer
    kept, there = (like((one - soft(one, 2))[away], (fine - soft(fine, 2))[away]) for one in (made[12], came[12]))
    assert kept > 0.93 * there > 0.5
    (said,) = [one for one in done["warnings"] if "taken from the original" in one]
    assert "0.0 to 1.0 seconds, in the middle, about 8 pixels high" in said


def test_letters_that_the_model_got_right_stay_crisp(tmp_path, small_size, monkeypatch):
    source, answer = wrong_label(tmp_path, 12, "VITAMIN C", "VITAMIN C")
    without = upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")
    reads(monkeypatch, "VITAMIN C", "VITAMIN C")
    done = upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")
    assert done["blob"] == without["blob"] and done["warnings"] == without["warnings"] == []


def test_print_that_nobody_can_spell_is_taken_with_its_line(tmp_path, small_size, monkeypatch):
    def with_print(n, wide, high, word, below, **more):
        frame, by = label(n, wide, high, word, speed=0, **more), wide / W
        for k in range(18):   # strokes under the label, that the model turned into others
            x = round((BOX[0] + 8 + k * 7) * by)
            frame[round(127 * by):round(138 * by), x:x + round((1 + (k * below) % 3) * by)] = 200
        return frame
    source = write(tmp_path / "old.mp4", [with_print(n, W, H, "VITAMIN C", 1) for n in range(12)]).read_bytes()
    answer = answered(tmp_path, lambda n, wide, high: with_print(n, wide, high, "SSTANIN O", 2), 12)
    reads(monkeypatch, "VITAMIN C", "SSTANIN O", below=True)
    made, old, came = light(upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")["blob"], tmp_path), light(source, tmp_path), light(answer, tmp_path)
    here = np.s_[128 * 3:137 * 3, (BOX[0] + 6) * 3:(BOX[0] + 130) * 3]
    assert like(made[6][here], cv2.resize(old[6], (BIG, TALL), interpolation=cv2.INTER_LANCZOS4)[here]) > 0.95 > 0.9 > like(made[6][here], came[6][:TALL, :BIG][here])


@pytest.mark.parametrize("fault", [given.Unusable("the reader could not be fetched", "Look."), cv2.error("broken")])
def test_without_the_reader_a_clip_is_finished_and_the_next_call_finishes_it_anew(desk, monkeypatch, fault):
    """It costs nothing, and the answer says that nobody looked, before the price as well."""
    def none(*_):
        raise fault
    monkeypatch.setattr(small_letters, "_read", none)
    path = write(desk.home / "bottle.mp4", [label(n, W, H, "VITAMIN C") for n in range(12)])
    asked = desk.call(path)
    assert any("Nobody could look for small letters" in one and one in asked["next"]["ask"] for one in asked["warnings"])
    reads(monkeypatch, "VITAMIN C", "SSTANIN O")
    assert not any("Nobody could look" in one for one in desk.call(path)["warnings"])   # with the reader back, the next call looks
    monkeypatch.setattr(small_letters, "_read", none)
    out = desk.buy(path)
    assert out["state"] == "done" and any("not looked after" in one and "compare every label" in one and "pays nothing" in one for one in out["warnings"])
    first = Path(out["files"][0]).read_bytes()
    looks = reads(monkeypatch, "VITAMIN C", "SSTANIN O")
    again = desk.call(path)
    assert again["state"] == "done" and looks["new"] > 0 and any("taken from the original" in one for one in again["warnings"]) and len(desk.service.paid) == 1
    assert again["files"] == out["files"] and Path(again["files"][0]).read_bytes() != first
    looks["new"] = 0
    assert desk.call(path)["state"] == "done" and looks["new"] == 0   # and now it stays


def test_small_letters_are_told_before_the_price_with_their_second(desk, monkeypatch):
    reads(monkeypatch, "$49", "")
    frames = [label(n - 24, W, H, "$49") if n >= 24 else label(0, W, H, "", pale=60) * 0.2 for n in range(60)]
    out = desk.call(write(desk.home / "bottle.mp4", frames))
    (said,) = [one for one in out["warnings"] if "Small letters stand" in one]
    assert out["state"] == "estimate" and out["warnings"][0] == told(VIDEO) and said in out["next"]["ask"] and desk.service.uploads == []
    assert "at 1.0 to 2.5 seconds, in the middle, about 8 pixels high" in said


@pytest.mark.parametrize("old, new, right", [
    ("SOLMER", ["SOLMERE", "SOLMERE", "SOLMERE"], True),            # the last letter was not read in the original
    ("OPENCLIPS.AI", ["OPENCUPS.AI", "OPENCUPS.AI"], False),
    ("SOLMERE", ["SOLMERE", "NOCNERE", "SOLNERE"], False),          # it changes from look to look
    (None, ["LEMARK GAI", "LEMARK GAI"], False),                    # a smudge that became a name
    ("Now $19.99", ["Now $19.99", "Now $19.99"], True),
    *((old, [new, new], False) for old, new in (
        ("15% VITAMIN C", "10% VITAMIN C"), ("15% VITAMIN C", "5% VITAMIN C"), ("1500 mg", "500 mg"), ("Now $19.99", "Now $1999"), ("SPF 50", "SPF 500"), ("0.5% RETINOL", "05% RETINOL"),
        ("SPF 50+", "SPF 5+"), ("SPF 50+", "SPF 50"), ("$49", "$19"), ("$ 49", "€ 49"), ("-20%", "20%"), ("7,50", "750"), ("SERUM 30 ml", "SERUM 30 m"), ("9", "8")))])
def test_a_line_is_right_only_when_the_original_says_the_same(old, new, right):
    line = object.__new__(small_letters._Line)
    line.places = {n: np.eye(2, 3) for n in range(9)}
    line.read = [*((n, "old", {"text": old, "sure": 0.9, "tall": 8.0}) for n in range(2) if old), *((n, "new", {"text": text, "sure": 0.95, "tall": 8.0}) for n, text in enumerate(new))]
    assert small_letters._right(line) is right


@pytest.mark.parametrize("text, sure, counts", [("$49", 0.5, True), ("7", 0.9, True), ("50+", 0.3, True), ("0", 0.95, False), ("1", 0.95, False), ("Oe", 0.9, False), ("SPF", 0.3, True), ("7", 0.3, False), ("17", 0.3, False), ("23", 0.9, True), ("30%", 0.3, True), ("mild", 0.1, False)])
def test_a_figure_counts_from_one_sign_and_a_ring_or_a_stroke_is_none(text, sure, counts):
    assert small_letters._counts({"text": text, "sure": sure}) is counts


CORNERS = np.float32([[64, 102], [196, 102], [196, 120], [64, 120]])


def greys(frames: list[np.ndarray]) -> np.ndarray:
    return np.stack([np.clip(frame if frame.ndim == 2 else frame[..., 0], 0, 255).astype(np.uint8) for frame in frames])


def followed(frames: list[np.ndarray], n: int, text="VITAMIN C", tall=8.0, cuts=(0,), other=None) -> list:
    return small_letters._lines(greys(frames), list(cuts), [(at, "old", [{"corners": CORNERS, "text": word, "sure": 0.9, "tall": tall}]) for at, word in zip((n, n + 1), (text, other or text))])


STILL, BARE = label(0, W, H, "VITAMIN C"), np.repeat((ground() * 0.6)[..., None], 3, axis=2)


def set_words(text: str) -> np.ndarray:
    """A caption without a ground of its own."""
    frame = np.ascontiguousarray(BARE.astype(np.uint8))
    cv2.putText(frame, text, (66, 117), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (250, 250, 250), 2, cv2.LINE_AA)
    return frame.astype(np.float64)


def ready(line, frames, large=False):
    line.part, line.boxes = {n: float(not large) for n in line.places}, [line.corners]
    line.dropped = line.drops(greys(frames))
    return line


def test_hair_that_is_read_as_letters_is_no_line_and_what_lives_a_moment_would_only_blink():
    frames = [STILL] * 10 + [BARE] * 6
    (line,) = followed(frames, 4)
    assert (line.first, line.last) == (0, 9)
    assert followed(frames, 4, "OEW", other="KQZ") == []   # another word at every look
    assert followed([BARE] * 4 + [STILL] * 2 + [BARE] * 8, 4) == []


def test_a_price_that_changes_on_a_still_picture_is_read_again(monkeypatch):
    """The whole picture is almost the same, and a small spot of it is not."""
    first = np.full((720, 1280, 3), 200, np.uint8)
    second, looked = first.copy(), []
    cv2.putText(second, "$19.99", (600, 400), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (40, 40, 40), 1, cv2.LINE_AA)
    assert np.abs(first.astype(int) - second).mean() < small_letters.STILL
    monkeypatch.setattr(small_letters, "_pictures", lambda *_: enumerate([first, first, second, second]))
    monkeypatch.setattr(small_letters, "_read", lambda picture, long, scale: looked.append(1) or [len(looked)])
    assert small_letters._reads(None, "", (1280, 720), [0, 1, 2, 3], 1, 1.0, {}) == [(0, [1]), (1, [1]), (2, [2]), (3, [2])]


def test_one_look_at_which_the_original_is_misread_does_not_make_a_right_line_soft():
    line = object.__new__(small_letters._Line)
    line.places = {n: np.eye(2, 3) for n in range(9)}
    line.read = [*((n, "old", {"text": "OPENCUPS.AI" if n in (3, 5) else "OPENCLIPS.AI", "sure": 0.9, "tall": 8.0}) for n in range(9)),
                 *((n, "new", {"text": "OPENCLIPS.AI", "sure": 0.95, "tall": 8.0}) for n in range(9))]
    assert small_letters._right(line) is True


@pytest.mark.parametrize("last, right", [("STEP SIX", True), ("STEP SLX", False)])
def test_a_word_that_stands_there_shortly_is_not_outvoted(last, right):
    line = object.__new__(small_letters._Line)
    said = [word for word in ("STEP ONE", "STEP TWO", "STEP THREE", "STEP FOUR", "STEP FIVE") for _ in range(2)] + ["STEP SIX"] * 2
    line.places = {n: np.eye(2, 3) for n in range(len(said))}
    line.read = [(n, film, {"text": last if film == "new" and word == "STEP SIX" else word, "sure": 0.95, "tall": 8.0}) for n, word in enumerate(said) for film in ("old", "new")]
    assert small_letters._right(line) is right


def test_a_line_that_pops_up_is_the_originals_from_its_first_frame():
    frames = [BARE] * 6 + [set_words("NOW $19.99")] * 10 + [BARE] * 4
    line = ready(followed(frames, 9)[0], frames)
    line.sudden = line.at_once(greys(frames))
    share = [small_letters.Kept([line], []).share(n, (W, H)) for n in range(20)]
    assert line.sudden == (True, True) and [n for n in range(20) if share[n] is not None] == list(range(6, 16)) and share[6][111, 130] > 0.99 and share[15][111, 130] > 0.99


def test_a_network_that_swallows_everything_is_asked_shortly(monkeypatch, tmp_path):
    asked = []

    def swallowed(method, url, *, timeout):
        asked.append((method, timeout))
        raise TimeoutError("timed out")
    monkeypatch.setattr(upscale_clip.reader, "folder", lambda: tmp_path)
    monkeypatch.setattr(upscale_clip.network, "request", swallowed)
    with pytest.raises(given.Unusable, match="could not be fetched"):
        REACHABLE()
    assert asked == [("HEAD", 8)]
    for name in upscale_clip.reader.FILES:
        (tmp_path / name).write_bytes(b"x")
    REACHABLE()
    assert len(asked) == 1


def test_a_site_with_many_silent_addresses_is_waited_for_once(monkeypatch, tmp_path):
    monkeypatch.setattr(upscale_clip.reader, "folder", lambda: tmp_path)
    monkeypatch.setattr(upscale_clip.network, "request", lambda *_, **__: threading.Event().wait(3))
    monkeypatch.setattr(upscale_clip, "REACH_S", 0.1)
    since = time.monotonic()
    with pytest.raises(given.Unusable, match="did not answer"):
        REACHABLE()
    assert time.monotonic() - since < 1


def test_a_place_goes_over_slowly_in_a_shot_and_ends_with_it_at_a_cut():
    frames = [STILL] * 12 + [BARE] * 8
    line = ready(followed(frames, 4)[0], frames)
    kept = small_letters.Kept([line], [])
    share = [0.0 if (one := kept.share(n, (W, H))) is None else float(one[111, 130]) for n in range(20)]
    assert share[0] > 0.99 and share[7] > 0.99 and share[12:] == [0.0] * 8 and max(a - b for a, b in zip(share, share[1:])) < 0.25
    line = ready(followed(frames, 4, cuts=(0, 12))[0], frames)
    assert small_letters.Kept([line], []).share(11, (W, H))[111, 130] > 0.99


def test_a_line_is_the_originals_to_the_last_frame_before_a_cut(tmp_path, small_size, monkeypatch):
    """The label of the first shot is the original's to its last frame. It does not go over into the next shot."""
    def film(n, wide, high, word):
        return label(n, wide, high, word, ink=RED) if n < 12 else np.repeat((ground(wide, high) * 0.3 + 130)[..., None], 3, axis=2)
    source = write(tmp_path / "old.mp4", [film(n, W, H, "VITAMIN C") for n in range(24)]).read_bytes()
    reads(monkeypatch, "VITAMIN C", "SSTANIN O", pale=(200, 232))
    made, old = (light(blob, tmp_path) for blob in (upscale_clip.finish(source, answered(tmp_path, lambda n, w, h: film(n, w, h, "SSTANIN O"), 24), {"size": "1080p"}, "mp4")["blob"], source))
    assert like(made[11][on_label(11)], cv2.resize(old[11], (BIG, TALL), interpolation=cv2.INTER_LANCZOS4)[on_label(11)]) > 0.96


def test_size_is_judged_in_each_frame():
    """The camera comes close: the letters are the original's while they are small, and go over into the model's own."""
    line = object.__new__(small_letters._Line)
    line.places = {n: np.float64([[1 + n / 10, 0, 0], [0, 1 + n / 10, 0]]) for n in range(50)}
    line.read = [(n, "old", {"text": "VITAMIN C", "sure": 0.9, "tall": 8 * (1 + n / 10)}) for n in (0, 20, 40)]
    part = line.small()
    assert all(part[n] > 0.99 for n in part if line.tall(n) < small_letters.SAFE) and all(part[n] < 0.01 for n in range(30, 50))
    assert max(part[n] - part[n + 1] for n in range(49)) < 0.2


@pytest.mark.parametrize("after, once", [([BARE] * 6, True), ([set_words("VITAMIN C") * share + BARE * (1 - share) for share in (0.75, 0.5, 0.25)] + [BARE] * 3, False),
                                         ([set_words("I LOVE IT")] * 6, False)])
def test_only_a_caption_that_goes_at_once_and_leaves_its_place_bare_is_wiped_for_one_frame(after, once):
    """Where the next word stands already, a wiped place would make its first frame soft."""
    frames = [set_words("VITAMIN C")] * 10 + after
    (line,) = followed(frames, 4)
    ready(line, frames, large=True)
    kept = small_letters.Kept([], [line])
    assert line.dropped is once
    assert [n for n in range(16) if kept.share(n, (W, H)) is not None] == ([10] if once else [])


def test_the_place_of_a_line_has_a_soft_edge_and_leaves_a_caption_alone():
    small, large = (W, H), (BIG, TALL)
    frames = [STILL] * 8
    line = ready(followed(frames, 3)[0], frames)
    old, new = (np.full(w * h * 3 // 2, light_, np.uint8) for (w, h), light_ in ((small, 200), (large, 100)))
    made = small_letters.Kept([line], []).into(4, new, old, small, large)[:BIG * TALL].reshape(TALL, BIG).astype(int)
    assert made.max() == 200 and made.min() == 100 and max(np.abs(np.diff(made, axis=n)).max() for n in (0, 1)) < 25
    assert (small_letters.Kept([line], [line]).into(4, new, old, small, large)[:BIG * TALL].reshape(TALL, BIG)[330, 390]) == 100


def test_a_hand_that_passes_and_a_leap_do_not_lose_a_line():
    def shaken(n):
        return label(0, W, H, "VITAMIN C", speed=0) if n < 6 else np.roll(label(0, W, H, "VITAMIN C"), (-26, 30) if n % 2 else (4, 9), axis=(0, 1))
    frames = [label(n, W, H, "VITAMIN C") for n in range(24)]
    for n in range(9, 13):
        frames[n][60:160] = 90   # all of it is hidden
    seen = [(n, "old", [{"corners": CORNERS + np.float32([3 * n, 0]), "text": "VITAMIN C", "sure": 0.9, "tall": 8.0}]) for n in (0, 4, 16, 20)]
    (line,) = small_letters._lines(greys(frames), [0], seen)
    assert (line.first, line.last) == (0, 23) and max(abs(float(line.at(n)[0, 0]) - 64 - 3 * n) for n in range(24)) < 6
    assert shaken(7).shape == frames[0].shape


# --- frames that the service lost, and a disk that is full ------------------------------------------------------------------

@pytest.mark.parametrize("fills", [False, True])
def test_a_frame_that_was_lost_in_the_middle_is_found_and_said(tmp_path, small_size, monkeypatch, fills):
    """Also when the last one stands twice, so that the number is right. The reader has to look at the frame that belongs there:
    at the end of a shot, the next number is another shot, with another word."""
    def film(n, wide, high):
        frame = label(n, wide, high, "VITAMIN C") if n < 20 else 255 - label(n - 20, wide, high, "", pale=90)
        frame[: high // 3] = 40
        frame[: high // 3, : round(wide * (n + 1) / 48)] = 180
        return frame
    source = write(tmp_path / "old.mp4", [film(n, W, H) for n in range(40)]).read_bytes()
    order = [n for n in range(40) if n != 9] + ([39] if fills else [])
    answer = answered(tmp_path, lambda n, wide, high: film(order[n], wide, high), len(order))
    seen = []

    def read(picture, long, scale):
        seen.append((long, bool(picture[-20:].mean() > 128)))   # the second shot is the bright one
        return []
    monkeypatch.setattr(small_letters, "_read", read)
    monkeypatch.setattr(upscale_clip._Mend, "frame", lambda self, old, new: new.tobytes())
    done = upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")
    bars = [round(int((frame[TALL // 6] > 160).sum()) * 48 / BIG) - 1 for frame in light(done["blob"], tmp_path)]
    assert [n for n in range(40) if bars[n] != n] == [9] and bars[9] in (8, 10)
    (said,) = [one for one in done["warnings"] if "laid at their own moments" in one]
    assert "at 0.4 seconds" in said
    old, new = ([shot for long, shot in seen if long == small_letters.SIZES[film]] for film in ("old", "new"))
    assert old.count(True) == new.count(True) and old.count(False) == new.count(False)


def test_a_full_disk_is_said_in_plain_words_and_the_scratch_file_is_gone(tmp_path, small_size, monkeypatch):
    source, answer = wrong_label(tmp_path, 8)
    reads(monkeypatch, "VITAMIN C", "SSTANIN O")
    redraw = upscale_clip._redraw

    def watched(old, *rest):
        assert not (old.parent / "grey.raw").exists()   # it is larger than the clip, so it may not stay beside the next one
        return redraw(old, *rest)
    monkeypatch.setattr(upscale_clip, "_redraw", watched)
    assert upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")["passing"] is False
    opened = Path.open

    def full(self, mode="r", *more, **named):
        if self.name == "grey.raw":
            raise OSError(28, "No space left on device")
        return opened(self, mode, *more, **named)
    monkeypatch.setattr(Path, "open", full)
    done = upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")
    assert done["passing"] is True and any("too little room on its disk" in one for one in done["warnings"])
    monkeypatch.setattr(upscale_clip.change_clip, "WEB", ("-colorspace", "nothing"))   # the film cannot be written
    monkeypatch.setattr(upscale_clip.shutil, "disk_usage", lambda _: type("Room", (), {"free": 1000})())
    with pytest.raises(given.Unusable, match="too little room") as no:
        upscale_clip.finish(source, answer, {"size": "1080p"}, "mp4")
    assert "nothing is paid again" in no.value.fix


# --- the live test ----------------------------------------------------------------------------------------------------------

def test_every_check_of_this_tool_has_a_measure_and_a_number_is_compared_sign_by_sign(tmp_path, monkeypatch):
    from adapters import reader
    from core import data
    from tools import agent_tool_test as live

    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    assert not [check["id"] for check in data.agent_tool(VIDEO)["checks"] if check["id"] not in live.MEASURES]
    old, new = (write(tmp_path / f"{name}.mp4", [np.full((90 * by, 160 * by), 60 * by) for _ in range(6)]) for name, by in (("one", 2), ("two", 4)))
    monkeypatch.setattr(reader, "_found", lambda picture, long: [np.float32([[10, 10], [90, 10], [90, 24], [10, 24]])])
    for was, now, right in (("Now $19.99", "Now $1999", False), ("SPF 50+", "SPF 50", False), ("$49", "$19", False), ("15% VITAMIN C 30", "15% VITAMIN C 30m", True), ("GLOW SERUM", "GLOW SERUN", True), ("GLOW SERUM", "OLON SEBUN", False)):
        monkeypatch.setattr(reader, "spelled", lambda picture, corners, was=was, now=now: (was if picture.shape[1] == 320 else now, 0.9))
        got = live.letters_right(old, new, {})
        assert got is not None and got[0] is right, (was, now, got)
