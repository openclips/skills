"""Step `style`: Global Style Pack catalog, fork, agent-native & model-backed learn, patch, decide, show."""
from __future__ import annotations

from pathlib import Path

from core import accounts, board_ops, brand, catalog, data, files, films, hooks, memory, scope, status, style as looks, timeline, v2_next, where
from core.answer import Refused, agent, answer, fault
from core.workspace import Workspace


WORN = ", with the brand of the Account on it"


def _host_learn(scoped: Workspace, account_id: str | None, board_id: str, args: dict) -> dict | None:
    """`style learn` with no `style_parts` on a machine with no key of a reading model: the
    calling agent reads the References itself (ADR-0008), at $0.00.

    The registry marks the task `host_native`, and its default model is only the optional paid
    reading of a headless run. So where that model's key is missing, the answer is not a refusal
    but the next step: the files to look at, the parts to write, and the call that takes them.
    None where the paid reading is configured, where a yes to its Estimate is given, on a board
    outside an Account, or where there is nothing to read (the round's own check says that).
    """
    if not account_id or args.get("approve") or not data.task(looks.READ).get("host_native"):
        return None
    record = data.model(data.default_model(looks.READ)) or {}
    provider = str(record.get("provider") or "")
    if not provider or not data.provider_missing_keys(provider):
        return None
    board = files.board(scoped, board_id)
    wanted = set(args.get("references") or ())
    refs = [r for r in board["references"] if not wanted or r["id"] in wanted]
    words = str(args.get("words") or "").strip()
    if not refs and not words:
        return None
    parts = [part.lower() for part in looks.PARTS]
    look = [{"what": f"Reference {r['id']}" + (f" ({r['shows']})" if r.get("shows") else ""),
             "file": f"{status.scope(board_id)}/{r['file']}", "rights": r.get("rights")} for r in refs]
    step = agent(
        "style",
        "Look at each Reference file yourself, then write the Style in its fixed parts and send them. "
        "Keep `approve_style: false` until the person approves the look.",
        args={"action": "learn", "account": account_id, "board": board_id, "approve_style": False},
        fill=["style_parts"],
    )
    return answer(
        f"style learn: board {board_id} is read by the calling agent ($0.00, no extra key)", step,
        account=account_id, board=board_id,
        host_native={
            "task": looks.READ, "usd": 0.0, "look": look, "words": words,
            "style_parts": parts,
            "most_words": {part.lower(): most for part, most in looks.guide()["limits"].items()},
            "rules": f"Write each of {', '.join(parts)} in simple words about how frames look: no hex codes, no "
                     "numbers, no model syntax, and nothing that only one Reference shows. Keep each part within "
                     "`most_words`. For a video Reference, "
                     "measure it first with `account` (`action: scout`, `sub_action: deconstruct`, "
                     "`telemetry_only: true`) and pass the returned `manner_patch` with the parts.",
        },
    )


def run(ws: Workspace, args: dict) -> dict:
    action = args["action"]
    top = ws.top
    if "timing" in args and action != "show":
        raise Refused(fault("shape", "timing", "Timing export is read-only.", action,
                            "Use action show to export. Pass its manner_patch to patch on a different Board."))

    if action == "catalog":
        packs = catalog.list_packs()
        starters = films.rows()
        step = agent("style", "Fork one global pack into an account board. When one of `films` is close to what the person wants, "
                     "give its slug as `pack` instead: the film comes with its Plan, scenes and sound, and you change it for them.",
                     args={"action": "fork"}, fill=["account", "pack"])
        return answer(f"style catalog: {len(packs)} global pack(s) and {len(starters)} Starter Film(s) available", step, catalog=packs, films=starters)

    if action == "fork":
        _, account_id = scope.resolve(top, args, require_account=True)
        slug = args.get("pack")
        if not slug:
            known = [p["slug"] for p in catalog.list_packs()] + films.slugs()
            raise Refused(fault("shape", "pack", "`style` fork requires `pack`", None,
                                f"Set `pack` to one of: {', '.join(known)}.", allowed=known))
        if slug in films.slugs():
            return _start_film(top, account_id, slug, args)
        forked = catalog.fork_pack(top, account_id, slug, name=args.get("name"))
        board_id = forked["board"]
        worn = brand.dress(top, account_id, board_id)
        step = agent("plan", "Your board is forked and ready. Read a format guide to plan your first output.",
                     args={"action": "guide", "account": account_id, "board": board_id, "topic": "format"}, fill=["format"])
        extra = {k: v for k, v in forked.items() if k not in ("board", "files", "account")}
        return answer(f"style fork: forked `{slug}` into board {board_id}{WORN if worn else ''}", step,
                      files=list(dict.fromkeys([*forked.get("files", []), *worn])), account=account_id,
                      board={"id": board_id, "name": forked["name"]}, **extra)

    if action == "new":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        if not args.get("name"):
            raise Refused(fault("shape", "name", "`style` new requires `name`", None, "Provide a name for the board."))
        out = board_ops.new(scoped, {"name": args["name"]})
        if account_id:
            acct = accounts.get(top, account_id)
            out["reference_video"] = {
                "tool": "account", "args": {
                    "account": account_id, "action": "scout", "sub_action": "deconstruct",
                    "payload": {"board": out["board"]["id"], "telemetry_only": True, "deep_audio": True},
                },
                "fill": ["payload.source"],
                "why": "For a video, add the study path in payload.source. Repeat for each Reference before style learn.",
            }
            if not acct.get("default_board"):
                accounts.update(top, account_id, default_board=out["board"]["id"])
            if (worn := brand.dress(top, account_id, out["board"]["id"])):
                out.update(did=out["did"] + WORN, files=list(dict.fromkeys([*out["files"], *worn])))
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "show":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        board_id = _need_board(scoped, args)
        if "timing" in args:
            return _timing(scoped, board_id, args["timing"])
        out = board_ops.show(scoped, {"board": board_id})
        if account_id:
            measured = catalog.measured_reference(scoped, board_id)
            if catalog.manner_file(scoped, board_id).is_file():
                try:
                    out["manner"] = manner = timeline.load_manner(scoped, board_id)
                    if manner.get("script"):
                        out["script_targets"] = hooks.script_targets(manner)
                except Refused:
                    out.setdefault("warnings", []).append("Repair the Board's manner.yaml to use its editing rules.")
            return v2_next.adapt_answer(
                out,
                account_id=account_id,
                playbook=memory.read_playbook(top, account_id, board_id),
                upstream=catalog.check_upstream(top, account_id, board_id),
                **({"reference_blueprint": measured} if measured else {}),
            )
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "learn":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        board_id = _need_board(scoped, args)
        if "telemetry_only" in (args.get("style_parts") or {}):
            raise Refused(fault("shape", "style_parts.telemetry_only", "Measure video with account scout.", None,
                                "Call account with action: scout, sub_action: deconstruct, payload: "
                                f"{{board: {board_id}, source: PATH, telemetry_only: true}}. "
                                "Use only text fields drawn, colours, finish, avoid in style_parts."))
        # Agent-native direct style learning (ADR-0008): zero extra LLM API key needed!
        if args.get("style_parts"):
            if not account_id:
                raise Refused(fault("reference", "account", "agent-native `style_parts` requires an account board", None,
                                    "Pass `account` for this board, or omit `style_parts` for model-backed learning."))
            patched = catalog.patch_board(
                top, account_id, board_id,
                style_parts=args["style_parts"],
                manner_patch=args.get("manner_patch"),
                look_patch=args.get("look_patch"),
                approve=bool(args.get("approve_style", True)),
                reason=args.get("reason", "agent-native style learn"),
            )
            step = agent("style", "Inspect the updated board.", args={"action": "show", "account": account_id, "board": board_id})
            extra = {k: v for k, v in patched.items() if k not in ("files", "account")}
            if not args.get("approve_style", True):   # the person decides on the page, so it is written now
                page = v2_next.adapt_answer(board_ops.show(scoped, {"board": board_id}), account_id=account_id)
                return answer(f"style learn: wrote the style on board {board_id}, and it waits for the person", page["next"],
                              files=[*patched.get("files", []), *page["files"]], account=account_id, page=page["page"],
                              **{**extra, "style_seen": next(item["seen"] for item in page["items"] if item["id"] == files.STYLE)})
            return answer(f"style learn: wrote validated style directly on board {board_id}", step,
                          files=patched.get("files", []), account=account_id, **extra)
        if (own := _host_learn(scoped, account_id, board_id, args)) is not None:
            return own
        # Model-backed learning round (supports Account `auto_approve_under` & `budget_ceiling`)
        learn_args = {k: args[k] for k in ("board", "words", "references", "approve") if k in args}
        learn_args["board"] = board_id
        out = board_ops.learn(scoped, learn_args)
        auto_warnings: list[str] = []
        if account_id and not learn_args.get("approve") and out.get("ok") and isinstance(out.get("estimate"), dict):
            auto, auto_warnings = scope.auto_approve(top, account_id, out["estimate"], None)
            if auto is not None:
                out = board_ops.learn(scoped, {**learn_args, "approve": auto})
                out["warnings"] = list(out.get("warnings") or []) + auto_warnings
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "patch":
        _, account_id = scope.resolve(top, args, require_account=True)
        scoped = top.for_account(account_id)
        board_id = _need_board(scoped, args)
        written: list[str] = []
        result: dict = {"board": board_id}
        has_style = any(args.get(k) is not None for k in ("style_parts", "manner_patch", "look_patch"))
        has_playbook = args.get("playbook_mode") is not None or args.get("section") is not None or args.get("new_text") is not None
        if not has_style and not has_playbook:
            raise Refused(fault("shape", "patch", "nothing to patch on the board", None,
                                "Provide at least one of `style_parts`, `manner_patch`, `look_patch`, or playbook patch fields."))
        if has_style:
            patched = catalog.patch_board(
                top, account_id, board_id,
                style_parts=args.get("style_parts"),
                manner_patch=args.get("manner_patch"),
                look_patch=args.get("look_patch"),
                approve=bool(args.get("approve_style", False)),
                reason=args.get("reason", ""),
            )
            written += patched.get("files", [])
            result["style_patch"] = patched
        if has_playbook:
            pb = memory.patch_playbook(
                top, account_id, board_id,
                mode=args.get("playbook_mode", "append_section" if args.get("section") else "patch"),
                section=args.get("section"),
                old_text=args.get("old_text"),
                new_text=args.get("new_text", ""),
                reason=args.get("reason", ""),
            )
            pb_file = pb.get("path") or pb.get("file")
            if pb_file:
                written.append(pb_file)
            result["playbook"] = pb
        pending = memory.read_pending_proposal(top, account_id, board_id)
        if pending and pending.get("status") == "pending":
            resolved = memory.resolve_pending_proposal(top, account_id, board_id, decision="accepted")
            if resolved:
                result["resolved_proposal"] = resolved
        step = agent("style", "Show the patched board.", args={"action": "show", "account": account_id, "board": board_id})
        return answer(f"style patch: updated board {board_id}", step, files=list(dict.fromkeys(written)),
                      account=account_id, **result)

    if action == "decide":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        board_id = _need_board(scoped, args)
        decide_args = {k: args[k] for k in ("item", "decision", "seen", "said", "estimate") if k in args}
        decide_args["board"] = board_id
        for req in ("item", "decision", "seen", "said"):
            if req not in decide_args:
                raise Refused(fault("shape", req, f"`style` decide requires `{req}`", None, f"Provide `{req}`."))
        out = board_ops.decide(scoped, decide_args)
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "upstream":
        _, account_id = scope.resolve(top, args, require_account=True)
        scoped = top.for_account(account_id)
        board_id = _need_board(scoped, args)
        info = catalog.check_upstream(top, account_id, board_id)
        step = agent("style", "Inspect the board.", args={"action": "show", "account": account_id, "board": board_id})
        return answer(f"style upstream: board {board_id} is {info['status']}", step, account=account_id, upstream=info)

    if action == "draft_pack":
        spec = args.get("draft")
        if not isinstance(spec, dict):
            raise Refused(fault("shape", "draft", "`style` draft_pack requires `draft` object", spec,
                                "Pass `draft` with `slug`, `title`, `drawn`, `colours`, and `finish`."))
        for req in ("slug", "title", "drawn", "colours", "finish"):
            if not spec.get(req):
                raise Refused(fault("shape", f"draft.{req}", f"`style` draft_pack requires `draft.{req}`", None,
                                    f"Provide `{req}` inside `draft`."))
        dest_root = top.path(args["dest"]) if args.get("dest") else top.path("draft_styles")
        drafted = catalog.draft_pack(
            dest_root,
            slug=spec["slug"],
            title=spec["title"],
            summary=spec.get("summary") or spec["title"],
            drawn=spec["drawn"],
            colours=spec["colours"],
            finish=spec["finish"],
            avoid=spec.get("avoid", ""),
            channels=spec.get("channels"),
            look=spec.get("look"),
            manner=spec.get("manner"),
            instructions=spec.get("instructions", ""),
            evidence=spec.get("evidence", "Drafted from creator references"),
            realism_tier=spec.get("realism_tier"),
            production_grammar=spec.get("production_grammar"),
        )
        step = agent("style", "Review the drafted style pack.", args={"action": "catalog"})
        return answer(f"style draft_pack: drafted `{spec['slug']}`", step, pack=drafted)

    if action == "sync":
        if not args.get("source") or not args.get("dest"):
            raise Refused(fault("shape", "source", "`style` sync requires `source` and `dest` relative folders", None,
                                "Provide workspace-relative `source` and `dest` folders."))
        synced = catalog.sync_catalog(top.path(args["source"]), top.path(args["dest"]))
        step = agent("style", "List synced catalog.", args={"action": "catalog"})
        return answer(f"style sync: synced {len(synced.get('added', []))} added, {len(synced.get('updated', []))} updated",
                      step, sync=synced)

    raise Refused(fault("shape", "action", "unknown style action", action,
                        "Use one of: catalog, fork, new, learn, patch, decide, show, upstream, draft_pack, sync."))


def _start_film(top: Workspace, account_id: str, slug: str, args: dict) -> dict:
    """Bring a Starter Film into the Account, and say what a person can change in it."""
    came = films.start(top, account_id, slug, name=args.get("name"))
    if (coming := came.get("coming")):
        again = {k: args[k] for k in ("action", "pack", "name") if k in args}
        return answer(f"style fork: the film's files are on their way, {coming['here'] / 1e6:.0f} of {coming['bytes'] / 1e6:.0f} MB are here",
                      agent("style", "Make the same call again: it goes on where it stopped. The files are fetched once and kept.",
                            args={**again, "account": account_id}), account=account_id, coming=coming)
    film, board = came["film"], came["board"]
    step = agent("plan", f"Show the person {film['show']} and ask for what `swap` lists, each by its `ask`. What says something of our invented "
                 "example has to change (`says_example`, `must`). Then make this call with their answers in `swap`, by id: it is free, changes "
                 "nothing, and says what is still missing and what a change costs. Or open it for them with `render` (`action: snapshot`, `inspect: "
                 "{\"preview\": true}`) and this `run`: they change words, photos, colours and how long a scene lasts there themselves.",
                 args={"action": "variants", "account": account_id, "run": film["run"],
                       "plan": {"dry_run": True, "variants": [{"label": "mine", "swap": {}}]}},
                 fill=["plan.variants[0].swap"])
    warnings, language = list(film.get("people", ())), accounts.get(top, account_id).get("language") or film["language"]
    if came.get("stays") and str(language)[:2] != str(film["language"])[:2]:
        warnings.append(f"The film is in `{film['language']}` and this Account speaks `{language}`. No swap changes what `stays` lists: after the film is made, "
                        "change those lines by hand in its Run's `scenes/` folder and Plan.")
    did = f"style fork: `{slug}` is {'already ' if came.get('again') else ''}a Run of this Account ({film['run']}), at $0.00"
    return answer(did, step, files=came["files"], warnings=warnings, account=account_id, board=board, film=film,
                  swap=came["swap"], **({"brand": came["brand"]} if came.get("brand") else {}), **({"stays": came["stays"]} if came.get("stays") else {}), workspace_outputs=[film["show"]])


def _timing(scoped: Workspace, board_id: str, options: dict) -> dict:
    """Export structure only, without loading the Playbook or writing a Board page."""
    # Clients may phrase a prefix as a count of beats or a result limit.
    # Never guess when the caller gives more than one of these fields.
    count_keys = options.keys() & {"first", "beats", "limit"}
    if len(count_keys) == 1:
        name = next(iter(count_keys))
        options = {**options, "first": options[name]}
        if name != "first":
            del options[name]
    if (options.keys() - {"first", "fps"}
            or any(type(value) is not int or value < 1 for value in options.values())
            or options.get("fps", 1) > 120):
        raise Refused(fault("shape", "timing", "Use positive whole numbers for first and fps (up to 120 fps).",
                            options, 'Try {"first": 5, "fps": 25} or {} for the full rhythm in seconds.'))
    files.board(scoped, board_id)
    rows = timeline.load_manner(scoped, board_id).get("script", {}).get("beats", [])
    if not rows:
        raise Refused(fault("missing", "manner.script.beats", "The Board has no saved editorial turns.", None,
                            "Use style patch with manner_patch.script.beats. Give a role and cumulative end "
                            "in seconds for each observed turn. Do not substitute shot detections."))
    first = options.get("first", len(rows))
    if first > len(rows):
        raise Refused(fault("shape", "timing.first", "The opening must fit the Board.", first,
                            f"Use at most {len(rows)} beats, or omit first to take them all."))
    # A positive allow-list prevents future optional annotations from entering the transfer.
    beats = [{"role": row["role"], "end": row["end"]} for row in rows[:first]]
    patch = {"script": {"beats": beats}}
    timing = {"count": first, "duration_s": beats[-1]["end"]}
    if fps := options.get("fps"):
        frames = [0, *(int(row["end"] * fps + 0.5) for row in beats)]
        if any(b <= a for a, b in zip(frames, frames[1:])):
            raise Refused(fault("shape", "timing.fps", "Two beat boundaries share a frame at this rate.", fps,
                                "Choose a higher fps or omit fps to export just the measured seconds."))
        timing.update(fps=fps, boundaries=frames)
    step = agent("style", "To reuse this rhythm, fill in the destination Account and Board. "
                 "This replaces its script beats. Keep its own words, artwork and spoken pace.",
                 args={"action": "patch", "manner_patch": patch}, fill=["account", "board"])
    return answer(f"style show: exported timing for {first} beats", step, timing=timing, manner_patch=patch)


def _need_board(scoped: Workspace, args: dict) -> str:
    board_id = args.get("board")
    if board_id:
        return board_id
    known = files.board_ids(scoped)
    if len(known) == 1:
        return known[0]
    fix = f"Set `board` to one of: {', '.join(known)}." if known else "Fork a pack or create a board first with `style`."
    raise Refused(fault("shape", "board", "this action requires `board`", None, fix, allowed=known))
