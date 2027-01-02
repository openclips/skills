"""What two live tests found in the captions of `add-captions-to-video`: torn phrases, captions too short to read, numbers with
two readings, signs that nobody spoke, and what the answer says of them. And the measures of the live test that find these."""
from __future__ import annotations

import importlib.util
import json
import wave
from pathlib import Path

import numpy as np
import pytest

from adapters import caption_doubts, caption_file, caption_find, caption_grammar, caption_times, caption_words
from tests.corekit import ROOT
from tests.test_agent_tools_captions import FILE, X264, cut, desk, films, run, timed  # noqa: F401

pytestmark = [pytest.mark.live_prices, pytest.mark.skipif(FILE is None, reason="add-captions-to-video is not in this repository")]


# --- phrases -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("words, language", [
    ("in meiner | Werkstatt", "de"), ("a | las 6:00", "es"), ("cuánto | cuesta", "es"), ("un fin | de semana", "es"), ("el queso | bueno", "es"),
    ("every photo | of me", "en"), ("when they | last looked", "en"), ("they last | looked", "en"), ("under a | hose", "en"), ("nobody told | me this", "en"),
    ("this magnetic | clip", "en"), ("in Port | Caldwyn", "en"), ("about $1.80 | each", "en"), ("was $139 | a night", "en"), ("2 euros | con 90 céntimos", "es"),
    ("buy one | thing", "en"), ("I carry | it up", "en"), ("mag | ich", "de"), ("eine große | Tasse", "de"),
])
def test_what_belongs_together_costs_a_break_and_a_comma_does_not(words, language):
    before, after = (part.split() for part in words.split(" | "))
    line, caption = caption_grammar.tears([*before, *after], len(before), language, caption_words.numbers(language))
    assert line >= 5 and caption >= 14
    assert caption_grammar.tears([*before[:-1], before[-1] + ",", *after], len(before), language) == (0.0, 0.0)


@pytest.mark.parametrize("words, language", [("which is why | every photo", "en"), ("baue ich | in meiner", "de"), ("compras el otro | y a las", "es"), ("to show you | the three", "en")])
def test_what_is_whole_may_be_broken_after(words, language):
    before, after = (part.split() for part in words.split(" | "))
    assert max(caption_grammar.tears([*before, *after], len(before), language)) <= 8


def test_the_phrases_of_the_live_tests_are_whole():
    said = "and sunscreen, which I forgot on the first day, which is why every photo of me is from behind, and that is the whole list."
    lines = [line for one in cut(timed(said, 0.5, 0.2)) for line in one]
    assert not any(line.split()[-1] in ("which", "every", "I", "the", "of") or line.startswith("of ") for line in lines), lines
    german = cut(timed("Seit 2009 baue ich in meiner Werkstatt Tische aus Eiche, jeden einzelnen von Hand.", 0.5, 0.42), (1920, 1080), "de")
    assert not any(line.endswith("meiner") for one in german for line in one), german
    spanish = [line for one in cut(timed("compras el otro y a las 6:00 estás bailando con una señora de 70 años", 0.5, 0.2), language="es") for line in one]
    assert not any(line.split()[-1] in ("a", "y", "las", "una", "de") for line in spanish), spanish


def test_the_end_of_a_sentence_is_not_joined_to_the_beginning_of_the_next():
    found = cut(timed("Your desk looks like an adult lives here in this magnetic clip from Norrvik. | Buy it now or never.", 0.5, 0.25, 0.4))
    assert not any("Norrvik. " in " ".join(one) and " ".join(one)[-5:] != "never" for one in found), found


def test_a_fast_passage_stands_long_enough_and_one_that_nobody_can_read_is_told():
    fine = caption_words.phrases(timed("comes por doce, pruebas el queso, compras el queso, te dicen que el queso bueno era el otro", 0.2, 0.21), lambda text: len(text) / 24, "es")
    assert caption_words.rushed(fine) == []
    assert all(one["end"] - one["start"] >= caption_words.SHORTEST_S - 0.04 for one in fine)
    wild = caption_words.phrases(timed("unbelievably complicated administrative responsibilities notwithstanding", 0.2, 0.3), lambda text: len(text) / 24, "en")
    assert caption_words.rushed(wild)


def test_the_place_of_a_word_is_its_caption_and_its_line_in_the_file():
    made = caption_words.phrases(timed("You close it with a quiet minute of your own. | Then you go home.", pause=2.0), lambda text: len(text) / 24, "en")
    lines = caption_words.srt(made).split("\n")
    words = [w["word"] for one in made for w in one["words"]]
    for n, word in enumerate(words):
        number, line = caption_words.standing(made, n)
        assert word in lines[line - 1].split() and str(number) in lines


# --- numbers and signs ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("heard, written, could", [
    ("Go at 10:00 to 7:00 in the morning.", "Go at ten to seven in the morning.", ("6:50", "10:00 to 7:00")),
    ("Open from 10:00 to 7:00 daily.", None, None), ("It is 5:00 past 8:00.", "It is five past eight.", None),
    ("It is $1,350. 11.99 today.", "It is $1,350. Eleven ninety-nine today.", ("1,199", "11.99")), ("Now 11.99, really.", "Now eleven ninety-nine, really.", ("11.99", "1,199")),
    ("The lamp is $24 and the clip 12.90.", None, None), ("That is 14.75, or 12 without it.", None, None), ("It ran 12.50 seconds.", None, None),
    ("Tea is $3 and lunch for 7:30.", "Tea is $3 and lunch for seven thirty.", ("7.30", "7:30")), ("We meet at 7:30 for $3.", None, None),
])
def test_a_number_with_two_readings_is_written_as_it_was_spoken(heard, written, could):
    words, told = caption_doubts.as_spoken(timed(heard), "en")
    assert " ".join(w["word"] for w in words) == (written or heard)
    assert [one["could"] for one in told] == ([could] if could else [])


def test_a_time_of_day_is_always_named_as_a_possible_price(desk, films):  # noqa: F811
    heard = timed("The 9:15 costs you 13:30 at noon. We open at 10:00, or 8:30 am.", 0.3, 0.26)
    assert [one["says"] for one in caption_doubts.clocks(heard)] == ["9:15", "13:30"]
    desk.service.words = heard
    told = next(w for w in desk.buy(films["wide"], language="en")["warnings"] if "can be a price" in w)
    assert '"9:15=9.15, 13:30=13.30"' in told
    again = desk.call(films["wide"], language="en", names="13:30=£13.30")
    assert "£13.30" in Path(again["files"][1]).read_text() and len(desk.service.paid) == 1


def test_numbers_in_words_in_spanish_and_german():
    assert [caption_doubts.spelled(n, "es") for n in (7, 16, 22, 28, 31, 50)] == ["siete", "dieciséis", "veintidós", "veintiocho", "treinta y uno", "cincuenta"]
    assert [caption_doubts.spelled(n, "de") for n in (7, 21, 50, 99)] == ["sieben", "einundzwanzig", "fünfzig", "neunundneunzig"]
    assert [caption_doubts.spelled(n, "en") for n in (20, 30, 99)] == ["twenty", "thirty", "ninety-nine"]
    words, _ = caption_doubts.as_spoken(timed("Um 10:00 vor 7:00 kostet er 11,99 statt 1.500 Euro."), "de")
    assert " ".join(w["word"] for w in words) == "Um zehn vor sieben kostet er elf neunundneunzig statt 1.500 Euro."


@pytest.mark.parametrize("text, language, could", [
    ("¿Qué hacer cuando llueve? Eso nadie te lo dice.", "es", ["Qué hacer cuando llueve, eso"]), ("¿Cuándo? Todavía no lo sé.", "es", ["Cuándo, todavía"]),
    ("Te sientas y aún así vuelves descansado.", "es", ["aun así"]), ("¿Volvería? Mañana mismo.", "es", []), ("¿El local? Un antiguo lavadero.", "es", []),
    ("¿Cuánto cuesta? No es caro.", "es", []), ("How much is the big one? The one with the oak legs?", "en", ["How much is the big one, the"]),
    ("¿Estás viendo esto sin sonido y aún así sabes lo que digo?", "es", ["aun así", "Estás viendo esto sin sonido y aún así sabes lo que digo."]),
    ("Sin sonido y sabes ¿lo que digo?", "es", ["lo que digo."]), ("Y tú, ¿vienes?", "es", []), ("What do I owe you, Dolores? That is 14.75.", "en", []), ("¿Estás viendo esto sin sonido, y sabes lo que digo?", "es", ["Estás viendo esto sin sonido, y sabes lo que digo."]),
])
def test_a_sign_that_the_voice_may_not_have_meant_is_named(text, language, could):
    assert [one["could"] for one in caption_doubts.signs(timed(text), language)] == could


def test_the_answer_names_the_doubts_with_their_line_and_a_correction_is_free(desk, films):  # noqa: F811
    desk.service.words = timed("¿Cuándo? Todavía no, y aún así vuelves por 11,99 o 1.350 euros.", 0.3, 0.26)
    out = desk.buy(films["wide"], language="es")
    told = " ".join(out["warnings"])
    assert '¿Cuándo? Todavía' in told and "of the SRT file" in told and '"once noventa y nueve", in words, because that can be 1.199 or 11,99' in told
    fixed = next(one for one in out["also"] if "without the accent" in one["what"])["command"]
    assert "aún así=aun así" in fixed
    again = desk.call(films["wide"], language="es", names="aún así=aun así, once noventa y nueve=1.199")
    text = Path(again["files"][1]).read_text()
    assert "aun así" in text.replace("\n", " ") and "1.199" in text and len(desk.service.paid) == 1
    assert "noventa" not in " ".join(again["warnings"])


def test_one_correction_for_a_name_in_two_places_and_no_more_than_the_name(desk, films):  # noqa: F811
    desk.service.words = timed("I booked with Renholo 11 weeks ahead. Renholo. The link.", 0.3, 0.3)
    told = [w for w in desk.buy(films["wide"], names="Wrenhollow", language="en")["warnings"] if "Renholo" in w]
    assert len(told) == 1 and '"Renholo=Wrenhollow"' in told[0] and "puts both places right" in told[0]


# --- an edited file ------------------------------------------------------------------------------------------------------

def test_a_deleted_caption_and_changed_times_are_told():
    heard = timed("You close it now. Then you go home. That is all.", 0.5, 0.4)
    file = [{"start": 0.5, "end": 2.0, "lines": [["You", "close", "it", "now."]]}, {"start": 9.0, "end": 9.9, "lines": [["That", "is", "all."]]}]
    assert caption_file.differs(heard, file, "en") == {"gone": [{"at": 2.1, "words": "Then you go home."}], "moved": [{"at": 3.7, "file": 9.0}]}
    same = [{"start": 0.3, "end": 2.0, "lines": [["You", "close", "it", "now."], ["Then", "you", "went", "home."]]}, {"start": 3.6, "end": 4.9, "lines": [["That", "is", "all."]]}]
    assert caption_file.differs(heard, same, "en") == {"gone": [], "moved": []}


def test_the_answer_says_what_a_file_left_out(desk, films):  # noqa: F811
    desk.buy(films["tall"], language="en")
    path = desk.home / "mine.srt"
    path.write_text("1\n00:00:09,000 --> 00:00:10,000\n" + " ".join(w["word"] for w in desk.service.words[:-4]) + "\n", encoding="utf-8")
    told = " ".join(desk.call(films["tall"], language="en", words=str(path))["warnings"])
    assert "has no words for it" in told and "times in the file of --words are not used" in told


# --- before the price ------------------------------------------------------------------------------------------------------

def sound(path: Path, heard: np.ndarray) -> Path:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1), out.setsampwidth(2), out.setframerate(16000)
        out.writeframes((np.clip(heard, -1, 1) * 32000).astype(np.int16).tobytes())
    return path


def test_music_alone_is_told_from_a_voice(tmp_path):
    t = np.arange(10 * 16000) / 16000
    chord = sum(np.sin(2 * np.pi * f * t) for f in (262, 330, 392, 1046)) * 0.15
    assert caption_times.only_music(sound(tmp_path / "music.wav", chord))
    syllables = np.clip(np.sin(2 * np.pi * 4 * t), 0, 1) * ((t % 2.5) < 1.9)   # four syllables a second, and a breath
    assert not caption_times.only_music(sound(tmp_path / "voice.wav", chord * syllables))
    assert not caption_times.only_music(sound(tmp_path / "short.wav", chord[:16000]))


def test_a_video_with_music_alone_is_told_before_the_price(desk, films):  # noqa: F811
    asked = desk.call(films["tall"], language="en")   # a tone that never stops
    assert asked["state"] == "estimate" and "Nobody seems to speak" in json.dumps(asked) and not desk.service.paid


def test_the_second_of_captions_that_are_there_already_shows_one_whole():
    def text(right):
        return (400, 430, 100, right), np.packbits(np.eye(36, 480, right // 9 % 480, dtype=bool) | (np.arange(480) % 7 == right % 7))
    whole, grown, other = text(380), text(200), text(360)
    here = [grown, *[whole] * 5, None, *[other] * 5]
    at = caption_find._clearest(here, 0, 480)
    assert 1 <= at <= 5


# --- the measures of the live test ------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def tester():
    known = importlib.util.spec_from_file_location("agent_tool_test", ROOT / "tools" / "agent_tool_test.py")
    module = importlib.util.module_from_spec(known)
    known.loader.exec_module(module)
    return module


def folder(tmp_path, truth: str | None, captions: list[tuple[float, float, str]], shown=None, cut_at: float | None = None) -> tuple[Path, Path, dict]:
    """A test as the live tests keep it: the film, the film with something drawn, its SRT file and the spoken words."""
    for name in ("input", "output", "truth"):
        (tmp_path / name).mkdir(exist_ok=True)
    old, new = tmp_path / "input" / "one.mp4", tmp_path / "output" / "one.mp4"
    first = "color=0x3A6A8A:size=320x180:rate=24:d=3"
    run("-f", "lavfi", "-i", first if cut_at is None else f"testsrc=size=320x180:rate=24:d={cut_at}[a];mandelbrot=size=320x180:rate=24,trim=0:{3 - cut_at},setpts=PTS-STARTPTS[b];[a][b]concat", "-t", "3", *X264, old)
    boxes = ",".join(f"drawbox=x=100:y=120:w=120:h=20:color=white:t=fill:enable='between(n,{round(a * 24)},{round(b * 24) - 1})'" for a, b in shown or [(a, b) for a, b, _ in captions])
    run("-i", old, "-vf", boxes, *X264, new)

    def at(seconds):
        return f"00:00:{int(seconds):02},{round(seconds % 1 * 1000):03}"
    new.with_suffix(".srt").write_text("\n\n".join(f"{n}\n{at(a)} --> {at(b)}\n{text}" for n, (a, b, text) in enumerate(captions, 1)) + "\n", encoding="utf-8")
    if truth:
        (tmp_path / "truth" / "one.txt").write_text(truth, encoding="utf-8")
    return old, new, {"id": "one", "args": {}}


def test_a_flicker_and_a_gap_inside_a_caption_are_found(tester, tmp_path):
    cues = [(0.0, 1.0, "I stood under"), (1.0, 2.0, "a hose."), (2.0, 2.9, "Buy it.")]
    assert tester.no_blank_frames(*folder(tmp_path, None, cues))[0]
    fine, said = tester.no_blank_frames(*folder(tmp_path, None, cues, [(0.0, 1.0), (1.125, 1.5), (1.5417, 2.9)]))
    assert not fine and "1.00" in said and "1.50" in said and "inside a caption" in said


def test_speed_breaks_numbers_and_signs_are_found(tester, tmp_path):
    old, new, case = folder(tmp_path, "Go at ten to seven, that is why every photo of me is from behind. When, I do not know.", [
        (0.0, 1.4, "Go at 10:00 to 7:00,"), (1.4, 2.0, "that is why every photo"), (2.0, 2.4, "of me is from behind."), (2.4, 2.9, "When? I do not know.")])
    assert "of me" in tester.reads_in_time(old, new, case)[1] and not tester.reads_in_time(old, new, case)[0]
    assert "'of' belongs to 'photo'" in tester.breaks_well(old, new, case)[1]
    assert "10:00 to 7:00" in tester.numbers_as_spoken(old, new, case)[1]
    assert "'When?' for 'When,'" in tester.signs_as_spoken(old, new, case)[1]
    good = folder(tmp_path, "Go at ten to seven.", [(0.0, 1.4, "Go at ten to seven.")])
    assert all(getattr(tester, name)(*good)[0] for name in ("reads_in_time", "breaks_well", "numbers_as_spoken", "signs_as_spoken"))


def test_every_frame_of_two_films_is_read_once(tester, tmp_path):
    old, new, _ = folder(tmp_path, None, [(1.0, 2.0, "Hello there")], cut_at=1.5)
    seen = [(n, bool(drawn.any())) for n, _, drawn in tester._both(old, new)]
    assert [n for n, _ in seen] == list(range(72)) and all(drawn == (24 <= n < 48) for n, drawn in seen)
    assert tester._cuts(old) == [1.5]


def test_only_the_last_versions_beside_the_new_file_are_named(desk, films):  # noqa: F811
    desk.buy(films["square"], language="en")
    aside = desk.home / "aside"
    aside.mkdir()
    desk.call(films["square"], language="en", style="word", output=str(aside / "far.mp4"))
    for place in ("low", "middle", "high"):
        desk.call(films["square"], language="en", place=place)
    told = next(w for w in desk.call(films["square"], language="en", style="plate")["warnings"] if "earlier one" in w)
    assert "far.mp4" not in told and ".srt" not in told and told.count(".mp4") == 4 and "square-captions.mp4" not in told


def test_a_name_that_is_right_in_one_place_is_named_where_it_is_written_another_way():
    words = timed("I spent a day at Maraby Hall and we liked it. | Tickets are at Marrowby Hall.", pause=1.0)
    _, _, doubts = caption_words.named(words, caption_words.names_of("Marrowby Hall"), "en")
    assert [(one["heard"], one["name"]) for one in doubts] == [("Maraby Hall", "Marrowby Hall")]
    _, _, doubts = caption_words.named(timed("We went to Marrowby Hall and to the market hall."), caption_words.names_of("Marrowby Hall"), "en")
    assert doubts == [], "another word is no doubt"


def test_a_price_that_is_said_in_words_is_listed():
    assert [one["text"] for one in caption_words.counted(timed("El menú cuesta doce con cincuenta, y el café con leche es bueno."), "es")] == ["doce con cincuenta"]
