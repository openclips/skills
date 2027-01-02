"""Step `plan`: progressive-disclosure format guide (enriched with Account Memory/Playbook/Verdicts) and plan check."""
from __future__ import annotations

import yaml

from core import accounts, catalog, changes, data, files, films, guide, hooks, jobs, memory, perf, photos, plans, research, routing, runs, scope, timeline, v2_next, variants as variants_mod, voices, where, workspace
from core.answer import Refused, agent, answer, fault, nobody
from core.workspace import Workspace


def run(ws: Workspace, args: dict) -> dict:
    action = args["action"]
    top = ws.top
    scoped, account_id = scope.resolve(top, args, require_account=False)

    if action == "route":
        draft = args.get("plan") or {}
        board_id = args.get("board") or draft.get("board")
        code_board = False
        manner = {}
        if board_id:
            if not isinstance(board_id, str):
                raise Refused(fault("shape", "board", "A Board id is a string.", None, "Use the id returned by style."))
            selected = files.board(scoped, board_id)
            manner = plans._board_manner(scoped, selected)
            code_board = plans.board_production_grammar(scoped, selected, manner) == "code_animation"
        acct = accounts.get(top, account_id) if account_id else {}
        route = routing.route(draft, board_id, code_board=code_board, on_camera=acct.get("presenter_mode") not in routing.NOBODY_SPEAKS)
        if manner.get("script") and route["mode"] != "animation":
            seconds = draft.get("seconds") if route["mode"] == "local" else draft.get("seconds", 30)
            route["script_targets"] = hooks.script_targets(manner, seconds)
            if route["plan"] and route["mode"] != "local":
                route["plan"]["brief"] = {**route["plan"]["brief"], "script_duration_s": seconds}
        if route["mode"] == "animation" and not route["needs"]:
            step = nobody(route["why"])
        elif route["mode"] == routing.FOOTAGE:
            step = agent("plan", route["why"], args={"action": "check", "dry_run": True}, fill=["plan"])
        elif route["plan"]:
            step = agent("plan", "Check this editable draft before starting a Run.",
                         args={"action": "check", "dry_run": True, "plan": route["plan"]})
        else:
            step = agent("plan", route["why"] + " Supply " + ", ".join(route["needs"]) + ".",
                         args={"action": "route", **({"board": board_id} if board_id else {})}, fill=["plan"])
        return v2_next.adapt_answer(answer("plan route: no Run, upload or spend", step, **route), account_id=account_id)

    if action == "guide":
        topic = args.get("topic", "start")
        # A measured video Board already suggests a Format in its next step. Use the
        # same default if the client sends just the Board, including on later pages.
        if topic == "format" and "format" not in args and account_id and args.get("board"):
            files.board(scoped, args["board"])
            if catalog.measured_reference(scoped, args["board"]):
                if fmt := (data.registry().get("short_video_routes") or {}).get("format"):
                    args = {**args, "format": fmt}
        g_args = {"topic": topic}
        if args.get("format"):
            g_args["format"] = args["format"]
        if args.get("board"):
            g_args["board"] = args["board"]
        if args.get("part") is not None:
            g_args["part"] = args["part"]
        prefix_blocks: list[str] = []
        suffix_blocks: list[str] = []
        # Enrich format guide BEFORE pagination so every part stays strictly <= guide.LIMIT (20,000 chars)
        if topic == "format":
            if account_id:
                acc_prefix, acc_suffix = _account_context_blocks(top, account_id, args.get("board"), args.get("format"))
                if acc_prefix:
                    prefix_blocks.append(acc_prefix)
                if acc_suffix:
                    suffix_blocks.append(acc_suffix)
            dir_prefix = _video_direction_block(args.get("format"))
            if dir_prefix:
                prefix_blocks.append(dir_prefix)
        out = guide.guide(
            scoped,
            g_args,
            prefix="\n\n".join(prefix_blocks),
            suffix="\n\n".join(suffix_blocks),
        )
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "check":
        if "plan" not in args:
            raise Refused(fault("shape", "plan", "`plan` check requires `plan`", None, "Pass the full plan object in `plan`."))
        out = check(
            scoped,
            {
                "plan": args["plan"],
                **({"run": args["run"]} if args.get("run") else {}),
                **({"dry_run": bool(args["dry_run"])} if "dry_run" in args else {}),
            },
        )
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "variants":
        spec_obj = args.get("plan") if isinstance(args.get("plan"), dict) else {}
        src_run = args.get("run") or spec_obj.get("source_run") or spec_obj.get("run")
        raw_variants = spec_obj.get("variants")
        dry_run_flag = bool(spec_obj.get("dry_run", False) or args.get("dry_run", False))
        if not src_run:
            raise Refused(fault("shape", "run", "`plan` variants requires source run id in `run` (or `plan.source_run`)", None, "Pass a completed run id in `run`."))
        if not isinstance(raw_variants, list) or not raw_variants:
            raise Refused(fault("shape", "plan.variants", "`plan` variants requires a non-empty `plan.variants` list", None, "Pass `plan: {variants: [...], dry_run?: true}`."))
        res = variants_mod.plan_variants(
            scoped,
            source_run=str(src_run),
            variants=list(raw_variants),
            account_id=account_id,
            dry_run=dry_run_flag,
        )
        first_created = next((v for v in res["variants"] if v.get("ok") and v.get("run")), None)
        if res["dry_run"] and res["valid_variants"] < res["total_variants"]:
            step = agent(
                "plan",
                "Each fault in `variants[].errors` names what is missing or wrong, where, and the question for the person. Repair them and make the same call again.",
                args={"action": "variants", "run": res["source_run"], "plan": {"dry_run": True, "variants": list(raw_variants)}},
                fill=["plan"],
            )
            did = (
                f"plan variants (dry run): {res['valid_variants']}/{res['total_variants']} variant(s) valid from {res['source_run']}; nothing created"
            )
        elif res["dry_run"]:
            step = agent(
                "plan",
                "The preview passes. Show the person what changes and what it costs (`delta_formatted`), and then make this call: it creates the film's Run and spends nothing.",
                args={"action": "variants", "run": res["source_run"], "plan": {"dry_run": False, "variants": list(raw_variants)}},
            )
            did = (
                f"plan variants (dry run): {res['valid_variants']}/{res['total_variants']} variant(s) valid from {res['source_run']} "
                f"(delta {res['total_delta_formatted']}, saved {res['total_saved_formatted']} via $0 reuse_from)"
            )
        elif first_created and res["total_delta_usd"] == 0 and not first_created["fresh_items"]:   # nothing is made anew: the film can be drawn
            step = where.run_next(scoped, runs.view(scoped, first_created["run"]))
            did = f"plan variants: created {res['created_runs']}/{res['total_variants']} child run(s) from {res['source_run']}, at $0.00"
        elif first_created:
            step = agent(
                "generate",
                f"Present the upfront delta estimates ({res['total_delta_formatted']} total, {res['total_saved_formatted']} saved via $0 reuse) "
                f"to the user and approve each child run (starting with `{first_created['run']}`).",
                args={"run": first_created["run"]},
                fill=["approve"],
            )
            did = (
                f"plan variants: created {res['created_runs']}/{res['total_variants']} child run(s) from {res['source_run']} "
                f"(delta {res['total_delta_formatted']}, saved {res['total_saved_formatted']} via $0 reuse_from)"
            )
        else:
            step = agent(
                "plan",
                "Fix the variant validation errors listed in `variants[].errors` and retry `plan` (`action: variants`).",
                args={"action": "variants", "run": res["source_run"]},
                fill=["plan"],
            )
            did = f"plan variants: 0/{res['total_variants']} variants valid from {res['source_run']}; nothing created"
        out = answer(
            did,
            step,
            files=res["files"],
            source_run=res["source_run"],
            dry_run=res["dry_run"],
            base_usd=res["base_usd"],
            base_formatted=res["base_formatted"],
            total_variants=res["total_variants"],
            valid_variants=res["valid_variants"],
            created_runs=res["created_runs"],
            total_delta_usd=res["total_delta_usd"],
            total_delta_formatted=res["total_delta_formatted"],
            total_saved_usd=res["total_saved_usd"],
            total_saved_formatted=res["total_saved_formatted"],
            variants=res["variants"],
        )
        if res["variants"] and not res["valid_variants"]:   # nothing of it can be made, and an agent that reads only the first line has to hear that
            out |= {"ok": False, "errors": list(out["errors"]) + [one for variant in res["variants"] for one in variant.get("errors") or ()]}
        return v2_next.adapt_answer(out, account_id=account_id)

    raise Refused(fault("shape", "action", "unknown plan action", action, "Use one of: guide, route, check, variants."))


_PLAYBOOK_INLINE_MAX = 2_600


def _compact_playbook(text: str) -> tuple[str, bool]:
    """Return a Part-1 Playbook summary preserving opening context + Guardrails when long."""
    clean = text.strip()
    if len(clean) <= _PLAYBOOK_INLINE_MAX:
        return clean, False
    head_cut = clean.rfind("\n", 0, 850)
    head = clean[:head_cut if head_cut > 300 else 850].rstrip()
    guard_idx = clean.lower().rfind("\n## guardrails")
    if guard_idx != -1:
        tail = clean[guard_idx + 1:].strip()
        if len(tail) > 1_100:
            tail = tail[-1_100:].lstrip()
    else:
        tail = clean[-850:].lstrip()
    summary = (
        f"{head}\n\n...\n\n{tail}\n\n"
        "(Full Playbook continues in later parts of this guide.)"
    )
    return summary, True


def _video_direction_block(fmt_name: str | None) -> str:
    """Return the compact Part-1 Creative Director planning gate for any video Format (`kind == "video"`)."""
    if not fmt_name:
        return ""
    fmt = data.format(fmt_name)
    if not fmt or fmt.get("kind") != "video":
        return ""
    if not guide.direct():
        return ""
    return (
        "DIRECT    Creative Director planning gate (complete before drafting a video plan; call `plan` `action: guide` with `topic: direct` and `topic: hooks` for full rules):\n"
        "          - Call plan action route with plan {seconds, mode} first. local uses Kit scenes and widgets. For a presenter, auto compares performance, precise and economy. Supply portrait + script to draft the selected mode.\n"
        "          - Taste > Virality: judge every concept on four pillars — Interest, Brand Fit, Development (fresh beats every 2–3s), and Completion (earned payoff + clear ask).\n"
        "          - Resolution honesty: default to 720p (standard) or 1080p (master) for final footage; 480p is a rough motion/timing sketch only (upgrading to 1080p generates a brand-new clip at full 1080p cost, never direct upscaling).\n"
        "          - No slideshow: prepare video-grade materials (real brand footage or picked keyframes from Cast sheets); never animate still photos one by one.\n"
        "          - On-camera speech language gate (`spoken_language_model_mismatch`): pick the spoken video model by spoken language.\n"
        "          - Standing quality rules: Frame-0 scroll-stop, rebuilt interactive HTML product UIs, >=30px phone type, -14 LUFS mix, cohesive end frame, unreadable mock-ups, physical object-contact plausibility, `$0` strip review via `render` (`action: snapshot`), Human Verdict first."
    )


def _account_context_blocks(top: Workspace, account_id: str, board_id: str | None, fmt: str | None) -> tuple[str, str]:
    parts: list[str] = []
    suffix_parts: list[str] = []
    try:
        acct_rec = accounts.get(top, account_id)
    except Exception:
        acct_rec = None
    if isinstance(acct_rec, dict):
        lang = str(acct_rec.get("language") or "").strip()
        dialect = str(acct_rec.get("dialect") or "").strip()
        if dialect or (lang and lang.lower() != "en"):
            voice_cfg = acct_rec.get("voice") if isinstance(acct_rec.get("voice"), dict) else {}
            voice_bit = f" | voice: {voice_cfg.get('voice_id') or voice_cfg.get('strategy')}" if voice_cfg else ""
            dialect_bit = f" (dialect: {dialect})" if dialect else ""
            parts.append(
                f"LANGUAGE  Account language: {lang or 'en'}{dialect_bit}{voice_bit}. "
                "Keep all spoken dialogue, captions, and on-screen copy strictly in this language and dialect (never mix dialects)."
            )
    snap = memory.render_snapshot(top, account_id)
    if snap.get("snapshot"):
        parts.append("MEMORY    Frozen account & user memory snapshot (follow these preferences):\n" + snap["snapshot"])
    if board_id:
        pb = memory.read_playbook(top, account_id, board_id)
        if pb.get("text"):
            summary_pb, truncated = _compact_playbook(pb["text"])
            parts.append("PLAYBOOK  Active board creative instructions:\n" + summary_pb)
            if truncated:
                suffix_parts.append("PLAYBOOK  Full active board creative instructions:\n" + pb["text"].strip())
        manner_path = top.for_account(account_id).path("boards", board_id, "manner.yaml")
        manner_data: dict = {}
        if manner_path.is_file():
            try:
                loaded_manner = yaml.safe_load(manner_path.read_text(encoding="utf-8"))
                if isinstance(loaded_manner, dict) and loaded_manner:
                    manner_data = loaded_manner
                    parts.append("MANNER    Active board pacing & editing rules:\n" + yaml.safe_dump(manner_data, sort_keys=False).strip())
            except yaml.YAMLError:
                pass
        acct_ws = top.for_account(account_id)
        try:
            board_rec = files.board(acct_ws, board_id)
        except Exception:
            board_rec = {"id": board_id}
        grammar = plans.board_production_grammar(acct_ws, board_rec, manner_data)
        if grammar == "code_animation":
            parts.append(
                "GRAMMAR   Automatic code-animation route active (`production_grammar: code_animation`): "
                "Build animated 3D/2D-in-3D cutaway worlds in deterministic code (`scene` beats using "
                "declarative code-rendered scenes + offline Three.js vendor runtime) and reserve lightweight `image` assets "
                "strictly for recurring 2D sprite/cutout assets. Do NOT replace code animation with "
                "expensive generative `video` clips unless the user explicitly asks for cinema footage."
            )
    recalled = memory.recall(top, account_id, query="", output_format=fmt, kind="verdict", limit=3)
    if recalled:
        lines = [f"- [{ep['status']}] {ep['said']}" for ep in recalled]
        parts.append("VERDICTS  Recent verdicts for this account:\n" + "\n".join(lines))
    acc_ws = top.for_account(account_id)
    if acc_ws.path(research.RESEARCH_DB_FILE).is_file():
        approved_ideas = research.list_ideas(top, account_id, status="approved", limit=10)
        if approved_ideas:
            idea_lines: list[str] = []
            for idea in approved_ideas:
                if len(idea_lines) >= 3:
                    break
                title = str(idea.get("title") or "")
                goal_val = str(idea.get("goal") or "")
                reach_val = str(idea.get("reach") or "")
                try:
                    memory.check_hygiene(title, field="idea.title")
                    if goal_val:
                        memory.check_hygiene(goal_val, field="idea.goal")
                    if reach_val:
                        memory.check_hygiene(reach_val, field="idea.reach")
                except Refused:
                    continue
                idea_lines.append(
                    f"- {title} (goal: {goal_val}, reach: {reach_val}, score: {idea['self_score']}/50)"
                )
            if idea_lines:
                parts.append("IDEAS     Approved ideas in this account's Idea Bank:\n" + "\n".join(idea_lines))
    if acc_ws.path(perf.PERF_DB_FILE).is_file():
        board_lb = perf.hook_leaderboard(top, account_id)
        if board_lb:
            perf_lines: list[str] = []
            for row in board_lb:
                if len(perf_lines) >= 3:
                    break
                hook_mech = str(row.get("hook_mechanism") or "")
                style_pack = str(row.get("style_pack") or "")
                try:
                    if hook_mech:
                        memory.check_hygiene(hook_mech, field="perf.hook_mechanism")
                    if style_pack:
                        memory.check_hygiene(style_pack, field="perf.style_pack")
                except Refused:
                    continue
                label = hook_mech or style_pack or "unknown"
                if hook_mech and style_pack:
                    label = f"{hook_mech} ({style_pack})"
                bits = [f"n={row['posts']}"]
                if row.get("avg_hook_3s_rate") is not None:
                    bits.append(f"3s hold {row['avg_hook_3s_rate']:.1%}")
                if row.get("avg_pct_viewed") is not None:
                    bits.append(f"avg viewed {row['avg_pct_viewed']:.1%}")
                if row.get("lift_vs_account_hook") is not None:
                    bits.append(f"lift {row['lift_vs_account_hook']:.2f}x")
                perf_lines.append(f"- {label}: {', '.join(bits)}")
            if perf_lines:
                parts.append("PERF      Measured hook performance leaderboard for this account:\n" + "\n".join(perf_lines))
    return "\n\n".join(parts), "\n\n".join(suffix_parts)


def check(ws: Workspace, args: dict) -> dict:
    """Check a plan, write it into a run when valid, and return its estimate."""
    (plan, copied), run_id = photos.opened(ws, args["plan"]), args.get("run")
    preview, cut_off = bool(args.get("dry_run")), []
    if run_id and not preview and changes.unfinished(ws, run_id):   # a change on the page of the preview that did not come to its end
        with ws.lease(runs.scope(run_id)):
            cut_off = changes.mend(ws, run_id)
    run = files.run(ws, run_id) if run_id else None
    checked = plans.check(ws, plan, preview=preview)
    checked["warnings"] = [*copied, *cut_off, *checked["warnings"]]
    # Local edits have no generation step to populate missing inputs. Check
    # the same Account/Run paths and composition id before creating a Run.
    edit = plan.get("edit") if isinstance(plan, dict) else None
    if (not checked["errors"] and plan.get("kind") == "video" and not plan.get("items")
            and isinstance(edit, dict) and any(isinstance(b, dict) and (b.get("scene") or b.get("html"))
                                               for b in edit.get("beats") or ())):
        try:
            for beat in timeline._compile_beats(edit):
                if beat.get("scene"):
                    timeline._with_scene(ws, run_id, beat)
        except Refused as err:
            checked["errors"].extend(err.errors)
        except (OSError, UnicodeError) as exc:
            checked["errors"].append(fault("file", "edit.beats", "Unable to read the local scene.",
                                           type(exc).__name__, "Provide a readable UTF-8 HTML file."))
    if isinstance(plan, dict):   # a film made from a Starter Film may not speak of our invented example any more
        left, told = films.held(ws, run_id, plan)
        if left and not films.brought_back(ws, run_id, plan):   # what was ours in it before is said, and keeps nobody from the rest
            left, told = [], [plans.warning("example_left", f"{one['rule'].capitalize()} ({one['field']}). The finished film is refused until that is the person's own. {one['fix']}") for one in left]
        checked["errors"].extend(left)
        checked["warnings"].extend(told)
    if not checked["errors"]:   # somebody's cloned voice is not read without a word about whose it is
        left, told = voices.strangers(ws, plan, checked)
        checked["errors"].extend(left)
        checked["warnings"].extend(told)
        if run is not None and not checked["errors"]:   # nor may it lose what the person changed on the page of the preview
            left, told = changes.guard(ws, run_id, plan)
            checked["errors"].extend(left)
            checked["warnings"].extend(told)
    previews = {k: checked[k] for k in ("post_preview", "script_preflight") if checked.get(k)}
    paid_to_check = list(checked["paid"])
    if not checked["errors"]:
        if run is not None and paid_to_check:
            try:
                standing = runs.stand(ws, run, plan, checked)
                unpaid_ids = {s["ask"]["item"] for s in standing["sends"]}
                paid_to_check = [p for p in paid_to_check if p["item"] in unpaid_ids]
            except Exception:
                pass
        # An edit may omit an existing take. Only a new charge needs a binding.
        pending = {p["item"] for p in paid_to_check if not p.get("reused")}
        checked["errors"].extend(routing.shadowed_takes(plan, pending))
        checked["errors"].extend(plans.sounds_without_their_clips(plan, paid_to_check))
    if checked["errors"]:
        first = checked["errors"][0]
        only_board = all("step" in error for error in checked["errors"])
        step = agent(first["step"]["tool"], first["fix"], args=first["step"]["args"]) if only_board else \
            agent("plan", "Repair the plan by its errors and send the whole plan again: each error names the field, "
                  "the rule and the fix.", args={"action": "check", **({"run": run_id} if run_id else {})}, fill=["plan"])
        count = len(checked["errors"])
        return answer(f"plan check: the plan has {count} fault{'' if count == 1 else 's'}, and nothing changed", step,
                      errors=checked["errors"], warnings=checked["warnings"], digest=checked["digest"],
                      **previews)
    able = plans.machine(ws, plan, paid=paid_to_check, check_providers=not preview)
    if able["errors"]:
        count = len(able["errors"])
        return answer(f"plan check: the plan passes, and this machine cannot draw it: {count} thing{'' if count == 1 else 's'} "
                      "to repair; nothing changed", nobody(f"{able['errors'][0]['fix']} Then send the same plan again."),
                      errors=able["errors"], warnings=checked["warnings"] + able.get("warnings", []), digest=checked["digest"],
                      machine={key: able[key] for key in ("engine", "fonts")}, **previews)
    warnings = list(checked["warnings"]) + able.get("warnings", [])
    if preview:
        # Input inspection is local, and only prices are asked for, with no file. Keep a missing credential explicit
        # and require it at the normal check and generation gates. Never mutate an
        # existing Run just because its id was supplied with a preview.
        view = run or {"version": files.RUN_VERSION, "id": "r_dryrun", "estimate": None,
                       "takes": [], "picks": {}, "by": ws.who()["user"], "at": workspace.now()}
        est_only = runs.stand(ws, view, plan, checked, jobs.Asking(), keep=False)["estimate"]
        missing = sorted({key for error in plans.provider_key_errors(paid_to_check)
                          for key in error["missing_keys"]})
        machine = {key: able[key] for key in ("engine", "fonts")}
        step = agent(
            "plan",
            "Review the Estimate. Call `plan` (`action: check`) without `dry_run` to save the Plan.",
            args={"action": "check", **({"run": run_id} if run_id else {})},
            fill=["plan"],
        )
        if (undecided := checked.get("undecided")):
            warnings.append("No person has approved the style of this Board yet. The price is for the style as it is now, and a Run "
                            "starts only after they have.")
            step = agent(undecided[0]["step"]["tool"], "Show the person the style and this price together, and let them decide on both.",
                         args=undecided[0]["step"]["args"])
        if missing:
            machine["missing_keys"] = missing
            message = ("Local Estimate only. Set " + ", ".join(missing)
                       + " in the client before saving a paid Plan, or use existing media for a local edit.")
            warnings.append(message)
            step = nobody(message)
        return answer(
            "Plan preview passed. No Run was created or changed.",
            step,
            warnings=warnings,
            files=[],
            dry_run=True,
            digest=checked["digest"],
            estimate=est_only,
            prompts={paid["item"]: paid["job"]["prompt"] for paid in checked["paid"]},
            machine=machine,
            **previews,
        )
    if run is None:
        twins = [other for other in files.run_ids(ws) if _same(ws, other, checked["digest"])]
        warnings += [f"Another run holds the same plan: {', '.join(twins)}. This call made a new run."] if twins else []
        run_id = ws.mint("runs", "r")
        run = {"version": files.RUN_VERSION, "id": run_id, "estimate": None, "takes": [], "by": ws.who()["user"], "at": workspace.now()}
    written = []
    with ws.lease(runs.scope(run_id)):
        run = files.run(ws, run_id) if run["estimate"] else run
        if args.get("run") and (left := changes.guard(ws, run_id, plan)[0]):   # the person may have changed something since the look above
            raise Refused(*left)
        if run["estimate"]:
            # collect any finished generation jobs into manifest.json before re-estimating
            new_rows = runs.record(ws, run)
            if new_rows:
                written.append(files.manifest_file(ws, run_id))
        reused_rows = runs.materialize_reused(ws, run_id, checked)
        if reused_rows:
            written.append(files.manifest_file(ws, run_id))
        derived_rows = runs.materialize_derived(ws, run_id, run, checked)
        if derived_rows:
            written.append(files.manifest_file(ws, run_id))
        changed = not files.plan_file(ws, run_id).is_file() or files.digest(files.plan(ws, run_id)) != checked["digest"]
        estimate = runs.stand(ws, run, plan, checked, jobs.Asking())["estimate"]
        jobs.keep_at_most(ws, runs.scope(run_id), runs.rest_approved(ws, run, estimate))
        if changed:
            written.append(files.save_plan(ws, run_id, plan))
        if changed or run["estimate"] != estimate:
            written.append(files.save_run(ws, {**run, "estimate": estimate}))
    if args.get("run"):
        warnings += plans.run_check_warnings(ws, run_id, plan, existing=warnings)
    shown = runs.view(ws, run_id)
    warnings += plans.speech_warnings(ws, run_id, plan, runs.current_rows(shown["items"], shown["rows"]))
    did = f"plan check: the plan passes; it is the plan of the {'new ' if not args.get('run') else ''}run {run_id}"
    return answer(did, where.run_next(ws, shown), warnings=warnings, files=[ws.rel(path) for path in written],
                  run=shown["run"], digest=checked["digest"], estimate=shown["estimate"], stale=shown["stale"],
                  prompts={paid["item"]: paid["job"]["prompt"] for paid in checked["paid"]},
                  machine={key: able[key] for key in ("engine", "fonts")}, **previews)


def _same(ws: Workspace, run_id: str, digest: str) -> bool:
    try:
        return files.digest(files.plan(ws, run_id)) == digest
    except Exception:
        return False
