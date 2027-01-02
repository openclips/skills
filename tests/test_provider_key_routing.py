"""Regression suite for partial-key provider routing, live `.env` reload, OpenClips audio
routes, spend accounting, multi-wave approval carry-forward, false render warnings,
caption cut clearance, loudness convergence, verdict gating, top placement, engine cache
isolation, font subsetting, cast rights, short-edit defaults, short clips, 480p upscale guard,
2-decimal USD formatting, and packaging (`fontTools`).
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import subprocess
import tomllib
import wave
from pathlib import Path

import numpy as np
import pytest

from adapters import audio as audio_adapter, env as adapter_env, network, providers, renderer, video_engine
from adapters.providers import openclips_api
from core import data, files, frames, jobs, outputs, plans, runs, timeline, tools, video_build, video_verify, where
from tests import corekit

ROOT = Path(__file__).resolve().parent.parent


def _wav_bytes(seconds: float = 1.0, freq: float = 440.0, amp: float = 0.2, sr: int = 48000) -> bytes:
    n = max(1, int(round(seconds * sr)))
    t = np.arange(n, dtype=np.float32) / sr
    samples = (np.sin(2.0 * math.pi * freq * t) * amp * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


def _make_stage_with_board(tmp_path: Path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Watch Co", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
    return ws, acc, board


# --- Items 1 & 19: Key-aware routing with ONLY OPENCLIPS_API_KEY set ----------------------------


def test_openclips_only_key_routes_voice_music_speech_sfx_and_presenter_to_openclips(only_keys, tmp_path):
    only_keys({
        "OPENCLIPS_API_KEY": "oc-test-secret",
        "OPENCLIPS_API_BASE": "https://api.openclips.test",
    })

    assert data.default_model("voice.speak") == "openclips-voice"
    assert data.default_model("music.compose") == "openclips-music"
    assert data.default_model("speech.read") == "openclips-scribe"
    assert data.default_model("audio.sfx") == "openclips-sfx"
    assert data.default_model("presenter.speak") == "openclips-avatar-6"

    ws, acc, board = _make_stage_with_board(tmp_path)
    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "vo", "job": "voice", "text": "Precision crafted for every second.", "language": "en"},
            {"id": "bed", "job": "music", "prompt": "Minimal warm strings underscore", "seconds": 10},
            {"id": "tx", "job": "speech", "ref": "vo", "language": "en", "says": "Precision crafted for every second."},
            {
                "id": "v1", "job": "video", "seconds": 6, "shape": "9:16", "resolution": "720p",
                "shots": [{"seconds": 6, "seen": "Close-up of brushed steel watch dial rotating slowly."}],
            },
        ],
        "edit": {
            "beats": [{"id": "hook", "device": "hook", "placement": "top", "start": 0.0, "end": 2.5, "headline": "Built to last."}],
            "end_card": {"headline": "See the collection", "url": "watch.example"},
        },
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert checked["ok"], checked["errors"]
    models_used = {r["item"]: (r["model"], r["provider"]) for r in checked["estimate"]["rows"] if r["model"]}
    assert models_used["vo"] == ("openclips-voice", "openclips_api")
    assert models_used["bed"] == ("openclips-music", "openclips_api")
    assert models_used["tx"] == ("openclips-scribe", "openclips_api")
    assert models_used["v1"] == ("openclips-video", "openclips_api")


def test_a_paid_transcript_with_an_odd_word_is_still_collected(only_keys, monkeypatch, tmp_path):
    """A word without an end, or without any time, broke the reading, and every later call broke again: the transcript was paid for and lost."""
    only_keys({"OPENCLIPS_API_KEY": "oc-test-secret", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    openclips_api.clear_cache()
    words = [{"text": "Hello", "start": 0.0, "end": 0.4}, {"text": "big", "start": 0.45}, {"text": "bright", "start": 0.8, "end": None},
             {"text": "um"}, {"text": "oh", "start": None, "end": 1.2}, {"text": "world", "start": 1.3, "end": 1.7}]
    monkeypatch.setattr(network, "request", lambda method, url, **_: (200, {}, json.dumps(
        {"status": "completed", "text": "Hello big bright um oh world", "language": "en", "words": words, "credits": 1.0}).encode()))
    out = tmp_path / "words.json"
    got = openclips_api.collect(data.model("openclips-transcript"), {"media_tool": "transcript", "workspace_id": 42, "job_id": "tx-1"}, out)
    told = json.loads(out.read_text())
    assert got["state"] == "done" and told["text"] == "Hello big bright um oh world"      # the text keeps them all
    assert [(w["word"], w["start"], w["end"]) for w in told["words"]] == [("Hello", 0.0, 0.4), ("big", 0.45, 0.75), ("bright", 0.8, 1.1), ("world", 1.3, 1.7)]


def test_retired_audio_routes_refuse_and_old_handles_and_transcripts_still_collect(only_keys, monkeypatch, tmp_path):
    """The `/media/voiceovers/`, `/media/music/` and `/media/sound-effects/` routes are gone.
    A record or a stored request that still names one is refused before any call, with the way
    on. A job that an older version already got accepted is still fetched (read-only), and the
    transcript route works as before."""
    only_keys({
        "OPENCLIPS_API_KEY": "oc-test-secret",
        "OPENCLIPS_API_BASE": "https://api.openclips.test",
    })
    openclips_api.clear_cache()

    wav_blob = _wav_bytes(1.0)
    calls: list[tuple[str, str]] = []

    def fake_request(method, url, *, headers=None, data=None, timeout=60):
        calls.append((method, url))
        json_body = json.loads(data.decode("utf-8")) if isinstance(data, (bytes, bytearray)) and data and data[:1] in (b"{", b"[") else {}
        assert not url.endswith(("/media/voiceovers/", "/media/music/", "/media/sound-effects/")), url
        if url.endswith("/api/auth/me/"):
            return 200, {}, json.dumps({"workspaces": [{"id": 42}]}).encode()
        if url.endswith("/generated_creatives/presigned_upload_url/"):
            return 200, {}, json.dumps({"uploadUrl": "https://uploads.openclips.test/u1", "assetKey": "uploads/vo.wav"}).encode()
        if url == "https://uploads.openclips.test/u1":
            return 200, {}, b""
        if url.endswith("/generated_creatives/"):
            assert json_body.get("audioKey") == "uploads/vo.wav"
            return 201, {}, json.dumps({"id": 999}).encode()
        if url.endswith("/media/transcripts/preview_cost/"):
            assert json_body["creativeId"] == 999
            if sum(u.endswith("/media/transcripts/preview_cost/") for _, u in calls) == 1:
                return 422, {}, b'{"detail":"That file is still being measured. Try again in a minute."}'
            return 200, {}, b'{"tokenCost":1,"sufficient":true}'
        if url.endswith("/media/transcripts/"):
            assert json_body["creativeId"] == 999
            return 201, {}, json.dumps({"jobId": "tx-1", "credits": 1.0}).encode()
        if url.endswith("/media/jobs/voiceover:1/"):
            return 200, {}, json.dumps({"status": "completed", "result": {"audioUrl": "https://cdn.openclips.test/vo.wav"}, "credits": 2.0}).encode()
        if url.endswith("/media/jobs/music:1/"):
            return 200, {}, json.dumps({"status": "completed", "result": {"audioUrl": "https://cdn.openclips.test/mus.wav"}, "credits": 3.0}).encode()
        if url.endswith("/media/jobs/sfx:1/"):
            return 200, {}, json.dumps({"status": "completed", "result": {"audioUrl": "https://cdn.openclips.test/sfx.wav"}, "credits": 4.0}).encode()
        if url.endswith("/media/transcripts/tx-1/"):
            return 200, {}, json.dumps({
                "status": "completed",
                "text": "Hello world",
                "language": "en",
                "words": [
                    {"text": "Hello", "start": 0.0, "end": 0.4},
                    {"text": "world", "start": 0.45, "end": 0.9},
                ],
                "credits": 1.0,
            }).encode()
        if url.startswith("https://cdn.openclips.test/"):
            return 200, {"Content-Type": "audio/wav"}, wav_blob
        raise AssertionError(f"unexpected URL {method} {url}")

    monkeypatch.setattr(network, "request", fake_request)

    old_requests = {
        "voiceover": ("openclips-voice", {"media_tool": "voiceover", "model": "eleven-v4", "text": "Hello world", "language": "en", "speed": 1.0}),
        "music": ("openclips-music", {"media_tool": "music", "model": "eleven-music-v2.5", "prompt": "Calm strings", "seconds": 10.0, "instrumental": True}),
        "sfx": ("openclips-sfx", {"media_tool": "sfx", "model": "eleven-sound-effects-v2", "prompt": "Soft click", "seconds": 2.0}),
    }
    for tool, (model, stored) in old_requests.items():
        rec = data.model(model)
        # 1. A record that still declares the retired route cannot prepare a request.
        with pytest.raises(providers.Refused, match="retired"):
            openclips_api.prepare({**rec, "media_tool": tool}, {"prompt": "Hello", "text": "Hello", "seconds": 10})
        # 2. A request stored by an older version is refused before any call, with the way on.
        for call in (lambda: openclips_api.submit(rec, stored, tmp_path), lambda: openclips_api.preview_cost(rec, stored)):
            with pytest.raises(providers.Refused, match=r"fresh Estimate") as refusal:
                call()
            assert f"`{tool}`" in str(refusal.value) and "nothing was spent" in str(refusal.value)
        # 3. Its list price is today's price of the same work, so an old job can still be settled.
        assert openclips_api.cost(rec, stored)["credits"] > 0
    assert calls == []

    # 4. Handles that an older version already got accepted are still fetched, read-only.
    for tool, model, ref, usd in (("voiceover", "openclips-voice", "voiceover:1", 0.025),
                                  ("music", "openclips-music", "music:1", 0.0375),
                                  ("sfx", "openclips-sfx", "sfx:1", 0.05)):
        rec = data.model(model)
        handle = {"media_tool": tool, "workspace_id": 42, "job": ref, "creative_id": "1", "voiceover_id": "1"}
        dst = tmp_path / f"out-{tool}.wav"
        res = openclips_api.collect(rec, handle, dst)
        assert res["state"] == "done" and dst.is_file()
        assert openclips_api.cost(rec, old_requests[tool][1], res["usage"])["usd"] == pytest.approx(usd)
    assert all(method == "GET" for method, _ in calls)

    # 5. Transcript
    src_wav = tmp_path / "vo.wav"
    src_wav.write_bytes(wav_blob)
    tx_rec = data.model("openclips-scribe")
    tx_req = openclips_api.prepare(tx_rec, {"audio": {"file": "vo.wav", "sha256": files.sha256(src_wav)}, "language": "en"})
    tx_handle = openclips_api.submit(tx_rec, tx_req, tmp_path)
    tx_dst = tmp_path / "out-tx.json"
    tx_res = openclips_api.collect(tx_rec, tx_handle, tx_dst)
    assert tx_res["state"] == "done" and tx_dst.is_file()
    tx_doc = json.loads(tx_dst.read_text(encoding="utf-8"))
    assert tx_doc["text"] == "Hello world" and [w["word"] for w in tx_doc["words"]] == ["Hello", "world"]


# --- Items 2 & 3: Preflight refusal for missing provider keys & render engine + context status --


def test_plan_check_refuses_missing_provider_keys_before_approval_and_context_lists_readiness(only_keys, tmp_path):
    only_keys({})
    ws, acc, board = _make_stage_with_board(tmp_path)

    ctx = tools.call(ws, "context", {"account": acc})
    assert ctx["ok"]
    assert "providers" in ctx and "engines" in ctx
    assert ctx["providers"]["openclips_api"]["ready"] is False
    assert "OPENCLIPS_API_KEY" in ctx["providers"]["openclips_api"]["missing_keys"]
    assert ctx["engines"]["hyperframes"]["ready"] is True

    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [{"id": "vo", "job": "voice", "text": "Hello", "language": "en"}],
        "edit": {"end_card": {"enabled": False}, "auto_hook": False},
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert not checked["ok"]
    assert any(e["class"] == "machine" and "OPENCLIPS_API_KEY" in e["rule"] for e in checked["errors"])

    # When OPENCLIPS_API_KEY is set, explicitly requesting `eleven-v4` refuses pre-approval & suggests `openclips-voice`
    only_keys({"OPENCLIPS_API_KEY": "k", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    explicit_plan = {**plan, "items": [{"id": "vo", "job": "voice", "model": "eleven-v4", "text": "Hello", "language": "en"}]}
    checked2 = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": explicit_plan})
    assert not checked2["ok"]
    err = next(e for e in checked2["errors"] if e["class"] == "machine")
    assert "ELEVENLABS_API_KEY" in err["rule"]
    assert "openclips-voice" in (err.get("allowed") or [])


def test_plan_check_refuses_missing_video_render_engine_before_approval(monkeypatch, tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    monkeypatch.setattr(
        renderer,
        "ready",
        lambda: {"engine": renderer.ENGINE, "version": renderer.VERSION, "ok": False, "why": "not installed", "fix": f"Run `{renderer.INSTALL}`."},
    )
    monkeypatch.setattr(video_engine, "_which_effectcraft", lambda: None)

    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [{"id": "v1", "job": "video", "seconds": 6, "shape": "9:16", "resolution": "720p", "shots": [{"seconds": 6, "seen": "Watch dial."}]}],
        "edit": {"beats": [{"id": "h", "device": "hook", "placement": "top", "start": 0.0, "end": 2.0, "headline": "Tick."}], "end_card": {"enabled": False}},
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert not checked["ok"]
    assert any(e["class"] == "machine" and "hyperframes" in e["fix"].lower() for e in checked["errors"])


# --- Item 4: Live `.env` reload without restart -------------------------------------------------


def test_env_live_reloads_updated_dotenv_without_restart(monkeypatch, tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("OPENCLIPS_API_KEY=initial-key\n", encoding="utf-8")
    monkeypatch.setattr(adapter_env, "ROOT", tmp_path)
    adapter_env.reload()
    monkeypatch.setenv("OPENCLIPS_API_KEY", "stale-startup-env")
    monkeypatch.setitem(adapter_env._STARTUP_ENV, "OPENCLIPS_API_KEY", "stale-startup-env")

    # Touch `.env` with a future mtime (> process start) to simulate editing `.env` while MCP is running
    future_ns = adapter_env._PROCESS_START_NS + 5_000_000_000
    os.utime(dotenv, ns=(future_ns, future_ns))
    assert adapter_env.get("OPENCLIPS_API_KEY") == "initial-key"

    dotenv.write_text("OPENCLIPS_API_KEY=rotated-key-live\n", encoding="utf-8")
    future_ns2 = future_ns + 5_000_000_000
    os.utime(dotenv, ns=(future_ns2, future_ns2))
    assert adapter_env.get("OPENCLIPS_API_KEY") == "rotated-key-live"


# --- Items 5 & 23: Spend never drops to $0.00 on completed paid job + 2dp formatting ------------


def test_openclips_completed_creative_zero_token_cost_falls_back_to_billed_price(only_keys, monkeypatch, tmp_path):
    only_keys({"OPENCLIPS_API_KEY": "k", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    rec = data.model("openclips-video")

    def fake_request(method, url, **kw):
        if "/generated_creatives/555/" in url:
            return 200, {}, json.dumps({
                "id": 555,
                "status": "success",
                "outputUrl": "https://cdn.openclips.test/clip.mp4",
                "aiGenerationTokenCost": 0,
            }).encode()
        if url == "https://cdn.openclips.test/clip.mp4":
            return 200, {"Content-Type": "video/mp4"}, corekit.mp4(6.0, 720, 1280)
        raise AssertionError(url)

    monkeypatch.setattr(network, "request", fake_request)
    handle = {
        "creative_id": "555",
        "workspace_id": "42",
        "model": "seedance-2.5",
        "format": "mp4",
        "request": {"seconds": 6, "resolution": "720p"},
        "submit_credits": 188.8,
    }
    vid_req = openclips_api.prepare(rec, {"prompt": "Watch clip", "shape": "9:16", "resolution": "720p", "seconds": 6})
    res = openclips_api.collect(rec, handle, tmp_path / "out-555.mp4")
    assert res["state"] == "done"
    assert res["usage"]["credits"] == pytest.approx(188.8)
    assert openclips_api.cost(rec, vid_req, res["usage"])["usd"] == pytest.approx(round(188.8 * openclips_api.USD_PER_CREDIT, 4))

    # Explicit free grant legitimately records $0.00
    def fake_free(method, url, **kw):
        if "/generated_creatives/556/" in url:
            return 200, {}, json.dumps({
                "id": 556,
                "status": "success",
                "outputUrl": "https://cdn.openclips.test/clip.mp4",
                "aiGenerationTokenCost": 0,
                "isFreeGrant": True,
            }).encode()
        return 200, {"Content-Type": "video/mp4"}, corekit.mp4(6.0, 720, 1280)

    monkeypatch.setattr(network, "request", fake_free)
    res_free = openclips_api.collect(rec, {**handle, "creative_id": "556"}, tmp_path / "out-556.mp4")
    assert res_free["usage"]["free_grant"] is True
    assert openclips_api.cost(rec, vid_req, res_free["usage"])["usd"] == 0.0


def test_dollars_always_formats_to_two_decimal_places():
    assert jobs.dollars(0) == "$0.00"
    assert jobs.dollars(0.4) == "$0.40"
    assert jobs.dollars(5) == "$5.00"
    assert jobs.dollars(2.3625) == "$2.36"
    assert jobs.dollars(12.346) == "$12.35"


# --- Item 6: Multi-wave approval carry-forward --------------------------------------------------


def test_multi_wave_approval_carries_forward_without_second_yes(monkeypatch, tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    wav_blob = _wav_bytes(1.5)
    tx_blob = json.dumps({"text": "Precision time.", "language": "en", "words": [{"word": "Precision", "start": 0.0, "end": 0.6}]}).encode()

    class _FakeAudioProv:
        def prepare(self, rec, job):
            return dict(job)
        def cost(self, rec, req, usage=None):
            if isinstance(usage, dict) and "usd" in usage:
                return {"usd": float(usage["usd"]), "basis": "metered"}
            return {"usd": 0.20, "basis": "list", "price_read": "2026-12-01"}
        def submit(self, rec, req, folder):
            return {"kind": rec["does"][0]}
        def collect(self, rec, handle, dest):
            dest = Path(dest)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if handle["kind"] == "voice":
                dest.write_bytes(wav_blob)
                return {"state": "done", "usage": {"usd": 0.20}}
            dest.write_bytes(tx_blob)
            return {"state": "done", "usage": {"usd": 0.20}}

    fake = _FakeAudioProv()
    monkeypatch.setattr(data, "adapter", lambda model: fake)

    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "vo", "job": "voice", "text": "Precision time.", "language": "en"},
            {"id": "tx", "job": "speech", "ref": "vo", "language": "en", "says": "Precision time."},
        ],
        "edit": {"auto_hook": False, "end_card": {"enabled": False}},
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert chk["ok"], chk["errors"]
    run_id = chk["run"]["id"]
    wave1_digest = chk["estimate"]["digest"]

    # Wave 1: single human yes explicitly approves the full $0.40 multi-wave ceiling and starts voice
    g1 = tools.call(ws, "generate", {
        "account": acc, "run": run_id,
        "approve": {"estimate": wave1_digest, "ceiling_usd": 0.40, "said": "Yes, go ahead"},
    })
    assert g1["ok"] and len(g1["started"]) == 1 and g1["started"][0]["item"] == "vo"
    corekit.work(ws)

    # Wave 2: voice is done so estimate digest changes (audio file SHA now enters speech request).
    # 1) `job wait` records voice automatically and returns `next: who=agent, tool=generate` carrying
    #    forward the explicit $0.40 ceiling (NO second human ask!).
    vo_job_id = g1["started"][0]["id"]
    waited = tools.call(ws, "job", {"account": acc, "action": "wait", "job": vo_job_id, "wait_s": 0})
    assert waited["ok"], waited
    assert waited["recorded"] == ["vo-r1-a"]
    assert waited["next"]["who"] == "agent"
    assert waited["next"]["tool"] == "generate"
    assert waited["next"]["args"]["approve"]["estimate"] != wave1_digest

    # 2) Re-submitting the earlier Wave 1 digest carries forward seamlessly under the explicit $0.40
    #    ceiling instead of refusing with "the yes names another estimate"!
    g2 = tools.call(ws, "generate", {
        "account": acc, "run": run_id,
        "approve": {"estimate": wave1_digest, "said": "Yes, go ahead"},
    })
    assert g2["ok"], g2
    assert len(g2["started"]) == 1 and g2["started"][0]["item"] == "tx"
    assert any("Carried forward prior approval" in w for w in g2["warnings"])


# --- Item 7: False render warnings eliminated ---------------------------------------------------


def test_no_disallowed_9_16_presenter_framing_warning_without_presenter(tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    acc_ws = ws.for_account(acc)
    clip_path = acc_ws.path("runs", "r_test", "raw", "v1.mp4")
    clip_path.parent.mkdir(parents=True, exist_ok=True)
    clip_path.write_bytes(corekit.mp4(6.0, 1080, 1920))

    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [{"id": "v1", "job": "video", "seconds": 6, "shape": "9:16", "resolution": "1080p", "shots": [{"seconds": 6, "seen": "Watch dial."}]}],
    }
    rows = {"v1": {"id": "v1-r1-a", "item": "v1", "job": "video", "file": "raw/v1.mp4", "seconds": 6.0, "width": 1080, "height": 1920}}
    tl = timeline.compile_timeline(acc_ws, "r_test", plan=plan, manifest_rows=rows, size_record=frames.size("instagram/reel"))
    assert tl["diagnostics"]["shape_hold_warnings"] == []


def test_where_beside_resolves_kept_exact_asset_without_false_warning(tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    acc_ws = ws.for_account(acc)
    logo_in = corekit.put(tmp_path / "in", "logo.png", corekit.png((10, 20, 30), 64))
    kept = tools.call(ws, "cast", {
        "action": "keep", "account": acc, "board": board, "asset": "logo",
        "file": logo_in, "rights": "mine", "name": "Watch Logo", "what": "metallic brand crest",
    })
    assert kept["ok"], kept
    seen = kept["asset"]["seen"]
    shown = {"run": {"board": board}, "rows": []}
    row = {"id": "v1-r1-a", "from": {"rows": [], "assets": {"logo": seen}}, "record": ""}
    txt = where._beside(acc_ws, "r_00000001", shown, row)
    assert "no longer the one" not in txt
    assert kept["asset"]["file"] in txt


# --- Item 8: Captions auto-placed clear of cuts -------------------------------------------------


def test_captions_auto_shifted_clear_of_visual_and_measured_cuts(tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    acc_ws = ws.for_account(acc)
    for name in ("v1.mp4", "v2.mp4"):
        p = acc_ws.path("runs", "r_caps", "raw", name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(corekit.mp4(4.0, 1080, 1920))

    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [],
        "edit": {
            "visuals": [
                {"id": "v1", "kind": "video", "source": "runs/r_caps/raw/v1.mp4", "start": 0.0, "end": 4.0},
                {"id": "v2", "kind": "video", "source": "runs/r_caps/raw/v2.mp4", "start": 4.0, "end": 8.0},
            ],
            "captions": [
                {"text": "Across internal cut", "start": 1.7, "end": 2.3},
                {"text": "Across join cut", "start": 3.7, "end": 4.4},
                {"text": "Touching end card", "start": 5.8, "end": 6.4},
            ],
            "end_card": {"mode": "minimal_overlay", "duration_s": 2.0, "headline": "Done", "url": "watch.example"},
        },
    }
    rows = {
        "v1": {"id": "v1-r1-a", "item": "v1", "job": "video", "file": "raw/v1.mp4", "seconds": 4.0, "shots_measured": [[0.0, 2.0], [2.0, 4.0]]},
        "v2": {"id": "v2-r1-a", "item": "v2", "job": "video", "file": "raw/v2.mp4", "seconds": 4.0},
    }
    tl = timeline.compile_timeline(acc_ws, "r_caps", plan=plan, manifest_rows=rows, size_record=frames.size("instagram/reel"))
    ec = tl["tracks"]["end_card"]
    warns = video_verify.caption_cut_warnings(
        "reel", tl["tracks"]["captions"], tl["diagnostics"]["cut_times"], tl["duration_s"], float(ec["start"]),
    )
    assert warns == [], f"Captions still crossed cuts: {warns}"


# --- Item 9: Loudness auto-convergence + Verdict gate over failed verify ------------------------


def test_loudness_converges_from_undershoot_to_target(tmp_path):
    # Create a dynamic WAV that sits near -20 LUFS with loud transient peaks
    sr = 48000
    t = np.arange(sr * 3, dtype=np.float32) / sr
    sig = 0.04 * np.sin(2.0 * math.pi * 220.0 * t)
    sig[sr : sr + 2400] += 0.55 * np.sin(2.0 * math.pi * 880.0 * t[:2400])
    wav_in = tmp_path / "dyn.wav"
    with wave.open(str(wav_in), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes((np.clip(sig, -0.99, 0.99) * 32767.0).astype(np.int16).tobytes())

    audio_adapter._converge_loudness(wav_in, target_lufs=-14.0, ceiling_db=-2.0)
    m = audio_adapter.measure_loudness(wav_in)
    assert abs(float(m["integrated_lufs"]) - (-14.0)) <= 1.2, m
    assert float(m["true_peak_db"]) <= -1.2, m


def test_verdict_blocks_accepted_over_failed_verify_but_allows_rejected(tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    acc_ws = ws.for_account(acc)
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [{"id": "s1", "job": "image", "shape": "9:16", "seen": "Watch dial."}],
        "edit": {"auto_hook": False, "end_card": {"enabled": False}},
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert chk["ok"], chk["errors"]
    run_id = chk["run"]["id"]
    out_id = outputs.video_id("instagram/reel")
    out_file = files.out_folder(acc_ws, run_id) / f"{out_id}.mp4"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_bytes(corekit.mp4(4.0, 1080, 1920))
    sha = files.sha256(out_file)
    run = files.run(acc_ws, run_id)
    run["video_outputs"] = [{"id": out_id, "size": "instagram/reel", "file": f"out/{out_id}.mp4", "sha256": sha,
                             "bytes": out_file.stat().st_size, "width": 1080, "height": 1920, "duration_s": 4.0,
                             "fps": 30.0, "engine": "hyperframes", "version": "0.9.75", "reason": "t", "fallback": False,
                             "timeline": f"edit/timeline-{out_id}.json", "from": "0" * 64, "at": "2026-12-10T00:00:00Z"}]
    files.save_run(acc_ws, run)
    files.save_report(acc_ws, run_id, {
        "version": files.VERIFY_VERSION,
        "status": "fail",
        "outputs": {out_id: sha},
        "rows": [{"check": "audio", "output": out_id, "status": "fail", "got": -18.6, "limit": "-14.0 LUFS", "fix": "Normalize audio"}],
        "look": [],
        "usd": 0.0,
        "at": "2026-12-10T00:00:00Z",
    })

    # Accepted verdict over failed verify is refused
    acc_res = tools.call(ws, "verdict", {
        "account": acc, "run": run_id, "output": out_id, "seen": sha, "status": "accepted", "said": "Looks fine anyway",
    })
    assert not acc_res["ok"]
    assert any(e["class"] == "verify" for e in acc_res["errors"]), acc_res["errors"]

    # Rejected verdict is allowed so human feedback enters Memory & Reflection
    rej_res = tools.call(ws, "verdict", {
        "account": acc, "run": run_id, "output": out_id, "seen": sha, "status": "rejected", "said": "Audio is too quiet at -18.6 LUFS",
    })
    assert rej_res["ok"], rej_res


# --- Items 10 & 20: `placement: top` + only used fonts staged -----------------------------------


def test_placement_top_and_font_subsetting_in_hyperframes_and_effectcraft(tmp_path):
    tl = {
        "version": 1,
        "run_id": "r_top",
        "board_id": "b_watch",
        "canvas": {"width": 1080, "height": 1920, "fps": 30, "shape": "9:16", "safe": [72, 220, 1008, 1520]},
        "colours": {"accent": "#d4af37", "ink": "#0f1014", "paper": "#f5f4f0", "on_accent": "#0f1014"},
        "fonts": {"display": "Inter", "carry": "Baskervville"},
        "manner": {"captions": {"enabled": False}},
        "presenter": {"mode": "footage_only", "layout": "none"},
        "tracks": {
            "visuals": [],
            "beats": [
                {"id": "hook-1", "device": "hook", "placement": "top", "start": 0.0, "end": 2.5, "headline": "Swiss precision."},
            ],
            "captions": [],
            "audio": {},
            "end_card": {"enabled": False},
        },
        "duration_s": 4.0,
    }
    # HyperFrames staging: `pos-upper` class + ONLY the 2 used fonts copied (not all 7!)
    comp_dir = video_engine._stage_hyperframes_comp(tl, tmp_path / "hf")
    html = (comp_dir / "index.html").read_text(encoding="utf-8")
    assert "pos-upper" in html
    assert "top: 244px" in html or "top: 240px" in html or ".pos-upper" in html
    staged_fonts = sorted(p.name for p in (comp_dir / "fonts").iterdir())
    assert len(staged_fonts) == 2, f"Expected only 2 used fonts, got {staged_fonts}"
    assert html.count("@font-face") == 2
    assert "fonts/jetbrains" not in html.lower() and "fonts/oswald" not in html.lower()

    # EffectCraft commands: top placement moves hook into upper band (not middle-left)
    ec_cmds = video_engine.build_effectcraft_commands(tl)
    ec_joined = "\n".join(str(c) for c in ec_cmds)
    assert "0.14" in ec_joined or "0.16" in ec_joined or "0.18" in ec_joined or "0.2" in ec_joined or "upper" in ec_joined.lower() or "top" in ec_joined.lower()


# --- Item 11: `cast keep` rights clarification & in-place upgrade -------------------------------


def test_cast_keep_explains_publisher_refusal_and_upgrades_reference_to_mine(tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    png_path = corekit.put(tmp_path / "in", "watch.png", corekit.png((20, 40, 80), 128))

    bad = tools.call(ws, "cast", {
        "action": "keep", "account": acc, "board": board, "asset": "watch-photo",
        "file": png_path, "rights": "publisher", "name": "Watch Photo", "what": "hero watch product photo",
    })
    assert not bad["ok"]
    assert "consent" in bad["errors"][0]["fix"] and "mine" in bad["errors"][0]["fix"]

    ref = tools.call(ws, "cast", {
        "action": "keep", "account": acc, "board": board, "asset": "watch-photo",
        "file": png_path, "rights": "reference", "name": "Watch Photo", "what": "hero watch product photo",
    })
    assert ref["ok"] and ref["asset"]["rights"] == "reference"

    upgraded = tools.call(ws, "cast", {
        "action": "keep", "account": acc, "board": board, "asset": "watch-photo",
        "file": png_path, "rights": "mine", "name": "Watch Photo", "what": "hero watch product photo",
    })
    assert upgraded["ok"] and upgraded["asset"]["rights"] == "mine"
    assert any("Updated rights" in w for w in upgraded["warnings"])


# --- Item 12: Short-edit defaults (Frame-0 auto-hook, logo hydration, warnings) -----------------


def test_short_edit_defaults_auto_hook_logo_hydration_and_warnings(tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    acc_ws = ws.for_account(acc)
    logo_in = corekit.put(tmp_path / "in", "logo.png", corekit.png((250, 200, 10), 64))
    tools.call(ws, "cast", {
        "action": "keep", "account": acc, "board": board, "asset": "logo",
        "file": logo_in, "rights": "mine", "name": "Logo", "what": "brand mark",
    })

    # 1. Missing both hook and end_card emits non-blocking warnings
    bare_plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [{"id": "v1", "job": "video", "seconds": 6, "shape": "9:16", "resolution": "720p", "shots": [{"seconds": 6, "seen": "Watch."}]}],
        "edit": {},
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bare_plan})
    assert chk["ok"], chk["errors"]
    codes = {w["code"] for w in chk["warnings"] if isinstance(w, dict)}
    assert "missing_hook_beat" in codes and "missing_end_card" in codes

    # 2. Providing `brief.frame0_text` auto-synthesizes a top hook beat, and `end_card: {}` auto-hydrates kept `logo`
    rich_plan = {
        **bare_plan,
        "brief": {"frame0_text": "Built to outlast trends."},
        "edit": {"end_card": {"headline": "Explore now"}},
    }
    tl = timeline.compile_timeline(acc_ws, "r_def", plan=rich_plan, manifest_rows={}, size_record=frames.size("instagram/reel"))
    assert len(tl["tracks"]["beats"]) == 1
    assert tl["tracks"]["beats"][0]["placement"] == "top"
    assert tl["tracks"]["beats"][0]["headline"] == "Built to outlast trends."
    assert tl["tracks"]["end_card"]["logo_file"] is not None and "logo" in tl["tracks"]["end_card"]["logo_file"]


# --- Item 13: Short clip suggestions & mild vs severe retiming ----------------------------------


def test_short_clip_suggestions_and_mild_vs_severe_handling(monkeypatch, tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    acc_ws = ws.for_account(acc)

    # 1. `measured_shot_warnings` returns concrete `suggestions`
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [{
            "id": "v1", "job": "video", "seconds": 5, "shape": "9:16", "resolution": "720p",
            "shots": [{"seconds": 2, "seen": "Shot A"}, {"seconds": 3, "seen": "Shot B"}],
        }],
        "edit": {},
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert chk["ok"], chk["errors"]
    run_id = chk["run"]["id"]
    files.save_manifest(acc_ws, run_id, {
        "version": files.MANIFEST_VERSION,
        "rows": [{
            "id": "v1-r1-a", "item": "v1", "job": "video", "file": "raw/v1.mp4",
            "source": "generated", "bytes": 1024, "width": 720, "height": 1280, "usd": 1.75,
            "sha256": "0" * 64, "model": "openclips-video", "record": "jobs/j_00000001.json",
            "from": {"item": "0" * 64, "style": "aabbccdd", "assets": {}, "rows": []},
            "at": "2026-12-10T00:00:00Z",
            "shots_measured": [[0.0, 0.33], [0.33, 1.79]],
        }],
    })
    ms_warns = plans.measured_shot_warnings(acc_ws, run_id, plan)
    assert len(ms_warns) == 2
    assert all(w["code"] == "measured_shot_shortfall" and w["suggestions"] for w in ms_warns)
    actions_s1 = [s["action"] for s in ms_warns[0]["suggestions"]]
    assert "trim_segment" in actions_s1 and "regenerate" in actions_s1 and "retime" not in actions_s1

    # 2. `_prepare_retimed_visuals` auto-retimes mild shortfall (1.6s / 2.0s) and warns+annotates severe shortfall (0.33s / 2.0s)
    mild_p = acc_ws.path("runs", run_id, "raw", "mild.mp4")
    severe_p = acc_ws.path("runs", run_id, "raw", "severe.mp4")
    mild_p.parent.mkdir(parents=True, exist_ok=True)
    mild_p.write_bytes(corekit.mp4(1.6, 1080, 1920))
    severe_p.write_bytes(corekit.mp4(0.33, 1080, 1920))

    prepped_calls: list[tuple[Path, float]] = []
    def fake_prep(src, dst, **kw):
        prepped_calls.append((Path(src), float(kw["speed"])))
        Path(dst).write_bytes(corekit.mp4(2.0, 1080, 1920))
        return Path(dst)

    monkeypatch.setattr(video_engine, "prepare_visual_clip", fake_prep)
    tl = {
        "canvas": {"width": 1080, "height": 1920, "fps": 30},
        "tracks": {
            "visuals": [
                {"id": "mild", "kind": "video", "source": f"runs/{run_id}/raw/mild.mp4", "start": 0.0, "end": 2.0, "duration_s": 2.0},
                {"id": "severe", "kind": "video", "source": f"runs/{run_id}/raw/severe.mp4", "start": 2.0, "end": 4.0, "duration_s": 2.0},
            ]
        },
    }
    warns: list[str] = []
    work_dir = acc_ws.path("runs", run_id, "edit", "work")
    out_tl = video_build._prepare_retimed_visuals(acc_ws, tl, frames.size("instagram/reel"), work_dir, [], warnings=warns)
    assert len(prepped_calls) == 1 and prepped_calls[0][0] == mild_p and prepped_calls[0][1] == pytest.approx(0.8, abs=0.01)
    vis_by_id = {v["id"]: v for v in out_tl["tracks"]["visuals"]}
    assert vis_by_id["mild"]["auto_retimed_speed"] == pytest.approx(0.8, abs=0.01)
    assert vis_by_id["severe"]["shortfall_s"] == pytest.approx(1.67, abs=0.02)
    assert any("auto-retimed" in w for w in warns)
    assert any("too short for clean slow-motion" in w for w in warns)


# --- Items 16, 17, 18: Engine cache check, 480p upscale warning, pyproject fontTools ------------


def test_engine_cache_distinguishes_hyperframes_and_effectcraft():
    assert video_build._engine_matches("hyperframes", "auto") is True
    assert video_build._engine_matches("hyperframes", "hyperframes") is True
    assert video_build._engine_matches("hyperframes", "effectcraft") is False
    assert video_build._engine_matches("effectcraft", "hyperframes") is False
    assert video_build._engine_matches("effectcraft", "effectcraft") is True


def test_low_resolution_upscale_warning_on_480p_clip_targeting_1080p_canvas(tmp_path):
    ws, acc, board = _make_stage_with_board(tmp_path)
    base_plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
        "items": [{"id": "v1", "job": "video", "seconds": 6, "shape": "9:16", "resolution": "480p", "shots": [{"seconds": 6, "seen": "Watch dial."}]}],
        "edit": {"beats": [{"id": "h", "device": "hook", "placement": "top", "start": 0.0, "end": 2.0, "headline": "Sharp."}], "end_card": {"enabled": False}},
    }
    chk_480 = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": base_plan})
    assert chk_480["ok"]
    assert any(isinstance(w, dict) and w.get("code") == "low_resolution_upscale" for w in chk_480["warnings"])

    plan_720 = {**base_plan, "items": [{**base_plan["items"][0], "resolution": "720p"}]}
    chk_720 = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan_720})
    assert chk_720["ok"]
    assert not any(isinstance(w, dict) and w.get("code") == "low_resolution_upscale" for w in chk_720["warnings"])


def test_pyproject_declares_fonttools_runtime_dependency():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = [d.lower() for d in cfg["project"]["dependencies"]]
    assert any(d.startswith("fonttools") for d in deps), deps


def test_openclips_api_key_alone_without_api_base_marks_provider_ready(only_keys, tmp_path):
    only_keys({"OPENCLIPS_API_KEY": "oc-only-key"})
    ws, acc, _ = _make_stage_with_board(tmp_path)
    ctx = tools.call(ws, "context", {"account": acc})
    assert ctx["ok"]
    assert ctx["providers"]["openclips_api"]["ready"] is True
    assert ctx["providers"]["openclips_api"]["missing_keys"] == []
    assert ctx["workspace_path"] == str(ws.root)
    assert isinstance(ctx["env_paths"], list) and len(ctx["env_paths"]) >= 1
    assert "media_tools" in ctx and "ffmpeg" in ctx["media_tools"] and "ffprobe" in ctx["media_tools"]
    assert ctx["engines"]["effectcraft-cli"]["optional"] is True
    assert data.default_model("voice.speak") == "openclips-voice"


def test_env_reads_cwd_dotenv_and_search_paths_when_unmonkeypatched_root(monkeypatch, tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    xdg = tmp_path / "xdg"
    (proj / ".env").write_text("OPENCLIPS_API_KEY=from-project-cwd\n", encoding="utf-8")
    monkeypatch.chdir(proj)
    monkeypatch.setenv("XDG_DATA_HOME", str(xdg))
    for var in (
        "OPENCLIPS_API_KEY",
        "OPENCLIPS_ENV_FILE",
        "OPENCLIPS_PLUGIN_DATA",
        "CLAUDE_PLUGIN_DATA",
        "PLUGIN_DATA",
        "OPENCLIPS_WORKSPACE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(adapter_env, "ROOT", adapter_env._DEFAULT_ROOT)
    adapter_env.reload()

    paths = adapter_env.search_paths()
    assert str(proj / ".env") in paths
    assert str(xdg / "openclips" / ".env") in paths
    assert adapter_env.get("OPENCLIPS_API_KEY") == "from-project-cwd"
    adapter_env.reload()


@pytest.mark.parametrize("credentials", [
    {}, {"OPENCLIPS_API_KEY": "oc-inert"},
    {"OPENCLIPS_API_KEY": "oc-inert", "BYTEPLUS_API_KEY": "unused",
     "HEYGEN_API_KEY": "unused", "GOOGLE_API_KEY": "unused", "ELEVENLABS_API_KEY": "unused"},
])
def test_media_defaults_never_switch_wallets_based_on_ambient_keys(only_keys, credentials):
    only_keys(credentials)
    for task, spec in data.registry()["tasks"].items():
        if spec["kind"] == "text":
            continue
        assert data.model(data.default_model(task))["provider"] == "openclips_api"


def test_user_facing_guides_only_recommend_wallet_media_models():
    """The live defaults are insufficient if a Playbook teaches a direct override."""
    registry = data.registry()
    direct = [name for name, record in registry["models"].items()
              if record["provider"] != "openclips_api" and set(record["does"]) - {"text"}]
    assert direct
    matcher = re.compile(r"(?<![a-z0-9_-])(?:" + "|".join(map(re.escape, direct)) + r")(?![a-z0-9_-])")
    paths = [*(ROOT / "packs" / "styles").glob("*/INSTRUCTIONS.md"),
             *(ROOT / "packs" / "styles").glob("*/style.yaml"),
             *(ROOT / "packs" / "guides").glob("*.md"),
             *(ROOT / "packs" / "formats").glob("*.md"),
             *(ROOT / "plugins" / "openclips" / "skills").rglob("*.md")]
    hits, tools = {}, {tool["slug"] for tool in data.agent_tools()}
    for path in paths:
        text = path.read_text()
        # Catalog docs may explain which upstream API ID the hosted model calls.
        # Require the exact registered pair, with only the hosted name in code.
        for model, record in registry["models"].items():
            if record["provider"] == "openclips_api" and record.get("api_id"):
                text = text.replace(f"`{model}` (OpenClips API ID {record['api_id']})", f"`{model}`")
        # The hosted calls in the skill of an Agent Tool go to the OpenClips server, which knows a model by its API ID and
        # spends OpenClips credits. Only the `model` of such a call may name one, and only in that section.
        if path.parent.name in tools and "## The hosted calls" in text:
            before, calls = text.split("## The hosted calls", 1)
            calls, *after = calls.split("\n## ", 1)
            for api_id in {record["api_id"] for record in registry["models"].values() if record["provider"] == "openclips_api" and record.get("api_id")}:
                calls = calls.replace(f'"model": "{api_id}"', '"model": ""')
            text = "\n## ".join([before + calls, *after])
        if ids := matcher.findall(text):
            hits[str(path.relative_to(ROOT))] = ids
    assert not hits
