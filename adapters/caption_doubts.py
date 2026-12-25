"""What a transcript wrote and the voice may not have meant: numbers that can be read in two ways, question marks where nobody
asks, and an accent that means something else. A number is then written in the words that were spoken, which are right in both
readings. Nothing else is changed here, only named, with what it could be."""
from __future__ import annotations

import re

from adapters import caption_words

_TENS = {"en": "ten twenty thirty forty fifty sixty seventy eighty ninety", "es": "diez veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa",
         "de": "zehn zwanzig dreißig vierzig fünfzig sechzig siebzig achtzig neunzig"}
_BEFORE = {"en": "to till", "de": "vor", "es": "menos"}   # "ten to seven", "zehn vor sieben", "las siete menos diez"
_AFTER = {"en": "past after", "de": "nach"}
_RANGE = {"en": "from between open"}   # after one of these, "ten to seven" is a range
_OR = {"en": "or", "es": "o", "de": "oder"}
# Before a time stands a word like these, and before a price another one.
_TIMES = {"en": "at by around until till from before after since about", "es": "a las la sobre desde hasta", "de": "um ab bis gegen vor nach seit"}
_COSTS = {"en": "for costs cost costing only just under pay paid pays", "es": "por cuesta cuestan vale valen solo sólo pago pagas pagué", "de": "für kostet kosten nur zahle zahlst"}
_CLOCK = re.compile(r"(\d{1,2}):(\d{2})")
_PAIR = re.compile(r"(\d{2})[.,](\d{2})")
_AMOUNT = re.compile(r"[$€£]?(\d{1,3}(?:[.,\u00a0]\d{3})+|\d+)(?:[.,]\d{1,2})?\s?[$€£]?")
LARGE = 500   # where the other amounts of a film are at least this, two numbers in a row are hundreds as easily as cents

# A sentence that starts with one of these takes up the one before it: "When it rains? Nobody tells you that."
_ASKS = {"en": "what when where who how why which", "es": "qué cuándo cuánto cuánta cuántos cuántas dónde quién cómo cuál", "de": "was wann wo wer wie warum welche welcher welches"}
_GOES_ON = {"en": "that nobody depends", "es": "eso esto todavía aún nadie depende", "de": "niemand"}
_ASKING = frozenset("is are was were do does did can could will would should have has had am i'm".split())   # with one of these an English question is one


def spelled(number: int, language: str) -> str:
    """A number below a hundred in words, as it is said."""
    low = caption_words._COUNT[language].split()
    if number < len(low):
        return low[number]
    ten, one = _TENS[language].split()[number // 10 - 1], number % 10
    if language == "es" and 20 < number < 30:
        return {22: "veintidós", 23: "veintitrés", 26: "veintiséis"}.get(number, f"veinti{low[one]}")
    if not one:
        return ten
    return f"{ten} y {low[one]}" if language == "es" else f"{'ein' if one == 1 else low[one]}und{ten}" if language == "de" else f"{ten}-{low[one]}"


def _parts(word: str) -> tuple[str, str, str]:
    """The signs before a word, the word, and the signs after it."""
    front, bare, after = re.match(r"^([\"'“‘«(¿¡]*)(.*?)([.,;:!?…\"”’»)]*)$", word, re.S).groups()
    return front, bare, after


def _set(table: dict[str, str], language: str | None) -> set[str]:
    return set(table.get(language or "", "").split())


def _amounts(words: list[dict], language: str | None) -> list[float]:
    """What the prices and large numbers of a film are worth: no years, no times, and nothing that has a unit."""
    out = []
    for n, one in enumerate(words):
        bare = _parts(one["word"])[1]
        if not _AMOUNT.fullmatch(bare) or (n + 1 < len(words) and caption_words.fold(words[n + 1]["word"]) in caption_words.UNITS - _MONEY):
            continue
        whole = float(re.sub(r"\D", "", _AMOUNT.fullmatch(bare).group(1)))
        money = bool(re.search(r"[$€£]|\d[.,]\d{2}$", bare)) or (n + 1 < len(words) and caption_words.fold(words[n + 1]["word"]) in _MONEY)
        near = n > 0 and _parts(words[n - 1]["word"])[1].casefold() in _set(_OR, language)   # "14.75, or 12"
        if money or near or (whole >= LARGE and not (1900 <= whole <= 2100 and re.fullmatch(r"\d{4}", bare))):
            out.append(whole)
    return out


_MONEY = frozenset({"dollars", "dollar", "euros", "euro", "pounds", "evra", "eura", "dinara"})


def as_spoken(words: list[dict], language: str | None) -> tuple[list[dict], list[dict]]:
    """The words, with each number that can be read in two ways written in words, and those places: `at`, `says` and `could`,
    the two readings. "Ten to seven" is a time of day and a range, "eleven ninety-nine" is 11.99 and 1,199."""
    if language not in _TENS:
        return words, []
    out, told, n = [], [], 0

    def say(one: dict, text: str) -> list[dict]:
        front, _, after = _parts(one["word"])
        if not out or caption_words.stops(out[-1]):
            text = text[:1].upper() + text[1:]
        return caption_words._over([one], f"{front}{text}{after}".split(" "))
    while n < len(words):
        front, bare, after = _parts(words[n]["word"])
        three = [_parts(w["word"]) for w in words[n:n + 3]]
        before = _parts(words[n - 1]["word"])[1].casefold() if n else ""
        link = three[1][1].casefold() if len(three) == 3 and not after and not three[1][2] else ""
        if link in _set(_BEFORE, language) | _set(_AFTER, language) and before not in _set(_RANGE, language):
            one, two = (re.fullmatch(r"(\d{1,2})(:00)?", three[k][1]) for k in (0, 2))
            minute, hour = (two, one) if language == "es" else (one, two)
            if one and two and (one.group(2) or two.group(2)) and 1 <= int(minute.group(1)) < 30 and 1 <= int(hour.group(1)) <= 12:
                a, b, m, h = int(one.group(1)), int(two.group(1)), int(minute.group(1)), int(hour.group(1))
                time = f"{h}:{m:02}" if link in _set(_AFTER, language) else f"{(h - 2) % 12 + 1}:{60 - m}"
                if link == "to":   # the others are a time and nothing else
                    told.append({"at": words[n]["start"], "says": f"{spelled(a, language)} to {spelled(b, language)}", "could": (time, f"{a}:00 to {b}:00")})
                out += [*say(words[n], spelled(a, language)), words[n + 1], *say(words[n + 2], spelled(b, language))]
                n += 3
                continue
        unit = n + 1 < len(words) and not after and caption_words.fold(words[n + 1]["word"]) in caption_words.UNITS
        pair, clock = _PAIR.fullmatch(bare), _CLOCK.fullmatch(bare)
        if pair and not unit and int(pair.group(1)) >= 10 and int(pair.group(2)) >= 10:
            others = _amounts([w if k != n else {**w, "word": "-"} for k, w in enumerate(words)], language)
            # The same number again proves nothing, and neither does a film without any other price.
            if not others or max(others) >= LARGE:
                a, b = int(pair.group(1)), int(pair.group(2))
                text, comma = f"{spelled(a, language)} {spelled(b, language)}", "." if language == "en" else ","
                told.append({"at": words[n]["start"], "says": text, "could": (f"{a}{comma}{b}", f"{a // 10}{',' if language == 'en' else '.'}{a % 10}{b}")[::-1 if others else 1]})
                out += say(words[n], text)
                n += 1
                continue
        if clock and int(clock.group(2)) >= 10 and before in _set(_COSTS, language) and before not in _set(_TIMES, language) and _amounts(words, language):
            a, b = int(clock.group(1)), int(clock.group(2))
            text = f"{spelled(a, language)} {spelled(b, language)}"
            told.append({"at": words[n]["start"], "says": text, "could": (f"{a}{'.' if language == 'en' else ','}{b}", bare)})
            out += say(words[n], text)
            n += 1
            continue
        out.append(words[n])
        n += 1
    return out, told


def clocks(words: list[dict]) -> list[dict]:
    """The numbers that stand as a time of day and can be a price: "thirteen thirty" is written 13:30 for both. Not a full
    hour, which nobody says of a price, and not one with "am" or "Uhr" behind it."""
    out = []
    for one, after in zip(words, [*(w["word"] for w in words[1:]), ""]):
        bare = _parts(one["word"])[1]
        clock = _CLOCK.fullmatch(bare)
        if clock and clock.group(2) != "00" and caption_words.fold(after) not in ("am", "pm", "uhr"):
            out.append({"at": one["start"], "says": bare, "could": bare.replace(":", ".")})
    return out


def signs(words: list[dict], language: str | None) -> list[dict]:
    """The question marks and accents that a voice may not have meant: the place of the `word`, what it `says`, and what it
    `could` be. A recogniser hears a pause and writes a question where a sentence only goes on."""
    out, start = [], 0
    for n, one in enumerate(words):
        if caption_words.fold(one["word"]) == "asi" and n and _parts(words[n - 1]["word"])[1].casefold() == "aún" and language == "es":
            says = f"{_parts(words[n - 1]['word'])[1]} {_parts(one['word'])[1]}"
            out.append({"word": n - 1, "at": words[n - 1]["start"], "says": says, "could": says.replace("ú", "u"), "why": "accent"})
        if not caption_words.stops(one):
            continue
        said, follows, start = words[start:n + 1], words[n + 1:], n + 1
        opens = next((k for k in range(1, len(said)) if said[k]["word"].startswith("¿") and not re.search(r"\W$", said[k - 1]["word"])), None)
        if opens and "?" in one["word"]:   # "y aun así ¿sabes lo que digo?": no comma before it, so the sentence only goes on
            out.append(_question(words, n + 1 - len(said) + opens, n, None))
            continue
        if "?" not in one["word"] or not follows:
            if "?" in one["word"] and _statement(said, language):
                out.append(_question(words, n + 1 - len(said), n, None))
            continue
        first, second = _parts(said[0]["word"])[1].casefold(), _parts(follows[0]["word"])[1].casefold()
        near = follows[0]["start"] - one["end"] < 0.7
        ends = " ".join(_parts(w["word"])[1].casefold() for w in follows[:2])
        texts = {_parts(w["word"])[1].casefold() for w in said}
        goes_on = first in _set(_ASKS, language) and second in _set(_GOES_ON, language) and second not in texts and (
            language != "en" or len(said) > 1 and _parts(said[1]["word"])[1] == "to" or not texts & _ASKING)
        again = "?" in "".join(w["word"] for w in follows[:8]) and ends.split()[-1:] == [_parts(one["word"])[1].casefold()]   # "the big one? The one with"
        if near and (goes_on or again):
            out.append(_question(words, n + 1 - len(said), n, follows[0]))
        elif _statement(said, language):
            out.append(_question(words, n + 1 - len(said), n, None))
    return out


def _statement(said: list[dict], language: str | None) -> bool:
    """Whether a Spanish question asks nothing by its words: it is long, it goes on with ", y" or "y aun así", and no word that asks."""
    texts = [_parts(w["word"])[1].casefold() for w in said]
    joined = any((w["word"].endswith(",") or third in ("aún", "aun")) and nxt in ("y", "pero", "e") for w, nxt, third in zip(said, texts[1:], [*texts[2:], ""]))
    return language == "es" and len(said) >= 6 and joined and not set(texts) & _set(_ASKS, language)


def _question(words: list[dict], a: int, b: int, after: dict | None) -> dict:
    said = " ".join(w["word"] for w in words[a:b + 1])
    plain = re.sub(r"^¿(.)", lambda m: m.group(1), said)
    if after is None:   # what follows a word of the same sentence keeps its small letter
        return {"word": a, "at": words[a]["start"], "says": said, "could": re.sub(r"\?+", ".", plain), "why": "question"}
    follows = after["word"]
    lower = follows if follows[:1].isupper() and follows.rstrip(".,") == "I" else follows[:1].lower() + follows[1:]
    return {"word": a, "at": words[a]["start"], "says": f"{said} {follows}", "could": f"{re.sub(r'[?]+', ',', plain)} {lower}", "why": "question"}
