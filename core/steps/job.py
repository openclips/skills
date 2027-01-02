"""Step `job`: wait for async jobs (<=25s) or settle uncertain jobs with provider task IDs."""
from __future__ import annotations

import time

from core import agent_tools, files, jobs, runs, scope, v2_next, where
from core.answer import Refused, answer, fault, nobody
from core.workspace import Workspace

WAIT_S = 25


def run(ws: Workspace, args: dict) -> dict:
    action = args["action"]
    top = ws.top
    if args["job"].startswith(("p_", "w_")) and action == "settle":
        return _settle_beside(top, args)
    scoped, account_id = (top, None) if agent_tools.owns(top, args["job"]) else scope.resolve(top, args, require_account=False)
    if action == "wait":
        return v2_next.adapt_answer(wait(scoped, args), account_id=account_id)
    if action == "settle":
        for req in ("accepted", "said"):
            if req not in args:
                raise Refused(fault("shape", req, f"`job` settle requires `{req}`", None, f"Provide `{req}`."))
        return v2_next.adapt_answer(settle(scoped, args), account_id=account_id)
    raise Refused(fault("shape", "action", "unknown job action", action, "Use one of: wait, settle."))


def wait(ws: Workspace, args: dict) -> dict:
    job = jobs.find(ws, args["job"])
    until = time.monotonic() + min(args.get("wait_s", WAIT_S), WAIT_S)
    warnings, quiet = [], False
    if jobs.renders(job) and jobs.idle(ws, job["id"]):
        job, quiet = jobs.take_up(ws, job["id"])[0], True
    while job["state"] in jobs.OPEN and time.monotonic() < until:
        time.sleep(0.25)
        job = jobs.find(ws, job["id"])
    if job["state"] == "uncertain" and "uncertain" not in job["at"]:
        job = jobs.run(ws, job["id"]) or job
    elif job["state"] in jobs.OPEN and not quiet and jobs.idle(ws, job["id"]):
        job, how = jobs.take_up(ws, job["id"])
        if how == "again" and not jobs.renders(job):
            warnings.append(f"No worker held the job {job['id']}, so it was taken up again. Nothing is sent twice."
                            + (" To stop it before it is sent, end it with `job` (`action: settle`, `accepted: false`)."
                               if job["state"] == "reserved" else ""))
    written_files = [made["file"] for made in job["files"]]
    recorded_ids: list[str] = []
    if job["state"] == "done" and job["scope"].startswith("runs/"):
        run_id = job["scope"].partition("/")[2]
        try:
            with ws.lease(runs.scope(run_id)):
                new_rows = runs.record(ws, files.run(ws, run_id))
                if new_rows:
                    recorded_ids = [r["id"] for r in new_rows]
                    written_files.append(ws.rel(files.manifest_file(ws, run_id)))
        except Exception:
            pass
    did = f"job wait: the job {job['id']} is {job['state']}" + (" after the wait" if job["state"] in jobs.OPEN else "")
    if recorded_ids:
        did += f"; recorded {', '.join(recorded_ids)} in manifest"
    if jobs.renders(job):
        did = f"job wait: the job {job['id']} still renders: {job['provider']} has its task, and the {job['kind']} of {job['item']} is not made yet"
    return answer(
        did,
        _next(ws, job),
        warnings=warnings,
        files=list(dict.fromkeys(written_files)),
        job=jobs.brief(job),
        **({"recorded": recorded_ids} if recorded_ids else {}),
    )


def settle(ws: Workspace, args: dict) -> dict:
    job = jobs.settle(ws, args["job"], args["accepted"], args["said"], args.get("usd"), args.get("task"))
    went_on = f"; it goes on with the task {args['task']}, and what it made is fetched" if job["state"] == "accepted" else ""
    return answer(f"job settle: the job {job['id']} is {job['state']}{went_on}", _next(ws, job), job=jobs.brief(job))


def _settle_beside(top: Workspace, args: dict) -> dict:
    """Settle what an Account may have been billed without a job, such as a read whose answer was lost (`jobs.hold_beside`), or give back
    the room that its budget keeps for the rest of approved work."""
    for req in ("accepted", "said"):
        if req not in args:
            raise Refused(fault("shape", req, f"`job` settle requires `{req}`", None, f"Provide `{req}`."))
    scoped, account_id = scope.resolve(top, args, require_account=True)
    one = jobs.settle_by_word(scoped, args["job"], args["accepted"], args["said"], args.get("usd"))
    return answer(f"job settle: {one['id']} ({one['what']}) is {one['state']}, {jobs.dollars(one['usd'])}", nobody("It counts for the budget of the account with this sum now."),
                  account=account_id, payment=one, **({"budget": left} if (left := jobs.budget(scoped)) else {}))


def _next(ws: Workspace, job: dict) -> dict:
    kind, _, name = job["scope"].partition("/")
    if kind == agent_tools.FOLDER:
        return agent_tools.job_next(job)
    return where.next_for(ws, name if kind == "boards" else None, name if kind == "runs" else None)
