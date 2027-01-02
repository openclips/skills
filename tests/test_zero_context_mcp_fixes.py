"""Offline regression tests for the zero-context MCP audit fixes (P0/P1/P2).

Covers:
1. Strict <= 20,000-char `plan guide` pagination across all video & static formats (even with 13 KB forked Playbooks).
2. Zero-context schema surfacing (`EDIT`, `WIDGETS`, `SOUNDS`, `DIRECTION`, `BLUEPRINT` framing/beats, `STATIC PRESETS`/`VERTICALS`, `logo_pill_bg`).
3. `context` exposing `video_widget_schemas` and `sounds_count` alongside `video_widgets`.
4. Money Gate governance for paid `render` (`critic: true`): free `critic_estimate` pause, explicit `approve`, mismatch refusal, `budget_ceiling`, `auto_approve_under`, and `run.approval.ceiling_usd` carry-over.
5. `$0.00` AI-compose logo cache decoupling when changing `panel.logo_placement`, `panel.logo_pill_bg`, `panel.logo_max_width_pct`, or removing `panel.assets`.
6. Even `480x854` / `854x480` clip sizing (`frames.clip_size`), backward-compatible `480x853` plan check, and `_same_aspect` tolerance.
7. `cast keep` safe remote HTTPS URL intake + SSRF block.
8. `edit.visuals[].speed` structured `unsupported_visual_speed` warning on `plan check`.
9. `video_verify.measure_output` skipping `eyes` on pure full-frame B-roll under `virtual_figure` accounts.
10. `account scout` merging top-level `query` into `payload` and warning when `source` defaults to `agent_ingest`.
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import critic as critic_adapter, face, network, video_engine
from adapters.providers import google as google_provider, openclips_api as oc_provider
from core import data, files, frames, guide, jobs, mcp as core_mcp, measure, timeline, tools, video_verify
from tests import corekit


def _png_bytes(rgb: tuple[int, int, int] = (32, 72, 196), w: int = 400, h: int = 500) -> bytes:
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:, :] = (rgb[2], rgb[1], rgb[0])
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _logo_png() -> bytes:
    canvas = np.zeros((80, 240, 4), dtype=np.uint8)
    canvas[20:60, 20:220] = (228, 84, 52, 255)
    ok, buf = cv2.imencode(".png", canvas)
    assert ok
    return buf.tobytes()


def _setup_static_run(tmp_path: Path, monkeypatch, *, auto_approve_under: float = 0.0, budget_ceiling: float | None = None):
    ws = corekit.stage(tmp_path / "ws")
    acc_args = {"action": "create", "name": "WOW Test", "language": "en", "auto_approve_under": auto_approve_under}
    if budget_ceiling is not None:
        acc_args["budget_ceiling"] = budget_ceiling
    acc = tools.call(ws, "account", acc_args)["account"]
    scoped = ws.for_account(acc)
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "light-editorial-brand"})["board"]["id"]
    logo_path = tmp_path / "logo.png"
    logo_path.write_bytes(_logo_png())
    kept = tools.call(ws, "cast", {
        "action": "keep", "account": acc, "board": board, "asset": "logo",
        "name": "WOW Test Logo", "what": "Brand wordmark logo", "file": str(logo_path), "rights": "mine",
    })
    assert kept["ok"], kept

    plan = {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board,
        "sizes": ["instagram/post-portrait"],
        "items": [
            {
                "id": "hero",
                "job": "image",
                "mode": "compose",
                "preset": "statistics-data",
                "vertical": "saas",
                "shape": "4:5",
                "no_people": True,
                "seen": "Clean architectural split comparison graphic on crisp light alabaster surface.",
                "composition": {
                    "headline": "Land online anywhere",
                    "subline": "177+ countries · Instant setup",
                    "cta": "Get eSIM",
                },
            },
            {
                "id": "p1",
                "job": "panel",
                "refs": ["hero"],
                "assets": ["logo"],
                "logo_placement": "top-right",
            },
        ],
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert chk["ok"], chk["errors"]
    run_id = chk["run"]["id"]

    raw_blob = _png_bytes((240, 244, 248), 960, 1200)
    monkeypatch.setattr(oc_provider, "submit", lambda record, request, folder, told=None: {"creative_id": "c-1", "workspace_id": "1"})

    def _fake_collect(record, handle, dest: Path):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw_blob)
        return {"state": "done", "usage": {"credits": 12}}

    monkeypatch.setattr(oc_provider, "collect", _fake_collect)
    gen_args = {"account": acc, "run": run_id}
    if auto_approve_under <= 0.0:
        gen_args["approve"] = {"estimate": chk["estimate"]["digest"], "said": "yes", "ceiling_usd": 0.15}
    gen = tools.call(ws, "generate", gen_args)
    assert gen["ok"], gen
    if (gen.get("next") or {}).get("tool") == "job":
        job_id = gen["next"]["args"]["job"]
        jobs.run(scoped, job_id)
        tools.call(ws, "job", {"account": acc, "action": "wait", "job": job_id, "wait_s": 5})
        tools.call(ws, "generate", {"account": acc, "run": run_id})

    built = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert built["ok"], built
    return ws, scoped, acc, board, run_id, plan


# --- 1. Guide pagination & zero-context schema discovery -----------------------------------------


def test_guide_pagination_strictly_bounded_and_self_contained(tmp_path: Path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Vela eSIM", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "ugc-handheld-phone"})["board"]["id"]
    patched = tools.call(ws, "style", {
        "action": "patch", "account": acc, "board": board,
        "playbook_mode": "append_section", "section": "Guardrails",
        "new_text": "- Always keep phone UI typography legible above 36px.",
        "reason": "mobile readability guardrail",
    })
    assert patched["ok"], patched

    # Stage a board-local reference_blueprint.json with framing_mode + beat_map
    bp_path = ws.for_account(acc).path("boards", board, "reference_blueprint.json")
    bp_path.write_text(json.dumps({
        "slug": "ugc-handheld-phone",
        "accepted_count": 3,
        "framing_mode": "full_bleed_broll",
        "blueprint": {
            "spoken_wpm_estimate": 175,
            "hook_window_s": 2.2,
            "hook_mechanic": "roaming_sms_interrupt",
            "beat_map": [
                {"t0_s": 0.0, "t1_s": 2.2, "role": "hook"},
                {"t0_s": 2.2, "t1_s": 6.0, "role": "setup"},
            ],
        },
    }), encoding="utf-8")

    # Every part of every video & static format stays strictly <= guide.LIMIT (20,000 chars)
    for fmt in ("short-edit", "long-episode", "social-post", "social-carousel", "social-story"):
        p1 = tools.call(ws, "plan", {"action": "guide", "account": acc, "board": board, "topic": "format", "format": fmt, "part": 1})
        assert p1["ok"], (fmt, p1)
        all_parts = [p1["text"]]
        for part_no in range(2, p1["parts"] + 1):
            pn = tools.call(ws, "plan", {"action": "guide", "account": acc, "board": board, "topic": "format", "format": fmt, "part": part_no})
            assert pn["ok"], (fmt, part_no, pn)
            all_parts.append(pn["text"])
        assert all(len(chunk) <= guide.LIMIT for chunk in all_parts), (fmt, [len(c) for c in all_parts])

        if fmt == "short-edit":
            text1 = all_parts[0]
            for marker in (
                "PLAYBOOK  ",
                "legible above 36px",
                "MANNER    ",
                "DIRECT    ",
                "BLUEPRINT ",
                "framing=full_bleed_broll",
                "beats: 0.0-2.2s hook",
                "EDIT      ",
                "@{name}",
                "video `speed` is 0.25 to 4",
                "window.OpenClipsTimeline.timeline",
                "WIDGETS   ",
                "SOUNDS    ",
                "DIRECTION ",
                "PLAN      ",
            ):
                assert marker.lower() in text1.lower(), f"Missing {marker!r} in short-edit Part 1"
            full_text = "\n".join(all_parts)
            assert "topic: direct" in text1 and "topic: hooks" in text1
            assert "Full active board creative instructions" in full_text

        if fmt == "social-post":
            text1 = all_parts[0]
            for marker in (
                "PLAYBOOK  ",
                "PRESETS   ",
                "logo_pill_bg",
                "STATIC    ",
                "Logo Axis Discipline",
                "Rival Substitution Test",
            ):
                assert marker in text1, f"Missing {marker!r} in social-post Part 1"
            assert "topic: static" in text1

    # Standalone `topic: static` is also strictly bounded and includes the annotated catalog
    st1 = tools.call(ws, "plan", {"action": "guide", "account": acc, "topic": "static", "part": 1})
    assert st1["ok"] and len(st1["text"]) <= guide.LIMIT
    st_all = [st1["text"]] + [
        tools.call(ws, "plan", {"action": "guide", "account": acc, "topic": "static", "part": p})["text"]
        for p in range(2, st1["parts"] + 1)
    ]
    assert all(len(c) <= guide.LIMIT for c in st_all)
    st_joined = "\n".join(st_all)
    assert "STATIC PRESETS  " in st_joined
    assert "STATIC VERTICALS  " in st_joined
    for p_slug in data.static_presets()[:10]:
        assert f"`{p_slug}`" in st_joined

    # MCP contract and start.md stay inside size budgets
    defs = core_mcp.tool_definitions()
    assert len(defs) == 9
    assert len(json.dumps(defs)) < 10_000
    assert len(guide.start(ws)) < 4_096


def test_context_exposes_widget_schemas_and_sounds_count(tmp_path: Path):
    ws = corekit.stage(tmp_path / "ws")
    ctx = tools.call(ws, "context", {})
    assert ctx["ok"], ctx
    assert ctx["video_widgets"] == data.video_widgets()
    assert isinstance(ctx.get("video_widget_schemas"), list)
    assert [w["widget"] for w in ctx["video_widget_schemas"]] == data.video_widgets()
    for w in ctx["video_widget_schemas"]:
        assert w["title"] and w["what"] and isinstance(w.get("vars"), dict) and w["vars"]
    assert ctx["sounds_count"] == len(data.sounds()) and ctx["sounds_count"] >= 40


# --- 2. Paid `render` (`critic: true`) Money Gate governance -------------------------------------


def test_render_critic_money_gate_pause_approve_ceiling_and_budget(tmp_path: Path, monkeypatch):
    ws, scoped, acc, _board, run_id, _plan = _setup_static_run(tmp_path, monkeypatch, auto_approve_under=0.0)

    critic_calls: list[int] = []

    def _fake_analyze(paths, *, system, prompt, schema, record=None, model="gemini-4-argon", max_tokens=4096, thinking="low"):
        critic_calls.append(1)
        return {
            "answer": {
                "headline_seen": "Land online anywhere",
                "subline_seen": "177+ countries · Instant setup",
                "cta_seen": "Get eSIM",
                "domain_seen": "",
                "price_seen": "",
                "steps_seen": [],
                "all_text_seen": ["Land online anywhere", "Get eSIM"],
                "logo_present": True,
                "logo_matches_reference": True,
                "added_logo": False,
                "duplicate_text": False,
                "garbled_or_misspelled_text": False,
                "missing_diacritics": False,
                "text_over_product": False,
                "anatomy_ok": True,
                "person_framing_ok": True,
                "logo_collision": False,
                "logo_over_person": False,
                "logo_aligned_with_layout": True,
                "product_present": True,
                "product_is_hero": True,
                "surface_text_clean": True,
                "ad_fills_frame": True,
                "other_brand_shown": False,
                "software_as_object": False,
                "invented_screen_text": False,
                "scene_matches_brand": True,
                "craft_score": 93.0,
                "defects": [],
                "fix_suggestion": "",
            },
            "usage": {"in": 1800, "out": 200},
            "usd": 0.011,
            "finish": "STOP",
        }

    monkeypatch.setattr(google_provider, "analyze_images", _fake_analyze)

    # 1. Calling `render` (`critic: true`) without approval -> $0 spent, returns free estimate & person gate
    gated = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "verify", "critic": True})
    assert gated["ok"] is True
    assert gated.get("critic_gated") is True
    assert "critic" not in gated
    assert gated["usd"] == 0.0
    assert critic_calls == []
    est = gated["critic_estimate"]
    assert est["digest"] and est["to_pay_usd"] > 0.0 and len(est["leaves"]) >= 1
    assert gated["next"]["who"] == "person"
    assert gated["next"]["tool"] == "render"
    assert gated["next"]["args"]["approve"]["estimate"] == est["digest"]

    # 2. `action: both` also builds & verifies for free and pauses before paying Critic
    gated_both = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both", "critic": True})
    assert gated_both["ok"] is True and gated_both.get("critic_gated") is True
    assert critic_calls == []

    # 3. Wrong approval digest -> refused cleanly without spending
    bad_app = tools.call(ws, "render", {
        "account": acc, "run": run_id, "action": "verify", "critic": True,
        "approve": {"estimate": "0000000000000000", "said": "yes"},
    })
    assert bad_app["ok"] is False
    assert any(e.get("class") == "approval" for e in bad_app["errors"])
    assert critic_calls == []

    # 4. Matching approval digest -> executes Critic!
    ok_res = tools.call(ws, "render", {
        "account": acc, "run": run_id, "action": "verify", "critic": True,
        "approve": {"estimate": est["digest"], "said": "yes, run critic (yes, do it)"},
    })
    assert ok_res["ok"] is True and "critic" in ok_res and not ok_res.get("critic_gated")
    assert len(critic_calls) == 1
    assert ok_res["usd"] == pytest.approx(0.011)

    # 5. Account `budget_ceiling` below critic estimate -> refused with budget fault
    tools.call(ws, "account", {"action": "update", "account": acc, "budget_ceiling": 0.001})
    over = tools.call(ws, "render", {
        "account": acc, "run": run_id, "action": "verify", "critic": True,
        "approve": {"estimate": est["digest"], "said": "yes"},
    })
    assert over["ok"] is False
    assert any(e.get("class") == "budget" for e in over["errors"])
    assert len(critic_calls) == 1

    # 6. Account `auto_approve_under` covering critic cost -> auto-approves without prompting
    tools.call(ws, "account", {"action": "update", "account": acc, "budget_ceiling": 5.0, "auto_approve_under": 1.0})
    auto_res = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "verify", "critic": True})
    assert auto_res["ok"] is True and "critic" in auto_res and not auto_res.get("critic_gated")
    assert len(critic_calls) == 2

    # 7. Active Run explicit `approval.ceiling_usd` carry-over covers Critic when `auto_approve_under == 0`
    tools.call(ws, "account", {"action": "update", "account": acc, "auto_approve_under": 0.0})
    run_rec = files.run(scoped, run_id)
    run_rec["approval"] = {
        "plan": files.digest(files.plan(scoped, run_id)),
        "board": run_rec["estimate"]["board"],
        "ceiling_usd": 2.0,
        "explicit_ceiling": True,
        "said": "approved up to $2",
        "by": "user",
        "at": "2026-12-08T00:00:00Z",
    }
    files.save_run(scoped, run_rec)
    carry_res = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "verify", "critic": True})
    assert carry_res["ok"] is True and "critic" in carry_res and not carry_res.get("critic_gated")
    assert len(critic_calls) == 3
    assert any("ceiling" in w.lower() for w in carry_res["warnings"])


# --- 3. AI-compose logo cache decoupling ($0 re-composite) ---------------------------------------


def test_compose_logo_cache_decoupling_zero_dollar_recomposite(tmp_path: Path, monkeypatch):
    ws, scoped, acc, _board, run_id, plan = _setup_static_run(tmp_path, monkeypatch, auto_approve_under=0.0)

    # (a) Move panel.logo_placement from top-right -> bottom-left -> $0.00!
    plan_moved = {
        **plan,
        "items": [plan["items"][0], {**plan["items"][1], "logo_placement": "bottom-left"}],
    }
    chk_moved = tools.call(ws, "plan", {"action": "check", "account": acc, "run": run_id, "plan": plan_moved})
    assert chk_moved["ok"], chk_moved["errors"]
    assert chk_moved["estimate"]["to_pay_usd"] == 0.0
    assert chk_moved["estimate"]["rows"][0]["pays"] is False
    rebuilt_a = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert rebuilt_a["ok"], rebuilt_a
    assert files.run(scoped, run_id)["outputs"][0]["logo"]["placement"]["corner"] == "bottom-left"

    # (b) Add logo_pill_bg + logo_max_width_pct -> $0.00!
    plan_pill = {
        **plan,
        "items": [
            plan["items"][0],
            {**plan["items"][1], "logo_placement": "top-center", "logo_pill_bg": "#0e1325", "logo_max_width_pct": 0.22},
        ],
    }
    chk_pill = tools.call(ws, "plan", {"action": "check", "account": acc, "run": run_id, "plan": plan_pill})
    assert chk_pill["ok"], chk_pill["errors"]
    assert chk_pill["estimate"]["to_pay_usd"] == 0.0
    rebuilt_b = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert rebuilt_b["ok"], rebuilt_b

    # (c) Remove panel.assets entirely (drop logo overlay) -> $0.00!
    panel_no_logo = {k: v for k, v in plan["items"][1].items() if k not in ("assets", "logo_placement")}
    plan_nologo = {**plan, "items": [plan["items"][0], panel_no_logo]}
    chk_nologo = tools.call(ws, "plan", {"action": "check", "account": acc, "run": run_id, "plan": plan_nologo})
    assert chk_nologo["ok"], chk_nologo["errors"]
    assert chk_nologo["estimate"]["to_pay_usd"] == 0.0
    rebuilt_c = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert rebuilt_c["ok"], rebuilt_c
    assert files.run(scoped, run_id)["outputs"][0]["logo"] is None

    # (d) Changing the image item's own composition headline STILL invalidates and bills!
    plan_new_copy = {
        **plan,
        "items": [
            {**plan["items"][0], "composition": {**plan["items"][0]["composition"], "headline": "Totally new headline"}},
            plan["items"][1],
        ],
    }
    chk_new = tools.call(ws, "plan", {"action": "check", "account": acc, "run": run_id, "plan": plan_new_copy})
    assert chk_new["ok"], chk_new["errors"]
    assert chk_new["estimate"]["to_pay_usd"] > 0.0
    assert chk_new["estimate"]["rows"][0]["pays"] is True


# --- 4. Even 480x854 sizing & aspect tolerance ---------------------------------------------------


def test_even_480p_clip_size_and_aspect_ratio_alignment(tmp_path: Path):
    assert frames.clip_size("9:16", "480p") == "480x854"
    assert frames.clip_size("16:9", "480p") == "854x480"
    assert frames.clip_size("9:16", "720p") == "720x1280"
    assert frames.clip_size("9:16", "1080p") == "1080x1920"
    assert timeline._same_aspect("480:854", "9:16") is True
    assert timeline._same_aspect("240:427", "9:16") is True

    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Size Check", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
    for sz in ("480x854", "480x853"):
        plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": [sz],
            "items": [{
                "id": "c1", "job": "video", "seconds": 5, "shape": "9:16", "resolution": "480p",
                "shots": [{"seconds": 5, "seen": "A sunlit coastal ferry docks gently at the pier."}],
            }],
        }
        res = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert res["ok"], (sz, res["errors"])


# --- 5. `cast keep` remote HTTPS URL intake + SSRF protection ------------------------------------


def test_cast_keep_remote_https_url_and_ssrf_block(tmp_path: Path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "URL Brand", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]

    # Unsafe loopback / private / HTTP URLs are refused cleanly with `network` fault
    for bad_url in ("http://127.0.0.1/logo.png", "https://127.0.0.1/logo.png", "https://169.254.169.254/latest"):
        blocked = tools.call(ws, "cast", {
            "action": "keep", "account": acc, "board": board, "asset": "logo-bad",
            "name": "Bad Logo", "what": "Blocked", "file": bad_url, "rights": "mine",
        })
        assert blocked["ok"] is False
        assert any(e.get("class") == "network" for e in blocked["errors"]), (bad_url, blocked)

    # Safe public HTTPS URL fetched via `adapters.network.fetch` succeeds cleanly
    seen_urls: list[tuple[str, bool]] = []

    def _fake_fetch(url: str, *, resolve_dns: bool = False) -> bytes:
        seen_urls.append((url, resolve_dns))
        return _logo_png()

    monkeypatch.setattr(network, "fetch", _fake_fetch)
    kept = tools.call(ws, "cast", {
        "action": "keep", "account": acc, "board": board, "asset": "logo",
        "name": "Remote Logo", "what": "Brand logo from website",
        "file": "https://cdn.example.com/assets/logo.png", "rights": "mine",
    })
    assert kept["ok"], kept
    assert seen_urls == [("https://cdn.example.com/assets/logo.png", True)]


# --- 6. `edit.visuals[].speed` validation (now supported 0.25..4.0 via FFmpeg retiming) ----------


def test_edit_visuals_speed_emits_warning_only_when_out_of_range(tmp_path: Path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Speed Warn", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
    plan_ok = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["instagram/reel"],
        "items": [{
            "id": "c1", "job": "video", "seconds": 5, "shape": "9:16", "resolution": "480p",
            "shots": [{"seconds": 5, "seen": "Traveler walks through airport arrivals hall."}],
        }],
        "edit": {
            "fps": 30,
            "visuals": [{"source": "c1", "framing": "full", "at": 0.0, "duration_s": 3.0, "speed": 1.6}],
        },
    }
    res_ok = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_ok})
    assert res_ok["ok"], res_ok["errors"]
    codes_ok = [w.get("code") for w in res_ok["warnings"] if isinstance(w, dict)]
    assert "unsupported_visual_speed" not in codes_ok and "invalid_visual_speed" not in codes_ok

    plan_bad = {
        **plan_ok,
        "edit": {
            "fps": 30,
            "visuals": [{"source": "c1", "framing": "full", "at": 0.0, "duration_s": 3.0, "speed": 9.5}],
        },
    }
    res_bad = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_bad})
    assert not res_bad["ok"] or any(isinstance(w, dict) and w.get("code") == "invalid_visual_speed" for w in res_bad["warnings"])


# --- 7. `video_verify` skips `eyes` on pure full-frame B-roll ------------------------------------


def test_video_verify_skips_eyes_on_pure_full_broll_under_virtual_figure_account(tmp_path: Path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    run_id = ws.mint("runs", "r")
    out_mp4 = ws.path("runs", run_id, "out", "film-instagram-reel.mp4")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    out_mp4.write_bytes(corekit.mp4(6.0, 1080, 1920))

    monkeypatch.setattr(video_engine, "measure_video", lambda path, **_kw: {
        "width": 1080, "height": 1920, "fps": 30.0, "duration_s": 6.0,
        "has_audio": True, "integrated_lufs": -14.0, "true_peak_db": -1.5,
        "black_spans": [], "dim_spans": [], "scene_cuts": [], "bytes": out_mp4.stat().st_size,
    })
    monkeypatch.setattr(face, "available", lambda: True)
    eye_calls: list[dict] = []
    monkeypatch.setattr(face, "audit_video_eyes", lambda path, **kw: eye_calls.append(kw) or {
        "sampled": 10, "detected": 10, "outside_frames": 8, "min_eye_ratio": 0.19, "max_eye_ratio": 0.49, "ok": False,
    })

    rec = {"id": "film-instagram-reel", "size": "instagram/reel", "file": "out/film-instagram-reel.mp4"}

    # Pure narrative full-frame B-roll under a `virtual_figure` account (even with compiler default layout="split-top",
    # when presenter.source and presenter.framing are absent and all visuals are framing="full") -> skips `eyes`
    tl_broll = {
        "duration_s": 6.0,
        "presenter": {"mode": "virtual_figure", "layout": "split-top", "eye_band": [0.28, 0.37]},
        "tracks": {
            "visuals": [
                {"id": "v1", "framing": "full", "start": 0.0, "end": 3.0},
                {"id": "v2", "framing": "full", "start": 3.0, "end": 6.0},
            ],
            "audio": {}, "beats": [], "captions": [], "end_card": {},
        },
        "diagnostics": {},
    }
    rows_b, _, _, _ = video_verify.measure_output(ws, run_id, rec, timeline_doc=tl_broll)
    assert not [r for r in rows_b if r["check"] == "eyes"]
    assert eye_calls == []

    # Same account with explicit `presenter.source` (or no full-frame visuals override) -> STILL audits `eyes`!
    tl_pres = {**tl_broll, "presenter": {"mode": "virtual_figure", "layout": "split-top", "source": f"runs/{run_id}/raw/host.mp4", "eye_band": [0.28, 0.37]}}
    rows_p, _, _, _ = video_verify.measure_output(ws, run_id, rec, timeline_doc=tl_pres)
    assert len([r for r in rows_p if r["check"] == "eyes"]) == 1
    assert len(eye_calls) == 1


# --- 8. `account scout` top-level `query` ergonomics ---------------------------------------------


def test_account_scout_top_level_query_merge_and_source_hint(tmp_path: Path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Scout Brand", "language": "en"})["account"]

    # Passing top-level `query` without `payload` merges cleanly and warns about default `agent_ingest` vs `yt_free`
    est_res = tools.call(ws, "account", {
        "action": "scout", "account": acc, "sub_action": "estimate", "query": "travel esim roaming",
    })
    assert est_res["ok"], est_res
    assert est_res["estimate"]["source"] == "agent_ingest"
    assert est_res["estimate"]["query_spec"]["query"] == "travel esim roaming"
    assert any("yt_free" in w and "agent_ingest" in w for w in est_res["warnings"]), est_res["warnings"]

    # Passing explicit `payload.source: "yt_free"` with top-level `query` produces no default-source warning
    est_yt = tools.call(ws, "account", {
        "action": "scout", "account": acc, "sub_action": "estimate",
        "query": "travel esim roaming", "payload": {"source": "yt_free"},
    })
    assert est_yt["ok"], est_yt
    assert est_yt["estimate"]["source"] == "yt_free"
    assert est_yt["estimate"]["query_spec"]["query"] == "travel esim roaming"
    assert not any("agent_ingest" in w for w in est_yt["warnings"])


# --- 9. $0 YuNet static text-over-face check & Pre-Verdict Critic physical plausibility ---------


def test_measure_face_collision_catches_text_over_face_and_passes_clear_layout(tmp_path: Path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    run_id = ws.mint("runs", "r")
    scope = f"runs/{run_id}"
    out_path = ws.path(scope, "out", "p1.png")
    still_path = ws.path(scope, "edit", "p1.measure.png")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    still_path.parent.mkdir(parents=True, exist_ok=True)

    # Render a 1200x1500 test image + measured still with `headline` bar at [300, 420, 720, 520] and `ask` at [120, 620, 500, 680]
    fin_bytes = _png_bytes((22, 30, 52), 1200, 1500)
    out_path.write_bytes(fin_bytes)
    still = np.zeros((1500, 1200, 3), dtype=np.uint8)
    still[420:520, 300:720] = (0, 0, 255)    # #ff0000 in BGR -> headline slot
    still[620:680, 120:500] = (0, 255, 0)    # #00ff00 in BGR -> ask slot
    ok, sbuf = cv2.imencode(".png", still)
    assert ok
    still_bytes = sbuf.tobytes()
    still_path.write_bytes(still_bytes)

    rec = {
        "id": "p1-1200x1500",
        "panel": "p1",
        "size": "1200x1500",
        "file": "out/p1.png",
        "sha256": files.sha256(out_path),
        "bytes": len(fin_bytes),
        "width": 1200,
        "height": 1500,
        "engine": "hyperframes",
        "version": "1.0",
        "fonts": [],
        "layout": "over-picture",
        "picture": None,
        "logo": None,
        "measure": {
            "file": "edit/p1.measure.png",
            "sha256": files.sha256(still_path),
            "slots": {
                "headline": {"type": "text", "colour": "#ff0000"},
                "ask": {"type": "text", "colour": "#00ff00"},
            },
        },
        "from": "0" * 64,
        "at": "2026-12-08T00:00:00Z",
    }
    sz = frames.size("1200x1500")
    monkeypatch.setattr(face, "available", lambda: True)

    # 1. Face overlapping `ask` slot -> `face` check FAILS!
    monkeypatch.setattr(
        face, "detect_face_boxes",
        lambda img, **kw: [{"x": 350.0, "y": 540.0, "w": 200.0, "h": 260.0, "eye_y": 645.0, "eye_y_ratio": 0.43, "score": 0.91}],
    )
    rows_bad = measure.rows(ws, scope, rec, sz, None)
    face_bad = [r for r in rows_bad if r["check"] == "face"]
    assert len(face_bad) == 1 and face_bad[0]["status"] == "fail"
    assert "overlaps detected face" in face_bad[0]["got"]

    # 2. Face well below all text slots -> `face` check PASSES!
    monkeypatch.setattr(
        face, "detect_face_boxes",
        lambda img, **kw: [{"x": 620.0, "y": 880.0, "w": 220.0, "h": 280.0, "eye_y": 980.0, "eye_y_ratio": 0.65, "score": 0.94}],
    )
    rows_ok = measure.rows(ws, scope, rec, sz, None)
    face_ok = [r for r in rows_ok if r["check"] == "face"]
    assert len(face_ok) == 1 and face_ok[0]["status"] == "ok"


def test_visual_critic_prompt_audits_physical_plausibility_and_prop_contact():
    prompt = critic_adapter._build_critic_prompt(
        style_slug="ugc-handheld-phone",
        brand_name="Vela eSIM",
        has_reference=False,
    )
    low = prompt.lower()
    assert "physical plausibility" in low
    assert "hand-prop contact" in low
    assert "rolling or gliding by themselves" in low


def test_real_story_motion_graphics_and_anti_ai_slop_guardrails():
    prompt = critic_adapter._build_critic_prompt(
        style_slug="saas-product-demo",
        brand_name="OpenClips",
        has_reference=False,
    )
    low = prompt.lower()
    assert "neon cyan/magenta" in low
    assert "fabricated/made-up saas fluff" in low
    assert "floating glassmorphism buzzword pills" in low

    root = Path(__file__).resolve().parent.parent
    instr = (root / "packs" / "styles" / "saas-product-demo" / "INSTRUCTIONS.md").read_text(encoding="utf-8")
    assert "zero screenshots, screen recordings" not in instr.lower()
    assert "real-story motion graphics" in instr.lower()

    bp = json.loads(
        (root / "packs" / "styles" / "saas-product-demo" / "reference_blueprint.json").read_text(encoding="utf-8")
    )
    slots = {s["slot_id"]: s for s in bp["swappable_slots"]}
    assert slots["slot_ui_flow"]["default_mode"] == "mine"
    assert slots["slot_pain"]["default_mode"] == "mine"

    direct_md = (root / "packs" / "guides" / "direct.md").read_text(encoding="utf-8")
    assert "real-story motion graphics" in direct_md.lower()
    assert "never invented saas dashboards" in direct_md.lower()
    assert "never mention `credits` or `⚡`" in direct_md.lower()

    for slug, slot_id in (
        ("creator-talking-reel", "slot_proof"),
        ("data-news-breakdown", "slot_cards"),
        ("ui-morph-reel", "slot_ui_cards"),
    ):
        pack_bp = json.loads(
            (root / "packs" / "styles" / slug / "reference_blueprint.json").read_text(encoding="utf-8")
        )
        slot_map = {s["slot_id"]: s for s in pack_bp["swappable_slots"]}
        assert slot_map[slot_id]["default_mode"] == "mine", f"{slug}.{slot_id} must default to mine"

    for widget_name, forbidden_hint in (
        ("glass-title.yaml", "never use as floating glassmorphism"),
        ("floating-notification-stack.yaml", "never invent fake stripe"),
        ("ai-chat-exchange.yaml", "never invent fabricated customer"),
        ("stat-counter-roll.yaml", "never invent placeholder metrics"),
    ):
        w_txt = (root / "kit" / "video" / "widgets" / widget_name).read_text(encoding="utf-8").lower()
        assert forbidden_hint in w_txt, widget_name


def test_visual_critic_blocking_defects_and_ai_slop_hard_fail_verify(tmp_path: Path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws_critic_fail")
    acc = tools.call(ws, "account", {"action": "create", "name": "OpenClips", "language": "en", "auto_approve_under": 5.0})["account"]
    scoped = ws.for_account(acc)
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "saas-product-demo"})["board"]["id"]
    run_id = "r_a1b2c3d4"
    run_dir = scoped.path("runs", run_id)
    (run_dir / "out").mkdir(parents=True)
    mp4_path = run_dir / "out" / "film-instagram-reel.mp4"
    mp4_path.write_bytes(b"\x00\x00\x00\x18ftypmp42criticfail")

    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [],
        "edit": {"fps": 30, "beats": []},
    }
    files.save_plan(scoped, run_id, plan)
    files.save_run(scoped, {
        "id": run_id,
        "version": 1,
        "estimate": {"digest": "0" * 64, "plan": files.digest(plan), "board": {"id": board}, "rows": [], "leaves": [], "total_usd": 0.0, "to_pay_usd": 0.0},
        "takes": [],
        "video_outputs": [{
            "id": "film-instagram-reel",
            "size": "instagram/reel",
            "file": "out/film-instagram-reel.mp4",
            "sha256": files.sha256(mp4_path),
            "bytes": len(mp4_path.read_bytes()),
            "width": 1080,
            "height": 1920,
            "duration_s": 12.0,
            "fps": 30,
            "engine": "hyperframes",
            "version": "1.0",
            "reason": "test",
            "fallback": False,
            "timeline": "edit/timeline.json",
            "from": "0" * 64,
            "at": "2026-12-21T00:00:00Z",
        }],
        "outputs": [],
        "by": "local",
        "at": "2026-12-21T00:00:00Z",
    })
    files.save_manifest(scoped, run_id, {"version": 1, "rows": []})

    from core import render_ops

    monkeypatch.setattr(
        video_verify,
        "measure_output",
        lambda *_a, **_kw: ([{"check": "size", "output": "film-instagram-reel", "status": "ok", "got": [1080, 1920], "limit": [1080, 1920], "fix": ""}], [], [], []),
    )

    # 1. Fabricated motion graphics / AI slop flag -> verify MUST return status="fail" and persist critic in report
    monkeypatch.setattr(
        critic_adapter,
        "critique_render",
        lambda *_a, **_kw: {
            "verdict": "regenerate",
            "overall_score": 4.2,
            "ai_slop_detected": True,
            "fabricated_motion_graphics_detected": True,
            "blocking_defects": ["Invented SaaS dashboard with fake checkmarks and neon glow"],
            "local_zero_cost_fixes": [],
            "cost_usd": 0.015,
        },
    )
    out_fail = render_ops.verify(scoped, {"run": run_id, "critic": True, "critic_modes": ["visual"]})
    assert out_fail["ok"] is True
    assert out_fail["status"] == "fail"
    critic_rows = [r for r in out_fail["rows"] if r["check"] == "critic_visual"]
    assert len(critic_rows) == 1 and critic_rows[0]["status"] == "fail"
    assert "Invented SaaS dashboard" in critic_rows[0]["fix"]
    saved_report = files.report(scoped, run_id)
    assert saved_report["status"] == "fail"
    assert saved_report["critic"]["outputs"]["film-instagram-reel"]["visual"]["ai_slop_detected"] is True

    # 2. Clean pass verdict with zero defects -> status="ready"
    monkeypatch.setattr(
        critic_adapter,
        "critique_render",
        lambda *_a, **_kw: {
            "verdict": "pass",
            "overall_score": 8.8,
            "ai_slop_detected": False,
            "fabricated_motion_graphics_detected": False,
            "blocking_defects": [],
            "local_zero_cost_fixes": [],
            "cost_usd": 0.015,
        },
    )
    out_ok = render_ops.verify(scoped, {"run": run_id, "critic": True, "critic_modes": ["visual"]})
    assert out_ok["ok"] is True
    assert out_ok["status"] == "ready"
    assert all(r["status"] == "ok" for r in out_ok["rows"])


