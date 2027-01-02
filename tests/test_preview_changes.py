"""The form of the preview: what a person changes themselves, checked as an agent's call is, taken back when the film
cannot be made, and never lost in silence. No port is opened and nothing is paid: the server is a fake one."""
from __future__ import annotations

import copy
import json
import re
import shutil

import pytest
import yaml

from adapters import preview_server
from core import changes, colour_words, films, files, jobs, plans, preview, preview_page, render_ops, runs, sync, timeline, tools, work
from tests import corekit
from tests.test_film_shots import far, one_photo  # noqa: F401
from tests.test_preview import FILM_SECRET, PORT, SECRET, browser, desk, engine, get, listen, talk  # noqa: F401
from tests.test_starter_films import bring, call, cutout, film, lamp, photo, shop, swap, theirs, wav  # noqa: F401

PAGE = "scenes/sign.html"


@pytest.fixture
def unpaid(monkeypatch):
    """Nothing on the page may ask for a price or start a job."""
    def never(*_, **__):
        raise AssertionError("the page asked for a paid job")
    for name in ("start", "send", "submit", "approve"):
        if hasattr(jobs, name):
            monkeypatch.setattr(jobs, name, never)


class Shop:
    """The film of a made-up shop, made from the film of the lamp, and its preview without a process."""

    def __init__(self, top, run: str, monkeypatch, came: dict | None = None):
        self.top, self.run, self.came = top, run, came
        self.ws = top.for_account(top.account)
        self.fails: list = []
        self.seen = {"said": set(), "scenes": [], "mix": {}}
        self.made_of: list[str] = []

        def make(ws, run_id, folder):
            """The film without its engine: the checks that `_make` does first, and then nothing to look at."""
            if self.fails:
                raise self.fails.pop(0)
            checked = preview.plans.check(ws, files.plan(ws, run_id))
            if checked["errors"]:
                raise preview.Refused(*checked["errors"])
            folder.mkdir(parents=True, exist_ok=True)
            self.made_of.append(files.digest(files.plan(ws, run_id)))
            longer = files.plan(ws, run_id)["edit"].get("longer") or {}
            for one in self.seen["scenes"]:
                by = longer.get(one["id"], 0.0)
                one.update(longer=by, end=one["end"] + by - one["longer"])
            return {"of": preview.stamp(ws, run_id, files.plan(ws, run_id)), "title": "Film", "files": {}, "sounds": {}, "warnings": [], "folder": folder, "seen": self.seen,
                    "films": [{"id": "tall", "width": 1080, "height": 1920, "fps": 30, "duration_s": 10.0, "cuts": [], "sound": "", "dark": 0, "page": "x/index.html"}]}

        monkeypatch.setattr(preview, "_make", make)
        self.desk = preview._Desk(self.ws, run, "one", "secret")

    def say(self, **wish):
        return self.desk.change({"made": self.desk.made["folder"].name, **wish})

    def fill(self, **values):
        return self.say(do="fill", values=values)

    def form(self) -> dict:
        return changes.form(self.ws, self.run, self.desk.made["seen"])

    def field(self, name: str) -> dict:
        return next(one for one in self.form()["fields"] if one["id"] == name)

    @property
    def plan(self) -> dict:
        return files.plan(self.ws, self.run)

    def scene(self, name: str = PAGE) -> str:
        return self.ws.path("runs", self.run, name).read_text()

    def scenes(self) -> dict:
        return {path.name: path.read_text() for path in self.ws.path("runs", self.run, "scenes").glob("*")}

    def look(self) -> dict:
        return json.loads(files.look_file(self.ws, self.plan["board"]).read_text())

    def all(self) -> dict:
        """Everything that makes the film."""
        return {"plan": self.plan, "scenes": self.scenes(), "look": self.look(), "given": (files.run(self.ws, self.run).get("film") or {}).get("given")}

    def upload(self, blob: bytes, field: str = "photo") -> str:
        status, told = self.desk.take(blob, field)
        assert status == 200, told
        return told["file"]


@pytest.fixture
def mine(shop, lamp, monkeypatch, unpaid):   # noqa: F811
    came = bring(shop, "lamp-list")
    whole = theirs(came)
    whole.pop("voice"), whole.pop("shot")
    made = swap(shop, came["film"]["run"], {**whole, "own-voice": "inbox/me.wav", "own-shot": "inbox/me.mp4"}, dry_run=False)
    assert made["ok"], made["errors"]
    return Shop(shop, made["run"], monkeypatch, came)


# --- the fields of a film that was made from a Starter Film --------------------------------------------

def test_the_free_swaps_are_fields_and_the_others_a_line_for_the_agent(mine):
    form = mine.form()
    by = {one["id"]: one for one in form["fields"]}
    assert set(by) == {"photo", "shop", "price", "stock", "claims", "address", "accent"}
    asks = {one["id"]: one["ask"] for one in films.load("lamp-list")["record"]["swap"]}
    assert all(one["ask"] == asks[name] for name, one in by.items())
    assert (by["shop"]["now"], by["shop"]["most"]) == ("Harbor F", 24) and by["claims"]["now"] == ["Baked at five"] and by["claims"]["most_lines"] == 3
    assert by["stock"]["now"] == 2 and by["accent"]["now"] == "#0b5c8a" and by["photo"]["picture"].startswith("data:image/jpeg;base64,")
    assert "focus" not in by["photo"]     # the scene of this film does not read where the product is
    assert not any(key.startswith("_") for one in form["fields"] for key in one) and not form["ours"] and form["back"] == 0


def test_what_has_a_price_is_never_a_field_and_keeps_nobody_from_the_rest(shop, lamp, monkeypatch):   # noqa: F811
    came = bring(shop, "lamp-list")
    made = Shop(shop, came["film"]["run"], monkeypatch)
    form = made.form()     # our example speaks with a voice that costs
    assert form["ours"] and {one["id"] for one in form["fields"]} == {"photo", "shop", "price", "stock", "claims", "address", "accent"}
    assert [(one["what"], one["price"], one.get("ours")) for one in form["asks"]] == [("What the voice says.", True, True), ("What the shot shows.", True, True)]
    assert made.fill(voice="Say this")[0] == 422 and len(files.run_ids(made.ws)) == 1


def test_words_a_number_lines_and_a_colour_go_to_all_their_places_and_back(mine):
    before = mine.all()
    status, told = mine.fill(shop="O'Neil & <b>Sons</b>", stock=7, claims=["Rye", "Wheat"], accent="#8A2C0B", address="")
    assert status == 200, told
    plan, page = mine.plan, mine.scene()
    assert plan["edit"]["end_card"]["headline"] == "O'Neil & <b>Sons</b>" and "url" not in plan["edit"]["end_card"]
    assert [one["text"] for one in plan["edit"]["beats"][1]["widget_vars"]["words"]] == ["Rye", "Wheat"]
    assert "<b>Sons" not in page and "&lt;b&gt;Sons" in page and "Only 7 left" in page and '"left": 7' in page
    assert mine.look()["accent"] == "#8a2c0b" and mine.field("address")["now"] == "" and mine.form()["back"] == 1
    assert files.run(mine.ws, mine.run)["film"]["given"]["address"] is False
    shown = runs.view(mine.ws, mine.run)
    assert not shown["errors"] and not [one for one in shown["stale"] if one["what"] in ("plan", "estimate")]
    assert mine.say(do="back")[0] == 200 and mine.all() == before
    assert mine.say(do="back") == (422, {"why": "There is nothing to go back to.", "faults": {}})


def test_a_person_can_go_back_more_than_five_steps(mine):
    stood = [mine.all()]
    for n in range(7):
        assert mine.fill(shop=f"Shop {n}", **({"accent": f"#8a2c0{n}"} if n % 2 else {}))[0] == 200
        stood.append(mine.all())
    for was in reversed(stood[:-1]):
        assert mine.say(do="back")[0] == 200 and mine.all() == was


@pytest.mark.parametrize("name, value, says", [
    ("shop", "x" * 25, "At most 24 characters fit here, and this has 25."), ("shop", " ", "Write something here."), ("shop", {"a": 1}, "Write something here."),
    ("claims", ["a"] * 4, "At most 3 lines fit here."), ("claims", [], "Write something here."), ("stock", "many", "Write a number up to 99."), ("stock", 100, "Write a number up to 99."),
    ("accent", "warm blood", "This colour is not known here"), ("accent", 7, "This colour is not known here"), ("photo", "inbox/bread.jpg", "Choose a file."), ("photo", {"file": "inbox/me.mp4"}, "Choose your own photo first."),
    ("photo", {"file": "../../secret.jpg"}, "Choose your own photo first."), ("photo", {"file": "inbox/from-the-preview-0000000000000000.jpg"}, "in the Account folder"),
])
def test_a_fault_stands_at_its_field_in_words_for_a_person(mine, name, value, says):
    before = mine.all()
    status, told = mine.fill(**{name: value, "price": "$5"} if name != "price" else {name: value})
    assert status == 422 and says in told["faults"][name] and list(told["faults"]) == [name] and "`" not in told["faults"][name]
    assert mine.all() == before and mine.form()["back"] == 0     # one wrong answer, and nothing of the others is written


def test_colours_that_cannot_be_read_are_refused_by_the_rule_of_the_board(shop, monkeypatch, unpaid):   # noqa: F811
    came = bring(shop, "one-photo-three-facts")
    made = swap(shop, came["film"]["run"], theirs(came), dry_run=False)
    assert made["ok"], made["errors"]
    mine = Shop(shop, made["run"], monkeypatch)   # noqa: F811
    assert mine.fill(ink="#f0f0f0") == (422, {"why": "Nothing was changed yet. Look at the lines in red.", "faults": {"ink": changes._DIM}})
    assert mine.fill(accent="#eef2f4")[1]["says"] == changes._FAINT     # it can be read, and the person hears that it is faint
    assert mine.fill(accent="#eef2f4") == (422, {"why": "Nothing is different yet. Change something first.", "faults": {}})


def test_colours_of_a_board_with_another_film_on_it_are_no_field(mine, shop):   # noqa: F811
    whole = theirs(mine.came)
    whole.pop("voice"), whole.pop("shot"), whole.pop("accent")
    other = swap(shop, mine.came["film"]["run"], {**whole, "own-voice": "inbox/me.wav", "own-shot": "inbox/me.mp4"}, dry_run=False)
    assert other["ok"], other["errors"]
    form = mine.form()
    assert "accent" not in {one["id"] for one in form["fields"]} and [one for one in form["asks"] if one.get("shared")] == [{"what": "The colour.", "price": False, "shared": True}]
    assert mine.fill(accent="#8a2c0b")[0] == 422 and mine.look()["accent"] == "#0b5c8a"


def test_a_colour_that_an_agent_changed_on_the_board_can_be_put_back(mine, shop):   # noqa: F811
    call(shop, "style", action="patch", account=shop.account, board=mine.plan["board"], look_patch={"accent": "#225522"}, approve_style=True, reason="greener")
    mine.desk.page(None)
    assert mine.field("accent")["now"] == "#225522" and mine.fill(accent="#0b5c8a")[0] == 200 and mine.look()["accent"] == "#0b5c8a"


# --- a photo --------------------------------------------------------------------------------------------

@pytest.fixture
def facts(shop, monkeypatch, unpaid):   # noqa: F811
    came = bring(shop, "one-photo-three-facts")
    made = swap(shop, came["film"]["run"], theirs(came), dry_run=False)
    assert made["ok"], made["errors"]
    return Shop(shop, made["run"], monkeypatch, came)


def test_a_photo_and_where_the_product_is_in_it(facts):
    before, wide = facts.all(), photo(2400, 1800, (10, 20, 200))
    status, told = facts.desk.take(wide, "photo")
    assert status == 200 and told["cut"] and told["picture"].startswith("data:image/jpeg") and re.fullmatch(r"inbox/from-the-preview-[0-9a-f]{16}\.jpg", told["file"])
    assert facts.all() == before     # a file that was chosen is in the inbox, and the film is as it was
    assert facts.fill(photo={"file": told["file"], "focus": [0.8, 0.4]})[0] == 200
    name = files.run(facts.ws, facts.run)["film"]["given"]["photo"]["name"]
    assert re.fullmatch(r"media/photo-own-[0-9a-f]{8}\.jpg", name) and facts.ws.path("runs", facts.run, name).read_bytes() == wide
    assert f'src="{name}" style="--focus-x:100%;--focus-y:50%;--at-x:68.4%;--at-y:40%"' in facts.scene("scenes/look-open.html") and all(beat["media"] == [name] for beat in facts.plan["edit"]["beats"])
    assert facts.field("photo")["focus"] == [0.8, 0.4]
    facts.ws.path(told["file"]).write_bytes(photo())     # another file under that name: the film keeps the one that it shows
    assert facts.fill(photo={"focus": [0.1, 0.4]})[0] == 200
    given = files.run(facts.ws, facts.run)["film"]["given"]["photo"]
    assert given["name"] == name and given["focus"] == [0.1, 0.4] and facts.ws.path(given["path"]).read_bytes() == wide
    assert facts.say(do="back")[0] == 200 and facts.say(do="back")[0] == 200
    after = facts.all()
    assert after == before and not any("--focus-x:" in text for text in after["scenes"].values())


def test_a_logo_can_be_a_drawing_and_can_be_left_out(shop, monkeypatch, unpaid, tmp_path):   # noqa: F811
    home = shutil.copytree(films.folder() / "one-photo-three-facts", tmp_path / "films" / "one-photo-three-facts")
    (home / "media/logo.svg").write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 30 10"><path d="M0 0h30v10H0z"/></svg>')
    record, plan = yaml.safe_load((home / "film.yaml").read_text()), json.loads((home / "plan.json").read_text())
    record["media"].append({"file": "media/logo.svg", "what": "The logo.", "made_by": "Drawn by code", "ours": True, "shows_example": True, "sha256": files.sha256(home / "media/logo.svg"),
                            "bytes": (home / "media/logo.svg").stat().st_size})
    record["swap"].append({"id": "logo", "what": "The logo.", "ask": "Where is the logo?", "takes": "logo", "optional": True, "cost": "free", "at": [{"media": "media/logo.svg"}]})
    plan["edit"]["end_card"] = {"mode": "sheet", "headline": "Open", "logo_file": "media/logo.svg", "duration_s": 2}
    (home / "film.yaml").write_text(yaml.safe_dump(record, sort_keys=False)), (home / "plan.json").write_text(json.dumps(plan))
    monkeypatch.setattr(films, "folder", lambda root=None: tmp_path / "films")
    came = bring(shop, "one-photo-three-facts")
    made = swap(shop, came["film"]["run"], theirs(came), dry_run=False)
    assert made["ok"], made["errors"]
    facts = Shop(shop, made["run"], monkeypatch, came)
    drawing = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 10"><path d="M0 0h40v10H0z"/></svg>'
    assert facts.desk.take(drawing, "photo")[0] == 422     # a photo is no drawing
    status, told = facts.desk.take(drawing, "logo")
    assert status == 200 and told["file"].endswith(".svg") and told["picture"].startswith("data:image/svg+xml;base64,")
    assert facts.fill(logo={"file": told["file"]})[0] == 200 and facts.plan["edit"]["end_card"]["logo_file"].endswith(".svg")
    assert facts.fill(logo={"out": True})[0] == 200 and "logo_file" not in facts.plan["edit"]["end_card"] and facts.field("logo")["now"] == {"out": True}
    assert facts.fill(photo={"out": True})[1]["faults"]["photo"] == "Choose your own photo first."     # nobody may leave out the photo


@pytest.mark.parametrize("blob, says", [
    (b"", "no photo"), (b"<html>", "no photo"), (photo()[:-400], "no photo"), (b"\x89PNG\r\n\x1a\n" + b"x" * 50, "no photo"), (corekit.mp4(1), "no photo"),
    (b"<svg xmlns='http://www.w3.org/2000/svg'></svg>", "no photo"),
])
def test_a_file_is_judged_by_its_bytes_and_a_wrong_one_is_not_kept(facts, blob, says):
    there = set(facts.ws.path("inbox").iterdir())
    status, told = facts.desk.take(blob, "photo")
    assert status == 422 and says in told["why"] and set(facts.ws.path("inbox").iterdir()) == there


def test_our_own_example_photo_and_one_with_too_many_pixels_are_not_taken(facts, monkeypatch):
    there = set(facts.ws.path("inbox").iterdir())
    ours = facts.ws.path("runs", facts.came["film"]["run"], "media/cup.jpg").read_bytes()
    assert facts.desk.take(ours, "photo") == (422, {"why": "This is the picture of our example. Choose one of your own."})
    monkeypatch.setattr(changes, "MOST_PIXELS", 1000)
    assert "more pixels" in facts.desk.take(photo(), "photo")[1]["why"] and set(facts.ws.path("inbox").iterdir()) == there
    for name in ("headline", "accent", "music", "", "../photo"):
        assert facts.desk.take(photo(), name)[0] == 404


# --- our example becomes the person's own ------------------------------------------------------------------

def test_our_example_becomes_a_film_of_their_own_and_stays_as_it_came(shop, monkeypatch, unpaid):   # noqa: F811
    came = bring(shop, "one-photo-three-facts")
    ours = Shop(shop, came["film"]["run"], monkeypatch, came)
    form, before = ours.form(), ours.plan
    assert form["ours"] and form["left"] == 10 and all(one["ours"] for one in form["fields"] if one["takes"] != "colour")
    status, told = ours.fill(headline="This rye takes three days.", ink="#f4f7f8")
    assert status == 422 and told["faults"] == {"ink": changes._DIM} and len(files.run_ids(ours.ws)) == 1
    opened = []
    monkeypatch.setattr(preview, "_opened", lambda ws, run: opened.append(run) or "http://127.0.0.1:1/x/")
    whole = {"headline": "This rye takes three days.", "fact-1": "Rye", "fact-2": "Water", "fact-3": "Salt", "product": "The Rye", "price": "$11", "offer": "Warm at seven", "shop": "Harbor Loaf", "address": "harborloaf.example",
             "photo": {"file": ours.upload(photo(2400, 1800)), "focus": [0.7, 0.5]}, "accent": "#8a2c0b"}
    assert ours.fill(**whole) == (200, {"go": "http://127.0.0.1:1/x/"})
    new = next(one for one in files.run_ids(ours.ws) if one != ours.run)
    assert opened == [new] and ours.plan == before and "This rye takes three days." in ours.ws.path("runs", new, "scenes/look-open.html").read_text()
    heard = changes.told(ours.ws, new)
    assert {one["field"] for one in heard["changed"]} == set(whole) and heard["lost"] == [] and changes.told(ours.ws, ours.run)["became"] == new
    assert ours.form() == {"fields": [], "asks": [], "back": 0, "ours": True, "became": True, "left": 0, "agent": ""} and ours.say(do="open") == (200, {"go": "http://127.0.0.1:1/x/"})
    assert ours.fill(**whole)[0] == 422 and len(files.run_ids(ours.ws)) == 2
    refused = tools.call(shop, "render", {"action": "build", "account": shop.account, "run": ours.run})     # nobody renders our example for theirs
    assert not refused["ok"] and new in refused["errors"][0]["fix"]


def test_whoever_opens_our_example_again_comes_to_their_film_while_it_is_shown(shop, monkeypatch, unpaid):   # noqa: F811
    ours = Shop(shop, bring(shop, "one-photo-three-facts")["film"]["run"], monkeypatch)
    monkeypatch.setattr(preview, "_opened", lambda ws, run: "http://127.0.0.1:1/x/")
    assert ours.desk.onward() is None and ours.fill(headline="This rye takes three days.")[0] == 200
    new = changes.became(ours.ws, ours.run)
    assert ours.desk.onward() is None and changes.told(ours.ws, ours.run)["became"] == new     # nothing shows it yet: this page opens it with its button
    preview._save(ours.ws, new, {"version": preview.VERSION, "id": "1", "state": "ready", "of": "x", "asked": "2026-12-31T10:00:00Z", "secret": "s", "port": 1, "address": "http://127.0.0.1:1/s/"})
    assert ours.desk.onward() is None     # its record alone is no server
    held = ours.ws.host.lease(preview._lease(ours.ws, new, "server"), 60)
    assert ours.desk.onward() == "http://127.0.0.1:1/s/" and Shop(shop, new, monkeypatch).desk.onward() is None
    held.release()
    assert ours.desk.onward() is None and '"became": true' in ours.desk.page(None)


def test_their_film_has_their_name_and_never_our_title(shop, monkeypatch, unpaid):   # noqa: F811
    came = bring(shop, "one-photo-three-facts")
    ours, title = came["film"]["run"], came["film"]["title"]
    ws = shop.for_account(shop.account)
    run = changes.variants.plan_variants(ws, source_run=ours, variants=[{"label": "mine", "swap": {}}], account_id=shop.account, part=True)["variants"][0]["run"]
    assert films.title(ws, ours, files.plan(ws, ours)) == title and films.title(ws, run, files.plan(ws, run)) == "Harbor Loaf"
    assert files.board(ws, files.plan(ws, run)["board"])["name"] == title     # an agent still sees where it came from


def test_a_part_is_enough_to_begin_and_only_the_finished_film_waits_for_the_rest(shop, monkeypatch, unpaid):   # noqa: F811
    came = bring(shop, "one-photo-three-facts")
    ours = Shop(shop, came["film"]["run"], monkeypatch, came)
    ours.seen.update(mix={"beside": True}, scenes=[scene("look-open", 0.0, 2.5), scene("look-one", 2.5, 4.55)])
    monkeypatch.setattr(preview, "_opened", lambda ws, run: "http://127.0.0.1:1/x/")
    assert ours.fill(headline="This rye takes three days.", loudness="quieter", **{"longer:look-one": 1.0}) == (200, {"go": "http://127.0.0.1:1/x/"})
    new = next(one for one in files.run_ids(ours.ws) if one != ours.run)
    mine = Shop(shop, new, monkeypatch, came)     # noqa: F811
    mine.seen.update(scenes=[scene("look-open", 0.0, 2.5), scene("look-one", 2.5, 4.55)])
    assert mine.plan["edit"]["longer"] == {"look-one": 1.0} and mine.plan["edit"]["audio"]["mix_automation"][0]["gain_db"] == -4.0
    assert {one["field"]: (one["was"], one["now"]) for one in changes.told(mine.ws, new)["changed"]}["longer:look-one"] == ("2.0 s", "3.0 s")
    form, by = mine.form(), {one["id"]: one for one in mine.form()["fields"]}
    assert form["left"] == 9 and form["began"] and by["headline"]["now"] == "This rye takes three days." and not by["headline"]["ours"] and by["price"]["ours"] and by["price"]["now"] == "$38"
    assert form["back"] == 1 and mine.say(do="back")[0] == 200 and mine.form()["left"] == 10 and "longer" not in mine.plan["edit"]     # back to our example, in a film of their own
    assert mine.fill(headline="This rye takes three days.")[0] == 200
    refused = render(mine, "build")
    assert not refused["ok"] and {one["class"] for one in refused["errors"]} == {"example"} and any("$38" in one["rule"] for one in refused["errors"])
    assert mine.fill(price="$11")[0] == 200 and mine.form()["left"] == 8     # and so on, one thing after the other
    plan = mine.plan
    plan["edit"]["beats"][0]["end"] = 2.4     # an agent goes on with it too: what was ours before is said, and refuses nothing
    out = check(shop, new, plan)
    assert out["ok"] and any("The finished film is refused until" in str(one) for one in out["warnings"])
    plan["edit"]["beats"][0]["headline"] = "Only $38"     # but nothing of ours comes back into it
    out = check(shop, new, plan)
    assert not out["ok"] and out["errors"][0]["class"] == "example"


# --- how long a scene lasts -------------------------------------------------------------------------------

def test_a_scene_gets_longer_and_shorter_by_half_seconds_and_back(loose):
    before = loose.plan
    assert loose.fill(**{"longer:list": 0.5})[0] == 200 and loose.plan["edit"]["longer"] == {"list": 0.5}
    assert loose.fill(**{"longer:open": -0.5, "longer:list": 1.0})[0] == 200 and loose.plan["edit"]["longer"] == {"list": 1.0, "open": -0.5}
    heard = {one["field"]: (one["what"], one["was"], one["now"]) for one in changes.told(loose.ws, loose.run)["changed"]}
    assert heard == {"longer:list": ("How long is scene 2?", "2.0 s", "3.0 s"), "longer:open": ("How long is scene 1?", "3.0 s", "2.5 s")}
    stale = check(loose.top, loose.run, before)     # an agent with an old copy does not take the lengths away in silence
    assert not stale["ok"] and "`longer:list`" in stale["errors"][0]["rule"]
    assert loose.say(do="back")[0] == 200 and loose.plan["edit"]["longer"] == {"list": 0.5}
    assert loose.say(do="back")[0] == 200 and loose.plan == before


@pytest.mark.parametrize("name, value, says", [("list", -0.5, "Its words need the time"), ("open", -1.0, "Its words need the time"), ("list", 5.5, "at most 5 seconds longer"), ("list", 0.3, "half seconds"),
                                               ("list", "1", "half seconds"), ("list", True, "half seconds")])
def test_a_scene_never_gets_shorter_than_its_words_nor_as_long_as_one_likes(loose, name, value, says):
    before = loose.plan
    status, told = loose.fill(**{f"longer:{name}": value})
    assert status == 422 and says in told["faults"][f"longer:{name}"] and loose.plan == before


def test_new_words_that_need_the_time_take_a_shorter_scene_back_and_long_ones_are_said(loose, monkeypatch):
    before, make = loose.plan, preview._make

    def slow(ws, run_id, folder):     # as the film is made with more words: the scene cannot be so short, and its words need longer than it lasts
        made = make(ws, run_id, folder)
        return {**made, "seen": {**loose.seen, "scenes": [scene("open", 0.0, 3.0, reads=4.2), *loose.seen["scenes"][1:]]}}

    monkeypatch.setattr(preview, "_make", slow)
    status, told = loose.fill(**{"longer:open": -0.5, "scenes/open.html:0": "Rye that takes three whole days"})
    assert status == 422 and "cannot be shorter" in told["faults"]["longer:open"] and loose.plan == before
    status, told = loose.fill(**{"scenes/open.html:0": "Rye that takes three whole days"})
    assert status == 200 and told["says"] == "The words of scene 1 need about 4.2 seconds to be read. Make it longer."


# --- any other film ----------------------------------------------------------------------------------------

LOOSE = """<template><div data-composition-id="open" data-width="1080" data-height="1920"><style>#open p{color:var(--ink)}</style>
<div><p>Bread &amp; butter</p>
<p>Fired <b>twice</b> a day</p>
<p><span>One</span> <span>by</span> <span>one</span></p>
<h2>Warm at six</h2>
<p>Typed by a script</p>
<h2>Warm at six</h2></div>
<script>const tl = window.OpenClipsTimeline.timeline({paused:true}); tl.set("p", {text: "Typed by a script"}); window.__timelines["open"] = tl;</script></div></template>"""


def scene(name: str, start: float, end: float, **more) -> dict:
    return {"id": name, "beats": [name], "start": start, "end": end, "longer": 0.0, "least": 0.0, "reads": 1.0, **more}


@pytest.fixture
def loose(shop, monkeypatch, unpaid):   # noqa: F811
    ws = shop.for_account(shop.account)
    board = call(shop, "style", action="fork", account=shop.account, pack="light-editorial-brand")["board"]["id"]
    ws.write(ws.path("scenes/open.html"), LOOSE)
    plan = {"version": 1, "kind": "video", "format": "short-edit", "language": "en", "board": board, "sizes": ["instagram/reel"], "items": [], "brief": {"goal": "trust", "payoff_beat": "The loaf."},
            "edit": {"captions_enabled": False, "auto_hook": False, "beats": [
                {"id": "open", "device": "scene", "scene": "scenes/open.html", "start": 0, "end": 3},
                {"id": "list", "widget": "kinetic-type-swap", "widget_vars": {"prefix": "We bake", "mode": "stack", "words": [{"text": "rye", "at": 3.2}, {"text": "wheat", "at": 4}]}, "start": 3, "end": 5}],
                "end_card": {"mode": "kinetic_poster_close", "headline": "Warm from seven", "url": "harborloaf.example", "cta": "Not shown here", "duration_s": 2},
                "audio": {"voice_file": "inbox/me.wav", "music_file": "inbox/long.wav", "align_drop": False}}}
    run = call(shop, "plan", action="check", account=shop.account, plan=plan)["run"]["id"]
    made = Shop(shop, run, monkeypatch)
    made.board = board
    made.seen.update(said={"We bake", "rye", "wheat", "Warm from seven", "harborloaf.example"}, mix={"beside": True}, scenes=[
        scene("open", 0.0, 3.0, least=-0.5), scene("list", 3.0, 5.0), scene("end_card", 5.0, 7.0)])
    return made


def test_any_other_film_shows_its_words_its_accent_its_music_and_its_scenes(loose):
    form = loose.form()
    assert [(one["id"], one["now"], one.get("in")) for one in form["fields"]] == [
        ("scenes/open.html:0", "Bread & butter", ["open"]), ("scenes/open.html:5", "Warm at six", ["open"]), ("scenes/open.html:7", "Warm at six", ["open"]),
        ("edit.beats[list].widget_vars.prefix", "We bake", ["list"]), ("edit.beats[list].widget_vars.words[0].text", "rye", ["list"]), ("edit.beats[list].widget_vars.words[1].text", "wheat", ["list"]),
        ("edit.end_card.headline", "Warm from seven", ["end_card"]), ("edit.end_card.url", "harborloaf.example", ["end_card"]), ("accent", loose.look()["accent"], None), ("loudness", "as now", None),
        ("longer:open", 0.0, ["open"]), ("longer:list", 0.0, ["list"]), ("longer:end_card", 0.0, ["end_card"])]
    assert len(form["asks"]) == 1 and "move in pieces" in form["asks"][0]["what"]     # the others are named, and not in silence left out
    loose.seen["mix"] = {}
    assert "loudness" not in {one["id"] for one in loose.form()["fields"]}     # alone it is made as loud as every film


def test_the_fields_of_a_scene_that_never_cuts_stand_under_its_screens(loose):
    loose.ws.path("scenes/open.html").write_text(LOOSE.replace("<p>Bread", '<p id="first">Bread').replace("<h2>Warm", '<h2 id="hour">Warm', 1))
    plan = loose.plan
    plan["edit"]["beats"][0]["screens"] = [{"id": "door", "rests": [0.5, 1.0], "shows": {"first": [80, 90, 700, 120]}}, {"id": "clock", "rests": [2.0, 3.0], "shows": ["first", "hour"]}]
    call(loose.top, "plan", action="check", account=loose.top.account, run=loose.run, plan=plan)
    loose.seen["scenes"][:1] = [{**scene("door", 0.0, 1.0), "beats": ["open"], "rests": [0.5, 1.0]}, {**scene("clock", 1.0, 3.0), "beats": ["open"], "rests": [2.0, 3.0]}]
    form = {one["id"]: one for one in loose.form()["fields"]}
    assert [form[f"scenes/open.html:{n}"]["in"] for n in (0, 5, 7)] == [["door", "clock"], ["clock"], ["open"]]     # what no screen names stays with the scene
    assert form["scenes/open.html:0"]["places"] == [["door", 80, 90, 700, 120]] and "places" not in form["scenes/open.html:5"]
    assert (form["longer:clock"]["in"], form["longer:clock"]["host"], form["longer:clock"]["rests"]) == (["clock"], "open", [2.0, 3.0]) and "host" not in form["longer:list"]


def test_words_of_a_scene_a_beat_and_the_end_change_where_they_stand_and_go_back(loose):
    scene, plan, look = loose.ws.path("scenes/open.html"), loose.plan, loose.look()
    status, told = loose.fill(**{"scenes/open.html:7": "Gone \"by\" <ten>", "scenes/open.html:0": "Rye", "edit.beats[list].widget_vars.words[0].text": "spelt", "edit.end_card.url": "harbor.example",
                                 "accent": "#8a2c0b", "loudness": "louder"})
    assert status == 200, told
    lines = scene.read_text().splitlines()
    assert lines[1] == "<div><p>Rye</p>" and lines[4] == "<h2>Warm at six</h2>" and lines[6] == "<h2>Gone &quot;by&quot; &lt;ten&gt;</h2></div>"
    edit = loose.plan["edit"]
    assert edit["beats"][1]["widget_vars"]["words"] == [{"text": "spelt", "at": 3.2}, {"text": "wheat", "at": 4}] and edit["end_card"]["url"] == "harbor.example"
    assert edit["audio"]["mix_automation"] == [{"stem": "music", "start_s": 0, "end_s": 3600.0, "attack_s": 0, "release_s": 0, "gain_db": 4.0, "reason": changes.OF_THE_PAGE}]
    assert loose.look()["accent"] == "#8a2c0b"
    assert loose.say(do="back")[0] == 200 and scene.read_text() == LOOSE and loose.plan == plan and loose.look() == look


def test_the_music_goes_in_steps_and_not_further_than_a_film_can_bear(loose):
    gain = lambda: sum(one["gain_db"] for one in loose.plan["edit"]["audio"].get("mix_automation", ()))   # noqa: E731
    for want in (4.0, 8.0, 12.0):
        assert loose.fill(loudness="louder")[0] == 200 and gain() == want
    assert "does not go further" in loose.fill(loudness="louder")[1]["faults"]["loudness"] and gain() == 12.0
    for _ in range(3):
        assert loose.fill(loudness="quieter")[0] == 200
    assert "mix_automation" not in loose.plan["edit"]["audio"] and loose.fill(loudness="loud")[1]["faults"] == {"loudness": "Choose one of the three."}
    loose.seen["mix"] = {"beside": True, "near": True}
    assert "as loud as the voice" in loose.fill(loudness="louder")[1]["says"]


def test_a_scene_or_a_board_that_another_film_uses_too_is_left_alone(loose, shop):   # noqa: F811
    call(shop, "plan", action="check", account=shop.account, plan=loose.plan)
    form = loose.form()
    assert not [one for one in form["fields"] if one["id"].startswith("scenes/") or one["id"] == "accent"] and [one for one in form["asks"] if one.get("shared")]
    assert loose.fill(**{"scenes/open.html:0": "Rye"})[0] == 422 and loose.ws.path("scenes/open.html").read_text() == LOOSE


def test_a_change_after_which_something_costs_is_taken_back(loose, monkeypatch):
    before, price = loose.plan, iter([(0.0, 0), (1.2, 1)])
    look = loose.look()
    monkeypatch.setattr(changes, "_price", lambda now, checked: next(price, (0.0, 0)))
    status, told = loose.fill(accent="#8a2c0b", **{"edit.end_card.headline": "Warm at ten"})
    assert status == 422 and "has a price" in told["why"] and loose.plan == before and loose.look() == look and loose.form()["back"] == 0


# --- when it cannot be made ---------------------------------------------------------------------------------

def test_a_change_with_which_the_film_cannot_be_made_is_taken_back_whole(mine):
    before, shown = mine.all(), mine.desk.made
    mine.fails = [preview.Refused(preview.fault("shape", "edit.end_card.headline", "`headline` is too wide for this frame", "x", "Say it shorter."))]
    status, told = mine.fill(shop="Another shop", accent="#8a2c0b")
    assert status == 422 and told["faults"] == {"shop": "Headline is too wide for this frame."} and mine.all() == before
    mine.fails = [preview.Refused(preview.fault("machine", "engine", "the engine is here to show the film", "x", "Install it."))]
    status, told = mine.fill(shop="Another shop")
    assert status == 422 and "The engine is here" in told["why"] and mine.all() == before
    mine.fails = [RuntimeError("no")]
    with pytest.raises(RuntimeError):
        mine.fill(shop="Another shop")
    assert mine.all() == before and mine.desk.made is shown and mine.form()["back"] == 0 and mine.fill(shop="Another shop")[0] == 200


def test_a_process_that_dies_in_the_middle_leaves_nothing_half_done(mine, monkeypatch):
    before, step = mine.all(), changes.fill(mine.ws, mine.run, {"shop": "Another shop", "accent": "#8a2c0b", "stock": 9}, {})
    real = files.save_plan
    monkeypatch.setattr(files, "save_plan", lambda *_: (_ for _ in ()).throw(SystemExit()))     # the scene is written, the plan is not
    monkeypatch.setattr(changes, "_take_back", lambda *_: None)     # and nobody is there to take it back
    with pytest.raises(SystemExit), changes.trying(mine.ws, mine.run, step):
        pass
    assert "Only 9 left" in mine.scene()
    monkeypatch.undo()
    monkeypatch.setattr(files, "save_plan", real)
    monkeypatch.setattr(preview, "_make", lambda ws, run_id, folder: {"folder": folder, "of": "", "films": [], "warnings": [], "seen": {}})
    preview._Desk(mine.ws, mine.run, "two", "secret")     # the next one that shows this film sets it right first
    assert mine.all() == before and "doing" not in json.loads(changes.changes_file(mine.ws, mine.run).read_text())


def test_a_run_that_an_agent_works_on_is_not_touched(mine, monkeypatch):
    before = mine.all()
    with mine.ws.lease(runs.scope(mine.run)):
        status, told = mine.fill(shop="Another shop")
    assert status == 503 and "working on this film" in told["why"] and mine.all() == before
    monkeypatch.setattr(changes.draw, "on", lambda *_: {"state": "drawing"})
    assert mine.fill(shop="Another shop")[0] == 503 and mine.all() == before


@pytest.mark.parametrize("wish", [{}, {"do": "x"}, {"do": "fill"}, {"do": "fill", "values": []}, {"do": "fill", "values": {}}, {"do": "fill", "values": {"voice": "Say this"}},
                                  {"do": "fill", "values": {"own-shot": "inbox/me.mp4"}}, {"do": "fill", "values": {"nothing": 1}}, {"do": "open"}])
def test_the_page_can_ask_for_nothing_else(mine, wish):
    before = mine.all()
    status, told = mine.say(**wish)
    assert (status == 422 or "go" not in told) and told["why"] and mine.all() == before


# --- an agent and a person at the same film ------------------------------------------------------------------

def check(shop, run: str, plan: dict, **more) -> dict:   # noqa: F811
    return tools.call(shop, "plan", {"action": "check", "account": shop.account, "run": run, "plan": plan, **more})


def test_an_agent_hears_what_changed_and_an_old_plan_is_refused_once(mine, shop):   # noqa: F811
    old = mine.plan
    assert mine.fill(shop="Another shop", stock=9, accent="#8a2c0b")[0] == 200
    heard = changes.told(mine.ws, mine.run)
    assert [(one["field"], one["was"], one["now"]) for one in heard["changed"]] == [("shop", "Harbor F", "Another shop"), ("stock", 2, 9), ("accent", "#0b5c8a", "#8a2c0b")]
    assert all(one["what"] for one in heard["changed"]) and heard["lost"] == []
    stale = copy.deepcopy(old)
    stale["edit"]["beats"][0]["end"] = 8.5
    out = check(shop, mine.run, stale)
    assert not out["ok"] and out["errors"][0]["class"] == "changed" and "`shop`" in out["errors"][0]["rule"] and f"runs/{mine.run}/plan.json" in out["errors"][0]["fix"]
    assert mine.plan["edit"]["end_card"]["headline"] == "Another shop"
    fresh = copy.deepcopy(mine.plan)
    fresh["edit"]["beats"][0]["end"] = 8.5     # from the plan as it is now: nothing to say
    out = check(shop, mine.run, fresh)
    assert out["ok"] and not [one for one in out["warnings"] if "preview page" in str(one)]
    out = check(shop, mine.run, stale)     # it was told, and says it again: the person asked for it
    assert not out["ok"] or [one for one in out["warnings"] if "Tell them" in str(one)]


def test_the_same_old_plan_again_is_a_wish_and_is_said(mine, shop):   # noqa: F811
    old = mine.plan
    mine.fill(shop="Another shop")
    assert not check(shop, mine.run, old)["ok"]
    out = check(shop, mine.run, old)
    assert out["ok"] and any("`shop`" in str(one) and "Harbor F" in str(one) for one in out["warnings"])
    heard = changes.told(mine.ws, mine.run)
    assert [one["field"] for one in heard["lost"]] == ["shop"] and heard["changed"] == [] and "Another shop" in changes.lost(mine.ws, mine.run)[0]
    status, told = mine.say(do="back")     # what the agent wrote since is not taken away either
    assert status == 409 and told["changed"]


def test_a_change_that_comes_while_an_agent_saves_is_not_lost(mine, shop, monkeypatch):   # noqa: F811
    old, real = mine.plan, plans.machine

    def slow(*args, **more):     # after the first look at the plan, and before it is written
        monkeypatch.setattr(plans, "machine", real)
        assert mine.fill(shop="Another shop")[0] == 200
        return real(*args, **more)

    monkeypatch.setattr(plans, "machine", slow)
    out = check(shop, mine.run, old)
    assert not out["ok"] and out["errors"][0]["class"] == "changed" and mine.plan["edit"]["end_card"]["headline"] == "Another shop"


def test_other_words_of_an_agent_pass_and_are_said(mine, shop):   # noqa: F811
    mine.fill(shop="Another shop")
    plan = mine.plan
    plan["edit"]["end_card"]["headline"] = "Third shop"
    out = check(shop, mine.run, plan)
    assert out["ok"] and any("\u201cThird shop\u201d" in str(one) for one in out["warnings"])


def test_a_page_that_shows_an_earlier_film_changes_nothing(mine, shop):   # noqa: F811
    plan = mine.plan
    plan["edit"]["beats"][0]["end"] = 8.5
    assert check(shop, mine.run, plan)["ok"]
    status, told = mine.fill(shop="Another shop")
    assert status == 409 and told["changed"] and "What you filled in stays here" in told["why"] and mine.plan == plan
    mine.desk.page(None)     # the person opens the new film, and now it goes
    assert mine.say(do="fill", values={"shop": "Another shop"}, made="an-older-one")[0] == 409
    assert mine.fill(shop="Another shop")[0] == 200 and mine.plan["edit"]["beats"][0]["end"] == 8.5


def test_a_scene_that_an_agent_wrote_anew_is_not_written_over(mine):
    page = mine.ws.path("runs", mine.run, PAGE)
    page.write_text(page.read_text().replace("Only 2 left", "Just 2 left"))
    mine.desk.page(None)
    before, form = mine.all(), mine.form()
    assert not {"stock", "shop", "price"} & {one["id"] for one in form["fields"]}     # they share the line, and a field would show words that are not there
    assert {"what": "How many are left.", "price": False} in form["asks"] and {"claims", "photo", "accent"} <= {one["id"] for one in form["fields"]} | {"photo"}
    assert mine.fill(stock=9)[0] == 422 and mine.all() == before
    step = {"fields": [], "places": [{"of": "x", "scene": f"runs/{mine.run}/{PAGE}", "was": "Only 2 left", "now": "Only 9 left"}]}
    with pytest.raises(changes.NotSo), changes.trying(mine.ws, mine.run, step):     # nor when it is written between the two looks
        pass
    assert mine.all() == before and mine.fill(claims=["Rye"])[0] == 200     # and the rest of the film goes on


def test_a_changed_scene_is_offered_as_a_new_film(mine):
    page = mine.ws.path("runs", mine.run, PAGE)     # it is named from the folder of the run
    assert not mine.desk.now()["changed"]
    page.write_text(page.read_text().replace("Only 2 left", "Just 2 left"))
    assert mine.desk.now()["changed"]


def test_the_call_of_the_preview_and_the_finished_film_say_it(mine, shop, monkeypatch):   # noqa: F811
    mine.fill(shop="Another shop")
    monkeypatch.setattr(preview, "wait", lambda *_: {"state": "ready", "films": [{"duration_s": 10.0}], "warnings": [], "address": "http://127.0.0.1:1/x/"})
    monkeypatch.setattr(preview, "ask", lambda *_: False)
    ask = lambda run: call(shop, "render", action="snapshot", account=shop.account, run=run, inspect={"preview": True})   # noqa: E731
    out = ask(mine.run)
    assert [one["now"] for one in out["changed"]] == ["Another shop"] and "read them again" in out["did"] and out["lost"] == []
    preview.write(mine.ws, mine.run, {"do": "add", "film": "tall", "made": "m", "at_s": 1.0, "text": "Slower"}, [{"id": "tall", "duration_s": 10.0, "cuts": []}], "m")
    assert "read them again" in ask(mine.run)["next"]["why"]


def test_a_word_that_the_person_took_back_does_not_come_back_with_an_old_copy(mine, shop):   # noqa: F811
    assert mine.fill(shop="Another shop")[0] == 200
    copy_ = mine.plan     # the agent reads the plan now
    assert mine.say(do="back")[0] == 200
    copy_["edit"]["beats"][0]["end"] = 8.5
    out = check(shop, mine.run, copy_)
    assert not out["ok"] and out["errors"][0]["class"] == "changed" and "`shop`" in out["errors"][0]["rule"] and mine.plan["edit"]["end_card"]["headline"] == "Harbor F"
    again = check(shop, mine.run, copy_)     # it was told, and the person may want it after all
    assert again["ok"] and any("Another shop" in str(one) and "Tell them" in str(one) for one in again["warnings"])


def test_what_was_told_once_is_told_again_after_the_next_change(mine, shop):   # noqa: F811
    old = mine.plan
    mine.fill(shop="Another shop")
    assert not check(shop, mine.run, old)["ok"]
    mine.fill(shop="Third shop")
    assert not check(shop, mine.run, old)["ok"] and mine.plan["edit"]["end_card"]["headline"] == "Third shop"


# --- a film that was finished before ----------------------------------------------------------------------------

@pytest.fixture
def studio(monkeypatch):
    """The finished film without its engine: each one is another file, and each measured row passes."""
    drawn = []

    def render(tl, work_dir, out_path, requested_engine="auto"):
        drawn.append(tl["digest"])
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(corekit.mp4(5 + len(drawn) / 10, 1080, 1920))
        return {"engine": "hyperframes", "version": "1", "reason": "test", "fallback": False, "bytes": 1, "width": 1080, "height": 1920, "duration_s": tl["duration_s"], "fps": 30}

    def mix(out_wav, **more):
        out_wav.write_bytes(wav(1))
        return {"file": str(out_wav), "duration_s": more["duration_s"], "target_lufs": -14.0, "integrated_lufs": -14.0, "true_peak_db": -2.5, "lra": 4.0, "bed_below_voice_db": None,
                "native_below_voice_db": None, "music_drop_s": None, "music_offset_s": None, "has_voice": True, "has_music": True, "has_native": False, "sfx_count": 0}

    monkeypatch.setattr(render_ops.video_engine, "render_timeline", render)
    monkeypatch.setattr(render_ops.audio_adapter, "build_mixdown", mix)
    monkeypatch.setattr(render_ops.video_verify, "measure_output", lambda ws, run_id, record, **_: ([render_ops.video_verify._row("size", record["id"], True, [1080, 1920], [1080, 1920], "")], [], [], []))
    monkeypatch.setattr(render_ops.library, "configured", lambda: True)
    monkeypatch.setattr(render_ops.keep, "on", lambda ws: False)
    return drawn


def render(made: Shop, action: str) -> dict:
    return tools.call(made.top, "render", {"account": made.top.account, "run": made.run, "action": action})


def finished(made: Shop) -> str:
    """Render and measure the film, and give the file's checksum."""
    out = render(made, "build")
    assert out["ok"], out["errors"]
    out = render(made, "verify")
    assert out["ok"] and out["status"] == "ready", out
    shown = runs.view(made.ws, made.run)
    assert [one["state"] for one in shown["outputs"]] == ["built"] and shown["report"]["holds"] and shown["waits"]
    return shown["outputs"][0]["sha256"]


def out_of_date(made: Shop) -> None:
    """Nobody measures, judges or keeps the film from before, and everybody is told why."""
    shown = runs.view(made.ws, made.run)
    assert [one["state"] for one in shown["outputs"]] == ["stale"] and "the person changed" in shown["outputs"][0]["why"]
    assert not shown["report"]["holds"] and shown["waits"] == [] and any("the person changed" in one["why"] for one in shown["stale"])
    step = call(made.top, "context", account=made.top.account, run=made.run)["next"]
    assert step["tool"] == "render" and "the person changed" in step["why"]
    for action in ("verify", "save"):
        out = render(made, action)
        assert not out["ok"] and "the person changed" in out["errors"][0]["rule"], action


@pytest.mark.parametrize("film_, values", [
    ("facts", {"headline": "This rye takes three days."}), ("facts", {"offer": "Warm from six"}), ("facts", {"accent": "#8a2c0b"}), ("facts", {"photo": None}), ("facts", {"photo": {"focus": [0.2, 0.2]}}),
    ("loose", {"scenes/open.html:0": "Rye"}), ("loose", {"edit.end_card.headline": "Warm at ten"}), ("loose", {"accent": "#8a2c0b"}), ("loose", {"loudness": "louder"}),
    ("loose", {"longer:open": 0.5}),
])
def test_a_finished_film_is_out_of_date_after_a_change_and_after_going_back(request, studio, film_, values):
    made = request.getfixturevalue(film_)
    if values.get("photo", 1) is None:
        values = {"photo": {"file": made.upload(photo(2400, 1800)), "focus": [0.8, 0.4]}}
    first = finished(made)
    status, told = made.fill(**values)
    assert status == 200, told
    out_of_date(made)
    second = finished(made)
    assert second != first and len(studio) == 2     # drawn anew, and good again
    assert made.say(do="back")[0] == 200
    out_of_date(made)
    assert finished(made) not in (first, second) and len(studio) == 3


@pytest.mark.parametrize("apart", [False, True])
def test_a_film_that_was_only_changed_and_changed_back_is_not_drawn_again(facts, studio, apart):
    first = finished(facts)
    facts.top.host.async_video = apart     # with a worker beside the call, the call itself sees that nothing is to be drawn
    assert facts.fill(headline="This rye takes three days.")[0] == 200 and facts.say(do="back")[0] == 200
    out_of_date(facts)
    assert finished(facts) == first and len(studio) == 1


def test_a_film_that_is_older_than_its_scenes_is_made_again_and_nobody_is_asked_to_accept_it(facts, studio):
    first, step = finished(facts), lambda: call(facts.top, "context", account=facts.top.account, run=facts.run)["next"]   # noqa: E731
    assert step()["who"] == "person" and "Say whether you accept it" in step()["ask"]
    page = facts.ws.path("runs", facts.run, "scenes/look-open.html")
    page.write_text(page.read_text().replace("<style>", "<style>p{letter-spacing:1px}"))     # an agent goes on with a scene
    for said in (step(), check(facts.top, facts.run, facts.plan)["next"]):
        assert said["tool"] == "render" and "after this film was made" in said["why"] and "accept" not in str(said)
    assert finished(facts) != first and len(studio) == 2 and step()["who"] == "person"
    out = check(facts.top, facts.run, {**facts.plan, "post": {"variants": [{"channel": "instagram", "text": "Three days."}]}})
    assert out["next"]["who"] == "person", out["errors"]     # the post stands beside the film
    brief = {**facts.plan, "brief": {**facts.plan["brief"], "audience": "People who bake"}}
    assert check(facts.top, facts.run, brief)["next"]["tool"] == "render" and finished(facts) and len(studio) == 2     # looked at, and nothing had to be drawn


# --- Make my film ----------------------------------------------------------------------------------------------

def pressed(made: Shop) -> list[str]:
    return [name for name in made.top.host.waiting if "make-" in name]


def test_one_press_makes_the_finished_film_as_an_agent_makes_it(facts, studio):
    assert facts.desk.now()["film"] == {"state": ""} and facts.form()["agent"] == ""
    status, told = facts.say(do="make", run="r_00000000", action="save")     # it can name no other run and no other work
    assert status == 200 and told["film"]["state"] == "making" and pressed(facts) == [f"{facts.top.account}:make-{facts.run}"]
    assert facts.say(do="make")[1]["film"]["state"] == "making" and len(pressed(facts)) == 1     # a second press starts nothing
    assert facts.fill(headline="This rye takes three days.")[0] == 503 and not studio
    work.take(facts.top, pressed(facts)[0])
    now = facts.desk.now()["film"]
    ((one,), shown) = (now["files"], runs.view(facts.ws, facts.run))
    assert now["state"] == "ready" and not now["flaw"] and one["name"].endswith(".mp4") and len(studio) == 1
    assert [out["state"] for out in shown["outputs"]] == ["built"] and shown["report"]["holds"] and shown["waits"]     # an agent finds it measured, and waiting for the person
    assert facts.desk.sounds[one["src"]] == facts.ws.path(shown["outputs"][0]["file"]) and one["src"] in facts.desk.page(None) and one["src"] not in facts.desk.files
    assert facts.say(do="make")[1]["film"]["state"] == "ready" and len(pressed(facts)) == 1
    assert facts.fill(headline="This rye takes three days.")[0] == 200     # another film: the button is there again
    assert facts.desk.now()["film"] == {"state": ""} and one["src"] not in facts.desk.sounds
    out_of_date(facts)


def test_the_agent_hears_that_the_person_made_the_film(facts, studio, monkeypatch):
    monkeypatch.setattr(preview, "wait", lambda *_: {"state": "ready", "films": [{"duration_s": 10.0}], "warnings": [], "address": "http://127.0.0.1:1/x/"})
    monkeypatch.setattr(preview, "ask", lambda *_: False)
    ask = lambda: call(facts.top, "render", action="snapshot", account=facts.top.account, run=facts.run, inspect={"preview": True})   # noqa: E731
    assert "press Make my film there" in ask()["next"]["ask"]
    facts.say(do="make")
    assert ask()["next"]["tool"] == "render" and "pressed *Make my film*" in ask()["next"]["why"]
    work.take(facts.top, pressed(facts)[0])
    assert f"runs/{facts.run}/out/" in ask()["did"] and "Say whether you accept it" in ask()["next"]["ask"]


def test_a_film_that_could_not_be_made_says_so_and_can_be_tried_again(facts, studio, monkeypatch):
    def broken(*_, **__):
        raise render_ops.video_engine.EngineError("the browser is gone", fix="Install it.")
    monkeypatch.setattr(render_ops.video_engine, "render_timeline", broken)
    facts.say(do="make")
    work.take(facts.top, pressed(facts)[0])
    assert facts.desk.now()["film"]["state"] == "failed" and "could not be made" in facts.desk.now()["film"]["why"]
    assert facts.say(do="make")[1]["film"]["state"] == "making" and len(pressed(facts)) == 2
    monkeypatch.setattr(preview, "GRACE_S", -1.0)     # and a process that died leaves no page that waits for ever
    assert facts.desk.now()["film"] == {"state": ""}


def test_what_is_still_our_example_is_shown_at_its_field(shop, monkeypatch, unpaid):   # noqa: F811
    came = bring(shop, "one-photo-three-facts")
    ours = Shop(shop, came["film"]["run"], monkeypatch, came)
    status, told = ours.say(do="make")
    assert status == 422 and set(told["faults"]) == {one["id"] for one in ours.form()["fields"] if one["ours"]} and told["why"] == "10 things have to become yours first. The rest you may keep."
    assert not pressed(ours) and ours.form()["agent"] == "" and "Make my film" in ours.desk.page(None)


def test_what_is_still_our_example_and_has_a_price_goes_to_the_agent(shop, lamp, monkeypatch, unpaid):   # noqa: F811
    spoken = Shop(shop, bring(shop, "lamp-list")["film"]["run"], monkeypatch)     # its voice speaks of our lamp, and another one has a price
    assert re.fullmatch(r"What the voice says; What the shot shows: these are still from our example, so your agent changes them with you, tells you the price first, and then makes your film\.", spoken.form()["agent"])
    assert spoken.say(do="make") == (422, {"why": spoken.form()["agent"], "faults": {}}) and not pressed(spoken)


def test_a_film_in_which_something_has_to_be_paid_has_no_button(facts, monkeypatch):
    monkeypatch.setattr(changes, "_price", lambda now, checked: (0.4, 1))
    assert "tells you the price first" in facts.form()["agent"] and facts.say(do="make")[0] == 422 and not pressed(facts)
    monkeypatch.setattr(changes, "_price", lambda now, checked: (0.0, 0))
    facts.desk.made["seen"]["dark"] = 2     # a shot without its clip is no finished film
    assert facts.say(do="make")[0] == 422 and not pressed(facts)


# --- colours ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, code", [
    ("#A8442F", "#a8442f"), ("a8442f", "#a8442f"), ("Clay red", colour_words.code("clay-red")), ("forest", colour_words.THINGS["forest"]), ("our red colour", colour_words.HUES["red"]),
    ("off-white", colour_words.THINGS["ivory"]), ("warm red", None), ("", None), ("dark", None), ("red green blue", None), ("#a8442", None), ("url(x)", None)])
def test_a_colour_is_a_code_or_plain_words_that_all_stand_for_one(said, code):
    assert colour_words.code(said) == code


def test_light_and_dark_and_a_thing_with_a_hue_are_what_they_say():
    light = lambda said: timeline._luminance(colour_words.code(said))   # noqa: E731
    assert light("dark green") < light("green") < light("light green") < light("pale green")
    assert light("navy blue") < light("blue") and all(colour_words.code(name) for names in colour_words.CALM.values() for name in names)


def test_a_colour_field_takes_words_and_offers_colours_that_hold_with_the_brand_first(facts):
    by = {one["id"]: one for one in facts.form()["fields"]}
    look = facts.look()
    for name in ("accent", "ink"):
        assert 6 <= len(by[name]["patches"]) <= changes.MOST_PATCHES
        for _, code in by[name]["patches"]:
            new = {**look, name: code}
            assert timeline._contrast(new["ink"], new["paper"]) >= films.READABLE and timeline._contrast(new["accent"], new["paper"]) >= 3.0
    assert facts.fill(accent="clay red")[0] == 200 and facts.look()["accent"] == colour_words.code("clay red")
    assert facts.fill(accent="#14382d")[0] == 200 and facts.look()["accent"] == "#14382d"     # the dark green of a sign, which no patch offers
    record = {"accent": "#0b5c8a", "ink": "#14181c", "paper": "#f4f7f8", "theme": "light", "said": "Yes, that is us.", "by": "person", "at": "2026-12-31T10:00:00Z"}
    changes.accounts.update(facts.top, facts.top.account, brand=record)
    by = {one["id"]: one for one in facts.form()["fields"]}
    assert by["accent"]["patches"][0] == ["Your main colour", "#0b5c8a"] and by["ink"]["patches"][0] == ["Your dark colour", "#14181c"] and len(by["accent"]["patches"]) > 6


def test_a_change_that_was_refused_leaves_the_finished_film_as_it_is(facts, studio):
    first = finished(facts)
    facts.fails = [preview.Refused(preview.fault("shape", "x", "it is too wide", "x", "Say it shorter."))]
    assert facts.fill(headline="This rye takes three days.")[0] == 422 and facts.fill(headline="x" * 90)[0] == 422
    assert runs.view(facts.ws, facts.run)["outputs"][0]["state"] == "built" and finished(facts) == first and len(studio) == 1


@pytest.fixture
def cut_off(mine, monkeypatch):
    """A change whose process died after the scene was written, and before the plan was."""
    was, step, real, whole = mine.all(), changes.fill(mine.ws, mine.run, {"shop": "Another shop", "stock": 9}, {}), files.save_plan, changes._take_back
    monkeypatch.setattr(files, "save_plan", lambda *_: (_ for _ in ()).throw(SystemExit()))
    monkeypatch.setattr(changes, "_take_back", lambda *_: None)
    with pytest.raises(SystemExit), changes.trying(mine.ws, mine.run, step):
        pass
    monkeypatch.setattr(files, "save_plan", real)
    monkeypatch.setattr(changes, "_take_back", whole)
    assert mine.scenes() != was["scenes"] and mine.plan == was["plan"]
    return mine, was


@pytest.mark.parametrize("by", ["render", "plan", "preview"])
def test_a_change_that_was_cut_off_is_taken_back_by_whoever_comes_next(cut_off, shop, studio, monkeypatch, by):   # noqa: F811
    made, was = cut_off
    monkeypatch.setattr(preview, "wait", lambda *_: {"state": "ready", "films": [{"duration_s": 10.0}], "warnings": [], "address": "http://127.0.0.1:1/x/"})
    monkeypatch.setattr(preview, "ask", lambda *_: False)
    out = render(made, "build") if by == "render" else check(shop, made.run, made.plan) if by == "plan" else \
        tools.call(shop, "render", {"action": "snapshot", "account": shop.account, "run": made.run, "inspect": {"preview": True}})
    assert out["ok"], out["errors"]
    assert made.all() == was and any("`shop`" in str(one) and "Another shop" in str(one) and "taken back" in str(one) for one in out["warnings"])
    assert not studio or "Only 2 left" in made.scene()     # the film that was drawn is a whole one
    assert changes.told(made.ws, made.run)["changed"] == []
    made.desk.page(None)
    assert made.fill(shop="Another shop")[0] == 200 and changes.lost(made.ws, made.run) == []     # they made it again, and nothing is left to say


def test_a_look_at_a_plan_changes_nothing_of_a_run(cut_off, shop):   # noqa: F811
    made, was = cut_off
    half = made.all()
    check(shop, made.run, made.plan, dry_run=True)
    assert made.all() == half != was


# --- what a voice says ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("own", [False, True])
def test_the_words_of_a_speaker_are_never_a_free_field(shop, far, monkeypatch, own):   # noqa: F811
    came = bring(shop, "explain-above-talk-below")
    values = one_photo(came)
    if own:
        values["talk"] = "inbox/me.mp4"
    out = swap(shop, came["film"]["run"], values, make_from="inbox/bread.jpg", dry_run=False)
    assert out["ok"], out["errors"]
    made = Shop(shop, out["run"], monkeypatch)
    form = made.form()
    assert "say" not in {one["id"] for one in form["fields"]} and "trouble" in {one["id"] for one in form["fields"]}
    what = next(one["what"] for one in came["swap"] if one["id"] == "say")
    assert [one["price"] for one in form["asks"] if one["what"] == what] == [not own]     # a made voice is paid again, their own clip says what it says
    assert made.fill(say="Other words")[0] == 422


def test_a_text_with_marks_for_its_pictures_goes_to_the_agent(mine):
    row = {"id": "x", "cost": "free", "takes": "words", "at": [{"plan": "edit.end_card.headline"}]}
    now = changes._Film(mine.ws, mine.run)
    bare = {"items": [], "edit": {"end_card": {"headline": "One @{lamp}lamp@{/lamp}"}}}
    assert changes._only_agent(now, bare, row) == "agent" and changes._only_agent(now, {"items": [], "edit": {"end_card": {"headline": "One lamp"}}}, row) == ""


# --- the book ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["", "[]", "nonsense", '{"version": 9, "steps": [1]}', '{"version": 1, "steps": 7}', '{"version": 1, "steps": [{"fields": [], "places": [{"of": "x", "scene": "../../a.html"}]}]}',
                                  '{"version": 1, "steps": [{"fields": [], "places": [{"of": "x", "plan": "a", "scene": "b.html"}]}]}'])
def test_a_file_that_is_no_book_of_changes_breaks_nothing(mine, text):
    path = changes.changes_file(mine.ws, mine.run)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    assert mine.form()["back"] == 0 and changes.told(mine.ws, mine.run) == {"changed": [], "lost": []} and changes.guard(mine.ws, mine.run, mine.plan) == ([], [])
    assert mine.fill(shop="Another shop")[0] == 200


def test_the_book_never_travels():
    assert "preview-changes.json" in sync.EXCLUDED_NAMES


def test_a_stretch_of_a_scene_is_the_only_one_of_its_kind():
    old = "a\nx\nb\nx\nc\nx\nd\n"
    new = "a\nx\nb\ny\nc\nx\nd\n"
    (was, now), = changes._hunks(old, new)
    assert old.count(was) == 1 == new.count(now) and old.replace(was, now) == new
    twice = "\n".join(["k"] * 9) + "\n"
    (was, now), = changes._hunks(twice, twice.replace("k", "m", 5))
    assert twice.replace(was, now) == twice.replace("k", "m", 5)


# --- the server and the page -----------------------------------------------------------------------------------

@pytest.fixture
def counter(desk):   # noqa: F811
    desk.changed, desk.taken = [], []
    desk.change = lambda wish: (desk.changed.append(wish), (200, {}))[1]
    desk.take = lambda blob, field: (desk.taken.append((blob, field)), (200, {}))[1]
    return desk


def test_a_change_and_a_file_are_taken_only_from_the_page_itself(counter):
    def post(name, body=b"{}", secret=SECRET, **headers):
        kind = "application/octet-stream" if name.startswith("file") else "application/json"
        return get(counter, f"/{secret}/{name}", "POST", body, **{"content_type": kind, **headers}).status

    for name in ("change", "file?field=photo"):
        assert post(name, secret=FILM_SECRET) == 404 and post(name, origin="null") == 403 and post(name, origin="http://evil.example") == 403
        for kind in ("text/plain", "multipart/form-data; boundary=x", "application/x-www-form-urlencoded", "image/jpeg", ""):
            assert post(name, content_type=kind) == 415     # what a form of another site can send
    assert post("change", content_type="application/octet-stream") == 415 and post("file?field=photo", content_type="application/json") == 415
    assert post("change", b"x" * (preview_server.MOST["change"] + 1)) == 413 and post("file?field=photo", b"x" * (preview_server.MOST_FILE + 1)) == 413
    assert not counter.changed and not counter.taken
    assert post("change", b'{"do":"back"}', origin=f"http://127.0.0.1:{PORT}") == 200 and counter.changed == [{"do": "back"}]
    assert post("file?field=pho%C5%A1to", b"\xff\xd8") == 200 and counter.taken == [(b"\xff\xd8", "phošto")] and post("change", b"[]") == 400
    assert get(counter, f"/{SECRET}/change").status == 404 and get(counter, f"/{SECRET}/file").status == 404


def test_only_who_has_the_secret_of_the_page_can_send_much(desk):   # noqa: F811
    most = preview_server.most
    assert most(desk, f"/{SECRET}/file?field=photo") == preview_server.MOST_FILE and most(desk, f"/{SECRET}/notes") == preview_server.MOST_BYTES
    for target in (f"/{FILM_SECRET}/file", "/file", f"/{SECRET}x/file", f"/{SECRET}/other", "/%ff/file"):
        assert most(desk, target) == preview_server.MOST_BYTES, target


def test_the_page_of_a_film_that_nothing_can_change_is_the_player_with_notes():
    film_ = {"id": "tall", "width": 1080, "height": 1920, "fps": 30, "duration_s": 10.0, "sound": "", "src": "/x/index.html"}
    empty = {"fields": [], "asks": [], "back": 0, "ours": False, "became": False, "agent": ""}
    for form in (None, empty):
        page = preview_page.page("Film", film_, [film_], [], made="m", form=form)
        told = json.loads(re.search(r'id="told">(.*?)</script>', page, re.S)[1])
        assert 'role="tablist"' not in page and "Make my film" in page and bool(told["agent"]) == (form is None)     # when nobody knows what it costs, the agent makes it


def test_what_a_film_says_never_becomes_markup_of_the_page(mine):
    mine.fill(shop="</script><img src=x>")
    page = mine.desk.page(None)
    assert "</script><img" not in page and "\\u003c/script>\\u003cimg src=x>" in page and page.count("</script>") == 2
    assert 'role="tablist"' in page and "Show my changes" in page and "Go back" in page
    told = json.loads(re.search(r'id="told">(.*?)</script>', page, re.S)[1])
    assert told["room"] == preview_server.MOST_FILE and next(one for one in told["form"]["fields"] if one["id"] == "shop")["now"] == "</script><img src=x>"
    rules = re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', page)[1]
    assert "img-src data:;" in rules and "form-action" not in rules.replace("form-action 'none'", "") and "'unsafe-inline' script" not in rules


def test_a_form_that_cannot_be_read_leaves_the_player_and_the_notes(mine, monkeypatch):
    monkeypatch.setattr(changes, "form", lambda *_: (_ for _ in ()).throw(KeyError("odd")))
    page = mine.desk.page(None)
    assert 'id="new"' in page and 'role="tablist"' not in page


def test_nothing_that_the_page_can_reach_knows_a_paid_job():
    source = open(changes.__file__, encoding="utf-8").read()
    assert not re.search(r"^from core import.*\b(jobs|gate|network)\b|Asking", source, re.M)
