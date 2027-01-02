"""One clip from a checked plan: `plan check` holds a clip to what its video model makes, the
kinds of job are made in their one order, a clip that starts on a still waits for the person's
pick of it, a no of the provider is shown in its own words, the manifest row of a clip holds its
measured length, and the same yes never starts a clip twice. Every provider here is made up."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
import yaml

from core import data, files, jobs, media, prompt, tools
from tests import corekit
from tests.corekit import FIGURE, FILM, KIND

MARA = {"asset": "mara", "kind": FIGURE, "name": "Mara", "what": "woman, late twenties", "real": False,
        "signature": "a short copper bob and round green glasses"}
SHOP = {"asset": "shop", "kind": KIND, "name": "Mara's shop", "what": "small corner shop",
        "signature": "a green tiled counter and one tall arched window"}
SHOTS = [{"seconds": 6, "seen": "Mara opens the door of Mara's shop.", "camera": "slow push in"},
         {"seconds": 8, "seen": "Mara walks along the counter."},
         {"seconds": 6, "seen": "Mara looks out of the window.", "camera": "slow pull back."}]
YES = "da, snimi (yes, do it)"


def draw(s, asset: dict) -> None:
    estimate = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, **asset})["estimate"]
    out = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": asset["asset"],
                                    "approve": {"estimate": estimate["digest"], "said": YES}})
    assert out["ok"], out["errors"]
    corekit.work(s.ws)
    item = next(i for i in tools.call(s.ws, "style", {"action": "show", "board": s.board})["items"] if i["id"] == asset["asset"])
    out = tools.call(s.ws, "style", {"action": "decide", "board": s.board, "item": asset["asset"], "decision": "approve",
                                     "seen": item["candidates"][-1]["seen"], "said": "to je to"})
    assert out["ok"], out["errors"]


TRIED = "faces: any, first_frame: {pictures: false, faces: any}"   # a record after the short test: the model takes a figure's sheet
UNTRIED = "faces: untested, first_frame: {pictures: false, faces: untested}"   # the record of the made-up clip model as it ships


@pytest.fixture
def set_(tmp_path, monkeypatch):
    """A board in a made-up style with an approved figure (Mara, whose layout shows people) and
    an approved place, and a made-up provider of pictures and clips. The record of the clip
    model says that it takes a figure's sheet: the short test of that is behind it."""
    return _set(tmp_path, monkeypatch, TRIED)


@pytest.fixture
def untried(tmp_path, monkeypatch):
    """The same board on a clip model of which nobody has tried a figure's sheet."""
    return _set(tmp_path, monkeypatch, UNTRIED)


def _set(tmp_path, monkeypatch, faces: str):
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    corekit.figure_layout(tmp_path / "packs")
    assert UNTRIED in corekit.REGISTRY
    easel = corekit.easel(monkeypatch, tmp_path / "registry", corekit.REGISTRY.replace(UNTRIED, faces).replace(   # a still of the figure binds its sheet, in a wide shape
        "takes: {text: {}, pictures: {max: 2}}", "takes: {text: {}, pictures: {max: 2}, faces: any}").replace(
        'makes: {sizes: {"1:1": 1024x1024}, format: png}', 'makes: {sizes: {"1:1": 1024x1024, "16:9": 1024x576}, format: png}'))
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Mara's shop"})["board"]["id"]
    s = SimpleNamespace(ws=ws, board=board, easel=easel, registry=tmp_path / "registry" / "models.yaml")
    draw(s, MARA)
    draw(s, SHOP)
    s.sheets = {name: f"boards/{board}/assets/{name}/default-r1-a.png" for name in ("mara", "shop")}
    easel.sent.clear()
    easel.fetched.clear()
    return s


def clip(**changed) -> dict:
    return {"id": "walk", "job": "video", "seconds": 20, "shape": "16:9", "resolution": "720p", "assets": ["mara", "shop"],
            "shots": SHOTS, **changed}


def plan(s, *items) -> dict:
    return {"version": 1, "kind": "video", "format": FILM, "board": s.board, "sizes": ["1280x720"], "items": list(items or [clip()])}


def still(**changed) -> dict:
    return {"id": "first", "job": "image", "shape": "16:9", "assets": ["mara", "shop"], "takes": 2, "pick": True,
            "seen": "Mara stands at the door of Mara's shop.", **changed}


def check(s, plan_: dict, **more) -> dict:
    return tools.call(s.ws, "plan", {"action": "check", "plan": plan_, **more})


def start(s, run: str, estimate: str | None = None, **more) -> dict:
    return tools.call(s.ws, "generate", {"run": run, **({"approve": {"estimate": estimate, "said": YES}} if estimate else {}), **more})


def spent(s) -> int:
    return len(list(s.ws.root.glob("runs/*/jobs/*.json")))


def wait_all(s) -> None:
    corekit.work(s.ws)


# --- the plan check ---------------------------------------------------------------------------------

def test_a_clip_of_several_shots_that_names_a_figure_and_a_place_passes_with_its_estimate(untried):
    set_ = untried
    out = check(set_, plan(set_))

    assert out["ok"], out["errors"]
    estimate = out["estimate"]
    assert estimate["total_usd"] == estimate["to_pay_usd"] == 5.0, "20 s at 720p, at the made-up record's price"
    (row,) = estimate["rows"]
    assert (row["item"], row["kind"], row["model"], row["pays"], row["waits"]) == ("walk", "video", "loom-1", True, None)
    assert row["leaves"] == [set_.sheets["mara"], set_.sheets["shop"]], "both sheets go as references, in the order of the plan"
    prompt = out["prompts"]["walk"]
    assert prompt.startswith("Image 1 shows Mara from three sides. Image 2 shows Mara's shop from three sides.")
    assert "Shot 1, 0 to 6 s: Mara opens the door of Mara's shop. Camera: slow push in.\n" in prompt
    assert "Shot 3, 14 to 20 s: Mara looks out of the window. Camera: slow pull back.\n" in prompt
    assert "Mara, woman, late twenties, with a short copper bob and round green glasses." in prompt
    assert any("Nobody has tried a picture of a face as a reference on loom-1" in w for w in out["warnings"]), \
        "a figure's sheet shows a face, and the record says that nobody tried one: a warning, not a refusal"
    assert set_.easel.sent == [] and spent(set_) == 0


def test_a_clip_longer_than_the_model_makes_is_refused_with_the_lengths_and_the_fix(set_):
    long = [{"seconds": 15, "seen": "Mara waits."}, {"seconds": 15, "seen": "Mara leaves."}]

    out = check(set_, plan(set_, clip(seconds=30, shots=long)))

    assert not out["ok"]
    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"], error["item"]) == ("model", "items[0].seconds", 30, "walk")
    assert error["allowed"] == [4, 5, 6, 8, 10, 20] and error["source"] == "registry: loom-1"
    assert "4 s, 5 s, 6 s, 8 s, 10 s, 20 s" in error["rule"] and "split" not in error["fix"], "the format holds one clip"
    assert set_.easel.sent == [] and spent(set_) == 0 and not list(set_.ws.root.glob("runs/*"))


def test_a_clip_with_more_references_than_the_model_takes_is_refused_with_the_number_it_takes(set_):
    record = yaml.safe_load(set_.registry.read_text())
    record["models"]["loom-1"]["takes"]["pictures"]["max"] = 1
    set_.registry.write_text(yaml.safe_dump(record))

    out = check(set_, plan(set_))

    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"], error["allowed"]) == ("model", "items[0].assets", 2, [0, 1])
    assert "at most 1 picture" in error["rule"] and "name fewer assets" in error["fix"]
    assert set_.easel.sent == [] and spent(set_) == 0


def test_a_quality_that_the_model_does_not_render_and_shots_that_do_not_fill_the_clip_are_refused(set_):
    out = check(set_, plan(set_, clip(resolution="4k")))
    (error,) = out["errors"]
    assert (error["class"], error["field"], error["allowed"]) == ("model", "items[0].resolution", ["480p", "720p"])

    out = check(set_, plan(set_, clip(shots=SHOTS[:2])))
    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"]) == ("shape", "items[0].shots", 14)
    assert "add up to 20" in error["fix"]


def test_a_clip_with_speech_is_refused_by_its_shape(set_):
    talks = [{**SHOTS[0], "words": [{"who": "mara", "text": "Dobro jutro."}]}, *SHOTS[1:]]

    out = check(set_, plan(set_, clip(shots=talks)))

    assert [(e["class"], e["field"]) for e in out["errors"]] == [("shape", "items[0].shots[0].words")]


def test_a_frame_names_an_image_item_and_a_model_takes_a_frame_or_references_never_both(set_):
    out = check(set_, plan(set_, clip(frame="nowhere")))
    assert [(e["class"], e["field"]) for e in out["errors"]] == [("reference", "items[0].frame")]
    out = check(set_, plan(set_, still(pick=False), clip(frame="first")))
    assert [(e["class"], e["field"], e["rule"]) for e in out["errors"]] == \
        [("reference", "items[1].frame", "a clip starts on the take of a still that a person picks")]
    out = check(set_, plan(set_, still(shape="1:1"), clip(frame="first")))
    assert [(e["field"], e["got"], e["allowed"]) for e in out["errors"]] == [("items[1].frame", "1:1", ["16:9"])], \
        "a clip keeps the shape of the still that it starts on"

    record = yaml.safe_load(set_.registry.read_text())
    record["models"]["loom-1"]["takes"]["first_frame"] = {"pictures": True, "faces": "untested"}
    set_.registry.write_text(yaml.safe_dump(record))
    out = check(set_, plan(set_, still(), clip(frame="first")))
    assert out["ok"], out["errors"]
    video = next(row for row in out["estimate"]["rows"] if row["item"] == "walk")
    assert video["leaves"] == [set_.sheets["mara"], set_.sheets["shop"]], "a model that takes both binds the sheets beside the frame"

    del record["models"]["loom-1"]["takes"]["first_frame"]
    set_.registry.write_text(yaml.safe_dump(record))
    out = check(set_, plan(set_, still(), clip(frame="first")))
    (error,) = out["errors"]
    assert (error["class"], error["field"]) == ("model", "items[1].frame")


def jpeg(width: int, height: int) -> bytes:
    import cv2
    import numpy as np
    return cv2.imencode(".jpg", np.full((height, width, 3), 128, np.uint8))[1].tobytes()


def test_a_clip_may_start_on_a_photo_of_the_account_which_leaves_with_it_and_keeps_its_own_look(set_):
    record = yaml.safe_load(set_.registry.read_text())
    record["models"]["loom-1"]["prompt"]["video_syntax"] = {"single_shot": "prose", "photo_frame_cue": "Keep the photo."}
    set_.registry.write_text(yaml.safe_dump(record))
    (set_.ws.root / "inbox").mkdir()
    for name, size in {"bay.jpg": (1280, 720), "small.jpg": (960, 540), "square.jpg": (1000, 1000)}.items():
        (set_.ws.root / "inbox" / name).write_bytes(jpeg(*size))
    glide = [{"seconds": 5, "seen": "The marina, seen from above.", "camera": "slow glide forward"}]

    def from_(frame):
        return {k: v for k, v in clip(seconds=5, shots=glide, frame=frame).items() if k != "assets"}

    out = check(set_, plan(set_, from_("inbox/bay.jpg")))
    assert out["ok"], out["errors"]
    (row,) = out["estimate"]["rows"]
    assert row["pays"] and row["waits"] is None and row["leaves"] == ["inbox/bay.jpg"], \
        "a photo needs no pick: it is priced and paid with the clip, and it leaves with it"
    look = out["prompts"]["walk"]
    out = check(set_, plan(set_, {k: v for k, v in from_(None).items() if k != "frame"}))
    words = out["prompts"]["walk"]
    style_block = words.split("\n\n")[-1]
    assert style_block and style_block not in look, "the photo holds the look: the style's words do not paint it over"
    assert look.startswith("Single continuous take") and look.endswith("Keep the photo.")

    for frame, error in {"inbox/small.jpg": ("model", "a photo that a clip starts on is at least 720 px on its short side"),
                         "inbox/square.jpg": ("model", "a clip keeps the shape of the photo that it starts on"),
                         "inbox/none.jpg": ("reference", "`frame` names a whole photo in the account's folder: JPEG, PNG or WebP")
                         }.items():
        out = check(set_, plan(set_, from_(frame)))
        assert [(e["class"], e["field"], e["rule"]) for e in out["errors"]] == [(error[0], "items[0].frame", error[1])], frame
    out = check(set_, plan(set_, from_("../bay.jpg")))
    assert ("shape", "items[0].frame") in [(e["class"], e["field"]) for e in out["errors"]], "a photo stays in the folder"

    out = check(set_, plan(set_, from_("inbox/bay.jpg")))
    out = start(set_, out["run"]["id"], out["estimate"]["digest"])
    assert out["ok"] and [job["kind"] for job in out["started"]] == ["video"]
    wait_all(set_)
    (sent,) = [r for r in set_.easel.sent if "duration" in r]
    assert sent["first_frame"]["file"] == "inbox/bay.jpg" and sent["references"] == []

    (set_.ws.root / "inbox" / "bay.jpg").write_bytes(jpeg(1920, 1080))
    out = check(set_, plan(set_, from_("inbox/bay.jpg")))
    assert out["estimate"]["rows"][0]["pays"], "another photo at the same path is another clip"


def test_skin_cues_and_the_face_lock_go_only_where_a_person_may_be(set_, monkeypatch):
    """In a photographic style, a still of a place and a clip that starts on it take neither the
    model's skin cues nor its face lock. A still with a figure takes both; the lock binds her sheet only."""
    record = yaml.safe_load(set_.registry.read_text())
    for model in ("easel-1", "loom-1"):
        record["models"][model]["prompt"].update({"realism_cues": ["Visible skin pores."], "reference_lock": "{shows}. Keep the face"})
    set_.registry.write_text(yaml.safe_dump(record))
    monkeypatch.setattr(prompt, "is_photographic", lambda style, meta=None: True)
    glide = [{"seconds": 5, "seen": "The counter, seen from the door.", "camera": "slow glide forward"}]
    walk = {k: v for k, v in clip(seconds=5, shots=glide, frame="place").items() if k != "assets"}

    out = check(set_, plan(set_, still(id="place", assets=["shop"], seen="The counter of Mara's shop at dusk."), still(), walk))
    assert out["ok"], out["errors"]
    words = out["prompts"]
    assert "pores" not in words["place"] and "Keep the face" not in words["place"]
    assert "pores" not in words["walk"], "the still that the clip starts on shows a place alone"
    assert words["first"].startswith("Image 1 shows Mara from three sides. Keep the face. Image 2 shows Mara's shop from three sides.")
    assert "Visible skin pores." in words["first"]


def test_a_clip_that_names_an_asset_that_no_person_approved_is_refused_with_the_step(set_):
    tools.call(set_.ws, "cast", {"action": "draw", "board": set_.board, "asset": "door", "kind": KIND, "name": "The door",
                                 "what": "green door", "signature": "a brass knob"})

    out = check(set_, plan(set_, clip(assets=["mara", "door"])))

    (error,) = out["errors"]
    assert (error["class"], error["field"], error["step"]["tool"], error["step"]["args"].get("action")) == (
        "missing", "items[0].assets[1]", "cast", "draw")
    assert (out["next"]["tool"], out["next"]["args"].get("action")) == ("cast", "draw")


# --- the registry and the adapter --------------------------------------------------------------------

def test_the_video_model_of_the_platform_is_one_record_that_says_what_it_takes_and_makes():
    registry = yaml.safe_load(data.REGISTRY.read_text())
    name = registry["tasks"]["clip.make"]["default"]
    record = registry["models"][name]

    assert registry["tasks"]["clip.make"]["kind"] == "video" and record["does"] == ["video"]
    assert record["takes"]["first_frame"]["pictures"] is False, "a first frame and references are refused in one request"
    assert record["takes"]["pictures"]["max"] == record["max_refs"], "the reference limit has one home"
    assert record["makes"]["seconds"] == record["durations"] and 20 in record["makes"]["seconds"]
    assert record["makes"]["resolutions"][0] == "480p" and set(record["makes"]["resolutions"]) <= set(record["usd_per_second"])
    assert record["takes"]["faces"] in ("untested", "any") or "faces" not in record["takes"]
    assert data.adapter({**record, "name": name}).__name__ == f"adapters.providers.{record['provider']}"


def test_the_estimate_of_the_real_video_model_is_its_list_price_by_the_second():
    """List price by the second for the default video model (`openclips-video`) and BYOK `seedance-2.5`."""
    name = data.task("clip.make")["default"]
    record, adapter = data.model(name), data.adapter(data.model(name))
    job = {"prompt": "Shot 1, 0 to 20 s: a walk.", "shape": "16:9", "seconds": 20, "resolution": "720p", "pictures": []}

    long = adapter.cost(record, adapter.prepare(record, job))
    short = adapter.cost(record, adapter.prepare(record, {**job, "seconds": 4, "resolution": "480p"}))

    assert long["basis"] == "list" and long["usd"] == round(record["usd_per_second"]["720p"] * 20, 4)
    assert short["basis"] == "list" and short["usd"] == round(record["usd_per_second"]["480p"] * 4, 4) and short["usd"] < long["usd"]
    byok = data.model("seedance-2.5")
    byok_adapter = data.adapter(byok)
    assert 4.0 <= byok_adapter.cost(byok, byok_adapter.prepare(byok, job))["usd"] <= 5.0
    assert byok_adapter.cost(byok, byok_adapter.prepare(byok, {**job, "seconds": 4, "resolution": "480p"}))["usd"] < 1.0


# --- the order of the kinds, and a still that a person picks ------------------------------------------

def test_a_clip_that_starts_on_a_still_waits_for_the_stills_and_for_the_persons_pick(set_):
    out = check(set_, plan(set_, clip(frame="first"), still()))   # the still is listed after the clip: the order of kinds holds
    assert out["ok"], out["errors"]
    run, estimate = out["run"]["id"], out["estimate"]
    video = next(row for row in estimate["rows"] if row["item"] == "walk")
    assert video["pays"] is False and "picks" in video["waits"] and video["leaves"] == [], \
        "the clip is priced, and no yes pays it before its frame is picked"
    assert estimate["to_pay_usd"] == 0.04, "two takes of the still"

    out = start(set_, run, estimate["digest"])
    assert out["ok"] and len(out["started"]) == 2 and {job["kind"] for job in out["started"]} == {"image"}
    wait_all(set_)
    out = start(set_, run)
    assert out["recorded"] == ["first-r1-a", "first-r1-b"]
    assert out["next"]["who"] == "person" and out["next"]["args"]["pick"] == {"item": "first"}
    assert "first-r1-a" in out["next"]["ask"] and "first-r1-b" in out["next"]["ask"]
    assert [r for r in set_.easel.sent if "duration" in r] == [], "no clip is sent before the pick"

    out = start(set_, run, estimate["digest"], pick={"item": "first", "row": "first-r9-a", "said": "ova"})
    assert not out["ok"] and out["errors"][0]["field"] == "pick.row" and out["errors"][0]["allowed"] == ["first-r1-a", "first-r1-b"]

    out = start(set_, run, pick={"item": "first", "row": "first-r1-b", "said": "ova druga"})
    assert out["ok"], out["errors"]
    picked = json.loads((set_.ws.root / "runs" / run / "run.json").read_text())["picks"]["first"]
    assert picked["row"] == "first-r1-b" and picked["said"] == "ova druga"
    frame = f"runs/{run}/raw/first-r1-b.png"
    video = next(row for row in out["estimate"]["rows"] if row["item"] == "walk")
    assert video["pays"] and video["leaves"] == [frame], "the picked still goes as the first frame, and no sheet beside it"
    assert out["estimate"]["digest"] != estimate["digest"] and out["next"]["who"] == "person"

    out = start(set_, run, estimate["digest"])
    assert not out["ok"] and out["errors"][0]["class"] == "approval", "the yes to the stills does not pay the clip"
    out = start(set_, run, out["estimate"]["digest"])
    (job,) = out["started"]
    assert job["kind"] == "video"
    wait_all(set_)
    (sent,) = [r for r in set_.easel.sent if "duration" in r]
    assert sent["first_frame"]["file"] == frame and sent["references"] == [] and sent["ratio"] == "adaptive"

    out = start(set_, run)
    row = next(row for row in json.loads((set_.ws.root / "runs" / run / "manifest.json").read_text())["rows"] if row["item"] == "walk")
    assert row["from"]["rows"] == ["first-r1-b"], "the clip's row says which still it was made from"
    assert out["next"]["tool"] == "verdict" and frame in out["next"]["ask"], "the person judges the clip beside its still"


def test_a_clip_of_a_later_kind_waits_for_the_pictures_and_the_same_yes_starts_it(set_):
    side = {"id": "side", "job": "image", "shape": "1:1", "seen": "An empty shelf."}
    out = check(set_, plan(set_, clip(), side))
    run, estimate = out["run"]["id"], out["estimate"]
    assert estimate["to_pay_usd"] == 5.02, "the same yes covers the picture and the clip"

    out = start(set_, run, estimate["digest"])
    assert [job["kind"] for job in out["started"]] == ["image"], "pictures are made before clips"
    assert "1 more wait" in out["did"]
    wait_all(set_)
    out = start(set_, run)
    assert out["next"]["who"] == "agent" and out["next"]["args"]["approve"] == {"estimate": estimate["digest"], "said": YES}, \
        "the person's yes covered the clip: the agent gives it again"

    out = tools.call(set_.ws, "generate", out["next"]["args"])
    assert [job["kind"] for job in out["started"]] == ["video"]
    wait_all(set_)
    assert len([r for r in set_.easel.sent if "duration" in r]) == 1


# --- a no of the provider -------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["refuse", "fail"])
def test_a_refused_sheet_is_shown_in_the_providers_words_with_the_choices_and_nothing_changes(set_, how):
    words = "InputImageSensitiveContentDetected.PrivacyInformation: the input image may contain real person"
    setattr(set_.easel, how, words)
    short = {**plan(set_, clip(seconds=4, resolution="480p", shots=[{"seconds": 4, "seen": "Mara waves."}])), "sizes": ["853x480"]}
    out = check(set_, short)
    run = out["run"]["id"]
    plan_before = (set_.ws.root / "runs" / run / "plan.json").read_bytes()
    registry_before = set_.registry.read_bytes()

    out = start(set_, run, out["estimate"]["digest"])
    wait_all(set_)
    out = tools.call(set_.ws, "context", {"run": run})

    job = corekit.job_json(set_.ws, _job(set_, run))
    assert job["state"] == ("refused" if how == "refuse" else "failed") and words in job["error"]
    step = out["next"]
    assert step["who"] == "person" and words in step["ask"], "the person sees the provider's own words"
    for choice in ("ask for the same again with a new yes", "another model", "start on a still", "`pick: true`", "Or stop"):
        assert choice in step["ask"]
    assert (set_.ws.root / "runs" / run / "plan.json").read_bytes() == plan_before, "the platform changes no words"
    assert set_.registry.read_bytes() == registry_before, "and no model"
    sent = len(set_.easel.sent)
    start(set_, run)
    wait_all(set_)
    assert len(set_.easel.sent) == sent, "nothing is asked again by itself"


def _job(s, run: str) -> str:
    (path,) = (s.ws.root / "runs" / run / "jobs").glob("j_*.json")
    return path.stem


# --- the row of the manifest, and the same yes twice ---------------------------------------------------

def test_the_row_of_a_clip_holds_its_measured_length_the_model_the_cost_and_what_it_was_made_from(set_):
    set_.easel.clip = corekit.mp4(seconds=20.04, width=1280, height=720)
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)

    out = start(set_, run)

    (row,) = json.loads((set_.ws.root / "runs" / run / "manifest.json").read_text())["rows"]
    assert (row["id"], row["job"], row["file"]) == ("walk-r1-a", "video", "raw/walk-r1-a.mp4")
    assert (row["seconds"], row["width"], row["height"]) == (20.04, 1280, 720)
    assert (row["model"], row["usd"]) == ("loom-1", 4.875), "the cost is the metered cost from the job's record (19.5 s)"
    assert set(row["from"]["assets"]) == {"mara", "shop"} and row["from"]["style"] and row["record"].startswith("jobs/j_")
    assert not files.shape.faults(json.loads((set_.ws.root / "runs" / run / "manifest.json").read_text()), files.MANIFEST)


def test_a_person_watches_the_clip_beside_its_sheets_and_their_words_are_its_verdict(set_):
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)
    step = start(set_, run)["next"]
    (row,) = json.loads((set_.ws.root / "runs" / run / "manifest.json").read_text())["rows"]

    assert step["who"] == "person" and step["tool"] == "verdict"
    assert step["args"] == {"run": run, "output": row["id"], "seen": row["sha256"]}
    assert f"runs/{run}/raw/walk-r1-a.mp4" in step["ask"] and set_.sheets["mara"] in step["ask"] and set_.sheets["shop"] in step["ask"]

    said = "Mara je ista, radnja je ista."
    out = tools.call(set_.ws, "verdict", {**step["args"], "status": "accepted", "said": said,
                                          "ratings": [{"part": "character", "rating": "good"}]})

    assert out["ok"], out["errors"]
    (verdict,) = json.loads((set_.ws.root / "runs" / run / "verdict.json").read_text())["verdicts"]
    assert (verdict["output"], verdict["seen"], verdict["said"], verdict["status"]) == (row["id"], row["sha256"], said, "accepted")
    assert out["next"]["who"] == "none" and "raw/walk-r1-a.mp4" in out["next"]["why"]
    wrong = tools.call(set_.ws, "verdict", {**step["args"], "seen": "0" * 64, "status": "accepted", "said": said})
    assert not wrong["ok"] and wrong["errors"][0]["field"] == "seen", "a verdict is bound to the file that the person saw"


def test_a_file_that_is_no_clip_fails_the_job_at_its_cost(set_):
    set_.easel.clip = corekit.png()
    out = check(set_, plan(set_))
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)

    job = corekit.job_json(set_.ws, _job(set_, run))
    assert job["state"] == "failed" and "no clip" in job["error"]


@pytest.mark.parametrize("cut", ["running", "collect", "submit"])
def test_the_same_yes_again_starts_no_clip_also_when_the_first_call_was_cut_off(set_, cut):
    out = check(set_, plan(set_))
    run, digest = out["run"]["id"], out["estimate"]["digest"]
    if cut == "running":
        set_.easel.running = 3   # the task still runs when the first worker and the next calls look
    else:
        set_.easel.die = cut     # the worker's process dies in the send, or while it fetches the clip
    start(set_, run, digest)
    with pytest.raises(corekit.Killed) if cut != "running" else _nothing():
        wait_all(set_)
    set_.ws.host.waiting.clear()
    set_.easel.die = None

    again = start(set_, run, digest)

    assert again["started"] == [] and len(set_.easel.sent) == 1, "the one request was sent once"
    job_id = _job(set_, run)
    if cut == "submit":   # the answer to the send was lost: it is never sent again
        next_step = tools.call(set_.ws, "context", {"run": run})["next"]
        assert corekit.job_json(set_.ws, job_id)["state"] == "sent" and (next_step["tool"], next_step["args"].get("action")) == ("job", "settle")
        tools.call(set_.ws, "job", {"action": "wait", "job": job_id, "wait_s": 0})
        assert corekit.job_json(set_.ws, job_id)["state"] == "uncertain"
    else:   # the saved job is asked again, and never sent again
        while corekit.job_json(set_.ws, job_id)["state"] != "done":
            jobs.run(set_.ws, job_id)
        start(set_, run, digest)
        assert len(json.loads((set_.ws.root / "runs" / run / "manifest.json").read_text())["rows"]) == 1
    assert len(set_.easel.sent) == 1 and spent(set_) == 1


class _nothing:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


# --- the measure of a clip -------------------------------------------------------------------------

def test_a_clip_is_measured_from_its_boxes_in_both_versions_of_its_head():
    assert media.measure(corekit.mp4(20.0, 1280, 720)) == {"seconds": 20.0, "width": 1280, "height": 720}
    assert media.measure(corekit.mp4(7.5, 720, 1280, wide=True)) == {"seconds": 7.5, "width": 720, "height": 1280}
    assert media.measure(corekit.png()) is None and media.measure(corekit.mp4()[:40]) is None
    assert media.clip(corekit.HEIC[:16]) is None, "a still picture in an ISO file is no clip"


# --- every fix of the clip's check is a step that the format allows (fix 03) -------------------------------

def _record(s, change) -> None:
    record = yaml.safe_load(s.registry.read_text())
    change(record["models"]["loom-1"])
    s.registry.write_text(yaml.safe_dump(record))


LONG = [{"seconds": 15, "seen": "Mara waits."}, {"seconds": 15, "seen": "Mara leaves."}]
NO_FACES = lambda model: model["takes"].pop("faces")   # noqa: E731
NO_FRAME = lambda model: model["takes"].pop("first_frame")   # noqa: E731
FEW = lambda model: model["takes"]["pictures"].update(max=1)   # noqa: E731
NO_FACE_FRAME = lambda model: model["takes"]["first_frame"].update(faces="no")   # noqa: E731


@pytest.mark.parametrize("label, record, items, says, repaired", [
    ("too long", None, lambda: [clip(seconds=30, shots=LONG)], "`items[0].seconds`", lambda: [clip()]),
    ("a quality it does not render", None, lambda: [clip(resolution="4k")], "720p", lambda: [clip()]),
    ("a shape it does not make", None, lambda: [clip(shape="9:21")], "16:9", lambda: [clip()]),
    ("more sheets than it binds", FEW, lambda: [clip()], "name fewer assets", lambda: [clip(assets=["mara"])]),
    ("a face it does not take", NO_FACES, lambda: [clip()], "set `items[0].frame` to its id",
     lambda: [still(), clip(frame="first")]),
    ("no first frame", NO_FRAME, lambda: [still(), clip(frame="first")], "Leave `frame` out", lambda: [clip()]),
    ("a face in the first frame", NO_FACE_FRAME, lambda: [still(), clip(frame="first")], "nobody in it",
     lambda: [still(assets=["shop"], seen="The door of Mara's shop."), clip(frame="first")]),
])
def test_each_fix_of_the_clips_check_names_a_step_of_the_format_and_following_it_passes(set_, label, record, items, says, repaired):
    """Two fixes named a step that the format refuses: a second clip in a format of one, and a
    figure drawn again from its words, which no plan can do (audit, defect 20)."""
    if record:
        _record(set_, record)

    out = check(set_, plan(set_, *items()))

    assert not out["ok"] and out["errors"], label
    for error in out["errors"]:
        assert "split" not in error["fix"] and "Draw the figure" not in error["fix"], (label, error["fix"])
    assert any(says in error["fix"] for error in out["errors"]), (label, [e["fix"] for e in out["errors"]])
    followed = check(set_, plan(set_, *repaired()))
    assert followed["ok"], (label, followed["errors"])


def test_a_face_that_neither_the_clip_nor_the_still_takes_is_told_to_leave_the_figure_out(set_):
    record = yaml.safe_load(set_.registry.read_text())
    del record["models"]["loom-1"]["takes"]["faces"]
    del record["models"]["easel-1"]["takes"]["faces"]   # the model that would draw the still takes no face either
    set_.registry.write_text(yaml.safe_dump(record))

    (error,) = check(set_, plan(set_))["errors"]

    assert "Remove `mara` from `items[0].assets`" in error["fix"] and "still" not in error["fix"]
    assert check(set_, plan(set_, clip(assets=["shop"])))["ok"], "following the fix passes"


def test_a_format_of_two_clips_is_told_that_a_long_clip_may_be_split(set_):
    folder = data.PACKS
    (folder / "formats" / "two-reels.md").write_text(
        "---\nformat: two-reels\nkind: video\ntitle: Two clips\nvideos: [1, 2]\nevidence: made up for a test\n---\nTwo clips.\n")
    long = {**plan(set_, clip(seconds=30, shots=LONG)), "format": "two-reels"}

    (error,) = check(set_, long)["errors"]
    assert "split the clip into two `video` items" in error["fix"]

    halves = [clip(id="one", seconds=10, shots=[{"seconds": 10, "seen": "Mara waits."}]),
              clip(id="two", seconds=20, shots=[{"seconds": 20, "seen": "Mara leaves."}])]
    assert check(set_, {**long, "items": halves})["ok"], "the split that the fix names passes"


@pytest.mark.parametrize("sizes, shape, resolution, size", [
    (["1080x1920"], "16:9", "720p", "1280x720"),
    (["1280x720", "1920x1080"], "16:9", "720p", "1280x720"),
    (["1280x720"], "1:1", "480p", "480x480"),
])
def test_the_sizes_of_a_video_plan_are_held_to_the_size_of_its_clip(set_, sizes, shape, resolution, size):
    out = check(set_, {**plan(set_, clip(shape=shape, resolution=resolution)), "sizes": sizes})

    assert not out["ok"]
    (error,) = out["errors"]
    assert error["class"] == "format" and error["field"].startswith("sizes") and size in error["fix"]
    assert check(set_, {**plan(set_, clip(shape=shape, resolution=resolution)), "sizes": [size]})["ok"]


# --- combined opening frame + Cast reference binding (#88) -------------------------------------------

def _enable_frame_as_ref(s, *, max_pictures: int | None = None, faces: str | None = None,
                         first_faces: str | None = None, reference_lock: str | None = None) -> None:
    record = yaml.safe_load(s.registry.read_text())
    loom = record["models"]["loom-1"]
    loom["takes"]["first_frame"]["as_reference_with_pictures"] = True
    if max_pictures is not None:
        loom["takes"]["pictures"]["max"] = max_pictures
    if faces is not None:
        loom["takes"]["faces"] = faces
    if first_faces is not None:
        loom["takes"]["first_frame"]["faces"] = first_faces
    if reference_lock is not None:
        loom["prompt"]["reference_lock"] = reference_lock
    s.registry.write_text(yaml.safe_dump(record))


def test_combined_picked_frame_and_assets_binds_frame_as_image_1_reference_on_capable_model(set_):
    _enable_frame_as_ref(set_, reference_lock="{shows}. Preserve exact facial structure and wardrobe")

    out = check(set_, plan(set_, still(), clip(frame="first")))
    assert out["ok"], out["errors"]
    run, estimate = out["run"]["id"], out["estimate"]
    words = out["prompts"]["walk"]
    assert words.startswith(
        "Image 1 is the opening frame of this clip: open directly on Image 1's exact framing, subjects, and light. "
        "Image 2 shows Mara from three sides. Preserve exact facial structure and wardrobe. "
        "Image 3 shows Mara's shop from three sides."
    )
    video = next(row for row in estimate["rows"] if row["item"] == "walk")
    assert video["pays"] is False and "picks" in video["waits"]

    out = start(set_, run, estimate["digest"])
    assert out["ok"] and {job["kind"] for job in out["started"]} == {"image"}
    wait_all(set_)
    start(set_, run)

    picked = start(set_, run, pick={"item": "first", "row": "first-r1-b", "said": "ova druga"})
    assert picked["ok"], picked["errors"]
    frame = f"runs/{run}/raw/first-r1-b.png"
    video = next(row for row in picked["estimate"]["rows"] if row["item"] == "walk")
    assert video["pays"] is True
    assert video["leaves"] == [frame, set_.sheets["mara"], set_.sheets["shop"]], \
        "picked opening frame leaves first as Image 1, followed by Cast sheets as Image 2..N"
    assert picked["estimate"]["digest"] != estimate["digest"]

    dispatched = start(set_, run, picked["estimate"]["digest"])
    assert dispatched["ok"] and [job["kind"] for job in dispatched["started"]] == ["video"]
    wait_all(set_)
    (sent,) = [r for r in set_.easel.sent if "duration" in r]
    assert "first_frame" not in sent, "no conflicting separate first_frame field when bound as unified reference"
    assert [ref["file"] for ref in sent["references"]] == [frame, set_.sheets["mara"], set_.sheets["shop"]]
    assert sent["ratio"] == "16:9"

    start(set_, run)
    row = next(r for r in json.loads((set_.ws.root / "runs" / run / "manifest.json").read_text())["rows"] if r["item"] == "walk")
    assert row["from"]["rows"] == ["first-r1-b"]
    assert set(row["from"]["assets"]) == {"mara", "shop"}


def test_frame_only_video_retains_pixel_locked_first_frame_even_when_as_reference_with_pictures_is_true(set_):
    _enable_frame_as_ref(set_)
    frame_only = {k: v for k, v in clip(frame="first").items() if k != "assets"}

    out = check(set_, plan(set_, still(), frame_only))
    assert out["ok"], out["errors"]
    assert "Image 1 is the opening frame" not in out["prompts"]["walk"]
    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)
    start(set_, run)
    picked = start(set_, run, pick={"item": "first", "row": "first-r1-a", "said": "prva"})
    frame = f"runs/{run}/raw/first-r1-a.png"
    video = next(row for row in picked["estimate"]["rows"] if row["item"] == "walk")
    assert video["leaves"] == [frame]

    start(set_, run, picked["estimate"]["digest"])
    wait_all(set_)
    (sent,) = [r for r in set_.easel.sent if "duration" in r]
    assert sent["first_frame"]["file"] == frame and sent["references"] == [] and sent["ratio"] == "adaptive"


def test_combined_account_photo_frame_and_assets_binds_photo_first_and_preserves_photo_frame_cue(set_):
    record = yaml.safe_load(set_.registry.read_text())
    record["models"]["loom-1"]["takes"]["first_frame"]["as_reference_with_pictures"] = True
    record["models"]["loom-1"]["prompt"]["video_syntax"] = {"single_shot": "prose", "photo_frame_cue": "Keep the photo."}
    set_.registry.write_text(yaml.safe_dump(record))
    (set_.ws.root / "inbox").mkdir()
    (set_.ws.root / "inbox" / "bay.jpg").write_bytes(jpeg(1280, 720))
    glide = [{"seconds": 5, "seen": "Mara walks along the marina.", "camera": "slow glide forward"}]

    out = check(set_, plan(set_, clip(seconds=5, shots=glide, frame="inbox/bay.jpg", assets=["mara", "shop"])))
    assert out["ok"], out["errors"]
    (row,) = out["estimate"]["rows"]
    assert row["pays"] is True and row["waits"] is None
    assert row["leaves"] == ["inbox/bay.jpg", set_.sheets["mara"], set_.sheets["shop"]]
    words = out["prompts"]["walk"]
    assert words.startswith(
        "Image 1 is the opening frame of this clip: open directly on Image 1's exact framing, subjects, and light. "
        "Image 2 shows Mara from three sides. Image 3 shows Mara's shop from three sides."
    )
    assert "Keep the photo." in words
    assert "cut from felt" not in words.lower(), "Account photo holds the look: Board Style words do not paint it over"

    start(set_, out["run"]["id"], out["estimate"]["digest"])
    wait_all(set_)
    (sent,) = [r for r in set_.easel.sent if "duration" in r]
    assert "first_frame" not in sent
    assert [ref["file"] for ref in sent["references"]] == ["inbox/bay.jpg", set_.sheets["mara"], set_.sheets["shop"]]
    assert sent["ratio"] == "16:9"


def test_combined_frame_plus_assets_enforces_model_total_picture_limit(set_):
    _enable_frame_as_ref(set_, max_pictures=2)

    # 1 opening frame + 2 assets = 3 > max 2 -> refused with clear error
    too_many = check(set_, plan(set_, still(), clip(frame="first", assets=["mara", "shop"])))
    assert not too_many["ok"]
    (error,) = too_many["errors"]
    assert (error["class"], error["field"], error["got"], error["allowed"]) == ("model", "items[1].assets", 3, [0, 1, 2])
    assert "at most 2 picture" in error["rule"]
    assert "opening frame" in error["fix"].lower() and "1 asset" in error["fix"]
    assert set_.easel.sent == [] and spent(set_) == 0

    # 1 opening frame + 1 asset = 2 <= max 2 -> passes
    fits = check(set_, plan(set_, still(), clip(frame="first", assets=["mara"])))
    assert fits["ok"], fits["errors"]


def test_combined_frame_as_ref_checks_faces_on_reference_capability_not_first_frame(set_):
    # Reference faces are known (`any`), while first_frame.faces is untested: combined ref mode sends no first_frame.
    _enable_frame_as_ref(set_, faces="any", first_faces="untested")
    out = check(set_, plan(set_, still(), clip(frame="first", assets=["shop"])))
    assert out["ok"], out["errors"]
    assert not any("first frame with a face" in w for w in out["warnings"])

    # Reference faces are untested, while first_frame.faces is any: opening frame with Mara goes as a reference, so warn.
    _enable_frame_as_ref(set_, faces="untested", first_faces="any")
    out = check(set_, plan(set_, still(assets=["mara"]), clip(frame="first", assets=["shop"])))
    assert out["ok"], out["errors"]
    assert any("a picture of a face as a reference" in w for w in out["warnings"])
    assert not any("first frame with a face" in w for w in out["warnings"])


def test_real_registry_multi_reference_video_models_declare_as_reference_with_pictures():
    registry = yaml.safe_load(data.REGISTRY.read_text())["models"]
    for name in ("openclips-video", "seedance-2.5", "openclips-omni-flash"):
        ff = registry[name]["takes"]["first_frame"]
        assert ff["pictures"] is False, f"{name} keeps native first_frame.pictures: false"
        assert ff.get("as_reference_with_pictures") is True, f"{name} must declare first_frame.as_reference_with_pictures: true"
    for name in ("openclips-kling", "openclips-minimax", "openclips-wan-video", "openclips-flux-video", "gemini-omni-1.2-flash"):
        ff = registry[name]["takes"]["first_frame"]
        assert not ff.get("as_reference_with_pictures"), f"{name} must preserve existing behavior without as_reference_with_pictures"


def test_combined_frame_and_assets_reserves_opening_frame_slot_before_style_pictures(set_):
    """When a board has learned style pictures, `frame` + `assets` reserves `1 + len(assets)` slots
    first so total pictures never exceed `takes.pictures.max` once the opening frame is picked."""
    _enable_frame_as_ref(set_, max_pictures=4)
    # Write a learned board style with 3 style test pictures.
    style_dir = set_.ws.root / "boards" / set_.board / "style"
    style_dir.mkdir(parents=True, exist_ok=True)
    pics, board_rels = [], []
    for k in range(1, 4):
        board_rel = f"style/s{k}.png"
        rel = f"boards/{set_.board}/{board_rel}"
        (set_.ws.root / rel).write_bytes(corekit.png((k * 40, 80, 120), 16))
        board_rels.append(board_rel)
        pics.append(rel)
    (set_.ws.root / "boards" / set_.board / "style.md").write_text(
        "---\nversion: 1\ntitle: Learned Felt\npictures:\n"
        + "".join(f"  - {p}\n" for p in board_rels)
        + "---\n## Drawn\nEverything is cut from felt.\n\n## Colours\nSix flat colours.\n\n"
        "## Finish\nSoft side light.\n\n## Avoid\nGloss.\n"
    )
    shown = tools.call(set_.ws, "style", {"action": "show", "board": set_.board})
    style_item = next(i for i in shown["items"] if i["id"] == "style")
    decided = tools.call(set_.ws, "style", {
        "action": "decide", "board": set_.board, "item": "style",
        "decision": "approve", "seen": style_item["seen"], "said": "ok",
    })
    assert decided["ok"], decided["errors"]
    # Re-draw and approve Mara & Shop in the new learned style.
    draw(set_, MARA)
    draw(set_, SHOP)
    shown_after = tools.call(set_.ws, "style", {"action": "show", "board": set_.board})
    sheets = {}
    for name in ("mara", "shop"):
        held = next(i for i in shown_after["items"] if i["id"] == name)
        sheets[name] = next(c["file"] for c in held["candidates"] if c["seen"] == held["seen"])
    set_.easel.sent.clear()

    out = check(set_, plan(set_, still(), clip(frame="first", assets=["mara", "shop"])))
    assert out["ok"], out["errors"]
    assert any("2 of the style's 3 picture(s) do not go" in w for w in out["warnings"]), \
        "1 opening frame + 2 assets = 3 reserved slots -> only 1 of 3 style pictures fits in max=4"
    words = out["prompts"]["walk"]
    assert "Image 1 is the opening frame" in words
    assert "Image 2 shows Mara" in words
    assert "Image 3 shows Mara's shop" in words
    assert "Image 4 " in words and "Image 5 " not in words

    run = out["run"]["id"]
    start(set_, run, out["estimate"]["digest"])
    wait_all(set_)
    start(set_, run)
    picked = start(set_, run, pick={"item": "first", "row": "first-r1-a", "said": "first"})
    assert picked["ok"], picked["errors"]
    frame = f"runs/{run}/raw/first-r1-a.png"
    video = next(row for row in picked["estimate"]["rows"] if row["item"] == "walk")
    assert video["leaves"] == [frame, sheets["mara"], sheets["shop"], pics[0]]
    assert len(video["leaves"]) == 4

    start(set_, run, picked["estimate"]["digest"])
    wait_all(set_)
    (sent,) = [r for r in set_.easel.sent if "duration" in r]
    assert "first_frame" not in sent
    assert [r["file"] for r in sent["references"]] == [frame, sheets["mara"], sheets["shop"], pics[0]]


def test_seedance_byok_adapter_prepares_combined_frame_and_assets_as_reference_images_without_first_frame():
    rec = data.model("seedance-2.5")
    adapter = data.adapter(rec)
    pics = [
        {"file": "runs/r_1/raw/kf-open-r1-a.png", "sha256": "a" * 64, "role": "reference"},
        {"file": "boards/b_1/assets/marina/default-r1-a.png", "sha256": "b" * 64, "role": "reference"},
    ]
    req = adapter.prepare(rec, {
        "prompt": "Image 1 is the opening frame of this clip: open directly on Image 1's exact framing, subjects, and light.",
        "shape": "16:9",
        "resolution": "480p",
        "seconds": 6,
        "pictures": pics,
    })
    assert req["ratio"] == "16:9"
    image_parts = [part for part in req["content"] if part.get("type") == "image_url"]
    assert [part["role"] for part in image_parts] == ["reference_image", "reference_image"]
    assert [part["image_url"]["file"] for part in image_parts] == [
        "runs/r_1/raw/kf-open-r1-a.png",
        "boards/b_1/assets/marina/default-r1-a.png",
    ]


# --- multi-shot cinema video schema and prompt_max_chars guard (#89) --------------------------------

CINEMA_SHOTS = [
    {
        "seconds": 6,
        "scale": "ews",
        "seen": "Mara opens the door of Mara's shop.",
        "camera": "slow push in",
        "lighting": "warm dawn sun raking across green tile",
        "sound": "brass bell chime and wooden door creak",
    },
    {
        "seconds": 8,
        "scale": "ms",
        "seen": "Mara walks along the counter.",
        "camera": "steady lateral glide",
    },
    {
        "seconds": 6,
        "scale": "macro",
        "seen": "Steam rises from an enamel mug on the counter.",
        "lighting": "soft rim backlight through the arched window",
        "sound": "gentle porcelain clink and kettle hum",
    },
]

CINEMA_JOINS = [
    {
        "after_shot": 1,
        "kind": "motivated_cut",
        "anchor": "door frame sweeps across lens into the tiled counter",
        "sound_bridge": "door bell decay trails into footsteps on tile",
    },
    {
        "after_shot": 2,
        "kind": "match_cut",
        "anchor": "Mara's hand sets the enamel mug down on center axis",
    },
]


def test_multi_shot_cinema_schema_accepts_optional_fields_and_validates_joins_bounds(set_):
    cinema_clip = clip(
        shots=CINEMA_SHOTS,
        joins=CINEMA_JOINS,
        audio_mode="native",
        continuity_ref="take-0: match dawn tile reflections and warm brass tone",
    )
    out = check(set_, plan(set_, cinema_clip))
    assert out["ok"], out["errors"]
    words = out["prompts"]["walk"]
    assert (
        "[0–6s] Mara opens the door of Mara's shop. Camera: slow push in. "
        "Light: warm dawn sun raking across green tile. Sound: brass bell chime and wooden door creak."
    ) in words
    assert "[6–14s] Mara walks along the counter. Camera: steady lateral glide." in words
    assert (
        "[14–20s] Steam rises from an enamel mug on the counter. "
        "Light: soft rim backlight through the arched window. Sound: gentle porcelain clink and kettle hum."
    ) in words
    assert (
        "Join 6s (motivated_cut): door frame sweeps across lens into the tiled counter; "
        "Audio: door bell decay trails into footsteps on tile."
    ) in words
    assert "Join 14s (match_cut): Mara's hand sets the enamel mug down on center axis." in words
    assert "Continuity: take-0: match dawn tile reflections and warm brass tone." in words
    assert "diegetic foley" in words.lower() and "no background music" in words.lower() and "no spoken narration" in words.lower()

    # `audio_mode: silent` and `audio_mode: speech` pass cleanly as well
    silent_out = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, audio_mode="silent")))
    assert silent_out["ok"], silent_out["errors"]
    assert "silent" in silent_out["prompts"]["walk"].lower()

    speech_out = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, audio_mode="speech")))
    assert speech_out["ok"], speech_out["errors"]
    assert "spoken dialogue" in speech_out["prompts"]["walk"].lower()

    # Invalid `audio_mode` rejected by shape
    bad_mode = check(set_, plan(set_, clip(audio_mode="ambient")))
    assert not bad_mode["ok"]
    assert [(e["class"], e["field"]) for e in bad_mode["errors"]] == [("shape", "items[0].audio_mode")]

    # Conflicting `says` + `audio_mode: native | silent` rejected by shape
    for conflict_mode in ("native", "silent"):
        conflict = check(set_, plan(set_, clip(audio_mode=conflict_mode, says="Hello.")))
        assert not conflict["ok"]
        assert ("shape", "items[0].audio_mode") in [(e["class"], e["field"]) for e in conflict["errors"]]

    # `joins[].after_shot` bounds validation: 0, >= len(shots), single-shot clip, duplicate after_shot
    bad_zero = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, joins=[{"after_shot": 0, "kind": "hard_cut", "anchor": "x"}])))
    assert not bad_zero["ok"] and ("shape", "items[0].joins[0].after_shot") in [(e["class"], e["field"]) for e in bad_zero["errors"]]

    bad_high = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, joins=[{"after_shot": 3, "kind": "hard_cut", "anchor": "x"}])))
    assert not bad_high["ok"]
    (err_high,) = bad_high["errors"]
    assert (err_high["class"], err_high["field"], err_high["allowed"]) == ("shape", "items[0].joins[0].after_shot", [1, 2])

    one_shot_join = check(set_, plan(set_, clip(
        seconds=6,
        shots=[{"seconds": 6, "seen": "Mara opens the door."}],
        joins=[{"after_shot": 1, "kind": "hard_cut", "anchor": "door"}],
    )))
    assert not one_shot_join["ok"]
    assert ("shape", "items[0].joins[0].after_shot") in [(e["class"], e["field"]) for e in one_shot_join["errors"]]

    dup_join = check(set_, plan(set_, clip(
        shots=CINEMA_SHOTS,
        joins=[
            {"after_shot": 1, "kind": "motivated_cut", "anchor": "a"},
            {"after_shot": 1, "kind": "match_cut", "anchor": "b"},
        ],
    )))
    assert not dup_join["ok"]
    assert ("shape", "items[0].joins[1].after_shot") in [(e["class"], e["field"]) for e in dup_join["errors"]]


def test_plan_check_warns_on_wipe_words_in_a_join_and_compiles_an_occlusion_as_a_camera_move(set_):
    # "door jamb wipes in" made the model draw a split frame behind a dark bar
    wiped = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, joins=[
        {"after_shot": 1, "kind": "physical_occlusion", "anchor": "door jamb wipes in", "sound_bridge": "bell to hush"},
        {"after_shot": 2, "kind": "match_cut", "anchor": "split frame of mug and kettle"},
    ])))
    assert wiped["ok"], f"the wording warning never blocks a plan: {wiped['errors']}"
    found = [w for w in wiped["warnings"] if isinstance(w, dict) and w.get("code") == "wipe_join_wording"]
    assert [(w["item"], w["field"], w["anchor"]) for w in found] == [
        ("walk", "items[0].joins[0].anchor", "door jamb wipes in"),
        ("walk", "items[0].joins[1].anchor", "split frame of mug and kettle"),   # any kind of join
    ]
    assert "screen wipe" in found[0]["message"] and "dark timber doorway column" in found[0]["message"]
    words = wiped["prompts"]["walk"]
    assert ("Join 6s (physical_occlusion): the camera passes close behind the door jamb, which fills the whole frame "
            "for a moment, then comes out into the next shot in one continuous move; Audio: bell to hush.") in words
    assert "wipe" not in words.lower()

    clean = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, joins=[
        {"after_shot": 1, "kind": "physical_occlusion", "anchor": "dark timber doorway column"}])))
    assert clean["ok"], clean["errors"]
    assert not [w for w in clean["warnings"] if isinstance(w, dict) and w.get("code") == "wipe_join_wording"]
    assert "passes close behind the dark timber doorway column" in clean["prompts"]["walk"]


def test_plan_check_propagates_shot_scale_to_wide_framing_suppression(set_, monkeypatch):
    record = yaml.safe_load(set_.registry.read_text())
    record["models"]["loom-1"]["prompt"]["realism_tiers"] = {
        "ugc_raw": ["Raw camera capture with visible enlarged pores and peach fuzz."],
        "editorial_cinema": ["Cinema optical depth under motivated light."],
    }
    set_.registry.write_text(yaml.safe_dump(record))
    monkeypatch.setattr(prompt, "is_photographic", lambda style, meta=None: True)

    wide_out = check(set_, plan(set_, clip(
        seconds=6,
        shots=[{"seconds": 6, "scale": "ews", "seen": "Mara walks along the counter."}],
    )))
    assert wide_out["ok"], wide_out["errors"]
    assert "pores" not in wide_out["prompts"]["walk"].lower()

    cu_out = check(set_, plan(set_, clip(
        seconds=6,
        shots=[{"seconds": 6, "scale": "cu", "seen": "Mara smiles beside the counter."}],
    )))
    assert cu_out["ok"], cu_out["errors"]
    assert "pores" in cu_out["prompts"]["walk"].lower()


def test_plan_check_emits_non_blocking_prompt_budget_exceeded_warning_when_over_model_limit(set_):
    # Without prompt_max_chars declared, no budget warning is emitted.
    base = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, joins=CINEMA_JOINS, audio_mode="native")))
    assert base["ok"], base["errors"]
    assert not any(isinstance(w, dict) and w.get("code") == "prompt_budget_exceeded" for w in base["warnings"])

    # Set a tight declarative prompt_max_chars limit on loom-1.
    record = yaml.safe_load(set_.registry.read_text())
    record["models"]["loom-1"]["prompt_max_chars"] = 200
    set_.registry.write_text(yaml.safe_dump(record))

    over = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, joins=CINEMA_JOINS, audio_mode="native")))
    assert over["ok"], f"prompt_budget_exceeded must be non-blocking: {over['errors']}"
    prompt_len = len(over["prompts"]["walk"])
    assert prompt_len > 200
    budget_warns = [w for w in over["warnings"] if isinstance(w, dict) and w.get("code") == "prompt_budget_exceeded"]
    assert len(budget_warns) == 1
    warn = budget_warns[0]
    assert warn["code"] == "prompt_budget_exceeded"
    assert warn["item"] == "walk"
    assert warn["model"] == "loom-1"
    assert warn["chars"] == prompt_len
    assert warn["max_chars"] == 200
    assert isinstance(warn["message"], str) and "200" in warn["message"] and "walk" in warn["message"]

    # Raise limit above compiled prompt length -> warning clears cleanly.
    record["models"]["loom-1"]["prompt_max_chars"] = prompt_len + 50
    set_.registry.write_text(yaml.safe_dump(record))
    under = check(set_, plan(set_, clip(shots=CINEMA_SHOTS, joins=CINEMA_JOINS, audio_mode="native")))
    assert under["ok"], under["errors"]
    assert not any(isinstance(w, dict) and w.get("code") == "prompt_budget_exceeded" for w in under["warnings"])


def test_real_registry_declares_prompt_max_chars_and_plan_check_guards_openclips_video(tmp_path):
    registry = yaml.safe_load(data.REGISTRY.read_text())["models"]
    assert registry["openclips-video"]["prompt_max_chars"] == 4500
    assert registry["seedance-2.5"]["prompt_max_chars"] == 4500
    for model_name in ("openclips-omni-flash", "gemini-omni-1.2-flash", "openclips-kling", "openclips-minimax", "openclips-wan-video", "openclips-flux-video"):
        assert isinstance(registry[model_name].get("prompt_max_chars"), int) and registry[model_name]["prompt_max_chars"] > 0

    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Harbor"})["board"]["id"]
    verbose = "Golden dusk light shimmers over carved limestone arches and calm coastal water. " * 25
    heavy_shots = [
        {"seconds": 4, "scale": "ews", "seen": verbose, "camera": "slow aerial push in", "lighting": "golden hour", "sound": "harbor waves"},
        {"seconds": 4, "scale": "ms", "seen": verbose, "camera": "steady glide along pier", "lighting": "amber lanterns", "sound": "footsteps on stone"},
        {"seconds": 4, "scale": "macro", "seen": verbose, "camera": "locked macro tilt", "lighting": "warm side glow", "sound": "gentle rope creak"},
    ]
    real_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["1280x720"],
        "items": [
            {
                "id": "take1",
                "job": "video",
                "seconds": 12,
                "shape": "16:9",
                "resolution": "720p",
                "model": "openclips-video",
                "shots": heavy_shots,
                "joins": [
                    {"after_shot": 1, "kind": "motivated_cut", "anchor": "lantern draws eye into pier", "sound_bridge": "waves swell into footsteps"},
                    {"after_shot": 2, "kind": "match_cut", "anchor": "rope coil matches lantern ring"},
                ],
                "audio_mode": "native",
            }
        ],
    }
    checked = tools.call(ws, "plan", {"action": "check", "plan": real_plan})
    assert checked["ok"], checked["errors"]
    prompt_text = checked["prompts"]["take1"]
    assert len(prompt_text) > 4500
    (warn,) = [w for w in checked["warnings"] if isinstance(w, dict) and w.get("code") == "prompt_budget_exceeded"]
    assert (warn["item"], warn["model"], warn["chars"], warn["max_chars"]) == ("take1", "openclips-video", len(prompt_text), 4500)


def test_short_test_plan_drops_joins_when_collapsing_multi_shot_clip_to_one_shot(set_):
    from core import plans

    original = plan(set_, clip(shots=CINEMA_SHOTS, joins=CINEMA_JOINS, audio_mode="native"))
    shortened = plans.short(original, "walk", data.model("loom-1"))
    assert "joins" not in shortened["items"][0]
    assert len(shortened["items"][0]["shots"]) == 1
    out = check(set_, shortened)
    assert out["ok"], out["errors"]




