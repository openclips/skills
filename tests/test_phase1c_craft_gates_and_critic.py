"""Offline tests for standing craft gates, card-relative eye-band audit, card-to-off transition,
and Critic speech/sound modes."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from adapters import critic as critic_adapter, face, host, video_engine
from adapters.providers import google as google_provider
from core import tools, video_verify
from core.workspace import Workspace


def _ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path / "ws", host.Local(tmp_path / "ws"))


def test_imp_174_spoken_language_model_mismatch_and_slow_pace_warnings(tmp_path):
    ws = _ws(tmp_path)
    acct = tools.call(ws, "account", {"action": "create", "name": "Solis Botanics ME", "language": "cnr-Latn"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]

    # Spoken Montenegrin clip using `openclips-video` (seedance-2.5 supports en/es/ko/ja/pt/ms only) -> warning!
    plan_bad = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {
                "id": "talk1",
                "job": "video",
                "model": "openclips-video",
                "shape": "9:16",
                "seconds": 6,
                "resolution": "480p",
                "says": "Ova krema miriše na jutro.",
                "shots": [{"seconds": 6, "seen": "Woman holds jar by sunny window and smiles."}],
            },
            {
                "id": "slow1",
                "job": "video",
                "model": "openclips-video",
                "shape": "9:16",
                "seconds": 8,
                "resolution": "480p",
                "shots": [{"seconds": 8, "seen": "Static parked car in empty garage."}],
            },
        ],
        "edit": {
            "visuals": [
                {"id": "v1", "item": "talk1", "start": 0.0, "end": 6.0},
                {"id": "v2", "item": "slow1", "start": 6.0, "end": 14.0},
            ],
        },
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": plan_bad})
    assert checked["ok"], checked["errors"]
    by_code = {w["code"]: w for w in checked["warnings"] if isinstance(w, dict) and "code" in w}
    assert "spoken_language_model_mismatch" in by_code
    assert "openclips-omni-flash" in by_code["spoken_language_model_mismatch"]["recommended_models"]
    assert "slow_shot_pace" in by_code

    # Switching spoken clip to `openclips-omni-flash` clears `spoken_language_model_mismatch`
    plan_ok = {
        **plan_bad,
        "items": [{**plan_bad["items"][0], "model": "openclips-omni-flash", "resolution": "1080p"}],
        "edit": {"visuals": [{"id": "v1", "item": "talk1", "start": 0.0, "end": 6.0}]},
    }
    checked_ok = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": plan_ok})
    assert checked_ok["ok"], checked_ok["errors"]
    codes_ok = [w["code"] for w in checked_ok["warnings"] if isinstance(w, dict) and "code" in w]
    assert "spoken_language_model_mismatch" not in codes_ok


def test_imp_174_and_156_lint_timeline_craft_catches_orphans_dense_scenes_and_gsap_flash(tmp_path):
    ws = _ws(tmp_path)
    scene_file = ws.path("scenes", "dense.html")
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_text(
        """
        <div>
          <h1>Header</h1><h2>Sub</h2><p>Line 1</p><p>Line 2</p><p>Line 3</p><p>Line 4</p><span>Extra</span>
        </div>
        <script>tl.fromTo(".card", {opacity:0}, {opacity:1, immediateRender: false}, 1.0);</script>
        """,
        encoding="utf-8",
    )
    tl = {
        "tracks": {
            "beats": [
                {"id": "b1", "headline": "One shape. Infinite\nspace.", "scene": "scenes/dense.html"},
            ],
            "end_card": {"enabled": True, "headline": "Book your visit\nnow"},
        },
    }
    warns = video_verify.lint_timeline_craft(ws, "film-reel", tl)
    joined = "\n".join(warns)
    assert "orphan word" in joined
    assert "immediateRender: false" in joined
    assert "> 5" in joined


def test_imp_155_card_relative_eye_audit_on_avatar_right(tmp_path, monkeypatch):
    # Write a minimal 10-frame dummy video file so cv2.VideoCapture opens cleanly
    vid = tmp_path / "avatar_right.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(str(vid), fourcc, 10.0, (160, 90))
    for _ in range(20):
        writer.write(np.zeros((90, 160, 3), dtype=np.uint8))
    writer.release()

    # Inside avatar-right card (top 9.5%, height 81%), eye at card-relative 0.34 sits at frame 0.095 + 0.81*0.34 = 0.3704
    # Full-frame check would flag 0.3704 as outside 0.28-0.37, while card-relative audit maps it cleanly to 0.34!
    monkeypatch.setattr(face, "detect_face_box", lambda frame: {"eye_y_ratio": 0.3704})

    raw_audit = face.audit_video_eyes(vid, sample_fps=5.0)
    assert raw_audit["outside_frames"] > 0

    card_audit = face.audit_video_eyes(
        vid,
        sample_fps=5.0,
        card_rect=video_verify.AVATAR_RIGHT_CARD_RECT,
        framing_spans=[{"start": 0.0, "end": 1.0, "presenter": "card"}, {"start": 1.0, "end": 2.0, "presenter": "off"}],
    )
    assert card_audit["ok"] is True and card_audit["outside_frames"] == 0
    assert 0.33 <= card_audit["min_eye_ratio"] <= 0.35


def test_imp_116_and_156_card_to_off_finishes_before_cutaway_and_sheet_sets_initial_state():
    start_look, moves = video_engine._card_moves(
        [{"start": 2.0, "end": 3.5, "presenter": "off"}],
        6.0,
    )
    assert start_look == "card"
    assert moves[0] == {"at": 1.65, "from": "card", "to": "off", "s": 0.35}
    assert moves[1] == {"at": 3.15, "from": "off", "to": "card", "s": 0.35}


def test_imp_033_and_048_video_verify_flags_true_peak_overshoot(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    run_id = ws.mint("runs", "r")
    mp4 = ws.path("runs", run_id, "out", "film-instagram-reel.mp4")
    mp4.parent.mkdir(parents=True, exist_ok=True)
    mp4.write_bytes(b"fake-mp4")

    monkeypatch.setattr(video_engine, "measure_video", lambda p: {
        "width": 1080, "height": 1920, "duration_s": 5.0, "bytes": 500_000,
        "has_audio": True, "integrated_lufs": -14.1, "true_peak_db": -0.3,
        "black_spans": [], "dim_spans": [], "scene_cuts": [],
    })
    monkeypatch.setattr(face, "available", lambda: False)
    rows, _, warns, _ = video_verify.measure_output(
        ws, run_id, {"id": "film-instagram-reel", "size": "instagram/reel", "file": "out/film-instagram-reel.mp4"},
        timeline_doc={"duration_s": 5.0, "tracks": {"audio": {}, "beats": [], "captions": [], "end_card": {}}, "diagnostics": {}},
    )
    assert any("true peak" in w.lower() and "-0.30 dBTP" in w for w in warns)
    assert next(r for r in rows if r["check"] == "audio")["status"] == "ok"


def test_imp_175_critic_speech_and_sound_modes_treat_flagged_words_as_blocking(tmp_path, monkeypatch):
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0" * 2048)
    monkeypatch.setattr(critic_adapter, "prepare_critic_clip", lambda src, dst, **kw: src)

    def fake_analyze_speech(video_path, *, system, prompt, schema, model, max_tokens, thinking="medium", extra_videos=()):
        assert "cnr-Latn" in prompt and "ijekavian" in prompt
        return {
            "usd": 0.012,
            "usage": {"in": 100, "out": 50},
            "answer": {
                "natural_native": False,
                "overall_score": 5.2,
                "verdict": "pass",  # even if model says pass, flagged_words MUST force regenerate!
                "detected_language": "cnr-Latn",
                "detected_dialect": "ikavian",
                "flagged_words": [{"word": "lipo", "timestamp_s": 1.4, "issue": "wrong_dialect", "detail": "ikavian instead of lijepo"}],
                "blocking_defects": [],
                "notes": "Dialect drifted to ikavian.",
            },
        }

    monkeypatch.setattr(google_provider, "analyze_video", fake_analyze_speech)
    sp = critic_adapter.critique_speech(clip, language="cnr-Latn", dialect="ijekavian", expected_script="Lijepo miriše.")
    assert sp["mode"] == "speech"
    assert sp["verdict"] == "regenerate"
    assert any("lipo" in b for b in sp["blocking_defects"])

    def fake_analyze_sound(video_path, *, system, prompt, schema, model, max_tokens, thinking="medium", extra_videos=()):
        return {
            "usd": 0.01,
            "usage": {"in": 90, "out": 40},
            "answer": {
                "overall_score": 8.4,
                "verdict": "pass",
                "voice_clarity": 9.0,
                "sfx_pleasantness": 8.5,
                "music_balance": 8.2,
                "archetype_match": True,
                "harsh_or_synthetic_cues": [],
                "blocking_defects": [],
                "local_zero_cost_fixes": [],
                "notes": "Natural paper and brush cues tucked cleanly under voice.",
            },
        }

    monkeypatch.setattr(google_provider, "analyze_video", fake_analyze_sound)
    snd = critic_adapter.critique_sound(clip, style_slug="saas-product-demo")
    assert snd["mode"] == "sound" and snd["verdict"] == "pass" and snd["archetype_match"] is True
