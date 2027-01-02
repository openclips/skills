"""The Agent Tools whose work is done on this computer by an open model, with a paid way beside it (ADR-0017, section 10). The models are
fakes here, and nothing is fetched. What they really hear and see is in the live tests."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import types
import urllib.error
import wave
import zipfile
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from adapters import audio, captions, cutout, cutout_here, engines, given, network, words_here
from adapters.providers import openclips_api
from core import agent_tools, data
from tests.corekit import ROOT
from tests.test_agent_tools_captions import films, timed  # noqa: F401
from tests.test_agent_tools_parts import Transcripts, at_work

pytestmark = pytest.mark.live_prices
WORDS, CUT = "add-captions-to-video", "remove-background"
SAID = "You close it with a quiet minute of your own."


@pytest.fixture(autouse=True)
def _fits(monkeypatch):
    monkeypatch.setattr(engines, "unfit", lambda name: "")
    monkeypatch.setattr(engines, "said", lambda name: "")


class Ears:
    """The model that hears words, as a list of what it was asked for."""

    def __init__(self, monkeypatch, words=None):
        self.asked, self.words, self.more = [], timed(SAID, 0.4) if words is None else words, {}
        monkeypatch.setattr(words_here, "heard", self)

    def __call__(self, sound, language, reads=()):
        assert sound[:4] == b"RIFF" and "en" in reads and "hi" not in reads
        self.asked.append(language)
        return {"text": "", "language": language or "en", "words": self.words, **self.more}


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    """A person's folder, a Workspace whose workers run while a call waits, and a paid service that counts."""
    service = Transcripts(timed(SAID, 0.4))
    ws = at_work(monkeypatch, tmp_path, only_keys, service)
    home = tmp_path / "home"
    home.mkdir()

    def call(path, slug=WORDS, **args):
        kept = home / Path(path).name
        if not kept.exists():
            kept.write_bytes(Path(path).read_bytes())
        return agent_tools.call(ws, slug, {"input": str(kept), **args}, wait_s=20.0)
    yield types.SimpleNamespace(service=service, ws=ws, home=home, call=call, ears=Ears(monkeypatch))
    openclips_api.clear_cache()


# --- the free way is the first one ---------------------------------------------------------------------------------

def test_the_free_way_needs_no_key_no_price_and_no_yes(desk, films, only_keys, monkeypatch):  # noqa: F811
    only_keys({})
    monkeypatch.setattr(network, "request", lambda *a, **k: pytest.fail("the free way opened the network"))
    out = desk.call(films["tall"], language="en")
    assert out["state"] == "done" and agent_tools.code(out) == 0, out
    assert [Path(path).name for path in out["files"]] == ["tall-captions.mp4", "tall-captions.srt"] and "estimate" not in out and "job" not in out
    assert "cost nothing, and no file left this computer" in out["did"] and "quiet" in Path(out["files"][1]).read_text()
    paid = out["also"][-1]
    assert paid["command"].endswith("--where service") and "price first" in paid["costs"] and all(more["costs"] == "$0.00" for more in out["also"][:-1])


def test_another_look_and_a_corrected_file_use_the_same_transcript(desk, films):  # noqa: F811
    first = desk.call(films["tall"], language="en")
    srt = Path(first["files"][1])
    srt.write_text(srt.read_text().replace("quiet", "calm"))
    again = desk.call(films["tall"], language="en", words=str(srt), style="plate")
    assert desk.ears.asked == ["en"] and "calm" in Path(again["files"][1]).read_text() and again["files"][0].endswith("tall-captions-2.mp4")
    assert "An earlier one still lies there" in " ".join(again["warnings"])
    desk.call(films["tall"], language="de")
    assert desk.ears.asked == ["en", "de"], "another language is another transcript"
    assert not list(desk.ws.root.glob("agent-tools/*/here/*")), "only the transcript is kept"


def test_a_corrected_file_is_found_from_the_folder_where_the_person_stands(desk, films, monkeypatch):  # noqa: F811
    desk.call(films["tall"], language="en")
    monkeypatch.chdir(desk.home)
    real, seen = captions.caption_file.read, []
    monkeypatch.setattr(captions.caption_file, "read", lambda named: seen.append(named) or real(named))
    assert desk.call(films["tall"], language="en", words="tall-captions.srt")["state"] == "done"
    assert Path(seen[-1]).is_absolute(), "the worker stands in another folder"


def test_what_is_said_after_the_picture_has_ended_is_named(desk, films):  # noqa: F811
    desk.ears.words = [*timed(SAID, 0.4), {"word": "Bye", "start": 4.4, "end": 4.7}, {"word": "now.", "start": 4.7, "end": 4.95}]
    out = desk.call(films["tall"], language="en")
    assert any("Bye now" in one and "on no picture" in one for one in out["warnings"]), out["warnings"]


def test_the_language_that_was_heard_is_said_and_so_is_a_doubt_about_it(desk, films):  # noqa: F811
    out = desk.call(films["tall"])
    assert "The language was heard as English." in out["did"] and "not certain" not in " ".join(out["warnings"])
    assert "heard as" not in desk.call(films["tall"], language="en")["did"]
    desk.ears.more = {"unsure": ["bn"]}
    (desk.home / "square.mp4").write_bytes(films["square"].read_bytes())
    assert "taken for English, and it can be Bengali" in " ".join(desk.call(films["square"])["warnings"])


def test_the_paid_way_comes_only_when_it_is_named_and_shows_its_price(desk, films):  # noqa: F811
    asked = desk.call(films["tall"], language="en", where="service")
    assert asked["state"] == "estimate" and agent_tools.code(asked) == 3 and desk.service.paid == [] and desk.ears.asked == []
    assert "--where service" in asked["next"]["command"] and "--approve" in asked["next"]["command"]
    paid = desk.call(films["tall"], language="en", approve=asked["estimate"]["digest"], said="yes, take the paid one")
    assert paid["state"] == "done" and len(desk.service.paid) == 1 and desk.ears.asked == []


def test_what_was_paid_for_is_used_by_a_call_that_names_no_way(desk, films):  # noqa: F811
    asked = desk.call(films["tall"], language="en", where="service")
    desk.call(films["tall"], language="en", where="service", approve=asked["estimate"]["digest"], said="yes, take the paid one")
    plain = desk.call(films["tall"], language="en", style="word")
    assert plain["state"] == "done" and "nothing was charged now" in plain["did"] and desk.ears.asked == [] and len(desk.service.paid) == 1
    here = desk.call(films["tall"], language="en", where="computer", style="plate")
    assert here["state"] == "done" and "cost nothing" in here["did"] and desk.ears.asked == ["en"]


def test_a_yes_to_a_price_says_nothing_to_the_free_way(desk, films):  # noqa: F811
    out = desk.call(films["tall"], said="yes")
    assert agent_tools.code(out) == 1 and out["errors"][0]["field"] == "said" and desk.ears.asked == [] and desk.service.asked == []


def test_a_computer_that_cannot_do_it_shows_the_price_and_never_pays_by_itself(desk, films, monkeypatch):  # noqa: F811
    monkeypatch.setattr(engines, "unfit", lambda name: "there is no build of the program for Python 3.99 on moon")
    out = desk.call(films["tall"], language="en")
    assert out["state"] == "estimate" and out["next"]["ask"].startswith("This computer cannot do it by itself, because there is no build") and desk.service.paid == []
    assert desk.call(films["tall"], language="en")["state"] == "estimate" and desk.service.paid == [], "the same call again pays nothing either"
    only = desk.call(films["tall"], language="en", where="computer")
    assert agent_tools.code(only) == 1 and "--where service" in only["errors"][0]["fix"]


def test_a_model_that_cannot_be_fetched_stops_with_what_to_do_and_asks_for_no_money(desk, films, monkeypatch):  # noqa: F811
    monkeypatch.setattr(words_here, "heard", lambda *_: (_ for _ in ()).throw(engines.NotHere("no line")))
    out = desk.call(films["tall"], language="en")
    assert agent_tools.code(out) == 1 and "could not be fetched (no line)" in out["errors"][0]["rule"] and "internet" in out["errors"][0]["fix"] and "estimate" not in out
    Ears(monkeypatch)
    assert desk.call(films["tall"], language="en")["state"] == "done"


def test_while_the_model_comes_the_answer_says_how_far_it_is(desk, films, monkeypatch):  # noqa: F811
    monkeypatch.setattr(engines, "said", lambda name: "The first time it fetches the speech model, 492 MB once, and 120 MB are here")
    monkeypatch.setattr(agent_tools.local_work, "done", lambda *_: (_ for _ in ()).throw(agent_tools.local_work.Later()))
    out = desk.call(films["tall"], language="en")
    assert out["state"] == "running" and agent_tools.code(out) == 3 and "120 MB are here" in out["did"] and "costs nothing" in out["did"] and "--approve" not in json.dumps(out)


def test_music_alone_and_a_language_that_is_heard_badly_are_said(desk, films, monkeypatch):  # noqa: F811
    monkeypatch.setattr(captions.caption_times, "only_music", lambda sound: True)
    out = desk.call(films["tall"], language="hr")
    told = " ".join(out["warnings"])
    assert "33 of 100 words" in told and "music alone" in told and "paid also when" not in told
    assert "of 100 words" not in " ".join(desk.call(films["tall"], language="es")["warnings"])
    Ears(monkeypatch, [])
    assert "nobody speaks" in desk.call(films["tall"], language="fr")["errors"][0]["rule"]


# --- the words -----------------------------------------------------------------------------------------------------

def wav(seconds: float = 1.0, hz: int = 16000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as made:
        made.setnchannels(1)
        made.setsampwidth(2)
        made.setframerate(hz)
        made.writeframes(b"\0\0" * round(seconds * hz))
    return out.getvalue()


def line(*words, at=0.0, sure=-0.2):
    return types.SimpleNamespace(words=[types.SimpleNamespace(word=word, start=at + 0.5 * n, end=at + 0.5 * n + 0.4) for n, word in enumerate(words)],
                                 avg_logprob=sure, no_speech_prob=0.1, compression_ratio=1.4)


class Model:
    """What the program of the open model gives: lines by the length of the sound that it is asked about, in seconds, 0 for any."""

    supported_languages = ["en", "hr"]

    def __init__(self, lines, **likely):
        self.lines, self.likely, self.asked = lines, likely, []

    def transcribe(self, samples, language, **how):
        seconds = round(len(samples) / words_here.HZ)
        self.asked.append((language, seconds))
        return self.lines.get(seconds, self.lines.get(0, [])), None

    def detect_language(self, samples):
        order = sorted(self.likely.items(), key=lambda one: -one[1])
        return *order[0], order


def test_a_stretch_with_a_voice_and_no_words_is_listened_to_again(monkeypatch):
    voice = np.tile(np.sin(np.arange(1600) * 0.3) * 0.2, 100).astype(np.float32)   # ten seconds
    model = Model({10: [line(" one", " two"), line(" six", at=8.0)], 7: [line(" said", " twice", at=1.0), line(" thanks", at=4.0, sure=-1.5)]})
    words = words_here._said(model, voice, "en")
    (begins, ends), last = words_here._silent(words, voice)
    assert (begins, ends) == (0.97, 8.07) and last == (8.47, 10.0)
    quiet = voice.copy()
    quiet[round(1.0 * words_here.HZ):round(8.0 * words_here.HZ)] = 0.0
    quiet[round(8.5 * words_here.HZ):] = 0.0
    assert words_here._silent(words, quiet) == [], "a pause stays a pause"
    more = words_here._said(model, voice[round(begins * words_here.HZ):round(ends * words_here.HZ)], "en", begins, strict=True)
    assert [(one["word"], one["start"]) for one in more] == [("said", 2.04), ("twice", 2.54)], "and what the model itself does not believe is left out"


def test_a_word_that_lasts_for_seconds_does_not_hide_what_was_said_in_them(monkeypatch, tmp_path):
    out = io.BytesIO()
    with wave.open(out, "wb") as made:
        made.setparams((1, 2, words_here.HZ, 0, "NONE", ""))
        made.writeframes((np.tile(np.sin(np.arange(1600) * 0.3) * 0.2, 100) * 32767).astype(np.int16).tobytes())
    first = line(" to", " an", at=1.0)
    first.words.append(types.SimpleNamespace(word=" institution", start=2.0, end=9.6))
    model = Model({10: [first]}, en=0.99)
    real = model.transcribe
    model.transcribe = lambda samples, language, **how: real(samples, language, **how) if len(samples) == 10 * words_here.HZ else ([line(" said", " again", at=1.0)], None)
    monkeypatch.setattr(engines, "ready", lambda name: tmp_path)
    monkeypatch.setattr(words_here, "_model", lambda folder: model)
    told = [one["word"] for one in words_here.heard(out.getvalue(), "en")["words"]]
    assert "again" in told and "institution" in told


@pytest.mark.parametrize("likely, found, unsure", [
    ({"en": 0.97, "de": 0.02}, "en", []), ({"bn": 0.75, "en": 0.15, "hi": 0.05}, "en", ["bn"]), ({"hi": 0.98, "en": 0.01}, "hi", []), ({"bs": 0.5, "hr": 0.3, "sr": 0.15}, "bs", ["hr", "sr"]),
    ({"bn": 0.75, "hi": 0.2, "en": 0.03}, "bn", []),
])
def test_an_accent_is_not_taken_for_a_language_that_nobody_can_draw(likely, found, unsure):
    assert words_here._spoken(Model({}, **likely), np.zeros(words_here.HZ * 40, np.float32), captions.READS) == (found, unsure)


def test_the_pieces_of_a_word_are_put_together_and_each_word_stands_with_its_sound(monkeypatch, tmp_path):
    model = Model({0: [line(" It", " is", " $14", ".75,", " l", "'eau"), line("Next", " one.", at=3.0), line()]}, en=0.97)
    monkeypatch.setattr(engines, "ready", lambda name: tmp_path)
    monkeypatch.setattr(words_here, "_model", lambda folder: model)
    out = words_here.heard(wav(), None)
    assert [one["word"] for one in out["words"]] == ["It", "is", "$14.75,", "l'eau", "Next", "one."] and out["language"] == "en"
    assert out["words"][0]["start"] == words_here.LATE_S and out["words"][2] == {"word": "$14.75,", "start": 1.07, "end": 1.97}
    with pytest.raises(given.Unusable, match="does not know the language"):
        words_here.heard(wav(), "ga")
    with pytest.raises(ValueError):
        words_here.heard(wav(hz=8000), None)


def test_every_language_that_was_tried_is_in_the_text_of_the_tool():
    """The skill says in which languages the free transcript is good, and the command warns by the same numbers."""
    told = data.agent_tool(WORDS)["limits"]["said"][0]   # the first thing that a person reads of the limits
    names = {"en": "English", "es": "Spanish", "pt": "Portuguese", "de": "German", "fr": "French", "it": "Italian", "ru": "Russian", "nl": "Dutch", "pl": "Polish", "sv": "Swedish",
             "tr": "Turkish", "uk": "Ukrainian", "sr": "Serbian", "hr": "Croatian", "el": "Greek", "ro": "Romanian", "cs": "Czech"}
    assert set(names) == set(words_here.WRONG)
    good, middle, bad = told.split(". In ")
    for code, name in names.items():
        wrong = words_here.WRONG[code]
        assert [name in part for part in (good, middle, bad)] == [wrong <= words_here.FEW, words_here.FEW < wrong < 25, wrong >= 25], name
    assert "one word in five" in middle and "one in three" in bad and "paid transcript" in bad
    assert words_here.weak("en") == "" and "hears Finnish" in words_here.weak("fi") and "In Bosnian about 33" in words_here.weak("bs") and "this language" in words_here.weak(None)
    assert not captions.READS - set(words_here.NAMES)


# --- the cut-out ---------------------------------------------------------------------------------------------------

def scene(things: int = 1) -> tuple[bytes, np.ndarray]:
    """A photo with boxes on a green ground, and what the model says of it."""
    photo, alpha = np.full((300, 400, 3), (60, 120, 60), np.uint8), np.zeros((300, 400), np.uint8)
    for n in range(things):
        box = (slice(100, 220), slice(60 + 180 * n, 160 + 180 * n))
        photo[box], alpha[box] = (30, 40, 200), 255
    return cv2.imencode(".png", photo)[1].tobytes(), alpha


def test_a_cut_out_costs_nothing_and_says_that_it_knows_no_names(desk, monkeypatch, tmp_path):
    blob, alpha = scene()
    seen = []
    monkeypatch.setattr(cutout_here, "cut", lambda image: seen.append(image.shape) or alpha)
    (tmp_path / "bag.png").write_bytes(blob)
    out = desk.call(tmp_path / "bag.png", CUT, subject="the red bag")
    assert out["state"] == "done" and "cost nothing" in out["did"] and Path(out["files"][0]).name == "bag-no-background.png" and desk.service.asked == []
    made = cv2.imread(out["files"][0], cv2.IMREAD_UNCHANGED)
    assert made.shape == (300, 400, 4) and made[150, 100].tolist() == [30, 40, 200, 255] and made[20, 20, 3] == 0
    assert "only “the red bag” is left" in " ".join(out["warnings"]) and out["also"][-1]["command"].endswith("--where service")
    white = desk.call(tmp_path / "bag.png", CUT, ground="white")
    assert white["state"] == "done" and len(seen) == 1, "another ground needs no second look"
    asked = desk.call(tmp_path / "bag.png", CUT, where="service")
    assert agent_tools.code(asked) == 1 and asked["errors"][0]["field"] == "subject", "the paid way needs the name"


def test_a_computer_that_cannot_cut_out_says_why_it_asks_for_a_name(desk, monkeypatch, tmp_path):
    monkeypatch.setattr(engines, "unfit", lambda name: "it needs a computer with 8 GB of memory, and this one has 4 GB")
    (tmp_path / "bag.png").write_bytes(scene()[0])
    out = desk.call(tmp_path / "bag.png", CUT)
    assert agent_tools.code(out) == 1 and out["errors"][0]["field"] == "subject" and out["errors"][0]["fix"].startswith("This computer cannot do it by itself, because it needs"), out
    assert desk.service.asked == []


def test_things_that_stand_apart_are_counted():
    blob, alpha = scene(2)
    photo = given.opened(blob)[:, :, :3]
    told = cutout.finish(blob, cv2.imencode(".png", np.dstack([photo, alpha]))[1].tobytes(), {"where": "computer", "ground": "white", "shadow": "soft"})
    assert "holds 2 things that stand apart, at 27% and 72% from the left" in told["warnings"][0]


def spelled(place: str, wide: int) -> list[bytes]:
    """The steps in which the published model spells one deformable convolution out, by their names."""
    field, at = cutout_here._field, f"{place}/atrous_conv/"
    attribute = field(5, field(1, "kernel_shape") + cutout_here._written(8 << 3) + cutout_here._written(wide) + cutout_here._written(8 << 3) + cutout_here._written(wide))

    def step(name, op, takes, gives, more=b""):
        return field(1, b"".join(field(1, one) for one in takes) + field(2, gives) + field(3, at + name) + field(4, op) + more)
    return [step("offset_conv/Conv", "Conv", [place + "/in", "a", "b"], at + "where", attribute), step("modulator_conv/Conv", "Conv", [place + "/in", "c", "d"], at + "m"), step("Sigmoid", "Sigmoid", [at + "m"], at + "s"),
            step("Constant", "Constant", [], at + "two"), step("Mul", "Mul", [at + "s", at + "two"], at + "weigh"), *(step(f"GatherND_{n}", "GatherND", [at + "x"], at + f"g{n}") for n in range(4)),
            step("Conv", "Conv", [at + "g3", "w"], at + "out"), step("Constant_48", "Constant", [], at + "bias"), step("Add_3", "Add", [at + "out", at + "bias"], place + "/done")]


def names_in(model: bytes) -> list[tuple[str, str]]:
    blob, out = memoryview(model), []
    for number, _, a, b in cutout_here._fields(blob, 0, len(blob)):
        for inner, _, c, d in cutout_here._fields(blob, a, b) if number == 7 else ():
            told = {n: bytes(blob[x:y]).decode() for n, _, x, y in cutout_here._fields(blob, c, d) if n in (3, 4)}
            out.append((told[3], told[4]))
    return out


def test_the_model_is_written_back_with_each_spelled_out_step_as_one():
    field = cutout_here._field
    other = field(1, field(3, "/backbone/Conv") + field(4, "Conv"))
    whole = field(7, other + b"".join(b"".join(spelled(f"/p{n}", (1, 3, 7)[n % 3])) for n in range(20))) + field(8, cutout_here._written(2 << 3) + cutout_here._written(17))
    lean = cutout_here._leaner(whole)
    kinds = [op for _, op in names_in(lean)]
    assert kinds.count("DeformConv") == 20 and "GatherND" not in kinds and names_in(lean)[0] == ("/backbone/Conv", "Conv") and len(lean) < len(whole)
    assert field(8, cutout_here._written(2 << 3) + cutout_here._written(cutout_here.OPSET)) in lean
    with pytest.raises(ValueError, match="of the 20 steps"):   # another edition of the model is never run by guess
        cutout_here._leaner(field(7, other))


# --- what is fetched once --------------------------------------------------------------------------------------------

class Line:
    """The internet: it gives files by their address, breaks off when told, and takes a request for the rest of a file."""

    def __init__(self, monkeypatch, files):
        self.files, self.asked, self.breaks, self.down = files, [], 0, False
        monkeypatch.setattr(urllib.request, "urlopen", self)
        monkeypatch.setattr(engines.time, "sleep", lambda _: None)

    def __call__(self, request, timeout=0):
        if self.down:
            raise urllib.error.URLError("no line")
        begins = int((request.headers.get("Range") or "bytes=0-").removeprefix("bytes=").removesuffix("-"))
        self.asked.append((request.full_url, begins))
        blob = self.files[request.full_url][begins:]
        if self.breaks:
            self.breaks -= 1
            blob = blob[:len(blob) // 2]
        told = io.BytesIO(blob)
        told.status = 206 if begins else 200
        return told


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    """Two made-up sets, and the files that they need."""
    monkeypatch.undo()
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
        z.writestr("made_up_engine/__init__.py", "SAYS = 'here'\n")
    files = {"https://a.test/engine-1.0-py3-none-any.whl": packed.getvalue(), "https://a.test/model.bin": b"weights" * 5000}
    row = lambda url: [url, len(files[url]), hashlib.sha256(files[url]).hexdigest()]   # noqa: E731
    first, second = files
    listed = {"sets": {"ears": {"what": "the made-up model", "wheels": ["engine"], "model": "m", "unused": ["made_up_unused"]}, "big": {"what": "x", "wheels": [], "model": "m", "memory": 10 ** 15},
                       "odd": {"what": "x", "wheels": ["rare"], "model": "m"}},
              "models": {"m": {"files": {"model.bin": row(second)}}},
              "wheels": {"engine": {"version": "1.0", "files": {"any": row(first)}}, "rare": {"version": "1", "files": {"cp39-linux-x64": row(first)}}}}
    monkeypatch.setattr(engines, "_list", lambda: listed)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "path", list(sys.path))
    return types.SimpleNamespace(line=Line(monkeypatch, files), listed=listed, home=tmp_path / "data" / "openclips" / "engines")


def test_a_set_is_fetched_once_goes_on_where_it_broke_off_and_then_needs_no_line(shelf):
    assert engines.missing("ears") == engines.whole("ears") and "once" in engines.said("ears")
    shelf.line.breaks = 1
    folder = engines.ready("ears")
    assert (folder / "model.bin").read_bytes().startswith(b"weights") and [begins > 0 for _, begins in shelf.line.asked] == [False, True, False]
    import made_up_engine
    import made_up_unused  # noqa: F401
    assert made_up_engine.SAYS == "here" and engines.said("ears") == ""
    shelf.line.down = True
    assert engines.ready("ears") == folder and len(shelf.line.asked) == 3 and not list(shelf.home.glob("*.part"))


def test_another_file_than_the_listed_one_is_never_used(shelf):
    shelf.line.files["https://a.test/model.bin"] = b"w" * 35000
    with pytest.raises(engines.NotHere, match="not the one that was listed"):
        engines.ready("ears")
    assert not list(shelf.home.rglob("model.bin"))


def test_without_a_line_it_says_what_to_do(shelf):
    shelf.line.down = True
    with pytest.raises(given.Unusable, match="could not be fetched") as no:
        engines.ready("ears")
    assert "internet" in no.value.fix


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="nothing is closed to this user")
def test_a_home_that_cannot_be_written_to_leaves_the_models_to_the_workspace(shelf, monkeypatch, tmp_path):
    data_dir = shelf.home.parent.parent
    data_dir.mkdir(mode=0o500)
    monkeypatch.setattr(engines, "near", None)
    with pytest.raises(given.Unusable, match="cannot be written to") as no:
        engines.ready("ears")
    assert "--workspace" in no.value.fix and "--where service" not in no.value.fix
    monkeypatch.setattr(engines, "near", tmp_path / "ws")
    assert engines.ready("ears").is_relative_to(tmp_path / "ws") and engines.said("ears") == ""
    data_dir.chmod(0o700)
    before = len(shelf.line.asked)
    shared = engines.ready("ears")   # it can be written to again, so every Workspace gets one copy
    assert shared.is_relative_to(data_dir) and len(shelf.line.asked) == before + 2
    data_dir.chmod(0o500)
    assert engines.ready("ears") == shared   # and what lies there is used, also when it can only be read
    data_dir.chmod(0o700)


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="nothing is closed to this user")
def test_a_model_that_came_only_halfway_into_a_closed_folder_comes_into_the_workspace(shelf, monkeypatch, tmp_path):
    monkeypatch.setattr(engines, "near", tmp_path / "ws")
    whole = engines.ready("ears")
    (whole / "model.bin").unlink()
    whole.chmod(0o500)
    assert engines.said("ears"), "a part of it is missing"
    here = engines.ready("ears")
    assert here.is_relative_to(tmp_path / "ws") and (here / "model.bin").is_file() and engines.ready("ears") == here and engines.said("ears") == ""
    whole.chmod(0o700)


def test_a_printed_command_is_found_by_the_shell_that_it_is_pasted_into(tmp_path, monkeypatch):
    home, python = tmp_path / "home", tmp_path / "a venv" / "bin" / "python"
    for folder in (home / ".local/bin", python.parent):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setattr(agent_tools, "program", agent_tools.program.__wrapped__)
    monkeypatch.setattr(agent_tools.sys, "executable", str(python))
    assert agent_tools.program() == f"PYTHONPATH={shlex.quote(str(ROOT))} '{python}' -m core.cli", "nobody installed it: this is a checkout"
    for place, said in ((python.with_name("openclips"), f"'{python.with_name('openclips')}'"), (home / ".local/bin/openclips", "~/.local/bin/openclips")):
        place.write_text("#!/bin/sh\n")
        place.chmod(0o755)
        assert agent_tools.program() == said and agent_tools.line(CUT, {"input": "a b.png"}) == f"{said} {CUT} --input 'a b.png'"
    monkeypatch.setenv("PATH", f"/usr/bin:{home / '.local/bin'}")
    assert agent_tools.program() == "openclips"
    monkeypatch.setattr(agent_tools.sys, "prefix", str(tmp_path / "uv" / "archive-v0" / "BwiPK"))
    assert agent_tools.program() == "uvx --from openclips-core openclips"


def test_the_command_of_a_bare_checkout_runs_from_any_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(agent_tools.os, "access", lambda *_: False)
    monkeypatch.setattr(agent_tools.shutil, "which", lambda _: None)
    ran = subprocess.run(["/bin/sh", "-c", f"{agent_tools.program.__wrapped__()} --help"], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0 and "remove-background" in ran.stdout + ran.stderr, ran.stderr


def test_a_free_call_that_breaks_says_nothing_of_paid_work(desk, films, monkeypatch):  # noqa: F811
    monkeypatch.setattr(words_here, "heard", lambda *_: (_ for _ in ()).throw(PermissionError("closed")))
    out = desk.call(films["tall"], language="en")
    assert not out["ok"] and "PermissionError" in str(out["errors"]) and "paid" not in out["errors"][0]["fix"] and "costs nothing" in out["errors"][0]["fix"]
    assert engines.near == desk.ws.top.root, "the call says which Workspace may hold what is fetched"


def test_a_computer_that_cannot_run_it_is_told_before_anything_is_fetched(shelf, monkeypatch):
    assert engines.unfit("ears") == "" and "8 GB of memory" in engines.unfit("big") and "no build of the program for Python" in engines.unfit("odd")
    with pytest.raises(engines.Unfit):
        engines.ready("odd")
    shelf.listed["wheels"]["rare"]["files"] = {f"cp{sys.version_info.major}{sys.version_info.minor}-linux-x64": ["https://a.test/x-manylinux_2_28_x86_64.whl", 1, "0"]}
    monkeypatch.setattr(audio, "platform_static_key", lambda: "linux-x64")
    monkeypatch.setattr(engines.sys, "platform", "linux")
    for libc, fine in ((("glibc", "2.39"), True), (("glibc", "2.27"), False), (("", ""), False)):
        monkeypatch.setattr(engines.platform, "libc_ver", lambda libc=libc: libc)
        assert (engines.unfit("odd") == "") == fine
    assert shelf.line.asked == []


def test_what_is_listed_is_pinned_and_free_to_use_in_a_product(monkeypatch):
    listed = yaml.safe_load((ROOT / "kit" / "models" / "engines.yaml").read_text(encoding="utf-8"))
    rows = [file for group in ("models", "wheels") for one in listed[group].values() for file in one["files"].values()]
    assert all(url.startswith(("https://files.pythonhosted.org/", "https://huggingface.co/")) and size > 0 and len(digest) == 64 for url, size, digest in rows)
    assert all("/resolve/main/" not in url for url, _, _ in rows), "a model is named by its commit"
    assert {one["license"] for group in ("models", "wheels") for one in listed[group].values()} <= {"MIT", "Apache-2.0", "MPL-2.0 AND MIT"}
    assert not any("rmbg" in url.lower() or "briaai" in url.lower() for url, _, _ in rows)
    for name in listed["sets"]:
        for place in ("darwin-arm64", "linux-x64", "linux-arm64"):
            monkeypatch.setattr(audio, "platform_static_key", lambda place=place: place)
            assert all(engines._list()["wheels"][one]["files"].get("any") or any(key.endswith(place) for key in engines._list()["wheels"][one]["files"]) for one in listed["sets"][name]["wheels"])
    for slug in (WORDS, CUT):   # the size that the texts name is near the real one
        here = data.agent_tool(slug)["here"]
        biggest = sum(max(file[1] for file in listed["wheels"][one]["files"].values()) for one in listed["sets"][here["set"]]["wheels"]) + \
            sum(file[1] for file in listed["models"][listed["sets"][here["set"]]["model"]]["files"].values())
        assert abs(biggest / 1e6 - here["downloads_mb"]) < 15, biggest


def test_a_tool_with_two_ways_is_free_until_the_paid_one_is_named():
    for slug in (WORDS, CUT):
        tool = data.agent_tool(slug)
        paid = agent_tools.paid_way(tool)
        assert agent_tools.is_free(tool) and not agent_tools.is_free(paid) and data.model(paid["models"]["first"])
        assert agent_tools._way(tool, {})[0] is agent_tools._way(tool, {"where": "auto"})[0] is agent_tools._way(tool, {"where": "computer"})[0] is agent_tools._Here
        assert agent_tools._way(tool, {"where": "service"})[0] in (agent_tools._Use, agent_tools._Several) and {"approve", "said"} <= set(agent_tools.row(slug)["arguments"])
