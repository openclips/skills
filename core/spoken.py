"""Words as they are said: one spelling for a word in any script, and the words that numbers and money are said with."""
from __future__ import annotations

import re
import unicodedata

_HAS_DIGIT_RE = re.compile(r"\d")

_FOLD_MAP = {
    "đ": "dj", "ß": "ss", "ø": "o", "ł": "l",
    "ђ": "dj", "љ": "lj", "њ": "nj", "џ": "dz",
    **dict(zip("абвгдежзијклмнопрстћуфхцчш", "abvgdezzijklmnoprstcufhccs")),
}

NUMBER_WORDS = frozenset({
    "zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    "hundred", "thousand", "million", "billion", "point", "dot", "and",
    "dollar", "dollars", "euro", "euros", "pound", "pounds", "percent", "per", "cent",
    "milligram", "milligrams", "gram", "grams", "kilogram", "kilograms", "milliliter", "milliliters",
    "liter", "liters", "second", "seconds", "minute", "minutes", "hour", "hours",
    "nula", "jedan", "jedna", "jedno", "dva", "dve", "dvije", "tri", "cetiri", "pet", "sest", "sedam", "osam", "devet",
    "deset", "jedanaest", "dvanaest", "trinaest", "cetrnaest", "petnaest", "sesnaest", "sedamnaest", "osamnaest", "devetnaest",
    "dvadeset", "trideset", "cetrdeset", "pedeset", "sezdeset", "sedamdeset", "osamdeset", "devedeset",
    "sto", "stotina", "stotine", "dvesta", "dvjesta", "dvijesta", "trista", "cetiristo", "petsto", "seststo",
    "sedamsto", "osamsto", "devetsto", "hiljada", "hiljade", "hiljadu", "tisuca", "tisuce", "tisucu",
    "milion", "miliona", "milijun", "milijuna", "milijarda", "milijarde", "zarez", "tacka", "tocka", "posto", "odsto",
    "evro", "evra", "evri", "euro", "eura", "dolar", "dolara", "dinar", "dinara", "miligrama", "grama", "kilograma",
    "sekundi", "minuta", "sati", "posto",
})

MONEY_WORDS = frozenset({
    "dollar", "dollars", "euro", "euros", "evro", "evra", "eura", "pound", "pounds", "percent", "posto", "odsto",
})


def fold_word(text: str) -> str:
    """Fold text to lowercase ASCII alphanumeric string across Latin diacritics and Cyrillic."""
    cleaned = re.sub(r"[^\w]", "", str(text or ""), flags=re.UNICODE).casefold()
    mapped = "".join(_FOLD_MAP.get(ch, ch) for ch in cleaned)
    return "".join(c for c in unicodedata.normalize("NFD", mapped) if unicodedata.category(c) != "Mn")


def is_number_word(raw_word: str) -> bool:
    folded = fold_word(raw_word)
    if not folded:
        return False
    return bool(_HAS_DIGIT_RE.search(folded)) or folded in NUMBER_WORDS
