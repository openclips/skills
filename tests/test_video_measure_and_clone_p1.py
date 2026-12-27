"""Offline tests for P0+P1 Viral Clone & Reusable Style Board upgrades:
- `adapters/video_measure.py` ($0 CV cut classifier, look, ink, caption band, ROI events, GSAP ease fit, 4x4 SSIM)
- `adapters/video_lab.py` long-form chunked deconstruction & Markdown v2 sections
- `core/guide.py` rich Blueprint v2 injection (mode, look, caption band, slots, stays_behind, confined reference clip)
- `core/video_verify.py` non-blocking quantitative `measure_reference_parity`
- `tools/validate.py` `check_plugin_skills` regression gate (retired model ban + broken reference links)
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from adapters import video_lab, video_measure
from core import tools, video_verify
from tests import corekit
from tools import validate

ROOT = Path(__file__).resolve().parent.parent


def test_frame_time_floor_never_rounds_late():
    assert video_measure.frame_time_floor(83, 30.0) == 2.766666
    assert video_measure.frame_time_floor(0, 30.0) == 0.0
    assert video_measure.frame_time_floor(30, 30000 / 1001) == 1.001


def test_classify_cuts_distinguishes_hard_cut_soft_punch_in_and_rejects_flash():
    rng = np.random.default_rng(7)
    base_a = np.full((72, 128, 3), 30, dtype=np.uint8)
    cv2.rectangle(base_a, (20, 12), (60, 56), (180, 180, 180), -1)

    base_b = np.full((72, 128, 3), 210, dtype=np.uint8)
    cv2.circle(base_b, (96, 36), 22, (20, 20, 20), -1)

    # Soft punch-in version of base_b (1.18x zoom crop -> noticeable isolated frame jump, smaller than hard cut)
    zoomed_b = cv2.resize(base_b[6:66, 10:118], (128, 72), interpolation=cv2.INTER_LINEAR)
    white_flash = np.full((72, 128, 3), 255, dtype=np.uint8)

    frames: list[np.ndarray] = []
    for i in range(90):
        if i < 20:
            f = base_a.copy()
        elif i == 40:
            f = white_flash.copy()  # 1-frame flash inside shot B -> must be rejected as flash
        elif i < 65:
            f = base_b.copy()
        else:
            f = zoomed_b.copy()
        # Tiny deterministic noise (< 0.4 mean diff) so neighbours stay realistic
        jitter = rng.integers(0, 2, size=f.shape, dtype=np.uint8)
        frames.append(np.clip(f.astype(np.int16) + jitter, 0, 255).astype(np.uint8))

    res = video_measure.classify_cuts_from_frames(frames, 30.0)
    assert res["hard_count"] >= 1
    assert res["flash_count"] >= 1
    real_frames = [c["frame"] for c in res["cuts"]]
    assert 20 in real_frames
    assert 40 not in real_frames  # flash excluded from real shot cuts


def test_measure_look_and_compare_look_polarity_and_warmth():
    dark_cool = [np.full((64, 64, 3), (90, 35, 20), dtype=np.uint8) for _ in range(4)]  # BGR: high B, low R
    light_warm = [np.full((64, 64, 3), (150, 200, 240), dtype=np.uint8) for _ in range(4)]  # BGR: high R, warm bright

    lk_dark = video_measure.measure_look_from_frames(dark_cool)
    lk_light = video_measure.measure_look_from_frames(light_warm)
    assert lk_dark["surface_polarity"] == "dark"
    assert lk_light["surface_polarity"] == "light"
    assert lk_dark["warmth"] < 0
    assert lk_light["warmth"] > 0
    assert len(lk_dark["dominant_hexes"]) >= 1

    same = video_measure.compare_look(lk_dark, lk_dark)
    assert same["same_look"] is True
    diff = video_measure.compare_look(lk_dark, lk_light)
    assert diff["same_look"] is False


def test_measure_ink_caption_band_and_roi_events():
    frames: list[np.ndarray] = []
    roi = (20, 120, 200, 50)
    for i in range(18):
        img = np.full((200, 240, 3), 18, dtype=np.uint8)
        if 4 <= i < 10:
            cv2.putText(img, "HOOK ONE", (34, 152), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
        elif 10 <= i < 15:
            cv2.putText(img, "SECOND BEAT", (26, 152), cv2.FONT_HERSHEY_SIMPLEX, 0.85, (255, 220, 40), 2, cv2.LINE_AA)
        frames.append(img)

    ink = video_measure.measure_ink(frames[6], roi)
    assert ink is not None
    assert ink["line_count"] >= 1
    assert ink["median_line_height_px"] >= 12

    band = video_measure.estimate_caption_band(frames, sample_times_s=[round(i / 6.0, 2) for i in range(len(frames))])
    assert band["detected"] is True
    assert band["region"] == "lower_band"
    assert band["median_line_height_px"] >= 10

    events = video_measure.measure_roi_events_from_frames(frames, 30.0, roi)
    ev_types = {e["type"] for e in events}
    assert "appear" in ev_types
    assert "disappear" in ev_types


def test_fit_motion_curve_matches_power_and_back_overshoot():
    us = [i / 20.0 for i in range(21)]
    # Pure power3.out from 100 -> 500
    pow3 = [100.0 + 400.0 * (1.0 - (1.0 - u) ** 4) for u in us]
    fit_p = video_measure.fit_motion_curve(pow3, 30.0, prop="x")
    assert fit_p is not None
    assert fit_p["ease"] == "power3.out"
    assert fit_p["rmse"] < 0.01
    assert fit_p["overshoot_pct"] == 0.0

    # Back.out(1.7) overshoot trajectory
    s = 1.7
    back_vals = [50.0 + 300.0 * (1.0 + (s + 1.0) * ((u - 1.0) ** 3) + s * ((u - 1.0) ** 2)) for u in us]
    fit_b = video_measure.fit_motion_curve(back_vals, 30.0, prop="y")
    assert fit_b is not None
    assert fit_b["ease"].startswith("back.out(")
    assert fit_b["overshoot_pct"] > 5.0
    assert fit_b["rmse"] < 0.02


def test_compute_grid_ssim_catches_single_cell_difference():
    a = np.full((128, 128, 3), 40, dtype=np.uint8)
    cv2.rectangle(a, (8, 8), (120, 120), (140, 140, 140), 2)
    b = a.copy()
    cv2.rectangle(b, (4, 4), (28, 28), (255, 255, 255), -1)  # alter top-left cell only

    identical = video_measure.compute_grid_ssim([a], [a])
    assert identical["mean_ssim"] == 1.0
    assert identical["worst_cell_ssim"] == 1.0

    altered = video_measure.compute_grid_ssim([a], [b])
    assert altered["worst_cell_ssim"] < altered["mean_ssim"]


def test_longform_chunked_deconstruct_merges_global_timestamps(tmp_path, monkeypatch):
    dummy = tmp_path / "long_explainer.mp4"
    dummy.write_bytes(b"fake-long-mp4")

    tel = {
        "file": str(dummy),
        "filename": dummy.name,
        "duration_s": 250.0,
        "width": 1920,
        "height": 1080,
        "aspect": "16:9",
        "fps": 30.0,
        "fps_rational": "30/1",
        "frame_count": 7500,
        "has_audio": True,
        "size_mb": 40.0,
        "mb_per_s": 0.16,
        "integrated_lufs": -14.2,
        "true_peak_db": -1.6,
        "lra": 5.0,
        "scene_cuts": [2.0, 10.0, 130.0, 240.0],
        "cut_count": 4,
        "cuts_per_min": 1.0,
        "median_shot_s": 60.0,
        "max_static_hold_s": 120.0,
        "black_spans": [],
        "dim_spans": [],
        "freeze_spans": [],
        "audio_silence": {"silence_spans": [], "silent_intro_s": 0.0, "silent_tail_s": 0.0},
        "speech": {"provider": "none", "has_speech": True, "clean_transcript": "Intro and body", "word_count": 400, "wpm": 160.0, "words_timed": []},
        "deterministic_flags": [],
    }
    monkeypatch.setattr(video_lab, "measure_video_telemetry", lambda p, **kw: tel)
    monkeypatch.setattr(video_lab, "_slice_video_chunk", lambda src, dst, st, dur: Path(src))

    calls = {"n": 0}

    def _fake_analyze(*_a, **_kw):
        idx = calls["n"]
        calls["n"] += 1
        return {
            "answer": {
                "audio_check": {"can_hear_audio": True, "verbatim_spoken_quotes": [f"Quote {idx}"], "music_and_sfx": "Soft pad", "voice_character": "Warm"},
                "hook_0_3s": {"visual_hook": "Map zoom", "spoken_hook": "Why?", "on_screen_text": "WHY?", "hook_mechanic": "curiosity", "hook_window_s": 2.0, "scroll_stop_score": 8.5},
                "beat_map": [{"t_start": 1.0, "t_end": 15.0, "role": f"chapter_{idx}", "visual": "Chart", "camera_motion": "push", "text_overlay": "none", "audio_cue": "vo", "why_it_retains": "data"}],
                "pacing_and_craft": {"estimated_cuts_total": 4, "visual_change_cadence_s": 4.0, "caption_strategy": "none", "caption_style": "clean", "sound_design_role": "subtle", "surface_polarity": "dark", "framing_mode": "full_bleed", "music_has_drums": False, "end_frame_mode": "minimal"},
                "why_it_went_viral": [{"factor": f"Driver {idx}", "tag": "DRIVER", "evidence": "e", "counterfactual_test": "c"}],
                "clone_mode": "motion_graphics_clone",
                "swappable_slots": [{"slot_id": "s1", "t_start": 2.0, "t_end": 10.0, "label": f"Slot {idx}", "kind": "ui_screen", "original_element": "chart", "preserved_mechanic": "zoom", "proposed_brand_swap": "brand chart", "default_mode": "generate", "stay_behind": True}],
                "style_dna": {"drawn": "Clean vector map", "colours": "Dark slate", "finish": "Crisp digital", "avoid": "Logos", "feel": "Sharp editorial"},
                "stays_behind": [f"Brand {idx}"],
                "steal_for_brand": {"reusable_skeleton": "Hook -> 3 chapters -> payoff", "remix_concept": "Explain own metric", "hook_rewrite_0_3s": "Why?", "shot_list": ["Shot 1"], "audio_recipe": "Clean VO", "guardrail_notes": "Verified stats only"},
            },
            "usd": 0.02,
            "usage": {"input_tokens": 1000, "output_tokens": 500},
        }

    monkeypatch.setattr(video_lab.google_provider, "analyze_video", _fake_analyze)
    rep = video_lab.deconstruct_video(dummy, work_dir=tmp_path / "work")
    assert rep["chunks_analyzed"] == 3
    assert calls["n"] == 3
    starts = [b["t_start"] for b in rep["analysis"]["beat_map"]]
    assert starts == [1.0, 121.0, 241.0]
    slot_starts = [s["t_start"] for s in rep["reference_blueprint"]["swappable_slots"]]
    assert slot_starts == [2.0, 122.0, 242.0]
    md = video_lab.render_deconstruct_markdown(rep)
    assert "Detected Clone Mode" in md
    assert "What to Swap (Brand Slot Matrix)" in md
    assert "Reusable Style Board DNA" in md


def test_guide_injects_rich_v2_blueprint_and_confined_ref_path(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc_id = tools.call(ws, "account", {"action": "create", "name": "Acme"})["account"]
    forked = tools.call(ws, "style", {"action": "fork", "account": acc_id, "pack": "plain"})
    board_id = forked["board"]["id"]
    bdir = ws.for_account(acc_id).path("boards", board_id)
    (bdir / "videos").mkdir(parents=True, exist_ok=True)
    (bdir / "videos" / "primary_reference.mp4").write_bytes(b"ref-bytes")
    (bdir / "reference_blueprint.json").write_text(json.dumps({
        "version": 2,
        "accepted_count": 1,
        "clone_mode": "motion_graphics_clone",
        "primary_reference": {"local_video": "videos/primary_reference.mp4"},
        "visual_look": {"frames": 12, "surface_polarity": "dark", "luma": 34.2, "contrast": 48.0, "warmth": -6.5, "dominant_hexes": ["#101418", "#F4C430"]},
        "caption_band": {"detected": True, "region": "lower_band", "y_top_pct": 68.0, "y_bottom_pct": 78.0, "median_line_height_px": 54},
        "swappable_slots": [{"slot_id": "s1", "t_start": 0.0, "t_end": 2.0, "label": "Opening Hook", "default_mode": "ai_writes"}],
        "stays_behind": ["Original competitor mark"],
        "steal_for_brand": {"reusable_skeleton": "2s hook -> 6s UI proof -> CTA"},
        "audio_dna": {"integrated_lufs": -14.1, "voice_to_bgm_db": 16.5, "bpm": 118, "archetype": "voice_over_music", "vocal_register": "male_warm"},
        "blueprint": {"hook_window_s": 2.0, "hook_mechanic": "curiosity_gap", "spoken_wpm_estimate": 172, "beat_map": [{"t0_s": 0.0, "t1_s": 2.0, "role": "hook"}]},
    }), encoding="utf-8")

    out = tools.call(ws, "plan", {"action": "guide", "account": acc_id, "board": board_id, "topic": "format", "format": "short-edit"})
    assert out["ok"] is True
    txt = out["text"]
    assert "mode=motion_graphics_clone" in txt
    assert "Visual Look: dark" in txt
    assert "Caption Band: lower_band" in txt
    assert "Swappable Slots: [0.0-2.0s] Opening Hook (ai_writes)" in txt
    assert "Stays Behind (DO NOT COPY): Original competitor mark" in txt
    assert "Reusable Skeleton: 2s hook -> 6s UI proof -> CTA" in txt
    assert f"Reference Clip (`against_ref`): boards/{board_id}/videos/primary_reference.mp4" in txt


def test_measure_reference_parity_surfaces_sbs_and_warnings(tmp_path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    run_dir = ws.path("runs", "r_parity")
    (run_dir / "out").mkdir(parents=True, exist_ok=True)
    draft_mp4 = run_dir / "out" / "short.mp4"
    draft_mp4.write_bytes(b"draft-bytes")
    ref_mp4 = tmp_path / "ref.mp4"
    ref_mp4.write_bytes(b"ref-bytes")

    def _fake_parity(draft, ref, *, sbs_out=None, compute_ssim=False, cut_tolerance_s=0.35):
        assert compute_ssim is True
        if sbs_out is not None:
            Path(sbs_out).parent.mkdir(parents=True, exist_ok=True)
            Path(sbs_out).write_bytes(b"sbs-bytes")
        return {
            "ok": False,
            "score_10": 6.4,
            "duration_delta_s": 1.2,
            "duration_ratio": 1.05,
            "cuts_parity": {"ref_cuts": 8, "draft_cuts": 3, "matched_within_tol": 2, "ref_cuts_per_min": 24.0, "draft_cuts_per_min": 9.0, "cadence_ratio": 0.38, "pass": False},
            "look_parity": {"luma_ratio": 1.55, "contrast_ratio": 1.0, "saturation_ratio": 1.0, "bw_share_diff": 0.0, "warmth_diff": 14.0, "same_look": False},
            "energy_parity": {"ref_mean_energy": 9.0, "draft_mean_energy": 4.0, "energy_ratio": 0.44, "pass": False},
            "sbs_file": str(sbs_out) if sbs_out else None,
        }

    monkeypatch.setattr(video_measure, "compare_videos_parity", _fake_parity)
    parity, look, warnings, written = video_verify.measure_reference_parity(
        ws, "r_parity", {"id": "short", "file": "out/short.mp4"},
        ref_mp4=ref_mp4, blueprint={"clone_mode": "motion_graphics_clone"},
    )
    assert parity is not None
    assert parity["score_10"] == 6.4
    assert parity["sbs_file"].endswith("sbs-short-vs-ref.mp4")
    assert any(w.endswith("sbs-short-vs-ref.mp4") for w in written)
    assert len(look) == 1
    assert len(warnings) == 3  # cadence + energy + luma


def test_validate_check_plugin_skills_catches_retired_model_and_broken_refs(tmp_path):
    assert validate.check_plugin_skills(ROOT) == []

    bad_skill = tmp_path / "plugins" / "openclips" / "skills" / "demo-skill"
    bad_skill.mkdir(parents=True)
    (bad_skill / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Demo.\n---\nUse Veo 3.1 and see [missing](references/missing.md).\n",
        encoding="utf-8",
    )
    fails = validate.check_plugin_skills(tmp_path)
    assert any("veo-3.1" in f for f in fails)
    assert any("references/missing.md" in f for f in fails)
