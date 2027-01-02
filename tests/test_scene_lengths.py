"""How long a scene lasts (`edit.longer`): everything after it moves along, nothing that is said or read is cut, and the
picture of somebody who speaks stays with the voice. No test starts a renderer or a provider."""
from __future__ import annotations

import shutil

import numpy as np
import pytest

from adapters import audio, video_engine
from core import seam_gate, timeline
from tests.test_own_recording import CLIP, FPS, SPOKEN, clip, film_a_person, heard, in_sync, lit, studio  # noqa: F401

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

BEATS = [   # the second line begins with its scene, as a scene that hangs on a mark of the voice does
    {"id": "ask", "headline": "Just ask", "start": 0.0, "end": 3.2},
    {"id": "more", "headline": "Then ask for more", "start": 3.2, "end": 7.4},
    {"id": "end", "headline": "It gets better", "start": 7.4, "end": 10.0},
]
EDIT = {"beats": BEATS, "audio": {"voice_file": "inbox/voice.wav", "sfx": [{"kind": "tap-1", "at": 3.12}, {"kind": "tap-1", "at": 8.0}], "music_file": "inbox/music.wav"},
        "visuals": [{"id": "street", "source": "inbox/street.mp4", "start": 0, "end": 7.4, "audio_mute": True}, {"id": "shop", "source": "inbox/street.mp4", "start": 7.4, "end": 10, "audio_mute": True}]}


@pytest.fixture
def shop(studio, clip):   # noqa: F811
    audio.write_wav(studio.home.path("inbox/voice.wav"), audio.read_pcm(clip, channels=2))
    audio.write_wav(studio.home.path("inbox/music.wav"), np.zeros((2, 480)))
    film_a_person(studio.home.path("inbox/street.mp4"), spans=[], sound=False)
    return studio


def starts(tl: dict) -> dict[str, tuple[float, float]]:
    return {one["id"]: (one["start"], one["end"]) for one in tl["tracks"]["beats"]}


def spoken(shop, tl: dict) -> np.ndarray:   # noqa: F811
    return heard(shop.home.path(tl["tracks"]["audio"]["voice_file"]), round(tl["duration_s"] * FPS))


def test_a_longer_scene_moves_everything_that_comes_after_it(shop):
    was = shop.film(EDIT)
    tl = shop.film({**EDIT, "longer": {"ask": 1.0}})
    assert tl["duration_s"] == pytest.approx(was["duration_s"] + 1.0, abs=0.01)
    assert starts(tl) == {"ask": (0.0, 4.2), "more": (4.2, 8.4), "end": (8.4, 11.0)}
    assert [(v["start"], v["end"]) for v in tl["tracks"]["visuals"]] == [(0.0, 8.4), (8.4, 11.0)]
    assert [one["at"] for one in tl["tracks"]["audio"]["sfx"]] == [pytest.approx(4.12, abs=0.01), pytest.approx(9.0, abs=0.01)]     # also the sound that leads into the cut
    before, after = spoken(shop, was), spoken(shop, tl)
    assert after.sum() == pytest.approx(before.sum(), abs=2) and (after[:90] == before[:90]).mean() > .97     # every word is there, and those of the scene stay
    assert (after[126:] == before[96:]).mean() > 0.97 and not after[95:125].any()     # what follows comes a second later, after a second of quiet
    words = [w for c in tl["tracks"]["captions"] for w in c["words"]]
    assert next(w for w in words if w["word"] == "It")["start"] == pytest.approx(8.4, abs=0.05)
    assert [(one["id"], one["longer"]) for one in tl["scenes"]] == [("ask", 1.0), ("more", 0.0), ("end", 0.0)]
    assert timeline.time_before_cuts(9.4, tl["tight_cuts"]) == pytest.approx(8.4)     # a note on the page still finds its second of the plan


def test_no_scene_gets_shorter_than_what_is_said_and_read_in_it(shop):
    least = {one["id"]: one["least"] for one in shop.film(EDIT)["scenes"]}
    assert least == {"ask": -1.0, "more": -2.0, "end": -0.5}     # speech ends at 1.8, 5.0 and 9.0
    tl = shop.film({**EDIT, "longer": {"ask": -9, "more": -0.5}})
    assert any("`edit.longer.ask`: -9 s is shorter than its words and the voice allow, so it is -1 s." in one for one in shop.warnings)
    assert starts(tl) == {"ask": (0.0, 2.2), "more": (2.2, 5.9), "end": (5.9, 8.5)} and spoken(shop, tl).sum() == pytest.approx(spoken(shop, shop.film(EDIT)).sum(), abs=2)
    long = [{**BEATS[0], "headline": "Every order from every shop lands in one calm list that your team can see"}, *BEATS[1:]]
    assert shop.film({**EDIT, "beats": long})["scenes"][0]["least"] == 0.0     # the voice is done, and the words are not read yet


def test_a_name_that_is_no_scene_and_a_length_that_is_no_number_are_said(shop):
    shop.film({**EDIT, "longer": {"nothing": 1, "ask": 0}})
    assert any("`edit.longer` names `nothing`" in one and "ask, more, end" in one for one in shop.warnings)
    with pytest.raises(timeline.Refused) as no:
        timeline._longer({"ask": "1"})
    assert no.value.errors[0]["field"] == "edit.longer"


def test_a_film_whose_sound_is_one_file_stays_as_it_is_and_says_so(shop):
    tl = shop.film({**EDIT, "audio": {"mix_file": "inbox/voice.wav"}, "longer": {"ask": 1.0}})
    assert tl["duration_s"] == 10.0 and "scenes" not in tl and any("`edit.longer` changed nothing: its sound is one finished file" in one for one in shop.warnings)


@pytest.mark.parametrize("size", ["instagram/reel", "youtube/video-1080p"])
def test_somebody_who_speaks_on_camera_pauses_and_the_lips_stay_on_the_words(studio, size):   # noqa: F811
    tl = studio.film({"presenter": {"source": CLIP}, "beats": [{**one, "placement": "overlay"} for one in BEATS], "longer": {"ask": 0.5, "more": 1.5}}, size)
    assert tl["duration_s"] == pytest.approx(12.0, abs=0.05) and in_sync(studio.home, tl) > 0.95
    assert [one["least"] for one in tl["scenes"]][:2] == [0.0, 0.0]     # nothing is taken out of the middle of a picture with its sound


def test_a_pause_in_a_clip_goes_back_and_forth_over_its_quiet_frames(tmp_path, clip):   # noqa: F811
    made = video_engine.hold_in_clip(clip, tmp_path / "held.mp4", [(80, 15, 4), (200, 7, 30)], fps=FPS, frame=(90, 160))
    was, now = lit(clip), lit(made)
    assert len(now) == len(was) + 22 and not now[80:95].any() and (now[:80] == was[:80]).all() and (now[95:215] == was[80:200]).all() and (now[222:] == was[200:]).all()


def test_an_end_card_gets_longer_too_and_a_widget_moves_its_rows(shop):
    beats = [BEATS[0], {"id": "list", "widget": "kinetic-type-swap", "widget_vars": {"prefix": "We bake", "mode": "stack", "words": [{"text": "rye", "at": 4.0}, {"text": "wheat", "at": 5.0}]}, "start": 3.2, "end": 10.0}]
    tl = shop.film({**EDIT, "beats": beats, "end_card": {"mode": "sheet", "headline": "Warm from seven", "duration_s": 3}, "longer": {"ask": 0.5, "end_card": -0.5}})
    assert [w["at"] for w in tl["tracks"]["beats"][1]["widget_vars"]["words"]] == [4.5, 5.5]
    card = tl["tracks"]["end_card"]
    # the clips under it are measured, and another FFmpeg finds one of them some thousandths longer
    last = tl["scenes"][-1]
    assert (card["start"], card["duration_s"], tl["duration_s"]) == pytest.approx((10.5, 2.5, 13.0), abs=.02)
    assert last["id"] == "end_card" and (last["start"], last["end"]) == pytest.approx((10.5, 13.0), abs=.02)


def test_music_that_would_end_before_a_longer_film_goes_on_in_its_beat():
    t = np.arange(12 * audio.SR) / audio.SR
    beat = np.sin(2 * np.pi * 110 * t) * np.exp(-6 * (t % 0.5)) * (1 + (t % 2.0 < 0.5))     # a bar of two seconds
    longer = audio.goes_on(np.stack([beat, beat]), 0.7)
    assert longer.shape[1] / audio.SR - 12 == pytest.approx(2.0, abs=0.03)     # by a whole bar, so no beat falls out
    assert audio.goes_on(np.stack([beat, beat]), 30.0).shape[1] / audio.SR >= 42 and audio.goes_on(np.ones((2, audio.SR)), 2.0).shape[1] >= 3 * audio.SR


# --- a scene that never cuts and holds several screens -----------------------------------------------------

ONE_MOVE = """<template><div data-composition-id="wall" data-width="1080" data-height="1920">
<div data-step hidden><i id="wall-a">Closed</i><i id="wall-b">Back when the paint is dry</i></div><p id="wall-c">Open</p>
<script>const tl = window.OpenClipsTimeline.timeline({paused:true}); window.__timelines["wall"] = tl;</script></div></template>"""
SCREENS = [{"id": "sign", "rests": [1.0, 2.0], "shows": {"wall-a": [100, 200, 400, 90]}},
           {"id": "note", "rests": [4.0, 6.0], "shows": {"wall-a": [100, 200, 400, 90], "wall-b": [100, 400, 800, 90]}},
           {"id": "door", "rests": [8.0, 10.0], "shows": ["wall-c"]}]
WALL = {"beats": [{"id": "wall", "scene": "scenes/wall.html", "start": 0.0, "end": 10.0, "screens": SCREENS}],
        "audio": {"music_file": "inbox/music.wav", "sfx": [{"kind": "tap-1", "at": 0.95}, {"kind": "tap-1", "at": 5.95}, {"kind": "tap-1", "at": 7.0}]}}


@pytest.fixture
def wall(shop):   # noqa: F811
    shop.home.write(shop.home.path("scenes/wall.html"), ONE_MOVE.encode())
    return shop


def test_each_screen_of_a_scene_that_never_cuts_is_held_where_it_rests(wall):
    was, tl = wall.film(WALL), wall.film({**WALL, "longer": {"sign": 1.0, "note": 0.5}})
    assert [(one["id"], one["start"], one["end"], one["rests"]) for one in was["scenes"]] == [("sign", 0.0, 2.0, [1.0, 2.0]), ("note", 2.0, 6.0, [4.0, 6.0]), ("door", 6.0, 10.0, [8.0, 10.0])]
    assert "clock" not in was["tracks"]["beats"][0] and "music_waits" not in was["tracks"]["audio"]
    assert starts(tl) == {"wall": (0.0, 11.5)} and tl["duration_s"] == 11.5 and [(one["start"], one["end"]) for one in tl["scenes"]] == [(0.0, 3.0), (3.0, 7.5), (7.5, 11.5)]
    still = 2 - 1 / FPS, 6 - 1 / FPS     # the last frame of each rest
    assert np.allclose(tl["tracks"]["beats"][0]["clock"], [[still[0], still[0]], [still[0] + 1, still[0]], [still[1] + 1, still[1]], [still[1] + 1.5, still[1]]], atol=1e-3)
    assert [one["at"] for one in tl["tracks"]["audio"]["sfx"]] == [pytest.approx(s, abs=0.01) for s in (0.95, 7.45, 8.5)]     # what sounds before a rest belongs to the move, and what leads out of it to the next
    assert np.allclose(tl["tracks"]["audio"]["music_waits"], [[still[0], 1.0], [still[1], 0.5]], atol=1e-3) and "music_more_s" not in tl["tracks"]["audio"]


def test_a_screen_gets_shorter_only_where_it_rests_and_while_its_words_are_read(wall):
    tl = wall.film({**WALL, "longer": {"note": -9, "door": -1.0}})
    assert {one["id"]: one["least"] for one in tl["scenes"]} == {"sign": -0.5, "note": -0.5, "door": -1.0}     # half of a rest at the most, and the note has more to read. "Closed" was read before
    assert np.allclose(tl["tracks"]["beats"][0]["clock"], [[4.0, 4.0], [5.5, 6.0], [7.5, 8.0], [8.5, 10.0]], atol=1e-3)     # no move gets faster, and what drifts in the rest does not jump
    assert tl["duration_s"] == 8.5 and any("`edit.longer.note`" in one for one in wall.warnings)


@pytest.mark.parametrize("field, broken", [
    ("screens", {"id": "a"}), ("screens[0].id", [{"id": "a b", "rests": [1, 2]}]), ("screens[1].id", [{"id": "a", "rests": [1, 2]}, {"id": "a", "rests": [3, 4]}]),
    ("screens[0].rests", [{"id": "a", "rests": [2, 1]}]), ("screens[1].rests", [{"id": "a", "rests": [1, 3]}, {"id": "b", "rests": [2, 4]}]), ("screens[0].rests", [{"id": "a", "rests": [11, 12]}]),
    ("screens[0].shows", [{"id": "a", "rests": [1, 2], "shows": {"wall-a": [1, 2]}}]), ("", [{"id": "wall", "rests": [1, 2]}]), ("", [{"id": "end_card", "rests": [1, 2]}])])
def test_a_screen_that_cannot_be_is_refused_at_its_field(field, broken):
    with pytest.raises(timeline.Refused) as no:
        timeline._compile_beats({"beats": [{**WALL["beats"][0], "screens": broken}]})
    assert no.value.errors[0]["field"] == (f"edit.beats[0].{field}" if field else "edit.beats") and no.value.errors[0]["fix"]


def test_music_waits_with_the_scene_and_goes_on_where_it_stopped():
    t = np.arange(6 * audio.SR) / audio.SR
    tune = np.stack([0.2 * np.sin(2 * np.pi * 220 * t) * np.exp(-3 * (t % 1.0))] * 2)
    at, by, fade = 3 * audio.SR + 9000, audio.SR, int(audio.LOOP_FADE_S * audio.SR)
    longer, shorter = audio.waits(tune, at / audio.SR, 1.0), audio.waits(tune, at / audio.SR, -0.5)
    assert longer.shape[1] - tune.shape[1] == by and tune.shape[1] - shorter.shape[1] == by // 2
    assert np.array_equal(longer[:, :at], tune[:, :at]) and np.allclose(longer[:, at + by + fade:], tune[:, at + fade:])     # nothing else of it is touched
    assert np.allclose(shorter[:, at - by // 2 + fade:], tune[:, at + fade:]) and np.abs(np.diff(longer)).max() < 2 * np.abs(np.diff(tune)).max()     # and no click
    held = longer[0, at + fade:at + by]
    assert np.abs(np.fft.rfft(held)).argmax() * audio.SR / len(held) == pytest.approx(220, abs=3) and np.abs(held[-4800:]).max() < np.abs(held[:9600]).max()     # the tone rings on and dies away
    assert np.array_equal(longer, audio.waits(tune, at / audio.SR, 1.0))


def test_what_has_to_be_read_and_what_comes_last_keep_a_scene():
    beat = {"id": "one", "start": 2.0, "end": 9.0, "html": "<div id='root' data-last-reveal='3'><p>Now</p></div>"}
    assert seam_gate.read_until(beat) == 6.5 and seam_gate.read_until({**beat, "html": "<div id='root'><p>Now</p></div>"}) == 2.0
