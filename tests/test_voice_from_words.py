"""A voice from a person's words: an invented character gets one, keeps it in clips, and reads voice-overs in it.
Nothing is paid here, and nothing leaves: the service is played by the test."""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from adapters import library, network
from adapters.providers import Refused as ProviderRefused, openclips_api
from core import data, files, plans, runs, tools, voices, where
from tests import corekit
from tests.test_character_voice import Desk, _consent, _real, _talk, _wav

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
HOARSE = "a warm low voice, about sixty, slightly hoarse"
LINE = ("Good morning, and come in, the kettle is already on. I have baked bread in this street for forty years, "
        "and I still get up at four, because the first loaf of the day is mine, with butter and a little salt.")
SRPSKI = "Dobro jutro, uđite slobodno, kafa je već na šporetu. Pečem hleb u ovoj ulici četrdeset godina, i još uvek ustajem u četiri, jer je prva vekna moja."


@pytest.fixture
def desk(tmp_path):
    return Desk(tmp_path)


def _step(answer: dict) -> dict:
    return answer["next"]


def _check(desk, plan: dict, **more) -> dict:
    return tools.call(desk.top, "plan", {"action": "check", "account": desk.account, "plan": plan, **more})


# --- from words to a line that somebody reads ---------------------------------------------------------

def test_words_become_a_plan_that_goes_through_the_normal_estimate(desk):
    got = desk.keep({"describe": HOARSE, "line": LINE})
    assert got["ok"] and "nothing is paid" in got["did"].lower()
    step = _step(got)
    assert step["who"] == "agent" and step["tool"] == "plan" and step["args"]["action"] == "check"
    item, = step["args"]["plan"]["items"]
    assert (item["job"], item["speaker"], item["describe"], item["text"]) == ("voice", "mira", HOARSE, LINE) and "takes" not in item
    checked = _check(desk, step["args"]["plan"])
    assert checked["ok"], checked["errors"]
    row, = checked["estimate"]["rows"]
    prompt = checked["prompts"]["mira-voice"] if "prompts" in checked else None
    assert row["model"] == data.task("voice.make")["default"] and 0 < checked["estimate"]["to_pay_usd"] < 0.30
    assert checked["estimate"]["leaves"] == []
    if prompt:
        assert HOARSE in prompt and LINE in prompt
    assert _step(checked)["who"] == "person" or _step(checked)["tool"] == "generate"


def test_several_voices_are_made_only_when_the_person_asks_and_each_is_another_one(desk):
    plan = _step(desk.keep({"describe": HOARSE, "line": LINE, "takes": 3}))["args"]["plan"]
    assert plan["items"][0]["takes"] == 3
    checked = plans.check(desk.ws, plan)
    now = runs.stand(desk.ws, {"id": "r_00000009", "takes": [], "picks": {}}, plan, checked)
    keys = {openclips_api._idempotency_key(send["request"]) for send in now["sends"]}
    assert len(now["sends"]) == 3 and len(keys) == 3, "the service answers the same key with the same voice"
    assert "4" in json.dumps(desk.keep({"describe": HOARSE, "line": LINE, "takes": 9})["errors"])


@pytest.mark.parametrize("language", ["sr", "hr", "it"])
def test_a_language_that_the_first_model_does_not_speak_is_read_in_the_cheapest_clip(desk, language):
    got = desk.keep({"describe": HOARSE, "line": SRPSKI, "language": language, "takes": 2})
    plan = _step(got)["args"]["plan"]
    assert [one["job"] for one in plan["items"]] == ["video", "video"] and plan["language"] == language
    first, second = plan["items"]
    assert first["shots"] != second["shots"], "two requests that are the same bring one voice"
    record = data.model(first["model"])
    assert first["resolution"] == record["makes"]["resolutions"][0] and record["makes"]["sound"]
    checked = _check(desk, plan)
    assert checked["ok"], checked["errors"]
    assert not [one for one in checked["warnings"] if "fit" in str(one) and "clip" in str(one).lower()], checked["warnings"]
    assert "720p" not in json.dumps(checked["warnings"]), "nobody is told to pay three times as much for a picture that nobody sees"
    price = checked["estimate"]["rows"][0]["usd"]
    for name in data.models("video"):
        other = data.model(name)
        makes = other.get("makes") or {}
        if other["provider"] != record["provider"] or not makes.get("sound") or "*" not in (makes.get("spoken_languages") or ()):
            continue
        if first["seconds"] in makes["seconds"] and "9:16" in (makes.get("shapes") or makes.get("sizes") or ()):
            ask = {"prompt": "x", "shape": "9:16", "pictures": [], "seconds": first["seconds"], "resolution": makes["resolutions"][0]}
            adapter = data.adapter(other)
            assert price <= adapter.cost(other, adapter.prepare(other, ask))["usd"] + 1e-9, name
    prompt = plans.check(desk.ws, plan)["paid"][0]["job"]["prompt"]
    assert HOARSE in prompt and SRPSKI in prompt


@pytest.mark.parametrize("voice, words", [
    ({"describe": HOARSE}, "line"),
    ({"line": LINE}, "describe"),
    ({"describe": HOARSE, "line": "Hi."}, "longer"),
    ({"describe": HOARSE, "line": LINE * 3}, "shorter"),
    ({"describe": HOARSE, "line": LINE, "voice_id": "Jessica"}, "voice_id"),
])
def test_words_that_make_no_sample_are_told_before_a_price(desk, voice, words):
    got = desk.keep(voice)
    assert not got["ok"] and words in json.dumps(got["errors"])


def test_a_short_line_says_that_it_makes_no_voice_for_a_voice_over(desk):
    got = desk.keep({"describe": HOARSE, "line": "Good morning, and come in, the kettle is already on."})
    assert got["ok"] and any("10" in str(one) and "voice-over" in str(one) for one in got["warnings"])
    assert not desk.keep({"describe": HOARSE, "line": LINE})["warnings"]


def test_a_real_person_gets_no_voice_from_words(desk):
    _real(desk)
    got = desk.keep({"describe": HOARSE, "line": LINE}, asset="theo")
    assert not got["ok"] and "recording" in json.dumps(got["errors"])
    _consent(desk, "voice")
    assert not desk.keep({"describe": HOARSE, "line": LINE}, person="theo")["ok"], "nobody lends a name to a voice from words"
    plan = desk.plan([{"id": "line", "job": "voice", "speaker": "theo", "describe": HOARSE, "text": LINE}])
    assert any(one["field"].endswith("describe") for one in _check(desk, plan)["errors"])


def test_the_name_of_somebody_with_a_consent_is_no_description(desk):
    _consent(desk, "face", who="ana-kovac")
    got = desk.keep({"describe": "sounds just like Ana-Kovac on the radio", "line": LINE})
    assert not got["ok"] and "ana-kovac" in json.dumps(got["errors"]).lower()
    for asked in ("exactly like Donald Trump", "the voice of Morgan Freeman, but younger", "warm and low, as Ana speaks", "zvuči kao Ana"):
        assert not desk.keep({"describe": asked, "line": LINE})["ok"], asked
    assert desk.keep({"describe": "a banana seller, loud and quick", "line": LINE})["ok"]
    assert desk.keep({"describe": "like a grandmother who has just woken up, with a soft Irish lilt", "line": LINE})["ok"]


@pytest.mark.parametrize("more, field", [({"voice_id": "Jessica"}, "describe"), ({"person": "theo"}, "describe"), ({"model": "openclips-voice"}, "model")])
def test_a_described_voice_is_no_other_voice_at_the_same_time(desk, more, field):
    item = {"id": "line", "job": "voice", "speaker": "mira", "describe": HOARSE, "text": LINE, **more}
    _consent(desk, "voice")
    errors = plans.check(desk.ws, desk.plan([item]))["errors"]
    assert any(one["field"] == f"items[0].{field}" for one in errors), errors


def test_only_a_described_voice_is_made_more_than_once(desk):
    errors = plans.check(desk.ws, desk.plan([{"id": "line", "job": "voice", "voice_id": "Jessica", "text": LINE, "takes": 2}]))["errors"]
    assert any(one["field"] == "items[0].takes" for one in errors)


def test_the_request_holds_only_what_the_model_knows(desk):
    record = data.model(data.task("voice.make")["default"])
    paid, = plans.check(desk.ws, _step(desk.keep({"describe": HOARSE, "line": LINE}))["args"]["plan"])["paid"]
    request = openclips_api.prepare(record, paid["job"])
    assert set(request["params"]) == {"sampleRate"} and request["images"] == [] and "voice_ref" not in request
    said = request["prompt"]
    assert HOARSE in said and f'"{LINE}"' in said and "No background music" in said
    credits = openclips_api.cost(record, request)["credits"]
    assert 10 <= credits <= 20, credits


# --- the person listens, and one of them is kept ----------------------------------------------------------

def _made(desk, takes: int = 1, run_id: str = "r_00000001", seconds: float = 12.0, **voice) -> str:
    """A run that made voices from words, each take with a sound of its own."""
    plan = _step(desk.keep({"describe": HOARSE, "line": LINE, **({"takes": takes} if takes > 1 else {}), **voice}))["args"]["plan"]
    item = plan["items"][0]
    run_id = desk.run([item], {item["id"]: _talk(seconds, 110)}, run_id, edit=plan["edit"],
                      sent={item["id"]: {"model": "seed-audio-1.0", "prompt": f"The narrator ({HOARSE}) reads", "params": {"sampleRate": 44100}}})
    manifest = files.manifest(desk.ws, run_id)
    row = manifest["rows"][0] = {**manifest["rows"][0], "model": data.task("voice.make")["default"]}
    for n, letter in enumerate("bcd"[:takes - 1], 1):
        path = desk.ws.write(desk.ws.path("runs", run_id, "raw", f"{item['id']}-r1-{letter}.wav"), _wav(_talk(seconds, 110 + 30 * n, seed=n + 1)))
        manifest["rows"].append({**row, "id": f"{item['id']}-r1-{letter}", "file": f"raw/{path.name}", "sha256": files.sha256(path), "bytes": path.stat().st_size})
    files.save_manifest(desk.ws, run_id, manifest)
    return run_id


def test_a_plan_that_says_other_words_by_now_tells_nothing_of_an_older_voice(desk):
    run_id = _made(desk)
    desk.ws.write_json(desk.ws.path("runs", run_id, "jobs", "j_mira-voice.json"), {"request": {"prompt": f"The narrator ({HOARSE}) reads", "params": {}}})
    plan = files.plan(desk.ws, run_id)
    files.save_plan(desk.ws, run_id, {**plan, "items": [{**plan["items"][0], "describe": "a shrill young voice"}]})
    got = desk.keep({"run": run_id, "item": "mira-voice"})
    assert got["ok"] and "described" not in got["voice"], "and the request still says that it is nobody's voice"


def test_the_kept_take_is_the_voice_of_the_character_and_says_what_it_was_made_from(desk):
    run_id = _made(desk)
    got = desk.keep({"run": run_id, "item": "mira-voice"})
    assert got["ok"], got["errors"]
    held = files.voice(desk.ws, desk.board, "mira")
    assert held["described"] == HOARSE and held["language"] == "en" and "voice_id" not in held and "person" not in held and held["source"] == f"run: {run_id}/mira-voice"


def test_the_take_that_the_person_chose_is_kept(desk):
    run_id = _made(desk, takes=3)
    heard = {}
    for take in ("r1-a", "mira-voice-r1-b", "r1-c"):
        got = desk.keep({"run": run_id, "item": "mira-voice", "take": take})
        assert got["ok"], got["errors"]
        heard[take] = got["voice"]["pitch_hz"]
    assert heard["r1-a"] < heard["mira-voice-r1-b"] < heard["r1-c"]
    got = desk.keep({"run": run_id, "item": "mira-voice", "take": "r9-a"})
    assert not got["ok"] and "r1-b" in json.dumps(got["errors"])
    got = desk.keep({"run": run_id, "item": "mira-voice"})
    assert not got["ok"] and "take" in json.dumps(got["errors"]), "three voices, and nobody said which"


def test_after_the_money_the_run_asks_the_person_to_listen(desk):
    run_id = _made(desk, takes=2)
    shown = {"run": {"id": run_id, "board": desk.board, "kind": "video"}, "jobs": [], "errors": [], "unrecorded": [], "ready": [], "sends": [], "no": [],
             "items": [{"id": "mira-voice", "job": "voice", "state": "made", "row": None, "current": ["mira-voice-r1-a", "mira-voice-r1-b"], "waits": None}],
             "rows": files.manifest(desk.ws, run_id)["rows"], "outputs": [{"id": "x", "state": "planned"}]}
    step = where.run_next(desk.ws, shown)
    assert step["who"] == "person" and step["tool"] == "cast" and "mira-voice-r1-b.wav" in step["ask"]
    assert step["args"]["payload"]["voice"] == {"run": run_id, "item": "mira-voice"} and step["fill"] == ["payload.voice.take"]
    assert desk.keep({"run": run_id, "item": "mira-voice", "take": "r1-b"})["ok"]
    step = where.run_next(desk.ws, shown)
    assert step["who"] == "none" and "Mira" in step["why"], "a run that made a voice is no film to render"


def test_a_clip_that_was_made_for_its_voice_gives_that_voice(desk):
    plan = _step(desk.keep({"describe": HOARSE, "line": SRPSKI, "language": "sr"}))["args"]["plan"]
    item = plan["items"][0]
    run_id = desk.run([item], {item["id"]: _talk(12, 110)}, edit=plan["edit"])
    for _ in range(2):   # keeping it changes the sample of the speaker, and the take stays what it was
        got = desk.keep({"run": run_id, "item": item["id"]})
        assert got["ok"], got["errors"]
    assert files.voice(desk.ws, desk.board, "mira")["described"] == HOARSE


# --- a voice that reads new words ----------------------------------------------------------------------

class Service:
    """The voices of a workspace, played by the test. `says` makes it refuse with a status and a body."""

    def __init__(self, monkeypatch, there=(), says=None):
        self.there, self.says, self.calls = list(there), says, []
        monkeypatch.setenv("OPENCLIPS_API_KEY", "test-key")
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", "1234")
        monkeypatch.setattr(network, "call", self.call)
        monkeypatch.setattr(network, "request", self.request)

    def request(self, method, url, **more):
        self.calls.append((method, url, more))
        return 200, {}, b""

    def call(self, method, url, **more):
        self.calls.append((method, url, more))
        if "/voices/?" in url:
            return {"items": self.there}
        if url.endswith("/presigned_upload_url/"):
            return {"uploadUrl": "https://store.test/x?sig=secret", "assetKey": "k/x.wav"}
        if url.endswith("/generated_creatives/"):
            return {"id": 77}
        if url.endswith("/media/voices/clone/"):
            if self.says:
                raise network.HttpError(self.says[0], url, json.dumps(self.says[1]))
            made = {"id": 501, "externalId": "AbCdEfGhIjKlMnOpQrSt", "name": more["payload"]["name"], "category": "cloned", "isStock": False}
            self.there.append(made)
            return made
        raise AssertionError(f"{method} {url} was not expected")

    def sent(self, end: str) -> list[dict]:
        return [more.get("payload") for method, url, more in self.calls if method == "POST" and url.endswith(end)]


def _kept(desk, **more):
    got = desk.keep({"run": _made(desk, **more), "item": "mira-voice"})
    assert got["ok"], got["errors"]
    return got


def _yes(got: dict, said: str = "Yes, use this voice, it is ours (yes, do it)") -> dict:
    return {"approve": {"estimate": got["estimate"]["digest"], "said": said}}


def test_a_kept_invented_voice_is_offered_as_a_voice_for_new_words(desk, monkeypatch):
    service = Service(monkeypatch)
    got = _kept(desk)
    step = _step(got)
    assert step["who"] == "person" and step["tool"] == "cast" and step["args"]["payload"] == {"voice": {"clone": True}} and step["fill"] == ["approve"]
    sample = files.voice(desk.ws, desk.board, "mira")
    gone, = got["estimate"]["leaves"]
    assert gone["file"].endswith(sample["file"]) and gone["sha256"] == sample["sha256"] and got["estimate"]["total_usd"] == 0
    assert sample["file"] in step["ask"] and "free" in step["ask"] and "speakers" in step["ask"], "what leaves, what it costs, and that they can say no"
    assert not service.sent("/media/voices/clone/") and not service.sent("/generated_creatives/"), "nothing left yet"


def test_the_yes_makes_the_voice_once_and_the_speaker_reads_with_it(desk, monkeypatch):
    service = Service(monkeypatch)
    offer = _kept(desk)
    got = desk.keep({"clone": True}, **_yes(offer))
    assert got["ok"], got["errors"]
    sent, = service.sent("/media/voices/clone/")
    assert sent["creativeId"] == 77 and sent["rightsAttested"] is True and sent["expectedCredits"] == 0 and "Mira" in sent["name"]
    held = files.voice(desk.ws, desk.board, "mira")
    assert held["voice_id"] == "501" and held["model"] == data.task("voice.clone")["default"] and held["described"] == HOARSE
    assert held["clone"]["workspace"] == "1234" and held["clone"]["said"] == "Yes, use this voice, it is ours (yes, do it)"
    paid, = plans.check(desk.ws, desk.plan([{"id": "vo", "job": "voice", "speaker": "mira", "text": "New words."}]))["paid"]
    assert paid["job"]["voice_id"] == "501" and paid["model"] == held["model"]
    again = desk.keep({"clone": True}, **_yes(offer))
    assert not again["ok"] and "501" in json.dumps(again["errors"]) and len(service.sent("/media/voices/clone/")) == 1


def test_another_voice_from_words_is_not_read_by_the_one_that_is_kept(desk, monkeypatch):
    Service(monkeypatch)
    assert desk.keep({"clone": True}, **_yes(_kept(desk)))["ok"]
    item = {"id": "line", "job": "voice", "speaker": "mira", "describe": "a bright quick voice", "text": LINE}
    assert voices.reader(desk.ws, {"id": desk.board}, item) == item
    paid, = plans.check(desk.ws, desk.plan([item]))["paid"]
    assert paid["model"] == data.task("voice.make")["default"] and "voice_id" not in paid["job"]


def test_a_recording_that_changed_after_the_yes_stays_here(desk, monkeypatch, tmp_path):
    service = Service(monkeypatch)
    (tmp_path / "x.wav").write_bytes(b"another one")
    with pytest.raises(ProviderRefused, match="changed"):
        library.clone_voice(tmp_path / "x.wav", sha256="0" * 64, name="Mira 1234")
    assert not service.calls


def test_a_lost_answer_does_not_make_a_second_voice(desk, monkeypatch):
    service = Service(monkeypatch)
    offer = _kept(desk)
    real = service.call

    def lost(method, url, **more):
        got = real(method, url, **more)
        if url.endswith("/media/voices/clone/"):
            raise TimeoutError("no answer")
        return got

    monkeypatch.setattr(network, "call", lost)
    got = desk.keep({"clone": True}, **_yes(offer))
    assert not got["ok"] and "again" in json.dumps(got["errors"]) and "voice_id" not in files.voice(desk.ws, desk.board, "mira")
    monkeypatch.setattr(network, "call", real)
    assert desk.keep({"clone": True}, **_yes(offer))["ok"]
    assert files.voice(desk.ws, desk.board, "mira")["voice_id"] == "501" and len(service.sent("/media/voices/clone/")) == 1


@pytest.mark.parametrize("approve", [None, {"estimate": "0" * 16, "said": "yes"}, {"estimate": "mine", "said": "no"}])
def test_nothing_leaves_without_a_yes_to_this_very_file(desk, monkeypatch, approve):
    service = Service(monkeypatch)
    offer = _kept(desk)
    if approve and approve["estimate"] == "mine":
        approve["estimate"] = offer["estimate"]["digest"]
    got = desk.keep({"clone": True}, **({"approve": approve} if approve else {}))
    assert not service.sent("/media/voices/clone/") and not service.sent("/generated_creatives/")
    assert "voice_id" not in files.voice(desk.ws, desk.board, "mira") and (approve is None or not got["ok"])


def test_a_standing_yes_of_an_account_is_no_word_about_whose_voice_it_is(desk, monkeypatch):
    service = Service(monkeypatch)
    _kept(desk)
    path = desk.top.path("accounts", desk.account, "account.json")
    desk.top.write_json(path, {**desk.top.read_json(path), "auto_approve_under": 5.0})
    got = desk.keep({"clone": True})
    assert _step(got)["who"] == "person" and not service.sent("/media/voices/clone/")


def test_a_short_sample_and_a_missing_key_are_told_without_an_offer(desk, monkeypatch, only_keys):
    only_keys({})
    got = _kept(desk)
    assert _step(got)["who"] == "agent" and "estimate" not in got, "no key, so there is nobody to offer it"
    refused = desk.keep({"clone": True})
    assert not refused["ok"] and "key" in json.dumps(refused["errors"]) and "speakers" in json.dumps(refused["errors"])
    Service(monkeypatch)
    short = desk.keep({"run": _made(desk, run_id="r_00000002", seconds=6.0), "item": "mira-voice"})
    assert short["ok"] and _step(short)["who"] == "agent" and any("10" in str(one) for one in short["warnings"])
    refused = desk.keep({"clone": True})
    assert not refused["ok"] and "10" in json.dumps(refused["errors"])


def test_a_member_whose_sample_was_read_by_a_ready_voice_is_offered_nothing(desk, monkeypatch):
    Service(monkeypatch)
    run_id = desk.run([{"id": "line", "job": "voice", "voice_id": "Jessica", "text": LINE}], {"line": _talk(12, 210)})
    got = desk.keep({"run": run_id, "item": "line"})
    assert got["ok"] and _step(got)["who"] == "agent" and "estimate" not in got
    assert not desk.keep({"clone": True})["ok"]


@pytest.mark.parametrize("status, body, words", [
    (403, {"code": "forbidden", "message": "voices.clone is not allowed"}, "may not make a voice"),
    (402, {"code": "insufficient_balance", "message": "Not enough", "quoted": 5}, "credits"),
    (409, {"code": "price_changed", "credits": 40, "message": "The price changed"}, "40 credits"),
    (422, {"code": "tool_input_invalid", "field": "creativeId", "message": "One speaker only"}, "One speaker only"),
    (503, {"code": "tool_unavailable", "message": "Down"}, "right now"),
    (404, {"detail": "Not Found"}, "right now"),
])
def test_a_no_of_the_service_says_what_to_do_instead(desk, monkeypatch, status, body, words):
    Service(monkeypatch, says=(status, body))
    got = desk.keep({"clone": True}, **_yes(_kept(desk)))
    said = json.dumps(got["errors"])
    assert not got["ok"] and words in said and "speakers" in said and "preset" in said
    assert "voice_id" not in files.voice(desk.ws, desk.board, "mira")


def test_a_real_person_needs_the_consent_and_the_yes(desk, monkeypatch, tmp_path):
    service = Service(monkeypatch)
    _real(desk)
    (tmp_path / "theo.wav").write_bytes(_wav(_talk(12, 120)))
    _consent(desk, "face", "voice")
    got = desk.keep(str(tmp_path / "theo.wav"), asset="theo", rights="mine")
    assert got["ok"], got["errors"]
    assert _step(got)["who"] == "agent" and "estimate" not in got, "it is offered for an invented voice only"
    offer = desk.keep({"clone": True}, asset="theo")
    assert _step(offer)["who"] == "person" and "Consent" in _step(offer)["ask"]
    _consent(desk, "face")
    refused = desk.keep({"clone": True}, asset="theo", **_yes(offer))
    assert not refused["ok"] and not service.sent("/media/voices/clone/") and not service.sent("/generated_creatives/")
    _consent(desk, "face", "voice")
    assert desk.keep({"clone": True}, asset="theo", **_yes(offer))["ok"]
    assert files.voice(desk.ws, desk.board, "theo")["voice_id"] == "501"


def test_a_voice_that_is_only_a_recording_reads_nothing(monkeypatch):
    monkeypatch.setattr(network, "call", lambda *a, **k: {"id": 9, "externalId": "clone_0123abcd", "category": "cloned", "name": "x"})
    openclips_api._VOICE_ID_CACHE.clear()
    with pytest.raises(ProviderRefused, match="only a recording"):
        openclips_api.resolve_voice("https://api.test", {"X-Auth-Token": "t"}, "1", "9")


# --- whose voice an unknown id is ------------------------------------------------------------------------

STRANGER = {"id": "vo", "job": "voice", "voice_id": "288", "text": "New words for a film."}


def test_a_clone_of_the_workspace_is_asked_about(desk, monkeypatch):
    Service(monkeypatch, there=[{"id": 288, "externalId": "ZzYyXxWwVvUuTtSsRrQq", "name": "Voice of Theo", "category": "cloned"}])
    for voice in ("288", "ZzYyXxWwVvUuTtSsRrQq"):
        got = _check(desk, desk.plan([{**STRANGER, "voice_id": voice}]), dry_run=True)
        asked, = [one for one in got["warnings"] if isinstance(one, dict) and one.get("code") == "voice_of_whom"]      # and the plan of yesterday still goes on
        assert "Voice of Theo" in asked["message"] and "`person`" in asked["message"] and "`speaker`" in asked["message"]
        assert not [one for one in got["errors"] if one["field"] == "items[0].voice_id"]
    _consent(desk, "voice")
    got = _check(desk, desk.plan([{**STRANGER, "person": "theo"}]), dry_run=True)
    assert not [one for one in got["errors"] if one["field"] == "items[0].voice_id"]


def test_an_invented_speaker_does_not_lend_a_name_to_somebody_elses_clone(desk, monkeypatch):
    Service(monkeypatch, there=[{"id": 288, "externalId": "ZzYyXxWwVvUuTtSsRrQq", "name": "Voice of Theo", "category": "cloned"}])
    got = _check(desk, desk.plan([{**STRANGER, "speaker": "mira"}]), dry_run=True)
    assert any(one["field"] == "items[0].voice_id" for one in got["errors"])


@pytest.mark.parametrize("more", [{}, {"speaker": "mira"}])
def test_the_kept_voice_of_a_real_person_is_read_under_their_name(desk, tmp_path, more):
    _real(desk)
    _consent(desk, "face", "voice")
    (tmp_path / "theo.wav").write_bytes(_wav(_talk(12, 120)))
    assert desk.keep({"file": str(tmp_path / "theo.wav"), "voice_id": "288"}, asset="theo", rights="mine")["ok"]
    fault, = _check(desk, desk.plan([{**STRANGER, **more}]), dry_run=True)["errors"]
    assert fault["field"] == "items[0].voice_id" and "`theo`" in fault["fix"]
    for right in ({"speaker": "theo"}, {"person": "theo"}):
        assert not _check(desk, desk.plan([{**STRANGER, **right}]), dry_run=True)["errors"]
    _real(desk, "ana")
    _consent(desk, "face", "voice", who="ana")
    for other in ({"speaker": "ana"}, {"person": "ana"}):
        assert "`theo`" in _check(desk, desk.plan([{**STRANGER, **other}]), dry_run=True)["errors"][0]["fix"]


def test_a_voice_of_the_catalogue_is_no_question_and_a_kept_one_is_answered(desk, monkeypatch):
    service = Service(monkeypatch)
    got = _check(desk, desk.plan([STRANGER]), dry_run=True)
    assert got["ok"] and not [one for one in got["warnings"] if "whose" in str(one).lower()]
    assert desk.keep({"clone": True}, **_yes(_kept(desk)))["ok"]
    calls = len(service.calls)
    assert not voices.strangers(desk.ws, plan := desk.plan([{**STRANGER, "voice_id": "501"}]), plans.check(desk.ws, plan))[0]
    assert len(service.calls) == calls, "whose voice it is stands in the Cast, so nobody is asked"


def test_without_a_key_or_an_answer_the_question_is_a_word_and_no_stop(desk, monkeypatch, only_keys):
    only_keys({})
    got = _check(desk, desk.plan([STRANGER]), dry_run=True)
    assert not got["errors"] and any("whose voice" in str(one).lower() for one in got["warnings"])
    assert not any("whose voice" in str(one).lower() for one in _check(desk, desk.plan([{**STRANGER, "voice_id": "Jessica"}]), dry_run=True)["warnings"])
    monkeypatch.setattr(library, "configured", lambda: True)
    monkeypatch.setattr(library, "cloned", lambda ids: (_ for _ in ()).throw(TimeoutError("slow")))
    errors, warnings = voices.strangers(desk.ws, plan := desk.plan([STRANGER]), plans.check(desk.ws, plan))
    assert not errors and len(warnings) == 1
    monkeypatch.setattr(library, "cloned", lambda ids: {})
    plan = desk.plan([{**STRANGER, "voice_id": "AbCdEfGhIjKlMnOpQrSt", "model": "eleven-v4"}])
    errors, warnings = voices.strangers(desk.ws, plan, plans.check(desk.ws, plan))
    assert not errors and len(warnings) == 1, "a voice of another account is not known here"


# --- the whole way ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("language, line", [("en", LINE), ("sr", SRPSKI)])
def test_from_the_words_to_a_voice_over_with_one_paid_yes(desk, monkeypatch, language, line):
    """Every call after the first is the `next` of the answer before it, with only what the person says filled in."""
    service, sent = Service(monkeypatch), []
    monkeypatch.setattr(openclips_api, "live_quotes", lambda asks, until: [{"why": "unreachable", "said": "a test"} for _ in asks])
    monkeypatch.setattr(openclips_api, "payer", lambda until, before=None: None)
    monkeypatch.setattr(openclips_api, "submit", lambda record, request, folder, told=None: sent.append(request) or {"creative_id": str(len(sent)), "workspace_id": "1234"})

    def collect(record, handle, dest):
        wav = _wav(_talk(12, 100 + 40 * int(handle["creative_id"]), seed=int(handle["creative_id"])))
        if record["makes"]["format"] == "wav":
            dest.write_bytes(wav)
        else:
            source = dest.parent / "sound.wav"
            source.write_bytes(wav)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=360x640:r=24:d=12", "-i", str(source), "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-f", "mp4", str(dest)], check=True)
        return {"state": "done", "usage": {}, "format": record["makes"]["format"]}

    monkeypatch.setattr(openclips_api, "collect", collect)

    def follow(answer, said=None, **more):
        assert answer["ok"], answer["errors"]
        step = answer["next"]
        args = {**step["args"], **more}
        if said:
            args["approve"] = {"estimate": answer["estimate"]["digest"], "said": said}
        return tools.call(desk.top, step["tool"], {"account": desk.account, **args})

    checked = follow(desk.keep({"describe": HOARSE, "line": line, "language": language, "takes": 2}))
    assert checked["next"]["tool"] == "generate" and checked["next"]["who"] == "person"
    now = follow(checked, "Yes, make both")
    for _ in range(12):
        corekit.work(desk.top)
        if now["next"]["tool"] == "cast":
            break
        now = follow(now)
    step = now["next"]
    assert step["who"] == "person" and step["fill"] and len(sent) == 2
    voice = {**step["args"]["payload"]["voice"], **({"take": "r1-b"} if step["fill"] == ["payload.voice.take"] else {"item": "mira-voice-2"})}
    kept = follow(now, payload={"voice": voice})
    assert kept["voice"]["described"] == HOARSE and 170 < kept["voice"]["pitch_hz"] < 190, "the second one, at about 180 Hz"
    made = follow(kept, "Yes, it is nobody's voice (yes, do it)")
    assert made["voice"]["voice_id"] == "501" and service.sent("/media/voices/clone/")[0]["language"] == language
    film = desk.plan([{"id": "vo", "job": "voice", "speaker": "mira", "text": "New words."}])
    row, = _check(desk, film)["estimate"]["rows"]
    assert row["model"] == data.task("voice.clone")["default"]
