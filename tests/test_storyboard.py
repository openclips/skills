"""The storyboard: a page of the film before it is made, one row for each spoken line, and what a note may change."""
from __future__ import annotations

import re
import shutil

import cv2
import numpy as np
import pytest

from core import render_ops, storyboard, tools
from tests.test_own_recording import CLIP, clip, studio  # noqa: F401  (the Account with a recording in it)


def said(*lines: tuple[str, float, float]) -> list[dict]:
    out = []
    for line, start, end in lines:
        words = line.split()
        step = (end - start) / len(words)
        out += [{"word": w, "start": round(start + i * step, 3), "end": round(start + (i + 1) * step, 3)} for i, w in enumerate(words)]
    return out


def film(seconds: float, *, visuals=(), beats=(), sfx=(), parts=(), **tracks) -> dict:
    return {"duration_s": seconds, "canvas": {"width": 1080, "height": 1920, "fps": 30}, "recording": [{"at": at} for at in parts],
            "tracks": {"visuals": list(visuals), "beats": list(beats), "audio": {"sfx": list(sfx)}, **tracks}}


ME = {"id": "me", "kind": "video", "recording": True, "source": "a.mp4", "framing": {"shape": "full"}, "start": 0.0, "end": 9.0}


def lines(tl: dict, words: list[dict]) -> list[tuple[float, float, str]]:
    return [(r["start_s"], r["end_s"], r["said"]) for r in storyboard.rows(tl, words)]


def test_a_row_is_a_sentence_and_very_short_ones_stand_together():
    words = said(("I counted the emails again.", 0.1, 2.0), ("Forty on Monday.", 2.1, 3.0), ("Twelve on Friday.", 3.1, 4.0), ("Try it this week.", 4.2, 5.0))
    assert lines(film(5.2), words) == [(0.0, 2.1, "I counted the emails again."), (2.1, 4.2, "Forty on Monday. Twelve on Friday."),
                                       (4.2, 5.2, "Try it this week.")]


def test_a_transcript_without_full_stops_is_broken_where_the_recording_was_cut():
    words = said(("what happens when you ask for more", 0.0, 2.0), ("it gets better every time", 2.05, 3.5))
    assert [text for _, _, text in lines(film(3.6, parts=(0.0, 2.02)), words)] == ["what happens when you ask for more", "it gets better every time"]
    long = said((" ".join(f"w{i}" for i in range(30)), 0.0, 10.0))
    assert [len(text.split()) for _, _, text in lines(film(10.0), long)] == [15, 15]


def test_a_long_sentence_is_parted_at_a_comma_and_leaves_no_crumbs():
    heard = said(("That made us think about the challenges that we face, which maybe other growing communities have also experienced before.", 0.0, 8.0),
                 ("Please provide your feedback at the end.", 8.3, 11.0))
    assert [text for _, _, text in lines(film(11.0), heard)] == [
        "That made us think about the challenges that we face,", "which maybe other growing communities have also experienced before.",
        "Please provide your feedback at the end."]


def test_a_row_says_which_seconds_the_plan_counts():
    cuts = [{"src_in": 3.0, "src_out": 5.0, "at": 0.0}, {"src_in": 7.0, "src_out": 9.0, "at": 2.0}]
    tl = film(4.0, visuals=[ME]) | {"tight_cuts": cuts}
    heard = said(("The first sentence is here.", 0.0, 1.9), ("The second sentence is here.", 2.0, 3.9))
    assert [r["edit_s"] for r in storyboard.rows(tl, heard)] == [[3.0, 5.0], [7.0, 9.0]]
    assert [r["edit_s"] for r in storyboard.rows(film(4.0, visuals=[ME]), heard)] == [[0.0, 2.0], [2.0, 4.0]]


def test_speech_that_was_not_written_down_is_named_as_such():
    board = storyboard.rows(film(6.0, visuals=[ME]), said(("One full sentence is here.", 0.0, 2.0)), [(2.4, 5.8)])
    assert [(r["said"], r.get("unread")) for r in board] == [("One full sentence is here.", None), ("", True)]
    assert "Somebody speaks here" in storyboard.page("x", film(6.0), board, {}, takes=[], changed=[], uncut_s=None)


def test_a_long_silence_and_a_film_without_words_have_rows_too():
    card = {"enabled": True, "start": 4.0, "duration_s": 2.5, "headline": "Try it", "cta": "Start"}
    rows = storyboard.rows(film(6.5, visuals=[ME], end_card=card), said(("One full sentence is here.", 1.5, 3.9)))
    assert [(r["start_s"], r["said"]) for r in rows] == [(0.0, ""), (1.5, "One full sentence is here."), (3.9, "")]
    assert rows[-1]["on_screen"][-1] == {"what": "Closing screen", "text": "Try it / Start"}
    beats = [{"id": n, "widget": "glass-title", "widget_vars": {"title": n, "mode": "calm"}, "start": s, "end": e} for n, s, e in (("a", 0.0, 2.0), ("b", 2.0, 4.0))]
    silent = storyboard.rows(film(4.0, beats=beats), [])
    assert [(r["start_s"], r["on_screen"]) for r in silent] == [(0.0, [{"what": "Graphic", "text": "a"}]), (2.0, [{"what": "Graphic", "text": "b"}])]


ONE_MOVE = '<div data-step hidden><i id="wall-a">Closed</i><i id="wall-b">Back in May</i></div><p id="wall-c">Open &amp; warm</p><script>const x = "<p>not this</p>"</script>'
WALL = {"id": "wall", "scene": "scenes/wall.html", "start": 0.0, "end": 10.0, "screens": [
    {"id": "sign", "rests": [1.0, 2.0], "shows": {"wall-a": [1, 1, 9, 9]}}, {"id": "note", "rests": [4.0, 6.0], "shows": {"wall-a": None, "wall-b": None}}, {"id": "door", "rests": [8.0, 10.0], "shows": {"wall-c": None}}]}


def test_a_scene_that_never_cuts_has_a_row_for_each_of_its_screens():
    tl = film(10.0, beats=[WALL], sfx=[{"kind": "tap-1", "at": 0.5}, {"kind": "whoosh-1", "at": 7.0}])
    board = storyboard.rows(tl, [], pages={"scenes/wall.html": ONE_MOVE})
    assert [(r["start_s"], r["end_s"], r["still_s"]) for r in board] == [(0.0, 2.0, 1.5), (2.0, 6.0, 5.0), (6.0, 10.0, 9.0)]     # each picture where its screen rests
    assert [r["on_screen"] for r in board] == [[{"what": "Scene wall", "text": words}] for words in ("Closed", "Closed / Back in May", "Open & warm")]
    assert [[s["what"] for s in r["sounds"]] for r in board] == [["tap"], [], ["whoosh"]]
    other = storyboard.rows(tl, [], pages={"scenes/wall.html": ONE_MOVE.replace("Back in May", "Back in June")})
    assert [a["is"] == b["is"] for a, b in zip(board, other)] == [True, False, True]     # only its own row changed
    spoken = storyboard.rows(tl, said(("The sign says that we are closed.", 0.0, 1.9), ("And now the door is open.", 6.1, 9.5)), pages={"scenes/wall.html": ONE_MOVE})
    assert [r["on_screen"][0]["text"] for r in spoken] == ["Closed", "Closed / Back in May", "Open & warm"]


def test_a_scene_shows_the_words_of_its_page():
    beats = [{"id": "a", "scene": "scenes/a.html", "start": 0.0, "end": 4.0}]
    (row,) = storyboard.rows(film(4.0, beats=beats), [], pages={"scenes/a.html": ONE_MOVE})
    assert row["on_screen"] == [{"what": "Scene a", "text": "Closed / Back in May / Open & warm"}]


def test_the_person_of_a_wide_film_is_named_where_they_stand():
    tl = film(9.0, end_card={"enabled": True, "mode": "sheet", "start": 8.0, "duration_s": 1.0, "headline": "Bye"})
    tl |= {"canvas": {"width": 1920, "height": 1080, "fps": 30}, "presenter": {"source": "me.mp4", "framing": [
        {"start": 2.0, "end": 4.0, "presenter": "full"}, {"start": 4.0, "end": 6.0, "presenter": "off"}]}}
    words = said(*((f"Here is sentence number {n}.", n * 2.0, n * 2.0 + 1.9) for n in range(4)), ("And one that is last.", 8.0, 8.9))
    assert [[x["what"] for x in r["on_screen"]] for r in storyboard.rows(tl, words)] == [
        ["The presenter, on the right"], ["The presenter, filling the screen"], [], ["The presenter, on the right"], ["Closing screen"]]
    tl["recording"] = [{"at": 0.0}]
    assert storyboard.rows(tl, words)[0]["on_screen"][0]["what"] == "Your recording, on the right"


def test_the_still_shows_a_graphic_that_has_settled_and_not_one_that_has_left():
    words = said(("A sentence that lasts for a while.", 0.0, 6.0))
    late = {"id": "n", "device": "stat", "headline": "17", "start": 3.0, "end": 6.0}
    brief = {**late, "end": 3.8}
    assert storyboard.rows(film(6.0, visuals=[ME], beats=[late]), words)[0]["still_s"] == pytest.approx(3.9)
    assert storyboard.rows(film(6.0, visuals=[ME], beats=[brief]), words)[0]["still_s"] < 3.8


def test_a_row_that_only_moved_is_the_same_row():
    words = said(("The first sentence is here.", 0.0, 2.0), ("The second sentence is here.", 2.1, 4.0))
    beat = {"id": "n", "device": "stat", "headline": "17", "start": 2.5, "end": 4.0}
    before = storyboard.rows(film(4.0, visuals=[ME], beats=[beat]), words)
    later = [{**w, "start": w["start"] + (1.0 if w["start"] >= 2.1 else 0.0), "end": w["end"] + (1.0 if w["start"] >= 2.1 else 0.0)} for w in words]
    moved = storyboard.rows(film(5.0, visuals=[ME], beats=[{**beat, "start": 3.5, "end": 5.0}]), later)
    assert before[1]["is"] == moved[-1]["is"]
    edited = storyboard.rows(film(4.0, visuals=[ME], beats=[{**beat, "headline": "18"}]), words)
    assert [a["is"] == b["is"] for a, b in zip(before, edited)] == [True, False]


def test_the_page_holds_its_pictures_loads_nothing_and_escapes_what_a_person_wrote():
    tl = film(3.0, visuals=[{**ME, "recording": False, "source": "inbox/<b>x</b>.mp4"}])
    words = said(("<script>alert(1)</script> is & stays text here.", 0.0, 2.9))
    board = storyboard.rows(tl, words)
    html = storyboard.page("A \"quoted\" <name>", tl, board, {1: "data:image/jpeg;base64,AAAA"}, changed=[1], uncut_s=9.0,
                           takes=[{"at_s": 0.0, "kept": [{"filmed_s": 4.2, "said": "x"}],
                                   "left_out": [{"filmed_s": 1.0, "said": "a <i>"}, {"filmed_s": 2.5, "said": "b"}]}])
    assert "<script>alert" not in html and "&lt;script&gt;alert(1)&lt;/script&gt; is &amp; stays" in html
    assert "<b>x" not in html and "&lt;name&gt;" in html
    assert not re.search(r"(src|href)=\"(?!data:)", html) and "default-src 'none'" in html and "http" not in html.replace("http-equiv", "")
    assert "You said this 3 times. The video has the one at 0:04.2" in html and "leaves out:<br>0:01.0 <q>a &lt;i&gt;</q><br>0:02.5 <q>b</q>" in html
    assert 'data-row="1"' in html and "Changed" in html


@pytest.fixture
def stills(monkeypatch):
    """Each start of the engine for stills, as the seconds it was asked for; the pictures are made up."""
    asked: list[list[float]] = []

    def snap(tl, work_dir, out_dir, *, at, **kwargs):
        asked.append(at)
        out_dir.mkdir(parents=True, exist_ok=True)
        made = [out_dir / f"{i:03d}.png" for i in range(len(at))]
        for path in made:
            cv2.imwrite(str(path), np.full((1920, 1080, 3), 90, np.uint8))
        return {"engine": "hyperframes", "version": "1", "files": [str(p) for p in made]}

    monkeypatch.setattr(render_ops.video_engine, "snapshot_timeline", snap)
    return asked


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_a_run_gives_the_page_and_asks_the_person_and_marks_what_a_note_changed(studio, stills):  # noqa: F811
    edit = {"presenter": {"source": CLIP}, "tight_cut": True, "pause_max_s": 0.2,
            "beats": [{"id": "n", "device": "stat", "placement": "top", "start": 7.6, "end": 9.0, "headline": "17 notes"}]}
    checked = studio.plan(edit)
    run = checked["run"]["id"]

    def board(**inspect):
        return tools.call(studio.ws, "render", {"account": studio.acc, "run": run, "action": "snapshot", "inspect": inspect or {"storyboard": True}})

    first = board()
    assert first["ok"], first["errors"]
    (told,) = first["storyboard"]
    assert [r["said"] for r in told["rows"]] == ["What happens when you ask for more", "It gets better every time"] and told["changed"] == []
    assert stills == [[r["still_s"] for r in told["rows"]]]
    html = studio.home.path(told["page"]).read_text()
    assert html.count("data:image/jpeg;base64,") == 2 and "leaves out:<br>0:00.5 <q>What happens when you ask</q>" in html and "17 notes" in html
    assert told["rows"][1]["edit_s"][0] == pytest.approx(7.4, abs=0.1) and "edit_s" in first["times"]   # where the plan has that line
    assert first["next"]["who"] == "person" and "number of the row" in first["next"]["ask"]
    assert first["next"]["args"]["action"] == "both" and not studio.drawn   # a storyboard makes no film

    edit["beats"][0]["headline"] = "18 notes"
    again = tools.call(studio.ws, "plan", {"action": "check", "account": studio.acc, "run": run, "plan": {
        **studio.home.read_json(studio.home.path("runs", run, "plan.json")), "edit": {
            **studio.home.read_json(studio.home.path("runs", run, "plan.json"))["edit"], "beats": edit["beats"]}}})
    assert again["ok"], again["errors"]
    assert board()["storyboard"][0]["changed"] == [2]
    alone = board(storyboard=True, frames=4)
    assert not alone["ok"] and alone["errors"][0]["field"] == "inspect.storyboard"
