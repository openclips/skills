"""A picture from a checked plan: `plan check` answers with every error of a round at once or
with the estimate, `generate start` pays only with the yes that names the plan, the prices and
the board as they are now, each raw file gets one row of the manifest, and `status` says what is
stale. Every provider here is made up."""
from __future__ import annotations

import hashlib
import json
import re
from types import SimpleNamespace

import anyio
import pytest
from mcp import Client

from core import data, files, media, shape, tools
from core import mcp as core_mcp
from tests import corekit
from tests.corekit import FORMAT, KIND, png

MUG = {"asset": "mug", "kind": KIND, "name": "The red mug", "what": "enamel mug",
       "signature": "glossy red enamel, a chipped rim and a black handle"}
KETTLE = {"asset": "kettle", "kind": KIND, "name": "The kettle", "what": "steel kettle", "signature": "a dented lid"}
LINE = "The red mug, enamel mug, with glossy red enamel, a chipped rim and a black handle."
SEEN = "The red mug stands on a kitchen table."
PROMPT = (f"Image 1 shows The red mug from three sides.\n\n{SEEN}\n{LINE}\n\n"
          "Everything is cut from felt.\n\nThe picture carries no writing.")
YES = "da, napravi"


def draw(s, asset: dict) -> str:
    """One sheet of an asset, paid and made. Returns the job."""
    estimate = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, **asset})["estimate"]
    job = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": asset["asset"],
                                    "approve": {"estimate": estimate["digest"], "said": YES}})["job"]["id"]
    corekit.work(s.ws)
    return job


def reworded(s, asset: str, **words) -> dict:
    """New words of a kept asset, paid for by a yes: they change the asset, and its new take is not made yet."""
    estimate = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": asset, **words})["estimate"]
    out = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": asset, "approve": {"estimate": estimate["digest"], "said": YES}})
    assert out["ok"], out["errors"]
    return out


def approve(s, asset: str) -> dict:
    """A person approves the newest picture of an asset, as the board's page shows it."""
    item = next(i for i in tools.call(s.ws, "style", {"action": "show", "board": s.board})["items"] if i["id"] == asset)
    out = tools.call(s.ws, "style", {"action": "decide", "board": s.board, "item": asset, "decision": "approve",
                                     "seen": item["candidates"][-1]["seen"], "said": "to je to"})
    assert out["ok"], out["errors"]
    return next(i for i in out["items"] if i["id"] == asset)


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """A workspace with one board in a made-up style, with one approved asset (the mug, with its
    sheet) and one that has only its words (the kettle), and a made-up provider."""
    style = corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    easel = corekit.easel(monkeypatch, tmp_path / "registry")
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})["board"]["id"]
    s = SimpleNamespace(ws=ws, board=board, easel=easel, style=style, registry=tmp_path / "registry" / "models.yaml")
    draw(s, MUG)
    s.mug = approve(s, "mug")
    s.sheet = s.mug["candidates"][-1]["file"]
    tools.call(ws, "cast", {"action": "draw", "board": board, **KETTLE})
    easel.sent.clear()
    return s


def plan(s, **changed) -> dict:
    """A good plan for one picture: the approved mug on a table, on one panel with no words."""
    return {"version": 1, "kind": "static", "format": FORMAT, "board": s.board, "sizes": ["1024x1024"],
            "items": [{"id": "bg", "job": "image", "shape": "1:1", "assets": ["mug"], "seen": SEEN},
                      {"id": "p1", "job": "panel", "refs": ["bg"]}], **changed}


def two(s) -> dict:
    """A plan with two pictures, each on its own panel."""
    return plan(s, items=[{"id": "bg", "job": "image", "shape": "1:1", "assets": ["mug"], "seen": SEEN},
                          {"id": "side", "job": "image", "shape": "1:1", "seen": "An empty kitchen shelf."},
                          {"id": "p1", "job": "panel", "refs": ["bg"]}, {"id": "p2", "job": "panel", "refs": ["side"]}])


def check(s, plan_: dict, **more) -> dict:
    return tools.call(s.ws, "plan", {"action": "check", "plan": plan_, **more})


def start(s, run: str, estimate: dict | None = None, said: str = YES) -> dict:
    yes = {"approve": {"estimate": estimate["digest"], "said": said}} if estimate else {}
    return tools.call(s.ws, "generate", {"run": run, **yes})


def status(s, run: str) -> dict:
    return tools.call(s.ws, "context", {"run": run})


def made(s, plan_: dict) -> SimpleNamespace:
    """A run whose plan is checked, paid with one yes and made, with its rows in the manifest."""
    checked = check(s, plan_)
    paid = start(s, checked["run"]["id"], checked["estimate"])
    assert paid["ok"], paid["errors"]
    corekit.work(s.ws)
    done = start(s, checked["run"]["id"])
    return SimpleNamespace(id=checked["run"]["id"], estimate=checked["estimate"], paid=paid, done=done,
                           folder=s.ws.root / "runs" / checked["run"]["id"])


def stored(s, run: str, name: str) -> dict:
    return json.loads((s.ws.root / "runs" / run / name).read_text())


def with_item(plan_: dict, at: int, **changed) -> dict:
    items = [dict(item) for item in plan_["items"]]
    items[at] = {**items[at], **changed}
    return {**plan_, "items": items}


# --- plan check: a good plan ---------------------------------------------------------------------

def test_a_good_plan_with_one_panel_and_no_words_returns_ok_its_digest_and_the_estimate(studio):
    good = plan(studio)

    out = check(studio, good)

    assert out["ok"] and re.fullmatch(r"r_[0-9a-f]{8}", out["run"]["id"])
    assert out["digest"] == hashlib.sha256(json.dumps(good, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    estimate = out["estimate"]
    assert re.fullmatch(r"[0-9a-f]{16}", estimate["digest"]) and estimate["plan"] == out["digest"]
    assert estimate["total_usd"] == estimate["to_pay_usd"] == 0.02
    sheet = {"file": studio.sheet, "sha256": hashlib.sha256((studio.ws.root / studio.sheet).read_bytes()).hexdigest(), "to": "easel"}
    assert estimate["leaves"] == [sheet], "the files that leave the workspace"
    assert estimate["rows"] == [
        {"item": "bg", "take": "r1-a", "kind": "image", "model": "easel-1", "provider": "easel", "usd": 0.02, "basis": "list",
         "price_read": "2026-11-01", "pays": True, "waits": None, "leaves": [studio.sheet]},
        {"item": "p1", "take": None, "kind": "panel", "model": None, "provider": None, "usd": 0.0, "basis": "free",
         "price_read": None, "pays": False, "waits": None, "leaves": []}], "a row for each item"
    assert estimate["board"] == {"style": tools.call(studio.ws, "context", {"board": studio.board})["items"][0]["seen"],
                                 "mug": studio.mug["seen"]}, "the fingerprint of each thing of the board that it stands on"
    assert out["prompts"] == {"bg": PROMPT}, "the person can read the words that would go to the provider"
    assert studio.easel.sent == [] and studio.ws.host.waiting == [], "a check sends nothing and starts nothing"


def test_the_core_writes_the_plan_and_holds_the_estimate_in_the_state_of_the_run(studio):
    good = plan(studio)

    out = check(studio, good)

    run = out["run"]["id"]
    assert out["files"] == [f"runs/{run}/plan.json", f"runs/{run}/run.json"]
    assert stored(studio, run, "plan.json") == good, "the plan is written as it came: no price, no path, no prompt"
    state = stored(studio, run, "run.json")
    assert state["estimate"] == out["estimate"] and state["takes"] == []
    assert "estimate" not in stored(studio, run, "plan.json")


def test_a_plan_that_passes_stops_for_the_person_with_the_call_that_carries_their_yes(studio):
    out = check(studio, plan(studio))

    step = out["next"]
    assert step["who"] == "person" and step["tool"] == "generate" and step["fill"] == ["approve.said"]
    assert step["args"] == {"run": out["run"]["id"], "approve": {"estimate": out["estimate"]["digest"]}}
    assert "$0.02" in step["ask"] and "easel-1 at easel" in step["ask"] and studio.sheet in step["ask"]


def test_a_second_check_of_the_same_plan_makes_a_second_run_and_says_so(studio):
    first = check(studio, plan(studio))
    second = check(studio, plan(studio))

    assert second["ok"] and second["run"]["id"] != first["run"]["id"]
    assert second["warnings"] == [f"Another run holds the same plan: {first['run']['id']}. This call made a new run."]


def test_a_picture_that_no_panel_shows_is_a_warning(studio):
    out = check(studio, with_item(plan(studio), 1, refs=[]))

    assert out["ok"] and "No panel shows bg" in out["warnings"][0]


# --- plan check: every error of a round at once, each with its field and its fix --------------------

def test_a_plan_cannot_hold_a_price_a_path_or_a_prompt(studio):
    bad = with_item({**plan(studio), "usd": 0.02}, 0, prompt="a red mug, 8k", file="raw/bg.png")

    out = check(studio, bad)

    assert not out["ok"] and {(e["class"], e["field"]) for e in out["errors"]} == {
        ("shape", "usd"), ("shape", "items[0].prompt"), ("shape", "items[0].file")}
    assert not (studio.ws.root / "runs").exists(), "a plan with a fault changes nothing"


FAULTS = {
    "shape": (lambda s: with_item(plan(s), 0, prompt="a red mug, studio light, 8k"), "items[0].prompt"),
    "reference": (lambda s: with_item(plan(s), 0, assets=["teapot"]), "items[0].assets[0]"),
    "order": (lambda s: plan(s, items=[plan(s)["items"][0], {"id": "p1", "job": "panel", "refs": ["bg", "p2"]},
                                       {"id": "p2", "job": "panel", "refs": ["bg"]}]), "items[1].refs[1]"),
    "format": (lambda s: with_item(plan(s), 1, words=[{"as": "headline", "text": "One more cup"}]), "items[1].words"),
    "model": (lambda s: with_item(plan(s), 0, shape="16:9"), "items[0].shape"),
    "missing": (lambda s: with_item(plan(s), 0, assets=["kettle"]), "items[0].assets[0]"),
}


@pytest.mark.parametrize("kind", list(FAULTS))
def test_one_fault_of_each_class_returns_one_error_with_its_class_field_rule_value_and_fix(studio, kind):
    build, field = FAULTS[kind]
    before = corekit.tree(studio.ws.root)

    out = check(studio, build(studio))

    assert not out["ok"] and len(out["errors"]) == 1, out["errors"]
    error = out["errors"][0]
    assert error["class"] == kind and error["field"] == field
    assert {"class", "field", "rule", "got", "fix"} <= set(error) and error["rule"] and error["fix"]
    assert corekit.tree(studio.ws.root) == before and studio.easel.sent == [], "nothing is written, and nothing is sent"
    assert out["next"]["who"] == "agent"


def test_the_errors_say_what_to_put_in_the_field(studio):
    by_kind = {kind: check(studio, build(studio))["errors"][0] for kind, (build, _) in FAULTS.items()}

    assert by_kind["shape"]["got"] == "prompt" and "seen" in by_kind["shape"]["allowed"]
    assert by_kind["reference"]["got"] == "teapot" and by_kind["reference"]["allowed"] == ["kettle", "mug"]
    assert by_kind["order"]["got"] == "p2" and by_kind["order"]["allowed"] == ["bg"]
    assert "Move `p2` above `p1`" in by_kind["order"]["fix"] and "voice, image, music, video, presenter, sfx, panel, speech" in by_kind["order"]["rule"]
    assert by_kind["format"]["got"] == 1 and by_kind["format"]["source"] == f"packs/formats/{FORMAT}.md"
    assert by_kind["model"]["got"] == "16:9" and by_kind["model"]["allowed"] == ["1:1"]
    assert by_kind["model"]["source"] == "registry: easel-1" and by_kind["model"]["item"] == "bg"


def test_all_errors_of_one_round_come_at_once(studio):
    first = plan(studio, colour="red", items=[
        {"id": "bg", "job": "image", "shape": "1:1", "assets": ["teapot"], "seen": SEEN},
        {"id": "p1", "job": "panel", "refs": ["p2", "poster"]}, {"id": "p2", "job": "panel"}, {"id": "p3", "job": "collage"}])
    second = plan(studio, kind="video", items=[
        {"id": "bg", "job": "image", "shape": "16:9", "assets": ["kettle"], "seen": SEEN},
        {"id": "p1", "job": "panel", "refs": ["bg"], "words": [{"as": "headline", "text": "One more cup"}]}])

    one, other = check(studio, first), check(studio, second)

    assert sorted((e["class"], e["field"]) for e in one["errors"]) == [
        ("order", "items[1].refs[0]"), ("reference", "items[0].assets[0]"), ("reference", "items[1].refs[1]"),
        ("shape", "colour"), ("shape", "items[3].job")]
    assert sorted((e["class"], e["field"]) for e in other["errors"]) == [
        ("format", "items[1].words"), ("format", "kind"), ("missing", "items[0].assets[0]"), ("model", "items[0].shape")]


def test_a_plan_whose_parts_cannot_be_found_is_not_held_to_a_format_or_a_model_yet(studio):
    out = check(studio, with_item(with_item(plan(studio), 0, assets=["teapot"], shape="16:9"), 1,
                                  words=[{"as": "headline", "text": "One more cup"}]))

    assert [e["class"] for e in out["errors"]] == ["reference"]


@pytest.mark.parametrize("bad, field", [
    ({"version": 2}, "version"), ({"sizes": ["square"]}, "sizes[0]"), ({"sizes": []}, "sizes"), ({"items": []}, "items"),
    ({"items": ["bg"]}, "items[0]"), ({"models": {"panel": "easel-1"}}, "models.panel"), ({"format": "poster-wall"}, "format"),
    ({"board": "b_00000000"}, "board"), ({"models": {"image": "brush-9"}}, "models.image"),
])
def test_a_broken_head_is_named_by_its_field(studio, bad, field):
    out = check(studio, {**plan(studio), **bad})

    assert not out["ok"] and [e["field"] for e in out["errors"]] == [field], out["errors"]


def test_a_plan_that_is_no_plan_gets_every_missing_field_at_once(studio):
    out = check(studio, {"version": 1})
    no_object = check(studio, ["bg"])

    assert [e["field"] for e in out["errors"]] == ["kind", "format", "board", "sizes", "items"]
    assert all(e["class"] == "shape" and e["fix"].startswith(f"Add `{e['field']}`: ") for e in out["errors"])
    assert no_object["errors"][0]["field"] == "plan" and not (studio.ws.root / "runs").exists()


def test_two_items_cannot_share_an_id_and_a_shape_reads_as_a_ratio(studio):
    out = check(studio, plan(studio, items=[{"id": "bg", "job": "image", "shape": "square", "seen": SEEN},
                                            {"id": "bg", "job": "panel"}]))

    by_field = {e["field"]: e for e in out["errors"]}
    assert by_field["items[1].id"]["rule"] == "each item has an id of its own"
    assert by_field["items[0].shape"]["fix"] == "Give `items[0].shape` as a ratio, such as 1:1."


@pytest.mark.parametrize("job", [[], {}, 7, None])
def test_an_item_whose_job_is_no_text_is_an_error_of_the_shape_and_no_fault_of_the_platform(studio, job):
    out = check(studio, with_item(plan(studio), 0, job=job))

    assert [(e["class"], e["field"]) for e in out["errors"]] == [("shape", "items[0].job"), ("reference", "items[1].refs[0]")]


def test_an_item_names_each_asset_once(studio):
    out = check(studio, with_item(plan(studio), 0, assets=["mug", "mug"]))

    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"]) == ("shape", "items[0].assets[1]", "mug")


# --- an asset that no person approved ------------------------------------------------------------

def test_an_asset_that_is_not_approved_is_refused_with_the_asset_and_the_step_that_repairs_it(studio):
    kettle = with_item(plan(studio), 0, assets=["mug", "kettle"])

    nothing_drawn = check(studio, kettle)
    draw(studio, KETTLE)
    not_decided = check(studio, kettle)
    approve(studio, "kettle")
    approved = check(studio, kettle)
    reworded(studio, "kettle", signature="a new copper lid")
    changed = check(studio, kettle)

    for out, step in (
        (nothing_drawn, {"tool": "cast", "args": {"action": "draw", "board": studio.board, "asset": "kettle"}}),
        (not_decided, {"tool": "style", "args": {"action": "show", "board": studio.board}}),
        (changed, {"tool": "style", "args": {"action": "show", "board": studio.board}})):
        (error,) = out["errors"]
        assert error["class"] == "missing" and error["field"] == "items[0].assets[1]" and error["got"] == "kettle"
        assert error["asset"] == "kettle" and error["item"] == "bg" and error["step"] == step
        assert out["next"] == {"who": "agent", "tool": step["tool"], "args": step["args"], "fill": [], "why": error["fix"]}
    assert "no picture yet" in nothing_drawn["errors"][0]["fix"] and "no person approved it" in not_decided["errors"][0]["fix"]
    assert "changed after it was approved" in changed["errors"][0]["fix"]
    assert approved["ok"] and [row["leaves"] for row in approved["estimate"]["rows"]][0] == [
        studio.sheet, studio.sheet.replace("/mug/", "/kettle/")], "the sheets are bound in the order of the plan"


def test_a_plan_on_a_board_whose_style_changed_after_it_was_approved_is_refused(studio):
    studio.style.write_text(studio.style.read_text().replace("felt", "tin"))

    out = check(studio, with_item(plan(studio), 0, assets=[]))

    (error,) = out["errors"]
    assert error["class"] == "missing" and error["field"] == "board" and error["step"]["tool"] == "style" and error["step"]["args"]["action"] == "show"


def test_more_assets_than_the_model_binds_is_an_error_of_the_model_before_any_estimate(studio):
    for name in ("kettle", "jug"):
        draw(studio, {**KETTLE, "asset": name})
        approve(studio, name)

    out = check(studio, with_item(plan(studio), 0, assets=["mug", "kettle", "jug"]))

    (error,) = out["errors"]
    assert error["class"] == "model" and error["field"] == "items[0].assets" and error["got"] == 3 and "at most 2" in error["rule"]


# --- a learned style ---------------------------------------------------------------------------------

def test_a_learned_style_goes_with_the_picture_in_words_and_in_the_pictures_that_fit(tmp_path, monkeypatch):
    """On a board that learned its style, the picture takes the style's words, and the style's
    own pictures after the sheets of its assets, as far as the model has room."""
    from tests import test_core_learn as learn
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    easel = corekit.easel(monkeypatch, tmp_path / "registry", learn.REGISTRY)   # a picture model that binds three
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Felt town"})["board"]["id"]
    s = SimpleNamespace(ws=ws, board=board, easel=easel, inbox=tmp_path / "in", tmp=tmp_path)
    learn.add(s, 3)
    learn.round_done(s)
    style = learn.style_item(s)["candidates"][0]
    assert learn.decide(s, "approve", "to je taj stil", style["seen"])["ok"]
    draw(s, MUG)
    mug = approve(s, "mug")
    easel.sent.clear()

    run = made(s, plan(s))

    look = [f"boards/{board}/style/r1-{subject}.png" for subject in learn.SUBJECTS]
    sheet = mug["candidates"][-1]["file"]
    assert [gone["file"] for gone in run.estimate["leaves"]] == [sheet, *look[:2]], "the sheet first, then the look"
    assert run.estimate["board"] == {"style": style["seen"], "mug": mug["seen"]}
    (request,) = easel.sent
    assert [bound["file"] for bound in request["image"]] == [sheet, *look[:2]]
    assert request["prompt"].startswith("Image 1 shows The red mug from three sides. Image 2 shows the look only. "
                                        f"Image 3 shows the look only.\n\n{SEEN}\n")
    assert corekit.ANSWER["drawn"] in request["prompt"]
    assert check(s, plan(s))["warnings"][0].startswith("1 of the style's 3 picture(s) do not go with `bg`: easel-1 binds 3")
    assert stored(s, run.id, "manifest.json")["rows"][0]["from"]["style"] == style["seen"]


def test_a_picture_may_take_a_learned_style_in_words_only(tmp_path, monkeypatch):
    """Fix ticket 07: the test of the host's rewrite draws a picture in a learned style with words
    alone, as the hosted call sends it. No picture of the style is bound, nothing leaves, the
    prompt holds the style's parts byte for byte, and `plan check` says so in a warning."""
    from core import prompt as prompts
    from tests import test_core_learn as learn
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    easel = corekit.easel(monkeypatch, tmp_path / "registry", learn.REGISTRY)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Felt town"})["board"]["id"]
    s = SimpleNamespace(ws=ws, board=board, easel=easel, inbox=tmp_path / "in", tmp=tmp_path)
    learn.add(s, 3)
    learn.round_done(s)
    style = learn.style_item(s)["candidates"][0]
    assert learn.decide(s, "approve", "to je taj stil", style["seen"])["ok"]
    easel.sent.clear()
    words = plan(s, items=[{"id": "bg", "job": "image", "shape": "1:1", "seen": "An empty felt street.", "style": "words"},
                           {"id": "p1", "job": "panel", "refs": ["bg"]}])

    checked = check(s, words)

    assert checked["ok"], checked["errors"]
    (warning,) = [w for w in checked["warnings"] if "in words only" in w]
    assert "none of the style's 3 picture(s) is bound" in warning and "no file leaves" in warning
    assert checked["estimate"]["leaves"] == [] and all(row["leaves"] == [] for row in checked["estimate"]["rows"])
    run = made(s, words)
    (request,) = easel.sent
    assert not request.get("image"), "no picture went with the request"
    record = json.loads((run.folder / stored(s, run.id, "manifest.json")["rows"][0]["record"]).read_text())
    assert record["leaves"] == []
    learned = (ws.root / "boards" / board / "style.md").read_text()
    look = prompts.parts(learned.split("---", 2)[2] if learned.startswith("---") else learned)
    assert look and all(look[part] in request["prompt"] for part in prompts.LOOK if part in look), "the style's parts, unchanged"
    assert stored(s, run.id, "manifest.json")["rows"][0]["from"]["style"] == style["seen"]

    refused = check(s, with_item(words, 0, assets=["mug"]))
    assert not refused["ok"] and refused["errors"][0]["class"] == "shape" and refused["errors"][0]["field"] == "items[0].assets"
    assert not check(s, with_item(words, 0, style="pictures"))["ok"]


# --- generate start: the estimate, the yes, and each item once ---------------------------------------

def test_generate_start_with_no_yes_returns_the_estimate_and_spends_nothing(studio):
    checked = check(studio, plan(studio))
    before = corekit.tree(studio.ws.root)

    out = start(studio, checked["run"]["id"])

    assert out["ok"] and out["did"] == "generate: nothing spent; a yes is needed"
    assert out["estimate"] == checked["estimate"] and out["prompts"] == {"bg": PROMPT}
    assert out["next"]["who"] == "person" and out["next"]["args"]["approve"] == {"estimate": checked["estimate"]["digest"]}
    assert studio.easel.sent == [] and studio.ws.host.waiting == [] and studio.ws.host.held[1:] == []
    assert corekit.tree(studio.ws.root) == before


def test_with_a_yes_it_makes_each_item_once_and_the_manifest_gets_one_row_for_each_raw_file(studio):
    checked = check(studio, two(studio))
    run = checked["run"]["id"]

    paid = start(studio, run, checked["estimate"])

    assert paid["ok"] and [job["item"] for job in paid["started"]] == ["bg", "side"]
    assert paid["next"]["who"] == "agent" and paid["next"]["tool"] == "job" and paid["next"]["args"]["action"] == "wait"
    assert paid["next"]["args"]["job"] in [job["id"] for job in paid["started"]]
    assert [take["id"] for take in stored(studio, run, "run.json")["takes"]] == ["bg-r1-a", "side-r1-a"]
    assert not (studio.ws.root / "runs" / run / "manifest.json").exists(), "a row is written when its file is there"
    corekit.work(studio.ws)
    waited = tools.call(studio.ws, "job", paid["next"]["args"])
    assert waited["recorded"] == ["bg-r1-a", "side-r1-a"]
    assert (waited["next"]["who"], waited["next"]["tool"], waited["next"]["args"]) == ("agent", "render", {"action": "build", "run": run}), \
        "job wait auto-records manifest rows so the finished files come next without an extra generate round-trip"
    done = start(studio, run)

    assert done["ok"] and done["steps"]["generate"] == {
        "state": "done", "made": ["bg", "side"], "left": [], "waiting_for": [], "spent_usd": 0.04}
    assert len(studio.easel.sent) == 2 and [request["prompt"] for request in studio.easel.sent][0] == PROMPT
    assert (done["next"]["who"], done["next"]["tool"], done["next"]["args"]) == ("agent", "render", {"action": "build", "run": run}), \
        "the pictures are made: the finished files come next"


def test_a_row_says_what_the_file_is_its_measured_size_the_model_the_cost_the_job_and_what_it_was_made_from(studio):
    good = plan(studio)
    run = made(studio, good)

    manifest = stored(studio, run.id, "manifest.json")

    picture = run.folder / "raw" / "bg-r1-a.png"
    job = run.paid["started"][0]["id"]
    assert manifest["version"] == 1 and len(manifest["rows"]) == 1
    row = manifest["rows"][0]
    assert {key: value for key, value in row.items() if key != "at"} == {
        "id": "bg-r1-a", "item": "bg", "job": "image", "source": "generated", "file": "raw/bg-r1-a.png",
        "sha256": hashlib.sha256(picture.read_bytes()).hexdigest(), "bytes": picture.stat().st_size, "width": 16, "height": 16,
        "model": "easel-1", "usd": 0.02, "record": f"jobs/{job}.json",
        "from": {"item": files.digest(good["items"][0]), "style": run.estimate["board"]["style"],
                 "assets": {"mug": studio.mug["seen"]}, "rows": []}}
    record = json.loads((run.folder / row["record"]).read_text())
    assert record["files"][0]["sha256"] == row["sha256"] and record["prompt"] == PROMPT
    assert record["leaves"] == [{"file": studio.sheet, "sha256": run.estimate["leaves"][0]["sha256"], "to": "easel"}]
    assert record["approval"]["estimate"] == run.estimate["digest"] and record["approval"]["said"] == YES


def test_a_row_is_written_once(studio):
    run = made(studio, plan(studio))
    before = (run.folder / "manifest.json").read_bytes()

    again = start(studio, run.id)

    assert again["recorded"] == [] and again["files"] == [] and (run.folder / "manifest.json").read_bytes() == before


def test_generate_start_twice_with_one_yes_starts_each_job_once(studio):
    checked = check(studio, two(studio))
    run = checked["run"]["id"]

    first = start(studio, run, checked["estimate"])
    second = start(studio, run, checked["estimate"])
    corekit.work(studio.ws)
    third = start(studio, run, checked["estimate"])

    ids = [job["id"] for job in first["started"]]
    assert len(ids) == 2 and second["ok"] and second["started"] == [] and third["ok"] and third["started"] == []
    assert second["did"] == f"generate: this yes already started {', '.join(ids)}; nothing new was sent"
    assert len(studio.easel.sent) == 2 and len(list((studio.ws.root / "runs" / run / "jobs").glob("j_*.json"))) == 2
    assert len([held for held in studio.ws.host.held if held[0] in ids]) == 2, "the money of each job is held once"
    assert second["estimate"]["digest"] == checked["estimate"]["digest"] and second["estimate"]["to_pay_usd"] == 0
    assert third["recorded"] == ["bg-r1-a", "side-r1-a"]


def test_a_yes_for_another_estimate_pays_nothing(studio):
    checked = check(studio, plan(studio))

    out = start(studio, checked["run"]["id"], {"digest": "0000000000000000"})

    assert not out["ok"] and out["errors"][0]["class"] == "approval" and out["errors"][0]["allowed"] == [checked["estimate"]["digest"]]
    assert studio.easel.sent == [] and studio.ws.host.waiting == [] and stored(studio, checked["run"]["id"], "run.json")["takes"] == []


def test_a_ceiling_under_what_is_left_to_pay_pays_nothing_and_the_run_keeps_no_take(studio):
    checked = check(studio, plan(studio))

    out = tools.call(studio.ws, "generate", {"run": checked["run"]["id"], "approve": {
        "estimate": checked["estimate"]["digest"], "said": YES, "ceiling_usd": 0.01}})

    assert not out["ok"] and out["errors"][0]["field"] == "approve.ceiling_usd"
    assert stored(studio, checked["run"]["id"], "run.json")["takes"] == [] and studio.ws.host.waiting == []


# --- what changed after the yes ----------------------------------------------------------------------

def test_after_one_item_changes_the_old_yes_pays_nothing(studio):
    checked = check(studio, two(studio))
    run = checked["run"]["id"]

    changed = check(studio, with_item(two(studio), 0, seen="The red mug lies on its side."), run=run)
    out = start(studio, run, checked["estimate"])

    assert changed["ok"] and changed["run"]["id"] == run and changed["estimate"]["digest"] != checked["estimate"]["digest"]
    assert not out["ok"] and out["did"] == "generate: nothing spent; the yes names another estimate"
    assert out["errors"][0]["allowed"] == [changed["estimate"]["digest"]]
    assert studio.easel.sent == [] and studio.ws.host.waiting == []


def test_after_one_item_of_a_made_plan_changes_status_names_that_item_and_what_was_made_from_it_and_nothing_else(studio):
    run = made(studio, two(studio))
    assert status(studio, run.id)["stale"] == []

    changed = check(studio, with_item(two(studio), 0, seen="The red mug lies on its side."), run=run.id)
    refused = start(studio, run.id, run.estimate)
    seen = status(studio, run.id)

    assert not refused["ok"] and refused["errors"][0]["class"] == "approval" and len(studio.easel.sent) == 2
    assert seen["stale"] == changed["stale"] == [
        {"what": "bg", "why": "the item changed in the plan after its file was made"},
        {"what": "bg-r1-a", "why": "it was made from `bg` as it was before"}]
    assert {item["id"]: item["state"] for item in seen["items"]} == {"bg": "stale", "side": "made", "p1": "free", "p2": "free"}
    assert seen["estimate"]["to_pay_usd"] == 0.02 and [row["pays"] for row in seen["estimate"]["rows"]] == [True, False, False, False]
    assert seen["steps"]["generate"]["left"] == ["bg"] and seen["next"]["who"] == "person"


def test_a_new_yes_makes_only_the_changed_item_again_in_a_new_file(studio):
    run = made(studio, two(studio))
    first = (run.folder / "raw" / "bg-r1-a.png").read_bytes()
    studio.easel.picture = png((10, 200, 10), 16)
    changed = check(studio, with_item(two(studio), 0, seen="The red mug lies on its side."), run=run.id)

    paid = start(studio, run.id, changed["estimate"])
    corekit.work(studio.ws)
    done = start(studio, run.id)

    assert [job["item"] for job in paid["started"]] == ["bg"] and len(studio.easel.sent) == 3
    assert (run.folder / "raw" / "bg-r1-a.png").read_bytes() == first, "no file that a model made is written over"
    assert (run.folder / "raw" / "bg-r2-a.png").read_bytes() == studio.easel.picture
    assert [row["id"] for row in stored(studio, run.id, "manifest.json")["rows"]] == ["bg-r1-a", "side-r1-a", "bg-r2-a"]
    assert done["stale"] == [] and done["steps"]["generate"]["state"] == "done"
    assert done["next"]["tool"] == "render" and done["next"]["args"] == {"action": "build", "run": run.id}


def test_an_item_that_is_changed_back_is_not_paid_again(studio):
    run = made(studio, plan(studio))
    check(studio, with_item(plan(studio), 0, seen="The red mug lies on its side."), run=run.id)

    back = check(studio, plan(studio), run=run.id)

    assert back["stale"] == [] and back["estimate"]["to_pay_usd"] == 0 and back["estimate"]["digest"] == run.estimate["digest"]
    assert back["next"]["tool"] == "render" and back["next"]["args"]["action"] == "build", "nothing is left to pay: the finished files come next"


def test_an_item_that_is_changed_back_after_it_was_made_again_takes_its_first_file_again(studio):
    run = made(studio, plan(studio))
    changed = check(studio, with_item(plan(studio), 0, seen="The red mug lies on its side."), run=run.id)
    start(studio, run.id, changed["estimate"])
    corekit.work(studio.ws)
    start(studio, run.id)

    back = check(studio, plan(studio), run=run.id)

    assert back["estimate"]["to_pay_usd"] == 0 and back["stale"] == [] and len(studio.easel.sent) == 2
    seen = status(studio, run.id)
    assert seen["items"][0]["row"] == "bg-r1-a" and seen["items"][0]["rows"] == ["bg-r1-a", "bg-r2-a"]
    assert seen["next"]["tool"] == "render" and seen["next"]["args"] == {"action": "build", "run": run.id}


def test_a_new_sheet_of_an_asset_makes_the_picture_stale_and_names_the_asset(studio):
    run = made(studio, two(studio))
    draw(studio, {"asset": "mug", "signature": "matt blue enamel"})
    approve(studio, "mug")

    seen = status(studio, run.id)

    assert seen["stale"] == [{"what": "bg", "why": "mug changed on the board after its file was made"},
                             {"what": "bg-r1-a", "why": "it was made from `bg` as it was before"},
                             {"what": "estimate", "why": "the plan, a price or the board changed after the estimate was shown"}]
    assert {item["id"]: item["state"] for item in seen["items"]}["side"] == "made" and seen["estimate"]["to_pay_usd"] == 0.02


def test_a_style_that_is_approved_again_after_it_changed_makes_every_picture_stale_and_names_the_style(studio):
    run = made(studio, plan(studio, items=[{"id": "side", "job": "image", "shape": "1:1", "seen": "An empty kitchen shelf."},
                                           {"id": "p1", "job": "panel", "refs": ["side"]}]))
    studio.style.write_text(studio.style.read_text().replace("felt", "tin"))
    style = tools.call(studio.ws, "style", {"action": "show", "board": studio.board})["items"][0]
    assert tools.call(studio.ws, "style", {"action": "decide", "board": studio.board, "item": "style", "decision": "approve",
                                           "seen": style["seen"], "said": "neka bude lim"})["ok"]

    seen = status(studio, run.id)

    assert seen["stale"][:2] == [{"what": "side", "why": "the board's style changed after its file was made"},
                                 {"what": "side-r1-a", "why": "it was made from `side` as it was before"}]
    assert "cut from tin" in start(studio, run.id)["prompts"]["side"]


def test_a_raw_file_that_is_gone_breaks_nothing_and_is_made_again_only_with_a_new_yes(studio):
    checked = check(studio, two(studio))
    run = checked["run"]["id"]
    start(studio, run, checked["estimate"])
    corekit.work(studio.ws)
    raw = studio.ws.root / "runs" / run / "raw"
    (raw / "bg-r1-a.png").unlink()            # gone before its row was written
    first = start(studio, run, checked["estimate"])
    (raw / "side-r1-a.png").unlink()          # gone after its row was written
    seen = status(studio, run)

    assert first["ok"] is False and first["recorded"] == ["side-r1-a"] and first["errors"][0]["class"] == "approval"
    assert len(studio.easel.sent) == 2, "the old yes makes nothing again"
    assert {item["id"]: item["state"] for item in seen["items"]} == {"bg": "to pay", "side": "stale", "p1": "free", "p2": "free"}
    assert {"what": "side", "why": "its file is gone from the workspace"} in seen["stale"]
    assert [row["take"] for row in seen["estimate"]["rows"][:2]] == ["r2-a", "r2-a"] and seen["estimate"]["to_pay_usd"] == 0.04
    assert seen["next"]["who"] == "person" and seen["next"]["tool"] == "generate"


def test_a_changed_price_changes_the_estimate_and_the_old_yes_pays_nothing(studio):
    checked = check(studio, plan(studio))
    studio.registry.write_text(studio.registry.read_text().replace("usd_per_image: 0.02", "usd_per_image: 0.05"))

    out = start(studio, checked["run"]["id"], checked["estimate"])
    seen = status(studio, checked["run"]["id"])

    assert not out["ok"] and out["errors"][0]["class"] == "approval" and out["estimate"]["to_pay_usd"] == 0.05
    assert studio.easel.sent == []
    assert seen["stale"] == [], "generate start wrote the estimate as it is now into the state of the run"


def test_a_price_that_changed_after_the_estimate_was_shown_makes_the_estimate_stale(studio):
    checked = check(studio, plan(studio))
    studio.registry.write_text(studio.registry.read_text().replace("usd_per_image: 0.02", "usd_per_image: 0.05"))

    seen = status(studio, checked["run"]["id"])

    assert seen["stale"] == [{"what": "estimate", "why": "the plan, a price or the board changed after the estimate was shown"}]
    assert seen["estimate"]["to_pay_usd"] == 0.05 and stored(studio, checked["run"]["id"], "run.json")["estimate"]["to_pay_usd"] == 0.02


def test_an_asset_that_changes_after_its_picture_was_made_stops_the_run_at_the_board(studio):
    run = made(studio, plan(studio))
    reworded(studio, "mug", signature="matt blue enamel")

    seen = status(studio, run.id)
    out = start(studio, run.id, run.estimate)

    assert seen["ok"] and seen["steps"]["plan"]["state"] == "failed" and seen["problems"][0]["class"] == "missing"
    assert seen["stale"][0]["what"] == "plan" and seen["next"]["tool"] == "style" and seen["next"]["args"]["action"] == "show"
    assert not out["ok"] and out["errors"][0]["asset"] == "mug" and len(studio.easel.sent) == 1


# --- a no, and an answer that was lost ---------------------------------------------------------------

def test_a_no_of_the_provider_is_shown_and_asking_again_is_a_new_estimate(studio):
    checked = check(studio, plan(studio))
    run = checked["run"]["id"]
    studio.easel.refuse = "The request shows a trademark."
    start(studio, run, checked["estimate"])
    corekit.work(studio.ws)

    seen = status(studio, run)
    again = start(studio, run, checked["estimate"])

    assert seen["next"]["who"] == "person" and "was not made (refused). easel said: The request shows a trademark." in seen["next"]["ask"]
    assert seen["estimate"]["digest"] != checked["estimate"]["digest"] and seen["estimate"]["rows"][0]["take"] == "r2-a"
    assert not again["ok"] and again["errors"][0]["class"] == "approval", "the yes of a refused job is used up"
    studio.easel.refuse = None
    paid = start(studio, run, seen["estimate"])
    corekit.work(studio.ws)
    done = start(studio, run)
    assert paid["ok"] and done["recorded"] == ["bg-r2-a"] and done["money"]["spent_usd"] == 0.02


def test_a_lost_answer_leaves_the_job_uncertain_and_nothing_is_sent_again(studio):
    checked = check(studio, plan(studio))
    run = checked["run"]["id"]
    studio.easel.lose = TimeoutError("no answer")
    job = start(studio, run, checked["estimate"])["started"][0]["id"]
    corekit.work(studio.ws)

    seen = status(studio, run)
    again = start(studio, run, checked["estimate"])

    assert seen["items"][0]["state"] == "uncertain" and seen["money"]["uncertain_usd"] == 0.02
    assert seen["next"]["who"] == "person" and seen["next"]["tool"] == "job" and seen["next"]["args"] == {"action": "settle", "job": job}
    assert again["ok"] and again["started"] == [] and len(studio.easel.sent) == 1 and studio.ws.host.waiting == []


# --- the three files, and what status says from them ---------------------------------------------------

def test_the_plan_the_state_and_the_manifest_each_name_their_version_and_pass_their_schema(studio):
    run = made(studio, two(studio))

    plan_, state, manifest = (stored(studio, run.id, name) for name in ("plan.json", "run.json", "manifest.json"))

    assert plan_["version"] == files.PLAN_VERSION and state["version"] == files.RUN_VERSION
    assert manifest["version"] == files.MANIFEST_VERSION
    assert shape.faults(plan_, files.PLAN) == [] and all(shape.faults(item, files.ITEMS[item["job"]]) == [] for item in plan_["items"])
    assert shape.faults(state, files.RUN) == [] and shape.faults(manifest, files.MANIFEST) == []
    assert len(state["takes"]) == len(manifest["rows"]) == 2 and state["estimate"]["to_pay_usd"] == 0


@pytest.mark.parametrize("name", ["plan.json", "run.json", "manifest.json"])
def test_a_stored_file_of_another_version_is_refused_by_its_version(studio, name):
    run = made(studio, plan(studio))
    path = run.folder / name
    path.write_text(json.dumps({**json.loads(path.read_text()), "version": 2}))

    for out in (status(studio, run.id), start(studio, run.id, run.estimate)):
        assert not out["ok"] and out["errors"][0]["class"] == "version" and out["errors"][0]["field"] == f"runs/{run.id}/{name}"
    assert len(studio.easel.sent) == 1


def test_a_manifest_that_fails_its_schema_is_not_written(studio):
    with pytest.raises(ValueError, match="fails its check"):
        files.save_manifest(studio.ws, "r_00000000", {"version": 1, "rows": [{"id": "bg-r1-a"}]})
    with pytest.raises(ValueError, match="fails its check"):
        files.save_run(studio.ws, {"version": 1, "id": "r_00000000", "estimate": {}, "takes": [], "by": "local", "at": "now"})


def test_status_of_the_workspace_lists_the_runs_with_their_money(studio):
    run = made(studio, plan(studio))

    out = tools.call(studio.ws, "context", {})

    assert out["did"] == "context: 0 account(s), 1 board(s), 1 run(s)" and [row["id"] for row in out["runs"]] == [run.id]
    assert out["runs"][0]["steps"]["generate"]["state"] == "done" and out["runs"][0]["money"]["spent_usd"] == 0.02
    assert out["money"]["spent_usd"] == 0.04, "the sheet of the board and the picture of the run"


def test_with_several_runs_the_workspace_names_the_first_step_that_waits_and_never_itself(studio):
    tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "kettle", "kind": KIND})   # the board is at rest below
    draw(studio, KETTLE)
    approve(studio, "kettle")
    done = made(studio, plan(studio))
    waiting = check(studio, with_item(plan(studio), 0, seen="The red mug lies on its side."))

    out = tools.call(studio.ws, "context", {})
    first = sorted([done.id, waiting["run"]["id"]])[0]
    step = status(studio, first)["next"]
    made(studio, with_item(plan(studio), 0, seen="The red mug hangs on a hook."))
    start(studio, waiting["run"]["id"], waiting["estimate"])
    corekit.work(studio.ws)
    start(studio, waiting["run"]["id"])
    rest = tools.call(studio.ws, "context", {})

    assert len(out["runs"]) == 2 and out["next"] == step, "the first run that waits, by its id"
    assert out["next"]["tool"] in ("render", "generate") and out["next"]["args"]["run"] == first
    assert done.id in [row["id"] for row in out["runs"]]
    assert rest["next"]["tool"] == "render", "every picture is made: a run's finished files wait, and the call is never `context`"


def test_a_run_that_does_not_exist_is_refused(studio):
    for name, args in (("context", {"run": "r_00000000"}), ("generate", {"run": "r_00000000"}),
                       ("plan", {"action": "check", "plan": plan(studio), "run": "r_00000000"})):
        out = tools.call(studio.ws, name, args)
        assert not out["ok"] and out["errors"][0]["class"] == "reference" and out["errors"][0]["field"] == "run"
    assert not (studio.ws.root / "runs").exists()


def test_a_process_that_knows_only_the_workspace_takes_a_run_to_its_end_by_following_next(studio, monkeypatch):
    said = {"approve.said": YES}
    corekit.press(monkeypatch)
    out = check(studio, plan(studio))
    calls = ["plan"]
    for _ in range(8):
        (listed,) = tools.call(studio.ws, "context", {})["runs"]   # a new process: it asks where the work stands
        step = listed["next"]
        assert step == out["next"] == status(studio, listed["id"])["next"]
        if step.get("tool") == "verdict":   # the last stop: a person looks at the finished file
            break
        args = json.loads(json.dumps(step["args"]))
        for field in step["fill"]:
            args[field.split(".")[0]][field.split(".")[1]] = said[field]
        if step["tool"] == "job" and args.get("action") == "wait":
            corekit.work(studio.ws)   # the worker ends its job while the client waits
        out = tools.call(studio.ws, step["tool"], args)
        calls.append(step["tool"])

    assert calls == ["plan", "generate", "job", "render", "render"]
    assert out["next"]["who"] == "person" and out["next"]["fill"] == ["status", "said", "ratings"] and len(studio.easel.sent) == 1


# --- over MCP ---------------------------------------------------------------------------------------

def test_over_mcp_the_plan_arrives_as_an_argument_and_the_core_writes_the_file(studio):
    good = plan(studio)

    async def ask():
        async with Client(core_mcp.server(studio.ws)) as client:
            result = await client.call_tool("plan", {"action": "check", "plan": good})
            return json.loads(result.content[0].text), result.is_error
    out, is_error = anyio.run(ask)

    assert out["ok"] and not is_error
    assert stored(studio, out["run"]["id"], "plan.json") == good
    assert stored(studio, out["run"]["id"], "run.json")["estimate"] == out["estimate"]


# --- what the platform ships ---------------------------------------------------------------------------

def test_the_example_plan_of_each_shipped_format_passes_the_check(tmp_path, monkeypatch):
    """The text of a format is what the writer of a plan reads: its own example must pass."""
    easel = corekit.easel(monkeypatch, tmp_path / "registry", corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})["board"]["id"]
    s = SimpleNamespace(ws=ws, board=board, easel=easel)
    draw(s, {**MUG, "kind": "prop"})
    approve(s, "mug")
    kept = tools.call(ws, "cast", {"action": "keep", "board": board, "asset": "logo", "file": corekit.put(tmp_path / "in", "logo.svg", corekit.LOGO),
                                   "name": "The mark", "what": "a red bar", "rights": "mine"})
    assert kept["ok"], kept["errors"]
    assert data.formats(), "the platform ships a format"
    for name in data.formats():
        example = json.loads(re.search(r"```json\n(.*?)```", data.format(name)["body"], re.S).group(1))
        for asset in sorted({a for item in example["items"] for a in item.get("assets", ())} - {"mug", "logo"}):   # each asset that it names
            draw(s, {**MUG, "asset": asset, "kind": "prop", "name": asset.title()})
            approve(s, asset)

        out = tools.call(ws, "plan", {"action": "check", "plan": {**example, "board": board}})

        assert out["ok"], (name, out["errors"])
        assert example["format"] == name and out["estimate"]["rows"][0]["leaves"], "the example binds the sheet of its asset"


def test_a_picture_is_measured_from_its_bytes():
    jpeg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(9) + b"\xff\xdb\x00\x04\x00\x00" + b"\xff\xc0\x00\x11\x08\x00\x30\x00\x40" + bytes(12)
    lossless = b"RIFF\x24\x00\x00\x00WEBPVP8L\x0a\x00\x00\x00\x2f" + (63 | (31 << 14)).to_bytes(4, "little") + bytes(8)

    assert media.size(png(size=16)) == (16, 16)
    assert media.size(jpeg) == (64, 48)
    assert media.size(lossless) == (64, 32)
    assert media.size(corekit.HEIC) is None and media.size(b"words") is None and media.size(png()[:20]) is None


# --- errors that send an agent the right way (fix 03) ----------------------------------------------------

def test_an_image_item_that_names_an_exact_file_gets_the_true_fix_and_next_reaches_a_call_that_passes(studio, tmp_path):
    """It was told to draw the logo with `board_draw`, which refuses an exact file (audit, defect 20)."""
    from core import files, status
    kept = tools.call(studio.ws, "cast", {"action": "keep", "board": studio.board, "asset": "logo", "file": corekit.put(tmp_path / "in", "logo.svg", corekit.LOGO),
                                          "name": "The mark", "what": "a red bar", "rights": "mine"})
    assert kept["ok"], kept["errors"]
    asset_rec = files.asset(studio.ws, studio.board, "logo")
    legacy_svg = {k: v for k, v in asset_rec.items() if k not in ("svg_file", "svg_sha256")}
    legacy_svg.update({"file": asset_rec["svg_file"], "sha256": asset_rec["svg_sha256"]})
    files.save_asset(studio.ws, studio.board, legacy_svg)
    board_rec = files.board(studio.ws, studio.board)
    board_rec["decisions"][-1]["seen"] = status.exact_seen(studio.ws, studio.board, legacy_svg)
    files.save_board(studio.ws, board_rec)

    out = check(studio, with_item(plan(studio), 0, assets=["mug", "logo"]))

    (error,) = out["errors"]
    assert (error["field"], error["got"], error["item"]) == ("items[0].assets[1]", "logo", "bg") and "step" not in error
    assert "Remove `logo` from `items[0].assets`" in error["fix"] and "board_draw" not in error["fix"]
    step = out["next"]
    assert (step["who"], step["tool"], step["fill"]) == ("agent", "plan", ["plan"]) and step["args"] == {"action": "check"}

    repaired = with_item(plan(studio), 0, assets=["mug"])   # what the fix says, and nothing else
    followed = tools.call(studio.ws, step["tool"], {**step["args"], "plan": repaired})
    assert followed["ok"], followed["errors"]


def test_one_item_with_two_faults_of_its_model_gets_both_in_one_round(studio):
    for name in ("kettle", "jug"):
        draw(studio, {**KETTLE, "asset": name})
        approve(studio, name)

    out = check(studio, with_item(plan(studio), 0, shape="16:9", assets=["mug", "kettle", "jug"]))

    assert [(e["class"], e["field"]) for e in out["errors"]] == [("model", "items[0].shape"), ("model", "items[0].assets")]
    assert check(studio, with_item(plan(studio), 0, shape="1:1", assets=["mug", "kettle"]))["ok"], "the two fixes together pass"
