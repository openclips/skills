import re

from core import catalog, files, tools
from tests import corekit


def test_nine_treatments_hold_the_last_shot_across_the_question(tmp_path, only_keys):
    only_keys({})
    slug = "one-scene-nine-styles"
    recipe = catalog.load_pack(slug)["recipe_blueprint"]
    ws = corekit.stage(tmp_path / "workspace")
    account = tools.call(ws, "account", {"action": "create", "name": "Bakery"})["account"]
    forked = tools.call(ws, "style", {"action": "fork", "account": account, "pack": slug})
    assert forked["ok"] and not forked["references"]
    scope = {"account": account, "board": forked["board"]["id"]}
    report = tools.call(ws, "style", {"action": "show", **scope, "timing": {"fps": 30}})
    gates = [0, 58, 117, 175, 233, 292, 350, 409, 467, 584, 701]
    assert report["timing"]["boundaries"] == gates
    assert recipe["treatment_starts"] == gates[:9] and recipe["question_frame"] == gates[-2]
    assert len(recipe["directions"]) == 9
    assert recipe["accepted_count"] == 0
    assert not re.search(r"\b(gold|violet)\b", catalog.load_pack(slug)["style_md"]["body"], re.I)
    # Reusing a direction must not smuggle the first episode's actors into a new topic.
    for item in recipe["directions"]:
        assert not re.search(r"\b(cat|paw|plane|headphones|editor|monitor|gold|violet)\b",
                             item["label"] + " " + item["prompt"], re.I)
    grid = recipe["comparison"]
    assert grid["rows"] * grid["columns"] == len(recipe["directions"]) == grid["replay_previous"] + 1
    assert grid["continue_treatment"] == recipe["directions"][-1]["id"]
    assert grid["tile_audio"] == "mute"
    assert recipe[grid["entry"]] == gates[-2]
    doubled = tools.call(ws, "style", {"action": "show", **scope, "timing": {"fps": 60}})
    assert doubled["timing"]["boundaries"] == [2 * n for n in gates]
    playbook = tools.call(ws, "style", {"action": "show", **scope})["playbook"]["text"]
    titles = re.findall(r"^\| ([^|]+) \|", playbook, re.M)[1:]
    assert titles == [direction["title"] for direction in recipe["directions"]]
    assert "3 × 3" in playbook
    assert "replace only the header" not in playbook
    assert not files.run_ids(ws.for_account(account))
    plan = {"seconds": 12, "mode": "auto", "edit": {"beats": [
        {"widget": "kinetic-type-swap", "widget_vars": {"words": ["Ring", "Jump", "Catch"]},
         "start": 0, "end": 12}]}}
    r = tools.call(ws, "plan", {"action": "route", **scope, "plan": plan})
    assert r["mode"] == "local" and not r["plan"]["items"] and "target_wpm" not in r["script_targets"]
    assert r["script_targets"]["beats"][-1]["end"] == 12
    check = tools.call(ws, "plan", {"action": "check", "account": account, "plan": r["plan"], "dry_run": True})
    assert check["ok"], check
    assert check["estimate"]["total_usd"] == 0 and not check["estimate"]["leaves"]
    assert not files.run_ids(ws.for_account(account)) and not ws.host.waiting
