"""Offline tests for declarative `production_grammar: code_animation` guard and auto-routing."""
from __future__ import annotations

from pathlib import Path

from core import tools
from tests import corekit
from tests.test_plan_creative_director import _install_production_easel


def _setup_board(tmp_path: Path, monkeypatch, *, pack_slug: str = "faceless-story"):
    _install_production_easel(monkeypatch, tmp_path / "reg")
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Northwind Story", "language": "en"})["account"]
    forked = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": pack_slug, "name": "Story Board"})
    assert forked["ok"], forked
    board = forked["board"]["id"]
    return ws, acc, board


def _codes(warnings: list) -> set[str]:
    return {w["code"] for w in warnings if isinstance(w, dict) and "code" in w}


def test_code_animation_video_mismatch_warns_when_paid_videos_replace_code_scenes(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="faceless-story")
    bad_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "v1", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seconds": 5, "seen": "Animated cutaway shot 1."}]},
            {"id": "v2", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seconds": 5, "seen": "Animated cutaway shot 2."}]},
        ],
        "edit": {
            "visuals": [
                {"id": "v1", "kind": "video", "duration_s": 5.0},
                {"id": "v2", "kind": "video", "duration_s": 5.0},
            ]
        },
    }
    out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": bad_plan})
    assert out["ok"], f"code_animation_video_mismatch must be non-blocking: {out['errors']}"
    assert "code_animation_video_mismatch" in _codes(out["warnings"])


def test_code_animation_stays_clean_with_threejs_scenes_and_lightweight_cutout_images(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="faceless-story")
    scene_file = ws.for_account(acc).path("inbox", "beat1.html")
    scene_file.parent.mkdir(parents=True, exist_ok=True)
    scene_file.write_text("<html><body><div id='root'></div></body></html>", encoding="utf-8")

    good_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "char1", "job": "image", "shape": "1:1", "seen": "Cartoon 2D sprite on neutral ground."},
        ],
        "edit": {
            "beats": [
                {"id": "b1", "kind": "scene", "html": "inbox/beat1.html", "duration_s": 10.0},
            ]
        },
    }
    out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": good_plan})
    assert out["ok"], out["errors"]
    assert "code_animation_video_mismatch" not in _codes(out["warnings"])


def test_code_animation_guide_injects_automatic_grammar_directive(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="faceless-story")
    out = tools.call(ws, "plan", {
        "action": "guide",
        "account": acc,
        "board": board,
        "topic": "format",
        "format": "short-edit",
        "part": 1,
    })
    assert out["ok"], out
    assert "production_grammar: code_animation" in out["text"]
    assert "Three.js" in out["text"]


def test_cinematic_film_board_does_not_trigger_code_animation_mismatch(tmp_path, monkeypatch):
    ws, acc, board = _setup_board(tmp_path, monkeypatch, pack_slug="cinematic-showcase")
    film_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "v1", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seconds": 5, "seen": "Limestone pavilion glide."}]},
            {"id": "v2", "job": "video", "shape": "9:16", "seconds": 5, "resolution": "480p", "shots": [{"seconds": 5, "seen": "Cedar colonnade walkway."}]},
        ],
        "edit": {
            "visuals": [
                {"id": "v1", "kind": "video", "duration_s": 5.0},
                {"id": "v2", "kind": "video", "duration_s": 5.0},
            ]
        },
    }
    out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": film_plan})
    assert out["ok"], out["errors"]
    assert "code_animation_video_mismatch" not in _codes(out["warnings"])
