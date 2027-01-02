"""Offline P2 tests for Viral Clone strategic moats:
1. Deterministic Seam-Gate Linter (`core/seam_gate.py`)
2. Multi-Model Motion-Guided Shot Re-Shoot (`adapters/motion_prep.py`, `core/plans.py`, providers)
3. Batch Viral Variant Factory (`core/variants.py`, `plan` `action: variants`)
4. Eight New Offline Viral Motion Widgets (`kit/video/widgets/`, `adapters/video_engine.py`)
5. Pre-Deconstructed Top-10 Style Pack v2 Recipe Blueprints & 3-tier `core/guide.py` fallback
6. Offline Viral Clone Eval Benchmark Suite (`packs/evals/viral_clone_evals.json`, `tools/eval_packs.py`)
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import host, motion_prep, video_engine
from adapters.providers import byteplus, heygen, openclips_api
from core import accounts, catalog, data, files, plans, seam_gate, tools, variants, workspace
from core.workspace import Workspace
from tools import eval_packs, validate

ROOT = Path(__file__).resolve().parent.parent


def _ws(tmp_path: Path) -> Workspace:
    root = tmp_path / "ws"
    return Workspace(root, host.Local(root))


def _setup_account_board(tmp_path: Path, *, pack: str = "creator-talking-reel", language: str = "en", dialect: str | None = None):
    ws = _ws(tmp_path)
    acc, _ = accounts.create(
        ws,
        name="Brand Studio",
        language=language,
        dialect=dialect,
        presenter_mode="real_person",
    )
    forked = catalog.fork_pack(ws, acc["id"], pack)
    return ws, acc["id"], forked["board"]


def _write_dummy_png(path: Path, color: tuple[int, int, int] = (40, 50, 70), size: tuple[int, int] = (720, 1280)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.zeros((size[1], size[0], 3), dtype=np.uint8)
    arr[:, :] = color
    motion_prep._write_png_rgb(path, arr)
    return path


def _write_dummy_mp4(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 128)
    return path


# --- 1. Deterministic Seam-Gate Linter -----------------------------------------------------------


def test_seam_gate_html_catches_white_flash_cdn_nondet_wobble_noise_and_machine_fonts():
    bad_html = """
    <html>
      <head>
        <link rel="stylesheet" href="https://cdn.example.com/font.css" />
        <style>
          #root { background: transparent; font-family: Arial, sans-serif; }
          .pulse { animation: bob 2s ease infinite; }
        </style>
      </head>
      <body>
        <div id="root"><svg><filter><feTurbulence baseFrequency="0.02" seed="${t}"/></filter></svg></div>
        <script>
          const jitter = Math.random();
          gsap.to(".box", { y: 10, repeat: -1, yoyo: true });
        </script>
      </body>
    </html>
    """
    res = seam_gate.lint_html_scene(bad_html, scene_id="bad_hook")
    assert res["ok"] is False
    codes = {i["code"] for i in res["issues"]}
    assert {
        "seam_transparent_root",
        "seam_external_load",
        "seam_nondeterministic_js",
        "seam_idle_wobble",
        "seam_machine_font",
        "seam_per_frame_noise",
    }.issubset(codes)

    clean_html = """
    <html>
      <style>
        #root { background: var(--paper); color: var(--ink); font-family: var(--display); }
      </style>
      <body><div id="root">Crisp offline frame</div></body>
    </html>
    """
    ok_res = seam_gate.lint_html_scene(clean_html, scene_id="clean_hook")
    assert ok_res["ok"] is True
    assert ok_res["issues"] == []

    # Explicit transparent overlay opt-in is honored
    alpha_html = '<div data-transparent-overlay="true"><style>#root { background: transparent; }</style></div>'
    assert seam_gate.lint_html_scene(alpha_html, scene_id="overlay")["ok"] is True


def test_seam_gate_timeline_checks_dead_gaps_vector_law_and_overlay_collisions():
    bad_tl = {
        "tracks": {
            "visuals": [
                {"id": "clip_a", "start_s": 0.0, "end_s": 3.0},
                {"id": "clip_b", "start_s": 3.08, "end_s": 6.0},
            ],
            "beats": [
                {"id": "s1", "type": "scene", "zone": "top", "start_s": 0.0, "end_s": 2.0,
                 "exit_vector": {"axis": "x", "dir": 1, "ease": "power3.out"}},
                {"id": "s2", "type": "scene", "zone": "top", "start_s": 2.0, "end_s": 4.0,
                 "enter_vector": {"axis": "x", "dir": -1, "ease": "power3.in"}},
                {"id": "s3", "type": "scene", "zone": "top", "start_s": 2.5, "end_s": 4.5},
            ],
        }
    }
    res = seam_gate.lint_timeline_seams(bad_tl)
    assert res["ok"] is False
    codes = {i["code"] for i in res["issues"]}
    assert "seam_dead_gap" in codes
    assert "seam_vector_law" in codes
    assert "seam_overlay_collision" in codes

    # Clean aligned Vector Law + non-overlapping zones + contiguous visuals
    good_tl = {
        "tracks": {
            "visuals": [
                {"id": "clip_a", "start_s": 0.0, "end_s": 3.0},
                {"id": "clip_b", "start_s": 3.0, "end_s": 6.0},
            ],
            "beats": [
                {"id": "s1", "type": "scene", "zone": "top", "start_s": 0.0, "end_s": 2.0,
                 "exit_vector": {"axis": "x", "dir": 1, "ease": "power4.in"}},
                {"id": "s2", "type": "scene", "zone": "bottom", "start_s": 2.0, "end_s": 4.0,
                 "enter_vector": {"axis": "x", "dir": 1, "ease": "power4.out"}},
            ],
        }
    }
    good = seam_gate.lint_timeline_seams(good_tl)
    assert good["ok"] is True
    assert good["issues"] == []


# --- 2. Multi-Model Motion-Guided Shot Re-Shoot --------------------------------------------------


def test_motion_prep_mask_validation_clean_plate_and_carried_text(tmp_path):
    boxes, warns = motion_prep.validate_mask_boxes([[0.15, 0.72, 0.70, 0.10]])
    assert len(boxes) == 1
    assert warns == []

    # Wide full-band mask triggers gesture-safety warning
    _, wide_warns = motion_prep.validate_mask_boxes([[0.02, 0.55, 0.96, 0.35]])
    assert any("mask_box_too_wide" in w for w in wide_warns)

    # Synthetic frame with bright text-like bar inside the mask box
    arr = np.full((180, 320, 3), 24, dtype=np.uint8)
    arr[125:145, 70:250] = 240  # bright white stripe simulating burned-in caption
    # Draw crisp vertical letter-like strokes inside the stripe so Sobel gradient fires
    arr[127:143, 75:245:6] = 10
    src_img = tmp_path / "frame.png"
    motion_prep._write_png_rgb(src_img, arr)

    plate_out = tmp_path / "clean_plate.png"
    res = motion_prep.build_clean_plate(src_img, mask_boxes=[[0.20, 0.68, 0.60, 0.14]], out_png=plate_out)
    assert plate_out.is_file()
    cleaned = cv2.imread(str(plate_out), cv2.IMREAD_COLOR)[:, :, ::-1]
    # Inpainted box should be dramatically closer to the dark surround (24) than the white stripe (240)
    assert float(np.mean(cleaned[128:142, 80:240])) < 60.0

    # Carried text detector catches leaked text vs clean re-shoot
    leaked = motion_prep.check_carried_text_frames([arr], [arr], [[0.20, 0.68, 0.60, 0.14]])
    assert leaked["checked"] is True
    assert leaked["carried_text_detected"] is True

    clean_chk = motion_prep.check_carried_text_frames([cleaned], [arr], [[0.20, 0.68, 0.60, 0.14]])
    assert clean_chk["checked"] is True
    assert clean_chk["carried_text_detected"] is False


def test_plans_motion_guide_consent_firewall_capability_and_provider_prepare(tmp_path):
    ws, acc_id, board_id = _setup_account_board(tmp_path)
    acc_ws = ws.for_account(acc_id)
    ref_mp4 = _write_dummy_mp4(acc_ws.path("boards", board_id, "videos", "primary_reference.mp4"))
    plate_png = _write_dummy_png(acc_ws.path("inbox", "brand_plate.png"))

    # (a) Zero-identity-cloning firewall: video + motion_guide without frame or assets is refused
    bad_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board_id,
        "sizes": ["720x1280"],
        "items": [{
            "id": "shot1",
            "job": "video",
            "model": "openclips-video",
            "seconds": 5,
            "shape": "9:16",
            "resolution": "720p",
            "shots": [{"seconds": 5, "seen": "Brand host points at metric card."}],
            "motion_guide": {"source": f"boards/{board_id}/videos/primary_reference.mp4", "start_s": 0.0, "end_s": 5.0},
        }],
    }
    checked_bad = plans.check(acc_ws, bad_plan)
    assert any(e["class"] == "consent" and "motion_guide" in e["field"] for e in checked_bad["errors"])

    # (b) Model without takes.motion_video (openclips-flux-video at valid 5s/720p) is refused with capable model suggestions
    non_motion_plan = json.loads(json.dumps(bad_plan))
    non_motion_plan["items"][0]["frame"] = "inbox/brand_plate.png"
    non_motion_plan["items"][0]["model"] = "openclips-flux-video"
    checked_nomotion = plans.check(acc_ws, non_motion_plan)
    assert any(e["class"] == "model" and "motion_guide" in e["field"] for e in checked_nomotion["errors"]), checked_nomotion["errors"]

    # (c) Valid motion_guide anchored on brand opening frame + capable model passes and binds video file
    good_plan = json.loads(json.dumps(non_motion_plan))
    good_plan["items"][0]["model"] = "openclips-video"
    good_plan["items"][0]["motion_guide"]["mask_boxes"] = [[0.18, 0.72, 0.64, 0.10]]
    checked_ok = plans.check(acc_ws, good_plan)
    assert checked_ok["errors"] == [], checked_ok["errors"]
    paid_job = checked_ok["paid"][0]["job"]
    assert paid_job["video"]["file"] == f"boards/{board_id}/videos/primary_reference.mp4"
    assert paid_job["motion_guide"]["mask_boxes"] == [[0.18, 0.72, 0.64, 0.10]]

    # (d) Provider prepare() preserves video & motion_guide across openclips_api, byteplus, and heygen
    oc_req = openclips_api.prepare(data.model("openclips-video"), paid_job)
    assert oc_req["video"]["file"] == paid_job["video"]["file"]
    assert oc_req["params"]["motionMaskBoxes"] == [[0.18, 0.72, 0.64, 0.10]]

    bp_req = byteplus.prepare(data.model("seedance-2.5"), paid_job)
    assert any(p.get("type") == "video_url" and p.get("role") == "reference_video" for p in bp_req["content"])

    hg_req = heygen.prepare(
        data.model("heygen-avatar-6"),
        {
            "prompt": "Natural calm delivery",
            "seconds": 5,
            "resolution": "1080p",
            "pictures": [{"file": "inbox/brand_plate.png", "sha256": files.sha256(plate_png)}],
            "audio": {"file": "runs/r_00000001/media/vo.wav", "sha256": "a" * 64},
            "video": paid_job["video"],
            "motion_guide": paid_job["motion_guide"],
        },
    )
    assert hg_req["video"]["file"] == paid_job["video"]["file"]
    assert hg_req["motion_guide"]["source"] == paid_job["video"]["file"]


# --- 3. Batch Viral Variant Factory (`plan` `action: variants`) ----------------------------------


def test_batch_viral_variant_factory_reuses_unchanged_takes_and_lints_bhs_dialect(tmp_path):
    ws, acc_id, board_id = _setup_account_board(tmp_path, language="en")
    acc_ws = ws.for_account(acc_id)

    # Stage a completed source Run with 2 clips + 1 voice + 1 music in manifest.json
    src_run = "r_11223344"
    base_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board_id,
        "language": "en",
        "sizes": ["720x1280"],
        "items": [
            {
                "id": "hook-clip",
                "job": "video",
                "model": "openclips-video",
                "seconds": 4,
                "shape": "9:16",
                "resolution": "720p",
                "shots": [{"seconds": 4, "seen": "Macro close-up of studio dashboard loading live metrics."}],
            },
            {
                "id": "body-clip",
                "job": "video",
                "model": "openclips-video",
                "seconds": 6,
                "shape": "9:16",
                "resolution": "720p",
                "shots": [{"seconds": 6, "seen": "Wide studio desk showing finished timeline preview."}],
            },
            {
                "id": "vo",
                "job": "voice",
                "model": "eleven-v4",
                "language": "en",
                "text": "Stop paying twice for renders. Our cache reuses every body shot automatically.",
            },
            {
                "id": "bgm",
                "job": "music",
                "model": "music-v2.5",
                "seconds": 12,
                "prompt": "Minimal crisp studio pulse with clean bass and no vocals.",
            },
        ],
    }
    files.save_plan(acc_ws, src_run, base_plan)
    media_dir = acc_ws.path("runs", src_run, "media")
    media_dir.mkdir(parents=True, exist_ok=True)
    m_rows = []
    now_ts = workspace.now()
    for iid, job, mdl, ext, usd in [
        ("hook-clip", "video", "openclips-video", ".mp4", 1.40),
        ("body-clip", "video", "openclips-video", ".mp4", 2.10),
        ("vo", "voice", "eleven-v4", ".wav", 0.02),
        ("bgm", "music", "music-v2.5", ".mp3", 0.03),
    ]:
        fpath = media_dir / f"{iid}{ext}"
        fpath.write_bytes(b"RIFF0000" if ext == ".wav" else b"\x00\x00\x00\x18ftypmp42" + b"x" * 64)
        m_rows.append({
            "id": f"{iid}-r1-a",
            "item": iid,
            "job": job,
            "source": "generated",
            "file": f"media/{iid}{ext}",
            "sha256": files.sha256(fpath),
            "bytes": fpath.stat().st_size,
            "width": 720 if job == "video" else None,
            "height": 1280 if job == "video" else None,
            "model": mdl,
            "usd": usd,
            "record": f"jobs/j_{iid.replace('-', '')}.json",
            "from": {"item": "a" * 64, "style": "b" * 64, "assets": {}, "rows": []},
            "at": now_ts,
        })
    files.save_manifest(acc_ws, src_run, {"version": 1, "rows": m_rows})
    checked_base = plans.check(acc_ws, base_plan)
    assert checked_base["errors"] == [], checked_base["errors"]
    src_est = {
        "digest": "0" * 16,
        "plan": checked_base["digest"],
        "board": checked_base["seen"],
        "total_usd": 3.55,
        "to_pay_usd": 0.0,
        "rows": [],
        "leaves": [],
    }
    files.save_run(acc_ws, {"version": 1, "id": src_run, "estimate": src_est, "takes": [], "by": "test", "at": workspace.now()})

    # Dry run via unified 9-tool `plan` (`action: variants`)
    variant_specs = [
        {
            "label": "hook-b-problem-aware",
            "awareness_stage": "problem_aware",
            "item_overrides": {
                "hook-clip": {"shots": [{"seconds": 4, "seen": "Split screen showing slow export progress vs instant finish."}]}
            },
        },
        {
            "label": "localized-cg-ijekavian-leak-check",
            "language": "sr",
            "dialect": "ijekavian",
            "awareness_stage": "solution_aware",
            "voice_text": "Naše rešenje uvek štedi vreme u prvoj sekundi.",
        },
    ]
    dry_out = tools.call(ws, "plan", {
        "action": "variants",
        "account": acc_id,
        "run": src_run,
        "plan": {"variants": variant_specs, "dry_run": True},
    })
    assert dry_out["ok"] is True, dry_out
    assert dry_out["dry_run"] is True
    assert dry_out["valid_variants"] == 2
    assert dry_out["created_runs"] == 0
    assert dry_out["total_saved_usd"] > 0

    v0 = dry_out["variants"][0]
    assert set(v0["reused_items"]) == {"body-clip", "vo", "bgm"}
    assert v0["fresh_items"] == ["hook-clip"]
    assert v0["savings_pct"] > 50.0
    assert v0["delta_formatted"].startswith("$")

    v1 = dry_out["variants"][1]
    assert set(v1["reused_items"]) == {"hook-clip", "body-clip", "bgm"}
    assert v1["fresh_items"] == ["vo"]
    assert any(h.get("code") == "hook_bhs_ijekavian_leak" for h in v1["hook_issues"])

    # Live creation (`dry_run: False`) materializes child runs + $0 reused manifest rows
    real_out = tools.call(ws, "plan", {
        "action": "variants",
        "account": acc_id,
        "run": src_run,
        "plan": {"variants": [variant_specs[0]], "dry_run": False},
    })
    assert real_out["ok"] is True
    assert real_out["created_runs"] == 1
    child_run = real_out["variants"][0]["run"]
    assert child_run and child_run != src_run
    child_plan = files.plan(acc_ws, child_run)
    assert child_plan["brief"]["awareness_stage"] == "problem_aware"
    assert child_plan["reuse_from"]["run"] == src_run
    assert set(child_plan["reuse_from"]["items"]) == {"body-clip", "vo", "bgm"}
    child_manifest = files.manifest(acc_ws, child_run)
    assert {r["item"] for r in child_manifest["rows"]} == {"body-clip", "vo", "bgm"}


# --- 4. Eight New Offline Viral Motion Widgets ---------------------------------------------------


def test_eight_new_viral_widgets_validate_and_render_escaped_html():
    assert validate.check_video_widgets(ROOT) == []
    samples = {
        "kinetic-type-swap": {"kicker": "Speed Test", "prefix": "Cut render time", "words": [{"text": "10x", "highlight": True}, {"text": "faster"}]},
        "bar-chart-race": {"title": "Cost per 5 Variants", "bars": [{"label": "Fresh", "value": 18.0, "display": "$18.00"}, {"label": "Reuse", "value": 3.4, "display": "$3.40", "highlight": True}]},
        "ai-chat-exchange": {"title": "Brief", "model_label": "v2", "messages": [{"role": "user", "text": "Clone pacing only"}, {"role": "assistant", "text": "Locked Style Board."}]},
        "glass-title": {"kicker": "Chapter 01", "headline": "Zero White Flashes", "subline": "Opaque #root + Vector Law", "badge": "P2"},
        "stat-counter-roll": {"kicker": "Budget Saved", "value": "74%", "unit": "avg", "delta": "-$12.40 / batch", "caption": "Verified via $0 reuse_from"},
        "code-diff-highlight": {"filename": "scene.html", "title": "Seam fix", "lines": [{"kind": "del", "text": "background: transparent;"}, {"kind": "add", "text": "background: var(--paper);"}]},
        "split-before-after": {"title": "Workflow", "before_value": "45 min", "after_value": "4 min", "verdict_badge": "11x faster"},
        "floating-notification-stack": {"title": "Live Alerts", "items": [{"app": "Store", "title": "New Order", "body": "Pro plan $49", "time": "now"}]},
    }
    for slug, wvars in samples.items():
        assert slug in data.video_widgets()
        rendered, css = video_engine._render_video_widget(slug, wvars, t0=0.0, t1=4.0)
        assert f'data-widget="{slug}"' in rendered
        assert css.strip() != ""
        assert "<script" not in rendered.lower()


# --- 5. Top-10 Style Pack v2 Recipe Blueprints + 3-Tier Guide Fallback ---------------------------


def test_top_ten_style_packs_ship_v2_recipes_and_guide_fallback_works(tmp_path, monkeypatch):
    top10 = [
        "creator-talking-reel", "data-news-breakdown", "saas-product-demo",
        "ui-morph-reel", "ugc-handheld-phone", "podcast-interview-clip",
        "faceless-story", "self-assembly-reel", "product-commercial", "youtube-editorial",
    ]
    for slug in top10:
        pack = catalog.load_pack(slug)
        bp = pack.get("recipe_blueprint")
        assert isinstance(bp, dict), f"{slug} missing recipe_blueprint"
        assert bp["version"] == 2
        assert bp["slug"] == slug
        assert len(bp["swappable_slots"]) >= 3
        assert len(bp["stays_behind"]) >= 2

    # Fresh Board forked from saas-product-demo inherits catalog v2 recipe in `plan guide` when no local library override exists
    empty_data = tmp_path / "empty_data_root"
    empty_data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(data, "data_root", lambda: empty_data)
    ws, acc_id, board_id = _setup_account_board(tmp_path, pack="saas-product-demo")
    out = tools.call(ws, "plan", {"action": "guide", "account": acc_id, "board": board_id, "topic": "format", "format": "short-edit"})
    assert out["ok"] is True
    assert "BLUEPRINT Reference blueprint for `saas-product-demo`" in out["text"]
    assert "mode=motion_graphics_clone" in out["text"]
    assert "Swappable Slots:" in out["text"]
    assert "Stays Behind (DO NOT COPY):" in out["text"]


# --- 6. Offline Viral Clone Eval Benchmark Suite -------------------------------------------------


def test_viral_clone_eval_suite_passes_100_percent():
    suite_path = ROOT / "packs" / "evals" / "viral_clone_evals.json"
    assert suite_path.is_file()
    report = eval_packs.run_suite(suite_path)
    assert report["schema_errors"] == []
    assert report["total"] >= 12
    assert report["failed"] == 0, [c for c in report["cases"] if not c["passed"]]
    assert report["ok"] is True
