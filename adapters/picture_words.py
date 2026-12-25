"""The words of an ad and their translations: the file that holds them, which line of the picture belongs to which text, and
whether what a finished picture shows is what was agreed. Nothing here opens a file or a network."""
from __future__ import annotations

import difflib
import re
import unicodedata
from collections import Counter
from decimal import Decimal

import numpy as np

NAMES = {"en": "English", "es": "Spanish", "es-ES": "Spanish of Spain", "es-MX": "Mexican Spanish", "fr": "French", "de": "German", "it": "Italian", "pt": "Portuguese", "pt-BR": "Brazilian Portuguese", "pt-PT": "European Portuguese",
         "nl": "Dutch", "pl": "Polish", "cs": "Czech", "sk": "Slovak", "sl": "Slovenian", "hr": "Croatian", "bs": "Bosnian in Latin letters",
         "sr": "Serbian in Latin letters", "cnr": "Montenegrin in Latin letters", "ro": "Romanian", "hu": "Hungarian", "tr": "Turkish", "sv": "Swedish",
         "da": "Danish", "no": "Norwegian", "fi": "Finnish", "is": "Icelandic", "et": "Estonian", "lv": "Latvian", "lt": "Lithuanian", "sq": "Albanian",
         "ca": "Catalan", "gl": "Galician", "eu": "Basque", "id": "Indonesian", "ms": "Malay"}
MONEY = r"[$€£¥₺₹]|usd|eur|chf|zł|kč|kr|ft|lei|km|rsd"
SAME = str.maketrans({"−": "-", "–": "-", "—": "-", "‐": "-", "‑": "-", "’": "'", "‘": "'", "´": "'", "`": "'", "…": "...", "\u00a0": " ", "\u202f": " ", "\u2009": " ",
                      "“": None, "”": None, "„": None, "«": None, "»": None, '"': None, "¡": None, "¿": None, "‹": None, "›": None, "\u00ad": None,
                      "₺": None})   # the reader does not know this one
NEAR = 0.6                     # how much a read word has in common with an agreed one before it is taken for that word misread
BELONGS = 0.7                  # how much of a line of the picture has to stand in a text before the line is part of it
CERTAIN = 0.9                  # how sure the reader is before a word that nobody named counts


def plain(text: str) -> str:
    """A text without what two spellings of the same words differ in: capitals, the kind of dash and quotation marks, and spaces."""
    # A Turkish capital İ becomes an i and a dot of its own, which no reader sees.
    return " ".join(unicodedata.normalize("NFC", text).translate(SAME).casefold().replace("i\u0307", "i").split())


def packed(text: str) -> str:
    return plain(text).replace(" ", "")


def units(text: str) -> list[str]:
    """The words of a text as they are compared: a number together with its currency or its percent sign, and no stops at the ends."""
    told = plain(text)
    told = re.sub(r"(?<![\d.,])(\d{1,3})((?: \d{3})+)(?!\d)", lambda m: m[1] + m[2].replace(" ", ""), told)   # 1 249 is one number
    told = re.sub(rf"(?<=\d) (?=(?:%|{MONEY})(?![^\W\d_]))", "", told)
    told = re.sub(r"(?<![\w])([-+]?(?:[$€£¥₺₹])?) (?=\d)", r" \1", told)
    return [word for one in told.split() if (word := one.strip(".,;:!?()[]|*•·")) and any(c.isalnum() for c in word)]


def _hours(text: str) -> str:
    """Times of day as the hours that count to 24, and a full hour without its zeros: 2 p.m., 14 Uhr and 14:00 are one time.
    In "5-7 p.m." the sign counts for both."""
    half = r"([ap])\.? ?m\b\.?"

    def turned(hour: str, sign: str) -> int:
        return int(hour) % 12 + 12 * (sign == "p")
    told = re.sub(rf"\b(\d{{1,2}})((?::\d\d)?) ?(-|to|a|bis|à) ?(\d{{1,2}})((?::\d\d)?) ?{half}",
                  lambda m: f"{turned(m[1], m[6]) if int(m[1]) % 12 <= int(m[4]) % 12 else m[1]}{m[2]} {m[3]} {turned(m[4], m[6])}{m[5]}", text)
    told = re.sub(rf"\b(\d{{1,2}})((?::\d\d)?) ?{half}", lambda m: f"{turned(m[1], m[3])}{m[2]}", told)
    return re.sub(r"\b(\d{1,2}):00\b", r"\1", told)


KINDS = {"%": ("%", "percent", "per cent", "prozent", "por ciento", "pour cent", "per cento", "por cento", "posto", "procent", "procenta", "procentów", "százalék", "yüzde"),
         "$": ("us$", "$", "usd", "dollars", "dollar", "dólares", "dolares", "dólar", "dollari", "dolara"), "€": ("€", "eur", "euros", "euro", "eura", "evra"),
         "£": ("£", "gbp", "pounds", "pound", "pfund", "libras", "livres", "sterline", "funti"), "¥": ("¥", "jpy", "yen"), "₹": ("₹", "inr")}
_KIND = {word: kind for kind, words in KINDS.items() for word in words}
_WORDS = "|".join(sorted(map(re.escape, _KIND), key=len, reverse=True))


def _value(said: str) -> str:
    """A number by its value, however a country sets its signs: 1,299.50 and 1.299,50 are one, and 6.40 is not 640."""
    said = said.replace(" ", "").replace("'", "")
    signs = re.findall(r"[.,]", said)
    if signs:
        whole, last = re.split(r"[.,](?=[^.,]*$)", said)
        thousands = len(last) == 3 and not whole.lstrip("0") == "" and (len(set(signs)) == 1)
        said = re.sub(r"[.,]", "", said) if thousands else f"{re.sub(r'[.,]', '', whole)}.{last}"
    value = Decimal(said).normalize()
    return f"{value:f}"


def _amounts(text: str) -> list[tuple[str, str, str]]:
    """Each number of a text: its value with its minus or plus, its currency or percent, and how it stands there."""
    told, out = _hours(plain(text)), []
    for m in re.finditer(rf"(?P<sign>(?<![\w.,])[-+] ?)?(?:(?P<before>{_WORDS}) ?)?(?P<number>\d+(?:[.,']\d+| \d{{3}}(?!\d))*)(?: ?(?P<after>{_WORDS})(?![^\W\d_]))?", told):
        kind = _KIND.get(m["after"] or "") or _KIND.get(m["before"] or "") or ""
        out.append((("+" if (m["sign"] or "").strip() == "+" else "") + _value(m["number"]), kind, m[0].strip()))
    return out


def numbers(text: str) -> Counter:
    """The numbers of a text by value, with their currency or percent. The way in which a country writes them does not count."""
    return Counter(one[:2] for one in _amounts(text))


def written(text: str, some: Counter) -> list[str]:
    """These numbers of a text as they stand in it."""
    return [said for value, kind, said in _amounts(text) if some[value, kind]]


def rows(pieces: list[dict]) -> list[dict]:
    """The pieces of one look joined to the lines that a person sees: next to each other, equally high, on one level."""
    out: list[dict] = []
    for piece in sorted(pieces, key=lambda one: one["corners"][:, 0].min()):
        a, b, _, d = piece["corners"]
        high, middle = float(np.linalg.norm(d - a)), piece["corners"].mean(axis=0)
        for row in out:
            level, far = row["way"][0] * (middle - row["end"])[1] - row["way"][1] * (middle - row["end"])[0], float((piece["corners"][[0, 3]].mean(axis=0) - row["end"]) @ row["way"])
            if abs(level) < 0.4 * row["high"] and 0.62 < high / max(row["high"], 1) < 1.6 and -0.8 * high < far < 1.0 * max(high, row["high"]):
                row["pieces"].append(piece)
                row["end"] = piece["corners"][[1, 2]].mean(axis=0)
                break
        else:
            way = (b - a) / max(float(np.linalg.norm(b - a)), 1e-6)
            out.append({"pieces": [piece], "high": high, "way": way, "end": piece["corners"][[1, 2]].mean(axis=0)})
    made = [{"text": " ".join(one["text"] for one in row["pieces"]), "sure": min(one["sure"] for one in row["pieces"]), "high": row["high"],
             "wide": float(sum(np.linalg.norm(one["corners"][1] - one["corners"][0]) for one in row["pieces"])), "corners": [one["corners"] for one in row["pieces"]], "middle": np.mean([one["corners"].mean(axis=0) for one in row["pieces"]], axis=0)} for row in out]
    return sorted(made, key=lambda row: (row["middle"][1], row["middle"][0]))


def _in(line: str, text: str) -> float:
    """Which share of a line of the picture stands in a text, in its order."""
    if not line:
        return 0.0
    if line in text:
        return 1.0
    return sum(size for _, _, size in difflib.SequenceMatcher(None, line, text, autojunk=False).get_matching_blocks() if size > 1 or len(line) < 4) / len(line)


def _beside(one: dict, other: dict) -> bool:
    """Whether two lines stand as lines of one text do: equally high, close below each other or side by side."""
    high = max(one["high"], other["high"])
    a, b = (np.concatenate(row["corners"]) for row in (one, other))
    apart = [max(0.0, float(max(a[:, k].min(), b[:, k].min()) - min(a[:, k].max(), b[:, k].max()))) for k in (0, 1)]
    return 0.62 < one["high"] / max(other["high"], 1e-6) < 1.6 and apart[0] < 0.6 * high and apart[1] < 0.9 * high


def sorted_to(found: list[dict], texts: list[str], keep: list[str]) -> list[tuple[str, int] | None]:
    """For each line of the picture the text that it is part of: `("text", n)`, `("keep", n)`, or None for one that nobody named.
    The same words can stand in the ad and on the product. A line that fits both belongs to the text when another line of that
    text stands right beside it, and else to what is kept. A text takes only as many letters as it has, so a word that
    stands once more in the picture is one that nobody named."""
    entries = [("keep", n, packed(one)) for n, one in enumerate(keep)] + [("text", n, packed(one)) for n, one in enumerate(texts)]
    lines = [packed(row["text"]) for row in found]
    fits = [[_in(line, text) + 0.1 * min(1.0, len(line) / max(len(text), 1)) if line else 0.0 for _, _, text in entries] for line in lines]
    clear = {}   # the lines that fit one list only
    for n, scores in enumerate(fits):
        able = [k for k, score in enumerate(scores) if score >= BELONGS]
        if able and len({entries[k][0] for k in able}) == 1:
            clear[n] = max(able, key=lambda k: scores[k])
    used, out = [0] * len(entries), [None] * len(found)
    alone = [not any(m != n and clear.get(m) == clear.get(n) and "corners" in found[n] and _beside(found[n], found[m]) for m in clear) for n in range(len(found))]
    order = sorted(range(len(found)), key=lambda n: (n not in clear, alone[n], -max(fits[n], default=0) if n in clear else n))   # what stands together takes its letters first
    for n in order:
        ways = []
        for k, (kind, _, text) in enumerate(entries):
            if fits[n][k] < BELONGS or used[k] + len(lines[n]) > 1.15 * len(text) + 1:
                continue
            near = kind == "text" and "corners" in found[n] and any(clear.get(m) == k and _beside(found[n], found[m]) for m in clear if m != n)
            ways.append((fits[n][k] + (0.5 if near else 0.0) + (0.2 if kind == "keep" and n not in clear else 0.0), k))
        if ways:
            best = max(ways)[1]
            used[best] += len(lines[n])
            out[n] = entries[best][:2]
    return out


def _joined(rows_: list[dict]) -> list[str]:
    """The words of some lines in their order, with a word that a line break cut in two as one."""
    text = " ".join(row["text"] for row in rows_)
    return units(re.sub(r"(?<=[^\W\d_])[-‐] (?=[^\W\d_])", "", text))


def _look(found: list[dict], agreed: list[str], also: list[str]) -> tuple[list[tuple[list[str], list[str]]], list[tuple[str, float]]]:
    """One look at a finished picture: for each agreed text the words that lack in its place and the words that are too many
    there, and the lines that belong to no text, each with how sure the reader is."""
    belongs, stays = sorted_to(found, agreed, also), {word for text in also for word in units(text)}
    lines = []
    for n, text in enumerate(agreed):
        want, seen = units(text), _joined([row for row, one in zip(found, belongs, strict=True) if one == ("text", n)])
        if "".join(want) == "".join(seen):
            lines.append(([], []))
            continue
        gone, more = [], []
        for how, a, b, c, d in difflib.SequenceMatcher(None, want, seen, autojunk=False).get_opcodes():
            if how != "equal" and "".join(want[a:b]) != "".join(seen[c:d]):   # a space that the reader left out is no other word
                gone += want[a:b]
                more += [word for word in seen[c:d] if word not in stays]   # a kept word can stand in the same line, such as the 1 before a point of a list
        lines.append((gone, more))
    return lines, [(row["text"], row["sure"]) for row, one in zip(found, belongs, strict=True) if one is None]


def compared(texts: list[str], agreed: list[str], reads: list[list[dict]], also: list[str] = (), known: list[str] = ()) -> dict:
    """What the finished picture shows against what was agreed, each text at its own place, word by word and as often as it
    stands there. `differs` has each agreed word that no look found in its text, with what stands there instead. `left` are the
    words that should not be there: too many in a text, still in the first language, or in a line that nobody agreed to. The
    lines of `also` may be there and are not looked for, and those of `known` stood in the ad and were told before."""
    looks = [_look(found, agreed, list(also)) for found in reads]
    differs, left = [], []
    for n in range(len(agreed)):
        lacks = [Counter(lines[n][0]) for lines, _ in looks]
        extra = [Counter(lines[n][1]) for lines, _ in looks]
        gone, more = lacks[0], extra[0]
        for other in lacks[1:]:   # a word that one look has read in its place is right
            gone = gone & other
        for other in extra[1:]:
            more = more & other
        shown = list(more.elements()) or list(dict.fromkeys(word for one in extra for word in one))
        for word in gone.elements():
            near = max(shown, key=lambda one: difflib.SequenceMatcher(None, one, word, autojunk=False).ratio(), default=None)
            if near and difflib.SequenceMatcher(None, near, word, autojunk=False).ratio() >= NEAR:
                shown.remove(near)
                more -= Counter([near])
            else:
                near = None
            differs.append({"line": n + 1, "agreed": word, "read": near})
        left += [word for word in more.elements() if any(c.isalnum() for c in word)]
    calm = [packed(one) for one in (*also, *known)]
    strange = [{packed(text): text for text, sure in lines if sure >= CERTAIN and sum(c.isalnum() for c in text) > 2} for _, lines in looks]
    for line, text in (strange[0].items() if strange else ()):
        if all(line in one for one in strange[1:]) and not any(line in one or one in line for one in calm):
            left.append(text)
    first = Counter(word for text in texts for word in units(text) if len(word) > 3)
    new = {word for text in (*agreed, *also) for word in units(text)}
    old = [Counter(word for row in found for word in units(row["text"]) if word in first and word not in new) for found in reads]
    left += [word for word in (old[0] if old else ()) if all(word in one for one in old[1:]) and word not in left and not any(one["read"] == word for one in differs)]
    return {"differs": differs, "left": list(dict.fromkeys(left))}
