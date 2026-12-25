"""A paid job that went wrong can be closed (fix 06): a ceiling that is no number pays nothing, a
lost answer does not lose the clip when a person finds its task, a worker that cannot go on ends
its job, a take that a cut call left over is started once by the same yes, a task that renders
is said to render, a person can end a job that was never sent, and only a clear no of the
provider ends a job as refused. Every provider here is made up."""
from __future__ import annotations

import json

import pytest

from core import data, jobs, tools, workspace
from tests import corekit
from tests.test_core_clip import _job, check, clip, plan, set_, spent, start, still, wait_all  # noqa: F401
from tests.test_core_draw import MUG, YES, asset_json, pay, quote, records, status, studio  # noqa: F401


def clips_sent(s) -> list[dict]:
    return [r for r in s.easel.sent if "duration" in r]


def settled(s, job: str) -> list[float]:
    """What the host was told that one job cost, each time that its hold was settled."""
    return [usd for name, usd in s.ws.host.settled if name == job]


def manifest(s, run: str) -> list[dict]:
    path = s.ws.root / "runs" / run / "manifest.json"
    return json.loads(path.read_text())["rows"] if path.is_file() else []


def lost_clip(s) -> tuple[str, str, str]:
    """One clip whose one request left and whose answer never came. Returns the run, the yes and the job."""
    s.easel.lose = TimeoutError("the read operation timed out")
    out = check(s, plan(s))
    run, digest = out["run"]["id"], out["estimate"]["digest"]
    start(s, run, digest)
    wait_all(s)
    s.easel.lose = None
    return run, digest, _job(s, run)


# --- a ceiling that is not a number ---------------------------------------------------------------------

@pytest.mark.parametrize("ceiling", [float("nan"), float("inf"), float("-inf")])
def test_a_ceiling_that_is_no_finite_number_is_refused_with_the_fix_before_any_money_is_held(studio, ceiling):
    estimate = quote(studio)["estimate"]
    before = corekit.tree(studio.ws.root)

    out = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug",
                                         "approve": {"estimate": estimate["digest"], "said": YES, "ceiling_usd": ceiling}})

    assert not out["ok"]
    (error,) = out["errors"]
    assert error["field"] == "approve.ceiling_usd" and "finite number" in error["rule"] and "finite number" in error["fix"]
    assert studio.ws.host.held == [] and studio.ws.host.waiting == [] and studio.easel.sent == []
    assert corekit.tree(studio.ws.root) == before, "nothing is written: no take and no job"


def test_the_gate_itself_refuses_a_ceiling_that_is_no_number_when_a_caller_brings_one(studio):
    """The call's own check reads the arguments; the gate reads the yes again, because a stored
    yes reaches it by another road."""
    quote(studio)
    asset = asset_json(studio)
    from core import board_ops as step, files, status as boards
    board = files.board(studio.ws, studio.board)
    ask, _ = step._ask(studio.ws, board, asset, 1, "easel-1", False)
    estimate, sends = jobs.quote(studio.ws, boards.scope(studio.board), [ask])

    with pytest.raises(jobs.Refused) as no:
        jobs.pay(studio.ws, boards.scope(studio.board), estimate, sends,
                 {"estimate": estimate["digest"], "said": YES, "ceiling_usd": float("nan")})

    (error,) = no.value.errors
    assert error["field"] == "approve.ceiling_usd" and "finite number" in error["rule"] and str(estimate["total_usd"]) in error["fix"]
    assert studio.ws.host.held == [] and records(studio) == []


# --- a lost answer does not lose the clip: a person gives the task that they found -----------------------

def test_a_person_gives_the_task_that_they_found_and_the_clip_is_fetched_at_the_providers_count(set_):
    run, digest, job = lost_clip(set_)
    step = tools.call(set_.ws, "context", {"run": run})["next"]
    assert (step["tool"], step["args"].get("action")) == ("job", "settle") and "`task`" in step["ask"], "the person is told that the task's own id saves the clip"

    out = tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "easel-task-77", "said": "tu je: easel-task-77"})

    assert out["ok"], out["errors"]
    on_disk = corekit.job_json(set_.ws, job)
    assert on_disk["state"] == "accepted" and on_disk["handle"] == {"task": "easel-task-77", "clip": True}, "saved before anyone waits"
    assert on_disk["settled"]["task"] == "easel-task-77" and on_disk["settled"]["said"] == "tu je: easel-task-77"
    assert on_disk["usd"] is None and (out["next"]["tool"], out["next"]["args"].get("action")) == ("job", "wait") and settled(set_, job) == [], "its money stays held"
    assert set_.ws.host.waiting == [job], "a worker is started to fetch it"

    wait_all(set_)
    done = start(set_, run)

    on_disk = corekit.job_json(set_.ws, job)
    assert on_disk["state"] == "done" and (on_disk["usd"], on_disk["basis"]) == (4.875, "metered"), "the provider counted 19.5 s, not the 20 of the estimate"
    assert set_.easel.fetched == [{"task": "easel-task-77", "clip": True}]
    (row,) = manifest(set_, run)
    assert done["recorded"] == ["walk-r1-a"] and (row["id"], row["usd"], row["record"]) == ("walk-r1-a", 4.875, f"jobs/{job}.json")
    assert (set_.ws.root / "runs" / run / row["file"]).read_bytes() == set_.easel.clip
    assert len(clips_sent(set_)) == 1 and start(set_, run, digest)["started"] == [], "nothing was sent a second time"
    assert done["money"] == {"spent_usd": 4.875, "held_usd": 0, "uncertain_usd": 0} and done["next"]["tool"] == "verdict"


def test_a_task_that_a_person_found_goes_to_one_job_only(set_):
    run, _, job = lost_clip(set_)
    other_run, _, other = lost_clip(set_)
    assert tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "easel-task-77", "said": "tu je"})["ok"]

    twice = tools.call(set_.ws, "job", {"action": "settle", "job": other, "accepted": True, "task": "easel-task-77", "said": "isti"})
    no = tools.call(set_.ws, "job", {"action": "settle", "job": other, "accepted": False, "task": "easel-task-78", "said": "nema ga"})

    assert not twice["ok"] and twice["errors"][0]["field"] == "task" and job in twice["errors"][0]["fix"]
    assert not no["ok"] and no["errors"][0]["field"] == "task", "a task that was found was accepted"
    assert corekit.job_json(set_.ws, other)["state"] == "uncertain" and corekit.job_json(set_.ws, other)["handle"] is None


def test_a_picture_has_no_task_that_a_person_could_name(studio):
    estimate = quote(studio)["estimate"]
    job = pay(studio, estimate)["job"]["id"]
    studio.easel.lose = TimeoutError("the read timed out")
    corekit.work(studio.ws)
    assert "`task`" not in status(studio)["next"]["ask"]

    out = tools.call(studio.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "easel-1", "said": "tu je"})

    assert not out["ok"] and (out["errors"][0]["class"], out["errors"][0]["field"]) == ("model", "task")
    assert corekit.job_json(studio.ws, job)["state"] == "uncertain"


# --- a worker that cannot go on ----------------------------------------------------------------------------

def test_a_worker_that_cannot_go_on_before_the_send_ends_its_job_as_failed_at_no_cost_with_the_cause(set_, monkeypatch):
    out = check(set_, plan(set_))
    run, digest = out["run"]["id"], out["estimate"]["digest"]
    start(set_, run, digest)
    job = _job(set_, run)

    def gone(record):   # a fault of this machine: the worker cannot load what it needs, before anything could leave
        raise ImportError("No module named 'adapters.providers.easel'")
    with monkeypatch.context() as broken:
        broken.setattr(data, "adapter", gone)
        wait_all(set_)

    on_disk = corekit.job_json(set_.ws, job)
    assert (on_disk["state"], on_disk["usd"]) == ("failed", 0.0) and "sent" not in on_disk["at"]
    assert "ImportError: No module named 'adapters.providers.easel'" in on_disk["error"] and "nothing was sent" in on_disk["error"]
    assert settled(set_, job) == [0.0] and clips_sent(set_) == []

    waited = tools.call(set_.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    shown = tools.call(set_.ws, "context", {"run": run})
    assert waited["job"]["state"] == "failed" and waited["warnings"] == [] and set_.ws.host.waiting == [], "no worker is started for it again"
    assert shown["next"]["who"] == "person" and "ImportError" in shown["next"]["ask"] and "never sent" in shown["next"]["ask"]
    again = start(set_, run, digest)
    assert again["started"] == [] and clips_sent(set_) == [], "its yes is used up"


def test_a_job_for_which_no_worker_can_start_ends_after_three_were_started(studio, monkeypatch):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    clock = [workspace.time.time()]
    monkeypatch.setattr(workspace, "now", lambda: workspace.time.strftime("%Y-%m-%dT%H:%M:%SZ", workspace.time.gmtime(clock[0])))
    monkeypatch.setattr(workspace.time, "time", lambda: clock[0])
    seen = []
    for _ in range(4):   # a minute apart, and the worker that was started never held the job
        studio.ws.host.waiting.clear()
        seen.append(tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0}))
        clock[0] += 60

    assert [(waited["job"]["state"], bool(waited["warnings"])) for waited in seen] == [("reserved", True)] * 3 + [("failed", False)]
    on_disk = corekit.job_json(studio.ws, job)
    assert (on_disk["state"], on_disk["usd"]) == ("failed", 0.0) and "No worker could take the job on" in on_disk["error"]
    assert "Nothing was sent" in on_disk["error"] and studio.easel.sent == [] and studio.ws.host.settled == [(job, 0.0)]
    assert studio.ws.host.waiting == [], "the last call ends it and starts nothing"
    tools.call(studio.ws, "style", {"action": "show", "board": studio.board})
    step = status(studio)["next"]
    assert step["who"] == "person" and "No worker could take the job on" in step["ask"]


def test_a_second_wait_within_the_moment_starts_no_second_worker(studio):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    studio.ws.host.waiting.clear()

    first = tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    second = tools.call(studio.ws, "job", {"action": "wait", "job": job, "wait_s": 0})

    assert studio.ws.host.waiting == [job] and "taken up again" in first["warnings"][0] and second["warnings"] == []
    corekit.work(studio.ws)
    assert corekit.job_json(studio.ws, job)["state"] == "done" and "taken_up" not in corekit.job_json(studio.ws, job)


def test_a_clip_that_cannot_be_fetched_for_the_stated_time_stops_for_the_person_and_can_be_looked_at_again(set_):
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    set_.easel.stuck = RuntimeError("download failed after 3 tries (HTTP 503)")
    wait_all(set_)
    job = _job(set_, run)
    first = corekit.job_json(set_.ws, job)
    assert first["state"] == "accepted" and first["task"]["state"] == "unread" and "is not fetched yet" in first["error"]

    path = next(set_.ws.root.glob(f"*/*/jobs/{job}.json"))
    path.write_text(json.dumps({**first, "task": {**first["task"], "since": "2026-01-01T00:00:00Z"}}))   # it has stood so for longer than the stated time
    jobs.run(set_.ws, job)

    stopped = corekit.job_json(set_.ws, job)
    assert stopped["state"] == "uncertain" and f"{jobs.STUCK_S / 60:.0f} minutes" in stopped["error"] and "HTTP 503" in stopped["error"]
    step = tools.call(set_.ws, "context", {"run": run})["next"]
    assert step["who"] == "person" and (step["tool"], step["args"].get("action")) == ("job", "settle")
    assert tools.call(set_.ws, "job", {"action": "wait", "job": job, "wait_s": 0})["warnings"] == [] and set_.ws.host.waiting == []

    set_.easel.stuck = None
    other = tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "another", "said": "drugi"})
    again = tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "easel-1", "said": "i dalje je tamo"})
    wait_all(set_)

    assert not other["ok"] and other["errors"][0]["field"] == "task", "a job keeps the one task that the provider gave it"
    assert again["ok"] and corekit.job_json(set_.ws, job)["state"] == "done" and len(clips_sent(set_)) == 1


# --- a task that renders, and a state that nobody knows ---------------------------------------------------

def test_a_wait_on_a_task_that_still_renders_says_so_and_warns_of_nothing(set_):
    set_.easel.running = 4
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)
    job = _job(set_, run)

    answers = []
    for _ in range(3):
        answers.append(tools.call(set_.ws, "job", {"action": "wait", "job": job, "wait_s": 0}))
        wait_all(set_)   # the worker that the call started asks the provider once more

    for waited in answers:
        assert waited["ok"] and waited["warnings"] == [], waited["warnings"]
        assert waited["job"]["state"] == "accepted" and "still renders" in waited["did"] and "easel" in waited["did"]
        assert (waited["next"]["tool"], waited["next"]["args"].get("action")) == ("job", "wait")
    on_disk = corekit.job_json(set_.ws, job)
    assert on_disk["task"]["state"] == "running" and on_disk["error"] is None and len(clips_sent(set_)) == 1

    tools.call(set_.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    wait_all(set_)
    done = corekit.job_json(set_.ws, job)
    assert done["state"] == "done" and "task" not in done


def test_a_state_of_a_task_that_the_adapter_does_not_know_stops_for_the_person_after_the_stated_time(set_):
    set_.easel.unknown = "paused_by_operator"
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)
    job = _job(set_, run)

    early = corekit.job_json(set_.ws, job)
    waited = tools.call(set_.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    assert early["state"] == "accepted" and early["task"]["state"] == "unknown" and early["task"]["said"] == "paused_by_operator"
    assert "paused_by_operator" in early["error"] and f"{jobs.STUCK_S / 60:.0f} minutes" in early["error"], "the time is stated"
    assert "still renders" not in waited["did"] and "paused_by_operator" in waited["job"]["error"]

    path = next(set_.ws.root.glob(f"*/*/jobs/{job}.json"))
    path.write_text(json.dumps({**early, "task": {**early["task"], "since": "2026-01-01T00:00:00Z"}}))
    wait_all(set_)

    late = corekit.job_json(set_.ws, job)
    assert late["state"] == "uncertain" and "paused_by_operator" in late["error"] and late["usd"] is None
    step = tools.call(set_.ws, "context", {"run": run})["next"]
    assert step["who"] == "person" and (step["tool"], step["args"].get("action")) == ("job", "settle") and "paused_by_operator" in step["ask"]
    assert tools.call(set_.ws, "job", {"action": "wait", "job": job, "wait_s": 0})["job"]["state"] == "uncertain" and set_.ws.host.waiting == []


def test_the_laptops_worker_stays_with_a_task_that_renders_and_asks_again(set_, monkeypatch):
    set_.easel.running = 3
    naps = []
    monkeypatch.setattr(jobs.time, "sleep", naps.append)
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])

    job = jobs.run(set_.ws, set_.ws.host.waiting.pop(), stay=600)

    assert job["state"] == "done" and naps == [jobs.POLL_S] * 3, "one worker asked four times, and nobody had to start another"


# --- a person ends a job that was never sent ---------------------------------------------------------------

def test_a_person_ends_a_job_that_was_never_sent_and_the_same_yes_starts_nothing_more(set_):
    out = check(set_, plan(set_))
    run, digest = out["run"]["id"], out["estimate"]["digest"]
    start(set_, run, digest)
    set_.ws.host.waiting.clear()   # no worker took it yet
    job = _job(set_, run)
    assert tools.call(set_.ws, "context", {"run": run})["money"]["held_usd"] == 5.0

    yes = tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "said": "stani"})
    out = tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": False, "said": "stani, ne treba"})

    assert not yes["ok"] and yes["errors"][0]["field"] == "accepted", "nobody accepted what was never sent"
    on_disk = corekit.job_json(set_.ws, job)
    assert out["ok"] and (on_disk["state"], on_disk["usd"]) == ("refused", 0.0) and on_disk["settled"]["said"] == "stani, ne treba"
    assert "A person ended it before anything was sent" in on_disk["error"] and settled(set_, job) == [0.0]
    assert tools.call(set_.ws, "context", {"run": run})["money"] == {"spent_usd": 0, "held_usd": 0, "uncertain_usd": 0}

    again = start(set_, run, digest)
    jobs.run(set_.ws, job)   # a worker that comes late finds it ended
    wait_all(set_)

    assert again["started"] == [] and not again["ok"] and again["errors"][0]["class"] == "approval", "the same yes pays nothing more"
    assert clips_sent(set_) == [] and spent(set_) == 1


def test_a_job_that_a_worker_holds_is_not_ended_under_it(studio):
    job = pay(studio, quote(studio)["estimate"])["job"]["id"]
    worker = studio.ws.host.lease(f"jobs/{job}", 300, wait=0)

    out = tools.call(studio.ws, "job", {"action": "settle", "job": job, "accepted": False, "said": "stani"})
    worker.release()

    assert not out["ok"] and out["errors"][0]["class"] == "time" and corekit.job_json(studio.ws, job)["state"] == "reserved"


# --- a paying call that was cut between the take and the job's record --------------------------------------

def cut(ws, at: str = "hold"):
    """The paying call dies at this point of the gate: after its take is written, before its job's record."""
    def die(*args):
        raise corekit.Killed
    real = getattr(ws.host, at)
    setattr(ws.host, at, die)
    return lambda: setattr(ws.host, at, real)


def test_a_take_that_a_cut_call_left_over_is_named_and_started_once_by_the_same_yes(set_):
    out = check(set_, plan(set_))
    run, digest = out["run"]["id"], out["estimate"]["digest"]
    mend = cut(set_.ws)
    with pytest.raises(corekit.Killed):
        start(set_, run, digest)
    mend()
    left = json.loads((set_.ws.root / "runs" / run / "run.json").read_text())["takes"]
    assert [take["id"] for take in left] == ["walk-r1-a"] and spent(set_) == 0, "the take is written, and no job has it"

    seen = tools.call(set_.ws, "context", {"run": run})
    assert seen["estimate"]["digest"] == digest, "the estimate is the one that the yes named: the take keeps its name"
    assert any("walk-r1-a" in warning and "left over" in warning for warning in seen["warnings"])
    assert seen["next"]["who"] == "person" and "walk-r1-a" in seen["next"]["ask"] and seen["next"]["args"]["approve"] == {"estimate": digest}

    again = start(set_, run, digest)
    wait_all(set_)
    third = start(set_, run, digest)

    (job,) = again["started"]
    takes = json.loads((set_.ws.root / "runs" / run / "run.json").read_text())["takes"]
    assert [(take["id"], take["job"]) for take in takes] == [("walk-r1-a", left[0]["job"])] and job["id"] == left[0]["job"]
    assert any("walk-r1-a" in warning for warning in again["warnings"]), "the call that starts it names it"
    assert len(clips_sent(set_)) == 1 and spent(set_) == 1 and third["started"] == []
    assert [row["id"] for row in manifest(set_, run)] == ["walk-r1-a"] and third["warnings"] == []


def test_a_left_over_take_of_two_keeps_the_job_that_was_saved_and_starts_only_the_other(set_):
    """Two takes of a still under one yes: the call dies after the first record is written."""
    out = check(set_, plan(set_, still(), clip(frame="first")))
    run, digest = out["run"]["id"], out["estimate"]["digest"]
    real, calls = set_.ws.write_json, []

    def dies_on_the_second_record(path, obj):
        if "/jobs/" in path.as_posix():
            calls.append(path)
            if len(calls) == 2:
                raise corekit.Killed
        return real(path, obj)
    set_.ws.write_json = dies_on_the_second_record
    with pytest.raises(corekit.Killed):
        start(set_, run, digest)
    set_.ws.write_json = real
    assert spent(set_) == 1

    again = start(set_, run, digest)
    wait_all(set_)
    tools.call(set_.ws, "job", {"action": "wait", "job": calls[0].stem, "wait_s": 0})   # the saved one had no worker yet
    wait_all(set_)
    done = start(set_, run)

    assert [job["take"] for job in again["started"]] == ["r1-b"], "only the take that has no job is started"
    assert done["recorded"] == ["first-r1-a", "first-r1-b"] and len(set_.easel.sent) == 2 and spent(set_) == 2


def test_a_left_over_take_of_a_sheet_is_named_and_started_once_by_the_same_yes(studio):
    estimate = quote(studio)["estimate"]
    mend = cut(studio.ws)
    with pytest.raises(corekit.Killed):
        pay(studio, estimate)
    mend()
    left = asset_json(studio)["takes"]
    assert [take["id"] for take in left] == ["default-r1-a"] and records(studio) == []

    asked = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})
    assert asked["estimate"]["digest"] == estimate["digest"] and any("default-r1-a" in w and "left over" in w for w in asked["warnings"])

    again = pay(studio, estimate)
    corekit.work(studio.ws)
    third = pay(studio, estimate)

    assert again["ok"] and again["job"]["id"] == left[0]["job"] and any("default-r1-a" in w for w in again["warnings"])
    assert [take["id"] for take in asset_json(studio)["takes"]] == ["default-r1-a"]
    assert third["job"]["id"] == again["job"]["id"] and "nothing new was sent" in third["did"]
    assert len(studio.easel.sent) == 1 and len(records(studio)) == 1


def test_a_take_that_a_later_take_followed_is_not_started_again(set_):
    """A run of before this fix: the cut take was passed over and a second round was paid."""
    out = check(set_, plan(set_))
    run, digest = out["run"]["id"], out["estimate"]["digest"]
    start(set_, run, digest)
    wait_all(set_)
    path = set_.ws.root / "runs" / run / "run.json"
    state = json.loads(path.read_text())
    ghost = {**state["takes"][0], "id": "walk-r7-a", "round": 7, "job": "j_00000000"}   # written before the take that was made
    path.write_text(json.dumps({**state, "takes": [ghost, *state["takes"]]}))

    seen = start(set_, run, digest)

    assert seen["started"] == [] and seen["warnings"] == [] and len(clips_sent(set_)) == 1


# --- the question for a clip's verdict names every file that the clip was made from ------------------------

def test_the_question_for_a_clips_verdict_names_the_still_the_sheet_and_the_plate(set_):
    """A clip that starts on a still binds no sheet on this model: the person still watches it
    beside the still, the figure's sheet and the place's plate."""
    out = check(set_, plan(set_, clip(frame="first"), still()))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)
    start(set_, run)
    picked = start(set_, run, pick={"item": "first", "row": "first-r1-b", "said": "ova druga"})
    start(set_, run, picked["estimate"]["digest"])
    wait_all(set_)

    step = start(set_, run)["next"]

    assert step["who"] == "person" and step["tool"] == "verdict"
    job = corekit.job_json(set_.ws, _job_of(set_, run, "walk"))
    assert [gone["file"] for gone in job["leaves"]] == [f"runs/{run}/raw/first-r1-b.png"], "only the still was sent"
    for file in (f"runs/{run}/raw/walk-r1-a.mp4", f"runs/{run}/raw/first-r1-b.png", set_.sheets["mara"], set_.sheets["shop"]):
        assert file in step["ask"], file
    assert "`mara`" in step["ask"] and "`shop`" in step["ask"] and "the still" in step["ask"]
    assert f"runs/{run}/raw/first-r1-a.png" not in step["ask"], "the take that was not picked is no part of it"


def _job_of(s, run: str, item: str) -> str:
    return next(json.loads(p.read_text())["id"] for p in (s.ws.root / "runs" / run / "jobs").glob("j_*.json")
                if json.loads(p.read_text())["item"] == item)


# --- what the review of this change asked for --------------------------------------------------------------

def test_a_worker_that_cannot_go_on_after_the_provider_accepted_keeps_the_job_and_stops_for_the_person_in_time(set_, monkeypatch):
    """After the provider accepted the task it may bill, so "failed at no cost" would not be
    true: the job stays to be fetched, the cause is in its record, and it stops for a person
    once nobody could read it for the stated time. No worker is started for it after that."""
    set_.easel.running = 1
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)
    job = _job(set_, run)

    def broken(record, request, usage=None):   # a fault of the platform outside the send and outside the fetch
        raise KeyError("usd_per_second")
    with monkeypatch.context() as fault:
        fault.setattr(set_.easel, "cost", broken)
        jobs.run(set_.ws, job)
        first = corekit.job_json(set_.ws, job)
        path = next(set_.ws.root.glob(f"*/*/jobs/{job}.json"))
        path.write_text(json.dumps({**first, "task": {**first["task"], "since": "2026-01-01T00:00:00Z"}}))   # it has stood so for the stated time
        jobs.run(set_.ws, job)

    assert first["state"] == "accepted" and first["task"]["state"] == "unread" and "KeyError: 'usd_per_second'" in first["error"]
    assert first["usd"] is None, "its money stays held: the provider has the task"

    stopped = corekit.job_json(set_.ws, job)
    assert stopped["state"] == "uncertain" and "KeyError" in stopped["error"] and "may be billed" in stopped["error"]
    set_.ws.host.waiting.clear()
    waited = tools.call(set_.ws, "job", {"action": "wait", "job": job, "wait_s": 0})
    assert waited["job"]["state"] == "uncertain" and set_.ws.host.waiting == [], "no worker is started for it again"
    assert "easel-1" in tools.call(set_.ws, "context", {"run": run})["next"]["ask"], "the person is told which task the job holds"


def test_a_look_that_comes_long_after_the_last_one_starts_the_stated_time_again(set_):
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    set_.easel.stuck = RuntimeError("HTTP 503")
    wait_all(set_)
    job = _job(set_, run)
    first = corekit.job_json(set_.ws, job)
    path = next(set_.ws.root.glob(f"*/*/jobs/{job}.json"))
    long_ago = {**first["task"], "since": "2026-01-01T00:00:00Z", "asked": "2026-01-01T00:00:05Z"}   # two looks, then nobody looked for months
    path.write_text(json.dumps({**first, "task": long_ago}))

    jobs.run(set_.ws, job)

    again = corekit.job_json(set_.ws, job)
    assert again["state"] == "accepted" and again["task"]["since"] != "2026-01-01T00:00:00Z", "one failed look after a long pause is no ten minutes of failing"


def test_a_worker_that_cannot_save_the_providers_answer_leaves_the_job_uncertain(set_, monkeypatch):
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    job = _job(set_, run)
    real = set_.ws.write_json

    def full(path, obj):   # the disk fails at the moment when the handle is to be saved
        if isinstance(obj, dict) and obj.get("state") == "accepted":
            raise OSError("[Errno 28] No space left on device")
        return real(path, obj)
    monkeypatch.setattr(set_.ws, "write_json", full)
    wait_all(set_)
    monkeypatch.setattr(set_.ws, "write_json", real)

    on_disk = corekit.job_json(set_.ws, job)
    assert on_disk["state"] == "uncertain" and "No space left on device" in on_disk["error"] and on_disk["handle"] is None
    next_step = tools.call(set_.ws, "context", {"run": run})["next"]
    assert len(clips_sent(set_)) == 1 and (next_step["tool"], next_step["args"].get("action")) == ("job", "settle")
    assert tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "easel-1", "said": "tu je"})["ok"]
    wait_all(set_)
    assert corekit.job_json(set_.ws, job)["state"] == "done" and len(clips_sent(set_)) == 1, "the paid clip is not lost"


def test_a_task_id_that_a_person_mistyped_can_be_corrected_and_the_clip_is_still_fetched(set_):
    run, _, job = lost_clip(set_)
    tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "easel-task-typo", "said": "tu je"})
    set_.easel.stuck = RuntimeError("HTTP 404: no such task")   # nobody can fetch a task that is not there
    wait_all(set_)
    first = corekit.job_json(set_.ws, job)
    path = next(set_.ws.root.glob(f"*/*/jobs/{job}.json"))
    path.write_text(json.dumps({**first, "task": {**first["task"], "since": "2026-01-01T00:00:00Z"}}))
    jobs.run(set_.ws, job)
    assert corekit.job_json(set_.ws, job)["state"] == "uncertain"
    ask = tools.call(set_.ws, "context", {"run": run})["next"]["ask"]
    assert "easel-task-typo" in ask and "mistyped" in ask

    set_.easel.stuck = None
    out = tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "easel-task-77", "said": "pogrešio sam, ovo je pravi"})
    wait_all(set_)

    on_disk = corekit.job_json(set_.ws, job)
    assert out["ok"] and on_disk["state"] == "done" and on_disk["handle"]["task"] == "easel-task-77" and on_disk["usd"] == 4.875
    assert len(clips_sent(set_)) == 1


def test_a_task_id_of_only_spaces_is_refused_by_the_gate(set_):
    _, _, job = lost_clip(set_)

    out = tools.call(set_.ws, "job", {"action": "settle", "job": job, "accepted": True, "task": "   ", "said": "tu je"})

    assert not out["ok"] and out["errors"][0]["field"] == "task" and corekit.job_json(set_.ws, job)["state"] == "uncertain"


def test_a_ceiling_that_is_a_very_large_whole_number_is_a_ceiling(studio):
    estimate = quote(studio)["estimate"]

    out = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug",
                                         "approve": {"estimate": estimate["digest"], "said": YES, "ceiling_usd": 10 ** 400}})

    assert out["ok"], out["errors"]
