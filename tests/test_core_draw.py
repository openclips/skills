"""The first paid picture, through the money gate: `board draw` returns an estimate and spends
nothing, a yes that names that estimate starts one job once, a lost answer is `uncertain` and is
never sent again, and a person decides on what the page shows. Every provider here is made up."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from core import data, tools
from core.workspace import Workspace
from tests import corekit
from tests.corekit import KIND, Killed, png
from tests.test_core_board import Page

MUG = {"asset": "mug", "kind": KIND, "name": "The red mug", "what": "enamel mug",
       "signature": "glossy red enamel, a chipped rim and a black handle"}
LINE = "The red mug, enamel mug, with glossy red enamel, a chipped rim and a black handle."
PROMPT = (f"One sheet with three views of one thing: {LINE}\n\nThree cells, none of them empty.\n\n"
          "Everything is cut from felt.\n\nThe picture carries no writing.")
YES = "da, crtaj (yes, do it)"


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """A workspace with one new board, made-up platform data, and a made-up provider."""
    style = corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    easel = corekit.easel(monkeypatch, tmp_path / "registry")
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})["board"]["id"]
    return SimpleNamespace(ws=ws, board=board, easel=easel, style=style, registry=tmp_path / "registry" / "models.yaml")


def quote(s, **changed) -> dict:
    return tools.call(s.ws, "cast", {"action": "draw", "board": s.board, **MUG, **changed})


def pay(s, estimate: dict, said: str = YES, **more) -> dict:
    return tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": "mug",
                                     "approve": {"estimate": estimate["digest"], "said": said}, **more})


def drawn(s) -> dict:
    """One picture of the mug, paid and made: the answer of the wait that saw it done."""
    job = pay(s, quote(s)["estimate"])["job"]["id"]
    corekit.work(s.ws)
    return tools.call(s.ws, "job", {"action": "wait", "job": job})


def asset_json(s) -> dict:
    return json.loads((s.ws.root / "boards" / s.board / "assets" / "mug" / "asset.json").read_text())


def records(s) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((s.ws.root / "boards" / s.board / "jobs").glob("*.json"))]


def status(s) -> dict:
    return tools.call(s.ws, "context", {"board": s.board})


# --- the estimate: what it costs and which files leave, and nothing is spent -------------------

def test_a_draw_with_no_yes_returns_the_estimate_and_spends_nothing(studio):
    out = quote(studio)

    assert out["ok"] and out["did"] == "board draw: nothing spent; a yes is needed"
    assert out["prompt"] == PROMPT, "the person sees the words that would go to the provider"
    estimate = out["estimate"]
    assert re.fullmatch(r"[0-9a-f]{16}", estimate["digest"]) and estimate["total_usd"] == 0.02 and estimate["leaves"] == []
    assert estimate["rows"] == [{"item": "mug", "take": "default-r1-a", "kind": "image", "model": "easel-1", "provider": "easel",
                                 "usd": 0.02, "basis": "list", "price_read": "2026-11-01"}]
    assert studio.easel.sent == [] and studio.ws.host.waiting == [] and studio.ws.host.held == []
    assert not (studio.ws.root / "boards" / studio.board / "jobs").exists()


def test_the_estimate_stops_for_the_person_and_names_the_call_that_carries_their_yes(studio):
    out = quote(studio)

    step = out["next"]
    assert step["who"] == "person" and step["tool"] == "cast" and step["fill"] == ["approve.said"]
    assert step["args"] == {"action": "draw", "board": studio.board, "asset": "mug", "approve": {"estimate": out["estimate"]["digest"]}}
    assert "$0.02" in step["ask"] and "list price, read on 2026-11-01" in step["ask"]
    assert "easel-1 at easel" in step["ask"] and "no file leaves the workspace" in step["ask"]


def test_the_estimate_is_the_same_each_time_it_is_asked_for(studio):
    first = quote(studio)
    before = corekit.tree(studio.ws.root / "boards")

    again = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})

    assert again["estimate"] == first["estimate"] and again["files"] == []
    assert corekit.tree(studio.ws.root / "boards") == before


def test_a_new_asset_needs_its_kind_and_its_words_and_a_kind_with_no_layout_is_refused(studio):
    bare = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "what": "enamel mug"})
    odd = quote(studio, kind="spaceship")
    style = quote(studio, asset="style")

    assert [(e["field"], e["rule"]) for e in bare["errors"]] == [
        ("kind", "a new asset needs `kind`"), ("name", "a new asset needs `name`"), ("signature", "a new asset needs `signature`")]
    assert odd["errors"][0]["field"] == "kind" and odd["errors"][0]["allowed"] == [KIND]
    assert style["errors"][0]["field"] == "asset"
    assert not (studio.ws.root / "boards" / studio.board / "assets").exists(), "a refused call changes nothing"


# --- the yes: one job, saved before the request is sent ----------------------------------------

def test_a_yes_starts_one_job_and_returns_before_the_provider_is_asked(studio):
    estimate = quote(studio)["estimate"]

    out = pay(studio, estimate)

    job = out["job"]
    assert out["ok"] and out["did"] == f"board draw: started the job {job['id']}" and re.fullmatch(r"j_[0-9a-f]{8}", job["id"])
    assert (job["state"], job["item"], job["take"], job["held_usd"], job["usd"]) == ("reserved", "mug", "default-r1-a", 0.02, None)
    assert studio.easel.sent == [], "the call answers at once: a worker sends the request after it"
    assert studio.ws.host.waiting == [job["id"]] and studio.ws.host.held == [(job["id"], 0.02)]
    assert out["next"] == {"who": "agent", "tool": "job", "args": {"action": "wait", "job": job["id"]}, "fill": [],
                           "why": "The image of mug is being made."}


def test_the_record_is_saved_before_the_request_is_sent_and_the_handle_before_anyone_waits(studio):
    estimate = quote(studio)["estimate"]
    job = pay(studio, estimate)["job"]["id"]
    on_disk = corekit.job_json(studio.ws, job)
    assert on_disk["state"] == "reserved" and on_disk["request"]["prompt"] == PROMPT and on_disk["handle"] is None
    assert on_disk["approval"] == {"estimate": estimate["digest"], "ceiling_usd": None, "said": YES, "how": "told",
                                   "by": "local", "at": on_disk["at"]["reserved"]}
    seen = {}
    studio.easel.on_submit = lambda: seen.update(submit=corekit.job_json(studio.ws, job))
    studio.easel.on_collect = lambda: seen.update(collect=corekit.job_json(studio.ws, job))

    corekit.work(studio.ws)

    assert seen["submit"]["state"] == "sent" and seen["submit"]["handle"] is None, "saved as sent before the request left"
    assert seen["collect"]["state"] == "accepted" and seen["collect"]["handle"] == {"task": "easel-1"}, "the handle is saved before the wait"
    done = corekit.job_json(studio.ws, job)
    assert done["state"] == "done" and (done["usd"], done["basis"]) == (0.02, "list") and list(done["at"]) == ["reserved", "sent", "accepted", "done"]
    assert studio.ws.host.settled == [(job, 0.02)]


def test_the_job_makes_one_picture_in_the_board_and_the_wait_reports_it(studio):
    out = drawn(studio)

    file = f"boards/{studio.board}/assets/mug/default-r1-a.png"
    assert out["ok"] and out["job"]["state"] == "done" and out["files"] == [file]
    assert (studio.ws.root / file).read_bytes() == studio.easel.picture
    assert out["job"]["files"][0]["bytes"] == len(studio.easel.picture)
    assert (out["next"]["tool"], out["next"]["args"].get("action")) == ("style", "show")


def test_a_second_call_with_the_same_yes_starts_no_second_job_and_returns_the_first(studio):
    estimate = quote(studio)["estimate"]
    first = pay(studio, estimate)

    again = pay(studio, estimate)
    corekit.work(studio.ws)
    after = pay(studio, estimate)
    with_words = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, **MUG, "approve": {"estimate": estimate["digest"], "said": YES}})

    assert again["ok"] and again["job"]["id"] == first["job"]["id"] and "nothing new was sent" in again["did"]
    assert after["job"]["id"] == first["job"]["id"] and after["job"]["state"] == "done"
    assert with_words["job"]["id"] == first["job"]["id"]
    assert len(studio.easel.sent) == 1 and len(records(studio)) == 1 and len(studio.ws.host.held) == 1


def test_a_changed_request_changes_the_digest_and_the_old_yes_pays_nothing(studio):
    estimate = quote(studio)["estimate"]

    out = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "signature": "matt blue enamel",
                                         "approve": {"estimate": estimate["digest"], "said": YES}})

    assert not out["ok"] and out["did"] == "board draw: nothing spent; the yes names another estimate"
    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"]) == ("approval", "approve.estimate", estimate["digest"])
    assert out["estimate"]["digest"] != estimate["digest"] and error["allowed"] == [out["estimate"]["digest"]]
    assert out["next"]["who"] == "person" and out["next"]["args"]["approve"] == {"estimate": out["estimate"]["digest"]}
    assert studio.easel.sent == [] and records(studio) == [] and studio.ws.host.waiting == [] and asset_json(studio)["takes"] == []


def test_a_changed_price_or_a_changed_style_also_makes_another_estimate(studio):
    estimate = quote(studio)["estimate"]

    studio.registry.write_text(studio.registry.read_text().replace("usd_per_image: 0.02", "usd_per_image: 0.03"))
    dearer = pay(studio, estimate)
    studio.registry.write_text(studio.registry.read_text().replace("usd_per_image: 0.03", "usd_per_image: 0.02"))
    assert quote(studio)["estimate"]["digest"] == estimate["digest"]
    studio.style.write_text(studio.style.read_text().replace("felt.", "wool."))
    tools.call(studio.ws, "style", {"action": "decide", "board": studio.board, "item": "style", "decision": "approve", "said": "wool is fine",
                                    "seen": tools.call(studio.ws, "style", {"action": "show", "board": studio.board})["items"][0]["seen"]})
    restyled = pay(studio, estimate)

    assert not dearer["ok"] and dearer["estimate"]["total_usd"] == 0.03 and dearer["errors"][0]["class"] == "approval"
    assert not restyled["ok"] and restyled["errors"][0]["class"] == "approval"
    assert studio.easel.sent == [] and records(studio) == []


def test_a_yes_with_a_ceiling_under_the_estimate_or_a_hold_that_the_host_refuses_starts_nothing(studio):
    estimate = quote(studio)["estimate"]

    low = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug",
                                         "approve": {"estimate": estimate["digest"], "said": YES, "ceiling_usd": 0.01}})
    studio.ws.host.no = "the day's limit of $1 is used up"
    held = pay(studio, estimate)

    assert (low["errors"][0]["class"], low["errors"][0]["field"]) == ("approval", "approve.ceiling_usd")
    assert (held["errors"][0]["class"], held["errors"][0]["got"]) == ("money", "the day's limit of $1 is used up")
    assert studio.easel.sent == [] and records(studio) == [] and studio.ws.host.waiting == [] and asset_json(studio)["takes"] == []


def gate_ask(s, prompt: str = "one mug") -> tuple[str, dict]:
    scope = f"boards/{s.board}"
    return scope, {"item": "mug", "take": "default-r1-a", "kind": "image", "model": "easel-1",
                   "job": {"prompt": prompt, "shape": "1:1", "pictures": []}, "makes": f"{scope}/assets/mug/default-r1-a"}


def test_the_gate_itself_refuses_a_yes_that_names_another_estimate(studio):
    """Every later paid call passes `jobs.pay`, so the gate holds its rules without its caller's help."""
    from core import jobs
    from core.answer import Refused
    scope, ask = gate_ask(studio)
    estimate, sends = jobs.quote(studio.ws, scope, [ask])
    other, _ = jobs.quote(studio.ws, scope, [gate_ask(studio, "two mugs")[1]])

    with pytest.raises(Refused) as no:
        jobs.pay(studio.ws, scope, estimate, sends, {"estimate": other["digest"], "said": YES})

    assert other["digest"] != estimate["digest"] and no.value.errors[0]["class"] == "approval"
    assert studio.ws.host.held == [] and studio.ws.host.waiting == [] and not (studio.ws.root / scope / "jobs").exists()


def test_the_gate_itself_starts_a_request_once_whatever_became_of_its_job(studio):
    from core import jobs
    scope, ask = gate_ask(studio)
    estimate, sends = jobs.quote(studio.ws, scope, [ask])
    yes = {"estimate": estimate["digest"], "said": YES}

    (first,) = jobs.pay(studio.ws, scope, estimate, sends, yes)
    (again,) = jobs.pay(studio.ws, scope, *jobs.quote(studio.ws, scope, [ask]), yes)
    studio.easel.refuse = "HTTP 400: no"
    corekit.work(studio.ws)
    (after,) = jobs.pay(studio.ws, scope, estimate, sends, yes)

    assert again["id"] == first["id"] and after["id"] == first["id"] and after["state"] == "refused"
    assert len(records(studio)) == 1 and studio.ws.host.held == [(first["id"], 0.02)] and studio.ws.host.waiting == []
    assert first["key"] == sends[0]["key"], "a job is found again by the key of its request"


def test_a_board_whose_style_is_not_approved_draws_nothing(studio):
    studio.style.write_text(studio.style.read_text().replace("felt.", "wool."))

    out = quote(studio)

    assert not out["ok"] and (out["errors"][0]["class"], out["errors"][0]["field"]) == ("time", "board")
    assert not (studio.ws.root / "boards" / studio.board / "assets").exists()


# --- a send that nobody can read is uncertain, and is never sent again --------------------------

def uncertain(s, fault: BaseException | None = None) -> tuple[dict, str]:
    estimate = quote(s)["estimate"]
    job = pay(s, estimate)["job"]["id"]
    s.easel.lose = fault or TimeoutError("the read timed out")
    corekit.work(s.ws)
    s.easel.lose = None
    return estimate, job


def test_a_send_whose_answer_was_lost_is_uncertain_and_status_says_so(studio):
    _, job = uncertain(studio)

    out = status(studio)

    on_disk = corekit.job_json(studio.ws, job)
    assert on_disk["state"] == "uncertain" and "nobody knows whether the provider accepted it" in on_disk["error"]
    assert "TimeoutError: the read timed out" in on_disk["error"] and on_disk["usd"] is None
    assert [(j["id"], j["state"]) for j in out["jobs"]] == [(job, "uncertain")]
    assert out["money"] == {"spent_usd": 0, "held_usd": 0, "uncertain_usd": 0.02}
    step = out["next"]
    assert step["who"] == "person" and step["tool"] == "job" and step["args"] == {"action": "settle", "job": job} and step["fill"] == ["accepted", "said"]
    assert "may have been accepted by easel" in step["ask"] and "It is not sent again" in step["ask"] and "$0.02 stays held" in step["ask"]
    assert studio.ws.host.settled == [], "the money stays held until a person settles it"


def test_an_uncertain_job_is_never_sent_again_by_itself(studio):
    estimate, job = uncertain(studio)

    again = pay(studio, estimate)
    waited = tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    corekit.work(studio.ws)
    tools.call(studio.ws, "style", {"action": "show", "board": studio.board})
    corekit.work(studio.ws)

    assert again["job"]["id"] == job and again["job"]["state"] == "uncertain" and "nothing new was sent" in again["did"]
    assert waited["job"]["state"] == "uncertain" and waited["warnings"] == [] and (waited["next"]["tool"], waited["next"]["args"].get("action")) == ("job", "settle")
    assert len(studio.easel.sent) == 1 and len(records(studio)) == 1 and studio.ws.host.waiting == []


def test_a_worker_that_died_in_the_send_leaves_a_job_that_reads_uncertain(studio):
    estimate = quote(studio)["estimate"]
    job = pay(studio, estimate)["job"]["id"]
    studio.easel.die = "submit"
    with pytest.raises(Killed):
        corekit.work(studio.ws)
    studio.easel.die = None
    assert corekit.job_json(studio.ws, job)["state"] == "sent", "its last record says that the request left"
    before = corekit.tree(studio.ws.root / "boards")

    seen = status(studio)
    assert corekit.tree(studio.ws.root / "boards") == before, "status reads it as uncertain and writes nothing"
    waited = tools.call(studio.ws, "job", {"action": "wait", "job": job})
    corekit.work(studio.ws)

    assert seen["jobs"][0]["state"] == "uncertain" and (seen["next"]["tool"], seen["next"]["args"].get("action")) == ("job", "settle")
    assert waited["job"]["state"] == "uncertain" and corekit.job_json(studio.ws, job)["state"] == "uncertain"
    assert len(studio.easel.sent) == 1 and pay(studio, estimate)["job"]["id"] == job and len(studio.easel.sent) == 1


def test_a_worker_that_died_before_the_send_is_taken_up_again_and_sends_once(studio):
    estimate = quote(studio)["estimate"]
    job = pay(studio, estimate)["job"]["id"]
    studio.ws.host.waiting.clear()   # the worker's process never started

    waited = tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    corekit.work(studio.ws)

    assert waited["job"]["state"] == "reserved" and "taken up again" in waited["warnings"][0]
    assert tools.call(studio.ws, "job", {"action": "wait", "job": job})["job"]["state"] == "done" and len(studio.easel.sent) == 1


def test_a_worker_that_died_after_the_answer_fetches_the_picture_and_sends_nothing_again(studio):
    estimate = quote(studio)["estimate"]
    job = pay(studio, estimate)["job"]["id"]
    studio.easel.die = "collect"
    with pytest.raises(Killed):
        corekit.work(studio.ws)
    studio.easel.die = None
    assert corekit.job_json(studio.ws, job)["state"] == "accepted"

    waited = tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    corekit.work(studio.ws)

    assert waited["job"]["state"] == "accepted" and "taken up again" in waited["warnings"][0]
    assert corekit.job_json(studio.ws, job)["state"] == "done" and len(studio.easel.sent) == 1 and len(studio.easel.fetched) == 1


def test_a_picture_that_cannot_be_fetched_yet_keeps_its_job_accepted_and_is_fetched_later(studio):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    studio.easel.stuck = RuntimeError("download failed after 3 tries (HTTP 503)")
    corekit.work(studio.ws)
    held = corekit.job_json(studio.ws, job)
    studio.easel.stuck = None

    tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    corekit.work(studio.ws)

    assert held["state"] == "accepted" and "is not fetched yet" in held["error"] and "HTTP 503" in held["error"]
    assert corekit.job_json(studio.ws, job)["state"] == "done" and len(studio.easel.sent) == 1


def test_two_workers_of_one_job_send_one_request(studio):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    from core import jobs
    studio.easel.on_submit = lambda: seen.append(jobs.run(studio.ws, job))   # a second worker, while the first one sends
    seen: list = []

    corekit.work(studio.ws)
    jobs.run(studio.ws, job)   # and a third, after the job is done

    assert seen == [None], "the second worker finds the job held and leaves it"
    assert len(studio.easel.sent) == 1 and len(studio.easel.fetched) == 1


@pytest.mark.parametrize("accepted, state, usd", [(False, "refused", 0.0), (True, "failed", 0.02)])
def test_a_person_settles_an_uncertain_job_with_what_they_found(studio, accepted, state, usd):
    estimate, job = uncertain(studio)

    out = tools.call(studio.ws, "job", {"action": "settle", "job": job, "accepted": accepted, "said": "pogledao sam, nema ga"})
    again = tools.call(studio.ws, "job", {"action": "settle", "job": job, "accepted": accepted, "said": "again"})
    replay = pay(studio, estimate)

    on_disk = corekit.job_json(studio.ws, job)
    assert out["ok"] and out["job"]["state"] == state == on_disk["state"] and on_disk["usd"] == usd
    assert on_disk["settled"]["said"] == "pogledao sam, nema ga" and on_disk["settled"]["accepted"] is accepted
    assert studio.ws.host.settled == [(job, usd)]
    assert not again["ok"] and again["errors"][0]["class"] == "time"
    assert replay["job"]["id"] == job and len(studio.easel.sent) == 1, "the yes of a settled job is used up: it starts nothing"
    assert status(studio)["money"]["uncertain_usd"] == 0


def test_a_take_that_ended_with_no_picture_never_gives_its_name_to_a_later_one(studio):
    """A lost send, then a second take that is made, then the first one settled as never accepted:
    the third take gets a name of its own, and the picture of the second one stays as it is."""
    _, lost = uncertain(studio)
    second = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})
    pay(studio, second["estimate"])
    corekit.work(studio.ws)
    kept = studio.ws.root / "boards" / studio.board / "assets" / "mug" / "default-r2-a.png"
    assert kept.read_bytes() == png((180, 30, 30), 16) and "is not at its end yet" in second["warnings"][0]
    tools.call(studio.ws, "job", {"action": "settle", "job": lost, "accepted": False, "said": "nema ga"})
    studio.easel.picture = png((30, 180, 30), 16)

    third = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "signature": "matt green enamel"})
    job = pay(studio, third["estimate"])["job"]
    corekit.work(studio.ws)

    assert third["estimate"]["rows"][0]["take"] == "default-r3-a" and job["take"] == "default-r3-a"
    assert kept.read_bytes() == png((180, 30, 30), 16) and kept.with_name("default-r3-a.png").read_bytes() == png((30, 180, 30), 16)
    assert [t["id"] for t in asset_json(studio)["takes"]] == ["default-r1-a", "default-r2-a", "default-r3-a"]
    assert len(studio.easel.sent) == 3 and len(studio.easel.fetched) == 2


def test_a_job_that_is_at_its_end_is_not_settled(studio):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    corekit.work(studio.ws)

    out = tools.call(studio.ws, "job", {"action": "settle", "job": job, "accepted": False, "said": "nema ga"})

    assert not out["ok"] and out["errors"][0]["got"] == "done" and corekit.job_json(studio.ws, job)["state"] == "done"


def test_a_clear_no_of_the_provider_is_shown_in_its_words_and_costs_nothing(studio):
    estimate = quote(studio)["estimate"]
    job = pay(studio, estimate)["job"]["id"]
    studio.easel.refuse = "HTTP 400: the prompt names a living person"
    corekit.work(studio.ws)

    waited = tools.call(studio.ws, "job", {"action": "wait", "job": job})
    tools.call(studio.ws, "style", {"action": "show", "board": studio.board})
    seen = status(studio)

    assert (waited["job"]["state"], waited["job"]["usd"], waited["job"]["error"]) == ("refused", 0.0, "HTTP 400: the prompt names a living person")
    assert studio.easel.sent == [] and seen["money"] == {"spent_usd": 0, "held_usd": 0, "uncertain_usd": 0}
    assert seen["next"]["who"] == "person" and "HTTP 400: the prompt names a living person" in seen["next"]["ask"]
    assert (seen["next"]["tool"], seen["next"]["args"].get("action")) == ("cast", "draw"), "the person chooses: the platform changes no word and no model by itself"
    assert studio.ws.host.waiting == []

    studio.easel.refuse = None
    replay = pay(studio, estimate)
    fresh = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})["estimate"]
    retry = pay(studio, fresh)
    corekit.work(studio.ws)

    assert replay["job"]["id"] == job and replay["job"]["state"] == "refused" and "nothing new was sent" in replay["did"]
    assert fresh["digest"] != estimate["digest"] and fresh["rows"][0]["take"] == "default-r2-a", "asking again is a new estimate"
    assert retry["ok"] and retry["job"]["id"] != job and len(studio.easel.sent) == 1
    assert [t["job"] for t in asset_json(studio)["takes"]] == [job, retry["job"]["id"]]


def test_a_stop_for_a_person_ends_with_their_next_word_on_the_item(studio, monkeypatch):
    """A take that failed, or a second picture, asks the person once. It does not ask for ever."""
    clock = iter(f"2026-11-24T10:00:{second:02d}Z" for second in range(60))
    monkeypatch.setattr("core.workspace.now", lambda: next(clock))
    drawn(studio)
    first = shown(studio)[0]["items"][1]["candidates"][0]["seen"]
    decide(studio, "approve", "to je to", first)
    second = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})["estimate"]
    pay(studio, second)
    studio.easel.picture = b"<html>busy</html>"
    corekit.work(studio.ws)
    tools.call(studio.ws, "style", {"action": "show", "board": studio.board})

    asked = status(studio)
    decide(studio, "approve", "ostajem pri prvoj", first)
    answered = status(studio)

    assert asked["next"]["who"] == "person" and "was not made (failed)" in asked["next"]["ask"] and "a new yes" in asked["next"]["ask"]
    assert asked["items"][1]["state"] == "approved" and asked["items"][1]["waits"] == "no"
    assert answered["next"]["who"] == "none" and answered["items"][1]["waits"] is None and answered["items"][1]["state"] == "approved"


def test_a_job_whose_model_left_the_registry_keeps_what_is_paid_and_sends_nothing_that_is_not(studio):
    paid_job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    studio.easel.stuck = RuntimeError("not yet")
    corekit.work(studio.ws)   # accepted: the request is paid, the picture is not fetched
    waiting = pay(studio, tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})["estimate"])["job"]["id"]
    with_model = studio.registry.read_text()
    studio.registry.write_text(with_model.replace("easel-1:", "easel-0:"))

    from core import jobs
    jobs.run(studio.ws, paid_job)
    corekit.work(studio.ws)

    kept, dropped = corekit.job_json(studio.ws, paid_job), corekit.job_json(studio.ws, waiting)
    assert kept["state"] == "accepted" and kept["handle"] and "no record of the model easel-1" in kept["error"]
    assert (dropped["state"], dropped["usd"]) == ("refused", 0.0) and len(studio.easel.sent) == 1


# --- a call answers within 30 seconds ----------------------------------------------------------

class Clock:
    """Time that passes only while someone sleeps."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def test_a_wait_for_a_job_that_takes_five_minutes_answers_after_25_seconds(studio, monkeypatch):
    clock = Clock()
    monkeypatch.setattr("core.steps.job.time", clock)
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    worker = studio.ws.host.lease(f"jobs/{job}", 300, wait=0)   # a worker holds the job and is still at work
    studio.ws.host.waiting.clear()

    out = tools.call(studio.ws, "job", {"action": "wait", "job": job})
    short = tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 3})
    worker.release()

    assert out["ok"] and out["job"]["state"] == "reserved" and out["did"].endswith("is reserved after the wait")
    assert out["next"] == {"who": "agent", "tool": "job", "args": {"action": "wait", "job": job}, "fill": [], "why": "The image of mug is being made."}
    assert 1025.0 <= clock.now - 3.0 < 1030.0, "25 seconds for the first wait, then 3 for the second"
    assert short["job"]["state"] == "reserved" and out["warnings"] == [] and studio.ws.host.waiting == [], "a job that a worker holds is not started again"


def test_a_wait_cannot_be_asked_to_take_longer_than_25_seconds(studio):
    row = next(r for r in tools.rows() if r["name"] == "job")
    out = tools.call(studio.ws, "job", {"action": "wait", "job": "j_00000000", "wait_s": 60})
    unknown = tools.call(studio.ws, "job", {"action": "wait", "job": "j_00000000"})

    assert row["arguments"]["wait_s"]["maximum"] == 25
    assert not out["ok"] and out["errors"][0]["field"] == "wait_s" and out["errors"][0]["rule"] == "`wait_s` is from 0 to 25"
    assert not unknown["ok"] and unknown["errors"][0]["class"] == "reference" and unknown["errors"][0]["field"] == "job"


# --- the prompt: three parts, and the request as it was sent ------------------------------------

def test_the_prompt_has_what_is_in_the_picture_how_it_looks_and_what_the_model_needs(studio):
    job = drawn(studio)["job"]["id"]

    record = corekit.job_json(studio.ws, job)
    assert record["prompt"] == PROMPT
    assert LINE in PROMPT and "Everything is cut from felt." in PROMPT and PROMPT.endswith("The picture carries no writing.")
    assert record["request"] == {"model": "easel-one-2026", "prompt": PROMPT, "size": "1024x1024"}
    assert studio.easel.sent == [record["request"]], "the record keeps the request as it was sent"
    assert record["leaves"] == [] and (record["provider"], record["model"]) == ("easel", "easel-1")


def test_a_second_model_of_the_same_provider_is_one_more_record_and_no_code(studio):
    first = quote(studio)["estimate"]
    more = studio.registry.read_text().replace("default: easel-1", "default: easel-2") + """
  easel-2:
    provider: easel
    api_id: easel-two-2027
    usd_per_image: 0.05
    price_read: 2027-01-05
    does: [image]
    takes: {text: {}}
    makes: {sizes: {"1:1": 2048x2048}, format: png}
    prompt: {always: ["Nothing is written in the picture.", "One picture only."]}
"""
    studio.registry.write_text(more)

    estimate = quote(studio)["estimate"]
    job = pay(studio, estimate)["job"]["id"]
    corekit.work(studio.ws)

    assert estimate["digest"] != first["digest"] and estimate["total_usd"] == 0.05 and estimate["rows"][0]["model"] == "easel-2"
    record = corekit.job_json(studio.ws, job)
    assert record["state"] == "done" and record["usd"] == 0.05 and record["request"]["model"] == "easel-two-2027"
    assert record["request"]["size"] == "2048x2048" and record["prompt"].endswith("Nothing is written in the picture. One picture only.")


@pytest.mark.parametrize("change, field, allowed", [
    (("default: easel-1", "default: quill-1"), "model", ["easel-1"]),
    (("default: easel-1", "default: easel-9"), "model", ["easel-1"]),
    (('sizes: {"1:1": 1024x1024}', 'sizes: {"16:9": 1920x1080}'), "shape", ["16:9"]),
])
def test_what_the_model_cannot_do_is_refused_before_any_estimate(studio, change, field, allowed):
    studio.registry.write_text(studio.registry.read_text().replace(*change))

    out = quote(studio)

    assert not out["ok"] and "estimate" not in out
    assert (out["errors"][0]["class"], out["errors"][0]["field"], out["errors"][0]["allowed"]) == ("model", field, allowed)
    assert not (studio.ws.root / "boards" / studio.board / "assets").exists()


# --- a redo writes a new file ------------------------------------------------------------------

def shown(s) -> tuple[dict, Page]:
    out = tools.call(s.ws, "style", {"action": "show", "board": s.board})
    return out, Page((s.ws.root / out["page"]).read_text())


def decide(s, decision: str, said: str, seen: str | None = None, item: str = "mug") -> dict:
    if seen is None:
        seen = next(i for i in shown(s)[0]["items"] if i["id"] == item)["candidates"][-1]["seen"]
    return tools.call(s.ws, "style", {"action": "decide", "board": s.board, "item": item, "decision": decision, "seen": seen, "said": said})


def test_a_redo_writes_a_new_file_and_no_file_that_a_model_made_is_overwritten(studio):
    drawn(studio)
    first = studio.ws.root / "boards" / studio.board / "assets" / "mug" / "default-r1-a.png"
    redo = decide(studio, "redo", "drška treba da bude veća")
    studio.easel.picture = png((30, 30, 180), 16)

    estimate = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})["estimate"]
    second = pay(studio, estimate)["job"]
    corekit.work(studio.ws)

    assert redo["next"]["who"] == "agent" and (redo["next"]["tool"], redo["next"]["args"].get("action")) == ("cast", "draw") and "drška treba da bude veća" in redo["next"]["why"]
    assert estimate["rows"][0]["take"] == "default-r2-a" and second["take"] == "default-r2-a"
    assert first.read_bytes() == png((180, 30, 30), 16), "the first picture is as it was"
    assert first.with_name("default-r2-a.png").read_bytes() == png((30, 30, 180), 16)
    assert len(records(studio)) == 2 and len(studio.easel.sent) == 2
    assert [c["take"] for c in shown(studio)[0]["items"][1]["candidates"]] == ["default-r1-a", "default-r2-a"]


def test_another_take_of_an_unchanged_request_is_another_estimate_and_needs_its_own_yes(studio):
    estimate = quote(studio)["estimate"]
    job = pay(studio, estimate)["job"]["id"]
    early = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})
    corekit.work(studio.ws)

    another = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})

    assert early["warnings"] == [f"A take of mug is not at its end yet (the job {job}): this estimate is for one more."]
    assert another["warnings"] == [] and another["estimate"] == early["estimate"]
    assert another["estimate"]["digest"] != estimate["digest"] and another["estimate"]["rows"][0]["take"] == "default-r2-a"
    assert len(studio.easel.sent) == 1


def test_a_picture_that_is_already_in_the_board_is_not_written_again(studio):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    made = studio.ws.root / "boards" / studio.board / "assets" / "mug" / "default-r1-a.png"
    made.parent.mkdir(parents=True, exist_ok=True)
    made.write_bytes(png((1, 2, 3), 16))   # an earlier worker of this job put its picture there and died before it said so

    corekit.work(studio.ws)

    record = corekit.job_json(studio.ws, job)
    assert made.read_bytes() == png((1, 2, 3), 16) and record["state"] == "done" and record["usd"] == 0.02
    assert record["files"][0]["bytes"] == len(png((1, 2, 3), 16)), "the record names the file that is there"
    assert studio.easel.fetched == [], "it is not fetched a second time, so a link that has ended costs no picture"


def test_a_file_of_the_provider_that_is_no_picture_fails_the_job_at_its_cost(studio):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    studio.easel.picture = b"<html>too many requests</html>"

    corekit.work(studio.ws)

    record = corekit.job_json(studio.ws, job)
    assert (record["state"], record["usd"], record["files"]) == ("failed", 0.02, []) and "no picture by its bytes" in record["error"]
    assert not list((studio.ws.root / "boards" / studio.board).glob("assets/mug/default-*"))
    assert status(studio)["money"]["spent_usd"] == 0.02


# --- board decide: only what was shown, in the person's words -----------------------------------

def test_board_show_returns_the_candidate_with_its_fingerprint_its_prompt_and_its_cost(studio):
    job = drawn(studio)["job"]["id"]

    out, _ = shown(studio)

    style, mug = out["items"]
    assert (mug["id"], mug["state"], mug["why"], mug["title"], mug["kind"]) == ("mug", "draft", "it waits for a person's decision", "The red mug", KIND)
    (candidate,) = mug["candidates"]
    assert candidate == {"take": "default-r1-a", "file": f"boards/{studio.board}/assets/mug/default-r1-a.png",
                         "seen": candidate["seen"], "decision": None, "job": job, "model": "easel-1", "usd": 0.02,
                         "basis": "list", "prompt": PROMPT, "sent": [], "style": out["items"][0]["seen"], "in_style_now": True,
                         "at": corekit.job_json(studio.ws, job)["at"]["done"]}
    assert re.fullmatch(r"[0-9a-f]{8}", candidate["seen"]) and mug["seen"] == candidate["seen"] and mug["waits"] == "decision"
    assert out["money"] == {"spent_usd": 0.02, "held_usd": 0, "uncertain_usd": 0} and out["jobs"] == []
    step = out["next"]
    assert step["who"] == "person" and step["tool"] == "style" and step["fill"] == ["decision", "seen", "said"]
    assert step["args"] == {"action": "decide", "board": studio.board, "item": "mug"} and out["page"] in step["ask"]


def test_board_decide_approves_a_candidate_with_the_fingerprint_that_board_show_returned(studio):
    drawn(studio)
    seen = shown(studio)[0]["items"][1]["candidates"][0]["seen"]

    out = decide(studio, "approve", "to je to, ova šolja", seen)

    assert out["ok"] and out["did"] == "board decide: the person approved mug"
    assert [(i["id"], i["state"], i["seen"]) for i in out["items"]] == [("style", "approved", out["items"][0]["seen"]), ("mug", "approved", seen)]
    row = corekit.board_json(studio.ws, studio.board)["decisions"][-1]
    assert row == {"item": "mug", "decision": "approve", "seen": seen, "file": f"boards/{studio.board}/assets/mug/default-r1-a.png",
                   "said": "to je to, ova šolja", "how": "told", "by": "local", "at": row["at"]}
    assert out["next"]["who"] == "none", "the page was written again with the decision on it"
    assert "approve" in Page((studio.ws.root / "boards" / studio.board / "page" / "index.html").read_text()).text()


def test_a_fingerprint_that_board_show_did_not_return_approves_nothing(studio):
    drawn(studio)
    shown(studio)
    before = corekit.tree(studio.ws.root / "boards")

    out = decide(studio, "approve", "da", "0badc0de")

    assert not out["ok"] and (out["errors"][0]["class"], out["errors"][0]["field"]) == ("reference", "seen")
    assert len(out["errors"][0]["allowed"]) == 1 and corekit.tree(studio.ws.root / "boards") == before


def test_a_candidate_that_no_page_shows_yet_cannot_be_decided(studio):
    drawn(studio)
    seen = tools.call(studio.ws, "context", {"board": studio.board})["items"][1]["candidates"][0]["seen"]

    out = decide(studio, "approve", "da", seen)

    assert not out["ok"] and out["errors"][0]["field"] == "seen" and (out["next"]["tool"], out["next"]["args"].get("action")) == ("style", "show")
    assert len(corekit.board_json(studio.ws, studio.board)["decisions"]) == 1


def test_a_fingerprint_is_refused_after_the_words_of_the_asset_changed(studio):
    drawn(studio)
    seen = shown(studio)[0]["items"][1]["candidates"][0]["seen"]
    estimate = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "signature": "matt blue enamel"})["estimate"]
    pay(studio, estimate)   # new words of a kept asset change it once a yes pays for them
    shown(studio)

    out = decide(studio, "approve", "da", seen)

    assert not out["ok"] and out["errors"][0]["field"] == "seen" and seen not in out["errors"][0]["allowed"]


@pytest.mark.parametrize("change", ["byte", "words", "style"])
def test_an_approved_asset_is_stale_after_its_picture_its_words_or_the_style_changed(studio, change):
    drawn(studio)
    decide(studio, "approve", "to je to")
    stored = corekit.board_json(studio.ws, studio.board)

    if change == "byte":
        (studio.ws.root / "boards" / studio.board / "assets" / "mug" / "default-r1-a.png").write_bytes(png((9, 9, 9), 16))
    if change == "words":   # new words change a kept asset once a yes pays for them
        pay(studio, tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "what": "tin mug"})["estimate"])
    if change == "style":
        studio.style.write_text(studio.style.read_text().replace("felt.", "wool."))
    out = status(studio)

    assert next(i for i in out["items"] if i["id"] == "mug")["state"] == "stale" and "mug" in out["stale"]
    assert out["board"]["state"] == "stale" and corekit.board_json(studio.ws, studio.board) == stored, "no file was told"


def test_the_style_of_a_board_is_approved_again_with_its_fingerprint_and_has_no_other_round_yet(studio, tmp_path):
    tools.call(studio.ws, "cast", {"action": "add_ref", "board": studio.board, "files": [corekit.put(tmp_path / "in", "a.png", png())]})
    studio.style.write_text(studio.style.read_text().replace("felt.", "wool."))
    out, _ = shown(studio)
    seen = out["items"][0]["seen"]
    assert out["items"][0]["state"] == "stale" and (out["next"]["tool"], out["next"]["args"].get("action")) == ("style", "decide") and out["next"]["args"]["item"] == "style"

    redo = decide(studio, "redo", "previše vune", seen, item="style")
    approved = decide(studio, "approve", "vuna je u redu", seen, item="style")

    assert not redo["ok"] and (redo["errors"][0]["class"], redo["errors"][0]["field"]) == ("time", "decision")
    assert approved["ok"] and approved["board"]["state"] == "approved"
    assert corekit.board_json(studio.ws, studio.board)["decisions"][-1]["said"] == "vuna je u redu"


def test_a_decision_on_an_item_that_the_board_does_not_have_is_refused_with_the_items_it_has(studio):
    drawn(studio)
    shown(studio)

    out = decide(studio, "approve", "da", "0badc0de", item="kettle")

    assert not out["ok"] and out["errors"][0]["field"] == "item" and out["errors"][0]["allowed"] == ["style", "mug"]


# --- asset.json and the page -------------------------------------------------------------------

def test_asset_json_holds_the_words_of_a_person_apart_from_the_bookkeeping(studio):
    job = drawn(studio)["job"]["id"]

    stored = asset_json(studio)

    assert stored == {"version": 1, "id": "mug", "kind": KIND, "name": "The red mug", "what": "enamel mug",
                      "signature": "glossy red enamel, a chipped rim and a black handle",
                      "takes": [{"id": "default-r1-a", "of": "default", "round": 1, "job": job,
                                 "style": status(studio)["items"][0]["seen"]}],
                      "by": "local", "at": stored["at"]}
    record = corekit.job_json(studio.ws, job)
    assert record["files"][0]["file"].endswith("assets/mug/default-r1-a.png") and len(record["files"][0]["sha256"]) == 64


def test_the_words_of_a_new_asset_are_saved_by_its_estimate_and_new_words_by_the_yes_that_pays_for_them(studio):
    first = quote(studio)
    drawn(studio)
    changed = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "signature": "matt blue enamel"})
    other_kind = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "kind": "spaceship"})

    assert first["files"] == [f"boards/{studio.board}/assets/mug/asset.json"] and first["asset"]["line"] == LINE
    assert changed["asset"]["line"] == "The red mug, enamel mug, with matt blue enamel."
    assert asset_json(studio)["signature"] == MUG["signature"], "an estimate changes nothing of a kept asset"
    assert changed["files"] == [f"boards/{studio.board}/assets/mug/proposed.json"]
    paid = pay(studio, changed["estimate"])
    assert paid["ok"] and asset_json(studio)["signature"] == "matt blue enamel" and len(asset_json(studio)["takes"]) == 2
    assert not other_kind["ok"] and other_kind["errors"][0]["field"] == "kind" and asset_json(studio)["kind"] == KIND


def test_the_page_shows_the_candidate_with_its_exact_prompt_and_its_cost(studio):
    drawn(studio)

    out, page = shown(studio)

    pictures = [a["src"] for tag, a in page.tags if tag == "img"]
    assert pictures == ["../assets/mug/default-r1-a.png"]
    assert (studio.ws.root / "boards" / studio.board / "page" / pictures[0]).resolve().is_file()
    html = (studio.ws.root / out["page"]).read_text()
    assert f"<pre>{PROMPT}</pre>" in html, "the prompt stands on the page as it was sent"
    seen = out["items"][1]["candidates"][0]["seen"]
    assert "easel-1 · $0.02 (list price)" in page.text() and "$0.02 spent" in page.text()
    assert f"approve mug@{seen}" in page.text() and f"redo mug@{seen}" in page.text()
    used = {tag for tag, _ in page.tags}
    assert not used & {"script", "form", "input", "button", "textarea", "select", "a", "link", "iframe"}, "the page still writes nothing"


def test_the_page_escapes_the_words_of_an_asset_and_its_prompt(studio):
    quote(studio, name='<script>alert("mug")</script>', signature="a rim & a <b>handle</b>")
    job = pay(studio, tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})["estimate"])["job"]["id"]
    corekit.work(studio.ws)

    _, page = shown(studio)

    assert not {tag for tag, _ in page.tags} & {"script", "b"}
    assert 'a rim & a <b>handle</b>' in page.text() and '<script>alert("mug")</script>' in page.text()
    assert corekit.job_json(studio.ws, job)["state"] == "done"


# --- status and next ---------------------------------------------------------------------------

def test_next_leads_from_a_persons_request_to_an_approved_picture_and_stops_only_for_the_person(studio):
    """What an agent does with `next` alone, after a person asked for a prop from words."""
    said = {"approve.said": YES, "decision": "approve", "said": "to je to"}
    out, trail = quote(studio), []
    for _ in range(10):
        step = out["next"]
        trail.append((step["who"], step.get("tool"), (step.get("args") or {}).get("action")))
        if step["who"] == "none":
            break
        args = dict(step["args"])
        for field in step["fill"]:
            if field == "seen":
                args["seen"] = next(i for i in tools.call(studio.ws, "context", {"board": studio.board})["items"] if i["id"] == "mug")["candidates"][-1]["seen"]
            elif "." in field:
                args[field.split(".")[0]][field.split(".")[1]] = said[field]
            else:
                args[field] = said[field]
        out = tools.call(studio.ws, step["tool"], args)
        assert out["ok"], out["errors"]
        corekit.work(studio.ws)

    assert trail == [("person", "cast", "draw"), ("agent", "job", "wait"), ("agent", "style", "show"), ("person", "style", "decide"), ("none", None, None)]
    assert status(studio)["items"][1]["state"] == "approved" and len(studio.easel.sent) == 1


def test_status_changes_nothing_while_a_job_is_on_its_way_and_counts_its_money_as_held(studio):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    before = corekit.tree(studio.ws.root / "boards")

    out = status(studio)
    everything = tools.call(studio.ws, "context", {})

    assert corekit.tree(studio.ws.root / "boards") == before
    assert out["money"] == {"spent_usd": 0, "held_usd": 0.02, "uncertain_usd": 0} and [j["id"] for j in out["jobs"]] == [job]
    assert (out["next"]["tool"], out["next"]["args"].get("action")) == ("job", "wait") and everything["money"]["held_usd"] == 0.02
    assert everything["boards"][0]["jobs"][0]["state"] == "reserved"


def test_an_asset_with_words_and_no_picture_waits_for_a_draw(studio):
    quote(studio)
    tools.call(studio.ws, "style", {"action": "show", "board": studio.board})

    out = status(studio)

    assert [(i["id"], i["state"], i["why"]) for i in out["items"]][1] == ("mug", "draft", "nothing is drawn yet")
    assert out["next"]["who"] == "agent" and out["next"]["tool"] == "cast" and out["next"]["args"] == {"action": "draw", "board": studio.board, "asset": "mug"}


# --- the real registry and the real layout -----------------------------------------------------

@pytest.mark.parametrize("kind", data.sheets())
def test_the_real_registry_and_the_real_sheet_give_an_estimate_with_every_provider_closed(tmp_path, monkeypatch, kind):
    """The data that ships: for every sheet layout, the task names a model whose record fits the
    sheet's shape, and the estimate is built with the network closed (`tests/conftest.py` closes it)."""
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})["board"]["id"]
    real = {"real": False} if data.sheet(kind).get("people") else {}

    out = tools.call(ws, "cast", {"action": "draw", "board": board, "asset": "mug", "kind": kind, "name": "The red mug",
                                  "what": "enamel mug", "signature": "glossy red enamel and a black rim", **real})

    task = data.task("sheet.draw")
    record = data.model(task["default"])
    credits = {"1:1": 88, "9:16": 46, "16:9": 46}[data.sheet(kind)["shape"]]
    expected = round(credits * record["usd_per_credit"], 4)
    assert out["ok"] and out["estimate"]["total_usd"] == expected == out["estimate"]["rows"][0]["usd"]
    assert out["estimate"]["rows"][0]["model"] == task["default"] and out["estimate"]["leaves"] == []
    assert task["kind"] in record["does"] and data.sheet(kind)["shape"] in record["makes"]["sizes"]
    assert ws.host.waiting == [] and not (ws.root / "boards" / board / "jobs").exists()


# --- the laptop's worker -----------------------------------------------------------------------

def test_the_laptops_host_starts_one_worker_process_for_a_job_and_the_worker_takes_it_to_its_end(studio, monkeypatch):
    from adapters import host
    from core import work
    started = []
    monkeypatch.setattr(host.subprocess, "Popen", lambda command, **options: started.append((command, options)))
    ws = Workspace(studio.ws.root, corekit.Laptop(studio.ws.root))   # the laptop's own host, in place of the stage

    job = tools.call(ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug",
                                  "approve": {"estimate": quote(studio)["estimate"]["digest"], "said": YES}})["job"]["id"]

    ((command, options),) = started
    assert command[1:] == ["-m", "core.work", "--workspace", str(ws.root), job] and options["start_new_session"] is True
    assert (options["cwd"] / "core" / "work.py").is_file() and studio.easel.sent == []

    assert work.main(command[3:]) == 0   # what that process does
    assert corekit.job_json(ws, job)["state"] == "done" and len(studio.easel.sent) == 1
    assert work.main(["--workspace", str(ws.root)]) == 2
