"""Offline unit & MCP contract tests for `adapters/video_lab.py` and `account scout deconstruct|review`."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from adapters import video_lab
from core import accounts, tools
from tests import corekit


def _fake_telemetry(video_path: Path, *, black_spans=None, true_peak=-2.0, silent_intro=0.0, silent_tail=0.0, wpm=165.0) -> dict:
    tel = {
        "file": str(video_path),
        "filename": video_path.name,
        "duration_s": 24.0,
        "width": 1080,
        "height": 1920,
        "aspect": "9:16",
        "fps": 30.0,
        "has_audio": True,
        "size_mb": 4.2,
        "mb_per_s": 0.175,
        "integrated_lufs": -14.5,
        "true_peak_db": true_peak,
        "lra": 5.2,
        "scene_cuts": [1.8, 4.5, 8.2, 12.1, 16.0, 20.4],
        "cut_count": 6,
        "cuts_per_min": 15.0,
        "median_shot_s": 3.7,
        "max_static_hold_s": 4.4,
        "black_spans": black_spans or [],
        "dim_spans": [],
        "freeze_spans": [],
        "audio_silence": {
            "silence_spans": [],
            "silent_intro_s": silent_intro,
            "silent_tail_s": silent_tail,
        },
        "speech": {
            "provider": "openai_whisper",
            "has_speech": True,
            "hallucination_filtered": False,
            "clean_transcript": "Stop wasting hours editing by hand. Watch what happens when we run one prompt.",
            "word_count": 14,
            "speech_start_s": 0.4,
            "speech_end_s": 22.8,
            "wpm": wpm,
            "hook_0_3s_text": "Stop wasting hours editing by hand.",
            "max_internal_gap_s": 0.45,
            "silent_tail_s": 1.2,
            "words_timed": [],
        },
        "elapsed_s": 0.4,
    }
    tel["deterministic_flags"] = video_lab._compute_deterministic_flags(tel)
    return tel


def _fake_deconstruct_payload() -> dict:
    return {
        "audio_check": {
            "can_hear_audio": True,
            "verbatim_spoken_quotes": ["Stop wasting hours editing by hand."],
            "music_and_sfx": "Tactile click SFX at 1.8s and 4.5s, voice-only mix with no music.",
            "voice_character": "Crisp conversational narrator at ~165 WPM",
        },
        "hook_0_3s": {
            "visual_hook": "POV desk shot cutting immediately into browser UI reveal at 1.8s.",
            "spoken_hook": "Stop wasting hours editing by hand.",
            "on_screen_text": "STOP EDITING BY HAND",
            "hook_mechanic": "curiosity_gap + immediate UI proof",
            "hook_window_s": 1.8,
            "scroll_stop_score": 8.8,
        },
        "beat_map": [
            {
                "t_start": 0.0,
                "t_end": 1.8,
                "role": "hook",
                "visual": "Desk POV typing on keyboard",
                "camera_motion": "static",
                "text_overlay": "STOP EDITING BY HAND",
                "audio_cue": "Spoken hook + keystroke SFX",
                "why_it_retains": "Direct pain callout inside 1.8s",
            },
            {
                "t_start": 1.8,
                "t_end": 8.2,
                "role": "proof",
                "visual": "Three stacked output cards playing finished clips",
                "camera_motion": "zoom_in",
                "text_overlay": "none",
                "audio_cue": "Pop SFX at 1.8s",
                "why_it_retains": "Shows finished quality before showing the prompt",
            },
        ],
        "pacing_and_craft": {
            "estimated_cuts_total": 6,
            "visual_change_cadence_s": 3.4,
            "caption_strategy": "Hook title only; UI self-explanatory after 1.8s",
            "caption_style": "bold_white_uppercase_hook_only",
            "sound_design_role": "Tactile UI clicks reinforce perceived speed",
            "surface_polarity": "dark",
            "framing_mode": "rounded_card",
            "music_has_drums": False,
            "end_frame_mode": "none",
        },
        "why_it_went_viral": [
            {
                "factor": "Output-first proof before UI prompt",
                "tag": "DRIVER",
                "evidence": "1.8s-8.2s shows finished clips before typing prompt.",
                "counterfactual_test": "Moving output to the end drops 3s hold.",
            },
            {
                "factor": "Creator personal desk aesthetic",
                "tag": "INCIDENTAL",
                "evidence": "Warm lamp in 0-1.8s is nice but not causal.",
                "counterfactual_test": "Any clean workspace triggers the same curiosity gap.",
            },
        ],
        "stays_behind": ["Original competitor brand name", "Copyrighted desktop wallpaper"],
        "steal_for_brand": {
            "reusable_skeleton": "1.8s hook -> 6s 3-card output proof -> 8s prompt demo -> 6s export payoff",
            "remix_concept": "Show 3 multi-model clips generated in one prompt before showing the prompt box.",
            "hook_rewrite_0_3s": "Stop switching 5 AI tools for one ad. Watch this.",
            "shot_list": ["0-2s: Hook", "2-8s: 3-card output proof", "8-16s: Single prompt run", "16-24s: Export"],
            "audio_recipe": "Clean voiceover + tactile pop SFX on each card reveal.",
            "guardrail_notes": "Zero income claims; real product screen capture only.",
        },
    }


def _fake_review_payload(verdict: str = "SHIP") -> dict:
    return {
        "verdict": verdict,
        "overall_score": 8.4 if verdict == "SHIP" else 6.5,
        "summary_one_liner": "Strong visual concept, fix the 0:08 physics warp and trim silent tail.",
        "strengths": ["0:00-0:02 crisp opening framing", "Clean 165 WPM vocal energy"],
        "hook_0_3s": {
            "score": 8.0,
            "visual_hook": "Immediate subject close-up",
            "audio_or_text_hook": "Clear spoken tension hook",
            "stops_scroll": True,
            "note": "Lands within 1.8s",
        },
        "dimensions": {
            "hook_0_3s": {"score": 8.0, "status": "pass", "notes": "Fast entry."},
            "pacing_and_cuts": {"score": 7.5, "status": "pass", "notes": "15 cuts/min holds momentum."},
            "visual_craft_and_physics": {"score": 6.0, "status": "warn", "notes": "Minor clothing flicker at 0:08."},
            "captions_and_safe_zones": {"score": 8.5, "status": "pass", "notes": "Inside safe zones."},
            "audio_and_speech": {"score": 8.0, "status": "pass", "notes": "Clean -14.5 LUFS."},
            "brand_and_guardrails": {"score": 9.0, "status": "pass", "notes": "Zero guardrail violations."},
            "closing_and_cta": {"score": 7.0, "status": "warn", "notes": "Tighten last 1.2s."},
        },
        "beat_by_beat_review": [
            {"t_start": 0.0, "t_end": 3.0, "what_happens": "Hook", "status": "strong", "note": "Good thumb-stop"},
            {"t_start": 3.0, "t_end": 12.0, "what_happens": "Demo", "status": "defect", "note": "Warp at 0:08"},
            {"t_start": 12.0, "t_end": 24.0, "what_happens": "Payoff + close", "status": "ok", "note": "Clean close"},
        ],
        "reference_comparison": {
            "has_reference": False,
            "pacing_gap": "N/A",
            "hook_gap": "N/A",
            "audio_gap": "N/A",
            "top_lessons_from_reference": [],
        },
        "blocking_defects": [],
        "virality_diagnosis": {
            "viral_potential": "needs_hook_or_format_fix",
            "scroll_stop_0_3s_cause": "Desk POV opens cleanly but lacks immediate finished-output shock.",
            "retention_engine": "Fast 15 cuts/min holds viewers through 0:12 before energy dips.",
            "share_save_trigger": "Strong utility save trigger if prompt + result appear side by side.",
            "comment_dm_trigger": "Missing explicit comment-keyword DM prompt at end.",
            "primary_viral_bottleneck": "Showing prompt setup before finished ad payoff cuts 3s hold.",
        },
        "competitor_gap": {
            "closest_viral_benchmark": "Higgsfield MCP (808K IG views)",
            "what_competitor_does_better": "Leads Frame 0 with recognizable outcome + order-queue proof in 9:16.",
            "stealable_mechanic": "Show the finished 3-ad output in 0.0-1.5s, then rewind to the 1-prompt workflow.",
        },
        "constructive_rewrites": [
            {
                "element": "0-3s Hook",
                "what_you_did": "Opened on static keyboard typing with text 'STOP EDITING BY HAND'.",
                "viral_upgrade_example": "Open 0.0s on the 3 finished video ads playing in split-screen with bold text: '1 PROMPT -> 3 LAUNCH-READY ADS'.",
                "expected_metric_lift": "3s Hold % (20% -> 45%+)",
            },
            {
                "element": "Closing CTA",
                "what_you_did": "Silent fade-out with bare URL.",
                "viral_upgrade_example": "Center bold text 'Comment ADS for the exact prompt' during final 2s payoff.",
                "expected_metric_lift": "Comment/View % (0.1% -> 0.5%+)",
            },
        ],
        "next_video_drill": "Always cut your finished visual payoff to Frame 0 (0.0s) before showing the prompt or UI.",
        "fix_instructions": [
            {
                "priority": "P1",
                "timestamp": "0:08",
                "effort": "regenerate_clip",
                "action": "Regenerate 0:07-0:09 clip or mask with a 1.2x punch-in cut.",
                "why_it_matters": "Viewers spot AI morph artifacts immediately and scroll off.",
            }
        ],
    }


def test_whisper_hallucination_filter_strips_ghost_outro_and_preserves_real_speech():
    ghost = {
        "text": "Thanks for watching!",
        "segments": [{"start": 0.0, "end": 2.0, "text": "Thanks for watching!", "no_speech_prob": 0.88}],
        "words": [{"word": "Thanks", "start": 0.2, "end": 0.5}],
    }
    cleaned = video_lab._filter_whisper_segments(ghost)
    assert cleaned["has_speech"] is False
    assert cleaned["hallucination_filtered"] is True
    assert cleaned["clean_transcript"] == ""
    assert cleaned["words"] == []

    real = {
        "text": "Dance with me. You don't dance.",
        "segments": [{"start": 5.5, "end": 12.0, "text": "Dance with me. You don't dance.", "no_speech_prob": 0.05}],
        "words": [{"word": "Dance", "start": 5.7, "end": 6.1}, {"word": "with", "start": 6.2, "end": 6.4}],
    }
    kept = video_lab._filter_whisper_segments(real)
    assert kept["has_speech"] is True
    assert kept["hallucination_filtered"] is False
    assert "Dance with me" in kept["clean_transcript"]
    assert len(kept["words"]) == 2


def test_deterministic_flags_and_hard_review_guard(tmp_path):
    dummy = tmp_path / "draft.mp4"
    dummy.write_bytes(b"0" * 1024)
    tel = _fake_telemetry(
        dummy,
        black_spans=[{"start": 10.0, "duration_s": 0.5}],
        true_peak=0.2,
        silent_intro=1.5,
        silent_tail=2.0,
    )
    codes = {f["code"] for f in tel["deterministic_flags"]}
    assert {"black_frames_present", "clipping_true_peak", "dead_hook_silence", "dead_tail_silence"} <= codes

    # Hard guard must downgrade an optimistic SHIP verdict when deterministic P0 blockers exist
    guarded = video_lab._apply_review_hard_guards(_fake_review_payload("SHIP"), tel)
    assert guarded["verdict"] == "FIX_AND_SHIP"
    assert any(d["severity"] == "p0_blocker" for d in guarded["blocking_defects"])


def test_estimate_video_lab_cost_and_blueprint_mapping(tmp_path):
    dummy = tmp_path / "viral.mp4"
    dummy.write_bytes(b"fake-video-bytes")

    free_est = video_lab.estimate_video_lab_cost("deconstruct", dummy, telemetry_only=True, duration_override_s=20.0)
    assert free_est["to_pay_usd"] == 0.0
    assert free_est["rows"] == []

    paid_est = video_lab.estimate_video_lab_cost("deconstruct", dummy, deep_audio=True, telemetry_only=False, duration_override_s=30.0)
    assert paid_est["to_pay_usd"] > 0.0
    assert len(paid_est["rows"]) == 2
    assert len(paid_est["digest"]) == 16

    tel = _fake_telemetry(dummy)
    bp = video_lab._to_reference_blueprint(_fake_deconstruct_payload(), tel, source_meta={"id": "abc123", "extractor": "youtube"})
    assert bp["version"] == 2
    assert bp["status"] == "ready"
    assert bp["accepted_count"] == 1
    assert bp["clone_mode"] in video_lab.CLONE_MODES
    assert len(bp["swappable_slots"]) >= 2
    assert bp["stays_behind"] == ["Original competitor brand name", "Copyrighted desktop wallpaper"]
    assert len(bp["blueprint"]["beat_map"]) == 2
    assert bp["blueprint"]["hook_window_s"] == 1.8

    # Long-form (> 120s) deconstruct cost scales with chunk count
    long_est = video_lab.estimate_video_lab_cost("deconstruct", dummy, telemetry_only=False, duration_override_s=260.0)
    short_est = video_lab.estimate_video_lab_cost("deconstruct", dummy, telemetry_only=False, duration_override_s=30.0)
    assert long_est["to_pay_usd"] > short_est["to_pay_usd"]
    assert "3 chunks" in long_est["rows"][0]["basis"]


def test_markdown_renderers_cover_all_sections(tmp_path):
    dummy = tmp_path / "clip.mp4"
    dummy.write_bytes(b"0" * 512)
    tel = _fake_telemetry(dummy)

    dec_md = video_lab.render_deconstruct_markdown({
        "mode": "deconstruct",
        "source": {"title": "Viral SaaS Demo", "source_url": "https://example.com/v1"},
        "telemetry": tel,
        "analysis": _fake_deconstruct_payload(),
        "model": "gemini-4-argon",
        "thinking": "medium",
        "cost_usd": 0.041,
    })
    assert "# Viral Video Deconstruction" in dec_md
    assert "[DRIVER]" in dec_md
    assert "Stays Behind" in dec_md
    assert "Actionable Remix Brief" in dec_md

    rev_md = video_lab.render_review_markdown({
        "mode": "review",
        "creator": "Alex",
        "platform": "tiktok",
        "telemetry": tel,
        "review": _fake_review_payload("FIX_AND_SHIP"),
        "model": "gemini-4-argon",
        "thinking": "medium",
        "cost_usd": 0.039,
    })
    assert "# Video Review & Fix Sheet" in rev_md
    assert "FIX_AND_SHIP" in rev_md
    assert "Why It Will / Won't Go Viral" in rev_md
    assert "Gap vs. Viral Competitors" in rev_md
    assert "Constructive Rewrites From Your Video" in rev_md
    assert "1 Drill for Your Next Video" in rev_md
    assert "Priority Fix Instructions" in rev_md
    assert "Full-Video Beat-by-Beat Review" in rev_md


def test_v2_flags_multichunk_review_cost_and_virality_coaching_prompt(tmp_path, monkeypatch):
    dummy = tmp_path / "long_yt.mp4"
    dummy.write_bytes(b"0" * 1024)
    tel = _fake_telemetry(dummy)
    tel["duration_s"] = 60.0
    tel["speech"]["speech_end_s"] = 59.4  # speech_fill = 0.99 > 0.97 -> speech_cutoff_risk
    tel["audio_dna"] = {
        "enabled": True,
        "source": "byteplus_seed_audio_byok",
        "ratios_db": {"voice_to_bgm_db": -1.7, "sfx_to_voice_db": -0.1},
    }
    tel["camera_motion"] = {
        "enabled": True,
        "static_frame_pct": 53.2,
        "mean_flow_px": 2.1,
        "camera_style": "static_or_screencast",
    }
    flags = {f["code"] for f in video_lab._compute_deterministic_flags(tel)}
    assert {"speech_cutoff_risk", "voice_masked_by_bgm", "high_static_screen_share"} <= flags

    # Multi-chunk review cost scales for >120s longform videos
    long_rev = video_lab.estimate_video_lab_cost("review", dummy, telemetry_only=False, duration_override_s=260.0)
    assert "3 chunks" in long_rev["rows"][0]["basis"]

    # Review prompt injects live_catalog_models and competitor_benchmarks
    captured: dict[str, str] = {}

    def _fake_analyze(_path, *, prompt, **kw):
        captured["prompt"] = prompt
        return {"answer": _fake_review_payload("FIX_AND_SHIP"), "usage": {"in": 1000, "out": 500}, "usd": 0.02}

    monkeypatch.setattr(video_lab, "measure_video_telemetry", lambda p, **kw: _fake_telemetry(Path(p)))
    monkeypatch.setattr(video_lab.critic_adapter, "prepare_critic_clip", lambda src, dst, **kw: Path(src))
    monkeypatch.setattr(video_lab.google_provider, "analyze_video", _fake_analyze)

    res = video_lab.review_video(
        dummy,
        creator_name="Sladjana",
        target_platform="instagram",
        live_catalog_models=["Seedance 2.6", "Nano Banana 3", "HappyWan"],
        competitor_benchmarks=[{"benchmark": "Higgsfield MCP (808K)", "driver": "0.3s outcome + native 9:16"}],
    )
    assert "Seedance 2.6" in captured["prompt"]
    assert "Higgsfield MCP (808K)" in captured["prompt"]
    assert "virality_diagnosis" in captured["prompt"]
    assert res["review"]["competitor_gap"]["closest_viral_benchmark"] == "Higgsfield MCP (808K IG views)"
    assert len(res["review"]["constructive_rewrites"]) == 2


def test_mcp_account_scout_deconstruct_and_review_money_gate_and_board_save(tmp_path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    acc_id = tools.call(ws, "account", {"action": "create", "name": "Northwind"})["account"]
    board_dir = ws.path("accounts", acc_id, "boards", "b_test")
    board_dir.mkdir(parents=True, exist_ok=True)

    sample_mp4 = tmp_path / "sample.mp4"
    sample_mp4.write_bytes(b"dummy-mp4-data")

    monkeypatch.setattr(video_lab, "measure_video_telemetry", lambda p, **kw: _fake_telemetry(Path(p)))
    monkeypatch.setattr(video_lab.critic_adapter, "prepare_critic_clip", lambda src, dst, **kw: Path(src))
    monkeypatch.setattr(
        video_lab.video_engine,
        "probe_video",
        lambda p: {"duration_s": 24.0, "width": 1080, "height": 1920, "fps": 30.0, "has_audio": True, "bytes": 1024},
    )

    # 1) Telemetry-only deconstruct succeeds at $0.00 with zero approval needed
    res_free = tools.call(
        ws,
        "account",
        {
            "action": "scout",
            "account": acc_id,
            "sub_action": "deconstruct",
            "payload": {"source": str(sample_mp4), "telemetry_only": True},
        },
    )
    assert res_free["ok"] is True
    assert res_free["video_lab"]["telemetry_only"] is True
    assert res_free["video_lab"]["cost_usd"] == 0.0
    assert any(f.endswith("deconstruct.md") for f in res_free["files"])

    # 2) Full deconstruct without approve stops at Money Gate
    res_gate = tools.call(
        ws,
        "account",
        {
            "action": "scout",
            "account": acc_id,
            "sub_action": "deconstruct",
            "payload": {"source": str(sample_mp4), "board": "b_test"},
        },
    )
    assert res_gate["ok"] is True
    assert res_gate["next"]["who"] == "person"
    digest = res_gate["estimate"]["digest"]
    assert res_gate["estimate"]["to_pay_usd"] > 0.0

    # 3) Mismatched digest is refused cleanly (`ok: False`)
    res_bad = tools.call(
        ws,
        "account",
        {
            "action": "scout",
            "account": acc_id,
            "sub_action": "deconstruct",
            "payload": {"source": str(sample_mp4), "board": "b_test"},
            "approve": {"estimate": "wrongdigest", "said": "yes"},
        },
    )
    assert res_bad["ok"] is False

    # 4) Approved deconstruct runs mocked Gemini and writes Board reference_blueprint.json
    monkeypatch.setattr(
        video_lab.google_provider,
        "analyze_video",
        lambda *a, **kw: {"answer": _fake_deconstruct_payload(), "usage": {"in": 4000, "out": 1500}, "usd": 0.046, "finish": "STOP"},
    )
    res_ok = tools.call(
        ws,
        "account",
        {
            "action": "scout",
            "account": acc_id,
            "sub_action": "deconstruct",
            "payload": {"source": str(sample_mp4), "board": "b_test"},
            "approve": {"estimate": digest, "said": "yes, run deconstruct"},
        },
    )
    assert res_ok["ok"] is True
    assert (board_dir / "reference_blueprint.json").is_file()
    assert (board_dir / "videos" / "primary_reference.mp4").is_file()
    saved_bp = json.loads((board_dir / "reference_blueprint.json").read_text(encoding="utf-8"))
    assert saved_bp["version"] == 2
    assert saved_bp["blueprint"]["hook_window_s"] == 1.8
    assert saved_bp["primary_reference"]["local_video"] == "videos/primary_reference.mp4"

    # 5) Approved review writes Creator Fix Sheet
    res_rev_gate = tools.call(
        ws,
        "account",
        {
            "action": "scout",
            "account": acc_id,
            "sub_action": "review",
            "payload": {"source": str(sample_mp4), "creator": "Alex"},
        },
    )
    assert res_rev_gate["next"]["who"] == "person"
    rev_digest = res_rev_gate["estimate"]["digest"]

    monkeypatch.setattr(
        video_lab.google_provider,
        "analyze_video",
        lambda *a, **kw: {"answer": _fake_review_payload("FIX_AND_SHIP"), "usage": {"in": 4200, "out": 1600}, "usd": 0.049, "finish": "STOP"},
    )
    res_rev = tools.call(
        ws,
        "account",
        {
            "action": "scout",
            "account": acc_id,
            "sub_action": "review",
            "payload": {"source": str(sample_mp4), "creator": "Alex"},
            "approve": {"estimate": rev_digest, "said": "yes, review video"},
        },
    )
    assert res_rev["ok"] is True
    assert res_rev["video_lab"]["review"]["verdict"] == "FIX_AND_SHIP"
    assert "# Video Review & Fix Sheet" in res_rev["markdown"]
    assert any(f.endswith("review.md") for f in res_rev["files"])


def test_resolve_yt_dlp_finds_venv_binary_and_fetch_passes_ffmpeg_location(tmp_path, monkeypatch):
    import os
    import shutil
    import subprocess
    import sys
    from adapters import audio as audio_adapter

    base_bin = tmp_path / "base" / "bin"
    base_bin.mkdir(parents=True)
    real_py = base_bin / "python3"
    real_py.write_text("#!/bin/sh\n", encoding="utf-8")
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    fake_py = venv_bin / "python"
    if os.name != "nt":
        os.chmod(real_py, 0o755)
        fake_py.symlink_to(real_py)
    else:
        fake_py.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_yt = venv_bin / audio_adapter._binary_filename("yt-dlp")
    fake_yt.write_text("#!/bin/sh\n", encoding="utf-8")
    media_bin = tmp_path / "openclips-bin"
    media_bin.mkdir()
    fake_ff = media_bin / audio_adapter._binary_filename("ffmpeg")
    fake_ff.write_text("#!/bin/sh\n", encoding="utf-8")
    if os.name != "nt":
        for p in (fake_yt, fake_ff):
            os.chmod(p, 0o755)

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setattr(sys, "executable", str(fake_py))
    monkeypatch.setattr(audio_adapter, "local_media_bin_dir", lambda: media_bin)

    assert audio_adapter.resolve_yt_dlp() == str(fake_yt)
    assert video_lab.yt_dlp_available() is True

    seen_cmd: list[str] = []

    def fake_run(cmd, **_kw):
        seen_cmd[:] = list(cmd)
        out_tpl = cmd[cmd.index("-o") + 1]
        Path(out_tpl.replace("%(ext)s", "mp4")).write_bytes(b"\x00\x00\x00\x18ftypmp42")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = video_lab.fetch_video_url("https://example.com/reel/1", tmp_path / "dl")
    assert res["video_path"].suffix == ".mp4"
    assert seen_cmd[0] == str(fake_yt)
    loc_idx = seen_cmd.index("--ffmpeg-location")
    assert seen_cmd[loc_idx + 1] == str(media_bin)


def test_classify_aspect_and_oversized_caption_band_alignment(tmp_path, monkeypatch):
    assert video_lab._classify_aspect(320, 240) == "4:3"
    assert video_lab._classify_aspect(640, 480) == "4:3"
    assert video_lab._classify_aspect(1080, 1350) == "4:5"
    assert video_lab._classify_aspect(720, 960) == "3:4"
    assert video_lab._classify_aspect(1080, 1080) == "1:1"
    assert video_lab._classify_aspect(1920, 1080) == "16:9"
    assert video_lab._classify_aspect(1080, 1920) == "9:16"

    clip = tmp_path / "zoo.mp4"
    clip.write_bytes(b"ftyp")
    monkeypatch.setattr(video_lab.video_engine, "measure_video", lambda _p: {
        "duration_s": 19.0, "bytes": 4, "width": 320, "height": 240, "fps": 15.0,
        "has_audio": False, "scene_cuts": [], "black_spans": [], "dim_spans": [],
    })
    monkeypatch.setattr(video_lab.video_measure, "probe_rational_fps", lambda _p: {"fps_rational": "15/1", "frame_count": 285})
    monkeypatch.setattr(video_lab.video_measure, "detect_classified_cuts", lambda _p, samples=None, **kw: (
        samples.extend([1, 2]) if isinstance(samples, list) else None,
        {"frame_count": 2, "fps": 15.0, "hard_count": 0, "soft_count": 0, "flash_count": 0, "fast_count": 0, "all_events": [], "cut_timestamps": []},
    )[1])
    monkeypatch.setattr(video_lab.video_measure, "measure_look_from_frames", lambda _f: {"frames": 2})
    monkeypatch.setattr(video_lab.video_measure, "measure_motion_energy_from_frames", lambda _f: {"mean": 1.0})
    monkeypatch.setattr(video_lab.video_measure, "measure_overlay_geometry", lambda _f: ({}, None))
    monkeypatch.setattr(video_lab.video_measure, "estimate_caption_band", lambda _f, sample_times_s=None: {
        "detected": True, "region": "lower_band", "y_top_pct": 58.0, "y_bottom_pct": 84.0,
        "median_line_height_px": 40, "switch_times_s": [1.0, 2.0],
    })
    monkeypatch.setattr(video_lab, "_detect_freeze_spans", lambda _p, _d: [])
    monkeypatch.setattr(video_lab, "_measure_camera_optical_flow", lambda _p, cuts=None: {"mean_flow_px": 1.2})

    tel = video_lab.measure_video_telemetry(clip, transcribe=False)
    assert tel["aspect"] == "4:3"
    assert tel["caption_band"]["detected"] is False
    assert tel["caption_band"]["switch_times_s"] == []
    bp = video_lab._measured_blueprint(tel, clip)
    assert bp["aspect"] == "4:3"
    assert bp["caption_band"]["detected"] is False
