"""An ad on the rhythm of an example: what is measured in it, what is refused because it is the example's, and that nothing of it
is in the new film or in any request."""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import ad_parts, ad_remake, audio, face, given, network
from adapters.providers import openclips_api
from core import agent_tools, data, jobs
from tests import adkit, corekit

pytestmark = pytest.mark.live_prices
WISH = {"looks": "A pair of brown slippers with white fur inside, no buckle and no words.", "promise": "bare feet stay warm on a cold floor", "brand": "Noor & Pine", "theirs": "Pike No. 2 / See the pothole.",
        "shots": "Bare feet step onto dark cold floorboards and the toes curl up. / closer middle / A foot slides slowly into the brown slipper beside the bed. / The two slippers stand alone on the floor in morning light.",
        "words": "Seven o'clock. / = / Better. / -", "line": "Shearling slippers", "facts": "They wake up at seven."}
NONE = {name: None for name in ("photos", "looks", "promise", "theirs", "brand", "shots", "words", "line", "address", "facts", "world", "music", "rights", "output")} | {"sound": "music", "model": "minimax-h3", "place": "auto"}


@pytest.fixture(scope="module")
def films(tmp_path_factory) -> dict[str, bytes]:
    folder = tmp_path_factory.mktemp("remake")
    tick = "aevalsrc='0.6*sin(2*PI*180*t)*exp(-18*mod(t,0.5))'"
    return {"example": adkit.film(folder / "example.mp4", [(1, 1.0), (2, 0.75), (3, 1.25), (4, 2.25)], sound=tick), "quick": adkit.film(folder / "quick.mp4", [(1, 1.5), (2, 1.5), (3, 1.0)], sound=None),
            "long": adkit.film(folder / "long.mp4", [(1, 31.0)], sound=None, size=(240, 426), fps="5"), "a": adkit.film(folder / "a.mp4", [(41, 4.0)]), "b": adkit.film(folder / "b.mp4", [(42, 4.0)]),
            "c": adkit.film(folder / "c.mp4", [(43, 4.0)]), "theirs": adkit.film(folder / "theirs.mp4", [(3, 4.0)]), "music": music(folder / "music.mp3")}


def music(path: Path) -> bytes:
    """Ten seconds that no example has."""
    at = np.arange(10 * audio.SR) / audio.SR
    wav = path.with_suffix(".wav")
    audio.write_wav(wav, np.stack([0.3 * np.sin(2 * np.pi * (220 + 40 * np.sign(np.sin(5 * at))) * at)] * 2))
    audio._run_ffmpeg(["-y", "-v", "error", "-i", str(wav), str(path)])
    return path.read_bytes()


def take(films, name="example", **options) -> dict:
    return ad_remake.take(films[name], {**NONE, "photos": [adkit.photo()], **WISH, **options}, {})


def refused(films, **options) -> given.Unusable:
    with pytest.raises(given.Unusable) as no:
        take(films, **options)
    return no.value


def finished(films, clips=("a", "b", "c"), tune=True, **options) -> tuple[dict, dict]:
    asked, taken = {**NONE, **WISH, **options}, take(films, **options)
    return taken, ad_remake.finish(films["example"], {**{f"clip-{n}": films[name] for n, name in enumerate(clips, 1)}, **({"music": films["music"]} if tune else {})}, {**asked, **taken["knows"]}, "mp4")


# --- the example --------------------------------------------------------------------------------------------

def test_the_example_alone_gives_its_rhythm_and_asks_for_one_shot_each(films):
    taken = ad_remake.take(films["example"], NONE, {})
    found = taken["plan"]["found"]
    assert [one["seconds"] for one in found["shots"]] == pytest.approx([1.0, 0.75, 1.25, 2.25], abs=0.05) and found["beats_a_minute"] == pytest.approx(120, abs=2) and found["shape"] == "9:16"
    assert taken["idea"]["with"]["shots"].count("<shot") == 4 and not taken["files"] and ad_remake.request("frame-1", taken, NONE) is None and ad_remake.request("music", taken, NONE) is None
    assert ad_remake.take(films["quick"], NONE, {})["plan"]["found"]["beats_a_minute"] is None


def test_one_long_tone_has_no_beat(tmp_path):
    hum = tmp_path / "hum.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=670:sample_rate=48000", "-t", "8", str(hum)], check=True)
    assert ad_remake._beat(hum, {"sound": True}) is None


def test_an_example_that_is_too_long_or_no_film_is_refused(films):
    with pytest.raises(given.Unusable, match="4 to 30 seconds"):
        ad_remake.take(films["long"], NONE, {})
    with pytest.raises(given.Unusable, match="finished video"):
        ad_remake.take(adkit.photo(), NONE, {})
    assert ad_remake._parts([0.2, 1.0, 1.3, 3.0], 3.2) == [(0.0, 1.0), (1.0, 3.2)] or ad_remake._parts([0.2, 1.0, 1.3, 3.0], 3.2) == [(0.0, 1.0), (1.0, 3.0), (3.0, 3.2)][:2]


# --- what is refused ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("options, field", [
    ({"words": "See the pothole. / = / Better. / -"}, "words"), ({"brand": "Pike No 2"}, "brand"), ({"line": "The new PIKE NO. 2"}, "line"),
    ({"shots": WISH["shots"].replace("the brown slipper", "the Pike No. 2 slipper")}, "shots"), ({"theirs": "It keeps you warm all night long", "line": "Warm all night long"}, "line"),
    ({"words": "See the potholes. / = / Better. / -"}, "words"), ({"line": "Before it saw you", "theirs": "Before it sees you"}, "line"),
    ({"brand": "Nestle", "theirs": "Nestlé"}, "brand"), ({"brand": "Argetu", "theirs": "Argeta"}, "brand"), ({"line": "Like a Pike at night"}, "line"), ({"line": "Soft.", "theirs": "Soft."}, "line")])
def test_what_stands_in_the_example_comes_back_nowhere(films, options, field):
    no = refused(films, **options)
    assert no.field == field and "comes from the example" in no.rule


def test_what_is_only_a_word_of_the_example_may_be_said(films):
    assert take(films, theirs="Soft. / Casa Olmo", line="Soft shearling", words="Seven, en casa. / = / Better. / -", facts="At seven.")["facts"]["films"]


def test_a_number_needs_somebody_who_said_it(films):
    no = refused(films, words="40 hours. / = / Better. / -", theirs="-")
    assert no.field == "facts" and "40" in no.rule and "never taken over" in no.fix
    assert refused(films, facts=None).field == "facts", "a number in words counts too"
    assert take(films, line="Warm since 1987", facts="We make them since 1987. They wake up at seven.")["facts"]["films"]


@pytest.mark.parametrize("options, field", [
    ({"photos": []}, "photos"), ({"photos": [b"no picture"]}, "photos"), ({"photos": [adkit.photo(size=(300, 900))]}, "photos"), ({"photos": [adkit.photo()] * 4}, "photos"), ({"looks": "slippers"}, "looks"),
    ({"promise": None}, "promise"), ({"theirs": None}, "theirs"), ({"brand": None}, "brand"), ({"shots": "One foot steps onto the cold floor boards."}, "shots"), ({"shots": "closer middle / closer left / closer up / closer down"}, "shots"), ({"shots": WISH["shots"].replace("closer middle", "closer")}, "shots"), ({"shots": WISH["shots"].replace("closer middle", "closer there")}, "shots"),
    ({"shots": WISH["shots"].rsplit(" / ", 1)[0] + " / closer middle"}, "shots"),
    ({"words": "One / Two"}, "words"), ({"words": "- / - / - / Buy now"}, "words"), ({"words": "This line can not be read in one second at all / - / - / -"}, "words"), ({"brand": "A brand with a name that goes on and on and on and never comes to an end at all"}, "brand")])
def test_what_cannot_be_made_is_refused_before_a_price(films, options, field):
    assert refused(films, **options).field == field


def test_a_face_on_a_photo_needs_the_persons_word(films, monkeypatch):
    monkeypatch.setattr(face, "available", lambda: True)
    monkeypatch.setattr(face, "detect_face_boxes", lambda picture, **_: [{"x": 10, "y": 10, "w": 90, "h": 120, "score": 0.95}])
    no = refused(films)
    assert no.field == "rights" and no.ask == ad_remake.RIGHTS and take(films, rights="yes, that is me")["facts"]


# --- the requests ---------------------------------------------------------------------------------------------------

def test_the_requests_hold_the_product_and_nothing_of_the_example(films):
    taken, asked = take(films), {**NONE, **WISH}
    assert [one["shots"] for one in taken["facts"]["films"]] == [[0, 1], [2], [3]] and all(one["asked"] == 4 for one in taken["facts"]["films"])
    all_ = {step: ad_remake.request(step, taken, asked) for step in [*(f"{kind}-{n}" for kind in ("frame", "clip", "careful") for n in range(1, 7)), "music"]}
    assert {step for step, job in all_.items() if job} == {"frame-1", "frame-2", "frame-3", "clip-1", "clip-2", "clip-3", "music"}
    assert all_["frame-1"]["pictures"] == [{"input": "product1.png"}] and all_["frame-2"]["pictures"] == [{"input": "product1.png"}, {"from": "frame-1"}]
    assert "120 beats a minute" in all_["music"]["prompt"] and "bare feet stay warm" in all_["clip-1"]["prompt"] and "whole head" in all_["frame-1"]["prompt"]
    assert "bare feet" not in all_["clip-3"]["prompt"] and "does nothing by itself" in all_["clip-3"]["prompt"], "a product that nobody uses does nothing"
    assert not any(word in str(all_) for word in ("Pike", "pothole", "example")) and set(taken["files"]) == {"product1.png"} and all(len(job["prompt"]) < 2000 for step, job in all_.items() if job and "clip" in step)
    assert ad_remake.request("music", take(films, sound="none"), asked) is None and ad_remake.request("careful-1", taken, {**asked, "model": "seedance-2.6"})["resolution"] == "720p"


# --- the finished film -------------------------------------------------------------------------------------------------

def test_the_film_cuts_where_the_example_cuts(films, tmp_path):
    taken, done = finished(films)
    told = done["measured"]
    assert (told["width"], told["height"]) == (1080, 1920) and told["seconds"] == pytest.approx(5.25, abs=0.05) and told["cuts_wanted"] == pytest.approx([1.0, 1.75, 3.0], abs=0.05)
    assert told["against_example"]["frames_found"] == [] and told["against_example"]["frames"] == told["frames"] and told["against_example"]["looked_at"] >= 4 * 5 and told["loudness"] == pytest.approx(-14, abs=1.5)
    assert "Seven o'clock." in " ".join(done["said"]) and "Noor & Pine" in " ".join(done["said"]) and "bare feet stay warm" in done["warnings"][0]
    path = tmp_path / "film.mp4"
    path.write_bytes(done["blob"])
    looks = {at: ad_parts.still(path, given.measured(path), at, 640) for at in (0.9, 1.1, 2.9, 3.1)}
    assert all(float(np.abs(looks[a].astype(int) - looks[b].astype(int)).mean()) > 10 for a, b in ((0.9, 1.1), (2.9, 3.1)))


def test_an_end_that_nobody_could_read_makes_the_film_longer(films):
    taken = ad_remake.take(films["quick"], {**NONE, "photos": [adkit.photo()], **WISH, "shots": " / ".join(WISH["shots"].split(" / ")[k] for k in (0, 2, 3)), "words": "Seven. / Better. / -"}, {})
    assert taken["knows"]["parts"][-1] == pytest.approx([3.0, 5.0], abs=0.05) and "1.0 seconds more than the example" in taken["shown"][0]


def test_a_word_goes_with_the_cut_and_not_a_frame_later(films, tmp_path):
    """7.667 seconds are 184.008 frames: the old words stood on the first frame of the new shot."""
    path = tmp_path / "film.mp4"
    white = [np.full((1920, 1080, 3), 40, np.uint8)] * 30
    ad_parts.write(path, white, (1080, 1920), "24", "bt709")
    parts, edges = [[0.0, 7 / 24], [7 / 24, 16 / 24], [16 / 24, 1.0]], [0, 7, 16, 24]
    wishes = [{"words": "One.", "closer": False}, {"words": "Two.", "closer": False}, {"words": "", "closer": False}]
    ad_remake._drawn(tmp_path / "out.mp4", [(path, 0, False)] * 3, wishes, parts, edges, {"name": "End", "said": "", "address": ""}, (1080, 1920), ["auto"] * 3)
    looks = [one.copy() for one in ad_parts.frames(tmp_path / "out.mp4", (270, 480))]
    same = lambda a, b: float(np.abs(looks[a].astype(int) - looks[b].astype(int)).mean()) < 0.6   # noqa: E731
    assert same(0, 6) and not same(6, 7) and same(7, 15) and not same(15, 16) and looks[16].max() < 60, "nothing of the line before stands on the first frame of the end"


def test_the_music_is_taken_from_where_it_is_full():
    beat = np.random.default_rng(4).normal(0, 0.2, 10 * audio.SR)
    beat[:2 * audio.SR] *= 0.02                 # a thin beginning, five full seconds, and an end that dies away
    beat[7 * audio.SR:] *= 0.01
    tune = np.stack([beat] * 2)
    at = ad_remake._best_part(tune, 4 * audio.SR)
    assert 1.9 <= at / audio.SR <= 3.05 and ad_remake._hole(tune[:, at:at + 4 * audio.SR]) is None
    assert ad_remake._hole(tune[:, 3 * audio.SR:]) == pytest.approx(4.0, abs=0.3)


def test_a_place_for_all_or_one_for_each_shot(films):
    assert ad_remake._places({"place": "auto / low / high / left"}, 4) == ["auto", "low", "high", "left"] and ad_remake._places({}, 2) == ["auto", "auto"]
    assert refused(films, place="low / high").field == "place"


def test_a_nearer_shot_goes_where_it_is_sent_and_cuts_no_head(films, monkeypatch):
    plain, there = (ad_remake.settled(b"", {**NONE, **WISH, "shots": WISH["shots"].replace("closer middle", to)}) for to in ("closer middle", "closer down right"))
    assert plain == there and take(films, shots=WISH["shots"].replace("closer middle", "closer down right"))["knows"]["wishes"][1]["way"] == (1.0, 1.0), "another way costs nothing"
    taken = take(films)
    assert "free room on all four sides" in ad_remake.request("frame-1", taken, {**NONE, **WISH})["prompt"] and "free room" not in ad_remake.request("frame-2", taken, {**NONE, **WISH})["prompt"]
    asks = [ad_remake.compare(f"frame-{n}", taken, adkit.photo(), {})["ask"] for n in (1, 2)]
    assert "Shot 2 goes nearer" in asks[0] and "goes nearer" not in asks[1]
    wall = [np.full((960, 540, 3), 90, np.uint8)]
    monkeypatch.setattr(ad_parts, "_faces", lambda seen: [])
    assert ad_remake._nearer(wall, (0.5, 0.5)) == (0.5, 0.5) and ad_remake._nearer(wall, (0.0, 1.0)) == (0.0, 1.0)
    monkeypatch.setattr(ad_parts, "_faces", lambda seen: [(0.70, 0.05, 0.90, 0.2)])
    x, y, w, h = ad_remake._pixels(ad_remake._nearer(wall, (0.0, 0.5)), (540, 960))
    assert x + w >= 0.98 * 540 and y <= 0.05 * 960


def test_a_second_nearer_shot_is_nearer_still_and_a_third_is_refused(films, tmp_path):
    whole, once, twice = (ad_remake._pixels((0.5, 0.5), (1080, 1920), near)[2] for near in (0, 1, 2))
    assert whole == 1080 > once == 844 > twice == 711
    assert ad_remake._pixels((0.5, 0.5), (1080, 1920), 3)[2] == twice and refused(films, shots="A foot steps slowly onto the cold floor. / closer middle / closer left / closer left").field == "shots"
    path = tmp_path / "wide.mp4"
    ad_parts.write(path, [cv2.resize(adkit.scene(9, 0.0), (540, 960))] * 40, (540, 960), "24", "bt709")
    wishes = [{"words": "", "closer": n > 0, "way": (0.5, 0.5)} for n in range(3)]
    ad_remake._drawn(tmp_path / "out.mp4", [(path, 8 * n, n) for n in range(3)], wishes, [[0.0, 1 / 3], [1 / 3, 2 / 3], [2 / 3, 1.0]], [0, 8, 16, 24], {"name": "E", "said": "", "address": ""}, (540, 960), ["low"] * 3, tmp_path / "bare.mp4")
    looks = [one.copy() for one in ad_parts.frames(tmp_path / "bare.mp4", (540, 960))]
    x, y, w, h = ad_remake._pixels((0.5, 0.5), (540, 960), 2)
    assert float(np.abs(cv2.resize(looks[0][y:y + h, x:x + w], (540, 960)).astype(int) - looks[20].astype(int)).mean()) < 6


def test_a_head_that_is_cut_off_is_said_before_the_clip_and_with_the_film(films, monkeypatch):
    boxes = lambda x: lambda picture, **_: [{"x": x * picture.shape[1], "y": 0.2 * picture.shape[0], "w": 0.2 * picture.shape[1], "h": 0.12 * picture.shape[0], "score": 0.95}]   # noqa: E731
    monkeypatch.setattr(face, "available", lambda: True)
    for x, side in ((0.4, None), (0.75, "at the right"), (0.02, "at the left")):
        monkeypatch.setattr(face, "detect_face_boxes", boxes(x))
        assert ad_parts.cut_head(np.zeros((960, 540, 3), np.uint8)) == side
    monkeypatch.setattr(face, "detect_face_boxes", boxes(0.4))
    taken = take(films, rights="yes, that is me")
    monkeypatch.setattr(face, "detect_face_boxes", boxes(0.75))
    assert "head runs out of the picture at the right" in ad_remake.compare("frame-2", taken, adkit.photo(), {})["doubt"]


def test_the_film_keeps_a_shape_that_no_model_draws():
    assert ad_remake._size({"width": 864, "height": 1080}) == (1080, 1350) and ad_remake._size({"width": 1080, "height": 1920}) == (1080, 1920) and ad_remake._size({"width": 2560, "height": 1080}) == (1920, 810)


def test_a_picture_of_the_example_in_the_film_stops_it(films):
    with pytest.raises(given.Unusable, match="something of the example is in the new film"):
        finished(films, clips=("a", "theirs", "c"))


def test_a_sound_like_the_examples_is_said_and_never_keeps_a_paid_film_back(films, tmp_path):
    """Nothing of its sound was ever sent, so likeness is chance: two pieces with the same drum at the same speed."""
    (tmp_path / "x.mp4").write_bytes(films["example"])
    audio._run_ffmpeg(["-y", "-v", "error", "-i", str(tmp_path / "x.mp4"), "-vn", str(tmp_path / "x.mp3")])
    _, done = finished({**films, "music": (tmp_path / "x.mp3").read_bytes()})
    assert done["blob"] and "a little like the sound of the example" in " ".join(done["warnings"])


def test_no_music_means_none_also_when_it_is_paid_for(films, tmp_path):
    """The free way out of music that nobody likes."""
    path, heard = tmp_path / "x.mp4", []
    for tune in ("music", "none"):
        path.write_bytes(finished(films, sound=tune)[1]["blob"])
        heard.append(ad_parts.sound(path).mean(0)[:4 * audio.SR])
    assert abs(np.corrcoef(*heard)[0, 1]) < 0.7


def test_an_ad_of_their_own_can_be_the_example(tmp_path_factory, films, tmp_path):
    """The same brand on the same kind of end, drawn by this very tool: the letters are no picture of somebody else."""
    card = ad_parts.closing("Noor & Pine", "Shearling slippers", "", 1080, 1920)
    frames = []
    for n in range(100):
        frame = cv2.resize(adkit.scene(3 if n < 48 else 4, n / 48), (1080, 1920))
        if n >= 48:
            ad_parts.lay(frame, card, {"top": 270, "darker": 1.0}, 1.0)
        frames.append(frame)
    ad_parts.write(tmp_path / "own.mp4", frames, (1080, 1920), "24", "bt709")
    own = {**films, "example": (tmp_path / "own.mp4").read_bytes()}
    wish = {"shots": " / ".join(WISH["shots"].split(" / ")[k] for k in (0, 3)), "words": "Better. / -", "theirs": "Noor & Pine / Warm feet", "rights": "yes, it is our own ad"}
    assert refused(own, **{**wish, "rights": None}).ask == ad_remake.OWN_BRAND
    asked, taken = {**NONE, **WISH, **wish}, take(own, **wish)
    done = ad_remake.finish(own["example"], {"clip-1": films["a"], "clip-2": films["b"], "music": films["music"]}, {**asked, **taken["knows"]}, "mp4")
    assert done["measured"]["against_example"]["frames_found"] == []


def test_a_frame_of_the_example_is_no_photo_of_a_product(films, tmp_path):
    (tmp_path / "x.mp4").write_bytes(films["example"])
    stolen = ad_parts.png(cv2.resize(ad_parts.still(tmp_path / "x.mp4", given.measured(tmp_path / "x.mp4"), 2.3), (720, 1280)))
    no = refused(films, photos=[adkit.photo(), stolen])
    assert no.field == "rights" and "photo 2 shows the same thing as the example" in no.rule and no.ask == ad_remake.OWN_AD
    assert take(films, photos=[adkit.photo(), stolen], rights="yes, it is our own ad")["knows"]["own"]


def test_no_name_of_the_example_reaches_the_model_with_what_was_wrong(films):
    asked = {**NONE, **WISH}
    again = ad_remake.request("frame-2", {**take(films), "again": "it looks like the Pike No. 2 lamp, and a pike is written on it"}, asked)["prompt"]
    assert "Pike" not in again and "a pike" not in again and "looks like the that lamp" in again


def test_the_same_wish_in_another_spelling_is_paid_once():
    same = [ad_remake.settled(b"", {**NONE, **WISH, **more}) for more in ({}, {"looks": WISH["looks"].rstrip(".")}, {"words": "Other. / - / - / -"}, {"place": "low"}, {"brand": "Other"}, {"sound": "none"})]
    assert all(one == same[0] for one in same) and ad_remake.settled(b"", {**NONE, **WISH, "world": "A room."}) == ad_remake.settled(b"", {**NONE, **WISH, "world": "A room"})


def test_cuts_that_nobody_could_follow_are_named(films, tmp_path):
    adkit.film(tmp_path / "quick.mp4", [(1, 1.5), (2, 0.35), (3, 1.4), (4, 1.75)], sound=None)
    wish = {"shots": " / ".join(WISH["shots"].split(" / ")[k] for k in (0, 2, 3)), "words": "Seven. / Better. / -"}
    told = take({"example": (tmp_path / "quick.mp4").read_bytes()}, **wish)["warnings"]
    assert "1 cut less than 0.45 seconds after another" in " ".join(told)


def test_a_film_without_music_keeps_the_sound_of_what_is_seen(films):
    _, done = finished(films, tune=False, sound="none")
    assert done["measured"]["loudness"] is not None


def test_a_thing_is_found_again_turned_and_in_another_light():
    thing = cv2.GaussianBlur(np.random.default_rng(3).integers(0, 255, (400, 400), np.uint8), (0, 0), 3)
    turned = cv2.warpAffine(thing, cv2.getRotationMatrix2D((200, 200), 20, 0.8), (400, 400))
    find = cv2.SIFT_create(700)
    marks = [find.detectAndCompute(ad_remake._clear(one), None) for one in (thing, cv2.convertScaleAbs(turned, alpha=0.7, beta=20), cv2.GaussianBlur(np.random.default_rng(9).integers(0, 255, (400, 400), np.uint8), (0, 0), 3))]
    assert ad_remake._again(marks[0], marks[1]) >= ad_remake.FOUND > ad_remake._again(marks[0], marks[2])


# --- through the command --------------------------------------------------------------------------------------------------

def test_from_the_example_to_the_film_and_the_example_never_leaves(films, tmp_path, monkeypatch, only_keys):
    monkeypatch.setenv("OPENCLIPS_DRAFT_TOOLS", "1")
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test-key", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    service = adkit.Service([films["a"], films["b"], films["c"]], films["music"])
    monkeypatch.setattr(network, "request", service)
    ws, home = corekit.stage(tmp_path / "ws"), tmp_path / "home"
    monkeypatch.setattr(agent_tools.time, "sleep", lambda _s: corekit.work(ws) if ws.host.waiting else None)
    monkeypatch.setattr(jobs, "POLL_S", 0.0)
    home.mkdir()
    (home / "lamp.mp4").write_bytes(films["example"])
    (home / "slippers.png").write_bytes(adkit.photo())

    def call(**args):
        return agent_tools.call(ws, "remake-an-ad", {"input": str(home / "lamp.mp4"), **args}, wait_s=300)
    first = call()
    assert first["state"] == "look" and first["files"][0].endswith("example.jpg") and "--theirs" in first["next"]["command"] and not service.previews
    wish = {**WISH, "photos": str(home / "slippers.png")}
    asked = call(**wish)
    assert asked["state"] == "estimate" and "The example stays on this computer" in asked["next"]["ask"] and [one["file"].rsplit("/", 1)[1] for one in asked["estimate"]["leaves"]].count("product1.png") >= 1
    look = call(**wish, approve=asked["estimate"]["digest"], said="yes, make it")
    assert look["state"] == "look" and service.paid == ["image"] * 3, look
    done = call(**wish, frame="good")
    assert done["state"] == "done" and service.paid == ["image"] * 3 + ["video"] * 3 + ["audio"], done
    assert done["files"] == [str(home / "lamp-remake.mp4")] and films["example"] not in service.uploads
    sent = str([body for body in [*service.bodies, *service.previews]])
    assert "Pike" not in sent and "pothole" not in sent and "Noor" not in sent
    openclips_api.clear_cache()


def test_the_price_says_how_long_the_music_is_that_is_paid_for(monkeypatch):
    monkeypatch.setenv("OPENCLIPS_DRAFT_TOOLS", "1")
    assert f"{ad_remake.MORE_S} seconds longer than the film and at least 10 seconds" in data.agent_tool("remake-an-ad")["price"]["basis"]   # the site reckons its sum with it
