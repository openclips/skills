"""A style learned from references: `board learn` returns one estimate for a whole round, a yes
reads the references and then draws three test pictures, the check refuses words that are not a
style, a person approves a round or says what should change, and the approved style reaches
every prompt. Every model here is made up."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest
import yaml

from core import jobs, prompt, style as looks, tools
from tests import corekit
from tests.corekit import KIND, png, put

YES = "da, nauči stil (yes, do it)"
MUG = {"asset": "mug", "kind": KIND, "name": "The red mug", "what": "enamel mug", "signature": "a chipped rim"}
SUBJECTS = ["person", "place", "object"]
REGISTRY = corekit.REGISTRY.replace("pictures: {max: 2}", "pictures: {max: 3}")   # a picture model that takes the three


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """A workspace with one new board that holds three look references, made-up platform data,
    and a made-up provider of a reading model and a picture model."""
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    easel = corekit.easel(monkeypatch, tmp_path / "registry", REGISTRY)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Felt town"})["board"]["id"]
    s = SimpleNamespace(ws=ws, board=board, easel=easel, inbox=tmp_path / "in", tmp=tmp_path)
    add(s, 3)
    return s


def add(s, count: int, rights: str | None = None) -> list[str]:
    files = [put(s.inbox, f"ref-{len(list(s.inbox.glob('*'))) if s.inbox.exists() else 0}-{i}.png", png((40 * i + 10, 90, 160)))
             for i in range(count)]
    out = tools.call(s.ws, "cast", {"action": "add_ref", "board": s.board, "files": files, **({"rights": rights} if rights else {})})
    return [r["id"] for r in out["kept"]]


def learn(s, **args) -> dict:
    return tools.call(s.ws, "style", {"action": "learn", "board": s.board, **args})


def pay(s, estimate: dict, said: str = YES, **args) -> dict:
    return learn(s, approve={"estimate": estimate["digest"], "said": said}, **args)


def round_done(s, **args) -> dict:
    """One whole round, paid and made: the estimate, the yes, the reading, the same yes again, the pictures."""
    estimate = learn(s, **args)["estimate"]
    pay(s, estimate, **args)
    corekit.work(s.ws)
    step = status(s)["next"]
    assert (step["who"], step["tool"]) == ("agent", "style") and step["args"]["action"] == "learn", step
    drawn = tools.call(s.ws, "style", step["args"])
    corekit.work(s.ws)
    return drawn


def status(s) -> dict:
    return tools.call(s.ws, "context", {"board": s.board})


def shown(s) -> dict:
    return tools.call(s.ws, "style", {"action": "show", "board": s.board})


def style_item(s) -> dict:
    return shown(s)["items"][0]


def decide(s, decision: str, said: str, seen: str, item: str = "style") -> dict:
    return tools.call(s.ws, "style", {"action": "decide", "board": s.board, "item": item, "decision": decision, "seen": seen, "said": said})


def records(s) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((s.ws.root / "boards" / s.board / "jobs").glob("*.json"))]


def folder(s):
    return s.ws.root / "boards" / s.board


# --- one estimate for the whole round, and nothing spent -----------------------------------------

def test_learn_with_no_yes_returns_one_estimate_for_the_reading_and_three_pictures_and_spends_nothing(studio):
    before = corekit.tree(folder(studio))

    out = learn(studio)

    assert out["ok"] and out["did"] == "board learn: nothing spent; a yes is needed"
    estimate = out["estimate"]
    assert [(r["take"], r["kind"], r["model"]) for r in estimate["rows"]] == [
        ("r1-read", "text", "quill-1"), ("r1-person", "image", "easel-1"), ("r1-place", "image", "easel-1"),
        ("r1-object", "image", "easel-1")]
    assert estimate["total_usd"] == 0.07 and re.fullmatch(r"[0-9a-f]{16}", estimate["digest"])
    assert [p["subject"] for p in out["pictures"]] == SUBJECTS and out["round"]["round"] == 1
    assert studio.easel.sent == [] and studio.ws.host.waiting == [] and studio.ws.host.held == []
    assert corekit.tree(folder(studio)) == before, "an estimate writes nothing"
    step = out["next"]
    assert step["who"] == "person" and step["tool"] == "style" and step["fill"] == ["approve.said"]
    assert step["args"] == {"action": "learn", "board": studio.board, "approve": {"estimate": estimate["digest"]}}
    assert "$0.07 at most" in step["ask"] and "quill-1 at easel" in step["ask"] and "3 test pictures by easel-1" in step["ask"]


def test_the_estimate_names_each_file_that_leaves_and_where_it_goes(studio):
    estimate = learn(studio)["estimate"]

    refs = [r["file"] for r in corekit.board_json(studio.ws, studio.board)["references"]]
    gone = [(g["file"].removeprefix(f"boards/{studio.board}/"), g["to"]) for g in estimate["leaves"]]
    assert gone == [(f, "easel") for f in refs] * 4, "the reading reads all three, and each test picture takes them as its look"


def test_the_estimate_is_the_same_each_time_and_a_changed_input_makes_another(studio):
    first = learn(studio)["estimate"]

    assert learn(studio)["estimate"] == first
    assert learn(studio, words="flat and bright")["estimate"]["digest"] != first["digest"]
    assert learn(studio, references=[corekit.board_json(studio.ws, studio.board)["references"][0]["id"]])["estimate"]["digest"] \
        != first["digest"]


def test_a_yes_for_another_estimate_pays_nothing_and_brings_the_estimate_of_now(studio):
    old = learn(studio)["estimate"]

    out = pay(studio, old, words="something else")

    assert not out["ok"] and out["errors"][0]["field"] == "approve.estimate" and out["estimate"]["digest"] != old["digest"]
    assert studio.easel.sent == [] and not (folder(studio) / "style").exists()


# --- a yes: the reading, then the three pictures, and every round stays on disk ------------------

def test_a_yes_writes_the_round_and_starts_its_reading_only(studio):
    estimate = learn(studio)["estimate"]

    out = pay(studio, estimate)

    assert out["ok"] and out["job"]["take"] == "r1-read" and out["job"]["state"] == "reserved"
    assert studio.ws.host.waiting == [out["job"]["id"]] and studio.easel.sent == [], "the call answers at once"
    rnd = json.loads((folder(studio) / "style" / "r1.json").read_text())
    assert rnd["version"] == 1 and rnd["estimate"] == estimate["digest"] and list(rnd["jobs"]) == ["read", *SUBJECTS]
    assert rnd["jobs"]["read"] == out["job"]["id"] and len(rnd["references"]) == 3
    assert out["next"] == {"who": "agent", "tool": "job", "args": {"action": "wait", "job": out["job"]["id"]}, "fill": [],
                           "why": "The text of style is being made."}


def test_after_the_reading_the_same_yes_draws_the_three_pictures_and_nothing_is_paid_twice(studio):
    estimate = learn(studio)["estimate"]
    pay(studio, estimate)
    corekit.work(studio.ws)

    step = status(studio)["next"]
    assert step["who"] == "agent" and step["tool"] == "style"
    assert step["args"] == {"action": "learn", "board": studio.board, "approve": {"estimate": estimate["digest"], "said": YES}}
    drawn = tools.call(studio.ws, "style", step["args"])
    again = tools.call(studio.ws, "style", step["args"])
    corekit.work(studio.ws)
    after = tools.call(studio.ws, "style", step["args"])

    assert drawn["ok"] and drawn["did"] == "board learn: the words of round 1 pass the check; started its 3 test pictures"
    assert [j["take"] for j in drawn["jobs"]] == ["r1-person", "r1-place", "r1-object"]
    assert again["did"] == "board learn: this yes already started round 1 (drawing); nothing new was sent"
    assert after["did"] == "board learn: this yes already started round 1 (done); nothing new was sent"
    assert len(studio.easel.sent) == 4, "one reading and three pictures, each sent once"
    yes = {r["approval"]["said"] for r in records(studio)}
    assert yes == {YES} and len({r["approval"]["at"] for r in records(studio)}) == 1, "every job keeps the person's one yes"
    assert sum(r["held_usd"] for r in records(studio)) == estimate["total_usd"]


def test_a_round_writes_a_style_in_its_fixed_parts_and_three_test_pictures(studio):
    round_done(studio)

    words = (folder(studio) / "style" / "r1.md").read_text()
    head = yaml.safe_load(words.split("---\n")[1])
    assert head["round"] == 1 and head["title"] == "Cut from felt" and head["written_by"]["model"] == "quill-1"
    assert prompt.parts(words.split("---\n", 2)[2]) == {
        "Drawn": "Everything is cut from felt, with visible stitches.", "Colours": "Six flat colours, no black.",
        "Finish": "Soft light from the left.", "Avoid": "Gloss."}
    made = sorted(p.name for p in (folder(studio) / "style").iterdir())
    assert made == ["r1-object.png", "r1-person.png", "r1-place.png", "r1-read.json", "r1.json", "r1.md"]
    item = style_item(studio)
    (candidate,) = item["candidates"]
    assert candidate["state"] == "done" and [p["subject"] for p in candidate["pictures"]] == SUBJECTS
    assert all(p["model"] == "easel-1" and p["file"] for p in candidate["pictures"])
    assert item["waits"] == "decision"
    assert status(studio)["next"]["who"] == "person" and status(studio)["next"]["tool"] == "style" and status(studio)["next"]["args"]["action"] == "decide"


def test_the_place_is_asked_for_with_no_people_and_each_picture_has_its_own_subject(studio):
    round_done(studio)

    sent = {r["take"]: r["prompt"] for r in records(studio)}
    subjects = looks.guide()["subjects"]
    for subject in SUBJECTS:
        assert subjects[subject] in sent[f"r1-{subject}"]
    assert "nobody is in it" in sent["r1-place"]


def test_every_round_stays_on_disk_and_nothing_is_overwritten(studio):
    round_done(studio)
    first = {p.name: p.read_bytes() for p in (folder(studio) / "style").iterdir()}
    decide(studio, "redo", "više boje", style_item(studio)["candidates"][0]["seen"])
    studio.easel.answer = {**corekit.ANSWER, "colours": "Bright primary colours.", "drawn": "", "finish": "", "avoid": "",
                           "title": "", "feel": ""}
    studio.easel.pictures = [png((1, 2, 3), 16)]

    round_done(studio)

    now = {p.name: p.read_bytes() for p in (folder(studio) / "style").iterdir()}
    assert {name: now[name] for name in first} == first, "round 1 is as it was, byte for byte"
    assert {"r2.json", "r2.md", "r2-read.json", "r2-person.png", "r2-place.png", "r2-object.png"} <= set(now)
    assert [r["round"] for r in style_item(studio)["rounds"]] == [1, 2]


# --- the check of a style ------------------------------------------------------------------------

FULL = "## Drawn\nCut from felt.\n\n## Colours\nSix flat colours.\n\n## Finish\nSoft light.\n\n## Avoid\nGloss.\n"


@pytest.mark.parametrize("words, part, rule", [
    (FULL.replace("## Colours\nSix flat colours.\n\n", ""), "Colours", "a style has the part `Colours`"),
    (FULL.replace("Soft light.", ""), "Finish", "the part `Finish` holds words"),
    (FULL.replace("Gloss.", "  "), "Avoid", "the part `Avoid` holds words"),
    (FULL.replace("Cut from felt.", "Cut from felt. " + "word " * 80), "Drawn", "the part `Drawn` holds at most 80 words"),
    (FULL.replace("Soft light.", "Soft light (glow:1.3)."), "Finish", "the words of a style hold no a weight in brackets, such as (red:1.3)"),
    (FULL.replace("Soft light.", "Soft light --ar 16:9"), "Finish", "the words of a style hold no a flag, such as --ar"),
    (FULL.replace("Cut from felt.", "Cut from felt, as in Image 1."), "Drawn",
     "the words of a style hold no a picture named by its number, such as Image 1"),
    (FULL.replace("Six flat colours.", "Mostly #ff3300."), "Colours", "the words of a style hold no a hex value of a colour, such as #ff0000"),
    (FULL + "\n## Mood\nCalm.\n", "Mood", "a style has only its fixed parts"),
])
def test_the_check_refuses_a_style_with_a_part_missing_empty_or_wrong_and_names_the_part_the_rule_and_the_fix(words, part, rule):
    errors = looks.check(words)

    assert [(e["class"], e["field"], e["rule"]) for e in errors] == [("style", part, rule)]
    assert errors[0]["fix"]


def test_the_check_passes_a_whole_style_and_the_shipped_style_without_its_avoid():
    from core import data
    assert looks.check(FULL) == []
    plain = data.style(data.start_style())
    assert looks.check(plain["body"], needs=prompt.LOOK) == [], "every shipped style passes the look check"
    without_avoid = "\n\n".join(part for part in FULL.split("\n\n") if not part.startswith("## Avoid"))
    assert looks.check(without_avoid, needs=prompt.LOOK) == [], "a shipped style may leave `Avoid` out"
    assert [e["field"] for e in looks.check(without_avoid)] == ["Avoid"], "a learned style needs all four parts"


def test_a_round_whose_reading_leaves_a_part_empty_stops_before_any_picture(studio):
    studio.easel.answer = {**corekit.ANSWER, "finish": ""}
    estimate = learn(studio)["estimate"]
    pay(studio, estimate)
    corekit.work(studio.ws)

    out = pay(studio, estimate)

    assert not out["ok"] and out["did"] == "board learn: round 1 stopped before any picture was drawn; nothing more is spent"
    assert [(e["field"], e["rule"]) for e in out["errors"]] == [("Finish", "the part `Finish` holds words")]
    assert len(studio.easel.sent) == 1 and studio.ws.host.waiting == [], "only the reading was sent"
    assert not (folder(studio) / "style" / "r1.md").exists(), "words that fail the check are no style"
    shown(studio)
    step = status(studio)["next"]
    assert step["who"] == "person" and step["tool"] == "style" and step["args"]["action"] == "learn" and "stopped before any picture" in step["ask"]


# --- a person decides: a correction starts a new round, an approval makes the style ---------------

def test_a_correction_in_the_persons_words_goes_into_the_next_round(studio):
    round_done(studio)
    first = style_item(studio)["candidates"][0]

    out = decide(studio, "redo", "previše je tamno; neka svjetlo bude jutarnje", first["seen"])

    assert out["ok"] and out["items"][0]["state"] == "approved", "a redo of a round leaves the style in use approved"
    assert out["items"][0]["waits"] == "redo"
    assert out["next"]["who"] == "agent" and out["next"]["tool"] == "style" and out["next"]["args"]["action"] == "learn"
    assert "previše je tamno; neka svjetlo bude jutarnje" in out["next"]["why"]
    quoted = learn(studio)
    assert quoted["round"]["redo"] == {"round": 1, "said": "previše je tamno; neka svjetlo bude jutarnje"}
    message = quoted["reading"]["message"]
    assert "previše je tamno; neka svjetlo bude jutarnje" in message
    assert first["words"] in message, "the reading model gets the last round's words"


def test_a_part_that_the_reading_model_did_not_return_is_kept_byte_for_byte(studio):
    round_done(studio)
    decide(studio, "redo", "jutarnje svjetlo", style_item(studio)["candidates"][0]["seen"])
    studio.easel.answer = {"groups": [{"pictures": [1, 2, 3], "look": "felt"}], "title": "", "drawn": "", "colours": "",
                           "finish": "Cool morning light from a window.", "avoid": "", "feel": ""}

    round_done(studio)

    one, two = (prompt.parts((folder(studio) / "style" / f"r{n}.md").read_text().split("---\n", 2)[2]) for n in (1, 2))
    assert two["Finish"] == "Cool morning light from a window."
    assert {k: v for k, v in two.items() if k != "Finish"} == {k: v for k, v in one.items() if k != "Finish"}


def test_an_approval_makes_the_round_the_boards_style_and_keeps_its_three_pictures(studio):
    round_done(studio)
    candidate = style_item(studio)["candidates"][0]

    out = decide(studio, "approve", "to je taj stil", candidate["seen"])

    assert out["ok"] and out["board"]["state"] == "approved"
    item = out["items"][0]
    assert (item["state"], item["seen"], item["learned"]) == ("approved", candidate["seen"], True)
    assert item["why"] == "approved: the style that round 1 wrote, unchanged since"
    kept = (folder(studio) / "style.md").read_text()
    head = yaml.safe_load(kept.split("---\n")[1])
    assert head["pictures"] == [f"style/r1-{s}.png" for s in SUBJECTS]
    assert kept.split("---\n", 2)[2].strip() == candidate["words"]
    assert [p["file"] for p in item["pictures"]] == [f"boards/{studio.board}/style/r1-{s}.png" for s in SUBJECTS]
    decision = corekit.board_json(studio.ws, studio.board)["decisions"][-1]
    assert (decision["item"], decision["file"], decision["said"]) == ("style", f"boards/{studio.board}/style/r1.md", "to je taj stil")


def test_after_approval_a_draw_sends_the_styles_own_pictures_and_no_reference(studio):
    round_done(studio)
    decide(studio, "approve", "da", style_item(studio)["candidates"][0]["seen"])

    out = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, **MUG})

    gone = [g["file"] for g in out["estimate"]["leaves"]]
    assert gone == [f"boards/{studio.board}/style/r1-{s}.png" for s in SUBJECTS]
    assert not any("/references/" in g for g in gone), "the user's references are not sent again for the look"
    assert out["prompt"].startswith("Image 1 shows the look only. Image 2 shows the look only. Image 3 shows the look only.")
    assert "Everything is cut from felt, with visible stitches." in out["prompt"]


def test_a_redo_of_the_style_as_it_stands_is_refused_and_names_board_learn(studio):
    shown(studio)
    out = decide(studio, "redo", "ne", style_item(studio)["seen"])

    assert not out["ok"] and out["errors"][0]["field"] == "decision" and "`style` (`action: learn`)" in out["errors"][0]["fix"]


# --- the reach test: the style stands in every prompt, and nothing else changes ------------------

GAME = {"groups": [{"pictures": [1, 2, 3], "look": "game"}], "title": "A game engine",
        "drawn": "Real-time 3D render. Stylised realistic people, hand-painted textures.",
        "colours": "Teal shadows, orange highlights.", "finish": "Low evening light with a strong rim.",
        "avoid": "Flat shading.", "feel": "epic"}


def _prompts_in(s, answer: dict) -> dict[str, str]:
    """Every prompt that the prompt function built for one board in one learned style: its three
    test pictures, and a sheet drawn after the style was approved."""
    s.easel.answer = answer
    round_done(s)
    decide(s, "approve", "da", style_item(s)["candidates"][0]["seen"])
    built = {r["take"].removeprefix("r1-"): r["prompt"] for r in records(s) if r["kind"] == "image"}
    built["sheet"] = tools.call(s.ws, "cast", {"action": "draw", "board": s.board, **MUG})["prompt"]
    return built


def test_the_parts_of_the_style_stand_byte_for_byte_in_every_prompt_and_the_rest_is_the_same(studio, tmp_path):
    felt = _prompts_in(studio, corekit.ANSWER)
    other = SimpleNamespace(**{**vars(studio), "board": tools.call(studio.ws, "style", {"action": "new", "name": "Arena"})["board"]["id"],
                               "inbox": tmp_path / "in2"})
    add(other, 3)
    game = _prompts_in(other, GAME)

    assert sorted(felt) == sorted(game) == ["object", "person", "place", "sheet"]
    for name in felt:
        rest = []
        for built, said in ((felt[name], corekit.ANSWER), (game[name], GAME)):
            look = [said["drawn"], said["colours"], said["finish"]]
            assert all(part in built for part in look), f"{name}: every part stands byte for byte"
            assert said["avoid"] not in built, "`Avoid` stands only where a model's record names a place for it"
            for part in look:
                built = built.replace(part, "")
            rest.append(built)
        assert rest[0] == rest[1], f"{name}: with the parts cut out, the two prompts are equal"


# --- an asset approved under the old style is stale, with its cause -------------------------------

def test_after_a_new_style_is_approved_an_asset_approved_before_is_stale_with_the_cause_and_is_not_drawn_again(studio):
    tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, **MUG})
    estimate = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug"})["estimate"]
    tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "approve": {"estimate": estimate["digest"], "said": "da"}})
    corekit.work(studio.ws)
    mug = next(i for i in shown(studio)["items"] if i["id"] == "mug")
    decide(studio, "approve", "dobra šolja", mug["candidates"][0]["seen"], item="mug")
    round_done(studio)
    sent = len(studio.easel.sent)

    out = decide(studio, "approve", "novi stil", style_item(studio)["candidates"][0]["seen"])

    mug = next(i for i in out["items"] if i["id"] == "mug")
    assert mug["state"] == "stale" and out["stale"] == ["mug"]
    assert mug["why"] == "the board's style changed after it was approved: it is not drawn again by itself"
    assert len(studio.easel.sent) == sent and studio.ws.host.waiting == [], "nothing is drawn again by itself"
    assert out["next"]["who"] == "person" and out["next"]["args"]["item"] == "mug"


# --- weak input ----------------------------------------------------------------------------------

def test_words_alone_give_a_warning_three_pictures_and_send_no_reference(tmp_path, monkeypatch):
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    easel = corekit.easel(monkeypatch, tmp_path / "registry")
    ws = corekit.stage(tmp_path / "ws")
    s = SimpleNamespace(ws=ws, board=tools.call(ws, "style", {"action": "new", "name": "Words"})["board"]["id"], easel=easel)
    easel.answer = {**corekit.ANSWER, "groups": []}

    quoted = learn(s, words="flat paper cut-outs, bright, no shadows")
    drawn = round_done(s, words="flat paper cut-outs, bright, no shadows")

    assert quoted["ok"] and any("words alone" in w for w in quoted["warnings"])
    assert quoted["estimate"]["leaves"] == [] and "flat paper cut-outs" in quoted["reading"]["message"]
    assert drawn["ok"] and [r["leaves"] for r in records(s)] == [[], [], [], []]
    assert all("Image 1" not in r["prompt"] for r in records(s) if r["kind"] == "image")


def test_one_picture_gets_a_warning(studio):
    refs = corekit.board_json(studio.ws, studio.board)["references"]

    out = learn(studio, references=[refs[0]["id"]])

    assert out["ok"] and any("One reference picture" in w for w in out["warnings"])
    assert len(out["estimate"]["leaves"]) == 4


def test_nothing_to_learn_from_is_refused_with_the_fix(tmp_path, monkeypatch):
    corekit.made_up_packs(monkeypatch, tmp_path / "packs")
    corekit.easel(monkeypatch, tmp_path / "registry")
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Empty"})["board"]["id"]

    out = tools.call(ws, "style", {"action": "learn", "board": board})

    assert not out["ok"] and out["errors"][0]["field"] == "references" and "`cast` (`action: add_ref`)" in out["errors"][0]["fix"]


def test_references_that_disagree_stop_the_round_before_any_drawing_with_the_reason(studio):
    studio.easel.answer = {**corekit.ANSWER, "groups": [{"pictures": [1, 2], "look": "flat cartoon"},
                                                         {"pictures": [3], "look": "a photograph"}]}
    refs = [r["id"] for r in corekit.board_json(studio.ws, studio.board)["references"]]
    estimate = learn(studio)["estimate"]
    pay(studio, estimate)
    corekit.work(studio.ws)

    out = pay(studio, estimate)

    error = out["errors"][0]
    assert not out["ok"] and error["field"] == "references" and error["rule"] == "the references of one round show one look"
    assert error["got"] == f"{refs[0]}, {refs[1]}: flat cartoon; {refs[2]}: a photograph"
    assert len(studio.easel.sent) == 1 and [r["take"] for r in records(studio)] == ["r1-read"], "no picture was paid"
    shown(studio)
    step = status(studio)["next"]
    assert step["who"] == "person" and step["fill"] == ["references"] and "which look the board takes" in step["ask"]
    picked = learn(studio, references=refs[:2])
    assert picked["ok"] and picked["round"]["round"] == 2 and picked["round"]["references"] == refs[:2]


def test_a_reference_that_the_board_does_not_have_is_refused_with_the_ids_it_has(studio):
    refs = [r["id"] for r in corekit.board_json(studio.ws, studio.board)["references"]]

    out = learn(studio, references=["r-00000000"])

    assert not out["ok"] and out["errors"][0]["field"] == "references" and out["errors"][0]["allowed"] == refs


# --- whose a reference is, and which file went where ----------------------------------------------

def test_a_study_reference_goes_to_the_style_round_and_the_record_says_which_file_went_to_which_provider(studio):
    refs = corekit.board_json(studio.ws, studio.board)["references"]
    assert {r["rights"] for r in refs} == {"study"}, "a reference added with no rights is study"

    round_done(studio)

    for record in records(studio):
        assert [(g["file"], g["to"]) for g in record["leaves"]] == [(f"boards/{studio.board}/{r['file']}", "easel") for r in refs]


def test_the_gate_refuses_a_study_picture_in_any_request_but_a_style_round(studio):
    ref = corekit.board_json(studio.ws, studio.board)["references"][0]
    picture = {"file": f"boards/{studio.board}/{ref['file']}", "sha256": ref["sha256"], "rights": "study", "shows": "is the look"}
    ask = {"item": "mug", "take": "default-r1-a", "kind": "image", "model": "easel-1", "makes": "x",
           "job": {"prompt": "A mug.", "shape": "1:1", "pictures": [picture]}}

    with pytest.raises(Exception) as refused:
        jobs.quote(studio.ws, f"boards/{studio.board}", [ask])

    assert refused.value.errors[0]["class"] == "rights" and refused.value.errors[0]["field"] == "pictures"
    assert jobs.quote(studio.ws, f"boards/{studio.board}", [{**ask, "study": True}])[0]["leaves"]


def test_after_approval_a_draw_sends_no_study_reference(studio):
    round_done(studio)
    decide(studio, "approve", "da", style_item(studio)["candidates"][0]["seen"])
    estimate = tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, **MUG})["estimate"]
    tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, "asset": "mug", "approve": {"estimate": estimate["digest"], "said": "da"}})
    corekit.work(studio.ws)

    sheet = next(r for r in records(studio) if r["item"] == "mug")
    assert all("/references/" not in g["file"] for g in sheet["leaves"]) and len(sheet["leaves"]) == 3


# --- the record of who wrote and drew the style, and the measured colours -------------------------

def test_the_style_records_its_models_and_the_look_file_holds_the_colours_measured_from_its_pictures(studio):
    studio.easel.pictures = [png((20, 20, 24), 16), png((245, 240, 230), 16), png((30, 160, 220), 16)]
    round_done(studio)

    decide(studio, "approve", "da", style_item(studio)["candidates"][0]["seen"])

    head = yaml.safe_load((folder(studio) / "style.md").read_text().split("---\n")[1])
    assert head["written_by"]["model"] == "quill-1" and head["written_by"]["api_id"] == "quill-one-2026"
    assert {s: (d["model"], d["api_id"]) for s, d in head["drawn_by"].items()} == {s: ("easel-1", "easel-one-2026") for s in SUBJECTS}
    look = json.loads((folder(studio) / "style" / "look.json").read_text())
    assert (look["ink"], look["paper"], look["accent"]) == ("#141418", "#f5f0e6", "#1ea0dc")
    assert head["graphics"] == {"accent": "#1ea0dc", "ink": "#141418", "paper": "#f5f0e6", "feel": "soft, warm"}
    assert look["version"] == 1 and [f["file"] for f in look["from"]] == [f"boards/{studio.board}/style/r1-{s}.png" for s in SUBJECTS]


# --- names: the reading model is told, and a person reads the words --------------------------------

def test_the_reading_model_is_told_to_name_nobody_and_a_capitalised_name_is_shown_to_the_person(studio):
    studio.easel.answer = {**corekit.ANSWER, "drawn": "Everything looks as in a Pixar film, cut from felt."}
    round_done(studio)

    system = next(r for r in records(studio) if r["kind"] == "text")["request"]["system"]
    assert "Name no person, no artist, no show, no film, no game, no studio, no brand and no product" in system
    candidate = style_item(studio)["candidates"][0]
    assert any("Pixar" in w for w in candidate["warnings"]), "the check does not decide a name: a person reads it"
    html = (folder(studio) / "page" / "index.html").read_text()
    assert "Everything looks as in a Pixar film, cut from felt." in html and "approve style@" + candidate["seen"] in html


def test_the_page_shows_each_round_with_its_words_its_pictures_and_its_cost(studio):
    round_done(studio)
    shown(studio)

    html = (folder(studio) / "page" / "index.html").read_text()
    for subject in SUBJECTS:
        assert f'src="../style/r1-{subject}.png"' in html
    assert "Six flat colours, no black." in html and "round 1" in html and "$0.07 in all" in html
    assert "<script" not in html and "http" not in html.replace("http-equiv", "")


# --- the made-up reading model's answer must be words ---------------------------------------------

def test_a_reading_whose_answer_is_no_json_object_fails_and_no_picture_is_drawn(studio):
    studio.easel.answer = "not json at all"
    estimate = learn(studio)["estimate"]
    pay(studio, estimate)
    corekit.work(studio.ws)

    out = pay(studio, estimate)

    (record,) = records(studio)
    assert record["state"] == "failed" and "no JSON object by its bytes" in record["error"]
    assert out["did"] == "board learn: this yes already started round 1 (no); nothing new was sent"
    shown(studio)
    assert status(studio)["next"]["who"] == "person" and status(studio)["next"]["tool"] == "style" and status(studio)["next"]["args"]["action"] == "learn"


# --- a round whose cost changed after its reading, and a style changed by hand ----------------------

def test_a_round_whose_price_changed_after_its_reading_asks_a_new_yes_for_its_pictures_and_reads_nothing_again(studio):
    estimate = learn(studio)["estimate"]
    pay(studio, estimate)
    corekit.work(studio.ws)
    registry = studio.tmp / "registry" / "models.yaml"
    registry.write_text(registry.read_text().replace("usd_per_image: 0.02", "usd_per_image: 0.03"))

    stuck = pay(studio, estimate)

    assert not stuck["ok"] and stuck["errors"][0]["field"] == "approve.estimate" and studio.ws.host.waiting == []
    rest = stuck["estimate"]
    assert [r["take"] for r in rest["rows"]] == ["r1-person", "r1-place", "r1-object"] and rest["total_usd"] == 0.09
    step = stuck["next"]
    assert step["who"] == "person" and step["tool"] == "style" and step["args"]["action"] == "learn" and step["args"]["approve"] == {"estimate": rest["digest"]}

    drawn = learn(studio, approve={"estimate": rest["digest"], "said": "da, i po novoj cijeni (yes, do it)"})
    corekit.work(studio.ws)

    assert drawn["ok"] and [j["take"] for j in drawn["jobs"]] == ["r1-person", "r1-place", "r1-object"]
    assert len(studio.easel.sent) == 4, "the reading was not sent again"
    said = {r["take"]: r["approval"]["said"] for r in records(studio)}
    assert said["r1-read"] == YES and said["r1-person"] == "da, i po novoj cijeni (yes, do it)"
    assert style_item(studio)["candidates"][0]["round"] == 1


def test_a_style_changed_by_hand_after_its_approval_is_stale_and_can_be_approved_again_as_it_stands(studio):
    round_done(studio)
    decide(studio, "approve", "da", style_item(studio)["candidates"][0]["seen"])
    path = folder(studio) / "style.md"
    path.write_text(path.read_text().replace("Soft light from the left.", "Soft light from the right."))

    item = style_item(studio)
    assert item["state"] == "stale"
    again = decide(studio, "approve", "i ovako je dobro", item["seen"])

    assert again["ok"] and again["items"][0]["state"] == "approved"
    assert "Soft light from the right." in tools.call(studio.ws, "cast", {"action": "draw", "board": studio.board, **MUG})["prompt"]


def test_colours_are_not_measured_from_pictures_that_cannot_be_read(tmp_path):
    (tmp_path / "a.png").write_bytes(b"not a picture")

    with pytest.raises(ValueError, match="no colour can be measured"):
        looks.measure([tmp_path / "a.png"])


def test_a_round_that_a_cut_call_left_over_is_named_and_its_reading_started_once_by_the_same_yes(studio):
    """The round is written before its reading's job: a call that dies between the two leaves a
    round with no job. The same yes starts its reading, once (fix 06)."""
    estimate = learn(studio)["estimate"]

    def die(*args):
        raise corekit.Killed
    real = studio.ws.host.hold
    studio.ws.host.hold = die
    with pytest.raises(corekit.Killed):
        pay(studio, estimate)
    studio.ws.host.hold = real
    assert (studio.ws.root / "boards" / studio.board / "style" / "r1.json").is_file()
    assert not list((studio.ws.root / "boards" / studio.board).glob("jobs/*.json")), "the round is written, and no job has it"

    asked = learn(studio)
    again = pay(studio, estimate)
    third = pay(studio, estimate)
    corekit.work(studio.ws)

    assert any("Round 1" in w and "left over" in w for w in asked["warnings"]) and asked["estimate"]["digest"] == estimate["digest"]
    assert again["ok"] and "round 1" in again["did"] and any("left over" in w for w in again["warnings"])
    assert "already started round 1" in third["did"] and len(studio.easel.sent) == 1, "the reading left once"
    assert status(studio)["next"]["tool"] == "style" and status(studio)["next"]["args"]["action"] == "learn", "the round goes on to its pictures under the same yes"
    assert sorted(p.name for p in (studio.ws.root / "boards" / studio.board / "style").glob("r*.json")) == ["r1-read.json", "r1.json"]
