"""Regression & contract suite for the OpenClips single-key UX, renderer lint, Money Gate,
prompt precedence, review guards, bookkeeping, dark-narrative pack, and skills overhaul."""
from __future__ import annotations

import json
import math
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from adapters import audio as audio_adapter, video_engine, video_lab
from adapters.providers import Refused as ProviderRefused, openclips_api
from core import data, draw, files, guide, jobs, plans, prompt, render_ops, runs, tools, where
from tests import corekit

ROOT = Path(__file__).resolve().parent.parent


def _make_real_mp4(path: Path, *, seconds: float = 2.0, freq_hz: float = 220.0) -> Path:
    """Create a tiny real local H.264 + AAC MP4 using ffmpeg (zero network, ~0.2s)."""
    ffmpeg = audio_adapter.resolve_media_binary("ffmpeg")
    assert ffmpeg, "ffmpeg required for local media fixture"
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c=#182030:s=320x180:r=24:d={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency={freq_hz}:sample_rate=48000:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(path),
        ],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        check=True,
    )
    assert proc.returncode == 0 and path.is_file()
    return path


# ---------------------------------------------------------------------------
# 1. Single-Key OPENCLIPS_API_KEY UX (Zero BYTEPLUS_API_KEY Needed)
# ---------------------------------------------------------------------------

def test_deep_audio_works_locally_at_zero_cost_with_only_openclips_key(tmp_path, only_keys):
    only_keys({"OPENCLIPS_API_KEY": "oc-single-key"})
    mp4 = _make_real_mp4(tmp_path / "tone.mp4", seconds=3.5, freq_hz=210.0)

    est = video_lab.estimate_video_lab_cost(
        "deconstruct", mp4, deep_audio=True, telemetry_only=False, duration_override_s=20.0,
    )
    assert len(est["rows"]) == 2
    deep_row = next(r for r in est["rows"] if "deep_audio" in r["step"])
    assert deep_row["provider"] == "local"
    assert deep_row["usd"] == 0.0
    assert all(lv["to"] != "byteplus" for lv in est["leaves"])

    dna = video_lab.extract_deep_audio_dna(mp4, tmp_path / "dna", allow_external=False)
    assert dna["enabled"] is True
    assert dna["source"] == "local_ffmpeg_spectral"
    assert dna["estimated_usd"] == 0.0
    assert "BYTEPLUS_API_KEY" not in json.dumps(dna)
    assert dna["archetype"] in ("voice_over_music", "voice_plus_sfx_only", "music_plus_foley", "ambient_or_silent")


def test_telemetry_only_review_never_calls_network_even_with_all_keys_set(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Offline QA"})["account"]
    mp4 = _make_real_mp4(tmp_path / "clip.mp4", seconds=2.0)

    # All fake keys are set by tests/conftest.py AND sockets are blocked.
    # Even if a caller explicitly passes transcribe=True + deep_audio=True with telemetry_only=True,
    # ZERO outbound calls may fire.
    res = tools.call(ws, "account", {
        "action": "scout",
        "account": acc,
        "sub_action": "review",
        "payload": {"source": str(mp4), "telemetry_only": True, "transcribe": True, "deep_audio": True},
    })
    assert res["ok"] is True, res
    vl = res["video_lab"]
    assert vl["cost_usd"] == 0.0
    assert vl["verdict"] == "MEASURED_ONLY"
    assert vl["telemetry"]["speech"]["provider"] == "skipped"
    assert vl["telemetry"]["audio_dna"]["source"] == "local_ffmpeg_spectral"
    assert vl["telemetry"].get("contact_sheets"), "Expected $0 contact sheets on telemetry_only review"
    assert vl["coverage"]["not_checked"], "Expected explicit Not Checked disclosure"
    assert "apply the listed P0/P1 edits" not in res["next"].get("ask", "")


def test_transcribe_surfaces_real_provider_error_instead_of_missing_key(tmp_path, monkeypatch, only_keys):
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key"})
    mp4 = _make_real_mp4(tmp_path / "speech.mp4", seconds=1.5)

    def _boom(*_a, **_kw):
        raise RuntimeError("HTTP 404 /media/transcripts/ not found")

    monkeypatch.setattr(video_lab.openclips_api, "submit", _boom)
    res = video_lab.transcribe_video_audio(mp4, 1.5, work_dir=tmp_path / "asr")
    assert res["provider"] == "none"
    assert "HTTP 404" in (res.get("error") or "")
    assert "No ASR API key configured" not in (res.get("skipped_reason") or "")


def test_openclips_preview_cost_supports_transcript_route(monkeypatch):
    seen_urls: list[str] = []
    monkeypatch.setattr(openclips_api, "_auth", lambda: ("https://api.test", {"Authorization": "Bearer x"}))
    monkeypatch.setattr(openclips_api, "discover_workspace", lambda *_a, **_k: "ws_42")

    def _fake_call(method, url, headers=None, payload=None, timeout=30):
        seen_urls.append(url)
        return {"credits": 1, "usd": 0.0125}

    monkeypatch.setattr(openclips_api.network, "call", _fake_call)
    out = openclips_api.preview_cost(
        {"name": "openclips-scribe", "media_tool": "transcript"},
        {"media_tool": "transcript", "creative_id": 42, "seconds": 12.0},
    )
    assert seen_urls == ["https://api.test/api/workspaces/ws_42/media/transcripts/preview_cost/"]
    assert "/None/" not in seen_urls[0]
    assert out["credits"] == 1


# ---------------------------------------------------------------------------
# 2. P0 Renderer Font Hygiene & Non-Looping Next
# ---------------------------------------------------------------------------

def test_hyperframes_html_declares_every_emitted_font_and_has_no_negative_z_index(tmp_path):
    tl = {
        "version": 1, "run_id": "r_min", "board_id": "b1",
        "canvas": {"width": 1920, "height": 1080, "fps": 30, "shape": "16:9"},
        "colours": {"accent": "#d97745", "ink": "#0b0d11", "paper": "#e9e6df", "on_accent": "#0b0d11"},
        "fonts": {},
        "tracks": {"visuals": [], "beats": [], "captions": [], "audio": {}, "end_card": {"enabled": False}},
        "duration_s": 2.0,
    }
    comp = video_engine._stage_hyperframes_comp(tl, tmp_path / "min_comp")
    html = (comp / "index.html").read_text(encoding="utf-8")
    assert "Cormorant Garamond" not in html
    assert "Plus Jakarta Sans" not in html
    assert "z-index: -1" not in html
    assert html.count("@font-face") >= 1


def test_deterministic_render_failure_stops_next_from_looping_until_plan_changes(tmp_path, monkeypatch):
    corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Loop Guard"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "dark-narrative"})["board"]["id"]
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["1280x720"],
        "items": [{"id": "c1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p",
                   "shots": [{"seconds": 5, "seen": "Slow push on desk."}]}],
        "edit": {"visuals": [{"id": "c1", "duration_s": 5.0}], "beats": []},
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert chk["ok"], chk
    run_id = chk["run"]["id"]
    acc_ws = ws.for_account(acc)

    # Plant a completed raw clip so run_next reaches _finish()
    raw_mp4 = acc_ws.path("runs", run_id, "raw", "c1-r1-a.mp4")
    raw_mp4.parent.mkdir(parents=True, exist_ok=True)
    raw_mp4.write_bytes(b"fake-clip")
    clip_sha = files.sha256(raw_mp4)
    from core import jobs as _jobs_mod
    run_doc = files.run(acc_ws, run_id)
    run_doc["takes"] = [{"id": "c1-r1-a", "item": "c1", "round": 1, "letter": "a", "job": "j_11111111", "from": {"item": "0" * 64, "style": "0" * 64, "assets": {}, "rows": []}}]
    files.save_run(acc_ws, run_doc)
    files.save_manifest(acc_ws, run_id, {
        "version": 1,
        "rows": [{
            "id": "c1-r1-a", "item": "c1", "job": "video", "source": "generated", "file": "raw/c1-r1-a.mp4",
            "sha256": clip_sha, "bytes": 9, "width": 1280, "height": 720, "seconds": 5.0,
            "model": "loom-1", "usd": 0.5, "record": "jobs/j_11111111.json",
            "from": {"item": "0" * 64, "style": "0" * 64, "assets": {}, "rows": []}, "at": "2026-12-17T00:00:00Z",
        }],
    })
    shown = {
        "run": {"id": run_id, "board": board, "format": "short-edit", "kind": "video", "plan": chk["digest"]},
        "items": [{"id": "c1", "job": "video", "state": "made", "row": "c1-r1-a", "current": ["c1-r1-a"], "waits": None, "rows": ["c1-r1-a"]}],
        "rows": files.manifest(acc_ws, run_id)["rows"],
        "outputs": [{"size": "1280x720", "state": "to draw", "output": None}],
        "report": None, "verdicts": {}, "waits": [],
        "stale": [], "errors": [], "warnings": [], "jobs": [], "money": {"spent_usd": 0.5, "held_usd": 0.0, "uncertain_usd": 0.0},
        "estimate": chk["estimate"], "sends": [], "ready": [], "no": [], "unrecorded": [], "left": [], "tests": [], "trial": [],
    }

    draw.record_failure(
        acc_ws,
        run_id,
        [{"class": "machine", "field": "engine", "rule": "lint", "got": "font lint error", "fix": "Fix fonts."}],
        plan_digest=chk["digest"],
    )
    nxt = where.run_next(acc_ws, shown)
    assert nxt["who"] == "none", f"Expected non-looping who=none after deterministic failure, got {nxt}"
    assert "failed deterministically" in nxt["why"]


# ---------------------------------------------------------------------------
# 3. P0 Approval Scope, Critic Isolation, Negative Said & Video Lab Governance
# ---------------------------------------------------------------------------

def test_wave1_approval_never_silently_expands_ceiling_to_full_plan(tmp_path, monkeypatch):
    corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Scope Safety"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "dark-narrative"})["board"]["id"]
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["1280x720"],
        "items": [
            {"id": "k1", "job": "image", "shape": "16:9", "takes": 2, "pick": True, "seen": "Dark desk lamp."},
            {"id": "c1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p", "frame": "k1",
             "shots": [{"seconds": 5, "seen": "Slow push in on desk."}]},
        ],
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert chk["ok"], chk
    run_id = chk["run"]["id"]
    est = chk["estimate"]
    assert est["total_usd"] > est["to_pay_usd"]

    # Negative approval text must be refused cleanly
    neg = tools.call(ws, "generate", {
        "account": acc, "run": run_id,
        "approve": {"estimate": est["digest"], "said": "no"},
    })
    assert neg["ok"] is False
    assert any(e["field"] == "approve.said" for e in neg["errors"])

    # Approve ONLY Wave 1 (no explicit ceiling_usd)
    g1 = tools.call(ws, "generate", {
        "account": acc, "run": run_id,
        "approve": {"estimate": est["digest"], "said": "yes start wave 1"},
    })
    assert g1["ok"] is True, g1
    acc_ws = ws.for_account(acc)
    saved_app = files.run(acc_ws, run_id)["approval"]
    assert saved_app["explicit_ceiling"] is False
    assert saved_app["ceiling_usd"] == pytest.approx(est["to_pay_usd"], abs=1e-4)
    assert saved_app["ceiling_usd"] < est["total_usd"]


def test_video_lab_enforces_keys_ceiling_digest_binding_idempotency_and_money_ledger(tmp_path, monkeypatch, only_keys):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "VL Gate"})["account"]
    mp4 = _make_real_mp4(tmp_path / "sample.mp4", seconds=2.0)

    # 1) Missing GOOGLE_API_KEY is refused BEFORE asking for approval (never broken after yes)
    only_keys({"OPENCLIPS_API_KEY": "oc-only"})
    no_key = tools.call(ws, "account", {
        "action": "scout", "account": acc, "sub_action": "review",
        "payload": {"source": str(mp4), "telemetry_only": False},
    })
    assert no_key["ok"] is False
    assert any("telemetry_only" in e["fix"] for e in no_key["errors"])

    # 2) Distinct remote URLs produce distinct estimate digests
    e_a = video_lab.estimate_video_lab_cost("deconstruct", None, source_key="https://example.com/a", duration_override_s=15.0)
    e_b = video_lab.estimate_video_lab_cost("deconstruct", None, source_key="https://example.com/b", duration_override_s=15.0)
    assert e_a["digest"] != e_b["digest"]

    # 3) With GOOGLE_API_KEY set: ceiling_usd=0 refused, valid approval runs once & replays idempotently, and context.money reflects spend
    only_keys({"OPENCLIPS_API_KEY": "oc-only", "GOOGLE_API_KEY": "g-test"})
    calls = {"n": 0}
    monkeypatch.setattr(video_lab.critic_adapter, "prepare_critic_clip", lambda src, dst, **kw: Path(src))

    def _fake_analyze(*_a, **_kw):
        calls["n"] += 1
        return {
            "answer": {
                "verdict": "SHIP", "overall_score": 6.0, "summary_one_liner": "Needs work",
                "strengths": ["ok"], "hook_0_3s": {"score": 6.0, "visual_hook": "x", "audio_or_text_hook": "x", "stops_scroll": False, "note": "x"},
                "dimensions": {k: {"score": 6.0, "status": "warn", "notes": "x"} for k in (
                    "hook_0_3s", "pacing_and_cuts", "visual_craft_and_physics",
                    "captions_and_safe_zones", "audio_and_speech", "brand_and_guardrails", "closing_and_cta",
                )},
                "beat_by_beat_review": [],
                "reference_comparison": {"has_reference": False, "pacing_gap": "N/A", "hook_gap": "N/A", "audio_gap": "N/A", "top_lessons_from_reference": []},
                "blocking_defects": [], "fix_instructions": [],
            },
            "usage": {"in": 1000, "out": 500}, "usd": 0.04, "finish": "STOP",
        }

    monkeypatch.setattr(video_lab.google_provider, "analyze_video", _fake_analyze)
    gate = tools.call(ws, "account", {
        "action": "scout", "account": acc, "sub_action": "review",
        "payload": {"source": str(mp4), "telemetry_only": False, "transcribe": False},
    })
    assert gate["ok"] is True and gate["next"]["who"] == "person"
    dig = gate["estimate"]["digest"]

    # ceiling_usd: 0 must be refused
    zero_ceil = tools.call(ws, "account", {
        "action": "scout", "account": acc, "sub_action": "review",
        "payload": {"source": str(mp4), "telemetry_only": False, "transcribe": False},
        "approve": {"estimate": dig, "said": "yes", "ceiling_usd": 0.0},
    })
    assert zero_ceil["ok"] is False
    assert any(e["field"] == "approve.ceiling_usd" for e in zero_ceil["errors"])

    # Valid approval executes once AND hard-guard downgrades SHIP at 6.0 -> FIX_AND_SHIP
    ok1 = tools.call(ws, "account", {
        "action": "scout", "account": acc, "sub_action": "review",
        "payload": {"source": str(mp4), "telemetry_only": False, "transcribe": False},
        "approve": {"estimate": dig, "said": "yes review it (yes, do it)"},
    })
    assert ok1["ok"] is True, ok1
    assert calls["n"] == 1
    assert ok1["video_lab"]["review"]["verdict"] == "FIX_AND_SHIP"

    # Re-submitting same approved digest replays idempotently with 0 additional provider calls
    ok2 = tools.call(ws, "account", {
        "action": "scout", "account": acc, "sub_action": "review",
        "payload": {"source": str(mp4), "telemetry_only": False, "transcribe": False},
        "approve": {"estimate": dig, "said": "yes review it (yes, do it)"},
    })
    assert ok2["ok"] is True and ok2.get("idempotent_replay") is True
    assert calls["n"] == 1

    # context.money must reflect paid Video Lab spend (> $0)
    ctx = tools.call(ws, "context", {"account": acc})
    assert ctx["money"]["spent_usd"] >= 0.04


def test_deterministic_flags_catch_minus_07_dbtp_and_flashes():
    tel = {
        "duration_s": 5.0, "width": 1920, "height": 1080, "integrated_lufs": -14.0,
        "true_peak_db": -0.7, "black_spans": [], "freeze_spans": [],
        "max_static_hold_s": 2.0, "cuts_per_min": 12.0, "mb_per_s": 0.5,
        "classified_cuts": {"flash_count": 2, "events": [{"kind": "flash", "t_s": 1.25}]},
        "speech": {}, "audio_silence": {},
    }
    codes = {f["code"] for f in video_lab._compute_deterministic_flags(tel)}
    assert "clipping_true_peak" in codes
    assert "flash_frames_detected" in codes


# ---------------------------------------------------------------------------
# 4. P1 Core Reliability: Music Isolation, Prompt Precedence, Dry-Run, Step_s, Verdict, Cast, Ingest, Context
# ---------------------------------------------------------------------------

def test_prompt_in_scene_dialogue_and_dark_camera_precedence():
    yt_style = (ROOT / "packs" / "styles" / "youtube-editorial" / "style.md").read_text(encoding="utf-8")
    needs = data.model("openclips-video")["prompt"]
    clip_text = prompt.clip(
        [{"seconds": 5, "seen": "She whispers nervously at the glowing laptop screen in a pitch-dark room.",
          "camera": "slow push-in toward her profile",
          "lighting": "only lit by cool blue laptop screen glow in a dark room",
          "sound": "faint laptop fan hum and distant rain"}],
        [],
        needs=needs,
        has_people=True,
        says="Did you see that?",
        delivery="hushed whisper",
        language="en",
        to_camera=False,
    )
    compiled = prompt.build(shows=clip_text, style=yt_style, needs=needs, people=True)
    low = compiled.lower()
    assert "to the camera" not in low
    assert "the only sound is the voice" not in low
    assert "window light" not in low
    assert "locked-off camera" not in low
    assert "not addressing the camera" in low
    assert "room tone" in low


def test_plan_check_dry_run_native_audio_warning_and_inspect_step_s(tmp_path, monkeypatch):
    corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Ergonomics"})["account"]
    board_yt = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "youtube-editorial"})["board"]["id"]
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board_yt,
        "sizes": ["1280x720"],
        "items": [
            {"id": "c1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p", "audio_mode": "native",
             "shots": [{"seconds": 5, "seen": "Rain falling on glass."}]},
        ],
        "edit": {"visuals": [{"id": "c1", "duration_s": 5.0}], "beats": []},
    }
    # dry_run: true creates ZERO orphan Run directories
    dry = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan, "dry_run": True})
    assert dry["ok"] is True and dry.get("dry_run") is True, dry
    assert files.run_ids(ws.for_account(acc)) == []
    assert any("native_audio: mute" in str(w) for w in dry["warnings"])

    # inspect.step_s passes validation cleanly
    ins = render_ops._validate_inspect(ws.for_account(acc), {"range_s": [0.0, 2.0], "step_s": 0.25})
    assert ins["step_s"] == 0.25


def test_verdict_allows_clip_verdict_after_draft_render_exists(tmp_path, monkeypatch):
    corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Clip Verdict"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "dark-narrative"})["board"]["id"]
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["1280x720"],
        "items": [{"id": "c1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p",
                   "shots": [{"seconds": 5, "seen": "Corridor shadow."}]}],
        "edit": {"visuals": [{"id": "c1", "duration_s": 5.0}], "beats": []},
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert chk["ok"], chk
    run_id = chk["run"]["id"]
    acc_ws = ws.for_account(acc)

    # Plant a fake raw clip + manifest row + existing draft video_output
    raw_mp4 = acc_ws.path("runs", run_id, "raw", "c1-r1-a.mp4")
    raw_mp4.parent.mkdir(parents=True, exist_ok=True)
    raw_mp4.write_bytes(b"fake-clip-bytes")
    clip_sha = files.sha256(raw_mp4)
    out_mp4 = acc_ws.path("runs", run_id, "out", "film.mp4")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    out_mp4.write_bytes(b"fake-out-bytes")
    out_sha = files.sha256(out_mp4)

    run_doc = files.run(acc_ws, run_id)
    run_doc["takes"] = [{"id": "c1-r1-a", "item": "c1", "round": 1, "letter": "a", "job": "j_11111111", "from": {"item": "0" * 64, "style": "0" * 64, "assets": {}, "rows": []}}]
    run_doc["video_outputs"] = [{"id": "film", "size": "1280x720", "file": "out/film.mp4", "sha256": out_sha,
                                 "bytes": 14, "width": 1280, "height": 720, "duration_s": 5.0, "fps": 30.0,
                                 "engine": "hyperframes", "version": "0.9.75", "reason": "t", "fallback": False,
                                 "timeline": "edit/timeline.json", "from": "0" * 64, "at": "2026-12-17T00:00:00Z"}]
    files.save_run(acc_ws, run_doc)
    files.save_manifest(acc_ws, run_id, {
        "version": 1,
        "rows": [{
            "id": "c1-r1-a", "item": "c1", "job": "video", "source": "generated", "file": "raw/c1-r1-a.mp4",
            "sha256": clip_sha, "bytes": 15, "width": 1280, "height": 720, "seconds": 5.0,
            "shots_measured": [[0.0, 2.0], [2.0, 5.0]],
            "model": "loom-1", "usd": 0.5, "record": "jobs/j_11111111.json",
            "from": {"item": "0" * 64, "style": "0" * 64, "assets": {}, "rows": []}, "at": "2026-12-17T00:00:00Z",
        }],
    })
    # Also fake done job so `runs.view()` considers c1-r1-a current
    monkeypatch.setattr(runs, "view", lambda w, r: {
        "run": {"id": r, "board": board, "format": "short-edit", "kind": "video", "plan": chk["digest"]},
        "items": [{"id": "c1", "job": "video", "state": "made", "row": "c1-r1-a", "current": ["c1-r1-a"], "waits": None, "rows": ["c1-r1-a"]}],
        "rows": files.manifest(w, r)["rows"], "outputs": [], "report": None, "verdicts": {}, "waits": [],
        "stale": [], "errors": [], "warnings": [], "jobs": [], "money": {"spent_usd": 0.5, "held_usd": 0.0, "uncertain_usd": 0.0},
        "estimate": chk["estimate"], "sends": [], "ready": [], "no": [], "unrecorded": [], "left": [], "tests": [], "trial": [],
    })

    v = tools.call(ws, "verdict", {
        "account": acc, "run": run_id, "output": "c1-r1-a", "seen": clip_sha,
        "status": "rejected", "said": "Unexpected cut at 2.0s",
    })
    assert v["ok"] is True, v


def test_ingest_url_refuses_and_does_not_cache_empty_failed_fetch(tmp_path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Ingest Guard"})["account"]
    from adapters.research import extract as research_extract
    monkeypatch.setattr(
        research_extract,
        "extract_source",
        lambda url, **_kw: {"url": url, "url_norm": url, "facts": [], "images": [], "summary": "", "warnings": ["HTTP 403 blocked"]},
    )
    res = tools.call(ws, "account", {
        "action": "scout", "account": acc, "sub_action": "ingest_url",
        "payload": {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
    })
    assert res["ok"] is False
    assert any("zero facts" in e["rule"] for e in res["errors"])


def test_context_exposes_single_key_capabilities_and_yt_dlp(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    ctx = tools.call(ws, "context", {})
    assert ctx["ok"] is True
    assert "yt_dlp" in ctx["media_tools"]
    caps = ctx["capabilities"]
    assert "ai_generation" in caps and "local_telemetry_and_vision_qa" in caps and "remote_url_download" in caps


# ---------------------------------------------------------------------------
# 5. Skills, Start Guide & Setup Prompt Contract Verification
# ---------------------------------------------------------------------------

def test_skills_setup_and_start_guide_contracts():
    assert len(guide.start(Path("/tmp/workspace"))) < 4096
    start_txt = (ROOT / "packs" / "guides" / "start.md").read_text(encoding="utf-8")
    for tok in ("openclips-video-review", "openclips-verdict", "openclips-viral-clone", "dry_run", "OPENCLIPS_API_KEY"):
        assert tok in start_txt

    setup_txt = (ROOT / "agent-setup" / "prompt.md").read_text(encoding="utf-8")
    assert setup_txt.index("OPENCLIPS_API_KEY") < setup_txt.index("## Step 2")
    assert "call `context`" in setup_txt
    assert "Never request `BYTEPLUS_API_KEY`" in setup_txt

    for skill_name in (
        "openclips",
        "openclips-3d-to-video",
        "openclips-compare-models",
        "openclips-product-ad",
        "openclips-setup",
        "openclips-tiktok-shop",
        "openclips-ugc-video",
        "openclips-video-review",
        "openclips-verdict",
        "openclips-viral-clone",
        "openclips-youtube-shorts",
    ):
        body = (ROOT / "plugins" / "openclips" / "skills" / skill_name / "SKILL.md").read_text(encoding="utf-8")
        assert "## About OpenClips.ai" not in body, f"{skill_name} still contains About OpenClips.ai bloat"
        assert "BYTEPLUS_API_KEY" not in body or any(w in body.lower() for w in ("never", "no `byteplus_api_key`", "zero `byteplus_api_key`"))


def test_cast_register_infers_name_and_kind_and_music_does_not_block_video(tmp_path, monkeypatch, only_keys):
    from core import jobs as _jobs_mod
    from adapters import library
    only_keys({"OPENCLIPS_API_KEY": "oc-only"})
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Cast And Music"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "dark-narrative"})["board"]["id"]
    # Create a tiny valid 1x1 PNG asset on disk without external deps and attach it as an exact brand asset on the Board
    import base64
    png = tmp_path / "brand_hero_logo.png"
    png.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    ))
    added = tools.call(ws, "cast", {
        "action": "keep", "account": acc, "board": board,
        "asset": "hero-logo", "name": "Brand Hero Logo", "what": "Primary brand mark",
        "rights": "mine", "file": str(png),
    })
    assert added["ok"] is True, added

    seen_kwargs: dict = {}
    def _fake_preview(**kw):
        seen_kwargs.update(kw)
        return {"free": True, "total_usd": 0.0, "to_pay_usd": 0.0, "credits": 0, "digest": "d_cast_free"}
    monkeypatch.setattr(library, "preview_register", _fake_preview)
    monkeypatch.setattr(
        library,
        "register_asset",
        lambda **kw: {
            "workspace_id": "ws_1",
            "element": {"id": 1, "ref": "element:1", "mention": "@brand-hero-logo", "name": kw["name"], "type": "reference"},
        },
    )

    # cast register with ONLY asset id (omitting board, name, kind, and file) infers them from the sole Board!
    reg = tools.call(ws, "cast", {"action": "register", "account": acc, "asset": "hero-logo"})
    assert reg["ok"] is True, reg
    assert seen_kwargs["name"] == "Brand Hero Logo"
    assert seen_kwargs["element_type"] == "exact"
    assert library._normalize_asset_type("exact") == ("reference", False)
    assert len(seen_kwargs["files"]) == 1

    # Music items never appear as order_wait blockers for video items in real OpenClips single-key plans
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["1280x720"],
        "items": [
            {"id": "bed", "job": "music", "seconds": 10, "prompt": "Dark ambient drone, instrumental only"},
            {"id": "c1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p",
             "shots": [{"seconds": 5, "seen": "Moonlit hallway."}]},
        ],
        "edit": {"visuals": [{"id": "c1", "duration_s": 5.0}], "beats": []},
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan, "dry_run": True})
    assert chk["ok"] is True, chk
    by_item = {row["item"]: row for row in chk["estimate"]["rows"]}
    assert by_item["c1"].get("waits") is None, f"Video item must not be blocked by music: {by_item}"

    # jobs.brief exposes creative_id and non-secret handle_meta
    brief = _jobs_mod.brief({
        "id": "j_a1b2c3d4",
        "item": "c1",
        "take": "c1-r1-a",
        "kind": "video",
        "state": "done",
        "model": "openclips-video",
        "provider": "openclips",
        "held_usd": 0.0,
        "usd": 0.45,
        "basis": "metered",
        "files": ["raw/c1-r1-a.mp4"],
        "error": None,
        "at": "2026-12-17T00:00:00Z",
        "handle": {
            "creative_id": "cr_12345",
            "task_id": "tsk_99",
            "api_key": "SHOULD_NOT_LEAK",
            "authorization": "Bearer secret",
        },
    })
    assert brief["creative_id"] == "cr_12345"
    assert brief["handle_meta"]["creative_id"] == "cr_12345"
    assert "api_key" not in brief["handle_meta"]
    assert "authorization" not in brief["handle_meta"]
