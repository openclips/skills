"""Fix 04 of the platform's first slice: a static output's fonts, its 30 seconds and its `verify`.

A new plan reaches the font fallback rule (download once, else the nearest font of the shelf); the
engine's own font report says whether each face was loaded from its file; a logo with live text
is refused; `edit build` answers and ends within 30 seconds while its drawing goes on apart, and
holds the run only for moments; and `verify` fails a finished file or a raw picture whose bytes
are not those that were built. No test starts a browser or reaches the network."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
import time
import urllib.error

import cv2
import numpy as np
import pytest

from adapters import host, network, renderer
from core import cli, data, draw, files, fonts, render_ops, tools, work, workspace
from tests import corekit
from tests.test_core_static import CARRY, DISPLAY, TALL, WIDE, build, check, failed, made, out_id, plan, shop, state, verify  # noqa: F401


def _missing_from_the_start(shop, monkeypatch) -> tuple[str, bytes]:
    """A new plan, checked after the file of the serif went from this machine: its run, and the file's bytes."""
    kit = corekit.kit(monkeypatch, shop.tmp / "kit")
    blob = (kit / "fonts" / CARRY["file"]).read_bytes()
    (kit / "fonts" / CARRY["file"]).unlink()
    return made(shop, plan(shop)), blob


# --- a font that has a record and no file, from a new plan -------------------------------------------------

def test_edit_build_of_a_new_run_downloads_the_missing_font_once_checks_it_and_keeps_it(shop, monkeypatch):
    run, blob = _missing_from_the_start(shop, monkeypatch)
    asked = []
    monkeypatch.setattr(network, "fetch", lambda url: asked.append(url) or blob)

    out = build(shop, run)

    assert out["ok"] and out["built"] == [out_id(TALL), out_id(WIDE)], out["errors"]
    assert asked == [CARRY["source"]], "once, from the source in its record, though two pages are drawn"
    kept = shop.ws.root / fonts.KEPT / CARRY["file"]
    assert hashlib.sha256(kept.read_bytes()).hexdigest() == CARRY["sha256"]
    assert not [w for w in out["warnings"] if "is not set" in w]
    assert {font["font"] for font in state(shop, run)["outputs"][0]["fonts"]} == {DISPLAY["font"], CARRY["font"]}


@pytest.mark.parametrize("fetch, says", [
    ("closed", "could not be downloaded"),
    ("other bytes", "does not have the checksum of its record"),
])
def test_a_new_run_whose_font_cannot_be_downloaded_sets_the_nearest_font_warns_with_both_names_and_records_it(shop, monkeypatch, fetch, says):
    run, blob = _missing_from_the_start(shop, monkeypatch)
    if fetch == "closed":
        monkeypatch.setattr(network, "request", lambda *a, **k: (_ for _ in ()).throw(urllib.error.URLError("the network is closed")))
    else:
        monkeypatch.setattr(network, "fetch", lambda url: blob + b"\x00")

    out = build(shop, run)

    assert out["ok"] and out["built"] == [out_id(TALL), out_id(WIDE)], out["errors"]
    nearest = data.font(CARRY["nearest"])
    (warning,) = [w for w in out["warnings"] if "is not set" in w]
    assert says in warning and all(name in warning for name in (CARRY["family"], CARRY["font"], nearest["family"], nearest["font"]))
    carried = next(font for font in state(shop, run)["outputs"][0]["fonts"] if font["as"] == "carry")
    assert (carried["font"], carried["stands_for"]) == (nearest["font"], CARRY["font"]), "the record names the font that was drawn"
    assert not (shop.ws.root / fonts.KEPT / CARRY["file"]).exists()


# --- the engine's own word on each face ---------------------------------------------------------------------

def test_the_engine_reports_on_each_face_that_the_page_names_and_a_loaded_one_passes(shop):
    run = made(shop, plan(shop, sizes=(TALL,)))

    out = build(shop, run)

    assert out["ok"] and out["engine"] == {"engine": renderer.ENGINE, "version": renderer.VERSION}
    (call,) = shop.press.calls
    assert call[call.index("--at") + 1] == "0.25,0.75,0.95", "the frame, its measured still and its font report"
    (page,) = shop.press.pages
    assert [face["family"] for face in page["data"]["faces"]] == [DISPLAY["family"], CARRY["family"]]


def test_a_face_that_fell_back_to_a_font_of_the_machine_fails_the_build_with_the_fonts_name(shop):
    run = made(shop, plan(shop, sizes=(TALL,)))
    shop.press.fault = "fallback"

    out = build(shop, run)

    (error,) = out["errors"]
    assert not out["ok"] and (error["class"], error["field"]) == ("font", f"fonts.{DISPLAY['font']}")
    assert DISPLAY["family"] in error["got"] and "failed to load" in error["got"] and "font of the machine" in error["fix"]
    assert "outputs" not in state(shop, run) and not list((shop.ws.root / "runs" / run / "out").glob("*")), "nothing of it is kept"
    assert files.drawing(shop.ws, run)["state"] == "failed"


def test_the_record_of_a_finished_file_lists_only_the_fonts_that_set_a_word_in_it(shop):
    run = made(shop, plan(shop, sizes=(TALL,), words=[{"as": "headline", "text": "Still warm"}, {"as": "ask", "text": "Come in"}]))

    assert build(shop, run)["ok"]

    (record,) = state(shop, run)["outputs"]
    assert [(font["font"], font["as"]) for font in record["fonts"]] == [(DISPLAY["font"], "display")], "no word is carried"
    (page,) = shop.press.pages
    assert [face["family"] for face in page["data"]["faces"]] == [DISPLAY["family"]] and CARRY["family"] not in page["html"]
    assert sorted(name for name in page["files"] if name.startswith("fonts/")) == [f"fonts/{DISPLAY['file']}"]


# --- a logo that holds live text ---------------------------------------------------------------------------------

LIVE = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100"><rect width="300" height="100" fill="#d33"/>' \
       b'<text x="10" y="60" font-family="Helvetica">Corner</text></svg>'


def test_a_logo_that_holds_live_text_is_refused_when_it_is_kept_with_the_fix(shop):
    out = tools.call(shop.ws, "cast", {"action": "keep", "board": shop.board, "asset": "wordmark", "file": corekit.put(shop.tmp / "in", "mark.svg", LIVE),
                                       "name": "The word mark", "what": "the name in red", "rights": "mine"})

    (error,) = out["errors"]
    assert not out["ok"] and (error["class"], error["field"]) == ("file", "file") and "font of the machine" in error["rule"]
    assert "outlines" in error["fix"] and "PNG" in error["fix"]
    assert not (shop.ws.root / "boards" / shop.board / "assets" / "wordmark").exists()
    outlined = LIVE.replace(b'<text x="10" y="60" font-family="Helvetica">Corner</text>', b'<path d="M10 60h40v-30h-40z"/>')
    assert tools.call(shop.ws, "cast", {"action": "keep", "board": shop.board, "asset": "wordmark", "file": corekit.put(shop.tmp / "in", "out.svg", outlined),
                                        "name": "The word mark", "what": "the name in red", "rights": "mine"})["ok"]


def test_a_logo_with_live_text_that_was_kept_before_the_rule_is_refused_at_the_plan_check(shop, monkeypatch):
    from core import media, status
    with monkeypatch.context() as before:   # as `cast keep` was before 2026-11-26 (raw SVG stored directly)
        before.setattr(media, "svg_text", lambda blob: False)
        assert tools.call(shop.ws, "cast", {"action": "keep", "board": shop.board, "asset": "wordmark", "file": corekit.put(shop.tmp / "in", "mark.svg", LIVE),
                                            "name": "The word mark", "what": "the name", "rights": "mine"})["ok"]
    asset_rec = files.asset(shop.ws, shop.board, "wordmark")
    legacy_asset = {k: v for k, v in asset_rec.items() if k not in ("svg_file", "svg_sha256")}
    legacy_asset.update({"file": asset_rec["svg_file"], "sha256": asset_rec["svg_sha256"]})
    files.save_asset(shop.ws, shop.board, legacy_asset)
    board_rec = files.board(shop.ws, shop.board)
    board_rec["decisions"][-1]["seen"] = status.exact_seen(shop.ws, shop.board, legacy_asset)
    board_rec["decisions"][-1]["file"] = shop.ws.rel(files.exact_file(shop.ws, shop.board, legacy_asset))
    files.save_board(shop.ws, board_rec)

    out = check(shop, plan(shop, assets=["wordmark"]))

    (error,) = out["errors"]
    assert not out["ok"] and (error["field"], error["got"]) == ("items[2].assets[0]", "wordmark") and "outlines" in error["fix"]
    assert media.svg_text(LIVE) and not media.svg_text(corekit.LOGO) and media.svg_text(b"<svg><svg:text>a</svg:text></svg>")
    assert not media.svg_text(b"<svg><!-- <text>a</text> --></svg>"), "a comment sets no letter"


# --- 30 seconds, and the run's lease ------------------------------------------------------------------------------

@pytest.fixture
def slow(monkeypatch):
    """A renderer whose drawing waits until the test lets it go: a render that takes five minutes."""
    gate, drawn = threading.Event(), []
    original = renderer.run

    def run(args, cwd, timeout=None):
        if args[0] == "snapshot":
            assert gate.wait(300), "the test let the drawing go"
            drawn.append(args)
        return original(args, cwd, timeout)
    monkeypatch.setattr(renderer, "run", run)
    yield gate, drawn
    gate.set()


def test_edit_build_from_the_command_line_ends_within_30_seconds_while_the_drawing_takes_five_minutes(shop, monkeypatch, slow, capsys):
    gate, drawn = slow
    run = made(shop, plan(shop))
    started = []
    monkeypatch.setattr(host.Local, "spawn", lambda self, job: started.append(job))   # the child process, which the test plays
    monkeypatch.setattr(render_ops, "WAIT_S", 1.0)   # the call's wait, made short; it is 25 seconds
    words = ["--workspace", str(shop.ws.root), "render", "--action", "build", "--run", run]
    threads = threading.active_count()

    began = time.monotonic()
    code = cli.main(words)
    took = time.monotonic() - began
    said = json.loads(capsys.readouterr().out)

    assert code == 0 and took < render_ops.WAIT_S + 2 < 30 and said["did"] == "render build: the drawing is on its way; nothing is finished yet"
    assert said["next"]["tool"] == "render" and said["next"]["args"]["action"] == "build" and started == [draw.work(run)]
    assert threading.active_count() == threads, "nothing of the drawing runs in the process of the command line, so it ends"

    child = threading.Thread(target=work.main, args=(["--workspace", str(shop.ws.root), draw.work(run)],))
    child.start()   # the child process: it draws for as long as the drawing takes
    while not files.drawing(shop.ws, run)["taken"]:
        time.sleep(0.01)
    began = time.monotonic()
    assert cli.main(words) == 0 and time.monotonic() - began < render_ops.WAIT_S + 2
    again = json.loads(capsys.readouterr().out)
    assert again["did"].endswith("on its way; nothing is finished yet") and started == [draw.work(run)], "no second drawing"

    gate.set()
    child.join(30)
    assert cli.main(words) == 0
    done = json.loads(capsys.readouterr().out)
    assert done["did"].startswith(f"render build: {renderer.ENGINE} {renderer.VERSION} drew 2 file(s)") and len(drawn) == 2
    assert cli.main(words) == 0 and json.loads(capsys.readouterr().out)["built"] == [], "its end is given once"


def test_the_laptop_starts_the_drawing_as_a_child_process_of_its_own(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: seen.update(args=args, **kw))

    corekit.Laptop(tmp_path).spawn(draw.work("r_1a2b3c4d"))

    assert seen["args"] == [sys.executable, "-m", "core.work", "--workspace", str(tmp_path.resolve()), "draw-r_1a2b3c4d"]
    assert seen["start_new_session"] is True and seen["stdin"] == subprocess.DEVNULL
    # the engine watches the processes above it, and gives up its work when the call has ended
    monkeypatch.setenv("HYPERFRAMES_RENDER_DETACHED", seen["env"]["HYPERFRAMES_RENDER_DETACHED"])
    assert renderer.environment()["HYPERFRAMES_RENDER_DETACHED"] == "1"
    assert draw.of("draw-r_1a2b3c4d") == "r_1a2b3c4d" and draw.of("j_1a2b3c4d") is None and draw.of("draw-../x") is None


def test_no_call_holds_a_run_for_longer_than_its_lease_while_the_drawing_takes_long(shop, monkeypatch, slow):
    gate, drawn = slow
    run = made(shop, plan(shop))
    shop.ws.host.apart = True   # the drawing runs beside the calls, as the laptop's child process does
    monkeypatch.setattr(render_ops, "WAIT_S", 0.5)
    holds, lease = [], shop.ws.host.lease

    def timed(name, seconds, wait=None):
        held = lease(name, seconds, wait)
        if held is None:
            return None
        began, release = time.monotonic(), held.release
        held.release = lambda: (holds.append((name, time.monotonic() - began)), release())[1]
        return held
    monkeypatch.setattr(shop.ws.host, "lease", timed)

    first = build(shop, run)
    assert first["did"] == "render build: the drawing is on its way; nothing is finished yet"
    began = time.monotonic()
    while time.monotonic() - began < 2.0:   # the drawing goes on; every other call can hold the run
        assert tools.call(shop.ws, "context", {"run": run})["ok"]
        assert tools.call(shop.ws, "plan", {"action": "check", "plan": plan(shop), "run": run})["ok"]
        held = lease(f"runs/{run}", workspace.LEASE_S, wait=0)
        assert held is not None, "the run is free while the engine draws"
        held.release()
    assert build(shop, run)["did"].endswith("on its way; nothing is finished yet") and drawn == []
    gate.set()
    for thread in shop.ws.host.drawers:
        thread.join(30)
    done = build(shop, run)

    assert done["ok"] and done["built"] == [out_id(TALL), out_id(WIDE)] and len(drawn) == 2
    runs_held = [seconds for name, seconds in holds if name == f"runs/{run}"]
    assert runs_held and max(runs_held) < 2.0 < workspace.LEASE_S, "the run is held for moments, never for the drawing"
    assert len(shop.ws.host.drawn) == 1, "one drawing, though the call was made three times"


def test_a_drawing_whose_worker_died_is_asked_for_again_by_the_next_call(shop, monkeypatch):
    run = made(shop, plan(shop, sizes=(TALL,)))
    monkeypatch.setattr(render_ops, "WAIT_S", 0.2)
    shop.ws.host.drawing = False   # the worker was killed before it took the drawing up

    first = build(shop, run)
    assert first["did"].endswith("on its way; nothing is finished yet") and files.drawing(shop.ws, run)["taken"] == ""
    assert build(shop, run)["did"].endswith("on its way; nothing is finished yet") and len(shop.ws.host.drawn) == 1, \
        "while a worker may still be on its way, no second one is started"
    monkeypatch.setattr(draw, "GRACE_S", 0.0)
    shop.ws.host.drawing = True

    out = build(shop, run)

    assert out["ok"] and out["built"] == [out_id(TALL)] and len(shop.ws.host.drawn) == 2


# --- verify measures the file that was built ------------------------------------------------------------------

def test_a_finished_file_replaced_by_another_picture_of_the_same_size_fails_its_built_row_and_no_other(shop):
    run = made(shop, plan(shop, sizes=(WIDE,)))
    build(shop, run)
    path = shop.ws.root / "runs" / run / "out" / f"{out_id(WIDE)}.png"
    width, height = data.size(WIDE)["px"]
    path.write_bytes(cv2.imencode(".png", np.full((height, width, 3), 128, np.uint8))[1].tobytes())   # a grey picture

    out = verify(shop, run)

    assert out["ok"] and out["status"] == "fail" and failed(out) == [(out_id(WIDE), "built")]
    (bad,) = [row for row in out["rows"] if row["status"] == "fail"]
    assert "not the file that `render` (`action: build`) drew" in bad["fix"] and bad["limit"].endswith(state(shop, run)["outputs"][0]["sha256"][:12])
    said = tools.call(shop.ws, "verdict", {"run": run, "output": out_id(WIDE), "seen": hashlib.sha256(path.read_bytes()).hexdigest(),
                                           "status": "accepted", "said": "da"})
    assert not said["ok"] and said["errors"][0]["field"] == "output", "nobody's verdict is kept on a file that nothing built"
    assert files.verdicts(shop.ws, run)["verdicts"] == []


def test_a_raw_picture_whose_bytes_changed_after_its_row_fails_its_picture_row_and_no_other(shop):
    run = made(shop, plan(shop, sizes=(WIDE,)))
    build(shop, run)
    (record,) = state(shop, run)["outputs"]
    raw = shop.ws.root / "runs" / run / record["picture"]["file"]
    raw.write_bytes(raw.read_bytes() + b"\x00")

    out = verify(shop, run)

    assert out["ok"] and out["status"] == "fail" and failed(out) == [(out_id(WIDE), "picture")]
    (bad,) = [row for row in out["rows"] if row["status"] == "fail"]
    assert record["picture"]["file"] in bad["got"] and "changed after its row was written" in bad["fix"]


def test_edit_build_refuses_to_draw_a_raw_picture_whose_bytes_are_not_those_of_its_row(shop):
    run = made(shop, plan(shop, sizes=(TALL,)))
    (row,) = [row for row in files.manifest(shop.ws, run)["rows"] if row["item"] == "bg-tall"]
    raw = shop.ws.root / "runs" / run / row["file"]
    raw.write_bytes(corekit.png((1, 2, 3), 16))

    out = build(shop, run)

    (error,) = out["errors"]
    assert not out["ok"] and (error["class"], error["field"]) == ("file", "bg-tall") and row["sha256"][:12] in error["fix"]
    assert shop.press.calls == [] and "outputs" not in state(shop, run)


def test_a_frame_drawn_from_a_plan_that_changed_while_it_was_drawn_is_not_kept(shop, monkeypatch, slow):
    gate, drawn = slow
    run = made(shop, plan(shop, sizes=(TALL,)))
    shop.ws.host.apart = True
    monkeypatch.setattr(render_ops, "WAIT_S", 0.3)
    assert build(shop, run)["did"].endswith("on its way; nothing is finished yet")
    while not files.drawing(shop.ws, run)["taken"]:
        time.sleep(0.01)
    assert check(shop, plan(shop, sizes=(TALL,), words=[{"as": "headline", "text": "Still *hot*"}]), run=run)["ok"]   # while it draws

    gate.set()
    for thread in shop.ws.host.drawers:
        thread.join(30)
    first = build(shop, run)
    shop.ws.host.apart = False
    second = build(shop, run)

    assert first["ok"] and first["built"] == [] and any("changed while it was drawn" in w for w in first["warnings"])
    assert second["built"] == [out_id(TALL)] and "Still *hot*" in json.dumps(shop.press.pages[-1]["data"])


def test_a_frame_drawn_with_a_stand_in_is_built_until_the_fonts_file_is_back_and_then_drawn_again(shop, monkeypatch):
    run, blob = _missing_from_the_start(shop, monkeypatch)
    asked = []

    def closed(url):
        asked.append(url)
        raise network.Failed("the network is closed")
    monkeypatch.setattr(network, "fetch", closed)
    assert build(shop, run)["built"] == [out_id(TALL), out_id(WIDE)] and asked == [CARRY["source"]]

    again = build(shop, run)
    assert again["built"] == [] and asked == [CARRY["source"]] and len(shop.ws.host.drawn) == 1, \
        "the download was tried once: a later call starts no worker for it"
    assert any("is not set" in w for w in again["warnings"]), "and still says which font stands in"

    (shop.ws.root / fonts.KEPT).mkdir(exist_ok=True)
    (shop.ws.root / fonts.KEPT / CARRY["file"]).write_bytes(blob)   # the font's file is back on this machine
    back = build(shop, run)

    assert back["built"] == [out_id(TALL), out_id(WIDE)] and not [w for w in back["warnings"] if "is not set" in w]
    assert {font["font"] for font in state(shop, run)["outputs"][0]["fonts"]} == {DISPLAY["font"], CARRY["font"]}
