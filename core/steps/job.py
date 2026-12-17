"""Step `job`: wait for async jobs (<=25s) or settle uncertain jobs with provider task IDs."""
from __future__ import annotations

import time

from core import jobs, scope, v2_next, where
from core.answer import Refused, answer, fault
from core.workspace import Workspace

WAIT_S = 25


def run(ws: Workspace, args: dict) -> dict:
    action = args["action"]
    top = ws.top
    scoped, account_id = scope.resolve(top, args, require_account=False)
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
    did = f"job wait: the job {job['id']} is {job['state']}" + (" after the wait" if job["state"] in jobs.OPEN else "")
    if jobs.renders(job):
        did = f"job wait: the job {job['id']} still renders: {job['provider']} has its task, and the {job['kind']} of {job['item']} is not made yet"
    return answer(did, _next(ws, job), warnings=warnings, files=[made["file"] for made in job["files"]], job=jobs.brief(job))


def settle(ws: Workspace, args: dict) -> dict:
    job = jobs.settle(ws, args["job"], args["accepted"], args["said"], args.get("usd"), args.get("task"))
    went_on = f"; it goes on with the task {args['task']}, and what it made is fetched" if job["state"] == "accepted" else ""
    return answer(f"job settle: the job {job['id']} is {job['state']}{went_on}", _next(ws, job), job=jobs.brief(job))


def _next(ws: Workspace, job: dict) -> dict:
    kind, _, name = job["scope"].partition("/")
    return where.next_for(ws, name if kind == "boards" else None, name if kind == "runs" else None)
