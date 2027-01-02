"""How long words take to say, before anybody has said them.

A count of words is unfair to a language with long ones and blind to a price, so the syllables are
counted, as they are read out: `$29.99` is six of them and `1.200 €` seven. The seconds of one syllable
come from real takes with their words, measured on 29 December 2026, with a stop between two sentences
counted as `STOP_S` and a comma as `COMMA_S`:

| Words in | Takes | One syllable: tenth, middle and ninetieth of a hundred takes |
|---|---|---|
| English, clips of a video model, 5 to 24 words in 4 to 13 s | 33 | 0.18, 0.23, 0.26 s |
| English, clips of a video model, 73 to 110 words in 20 to 30 s | 20 | 0.15, 0.17, 0.19 s |
| English, voice-overs | 104 | 0.18, 0.24, 0.30 s |
| English, people who read a sentence aloud | 15 | 0.16, 0.20, 0.26 s |
| Spanish, transcripts of films | 18 | 0.16, 0.18, 0.19 s |
| Spanish, people who read a sentence aloud | 15 | 0.16, 0.17, 0.20 s |
| Serbian and its neighbours, voice-overs | 56 | 0.16, 0.19, 0.22 s |
| Serbian and Croatian, people who read a sentence aloud | 30 | 0.14, 0.18, 0.22 s |

The fastest of them took `FASTEST_S` a syllable and half of each stop. Words that need more room than that do not
fit. All 65 spoken clips that we made pass, and so do 216 of 220 readings when the clip is as long as the reading
was. When the words of two of those clips are put into one, 44 of 49 are named. Words between the usual pace and
the fastest one fit in a hurry, which many of the takes are on purpose.
"""
from __future__ import annotations

import re
import unicodedata

from core import anchors, prompt

SYLLABLE_S = {"en": 0.22, "es": 0.18, "bhs": 0.185}   # at the usual pace; no other language was measured
FASTEST_S = {"en": 0.16, "es": 0.15, "bhs": 0.135}
HURRIED = 0.5            # how much of a stop is left at the fastest pace
STOP_S, COMMA_S = 0.35, 0.2
EDGES_S = 0.3            # a clip opens and closes on a breath: the least that the takes left before and after the words
EASY_EDGES_S = 0.8       # and what they left as a rule
EMPTY_SHARE = 0.3        # words that fill less of a clip than this leave the speaker waiting; the emptiest of the takes was at 0.48

# How many syllables a number has when it is read out: 0 to 19, the tens, the hundreds, and the words around them.
_READ = {
    "en": {"low": (2, 1, 1, 1, 1, 1, 1, 2, 1, 1, 1, 3, 1, 2, 2, 2, 2, 3, 2, 2), "tens": (0, 0, 2, 2, 2, 2, 2, 3, 2, 2),
           "hundreds": (0, 3, 3, 3, 3, 3, 3, 4, 3, 3), "and": 0, "thousand": 2, "million": 2, "point": 1, "cents": 0, "dot": 1,
           "%": 2, "$": 2, "€": 2, "£": 1},
    "es": {"low": (2, 2, 1, 1, 2, 2, 1, 2, 2, 2, 1, 2, 2, 2, 3, 2, 3, 4, 4, 4), "tens": (0, 0, 2, 2, 3, 3, 3, 3, 3, 3),
           "hundreds": (0, 2, 3, 3, 4, 3, 3, 4, 4, 4), "and": 1, "thousand": 1, "million": 2, "point": 2, "cents": 1, "dot": 2,
           "%": 3, "$": 3, "€": 2, "£": 2},
    "bhs": {"low": (2, 2, 1, 1, 3, 1, 1, 2, 2, 2, 2, 4, 3, 3, 3, 3, 3, 4, 4, 4), "tens": (0, 0, 3, 3, 3, 3, 3, 4, 4, 4),
            "hundreds": (0, 1, 2, 2, 4, 2, 2, 3, 3, 3), "and": 0, "thousand": 3, "million": 3, "point": 2, "cents": 1, "dot": 2,
            "%": 2, "$": 3, "€": 2, "£": 2},
}
_CYRILLIC = str.maketrans({"а": "a", "е": "e", "и": "i", "о": "o", "у": "u", "р": "r"})   # the letters that carry a syllable
_MONEY = "$€£"
_DOT = "\x01"   # a point inside an address, which is read out
_TOKEN = re.compile(rf"{_DOT}|[{_MONEY}]?\d[\d.,:]*\d|[{_MONEY}]?\d|[^\W\d_]+(?:['’-][^\W\d_]+)*|[{_MONEY}%&+@]")
_TAG = re.compile(r"\[[^\]\n]{1,60}\]")                       # a direction for the voice, such as [laughs]
_NAMED = re.compile(r"(?m)^[ \t]*([^\W\d_][\w .'’-]{0,24}):[ \t]+")   # `Mira: ...` at the start of a line


def _family(language: object) -> str:
    return prompt.language_family(language)


def _bare(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.combining(c))


def _count(number: int, read: dict, language: str) -> int:
    if number < 20:
        return read["low"][number]
    if number < 100:
        ten, one = divmod(number, 10)
        return read["tens"][ten] + (read["low"][one] + (read["and"] if number > 30 else 0) if one else 0)
    if number < 1000:
        return read["hundreds"][number // 100] + (_count(number % 100, read, language) if number % 100 else 0)
    size, name = (1_000_000, "million") if number >= 1_000_000 else (1000, "thousand")
    many, rest = divmod(number, size)
    lead = 0 if many == 1 and name == "thousand" and language != "en" else _count(min(many, 999), read, language)   # "mil", "hiljadu"
    return lead + read[name] + (_count(rest, read, language) if rest else 0)


def _number(token: str, read: dict, language: str, money: bool) -> int:
    """The syllables of a number, a price, a time of day or a year, without the name of its unit."""
    if ":" in token:
        return sum(_count(int(part), read, language) for part in token.split(":") if part.isdigit() and int(part))
    point, thousands = (".", ",") if language == "en" else (",", ".")
    token = re.sub(re.escape(thousands) + r"(?=\d{3}(?!\d))", "", token)
    whole, _, rest = token.replace(thousands, point).partition(point)
    value = min(int(re.sub(r"\D", "", whole) or 0), 999_999_999)
    if rest.isdigit():
        if money and len(rest) == 2:
            return _count(value, read, language) + (read["cents"] + _count(int(rest), read, language) if int(rest) else 0)
        return _count(value, read, language) + read["point"] + sum(read["low"][int(digit)] for digit in rest[:3])
    if language == "en" and not money and re.fullmatch(r"19\d\d|20[1-9]\d", whole):   # a year goes in two halves
        return _count(value // 100, read, language) + _count(value % 100, read, language)
    return _count(value, read, language)


def _letters(word: str, language: str) -> int:
    """The syllables of letters that are read one by one, such as `QR`."""
    long = {"en": {"w": 3}, "es": dict.fromkeys("fhjklmnñrsxyzw", 2)}.get(language, {})
    return sum(long.get(letter, 1) for letter in word.lower())


def _word(word: str, language: str) -> int:
    word = word.lower().replace("’", "'")
    if language == "bhs":
        word = _bare(word.translate(_CYRILLIC))
        return max(1, len(re.findall("[aeiou]", word)) + len(re.findall(r"(?<![aeiou])r(?![aeiour])", word)))   # `r` carries `brzo`
    if language == "es":
        word = re.sub(r"(?<=[qg])u(?=[eiéí])", "", word).replace("ü", "u")
        weak = re.findall(r"(?<![aeoáéóíúiu])[iu]+(?![aeoáéóíúiu])|(?<=[^aeoáéóíúiu])y$", word) or ([word] if word == "y" else [])
        return max(1, len(re.findall("[aeoáéóíú]", word)) + len(weak))
    word = _bare(word)
    if language != "en":
        return max(1, len(re.findall("[aeiouyаеёиоуыэюяіїєαεηιουω]+", word)))
    word = re.sub(r"^some(?=[a-z])", "som", word).replace("every", "evry")
    count = len(re.findall("[aeiouy]+", word))
    if count > 1 and (re.search(r"[^aeiouyl]e$|[aeiouy]le$|[^aeiouydt]ed$|[^aeiouyscxzg]es$", word) and not re.search(r"(?:sh|ch)es$", word)):
        count -= 1   # a silent `e`, as in `whole`, `looked` and `makes`
    count += len(re.findall(r"(?<![ct])ia(?!n)|io(?!n|us)|(?<=[^p])eo(?!u)|(?<![gq])ua|(?<=cr)ea(?=t)|(?<=id|ar)ea$", word))
    if re.search(r"[bcdfgklmpstvz]n't$", word):
        count += 1   # `didn't` and `wasn't`, but not `don't`
    return max(1, count)


def said_words(text: str, names: tuple[str, ...] | list[str] = ()) -> str:
    """The words that are really said: without the marks of a script, a direction for the voice, and the
    names that say whose line it is. Such a name stands at the start of a line, and it is one of
    `names`, or several lines begin with one."""
    text = str(text or "")
    known = [re.escape(name.strip()) for name in names if name and name.strip()]
    if known:
        text = re.sub(rf"(?i)(?<![\w-])(?:{'|'.join(known)}):[ \t]+", "", text)
    if len(_NAMED.findall(text)) > 1:
        text = _NAMED.sub("", text)
    return anchors.strip_script_markup(_TAG.sub(" ", text)).strip()


def syllables(text: str, language: object = "en") -> int:
    """How many syllables the words have when they are read out, with their numbers, prices and addresses."""
    family = _family(language)
    read, count, last = _READ.get(family, _READ["en"]), 0, ""
    text = re.sub(r"(?<=\w)\.(?=[a-z]{2,}\b)", f" {_DOT} ", str(text or ""))
    tokens = _TOKEN.findall(text)
    for at, token in enumerate(tokens):
        after = tokens[at + 1] if at + 1 < len(tokens) else ""
        if token == _DOT:
            count += read["dot"]
        elif token in _MONEY:
            count += read[token]
        elif token == "%":
            count += read["%"]
        elif token in "&+@":
            count += 1
        elif any(c.isdigit() for c in token):
            sign = token[0] if token[0] in _MONEY else ""
            bare = token.lstrip(_MONEY)
            cents = bool(sign and family == "en" and re.search(r"\.\d\d$", bare))   # "twenty-nine ninety-nine", with no "dollars"
            count += _number(bare, read, family, bool(sign) or after in tuple(_MONEY)) + (read[sign] if sign and not cents else 0)
        else:
            for part in token.split("-"):
                spelled = part.isupper() and (len(part) == 2 or len(part) > 2 and not re.search("[AEIOUY]", _bare(part)))
                in_address = last == _DOT and len(part) == 2 and part != "me"
                count += _letters(part, family) if spelled or in_address else _word(part, family) if part else 0
        last = token
    return count


def _stops(text: str) -> tuple[int, int]:
    """How often the voice stops between two sentences or lines, and how often at a comma."""
    inside = text.strip().rstrip(".!?…\"”’) ")
    return len(re.findall(r"[.!?…]+[\"”’)]*\s+|\n+", inside)), len(re.findall(r"[,;:–—]\s+|\s[–—-]\s", inside))


def seconds(text: str, language: object, *, fastest: bool = False) -> float | None:
    """How long the words take at the usual pace, or at the `fastest` one. None for a language that was not measured."""
    family = _family(language)
    if family not in SYLLABLE_S:
        return None
    stops, commas = _stops(text)
    rests = (stops * STOP_S + commas * COMMA_S) * (HURRIED if fastest else 1.0)
    return round(syllables(text, language) * (FASTEST_S if fastest else SYLLABLE_S)[family] + rests, 1)


def fit(text: str, language: object, clip_s: float, lengths: tuple[int, ...] | list[int] = (), names: tuple[str, ...] | list[str] = ()) -> dict | None:
    """Why words do not fit a clip, or None when they do. `too` is `long` or `short`, `words` how many are said now,
    `takes_s` the time they take at the usual pace and `least_s` at the fastest, `fits_words` about how many this
    length holds, and `length` the next length of the model (`lengths`) that holds them, or None when it makes none.
    A clip counts as too empty only when the model makes a shorter one that still holds the words."""
    said = said_words(text, names)
    usual, least, words = seconds(said, language), seconds(said, language, fastest=True), len(said.split())
    if not words or usual is None or least is None:
        return None
    holds = [one for one in sorted(lengths) if one >= usual + EASY_EDGES_S]
    if least > clip_s - EDGES_S:
        too, length = "long", next((one for one in holds if one > clip_s), None)
    elif usual < clip_s * EMPTY_SHARE and holds and holds[0] < clip_s:
        too, length = "short", holds[0]
    else:
        return None
    return {"too": too, "words": words, "takes_s": usual, "least_s": least, "clip_s": clip_s, "length": length,
            "fits_words": max(1, int(words * max(0.1, clip_s - EASY_EDGES_S) / max(usual, 0.1)))}
