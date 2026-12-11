"""The static page drawn by the real engine. No other test starts a browser: the fitting of the
words and the flat bars of the measured still are code of the page, and only the engine runs it.

It is off unless a person asks for it, because it needs Node.js and the engine on the machine:

    OPENCLIPS_REAL_ENGINE=1 .venv/bin/python -m pytest -q tests/test_core_static_real.py

It is free and sends nothing out: no model is asked, and the panels are built on a bare ground.
A build that passes also passed the page's font report: the engine said of every face that the
page names that it was loaded from its file (`core/draw.py`)."""
from __future__ import annotations

import os

import pytest

from adapters import renderer
from core import data, frames, media, tools
from tests import corekit

REAL = (renderer.run, renderer.node)   # the adapter's own, before `tests/conftest.py` closes them for a test
pytestmark = pytest.mark.skipif(os.environ.get("OPENCLIPS_REAL_ENGINE") != "1",
                                reason="set OPENCLIPS_REAL_ENGINE=1 to draw with the real engine")
SIZES = ["instagram/reel", "youtube/thumbnail"]
WIDE = "youtube/thumbnail"
# The shipped format of a one-panel post: a format of the platform of the kind `static`, with parts that a person rates.
POST = "social-post"


@pytest.fixture
def drawn(tmp_path, monkeypatch):
    """A board with a logo, and a call that checks a plan, builds it with the real engine and measures it."""
    monkeypatch.setattr(renderer, "run", REAL[0])
    monkeypatch.setattr(renderer, "node", REAL[1])
    corekit.easel(monkeypatch, tmp_path / "registry", corekit.SHAPES)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Corner café"})["board"]["id"]
    tools.call(ws, "cast", {"action": "keep", "board": board, "asset": "logo", "file": corekit.put(tmp_path / "in", "logo.svg", corekit.LOGO),
                            "name": "The mark", "what": "a red bar", "rights": "mine"})

    def go(headline: str, ask: str) -> tuple[dict, dict]:
        plan = {"version": 1, "kind": "static", "format": POST, "board": board,
                "sizes": SIZES, "items": [
                    {"id": "bg-tall", "job": "image", "shape": "9:16", "seen": "A red mug on a table."},
                    {"id": "bg-wide", "job": "image", "shape": "16:9", "seen": "A red mug on a table."},
                    {"id": "p1", "job": "panel", "layout": "over-picture", "refs": ["bg-tall", "bg-wide"], "assets": ["logo"],
                     "words": [{"as": "headline", "text": headline}, {"as": "ask", "text": ask}]}]}
        checked = tools.call(ws, "plan", {"action": "check", "plan": plan})
        assert checked["ok"], checked["errors"]
        built = tools.call(ws, "render", {"action": "build", "run": checked["run"]["id"]})
        assert built["ok"], built["errors"]
        return built, tools.call(ws, "render", {"action": "verify", "run": checked["run"]["id"]})
    return ws, go


def test_the_real_engine_draws_each_size_at_its_pixels_with_the_words_fitted_inside_the_safe_box(drawn):
    ws, go = drawn

    built, report = go("Still *warm*", "Come in")

    assert report["status"] == "ready", [row for row in report["rows"] if row["status"] == "fail"]
    assert built["engine"] == {"engine": renderer.ENGINE, "version": renderer.VERSION}
    assert built["did"].startswith(f"render build: {renderer.ENGINE} {renderer.VERSION} drew {len(SIZES)} file(s)"), \
        "the answer names what was run; and the engine's font report said that every face was loaded from its file"
    for out in built["outputs"]:
        assert (out["engine"], out["version"], out["state"]) == (renderer.ENGINE, renderer.VERSION, "built")
        assert media.size((ws.root / out["file"]).read_bytes()) == tuple(data.size(out["size"])["px"])
    typed = {row["output"]: row["got"] for row in report["rows"] if row["check"] == "type"}
    assert all("px high" in got for got in typed.values()), "the capitals of every word were found in the measured still"
    logos = [row["got"] for row in report["rows"] if row["check"] == "logo"]
    assert all(got.startswith("the board's own file") for got in logos), "the logo stands in the shape of its file"


def test_the_real_engine_shows_words_that_do_not_fit_and_verify_fails_their_row(drawn):
    """An ask that is too long for the wide size at its smallest type: the page does not set it
    smaller than the size allows, so it leaves its room, and the measured still shows it."""
    _, go = drawn

    _, report = go("Still *warm*", "Play tonight")

    wide = f"p1-{WIDE.replace('/', '-')}"
    assert report["status"] == "fail" and [(row["output"], row["check"]) for row in report["rows"] if row["status"] == "fail"] == [(wide, "safe")]


def test_the_real_engine_reports_a_face_that_did_not_load_from_its_file_and_the_build_fails(drawn, monkeypatch):
    """The font report of the real page: a face whose file is not beside the page is set in a font
    of the machine, the browser says so, and `edit build` refuses the frame with the font's name."""
    ws, go = drawn
    page = frames.page

    def lost(frame, colours, faces, picture, logo):   # the display face points at a file that is not there
        display = faces["display"]["file"]
        return page(frame, colours, faces, picture, logo).replace(f'url("fonts/{display}")', 'url("fonts/gone.ttf")')
    monkeypatch.setattr(frames, "page", lost)

    with pytest.raises(AssertionError) as no:
        go("Still *warm*", "Come in")

    display = data.font(data.page(data.STILL)["type"]["display"])
    assert f"'field': 'fonts.{display['font']}'" in str(no.value) and display["family"] in str(no.value)
    assert not list((ws.root / "runs").glob("*/out/*.png")), "nothing of the frame is kept"
