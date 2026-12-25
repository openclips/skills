"""New openings for a finished ad: where the old one ends, what a new one asks for, and that nothing after it changes."""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import ad_openings, ad_parts, audio, face, given, network
from adapters.providers import openclips_api
from core import agent_tools, data, jobs
from tests import adkit, corekit

pytestmark = pytest.mark.live_prices
SHOTS = "A knife presses into the dark crust and the crust cracks open. / A hand takes the last round loaf from an empty shelf."
WISH = {"shots": SHOTS, "promise": "the loaf has a dark open crust", "words": "Hear that? / -"}
NONE = {name: None for name in ("shots", "promise", "words", "until", "frames", "rights", "output")} | {"sound": "auto", "model": "minimax-h3", "number": "1", "place": "auto"}


@pytest.fixture(scope="module")
def films(tmp_path_factory) -> dict[str, bytes]:
    folder = tmp_path_factory.mktemp("ads")
    return {"ad": adkit.film(folder / "ad.mp4", [(1, 0.8), (2, 1.2), (3, 1.0), (4, 1.0)]), "one": adkit.film(folder / "one.mp4", [(21, 4.0)], sound="anoisesrc=amplitude=0.2:color=pink"),
            "two": adkit.film(folder / "two.mp4", [(22, 4.0)], sound=None), "short": adkit.film(folder / "short.mp4", [(23, 1.0)]),
            "mute": adkit.film(folder / "mute.mp4", [(1, 2.0), (3, 2.0)], sound=None, fps="30000/1001"), "still": adkit.film(folder / "still.mp4", [(1, 4.0)]),
            "wide": adkit.film(folder / "wide.mp4", [(1, 2.0), (3, 2.0)], size=(640, 360), fps="25")}


def finished(films, name="ad", clips=("one", "two"), **options):
    asked = {**NONE, **WISH, **options}
    taken = ad_openings.take(films[name], asked, {})
    step = ad_openings.CLIPS[asked["model"]]
    return taken, ad_openings.finish(films[name], {f"{step}-{n}": films[clip] for n, clip in enumerate(clips, 1)}, {**asked, **taken["knows"]}, "mp4")


def frames_of(blob: bytes, folder: Path, size=adkit.SIZE) -> list[np.ndarray]:
    path = folder / "look.mp4"
    path.write_bytes(blob)
    return [one.copy() for one in ad_parts.frames(path, size)]


def refused(films, name="ad", **options) -> given.Unusable:
    with pytest.raises(given.Unusable) as no:
        ad_openings.take(films[name], {**NONE, **WISH, **options}, {})
    return no.value


# --- before the price --------------------------------------------------------------------------------------

def test_the_ad_alone_shows_its_shots_and_asks_for_ideas(films):
    taken = ad_openings.take(films["ad"], NONE, {})
    assert taken["plan"]["found"]["cuts"] == [0.792, 2.0, 3.0] or taken["plan"]["found"]["cuts"] == pytest.approx([0.8, 2.0, 3.0], abs=0.03)
    assert taken["plan"]["opening"] == {"until": 2.0, "at_cut": True, "sound": "the ad's own"} and set(taken["idea"]["with"]) == {"shots", "promise", "words"}
    sheet = cv2.imdecode(np.frombuffer(taken["looks"]["sheet.jpg"], np.uint8), 1)
    assert set(taken["looks"]) == {"sheet.jpg", "end-of-opening.jpg"} and sheet.shape[0] > 4 * 300 and all(ad_openings.request(f"{kind}-1", taken, NONE) is None for kind in ("frame", "clip", "careful"))


def test_the_named_end_counts_and_the_answer_says_where_the_cuts_are(films):
    assert ad_openings.take(films["ad"], {**NONE, **WISH, "until": "2.04s"}, {})["knows"]["first"] == 48
    near = ad_openings.take(films["ad"], {**NONE, **WISH, "until": "2.2"}, {})
    assert near["knows"]["first"] == 53 and "0.21 seconds after the ad's cut at 2.00" in " ".join(near["warnings"]), "the named second counts, and the answer says so"
    far = ad_openings.take(films["ad"], {**NONE, **WISH, "until": "2,5"}, {})
    assert far["knows"]["first"] == 60 and "no cut at second 2.50" in " ".join(far["warnings"])
    assert "no cut at all" in " ".join(ad_openings.take(films["still"], {**NONE, **WISH, "words": None}, {})["warnings"])
    assert refused(films, until="3.9").field == refused(films, until="soon").field == "until"


@pytest.mark.parametrize("options, field", [
    ({"shots": "A knife."}, "shots"), ({"shots": " / ".join([SHOTS.split(" / ")[0] + f" {n}" for n in range(6)])}, "shots"),
    ({"shots": "A hand lifts a sign that reads fresh bread from the counter."}, "shots"), ({"shots": f"{SHOTS.split(' / ')[0]} / {SHOTS.split(' / ')[0]}"}, "shots"),
    ({"promise": None}, "promise"), ({"promise": "a b c / d e f / g h i"}, "promise"), ({"words": "One / Two / Three"}, "words"),
    ({"words": "This is a line that nobody on earth can read in two seconds / -"}, "words"), ({"words": "Чујеш ли 音 / -"}, "words"), ({"frames": "one"}, "frames"), ({"frames": "99"}, "frames"), ({"place": "middle"}, "place"), ({"place": "low / low / low"}, "place")])
def test_what_cannot_be_made_is_refused_before_a_price(films, options, field):
    assert refused(films, **options).field == field


def test_a_claim_in_the_new_words_is_named_because_nobody_can_check_it(films):
    warned = " ".join(ad_openings.take(films["ad"], {**NONE, **WISH, "words": "50 loaves left / Best in town"}, {})["warnings"])
    assert "“50 loaves left” speaks of" in warned and "a number" in warned and "“Best in town” speaks of" in warned


def test_a_face_in_the_frames_needs_the_right_to_show_it(films, monkeypatch):
    monkeypatch.setattr(face, "available", lambda: True)
    monkeypatch.setattr(face, "detect_face_boxes", lambda picture, **_: [{"x": 10, "y": 10, "w": 90, "h": 120, "score": 0.95}])
    no = refused(films)
    assert no.field == "rights" and no.ask == ad_openings.RIGHTS and refused(films, rights="I have to ask her first").field == "rights"
    assert ad_openings.take(films["ad"], {**NONE, **WISH, "rights": "yes, she signed a release"}, {})["plan"]["found"]["faces"]
    assert ad_openings.take(films["ad"], NONE, {})["idea"], "the first look costs nothing and sends nothing"


def test_a_file_that_is_no_ordinary_ad_is_refused(films, tmp_path):
    for blob, words in ((adkit.photo(), "finished video"), (b"text", "finished video"), (films["short"][:2000], "cannot be opened")):
        with pytest.raises(given.Unusable, match=words):
            ad_openings.take(blob, NONE, {})
    (tmp_path / "ad.mp4").write_bytes(films["ad"])
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "ad.mp4"), "-vf", "setpts='if(lt(N,40),N,N*1.7)/24/TB'", "-fps_mode", "vfr", "-an", str(tmp_path / "uneven.mp4")], check=True)
    with pytest.raises(given.Unusable, match="uneven frame rate"):
        ad_openings.take((tmp_path / "uneven.mp4").read_bytes(), NONE, {})


def test_the_requests_name_the_shot_its_end_and_the_whole_head(films):
    taken = ad_openings.take(films["ad"], {**NONE, **WISH}, {})
    still, clip = (ad_openings.request(step, taken, {**NONE, **WISH}) for step in ("frame-1", "clip-1"))
    assert "crust cracks open" in still["prompt"] and "whole head" in still["prompt"] and still["pictures"] == [{"input": "frame1.png"}, {"input": "frame2.png"}]
    assert "the loaf has a dark open crust" in clip["prompt"] and clip["frame"] == {"from": "frame-1"} and clip["seconds"] == 4 and "Hear that" not in str(still) + str(clip)
    assert len(clip["prompt"]) < 2000 and ad_openings.request("careful-1", taken, {**NONE, **WISH}) is None and ad_openings.request("clip-3", taken, {**NONE, **WISH}) is None
    careful = {**NONE, **WISH, "model": "seedance-2.6"}
    assert ad_openings.request("clip-1", taken, careful) is None and ad_openings.request("careful-1", taken, careful)["resolution"] == "720p"
    again = ad_openings.request("frame-1", {**taken, "again": "the loaf is cut already"}, {**NONE, **WISH})
    assert "the loaf is cut already" in again["prompt"]


# --- the finished files ---------------------------------------------------------------------------------------

def test_only_the_opening_differs_and_every_file_says_how(films, tmp_path):
    taken, done = finished(films)
    assert [f"{one['suffix']}.{one['ending']}" for one in done["files"]] == ["hook-01-hear-that.mp4", "hook-02-a-hand-takes-the.mp4", "test-plan-hear-that.md"]
    old = frames_of(films["ad"], tmp_path)
    for one in done["files"][:2]:
        new = frames_of(one["blob"], tmp_path)
        assert len(new) == len(old) == 96
        assert max(float(np.abs(a.astype(int) - b.astype(int)).mean()) for a, b in zip(old[48:], new[48:])) < 2.0
        assert min(float(np.abs(a.astype(int) - b.astype(int)).mean()) for a, b in zip(old[:48], new[:48])) > 15
    told = done["measured"]["versions"][0]
    assert done["measured"]["kept_frames"] == 48 and told["compared_frames"] == 48 and told["weakest_frame_db"] >= ad_openings.SAME_DB and told["sound_moved_ms"] == 0 and told["sound_error_db"] < -18
    plan = done["files"][2]["blob"].decode()
    assert "hook-01-hear-that" in plan and "first 2.0 seconds" in plan and "the loaf has a dark open crust" in done["warnings"][0] and "seedance-2.6" in done["warnings"][0]


def test_the_ads_own_sound_goes_on_or_makes_room(films, tmp_path):
    path = tmp_path / "x.mp4"

    def heard(blob):
        path.write_bytes(blob)
        return ad_parts.sound(path)
    old = heard(films["ad"])
    tone = lambda part: float(np.abs(np.fft.rfft(part.mean(0)[:audio.SR]))[330])   # noqa: E731
    kept, new = (heard(finished(films, sound=sound)[1]["files"][0]["blob"]) for sound in ("keep", "new"))
    assert tone(kept) == pytest.approx(tone(old), rel=0.25) and tone(new) < 0.2 * tone(old)
    after = slice(round(2.1 * audio.SR), round(3.9 * audio.SR))
    assert all(np.corrcoef(one.mean(0)[after], old.mean(0)[after])[0, 1] > 0.99 for one in (kept, new))
    told = " ".join(ad_openings.take(films["ad"], {**NONE, **WISH, "sound": "new"}, {})["warnings"])
    assert "starts hard" in told


def test_a_loud_noise_makes_room_for_the_ads_sound_and_nothing_is_cut_off(tmp_path):
    t = np.arange(3 * audio.SR) / audio.SR
    ad = np.stack([0.85 * np.sin(2 * np.pi * 220 * t)] * 2)
    noise = np.random.default_rng(3).normal(0, 0.05, ad.shape)
    noise[:, audio.SR:audio.SR + 2400] *= 18   # something falls down
    out = ad_openings._opening_sound(ad, noise, 2 * audio.SR, True, tmp_path)
    assert np.abs(out).max() <= 0.891 and np.abs(out - ad[:, :2 * audio.SR]).max() > 0.01
    quiet = ad_openings._opening_sound(ad * 0.2, noise * 0.2, 2 * audio.SR, True, tmp_path)
    assert np.abs(quiet).max() < 0.891


@pytest.mark.parametrize("name, size", [("mute", adkit.SIZE), ("wide", (640, 360))])
def test_another_rate_another_shape_and_an_ad_without_sound(films, tmp_path, name, size):
    taken, done = finished(films, name)
    old, new = frames_of(films[name], tmp_path, size), frames_of(done["files"][0]["blob"], tmp_path, size)
    assert len(old) == len(new) and done["measured"]["versions"][0]["weakest_frame_db"] >= ad_openings.SAME_DB
    path = tmp_path / "out.mp4"
    path.write_bytes(done["files"][0]["blob"])
    facts = given.measured(path)
    assert facts["sound"] == (name == "wide") and (facts["width"], facts["height"]) == size and taken["facts"]["shape"] == ("16:9" if name == "wide" else "9:16")


def test_a_sound_that_ends_before_the_opening_does_is_no_obstacle(films, tmp_path):
    (tmp_path / "ad.mp4").write_bytes(films["ad"])
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "ad.mp4"), "-af", "atrim=0:1", "-c:v", "copy", str(tmp_path / "early.mp4")], check=True)
    _, done = finished({**films, "early": (tmp_path / "early.mp4").read_bytes()}, "early")
    assert done["measured"]["kept_frames"] == 48 and len(done["files"]) == 3


def test_a_rest_that_lost_a_frame_is_never_handed_over(films, monkeypatch):
    real = ad_openings._same
    monkeypatch.setattr(ad_openings, "_same", lambda *a: real(*a)[:-1])
    with pytest.raises(RuntimeError, match="did not stay the same"):
        finished(films)
    monkeypatch.setattr(ad_openings, "_same", lambda *a: [30.0] * 48)
    with pytest.raises(RuntimeError, match="did not stay the same"):
        finished(films)


def test_a_sound_that_moved_is_never_handed_over():
    noise = np.random.default_rng(1).normal(0, 0.1, (2, 4 * audio.SR))
    assert ad_openings._same_sound(noise, noise.copy(), audio.SR)["sound_moved_ms"] == 0
    with pytest.raises(RuntimeError, match="moved by 480"):
        ad_openings._same_sound(noise, np.roll(noise, 480, axis=1), audio.SR)


def test_a_still_beginning_of_a_clip_is_left_out(tmp_path):
    path = tmp_path / "late.mp4"
    ad_parts.write(path, [np.roll(adkit.scene(5, 0.0), 9 * max(0, n - 30), axis=1) for n in range(108)], adkit.SIZE, "24", "bt709")
    assert ad_parts.begins(path, 3.0) == pytest.approx(1.2, abs=0.12) and ad_parts.begins(path, 4.0) == pytest.approx(0.45, abs=0.05), "never so late that the clip runs out"
    ad_parts.write(path, [adkit.scene(5, 1.0)] * 80, adkit.SIZE, "24", "bt709")
    assert ad_parts.begins(path, 2.0) == 0.0


def test_one_channel_stays_one_as_loud_as_it_was_and_a_late_picture_keeps_its_sound(films, tmp_path):
    old, new = tmp_path / "ad.mp4", tmp_path / "new.mp4"
    old.write_bytes(films["ad"])
    assert ad_parts.tracks(old)["channels"] == 1
    new.write_bytes(finished(films, sound="keep")[1]["files"][0]["blob"])
    raw = [np.frombuffer(audio._run_ffmpeg(["-v", "error", "-i", str(one), "-f", "f32le", "-ar", "48000", "-"], binary=True).stdout, np.float32)[3 * audio.SR:round(3.9 * audio.SR)] for one in (old, new)]
    assert ad_parts.tracks(new)["channels"] == 1 and np.sqrt((raw[1] ** 2).mean()) == pytest.approx(np.sqrt((raw[0] ** 2).mean()), rel=0.03)
    subprocess.run(["ffmpeg", "-v", "error", "-itsoffset", "0.0417", "-i", str(old), "-i", str(old), "-map", "0:v", "-map", "1:a", "-c", "copy", str(tmp_path / "late.mp4")], check=True)
    late = ad_parts.tracks(tmp_path / "late.mp4")["late"]
    assert late == pytest.approx(0.0417, abs=0.01) and ad_parts.sound(tmp_path / "late.mp4").shape[1] == pytest.approx(ad_parts.sound(old).shape[1] - late * audio.SR, abs=60)


def test_a_film_with_oblong_pixels_is_seen_as_people_see_it(films, tmp_path):
    (tmp_path / "ad.mp4").write_bytes(films["ad"])
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "ad.mp4"), "-vf", "scale=270:640,setsar=4/3", "-c:a", "copy", str(tmp_path / "oblong.mp4")], check=True)
    looks = [ad_parts.still(tmp_path / name, given.measured(tmp_path / name), 0.5) for name in ("ad.mp4", "oblong.mp4")]
    assert looks[0].shape == looks[1].shape and float(np.abs(looks[0].astype(int) - looks[1].astype(int)).mean()) < 6


@pytest.mark.parametrize("one, two", [({"until": "3"}, {"until": "3.0s"}), ({"until": "2,40"}, {"until": "2.4"}), ({"frames": "0.5, 2.80"}, {"frames": "0.50 / 2.8"}), ({"words": "A / B"}, {"words": "C / D"}), ({"place": "low"}, {})])
def test_the_same_wish_in_another_spelling_is_paid_once(one, two):
    assert ad_openings.settled(b"", {**NONE, **WISH, **one}) == ad_openings.settled(b"", {**NONE, **WISH, **two})
    assert ad_openings.settled(b"", {**NONE, **WISH, "until": "3.1"}) != ad_openings.settled(b"", {**NONE, **WISH, "until": "3"})


def test_a_request_that_the_model_would_not_take_is_refused_before_the_price(films):
    assert "letters too long" in refused(films, promise=" ".join(["the loaf has a dark open crust"] * 40)).rule


def test_a_small_face_in_the_ad_is_a_face_too(films, monkeypatch):
    monkeypatch.setattr(face, "available", lambda: True)
    monkeypatch.setattr(face, "detect_face_boxes", lambda picture, **_: [{"x": 10, "y": 10, "w": 12, "h": 0.03 * picture.shape[0], "score": 0.93}])
    assert refused(films).field == "rights"


def test_a_clip_that_is_too_short_is_said(films):
    with pytest.raises(given.Unusable, match="shorter than the opening"):
        finished(films, clips=("short", "two"))


# --- the words --------------------------------------------------------------------------------------------------

def test_words_keep_off_a_face_and_go_where_they_are_sent(monkeypatch):
    words = ad_parts.line("Hear that?", 1080, 1920)
    calm = [np.full((480, 270, 3), 60, np.uint8)] * 3
    high, low = (ad_parts.place(words, calm, 1080, 1920, where)["top"] for where in ("high", "low"))
    assert high < 500 < 800 < low
    monkeypatch.setattr(ad_parts, "_faces", lambda seen: [(0.3, 0.1, 0.7, 0.4)])
    spot = ad_parts.place(words, calm, 1080, 1920)
    assert spot["clear"] and spot["top"] > 0.4 * 1920


def test_words_do_not_stand_where_somebody_comes_through():
    still = [np.full((960, 540, 3), 60, np.uint8) for _ in range(12)]
    for n, frame in enumerate(still):   # something bright comes down the upper third
        cv2.circle(frame, (270, 120 + 20 * n), 40, (200, 200, 200), -1)
    assert ad_parts.place(ad_parts.line("Hear that?", 1080, 1920), still, 1080, 1920)["top"] > 700


def test_an_end_gets_smaller_before_it_lies_on_the_product():
    wall = np.full((540, 960, 3), 95, np.uint8)
    wall[120:, 200:610] = np.random.default_rng(7).integers(0, 255, (420, 410, 3), np.uint8)   # a thing that leaves a little room beside it
    wall[260:, 610:] = np.random.default_rng(8).integers(0, 255, (280, 350, 3), np.uint8)
    block, spot = ad_parts.set_end("Taller Ribera", "Sillas antiguas restauradas", "tallerribera.example", [wall] * 3, 1920, 1080)
    left, top = (1920 - block["wide"]) / 2 + spot["shift"], spot["top"]
    assert not spot["on"] and (left >= 1215 and top + block["high"] <= 525 or top + block["high"] <= 245), (spot, block["wide"], block["high"])


def test_words_in_a_wide_film_may_go_to_the_calm_side():
    wall = [np.full((540, 960, 3), 90, np.uint8)] * 3
    noise = np.random.default_rng(2).integers(0, 255, (540, 620, 3), np.uint8)
    wall = [np.hstack([noise, one[:, 620:]]) for one in wall]
    words = ad_parts.line("Sin prisa.", 1920, 1080)
    spot, frame = ad_parts.place(words, wall, 1920, 1080), np.zeros((1080, 1920, 3), np.uint8)
    ad_parts.lay(frame, words, spot, 1.0)
    assert spot["shift"] > 200 and frame[:, 960:].sum() > 5 * frame[:, :960].sum()


def test_words_are_dark_on_a_light_wall_and_light_on_a_dark_one():
    words = ad_parts.line("Everyone's asleep.", 1080, 1920)
    for shade, ink in ((215, ad_parts.DARK), (40, ad_parts.LIGHT)):
        ground = [np.full((960, 540, 3), shade, np.uint8)] * 3
        spot, frame = ad_parts.place(words, ground, 1080, 1920), np.full((1920, 1080, 3), shade, np.uint8)
        ad_parts.lay(frame, words, spot, 1.0)
        assert spot["ink"] == ink and (spot["darker"] == 0) == (shade > 200)
        assert (frame.min() < 60 and (np.abs(frame.astype(int) - shade) < 3).mean() > 0.95) if shade > 200 else frame.max() > 240
    assert ad_parts.typeset("Everyone's \"asleep\"") == "Everyone’s “asleep”"


def test_plain_words_are_no_claim_and_a_stone_wall_is_no_thing():
    assert ad_parts.drawn_claim("A woman rides a red bicycle along a stone wall") is None and ad_parts.drawn_claim("It heals every wound") == "heals" and ad_parts.drawn_claim("A sign on the wall") == "sign"
    stone = cv2.GaussianBlur(np.random.default_rng(6).integers(0, 255, (960, 540, 3), np.uint8), (0, 0), 1.2)
    assert not ad_parts.place(ad_parts.line("That is all.", 1080, 1920), [cv2.normalize(stone, None, 0, 255, cv2.NORM_MINMAX)] * 3, 1080, 1920)["on"]


def test_a_cut_can_go_into_a_pause_and_a_quiet_opening_is_said(films):
    voice = np.random.default_rng(3).normal(0, 0.15, (2, 6 * audio.SR))
    voice[:, round(2.4 * audio.SR):round(2.6 * audio.SR)] *= 0.01
    assert ad_parts.pauses(voice, 8.0) == [2.5] and ad_parts.pauses(voice, 2.0) == []
    _, done = finished(films, clips=("two", "one"), sound="new")
    assert done["measured"]["versions"][0]["quieter_db"] > 12 and "dB quieter than what follows" in " ".join(done["warnings"])


def test_no_line_has_a_word_alone_and_no_letter_is_small():
    words = ad_parts._broken("Four loaves left on the shelf", 90, ad_parts.WEIGHT, 700, 3)
    night = ad_parts._broken("Baked in the middle of the night", 90, ad_parts.WEIGHT, 900, 3)
    assert not any(line[-1] in ("in", "the", "of") for line in night[:-1]), "a small word belongs to the one after it"
    assert ad_parts.line("Don't wake them.", 1080, 1920)["high"] < 130, "three words stand on one line"
    assert all(len(line) > 1 for line in words) and ad_parts.line("Four loaves left on the shelf", 1080, 1920)["smallest"] >= 73
    assert ad_parts.listed("One / - / a/b ") == ["One", "-", "a/b"] and ad_parts.listed("") == [] and ad_parts.slug("Čuješ? It's Größe 5!") == "cujes-its-grosse-5"


# --- through the command ---------------------------------------------------------------------------------------------

@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys, films):
    monkeypatch.setenv("OPENCLIPS_DRAFT_TOOLS", "1")
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    service = adkit.Service([films["one"], films["two"]])
    monkeypatch.setattr(network, "request", service)
    ws = corekit.stage(tmp_path / "ws")
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws) if ws.host.waiting else None)
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    home = tmp_path / "home"
    home.mkdir()
    (home / "bakery.mp4").write_bytes(films["ad"])
    assert data.agent_tool("ad-variants")

    def call(**args):
        return agent_tools.call(ws, "ad-variants", {"input": str(home / "bakery.mp4"), **args}, wait_s=300)
    yield service, home, call
    openclips_api.clear_cache()


def test_from_the_ad_to_its_versions_under_one_yes(desk):
    service, home, call = desk
    first = call()
    assert first["state"] == "look" and first["files"][0].endswith("sheet.jpg") and "--promise" in first["next"]["command"] and not service.previews
    asked = call(**WISH)
    assert asked["state"] == "estimate" and [row["credits"] for row in asked["estimate"]["rows"]][-2:] == [39, 39] and not service.paid and not service.uploads
    assert "Opening 1: A knife presses" in asked["next"]["ask"] and "sheet.jpg" not in str(asked["estimate"]["leaves"])
    look = call(**WISH, approve=asked["estimate"]["digest"], said="yes, make them")
    assert look["state"] == "look" and service.paid == ["image", "image"]
    done = call(**WISH, frame="good")
    assert done["state"] == "done" and service.paid == ["image", "image", "video", "video"], done
    assert [Path(one).name for one in done["files"]] == ["bakery-hook-01-hear-that.mp4", "bakery-hook-02-a-hand-takes-the.mp4", "bakery-test-plan-hear-that.md"]
    assert not any("generateAudio" in str(body) for body in service.bodies) and films_unsent(service, home)
    other = call(**{**WISH, "words": "Last one. / -"})
    assert other["state"] == "done" and len(service.paid) == 4 and "bakery-hook-01-last-one" in other["files"][0]


def films_unsent(service, home) -> bool:
    return (home / "bakery.mp4").read_bytes() not in service.uploads
