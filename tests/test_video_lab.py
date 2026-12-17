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
    assert "Priority Fix Instructions" in rev_md
    assert "Full-Video Beat-by-Beat Review" in rev_md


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
