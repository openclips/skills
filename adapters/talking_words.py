"""The words of a talking head: what is said, what only looks like it, and whether it was said. The script goes to the voice as
the person wrote it. What nobody can say is refused or named, what a voice reads in its own way is named, and nothing is
tidied in silence. Nothing here opens a network, and nothing is paid."""
from __future__ import annotations

import difflib
import functools
import re
import unicodedata
from pathlib import Path

from adapters import caption_doubts, caption_words, given

HEAVIEST = 200_000             # the bytes of the largest text file that is read
# How somebody in the picture behaves, or what else is heard, in the languages of the voices: in brackets it is a direction and is not said.
_ACTS = "|".join(("(?:short |long |kurze |lange )?(?:pause|pausa)(?: (?:corta|larga|courte|longue|breve))?", "beat", "deep breath", "breathes?(?: in| out)?", "sfx.*",
                  "(?:smile|laugh|sigh|whisper|nod)(?: \\w+ly)?", "(?:upbeat |soft |calm )?(?:music|musik|música|musica|musique)(?: \\w+)?", "(?:cut|zoom) to .*",
                  "(?:\\w+ ){0,2}(?:smil(?:es|ing)|laugh(?:s|ing)|sighs|whisper(?:s|ing|ed)|gestur\\w+|nod(?:s|ding)|wav(?:es|ing)|point(?:s|ing)|look(?:s|ing)|lächel(?:t|nd)|lacht|"
                  "flüster(?:t|nd)|zeigt|nickt|winkt|blickt|sonr(?:íe|iendo|ie)|ríe|risas?|susurr(?:a|ando)|señala|sourit|sourire|rires?|chuchote|sorride|sorridendo|sorri|sorrindo|sussurra)"
                  "(?: \\w+){0,4}"))
_ACT = re.compile(rf"\(\s*(?:{_ACTS})\s*\)|(?<!\w)([*_/-])\s*(?:{_ACTS})\s*\1(?!\w)|-{{2,}}[^-\n]{{2,80}}-{{2,}}", re.I)
_BRACKETS = re.compile(r"\[[^\]\n]{1,200}\]|\{[^}\n]{1,200}\}|</?[^\W\d_][^>\n]{0,200}>|【[^】\n]{1,200}】|&(?:[a-z]{2,8}|#\d+);", re.I)
_CLOCKS = re.compile(r"^[ \t]*[\[(]?\d{1,2}:\d{2}(?:[.:,]\d{1,3})?\s*(?:-->|[-–—])\s*\d{1,2}:\d{2}(?:[.:,]\d{1,3})?[\])]?", re.M)
_LABEL = re.compile(r"^[ \t]*(?:[*_#]+[ \t]*)?((?:hook|cta|intro|outro|vo|v\.o\.|voice ?over|on screen|narrator|speaker|host|presenter|scene|szene|escena|scène|"
                    r"scena|cena|shot|sprecher(?:in)?|locutora?|erzähler(?:in)?|script|skript|guion)(?:[ \t]*\d+)?|[A-ZÄÖÜÁÉÍÓÚÑÇ][A-ZÄÖÜÁÉÍÓÚÑÇ0-9 ]{1,24})"
                    r"(?:[*_]+)?[ \t]*:(?=\s)", re.M | re.I)
_CAPITALS = re.compile(r"[A-ZÄÖÜÁÉÍÓÚÑÇ][A-ZÄÖÜÁÉÍÓÚÑÇ0-9 ]*")
_HIDDEN = re.compile(r"[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")   # a reader sees none of them. The joiners of an emoji are among them
_BREAKS = re.compile(r"\r\n|[\r\u2028\u2029\x0b\x0c\x85]")
_LEADING = re.compile(r"^[ \t]*(?:#{1,6}[ \t]+|[•‣▪●*][ \t]+|[->][ \t]+(?![\d.,]))", re.M)   # the sign of a heading, a list or a quotation. "- 5 degrees" can be cold
_MARKS = re.compile(r"\\(?=[*_`~#])|\*+|`+|~~|(?<!\w)_+|_+(?!\w)")
_TOP = r"com|net|org|io|ai|app|shop|store|info|eu|de|at|ch|es|mx|ar|fr|it|pt|br|uk|jp|kr|us"
# What a voice reads in a way of its own. A person hears of each before the price.
_ODD = [re.compile(one, re.I) for one in (
    r"\S+@\S+\.\w+", rf"(?:https?://|www\.)\S*[^\s.,;:!?)\"”]|\b[\w-]+(?:\.[\w-]+)*\.(?:{_TOP})\b(?:/\S*[^\s.,;:!?)\"”])?", r"(?<!\w)[@#]\w+",
    r"\+?\d[\d ()/-]{6,}\d",                                                  # a telephone number
    r"(?:[$€£¥]\s?\d(?:[\d.,]*\d)?|\d(?:[\d.,]*\d)?\s?[$€£¥])",             # a price
    r"\b\d{1,2}[:.h]\d{2}\b(?!\d)(?:\s?(?:am|pm|a\.m\.|p\.m\.|uhr|h)\b)?",    # a time, or a price without its sign
    r"\b\d{1,2}[./]\d{1,2}[./](?:\d{4}|\d{2})?(?!\d)|\b\d+/\d+\b|\b\d+\s?[–-]\s?\d+\b",
    r"\b\d+(?:[.,]\d+)+\b|(?<!\S)[.,]\d+\b|\b\d{5,}\b|\d[\d.,]*\s?[\u3300-\u33ff]", r"(?m)^[->−] ?[\d.,]*\d", r"(?<!\S)\.[A-Za-z]{2,}\b")]
_SHORT = [re.compile(one) for one in (
    r"\b(?:[A-Za-z]\.[ \u00a0]?){2,}", r"\b(?:Dr|St|Mr|Mrs|Ms|Nr|No|ca|bzw|usw|inkl|zzgl|Std|Str|Tel|etc|Sr|Sra|Av|approx|vs)\.(?=\s|$)", r"\b[A-ZÄÖÜ]{2,5}\b",
    r"\b[A-ZÄÖÜÁÉ][a-zäöüáé]{1,2}\.?\s?[–-]\s?[A-ZÄÖÜÁÉ][a-zäöüáé]{1,2}\b")]   # "Mon-Fri" lost its "to" in a test, and a name in capitals can be spelled letter by letter
_READ = re.compile(r"\d|[@#%&€$£¥]|www\.|\.(?:" + _TOP + r")\b", re.I)   # a voice says more words here than stand there: "Uhr", "Euro", "dot"
CLOSE = 0.72                   # how alike two spellings are that a recogniser gives to one sound


def script_of(named: str) -> str:
    """The words themselves, or what a text file holds. Only a name that ends like one is looked for."""
    if "\n" in named or not re.search(r"\.(?:txt|md|text|docx?|pdf|rtf|odt|pages)$", named.strip(), re.I) or len(named) > 1000:
        return named
    path = Path(named.strip()).expanduser()
    if not re.search(r"\.(?:txt|md|text)$", path.name, re.I):
        raise given.Unusable("the script is plain text, or a file that ends in .txt", "Copy the words out of the document, and give them as text or in a .txt file.",
                             field="script")
    if not path.is_file():
        raise given.Unusable("the file with the script exists", f"Give its path, or the words themselves. The command looked for {path.absolute()}.", field="script")
    try:
        if path.stat().st_size > HEAVIEST:
            raise given.Unusable("the file with the script is far too long for one film", "Give a file that holds only the words that are said.", field="script")
        return path.read_bytes().decode("utf-8-sig")
    except (OSError, UnicodeDecodeError):
        raise given.Unusable("the file with the script can be read as text", "Save it as plain text in UTF-8.", field="script") from None


def _named(found: list[str], most: int = 6) -> str:
    """Some pieces of a text, each once, for one sentence."""
    each = list(dict.fromkeys(" ".join(one.split()) for one in found))
    return ", ".join(f'"{one[:60]}"' for one in each[:most]) + (f" and {len(each) - most} more" if len(each) > most else "")


def _silent(c: str) -> bool:
    """Whether a sign is a picture and has no sound: an emoji, an arrow, a star. "㎡" and "㈱" hold letters, so they are said."""
    if any(held.isalnum() for held in unicodedata.normalize("NFKC", c)):
        return False
    return ord(c) >= 0x2190 and unicodedata.category(c) in ("So", "Sk", "Cn", "Co") or "\u2190" <= c <= "\u21ff" or "\ufe00" <= c <= "\ufe0f" or c == "\u20e3"


def _unmarked(text: str) -> tuple[str, list[str]]:
    """A text without the signs that only form it, and these signs. An address keeps its own, and so does "5 * 3"."""
    gone: list[str] = []

    def mark(m: re.Match) -> str:
        around = text[:m.start()].rstrip(" ")[-1:], text[m.end():].lstrip(" ")[:1]
        start = max(text.rfind(space, 0, m.start()) for space in " \n") + 1
        if (m.group(0) == "*" and all(c.isdigit() for c in around) and all(around)) or re.match(r"https?://|www\.", text[start:m.start() + 1]):
            return m.group(0)
        gone.append(m.group(0))
        return ""
    return _MARKS.sub(mark, text), gone


def plain(text: str, field: str = "script") -> tuple[str, list[str]]:
    """The script as the voice gets it, and the signs in it that nobody can say. No word is changed, added, joined or left out:
    what looks like a direction to the speaker stops the call, because only the person knows whether it is said."""
    text = _BREAKS.sub("\n", unicodedata.normalize("NFC", text))
    text = "".join(" " if unicodedata.category(c) == "Cc" and c != "\n" else c for c in text)
    acts = [m.group(0) for look in (_CLOCKS, _BRACKETS, _ACT) for m in look.finditer(text)]
    acts += [m.group(0).strip() for m in _LABEL.finditer(text) if re.sub(r"\s*\d+$", "", m.group(1)).casefold() in _WORDY]
    if acts:
        raise given.Unusable(f"a script holds only what is said aloud, and this one also has {_named(acts)}",
                             "Take it out when it is not said. When it is said, write it without the brackets or the colon.",
                             field=field)
    gone = [c for c in text if _silent(c) and not "\ufe00" <= c <= "\ufe0f"] + [m.group(0).strip() for m in _LEADING.finditer(text)]
    text, marks = _unmarked(_LEADING.sub("", _HIDDEN.sub("", text)))
    text = "".join("\ue000" if _silent(c) else c for c in text).replace("\u00a0", " ").replace("\u202f", " ")
    text = re.sub(r" *\ue000[ \ue000]*(?=[.,!?;:…)]+(?:\s|$))", "", text).replace("\ue000", " ")   # an emoji before a comma leaves no space there
    text = re.sub(r"\n{2,}", "\n\n", "\n".join(" ".join(line.split()) for line in text.split("\n"))).strip()
    if not any(c.isalnum() for c in text):
        raise given.Unusable("the script holds at least one word", "Give the words that the person says.", field=field)
    return text, list(dict.fromkeys(one for one in [*gone, *marks] if one))


_WORDY = frozenset("hook cta intro outro vo v.o. voiceover narrator speaker host presenter scene szene escena scène scena cena shot sprecher sprecherin locutor "
                   "locutora erzähler erzählerin script skript guion".split()) | {"voice over", "on screen"}


def labels(text: str) -> list[str]:
    """What stands before a colon at the start of a line and could be a label, such as "FAQ:", or the names of two people who talk."""
    capitals = [m.group(0).strip() for m in _LABEL.finditer(text) if _CAPITALS.fullmatch(m.group(1))]
    names = re.findall(r"^[^\W\d_][\w.-]*(?: [^\W\d_][\w.-]*)?:(?=\s)", text, re.M)
    return list(dict.fromkeys([*capitals, *(names if len(names) > 1 else [])]))


def spoken_as(text: str, said: str | None) -> tuple[str, list[tuple[str, str]], str]:
    """The script with the pieces that the person spelled by ear, such as "Quiroga=Kiroga; 9:30=half past nine", which these are,
    and the script without them. Only a piece that stands by itself is taken: "9" is not the 9 of 9:30, and "kora" not the one of
    kora-linen.com. All are looked for in the script as it was, the longest first, so none changes what another one put there."""
    pairs: list[tuple[str, str]] = []
    for one in re.split(r"[;\n]", said or ""):
        if not one.strip():
            continue
        left, sign, right = (part.strip() for part in one.partition("="))
        if not (left and sign and any(c.isalnum() for c in right)):
            raise given.Unusable("each part of --say is what stands in the script, an equals sign, and how it is said", 'Write it like "9:30=half past nine; Quiroga=Kee-ROH-gah", '
                                 "with a semicolon between two of them.", field="say")
        clean, silent = plain(right, "say")
        if silent:
            raise given.Unusable(f"how something is said holds only words, and this has {' '.join(silent[:6])}", "Write it in words, as it sounds.", field="say")
        pairs.append((unicodedata.normalize("NFC", " ".join(left.split())), clean))
    whole = [(m.start(), m.end()) for look in _ODD[:2] for m in look.finditer(text)]   # addresses
    taken: list[tuple[int, int, str]] = []
    for left, right in sorted(pairs, key=lambda pair: -len(pair[0])):
        found = 0
        for m in re.finditer(r"\s+".join(map(re.escape, left.split())), text):
            a, b = m.span()
            if not _alone(text, a, b) or any(x <= a and b <= y and (a, b) != (x, y) for x, y in whole):
                continue
            found += 1
            if not any(a < y and x < b for x, y, _ in taken):
                taken.append((a, b, right))
        if not found:
            raise given.Unusable(f'"{left}" stands in the script by itself', "Write it as the script has it, with the same capitals. To change a part of a time, a price or an address, give "
                                 "the whole of it.", field="say")
    out, rest, at = "", "", 0
    for a, b, right in sorted(taken):
        before, after = text[at:a], text[b:b + 1]
        out += before + (" " if before[-1:].isalnum() else "") + right + (" " if after.isalnum() else "")
        rest += before + " \0 "
        at = b
    return out + text[at:], pairs, rest + text[at:]


def _alone(text: str, a: int, b: int) -> bool:
    """Whether a piece of a text stands by itself: no letter goes on into it, and no number, but "kg" may stand right after one."""
    first, last, before, after = text[a], text[b - 1], text[:a], text[b:]
    if first.isdigit() and re.search(r"\d ?[.,:/'’–-]? ?$", before) or last.isdigit() and re.match(r"(?:[.,:/'’]| ?[–-] ?)?\d", after):
        return False
    if first.isdigit() and re.search(r"[^\W\d_]$", before) or last.isdigit() and re.match(r"(?:st|nd|rd|th|er|e|a|o)\b", after):
        return False
    return not (first.isalpha() and re.search(r"[^\W\d_]$", before) or last.isalpha() and re.match(r"\w", after))


def odd(text: str) -> list[str]:
    """The pieces that a voice reads in a way of its own, in their order: numbers with signs, times, addresses, abbreviations."""
    left, found = text, []
    for look in (*_ODD, *_SHORT):
        for m in look.finditer(left):
            found.append((m.start(), m.group(0).strip().rstrip(",;:")))
        left = look.sub(lambda m: "\0" * len(m.group(0)), left)   # one piece is named once, by the first that knows it
    return list(dict.fromkeys(piece for _, piece in sorted(found) if piece))


def addresses(pieces: list[str]) -> int:
    """How many of the odd pieces are said sign by sign: a web or mail address, and a telephone number."""
    return sum(any(look.fullmatch(piece) for look in _ODD[:4] if look is not _ODD[2]) for piece in pieces)


def count(text: str) -> int:
    """How many words somebody says here: a dash or an "&" that stands alone is none."""
    return sum(any(c.isalnum() for c in word) for word in text.split())


_LETTERS = {"ja": r"[\u3040-\u30ff\u4e00-\u9fff]", "ko": r"[\uac00-\ud7af]", "hi": r"[\u0900-\u097f]"}


def written_for(text: str, language: str) -> bool:
    """Whether a script stands in the letters of its language. A brand in Latin letters is no fault in a Japanese one."""
    letters = [c for c in text if c.isalpha()]
    own = _LETTERS.get(language[:2])
    return sum(bool(re.match(own or r"[A-Za-z\u00c0-\u024f]", c)) for c in letters) >= (0.2 if own else 0.5) * len(letters)


_ACCENTS = {"en": "éèêëïçñ", "es": "áéíóúüñ", "fr": "àâæçéèêëîïôœùûüÿ", "de": "äöüßé", "it": "àèéìíîòóùúª", "pt": "áâãàçéêíóôõúüª"}
# Small words that a language also has, though they lean on nothing in it, such as the "do" that Polish has too.
_ALSO = {"en": "do so go no not i a we he me to", "de": "ja na da so nun zu was", "es": "da si te ti se no ya", "it": "da si ti da me va", "pt": "da na no se te", "fr": "on y a te se"}


def strange(text: str, language: str) -> list[str]:
    """The words with letters that the language does not have, such as a name from elsewhere."""
    if language[:2] in _LETTERS:
        return []
    own = set("abcdefghijklmnopqrstuvwxyz" + _ACCENTS[language[:2]])
    words = [re.sub(r"^\W+|\W+$", "", word) for word in text.split()]
    return list(dict.fromkeys(word for word in words if any(c.isalpha() and not set(unicodedata.normalize("NFKC", c.lower())) <= own for c in word)))


def language_of(text: str, language: str) -> tuple[str, bool] | None:
    """Another language that the small words of a script speak for, and whether that is certain. A short text says little: "We do.
    We do." has two small words of Polish. So only different words count that the named language does not have, and what is
    certain has at least four of them, and twice as many as there are of its own."""
    if language[:2] in _LETTERS:
        return None
    words = {re.sub(r"^\W+|\W+$", "", word).casefold() for word in text.split()}
    leaning = {code: set(caption_words.LEANS.get(code, "").split()) for code in ("en", "es", "pt", "fr", "it", "de", "nl", "pl", "sr")}
    own = leaning[language[:2]] | set(_ALSO[language[:2]].split())
    other, count_ = max(((code, len((words & small) - own)) for code, small in leaning.items() if code != language[:2]), key=lambda one: one[1])
    mine = len(words & own)
    return (other, count_ >= 4 and count_ >= 2 * mine) if count_ >= 2 and count_ > mine else None


# --- whether it was said -----------------------------------------------------------------------------

# What a contraction holds, so that a "not" that was lost inside one is found.
_HELD = {"can't": "can not", "cannot": "can not", "won't": "will not", "shan't": "shall not", "let's": "let us", "okay": "ok"} | \
    {f"{one}'s": f"{one} is" for one in "it that he she what there here who where how".split()}
_JOINED = (("n't", " not"), ("'re", " are"), ("'m", " am"), ("'ll", " will"), ("'ve", " have"), ("'d", " would"))
# A word that turns a sentence into its opposite is never "nearly right".
_NOT = frozenset("no not never none nothing without nor kein keine keinen keinem keiner keines nicht nie niemals ohne nichts nunca sin ni nada jamás tampoco "
                 "ne pas jamais sans rien aucun aucune non mai senza niente nessuno nessuna não sem nem nenhum नहीं मत ना 안 못".split())
# What a voice says for a sign. Such a word is no word that was added, where the sign stands beside it.
_SAID_FOR = {"€": "euro euros eur cent cents centimes céntimos centesimi", "$": "dollar dollars cent cents dólares dólar", "£": "pound pounds pence penny",
             "%": "percent prozent per cent por ciento cento pour pourcent porciento percento porcento", "&": "and und y e et i", "@": "at arroba chiocciola arobase",
             "#": "hashtag hash number", "+": "plus más più mais", "°": "grad degree degrees grados degrés gradi graus celsius", "=": "equals gleich igual",
             "clock": "uhr oclock am pm a.m. p.m. horas heures heure ore h", "web": "dot punkt punto ponto point slash bindestrich dash hyphen minus guion tiret "
             "trattino hifen barra", "span": "to bis a hasta à al até through", "date": "del de of du the den am"}
_UNITS = frozenset(word for sign in ("€", "$", "£", "%", "°", "clock") for word in _SAID_FOR[sign].split())   # what stands after a number and can be a sign in a transcript
_CLOCK_, _SPAN, _DATE = re.compile(r"\d[:.h]\d"), re.compile(r"\w\s?[–-]\s?\w|^[–-]$"), re.compile(r"\d[/.]\d")
_WEB = re.compile(rf"\S+@\S+\.\w+|https?://\S+|www\.\S+|[\w-]+(?:\.[\w-]+)*\.(?:{_TOP})(?:/\S*)?[.,;:!?)\"”]*$|[@#]\w+", re.I)
_ABBREVIATED = re.compile(r"(?:[^\W\d_]\.)+[^\W\d_]?\.?|(?:Dr|St|Mr|Mrs|Ms|Nr|No|ca|bzw|usw|inkl|zzgl|Std|Str|Tel|etc|Sr|Sra|Av|approx|vs)\.")
_MORE_COUNTS = "half halb halber halbe medio media demi mezzo meio hundred thousand million hundert tausend million ciento cientos doscientos trescientos quinientos mil cent cents mille cento duecento mila milhão".split()


def _bare(text: str) -> str:
    """A word without case and signs. Its accents stay, because "schon" is not "schön"."""
    text = unicodedata.normalize("NFC", text).casefold().replace("ß", "ss")
    return "".join(c for c in text if unicodedata.category(c)[0] in "LMN")


def _number(text: str) -> str:
    """A number in one spelling: 1.299 and 1,299 are the same, and 1.50 is not 150."""
    text = text.strip(".,:'’\u00a0")
    if re.fullmatch(r"\d{1,3}(?:[.,'’\u00a0]\d{3})+(?:[.,]\d{1,2})?", text):
        whole, cents = (text[:-len(end.group(0))], end.group(1)) if (end := re.search(r"[.,](\d{1,2})$", text)) else (text, "")
        text = re.sub(r"\D", "", whole) + (f".{cents}" if cents else "")
    first, *rest = re.split(r"[.,:'’\u00a0]", text)
    first = first.lstrip("0") or "0"
    rest = [part for part in rest if part]
    if len(rest) == 1:
        rest = [rest[0].rstrip("0")] if rest[0].rstrip("0") else []
    return ".".join([first, *rest])


def _pieces(words: list[str], code: str) -> list[dict]:
    """A text in the pieces that are compared: `is` in one spelling, the word `of` which it is a part, and its `kind`: a `number`,
    a `read` one that nobody says as it is written, such as an address or an abbreviation, or a plain `word`."""
    out = []
    for n, word in enumerate(words):
        if _WEB.fullmatch(word.strip("(\"“„")):
            out.append({"is": _bare(word), "of": n, "kind": "read"})
            continue
        opened = word.replace("’", "'")
        if code == "en":
            bare = opened.casefold().strip(".,;:!?\"“”()")
            opened = _HELD.get(bare) or next((bare[:-len(end)] + more for end, more in _JOINED if bare.endswith(end) and len(bare) > len(end)), opened)
        short = bool(_ABBREVIATED.fullmatch(word))
        for part in re.split(r"[\s/–—‑-]+", opened):
            if not any(c.isdigit() for c in part):
                if bare := _bare(part):
                    digits = _count(bare, code)
                    out.append({"is": digits or bare, "of": n, "kind": "read" if short else "word", "said": bare, "cut": part.endswith(".") and len(bare) <= 4})
                continue
            for bit in re.findall(r"\d(?:[\d.,:'’\u00a0]*\d)?|[^\W\d_]+", part):
                number = bit[0].isdigit()
                out.append({"is": _number(bit) if number else _bare(bit), "of": n, "kind": "number" if number else "read", **({"digits": re.sub(r"\D", "", bit)} if number else {})})
    for before, piece in zip(out, out[1:]):
        if before["kind"] == "number" and piece["is"] in _UNITS:
            piece["unit"] = True
    return out


def _count(bare: str, code: str) -> str | None:
    """A number word in digits, where it is a short one."""
    plain_ = caption_words.fold(bare)
    return caption_words.numbers(code).get(plain_) or _spelled(code).get(plain_)


def _counts(piece: dict, code: str) -> bool:
    """Whether a piece is a number word, also inside a long one such as "zweitausendneun" or "trentotto"."""
    if piece["kind"] == "number":
        return True
    known = {*caption_words.numbers(code), *_spelled(code), *map(caption_words.fold, _MORE_COUNTS)}
    plain_ = caption_words.fold(piece.get("said") or piece["is"])
    return plain_ in known or any(len(one) >= 4 and one in plain_ for one in known) or plain_ in ("and", "y", "e", "et", "und")


@functools.lru_cache(maxsize=8)
def _spelled(code: str) -> dict[str, str]:
    return {caption_words.fold(caption_doubts.spelled(n, code)): str(n) for n in range(100)} if code in caption_doubts._TENS else {}


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}"


def _alike(one: str, two: str) -> float:
    return difflib.SequenceMatcher(None, one, two, autojunk=False).ratio()


def _judged(ours: list[dict], theirs: list[dict], code: str) -> tuple[str, float] | None:
    """What some pieces of the script are to some of the transcript: the same, near it, or something else, and what that costs."""
    one, two = "".join(p["is"] for p in ours), "".join(p["is"] for p in theirs)
    single = len(ours) == len(theirs) == 1
    if one == two:
        return "same", 0.0
    numbers = [all(p["kind"] == "number" for p in side) for side in (ours, theirs)]
    if all(numbers):
        parted = not single and "".join(p["digits"] for p in ours).lstrip("0") == "".join(p["digits"] for p in theirs).lstrip("0")
        return ("same", 0.0) if parted else ("other", 1.0) if single else None
    if any(numbers) and all(_counts(p, code) for p in (*ours, *theirs)):
        return "near", 0.5 + 0.01 * (len(ours) + len(theirs))   # "one hundred and twenty" for 120: nobody here can count that
    if any(numbers):
        return ("other", 1.0) if single else None
    if any(p["is"] in _NOT for p in (*ours, *theirs)):
        return ("other", 1.0) if single else None
    if caption_words.fold(one) == caption_words.fold(two) and caption_words.fold(one):
        return "near", 0.3   # only an accent is another one
    if len(ours) == 1 and ours[0]["kind"] == "read":
        if _alike(one, two) >= 0.6 or (single and two[:1] == one[:1] and len(two) > len(one)):   # "Dr." and "Doctor"
            return "near", 0.5
    elif single and ours[0].get("cut") and caption_words.fold(two).startswith(caption_words.fold(one)):   # "Tel." and "ej."
        return "near", 0.5
    elif len(ours) <= 3 and len(theirs) <= 3 and min(len(one), len(two)) >= (5 if single else 6) and _alike(one, two) >= (CLOSE if single else 0.85):
        return "near", 0.4 if single else 0.5
    return ("other", 1.0) if single else None


def _aligned(ours: list[dict], theirs: list[dict], code: str, free: set[str], shown: set[str]) -> list[tuple[str, list[dict], list[dict]]]:
    """How a part of the script that did not come back word for word lies over what stands there in the transcript, at the least cost."""
    if len(ours) * len(theirs) > 2500:
        return [("other", ours, theirs)]
    # "1499 Euro 50" is 1499.50: what a voice puts between two halves of a number does not part them
    theirs = [p for n, p in enumerate(theirs) if not (p["is"] in free and 0 < n < len(theirs) - 1 and theirs[n - 1]["kind"] == theirs[n + 1]["kind"] == "number")]
    best: dict[tuple[int, int], tuple[float, tuple | None]] = {(0, 0): (0.0, None)}
    for i in range(len(ours) + 1):
        for j in range(len(theirs) + 1):
            if (i, j) not in best:
                continue
            cost = best[i, j][0]
            ways = []
            if i < len(ours):   # the "Uhr" of "8:30 Uhr" is in "8:30", and the one of "18 Uhr" is not in "18"
                ways.append(("missing", 1, 0, 0.7) if not ours[i].get("unit") else ("same", 1, 0, 0.05) if ours[i]["is"] in shown else ("near", 1, 0, 0.4))
            if j < len(theirs):
                ways.append(("free", 0, 1, 0.05) if theirs[j]["is"] in free else ("added", 0, 1, 0.7))
            run = next((n for n, piece in enumerate(theirs[j:j + 15]) if piece["kind"] != "number"), len(theirs[j:j + 15]))   # a telephone number, digit by digit
            for p in range(1, 7):
                for q in range(1, max(7, run + 1)):
                    if i + p <= len(ours) and j + q <= len(theirs) and min(p, q) <= 3 and (got := _judged(ours[i:i + p], theirs[j:j + q], code)):
                        ways.append((got[0], p, q, got[1]))
            for what, p, q, more in ways:
                if (i + p, j + q) not in best or cost + more < best[i + p, j + q][0] - 1e-9:
                    best[i + p, j + q] = cost + more, (i, j, what)
    out, at = [], (len(ours), len(theirs))
    while (step := best[at][1]) is not None:
        out.append((step[2], ours[step[0]:at[0]], theirs[step[1]:at[1]]))
        at = step[:2]
    return out[::-1]


def _free(words: list[str]) -> set[str]:
    """What a voice may say beside these words, because a sign among them stands for it."""
    text = " ".join(words)
    keys = [key for key in "€$£%&@#+°=" if key in text]
    keys += [key for key, look in (("clock", _CLOCK_), ("date", _DATE)) if look.search(text)]
    keys += ["web"] if any(_WEB.fullmatch(word) for word in words) else []
    keys += ["span"] if any(_SPAN.search(word) and not _WEB.fullmatch(word) for word in words) else []
    return {_bare(word) for key in keys for word in _SAID_FOR[key].split()}


def heard(script: str, words: list[dict], language: str, by_ear: list[tuple[str, str]] = ()) -> dict:
    """What a transcript says of a script: how many of its `words` came back, and what did not, each with its second. `missing`
    was not heard at all, `other` was heard as something else, `added` stands only in the transcript, and `close` came back in
    another spelling, so that a machine cannot tell whether it was said right. What was spelled by ear (`by_ear`) may come back
    as it is written. `lost` and `near` count the words of the script behind these."""
    if language.startswith("ja"):
        return _signs_heard(script, words)
    code = language[:2]
    written, told_ = script.split(), [str(one["word"]) for one in words]
    ours, theirs = _pieces(written, code), _pieces(told_, code)
    for eye, ear in by_ear:
        theirs = _as_by_ear(theirs, _pieces(eye.split(), code), _pieces(ear.split(), code))
    out: dict = {"words": len({p["of"] for p in ours}), "missing": [], "other": [], "added": [], "close": []}
    lost, near = set(), set()
    spots: list[tuple[str, list[dict], list[dict], float]] = []

    def second(j: int) -> float:
        return float(words[theirs[min(j, len(theirs) - 1)]["of"]]["start"]) if theirs else 0.0
    for what, a1, a2, b1, b2 in difflib.SequenceMatcher(None, [p["is"] for p in ours], [p["is"] for p in theirs], autojunk=False).get_opcodes():
        if what == "equal":
            spots.append(("same", [], [], 0.0))
            continue
        around = written[ours[a1 - 1]["of"] if a1 else 0: (ours[a2]["of"] if a2 < len(ours) else len(written)) + 1]
        there = told_[theirs[b1 - 1]["of"] if b1 else 0: (theirs[b2]["of"] if b2 < len(theirs) else len(told_)) + 1]
        j = b1
        for kind, mine, other in _aligned(ours[a1:a2], theirs[b1:b2], code, _free(around), _free(there) - {"am", "pm"}):
            wrong = kind in ("missing", "other", "added")
            if wrong and spots and spots[-1][0] == "wrong":
                spots[-1] = "wrong", spots[-1][1] + mine, spots[-1][2] + other, spots[-1][3]
            elif kind not in ("free",):
                if kind == "near" and not other:   # a unit without its sign: "18 Uhr", heard as "18"
                    before = next(n for n, p in enumerate(ours) if p is mine[0]) - 1
                    mine, other, near = [ours[before], *mine], [theirs[j - 1]] if j else [], near | {mine[0]["of"]}
                    spots.append(("beside", mine, other, second(max(0, j - 1))))
                else:
                    spots.append(("wrong" if wrong else kind, mine, other, second(j)))
            j += len(other)   # near enough for a second in the film
    for kind, mine, other, at in spots:
        if kind == "same":
            continue
        spot = {"script": " ".join(written[n] for n in sorted({p["of"] for p in mine})), "heard": " ".join(told_[n] for n in sorted({p["of"] for p in other})), "at": clock(at)}
        out["close" if kind in ("near", "beside") else "added" if not mine else "missing" if not other else "other"].append(spot)
        if kind != "beside":
            (near if kind == "near" else lost).update(p["of"] for p in mine)
    return {**out, "lost": len(lost), "near": len(near - lost)}


def _as_by_ear(theirs: list[dict], eye: list[dict], ear: list[dict]) -> list[dict]:
    """The transcript with each piece that is spelled as in the script turned into what the voice was given for it."""
    out, n, look = [], 0, [p["is"] for p in eye]
    while n < len(theirs):
        if look and [p["is"] for p in theirs[n:n + len(look)]] == look:
            out += [{**p, "of": theirs[n]["of"]} for p in ear]
            n += len(look)
        else:
            out.append(theirs[n])
            n += 1
    return out


def _signs_heard(script: str, words: list[dict]) -> dict:
    """The same for a script without spaces, sign by sign."""
    ours, starts = [], {0}   # and where a sentence starts
    for c in unicodedata.normalize("NFKC", script):
        if unicodedata.category(c)[0] in "LMN":
            ours.append(c)
        elif c in "。!?\n":
            starts.add(len(ours))
    theirs = [(c, float(one["start"])) for one in words for c in unicodedata.normalize("NFKC", str(one["word"])) if unicodedata.category(c)[0] in "LMN"]
    out: dict = {"words": len(ours), "missing": [], "other": [], "added": [], "close": [], "near": 0}
    lost = 0
    for what, a1, a2, b1, b2 in difflib.SequenceMatcher(None, ours, [c for c, _ in theirs], autojunk=False).get_opcodes():
        if what != "equal":
            if what == "delete":   # the same gap can lie some signs further on, and there it can be a whole sentence
                on = next((n for n in range(a2 - a1) if a1 + n in starts and ours[a1:a1 + n] == ours[a2:a2 + n]), 0)
                a1, a2 = a1 + on, a2 + on
            spot = {"script": "".join(ours[a1:a2]), "heard": "".join(c for c, _ in theirs[b1:b2]), "at": clock(theirs[min(b1, len(theirs) - 1)][1] if theirs else 0.0)}
            out["added" if what == "insert" else "missing" if what == "delete" or a2 - a1 > 3 * (b2 - b1) else "other"].append(spot)
            lost += a2 - a1
    return {**out, "lost": lost}


def told(found: dict, signs: bool = False) -> tuple[str, list[str]]:
    """What `heard` found, as one sentence of the answer and the warnings that belong to it. It says "all" only when each word
    came back, and nothing with it."""
    total, lost, near = found["words"], found["lost"], found["near"]
    unit, of = ("sign" if signs else "word") + ("" if total == 1 else "s"), "of the script came back"
    if lost:
        said = f"{total - lost - near} of the {total} {unit} {of} in a transcript of the voice{f', and {near} more in another spelling' if near else ''}."
    elif near:
        said = f"{total - near} of the {total} {unit} {of} word for word in a transcript of the voice, and the other {near if near > 1 else 'one'} in another spelling."
    elif found["added"]:
        said = f"The {total} {unit} {of} in a transcript of the voice, with more between them than the script has."
    else:
        said = f"All {total} {unit} {of} in a transcript of the voice, in their order." if total > 1 else f"The one {unit} {of} in a transcript of the voice."
    unit = "signs" if signs else "words"

    def quoted(text: str) -> str:
        return f'"{text[:80]}"' if len(text) <= 80 else f'"{text[:77]}..."'

    def spots(list_: list[dict], how) -> str:
        return ", ".join(how(one) for one in list_[:6]) + (f" and {len(list_) - 6} more" if len(list_) > 6 else "")
    warnings = []
    if found["missing"]:
        warnings.append(f"The transcript lacks {spots(found['missing'], lambda s: quoted(s['script']) + ' near ' + s['at'])}. Listen there before you publish.")
    if found["other"]:
        warnings.append(f"The transcript has something else at {spots(found['other'], lambda s: s['at'] + ' (' + quoted(s['heard']) + ' for ' + quoted(s['script']) + ')')}. "
                        + ("The same word can be written with other signs, so let somebody who reads the language look at them." if signs
                           else "Listen there: it can be the voice, or the transcript."))
    if found["added"]:
        warnings.append(f"The transcript has {unit} that the script does not have: {spots(found['added'], lambda s: quoted(s['heard']) + ' at ' + s['at'])}. Listen there.")
    if found["close"]:
        warnings.append(f"The transcript spells these in another way, so listen to how they are said: "
                        f"{spots(found['close'], lambda s: quoted(s['script']) + ' at ' + s['at'] + ', heard as ' + quoted(s['heard']))}.")
    return said, warnings
