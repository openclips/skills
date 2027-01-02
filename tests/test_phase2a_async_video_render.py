"""Offline tests for GitHub Issue #105 (Phase 2A: Async Video & Episode Render Worker).

Verifies that video and multi-chapter episode rendering runs on the non-blocking async worker
model (`ws.spawn(draw.work(run_id))`, `edit/drawing.json` status record + draw lease, poll <=
WAIT_S = 25 s), holding the run lease only briefly at start and end so CLI and MCP calls never
hit the 29 s timeout.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from adapters import face, host, video_engine
from core import chapters, cli, draw, files, render_ops, tools, work, workspace
from tests import corekit
from tests.corekit import mp4, png


def _install_fake_video_engine(
    monkeypatch,
    *,
    effectcraft_ok: bool = True,
    gate: threading.Event | None = None,
    render_error: Exception | None = None,
):
    """Mock external video_engine render/concat/measure/strips cleanly while exercising real engine routing."""
    render_calls: list[dict] = []
    concat_calls: list[dict] = []
    measure_calls: list[Path] = []

    def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
        if gate is not None:
            assert gate.wait(30), "test released the slow render gate"
        if render_error is not None:
            raise render_error
        choice = video_engine.choose_engine(tl, requested=requested_engine, effectcraft_ok=effectcraft_ok, hyperframes_ok=True)
        w, h = int(tl["canvas"]["width"]), int(tl["canvas"]["height"])
        dur = float(tl.get("duration_s") or 6.0)
        blob = mp4(dur, w, h)
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(blob)
        rec = {
            "engine": choice["engine"],
            "version": video_engine.EFFECTCRAFT_VERSION if choice["engine"] == "effectcraft" else video_engine.HYPERFRAMES_VERSION,
            "reason": choice["reason"],
            "fallback": choice["fallback"],
            "file": str(out_mp4),
            "bytes": len(blob),
            "duration_s": dur,
            "width": w,
            "height": h,
            "fps": float(tl["canvas"]["fps"]),
        }
        render_calls.append({"timeline": tl, "requested": requested_engine, "choice": choice, "out": rec})
        return rec

    def fake_concat(part_paths: list[Path], out_mp4: Path, *, work_dir: Path | None = None, target_lufs: float | None = None) -> dict:
        assert part_paths and all(p.is_file() for p in part_paths)
        total_dur = 12.0 * len(part_paths)
        blob = mp4(total_dur, 1920, 1080)
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(blob)
        rec = {
            "file": str(out_mp4),
            "parts": len(part_paths),
            "bytes": len(blob),
            "width": 1920,
            "height": 1080,
            "fps": 30.0,
            "duration_s": total_dur,
        }
        concat_calls.append({"parts": [p.name for p in part_paths], "out": out_mp4, "rec": rec})
        return rec

    def fake_measure(path: Path, *, black_threshold: float = 0.98) -> dict:
        measure_calls.append(path)
        return {
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
            "duration_s": 6.0,
            "has_audio": True,
            "integrated_lufs": -14.0,
            "black_gaps": [],
            "bytes": path.stat().st_size,
        }

    def fake_strips(video_path: Path, cut_times: list[float], out_dir: Path, **_kwargs) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        made = []
        for idx, t in enumerate(cut_times):
            p = out_dir / f"cut-{idx:02d}-{t:.2f}s.png"
            p.write_bytes(png((40, 80, 120), 16))
            made.append(p)
        return made

    monkeypatch.setattr(video_engine, "render_timeline", fake_render)
    monkeypatch.setattr(video_engine, "concat_videos", fake_concat)
    monkeypatch.setattr(video_engine, "measure_video", fake_measure)
    monkeypatch.setattr(video_engine, "cut_review_strips", fake_strips)
    monkeypatch.setattr(face, "available", lambda: False)
    return render_calls, concat_calls, measure_calls


def _setup_short_video_run(tmp_path: Path, monkeypatch, *, async_video: bool = True, headline: str = "STOP SCROLLING"):
    corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    ws.host.async_video = async_video
    acc = tools.call(ws, "account", {
        "action": "create", "name": "Async Reels", "language": "en",
        "presenter_mode": "real_person", "voice": {"strategy": "native"},
        "auto_approve_under": 1.0,
    })["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "clip1", "job": "image", "shape": "9:16", "seen": "A studio desk with soft cobalt edge light."},
        ],
        "edit": {
            "fps": 30,
            "visuals": [
                {"id": "clip1", "duration_s": 4.0, "framing": "full"},
                {"id": "v2", "duration_s": 2.0, "framing": "split"},
            ],
            "beats": [
                {"id": "b1", "device": "hook", "placement": "room", "start": 0.0, "end": 4.0, "headline": headline},
                {"id": "b2", "device": "stat", "placement": "room", "start": 4.0, "end": 6.0, "headline": "REVENUE UP 3X"},
            ],
        },
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert checked["ok"], checked
    run_id = checked["run"]["id"]
    gen = tools.call(ws, "generate", {"account": acc, "run": run_id})
    assert gen["ok"] and len(gen["started"]) == 1
    corekit.work(ws)
    rec = tools.call(ws, "generate", {"account": acc, "run": run_id})
    assert rec["ok"] and len(rec["recorded"]) == 1
    return ws, acc, board, run_id, plan


def _long_episode_plan(board: str, *, ch2_headline: str = "LIVE METRICS DASHBOARD") -> dict:
    return {
        "version": 1,
        "kind": "video",
        "format": "long-episode",
        "board": board,
        "sizes": ["youtube/video-1080p"],
        "items": [
            {"id": "still-intro", "job": "image", "shape": "16:9", "seen": "Clean studio desk in warm editorial side light."},
        ],
        "edit": {
            "fps": 30,
            "opener": {"device": "title", "duration_s": 2.5},
            "end_card": {
                "enabled": True,
                "duration_s": 4.0,
                "headline": "SUBSCRIBE FOR MORE",
                "cta": "Watch the architecture guide",
                "bullets": ["Multi-chapter caching", "16:9 safe margins"],
                "url": "openclips.ai",
            },
            "chapters": [
                {
                    "id": "hook-intro",
                    "title": "Opening Promise",
                    "visuals": [
                        {"id": "still-intro", "duration_s": 6.0, "framing": "full"},
                        {"id": "broll-1", "duration_s": 6.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "h1", "device": "title", "placement": "room", "start": 6.0, "end": 12.0, "headline": "THREE ARCHITECTURAL SHIFTS"},
                    ],
                },
                {
                    "id": "product-walkthrough",
                    "title": "Live Product Walkthrough",
                    "visuals": [
                        {"id": "ui-1", "duration_s": 6.0, "framing": "split"},
                        {"id": "ui-2", "duration_s": 6.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "s1", "device": "screen", "placement": "room", "start": 2.5, "end": 12.0, "headline": ch2_headline},
                    ],
                },
                {
                    "id": "takeaways",
                    "title": "Key Takeaways",
                    "visuals": [
                        {"id": "wrap-1", "duration_s": 4.0, "framing": "full"},
                        {"id": "wrap-2", "duration_s": 4.0, "framing": "split"},
                    ],
                    "beats": [
                        {"id": "t1", "device": "list", "placement": "room", "start": 4.0, "end": 8.0, "headline": "NEXT STEPS", "items": ["SHIP", "MEASURE"]},
                    ],
                },
            ],
        },
    }


def test_async_video_render_returns_drawing_then_completes_via_worker_and_is_idempotent(tmp_path, monkeypatch):
    render_calls, _, _ = _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
    ws, acc, _board, run_id, _plan = _setup_short_video_run(tmp_path, monkeypatch, async_video=True)
    monkeypatch.setattr(render_ops, "WAIT_S", 0.05)

    # 1. First render build queues background worker and returns drawing=True well under WAIT_S
    first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert first["ok"], first
    assert first["drawing"] is True
    assert first["built"] == []
    assert first["next"]["who"] == "agent"
    assert first["next"]["tool"] == "render"
    assert first["next"]["args"] == {"action": "build", "run": run_id, "account": acc}
    assert len(ws.host.drawn) == 1
    assert render_calls == []

    acc_ws = ws.for_account(acc)
    rec_pending = files.drawing(acc_ws, run_id)
    assert rec_pending is not None
    assert rec_pending["state"] == "drawing"
    assert rec_pending["kind"] == "video"
    assert rec_pending["requested_engine"] == "auto"

    # 2. Polling while worker is still pending does NOT start a second worker
    poll = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert poll["ok"] and poll["drawing"] is True and poll["built"] == []
    assert len(ws.host.drawn) == 1

    # 3. Worker finishes the render out-of-band
    corekit.work(ws)
    assert len(render_calls) == 1
    rec_done = files.drawing(acc_ws, run_id)
    assert rec_done["state"] == "done"
    assert rec_done["built"] == ["film-instagram-reel"]
    assert rec_done["engine"]["engine"] == "hyperframes"
    assert rec_done["timeline"].endswith("timeline.json")
    assert len(rec_done["video_outputs"]) == 1
    assert not rec_done.get("answered")

    # 4. Follow-up render returns the complete video build answer and marks answered=True
    done = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert done["ok"], done
    assert not done.get("drawing")
    assert done["built"] == ["film-instagram-reel"]
    assert len(done["video_outputs"]) == 1
    assert done["video_outputs"][0]["id"] == "film-instagram-reel"
    assert done["timeline"].endswith("timeline.json")
    assert done["engine"]["engine"] == "hyperframes"
    assert files.drawing(acc_ws, run_id)["answered"] is True

    # 5. Third render sees answered=True + current cached video -> returns built=[] without spawning a second worker
    again = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert again["ok"] and again["built"] == [] and not again.get("drawing")
    assert len(ws.host.drawn) == 1 and len(render_calls) == 1


def test_async_episode_render_and_incremental_chapter_cache_via_worker(tmp_path, monkeypatch):
    render_calls, concat_calls, _ = _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
    corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    ws.host.async_video = True
    monkeypatch.setattr(render_ops, "WAIT_S", 0.05)

    acc = tools.call(ws, "account", {
        "action": "create", "name": "Async YT", "language": "en",
        "presenter_mode": "real_person", "voice": {"strategy": "native"},
        "auto_approve_under": 1.0,
    })["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "youtube-editorial"})["board"]["id"]

    plan = _long_episode_plan(board)
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert checked["ok"], checked
    run_id = checked["run"]["id"]
    assert tools.call(ws, "generate", {"account": acc, "run": run_id})["ok"]
    corekit.work(ws)
    assert tools.call(ws, "generate", {"account": acc, "run": run_id})["ok"]

    # 1. Initial episode build returns drawing=True before worker executes
    first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert first["ok"] and first["drawing"] is True and first["built"] == []
    assert render_calls == [] and concat_calls == []

    # 2. Worker executes full 3-chapter render + concat
    corekit.work(ws)
    assert len(render_calls) == 3 and len(concat_calls) == 1

    # 3. Follow-up render returns full episode metadata and marks answered=True
    done = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert done["ok"], done
    assert not done.get("drawing")
    assert done["built"] == ["film-youtube-video-1080p"]
    assert len(done["video_outputs"]) == 1
    assert done["video_outputs"][0]["chapters"] == 3
    assert done["episode"].endswith("episode.json")
    assert done["chapters_txt"].endswith("chapters.txt")
    assert done["chapters_rendered"] == ["hook-intro", "product-walkthrough", "takeaways"]
    assert done["chapters_cached"] == []
    assert done["engine"]["engine"] == "hyperframes"
    acc_ws = ws.for_account(acc)
    assert files.drawing(acc_ws, run_id)["answered"] is True
    assert chapters.chapters_txt_file(acc_ws, run_id).is_file()

    # 4. Edit ONLY chapter 2 -> triggers incremental worker rendering ONLY chapter 2
    files.save_plan(acc_ws, run_id, _long_episode_plan(board, ch2_headline="UPDATED METRICS V2"))
    rebuild_start = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert rebuild_start["ok"] and rebuild_start["drawing"] is True
    corekit.work(ws)
    rebuilt = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert rebuilt["ok"] and not rebuilt.get("drawing")
    assert rebuilt["chapters_rendered"] == ["product-walkthrough"]
    assert rebuilt["chapters_cached"] == ["hook-intro", "takeaways"]
    assert len(render_calls) == 4 and len(concat_calls) == 2


def test_action_both_pauses_before_verify_while_drawing_then_completes_both(tmp_path, monkeypatch):
    render_calls, _, measure_calls = _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
    ws, acc, _board, run_id, _plan = _setup_short_video_run(tmp_path, monkeypatch, async_video=True)
    monkeypatch.setattr(render_ops, "WAIT_S", 0.05)

    # 1. `action: both` pauses on drawing=True and MUST NOT run verify yet
    first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
    assert first["ok"], first
    assert first["drawing"] is True
    assert first["built"] == []
    assert "status" not in first
    assert first["next"]["tool"] == "render"
    assert first["next"]["args"] == {"action": "both", "run": run_id, "account": acc}
    acc_ws = ws.for_account(acc)
    assert files.report(acc_ws, run_id) is None
    assert measure_calls == []

    # 2. Worker finishes render -> follow-up `action: both` runs verify and merges build + verify
    corekit.work(ws)
    assert len(render_calls) == 1
    second = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
    assert second["ok"], second
    assert not second.get("drawing")
    assert second["status"] == "ready"
    assert second["built"] == ["film-instagram-reel"]
    assert len(second["video_outputs"]) == 1
    assert second["timeline"].endswith("timeline.json")
    assert second["engine"]["engine"] == "hyperframes"
    assert len(measure_calls) == 1
    assert files.report(acc_ws, run_id)["status"] == "ready"
    assert files.drawing(acc_ws, run_id)["answered"] is True
    assert second["next"]["tool"] == "verdict"


def test_crashed_or_dead_video_worker_recovers_cleanly_on_next_render(tmp_path, monkeypatch):
    render_calls, _, _ = _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
    ws, acc, _board, run_id, _plan = _setup_short_video_run(tmp_path, monkeypatch, async_video=True)
    monkeypatch.setattr(render_ops, "WAIT_S", 0.05)
    acc_ws = ws.for_account(acc)

    # Case A: worker killed before taking up the draw (`taken == ""`)
    ws.host.drawing = False
    first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert first["ok"] and first["drawing"] is True
    assert files.drawing(acc_ws, run_id)["taken"] == ""
    assert len(ws.host.drawn) == 1

    # Within GRACE_S, a follow-up poll does NOT spawn a duplicate worker
    still = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert still["ok"] and still["drawing"] is True and len(ws.host.drawn) == 1

    # Once GRACE_S expires without a lease holder, draw.on reads state == "gone" and next call restarts
    monkeypatch.setattr(draw, "GRACE_S", 0.0)
    assert draw.on(acc_ws, run_id)["state"] == "gone"
    ws.host.drawing = True
    restarted = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert restarted["ok"] and restarted["drawing"] is True and len(ws.host.drawn) == 2

    corekit.work(ws)
    done = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert done["ok"] and done["built"] == ["film-instagram-reel"] and len(render_calls) == 1

    # Case B: worker crashed mid-render after setting `taken != ""` (OS released draw lease)
    monkeypatch.setattr(draw, "GRACE_S", 20.0)
    (acc_ws.path("runs", run_id, "out", "film-instagram-reel.mp4")).unlink()
    files.save_drawing(acc_ws, run_id, {
        "version": files.DRAWING_VERSION,
        "state": "drawing",
        "kind": "video",
        "requested_engine": "auto",
        "asked": workspace.now(),
        "taken": workspace.now(),
        "at": workspace.now(),
    })
    assert draw.on(acc_ws, run_id)["state"] == "gone"
    restarted2 = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert restarted2["ok"] and restarted2["drawing"] is True and len(ws.host.drawn) == 3
    corekit.work(ws)
    done2 = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert done2["ok"] and done2["built"] == ["film-instagram-reel"] and len(render_calls) == 2


def test_worker_engine_error_and_refused_recorded_in_drawing_and_surfaced_on_followup(tmp_path, monkeypatch):
    # 1. EngineError inside worker -> state="failed" in drawing.json -> surfaced on follow-up render -> recoverable
    _install_fake_video_engine(
        monkeypatch,
        effectcraft_ok=True,
        render_error=video_engine.EngineError("EffectCraft crashed mid-encode", "Retry or select hyperframes."),
    )
    ws, acc, _board, run_id, _plan = _setup_short_video_run(tmp_path, monkeypatch, async_video=True)
    monkeypatch.setattr(render_ops, "WAIT_S", 0.05)
    acc_ws = ws.for_account(acc)

    first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert first["ok"] and first["drawing"] is True

    corekit.work(ws)
    failed_rec = files.drawing(acc_ws, run_id)
    assert failed_rec["state"] == "failed"
    assert len(failed_rec["errors"]) == 1
    assert failed_rec["errors"][0]["class"] == "machine"
    assert "EffectCraft crashed mid-encode" in failed_rec["errors"][0]["got"]
    assert not failed_rec.get("answered")

    surfaced = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert not surfaced["ok"]
    assert surfaced["errors"][0]["class"] == "machine"
    assert surfaced["errors"][0]["field"] == "engine"
    assert "EffectCraft crashed mid-encode" in surfaced["errors"][0]["got"]
    assert files.drawing(acc_ws, run_id)["answered"] is True

    # Fixing the renderer lets the next render start fresh and succeed
    _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
    retry = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build", "engine": "hyperframes"})
    assert retry["ok"] and retry["drawing"] is True
    assert files.drawing(acc_ws, run_id)["requested_engine"] == "hyperframes"
    corekit.work(ws)
    recovered = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert recovered["ok"] and recovered["built"] == ["film-instagram-reel"]
    assert recovered["engine"]["engine"] == "hyperframes"


def test_worker_refused_missing_visuals_captured_cleanly_in_drawing_json(tmp_path, monkeypatch):
    _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
    corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    ws.host.async_video = True
    monkeypatch.setattr(render_ops, "WAIT_S", 0.05)

    acc = tools.call(ws, "account", {"action": "create", "name": "Missing Vis", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "board": board,
        "sizes": ["instagram/reel"],
        "items": [{"id": "clip1", "job": "image", "shape": "9:16", "seen": "Studio desk."}],
        "edit": {
            "visuals": [{"id": "clip1", "duration_s": 4.0, "framing": "full"}],
            "beats": [],
        },
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert checked["ok"], checked
    run_id = checked["run"]["id"]
    # Intentionally skip generating `clip1` -> triggers Refused inside worker
    first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert first["ok"] and first["drawing"] is True
    corekit.work(ws)

    acc_ws = ws.for_account(acc)
    rec = files.drawing(acc_ws, run_id)
    assert rec["state"] == "failed" and rec["errors"][0]["class"] == "missing"

    surfaced = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert not surfaced["ok"]
    assert surfaced["errors"][0]["class"] == "missing"
    assert surfaced["errors"][0]["field"].startswith("edit.visuals")
    assert files.drawing(acc_ws, run_id)["answered"] is True


def test_worker_unexpected_exception_captured_as_failed_internal_fault(tmp_path, monkeypatch):
    _install_fake_video_engine(
        monkeypatch,
        effectcraft_ok=True,
        render_error=RuntimeError("unexpected encoder segfault"),
    )
    ws, acc, _board, run_id, _plan = _setup_short_video_run(tmp_path, monkeypatch, async_video=True)
    monkeypatch.setattr(render_ops, "WAIT_S", 0.05)
    acc_ws = ws.for_account(acc)

    first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert first["ok"] and first["drawing"] is True
    corekit.work(ws)

    rec = files.drawing(acc_ws, run_id)
    assert rec["state"] == "failed" and rec["errors"][0]["class"] == "internal"
    assert "unexpected encoder segfault" in rec["errors"][0]["got"]

    surfaced = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert not surfaced["ok"]
    assert surfaced["errors"][0]["class"] == "internal"
    assert "unexpected encoder segfault" in surfaced["errors"][0]["got"]
    assert files.drawing(acc_ws, run_id)["answered"] is True


def test_async_video_worker_does_not_hold_run_lease_during_long_render(tmp_path, monkeypatch):
    gate = threading.Event()
    render_calls, _, _ = _install_fake_video_engine(monkeypatch, effectcraft_ok=True, gate=gate)
    ws, acc, _board, run_id, plan = _setup_short_video_run(tmp_path, monkeypatch, async_video=True)
    ws.host.apart = True   # run worker in a real background thread alongside calls
    monkeypatch.setattr(render_ops, "WAIT_S", 0.3)

    holds: list[tuple[str, float]] = []
    orig_lease = ws.host.lease

    def timed_lease(name, seconds, wait=None):
        held = orig_lease(name, seconds, wait)
        if held is None:
            return None
        began, release = time.monotonic(), held.release
        held.release = lambda: (holds.append((name, time.monotonic() - began)), release())[1]
        return held

    monkeypatch.setattr(ws.host, "lease", timed_lease)
    acc_ws = ws.for_account(acc)

    try:
        began = time.monotonic()
        first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        elapsed = time.monotonic() - began
        assert first["ok"] and first["drawing"] is True and elapsed < render_ops.WAIT_S + 2 < 30

        # Wait until worker is actively inside render_timeline (taken != "")
        deadline = time.monotonic() + 5.0
        while not files.drawing(acc_ws, run_id)["taken"]:
            assert time.monotonic() < deadline
            time.sleep(0.01)

        # While the worker renders, concurrent calls & run lease acquisition MUST NOT block
        run_lease_name = f"accounts/{acc}/runs/{run_id}"
        for _ in range(3):
            assert tools.call(ws, "context", {"account": acc, "run": run_id})["ok"]
            assert tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan, "run": run_id})["ok"]
            held = orig_lease(run_lease_name, workspace.LEASE_S, wait=0)
            assert held is not None, "run lease must stay free while the video engine renders"
            held.release()
            time.sleep(0.05)

        poll = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        assert poll["ok"] and poll["drawing"] is True and render_calls == []
    finally:
        gate.set()
        for thread in ws.host.drawers:
            thread.join(30)

    done = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert done["ok"] and done["built"] == ["film-instagram-reel"] and len(render_calls) == 1
    run_holds = [sec for name, sec in holds if name == f"accounts/{acc}/runs/{run_id}"]
    assert run_holds and max(run_holds) < 2.0 < workspace.LEASE_S
    assert len(ws.host.drawn) == 1


def test_real_cli_host_uses_async_video_worker_automatically(tmp_path, monkeypatch, capsys):
    gate = threading.Event()
    render_calls, _, _ = _install_fake_video_engine(monkeypatch, effectcraft_ok=True, gate=gate)
    ws, acc, _board, run_id, _plan = _setup_short_video_run(tmp_path, monkeypatch, async_video=False)

    spawned: list[str] = []
    monkeypatch.setattr(host.Local, "spawn", lambda self, job: spawned.append(job))
    monkeypatch.setattr(render_ops, "WAIT_S", 0.2)

    cmd = ["--workspace", str(ws.root), "render", "--account", acc, "--action", "build", "--run", run_id]
    began = time.monotonic()
    code = cli.main(cmd)
    took = time.monotonic() - began
    out1 = json.loads(capsys.readouterr().out)

    assert code == 0 and took < render_ops.WAIT_S + 2 < 30
    assert out1["ok"] is True and out1["drawing"] is True and out1["built"] == []
    assert spawned == [f"{acc}:{draw.work(run_id)}"]

    # Launch real core.work entrypoint in a background thread (just like the child process on a laptop)
    child = threading.Thread(target=work.main, args=(["--workspace", str(ws.root), spawned[0]],))
    child.start()
    try:
        acc_ws = ws.for_account(acc)
        deadline = time.monotonic() + 5.0
        while not files.drawing(acc_ws, run_id)["taken"]:
            assert time.monotonic() < deadline
            time.sleep(0.01)

        assert cli.main(cmd) == 0
        out2 = json.loads(capsys.readouterr().out)
        assert out2["ok"] is True and out2["drawing"] is True and spawned == [f"{acc}:{draw.work(run_id)}"]
    finally:
        gate.set()
        child.join(30)

    assert cli.main(cmd) == 0
    done = json.loads(capsys.readouterr().out)
    assert done["ok"] is True and done["built"] == ["film-instagram-reel"] and len(render_calls) == 1
    assert len(done["video_outputs"]) == 1 and done["timeline"].endswith("timeline.json")

    # Follow-up CLI call after answered=True returns built=[] without spawning another worker
    assert cli.main(cmd) == 0
    repeat = json.loads(capsys.readouterr().out)
    assert repeat["ok"] is True and repeat["built"] == [] and len(spawned) == 1


def test_plan_change_during_async_video_render_discards_stale_output_cleanly(tmp_path, monkeypatch):
    gate = threading.Event()
    _install_fake_video_engine(monkeypatch, effectcraft_ok=True, gate=gate)
    ws, acc, _board, run_id, plan = _setup_short_video_run(tmp_path, monkeypatch, async_video=True)
    ws.host.apart = True
    monkeypatch.setattr(render_ops, "WAIT_S", 0.2)
    acc_ws = ws.for_account(acc)

    try:
        first = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        assert first["ok"] and first["drawing"] is True
        deadline = time.monotonic() + 5.0
        while not files.drawing(acc_ws, run_id)["taken"]:
            assert time.monotonic() < deadline
            time.sleep(0.01)

        # Mutate the plan while the background worker is actively rendering
        updated = json.loads(json.dumps(plan))
        updated["edit"]["beats"][0]["headline"] = "UPDATED MID RENDER"
        assert tools.call(ws, "plan", {"action": "check", "account": acc, "plan": updated, "run": run_id})["ok"]
    finally:
        gate.set()
        for thread in ws.host.drawers:
            thread.join(30)

    stale = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert stale["ok"] and stale["built"] == []
    assert any("changed while the video was rendered" in w for w in stale["warnings"])
    assert not (acc_ws.path("runs", run_id, "out", "film-instagram-reel.mp4")).exists()

    # Next render builds the updated plan cleanly
    ws.host.apart = False
    rebuilt_start = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert rebuilt_start["ok"] and rebuilt_start["drawing"] is True
    corekit.work(ws)
    rebuilt = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
    assert rebuilt["ok"] and rebuilt["built"] == ["film-instagram-reel"]
    assert (acc_ws.path("runs", run_id, "out", "film-instagram-reel.mp4")).is_file()
