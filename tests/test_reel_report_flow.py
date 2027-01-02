"""The second half of what the test of three reels found: the way to the first price, the pace of a
**Reference**, takes that share no room, and what `plan route` compares."""
from __future__ import annotations

import json

import corekit
import pytest

from core import catalog, files, plans, tools

RUBBER = {"seconds": 5, "seen": "The runner's shoe lands on the rubber floor."}


class Desk:
    def __init__(self, folder, **account):
        self.top = corekit.stage(folder)
        self.account = self.call("account", action="create", name="Flow", language="en", **account)["account"]
        self.ws = self.top.for_account(self.account)

    def call(self, tool, /, **args):
        return tools.call(self.top, tool, args)

    def draft_board(self, approve=False):
        board = self.call("style", action="new", account=self.account, name="Reference study")["board"]["id"]
        out = self.call("style", action="learn", account=self.account, board=board, approve_style=approve, style_parts={
            "drawn": "Real handheld phone footage of a person at home.", "colours": "Warm skin, soft green wall.",
            "finish": "Sharp and clean.", "avoid": "Studio light."}, look_patch={"ink": "#101010", "paper": "#f5f5f5", "accent": "#d04a3a"})
        assert out["ok"], out["errors"]
        return board, out

    def film(self, board, items=None, **edit):
        return {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["720x1280"], "edit": edit,
                "items": items or [{"id": "clip", "job": "video", "seconds": 5, "shape": "9:16", "resolution": "720p", "shots": [RUBBER]}]}


def test_the_style_waits_on_its_page_at_once(tmp_path):
    desk = Desk(tmp_path / "ws")
    board, out = desk.draft_board()
    assert out["next"]["who"] == "person" and out["next"]["tool"] == "style" and out["next"]["args"]["action"] == "decide"
    assert out["page"] in out["files"] and "it waits for the person" in out["did"]
    said = desk.call("style", **{**out["next"]["args"], "decision": "approve", "seen": out["style_seen"], "said": "Yes, I like it."})
    assert said["ok"], said["errors"]                       # with no `style show` in between
    assert desk.draft_board(approve=True)[1]["next"]["args"]["action"] == "show"


def test_a_preview_shows_the_price_beside_a_style_that_waits(tmp_path):
    desk = Desk(tmp_path / "ws")
    board, _ = desk.draft_board()
    seen = desk.call("plan", action="check", account=desk.account, dry_run=True, plan=desk.film(board))
    assert seen["ok"], seen["errors"]
    assert seen["estimate"]["total_usd"] > 0 and any("No person has approved the style" in str(said) for said in seen["warnings"])
    assert seen["next"]["tool"] == "style" and not files.run_ids(desk.ws)
    real = desk.call("plan", action="check", account=desk.account, plan=desk.film(board))
    assert not real["ok"] and "a person approved" in real["errors"][0]["rule"] and not files.run_ids(desk.ws)


def test_a_fault_of_the_plan_and_a_waiting_style_are_said_together(tmp_path):
    desk = Desk(tmp_path / "ws")
    board, _ = desk.draft_board()
    plan = desk.film(board)
    plan["items"][0].update(says="Hello.", audio_mode="native")
    rules = [error["rule"] for error in desk.call("plan", action="check", account=desk.account, plan=plan)["errors"]]
    assert len(rules) == 2 and any("audio_mode" in rule for rule in rules) and any("a person approved" in rule for rule in rules)


def test_the_word_limits_are_said_before_they_are_broken(tmp_path, only_keys):
    only_keys({"OPENCLIPS_API_KEY": "oc-inert"})
    desk = Desk(tmp_path / "ws")
    board = desk.call("style", action="fork", account=desk.account, pack="plain")["board"]["id"]
    out = desk.call("style", action="learn", account=desk.account, board=board, words="Handheld and warm.")
    assert out["host_native"]["most_words"] == {"drawn": 80, "colours": 30, "finish": 80, "avoid": 25}


# --- the pace of the Reference -------------------------------------------------------------------

def _pace(tmp_path, monkeypatch, visuals, clips, rate=40):
    ws = corekit.stage(tmp_path / "ws")
    monkeypatch.setattr(catalog, "measured_reference", lambda *_: {"blueprint": {"cuts_per_min": rate}} if rate else None)
    items = [(n, {"job": "video", **clip}) for n, clip in enumerate(clips)]
    return plans._reference_pace_warnings(ws, {"kind": "video", "edit": {"visuals": visuals}}, {"id": "b_1"}, items)


TAKES = [{"id": "one", "seconds": 16, "shots": [RUBBER] * 5}, {"id": "two", "seconds": 16, "shots": [RUBBER] * 6}]


def test_a_plan_much_slower_than_its_reference_is_named_before_money(tmp_path, monkeypatch):
    (said,) = _pace(tmp_path / "a", monkeypatch, [{"item": "one"}, {"item": "two"}], TAKES)
    assert (said["shots"], said["reference_shots"]) == (11, 22) and "Do not buy one clip for each cut" in said["message"]
    assert _pace(tmp_path / "b", monkeypatch, [], TAKES)[0]["shots"] == 11
    cut = [{"item": "one", "in_s": n * 1.6, "duration_s": 1.6} for n in range(10)] + [{"item": "two", "in_s": n * 1.6, "duration_s": 1.6} for n in range(10)]
    assert not _pace(tmp_path / "c", monkeypatch, cut, TAKES)       # jump cuts in the same two takes cost nothing
    assert not _pace(tmp_path / "d", monkeypatch, [], TAKES, rate=None)
    timed = [{"item": "one", "start": 0, "end": 16}, {"item": "two", "start": 16, "end": 32}]
    assert _pace(tmp_path / "e", monkeypatch, timed, TAKES)[0]["shots"] == 11           # the same two takes, with their times written out
    trims = [{"item": "one", "in_s": n * 2.0, "out_s": n * 2.0 + 2.0} for n in range(6)]
    assert not _pace(tmp_path / "f", monkeypatch, trims, TAKES, rate=30)                 # 6 cuts in 12 s, not in 96
    assert not _pace(tmp_path / "g", monkeypatch, [{"item": "one", "start": "soon", "end": 4}], TAKES)
    monkeypatch.setattr(catalog, "measured_reference", lambda *_: {"blueprint": None})
    assert not plans._reference_pace_warnings(corekit.stage(tmp_path / "h"), {"kind": "video", "edit": {}}, {"id": "b_1"}, [])


# --- takes in one room ---------------------------------------------------------------------------

@pytest.mark.parametrize("more, loose", [
    ([{}, {}], True), ([{"frame": "still"}, {"frame": "still"}], False), ([{"frame": "still"}, {"frame": "other"}], True),
    ([{"assets": ["room"]}, {"assets": ["room", "host"]}], False), ([{"assets": ["host"]}, {"assets": ["host"]}], True),
    ([{"assets": ["environment:42"]}, {"assets": ["environment:42"]}], False), ([{"assets": ["element:194"]}, {"assets": ["element:194"]}], True),
    ([{}, {"to_camera": False}], False), ([{}], False),
])
def test_two_spoken_takes_with_no_shared_room_are_named(tmp_path, monkeypatch, more, loose):
    monkeypatch.setattr(files, "asset", lambda ws, board, name: {"room": {"kind": "place"}, "host": {"kind": "character"}}[name])
    items = [(n, {"id": f"take{n}", "job": "video", "says": "Hello.", **one}) for n, one in enumerate(more)]
    found = plans._loose_takes_warnings(corekit.stage(tmp_path / "ws"), {"kind": "video"}, {"id": "b_1"}, items)
    assert bool(found) is loose


# --- what a route compares, and a warning that says the right length -----------------------------

def test_a_route_prices_footage_beside_the_presenters(tmp_path, only_keys):
    only_keys({"OPENCLIPS_API_KEY": "oc-inert"})
    for mode, first in (("footage_only", "footage"), ("virtual_figure", "performance")):
        desk = Desk(tmp_path / mode, presenter_mode=mode)
        out = desk.call("plan", action="route", account=desk.account, plan={"seconds": 30})
        modes = [option["mode"] for option in out["options"]]
        assert out["ok"] and modes[0] == first and set(modes) == {"footage", "performance", "precise", "economy"}
        footage = desk.call("plan", action="route", account=desk.account, plan={"seconds": 30, "mode": "footage"})
        assert footage["needs"] == ["items"] and [option["mode"] for option in footage["options"]] == ["footage"], json.dumps(footage)[:300]
        assert footage["next"]["args"]["action"] == "check" and footage["next"]["args"]["dry_run"] is True
        short = desk.call("plan", action="route", account=desk.account, plan={"seconds": 2, "mode": "footage"})
        assert not short["ok"] and "No footage model" in short["errors"][0]["rule"]


def test_a_slowed_shot_is_named_with_the_length_that_is_seen():
    item = {"id": "c", "job": "video", "shots": [{"seconds": 3}]}
    (said,) = plans._short_pace_warnings({"kind": "video", "edit": {"visuals": [{"item": "c", "speed": 0.6}]}}, [(0, item)])
    assert "holds for 5.0 s (3.0 s at 0.6x speed) (> 4.5 s)" in said["message"]
