"""Which heard word belongs to which word of the script: words apart and together, numbers, repeats, and what was left out."""
from __future__ import annotations

import random
import time

import pytest

from core import speech_match


def heard(text: str, **scores: float) -> list[dict]:
    """A transcript in which word number n is said from second n to n + 0.8. A score is given by the word."""
    return [{"word": w, "start": float(n), "end": n + 0.8, **({"score": scores[w]} if w in scores else {})} for n, w in enumerate(text.split())]


def said(line: str | list[str], take: str, **scores: float) -> list[str | None]:
    """What was heard for each word of the script. In `line` a `_` is a space inside a word."""
    line = [w.replace("_", " ") for w in line.split()] if isinstance(line, str) else line
    words, out = take.split(), []
    for span in speech_match.match(line, heard(take, **scores))["times"]:
        if span is not None:
            assert span[0] == int(span[0]) and span[1] == pytest.approx(int(span[1]) + 0.8), "a word that shares its span"
        out.append(span and " ".join(words[int(span[0]):int(span[1]) + 1]))
    return out


def in_order(times: list) -> bool:
    spans = [t for t in times if t is not None]
    return all(a <= b for a, b in spans) and all(x[1] <= y[0] for x, y in zip(spans, spans[1:]))


# --- The same words ---------------------------------------------------------------------------------------------------


def test_word_for_word_is_zero_apart_and_keeps_the_seconds_of_the_transcript():
    found = speech_match.match("Kupi danas, plati sutra.".split(), heard("kupi danas plati sutra"))
    assert found == {"times": [(0.0, 0.8), (1.0, 1.8), (2.0, 2.8), (3.0, 3.8)], "apart": 0.0, "other_words": False}


@pytest.mark.parametrize("line, take", [
    ("Kratak film o Beogradu", "Кратак филм о Београду"),
    ("Продај кућу данас", "prodaj kucu danas"),
    ("Đorđe šalje džem", "Ђорђе шаље џем"),
    ("Café déjà vu", "cafe deja vu"),
])
def test_script_and_accents_do_not_matter(line, take):
    assert said(line, take) == take.split()
    assert speech_match.match(line.split(), heard(take))["apart"] == 0.0


@pytest.mark.parametrize("line, take, word", [
    ("Kupi ponudu danas", "kupi ponuda danas", "ponuda"),
    ("Poveži Klaviyo nalog", "poveži Clavio nalog", "Clavio"),
    ("The colour looks right", "the color looks right", "color"),
    ("Zovi Kovačevića sutra", "zovi Kovacevich sutra", "Kovacevich"),
])
def test_another_spelling_or_ending_is_still_the_word(line, take, word):
    assert said(line, take)[1] == word


# --- Apart and together -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("line, take, wanted", [
    ("OpenClips makes films", "Open Clips makes films", ["Open Clips", "makes", "films"]),
    ("our email list", "our e mail list", ["our", "e mail", "list"]),
    ("our API is free", "our A P I is free", ["our", "A P I", "is", "free"]),
    ("the electroencephalography lab", "the electro en ceph a lo graphy lab", ["the", "electro en ceph a lo graphy", "lab"]),
    ("see openclips.ai now", "see open clips dot ai now", ["see", "open clips dot ai", "now"]),
    ("use Seedance today", "use sea dance today", ["use", "sea dance", "today"]),
    ("ask R&D first", "ask R and D first", ["ask", "R and D", "first"]),
])
def test_a_word_said_apart_takes_all_its_parts(line, take, wanted):
    assert said(line, take) == wanted


def test_words_heard_as_one_share_its_seconds_by_their_letters():
    found = speech_match.match("Please check out now".split(), [
        {"word": "please", "start": 0.0, "end": 0.4}, {"word": "checkout", "start": 1.0, "end": 1.8}, {"word": "now", "start": 2.0, "end": 2.2}])
    assert found["times"] == [(0.0, 0.4), (1.0, 1.5), (1.5, 1.8), (2.0, 2.2)] and found["apart"] == 0.0
    many = speech_match.match("e mail mar ke ting".split(), [{"word": "emailmarketing", "start": 0.0, "end": 1.4}])["times"]
    assert many == [(0.0, 0.1), (0.1, 0.5), (0.5, 0.8), (0.8, 1.0), (1.0, 1.4)]


def test_a_script_without_spaces_takes_the_words_it_is_made_of():
    assert said("你好世界欢迎来到这里 谢谢大家", "你好 世界 欢迎 来到 这里 谢谢 大家") == ["你好 世界 欢迎 来到 这里", "谢谢 大家"]


# --- Left out, and said besides ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("line, take, wanted", [
    ("brzo i tiho radi", "brzo tiho radi", ["brzo", None, "tiho", "radi"]),
    ("Open OpenClips now", "openclips now", [None, "openclips", "now"]),            # and it does not hide in its neighbour
    ("na ponudu gledaj", "ponuda gledaj", [None, "ponuda", "gledaj"]),
    ("the app is free", "app is free", [None, "app", "is", "free"]),
    ("it is free today", "it is free", ["it", "is", "free", None]),
    ("we sell bags", "um we well you know sell so bags okay", ["we", "sell", "bags"]),
    ("a b c d", "a x c d", ["a", None, "c", "d"]),
])
def test_what_nobody_said_is_none_and_what_nobody_wrote_is_passed_over(line, take, wanted):
    assert said(line, take) == wanted


def test_a_sentence_left_out_leaves_the_rest_in_place():
    line = "Open the app. Pick a photo of your product and the style you like. Then press the button and wait a minute."
    found = speech_match.match(line.split(), heard("open the app then press the button and wait a minute"))
    assert [t is None for t in found["times"]] == [False] * 3 + [True] * 11 + [False] * 8
    assert found["times"][14] == (3.0, 3.8) and not found["other_words"] and 0.2 < found["apart"] < 0.6


# --- Numbers and money ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("number, take", [
    ("2026", "2026."), ("2026", "twenty twenty six"), ("2026", "two thousand and twenty six"), ("2026", "dve hiljade dvadeset šeste"),
    ("2026", "dvije tisuće i dvadeset šest"), ("2026", "две хиљаде двадесет шест"), ("2005", "twenty oh five"), ("1999", "hiljadu devetsto devedeset devete"),
    ("$1,965", "1965 dollars"), ("$1,965", "$1,965"), ("$1,965", "one thousand nine hundred and sixty five dollars"), ("$1,965", "nineteen sixty five"),
    ("$19.99", "nineteen dollars and ninety nine cents"), ("$19.99", "nineteen ninety nine"), ("$5.00", "five bucks"),
    ("1.600_€", "1600 eura"), ("1.600_€", "1 600 €"), ("1.600_€", "hiljadu šesto evra"), ("1.600_€", "tisuću i šeststo eura"), ("1.600_€", "1.600€"),
    ("3.499_din", "tri hiljade četiristo devedeset devet dinara"), ("600_€", "šesto eura"),
    ("100%", "one hundred percent"), ("100%", "a hundred per cent"), ("100%", "sto posto"), ("30%", "trideset odsto"),
    ("2M", "two million"), ("1.6M", "one point six million"), ("300k", "tristo hiljada"), ("4K", "four k"),
    ("2,5", "dva i po"), ("1.25", "one point twenty five"), ("5_kg", "five kilograms"), ("60fps", "sixty frames per second"),
    ("25", "dvadesetpet"), ("1st", "first"), ("9:30", "nine thirty"), ("16:9", "sixteen by nine"), ("GPT-4", "G P T four"), ("10x", "ten times"),
])
def test_a_number_takes_all_the_words_it_was_said_with(number, take):
    found = said(f"tačno {number} sada", f"tačno {take} sada")
    assert found == ["tačno", take, "sada"]


def test_a_number_said_in_words_may_be_heard_in_digits():
    heard_as = [{"word": "Samo", "start": 0.0, "end": 0.5}, {"word": "2026.", "start": 1.0, "end": 3.4}, {"word": "godine", "start": 3.5, "end": 4.0}]
    found = speech_match.match("Samo dve hiljade dvadeset seste godine".split(), heard_as)
    assert found["times"] == [(0.0, 0.5), (1.0, 1.313), (1.313, 2.043), (2.043, 2.878), (2.878, 3.4), (3.5, 4.0)] and found["apart"] == 0.0


@pytest.mark.parametrize("line, take, wanted", [
    ("pay $5 and one more thing", "pay five dollars and one more thing", ["pay", "five dollars", "and", "one", "more", "thing"]),
    ("pay 5 dollars", "pay five dollars", ["pay", "five", "dollars"]),
    ("3 5 7 go", "three five seven go", ["three", "five", "seven", "go"]),
    ("$5 $10 $20 plans", "five ten and twenty dollars plans", ["five", "ten", "twenty dollars", "plans"]),
    ("od 20 do 30% manje", "od dvadeset do trideset posto manje", ["od", "dvadeset", "do", "trideset posto", "manje"]),
    ("only one second left", "only one second left", ["only", "one", "second", "left"]),
])
def test_a_number_leaves_other_numbers_alone(line, take, wanted):
    assert said(line, take) == wanted


# --- Repeats ----------------------------------------------------------------------------------------------------------


def test_repeats_do_not_pull_later_words_away():
    assert said("again and again and again we win", "again and again we win")[-2:] == ["we", "win"]
    times = speech_match.match("Stop now. Look at this. Stop now. Look at that.".split(), heard("look at this stop now look at that"))["times"]
    assert times[:2] == [None, None] and [t[0] for t in times[2:]] == [0, 1, 2, 3, 4, 5, 6, 7]
    assert [t[0] for t in speech_match.match("Open the app and save".split(), heard("open the open the app and save"))["times"]] == [2, 3, 4, 5, 6]


def test_a_hundred_repeats_stay_on_their_own_line():
    line = "now we go up and then we come back down".split() * 100
    take = heard(" ".join(line))
    del take[500:510], take[333]       # one line and one more word are not said
    found = speech_match.match(line, take)
    assert sum(t is None for t in found["times"]) == 11 and in_order(found["times"]) and not found["other_words"]
    assert [t[0] for t in found["times"][:330]] == list(range(330)) and [t[0] for t in found["times"][-400:]] == list(range(600, 1000))


# --- How sure the transcript is ---------------------------------------------------------------------------------------


def test_an_unsure_word_may_be_further_off_and_an_exact_one_is_never_dropped():
    assert said("kupi lampu danas", "kupi rampa danas")[1] is None
    assert said("kupi lampu danas", "kupi rampa danas", rampa=0.1)[1] == "rampa"
    assert said("kupi lampu danas", "kupi lampu danas", lampu=0.0) == ["kupi", "lampu", "danas"]
    assert said("ovo i ono", "pa ovo eto i znači ono", i=0.0, ovo=0.01) == ["ovo", "i", "ono"]
    odd = [{"word": "kupi", "start": 0.0, "end": 0.5, "score": None}, {"word": "danas", "start": 0.6, "end": 1.0, "score": 1.0}]
    assert speech_match.match(["Kupi", "sada", "danas"], odd)["times"] == [(0.0, 0.5), None, (0.6, 1.0)]


# --- Something else was said ------------------------------------------------------------------------------------------


SCRIPT = "Most people film with a phone and then never touch the clips again. We turn those clips into one ad that sells before lunch."
SRPSKI = "Moja sestra prodaje domaći sapun i svaki put kada objavi novi snimak dobije bar pet poruka istog dana."


@pytest.mark.parametrize("line, take, other", [
    (SCRIPT, "The weather in the mountains was cold so nobody came to the lake and the old boat stayed under the snow all winter", True),
    (SRPSKI, "vozovi za more kreću rano ujutru pa ponesite vodu i nešto lagano za jelo jer je gužva velika", True),
    (SCRIPT, "most people film on the phone and never touch the clip again we turn this clips in to one ad that sell before lunch", False),
    (SCRIPT, "we turn those clips into one ad that sells before lunch", False),
    (SCRIPT, "okay so hello everyone welcome back um " + SCRIPT.lower() + " thank you for watching and see you all next week", False),
    (SRPSKI, "moja sestra prodaje domaci sapun i svaki put kad objavi nov snimak dobije pet poruka", False),
    ("Buy now", "goodnight moon", True), ("Da", "ne", True), ("Da", "da", False),
])
def test_other_words_only_when_the_take_plainly_says_something_else(line, take, other):
    found = speech_match.match(line.split(), heard(take))
    assert found["other_words"] is other and 0.0 <= found["apart"] <= 1.0
    assert found["apart"] > 0.7 if other else found["apart"] < 0.6


KIOSKS = ["How many kiosks did you have when you started?", "We had one kiosk, and it was a fridge with a window.",
          "And how many kiosks do you have today?", "Today we have forty, and the first kiosk is still open."]
LOAN = ["What did the bank say when you asked for the loan?", "The bank said no, twice, so I asked my grandmother.",
        "So your grandmother paid for the first shop?", "She paid for the oven, and the shop paid her back in a year."]
KIOSCI = ["Koliko ste kioska imali na početku?", "Imali smo jedan kiosk, a to je bio frižider sa prozorom.", "A koliko ih imate danas?",
          "Danas ih je četrdeset, a prvi kiosk još radi."]
SAME = [    # the line, and somebody who said it a little otherwise: left out, changed, spelled by ear, numbers in words, more around it
    ("Open the app. Pick a photo of your product and the style you like. Then press the button and wait a minute.", "open the app then press the button and wait a minute"),
    (SCRIPT, "most people film on the phone and never touch the clip again we turn this clips in to one ad that sell before lunch"),
    (SCRIPT, "we turn those clips into one ad that sells before lunch"), (SCRIPT, "okay so hello everyone welcome back um " + SCRIPT.lower() + " thank you for watching"),
    (SRPSKI, "moja sestra prodaje domaci sapun i svaki put kad objavi nov snimak dobije pet poruka"),
    ("A surprise offer on every order you make today with us.", "Free shipping on every order you make today with us"),
    ("Stabilna patika drži cijelom dužinom stopala.", "Stabilna čarapa drži celom dužinom stopala"), ("Uvijek lijepo i bijelo.", "Uvek lepo i belo"),
    ("I love Maybelline mascara today.", "I love maybe lean mascara today"), ("Samo dve hiljade dvadeset seste radi", "samo 2026 radi"),
    ("It costs $1,965 a year", "it costs nineteen sixty five dollars a year"), ("$5 $10 $20 plans", "five ten and twenty dollars plans"),
    ("Hello and welcome. Today I talk with Ana, who runs three bakeries in one small town. Ana, how did it start?", "Ana how did it start"),
    ("Prodali smo 300 hljebova prvog dana, a danas ih prodamo 2.500.", "prodali smo trista hlebova prvog dana a danas ih prodamo dve i po hiljade"),
]


def _worth(line: str, take: str) -> float:
    """The share of the shorter text that the best chain is worth, which `match` holds against its limit."""
    ours, theirs = speech_match._Text(line.split()), speech_match._Text(take.lower().split())
    least = min(ours.letters(0, len(ours)), theirs.letters(0, len(theirs)))
    return speech_match._Search(ours, theirs, [0.0] * len(theirs)).worth / (speech_match.LETTER * least)


def test_the_limit_for_a_line_with_marks_lies_between_the_same_line_and_another_one_of_the_talk():
    same = [_worth(line, take) for line, take in SAME]
    # Two questions in the same words stay alike whatever the limit is: "How many kiosks did you have", "how many kiosks do you have".
    other = [_worth(a, b) for talk in (KIOSKS, LOAN, KIOSCI) for a in talk for b in talk if a != b and {a, b} != {KIOSKS[0], KIOSKS[2]}]
    assert max(other) < 0.36 < speech_match.OTHER_MARKED < 0.8 < min(same)
    for line, take in SAME:
        assert not speech_match.match(line.split(), heard(take), marked=True)["other_words"], line
    assert speech_match.match(LOAN[3].split(), heard(LOAN[2]), marked=True)["other_words"] and not speech_match.match(LOAN[3].split(), heard(LOAN[2]))["other_words"]
    assert not speech_match.match("we sell bags".split(), heard("um we well you know sell so bags okay"), marked=True)["other_words"], "too few words to tell"


# --- Awkward input ----------------------------------------------------------------------------------------------------


def test_empty_lines_and_words_of_punctuation_only():
    assert speech_match.match([], heard("hello there")) == {"times": [], "apart": 1.0, "other_words": True}
    assert speech_match.match(["...", "—"], heard("hello"))["times"] == [None, None]
    assert speech_match.match(["—", "Hello,", "...", "you", "!"], heard("hello you")) == {
        "times": [None, (0.0, 0.8), None, (1.0, 1.8), None], "apart": 0.0, "other_words": False}
    assert speech_match.match(["Hello"], heard("hello"))["times"] == [(0.0, 0.8)]
    assert speech_match.match(["Hello"], heard("— ..."))["times"] == [None]


def test_only_insertions_around_one_word():
    assert said("lamp", " ".join(["um"] * 50 + ["lamp"] + ["uh"] * 50)) == ["lamp"]


def test_seconds_never_run_backwards_even_when_the_transcript_does():
    take = [{"word": "one", "start": 0.0, "end": 1.4}, {"word": "small", "start": 1.0, "end": 1.5}, {"word": "step", "start": 0.9, "end": 1.2},
            {"word": "today", "start": 2.0, "end": 2.0}]
    times = speech_match.match("One small step today".split(), take)["times"]
    assert in_order(times) and times[0] == (0.0, 1.0) and times[1][0] == 1.0 and times[3] == (2.0, 2.0)


def test_any_words_give_an_ordered_answer_of_the_same_length():
    dice = random.Random(4)
    pool = ("again and the 5 five $5 dollars % — 2026 twenty six hundred point million 1..2 ½ i po k a OpenClips open clips ради radi "
            "100% € & e-mail 日本語 日 本").split()
    for _ in range(400):
        line = [dice.choice(pool) for _ in range(dice.randrange(12))]
        take = [dice.choice(pool) for _ in range(dice.randrange(1, 12))]
        found = speech_match.match(line, [{**w, "score": dice.random()} for w in heard(" ".join(take))])
        assert len(found["times"]) == len(line) and in_order(found["times"]) and 0.0 <= found["apart"] <= 1.0, (line, take)


# --- Slips whose answer is known, and long texts ----------------------------------------------------------------------


def _text(dice: random.Random, count: int) -> list[str]:
    """Words as a language has them: a few that come all the time, and many that are rare."""
    made = ["".join(dice.choice("bdfgklmnprstvz") + dice.choice("aeiou") for _ in range(dice.choice((1, 2, 2, 3, 3, 4)))) for _ in range(900)]
    return [made[min(int(dice.paretovariate(0.6)) - 1, dice.randrange(900))] for _ in range(count)]


def _take(line: list[str], dice: random.Random, slips: float) -> tuple[list[dict], list]:
    """The line read with slips, and where each word of it really is: words are left out, said besides, and parted."""
    words, where, at = [], [], 0.0
    for word in line:
        slip = dice.random() / slips
        if slip < 1:
            where.append(None)
            continue
        parts = ["hmmm", word] if slip < 2 else [word[:3], word[3:]] if slip < 3 and len(word) > 5 else [word]
        for part in parts:
            words.append({"word": part, "start": round(at, 3), "end": round(at + 0.25, 3)})
            at += 0.3
        where.append((words[-1 if len(parts) == 1 or parts[0] == "hmmm" else -2]["start"], words[-1]["end"]))
    return words, where


@pytest.mark.parametrize("count, slips", [(30, 0.02), (300, 0.03), (3000, 0.02)])
def test_slips_are_found_where_they_are(count, slips):
    dice = random.Random(count)
    line = _text(dice, count)
    take, where = _take(line, dice, slips)
    found = speech_match.match(line, take)
    wrong = sum(a != b for a, b in zip(found["times"], where))
    assert wrong <= count * 0.01 and not found["other_words"] and in_order(found["times"])


def test_three_thousand_words_are_fast_whatever_they_say():
    dice = random.Random(9)
    line = _text(dice, 3000)
    as_heard = lambda words: [{"word": w, "start": n * 0.3, "end": n * 0.3 + 0.25} for n, w in enumerate(words)]   # noqa: E731
    takes = {"the same": as_heard(line), "slips": _take(line, dice, 0.05)[0], "a third left out": as_heard(line[:1000] + line[2000:]),
             "other words": as_heard(_text(dice, 3000))}
    spent = {}
    for name, take in takes.items():
        began = time.process_time()
        speech_match.match(line, take)
        spent[name] = time.process_time() - began
    began = time.process_time()
    speech_match.match(["again"] * 3000, as_heard(["again"] * 2900))
    spent["one word"] = time.process_time() - began
    assert max(spent.values()) < 2.0 and spent["the same"] < 0.2, spent
