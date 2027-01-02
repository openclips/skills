"""Offline generation waves must keep all approved requests priced and every hold unique."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from adapters import providers
from core import data, files, jobs, runs, tools
from core.answer import Refused
from tests import corekit


class Transcripts:
    def __init__(self):
        self.sent = []
        self.failure = None

    def prepare(self, rec, job):
        return dict(job)

    def cost(self, rec, req, usage=None):
        return {"usd": 0.01, "basis": "list"}

    def submit(self, rec, req, folder):
        self.sent.append(req["audio"]["file"])
        if self.failure:
            raise self.failure
        return {"id": len(self.sent)}

    def collect(self, rec, handle, dest):
        dest.write_text('{"text":"hello","words":[]}')
        return {"state": "done"}


@pytest.fixture
def batch(tmp_path, monkeypatch):
    registry = data.registry()
    assert registry["models"]["openclips-scribe"]["max_concurrent"] == 3
    monkeypatch.setattr(data, "registry", lambda: registry)
    fake = Transcripts()
    monkeypatch.setattr(data, "adapter", lambda model: fake)
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Audio", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
    scoped = ws.for_account(acc)
    items = []
    for i in range(6):
        source = f"take{i}.mp4"
        scoped.write(scoped.path(source), corekit.mp4(seconds=5))
        items.append({"id": f"tx{i}", "job": "speech", "source": source, "seconds": 5})
    plan = {"version": 1, "kind": "video", "board": board, "format": "short-edit", "sizes": ["instagram/reel"],
            "models": {"speech": "openclips-scribe"}, "items": items}
    return SimpleNamespace(ws=ws, account=acc, scoped=scoped, plan=plan, fake=fake, registry=registry)


def _check(b):
    checked = tools.call(b.ws, "plan", {"account": b.account, "action": "check", "plan": b.plan})
    assert checked["ok"], checked["errors"]
    b.run = checked["run"]["id"]
    b.approve = {"estimate": checked["estimate"]["digest"], "said": "Proceed with this batch"}
    return checked["estimate"]


def _generate(b, **args):
    return tools.call(b.ws, "generate", {"account": b.account, "run": b.run, **args})


def test_the_budget_of_the_account_keeps_room_for_the_second_wave_until_it_starts(batch):
    b = batch
    quote = _check(b)
    tools.call(b.ws, "account", {"action": "update", "account": b.account, "budget_ceiling": quote["total_usd"]})
    assert len(_generate(b, approve=b.approve)["started"]) == 3
    assert jobs.budget(b.scoped)["held_usd"] == jobs.budget(b.scoped)["kept_usd"] == 0.03
    with pytest.raises(Refused):
        jobs.check_budget(b.scoped, 0.005)
    corekit.work(b.ws)
    assert len(_generate(b, approve=b.approve)["started"]) == 3, "its own room is not counted twice"
    assert jobs.budget(b.scoped)["kept_usd"] == 0 and jobs.budget(b.scoped)["used_usd"] == 0.06


def test_a_plan_that_became_smaller_gives_its_room_back(batch):
    b = batch
    _check(b)
    tools.call(b.ws, "account", {"action": "update", "account": b.account, "budget_ceiling": 1.0})
    _generate(b, approve=b.approve)
    smaller = {**b.plan, "items": b.plan["items"][:4]}
    assert tools.call(b.ws, "plan", {"account": b.account, "action": "check", "run": b.run, "plan": smaller})["ok"]
    assert jobs.budget(b.scoped)["kept_usd"] == 0.01


def test_six_transcripts_in_two_waves_keep_one_estimate_and_never_double_hold(batch):
    b = batch
    quote = _check(b)
    assert quote["to_pay_usd"] == quote["total_usd"] == 0.06
    assert len(quote["leaves"]) == 6 and not b.ws.host.held
    # A ceiling covering only the first wave cannot authorize the whole estimate.
    short = _generate(b, approve={**b.approve, "ceiling_usd": 0.03})
    assert not short["ok"] and short["errors"][0]["field"] == "approve.ceiling_usd"
    assert not b.ws.host.held and not files.run(b.scoped, b.run)["takes"]
    first = _generate(b, approve=b.approve)
    assert first["ok"] and [j["item"] for j in first["started"]] == ["tx0", "tx1", "tx2"]
    assert first["deferred"] == {"openclips-scribe": {"limit": 3, "waiting": 3}}
    assert first["next"]["tool"] == "job" and "limit 3" in first["next"]["why"]
    assert first["estimate"]["digest"] == quote["digest"] and first["estimate"]["leaves"] == quote["leaves"]
    assert first["estimate"]["to_pay_usd"] == first["money"]["held_usd"] == 0.03
    assert len(files.run(b.scoped, b.run)["takes"]) == 3
    replay = _generate(b, approve=b.approve)
    assert not replay["started"] and "limit 3" in replay["did"]
    assert len(b.ws.host.held) == 3 and len(b.ws.host.waiting) == 3
    corekit.work(b.ws)
    waited = tools.call(b.ws, "job", {"account": b.account, "action": "wait",
                                      "job": first["started"][0]["id"], "wait_s": 0})
    assert waited["next"]["tool"] == "generate" and waited["next"]["args"]["approve"]["estimate"] == quote["digest"]
    second = tools.call(b.ws, "generate", waited["next"]["args"])
    assert [j["item"] for j in second["started"]] == ["tx3", "tx4", "tx5"]
    assert "deferred" not in second
    corekit.work(b.ws)
    done = _generate(b, approve=b.approve)
    assert done["ok"] and not done["started"] and done["money"]["spent_usd"] == 0.06
    assert done["estimate"]["digest"] == quote["digest"] and done["estimate"]["to_pay_usd"] == 0
    assert b.fake.sent == [it["source"] for it in b.plan["items"]]
    assert len(set(b.ws.host.held)) == len(b.ws.host.held) == len(files.manifest(b.scoped, b.run)["rows"]) == 6


def test_one_completed_job_frees_one_slot_and_explicit_overrides_are_independent(batch):
    b = batch
    for item in b.plan["items"][-2:]:
        item["model"] = "scribe-v2"
    _check(b)
    first = _generate(b, approve=b.approve)
    assert [j["item"] for j in first["started"]] == ["tx0", "tx1", "tx2", "tx4", "tx5"]
    assert [j["model"] for j in first["started"][-2:]] == ["scribe-v2", "scribe-v2"]
    _, job_id = b.ws.host.waiting.pop(0).split(":")
    assert jobs.run(b.scoped, job_id)["state"] == "done"
    refill = _generate(b, approve=b.approve)
    assert [j["item"] for j in refill["started"]] == ["tx3"]
    assert len([j for j in refill["jobs"] if j["model"] == "openclips-scribe"]) == 3


@pytest.mark.parametrize("error", [providers.Refused("too_many_running"), providers.PreSendError("failed before send")])
def test_refusal_requires_new_approval_even_below_auto_threshold(batch, error):
    b = batch
    assert tools.call(b.ws, "account", {"action": "update", "account": b.account, "auto_approve_under": 1.0})["ok"]
    _check(b)
    first = _generate(b, approve={**b.approve, "ceiling_usd": 1.0})
    b.fake.failure = error
    corekit.work(b.ws)
    observed = _generate(b)
    assert observed["next"]["who"] == "person" and not observed["started"]
    assert observed["estimate"]["digest"] != b.approve["estimate"]
    assert not _generate(b, approve=b.approve)["ok"]
    assert len(first["started"]) == len(b.fake.sent) == 3 and not b.ws.host.waiting


def test_uncertain_submission_keeps_capacity_and_asks_for_settlement(batch):
    b = batch
    _check(b)
    _generate(b, approve=b.approve)
    _, job_id = b.ws.host.waiting.pop(0).split(":")
    b.fake.failure = TimeoutError("lost response")
    assert jobs.run(b.scoped, job_id)["state"] == "uncertain"
    again = _generate(b, approve=b.approve)
    assert again["started"] == [] and again["money"]["uncertain_usd"] == 0.01
    assert again["next"]["who"] == "person" and again["next"]["args"]["action"] == "settle"
    assert again["next"]["args"]["job"] == job_id and len(b.fake.sent) == 1


def test_cap_changes_only_dispatch_and_never_promotes_a_dependency(batch):
    b = batch
    quote = _check(b)
    b.registry["models"]["openclips-scribe"]["max_concurrent"] = 1
    assert runs.view(b.scoped, b.run)["estimate"] == quote
    assert len(_generate(b, approve=b.approve)["started"]) == 1
    held = [dict(model="one", state=s) for s in ("sent", "accepted", "done", "refused")]
    candidate = {"record": {"name": "one", "max_concurrent": 3}, "waits": None}
    dependent = {**candidate, "waits": {"for": "ref", "item": "vo"}}
    ready, waiting = runs._ready_wave([dependent, candidate, candidate], held)
    assert ready == [candidate] and waiting["one"]["waiting"] == 1
    with pytest.raises(Refused):
        runs._ready_wave([{"record": {"name": "one", "max_concurrent": False}, "waits": None}], [])
