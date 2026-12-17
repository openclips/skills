"""Step `context`: progressive-disclosure overview of Workspace, Accounts, Memory, Catalog, and status."""
from __future__ import annotations

import json

from adapters import env as adapter_env
from core import accounts, catalog, data, files, jobs, memory, perf, plans, research, scope, v2_next, where
from core.answer import agent, answer
from core.workspace import Workspace


def _video_lab_spent(top: Workspace, account_id: str) -> float:
    """Sum durable paid Video Lab ledger entries for one Account."""
    ledger = top.path("accounts", account_id, "video_lab", "ledger.json")
    if not ledger.is_file():
        return 0.0
    try:
        rows = json.loads(ledger.read_text(encoding="utf-8"))
        if not isinstance(rows, list):
            return 0.0
        return round(sum(float(r.get("usd") or 0.0) for r in rows if isinstance(r, dict)), 4)
    except (OSError, ValueError, TypeError):
        return 0.0


def _capabilities_summary(providers: dict, engines: dict, media_tools: dict) -> dict:
    """Return a concise, single-key-friendly capability summary with zero hardcoded provider names."""
    reg_tasks = data.registry().get("tasks") or {}
    default_clip_model = (reg_tasks.get("clip.make") or {}).get("default")
    clip_prov = str((data.model(default_clip_model) or {}).get("provider") or "") if default_clip_model else ""
    learn_model = (reg_tasks.get("style.learn") or {}).get("default")
    learn_prov = str((data.model(learn_model) or {}).get("provider") or "") if learn_model else ""
    primary_gen_ready = bool(clip_prov and (providers.get(clip_prov) or {}).get("ready"))
    layer2_ready = bool(learn_prov and (providers.get(learn_prov) or {}).get("ready"))
    any_engine_ready = any(isinstance(e, dict) and e.get("ready") for e in (engines or {}).values())
    ffmpeg_ok = bool((media_tools or {}).get("ok"))
    ytdlp_ok = bool(((media_tools or {}).get("yt_dlp") or {}).get("ok"))
    return {
        "ai_generation": {"ready": primary_gen_ready, "note": "Single primary key covers image, video, voice, music, SFX, and transcription."},
        "local_render": {"ready": bool(any_engine_ready and ffmpeg_ok)},
        "local_telemetry_and_vision_qa": {"ready": ffmpeg_ok, "note": "$0.00 local telemetry + 4-fps contact sheets + local spectral Audio DNA (no extra keys)."},
        "remote_url_download": {"ready": ytdlp_ok, "note": "Requires `yt-dlp` for remote URLs; local MP4 files work without it."},
        "paid_layer2_review": {"ready": layer2_ready, "note": "Optional; $0 host-agent contact-sheet visual QA works without it."},
    }


def _aggregate_money(top: Workspace, acct_list: list[dict], root_money: dict | None) -> dict:
    """Aggregate spent/held/uncertain USD across root scope and all Account sub-workspaces."""
    totals = {
        "spent_usd": float((root_money or {}).get("spent_usd") or 0.0),
        "held_usd": float((root_money or {}).get("held_usd") or 0.0),
        "uncertain_usd": float((root_money or {}).get("uncertain_usd") or 0.0),
    }
    for acct in acct_list:
        aid = acct.get("id")
        if not isinstance(aid, str) or not aid:
            continue
        sub = top.for_account(aid)
        if not sub.root.is_dir():
            continue
        sub_jobs = [
            rec
            for kind in ("boards", "runs")
            for scope_id in (files.board_ids(sub) if kind == "boards" else files.run_ids(sub))
            for rec in jobs.records(sub, f"{kind}/{scope_id}")
        ]
        sub_m = jobs.money(sub_jobs)
        totals["spent_usd"] += float(sub_m["spent_usd"]) + _video_lab_spent(top, aid)
        totals["held_usd"] += float(sub_m["held_usd"])
        totals["uncertain_usd"] += float(sub_m["uncertain_usd"])
    return {k: round(v, 4) for k, v in totals.items()}


def run(ws: Workspace, args: dict) -> dict:
    """Return compact Workspace/Account context, frozen Memory snapshot, Catalog index, and `next`."""
    top = ws.top
    scoped, account_id = scope.resolve(top, args, require_account=False)
    include_catalog = args.get("include_catalog", True)
    include_memory = args.get("include_memory", True)

    board_id = args.get("board")
    run_id = args.get("run")
    if board_id or run_id:
        raw = where.status(scoped, {k: v for k, v in (("board", board_id), ("run", run_id)) if v})
        provs = data.providers_status()
        engs = plans.engines_status()
        mtools = plans.media_tools_status()
        extra_ctx: dict = {
            "workspace_path": str(top.root),
            "env_paths": adapter_env.search_paths(),
            "providers": provs,
            "engines": engs,
            "media_tools": mtools,
            "capabilities": _capabilities_summary(provs, engs, mtools),
        }
        if include_memory:
            extra_ctx["memory_snapshot"] = memory.render_snapshot(top, account_id)
        return v2_next.adapt_answer(raw, account_id=account_id, **extra_ctx)

    acct_list = accounts.list_all(top)
    provs = data.providers_status()
    engs = plans.engines_status()
    mtools = plans.media_tools_status()
    extra: dict = {
        "workspace_path": str(top.root),
        "env_paths": adapter_env.search_paths(),
        "accounts": acct_list,
        "providers": provs,
        "engines": engs,
        "media_tools": mtools,
        "capabilities": _capabilities_summary(provs, engs, mtools),
    }
    if include_catalog:
        extra["catalog"] = catalog.list_packs()
        presets = data.static_presets()
        verticals = data.static_verticals()
        if presets:
            extra["static_catalog"] = {
                "presets_count": len(presets),
                "verticals_count": len(verticals),
                "presets": presets,
                "verticals": verticals,
                "archetypes": sorted((data.static_archetypes().get("archetype_to_family") or {}).keys()),
            }
        widgets = data.video_widgets()
        if widgets:
            extra["video_widgets"] = widgets
            extra["video_widget_schemas"] = data.video_widget_summaries()
        sounds = data.sounds()
        if sounds:
            extra["sounds_count"] = len(sounds)
    if include_memory:
        extra["user_memory"] = memory.read_user_memory(top)

    if account_id:
        acct = accounts.get(top, account_id)
        raw = where.status(scoped, {})
        extra["account_record"] = acct
        extra["boards"] = v2_next.adapt_entries(raw.get("boards", []), account_id=account_id)
        extra["runs"] = v2_next.adapt_entries(raw.get("runs", []), account_id=account_id)
        if "money" in raw:
            vl_spent = _video_lab_spent(top, account_id)
            if vl_spent > 0.0:
                extra["money"] = {
                    **raw["money"],
                    "spent_usd": round(float(raw["money"].get("spent_usd") or 0.0) + vl_spent, 4),
                    "video_lab_spent_usd": vl_spent,
                }
            else:
                extra["money"] = raw["money"]
        if include_memory:
            extra["account_memory"] = memory.read_account_memory(top, account_id)
            extra["memory_snapshot"] = memory.render_snapshot(top, account_id)
        if top.for_account(account_id).path(research.RESEARCH_DB_FILE).is_file():
            try:
                items_q = research.query_scout_data(top, account_id, kind="items", limit=1)
                voc_q = research.query_scout_data(top, account_id, kind="voc", limit=1)
                approved = research.list_ideas(top, account_id, status="approved", limit=5)
                extra["research_summary"] = {
                    "has_items": items_q["count"] > 0,
                    "has_voc": voc_q["count"] > 0,
                    "approved_ideas": len(approved),
                }
            except Exception:
                pass
        if top.for_account(account_id).path(perf.PERF_DB_FILE).is_file():
            try:
                lb = perf.hook_leaderboard(top, account_id)
                extra["perf_summary"] = {
                    "hook_mechanisms_tracked": len(lb),
                    "top_hook": lb[0] if lb else None,
                }
            except Exception:
                pass
        if not extra["boards"]:
            step = agent("style", "This account has no board yet. Fork a global pack from `catalog` or create a fresh board.",
                         args={"action": "fork", "account": account_id}, fill=["pack"])
        else:
            step = v2_next.adapt(raw["next"], account_id=account_id)
        return answer(f"context: account `{acct['name']}` ({account_id}) has {len(extra['boards'])} board(s) and {len(extra['runs'])} run(s)",
                      step, errors=v2_next.adapt_errors(raw.get("errors", []), account_id=account_id),
                      warnings=raw.get("warnings", []), account=account_id, **extra)

    # Top-level overview (either flat legacy boards or multi-account workspace)
    raw = where.status(top, {})
    extra["boards"] = v2_next.adapt_entries(raw.get("boards", []))
    extra["runs"] = v2_next.adapt_entries(raw.get("runs", []))
    if "money" in raw or acct_list:
        extra["money"] = _aggregate_money(top, acct_list, raw.get("money"))
    if not acct_list and not extra["boards"]:
        step = agent("account", "This workspace has no account yet. Create an account for your channel or brand.",
                     args={"action": "create"}, fill=["name"])
    elif len(acct_list) > 1:
        step = agent("context", "This workspace holds several accounts: name one in `account` to load its memory and boards.",
                     fill=["account"])
    else:
        step = v2_next.adapt(raw["next"])
    did = f"context: {len(acct_list)} account(s), {len(extra['boards'])} board(s), {len(extra['runs'])} run(s)"
    return answer(did, step, errors=v2_next.adapt_errors(raw.get("errors", [])), warnings=raw.get("warnings", []), **extra)
