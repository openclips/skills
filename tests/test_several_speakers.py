"""Films in which several people speak, or one person in several clips: every spoken part has its own script and its own
transcript, and its marks, captions and sounds stand at the second of the film in which the word is said."""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from adapters import audio, video_engine
from core import anchors, chapters, films, frames, plans, presenter, render_ops, talk, timeline, tools, video_build
from core.answer import Refused
from tests import corekit
from tests.test_own_recording import film_a_person, heard, lit
from tests.test_starter_films import SHIPPED, bring, film as made_film, shop      # noqa: F401

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
RUN, SIZE, FPS = "r_0a1b2c3d", "1080x1920", 30

# Four clips of one talk: the line with its marks, the words as they are heard, and the seconds of the file.
TALK = {
    "host-1": ("So how did it start?", [("So", .5, .7), ("how", .7, .9), ("did", .9, 1.1), ("it", 1.1, 1.2), ("start?", 1.2, 1.6)], 3.0),
    "guest-1": ("With @{fridge} one fridge @{/fridge} and a window.",
                [("With", .4, .7), ("one", .8, 1.0), ("fridge", 1.0, 1.6), ("and", 1.7, 1.9), ("a", 1.9, 2.0), ("window.", 2.0, 2.6)], 4.0),
    "host-2": ("And now you have @{ding!} @{kiosks} forty kiosks @{/kiosks} in this town?",
               [("And", 1.0, 1.2), ("now", 1.2, 1.4), ("you", 1.4, 1.5), ("have", 1.5, 1.7), ("forty", 2.0, 2.4), ("kiosks", 2.4, 3.0),
                ("in", 3.2, 3.3), ("this", 3.3, 3.5), ("town?", 3.5, 4.0)], 5.0),
    "guest-2": ("Forty two, and the first one is @{open!} still open.",
                [("42,", .5, 1.1), ("and", 1.2, 1.3), ("the", 1.3, 1.4), ("first", 1.4, 1.8), ("one", 1.8, 2.0), ("is", 2.0, 2.2),
                 ("still", 2.3, 2.7), ("open.", 2.7, 3.2)], 4.0),
}
ORDER = list(TALK)
NATIVE = {"native_audio": {"enabled": True}}


def clip(name: str, says: str | None = None, **more) -> dict:
    line, _, seconds = TALK[name]
    return {"id": name, "job": "video", "says": says or line, "seconds": int(seconds), "shape": "9:16", "resolution": "720p",
            "shots": [{"seconds": seconds, "seen": "Two people at a table."}], **more}


def reader(name: str, **more) -> dict:
    return {"id": f"read-{name}", "job": "speech", "ref": name, **more}


def words(name: str) -> list[dict]:
    return [{"word": w, "start": a, "end": b} for w, a, b in TALK[name][1]]


class Film:
    """A Run whose clips and transcripts are made. `cut(visuals)` is its compiled timeline."""

    def __init__(self, folder: Path) -> None:
        self.ws = corekit.stage(folder / "ws")
        self.rows: dict[str, dict] = {}
        self.items = [clip(name) for name in ORDER] + [reader(name) for name in ORDER]
        for name in ORDER:
            self.made(name, "video", f"{name}.mp4", b"clip " + name.encode(), seconds=TALK[name][2])
            self.made(f"read-{name}", "speech", f"{name}.json", json.dumps({"words": words(name)}).encode())
        self.ws.write(self.ws.path("inbox", "kiosk.jpg"), corekit.JPEG)
        self.ws.write(self.ws.path("inbox", "ding.wav"), b"wav")

    def made(self, item: str, job: str, file: str, blob: bytes, **more) -> None:
        self.ws.write(self.ws.path("runs", RUN, "raw", file), blob)
        self.rows[item] = {"id": f"{item}-r1", "item": item, "job": job, "file": f"raw/{file}", **more}

    def plan(self, visuals: list[dict] | None = None, **edit) -> dict:
        return {"version": 1, "kind": "video", "format": "short-edit", "board": "b_0a1b2c3d", "sizes": [SIZE], "language": "en", "items": self.items,
                "edit": {"auto_hook": False, "end_card": {"enabled": False}, "audio": dict(NATIVE), **({"visuals": visuals} if visuals else {}), **edit}}

    def cut(self, visuals: list[dict] | None = None, **edit) -> dict:
        return timeline.compile_timeline(self.ws, RUN, plan=self.plan(visuals, **edit), manifest_rows=self.rows, size_record=frames.size(SIZE))


@pytest.fixture
def film(tmp_path) -> Film:
    return Film(tmp_path)


def shots(**more) -> list[dict]:
    """The four clips one after the other, each with what `more` says of it."""
    return [{"item": name, **more.get(name.replace("-", "_"), {})} for name in ORDER]


PICTURE = {"id": "kiosk", "source": "inbox/kiosk.jpg", "kind": "image", "during_selection": "kiosks"}
DING = {"file": "inbox/ding.wav", "at_moment": "ding"}


def spot(tl: dict, name: str) -> tuple[float, float]:
    (one,) = [v for v in tl["tracks"]["visuals"] if v["id"] == name]
    return one["start"], one["end"]


def said_at(tl: dict, word: str) -> float:
    """The second at which the captions say a word for the first time."""
    return next(w["start"] for c in tl["tracks"]["captions"] for w in c["words"] if w["word"].strip("?.,").lower() == word)


def line_of(tl: dict, role: str | None = None) -> str:
    return " ".join(c["text"] for c in tl["tracks"]["captions"] if role is None or c.get("role") == role)


# --- A word in the third clip --------------------------------------------------------------------------------------


def test_a_picture_a_sound_and_a_caption_role_hang_on_a_word_of_the_third_clip(film):
    for item, who in zip(film.items, ["HOST", "GUEST", "HOST", "GUEST"]):
        item["says"] = f"<{who}> {item['says']}"
    tl = film.cut([*shots(), PICTURE], audio={**NATIVE, "sfx": [DING]}, caption_roles={"GUEST": {"accent": "#ffcc00"}})
    assert [spot(tl, name) for name in ("vis-01", "vis-02", "vis-03", "vis-04")] == [(0, 3), (3, 7), (7, 12), (12, 16)]
    assert spot(tl, "kiosk") == (9.0, 10.0)                                     # "forty kiosks" is at 2.0 to 3.0 s of a clip that begins at 7 s
    assert tl["tracks"]["audio"]["sfx"][0]["at"] == 9.0 and said_at(tl, "kiosks") == 9.4
    assert tl["anchors"]["moments"] == {"ding": 9.0, "open": 14.3}
    assert tl["anchors"]["selections"] == {"fridge": {"start": 3.8, "end": 4.6}, "kiosks": {"start": 9.0, "end": 10.0}}
    assert line_of(tl, "HOST") == "So how did it start? And now you have forty kiosks in this town?"
    assert line_of(tl, "GUEST") == "With one fridge and a window. Forty two, and the first one is still open."
    assert {c["role"]: c.get("role_style") for c in tl["tracks"]["captions"]} == {"HOST": None, "GUEST": {"accent": "#ffcc00"}}
    assert tl["duration_s"] == 16.0


@pytest.mark.parametrize("trimmed, word", [
    ({"host_2": {"in_s": .8}}, 8.2),                                             # the third clip loses the start of its file
    ({"host_1": {"out_s": 1.8}}, 7.8),                                           # an earlier clip loses its end
    ({"host_1": {"out_s": 1.8}, "guest_1": {"in_s": .3, "out_s": 2.8}, "host_2": {"in_s": .8, "out_s": 4.2}}, 5.5),
    ({"host_2": {"speed": 2.0}}, 8.0),                                           # twice as fast: 2.0 s of the file is 1.0 s of the film
    ({"guest_1": {"speed": 1.25}, "host_2": {"in_s": .5, "speed": 1.5}}, 7.2),
    ({"guest_1": {"hold_s": .5}}, 9.5),
])
def test_a_trimmed_or_faster_clip_moves_its_marks_with_its_words(film, trimmed, word):
    tl = film.cut([*shots(**trimmed), PICTURE], audio={**NATIVE, "sfx": [DING]})
    assert said_at(tl, "forty") == pytest.approx(word, abs=.002)
    assert spot(tl, "kiosk")[0] == tl["tracks"]["audio"]["sfx"][0]["at"] == tl["anchors"]["moments"]["ding"] == pytest.approx(word, abs=.002)
    length = 1.0 / trimmed.get("host_2", {}).get("speed", 1.0)
    assert spot(tl, "kiosk")[1] - spot(tl, "kiosk")[0] == pytest.approx(length, abs=.002)


def test_a_clip_that_plays_twice_is_captioned_twice_and_a_mark_is_where_its_word_is_heard_first(film):
    tease = {"id": "tease", "item": "host-2", "in_s": 1.9, "out_s": 3.1}        # "forty kiosks" opens the film
    tl = film.cut([tease, *shots(), PICTURE])
    assert line_of(tl).count("forty kiosks") == 2 and spot(tl, "kiosk") == (0.1, 1.1)
    early = {"id": "tease", "item": "host-2", "in_s": 3.15, "out_s": 4.1}        # only what comes after the mark
    assert spot(film.cut([early, *shots(), PICTURE]), "kiosk") == (pytest.approx(9.95), pytest.approx(10.95))


def test_a_mark_whose_word_was_trimmed_away_is_refused_by_name(film):
    with pytest.raises(Refused) as no:
        film.cut([*shots(host_2={"in_s": 3.1}), PICTURE])
    (fault,) = no.value.errors
    assert fault["field"] == "edit.visuals[4].during_selection" and "`kiosks`" in fault["rule"] and "`host-2`" in fault["rule"]
    assert "2.0" in str(fault["got"]) and "3.1" in str(fault["got"])


def test_a_picture_on_a_word_does_not_push_the_clips_after_it(film):
    """The picture lies over the talk. It may stand anywhere in the list, and may reach into the next clip."""
    over = {**PICTURE, "pad_end_s": 4.0}
    tl = film.cut([*shots()[:3], over, *shots()[3:]])
    assert spot(tl, "kiosk") == (9.0, 14.0) and spot(tl, "vis-05") == (12.0, 16.0)
    assert spot(film.cut([over, *shots()]), "kiosk") == (9.0, 14.0)


def test_a_clip_may_start_on_a_word_of_another_clip(film):
    guest = {"item": "guest-2", "at_moment": "ding", "duration_s": 4.0}
    tl = film.cut([{"item": "host-2"}, guest, {"id": "sign", "source": "inbox/kiosk.jpg", "kind": "image", "at_moment": "open", "duration_s": 1}])
    assert spot(tl, "vis-02")[0] == 2.0 and spot(tl, "sign") == (4.3, 5.3)
    with pytest.raises(Refused, match=r"(?s)guest-2.*own word"):
        film.cut([{"item": "guest-2", "at_moment": "open", "duration_s": 4.0}, {"item": "host-2"}])


# --- Who is heard ---------------------------------------------------------------------------------------------------


def test_a_wide_film_finds_the_same_words(film):
    plan = film.plan([*shots(), PICTURE])
    tl = timeline.compile_timeline(film.ws, RUN, plan={**plan, "sizes": ["1920x1080"]}, manifest_rows=film.rows, size_record=frames.size("1920x1080"))
    assert spot(tl, "kiosk") == (9.0, 10.0) and line_of(tl) == line_of(film.cut(shots()))


def test_the_role_of_a_caption_comes_from_the_cast_member_who_speaks(film):
    for item, who in zip(film.items, ["ana", "marko", "ana", "marko"]):
        item["speakers"] = [who]
    tl = film.cut(shots(), caption_roles={"marko": {"align": "right"}})
    assert line_of(tl, "ANA").startswith("So how did it start? And now") and line_of(tl, "MARKO").endswith("still open.")
    assert all(c.get("role_style") == ({"align": "right"} if c["role"] == "MARKO" else None) for c in tl["tracks"]["captions"])


def test_a_muted_clip_says_nothing_and_a_clip_that_is_read_is_heard(film):
    tl = film.cut(shots(guest_1={"audio_mute": True}))
    assert "fridge" not in line_of(tl) and "fridge" not in tl["anchors"]["selections"] and "forty kiosks" in line_of(tl)
    silent = film.cut(shots(), audio={})                                         # no voice is named, and four clips are read
    assert silent["tracks"]["audio"]["native_audio"]["enabled"] and line_of(silent) == line_of(film.cut(shots()))
    street = film.cut([*shots(), {"id": "street", "source": "inbox/kiosk.mp4", "kind": "video", "duration_s": 2}], audio={})
    assert [bool(v.get("audio_mute")) for v in street["tracks"]["visuals"]] == [False] * 4 + [True]


def test_a_voice_over_and_a_clip_each_keep_their_own_words(film):
    film.items = [{"id": "vo", "job": "voice", "text": "This is @{ana!} Ana."}, clip("host-2"), reader("host-2"), {"id": "read-vo", "job": "speech", "ref": "vo"}]
    film.made("vo", "voice", "vo.wav", b"voice", seconds=2.0)
    film.made("read-vo", "speech", "vo.json", json.dumps({"words": [{"word": w, "start": a, "end": b} for w, a, b in
                                                                    [("This", .1, .4), ("is", .4, .6), ("Ana.", .8, 1.4)]]}).encode())
    shown = [{"id": "sign", "source": "inbox/kiosk.jpg", "kind": "image", "duration_s": 2}, {"item": "host-2"}, PICTURE]
    tl = film.cut(shown)
    assert tl["anchors"]["moments"] == {"ana": .8, "ding": 4.0} and spot(tl, "kiosk") == (4.0, 5.0)
    assert line_of(tl) == "This is Ana. And now you have forty kiosks in this town?"
    assert tl["tracks"]["audio"]["speech_file"].endswith("vo.json"), "the transcript of the voice track is the one that cuts it"
    alone = film.cut(shown[:2], audio={})                                        # the voice is the sound, and the clip is mute
    assert line_of(alone) == "This is Ana." and alone["anchors"]["moments"] == {"ana": .8}


def test_two_presenter_takes_speak_one_after_the_other(film):
    film.items, film.rows = [], {}
    for name in ("host-2", "guest-2"):
        film.items += [{"id": f"vo-{name}", "job": "voice", "text": TALK[name][0]}, {"id": f"take-{name}", "job": "presenter", "audio_ref": f"vo-{name}", "asset": name},
                       {"id": f"read-{name}", "job": "speech", "ref": f"vo-{name}"}]
        film.made(f"vo-{name}", "voice", f"{name}.wav", name.encode(), seconds=TALK[name][2])
        film.made(f"take-{name}", "presenter", f"{name}.mp4", name.encode(), seconds=TALK[name][2])
        film.made(f"read-{name}", "speech", f"{name}.json", json.dumps({"words": words(name)}).encode())
    tl = film.cut([{"item": "take-host-2"}, {"item": "take-guest-2"}, PICTURE], audio={})
    assert tl["anchors"]["moments"] == {"ding": 2.0, "open": 7.3} and line_of(tl, "GUEST-2").startswith("Forty two,")
    assert tl["tracks"]["audio"]["voice_file"] is None and tl["tracks"]["audio"]["native_audio"]["enabled"], "each take is heard, and no voice twice"


def test_two_who_speak_at_once_do_not_break_each_others_captions(film):
    tl = film.cut([{"item": "host-2", "start": 0, "end": 5}, {"item": "guest-1", "start": 2.2, "end": 6.2}])
    caps = tl["tracks"]["captions"]
    assert line_of(tl).startswith("And now you have forty kiosks in this town?") and all(a["end"] <= b["start"] for a, b in zip(caps, caps[1:]))
    assert tl["anchors"]["selections"]["fridge"] == {"start": 3.0, "end": 3.8}, "the mark stays on its word"


def test_voices_that_somebody_joined_lie_under_the_clips_that_show_them(film):
    film.ws.write(film.ws.path("inbox", "joined.wav"), b"every voice, joined by hand")
    tl = film.cut([*shots(), PICTURE], audio={"voice_file": "inbox/joined.wav"})
    assert spot(tl, "kiosk") == (9.0, 10.0) and line_of(tl) == line_of(film.cut(shots())) and "native_audio" not in tl["tracks"]["audio"]


def test_one_clip_after_a_silent_shot_is_read_where_it_plays(film):
    film.items = [clip("host-2"), reader("host-2")]
    opener = {"id": "sign", "source": "inbox/kiosk.jpg", "kind": "image", "duration_s": 2}
    tl = film.cut([opener, {"item": "host-2", "in_s": .8}, PICTURE], audio={"sfx": [DING]})
    assert spot(tl, "kiosk") == (3.2, 4.2) and said_at(tl, "forty") == tl["tracks"]["audio"]["sfx"][0]["at"] == 3.2
    assert tl["tracks"]["audio"]["native_audio"]["enabled"], "its own sound is the voice, as it is for a clip that opens the film"


def test_a_sound_that_hits_and_a_join_wait_for_a_word_of_a_later_clip(film):
    tl = film.cut(shots(), audio={**NATIVE, "sfx": [{"file": "inbox/ding.wav", "hit_moment": "open"}]}, joins=[{"kind": "page", "at_moment": "ding"}])
    assert tl["tracks"]["audio"]["sfx"][0]["hit_at"] == 14.3 and tl["tracks"]["joins"][0]["at"] == 9.0


def test_clips_that_are_not_made_yet_are_planned_by_their_length(film):
    film.rows = {}
    tl = film.cut(None)
    assert [(v["start"], v["end"]) for v in tl["tracks"]["visuals"]] == [(0, 3), (3, 7), (7, 12), (12, 16)]
    assert 7.0 < tl["anchors"]["moments"]["ding"] < 12.0 < tl["anchors"]["moments"]["open"] < 16.0


# --- One script over several clips, and words given by hand ------------------------------------------------------------


def test_one_script_for_the_whole_film_is_read_over_all_its_clips(film):
    for item in film.items:
        item.pop("says", None)
    script = " ".join(f"<{who}> {TALK[name][0]}" for name, who in zip(ORDER, ["HOST", "GUEST", "HOST", "GUEST"]))
    tl = film.cut([*shots(host_2={"in_s": .8}), PICTURE], script=script)
    assert spot(tl, "kiosk") == (8.2, 9.2) and tl["anchors"]["moments"] == {"ding": 8.2, "open": 13.5}
    assert line_of(tl, "HOST") == "So how did it start? And now you have forty kiosks in this town?"


def test_words_that_the_plan_gives_stand_at_the_seconds_of_the_film(film):
    own = [{"word": w, "start": a + 7.0, "end": b + 7.0} for w, a, b in TALK["host-2"][1]]
    tl = film.cut([*shots(), PICTURE], words=own)
    assert spot(tl, "kiosk") == (9.0, 10.0) and line_of(tl) == "And now you have forty kiosks in this town?"


def test_a_clip_that_nobody_reads_estimates_its_marks_inside_its_own_seconds(film):
    film.items = [one for one in film.items if one["id"] != "read-host-2"]
    film.rows.pop("read-host-2")
    tl = film.cut([*shots(), PICTURE])
    assert 7.0 < spot(tl, "kiosk")[0] < spot(tl, "kiosk")[1] < 12.0 and "town" not in line_of(tl) and "fridge" in line_of(tl)
    assert any("`host-2`" in w and "`speech`" in w for w in tl["diagnostics"]["speech_warnings"])


# --- The presenter's joined parts, recordings that are trimmed, and chapters --------------------------------------------


def test_marks_of_the_presenters_joined_parts_are_found_on_the_joined_track(film, monkeypatch):
    def join(takes, picture, voice):
        for one in (picture, voice):
            one.parent.mkdir(parents=True, exist_ok=True)
            one.write_bytes(b"joined")
        return {"cuts": [(start, end) for _, start, end in takes]}
    monkeypatch.setattr(presenter.video_engine, "join_takes", join)
    for row in film.rows.values():
        row["sha256"] = "a" * 64
    plan = film.plan([PICTURE], presenter={"parts": ORDER}, audio={"sfx": [DING]})
    ready, _, _ = presenter.prepare(film.ws, RUN, plan, film.rows)
    tl = timeline.compile_timeline(film.ws, RUN, plan=ready, manifest_rows=film.rows, size_record=frames.size(SIZE))
    # each part is cut from .08 s before its first word to .22 s after its last: 1.4 s, 2.5 s, then "forty" 1.08 s into the third
    assert tl["anchors"]["moments"]["ding"] == pytest.approx(1.4 + 2.5 + 1.08, abs=.002) == spot(tl, "kiosk")[0]
    assert said_at(tl, "forty") == tl["anchors"]["moments"]["ding"] and "one fridge" in line_of(tl) and "still open." in line_of(tl)


def test_an_episode_on_the_presenters_joined_parts_finds_every_mark_in_its_chapter(film, monkeypatch):
    monkeypatch.setattr(presenter.video_engine, "join_takes", lambda takes, picture, voice: [
        one.parent.mkdir(parents=True, exist_ok=True) or one.write_bytes(b"joined") for one in (picture, voice)] and {"cuts": [(a, b) for _, a, b in takes]})
    for row in film.rows.values():
        row["sha256"] = "a" * 64
    beat = {"id": "count", "device": "stat", "during_selection": "kiosks", "value": "40", "label": "Kiosks"}
    plan = film.plan(presenter={"parts": ORDER}, audio={}, chapters=[
        {"id": "start", "opener": False, "parts": ORDER[:2]}, {"id": "today", "opener": False, "parts": ORDER[2:], "beats": [beat]}])
    ready, _, _ = presenter.prepare(film.ws, RUN, plan, film.rows)
    ep = chapters.compile_episode(film.ws, RUN, plan=ready, manifest_rows=film.rows, size_record=frames.size(SIZE))
    first, second = (one["timeline"] for one in ep["chapters"])
    assert second["tracks"]["beats"][0]["start"] == pytest.approx(1.08, abs=.002) == pytest.approx(said_at(second, "forty"), abs=.002)
    assert line_of(first) == "So how did it start? With one fridge and a window." and line_of(second).startswith("And now you have forty kiosks")


def test_a_part_with_marks_is_cut_after_its_line_like_any_other():
    line, said, _ = TALK["host-2"]
    again = [{"word": w, "start": a, "end": b} for w, a, b in [*said, ("this", 4.2, 4.3), ("town?", 4.3, 4.6)]]
    assert presenter.cut(again, line, 5.0) == presenter.cut(again, "And now you have forty kiosks in this town?", 5.0) == (.92, 4.22)


def _trims(*spans) -> list[dict]:
    return [{"source": f"inbox/{name}.mp4", "in_s": a, "out_s": b} for name, a, b in spans]


def test_two_trimmed_recordings_each_bring_their_own_marks(film):
    film.items = [{"id": f"read-{name}", "job": "speech", "source": f"inbox/{name}.mp4", "says": TALK[name][0]} for name in ("host-2", "guest-2")]
    film.rows = {key: row for key, row in film.rows.items() if key in ("read-host-2", "read-guest-2")}
    for name in ("host-2", "guest-2"):
        film.ws.write(film.ws.path("inbox", f"{name}.mp4"), b"recording")
    tl = film.cut(trims=_trims(("host-2", .9, 3.0), ("host-2", 3.2, 4.2), ("guest-2", .4, 3.4)), audio={})
    assert tl["anchors"]["moments"] == {"ding": pytest.approx(1.1), "open": pytest.approx(3.1 + 1.9)}
    assert tl["anchors"]["selections"]["kiosks"] == {"start": pytest.approx(1.1), "end": pytest.approx(2.1)}
    assert line_of(tl) == "And now you have forty kiosks in this town? Forty two, and the first one is still open."


def test_the_clips_of_a_chaptered_film_keep_their_marks_in_their_chapters(film):
    plan = film.plan(chapters=[{"id": "start", "opener": False, "visuals": shots()[:2]},
                               {"id": "today", "opener": False, "visuals": [{"item": "host-2", "in_s": .8}, {"item": "guest-2"}, PICTURE]}])
    ep = chapters.compile_episode(film.ws, RUN, plan=plan, manifest_rows=film.rows, size_record=frames.size(SIZE))
    first, second = (one["timeline"] for one in ep["chapters"])
    assert line_of(first) == "So how did it start? With one fridge and a window." and spot(second, "kiosk") == (1.2, 2.2)
    assert line_of(second).startswith("And now you have forty kiosks") and second["duration_s"] == pytest.approx(8.2)
    alone = film.plan(chapters=[{"id": name, "opener": False, "visuals": [{"item": name}]} for name in ORDER])
    ep = chapters.compile_episode(film.ws, RUN, plan=alone, manifest_rows=film.rows, size_record=frames.size(SIZE))
    assert " ".join(line_of(one["timeline"]) for one in ep["chapters"]) == line_of(film.cut(shots())), "one clip in each chapter"


# --- Pauses cut out, with real files --------------------------------------------------------------------------------------


@pytest.fixture
def filmed(film) -> Film:
    """The same film with clips that light up while their voice speaks."""
    for name in ORDER:
        spans, (_, said, seconds) = [], TALK[name]
        for _, a, b in said:
            spans = [*spans[:-1], (spans[-1][0], b)] if spans and a - spans[-1][1] < .15 else [*spans, (a, b)]
        film_a_person(film.ws.path("runs", RUN, "raw", f"{name}.mp4"), spans=spans, length=seconds)
        film_a_person(film.ws.path("inbox", f"{name}.mp4"), spans=spans, length=seconds)
    return film


def built(film: Film, plan: dict) -> tuple[dict, dict, list[str]]:
    tl = timeline.compile_timeline(film.ws, RUN, plan=plan, manifest_rows=film.rows, size_record=frames.size(SIZE))
    warnings: list[str] = []
    return tl, video_build._on_the_cuts(film.ws, RUN, "reel", plan, copy.deepcopy(tl), [], warnings), warnings


def seen_and_heard(film: Film, tl: dict) -> tuple[list[bool], list[bool]]:
    """For each frame of the film, whether the person on the screen is lit, and whether a voice is heard."""
    n = int(round(tl["duration_s"] * FPS))
    seen, said = [False] * n, [False] * n
    voice = tl["tracks"]["audio"].get("voice_file")
    if voice:
        said = [bool(x) for x in heard(film.ws.path(voice), n)]
    for v in tl["tracks"]["visuals"]:
        if v["kind"] == "image":
            continue
        path = film.ws.path(v["source"])
        light = lit(path)
        sound = heard(path, len(light)) if not voice and not v.get("audio_mute") else None
        for frame in range(int(round(v["start"] * FPS)), min(n, int(round(v["end"] * FPS)))):
            at = min(len(light) - 1, frame + int(round((v.get("in_s", 0.0) - v["start"]) * FPS)))
            seen[frame] = bool(light[at])
            said[frame] = said[frame] or bool(sound is not None and sound[at])
    return seen, said


def on_the_word(film: Film, tl: dict, word: float) -> bool:
    """The voice begins to say something at this second of the film, within two frames."""
    _, said = seen_and_heard(film, tl)
    at = int(round(word * FPS))
    return any(said[at + d] and not said[at + d - 1] for d in range(-2, 3))


@needs_ffmpeg
@pytest.mark.parametrize("trimmed", [{}, {"host_1": {"out_s": 1.8}, "host_2": {"in_s": .8}}], ids=["whole", "trimmed"])
def test_a_tight_cut_moves_the_word_the_picture_the_caption_and_the_sound_together(filmed, trimmed):
    plan = filmed.plan([*shots(**trimmed), PICTURE], audio={**NATIVE, "sfx": [DING]}, tight_cut=True, pause_max_s=.2)
    before, after, _ = built(filmed, plan)
    assert on_the_word(filmed, before, before["anchors"]["moments"]["ding"])
    ding = after["anchors"]["moments"]["ding"]
    assert after["duration_s"] < before["duration_s"] - 3.0 and ding < before["anchors"]["moments"]["ding"] - 1.5
    assert on_the_word(filmed, after, ding), "the voice says the word there"
    assert spot(after, "kiosk")[0] == pytest.approx(ding, abs=.04) and after["tracks"]["audio"]["sfx"][0]["at"] == pytest.approx(ding, abs=.04)
    assert said_at(after, "forty") == pytest.approx(ding, abs=.04) and line_of(after) == line_of(before)
    seen, said = seen_and_heard(filmed, after)
    assert sum(a == b for a, b in zip(seen, said)) / len(seen) > .93, "the lips stay on the words"


@needs_ffmpeg
def test_a_faster_clip_says_its_word_where_the_picture_waits(filmed):
    """The clips are made ready for the engine as the build does it, and then listened to."""
    plan = filmed.plan([*shots(host_1={"speed": 1.25}, host_2={"in_s": .5, "speed": 1.5}), PICTURE])
    tl, _, _ = built(filmed, plan)
    ready = video_build._prepare_retimed_visuals(filmed.ws, tl, frames.size(SIZE), filmed.ws.path("runs", RUN, "edit", "prep"), [])
    assert on_the_word(filmed, ready, tl["anchors"]["moments"]["ding"]) and tl["anchors"]["moments"]["ding"] == pytest.approx(3 / 1.25 + 4 + 1.5 / 1.5, abs=.01)


@needs_ffmpeg
def test_a_trimmed_clip_with_one_channel_of_sound_becomes_two(filmed, tmp_path):
    """FFmpeg 9.1 writes some speech in one channel at our rate for ever, and a phone films in one channel."""
    video_engine.prepare_visual_clip(filmed.ws.path("inbox", "host-2.mp4"), tmp_path / "cut.mp4", width=90, height=160, in_s=.5, out_s=4.0)
    assert audio.probe_audio_stream(tmp_path / "cut.mp4")["channels"] == 2


@needs_ffmpeg
def test_a_tight_cut_keeps_the_sound_that_leads_into_the_next_picture(filmed):
    lead = {"in_s": 1.6, "audio_pre_s": .7}                                    # "And now you" is heard over the guest
    _, after, _ = built(filmed, filmed.plan([*shots(host_2=lead), PICTURE], tight_cut=True, pause_max_s=.2))
    third = after["tracks"]["visuals"][2]
    assert .5 < third["audio_pre_s"] == third["in_s"] <= .7 and on_the_word(filmed, after, after["anchors"]["moments"]["ding"])
    assert said_at(after, "now") < third["start"] and "And now you have forty" in line_of(after)


@needs_ffmpeg
def test_a_tight_cut_leaves_a_clip_whole_that_speaks_with_another(filmed):
    together = [{"item": "host-2", "start": 0, "end": 5}, {"item": "guest-1", "start": 2.2, "end": 6.2}]
    before, after, warnings = built(filmed, filmed.plan(together, tight_cut=True, pause_max_s=.2))
    assert after["tracks"]["visuals"] == before["tracks"]["visuals"] and any("`host-2`, `guest-1` whole" in w for w in warnings)


@needs_ffmpeg
def test_two_recordings_are_cut_to_their_words_together(filmed):
    filmed.items = [{"id": f"read-{name}", "job": "speech", "source": f"inbox/{name}.mp4", "says": TALK[name][0]} for name in ("host-2", "guest-2")]
    filmed.rows = {key: row for key, row in filmed.rows.items() if key in ("read-host-2", "read-guest-2")}
    plan = filmed.plan(trims=_trims(("host-2", 0, 5), ("guest-2", 0, 4)), audio={"sfx": [DING]}, tight_cut=True, pause_max_s=.2)
    before, after, _ = built(filmed, plan)
    assert before["anchors"]["moments"]["open"] == 7.3 and after["duration_s"] < before["duration_s"] - 2.0
    for name, word, since in (("ding", "forty", 0.0), ("open", "still", 1.8)):      # "still" comes 1.8 s after the guest begins to speak
        at = after["anchors"]["moments"][name]
        assert on_the_word(filmed, after, at - since) and said_at(after, word) == pytest.approx(at, abs=.04)
    seen, said = seen_and_heard(filmed, after)
    assert sum(a == b for a, b in zip(seen, said)) / len(seen) > .93


@needs_ffmpeg
def test_an_episode_cut_from_two_recordings_keeps_both_speakers_words(filmed):
    filmed.items = [{"id": f"read-{name}", "job": "speech", "source": f"inbox/{name}.mp4", "says": TALK[name][0]} for name in ("host-2", "guest-2")]
    filmed.rows = {key: row for key, row in filmed.rows.items() if key in ("read-host-2", "read-guest-2")}
    sign = {"id": "sign", "device": "title", "headline": "Open", "at_moment": "open", "duration_s": 1}
    plan = filmed.plan(trims=_trims(("host-2", 0, 5), ("guest-2", 0, 4)), audio={}, tight_cut=True, pause_max_s=.2, presenter={"source": "inbox/host-2.mp4"},
                       chapters=[{"id": "all", "opener": False, "beats": [sign], "talk_s": 6.5}])
    ready, _, _ = presenter.prepare(filmed.ws, RUN, plan, filmed.rows)
    ep = chapters.compile_episode(filmed.ws, RUN, plan=ready, manifest_rows=filmed.rows, size_record=frames.size(SIZE))
    (one,) = [chapter["timeline"] for chapter in ep["chapters"]]
    assert one["tracks"]["beats"][0]["start"] == pytest.approx(said_at(one, "still"), abs=.01) and 4.0 < one["tracks"]["beats"][0]["start"] < 6.0
    assert line_of(one) == "And now you have forty kiosks in this town? Forty two, and the first one is still open."


def test_the_example_of_the_interview_style_works(film):
    guide = (Path(__file__).parent.parent / "packs/styles/podcast-interview-clip/INSTRUCTIONS.md").read_text()
    example = json.loads(guide.split("```json")[1].split("```")[0])
    film.items, film.rows = example["items"], {}
    for name, line, start in (("host", "And how many kiosks do you have today?", 12.6), ("ana", "Today we have forty kiosks.", 15.5)):
        film.ws.write(film.ws.path("inbox", f"{name}.mp4"), b"recording")
        said = [{**w, "start": round(w["start"] * .6 + start, 2), "end": round(w["end"] * .6 + start, 2)} for w in _heard(line)]
        film.made(f"read-{name}", "speech", f"{name}.json", json.dumps({"words": said}).encode())
    tl = film.cut(**{**example["edit"], "tight_cut": False}, audio={})
    count = tl["tracks"]["beats"][0]
    assert count["start"] == said_at(tl, "forty") == pytest.approx(2.6 + 15.5 + 3 * .24 - 15.1, abs=.01)
    assert {c["role"]: c["role_style"]["ink"] for c in tl["tracks"]["captions"]} == {"HOST": "#f8f2ec", "GUEST": "#fdf346"}


# --- The plan check -----------------------------------------------------------------------------------------------------


def _check(film: Film, plan: dict) -> tuple[list[dict], list]:
    return plans._edit_anchors(plan)


def test_the_check_knows_the_marks_of_every_part(film):
    errors, warnings = _check(film, film.plan([*shots(), PICTURE], audio={**NATIVE, "sfx": [DING]}))
    assert not errors and warnings[0]["anchors"] == ["fridge", "open"]
    (error,), _ = _check(film, film.plan([{**PICTURE, "during_selection": "shops"}]))
    assert error["field"] == "edit.visuals[0].during_selection" and error["allowed"] == ["fridge", "kiosks"]
    film.items[1]["says"] = "With @{fridge one fridge."
    film.items[3]["says"] = "Forty two @{open}, and more."
    errors, _ = _check(film, film.plan(shots()))
    assert [e["field"] for e in errors] == ["items[3].says"], "a fault names the line that it is in"


def test_the_check_says_when_nobody_reads_a_clip_that_a_picture_waits_for(film):
    film.items = [one for one in film.items if one["id"] != "read-host-2"]
    _, warnings = _check(film, film.plan([*shots(), PICTURE]))
    (told,) = [w for w in warnings if w["code"] == "marks_nobody_reads"]
    assert (told["item"], told["anchors"]) == ("host-2", ["kiosks"]) and "`ref: host-2`" in told["message"]


def test_one_name_in_two_places_is_a_fault_that_names_both(film):
    film.items[3]["says"] = "Forty two, and the first one is @{ding!} still open."
    errors, _ = _check(film, film.plan([*shots(), PICTURE], audio={**NATIVE, "sfx": [DING]}))
    (twice,) = errors
    assert "`ding`" in twice["rule"] and "items[2].says" in twice["rule"] and "items[3].says" in twice["rule"] and twice["field"] == "items[3].says"


def test_the_same_line_in_a_voice_and_in_its_transcript_is_one_script(film):
    line = "Look at @{it!} this."
    plan = film.plan([{**PICTURE, "at_moment": "it"}])
    plan["edit"]["visuals"][0].pop("during_selection")
    plan["items"] = [{"id": "vo", "job": "voice", "text": line}, {"id": "words", "job": "speech", "ref": "vo", "says": line}]
    assert _check(film, plan) == ([], [])


def test_marks_beside_a_script_of_the_whole_film_are_told_to_move_there(film):
    (error,), _ = _check(film, film.plan([*shots(), PICTURE], script="@{all} Everything @{/all} is in one script."))
    assert error["got"] == "kiosks" and "items[2].says" in error["fix"] and "edit.script" in error["fix"]


# --- A recording that says something else ---------------------------------------------------------------------------------


OTHER = "The weather in the mountains was cold, so nobody came to the lake"


def _heard(text: str) -> list[dict]:
    return [{"word": w, "start": n * .4, "end": n * .4 + .3} for n, w in enumerate(text.split())]


@pytest.mark.parametrize("says, take", [
    (TALK["host-2"][0], "And now you have forty kiosks"),                                                     # the end was left out
    ("Open the app. @{pick} Pick a photo of your product. @{/pick} Then wait a minute.", "open the app then wait a minute"),    # the marked sentence was
    ("It costs @{sum!} $1,965 a year.", "it costs nineteen sixty five dollars a year"), ("Samo @{god!} 2026 radi još.", "samo dve hiljade dvadeset šeste radi još"),
    ("Hello and welcome. I talk with Ana, who runs three bakeries. @{q!} Ana, how did it start?", "Ana how did it start"),
    ("A surprise @{offer} offer on every order @{/offer} you make today with us.", "Free shipping on every order you make today with us"),
])
def test_a_line_that_was_changed_a_little_raises_no_alarm(says, take):
    found = anchors.align_words(says, _heard(take))
    assert found["matched"] and "other" not in found


def test_captions_show_what_was_said_when_it_is_not_the_script():
    found = anchors.align_words(TALK["host-2"][0], _heard(OTHER))
    assert not found["matched"] and found["other"] == {"heard": OTHER, "expected": "And now you have forty kiosks in this town?"}
    assert " ".join(w["word"] for w in found["words"]) == OTHER


def test_a_picture_on_a_word_that_nobody_says_stops_the_film_and_says_why(film):
    film.made("read-host-2", "speech", "host-2.json", json.dumps({"words": _heard(OTHER)}).encode())
    with pytest.raises(Refused) as no:
        film.cut([*shots(), PICTURE])
    (fault,) = no.value.errors
    assert "items[2].says" in fault["rule"] and OTHER in fault["got"] and "forty kiosks" in fault["got"]
    tl = film.cut(shots())                                                       # nothing hangs on it: the captions tell the truth
    assert "nobody came to the lake" in line_of(tl) and "forty" not in line_of(tl)
    (told,) = plans.speech_warnings(film.ws, RUN, film.plan(shots()), film.rows)
    assert (told["code"], told["field"], told["heard"]) == ("recording_says_other_words", "items[2].says", OTHER)


def test_a_take_in_which_nobody_speaks_is_no_guess(film):
    film.made("read-host-2", "speech", "host-2.json", b'{"words": []}')
    with pytest.raises(Refused) as no:
        film.cut([*shots(), PICTURE])
    assert "heard: not one word" in no.value.errors[0]["got"]
    assert "Heard: not one word" in plans.speech_warnings(film.ws, RUN, film.plan(shots()), film.rows)[0]["message"]


def test_a_second_voice_over_is_told_that_a_film_has_one(film):
    film.items = [{"id": f"vo-{n}", "job": "voice", "text": text} for n, text in enumerate(["One.", "Two @{two!} words."])]
    film.rows = {}
    for n in range(2):
        film.made(f"vo-{n}", "voice", f"vo-{n}.wav", b"voice", seconds=2.0)
    with pytest.raises(Refused, match="one voice track"):
        film.cut([{**PICTURE, "during_selection": None, "at_moment": "two"}])


def test_two_takes_that_changed_places_are_told_apart(film):
    """The same words come up in a talk again and again. Another line of it is still another line."""
    film.rows["read-host-2"], film.rows["read-guest-2"] = film.rows["read-guest-2"], film.rows["read-host-2"]
    assert [w["field"] for w in plans.speech_warnings(film.ws, RUN, film.plan(shots()), film.rows)] == ["items[2].says", "items[3].says"]


# --- From the plan to the drawn film -----------------------------------------------------------------------------------------


@pytest.fixture
def desk(shop, tmp_path, monkeypatch):      # noqa: F811
    """`desk(name=words)`: an Account with the interview as a Run whose takes are made, each with its transcript or with
    other `words`, and the timelines that the engine was given."""
    drawn: list[dict] = []
    heard_: dict[str, list[dict]] = {}

    def render(tl, work_dir, out_path, requested_engine="auto"):
        drawn.append(tl)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(corekit.mp4())
        return {"engine": "hyperframes", "version": "1", "reason": "test", "fallback": False, "bytes": 1, "width": 1080, "height": 1920,
                "duration_s": tl["duration_s"], "fps": FPS}

    monkeypatch.setattr(render_ops.video_engine, "render_timeline", render)
    monkeypatch.setattr("core.films.folder", lambda root=None: tmp_path / "films")

    def talk(record, plan, media):
        model = {one["item"]: one["model"] for one in record["media"] if "item" in one}
        plan["items"] = [clip(name, language="en", audio_mode="speech", seconds=5, shots=[{"seconds": 5, "seen": "Two people at a table."}]) for name in ORDER] + [reader(name, language="en") for name in ORDER]
        plan["edit"] = {"auto_hook": False, "end_card": {"enabled": False}, "tight_cut": True, "pause_max_s": .2, "audio": {**NATIVE, "sfx": [{"kind": "click-1", "at_moment": "ding"}]},
                        "visuals": [*shots(host_2={"in_s": .8}), {**PICTURE, "source": "media/lamp.jpg"}]}
        record["media"] = [{k: v for k, v in one.items() if k != "shows_example"} for one in record["media"] if one["file"] == "media/lamp.jpg"]
        record["swap"] = [one for one in record["swap"] if one["id"] == "photo"]
        for name in ORDER:
            path = tmp_path / f"{name}.mp4"
            film_a_person(path, spans=[(a, b) for _, a, b in TALK[name][1]], length=TALK[name][2])
            media |= {f"media/{name}.mp4": path.read_bytes(), f"media/{name}.json": json.dumps({"words": heard_.get(name) or words(name)}).encode()}
            made = {"what": "A clip.", "made_by": "Generated", "ours": True}
            record["media"] += [{"file": f"media/{name}.mp4", "item": name, "model": model["shot"], "seconds": TALK[name][2], "width": 90, "height": 160, **made},
                                {"file": f"media/{name}.json", "item": f"read-{name}", "model": model["words"], **made}]

    def opened(**other):
        heard_.update({name.replace("_", "-"): said for name, said in other.items()})
        made_film(tmp_path / "films", change=talk)
        shop.run, shop.drawn = bring(shop, "lamp-list")["film"]["run"], drawn
        return shop
    return opened


@needs_ffmpeg
def test_the_whole_way_from_the_plan_to_the_film(desk):
    desk = desk()
    mine = desk.for_account(desk.account)
    plan = json.loads(mine.path("runs", desk.run, "plan.json").read_text())
    checked = tools.call(desk, "plan", {"action": "check", "account": desk.account, "run": desk.run, "plan": plan})
    assert checked["ok"], checked["errors"]
    assert checked["estimate"]["to_pay_usd"] == 0 and not any(isinstance(w, dict) and w["code"] == "recording_says_other_words" for w in checked["warnings"])
    built_ = tools.call(desk, "render", {"account": desk.account, "run": desk.run, "action": "build"})
    assert built_["ok"], built_["errors"]
    (tl,) = desk.drawn
    ding = tl["anchors"]["moments"]["ding"]
    assert spot(tl, "kiosk")[0] == pytest.approx(ding, abs=.04) == pytest.approx(said_at(tl, "forty"), abs=.04) == pytest.approx(tl["tracks"]["audio"]["sfx"][0]["at"], abs=.04)
    assert line_of(tl).endswith("the first one is still open.") and tl["duration_s"] < 11.5
    shown = tools.call(desk, "render", {"account": desk.account, "run": desk.run, "action": "snapshot", "inspect": {"at_moments": ["nowhere"]}})
    assert set(shown["errors"][0]["allowed"]) == {"ding", "open"}


@needs_ffmpeg
def test_the_check_reads_the_take_that_belongs_to_the_line(desk):
    desk = desk(host_2=_heard(OTHER))
    mine = desk.for_account(desk.account)
    plan = json.loads(mine.path("runs", desk.run, "plan.json").read_text())

    def check(plan: dict, **more) -> tuple[str, list[str]]:
        out = tools.call(desk, "plan", {"action": "check", "account": desk.account, "plan": plan, **more})
        assert out["ok"], out["errors"]
        return out["run"]["id"], [w["heard"] for w in out["warnings"] if isinstance(w, dict) and w["code"] == "recording_says_other_words"]

    run, told = check(plan)
    assert told == [OTHER]
    refused = tools.call(desk, "render", {"account": desk.account, "run": run, "action": "build"})
    assert not refused["ok"] and OTHER in str(refused["errors"][0]["got"])
    new = copy.deepcopy(plan)                                                   # the line is written anew, and its clip is not made yet
    new["reuse_from"]["items"] = [name for name in new["reuse_from"]["items"] if "host-2" not in name]
    new["items"][2]["says"] = "Then you came to town with @{ding!} @{kiosks} forty kiosks. @{/kiosks}"
    assert check(new, run=run) == (run, []), "the old take is no take of the new line"


# --- One script, as before ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("slug", SHIPPED)
def test_a_film_with_one_voice_is_read_as_it_always_was(slug, film):
    """Our own films have one voice each. Their timeline does not come from the reader of several voices."""
    home, record = films.folder() / slug, films.load(slug)["record"]
    plan = films.in_run({**json.loads((home / "plan.json").read_text()), "board": "b_0a1b2c3d"}, RUN)
    rows = {}
    for one in record["media"]:
        film.ws.write(film.ws.path("runs", RUN, one["file"]), (home / one["file"]).read_bytes() if (home / one["file"]).is_file() else b"elsewhere")
        if "item" in one:
            rows[one["item"]] = {"job": next(i["job"] for i in plan["items"] if i["id"] == one["item"]), "file": one["file"], "seconds": one.get("seconds")}
    for scene in (home / "scenes").iterdir():
        film.ws.write(film.ws.path("runs", RUN, "scenes", scene.name), scene.read_bytes())
    tl = timeline.compile_timeline(film.ws, RUN, plan=plan, manifest_rows=rows, size_record=frames.size(plan["sizes"][0]))
    assert "spoken_parts" not in tl and not any("spoken_part" in v for v in tl["tracks"]["visuals"])


def test_a_word_on_the_seam_of_two_cuts_is_said_once():
    cuts = [{"source": "a.wav", "src_in": 0.0, "src_out": 1.0, "at": 0.0}, {"source": "a.wav", "src_in": 1.0, "src_out": 2.0, "at": 1.0}]
    words = [{"word": "one", "start": 0.2, "end": 0.5}, {"word": "seam", "start": 0.8, "end": 1.2}, {"word": "two", "start": 1.4, "end": 1.7}]
    assert [w["word"] for w in talk.remap_words_by_cuts(words, cuts)] == ["one", "seam", "two"]
