"""Step `render`: builds static/edited outputs and runs measured verification in one clean verb."""
from __future__ import annotations

import time

from core import data, files, jobs, keep, memory, render_ops, runs, scope, shape, v2_next
from core.answer import Refused, fault, person
from core.workspace import Workspace

_APPROVE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["estimate", "said"],
    "properties": {
        "estimate": {"type": "string", "minLength": 1},
        "said": {"type": "string", "minLength": 1},
        "ceiling_usd": {"type": "number", "minimum": 0},
    },
}


def _resolve_board_style(ws: Workspace, board_id: str) -> str:
    """Resolve a board's real Style Pack slug from lineage.json -> style.md -> board.json."""
    try:
        board_doc = files.board(ws, board_id)
        style_path = files.style_file(ws, board_id)
        lineage_path = style_path.parent / "lineage.json"
        if lineage_path.is_file():
            lin = ws.read_json(lineage_path)
            derived = lin.get("derived_from") if isinstance(lin, dict) else None
            if isinstance(derived, dict) and isinstance(derived.get("pack"), str) and derived["pack"].strip():
                return derived["pack"].strip()
            if isinstance(derived, str) and derived.strip():
                return derived.split("@", 1)[0].strip()
        if style_path.is_file():
            try:
                s_head = data.parse(style_path)
            except Exception:
                s_head = {}
            derived = s_head.get("derived_from") if isinstance(s_head, dict) else None
            if isinstance(derived, dict) and isinstance(derived.get("pack"), str) and derived["pack"].strip():
                return derived["pack"].strip()
            if isinstance(derived, str) and derived.strip():
                return derived.split("@", 1)[0].strip()
        raw_derived = board_doc.get("derived_from")
        if isinstance(raw_derived, dict) and isinstance(raw_derived.get("pack"), str) and raw_derived["pack"].strip():
            return raw_derived["pack"].strip()
        if isinstance(raw_derived, str) and raw_derived.strip():
            return raw_derived.split("@", 1)[0].strip()
        return str(board_doc.get("style") or "").strip()
    except (Refused, OSError, ValueError):
        return ""


def _index_finished_run(top: Workspace, scoped: Workspace, account_id: str | None, run_id: str, status: str) -> None:
    """Index a finished render run into the Account's FTS5 episodic store."""
    if not account_id:
        return
    try:
        plan = files.plan(scoped, run_id)
    except (Refused, OSError, ValueError):
        return
    style_name = ""
    if isinstance(plan.get("board"), str) and plan["board"]:
        style_name = _resolve_board_style(scoped, plan["board"])
    memory.index_run(
        top,
        account_id,
        run_id=run_id,
        output_format=str(plan.get("format") or ""),
        status=status,
        summary=memory.summarize_plan_for_index(plan, status, style=style_name),
        board_id=str(plan.get("board") or ""),
        upsert=True,
    )


def _resolve_critic_approval(
    top: Workspace,
    scoped: Workspace,
    account_id: str | None,
    run_id: str,
    critic_est: dict,
    approve: dict | None,
) -> tuple[bool, list[str]]:
    """Enforce Money Gate governance for paid `render` (`critic: true`).

    Approves when:
    1. Estimated cost is `$0.00` (nothing to pay), OR
    2. Explicit `approve` matches `critic_est["digest"]` (while enforcing Account `budget_ceiling`), OR
    3. Account `auto_approve_under` covers `critic_est["to_pay_usd"]`, OR
    4. Active Run's prior `approval.ceiling_usd` (on the unchanged plan) has enough headroom.
    Otherwise returns `(False, [])` without spending.
    """
    cost = float(critic_est.get("to_pay_usd") or 0.0)
    if approve is not None:
        if (bad := shape.faults(approve, _APPROVE_SCHEMA, what="approve")):
            raise Refused(*bad)
    if cost <= 0.0:
        return True, []

    eff_approve, auto_warns = scope.auto_approve(top, account_id, critic_est, approve)
    if eff_approve is not None:
        given_digest = eff_approve.get("estimate")
        if given_digest != critic_est.get("digest"):
            raise Refused(fault(
                "approval",
                "approve.estimate",
                "approval names the current paid critic estimate digest",
                given_digest,
                f"Ask the person to approve the current critic estimate `{critic_est['digest']}` ({jobs.dollars(cost)}), "
                "or omit `approve` to receive the free estimate.",
            ))
        if "how" not in eff_approve:
            jobs.check_approval_said(eff_approve.get("said"), critic_est)
        raw_ceil = eff_approve.get("ceiling_usd")
        if raw_ceil is not None and float(raw_ceil) < cost - 1e-9:
            raise Refused(fault(
                "approval",
                "approve.ceiling_usd",
                "the ceiling of a yes must cover the paid critic estimate",
                float(raw_ceil),
                f"Raise `approve.ceiling_usd` to at least {jobs.dollars(cost)}.",
            ))
        return True, auto_warns

    # Carry over active Run `approval.ceiling_usd` ONLY when the person explicitly authorized a ceiling
    # (`explicit_ceiling: true`) on this unchanged plan and remaining headroom covers critic cost.
    try:
        state = files.run(scoped, run_id)
        plan = files.plan(scoped, run_id)
    except Exception:
        return False, []
    run_approval = state.get("approval")
    if (
        isinstance(run_approval, dict)
        and run_approval.get("explicit_ceiling") is True
        and run_approval.get("plan") == files.digest(plan)
    ):
        ceiling = float(run_approval.get("ceiling_usd") or 0.0)
        if ceiling > 0.0:
            money = jobs.money(jobs.records(scoped, runs.scope(run_id)))
            spent = float(money.get("spent_usd") or 0.0) + float(money.get("held_usd") or 0.0)
            try:
                prev_report = files.report(scoped, run_id)
                if isinstance(prev_report, dict):
                    spent += float(prev_report.get("usd") or 0.0)
            except Exception:
                pass
            if round(spent + cost, 4) <= round(ceiling, 4):
                return True, [
                    f"Paid AI Critic ({jobs.dollars(cost)}) covered by active run approval ceiling ({jobs.dollars(ceiling)})."
                ]
    return False, []


def _verify_paid(scoped: Workspace, run_args: dict, critic_est: dict) -> dict:
    """Verify with the paid Critic. No job makes this payment, so it is written down for the budget of the Account beside them."""
    held = jobs.hold_beside(scoped, f"critic: {run_args['run']}", float(critic_est.get("to_pay_usd") or 0.0), str(critic_est.get("digest") or ""))
    try:
        out = render_ops.verify(scoped, run_args)
    except Refused:   # it changed nothing
        jobs.settle_beside(scoped, held, 0.0)
        raise
    except Exception:   # it broke off, and a look may have been sent before that
        jobs.settle_beside(scoped, held, None)
        raise
    lost = {tuple(one) for one in out.pop("critic_lost", ())}   # a look whose answer never came may be billed all the same
    may_cost = sum(float(row["usd"]) for row in critic_est.get("rows") or () if (row.get("output"), row.get("mode")) in lost)
    one = jobs.settle_beside(scoped, held, float(out.get("usd") or 0.0), may_cost)
    return {**out, "warnings": [*(out.get("warnings") or []), jobs.unsure_beside(one)]} if lost and one else out


def _host_review(scoped: Workspace, run_args: dict) -> dict:
    """The check that the calling agent does itself when no key of a reading model is set: the
    files and the checklist of each finished static, at $0.00. Empty for a film, whose strips and
    contact sheets `verify` already lists, and whenever the brief cannot be built."""
    try:
        review = render_ops.host_static_review(scoped, run_args)
    except Exception:   # the measured verification already answered; this is an aid, never a fault
        review = None
    return {"host_review": review} if review else {}


def _critic_gate_next(args: dict, critic_est: dict) -> dict:
    """Build the `who: person` Money Gate approval step for paid `render` (`critic: true`)."""
    cost_str = jobs.dollars(float(critic_est.get("to_pay_usd") or 0.0))
    modes = ", ".join(critic_est.get("modes") or ("critic",))
    n_outs = len({r.get("output") for r in (critic_est.get("rows") or ()) if isinstance(r, dict)})
    n_files = len(critic_est.get("leaves") or ())
    provider = critic_est.get("provider") or "external model"
    model = critic_est.get("model") or "critic model"
    ask = (
        f"Paid AI Critic check ({modes}) on {n_outs} output(s) via `{model}` is estimated at up to {cost_str} "
        f"and sends {n_files} file(s) to `{provider}`. Approve estimate `{critic_est['digest']}`?"
    )
    retry_args = {
        k: v
        for k, v in args.items()
        if k not in ("approve",) and v is not None
    }
    retry_args["action"] = "verify"
    retry_args["critic"] = True
    retry_args["approve"] = {"estimate": critic_est["digest"]}
    return person(ask, tool="render", args=retry_args, fill=["approve.said"])


def _workspace_outputs(scoped: Workspace, run_id: str, result: dict) -> list[str]:
    """Present Run media from the Workspace root without exposing a host's storage path."""
    if not result.get("ok") or result.get("drawing"):
        return []
    prefix = runs.scope(run_id) + "/"
    candidates = result.get("snapshots") or result.get("preview_files")
    if not candidates:
        # A repeated build writes nothing. Verification can write just its report.
        # In both cases existing outputs are still available to the person.
        paths = [row.get("file") for row in result.get("look", ()) if isinstance(row, dict)]
        paths += [row.get("file") for row in result.get("outputs", ()) if row.get("state") == "built"]
        paths += result.get("files", ())
        candidates = [p for p in paths if isinstance(p, str) and p.startswith(prefix + "out/")]
    display = []
    for path in dict.fromkeys(candidates):
        if not isinstance(path, str) or not path.startswith(prefix):
            continue
        try:
            display.append(scoped.top.rel(scoped.path(path)))
        except ValueError:
            continue
    return display


CALL_S = 27.0   # how long a call may take in all, with a build that it waited for (`render_ops.CALL_S`)


def _saved(ws: Workspace, run_id: str, out: dict, started: float) -> dict:
    """The answer of a film that holds its measured rows, with its place in the Library (`core/keep.py`)."""
    if not out.get("ok") or out.get("status") != "ready":
        return out
    try:
        rows = keep.save(ws, run_id, wait_s=max(0.0, min(keep.WAIT_S, CALL_S - (time.monotonic() - started))))
    except Exception as no:   # the film is finished whatever happens to its copy, and the person hears of it
        why = "another call holds the run" if isinstance(no, Refused) else type(no).__name__
        return {**out, "warnings": [*(out.get("warnings") or []), f"The film is finished and on this computer, and was not saved to the "
                                    f"Library now ({why}). `render` (`action: save`) does it."]}
    words, warnings = keep.said(rows)
    return {**out, **({"library": rows} if rows else {}), **({"did": f"{out['did']}; {words}"} if words else {}),
            "warnings": [*(out.get("warnings") or []), *warnings]}


def run(ws: Workspace, args: dict) -> dict:
    started = time.monotonic()
    action = args.get("action", "both")
    top = ws.top
    scoped, account_id = scope.resolve(top, args, require_account=False)
    want_critic = bool(args.get("critic"))
    run_args = {
        "run": args["run"],
        **({"engine": args["engine"]} if args.get("engine") else {}),
        **({"critic": want_critic} if "critic" in args else {}),
        **({"critic_modes": list(args["critic_modes"])} if args.get("critic_modes") else {}),
        **({"inspect": args["inspect"]} if args.get("inspect") is not None else {}),
    }
    build_args = {**run_args, "action": action}

    def respond(result: dict, **extra) -> dict:
        paths = _workspace_outputs(scoped, args["run"], result)
        if paths:
            extra["workspace_outputs"] = paths
        return v2_next.adapt_answer(result, account_id=account_id, **extra)

    if action == "snapshot":
        out = render_ops.snapshot(scoped, run_args)
        return respond(out)

    if action == "build":
        out = render_ops.build(scoped, build_args)
        if out.get("ok") and not out.get("drawing") and not out.get("preview"):
            _index_finished_run(top, scoped, account_id, args["run"], str(out.get("status") or "built"))
        return respond(out)

    if action == "verify":
        critic_extra: dict = {}
        gate_warnings: list[str] = []
        if want_critic:
            critic_est = render_ops.estimate_critic(scoped, run_args)
            critic_extra["critic_estimate"] = critic_est
            c_prov = str(critic_est.get("provider") or "").strip()
            c_miss = data.provider_missing_keys(c_prov) if (c_prov and float(critic_est.get("to_pay_usd") or 0.0) > 0.0) else []
            if c_miss:
                out = render_ops.verify(scoped, {**run_args, "critic": False})
                if out.get("ok"):
                    _index_finished_run(top, scoped, account_id, args["run"], str(out.get("status") or "ready"))
                miss_warn = (
                    f"Paid AI Critic skipped because `{c_prov}` credentials ({', '.join(c_miss)}) are not configured: $0.00 spent. "
                    "Free measured verification + cut strips completed above."
                )
                out = {**out, "warnings": list(dict.fromkeys([*(out.get("warnings") or []), miss_warn]))}
                return respond(_saved(scoped, args["run"], out, started), critic_skipped_missing_key=True, **_host_review(scoped, run_args), **critic_extra)
            approved, gate_warnings = _resolve_critic_approval(
                top, scoped, account_id, args["run"], critic_est, args.get("approve")
            )
            if not approved:
                out = render_ops.verify(scoped, {**run_args, "critic": False})
                if out.get("ok"):
                    _index_finished_run(top, scoped, account_id, args["run"], str(out.get("status") or "ready"))
                gate_warn = (
                    f"Paid AI Critic paused by Money Gate (estimated up to {jobs.dollars(critic_est['to_pay_usd'])}, "
                    f"digest `{critic_est['digest']}`): $0.00 spent. Free measured verification completed above."
                )
                out = {
                    **out,
                    "did": f"{out['did']}; paid AI Critic awaits approval ({jobs.dollars(critic_est['to_pay_usd'])})",
                    "warnings": list(dict.fromkeys([*(out.get("warnings") or []), gate_warn])),
                    "next": _critic_gate_next(args, critic_est),
                }
                return respond(_saved(scoped, args["run"], out, started), critic_gated=True, **critic_extra)
        out = _verify_paid(scoped, run_args, critic_est) if want_critic else render_ops.verify(scoped, run_args)
        if gate_warnings:
            out = {**out, "warnings": list(dict.fromkeys([*gate_warnings, *(out.get("warnings") or [])]))}
        if out.get("ok"):
            _index_finished_run(top, scoped, account_id, args["run"], str(out.get("status") or "ready"))
        return respond(_saved(scoped, args["run"], out, started), **critic_extra)

    if action == "save":
        out = render_ops.save(scoped, args["run"])
        return respond(out)

    if action == "export":
        return respond(render_ops.export(scoped, args["run"]))

    if action == "both":
        built = render_ops.build(scoped, build_args)
        if not built.get("ok") or built.get("drawing") or built.get("preview"):
            return respond(built)
        critic_extra = {}
        gate_warnings = []
        critic_gated = False
        host_review_after = False
        verify_args = run_args
        if want_critic:
            critic_est = render_ops.estimate_critic(scoped, run_args)
            critic_extra["critic_estimate"] = critic_est
            c_prov = str(critic_est.get("provider") or "").strip()
            c_miss = data.provider_missing_keys(c_prov) if (c_prov and float(critic_est.get("to_pay_usd") or 0.0) > 0.0) else []
            if c_miss:
                verify_args = {**run_args, "critic": False}
                gate_warnings = [
                    f"Paid AI Critic skipped because `{c_prov}` credentials ({', '.join(c_miss)}) are not configured: $0.00 spent. "
                    "Free build & measured verification completed."
                ]
                critic_extra["critic_skipped_missing_key"] = True
                host_review_after = True
            else:
                approved, gate_warnings = _resolve_critic_approval(
                    top, scoped, account_id, args["run"], critic_est, args.get("approve")
                )
                if not approved:
                    critic_gated = True
                    verify_args = {**run_args, "critic": False}
                    gate_warnings = [
                        f"Paid AI Critic paused by Money Gate (estimated up to {jobs.dollars(critic_est['to_pay_usd'])}, "
                        f"digest `{critic_est['digest']}`): $0.00 spent. Free build & measured verification completed."
                    ]
        verified = _verify_paid(scoped, verify_args, critic_est) if verify_args.get("critic") else render_ops.verify(scoped, verify_args)
        if host_review_after:
            critic_extra.update(_host_review(scoped, run_args))
        if verified.get("ok"):
            _index_finished_run(top, scoped, account_id, args["run"], str(verified.get("status") or "built"))
        merged_files = list(dict.fromkeys([*(built.get("files") or []), *(verified.get("files") or [])]))
        merged_warnings = list(dict.fromkeys([*(built.get("warnings") or []), *gate_warnings, *(verified.get("warnings") or [])]))
        verified = {**verified, "files": merged_files, "warnings": merged_warnings}
        if critic_gated:
            verified = {
                **verified,
                "did": f"{verified['did']}; paid AI Critic awaits approval ({jobs.dollars(critic_extra['critic_estimate']['to_pay_usd'])})",
                "next": _critic_gate_next(args, critic_extra["critic_estimate"]),
            }
            critic_extra["critic_gated"] = True
        extra = {
            k: built[k]
            for k in ("timeline", "episode", "chapters_txt", "chapters_rendered", "chapters_cached", "video_outputs", "previous")
            if k in built
        }
        return respond(
            _saved(scoped, args["run"], verified, started), built=built.get("built", []), engine=built.get("engine"), **critic_extra, **extra
        )

    raise Refused(fault("shape", "action", "unknown render action", action, "Use one of: build, verify, both, snapshot, save, export."))
