"""Offline tests for ADR-0014 Phase 4: kit/video/widgets, multi-speaker roles, joined-box, and head-tracked captions."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import face, video_engine
from core import data, frames, timeline, tools
from core.answer import Refused
from tests import corekit
from tools import validate


def test_video_widgets_catalog_and_context_exposure(tmp_path):
    widgets = data.video_widgets()
    assert widgets == [
        "ai-chat-exchange",
        "bar-chart-race",
        "code-diff-highlight",
        "comment-sticker",
        "depth-card-stack",
        "emoji-reveal",
        "floating-notification-stack",
        "glass-title",
        "kinetic-type-swap",
        "ranking-board",
        "split-before-after",
        "stacked-hook-box",
        "stat-counter-roll",
    ]
    for slug in widgets:
        doc = data.video_widget(slug)
        assert doc is not None
        assert doc["widget"] == slug
        assert doc["vars"] and doc["html"]

    ws = corekit.workspace(tmp_path / "ws")
    ctx = tools.call(ws, "context", {"include_catalog": True})
    assert ctx["ok"] is True
    assert ctx["video_widgets"] == widgets


def test_compile_and_render_all_four_video_widgets_with_semantic_anchors(tmp_path):
    ws = corekit.workspace(tmp_path / "ws")
    board_id = tools.call(ws, "style", {"action": "new", "name": "Widget Board"})["board"]["id"]
    run_id = "r_0a1b2c3d"
    size_rec = frames.size("1080x1920")

    plan = {
        "version": 1,
        "board": board_id,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["1080x1920"],
        "items": [],
        "edit": {
            "script": (
                "@{intro} First @{r1!} speed then @{r2!} clarity and @{r3!} proof @{/intro} "
                "@{reply} Viewer question @{/reply}"
            ),
            "words": [
                {"word": "First", "start": 0.0, "end": 0.4},
                {"word": "speed", "start": 0.5, "end": 0.9},
                {"word": "then", "start": 1.0, "end": 1.3},
                {"word": "clarity", "start": 1.4, "end": 1.9},
                {"word": "and", "start": 2.0, "end": 2.2},
                {"word": "proof", "start": 2.3, "end": 2.8},
                {"word": "Viewer", "start": 3.0, "end": 3.4},
                {"word": "question", "start": 3.5, "end": 4.0},
            ],
            "beats": [
                {
                    "id": "w_rank",
                    "during_selection": "intro",
                    "widget": "ranking-board",
                    "widget_vars": {
                        "title": "Top 3 Pillars",
                        "preset": "top3",
                        "items": [
                            {"rank": 1, "label": "Speed", "at_moment": "r1"},
                            {"rank": 2, "label": "Clarity", "at_moment": "r2"},
                        ],
                    },
                },
                {
                    "id": "w_comment",
                    "during_selection": "reply",
                    "widget": "comment-sticker",
                    "widget_vars": {
                        "author": "@milica",
                        "comment": "Does this run offline?",
                        "badge": "Reply",
                    },
                },
                {
                    "id": "w_stack",
                    "start": 4.0,
                    "end": 6.0,
                    "widget": "depth-card-stack",
                    "widget_vars": {
                        "title": "Measured Proof",
                        "cards": [
                            {"kicker": "Latency", "headline": "Sub-second snapshots", "stat": "0.8s", "at": 4.2},
                            {"kicker": "Cost", "headline": "Reuse unchanged takes", "stat": "$0", "at": 5.0},
                        ],
                    },
                },
                {
                    "id": "w_emoji",
                    "start": 6.0,
                    "end": 8.0,
                    "widget": "emoji-reveal",
                    "widget_vars": {
                        "title": "Checklist",
                        "items": [
                            {"symbol": "✓", "label": "Anchors", "placeholder": "?", "at": 6.3, "flash": True},
                            {"symbol": "★", "label": "Widgets", "placeholder": "?", "at": 7.0},
                        ],
                    },
                },
            ],
        },
    }

    tl = timeline.compile_timeline(ws, run_id, plan=plan, manifest_rows={}, size_record=size_rec)
    assert tl["needs_html"] is True
    by_id = {b["id"]: b for b in tl["tracks"]["beats"]}
    assert by_id["w_rank"]["widget"] == "ranking-board"
    assert by_id["w_rank"]["widget_vars"]["items"][0]["at"] == 0.5
    assert by_id["w_rank"]["widget_vars"]["items"][1]["at"] == 1.4
    assert by_id["w_comment"]["start"] == 3.0 and by_id["w_comment"]["end"] == 4.0

    html_out = video_engine._build_hyperframes_html(tl)
    for marker in (
        'data-widget="ranking-board"',
        'data-widget="comment-sticker"',
        'data-widget="depth-card-stack"',
        'data-widget="emoji-reveal"',
        'data-reveal-at="0.5000"',
        'data-reveal-at="1.4000"',
        "OpenClipsTimeline.set(row",
        "OpenClipsTimeline.set(card",
        "OpenClipsTimeline.set(sym",
    ):
        assert marker in html_out


def test_video_widget_validation_rejects_unknown_slug_unknown_var_and_bad_enum(tmp_path):
    ws = corekit.workspace(tmp_path / "ws")
    board_id = tools.call(ws, "style", {"action": "new", "name": "Val Board"})["board"]["id"]
    size_rec = frames.size("1080x1920")

    def _compile(beat: dict):
        plan = {
            "version": 1, "board": board_id, "format": "short-edit", "kind": "video",
            "sizes": ["1080x1920"], "items": [], "edit": {"beats": [beat]},
        }
        return timeline.compile_timeline(ws, "r_0a1b2c3d", plan=plan, manifest_rows={}, size_record=size_rec)

    with pytest.raises(Refused) as exc1:
        _compile({"id": "b1", "start": 0, "end": 2, "widget": "nonexistent-widget"})
    assert exc1.value.errors[0]["class"] == "reference"

    with pytest.raises(Refused) as exc2:
        _compile({"id": "b1", "start": 0, "end": 2, "widget": "comment-sticker", "widget_vars": {"author": "A", "comment": "B", "bogus": 1}})
    assert exc2.value.errors[0]["class"] == "shape"

    with pytest.raises(Refused) as exc3:
        _compile({"id": "b1", "start": 0, "end": 2, "widget": "comment-sticker", "widget_vars": {"author": "A"}})
    assert exc3.value.errors[0]["class"] == "shape"

    with pytest.raises(Refused) as exc4:
        _compile({"id": "b1", "start": 0, "end": 2, "widget": "ranking-board", "widget_vars": {"preset": "bad_preset", "items": []}})
    assert exc4.value.errors[0]["class"] == "shape"


def test_multispeaker_roles_joined_box_and_head_tracked_region_track(tmp_path):
    ws = corekit.workspace(tmp_path / "ws")
    board_id = tools.call(ws, "style", {"action": "new", "name": "Podcast Board"})["board"]["id"]
    size_rec = frames.size("1080x1920")

    plan = {
        "version": 1,
        "board": board_id,
        "format": "short-edit",
        "kind": "video",
        "sizes": ["1080x1920"],
        "items": [],
        "edit": {
            "script": "<HOST> Why does *speed* matter? <GUEST> Because retention drops fast.",
            "words": [
                {"word": "Why", "start": 0.0, "end": 0.3},
                {"word": "does", "start": 0.32, "end": 0.6},
                {"word": "speed", "start": 0.62, "end": 1.0},
                {"word": "matter?", "start": 1.02, "end": 1.4},
                {"word": "Because", "start": 1.5, "end": 1.9},
                {"word": "retention", "start": 1.92, "end": 2.4},
                {"word": "drops", "start": 2.42, "end": 2.75},
                {"word": "fast.", "start": 2.78, "end": 3.1},
            ],
            "captions": {
                "roles": {
                    "HOST": {"accent": "#2E7D32", "stress": "joined-box", "align": "left"},
                    "GUEST": {"accent": "#FF6B35", "stress": "chip", "align": "right"},
                },
                "region_fps": 2,
                "region_track": [
                    [0.25, 0.15, 0.30, 0.35],
                    None,  # speaker occluded / cutaway -> MUST hide caption!
                    [0.45, 0.18, 0.30, 0.35],
                ],
            },
        },
    }

    tl = timeline.compile_timeline(ws, "r_0a1b2c3d", plan=plan, manifest_rows={}, size_record=size_rec)
    assert tl["needs_html"] is True
    caps = tl["tracks"]["captions"]
    host_cues = [c for c in caps if c.get("role") == "HOST"]
    guest_cues = [c for c in caps if c.get("role") == "GUEST"]
    assert host_cues and guest_cues
    assert host_cues[0]["stress"] == "joined-box"
    assert host_cues[0]["role_style"]["accent"] == "#2E7D32"
    assert guest_cues[0]["stress"] == "chip"
    assert guest_cues[0]["role_style"]["accent"] == "#FF6B35"
    assert tl["tracks"]["caption_region_track"]["regions"][1] is None

    html_out = video_engine._build_hyperframes_html(tl)
    assert "cap-joined-box" in html_out
    assert "layoutJoinedBox" in html_out
    assert 'data-role="HOST"' in html_out
    assert 'data-role="GUEST"' in html_out
    assert "CAP_REGION_TRACK" in html_out
    assert 'visibility: "hidden"' in html_out


def test_face_track_speaker_regions_preserves_null_for_occluded_frames(tmp_path, monkeypatch):
    vid = tmp_path / "talk.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (200, 200))
    for _ in range(3):
        writer.write(np.zeros((200, 200, 3), dtype=np.uint8))
    writer.release()

    calls = {"n": 0}

    def fake_detect(frame_bgr, *, score_threshold=0.7):
        idx = calls["n"]
        calls["n"] += 1
        if idx == 1:
            return None  # occluded frame must stay None!
        return {"x": 50.0, "y": 40.0, "w": 60.0, "h": 60.0, "eye_y": 60.0, "eye_y_ratio": 0.3, "score": 0.95}

    monkeypatch.setattr(face, "available", lambda: True)
    monkeypatch.setattr(face, "detect_face_box", fake_detect)

    regions = face.track_speaker_regions(vid, fps=10, max_frames=3)
    assert len(regions) == 3
    assert isinstance(regions[0], list) and len(regions[0]) == 4
    assert all(0.0 <= v <= 1.0 for v in regions[0])
    assert regions[1] is None
    assert isinstance(regions[2], list)


def test_check_video_widgets_gate_catches_hex_script_and_machine_fonts(tmp_path):
    assert validate.check_video_widgets(corekit.ROOT) == []

    fake_root = tmp_path / "repo"
    wdir = fake_root / "kit" / "video" / "widgets"
    wdir.mkdir(parents=True)
    (wdir / "bad.yaml").write_text(
        "widget: bad\ntitle: Bad\nwhat: Bad\nwhen: Never\nevidence: Test\nvars:\n  x: {type: string}\n",
        encoding="utf-8",
    )
    (wdir / "bad.html").write_text(
        "<style>.x { color: #ff0000; font-family: Arial; }</style><script>alert(1)</script><div>{{x}}</div>",
        encoding="utf-8",
    )
    fails = validate.check_video_widgets(fake_root)
    joined = "\n".join(fails)
    assert "hardcoded colour" in joined
    assert "<script>" in joined
    assert "machine typeface" in joined
