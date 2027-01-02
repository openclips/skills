"""Starter Films: a finished film of the Catalog becomes the person's own, and nothing of our invented brand stays in it."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import re
import shutil
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from adapters import film_files, network
from core import changes, data, files, films, runs, swaps, tools
from core.media import size as media_size
from tests import corekit

SHIPPED = films.slugs()
STYLES = set(data.styles())


def wav(seconds: float) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", ""))
        w.writeframes(b"\0\0" * int(8000 * seconds))
    return out.getvalue()


def photo(wide: int = 1080, high: int = 1920, colour: tuple = (60, 120, 90)) -> bytes:
    return cv2.imencode(".jpg", np.full((high, wide, 3), colour, np.uint8))[1].tobytes()


def cutout() -> bytes:
    picture = np.zeros((200, 600, 4), np.uint8)
    picture[60:140, 60:540] = (30, 90, 200, 255)
    return cv2.imencode(".png", picture)[1].tobytes()


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """A Workspace with one Account of a made-up shop, its own files in `inbox/`, and a computer without earlier films."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home"))
    ws = corekit.stage(tmp_path / "ws")
    ws.account = call(ws, "account", action="create", name="Harbor Loaf", language="en", presenter_mode="footage_only")["account"]
    mine = ws.for_account(ws.account)
    for name, blob in {"bread.jpg": photo(colour=(40, 90, 160)), "wide.jpg": photo(2400, 1800), "logo.png": cutout(), "me.mp4": corekit.mp4(12, 1080, 1920), "short.mp4": corekit.mp4(2, 1080, 1920),
                       "me.wav": wav(9), "long.wav": wav(20), "notes.txt": b"no photo"}.items():
        mine.write(mine.path("inbox", name), blob)
    return ws


def call(ws, tool, **args):
    out = tools.call(ws, tool, args)
    assert out["ok"], out["errors"]
    return out


def bring(ws, slug: str, **more):
    return call(ws, "style", action="fork", account=ws.account, pack=slug, **more)


def swap(ws, run: str, values: dict, *, dry_run: bool = True, **more) -> dict:
    out = tools.call(ws, "plan", {"action": "variants", "account": ws.account, "run": run, "plan": {"dry_run": dry_run, "variants": [{"label": "mine", "swap": values, **more}]}})
    assert "variants" in out, out["errors"]
    assert out["ok"] == out["variants"][0]["ok"] and bool(out["errors"]) != out["ok"], "a call of which nothing can be made says so in its first line"
    return {**out["variants"][0], "next": out["next"]}


def theirs(film: dict, **more) -> dict:
    """A value of the made-up shop for each swap of a film."""
    out = {}
    for n, one in enumerate(film["swap"]):
        if "instead_of" in one:
            continue
        out[one["id"]] = {"words": f"Harbor {chr(65 + n)}"[:one.get("most", 99)], "lines": ["Baked at five"], "number": 2, "photo": "inbox/bread.jpg", "logo": "inbox/logo.png",
                          "clip": "inbox/me.mp4", "sound": "inbox/long.wav", "colour": {"accent": "#0b5c8a", "ink": "#14181c", "paper": "#f4f7f8"}.get(one["id"], "#0b5c8a")}[one["takes"]]
    return {**out, **more}


@pytest.mark.parametrize("slug", SHIPPED)
def test_each_screen_of_a_film_has_a_name_and_each_of_its_lines_and_colours_a_swap(slug):
    """What the preview needs to show a field for everything that a person sees, and two buttons for each scene. A screen is a
    beat of its own, or one of the `screens` of a beat that never cuts."""
    film = films.load(slug)
    beats, scenes = film["plan"]["edit"]["beats"], {name: text for name, text in film["texts"].items() if name.startswith("scenes/")}
    assert len({beat["scene"] for beat in beats}) == len(beats) == len(scenes)
    screens = [one["id"] for beat in beats for one in beat.get("screens") or [beat]]
    assert len(screens) > 1 and "end_card" not in screens
    seen = {swap["id"]: changes._seen_in(film["plan"], film["texts"], swap)["in"] for swap in film["record"]["swap"] if any("scene" in spot for spot in swap["at"])}
    assert all(seen.values()) and {name for names in seen.values() for name in names} <= {*screens, "end_card"}, seen     # each line belongs to the screen on which it is read
    assert [line for line in films.unchanged(film) if len(line) > 1] == []     # a number or a letter alone may stay
    assert [one["id"] for one in film["record"]["swap"] if "#rr" in one["ask"]] == []     # a person reads it beside the field
    colours = {spot["board"] for one in film["record"]["swap"] for spot in one["at"] if "board" in spot}
    used = {name for name in swaps.COLOURS if any(re.search(rf"--{name}(?![\w-])", text) for text in scenes.values())}
    assert colours == used and "accent" in colours     # no colour that changes nothing, and none that nobody can change


# --- a made-up film with everything that a model makes --------------------------------------------------

SAYS = "Lumen lamps cost forty dollars. They last nine years."
SCENE = """<template><div data-composition-id="sign" data-width="1080" data-height="1920"><style>#sign p{color:var(--ink)}</style>
<img src="media/lamp.jpg" alt=""><p>Lu<b>m</b>en &amp; Co</p><p>Only 3 left, at $40</p>
<script>const card = {"shop": "Lumen & Co", "left": 3}; const tl = window.OpenClipsTimeline.timeline({paused:true}); window.__timelines["sign"] = tl;</script></div></template>"""


def film(folder: Path, *, change=lambda record, plan, media: None) -> Path:
    """The folder of a made-up film: a voice with its transcript, a generated shot, a photo, a scene and an end card."""
    home = folder / "lamp-list"
    shutil.rmtree(home, ignore_errors=True)
    for name in ("scenes", "media"):
        (home / name).mkdir(parents=True)
    words = [{"word": w, "start": n * .5, "end": n * .5 + .4} for n, w in enumerate(SAYS.split())]
    media = {"media/lamp.jpg": photo(), "media/voice.wav": wav(6), "media/words.json": json.dumps({"words": words}).encode(), "media/shot.mp4": corekit.mp4(5, 720, 1280)}
    plan = {
        "version": 1, "kind": "video", "format": "short-edit", "language": "en", "sizes": ["instagram/reel"],
        "brief": {"goal": "trust", "payoff_beat": "One reason, then the price."},
        "items": [{"id": "voice", "job": "voice", "text": SAYS}, {"id": "words", "job": "speech", "ref": "voice", "language": "en", "says": SAYS},
                  {"id": "shot", "job": "video", "seconds": 5, "shape": "9:16", "resolution": "720p", "audio_mode": "silent",
                   "shots": [{"seconds": 5, "seen": "A brass desk lamp is switched on by a hand.", "camera": "static"}]}],
        "edit": {"captions_enabled": False, "auto_hook": False,
                 "visuals": [{"id": "shot", "start": 0, "end": 5}],
                 "beats": [{"id": "sign", "device": "scene", "scene": "scenes/sign.html", "media": ["media/lamp.jpg"], "start": 5, "end": 8},
                           {"id": "list", "widget": "kinetic-type-swap", "widget_vars": {"words": [{"text": "Nine years", "at": 1}, {"text": "One lamp", "at": 2}]}, "start": 1, "end": 4}],
                 "end_card": {"mode": "sheet", "headline": "Lumen & Co", "url": "lumen.example", "duration_s": 2}},
    }
    record = {
        "version": "1.0.0", "slug": "lamp-list", "title": "A lamp and its price", "summary": "A lamp is lit and its price is said.", "works": "The light answers the first line.",
        "when": "Take it for one thing with one price.", "language": "en", "style": "product-commercial", "seconds": 10.0, "rights": "OpenClips made this film and gives it away.",
        "media": [
            {"file": "media/lamp.jpg", "what": "The lamp.", "made_by": "Generated", "ours": True, "shows_example": True},
            {"file": "media/voice.wav", "what": "The voice.", "made_by": "Generated", "ours": True, "item": "voice", "model": data.task("voice.speak")["default"], "seconds": 6.0},
            {"file": "media/words.json", "what": "Its transcript.", "made_by": "Generated", "ours": True, "item": "words", "model": data.task("speech.read")["default"]},
            {"file": "media/shot.mp4", "what": "The lamp is switched on.", "made_by": "Generated", "ours": True, "item": "shot", "model": data.task("clip.make")["default"],
             "shows_example": True, "seconds": 5.0, "width": 720, "height": 1280}],
        "people": [{"who": "The hand at the lamp", "invented": True, "in": ["media/shot.mp4"]}],
        "example": [{"says": "Lumen", "is": "name"}, {"says": "Lumen & Co", "is": "name"}, {"says": "lumen.example", "is": "address"}, {"says": "$40", "is": "price"},
                    {"says": "forty dollars", "is": "price"}, {"says": "nine years", "is": "claim"}],
        "swap": [
            {"id": "voice", "what": "What the voice says.", "ask": "What should the voice say?", "takes": "words", "most": 160, "cost": "estimate",
             "at": [{"plan": "items[voice].text"}, {"plan": "items[words].says"}]},
            {"id": "own-voice", "what": "Their own recording.", "ask": "Or is there a recording?", "takes": "sound", "seconds": 5, "instead_of": "voice", "cost": "free",
             "at": [{"item": "voice", "drop": ["words"]}]},
            {"id": "shot", "what": "What the shot shows.", "ask": "What happens in it?", "takes": "words", "most": 200, "cost": "estimate", "at": [{"plan": "items[shot].shots[0].seen"}]},
            {"id": "own-shot", "what": "Their own clip.", "ask": "Or is there a clip?", "takes": "clip", "seconds": 5, "instead_of": "shot", "cost": "free", "at": [{"item": "shot"}]},
            {"id": "photo", "what": "The photo.", "ask": "Which photo?", "takes": "photo", "cost": "free", "at": [{"media": "media/lamp.jpg"}]},
            {"id": "shop", "what": "The shop's name.", "ask": "What is the shop called?", "takes": "words", "most": 24, "cost": "free",
             "at": [{"plan": "edit.end_card.headline"}, {"scene": "scenes/sign.html", "text": "Lu<b>m</b>en &amp; Co"}, {"scene": "scenes/sign.html", "text": "Lumen & Co"}]},
            {"id": "price", "what": "The price.", "ask": "What does it cost?", "takes": "words", "most": 10, "cost": "free",
             "at": [{"scene": "scenes/sign.html", "text": "Only 3 left, at $40", "part": "$40"}]},
            {"id": "stock", "what": "How many are left.", "ask": "How many are left?", "takes": "number", "most": 99, "must": True, "cost": "free",
             "at": [{"scene": "scenes/sign.html", "text": "Only 3 left", "part": "3"}, {"scene": "scenes/sign.html", "text": '"left": 3', "part": "3"}]},
            {"id": "claims", "what": "The short lines.", "ask": "Which two short lines?", "takes": "lines", "most": 18, "most_lines": 3, "cost": "free", "at": [{"plan": "edit.beats[list].widget_vars.words"}]},
            {"id": "address", "what": "The address.", "ask": "Where do people buy?", "takes": "words", "most": 30, "optional": True, "cost": "free", "at": [{"plan": "edit.end_card.url"}]},
            {"id": "accent", "what": "The colour.", "ask": "Which colour?", "takes": "colour", "cost": "free", "at": [{"board": "accent"}]}],
    }
    change(record, plan, media)
    for name, blob in media.items():
        (home / name).write_bytes(blob)
    (home / "scenes" / "sign.html").write_text(SCENE)
    (home / "plan.json").write_text(json.dumps(plan))
    (home / "film.mp4").write_bytes(corekit.mp4(10, 540, 960))
    for one in record["media"]:
        if (home / one["file"]).is_file():
            one.update({"sha256": files.sha256(home / one["file"]), "bytes": (home / one["file"]).stat().st_size, **{k: v for k, v in one.items() if k == "sha256"}})
            if one["file"].endswith(".jpg"):
                one.update(zip(("width", "height"), media_size((home / one["file"]).read_bytes()) or ()))
    record.setdefault("finished", {"file": "film.mp4", "sha256": files.sha256(home / "film.mp4"), "bytes": (home / "film.mp4").stat().st_size, "width": 540, "height": 960})
    (home / "film.yaml").write_text(yaml.safe_dump(record, sort_keys=False, allow_unicode=True))
    return home


@pytest.fixture
def lamp(tmp_path, monkeypatch):
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    return film(tmp_path / "films")


# --- the films that ship --------------------------------------------------------------------------------

@pytest.mark.parametrize("slug", SHIPPED)
def test_a_shipped_film_can_be_given_away_and_changed(slug):
    assert films.faults(films.folder() / slug, STYLES) == []


@pytest.mark.parametrize("slug", SHIPPED)
def test_a_shipped_film_becomes_the_shops_own_and_keeps_nothing_of_ours(shop, slug):
    here = films.load(slug)
    if any(one.get("url") for one in here["record"]["media"]):
        pytest.skip("its large media are fetched from the internet")
    came = bring(shop, slug)
    mine, run = shop.for_account(shop.account), came["film"]["run"]
    assert (shop.root / came["workspace_outputs"][0]).is_file()
    assert files.run(mine, run)["estimate"]["to_pay_usd"] == 0
    made = swap(shop, run, theirs(came), dry_run=False)
    assert made["ok"], made["errors"]
    new = mine.path("runs", made["run"])
    written = " ".join(p.read_text(errors="replace") for p in [new / "plan.json", *new.glob("scenes/*")])
    for one in here["record"]["example"]:
        assert swaps.said_in(written, one["says"]) is None, one
    ours = {one["sha256"] for one in here["record"]["media"] if one.get("shows_example")}
    assert not ours & {hashlib.sha256(p.read_bytes()).hexdigest() for p in new.rglob("*") if p.is_file()}


@pytest.mark.parametrize("slug", SHIPPED)
def test_each_thing_that_a_person_forgets_is_named_with_its_question(shop, slug):
    here = films.load(slug)
    if any(one.get("url") for one in here["record"]["media"]):
        pytest.skip("its large media are fetched from the internet")
    came = bring(shop, slug)
    whole = theirs(came)
    speaks = [one for one in came["swap"] if one.get("says_example")]
    assert speaks
    for one in speaks:
        left = swap(shop, came["film"]["run"], {k: v for k, v in whole.items() if k != one["id"]})
        assert not left["ok"] and any(one["id"] in e.get("allowed", ()) and one["ask"] in e["fix"] for e in left["errors"]), one["id"]


# --- finding a film and bringing it in ------------------------------------------------------------------

def test_an_agent_finds_the_films_where_it_looks_first(shop, lamp):
    row = {"slug": "lamp-list", "title": "A lamp and its price", "when": "Take it for one thing with one price.", "shape": "9:16", "seconds": 10.0,
           "estimate_to_change": ["voice", "shot"]}
    for out in (call(shop, "context"), call(shop, "style", action="catalog")):
        assert row.items() <= out["films"][0].items() and len(json.dumps(out["films"][0])) < 800
    assert "`films`" in call(shop, "context", account=shop.account)["next"]["why"]
    lost = tools.call(shop, "style", {"action": "fork", "account": shop.account})
    assert "lamp-list" in lost["errors"][0]["allowed"]


def test_a_film_comes_in_as_a_finished_run_that_cost_nothing(shop, lamp):
    came = bring(shop, "lamp-list")
    mine, run = shop.for_account(shop.account), came["film"]["run"]
    state, rows = files.run(mine, run), files.manifest(mine, run)["rows"]
    assert state["film"] == {"slug": "lamp-list", "version": "1.0.0", "sha256": state["film"]["sha256"]}
    assert {row["item"]: row["usd"] for row in rows} == {"voice": 0.0, "words": 0.0, "shot": 0.0}
    assert all(row["record"].startswith("film:lamp-list@1.0.0/media/") for row in rows)
    shown = runs.view(mine, run)
    assert {item["state"] for item in shown["items"]} == {"made"} and shown["estimate"]["to_pay_usd"] == 0 and shown["money"]["spent_usd"] == 0
    assert came["warnings"] == ["Invented by us: the hand at the lamp. Never say that a real customer or a real expert is seen there."]
    step = came["next"]
    assert (step["tool"], step["args"]["action"], step["args"]["run"], step["args"]["plan"]["dry_run"]) == ("plan", "variants", run, True)
    assert step["fill"] == ["plan.variants[0].swap"]
    costs = {one["id"]: one["cost"] for one in came["swap"]}
    assert costs["voice"] == "estimate" and costs["photo"] == "free"
    assert next(one["now"] for one in came["swap"] if one["id"] == "claims") == ["Nine years", "One lamp"]
    assert "stays" not in came and next(one["now"] for one in came["swap"] if one["id"] == "accent").startswith("#")
    again = bring(shop, "lamp-list")
    assert again["film"]["run"] == run and "already" in again["did"] and len(files.run_ids(mine)) == 1
    assert bring(shop, "lamp-list", name="Another brand")["film"]["run"] != run
    assert call(shop, "context", account=shop.account, run=run)["next"]["args"]["action"] == "variants"


def test_what_no_swap_changes_is_said_and_warned_of_in_another_language(shop, tmp_path, monkeypatch):
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    film(tmp_path / "films", change=_set("plan.edit.end_card.cta", "Order it today"))
    assert (came := bring(shop, "lamp-list"))["stays"] == ["Order it today"] and len(came["warnings"]) == 1
    other = call(shop, "account", action="create", name="Radnja", language="sr", dialect="ijekavian")["account"]
    out = call(shop, "style", action="fork", account=other, pack="lamp-list")
    assert "speaks `sr`" in out["warnings"][-1]


def test_a_film_stays_in_its_account(shop, lamp):
    run = bring(shop, "lamp-list")["film"]["run"]
    other = call(shop, "account", action="create", name="Other", language="en")["account"]
    out = tools.call(shop, "plan", {"action": "variants", "account": other, "run": run, "plan": {"variants": [{"label": "x", "swap": {}}]}})
    assert not out["ok"] and not files.run_ids(shop.for_account(other))


# --- changing it ----------------------------------------------------------------------------------------

def test_everything_free_costs_nothing_and_what_a_model_makes_has_an_estimate(shop, lamp):
    came = bring(shop, "lamp-list")
    run, whole = came["film"]["run"], theirs(came)
    free = {k: v for k, v in whole.items() if k not in ("voice", "shot")}
    made = swap(shop, run, {**free, "own-voice": "inbox/me.wav", "own-shot": "inbox/me.mp4"}, dry_run=False)
    assert made["ok"] and made["delta_usd"] == 0 and made["fresh_items"] == [] and made["next"]["tool"] == "render"
    mine = shop.for_account(shop.account)
    plan = files.plan(mine, made["run"])
    assert plan["items"] == [] and plan["edit"]["audio"]["voice_file"] == "media/own-voice-own.wav" and plan["edit"]["visuals"][0]["source"] == "media/own-shot-own.mp4"
    assert mine.path("runs", made["run"], "media/own-shot-own.mp4").read_bytes() == mine.path("inbox/me.mp4").read_bytes()

    voiced = swap(shop, run, {**free, "voice": "Our bread is six dollars.", "own-shot": "inbox/me.mp4"})
    assert voiced["ok"] and set(voiced["fresh_items"]) == {"voice", "words"} and voiced["delta_usd"] > 0
    rows = {row["item"]: row for row in voiced["variants"][0]["estimate"]["rows"]} if voiced.get("variants") else {row["item"]: row for row in voiced["estimate"]["rows"]}
    assert rows["words"]["waits"] and voiced["delta_usd"] == round(rows["voice"]["usd"] + rows["words"]["usd"], 4)   # the words of the new voice are paid too
    both = swap(shop, run, whole)
    assert set(both["fresh_items"]) == {"voice", "words", "shot"} and both["delta_usd"] > voiced["delta_usd"]


def test_a_take_that_shows_our_example_may_not_stay(shop, lamp):
    came = bring(shop, "lamp-list")
    whole = theirs(came)
    left = swap(shop, came["film"]["run"], {k: v for k, v in whole.items() if k not in ("voice", "shot", "stock", "photo")})
    said = {tuple(e["allowed"]): e for e in left["errors"]}
    assert not left["ok"]
    assert "nine years" in said[("voice", "own-voice")]["rule"] and "items[voice].text" in said[("voice", "own-voice")]["field"]
    assert "media/shot.mp4" in said[("shot", "own-shot")]["rule"] and "media/lamp.jpg" in said[("photo",)]["rule"]
    assert "untrue in another film" in said[("stock",)]["rule"]


def test_a_persons_own_words_are_theirs_even_when_they_are_ours_too(shop, lamp):
    came = bring(shop, "lamp-list")
    run, whole = came["film"]["run"], theirs(came, claims=["Nine years", "Six colours"], price="$40")
    kept = swap(shop, run, whole)
    assert kept["ok"], kept["errors"]
    # A longer answer with our word in it speaks for itself, and not for the place that was not answered.
    left = swap(shop, run, {k: v for k, v in {**whole, "claims": ["Only $40 today"]}.items() if k != "price"})
    assert [e["allowed"] for e in left["errors"]] == [["price"]] and "$40" in left["errors"][0]["rule"]


def test_words_arrive_as_words_and_never_as_code(shop, lamp):
    came = bring(shop, "lamp-list")
    name = "O'Neil \"&\" </script>${x}"
    made = swap(shop, came["film"]["run"], theirs(came, shop=name, price="€9 😀", stock=12), dry_run=False)
    assert made["ok"], made["errors"]
    mine = shop.for_account(shop.account)
    page = mine.path("runs", made["run"], "scenes/sign.html").read_text()
    assert page.count("</script>") == 1 and "Only 12 left, at €9 😀" in page and '"left": 12' in page
    script = re.search(r"<script>const card = (\{.*?\});", page)[1]
    assert json.loads(script) == {"shop": name, "left": 12}
    assert "O&#x27;Neil &quot;&amp;&quot; &lt;/script&gt;${x}" in page
    assert files.plan(mine, made["run"])["edit"]["end_card"]["headline"] == name
    assert [w["text"] for w in files.plan(mine, made["run"])["edit"]["beats"][1]["widget_vars"]["words"]] == ["Baked at five"]


def test_the_persons_colours_go_to_the_board_and_unreadable_ones_are_refused(shop, lamp):
    came = bring(shop, "lamp-list")
    run, mine = came["film"]["run"], shop.for_account(shop.account)
    look = files.look_file(mine, came["board"]["id"])
    before = look.read_text()
    assert swap(shop, run, theirs(came))["ok"] and look.read_text() == before     # a preview changes nothing
    assert swap(shop, run, theirs(came), dry_run=False)["ok"] and json.loads(look.read_text())["accent"] == "#0b5c8a"
    before = files.run_ids(mine)
    out = tools.call(shop, "plan", {"action": "variants", "account": shop.account, "run": run, "plan": {"variants": [
        {"label": n, "swap": theirs(came, accent=colour)} for n, colour in (("a", "#0b5c8a"), ("b", "#aa3311"))]}})
    assert not out["ok"] and "one set of colours" in out["errors"][0]["rule"] and files.run_ids(mine) == before


def test_a_persons_own_clip_stands_in_for_a_presenter_and_the_voice_that_drove_it():
    plan = {"items": [{"id": "voice", "job": "voice", "text": "Hi"}, {"id": "words", "job": "speech", "ref": "voice", "says": "Hi"},
                      {"id": "face", "job": "image", "seen": "a woman"}, {"id": "host", "job": "presenter", "frame": "face", "audio_ref": "voice"}],
            "edit": {"presenter": {"item": "host", "layout": "split-top"}, "visuals": [{"id": "host", "start": 0}]}}
    own = {"id": "me", "takes": "clip", "at": [{"item": "host", "drop": ["voice", "face"]}]}
    new, _, _ = swaps.swapped({"swap": [own]}, plan, {}, {"me": {"name": "media/me-own.mp4", "path": "inbox/me.mp4"}})
    assert new["items"] == [{"id": "words", "job": "speech", "source": "inbox/me.mp4"}]
    assert new["edit"] == {"presenter": {"layout": "split-top", "source": "media/me-own.mp4"}, "visuals": [{"id": "host", "start": 0, "source": "media/me-own.mp4"}]}
    assert swaps.dangling(plan, new) == [] and swaps.paid(plan, own)
    halved, _, _ = swaps.swapped({"swap": [{**own, "at": [{"item": "voice"}]}]}, plan, {}, {"me": {"name": "media/me-own.wav", "path": "inbox/me.wav"}})
    assert swaps.dangling(plan, halved) == ["items[host].audio_ref"]


@pytest.mark.parametrize("name, value, says", [
    ("shop", "x" * 25, "at most 24 characters"), ("shop", "", "is a text"), ("claims", ["a", "b", "c", "d"], "at most 3 lines"), ("claims", "one", "a list of lines"),
    ("accent", "red", "#rrggbb"), ("stock", "three", "is a number"), ("stock", 100, "up to 99"), ("photo", "inbox/none.jpg", "in the Account folder"),
    ("photo", "../../etc/passwd", "in the Account folder"), ("photo", "inbox/notes.txt", "a whole JPEG"), ("own-shot", "inbox/short.mp4", "uses 5 s of it, and this lasts 2.0 s"),
    ("own-shot", "inbox/notes.txt", "can be opened"), ("nothing", "x", "a swap of this film"), ("own-voice", "inbox/me.wav", "stands instead of `voice`"),
])
def test_a_wrong_answer_is_refused_in_words_that_repair_it(shop, lamp, name, value, says):
    came = bring(shop, "lamp-list")
    values = theirs(came, **{name: value})
    if name == "own-shot":
        values.pop("shot")
    out = swap(shop, came["film"]["run"], values)
    assert not out["ok"] and any(says in e["rule"] for e in out["errors"]), out["errors"]
    assert len(files.run_ids(shop.for_account(shop.account))) == 1


def test_an_address_can_be_left_out(shop, lamp):
    came = bring(shop, "lamp-list")
    made = swap(shop, came["film"]["run"], theirs(came, address=False), dry_run=False)
    assert made["ok"] and "url" not in files.plan(shop.for_account(shop.account), made["run"])["edit"]["end_card"]


def test_a_photo_that_a_clip_starts_on_is_cut_to_its_shape(shop, tmp_path, monkeypatch):
    def starts_on_the_photo(record, plan, media):
        plan["items"][2]["frame"] = "media/lamp.jpg"
        next(s for s in record["swap"] if s["id"] == "photo")["cost"] = "estimate"
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    assert films.faults(film(tmp_path / "films", change=starts_on_the_photo), STYLES) == []
    came = bring(shop, "lamp-list")
    out = swap(shop, came["film"]["run"], theirs(came, photo="inbox/wide.jpg"))
    assert out["ok"], out["errors"]
    copy_ = next(w for w in out["warnings"] if isinstance(w, str) and "the middle of it" in w)
    made = cv2.imread(str(shop.for_account(shop.account).path(re.search(r"`(inbox/wide-9x16-\w+\.jpg)`", copy_)[1])))
    assert made.shape[:2] == (1800, 1012)
    left = swap(shop, came["film"]["run"], theirs(came, photo={"file": "inbox/wide.jpg", "focus": [0.1, 0.5]}))
    assert left["ok"] and any("inbox/wide-9x16-10-50-" in str(w) and "uses a part of it" in str(w) for w in left["warnings"])


def test_a_wide_photo_is_looked_at_where_the_product_is(shop, lamp):
    """A photo of another shape says how much of it goes. With a `focus` the film looks at that part of it."""
    came = bring(shop, "lamp-list")
    run, mine = came["film"]["run"], shop.for_account(shop.account)
    out = swap(shop, run, theirs(came, photo="inbox/wide.jpg"))
    told = next(w for w in out["warnings"] if isinstance(w, str) and "out of the picture" in w)
    assert out["ok"] and "58%" in told and '"focus": [0.3, 0.6]' in told
    assert not any("out of the picture" in str(w) for w in swap(shop, run, theirs(came))["warnings"])   # bread.jpg has our shape

    looked = {"file": "inbox/wide.jpg", "focus": [0.3, 0.725]}
    made = swap(shop, run, theirs(came, photo=looked), dry_run=False)
    assert made["ok"] and not any("out of the picture" in str(w) for w in made["warnings"])
    assert '<img src="media/photo-own.jpg" style="--focus-x:15.4%;--focus-y:50%;--at-x:50%;--at-y:72%" alt="">' in mine.path("runs", made["run"], "scenes/sign.html").read_text()
    again = tools.call(shop, "plan", {"action": "variants", "account": shop.account, "run": made["run"], "plan": {"dry_run": True, "variants": [{"label": "x", "swap": {"shop": "Other"}}]}})
    assert '"photo": {"file": "inbox/wide.jpg", "focus": [0.3, 0.72]}' in again["errors"][0]["fix"]      # the call it names can be made
    assert "tool" not in again["next"] or again["next"]["tool"] is None, "and nobody is told to make the old film"


@pytest.mark.parametrize("focus, size, box, position, at", [
    ([.35, .7], (2528, 1696), (1080, 1280), [.154, .5], [.5, .7]),      # the product comes to the middle
    ([.05, .5], (2528, 1696), (1080, 1280), [0, .5], [.088, .5]),       # as far as the photo reaches
    ([.5, .9], (1080, 1920), (1080, 1280), [.5, 1], [.5, .85]), ([.2, .2], (1080, 1280), (1080, 1280), [.5, .5], [.2, .2]),
])
def test_the_middle_of_the_product_comes_to_the_middle_of_the_box(focus, size, box, position, at):
    view = films._view(focus, size, box)
    assert view["position"] == pytest.approx(position, abs=.002) and view["at"] == pytest.approx(at, abs=.002)


@pytest.mark.parametrize("name, value, says", [
    ("photo", {"file": "inbox/wide.jpg", "focus": [30, 60]}, "from 0 to 1"), ("photo", {"file": "inbox/wide.jpg", "focus": "left"}, "from 0 to 1"),
    ("photo", {"name": "media/photo-own.jpg", "path": "inbox/wide.jpg"}, "from 0 to 1"), ("own-voice", {"file": "inbox/me.wav", "focus": [0.5, 0.5]}, "Give the path of the file"),
])
def test_a_focus_that_is_none_is_refused(shop, lamp, name, value, says):
    came = bring(shop, "lamp-list")
    out = swap(shop, came["film"]["run"], theirs(came, **{name: value}))
    assert not out["ok"] and any(says in e["fix"] for e in out["errors"]), out["errors"]


# --- after it was made ----------------------------------------------------------------------------------

def test_a_line_of_ours_that_comes_back_by_hand_stops_the_plan_and_the_drawing(shop, lamp):
    came = bring(shop, "lamp-list")
    mine, whole = shop.for_account(shop.account), theirs(came)
    whole.pop("voice"), whole.pop("shot")
    made = swap(shop, came["film"]["run"], {**whole, "own-voice": "inbox/me.wav", "own-shot": "inbox/me.mp4"}, dry_run=False)["run"]
    plan = files.plan(mine, made)
    assert call(shop, "plan", action="check", account=shop.account, run=made, plan=plan)["run"]["id"] == made
    again = copy.deepcopy(plan)
    again["edit"]["end_card"]["cta"] = "Ask LUMEN today"
    out = tools.call(shop, "plan", {"action": "check", "account": shop.account, "run": made, "plan": again})
    assert not out["ok"] and "edit.end_card.cta" in out["errors"][0]["field"] and files.plan(mine, made) == plan
    page = mine.path("runs", made, "scenes/sign.html")
    page.write_text(page.read_text().replace("<p>", "<p>Lumen ", 1))
    out = tools.call(shop, "render", {"action": "build", "account": shop.account, "run": made})
    assert not out["ok"] and "scenes/sign.html" in out["errors"][0]["field"] and "Lumen" in out["errors"][0]["rule"]
    loose = {k: v for k, v in again.items() if k != "reuse_from"}
    loose["edit"] = {"beats": [{"id": "t", "widget": "glass-title", "widget_vars": {"headline": "Lumen again"}, "start": 0, "end": 3}], "auto_hook": False}
    out = call(shop, "plan", action="check", account=shop.account, dry_run=True, plan=loose)     # another film on the same Board is only warned
    assert any(isinstance(w, dict) and w["code"] == "example_left" for w in out["warnings"])


def test_a_film_that_was_made_from_a_persons_own_film_is_still_watched(shop, lamp):
    came = bring(shop, "lamp-list")
    whole = {k: v for k, v in theirs(came).items() if k not in ("voice", "shot")}
    made = swap(shop, came["film"]["run"], {**whole, "own-voice": "inbox/me.wav", "own-shot": "inbox/me.mp4"}, dry_run=False)["run"]

    def again(headline: str) -> dict:
        return tools.call(shop, "plan", {"action": "variants", "account": shop.account, "run": made, "plan": {"variants": [
            {"label": "b", "beat_overrides": {"list": {"widget_vars": {"kicker": headline}}}}]}})["variants"][0]
    fresh = again("Warm from the oven")
    assert fresh["ok"], fresh["errors"]
    mine = shop.for_account(shop.account)
    assert mine.path("runs", fresh["run"], "media/own-shot-own.mp4").is_file() and mine.path("runs", fresh["run"], "scenes/sign.html").is_file()
    assert files.run(mine, fresh["run"])["film"]["run"] == came["film"]["run"]
    assert not (old := again("Lumen says so"))["ok"] and "Lumen" in old["errors"][0]["rule"]


@pytest.mark.parametrize("broken", [{}, {"items": "x"}, {"items": ["x"], "board": "../up"}, {"items": [{"id": "a"}], "board": "../up", "reuse_from": {"run": "../up"}}, []])
def test_a_plan_that_is_no_plan_gets_its_own_faults(shop, lamp, broken):
    came = bring(shop, "lamp-list")
    whole = {k: v for k, v in theirs(came).items() if k not in ("voice", "shot")}
    made = swap(shop, came["film"]["run"], {**whole, "own-voice": "inbox/me.wav", "own-shot": "inbox/me.mp4"}, dry_run=False)["run"]
    for run in ({"run": made}, {}):
        out = tools.call(shop, "plan", {"action": "check", "account": shop.account, "plan": broken, **run})
        assert not out["ok"] and out["errors"] and all(e["class"] != "internal" for e in out["errors"])


def test_a_preview_may_be_asked_for_beside_the_plan_too(shop, lamp):
    came = bring(shop, "lamp-list")
    out = call(shop, "plan", action="variants", account=shop.account, run=came["film"]["run"], dry_run=True, plan={"variants": [{"label": "mine", "swap": theirs(came)}]})
    assert out["dry_run"] and out["variants"][0]["ok"] and len(files.run_ids(shop.for_account(shop.account))) == 1
    assert out["next"]["args"]["plan"]["dry_run"] is False and out["next"]["fill"] == []


def test_a_film_that_was_made_from_ours_says_where_to_change_it_again(shop, lamp):
    came = bring(shop, "lamp-list")
    run, whole = came["film"]["run"], theirs(came)
    made = swap(shop, run, whole, dry_run=False)["run"]
    assert files.run(shop.for_account(shop.account), made)["film"]["given"]["shop"] == whole["shop"]
    out = tools.call(shop, "plan", {"action": "variants", "account": shop.account, "run": made, "plan": {"variants": [{"label": "x", "swap": {"price": "$5"}}]}})
    assert not out["ok"] and run in out["errors"][0]["fix"]
    out = tools.call(shop, "plan", {"action": "variants", "account": shop.account, "run": "r_00000009", "plan": {"variants": [{"label": "x", "swap": {}}]}})
    assert not out["ok"]


# --- the gate of a folder -------------------------------------------------------------------------------

def test_a_scene_may_show_two_pictures(tmp_path):
    def two(record, plan, media):
        plan["edit"]["beats"][0]["media"] = ["media/lamp.jpg", "media/shelf.jpg"]
        media["media/shelf.jpg"] = photo(1080, 1080)
        record["media"].append({"file": "media/shelf.jpg", "what": "A shelf.", "made_by": "Generated", "ours": True, "shows_example": False})

    assert not [one for one in films.faults(film(tmp_path / "films", change=two), STYLES) if "is not in `media`" in one]


def test_the_made_up_film_passes_the_gate(lamp):
    assert films.faults(lamp, STYLES) == []


def _set(path: str, value):
    def change(record, plan, media):
        here, key = swaps.holder({"record": record, "plan": plan}, path)
        here[key] = value
    return change


@pytest.mark.parametrize("change, says", [
    (_set("record.slug", "other"), "the folder is lamp-list"),
    (_set("record.style", "no-such-style"), "names no Style Pack"),
    (_set("record.title", "TODO"), "still says TODO"),
    (lambda r, p, m: r["media"][0].pop("shows_example"), "say with `shows_example`"),
    (_set("record.media[0].ours", False), "only what we made ourselves"),
    (_set("record.people[0].invented", False), "`consent` says when"),
    (_set("record.swap[voice].cost", "free"), "`cost` is estimate"),
    (_set("record.swap[price].at[0].text", "Only 4 left"), "does not hold"),
    (_set("record.swap[address].at[0].plan", "edit.end_card.link"), "there is no `link`"),
    (_set("record.swap[photo].takes", "words"), "cannot stand at"),
    (_set("record.swap[shop].at", [{"plan": "edit.end_card.headline"}]), "`Lumen` (name) stays in the film"),
    (_set("plan.brief.payoff_beat", "Lumen shows its price."), "brief.payoff_beat"),
    (_set("plan.edit.end_card.cta", "Go to realshop.com"), "`example` does not name"),
    (_set("plan.edit.end_card.cta", "Acme® lamps"), "marks somebody's brand"),
    (_set("plan.board", "b_00000000"), "leave out `board`"),
    (lambda r, p, m: r["example"].append({"says": "lumen.com", "is": "address"}) or p["edit"]["end_card"].update(url="lumen.com"), "End an invented one in `.example`"),
    (lambda r, p, m: m.update({"media/spare.jpg": photo(80, 80)}), "does not name this file"),
    (lambda r, p, m: r["media"][0].update(sha256="0" * 64), "is not the one of the record"),
    (lambda r, p, m: r["media"].pop(3), "has no take"),
    (lambda r, p, m: p["items"].append({"id": "host", "job": "presenter", "audio_ref": "voice"}), "items[host].audio_ref names an item that is no longer made"),
    (lambda r, p, m: r["swap"].pop(4), "media/lamp.jpg (`shows_example`) stays"),
    (lambda r, p, m: m.update({"media/voice.wav": wav(120)}), "a shipped file has at most"),
])
def test_the_gate_names_what_is_wrong_with_a_folder(tmp_path, change, says):
    found = films.faults(film(tmp_path, change=change), STYLES)
    assert any(says in one for one in found), found


@pytest.mark.parametrize("text, says, there", [
    ("TERN\n& Clay", "Tern & Clay", True), ("T e r n", "tern", True), ("a pattern", "tern", False), ("Now $38.50", "$38", True), ("$380", "$38", False),
    ("Ternom", "Tern", False), ("tern\u00a0&\u00a0clay", "Tern & Clay", True), ("Fired <b>twice</b>", "fired twice", False), ("Café Été", "cafe ete", True), ("ternandclay", "Tern", False),
])
def test_a_word_of_ours_is_found_however_it_is_written(text, says, there):
    assert (swaps.said_in(text, says) is not None) is there


def test_a_language_that_declines_a_name_hides_none():
    record = {"language": "sr", "example": [{"says": "Tern", "is": "name"}, {"says": "dva dana", "is": "claim"}], "media": [], "swap": []}
    assert [one["at"] for one in swaps.left(record, {"a": "Dođi kod Terna", "b": "Sve o Ternovom sjaju", "c": "dva danas"}, {})] == [["plan: a"]]


# --- large files ----------------------------------------------------------------------------------------

def test_a_large_file_is_fetched_once_checked_and_kept(shop, tmp_path, monkeypatch):
    big = corekit.mp4(5, 720, 1280) + bytes(9_000_000)
    def far(record, plan, media):
        media.pop("media/shot.mp4")
        record["media"][3].update(url="https://files.example.org/shot.mp4", sha256=hashlib.sha256(big).hexdigest(), bytes=len(big))
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    assert films.faults(film(tmp_path / "films", change=far), STYLES) == []
    asked = []

    def serve(method, url, *, headers, **_):
        start, end = map(int, headers["Range"].removeprefix("bytes=").split("-"))
        asked.append(start)
        if len(asked) == 2:
            raise ConnectionError("the line broke")
        return 206, {}, big[start:end + 1]
    monkeypatch.setattr(network, "request", serve)
    clock = iter([0.0, 0.0, 99.0])
    monkeypatch.setattr(films.time, "monotonic", lambda: 0.0)
    monkeypatch.setattr(film_files.time, "monotonic", lambda: next(clock, 0.0))
    first = call(shop, "style", action="fork", account=shop.account, pack="lamp-list")
    assert first["coming"]["here"] < first["coming"]["bytes"] == len(big) and not files.run_ids(shop.for_account(shop.account))
    assert first["next"]["args"] == {"action": "fork", "pack": "lamp-list", "account": shop.account}
    came = bring(shop, "lamp-list")
    assert files.sha256(shop.for_account(shop.account).path("runs", came["film"]["run"], "media/shot.mp4")) == hashlib.sha256(big).hexdigest()
    before = len(asked)
    bring(shop, "lamp-list", name="Second")
    assert len(asked) == before and asked[0] == 0 and asked[1] == asked[2] == film_files.PIECE and asked == sorted(asked)


def test_a_file_that_is_not_ours_is_refused_and_not_kept(shop, tmp_path, monkeypatch):
    def far(record, plan, media):
        media.pop("media/shot.mp4")
        record["media"][3].update(url="https://files.example.org/shot.mp4", sha256="a" * 64, bytes=100)
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    film(tmp_path / "films", change=far)
    monkeypatch.setattr(network, "request", lambda *a, **k: (200, {}, bytes(100)))
    out = tools.call(shop, "style", {"action": "fork", "account": shop.account, "pack": "lamp-list"})
    assert not out["ok"] and "not the one that the film's record names" in out["errors"][0]["fix"] and not list(film_files.home().glob("*"))
    assert not files.board_ids(shop.for_account(shop.account))


# --- the command that makes a folder --------------------------------------------------------------------

def test_a_finished_run_becomes_a_folder_that_a_person_finishes(shop, lamp, tmp_path, monkeypatch):
    import starter_film
    monkeypatch.setattr(starter_film, "_small_film", lambda source, dest: shutil.copyfile(source, dest))
    mine, run = shop.for_account(shop.account), bring(shop, "lamp-list")["film"]["run"]
    state = files.run(mine, run)
    mine.write(mine.path("runs", run, "out/film.mp4"), corekit.mp4(10, 1080, 1920))
    record = {"id": "film-instagram-reel", "size": "instagram/reel", "file": "out/film.mp4", "sha256": "a" * 64, "bytes": 1, "width": 1080, "height": 1920, "duration_s": 10.0,
              "fps": 30, "engine": "e", "version": "1", "reason": "", "fallback": False, "timeline": "", "from": "b" * 64, "at": "2026-12-29T00:00:00Z"}
    files.save_run(mine, {**state, "video_outputs": [record]})
    home = tmp_path / "new" / "my-film"
    home.mkdir(parents=True)
    assert starter_film.make(mine, run, home) == []
    draft = yaml.safe_load((home / "film.yaml").read_text())
    assert {s["id"] for s in draft["swap"]} >= {"voice-words", "shot-shot", "lamp", "accent", "headline"} and "board" not in json.loads((home / "plan.json").read_text())
    assert {m.get("item") for m in draft["media"]} == {None, "voice", "words", "shot"}
    assert any("TODO" in one for one in films.faults(home, STYLES)), films.faults(home, STYLES)
    was = yaml.safe_load((lamp / "film.yaml").read_text())
    names = {m["item"]: m["file"] for m in draft["media"] if "item" in m}
    was["people"][0]["in"] = [names["shot"]]
    for one in was["media"]:
        one["file"] = names.get(one.get("item"), one["file"])
    (home / "film.yaml").write_text(yaml.safe_dump({**was, "slug": "my-film"}))
    starter_film.make(mine, run, home)
    assert films.faults(home, STYLES) == []
    monkeypatch.setattr(films, "FILE_MOST", 20_000)
    todo = starter_film.make(mine, run, home, base="https://media.example.org/films", upload=tmp_path / "up")
    assert todo and all("https://media.example.org/films/my-film/" in one for one in todo) and list((tmp_path / "up").rglob("*.*"))


# --- what an independent review found -------------------------------------------------------------------

def owned(ws, came, **more) -> dict:
    """Every answer of the made-up shop, with its own recording and clip, so that nothing is paid."""
    return {**{k: v for k, v in theirs(came).items() if k not in ("voice", "shot")}, "own-voice": "inbox/me.wav", "own-shot": "inbox/me.mp4", **more}


def refused(ws, tool: str, says: str, **args) -> dict:
    out = tools.call(ws, tool, {"account": ws.account, **args})
    assert not out["ok"], out["did"]
    assert any(says in f"{e['field']} {e['rule']} {e['fix']}" for e in out["errors"]), out["errors"]
    return out


def test_our_own_file_is_no_file_of_the_persons(shop, lamp):
    came = bring(shop, "lamp-list")
    mine, run = shop.for_account(shop.account), came["film"]["run"]
    mine.write(mine.path("media/hero.jpg"), mine.path("runs", run, "media/lamp.jpg").read_bytes())
    for path in (f"runs/{run}/media/lamp.jpg", "media/hero.jpg"):
        out = swap(shop, run, owned(shop, came, photo=path))
        assert not out["ok"] and any("our own `media/lamp.jpg`" in e["rule"] for e in out["errors"]), out["errors"]


def test_our_film_itself_stays_as_it_came(shop, lamp):
    came = bring(shop, "lamp-list")
    mine, run = shop.for_account(shop.account), came["film"]["run"]
    plan = files.plan(mine, run)
    assert call(shop, "plan", action="check", account=shop.account, run=run, plan=plan)["ok"]
    changed = copy.deepcopy(plan)
    changed["edit"]["end_card"]["headline"] = "Harbor Loaf"
    refused(shop, "plan", "`action: variants`", action="check", run=run, plan=changed)
    assert files.plan(mine, run) == plan
    page = mine.path("runs", run, "scenes/sign.html")
    page.write_text(page.read_text().replace("$40", "$6"))
    refused(shop, "render", "`action: variants`", action="build", run=run)


@pytest.mark.parametrize("beat, says", [
    ({"scene": "runs/{film}/scenes/sign.html", "media": ["media/photo-own.jpg"]}, "Lumen"), ({"scene": "scenes/v2/sign.html", "media": []}, "Lumen"),
    ({"scene": "sign2.html", "media": []}, "Lumen"), ({"media": ["runs/{film}/media/lamp.jpg"]}, "media/lamp.jpg"), ({"media": ["inbox/copy.jpg"]}, "media/lamp.jpg"),
])
def test_our_example_is_found_under_every_name_that_the_plan_gives_it(shop, lamp, beat, says):
    came = bring(shop, "lamp-list")
    mine, ours = shop.for_account(shop.account), came["film"]["run"]
    made = swap(shop, ours, owned(shop, came), dry_run=False)["run"]
    old = mine.path("runs", ours, "scenes/sign.html").read_text()
    mine.write(mine.path("runs", made, "scenes/v2/sign.html"), old)
    mine.write(mine.path("sign2.html"), old)
    mine.write(mine.path("inbox/copy.jpg"), mine.path("runs", ours, "media/lamp.jpg").read_bytes())
    plan = files.plan(mine, made)
    plan["edit"]["beats"][0].update(json.loads(json.dumps(beat).replace("{film}", ours)))
    refused(shop, "plan", says, action="check", run=made, plan=plan)


@pytest.mark.parametrize("page, there", [
    ("<p>By Tern and Clay</p>", True), ("<p>@ternandclay</p>", True), ("<p>ternandclay.com</p>", True), ('<img alt="Tern &amp; Clay">', True),
    ('<p data-shop="Tern &amp; Clay"></p>', True), ("<script>el.innerHTML = 'From <b>Tern</b> &amp; Clay'</script>", True), ("<p>From</p><p>Tern &amp; Clay</p>", True),
    ("<p>T</p><p>e</p>rn &amp; Clay", True), ("<p>Eastern and clayey</p>", False), ("<p>A tern on clay</p>", False),
])
def test_a_page_hides_no_form_of_our_name(page, there):
    record = {"language": "en", "example": [{"says": "Tern & Clay", "is": "name"}, {"says": "ternandclay.example", "is": "address"}], "media": [], "swap": []}
    assert bool(swaps.left(record, {"a": "scenes/x.html"}, {"scenes/x.html": page})) is there


def test_a_transcript_is_read_as_json():
    record = {"language": "en", "example": [{"says": "Tern & Clay", "is": "name"}, {"says": "Café Été", "is": "name"}], "media": [], "swap": []}
    said = json.dumps({"words": [{"start": 0, "word": "Caf\u00e9"}, {"start": 1, "word": "\u00c9t\u00e9"}]})
    assert [one["says"] for one in swaps.left(record, {}, {"media/words.json": said})] == ["Café Été"]


def test_a_swap_that_finds_no_line_is_never_dropped_in_silence(shop, lamp):
    came = bring(shop, "lamp-list")
    mine, run = shop.for_account(shop.account), came["film"]["run"]
    page = mine.path("runs", run, "scenes/sign.html")
    page.write_text(page.read_text().replace("Only 3 left, at $40", "Just 3 left for $40"))
    refused(shop, "plan", "scenes/sign.html", action="variants", run=run, plan={"dry_run": True, "variants": [{"label": "mine", "swap": owned(shop, came)}]})


def test_a_value_is_not_changed_again_by_the_next_swap():
    record = {"swap": [{"id": "a", "takes": "words", "at": [{"plan": "say", "part": "One lamp"}]}, {"id": "b", "takes": "words", "at": [{"plan": "say", "part": "Two years"}]}]}
    plan, _, _ = swaps.swapped(record, {"say": "One lamp. Two years.", "items": []}, {}, {"a": "Two years", "b": "Five days"})
    assert plan["say"] == "Two years. Five days."


def test_a_second_brand_does_not_recolour_the_first_ones_film(shop, lamp):
    came = bring(shop, "lamp-list")
    mine, run = shop.for_account(shop.account), came["film"]["run"]
    look = files.look_file(mine, came["board"]["id"])
    assert swap(shop, run, owned(shop, came, accent="#0b5c8a"), dry_run=False)["ok"]
    before, made = look.read_text(), files.run_ids(mine)
    for dry_run in (True, False):
        out = swap(shop, run, owned(shop, came, accent="#aa3311"), dry_run=dry_run)
        assert not out["ok"] and made[0] in str(out["errors"]) or made[1] in str(out["errors"])
        assert "another `name`" in out["errors"][0]["fix"]
    assert look.read_text() == before and files.run_ids(mine) == made
    assert swap(shop, run, owned(shop, came, accent="#0b5c8a", shop="Harbor Two"), dry_run=False)["ok"]


def test_a_film_that_fails_its_last_check_changes_no_colour_and_leaves_no_folder(shop, lamp, monkeypatch):
    came = bring(shop, "lamp-list")
    mine, run = shop.for_account(shop.account), came["film"]["run"]
    look, check = files.look_file(mine, came["board"]["id"]), films.plans.check
    before = look.read_text(), sorted(p.name for p in mine.path("runs").iterdir())
    monkeypatch.setattr(films.plans, "check", lambda ws, plan, **more: {**check(ws, plan, **more), **({"errors": [{"class": "x", "field": "f", "rule": "r", "got": 1, "fix": "f"}]} if more.get("run_id") else {})})
    out = tools.call(shop, "plan", {"action": "variants", "account": shop.account, "run": run, "plan": {"variants": [{"label": "mine", "swap": owned(shop, came)}]}})
    assert not out["ok"] and (look.read_text(), sorted(p.name for p in mine.path("runs").iterdir())) == before


def test_a_start_that_fails_leaves_nothing_behind(shop, lamp, monkeypatch):
    mine = shop.for_account(shop.account)
    monkeypatch.setattr(films, "_take", lambda *a: 1 / 0)
    tools.call(shop, "style", {"action": "fork", "account": shop.account, "pack": "lamp-list"})
    assert not files.board_ids(mine) and not [p for folder in ("runs", "boards") if mine.path(folder).is_dir() for p in mine.path(folder).iterdir()]
    assert not call(shop, "account", action="list")["accounts"][0].get("default_board")


# --- a take of ours under other words -------------------------------------------------------------------

def test_our_voice_never_stands_in_for_the_persons_words(shop, lamp, tmp_path):
    came = bring(shop, "lamp-list")
    mine, run = shop.for_account(shop.account), came["film"]["run"]
    plan = files.plan(mine, run)
    plan["items"][0]["text"] = "Our bread is six dollars."
    plan["items"][1]["says"] = "Our bread is six dollars."
    plan["reuse_from"] = {"run": run, "items": ["voice", "words", "shot"]}
    out = refused(shop, "plan", "`voice`", action="check", plan=plan, dry_run=True)
    assert any(e["class"] == "reuse" and "our own film" in e["rule"] and "`text`" in e["rule"] for e in out["errors"])
    plan["reuse_from"]["items"] = ["words", "shot"]     # the new voice is made, and our transcript would caption it
    plan["items"][1].pop("says")
    out = refused(shop, "plan", "`words`", action="check", plan=plan, dry_run=True)
    assert any(e["class"] == "reuse" and "`voice`" in e["rule"] for e in out["errors"])


def test_another_take_of_ones_own_is_said_and_not_refused(shop, lamp):
    """The same for a Run that has nothing to do with a film: it is told, and it stays the person's choice."""
    mine = shop.for_account(shop.account)
    board = call(shop, "style", action="fork", account=shop.account, pack="product-commercial")["board"]["id"]
    item = {"id": "vo", "job": "voice", "text": "Fresh at five."}
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"], "items": [item]}
    run = call(shop, "plan", action="check", account=shop.account, plan=plan)["run"]["id"]
    mine.write(mine.path("runs", run, "raw/vo-r1-a.wav"), wav(2))
    made = {"id": "vo-r1-a", "item": "vo", "job": "voice", "source": "generated", "file": "raw/vo-r1-a.wav", "sha256": files.sha256(mine.path("runs", run, "raw/vo-r1-a.wav")),
            "bytes": 1, "width": None, "height": None, "seconds": 2.0, "model": "m", "usd": 0.1, "record": "jobs/j_1.json",
            "from": {"item": files.digest(item), "style": "s", "assets": {}, "rows": []}, "at": "2026-12-29T00:00:00Z"}
    files.save_manifest(mine, run, {"version": 1, "rows": [made]})

    def warned(**changes) -> list:
        new = {**plan, "items": [{**item, "reuse_from": {"run": run}, **changes}]}
        out = call(shop, "plan", action="check", account=shop.account, plan=new, dry_run=True)
        return [w for w in out["warnings"] if isinstance(w, dict) and w["code"] == "reuse_of_another_take"]
    assert warned() == []
    assert "`text`" in warned(text="Fresh at six.")[0]["message"]


def test_lines_of_ours_that_nobody_answered_are_listed(shop, lamp):
    came = bring(shop, "lamp-list")
    whole = {k: v for k, v in owned(shop, came).items() if k != "claims"}
    out = swap(shop, came["film"]["run"], {**whole, "own-voice": "inbox/me.wav"})
    assert not out["ok"]     # "nine years" is a claim of ours
    out = swap(shop, came["film"]["run"], theirs(came, voice="Bread is six."))
    assert not any("still ours" in str(w) for w in out["warnings"])


def test_a_spoken_line_without_a_word_of_the_example_is_still_named(shop, tmp_path, monkeypatch):
    def two_lines(record, plan, media):
        text = SAYS + " Come and see it."
        plan["items"][0]["text"] = text
        plan["items"][1].pop("says")
        record["swap"][0]["at"] = [{"plan": "items[voice].text", "part": SAYS}]
        record["swap"].insert(1, {"id": "bye", "what": "The last spoken line.", "ask": "How does the voice end?", "takes": "words", "most": 40, "cost": "estimate",
                                  "at": [{"plan": "items[voice].text", "part": "Come and see it."}]})
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    assert films.faults(film(tmp_path / "films", change=two_lines), STYLES) == []
    came = bring(shop, "lamp-list")
    out = swap(shop, came["film"]["run"], {k: v for k, v in theirs(came).items() if k != "bye"})
    said = next(w for w in out["warnings"] if "still ours" in str(w))
    assert out["ok"] and "`bye`" in said and "Come and see it." in said and "spoken" in said
    assert not any("still ours" in str(w) for w in swap(shop, came["film"]["run"], theirs(came))["warnings"])


def test_the_gate_and_the_command_keep_a_take_out_of_the_plan_by_its_file(tmp_path, shop, lamp, monkeypatch):
    def by_file(record, plan, media):
        media["media/again.wav"] = media["media/voice.wav"]
        record["media"].append({"file": "media/again.wav", "what": "The voice.", "made_by": "Generated", "ours": True})
        plan["edit"]["audio"] = {"voice_file": "media/again.wav"}
    found = films.faults(film(tmp_path / "gate", change=by_file), STYLES)
    assert any("is the take of `voice`" in one for one in found), found

    import starter_film
    monkeypatch.setattr(starter_film, "_small_film", lambda source, dest: shutil.copyfile(source, dest))
    mine, run = shop.for_account(shop.account), bring(shop, "lamp-list")["film"]["run"]
    state, plan = files.run(mine, run), files.plan(mine, run)
    mine.write(mine.path("runs", run, "out/film.mp4"), corekit.mp4(10, 1080, 1920))
    record = {"id": "film-instagram-reel", "size": "instagram/reel", "file": "out/film.mp4", "sha256": "a" * 64, "bytes": 1, "width": 1080, "height": 1920, "duration_s": 10.0,
              "fps": 30, "engine": "e", "version": "1", "reason": "", "fallback": False, "timeline": "", "from": "b" * 64, "at": "2026-12-29T00:00:00Z"}
    files.save_run(mine, {**state, "video_outputs": [record]})
    plan["edit"]["audio"] = {"voice_file": "media/voice.wav", "speech_file": "media/words.json"}
    plan["edit"]["visuals"] = [{"source": "media/shot.mp4", "start": 0, "end": 5}]
    files.save_plan(mine, run, plan)
    (tmp_path / "new" / "my-film").mkdir(parents=True)
    starter_film.make(mine, run, tmp_path / "new" / "my-film")
    edit = json.loads((tmp_path / "new" / "my-film" / "plan.json").read_text())["edit"]
    assert edit["audio"] == {} and edit["visuals"][0]["source"] == "shot"


# --- large files, once more -----------------------------------------------------------------------------

BIG = bytes(range(256)) * 12_000
FAR = "https://files.example.org/a/shot.mp4"
SUM = hashlib.sha256(BIG).hexdigest()


@pytest.fixture
def line(tmp_path, monkeypatch):
    """A computer without earlier films, and a server that gives pieces of one file."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home"))
    asked = []

    def serve(method, url, *, headers, follow_redirects=True, **more):
        asked.append({"url": url, "follow": follow_redirects, **more})
        start, end = map(int, headers["Range"].removeprefix("bytes=").split("-"))
        return 206, {}, BIG[start:end + 1]
    monkeypatch.setattr(network, "request", serve)
    return asked


def get(until: float = 1e12, url: str = FAR):
    return film_files.fetch(url, len(BIG), SUM, "media/shot.mp4", until)


def test_a_kept_file_that_was_damaged_is_fetched_again(line):
    path = get()
    before = len(line)
    assert get() == path and len(line) == before
    path.write_bytes(b"broken")
    assert get().read_bytes() == BIG and len(line) > before


def test_two_calls_at_once_both_get_the_file(line, monkeypatch):
    serve = network.request

    def other_call_ends_first(method, url, **more):
        monkeypatch.setattr(network, "request", serve)
        assert get().read_bytes() == BIG
        return serve(method, url, **more)
    monkeypatch.setattr(network, "request", other_call_ends_first)
    path = get()
    assert (path or get()).read_bytes() == BIG


@pytest.mark.parametrize("url", ["http://files.example.org/shot.mp4", "https://localhost/shot.mp4", "https://10.0.0.8/shot.mp4", "https://169.254.169.254/latest"])
def test_a_film_is_fetched_from_public_addresses_only(line, monkeypatch, url):
    with pytest.raises(network.UnsafeURL):
        get(url=url)
    assert not line
    serve = network.request
    monkeypatch.setattr(network, "request", lambda method, at, **more: (302, {"Location": url}, b"") if at == FAR else serve(method, at, **more))
    with pytest.raises((network.UnsafeURL, film_files.NotHere)):
        get()
    assert not line


def test_an_address_that_moved_is_followed_and_asked_without_blind_redirects(line, monkeypatch):
    serve = network.request
    monkeypatch.setattr(network, "request", lambda method, at, **more: (302, {"Location": "../b/shot.mp4"}, b"") if at == FAR else serve(method, at, **more))
    assert get().read_bytes() == BIG
    assert {one["url"] for one in line} == {"https://files.example.org/b/shot.mp4"} and not any(one["follow"] for one in line)


def test_no_piece_outlasts_the_time_of_the_call(line, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(film_files.time, "monotonic", lambda: clock[0])
    serve, limits = network.request, []

    def slow(method, url, *, within, headers, **more):
        limits.append((clock[0], within, headers["Range"]))
        clock[0] += within
        if len(limits) < 3:
            raise TimeoutError("the server did not finish its answer in time")
        return serve(method, url, headers=headers, **more)
    monkeypatch.setattr(network, "request", slow)
    assert get(until=118.0) is None
    assert all(at + within <= 118.0 + 1.0 for at, within, _ in limits)
    sizes = [int(asked.split("-")[1]) - int(asked.removeprefix("bytes=").split("-")[0]) + 1 for *_, asked in limits]
    assert sizes[1] < sizes[0] and film_files.missing(len(BIG), SUM, "media/shot.mp4") < len(BIG)


def test_a_damaged_file_of_the_package_is_refused(shop, lamp):
    (lamp / "media" / "lamp.jpg").write_bytes(photo(400, 400))
    out = refused(shop, "style", "is damaged", action="fork", pack="lamp-list")
    assert "media/lamp.jpg" in str(out["errors"]) and not files.board_ids(shop.for_account(shop.account))


# --- a spoken line that a picture waits for --------------------------------------------------------------

@pytest.mark.parametrize("ours, new, written", [
    ("it @{click!} clicks on", "One tin is enough", "@{click!} One tin is enough"), ("@{bike}A bike.@{/bike}", "A chair.", "@{bike}A chair.@{/bike}"),
    ("it @{click!} clicks on", "One @{click!} tin", "One @{click!} tin"), ("It clicks on", "One tin", "One tin"),
])
def test_a_new_line_keeps_the_mark_that_a_picture_waits_for(ours, new, written):
    record = {"swap": [{"id": "say", "takes": "words", "at": [{"plan": "say", "part": ours}, {"scene": "scenes/a.html", "text": "shown"}]}]}
    plan, texts, _ = swaps.swapped(record, {"say": f"First. {ours} Last.", "items": []}, {"scenes/a.html": "<p>shown</p>"}, {"say": new})
    assert plan["say"] == f"First. {written} Last." and "@{" not in texts["scenes/a.html"]


def test_a_text_with_several_marks_says_which_ones_the_new_text_needs(shop, tmp_path, monkeypatch):
    marked = "@{one}Lumen lamps cost forty dollars.@{/one} @{two}They last nine years.@{/two}"

    def two_marks(record, plan, media):
        plan["items"][0]["text"] = marked
        plan["items"][1].pop("says")
        record["swap"][0]["at"] = [{"plan": "items[voice].text"}]
        plan["edit"]["beats"][0].update(during_selection="one")
        plan["edit"]["beats"][1].update(during_selection="two")
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    assert films.faults(film(tmp_path / "films", change=two_marks), STYLES) == []
    came = bring(shop, "lamp-list")
    out = swap(shop, came["film"]["run"], theirs(came, voice="Bread is six. It keeps a week."))
    assert not out["ok"] and "`@{one}`" in out["errors"][0]["fix"] and "`@{/two}`" in out["errors"][0]["fix"] and len(out["errors"]) == 1, out["errors"]
    assert swap(shop, came["film"]["run"], theirs(came, voice="@{one}Bread is six.@{/one} @{two}It keeps a week.@{/two}"))["ok"]


@pytest.mark.parametrize("spot", [{"scene": "scenes/a.html", "text": "Only 3 left"}, {"plan": "say", "part": "Only 3 left"}])
def test_a_line_that_is_gone_is_a_fault_and_no_swap_that_did_nothing(spot):
    with pytest.raises(swaps.NoPlace, match="does not hold `Only 3 left` any more"):
        swaps.swapped({"swap": [{"id": "stock", "takes": "words", "at": [spot]}]}, {"say": "Just 3 left", "items": []}, {"scenes/a.html": "<p>Just 3 left</p>"}, {"stock": "Six"})


def test_a_take_of_ours_stays_ours_through_every_run_it_goes(shop, lamp):
    run = bring(shop, "lamp-list")["film"]["run"]
    mine = shop.for_account(shop.account)
    plan = files.plan(mine, run)
    second = call(shop, "plan", action="check", account=shop.account, plan=plan)["run"]["id"]     # a copy that only warns: it says nothing new yet
    assert all(row["record"].startswith("film:lamp-list@") for row in files.manifest(mine, second)["rows"])
    plan["items"][0]["text"] = "Our bread is six dollars."
    plan["reuse_from"]["run"] = second
    refused(shop, "plan", "our own film's", action="check", plan=plan)
