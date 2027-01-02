"""Comprehensive offline tests for Phase 2B (#106): Core Adapter Wiring.

Covers all four v2 capabilities without live network calls or external renderers:
1. Presenter eye-band audit for ALL presenters (including `virtual_figure`,
   explicit `presenter.source`, and full-frame multi-chapter episodes), auto safe-framing on
   presenter collection (`core/runs.py:record`), and chapter safe-framing propagation (`core/chapters.py`).
2. Best-effort OpenCV raw video shot-boundary scan on collect (`shots_measured`) and
   `plan check --run` structured warnings (`visual_crosses_measured_shot`, `measured_shot_shortfall`).
3. Native `seed-audio-1.5` Money Gate (`sfx` job kind): registry task `audio.sfx`, BytePlus adapter
   text-to-SFX and video-to-SFX (`prepare`/`cost`/`submit`/`collect`), plan validation, `leaves`
   disclosure, and manifest recording.
4. Optional Critic hook in `render` (`action: verify` / `both`): default-off $0 path, explicit
   `critic: true` with `critic_modes: [visual, speech, sound]`, and graceful missing-API-key fallback.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import re
import wave
from pathlib import Path

import numpy as np
import pytest

from adapters import critic as critic_adapter, env, face, host, network, providers, video_engine
from adapters.providers import byteplus
from core import accounts, catalog, chapters, data, files, frames, media, plans, runs, tools, video_verify
from core.workspace import Workspace
from tests import corekit
from tests.corekit import Wire, mp4, png


# --- Helpers -------------------------------------------------------------------------------------


def _ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path / "ws", host.Local(tmp_path / "ws"))


def _make_wav_bytes(seconds: float = 2.0, *, sr: int = 48000, freq: float = 330.0) -> bytes:
    n = max(1, int(round(seconds * sr)))
    t = np.arange(n, dtype=np.float64) / sr
    pcm16 = (np.clip(0.25 * np.sin(2.0 * math.pi * freq * t), -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm16.tobytes())
    return buf.getvalue()


def _stage_video_account(tmp_path: Path, *, presenter_mode: str = "virtual_figure", language: str = "en", dialect: str = ""):
    ws = corekit.stage(tmp_path / "ws")
    acc_args = {
        "action": "create",
        "name": "Phase2B Brand",
        "language": language,
        "presenter_mode": presenter_mode,
        "auto_approve_under": 5.0,
    }
    if dialect:
        acc_args["dialect"] = dialect
    acc = tools.call(ws, "account", acc_args)["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "youtube-editorial"})["board"]["id"]
    return ws, acc, board


def _fake_measure_video(width: int = 1920, height: int = 1080, duration_s: float = 10.0):
    def _measure(path: Path, **_kw) -> dict:
        return {
            "width": width,
            "height": height,
            "fps": 30.0,
            "duration_s": duration_s,
            "has_audio": True,
            "integrated_lufs": -14.0,
            "true_peak_db": -1.5,
            "black_spans": [],
            "dim_spans": [],
            "scene_cuts": [],
            "bytes": path.stat().st_size if path.is_file() else 250_000,
        }
    return _measure


# --- 1. Presenter Eye-Band Audit + Auto Safe Framing --------------------------


class TestPresenterEyeAuditAndAutoSafeFraming:
    def test_imp_093_video_verify_audits_all_presenters_virtual_figure_and_explicit_source(self, tmp_path, monkeypatch):
        ws = _ws(tmp_path)
        run_id = ws.mint("runs", "r")
        out_mp4 = ws.path("runs", run_id, "out", "film-instagram-reel.mp4")
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(mp4(6.0, 1080, 1920))

        monkeypatch.setattr(video_engine, "measure_video", _fake_measure_video(1080, 1920, 6.0))
        monkeypatch.setattr(face, "available", lambda: True)

        calls = []

        def fake_audit(path: Path, **kw):
            calls.append(kw)
            return {
                "sampled": 12,
                "detected": 12,
                "outside_frames": 5,
                "min_eye_ratio": 0.34,
                "max_eye_ratio": 0.40,
                "eye_ratios": [0.35, 0.39, 0.40],
                "ok": False,
            }

        monkeypatch.setattr(face, "audit_video_eyes", fake_audit)
        rec = {"id": "film-instagram-reel", "size": "instagram/reel", "file": "out/film-instagram-reel.mp4"}

        # 1. `virtual_figure` account triggers eye audit and fails when frames sit outside 28-37%
        tl_virtual = {
            "duration_s": 6.0,
            "presenter": {"mode": "virtual_figure", "layout": "split-top", "eye_band": [0.28, 0.37]},
            "tracks": {"audio": {}, "beats": [], "captions": [], "end_card": {}},
            "diagnostics": {},
        }
        rows_v, _, _, _ = video_verify.measure_output(ws, run_id, rec, timeline_doc=tl_virtual)
        eye_v = [r for r in rows_v if r["check"] == "eyes"]
        assert len(eye_v) == 1 and eye_v[0]["status"] == "fail"
        assert eye_v[0]["got"]["outside_frames"] == 5

        # 2. `footage_only` account WITH an explicit `presenter.source` STILL runs eye audit!
        tl_explicit_src = {
            "duration_s": 6.0,
            "presenter": {
                "mode": "footage_only",
                "layout": "full",
                "source": f"runs/{run_id}/raw/host.mp4",
                "eye_band": [0.28, 0.37],
            },
            "tracks": {"audio": {}, "beats": [], "captions": [], "end_card": {}},
            "diagnostics": {},
        }
        rows_s, _, _, _ = video_verify.measure_output(ws, run_id, rec, timeline_doc=tl_explicit_src)
        eye_s = [r for r in rows_s if r["check"] == "eyes"]
        assert len(eye_s) == 1 and eye_s[0]["status"] == "fail"

        # A tall film of a person who filmed themselves hears about it, and fails nothing: nobody can ask for another take
        for filmed in ({"presenter": {**tl_explicit_src["presenter"], "filmed": True}},
                       {"presenter": tl_virtual["presenter"], "tracks": {**tl_virtual["tracks"], "visuals": [{"recording": True, "framing": {"shape": "full"}}]}}):
            rows_f, _, said, _ = video_verify.measure_output(ws, run_id, rec, timeline_doc={**tl_explicit_src, **filmed})
            assert not [r for r in rows_f if r["check"] == "eyes"] and any("34-40% of the height" in w for w in said)

        # A caption on the mouth is no matter of taste
        cap = {"start": 1.0, "end": 2.0, "text": "hi", "words": [], "position": {"box": [146, 1138, 934, 1240]}}
        over_a_cutaway = {**cap, "start": 4.0, "end": 5.0}   # the face there is not the person's
        monkeypatch.setattr(face, "mouths_covered", lambda path, shown, **kw: [at for at, top, bottom in shown if top == 1138 / 1920 and bottom == 1240 / 1920])
        shots = [{"recording": True, "start": 0.0, "end": 3.0, "framing": {"shape": "full"}}, {"start": 3.0, "end": 6.0, "framing": {"shape": "full"}}]
        covered = {**tl_explicit_src, "presenter": {**tl_explicit_src["presenter"], "filmed": True},
                   "tracks": {**tl_explicit_src["tracks"], "captions": [cap, over_a_cutaway], "visuals": shots}}
        rows_c, _, _, _ = video_verify.measure_output(ws, run_id, rec, timeline_doc=covered)
        assert [r["got"] for r in rows_c if r["check"] == "captions" and r["status"] == "fail"] == [{"on_the_mouth_at_s": [1.5]}]

        # The same in a wide film
        monkeypatch.setattr(video_engine, "measure_video", _fake_measure_video(1920, 1080, 6.0))
        rows_w, _, said, _ = video_verify.measure_output(ws, run_id, {**rec, "size": "youtube/video-1080p"}, timeline_doc={
            **tl_explicit_src, "presenter": {**tl_explicit_src["presenter"], "filmed": True}})
        assert not [r for r in rows_w if r["check"] == "eyes"] and any("34-40% of the height" in w for w in said)
        monkeypatch.setattr(video_engine, "measure_video", _fake_measure_video(1080, 1920, 6.0))

        # A dim room that somebody filmed is a real picture. A dark film with nobody in it is an empty stage.
        lit = video_engine.measure_video
        monkeypatch.setattr(video_engine, "measure_video", lambda *a, **k: {
            **lit(*a, **k), "dim_spans": [{"start_s": 0.0, "end_s": 6.0, "duration_s": 6.0, "mean_luma": 0.01}]})
        filmed = {**tl_explicit_src, "presenter": {**tl_explicit_src["presenter"], "filmed": True}}
        for seen, status in ((12, "ok"), (3, "fail")):
            monkeypatch.setattr(face, "audit_video_eyes", lambda path, seen=seen, **kw: {**fake_audit(path), "detected": seen})
            rows_d, _, said, _ = video_verify.measure_output(ws, run_id, rec, timeline_doc=filmed)
            assert [r["status"] for r in rows_d if r["check"] == "stage"] == [status]
            assert any("dark from start to end" in w for w in said) is (status == "ok")
        monkeypatch.setattr(video_engine, "measure_video", lit)

        # 3. `footage_only` WITHOUT `presenter.source` skips eye audit cleanly
        tl_none = {
            "duration_s": 6.0,
            "presenter": {"mode": "footage_only", "layout": "none"},
            "tracks": {"audio": {}, "beats": [], "captions": [], "end_card": {}},
            "diagnostics": {},
        }
        calls.clear()
        rows_n, _, _, _ = video_verify.measure_output(ws, run_id, rec, timeline_doc=tl_none)
        assert not [r for r in rows_n if r["check"] == "eyes"]
        assert calls == []

    def test_imp_117_episode_verify_audits_full_frame_presenter_chapters(self, tmp_path, monkeypatch):
        ws = _ws(tmp_path)
        run_id = ws.mint("runs", "r")
        out_mp4 = ws.path("runs", run_id, "out", "film-youtube-video-1080p.mp4")
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        out_mp4.write_bytes(mp4(36.0, 1920, 1080))

        monkeypatch.setattr(video_engine, "measure_video", _fake_measure_video(1920, 1080, 36.0))
        monkeypatch.setattr(video_engine, "cut_review_strips", lambda *a, **kw: [])
        monkeypatch.setattr(face, "available", lambda: True)

        captured = {}

        def fake_audit(path: Path, **kw):
            captured.update(kw)
            return {
                "sampled": 40,
                "detected": 40,
                "outside_frames": 9,
                "min_eye_ratio": 0.24,
                "max_eye_ratio": 0.33,
                "ok": False,
            }

        monkeypatch.setattr(face, "audit_video_eyes", fake_audit)

        ep_doc = {
            "version": 1,
            "run_id": run_id,
            "total_duration_s": 36.0,
            "master_lufs": -14.0,
            "chapters": [
                {
                    "id": "ch1-intro",
                    "start_s": 0.0,
                    "duration_s": 12.0,
                    "timeline": {
                        "duration_s": 12.0,
                        "presenter": {
                            "mode": "virtual_figure",
                            "layout": "avatar-right",
                            "source": f"runs/{run_id}/raw/host.mp4",
                            "eye_band": [0.28, 0.37],
                            "framing": [{"start": 0.0, "end": 4.0, "presenter": "full"}],
                        },
                        "tracks": {"visuals": [], "beats": []},
                        "diagnostics": {"cut_times": []},
                    },
                },
                {
                    "id": "ch2-full-host",
                    "start_s": 12.0,
                    "duration_s": 12.0,
                    "timeline": {
                        "duration_s": 12.0,
                        "presenter": {
                            "mode": "virtual_figure",
                            "layout": "full",
                            "source": f"runs/{run_id}/raw/host.mp4",
                            "eye_band": [0.28, 0.37],
                        },
                        "tracks": {"visuals": [], "beats": []},
                        "diagnostics": {"cut_times": []},
                    },
                },
                {
                    "id": "ch3-broll-only",
                    "start_s": 24.0,
                    "duration_s": 12.0,
                    "timeline": {
                        "duration_s": 12.0,
                        "presenter": {"mode": "footage_only", "layout": "none"},
                        "tracks": {"visuals": [], "beats": []},
                        "diagnostics": {"cut_times": []},
                    },
                },
            ],
            "pacing_audit": {"warnings": []},
            "timestamps": {"warnings": []},
        }

        ctx, _ = video_verify.episode_verify_context(ep_doc)
        assert ctx["presenter"]["layout"] == "avatar-right"
        assert ctx["presenter"]["framing"] == [
            {"start": 0.0, "end": 4.0, "presenter": "full"},
            {"start": 12.0, "end": 24.0, "presenter": "full"},
            {"start": 24.0, "end": 36.0, "presenter": "off"},
        ]

        rec = {"id": "film-youtube-video-1080p", "size": "youtube/video-1080p", "file": "out/film-youtube-video-1080p.mp4"}
        rows, _, _, _ = video_verify.verify_episode(ws, run_id, rec, ep_doc)
        eye_rows = [r for r in rows if r["check"] == "eyes"]
        assert len(eye_rows) == 1 and eye_rows[0]["status"] == "fail"
        assert captured["card_rect"] == video_verify.AVATAR_RIGHT_CARD_RECT
        assert captured["framing_spans"] == ctx["presenter"]["framing"]

    def test_imp_093_runs_record_audits_presenter_and_persists_safe_framing(self, tmp_path, monkeypatch):
        ws = _ws(tmp_path)
        run_id = ws.mint("runs", "r")
        scope = runs.scope(run_id)
        pres_rel = f"{scope}/raw/host-r1-a.mp4"
        pres_path = ws.path(pres_rel)
        pres_path.parent.mkdir(parents=True, exist_ok=True)
        pres_path.write_bytes(mp4(8.0, 1920, 1080))

        job_id = "j_00001111"
        job_rec = {
            "version": 1,
            "id": job_id,
            "scope": scope,
            "item": "host",
            "take": "r1-a",
            "kind": "presenter",
            "key": "k" * 64,
            "approval": {"estimate": "e" * 16, "said": "ok", "how": "told", "by": "u", "at": "2026-12-06T00:00:00Z"},
            "provider": "heygen",
            "model": "heygen-avatar-6",
            "state": "done",
            "held_usd": 0.8,
            "usd": 0.8,
            "basis": "list",
            "prompt": "calm delivery",
            "request": {"prompt": "calm delivery"},
            "leaves": [],
            "makes": f"{scope}/raw/host-r1-a",
            "handle": {"video_id": "v1"},
            "files": [{"file": pres_rel, "sha256": files.sha256(pres_path), "bytes": pres_path.stat().st_size}],
            "error": None,
            "at": {"reserved": "2026-12-06T00:00:00Z", "done": "2026-12-06T00:00:05Z"},
        }
        ws.write_json(ws.path(scope, "jobs", f"{job_id}.json"), job_rec)

        run_doc = {
            "version": 1,
            "id": run_id,
            "estimate": {"digest": "e" * 16, "plan": "a" * 64, "board": {}, "total_usd": 0.8, "to_pay_usd": 0.0, "rows": [], "leaves": []},
            "takes": [{
                "id": "host-r1-a",
                "item": "host",
                "round": 1,
                "letter": "a",
                "job": job_id,
                "from": {"item": "b" * 64, "style": "s1", "assets": {}, "rows": []},
            }],
            "by": "u",
            "at": "2026-12-06T00:00:00Z",
        }
        files.save_run(ws, run_doc)

        # Case A: eyes drifted low (0.34..0.41 -> 3 frames outside 28-37%) -> persists eye_audit + safe_framing!
        monkeypatch.setattr(face, "available", lambda: True)
        monkeypatch.setattr(face, "audit_video_eyes", lambda p, **kw: {
            "sampled": 10,
            "detected": 10,
            "outside_frames": 3,
            "min_eye_ratio": 0.34,
            "max_eye_ratio": 0.41,
            "eye_ratios": [0.34, 0.35, 0.36, 0.38, 0.40, 0.41],
            "ok": False,
        })

        new_rows = runs.record(ws, run_doc)
        assert len(new_rows) == 1
        row = new_rows[0]
        assert row["eye_audit"]["outside_frames"] == 3 and row["eye_audit"]["ok"] is False
        assert "safe_framing" in row
        assert row["safe_framing"]["offset_px"] < 0
        assert row["safe_framing"]["scale"] > 1.0
        assert row["safe_framing"]["outside_frames"] == 0 and row["safe_framing"]["ok"] is True

        # Stored manifest.json passes strict schema validation (`additionalProperties: False`)
        manifest = files.manifest(ws, run_id)
        assert len(manifest["rows"]) == 1 and manifest["rows"][0]["safe_framing"] == row["safe_framing"]

        # Case C: clean presenter take (`outside_frames == 0`) stores `eye_audit` (ok=True) and omits `safe_framing`
        pres3_rel = f"{scope}/raw/host-r3-a.mp4"
        pres3_path = ws.path(pres3_rel)
        pres3_path.write_bytes(mp4(4.0, 1920, 1080))
        job3 = {**job_rec, "id": "j_00003333", "take": "r3-a", "makes": f"{scope}/raw/host-r3-a",
                "files": [{"file": pres3_rel, "sha256": files.sha256(pres3_path), "bytes": pres3_path.stat().st_size}]}
        ws.write_json(ws.path(scope, "jobs", "j_00003333.json"), job3)
        run_doc["takes"].append({
            "id": "host-r3-a", "item": "host", "round": 3, "letter": "a", "job": "j_00003333",
            "from": {"item": "b" * 64, "style": "s1", "assets": {}, "rows": []},
        })
        monkeypatch.setattr(face, "audit_video_eyes", lambda p, **kw: {
            "sampled": 8, "detected": 8, "outside_frames": 0,
            "min_eye_ratio": 0.31, "max_eye_ratio": 0.34, "eye_ratios": [0.31, 0.32, 0.34], "ok": True,
        })
        new_rows_3 = runs.record(ws, run_doc)
        assert len(new_rows_3) == 1
        assert new_rows_3[0]["eye_audit"]["ok"] is True and new_rows_3[0]["eye_audit"]["outside_frames"] == 0
        assert "safe_framing" not in new_rows_3[0]

        # Case B: synthetic/unreadable video raises inside audit_video_eyes -> gracefully skips without crashing
        pres2_rel = f"{scope}/raw/host-r2-a.mp4"
        pres2_path = ws.path(pres2_rel)
        pres2_path.write_bytes(mp4(4.0, 1920, 1080))
        job2 = {**job_rec, "id": "j_00002222", "take": "r2-a", "makes": f"{scope}/raw/host-r2-a",
                "files": [{"file": pres2_rel, "sha256": files.sha256(pres2_path), "bytes": pres2_path.stat().st_size}]}
        ws.write_json(ws.path(scope, "jobs", "j_00002222.json"), job2)
        run_doc["takes"].append({
            "id": "host-r2-a", "item": "host", "round": 2, "letter": "a", "job": "j_00002222",
            "from": {"item": "b" * 64, "style": "s1", "assets": {}, "rows": []},
        })
        monkeypatch.setattr(face, "audit_video_eyes", lambda p, **kw: (_ for _ in ()).throw(RuntimeError("cannot open")))
        new_rows_2 = runs.record(ws, run_doc)
        assert len(new_rows_2) == 1
        assert "eye_audit" not in new_rows_2[0] and "safe_framing" not in new_rows_2[0]

    def test_imp_093_117_chapters_propagate_safe_framing_scaled_to_target_canvas(self, tmp_path):
        ws = _ws(tmp_path)
        acc, _ = accounts.create(ws, name="Longform", language="en", presenter_mode="virtual_figure", voice={"strategy": "native"})
        board = catalog.fork_pack(ws, acc["id"], "youtube-editorial")["board"]
        board_id = board["id"] if isinstance(board, dict) else board
        acc_ws = ws.for_account(acc["id"])
        run_id = "r_sf000001"
        host_rel = "raw/host-r1-a.mp4"
        host_abs = acc_ws.path("runs", run_id, host_rel)
        host_abs.parent.mkdir(parents=True, exist_ok=True)
        host_abs.write_bytes(mp4(12.0, 1920, 1080))

        manifest_rows = {
            "host": {
                "id": "host-r1-a",
                "item": "host",
                "job": "presenter",
                "file": host_rel,
                "sha256": files.sha256(host_abs),
                "width": 1920,
                "height": 1080,
                "seconds": 12.0,
                "safe_framing": {
                    "offset_px": -48.0,
                    "scale": 1.0889,
                    "target_eye_ratio": 0.325,
                    "min_eye_ratio": 0.295,
                    "max_eye_ratio": 0.355,
                    "outside_frames": 0,
                    "ok": True,
                },
            },
        }
        plan = {
            "version": 1,
            "kind": "video",
            "format": "long-episode",
            "board": board_id,
            "sizes": ["youtube/video-1080p"],
            "items": [],
            "edit": {
                "presenter": {"item": "host", "layout": "full"},
                "chapters": [
                    {
                        "id": "ch1",
                        "title": "Opening",
                        "visuals": [{"id": "host", "item": "host", "kind": "presenter", "duration_s": 12.0, "framing": "full"}],
                    },
                ],
            },
        }

        ep_1080 = chapters.compile_episode(
            acc_ws, run_id, plan=plan, manifest_rows=manifest_rows, account=acc, size_record=frames.size("youtube/video-1080p")
        )
        ch_tl_1080 = ep_1080["chapters"][0]["timeline"]
        assert ch_tl_1080["presenter"]["safe_framing"]["offset_px"] == -48.0
        assert ch_tl_1080["presenter"]["safe_framing"]["scale"] == pytest.approx(1.0889)
        vis_fr = ch_tl_1080["tracks"]["visuals"][0]["framing"]
        assert vis_fr["offset_px"] == -48.0 and vis_fr["scale"] == pytest.approx(1.0889)

        # At 4K (2160px tall = 2x 1080px), offset_px scales cleanly to -96.0!
        ep_4k = chapters.compile_episode(
            acc_ws, run_id, plan=plan, manifest_rows=manifest_rows, account=acc, size_record=frames.size("youtube/video-4k")
        )
        ch_tl_4k = ep_4k["chapters"][0]["timeline"]
        assert ch_tl_4k["presenter"]["safe_framing"]["offset_px"] == -96.0
        assert ch_tl_4k["tracks"]["visuals"][0]["framing"]["offset_px"] == -96.0


# --- 2. Raw Video Shot-Boundary Scan + Plan Check Warnings ------------------------------


class TestRawVideoShotScanAndPlanWarnings:
    def test_imp_075_runs_record_scans_shots_and_gracefully_handles_synthetic_and_errors(self, tmp_path, monkeypatch):
        ws = _ws(tmp_path)
        run_id = ws.mint("runs", "r")
        scope = runs.scope(run_id)

        def _stage_video_take(item_id: str, take_id: str, job_id: str, blob: bytes):
            rel = f"{scope}/raw/{take_id}.mp4"
            p = ws.path(rel)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(blob)
            ws.write_json(ws.path(scope, "jobs", f"{job_id}.json"), {
                "version": 1, "id": job_id, "scope": scope, "item": item_id, "take": take_id.split("-", 1)[1],
                "kind": "video", "key": hashlib.sha256(job_id.encode()).hexdigest(),
                "approval": {"estimate": "e" * 16, "said": "ok", "how": "told", "by": "u", "at": "2026-12-06T00:00:00Z"},
                "provider": "byteplus", "model": "seedance-2.5", "state": "done", "held_usd": 1.0, "usd": 1.0,
                "basis": "list", "prompt": "storm", "request": {"prompt": "storm"}, "leaves": [],
                "makes": f"{scope}/raw/{take_id}", "handle": {"task_id": "t1"},
                "files": [{"file": rel, "sha256": files.sha256(p), "bytes": p.stat().st_size}],
                "error": None, "at": {"reserved": "2026-12-06T00:00:00Z", "done": "2026-12-06T00:00:05Z"},
            })
            return {
                "id": take_id, "item": item_id, "round": 1, "letter": "a", "job": job_id,
                "from": {"item": "b" * 64, "style": "s1", "assets": {}, "rows": []},
            }

        run_doc = {
            "version": 1, "id": run_id,
            "estimate": {"digest": "e" * 16, "plan": "a" * 64, "board": {}, "total_usd": 1.0, "to_pay_usd": 0.0, "rows": [], "leaves": []},
            "takes": [_stage_video_take("storm", "storm-r1-a", "j_aaaa0001", mp4(16.06, 1280, 720))],
            "by": "u", "at": "2026-12-06T00:00:00Z",
        }
        files.save_run(ws, run_doc)

        # Multi-shot take with cuts at 5.04 / 8.96 / 14.38 -> 4 contiguous measured spans
        monkeypatch.setattr(video_engine, "scan_video", lambda p: {"cuts": [5.04, 8.96, 14.38], "dim_spans": []})
        rows = runs.record(ws, run_doc)
        assert len(rows) == 1
        assert rows[0]["shots_measured"] == [[0.0, 5.04], [5.04, 8.96], [8.96, 14.38], [14.38, 16.06]]
        assert files.manifest(ws, run_id)["rows"][0]["shots_measured"] == rows[0]["shots_measured"]

        # Tiny synthetic MP4 with no cuts -> gracefully omits `shots_measured`
        run_doc["takes"].append(_stage_video_take("tiny", "tiny-r1-a", "j_aaaa0002", mp4(4.0, 1280, 720)))
        monkeypatch.setattr(video_engine, "scan_video", lambda p: {"cuts": [], "dim_spans": []})
        rows2 = runs.record(ws, run_doc)
        assert len(rows2) == 1 and "shots_measured" not in rows2[0]

        # OpenCV failure -> gracefully ignored
        run_doc["takes"].append(_stage_video_take("broken", "broken-r1-a", "j_aaaa0003", mp4(4.0, 1280, 720)))
        monkeypatch.setattr(video_engine, "scan_video", lambda p: (_ for _ in ()).throw(RuntimeError("cv2 boom")))
        rows3 = runs.record(ws, run_doc)
        assert len(rows3) == 1 and "shots_measured" not in rows3[0]

    def test_imp_075_plan_check_run_emits_crossing_and_shortfall_warnings(self, tmp_path):
        ws, acc, board = _stage_video_account(tmp_path, presenter_mode="footage_only")
        plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board,
            "sizes": ["instagram/reel"],
            "items": [{
                "id": "storm",
                "job": "video",
                "model": "openclips-video",
                "shape": "9:16",
                "seconds": 16,
                "resolution": "720p",
                "shots": [
                    {"seconds": 5.0, "seen": "Wide harbor dusk clouds."},
                    {"seconds": 4.0, "seen": "Sailor ties rope on deck."},
                    {"seconds": 3.5, "seen": "Rain hits lantern glass."},
                    {"seconds": 3.5, "seen": "Runner sprints across pier."},
                ],
            }],
            "edit": {
                "visuals": [
                    # Cleanly inside shot 1 [0.0, 5.04] -> NO warning
                    {"id": "v-clean", "item": "storm", "in_s": 0.0, "duration_s": 4.9},
                    # Crosses cut at 5.04 (> 0.15s inside [4.0, 7.0]) -> visual_crosses_measured_shot!
                    {"id": "v-cross", "item": "storm", "in_s": 4.0, "duration_s": 3.0},
                    # Cut at 5.04 is only 0.04s inside [5.0, 8.96] (<= 0.15s margin) -> NO false positive
                    {"id": "v-edge", "item": "storm", "in_s": 5.0, "duration_s": 3.9},
                ],
            },
        }
        first = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert first["ok"], first["errors"]
        run_id = first["run"]["id"]

        # Seed manifest.json with measured spans matching [5.04, 3.92, 5.42, 1.68]
        scoped = ws.for_account(acc)
        clip_rel = "raw/storm-r1-a.mp4"
        clip_abs = scoped.path("runs", run_id, clip_rel)
        clip_abs.parent.mkdir(parents=True, exist_ok=True)
        clip_abs.write_bytes(mp4(16.06, 720, 1280))
        files.save_manifest(scoped, run_id, {
            "version": files.MANIFEST_VERSION,
            "rows": [{
                "id": "storm-r1-a",
                "item": "storm",
                "job": "video",
                "source": "generated",
                "file": clip_rel,
                "sha256": files.sha256(clip_abs),
                "bytes": clip_abs.stat().st_size,
                "width": 720,
                "height": 1280,
                "seconds": 16.06,
                "shots_measured": [[0.0, 5.04], [5.04, 8.96], [8.96, 14.38], [14.38, 16.06]],
                "model": "openclips-video",
                "usd": 5.6,
                "record": "jobs/j_11112222.json",
                "from": {"item": "a" * 64, "style": "s1", "assets": {}, "rows": []},
                "at": "2026-12-06T00:00:00Z",
            }],
        })

        rechecked = tools.call(ws, "plan", {"action": "check", "account": acc, "run": run_id, "plan": plan})
        assert rechecked["ok"], rechecked["errors"]
        structured = [w for w in rechecked["warnings"] if isinstance(w, dict) and "code" in w]

        shortfalls = [w for w in structured if w["code"] == "measured_shot_shortfall"]
        assert len(shortfalls) == 1
        assert shortfalls[0]["item"] == "storm" and shortfalls[0]["shot"] == 4
        assert shortfalls[0]["planned_s"] == 3.5 and shortfalls[0]["measured_s"] == pytest.approx(1.68)
        assert shortfalls[0]["shortfall_s"] == pytest.approx(1.82)

        crossings = [w for w in structured if w["code"] == "visual_crosses_measured_shot"]
        assert len(crossings) == 1
        assert crossings[0]["segment"] == "v-cross"
        assert crossings[0]["crossed_cuts"] == [5.04]


# --- 3. Native `seed-audio-1.5` Money Gate (`sfx` job kind) --------------------------------------


class TestSeedAudioSfxMoneyGate:
    def test_registry_and_byteplus_adapter_text_and_v2a_sfx(self, tmp_path, monkeypatch):
        task = data.task("audio.sfx")
        assert task is not None and task["kind"] == "sfx" and task["default"] == "openclips-sfx"
        rec = data.model("seed-audio-1.5")
        assert rec is not None and rec["provider"] == "byteplus"
        assert "sfx" in rec["does"] and "audio_sfx" in rec["does"] and "audio_separate" in rec["does"]
        assert rec["usd_per_second"] == 0.01
        assert rec["makes"]["format"] == "wav" and 5 in rec["makes"]["seconds"]

        # 1. Text-to-SFX prepare / cost / submit / collect
        req_text = byteplus.prepare(rec, {"kind": "sfx", "prompt": "crisp mechanical camera shutter click", "seconds": 2})
        assert req_text == {
            "kind": "sfx",
            "model": "dola-seed-audio-1-5-261128",
            "prompt": "crisp mechanical camera shutter click",
            "seconds": 2.0,
        }
        assert byteplus.cost(rec, req_text) == {"usd": 0.02, "basis": "list", "read": "2026-12-06"}
        assert byteplus.cost(rec, req_text, {"duration_ms": 1800}) == {"usd": 0.018, "basis": "metered", "read": "2026-12-06"}

        wav_blob = _make_wav_bytes(1.8)
        monkeypatch.setenv("BYTEPLUS_API_KEY", "test-bp-key")
        captured_calls = []

        def fake_call(method, url, **kw):
            captured_calls.append((method, url, kw))
            return {
                "id": "sa_text_1",
                "content": {"audios": [{"url": "https://files.example/sfx-click.wav", "type": "sfx"}]},
                "usage": {"final_duration_ms": 1800},
            }

        def fake_dl(url, dest, **kw):
            Path(dest).write_bytes(wav_blob)
            return Path(dest)

        monkeypatch.setattr(network, "call", fake_call)
        monkeypatch.setattr(network, "download", fake_dl)

        handle = byteplus.submit(rec, req_text, tmp_path)
        assert handle == {"kind": "sfx", "url": "https://files.example/sfx-click.wav", "duration_ms": 1800}
        assert captured_calls[0][1].endswith("/contents/generations")
        assert captured_calls[0][2]["payload"]["content"] == [{"type": "text", "text": "crisp mechanical camera shutter click"}]

        dest = tmp_path / "click.part"
        got = byteplus.collect(rec, handle, dest)
        assert got == {"state": "done", "usage": {"duration_ms": 1800}}
        assert media.measure_audio(dest.read_bytes())["format"] == "wav"

        # 2. Video-to-SFX (v2a) binds local video as data URL and checks SHA-256 tamper protection
        vid = tmp_path / "runs" / "r_1" / "raw" / "clip.mp4"
        vid.parent.mkdir(parents=True, exist_ok=True)
        vid.write_bytes(mp4(6.0, 1280, 720))
        sha = files.sha256(vid)
        req_v2a = byteplus.prepare(rec, {
            "kind": "sfx",
            "prompt": "gentle ocean surf against timber pier",
            "seconds": 6,
            "video": {"file": "runs/r_1/raw/clip.mp4", "sha256": sha},
        })
        captured_calls.clear()
        handle_v2a = byteplus.submit(rec, req_v2a, tmp_path)
        assert handle_v2a["kind"] == "sfx"
        sent_content = captured_calls[0][2]["payload"]["content"]
        assert sent_content[0]["role"] == "reference_video"
        assert sent_content[0]["video_url"]["url"].startswith("data:video/mp4;base64,")
        assert sent_content[1] == {"type": "text", "text": "gentle ocean surf against timber pier"}

        # Tampered video file raises Refused BEFORE network call ($0 spent)
        vid.write_bytes(mp4(6.0, 640, 360))
        captured_calls.clear()
        with pytest.raises(providers.Refused, match="changed after its estimate was approved"):
            byteplus.submit(rec, req_v2a, tmp_path)
        assert captured_calls == []

        # Clear 400 refusal raises Refused; missing key raises Refused with zero calls
        monkeypatch.setattr(network, "call", lambda *a, **kw: (_ for _ in ()).throw(
            network.HttpError(400, "https://ark.example/contents/generations", json.dumps({"error": {"code": "BadPrompt", "message": "refused"}}))
        ))
        with pytest.raises(providers.Refused):
            byteplus.submit(rec, req_text, tmp_path)

        monkeypatch.delenv("BYTEPLUS_API_KEY", raising=False)
        monkeypatch.setattr(env, "_file", {})
        with pytest.raises(providers.Refused, match="is not set"):
            byteplus.submit(rec, req_text, tmp_path)

    def test_sfx_money_gate_e2e_plan_validation_and_two_stage_video_foley(self, tmp_path, monkeypatch):
        ws, acc, board = _stage_video_account(tmp_path, presenter_mode="footage_only")

        # 1. Static plan refuses `sfx`
        static_bad = {
            "version": 1, "kind": "static", "format": "social-post", "board": board,
            "sizes": ["instagram/post-portrait"],
            "items": [
                {"id": "fx1", "job": "sfx", "prompt": "soft paper flip", "seconds": 2},
                {"id": "bg", "job": "image", "shape": "4:5", "seen": "Clean desk."},
                {"id": "p1", "job": "panel", "refs": ["bg"]},
            ],
        }
        r_static = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": static_bad})
        assert not r_static["ok"] and any(e["field"] == "items[0].job" for e in r_static["errors"])

        # 2. Invalid duration (7s not in [1,2,3,4,5,6,8,10,15,20,30]) refused at plan check
        bad_sec = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [{"id": "fx1", "job": "sfx", "model": "seed-audio-1.5", "prompt": "soft whoosh", "seconds": 7}],
        }
        r_sec = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_sec})
        assert not r_sec["ok"] and any(e["field"] == "items[0].seconds" for e in r_sec["errors"])

        # 2b. Invalid `sfx` ref naming an image item refused at plan check
        bad_ref = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "img1", "job": "image", "shape": "9:16", "seen": "Rain on glass."},
                {"id": "fx1", "job": "sfx", "prompt": "rain", "ref": "img1", "seconds": 4},
            ],
        }
        r_ref = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_ref})
        assert not r_ref["ok"] and any(e["field"] == "items[1].ref" for e in r_ref["errors"])

        # 2c. A model that reads words only is never sent the clip, so a sound that names one is refused before it is paid
        deaf = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "clip1", "job": "video", "shape": "9:16", "resolution": "1080p", "seconds": 6, "shots": [{"seconds": 6, "seen": "Rain on a tin windowsill."}]},
                {"id": "fx1", "job": "sfx", "prompt": "rain", "ref": "clip1", "seconds": 4},
            ],
        }
        r_deaf = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": deaf, "dry_run": True})
        assert not r_deaf["ok"] and [e["field"] for e in r_deaf["errors"]] == ["items[1].ref"]
        assert "reads words only" in r_deaf["errors"][0]["fix"] and "`seed-audio-1.5`" in r_deaf["errors"][0]["fix"]
        # A Run that was approved with it goes on: each later step reads the plan again, and is only told
        again = plans.check(ws.for_account(acc), {**deaf, "language": "en"}, preview=True)
        assert not again["errors"] and [w["item"] for w in again["warnings"] if isinstance(w, dict) and w.get("code") == "sfx_without_its_clip"] == ["fx1"]
        del deaf["items"][1]["ref"]
        r_heard = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": deaf, "dry_run": True})
        assert r_heard["ok"] and not [w for w in r_heard["warnings"] if isinstance(w, dict) and w.get("code") == "sfx_without_its_clip"]

        # 3. Full E2E: video clip + standalone text-to-SFX + video-synced foley (`ref: "clip1"`)
        wav_2s = _make_wav_bytes(2.0)
        wav_6s = _make_wav_bytes(6.0)
        clip_bytes = mp4(6.0, 720, 1280)
        Wire(monkeypatch, {
            ("POST", "/contents/generations/tasks"): {"id": "cgt-sfx-1"},
            ("GET", "/contents/generations/tasks/cgt-sfx-1"): {
                "status": "succeeded",
                "content": {"video_url": "https://files.example/clip1.mp4"},
                "usage": {"completion_tokens": 129600},
            },
            ("GET", "https://files.example/clip1.mp4"): clip_bytes,
            ("POST", "/contents/generations"): [
                {"id": "sa_1", "content": {"audios": [{"url": "https://files.example/fx-click.wav"}]}, "usage": {"duration_ms": 2000}},
                {"id": "sa_2", "content": {"audios": [{"url": "https://files.example/fx-foley.wav"}]}, "usage": {"duration_ms": 6000}},
            ],
            ("GET", "https://files.example/fx-click.wav"): wav_2s,
            ("GET", "https://files.example/fx-foley.wav"): wav_6s,
        })
        monkeypatch.setattr(video_engine, "scan_video", lambda p: {"cuts": [], "dim_spans": []})

        plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "clip1", "job": "video", "model": "seedance-2.5",
                    "shape": "9:16", "seconds": 6, "resolution": "720p",
                    "shots": [{"seconds": 6, "seen": "Raindrops splash onto a tin windowsill."}],
                },
                {"id": "fx-click", "job": "sfx", "model": "seed-audio-1.5", "prompt": "subtle ceramic mug set down on oak desk", "seconds": 2},
                {"id": "fx-foley", "job": "sfx", "model": "seed-audio-1.5", "prompt": "steady rain tapping tin windowsill", "ref": "clip1", "seconds": 6},
            ],
            "edit": {"visuals": [{"id": "v1", "item": "clip1", "start": 0.0, "end": 6.0}]},
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked["errors"]
        assert not any(isinstance(w, str) and "No panel shows" in w for w in checked["warnings"])
        rows_est = {r["item"]: r for r in checked["estimate"]["rows"]}
        assert rows_est["fx-click"]["model"] == "seed-audio-1.5" and rows_est["fx-click"]["usd"] == 0.02
        assert rows_est["fx-foley"]["model"] == "seed-audio-1.5" and rows_est["fx-foley"]["usd"] == 0.06
        run_id = checked["run"]["id"]

        # Wave 1: clip1 AND standalone fx-click start; fx-foley waits for clip1
        g1 = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert g1["ok"], g1
        assert sorted(j["item"] for j in g1["started"]) == ["clip1", "fx-click"]
        corekit.work(ws)

        # Wave 2: clip1 & fx-click record into manifest; fx-foley binds clip1 MP4 (disclosed in leaves) and starts!
        g2 = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert g2["ok"], g2
        assert [j["item"] for j in g2["started"]] == ["fx-foley"]
        corekit.work(ws)

        # Wave 3: fx-foley records into manifest
        g3 = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert g3["ok"] and any("fx-foley-" in r for r in g3["recorded"])

        scoped = ws.for_account(acc)
        mrows = {r["item"]: r for r in files.manifest(scoped, run_id)["rows"]}
        assert set(mrows) == {"clip1", "fx-click", "fx-foley"}
        assert mrows["fx-click"]["job"] == "sfx" and mrows["fx-click"]["seconds"] == pytest.approx(2.0, abs=0.05)
        assert mrows["fx-foley"]["job"] == "sfx" and mrows["fx-foley"]["seconds"] == pytest.approx(6.0, abs=0.05)
        foley_job = json.loads(scoped.path("runs", run_id, mrows["fx-foley"]["record"]).read_text())
        assert len(foley_job["leaves"]) == 1 and foley_job["leaves"][0]["to"] == "byteplus"
        assert foley_job["leaves"][0]["file"].endswith(".mp4")


# --- 4. Optional Critic Hook in `render` (`action: verify` / `both`) -----------------------------


class TestRenderVerifyCriticHook:
    def _build_mocked_video_run(self, tmp_path: Path, monkeypatch):
        ws, acc, board = _stage_video_account(tmp_path, presenter_mode="footage_only", language="sr-Latn", dialect="ekavian")
        scoped = ws.for_account(acc)

        def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
            w, h = int(tl["canvas"]["width"]), int(tl["canvas"]["height"])
            dur = float(tl.get("duration_s") or 6.0)
            blob = mp4(dur, w, h)
            out_mp4.parent.mkdir(parents=True, exist_ok=True)
            out_mp4.write_bytes(blob)
            return {
                "engine": "effectcraft", "version": "0.25.1", "reason": "test", "fallback": False,
                "file": str(out_mp4), "bytes": len(blob), "duration_s": dur, "width": w, "height": h, "fps": 30.0,
            }

        monkeypatch.setattr(video_engine, "render_timeline", fake_render)
        monkeypatch.setattr(video_engine, "measure_video", _fake_measure_video(1080, 1920, 6.0))
        monkeypatch.setattr(video_engine, "cut_review_strips", lambda *a, **kw: [])
        monkeypatch.setattr(face, "available", lambda: False)

        plan = {
            "version": 1, "kind": "video", "format": "short-edit", "board": board,
            "language": "sr-Latn", "sizes": ["instagram/reel"],
            "items": [{"id": "vo", "job": "voice", "text": "Ovaj proizvod radi tiho i brzo."}],
            "edit": {
                "fps": 30,
                "beats": [{"id": "b1", "device": "hook", "placement": "room", "start": 0.0, "end": 6.0, "headline": "BRZO I TIHO"}],
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked["errors"]
        run_id = checked["run"]["id"]
        built = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "build"})
        assert built["ok"], built
        return ws, scoped, acc, run_id

    def test_verify_default_skips_critic_and_explicit_critic_runs_requested_modes(self, tmp_path, monkeypatch):
        ws, scoped, acc, run_id = self._build_mocked_video_run(tmp_path, monkeypatch)

        called_modes = []
        monkeypatch.setattr(
            critic_adapter, "critique_render",
            lambda p, **kw: called_modes.append(("visual", kw)) or {
                "overall_score": 8.6, "verdict": "pass", "cost_usd": 0.015,
                "blocking_defects": [], "local_zero_cost_fixes": [],
            },
        )
        monkeypatch.setattr(
            critic_adapter, "critique_speech",
            lambda p, **kw: called_modes.append(("speech", kw)) or {
                "mode": "speech", "overall_score": 6.0, "verdict": "regenerate", "cost_usd": 0.012,
                "natural_native": False, "flagged_words": [{"word": "proizvod", "issue": "slurred", "detail": "slurred"}],
                "blocking_defects": ["[slurred] \"proizvod\": slurred"],
            },
        )
        monkeypatch.setattr(
            critic_adapter, "critique_sound",
            lambda p, **kw: called_modes.append(("sound", kw)) or {
                "mode": "sound", "overall_score": 8.2, "verdict": "pass", "cost_usd": 0.010,
                "voice_clarity": 8.5, "sfx_pleasantness": 8.0, "music_balance": 8.0,
                "archetype_match": True, "harsh_or_synthetic_cues": [], "blocking_defects": [],
            },
        )

        # 1. Default verify (`critic` omitted) -> 100% free, zero Critic calls, no `critic` key
        v_free = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "verify"})
        assert v_free["ok"] and v_free["status"] == "ready"
        assert v_free["usd"] == 0.0
        assert "critic" not in v_free
        assert called_modes == []

        # 2. Explicit `critic: True` with all 3 modes (auto-approved under account auto_approve_under=5.0).
        # Because speech critic returns `verdict: "regenerate"` with blocking_defects, verify MUST hard-fail (`status == "fail"`).
        v_full = tools.call(ws, "render", {
            "account": acc, "run": run_id, "action": "verify",
            "critic": True, "critic_modes": ["visual", "speech", "sound"],
        })
        assert v_full["ok"] and v_full["status"] == "fail"
        assert any(r["check"] == "critic_speech" and r["status"] == "fail" for r in v_full["rows"])
        assert [m for m, _ in called_modes] == ["visual", "speech", "sound"]
        # Speech mode received account language, dialect, and script context
        speech_kw = called_modes[1][1]
        assert speech_kw["language"] == "sr-Latn" and speech_kw["dialect"] == "ekavian"
        assert "Ovaj proizvod" in speech_kw["expected_script"]

        out_id = "film-instagram-reel"
        assert v_full["critic"]["modes"] == ["visual", "speech", "sound"]
        assert v_full["critic"]["cost_usd"] == pytest.approx(0.037)
        assert v_full["usd"] == pytest.approx(0.037)
        assert v_full["critic"]["outputs"][out_id]["visual"]["verdict"] == "pass"
        assert v_full["critic"]["outputs"][out_id]["speech"]["verdict"] == "regenerate"
        assert v_full["critic"]["outputs"][out_id]["sound"]["verdict"] == "pass"
        assert any("Critic (speech)" in w and "regenerate" in w for w in v_full["warnings"])

        # 3. `action: both` also forwards `critic: True` and `critic_modes`
        called_modes.clear()
        v_both = tools.call(ws, "render", {
            "account": acc, "run": run_id, "action": "both",
            "critic": True, "critic_modes": ["sound"],
        })
        assert v_both["ok"] and v_both["status"] == "ready"
        assert [m for m, _ in called_modes] == ["sound"]
        assert v_both["critic"]["modes"] == ["sound"]
        assert v_both["critic"]["outputs"][out_id]["sound"]["verdict"] == "pass"

    def test_verify_critic_missing_api_key_warns_without_crashing_measured_verify(self, tmp_path, monkeypatch):
        ws, scoped, acc, run_id = self._build_mocked_video_run(tmp_path, monkeypatch)

        def fail_no_key(*a, **kw):
            raise RuntimeError("GOOGLE_API_KEY is not set")

        monkeypatch.setattr(critic_adapter, "critique_render", fail_no_key)

        res = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "verify", "critic": True})
        assert res["ok"] is True and res["status"] == "ready"
        assert res["usd"] == 0.0
        assert any("Critic (visual) skipped" in w and "GOOGLE_API_KEY" in w for w in res["warnings"])
        assert "GOOGLE_API_KEY" in res["critic"]["outputs"]["film-instagram-reel"]["visual"]["error"]
        # verify.json was still written cleanly
        assert files.report(scoped, run_id)["status"] == "ready"


@pytest.mark.parametrize("measured, check, says", [
    ({"has_audio": False, "integrated_lufs": None}, "audio", "no sound in the file"), ({"duration_s": 5.3}, "whole", 5.3), ({"audio_s": 3.0}, "audio", "the sound ends after 3.00 s"),
    ({}, None, None), ({"duration_s": 5.95, "audio_s": 5.9}, None, None),
])
def test_a_film_that_lost_its_sound_or_its_end_is_not_ready(tmp_path, monkeypatch, measured, check, says):
    ws = _ws(tmp_path)
    run_id = ws.mint("runs", "r")
    out = ws.path("runs", run_id, "out", "film-instagram-reel.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(mp4(6.0, 1080, 1920))
    real = _fake_measure_video(1080, 1920, 6.0)
    monkeypatch.setattr(video_engine, "measure_video", lambda path, **more: {**real(path), "audio_s": 6.0, **measured})
    record = {"id": "film-instagram-reel", "size": "instagram/reel", "file": "out/film-instagram-reel.mp4", "duration_s": 6.0, "audio_mix": {"integrated_lufs": -14.0}}
    rows, _, _, _ = video_verify.measure_output(ws, run_id, record, timeline_doc={"duration_s": 6.0, "tracks": {"audio": {}}})
    failed = [row for row in rows if row["status"] == "fail"]
    assert [row["check"] for row in failed] == ([check] if check else []) and (not check or failed[0]["got"] == says and "Rebuild" in failed[0]["fix"])


def test_a_film_that_was_made_without_sound_may_be_silent(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    run_id = ws.mint("runs", "r")
    out = ws.path("runs", run_id, "out", "film-instagram-reel.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(mp4(6.0, 1080, 1920))
    real = _fake_measure_video(1080, 1920, 6.0)
    monkeypatch.setattr(video_engine, "measure_video", lambda path, **more: {**real(path), "has_audio": False, "integrated_lufs": None})
    rows, _, _, _ = video_verify.measure_output(ws, run_id, {"id": "film-instagram-reel", "size": "instagram/reel", "file": "out/film-instagram-reel.mp4", "duration_s": 6.0})
    assert not [row for row in rows if row["status"] == "fail"]


def test_every_row_that_a_film_can_get_fits_in_the_report():
    """A row of an unknown name would break the report in place of failing the film."""
    source = Path(video_verify.__file__).read_text(encoding="utf-8")
    named = set(re.findall(r"_row\(\s*\"(\w+)\"", source))
    assert "whole" in named and named <= set(files.FILM_CHECKS), named - set(files.FILM_CHECKS)
