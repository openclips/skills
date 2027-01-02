"""The Estimate that a person approves holds the service's own price of the exact request, and nothing is
paid at another one. The service here is a fake: no test reaches it, and no file of a workspace leaves."""
from __future__ import annotations

import calendar
import contextlib
import itertools
import json
import threading
import time
from pathlib import Path

import pytest

from adapters import network
from adapters.providers import openclips_api
from core import board_ops, data, jobs, runs, tools
from core.answer import Refused
from core.workspace import Workspace
from tests import corekit

pytestmark = pytest.mark.live_prices
BASE = "https://api.openclips.test"
YES = "yes, make it"


class Service:
    """The hosted service as far as these tests need it. `price` says what a body costs, or raises or
    returns `(status, body)` for an answer that is no price. It counts how many quotes run side by side."""

    def __init__(self, price=lambda body: 16):
        self.price, self.quotes, self.paid, self.calls = price, [], [], 0
        self.side_by_side = self.most = 0
        self.gate: threading.Event | None = None
        self.lost = False
        self.answered = 0   # how many calls that were held back at the gate went on
        self._lock = threading.Lock()

    def __call__(self, method, url, *, headers=None, data=None, timeout=0, **_):
        with self._lock:
            self.calls += 1
        body = json.loads(data) if data and data[:1] == b"{" else None
        if url.endswith("/api/auth/me/"):
            if self.lost:
                self._held()
            return self._say(200, {"workspaces": [{"id": 42}]})
        if url.endswith("/preview_cost/"):
            return self._quote(body)
        if method == "POST" and "/generate/" in url:
            self.paid.append(body)
            return self._say(202, {"id": 100 + len(self.paid), "actionStatus": "processing"})
        if "/generated_creatives/" in url:
            made = self.paid[int(url.rstrip("/").rsplit("/", 1)[1]) - 101]
            kind = "video" if "duration" in made["params"] else "image"
            return self._say(200, {"actionStatus": "success", f"{kind}Url": f"https://cdn.example.com/{kind}"})
        if url.startswith("https://cdn.example.com/"):
            blob = corekit.mp4(5.0, 720, 1280) if url.endswith("video") else corekit.png((40, 80, 120), size=64)
            return 200, {}, blob
        raise AssertionError(f"no fake for {method} {url}")

    def _held(self):
        self.gate.wait(60)
        self.answered += 1

    def _quote(self, body):
        with self._lock:
            self.quotes.append(body)
            self.side_by_side += 1
            self.most = max(self.most, self.side_by_side)
        try:
            if self.gate is not None:
                self._held()
            got = self.price(body)
        finally:
            with self._lock:
                self.side_by_side -= 1
        if isinstance(got, tuple):
            return self._say(*got)
        return self._say(200, got if isinstance(got, dict) else {"tokenCost": got, "currentBalance": 900, "sufficient": True, "upTo": False})

    @staticmethod
    def _say(status, body):
        return status, {}, json.dumps(body).encode()


@pytest.fixture
def service(monkeypatch, only_keys):
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": BASE})
    fake = Service()
    monkeypatch.setattr(network, "request", fake)
    monkeypatch.setattr(openclips_api, "upload_reference", lambda *_, **__: "https://cdn.example.com/upload.png")
    yield fake
    openclips_api.clear_cache()


class Desk:
    """One Account with one Board, and the calls of a person's agent."""

    def __init__(self, folder: Path, **account):
        self.service, self.top = network.request, corekit.stage(folder)
        self.account = self.call("account", action="create", name="Live prices", language="en", **account)["account"]
        self.board = self.call("style", action="fork", account=self.account, pack="plain")["board"]["id"]
        self.ws = self.top.for_account(self.account)

    def call(self, tool, /, **args):
        return tools.call(self.top, tool, args)

    def pictures(self, count=1, model="openclips-image", takes=1):
        items = [{"id": f"img{n}", "job": "image", "shape": "1:1", "model": model, "takes": takes,
                  "seen": f"A ceramic mug on an oak table, view {n}."} for n in range(1, count + 1)]
        return {"version": 1, "kind": "static", "format": "plain-picture", "board": self.board,
                "sizes": ["instagram/post-square"],
                "items": [*items, *({"id": f"p{n}", "job": "panel", "refs": [f"img{n}"]} for n in range(1, count + 1))]}

    def film(self):
        return {"version": 1, "kind": "video", "format": "short-edit", "board": self.board, "sizes": ["720x1280"], "items": [
            {"id": "still", "job": "image", "shape": "9:16", "pick": True, "takes": 2, "seen": "A watch on a dark stone."},
            {"id": "clip", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "720p", "frame": "still",
             "shots": [{"seconds": 5, "seen": "The watch turns to the lens."}]}]}

    def edited(self):
        """A picture, and an edit of it that waits for its file: once that is there, the estimate is another one."""
        return {"version": 1, "kind": "static", "format": "plain-picture", "board": self.board, "sizes": ["instagram/post-square"], "items": [
            {"id": "img1", "job": "image", "shape": "1:1", "seen": "A ceramic mug on an oak table."},
            {"id": "img2", "job": "image", "shape": "1:1", "seen": "The same mug, filled with coffee.", "mode": "edit", "source_image": "img1"},
            {"id": "p1", "job": "panel", "refs": ["img2"]}]}

    def pick(self, run):
        return self.call("generate", account=self.account, run=run, pick={"item": "still", "row": "r1-a", "said": "the first"})

    def check(self, plan, **args):
        out = self.call("plan", action="check", account=self.account, plan=plan, **args)
        assert out["ok"], out["errors"]
        return out

    def pay(self, run, digest, **approve):
        return self.call("generate", account=self.account, run=run, approve={"estimate": digest, "said": YES, **approve})

    def later(self, seconds=jobs.FRESH_S + 60):
        """Time goes by: every live price that was kept is that much older."""
        for path in self.ws.root.glob(f"*/*/{jobs.PRICES}"):
            book = json.loads(path.read_text())
            for kept in book["prices"].values():
                then = calendar.timegm(time.strptime(kept["at"], "%Y-%m-%dT%H:%M:%SZ")) - seconds
                kept["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(then))
            path.write_text(json.dumps(book))

    def job(self, out):
        return corekit.job_json(self.ws, out["started"][0]["id"])


@pytest.fixture
def desk(service, tmp_path):
    return Desk(tmp_path / "ws")


def _closed(*_, **__):
    raise AssertionError("this call must not open the network")


# --- the live quote is what the person is asked about ---------------------------------------------

def test_the_estimate_holds_the_live_price_of_the_exact_request(service, desk):
    out = desk.check(desk.pictures(model="openclips-wan-image", takes=2))

    rows = [row for row in out["estimate"]["rows"] if row["kind"] == "image"]
    assert [(row["credits"], row["usd"], row["basis"]) for row in rows] == [(16, 0.2, "live")] * 2
    assert out["estimate"]["to_pay_usd"] == 0.4
    (asked,) = service.quotes   # two takes of one item are one request
    assert asked["model"] == "wan-2.7-image-pro" and "ceramic mug" in asked["prompt"]
    assert asked["params"]["size"] == "2048*2048"   # the service refuses `2048x2048` for this model
    ask = out["next"]["ask"]
    assert "$0.20 (⚡16, live price)" in ask and "live, read from the service on" in ask
    assert "An API key spends top-up credits only." in ask and "⚡30 from signup" in ask
    assert "https://mcp.openclips.ai" in ask and "price without a plan" in ask
    assert "To read the price, the words of `img1` have already gone to openclips_api. With a yes, the words of each prompt" in ask
    assert service.paid == []


def test_a_call_that_asks_nobody_shows_the_same_estimate(service, desk, monkeypatch):
    out = desk.check(desk.pictures())
    monkeypatch.setattr(network, "request", _closed)
    seen = runs.view(desk.ws, out["run"]["id"])
    assert seen["estimate"] == out["estimate"] and seen["stale"] == []
    context = desk.call("context", account=desk.account, run=out["run"]["id"])
    assert context["ok"] and out["estimate"]["digest"] in json.dumps(context)


def test_the_yes_pays_the_live_price_and_the_job_costs_it(service, desk):
    out = desk.check(desk.pictures())
    went = desk.pay(out["run"]["id"], out["estimate"]["digest"])
    assert went["ok"], went["errors"]
    corekit.work(desk.top)

    job = desk.job(went)
    assert job["state"] == "done" and len(service.paid) == 1
    assert job["held_usd"] == job["usd"] == 0.2, "the registry's snapshot is $0.05"
    assert job["quote"]["credits"] == 16
    # the last look before the money was at the very body that was paid
    assert {k: service.quotes[-1][k] for k in ("model", "prompt", "params")} == \
           {k: service.paid[0][k] for k in ("model", "prompt", "params")}
    # the same yes again finds the job, although the price has moved since
    service.price = lambda body: 99
    again = desk.pay(out["run"]["id"], out["estimate"]["digest"])
    assert again["ok"] and again["started"] == [] and len(service.paid) == 1


def test_one_clip_in_two_shapes_has_two_prices(service, desk):
    """Its words and its length are the same, so only the whole question tells the two apart."""
    plan = _clips(desk, 2)
    plan["items"][1] = {**plan["items"][0], "id": "c2", "shape": "16:9"}
    service.price = lambda body: {"9:16": 140, "16:9": 150}[body["params"]["aspectRatio"]]
    out = desk.check(plan)
    assert [row["credits"] for row in out["estimate"]["rows"]] == [140, 150]
    went = desk.pay(out["run"]["id"], out["estimate"]["digest"])
    assert len(went["started"]) == 2, went["errors"]


def test_the_same_price_on_another_day_is_the_same_estimate(service, desk, monkeypatch):
    out = desk.check(desk.pictures())
    monkeypatch.setattr(jobs.workspace, "now", lambda: "2027-02-01T08:00:00Z")
    again = desk.check(desk.pictures(), run=out["run"]["id"])
    assert again["estimate"]["digest"] == out["estimate"]["digest"]
    assert [row["price_read"] for row in again["estimate"]["rows"] if row["kind"] == "image"] == ["2027-02-01"]


def _first_wave(desk):
    """The first picture is made under a yes to $0.45 for both, and the next answer names the second one."""
    out = desk.check(desk.edited())
    run = out["run"]["id"]
    first = desk.pay(run, out["estimate"]["digest"], ceiling_usd=0.45)
    assert [job["item"] for job in first["started"]] == ["img1"], first["errors"]
    corekit.work(desk.top)
    desk.check(desk.edited(), run=run)   # the manifest gets the picture
    step = desk.call("context", account=desk.account, run=run)["next"]
    assert step["who"] == "agent" and step["args"]["approve"]["estimate"] != out["estimate"]["digest"]
    return step["args"]


def test_a_later_wave_goes_on_under_the_yes_while_its_live_price_holds(service, desk):
    args = _first_wave(desk)
    second = desk.call("generate", **args)
    assert [job["item"] for job in second["started"]] == ["img2"], second["errors"]


@pytest.mark.parametrize("now, goes_on", [(18, True), (24, False)])   # $0.43 and $0.50 in all
def test_a_later_wave_whose_live_price_went_up_stays_under_the_ceiling_or_asks(service, desk, now, goes_on):
    args = _first_wave(desk)
    service.price = lambda body: now
    second = desk.call("generate", **args)
    assert bool(second["started"]) is goes_on
    if not goes_on:
        assert second["next"]["who"] == "person" and f"(⚡{now}, live price)" in second["next"]["ask"]
        assert "does not cover this: the run would come to $0.50" in second["next"]["ask"]


def test_a_price_covered_by_a_free_generation_is_stated_in_full(service, desk):
    service.price = lambda body: {"tokenCost": 0, "freeGeneration": {"left": 1}, "fullTokenCost": 16, "sufficient": True}
    out = desk.check(desk.pictures(takes=2))   # one is free, and nobody can say which
    rows = [row for row in out["estimate"]["rows"] if row["kind"] == "image"]
    assert [(row["credits"], row["usd"], row["basis"]) for row in rows] == [(16, 0.2, "live_upper_bound")] * 2


# --- the live quote does not come -------------------------------------------------------------------

DOWN = [lambda body: (503, {"detail": "busy"}), lambda body: (422, {"detail": "audio: Input should be 'native' or 'off'"})]


@pytest.mark.parametrize("answer", DOWN)
def test_without_a_quote_the_estimate_says_that_it_is_a_snapshot_and_of_when(service, desk, answer):
    service.price = answer
    out = desk.check(desk.pictures())
    (row,) = [row for row in out["estimate"]["rows"] if row["kind"] == "image"]
    read = str(data.model("openclips-image")["price_read"])
    assert (row["basis"], row["snapshot"], row["price_read"], row["usd"]) == ("list", "unreachable", read, 0.05)
    ask = out["next"]["ask"]
    assert f"snapshot price of {read}" in ask and "the live price could not be read (the service answered " in ask
    assert "live price)" not in ask


def test_a_yes_to_a_live_price_does_not_pay_a_snapshot(service, desk):
    out = desk.check(desk.pictures())
    run = out["run"]["id"]
    desk.later()
    service.price = lambda body: (503, {"detail": "busy"})

    stopped = desk.pay(run, out["estimate"]["digest"])
    assert not stopped["ok"] and stopped["errors"][0]["field"] == "approve.estimate"
    assert stopped["next"]["who"] == "person" and "snapshot price of" in stopped["next"]["ask"]
    assert service.paid == []

    # a person may still say yes to the snapshot, in full knowledge
    went = desk.pay(run, stopped["estimate"]["digest"])
    assert went["ok"] and len(went["started"]) == 1, went["errors"]
    corekit.work(desk.top)
    assert desk.job(went)["state"] == "done" and len(service.paid) == 1


@pytest.mark.parametrize("answer", [TimeoutError("timed out"), (503, {"detail": "busy"}), (429, {"detail": "slow down"})])
def test_no_answer_does_not_take_back_a_fresh_live_price(service, desk, answer):
    """The yes counts, and the job's own last look at the price is what lets the money go."""
    out = desk.check(desk.pictures())

    def nobody(body):
        if isinstance(answer, Exception):
            raise answer
        return answer
    service.price = nobody
    went = desk.pay(out["run"]["id"], out["estimate"]["digest"])
    assert len(went["started"]) == 1 and went["estimate"]["digest"] == out["estimate"]["digest"], went["errors"]
    corekit.work(desk.top)
    assert desk.job(went)["usd"] == 0.0 and service.paid == []


def test_a_fresh_live_price_does_not_grow_older_than_it_may(service, desk):
    out = desk.check(desk.pictures())
    run = out["run"]["id"]
    service.price = lambda body: (503, {"detail": "busy"})
    for _ in range(3):   # a kept price keeps its own time, however often it stood in
        desk.later(jobs.FRESH_S * 0.4)
        last = desk.check(desk.pictures(), run=run)["estimate"]["rows"][0]
    assert last["snapshot"] == "unreachable"


def test_a_clear_no_takes_back_a_fresh_live_price(service, desk):
    out = desk.check(desk.pictures())
    service.price = lambda body: (422, {"detail": "size is not one of the values"})
    stopped = desk.pay(out["run"]["id"], out["estimate"]["digest"])
    assert stopped["started"] == [] and "size is not one of the values" in stopped["next"]["ask"]


@pytest.mark.parametrize("change", ["seconds", "shape"])
def test_only_the_very_same_question_keeps_its_price(service, desk, change):
    out = desk.check(_clips(desk, 1))
    service.price = lambda body: (503, {"detail": "busy"})
    plan = _clips(desk, 1)
    if change == "seconds":
        plan["items"][0]["seconds"] = plan["items"][0]["shots"][0]["seconds"] = 6
    else:
        plan["items"][0]["shape"], plan["sizes"] = "16:9", ["1280x720"]
    row = desk.check(plan, run=out["run"]["id"])["estimate"]["rows"][0]
    assert row["snapshot"] == "unreachable"


def test_a_yes_before_anyone_asked_does_not_pay_when_nobody_answers(service, desk):
    """An estimate that no call asked a live price for says that one is read before anything is paid."""
    out = desk.check(desk.pictures())
    run = out["run"]["id"]
    (desk.ws.root / "runs" / run / jobs.PRICES).unlink()   # as a run of an older version
    seen = runs.view(desk.ws, run)["estimate"]
    assert "The live price is read before anything is paid." in seen["note"]
    service.price = lambda body: (503, {"detail": "busy"})
    stopped = desk.pay(run, seen["digest"])
    assert stopped["started"] == [] and "could not be read" in stopped["next"]["ask"] and service.paid == []


def test_a_snapshot_is_never_paid_by_a_threshold_of_the_account(service, tmp_path):
    desk = Desk(tmp_path / "ws", auto_approve_under=5.0)
    out = desk.check(desk.pictures())
    desk.later()
    service.price = lambda body: (503, {"detail": "busy"})
    waits = desk.call("generate", account=desk.account, run=out["run"]["id"])
    assert waits["started"] == [] and waits["next"]["who"] == "person" and service.paid == []
    assert "Not auto-approved: the live price of img1 could not be read" in waits["warnings"][0]

    service.price = lambda body: 16
    went = desk.call("generate", account=desk.account, run=out["run"]["id"])
    assert len(went["started"]) == 1, went


def test_a_snapshot_is_never_paid_by_an_earlier_yes_to_a_ceiling(service, desk):
    service.price = lambda body: 140 if "duration" in body["params"] else 4
    out = desk.check(desk.film())
    run = out["run"]["id"]
    desk.pay(run, out["estimate"]["digest"], ceiling_usd=5.0)
    corekit.work(desk.top)
    desk.later()
    service.price = lambda body: (503, {"detail": "busy"})

    waits = desk.pick(run)
    assert waits["started"] == [] and len(service.paid) == 2, "the two stills, and no clip"
    assert waits["next"]["who"] == "person"
    assert "the live price of clip could not be read" in waits["next"]["ask"]


# --- the price moves between the yes and the money ---------------------------------------------------

@pytest.mark.parametrize("now", [18, 11])
def test_another_price_at_the_yes_asks_again(service, desk, now):
    out = desk.check(desk.pictures())
    service.price = lambda body: now
    stopped = desk.pay(out["run"]["id"], out["estimate"]["digest"])
    assert not stopped["ok"] and stopped["started"] == [] and service.paid == []
    assert f"(⚡{now}, live price)" in stopped["next"]["ask"]
    assert stopped["next"]["args"]["approve"] == {"estimate": stopped["estimate"]["digest"]}


def test_another_price_when_the_job_is_about_to_leave_stops_it_at_no_cost(service, desk):
    out = desk.check(desk.pictures())
    run = out["run"]["id"]
    went = desk.pay(run, out["estimate"]["digest"])
    service.price = lambda body: 18   # after the yes was taken, before the worker sends
    corekit.work(desk.top)

    job = desk.job(went)
    assert (job["state"], job["usd"]) == ("refused", 0.0) and service.paid == []
    assert "the yes was to ⚡16, and the service now asks ⚡18" in job["error"]

    asks = desk.call("generate", account=desk.account, run=run)
    assert asks["started"] == [] and asks["next"]["who"] == "person"
    assert "was not made. The price is not the one that was approved" in asks["next"]["ask"]
    assert "(⚡18, live price)" in asks["next"]["ask"]
    went = desk.pay(run, asks["estimate"]["digest"])
    corekit.work(desk.top)
    assert desk.job(went)["state"] == "done" and len(service.paid) == 1


def test_a_cast_sheet_follows_the_same_rules(service, desk):
    draw = {"action": "draw", "account": desk.account, "board": desk.board, "asset": "mug"}
    words = {"kind": corekit.thing_kind(), "name": "Mug", "what": "a red mug", "signature": "a chip on the rim"}
    first = desk.call("cast", **draw, **words)
    assert "(⚡16, live price)" in first["next"]["ask"] and "top-up credits only" in first["next"]["ask"], first["errors"]
    yes = {"estimate": first["estimate"]["digest"], "said": YES}

    service.price = lambda body: 18
    moved = desk.call("cast", **draw, approve=yes)
    assert not moved["ok"] and "(⚡18, live price)" in moved["next"]["ask"] and service.paid == []

    yes = {"estimate": moved["estimate"]["digest"], "said": YES}
    went = desk.call("cast", **draw, approve=yes)
    corekit.work(desk.top)
    assert corekit.job_json(desk.ws, went["job"]["id"])["state"] == "done"
    service.price = lambda body: 99
    again = desk.call("cast", **draw, approve=yes)
    assert again["job"]["id"] == went["job"]["id"] and len(service.paid) == 1


def test_a_quote_that_fails_when_the_job_is_about_to_leave_stops_it_at_no_cost(service, desk):
    out = desk.check(desk.pictures())
    went = desk.pay(out["run"]["id"], out["estimate"]["digest"])
    service.price = lambda body: (503, {"detail": "busy"})
    corekit.work(desk.top)
    job = desk.job(went)
    assert (job["state"], job["usd"]) == ("failed", 0.0) and "the last look at the price" in job["error"]
    assert service.paid == []


def test_the_price_with_its_files_is_the_next_estimate(service, desk):
    """No file leaves before a yes, so the first quote is asked without the picture. When the picture moves
    the price, the job stops, and the next Estimate has the price that was read with it."""
    service.price = lambda body: 150 if body.get("images") else 140 if "duration" in body["params"] else 4
    out = desk.check(desk.film())
    run = out["run"]["id"]
    desk.pay(run, out["estimate"]["digest"], ceiling_usd=5.0)
    corekit.work(desk.top)
    assert [job["item"] for job in desk.pick(run)["started"]] == ["clip"]
    corekit.work(desk.top)
    assert len(service.paid) == 2, "the clip was stopped"
    assert all(not body.get("images") for body in service.quotes[:-1]) and service.quotes[-1]["images"]

    asks = desk.call("generate", account=desk.account, run=run)
    assert "(⚡150, live price)" in asks["next"]["ask"]
    desk.pay(run, asks["estimate"]["digest"])
    corekit.work(desk.top)
    assert len(service.paid) == 3 and "duration" in service.paid[2]["params"]


@pytest.mark.parametrize("told, now, stops", [
    ({"credits": 16, "basis": "live"}, 16, False),
    ({"credits": 16, "basis": "live"}, 15, True),
    ({"credits": 16, "basis": "list", "snapshot": "unreachable"}, 17, True),
    ({"credits": 155.4, "basis": "list", "snapshot": "unreachable"}, 156, False),   # the service charges whole credits
    ({"credits": 945, "basis": "list", "snapshot": "files"}, 926, False),
    ({"credits": 945, "basis": "list", "snapshot": "files"}, 946, True),
    ({"credits": 16, "basis": "live_upper_bound"}, 11, False),
])
def test_which_price_still_holds(told, now, stops):
    if not stops:
        return openclips_api._still_the_price(told, {"credits": now, "usd": now * 0.0125, "basis": "live"})
    with pytest.raises(openclips_api.PriceChanged) as no:
        openclips_api._still_the_price(told, {"credits": now, "usd": now * 0.0125, "basis": "live"})
    assert no.value.price["credits"] == now


# --- no key -------------------------------------------------------------------------------------------

def test_without_a_key_nothing_is_asked_and_the_price_is_called_a_snapshot(desk, only_keys, monkeypatch):
    only_keys({})
    monkeypatch.setattr(network, "request", _closed)
    out = desk.call("plan", action="check", account=desk.account, plan=desk.pictures(model="openclips-wan-image"), dry_run=True)
    assert out["ok"], out["errors"]
    (row,) = [row for row in out["estimate"]["rows"] if row["kind"] == "image"]
    assert (row["snapshot"], row["credits"], row["price_read"]) == ("no_key", 16, "2026-12-23")
    assert "The price is a snapshot of 2026-12-23, because no API key is set." in out["estimate"]["note"]
    assert "top-up credits only" in out["estimate"]["note"]


# --- a price that hangs on a file ------------------------------------------------------------------------

def test_a_price_that_hangs_on_a_file_is_worked_out_here_and_says_so(service, tmp_path):
    ask = {"item": "talk", "take": "r1-a", "kind": "presenter", "model": "openclips-avatar-6", "makes": "runs/r_1/raw/talk-r1-a",
           "job": {"prompt": "", "seconds": 45.0, "resolution": "1080p", "shape": "9:16"}}
    estimate, (send,) = jobs.quote(corekit.stage(tmp_path / "ws"), "runs/r_00000001", [ask], jobs.Asking())
    assert service.calls == 1 and not service.quotes   # one look for the workspace that pays, and no question about the price
    assert send["quote"]["snapshot"] == "files" and send["quote"]["credits"] == 945
    assert "worked out from rates of" in estimate["note"] and "a higher price stops the job" in estimate["note"]
    assert jobs.unread(estimate) == []


# --- a large plan --------------------------------------------------------------------------------------

def _asks(count):
    return [{"item": f"i{n}", "take": "r1-a", "kind": "image", "model": "openclips-image", "makes": f"runs/r_1/raw/i{n}",
             "job": {"prompt": f"Mug {n}.", "shape": "1:1"}} for n in range(count)]


def test_a_large_plan_asks_a_few_at_a_time(service, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "ASK_S", 600.0)
    turn = threading.Barrier(openclips_api.QUOTES_AT_ONCE, timeout=600)   # opens only when that many are asked at once

    def price(body):
        turn.wait()
        return int(body["prompt"].split()[1].rstrip("."))
    service.price = price
    count = openclips_api.QUOTES_AT_ONCE * 10
    estimate, _ = jobs.quote(corekit.stage(tmp_path / "ws"), "runs/r_00000001", [*_asks(count), *_asks(count)], jobs.Asking())
    assert len(service.quotes) == count and service.most == openclips_api.QUOTES_AT_ONCE
    assert [row["credits"] for row in estimate["rows"]] == [*range(count), *range(count)]   # each request has its own price
    assert service.calls == count + 1   # the workspace is looked up once


@pytest.mark.parametrize("hangs", ["quotes", "workspace"])
def test_a_service_that_hangs_does_not_hold_up_the_answer(service, tmp_path, monkeypatch, hangs):
    service.gate = threading.Event()   # no quote comes back
    service.lost = hangs == "workspace"   # nor the look for the workspace, which has no time of its own
    monkeypatch.setattr(jobs, "ASK_S", 0.4)
    estimate, _ = jobs.quote(corekit.stage(tmp_path / "ws"), "runs/r_00000001", _asks(60), jobs.Asking())
    assert service.answered == 0, "the estimate is there while the service still answers nobody"
    service.gate.set()
    assert service.most <= openclips_api.QUOTES_AT_ONCE
    assert {row["snapshot"] for row in estimate["rows"]} == {"unreachable"} and "no answer in time" in estimate["note"]


def _clips(desk, count):
    return {"version": 1, "kind": "video", "format": "long-episode", "board": desk.board, "sizes": ["720x1280"], "items": [
        {"id": f"c{n}", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "720p",
         "shots": [{"seconds": 5, "seen": f"A watch on a dark stone, angle {n}."}]} for n in range(1, count + 1)]}


def test_a_large_plan_can_be_paid_while_the_service_is_slow(service, desk, monkeypatch):
    """Twelve clips, and in the time of one call the service answers eight or seven of them, then eight again.
    So the ones with no answer are others each time. No clock is in it: a question over the count times out."""
    room, left = itertools.cycle([8, 7]), [0]

    def answers(body):
        left[0] -= 1
        if left[0] < 0:
            raise TimeoutError("timed out")
        return 140
    service.price, ask = answers, openclips_api.live_quotes

    def one_call(asks, until):
        left[0] = next(room)
        return ask(asks, until)
    monkeypatch.setattr(openclips_api, "live_quotes", one_call)
    monkeypatch.setattr(openclips_api, "QUOTES_AT_ONCE", 1)   # one after the other, so the order is known

    out = desk.check(_clips(desk, 12))
    assert sum(row["basis"] == "live" for row in out["estimate"]["rows"]) == 8
    first = desk.pay(out["run"]["id"], out["estimate"]["digest"])   # the four that had no answer come first now
    assert first["started"] == [] and {row["basis"] for row in first["estimate"]["rows"]} == {"live"}
    second = desk.pay(out["run"]["id"], first["estimate"]["digest"])
    assert second["started"], second["errors"]


def test_a_live_price_that_changed_asks_again_also_while_it_is_fresh(service, desk):
    out = desk.check(_clips(desk, 2))
    service.price = lambda body: 150
    stopped = desk.pay(out["run"]["id"], out["estimate"]["digest"])
    assert stopped["started"] == [] and "(⚡150, live price)" in stopped["next"]["ask"]


# --- others on the same board ----------------------------------------------------------------------------

WORDS = {"what": "a red thing", "signature": "a chip on the rim"}


def _drawing(desk, name, **more):
    return desk.call("cast", action="draw", account=desk.account, board=desk.board, asset=name,
                     **({"name": name, "kind": corekit.thing_kind(), **WORDS} if not more else more))


@pytest.fixture
def order(service, desk, monkeypatch):
    """What happens, in its order: the lock of the board is taken and let go, a price is asked for and read."""
    happened, lease, quote = [], Workspace.lease, service._quote

    @contextlib.contextmanager
    def watched(ws, name, wait=None):
        with lease(ws, name, wait):
            happened.append("lock")
            try:
                yield
            finally:
                happened.append("free")

    def asked(body):
        happened.append("price asked")
        got = quote(body)
        happened.append("price read")
        return got
    monkeypatch.setattr(Workspace, "lease", watched)
    monkeypatch.setattr(service, "_quote", asked)
    return happened


def test_a_drawing_reads_its_price_before_it_takes_the_board_and_takes_it_once(order, desk):
    before = corekit.tree(desk.ws.root / "boards")
    seen = []
    desk.service.price = lambda body: seen.append(corekit.tree(desk.ws.root / "boards") == before) or 16
    first = _drawing(desk, "mug")
    assert order == ["price asked", "price read", "lock", "free"] and seen == [True], "and it wrote nothing before that"
    order.clear()
    went = _drawing(desk, "mug", approve={"estimate": first["estimate"]["digest"], "said": YES})
    assert went["ok"] and order == ["price asked", "price read", "lock", "free"], went["errors"]


def test_a_drawing_that_waits_for_its_price_holds_up_no_other(service, desk, monkeypatch):
    """One drawing stands at its price for as long as another one of the same board is asked about, from its start to its end."""
    monkeypatch.setattr(jobs, "ASK_S", 600.0)   # the one that stands there is not to run out of time
    at_its_price, go_on, done = threading.Event(), threading.Event(), {}

    def price(body):
        if "slow-one" in body["prompt"]:
            at_its_price.set()
            go_on.wait(600)
        return 16
    service.price = price
    waiting = threading.Thread(target=lambda: done.update(slow=_drawing(desk, "slow-one")), daemon=True)
    waiting.start()
    assert at_its_price.wait(600)
    other = _drawing(desk, "mug")
    assert "slow" not in done and other["errors"] == [] and "(⚡16, live price)" in other["next"]["ask"]
    go_on.set()
    waiting.join(600)
    assert done["slow"]["errors"] == [] and "(⚡16, live price)" in done["slow"]["next"]["ask"]


def test_a_look_that_sees_half_of_what_another_call_writes_is_no_answer(order, desk, monkeypatch):
    """The look for the price holds no lock. What is wrong with it is asked again under the lock."""
    view, looks = board_ops.status.view, []

    def half(*args):
        looks.append(1)
        if len(looks) == 1:
            raise Refused({"class": "time", "field": "board", "rule": "half written", "got": None, "fix": ""})
        return view(*args)
    monkeypatch.setattr(board_ops.status, "view", half)
    out = _drawing(desk, "mug")
    assert out["errors"] == [] and "(⚡16, live price)" in out["next"]["ask"]
    assert order == ["lock", "free", "price asked", "price read", "lock", "free"], "and the price is not read under it"


# --- the training of an avatar ---------------------------------------------------------------------------

def _photo(desk):
    return corekit.put(desk.ws.root / "inbox", "ana.png", corekit.png((200, 160, 140), size=64))


def _train(desk, **more):
    return desk.call("cast", action="register", account=desk.account, files=[_photo(desk)], kind="character", name="Ana",
                     payload={"train_avatar": True, "rights_attested": True}, **more)


def test_the_training_of_an_avatar_is_asked_about_at_its_live_price(service, desk):
    service.price = lambda body: 30
    out = _train(desk)
    (asked,) = service.quotes
    assert asked["name"] == "Ana" and asked["rightsAttested"] is True
    assert all(url.startswith("https://") and "ana" not in url for url in asked["sourceImageUrls"])   # no photo has left
    row = out["estimate"]["rows"][0]
    assert (row["credits"], row["usd"], row["basis"]) == (30, 0.375, "live")
    ask = out["next"]["ask"]
    assert "$0.38" in ask and "30 credits" in ask and "The price is live, read from the service on" in ask and "top-up credits only" in ask


def test_another_price_of_a_training_asks_again_and_so_does_a_list_price(service, desk):
    service.price = lambda body: 16
    out = _train(desk)
    service.price = lambda body: 25   # as the list price
    moved = _train(desk, approve={"estimate": out["estimate"]["digest"], "said": YES})
    assert moved["errors"] and moved["estimate"]["credits"] == 25 and service.paid == []
    service.price = lambda body: (503, {"detail": "busy"})
    listed = _train(desk, approve={"estimate": moved["estimate"]["digest"], "said": YES})
    assert listed["errors"] and listed["estimate"]["rows"][0]["snapshot"] == "unreachable" and service.paid == []
    assert "could not be read (the service answered 503: busy)" in listed["next"]["ask"]


@pytest.mark.parametrize("now, trained", [(16, True), (30, False)])
def test_a_training_looks_at_its_price_once_more_before_it_is_paid(service, desk, monkeypatch, now, trained):
    made = []
    monkeypatch.setattr(openclips_api, "upload_creative", lambda *_: {"creative_id": 5, "image_url": "https://cdn.example.com/ana.png"})
    monkeypatch.setattr(openclips_api, "sync_cast_element", lambda *_, **kw: made.append("element") or {
        "id": 7, "type": "character", "name": kw["name"], "status": "ready", "images": [], "avatar_id": kw.get("avatar_id")})
    monkeypatch.setattr(openclips_api, "train_avatar", lambda *_, **kw: made.append("training") or {"id": 9, "trainingStatus": "training"})
    out = _train(desk)
    service.price = lambda body: now if "https://cdn.example.com/ana.png" in body["sourceImageUrls"] else 16
    went = _train(desk, approve={"estimate": out["estimate"]["digest"], "said": YES})
    if trained:
        assert went["ok"] and "training" in made, went["errors"]
    else:
        assert made == [] and "the yes was to ⚡16, and the service now asks ⚡30" in went["errors"][0]["rule"]


def test_a_training_without_a_key_says_that_its_price_is_a_list_price(desk, only_keys, monkeypatch):
    only_keys({})
    monkeypatch.setattr(network, "request", _closed)
    out = _train(desk)
    assert out["estimate"]["rows"][0]["snapshot"] == "no_key" and "because no API key is set" in out["next"]["ask"]


# --- what the service takes and what it charged on 2026-12-23 --------------------------------------------

@pytest.mark.parametrize("mode, word", [("native", "native"), ("silent", "off"), (None, None)])
def test_kling_3_takes_words_for_its_sound(mode, word):
    record = data.model("openclips-kling")
    request = openclips_api.prepare(record, {"prompt": "x", "shape": "9:16", "seconds": 5, "resolution": "1080p",
                                             **({"audio_mode": mode} if mode else {})})
    assert request["params"].get("audio") == word


def test_a_model_that_takes_a_boolean_still_gets_one():
    record = data.model("openclips-wan-video")
    request = openclips_api.prepare(record, {"prompt": "x", "shape": "9:16", "seconds": 5, "resolution": "720p", "audio_mode": "silent"})
    assert request["params"]["audio"] is False


@pytest.mark.parametrize("model, job, credits", [   # free quotes and the public rate card, both of 2026-12-23
    ("openclips-wan-image", {"shape": "1:1"}, 16),
    ("openclips-qwen-image", {"shape": "9:16"}, 18),
    ("openclips-nano-banana-2", {"shape": "1:1"}, 11),
    ("openclips-nano-banana-pro", {"shape": "1:1"}, 11),
    ("openclips-kling", {"shape": "9:16", "seconds": 5, "resolution": "720p"}, 76),
    ("openclips-kling", {"shape": "9:16", "seconds": 5, "resolution": "1080p"}, 102),
    ("openclips-kling", {"shape": "9:16", "seconds": 10, "resolution": "720p"}, 152),
    ("openclips-kling", {"shape": "9:16", "seconds": 10, "resolution": "1080p"}, 203),
    ("openclips-minimax", {"shape": "9:16", "seconds": 5, "resolution": "768P"}, 49),
    ("openclips-minimax", {"shape": "9:16", "seconds": 6, "resolution": "768P"}, 58),
    ("openclips-minimax", {"shape": "9:16", "seconds": 10, "resolution": "768P"}, 97),
    ("openclips-minimax", {"shape": "9:16", "seconds": 5, "resolution": "2K"}, 79),
    ("openclips-minimax", {"shape": "9:16", "seconds": 6, "resolution": "2K"}, 95),
    ("openclips-minimax", {"shape": "9:16", "seconds": 10, "resolution": "2K"}, 157),
])
def test_the_refreshed_snapshots_are_the_live_prices_of_that_day(model, job, credits):
    record = data.model(model)
    cost = openclips_api.cost(record, openclips_api.prepare(record, {"prompt": "x", **job}))
    assert (cost["credits"], cost["usd"], cost["read"]) == (credits, round(credits * 0.0125, 4), "2026-12-23")


# --- a room from one photo, read on 2026-12-27 -------------------------------------------------------------

@pytest.mark.parametrize("job, credits", [   # free quotes of the live service, to the credit
    ({"seconds": 5, "resolution": "480p"}, 11),
    ({"seconds": 15, "resolution": "480p"}, 31),
    ({"seconds": 5, "resolution": "768p"}, 26),
    ({"seconds": 5, "resolution": "1080p"}, 46),
])
def test_a_filmed_room_costs_what_the_service_asks(job, credits):
    record = data.model("openclips-p-video-2-pro")
    request = openclips_api.prepare(record, {"prompt": "x", "shape": "9:16", **job})
    cost = openclips_api.cost(record, request)
    assert (cost["credits"], cost["usd"], cost["read"]) == (credits, round(credits * 0.0125, 4), "2026-12-27")
    assert request["params"]["mode"] == "cost", "without it the service takes its dearest way"
    assert not {"audio", "generateAudio"} & set(request["params"])
