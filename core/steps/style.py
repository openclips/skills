"""Step `style`: Global Style Pack catalog, fork, agent-native & model-backed learn, patch, decide, show."""
from __future__ import annotations

from pathlib import Path

from core import accounts, board_ops, catalog, files, memory, scope, status, style as looks, v2_next, where
from core.answer import Refused, agent, answer, fault
from core.workspace import Workspace


def run(ws: Workspace, args: dict) -> dict:
    action = args["action"]
    top = ws.top

    if action == "catalog":
        packs = catalog.list_packs()
        step = agent("style", "Fork one global pack into an account board.", args={"action": "fork"}, fill=["account", "pack"])
        return answer(f"style catalog: {len(packs)} global pack(s) available", step, catalog=packs)

    if action == "fork":
        _, account_id = scope.resolve(top, args, require_account=True)
        slug = args.get("pack")
        if not slug:
            known = [p["slug"] for p in catalog.list_packs()]
            raise Refused(fault("shape", "pack", "`style` fork requires `pack`", None,
                                f"Set `pack` to one of: {', '.join(known)}.", allowed=known))
        forked = catalog.fork_pack(top, account_id, slug, name=args.get("name"))
        board_id = forked["board"]
        step = agent("plan", "Your board is forked and ready. Read a format guide to plan your first output.",
                     args={"action": "guide", "account": account_id, "board": board_id, "topic": "format"}, fill=["format"])
        extra = {k: v for k, v in forked.items() if k not in ("board", "files", "account")}
        return answer(f"style fork: forked `{slug}` into board {board_id}", step,
                      files=forked.get("files", []), account=account_id,
                      board={"id": board_id, "name": forked["name"]}, **extra)

    if action == "new":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        if not args.get("name"):
            raise Refused(fault("shape", "name", "`style` new requires `name`", None, "Provide a name for the board."))
        out = board_ops.new(scoped, {"name": args["name"]})
        if account_id:
            acct = accounts.get(top, account_id)
            if not acct.get("default_board"):
                accounts.update(top, account_id, default_board=out["board"]["id"])
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "show":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        board_id = _need_board(scoped, args)
        out = board_ops.show(scoped, {"board": board_id})
        if account_id:
            return v2_next.adapt_answer(
                out,
                account_id=account_id,
                playbook=memory.read_playbook(top, account_id, board_id),
                upstream=catalog.check_upstream(top, account_id, board_id),
            )
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "learn":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        board_id = _need_board(scoped, args)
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
            return answer(f"style learn: wrote validated style directly on board {board_id}", step,
                          files=patched.get("files", []), account=account_id, **extra)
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


def _need_board(scoped: Workspace, args: dict) -> str:
    board_id = args.get("board")
    if board_id:
        return board_id
    known = files.board_ids(scoped)
    if len(known) == 1:
        return known[0]
    fix = f"Set `board` to one of: {', '.join(known)}." if known else "Fork a pack or create a board first with `style`."
    raise Refused(fault("shape", "board", "this action requires `board`", None, fix, allowed=known))
