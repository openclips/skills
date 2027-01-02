"""Step `context`: progressive-disclosure overview of Workspace, Accounts, Memory, Catalog, and status."""
from __future__ import annotations

import json

from adapters import env as adapter_env, library
from core import accounts, agent_tools, catalog, data, files, films, jobs, memory, perf, plans, research, scope, v2_next, where
from core.answer import KEYS, agent, answer
from core.workspace import Workspace


def _video_lab_spent(top: Workspace, account_id: str) -> float:
    """Sum durable paid Video Lab ledger entries for one Account. They are a part of what was paid without a job."""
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


WALLET_HOW = ("Call `account` with `action: wallet` for one free read of the workspace that the key is used "
              "with and the credits that it can spend there.")


def _wallet() -> dict:
    """The `wallet` block of a `context` answer: how the charged workspace is chosen, which
    credits a key spends, and how to check them. `context` itself never opens the network, so
    it stays instant and works offline; the live read is `account` (`action: wallet`)."""
    hint = library.wallet_hint()
    return {**hint, "how": WALLET_HOW} if hint.get("key_configured") else hint


def _capabilities_summary(providers: dict, engines: dict, media_tools: dict) -> dict:
    """Return a concise, single-key-friendly capability summary with zero hardcoded provider names."""
    registry = data.registry()
    reg_tasks = registry.get("tasks") or {}
    models = registry.get("models") or {}
    default_clip_model = (reg_tasks.get("clip.make") or {}).get("default")
    clip_prov = str((models.get(default_clip_model) or {}).get("provider") or "")
    learn_model = (reg_tasks.get("style.learn") or {}).get("default")
    learn_prov = str((models.get(learn_model) or {}).get("provider") or "")
    primary_gen_ready = bool(clip_prov and (providers.get(clip_prov) or {}).get("ready"))
    layer2_ready = bool(learn_prov and (providers.get(learn_prov) or {}).get("ready"))
    host_native = bool((reg_tasks.get("style.learn") or {}).get("host_native"))
    primary = next((e for e in engines.values() if not e.get("optional")), {})
    ffmpeg_ok = bool((media_tools or {}).get("ok"))
    fixes = [s["fix"] for s in (primary, media_tools) if not (s.get("ready") or s.get("ok")) and s.get("fix")]
    ytdlp_ok = bool(((media_tools or {}).get("yt_dlp") or {}).get("ok"))
    generation: dict = {
        "ready": primary_gen_ready,
        "note": f"Key configuration only. Access and credits have not been checked. {WALLET_HOW}"
                if primary_gen_ready else "Key configuration only. Access and credits have not been checked.",
    }
    return {
        "offline_examples": {
            "ready": True,
            "export_opening": {
                "tool": "style", "args": {"action": "show", "timing": {"first": 3, "fps": 30}},
                "note": "Add the source account and board. Set first to the requested beat count. Use timing {} "
                        "for all beats. Share only manner_patch.",
            },
            "compare_animation_prices": {
                "tool": "plan", "args": {"action": "route", "plan": {
                    "mode": "animation", "seconds": 5, "resolution": "720p", "audio_mode": "native"}},
                "note": "Use the requested duration, resolution, shape and sound. For a separate future shot "
                        "omit the current Board, edit and items. Returns dated list prices only.",
            },
        },
        "ai_generation": generation,
        **({"agent_tools": {
            "commands": {row["command"]: row["summary"] for row in single},
            "free_on_this_computer": agent_tools.free_ones(),
            "note": f"One thing done to one file. Run `{agent_tools.PROGRAM} <command> --help` in a shell. They are no MCP tools: "
                    f"without a shell use the hosted server at {agent_tools.HOSTED}.",
        }} if (single := agent_tools.rows()) else {}),
        "local_render": {
            "ready": bool(primary.get("ready") and ffmpeg_ok),
            "note": "Checks local tools. A completed build confirms rendering.",
            **({"fix": " ".join(fixes)} if fixes else {}),
        },
        "local_telemetry_and_vision_qa": {"ready": ffmpeg_ok, "note": "$0.00 local telemetry + 4-fps contact sheets + local spectral Audio DNA (no extra keys)."},
        "remote_url_download": {"ready": ytdlp_ok, "note": "Requires `yt-dlp` for remote URLs; local MP4 files work without it."},
        "host_agent_review": {
            "ready": host_native,
            "note": "$0.00, no extra key: the calling agent reads References itself (`style` `action: learn` with "
                    "`style_parts`) and checks finished outputs itself from the files that `render` lists.",
        },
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
        for part in (jobs.money(sub_jobs), jobs.beside_money(sub)):
            for key in totals:
                totals[key] += float(part[key])
    return {k: round(v, 4) for k, v in totals.items()}


def run(ws: Workspace, args: dict) -> dict:
    """The overview, with what the Agent Tools paid at the top of the Workspace (ADR-0017)."""
    out = _overview(ws, args)
    if args.get("board") or args.get("run"):
        return out
    used = agent_tools.records(ws)
    if used:
        paid, before = jobs.money(used), out.get("money") or {}
        out["money"] = {**before, **{key: round(float(before.get(key) or 0.0) + value, 4) for key, value in paid.items()}}
    if waiting := [jobs.brief(job) for job in used if job["state"] in jobs.HELD]:
        out["agent_tools_open"] = waiting
    return {**{key: value for key, value in out.items() if key not in KEYS[2:]}, **{key: out[key] for key in KEYS[2:]}}


def _overview(ws: Workspace, args: dict) -> dict:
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
        wallet = _wallet()
        extra_ctx: dict = {
            "workspace_path": str(top.root),
            "env_paths": adapter_env.search_paths(),
            "providers": provs,
            "engines": engs,
            "media_tools": mtools,
            "wallet": wallet,
            "capabilities": _capabilities_summary(provs, engs, mtools),
        }
        if include_memory:
            extra_ctx["memory_snapshot"] = memory.render_snapshot(top, account_id)
        return v2_next.adapt_answer(raw, account_id=account_id, **extra_ctx)

    acct_list = accounts.list_all(top)
    provs = data.providers_status()
    engs = plans.engines_status()
    mtools = plans.media_tools_status()
    wallet = _wallet()
    extra: dict = {
        "workspace_path": str(top.root),
        "env_paths": adapter_env.search_paths(),
        "accounts": acct_list,
        "providers": provs,
        "engines": engs,
        "media_tools": mtools,
        "wallet": wallet,
        "capabilities": _capabilities_summary(provs, engs, mtools),
    }
    if include_catalog:
        extra["catalog"] = catalog.list_packs()
        if starters := films.rows():     # `style` (`action: fork`, `pack`: the slug) brings one in with all that it was made from
            extra["films"] = starters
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
        if data.video_joins():
            extra["video_joins"] = [{key: join[key] for key in ("join", "what", "when", "sound", "duration_s", "color", "vars")}
                                    for join in map(data.video_join, data.video_joins())]
        sounds = data.sounds()
        if sounds:
            extra["sounds_count"] = len(sounds)
    if include_memory:
        extra["user_memory"] = memory.read_user_memory(top)

    if account_id:
        acct = accounts.get(top, account_id)
        raw = where.status(scoped, {})
        extra["account_record"] = acct
        if left := jobs.budget(scoped):
            extra["budget"] = left
        extra["boards"] = v2_next.adapt_entries(raw.get("boards", []), account_id=account_id)
        extra["runs"] = v2_next.adapt_entries(raw.get("runs", []), account_id=account_id)
        if "money" in raw:
            vl_spent = _video_lab_spent(top, account_id)
            extra["money"] = {**{key: round(float(raw["money"].get(key) or 0.0) + value, 4) for key, value in jobs.beside_money(scoped).items()},
                              **({"video_lab_spent_usd": vl_spent} if vl_spent > 0.0 else {})}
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
            step = agent("style", "This account has no board yet. Start from a finished film in `films` when one is close to what the person "
                         "wants, fork a global pack from `catalog`, or create a fresh board.",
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
