"""A static post in two sizes: a plan lists the words of one panel by their role and its sizes
by name; the kit gives the layout, the size records give the pixels, the board gives the colours
and the font shelf gives the type. `edit build` draws one finished file for each size, `verify
run` measures it, and a person's verdict is bound to the file. No test starts a browser or
reaches the network: the renderer is the press of `tests/corekit.py`."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
import yaml

import validate
from adapters import network, renderer, video_engine
from core import data, files, fonts, frames, measure, media, tools
from tests import corekit
from tests.corekit import ROOT

YES = "da, napravi"
FORMAT = "social-post"   # the shipped format of a one-panel post
LAYOUT = "over-picture"
TALL = "instagram/reel"
WIDE = "youtube/thumbnail"
SHAPES = {name: data.size(name)["shape"] for name in (TALL, WIDE)}
DISPLAY, CARRY = (data.font(data.page(data.STILL)["type"][token]) for token in ("display", "carry"))
CARRY_NEAREST = data.font(CARRY["nearest"])


def out_id(size: str) -> str:
    return f"p1-{size.replace('/', '-')}"


@pytest.fixture
def shop(tmp_path, monkeypatch):
    """A workspace with one board in the platform's own data, a logo kept as an exact file, a
    made-up picture model that makes both shapes, and the press in place of the renderer."""
    easel = corekit.easel(monkeypatch, tmp_path / "registry", corekit.SHAPES)
    press = corekit.press(monkeypatch)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Corner café"})["board"]["id"]
    kept = tools.call(ws, "cast", {"action": "keep", "board": board, "asset": "logo", "file": corekit.put(tmp_path / "in", "logo.svg", corekit.LOGO),
                                   "name": "The mark", "what": "a red bar", "rights": "mine"})
    assert kept["ok"], kept["errors"]
    return SimpleNamespace(ws=ws, board=board, easel=easel, press=press, tmp=tmp_path, logo=ws.root / kept["asset"]["file"])


def plan(s, sizes=(TALL, WIDE), board: str | None = None, **panel) -> dict:
    """One panel: a picture for each way a size stands, a headline, an ask and the logo."""
    return {"version": 1, "kind": "static", "format": FORMAT, "board": board or s.board, "sizes": list(sizes), "items": [
        {"id": "bg-tall", "job": "image", "shape": SHAPES[TALL], "seen": "A red mug on a table."},
        {"id": "bg-wide", "job": "image", "shape": SHAPES[WIDE], "seen": "A red mug on a table."},
        {"id": "p1", "job": "panel", "layout": LAYOUT, "refs": ["bg-tall", "bg-wide"], "assets": ["logo"],
         "words": [{"as": "headline", "text": "Still *warm*"}, {"as": "ask", "text": "Come in"}], **panel}]}


def check(s, plan_: dict, **more) -> dict:
    return tools.call(s.ws, "plan", {"action": "check", "plan": plan_, **more})


def made(s, plan_: dict) -> str:
    """A run whose plan is checked and whose pictures are paid, made and recorded."""
    checked = check(s, plan_)
    assert checked["ok"], checked["errors"]
    run = checked["run"]["id"]
    paid = tools.call(s.ws, "generate", {"run": run, "approve": {"estimate": checked["estimate"]["digest"], "said": YES}})
    assert paid["ok"], paid["errors"]
    corekit.work(s.ws)
    assert tools.call(s.ws, "generate", {"run": run})["ok"]
    return run


def build(s, run: str) -> dict:
    return tools.call(s.ws, "render", {"action": "build", "run": run})


def verify(s, run: str) -> dict:
    return tools.call(s.ws, "render", {"action": "verify", "run": run})


def state(s, run: str) -> dict:
    return json.loads((s.ws.root / "runs" / run / "run.json").read_text())


def failed(out: dict) -> list[tuple[str, str]]:
    return [(row["output"], row["check"]) for row in out["rows"] if row["status"] == "fail"]


# --- the plan ---------------------------------------------------------------------------------------

def test_a_static_plan_with_one_panel_and_two_named_sizes_passes_the_check(shop):
    out = check(shop, plan(shop))

    assert out["ok"], out["errors"]
    assert [row["item"] for row in out["estimate"]["rows"]] == ["bg-tall", "bg-wide", "p1"]
    assert out["estimate"]["rows"][2]["basis"] == "free", "a panel is laid out by code, and that costs nothing"
    stored = json.loads((shop.ws.root / "runs" / out["run"]["id"] / "plan.json").read_text())
    assert stored["sizes"] == [TALL, WIDE] and stored["items"][2]["words"] == [{"as": "headline", "text": "Still *warm*"},
                                                                                {"as": "ask", "text": "Come in"}]
    text = json.dumps(stored)
    assert "#" not in text and "px" not in text and DISPLAY["family"] not in text, "a plan holds no colour, no pixel and no typeface"


def test_a_size_with_no_record_is_refused_with_the_names_that_exist(shop):
    before = corekit.tree(shop.ws.root)

    out = check(shop, plan(shop, sizes=(TALL, "instagram/billboard")))

    (error,) = out["errors"]
    assert not out["ok"] and (error["class"], error["field"], error["got"]) == ("reference", "sizes[1]", "instagram/billboard")
    assert error["allowed"] == data.sizes() and all(name in error["fix"] for name in data.sizes())
    assert corekit.tree(shop.ws.root) == before, "a plan with a fault changes nothing"


def test_a_size_in_bare_pixels_stays_legal_and_gets_the_kits_own_margin(shop):
    out = check(shop, plan(shop, sizes=("1080x1920",)))

    assert out["ok"], out["errors"]
    assert frames.size("1080x1920")["safe"] == [54, 54, 1026, 1866] and frames.size("1080x1920")["shape"] == "9:16"
    assert frames.size("soon") is None and frames.size(TALL)["evidence"]


@pytest.mark.parametrize("change, kind, field", [
    ({"layout": "sideways"}, "reference", "items[2].layout"),
    ({"words": [{"as": "headline", "text": "A headline that goes on and on for far too long"}]}, "layout", "items[2].words[0].text"),
    ({"words": [{"as": "headline", "text": "Still warm"}, {"as": "footnote", "text": "Come in"}]}, "layout", "items[2].words[1].as"),
    ({"words": [{"as": "ask", "text": "Come in"}]}, "layout", "items[2].words"),
    ({"words": [{"as": "headline", "text": "Still"}, {"as": "headline", "text": "warm"}]}, "layout", "items[2].words[1].as"),
    ({"refs": []}, "layout", "items[2].refs"),
    ({"words": [{"as": "headline", "text": "Still 温かい"}]}, "font", "items[2].words[0].text"),
])
def test_a_fault_of_a_panel_is_one_error_with_its_field_and_its_fix(shop, change, kind, field):
    out = check(shop, plan(shop, **change))

    assert not out["ok"]
    (error,) = [e for e in out["errors"] if e["field"] == field]
    assert error["class"] == kind and error["fix"] and error["rule"] and error["item"] == "p1"
    assert not (shop.ws.root / "runs").exists()


def test_a_letter_with_no_font_names_the_letters_and_the_font(shop):
    out = check(shop, plan(shop, words=[{"as": "headline", "text": "Still *温*"}]))

    (error,) = out["errors"]
    assert error["class"] == "font" and error["got"] == "温" and CARRY["family"] in error["rule"]
    assert fonts.lacks(DISPLAY, "Šta ima, Đorđe? 12 €") == [] and fonts.lacks(DISPLAY, "a 温") == ["温"]


def test_a_panel_with_words_names_its_layout_and_a_frame_stands_as_the_layout_allows(shop):
    bare = plan(shop)
    del bare["items"][2]["layout"]
    square = plan(shop, sizes=(TALL, "1080x1080"))

    no_layout, no_grid = check(shop, bare), check(shop, square)

    assert [(e["class"], e["field"]) for e in no_layout["errors"]] == [("layout", "items[2].layout")]
    assert no_layout["errors"][0]["allowed"] == data.layouts()
    assert [(e["class"], e["field"]) for e in no_grid["errors"]] == [("layout", "sizes[1]")] and "square" in no_grid["errors"][0]["got"]


def test_the_picture_under_the_words_is_asked_for_with_room_for_them(shop):
    """The layout says where the subject stands and which part stays calm, for each way a
    picture stands, and both sentences stand in the picture's prompt."""
    room = data.layout(LAYOUT)["room"]
    alone = plan(shop)
    alone["items"].insert(2, {"id": "spare", "job": "image", "shape": SHAPES[TALL], "seen": "An empty shelf."})

    out = check(shop, alone)

    assert out["ok"], out["errors"]
    for item, stands in (("bg-tall", "tall"), ("bg-wide", "wide")):
        lines = out["prompts"][item].split("\n")
        assert lines[0] == "A red mug on a table." and lines[1:3] == room[stands], "what is seen, then the room for the words"
    assert room["tall"] != room["wide"] and not any(said in out["prompts"]["spare"] for said in room["tall"] + room["wide"])
    assert frames.room(alone, alone["items"][0]) == room["tall"]


def test_plan_check_says_that_this_machine_can_draw_the_plan(shop):
    out = check(shop, plan(shop))

    assert out["machine"]["engine"] == {"engine": renderer.ENGINE, "version": renderer.VERSION, "ok": True}
    assert [(font["font"], font["here"]) for font in out["machine"]["fonts"]] == [(DISPLAY["font"], True), (CARRY["font"], True)]


def test_a_machine_without_the_engine_is_an_error_with_the_fix_before_anything_is_paid(shop):
    shop.press.version = "0.0.1"   # another version is on this machine, and not the fixed one

    out = check(shop, plan(shop))

    (error,) = out["errors"]
    assert not out["ok"] and (error["class"], error["field"]) == ("machine", "engine")
    assert renderer.INSTALL in error["fix"] and renderer.VERSION in error["rule"]
    assert not (shop.ws.root / "runs").exists() and shop.easel.sent == [], "no run is made, so nothing can be paid"
    assert out["next"]["who"] == "none" and renderer.INSTALL in out["next"]["why"]


def test_a_machine_without_node_says_so(shop, monkeypatch):
    monkeypatch.setattr(renderer, "node", lambda: None)

    assert renderer.ready()["ok"] is False and "Node.js" in renderer.ready()["fix"]


def test_a_font_with_a_record_and_no_file_passes_the_plan_check_with_a_warning_and_makes_the_run(shop, monkeypatch):
    """The font fallback rule is reached from a new plan: the check warns and makes the run, so
    that the build can download the file, or else set the nearest font."""
    kit = corekit.kit(monkeypatch, shop.tmp / "kit")
    (kit / "fonts" / CARRY["file"]).unlink()
    monkeypatch.setattr(network, "fetch", lambda url: pytest.fail("the plan check fetched a font"))

    out = check(shop, plan(shop))

    assert out["ok"] and out["errors"] == [] and (shop.ws.root / "runs" / out["run"]["id"] / "plan.json").is_file()
    (warning,) = [w for w in out["warnings"] if CARRY["font"] in w]
    assert CARRY["family"] in warning and CARRY["source"] in warning and CARRY["nearest"] in warning
    assert [font["here"] for font in out["machine"]["fonts"]] == [True, False]
    assert shop.easel.sent == [], "the check pays nothing"


def test_a_font_with_no_record_is_still_refused_at_the_plan_check_with_the_fix(shop, monkeypatch):
    kit = corekit.kit(monkeypatch, shop.tmp / "kit")
    (kit / "fonts" / CARRY["file"]).unlink()
    (kit / "fonts" / f"{CARRY['font']}.yaml").unlink()

    out = check(shop, plan(shop))

    (error,) = out["errors"]
    assert not out["ok"] and (error["class"], error["field"], error["got"]) == ("machine", f"fonts.{CARRY['font']}", CARRY["font"])
    assert "tools/fonts.py" in error["fix"] and "record" in error["rule"]
    assert not (shop.ws.root / "runs").exists() and shop.easel.sent == []


# --- the data that the platform ships --------------------------------------------------------------------

def test_two_size_records_exist_as_data_with_their_pixels_safe_area_and_source():
    assert len(data.sizes()) >= 2 and validate.check_sizes(ROOT) == []
    for name in (TALL, WIDE):
        record = data.size(name)
        left, top, right, bottom = record["safe"]
        assert 0 <= left < right <= record["px"][0] and 0 <= top < bottom <= record["px"][1]
        assert len(record["evidence"]) > 80 and "2026" in record["evidence"] and record["min_cap"] > 0


def _sizes(root: Path, **changed) -> Path:
    record = {"title": "A made-up size", "px": [1000, 500], "shape": "2:1", "safe": [50, 50, 950, 450], "min_cap": 20,
              "evidence": "made up for a test", **changed}
    path = root / "packs" / "sizes" / "billboards.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"platform": "billboards", "sizes": {"roadside": {k: v for k, v in record.items() if v is not None}}}))
    return root


def test_a_size_record_with_no_evidence_fails_the_gate(tmp_path):
    assert validate.check_sizes(_sizes(tmp_path / "good")) == []

    failures = validate.check_sizes(_sizes(tmp_path / "bad", evidence=None))

    assert failures == ["packs/sizes/billboards.yaml: roadside: no `evidence`"]


@pytest.mark.parametrize("changed, says", [({"safe": [50, 50, 1200, 450]}, "`safe` is a box inside the frame"),
                                           ({"shape": "16:9"}, "`shape` is the ratio of `px`"), ({"safe": None}, "no `safe`"),
                                           ({"px": [1000]}, "`px` is the width and the height")])
def test_a_size_record_with_a_wrong_number_fails_the_gate(tmp_path, changed, says):
    assert any(says in failure for failure in validate.check_sizes(_sizes(tmp_path, **changed)))


def test_the_font_shelf_exists_as_data_and_each_font_is_a_desktop_file_with_a_record():
    shelf = data.KIT / "fonts"
    assert validate.check_fonts(ROOT) == [] and len(data.fonts()) >= 2
    for name in data.fonts():
        record = data.font(name)
        assert Path(record["file"]).suffix in data.DESKTOP and (shelf / record["file"]).is_file()
        assert hashlib.sha256((shelf / record["file"]).read_bytes()).hexdigest() == record["sha256"]
        assert record["family"] and record["styles"] and record["covers"] and record["source"].startswith("https://")
        assert record["licence"]["id"] in validate.SHIPS and (shelf / record["licence"]["file"]).is_file()
        assert record["nearest"] in data.fonts() and record["nearest"] != name
    assert {data.font(name)["family"] for name in data.fonts()} >= {"Inter", "Cormorant Garamond"}, "the two faces of the kit's page"


def _shelf(tmp_path: Path) -> tuple[Path, Path]:
    shutil.copytree(data.KIT / "fonts", tmp_path / validate.KIT / "fonts")
    return tmp_path, tmp_path / validate.KIT / "fonts"


def test_a_font_file_with_no_record_fails_the_gate(tmp_path):
    root, shelf = _shelf(tmp_path)
    shutil.copyfile(shelf / DISPLAY["file"], shelf / "stray.ttf")

    assert validate.check_fonts(root) == [f"{(validate.KIT / 'fonts' / 'stray.ttf').as_posix()}: a font file with no record: "
                                          "write `stray.yaml` with tools/fonts.py"]


def test_a_font_whose_licence_does_not_let_us_ship_it_fails_the_gate(tmp_path):
    root, shelf = _shelf(tmp_path)
    path = shelf / f"{CARRY['font']}.yaml"
    path.write_text(path.read_text().replace("id: OFL-1.1", "id: Commercial-desktop"))

    (failure,) = validate.check_fonts(root)

    assert "its licence does not let us ship the file" in failure and "Commercial-desktop" in failure


@pytest.mark.parametrize("old, new, says", [("sha256: ", "sha256: 0", "does not have the checksum of its record"),
                                            ("nearest: ", "nearest: nobody-", "`nearest` names another font of the shelf"),
                                            ("source: https://", "source: ftp://", "`source` is one https address"),
                                            ('covers: [\n  "', 'covers: [\n  "4E00-4E10", "', "that the file does not hold")])
def test_a_font_record_that_says_something_untrue_fails_the_gate(tmp_path, old, new, says):
    root, shelf = _shelf(tmp_path)
    path = shelf / f"{CARRY['font']}.yaml"
    assert old in path.read_text()
    path.write_text(path.read_text().replace(old, new, 1))

    assert any(says in failure for failure in validate.check_fonts(root))


def _layout(tmp_path: Path, old: str, new: str) -> Path:
    shutil.copytree(data.KIT, tmp_path / validate.KIT)
    path = tmp_path / validate.KIT / "static" / "layouts" / f"{LAYOUT}.html"
    assert old in path.read_text()
    path.write_text(path.read_text().replace(old, new, 1))
    return tmp_path


@pytest.mark.parametrize("old, new, says", [
    ("font-family: var(--display); font-weight: 700", "font-family: Helvetica, sans-serif; font-weight: 700", "names a typeface (`Helvetica, sans-serif`)"),
    ("font-family: var(--display); font-weight: 700", "font-family: var(--display), Arial; font-weight: 700", "names a typeface"),
    ("font-family: var(--display); font-weight: 700", "font: 700 3em Georgia; font-weight: 700", "names a typeface"),
    ("height: calc(var(--u) * 7)", "height: 76px", "holds a pixel (`76px`)"),
    ("color: var(--accent); }", "color: #ffcc00; }", "holds a colour (`#ffcc00`)"),
    ("color: var(--accent); }", "color: white; }", "holds a colour (`white`)"),
])
def test_a_layout_that_names_a_font_of_the_machine_a_pixel_or_a_colour_fails(tmp_path, old, new, says):
    assert validate.check_layouts(ROOT) == []

    failures = validate.check_layouts(_layout(tmp_path, old, new))

    assert len(failures) == 1 and says in failures[0], failures


FACE = "font-family: var(--display); font-weight: 700"
SLOT = '<div data-slot="headline" class="op-headline"></div>'


@pytest.mark.parametrize("old, new", [
    (FACE, "FONT-FAMILY: Helvetica; font-weight: 700"),                               # in capitals
    (FACE, "Font: 700 3em Georgia; font-weight: 700"),                                # in the shorthand property
    (FACE, "FONT: 700 3em var(--display); font-weight: 700"),
    (FACE, "font-family:\n      Helvetica, Arial; font-weight: 700"),                 # on the line after its property
    (FACE, "font:\n      700 3em Georgia; font-weight: 700"),
    (SLOT, '<font face="Comic Sans MS">' + SLOT + "</font>"),                         # in a `font` tag
    (SLOT, "<FONT\n  face='Papyrus'>" + SLOT + "</FONT>"),
    (SLOT, '<svg><text font-family="Papyrus">a</text></svg>' + SLOT),                 # as the attribute of a drawn text
    (FACE, "font-family/* a note */: Helvetica; font-weight: 700"),                   # with a note inside the property
    (FACE, "font/**/: 700 3em Georgia; font-weight: 700"),
    (SLOT, SLOT.replace("<div", '<div style="font-family: Papyrus"')),               # and the spellings that the check saw before
    (FACE, "font-family: system-ui; font-weight: 700"),
    (FACE, "font-family: var(--display, Helvetica); font-weight: 700"),
])
def test_a_font_of_the_machine_fails_the_layout_check_however_it_is_written(tmp_path, old, new):
    failures = validate.check_layouts(_layout(tmp_path, old, new))

    assert failures and all("names a typeface" in failure for failure in failures), failures


def test_a_face_that_is_written_with_an_escape_passes_the_layout_check_and_the_readme_says_so(tmp_path):
    """The check reads the text of a style and does not parse it as a browser does: `\\79` is
    the letter y. `core/README.md` names this under "What the gate cannot see"."""
    assert validate.check_layouts(_layout(tmp_path, FACE, "font-famil\\79: Helvetica; font-weight: 700")) == []
    assert "an escape" in (ROOT / "core" / "README.md").read_text().split("### What the gate cannot see")[1]


@pytest.mark.parametrize("old, new", [
    ("font-family: var(--carry); font-style: italic;", "FONT-FAMILY: Georgia; font-style: italic;"),
    ("font-family: var(--carry); font-style: italic;", "font-family:\n  Georgia; font-style: italic;"),
    ('<div id="root"', '<font face="Georgia"></font><div id="root"'),
])
def test_a_font_of_the_machine_fails_the_check_of_the_kits_page_however_it_is_written(tmp_path, old, new):
    shutil.copytree(data.KIT, tmp_path / validate.KIT)
    page = tmp_path / validate.KIT / "static" / "page.html"
    assert old in page.read_text()
    page.write_text(page.read_text().replace(old, new, 1))

    failures = validate.check_layouts(tmp_path)

    assert len(failures) == 1 and "names a font of the machine" in failures[0], failures


def test_the_kits_page_names_no_font_of_the_machine():
    page = re.sub(r"<!--.*?-->", "", data.page(data.STILL)["html"], flags=re.S)

    assert "local(" not in page and "sans-serif" not in page and "serif" not in page.replace("--carry", "")
    assert set(data.page(data.STILL)["type"].values()) <= set(data.fonts())


def test_the_engine_is_named_in_one_place_at_one_fixed_version():
    """The adapter names the engine and its version. The core names neither, and the video
    engine adapter pins the exact same version."""
    named = [path.relative_to(ROOT).as_posix() for path in (ROOT / "core").rglob("*.py") if renderer.ENGINE in path.read_text().lower()]

    assert named == []
    assert renderer.COMMAND[-1] == f"{renderer.ENGINE}@{renderer.VERSION}"
    assert (video_engine.HYPERFRAMES_ENGINE, video_engine.HYPERFRAMES_VERSION) == (renderer.ENGINE, renderer.VERSION)
    assert "--no-install" in renderer.COMMAND, "the engine is never installed while a page is drawn"


# --- edit build --------------------------------------------------------------------------------------------

def test_edit_build_writes_one_finished_file_for_each_size(shop):
    run = made(shop, plan(shop))

    out = build(shop, run)

    assert out["ok"], out["errors"]
    assert out["built"] == [out_id(TALL), out_id(WIDE)] and out["did"].startswith(f"render build: {renderer.ENGINE} {renderer.VERSION} drew 2 file(s)")
    for size in (TALL, WIDE):
        blob = (shop.ws.root / "runs" / run / "out" / f"{out_id(size)}.png").read_bytes()
        assert media.size(blob) == tuple(data.size(size)["px"]), "each file at the exact pixels of its size"
    assert out["steps"]["edit"] == {"state": "done", "built": [out_id(TALL), out_id(WIDE)], "left": []}
    assert out["next"]["tool"] == "render" and out["next"]["args"] == {"action": "verify", "run": run}
    assert not list((shop.ws.root / "runs" / run / "edit").glob("comp-*")), "the page's folder is removed when the still is taken"


def test_the_engine_takes_the_still_of_the_layouts_page_with_its_describe_step_off(shop):
    run = made(shop, plan(shop))

    build(shop, run)

    for call in shop.press.calls:
        assert call[:2] == ["snapshot", "."] and call[call.index("--describe") + 1] == "false", "nothing of a frame is sent to a model"
        assert "--no-end" in call and call[call.index("--at") + 1] == ",".join(f"{t:g}" for t in frames.AT)
    assert [page["size"] for page in shop.press.pages] == [tuple(data.size(TALL)["px"]), tuple(data.size(WIDE)["px"])]


def test_the_words_are_set_by_code_in_fonts_of_the_shelf_loaded_from_their_files_inside_the_safe_area(shop):
    run = made(shop, plan(shop))

    build(shop, run)

    page = shop.press.pages[0]
    faces = re.findall(r'@font-face \{ font-family: "([^"]+)"; src: url\("([^"]+)"\)', page["html"])
    assert faces == [(DISPLAY["family"], f"fonts/{DISPLAY['file']}"), (CARRY["family"], f"fonts/{CARRY['file']}")]
    for record in (DISPLAY, CARRY):
        assert hashlib.sha256(page["files"][f"fonts/{record['file']}"]).hexdigest() == record["sha256"], "the shelf's own file lies beside the page"
    assert f'--display: "{DISPLAY["family"]}";' in page["html"] and f'--carry: "{CARRY["family"]}";' in page["html"], "a family, and no fallback"
    assert page["data"]["slots"]["headline"]["text"] == "Still *warm*" and page["data"]["slots"]["ask"]["text"] == "Come in"
    left, top, right, bottom = data.size(TALL)["safe"]
    for token, value in (("l", left), ("t", top), ("w", right - left), ("h", bottom - top)):
        assert f"--safe-{token}: {value}px;" in page["html"]
    assert page["data"]["min_cap"] == data.size(TALL)["min_cap"], "the words are fitted from the size's smallest type up"
    assert "Still" not in re.sub(r"const DATA = .*;\n", "", page["html"]), "the words enter the page as data, never as markup"


def test_the_logo_is_the_real_file_unchanged(shop):
    run = made(shop, plan(shop))

    build(shop, run)

    logo_bytes = shop.logo.read_bytes()
    for page in shop.press.pages:
        assert page["files"]["assets/logo.png"] == logo_bytes, "byte for byte"
        assert page["data"]["slots"]["logo"]["file"] == "assets/logo.png"
    placed = state(shop, run)["outputs"][0]["logo"]
    assert placed["sha256"] == hashlib.sha256(logo_bytes).hexdigest() and (placed["width"], placed["height"]) == (1536, 512)
    svg_sha = hashlib.sha256(corekit.LOGO).hexdigest()
    assert (shop.logo.parent / f"{svg_sha}.svg").read_bytes() == corekit.LOGO


def test_each_size_shows_the_picture_of_its_own_shape(shop):
    shop.easel.pictures = [corekit.png((10, 20, 30), 16), corekit.png((200, 100, 50), 16)]
    run = made(shop, plan(shop))

    build(shop, run)

    rows = {row["item"]: row for row in json.loads((shop.ws.root / "runs" / run / "manifest.json").read_text())["rows"]}
    shown = {record["size"]: record["picture"]["id"] for record in state(shop, run)["outputs"]}
    assert shown == {TALL: rows["bg-tall"]["id"], WIDE: rows["bg-wide"]["id"]}
    for page, item in zip(shop.press.pages, ("bg-tall", "bg-wide")):
        assert hashlib.sha256(page["files"]["assets/picture.png"]).hexdigest() == rows[item]["sha256"]


def test_the_record_of_each_finished_file_names_the_engine_its_version_and_the_fonts_that_were_drawn(shop):
    run = made(shop, plan(shop))

    build(shop, run)

    records = state(shop, run)["outputs"]
    assert [record["id"] for record in records] == [out_id(TALL), out_id(WIDE)]
    for record in records:
        path = shop.ws.root / "runs" / run / record["file"]
        assert (record["engine"], record["version"]) == (renderer.ENGINE, renderer.VERSION)
        assert [(font["font"], font["family"], font["file"], font["sha256"], font["as"]) for font in record["fonts"]] == [
            (DISPLAY["font"], DISPLAY["family"], DISPLAY["file"], DISPLAY["sha256"], "display"),
            (CARRY["font"], CARRY["family"], CARRY["file"], CARRY["sha256"], "carry")]
        assert record["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest() and record["bytes"] == path.stat().st_size
        assert record["layout"] == LAYOUT and (record["width"], record["height"]) == tuple(data.size(record["size"])["px"])
    assert files.run(shop.ws, run)["outputs"] == records, "the state of the run still passes the check of its schema"
    listed = tools.call(shop.ws, "context", {"run": run})["outputs"]
    assert [(out["engine"], out["version"], out["state"]) for out in listed] == [(renderer.ENGINE, renderer.VERSION, "built")] * 2


def test_an_engine_of_another_version_draws_nothing_that_is_kept(shop):
    run = made(shop, plan(shop))
    answer = shop.press.run

    def other(args, cwd, timeout=None):
        done = answer(args, cwd, timeout)
        return done if args == ["--version"] else type(done)(args, 0, stdout=json.dumps({"_meta": {"version": "0.9.99"}}), stderr="")
    renderer.run = other

    out = build(shop, run)

    assert not out["ok"] and (out["errors"][0]["class"], out["errors"][0]["got"]) == ("machine", "0.9.99")
    assert "outputs" not in state(shop, run) and not (shop.ws.root / "runs" / run / "out").exists()


def test_edit_build_is_safe_to_repeat_and_builds_again_only_what_changed(shop):
    run = made(shop, plan(shop))
    first = build(shop, run)
    before = corekit.tree(shop.ws.root / "runs" / run)

    again = build(shop, run)

    assert again["ok"] and again["built"] == [] and again["did"] == "render build: every file is built already; nothing was drawn"
    assert corekit.tree(shop.ws.root / "runs" / run) == before and len(shop.press.calls) == 2
    changed = check(shop, plan(shop, words=[{"as": "headline", "text": "Still *hot*"}, {"as": "ask", "text": "Come in"}]), run=run)
    assert changed["next"]["tool"] == "render" and changed["next"]["args"]["action"] == "build" and changed["estimate"]["to_pay_usd"] == 0, "other words cost nothing: no picture is paid again"
    assert {entry["what"] for entry in changed["stale"]} >= {out_id(TALL), out_id(WIDE)}
    rebuilt = build(shop, run)
    assert rebuilt["built"] == first["built"] and shop.press.pages[-1]["data"]["slots"]["headline"]["text"] == "Still *hot*"


def test_before_its_picture_is_made_a_panel_is_built_on_a_bare_ground_and_is_stale_when_the_picture_comes(shop):
    checked = check(shop, plan(shop))
    run = checked["run"]["id"]

    early = build(shop, run)

    assert early["ok"] and early["built"] == [out_id(TALL), out_id(WIDE)]
    assert sum("bare ground" in warning for warning in early["warnings"]) == 2
    assert shop.press.pages[0]["data"]["slots"]["picture"]["file"] is None and shop.easel.sent == []
    tools.call(shop.ws, "generate", {"run": run, "approve": {"estimate": checked["estimate"]["digest"], "said": YES}})
    corekit.work(shop.ws)
    after = tools.call(shop.ws, "generate", {"run": run})
    assert after["next"]["tool"] == "render" and after["next"]["args"]["action"] == "build" and [out["state"] for out in after["outputs"]] == ["stale", "stale"]
    assert build(shop, run)["built"] == early["built"]


def test_edit_build_is_free_sends_nothing_out_and_passes_with_the_network_closed(shop, monkeypatch):
    """`tests/conftest.py` closes every socket and the one HTTP boundary for this test too: a
    build that reached for the network would fail here. The engine's own process gets no key."""
    run = made(shop, plan(shop))
    jobs_before = sorted(path.name for path in (shop.ws.root / "runs" / run / "jobs").glob("*"))
    sent = len(shop.easel.sent)
    monkeypatch.setenv("GOOGLE_API_KEY", "a-key-of-a-provider")
    monkeypatch.setenv("BYTEPLUS_API_KEY", "another")

    out = build(shop, run)

    assert out["ok"], out["errors"]
    assert len(shop.easel.sent) == sent and shop.ws.host.waiting == [], "no model is asked, and no job is started"
    assert sorted(path.name for path in (shop.ws.root / "runs" / run / "jobs").glob("*")) == jobs_before
    assert out["money"]["spent_usd"] == 0.04, "what the two pictures cost, and nothing more"
    seen = renderer.environment()
    assert "GOOGLE_API_KEY" not in seen and "BYTEPLUS_API_KEY" not in seen and "PATH" in seen
    assert seen["HYPERFRAMES_NO_TELEMETRY"] == "1" and seen["DO_NOT_TRACK"] == "1"
    assert seen["HYPERFRAMES_NO_UPDATE_CHECK"] == "1" and seen["HYPERFRAMES_NO_AUTO_INSTALL"] == "1", \
        "the engine does not ask the package registry for a newer version, and installs none"
    assert seen["npm_config_offline"] == "true", "and the runner that starts it does not ask the registry either"


# --- a font that has a record and no file ----------------------------------------------------------------------

@pytest.fixture
def missing(shop, monkeypatch):
    """A run that passed its check, after which the file of the serif went from this machine."""
    kit = corekit.kit(monkeypatch, shop.tmp / "kit")
    run = made(shop, plan(shop))
    blob = (kit / "fonts" / CARRY["file"]).read_bytes()
    (kit / "fonts" / CARRY["file"]).unlink()
    return SimpleNamespace(run=run, blob=blob, kit=kit)


def test_a_font_with_a_record_and_no_file_is_downloaded_once_before_the_page_is_drawn(shop, missing, monkeypatch):
    asked = []
    monkeypatch.setattr(network, "fetch", lambda url: asked.append(url) or missing.blob)

    out = build(shop, missing.run)

    assert out["ok"] and out["warnings"] == [warning for warning in out["warnings"] if "font" not in warning.lower() or "look" in warning]
    assert asked == [CARRY["source"]], "from the source in its record, once, though two pages are drawn"
    kept = shop.ws.root / fonts.KEPT / CARRY["file"]
    assert hashlib.sha256(kept.read_bytes()).hexdigest() == CARRY["sha256"], "kept in the workspace, with the checksum of its record"
    assert shop.press.pages[0]["files"][f"fonts/{CARRY['file']}"] == missing.blob
    assert [font["font"] for font in state(shop, missing.run)["outputs"][0]["fonts"]] == [DISPLAY["font"], CARRY["font"]]
    assert build(shop, missing.run)["built"] == [] and asked == [CARRY["source"]], "the kept file is the font from now on"


def test_with_the_network_closed_the_nearest_font_of_the_shelf_is_set_and_the_answer_warns_with_both_names(shop, missing, monkeypatch):
    def closed(*args, **kwargs):
        raise urllib.error.URLError("the network is closed")
    monkeypatch.setattr(network, "request", closed)

    out = build(shop, missing.run)

    assert out["ok"] and out["built"] == [out_id(TALL), out_id(WIDE)]
    (warning,) = [w for w in out["warnings"] if "is not set" in w]
    assert CARRY["family"] in warning and CARRY["font"] in warning and CARRY_NEAREST["family"] in warning and CARRY_NEAREST["font"] in warning
    assert "could not be downloaded" in warning
    page = shop.press.pages[0]
    assert f'--carry: "{CARRY_NEAREST["family"]}";' in page["html"] and CARRY["family"] not in page["html"]
    assert sorted(name for name in page["files"] if name.startswith("fonts/")) == sorted([f"fonts/{DISPLAY['file']}", f"fonts/{CARRY_NEAREST['file']}"])
    carried = next(font for font in state(shop, missing.run)["outputs"][0]["fonts"] if font["as"] == "carry")
    assert (carried["font"], carried["stands_for"]) == (CARRY_NEAREST["font"], CARRY["font"]), "the record names the font that was drawn"
    assert not (shop.ws.root / fonts.KEPT).exists()


def test_a_download_that_does_not_have_the_checksum_of_the_record_is_not_kept(shop, missing, monkeypatch):
    monkeypatch.setattr(network, "fetch", lambda url: missing.blob + b"\x00")

    out = build(shop, missing.run)

    (warning,) = [w for w in out["warnings"] if "is not set" in w]
    assert "does not have the checksum of its record" in warning and CARRY_NEAREST["family"] in warning and CARRY["family"] in warning
    assert not (shop.ws.root / fonts.KEPT / CARRY["file"]).exists()
    assert f'--carry: "{CARRY_NEAREST["family"]}";' in shop.press.pages[0]["html"]


def test_the_network_adapter_fetches_only_an_https_address_and_carries_nothing(monkeypatch):
    asked = []
    monkeypatch.setattr(network, "request", lambda method, url, **more: asked.append((method, url, more)) or (200, {}, b"font"))

    assert network.fetch("https://fonts.example/a.ttf") == b"font"
    assert asked == [("GET", "https://fonts.example/a.ttf", {"timeout": network.FETCH_S})], "no header, no body: nothing of a user's"
    with pytest.raises(network.Failed, match="only an https address"):
        network.fetch("http://fonts.example/a.ttf")
    monkeypatch.setattr(network, "request", lambda method, url, **more: (404, {}, b""))
    with pytest.raises(network.Failed, match="HTTP 404"):
        network.fetch("https://fonts.example/a.ttf")


# --- the colours ----------------------------------------------------------------------------------------------

LOOKS = ({"accent": "#ff5a1f", "ink": "#101820", "paper": "#f4efe6"}, {"accent": "#2bd4a4", "ink": "#1b0f2e", "paper": "#fff8d6"})


def test_the_colours_come_from_the_boards_look_file_and_a_second_board_differs_only_in_them(shop):
    """The same post on two boards with other colours: the two pages differ in the lines of the
    colours and in nothing else."""
    pages = []
    for colours in LOOKS:
        board = tools.call(shop.ws, "style", {"action": "new", "name": f"Board {colours['accent']}"})["board"]["id"]
        tools.call(shop.ws, "cast", {"action": "keep", "board": board, "asset": "logo", "file": corekit.put(shop.tmp / "in", "logo.svg", corekit.LOGO),
                                     "name": "The mark", "what": "a red bar", "rights": "mine"})
        files.save_look(shop.ws, board, {"version": files.LOOK_VERSION, **colours, "colours": list(colours.values()), "from": [], "round": 1})
        run = check(shop, plan(shop, sizes=(TALL,), board=board))["run"]["id"]
        out = build(shop, run)
        assert out["ok"] and not any("look file" in warning for warning in out["warnings"])
        pages.append(shop.press.pages[-1]["html"].split("\n"))

    first, second = pages
    differ = [(a.strip(), b.strip()) for a, b in zip(first, second) if a != b]
    assert len(first) == len(second) and [a.split(":")[0] for a, _ in differ] == [
        "--accent", "--ink", "--paper", "--on-accent",
        "--surface", "--surface-alt", "--on-surface", "--muted", "--border",
    ]
    for (a, b), name in zip(differ[:3], ("accent", "ink", "paper")):
        assert a == f"--{name}: {LOOKS[0][name]};" and b == f"--{name}: {LOOKS[1][name]};"
    layout = re.sub(r"<!--.*?-->", "", (data.static_layouts_dir() / f"{LAYOUT}.html").read_text(), flags=re.S)
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b", layout), "the layout holds no colour of its own"


def test_a_board_that_has_learned_no_look_gets_the_kits_own_colours_and_the_answer_says_so(shop):
    run = check(shop, plan(shop, sizes=(TALL,)))["run"]["id"]

    out = build(shop, run)

    assert any("no look file yet" in warning for warning in out["warnings"])
    for name, colour in data.page(data.STILL)["look"].items():
        assert f"--{name}: {colour};" in shop.press.pages[0]["html"]


# --- verify -----------------------------------------------------------------------------------------------------

def test_verify_measures_each_finished_file_and_says_ready_never_pass(shop):
    run = made(shop, plan(shop))
    build(shop, run)

    out = verify(shop, run)

    assert out["ok"] and out["status"] == "ready" and out["did"].startswith(f"render verify: ready; {2 * len(files.CHECKS)} measured row(s) hold")
    assert [(row["output"], row["check"], row["status"]) for row in out["rows"]] == [
        (out_id(size), check_, "ok") for size in (TALL, WIDE) for check_ in files.CHECKS]
    stored = files.report(shop.ws, run)
    assert stored["status"] == "ready" and stored["usd"] == 0.0 and stored["rows"] == out["rows"]
    assert "pass" not in json.dumps(stored).lower() and files.VERIFY["properties"]["status"]["enum"] == ["fail", "ready"]
    assert out["look"][0] == {"what": f"p1 at {TALL}, at its full size", "file": f"runs/{run}/out/{out_id(TALL)}.png"}
    small = [entry for entry in out["look"] if "as wide as people see it" in entry["what"]]
    assert [media.size((shop.ws.root / entry["file"]).read_bytes())[0] for entry in small] == data.size(WIDE)["seen_at"]
    assert out["next"]["who"] == "person" and out["next"]["tool"] == "verdict" and out["steps"]["verify"] == {"state": "ready"}


@pytest.mark.parametrize("fault, row", [("size", "size"), ("type", "type"), ("safe", "safe"), ("covered", "safe"), ("squeeze", "logo")])
def test_a_planted_fault_fails_its_own_row_and_no_other(shop, fault, row):
    """Each fault is planted in what the engine draws for the wide size: {}."""
    run = made(shop, plan(shop, sizes=(WIDE,)))
    shop.press.fault = fault
    build(shop, run)

    out = verify(shop, run)

    assert out["ok"] and out["status"] == "fail" and failed(out) == [(out_id(WIDE), row)], corekit.FLAT[fault]
    (bad,) = [r for r in out["rows"] if r["status"] == "fail"]
    assert bad["fix"] and bad["got"] is not None and bad["limit"] is not None
    assert files.report(shop.ws, run)["status"] == "fail" and out["steps"]["verify"] == {"state": "fail"}


def test_a_failed_check_is_a_failure_for_a_script_and_for_an_agent(shop, capsys, monkeypatch):
    """`ok` says that the call did its work, and `status` what it found. The command line ends as a failure does."""
    from core import cli
    monkeypatch.setattr(cli.host, "Local", corekit.Stage)
    run = made(shop, plan(shop, sizes=(WIDE,)))
    build(shop, run)
    line = ["--workspace", str(shop.ws.root), "render", "--run", run, "--action"]
    assert cli.main([*line, "verify"]) == 0 and json.loads(capsys.readouterr().out)["status"] == "ready"
    (shop.ws.root / "runs" / run / "out" / f"{out_id(WIDE)}.png").write_bytes(corekit.png(size=8))
    for action in ("verify", "both"):
        shop.press.fault = "size"
        code, out = cli.main([*line, action]), json.loads(capsys.readouterr().out)
        assert out["ok"] and out["status"] == "fail" and code == 1, action
        assert any("not finished" in one and "`size`" in one for one in out["warnings"])


def test_a_logo_file_changed_by_one_byte_fails_the_logo_row_and_no_other(shop):
    run = made(shop, plan(shop, sizes=(TALL,)))
    build(shop, run)
    kept_bytes = shop.logo.read_bytes()
    shop.logo.write_bytes(kept_bytes + b"\x00")

    out = verify(shop, run)

    assert out["status"] == "fail" and failed(out) == [(out_id(TALL), "logo")]
    (bad,) = [r for r in out["rows"] if r["status"] == "fail"]
    assert "not the board's own file" in bad["fix"] and hashlib.sha256(kept_bytes).hexdigest()[:12] in bad["got"]


def test_a_failed_row_of_the_words_sends_the_agent_back_to_the_plan_with_the_fix(shop):
    run = made(shop, plan(shop, sizes=(WIDE,)))
    shop.press.fault = "safe"
    build(shop, run)

    out = verify(shop, run)

    assert out["next"]["who"] == "agent" and out["next"]["tool"] == "plan" and out["next"]["args"]["action"] == "check" and out["next"]["fill"] == ["plan"]
    assert "Shorten its words" in out["next"]["why"] and out_id(WIDE) in out["next"]["why"]


def test_verify_measures_only_what_is_built_and_a_report_is_stale_after_a_new_build(shop):
    run = made(shop, plan(shop))
    early = verify(shop, run)
    assert not early["ok"] and early["errors"][0]["class"] == "time" and early["next"]["tool"] == "render" and early["next"]["args"]["action"] == "build"
    build(shop, run)
    verify(shop, run)

    check(shop, plan(shop, words=[{"as": "headline", "text": "Still *hot*"}]), run=run)
    build(shop, run)
    seen = tools.call(shop.ws, "context", {"run": run})

    assert seen["steps"]["verify"] == {"state": "waiting"} and seen["next"]["tool"] == "render" and seen["next"]["args"]["action"] == "verify"
    assert {"what": "verify", "why": "a finished file was built again, or changed, after it was measured"} in seen["stale"]


def test_the_measured_still_is_read_by_the_flat_colour_of_each_slot():
    still = np.zeros((200, 300, 3), np.uint8)
    still[20:50, 10:90] = (0, 0, 255)      # red, as a picture file holds it: blue, green, red
    still[20:50, 110:170] = (0, 0, 255)
    still[100:140, 10:60] = (0, 255, 0)

    assert measure.boxes(still, "#ff0000") == [[10, 20, 90, 50], [110, 20, 170, 50]]
    assert measure.boxes(still, "#00ff00") == [[10, 100, 60, 140]] and measure.boxes(still, "#0000ff") == []


# --- the verdict ------------------------------------------------------------------------------------------------

def judged(s, run: str, size: str = TALL, **more) -> dict:
    record = next(out for out in tools.call(s.ws, "context", {"run": run})["outputs"] if out["id"] == out_id(size))
    return tools.call(s.ws, "verdict", {"run": run, "output": record["id"], "seen": record["sha256"], "status": "accepted",
                                        "said": "Lijepo je, samo je logo malo sitan.", **more})


def ready(s) -> str:
    run = made(s, plan(s))
    build(s, run)
    verify(s, run)
    return run


def test_verdict_record_saves_the_persons_words_with_what_they_rated_bound_to_the_hash_of_the_file(shop):
    run = ready(shop)
    ratings = [{"part": "type", "rating": "good"}, {"part": "logo", "rating": "bad", "said": "logo je malo sitan"}]

    out = judged(shop, run, ratings=ratings)

    assert out["ok"], out["errors"]
    path = shop.ws.root / "runs" / run / "out" / f"{out_id(TALL)}.png"
    (kept,) = json.loads((shop.ws.root / "runs" / run / "verdict.json").read_text())["verdicts"]
    assert kept["seen"] == hashlib.sha256(path.read_bytes()).hexdigest() and kept["file"] == f"out/{out_id(TALL)}.png"
    assert (kept["status"], kept["said"], kept["ratings"]) == ("accepted", "Lijepo je, samo je logo malo sitan.", ratings)
    assert kept["how"] == "told" and kept["by"] == "local" and out["verdict"] == kept
    assert out["waits"] == [out_id(WIDE)] and out["next"]["args"]["output"] == out_id(WIDE), "the other size still waits for its verdict"
    done = judged(shop, run, WIDE)
    assert done["steps"]["verdict"] == {"state": "done", "waits_for": []} and done["next"]["who"] == "none"
    assert "at its end" in done["next"]["why"]


@pytest.mark.parametrize("change, kind, field", [
    ({"seen": "0" * 64}, "reference", "seen"),
    ({"output": "p9-nowhere"}, "reference", "output"),
    ({"ratings": [{"part": "logo", "rating": "bad"}]}, "shape", "ratings[0].said"),
    ({"ratings": [{"part": "soundtrack", "rating": "good"}]}, "reference", "ratings[0].part"),
    ({"status": "fine"}, "shape", "status"),
    ({"said": " "}, "shape", "said"),
])
def test_a_verdict_that_nobody_can_stand_behind_is_refused_and_nothing_is_kept(shop, change, kind, field):
    run = ready(shop)

    out = judged(shop, run, **change)

    assert not out["ok"] and [(e["class"], e["field"]) for e in out["errors"]] == [(kind, field)]
    assert not (shop.ws.root / "runs" / run / "verdict.json").exists()


def test_a_file_that_is_built_again_waits_for_a_new_verdict_and_the_old_one_is_kept(shop):
    run = ready(shop)
    old = judged(shop, run)["verdict"]

    check(shop, plan(shop, words=[{"as": "headline", "text": "Still *hot*"}]), run=run)
    build(shop, run)
    verify(shop, run)
    seen = tools.call(shop.ws, "context", {"run": run})

    assert seen["verdicts"] == {} and seen["steps"]["verdict"]["waits_for"] == [out_id(TALL), out_id(WIDE)]
    stale = tools.call(shop.ws, "verdict", {"run": run, "output": out_id(TALL), "seen": old["seen"], "status": "accepted", "said": "da"})
    assert not stale["ok"] and stale["errors"][0]["field"] == "seen", "a verdict on the file as it was is not a verdict on the new one"
    assert files.verdicts(shop.ws, run)["verdicts"] == [old]


def test_the_format_of_a_post_lists_the_parts_that_a_person_can_rate():
    assert data.format(FORMAT)["parts"] and validate.check_formats(ROOT) == []


# --- the renderer adapter -------------------------------------------------------------------------------------------

def test_the_adapter_fails_with_the_fix_when_the_engine_draws_nothing(tmp_path, monkeypatch):
    import subprocess
    monkeypatch.setattr(renderer, "run", lambda args, cwd, timeout=None: subprocess.CompletedProcess(args, 1, stdout="", stderr="no browser"))

    with pytest.raises(renderer.Failed, match="drew 0 of 2 stills: no browser") as failure:
        renderer.stills(tmp_path, [0.25, 0.75], tmp_path / "stills")

    assert renderer.INSTALL in failure.value.fix


def test_a_picture_of_a_plain_format_is_built_as_its_picture_alone(shop):
    """A panel with no layout and no words is its picture at the size: the same page draws it."""
    wordless = next(name for name in data.formats() if (data.format(name).get("words") or {}).get("max") == 0)
    plain = {"version": 1, "kind": "static", "format": wordless, "board": shop.board, "sizes": ["1024x1024"], "items": [
        {"id": "bg", "job": "image", "shape": "1:1", "seen": "A bare wooden table by a window."}, {"id": "p1", "job": "panel", "refs": ["bg"]}]}
    run = made(shop, plan_ := plain)

    out = build(shop, run)
    report = verify(shop, run)

    assert out["ok"] and out["built"] == ["p1-1024x1024"] and plan_["items"][1].get("layout") is None
    (record,) = state(shop, run)["outputs"]
    assert record["fonts"] == [] and record["layout"] is None and record["logo"] is None and record["measure"]["slots"] == {}
    assert list(shop.press.pages[0]["data"]["slots"]) == ["picture"] and report["status"] == "ready"
    assert cv2.imdecode(np.frombuffer((shop.ws.root / "runs" / run / record["file"]).read_bytes(), np.uint8), cv2.IMREAD_COLOR).shape[:2] == (1024, 1024)


# --- what the review of ticket 06 found, each with its test ------------------------------------------------------

def test_nothing_of_a_plan_reaches_the_markup_of_the_page(shop):
    """`language` is a field of the plan: it goes into the page escaped, like every other text."""
    sly = {**plan(shop, sizes=(TALL,)), "language": 'en"><script>fetch("https://elsewhere.example")</script><i a="'}
    run = check(shop, sly)["run"]["id"]

    assert build(shop, run)["ok"]

    page = shop.press.pages[0]["html"]
    assert "<script>fetch(" not in page and 'lang="en&quot;&gt;&lt;script&gt;' in page
    assert "Content-Security-Policy" in page and "default-src 'self'" in page, "and the page loads only what lies beside it"


def test_a_size_that_left_the_plan_is_no_output_any_more_and_next_does_not_turn_in_a_circle(shop):
    run = made(shop, plan(shop))
    build(shop, run)
    assert check(shop, plan(shop, sizes=(TALL,)), run=run)["ok"]

    first = verify(shop, run)
    again = verify(shop, run)

    assert [row["output"] for row in first["rows"]] == [out_id(TALL)] * len(files.CHECKS), "only the frames of the plan are measured"
    assert first["next"]["tool"] == "verdict" == again["next"]["tool"] and first["steps"]["verify"] == {"state": "ready"}
    gone = tools.call(shop.ws, "verdict", {"run": run, "output": out_id(WIDE), "seen": "0" * 64, "status": "accepted", "said": "da"})
    assert not gone["ok"] and gone["errors"][0]["field"] == "output" and gone["errors"][0]["allowed"] == [out_id(TALL)]


def test_a_measured_still_that_is_gone_makes_its_file_stale_and_the_build_draws_it_again(shop):
    run = made(shop, plan(shop, sizes=(TALL,)))
    build(shop, run)
    still = shop.ws.root / "runs" / run / "edit" / f"{out_id(TALL)}.measure.png"
    still.unlink()

    seen = tools.call(shop.ws, "context", {"run": run})
    again = build(shop, run)

    assert seen["outputs"][0]["state"] == "stale" and "measured still" in seen["outputs"][0]["why"] and seen["next"]["tool"] == "render" and seen["next"]["args"]["action"] == "build"
    assert again["built"] == [out_id(TALL)] and still.is_file() and verify(shop, run)["status"] == "ready"


def test_a_finished_file_that_cannot_be_read_fails_its_size_row_and_breaks_nothing(shop):
    run = made(shop, plan(shop, sizes=(WIDE,)))
    build(shop, run)
    (shop.ws.root / "runs" / run / "out" / f"{out_id(WIDE)}.png").write_bytes(b"not a picture")

    out = verify(shop, run)

    assert out["ok"] and out["status"] == "fail" and failed(out) == [(out_id(WIDE), "size"), (out_id(WIDE), "built")], \
        "it cannot be measured, and it is not the file that was built"
    assert [entry["what"] for entry in out["look"]] == [f"p1 at {WIDE}, at its full size"], "no small copy of what cannot be read"


def test_an_svg_gives_its_size_as_a_browser_reads_it():
    both = b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100" viewBox="0 0 100 100"></svg>'

    assert media.svg_size(both) == (200.0, 100.0), "its width and height, when it gives both"
    assert media.svg_size(corekit.LOGO) == (300.0, 100.0), "else its viewBox"
    assert media.svg_size(b'<svg stroke-width="3" viewBox="0 0 40 20"></svg>') == (40.0, 20.0)
    assert media.svg_size(b"<svg></svg>") is None and media.svg_size(b"\x89PNG") is None


def test_a_font_that_stands_in_must_hold_every_letter_or_the_build_is_refused(shop, monkeypatch):
    """The plan was checked against the font that was asked for. When another font is set
    instead, a letter that it lacks would be drawn in a font of the machine: the build stops."""
    display_nearest = data.font(DISPLAY["nearest"])
    letter = next(sign for sign in "→♥Ωλ" if not fonts.lacks(DISPLAY, sign) and fonts.lacks(display_nearest, sign))
    kit = corekit.kit(monkeypatch, shop.tmp / "kit")
    run = made(shop, plan(shop, sizes=(TALL,), words=[{"as": "headline", "text": f"Still warm {letter}"}]))
    (kit / "fonts" / DISPLAY["file"]).unlink()

    def closed(*args, **kwargs):
        raise urllib.error.URLError("the network is closed")
    monkeypatch.setattr(network, "request", closed)

    out = build(shop, run)

    (error,) = out["errors"]
    assert not out["ok"] and error["class"] == "font" and error["got"] == letter
    assert display_nearest["family"] in error["rule"] and DISPLAY["font"] in error["fix"] and shop.press.calls == []
    assert not list((shop.ws.root / "runs" / run).glob("edit/comp-*")) and "outputs" not in state(shop, run)


def test_the_folder_of_a_page_is_removed_also_when_the_engine_fails(shop, monkeypatch):
    import subprocess
    run = made(shop, plan(shop, sizes=(TALL,)))
    answer = shop.press.run
    monkeypatch.setattr(renderer, "run", lambda args, cwd, timeout=None: answer(args, cwd, timeout) if args == ["--version"]
                        else subprocess.CompletedProcess(args, 1, stdout="", stderr="the browser broke"))

    out = build(shop, run)

    assert not out["ok"] and "the browser broke" in out["errors"][0]["got"]
    assert not list((shop.ws.root / "runs" / run / "edit").glob("comp-*")), "no copy of the user's picture and logo stays behind"


def test_the_fonts_are_chosen_once_for_a_whole_build_also_when_the_download_fails(shop, missing, monkeypatch):
    asked = []

    def closed(url):
        asked.append(url)
        raise network.Failed("the network is closed")
    monkeypatch.setattr(network, "fetch", closed)

    out = build(shop, missing.run)

    assert out["ok"] and len(shop.press.calls) == 2 and asked == [CARRY["source"]], "two pages, one try"
    assert network.FETCH_S + renderer.READY_S <= 30, "a call answers within 30 seconds"


@pytest.mark.parametrize("old, new, says", [
    ("color: var(--accent); }", "color: var(--accent); --display: Helvetica; }", "sets `--display`, a token of the page"),
    ("color: var(--accent); }", "color: var(--accent); --ink: var(--paper); }", "sets `--ink`, a token of the page"),
    ("<style>", "<style>\n  @import url(https://fonts.example/css?family=Lobster);", "loads a file (`@import`)"),
    ("font-family: var(--display); font-weight: 700", "font-family: var(--system); font-weight: 700", "names a typeface (`var(--system)`)"),
    ("height: calc(var(--u) * 7)", "height: 57pt", "holds a pixel (`57pt`)"),
    ("color: var(--accent); }", "color: tomato; }", "holds a colour (`tomato`)"),
    ('<div class="op-veil"></div>', '<img src="https://elsewhere.example/pixel.gif" />', "loads a file"),
    ("background: var(--accent);", "background: url(assets/picture.png);", "loads a file (`url(`)"),
])
def test_a_layout_cannot_go_round_its_rules(tmp_path, old, new, says):
    failures = validate.check_layouts(_layout(tmp_path, old, new))

    assert failures and all(says in failure for failure in failures), failures


def test_the_record_of_a_font_is_what_its_file_says():
    """`tools/fonts.py` reads a record's facts from the file itself: the shipped records are those facts."""
    import fonts as shelf_tool

    for name in data.fonts():
        record = data.font(name)
        read = shelf_tool.read(data.KIT / "fonts" / record["file"])
        assert {key: read[key] for key in ("family", "styles", "cap", "covers")} == {key: record[key] for key in ("family", "styles", "cap", "covers")}
    assert shelf_tool.ranges([32, 33, 34, 65, 97, 98]) == ["0020-0022", "0041-0041", "0061-0062"]


def test_the_shelf_tool_fetches_through_the_one_network_adapter(tmp_path, monkeypatch, capsys):
    import fonts as shelf_tool
    shutil.copytree(data.KIT / "fonts", tmp_path / "fonts")
    blob = (tmp_path / "fonts" / CARRY["file"]).read_bytes()
    (tmp_path / "fonts" / CARRY["file"]).unlink()
    monkeypatch.setattr(shelf_tool, "SHELF", tmp_path / "fonts")
    asked = []
    monkeypatch.setattr(network, "fetch", lambda url: asked.append(url) or blob)

    assert shelf_tool.main(["fetch"]) == 0

    assert asked == [CARRY["source"]] and (tmp_path / "fonts" / CARRY["file"]).read_bytes() == blob
    monkeypatch.setattr(network, "fetch", lambda url: blob + b"\x00")
    (tmp_path / "fonts" / CARRY["file"]).unlink()
    assert shelf_tool.main(["fetch", CARRY["font"]]) == 1 and not (tmp_path / "fonts" / CARRY["file"]).exists()
    assert "nothing was kept" in capsys.readouterr().out


def test_the_engines_process_sees_no_token_of_the_package_registry(monkeypatch):
    monkeypatch.setenv("NODE_AUTH_TOKEN", "a-token")
    monkeypatch.setenv("NPM_CONFIG__AUTH", "another")
    monkeypatch.setenv("NODE_OPTIONS", "--require ./anything.js")

    seen = renderer.environment()

    assert not {"NODE_AUTH_TOKEN", "NPM_CONFIG__AUTH", "NODE_OPTIONS"} & set(seen)


def test_the_adapter_reads_the_engines_version_from_its_answer_wherever_it_stands():
    printed = '[log] probe {gpu: "hardware"}\n{\n  "ok": true,\n  "frames": [{"path": "a.png", "time": 0.25}],\n  "_meta": {\n    "version": "0.9.99"\n  }\n}\n'

    assert renderer._version(printed) == "0.9.99" and renderer._version("no answer") == renderer.VERSION


# --- what the plan check refuses before anything is priced (fix 03) ------------------------------------

def test_a_panel_that_shows_a_clip_is_refused_before_any_estimate_and_its_fix_passes(shop):
    """A static post is made of pictures. A `video` item on its panel was priced, paid for, and
    its movie file stood where the picture goes (audit, defect 2)."""
    clip = {"id": "bg-wide", "job": "video", "seconds": 5, "shape": "16:9", "resolution": "480p",
            "shots": [{"seconds": 5, "seen": "A red mug on a table."}]}
    bad = plan(shop, sizes=(WIDE,), refs=["bg-wide"])
    bad["items"] = [clip, bad["items"][2]]

    out = check(shop, bad)

    (error,) = out["errors"]
    assert not out["ok"] and (error["class"], error["field"], error["item"]) == ("format", "items[0].job", "bg-wide")
    assert "p1" in error["fix"] and "`image`" in error["fix"] and error["allowed"] == ["image"]
    assert "estimate" not in out and not (shop.ws.root / "runs").exists() and shop.easel.sent == []
    assert out["next"]["tool"] == "plan" and out["next"]["args"]["action"] == "check", "no step outside the plan repairs it"

    bad["items"][0] = {"id": "bg-wide", "job": "image", "shape": "16:9", "seen": "A red mug on a table."}   # the fix
    assert check(shop, bad)["ok"]


def test_a_size_named_twice_is_refused_with_the_fix_and_the_fix_passes(shop):
    out = check(shop, plan(shop, sizes=(TALL, WIDE, TALL)))

    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"]) == ("shape", "sizes[2]", TALL)
    assert f"Remove the second `{TALL}`" in error["fix"] and not (shop.ws.root / "runs").exists()
    assert check(shop, plan(shop, sizes=(TALL, WIDE)))["ok"]


def test_a_layout_whose_slot_names_a_face_that_the_page_lacks_fails_the_gate_and_the_check(shop, tmp_path, monkeypatch):
    """Such a layout passed the gate and the check, and broke `edit build` with a KeyError."""
    old = '"ask": {"type": "text", "max": 14, "rows": 1, "face": "display"}'
    root = _layout(tmp_path, old, old.replace('"display"', '"poster"'))

    failures = validate.check_layouts(root)
    assert any("`ask`" in failure and "`poster`" in failure for failure in failures), failures

    monkeypatch.setattr(data, "KIT", root / validate.KIT)
    out = check(shop, plan(shop, sizes=(TALL,)))
    (error,) = out["errors"]
    assert (error["class"], error["field"], error["got"]) == ("layout", "items[2].layout", "poster")
    assert all(f"`{token}`" in error["rule"] for token in data.page(data.STILL)["type"])
    assert not (shop.ws.root / "runs").exists()
