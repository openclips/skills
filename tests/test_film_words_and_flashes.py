"""What a finished film is refused for since its page is read: words that are cut or lie on others, and flashes."""
import json
import subprocess

import numpy as np
import pytest

from adapters import renderer, video_engine
from core import files, shape, video_build, video_verify


def answer(**parts):
    found = {"browserSkipped": parts.get("skipped", False), "runtime": {"findings": parts.get("runtime", [])},
             "layout": {"findings": parts.get("layout", [])}, "contrast": {"findings": parts.get("contrast", [])}}
    return subprocess.CompletedProcess([], 1, stdout=json.dumps(found), stderr="")


def test_only_faults_of_words_are_taken_from_the_engines_report(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(renderer, "run", lambda args, cwd, timeout=None: asked.append((args, timeout)) or answer(
        layout=[{"code": "text_box_overflow", "severity": "error", "time": 1.0, "firstSeen": 1.0, "lastSeen": 9.0, "occurrences": 6, "text": "Three  loaves\nleft"},
                {"code": "content_overlap", "severity": "error", "time": 2.0, "heldMs": 5200, "occurrences": 40, "text": "Open now"},
                {"code": "content_overlap", "severity": "warning", "time": 2.0, "text": "a guess"},
                {"code": "text_occluded", "severity": "error", "time": 3.0, "text": "a layer below"}],
        contrast=[{"code": "contrast_aa_failure", "severity": "error", "time": 0.5, "times": [0.5, 4.5], "ratio": 1.4, "text": "See you"}]))
    assert renderer.check_words(tmp_path, 30.0) == {"faults": [
        {"kind": "cut", "words": "Three loaves left", "at_s": 1.0, "held_s": 5.0, "seen": 6},
        {"kind": "overlap", "words": "Open now", "at_s": 2.0, "held_s": 5.2, "seen": 40},
        {"kind": "faint", "words": "See you", "at_s": 0.5, "held_s": 4.0, "seen": 2, "ratio": 1.4}]}
    args, timeout = asked[0]
    assert args[0] == "check" and args[args.index("--budget") + 1] == "30s" and timeout > 30
    assert args[args.index("--samples") + 1] == "30", "a title that is cut for two seconds is seen in a film of any length"


@pytest.mark.parametrize("engine", [
    lambda *a, **k: subprocess.CompletedProcess([], 1, stdout="Chrome not found", stderr=""),
    lambda *a, **k: subprocess.CompletedProcess([], 0, stdout='{"ok": true}', stderr=""),
    lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("hyperframes", 60)),
])
def test_a_page_that_cannot_be_read_holds_no_film_up_and_is_told(tmp_path, monkeypatch, engine):
    monkeypatch.setattr(renderer, "run", engine)
    words = renderer.check_words(tmp_path, 10.0)
    assert words["faults"] == [] and words["unread"]
    rows, look, warnings = video_verify.words_on_the_page("film", words, 10.0)
    assert rows == warnings == [] and "Not all words" in look[0]["what"]


@pytest.mark.parametrize("stop", [{"skipped": True}, *({"runtime": [{"code": code, "severity": "error", "message": "stopped"}]} for code in renderer.CHECK_STOPPED)])
def test_a_page_that_was_read_in_part_is_never_called_clean(tmp_path, monkeypatch, stop):
    monkeypatch.setattr(renderer, "run", lambda *a, **k: answer(**stop))
    rows, look, _ = video_verify.words_on_the_page("film", renderer.check_words(tmp_path, 10.0), 10.0)
    assert rows == [] and len(look) == 1
    cut = [{"code": "text_box_overflow", "severity": "error", "time": 1.0, "firstSeen": 1.0, "lastSeen": 4.0, "occurrences": 6, "text": "Three loaves"}]
    monkeypatch.setattr(renderer, "run", lambda *a, **k: answer(layout=cut, **stop))
    rows, look, _ = video_verify.words_on_the_page("film", renderer.check_words(tmp_path, 10.0), 10.0)
    assert rows[0]["status"] == "fail" and len(look) == 1, "what was found by then is told"


def fault(kind, words="Fresh bread", held=9.0, seen=9, **more):
    return {"kind": kind, "words": words, "at_s": 1.0, "held_s": held, "seen": seen, **more}


@pytest.mark.parametrize("found, film_s, status, warned", [
    ([], 30, "ok", 0),
    ([fault("cut")], 30, "fail", 0),
    ([fault("cut", held=0.5, seen=2)], 30, "ok", 0),               # it slides in from outside of the frame
    ([fault("overlap")], 30, "fail", 0),
    ([fault("overlap", held=3.8, seen=33)], 30, "ok", 0),          # one panel leaves while the next comes
    ([fault("overlap", held=2.9)], 3, "fail", 0),                  # the whole of a short film
    ([fault("overlap", words="1")], 30, "ok", 0),                  # a badge that lies on its own twin
    ([fault("faint", ratio=1.4)], 30, "ok", 1),                    # may be meant: a person looks
    ([fault("faint", ratio=2.8)], 30, "ok", 0),
    ([fault("faint", ratio=1.0, words="🎉")], 30, "ok", 0),         # seen, not read
])
def test_what_fails_and_what_is_only_told(found, film_s, status, warned):
    rows, _, warnings = video_verify.words_on_the_page("film", {"faults": found}, film_s)
    assert [row["check"] for row in rows] == ["words"] and rows[0]["status"] == status
    assert len(warnings) == warned
    assert not shape.faults(rows[0], files._MEASURED, field="row", what="row")


def test_a_film_that_no_page_was_read_of_has_no_row():
    assert video_verify.words_on_the_page("film", None, 10) == ([], [], [])


def test_words_of_a_chapter_are_told_on_the_clock_of_the_episode():
    chapters = [{"id": "one", "start_s": 0.0}, {"id": "two", "start_s": 60.0}]
    built = {"one": {"words": {"faults": []}}, "two": {"words": {"faults": [fault("cut")]}}}
    assert video_build._words_of_chapters(chapters, built) == {"faults": [{**fault("cut"), "at_s": 61.0}]}
    built["one"] = {"words": {"faults": [], "unread": "TimeoutExpired"}}
    told = video_build._words_of_chapters(chapters, built)
    assert "chapter `one`: TimeoutExpired" in told["unread"] and told["faults"], "one chapter hides nothing of another"
    built["one"] = {}
    assert "drawn before" in video_build._words_of_chapters(chapters, built)["unread"]
    assert video_build._words_of_chapters(chapters, {"one": {}, "two": {}}) is None


def picture(level=90):
    return np.full((256, 144), level, dtype=np.uint8)


def flicker(turns_a_second, seconds=2, fps=30, high=240):
    return [picture(high if int(i * turns_a_second / fps) % 2 else 20) for i in range(int(seconds * fps))]


def test_more_than_three_flashes_a_second_are_found():
    found = video_engine.scan_frames(flicker(8), 30)["flashes"]
    assert len(found) == 1 and found[0]["start_s"] < 0.3 and found[0]["end_s"] > 1.5
    assert "flashes" not in video_engine.scan_frames(flicker(5), 30)                    # five cuts a second between dark and light
    assert "flashes" not in video_engine.scan_frames(flicker(8, high=60), 30)           # too little light to count
    left, right = picture(240), picture(20)
    left[:, 72:], right[:, 72:] = 20, 240
    cuts = [(left, right)[i // 8 % 2] for i in range(90)]                               # the frame turns up and down at once, each place slowly
    assert "flashes" not in video_engine.scan_frames(cuts, 30)
    small = [picture() for _ in range(60)]
    for i, frame in enumerate(small):
        frame[:60, :60] = 240 if i // 3 % 2 else 20                                     # a tenth of the frame
    assert "flashes" not in video_engine.scan_frames(small, 30)


def test_flashes_that_the_film_draws_fail_and_those_of_footage_are_told():
    measured = {"flashes": [{"start_s": 1.0, "end_s": 2.0}]}
    drawn, _ = video_verify.flash_rows("film", measured, {"tracks": {"visuals": [{"kind": "image", "start": 0, "end": 5}]}})
    assert drawn[0]["status"] == "fail" and not shape.faults(drawn[0], files._MEASURED, field="row", what="row")
    rows, warnings = video_verify.flash_rows("film", measured, {"tracks": {"visuals": [{"kind": "video", "source": "a.mp4", "start": 0, "end": 5}]}})
    assert rows[0]["status"] == "ok" and "1.0 to 2.0 s" in warnings[0]
    assert video_verify.flash_rows("film", {}, None) == ([], [])
    beside = {"tracks": {"visuals": [{"kind": "video", "source": "a.mp4", "start": 1.8, "end": 5}]}}
    assert video_verify.flash_rows("film", measured, beside)[0][0]["status"] == "fail", "a clip that begins as the drawn flashes end does not excuse them"
    person = {"duration_s": 9.0, "presenter": {"source": "me.mp4"}}
    assert video_verify.flash_rows("film", measured, person)[0][0]["status"] == "ok"


def test_footage_of_an_episode_is_known_on_its_own_clock():
    def chapter(id_, start, **timeline):
        return {"id": id_, "start_s": start, "duration_s": 10.0, "timeline": timeline}
    ctx, _ = video_verify.episode_verify_context({"total_duration_s": 20.0, "chapters": [
        chapter("one", 0.0, tracks={"visuals": [{"kind": "image", "source": "a.jpg", "start": 0, "end": 10}]}),
        chapter("two", 10.0, tracks={"visuals": [{"kind": "video", "source": "b.mp4", "start": 2, "end": 6}]})]})
    assert ctx["filmed"] == [[12.0, 16.0]]
    for at, status in ((13.0, "ok"), (3.0, "fail")):
        rows, _ = video_verify.flash_rows("film", {"flashes": [{"start_s": at, "end_s": at + 1}]}, ctx)
        assert rows[0]["status"] == status


def title(x=20, y=60, level=20):
    frame = picture()
    frame[y:y + 24, x:x + 80] = level
    return frame


@pytest.mark.parametrize("length", [1, 2])
def test_a_title_that_jumps_for_a_frame_or_two_is_a_point_to_look_at(length):
    film = [title()] * 30 + [title(50, 150)] * length + [title()] * 30
    found = [e for e in video_engine.scan_frames(film, 30)["motion_review"] if e["kind"] == "single_frame_return"]
    assert found == [{"kind": "single_frame_return", "frame": 30, "part": True, "start_s": 1.0, "end_s": round((30 + length) / 30, 3)}]


def test_a_frame_that_is_wrong_all_over_is_named_once():
    other = picture(230)
    other[150:] = 90                                                                    # more than half of it, and not all
    found = [e for e in video_engine.scan_frames([title()] * 30 + [other] + [title()] * 30, 30)["motion_review"] if e["kind"] == "single_frame_return"]
    assert len(found) == 1


def test_what_moves_counts_or_stays_is_no_jump():
    still = [title()] * 20
    crosses = [title(level=20) for _ in range(20)]
    for i, frame in enumerate(crosses):
        frame[150:200, i * 30 % 144:i * 30 % 144 + 24] = 240                            # a box that flies through
    counts = [title(level=20 if i % 2 else 200) for i in range(20)]
    for film in (still + crosses + still, still + counts + still, still + [title(50, 150)] * 3 + still, still + [title(50, 150)] * 20):
        assert not [e for e in video_engine.scan_frames(film, 30).get("motion_review", []) if e.get("part")]
