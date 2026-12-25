"""Offline tests for Money Gate & job resilience."""
from __future__ import annotations

import http.client
import io
import json
import socket
import urllib.error
import wave
from pathlib import Path

from adapters import network
from adapters.providers import PreSendError, elevenlabs, openclips_api
from core import data, files, jobs, runs, tools
from tests import corekit


def test_imp_146_and_052_pre_send_proxy_dns_and_upload_errors_fail_at_zero_usd(tmp_path, monkeypatch):
    """Pre-send network refusals (proxy/DNS/upload) must end as `failed` at $0, never `uncertain`."""
    ws = corekit.stage(tmp_path / "ws")
    acct = tools.call(ws, "account", {"action": "create", "name": "Sandbox Brand", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]

    # 1. Proxy CONNECT refusal during workspace discovery -> PreSendError -> failed $0
    def proxy_refused(method, url, **kwargs):
        raise urllib.error.URLError("Tunnel connection failed: 403 Forbidden")

    monkeypatch.setenv("OPENCLIPS_API_BASE", "https://api.openclips.example")
    monkeypatch.setenv("OPENCLIPS_API_KEY", "test-token")
    monkeypatch.setattr(network, "request", proxy_refused)
    checked = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": {
        "version": 1,
        "kind": "static",
        "format": "plain-picture",
        "board": board,
        "sizes": ["instagram/post-square"],
        "items": [
            {"id": "img1", "job": "image", "shape": "1:1", "seen": "Sunlit ceramic mug on oak table."},
            {"id": "p1", "job": "panel", "refs": ["img1"]},
        ],
    }})
    assert checked["ok"], checked["errors"]
    run_id = checked["run"]["id"]
    paid = tools.call(ws, "generate", {
        "account": acct,
        "run": run_id,
        "approve": {"estimate": checked["estimate"]["digest"], "said": "ok"},
    })
    assert paid["ok"], paid["errors"]
    job_id = paid["started"][0]["id"]
    corekit.work(ws)

    acct_ws = ws.for_account(acct)
    rec = jobs.find(acct_ws, job_id)
    assert rec["state"] == "failed", f"Expected failed/$0, got {rec['state']}: {rec.get('error')}"
    assert rec["usd"] == 0.0
    assert "api.openclips" in (rec.get("error") or "").lower() or "host" in (rec.get("error") or "").lower()

    # 2. Direct DNS gaierror on submit -> also failed/$0, never uncertain
    def dns_fail(record, request, folder, told=None):
        raise socket.gaierror(-2, "Name or service not known")

    rec2_ask = jobs.quote(acct_ws, runs.scope(run_id), [{
        "item": "img2", "take": "r1-a", "kind": "image", "model": "openclips-image",
        "job": {"prompt": "test", "shape": "1:1", "pictures": []},
        "makes": f"{runs.scope(run_id)}/raw/img2-r1-a",
    }])
    monkeypatch.setattr(openclips_api, "submit", dns_fail)
    started2 = jobs.pay(acct_ws, runs.scope(run_id), rec2_ask[0], rec2_ask[1], {"estimate": rec2_ask[0]["digest"], "said": "ok"})
    jobs.run(acct_ws, started2[0]["id"], stay=0)
    done2 = jobs.find(acct_ws, started2[0]["id"])
    assert done2["state"] == "failed" and done2["usd"] == 0.0


def test_imp_147_music_incomplete_read_recovers_valid_mp3_above_90_percent(tmp_path, monkeypatch):
    """When >= 90% of a generated MP3 arrives before TCP IncompleteRead, recover instead of double-billing."""
    valid_mp3_partial = b"ID3\x03\x00\x00\x00\x00\x00\x00" + (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20  # ~8.3 KB

    def cut_off_request(method, url, **kwargs):
        raise http.client.IncompleteRead(valid_mp3_partial, expected=200)

    monkeypatch.setattr(network, "request", cut_off_request)
    rec = data.model("music-v2.5")
    req = elevenlabs.prepare(rec, {"prompt": "warm solo piano, no drums", "seconds": 15})
    handle = elevenlabs.submit(rec, req, tmp_path)
    assert handle["kind"] == "music"
    out_mp3 = tmp_path / "bed.mp3"
    collected = elevenlabs.collect(rec, handle, out_mp3)
    assert collected["state"] == "done"
    assert out_mp3.read_bytes() == valid_mp3_partial


def test_imp_061_plan_check_and_render_collect_finished_jobs_into_manifest(tmp_path, monkeypatch):
    """After job finishes, `plan check --run` and `render` auto-record manifest rows without needing extra `generate`."""
    corekit.press(monkeypatch)
    ws = corekit.stage(tmp_path / "ws")
    acct = tools.call(ws, "account", {"action": "create", "name": "Collect Brand", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]

    # Fake openclips_api submit/collect producing a valid 1:1 PNG
    monkeypatch.setattr(openclips_api, "submit", lambda rec, req, folder, told=None: {"creative_id": "99", "workspace_id": "1"})
    def fake_collect(rec, handle, dest):
        dest.write_bytes(corekit.png((40, 80, 120), size=64))
        return {"state": "done", "usage": {"credits": 4}}
    monkeypatch.setattr(openclips_api, "collect", fake_collect)

    plan = {
        "version": 1,
        "kind": "static",
        "format": "plain-picture",
        "board": board,
        "sizes": ["instagram/post-square"],
        "items": [
            {"id": "bg", "job": "image", "shape": "1:1", "seen": "Ceramic cup on sunlit wood."},
            {"id": "p1", "job": "panel", "refs": ["bg"]},
        ],
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": plan})
    run_id = checked["run"]["id"]
    paid = tools.call(ws, "generate", {
        "account": acct,
        "run": run_id,
        "approve": {"estimate": checked["estimate"]["digest"], "said": "go"},
    })
    assert paid["ok"]
    corekit.work(ws)

    # Do NOT call `generate` again! Call `plan check --run` directly -> manifest row must be recorded
    acct_ws = ws.for_account(acct)
    assert files.manifest(acct_ws, run_id)["rows"] == []
    rechecked = tools.call(ws, "plan", {"action": "check", "account": acct, "run": run_id, "plan": plan})
    assert rechecked["ok"], rechecked["errors"]
    assert len(files.manifest(acct_ws, run_id)["rows"]) == 1


def test_imp_045_imp_054_and_imp_077_short_pick_ceiling_carryover_and_early_speech(tmp_path, monkeypatch):
    """Short pick id (`r1-b`), ceiling carry-over across unchanged plan waves, and early `speech` dispatch."""
    ws = corekit.stage(tmp_path / "ws")
    acct = tools.call(ws, "account", {"action": "create", "name": "Wave Brand", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]

    # Fake voice + image + speech + video provider calls
    monkeypatch.setattr(openclips_api, "submit", lambda rec, req, folder, told=None: {"creative_id": "101", "workspace_id": "1"})
    def fake_oc_collect(rec, handle, dest):
        if "video" in (rec.get("does") or ()):
            dest.write_bytes(corekit.mp4(seconds=6, width=480, height=854))
            return {"state": "done", "usage": {"credits": 75.6}}
        dest.write_bytes(corekit.png((120, 100, 90), size=64))
        return {"state": "done", "usage": {"credits": 4}}
    monkeypatch.setattr(openclips_api, "collect", fake_oc_collect)

    # Voice (`eleven-v4` default) & Speech (ElevenLabs Scribe)
    def _fake_wav(seconds: float = 4.0) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(8000)
            wf.writeframes(b"\x00\x00" * int(8000 * seconds))
        return buf.getvalue()

    def fake_el_submit(rec, req, folder):
        if req.get("kind") == "voice":
            staged = elevenlabs._stage_bytes(folder, _fake_wav(4.0), ".wav")
            return {"kind": "voice", "format": "wav", "chars": len(req.get("text") or ""), **staged}
        return {
            "kind": "speech",
            "transcript": {"text": "Hello world", "words": [{"word": "Hello", "start": 0.1, "end": 0.5}], "language": "en", "pace": {}},
            "usage": {"seconds": 4.0},
        }

    monkeypatch.setattr(elevenlabs, "submit", fake_el_submit)

    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "models": {"voice": "eleven-v4", "speech": "scribe-v2"},
        "items": [
            {"id": "vo", "job": "voice", "text": "Hello world"},
            {"id": "kf", "job": "image", "shape": "9:16", "pick": True, "takes": 2, "seen": "Desk in warm morning sun."},
            {"id": "clip", "job": "video", "shape": "9:16", "seconds": 6, "resolution": "480p", "frame": "kf",
             "shots": [{"seconds": 6, "seen": "Hand opens notebook on the sunlit desk."}]},
            {"id": "sp", "job": "speech", "ref": "vo"},
        ],
        "edit": {"visuals": [{"id": "v1", "item": "clip", "start": 0.0, "end": 6.0}]},
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": plan})
    assert checked["ok"], checked["errors"]
    run_id = checked["run"]["id"]

    # Wave 1: approve once with ceiling_usd covering the full run -> starts voice (`vo`)
    w1 = tools.call(ws, "generate", {
        "account": acct,
        "run": run_id,
        "approve": {"estimate": checked["estimate"]["digest"], "ceiling_usd": 5.00, "said": "approve up to $5"},
    })
    assert w1["ok"] and [j["item"] for j in w1["started"]] == ["vo"]
    corekit.work(ws)

    # Wave 2: call `generate` WITHOUT repeating approval -> ceiling carries forward AND `sp` (speech)
    # dispatches alongside `kf` (image) immediately because `vo` is done!
    w2 = tools.call(ws, "generate", {"account": acct, "run": run_id})
    assert w2["ok"], w2["errors"]
    started_items = {j["item"] for j in w2["started"]}
    assert "kf" in started_items and "sp" in started_items, f"Expected kf & sp in wave 2, got {started_items}"
    corekit.work(ws)

    # Pick using SHORT take id `r1-b` AND ceiling carries forward to start `clip`!
    w3 = tools.call(ws, "generate", {
        "account": acct,
        "run": run_id,
        "pick": {"item": "kf", "row": "r1-b", "said": "second take looks cleanest"},
    })
    assert w3["ok"], w3["errors"]
    assert [j["item"] for j in w3["started"]] == ["clip"]
