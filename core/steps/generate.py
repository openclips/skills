"""Step `generate`: runs approved paid media generation via the one Money Gate with Account budget controls."""
from __future__ import annotations

import math

from core import files, jobs, keep, plans, routing, runs, scope, v2_next, where, workspace
from core.answer import Refused, answer, fault
from core.workspace import Workspace


def run(ws: Workspace, args: dict) -> dict:
    top = ws.top
    scoped, account_id = scope.resolve(top, args, require_account=False)
    gen_args = {k: args[k] for k in ("run", "approve", "pick") if k in args}
    out = start(scoped, gen_args, account_id=account_id)
    return v2_next.adapt_answer(out, account_id=account_id)


def start(ws: Workspace, args: dict, *, account_id: str | None = None) -> dict:
    """Make what a run's plan still lacks, respecting Money Gate, Account ceiling, and optional micro-threshold."""
    run_id, approve, pick = args["run"], args.get("approve"), args.get("pick")
    files.run(ws, run_id)
    with ws.lease(runs.scope(run_id)):
        run, plan = files.run(ws, run_id), files.plan(ws, run_id)
        new = runs.record(ws, run)
        written = [ws.rel(files.manifest_file(ws, run_id))] if new else []
        checked = plans.check(ws, plan)
        if checked["errors"]:
            shown = runs.view(ws, run_id)
            return answer("generate: nothing spent; the plan does not pass its check as things are now",
                          where.run_next(ws, shown), errors=checked["errors"], files=written, **where.shown_run(shown))
        reused_rows = runs.materialize_reused(ws, run_id, checked)
        if reused_rows:
            written.append(ws.rel(files.manifest_file(ws, run_id)))
            new = [*new, *reused_rows]
        derived_rows = runs.materialize_derived(ws, run_id, run, checked)
        if derived_rows:
            written.append(ws.rel(files.manifest_file(ws, run_id)))
            new = [*new, *derived_rows]
        if pick:
            now = runs.stand(ws, run, plan, checked)
            run = {**run, "picks": {**(run.get("picks") or {}), pick["item"]: _pick(ws, run_id, plan, now, pick)}}
            written.append(ws.rel(files.save_run(ws, run)))
            derived_after_pick = runs.materialize_derived(ws, run_id, run, checked)
            if derived_after_pick:
                written.append(ws.rel(files.manifest_file(ws, run_id)))
                new = [*new, *derived_after_pick]
        # A later wave's yes names the estimate of the last answer, which asked nobody for a price. This call asks:
        # what it finds is what is paid, and it can be another estimate.
        last_shown = runs.stand(ws, run, plan, checked)["estimate"]["digest"] if approve and run.get("approval") else None
        now = runs.stand(ws, run, plan, checked, jobs.Asking())
        estimate, sends, ready = now["estimate"], now["sends"], now["ready"]
        # Stored plans can predate routing checks. Stop before any automatic or explicit approval.
        if errors := routing.shadowed_takes(plan, {s["ask"]["item"] for s in sends}):
            raise Refused(*errors)
        # Never let a smaller dispatch wave hide a failed slot from either automatic approval path.
        retry = any(send["slot"]["no"] is not None for send in sends)
        jobs.keep_at_most(ws, runs.scope(run_id), runs.rest_approved(ws, run, estimate))
        if run["estimate"] != estimate:
            run = {**run, "estimate": estimate}
            written.append(ws.rel(files.save_run(ws, run)))
        started, warnings, auto_warn = [], [], []
        if ready:
            ready_items = {send["ask"]["item"] for send in ready}
            key_errs = plans.provider_key_errors([p for p in checked["paid"] if p["item"] in ready_items])
            if key_errs:
                shown = runs.view(ws, run_id)
                return answer(
                    "generate: nothing spent; required provider credentials are not configured",
                    where.run_next(ws, shown),
                    errors=key_errs,
                    files=written,
                    **where.shown_run(shown),
                )
        # Carry forward an earlier wave's approval (explicit `ceiling_usd`, which covers picks and
        # edits too, or unchanged-plan wave
        # approval re-submitted by the agent when a prior wave's digest shifted after voice/image
        # finished) without asking for a second yes. A bare `generate(run=...)` with `approve=None`
        # only auto-starts under an explicit `ceiling_usd` (never silently under a normal single yes,
        # so bare collect calls record Wave 1 and hand `next: generate` back to the agent cleanly).
        pending_pick = any(
            it.get("state") == "made" and it.get("row") is None and it.get("current")
            for it in now["items"]
        )
        saved_app = run.get("approval") if isinstance(run.get("approval"), dict) else None
        allow_auto_without_approve = bool(saved_app and saved_app.get("explicit_ceiling"))
        if (
            ready
            and not retry
            and not checked.get("pending")
            and not (pending_pick and approve is None)
            and (approve is not None or allow_auto_without_approve)
            and (approve is None or approve.get("estimate") != estimate["digest"])
        ):
            carried, carry_warn = runs.carried_approval(
                ws, run, estimate, ready, submitted_approve=approve, shown=last_shown,
            )
            if carried is not None:
                approve = carried
                if carry_warn:
                    warnings.append(carry_warn)
        if ready and account_id and not checked.get("pending") and (approve is not None or not retry):
            approve, auto_warn = scope.auto_approve(ws.top, account_id, estimate, approve, film=keep.told(ws, plan, estimate["rows"]), scope=runs.scope(run_id))
            warnings += auto_warn
        if ready and approve and checked.get("pending"):
            pending = checked["pending"]
            raise Refused(fault("missing", "board", "a yes pays only for a plan whose board's style a person approved",
                                pending["board"], f"Round {pending['round']} of the style waits for the person's decision. Ask "
                                "them as the run's `next` says: one answer approves the style and says yes to this estimate."))
        if ready and approve and approve["estimate"] == estimate["digest"]:
            before_run, by_item = dict(run), {paid["item"]: paid for paid in checked["paid"]}
            for send in ready:
                paid, slot = by_item[send["ask"]["item"]], send["slot"]
                left = slot["left"]
                send["ask"]["id"] = left["job"] if left else jobs.mint()
                letter = send["ask"]["letter"]
                used = now["state"][paid["item"]]["rows"]
                take = {"id": runs.take_id(paid["item"], slot["round"], letter), "item": paid["item"],
                        "round": slot["round"], "letter": letter, "job": send["ask"]["id"],
                        "from": runs.made_from(checked, paid, used)}
                run = {**run, "takes": [t for t in run["takes"] if t["id"] != take["id"]] + [take]}
                if left:
                    warnings.append(f"{take['id']} was left over by a call that was cut off before its job's record was saved. "
                                    f"Nothing was sent for it then: this yes starts it now, once, as the job {take['job']}.")
            # Never silently expand approval scope beyond what was actually shown in `to_pay_usd`.
            # Full-plan multi-wave coverage across dependent/pick waves requires an explicit `ceiling_usd`.
            paid_before = runs.spent(jobs.records(ws, runs.scope(run_id)))
            approved_budget = round(paid_before + float(estimate["to_pay_usd"]), 4)
            named = approve.get("ceiling_usd")
            names_ceiling = (isinstance(named, (int, float)) and not isinstance(named, bool) and math.isfinite(float(named))
                             and float(named) >= float(estimate["to_pay_usd"]))
            prev_app = saved_app or {}
            before = prev_app.get("ceiling_usd")
            stands = prev_app.get("explicit_ceiling") is True and isinstance(before, (int, float)) and float(before) >= approved_budget
            if names_ceiling and not auto_warn:   # the person's newest word, also when it is lower than the last one
                save_ceil, explicit_flag = float(named), True
            elif stands:   # a yes that names no ceiling, or the Account's own threshold, leaves theirs as it was
                save_ceil, explicit_flag = float(before), True
            elif names_ceiling:
                save_ceil, explicit_flag = float(named), True
            else:
                save_ceil, explicit_flag = approved_budget, False
            how = approve.get("how", "told")
            if how == "told" and (most := jobs.most_said(approve["said"], estimate)) is not None:   # a sum in their words holds for every wave together
                other = paid_before - jobs.under_words(jobs.records(ws, runs.scope(run_id)), approve["said"])
                save_ceil = min(save_ceil, round(other + most, 4))
            covered = runs.standing_yes(ws, run, estimate)[0] is not None
            at, chain = workspace.now(), list(prev_app.get("chain") or ())
            if not chain or chain[-1]["estimate"] != estimate["digest"]:
                chain.append({"estimate": estimate["digest"], "plan": checked["digest"], "projected_usd": approved_budget,
                              "carried": covered and approve["said"] == prev_app.get("said"), "at": at})
            run = {
                **run,
                "approval": {
                    "plan": checked["digest"],
                    "board": checked["seen"],
                    "estimate": estimate["digest"],
                    "explicit_ceiling": explicit_flag,
                    "how": how,
                    "picks": dict(run.get("picks") or {}),
                    "ceiling_usd": save_ceil,
                    "lets_out": runs.lets_out(estimate, prev_app.get("lets_out")),
                    "chain": chain,
                    "said": str(approve["said"]),
                    "by": ws.who()["user"],
                    "at": at,
                },
            }
            files.save_run(ws, run)
            try:
                # A person's own ceiling approves the later waves too, so the budget of the Account keeps room for them.
                whole = max(estimate["to_pay_usd"], min(save_ceil - paid_before, runs.to_start(estimate)) if names_ceiling and not auto_warn else 0.0)
                started = jobs.pay(ws, runs.scope(run_id), {"digest": estimate["digest"], "total_usd": estimate["to_pay_usd"], "whole_usd": whole, "rows": estimate["rows"]},
                                   ready, approve)
            except Refused:
                files.save_run(ws, before_run)
                raise
            written.append(ws.rel(files.run_file(ws, run_id)))
    shown = runs.view(ws, run_id)
    more = {**where.shown_run(shown), "recorded": [row["id"] for row in new], "started": [jobs.brief(job) for job in started]}
    step, written = where.run_next(ws, shown), list(dict.fromkeys(written))
    deferred = now["deferred"]
    waits = ""
    if deferred:
        more["deferred"] = deferred
        waits = " ".join(
            f"{info['waiting']} queued for {model} (limit {info['limit']} concurrent per Run)."
            for model, info in deferred.items()
        )
        if step.get("who") == "agent" and step.get("tool") == "job_wait":
            step = {**step, "why": f"{step['why']} {waits} Wait for active jobs, then resume generation "
                    "with the same approval if the Estimate is unchanged."}
    picked = f"; recorded the pick of {pick['row']} for {pick['item']}" if pick else ""
    if started:
        ids = ", ".join(job["id"] for job in started)
        ordered = sum(bool(send["waits"]) for send in sends)
        later = f"; {ordered} more wait for the earlier kinds of job" if ordered else ""
        return answer(f"generate: started the job{'' if len(started) == 1 else 's'} {ids}{later}{picked}"
                      + (f". {waits}" if waits else ""), step,
                      warnings=warnings, files=written, **more)
    prompts = {send["ask"]["item"]: send["ask"]["job"]["prompt"] for send in sends}
    if sends and not ready and (not approve or approve["estimate"] == estimate["digest"]):
        if waits:
            return answer(f"generate: nothing spent{picked}. {waits}", step, files=written, **more, prompts=prompts)
        return answer(f"generate: nothing spent{picked}; what is left to pay waits for the earlier kinds of job to be made",
                      step, files=written, **more, prompts=prompts)
    if not sends:
        by_id = {job["id"]: job for job in jobs.records(ws, runs.scope(run_id))}
        yes = [take["job"] for take in run["takes"] if approve and take["job"] in by_id
               and by_id[take["job"]]["approval"]["estimate"] == approve["estimate"]]
        did = f"generate: this yes already started {', '.join(yes)}; nothing new was sent" if yes else \
            "generate: nothing to pay" + (f"; wrote {len(new)} row(s) of the manifest" if new else "")
        return answer(did + picked, step, files=written, **more)
    left = [*auto_warn, *([runs.left_over(shown["left"])] if shown["left"] else [])]
    if approve:
        return answer(f"generate: nothing spent{picked}; the yes names another estimate", step, warnings=left, files=written,
                      errors=[jobs.wrong_yes(approve["estimate"], estimate["digest"])], **more, prompts=prompts)
    if step.get("who") == "agent" and step.get("tool") == "generate_start" and isinstance((step.get("args") or {}).get("approve"), dict):
        return answer(f"generate: nothing spent yet{picked}; prior approval already covers the next wave", step, warnings=left, files=written, **more, prompts=prompts)
    return answer(f"generate: nothing spent{picked}; a yes is needed", step, warnings=left, files=written, **more, prompts=prompts)


def _pick(ws: Workspace, run_id: str, plan: dict, now: dict, pick: dict) -> dict:
    asks = [item["id"] for item in plan["items"] if item.get("pick")]
    if pick["item"] not in asks:
        raise Refused(fault("reference", "pick.item", "a pick names an item of the plan that asks for one (`pick: true`)", pick["item"],
                            f"Name one of: {', '.join(asks)}." if asks else "Add `pick: true` to the image item in the plan first.",
                            allowed=asks))
    shown = next(item for item in now["items"] if item["id"] == pick["item"])
    chosen_row = pick["row"]
    # accept both short take name (`r1-b`) and full row id (`<item>-r1-b`)
    if chosen_row not in shown["current"]:
        prefixed = f"{pick['item']}-{chosen_row}"
        if prefixed in shown["current"]:
            chosen_row = prefixed
    if chosen_row not in shown["current"]:
        fix = f"Pick one of: {', '.join(shown['current'])}." if shown["current"] else \
            f"Make the takes of {pick['item']} first: `generate` with the yes, then `job` (`action: wait`)."
        raise Refused(fault("reference", "pick.row", f"a pick names a made take of {pick['item']} as the plan holds it now",
                            pick["row"], fix, allowed=shown["current"]))
    row = next(row for row in files.manifest(ws, run_id)["rows"] if row["id"] == chosen_row)
    return {"row": row["id"], "sha256": row["sha256"], "said": pick["said"], "how": "told", "by": ws.who()["user"],
            "at": workspace.now()}
