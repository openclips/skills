"""A person's own recording in the film: one clip, whose picture and sound are cut together.

The clip of these tests lights up exactly while its voice speaks. So the film can be measured: at
each frame, the picture on the screen is lit when the voice is heard, or the lips have parted from
the words. The cuts are made by the real ffmpeg; no test starts a renderer or a provider."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from adapters import audio, footage, video_engine
from core import chapters, frames, presenter, recording, render_ops, tools, video_build
from tests import corekit
from tests.test_v2_longform import _setup_youtube_account

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

FPS, W, H = 30, 90, 160
SPOKEN = [   # what is said, and when: one line twice, with pauses that nobody wants
    ("What happens when you ask", 0.5, 1.8),
    ("What happens when you ask for more", 3.2, 5.0),
    ("It gets better every time", 7.4, 9.0),
]
LENGTH = 10.0
CLIP = "inbox/me.mp4"


def spoken_words(lines=SPOKEN) -> list[dict]:
    out = []
    for line, start, end in lines:
        said = line.split()
        step = (end - start) / len(said)
        out += [{"word": w, "start": round(start + i * step, 3), "end": round(start + (i + 1) * step - 0.02, 3)}
                for i, w in enumerate(said)]
    return out


def film_a_person(path: Path, *, spans, length: float = LENGTH, sound: bool = True) -> None:
    """A tall clip that is white while the voice speaks and dark while it does not."""
    t = np.arange(int(length * audio.SR)) / audio.SR
    voice = np.random.default_rng(3).normal(0.0, 0.0004, len(t))
    for a, b in spans:
        on = (t >= a) & (t < b)
        voice[on] += 0.3 * np.sin(2 * np.pi * 220.0 * t[on])
    wav = path.with_suffix(".source.wav")
    path.parent.mkdir(parents=True, exist_ok=True)
    audio.write_wav(wav, voice)
    frames = b"".join(bytes([235 if any(a <= n / FPS < b for a, b in spans) else 20]) * (W * H) for n in range(int(length * FPS)))
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
         *(["-i", str(wav), "-c:a", "aac"] if sound else []),
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10", "-pix_fmt", "yuv420p", str(path)],
        input=frames, check=True, capture_output=True)
    wav.unlink()


@pytest.fixture(scope="module")
def clip(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("clip") / "me.mp4"
    film_a_person(path, spans=[(a, b) for _, a, b in SPOKEN])
    return path


@pytest.fixture
def studio(tmp_path, monkeypatch, clip):
    """An Account with the recording in it, and `film(edit)`: the timeline that the renderer is given."""
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Own Clip", "language": "en",
                                     "presenter_mode": "real_person", "voice": {"strategy": "native"}})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
    tools.call(ws, "style", {"action": "patch", "account": acc, "board": board, "approve_style": True, "reason": "ok"})
    home = ws.for_account(acc)
    home.path("inbox").mkdir(parents=True, exist_ok=True)
    shutil.copy(clip, home.path(CLIP))
    home.write_json(home.path("inbox/words.json"), {"words": spoken_words()})
    drawn: list[dict] = []

    def render(tl, work_dir, out_path, requested_engine="auto"):
        drawn.append(tl)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(corekit.mp4())
        return {"engine": "hyperframes", "version": "1", "reason": "test", "fallback": False, "bytes": 1,
                "width": 1080, "height": 1920, "duration_s": tl["duration_s"], "fps": FPS}

    def mix(out_wav, **kwargs):
        audio.write_wav(out_wav, np.zeros((2, 480)))
        return {"file": str(out_wav), "duration_s": kwargs["duration_s"], "target_lufs": -14.0, "integrated_lufs": -14.0,
                "true_peak_db": -2.5, "lra": 4.0, "bed_below_voice_db": None, "native_below_voice_db": None,
                "music_drop_s": None, "music_offset_s": None, "music_cues_mixed": 0, "automation_windows_applied": 0,
                "has_voice": True, "has_music": False, "has_native": False, "native_clips_mixed": 0, "sfx_count": 0}

    monkeypatch.setattr(render_ops.video_engine, "render_timeline", render)
    monkeypatch.setattr(render_ops.audio_adapter, "build_mixdown", mix)

    class Studio:
        def plan(self, edit: dict, size: str = "instagram/reel") -> dict:
            edit = {"auto_hook": False, "end_card": {"enabled": False}, **edit}
            edit["audio"] = {"speech_file": "inbox/words.json", **edit.get("audio", {})}
            return tools.call(ws, "plan", {"action": "check", "account": acc, "plan": {
                "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": [size], "items": [], "edit": edit}})

        def film(self, edit: dict, size: str = "instagram/reel") -> dict:
            checked = self.plan(edit, size)
            assert checked["ok"], checked["errors"]
            built = tools.call(ws, "render", {"account": acc, "run": checked["run"]["id"], "action": "build"})
            assert built["ok"], built["errors"]
            self.warnings = [str(w) for w in built["warnings"]]
            return drawn[-1]

    studio = Studio()
    studio.home, studio.ws, studio.acc, studio.board, studio.drawn = home, ws, acc, board, drawn
    return studio


def lit(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-r", str(FPS), "-vf", "scale=8:8,format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 64).mean(axis=1) > 120


def heard(path: Path, frames: int) -> np.ndarray:
    pcm, hop = audio.read_pcm(path, channels=1)[0], audio.SR // FPS
    pcm = np.pad(pcm, (0, max(0, frames * hop - len(pcm))))[:frames * hop]
    return np.sqrt((pcm.reshape(frames, hop) ** 2).mean(axis=1)) > 0.02


def on_screen(home, tl: dict) -> np.ndarray:
    """For each frame of the film: is the picture of the person lit? None of it is guessed from the plan."""
    shots = [v for v in tl["tracks"]["visuals"] if v.get("recording")]
    if tl["canvas"]["width"] >= tl["canvas"]["height"]:   # the card of a wide film plays `presenter.source` from its start
        shots = [{"source": tl["presenter"]["source"], "start": 0.0, "end": tl["duration_s"]}]
    out = np.zeros(int(round(tl["duration_s"] * FPS)), bool)
    for v in shots:
        frames = lit(home.path(v["source"]))
        for n in range(int(round(v["start"] * FPS)), min(len(out), int(round(v["end"] * FPS)))):
            out[n] = frames[min(len(frames) - 1, n + int(round((v.get("in_s", 0.0) - v["start"]) * FPS)))]
    return out


def in_sync(home, tl: dict) -> float:
    seen = on_screen(home, tl)
    said = heard(home.path(tl["tracks"]["audio"]["voice_file"]), len(seen))
    assert seen.any() and said.any()
    return float((seen == said).mean())


WHOLE = [{"source": CLIP, "in_s": 0, "out_s": LENGTH}]


@pytest.mark.parametrize("given", [
    {"trims": WHOLE},
    {"trims": WHOLE, "audio": {"voice_file": CLIP}},
    {"presenter": {"source": CLIP}},
    {"presenter": {"source": CLIP}, "trims": WHOLE},
    {"visuals": [{"id": "me", "kind": "video", "source": CLIP, "start": 0, "end": LENGTH}], "audio": {"voice_file": CLIP}},
], ids=["trims", "trims-and-voice", "presenter", "presenter-and-trims", "visual-and-voice"])
def test_tight_cut_takes_pauses_and_retakes_out_of_picture_and_sound_alike(studio, given):
    tl = studio.film({**given, "tight_cut": True, "pause_max_s": 0.2})
    assert in_sync(studio.home, tl) > 0.93
    assert 3.4 < tl["duration_s"] < 4.2   # 1.8 s and 1.6 s of speech, with a breath around each
    words = [w["word"] for c in tl["tracks"]["captions"] for w in c["words"]]
    assert " ".join(words) == "What happens when you ask for more It gets better every time"
    (shot,) = tl["tracks"]["visuals"]   # one file, so one shot: the engine opens it once
    assert (shot["start"], shot["end"]) == (0.0, tl["duration_s"]) and shot["audio_mute"] is True


def test_a_wide_film_cuts_the_presenter_card_with_the_voice(studio):
    tl = studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2,
                      "framing": [{"start": 0, "end": 5.0, "presenter": "full"}]}, "youtube/video-1080p")
    assert in_sync(studio.home, tl) > 0.93 and not tl["tracks"]["visuals"]
    (span,) = tl["presenter"]["framing"]
    assert span["end"] == pytest.approx(1.9, abs=0.1)   # the move is where that word is now


def test_a_tall_film_shows_the_person_and_plays_their_own_sound(studio):
    tl = studio.film({"presenter": {"source": CLIP}})
    assert tl["duration_s"] == pytest.approx(LENGTH, abs=0.05) and in_sync(studio.home, tl) > 0.95


def test_trims_come_first_and_the_words_follow_them(studio):
    keep = [{"source": CLIP, "in_s": 3.0, "out_s": 5.2}, {"source": CLIP, "in_s": 6.4, "out_s": 9.4}]
    tl = studio.film({"trims": keep})
    assert tl["duration_s"] == pytest.approx(5.2, abs=0.02) and in_sync(studio.home, tl) > 0.93
    tight = studio.film({"trims": keep, "tight_cut": True, "pause_max_s": 0.2})
    assert tight["duration_s"] < 4.2 and in_sync(studio.home, tight) > 0.93
    assert [p["src_in"] for p in tight["recording"]] == [pytest.approx(3.15, abs=0.08), pytest.approx(7.35, abs=0.08)]


def test_another_take_can_be_kept_and_the_build_says_which_one_is_in(studio):
    studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2})
    (said,) = [w for w in studio.warnings if w.startswith("Said 2 times")]
    assert "take at 3.20 s" in said and 'leaves out "What happens when you ask" at 0.50 s' in said and "keep_takes: [0.5]" in said
    tl = studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2, "audio": {"keep_takes": [0.5]}})
    words = [w["word"] for c in tl["tracks"]["captions"] for w in c["words"]]
    assert " ".join(words) == "What happens when you ask It gets better every time"
    assert in_sync(studio.home, tl) > 0.93


def takes_of(*lines: str, keep=(), pause: float = 0.8) -> list[tuple[list[str], list[int]]]:
    words, t = [], 0.0
    for line in lines:   # each line after a pause, as somebody says it to a camera
        for w in line.split():
            words.append({"word": w, "start": round(t, 2), "end": round(t + 0.2, 2)})
            t += 0.25
        t += pause
    return [([take["said"] for take in group["takes"]], group["kept"]) for group in audio.find_retakes(words, keep)]


@pytest.mark.parametrize("lines", [
    ("You do not need a gym.", "You do not need a coach.", "You do not need a diet."),
    ("you do not need a gym", "you do not need a coach"),
    ("What if you could sleep more?", "What if you could eat more?"),
    ("Here is why.", "Most people quit in week two.", "Nobody tells them the reason.", "Here is why it matters."),
    ("Here is why.", "Here is why it matters."),
    ("Not everyone needs this app.", "Everyone needs this app."),
    ("We tried it once", "and it failed.", "So we tried it once more."),
    ("In 2024 we sold forty units in the city.", "In 2025 we sold fifty units in the city."),
    ("It works, it works, it works every time.",),
    ("If you are a beginner, this is for you.", "If you are a professional, this is for you."),
    ("This is not a diet.", "It's a habit.", "One small change.", "Every single day.", "This is not a diet."),
    ("You do not need more time today.", "You need focus.", "You do not need more time today."),
    ("Breathe in, breathe out,", "breathe in, breathe out,", "and relax."),
    ("Moraš da vežbaš svaki dan.", "Ne moraš da vežbaš svaki dan."),
    ("I can do this on my own.", "I can't do this on my own."),
    ("This one costs ten dollars and it works great.", "This one costs ninety dollars and it works great."),
    ("The winner of this year is", "Marko.", "The winner of this year is Ana."),
    ("we tried it once", "and it failed", "we tried it once more", "and it worked"),
    ("It was day after day after day after day after day of work.",),
], ids=["a list", "without stops", "one word inside", "a sentence that a longer one begins with", "the same at once",
        "one word before", "a line that goes on after a breath", "two years", "said for effect", "two audiences", "a refrain",
        "something between", "breathing", "ne", "can't", "two prices", "a name after a pause", "two halves", "day after day"])
@pytest.mark.parametrize("pause", [0.8, 0.25], ids=["with pauses", "in one breath"])
def test_speech_of_its_own_is_never_taken_for_another_take(lines, pause):
    assert takes_of(*lines, pause=pause) == []


def test_a_line_broken_off_or_repeated_is_one_line_with_takes():
    assert takes_of("I lose an hour to the", "I lose an hour to the same questions.") == [
        (["I lose an hour to the", "I lose an hour to the same questions."], [1])]
    assert takes_of("The price is forty dollars.", "sorry once more", "The price is forty dollars.") == [
        (["The price is forty dollars. sorry once more", "The price is forty dollars."], [1])]
    assert takes_of("First open the app", "then tap the plus", "First open the app", "then tap the plus and wait.") == [
        (["First open the app then tap the plus", "First open the app"], [1])]
    assert takes_of("It takes five minutes.", "It takes five minutes.") == []   # short, and said twice for effect
    again = "It takes five minutes a day."
    assert takes_of(again, again)[0][1] == [1] and takes_of(again, again, keep=[0.1, 2.4])[0][1] == [0, 1]


@pytest.mark.parametrize("lines, kept", [   # as recognisers wrote real takes down
    (("That was hard.", "We came to talk about.", "We came to talk about the asteroid."), "We came to talk about the asteroid."),
    (("We came to talk about...", "We came to talk about the asteroid."), "We came to talk about the asteroid."),
    (("Send us your notes today.", "So, send us your notes today."), "So, send us your notes today."),
    (("I'm Ibrahim.", "it came from our visit to an it came from our visit to an old school"), "it came from our visit to an old school"),
    (("I want to talk about", "um", "I want to talk about money."), "I want to talk about money."),
    (("We wrote it for Wikipedia.", "Sorry, once more.", "We wrote it for Wikipedias."), "We wrote it for Wikipedias."),
    (("Danas pričamo o tome kako", "izvini, ponovo", "Danas pričamo o tome kako da uštediš."), "Danas pričamo o tome kako da uštediš."),
    (("Please tell us at the end of this research and head to the", "end of this talk and help us to shape it all",
      "Please tell us at the end of this research and hit.", "end of this talk and help us to shape it all"),
     "Please tell us at the end of this research and hit."),
], ids=["a full stop where it broke off", "three dots", "so", "in the same breath", "um", "sorry", "izvini", "one pause at another word"])
def test_a_take_is_found_however_the_recogniser_wrote_it(lines, kept):
    ((said, stays),) = takes_of(*lines)
    assert len(said) == 2 and stays == [1] and said[1] == kept


def test_a_cutaway_covers_the_person_and_the_voice_goes_on(studio):
    film_a_person(studio.home.path("inbox/desk.mp4"), spans=[], length=2.0, sound=False)
    tl = studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2,
                      "visuals": [{"id": "desk", "kind": "video", "source": "inbox/desk.mp4", "start": 7.6, "end": 8.6}]})
    before, desk, after = tl["tracks"]["visuals"]
    assert desk["source"] == "inbox/desk.mp4" and not desk.get("recording")
    assert before["end"] == desk["start"] and desk["end"] == after["start"] and after["end"] == tl["duration_s"]
    assert after["in_s"] == after["start"]   # the person comes back in the middle of the sentence, not at its start


def test_the_person_moves_aside_for_a_beat_that_takes_the_stage(studio):
    tl = studio.film({"presenter": {"source": CLIP}, "beats": [
        {"id": "n", "device": "stat", "placement": "stage", "start": 3.0, "end": 5.0, "headline": "17 notes"}]})
    assert [(v["framing"]["shape"], v["start"], v["end"]) for v in tl["tracks"]["visuals"]] == [
        ("full", 0.0, 3.0), ("split", 3.0, 5.0), ("full", 5.0, tl["duration_s"])]
    ys = [(c["start"], c["position"]["y"] / 1920) for c in tl["tracks"]["captions"]]
    assert all(y < 0.5 for s, y in ys if 3.0 <= s < 5.0) and all(y > 0.6 for s, y in ys if not 3.0 <= s < 5.0)   # never across the face


def test_a_separate_voice_is_never_cut_away_from_the_face(studio):
    audio.write_wav(studio.home.path("inbox/dub.wav"), 0.2 * np.sin(np.arange(int(LENGTH * audio.SR)) / 30.0))
    tl = studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "audio": {"voice_file": "inbox/dub.wav"}})
    assert tl["tracks"]["audio"]["voice_file"] == "inbox/dub.wav" and tl["presenter"]["source"] == CLIP
    assert any("the voice is a file of its own" in w for w in studio.warnings)


def test_footage_that_nobody_reads_stays_silent_and_the_build_says_so(studio):
    tl = studio.film({"trims": [{"source": CLIP, "in_s": 0, "out_s": 4}], "audio": {"speech_file": None}})
    assert tl["tracks"]["audio"]["voice_file"] is None and tl["duration_s"] == pytest.approx(4.0, abs=0.02)
    assert any("is not in the film" in w and "voice_file" in w for w in studio.warnings)


def test_a_missing_recording_is_refused_with_the_plan(studio):
    for edit, field in (({"presenter": {"source": "inbox/gone.mp4"}}, "edit.presenter.source"),
                        ({"trims": [{"source": "inbox/gone.mp4", "in_s": 0, "out_s": 2}]}, "edit.trims[0].source")):
        checked = studio.plan(edit)
        assert [e["field"] for e in checked["errors"]] == [field]


def test_many_cuts_of_a_phone_clip_end_on_the_same_frame_as_the_sound(tmp_path):
    clip = tmp_path / "phone.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=90x160:rate=30000/1001:duration=20",
                    "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=20", "-c:v", "libx264", "-preset",
                    "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clip)], check=True, capture_output=True)
    ranges = [{"source": clip, "in_s": round(i * 0.49 + 0.013, 3), "out_s": round(i * 0.49 + 0.35, 3)} for i in range(38)]
    for segments in (ranges, ranges[::-1]):   # one pass over the file, and one input for each range
        made = audio.trim_media_segments(segments, tmp_path / "out.mp4", fps=FPS)
        assert video_engine.probe_video(tmp_path / "out.mp4")["duration_s"] == pytest.approx(made["duration_s"], abs=0.05)
        assert abs(len(lit(tmp_path / "out.mp4")) - made["duration_s"] * FPS) <= 1.0


def test_an_episode_runs_on_the_cut_recording_and_each_chapter_goes_on_where_the_last_one_ended(tmp_path):
    ws, acct, board = _setup_youtube_account(tmp_path)
    home = ws if ws.account_id else ws.for_account(acct["id"])
    film_a_person(home.path(CLIP), spans=[(a, b) for _, a, b in SPOKEN])
    home.write_json(home.path("inbox/words.json"), {"words": spoken_words()})
    home.path("runs", "r_ep").mkdir(parents=True)

    def chapter(cid: str, seconds: float) -> dict:
        return {"id": cid, "title": cid, "opener": False,
                "beats": [{"id": f"{cid}-t", "device": "title", "start": 0, "end": seconds, "headline": cid}]}

    plan = {"version": 1, "kind": "video", "format": "long-episode", "board": board, "sizes": ["youtube/video-1080p"], "items": [],
            "edit": {"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2, "captions_enabled": True,
                     "audio": {"speech_file": "inbox/words.json"},
                     "chapters": [chapter("ask", 1.9), chapter("better", 1.7)]}}
    ready, warnings, written = presenter.prepare(home, "r_ep", plan, {})
    assert "tight_cut" not in ready["edit"] and plan["edit"]["tight_cut"] is True   # the plan that was given stays as it is
    assert len(written) == 3 and any("Said 2 times" in w for w in warnings)
    episode = chapters.compile_episode(home, "r_ep", plan=ready, manifest_rows={}, account=acct,
                                       size_record=frames.size("youtube/video-1080p"))
    first, second = (c["timeline"] for c in episode["chapters"])
    assert first["presenter"].get("offset_s") is None and second["presenter"]["offset_s"] == first["duration_s"]
    assert episode["audio"]["voice_file"] == ready["edit"]["audio"]["voice_file"] and episode["audio"]["shared_bed"] is True
    assert "better" in " ".join(w["word"] for c in second["tracks"]["captions"] for w in c["words"])
    lights, sound = lit(home.path(ready["edit"]["presenter"]["source"])), home.path(ready["edit"]["audio"]["voice_file"])
    assert (lights == heard(sound, len(lights))).mean() > 0.93
    assert presenter.prepare(home, "r_ep", plan, {})[2] == []   # the same cuts are not made twice


def test_a_snapshot_shows_the_film_after_its_cuts_and_the_cut_is_made_once(studio, monkeypatch):
    edit = {"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2}
    seen = []

    def snap(tl, work_dir, out_dir, **kwargs):
        seen.append(tl)
        return {"engine": "hyperframes", "version": "1", "files": []}

    monkeypatch.setattr(render_ops.video_engine, "snapshot_timeline", snap)
    run = studio.plan(edit)["run"]["id"]
    assert tools.call(studio.ws, "render", {"account": studio.acc, "run": run, "action": "snapshot"})["ok"]
    assert seen[0]["duration_s"] < 4.2 and in_sync(studio.home, seen[0]) > 0.93
    monkeypatch.setattr(audio, "trim_media_segments", lambda *a, **k: pytest.fail("the same cut was made twice"))
    built = tools.call(studio.ws, "render", {"account": studio.acc, "run": run, "action": "build"})
    assert built["ok"], built["errors"]
    assert studio.drawn[-1]["duration_s"] == seen[0]["duration_s"]


def test_a_punch_in_stays_its_own_shot_on_the_cut_recording(studio):
    shots = [{"id": "wide", "kind": "video", "source": CLIP, "start": 0, "end": 7.4},
             {"id": "close", "kind": "video", "source": CLIP, "start": 7.4, "end": LENGTH, "in_s": 7.4, "framing": {"shape": "full", "scale": 1.15}}]
    tl = studio.film({"visuals": shots, "audio": {"voice_file": CLIP}, "tight_cut": True, "pause_max_s": 0.2})
    wide, close = tl["tracks"]["visuals"]
    assert close["framing"]["scale"] == 1.15 and wide["end"] == close["start"] == close["in_s"]
    assert in_sync(studio.home, tl) > 0.93


def test_a_matte_of_the_uncut_recording_is_left_out_and_named(studio):
    shutil.copy(studio.home.path(CLIP), studio.home.path("inbox/matte.mp4"))
    tl = studio.film({"presenter": {"source": CLIP, "matte": "inbox/matte.mp4"}, "tight_cut": True})
    assert "matte" not in tl["presenter"] and any("`inbox/matte.mp4`" in w for w in studio.warnings)
    assert studio.film({"presenter": {"source": CLIP, "matte": "inbox/matte.mp4"}})["presenter"]["matte"] == "inbox/matte.mp4"


def seconds_of(tl: dict) -> float:
    return round(tl["duration_s"], 1)


def test_trims_in_another_order_keep_their_words_and_are_cut_too(studio):
    last_first = [{"source": CLIP, "in_s": 7.0, "out_s": 9.6}, {"source": CLIP, "in_s": 2.8, "out_s": 5.6}]
    for tight in (False, True):
        tl = studio.film({"trims": last_first, "tight_cut": tight, "pause_max_s": 0.2})
        words = [w["word"] for c in tl["tracks"]["captions"] for w in c["words"]]
        assert " ".join(words) == "It gets better every time What happens when you ask for more"
        starts = [c["start"] for c in tl["tracks"]["captions"]]
        assert starts == sorted(starts) and in_sync(studio.home, tl) > 0.93
        assert seconds_of(tl) < 4.2 if tight else seconds_of(tl) == 5.4


def test_another_clip_between_the_parts_stays_whole_and_takes_no_words(studio):
    film_a_person(studio.home.path("inbox/street.mp4"), spans=[(0.0, 0.4)], length=6.0)
    tl = studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2, "trims": [
        {"source": CLIP, "in_s": 2.6, "out_s": 5.6}, {"source": "inbox/street.mp4", "in_s": 3.0, "out_s": 5.0},
        {"source": CLIP, "in_s": 6.8, "out_s": 9.8}]})
    street = [p for p in tl["recording"] if p["source"] == "inbox/street.mp4"]
    assert [(p["src_in"], p["src_out"]) for p in street] == [(3.0, 5.0)] and 5.4 < tl["duration_s"] < 6.2
    words = [w["word"] for c in tl["tracks"]["captions"] for w in c["words"]]
    assert " ".join(words) == "What happens when you ask for more It gets better every time"


def test_footage_with_music_or_titles_is_never_taken_for_a_voice(studio):
    street = [{"source": CLIP, "in_s": 0, "out_s": 4}]
    for more in ({"tight_cut": True}, {"words": spoken_words()}):
        tl = studio.film({"trims": street, **more, "audio": {"speech_file": None}})
        assert tl["tracks"]["audio"]["voice_file"] is None and seconds_of(tl) == 4.0


def test_shots_that_the_plan_cuts_by_hand_keep_their_own_sound(studio):
    shots = [{"id": "a", "kind": "video", "source": CLIP, "start": 0, "end": 1.8, "in_s": 3.2},
             {"id": "b", "kind": "video", "source": CLIP, "start": 1.8, "end": 3.4, "in_s": 7.4}]
    tl = studio.film({"presenter": {"source": CLIP}, "visuals": shots, "audio": {"native_audio": True, "speech_file": None}})
    assert tl["tracks"]["audio"]["voice_file"] is None and tl["duration_s"] == 3.4
    assert [v["id"] for v in tl["tracks"]["visuals"]] == ["a", "b"] and not any(v.get("audio_mute") for v in tl["tracks"]["visuals"])


def test_the_sound_of_a_clip_that_is_shown_and_named_as_the_voice_is_heard_once(studio):
    tl = studio.film({"visuals": [{"id": "me", "kind": "video", "source": CLIP, "start": 0, "end": LENGTH}],
                      "audio": {"voice_file": CLIP, "native_audio": True}})
    assert tl["tracks"]["visuals"][0]["audio_mute"] is True


def test_a_take_in_the_visuals_is_cut_with_the_voice_that_it_holds(studio):
    tl = studio.film({"visuals": [{"id": "take", "kind": "presenter", "source": CLIP, "start": 0, "end": LENGTH}],
                      "audio": {"voice_file": CLIP}, "tight_cut": True, "pause_max_s": 0.2})
    assert in_sync(studio.home, tl) > 0.93 and tl["duration_s"] < 4.2


def test_a_scene_that_mounts_the_recording_is_left_uncut_and_the_build_says_so(studio):
    studio.home.path("scenes").mkdir()
    studio.home.path("scenes/me.html").write_text(
        '<template><div id="root" data-composition-id="s" data-width="1080" data-height="1920"><video src="media/me.mp4"></video></div></template>')
    tl = studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "audio": {"voice_file": CLIP}, "beats": [
        {"id": "s", "device": "scene", "scene": "scenes/me.html", "media": [CLIP], "start": 0, "end": LENGTH}]})
    assert tl["duration_s"] == LENGTH and tl["tracks"]["audio"]["voice_file"] == CLIP and not tl["tracks"]["visuals"]
    assert any("in a scene" in w for w in studio.warnings)


def test_one_punch_in_of_the_recording_leaves_the_person_in_the_rest(studio):
    close = {"id": "close", "kind": "video", "source": CLIP, "start": 3.0, "end": 5.0, "in_s": 3.0, "framing": {"shape": "full", "scale": 1.15}}
    tl = studio.film({"presenter": {"source": CLIP}, "visuals": [close]})
    assert [(v["start"], v["end"]) for v in tl["tracks"]["visuals"]] == [(0.0, 3.0), (3.0, 5.0), (5.0, LENGTH)]
    assert in_sync(studio.home, tl) > 0.93


def test_a_recording_that_starts_late_starts_its_voice_there_too(studio):
    tl = studio.film({"presenter": {"source": CLIP, "offset_s": 3.0}})
    assert tl["duration_s"] == pytest.approx(LENGTH - 3.0, abs=0.05) and in_sync(studio.home, tl) > 0.93


def test_clips_of_two_sizes_make_one_film(studio):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(studio.home.path(CLIP)), "-vf", "scale=320:180", "-c:a", "copy",
                    str(studio.home.path("inbox/wide.mp4"))], check=True, capture_output=True)
    tl = studio.film({"trims": [{"source": CLIP, "in_s": 0, "out_s": 2}, {"source": "inbox/wide.mp4", "in_s": 3, "out_s": 5}]})
    made = video_engine.probe_video(studio.home.path(tl["tracks"]["visuals"][0]["source"]))
    assert (made["width"], made["height"]) == (1080, 1920) and made["duration_s"] == pytest.approx(4.0, abs=0.05)


def test_a_trimmed_file_that_was_replaced_is_a_new_film(studio):
    film_a_person(studio.home.path("inbox/b.mp4"), spans=[(0.0, 1.0)], length=3.0)
    edit = {"presenter": {"source": CLIP}, "trims": [{"source": CLIP, "in_s": 0, "out_s": 2}, {"source": "inbox/b.mp4", "in_s": 0, "out_s": 2}]}
    run = studio.plan(edit, "youtube/video-1080p")["run"]["id"]
    for made in (1, 2):
        built = tools.call(studio.ws, "render", {"account": studio.acc, "run": run, "action": "build"})
        assert built["ok"] and len(studio.drawn) == made
        film_a_person(studio.home.path("inbox/b.mp4"), spans=[(1.0, 2.0)], length=3.0)


@pytest.mark.parametrize("own", [{"presenter": {"source": CLIP, "offset_s": 2.0}}, {"audio": {"voice_file": "inbox/b.wav"}}], ids=["picture", "voice"])
def test_an_episode_whose_chapter_has_its_own_picture_or_voice_is_not_cut_as_one(own, studio):
    plan = {"edit": {"presenter": {"source": CLIP}, "tight_cut": True, "chapters": [{"id": "a"}, {"id": "b", **own}]}}
    assert recording.episode_cuts(studio.home, plan) is False
    del plan["edit"]["chapters"][1]
    assert recording.episode_cuts(studio.home, plan) is True


def test_every_word_of_a_trimmed_recording_has_its_caption(studio):
    pieces = [{"source": CLIP, "in_s": round(3.2 + i * 0.45, 2), "out_s": round(3.62 + i * 0.45, 2)} for i in range(4)]
    pieces.append({"source": CLIP, "in_s": 7.3, "out_s": 9.1})
    tl = {**studio.film({"trims": pieces}), "plan_trims": pieces}
    words = [w["word"] for c in tl["tracks"]["captions"] for w in c["words"]]
    whole = [w["word"] for w in spoken_words() if any(p["in_s"] <= w["start"] and w["end"] <= p["out_s"] for p in tl["plan_trims"])]
    left = iter(words)
    assert len(whole) >= 7 and all(any(word == said for said in left) for word in whole)   # each of them, in this order
    assert all(c["end"] > c["start"] for c in tl["tracks"]["captions"])


def test_speech_that_the_transcript_skips_stays_and_the_build_says_so(studio):
    heard = [w for w in spoken_words() if w["start"] < 7.0]   # the recogniser dropped the last sentence
    studio.home.write_json(studio.home.path("inbox/words.json"), {"words": heard})
    tl = studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2})
    assert in_sync(studio.home, tl) > 0.93 and 3.4 < tl["duration_s"] < 4.5
    (said,) = [w for w in studio.warnings if "no words" in w]
    assert "7.4-9.0 s" in said


def test_a_word_that_was_given_the_time_of_a_whole_passage_is_where_it_ends():
    words = [{"word": "Earth.", "start": 1.0, "end": 1.4}, {"word": "is", "start": 1.5, "end": 7.2}, {"word": "slow", "start": 7.2, "end": 7.9}]
    assert [(w["start"], w["end"]) for w in audio.believable(words)] == [(1.0, 1.4), (6.9, 7.2), (7.2, 7.9)]


def test_a_plan_that_cannot_be_meant_is_refused_with_what_is_true(studio):
    late = studio.plan({"trims": [{"source": CLIP, "in_s": 8.0, "out_s": 14.0}]})
    assert [(e["field"], "10.00 s" in e["rule"]) for e in late["errors"]] == [("edit.trims[0].out_s", True)]
    assert studio.plan({"trims": [{"source": CLIP, "in_s": 8.0, "out_s": 10.2}]})["ok"]   # a rounded end is the end
    as_path = studio.plan({"presenter": {"source": CLIP}, "words": "inbox/words.json"})
    assert [e["field"] for e in as_path["errors"]] == ["edit.words"] and "speech_file" in as_path["errors"][0]["fix"]


@pytest.mark.parametrize("sound, words, says", [
    (False, True, "has no sound"), (True, False, "give it a transcript"),
], ids=["no sound", "music under the voice"])
def test_the_build_says_why_nothing_was_cut(studio, sound, words, says):
    film_a_person(studio.home.path("inbox/plain.mp4"), spans=[(0.0, 5.0)], length=5.0, sound=sound)
    studio.film({"presenter": {"source": "inbox/plain.mp4"}, "visuals": [{"id": "v", "kind": "video", "source": "inbox/plain.mp4", "start": 0, "end": 5}],
                 "tight_cut": True, "audio": {"voice_file": "inbox/plain.mp4", **({} if words else {"speech_file": None})}})
    assert any("took nothing out" in w and says in w for w in studio.warnings), studio.warnings


def test_a_second_that_is_not_in_the_recording_is_named(studio):
    studio.film({"presenter": {"source": CLIP}, "tight_cut": True, "audio": {"keep_takes": [99.0]}})
    assert any("99 s" in w and "not in the recording" in w for w in studio.warnings)


def phone_clip(path: Path, *, wide: bool = False, hdr: str = "arib-std-b67") -> None:
    """What an iPhone writes: 10-bit HDR, and a tall clip lying down with a turn beside it. One grey, which is SDR white at 75% signal."""
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    f"color=c=0xBFBFBF:size=1280x720:rate=30:duration=2,format=yuv420p10le,setparams=color_primaries=bt2020:color_trc={hdr}:colorspace=bt2020nc",
                    "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=2", "-c:v", "libx264", "-preset", "ultrafast",
                    "-c:a", "aac", str(path.with_suffix(".lying.mp4"))],
                   check=True, capture_output=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", *([] if wide else ["-display_rotation:v:0", "-90"]), "-i", str(path.with_suffix(".lying.mp4")),
                    "-c", "copy", str(path)], check=True, capture_output=True)


def test_an_hdr_clip_of_a_phone_becomes_an_sdr_film_of_the_right_colour(studio):
    phone_clip(studio.home.path("inbox/iphone.mov"))
    assert footage.shown(studio.home.path("inbox/iphone.mov")) == {"width": 720, "height": 1280, "hdr": "hlg"}
    tl = studio.film({"presenter": {"source": "inbox/iphone.mov"}, "audio": {"speech_file": None}})   # nothing to cut
    made = studio.home.path(tl["tracks"]["visuals"][0]["source"])
    assert footage.shown(made) == {"width": 720, "height": 1280, "hdr": None}
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(made), "-frames:v", "1", "-vf", "scale=8:8,format=rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    assert min(raw) > 243   # 75% HLG is the white of an SDR picture; read as SDR it would be a dull 191
    episode = {"board": studio.board, "sizes": ["youtube/video-1080p"], "edit": {"presenter": {"source": "inbox/iphone.mov"}, "chapters": [{"id": "a"}]}}
    studio.home.path("runs", "r_hdr").mkdir(parents=True)
    ready, _, _ = presenter.prepare(studio.home, "r_hdr", episode, {})   # nor here
    assert footage.shown(studio.home.path(ready["edit"]["presenter"]["source"]))["hdr"] is None


def test_a_clip_larger_than_the_film_is_made_smaller_when_it_is_cut(tmp_path):
    big = tmp_path / "4k.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=2160x3840:rate=30:duration=0.5", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(big)], check=True, capture_output=True)
    audio.trim_media_segments([{"source": big, "in_s": 0, "out_s": 0.4}], tmp_path / "cut.mp4", fps=FPS, frame=(1080, 1920))
    assert (footage.shown(tmp_path / "cut.mp4")["width"], footage.shown(tmp_path / "cut.mp4")["height"]) == (1404, 2496)


@pytest.mark.parametrize("focus, aspect, box, css", [
    ([0.7, 0.4], 16 / 9, (1080, 1920), "79.26% 50%"),   # a person on the right of a wide shot, in a tall film
    ([0.05, 0.4], 16 / 9, (1080, 1920), "0.00% 50%"),    # never past the edge of the picture
    ([0.5, 0.3], 9 / 16, (1080, 768), "50% 22.00%"),     # a tall shot in the split band: the face, not the chest
    ([0.5, 0.5], 9 / 16, (1080, 1920), "50% 50.00%"),    # nothing is cut
])
def test_a_crop_keeps_the_face_in_sight(focus, aspect, box, css):
    assert footage.crop_position(focus, aspect, box) == css


def test_a_wide_recording_fills_a_wide_film_and_makes_room_for_what_is_shown_beside_it(studio):
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(studio.home.path(CLIP)), "-vf", "scale=320:180", "-c:a", "copy",
                    str(studio.home.path("inbox/wide.mp4"))], check=True, capture_output=True)
    alone = studio.film({"presenter": {"source": "inbox/wide.mp4"}}, "youtube/video-1080p")
    assert alone["presenter"]["framing"] == [{"start": 0.0, "end": LENGTH, "presenter": "full"}]
    beside = studio.film({"presenter": {"source": "inbox/wide.mp4"}, "beats": [
        {"id": "n", "device": "stat", "placement": "stage", "start": 4.5, "end": 9.0, "headline": "17"}]}, "youtube/video-1080p")
    assert beside["presenter"]["framing"] == [{"start": 0.0, "end": 4.5, "presenter": "full"}]


def sounding(length: float, *spans: tuple[float, float, float], room: float = -60.0) -> np.ndarray:
    """A track of a voice: each span is (start, end, level in dB), and the rest is the room."""
    rng = np.random.default_rng(7)
    track = rng.normal(0.0, audio.db2lin(room), int(length * audio.SR))
    for a, b, level in spans:
        i, j = int(a * audio.SR), int(b * audio.SR)
        track[i:j] += rng.normal(0.0, audio.db2lin(level), j - i)
    return track


def evenly(line: str, start: float, end: float) -> list[dict]:
    said = line.split()
    step = (end - start) / len(said)
    return [{"word": w, "start": round(start + i * step, 3), "end": round(start + (i + 1) * step, 3)} for i, w in enumerate(said)]


def stays(track: np.ndarray, words: list[dict], start: float, end: float) -> float:
    """How much of a stretch `tight_cut` keeps, in seconds."""
    return sum(max(0.0, min(end, c["src_out"]) - max(start, c["src_in"])) for c in audio.find_tight_cuts(track, words, fps=FPS))


def test_a_word_that_takes_long_to_say_keeps_its_time(tmp_path):
    long = [{"word": w, "start": 1.0, "end": 1.0 + s} for w, s in (("$1,250", 2.3), ("2024.", 1.5), ("love", 1.5))]
    assert audio.believable(long) == long
    skipped = {"word": "is", "start": 1.0, "end": 6.0}   # the recogniser gave it a sentence that it did not write down
    assert audio.believable([skipped])[0]["start"] == 5.7
    audio.write_wav(tmp_path / "early.wav", sounding(6.5, (1.0, 1.4, -20)))
    assert audio.believable([skipped], tmp_path / "early.wav")[0] == {**skipped, "end": 1.3}   # or a pause after it


def test_a_take_left_out_without_a_pause_beside_it_leaves_no_word_behind():
    words = evenly("I want to tell you one thing. I want to tell you one thing today. Listen.", 0.5, 6.0)
    track = sounding(7.0, (0.5, 6.0, -20))
    assert stays(track, words, 0.0, words[6]["end"]) < 0.05 and stays(track, words, words[7]["start"], 6.0) == pytest.approx(6.0 - words[7]["start"], abs=0.01)


def test_speech_that_nobody_wrote_down_stays(tmp_path):
    hurried = sounding(15.0, (0.2, 6.0, -20), (6.3, 12.0, -20), (12.4, 14.9, -20))   # somebody who hardly pauses
    assert stays(hurried, evenly("a b c d e f g h", 0.2, 6.0) + evenly("i j k l m n o p", 6.3, 12.0), 12.4, 14.9) == pytest.approx(2.5, abs=0.01)
    line = "We open at nine every morning."
    between = sounding(9.0, (0.5, 2.5, -20), (3.2, 5.4, -20), (6.0, 8.0, -20))   # a sentence of its own between two takes
    words = evenly(line, 0.5, 2.5) + evenly(line, 6.0, 8.0)
    assert stays(between, words, 0.5, 2.5) == 0.0 and stays(between, words, 3.2, 5.4) == pytest.approx(2.2, abs=0.01)


@pytest.mark.parametrize("room", [-85.0, -62.0])
def test_a_breath_in_a_pause_is_no_speech(room):
    spans = [(i * 1.9, i * 1.9 + 1.2, -21.0) for i in range(8)]
    track = sounding(14.6, *spans, *((b + 0.22, b + 0.47, -45.0) for _, b, _ in spans[:-1]), room=room)
    assert sum(c["frames"] for c in audio.trim_long_silences(track, fps=FPS)) / FPS < 11.5


@pytest.mark.parametrize("made", [True, False], ids=["a voice that a job made", "a voice that somebody recorded"])
def test_only_a_person_says_a_line_again(studio, made):
    line = "The price of this one is forty dollars a month."
    where = "runs/r_x/raw/voice.wav" if made else "inbox/voice.wav"
    studio.home.path(where).parent.mkdir(parents=True, exist_ok=True)
    audio.write_wav(studio.home.path(where), sounding(6.0, (0.2, 2.6, -20), (3.2, 5.6, -20)))
    studio.home.write_json(studio.home.path("inbox/words.json"), {"words": evenly(line, 0.2, 2.6) + evenly(line, 3.2, 5.6)})
    film_a_person(studio.home.path("inbox/desk.mp4"), spans=[], length=6.0, sound=False)
    tl = studio.film({"visuals": [{"id": "desk", "kind": "video", "source": "inbox/desk.mp4", "start": 0, "end": 6}], "tight_cut": True,
                      "audio": {"voice_file": where}})
    assert (tl["duration_s"] > 4.5) is made and any("Said 2 times" in w for w in studio.warnings) is not made


def test_two_passages_that_a_trim_brings_together_are_no_caption(studio):
    words = evenly("we sell coffee and tea", 0.5, 2.5) + evenly("come and see us today", 7.5, 9.5)
    studio.home.write_json(studio.home.path("inbox/words.json"), {"words": words})
    tl = studio.film({"trims": [{"source": CLIP, "in_s": 7.5, "out_s": 9.5}, {"source": CLIP, "in_s": 0.5, "out_s": 2.5}]})
    assert not [c["text"] for c in tl["tracks"]["captions"] if "today" in c["text"] and "we" in c["text"].split()]
    assert " ".join(c["text"] for c in tl["tracks"]["captions"]) == "come and see us today we sell coffee and tea"


def test_the_face_stays_in_the_crop_when_the_card_fills_the_frame(studio, monkeypatch):
    monkeypatch.setattr(footage, "where_the_face_is", lambda path: [0.5, 0.3])
    tl = studio.film({"presenter": {"source": CLIP}, "framing": [{"start": 0, "end": 5, "presenter": "full"}]}, "youtube/video-1080p")
    page = video_engine._build_hyperframes_html({**tl, "_media_root": str(studio.home.root)})
    full, card = (footage.crop_position([0.5, 0.3], W / H, box) for box in ((1920, 1080), (1920 * 0.31, 1080 * 0.81)))
    assert full != card and f'style="object-position:{full}"' in page and json.dumps({"card": card, "off": card, "full": full}) in page


def test_no_move_of_the_card_starts_when_the_film_is_over():
    spans = [{"start": 0.0, "end": 3.0, "presenter": "full"}, {"start": 7.5, "end": 15.0, "presenter": "full"}]
    assert [m["at"] for m in video_engine._card_moves(spans, 7.5)[1]] == [3.0]


def test_an_hdr_cutaway_is_cropped_by_the_page_and_not_before(studio):
    phone_clip(studio.home.path("inbox/desk.mov"), wide=True)
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": FPS}, "tracks": {"visuals": [
        {"id": "desk", "kind": "video", "source": "inbox/desk.mov", "start": 0.0, "end": 2.0, "framing": {"shape": "split"}}]}}
    ready = video_build._prepare_retimed_visuals(studio.home, tl, {}, studio.home.path("prep"), [])
    clip = footage.shown(studio.home.path(ready["tracks"]["visuals"][0]["source"]))
    assert clip["hdr"] is None and clip["width"] / clip["height"] == pytest.approx(16 / 9, abs=0.01)


def test_the_colour_table_may_lie_in_any_folder(tmp_path, monkeypatch):
    phone_clip(tmp_path / "a.mov")
    for name in ("o'brien", "a,b;[c]", "c:d"):
        (tmp_path / name).mkdir()
        monkeypatch.setattr(footage.tempfile, "tempdir", str(tmp_path / name))
        audio.trim_media_segments([{"source": tmp_path / "a.mov", "in_s": 0, "out_s": 0.1}], tmp_path / "cut.mp4", fps=FPS)
        assert footage.shown(tmp_path / "cut.mp4")["hdr"] is None
