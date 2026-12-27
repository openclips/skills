"""Comprehensive unit & integration tests for video rendering, timeline, audio, and prompt craft.

Covers:
- HyperFrames local bin + sandbox cache/lock dirs, workspace-relative cast keep/add_ref,
  failed/uncertain draw preserving one-time study ref, and V2A <4s segment merging.
- Scene beat & framing cut_times + pre-render warnings, skipping beat media in auto visuals,
  ground_luma & dark ink dim threshold, letterbox detection on sheets & keyframes,
  YuNet face-in-caption-band check, and data-last-reveal before card-to-full move.
- Music onset analysis + land_lift_at_s/land_end_at_s auto from_s, pre-spend WPM estimate,
  presenter take duration vs voice & height mismatch, and explicit voice_file measured duration.
- Phrase-aware caption chunking & cut clamping, _hi_dark contrast floor + stress_colour pin,
  HyperFrames chip margins, full-phrase boxed captions, ink end-sheet, marked punctuation,
  scaled endWords timings, per-shot camera lock, unbranded macro, _without_people
  dangling conjunctions, cutaway/sheet presenter & skin cue stripping, and close-only hand cues.
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import audio as audio_adapter
from adapters import face, pictures, renderer, video_engine
from core import catalog, files, frames, jobs, page, plans, prompt, runs, status, timeline, tools, video_verify
from tests import corekit
from tools import audio_analyze


def _png_bytes(img_bgr: np.ndarray) -> bytes:
    ok, buf = cv2.imencode(".png", img_bgr)
    assert ok
    return buf.tobytes()


# --- Packet 2A: HyperFrames sandbox, Cast/Draw reliability & tools ------------------------------


def test_imp148_renderer_local_bin_and_sandbox_cache_dirs(tmp_path, monkeypatch):
    monkeypatch.delenv("HYPERFRAMES_CACHE_DIR", raising=False)
    monkeypatch.delenv("HYPERFRAMES_RENDER_LOCK_DIR", raising=False)
    monkeypatch.delenv("HYPERFRAMES_EXTRACT_CACHE_DIR", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    monkeypatch.delenv("OPENCLIPS_HYPERFRAMES_BIN", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    work1 = tmp_path / "run-1" / "comp"
    work2 = tmp_path / "run-2" / "comp"
    work1.mkdir(parents=True)
    work2.mkdir(parents=True)
    env1 = renderer.environment(work_dir=work1)
    env2 = renderer.environment(work_dir=work2)
    expected_shared = tmp_path / "home" / ".cache" / "hyperframes"
    assert env1["HYPERFRAMES_CACHE_DIR"] == str(expected_shared)
    assert env2["HYPERFRAMES_CACHE_DIR"] == str(expected_shared)
    assert env1["HYPERFRAMES_RENDER_LOCK_DIR"] == str(expected_shared / "locks")
    assert Path(env1["HYPERFRAMES_CACHE_DIR"]).is_dir()
    assert Path(env1["HYPERFRAMES_RENDER_LOCK_DIR"]).is_dir()
    assert not (work1 / ".hyperframes-cache").exists()
    assert not (work2 / ".hyperframes-cache").exists()

    # Sandbox fallback: when no shared cache dir is writable, falls back cleanly to work_dir
    monkeypatch.setattr(renderer, "shared_cache_dir", lambda *a, **kw: None)
    env_sbx = renderer.environment(work_dir=work1)
    assert env_sbx["HYPERFRAMES_CACHE_DIR"] == str(work1 / ".hyperframes-cache")
    assert env_sbx["HYPERFRAMES_RENDER_LOCK_DIR"] == str(work1 / ".hyperframes-cache" / "locks")
    assert Path(env_sbx["HYPERFRAMES_CACHE_DIR"]).is_dir()

    # Discover pinned VERSION inside npm _npx cache even when a newer version is cached alongside it
    npm_cache = tmp_path / "npm-cache"
    newer_pkg = npm_cache / "_npx" / "aaa_newer" / "node_modules" / "hyperframes"
    newer_bin = npm_cache / "_npx" / "aaa_newer" / "node_modules" / ".bin" / "hyperframes"
    newer_pkg.mkdir(parents=True)
    newer_bin.parent.mkdir(parents=True)
    (newer_pkg / "package.json").write_text(json.dumps({"name": "hyperframes", "version": "9.9.9"}), encoding="utf-8")
    (newer_pkg / "cli.js").write_text("#!/usr/bin/env node\n", encoding="utf-8")
    newer_bin.symlink_to(newer_pkg / "cli.js")

    pinned_pkg = npm_cache / "_npx" / "zzz_pinned" / "node_modules" / "hyperframes"
    pinned_bin = npm_cache / "_npx" / "zzz_pinned" / "node_modules" / ".bin" / "hyperframes"
    pinned_pkg.mkdir(parents=True)
    pinned_bin.parent.mkdir(parents=True)
    (pinned_pkg / "package.json").write_text(json.dumps({"name": "hyperframes", "version": renderer.VERSION}), encoding="utf-8")
    (pinned_pkg / "cli.js").write_text("#!/usr/bin/env node\n", encoding="utf-8")
    pinned_bin.symlink_to(pinned_pkg / "cli.js")

    monkeypatch.setenv("npm_config_cache", str(npm_cache))
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    assert renderer.local_bin() == pinned_bin
    assert renderer.command() == [str(pinned_bin)]

    # Explicit OPENCLIPS_HYPERFRAMES_BIN takes priority
    explicit = tmp_path / "my-hf"
    explicit.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("OPENCLIPS_HYPERFRAMES_BIN", str(explicit))
    assert renderer.local_bin() == explicit


def test_imp110_cast_keep_and_add_ref_accept_workspace_relative_paths(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Rel Brand"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
    scoped = ws.for_account(acc)

    logo_path = scoped.root / "inbox" / "logo.png"
    logo_path.parent.mkdir(parents=True, exist_ok=True)
    img = np.full((128, 128, 3), 200, dtype=np.uint8)
    logo_path.write_bytes(_png_bytes(img))

    # Relative path inside account workspace works cleanly
    kept = tools.call(ws, "cast", {
        "action": "keep",
        "account": acc,
        "board": board,
        "asset": "brand-logo",
        "file": "inbox/logo.png",
        "name": "Rel Brand logo",
        "what": "Wordmark PNG",
        "rights": "mine",
    })
    assert kept["ok"], kept["errors"]
    assert kept["asset"]["id"] == "brand-logo"

    # Relative path also works for add_ref
    added = tools.call(ws, "cast", {
        "action": "add_ref",
        "account": acc,
        "board": board,
        "files": ["inbox/logo.png"],
        "rights": "mine",
    })
    assert added["ok"] and len(added["kept"]) == 1

    # Traversal outside workspace is refused
    escape = tools.call(ws, "cast", {
        "action": "keep",
        "account": acc,
        "board": board,
        "asset": "bad-logo",
        "file": "../../../../etc/passwd",
        "name": "Bad",
        "what": "Bad",
        "rights": "mine",
    })
    assert not escape["ok"]


def test_imp152_failed_or_uncertain_draw_does_not_burn_study_reference(tmp_path, monkeypatch):
    easel = corekit.easel(monkeypatch, tmp_path / "registry", corekit.REGISTRY)
    ws = corekit.stage(tmp_path / "ws")
    board_id = tools.call(ws, "style", {"action": "new", "name": "Studio"})["board"]["id"]

    # Add a study reference for `prop` (which allows `study: first`)
    ref_file = tmp_path / "study.png"
    ref_file.write_bytes(corekit.png((90, 120, 140)))
    added = tools.call(ws, "cast", {
        "action": "add_ref",
        "board": board_id,
        "files": [str(ref_file)],
        "rights": "study",
        "shows": "shop",
    })
    assert added["ok"]

    shop_args = {
        "action": "draw",
        "board": board_id,
        "asset": "shop",
        "kind": "prop",
        "name": "Corner Mug",
        "what": "red enamel mug",
        "signature": "chipped rim",
    }
    first_est = tools.call(ws, "cast", shop_args)
    assert first_est["ok"], first_est["errors"]
    assert len(first_est["estimate"]["leaves"]) == 1

    # First draw goes UNCERTAIN (network response lost -> job state == "uncertain")
    easel.lose = "network dropped"
    started = tools.call(ws, "cast", {
        "action": "draw",
        "board": board_id,
        "asset": "shop",
        "approve": {"estimate": first_est["estimate"]["digest"], "said": "yes"},
    })
    assert started["ok"]
    corekit.work(ws)
    j1 = corekit.job_json(ws, started["job"]["id"])
    assert j1["state"] == "uncertain"

    # Second draw STILL carries the study reference (not burned by uncertain job!)
    easel.lose = None
    retry_est = tools.call(ws, "cast", {"action": "draw", "board": board_id, "asset": "shop"})
    assert retry_est["ok"] and len(retry_est["estimate"]["leaves"]) == 1
    assert not any("guided the first draw" in w for w in retry_est["warnings"])

    # Also verify a `failed` job does not burn the study reference
    assert board_ops_study_check(ws, board_id, started["job"]["id"])

    # Once a draw completes (`done`), the next draw goes without the study reference
    started2 = tools.call(ws, "cast", {
        "action": "draw",
        "board": board_id,
        "asset": "shop",
        "approve": {"estimate": retry_est["estimate"]["digest"], "said": "yes"},
    })
    assert started2["ok"]
    corekit.work(ws)
    j2 = corekit.job_json(ws, started2["job"]["id"])
    assert j2["state"] == "done"

    third_est = tools.call(ws, "cast", {"action": "draw", "board": board_id, "asset": "shop"})
    assert third_est["ok"] and third_est["estimate"]["leaves"] == []
    assert any("guided the first draw" in w for w in third_est["warnings"])


def board_ops_study_check(ws, board_id: str, job_id: str) -> bool:
    from core import board_ops
    return not board_ops._study_spent([{"job": job_id}], {job_id: {"id": job_id, "state": "failed"}})


def test_imp160_v2a_merges_short_cue_segments():
    merged = audio_analyze.normalize_v2a_segments(
        [
            (0.0, 2.5, "pour fizz"),
            (2.5, 10.0, "can pop"),
            (10.0, 12.0, "cap click"),
            (12.0, 20.0, "table set"),
        ],
        total_duration_s=20.0,
        min_segment_s=4.0,
    )
    assert len(merged) == 2
    assert all((e - s) >= 4.0 for s, e, _ in merged)
    assert merged[0][0] == 0.0 and merged[-1][1] == 20.0
    assert "pour fizz" in merged[0][2] and "can pop" in merged[0][2]


# --- Video verification, letterbox, face-in-caption & scene reveal ------------------------------


def test_imp047_112_118_113_cut_times_beats_framing_and_skip_beat_media(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Data Corp"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "data-news-breakdown"})["board"]["id"]
    scoped = ws.for_account(acc)

    scene1 = scoped.root / "scenes" / "s1.html"
    scene2 = scoped.root / "scenes" / "s2.html"
    scene1.parent.mkdir(parents=True, exist_ok=True)
    scene1.write_text('<div data-composition-id="b1" data-last-reveal="4.0"></div>', encoding="utf-8")
    scene2.write_text('<div data-composition-id="b2"></div>', encoding="utf-8")
    clip_file = scoped.root / "raw" / "street.mp4"
    clip_file.parent.mkdir(parents=True, exist_ok=True)
    clip_file.write_bytes(b"\x00" * 16)

    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["instagram/reel"],
        "items": [{"id": "street", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seen": "Street at dusk", "seconds": 5}]}],
        "edit": {
            "framing": [{"start": 6.0, "end": 10.0, "presenter": "full"}],
            "beats": [
                {"id": "b1", "device": "scene", "start": 0.0, "end": 5.0, "scene": "scenes/s1.html", "media": ["raw/street.mp4"]},
                {"id": "b2", "device": "scene", "start": 5.0, "end": 12.0, "scene": "scenes/s2.html"},
            ],
            "captions": [{"text": "Cut crossing beat", "start": 4.9, "end": 5.5}],
        },
    }
    tl = timeline.compile_timeline(
        scoped, "r_test",
        plan=plan,
        manifest_rows={"street": {"id": "street-r1-a", "item": "street", "job": "video", "file": "raw/street.mp4", "seconds": 5.0}},
        size_record=frames.size("instagram/reel"),
    )
    # `street` was already mounted in beat `b1.media`, so auto-placement skips it
    assert tl["tracks"]["visuals"] == []
    # cut_times includes scene beat boundary 5.0 and framing boundaries 6.0, 10.0
    assert 5.0 in tl["diagnostics"]["cut_times"]
    assert 6.0 in tl["diagnostics"]["cut_times"]
    assert 10.0 in tl["diagnostics"]["cut_times"]
    # `data-news-breakdown` ground_luma propagated into timeline
    assert tl["ground_luma"] == 25.0

    # in `plan check`: late scene reveal (4.0 s vs full-frame cover at 5.4 s -> 1.4 s < 1.5 s)
    # AND caption crossing scene beat join at 5.0 s
    checked = plans.check(scoped, plan)
    assert checked["errors"] == [], checked["errors"]
    codes = {w["code"] for w in checked["warnings"] if isinstance(w, dict)}
    assert "scene_late_reveal" in codes
    assert any("runs across the cut at 5.00 s" in str(w) for w in checked["warnings"])


def test_imp114_119_ground_luma_and_dark_ink_dim_threshold():
    # Declared ground_luma=25 -> threshold=20.0 (data-news-breakdown charts at luma 24 do NOT false-alarm)
    tl_data = {"ground_luma": 25.0, "surface": "dark", "colours": {"ink": "#0c111d"}, "tracks": {"beats": []}}
    assert video_verify._resolve_dim_luma(tl_data) == 20.0

    # Dark teal ink (#0c3b3a, BT.601 luma ~44.8) on scene-led film -> threshold ~29.1 (32-44 teal frames clean)
    tl_teal = {
        "surface": "dark",
        "colours": {"ink": "#0c3b3a"},
        "tracks": {"beats": [{"id": "b1", "scene": "s.html", "needs_html": True}]},
    }
    thr_teal = video_verify._resolve_dim_luma(tl_teal)
    assert 25.0 <= thr_teal <= 31.0

    # Footage-only dark film with no ground_luma and no scene beats keeps default 45.0
    tl_footage = {"surface": "dark", "colours": {"ink": "#111827"}, "tracks": {"beats": []}}
    assert video_verify._resolve_dim_luma(tl_footage) == video_engine.DIM_LUMA

    # scan_frames respects custom dim_luma parameter
    frames_32 = [np.full((64, 64, 3), 32, dtype=np.uint8) for _ in range(30)]
    assert len(video_engine.scan_frames(frames_32, 30.0, dim_luma=45.0)["dim_spans"]) == 1
    assert video_engine.scan_frames(frames_32, 30.0, dim_luma=25.0)["dim_spans"] == []


def test_imp080_letterbox_detection_and_board_page_flag(tmp_path):
    # Clean full-bleed bright frame -> not flagged
    clean = np.full((200, 200, 3), 160, dtype=np.uint8)
    assert pictures.detect_letterbox_bands(_png_bytes(clean))["flagged"] is False

    # Bottom 12% black letterbox bar -> flagged
    barred = np.full((200, 200, 3), 160, dtype=np.uint8)
    barred[176:, :] = 0
    res = pictures.detect_letterbox_bands(_png_bytes(barred))
    assert res["flagged"] is True
    assert res["bottom_frac"] == pytest.approx(0.12, abs=0.01)
    assert "bottom" in res["reason"]

    # Board page HTML displays flagged warning badge
    cand = {
        "take": "sheet-r1-a", "file": "boards/b_1/assets/room/sheet-r1-a.png",
        "seen": "abc123", "decision": None, "job": "j_1", "model": "m", "usd": 0.14,
        "basis": "list", "prompt": "room", "sent": [], "flagged": True, "letterbox": res,
    }
    html_snippet = page._candidate({"id": "room"}, cand, "b_1")
    assert "letterbox flagged" in html_snippet
    assert "Flagged before approval" in html_snippet


def test_imp071_face_in_caption_band_detection(tmp_path, monkeypatch):
    img_path = tmp_path / "kf.png"
    img = np.full((1000, 560, 3), 120, dtype=np.uint8)
    cv2.imwrite(str(img_path), img)

    monkeypatch.setattr(face, "available", lambda: True)
    # Face box y=500..650 (ratio 0.50..0.65) overlaps default caption band (0.58..0.72)
    monkeypatch.setattr(
        face, "detect_face_box",
        lambda frame, **kw: {"x": 150.0, "y": 500.0, "w": 220.0, "h": 150.0, "eye_y": 540.0, "eye_y_ratio": 0.54, "score": 0.95},
    )
    hit = face.check_face_in_caption_band(img_path, is_video=False)
    assert hit["collides"] is True and hit["colliding_frames"] == 1

    # High face box y=180..360 (ratio 0.18..0.36) stays clear of caption band
    monkeypatch.setattr(
        face, "detect_face_box",
        lambda frame, **kw: {"x": 150.0, "y": 180.0, "w": 200.0, "h": 180.0, "eye_y": 240.0, "eye_y_ratio": 0.24, "score": 0.95},
    )
    ok = face.check_face_in_caption_band(img_path, is_video=False)
    assert ok["collides"] is False


# --- Packet 2C: Music onsets, WPM pre-spend check, presenter guards & voice_file duration -------


def test_imp036_070_music_onset_analysis_and_auto_from_s(tmp_path):
    sr = 8000
    # 20 s track: 3.5 s silence, 4.5 s soft intro (-26 dB), 8.0 s loud lift (-6 dB) at t=8.0 s, 4.0 s silent tail
    t_all = np.arange(int(sr * 20.0)) / sr
    tone = np.sin(2.0 * np.pi * 220.0 * t_all)
    env = np.zeros_like(t_all)
    env[int(sr * 3.5) : int(sr * 8.0)] = 0.05
    env[int(sr * 8.0) : int(sr * 16.0)] = 0.50
    mono = tone * env

    info = audio_adapter.analyze_music_pcm(mono, sr=sr, requested_s=15.0)
    assert info["duration_s"] == pytest.approx(20.0, abs=0.05)
    assert 3.3 <= info["opening_silence_s"] <= 3.7
    assert info["lift_s"] is not None and 7.5 <= info["lift_s"] <= 8.5
    assert 15.8 <= info["end_s"] <= 16.2
    assert len(info["warnings"]) >= 2  # both length delta > 2 s and opening silence > 2 s

    # Verify compile_timeline computes `from_s` automatically from `land_lift_at_s` and `land_end_at_s`
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Audio Brand"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
    scoped = ws.for_account(acc)

    bed_wav = scoped.path("runs", "r_m1", "raw", "bed.wav")
    bed_wav.parent.mkdir(parents=True, exist_ok=True)
    audio_adapter.write_wav(bed_wav, np.zeros((1, audio_adapter.SR), dtype=np.float64))

    rows_map = {
        "bed": {
            "id": "bed-r1-a", "item": "bed", "job": "music", "file": "raw/bed.wav", "seconds": 20.0,
            "music_analysis": {"duration_s": 20.0, "opening_silence_s": 3.5, "lift_s": 10.0, "end_s": 18.0, "onsets_s": [3.5, 10.0]},
        },
    }
    plan_lift = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [],
        "edit": {
            "audio": {"music_cues": [{"file": "bed", "at_s": 0.0, "land_lift_at_s": 4.5}]},
        },
    }
    tl_lift = timeline.compile_timeline(
        scoped, "r_m1",
        plan=plan_lift,
        manifest_rows=rows_map,
        size_record=frames.size("instagram/reel"),
    )
    assert tl_lift["tracks"]["audio"]["music_cues"][0]["from_s"] == pytest.approx(5.5, abs=0.01)

    plan_end = {
        **plan_lift,
        "edit": {"audio": {"music_cues": [{"file": "bed", "at_s": 0.0, "land_end_at_s": 14.0}]}},
    }
    tl_end = timeline.compile_timeline(
        scoped, "r_m1",
        plan=plan_end,
        manifest_rows=rows_map,
        size_record=frames.size("instagram/reel"),
    )
    assert tl_end["tracks"]["audio"]["music_cues"][0]["from_s"] == pytest.approx(4.0, abs=0.01)


def test_imp095_pre_spend_voice_wpm_duration_warning(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Script Brand"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
    scoped = ws.for_account(acc)

    # 30 words at 150 WPM = ~12 s vs 75 s target -> voice_duration_mismatch warning pre-spend
    short_plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [{"id": "vo", "job": "voice", "text": " ".join(["word"] * 30)}],
        "edit": {"talk_s": 75.0},
    }
    checked = plans.check(scoped, short_plan)
    w_codes = {w["code"] for w in checked["warnings"] if isinstance(w, dict)}
    assert "voice_duration_mismatch" in w_codes

    # 185 words at 150 WPM = ~74 s vs 75 s target -> within +/-15%, zero warning
    good_plan = {
        **short_plan,
        "items": [{"id": "vo", "job": "voice", "text": " ".join(["word"] * 185)}],
    }
    checked_ok = plans.check(scoped, good_plan)
    w_codes_ok = {w["code"] for w in checked_ok["warnings"] if isinstance(w, dict)}
    assert "voice_duration_mismatch" not in w_codes_ok


def test_imp094_presenter_duration_and_size_mismatch_warnings(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Pres Brand"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "youtube-editorial"})["board"]["id"]
    scoped = ws.for_account(acc)

    plan = {
        "version": 1, "kind": "video", "format": "long-episode", "board": board,
        "sizes": ["youtube/video-1080p"],
        "items": [
            {"id": "vo", "job": "voice", "says": "Short intro script."},
            {"id": "pres", "job": "presenter", "audio_ref": "vo", "assets": []},
        ],
    }
    rows = [
        {"id": "vo-r1-a", "item": "vo", "job": "voice", "seconds": 70.28},
        {"id": "pres-r1-a", "item": "pres", "job": "presenter", "seconds": 70.16, "width": 1920, "height": 1072, "fps": 25},
    ]
    warns = runs._presenter_take_warnings(plan, rows, {"vo-r1-a", "pres-r1-a"})
    assert any("talk_s: 70.16" in w for w in warns)
    assert any("1920x1072" in w and "1920x1080" in w for w in warns)


def test_imp107_explicit_voice_file_measures_actual_duration(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Voice Trim"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "data-news-breakdown"})["board"]["id"]
    scoped = ws.for_account(acc)

    trimmed_wav = scoped.path("runs", "r_v1", "edit", "trimmed.wav")
    trimmed_wav.parent.mkdir(parents=True, exist_ok=True)
    # Write real 4.0 s WAV file (while manifest voice row claims untrimmed 12.5 s)
    audio_adapter.write_wav(trimmed_wav, np.zeros((1, audio_adapter.SR * 4), dtype=np.float64))

    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [],
        "edit": {"audio": {"voice_file": "edit/trimmed.wav"}},
    }
    tl = timeline.compile_timeline(
        scoped, "r_v1",
        plan=plan,
        manifest_rows={"vo": {"id": "vo-r1-a", "item": "vo", "job": "voice", "file": "raw/vo.wav", "seconds": 12.5}},
        size_record=frames.size("instagram/reel"),
    )
    assert tl["tracks"]["audio"]["voice_seconds"] == pytest.approx(4.0, abs=0.05)


# --- Packet 2D: Video typography, palette & prompt hygiene --------------------------------------


def test_imp087_phrase_aware_chunking_pregap_borrow_and_cut_clamp():
    # Glue word `a` should carry forward with `PM` rather than stranding `always a | PM`
    words = [
        {"word": "always", "start": 0.0, "end": 0.25},
        {"word": "a", "start": 0.25, "end": 0.35},
        {"word": "PM", "start": 0.35, "end": 0.55},
        {"word": "role", "start": 0.55, "end": 0.85},
    ]
    cues = timeline.chunk_captions(words, max_words=2, max_chars=20)
    assert not cues[0]["text"].endswith(" a")
    assert any("a PM" in c["text"] for c in cues)

    # Pre-gap borrowing + cut clamping: short word `right?` at 2.70-2.78 before cut at 3.00
    # borrows from gap before 2.70 instead of extending to 3.05 across the 3.00 cut!
    words_cut = [
        {"word": "Done", "start": 0.2, "end": 0.6},
        {"word": "right?", "start": 2.68, "end": 2.78},
        {"word": "Next", "start": 3.25, "end": 3.65},
    ]
    cues_cut = timeline.chunk_captions(words_cut, max_words=2, min_dur_s=0.35, cut_times=[3.0], cut_clear_s=0.2)
    right_cue = next(c for c in cues_cut if c["text"] == "right?")
    assert right_cue["end"] <= 2.80 + 1e-6  # respects 0.2 s clearance before 3.00 cut
    assert right_cue["start"] < 2.68        # borrowed display time from silent gap before 2.68


def test_imp089_hi_dark_preserves_vivid_accent_and_honors_pinned_stress_colour(tmp_path):
    # Vivid mid-tone orange (#f47c55, ~7:1 on #141418) stays exact #f47c55 instead of pastel #f9baa5
    assert timeline._hi_dark("#f47c55", ground="#141418") == "#f47c55"
    # Very dark navy (#102040) gets brightened to clear contrast floor
    lifted = timeline._hi_dark("#102040", ground="#111827")
    assert lifted != "#102040"
    assert timeline._contrast(lifted, "#111827") >= 5.5

    # Board can pin look.captions.stress_colour
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Pin Brand"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "podcast-interview-clip"})["board"]["id"]
    patched = tools.call(ws, "style", {
        "action": "patch", "account": acc, "board": board,
        "look_patch": {"captions": {"stress_colour": "#f47c55"}},
        "reason": "Pin brand orange for outline caption stress",
    })
    assert patched["ok"], patched["errors"]
    gfx = timeline.load_graphics_look(ws.for_account(acc), board)
    assert gfx["colours"]["hi_dark"] == "#f47c55"
    assert gfx["captions"]["stress_colour"] == "#f47c55"


def test_imp055_100_122_123_034_hyperframes_typography_and_end_sheet():
    # trailing punctuation pulled inside <em class="serif-em">
    assert video_engine._render_marked_html("Hear the full *episode*.") == 'Hear the full <em class="serif-em">episode.</em>'
    assert video_engine._render_marked_html("*Fast*, clean!") == '<em class="serif-em">Fast,</em> clean!'

    tl = {
        "canvas": {"width": 1080, "height": 1920, "fps": 30},
        "duration_s": 10.0,
        "surface": "dark",
        "colours": {"accent": "#f47c55", "ink": "#0c3b3a", "paper": "#f8fafc", "on_accent": "#0c3b3a", "hi_dark": "#f47c55"},
        "tracks": {
            "visuals": [],
            "beats": [],
            "captions": [{"text": "Ship faster", "start": 1.0, "end": 3.0, "ground": "box", "stress": "chip", "motion": "kinetic"}],
            "end_card": {"enabled": True, "mode": "sheet", "start": 6.0, "duration_s": 4.0, "headline": "Hear the full *episode*.", "url": "example.com"},
        },
    }
    doc = video_engine._build_hyperframes_html(tl)
    # wider stress chip margin
    assert "margin: 0 0.24em;" in doc
    # boxed kinetic caption reveals full phrase immediately with per-word highlight
    assert "const boxed = !/bare|outline/.test(el.className);" in doc
    assert "OpenClipsTimeline.set(ws, { opacity: 0.56 });" in doc
    # end-sheet uses Board ink instead of hardcoded #121319/#0a0b0f
    assert "color-mix(in srgb, var(--ink) 92%, #000000)" in doc
    assert "#121319" not in doc
    # inside end-sheet headline
    assert '<em class="serif-em">episode.</em>' in doc
    # endWords scales timings by duration
    assert "const ts = Math.min(1.0, Math.max(0.42, avail / 3.6));" in doc


def test_imp067_068_079_097_098_159_prompt_hygiene():
    # _without_people strips dangling `; while ` cleanly
    finish = "Fine mist hangs in the light; human figures hold natural unretouched skin and posture, while stone, weathered timber, iron, and heavy cloth show real wear."
    cleaned = prompt._without_people(finish)
    assert "; while " not in cleaned.lower()
    assert "stone, weathered timber, iron, and heavy cloth show real wear" in cleaned

    # camera_lock_cue stays scoped to the locked shot inside a mixed multi-shot take
    vs = {
        "video_syntax": {
            "multi_shot": "timed_cuts",
            "camera_lock_cue": "Camera stays completely locked on tripod with zero shake.",
        }
    }
    multi = prompt.clip(
        [
            {"seen": "Mara steps forward into the kitchen", "camera": "slow push in", "seconds": 3},
            {"seen": "Macro of matte kettle spout pouring water", "camera": "static macro", "scale": "macro", "seconds": 2},
        ],
        assets=[{"name": "Mara", "what": "barista", "signature": "apron"}],
        needs=vs,
        has_people=True,
        realism_tier="documentary_studio",
    )
    lines = multi.splitlines()
    shot1_line = next(ln for ln in lines if "Mara steps forward" in ln)
    shot2_line = next(ln for ln in lines if "matte kettle spout" in ln)
    assert "locked on tripod" not in shot1_line
    assert "locked on tripod" in shot2_line
    # macro product shot adds unbranded clause
    assert "unbranded surfaces with no lettering or logos" in shot2_line

    # non-person cutaway / place sheet drops presenter framing & facial skin cues
    nsp_style = catalog.load_pack("natural-studio-presenter")["style_md"]["body"]
    cutaway = prompt.build(
        shows="Macro of a mechanical keyboard on a walnut desk, slow slide to the right.",
        style=nsp_style,
        needs={},
        scales=["macro"],
        people=False,
    )
    assert "locked-off camera at seated eye level" not in cutaway.lower()
    assert "squares up to the lens" not in cutaway.lower()
    assert "pores" not in cutaway.lower()
    assert "peach fuzz" not in cutaway.lower()

    # medium/wide shot in light-editorial-brand omits hand-entering-from-lower-edge cue
    leb_style = catalog.load_pack("light-editorial-brand")["style_md"]["body"]
    wide_shot = prompt.build(
        shows="Wide establishing view of a sunlit ceramic studio table with nobody in it.",
        style=leb_style,
        needs={},
        scales=["ws"],
        nobody=True,
    )
    assert "hand entering from the lower edge" not in wide_shot.lower()
