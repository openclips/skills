"""An Agent Tool that needs several paid requests under one yes (ADR-0017, section 8). The tool here is made up: it reads a
page, draws a picture from its photo, and makes a clip that starts on that picture."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import given, network
from adapters.providers import openclips_api
from core import agent_tools, data, jobs, workspace
from tests import corekit

pytestmark = pytest.mark.live_prices
YES, PAGE = "yes, make it", "https://shop.example.com/mug"
STILL, FILM = "openclips-nano-banana-pro", "openclips-seedance-2.6"


def picture(shade: int) -> bytes:
    return cv2.imencode(".png", np.full((320, 180, 3), shade, np.uint8))[1].tobytes()


class Service:
    """The hosted service: a price for each model, and an answer that can fail."""

    def __init__(self, clip: bytes):
        self.clip, self.prices, self.paid, self.uploads, self.fails, self.bodies = clip, {"image": 11, "video": 125}, [], [], set(), []
        self.keys, self.silent, self.bills = [], False, {}

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("/api/auth/me/"):
            return self._say({"workspaces": [{"id": 42}]})
        if url.endswith("/presigned_upload_url/"):
            return self._say({"uploadUrl": "https://put.example.com/x", "publicUrl": f"https://cdn.example.com/in{len(self.uploads)}", "assetKey": "k/1"})
        if method == "PUT":
            self.uploads.append(data)
            return 200, {}, b""
        kind = "video" if body and "seedance" in str(body.get("model")) else "image"
        if url.endswith("/preview_cost/") and self.silent:
            return self._say({"detail": "try later"}, 503)
        if url.endswith("/preview_cost/"):
            return self._say({"tokenCost": self.prices[kind], "currentBalance": 900, "sufficient": True, "upTo": False})
        if "/generate/" in url:
            self.paid.append(kind)
            self.bodies.append(body)
            self.keys.append(headers["Idempotency-Key"])
            return self._say({"id": 100 + len(self.paid), "actionStatus": "processing"}, 202)
        if "/generated_creatives/" in url:
            kind = self.paid[int(url.rstrip("/").rsplit("/", 1)[1]) - 101]
            if kind in self.fails:
                return self._say({"actionStatus": "failed", "error": "the model refused", "aiGenerationTokenCost": 0})
            return self._say({"actionStatus": "success", f"{kind}Url": f"https://cdn.example.com/{kind}", "aiGenerationTokenCost": self.bills.get(kind, self.prices[kind])})
        if url.startswith("https://cdn.example.com/"):
            return 200, {}, self.clip if url.endswith("video") else picture(120)
        raise AssertionError(f"no fake for {method} {url}")

    @staticmethod
    def _say(body, status=200):
        return status, {}, json.dumps(body).encode()


class Ad:
    """The made-up work: what it reads, what each step asks for, and how the end is made."""
    looks: list[str] = []
    words = "a mug"

    @classmethod
    def look(cls, link):
        cls.looks.append(link)
        if "gone" in link:
            raise given.Unusable("the page is not there", "Look at the address.")
        return json.dumps({"words": cls.words}).encode()

    @staticmethod
    def take(blob, options, takes):
        return {"blob": blob, "ending": "json", "kind": "page", "gives": ("mp4",), "name": "mug", "facts": json.loads(blob),
                "files": {"photo.png": picture(60)}}

    @staticmethod
    def request(step, taken, options):
        words = f"{step} of {taken['facts']['words']}"
        if step == "still":
            return {"prompt": words, "shape": "9:16", "pictures": [{"input": "photo.png"}]}
        return {"prompt": words, "shape": "9:16", "seconds": 4, "resolution": "720p", "frame": {"from": "still"}}

    @staticmethod
    def finish(source, answer, options, ending):
        return {"blob": answer["clip"], "ending": ending, "suffix": "ad", "measured": {"still": len(answer.get("still", b""))}, "said": ["Made."], "warnings": [], "also": []}


@pytest.fixture(scope="module")
def clip(tmp_path_factory) -> bytes:
    path = tmp_path_factory.mktemp("clip") / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=180x320:rate=24", "-t", "1", "-pix_fmt", "yuv420p", str(path)],
                   check=True, stdin=subprocess.DEVNULL)
    return path.read_bytes()


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys, clip):
    tool = {"slug": "made-up", "title": {"en": "Made up"}, "does": {"en": "x"}, "work": "ad", "paid_options": ["mood"], "limits": {"with_price": "Look at it."},
            "input": [{"name": "link", "type": "link", "required": True, "what": "x"}],
            "options": [{"name": "mood", "type": "string", "required": False, "default": "calm", "what": "x"},
                        {"name": "output", "type": "path", "required": False, "what": "x"}],
            "models": {"first": FILM, "fallback": None},
            "steps": [{"id": "still", "does": "image", "model": STILL, "needs": [], "what": "the first picture"},
                      {"id": "clip", "does": "video", "model": FILM, "needs": ["still"], "what": "the clip"}]}
    monkeypatch.setattr(data, "agent_tool", lambda slug: tool)
    monkeypatch.setitem(agent_tools.WORK, "ad", Ad)
    monkeypatch.setattr(Ad, "looks", [])
    monkeypatch.setattr(Ad, "words", "a mug")
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    service = Service(clip)
    monkeypatch.setattr(network, "request", service)
    ws = corekit.stage(tmp_path / "ws")
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws) if ws.host.waiting else None)
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(home)

    def call(link=PAGE, wait=20.0, **args):
        return agent_tools.call(ws, "made-up", {"link": link, **args}, wait_s=wait)
    yield type("Desk", (), {"service": service, "ws": ws, "home": home, "tool": tool, "call": staticmethod(call)})
    openclips_api.clear_cache()


def test_one_yes_covers_both_steps_and_the_second_starts_on_the_first(desk):
    asked = desk.call()
    assert asked["state"] == "estimate", asked
    assert [row["credits"] for row in asked["estimate"]["rows"]] == [11, 125] and desk.service.paid == [] == desk.service.uploads
    ask = asked["next"]["ask"]
    assert "at most ⚡136" in ask and "the first picture ⚡11, the clip ⚡125" in ask and "photo.png goes to openclips_api" in ask and "Look at it." in ask
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "done", out
    assert desk.service.paid == ["image", "video"] and Path(out["files"][0]) == desk.home / "mug-ad.mp4" and "⚡136, $1.70 was charged for 2 steps" in out["did"]
    assert desk.service.uploads[0] == picture(60) and picture(120) in desk.service.uploads[1:]   # the clip starts on what the first step made
    again = desk.call()
    assert again["state"] == "done" and "nothing was charged now" in again["did"] and len(desk.service.paid) == 2


def test_a_yes_to_other_words_or_to_an_old_sum_pays_nothing(desk):
    asked = desk.call()
    for said in ("no", "not yet", '<the person\'s own words>'):
        assert desk.call(approve=asked["estimate"]["digest"], said=said)["ok"] is False
    desk.service.prices["video"] = 130
    openclips_api.clear_cache()
    kept = next(desk.ws.path("agent-tools").glob("u_*/prices.json"))
    kept.unlink()
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "estimate" and "named another Estimate" in out["next"]["ask"] and "⚡141" in out["next"]["ask"] and desk.service.paid == []


def test_a_step_that_fails_ends_the_run_and_the_rest_needs_a_new_yes(desk):
    digest = desk.call()["estimate"]["digest"]
    desk.service.fails = {"video"}
    out = desk.call(approve=digest, said=YES)
    assert agent_tools.code(out) == 1 and "the clip was not made" in out["did"] and "$0.14" in out["did"] and Path(out["files"][0]).read_bytes() == picture(120)
    desk.service.fails = set()
    for args in ({}, {"approve": digest, "said": YES}):   # the old yes is used up
        rest = desk.call(**args)
        assert rest["state"] == "estimate" and [row["credits"] for row in rest["estimate"]["rows"]] == [125]
        assert "the first picture is made" in rest["next"]["ask"] and "for one step" in rest["next"]["ask"]
    assert desk.service.paid == ["image", "video"]
    assert desk.call(approve=rest["estimate"]["digest"], said=YES)["state"] == "done" and desk.service.paid == ["image", "video", "video"]


def test_a_first_step_that_fails_starts_nothing_after_it(desk):
    digest, desk.service.fails = desk.call()["estimate"]["digest"], {"image"}
    out = desk.call(approve=digest, said=YES)
    assert "the first picture was not made, and nothing after it was started" in out["did"] and desk.service.paid == ["image"]
    assert len(desk.call()["estimate"]["rows"]) == 2


def test_the_sum_of_the_yes_is_a_ceiling_also_when_a_later_step_got_dearer(desk, monkeypatch):
    digest = desk.call()["estimate"]["digest"]
    monkeypatch.setattr(jobs, "FRESH_S", 0.0)
    real = Service.__call__

    def dearer(self, method, url, **more):
        if len(self.paid) == 1:
            self.prices["video"] = 200
        return real(self, method, url, **more)
    monkeypatch.setattr(Service, "__call__", dearer)
    out = desk.call(approve=digest, said=YES)
    assert out["state"] == "estimate" and desk.service.paid == ["image"], out
    assert "above the yes" in out["next"]["ask"] and [row["credits"] for row in out["estimate"]["rows"]] == [200]


def test_a_cheaper_step_is_charged_less_and_the_yes_still_reaches(desk, monkeypatch):
    digest = desk.call()["estimate"]["digest"]
    real = Service.__call__

    def cheaper(self, method, url, **more):
        if len(self.paid) == 1:
            self.prices["video"] = 100
        return real(self, method, url, **more)
    monkeypatch.setattr(Service, "__call__", cheaper)
    assert desk.call(approve=digest, said=YES)["state"] == "done" and desk.service.paid == ["image", "video"]


def test_a_call_that_runs_out_of_time_goes_on_with_the_same_yes_and_says_the_whole_sum(desk):
    digest = desk.call()["estimate"]["digest"]
    first = desk.call(approve=digest, said=YES, wait=-1.0)
    assert first["state"] == "running" and agent_tools.code(first) == agent_tools.WAITS and "the first picture is paid" in first["did"]
    corekit.work(desk.ws)
    assert desk.call(wait=-1.0)["state"] == "running"
    corekit.work(desk.ws)
    last = desk.call()
    assert last["state"] == "done" and "$1.70 was charged for 2 steps" in last["did"]
    assert "nothing was charged now" in desk.call()["did"]


@pytest.mark.parametrize("stands", [-1.0, 0.0])
def test_a_yes_that_is_too_old_or_from_the_future_pays_nothing(desk, monkeypatch, stands):
    half(desk)
    if stands:
        monkeypatch.setattr(agent_tools, "YES_S", stands)
    else:
        monkeypatch.setattr(agent_tools.workspace, "age", lambda _at: -5.0)
    late = desk.call()
    assert late["state"] == "estimate" and [row["credits"] for row in late["estimate"]["rows"]] == [125] and desk.service.paid == ["image"]


def test_a_page_is_read_once_so_the_yes_counts_for_what_was_shown(desk, monkeypatch):
    digest = desk.call()["estimate"]["digest"]
    monkeypatch.setattr(Ad, "words", "another thing")
    assert desk.call(PAGE + "#reviews", approve=digest, said=YES)["state"] == "done"
    assert Ad.looks == [PAGE] and all("a mug" in str(body) for body in desk.service.bodies)


def test_a_link_that_is_none_or_leads_nowhere_costs_nothing(desk):
    for bad in ("mug.png", "https://", "file:///etc/hosts", "https://me:secret@shop.example.com/", "https://shop.example.com/a\nb", "https://x.y/" + "a" * 3000):
        out = desk.call(bad)
        assert "starting with https" in out["errors"][0]["rule"] and "secret" not in json.dumps(out)
    assert desk.call(" https://shop.example.com/öl kanne ")["state"] == "estimate" and Ad.looks == ["https://shop.example.com/%C3%B6l%20kanne"]
    assert "not there" in desk.call("https://shop.example.com/gone")["errors"][0]["rule"] and desk.service.paid == []


def test_an_uncertain_step_stops_what_comes_after_it(desk, monkeypatch):
    digest, real = desk.call()["estimate"]["digest"], Service.__call__

    def lost(self, method, url, **more):
        out = real(self, method, url, **more)
        if "/generate/" in url and "preview" not in url and self.paid == ["image"]:
            raise TimeoutError("the line went dead")
        return out
    monkeypatch.setattr(Service, "__call__", lost)
    out = desk.call(approve=digest, said=YES)
    assert out["next"]["tool"] == "job" and "settle" in str(out["next"]["args"]), out
    assert desk.call(approve=digest, said=YES)["state"] == "stopped" and desk.service.paid == ["image"]


def test_a_step_that_may_fail_holds_no_finished_file_back_and_is_not_asked_for_again(desk, monkeypatch):
    desk.tool["steps"][1]["may_fail"] = True
    monkeypatch.setattr(Ad, "finish", staticmethod(lambda source, answer, options, ending: {
        "blob": answer["still"] + bytes([len(answer)]), "ending": ending, "suffix": "ad", "measured": {}, "said": [" and ".join(sorted(answer))], "warnings": [], "also": []}))
    asked = desk.call()
    assert "When the clip cannot be made, you get the rest all the same" in asked["next"]["ask"]
    desk.service.fails = {"video"}
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "done" and out["did"].endswith("still") and "$0.14 was charged" in out["did"] and desk.service.paid == ["image", "video"]
    desk.service.fails = set()
    assert desk.call()["state"] == "done" and desk.service.paid == ["image", "video"]


def test_a_tool_that_says_little_gets_a_question_that_is_read_once(desk, monkeypatch):
    real = Ad.take
    monkeypatch.setattr(Ad, "take", staticmethod(lambda *args: {**real(*args), "short": {"makes": "for a clip of 4 seconds.", "leaves": "The photo leaves only after your yes."}}))
    ask = desk.call()["next"]["ask"]
    assert ask == "Made up, mug: at most ⚡136 ($1.70) for a clip of 4 seconds. Before you say yes, know this: Look at it. The photo leaves only after your yes. Go ahead?"
    desk.service.silent = True   # what a person has to know of the money is said all the same
    monkeypatch.setattr(jobs, "FRESH_S", 0.0)
    openclips_api.clear_cache()
    assert "could not be read" in desk.call()["next"]["ask"]
    who = {"id": "42", "or": [{"id": "77"}]}
    use = object.__new__(agent_tools._Several)
    assert "The same key can also pay from 77" in use._payer_in_doubt([{"model": FILM, "workspace": who}], []) and use._payer_in_doubt([{"model": FILM, "workspace": {"id": "42"}}], []) == ""


def go_on(out: dict, call, until) -> dict:
    """The same call again until something has happened. How far one short call comes depends on how busy this computer is."""
    for _ in range(60):
        if until():
            return out
        agent_tools.time.sleep(0)   # the workers are processes of their own. Here they run only while something sleeps
        if not until():
            out = call()
    raise AssertionError(f"it never came that far: {out}")


def looked_at(desk, monkeypatch, between: bool = False) -> None:
    """The made-up tool gets a step that may fail and only looks at the first picture: as its last step, or `between` the two
    that make the film."""
    real, steps = Ad.request, desk.tool["steps"]
    extra = {"id": "second", "does": "image", "model": STILL, "needs": ["still"], "what": "the second look", "may_fail": True}
    desk.tool["steps"] = [steps[0], extra, steps[1]] if between else [steps[0], extra]
    monkeypatch.setattr(Ad, "request", staticmethod(lambda step, taken, options: {"prompt": "look", "shape": "9:16", "pictures": [{"from": "still"}]} if step == "second"
                                                    else real(step, taken, options)))
    monkeypatch.setattr(Ad, "finish", staticmethod(lambda source, answer, options, ending: {
        "blob": answer.get("clip", answer["still"]), "ending": ending, "suffix": "ad", "measured": {}, "said": [" and ".join(sorted(answer))], "warnings": [], "also": []}))


def test_a_look_that_never_ends_holds_the_paid_file_back_for_a_time_only(desk, monkeypatch):
    looked_at(desk, monkeypatch)
    real = Service.__call__
    monkeypatch.setattr(Service, "__call__", lambda self, method, url, **more: self._say({"actionStatus": "processing"}) if url.rstrip("/").endswith("/generated_creatives/102")
                        else real(self, method, url, **more))
    out = go_on(desk.call(approve=desk.call()["estimate"]["digest"], said=YES, wait=0.5), lambda: desk.call(wait=0.5), lambda: len(desk.service.paid) == 2)
    assert out["state"] == "running" and Path(out["files"][0]).read_bytes() == picture(120) and out["files"][0] in out["did"], out
    assert "5 minutes at most" in out["next"]["why"] and agent_tools.code(out) == agent_tools.WAITS
    monkeypatch.setattr(agent_tools, "EXTRA_S", -1.0)
    out = desk.call(wait=0.5)
    assert out["state"] == "done" and out["did"].endswith("still") and desk.service.paid == ["image", "image"], out
    assert any("not known yet whether the second look was charged, at most $0.14" in one for one in out["warnings"])
    monkeypatch.setattr(Service, "__call__", real)   # and when it ends all the same, the same call has it
    monkeypatch.setattr(jobs, "TAKE_UP_S", -1.0)
    monkeypatch.setattr(agent_tools, "EXTRA_S", 300.0)
    assert desk.call()["did"].endswith("second and still") and desk.service.paid == ["image", "image"]


def test_what_a_lost_look_may_have_cost_counts_before_the_next_step_is_paid(desk, monkeypatch):
    looked_at(desk, monkeypatch, between=True)
    monkeypatch.setattr(jobs, "FRESH_S", 0.0)
    real = Service.__call__

    def lost(self, method, url, **more):
        out = real(self, method, url, **more)
        if "/generate/" in url and "preview" not in url and self.paid == ["image", "image"]:
            self.prices["video"] = 130   # 11 + 130 is under the yes to 147, and with the 11 that may be charged it is above
            raise TimeoutError("the line went dead")
        return out
    monkeypatch.setattr(Service, "__call__", lost)
    asked = desk.call()
    assert "at most ⚡147" in asked["next"]["ask"]
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "estimate" and desk.service.paid == ["image", "image"] and "$0.28 of the $1.84 from the last yes are paid or held" in out["next"]["ask"], out


def test_a_look_that_fails_before_a_paid_step_does_not_end_the_yes(desk, monkeypatch):
    looked_at(desk, monkeypatch, between=True)
    real = Service.__call__

    def fails(self, method, url, **more):
        if url.rstrip("/").endswith("/generated_creatives/102"):
            return self._say({"actionStatus": "failed", "error": "nothing to see", "aiGenerationTokenCost": 0})
        return real(self, method, url, **more)
    monkeypatch.setattr(Service, "__call__", fails)
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    assert out["state"] == "done" and out["did"].endswith("clip and still") and desk.service.paid == ["image", "image", "video"], out


def test_a_step_that_these_options_do_not_need_has_no_price(desk, monkeypatch):
    real = Ad.request
    monkeypatch.setattr(Ad, "request", staticmethod(lambda step, taken, options: None if step == "still" else {**real("still", taken, options), "seconds": 4, "resolution": "720p"}))
    desk.tool["steps"][1]["needs"] = []
    assert [row["take"] for row in desk.call()["estimate"]["rows"]] == ["clip-t1"]


def test_the_gate_reads_the_steps_of_a_data_file():
    from tools import agent_tools as made
    source = next((made.ROOT / made.DRAFTS).glob("*.yaml"), None)
    if source is None:
        pytest.skip("no draft is in this repository")
    import yaml
    tool = yaml.safe_load(source.read_text(encoding="utf-8"))
    tool["steps"] = [{"id": "still", "does": "image", "model": STILL, "needs": [], "what": "the first picture"},
                     {"id": "clip", "does": "video", "model": FILM, "needs": ["still"], "what": "the clip"}]
    assert made.wrong(tool, made.FIELDS, "file") == [] and "One yes covers every step" in made.skill(tool)
    look = {"most": 2, "word": "frame", "why": "because"}
    tool["steps"][0]["look"] = look
    text = made.skill(tool)
    assert made.wrong(tool, made.FIELDS, "file") == [] and "`state: look`" in text and "at most 2 tries" in text and "or for your look" in text
    assert "How to make it good" not in made.skill({**tool, "how": []}) and "## How to make it good\n1. Look first." in made.skill({**tool, "how": ["Look first."]})


# --- what a review found on 25 December 2026: a yes that reached too far ------------------------------------

def half(desk) -> str:
    """The first step is paid and made, and the call that paid it ran out of time."""
    digest = desk.call()["estimate"]["digest"]
    assert desk.call(approve=digest, said=YES, wait=-1.0)["state"] == "running"
    corekit.work(desk.ws)
    assert desk.service.paid == ["image"]
    return digest


@pytest.mark.parametrize("said", ["no, stop", "not now", "cancel it"])
def test_a_refusal_ends_a_yes_that_stands(desk, said):
    digest = half(desk)
    assert desk.call(approve=digest, said=said)["ok"] is False and desk.service.paid == ["image"]
    assert desk.call()["state"] == "estimate" and desk.service.paid == ["image"]   # also for the calls after it


def test_a_yes_to_another_estimate_does_not_wake_the_one_that_stands(desk):
    half(desk)
    out = desk.call(approve="0123456789abcdef", said=YES)
    assert out["state"] == "estimate" and desk.service.paid == ["image"] and "named another Estimate" in out["next"]["ask"]


def test_a_later_step_is_not_paid_at_a_price_that_nobody_could_read(desk, monkeypatch):
    half(desk)
    monkeypatch.setattr(jobs, "FRESH_S", 0.0)
    desk.service.silent = True
    out = desk.call()
    assert out["state"] == "estimate" and "cannot be read now" in out["next"]["ask"] and desk.service.paid == ["image"]


def test_a_later_step_is_not_paid_by_another_workspace(desk, monkeypatch):
    half(desk)
    monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", "77")
    openclips_api.clear_cache()
    out = desk.call()
    assert out["state"] == "estimate" and "Another workspace" in out["next"]["ask"] and desk.service.paid == ["image"]


def test_a_later_step_that_asks_for_something_else_needs_a_new_yes(desk, monkeypatch):
    half(desk)
    real = Ad.request
    monkeypatch.setattr(Ad, "request", staticmethod(lambda step, taken, options: {**real(step, taken, options), "prompt": "something else"}))
    out = desk.call()
    assert out["state"] == "estimate" and "no longer what the yes was given to" in out["next"]["ask"] and desk.service.paid == ["image"]


def test_a_yes_that_was_too_small_does_not_come_back_when_the_price_falls(desk, monkeypatch):
    half(desk)
    monkeypatch.setattr(jobs, "FRESH_S", 0.0)
    desk.service.prices["video"] = 200
    assert "above the yes" in desk.call()["next"]["ask"]
    desk.service.prices["video"] = 125
    assert desk.call()["state"] == "estimate" and desk.service.paid == ["image"]


def test_a_yes_that_paid_nothing_yet_pays_nothing_in_a_plain_call(desk, monkeypatch):
    digest, pay = desk.call()["estimate"]["digest"], jobs.pay
    monkeypatch.setattr(jobs, "pay", lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))   # the call is killed right after it kept the yes
    with pytest.raises(KeyboardInterrupt):
        desk.call(approve=digest, said=YES)
    monkeypatch.setattr(jobs, "pay", pay)
    assert desk.call()["state"] == "estimate" and desk.service.paid == []


def test_a_new_take_of_a_step_has_a_key_of_its_own(desk):
    digest, desk.service.fails = desk.call()["estimate"]["digest"], {"image"}
    for _ in range(3):
        desk.call(approve=digest, said=YES)
        digest = desk.call()["estimate"]["digest"]
    assert len(desk.service.keys) == len(set(desk.service.keys)) == 3


def test_a_page_that_is_read_again_sends_its_new_photo(desk, monkeypatch):
    desk.call()
    monkeypatch.setattr(agent_tools, "READ_S", -1.0)
    monkeypatch.setattr(Ad, "words", "a red mug")
    take = Ad.take
    monkeypatch.setattr(Ad, "take", staticmethod(lambda *a: {**take(*a), "files": {"photo.png": picture(200)}}))
    digest = desk.call()["estimate"]["digest"]
    monkeypatch.setattr(agent_tools, "READ_S", 86_400.0)
    assert desk.call(approve=digest, said=YES)["state"] == "done"
    assert desk.service.uploads[0] == picture(200) and "a red mug" in str(desk.service.bodies[0]) and len(Ad.looks) == 2


def test_a_file_of_a_step_that_was_changed_or_is_gone_is_not_sent_on(desk):
    half(desk)
    still = next(desk.ws.path("agent-tools").glob("u_*/made/still-t1.png"))
    kept = still.read_bytes()
    still.write_bytes(picture(1))
    out = desk.call()
    assert out["state"] == "estimate" and "made again" in out["next"]["ask"] and len(out["estimate"]["rows"]) == 2 and desk.service.paid == ["image"]
    still.unlink()
    assert desk.call()["state"] == "estimate"
    still.write_bytes(kept)
    assert desk.call()["state"] == "estimate"   # the yes has ended


def test_every_answer_says_what_this_call_paid(desk, monkeypatch):
    digest, real = desk.call()["estimate"]["digest"], Service.__call__
    monkeypatch.setattr(jobs, "FRESH_S", 0.0)

    def dearer(self, method, url, **more):
        self.prices["video"] = 200 if self.paid else 125
        return real(self, method, url, **more)
    monkeypatch.setattr(Service, "__call__", dearer)
    out = desk.call(approve=digest, said=YES)
    assert out["state"] == "estimate" and "$0.14 was paid by this call, for the first picture" in out["did"] and "nothing was paid" not in out["did"].lower()


def test_a_bill_above_the_yes_is_said_and_counts_for_the_ceiling(desk):
    desk.service.bills = {"video": 260}
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    assert out["state"] == "done" and any("$3.39" in one and "$1.70" in one for one in out["warnings"])


def test_a_first_step_that_was_billed_higher_leaves_less_for_the_second(desk):
    desk.service.bills = {"image": 30}
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    assert out["state"] == "estimate" and "above the yes" in out["next"]["ask"] and desk.service.paid == ["image"]


def test_a_name_from_a_page_stays_in_the_folder(desk, monkeypatch):
    take = Ad.take
    monkeypatch.setattr(Ad, "take", staticmethod(lambda *a: {**take(*a), "name": "../../Dr. Smith 2.0"}))
    out = desk.call(approve=desk.call()["estimate"]["digest"], said=YES)
    assert Path(out["files"][0]) == desk.home / "Dr Smith 20-ad.mp4"


@pytest.mark.parametrize("said, yes", [
    ("please stop", False), ("wait", False), ("ok, wait a moment", False), ("nein", False), ("Sorry, not now", False), ("molim te nemoj", False),
    ("later", False), ("I don't want it", False), ("noch nicht", False), ("ahora no", False), ("neću", False), ("ok, no", False), ("ok", True),
    ("ok, no problem", True), ("hmm, ok", True), ("nope, too expensive", False), ("hmm, no", False), ("ich will nicht", False), ("no quiero", False), ("No. Too expensive.", False), ("Stop. Not this one", False), ("never mind", False), ("Don’t do it", False), ("¡No!", False), ("not sure", False), ("mejor no", False), ("jetzt nicht", False), ("još ne", False), ("maybe tomorrow", False), ("yes, not a problem", True), ("¡Sí!", True), ("ok but not now", False), ("Yes. No problem.", True), ("okay, no worries", True), ("ok, don't wait", True), ("ok, no hay problema", True), ("ok, nemoj čekati", True), ("yes, no problem", True), ("ok go", True), ("nothing against it, go ahead", True), ("da, može", True), ("sí, adelante", True),
    ("I do not approve", False), ("I don't agree with this", False), ("how much?", False), ("How much does it cost", False), ("Absolutely not", False), ("what is this for?", False), ("I'm unsure", False),
    ("yes, but not yet", False), ("ok, how much is it?", False), ("sure, but do not start today", False), ("we can't approve that", False), ("looks good, but I am not ready", False), ("let me check first", False),
    ("nisam siguran", False), ("koliko košta?", False), ("Koliko je to", False), ("ne odobravam", False), ("ma nema šanse", False), ("ja se ne slažem", False), ("da, ali ne sad", False), ("mi ovo ne plaćamo, ne treba", False),
    ("no estoy seguro", False), ("¿cuánto cuesta?", False), ("ich bin nicht einverstanden", False), ("was kostet das?", False), ("je ne suis pas d'accord", False), ("non sono sicuro", False),
    ("yes, but do not add music", False), ("yes, but do not add music (yes, do it)", True), ("ok, and don't spend more than five dollars", True), ("why not", True), ("zašto da ne", True), ("da, ne treba muzika", False), ("da, ne treba muzika (yes, do it)", True), ("yes, can you start with the second one?", False), ("yes, can you start with the second one? (yes, do it)", True),
    ("looks good, make it", True), ("it is not expensive, go ahead", True), ("I can't wait, make it", True), ("isprati sve i uradi", False), ("isprati sve i uradi (yes, do it)", True),
    ("I disapprove", False), ("Yes to the preview, but don't spend any money.", False), ("ok, but do not pay for it", False), ("da li da platim?", False), ("može li jeftinije", False), ("yes, cancel it", False), ("go ahead and cancel", False), ("I said no", False), ("too pricey", False), ("da, ali otkaži", False), ("claro que no", False),
    ("sí, pero no todavía", False), ("ja, aber noch nicht", False), ("нет, спасибо", False), ("should we pay that much?", False),
    ("ok, when will it be ready?", False), ("ok, when will it be ready? (yes, do it)", True), ("Could you go ahead?", False), ("Could you go ahead? (yes, do it)", True), ("što da ne", True), ("yes, and do not cancel the second one", False), ("yes, and do not cancel the second one (yes, do it)", True), ("da, uradi sve što preporučuješ", False), ("da, uradi sve što preporučuješ (yes, do it)", True), ("the first one", True), ("$0.44 is fine", True)])
def test_what_counts_as_a_yes(said, yes):
    if yes:
        jobs.check_approval_said(said)
    else:
        with pytest.raises(agent_tools.Refused):
            jobs.check_approval_said(said)


def test_a_refusal_while_a_step_is_being_paid_stays_a_refusal(desk, monkeypatch):
    half(desk)
    real = jobs.quote

    def refused_meanwhile(ws, scope, asks, live=None, keep=True):
        out = real(ws, scope, asks, live, keep)
        ws.path(scope, "yes.json").unlink(missing_ok=True)
        return out
    monkeypatch.setattr(jobs, "quote", refused_meanwhile)
    assert "ended the yes" in desk.call()["next"]["ask"]
    monkeypatch.setattr(jobs, "quote", real)
    assert desk.call()["state"] == "estimate" and desk.service.paid == ["image"]


def test_a_step_that_was_made_and_paid_again_is_said(desk):
    assert desk.call(approve=desk.call()["estimate"]["digest"], said=YES)["state"] == "done"
    next(desk.ws.path("agent-tools").glob("u_*/made/clip-t1.mp4")).unlink()
    again = desk.call()
    assert [row["credits"] for row in again["estimate"]["rows"]] == [125]
    assert "$1.56" in desk.call(approve=again["estimate"]["digest"], said=YES)["did"] and "nothing was charged now" in desk.call()["did"]


def test_only_what_still_leads_to_the_end_is_made_again():
    use = object.__new__(agent_tools._Several)
    use.tool = {"steps": [{"id": "a", "needs": []}, {"id": "b", "needs": ["a"]}, {"id": "c", "needs": ["b"]}]}
    done = {step: {"state": "done"} for step in "abc"}
    use._lasts = lambda: done
    for there, left in (("c", []), ("ab", ["c"]), ("a", ["b", "c"]), ("b", ["c"]), ("", ["a", "b", "c"]), ("abc", [])):
        use._finished = lambda there=there: {step: done[step] for step in there}
        assert [step["id"] for step in use._left()] == left, there


def test_a_tool_whose_steps_changed_since_ends_and_does_not_hang(desk):
    assert desk.call(approve=desk.call()["estimate"]["digest"], said=YES)["state"] == "done"
    desk.tool["steps"][0]["id"] = "opening"
    desk.tool["steps"][1]["needs"] = ["opening"]
    Ad_request = Ad.request
    Ad.request, before = staticmethod(lambda step, taken, options: Ad_request({"opening": "still"}.get(step, step), taken, options) | (
        {"frame": {"from": "opening"}} if step == "clip" else {})), Ad.__dict__["request"]
    try:
        out = desk.call(wait=0.1)
    finally:
        Ad.request = before
    assert out["state"] == "estimate" and desk.service.paid == ["image", "video"]


def test_a_step_takes_only_the_files_that_it_names(desk):
    desk.tool["steps"][1]["needs"] = []
    out = desk.call()
    assert "does not name in `needs`" in str(out["errors"]) and desk.service.paid == []


@pytest.mark.parametrize("args", [{"said": "no, stop"}, {"said": "no, stop", "approve": "x", "output": "taken.mp4"}, {"said": "no", "approve": "x", "mood": "calm"}])
def test_a_refusal_counts_also_when_the_rest_of_the_call_is_wrong(desk, args):
    half(desk)
    (desk.home / "taken.mp4").write_bytes(b"mine")
    assert desk.call(**args)["ok"] is False
    assert desk.call()["state"] == "estimate" and desk.service.paid == ["image"]


def test_a_refusal_counts_also_while_another_call_holds_the_use(desk):
    half(desk)
    with desk.ws.lease(f"agent-tools/{next(desk.ws.path('agent-tools').glob('u_*')).name}"):
        assert desk.call(approve="x", said="no")["ok"] is False
    assert desk.call()["state"] == "estimate" and desk.service.paid == ["image"]


def test_once_a_new_estimate_is_shown_the_old_yes_is_over(desk):
    half(desk)
    assert desk.call(approve="0123456789abcdef", said=YES)["state"] == "estimate"
    assert desk.call()["state"] == "estimate" and desk.service.paid == ["image"]


def test_a_lost_file_of_an_earlier_step_is_not_paid_again_once_the_end_is_made(desk):
    assert desk.call(approve=desk.call()["estimate"]["digest"], said=YES)["state"] == "done"
    next(desk.ws.path("agent-tools").glob("u_*/made/still-t1.png")).unlink()
    assert desk.call()["state"] == "done" and desk.service.paid == ["image", "video"]


def test_a_cent_above_the_sum_is_above_the_sum(desk, monkeypatch):
    half(desk)
    kept = next(desk.ws.path("agent-tools").glob("u_*/yes.json"))
    kept.write_text(json.dumps({**json.loads(kept.read_text()), "ceiling_usd": 1.6999}))
    assert "above the yes" in desk.call()["next"]["ask"] and desk.service.paid == ["image"]


def test_two_steps_with_the_same_words_are_two_requests():
    record = data.model(STILL)
    one, two = (openclips_api.prepare(record, {"prompt": "a mug", "shape": "9:16", "step": step}) for step in ("first", "second"))
    assert openclips_api._idempotency_key(one) != openclips_api._idempotency_key(two)
    assert openclips_api.prepare(record, {"prompt": "a mug", "shape": "9:16"}).keys() & {"step", "take"} == set()


def test_a_page_that_cannot_be_used_is_read_again(desk, monkeypatch):
    take = Ad.take
    monkeypatch.setattr(Ad, "take", staticmethod(lambda *_: (_ for _ in ()).throw(given.Unusable("no product is on it", "Give another page."))))
    assert "no product" in desk.call()["errors"][0]["rule"]
    monkeypatch.setattr(Ad, "take", take)
    assert desk.call()["state"] == "estimate" and len(Ad.looks) == 2


def test_the_question_says_what_has_left_already(desk):
    assert "have already gone to openclips_api" in desk.call()["next"]["ask"]


# --- what a tool says before the price, and a page that is asked for once ----------------------------------

def test_what_the_tool_will_make_stands_with_the_price_and_its_files_can_be_opened(desk, monkeypatch):
    take = Ad.take
    monkeypatch.setattr(Ad, "take", staticmethod(lambda *a: {**take(*a), "shown": ["It says one thing."], "plan": {"words": ["one thing"]}}))
    asked = desk.call()
    assert "It says one thing." in asked["next"]["ask"] and asked["plan"] == {"words": ["one thing"]}
    assert [Path(one).read_bytes() for one in asked["files"]] == [picture(60)] and desk.service.uploads == [] == desk.service.paid


def test_a_page_is_not_read_again_for_other_options(desk):
    assert desk.call(mood="calm")["state"] == desk.call(mood="loud")["state"] == "estimate" and Ad.looks == [PAGE]


def test_an_option_that_is_wrong_is_named_and_the_page_is_kept(desk, monkeypatch):
    take = Ad.take
    monkeypatch.setattr(Ad, "take", staticmethod(lambda *_: (_ for _ in ()).throw(given.Unusable("no such mood", "Give calm.", field="mood"))))
    fault = desk.call(mood="odd")["errors"][0]
    assert (fault["field"], fault["got"], fault["class"]) == ("mood", "odd", "shape")
    monkeypatch.setattr(Ad, "take", take)
    assert desk.call(mood="calm")["state"] == "estimate" and Ad.looks == [PAGE]


def test_a_saved_copy_of_the_page_is_read_in_its_place(desk, monkeypatch):
    desk.tool["options"].append({"name": "page", "type": "file", "required": False, "what": "x"})
    copy, got = desk.home / "page.html", []
    copy.write_bytes(b"<h1>mug</h1>")
    monkeypatch.setattr(Ad, "look", staticmethod(lambda link, own=None: got.append((link, own)) or json.dumps({"words": "a saved mug"}).encode()))
    digest = desk.call(page=str(copy))["estimate"]["digest"]
    assert got == [(PAGE, {"page": [b"<h1>mug</h1>"]})]
    assert desk.call(page=str(copy), approve=digest, said=YES)["state"] == "done" and "a saved mug" in str(desk.service.bodies[0])
    assert desk.call(page="gone.html")["errors"][0]["field"] == "page"


def test_files_beside_a_link_count_by_their_bytes_and_not_by_their_names(desk, monkeypatch):
    desk.tool["options"].append({"name": "photos", "type": "files", "required": False, "what": "x"})
    got = []
    monkeypatch.setattr(Ad, "look", staticmethod(lambda link, own=None: got.append(own) or json.dumps({"words": "x"}).encode()))
    for name, shade in (("a.png", 10), ("b, front.png", 20), ("copy of a.png", 10), ("other.png", 30)):
        (desk.home / name).write_bytes(picture(shade))
    first = desk.call(photos="a.png, other.png")["estimate"]["digest"]
    assert got == [{"photos": [picture(10), picture(30)]}] and desk.call(photos="copy of a.png,other.png")["estimate"]["digest"] == first and len(got) == 1
    assert desk.call(photos="b, front.png")["state"] == "estimate" and got[-1] == {"photos": [picture(20)]}   # a comma in a name is no second file
    fault = desk.call(photos="a.png,gone.png")["errors"][0]
    assert fault["field"] == "photos" and fault["got"] == "gone.png"


def test_a_way_that_needs_the_person_is_a_question_with_its_command(desk, monkeypatch):
    no = given.Unusable("the shop is closed", "Ask the person.", ask="Send me a photo?", with_={"mood": "<how it feels>"})
    monkeypatch.setattr(Ad, "look", staticmethod(lambda link: (_ for _ in ()).throw(no)))
    out = desk.call(mood="calm")
    assert out["next"]["who"] == "person" and out["next"]["ask"] == "Send me a photo?" and desk.service.paid == []
    assert out["next"]["command"] == f"openclips made-up --link {PAGE} --mood '<how it feels>'"


def test_a_tool_with_steps_says_where_the_key_goes(desk, only_keys):
    only_keys({})
    fault = desk.call()["errors"][0]
    assert fault["class"] == "key" and ".env" in fault["fix"] and "does not reach this command" in fault["fix"]


def test_without_a_key_all_steps_have_one_list_price(desk, only_keys):
    only_keys({})
    price = desk.call()["list_price"]
    costs = [desk.call()["list_price"]["usd"], price["usd"]]
    assert price["at_most"] and price["usd"] > 0 and costs[0] == costs[1] and "at most" in price["said"] and desk.service.paid == []


# --- a file that is looked at before the next step is paid ----------------------------------------------------

@pytest.fixture
def looked(desk, monkeypatch):
    """The same tool, whose first picture is looked at. One yes covers two tries at it."""
    desk.tool["steps"][0]["look"] = {"most": 2, "word": "frame", "why": "because"}
    desk.tool["options"] += [{"name": "frame", "type": "string", "required": False, "allowed": ["good", "again"], "what": "x"},
                             {"name": "because", "type": "string", "required": False, "what": "x"}]
    desk.doubt = None

    def request(step, taken, options):
        job = asked(step, taken, options)
        return job | {"prompt": f"{job['prompt']}, and last time {taken['again']}"} if taken.get("again") else job
    asked = Ad.request
    monkeypatch.setattr(Ad, "request", staticmethod(request))
    monkeypatch.setattr(Ad, "compare", staticmethod(lambda step, taken, blob, options: {"ask": "Is it the same mug?", "beside": ["photo.png"], "doubt": desk.doubt}), raising=False)

    def yes():
        asked_ = desk.call()
        return desk.call(approve=asked_["estimate"]["digest"], said=YES)
    desk.yes = yes
    return desk


def test_the_price_before_the_yes_holds_every_try_that_it_covers(looked):
    asked = looked.call()
    assert [row["credits"] for row in asked["estimate"]["rows"]] == [11, 11, 125]
    assert "at most ⚡147" in asked["next"]["ask"] and "for 2 steps: the first picture ⚡11, once more if it comes out wrong ⚡11, the clip ⚡125" in asked["next"]["ask"]
    assert "neither made nor paid" in asked["next"]["ask"]


def test_the_work_stops_at_the_file_and_the_same_call_does_not_walk_past(looked):
    out = looked.yes()
    assert out["state"] == "look" and agent_tools.code(out) == 3 and looked.service.paid == ["image"]
    assert out["next"]["who"] == "agent" and "Is it the same mug?" in out["next"]["why"] and [Path(one).name for one in out["files"]][0] == "photo.png" and Path(out["files"][1]).read_bytes() == picture(120)
    assert "--frame good" in out["next"]["command"] and "--frame again --because" in out["next"]["again"] and "⚡11, $0.14 was charged" in out["did"]
    digest = looked.ws.read_json(next(looked.ws.root.glob("agent-tools/*/yes.json")))["estimate"]
    for more in ({}, {"approve": digest, "said": YES}, {}):
        assert looked.call(**more)["state"] == "look" and looked.service.paid == ["image"]
    done = looked.call(frame="good")
    assert done["state"] == "done" and looked.service.paid == ["image", "video"] and "for 2 steps" in done["did"], done
    assert looked.call(frame="good")["state"] == "done" and looked.call()["state"] == "done" and len(looked.service.paid) == 2


def test_a_wrong_file_is_made_once_more_with_what_was_wrong_and_the_same_call_pays_no_third(looked):
    looked.yes()
    out = looked.call(frame="again", because="the handle is missing")
    assert out["state"] == "look" and looked.service.paid == ["image", "image"] and "last time the handle is missing" in looked.service.bodies[1]["prompt"]
    assert "covers no other try" in out["next"]["why"]
    again = looked.call(frame="again", because="the handle is missing")   # the same line, such as after a time limit
    assert again["state"] == "look" and len(looked.service.paid) == 2
    done = looked.call(frame="good")
    assert done["state"] == "done" and looked.service.paid == ["image", "image", "video"] and "$1.84 was charged for 3 requests" in done["did"], done


def test_a_third_try_needs_a_new_yes(looked):
    looked.yes()
    looked.call(frame="again", because="the handle is missing")
    out = looked.call(frame="again", because="now it has two handles")
    assert out["state"] == "estimate" and "covers 2 tries" in out["did"] and len(looked.service.paid) == 2 and [row["credits"] for row in out["estimate"]["rows"]] == [11, 11, 125]
    assert looked.call()["state"] == "estimate" and len(looked.service.paid) == 2
    more = looked.call(approve=out["estimate"]["digest"], said=YES)
    assert more["state"] == "look" and len(looked.service.paid) == 3 and "now it has two handles" in looked.service.bodies[2]["prompt"]


def test_a_word_counts_only_for_a_file_that_was_shown(looked):
    asked = looked.call()
    out = looked.call(approve=asked["estimate"]["digest"], said=YES, frame="good")   # nobody can have seen it yet
    assert out["state"] == "look" and looked.service.paid == ["image"]
    assert looked.call(frame="again", because="it is a cup", wait=-1.0)["state"] == "running"
    corekit.work(looked.ws)
    assert looked.call(frame="good")["state"] == "look" and looked.service.paid == ["image", "image"]
    assert looked.call(frame="good")["state"] == "done"


def test_a_refusal_at_the_look_ends_the_yes_and_a_good_file_is_kept(looked):
    looked.yes()
    digest = looked.ws.read_json(next(looked.ws.root.glob("agent-tools/*/yes.json")))["estimate"]
    assert looked.call(approve=digest, said="no")["state"] == "stopped"
    out = looked.call(frame="good")
    assert out["state"] == "estimate" and [row["credits"] for row in out["estimate"]["rows"]] == [125] and looked.service.paid == ["image"]
    assert looked.call(approve=out["estimate"]["digest"], said=YES)["state"] == "done" and looked.service.paid == ["image", "video"]


def test_a_try_that_fails_ends_the_yes(looked):
    looked.yes()
    looked.service.fails = {"image"}
    out = looked.call(frame="again", because="the handle is missing")
    assert out["state"] == "stopped" and looked.service.paid == ["image", "image"]
    assert looked.call()["state"] == "estimate" and looked.call(frame="good")["state"] == "estimate" and len(looked.service.paid) == 2


def test_a_look_after_a_day_needs_a_new_yes(looked, monkeypatch):
    looked.yes()
    monkeypatch.setattr(agent_tools, "YES_S", 0)
    monkeypatch.setattr(agent_tools.workspace, "age", lambda at: 5.0)
    assert looked.call(frame="good")["state"] == "estimate" and looked.service.paid == ["image"]


def test_a_dearer_second_try_never_goes_above_the_yes(looked):
    looked.yes()
    looked.service.prices["image"] = 200
    openclips_api.clear_cache()
    out = looked.call(frame="again", because="the handle is missing")
    assert out["state"] == "estimate" and "above the yes" in out["did"] and looked.service.paid == ["image"]


def test_what_the_command_doubts_needs_a_reason_and_is_said_with_the_file(looked):
    looked.doubt = "There are letters on it, and the photo has none."
    out = looked.yes()
    assert out["warnings"] == [looked.doubt] and out["next"]["why"].startswith(looked.doubt) and '--frame good --because "<what is there>"' in out["next"]["command"]
    no = looked.call(frame="good")
    assert no["state"] == "stopped" and no["errors"][0]["rule"] == looked.doubt and looked.service.paid == ["image"]
    done = looked.call(frame="good", because="those are the ribs")
    assert done["state"] == "done" and "those are the ribs" in done["warnings"][0] and looked.doubt in looked.call()["warnings"][0]


def test_a_word_that_has_no_place(looked):
    for args in ({"because": "x"}, {"frame": "again"}, {"frame": "fine"}):
        assert looked.call(**args)["state"] == "stopped"
    looked.yes()
    looked.call(frame="good", wait=-1.0)
    late = looked.call(frame="again", because="too late")   # the clip is on its way
    assert late["state"] == "stopped" and "next step is paid" in late["errors"][0]["rule"]
    assert looked.call()["state"] == "done" and looked.service.paid == ["image", "video"]


def test_a_good_file_that_was_changed_since_is_looked_at_again(looked):
    out = looked.yes()
    Path(out["files"][1]).write_bytes(picture(1))
    more = looked.call(frame="good")
    assert more["state"] == "estimate" and looked.service.paid == ["image"]
    assert looked.call(approve=more["estimate"]["digest"], said=YES)["state"] == "look"


def test_without_a_key_the_hosted_server_is_named_only_when_it_can_do_the_work(desk, only_keys):
    only_keys({})
    assert agent_tools.HOSTED in desk.call()["errors"][0]["fix"]
    desk.tool["hosted"] = {"status": "none"}
    fix = desk.call()["errors"][0]["fix"]
    assert agent_tools.HOSTED not in fix and "no way without a key" in fix and agent_tools.SETTINGS in fix


# --- a service that is busy ---------------------------------------------------------------------------------

def turned_away_and_taken(desk, serve, method, url, more) -> None:
    body = json.loads(more["data"])
    made = json.loads(serve(method, url, **more)[2])["id"]
    desk.library.insert(0, {"id": made, "createdAt": workspace.now(), "actionStatus": "processing",
                            "requestJson": {"modelId": body["model"], **{key: value for key, value in body.items() if key != "model"}}})


@pytest.fixture
def busy(desk, monkeypatch):
    """The service turns away as many paid clips as `left` says, before it begins them."""
    desk.left, serve, desk.library, desk.reads, desk.takes = 0, desk.service, [], [], False
    monkeypatch.setattr(agent_tools, "SURE_S", 0.0)

    def request(method, url, **more):
        if method == "GET" and "/generated_creatives/?page=" in url:
            desk.reads.append(url)
            return Service._say(*desk.library) if isinstance(desk.library, tuple) else Service._say({"items": desk.library})
        if desk.left and "/generate/" in url and not url.endswith("/preview_cost/") and b"seedance" in more["data"]:
            desk.left -= 1
            if desk.takes:   # it says that it is busy, and begins the work all the same, and charges it
                turned_away_and_taken(desk, serve, method, url, more)
            return Service._say({"code": "ai_service_busy"}, 429)
        return serve(method, url, **more)
    monkeypatch.setattr(network, "request", request)

    def yes(**more):
        return desk.call(approve=desk.call()["estimate"]["digest"], said=YES, **more)
    desk.yes = yes
    return desk


def test_a_busy_service_is_asked_again_under_the_same_yes(busy):
    busy.left = 2
    done = busy.yes(wait=600.0)
    assert done["state"] == "done" and busy.service.paid == ["image", "video"] and "$1.70 was charged for 2 steps" in done["did"], done
    keys = [job["take"] for job in jobs.records(busy.ws, f"agent-tools/{next(busy.ws.root.glob('agent-tools/u_*')).name}")]
    assert sorted(keys) == ["clip-t1", "clip-t2", "clip-t3", "still-t1"]


def test_a_film_that_a_busy_service_took_all_the_same_is_fetched_and_paid_once(busy):
    """It says busy, and the film is being made and charged. The job goes on with that very film."""
    busy.left, busy.takes = 1, True
    first = go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    assert first["state"] == "running" and busy.service.paid == ["image", "video"]
    done = busy.call()
    assert done["state"] == "done" and busy.service.paid == ["image", "video"] and "$1.70 was charged for 2 steps" in done["did"], done
    assert busy.call()["state"] == "done" and busy.service.paid == ["image", "video"]


@pytest.mark.parametrize("change", [{"requestJson": {"modelId": "x", "prompt": "the same words", "images": ["https://cdn.example.com/in1-other"]}}, {"actionStatus": "failed"}])
def test_a_film_of_somebody_else_and_one_that_failed_are_not_ours(busy, change):
    busy.left, busy.takes = 1, True
    go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    busy.library = [{**busy.library[0], **change}]
    assert busy.call()["state"] == "done" and busy.service.paid == ["image", "video", "video"]   # the first one was paid back, or was never ours


@pytest.mark.parametrize("new_yes", [False, True])
def test_when_nobody_can_see_what_a_busy_service_did_no_yes_sends_it_again(busy, new_yes):
    busy.left = 1
    go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    kept, busy.library = busy.library, ({"detail": "try later"}, 503)
    if new_yes:   # the old one is a day old
        path = next(busy.ws.root.glob("agent-tools/*/yes.json"))
        path.write_text(json.dumps({**json.loads(path.read_text()), "at": "2020-01-01T00:00:00Z"}))
        asked = busy.call(wait=1.0)
        assert asked["state"] == "estimate" and "cannot be read now whether it took the work" in asked["next"]["ask"], asked
        digest = asked["estimate"]["digest"]
        assert busy.call(approve=digest, said=YES, wait=1.0)["state"] == "estimate" and busy.service.paid == ["image"]
        busy.library = kept
        assert busy.call(approve=digest, said=YES)["state"] == "done"
    else:
        out = busy.call(wait=1.0)
        assert out["state"] == "running" and "is not sent again before that is known" in out["did"] and busy.service.paid == ["image"], out
        busy.library = kept
        assert busy.call()["state"] == "done"
    assert busy.service.paid == ["image", "video"]


def test_a_moment_after_a_busy_answer_nothing_is_sent_again(busy, monkeypatch):
    """What it began a moment ago is not in the library yet."""
    monkeypatch.setattr(agent_tools, "SURE_S", 3600.0)
    busy.left = 1
    go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    out = busy.call(wait=1.0)
    assert out["state"] == "running" and "not certain yet that it began nothing" in out["did"] and busy.service.paid == ["image"], out


def test_a_service_that_stays_busy_keeps_the_yes_for_the_next_call(busy):
    busy.left = 99
    out = busy.yes(wait=5.0)
    assert out["state"] == "running" and agent_tools.code(out) == 3 and "busy" in out["did"] and "nothing was charged for it" in out["did"] and busy.service.paid == ["image"]
    busy.left = 0
    assert busy.call()["state"] == "done" and busy.service.paid == ["image", "video"]


def test_any_other_refusal_still_ends_the_yes(busy, monkeypatch):
    serve = busy.service
    monkeypatch.setattr(network, "request", lambda method, url, **more: Service._say({"detail": "not on this plan"}, 403) if "/generate/" in url and not url.endswith("/preview_cost/") and b"seedance" in more["data"] else serve(method, url, **more))
    assert busy.yes()["state"] == "stopped" and busy.call()["state"] == "estimate"


def test_a_person_can_end_a_yes_while_the_service_is_busy(busy):
    busy.left = 99
    busy.yes(wait=5.0)
    digest = busy.ws.read_json(next(busy.ws.root.glob("agent-tools/*/yes.json")))["estimate"]
    assert busy.call(approve=digest, said="no")["state"] == "stopped"
    busy.left = 0
    assert busy.call()["state"] == "estimate" and busy.service.paid == ["image"]


# --- what the reader of the merged runner found ------------------------------------------------------------------

@pytest.mark.parametrize("why", ["<what is there>", " <what is wrong on this one> ", "...", ""])
def test_the_open_place_of_a_printed_command_is_no_reason(looked, why):
    looked.doubt = "There are letters on it, and the photo has none."
    looked.yes()
    for word in ("good", "again"):
        out = looked.call(frame=word, because=why)
        assert out["state"] == "stopped" and out["errors"][0]["field"] == "because" and looked.service.paid == ["image"]


def test_a_new_first_file_is_heard_when_both_files_are_lost(looked):
    looked.yes()
    assert looked.call(frame="good")["state"] == "done"
    for one in looked.ws.path("agent-tools").glob("u_*/made/*"):
        one.unlink()
    assert looked.yes()["state"] == "look" and looked.service.paid == ["image", "video", "image"]
    assert looked.call(frame="good")["state"] == "done" and looked.service.paid == ["image", "video", "image", "video"]


def test_a_try_that_failed_for_nothing_does_not_hold_an_old_page(looked, monkeypatch):
    looked.service.fails = {"image"}
    assert looked.yes()["state"] == "stopped"
    looked.service.fails = set()
    monkeypatch.setattr(agent_tools, "READ_S", -1.0)
    monkeypatch.setattr(Ad, "words", "a red mug")
    assert looked.yes()["state"] == "look" and "a red mug" in looked.service.bodies[-1]["prompt"]


def test_one_try_is_one_try(looked):
    looked.tool["steps"][0]["look"]["most"] = 1
    assert [row["credits"] for row in looked.call()["estimate"]["rows"]] == [11, 125]
    looked.yes()
    for n in range(3):
        out = looked.call(frame="again", because=f"the handle is missing, look {n}")
        assert out["state"] == "estimate" and looked.service.paid == ["image"]
    assert looked.call(frame="good")["state"] == "estimate" and looked.service.paid == ["image"]


def test_the_same_reason_twice_is_answered(looked):
    looked.yes()
    first = looked.call(frame="again", because="there is a label")
    assert first["state"] == "look" and first["warnings"] == []
    again = looked.call(frame="again", because="there is a label")
    assert "says the same as for the one before, so nothing was made again" in again["warnings"][0] and len(looked.service.paid) == 2


def test_without_a_yes_the_look_promises_none(looked):
    assert "goes on under the same yes" in looked.yes()["next"]["why"]
    digest = looked.ws.read_json(next(looked.ws.root.glob("agent-tools/*/yes.json")))["estimate"]
    looked.call(approve=digest, said="no")
    why = looked.call()["next"]["why"]
    assert "same yes" not in why and "no yes stands any more" in why


def test_nothing_stops_and_nothing_is_doubled_where_no_step_follows(looked, monkeypatch):
    real = Ad.request
    monkeypatch.setattr(Ad, "request", staticmethod(lambda step, taken, options: real(step, taken, options) if step == "still" else None))
    monkeypatch.setattr(Ad, "finish", staticmethod(lambda source, answer, options, ending: {"blob": answer["still"], "ending": ending, "suffix": "ad", "measured": {}, "said": [], "warnings": [], "also": []}))
    asked = looked.call()
    assert [row["credits"] for row in asked["estimate"]["rows"]] == [11] and "the work stops" not in asked["next"]["ask"]
    assert looked.yes()["state"] == "done" and looked.service.paid == ["image"]


def test_the_sum_of_several_steps_is_said_in_credits_too(looked):
    looked.yes()
    assert "⚡136, $1.70 was charged for 2 steps" in looked.call(frame="good")["did"]


def test_a_step_whose_answer_was_lost_counts_for_the_ceiling(desk, monkeypatch):
    """It may still be charged, so the next step has only the rest of the yes, also when nothing waits for the lost one."""
    steps, real = desk.tool["steps"], Ad.request
    desk.tool["steps"] = [steps[0], {"id": "probe", "does": "image", "model": STILL, "needs": ["still"], "what": "the probe", "may_fail": True}, steps[1]]
    monkeypatch.setattr(Ad, "request", staticmethod(lambda step, taken, options: {"prompt": "probe", "shape": "9:16", "pictures": [{"from": "still"}]} if step == "probe" else real(step, taken, options)))
    asked, call = desk.call(), Service.__call__

    def lost(self, method, url, **more):
        out = call(self, method, url, **more)
        if "/generate/" in url and "preview" not in url and self.paid == ["image", "image"]:
            self.prices["video"] = 130   # dearer than quoted, and still below what would be left without the probe
            openclips_api.clear_cache()
            raise TimeoutError("lost")
        return out
    monkeypatch.setattr(Service, "__call__", lost)
    monkeypatch.setattr(jobs, "FRESH_S", 0.0)
    out = desk.call(approve=asked["estimate"]["digest"], said=YES)
    assert out["state"] == "estimate" and "above the yes" in out["did"] and desk.service.paid == ["image", "image"]


# --- whoever says `again` never gets the next step paid by it ----------------------------------------------------------

def turned_away(busy, looked, taken=False, **word):
    """The picture was let pass, and the service was too busy for the film: nothing after the picture is paid, unless it was `taken`."""
    busy.yes()
    looked.left = 1
    out = go_on(looked.call(frame="good", wait=2.0, **word), lambda: looked.call(wait=0.5), lambda: not looked.left)
    assert out["state"] == "running" and looked.service.paid == (["image", "video"] if taken else ["image"]), out


@pytest.fixture
def held_up(looked, busy, monkeypatch):
    looked.away = lambda **word: turned_away(busy, looked, **word)
    return looked


@pytest.mark.parametrize("good, again", [("the name is right", "I do not think the name is right"), ("the name is right", "the name is right"), (None, "too dark")])
def test_again_after_good_is_heard_whatever_was_said_before(held_up, good, again):
    held_up.away(**({"because": good} if good else {}))
    out = held_up.call(frame="again", because=again)
    assert out["state"] == "look" and held_up.service.paid == ["image", "image"], out


def test_the_same_reason_is_a_new_wish_once_the_file_was_let_pass_in_between(held_up):
    held_up.yes()
    assert held_up.call(frame="again", because="too fast")["state"] == "look"
    held_up.left = 1
    go_on(held_up.call(frame="good", wait=2.0), lambda: held_up.call(wait=0.5), lambda: not held_up.left)
    out = held_up.call(frame="again", because="too fast")
    assert out["state"] == "estimate" and "2 tries" in out["next"]["ask"] and held_up.service.paid == ["image", "image"], out   # no third one, and no film


def test_a_call_that_is_made_again_while_the_file_is_made_again_changes_nothing(looked):
    looked.yes()
    looked.call(frame="again", because="too dark", wait=-1.0)
    other = looked.call(frame="again", because="and the handle is gone", wait=-1.0)
    assert other["state"] == "stopped" and "is being made again" in other["errors"][0]["rule"]
    assert looked.call(frame="again", because="too dark")["state"] == "look" and looked.service.paid == ["image", "image"]


def test_the_film_that_was_taken_all_the_same_makes_an_again_too_late(held_up):
    held_up.takes = True
    held_up.away(taken=True)
    out = held_up.call(frame="again", because="too dark")
    assert out["state"] == "stopped" and "cannot be made again once the next step is paid" in out["errors"][0]["rule"] and "took the work all the same" in out["errors"][0]["rule"], out
    done = held_up.call()
    assert done["state"] == "done" and held_up.service.paid == ["image", "video"] and any("You said “too dark”" in one and "look for it in the finished file" in one for one in done["warnings"]), done


def test_an_again_that_came_too_late_is_heard_when_the_film_is_turned_away_after_all(held_up):
    """The film was ordered a moment before, and the service turned it away a moment after."""
    held_up.yes()
    held_up.left = 1
    held_up.call(frame="good", wait=-1.0)
    late = held_up.call(frame="again", because="too dark", wait=-1.0)
    assert late["state"] == "stopped" and "next step is paid" in late["errors"][0]["rule"]
    out = go_on(held_up.call(wait=0.5), lambda: held_up.call(wait=0.5), lambda: not held_up.left)
    out = held_up.call() if out["state"] == "running" else out
    assert out["state"] == "look" and "“too dark”" in out["warnings"][0] and "It was not made" in out["warnings"][0] and held_up.service.paid == ["image"], out
    assert held_up.call(frame="again", because="too dark")["state"] == "look" and held_up.service.paid == ["image", "image"]


def test_a_film_that_is_found_out_too_late_is_said_and_never_paid_over_in_silence(held_up, monkeypatch):
    """The library shows it only once the picture was made again. It is paid, and it was made from the picture that the person turned down."""
    serve = network.request   # each picture is another one
    monkeypatch.setattr(network, "request", lambda method, url, **more: (200, {}, picture(100 + len(held_up.service.paid))) if url == "https://cdn.example.com/image" else serve(method, url, **more))
    held_up.takes = True
    held_up.away(taken=True)
    late, held_up.library = held_up.library, []
    assert held_up.call(frame="again", because="too dark")["state"] == "look"
    held_up.library = late
    out = held_up.call(frame="good")
    assert out["state"] == "estimate" and "made the clip all the same, from the file before" in out["next"]["ask"] and held_up.service.paid == ["image", "video", "image"], out
    done = held_up.call(approve=out["estimate"]["digest"], said=YES)   # the person wants the one from the new picture, and knows what it costs
    assert done["state"] == "done" and held_up.service.paid == ["image", "video", "image", "video"]


def test_what_a_request_left_behind_is_known_by_its_files_or_its_words(monkeypatch):
    def item(id_, at="2026-12-25T11:58:00Z", status="processing", **asked):
        return {"id": id_, "createdAt": at, "actionStatus": status, "requestJson": asked}
    pages = {1: [item(9, modelId="m", audioUrls=["https://cdn.example.com/a/voice-1.wav"], images=["https://cdn.example.com/a/face-1.png"]), item(8, modelId="m", prompt="a cup")],
             2: [item(7, modelId="other", prompt="a cup"), item(6, at="2026-12-25T10:30:00Z", modelId="m", prompt="a cup")], 3: [item(5, modelId="m", prompt="a cup")]}
    monkeypatch.setattr(openclips_api, "_auth", lambda: ("https://api.openclips.test", {}))
    monkeypatch.setattr(openclips_api, "_payer_id", lambda *_: "42")
    monkeypatch.setattr(network, "call", lambda _, url, **__: {"items": pages[int(url.rsplit("=", 1)[1])], "pages": 3})
    def clock(hours):   # the answer to an unmarked request depends on how long ago it was, so the test holds the clock
        monkeypatch.setattr(openclips_api, "datetime", type("Clock", (datetime,), {"now": classmethod(lambda cls, tz=None: datetime(2026, 12, 25, 12, tzinfo=tz) + timedelta(hours=hours))}))
    clock(1)
    find = lambda sent, request=None: openclips_api.left_behind(request or {}, "2026-12-25T12:00:00Z", None, sent)   # noqa: E731
    assert find({"model": "m", "prompt": "", "files": ["https://elsewhere.example.com/face-1.png", "https://elsewhere.example.com/voice-1.wav"]}) == ["9"]
    assert find({"model": "m", "prompt": "", "files": ["https://cdn.example.com/a/face-1.png", "https://cdn.example.com/a/voice-2.wav"]}) == []
    assert find({"model": "m", "prompt": "a cup", "files": []}) == ["8"]   # a clock that is ahead hides nothing, and long before is another one
    assert find(None, {"model": "m", "prompt": "a cup"}) == ["8"]          # as an older version kept it
    with pytest.raises(RuntimeError, match="no mark by which it could be told apart"):
        find(None, {"model": "m", "prompt": ""})
    clock(25)
    assert find(None, {"model": "m", "prompt": ""}) == []                  # after a day a person decides
    pages[1].insert(0, item(10))   # such as a cut or an upload: it holds nothing, and it is no trace of a transcript that was turned away
    assert find(None, {"media_tool": "transcript", "model": "openclips-scribe"}) == [] == find(None, {"media_tool": "transcript"})
    pages[1][1]["actionStatus"] = "failed"
    assert find({"model": "m", "prompt": "", "files": ["face-1.png"]}) == []


def test_a_film_that_was_found_stands_before_a_later_try_that_was_turned_away(busy):
    """The first film shows late, and a second try was really turned away in between. The yes to a new price must not order another one."""
    busy.left, busy.takes = 1, True
    go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    late, busy.library = busy.library, []
    busy.left, busy.takes = 1, False
    go_on(busy.call(wait=0.5), lambda: busy.call(wait=0.5), lambda: not busy.left)
    busy.library = late
    done = busy.call()
    assert done["state"] == "done" and busy.service.paid == ["image", "video"], done


def test_a_film_that_shows_after_the_second_one_is_done_is_said_each_time(busy):
    busy.left, busy.takes = 1, True
    go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    late, busy.library = busy.library, []
    first = busy.call()
    assert first["state"] == "done" and busy.service.paid == ["image", "video", "video"] and not any("charged twice" in one for one in first["warnings"])
    busy.library = late
    for _ in range(2):
        out = busy.call()
        assert out["state"] == "done" and "made the clip all the same" in out["warnings"][0] and "it was charged twice" in out["warnings"][0] and "creative 102" in out["warnings"][0], out


def test_the_same_words_with_another_voice_are_another_ones(monkeypatch):
    def item(id_, at, **asked):
        return {"id": id_, "createdAt": at, "actionStatus": "processing", "requestJson": {"modelId": "voice", "prompt": "Hello", **asked}}
    now = "2026-12-25T12:01:00Z"
    kept = [item(9, now, params={"voiceName": "Chris", "tone": "calm"}), item(8, now, params={"voiceName": "Sarah", "tone": "calm", "outputFormat": "mp3"})]
    monkeypatch.setattr(openclips_api, "_auth", lambda: ("https://api.openclips.test", {}))
    monkeypatch.setattr(openclips_api, "_payer_id", lambda *_: "42")
    monkeypatch.setattr(network, "call", lambda *_, **__: {"items": kept, "pages": 1})
    sent = {"model": "voice", "prompt": "Hello", "files": [], "params": {"voiceName": "Sarah", "tone": "calm"}}
    assert openclips_api.left_behind({}, "2026-12-25T12:00:00Z", None, sent) == ["8"]


def test_the_time_of_a_request_is_found_however_many_creatives_came_later(monkeypatch):
    """300 pages of newer ones, and only the pages around that time are read."""
    from datetime import datetime, timedelta
    start, read = datetime(2026, 12, 25, 12, 0), []
    every = [{"id": n, "createdAt": (start + timedelta(minutes=n)).isoformat() + "Z", "actionStatus": "success", "requestJson": {"modelId": "m", "prompt": f"words {n}"}} for n in range(-2000, 13000)][::-1]

    def call(_, url, **__):
        read.append(number := int(url.rsplit("=", 1)[1]))
        return {"items": every[(number - 1) * 50:number * 50], "pages": len(every) // 50}
    monkeypatch.setattr(openclips_api, "_auth", lambda: ("https://api.openclips.test", {}))
    monkeypatch.setattr(openclips_api, "_payer_id", lambda *_: "42")
    monkeypatch.setattr(network, "call", call)
    find = lambda words: openclips_api.left_behind({}, "2026-12-25T12:00:00Z", None, {"model": "m", "prompt": words, "files": []})   # noqa: E731
    assert find("words 3") == ["3"] and len(read) < 16
    assert find("words 200") == [] == find("words -200")   # another time


def test_while_another_call_sends_the_same_words_nobody_takes_its_answer(busy):
    """Work without a file is known by its words, and so is the one that another use sends at this very moment."""
    busy.left, busy.takes = 1, True
    go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    folder = next(busy.ws.root.glob("agent-tools/u_*"))
    path, job = next((path, job) for path in folder.glob("jobs/j_*.json") if (job := json.loads(path.read_text()))["state"] == "refused")
    path.write_text(json.dumps({**job, "sent": {**job["sent"], "files": [], "params": {}}}))
    other = busy.ws.root / "agent-tools" / "u_0000000000000000" / "jobs" / "j_0000abcd.json"
    other.parent.mkdir(parents=True)
    other.write_text(json.dumps({**job, "id": "j_0000abcd", "scope": "agent-tools/u_0000000000000000", "state": "sent", "at": {**job["at"], "sent": workspace.now()}}))
    out = busy.call(wait=0.5)
    assert out["state"] == "running" and "being sent by another call right now" in out["did"] and busy.service.paid == ["image", "video"], out
    other.unlink()   # its answer is there, and it was another one
    assert busy.call()["state"] == "done" and busy.service.paid == ["image", "video"]


def test_two_uses_never_take_the_same_film(busy):
    """A film belongs to one job. What another use of this workspace holds already is not taken a second time."""
    busy.left, busy.takes = 1, True
    go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    assert busy.call()["state"] == "done"
    use = f"agent-tools/{next(busy.ws.root.glob('agent-tools/u_*')).name}"
    turned = next(job for job in jobs.records(busy.ws, use) if job["take"].startswith("clip"))
    path = busy.ws.path(use, "jobs", f"{turned['id']}.json")
    path.with_name("j_0000abcd.json").write_text(json.dumps({**{k: v for k, v in turned.items() if k != "adopted"}, "id": "j_0000abcd", "state": "refused", "usd": 0.0, "handle": None}))
    assert jobs.adopt(busy.ws, "j_0000abcd", turned["adopted"]["task"]) is None and jobs.find(busy.ws, "j_0000abcd")["state"] == "refused"


def test_a_picture_that_was_turned_down_never_gives_way_to_an_older_one(monkeypatch):
    """Two pictures showed late, the first was let pass and the second was turned down, and the third try was refused. The first
    one with its old `good` must not come back, or the film is paid right after an `again`."""
    use = object.__new__(agent_tools._Several)
    said = {"one": "good", "two": "again"}
    monkeypatch.setattr(use, "_wrong", lambda job: said.get(job["id"]) == "again", raising=False)
    one, two = ({"id": name, "take": f"still-t{n}", "state": "done", "approval": {}, "adopted": {"task": name, "n": n, "before": []}} for n, name in ((1, "one"), (2, "two")))
    refused = {"id": "three", "take": "still-t3", "state": "refused", "approval": {}}
    assert use._newest([one, two, refused])["id"] == "three" and use._newest([one, refused])["id"] == "one" and use._newest([one, two])["id"] == "two"
    assert use._newest([one, {**two, "adopted": None}, refused])["id"] == "three" and use._newest([]) is None
    said["two"] = "good"
    assert use._newest([one, two, refused])["id"] == "two"


def test_of_two_films_that_were_both_taken_the_first_known_one_stays_and_the_other_is_named(busy):
    """Both tries got a busy answer, and the service made both. The one that shows first is handed over and stays, whatever shows after it."""
    busy.left, busy.takes = 1, True
    go_on(busy.yes(wait=2.0), lambda: busy.call(wait=0.5), lambda: not busy.left)
    one, busy.library, busy.left = busy.library, [], 1
    go_on(busy.call(wait=0.5), lambda: busy.call(wait=0.5), lambda: not busy.left)
    two, busy.library = busy.library, one
    first = busy.call()
    assert first["state"] == "done" and busy.service.paid == ["image", "video", "video"] and not any("charged twice" in one for one in first["warnings"]), first
    busy.library = two + one
    for _ in range(2):
        out = busy.call()
        said = [line for line in out["warnings"] if "charged twice" in line]
        assert out["state"] == "done" and out["files"] == first["files"] and len(said) == 1 and f"creative {two[0]['id']} " in said[0], out
    assert busy.service.paid == ["image", "video", "video"]


def test_what_was_known_first_counts_and_the_other_one_is_too_many():
    use = object.__new__(agent_tools._Several)
    use._wrong = lambda job: job["id"] in wrong
    wrong: set[str] = set()

    def job(name, take, state="done", wish="one", **adopted):
        return {"id": name, "take": f"still-t{take}", "state": state, "approval": {"wish": wish}, **({"adopted": adopted} if adopted else {})}

    def counts(*tries):
        got = use._newest(list(tries))
        return got and got["id"], [extra["id"] for _, extra in use._pairs(list(tries))]
    late, second = job("a", 1, n=0, before=["b"]), job("b", 2)
    assert counts(late, second) == ("b", ["a"])                                                     # the second was made as usual, and the first showed late
    assert counts(late, job("b", 2, "refused")) == ("a", [])                                        # the second came to nothing after all
    assert counts(late, job("b", 2, n=1, before=[])) == ("a", ["b"])                                # both were taken, and the first showed first
    assert counts(job("a", 1, n=1, before=["b"]), job("b", 2, n=0, before=[])) == ("b", ["a"])      # and here the second did
    assert counts(job("a", 1, n=0, before=[]), second) == ("b", [])                                 # the second was wished for when the first was known
    assert counts(late, job("b", 2, wish="two")) == ("b", [])                                       # another wish: the picture was made again in between
    assert counts(late, job("b", 2, wish="two", n=1, before=[])) == ("b", [])
    wrong.add("b")   # it was turned down, and the third try came to nothing: neither of the two comes back
    assert counts(late, second, job("c", 3, "refused")) == ("c", ["a"])


def test_what_only_words_tell_apart_belongs_to_the_last_wish(monkeypatch):
    use = object.__new__(agent_tools._Several)
    jobs_ = [{"id": name, "take": f"voice-t{n}", "state": state, "usd": 0, "error": "HTTP 429", "at": {"sent": workspace.now(), "refused": workspace.now()}}
             for n, name, state in ((1, "first", "refused"), (2, "turned down", "done"), (3, "last", "refused"))]
    asked, monkeypatch_ = [], monkeypatch.setattr
    use._all, use._taken_all_the_same, use.until, use.ws = (lambda: jobs_), (lambda job: (["7"], "")), 1e18, None
    monkeypatch_(agent_tools, "SURE_S", 0.0)
    monkeypatch_(jobs, "adopt", lambda ws, id_, task, marks: asked.append((id_, marks["before"])) or {"id": id_})
    use.back = {}
    use._call_back(type("Live", (), {"looking": False})())
    assert asked[0] == ("last", []) and asked[1] == ("first", ["turned down", "last"])


def test_a_film_from_the_picture_before_never_displaces_the_one_from_the_new_picture(held_up, monkeypatch):
    """Two films were both taken all the same, one from each picture. The older one shows first, and then the one that is wanted."""
    serve = network.request   # each picture is another one
    monkeypatch.setattr(network, "request", lambda method, url, **more: (200, {}, picture(100 + len(held_up.service.paid))) if url == "https://cdn.example.com/image" else serve(method, url, **more))
    held_up.takes = True
    held_up.away(taken=True)
    old, held_up.library = held_up.library, []
    assert held_up.call(frame="again", because="too dark")["state"] == "look"
    held_up.left = 1
    go_on(held_up.call(frame="good", wait=0.5), lambda: held_up.call(wait=0.5), lambda: not held_up.left)
    new = [one for one in held_up.library if one["requestJson"]["modelId"] == old[0]["requestJson"]["modelId"]]
    assert held_up.service.paid == ["image", "video", "image", "video"] and len(new) == 1
    held_up.library = old
    waits = held_up.call(wait=0.5)
    assert waits["state"] in ("running", "estimate") and held_up.service.paid == ["image", "video", "image", "video"], waits
    held_up.library = new + old
    done = held_up.call()
    assert done["state"] == "done" and held_up.service.paid == ["image", "video", "image", "video"], done
    assert not any("charged twice" in one for one in done["warnings"]) and f"creative {old[0]['id']} " in " ".join(one for one in done["warnings"] if "for what you had asked before" in one), done


def test_only_what_showed_after_a_newer_wish_is_said_to_have_shown_late():
    """The first picture was taken all the same, its retry was really turned away, and then it showed and was looked at. The person
    turned it down and had another one made. Nothing showed late there."""
    use = object.__new__(agent_tools._Several)
    use.tool = {"steps": [{"id": "still", "what": "the first picture", "needs": []}]}
    use._wrong = lambda job: False

    def job(name, take, state, wish, **adopted):
        return {"id": name, "take": f"still-t{take}", "state": state, "approval": {"wish": wish}, "usd": 0.14, "held_usd": 0.14, "item": "x", "kind": "image", "model": "m", "provider": "p",
                "basis": None, "files": [], "error": None, "at": {}, "handle": {"creative_id": "7"}, **({"adopted": adopted} if adopted else {})}
    seen, refused = job("a", 1, "done", "one", n=0, before=["b"]), job("b", 2, "refused", "one")
    use._all = lambda: [seen, refused, job("c", 3, "done", "two")]
    assert use._twice() == []
    late = job("a", 1, "done", "one", n=0, before=["b", "c"])
    use._all = lambda: [late, refused, job("c", 3, "done", "two")]
    (said,) = use._twice()
    assert "for what you had asked before" in said and "creative 7" in said and "charged twice" not in said
