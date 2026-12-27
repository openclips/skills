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
        "product-stage",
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


def test_product_stage_is_local_with_original_copy_and_no_generated_media(tmp_path, only_keys):
    only_keys({})
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Studio"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "plain"})["board"]["id"]
    words = ["Keep this shape", {"text": "Change the <light>", "at": 4.5}]
    beat = {"id": "demo", "start": 0, "end": 9, "widget": "product-stage",
            "widget_vars": {"label": "A & B", "words": words, "kicker": "One product"}}
    result = tools.call(ws, "plan", {"account": account, "board": board, "action": "route",
                                     "plan": {"faceless": True, "edit": {"beats": [beat]}}})
    assert result["mode"] == "local" and result["plan"]["items"] == []
    checked = tools.call(ws, "plan", result["next"]["args"])
    assert checked["ok"] and checked["estimate"]["to_pay_usd"] == 0
    assert not checked["estimate"]["rows"] and not checked["estimate"]["leaves"]
    tl = timeline.compile_timeline(ws.for_account(account), "r_00000001", plan=result["plan"],
                                   manifest_rows={}, size_record=frames.size("instagram/reel"))
    assert tl["tracks"]["beats"][0]["widget_vars"]["silhouette"] == "can"
    assert tl["tracks"]["beats"][0]["widget_vars"]["words"][0] == {"text": words[0]}
    assert isinstance(words[0], str)
    markup = video_engine._build_hyperframes_html(tl)
    assert 'w-host-product-stage oc-solo' in markup and 'data-reveal-at="4.5000"' in markup
    assert "Change the &lt;light&gt;" in markup and "A &amp; B" in markup
    assert "gsap.timeline(" not in markup
    for bad in ([], [""], ["   "], [None], [{}], [{"text": "Bad time", "at": -1}], "word"):
        beat["widget_vars"]["words"] = bad
        with pytest.raises(Refused):
            timeline._compile_beats({"beats": [beat]})


def test_main_widget_fills_only_frames_free_of_underlying_footage():
    spotlight = {"id": "words", "start": 0, "end": 3, "widget": "kinetic-type-swap",
                 "widget_vars": {"mode": "spotlight", "words": ["Try", "Again"]}}
    compare = {"id": "proof", "start": 3, "end": 5, "widget": "split-before-after",
               "widget_vars": {"before_value": "Before", "after_value": "After"}}
    hook = {"widget": "stacked-hook-box", "start": 0, "end": 2,
            "widget_vars": {"lines": ["One thing"], "size_vmin": 24}}
    scene = {"id": "other", "start": 4, "end": 6, "scene": "scenes/other.html"}
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 5,
          "beats": [spotlight, compare, hook]}
    markup = video_engine._build_hyperframes_html(tl)
    assert "w-host-kinetic-type-swap oc-solo has-overlay" in markup
    assert 'w-host-split-before-after oc-solo"' in markup
    assert "--shb-size:11.00vmin" in markup
    hook["widget_vars"]["lines"] = ["🧯"]
    markup = video_engine._build_hyperframes_html(tl)
    assert "w-host-stacked-hook-box oc-symbol" in markup and "--shb-size:24.00vmin" in markup
    for underlying in ({"presenter": {"source": "host.mp4"}}, {"clips": [{"source": "clip.mp4"}]}):
        markup = video_engine._build_hyperframes_html({**tl, **underlying})
        assert "w-host-kinetic-type-swap oc-solo" not in markup
        assert 'w-host-split-before-after oc-solo' not in markup
        assert "--shb-size:11.00vmin" in markup
    assert not video_engine._stage_widget_classes(compare, [spotlight, compare, scene], bare=True)
    assert not video_engine._stage_widget_classes(spotlight, [spotlight, {**compare, "start": 2}], bare=True)
    assert not video_engine._stage_widget_classes({**spotlight, "placement": "top"}, [], bare=True)


def test_glass_title_preserves_authored_breaks_and_url_on_a_bare_portrait():
    title = {"widget": "glass-title", "start": 2, "end": 5, "widget_vars": {
        "kicker": "The next step", "headline": "Rewrite your\nopening hook",
        "subline": "example.com/MyKit?A=1&B=2", "badge": "<01>",
    }}
    prior = {"widget": "split-before-after", "start": 0, "end": 2,
             "widget_vars": {"before_value": "First", "after_value": "Second"}}
    beats = timeline._compile_beats({"beats": [prior, title]})
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 25}, "duration_s": 5, "beats": beats}
    page = video_engine._build_hyperframes_html(tl)
    assert "w-host-glass-title oc-solo" in page and "w-host-split-before-after oc-solo" in page
    assert '<h2 class="w-gt-headline">Rewrite your\nopening hook</h2>' in page
    assert '<p class="w-gt-subline">example.com/MyKit?A=1&amp;B=2</p>' in page
    assert '<span class=w-gt-badge>&lt;01&gt;</span>' in page
    assert "white-space: pre-line" in page and "text-wrap: balance" in page
    assert '"--gt-phase": 1, duration: span' in page


def test_portrait_counter_uses_board_colours_and_fits_the_safe_area_between_titles():
    intro = {"widget": "glass-title", "start": 0, "end": 3.36,
             "widget_vars": {"headline": "Flat before the race?"}}
    counter = {"widget": "stat-counter-roll", "start": 3.36, "end": 5.6, "widget_vars": {
        "kicker": "Flat tire repair", "value": "2", "unit": "slots", "caption": "Available until noon",
    }}
    close = {**intro, "start": 5.6, "end": 7, "widget_vars": {"headline": "Book a repair"}}
    beats = timeline._compile_beats({"beats": [intro, counter, close]})
    page = video_engine._build_hyperframes_html({
        "canvas": {"width": 1080, "height": 1920, "fps": 25, "safe": [146, 270, 934, 1250]},
        "colours": {"ink": "#231942", "accent": "#be708a", "paper": "#fffbf3"},
        "duration_s": 7, "beats": beats,
    })
    assert 'w-host-stat-counter-roll oc-solo"' in page
    assert page.count('w-host-glass-title oc-solo"') == 2
    assert '<span class="w-scr-value">2</span>' in page and '<span class="w-scr-unit">slots</span>' in page
    assert '<p class="w-scr-caption">Available until noon</p>' in page
    assert "--ink: #231942;" in page and "--accent: #be708a;" in page
    assert ".oc-solo .w-stat-counter-roll" in page and "font-size: max(var(--story-min), .5em)" in page
    assert 'fit(title, .4 * short, 1, left)' in page and 'title.classList.add("is-stacked")' in page


@pytest.mark.parametrize("fields", [
    {"value": "0"},
    {"value": "€1,250.40", "unit": "per month", "delta": "< 5% & rising", "caption": "Rate A & B"},
])
def test_portrait_counter_can_stand_alone_without_a_title_widget(fields):
    counter = {"widget": "stat-counter-roll", "start": 0, "end": 2, "widget_vars": fields}
    page = video_engine._build_hyperframes_html({"duration_s": 2, "beats": [counter]})
    assert 'w-host-stat-counter-roll oc-solo"' in page
    assert f'<span class="w-scr-value">{fields["value"]}</span>' in page
    assert "padding: var(--story-top) var(--story-right) var(--story-bottom) var(--story-left)" in page
    if "delta" in fields:
        assert "&lt; 5% &amp; rising" in page and "Rate A &amp; B" in page
    else:
        assert '<span class="w-scr-unit">' not in page and '<div class="w-scr-delta">' not in page


_ROW_EXAMPLES = {
    "bar-chart-race": {"title": "Minutes per cut", "bars": [
        {"label": "First pass", "value": 18}, {"label": "Trim & check", "value": 9, "at": 1.25},
    ]},
    "ai-chat-exchange": {"title": "Morning repair", "messages": [
        {"role": "user", "text": "Today?"}, {"role": "assistant", "text": "Drop off & collect", "at": 1.25},
    ]},
    "ranking-board": {"title": "Pick a shot", "preset": "podium", "items": [
        {"rank": 1, "label": "Flat tire"}, {"rank": 2, "label": "Pump & lock", "at": 1.25},
    ]},
}


@pytest.mark.parametrize("widget", _ROW_EXAMPLES)
def test_portrait_rows_use_safe_area_without_changing_content_or_reveal_times(widget):
    beats = timeline._compile_beats({"beats": [
        {"widget": widget, "start": 0, "end": 3, "widget_vars": _ROW_EXAMPLES[widget]},
        {"widget": "glass-title", "start": 3, "end": 4, "widget_vars": {"headline": "Next"}},
    ]})
    page = video_engine._build_hyperframes_html({
        "canvas": {"width": 720, "height": 1280, "safe": [97, 180, 623, 833], "min_cap": 34},
        "duration_s": 4, "tracks": {"beats": beats},
    })
    assert f'w-host-{widget} oc-solo"' in page
    assert f'w-row-stage" data-widget="{widget}"' in page
    assert 'data-reveal-at="1.2500"' in page and "&amp;" in page
    assert 'shot.style.setProperty("--story-min", 34 + "px")' in page
    assert "height + gap * (blocks.length - 1) <= bottom - top" in page
    if widget == "bar-chart-race":
        assert 'style="width:50.0%"' in page
    elif widget == "ai-chat-exchange":
        assert "w-ace-msg role-user" in page and "w-ace-msg role-assistant" in page
    else:
        assert "preset-podium" in page and "repeat(3, minmax(0, 1fr))" in page


@pytest.mark.parametrize("widget", ["glass-title", "stat-counter-roll", *_ROW_EXAMPLES])
@pytest.mark.parametrize("change", [
    {"canvas": {"width": 1920, "height": 1080}},
    {"canvas": {"width": 1080, "height": 1080}},
    {"presenter": {"source": "presenter.mp4"}},
    {"clips": [{"source": "footage.mp4"}]},
    {"placement": "top"},
    {"placement": "center"},
    {"placement": "overlay"},
    {"also": {"widget": "stat-counter-roll", "start": 0, "end": 2, "widget_vars": {"value": "4"}}},
    {"also": {"scene": "scenes/scene.html", "start": 0, "end": 2}},
    {"also": {"widget": "kinetic-type-swap", "start": 0, "end": 2,
              "widget_vars": {"mode": "spotlight", "words": ["Start"]}}},
])
def test_overlays_and_nonportrait_widgets_stay_compact(change, widget):
    fields = _ROW_EXAMPLES.get(widget, {"headline": "A small title"} if widget == "glass-title" else {"value": "2"})
    title = {"widget": widget, "start": 1, "end": 4, "widget_vars": fields}
    if "placement" in change:
        title["placement"] = change["placement"]
    beats = [title, change["also"]] if "also" in change else [title]
    tl = {"canvas": {"width": 1080, "height": 1920}, "duration_s": 4, "beats": beats,
          **{k: v for k, v in change.items() if k in ("canvas", "presenter", "clips")}}
    page = video_engine._build_hyperframes_html(tl)
    assert f'w-host-{widget}' in page and f'w-host-{widget} oc-solo' not in page
    if change.get("also", {}).get("widget") == "kinetic-type-swap":
        assert "w-host-kinetic-type-swap oc-solo has-overlay" in page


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


@pytest.mark.parametrize("key", ["start", "start_s", "at", None])
def test_widget_story_keeps_all_seven_and_a_half_seconds(key):
    beats = []
    for at, duration in [(0, 1.97), (1.97, 3.57), (5.54, 1.96)]:
        words = [{"text": "Fine", "at": 0}, {"text": "Medium", "at": 1.19}, {"text": "Coarse", "at": 2.38}]
        beats.append({"widget": "kinetic-type-swap", "duration_s": duration,
                      "vars": {"words": words if at == 1.97 else ["A", "B"]},
                      **({key: at} if key else {})})
    result = timeline._compile_beats({"beats": beats})
    assert [(b["start"], b["end"]) for b in result] == [(0, 1.97), (1.97, 5.54), (5.54, 7.5)]
    assert [w["at"] for w in result[1]["widget_vars"]["words"]] == [1.97, 3.16, 4.35]
    assert beats[1]["vars"]["words"][0]["at"] == 0
    beats[1]["vars"]["words"] = [{"text": "Absolute", "at": 2.15}]
    result = timeline._compile_beats({"beats": beats})
    assert result[1]["widget_vars"]["words"][0]["at"] == 2.15
