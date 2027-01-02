"""Step `verdict`: records human verdicts, indexes into FTS5 memory, and triggers OpenClips reflection."""
from __future__ import annotations

from core import data, files, memory, outputs, runs, scope, v2_next, where, workspace
from core.answer import Refused, answer, fault
from core.workspace import Workspace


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


def run(ws: Workspace, args: dict) -> dict:
    top = ws.top
    scoped, account_id = scope.resolve(top, args, require_account=False)
    out = record(scoped, args, top=top, account_id=account_id)
    return v2_next.adapt_answer(out, account_id=account_id)


def clips(ws: Workspace, run_id: str) -> dict:
    shown = runs.view(ws, run_id)
    current = {item["row"] for item in shown["items"] if item["job"] == "video" and item["row"]}
    return {row["id"]: row for row in shown["rows"] if row["id"] in current}


def _extract_original_post_text(ws: Workspace, run_id: str, plan: dict) -> str:
    """Collect original post copy from `out/post.json` (or `plan.post`) for edit-diff reflection."""
    parts: list[str] = []
    post_path = files.out_folder(ws, run_id) / "post.json"
    variants = None
    if post_path.is_file():
        try:
            doc = ws.read_json(post_path)
            if isinstance(doc, dict) and isinstance(doc.get("variants"), list):
                variants = doc["variants"]
        except (OSError, ValueError):
            variants = None
    if variants is None and isinstance(plan.get("post"), dict):
        variants = plan["post"].get("variants")
    for var in (variants or ()):
        if not isinstance(var, dict):
            continue
        if isinstance(var.get("text"), str) and var["text"].strip():
            parts.append(var["text"].strip())
        elif isinstance(var.get("thread"), list):
            parts.extend(str(t).strip() for t in var["thread"] if isinstance(t, str) and t.strip())
        elif isinstance(var.get("posts_and_comments"), list):
            parts.extend(
                str(p.get("text") or "").strip()
                for p in var["posts_and_comments"]
                if isinstance(p, dict) and str(p.get("text") or "").strip()
            )
    return "\n\n".join(parts)


def record(ws: Workspace, args: dict, *, top: Workspace | None = None, account_id: str | None = None) -> dict:
    run_id = args["run"]
    files.run(ws, run_id)
    with ws.lease(runs.scope(run_id)):
        state, plan = files.run(ws, run_id), files.plan(ws, run_id)
        out_records = {record["id"]: record for record in outputs.records(state, plan)}
        records = {**clips(ws, run_id), **out_records} if plan["kind"] == "video" else out_records
        if isinstance(state.get("post_bundle"), dict) and state["post_bundle"].get("id"):
            records[state["post_bundle"]["id"]] = state["post_bundle"]
        found = records.get(args["output"])
        if found is None:
            known = list(records)
            fix = f"Use one of: {', '.join(known)}." if known else "Make the output first: call `context` with this run."
            raise Refused(fault("reference", "output", "`output` is a finished file of this run", args["output"], fix, allowed=known))
        path = ws.path(runs.scope(run_id), found["file"])
        is_bundle = found.get("id") == outputs.POST_BUNDLE_ID and "combined_sha256" in found
        if is_bundle:
            now = outputs.post_bundle_checksum(ws, run_id, state, plan)
            expected_sha = found["combined_sha256"]
        else:
            now = files.sha256(path) if path.is_file() else ""
            expected_sha = found["sha256"]
        if now != expected_sha:
            raise Refused(fault("reference", "output", "a verdict is given on a finished file as it was made", found["id"],
                                f"{ws.rel(path)} is not the file that was made: its checksum is not its record's. Rebuild it "
                                "and let the person look at that file."))
        if args["seen"] != now:
            raise Refused(fault("reference", "seen", "a verdict names the checksum of the file that the person looked at, as it lies now",
                                args["seen"], f"Let the person look at {ws.rel(path)} as it is now, and give its checksum: "
                                "`context` with this run lists it.", allowed=[now] if now else []))
        errors = []
        parts = (data.format(plan["format"]) or {}).get("parts")
        for i, rating in enumerate(args.get("ratings", ())):
            if parts and rating["part"] not in parts:
                errors.append(fault("reference", f"ratings[{i}].part", "a rating names a part that the plan's format lists",
                                    rating["part"], f"Set `ratings[{i}].part` to one of: {', '.join(parts)}.", allowed=list(parts)))
            if rating["rating"] == "bad" and not rating.get("said", "").strip():
                errors.append(fault("shape", f"ratings[{i}].said", "a part that is rated bad comes with the person's words", None,
                                    f"Give in `ratings[{i}].said` what the person said is bad about `{rating['part']}`. "
                                    "Add no rating that the person did not give."))
        if errors:
            raise Refused(*errors)
        if args["status"] == "accepted":
            pre_report = runs.view(ws, run_id).get("report")
            if pre_report and pre_report.get("holds") and pre_report.get("status") == "fail":
                failed_rows = [
                    r for r in (pre_report.get("failed") or ())
                    if r.get("output") in (found["id"], None, "")
                ] or list(pre_report.get("failed") or ())
                summary = "; ".join(
                    f"`{r.get('check')}` on {r.get('output')}: got {r.get('got')} (limit: {r.get('limit')})"
                    for r in failed_rows[:4]
                )
                first_fix = failed_rows[0].get("fix") if failed_rows else "Rebuild and re-verify before accepting."
                raise Refused(fault(
                    "verify",
                    "status",
                    "an `accepted` verdict cannot be recorded over a failed `render` verify report",
                    summary or "failed verify",
                    f"{first_fix} Fix the failing check(s), rebuild and re-verify before accepting — "
                    "or record `status: rejected` to log feedback into Memory.",
                ))
        edited_text = str(args.get("edited_text") or "").strip()
        original_text = _extract_original_post_text(ws, run_id, plan) if edited_text else ""
        edit_signals = memory.extract_edit_diff_signals(original_text, edited_text) if (original_text and edited_text) else []
        verdict = {"output": found["id"], "file": found["file"], "seen": now, "status": args["status"], "said": args["said"],
                   "ratings": list(args.get("ratings", ())), "how": "told",
                   **({"edited_text": edited_text} if edited_text else {}),
                   **({"edit_signals": edit_signals} if edit_signals else {}),
                   **({"judge": args["judge"]} if args.get("judge") else {}), "by": ws.who()["user"], "at": workspace.now()}
        held = files.verdicts(ws, run_id)
        written = files.save_verdicts(ws, run_id, {**held, "verdicts": held["verdicts"] + [verdict]})
    shown = runs.view(ws, run_id)
    report = shown["report"]
    warnings = [] if report and report["holds"] and report["status"] == "ready" else [
        "This file has no report of `render` verify that holds and is ready: the verdict is kept, and a measured row may still fail it."]

    step = where.run_next(ws, shown)
    extra: dict = {}
    if account_id and top is not None:
        memory.index_verdict(
            top,
            account_id,
            run_id=run_id,
            output_id=found["id"],
            output_format=plan["format"],
            status=args["status"],
            said=args["said"],
            ratings=verdict["ratings"],
            board_id=plan.get("board", ""),
            at=verdict["at"],
        )
        if not memory.has_run_index(top, account_id, run_id):
            style_name = ""
            if isinstance(plan.get("board"), str) and plan["board"]:
                style_name = _resolve_board_style(ws, plan["board"])
            memory.index_run(
                top,
                account_id,
                run_id=run_id,
                output_format=plan["format"],
                status=args["status"],
                summary=memory.summarize_plan_for_index(plan, args["status"], style=style_name),
                board_id=plan.get("board", ""),
                at=verdict["at"],
            )
        reflection = memory.propose_reflection(
            top,
            account_id,
            verdict=verdict,
            board_id=plan.get("board"),
            original_text=original_text,
            edited_text=edited_text,
        )
        extra["reflection"] = reflection
        if args.get("auto_reflect", True) and (reflection.get("tier1_memory") or reflection.get("tier2_patches")):
            if reflection.get("next_nudge"):
                step = reflection["next_nudge"]

    return answer(f"verdict: the person {args['status']} {found['id']}", step, warnings=warnings,
                  files=[ws.rel(written)], verdict=verdict, waits=shown["waits"], run=shown["run"], steps=runs.steps(shown),
                  **extra)
