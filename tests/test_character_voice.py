"""One voice for one character: the Voice Sample that a Cast member owns, the check of the voice where takes meet, and
the words that do not fit a clip. The voices here are made of numbers, and nothing is paid."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import wave

import numpy as np
import pytest

from adapters import voice_measure
from adapters.providers import openclips_api
from core import data, files, plans, speech_time, tools, video_verify, voices, workspace
from tests import corekit
from tests.test_realistic_avatar_engine import _approve_cast_asset

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
RATE = 48_000
VOWELS = ((730, 1090, 2440), (270, 2290, 3010), (570, 840, 2410), (530, 1840, 2480), (300, 870, 2240))   # where a throat rings


def _talk(seconds: float, hz: float, seed: int = 1, throat: float = 1.0, room: float = 0.0) -> np.ndarray:
    """Somebody who talks nonsense: syllables on moving notes, with a breath now and then. `throat` makes another person of it."""
    rng, out = np.random.default_rng(seed), []
    while sum(map(len, out)) < seconds * RATE:
        rise = rng.uniform(-2.5, 2.5)
        for _ in range(rng.integers(4, 9)):
            n = int(rng.uniform(0.14, 0.24) * RATE)
            note = hz * 2 ** ((rise + np.linspace(rng.uniform(-1, 1), rng.uniform(-1, 1), n)) / 12)
            phase, rings, sound = 2 * np.pi * np.cumsum(note) / RATE, VOWELS[rng.integers(5)], np.zeros(n)
            for k in range(1, 40):
                at = k * note.mean()
                sound += np.sin(k * phase) * sum(1 / (1 + ((at - f * throat) / (90 + 0.05 * f)) ** 2) / (i + 1) for i, f in enumerate(rings))
            out.append(sound * np.hanning(n) ** 0.5)
        out.append(np.zeros(int(rng.uniform(0.15, 0.4) * RATE)))
    talk = np.concatenate(out)[:int(seconds * RATE)]
    return 0.25 * talk / np.abs(talk).max() + room * rng.normal(size=int(seconds * RATE))


def _wav(sound: np.ndarray) -> bytes:
    held = io.BytesIO()
    with wave.open(held, "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
    return held.getvalue()


class Desk:
    """An Account with a Board and an invented woman on it, Mira, whose portrait is approved."""

    def __init__(self, folder):
        self.top = corekit.stage(folder / "ws")
        self.account = tools.call(self.top, "account", {"action": "create", "name": "Kiosk", "language": "en"})["account"]
        self.board = tools.call(self.top, "style", {"action": "fork", "account": self.account, "pack": "plain"})["board"]["id"]
        self.ws = self.top.for_account(self.account)
        _approve_cast_asset(self.ws, self.board, "mira", kind="presenter-portrait", name="Mira")

    def cast(self, /, **args) -> dict:
        return tools.call(self.top, "cast", {"account": self.account, "board": self.board, **args})

    def keep(self, voice, asset="mira", **args) -> dict:
        return self.cast(action="keep", asset=asset, payload={"voice": voice}, **args)

    def run(self, items: list[dict], sounds: dict[str, np.ndarray], run_id: str = "r_00000001", edit: dict | None = None, used: dict | None = None,
            reused: dict | None = None, sent: dict | None = None) -> str:
        """A run whose items are made, each with the sound that it is given. `used` names the takes that went into a take,
        `reused` the run from which one was taken, and `sent` the request that a job keeps of a take."""
        plan = self.plan(items, edit)
        checked = {one["item"]: one["digest"] for one in plans.check(self.ws, plan)["paid"]}
        rows = []
        for item in items:
            path = self.ws.write(self.ws.path("runs", run_id, "raw", f"{item['id']}-r1-a.wav"), _wav(sounds[item["id"]]))
            old = (reused or {}).get(item["id"])
            rows.append({"id": f"{item['id']}-r1-a", "item": item["id"], "job": item["job"], "source": "reused" if old else "generated", "file": f"raw/{path.name}",
                         "sha256": files.sha256(path), "bytes": path.stat().st_size, "width": None, "height": None, "seconds": len(sounds[item["id"]]) / RATE,
                         "model": "openclips-voice", "usd": 0.01, "record": f"jobs/j_{item['id']}.json",
                         **({"reused_from": {"run": old, "row": f"{item['id']}-r1-a", "sha256": files.sha256(path)}} if old else {}),
                         "from": {"item": checked.get(item["id"]) or files.digest(item), "style": "s1", "assets": {name: "seen" for name in item.get("assets") or ()},
                                  "rows": [f"{name}-r1-a" for name in (used or {}).get(item["id"], ())]}, "at": workspace.now()})
        for name, request in (sent or {}).items():
            self.ws.write_json(self.ws.path("runs", run_id, "jobs", f"j_{name}.json"), {"request": request})
        files.save_plan(self.ws, run_id, plan)
        files.save_manifest(self.ws, run_id, {"version": files.MANIFEST_VERSION, "rows": rows})
        files.save_run(self.ws, {"version": files.RUN_VERSION, "id": run_id, "takes": [], "picks": {}, "by": "tester", "at": workspace.now(),
                                 "estimate": {"digest": "0123456789abcdef", "plan": "b" * 64, "board": {}, "total_usd": 0.1, "to_pay_usd": 0.0, "rows": [], "leaves": []}})
        return run_id

    def plan(self, items: list[dict], edit: dict | None = None) -> dict:
        return {"version": 1, "kind": "video", "format": "short-edit", "board": self.board, "sizes": ["instagram/reel"], "language": "en", "items": items,
                "edit": edit or {"audio": {"native_audio": {"enabled": True}}}}

    def check(self, *items: dict) -> dict:
        return tools.call(self.top, "plan", {"action": "check", "account": self.account, "plan": self.plan(list(items)), "dry_run": True})


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


def _clip(**more) -> dict:
    return {"id": "hook", "job": "video", "model": "openclips-muse-video-2", "seconds": 5, "resolution": "720p", "shape": "9:16", "language": "en",
            "says": "I found the one coffee that I make every single day.", "shots": [{"seconds": 5, "seen": "Mira looks at the lens in her kitchen."}],
            "assets": ["mira"], "speakers": ["mira"], **more}


LINE = {"id": "line", "job": "voice", "voice_id": "Jessica", "text": "Hi, I am Mira, and I make coffee."}


# --- the measure ------------------------------------------------------------------------------------

def _heard(tmp_path, sound: np.ndarray, spans=None):
    (tmp_path / "heard.wav").write_bytes(_wav(sound))
    return voice_measure.hear(voice_measure.track(tmp_path / "heard.wav"), spans)


def test_one_voice_stays_one_voice_and_another_pitch_or_throat_does_not(tmp_path):
    she = _heard(tmp_path, _talk(12, 200, seed=1))
    assert 185 < she["pitch_hz"] < 215 and she["voiced_s"] > 5
    same = voice_measure.compare(she, _heard(tmp_path, _talk(12, 200, seed=2)))
    assert not same["differs"] and same["limit"] >= 1.0
    higher = _heard(tmp_path, _talk(12, 200 * 2 ** (4 / 12), seed=3))
    found = voice_measure.compare(she, higher)
    assert found["higher"] and 3 < found["semitones"] < 5 and "semitones higher" in voice_measure.said(she, higher, found)
    other = voice_measure.compare(she, _heard(tmp_path, _talk(12, 200, seed=4, throat=1.3)))
    assert other["differs"] and other["other_tone"]


def test_too_little_speech_silence_and_a_steady_tone_are_not_judged(tmp_path):
    she = _heard(tmp_path, _talk(12, 200))
    assert voice_measure.compare(she, _heard(tmp_path, _talk(1.5, 300))) is None
    assert _heard(tmp_path, np.zeros(RATE * 5)) is None
    tone = 0.2 * np.sin(2 * np.pi * 220 * np.arange(RATE * 5) / RATE)
    (tmp_path / "tone.wav").write_bytes(_wav(tone))
    assert "steady note" in voice_measure.speech(voice_measure.track(tmp_path / "tone.wav"))
    (tmp_path / "text.wav").write_bytes(b"no sound at all")
    assert voice_measure.track(tmp_path / "text.wav") is None and voice_measure.hear(None) is None


# --- keeping a Voice Sample ----------------------------------------------------------------------------

def test_a_line_that_a_run_read_becomes_the_voice_of_an_invented_character(desk):
    assert desk.check(LINE)["ok"], "a plan may hold one voice item alone"
    run = desk.run([LINE], {"line": _talk(4, 210)})
    kept = desk.keep({"run": run, "item": "line"})
    assert kept["ok"], kept["errors"]
    voice = kept["voice"]
    assert voice["voice_id"] == "Jessica" and voice["model"] == "openclips-voice" and voice["source"] == f"run: {run}/line" and not kept["warnings"]
    assert 195 < voice["pitch_hz"] < 225 and voice["seconds"] == 4.0
    assert all(desk.ws.path(file).is_file() for file in kept["files"])
    assert kept["next"]["tool"] == "plan" and "speakers" in kept["next"]["why"] and "openclips-muse-video-2" in kept["next"]["why"]
    (shown,) = [one for one in desk.cast(action="list", payload={"source": "local"})["local"][0]["assets"] if one["id"] == "mira"]
    assert shown["voice"]["voice_id"] == "Jessica" and shown["state"] == "approved", "a voice changes nothing that a person approved"
    again = desk.keep({"run": desk.run([LINE], {"line": _talk(4, 180, seed=9)}), "item": "line"})
    assert "had another voice until now" in again["warnings"][0]


def test_a_changed_plan_does_not_lend_its_voice_to_an_older_take(desk):
    run = desk.run([LINE], {"line": _talk(4, 210)})
    files.save_plan(desk.ws, run, desk.plan([{**LINE, "voice_id": "Brian"}]))
    kept = desk.keep({"run": run, "item": "line"}, real=False, rights="mine")
    assert "voice_id" not in kept["voice"] and "names no voice for a voice-over" in kept["warnings"][0]
    assert desk.check({"id": "vo", "job": "voice", "speaker": "mira", "text": "Hello."})["errors"][0]["field"] == "items[0].voice_id", "and no other voice steps in"


@pytest.mark.parametrize("sound, args, words", [
    (_talk(16, 200), {}, "2 to 15 seconds"),
    (_talk(1.2, 200), {}, "2 to 15 seconds"),
    (np.zeros(RATE * 5), {}, "somebody speaks"),
    (0.2 * np.sin(2 * np.pi * 220 * np.arange(RATE * 5) / RATE), {}, "somebody speaks"),
], ids=["too long", "too short", "silence", "a tone"])
def test_a_sample_that_is_no_short_piece_of_speech_is_refused(desk, sound, args, words):
    desk.ws.write(desk.ws.path("inbox", "memo.wav"), _wav(sound))
    said = desk.keep({"file": "inbox/memo.wav", **args}, real=False, rights="mine")
    assert not said["ok"] and words in said["errors"][0]["rule"]
    assert files.voice(desk.ws, desk.board, "mira") is None and not list(desk.ws.path("boards", desk.board, "assets", "mira").glob("voice*"))


def test_a_part_is_cut_out_of_a_longer_recording(desk):
    desk.ws.write(desk.ws.path("inbox", "memo.wav"), _wav(np.concatenate([_talk(10, 120), _talk(10, 220)])))
    kept = desk.keep({"file": "inbox/memo.wav", "start_s": 11, "end_s": 18}, real=False, rights="mine")
    assert kept["ok"] and kept["voice"]["seconds"] == 7.0 and kept["voice"]["pitch_hz"] > 190
    assert "names no voice for a voice-over" in kept["warnings"][0]


def test_a_recording_from_outside_says_whose_voice_it_is(desk):
    desk.ws.write(desk.ws.path("inbox", "memo.wav"), _wav(_talk(5, 200)))
    for args in ({}, {"rights": "mine"}, {"real": False}, {"real": False, "rights": "reference"}):
        (no,) = desk.keep({"file": "inbox/memo.wav"}, **args)["errors"]
        assert no["class"] == "rights" and "whose voice" in no["rule"]
    desk.ws.write(desk.ws.path("boards", desk.board, "study.wav"), _wav(_talk(5, 200)))
    (no,) = desk.keep({"file": f"boards/{desk.board}/study.wav"}, real=False, rights="mine")["errors"]
    assert "somebody else's voice" in no["rule"]
    for voice in ({}, {"run": "r_00000001"}, {"file": "a.wav", "run": "r_00000001", "item": "line"}, {"file": "a.wav", "loud": 1}, {"file": "a.wav", "start_s": "2"}, 7):
        assert desk.keep(voice)["errors"][0]["field"] == "payload.voice"
    assert desk.keep({"file": "inbox/memo.wav"}, asset="nobody")["errors"][0]["class"] == "reference"
    assert desk.keep({"run": "r_0000000f", "item": "line"})["errors"][0]["field"] == "payload.voice.run"


def test_a_kept_photo_says_whether_it_shows_a_real_person(desk):
    corekit.put(desk.ws.path("inbox"), "ruth.png", corekit.png((90, 90, 90), 64))
    assert desk.cast(action="keep", asset="ruth", file="inbox/ruth.png", name="Ruth", what="an invented potter", rights="mine")["ok"]
    line = {"run": desk.run([LINE], {"line": _talk(4, 190)}), "item": "line"}
    assert "whether it shows a real person" in desk.keep(line, asset="ruth")["errors"][0]["rule"]
    assert desk.keep(line, asset="ruth", real=False)["ok"]


def _real(desk, who: str = "theo") -> None:
    """A real person on the same Board."""
    _approve_cast_asset(desk.ws, desk.board, who, kind="presenter-portrait", name=who.title())
    path = files.asset_file(desk.ws, desk.board, who)
    desk.ws.write_json(path, {**desk.ws.read_json(path), "real": True, "person": who})


def _consent(desk, *covers: str, who: str = "theo") -> None:
    assert desk.cast(action="consent", person=who, name=who.title(), statement="Yes, use me.", self=True, adult=True, covers=list(covers))["ok"]


def _change_consent(desk, **changed) -> None:
    """The record of Theo as somebody changed it since, such as with the day on which he withdrew it."""
    path = files.person_file(desk.ws, "theo")
    path.write_text(json.dumps({**json.loads(path.read_text()), **changed}))


def test_the_voice_of_a_real_person_needs_consent_that_covers_it(desk):
    _real(desk)
    desk.ws.write(desk.ws.path("inbox", "memo.wav"), _wav(_talk(5, 120)))
    assert "record of consent" in desk.keep({"file": "inbox/memo.wav"}, asset="theo", rights="mine")["errors"][0]["rule"]
    _consent(desk, "face")
    assert desk.keep({"file": "inbox/memo.wav"}, asset="theo", rights="mine")["errors"][0]["rule"] == "the consent covers the voice"
    assert "`real" not in json.dumps(desk.keep({"file": "inbox/memo.wav"}, asset="theo", real=False, rights="mine")["errors"]), "nobody can call him invented"
    _consent(desk, "face", "voice")
    kept = desk.keep({"file": "inbox/memo.wav", "voice_id": "288"}, asset="theo", rights="mine")
    assert kept["ok"], kept["errors"]
    assert kept["voice"]["person"] == "theo" and kept["voice"]["voice_id"] == "288"


# --- the clip that speaks in it ---------------------------------------------------------------------------

def _asks_whose(said: dict) -> bool:
    return not said["ok"] and said["errors"][0]["class"] == "rights" and "whose voice" in said["errors"][0]["rule"]


def _stands_for(desk, run: str, item: str) -> None:
    """A recording of which nobody here knows whose voice it is: it needs a person with Consent, or the word that it is nobody's."""
    voice = {"run": run, "item": item}
    for args in ({}, {"real": False}, {"rights": "mine"}):
        assert _asks_whose(desk.keep(voice, **args)), args
    assert "record of consent" in desk.keep(voice, person="theo")["errors"][0]["rule"]
    assert files.voice(desk.ws, desk.board, "mira") is None
    kept = desk.keep(voice, real=False, rights="mine")
    assert kept["ok"] and kept["voice"]["rights"] == "mine" and "person" not in kept["voice"]


def test_an_invented_character_does_not_borrow_a_real_voice_in_silence(desk):
    _real(desk)
    clip = {key: value for key, value in _clip(assets=["theo"]).items() if key != "speakers"}
    read = {**LINE, "person": "theo"}
    for item in (clip, read):
        run = desk.run([item], {item["id"]: _talk(4, 120)})
        assert "record of consent" in desk.keep({"run": run, "item": item["id"]})["errors"][0]["rule"]
    assert "record of consent" in desk.keep({"run": run, "item": "line"}, real=False, rights="mine")["errors"][0]["rule"], "nobody can call him nobody"
    _consent(desk, "face", "voice")
    assert desk.keep({"run": run, "item": "line"})["voice"]["person"] == "theo"
    assert desk.keep({"run": desk.run([{"id": "bed", "job": "music", "prompt": "Calm piano.", "seconds": 5}], {"bed": _talk(5, 120)}), "item": "bed"})["errors"][0]["field"] == "payload.voice.item"


@pytest.mark.parametrize("take", [
    {"id": "host", "job": "presenter", "asset": "mira", "audio_source": "inbox/ceo.wav"},
    {key: value for key, value in _clip(id="host", audio_source="inbox/ceo.wav").items() if key != "speakers"},
], ids=["a presenter", "a clip"])
def test_a_take_that_followed_a_recording_is_that_recording(desk, take):
    desk.ws.write(desk.ws.path("inbox", "ceo.wav"), _wav(_talk(4, 120)))
    run = desk.run([take], {"host": _talk(4, 120)})
    assert "a recording" in desk.keep({"run": run, "item": "host"})["errors"][0]["fix"].split(".")[0], "it says why it asks"
    _stands_for(desk, run, "host")


@pytest.mark.parametrize("more", [{"motion_guide": {"source": "inbox/ceo.mp4"}}, {"element_refs": ["element:42"]}], ids=["a filmed person", "a Library character"])
def test_a_clip_made_from_something_that_can_speak_is_asked_about(desk, more):
    desk.ws.write(desk.ws.path("inbox", "ceo.mp4"), corekit.mp4(5))
    clip = {key: value for key, value in _clip(model="openclips-video", **more).items() if key != "speakers"}
    _stands_for(desk, desk.run([clip], {"hook": _talk(4, 120)}), "hook")


def test_a_presenter_speaks_in_the_voice_that_drives_it_and_not_in_that_of_the_picture(desk):
    read, host = {**LINE, "person": "theo", "voice_id": "288"}, {"id": "host", "job": "presenter", "asset": "mira", "audio_ref": "line"}
    run = desk.run([read, host], {"line": _talk(4, 120), "host": _talk(4, 120)}, used={"host": ["line"]})
    assert "record of consent" in desk.keep({"run": run, "item": "host"})["errors"][0]["rule"]
    _consent(desk, "face", "voice")
    assert desk.keep({"run": run, "item": "host"})["voice"]["person"] == "theo"
    files.save_plan(desk.ws, run, desk.plan([LINE, host]))   # another voice reads now, and the presenter's own item is as it was
    assert _asks_whose(desk.keep({"run": run, "item": "host"}))
    made_up = desk.run([LINE, host], {"line": _talk(4, 210), "host": _talk(4, 210)}, used={"host": ["line"]})
    assert desk.keep({"run": made_up, "item": "host"})["ok"], "a voice that the model has ready asks nothing"


def test_a_take_whose_plan_does_not_tell_its_voice_any_more_is_asked_about(desk):
    read = {**LINE, "person": "theo", "voice_id": "288"}
    for now in ([{"id": "other", "job": "voice", "text": "Hello."}], [{**LINE, "voice_id": "288"}], [LINE]):   # gone, without its person, with another voice
        run = desk.run([read], {"line": _talk(4, 120)})
        files.save_plan(desk.ws, run, desk.plan(now))
        files.voice_record(desk.ws, desk.board, "mira").unlink(missing_ok=True)
        _stands_for(desk, run, "line")
    _consent(desk, "face", "voice")
    assert desk.keep({"run": run, "item": "line"}, person="theo")["voice"]["person"] == "theo"


def test_the_request_that_was_sent_says_which_voice_read_a_take(desk):
    """The plan of a run goes on, and the line is often gone from it. The job keeps what was sent, so nobody is asked again."""
    film = desk.plan([{"id": "other", "job": "voice", "text": "Hello."}])
    for request, voice in (({"params": {"voiceName": "Jessica"}}, "Jessica"), ({"voice_id": "Leda"}, "Leda")):
        run = desk.run([LINE], {"line": _talk(4, 210)}, sent={"line": request})
        files.save_plan(desk.ws, run, film)
        kept = desk.keep({"run": run, "item": "line"})
        assert kept["ok"] and kept["voice"]["voice_id"] == voice
    for request in ({"params": {"voiceId": "288"}}, {"voice_ref": {"id": "288"}, "params": {}}, {"params": {"voiceName": "Jessica", "clone": True}}, {"params": {}}):
        run = desk.run([LINE], {"line": _talk(4, 210)}, sent={"line": request})
        files.save_plan(desk.ws, run, film)
        assert _asks_whose(desk.keep({"run": run, "item": "line"})), request


def test_a_presenter_that_was_filmed_after_a_clip_still_speaks_its_recording(desk):
    desk.ws.write(desk.ws.path("inbox", "ceo.wav"), _wav(_talk(4, 120)))
    clip = {key: value for key, value in _clip().items() if key != "speakers"}
    host = {"id": "host", "job": "presenter", "asset": "mira", "audio_source": "inbox/ceo.wav", "reference_video": "hook"}
    run = desk.run([clip, host], {"hook": _talk(4, 210), "host": _talk(4, 120)}, used={"host": ["hook"]})
    assert _asks_whose(desk.keep({"run": run, "item": "host"}))
    files.save_plan(desk.ws, run, desk.plan([clip, {**{k: v for k, v in host.items() if k != "audio_source"}, "audio_ref": "hook"}]))
    assert _asks_whose(desk.keep({"run": run, "item": "host"})), "the clip among its takes is not proof that it is its voice"


def test_a_voice_that_no_model_has_ready_may_be_somebodys(desk):
    assert all(voices._ready(one) for one in ("jessica", "Eric", "cjVigY5qzO86Huf0OWal", "ktkP7Nsj67dw2zcplQYt")), "also one that its maker replaced"
    _stands_for(desk, desk.run([{**LINE, "voice_id": "288"}], {"line": _talk(4, 120)}), "line")
    run = desk.run([LINE], {"line": _talk(4, 210)})
    assert _asks_whose(desk.keep({"run": run, "item": "line", "voice_id": "288"})) and desk.keep({"run": run, "item": "line", "voice_id": "Laura"})["ok"]
    kept = desk.keep({"run": run, "item": "line", "voice_id": "288"}, real=False, rights="licensed")
    assert kept["ok"] and desk.keep({"run": desk.run([{**LINE, "voice_id": "288"}], {"line": _talk(4, 210)}), "item": "line"})["ok"], "it was said once, for this voice"


def test_a_take_that_was_reused_is_followed_to_the_run_that_made_it(desk):
    first = desk.run([{**LINE, "person": "theo", "voice_id": "288"}], {"line": _talk(4, 120)})
    again = {**LINE, "reuse_from": {"run": first, "item": "line"}}
    run = desk.run([again], {"line": _talk(4, 120)}, run_id="r_00000002", reused={"line": first})
    assert "record of consent" in desk.keep({"run": run, "item": "line"})["errors"][0]["rule"]
    shutil.rmtree(desk.ws.path("runs", first))
    assert _asks_whose(desk.keep({"run": run, "item": "line"}))
    ready = desk.run([LINE], {"line": _talk(4, 210)}, run_id="r_00000003")
    run = desk.run([{"id": "line", "job": "voice", "text": LINE["text"], "reuse_from": {"run": ready, "item": "line"}}], {"line": _talk(4, 210)}, run_id="r_00000004", reused={"line": ready})
    assert desk.keep({"run": run, "item": "line"})["voice"]["voice_id"] == "Jessica", "and so is the voice that read it"


def test_every_real_speaker_of_a_clip_counts(desk):
    _real(desk)
    _real(desk, "ana")
    for who in ("theo", "ana"):
        desk.ws.write(desk.ws.path("inbox", f"{who}.wav"), _wav(_talk(5, 120)))
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 210)}), "item": "line"})
    _consent(desk, "face", "voice")
    assert desk.keep({"file": "inbox/theo.wav", "voice_id": "288"}, asset="theo", rights="mine")["ok"]
    two = {key: value for key, value in _clip(speakers=["mira", "theo"], says="Mira: Is it good? Theo: It is the best.").items() if key != "assets"}
    run = desk.run([two], {"hook": _talk(5, 120)}, run_id="r_00000002")
    _change_consent(desk, withdrawn="2026-12-29")
    assert desk.keep({"run": run, "item": "hook"})["errors"][0]["rule"] == "the consent is not withdrawn"
    _consent(desk, "face", "voice")
    assert desk.keep({"run": run, "item": "hook"})["voice"]["person"] == "theo"
    _consent(desk, "face", "voice", who="ana")
    assert desk.keep({"file": "inbox/ana.wav", "voice_id": "289"}, asset="ana", rights="mine")["ok"]
    both = {**two, "speakers": ["ana", "theo"]}
    run = desk.run([both], {"hook": _talk(5, 120)}, run_id="r_00000003")
    for args in ({}, {"person": "theo"}):
        assert "one real person" in desk.keep({"run": run, "item": "hook"}, **args)["errors"][0]["rule"]
    assert "one real person" in desk.keep({"run": run, "item": "hook"}, asset="ana")["errors"][0]["rule"]


def test_the_voice_of_one_real_person_is_not_kept_under_the_name_of_another(desk):
    _real(desk)
    _real(desk, "ana")
    _consent(desk, "face", "voice", who="ana")
    run = desk.run([{**LINE, "person": "theo", "voice_id": "288"}], {"line": _talk(4, 120)})
    for args in ({"asset": "ana"}, {"person": "ana"}):
        (no,) = desk.keep({"run": run, "item": "line"}, **args)["errors"]
        assert no["class"] == "rights" and no["got"] == ["theo"] and "`ana`" in no["fix"], "his voice needs his Consent, and hers does not cover it"
    _consent(desk, "face", "voice")
    assert not desk.keep({"run": run, "item": "line"}, asset="ana")["ok"], "with his Consent too it is still not her voice"


def test_a_file_that_another_place_answers_for_is_not_a_recording_of_ones_own(desk):
    other = tools.call(desk.top, "account", {"action": "create", "name": "Rival", "language": "en"})["account"]
    theirs = desk.top.for_account(other)
    study = theirs.write(theirs.path("boards", "b_00000001", "references", "study.wav"), _wav(_talk(5, 200)))
    inbox = theirs.write(theirs.path("inbox", "memo.wav"), _wav(_talk(5, 200)))
    loud = str(study).replace("/accounts/", "/ACCOUNTS/").replace("/boards/", "/Boards/")   # the same file on a disk that does not mind the case
    for path in (study, inbox, *([loud] if os.path.exists(loud) else [])):
        assert desk.keep({"file": str(path)}, real=False, rights="mine")["errors"][0]["rule"] == "a recording of another Account stays there"
    link = desk.ws.path("inbox") / "link.wav"
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(study)
    assert desk.keep({"file": str(link)}, real=False, rights="mine")["errors"][0]["rule"] == "a recording of another Account stays there"
    run = desk.run([{**LINE, "person": "theo"}], {"line": _talk(4, 120)})
    (no,) = desk.keep({"file": f"runs/{run}/raw/line-r1-a.wav"}, real=False, rights="mine")["errors"]
    assert "`run` and `item`" in no["fix"], "a take is named by its Run, which knows whose voice it is"
    for path in ("../x.wav", "/nowhere/x.wav", "inbox/../../x.wav"):
        (no,) = desk.keep({"file": path}, real=False, rights="mine")["errors"]
        assert (no["class"], no["field"]) == ("file", "payload.voice.file")


def test_a_voice_over_of_a_member_without_a_sample_is_no_default_voice(desk):
    (no,) = desk.check({"id": "vo", "job": "voice", "speaker": "mira", "text": "And then I made another one."})["errors"]
    assert (no["class"], no["field"]) == ("missing", "items[0].speaker") and "`action: keep`" in no["fix"]
    assert desk.check({**LINE, "speaker": "mira"})["ok"], "the line that becomes the sample names its own voice"


@pytest.mark.parametrize("more", [
    {}, {"frame": "inbox/still.png", "shape": "1:1"}, {"model": "openclips-seedance-2.6"},
    {"speakers": None, "assets": None, "model": "openclips-video", "frame": "inbox/still.png", "end_frame": "inbox/still.png", "shape": "1:1"},
], ids=["words", "a photo", "another model", "two photos and no sample"])
def test_a_clip_is_known_again_by_the_digest_that_the_plan_check_gives_it(desk, more):
    """`voices` asks whether a take is still what its item says. When the two ways to count differ, it asks a needless question."""
    corekit.put(desk.ws.path("inbox"), "still.png", corekit.png((90, 90, 90), 720))
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 210)}), "item": "line"})
    clip = {key: value for key, value in _clip(**more).items() if value is not None}
    (paid,) = plans.check(desk.ws, desk.plan([clip]))["paid"]
    assert paid["digest"] == files.digest(voices.as_made(desk.ws, desk.board, clip))
    run = desk.run([clip], {"hook": _talk(4, 210)}, run_id="r_00000002")
    assert desk.keep({"run": run, "item": "hook"})["ok"]


def test_the_sample_goes_with_the_clip_is_named_in_the_estimate_and_marks_the_job(desk):
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 210)}), "item": "line"})
    checked = desk.check(_clip())
    assert checked["ok"], checked["errors"]
    kept = files.voice(desk.ws, desk.board, "mira")
    assert {"file": f"boards/{desk.board}/assets/mira/{kept['file']}", "sha256": kept["sha256"], "to": "openclips_api"} in checked["estimate"]["leaves"]
    (paid,) = plans.check(desk.ws, desk.plan([_clip()]))["paid"]
    told = paid["job"]["prompt"]
    assert "the person who speaks has the voice from @Audio1" in told and "its sound only, not its words" in told and '"I found the one coffee' in told
    record = data.model(paid["model"])
    request = openclips_api.prepare(record, paid["job"])
    assert request["voices"] == [{"file": f"boards/{desk.board}/assets/mira/{kept['file']}", "sha256": kept["sha256"]}] and "audio" not in request
    assert openclips_api.cost(record, request)["credits"] == 82, "a voice costs nothing on top of the seconds"
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 180, seed=5)}), "item": "line"})
    (after,) = plans.check(desk.ws, desk.plan([_clip()]))["paid"]
    assert after["digest"] != paid["digest"], "a clip in the old voice is not taken for one in the new voice"
    assert desk.check(_clip())["estimate"]["digest"] != checked["estimate"]["digest"]


def test_a_still_goes_as_a_reference_beside_a_voice_and_the_sound_is_on(desk):
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 210)}), "item": "line"})
    corekit.put(desk.ws.path("inbox"), "still.png", corekit.png((90, 90, 90), 720))
    still = _clip(frame="inbox/still.png", shape="1:1", model="openclips-seedance-2.6", assets=["mira"])
    (paid,) = plans.check(desk.ws, desk.plan([still]))["paid"]
    request = openclips_api.prepare(data.model(paid["model"]), paid["job"])
    assert [one["role"] for one in request["images"]] == ["reference", "reference"] and request["params"]["generateAudio"] is True
    assert "from Audio 1" in paid["job"]["prompt"] and "Image 1" in paid["job"]["prompt"]
    (told,) = [one for one in desk.check(still, {**still, "id": "proof"})["warnings"] if "close to the still" in str(one)]
    assert "`hook`, `proof` open close" in told, "said once for all of them"


def test_two_speakers_bring_two_voices_in_their_order(desk):
    _approve_cast_asset(desk.ws, desk.board, "ana", kind="presenter-portrait", name="Ana")
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 210)}), "item": "line"})
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 240, seed=3)}), "item": "line"}, asset="ana")
    two = _clip(speakers=["ana", "mira"], assets=["ana", "mira"], says="Ana: Is it good? Mira: It is the best.")
    (paid,) = plans.check(desk.ws, desk.plan([two]))["paid"]
    assert "Ana has the voice from @Audio1. Mira has the voice from @Audio2." in paid["job"]["prompt"]
    assert [one["sha256"] for one in paid["job"]["voices"]] == [files.voice(desk.ws, desk.board, name)["sha256"] for name in ("ana", "mira")]


def test_what_a_clip_with_a_voice_cannot_do_is_said_before_the_estimate(desk):
    no = desk.check(_clip())["errors"][0]
    assert no["class"] == "missing" and no["field"] == "items[0].speakers[0]" and "{voice: {run, item}}" in no["fix"]
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 210)}), "item": "line"})
    no = desk.check(_clip(model="openclips-omni-flash"))["errors"][0]
    assert "cannot take a voice" in no["rule"] and set(no["fits"]) == {"openclips-video", "openclips-seedance-2.6", "openclips-muse-video-2"} and "Presenter Take" in no["fix"]
    no = desk.check(_clip(model="openclips-omni-flash", language="sr"))["errors"][0]
    assert no["fits"] == ["openclips-muse-video-2"], "only a model that is not known to fail in the language is offered"
    desk.ws.write(desk.ws.path("take.wav"), _wav(_talk(4, 210)))
    for more, field in (({"audio_source": "take.wav"}, "speakers"), ({"says": None}, "speakers"), ({"speakers": ["nobody"]}, "speakers[0]")):
        item = {key: value for key, value in _clip(**more).items() if value is not None}
        assert desk.check(item)["errors"][0]["field"] == f"items[0].{field}"
    files.voice_record(desk.ws, desk.board, "mira").parent.joinpath(files.voice(desk.ws, desk.board, "mira")["file"]).write_bytes(_wav(_talk(4, 90)))
    assert "the file that was kept" in desk.check(_clip())["errors"][0]["rule"]


CHANGED = [({"withdrawn": "2026-12-29"}, "the consent is not withdrawn"), ({"adult": False}, "a real person whose voice is used is an adult"),
           ({"covers": ["face"]}, "the consent covers the voice")]


@pytest.mark.parametrize("changed, rule", CHANGED, ids=["withdrawn", "a minor", "the face alone"])
def test_a_consent_that_does_not_hold_any_more_stops_the_voice_everywhere(desk, changed, rule):
    _real(desk)
    _consent(desk, "face", "voice")
    desk.ws.write(desk.ws.path("inbox", "memo.wav"), _wav(_talk(5, 120)))
    keep = lambda: desk.keep({"file": "inbox/memo.wav", "voice_id": "288"}, asset="theo", rights="mine")   # noqa: E731
    assert keep()["ok"]
    clip = {key: value for key, value in _clip(speakers=["theo"]).items() if key != "assets"}
    reads = {"id": "vo", "job": "voice", "speaker": "theo", "text": "And then I made another one."}
    own = {**reads, "id": "own", "voice_id": "288"}
    assert desk.check(clip, reads, own)["ok"]
    _change_consent(desk, **changed)
    assert [(one["field"], one["class"], one["rule"]) for one in desk.check(clip, reads, own)["errors"]] == [
        ("items[0].speakers[0]", "rights", rule), ("items[1].speaker", "rights", rule), ("items[2].speaker", "rights", rule)]
    assert [one["rule"] for one in keep()["errors"]] == [rule]


def test_the_voice_over_of_a_member_is_read_by_the_same_voice(desk):
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 210)}), "item": "line"})
    said = {"id": "vo", "job": "voice", "speaker": "mira", "text": "And then I made another one."}
    (paid,) = plans.check(desk.ws, desk.plan([said]))["paid"]
    assert paid["job"]["voice_id"] == "Jessica" and paid["model"] == "openclips-voice"
    assert paid["digest"] == files.digest(voices.as_made(desk.ws, desk.board, said))
    desk.keep({"run": desk.run([{**LINE, "voice_id": "Laura"}], {"line": _talk(4, 230)}), "item": "line"})
    (after,) = plans.check(desk.ws, desk.plan([said]))["paid"]
    assert after["digest"] != paid["digest"] and after["job"]["voice_id"] == "Laura", "another voice makes another voice-over"
    (own,) = plans.check(desk.ws, desk.plan([{**said, "voice_id": "Laura"}]))["paid"]
    assert own["job"]["voice_id"] == "Laura", "what the item says itself stands"
    desk.ws.write(desk.ws.path("inbox", "memo.wav"), _wav(_talk(5, 200)))
    desk.keep({"file": "inbox/memo.wav"}, real=False, rights="mine")
    assert desk.check(said)["errors"][0]["field"] == "items[0].voice_id", "a recording alone cannot read new words"


def test_the_samples_are_uploaded_in_their_order(tmp_path, monkeypatch):
    sent, names = [], []
    for name, hz in (("one.wav", 200), ("two.wav", 120)):
        (tmp_path / name).write_bytes(_wav(_talk(2.5, hz)))
    monkeypatch.setattr(openclips_api, "_auth", lambda: ("https://api.example", {}))
    monkeypatch.setattr(openclips_api, "_payer_id", lambda *_: "7")
    monkeypatch.setattr(openclips_api, "upload_reference", lambda base, headers, ws, blob, kind, name: names.append(hashlib.sha256(blob).hexdigest()) or f"https://cdn.example/{len(names)}.wav")
    monkeypatch.setattr(openclips_api.network, "call", lambda method, url, **more: sent.append(more["payload"]) or {"id": 5})
    record = data.model("openclips-muse-video-2")
    refs = [{"file": name, "sha256": files.sha256(tmp_path / name)} for name in ("one.wav", "two.wav")]
    request = openclips_api.prepare(record, {"prompt": "Two people talk.", "seconds": 5, "shape": "9:16", "resolution": "720p", "voices": refs})
    openclips_api.submit(record, request, tmp_path)
    assert sent[0]["audioUrls"] == ["https://cdn.example/1.wav", "https://cdn.example/2.wav"] and len(names) == 2
    (tmp_path / "two.wav").write_bytes(_wav(_talk(2.5, 300)))
    with pytest.raises(Exception, match="changed after its estimate"):
        openclips_api.submit(record, request, tmp_path)
    with pytest.raises(ValueError, match="only with a model that takes one"):
        openclips_api.prepare(data.model("openclips-omni-flash"), {"prompt": "x", "seconds": 5, "shape": "9:16", "voices": refs})


# --- where takes meet ----------------------------------------------------------------------------------

def _film(run: str, spots: list[tuple[str, float, float]], voice: str | None = None, **sound) -> dict:
    return {"duration_s": 40.0, "tracks": {"visuals": [{"id": name, "kind": "video", "source": f"runs/{run}/raw/{name}-r1-a.wav", "start": a, "end": b} for name, a, b in spots],
                                           "audio": {"voice_file": voice, "native_audio": {"enabled": True}, **sound}}}


def _says(name: str, **more) -> dict:
    return {**_clip(id=name), **more}


def test_two_clips_of_one_person_who_sounds_like_two_are_named_with_their_second(desk):
    items = [_says("hook"), _says("proof"), _says("close")]
    run = desk.run(items, {"hook": _talk(8, 200, seed=1), "proof": _talk(8, 200 * 2 ** (4 / 12), seed=2), "close": _talk(8, 200 * 2 ** (4 / 12), seed=3)})
    warned, asked = voices.film(desk.ws, run, "reel", _film(run, [("hook", 0, 8), ("proof", 8, 16), ("close", 16, 24)]))
    assert len(warned) == 1 and not asked
    assert "at 8.0 s of reel" in warned[0] and "the clip `proof`" in warned[0] and "the clip `hook`" in warned[0] and "semitones higher" in warned[0]


def test_one_voice_two_people_music_and_little_speech_stay_quiet(desk):
    quiet = _film("r_00000001", [("hook", 0, 8), ("proof", 8, 16)])
    same = {"hook": _talk(8, 200, seed=1), "proof": _talk(8, 200, seed=2)}
    other = {"hook": _talk(8, 200, seed=1), "proof": _talk(8, 120, seed=2)}
    _approve_cast_asset(desk.ws, desk.board, "ana", kind="presenter-portrait", name="Ana")
    music = sum(np.sin(2 * np.pi * f * np.arange(RATE * 8) / RATE) for f in (110, 138.6, 164.8)) * 0.1
    for items, sounds in (
        ([_says("hook"), _says("proof")], same),
        ([_says("hook"), _says("proof", assets=["ana"], speakers=["ana"])], other),                                   # two people
        ([_says("hook"), {**_says("proof"), "says": None, "speakers": None, "audio_mode": "native"}], {**other, "proof": music}),   # nobody speaks
        ([_says("hook"), _says("proof")], {**other, "proof": np.concatenate([_talk(1.5, 120), np.zeros(RATE * 6)])}),  # too little to tell
        ([_says("hook"), _says("proof", speakers=["mira", "ana"], assets=["mira", "ana"])], other),                   # both of them in one clip
    ):
        items = [{key: value for key, value in item.items() if value is not None} for item in items]
        assert voices.film(desk.ws, desk.run(items, sounds), "reel", quiet) == ([], [])


def test_a_voice_over_is_set_beside_the_person_on_camera(desk):
    clip, over = _says("hook"), {"id": "vo", "job": "voice", "voice_id": "Eric", "text": "And so on."}
    track = np.concatenate([np.zeros(RATE * 8), _talk(16, 200 * 2 ** (3 / 12), seed=7)])
    sounds = {"hook": _talk(8, 200, seed=1), "vo": track}
    film = lambda run: _film(run, [("hook", 0, 8)], voice=f"runs/{run}/raw/vo-r1-a.wav")   # noqa: E731
    run = desk.run([clip, {**over, "speaker": "mira"}], sounds)
    (warned,), asked = voices.film(desk.ws, run, "reel", film(run))
    assert "the voice-over `vo` is" in warned and not asked and any(f"at {at} s" in warned for at in ("8.0", "8.1", "8.2"))
    run = desk.run([clip, over], sounds)
    warned, (asked,) = voices.film(desk.ws, run, "reel", film(run))
    assert not warned and asked.startswith("Is the voice-over of reel the person on camera?")
    run = desk.run([clip, over], {**sounds, "vo": np.concatenate([np.zeros(RATE * 8), _talk(16, 105, seed=7)])})
    assert voices.film(desk.ws, run, "reel", film(run)) == ([], []), "a man who narrates over a woman is nobody's mistake"


def test_voices_that_were_joined_by_hand_are_told_apart_by_the_picture(desk):
    """A clip speaks until 6.7 s, a cloned voice reads the rest, and somebody laid both into one file."""
    items = [_says("hook"), {"id": "vo", "job": "voice", "speaker": "mira", "text": "And so on."}]
    run = desk.run(items, {"hook": _talk(7, 110), "vo": _talk(7, 130)})
    desk.ws.write(desk.ws.path("inbox", "joined.wav"), _wav(np.concatenate([_talk(6.7, 110, seed=1), _talk(20, 110 * 2 ** (4 / 12), seed=2)])))
    plan = files.plan(desk.ws, run)
    files.save_plan(desk.ws, run, {**plan, "edit": {"audio": {"voice_file": "inbox/joined.wav"}}})
    doc = _film(run, [("hook", 0, 6.7)], voice="inbox/joined.wav", native_audio=None)
    (warned,), _ = voices.film(desk.ws, run, "reel", doc)
    assert any(f"at {at} s" in warned for at in ("6.7", "6.8", "6.9")) and "the voice-over `vo`" in warned
    assert voices.film(desk.ws, run, "reel", {**doc, "tracks": {**doc["tracks"], "audio": {"mix_file": "inbox/joined.wav"}}}) == ([], [])


def test_render_verify_says_it_as_a_warning_and_no_row_fails(desk, monkeypatch):
    items = [_says("hook"), _says("proof")]
    run = desk.run(items, {"hook": _talk(8, 200, seed=1), "proof": _talk(8, 200 * 2 ** (4 / 12), seed=2)})
    desk.ws.write(desk.ws.path("runs", run, "out", "reel.mp4"), corekit.mp4(16))
    monkeypatch.setattr(video_verify.video_engine, "measure_video", lambda *_, **__: {"width": 1080, "height": 1920, "duration_s": 16.0, "bytes": 1000, "has_audio": True, "integrated_lufs": -14.0})
    monkeypatch.setattr(video_verify.face, "available", lambda: False)
    record = {"id": "reel", "file": "out/reel.mp4", "size": "instagram/reel"}
    rows, _, warned, _ = video_verify.measure_output(desk.ws, run, record, timeline_doc={**_film(run, [("hook", 0, 8), ("proof", 8, 16)]), "duration_s": 16.0})
    assert [one for one in warned if "One person sounds like two at 8.0 s" in one] and all("voice" not in row["check"] for row in rows)


def test_a_clip_whose_pauses_were_cut_is_still_heard(desk):
    items = [_says("hook"), _says("proof")]
    run = desk.run(items, {"hook": _talk(8, 200, seed=1), "proof": _talk(8, 200 * 2 ** (4 / 12), seed=2)})
    doc = _film(run, [("hook", 0, 8), ("proof", 8, 16)])
    for n, shown in enumerate(doc["tracks"]["visuals"]):
        cut = f"runs/{run}/edit/cut-{n}{os.path.splitext(shown['source'])[1]}"
        desk.ws.write(desk.ws.path(cut), desk.ws.path(shown["source"]).read_bytes())
        shown |= {"spoken_part": ("hook", "proof")[n], "source": cut}
    (warned,), _ = voices.film(desk.ws, run, "reel", doc)
    assert "at 8.0 s" in warned


def test_the_chapters_of_an_episode_are_one_film(desk):
    items = [_says("hook"), _says("proof")]
    run = desk.run(items, {"hook": _talk(8, 200, seed=1), "proof": _talk(8, 200 * 2 ** (4 / 12), seed=2)})
    episode = {"total_duration_s": 38.0, "chapters": [{"id": "a", "start_s": 0.0, "duration_s": 30.0, "timeline": _film(run, [("hook", 0, 8)])},
                                                      {"id": "b", "start_s": 30.0, "duration_s": 8.0, "timeline": _film(run, [("proof", 0, 8)])}]}
    doc, _ = video_verify.episode_verify_context(episode, desk.ws)
    (warned,), _ = voices.film(desk.ws, run, "film", doc)
    assert "at 30.0 s of film" in warned


def test_a_film_without_a_run_of_its_own_is_left_alone(desk):
    assert voices.film(desk.ws, "r_0000000f", "reel", None) == ([], [])


# --- words that do not fit ------------------------------------------------------------------------------

@pytest.mark.parametrize("words, language, count", [
    ("beautiful", "en", 3), ("whole", "en", 1), ("looked", "en", 1), ("video", "en", 3), ("$29.99", "en", 6), ("$50", "en", 4), ("9:30", "en", 3), ("50%", "en", 4), ("openclips.ai", "en", 6),
    ("azúcar", "es", 3), ("ciudad", "es", 2), ("guitarra", "es", 3), ("29,99 €", "es", 13), ("1.299", "es", 10),
    ("brzo", "sr", 2), ("dvorište", "hr", 3), ("mlijeko", "cnr", 3), ("автомобил", "sr", 4), ("1.200 €", "sr", 7), ("25", "bs", 4),
])
def test_syllables_are_counted_as_they_are_read_out(words, language, count):
    assert speech_time.syllables(words, language) == count


def test_words_are_counted_without_markup_directions_and_names_of_speakers():
    assert speech_time.said_words("Try <Maybelline|May-beh-leen> [laughs] now.") == "Try May-beh-leen now."
    assert speech_time.said_words("Mira: Hello there. Ana: Hi.", ["Mira", "Ana"]) == "Hello there. Hi."
    assert speech_time.said_words("The look: light and warm.") == "The look: light and warm."


LONG = {"en": "I tried this for a whole week and honestly I did not expect much, but my skin looks better than it has in years, and my sister asked me what I changed.",
        "es": "Lo probé durante una semana entera y la verdad es que no esperaba mucho, pero mi piel está mejor que en años, y cuesta solo 29,99 € con el envío incluido.",
        "sr": "Probala sam ovo celu nedelju i iskreno nisam mnogo očekivala, ali mi koža izgleda bolje nego ikada, a košta samo 2.990 dinara sa besplatnom dostavom."}


@pytest.mark.parametrize("language", list(LONG))
def test_words_that_do_not_fit_are_named_with_what_would_fit(language):
    words = LONG[language]
    off = speech_time.fit(words, language, 5, range(4, 31))
    assert off["too"] == "long" and 7 < off["takes_s"] < 13 and off["takes_s"] + 0.8 <= off["length"] < 15 and 8 <= off["fits_words"] < off["words"]
    assert speech_time.fit(words, language, off["length"], range(4, 31)) is None
    assert speech_time.fit(" ".join(words.split()[:off["fits_words"]]), language, 5, range(4, 31)) is None
    assert speech_time.fit(words, language, 5, (4, 5))["length"] is None


def test_a_clip_is_too_empty_only_where_a_shorter_one_exists():
    assert speech_time.fit("Look at this.", "en", 12, (4, 6, 12))["too"] == "short" and speech_time.fit("Look at this.", "en", 12, (4, 6, 12))["length"] == 4
    assert speech_time.fit("Look at this.", "en", 4, (4, 6, 12)) is None and speech_time.fit("Look at this.", "en", 12, (12,)) is None
    assert speech_time.fit("これを見て", "ja", 12, (4, 12)) is None, "nobody measured this language"


def test_plan_check_warns_for_each_clip_before_anything_is_paid(desk):
    desk.keep({"run": desk.run([LINE], {"line": _talk(4, 210)}), "item": "line"})
    fits, over = _clip(), _clip(id="proof", says=LONG["en"])
    warned = {one["item"]: one for one in desk.check(fits, over)["warnings"] if isinstance(one, dict) and str(one.get("code")).startswith("clip_words")}
    assert set(warned) == {"proof"} and warned["proof"]["code"] == "clip_words_too_long"
    said = warned["proof"]["message"]
    assert f"says {len(LONG['en'].split())} word(s)" in said and "the clip is 5 s long" in said and f"`seconds` to {warned['proof']['fits_seconds']}" in said
    empty = _clip(id="proof", seconds=20, shots=[{"seconds": 20, "seen": "Mira waits."}], says="Hello.")
    (one,) = [one for one in desk.check(empty)["warnings"] if isinstance(one, dict) and one.get("code") == "clip_words_too_short"]
    assert one["fits_seconds"] == 4 and "costs less" in one["message"]
    acted = {**empty, "shots": [{"seconds": 14, "seen": "Mira walks in from the rain."}, {"seconds": 6, "seen": "Mira looks at the lens."}]}
    assert not [one for one in desk.check(acted)["warnings"] if isinstance(one, dict) and one.get("code") == "clip_words_too_short"], "a shot may have no words"
