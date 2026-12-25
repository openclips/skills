"""Joins of the Kit (`edit.joins`): the plan's entry, its place on the timeline, and the page that draws it."""
import re

import pytest

from adapters import video_engine
from core import data, frames, joins, plans, timeline, tools
from core.answer import Refused
from tests import corekit
from tools import validate

CARRY = {"kind": "carry", "at": 2.0, "from": [20, 70, 60, 10], "to": [10, 20, 80, 45]}


def stage(tmp_path, **edit):
    """An Account, a Board and a film of two scenes with a cut at 2 s."""
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Joins"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "prompts-kit"})["board"]["id"]
    words = lambda text: {"widget": "glass-title", "widget_vars": {"headline": text}}
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "items": [], "sizes": ["instagram/reel"],
            "edit": {"beats": [{"id": "one", "start": 0, "end": 2, **words("Send it once")},
                               {"id": "two", "start": 2, "end": 4, **words("It is everywhere")}], **edit}}
    return ws.for_account(account), account, plan


def test_each_join_of_the_kit_compiles_on_its_defaults_and_centres_on_the_cut():
    assert data.video_joins() == ["aperture", "carry", "page"]
    for kind in data.video_joins():
        entry = {**CARRY, "kind": kind} if kind == "carry" else {"kind": kind, "at": 2.0}
        join, = joins.compile_joins([entry])
        assert join["start"] < 2.0 < join["end"] and join["at"] == 2.0
        assert join["at"] - join["start"] == pytest.approx(join["end"] - join["at"])
        assert join["color"] in joins.COLOURS and set(join["settings"]) == set(data.video_join(kind)["vars"])


@pytest.mark.parametrize("entry,field", [
    ({"kind": "swirl", "at": 2}, "kind"),
    ({"kind": "page"}, "at"),
    ({"kind": "page", "at": 0}, "at"),
    ({"kind": "page", "at": 2, "dir": "sideways"}, "dir"),
    ({"kind": "page", "at": 2, "color": "#ff0000"}, "color"),
    ({"kind": "page", "at": 2, "duration_s": 9}, "duration_s"),
    ({"kind": "page", "at": 2, "speed": 3}, "speed"),
    ({"kind": "carry", "at": 2, "to": [0, 0, 10, 10]}, "from"),
    ({**CARRY, "to": [1, 2, 3]}, "to"),
    ({**CARRY, "to": [1, 2, 3, 4, 5]}, "to"),
])
def test_an_entry_that_does_not_fit_is_refused_by_name(entry, field):
    with pytest.raises(Refused) as refused:
        joins.compile_joins([entry])
    assert refused.value.errors[0]["field"] == f"edit.joins[0].{field}"


def test_joins_that_overlap_are_refused():
    with pytest.raises(Refused):
        joins.compile_joins([{"kind": "page", "at": 2.0}, {"kind": "page", "at": 2.5}])
    assert len(joins.compile_joins([{"kind": "page", "at": 3.0}, {"kind": "page", "at": 2.0}])) == 2


def test_a_join_lands_on_a_spoken_moment():
    join, = joins.compile_joins([{"kind": "page", "at_moment": "turn"}], resolved_anchors={"moments": {"turn": 3.2}})
    assert join["at"] == 3.2
    with pytest.raises(Refused):
        joins.compile_joins([{"kind": "page", "at_moment": "gone"}], resolved_anchors={"moments": {"turn": 3.2}})


def test_plan_check_refuses_a_bad_join_and_keeps_chapters_apart(tmp_path):
    ws, account, plan = stage(tmp_path, joins=[{"kind": "swirl", "at": 2}])
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    assert not checked["ok"] and any(e["field"] == "edit.joins[0].kind" for e in checked["errors"])
    assert plans._edit_joins({"edit": {"joins": [CARRY], "chapters": [{"id": "a"}]}})[0]["field"] == "edit.joins"
    assert not plans._edit_joins({"edit": {"chapters": [{"id": "a", "joins": [CARRY]}]}})
    assert not plans._edit_joins({"edit": {"joins": [{"kind": "page", "at_moment": "turn"}, {"kind": "page", "at_moment": "end"}]}})
    # A moment has no second yet, and so it cannot overlap a join that has one.
    assert not plans._edit_joins({"edit": {"joins": [{"kind": "page", "at": 3.6}, {"kind": "page", "at_moment": "turn"}, {"kind": "page", "at": 60}]}})


def test_plan_check_refuses_a_join_on_a_moment_that_the_script_never_marks(tmp_path):
    ws, account, plan = stage(tmp_path, joins=[{"kind": "page", "at_moment": "gone"}], script="Send it once. @{turn} It is everywhere. @{/turn}")
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    assert not checked["ok"] and any(e["field"].startswith("edit.joins[0]") and "gone" in str(e) for e in checked["errors"])


def test_the_script_of_the_joins_leaves_a_scene_with_its_own_class_alone():
    """`join` is a word that a customer's scene may use for a class of its own."""
    assert '".oc-join"' in video_engine._JOIN_SCRIPT and ".join " not in video_engine._JOIN_CSS + video_engine._JOIN_SCRIPT


def compiled(tmp_path, *entries):
    ws, account, plan = stage(tmp_path, joins=list(entries))
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    assert checked["ok"], checked["errors"]
    return timeline.compile_timeline(ws, checked["run"]["id"], plan=plan, manifest_rows={}, size_record=frames.size("1080x1920"))


def test_the_timeline_holds_the_join_and_says_when_it_covers_no_cut(tmp_path):
    film = compiled(tmp_path, CARRY)
    assert film["tracks"]["joins"][0]["kind"] == "carry" and film["needs_html"]
    assert not [w for w in film["diagnostics"]["shape_hold_warnings"] if "covers no cut" in str(w)]
    assert 2.0 in film["diagnostics"]["cut_times"]      # the join is no cut of its own
    assert not {round(1.6, 3), round(2.4, 3)} & set(film["diagnostics"]["cut_times"])
    lost = compiled(tmp_path / "b", {**CARRY, "at": 1.2})
    assert any("covers no cut" in str(w) and "2.00 s" in str(w) for w in lost["diagnostics"]["shape_hold_warnings"])


def test_a_film_without_joins_keeps_its_page_and_its_digest(tmp_path):
    film = compiled(tmp_path)
    assert "joins" not in film["tracks"]
    assert video_engine._render_joins(film) == ("", "")


def test_a_join_moves_with_a_tighter_voice():
    moved = joins.moved(joins.compile_joins([CARRY, {"kind": "page", "at": 5}]), lambda t: t - .5)
    assert [(j["at"], j["start"], j["end"]) for j in moved] == [(1.5, 1.1, 1.9), (4.5, 4.15, 4.85)]
    assert len(joins.moved(joins.compile_joins([CARRY, {"kind": "page", "at": 5}]), lambda t: min(t, 2.1))) == 1


def test_the_page_draws_every_setting_and_escapes_words():
    film = {"canvas": {"width": 1080, "height": 1920, "fps": 25}, "tracks": {"joins": [
        *joins.compile_joins([CARRY, {"kind": "page", "at": 5, "dir": "up", "color": "accent"}])]}}
    markup, css = video_engine._render_joins(film)
    assert markup.count('class="oc-join"') == 2 and 'data-dir="up"' in markup and 'data-lid="0.0400"' in markup
    assert "--from-0:20;--from-1:70;--from-2:60;--from-3:10;--to-0:10" in markup and "--c:var(--accent)" in markup
    assert "<style" not in markup and ".j-carry" in css and ".j-page" in css
    film["tracks"]["joins"][1]["settings"]["dir"] = '"><script>'
    assert "<script>" not in video_engine._render_joins(film)[0]


def test_scenes_that_are_drawn_apart_still_send_the_joins_to_the_page_engine():
    film = {"needs_html": True, "tracks": {"beats": [{"id": "a", "scene": "a.html"}], "joins": joins.compile_joins([CARRY])}}
    assert video_engine._without_scenes(film)["needs_html"]


def test_validate_holds_a_new_join_to_the_rules(tmp_path):
    folder = tmp_path / "kit" / "video" / "joins"
    folder.mkdir(parents=True)
    assert validate.check_video_joins(tmp_path) == []
    (folder / "bad.yaml").write_text("join: bad\ntitle: Bad\nwhat: x\nwhen: x\nevidence: x\ncolor: ink\nsound: nothing\nvars: {a: {type: number}}\n")
    (folder / "bad.html").write_text("<style>.j-bad { background: #ff0000; opacity: var(--in); }</style><div class='j-bad'></div>")
    said = " ".join(validate.check_video_joins(tmp_path))
    assert "hardcoded colour" in said and "no file in kit/sounds/" in said and "var(--out)" in said


def test_joins_reach_an_agent_through_context(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    listed = tools.call(ws, "context", {"include_catalog": True})["video_joins"]
    assert [j["join"] for j in listed] == data.video_joins()
    assert all(re.search(r"[a-z]", j["when"]) and j["sound"] in data.sounds() for j in listed)


@pytest.mark.parametrize("kind", data.video_joins())
def test_every_rule_of_a_join_finds_the_element_that_the_page_draws(kind):
    """A rule that asks for a class or a `data-` value that no element has leaves the join standing still."""
    record = data.video_join(kind)["vars"]
    choices = [(key, word) for key, spec in record.items() for word in spec.get("enum") or ()] or [(None, None)]
    drawn = set()
    for key, word in choices:
        entry = {**CARRY, "kind": kind} if kind == "carry" else {"kind": kind, "at": 2.0}
        film = {"canvas": {"width": 1080, "height": 1920, "fps": 25},
                "tracks": {"joins": joins.compile_joins([{**entry, **({key: word} if key else {})}])}}
        markup, css = video_engine._render_joins(film)
        drawn |= {f".{name}" for names in re.findall(r'class="([^"]+)"', markup) for name in names.split()}
        drawn |= {f'[{name}="{value}"]' for name, value in re.findall(r'(data-[a-z-]+)="([^"]*)"', markup)}
    asked = {part for rule in re.findall(r"([^{}]+)\{", re.sub(r"/\*.*?\*/", "", css, flags=re.S))
             for part in re.findall(r'\.[a-z][\w-]*|\[data-[^\]]+\]', rule)}
    assert asked and asked <= drawn, asked - drawn


@pytest.mark.parametrize("entry", [
    {"kind": "page", "at": 2, "at_moment": "turn"},
    {"kind": "page", "at_moment": True},
    {"kind": "page", "at_moment": "  "},
    {"kind": "page", "at": 2, "at_moment": ""},
])
def test_a_join_has_one_time_and_a_moment_has_a_name(entry):
    with pytest.raises(Refused) as refused:
        joins.compile_joins([entry], resolved_anchors={"moments": {"turn": 3.2}})
    assert refused.value.errors[0]["field"] == "edit.joins[0].at_moment"
    assert plans._edit_joins({"edit": {"joins": [entry]}})[0]["field"] == "edit.joins[0].at_moment"


def test_chapters_that_are_no_list_are_a_fault_and_no_crash(tmp_path):
    ws, account, plan = stage(tmp_path, chapters=2)
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    assert not checked["ok"] and any(e["field"] == "edit.chapters" for e in checked["errors"])


def test_what_is_said_about_a_join_follows_a_tighter_cut(tmp_path):
    film = compiled(tmp_path, {**CARRY, "at": 1.2})
    cut = timeline.remap_timeline_by_cuts(film, [{"at": 0.0, "src_in": 0.5, "src_out": 4.0}], original_s=4.0)
    said = [w for w in cut["diagnostics"]["shape_hold_warnings"] if "covers no cut" in str(w)]
    assert len(said) == 1 and "at 0.70 s" in said[0]


@pytest.mark.parametrize("text", ["join: [unclosed\n", "- a\n- b\n"])
def test_validate_reports_a_record_that_is_no_record(tmp_path, text):
    folder = tmp_path / "kit" / "video" / "joins"
    folder.mkdir(parents=True)
    (folder / "bad.yaml").write_text(text)
    (folder / "bad.html").write_text("<div class='j-bad'></div>")
    assert any("bad.yaml" in said for said in validate.check_video_joins(tmp_path))
