from __future__ import annotations

import cv2
import numpy as np
import pytest

from core import files, frames, timeline, tools
from tests import corekit


def stage(tmp_path, only_keys, pack="plain"):
    only_keys({"OPENCLIPS_API_KEY": "oc-inert"})
    root = corekit.stage(tmp_path / "ws")
    acc = tools.call(root, "account", {"action": "create", "name": "Kitchen", "language": "en"})["account"]
    b = tools.call(root, "style", {"action": "fork", "account": acc, "pack": pack})["board"]["id"]
    root.for_account(acc).write(root.for_account(acc).path("portrait.png"), cv2.imencode(".png", np.full((1280, 720, 3), 120, dtype=np.uint8))[1].tobytes())
    def route(**draft):
        return tools.call(root, "plan", {"action": "route", "board": b, "account": acc, "plan": draft})
    return root, acc, route


def test_free_comparison_is_not_an_approval(tmp_path, only_keys):
    ws, account, route = stage(tmp_path, only_keys)
    result = route(seconds=60)
    assert result["ok"], result["errors"]
    assert result["plan"] is None and result["needs"] == ["mode"]
    choices = {row["model"]: row for row in result["options"]}
    assert choices["openclips-muse-video-2"]["seconds"] == [30, 30]
    assert choices["openclips-muse-video-2"]["credits"] == 978
    assert choices["openclips-avatar-6"]["credits"] == 1260
    assert choices["openclips-avatar-6-turbo"]["credits"] == 660
    assert all(r["provider"] == "openclips_api" and r["configured"] for r in choices.values())
    assert not files.run_ids(ws.for_account(account))


@pytest.mark.parametrize("mode", ["performance", "precise", "economy"])
def test_route_hands_off_a_checkable_plan_and_never_starts_generation(tmp_path, only_keys, mode):
    ws, account, route = stage(tmp_path, only_keys)
    script = "Watch the large berry roll left. The printed berry stays still."
    r = route(seconds=41, mode=mode, portrait="portrait.png", script=script)
    assert r["ok"], r["errors"]
    assert r["next"]["tool"] == "plan" and r["next"]["args"]["dry_run"]
    if mode == "performance":
        assert len(r["plan"]["items"]) == 2
        assert " ".join(x["says"] for x in r["plan"]["items"]) == script
        assert sum(x["seconds"] for x in r["plan"]["items"]) == 41
        assert r["join"]["at_s"] == r["plan"]["items"][0]["seconds"]
    out = tools.call(ws, "plan", r["next"]["args"])
    assert out["ok"], out["errors"]
    assert out["estimate"]["total_usd"] > 0
    assert not files.run_ids(ws.for_account(account))


def test_auto_route_uses_local_kit_without_a_key(tmp_path, only_keys):
    ws, account, route = stage(tmp_path, only_keys, "faceless-story")
    only_keys({})
    r = route()
    assert r["ok"] and r["mode"] == "local" and r["video_only_usd"] == 0
    assert "kinetic-type-swap" in r["widgets"]
    natural = route(route="kit", brief="Silent Reel with no generated media.")
    assert natural["ok"] and natural["mode"] == "local" and natural["needs"] == ["edit.beats"]
    r = route(edit={"beats": [{"widget": "kinetic-type-swap", "start": 0, "end": 3,
                              "widget_vars": {"mode": "spotlight", "words": ["One", "Two"]}}]})
    out = tools.call(ws, "plan", r["next"]["args"])
    assert out["ok"] and out["estimate"]["rows"] == [] and out["estimate"]["leaves"] == []
    assert not files.run_ids(ws.for_account(account))


def test_reject_bad_inputs_and_preserve_existing_items(tmp_path, only_keys):
    _, _, route = stage(tmp_path, only_keys)
    for arg in [{"mode": "unknown"}, {"mode": "performance", "seconds": 3}, {"seconds": True},
                {"seconds": 61}, {"items": [{"id": "precious"}]}, {"script": []}, {"mode": "performance", "seconds": 42,
                "portrait": "photo.png", "script": "Keep this.", "audio_source": "whole.wav"}]:
        assert not route(**arg)["ok"]


def test_plain_language_topic_is_not_misread_as_an_audience_goal(tmp_path, only_keys):
    ws, _, route = stage(tmp_path, only_keys)
    only_keys({})
    topic = "Five animated coffee grinder ad openings"
    edit = {"beats": [{"widget": "kinetic-type-swap", "widget_vars": {"words": ["Beans", "Grind"]},
                       "start": 0, "end": 4}]}
    routed = route(brief=topic, edit=edit)
    assert routed["plan"]["brief"] == {"topic": topic}
    out = tools.call(ws, "plan", routed["next"]["args"])
    assert out["ok"] and not out["estimate"]["rows"]
    assert "brief_goal_invalid" not in str(out["warnings"])
    assert route(brief="views", edit=edit)["plan"]["brief"] == {"goal": "views"}
    local = route(brief={"faceless": True})
    assert local["mode"] == "local" and local["needs"] == ["edit.beats"]
    assert route(faceless=True, edit=edit)["plan"]["brief"]["faceless"] is True
    blocked = route(brief={"faceless": True}, mode="precise", portrait="portrait.png", script="Show me.")
    assert not blocked["ok"] and "live_action_reason" in str(blocked["errors"])


def test_faceless_cost_guard_survives_a_later_plan_edit(tmp_path, only_keys):
    ws, acc, route = stage(tmp_path, only_keys)
    local = route(faceless=True, edit={"beats": [{"widget": "kinetic-type-swap",
                                                  "widget_vars": {"words": ["Click", "Grind"]},
                                                  "start": 0, "end": 4}]})
    draft = local["plan"]
    draft["items"] = [{"id": "footage", "job": "video", "seconds": 5, "shape": "9:16", "resolution": "720p",
                        "shots": [{"seconds": 5, "seen": "The grinder turns on."}]}]
    check = {"account": acc, "action": "check", "plan": draft, "dry_run": True}
    blocked = tools.call(ws, "plan", check)
    assert not blocked["ok"] and any(e["class"] == "routing" for e in blocked["errors"])
    assert "estimate" not in blocked
    draft["brief"]["live_action_reason"] = "The requested insert shows a hand pressing the physical switch."
    explained = tools.call(ws, "plan", check)
    assert explained["ok"] and explained["estimate"]["total_usd"] > 0
    assert not files.run_ids(ws.for_account(acc))


@pytest.mark.parametrize("visuals,missing", [
    ([{"source": "portrait.png", "kind": "image", "duration_s": 3}], ["take1", "take2"]),
    ([{"item": "take2"}], ["take1"]),
    ([{"item": "take1"}, {"id": "take2", "source": "portrait.png"}], ["take2"]),
    ([{"id": "take1", "item": "take2"}, {"item": "take1"}], ["take2"]),
])
def test_explicit_visuals_cannot_discard_paid_takes(tmp_path, only_keys, visuals, missing):
    ws, account, route = stage(tmp_path, only_keys)
    draft = dict(seconds=41, mode="performance", portrait="portrait.png", script="Watch this. Check again.")
    blocked = route(**draft, edit={"visuals": visuals})
    assert not blocked["ok"] and "plan" not in blocked
    assert blocked["errors"][0]["got"] == missing
    # This must also hold for a client editing the plan after routing.
    edited = route(**draft)["plan"]
    edited["edit"]["visuals"] = visuals
    out = tools.call(ws, "plan", {"action": "check", "account": account, "plan": edited})
    assert not out["ok"] and "estimate" not in out
    assert any(e["class"] == "routing" and e["got"] == missing for e in out["errors"])
    assert not files.run_ids(ws.for_account(account))


@pytest.mark.parametrize("mixed", [True, False])
def test_each_routed_take_reaches_the_timeline(tmp_path, only_keys, mixed):
    ws, account, route = stage(tmp_path, only_keys)
    visuals = ([{"id": "intro", "item": "take1"},
                {"source": "portrait.png", "kind": "image", "duration_s": 3}, {"id": "take2"}]
               if mixed else [])
    r = route(seconds=41, mode="performance", portrait="portrait.png", script="Watch this. Check again.",
              edit={"visuals": visuals})
    assert r["ok"] and len(r["plan"]["edit"]["visuals"]) == (3 if mixed else 2)
    out = tools.call(ws, "plan", r["next"]["args"])
    assert out["ok"] and out["estimate"]["total_usd"] > 0
    rows = {it["id"]: {"file": "raw/" + it["id"] + ".mp4", "seconds": it["seconds"], "job": "video"}
            for it in r["plan"]["items"]}
    result = timeline.compile_timeline(ws.for_account(account), "r_f0000001", plan=r["plan"],
                                       manifest_rows=rows, size_record=frames.size("instagram/reel"))
    segments = result["tracks"]["visuals"]
    assert [v["source"].split("/")[-1] for v in segments if v["kind"] == "video"] == ["take1.mp4", "take2.mp4"]
    assert sum(v["duration_s"] for v in segments) == (44 if mixed else 41)
    assert not files.run_ids(ws.for_account(account))


@pytest.mark.parametrize("edit", [
    {"presenter": {"item": "host", "source": "previous.mp4"}},
    {"presenter": {"file": "previous.mp4"}}, {"avatar_file": "previous.mp4"}, {"avatar": "previous.mp4"},
])
def test_presenter_source_cannot_mask_a_new_charge(tmp_path, only_keys, edit):
    ws, account, route = stage(tmp_path, only_keys)
    args = dict(seconds=15, mode="precise", portrait="portrait.png", script="Watch this.")
    blocked = route(**args, edit=edit)
    assert not blocked["ok"] and blocked["errors"][0]["got"] == ["host"]
    draft = route(**args)["plan"]
    draft["edit"].update(edit)
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": draft})
    assert not checked["ok"] and "estimate" not in checked
    assert not files.run_ids(ws.for_account(account))


def test_explicit_trims_keep_ownership_of_the_cut_list(tmp_path, only_keys):
    ws, account, route = stage(tmp_path, only_keys)
    args = dict(seconds=41, mode="performance", portrait="portrait.png", script="Check it. Look again.")
    trims = [{"source": name, "in_s": 1, "out_s": 12} for name in ("take2", "take1")]
    r = route(**args, edit={"trims": trims})
    assert r["ok"] and "visuals" not in r["plan"]["edit"]
    assert tools.call(ws, "plan", r["next"]["args"])["ok"]
    rows = {it["id"]: {"file": "raw/" + it["id"] + ".mp4", "seconds": it["seconds"], "job": "video"}
            for it in r["plan"]["items"]}
    result = timeline.compile_timeline(ws.for_account(account), "r_f0000001", plan=r["plan"],
                                       manifest_rows=rows, size_record=frames.size("instagram/reel"))
    clips = result["tracks"]["visuals"]
    assert [c["source"].split("/")[-1] for c in clips] == ["take2.mp4", "take1.mp4"]
    assert sum(c["duration_s"] for c in clips) == 22
    bad = route(**args, edit={"trims": trims[:1]})
    assert not bad["ok"] and bad["errors"][0]["got"] == ["take1"]
    assert not files.run_ids(ws.for_account(account))


def test_source_item_alias_resolves_to_the_generated_file(tmp_path, only_keys):
    ws, account, route = stage(tmp_path, only_keys)
    r = route(seconds=10, mode="performance", portrait="portrait.png", script="Watch this.",
              edit={"visuals": [{"source": "take1", "speed": 2}]})
    assert r["ok"] and tools.call(ws, "plan", r["next"]["args"])["ok"]
    rows = {"take1": {"file": "raw/take1-r1-a.mp4", "seconds": 10, "job": "video"}}
    result = timeline.compile_timeline(ws.for_account(account), "r_f0000001", plan=r["plan"],
                                       manifest_rows=rows, size_record=frames.size("instagram/reel"))
    visual = result["tracks"]["visuals"][0]
    assert visual["source"].endswith("/raw/take1-r1-a.mp4") and visual["duration_s"] == 5


def test_old_saved_plan_is_rechecked_before_dispatch(tmp_path, only_keys):
    ws, account, route = stage(tmp_path, only_keys)
    r = route(seconds=10, mode="performance", portrait="portrait.png", script="Watch this.")
    checked = tools.call(ws, "plan", {**r["next"]["args"], "dry_run": False})
    assert checked["ok"]
    scoped = ws.for_account(account)
    run = checked["run"]["id"]
    # Simulate a plan written before the use check existed.
    old = files.plan(scoped, run)
    old["edit"]["visuals"] = [{"source": "portrait.png", "kind": "image", "duration_s": 3}]
    files.save_plan(scoped, run, old)
    blocked = tools.call(ws, "generate", {"account": account, "run": run})
    assert not blocked["ok"] and blocked["errors"][0]["got"] == ["take1"]
    assert not list(scoped.path("runs", run, "jobs").glob("j_*.json"))


def test_local_route_validates_widget_vars_before_returning_draft(tmp_path, only_keys):
    _, _, route = stage(tmp_path, only_keys, "prompts-kit")
    only_keys({})
    bad = route(
        mode="local",
        edit={"beats": [{
            "widget": "product-stage",
            "start": 0,
            "end": 4,
            "widget_vars": {"silhouette": "bag", "words": ["Fresh roast"]},
        }]},
    )
    assert not bad["ok"]
    assert bad["errors"][0]["field"] == "edit.beats[0].widget_vars.silhouette"
    assert bad["errors"][0]["allowed"] == ["can", "bottle", "box"]
    good = route(
        mode="local",
        edit={"beats": [{
            "widget": "product-stage",
            "start": 0,
            "end": 4,
            "widget_vars": {"silhouette": "box", "words": ["Fresh roast"]},
        }]},
    )
    assert good["ok"] and good["mode"] == "local" and good["plan"] is not None
