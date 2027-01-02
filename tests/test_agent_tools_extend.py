"""`extend-video` (ADR-0017): one sentence, one paid request, and one longer clip whose join does not show. The service here is a
fake that does what the real one did in the paid runs: its first frame shows the clip's last one again, a little darker,
and every fourth frame is a copy, with a step of double width after it."""
from __future__ import annotations

import json
import math
import subprocess
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from adapters import extend_clip, given, network
from adapters.providers import openclips_api
from core import agent_tools, data, jobs, local_work
from tests import corekit
from tests.corekit import ROOT

SLUG = "extend-video"
FILE = next((path for folder in ("packs", "drafts") if (path := ROOT / folder / "agent-tools" / f"{SLUG}.yaml").is_file()), None)
pytestmark = [pytest.mark.live_prices, pytest.mark.skipif(FILE is None, reason=f"{SLUG} is not in this repository")]
SIZE, STEP = (320, 180), 1.6
SHEET = cv2.GaussianBlur(cv2.resize(np.random.default_rng(5).integers(50, 200, (90, 260, 3), np.uint8), (1300, 450), interpolation=cv2.INTER_CUBIC), (0, 0), 1.5)
WHAT = "The camera glides on over the field"


def view(at: float) -> np.ndarray:
    """What the camera sees at a moment, in frames: it glides over a large sheet at an even pace."""
    return cv2.warpAffine(SHEET, np.float32([[1, 0, -20 - STEP * at], [0, 1, -60]]), SIZE, flags=cv2.INTER_CUBIC)


def write(path: Path, frames, rate="24", sound: float | None = 0.2, *more) -> Path:
    tone = ["-f", "lavfi", "-i", f"anoisesrc=color=pink:seed=3:sample_rate=48000,volume={sound}"] if sound else []
    frames = list(frames)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{SIZE[0]}x{SIZE[1]}", "-r", rate, "-i", "-", *tone, *(["-shortest", "-c:a", "aac"] if sound else []),
                    "-vf", "scale=out_color_matrix=bt709:out_range=tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:v", "libx264", "-crf", "8", "-pix_fmt", "yuv420p", *more, str(path)], input=b"".join(f.tobytes() for f in frames), check=True)
    return path


def frames_of(path: Path | str) -> list[np.ndarray]:
    reader, out = cv2.VideoCapture(str(path)), []
    while (got := reader.read())[0]:
        out.append(got[1])
    return out


class Service:
    def __init__(self, folder: Path):
        self.folder, self.paid, self.sent, self.price = folder, [], b"", None
        self.shape = ()
        self.last, self.pace, self.loud, self.jump, self.short = 95.0, 1.0, 0.05, 0.0, 0   # the moment of the clip's last frame, and how far one of our frames goes

    def make(self, seconds: int) -> bytes:
        times = [self.last]                              # the last picture again
        for n in range(1, seconds * 24 - self.short):
            wide = {0: 0.0, 1: 1.0, 2: 2.0, 3: 1.0}[n % 4]   # a copy, a step, a step of double width, a step
            times.append(times[-1] + wide * self.pace)
        made = [np.clip(view(at + self.jump) * (0.94 if n < 1 else 0.97) - 1, 0, 255).astype(np.uint8) for n, at in enumerate(times)]
        write(self.folder / "made.mp4", made, "24", self.loud)
        if self.shape:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.folder / "made.mp4"), "-vf", *self.shape, "-c:a", "copy", "-c:v", "libx264", "-crf", "8", str(self.folder / "shaped.mp4")], check=True)
            return (self.folder / "shaped.mp4").read_bytes()
        return (self.folder / "made.mp4").read_bytes()

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        def say(body, status=200):
            return status, {}, json.dumps(body).encode()
        if url.endswith("/api/auth/me/"):
            return say({"workspaces": [{"id": 42}]})
        if url.endswith("/presigned_upload_url/"):
            return say({"uploadUrl": "https://put.example.com/x", "publicUrl": "https://cdn.example.com/in.mp4"})
        if method == "PUT":
            self.sent = data
            return 200, {}, b""
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("/preview_cost/"):
            clip = math.ceil(len(frames_of(self._keep())) / 24)
            seconds = body["params"]["duration"]
            return say({"tokenCost": self.price or math.ceil(18.599879 * (seconds + max(clip, math.ceil(seconds * 2 / 3)))), "currentBalance": 5000, "sufficient": True})
        if url.endswith("/registry_proxy/"):
            self.paid.append(body)
            return say({"id": 7, "actionStatus": "processing"}, 202)
        if "/generated_creatives/" in url:
            return say({"actionStatus": "success", "videoUrl": "https://cdn.example.com/out.mp4"})
        if url == "https://cdn.example.com/out.mp4":
            return 200, {}, self.make(self.paid[-1]["params"]["duration"])
        raise AssertionError(f"no fake for {method} {url}")

    def _keep(self) -> Path:
        path = self.folder / "sent.mp4"
        path.write_bytes(self.sent)
        return path


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    (tmp_path / "service").mkdir()
    service, ws, home = Service(tmp_path / "service"), corekit.stage(tmp_path / "ws"), tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(network, "request", service)
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws))
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    monkeypatch.setattr(local_work, "done", lambda ws, scope, work, module, what, args, until: getattr(module, what)(*args))

    def call(path, buy=False, **args):
        args = {"input": str(path), "what": WHAT, "seconds": "4", **args}
        out = agent_tools.call(ws, SLUG, args, wait_s=20.0)
        if buy:
            assert out["state"] == "estimate", out
            out = agent_tools.call(ws, SLUG, {**args, "approve": out["estimate"]["digest"], "said": "yes, make it longer (yes, do it)"}, wait_s=60.0)
        return out
    call.service, call.home = service, home
    yield call
    openclips_api.clear_cache()


def sound_of(path, *how) -> np.ndarray:
    return np.frombuffer(subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), *how, "-ac", "1", "-ar", "48000", "-f", "s16le", "-"], capture_output=True, check=True).stdout, np.int16).astype(float)


def level(heard: np.ndarray, first: float, last: float) -> float:
    return float(np.sqrt((heard[int(first * 48000):int(last * 48000)] ** 2).mean()))


def test_the_price_comes_first_and_counts_the_end_of_the_clip_that_is_sent(desk):
    out = desk(write(desk.home / "field.mp4", map(view, range(240))))
    assert out["state"] == "estimate" and desk.service.paid == [] and desk.service.sent == b""
    assert out["estimate"]["rows"][0]["credits"] == math.ceil(18.599879 * (4 + 4)), "four new seconds and four of the ten"
    assert "only its last 3.7 seconds, with their sound" in out["next"]["ask"] and WHAT in out["next"]["ask"] and "never did" in out["next"]["ask"]


def test_the_join_does_not_show_in_place_movement_or_light(desk):
    clip = write(desk.home / "field.mp4", map(view, range(96)))
    out = desk(clip, buy=True)
    assert out["state"] == "done", out
    facts, frames = given.measured(Path(out["files"][0])), frames_of(out["files"][0])
    assert Path(out["files"][0]).name == "field-longer.mp4" and facts["frames"] == 192 and facts["fps"] == 24 and facts["sound"]
    assert out["measured"]["join"] == {"frame": 96, "second": 4.0} and out["measured"]["new_seconds"] == 4.0
    ours = frames_of(clip)
    assert max(float(np.abs(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(int) - cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)).mean()) for a, b in zip(ours, frames)) < 1.5, "the person's part is as it was"

    def moved(a, b):
        return float(cv2.phaseCorrelate(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.float32), cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.float32))[0][0])
    steps = np.array([moved(a, b) for a, b in zip(frames, frames[1:])])
    before, new = steps[60:94], steps[95:189]
    assert abs(steps[95] - np.median(before)) < 0.5 * abs(np.median(before)), "the first new frame is one step on, and no copy"
    assert np.abs(new - np.median(before)).max() < 0.75 * abs(np.median(before)), "no frame stands still and none leaps"
    light = [float(frame.mean()) for frame in frames]
    assert abs(light[96] - light[95]) < 1.0 and max(abs(a - b) for a, b in zip(light[90:150], light[91:150])) < 1.0


def test_the_sound_goes_on_without_a_gap_and_starts_as_loud_as_it_was(desk, tmp_path):
    out = desk(write(desk.home / "field.mp4", map(view, range(96))), buy=True)   # the new part is four times quieter
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", out["files"][0], "-ac", "1", "-ar", "48000", str(tmp_path / "s.wav")], check=True)
    with wave.open(str(tmp_path / "s.wav")) as told:
        heard = np.frombuffer(told.readframes(told.getnframes()), np.int16).astype(float)
    loud = [float(np.sqrt((heard[n:n + 2400] ** 2).mean())) for n in range(int(3.5 * 48000), int(4.6 * 48000), 2400)]
    usual = float(np.median(loud))
    assert min(loud) > 0.5 * usual and max(loud) < 2 * usual, loud
    assert len(heard) / 48000 == pytest.approx(8.0, abs=0.06)


def test_a_clip_without_sound_stays_silent_and_none_leaves_the_new_part_silent(desk):
    out = desk(write(desk.home / "mute.mp4", map(view, range(96)), sound=None), buy=True)
    assert desk.service.paid[0]["params"]["generateAudio"] is False and not given.measured(Path(out["files"][0]))["sound"]
    again = desk(write(desk.home / "loud.mp4", map(view, range(96))), buy=True, sound="none")
    assert desk.service.paid[1]["params"]["generateAudio"] is False and given.measured(Path(again["files"][0]))["sound"]
    heard = sound_of(again["files"][0])   # the fake service sends a sound all the same
    assert level(heard, 1, 3) > 300 and level(heard, 4.3, 7.8) < 2


def test_a_clip_with_thirty_pictures_a_second_goes_out_slowed_and_comes_back_at_its_pace(desk):
    desk.service.last = 119.0
    clip = write(desk.home / "phone.mp4", map(view, range(120)), "30")
    assert any("5 new seconds" in told for told in desk(clip)["warnings"])
    out = desk(clip, buy=True)
    sent = given.measured(desk.service._keep())
    assert sent["fps"] == 24 and sent["frames"] % 8 == 1, "every picture leaves, in a number that the model keeps"
    assert desk.service.paid[0]["params"]["duration"] == 5
    facts = given.measured(Path(out["files"][0]))
    assert facts["fps"] == 30 and facts["frames"] == 240 and facts["seconds"] == pytest.approx(8.0, abs=0.02)


def test_a_clip_with_sixty_keeps_them_and_the_new_part_shows_each_picture_twice(desk):
    desk.service.last, desk.service.pace = 199.0, 2.0
    out = desk(write(desk.home / "fast.mp4", map(view, range(200)), "60"), buy=True)
    facts, frames = given.measured(Path(out["files"][0])), frames_of(out["files"][0])
    assert facts["fps"] == 60 and facts["frames"] == 440
    assert np.abs(frames[200].astype(int) - frames[201]).mean() < 1 < np.abs(frames[201].astype(int) - frames[202]).mean()


def test_only_the_last_shot_is_sent_when_it_is_long_enough():
    takes = {"video": {"min_seconds": 2, "max_seconds": 30, "fps": 24, "frame_step": 8, "new_min_seconds": 4, "new_max_seconds": 30}}
    assert extend_clip._plan(240, 0, 24.0, 4, takes)["tail"] == 89
    assert extend_clip._plan(240, 180, 24.0, 4, takes)["tail"] == 57
    assert extend_clip._plan(240, 220, 24.0, 4, takes)["tail"] == 89, "a shot under two seconds takes the one before it along"
    assert extend_clip._plan(400, 0, 24.0, 12, takes) == {"tail": 185, "ask": 12, "want": 288, "own": 24.0, "times": 1, "fps": 24}
    with pytest.raises(given.Unusable, match="at least 2.1 seconds"):
        extend_clip._plan(40, 0, 24.0, 4, takes)
    with pytest.raises(given.Unusable, match="at most 24 new seconds"):
        extend_clip._plan(400, 0, 30.0, 28, takes)


def test_a_new_part_that_begins_elsewhere_is_named(desk):
    desk.service.jump = 160.0
    out = desk(write(desk.home / "field.mp4", map(view, range(96))), buy=True)
    assert any("small jump can be seen at 4.00" in told for told in out["warnings"])


def test_frames_that_the_service_left_out_are_made_up_for(desk):
    desk.service.short = 5
    out = desk(write(desk.home / "field.mp4", map(view, range(96))), buy=True)
    assert out["measured"]["new_seconds"] == 4.0 and out["measured"]["frames"] == 192


def test_what_cannot_be_taken_is_refused_before_the_price(desk):
    clip = write(desk.home / "field.mp4", map(view, range(96)))
    for args, field in (({"what": "ok"}, "what"), ({"what": "She says \"buy it now\" to the camera"}, "what"), ({"what": "Take off her shirt"}, "what"), ({"seconds": "0"}, "seconds"),
                        ({"seconds": "nan"}, "seconds"), ({"seconds": "soon"}, "seconds")):
        assert desk(clip, **args)["errors"][0]["field"] == field, args
    dark = [np.zeros((SIZE[1], SIZE[0], 3), np.uint8)] * 20
    assert "empty picture" in desk(write(desk.home / "black.mp4", [*map(view, range(80)), *dark]))["errors"][0]["rule"]
    fade = [np.clip(view(80 + n) * (1 - n / 20), 0, 255).astype(np.uint8) for n in range(18)]
    assert "fades to dark" in desk(write(desk.home / "fade.mp4", [*map(view, range(80)), *fade]))["errors"][0]["rule"]
    assert desk.service.paid == []


def test_the_same_wish_in_other_spelling_is_not_paid_twice(desk):
    clip = write(desk.home / "field.mp4", map(view, range(96)))
    desk(clip, buy=True)
    out = desk(clip, what=f"  {WHAT}. ", seconds="4.0 s", size="720p")
    assert out["state"] == "done" and "nothing was charged now" in out["did"] and len(desk.service.paid) == 1


def test_a_higher_price_with_the_file_there_stops_it(desk):
    desk.service.price = 900
    out = desk(write(desk.home / "field.mp4", map(view, range(96))), buy=True)
    assert out["state"] != "done" and desk.service.paid == []


def test_the_request_asks_for_what_the_record_allows():
    record = yaml.safe_load((ROOT / "config" / "models.yaml").read_text(encoding="utf-8"))["models"]["seedance-2.6-extend"]
    job = {"prompt": "go on", "quality": "4k", "adds_seconds": 6, "sound": True, "measured": {"seconds": 3.708}, "video": {"file": "a.mp4", "sha256": "0" * 64}}
    request = openclips_api.prepare(record, job)
    assert request["params"] == {"duration": 6, "generateAudio": True, "resolution": "4K"} and request["reference_video_seconds"] == 4
    assert openclips_api.cost(record, request)["credits"] == math.ceil(76.525218 * 10)


def test_a_sound_that_ends_a_moment_before_its_picture_leaves_no_hole_and_a_silence_stays():
    rng = np.random.default_rng(2)
    noise = rng.normal(0, 0.2, (48000, 2)).astype(np.float32)
    short = noise.copy()
    short[-1300:] = 0
    for sound in (short, noise[:-1300]):
        whole, after = extend_clip._filled(sound, 48000, 5760)
        assert len(whole) == 48000 and len(after) == 5760 and (whole[:46000] == noise[:46000]).all()
        joined = np.concatenate([whole, after])
        assert min(float(np.sqrt((joined[n:n + 480] ** 2).mean())) for n in range(40000, len(joined) - 480, 240)) > 0.1, "no moment of it is silent"
    whole, after = extend_clip._filled(noise[:30000], 48000, 5760)
    assert (whole[:30000] == noise[:30000]).all() and not whole[30000:].any() and not after.any(), "a silence is no hole"
    room = np.concatenate([noise[:38000], noise[38000:] * 0.01])   # a word, and then the quiet room
    assert (extend_clip._filled(room, 48000, 5760)[0] == room).all()


def test_the_sound_of_the_clip_itself_comes_back_as_it_was(desk):
    clip = write(desk.home / "whole.mp4", map(view, range(144)), sound=None)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-f", "lavfi", "-i", "anoisesrc=color=pink:seed=8:sample_rate=48000:duration=4,volume=0.2", "-c:v", "copy", "-c:a", "aac", str(desk.home / "part.mp4")], check=True)
    desk.service.last = 143.0
    out = desk(desk.home / "part.mp4", buy=True)
    before, after = sound_of(desk.home / "part.mp4"), sound_of(out["files"][0])
    assert level(after, 0.2, 3.8) == pytest.approx(level(before, 0.2, 3.8), rel=0.05) and level(after, 4.3, 5.8) < 3


def test_the_same_four_seconds_are_not_paid_twice_when_fewer_are_asked_for(desk):
    clip = write(desk.home / "field.mp4", map(view, range(96)))
    desk(clip, buy=True)
    out = desk(clip, seconds="2.5")
    assert out["state"] == "done" and out["measured"]["new_seconds"] == 2.5 and len(desk.service.paid) == 1


def test_a_size_above_the_clip_is_not_paid_for(desk):
    clip = write(desk.home / "field.mp4", map(view, range(96)))
    own, large = desk(clip), desk(clip, size="1080p")
    assert own["estimate"]["rows"][0]["credits"] == large["estimate"]["rows"][0]["credits"]
    assert any("would only cost more" in told for told in large["warnings"]) and not any("would only cost more" in told for told in own["warnings"])


@pytest.mark.parametrize("way", ["scale=240:180", "crop=240:180"])
def test_an_answer_in_another_shape_is_never_paid_for_in_vain(desk, way):
    desk.service.shape = (way,)
    out = desk(write(desk.home / "field.mp4", map(view, range(96))), buy=True)
    facts = given.measured(Path(out["files"][0]))
    assert out["state"] == "done" and (facts["width"], facts["height"], facts["frames"]) == (*SIZE, 192)
    assert any("another shape" in told for told in out["warnings"])
    if way.startswith("scale"):
        frames = frames_of(out["files"][0])
        assert float(np.abs(frames[96].astype(int) - frames[95]).mean()) < 14, "a pressed picture is drawn wide again"


def test_what_was_never_run_is_said_before_the_price_and_4k_is_not_offered(desk):
    takes = yaml.safe_load((ROOT / "config" / "models.yaml").read_text(encoding="utf-8"))["models"]["seedance-2.6-extend"]["takes"]
    options = {"what": WHAT, "seconds": "4", "size": "own", "sound": "auto"}
    usual = write(desk.home / "field.mp4", map(view, range(72)))
    assert not any("Nobody has tried" in told for told in desk(usual)["warnings"])
    odd = desk.home / "square.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(usual), "-vf", "crop=180:180", "-c:v", "libx264", str(odd)], check=True)
    assert any("Nobody has tried this command in the shape of your clip yet" in told for told in desk(odd)["warnings"])
    for wide, size in ((1920, "1080p"), (3840, "1080p"), (1280, "720p")):
        assert extend_clip._drawn_at({"width": wide, "height": wide * 9 // 16}, "own") == size
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(usual), "-vf", "scale=1920:1080", "-c:v", "libx264", "-preset", "ultrafast", str(desk.home / "hd.mp4")], check=True)
    assert any("Nobody has tried this command at 1080p yet" in told for told in extend_clip.take((desk.home / "hd.mp4").read_bytes(), options, takes)["warnings"])
    assert desk(usual, size="4k")["errors"][0]["field"] == "size"
    said = desk(usual)["next"]["ask"]
    assert "small sports mark" in said and "made up as well" in said and "music" in said


def test_what_happens_to_the_sound_is_said_before_the_price(desk):
    clip, tone = write(desk.home / "mute.mp4", map(view, range(96)), sound=None), "anoisesrc=color=pink:seed=8:sample_rate=48000:duration={},volume=0.1"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-f", "lavfi", "-i", tone.format(7), "-f", "lavfi", "-i", tone.format(4), "-map", "0:v", "-map", "1:a", "-map", "2:a",
                    "-c:v", "copy", "-c:a", "aac", "-ac:a:0", "6", str(desk.home / "odd.mp4")], check=True)
    told = " ".join(desk(desk.home / "odd.mp4")["warnings"])
    assert "goes on for 3.0 seconds" in told and "2 sound tracks" in told and "stereo" in told


def test_six_channels_keep_their_loudness(tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=2,volume=0.5,pan=5.1|FL=c0|FR=0*c0|FC=0*c0|LFE=0*c0|BL=0*c0|BR=0*c0", "-c:a", "flac", str(tmp_path / "six.mkv")], check=True)
    heard = extend_clip._heard(tmp_path / "six.mkv", tmp_path / "x.raw")
    assert float(np.abs(heard[4800:-4800, 0]).max()) == pytest.approx(0.5 / 8, rel=0.1)   # the loudness that the source of this test has


def test_a_quickened_sound_ends_earlier_and_keeps_its_pitch(tmp_path):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=5", str(tmp_path / "a.wav")], check=True)
    heard = extend_clip._heard(tmp_path / "a.wav", tmp_path / "x.raw", ",atempo=1.25")[:, 0]
    assert len(heard) / 48000 == pytest.approx(4.0, abs=0.05)
    assert np.argmax(np.abs(np.fft.rfft(heard[48000:96000]))) == pytest.approx(440, abs=3)


def test_a_new_part_that_stands_still_at_first_does_not_freeze_the_join():
    ours = [cv2.resize(view(80 + n), (240, 135)).transpose(2, 0, 1) for n in range(16)]
    theirs = [ours[-1]] * 8 + [cv2.resize(view(95 + n), (240, 135)).transpose(2, 0, 1) for n in range(1, 40)]
    assert extend_clip._start(ours, theirs)[0] == 8


def test_a_clip_that_would_fill_the_memory_is_refused_before_the_price(desk, monkeypatch):
    monkeypatch.setattr(extend_clip, "LARGEST", SIZE[0] * SIZE[1] * 48)
    out = desk(write(desk.home / "field.mp4", map(view, range(96))))
    assert "at most 2 seconds here" in out["errors"][0]["rule"] and desk.service.paid == []


def test_speech_is_told_from_silence_and_from_an_apostrophe():
    for words in ("He says buy it now to the camera", "She turns and says thank you", 'He tells her "run"', "A voice-over explains it"):
        assert extend_clip.SAYS.search(words), words
    for words in ("She asks the waiter's name", "She asks for the pot and he doesn't look up", "She says nothing and smiles", "The sign says OPEN and she walks in"):
        assert not extend_clip.SAYS.search(words), words


def test_steps_that_are_now_short_and_now_long_become_even():
    at = np.cumsum([0, *([0.5, 1.5] * 30)])
    frames = [cv2.resize(view(30 + one), (240, 135)).transpose(2, 0, 1) for one in at]
    order = extend_clip._paced(frames, 0, 60)
    places = np.interp(order, np.arange(len(at)), at)
    before, now = np.diff(at)[5:55], np.diff(places)[5:55]
    assert now.std() < 0.45 * before.std() and len(order) == 60 and (np.diff(order) >= 0).all()


def test_a_cut_that_the_model_makes_is_named(desk):
    make = desk.service.make

    def cut(seconds):
        made = frames_of(write(desk.service.folder / "one.mp4", [f for f in map(view, np.arange(95, 140))]))
        other = cv2.flip(cv2.resize(view(400)[40:120, 60:200], SIZE), 0)
        return write(desk.service.folder / "made.mp4", [*made, *[cv2.convertScaleAbs(other, alpha=0.5, beta=n * 0.1) for n in range(seconds * 24 - 45)]]).read_bytes()
    desk.service.make = cut
    out = desk(write(desk.home / "field.mp4", map(view, range(96))), buy=True)
    assert make and any("did not stay in the shot" in told and ("5.8 seconds" in told or "5.9 seconds" in told) for told in out["warnings"]), out["warnings"][-1]


def test_the_colours_of_the_model_are_led_back_by_the_picture_that_it_repeats(desk):
    def off(frame):
        b, g, r = (frame[..., n].astype(float) for n in range(3))
        return np.clip(np.stack([b + 6, g - 3, r - 5 * (r < 120)], axis=-1), 0, 255).astype(np.uint8)
    make = extend_clip._colours, extend_clip._coloured
    yuv = [cv2.cvtColor(one, cv2.COLOR_BGR2YUV).transpose(2, 0, 1) for one in (view(95), off(view(95)), view(130), off(view(130)))]
    way = make[0](yuv[0], yuv[1])
    before, after = (float(np.abs(one.astype(float) - yuv[2]).mean()) for one in (yuv[3], make[1](yuv[3], way)))
    assert after < 0.35 * before
    assert make[0](yuv[0], yuv[2]) is None, "another picture teaches nothing"


def test_a_voice_that_ends_after_a_word_is_not_turned_up_and_a_quieter_room_is():
    rng = np.random.default_rng(1)
    def sound(*loud):
        return np.concatenate([rng.normal(0, one, (4800, 2)) for one in loud]).astype(np.float32)
    talk = sound(0.2, 0.2, 0.02, 0.2, 0.2, 0.2, 0.02, 0.2, 0.2, 0.2)
    assert extend_clip._gain(talk, sound(0.2, 0.2, *[0.015] * 8)) < 1.4
    assert extend_clip._gain(sound(*[0.1] * 10), sound(*[0.03] * 10)) == pytest.approx(3.3, abs=0.4)
    assert extend_clip._gain(talk, sound(*[0.0] * 10)) == 1.0


def test_a_mono_clip_keeps_its_loudness(desk, tmp_path):
    clip = write(desk.home / "stereo.mp4", map(view, range(96)))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(clip), "-c:v", "copy", "-ac", "1", "-c:a", "aac", str(desk.home / "mono.mp4")], check=True)
    out = desk(desk.home / "mono.mp4", buy=True)

    def loud(path):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-t", "3", "-i", str(path), "-af", "pan=mono|c0=c0", "-f", "s16le", "-"], capture_output=True, check=True).stdout
        return float(np.sqrt((np.frombuffer(raw, np.int16).astype(float) ** 2).mean()))
    assert loud(out["files"][0]) == pytest.approx(loud(desk.home / "mono.mp4"), rel=0.05)


def test_behind_somebody_who_rides_through_a_still_picture_nothing_is_drawn_anew():
    still, frames = view(95), []
    for at in np.cumsum([0, *([2.0, 5.0] * 24)]):   # the rider moves unevenly, and the camera not at all
        frame = still.copy()
        cv2.rectangle(frame, (int(20 + at), 60), (int(70 + at), 150), (30, 40, 200), -1)
        frames.append(cv2.resize(frame, (240, 135)).transpose(2, 0, 1))
    order = extend_clip._paced(frames, 0, 48)
    assert all(place % 1 == 0 for place in order) and len(order) == 48


def test_a_drawn_frame_leaves_alone_what_stands_still():
    one, two = view(95), view(95)
    cv2.circle(one, (100, 90), 20, (30, 40, 200), -1)
    cv2.circle(two, (108, 90), 20, (30, 40, 200), -1)
    raw = [cv2.cvtColor(frame, cv2.COLOR_BGR2YUV_I420).ravel() for frame in (one, two)]
    made = extend_clip._between(raw[0], raw[1], 0.5, SIZE)
    assert made is not None
    light = made[:SIZE[0] * SIZE[1]].reshape(SIZE[1], SIZE[0]).astype(int) - raw[0][:SIZE[0] * SIZE[1]].reshape(SIZE[1], SIZE[0])
    assert np.abs(light[:, 170:]).max() <= 1 and np.abs(light[:40]).max() <= 1


def test_a_copy_right_after_the_join_gets_its_frame_drawn_over_the_join(desk):
    make = desk.service.make

    def late(seconds):   # no repeated picture, but the first new one is two steps on, and then stands
        times = [97.0, 97.0, *np.arange(98.0, 95.0 + seconds * 24)]
        return write(desk.service.folder / "made.mp4", [view(at) for at in times[:seconds * 24]], "24", 0.05).read_bytes()
    desk.service.make = late
    out = desk(write(desk.home / "field.mp4", map(view, range(96))), buy=True)
    frames = frames_of(out["files"][0])
    steps = [float(np.abs(a.astype(int) - b).mean()) for a, b in zip(frames[88:110], frames[89:110])]
    assert make and len(frames) == 192 and max(steps) < 1.5 * float(np.median(steps)) and min(steps) > 0.5 * float(np.median(steps)), np.round(steps, 1)
