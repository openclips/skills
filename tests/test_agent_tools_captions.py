"""`add-captions-to-video` (ADR-0017): one price for the transcript, and everything else drawn here. The films are made by
ffmpeg, among them the kinds on which counting frames goes wrong, and the transcripts are written by hand."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import caption_file, caption_place, caption_times, caption_words, captions, given
from adapters.providers import openclips_api
from core import agent_tools, data
from tests.corekit import ROOT
from tests.test_agent_tools_parts import Transcripts, at_work

SLUG = "add-captions-to-video"
FILE = next((path for folder in ("packs", "drafts") if (path := ROOT / folder / "agent-tools" / f"{SLUG}.yaml").is_file()), None)
pytestmark = [pytest.mark.live_prices, pytest.mark.skipif(FILE is None, reason=f"{SLUG} is not in this repository")]
YES = "yes, write them (yes, do it)"
TONE = ("-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000")
X264 = ("-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac")


def run(*words) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, words)], check=True, stdin=subprocess.DEVNULL, capture_output=True).stdout


def picture(size: str, rate: int = 24) -> tuple[str, ...]:
    return "-f", "lavfi", "-i", f"color=0x3A6A8A:size={size}:rate={rate}"


def timed(text: str, start: float = 0.5, each: float = 0.3, pause: float = 0.0) -> list[dict]:
    """Words said one after another. A `|` is a breath, as long as `pause`."""
    out, at = [], start
    for word in text.split():
        if word == "|":
            at += pause
            continue
        out.append({"word": word, "start": round(at, 3), "end": round(at + each - 0.02, 3)})
        at += each
    return out


@pytest.fixture(scope="module")
def films(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("films")
    out = {name: folder / f"{name}.mp4" for name in ("tall", "wide", "square", "portrait", "mute", "silent", "tiny", "trimmed", "late", "turned", "narrow",
                                                     "large", "deep", "tracked", "gap")} | {"uneven": folder / "uneven.webm", "phone": folder / "phone.mov"}
    run(*picture("360x640"), *TONE, "-t", "4", *X264, out["tall"])
    run(*picture("640x360", 30), *TONE, "-t", "4", "-g", "60", *X264, out["wide"])
    run(*picture("400x400"), *TONE, "-t", "2", *X264, out["square"])
    run(*picture("400x500"), *TONE, "-t", "2", *X264, out["portrait"])
    run(*picture("360x640"), "-t", "1", *X264, out["mute"])
    run(*picture("360x640"), "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "1", *X264, out["silent"])
    run(*picture("120x200"), *TONE, "-t", "1", *X264, out["tiny"])
    run("-ss", "0.7", "-i", out["wide"], "-c", "copy", out["trimmed"])
    run("-itsoffset", "0.5", *picture("640x360", 30), *TONE, "-t", "4", *X264, out["late"])
    run("-display_rotation", "90", "-i", out["wide"], "-c", "copy", out["turned"])
    run(*picture("360x288", 25), *TONE, "-t", "3", "-vf", "setsar=64/45", *X264, out["narrow"])
    run("-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24", *TONE, "-t", "2", *X264, out["large"])
    run(*picture("640x360"), *TONE, "-t", "2", "-c:v", "libx265", "-x265-params", "log-level=error:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc",
        "-pix_fmt", "yuv420p10le", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc", "-c:a", "aac", out["deep"])
    run(*picture("640x360", 30), *TONE, "-t", "5", "-vf", "select='not(between(t,2,3))'", "-fps_mode", "passthrough", *X264, out["gap"])
    run(*picture("640x360", 30), *TONE, "-t", "4", "-vf", "select='lt(n,40)+not(mod(n,4))'", "-fps_mode", "passthrough", "-c:v", "libvpx", "-deadline",
        "realtime", "-c:a", "libopus", out["uneven"])
    run(*picture("360x640"), *TONE, "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", out["phone"])
    (folder / "old.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nhello\n")
    run("-i", out["tall"], "-i", folder / "old.srt", "-map", "0", "-map", "1", "-c", "copy", "-c:s", "mov_text", out["tracked"])
    return out


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    monkeypatch.setenv(data.DRAFT_TOOLS_ENV, "1")
    service = Transcripts(timed("You close it with a quiet minute of your own.", 0.4))
    ws = at_work(monkeypatch, tmp_path, only_keys, service)
    home = tmp_path / "home"
    home.mkdir()

    def call(path, **args):
        kept = home / Path(path).name
        if not kept.exists():
            kept.write_bytes(Path(path).read_bytes())
        return agent_tools.call(ws, SLUG, {"input": str(kept), "where": "service", **args}, wait_s=20.0)   # the free way is in test_agent_tools_here.py

    def buy(path, **args):
        asked = call(path, **args)
        assert asked["state"] == "estimate", asked
        return call(path, approve=asked["estimate"]["digest"], said=YES, **args)
    yield type("Desk", (), {"service": service, "ws": ws, "home": home, "call": staticmethod(call), "buy": staticmethod(buy)})
    openclips_api.clear_cache()


# --- the money -----------------------------------------------------------------------------------------------

def test_the_price_is_for_the_sound_and_nothing_leaves(desk, films):
    out = desk.call(films["tall"])
    (row,) = out["estimate"]["rows"]
    assert out["state"] == "estimate" and row["credits"] == 1 and agent_tools.code(out) == 3
    assert desk.service.asked == desk.service.uploads == desk.service.paid == []
    assert "only its sound" in out["next"]["ask"] and "captions already" not in out["next"]["ask"] and captions.SAY_SCRIPT in out["next"]["ask"]
    assert captions.SAY_SCRIPT not in desk.call(films["tall"], language="en")["next"]["ask"]
    assert not list(desk.home.glob("*captions*"))


def test_a_yes_pays_once_and_every_look_after_it_is_free(desk, films):
    out = desk.buy(films["tall"], language="en")
    assert out["state"] == "done", out
    assert [Path(f).name for f in out["files"]] == ["tall-captions.mp4", "tall-captions.srt"]
    assert desk.service.paid == [{"creativeId": 501, "language": "en"}] and desk.service.uploads[0][:4] == b"RIFF"
    for change in ({}, {"style": "word"}, {"style": "plate", "place": "high"}, {"names": "Quiet"}):
        again = desk.call(films["tall"], language="en", **change)
        assert again["state"] == "done" and "nothing was charged now" in again["did"]
    assert len(desk.service.paid) == 1
    assert desk.call(films["tall"], language="de")["state"] == "estimate"   # another transcript, so another price
    for more in again["also"]:
        assert more["costs"] == "$0.00" and "--language en" in more["command"]


def test_the_sound_that_leaves_starts_with_the_film(films):
    taken = captions.take(films["late"].read_bytes(), {}, {})
    sound = np.frombuffer(taken["sends"]["blob"][44:], np.int16)
    assert taken["sends"]["job"]["seconds"] == pytest.approx(4.0, abs=0.05) == len(sound) / captions.HZ
    behind = films["late"].with_name("behind.mp4")   # and when the sound comes later than the picture, the time before it is silence
    run("-itsoffset", "1", *TONE, *picture("360x640"), "-map", "1:v", "-map", "0:a", "-t", "3", *X264, behind)
    late = np.frombuffer(captions.take(behind.read_bytes(), {}, {})["sends"]["blob"][44:], np.int16)
    assert np.abs(late[:int(0.9 * captions.HZ)].astype(int)).max() < 200 < np.abs(late[int(1.1 * captions.HZ):].astype(int)).max()


# --- what stops before the price --------------------------------------------------------------------------------

@pytest.mark.parametrize("film, args, words", [
    ("mute", {}, "no sound"), ("silent", {}, "silent"), ("tiny", {}, "too few"), ("tracked", {}, "as a track"),
    ("tall", {"language": "hi"}, "Devanagari"), ("tall", {"language": "ar"}, "Arabic"), ("tall", {"language": "cnr"}, "not a language that the transcript knows"),
    ("tall", {"language": "es-MX"}, "not a language code"), ("tall", {"names": "कोरा"}, "no letter"), ("tall", {"names": " , "}, "holds no name"),
    ("tall", {"style": "bouncy"}, "one of"), ("tall", {"output": "captions.txt"}, "MP4"),
])
def test_what_cannot_work_is_refused_before_any_price(desk, films, film, args, words):
    out = desk.call(films[film], **args)
    assert agent_tools.code(out) == 1 and words in out["errors"][0]["rule"] + str(out["errors"][0]), out["errors"]
    assert out["errors"][0]["fix"] and "nothing was paid" in out["did"]
    assert desk.service.asked == desk.service.uploads == []


def test_a_file_that_is_no_video_and_one_that_is_too_long(desk, films):
    note = desk.home / "photo.jpg"
    note.write_bytes(b"\xff\xd8\xff" + b"0" * 50)
    assert "not a video" in desk.call(note)["errors"][0]["rule"]
    with pytest.raises(given.Unusable, match="at most 0.05 minutes, and this video has 0.1"):
        captions.take(films["tall"].read_bytes(), {}, {"audio": {"max_seconds": 3}})
    assert data.model(data.agent_tool(SLUG)["price"]["paid"]["model"])["takes"]["audio"]["max_seconds"] > 60


def test_a_video_that_has_its_captions_from_here_gets_no_second_set(desk, films):
    made = desk.buy(films["tall"])["files"][0]
    out = agent_tools.call(desk.ws, SLUG, {"input": made})
    assert agent_tools.code(out) == 1 and "captions already" in out["errors"][0]["rule"] and "original" in out["errors"][0]["fix"]


def test_the_longest_video_of_the_data_file_is_the_one_of_the_model():
    tool = data.agent_tool(SLUG)
    assert tool["limits"]["longest"]["seconds"] == data.model(tool["price"]["paid"]["model"])["takes"]["audio"]["max_seconds"]


# --- a transcript that cannot be drawn ---------------------------------------------------------------------------

@pytest.mark.parametrize("heard", [[], [{"word": "[Music]", "start": 0, "end": 2}], timed("Music"), timed("МУЗЫКАЛЬНАЯ ЗАСТАВКА"), timed("♪ ♪")])
def test_music_alone_ends_with_a_plain_sentence(desk, films, heard):
    desk.service.words = heard
    out = desk.buy(films["tall"])
    assert agent_tools.code(out) == 1 and "nobody speaks" in out["errors"][0]["rule"] and "the transcript was made" in out["did"]
    assert not list(desk.home.glob("*captions*"))


def test_letters_that_no_font_has_are_said_and_the_words_are_kept(desk, films):
    desk.service.words, desk.service.language = timed("इसी छाते ने"), "hi"
    out = desk.buy(films["tall"])
    assert "no font here has" in out["errors"][0]["rule"] and json.loads(Path(out["files"][0]).read_text())["words"]


# --- names ----------------------------------------------------------------------------------------------------------

def name(text: str, names: str, language: str = "en"):
    words, changes, doubts = caption_words.named(timed(text), caption_words.names_of(names), language)
    return " ".join(w["word"] for w in words), changes, [(d["heard"], d["name"]) for d in doubts]


@pytest.mark.parametrize("heard, names, written", [
    ("Three drops of Open Clips, daily.", "OpenClips", "Three drops of OpenClips, daily."),
    ("I love open clips.", "OpenClips", "I love OpenClips."),
    ("We use Cora Linnen's towels", "Kora Linen", "We use Kora Linen's towels"),
    ("the coral in towel", "coral in=Kora Linen", "the Kora Linen towel"),
    ("get it from bolt today", "Bolt", "get it from Bolt today"),
    ("\"openclips\" is here", "OpenClips", "\"OpenClips\" is here"),
    ("roses bloom", "Bloom, bloom=bloom", "roses bloom"),
])
def test_a_name_is_spelled_as_it_was_given(heard, names, written):
    assert name(heard, names)[0] == written


def test_a_name_keeps_the_ending_that_the_language_gives_it():
    assert name("Probaj Openclipsa odmah", "OpenClips", "sr")[0] == "Probaj OpenClipsa odmah"


@pytest.mark.parametrize("heard, names, told", [
    ("the bolt is loose but Bolt is fast", "Bolt", []), ("our bolts and nuts", "Bolt", [("bolts", "Bolt")]), ("a human being at the core", "Lumen, Kora", [("core", "Kora")]),
    ("visit our site", "Syte", [("site", "Syte")]), ("I crave coffee", "Krave", [("crave", "Krave")]), ("Hello Merlin again", "Marlin", [("Merlin", "Marlin")]),
])
def test_a_word_that_is_not_the_name_is_left_alone_and_a_near_one_is_told(heard, names, told):
    assert name(heard, names) == (heard, [], told)


def test_the_answer_says_which_words_became_a_name_and_how_to_settle_a_doubt(desk, films):
    desk.service.words = timed("Three drops of Open Clips and Merlin sleeps well.", 0.2)
    out = desk.buy(films["wide"], names="OpenClips, Marlin, Zebra")
    assert "OpenClips is written as you gave it, where the transcript had Open Clips." in out["did"]
    assert any('add "Merlin=Marlin" to --names' in w for w in out["warnings"]) and "Zebra was not heard in this video, and nothing in it sounds like it." in out["warnings"]
    assert "OpenClips" in Path(out["files"][1]).read_text() and "Open Clips" not in Path(out["files"][1]).read_text()


# --- phrases and lines ---------------------------------------------------------------------------------------------------

def cut(words: list[dict], size=(1080, 1920), language="en") -> list[list[str]]:
    return [[" ".join(line) for line in one["lines"]] for one in captions.set_captions(words, {"style": "clean"}, *size, language)]


def test_a_caption_ends_where_the_speaker_breathes():
    said = timed("Your day ends when you say it ends, | not when the shift lets you go, | not when the sun decides.", pause=0.4)
    assert cut(said) == [["Your day ends", "when you say it ends"], ["not when the shift", "lets you go"], ["not when the sun decides"]]
    assert cut(said, (1920, 1080)) == [["Your day ends when you say it ends"], ["not when the shift lets you go"], ["not when the sun decides"]]


@pytest.mark.parametrize("size", [(1080, 1920), (1080, 1080), (1080, 1350), (1920, 1080), (720, 1280)])
def test_no_word_stands_alone_no_line_ends_on_an_article_and_every_line_fits(size):
    text = ("My mornings used to take an hour. | Now I press in two drops of the serum, wait until it stops shining, | and I'm out the door before the "
            "coffee is cold. | That's it. That's the whole routine, | and a friend of mine does the same with a tin of balm that she keeps in the car.")
    said = timed(text, each=0.24, pause=0.5)
    px, room = captions.setting(*size)
    letters, left = captions.Type(px, captions.STYLES["clean"]["weight"]), captions.area(*size)[0]
    found = cut(said, size)
    assert " ".join(re.sub(r"[.,]", "", line) for one in found for line in one) == re.sub(r"[.,]", "", text.replace(" |", ""))
    for one in found:
        assert len(one) <= 2 and all(len(line.split()) > 1 for line in one), one
        assert not any(line.split()[-1] in ("a", "the", "an", "my", "of") for line in one), one
        assert all(letters.width(line) <= room * caption_words.TIGHT + 0.5 and room <= size[0] - 2 * left for line in one)   # a wider one is drawn smaller


def test_one_word_between_two_silences_stands_alone_and_a_long_word_is_made_smaller():
    assert cut([*timed("Zero excuses."), {"word": "Peak.", "start": 9.0, "end": 9.6}]) == [["Zero excuses"], ["Peak"]]
    word = "Donaudampfschifffahrtsgesellschaftskapitänsmütze"
    look = captions.STYLES["clean"]
    pictures = captions.stills(captions.layout({"lines": [[word]]}, look, 66, 1080), look)
    assert pictures[0].shape[1] == 1080 and pictures[0][:, :8, 3].max() < 40


def test_a_name_of_two_words_stays_on_one_line():
    words, *_ = caption_words.named(timed("I washed all of it with Cora Linen soap yesterday evening"), caption_words.names_of("Cora Linen"), "en")
    assert any("Cora Linen" in line for one in cut(words) for line in one)


def test_the_srt_has_the_words_of_the_picture_with_its_full_stops():
    text = caption_words.srt(captions.set_captions(timed("You close it with a quiet minute. | Then go.", pause=61.5), {"style": "clean"}, 1080, 1920, "en"))
    blocks = text.strip().split("\n\n")
    assert blocks[0].startswith("1\n00:00:00,000 --> 00:00:0") and "minute." in blocks[0]
    assert blocks[-1].split("\n")[1].startswith("00:01:04,") and blocks[-1].endswith("Then go.")


@pytest.mark.parametrize("heard, language, written", [
    ("It costs $ 19 .99 today", "en", "It costs $19.99 today"), ("save 20 % now", "en", "save 20% now"), ("nur 49 € im Monat", "de", "nur 49\u00a0€ im Monat"),
    ("only 1 ,965 euros", "en", "only 1,965 euros"), ("at 7 :30 sharp", "en", "at 7:30 sharp"), ("Q & A for the # 1 brand", "en", "Q & A for the #1 brand"),
    ("- it 's here", "en", "it's here"),
])
def test_numbers_and_prices_that_come_in_pieces_are_whole_again(heard, language, written):
    assert " ".join(w["word"] for w in caption_words.spoken(timed(heard), language)) == written


def test_a_number_can_be_set_right_and_stays_with_its_unit():
    assert name("it is nineteen ninety nine or 1,965 dollars", "nineteen ninety nine=$19.99, 1,965=$1,965; Kora")[0] == "it is $19.99 or $1,965 dollars"
    for each in (0.2, 0.3, 0.45):
        said = timed("It takes me about 20 minutes and saves nearly 300 dollars in every 12 months of the year", each=each)
        lines = [line for one in cut(said) for line in one]
        assert not any(re.search(r"\d$", line) for line in lines), lines


def test_a_very_fast_passage_has_fewer_and_longer_captions():
    said = timed("so you just open the app pick a photo type two words and it makes the whole video for you before your coffee is ready", each=0.13)
    found = captions.set_captions(said, {"style": "clean"}, 1080, 1920, "en")
    lasts = [b["start"] - a["start"] for a, b in zip(found, found[1:])]
    assert min(lasts) >= 0.6 and all(len(one["lines"]) <= 2 for one in found)
    assert [w["word"] for one in found for w in one["words"]] == [w["word"] for w in said]


def test_words_of_two_people_at_once_stay_in_order():
    mixed = [{"word": "Are", "start": 0.1, "end": 0.4}, {"word": "you", "start": 0.4, "end": 0.9}, {"word": "Yes.", "start": 0.3, "end": 0.5},
             {"word": "sure?", "start": 0.9, "end": 0.7}]
    words = caption_words.spoken(mixed, "en")
    assert [w["start"] for w in words] == sorted(w["start"] for w in words) and all(w["end"] > w["start"] for w in words)
    found = captions.set_captions(words, {"style": "clean"}, 1080, 1920, "en")
    assert all(a["end"] <= b["start"] for a, b in zip(found, found[1:]))


def test_a_croatian_transcript_in_other_letters_is_written_in_latin():
    assert [w["word"] for w in caption_words.spoken(timed("Човек Љубав ђак"), "hr")] == ["Čovek", "Ljubav", "đak"]
    assert captions.lacks("Žćčđš ñ ß Ő Човек Ђорђе Ωμέγα Ạ") == ""


# --- where the words stand ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("size, low", [((1080, 1920), 0.66), ((1080, 1080), 0.93), ((1080, 1350), 0.94), ((1920, 1080), 0.91)])
def test_the_words_keep_clear_of_what_the_apps_lay_over_the_picture(size, low):
    left, top, right, bottom, lowest = (v / s for v, s in zip(captions.area(*size), (size[0], size[1], size[0], size[1], size[1])))
    assert left >= 0.05 and right <= 0.95 and left == pytest.approx(1 - right) and top >= 0.05 and bottom <= low <= lowest + 0.01
    assert lowest < 0.76 or size[1] <= 1350


FAR = {"x": 0.35, "y": 0.15, "w": 0.3, "h": 0.22}
NEAR = {"x": 0.15, "y": 0.18, "w": 0.7, "h": 0.46}    # a close-up: its chin is lower than the place where words stand
TINY = {"x": 0.45, "y": 0.58, "w": 0.04, "h": 0.065}   # somebody far away in a crowd
BOUNDS = (0.14, 0.65, 0.75)


def stood(spans: list[tuple[float, float]], faces_at, cuts: list[float], place: str = "auto", height: float = 0.08, ends: tuple = ()) -> tuple[list[dict], list[dict]]:
    """Where captions of these times stand, for the faces that `faces_at` gives for a second, at 24 frames a second."""
    times = [n / 24 for n in range(int(spans[-1][1] * 24) + 24)]
    made = [{"words": [{"word": "Hello", "start": a + 0.02, "end": a + 0.3}, {"word": "there", "start": a + 0.4, "end": b - 0.1}], "start": a, "end": b,
             "lines": [["Hello", "there"]]} for a, b in spans]
    for one, word in zip(made, ends):
        one["words"][-1]["word"] = word
    boxes = [{"width": 0.6, "height": height}] * len(spans)
    pieces, _ = caption_place.settled(made, boxes, [faces_at(t) for t in times], times, cuts, BOUNDS, place)
    return pieces, made


def test_one_place_for_the_whole_film_when_no_face_is_in_it():
    pieces, _ = stood([(0.5, 1.4), (1.5, 2.4), (3.2, 4.0)], lambda t: [FAR], [3.0])
    assert {one["lower"] for one in pieces} == {0.65} and not any(one["bad"] or one["deep"] for one in pieces)


def test_a_face_in_the_next_shot_moves_nothing_in_this_one():
    pieces, _ = stood([(0.5, 1.4), (1.5, 2.95), (3.2, 4.0), (4.1, 5.0), (6.2, 7.0)], lambda t: [NEAR] if 3.0 <= t < 6.0 else [FAR], [3.0, 6.0])
    assert [one["lower"] for one in pieces][:2] == [0.65, 0.65] and pieces[-1]["lower"] == 0.65
    assert pieces[2]["lower"] == pieces[3]["lower"] > 0.7 and pieces[2]["deep"] and 3.0 <= pieces[2]["face"] < 3.4   # and the answer can name the second


def test_a_caption_that_goes_on_over_a_cut_has_a_place_in_each_shot():
    pieces, _ = stood([(2.0, 4.5)], lambda t: [NEAR] if t >= 3.0 else [], [3.0])
    assert [(one["caption"], one["lower"] > 0.7) for one in pieces] == [(0, False), (0, True)]


def test_nothing_jumps_in_the_middle_of_a_shot_for_a_small_face():
    pieces, _ = stood([(0.5, 1.4), (1.5, 2.4), (2.5, 3.4)], lambda t: [TINY] if t > 1.5 else [], [])
    assert len({one["lower"] for one in pieces}) == 1


def test_a_face_that_rises_after_a_cut_is_waited_for():
    """Two frames of a man who comes up from below: a caption that opens a sentence comes when he has passed. In the middle
    of a sentence nothing waits, because an empty frame there is worse."""
    def rising(t):
        return [{"x": 0.2, "y": max(0.15, 0.5 - (t - 2.0) * 3.0), "w": 0.35, "h": 0.27}] if t >= 2.0 else []
    pieces, made = stood([(0.2, 2.0), (2.0, 3.5)], rising, [2.0], ends=("so", "now"))
    assert made[0]["end"] == 2.0 and made[1]["start"] == 2.0
    pieces, made = stood([(0.2, 1.7), (2.0, 3.5)], rising, [2.0], ends=("so.", "now."))
    assert 2.0 < made[1]["start"] <= 2.2 and pieces[1]["lower"] == 0.65
    assert made[1]["start"] - made[0]["end"] >= caption_place.PAUSE_S - 0.002 and made[0]["end"] > 1.4   # and the pause before it does not flicker
    times = [n / 24 for n in range(96)]
    for t in times:
        if made[1]["start"] <= t < made[1]["end"]:
            assert caption_place.hidden(0.6, 0.08, np.array([pieces[1]["lower"]]), rising(t))[0] <= caption_place.TOUCH, t


def test_no_place_is_on_a_cheek_and_the_tip_of_a_chin_is_better_than_a_cheek():
    large = {"x": 0.23, "y": 0.02, "w": 0.34, "h": 0.87}   # a face that fills a wide picture
    pieces, _ = stood([(0.5, 2.0)], lambda t: [large], [], height=0.07)
    lower = pieces[0]["lower"]
    assert lower == 0.65 or lower > 0.7   # there is no free place here: a film this close has its words as low as they may go
    low = caption_place.hidden(0.4, 0.07, np.array([0.9, 0.55, 0.3]), [large])
    assert low[0] < 0.2 < 0.6 < min(low[1:])


def test_what_is_a_face_for_a_frame_or_two_is_none():
    shot, noodles = np.zeros(48, int), [[] for _ in range(48)]
    noodles[10], noodles[11] = [dict(NEAR)], [dict(NEAR)]
    assert not any(caption_place._steady(noodles, shot, 1))
    real = [[dict(NEAR)] if n > 5 else [] for n in range(48)]
    assert all(caption_place._steady(real, shot, 1)[6:])


def test_captions_that_follow_within_a_breath_leave_no_empty_frame():
    """In a sentence the first stays until the next one stands, also at a cut. Between two sentences a pause is half a second or none."""
    def ends(second, cuts=(), full=""):
        said = [{"words": [{"word": "so" + full, "start": 0.8, "end": 1.9}], "lines": [["so"]]}, {"words": [{"word": "now.", "start": second, "end": second + 1}], "lines": [["now"]]}]
        one, two = caption_words.timed(said, list(cuts))
        return one["end"], two["start"]
    assert ends(2.6) == (2.6, 2.6) and ends(2.6, full=".") == (2.6, 2.6)
    assert ends(3.6, full=".") == (pytest.approx(1.9 + caption_words.STAY_S), 3.6)
    assert ends(2.1, [2.0]) == (1.998, 1.998)       # just before the first frame of the new shot
    assert ends(2.05, [2.1]) == (2.098, 2.098)      # and not for a frame or two before it
    assert ends(2.6, [2.0]) == (2.6, 2.6)           # too early for the word: the caption goes on over the cut
    assert ends(3.6, [2.0], ".") == (1.998, 3.6)    # nobody speaks on: it ends with its shot


def test_a_place_that_the_person_names_is_kept():
    for place, lower in (("low", 0.65), ("high", 0.22), ("middle", 0.54)):
        assert [one["lower"] for one in stood([(0.5, 2.0)], lambda t: [NEAR], [], place)[0]] == [pytest.approx(lower)]


# --- cuts --------------------------------------------------------------------------------------------------------------------------

def test_a_caption_ends_with_its_shot_unless_the_speech_goes_on():
    one = captions.set_captions(timed("I told them I was too bored.", 0.0, 0.3), {"style": "clean"}, 1080, 1920, "en")
    assert one[-1]["end"] == pytest.approx(2.53)
    assert caption_words.timed([dict(one[-1])], [2.3])[0]["end"] == 2.298    # said before the cut
    assert caption_words.timed([dict(one[-1])], [1.0])[0]["end"] == 2.53   # still being said


def test_not_one_frame_of_the_next_shot_carries_the_old_caption(tmp_path):
    path, out = tmp_path / "ntsc.mp4", tmp_path / "out.mp4"
    run("-f", "lavfi", "-i", "color=0x203040:size=540x960:rate=30000/1001", "-f", "lavfi", "-i", "color=0x406020:size=540x960:rate=30000/1001", *TONE,
        "-filter_complex", "[0]trim=0:2[a];[1]trim=0:2,drawbox=w=270:t=fill:color=0x101010[b];[a][b]concat[v]", "-map", "[v]", "-map", "2:a", "-t", "4", *X264, path)
    done = captions.finish(path.read_bytes(), json.dumps({"words": timed("Hello there my friend", 0.6, 0.33)}).encode(), {"style": "clean", "place": "auto"}, "mp4")
    out.write_bytes(done["blob"])
    white = [(frame.min(axis=2) > 200).any() for frame in frames(out)]
    cut = next(n for n, frame in enumerate(frames(path)) if frame[480, 500, 1] > 80)
    assert white[cut - 1] and not any(white[cut:])


def shots_of(path: Path) -> list[float]:
    facts = given.measured(path)
    copy = path.with_name(f"{path.stem}-dir") / "film.mp4"
    copy.parent.mkdir(exist_ok=True)
    copy.write_bytes(path.read_bytes())
    small, times = captions.smaller(copy, facts["width"], facts["height"])
    return captions.cuts(small, times)


def test_a_cut_is_found_and_a_flash_a_whip_and_fast_movement_are_none(tmp_path):
    rng = np.random.default_rng(5)
    wide = cv2.resize(rng.integers(110, 230, (6, 24, 3), np.uint8), (2560, 640), interpolation=cv2.INTER_CUBIC)   # a light room
    other = cv2.resize(rng.integers(10, 110, (6, 4, 3), np.uint8), (360, 640), interpolation=cv2.INTER_CUBIC)       # and a dark one

    def film(name: str, picture) -> Path:
        path = tmp_path / f"{name}.mp4"
        frames_ = b"".join(np.ascontiguousarray(picture(n)).tobytes() for n in range(72))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", "360x640", "-r", "24", "-i", "-", "-c:v", "libx264",
                        "-pix_fmt", "yuv420p", str(path)], input=frames_, check=True, capture_output=True)
        return path

    def at(x: float) -> np.ndarray:
        return wide[:, int(x):int(x) + 360]
    assert shots_of(film("cut", lambda n: at(n) if n < 36 else other)) == [1.5]
    assert shots_of(film("flash", lambda n: np.full_like(other, 250) if n in (36, 37) else at(n))) == []
    assert shots_of(film("whip", lambda n: at(0 if n < 36 else min(2000, (n - 35) * 250)))) == []
    assert shots_of(film("fast", lambda n: at(n * 26))) == []
    both = shots_of(film("moving-cut", lambda n: at(n * 26) if n < 36 else other))
    assert both == [1.5]


# --- captions that are in the picture already ---------------------------------------------------------------------------------------

def test_captions_that_are_there_already_are_said_before_the_price(desk, films, tmp_path):
    words = timed("Everyone told me I was too old for this. | I told them I was too bored. | So I went on.", 0.2, 0.22, 0.3)
    long = tmp_path / "long.mp4"
    run("-f", "lavfi", "-i", "mandelbrot=size=540x960:rate=24", *TONE, "-t", "6", *X264, long)
    assert "captions already" not in desk.call(long)["next"]["ask"]
    done = captions.finish(long.read_bytes(), json.dumps({"words": words, "language": "en"}).encode(), {"style": "clean", "place": "auto"}, "mp4")
    burnt = tmp_path / "burnt.mp4"
    (tmp_path / "raw.mp4").write_bytes(done["blob"])
    run("-i", tmp_path / "raw.mp4", "-c", "copy", "-map_metadata", "-1", burnt)   # as if another program had drawn them
    out = desk.call(burnt)
    assert out["state"] == "estimate" and re.search(r"captions already, such as at 0:0\d", out["next"]["ask"]) and out["warnings"]
    assert desk.service.paid == [] == desk.service.uploads


# --- the ground under the words ------------------------------------------------------------------------------------------------------

def on_ground(tmp_path, colour: str, style: str, more: str = "") -> dict:
    path = tmp_path / f"{abs(hash((colour, more)))}.mp4"
    if not path.exists():
        run("-f", "lavfi", "-i", f"color={colour}:size=540x960:rate=24", *TONE, "-t", "4", *(["-vf", more] if more else []), *X264, path)
    words = timed("Everyone told me I was too old for this. | I told them I was too bored.", 0.2, 0.2, 0.3)
    return captions.finish(path.read_bytes(), json.dumps({"words": words}).encode(), {"style": style, "place": "auto"}, "mp4")


def test_a_white_ground_gets_the_plate_for_the_whole_clip_and_a_named_style_stays(tmp_path):
    auto, named, dark = (on_ground(tmp_path, *args) for args in (("0xF8F8F8", "auto"), ("0xF8F8F8", "clean"), ("0x203040", "auto")))
    assert auto["measured"]["style"] == "plate" and "very light" in " ".join(auto["said"])
    assert named["measured"]["style"] == "clean" and any("--style plate" in w for w in named["warnings"])
    assert dark["measured"]["style"] == "clean" and dark["warnings"] == [] and "plate" not in " ".join(dark["said"])


def test_the_next_words_are_dimmed_alike_in_the_whole_clip_and_less_on_a_light_ground(tmp_path, monkeypatch):
    seen = []
    kept = captions.stills
    monkeypatch.setattr(captions, "stills", lambda sheet, look, later=1.0, light=1.0, waits=False: seen.append(later) or kept(sheet, look, later, light, waits))
    on_ground(tmp_path, "0x203040", "clean")
    assert set(seen) == {0.75}
    seen.clear()
    on_ground(tmp_path, "0x203040", "clean", "drawbox=t=fill:color=0xB0B0B0:enable='gte(t,2.4)'")   # the second phrase stands on light grey
    assert len(set(seen)) == 1 and seen[0] > 0.8


# --- the picture and the sound stay as they were ---------------------------------------------------------------------------------

def frames(path: Path) -> np.ndarray:
    film, out = cv2.VideoCapture(str(path)), []
    while (got := film.read())[0]:
        out.append(got[1])
    return np.array(out)


def heard(path: Path) -> bytes:
    return run("-i", path, "-map", "0:a:0", "-f", "s16le", "-ac", "1", "-ar", "48000", "-")


def colours(path: Path) -> dict:
    told = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=pix_fmt,color_space,color_transfer,color_primaries,"
                           "color_range,sample_aspect_ratio", "-of", "json", str(path)], capture_output=True, check=True).stdout
    return json.loads(told)["streams"][0]


@pytest.mark.parametrize("name", ["tall", "wide", "square", "portrait", "trimmed", "late", "turned", "narrow", "large", "gap", "uneven", "deep"])
def test_size_frames_times_colours_and_sound_are_the_originals(films, name, tmp_path):
    source = films[name].read_bytes()
    answer = json.dumps({"words": timed("Hello there my friend", 0.8, 0.25), "language": "en"}).encode()
    done = captions.finish(source, answer, {"style": "clean", "place": "auto"}, "mp4")
    out = tmp_path / "out.mp4"
    out.write_bytes(done["blob"])
    old, new = given.measured(films[name]), given.measured(out)
    assert {k: new[k] for k in ("width", "height", "frames", "sound", "hdr")} == {k: old[k] for k in ("width", "height", "frames", "sound", "hdr")}
    anew = name == "uneven"   # a WebM's sound, which an iPhone does not play from an MP4
    assert [w for w in done["warnings"] if "written anew" not in w] == [] and anew == bool(done["warnings"])
    assert anew != ("sound is the original's own" in " ".join(done["said"]))
    was, now = (given._shown(path, 0, 0.0)[0] for path in (films[name], out))
    was, now = np.array(was), np.array(now)
    begins = now[0] - was[0]   # an older ffmpeg starts both tracks of a WebM together by a few thousandths
    assert abs(begins) < 0.009 and np.abs(was + begins - now).max() < 0.0021   # each frame at its own time, and none made even
    one, two = (np.frombuffer(heard(path), np.int16).astype(int) for path in (films[name], out))
    assert abs(len(one) - len(two)) <= 2048 and (anew or np.array_equal(one[:min(map(len, (one, two)))], two[:min(map(len, (one, two)))]))
    before, after = colours(films[name]), colours(out)
    same = ("pix_fmt", "color_space", "color_transfer", "color_primaries", "color_range")
    if name == "uneven":   # VP8 has one set of colours. The WebM does not say so, and the MP4 does
        before["color_space"] = "bt470bg"
    assert [before.get(key) for key in same] == [after.get(key) for key in same]
    first, last = frames(films[name]), frames(out)
    assert first.shape == last.shape
    high = first.shape[1]
    clear = slice(0, high // 4)
    assert np.abs(first[:, clear].astype(int) - last[:, clear].astype(int)).mean() < 1.5   # where no word stands
    bright = [(frame.min(axis=2) > 200).sum() for frame in last] if name not in ("large", "deep") else None
    if bright:   # nothing before the first word, and the words after it
        starts = [n for n, at in enumerate(np.array(now) - (now[0] if name == "trimmed" else 0)) if at >= 0.76]
        assert max(bright[:starts[0] - 1]) == 0 < bright[starts[0] + 1]


def test_the_picture_keeps_its_detail_and_loses_what_the_file_said_of_its_maker(tmp_path):
    film, out = tmp_path / "in.mp4", tmp_path / "out.mp4"
    run("-f", "lavfi", "-i", "testsrc2=size=360x640:rate=24,noise=alls=12:allf=t", *TONE, "-t", "2", "-metadata", "title=Mine", "-metadata", "location=+42.4+019.2/", *X264, "-crf", "12", film)
    out.write_bytes(captions.finish(film.read_bytes(), json.dumps({"words": timed("Hello there", 0.4)}).encode(), {"style": "clean", "place": "low"}, "mp4")["blob"])
    one, two = (frames(path)[:, :200].astype(float) for path in (film, out))
    assert np.sqrt(((one - two) ** 2).mean()) < 4.5
    told = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags", str(out)], capture_output=True, text=True, check=True).stdout
    assert "Mine" not in told and "42.4" not in told


def test_white_words_are_not_blinding_on_an_hdr_film(films, tmp_path):
    """On HLG the full white is a lamp, and paper white lies lower."""
    out = tmp_path / "out.mp4"
    out.write_bytes(captions.finish(films["deep"].read_bytes(), json.dumps({"words": timed("Hello there my friend", 0.2, 0.4)}).encode(), {"style": "plate", "place": "low"}, "mp4")["blob"])
    raw = np.frombuffer(run("-ss", "1", "-i", out, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray16le", "-"), np.uint16) / 65535
    low = raw.reshape(360, 640)[180:]
    assert 0.6 < np.percentile(low, 99.7) < 0.88


def test_the_answer_says_what_is_wrong_with_the_film(films, monkeypatch):
    """A lost frame, a word that stands on a face, one under the chin, and a sign that no font has."""
    draw, placed = captions._draw, captions._placed

    def short(film, sheets, facts, out, only=None):
        whole = out.with_name("whole.mp4")
        anew = draw(film, sheets, facts, whole)
        run("-i", whole, "-frames:v", "60", "-c:v", "libx264", "-c:a", "copy", out)
        return anew

    def on_a_face(*given_):
        found = placed(*given_)
        found["pieces"][0] |= {"on": True}
        found["pieces"][-1] |= {"deep": True, "on": False}
        return found
    monkeypatch.setattr(captions, "_draw", short)
    monkeypatch.setattr(captions, "_placed", on_a_face)
    words = timed("Hello №1 there my friend. | We are open again.", 0.3, 0.25, 0.5)
    told = " ".join(captions.finish(films["tall"].read_bytes(), json.dumps({"words": words}).encode(), {"style": "clean", "place": "auto"}, "mp4")["warnings"])
    for part in ("It has 60 frames", "Report this fault", "a caption stands on it", "under the chin", "no sign for №"):
        assert part in told, part


def test_the_times_of_the_words_are_set_on_the_sound(films, monkeypatch):
    monkeypatch.setattr(caption_times, "on_sound", lambda words, level: [{**w, "start": w["start"] + 1, "end": w["end"] + 1} for w in words])
    done = captions.finish(films["tall"].read_bytes(), json.dumps({"words": timed("Hello there", 0.4)}).encode(), {"style": "clean", "place": "low"}, "mp4")
    assert done["beside"]["srt"].decode().split("\n")[1].startswith("00:00:01,")


def test_words_light_up_when_they_are_said(films, tmp_path):
    words = timed("Hello there my friend", 1.0, 0.5)
    for style, colour in (("clean", lambda f: f.min(axis=2) > 235), ("word", lambda f: (f[..., 2] > 200) & (f[..., 0] < 120))):
        done = captions.finish(films["wide"].read_bytes(), json.dumps({"words": words}).encode(), {"style": style, "place": "auto"}, "mp4")
        out = tmp_path / f"{style}.mp4"
        out.write_bytes(done["blob"])
        film = frames(out)
        middle = [float(np.mean(np.nonzero(colour(film[int((w["start"] + 0.2) * 30)]))[1])) for w in words]
        assert middle == sorted(middle) and middle[-1] - middle[0] > 40, style   # what lights up moves from left to right with the voice
        assert colour(film[int(0.9 * 30)]).sum() == 0


def test_a_sound_that_an_mp4_does_not_hold_stays_untouched_in_a_mov(desk, films):
    out = desk.buy(films["phone"])
    assert Path(out["files"][0]).name == "phone-captions.mov" and heard(Path(out["files"][0])) == heard(films["phone"])
    told = desk.call(films["phone"], output=str(desk.home / "named.mp4"))
    assert told["state"] == "done" and any("written anew as AAC" in w for w in told["warnings"]) and "original's own" not in told["did"]


# --- what the first live run found ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("heard, names, language, written", [
    ("clip from Norvik, and later the Norvik shell. Norvik, always.", "Norrvik", "en", "clip from Norrvik, and later the Norrvik shell. Norrvik, always."),
    ("El Café Aljibe 9 abre. Aljibe 9. Calle del Pozo, número 9.", "Aljibe Nueve", "es", "El Café Aljibe Nueve abre. Aljibe Nueve. Calle del Pozo, número 9."),
    ("we met at Studio fifty four", "Studio 54", "en", "we met at Studio fifty four"),
    ("we met at Studio Nine", "Studio 9", "en", "we met at Studio 9"),
    ("Lo montó Jimena Echeverría en 2014", "Ximena Echeverría", "es", "Lo montó Ximena Echeverría en 2014"),
    ("brew from Kestrel and Bly.", "Kestrel & Bly", "en", "brew from Kestrel & Bly."),
    ("sabes lo que digo?", "digo?=digo.", "es", "sabes lo que digo."),
    ("¿Estás viendo esto", "¿Estás=Estás", "es", "Estás viendo esto"),
    ("Crave more coffee", "Krave", "en", "Crave more coffee"),
    ("We ran to St. Orrin and back.", "Saint Orrin", "en", "We ran to Saint Orrin and back."),
    ("We ran to St. Oren and back.", "St. Oren=Saint Orrin", "en", "We ran to Saint Orrin and back."),
    ("Call Mr. Focks now.", "Mr. Focks=Mr. Fox", "en", "Call Mr. Fox now."),
    ("It is 9:15 and 915 euros.", "9:15=9.15", "en", "It is 9.15 and 915 euros."),
    ("From 9:15 to 13:30 now.", "9:15=9.15,13:30=13.30", "en", "From 9.15 to 13.30 now."),
    ("It is 2,500 or 25.00 now.", "2,500=2.500", "en", "It is 2.500 or 25.00 now."),
    ("At Cafe Rosa", "Cafe\u0301 Rosa", "en", "At Café Rosa"),
    ("Ask Doctor Vale on Mt. Ansel.", "Dr. Vale, Mount Ansel", "en", "Ask Dr. Vale on Mount Ansel."),
])
def test_names_as_the_live_run_heard_them(heard, names, language, written):
    assert name(heard, names, language)[0] == written


def test_a_name_that_was_not_found_comes_with_the_best_guess_and_its_second():
    text, changes, doubts = name("That is the Tennhult. It's 1,350, delivery included.", "Tannhof")
    assert "Tennhult" in text and changes == [] and doubts[0] == ("Tennhult", "Tannhof")


def test_a_name_that_was_heard_as_an_abbreviation_is_found_and_stays_whole():
    text, changes, doubts = name("That takes you to St. Oren and back.", "Saint Orrin")
    assert "St. Oren" in text and changes == [] and doubts == [("St. Oren", "Saint Orrin")]
    for one in ("St. Oren", "Dr. Vale", "Mt. Ansel"):
        assert not caption_words.SENTENCE.search(one.split()[0]) and caption_words.SENTENCE.search(one + ".")
    for text in ("first.", "Best.", "St?", "one...", "end.”"):
        assert caption_words.SENTENCE.search(text), text


@pytest.mark.parametrize("text, language, whole", [("This is Mr. Fox and Mrs. Bly here.", "en", 0), ("Take No. 5 now.", "en", 0), ("Pregunta al Sr. López.", "es", 0),
                                                    ("Offen am 24. Dezember hier.", "de", 0), ("Od 2014. godine radimo.", "sr", 0), ("I said no. 5 came.", "en", 0),
                                                    ("It opened in 1984. We stayed.", "en", 1), ("No. We stay.", "en", 1)])
def test_a_full_stop_that_ends_no_sentence(text, language, whole):
    words = caption_words.spoken(timed(text), language)
    assert sum(map(caption_words.stops, words[:-1])) == whole and caption_words.stops(words[-1])


def test_two_corrections_that_run_into_each_other_are_refused_before_any_price(desk, films):
    """In "1,350=1,530,2,500=2,550" a comma of a number and the comma between two corrections look the same."""
    for said in ("1,350=1,530,2,500=2,550", "11,99=12,99,14,5=15,5"):
        out = desk.call(films["wide"], names=said, language="en")
        assert out["state"] == "stopped" and "--names" in out["errors"][0]["rule"] and "space after the comma" in out["errors"][0]["fix"]
    assert [one["name"] for one in caption_words.names_of("1,350=1,530, 2,500=2,550")] == ["1,530", "2,550"] and desk.service.paid == []


def test_a_correction_that_finds_nothing_says_so(desk, films):
    desk.service.words = timed("It is 15,000 euros now.", 0.3, 0.3)
    desk.buy(films["wide"], language="en")
    told = " ".join(desk.call(films["wide"], language="en", names="15000=15.000")["warnings"])
    assert '"15000" does not stand in these captions like that, so 15.000 was not put anywhere' in told
    assert "does not stand" not in " ".join(desk.call(films["wide"], language="en", names="15,000=15.000")["warnings"])


def test_what_belongs_to_a_number_stays_on_its_line_also_from_an_edited_file():
    heard = timed("Wir haben für alle unsere Gäste offen am 24. Dezember und auch danach noch.", 0.4, 0.3)
    words = caption_words.spoken(heard, "de")
    assert [w["word"] for w in words if w.get("on") and w.get("tied")] == ["24."]
    file = [{"start": 0.4, "end": 5.0, "lines": [[w["word"] for w in heard]]}]
    assert [w["word"] for one in caption_file.merged(words, file, "de") for w in one["words"] if w.get("on")] == ["24."]


def test_an_edited_file_with_split_accents_and_a_lost_number(tmp_path):
    path = tmp_path / "mine.srt"
    path.write_text("1\n00:00:00,000 --> 00:00:02,000\nCafe\u0301 since\n", encoding="utf-8")
    file = caption_file.read(str(path))
    assert file[0]["lines"] == [["Café", "since"]]
    assert caption_file.differs(timed("Café since 1984 here"), file)["gone"][0]["words"] == "1984 here"
    assert caption_file.differs(timed("Café since 1984"), file)["gone"][0]["words"] == "1984"


def test_only_a_little_more_than_the_longest_sound_is_read(films):
    assert captions._sound(films["gap"], 1.0)[1] == pytest.approx(3.0, abs=0.1)


def test_a_4k_film_in_10_bit_can_be_drawn_on(tmp_path):
    path = tmp_path / "large.mp4"
    run("-f", "lavfi", "-i", "color=0x203040:size=3840x2160:rate=24", *TONE, "-t", "0.6", "-c:v", "libx265", "-x265-params", "log-level=error", "-preset", "ultrafast",
        "-pix_fmt", "yuv420p10le", "-c:a", "aac", path)
    assert captions.take(path.read_bytes(), {"language": "en", "names": None, "words": None}, {})["kind"] == "clip"


def test_what_was_said_short_keeps_its_place():
    assert " ".join(w["word"] for w in caption_words.spoken(timed("go get 'em , it 's fine , do n't he said 'hello"), "en")) == "go get 'em, it's fine, don't he said 'hello"


@pytest.mark.parametrize("how, words", [(("-vf", "scale=360:641", "-c:v", "libvpx-vp9", "-c:a", "libopus"), "even"),
                                        (("-c:v", "libx264rgb", "-c:a", "aac"), "on which nothing can be drawn")])
def test_a_film_on_which_nothing_can_be_drawn_is_refused_before_the_price(desk, films, tmp_path, how, words):
    path = tmp_path / ("odd.webm" if "libopus" in how else "rgb.mp4")
    run("-i", films["wide"], "-t", "2", *how, path)
    out = desk.call(path)
    assert out["state"] == "stopped" and words in str(out["errors"]) and desk.service.paid == []


def test_a_lone_number_in_the_file_is_a_word_and_the_number_of_a_caption_is_none(tmp_path):
    file = tmp_path / "mine.srt"
    file.write_text("1\n00:00:00,000 --> 00:00:02,000\nWe opened this place in\n1984\n\n2\n00:00:02,000 --> 00:00:04,000\nfor\n300\n3\n00:00:04,000 --> 00:00:05,000\npeople\n")
    assert [one["lines"] for one in caption_file.read(str(file))] == [[["We", "opened", "this", "place", "in"], ["1984"]], [["for"], ["300"]], [["people"]]]


def test_the_answer_mends_a_doubt_with_one_command_and_lists_the_numbers(desk, films):
    desk.service.words = timed("That is the Tennhult. It is 1,350 euros or 11.99 now.", 0.3, 0.25)
    out = desk.buy(films["wide"], names="Tannhof", language="en")
    assert any(re.match(r"At 0:01\.\d it says", w) and w.endswith('Tennhult. If that is Tannhof, add "Tennhult=Tannhof" to --names. It costs nothing.') for w in out["warnings"]), out["warnings"]
    assert any("0:01 1,350 euros, 0:02 eleven ninety-nine" in w for w in out["warnings"]), out["warnings"]
    fixed = next(one for one in out["also"] if "Tannhof" in one["what"])["command"]
    assert "--names 'Tannhof, Tennhult=Tannhof'" in fixed
    again = desk.call(films["wide"], names="Tannhof, Tennhult=Tannhof", language="en")
    assert "Tannhof." in Path(again["files"][1]).read_text() and again["files"][0].endswith("wide-captions-2.mp4") and len(desk.service.paid) == 1
    assert any(again["files"][0] in w and out["files"][0] in w and "earlier one" in w for w in again["warnings"])
    assert "The style is clean, white letters with a soft shadow." in out["did"]


def test_a_price_of_two_parts_is_one_number():
    counts = caption_words.counted(timed("con tostada, 2 euros con 90 céntimos y nineteen ninety nine"), "es")
    assert [one["text"] for one in counts] == ["2 euros con 90 céntimos"]
    assert [one["text"] for one in caption_words.counted(timed("it is nineteen ninety now, at 7:30"), "en")] == ["nineteen ninety", "7:30"]


# an edited SRT

def edited(desk, films, change, **args):
    first = desk.buy(films["tall"], language="en")
    path = desk.home / "mine.srt"
    path.write_text(change(Path(first["files"][1]).read_text()), encoding="utf-8")
    return first, desk.call(films["tall"], language="en", words=str(path), **args)


def test_an_edited_srt_mends_a_whole_phrase_for_nothing_and_keeps_its_lines(desk, films):
    def change(text):
        assert "You close it\nwith a quiet minute\nof your own" not in text
        return re.sub(r"(?s)\d\n(\S+) --> .*? (\S+)\n[^>]*$", "", text) + "1\n00:00:00,000 --> 00:00:03,500\nYou close it, quietly,\nwith a minute of your own!\n"
    first, out = edited(desk, films, change)
    assert out["state"] == "done" and len(desk.service.paid) == 1, out
    text = Path(out["files"][1]).read_text()
    assert "You close it, quietly,\nwith a minute of your own!" in text and out["files"][1] != first["files"][1]


def test_the_words_of_an_edited_file_keep_the_times_of_the_speech():
    heard = timed("Estás viendo esto sin sonido y aún así sabes lo que digo?", 0.2, 0.4)
    file = [{"start": 0.0, "end": 2.6, "lines": [["Estás", "viendo", "esto"], ["sin", "sonido,"]]},
            {"start": 2.6, "end": 5.0, "lines": [["y", "aun", "así", "sabes"], ["muy", "bien", "lo", "que", "digo."]]}]
    one, two = caption_file.merged(heard, file, "es")
    starts = {w["word"]: w["start"] for part in (one, two) for w in part["words"]}
    assert starts["viendo"] == 0.6 and starts["así"] == pytest.approx(3.0) and starts["digo."] == pytest.approx(4.6)
    assert starts["sabes"] < starts["muy"] < starts["bien"] <= starts["lo"]   # what nobody said shares the time beside it
    assert one["lines"] == [["Estás", "viendo", "esto"], ["sin", "sonido"]] and "sin sonido,\n" in caption_words.srt([one, two])


@pytest.mark.parametrize("content, words", [
    ("1\n00:00:00,000 --> 00:00:02,000\nQuite another film about boats\n\n2\n00:00:02,000 --> 00:00:03,000\nand the wide sea\n", "not the ones that are said"),
    ("hello", "no captions"), (None, "is not there"),
    ("1\n00:00:03,000 --> 00:00:04,000\nYou close it\n\n2\n00:00:00,000 --> 00:00:02,000\nwith a quiet minute of your own.\n", "do not follow each other"),
    ("x" * 5_000_001, "no SRT file"),
    ("1\n00:00:00,000 --> 00:00:02,000\nYou\nclose\nit\nwith a quiet minute of your own.\n", "4 lines"),
    ("1\n00:00:00,000 --> 00:00:02,000\nआप close it with a quiet minute of your own.\n", "no letter"),
])
def test_a_file_that_cannot_be_used_is_refused_with_what_to_change(desk, films, content, words):
    desk.buy(films["tall"], language="en")
    path = desk.home / "mine.srt"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    out = desk.call(films["tall"], language="en", words=str(path))
    assert agent_tools.code(out) == 1 and words in out["errors"][0]["rule"] and out["errors"][0]["fix"], out["errors"]


def test_a_file_from_another_editor_is_read():
    text = "\ufeff1\r\n00:00:01,000 --> 00:00:02,5\r\n<i>Hello there</i>\r\n{\\\\an8}friend\r\n\r\n\r\n2\r\n0:03:00.250 --> 0:03:01.000\r\n1984\r\n"
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "x.srt"
        path.write_bytes(text.encode())
        found = caption_file.read(str(path))
    assert found == [{"start": 1.0, "end": 2.5, "lines": [["Hello", "there"], ["friend"]]}, {"start": 180.25, "end": 181.0, "lines": [["1984"]]}]


# breaks, in three languages

@pytest.mark.parametrize("text, language, size, found", [
    ("Estás viendo esto sin sonido, y aun así sabes lo que digo.", "es", (768, 1344), None),
    ("Das Rad steht still und trotzdem dreht sich alles, auch wenn du es nicht siehst.", "de", (720, 1280), None),
    ("I was fifteen and still burning my fingers so that nobody would laugh.", "en", (720, 1280), None),
])
def test_what_joins_stays_with_what_follows(text, language, size, found):
    lines = cut(timed(text, each=0.3, pause=0.4), size, language)
    if found:
        assert lines == found
    ends = [line for one in lines for line in one]
    for phrase in ("y aun así", "und trotzdem", "auch wenn", "and still", "so that"):
        whole = " ".join(ends)
        if phrase in whole:
            assert any(phrase in line for line in ends) and not any(line.endswith(phrase) for line in ends), ends
    assert not any(line.split()[-1] in ("and", "y", "und", "the", "a", "das", "el") for line in ends), ends


def test_a_name_and_the_price_after_a_breath_are_two_captions():
    """As the service heard it: a pause of 0.36 s stands between the name and its price."""
    said = [(w, a, b) for w, a, b in (("Number", 3.67, 4.0), ("one,", 4.0, 4.38), ("this", 4.67, 4.8), ("magnetic", 4.8, 5.28), ("clip", 5.36, 5.68), ("from", 5.68, 5.92),
            ("Norrvik,", 5.92, 6.58), ("12.90,", 6.94, 7.64), ("and", 7.84, 8.0), ("my", 8.0, 8.1), ("desk", 8.24, 8.48), ("looks", 8.56, 8.78), ("like", 8.8, 8.88),
            ("an", 8.88, 9.0), ("adult", 9.04, 9.4), ("lives", 9.52, 9.78), ("here.", 10.0, 10.4))]
    found = cut([{"word": w, "start": a, "end": b} for w, a, b in said], (720, 1280))
    assert ["and my desk looks", "like an adult lives here"] in found and ["12.90"] in found
    assert any(one[-1] == "from Norrvik" for one in found) and not any(" ".join(one).endswith("magnetic") for one in found)


def test_a_transcript_that_names_no_language_is_still_broken_well():
    assert caption_words.guessed(timed("so that is about the best thing that you can do with it")) == "en"
    assert caption_words.guessed(timed("y aun así sabes lo que digo, que no es mucho para una mesa")) == "es"
    assert caption_words.guessed(timed("Das ist nicht das, was ich mit dem Rad auf der Straße machen wollte")) == "de"
    assert caption_words.guessed(timed("Kestrel Bly Norrvik")) is None


# the first picture, and the times

def test_the_first_picture_has_the_first_caption_with_no_word_lit(films, tmp_path):
    words = timed("Hello there my friend", 0.45, 0.4)
    done = captions.finish(films["wide"].read_bytes(), json.dumps({"words": words}).encode(), {"style": "clean", "place": "auto"}, "mp4")
    out = tmp_path / "out.mp4"
    out.write_bytes(done["blob"])
    film = frames(out)
    assert (film[0].min(axis=2) > 170).sum() > 100 and (film[0].min(axis=2) > 243).sum() == 0 < (film[18].min(axis=2) > 243).sum()
    late = captions.set_captions(timed("Hello there my friend", 1.2, 0.4), {"style": "clean"}, 640, 360, "en")
    assert late[0]["start"] > 1.1


def test_a_word_is_moved_to_where_its_sound_begins():
    level = np.full(600, -80.0)
    level[130:250], level[300:420] = -15, -16
    words = [{"word": "One", "start": 1.05, "end": 1.6}, {"word": "two", "start": 1.7, "end": 2.4}, {"word": "230", "start": 3.4, "end": 3.9}]
    moved = caption_times.on_sound(words, level)
    assert [w["start"] for w in moved] == [1.3, 1.7, 3.0]   # out of the silence, untouched, and back to where nobody had heard it
    noisy = -20 + 3 * np.sin(np.arange(600))
    assert [w["start"] for w in caption_times.on_sound(words, noisy)] == [1.05, 1.7, 3.4]   # in loud music nothing can be told


def test_the_question_about_old_captions_comes_before_the_price(desk, films, monkeypatch):
    monkeypatch.setattr(captions.caption_find, "found", lambda film: 3.0)
    ask = desk.call(films["tall"])["next"]["ask"]
    assert ask.startswith("This video seems to show captions already, such as at 0:03") and not ask.endswith("Go ahead?") and ask.count("captions already") == 1


def test_a_face_that_rises_through_a_running_sentence_is_covered_for_a_few_frames_and_none_is_empty(films, tmp_path, monkeypatch):
    """From the drawn film, and not from the plan: the speech goes on over a cut, and a face comes up through the words."""
    path, out = tmp_path / "rise.mp4", tmp_path / "out.mp4"
    run("-f", "lavfi", "-i", "color=0x203040:size=540x960:rate=24", "-f", "lavfi", "-i", "color=0x406020:size=540x960:rate=24", *TONE, "-filter_complex",
        "[0]trim=0:2[a];[1]trim=0:2,drawbox=w=270:t=fill:color=0x101010[b];[a][b]concat[v]", "-map", "[v]", "-map", "2:a", "-t", "4", *X264, path)

    def rising(pictures, times, spans, cuts):
        assert cuts == [2.0]
        return [[{"x": 0.2, "y": max(0.12, 0.5 - (t - 2.0) * 3.0), "w": 0.4, "h": 0.27}] if t >= 2.0 else [] for t in times]
    monkeypatch.setattr(caption_place, "faces", rising)
    words = timed("And no I really don't know why it is so", 0.9, 0.2)
    done = captions.finish(path.read_bytes(), json.dumps({"words": words}).encode(), {"style": "clean", "place": "auto"}, "mp4")
    out.write_bytes(done["blob"])
    film, blank, over = frames(out), 0, 0
    for n in range(48, 72):
        t = n / 24
        y = max(0.12, 0.5 - (t - 2.0) * 3.0)
        face = film[n][int((y + 0.1) * 960):int((y + 0.23) * 960), int(0.2 * 540):int(0.6 * 540)]
        over += (face.min(axis=2) > 170).sum() >= 30
        blank += not (film[n].min(axis=2) > 170).any()
    assert blank == 0 and over <= 4   # the face passes in five frames. The sentence goes on, so no frame of it is empty
