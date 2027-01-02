"""A figure and a plate in the board's style (ticket 04): a sheet layout is data, identity pictures
are bound as the model's record says and inside its limit, a real person needs their consent on
record, someone else's picture never shows who a real person is, each asset keeps one line and
the style it was drawn in, and an exact file is never drawn. Every provider here is made up."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from core import data, prompt, tools
from tests import corekit
from tests.corekit import png, put
from tests.test_core_board import Page

FIGURE, NOOK = "doll", "nook"   # made-up kinds: one that shows people, one that someone else's picture may guide once
FIGURE_SHEET = ("---\nsheet: doll\ntitle: Three views of one figure\nshape: \"1:1\"\npeople: true\n"
                "identity: shows {name} as they are\nbound: shows {name} from three sides\nevidence: made up for a test\n---\n"
                "One sheet of one figure at one scale on one empty ground: {line}\n\nThree views, the same figure in each.\n")
NOOK_SHEET = ("---\nsheet: nook\ntitle: One plate of a nook\nshape: \"1:1\"\nstudy: first\n"
              "identity: shows {name} as it is\nbound: shows {name}\nevidence: made up for a test\n---\n"
              "One wide plate of a single nook, with nobody in it: {line}\n\nNo person is in the frame.\n")
# A second picture model: it takes more pictures, and a picture of a face as it is.
REGISTRY = corekit.REGISTRY + """
  easel-2:
    provider: easel
    api_id: easel-two-2026
    usd_per_image: 0.04
    price_read: 2026-11-01
    does: [image]
    takes: {text: {}, pictures: {max: 4}, faces: any}
    makes: {sizes: {"1:1": 1024x1024}, format: png}
    prompt: {names: {picture: "Image {n}"}}
"""
ANA = {"asset": "ana", "kind": FIGURE, "name": "Ana", "what": "woman, late twenties",
       "signature": "short copper bob, round green glasses and a gap in her front teeth"}
ANA_LINE = "Ana, woman, late twenties, with short copper bob, round green glasses and a gap in her front teeth."
SHOP = {"asset": "shop", "kind": NOOK, "name": "The corner shop", "what": "small corner shop",
        "signature": "a green tiled counter, a brass lamp and one tall arched window"}
SELF = {"person": "alex", "name": "Alex", "statement": "I, Alex, agree that my own face is drawn on my boards.",
        "self": True, "adult": True}
YES = "da, crtaj (yes, do it)"


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """A workspace with one new board, made-up packs with two more kinds, and a made-up provider
    with two picture models."""
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    (tmp_path / "packs" / "sheets" / f"{FIGURE}.md").write_text(FIGURE_SHEET)
    (tmp_path / "packs" / "sheets" / f"{NOOK}.md").write_text(NOOK_SHEET)
    easel = corekit.easel(monkeypatch, tmp_path / "registry", REGISTRY)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})["board"]["id"]
    return SimpleNamespace(ws=ws, board=board, easel=easel, inbox=tmp_path / "inbox")


def draw(s, words: dict, **more) -> dict:
    return tools.call(s.ws, "cast", {"action": "draw", "board": s.board, **words, **more})


def pay(s, asset: str, estimate: dict, **more) -> dict:
    return tools.call(s.ws, "cast", {"action": "draw", "board": s.board, "asset": asset,
                                     "approve": {"estimate": estimate["digest"], "said": YES}, **more})


def drawn(s, words: dict, **more) -> dict:
    """One take of an asset, paid and made. Returns the job's record."""
    out = draw(s, words, **more)
    assert out["ok"], out["errors"]
    job = pay(s, words["asset"], out["estimate"], **{k: v for k, v in more.items() if k == "model"})["job"]["id"]
    corekit.work(s.ws)
    return corekit.job_json(s.ws, job)


def identity(s, asset: str, count: int, rights: str = "mine") -> list[str]:
    files = [put(s.inbox, f"{asset}-{i}.png", png((10 + i, 20, 30))) for i in range(count)]
    out = tools.call(s.ws, "cast", {"action": "add_ref", "board": s.board, "files": files, "rights": rights, "shows": asset})
    assert out["ok"], out["errors"]
    return [r["id"] for r in out["kept"]]


def show(s) -> tuple[dict, Page]:
    out = tools.call(s.ws, "style", {"action": "show", "board": s.board})
    return out, Page((s.ws.root / out["page"]).read_text())


def item(s, asset: str) -> dict:
    return next(i for i in show(s)[0]["items"] if i["id"] == asset)


def approve(s, asset: str, said: str = "to je to") -> dict:
    return tools.call(s.ws, "style", {"action": "decide", "board": s.board, "item": asset, "decision": "approve",
                                      "seen": item(s, asset)["seen"], "said": said})


def nothing_sent(s, before: dict) -> None:
    assert s.easel.sent == [] and s.ws.host.waiting == [] and s.ws.host.held == []
    assert corekit.tree(s.ws.root / "boards") == before, "a refused call changes nothing"


# --- a figure's sheet and a plate: the layouts are data ---------------------------------------

def test_a_figure_returns_an_estimate_and_after_a_yes_one_sheet_in_the_layout_of_its_kind(studio):
    out = draw(studio, ANA, real=False)

    assert out["ok"] and out["did"] == "board draw: nothing spent; a yes is needed" and studio.easel.sent == []
    assert out["prompt"].startswith(f"One sheet of one figure at one scale on one empty ground: {ANA_LINE}")
    assert out["asset"]["line"] == ANA_LINE and out["asset"]["real"] is False

    record = pay(studio, "ana", out["estimate"])
    corekit.work(studio.ws)

    job = corekit.job_json(studio.ws, record["job"]["id"])
    assert job["state"] == "done" and job["files"][0]["file"].endswith("assets/ana/default-r1-a.png")
    assert len(studio.easel.sent) == 1 and studio.easel.sent[0]["prompt"] == out["prompt"]


def test_a_plate_is_asked_for_with_nobody_in_it(studio):
    out = draw(studio, SHOP)

    assert out["ok"] and "with nobody in it" in out["prompt"] and "No person is in the frame." in out["prompt"]


def test_a_new_asset_of_a_kind_that_shows_people_says_whether_it_is_a_real_person(studio):
    before = corekit.tree(studio.ws.root / "boards")

    out = draw(studio, ANA)
    wrong = draw(studio, SHOP, real=True, person="alex")

    assert [(e["field"], e["rule"]) for e in out["errors"]] == [
        ("real", "a new asset of a kind that shows people says whether it is a real person")]
    assert ("real", "only an asset of a kind that shows people is a real person") in [(e["field"], e["rule"]) for e in wrong["errors"]]
    assert wrong["errors"][0]["allowed"] == [FIGURE]
    nothing_sent(studio, before)


@pytest.mark.parametrize("kind, shape, says", [
    ("character", "16:9", ["three-view", "neutral medium-grey", "three-quarter", "crops cleanly through the neck"]),
    ("presenter-portrait", "9:16", ["raw unedited vertical 9:16", "upper-third safe band", "strictly closed relaxed mouth", "unretouched"]),
    ("place", "16:9", ["with nobody in it", "empty of people", "at eye level"]),
])
def test_the_shipped_layouts_give_an_estimate_from_the_real_registry_with_every_provider_closed(tmp_path, kind, shape, says):
    """The layouts that ship are files of `packs/sheets/`; the code names neither of them, which
    `make check` holds (`check_core`). The estimate is built with the network closed."""
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})["board"]["id"]
    layout = data.sheet(kind)
    real = {"real": False} if layout.get("people") else {}

    out = tools.call(ws, "cast", {"action": "draw", "board": board, "asset": "it", "kind": kind, "name": "Mara", "what": "a thing",
                                  "signature": "one mark", **real})

    assert out["ok"], out["errors"]
    assert layout["shape"] == shape and all(word in out["prompt"].lower() for word in (w.lower() for w in says))
    assert out["prompt"].count("Mara, a thing, with one mark.") == 1
    assert ws.host.waiting == [] and not (ws.root / "boards" / board / "jobs").exists()


# --- identity pictures: bound as the record says, inside its limit ----------------------------

def test_identity_pictures_go_first_named_as_the_record_says_and_the_style_fills_the_room_left(studio):
    refs = identity(studio, "shop", 2)

    out = draw(studio, SHOP)

    assert out["prompt"].startswith("Image 1 shows The corner shop as it is. Image 2 shows The corner shop as it is.")
    assert [gone["file"].rsplit("/", 1)[-1][:8] for gone in out["estimate"]["leaves"]] == [r[2:] for r in refs]
    assert all(gone["to"] == "easel" for gone in out["estimate"]["leaves"])
    assert item(studio, "shop")["identity"] == refs


def test_the_sheet_of_a_place_takes_no_skin_cues_and_no_face_lock_and_a_figure_takes_both(studio, tmp_path, monkeypatch):
    (tmp_path / "registry" / "models.yaml").write_text(REGISTRY.replace(   # photographic models: cues and a lock for faces
        'names: {picture: "Image {n}"}}', 'names: {picture: "Image {n}"}, realism_cues: ["Visible skin pores."], '
        'reference_lock: "{shows}. Keep the face"}'))
    monkeypatch.setattr(prompt, "is_photographic", lambda style, meta=None: True)
    identity(studio, "shop", 1)
    place = draw(studio, SHOP)["prompt"]
    identity(studio, "ana", 1)   # the helper's first picture again: from now on it shows Ana
    figure = draw(studio, ANA, real=False, model="easel-2")["prompt"]

    assert place.startswith("Image 1 shows The corner shop as it is.\n\n")
    assert "Keep the face" not in place and "Visible skin pores." not in place
    assert figure.startswith("Image 1 shows Ana as they are. Keep the face.\n\n") and "Visible skin pores." in figure


def test_identity_pictures_that_the_model_cannot_take_are_refused_before_any_spend_with_the_models_that_fit(studio):
    identity(studio, "shop", 3)   # the default model takes two
    before = corekit.tree(studio.ws.root / "boards")

    out = draw(studio, SHOP)

    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"]) == ("model", "pictures", 3)
    assert error["rule"] == "easel-1 takes at most 2 picture(s) with one request" and error["fits"] == ["easel-2"]
    assert "easel-2" in error["fix"] and "estimate" not in out
    nothing_sent(studio, before)
    fits = draw(studio, SHOP, model="easel-2")
    assert fits["ok"] and fits["estimate"]["rows"][0]["model"] == "easel-2" and len(fits["estimate"]["leaves"]) == 3
    assert fits["next"]["args"]["model"] == "easel-2", "the yes is carried with the model that the estimate is for"


def test_a_face_goes_only_to_a_model_whose_record_takes_a_face(studio):
    identity(studio, "ana", 1)
    before = corekit.tree(studio.ws.root / "boards")

    out = draw(studio, ANA, real=False)

    (error,) = out["errors"]
    assert error["rule"] == "easel-1 takes a picture of a person's face as it is, by its record" and error["fits"] == ["easel-2"]
    nothing_sent(studio, before)
    job = drawn(studio, ANA, real=False, model="easel-2")
    assert job["model"] == "easel-2" and len(studio.easel.sent[0]["image"]) == 1


# --- a real person: only with consent on record, and only the user's own ----------------------

def test_a_real_person_with_no_record_of_consent_sends_nothing_and_writes_nothing(studio):
    identity(studio, "ana", 1)
    before = corekit.tree(studio.ws.root / "boards")

    out = draw(studio, ANA, real=True, person="alex", model="easel-2")
    bare = draw(studio, ANA, real=True, model="easel-2")

    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"]) == ("rights", "person", "alex")
    assert error["rule"] == "a real person is drawn only with their record of consent in the workspace" and "`cast` (`action: consent`)" in error["fix"]
    assert [(e["field"], e["rule"]) for e in bare["errors"]] == [("person", "a real person names their record of consent")]
    nothing_sent(studio, before)


def test_the_users_own_record_of_consent_lets_their_figure_be_drawn(studio):
    identity(studio, "ana", 1)
    saved = tools.call(studio.ws, "cast", {"action": "consent", **SELF})

    out = draw(studio, ANA, real=True, person="alex", model="easel-2")

    assert saved["ok"] and saved["files"] == ["people/alex.json"]
    record = json.loads((studio.ws.root / "people" / "alex.json").read_text())
    assert (record["self"], record["adult"], record["covers"], record["how"], record["withdrawn"]) == (True, True, ["face"], "told", None)
    assert record["statement"] == SELF["statement"]
    assert out["ok"] and out["asset"]["person"] == "alex" and len(out["estimate"]["leaves"]) == 1
    assert tools.call(studio.ws, "cast", {"action": "consent", **SELF})["did"] == "person add: the record of alex is kept already; nothing changed"


def test_only_the_users_own_face_and_an_adults_is_drawn_with_self_consent(studio):
    other = tools.call(studio.ws, "cast", {"action": "consent", **SELF, "person": "ana", "self": False})
    young = tools.call(studio.ws, "cast", {"action": "consent", **SELF, "adult": False})
    # A record written by hand that is not the user's own is refused by the draw as well.
    (studio.ws.root / "people").mkdir(parents=True, exist_ok=True)
    (studio.ws.root / "people" / "ana.json").write_text(json.dumps({
        "version": 1, "id": "ana", "name": "Ana", "adult": True, "self": False, "covers": ["face"], "statement": "Ana agreed.",
        "how": "told", "by": "local", "at": "2026-11-24T10:00:00Z", "withdrawn": None}))
    before = corekit.tree(studio.ws.root / "boards")

    out = draw(studio, ANA, real=True, person="ana", model="easel-2")

    assert other["errors"][0]["rule"].startswith("a personal consent record must be the user's own")
    assert young["errors"][0]["rule"] == "a real person who is drawn is an adult"
    assert [e["rule"] for e in out["errors"]] == ["only the user's own face is drawn with self-consent"]
    nothing_sent(studio, before)


def test_a_withdrawn_or_changed_consent_sends_nothing_more_and_makes_the_approved_figure_stale(studio):
    tools.call(studio.ws, "cast", {"action": "consent", **SELF})
    drawn(studio, ANA, real=True, person="alex")
    approve(studio, "ana")
    assert item(studio, "ana")["state"] == "approved"
    path = studio.ws.root / "people" / "alex.json"
    record = json.loads(path.read_text())
    path.write_text(json.dumps({**record, "withdrawn": "2026-11-25T09:00:00Z"}))
    sent = len(studio.easel.sent)

    out = draw(studio, {"asset": "ana"})

    assert item(studio, "ana")["state"] == "stale"
    assert [e["rule"] for e in out["errors"]] == ["the consent is not withdrawn"] and len(studio.easel.sent) == sent


# --- someone else's picture -------------------------------------------------------------------

def test_a_study_picture_is_never_the_identity_of_a_real_person_or_of_a_figure(studio):
    tools.call(studio.ws, "cast", {"action": "consent", **SELF})
    identity(studio, "ana", 1, rights="study")
    before = corekit.tree(studio.ws.root / "boards")

    real = draw(studio, ANA, real=True, person="alex", model="easel-2")
    invented = draw(studio, ANA, real=False, model="easel-2")

    assert [(e["class"], e["rule"]) for e in real["errors"]] == [
        ("rights", "a `study` picture, someone else's, is never the identity of a real person")]
    assert invented["errors"][0]["rule"] == f"a `study` picture never shows who a {FIGURE} is"
    assert invented["errors"][0]["allowed"] == [NOOK]
    nothing_sent(studio, before)


def test_a_study_picture_guides_the_first_draw_of_a_plate_once(studio):
    (ref,) = identity(studio, "shop", 1, rights="study")

    first = drawn(studio, SHOP)
    again = draw(studio, {"asset": "shop"})

    assert [gone["file"].rsplit("/", 1)[-1][:8] for gone in first["leaves"]] == [ref[2:]]
    assert first["leaves"][0]["to"] == "easel", "the job record says which file went to which provider"
    assert again["ok"] and again["estimate"]["leaves"] == [] and "Image 1" not in again["prompt"]
    assert again["warnings"] == [f"The `study` picture(s) {ref} guided the first draw of shop once: this take is drawn without them."]


# --- one fixed line, and the style it was drawn in --------------------------------------------

def test_the_line_of_an_asset_stands_byte_for_byte_in_every_prompt_that_names_it(studio):
    """The line is written once from the asset's words. It stands unchanged in the prompt of every
    take, in another model's prompt and in the prompt of a plan that names the asset by its id;
    the asset is described nowhere else in them."""
    line = draw(studio, SHOP)["asset"]["line"]
    first = drawn(studio, SHOP)["prompt"]
    second = draw(studio, {"asset": "shop"})["prompt"]
    other = draw(studio, {"asset": "shop"}, model="easel-2")["prompt"]
    approve(studio, "shop")
    plan = {"version": 1, "kind": "static", "format": corekit.FORMAT, "board": studio.board, "sizes": ["1024x1024"],
            "items": [{"id": "bg", "job": "image", "shape": "1:1", "assets": ["shop"], "seen": "A cat sleeps on the counter."},
                      {"id": "p1", "job": "panel", "refs": ["bg"]}]}
    checked = tools.call(studio.ws, "plan", {"action": "check", "plan": plan})
    assert checked["ok"], checked["errors"]
    scene = checked["prompts"]["bg"]   # a plan names the asset by its id; the platform writes its line

    assert line == prompt.line(SHOP) == "The corner shop, small corner shop, with a green tiled counter, a brass lamp and one tall arched window."
    for words in (first, second, other, scene):
        assert words.count(line) == 1 and words.count(SHOP["signature"]) == 1, "the line, and no other description"


def test_each_take_keeps_the_style_it_was_drawn_in_and_a_new_style_makes_the_asset_stale(studio):
    drawn(studio, SHOP)
    approve(studio, "shop")
    was = show(studio)[0]["items"][0]["seen"]
    take = json.loads((studio.ws.root / "boards" / studio.board / "assets" / "shop" / "asset.json").read_text())["takes"][0]
    assert take["style"] == was
    # A style that the board takes now, other than the one the shop was drawn and approved in.
    (studio.ws.root / "boards" / studio.board / "style.md").write_text(
        "---\nversion: 1\ntitle: Paper\npictures: []\n---\n## Drawn\nEverything is folded from paper.\n")
    style = show(studio)[0]["items"][0]
    tools.call(studio.ws, "style", {"action": "decide", "board": studio.board, "item": "style", "decision": "approve",
                                    "seen": style["seen"], "said": "papir"})

    shop = item(studio, "shop")

    assert style["seen"] != was and shop["state"] == "stale"
    assert shop["why"] == "the board's style changed after it was approved: it is not drawn again by itself"
    (candidate,) = shop["candidates"]
    assert candidate["style"] == was and candidate["in_style_now"] is False
    assert f"Drawn in the style {was}: another style than the board's now" in show(studio)[1].text()


# --- an exact file ----------------------------------------------------------------------------

LOGO = b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg" width="12" height="4"><rect width="12" height="4"/></svg>\n'


def keep(s, blob: bytes = LOGO, **more) -> dict:
    return tools.call(s.ws, "cast", {"action": "keep", "board": s.board, "asset": "logo", "file": put(s.inbox, "logo.svg", blob),
                                     "name": "The logo", "what": "the wordmark, dark on clear", "rights": "mine", **more})


def test_an_exact_file_is_kept_byte_for_byte_and_no_model_draws_it(studio):
    out = keep(studio)

    logo = out["asset"]
    assert out["ok"] and (logo["kind"], logo["state"], logo["why"]) == ("exact", "approved", "kept as the person gave it: no model draws it")
    assert logo["file"].endswith(".png") and (studio.ws.root / logo["file"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert out["files"][0].endswith(".svg") and (studio.ws.root / out["files"][0]).read_bytes() == LOGO
    before = corekit.tree(studio.ws.root / "boards")

    redraw = draw(studio, {"asset": "logo", "signature": "a new mark"})
    again = keep(studio)
    other = keep(studio, LOGO.replace(b"12", b"14"))

    assert redraw["errors"][0]["rule"] == "an exact file is never drawn by a model"
    assert again["ok"] and again["files"] == [] and again["did"] == "board keep: logo is kept already; nothing changed"
    assert other["errors"][0]["rule"] == "an asset id names one thing: a kept exact file is never replaced"
    nothing_sent(studio, before)
    page = show(studio)[1]
    assert ("img", {"src": "../" + logo["file"].removeprefix(f"boards/{studio.board}/"), "alt": "logo", "loading": "lazy"}) in page.tags


def test_an_exact_file_is_never_someone_elses_and_a_changed_file_is_stale(studio):
    study = keep(studio, rights="study")
    words = keep(studio, b"just words")

    assert study["errors"][0]["field"] == "rights" and study["errors"][0]["allowed"] == ["mine", "licensed", "reference"]
    assert words["errors"][0]["class"] == "file"
    assert not (studio.ws.root / "boards" / studio.board / "assets").exists()
    logo = keep(studio)["asset"]
    (studio.ws.root / logo["file"]).write_bytes(LOGO + b"<!-- changed -->")
    assert item(studio, "logo")["state"] == "stale"


# --- the page ---------------------------------------------------------------------------------

def test_the_page_shows_each_assets_line_whose_it_is_its_identity_pictures_and_what_was_sent(studio):
    refs = identity(studio, "shop", 1)
    drawn(studio, SHOP)
    tools.call(studio.ws, "cast", {"action": "consent", **SELF})
    draw(studio, ANA, real=True, person="alex")

    text = show(studio)[1].text()

    assert f"Its line in every prompt: {prompt.line(SHOP)}" in text and f"Identity pictures: {refs[0]}" in text
    assert "A real person, with the consent of alex" in text and f"shows shop" in text
    assert f"Sent with it, in order: {refs[0][2:]}" in text


def test_an_asset_cannot_take_an_id_that_the_board_itself_uses(studio):
    out = draw(studio, {**SHOP, "asset": "look"})
    kept = keep(studio, asset="look")

    assert out["errors"][0]["rule"] == kept["errors"][0]["rule"] == "an asset has an id of its own"


def test_the_same_exact_file_with_other_words_keeps_its_words_and_says_so(studio):
    keep(studio)

    again = keep(studio, what="another wordmark")

    assert again["ok"] and again["files"] == [] and "are not changed" in again["warnings"][0]
    assert again["asset"]["what"] == "the wordmark, dark on clear"


def test_a_study_picture_goes_with_the_first_take_only_also_when_that_take_made_no_picture(studio):
    """Fix ticket 05: someone else's picture leaves with the first take of an asset only. A provider
    that said no to that take had the picture all the same."""
    (ref,) = identity(studio, "shop", 1, rights="study")
    studio.easel.refuse = "no, not this"
    first = drawn(studio, SHOP)   # refused by the provider: no picture
    studio.easel.refuse = None

    again = draw(studio, {"asset": "shop"})

    assert first["state"] == "refused" and len(first["leaves"]) == 1
    assert again["ok"] and again["estimate"]["leaves"] == []
    assert again["warnings"] == [f"The `study` picture(s) {ref} guided the first draw of shop once: this take is drawn without them."]
