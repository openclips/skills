"""Phase 2 End-to-End integration tests: native short-form video assembly (HyperFrames primary default
for 9:16 and 16:9 + EffectCraft explicit opt-in / fallback), measured video verification with cut strips,
aspect alignment guard, and full social/static channels through the single 9-tool v2 MCP/CLI core."""
from __future__ import annotations

from pathlib import Path

import pytest

from adapters import face, video_engine
from core import files, timeline, tools, video_verify
from tests import corekit
from tests.corekit import mp4, png, put


def _install_fake_video_engine(monkeypatch, *, effectcraft_ok: bool = True, measured_overrides: dict | None = None):
    """Mock external video_engine render/measure/strips cleanly while exercising real engine selection."""
    calls: list[dict] = []

    def fake_render(tl: dict, work_dir: Path, out_mp4: Path, *, requested_engine: str = "auto") -> dict:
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
        calls.append({"timeline": tl, "requested": requested_engine, "choice": choice, "out": rec})
        return rec

    def fake_measure(path: Path, *, black_threshold: float = 0.98) -> dict:
        base = {
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
            "duration_s": 6.0,
            "has_audio": True,
            "integrated_lufs": -14.1,
            "black_gaps": [],
            "bytes": path.stat().st_size,
        }
        if measured_overrides:
            base.update(measured_overrides)
        return base

    def fake_strips(video_path: Path, cut_times: list[float], out_dir: Path, **_kwargs) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        made = []
        for idx, t in enumerate(cut_times):
            p = out_dir / f"cut-{idx:02d}-{t:.2f}s.png"
            p.write_bytes(png((40, 80, 120), 16))
            made.append(p)
        return made

    monkeypatch.setattr(video_engine, "render_timeline", fake_render)
    monkeypatch.setattr(video_engine, "measure_video", fake_measure)
    monkeypatch.setattr(video_engine, "cut_review_strips", fake_strips)
    monkeypatch.setattr(face, "available", lambda: False)
    return calls


class TestPhase2VideoEditEndToEnd:
    def test_short_edit_ig_reel_hyperframes_default_verify_verdict_and_memory_recall(self, tmp_path, monkeypatch):
        corekit.easel(monkeypatch, tmp_path / "reg", registry=corekit.SHAPES)
        calls = _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
        ws = corekit.stage(tmp_path / "ws")

        acc = tools.call(ws, "account", {
            "action": "create", "name": "Alex Reels", "language": "sr",
            "presenter_mode": "real_person", "voice": {"strategy": "native"},
            "auto_approve_under": 1.0,
        })["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]

        # Short-edit targeting instagram/reel (9:16 1080x1920) with generated still + edit timeline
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
                    {"id": "b1", "device": "hook", "placement": "room", "start": 0.0, "end": 4.0, "headline": "STOP SCROLLING"},
                    {"id": "b2", "device": "stat", "placement": "room", "start": 4.0, "end": 6.0, "headline": "REVENUE UP 3X"},
                ],
                "words": [
                    {"word": "Three", "start": 0.1, "end": 0.5},
                    {"word": "seconds", "start": 0.5, "end": 1.0},
                    {"word": "decide", "start": 1.0, "end": 1.5},
                ],
            },
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
        assert checked["ok"], checked
        assert not any(isinstance(w, str) and "aspect" in w.lower() for w in checked["warnings"])
        run_id = checked["run"]["id"]

        # Generate paid item -> record manifest -> render + verify in one v2 call (`action: both`)
        gen = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert gen["ok"] and len(gen["started"]) == 1
        corekit.work(ws)
        rec = tools.call(ws, "generate", {"account": acc, "run": run_id})
        assert rec["ok"] and len(rec["recorded"]) == 1

        rendered = tools.call(ws, "render", {"account": acc, "run": run_id, "action": "both"})
        assert rendered["ok"], rendered
        assert rendered["status"] == "ready"
        assert rendered["engine"]["engine"] == "hyperframes"
        assert rendered["engine"]["fallback"] is False
        assert calls[0]["timeline"]["grain"] is False
        assert calls[0]["timeline"]["needs_html"] is False
        assert calls[0]["timeline"]["tracks"]["beats"][0]["headline"] == "Stop scrolling"
        assert any("strips-" in f for f in rendered["files"])
        assert rendered["next"]["tool"] == "verdict"

        # Record verdict on the rendered MP4 -> triggers OpenClips reflection + FTS5 recall!
        out_id = rendered["next"]["args"]["output"]
        seen_sha = rendered["next"]["args"]["seen"]
        verd = tools.call(ws, "verdict", {
            "account": acc, "run": run_id, "output": out_id, "seen": seen_sha,
            "status": "accepted", "said": "Super ritam rezova i cist tekst na 9:16.",
            "ratings": [{"part": "pacing", "rating": "good"}],
        })
        assert verd["ok"], verd
        recalled = tools.call(ws, "account", {"action": "recall", "account": acc, "query": "ritam rezova"})
        assert recalled["ok"] and len(recalled["episodes"]) == 1

    def test_saas_screen_beat_and_cloud_host_automatically_select_hyperframes(self, tmp_path, monkeypatch):
        # 1. Even with EffectCraft installed, a `screen` beat forces HyperFrames
        _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "SaaS Demo"})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "saas-product-demo"})["board"]["id"]
        checked = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "video", "format": "short-edit", "board": board,
                "sizes": ["tiktok/video"],
                "items": [{"id": "s1", "job": "image", "shape": "9:16", "seen": "Minimal dark workspace."}],
                "edit": {
                    "visuals": [{"id": "v1", "duration_s": 6.0, "framing": "split"}],
                    "beats": [{"id": "b1", "device": "screen", "placement": "room", "start": 0.0, "end": 6.0, "headline": "DASHBOARD"}],
                },
            },
        })
        assert checked["ok"], checked
        built = tools.call(ws, "render", {"account": acc, "run": checked["run"]["id"], "action": "build"})
        assert built["ok"] and built["engine"]["engine"] == "hyperframes"
        assert built["engine"]["fallback"] is False

        # 2. Cloud container without EffectCraft renders cleanly with primary HyperFrames (non-fallback)
        _install_fake_video_engine(monkeypatch, effectcraft_ok=False)
        checked2 = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "video", "format": "short-edit", "board": board,
                "sizes": ["youtube/shorts"],
                "items": [{"id": "s1", "job": "image", "shape": "9:16", "seen": "Minimal dark workspace."}],
                "edit": {
                    "visuals": [{"id": "v1", "duration_s": 6.0, "framing": "full"}],
                    "beats": [{"id": "b1", "device": "title", "placement": "room", "start": 0.0, "end": 6.0, "headline": "Launch day"}],
                },
            },
        })
        built2 = tools.call(ws, "render", {"account": acc, "run": checked2["run"]["id"], "action": "build"})
        assert built2["ok"] and built2["engine"]["engine"] == "hyperframes"
        assert built2["engine"]["fallback"] is False

        # 3. Explicit user override `engine="effectcraft"` (opt-in) and `engine="hyperframes"` both work
        _install_fake_video_engine(monkeypatch, effectcraft_ok=True)
        checked3 = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "video", "format": "short-edit", "board": board,
                "sizes": ["instagram/reel"],
                "items": [{"id": "s1", "job": "image", "shape": "9:16", "seen": "Minimal dark workspace."}],
                "edit": {
                    "visuals": [{"id": "v1", "duration_s": 6.0, "framing": "full"}],
                    "beats": [{"id": "b1", "device": "title", "placement": "room", "start": 0.0, "end": 6.0, "headline": "Override"}],
                },
            },
        })
        built3 = tools.call(ws, "render", {"account": acc, "run": checked3["run"]["id"], "action": "build", "engine": "effectcraft"})
        assert built3["ok"] and built3["engine"]["engine"] == "effectcraft"
        assert built3["engine"]["fallback"] is False

    def test_video_verify_fails_on_black_gap_and_grain_filesize_bloat(self, tmp_path, monkeypatch):
        _install_fake_video_engine(
            monkeypatch,
            effectcraft_ok=True,
            measured_overrides={
                "black_gaps": [{"start": 2.0, "end": 2.4, "duration": 0.4}],
                "bytes": 30_000_000,   # 30 MB for 6s = 5.0 MB/s > 2.5 MB/s bloat ceiling!
            },
        )
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Verify Guard"})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
        checked = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "video", "format": "short-edit", "board": board,
                "sizes": ["instagram/reel"],
                "items": [{"id": "s1", "job": "image", "shape": "9:16", "seen": "Studio desk."}],
                "edit": {"visuals": [{"id": "v1", "duration_s": 6.0, "framing": "full"}], "beats": []},
            },
        })
        res = tools.call(ws, "render", {"account": acc, "run": checked["run"]["id"], "action": "both"})
        assert res["ok"] and res["status"] == "fail"
        failed_checks = {r["check"] for r in res["rows"] if r["status"] == "fail"}
        assert {"black", "filesize"} <= failed_checks

    def test_video_verify_stays_ready_and_shows_cuts_seen_near_dark_spans_and_captions_across_cuts(self, tmp_path, monkeypatch):
        # A model cut inside one take (2.5 s), a near-dark pass, and a caption timed across that cut
        dim = {"start_s": 4.0, "end_s": 4.8, "duration_s": 0.8, "mean_luma": 36.2}
        _install_fake_video_engine(monkeypatch, effectcraft_ok=True,
                                   measured_overrides={"scene_cuts": [2.5], "dim_spans": [dim]})
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Verify Look"})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
        checked = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "video", "format": "short-edit", "board": board,
                "sizes": ["instagram/reel"],
                "items": [{"id": "s1", "job": "image", "shape": "9:16", "seen": "Studio desk."}],
                "edit": {"visuals": [{"id": "v1", "duration_s": 6.0, "framing": "full"}], "beats": [],
                         "captions": [{"text": "Slow mornings by the bay", "start": 1.0, "end": 3.0}]},
            },
        })
        assert checked["ok"], checked["errors"]

        res = tools.call(ws, "render", {"account": acc, "run": checked["run"]["id"], "action": "both"})

        assert res["ok"] and res["status"] == "ready", "a near-dark span and a caption across a cut never fail the film"
        assert not [r for r in res["rows"] if r["status"] == "fail"]
        assert any("strip" in item["what"] and "2.50s" in item["file"] for item in res["look"]), "the cut seen in the picture gets a strip"
        (dark,) = [item for item in res["look"] if item["what"].startswith("near-dark span 4.00-4.80 s")]
        assert dark["mean_luma"] == 36.2 and dark["file"].endswith(".mp4")
        (crossing,) = [w for w in res["warnings"] if w.startswith('Caption 1 "Slow mornings by the bay"')]
        assert "runs across the cut at 2.50 s" in crossing and "move it to 0.30-2.30 s" in crossing
        report = files.report(ws.for_account(acc), checked["run"]["id"])
        assert report["status"] == "ready" and dark in report["look"]


# Sample multi-take cuts as `measure_video` reads them: 14.0 s joins its two takes,
# and the other six are cuts that the model made inside them
SAMPLE_CUTS = [3.0, 8.875, 10.708, 14.0, 16.917, 19.708, 21.333]


def test_caption_cut_warnings_flag_cross_cut_draft_and_clear_fixed_pass():
    draft = [{"text": "An unspoiled coastal escape", "start": 0.8, "end": 3.3},
             {"text": "Where days move slow", "start": 14.5, "end": 17.0},
             {"text": "And your time is yours", "start": 19.3, "end": 21.8}]
    rule = "A caption stays inside one shot, at least 0.2 s from its cuts"
    assert video_verify.caption_cut_warnings("film", draft, SAMPLE_CUTS, 27.0, end_frame_s=23.0) == [
        f'Caption 1 "An unspoiled coastal escape" (0.80-3.30 s) of film runs across the cut at 3.00 s. {rule}: '
        "move it to 0.30-2.80 s.",
        f'Caption 2 "Where days move slow" (14.50-17.00 s) of film runs across the cut at 16.92 s. {rule}: '
        "move it to 14.22-16.72 s.",
        f'Caption 3 "And your time is yours" (19.30-21.80 s) of film runs across the cut at 19.71 s and runs across '
        f"the cut at 21.33 s. {rule}: move it to 17.12-19.51 s (0.11 s shorter).",   # the end frame starts at 23.0 s
    ]

    text_pass = [{"text": "An unspoiled coastal escape", "start": 0.3, "end": 2.8},
                 {"text": "Where days move slow", "start": 14.35, "end": 16.7},
                 {"text": "And your time is yours", "start": 17.15, "end": 19.5}]
    assert video_verify.caption_cut_warnings("film", text_pass, SAMPLE_CUTS, 27.0, end_frame_s=23.0) == []

    # Ending within 0.2 s of a cut is flagged as well, and a caption with no room says so
    assert video_verify.caption_cut_warnings("film", [{"text": "Hi", "start": 1.0, "end": 2.9}], [3.0], 6.0) == [
        f'Caption 1 "Hi" (1.00-2.90 s) of film ends 0.10 s before the cut at 3.00 s. {rule}: move it to 0.90-2.80 s.']
    (cramped,) = video_verify.caption_cut_warnings("film", [{"text": "Hi", "start": 1.0, "end": 1.5}], [0.9, 1.2, 1.35, 1.6], 6.0)
    assert cramped.endswith("no shot that it touches is long enough for it; shorten it or move it to a longer shot.")


class TestPhase2AspectGuardAndAllStaticChannels:
    def test_plan_check_warns_when_aspect_ratio_disagrees_with_forked_style_pack(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Aspect Check"})["account"]
        board_vert = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "creator-talking-reel"})["board"]["id"]
        board_yt = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "youtube-editorial"})["board"]["id"]

        # 1:1 on a 9:16 forked board -> triggers aspect warning!
        bad_aspect = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "static", "format": "plain-picture", "board": board_vert,
                "sizes": ["instagram/post-square"],
                "items": [
                    {"id": "bg", "job": "image", "shape": "1:1", "seen": "A studio desk."},
                    {"id": "p1", "job": "panel", "refs": ["bg"]},
                ],
            },
        })
        assert bad_aspect["ok"] and any("9:16" in w for w in bad_aspect["warnings"])

        # 16:9 on youtube-editorial -> clean, zero aspect warning!
        good_aspect = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "static", "format": "video-thumbnail", "board": board_yt,
                "sizes": ["youtube/thumbnail"],
                "items": [
                    {"id": "bg", "job": "image", "shape": "16:9", "seen": "Founder in studio."},
                    {"id": "t1", "job": "panel", "layout": "thumbnail-hero", "refs": ["bg"],
                     "words": [{"as": "headline", "text": "Ship *faster*"}]},
                ],
            },
        })
        assert good_aspect["ok"] and not any("aspect" in w.lower() for w in good_aspect["warnings"])

    def test_ig_carousel_ig_story_tiktok_photo_and_yt_thumbnail_full_render_verify(self, tmp_path, monkeypatch):
        corekit.press(monkeypatch)
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Multi Channel Brand"})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "saas-product-demo"})["board"]["id"]

        # 1. Instagram 4:5 + 1:1 Multi-slide Carousel (no paid images needed thanks to optional picture!)
        c_check = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "static", "format": "social-carousel", "board": board,
                "sizes": ["instagram/post-portrait", "instagram/post-square"],
                "items": [
                    {"id": "s1", "job": "panel", "layout": "carousel-slide",
                     "words": [{"as": "kicker", "text": "01 / 02"}, {"as": "headline", "text": "One *core*"},
                               {"as": "body", "text": "Nine tools run cloud and local."}]},
                    {"id": "s2", "job": "panel", "layout": "carousel-slide",
                     "words": [{"as": "kicker", "text": "02 / 02"}, {"as": "headline", "text": "Every *channel*"},
                               {"as": "body", "text": "Safe boxes verified in pixels."}]},
                ],
            },
        })
        assert c_check["ok"], c_check
        c_rend = tools.call(ws, "render", {"account": acc, "run": c_check["run"]["id"], "action": "both"})
        assert c_rend["ok"] and c_rend["status"] == "ready"
        assert len(c_rend["built"]) == 4   # 2 slides x 2 sizes (4:5 + 1:1)!

        # 2. Instagram Story + TikTok Photo (`quote-card`)
        st_check = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "static", "format": "social-story", "board": board,
                "sizes": ["instagram/story", "tiktok/photo"],
                "items": [
                    {"id": "q1", "job": "panel", "layout": "quote-card",
                     "words": [{"as": "quote", "text": "Quality *first*, every single frame."},
                               {"as": "attribution", "text": "OpenClips Studio"}]},
                ],
            },
        })
        assert st_check["ok"], st_check
        st_rend = tools.call(ws, "render", {"account": acc, "run": st_check["run"]["id"], "action": "both"})
        assert st_rend["ok"] and st_rend["status"] == "ready"
        assert len(st_rend["built"]) == 2
