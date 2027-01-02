"""The `budget_ceiling` of an Account caps everything together: what was paid, what is held and what may still be billed, with
the new Estimate, on each way on which an Account can pay."""
from __future__ import annotations

import contextlib
import threading
from pathlib import Path

import pytest

from adapters import env, library, network, video_lab
from adapters.providers import google, openclips_api
from adapters.research import sources
from core import jobs, render_ops, research, tools, workspace
from core.answer import Refused
from tests import corekit

PLAN = {"version": 1, "kind": "static", "format": "plain-picture", "sizes": ["2048x2048"],
        "items": [{"id": "bg", "job": "image", "shape": "1:1", "seen": "A wooden table."}, {"id": "p1", "job": "panel", "refs": ["bg"]}]}


@pytest.fixture
def brand(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Kora", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "plain"})["board"]["id"]
    return ws, account, board


def ceiling(ws, account, usd):
    assert tools.call(ws, "account", {"action": "update", "account": account, "budget_ceiling": usd})["ok"]


def ask_of(n: int = 0) -> dict:
    return {"item": f"img{n}", "take": "r1-a", "kind": "image", "model": "openclips-image",
            "job": {"prompt": f"a red mug, {n}", "shape": "1:1", "pictures": []}, "makes": f"runs/r_0000000{n}/raw/img{n}"}


def paid(scoped, usd: float, state: str = "done", n: int = 9) -> None:
    """A job of this Account that stands there already."""
    scope = f"runs/r_0000000{n}"
    estimate, sends = jobs.quote(scoped, scope, [ask_of(n)])
    before = scoped.top.read_json(scoped.top.path("accounts", scoped.account_id, "account.json"))
    scoped.top.write_json(scoped.top.path("accounts", scoped.account_id, "account.json"), {k: v for k, v in before.items() if k != "budget_ceiling"})
    (job,) = jobs.pay(scoped, scope, estimate, sends, {"estimate": estimate["digest"], "said": "yes"})
    scoped.top.write_json(scoped.top.path("accounts", scoped.account_id, "account.json"), before)
    over = state in ("done", "failed", "refused")
    jobs._write(scoped, {**job, "state": state, "held_usd": usd, "usd": usd if over else None})


# --- each way to pay -------------------------------------------------------------------------------

def _generate(ws, account, board, tmp_path, monkeypatch):
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": {**PLAN, "board": board}})
    assert checked["ok"], checked["errors"]
    return "generate", {"account": account, "run": checked["run"]["id"]}, checked["estimate"]


def _draw(ws, account, board, tmp_path, monkeypatch):
    args = {"action": "draw", "account": account, "board": board, "asset": "mug", "kind": corekit.thing_kind(), "name": "The mug", "what": "a red mug", "signature": "a chipped rim"}
    out = tools.call(ws, "cast", args)
    assert out["ok"], out["errors"]
    return "cast", args, out["estimate"]


def _learn(ws, account, board, tmp_path, monkeypatch):
    args = {"action": "learn", "account": account, "board": board, "words": "warm paper collage"}
    monkeypatch.setattr("core.steps.style._host_learn", lambda *_: None)   # a host that reads with a model of its own key
    out = tools.call(ws, "style", args)
    assert out["ok"], out["errors"]
    return "style", args, out["estimate"]


def _avatar(ws, account, board, tmp_path, monkeypatch):
    photo = tmp_path / "ana.png"
    photo.write_bytes(corekit.png((40, 80, 120), size=600))
    monkeypatch.setattr(library, "register_asset", lambda **_: {"workspace_id": "1", "avatar": {"id": 7, "ref": "avatar:7", "training_status": "ready", "seedance_ready": True}})
    args = {"action": "register", "account": account, "name": "Ana", "kind": "character", "payload": {"files": [str(photo)], "train_avatar": True, "rights_attested": True}}
    out = tools.call(ws, "cast", args)
    assert out["ok"], out["errors"]
    return "cast", args, out["estimate"]


def _critic(ws, account, board, tmp_path, monkeypatch):
    monkeypatch.setattr("core.render_ops.estimate_critic", lambda *_: {"digest": "c" * 16, "to_pay_usd": 0.4, "total_usd": 0.4, "rows": [], "leaves": [], "modes": ["visual"]})
    monkeypatch.setattr("core.render_ops.verify", lambda ws_, args: {"ok": True, "did": "render verify: ready", "status": "ready", "errors": [], "warnings": [], "files": [],
                                                                   "usd": 0.3 if args.get("critic") else 0.0, "next": {"who": "none", "why": ""}})
    monkeypatch.setattr("core.steps.render._index_finished_run", lambda *_: None)
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": {**PLAN, "board": board}})
    args = {"action": "verify", "account": account, "run": checked["run"]["id"], "critic": True}
    return "render", args, tools.call(ws, "render", args)["critic_estimate"]


def _deconstruct(ws, account, board, tmp_path, monkeypatch):
    film = tmp_path / "ad.mp4"
    film.write_bytes(b"a film")
    monkeypatch.setattr(video_lab.video_engine, "probe_video", lambda p: {"duration_s": 24.0, "width": 1080, "height": 1920, "fps": 30.0, "has_audio": True, "bytes": 1024})
    monkeypatch.setattr(video_lab, "deconstruct_video", lambda *_, **__: {"cost_usd": 0.02, "telemetry": {}})
    monkeypatch.setattr(video_lab, "render_deconstruct_markdown", lambda _: "# An ad")
    args = {"action": "scout", "account": account, "sub_action": "deconstruct", "payload": {"source": str(film)}}
    out = tools.call(ws, "account", args)
    assert out["ok"], out["errors"]
    return "account", args, out["estimate"]


def _scout(ws, account, board, tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "fetch_source", lambda source, query, max_usd: {"source": source, "cost_usd": 0.04, "items": []})
    payload = {"source": "apify_tiktok", "count": 10, "query": {"search": "espresso"}}

    def now():   # its digest holds the ceiling, so it is asked for after each change of that
        return tools.call(ws, "account", {"action": "scout", "account": account, "sub_action": "estimate", "payload": payload})["estimate"]
    return "account", {"action": "scout", "account": account, "sub_action": "fetch", "payload": payload}, now


WAYS = [_generate, _draw, _learn, _avatar, _critic, _deconstruct, _scout]


@pytest.mark.parametrize("way", WAYS)
def test_an_approved_payment_stops_when_all_of_them_together_would_pass_the_ceiling(brand, tmp_path, monkeypatch, way):
    ws, account, board = brand
    scoped = ws.for_account(account)
    tool, args, estimate = way(ws, account, board, tmp_path, monkeypatch)
    now = estimate if callable(estimate) else lambda: estimate
    price = now().get("to_pay_usd") or now()["total_usd"]
    paid(scoped, price)
    ceiling(ws, account, price * 1.5)   # enough for the Estimate alone

    out = tools.call(ws, tool, {**args, "approve": {"estimate": now()["digest"], "said": "yes"}})

    assert not out["ok"] and out["errors"][0]["class"] == "budget", out
    assert jobs.budget(scoped)["used_usd"] == pytest.approx(price, abs=1e-3)
    ceiling(ws, account, price * 2.5)
    again = tools.call(ws, tool, {**args, "approve": {"estimate": now()["digest"], "said": "yes"}})
    assert again["ok"], again["errors"]
    assert jobs.budget(scoped)["used_usd"] > price, "what this way paid counts for the next one"


def test_three_estimates_of_four_dollars_do_not_pass_under_five(brand):
    ws, account, _ = brand
    scoped = ws.for_account(account)
    paid(scoped, 4.0)
    ceiling(ws, account, 5.0)
    with pytest.raises(Refused) as no:
        jobs.check_budget(scoped, 4.0)
    said = no.value.errors[0]
    assert "$4.00 is paid or held, this adds $4.00" in said["rule"] and "`budget_ceiling` is $5.00" in said["rule"]
    assert "`budget_ceiling: 8.00`" in said["fix"] and account in said["fix"] and "Ask the person" in said["fix"]


@pytest.mark.parametrize("state, counts", [("reserved", True), ("sent", True), ("accepted", True), ("uncertain", True), ("done", True), ("failed", True), ("refused", False)])
def test_what_is_held_or_may_be_billed_counts_like_what_was_paid(brand, state, counts):
    ws, account, _ = brand
    scoped = ws.for_account(account)
    paid(scoped, 4.0 if counts else 0.0, state)
    ceiling(ws, account, 5.0)
    assert jobs.budget(scoped)["left_usd"] == (1.0 if counts else 5.0)


def test_two_calls_at_once_do_not_slip_under_the_ceiling_together(brand, monkeypatch):
    ws, account, _ = brand
    scoped = ws.for_account(account)
    asks = [(f"runs/r_0000000{n}", *jobs.quote(scoped, f"runs/r_0000000{n}", [ask_of(n)])) for n in range(4)]
    price = asks[0][1]["total_usd"]
    ceiling(ws, account, price * 1.5)
    together, look, done = threading.Barrier(4), jobs.budget, []

    def slow(*asked):   # each has looked before any of them goes on
        now = look(*asked)
        threading.Event().wait(0.05)
        return now
    monkeypatch.setattr(jobs, "budget", slow)

    def pay(scope, estimate, sends):
        together.wait()
        try:
            done.append(jobs.pay(scoped, scope, estimate, sends, {"estimate": estimate["digest"], "said": "yes"})[0]["id"])
        except Refused as no:
            done.append(no.errors[0]["class"])
    threads = [threading.Thread(target=pay, args=one) for one in asks]
    [one.start() for one in threads]
    [one.join() for one in threads]

    assert sorted(done)[:3] == ["budget"] * 3 and look(scoped)["used_usd"] == pytest.approx(price)


def test_the_same_yes_again_starts_nothing_and_is_not_refused(brand):
    ws, account, _ = brand
    scoped = ws.for_account(account)
    estimate, sends = jobs.quote(scoped, "runs/r_00000001", [ask_of(1)])
    ceiling(ws, account, estimate["total_usd"])
    yes = {"estimate": estimate["digest"], "said": "yes"}
    (first,) = jobs.pay(scoped, "runs/r_00000001", estimate, sends, yes)
    assert jobs.budget(scoped)["left_usd"] == 0
    assert jobs.pay(scoped, "runs/r_00000001", estimate, sends, yes)[0]["id"] == first["id"]


def test_the_threshold_for_small_sums_stops_at_the_ceiling_too(brand, tmp_path, monkeypatch):
    ws, account, board = brand
    tool, args, estimate = _generate(ws, account, board, tmp_path, monkeypatch)
    paid(ws.for_account(account), 1.0)
    tools.call(ws, "account", {"action": "update", "account": account, "budget_ceiling": 1.0, "auto_approve_under": 5.0})
    out = tools.call(ws, tool, args)
    assert not out["ok"] and out["errors"][0]["class"] == "budget"


def test_an_account_without_a_ceiling_pays_as_before_and_context_shows_what_is_left_of_one(brand, tmp_path, monkeypatch):
    ws, account, board = brand
    scoped = ws.for_account(account)
    paid(scoped, 900.0)
    assert jobs.budget(scoped) is None and "budget" not in tools.call(ws, "context", {"account": account, "include_catalog": False})
    tool, args, estimate = _generate(ws, account, board, tmp_path, monkeypatch)
    assert tools.call(ws, tool, {**args, "approve": {"estimate": estimate["digest"], "said": "yes"}})["started"]
    ceiling(ws, account, 1000.0)
    left = tools.call(ws, "context", {"account": account, "include_catalog": False})["budget"]
    assert left["ceiling_usd"] == 1000 and left["used_usd"] == pytest.approx(900 + estimate["total_usd"])


def test_a_payment_without_a_job_is_released_only_by_a_clear_no(brand, tmp_path, monkeypatch):
    from adapters import providers
    ws, account, board = brand
    scoped = ws.for_account(account)
    tool, args, estimate = _avatar(ws, account, board, tmp_path, monkeypatch)
    ceiling(ws, account, 5.0)
    yes = {**args, "approve": {"estimate": estimate["digest"], "said": "yes"}}
    monkeypatch.setattr(library, "register_asset", lambda **_: (_ for _ in ()).throw(providers.Refused("no such photo")))
    assert not tools.call(ws, tool, yes)["ok"] and jobs.budget(scoped)["used_usd"] == 0
    monkeypatch.setattr(library, "register_asset", lambda **_: (_ for _ in ()).throw(TimeoutError("the line went dead")))
    assert not tools.call(ws, tool, yes)["ok"] and jobs.budget(scoped)["used_usd"] == pytest.approx(estimate["total_usd"])


def test_an_agent_tool_belongs_to_no_account_so_no_ceiling_counts_it(brand):
    """It stands at the top of the Workspace, and a person says yes to each of its Estimates (ADR-0017)."""
    ws, account, _ = brand
    ceiling(ws, account, 0.0)
    ask = {**ask_of(1), "makes": "agent-tools/u_0000000000000001/made/t1"}
    estimate, sends = jobs.quote(ws, "agent-tools/u_0000000000000001", [ask])
    (job,) = jobs.pay(ws, "agent-tools/u_0000000000000001", estimate, sends, {"estimate": estimate["digest"], "said": "yes"})
    assert job["state"] == "reserved" and jobs.budget(ws) is None and jobs.budget(ws.for_account(account))["used_usd"] == 0


# --- a sum that the person names ------------------------------------------------------------------

@pytest.mark.parametrize("way", WAYS)
def test_a_yes_that_names_a_smaller_sum_pays_nothing_and_says_both_numbers(brand, tmp_path, monkeypatch, way):
    ws, account, board = brand
    tool, args, estimate = way(ws, account, board, tmp_path, monkeypatch)
    now = estimate if callable(estimate) else lambda: estimate
    price = now().get("to_pay_usd") or now()["total_usd"]
    ceiling(ws, account, 100.0)
    out = tools.call(ws, tool, {**args, "approve": {"estimate": now()["digest"], "said": "Go ahead, up to $0.001, nothing more."}})
    assert not out["ok"] and out["errors"][0]["field"] == "approve.said", out
    assert "the person named $0.00" in out["errors"][0]["rule"] and jobs.dollars(price) in out["errors"][0]["rule"] and jobs.budget(ws.for_account(account))["used_usd"] == 0
    assert tools.call(ws, tool, {**args, "approve": {"estimate": now()["digest"], "said": "yes, up to $5 is fine"}})["ok"]


@pytest.mark.parametrize("said, usd, credits, rows, fine", [
    ("up to $5 is fine", 3.0, None, 1, True), ("I can pay up to $1, nothing more. (yes, do it)", 5.0, None, 1, False), ("yes, at most 20 credits", 0.25, 20, 1, True), ("yes, at most 20 credits", 0.2625, 21, 1, False),
    ("$0.44 is fine", 0.4375, 35, 1, True), ("da, do 3 dolara", 3.01, None, 1, False), ("da, do 3 dolara", 2.99, None, 1, True), ("yes, 10 credits for each", 0.25, 20, 2, True), ("yes, 9 credits each", 0.25, 20, 2, False),
    ("the last film was $9, now at most $2 (yes, do it)", 3.0, None, 1, False), ("yes, make the ad for the $2 mug (yes, make it)", 3.0, None, 1, True), ("yes, five dollars is ok", 4.9, None, 1, True), ("yes, fifty credits at most", 1.0, 80, 1, False),
    ("yes, up to 1,300 credits", 15.0, 1200, 1, True), ("sí, no más de 5 dólares", 6.0, None, 1, False), ("yes, all three clips in 9:16 (yes, make them)", 6.0, 480, 3, True)])
def test_the_sum_in_a_yes_is_held_beside_the_estimate(said, usd, credits, rows, fine):
    each = [{"usd": usd / rows, **({"credits": credits / rows} if credits is not None else {})} for _ in range(rows)]
    estimate = {"digest": "a" * 16, "total_usd": usd, "rows": each}
    if fine:
        jobs.check_approval_said(said, estimate)
    else:
        with pytest.raises(Refused) as no:
            jobs.check_approval_said(said, estimate)
        assert jobs.dollars(usd) in no.value.errors[0]["rule"] and "Tell the person both numbers" in no.value.errors[0]["fix"]


def test_what_waits_for_a_pick_is_no_part_of_the_sum():
    rows = [{"usd": 0.5, "credits": 40, "pays": True}, {"usd": 2.0, "credits": 160, "pays": False, "waits": "it starts on the take that a person picks"}]
    jobs.check_approval_said("yes, 40 credits", {"digest": "a" * 16, "total_usd": 0.5, "rows": rows})


# --- what may have been billed stays counted ------------------------------------------------------

def scout(ws, account, search, **more):
    payload = {"source": "apify_tiktok", "count": 10, "query": {"search": search}, **more}
    digest = tools.call(ws, "account", {"action": "scout", "account": account, "sub_action": "estimate", "payload": payload})["estimate"]["digest"]
    return {"action": "scout", "account": account, "sub_action": "fetch", "payload": payload, "approve": {"estimate": digest, "said": "yes"}}


@pytest.fixture
def apify(monkeypatch):
    """Apify's own answers: the run, and then the rows that it found."""
    monkeypatch.setitem(env._file, "APIFY_TOKEN", "test-token")
    answers = {"run": {"id": "r1", "status": "SUCCEEDED", "usageTotalUsd": 0.05, "defaultDatasetId": "d1"}, "rows": [], "asked": []}

    def call(method, url, **more):
        answers["asked"].append(url)
        got = answers["run"] if method == "POST" else answers["rows"]
        if isinstance(got, Exception):
            raise got
        return {"data": got} if method == "POST" else got
    monkeypatch.setattr(network, "call", call)
    return answers


def test_two_fetches_at_once_are_asked_for_no_more_than_the_budget_has(brand, monkeypatch):
    ws, account, _ = brand
    scoped = ws.for_account(account)
    ceiling(ws, account, 0.08)
    caps = []
    monkeypatch.setattr(sources, "fetch_source", lambda source, query, max_usd: caps.append(max_usd) or {"source": source, "cost_usd": max_usd, "items": []})
    calls = [scout(ws, account, search) for search in ("coffee", "tea")]
    held = [research.check_scout_approval(ws, account, research.estimate_scout_fetch(ws, account, call["payload"]), call["approve"], consume=True) for call in calls[:1]]
    assert held[0]["clamped_max_usd"] == 0.05 and jobs.budget(scoped)["left_usd"] == 0.03
    second = tools.call(ws, "account", calls[1])
    assert not second["ok"] and second["errors"][0]["class"] == "budget" and caps == []


@pytest.mark.parametrize("more, also", [({}, {}), ({"max_usd": 0.3}, {}), ({}, {"ceiling_usd": 0.3}), ({"max_usd": 0.3}, {"ceiling_usd": 0.3})])
def test_a_fetch_is_asked_for_no_more_than_the_price_in_the_question(brand, monkeypatch, more, also):
    ws, account, _ = brand
    caps = []
    monkeypatch.setattr(sources, "fetch_source", lambda source, query, max_usd: caps.append(max_usd) or {"source": source, "cost_usd": max_usd, "items": []})
    call = scout(ws, account, "coffee", **more)
    asked = tools.call(ws, "account", {k: v for k, v in call.items() if k != "approve"})
    assert "$0.05" in asked["next"]["ask"]
    assert tools.call(ws, "account", {**call, "approve": {**call["approve"], **also}})["ok"] and caps == [0.05]


@pytest.mark.parametrize("run, rows, used, unsure", [
    ({}, network.HttpError(404, "https://api.apify.com/v2/datasets/d1/items", "gone"), 0.05, 0), ({"usageTotalUsd": 0}, [], 0.0, 0), ({"usageTotalUsd": 0.02, "status": "FAILED"}, [], 0.02, 0),
    ({"usageTotalUsd": None}, network.HttpError(500, "https://api.apify.com/v2/datasets/d1/items", "oops"), 0.05, 1)])
def test_what_apify_billed_counts_whatever_became_of_its_rows(brand, apify, run, rows, used, unsure):
    ws, account, _ = brand
    ceiling(ws, account, 5.0)
    call = scout(ws, account, "coffee")
    apify["run"], apify["rows"] = {**apify["run"], **run}, rows
    out, now = tools.call(ws, "account", call), jobs.budget(ws.for_account(account))
    assert out["ok"] == (rows == [] and run.get("status") != "FAILED") and now["used_usd"] == used and len(now.get("unsure", ())) == unsure


def test_a_run_that_apify_never_started_gives_its_money_back(brand, apify):
    ws, account, _ = brand
    ceiling(ws, account, 5.0)
    call = scout(ws, account, "coffee")
    apify["run"] = network.HttpError(401, "https://api.apify.com/v2/acts", "no such token")
    assert not tools.call(ws, "account", call)["ok"] and jobs.budget(ws.for_account(account))["used_usd"] == 0


def test_an_avatar_is_trained_only_for_an_account_when_there_are_some(brand, tmp_path, monkeypatch):
    ws, account, board = brand
    tools.call(ws, "account", {"action": "create", "name": "Another", "budget_ceiling": 0.0})
    tool, args, estimate = _avatar(ws, account, board, tmp_path, monkeypatch)
    monkeypatch.setattr(library, "register_asset", lambda **_: pytest.fail("it was trained outside of every account"))
    out = tools.call(ws, tool, {**{k: v for k, v in args.items() if k != "account"}, "approve": {"estimate": estimate["digest"], "said": "yes"}})
    assert not out["ok"] and out["errors"][0]["field"] == "account" and account in out["errors"][0]["allowed"]


@pytest.mark.parametrize("wait_s", ["oops", -1, True])
def test_a_wrong_argument_holds_no_money(brand, tmp_path, monkeypatch, wait_s):
    ws, account, board = brand
    ceiling(ws, account, 5.0)
    tool, args, estimate = _avatar(ws, account, board, tmp_path, monkeypatch)
    out = tools.call(ws, tool, {**args, "payload": {**args["payload"], "wait_s": wait_s}, "approve": {"estimate": estimate["digest"], "said": "yes"}})
    assert not out["ok"] and out["errors"][0]["field"] == "payload.wait_s" and jobs.budget(ws.for_account(account))["used_usd"] == 0


@pytest.mark.parametrize("stage, used, state", [("upload", 0.0, "released"), ("refused", 0.0, "released"), ("lost", 0.3125, "uncertain"), ("status", 0.3125, "paid")])
def test_a_training_counts_from_the_moment_that_it_is_ordered(brand, tmp_path, monkeypatch, stage, used, state):
    from adapters import providers
    ws, account, board = brand
    ceiling(ws, account, 5.0)
    real = library.register_asset
    tool, args, estimate = _avatar(ws, account, board, tmp_path, monkeypatch)
    monkeypatch.setattr(library, "register_asset", real)
    gone = network.HttpError(404, "https://api.openclips.test/avatars/7", "not found")

    def fails(what, fault, answer):
        return lambda *_, **__: (_ for _ in ()).throw(fault) if stage == what else answer
    monkeypatch.setattr(openclips_api, "_auth", lambda: ("https://api.openclips.test", {}))
    monkeypatch.setattr(openclips_api, "_payer_id", lambda *_: "1")
    monkeypatch.setattr(openclips_api, "check_avatar_training_price", lambda *_, **__: None)
    monkeypatch.setattr(openclips_api, "upload_creative", fails("upload", TimeoutError("no line"), {"creative_id": "9", "image_url": "https://x.test/9.png"}))
    monkeypatch.setattr(openclips_api, "sync_cast_element", lambda *_, **__: {"id": 3, "type": "character", "name": "Ana", "status": "ready", "images": []})
    trained = {"upload": None, "refused": providers.Refused("no"), "lost": TimeoutError("lost")}.get(stage)
    monkeypatch.setattr(openclips_api, "train_avatar", lambda *_, **__: (_ for _ in ()).throw(trained) if trained else {"id": 7})
    monkeypatch.setattr(library, "check_avatar", fails("status", gone, None))
    out = tools.call(ws, tool, {**args, "payload": {**args["payload"], "wait_s": 1}, "approve": {"estimate": estimate["digest"], "said": "yes"}})
    (one,) = jobs.beside(ws.for_account(account))
    assert not out["ok"] and (one["state"], one["usd"]) == (state, used) and jobs.budget(ws.for_account(account))["used_usd"] == used


def test_a_look_of_the_critic_whose_answer_was_lost_stays_counted_until_a_person_says_otherwise(brand, tmp_path, monkeypatch):
    from tests.test_zero_context_mcp_fixes import _setup_static_run
    ws, scoped, account, _, run, _ = _setup_static_run(tmp_path / "static", monkeypatch, budget_ceiling=5.0)
    args = {"action": "verify", "account": account, "run": run, "critic": True}
    monkeypatch.setattr(google, "analyze_images", lambda *_, **__: (_ for _ in ()).throw(TimeoutError("the read timed out")))
    estimate, before = tools.call(ws, "render", args)["critic_estimate"], jobs.budget(scoped)["used_usd"]
    out = tools.call(ws, "render", {**args, "approve": {"estimate": estimate["digest"], "said": "yes"}})
    assert out["ok"] and any("Nobody knows whether" in one and "p_" in one for one in out["warnings"])
    now, first = jobs.budget(scoped), estimate["rows"][0]["usd"]
    assert now["uncertain_usd"] == pytest.approx(first) and now["used_usd"] == pytest.approx(before + first)
    settled = tools.call(ws, "job", {"action": "settle", "account": account, "job": now["unsure"][0]["id"], "accepted": False, "said": "it is not on the list"})
    assert settled["ok"] and settled["payment"]["state"] == "released" and jobs.budget(scoped)["used_usd"] == pytest.approx(before)
    assert not tools.call(ws, "job", {"action": "settle", "account": account, "job": now["unsure"][0]["id"], "accepted": True, "said": "again"})["ok"]


def test_the_second_look_after_a_moved_logo_stands_in_the_estimate(brand, tmp_path, monkeypatch):
    from tests.test_zero_context_mcp_fixes import _setup_static_run
    ws, scoped, account, _, run, _ = _setup_static_run(tmp_path / "static", monkeypatch)
    rows = render_ops.estimate_critic(scoped, {"run": run})["rows"]
    assert [row["mode"] for row in rows] == ["static", "static_again"] and rows[0]["usd"] == rows[1]["usd"] and "only when the logo" in rows[1]["basis"]


# --- a paid read of a video ------------------------------------------------------------------------

@pytest.fixture
def spoken(brand, tmp_path, monkeypatch):
    """Five seconds with a voice, and the services that could write it down or watch it."""
    from tests.test_video_lab import _fake_deconstruct_payload
    from tests.test_skills_and_reliability_audit import _make_real_mp4
    ws, account, _ = brand
    film, asked = _make_real_mp4(tmp_path / "ad.mp4", seconds=5), []
    monkeypatch.setattr(video_lab.elevenlabs, "submit", lambda *_: asked.append("elevenlabs") or {"transcript": {"text": "buy it", "words": [{"word": "buy", "start": 0, "end": 1}]}})
    monkeypatch.setattr(openclips_api, "submit", lambda *_: asked.append("openclips_api") or {"id": "1"})
    monkeypatch.setattr(openclips_api, "collect", lambda *_: {"state": "failed"})
    monkeypatch.setattr(google, "analyze_video", lambda *_, **__: asked.append("google") or {"answer": _fake_deconstruct_payload(), "usage": {}, "usd": 0.02, "finish": "STOP"})
    args = {"action": "scout", "account": account, "sub_action": "deconstruct", "payload": {"source": str(film)}}

    def yes():
        return {**args, "approve": {"estimate": tools.call(ws, "account", args)["estimate"]["digest"], "said": "yes"}}
    return ws, account, args, yes, asked


def test_the_transcript_of_a_read_stands_in_its_estimate_and_in_what_it_cost(spoken):
    ws, account, args, yes, asked = spoken
    estimate = tools.call(ws, "account", args)["estimate"]
    words = next(row for row in estimate["rows"] if row["step"] == "video_lab.transcript")
    assert words["provider"] == "elevenlabs" and words["usd"] > 0 and estimate["to_pay_usd"] == pytest.approx(sum(row["usd"] for row in estimate["rows"]))
    assert {one["to"] for one in estimate["leaves"]} == {"google", "elevenlabs"}
    out = tools.call(ws, "account", yes())
    assert out["ok"] and asked == ["elevenlabs", "google"] and out["video_lab"]["cost_usd"] == pytest.approx(0.02 + words["usd"])


def test_a_transcript_that_fails_is_not_bought_from_somebody_else(spoken, monkeypatch):
    ws, account, _, yes, asked = spoken
    ceiling(ws, account, 5.0)
    monkeypatch.setattr(video_lab.elevenlabs, "submit", lambda *_: (_ for _ in ()).throw(TimeoutError("lost")))
    out, now = tools.call(ws, "account", yes()), jobs.budget(ws.for_account(account))
    assert out["ok"] and asked == ["google"] and any("Nobody knows" in one for one in out["warnings"])
    words = next(row["usd"] for row in out["estimate"]["rows"] if row["step"] == "video_lab.transcript")
    assert now["uncertain_usd"] == pytest.approx(words) and now["spent_usd"] == pytest.approx(out["video_lab"]["cost_usd"] - words) and now["spent_usd"] > 0


def test_what_was_paid_before_a_clear_no_stays_counted(spoken, monkeypatch):
    from adapters import providers
    ws, account, args, yes, asked = spoken
    ceiling(ws, account, 5.0)
    call = yes()
    words = next(row for row in tools.call(ws, "account", args)["estimate"]["rows"] if row["step"] == "video_lab.transcript")
    monkeypatch.setattr(google, "analyze_video", lambda *_, **__: (_ for _ in ()).throw(providers.Refused("this film is refused")))
    assert not tools.call(ws, "account", call)["ok"] and jobs.budget(ws.for_account(account))["spent_usd"] == pytest.approx(words["usd"])


def test_one_yes_is_one_read_also_when_two_calls_come_at_once(spoken, monkeypatch):
    ws, account, _, yes, asked = spoken
    call, inside, real = yes(), [], google.analyze_video
    monkeypatch.setattr(ws.host, "wait_s", 0.1)

    def slow(*a, **k):
        inside.append(tools.call(ws, "account", call))
        return real(*a, **k)
    monkeypatch.setattr(google, "analyze_video", slow)
    assert tools.call(ws, "account", call)["ok"] and asked.count("google") == 1
    assert not inside[0]["ok"] and inside[0]["errors"][0]["class"] == "busy"
    assert tools.call(ws, "account", call)["idempotent_replay"] and asked.count("google") == 1


def test_an_older_row_of_the_same_read_is_not_forgotten(spoken):
    ws, account, _, yes, _ = spoken
    scoped, call = ws.for_account(account), yes()
    ceiling(ws, account, 5.0)
    scoped.write_json(scoped.path("video_lab", "ledger.json"), [{"digest": call["approve"]["estimate"], "sub_action": "deconstruct", "usd": 0.2, "at": "2026-12-01T00:00:00Z"}])
    assert jobs.budget(scoped)["spent_usd"] == 0.2
    out = tools.call(ws, "account", call)
    assert jobs.budget(scoped)["spent_usd"] == pytest.approx(0.2 + out["video_lab"]["cost_usd"])


# --- the rest of an approved Estimate ---------------------------------------------------------------

@pytest.fixture
def round_(brand, tmp_path, monkeypatch):
    """A round of a style that was approved as a whole, and whose reading alone is started."""
    ws, account, board = brand
    tool, args, estimate = _learn(ws, account, board, tmp_path, monkeypatch)
    ceiling(ws, account, estimate["total_usd"])
    assert tools.call(ws, tool, {**args, "approve": {"estimate": estimate["digest"], "said": "yes"}})["ok"]
    return ws, ws.for_account(account), estimate["total_usd"], f"boards/{board}"


def test_an_estimate_that_was_approved_as_a_whole_stays_free_in_the_budget_as_a_whole(round_):
    ws, scoped, whole, _ = round_
    now = jobs.budget(scoped)
    assert now["held_usd"] < whole and now["kept_usd"] == pytest.approx(whole - now["held_usd"]) and now["left_usd"] == 0
    with pytest.raises(Refused) as no:
        jobs.check_budget(scoped, 0.005)
    assert "is kept for the rest of work that was approved" in no.value.errors[0]["rule"]


def test_the_room_of_approved_work_stands_until_the_work_ends_and_not_by_the_clock(round_, monkeypatch):
    ws, scoped, whole, scope = round_
    digest, kept = next(iter(jobs.records(scoped, scope)))["approval"]["estimate"], jobs.budget(scoped)["kept_usd"]
    monkeypatch.setattr(workspace, "age", lambda at: 90 * 86_400.0)
    assert kept > 0 and jobs.budget(scoped)["kept_usd"] == kept
    monkeypatch.undo()
    jobs.keep_at_most(scoped, scope, 0.0, digest)
    assert jobs.budget(scoped)["kept_usd"] == 0


def test_a_person_gives_the_room_of_abandoned_work_back(round_):
    ws, scoped, whole, scope = round_
    (rest,) = jobs.budget(scoped)["kept"]
    with pytest.raises(Refused) as no:
        jobs.check_budget(scoped, 1000.0)
    assert rest["scope"] == scope and rest["id"] in no.value.errors[0]["fix"]
    settled = tools.call(ws, "job", {"action": "settle", "account": scoped.account_id, "job": rest["id"], "accepted": False, "said": "we will not make it"})
    assert settled["ok"] and jobs.budget(scoped)["kept_usd"] == 0


def test_work_whose_folder_is_gone_keeps_no_room(round_):
    import shutil
    ws, scoped, whole, scope = round_
    shutil.rmtree(scoped.path(scope))
    assert jobs.budget(scoped)["kept_usd"] == 0


def test_the_later_steps_of_a_film_find_their_money(brand):
    """The two parts of a film are started one after the other, under one yes, and the second one is not counted twice."""
    ws, account, _ = brand
    scoped, scope = ws.for_account(account), "runs/r_00000001"
    asks = [ask_of(1), {**ask_of(2), "makes": "runs/r_00000001/raw/img2"}]
    estimate, sends = jobs.quote(scoped, scope, asks)
    ceiling(ws, account, estimate["total_usd"])
    yes = {"estimate": estimate["digest"], "said": "yes"}
    jobs.pay(scoped, scope, {**estimate, "whole_usd": estimate["total_usd"]}, sends[:1], yes)
    assert jobs.budget(scoped)["kept_usd"] == sends[1]["usd"]
    jobs.check_budget(scoped, sends[1]["usd"], jobs.rest_of(scoped, scope, ""))
    jobs.pay(scoped, scope, {**estimate, "whole_usd": sends[1]["usd"]}, sends[1:], yes)
    assert jobs.budget(scoped)["kept_usd"] == 0 and jobs.budget(scoped)["held_usd"] == estimate["total_usd"]


@pytest.mark.parametrize("way", WAYS)
def test_context_and_the_budget_name_the_same_sums(brand, tmp_path, monkeypatch, way):
    ws, account, board = brand
    ceiling(ws, account, 100.0)
    tool, args, estimate = way(ws, account, board, tmp_path, monkeypatch)
    digest = (estimate() if callable(estimate) else estimate)["digest"]
    assert tools.call(ws, tool, {**args, "approve": {"estimate": digest, "said": "yes"}})["ok"]
    out, parts = tools.call(ws, "context", {"account": account, "include_catalog": False}), ("spent_usd", "held_usd", "uncertain_usd")
    assert {key: out["budget"][key] for key in parts} == {key: out["money"][key] for key in parts}
    assert out["budget"]["used_usd"] == pytest.approx(sum(out["budget"][key] for key in (*parts, "kept_usd"))) and out["budget"]["used_usd"] > 0


# --- one approval, and all that it pays --------------------------------------------------------------

def test_the_sum_in_a_yes_holds_for_everything_that_its_words_pay_together(brand):
    ws, account, _ = brand
    scoped, scope = ws.for_account(account), "runs/r_00000002"
    asks = [{**ask_of(n), "makes": f"{scope}/raw/img{n}"} for n in (1, 2, 3)]
    each = jobs.quote(scoped, scope, asks[:1])[0]["total_usd"]
    words = f"yes, up to ${each * 2:.2f}"

    def wave(ask, said):
        estimate, sends = jobs.quote(scoped, scope, [ask])
        return jobs.pay(scoped, scope, estimate, sends, {"estimate": estimate["digest"], "said": said})
    for ask in asks[:2]:
        wave(ask, words)
    with pytest.raises(Refused) as no:
        wave(asks[2], words)
    assert "already paid under the same words" in no.value.errors[0]["rule"] and jobs.budget(scoped) is None and len(jobs.records(scoped, scope)) == 2
    assert wave(asks[2], "yes, that one too (yes, do it)")   # another yes, which names no sum


def test_a_payment_is_not_settled_while_its_call_still_runs(brand):
    ws, account, _ = brand
    scoped = ws.for_account(account)
    ceiling(ws, account, 1.0)
    held = jobs.hold_beside(scoped, "scout fetch: a shop", 0.6)
    word = {"action": "settle", "account": account, "job": held["id"], "accepted": False, "said": "it is not on the list"}
    early = tools.call(ws, "job", word)
    assert not early["ok"] and early["errors"][0]["class"] == "busy" and jobs.budget(scoped)["held_usd"] == 0.6
    jobs.settle_beside(scoped, held, None)
    assert tools.call(ws, "job", word)["ok"] and jobs.budget(scoped)["used_usd"] == 0


@pytest.mark.parametrize("word, used", [({"accepted": False}, 0.2), ({"accepted": True}, 0.6), ({"accepted": True, "usd": 0.1}, 0.3)])
def test_settling_the_open_part_of_a_payment_keeps_the_known_part(brand, word, used):
    ws, account, _ = brand
    scoped = ws.for_account(account)
    ceiling(ws, account, 1.0)
    one = jobs.settle_beside(scoped, jobs.hold_beside(scoped, "critic: r_1", 0.7), 0.2, 0.4)
    now = jobs.budget(scoped)
    assert (now["spent_usd"], now["uncertain_usd"], now["unsure"][0]["usd"]) == (0.2, 0.4, 0.4) and "$0.40" in jobs.unsure_beside(one)
    assert tools.call(ws, "job", {"action": "settle", "account": account, "job": one["id"], "said": "I looked at the list", **word})["ok"]
    now = jobs.budget(scoped)
    assert now["used_usd"] == now["spent_usd"] == used and now["uncertain_usd"] == 0


def test_a_look_that_was_answered_stays_paid_when_the_lost_one_is_settled(brand, tmp_path, monkeypatch):
    from tests.test_zero_context_mcp_fixes import _setup_static_run
    ws, scoped, account, _, run, _ = _setup_static_run(tmp_path / "static", monkeypatch, budget_ceiling=5.0)
    args = {"action": "verify", "account": account, "run": run, "critic": True}
    estimate, before = tools.call(ws, "render", args)["critic_estimate"], jobs.budget(scoped)["used_usd"]
    row = estimate["rows"][1]
    real = render_ops.verify
    monkeypatch.setattr(render_ops, "verify", lambda *a: {**real(a[0], {**a[1], "critic": False}), "usd": 0.01, "critic_lost": [(row["output"], row["mode"])]})
    assert tools.call(ws, "render", {**args, "approve": {"estimate": estimate["digest"], "said": "yes"}})["ok"]
    (open_,) = jobs.budget(scoped)["unsure"]
    assert open_["usd"] == pytest.approx(row["usd"])
    tools.call(ws, "job", {"action": "settle", "account": account, "job": open_["id"], "accepted": False, "said": "it is not on the list"})
    assert jobs.budget(scoped)["used_usd"] == pytest.approx(before + 0.01)


def test_a_check_that_breaks_off_leaves_its_payment_for_a_person_and_not_for_a_call(brand, tmp_path, monkeypatch):
    ws, account, board = brand
    ceiling(ws, account, 5.0)
    tool, args, estimate = _critic(ws, account, board, tmp_path, monkeypatch)
    monkeypatch.setattr("core.render_ops.verify", lambda *_: (_ for _ in ()).throw(KeyError("a bug of ours")))
    with contextlib.suppress(Exception):
        tools.call(ws, tool, {**args, "approve": {"estimate": estimate["digest"], "said": "yes"}})
    (one,) = jobs.beside(ws.for_account(account))
    assert one["state"] == "uncertain"
    assert tools.call(ws, "job", {"action": "settle", "account": account, "job": one["id"], "accepted": False, "said": "nothing there"})["ok"]


def test_a_film_that_fails_on_this_computer_leaves_nothing_held(spoken, monkeypatch):
    ws, account, _, yes, asked = spoken
    ceiling(ws, account, 5.0)
    call = yes()
    monkeypatch.setattr(video_lab.video_engine, "measure_video", lambda *_, **__: (_ for _ in ()).throw(RuntimeError("the file cannot be read")))
    assert not tools.call(ws, "account", call)["ok"] and asked == [] and jobs.budget(ws.for_account(account))["used_usd"] == 0


def test_what_fails_here_after_the_transcript_costs_the_transcript(spoken, monkeypatch):
    ws, account, args, yes, asked = spoken
    ceiling(ws, account, 5.0)
    call = yes()
    words = next(row for row in tools.call(ws, "account", args)["estimate"]["rows"] if row["step"] == "video_lab.transcript")
    monkeypatch.setattr(video_lab.critic_adapter, "prepare_critic_clip", lambda *_, **__: (_ for _ in ()).throw(RuntimeError("no room on the disk")))
    assert not tools.call(ws, "account", call)["ok"] and asked == ["elevenlabs"]
    now = jobs.budget(ws.for_account(account))
    assert now["used_usd"] == now["spent_usd"] == pytest.approx(words["usd"]) and "unsure" not in now


@pytest.mark.parametrize("seconds, credits", [(5.0, 1), (65.0, 7)])
def test_a_transcript_is_ordered_at_the_price_that_was_quoted(tmp_path, monkeypatch, seconds, credits):
    monkeypatch.setattr(video_lab.env, "get", lambda name: "key" if name == "OPENCLIPS_API_KEY" else "")
    quoted, sent = video_lab.transcript_price(seconds), []
    monkeypatch.setattr(video_lab.audio_adapter, "_run_ffmpeg", lambda args, **_: Path(args[-1]).write_bytes(b"sound"))
    monkeypatch.setattr(openclips_api, "submit", lambda record, request, folder: sent.append((record, request)) or {"id": "1"})
    monkeypatch.setattr(openclips_api, "collect", lambda *_: {"state": "failed"})
    video_lab.transcribe_video_audio(tmp_path / "ad.mp4", seconds, work_dir=tmp_path)
    (record, request), = sent
    asked = openclips_api.cost(record, request)
    assert asked["credits"] == credits and asked["usd"] == quoted["usd"]


@pytest.mark.parametrize("way", WAYS)
def test_nobody_can_say_that_the_words_of_a_yes_need_no_reading(brand, tmp_path, monkeypatch, way):
    ws, account, board = brand
    ceiling(ws, account, 100.0)
    tool, args, estimate = way(ws, account, board, tmp_path, monkeypatch)
    digest = (estimate() if callable(estimate) else estimate)["digest"]
    for how in ("auto", "told"):
        out = tools.call(ws, tool, {**args, "approve": {"estimate": digest, "said": "no, stop", "how": how, "by": "me", "at": "2026-12-30T00:00:00Z"}})
        assert not out["ok"] and jobs.budget(ws.for_account(account))["used_usd"] == 0
