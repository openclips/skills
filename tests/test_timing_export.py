"""One small rhythm can travel to an unrelated Board without the source materials."""
import json

import pytest

from core import files, tools
from tests import corekit


@pytest.fixture
def example(tmp_path, only_keys):
    only_keys({})
    ws = corekit.stage(tmp_path / "workspace")

    def create(name):
        account = tools.call(ws, "account", {"action": "create", "name": name})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "plain"})["board"]["id"]
        return {"account": account, "board": board}

    src, dst = create("Private product"), create("Second product")
    beats = [{"role": r, "end": t} for r, t in (
        ("hook", 1), ("reveal", 2.32), ("item", 3.36), ("reveal", 4.48), ("item", 5.6), ("payoff", 7))]
    r = tools.call(ws, "style", {**src, "action": "patch", "manner_patch": {
        "script": {"target_wpm": 145, "hook_mechanism": "question", "beats": beats}}})
    assert r["ok"], r
    return ws, src, dst, beats


def test_transfer_opening_between_accounts_and_retime_without_a_reference(example):
    ws, src, dst, beats = example
    before = {p for p in ws.root.rglob("*")}
    r = tools.call(ws, "style", {**src, "action": "show", "timing": {"first": 5, "fps": 25}})
    assert r["ok"] and not r["files"] and set(ws.root.rglob("*")) == before
    assert r["timing"] == {"count": 5, "duration_s": 5.6, "fps": 25, "boundaries": [0, 25, 58, 84, 112, 140]}
    assert r["manner_patch"] == {"script": {"beats": beats[:5]}}
    for key in ("Private product", *src.values(), "145", "question", "playbook", "reference_blueprint"):
        assert key not in json.dumps(r)
    assert tools.call(ws, "style", {**dst, **r["next"]["args"]})["ok"]
    retimed = tools.call(ws, "plan", {**dst, "action": "route", "plan": {"seconds": 11.2, "mode": "local"}})
    assert retimed["ok"], retimed
    assert [b["end"] for b in retimed["script_targets"]["beats"]] == [2, 4.64, 6.72, 8.96, 11.2]
    assert not files.run_ids(ws.for_account(dst["account"])) and not ws.host.waiting
    again = tools.call(ws, "style", {**src, "action": "show", "timing": {}})
    assert again["manner_patch"]["script"]["beats"] == beats
    assert "boundaries" not in again["timing"]


def test_context_discloses_working_examples_before_any_tool_errors(example):
    ws, src, *_ = example
    examples = tools.call(ws, "context", {"include_catalog": False})["capabilities"]["offline_examples"]
    opening, compare = examples["export_opening"], examples["compare_animation_prices"]
    assert tools.call(ws, opening["tool"], {**src, **opening["args"]})["timing"]["count"] == 3
    quote = tools.call(ws, compare["tool"], compare["args"])
    assert quote["mode"] == "animation" and quote["options"] and quote["plan"] is None
    assert not files.run_ids(ws.for_account(src["account"])) and not ws.host.waiting


@pytest.mark.parametrize("name", ["first", "beats", "limit"])
def test_export_understands_a_single_explicit_count(example, name):
    ws, src, *_ = example
    timing = {name: 5, "fps": 25}
    r = tools.call(ws, "style", {**src, "action": "show", "timing": timing})
    assert r["timing"]["boundaries"] == [0, 25, 58, 84, 112, 140]
    assert timing == {name: 5, "fps": 25}


def test_no_turns_no_guess_and_no_sources_from_another_board(example):
    ws, src, dst, beats = example
    r = tools.call(ws, "style", {**dst, "action": "show", "timing": {}})
    assert not r["ok"] and "manner.script.beats" in str(r["errors"])
    other = tools.call(ws, "style", {**src, "account": dst["account"], "action": "show", "timing": {}})
    assert not other["ok"]
    assert not tools.call(ws, "style", {**dst, "action": "patch", "timing": {},
                                         "manner_patch": {"script": {"beats": beats}}})["ok"]


@pytest.mark.parametrize("invalid", [False, {"first": True}, {"first": 0}, {"first": 7},
                                     {"first": 3, "limit": 4}, {"beats": []}, {"limit": 2.5},
                                     {"fps": 0}, {"fps": 24.5}, {"fps": 121}, {"file": "take.mp4"}])
def test_export_rejects_invalid_bounds(example, invalid):
    ws, src, *_ = example
    result = tools.call(ws, "style", {**src, "action": "show", "timing": invalid})
    assert not result["ok"], result


def test_subframe_beats_keep_seconds_but_never_export_an_empty_frame_range(example):
    ws, src, *_ = example
    patch = {"script": {"beats": [{"role": "hook", "end": .01}, {"role": "proof", "end": .3}]}}
    assert tools.call(ws, "style", {**src, "action": "patch", "manner_patch": patch})["ok"]
    assert not tools.call(ws, "style", {**src, "action": "show", "timing": {"fps": 25}})["ok"]
    assert tools.call(ws, "style", {**src, "action": "show", "timing": {}})["manner_patch"] == patch
