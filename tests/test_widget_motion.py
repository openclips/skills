"""Composition-only handoffs must preserve the compiled edit and each authored cue."""
import json
from copy import deepcopy

import pytest

from adapters import video_engine
from core import data, timeline


def title(start, end):
    return {"widget": "glass-title", "widget_vars": {"headline": "Keep this\nline"},
            "start": start, "end": end}


def page(beats, **extra):
    return video_engine._build_hyperframes_html({
        "canvas": {"width": 1080, "height": 1920}, "duration_s": 12, "beats": beats, **extra,
    })


def test_widget_sequence_is_local_to_each_contiguous_group_without_reordering():
    end = {"widget": "stat-counter-roll", "widget_vars": {
        "value": "€1,250.40", "unit": "per month", "caption": "shop.test/Offer?A=1&B=2",
    }, "start": 9.25, "end": 10}
    beats = [end, title(2, 3), title(7, 9.25), title(3, 4), title(5, 6)]
    snapshot = deepcopy(beats)
    html = page(beats)
    assert beats == snapshot
    assert html.count('data-sequence="2.0000 4.0000"') == 2
    assert html.count('data-sequence="7.0000 10.0000"') == 2
    assert 'data-t0="5.0000" data-t1="6.0000">' in html
    assert '<span class="w-scr-value">€1,250.40</span>' in html
    assert '<span class="w-scr-unit">per month</span>' in html
    assert '<p class="w-scr-caption">shop.test/Offer?A=1&amp;B=2</p>' in html
    assert 'data-t0="9.2500" data-t1="10.0000"' in html


def test_widget_sequence_preserves_row_and_phrase_reveal_clocks():
    cases = [
        ("bar-chart-race", {"bars": [{"value": 6, "label": "Cut", "at": 1.5}]}),
        ("ai-chat-exchange", {"messages": [{"role": "user", "text": "How?", "at": 3.75}]}),
        ("ranking-board", {"items": [{"label": "A & B", "at": 5.25}]}),
        ("kinetic-type-swap", {"mode": "spotlight", "words": [
            {"text": "One cut", "at": 7}, {"text": "Two cuts", "at": 7.8},
        ]}),
    ]
    beats = timeline._compile_beats({"beats": [
        {"id": f"shot{i}", "widget": name, "widget_vars": content, "start": 1 + i * 2, "end": 3 + i * 2}
        for i, (name, content) in enumerate(cases)
    ]})
    before = deepcopy(beats)
    html = page(beats)
    assert beats == before
    assert html.count('data-sequence="1.0000 9.0000"') == 4
    assert "A &amp; B" in html
    for at in (1.5, 3.75, 5.25, 7, 7.8):
        assert f'data-reveal-at="{at:.4f}"' in html
    assert 'duration: end - start, ease: "none"' in html
    assert "requestAnimationFrame(" not in html


@pytest.mark.parametrize("change", [
    {"canvas": {"width": 1080, "height": 1080}}, {"canvas": {"width": 1920, "height": 1080}},
    {"clips": [{"source": "a.mp4"}]}, {"presenter": {"source": "p.mp4"}},
])
def test_widget_sequence_only_joins_unobstructed_portrait_shots(change):
    assert "data-sequence" not in page([title(0, 1), title(1, 2)], **change)


@pytest.mark.parametrize("other", [
    [], [title(1.001, 3)], [title(.9, 2)], [{**title(1, 2), "placement": "overlay"}],
    [{**title(1, 2), "z_layer": "over"}],
    [title(1, 2), {"scene": "page.html", "start": 1, "end": 2}],
    [{"widget": "kinetic-type-swap", "widget_vars": {"words": ["One", "Two"]}, "start": 1, "end": 3}],
    [{"widget": "kinetic-type-swap", "widget_vars": {"mode": "spotlight", "words": ["One"]},
      "start": 1, "end": 3},
     {"widget": "stacked-hook-box", "widget_vars": {"lines": ["Title"]}, "start": 2, "end": 3}],
])
def test_singletons_gaps_and_overlays_keep_original_motion(other):
    html = page([title(0, 1), *other])
    assert 'data-sequence="' not in html and ".oc-field" not in html


@pytest.mark.parametrize(("layer", "position"), [("front", "over-presenter"), ("behind", "pos-behind-subject")])
def test_layered_beat_splits_two_moving_fields_and_keeps_its_own_background(layer, position):
    shots = [{**title(i, i + 1), "id": f"shot{i}"} for i in range(5)]
    shots[2]["z_layer"] = layer
    beats = timeline._compile_beats({"beats": shots})
    html = page(beats)
    assert html.count('data-sequence="0.0000 2.0000"') == 2
    assert html.count('data-sequence="3.0000 5.0000"') == 2
    middle = html.split('<section id="shot2"', 1)[1].split(">", 1)[0]
    assert position in middle and "data-sequence" not in middle
    assert '.beat[data-sequence] > [data-widget] { background: transparent; }' in html
    assert 'field.className = "oc-field"' in html


@pytest.mark.parametrize("after", [[], [title(3.1, 4)]])
def test_isolated_spotlight_honours_tighter_reel_margins_without_enabling_handoffs(after):
    beat = {"widget": "kinetic-type-swap", "start": 1, "end": 3,
            "widget_vars": {"mode": "spotlight", "words": ["Flat before\nthe race?"]}}
    canvas = {"width": 1080, "height": 1920, "safe": [146, 270, 925, 1250]}
    markup = page([beat, *after], canvas=canvas)
    assert 'data-sequence="' not in markup and ".oc-field" not in markup
    assert '.oc-solo:not(.has-overlay):not([data-sequence]) > .w-kinetic-type-swap.is-spotlight' in markup
    assert "padding-left: max(10%, 146px); padding-right: max(10%, 155px)" in markup
    assert "padding-left: max(10%," not in page([beat], canvas={**canvas, "safe": [80, 270, 1010, 1250]})


def test_installed_demo_keeps_the_draft_and_result_on_one_timed_portrait_stage():
    demo = json.loads((data.packs_dir() / "demos/first-video.json").read_text(encoding="utf-8"))
    plan = demo["plan"]
    beats = timeline._compile_beats(plan["edit"])
    original = deepcopy(beats)
    html = page(beats, duration_s=9)
    assert beats == original and not plan["items"]
    assert [(b["start"], b["end"]) for b in beats] == [(0, 2.4), (2.4, 6.5), (6.5, 9)]
    assert html.count('data-sequence="0.0000 9.0000"') == 3
    assert 'data-reveal-at="2.9500"' in html
    comparison = beats[1]["widget_vars"]
    assert comparison["before_value"] == beats[0]["widget_vars"]["words"][0]["text"]
    result, method = comparison["after_value"].splitlines()
    assert result and method and f'<div class="w-sba-val">{result}\n{method}</div>' in html
    assert 'class="w-gt-subline">github.com/openclips/skills</p>' in html


def test_linked_comparison_preserves_the_literal_amount_and_only_hands_off_at_a_real_join():
    proof = {"widget": "split-before-after", "start": 3, "end": 5, "widget_vars": {
        "before_value": "€1,250.40", "after_value": "€895.60", "verdict_badge": "Lift & compare",
    }}
    intro = title(1, 3)
    html = page([intro, proof])
    assert html.count('data-sequence="1.0000 5.0000"') == 2
    assert 'data-reveal-at="3.5500"' in html
    assert '<div class="w-sba-val">€895.60</div>' in html and "Lift &amp; compare" in html
    assert 'tl.set(panels[1], { opacity: 1 }, mark)' in html
    for control in (
        page([proof]), page([title(1, 2.9), proof]),
        page([intro, {**proof, "placement": "overlay"}]),
        page([intro, proof], clips=[{"source": "camera.mp4"}]),
        page([intro, proof], canvas={"width": 1920, "height": 1080}),
    ):
        assert 'data-sequence="' not in control and ".oc-field" not in control
