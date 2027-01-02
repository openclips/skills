"""A shop with one photo takes a Starter Film: each shot that it has no clip of is made from the photo, in one Estimate."""
from __future__ import annotations

import json
import re

import pytest
import yaml

from adapters import film_files, footage
from core import data, files, film_shots, films, preview, render_ops, runs, swaps, tools, video_build
from tests import corekit
from tests.test_starter_films import SHIPPED, STYLES, bring, call, cutout, film, photo, shop, swap, theirs, wav  # noqa: F401

MADE = [slug for slug in SHIPPED if any("make" in one for one in films.load(slug)["record"]["swap"])]
SHOT = {"is": "shot", "ask": "What does a hand do with it?", "scene": "A dark table. The upper third is dark and empty.", "seconds": 5}


def with_shots(record, plan, media):
    """The made-up lamp film with two clips of its own, one still of the first, and a photo."""
    for name in ("on", "off"):
        media[f"media/{name}.mp4"] = corekit.mp4(4 + len(name) / 10, 720, 1280)
        record["media"].append({"file": f"media/{name}.mp4", "what": f"The lamp goes {name}.", "made_by": "Generated", "ours": True, "shows_example": True, "seconds": 4.0, "width": 720, "height": 1280})
        record["swap"].append({"id": f"clip-{name}", "what": f"The lamp goes {name}.", "ask": "Which clip?", "takes": "clip", "seconds": 2, "cost": "free", "at": [{"media": f"media/{name}.mp4"}], "make": dict(SHOT)})
    record["swap"][-1]["make"]["shows"] = "It stands alone, and the light moves over it."
    plan["edit"]["visuals"] = [{"id": "shot", "start": 0, "end": 3}, {"source": "media/on.mp4", "kind": "video", "start": 3, "end": 5, "audio_mute": True}, {"source": "media/off.mp4", "kind": "video", "start": 5, "end": 8, "audio_mute": True}]
    media["media/still.jpg"] = photo(540, 960, (9, 9, 9))
    record["media"].append({"file": "media/still.jpg", "what": "The lamp, one frame.", "made_by": "Generated", "ours": True, "shows_example": True})
    record["swap"].append({"id": "still", "what": "One frame of it.", "ask": "Which picture?", "takes": "photo", "cost": "free", "at": [{"media": "media/still.jpg"}], "make": {"is": "still", "of": "clip-on"}})
    plan["edit"]["beats"][0]["media"].append("media/still.jpg")
    next(one for one in record["swap"] if one["id"] == "photo")["make"] = {"is": "photo"}


@pytest.fixture
def lamp(tmp_path, monkeypatch):
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    return film(tmp_path / "films", change=with_shots)


def answers(came, *without, **more) -> dict:
    """The answers of the made-up shop, without a file of their own for anything that can be made."""
    makes = {one["id"] for one in came["swap"] if "make" in one}
    return {k: v for k, v in {**theirs({"swap": came["swap"]}), **more}.items() if k not in {*makes, *without} or k in more}


def made(ws, came, values, **more):
    return swap(ws, came["film"]["run"], values, make_from="inbox/wide.jpg", **more)


# --- one photo, one Estimate ---------------------------------------------------------------------------

def test_every_shot_that_has_no_clip_is_made_from_the_one_photo(shop, lamp):
    came = bring(shop, "lamp-list")
    asked = {one["id"]: one for one in came["swap"]}
    assert asked["clip-on"]["make"]["ask"] == SHOT["ask"] and asked["clip-on"]["make"]["about_usd"] > 0
    assert came["film"]["from_one_photo"]["about_usd"] == pytest.approx(2 * asked["clip-on"]["make"]["about_usd"], abs=.01)
    said = {"clip-on": {"shows": "A thumb presses the switch, and it comes on."}}
    out = made(shop, came, answers(came, **said))
    assert out["ok"], out["errors"]
    shots = {one["swap"]: one for one in out["shots"]}
    assert set(shots) == {"clip-on", "clip-off"} and shots["clip-on"]["shows"] == said["clip-on"]["shows"]
    assert all(one["price"] == f"${one['usd']:.2f}" and one["usd"] == pytest.approx(asked["clip-on"]["make"]["about_usd"], abs=.01) for one in shots.values())
    rows = {row["item"]: row["usd"] for row in out["estimate"]["rows"]}
    assert out["delta_usd"] == pytest.approx(sum(rows.values()), abs=.01) and rows["voice"] > 0     # the shots and the new voice, in one Estimate
    told = next(line for line in out["warnings"] if "ceiling_usd" in line)
    assert all(part in told for part in ("clip-on", "clip-off", shots["clip-on"]["price"], out["delta_formatted"]))
    assert not list(shop.for_account(shop.account).path("runs").glob("r_*/media/still-own.*")), "a preview writes no Run"


def test_the_shots_become_items_that_start_on_a_picture_the_person_picks(shop, lamp):
    came = bring(shop, "lamp-list")
    out = made(shop, came, answers(came, **{"clip-on": {"shows": "A thumb presses the switch."}}), dry_run=False)
    assert out["ok"], out["errors"]
    ws = shop.for_account(shop.account)
    plan = files.plan(ws, out["run"])
    items = {item["id"]: item for item in plan["items"]}
    first, clip = items["clip-on-first"], items["clip-on"]
    assert first["source_image"] == "inbox/wide.jpg" and first["pick"] is True and "A thumb presses the switch." in first["seen"] and SHOT["scene"] in first["seen"]
    assert clip["frame"] == "clip-on-first" and clip["seconds"] == 5 and "A thumb presses the switch." in clip["shots"][0]["seen"]
    assert [row.get("source") for row in plan["edit"]["visuals"][1:]] == ["clip-on", "clip-off"]
    assert plan["edit"]["beats"][0]["media"] == ["media/photo-own.jpg", "media/still-own.png"], "the photo itself needs no second answer"
    again = call(shop, "plan", action="check", account=shop.account, run=out["run"], plan=plan)
    assert again["estimate"]["total_usd"] == pytest.approx(out["delta_usd"], abs=.01)
    kept = files.run(ws, out["run"])["film"]["given"]["clip-on"]
    assert kept["make"] == "inbox/wide.jpg" and "items" not in kept
    assert films.as_asked({"clip-on": kept})["clip-on"] == {"make": "inbox/wide.jpg", "shows": "A thumb presses the switch."}


def test_a_shot_can_still_be_a_file_of_their_own_and_one_shot_can_have_another_photo(shop, lamp, monkeypatch):
    monkeypatch.setattr(footage, "picture", lambda path, at: photo(90, 160))
    came = bring(shop, "lamp-list")
    own = made(shop, came, answers(came, **{"clip-on": "inbox/me.mp4"}))
    assert own["ok"] and [one["swap"] for one in own["shots"]] == ["clip-off"], own["errors"]
    one = swap(shop, came["film"]["run"], answers(came, **{"clip-on": {"make": "inbox/bread.jpg", "shows": "A hand lifts it."}, "clip-off": "inbox/me.mp4", "photo": "inbox/bread.jpg"}))
    assert one["ok"] and [row["swap"] for row in one["shots"]] == ["clip-on"], one["errors"]     # without `make_from`: only what says so, and the still that belongs to it


def test_a_still_of_a_shot_comes_from_the_shot_whoever_made_it(shop, lamp, monkeypatch):
    monkeypatch.setattr(footage, "picture", lambda path, at: photo(90, 160))
    came = bring(shop, "lamp-list")
    ws = shop.for_account(shop.account)
    out = swap(shop, came["film"]["run"], answers(came, **{"clip-on": "inbox/me.mp4"}), make_from="inbox/wide.jpg", dry_run=False)
    assert out["ok"], out["errors"]
    assert ws.path("runs", out["run"], "media", "still-own.jpg").read_bytes() == photo(90, 160), "one frame of their own clip"
    out = swap(shop, came["film"]["run"], answers(came, **{"clip-on": {"shows": "A thumb presses it."}}), make_from="inbox/wide.jpg", dry_run=False)
    still = ws.path("runs", out["run"], "media", "still-own.png")
    assert still.is_file(), "the scene names a file that is there from the start"
    row = {"id": "clip-on-first-1a", "item": "clip-on-first", "job": "image", "source": "generated", "file": "raw/clip-on-first-1a.png"}
    ws.write(ws.path("runs", out["run"], row["file"]), corekit.png())
    monkeypatch.setattr(files, "manifest", lambda *_: {"version": files.MANIFEST_VERSION, "rows": [{**row, "sha256": "0" * 64}]})
    films.take_in(ws, out["run"])
    assert still.read_bytes() == corekit.png(), "and it is the picture that the clip starts on, once that is made"


@pytest.fixture
def picked(shop, lamp, monkeypatch):
    """The film from one photo, whose first picture is made and picked: its still has to be that picture wherever the film is shown."""
    came = bring(shop, "lamp-list")
    given = answers(came, "voice", "shot", **{"clip-on": {"shows": "A thumb presses it."}, "own-voice": "inbox/me.wav", "own-shot": "inbox/me.mp4", "clip-off": "inbox/me.mp4"})
    out = swap(shop, came["film"]["run"], given, make_from="inbox/wide.jpg", dry_run=False)
    assert out["ok"], out["errors"]
    ws, run = shop.for_account(shop.account), out["run"]
    row = {"id": "clip-on-first-1a", "item": "clip-on-first", "job": "image", "source": "generated", "file": "raw/clip-on-first-1a.png"}
    ws.write(ws.path("runs", run, row["file"]), corekit.png())
    monkeypatch.setattr(runs, "_resolve_manifest_row", lambda run_, rows, item, **_: row if item == "clip-on-first" else None)
    return ws, run, ws.path("runs", run, "media", "still-own.png")


def test_the_finished_film_the_preview_and_a_still_show_the_picture_that_was_picked(shop, picked, monkeypatch, tmp_path):
    ws, run, still = picked
    raw = still.read_bytes()
    assert raw != corekit.png()

    class Seen(Exception):
        pass

    def stop(*_, **__):
        raise Seen

    monkeypatch.setattr(render_ops.films, "held", stop)     # what `build` does right after
    with pytest.raises(Seen):
        render_ops.build(ws, {"run": run})
    assert still.read_bytes() == corekit.png(), "the finished film"
    monkeypatch.undo()
    monkeypatch.setattr(runs, "_resolve_manifest_row", lambda run_, rows, item, **_: {"file": "raw/clip-on-first-1a.png"} if item == "clip-on-first" else None)
    for name, show in {"the preview": lambda: preview._make(ws, run, tmp_path / "x"), "a still": lambda: render_ops.snapshot(ws, {"run": run})}.items():
        still.write_bytes(raw)
        monkeypatch.setattr(video_build, "compile_preview_timelines", stop)
        before = preview.stamp(ws, run, files.plan(ws, run))
        with pytest.raises(Seen):
            show()
        assert still.read_bytes() == corekit.png() and preview.stamp(ws, run, files.plan(ws, run)) != before, name


def test_another_pick_is_another_film_for_an_open_page(picked):
    ws, run, _ = picked
    before = preview.stamp(ws, run, files.plan(ws, run))
    files.save_run(ws, {**files.run(ws, run), "picks": {"clip-on-first": {"row": "clip-on-first-1b", "sha256": "0" * 64, "said": "this one", "how": "told", "by": "me", "at": "2026-12-30T10:00:00Z"}}})
    assert preview.stamp(ws, run, files.plan(ws, run)) != before


# --- what is asked and refused -------------------------------------------------------------------------

@pytest.mark.parametrize("values, make_from, says", [
    ({}, "inbox/wide.jpg", SHOT["ask"]),                                                            # nobody said what this shot shows
    ({"clip-on": {"shows": "  "}}, "inbox/wide.jpg", SHOT["ask"]),
    ({"clip-on": {"shows": "A thumb presses it."}}, None, "make_from"),                             # made of what?
    ({"clip-on": {"shows": "x" * 400}}, "inbox/wide.jpg", "characters"),
    ({"clip-on": {"shows": "A thumb presses it.", "colour": "red"}}, "inbox/wide.jpg", "shows"),
    ({"clip-on": {"shows": "A thumb presses it."}}, "inbox/none.jpg", "path of a photo"),
    ({"clip-on": {"shows": "A thumb presses it."}}, "inbox/notes.txt", "JPEG"),
    ({"clip-on": {"shows": "A thumb presses it."}}, 7, "path of a photo"),
])
def test_what_is_missing_is_asked_in_words_that_repair_it(shop, lamp, values, make_from, says):
    came = bring(shop, "lamp-list")
    out = swap(shop, came["film"]["run"], answers(came, **values), **({"make_from": make_from} if make_from is not None else {}))
    assert not out["ok"] and says in " ".join(f"{e['rule']} {e['fix']}" for e in out["errors"]), out["errors"]


def test_our_own_photo_makes_no_shot(shop, lamp):
    came = bring(shop, "lamp-list")
    ws = shop.for_account(shop.account)
    ws.write(ws.path("inbox", "lamp.jpg"), (lamp / "media" / "lamp.jpg").read_bytes())
    out = swap(shop, came["film"]["run"], answers(came, **{"clip-on": {"shows": "A thumb presses it."}}), make_from="inbox/lamp.jpg")
    assert not out["ok"] and any("our own" in e["rule"] for e in out["errors"])


def test_our_own_photo_makes_not_even_one_shot(shop, lamp):
    """The photo of the film is their own, and only the photo for this one shot is ours: nobody else looks at that one."""
    came = bring(shop, "lamp-list")
    ws = shop.for_account(shop.account)
    ws.write(ws.path("inbox", "lamp.jpg"), (lamp / "media" / "lamp.jpg").read_bytes())
    out = swap(shop, came["film"]["run"], answers(came, **{"clip-on": {"make": "inbox/lamp.jpg", "shows": "A thumb presses it."}, "photo": "inbox/bread.jpg"}), make_from="inbox/wide.jpg")
    assert not out["ok"] and [e["field"].rpartition(".")[2] for e in out["errors"] if "our own" in e["rule"]] == ["clip-on"], out["errors"]


def test_a_forgotten_clip_says_that_it_can_be_made(shop, lamp):
    came = bring(shop, "lamp-list")
    out = swap(shop, came["film"]["run"], answers(came))
    left = next(e for e in out["errors"] if "media/on.mp4" in e["rule"])
    assert "make_from" in left["fix"] and "$" in left["fix"]


def test_a_film_without_such_a_shot_takes_no_photo_for_all(shop, tmp_path, monkeypatch):
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    film(tmp_path / "films")
    came = bring(shop, "lamp-list")
    out = made(shop, came, theirs({"swap": came["swap"]}))
    assert not out["ok"] and "make_from" in out["errors"][0]["field"]


# --- the picture of a thing in a new scene -------------------------------------------------------------

def test_a_photo_goes_into_a_new_picture_as_the_thing_that_it_shows(shop, lamp):
    came = bring(shop, "lamp-list")
    ws = shop.for_account(shop.account)
    plan = {**files.plan(ws, came["film"]["run"]), "items": [{"id": "new", "job": "image", "shape": "9:16", "source_image": "inbox/wide.jpg", "seen": "It stands in the snow."}], "edit": None}
    plan = {k: v for k, v in plan.items() if k not in ("edit", "reuse_from")}
    from core import plans
    paid = plans.check(ws, plan)["paid"][0]
    assert [p["file"] for p in paid["job"]["pictures"]] == ["inbox/wide.jpg"]
    assert "It stands in the snow." in paid["job"]["prompt"] and "keep" in paid["job"]["prompt"].lower()
    assert "exact camera position" not in paid["job"]["prompt"], "a new scene is no edit of the photo"


# --- the films that ship -------------------------------------------------------------------------------

@pytest.fixture
def far(monkeypatch, tmp_path):
    """The large media of the films, which lie on a server: a file of the same kind, size and length stands in for each."""
    def fetch(url, bytes_, sha, name, until):
        one = next(m for slug in SHIPPED for m in films.load(slug)["record"]["media"] if m["sha256"] == sha)
        path = tmp_path / "far" / f"{sha}.{name.rpartition('.')[2]}"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(corekit.mp4(one["seconds"], one["width"], one["height"]) if name.endswith(".mp4") else wav(one["seconds"]) if name.endswith(".wav") else photo(one["width"], one["height"]))
        return path
    monkeypatch.setattr(film_files, "fetch", fetch)


def one_photo(came) -> tuple[dict, str]:
    """What a shop with one photo gives: its words, and for each shot what is seen."""
    values = answers(came)
    for one in came["swap"]:
        if one.get("fit") == "cutout":
            values[one["id"]] = "inbox/logo.png"
        elif "make" in one and "ask" in one["make"]:
            values[one["id"]] = {"shows": "A hand puts it down on the table and lets it go."}
    if "say" in values:
        values["say"] = next(one["now"] for one in came["swap"] if one["id"] == "say").replace("Got a bike that nobody will touch?", "Stale bread again?").replace("Bring it in.", "Come by at five.") \
            .replace("I'll look at it today,", "We bake it for you,").replace("and you'll ride it home.", "and you eat it warm.")
    return values


def test_five_films_ask_for_no_clip_any_more():
    clips = {slug for slug in SHIPPED if any(s["takes"] == "clip" for s in films.load(slug)["record"]["swap"])}
    assert clips == set(MADE) and len(MADE) == 5
    for slug in MADE:
        record = films.load(slug)["record"]
        assert all("make" in one for one in record["swap"] if one["takes"] == "clip"), slug


@pytest.mark.parametrize("slug", MADE)
def test_a_shop_with_one_photo_can_take_this_film(shop, far, slug):
    came = bring(shop, slug)
    out = swap(shop, came["film"]["run"], one_photo(came), make_from="inbox/bread.jpg", dry_run=False)
    assert out["ok"], out["errors"]
    ws = shop.for_account(shop.account)
    plan = files.plan(ws, out["run"])
    again = call(shop, "plan", action="check", account=shop.account, run=out["run"], plan=plan)
    assert again["estimate"]["total_usd"] == pytest.approx(out["delta_usd"], abs=.02)
    assert {one["swap"] for one in out["shots"]} == {one["id"] for one in came["swap"] if one["takes"] == "clip"}
    assert out["delta_usd"] == pytest.approx(came["film"]["from_one_photo"]["about_usd"], abs=.35), "what the film says that it costs is what the Estimate asks"
    assert not [line for line in out["warnings"] if "prompt" in line and "characters" in line], out["warnings"]


def test_the_speaker_says_the_persons_words_and_has_an_invented_face_or_a_cast_members(shop, far):
    came = bring(shop, "explain-above-talk-below")
    values = one_photo(came)
    out = swap(shop, came["film"]["run"], values, make_from="inbox/bread.jpg", dry_run=False)
    assert out["ok"], out["errors"]
    plan = files.plan(shop.for_account(shop.account), out["run"])
    items = {item["id"]: item for item in plan["items"]}
    assert items["talk-voice"]["text"] == values["say"] == plan["edit"]["script"]
    assert items["words"]["ref"] == "talk-voice" and "source" not in items["words"]
    assert items["talk"]["job"] == "presenter" and items["talk"]["audio_ref"] == "talk-voice" and items["talk"]["frame"] == "talk-face" and items["talk-face"]["pick"] is True
    assert "source_image" not in items["talk-face"], "the photo of the product is not the face"
    assert plan["edit"]["presenter"] == {"item": "talk"} and plan["edit"]["visuals"][0]["source"] == "talk"
    real = swap(shop, came["film"]["run"], {**values, "talk": {"make": "inbox/me.jpg"}}, make_from="inbox/bread.jpg")
    assert not real["ok"] and "onsent" in " ".join(e["fix"] for e in real["errors"])
    member = swap(shop, came["film"]["run"], {**values, "talk": {"asset": "ana"}}, make_from="inbox/bread.jpg")
    assert not member["ok"] and any("ana" in json.dumps(e) for e in member["errors"]), "a Cast member of the film's Board, whose Consent the check of the Plan asks for"


# --- the gate ------------------------------------------------------------------------------------------

def test_the_made_up_film_with_shots_passes_the_gate(lamp):
    assert films.faults(lamp, STYLES) == []


@pytest.mark.parametrize("change, says", [
    (lambda make: make.pop("scene"), "scene"),
    (lambda make: make.pop("seconds"), "seconds"),
    (lambda make: make.pop("ask"), "ask"),
    (lambda make: make.update({"seconds": 1}), "2 s"),
    (lambda make: make.update({"seconds": 7}), "7"),
    (lambda make: make.update({"is": "still", "of": "clip-gone"}), "clip-gone"),
    (lambda make: make.update({"scene": "The {colour} table."}), "{colour}"),
    (lambda make: make.update({"is": "photo"}), "photo"),
])
def test_the_gate_names_what_is_wrong_with_a_shot(tmp_path, change, says):
    def broken(record, plan, media):
        with_shots(record, plan, media)
        change(next(one for one in record["swap"] if one["id"] == "clip-on")["make"])
    found = films.faults(film(tmp_path, change=broken), STYLES)
    assert any("clip-on" in one and says in one for one in found), found


def test_the_gate_checks_the_plan_of_every_shot(lamp):
    from tools import starter_film
    assert starter_film.made(lamp) == []
    record = yaml.safe_load((lamp / "film.yaml").read_text())
    next(one for one in record["swap"] if one["id"] == "clip-on")["make"]["camera"] = "The camera stands still. " * 100
    (lamp / "film.yaml").write_text(yaml.safe_dump(record, sort_keys=False, allow_unicode=True))
    assert any("clip-on" in one for one in starter_film.made(lamp))


def test_the_shared_words_name_models_that_can_do_it():
    rules = film_shots.rules()
    for part, does in (("still", "image"), ("clip", "video"), ("speaker", "presenter")):
        assert does in data.model(rules["models"][part])["does"]


# --- letters and people --------------------------------------------------------------------------------

@pytest.mark.parametrize("line, told", [("我们的面包", True), ("خبزنا", True), ("Хлеб", False), ("Hleb s kvascem, čaj i žuto", False)])
def test_a_line_in_letters_that_the_film_has_no_font_for_is_said(shop, tmp_path, monkeypatch, line, told):
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    home = film(tmp_path / "films")
    page = home / "scenes" / "sign.html"
    page.write_text(page.read_text().replace("<style>", '<style>@font-face{font-family:Inter;src:url("fonts/inter-variable.ttf")}@font-face{font-family:Baskervville;src:url("fonts/baskervville-italic.ttf")}#sign{font:700 60px Inter}', 1))
    came = bring(shop, "lamp-list")
    out = swap(shop, came["film"]["run"], theirs({"swap": came["swap"]}, shop=line))
    found = [one for one in out["warnings"] if "font" in one]
    assert bool(found) is told and (not told or ("`shop`" in found[0] and line[0] in found[0])), out["warnings"]


def test_who_is_invented_is_said_in_words_that_fit_one_and_several():
    record = {"people": [{"who": "The hands and the riders", "invented": True, "in": ["media/a.mp4"]}, {"who": "The mechanic", "invented": True, "in": ["media/b.mp4"]}]}
    said = films.people({"record": record})
    assert said[0].startswith("Invented by us: the hands and the riders.") and said[1].startswith("Invented by us: the mechanic.")
    assert not any(re.search(r"riders? is|this person", one) for one in said)


def test_a_speaker_keeps_their_own_speed_and_stays_until_the_film_ends(shop, far):
    """A segment with a fixed end slows a shorter recording down, and then the lips leave the voice. One that ends before the last card leaves half of the picture dark."""
    plan = films.load("explain-above-talk-below")["plan"]
    (shown,), last = plan["edit"]["visuals"], plan["edit"]["beats"][-1]
    assert "end" not in shown and shown["hold_s"] >= last["duration_s"] == shown["pad_end_s"]
    assert plan["edit"]["script"].index("@{/ride}") < plan["edit"]["script"].index("@{~done!}") and shown["during_selection"] == "ride" and last["at_moment"] == "done"


def test_the_name_of_a_file_is_no_word_of_ours(shop, lamp, tmp_path):
    record, plan = {"example": [{"says": "Lumen", "is": "name"}], "media": [], "swap": [], "language": "en"}, {"items": [], "edit": {"audio": {"music_file": "media/lumen.mp3"}, "beats": [{"media": ["media/lumen.jpg"], "text": "Ours"}]}}
    assert swaps.left(record, plan, {}) == []
    plan["edit"]["beats"][0]["text"] = "By Lumen"
    assert [one["at"] for one in swaps.left(record, plan, {})] == [["plan: edit.beats[0].text"]]


def test_a_clip_that_starts_on_a_made_picture_takes_its_look_from_it(shop, far):
    from core import plans
    came = bring(shop, "ad-from-a-phone-photo")
    out = swap(shop, came["film"]["run"], one_photo(came), make_from="inbox/bread.jpg", dry_run=False)
    ws = shop.for_account(shop.account)
    paid = {one["item"]: one["job"] for one in plans.check(ws, files.plan(ws, out["run"]))["paid"]}
    assert "handheld" not in paid["clip-1"]["prompt"], "the words of the Style would fight the tripod and the light of the picture"
    assert all(len(paid[f"clip-{n}"]["prompt"]) < 2000 for n in range(1, 5))


def test_a_bakery_may_have_bread_in_its_own_shot(shop, far):
    came = bring(shop, "tell-it-as-a-story")
    said = one_photo(came) | {"clip-1": {"shows": "A hand cuts the bread."}}
    out = swap(shop, came["film"]["run"], said, make_from="inbox/bread.jpg")
    assert out["ok"], out["errors"]


def test_a_host_without_these_models_still_lists_the_films(monkeypatch):
    had = data.model
    monkeypatch.setattr(data, "model", lambda name: None if str(name).startswith("openclips-") else had(name))
    assert [one["slug"] for one in films.rows()] == SHIPPED and not any("from_one_photo_usd" in one for one in films.rows())


@pytest.mark.parametrize("shows, alone", [
    ("The boots stand on the floor and the first light moves across them.", True), ("A lamp is lit.", True), ("Steam rises from the bowl.", True),
    ("A hand comes in and takes the mug.", False), ("She walks past the dog.", False), ("A thumb pulls the lace tight.", False), ("Somebody carries it to the table.", False), ("Ruka uzima šolju.", False),
])
def test_a_hand_is_only_in_a_picture_whose_sentence_has_somebody(shows, alone):
    swap = next(one for one in films.load("which-one-would-you-post")["record"]["swap"] if one["id"] == "clip-a")
    first = film_shots.items(swap, shape="9:16", shows=shows, photo="inbox/own.jpg")[0]["seen"]
    assert ("There is no hand" in first) == alone and ("comes in low from the side" in first) != alone and "{" not in first
