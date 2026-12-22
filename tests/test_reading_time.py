"""`taste_read_time`: whether a viewer has the time to read, and the stretches where a film sags."""
import numpy as np
import pytest

from adapters import video_engine
from core import files, plans, seam_gate, tools, video_verify
from tests import corekit
from tests.test_v2_phase2_e2e import _install_fake_video_engine

LONG = "Every order from every shop lands in one calm list that your whole team can see"   # 79 characters


def said(doc, ws=None):
    return [i for i in seam_gate.lint_timeline_seams(doc, ws=ws)["issues"] if i["code"] == "taste_read_time"]


def beat(end, start=0.0, **fields):
    return {"id": "one", "start": start, "end": end, **fields}


def test_a_beat_that_leaves_too_early_is_told_how_long_to_stay_and_how_much_fits():
    issue, = said({"beats": [beat(2.0, headline=LONG)]})
    assert issue["severity"] == "warning" and issue["scene_id"] == "one"
    assert issue["chars"] == 79 and issue["need_s"] == pytest.approx(0.3 + 79 / 20, abs=0.02)
    assert "Show it for 4.2 s" in issue["fix"] and "about 34 characters" in issue["fix"]
    assert not said({"beats": [beat(4.3, headline=LONG)]})
    assert not said({"beats": [beat(2.0, headline=LONG[:34])]})     # the advice itself passes
    assert seam_gate.lint_timeline_seams({"beats": [beat(2.0, headline=LONG)]})["ok"]   # it never fails a plan


def test_a_word_or_a_price_is_seen_at_a_glance():
    assert not said({"beats": [beat(0.2, headline="€ 24.90")]})


def test_a_late_row_needs_its_own_time():
    rows = [{"label": "Orders in one list", "at": 0.1}, {"label": "Stock that is always right", "at": 3.4}]
    late = {"widget": "board", "widget_vars": {"items": rows}}
    assert said({"beats": [beat(4.0, **late)]})
    rows[1]["at"] = 1.2
    assert not said({"beats": [beat(4.0, **late)]})


def test_settings_of_a_widget_are_not_words():
    settings = {"mode": "spotlight-" * 9, "preset": "x" * 90, "words": [{"text": "Ship it", "highlight": True}]}
    assert not said({"beats": [beat(1.0, widget="words", vars=settings)]})


def test_words_that_simply_stay_were_read_in_the_beat_before():
    first, second = beat(4.5, headline=LONG), beat(6.0, start=4.5, headline=LONG, body="Try it free")
    assert not said({"beats": [first, {**second, "id": "two"}]})
    assert said({"beats": [first, {**second, "id": "two", "start": 5.0, "end": 6.5}]})   # they left and came back


@pytest.mark.parametrize("text,wide", [("すべての注文がひとつの画面に並びます", True), ("All of your orders", False)])
def test_one_wide_character_takes_the_time_of_two_or_three_letters(text, wide):
    assert bool(said({"beats": [beat(1.4, headline=text)]})) is wide


def test_a_scene_file_is_read_and_a_product_screen_is_only_looked_at():
    page = "<style>#root{{background:#fff}}</style><div id='root' {}><p>{}</p><p aria-hidden='true'>{}</p></div>"
    assert said({"beats": [beat(2.0, html=page.format("", LONG, ""))]})
    assert not said({"beats": [beat(2.0, html=page.format("", "Hello there", LONG))]})
    assert not said({"beats": [beat(2.0, html=page.format("data-ui-mockup", LONG, ""))]})
    chart = "<svg><text>" + LONG + "</text></svg>"
    assert not said({"beats": [beat(2.0, html=f"<div id='root'>{chart}</div>")]})


def test_a_crowded_scene_is_warned_about_once():
    lines = "".join(f"<p class='l{n}'>{LONG}</p>" for n in range(7))
    codes = [i["code"] for i in seam_gate.lint_timeline_seams({"beats": [beat(2.0, html=f"<div id='root'>{lines}</div>")]})["issues"]]
    assert "taste_text_count" in codes and "taste_read_time" not in codes


def test_the_end_card_counts_every_line():
    card = {"enabled": True, "start": 10.0, "duration_s": 2.5, "headline": "Book a demo today", "cta": "example.com/demo",
            "bullets": ["Free setup for your team", "Training is included", "Works without internet"], "url": "example.com"}
    issue, = said({"tracks": {"beats": [], "end_card": card}})
    assert issue["scene_id"] == "end_card" and issue["at_s"] == 10.0
    assert not said({"tracks": {"beats": [], "end_card": {**card, "duration_s": 6.0}}})
    assert not said({"tracks": {"beats": [], "end_card": {**card, "enabled": False}}})


def test_captions_are_timed_only_in_a_film_with_no_voice():
    captions = [{"text": "Handmade in a small workshop by the sea", "start": n, "end": n + 1.0} for n in range(3)]
    issue, = said({"tracks": {"captions": captions, "audio": {"voice_file": None}}})
    assert "2 more" in issue["message"]
    assert not said({"tracks": {"captions": captions, "audio": {"voice_file": "raw/voice.wav"}}})
    spoken = [{**c, "words": [{"word": "Handmade", "start": c["start"], "end": c["start"] + .4}]} for c in captions]
    assert not said({"tracks": {"captions": spoken, "audio": {}}})


def test_captions_by_hand_follow_a_voice_that_is_not_made_yet(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Reading"})["account"]
    captions = [{"text": "Handmade in a small workshop by the sea", "start": n, "end": n + 1.0} for n in range(3)]
    plan = {"kind": "video", "items": [], "edit": {"beats": [], "captions": captions}}
    codes = lambda p: [w["code"] for w in plans._seam_gate_warnings(ws.for_account(account), p)]
    assert "taste_read_time" in codes(plan)
    assert "taste_read_time" not in codes({**plan, "items": [{"id": "vo", "job": "voice"}]})


def test_plan_check_says_it_before_anything_is_spent(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Reading"})["account"]
    plan = {"kind": "video", "edit": {"beats": [beat(2.0, headline=LONG)]}}
    assert "taste_read_time" in [w["code"] for w in plans._seam_gate_warnings(ws.for_account(account), plan)]


# --- where a film sags --------------------------------------------------------------------------------

def film(fps, *parts):
    """Grey frames whose pattern slides by `speed` pixels a second, for each `(seconds, speed)`."""
    ground = np.tile(np.r_[np.linspace(20, 230, 36), np.linspace(230, 20, 36)], 2).astype(np.uint8)
    at = 0.0
    for seconds, speed in parts:
        for _ in range(round(seconds * fps)):
            at += speed / fps
            yield np.tile(ground[round(at) % 72:][:72], (128, 1))


@pytest.mark.parametrize("fps", [24, 30])
def test_a_stretch_that_moves_far_less_than_the_film_is_named(fps):
    found = [e for e in video_engine.scan_frames(film(fps, (5, 60), (5, 4), (5, 60)), fps).get("motion_review", [])
             if e["kind"] == "slack"]
    assert len(found) == 1 and found[0]["share"] < .3
    assert 4.5 <= found[0]["start_s"] <= 6.0 and 9.0 <= found[0]["end_s"] <= 10.5


def test_a_steady_film_a_calm_film_and_a_short_pause_do_not_sag():
    for parts in ([(15, 60)], [(15, 3)], [(6, 60), (2, 4), (6, 60)], [(3, 60), (4, 4)]):
        events = video_engine.scan_frames(film(30, *parts), 30).get("motion_review", [])
        assert not [e for e in events if e["kind"] == "slack"], parts


def test_a_full_stop_is_a_hold_and_is_said_once():
    events = video_engine.scan_frames(film(30, (5, 60), (5, 0), (5, 60)), 30)["motion_review"]
    assert [e["kind"] for e in events] == ["hold"]


def test_a_sagging_stretch_is_shown_to_a_person_and_never_fails_the_render(tmp_path, monkeypatch):
    slack = {"kind": "slack", "start_s": 4.0, "end_s": 8.0, "duration_s": 4.0, "share": 0.12}
    _install_fake_video_engine(monkeypatch, measured_overrides={"duration_s": 10, "motion_review": [slack]})
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Sag"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "prompts-kit"})["board"]["id"]
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "items": [], "sizes": ["instagram/reel"],
        "edit": {"beats": [{"widget": "glass-title", "start": 0, "end": 10, "widget_vars": {"headline": "Check the cut"}}]},
    }})
    result = tools.call(ws, "render", {"account": account, "run": checked["run"]["id"], "action": "both"})
    assert result["status"] == "ready", result
    note, = [item for item in result["look"] if item.get("kind") == "slack"]
    assert "Little moves from 4.00 to 8.00 s" in note["what"] and "12%" in note["what"]
    assert files.report(ws.for_account(account), checked["run"]["id"])


def test_rows_timed_from_the_start_of_a_later_beat_are_read_at_that_time():
    rows = [{"label": "Orders in one list", "at": 0}, {"label": "Stock that is always right", "at": 3.6}]
    late = {"widget": "board", "widget_vars": {"items": rows}}
    assert said({"beats": [beat(14.0, start=10.0, **late)]})             # the second row has 0.4 s left
    assert not said({"beats": [beat(14.0, start=10.0, widget="board", widget_vars={"items": [rows[0], {**rows[1], "at": 1.2}]})]})


def test_one_button_does_not_excuse_a_paragraph():
    assert said({"beats": [beat(2.0, html=f"<div id='root'><p>{LONG}</p><button>Start</button></div>")]})


def test_the_words_of_a_chapter_are_timed_like_any_other(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Reading"})["account"]
    chapters = [{"id": "a", "beats": [beat(6.0, headline=LONG)]}, {"id": "b", "beats": [beat(2.0, headline=LONG)]}]
    found = [w for w in plans._seam_gate_warnings(ws.for_account(account), {"kind": "video", "edit": {"chapters": chapters}})
             if w["code"] == "taste_read_time"]
    assert len(found) == 1 and "`b`" in found[0]["message"]
    made = {"chapters": [{**ch, "start_s": 0.0, "duration_s": 6.0, "timeline": {"tracks": {"beats": ch["beats"]}}} for ch in chapters]}
    told = [w for w in video_verify.episode_verify_context(made)[1] if "taste_read_time" in w]
    assert len(told) == 1 and "`b`" in told[0]
