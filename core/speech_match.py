"""Which heard word belongs to which word of the script.

Each place where a word of the script could have been heard is a piece: one word for one, one for several ("OpenClips" and
"open clips"), or a number for the words that say it. The answer is the chain of pieces that keeps the order, holds the most
letters and has the fewest breaks, so that words which stand together stay together and a repeat finds its own place. Words
are compared and not one long row of letters, since a word that nobody said would find its letters in its neighbours."""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from functools import lru_cache

from core.spoken import MONEY_WORDS, fold_word

LETTER = 100                # what a letter that agrees is worth
PIECE, BREAK = 100, 180     # what a piece is worth beside its letters, and what a break in the chain costs
ALIKE, ALIKE_SHORT = 0.68, 0.75     # the share of letters that two words need, and that two very short ones need
ALIKE_START = 0.50          # the same when one is the beginning of the other ("open", "OpenClips")
ALIKE_PARTS = 0.70          # the same for a word and its parts together
UNSURE, LOOSER = 0.6, 0.25  # below this confidence a heard word needs less, and how much less at no confidence
NUMBER_RUN, ASIDE = 16, 3   # the longest number in words, and the words in it that are no number ("four out of five")
SHORT, MOST = 90_000, 300_000       # pairs of words: up to here a text is not cut, and the most that are compared at once
RARE = 9                    # three words are rare when their places in both texts make at most this many pairs
DRIFT = 12                  # a cut that lies this many words further off than the cuts beside it is not trusted
OTHER = 0.28                # a chain worth less than this share of the shorter text: something else was said
OTHER_MARKED, FEW = 0.45, 4 # the same for a script with marks, which is only measured from so many words on: see `match`

# --- One word ---------------------------------------------------------------------------------------------------------

_SOUNDS = str.maketrans({"c": "k", "q": "k", "y": "i", "j": "i", "w": "v", "z": "s", "x": "ks"})


@lru_cache(maxsize=16384)
def _key(raw: str) -> str:
    return fold_word(raw.replace("&", " and ").replace("+", " plus "))


@lru_cache(maxsize=16384)
def _sound(key: str) -> str:
    """A word roughly as it sounds, so that a name spelled by ear ("Clavio") is close to the name ("Klaviyo")."""
    return key.replace("ph", "f").translate(_SOUNDS)


@lru_cache(maxsize=16384)
def _places(word: str) -> dict[str, int]:
    """Where each letter of a word stands: a whole number with a bit for each place."""
    where: dict[str, int] = {}
    for n, letter in enumerate(word):
        where[letter] = where.get(letter, 0) | 1 << n
    return where


def _step(where: dict[str, int], free: int, word: str) -> int:
    """The places of a word that are still free when the letters of `word` have been found in it, in order and as many
    as can be. A row of the usual table of two words is one whole number here, so that each letter takes one step."""
    for letter in word:
        hit = free & where.get(letter, 0)
        free = free + hit | free - hit
    return free


@lru_cache(maxsize=65536)
def _common(a: str, b: str) -> int:
    """How many letters two words have in common, in order."""
    full = (1 << len(a)) - 1
    return len(a) - (_step(_places(a), full, b) & full).bit_count()


# --- Numbers ----------------------------------------------------------------------------------------------------------

_SCALES = {"k": 10**3, "m": 10**6, "b": 10**9}
_POINT = {"point", "dot", "comma", "zarez", "tacka", "tocka", "koma", "cela", "celih", "cijela", "cijelih"}
_LINK = {"and", "i", "per"}     # said inside a number, never at its end
_MONEY = MONEY_WORDS | {"buck", "bucks", "cent", "cents", "centi", "yen", "dolar", "dolara", "dolari", "evri", "funta", "funti",
                        "dinar", "dinara", "maraka", "kuna", "kune", "procenat", "procenta", "procenata", "postotak", "postotaka",
                        "eur", "usd", "gbp", "rsd", "din"}
_SIGN = re.compile(r"[%€$£¥]")
_AFTER = {"times": "x", "puta": "x", "sat": "h", "sata": "h", "sati": "h"}     # a word that is written as one letter after a number
_ENDING = re.compile(r"(?:a|e|i|o|u|og|oga|om|oj|ih|im|eg|ega|em|th)$")
_A_HUNDRED = re.compile(r"\ban?\s+(?=hundred|thousand|million|billion)", re.I)
_AND_A_HALF = re.compile(r"\band a half\b|\b[iи] (?:pola?|по(?:ла)?|po)\b", re.I)
_PIECE = re.compile(r"\d+(?:[.,:]\d+)*(?:(?:st|nd|rd|th)\b)?|[^\W\d_]+|[%€$£¥]", re.I)


def _number_words() -> dict[str, int]:
    """English, and Serbian, Croatian, Bosnian and Montenegrin without accents. "Third" and "treći" count too, since a
    year or a date is said that way. `_spoken_values` takes off what changes at the end of a word."""
    rows = ((0, 1, "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
                   "eighteen nineteen"),
            (0, 1, "nula jedan dva tri cetiri pet sest sedam osam devet deset jedanaest dvanaest trinaest cetrnaest petnaest sesnaest "
                   "sedamnaest osamnaest devetnaest"),
            (20, 10, "twenty thirty forty fifty sixty seventy eighty ninety"),
            (20, 10, "twentie thirtie fortie fiftie sixtie seventie eightie ninetie"),
            (20, 10, "dvadeset trideset cetrdeset pedeset sezdeset sedamdeset osamdeset devedeset"),
            (100, 100, "sto dvesta trista cetiristo petsto seststo sedamsto osamsto devetsto"))
    words = {word: start + step * n for start, step, line in rows for n, word in enumerate(line.split())}
    others = {0: "oh", 1: "first jedn prv", 2: "second dve dvije drug", 3: "third trec", 4: "cetri cetvrt", 5: "fif", 7: "sedm",
              8: "eigh osm", 9: "nin", 12: "twelf", 200: "dvesto dvjesta dvjesto dvijesta", 300: "tristo", 400: "cetristo",
              100: "hundred stotin", 10**3: "thousand hiljad tisuc", 10**6: "million milion milijun", 10**9: "billion milijard"}
    return words | {word: value for value, line in others.items() for word in line.split()}


_NUMBER_WORDS = _number_words()


@lru_cache(maxsize=4096)
def _spoken_values(key: str) -> tuple[int, ...]:
    """The values that a number word says: one, or two when they are written together ("dvadesetpet")."""
    if key in _NUMBER_WORDS:
        return (_NUMBER_WORDS[key],)
    stem = _ENDING.sub("", key)
    if stem in _NUMBER_WORDS and stem not in ("sto", "oh"):
        return (_NUMBER_WORDS[stem],)
    for cut in range(len(key) - 2, 2, -1):
        if key[:cut] in _NUMBER_WORDS and (rest := _spoken_values(key[cut:])):
            return (_NUMBER_WORDS[key[:cut]], *rest)
    return ()


def _written_values(piece: str) -> list:
    """The values of a number in digits. They are text, so that "20" and "6" stay 206 and only spoken ones add up."""
    piece = re.sub(r"[a-z]+$", "", piece, flags=re.I)
    if grouped := re.fullmatch(r"(\d{1,3}(?:[.,]\d{3})+)(?:[.,](\d{1,2}))?", piece):
        return [re.sub(r"\D", "", grouped[1]), *([".", grouped[2]] if grouped[2] else [])]
    first, *rest = re.split(r"[.,:]", piece)
    return [first, *([".", *rest] if rest else [])]


def _digits(values: list) -> str:
    """Values as one row of digits: "twenty twenty six" and "two thousand and twenty six" are both 2026. What comes after
    a point follows without it, and is left out when it is all 0."""
    said, start, point = "", 0, None        # the digits so far, and where in them a number with a point and its point lie
    whole, part = 0, None                   # the number that is being said: its thousands, and what is below them

    def told() -> str:
        return part if isinstance(part, str) and not whole else str(whole + int(part or 0)) if whole or part is not None else ""

    for value in values:
        if value == ".":
            start, said = len(said), said + told()
            point, whole, part = len(said), 0, None
        elif value in _SCALES.values():
            if point is None:
                whole += (1 if part is None else int(part)) * value
            else:                           # "one point six million"
                said += told()
                whole, said, point = int(said[start:] or 1) * value // 10 ** (len(said) - point), said[:start], None
            part = None
        elif part is None:
            part = value
        elif value == 100 and 0 < int(part) < 100:
            part = int(part) * 100
        elif isinstance(part, int) and isinstance(value, int) and _adds(part, value):
            part += value
        else:
            said, whole, part = said + told(), 0, value
    said += told()
    return said if point is None or said[point:].strip("0") else said[:point]


def _adds(before: int, value: int) -> bool:
    """Whether a value goes on with the number before it: "twenty" and "six", "two hundred" and "twelve"."""
    return 0 < value < (100 if before and before % 100 == 0 else 10 if before > 19 and before % 10 == 0 else 0)


class _Reading:
    """A few words in a row as a number would be written: `texts` are the ways to read them, `digits` those of the first
    way, and `signed` says whether there is money or a percent in them."""

    def __init__(self, raws: list[str]) -> None:
        said = _AND_A_HALF.sub("point five", _A_HUNDRED.sub("one ", unicodedata.normalize("NFC", " ".join(raws))))
        pieces = _PIECE.findall(said)
        keys = [_key(piece) for piece in pieces]
        self.signed = any(not key or key in _MONEY for key in keys)
        self.pieces = [(piece, key) for piece, key in zip(pieces, keys) if key and key not in _MONEY]
        self.texts = (self._text(False), self._text(True))
        self.digits = re.sub(r"\D", "", self.texts[0])

    def _text(self, other: bool) -> str:
        """In the `other` way "k", "m" and "b" are thousands, millions and billions, a "second" is what comes after the
        first and no part of a minute, and "šesto" is six hundred also without a thousand before it."""
        text, values = "", []
        for piece, key in self.pieces:
            if piece[0].isdecimal():
                values += _written_values(piece)
            elif values and key in _POINT:
                values.append(".")
            elif values and other and key in _SCALES:
                values.append(_SCALES[key])
            elif values and key in _AFTER:
                text, values = text + _digits(values) + _AFTER[key], []
            elif key == "sesto" and (other or values and values[-1] in _SCALES.values()):
                values.append(600)
            elif (spoken := _spoken_values(key)) and (other or key != "second"):
                values += spoken
            elif not (values and key in _LINK):
                text, values = text + _digits(values) + key, []
        return text + _digits(values)

    def share(self, run: _Reading, count: int) -> float:
        """How well a run of `count` words says this number."""
        if run.signed and not self.signed and count > 1:    # "dollars" is a word of its own when no sign asks for it
            return 0.0
        sure = 1.0 if run.signed == self.signed else 0.95
        if any(a == b or _same_unit(a, b) for a in self.texts for b in run.texts):
            return sure
        if not (run.texts[0][:1].isdecimal() and run.texts[0][-1].isdecimal()):
            return 0.0
        if self.digits == run.digits:       # with other words inside: "four out of five"
            return 0.85 * sure
        near = 2 * _common(self.digits, run.digits) / (len(self.digits) + len(run.digits))
        return 0.9 * near * sure if near >= ALIKE_PARTS and len(self.digits) > 2 else 0.0


def _same_unit(a: str, b: str) -> bool:
    """"5kg" is "5 kilograms", and "60fps" is "60 frames per second": the letters of the short one stand in the long one."""
    one, two = re.fullmatch(r"(\d+)(\D+)", a), re.fullmatch(r"(\d+)(\D+)", b)
    if not one or not two or one[1] != two[1] or one[2][0] != two[2][0]:
        return False
    short, long = sorted((one[2], two[2]), key=len)
    rest = iter(long)
    return all(letter in rest for letter in short)


# --- One text ---------------------------------------------------------------------------------------------------------


class _Text:
    """The words of one side that can be compared, and where each of them stands in what was given (`at`)."""

    def __init__(self, raws: list[str]) -> None:
        self.at = [n for n, raw in enumerate(raws) if _key(raw) or _SIGN.search(raw)]
        self.raw = [raws[n] for n in self.at]
        self.key = [_key(raw) for raw in self.raw]
        self.sound = [_sound(key) for key in self.key]
        self.has = [sum(1 << n for n in {ord(letter) & 63 for letter in sound}) for sound in self.sound]     # which letters
        self.digit = [any(letter.isdecimal() for letter in key) for key in self.key]
        self._runs: dict[int, list[tuple[int, _Reading]]] = {}

    def __len__(self) -> int:
        return len(self.at)

    def letters(self, n: int, count: int = 1) -> int:
        return sum(map(len, self.key[n:n + count]))

    def runs(self, n: int) -> list[tuple[int, _Reading]]:
        """The numbers that may be said from word `n` on: how many words each takes, and how it reads."""
        if n not in self._runs:
            found, aside, number = [], 0, False
            for count, key in enumerate(() if self.key[n] in _MONEY else self.key[n:n + NUMBER_RUN], 1):
                says = self.digit[n + count - 1] or bool(_spoken_values(key))
                number = number or says
                aside = 0 if says or not key or key in _MONEY or key in _LINK or key in _POINT else aside + 1
                if aside > ASIDE:
                    break
                if number and key not in _LINK and key not in _POINT:
                    found.append((count, _Reading(self.raw[n:n + count])))
            self._runs[n] = found
        return self._runs[n]


# --- Pieces and the chain ---------------------------------------------------------------------------------------------


def _parts(whole: str, sounds: list[str], start: int, end: int, looser: float) -> list[tuple[int, float]]:
    """How many words from `start` on, two or more, make up `whole` together, and how well. The first and the last must
    each bring at least half of their own letters, or else a word that was left out would hide in its neighbour."""
    first, size, found = sounds[start], len(whole), []
    if start + 1 >= end or len(first) + len(sounds[start + 1]) > size * 1.5 + 1 or 2 * _common(whole[:len(first) + 2], first) < len(first):
        return found
    where, full = _places(whole), (1 << size) - 1
    free = _step(where, full, first)        # the letters that all the parts leave free, and those that all but the first do
    others, length, before = full, len(first), size - (free & full).bit_count()
    for n in range(start + 1, end):
        part = sounds[n]
        length += len(part)
        if length > size * 1.5 + 1:
            break
        free, others = _step(where, free, part), _step(where, others, part)
        common = size - (free & full).bit_count()
        share, brings, before = 2 * common / (size + length), common - before, common
        if part and share >= ALIKE_PARTS - looser and 2 * brings >= len(part) and 2 * (common - size + (others & full).bit_count()) >= len(first):
            found.append((n - start + 1, share))
    return found


class _Search:
    """The best chain between a script and what was heard. `chain` holds its pieces: (word of the script, heard word, how
    many of each, how alike)."""

    def __init__(self, line: _Text, heard: _Text, looser: list[float]) -> None:
        self.line, self.heard, self.looser = line, heard, looser
        self.numbers: dict[tuple[str, bool, int], list[tuple[int, float]]] = {}
        self.chain: list[tuple[int, int, int, int, float]] = []
        self.worth = i = j = 0
        for i1, j1 in self._cuts():
            self._stretch(i, i1, j, j1)
            self.worth += LETTER * line.letters(i1) + PIECE
            self.chain.append((i1, j1, 1, 1, 1.0))
            i, j = i1 + 1, j1 + 1
        self._stretch(i, len(line), j, len(heard))

    def _cuts(self) -> list[tuple[int, int]]:
        """Where a long text is cut into short stretches: at words that are surely the same, since both their neighbours
        agree as well and the three are rare."""
        a, b = self.line.key, self.heard.key
        if len(a) * len(b) <= SHORT:
            return []
        places: dict[tuple, tuple[list[int], list[int]]] = {}
        for side, keys in enumerate((a, b)):
            for n, three in enumerate(zip(keys, keys[1:], keys[2:]), 1):
                places.setdefault(three, ([], []))[side].append(n)
        rows: dict[int, list] = {}
        for ours, theirs in places.values():
            if len(ours) * len(theirs) <= RARE:
                for i in ours:
                    rows[i] = [(j, 1, 1, 1.0, LETTER * len(a[i])) for j in theirs]
        found = [(0, 0), *((i, j) for i, j, *_ in _best_chain(len(a), len(b), lambda i: rows.get(i, ()))[1]), (len(a), len(b))]
        drift = [j - i for i, j in found]
        return [cut for cut, before, here, after in zip(found[1:], drift, drift[1:], drift[2:])
                if min(abs(here - before), abs(here - after)) <= DRIFT]

    def _stretch(self, i0: int, i1: int, j0: int, j1: int) -> None:
        """Words `i0` to `i1` of the script against the heard ones `j0` to `j1`. A stretch that is still very long, such as
        a line said a thousand times, is only compared near its diagonal."""
        tall, wide = i1 - i0, j1 - j0
        if not tall or not wide:
            self.worth -= BREAK if tall or wide else 0
            return
        reach = wide if tall * wide <= MOST else max(1, MOST // tall // 2)

        def pieces(i: int) -> list:
            if reach < wide:
                middle = i * wide // tall
                return self._pieces(i0 + i, i1, j0, max(j0, j0 + middle - reach), min(j1, j0 + middle + reach), j1)
            return self._pieces(i0 + i, i1, j0, j0, j1, j1)

        worth, chain = _best_chain(tall, wide, pieces)
        self.worth += worth
        self.chain += [(i0 + i, j0 + j, a, b, share) for i, j, a, b, share in chain]

    def _pieces(self, i: int, i1: int, j0: int, low: int, high: int, j1: int) -> list[tuple[int, int, int, float, int]]:
        """Everything that word `i` of the script may be, alone or with the words after it."""
        line, heard, out = self.line, self.heard, []
        key, sound, size, has = line.key[i], line.sound[i], len(line.sound[i]), line.has[i]

        def add(j: int, a: int, b: int, share: float) -> None:
            letters = (line.letters(i, a) + heard.letters(j, b)) / 2
            out.append((j - j0, a, b, share, int((LETTER * letters + PIECE) * max(0.1, 2 * share - 1))))

        for j in range(low, high):
            other, looser = heard.sound[j], self.looser[j]
            if heard.key[j] == key and key:
                add(j, 1, 1, 1.0)
            elif size and other:
                both = size + len(other)
                need = (ALIKE if both > 6 else ALIKE_SHORT) - looser
                if min(size, len(other)) > 3 and (sound.startswith(other) or other.startswith(sound)):
                    need = min(need, ALIKE_START)
                most = min(size - (has & ~heard.has[j]).bit_count(), len(other) - (heard.has[j] & ~has).bit_count())
                if 2 * most >= need * both and (share := 2 * _common(sound, other) / both) >= need:
                    add(j, 1, 1, min(share, 0.98))
                if len(other) < size:
                    for b, share in _parts(sound, heard.sound, j, j1, looser):
                        add(j, 1, b, share)
                else:
                    for a, share in _parts(other, line.sound, i, i1, looser):
                        add(j, a, 1, share)
            if line.digit[i]:
                for b, share in self._number(line, i, heard, j):
                    if j + b <= j1:
                        add(j, 1, b, share)
            elif heard.digit[j]:
                for a, share in self._number(heard, j, line, i):
                    if i + a <= i1:
                        add(j, a, 1, share)
        return out

    def _number(self, one: _Text, n: int, other: _Text, start: int) -> list[tuple[int, float]]:
        """How many words of the other text from `start` on say the number that is word `n` of this one, and how well."""
        asked = one.raw[n], one is self.line, start
        if asked not in self.numbers:
            number = one.runs(n)[0][1]
            found = [(count, share) for count, run in other.runs(start) if (share := number.share(run, count))]
            best = max((share for _, share in found), default=0.0)
            self.numbers[asked] = [(count, share) for count, share in found if share == best or best < 0.95]
        return self.numbers[asked]


def _best_chain(tall: int, wide: int, pieces) -> tuple[int, list[tuple[int, int, int, int, float]]]:
    """The chain of pieces that is worth the most, over `tall` words of the script and `wide` heard ones. `pieces(i)` gives
    those that begin at word `i`: (heard word, how many of each, how alike, worth).

    A piece joins the best chain that ends before it. That is one which touches it, or, at the cost of a `BREAK`, any that
    ends earlier. Of the earlier ones only those are kept that no other beats with an earlier end (`ends`, `worths`), so
    the best is found by halving and the table of all pairs is never written out."""
    links: list[tuple] = []
    due: list[list[tuple[int, int, int]]] = [[] for _ in range(tall + 1)]
    due[0].append((0, 0, -1))
    ends, worths, lasts = [-1], [float("-inf")], [-1]
    touching: dict[int, tuple[int, int]] = {}

    def best(j: int) -> tuple[int, int]:
        at = bisect_right(ends, j) - 1
        near = touching.get(j)
        return near if near and near[0] >= worths[at] else (worths[at], lasts[at])

    for i in range(tall + 1):
        touching = {}
        for end, worth, link in due[i]:
            if end not in touching or worth > touching[end][0]:
                touching[end] = (worth, link)
        for end, (worth, link) in touching.items():
            at = bisect_right(ends, end)
            if worths[at - 1] >= worth - BREAK:
                continue
            upto = at
            while upto < len(ends) and worths[upto] <= worth - BREAK:
                upto += 1
            at -= ends[at - 1] == end
            ends[at:upto], worths[at:upto], lasts[at:upto] = [end], [worth - BREAK], [link]
        if i == tall:
            break
        for j, a, b, share, worth in pieces(i):
            before, link = best(j)
            due[i + a].append((j + b, before + worth, len(links)))
            links.append((link, (i, j, a, b, share)))
    total, link = best(wide)
    chain = []
    while link >= 0:
        link, piece = links[link]
        chain.append(piece)
    return total, chain[::-1]


# --- The answer -------------------------------------------------------------------------------------------------------


def match(line: list[str], heard: list[dict], *, marked: bool = False) -> dict:
    """Give each word of `line` the seconds in which it was heard.

    Returns `times` (`(start, end)` for each word, `None` where nobody was heard saying it), `apart` (0 is word for word,
    1 has nothing in common), and `other_words` (True when the take plainly says something else than the script).

    Pictures hang on a `marked` line, so there the take of another line of the same talk counts as something else too. Its
    limit lies between two measured groups (`tests/test_speech_match.py`): a line that somebody shortened, changed or said
    with its numbers in words is worth 0.86 of the shorter text or more, and another line of the same talk 0.35 or less."""
    ours, theirs = _Text(line), _Text([str(w["word"]) for w in heard])
    if ours.key == theirs.key:
        chain, other = [(n, n, 1, 1, 1.0) for n in range(len(ours))], False
    else:
        search = _Search(ours, theirs, [_looser(heard[n].get("score")) for n in theirs.at])
        chain = search.chain
        other = search.worth < LETTER * (OTHER_MARKED if marked and len(ours) >= FEW else OTHER) * min(
            ours.letters(0, len(ours)), theirs.letters(0, len(theirs)))
    times: list[tuple[float, float] | None] = [None] * len(line)
    agree = 0.0
    for i, j, a, b, share in chain:
        first, last = heard[theirs.at[j]], heard[theirs.at[j + b - 1]]
        agree += share * (ours.letters(i, a) + theirs.letters(j, b))
        for n, span in enumerate(_parted(float(first["start"]), float(last["end"]), [ours.letters(i + n) for n in range(a)])):
            times[ours.at[i + n]] = span
    letters = ours.letters(0, len(ours)) + theirs.letters(0, len(theirs))
    return {"times": _in_order(times), "apart": round(min(1.0, max(0.0, 1 - agree / letters)), 4) if letters else 1.0, "other_words": other}


def _looser(score) -> float:
    """How much less alike a heard word may be when the transcript was not sure of it."""
    return LOOSER * max(0.0, UNSURE - max(0.0, score)) / UNSURE if isinstance(score, (int, float)) else 0.0


def _parted(start: float, end: float, letters: list[int]) -> list[tuple[float, float]]:
    """A span parted between the words in it, by their letters."""
    if len(letters) == 1:
        return [(start, end)]
    total, done, marks = sum(max(1, n) for n in letters), 0, [start]
    for n in letters[:-1]:
        done += max(1, n)
        marks.append(round(start + (end - start) * done / total, 3))
    return list(zip(marks, [*marks[1:], end]))


def _in_order(times: list) -> list:
    """No word begins before the one that comes before it, and none lasts into the next."""
    out, latest = list(times), 0.0
    last = None
    for n, span in enumerate(times):
        if span is None:
            continue
        start = max(latest, span[0])
        out[n] = (start, max(start, span[1]))
        if last is not None and out[last][1] > start:
            out[last] = (out[last][0], start)
        latest, last = start, n
    return out
