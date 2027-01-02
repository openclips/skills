"""An effect placed by its hit lands on the picture, whatever lead-in its file has."""
from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np
import pytest

from adapters import audio
from core import data, frames, timeline, video_build
from core.answer import Refused
from tests.test_v2_timeline import _setup_forked_account

SR = audio.SR


def _wav(path: Path, samples: np.ndarray) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return path


def _tone(seconds: float, level) -> np.ndarray:
    t = np.arange(int(seconds * SR)) / SR
    return np.sin(2 * np.pi * 440 * t) * level(t)


@pytest.fixture
def account(tmp_path):
    ws, account, board = _setup_forked_account(tmp_path, "creator-talking-reel")
    return ws, account, {
        "version": 1, "kind": "video", "format": "reel", "board": board, "sizes": ["instagram/reel"], "beats": [],
        "items": [{"id": f"clip-{n}", "job": "video", "shape": "9:16", "seconds": 6, "framing": "full",
                   "shots": [{"seconds": 6, "seen": "a shop counter", "camera": "static"}]} for n in (1, 2)]}


def _compile(account, sfx: list[dict]) -> list[dict]:
    ws, record, plan = account
    plan = {**plan, "audio": {"sfx": sfx}}
    made = timeline.compile_timeline(ws, "r_hits00001", plan=plan, manifest_rows={}, account=record,
                                     size_record=frames.size("instagram/reel"))
    return made["tracks"]["audio"]["sfx"]


def test_hit_point_reads_a_late_blow_a_run_and_a_rise(tmp_path):
    late = _wav(tmp_path / "late.wav", _tone(1.0, lambda t: np.where(t < .4, .02, .8 * np.exp(-8 * np.maximum(0, t - .4)))))
    run = _wav(tmp_path / "run.wav", _tone(1.0, lambda t: np.where((t > .1) & (t < .15), .2, np.where((t > .7) & (t < .75), .8, 0))))
    rise = _wav(tmp_path / "rise.wav", _tone(1.0, lambda t: np.where(t < .8, t, 0)))

    assert audio.hit_point(late) == pytest.approx(.4, abs=.02)
    assert audio.hit_point(run) == pytest.approx(.7, abs=.02)
    assert audio.hit_point(run, "first") == pytest.approx(.1, abs=.02)
    assert audio.hit_point(rise, "end") == pytest.approx(.8, abs=.02)
    assert audio.hit_point(_wav(tmp_path / "none.wav", np.zeros(SR))) is None


def test_the_catalog_says_where_every_kit_sound_hits():
    entries = json.loads((data.sounds_dir() / "CATALOG.json").read_text())["sounds"]
    assert {e["name"] for e in entries} == set(data.sounds())
    for entry in entries:
        assert entry["lands"] in audio.HIT_LANDS, entry["name"]
        measured = audio.hit_point(data.sound(entry["name"]), entry["lands"])
        assert entry["hit_s"] == pytest.approx(measured, abs=.006), entry["name"]
        assert entry["hit_s"] < entry["duration_s"]


def test_a_kit_sound_starts_early_by_its_lead_in(account):
    pop, riser, tap = _compile(account, [
        {"kind": "data-pop-1", "hit_at": 2.0}, {"kind": "riser", "hit_at": 6.0}, {"kind": "tap-1", "at": 8.0}])
    assert (pop["at"], pop["hit_at"], pop["hit_s"]) == (1.83, 2.0, .17)
    assert riser["at"] == round(6.0 - riser["hit_s"], 3)
    assert tap["at"] == 8.0 and "hit_at" not in tap


def test_a_lead_in_longer_than_the_film_before_it_loses_its_head(account):
    [riser] = _compile(account, [{"kind": "riser", "hit_at": 0.5}])
    assert riser["at"] == 0.0
    assert riser["from_s"] == round(riser["hit_s"] - .5, 3)


def test_a_workspace_sound_is_measured_unless_the_cue_says_where_it_hits(account):
    ws = account[0]
    ws.path("inbox").mkdir(parents=True, exist_ok=True)
    _wav(ws.path("inbox/thud.wav"), _tone(1.0, lambda t: np.where(t < .3, .01, .8)))
    measured, given, plain = _compile(account, [
        {"file": "inbox/thud.wav", "hit_at": 3.0}, {"file": "inbox/thud.wav", "hit_at": 5.0, "hit_s": .5},
        {"file": "inbox/thud.wav", "at": 7.0}])
    assert measured["at"] == pytest.approx(2.7, abs=.02)
    assert given["at"] == 4.5
    assert plain["at"] == 7.0


@pytest.mark.parametrize(("cue", "said"), [
    ({"kind": "tap-1", "at": 1.0, "hit_at": 1.0}, "placed once"),
    ({"kind": "tap-1", "at": 1.0, "hit_s": .1}, "only a hit"),
    ({"kind": "riser", "hit_at": 4.0, "max_duration_s": .5}, "before the hit"),
    ({"kind": "data-pop-1", "hit_at": 4.0, "end_s": 3.9}, "after it starts"),
])
def test_a_cue_that_cannot_hit_is_refused(account, cue, said):
    with pytest.raises(Refused) as refused:
        _compile(account, [cue])
    assert said in refused.value.errors[0]["rule"] + refused.value.errors[0].get("fix", "")


def test_a_hit_after_the_end_of_the_sound_is_refused(account):
    ws = account[0]
    ws.path("inbox").mkdir(parents=True, exist_ok=True)
    _wav(ws.path("inbox/thud.wav"), _tone(1.0, lambda t: np.where(t < .3, .01, .8)))
    with pytest.raises(Refused) as refused:
        _compile(account, [{"file": "inbox/thud.wav", "hit_at": 5.0, "hit_s": 1.4}])
    assert refused.value.errors[0]["field"] == "audio.sfx[0].hit_s" and "1.000 s" in refused.value.errors[0]["rule"]


def test_a_hit_keeps_its_picture_when_the_film_is_cut_or_joined():
    cue = {"kind": "riser", **timeline.start_for_hit(.5, 1.14)}
    assert cue["from_s"] == .64
    later = timeline.moved_sfx(cue, lambda t: t + 10)
    assert (later["at"], later["hit_at"]) == (9.36, 10.5) and "from_s" not in later
    assert timeline.moved_sfx({"kind": "tap", "at": 1.0}, lambda t: t + 10) == {"kind": "tap", "at": 11.0}


def test_the_mix_holds_the_hit_where_the_picture_lands(account, tmp_path):
    """The whole way: a plan, the compiled timeline and the mixed sound. The master evens out the
    levels, so the sound is found in the mix by its shape, 60 ms from the hit on."""
    ws = account[0]
    for name, hit in (("data-pop-1", 2.0), ("trapdoor-1", 3.0), ("data-pop-1", .05)):
        [cue] = _compile(account, [{"kind": name, "hit_at": hit}])
        mix, _, _ = video_build._prepare_audio_mix(ws, "r_hits00001", "hits", {"sfx": [cue]}, duration_s=5.0, work_dir=tmp_path)
        heard = audio.read_pcm(ws.path(mix), channels=1)[0]
        take = audio.read_pcm(data.sound(name), channels=1)[0]
        blow = take[int(cue["hit_s"] * SR):][:int(.06 * SR)]
        found = int(np.argmax(np.abs(np.correlate(heard, blow, "valid")))) / SR
        assert found == pytest.approx(hit, abs=.005), name


def test_plan_check_refuses_a_kit_sound_that_ends_before_its_hit():
    cue = {"kind": "riser", "hit_at": 3.0, "max_duration_s": .5}        # it hits 1.14 s into its file
    assert "hit" in str(timeline.validate_sfx_entries([cue], sfx_policy="kit_allowed"))
    assert not timeline.validate_sfx_entries([{**cue, "max_duration_s": 1.5}], sfx_policy="kit_allowed")
    assert timeline.validate_sfx_entries([{"file": "a.wav", "hit_at": 3.0, "hit_s": .6, "duration_s": .5}], sfx_policy="kit_allowed")


def test_one_file_is_measured_once(account, monkeypatch):
    ws = account[0]
    ws.path("inbox").mkdir(parents=True, exist_ok=True)
    sound = _wav(ws.path("inbox") / "knock.wav", _tone(1.0, lambda t: np.where(t < .4, .02, .8)))
    read, real = [], audio.read_pcm
    monkeypatch.setattr(audio, "read_pcm", lambda path, **more: read.append(path) or real(path, **more))
    cues = [{"file": "inbox/knock.wav", "hit_at": at} for at in (2.0, 3.0, 4.0)]
    first = _compile(account, cues)
    assert _compile(account, cues) == first and len(read) == 1
    _wav(sound, _tone(1.0, lambda t: np.where(t < .7, .02, .8)))         # another sound under the same name
    assert _compile(account, cues)[0]["hit_s"] == pytest.approx(.7, abs=.02)
