"""The board keeps what a person chose and approved (fix ticket 05): a chosen group of references
holds for every later round, a redo of a trial round leaves the style in use approved, a style
changed by hand is approved only with its words whole, a `study` picture leaves once, a take of
another style is not approved as it is, new words wait apart until a yes pays for them, a file
added again keeps its note, a file that only starts like a picture is refused, a consent given
again over a withdrawn one says so, and a face to a model that nobody tried with faces is
warned of. Each test plants the fault that the audit of the first slice found. Every model here
is made up."""
from __future__ import annotations

import json
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from core import media, tools
from tests import corekit
from tests.corekit import FORMAT, KIND, png, put

YES = "da"
MUG = {"asset": "mug", "kind": KIND, "name": "The red mug", "what": "enamel mug", "signature": "a chipped rim"}
REGISTRY = corekit.REGISTRY.replace("pictures: {max: 2}", "pictures: {max: 3}") + """
  easel-3:
    provider: easel
    api_id: easel-three-2026
    usd_per_image: 0.03
    price_read: 2026-11-01
    does: [image]
    takes: {text: {}, pictures: {max: 4}, faces: untested}
    makes: {sizes: {"1:1": 1024x1024}, format: png}
    prompt: {names: {picture: "Image {n}"}}
"""
NOOK = "nook"   # a made-up kind that someone else's picture may guide once
NOOK_SHEET = ("---\nsheet: nook\ntitle: One plate of a nook\nshape: \"1:1\"\nstudy: first\n"
              "identity: shows {name} as it is\nbound: shows {name}\nevidence: made up for a test\n---\n"
              "One wide plate of a single nook, with nobody in it: {line}\n")
SHOP = {"asset": "shop", "kind": NOOK, "name": "The corner shop", "what": "small corner shop", "signature": "a brass lamp"}
ANA = {"asset": "ana", "kind": corekit.FIGURE, "name": "Ana", "what": "woman, late twenties", "signature": "a copper bob"}
SELF = {"person": "alex", "name": "Alex", "statement": "I, Alex, agree that my own face is drawn on my boards.",
        "self": True, "adult": True}


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """One new board with three look references, made-up packs with a plate and a figure, and a
    made-up provider of a reading model and three picture models."""
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    (tmp_path / "packs" / "sheets" / f"{NOOK}.md").write_text(NOOK_SHEET)
    corekit.figure_layout(tmp_path / "packs")
    easel = corekit.easel(monkeypatch, tmp_path / "registry", REGISTRY)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Felt town"})["board"]["id"]
    s = SimpleNamespace(ws=ws, board=board, easel=easel, inbox=tmp_path / "in")
    files = [put(s.inbox, f"ref-{i}.png", png((40 * i + 10, 90, 160))) for i in range(3)]
    s.refs = [r["id"] for r in call(s, "cast", action="add_ref", files=files)["kept"]]
    return s


def call(s, tool: str, **args) -> dict:
    return tools.call(s.ws, tool, {"board": s.board, **args})


def learn(s, **args) -> dict:
    return call(s, "style", action="learn", **args)


def round_done(s, **args) -> dict:
    """One whole round, paid and made, as `next` leads it."""
    estimate = learn(s, **args)["estimate"]
    assert learn(s, approve={"estimate": estimate["digest"], "said": YES}, **args)["ok"]
    corekit.work(s.ws)
    step = call(s, "context")["next"]
    assert (step["who"], step["tool"]) == ("agent", "style") and step["args"]["action"] == "learn", step
    drawn = tools.call(s.ws, "style", step["args"])
    corekit.work(s.ws)
    return drawn


def show(s) -> dict:
    return call(s, "style", action="show")


def item(s, name: str) -> dict:
    return next(i for i in show(s)["items"] if i["id"] == name)


def decide(s, name: str, decision: str, seen: str, said: str = "to je to") -> dict:
    return call(s, "style", action="decide", item=name, decision=decision, seen=seen, said=said)


def newest_round(s) -> dict:
    return item(s, "style")["candidates"][-1]


def drawn(s, words: dict, **more) -> dict:
    """One take of an asset, paid and made. Returns the job's record."""
    out = call(s, "cast", action="draw", **words, **more)
    assert out["ok"], out["errors"]
    job = call(s, "cast", action="draw", asset=words["asset"], approve={"estimate": out["estimate"]["digest"], "said": YES},
               **{k: v for k, v in more.items() if k == "model"})["job"]["id"]
    corekit.work(s.ws)
    return corekit.job_json(s.ws, job)


def folder(s):
    return s.ws.root / "boards" / s.board


def decisions(s) -> list[dict]:
    return corekit.board_json(s.ws, s.board)["decisions"]


# --- audit 7: a chosen group of references holds for every later round --------------------------

def test_after_the_person_chose_a_group_every_later_round_reads_that_group_until_they_choose_again(studio):
    studio.easel.answer = {**corekit.ANSWER, "groups": [{"pictures": [1, 2], "look": "flat cartoon"},
                                                        {"pictures": [3], "look": "a photograph"}]}
    estimate = learn(studio)["estimate"]
    learn(studio, approve={"estimate": estimate["digest"], "said": YES})
    corekit.work(studio.ws)
    learn(studio, approve={"estimate": estimate["digest"], "said": YES})   # it stops: two looks
    studio.easel.answer = dict(corekit.ANSWER)
    group = studio.refs[:2]
    round_done(studio, references=group)
    decide(studio, "style", "redo", newest_round(studio)["seen"], said="toplije svjetlo")

    step = call(studio, "context")["next"]
    quoted = learn(studio)

    assert (step["who"], step["tool"]) == ("agent", "style") and step["args"]["action"] == "learn" and step["args"]["references"] == group, \
        "`next` carries the group that the person chose"
    assert quoted["ok"] and quoted["round"]["round"] == 3 and quoted["round"]["references"] == group
    chosen = {r["id"]: f"boards/{studio.board}/{r['file']}" for r in corekit.board_json(studio.ws, studio.board)["references"]}
    assert {g["file"] for g in quoted["estimate"]["leaves"]} == {chosen[i] for i in group}, "the estimate lists only its files"
    assert quoted["next"]["args"]["references"] == group, "the yes is carried with the group"
    paid = learn(studio, approve={"estimate": quoted["estimate"]["digest"], "said": YES})
    assert paid["ok"] and paid["round"]["references"] == group
    corekit.work(studio.ws)
    again = learn(studio, references=[studio.refs[2]])
    assert again["round"]["references"] == [studio.refs[2]], "the person may choose again"


# --- audit 8: a redo of a trial round leaves the style in use approved ---------------------------

def test_a_redo_of_a_trial_round_leaves_the_approved_style_approved_and_a_draw_and_a_plan_go_on(studio):
    round_done(studio)
    assert decide(studio, "style", "approve", newest_round(studio)["seen"])["ok"]
    in_use = item(studio, "style")["seen"]
    round_done(studio)

    out = decide(studio, "style", "redo", newest_round(studio)["seen"], said="manje šavova")

    style = next(i for i in out["items"] if i["id"] == "style")
    assert out["ok"] and (style["state"], style["seen"]) == ("approved", in_use), "the style in use stays approved"
    assert out["board"]["state"] == "approved"
    assert (out["next"]["who"], out["next"]["tool"]) == ("agent", "style") and out["next"]["args"]["action"] == "learn" and "manje šavova" in out["next"]["why"]
    draw = call(studio, "cast", action="draw", **MUG)
    assert draw["ok"], draw["errors"]
    job = drawn(studio, MUG)
    assert decide(studio, "mug", "approve", item(studio, "mug")["seen"])["ok"]
    plan = {"version": 1, "kind": "static", "format": FORMAT, "board": studio.board, "sizes": ["1024x1024"],
            "items": [{"id": "bg", "job": "image", "shape": "1:1", "assets": ["mug"], "seen": "The mug on a table."},
                      {"id": "p1", "job": "panel", "refs": ["bg"]}]}
    checked = tools.call(studio.ws, "plan", {"action": "check", "plan": plan})
    assert checked["ok"], checked["errors"]
    assert job["state"] == "done"


# --- audit 19: a style changed by hand is approved only with its words whole -------------------------

def test_an_approval_of_the_style_as_it_stands_checks_its_words_and_names_the_part_and_the_fix(studio):
    round_done(studio)
    decide(studio, "style", "approve", newest_round(studio)["seen"])
    path = folder(studio) / "style.md"
    head, body = path.read_text().split("---\n", 2)[1:]
    path.write_text("---\n" + head + "---\n" + body.replace("## Finish\nSoft light from the left.\n\n", ""))
    style = item(studio, "style")
    assert style["state"] == "stale"
    before = corekit.tree(folder(studio))

    out = decide(studio, "style", "approve", style["seen"], said="ručno sam ga skratio")

    assert not out["ok"]
    (error,) = out["errors"]
    assert (error["class"], error["field"], error["rule"]) == ("style", "Finish", "a style has the part `Finish`")
    assert "Add `## Finish`" in error["fix"]
    assert corekit.tree(folder(studio)) == before, "a refused approval writes nothing"
    path.write_text("---\n" + head + "---\n" + body.replace("Soft light from the left.", "Soft light from the right."))
    whole = decide(studio, "style", "approve", item(studio, "style")["seen"], said="desno je bolje")
    assert whole["ok"] and whole["items"][0]["state"] == "approved", "a hand edit with every part whole is approved"


# --- the question for a round's yes counts each file that leaves once -------------------------------

def test_the_question_for_a_rounds_yes_counts_each_file_that_leaves_once(studio):
    out = learn(studio)

    assert len(out["estimate"]["leaves"]) == 12, "the reading and each test picture take the three references"
    assert "3 file(s) of the workspace go with them" in out["next"]["ask"]


def test_the_question_for_a_draw_counts_each_file_that_leaves_once(studio):
    out = call(studio, "cast", action="draw", **MUG)

    assert "no file leaves the workspace" in out["next"]["ask"]
    shop = [put(studio.inbox, f"shop-{i}.png", png((70, 70 + i, 9))) for i in range(2)]
    call(studio, "cast", action="add_ref", files=shop, rights="mine", shows="shop")
    two = call(studio, "cast", action="draw", **SHOP)
    assert len({g["file"] for g in two["estimate"]["leaves"]}) == 2 and "2 file(s) of the workspace go with them" in two["next"]["ask"]


# --- audit 4: a `study` picture leaves with the first take only ---------------------------------------

def test_a_study_picture_leaves_once_also_when_a_second_take_is_asked_while_the_first_still_runs(studio):
    (ref,) = [r["id"] for r in call(studio, "cast", action="add_ref", files=[put(studio.inbox, "shop.png", png((5, 6, 7)))],
                                    shows="shop")["kept"]]
    first = call(studio, "cast", action="draw", **SHOP)
    started = call(studio, "cast", action="draw", asset="shop", approve={"estimate": first["estimate"]["digest"], "said": YES})
    assert started["ok"] and len(first["estimate"]["leaves"]) == 1

    second = call(studio, "cast", action="draw", asset="shop")   # the first take has not run yet

    assert second["ok"] and second["estimate"]["leaves"] == [] and "Image 1" not in second["prompt"]
    assert any(f"The `study` picture(s) {ref} guided the first draw of shop once" in w for w in second["warnings"])
    again = call(studio, "cast", action="draw", asset="shop", approve={"estimate": second["estimate"]["digest"], "said": YES})
    assert again["ok"] and again["job"]["id"] != started["job"]["id"]
    same = call(studio, "cast", action="draw", asset="shop", approve={"estimate": first["estimate"]["digest"], "said": YES})
    assert same["ok"] and same["job"]["id"] == started["job"]["id"], "the first yes still names its own take"
    corekit.work(studio.ws)
    sent = [r["leaves"] for r in (corekit.job_json(studio.ws, started["job"]["id"]), corekit.job_json(studio.ws, again["job"]["id"]))]
    assert [len(gone) for gone in sent] == [1, 0]
    assert sum(1 for request in studio.easel.sent if request.get("image")) == 1, "the picture left once"


# --- audit 9: a take of another style is not approved as it is ---------------------------------------

def test_a_take_drawn_in_another_style_is_not_approved_and_the_answer_names_both_styles_and_offers_a_new_take(studio):
    drawn(studio, MUG)   # drawn in the style that the board starts in
    old = item(studio, "mug")["candidates"][-1]
    round_done(studio)
    decide(studio, "style", "approve", newest_round(studio)["seen"], said="novi stil")
    mug = item(studio, "mug")
    assert mug["candidates"][-1]["in_style_now"] is False
    count = len(decisions(studio))

    out = decide(studio, "mug", "approve", mug["candidates"][-1]["seen"])

    assert not out["ok"]
    (error,) = out["errors"]
    assert error["field"] == "seen" and old["style"] in error["got"] and item(studio, "style")["seen"] in error["got"]
    assert "Cut from felt" in error["got"] and "round 1" in error["got"], "both styles are named as a person knows them"
    assert (out["next"]["who"], out["next"]["tool"], out["next"]["args"]) == ("agent", "cast", {"action": "draw", "board": studio.board, "asset": "mug"})
    assert len(decisions(studio)) == count and item(studio, "mug")["state"] == "draft"
    plan = {"version": 1, "kind": "static", "format": FORMAT, "board": studio.board, "sizes": ["1024x1024"],
            "items": [{"id": "bg", "job": "image", "shape": "1:1", "assets": ["mug"], "seen": "The mug on a table."},
                      {"id": "p1", "job": "panel", "refs": ["bg"]}]}
    checked = tools.call(studio.ws, "plan", {"action": "check", "plan": plan})
    assert not checked["ok"] and checked["errors"][0]["class"] == "missing", "no plan binds it"
    redo = decide(studio, "mug", "redo", mug["candidates"][-1]["seen"], said="u novom stilu")
    assert redo["ok"], "a redo of it is still taken"


# --- audit 18: new words wait apart until a yes pays for them ----------------------------------------

def test_board_draw_with_other_words_and_no_yes_changes_nothing_of_an_approved_asset(studio):
    drawn(studio, MUG)
    decide(studio, "mug", "approve", item(studio, "mug")["seen"])
    asset = folder(studio) / "assets" / "mug" / "asset.json"
    kept = asset.read_bytes()

    quoted = call(studio, "cast", action="draw", asset="mug", signature="matt blue enamel")
    wrong = call(studio, "cast", action="draw", asset="mug", signature="a dented base", approve={"estimate": "0" * 16, "said": YES})
    quoted = call(studio, "cast", action="draw", asset="mug", signature="matt blue enamel")
    low = call(studio, "cast", action="draw", asset="mug", approve={"estimate": quoted["estimate"]["digest"], "said": YES, "ceiling_usd": 0.001})

    assert quoted["ok"] and "matt blue enamel" in quoted["prompt"] and quoted["asset"]["signature"] == "matt blue enamel"
    assert any("kept apart" in w for w in quoted["warnings"])
    assert not wrong["ok"] and not low["ok"] and low["errors"][0]["field"] == "approve.ceiling_usd"
    assert asset.read_bytes() == kept, "the approved asset's words are not changed"
    assert item(studio, "mug")["state"] == "approved"
    sent = len(studio.easel.sent)

    paid = call(studio, "cast", action="draw", asset="mug", approve={"estimate": quoted["estimate"]["digest"], "said": YES})

    assert paid["ok"] and paid["asset"]["signature"] == "matt blue enamel", "the yes pays for the words kept apart"
    assert json.loads(asset.read_text())["signature"] == "matt blue enamel"
    corekit.work(studio.ws)
    assert len(studio.easel.sent) == sent + 1 and "matt blue enamel" in studio.easel.sent[-1]["prompt"]
    assert not (folder(studio) / "assets" / "mug" / "proposed.json").exists(), "nothing waits apart once it is paid"


def test_a_new_asset_still_saves_its_words_with_its_first_estimate(studio):
    out = call(studio, "cast", action="draw", **MUG)

    assert out["ok"] and json.loads((folder(studio) / "assets" / "mug" / "asset.json").read_text())["signature"] == "a chipped rim"


# --- audit 21: a file added again, a file that only starts like a picture, a consent again ------------

def test_board_add_of_a_kept_file_keeps_its_note_unless_the_call_gives_a_new_one_and_says_what_changed(studio):
    path = put(studio.inbox, "licensed.png", png((1, 2, 3)))
    (ref,) = [r["id"] for r in call(studio, "cast", action="add_ref", files=[path], rights="licensed", note="agency contract 41")["kept"]]

    mine = call(studio, "cast", action="add_ref", files=[path], rights="mine")
    row = next(r for r in corekit.board_json(studio.ws, studio.board)["references"] if r["id"] == ref)
    assert (row["rights"], row["note"]) == ("mine", "agency contract 41"), "the note is the only record of a licence"
    assert mine["warnings"] == [f"The claim on {ref} changed: it was `licensed` and is now `mine`. Its note is kept: `agency contract 41`."]

    noted = call(studio, "cast", action="add_ref", files=[path], note="contract 42")
    row = next(r for r in corekit.board_json(studio.ws, studio.board)["references"] if r["id"] == ref)
    assert (row["rights"], row["note"]) == ("mine", "contract 42")
    assert noted["warnings"] == [f"The note on {ref} changed: it was `agency contract 41` and is now `contract 42`."]


def whole(kind: str) -> bytes:
    picture = np.full((8, 8, 3), (30, 90, 200), np.uint8)
    return cv2.imencode(kind, picture)[1].tobytes()


@pytest.mark.parametrize("name, blob", [
    ("cut.png", png()[:-12]),                                   # the end of the file is gone
    ("head.png", b"\x89PNG\r\n\x1a\n" + b"words, not a picture" * 4),   # only its first bytes are a picture's
    ("bad.png", png()[:40] + bytes([png()[40] ^ 1]) + png()[41:]),   # one byte changed inside a part
    ("cut.jpg", whole(".jpg")[:-40]),
    ("head.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + bytes(32)),
    ("cut.webp", whole(".webp")[:-6]),
    ("head.heic", b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + bytes(16)),
])
def test_board_add_refuses_a_file_that_only_starts_like_a_picture(studio, name, blob):
    path = put(studio.inbox, name, blob)
    before = corekit.tree(folder(studio))

    out = call(studio, "cast", action="add_ref", files=[path])

    assert not out["ok"] and out["kept"] == []
    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"]) == ("file", "files[0]", path)
    assert error["rule"].startswith("a reference is a whole picture") and "again" in error["fix"]
    assert corekit.tree(folder(studio)) == before


def test_a_whole_picture_of_each_kind_is_kept(studio):
    files = [put(studio.inbox, "a.jpg", whole(".jpg")), put(studio.inbox, "b.webp", whole(".webp")),
             put(studio.inbox, "c.heic", corekit.HEIC), put(studio.inbox, "d.png", png((9, 9, 9)))]

    out = call(studio, "cast", action="add_ref", files=files)

    assert out["ok"] and len(out["kept"]) == 4
    assert [media.whole(blob) for blob in (corekit.JPEG, corekit.WEBP, corekit.HEIC)] == ["JPEG", "WebP", "HEIC"]


def test_a_consent_added_again_over_a_withdrawn_record_says_so(studio):
    tools.call(studio.ws, "cast", {"action": "consent", **SELF})
    path = studio.ws.root / "people" / "alex.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "withdrawn": "2026-11-25T09:00:00Z"}))

    out = tools.call(studio.ws, "cast", {"action": "consent", **SELF})

    assert out["ok"] and "withdrawn" in out["did"] and json.loads(path.read_text())["withdrawn"] is None
    assert any("withdrawn on 2026-11-25T09:00:00Z" in w for w in out["warnings"])


# --- a face goes to a model whose record says that nobody tried faces on it --------------------------

def test_board_draw_warns_when_a_picture_of_a_face_goes_to_a_model_whose_record_has_not_tested_faces(studio):
    call(studio, "cast", action="add_ref", files=[put(studio.inbox, "ana.png", png((90, 80, 70)))], rights="mine", shows="ana")

    out = call(studio, "cast", action="draw", **ANA, real=False, model="easel-3")
    plain = call(studio, "cast", action="draw", asset="mug", kind=KIND, name="The red mug", what="enamel mug",
                 signature="a chipped rim", model="easel-3")

    assert out["ok"], out["errors"]
    assert any("easel-3" in w and "`untested`" in w and "face" in w for w in out["warnings"])
    assert not any("`untested`" in w for w in plain["warnings"]), "a picture with no face is not warned of"
