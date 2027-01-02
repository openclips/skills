"""The faults reported on the public repository as #16 to #21, each with the input that showed it."""
import json
import sys

import cv2
import numpy as np
import pytest

from adapters.providers import openclips_api
from core import data, files, hooks, jobs, plans, prompt, runs, timeline, tools, where
from tests import corekit
from tests.corekit import Wire

BASE = "https://api.openclips.test"
ROUTE = "/api/workspaces/42/generated_creatives/generate/registry_proxy/"


def _unknown(name):
    return 400, {"detail": f"Invalid params for this model: Unrecognized key(s) in object: '{name}'",
                 "code": "model_spec_rejected"}


@pytest.fixture
def one_key(only_keys):
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test", "OPENCLIPS_API_BASE": BASE})
    yield
    openclips_api.clear_cache()


def _posts(wire, end):
    return [c for c in wire.sent if c["method"] == "POST" and c["url"].endswith(end)]


# --- #16: the live voice model renames its language field ----------------------------------------

@pytest.mark.parametrize("answers, last", [
    ([(202, {"id": 17})], {"language": "en"}),
    ([_unknown("language"), (202, {"id": 17})], {"languageCode": "en"}),
    ([_unknown("language"), _unknown("languageCode"), (202, {"id": 17})], {}),
])
def test_a_voice_is_made_under_either_name_of_its_language_field(one_key, monkeypatch, tmp_path, answers, last):
    rec = data.model("openclips-voice")
    wire = Wire(monkeypatch, {("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]}, ("POST", ROUTE): list(answers)})
    handle = openclips_api.submit(rec, openclips_api.prepare(rec, {"text": "Hello.", "language": "en"}), tmp_path)
    assert handle["creative_id"] == "17"
    sent = _posts(wire, ROUTE)
    assert len(sent) == len(answers)
    params = json.loads(sent[-1]["data"])["params"]
    assert {k: v for k, v in params.items() if k.startswith("language")} == last
    assert params["voiceName"] == "Sarah"
    assert len({c["headers"]["Idempotency-Key"] for c in sent}) == len(sent)   # another body, another key


def test_the_live_price_follows_the_renamed_field(one_key, monkeypatch):
    rec = data.model("openclips-voice")
    wire = Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", ROUTE + "preview_cost/"): [_unknown("language"), {"tokenCost": 1, "sufficient": True}],
    })
    assert openclips_api.preview_cost(rec, openclips_api.prepare(rec, {"text": "Hello.", "language": "en"}))["credits"] == 1
    assert "languageCode" in json.loads(_posts(wire, "preview_cost/")[-1]["data"])["params"]


@pytest.mark.parametrize("answer", [
    _unknown("tone"),                                                                   # no other name is on record
    (400, {"detail": "Invalid params for this model: 'language' is not one of the values", "code": "model_spec_rejected"}),
    (402, {"detail": "Unrecognized key(s) in object: 'language'", "code": "insufficient_balance"}),
])
def test_any_other_refusal_is_sent_once_and_reported(one_key, monkeypatch, tmp_path, answer):
    rec = data.model("openclips-voice")
    wire = Wire(monkeypatch, {("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]}, ("POST", ROUTE): answer})
    with pytest.raises(openclips_api.Refused):
        openclips_api.submit(rec, openclips_api.prepare(rec, {"text": "Hello.", "language": "en"}), tmp_path)
    assert len(_posts(wire, ROUTE)) == 1


# --- #17: a person of the moodboard walks into the clip ------------------------------------------

def _pictures(*, cast=True, examples=3):
    return [{"opening_frame": True, "people": False, "role": "reference", "shows": "", **({"cast": True} if cast else {})},
            {"role": "sheet", "people": False, "shows": "shows the bottle"},
            *({"role": "reference", "example": True, "shows": "shows the look only"} for _ in range(examples))]


def test_a_clip_is_told_what_to_take_from_the_moodboard_and_who_is_on_screen():
    needs = data.model("openclips-video")["prompt"]
    words = prompt._named(needs, _pictures())
    assert "Take only framing, light and colour from Image 3, Image 4 and Image 5" in words
    assert "no person, hand, room or object in Image 3, Image 4 and Image 5 appears in this video" in words
    assert "Every person on screen is someone shown in Image 1 or described in the shots below." in words
    assert "shows the look only" not in words
    assert words.index("Image 2 shows the bottle.") < words.index("Every person on screen") < words.index("Take only framing")
    alone = prompt._named(needs, _pictures(cast=False, examples=1))
    assert "Take only framing, light and colour from Image 3:" in alone and "Every person on screen" not in alone


def _clip_plan(board):
    return {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["720x1280"],
            "items": [{"id": "k1", "job": "image", "shape": "9:16", "pick": True, "takes": 2,
                       "seen": "A man in a grey T-shirt holds a small bottle at arm's length in his bathroom."},
                      {"id": "c1", "job": "video", "shape": "9:16", "seconds": 10, "resolution": "720p",
                       "model": "openclips-video", "shots": [{"seconds": 10, "seen": "He turns the bottle to the lens."}]}]}


def test_a_ugc_clip_with_moodboard_photos_carries_the_rule_and_a_still_keeps_its_own(tmp_path, only_keys):
    only_keys({"OPENCLIPS_API_KEY": "oc-test"})
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Leak"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "ugc-handheld-phone"})["board"]["id"]
    got = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": _clip_plan(board)})
    assert got["ok"], got["errors"]
    said = got["prompts"]
    assert "Take only framing, light and colour from Image 1, Image 2 and Image 3" in said["c1"]
    assert "shows the look only" not in said["c1"]
    assert "shows the look only" in said["k1"]


# --- #18: the price on the closing card is in the plan and not in the film -----------------------

OFFER = ["39.90 (was 49.90)", "or 36 x 1.11", "free delivery"]


@pytest.mark.parametrize("field", ["points", "bullets"])
def test_a_sheet_draws_the_offer_under_either_name(tmp_path, field):
    ws = corekit.stage(tmp_path / "ws")
    card = {"mode": "sheet", "headline": "Promotion", "logo": False, field: OFFER}
    got = timeline._compile_end_card(ws, "r_00000000", "b_00000000", {"end_card": card}, 10.0, board_end_frame="sheet")
    assert got["bullets"] == ["39.90 (was 49.90)", "or 36 x 1.11", "free delivery"]
    assert timeline.end_card_left_out(card, "sheet") == []
    assert timeline.end_card_left_out({**card, field: [*OFFER, "fourth"]}, "sheet") == ["fourth"]


@pytest.mark.parametrize("mode, left_out", [
    ("minimal_subject_aware", ["Order now", *OFFER]), ("minimal_overlay", ["Order now", *OFFER]),
    ("fade_black", ["Order now", *OFFER]), ("kinetic_poster_close", ["Order now", *OFFER]),
    ("depth_reveal_close", ["Order now", *OFFER]), ("clean_action_pill", ["Promotion", *OFFER]),
])
def test_a_plan_names_every_line_that_its_closing_does_not_draw(monkeypatch, mode, left_out):
    monkeypatch.setattr(plans, "_board_end_frame", lambda ws, board: "minimal_overlay")
    card = {"mode": mode, "headline": "Promotion", "cta": "Order now", "points": OFFER, "url": "example.com"}
    (found,) = plans._end_card_left_out_warnings(None, {"edit": {"end_card": card}}, {})
    assert found["code"] == "end_card_lines_left_out" and found["lines"] == left_out
    assert '"free delivery"' in found["message"] and '`mode: "sheet"`' in found["message"]
    assert plans._end_card_left_out_warnings(None, {"edit": {"end_card": {**card, "enabled": False}}}, {}) == []


def test_the_boards_own_closing_is_checked_too_and_an_offer_may_ask_for_a_sheet(monkeypatch):
    monkeypatch.setattr(plans, "_board_end_frame", lambda ws, board: "minimal_overlay")
    chapters = {"edit": {"chapters": [{}, {"end_card": {"headline": "Promotion", "points": OFFER}}]}}
    (found,) = plans._end_card_left_out_warnings(None, chapters, {})
    assert found["field"] == "edit.chapters[1].end_card" and found["end_frame"] == "minimal_overlay"
    sheet = {"mode": "sheet", "headline": "Promotion"}
    assert plans._end_card_style_conflict_warnings(None, {"edit": {"end_card": sheet}}, {})
    assert not plans._end_card_style_conflict_warnings(None, {"edit": {"end_card": {**sheet, "points": OFFER}}}, {})
    quiet = {"mode": "minimal_overlay", "headline": "Promotion", "url": "example.com"}
    assert plans._end_card_left_out_warnings(None, {"edit": {"end_card": quiet}}, {}) == []


# --- #19: the price of a caption transcript rises once its clip exists ---------------------------

@pytest.mark.parametrize("made, arrives_s", [
    ({"id": "c1", "job": "video", "seconds": 10}, 10.04), ({"id": "c1", "job": "video", "seconds": 5}, 5.09),
    ({"id": "c1", "job": "video", "seconds": 30}, 30.1),
    ({"id": "c1", "job": "voice", "text": "x" * 128}, 11.6),     # a calm read of what is 9.8 s at the usual pace
])
def test_the_first_estimate_of_a_transcript_covers_the_length_that_arrives(tmp_path, made, arrives_s):
    ws = corekit.stage(tmp_path / "ws")
    words = {"id": "w1", "job": "speech", "ref": "c1"}
    job = plans._audio_job(ws, {}, [(0, made), (1, words)], words, model="openclips-scribe")
    record = data.model("openclips-scribe")
    first = openclips_api.cost(record, openclips_api.prepare(record, job))
    later = openclips_api.cost(record, openclips_api.prepare(record, {**job, "seconds": arrives_s}))
    assert later["credits"] <= first["credits"] <= later["credits"] + 1


# --- #21: one yes with a ceiling covers the picks and the edits that stay inside it --------------

def _under_way(tmp_path, monkeypatch, *, over=0.5, ceiling=True, said="yes, all of it"):
    """A run whose two stills are made, on a yes to the whole plan and `over` dollars more."""
    corekit.easel(monkeypatch, tmp_path / "registry", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Ceiling"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "ugc-handheld-phone"})["board"]["id"]
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["1280x720"], "items": [
        {"id": "k1", "job": "image", "shape": "16:9", "takes": 2, "pick": True, "seen": "Dark desk lamp."},
        {"id": "c1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p", "frame": "k1",
         "shots": [{"seconds": 5, "seen": "Slow push in on the desk."}]}]}
    first = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    run_id, estimate = first["run"]["id"], first["estimate"]
    yes = {"estimate": estimate["digest"], "said": said,
           **({"ceiling_usd": round(estimate["total_usd"] + over, 2)} if ceiling else {})}
    assert tools.call(ws, "generate", {"account": acc, "run": run_id, "approve": yes})["ok"]
    corekit.work(ws.for_account(acc))
    tools.call(ws, "generate", {"account": acc, "run": run_id})

    def call(tool, **args):
        return tools.call(ws, tool, {"account": acc, "run": run_id, **args})

    return ws.for_account(acc), plan, run_id, estimate, call


def _pick(call):
    return call("generate", pick={"item": "k1", "row": "k1-r1-a", "said": "the first one"})


def _edited(plan, **clip):
    return {**plan, "items": [plan["items"][0], {**plan["items"][1], **clip}]}


def _photo(ws, seed=1):
    photo = ws.path("photos", "home.png")
    photo.parent.mkdir(parents=True, exist_ok=True)
    photo.write_bytes(cv2.imencode(".png", np.random.default_rng(seed).integers(0, 255, (720, 1280, 3), np.uint8))[1].tobytes())


LAMP = [{"seconds": 5, "seen": "Slow push in on the lamp."}]


def _clip_answers(ws, call, **how):
    """Start the clip under the first yes, with a provider that answers as a test says."""
    easel = data.adapter(data.model("loom-1"))
    vars(easel).update(how)
    picked = _pick(call)
    assert picked["started"] or tools.call(ws.top, "generate", picked["next"]["args"])["started"]
    corekit.work(ws)
    vars(easel).update(dict.fromkeys(how))
    return easel


def test_an_edit_inside_the_ceiling_goes_on_without_another_question(tmp_path, monkeypatch):
    ws, plan, run_id, estimate, call = _under_way(tmp_path, monkeypatch)
    assert call("plan", action="check", plan=_edited(plan, shots=[{"seconds": 5, "seen": "Slow push in on the lamp."}]))["ok"]
    picked = _pick(call)
    assert (picked["next"]["who"], picked["next"]["tool"]) == ("agent", "generate") or picked["started"]
    went = picked if picked["started"] else tools.call(ws, "generate", picked["next"]["args"])
    assert [job["item"] for job in went["started"]] == ["c1"]
    saved = files.run(ws, run_id)["approval"]
    assert saved["ceiling_usd"] == round(estimate["total_usd"] + 0.5, 2) and saved["said"] == "yes, all of it"
    assert [link["carried"] for link in saved["chain"]] == [False, True]
    assert saved["chain"][0]["estimate"] == estimate["digest"] and saved["chain"][1]["estimate"] == saved["estimate"]
    assert saved["chain"][0]["plan"] != saved["chain"][1]["plan"]


@pytest.mark.parametrize("said, goes_on", [("yes, up to $1", False), ("yes, up to 1.50 dollars", True)])
def test_a_sum_in_the_words_holds_for_all_waves_also_beside_a_higher_ceiling(tmp_path, monkeypatch, said, goes_on):
    ws, _plan, run_id, _estimate, call = _under_way(tmp_path, monkeypatch, over=5, said=said)
    picked = _pick(call)
    went = picked if picked["started"] or picked["next"]["who"] == "person" else tools.call(ws, "generate", picked["next"]["args"])
    assert bool(went["started"]) is goes_on
    assert goes_on or went["next"]["who"] == "person" and "yes to $1.00 does not cover this" in went["next"]["ask"]
    assert files.run(ws, run_id)["approval"]["ceiling_usd"] == (1.5 if goes_on else 1.0)


def test_an_edit_over_the_ceiling_asks_and_says_why(tmp_path, monkeypatch):
    _ws, plan, _run, _estimate, call = _under_way(tmp_path, monkeypatch)
    longer = _edited(plan, seconds=10, shots=[{"seconds": 10, "seen": "Slow push in on the desk."}])
    assert call("plan", action="check", plan=longer)["ok"]
    picked = _pick(call)
    assert not picked["started"] and picked["next"]["who"] == "person"
    assert "does not cover this: the run would come to $" in picked["next"]["ask"]


def test_the_room_in_the_budget_ends_with_an_edit_beyond_the_yes_and_not_before(tmp_path, monkeypatch):
    ws, plan, _run, _estimate, call = _under_way(tmp_path, monkeypatch)
    tools.call(ws.top, "account", {"action": "update", "account": ws.account_id, "budget_ceiling": 50.0})
    kept = jobs.budget(ws)["kept_usd"]
    assert kept > 1 and call("plan", action="check", plan=_edited(plan, shots=LAMP))["ok"] and jobs.budget(ws)["kept_usd"] == kept
    assert call("plan", action="check", plan=_edited(plan, seconds=10, shots=[{"seconds": 10, "seen": "Slow push in on the desk."}]))["ok"]
    assert jobs.budget(ws)["kept_usd"] == 0


def test_an_edit_that_sends_a_new_file_asks_and_names_it(tmp_path, monkeypatch):
    ws, plan, run_id, _estimate, call = _under_way(tmp_path, monkeypatch)
    _photo(ws)
    assert call("plan", action="check", plan=_edited(plan, frame="photos/home.png"))["ok"]
    asked = call("generate")
    assert not asked["started"] and asked["next"]["who"] == "person"
    assert "the changed plan also sends " in asked["next"]["ask"] and "home" in asked["next"]["ask"]
    told = tools.call(ws, "generate", {**asked["next"]["args"], "approve": {**asked["next"]["args"]["approve"], "said": "yes, send it (yes, do it)"}})
    assert [job["item"] for job in told["started"]] == ["c1"]
    assert [link["carried"] for link in files.run(ws, run_id)["approval"]["chain"]] == [False, False]


def test_a_yes_without_a_ceiling_covers_no_edit(tmp_path, monkeypatch):
    _ws, plan, _run, _estimate, call = _under_way(tmp_path, monkeypatch, ceiling=False)
    assert call("plan", action="check", plan=_edited(plan, shots=[{"seconds": 5, "seen": "Slow push in on the lamp."}]))["ok"]
    picked = _pick(call)
    assert not picked["started"] and picked["next"]["who"] == "person"


def test_a_ceiling_covers_only_the_providers_and_the_record_that_it_named(tmp_path, monkeypatch):
    ws, _plan, run_id, _estimate, _call = _under_way(tmp_path, monkeypatch)
    run = files.run(ws, run_id)
    changed = {**run["estimate"], "plan": "0" * 64}
    assert runs.standing_yes(ws, run, changed)[0]["edited"] is True
    other = {**changed, "rows": [*changed["rows"], {**changed["rows"][-1], "provider": "elsewhere"}]}
    assert runs.standing_yes(ws, run, other) == (None, "The person's yes to $1.79 does not cover this: the changed plan also pays elsewhere.")
    old = {**run, "approval": {key: run["approval"][key] for key in run["approval"] if key not in ("lets_out", "chain")}}
    assert runs.standing_yes(ws, old, changed)[0] is None          # a yes from before 0.7.1 was given for its own plan
    assert runs.standing_yes(ws, old, run["estimate"])[0]["edited"] is False
    restyled = {**changed, "board": {"style": "another"}}
    assert "the style of the board changed" in runs.standing_yes(ws, run, restyled)[1]
    fewer = {**changed, "board": {"style": run["estimate"]["board"]["style"], "mug": "1"}}
    assert runs.standing_yes(ws, run, fewer)[0]["edited"] is True   # another Cast member is an edit, and its files are checked


def test_an_edit_never_starts_a_second_clip_beside_one_that_may_run(tmp_path, monkeypatch):
    ws, plan, run_id, _estimate, call = _under_way(tmp_path, monkeypatch, over=9)
    easel = _clip_answers(ws, call, lose=TimeoutError("the read timed out"))
    sent = len(easel.sent)
    call("plan", action="check", plan=_edited(plan, shots=LAMP))
    out = call("generate")
    assert not out["started"] and len(easel.sent) == sent and out["next"]["tool"] in ("job", "job_settle")
    assert "waits to be settled" in runs.standing_yes(ws, files.run(ws, run_id), files.run(ws, run_id)["estimate"])[1]


def test_a_refused_request_is_not_sent_again_under_another_name(tmp_path, monkeypatch):
    ws, plan, _run, _estimate, call = _under_way(tmp_path, monkeypatch, over=9)
    easel = _clip_answers(ws, call, refuse="no")
    sent = len(easel.sent)
    call("plan", action="check", plan=_edited(plan, id="c2"))
    out = call("generate")
    assert not out["started"] and len(easel.sent) == sent
    assert "was refused or failed" in out["next"]["ask"]


def test_the_newest_ceiling_counts_and_a_plain_yes_keeps_the_last_one(tmp_path, monkeypatch):
    ws, plan, run_id, _estimate, call = _under_way(tmp_path, monkeypatch, over=20)
    _photo(ws)
    call("plan", action="check", plan=_edited(plan, frame="photos/home.png"))
    args = call("generate")["next"]["args"]
    tools.call(ws.top, "generate", {**args, "approve": {**args["approve"], "said": "yes, send it (yes, do it)"}})
    assert files.run(ws, run_id)["approval"]["ceiling_usd"] == 21.29
    corekit.work(ws)
    call("generate")
    _photo(ws, seed=2)
    call("plan", action="check", plan=_edited(plan, frame="photos/home.png", shots=LAMP))
    args = call("generate")["next"]["args"]
    tools.call(ws.top, "generate", {**args, "approve": {**args["approve"], "said": "yes, and stop at three (yes, do it)", "ceiling_usd": 3}})
    saved = files.run(ws, run_id)["approval"]
    assert (saved["ceiling_usd"], saved["explicit_ceiling"], saved["said"]) == (3.0, True, "yes, and stop at three (yes, do it)")


def test_a_file_that_was_replaced_asks_even_when_the_plan_is_the_same(tmp_path, monkeypatch):
    corekit.easel(monkeypatch, tmp_path / "registry", registry=corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Swap"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "ugc-handheld-phone"})["board"]["id"]
    _photo(ws.for_account(acc))
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["1280x720"], "items": [
        {"id": "k1", "job": "image", "shape": "16:9", "seen": "Dark desk lamp."},
        {"id": "c1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p", "frame": "photos/home.png",
         "shots": [{"seconds": 5, "seen": "Slow push in on the desk."}]}]}
    first = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    run = {"account": acc, "run": first["run"]["id"]}
    assert "photos/home.png" in first["next"]["ask"]
    tools.call(ws, "generate", {**run, "approve": {"estimate": first["estimate"]["digest"], "said": "yes, all", "ceiling_usd": 9}})
    corekit.work(ws.for_account(acc))
    _photo(ws.for_account(acc), seed=2)
    out = tools.call(ws, "generate", run)
    assert not out["started"] and "another file is now at " in out["next"]["ask"]


def test_the_question_names_what_a_ceiling_lets_out_later(tmp_path, monkeypatch):
    shapes = corekit.SHAPES.replace("  easel: {keys: [EASEL_API_KEY]}", "  easel: {keys: [EASEL_API_KEY]}\n  weaver: {keys: [EASEL_API_KEY]}") \
        .replace("  loom-1:\n    provider: easel", "  loom-1:\n    provider: weaver") \
        .replace("first_frame: {pictures: false, faces: untested}", "first_frame: {pictures: false, faces: any}, last_frame: {pictures: false, faces: any}")
    corekit.easel(monkeypatch, tmp_path / "registry", registry=shapes)
    monkeypatch.setitem(sys.modules, "adapters.providers.weaver", corekit.Easel())
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Two providers"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "ugc-handheld-phone"})["board"]["id"]
    _photo(ws.for_account(acc))
    out = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": {
        "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["1280x720"], "items": [
            {"id": "k1", "job": "image", "shape": "16:9", "takes": 2, "pick": True, "seen": "Dark desk lamp."},
            {"id": "c1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "720p", "frame": "k1", "end_frame": "photos/home.png",
             "shots": [{"seconds": 5, "seen": "Slow push in on the desk."}]}]}})
    assert "Under that ceiling, what waits goes out later: the words of c1 to weaver, with photos/home.png" in out["next"]["ask"]


def test_the_ceiling_that_is_offered_covers_the_takes_that_were_replaced(tmp_path, monkeypatch):
    ws, plan, run_id, _estimate, call = _under_way(tmp_path, monkeypatch, ceiling=False)
    redrawn = {**plan, "items": [{**plan["items"][0], "seen": "Bright desk lamp."}, plan["items"][1]]}
    ask = call("plan", action="check", plan=redrawn)["next"]["ask"]
    assert "full plan total across all waves: $1.29" in ask and "`approve.ceiling_usd: 1.33`" in ask


# --- #20: an AI presenter tells how a hair supplement worked for them ----------------------------

REPORTED = ("Okay, real talk. My hair's been getting thinner up top. So I started taking this. "
            "It's got biotin and zinc, that's what's on the box. I take one tablet twice a day, morning and night.")


def _said(tmp_path, line, seen="A man holds the bottle up to the phone.", brief=None):
    ws = corekit.stage(tmp_path / "ws")
    items = [{"id": "c1", "job": "video", "seconds": 8, "says": line, "shots": [{"seconds": 8, "seen": seen}]}]
    plan = {"kind": "video", "items": items, "edit": {}, **({"brief": brief} if brief else {})}
    found = hooks.check_plan_hooks(ws, plan, {"id": "b"}, list(enumerate(items)), {})
    return [w for w in found if w.startswith("[made_up_testimony]")]


def test_the_reported_script_is_named_line_by_line(tmp_path):
    (found,) = _said(tmp_path, REPORTED, "A man holds a hair supplement bottle.")
    for line in ("My hair's been getting thinner up top.", "So I started taking this.", "I take one tablet twice a day, morning and night."):
        assert f'"{line}"' in found
    assert "on the box" not in found.split("No real person")[0] and "brief.real_testimonial" in found


@pytest.mark.parametrize("line, seen", [
    ("Two weeks in and I feel so much better.", "Collagen sachets on a counter."),
    ("Probala sam ga prije mjesec dana. Moja kosa je gušća.", "Bočica suplementa na stolu."),
    ("Koristim ga svako jutro.", "Serum za lice u ruci."),
    ("I'd been using it for a month.", "Hero shot:\nCollagen sachets."),
    ("Been on this for three weeks. I dropped ten pounds.", "A tub of whey protein."),
    ("I put it on every night.", "A body lotion bottle."),
    ("Popijem jednu ujutro.", "Kutija magnezijuma."),
    ("Kosa mi je gušća.", "Šampon na polici."),
])
def test_personal_use_and_results_are_named_in_the_languages_that_are_measured(tmp_path, line, seen):
    assert _said(tmp_path, line, seen)


@pytest.mark.parametrize("line, seen, brief", [
    ("This is a hair supplement. The box says one tablet twice a day. Look how small they are.", "A supplement bottle.", None),
    ("Can I take it with coffee? The label says yes.", "A supplement bottle.", None),
    ("I'm opening it now. Two layers, no plastic.", "A supplement box.", None),
    ("I'm taking the cap off now. I took it out of the box a minute ago.", "A supplement bottle.", None),
    ("I use the code SAVE10 here. It fits in my back pocket.", "A supplement bottle.", None),
    ("Koristim bijeli sto da se etiketa vidi.", "Bočica suplementa.", None),
    ("I use it to supplement the lesson with a quiz.", "A teacher at a desk.", None),
    ("I use it every morning, and the handle still feels new.", "A ceramic mug in a linen shirt's wrinkles.", None),
    (REPORTED, "A hair supplement bottle.", {"real_testimonial": "Marko P., a customer, agreed on 12 December to this use in ads."}),
])
def test_a_label_a_question_an_action_and_a_real_customer_pass(tmp_path, line, seen, brief):
    assert _said(tmp_path, line, seen, brief) == []


def test_the_product_may_be_named_by_the_cast_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(hooks.files, "asset", lambda ws, board, asset: {"name": "Bottle", "what": "a hair supplement", "signature": "amber glass"})
    ws = corekit.stage(tmp_path / "ws")
    plan = {"kind": "video", "items": [{"id": "c1", "job": "video", "assets": ["bottle"], "says": "I take one every day."}]}
    assert hooks._asks_for_a_real_person(ws, plan, {"id": "b_00000000"}, "", data.hook_rules()) == "hair supplement"


def test_the_ugc_script_pack_no_longer_asks_for_what_the_check_forbids():
    profile = json.dumps(data.script_profile("ugc-handheld-phone"))
    assert "first-person" not in profile and "real_testimonial" in profile


# --- a clip that is made and paid, and whose link comes later than its `success` ------------------

CLIP_URL = "https://cdn.example.com/free-grant-watermarked/96746.mp4"
NO_LINK = {"id": 96746, "actionStatus": "success", "watermarked": True, "videoUrl": None}


def _paid_clip(tmp_path, monkeypatch, looks):
    monkeypatch.setattr(openclips_api, "upload_reference", lambda *_, **__: "https://cdn.example.com/look.jpg")
    wire = Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", "preview_cost/"): {"tokenCost": 42, "sufficient": True},
        ("POST", "/generate/"): (202, {"id": 96746, "actionStatus": "processing", "tokenCost": 42}),
        ("GET", "/generated_creatives/96746/"): looks,
        ("GET", CLIP_URL): corekit.mp4(5.0, 720, 1280),
    })
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Free plan"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "product-commercial"})["board"]["id"]
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["720x1280"], "items": [
        {"id": "c1", "job": "video", "model": "openclips-video", "shape": "9:16", "seconds": 5, "resolution": "720p",
         "shots": [{"seconds": 5, "seen": "A watch turns on a dark stone."}]}]}
    checked = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert checked["ok"], checked["errors"]
    run_id = checked["run"]["id"]
    went = tools.call(ws, "generate", {"account": acc, "run": run_id, "approve": {
        "estimate": checked["estimate"]["digest"], "said": "yes, make it"}})
    ws = ws.for_account(acc)
    job = went["started"][0]["id"]
    corekit.work(ws.top)
    return ws, wire, run_id, job


def test_a_clip_whose_link_comes_late_is_fetched_and_not_paid_twice(one_key, monkeypatch, tmp_path):
    ws, wire, run_id, job = _paid_clip(tmp_path, monkeypatch, [NO_LINK, {**NO_LINK, "videoUrl": CLIP_URL}])
    first = corekit.job_json(ws, job)
    assert first["state"] == "accepted", first["error"]
    assert "media link is not there yet" in first["error"]
    jobs.run(ws, job)
    assert corekit.job_json(ws, job)["state"] == "done"
    assert len([c for c in _posts(wire, "") if "preview_cost" not in c["url"]]) == 1


def test_a_clip_whose_link_never_comes_keeps_its_task_and_is_looked_at_again(one_key, monkeypatch, tmp_path):
    looks = [NO_LINK, NO_LINK, {**NO_LINK, "videoUrl": CLIP_URL}]
    ws, wire, run_id, job = _paid_clip(tmp_path, monkeypatch, looks)
    path = next(ws.root.glob(f"runs/*/jobs/{job}.json"))
    first = json.loads(path.read_text())
    path.write_text(json.dumps({**first, "task": {**first["task"], "since": "2026-01-01T00:00:00Z"}}))
    jobs.run(ws, job)
    assert corekit.job_json(ws, job)["state"] == "uncertain"
    ask = where.run_next(ws, runs.view(ws, run_id))["ask"]
    assert "holds the task 96746. " in ask and "was not made" not in ask and "new yes" not in ask
    again = jobs.settle(ws, job, True, "it is there", task="96746")
    assert again["state"] == "accepted" and again["handle"] == first["handle"]      # the credits it cost stay with it
    corekit.work(ws)
    assert corekit.job_json(ws, job)["state"] == "done"
    assert len([c for c in _posts(wire, "") if "preview_cost" not in c["url"]]) == 1
