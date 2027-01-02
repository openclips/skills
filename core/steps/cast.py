"""Step `cast`: reference intake, sheet drawing, exact brand assets, Voice Samples, real-person Consent, and remote Library sync."""
from __future__ import annotations

import json
from pathlib import Path

from adapters import library, providers
from core import accounts, board_ops, files, jobs, person_ops, scope, status, v2_next, voices
from core.answer import Refused, agent, answer, fault, person
from core.workspace import Workspace


def _remote_link_file(ws: Workspace, board_id: str, asset_id: str) -> Path:
    return ws.path("boards", board_id, "assets", asset_id, "remote.json")


def _read_remote_link(ws: Workspace, board_id: str, asset_id: str) -> dict | None:
    path = _remote_link_file(ws, board_id, asset_id)
    if not path.is_file():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError):
        return None


def _board_references(shown: dict) -> list[dict]:
    """A Board's Reference records. `shown["board"]["references"]` is only their count, so the
    records are read from the view's own list (`status.view` copies them from `files.board`)."""
    rows = shown.get("references")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _collect_local_cast(ws: Workspace, board_id: str | None, warnings: list[str] | None = None) -> list[dict]:
    board_ids = [board_id] if board_id else files.board_ids(ws)
    out: list[dict] = []
    for bid in board_ids:
        try:
            shown = status.view(ws, bid)
        except Exception as exc:   # one Board that cannot be read never hides the others
            if warnings is not None:
                warnings.append(f"Board `{bid}` was skipped: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        board_meta = shown.get("board") or {}
        asset_items = []
        for item in shown.get("items") or ():
            if item.get("id") == files.STYLE:
                continue
            remote_link = _read_remote_link(ws, bid, item["id"])
            voice = files.voice(ws, bid, item["id"])
            asset_items.append({
                "id": item["id"],
                "kind": item.get("kind"),
                "name": item.get("name"),
                "state": item.get("state"),
                "file": item.get("file") or (
                    next((c.get("file") for c in (item.get("candidates") or ()) if c.get("seen") == item.get("seen")), None)
                ),
                **({"remote": remote_link} if remote_link else {}),
                **({"voice": {k: voice[k] for k in ("seconds", "pitch_hz", "source", "voice_id", "person") if k in voice}} if voice else {}),
            })
        refs = [
            {"id": r.get("id"), "shows": r.get("shows"), "file": r.get("file"), "rights": r.get("rights")}
            for r in _board_references(shown)
        ]
        out.append({
            "board": bid,
            "board_name": board_meta.get("name"),
            "assets": asset_items,
            "references": refs,
        })
    return out


def _resolve_input_files(scoped: Workspace, args: dict, board_id: str | None) -> list[str]:
    raw_list: list[str] = []
    if args.get("files"):
        raw_list.extend(str(p) for p in args["files"])
    if args.get("file"):
        raw_list.append(str(args["file"]))
    if not raw_list and args.get("asset") and board_id:
        asset_rec = files.asset(scoped, board_id, args["asset"])
        if asset_rec is None:
            raise Refused(fault("file", "asset", "unknown local asset on board", args["asset"],
                                "Pass an existing local asset id or provide `file`/`files`."))
        if files.exact(asset_rec):
            raw_list.append(str(files.exact_file(scoped, board_id, asset_rec)))
        else:
            shown = status.view(scoped, board_id)
            held = next((i for i in shown.get("items") or () if i.get("id") == args["asset"]), None)
            chosen = next((c["file"] for c in (held or {}).get("candidates") or () if c.get("seen") == (held or {}).get("seen")), None)
            if chosen:
                raw_list.append(str(scoped.path(chosen)))
            else:
                refs = [r for r in _board_references(shown) if r.get("shows") == args["asset"]]
                for r in refs:
                    raw_list.append(str(scoped.path("boards", board_id, r["file"])))

    resolved: list[str] = []
    for raw in raw_list:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            candidate = scoped.path(raw)
            if candidate.is_file():
                p = candidate
            else:
                p = p.resolve()
        resolved.append(str(p))
    return resolved


def _opts(args: dict) -> dict:
    """Merge optional `payload` mapping underneath top-level `cast` arguments."""
    raw_payload = args.get("payload")
    if isinstance(raw_payload, dict):
        return {**raw_payload, **{k: v for k, v in args.items() if k != "payload"}}
    return dict(args)


LIST_SOURCES = ("all", "local", "remote")


def _limit(raw: object, default: int = 50) -> int:
    """How many remote rows to ask for: a whole number from 1 to 100, whatever was passed."""
    try:
        return max(1, min(100, int(raw))) if raw is not None and not isinstance(raw, bool) else default
    except (TypeError, ValueError):
        return default


def _run_list(top: Workspace, scoped: Workspace, account_id: str | None, args: dict) -> dict:
    opts = _opts(args)
    source = opts.get("source") or "all"
    if source not in LIST_SOURCES:
        raise Refused(fault("shape", "payload.source", "`cast` `list` reads the local Cast, the remote Library, or both",
                            source, f"Use one of: {', '.join(LIST_SOURCES)}.", allowed=list(LIST_SOURCES)))
    board_id = opts.get("board")
    warnings: list[str] = []
    local_boards = _collect_local_cast(scoped, board_id, warnings) if source in ("all", "local") else []
    remote_data: dict | None = None

    if source in ("all", "remote"):
        if library.configured():
            try:
                remote_data = library.list_assets(
                    element_type=opts.get("element_type") or opts.get("kind"),
                    search=opts.get("search"),
                    owner_element_id=opts.get("owner_element_id"),
                    include_avatars=True,
                    include_stock=bool(opts.get("include_stock", False)),
                    include_environments=True,
                    include_creatives=bool(opts.get("include_creatives", False)),
                    include_products=bool(opts.get("include_products", True)),
                    include_kinds=bool(opts.get("include_kinds", False)),
                    limit=_limit(opts.get("limit")),
                )
            except providers.Refused as exc:
                if source == "remote":
                    raise Refused(fault("auth", "source", "remote library request refused", str(exc),
                                        "Check API credentials and parameters, then retry `cast` `list`.")) from None
                warnings.append(f"Remote library list skipped: {exc}")
            except Exception as exc:   # a 5xx, a time-out, a page that is not JSON, or a row that cannot be read
                why = f"{type(exc).__name__}: {exc}"[:300]
                if source == "remote":
                    raise Refused(fault("provider", "source", "the remote Library answers a `cast` `list`", why,
                                        "Retry in a moment, or pass `payload: {source: local}` to list the local Cast.")) from None
                warnings.append(f"Remote Library skipped ({why}). Showing the local Cast only; retry later for remote assets.")
            else:
                warnings.extend(str(note) for note in (remote_data.get("partial") or {}).values())
        elif source == "remote":
            raise Refused(fault("auth", "source", "remote library credentials are not configured", None,
                                "Set API credentials in `.env` or pass `source: local`."))
        else:
            warnings.append("Remote library not queried because API credentials are not configured; showing local Cast only.")

    local_count = sum(len(b["assets"]) for b in local_boards)
    remote_el_count = len((remote_data or {}).get("elements") or ())
    remote_av_count = len((remote_data or {}).get("avatars") or ())
    remote_env_count = len((remote_data or {}).get("environments") or ())
    products = (remote_data or {}).get("products") or ()
    products_count = max(len(products), (remote_data or {}).get("products_total") or 0)

    did = (
        f"cast list: {local_count} local asset(s)"
        + (
            f", {remote_el_count} remote element(s), {remote_av_count} avatar(s), {remote_env_count} environment(s), "
            f"{products_count} product(s)"
            if remote_data is not None
            else ""
        )
    )
    step = agent(
        "cast",
        "Register a new Library asset with `cast` (`action: register`) or link any remote `ref` (`element:<id>`) in `plan`."
        + (" A product has no `ref`: save one of its `image_urls` as a file and keep it (`cast` `action: keep`), and a shot can show it."
           if products else ""),
        args={"action": "register"},
        fill=["name", "kind", "file"],
    )
    out = answer(
        did,
        step,
        warnings=warnings,
        local=local_boards,
        remote=remote_data,
        supported_types=library.supported_types(),
    )
    return v2_next.adapt_answer(out, account_id=account_id)


def _run_register(top: Workspace, scoped: Workspace, account_id: str | None, args: dict) -> dict:
    opts = _opts(args)
    board_id = opts.get("board")
    if not board_id and opts.get("asset"):
        known = files.board_ids(scoped)
        if len(known) == 1:
            board_id = known[0]
    local_asset_rec = files.asset(scoped, board_id, opts["asset"]) if (board_id and opts.get("asset")) else None
    if local_asset_rec is not None:
        if not opts.get("name") and local_asset_rec.get("name"):
            opts["name"] = local_asset_rec["name"]
        if not (opts.get("element_type") or opts.get("kind")) and local_asset_rec.get("kind"):
            opts["kind"] = local_asset_rec["kind"]
    if not opts.get("name"):
        raise Refused(fault("shape", "name", "`cast` register requires `name`", None, "Provide `name` (or an existing local `asset` id)."))
    asset_type = opts.get("element_type") or opts.get("kind")
    if not asset_type:
        raise Refused(fault("shape", "kind", "`cast` register requires `kind` (or `payload.element_type`)", None,
                            "Provide `kind` (or an existing local `asset` id)."))

    file_paths = _resolve_input_files(scoped, opts, board_id)
    creative_ids = list(opts.get("creative_ids") or ())
    train_avatar = bool(opts.get("train_avatar", False))
    rights_attested = bool(opts.get("rights_attested", False))

    # If the user already recorded local self-consent in `people/<person>.json`, honor it as attested rights.
    if train_avatar and not rights_attested and opts.get("person"):
        rec = files.person(scoped, opts["person"])
        if rec and rec.get("withdrawn") is None and rec.get("self") is True and rec.get("adult") is True and "face" in (rec.get("covers") or ()):
            rights_attested = True

    reg_kwargs = {
        "name": opts["name"],
        "element_type": asset_type,
        "files": file_paths,
        "creative_ids": creative_ids,
        "label": opts.get("label"),
        "description": opts.get("description"),
        "element_id": opts.get("element_id"),
        "owner_element_id": opts.get("owner_element_id"),
        "avatar_id": opts.get("avatar_id"),
        "train_avatar": train_avatar,
        "gender": opts.get("gender"),
        "rights_attested": rights_attested,
        "category": opts.get("category"),
        "also_create_element": opts.get("also_create_element", True),
    }

    wait_s = opts.get("wait_s") or 0
    if isinstance(wait_s, bool) or not isinstance(wait_s, (int, float)) or not wait_s >= 0:
        raise Refused(fault("shape", "payload.wait_s", "`wait_s` is a number of seconds, 25 at most", wait_s, "Leave it out, or give such a number."))
    if train_avatar and account_id is None and (known := accounts.ids(top)):   # it costs money, so it belongs to one of them and to its budget
        raise Refused(fault("reference", "account", "the training of an avatar is paid by an account of this workspace", None, f"Set `account` to one of: {', '.join(known)}.", allowed=known))

    try:
        est = library.preview_register(**reg_kwargs)
    except providers.Refused as exc:
        raise Refused(fault("shape", "register", str(exc), None,
                            "Fix the parameters or files and run `cast` `register` again.")) from None

    warnings: list[str] = []
    approve = args.get("approve")
    if not est.get("free"):
        if account_id and not approve:
            auto, auto_warns = scope.auto_approve(top, account_id, est, None)
            if auto is not None:
                approve = auto
                warnings.extend(auto_warns)
        if not approve or approve.get("estimate") != est["digest"]:
            if approve:
                err = [jobs.wrong_yes(approve.get("estimate", ""), est["digest"])]
                did = "cast register: nothing spent; approval names another estimate"
            else:
                err = []
                did = "cast register: nothing spent; approval is needed for avatar training"
            step = person(
                f"Training an avatar for `{opts['name']}` costs {jobs.dollars(est['total_usd'])} ({est['credits']:g} credits). {est['note']} Confirm to proceed.",
                tool="cast",
                args={k: v for k, v in args.items() if k != "approve"},
                fill=["approve"],
            )
            out = answer(did, step, errors=err, warnings=warnings, estimate=est)
            return v2_next.adapt_answer(out, account_id=account_id)
        if "how" not in approve:
            jobs.check_approval_said(approve.get("said"), est)
        if approve.get("ceiling_usd") is not None and float(approve["ceiling_usd"]) + 1e-9 < float(est.get("total_usd") or 0.0):
            raise Refused(fault(
                "money", "approve.ceiling_usd",
                "approved ceiling must cover the estimated cost",
                approve.get("ceiling_usd"),
                f"Raise `approve.ceiling_usd` to at least {est['total_usd']:.4f} or omit it.",
            ))

    held = None if est.get("free") else jobs.hold_beside(scoped, f"avatar training: {opts['name']}", float(est["total_usd"]), est["digest"])
    try:
        registered = library.register_asset(
            **reg_kwargs,
            voice_id=opts.get("voice_id"),
            wait_s=int(wait_s),
            **({"told": est["rows"][0]} if not est.get("free") else {}),
        )
    except Exception as exc:
        paid = getattr(exc, "paid", False if isinstance(exc, providers.Refused) else None)
        jobs.settle_beside(scoped, held, None if paid is None else float(est.get("total_usd") or 0.0) if paid else 0.0)
        if not isinstance(exc, providers.Refused):
            raise
        raise Refused(fault("provider", "register", str(exc), None,
                            "Adjust the request parameters or credentials and retry `cast` `register`.")) from None
    if held:
        jobs.settle_beside(scoped, held, float(est["total_usd"]))

    written: list[str] = []
    if board_id and opts.get("asset") and files.asset(scoped, board_id, opts["asset"]) is not None:
        el = registered.get("element") or {}
        av = registered.get("avatar") or {}
        env_rec = registered.get("environment") or {}
        link_payload = {
            "workspace_id": registered.get("workspace_id"),
            **({"element_id": el.get("id"), "ref": el.get("ref"), "mention": el.get("mention"), "type": el.get("type")} if el else {}),
            **({"avatar_id": av.get("id"), "avatar_ref": av.get("ref"), "seedance_asset_uri": av.get("seedance_asset_uri"), "seedance_ready": av.get("seedance_ready")} if av else {}),
            **({"environment_id": env_rec.get("id")} if env_rec else {}),
        }
        link_path = _remote_link_file(scoped, board_id, opts["asset"])
        scoped.write(link_path, json.dumps(link_payload, indent=2, ensure_ascii=False) + "\n")
        written.append(scoped.rel(link_path))

    el = registered.get("element")
    av = registered.get("avatar")
    env_rec = registered.get("environment")

    if av and av.get("training_status") not in ("ready", "failed") and not av.get("seedance_ready"):
        step = agent(
            "cast",
            "Avatar training is still running. Poll `cast` (`action: avatar_status`) until `seedance_ready` is true.",
            args={"action": "avatar_status", "payload": {"avatar_id": av["id"], "wait_s": 20}},
        )
    elif el:
        step = agent(
            "plan",
            f"Asset `{el['name']}` is ready (`{el['ref']}`). Pass `element_refs: [\"{el['ref']}\"]` and mention `{el['mention']}` in your prompt.",
            args={"action": "check"},
            fill=["plan"],
        )
    else:
        step = agent("cast", "Environment registered in the Library. List all assets with `cast` (`action: list`).", args={"action": "list"})

    parts = []
    if el:
        parts.append(f"element `{el['ref']}` ({el['type']}, mention `{el['mention']}`)")
    if av:
        parts.append(f"avatar `{av['ref']}` (status={av['training_status']}, seedance_ready={av['seedance_ready']})")
    if env_rec:
        parts.append(f"environment #{env_rec['id']}")
    did = "cast register: registered " + ", ".join(parts)
    out = answer(did, step, warnings=warnings, files=written, **registered)
    return v2_next.adapt_answer(out, account_id=account_id)


def _run_avatar_status(top: Workspace, scoped: Workspace, account_id: str | None, args: dict) -> dict:
    opts = _opts(args)
    if not opts.get("avatar_id"):
        raise Refused(fault("shape", "avatar_id", "`cast` avatar_status requires `payload.avatar_id`", None, "Provide `payload: {avatar_id: <id>}`."))
    try:
        res = library.check_avatar(opts["avatar_id"], wait_s=int(opts.get("wait_s") or 0))
    except providers.Refused as exc:
        raise Refused(fault("provider", "avatar_id", str(exc), opts["avatar_id"], "Verify `avatar_id` and credentials.")) from None

    av = res["avatar"]
    if res["running"]:
        step = agent(
            "cast",
            f"Avatar `{av['ref']}` is still `{av['training_status']}`. Call `cast` (`action: avatar_status`) again to wait.",
            args={"action": "avatar_status", "payload": {"avatar_id": av["id"], "wait_s": 20}},
        )
    elif res["failed"]:
        step = person(
            f"Avatar `{av['ref']}` failed: {av.get('error_message') or 'unknown error'}. Check the source photo and retry if needed.",
            tool="cast",
            args={"action": "list", "payload": {"source": "remote"}},
        )
    else:
        step = agent(
            "plan",
            f"Avatar `{av['ref']}` is ready (`seedance_ready={av['seedance_ready']}`). Link its Element (`element:<id>`) or `{av['ref']}` in `plan`.",
            args={"action": "check"},
            fill=["plan"],
        )

    did = (
        f"cast avatar_status: avatar `{av['ref']}` is {av['training_status']}"
        + (f" ({av['seedance_asset_uri']})" if av.get("seedance_asset_uri") else "")
    )
    out = answer(did, step, **res)
    return v2_next.adapt_answer(out, account_id=account_id)


def run(ws: Workspace, args: dict) -> dict:
    action = args["action"]
    top = ws.top

    if action == "list":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        return _run_list(top, scoped, account_id, args)

    if action == "register":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        return _run_register(top, scoped, account_id, args)

    if action == "avatar_status":
        scoped, account_id = scope.resolve(top, args, require_account=False)
        return _run_avatar_status(top, scoped, account_id, args)

    if action == "consent":
        is_publisher = args.get("rights") == "publisher"
        req_fields = ("person", "name", "statement", "adult") if is_publisher else ("person", "name", "statement", "self", "adult")
        for req in req_fields:
            if req not in args:
                raise Refused(fault("shape", req, f"`cast` consent requires `{req}`", None, f"Provide `{req}`."))
        scoped, account_id = scope.resolve(top, args, require_account=False)
        consent_args = {
            k: args[k]
            for k in ("person", "name", "statement", "self", "adult", "covers", "rights", "source_url", "scope")
            if k in args
        }
        if is_publisher and "self" not in consent_args:
            consent_args["self"] = False
        out = person_ops.add(scoped, consent_args)
        return v2_next.adapt_answer(out, account_id=account_id)

    scoped, account_id = scope.resolve(top, args, require_account=False)
    board_id = args.get("board")
    if not board_id:
        known = files.board_ids(scoped)
        if len(known) == 1:
            board_id = known[0]
        else:
            fix = f"Set `board` to one of: {', '.join(known)}." if known else "Create or fork a board first with `style`."
            raise Refused(fault("shape", "board", "`cast` requires `board`", None, fix, allowed=known))

    if action == "add_ref":
        if not args.get("files"):
            raise Refused(fault("shape", "files", "`cast` add_ref requires `files`", None, "Pass one or more picture file paths in `files`."))
        add_args = {k: args[k] for k in ("files", "rights", "note", "shows") if k in args}
        add_args["board"] = board_id
        out = board_ops.add(scoped, add_args)
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "draw":
        if not args.get("asset"):
            raise Refused(fault("shape", "asset", "`cast` draw requires `asset`", None, "Provide the asset id in `asset`."))
        draw_args = {k: args[k] for k in ("asset", "kind", "name", "what", "signature", "sheet_notes", "real", "person", "model", "approve") if k in args}
        draw_args["board"] = board_id
        out = board_ops.draw(scoped, draw_args)
        if account_id and not draw_args.get("approve") and out.get("ok") and isinstance(out.get("estimate"), dict):
            auto, auto_warnings = scope.auto_approve(top, account_id, out["estimate"], None)
            if auto is not None:
                out = board_ops.draw(scoped, {**draw_args, "approve": auto})
                out["warnings"] = list(out.get("warnings") or []) + auto_warnings
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "keep" and "voice" in (args.get("payload") or {}):
        if not args.get("asset"):
            raise Refused(fault("shape", "asset", "a Voice Sample belongs to a Cast member", None, "Name the member in `asset`."))
        out = voices.keep(scoped, {**{k: args[k] for k in ("asset", "rights", "person", "real", "approve") if k in args}, "board": board_id, "voice": args["payload"]["voice"]})
        return v2_next.adapt_answer(out, account_id=account_id)

    if action == "keep":
        for req in ("asset", "file", "name", "what", "rights"):
            if req not in args:
                raise Refused(fault("shape", req, f"`cast` keep requires `{req}`", None, f"Provide `{req}`."))
        keep_args = {k: args[k] for k in ("asset", "file", "name", "what", "rights", "note") if k in args}
        keep_args["board"] = board_id
        out = board_ops.keep(scoped, keep_args)
        return v2_next.adapt_answer(out, account_id=account_id)

    raise Refused(fault("shape", "action", "unknown cast action", action,
                        "Use one of: add_ref, draw, keep, consent, list, register, avatar_status."))
