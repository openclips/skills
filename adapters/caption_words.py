"""The words of a transcript as captions: names spelled as the person gave them, phrases that end where the speaker
breathes, and lines that end where the eye may leave them. Nothing here draws, and nothing here opens a file."""
from __future__ import annotations

import functools
import re
import unicodedata
from typing import Callable

from adapters import caption_grammar, given

# The full stop of "St. Oren", "Mr. Fox" and "la Sra. Vega" ends no sentence.
_CUT = "".join(rf"(?<!\b{one})" for one in "St Dr Mt Mr Ms Mrs Prof Sr Sra Dra Hr Fr vs".split())
SENTENCE, CLAUSE = re.compile(rf"(?:{_CUT}\.|[!?…。])[.!?…。]*[\"'”’»)]*$"), re.compile(r"[,;:–—]+[\"'”’»)]*$")
NO_SPEECH = re.compile(r"^[\[(♪*].*[\])♪*]$|^[^\w&+]*$")   # "[Music]", "(laughs)", "♪", a dash that stands alone
BEFORE, AFTER = re.compile(r"[$€£¥#]"), re.compile(r"[%°€$£]|[.,:]\d+|[.,!?…:;»”’)\]]+")   # pieces that belong to the next word, and to the one before
UNITS = frozenset("% € $ £ percent dollars dollar euros euro pounds cents km kg g mg ml l cm mm m gb tb mb hours minutes seconds days weeks months years "
                  "centimos centavos cent evra eura dinara posto odsto godina dana minuta sekundi sati uhr prozent stunden minuten sekunden por horas minutos segundos euros".split())
# What a recogniser writes when nobody speaks: it names the music, or a line that it saw under many films.
MUSIC = frozenset({"music", "musica", "musik", "musique", "muzyka", "muzika", "glazba", "музыка", "музика", "applause", "you", "thankyou", "thanksforwatching",
                   "thankyouforwatching", "музыкальнаязаставка", "продолжениеследует", "субтитрысделалdimatorzok", "titlovi", "napisy"})
# Words that lean on the next one, by language. A line or a caption that ends on one reads as a stumble.
LEANS = {
    "en": "a an the of to in on at by for with from into and or but as is are was were be if so no not my our your their his her its this that than "
          "when who i we you he she they it's i'm don't can will just before after because until while about over under without",
    "es": "a al ante con contra de del desde el en entre es la las le les lo los me mi mis muy no o para pero por que se si sin son su sus te tu un una "
          "unas unos y",
    "pt": "a ao aos as com da das de do dos e em é mais mas me meu minha na nas no nos não o os ou para pela pelo por que se sem seu sua te tu um uma",
    "fr": "à au aux avec ce ces cette dans de des du elle en est et il je la le les leur ma mais me mes mon ne nous on ou par pas pour qu que qui sa sans "
          "se ses son sur ta te tu un une vous",
    "it": "a ad al alla che chi ci con da dal dalla de dei del della di e è gli i il in io la le lo ma mi nel nella non o per più se si su sul ti tu un una uno",
    "de": "ab als am an auf aus bei bis das dem den der des die dein deine du ein eine einem einen einer er es für hat ich ihr im in ist kein keine mein "
          "meine mit nach nicht noch oder schon sein sich sie so um und uns vom von vor wenn wie wir zu zum zur",
    "nl": "aan als bij dat de die dit door een en er haar het hun ik in is je maar met mijn naar niet of om op te tot uit van voor was we zijn",
    "pl": "a albo ale bez co dla do i ich jak jest już ma na nad nie o od po pod przez przy się są ta te to u w we z za ze że",
    "sr": "a ali bez će da do dok i ili iz ja je jer još k ka kad kao koja koje koji ku li mi na nad ne ni o od po pod pre prije pri s sa se si su što ta te "
          "ti to u uz već za",
    "ru": "а без в во для до за и из или к как ко на над не ни но о об от по под при про с со то у что это я мы ты вы он она они",
}
# The ones that lean most: an article or a word like "my" never stands at the end of a line when another break is there.
CLINGS = frozenset("a an the my our your his its their un una uno el la las los lo o os as um uma le les l' des du der die das den dem ein eine einen "
                   "einem de het een il gli i".split())
# Words that open a new thought. A break stands best in front of one of these.
OPENS = frozenset("and or but before after because until while about over under without with for from into when who if so than to in on at by of as i we "
                  "he she they y o pero para por que con sin de en e mas com sem em et ou mais pour avec sans dans qui che ma per und oder aber mit für "
                  "wenn weil von bei nach vor zu auf en maar met voor van i a ali da koji koja koje sa za od do na u iz jer kad и а но или что с в на для "
                  "из до от к когда".split())
# And these never end a caption or a line: what they join comes after them.
JOINS = frozenset("and or but y o pero e u und oder aber et ou mais que and that because if dass weil wenn ob che ma se i ali jer da ako и а но или что если".split())
POINTS = CLINGS | frozenset("this that these those his her its our este esta estos estas ese esa aquel ce cet cette ces questo questa diese dieser dieses "
                            "mein meine kein keine ovaj ova ovo taj ta to moj moja".split())
LEANS |= {code: LEANS["sr"] for code in ("hr", "bs", "sl", "mk")}
_CYRILLIC = dict(zip("абвгдђежзијклљмнњопрстћуфхцчџш", "a b v g d đ e ž z i j k l lj m n nj o p r s t ć u f h c č dž š".split()))
# Words that belong together and open what follows them: no break inside one, and none right after it.
TOGETHER = {
    "en": "and still|and yet|and then|but then|but still|even so|even if|even though|so that|so then|as if|as well as|as soon as|because of|instead of|out of|"
          "such as|more than|less than|at least|at most|up to|in order to|in front of|kind of|a lot of|one of|all of|most of|each of|not even|just like|"
          "going to|have to|want to|used to|need to",
    "es": "y aun así|y aún así|aun así|aún así|así que|y así|y luego|y entonces|sin embargo|para que|por eso|ya que|es que|lo que|la que|el que|los que|las que|"
          "a pesar de|en lugar de|en vez de|antes de|después de|más de|menos de|cada vez que|hasta que|desde que|ni siquiera|al menos|por lo menos|tal vez|"
          "tener que|tienes que|hay que|voy a|vas a|va a|o sea",
    "de": "und trotzdem|und dann|und so|aber dann|so dass|sodass|auch wenn|als ob|wie wenn|nicht nur|sondern auch|mehr als|weniger als|zum beispiel|"
          "vor allem|noch nicht|nicht mehr|so viel|ein paar|um zu|statt|damit ich|damit du|damit wir",
    "pt": "e ainda assim|ainda assim|mesmo assim|e depois|e então|para que|por isso|já que|o que|a que|em vez de|antes de|depois de|mais de|menos de|"
          "até que|desde que|nem sequer|pelo menos|tem que|vou a|vai a",
    "fr": "et pourtant|et puis|et alors|alors que|pour que|parce que|afin de|au lieu de|avant de|après avoir|plus de|moins de|même si|ce que|ce qui|"
          "il y a|est ce que|au moins|pas encore|tout de même",
    "it": "e poi|e allora|e così|così che|per questo|anche se|invece di|prima di|dopo di|più di|meno di|quello che|almeno|non solo|un po' di",
    "sr": "i onda|i tako|pa onda|tako da|zato što|iako je|umjesto da|umesto da|više od|manje od|prije nego|pre nego|kao da|to što|ono što|i dalje|"
          "и онда|тако да|зато што|уместо да|више од|мање од|као да|то што|оно што",
}
TOGETHER |= {code: TOGETHER["sr"] for code in ("hr", "bs", "sl", "mk")}
ANDS = frozenset("& and y e und et i en och og".split())   # how an "&" in a name is said
_COUNT = {
    "en": "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty",
    "es": "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis diecisiete dieciocho diecinueve veinte",
    "pt": "zero um dois três quatro cinco seis sete oito nove dez onze doze treze catorze quinze dezesseis dezessete dezoito dezenove vinte",
    "fr": "zéro un deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize dix-sept dix-huit dix-neuf vingt",
    "it": "zero uno due tre quattro cinque sei sette otto nove dieci undici dodici tredici quattordici quindici sedici diciassette diciotto diciannove venti",
    "de": "null eins zwei drei vier fünf sechs sieben acht neun zehn elf zwölf dreizehn vierzehn fünfzehn sechzehn siebzehn achtzehn neunzehn zwanzig",
    "sr": "nula jedan dva tri četiri pet šest sedam osam devet deset jedanaest dvanaest trinaest četrnaest petnaest šesnaest sedamnaest osamnaest "
          "devetnaest dvadeset",
}
_TENS = {
    "en": "thirty forty fifty sixty seventy eighty ninety hundred thousand", "es": "treinta cuarenta cincuenta sesenta setenta ochenta noventa cien mil",
    "pt": "trinta quarenta cinquenta sessenta setenta oitenta noventa cem mil", "fr": "trente quarante cinquante soixante septante huitante nonante cent mille",
    "it": "trenta quaranta cinquanta sessanta settanta ottanta novanta cento mille",
    "de": "dreißig vierzig fünfzig sechzig siebzig achtzig neunzig hundert tausend",
    "sr": "trideset četrdeset pedeset šezdeset sedamdeset osamdeset devedeset sto hiljada",
}
SLAVIC = ("sr", "hr", "bs", "sl", "mk", "ru", "uk", "bg", "pl", "cs", "sk")
ENDINGS = frozenset("a u e i o om em ov ev ova eva ovi ima ama y ie ą ę".split())   # a name takes them on: "OpenClipsa"
LEAD_S, STAY_S = 0.0, 0.45   # a caption comes with its first word, which a transcript sets early rather than late, and stays a little
BREATH_S, SILENCE_S = 0.35, 1.2
# What people can read. Netflix allows 20 characters a second and no subtitle under 5/6 of a second (partnerhelp.netflixstudios.com,
# 217350977 and 215758617). The person who looked at our live tests could read 22, called 25 the border and could not read 27.
EASY, FASTEST, SHORTEST_S = 20.0, 24.0, 0.84
TIGHT = 1.1     # how much wider than the room a line may be, when its letters are set smaller for it
CHAIN_S = 0.5   # between two captions stands no shorter gap than this: the first stays until the second comes
PULL_S, LATE_S = 0.18, 0.17   # how much a caption may come before its first word, and after it, to change together with the picture
SOON_S = 0.6    # a first word that comes this soon has its caption from the first picture on
SLIP_S = 0.09   # how far the time of a word may be off beside a cut
MOST_S, MOST_WORDS = 5.0, 14


def stops(one: dict) -> bool:
    """Whether a sentence ends with this word. Not with the "24." of "am 24. Dezember" and the "No." of "No. 5"."""
    return not one.get("on") and bool(SENTENCE.search(one["word"]))


_MONTHS = frozenset("januar jänner februar märz april mai juni juli august september oktober november dezember".split())


def going_on(words: list[dict]) -> list[dict]:
    """The words, with a mark (`on`) on each full stop that ends no sentence because of the word behind it. The two
    also stay on one line (`tied`)."""
    out = []
    for one, after in zip(words, [*(w["word"] for w in words[1:]), ""]):
        nth = re.fullmatch(r"\D?\d{1,4}\.", one["word"]) and (after[:1].islower() or after.strip(".,").casefold() in _MONTHS)
        out.append({**one, "on": True, "tied": True} if nth or (re.fullmatch(r"(?:No|Nr|N[uú]m|br)\.", one["word"], re.I) and after[:1].isdigit()) else one)
    return out


# --- the words that were heard ---------------------------------------------------------------------

def fold(text: str) -> str:
    """The letters and digits of a text without case, accents, spaces and signs."""
    plain = unicodedata.normalize("NFD", text.casefold().translate(str.maketrans({"đ": "d", "ł": "l", "ø": "o", "ß": "ss", "æ": "ae", "œ": "oe"})))
    return "".join(c for c in plain if c.isalnum())


@functools.lru_cache(maxsize=32)
def numbers(language: str | None) -> dict[str, str]:
    """The number words of a language, each with its digits, by their letters without accents."""
    code = {"hr": "sr", "bs": "sr", "cnr": "sr"}.get(language or "en", language or "en")
    if code not in _COUNT:
        return {}
    return {fold(w): str(n) for n, w in enumerate(_COUNT[code].split())} | \
        {fold(w): str(n) for w, n in zip(_TENS[code].split(), (30, 40, 50, 60, 70, 80, 90, 100, 1000))}


def guessed(words: list[dict]) -> str | None:
    """The language of a transcript that does not name it, by its small words. None when that is not clear."""
    texts = [w["word"].casefold().strip(".,;:!?¿¡…\"'“”‘’") for w in words]
    if any("\u0400" <= c <= "\u04ff" for t in texts for c in t):
        return "sr" if any(c in "ђјљњћџ" for t in texts for c in t) else "ru"
    codes = [code for code in ("en", "es", "pt", "fr", "it", "de", "nl", "pl", "sr")]
    scores = sorted(((sum(t in _leaning(code) for t in texts), code) for code in codes), reverse=True)
    return scores[0][1] if scores[0][0] >= max(2, 0.12 * len(texts)) and scores[0][0] > scores[1][0] else None


def spoken(words: list[dict], language: str | None = None) -> list[dict]:
    """The words that somebody said, in order: no "[Music]", no sign that stands alone. A piece that belongs to the word
    before it ("'s", "%", "-hand") is put back on it. Bosnian and Croatian are written in Latin letters."""
    out: list[dict] = []
    held = ""
    for one in words:
        text = unicodedata.normalize("NFC", str(one["word"])).strip()
        start, end = float(one["start"]), float(one["end"])
        if BEFORE.fullmatch(text) and not (out and re.search(r"\d$", out[-1]["word"]) and start - out[-1]["end"] < BREATH_S and text != "#"):
            held = text   # "$" and then "19"
            continue
        text, held = held + text, ""
        if out and text and ((AFTER.fullmatch(text) and (not text[-1].isdigit() or re.search(r"\d$", out[-1]["word"]))) or re.match(r"-[^\W\d_]|(?:n?['’]t|['’](?:s|ll|re|ve|d|m))\b", text, re.I)) and start - out[-1]["end"] < BREATH_S:
            space = "\u00a0" if text in ("%", "€") and language not in (None, "en") else ""   # "20 %" in most languages, "20%" in English
            out[-1] = {**out[-1], "word": out[-1]["word"] + space + text, "end": max(end, out[-1]["end"])}
            continue
        if not text or NO_SPEECH.match(text):
            continue
        if language in ("hr", "bs"):
            text = "".join((latin.capitalize() if c.isupper() else latin) if (latin := _CYRILLIC.get(c.lower())) else c for c in text)
        start = max(start, out[-1]["start"] if out else 0.0)
        out.append({"word": text, "start": round(start, 3), "end": round(max(end, start + 0.02), 3)})
    return [] if fold("".join(w["word"] for w in out)) in MUSIC else going_on(out)


# --- the names that the person gave ------------------------------------------------------------------

def names_of(said: str | None) -> list[dict]:
    """The names of `--names`: "OpenClips, Kora Linen", and "coral in=Kora Linen" for what the transcript heard instead."""
    out, parts = [], re.split(r"(?<!\d),|,(?!\d)|[;\n]", unicodedata.normalize("NFC", said or ""))
    for one in parts:
        for between in one.split("=")[1:-1]:
            if between.count(",") > 1:   # in "1,350=1,530,2,500=2,550" nobody can tell which comma parts the two
                raise given.Unusable("two corrections with commas in their numbers run into each other in `--names`",
                                     f'Put a space after the comma that parts them, such as "1,350=1,530, 2,500=2,550". It reads "{one}" now.')
    # "9:15=9.15,13:30=13.30" are two, and "2500=2,500" is one: a comma between digits parts them when both sides have their own "=".
    for part in (piece for one in parts for piece in re.sub(r"(=[^=]*),(?=[^,=]*=)", r"\1\n", one).split("\n")):
        heard, sign, name = part.partition("=")
        heard, name = heard.strip(), " ".join((name if sign else heard).split())
        if fold(name) and (not sign or fold(heard)):
            out.append({"name": name, "heard": heard if sign else None})
    return out


def _sound(text: str, language: str | None = None) -> str:
    """How a name sounds, roughly, so that "Cora" and "Kora" are the same and "Core" is another word."""
    word = fold(text)
    if language in ("es", "ca", "gl"):   # Ximena and Jimena, Vera and Bera, Llano and Yano
        for old, new in ((r"^x", "j"), (r"g(?=[ei])", "j"), (r"ll", "y"), (r"v", "b"), (r"z", "s"), (r"gu(?=[ei])", "g")):
            word = re.sub(old, new, word)
    for old, new in (("ph", "f"), ("ck", "k"), ("qu", "k" if language == "es" else "kw"), ("ch", "C"), ("sh", "S")):
        word = word.replace(old, new)
    word = re.sub(r"c(?=[eiy])", "s", word)
    word = word.translate(str.maketrans({"c": "k", "q": "k", "z": "s", "y": "i", "w": "v"})).replace("x", "ks")
    return re.sub(r"(.)\1+", r"\1", re.sub(r"(?<=.)h", "", word))


SHORT = {"st": "saint", "dr": "doctor", "mt": "mount"}   # a recogniser writes the short form, and a person gives the long one


def _key(word: str, language: str | None, ands: bool) -> str:
    """The letters of one word as they count for a name: a number has one form in digits and in words, and so has an "&",
    and "St." is the same as "Saint"."""
    text = SHORT.get(fold(word), fold(word))
    if ands and (text in ANDS or "&" in word):
        return "and"
    return numbers(language).get(text, text)


def _signs(text: str) -> list[str]:
    """What stands between the digits of a text: "9:15" is not the 915 of "915 euros"."""
    return re.findall(r"(?<=\d)[^\w\s](?=\d)", text)


def _apart(one: str, two: str) -> int:
    """How many letters have to change to make one word of the other."""
    row = list(range(len(two) + 1))
    for i, a in enumerate(one, 1):
        last, row[0] = row[0], i
        for j, b in enumerate(two, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (a != b))
    return row[-1]


def _capital(words: list[dict], at: int, count: int) -> bool:
    """Whether the transcript wrote these words as a name: with a capital letter that no sentence gives them."""
    first = at == 0 or bool(stops(words[at - 1]))
    return any(any(c.isupper() for c in w["word"][1:]) or (w["word"].lstrip("\"'“‘«(")[:1].isupper() and not (first and n == 0))
               for n, w in enumerate(words[at:at + count]))


def _match(heard: str, target: str, name: dict, language: str | None) -> tuple[str, str] | None:
    """How the letters of some words fit a name: `same`, with the ending that the speech gave it, `sound` or `near`."""
    if heard == target:
        return "same", ""
    if name["heard"]:
        return None
    if language in SLAVIC and len(target) >= 5 and heard.startswith(target) and heard[len(target):] in ENDINGS:
        return "same", heard[len(target):]
    if len(target) >= 4 and _sound(heard, language) == _sound(target, language):
        return "sound", ""
    if len(target) >= 5 and heard[0] == target[0] and _apart(heard, target) <= (1 if len(target) < 8 else 2):
        return "near", ""
    return None


def _spans(words: list[dict], most: int):
    """Each run of words that can be one name: no full stop and no long pause in it."""
    for at in range(len(words)):
        for count in range(1, min(most, len(words) - at) + 1):
            if count > 1 and (words[at + count - 1]["start"] - words[at + count - 2]["end"] > SILENCE_S / 2 or stops(words[at + count - 2])):
                break
            yield at, count


def named(words: list[dict], names: list[dict], language: str | None = None) -> tuple[list[dict], list[dict], list[dict]]:
    """The words with each name as it was given, the changes, and the doubts: places that may be the name, and were left
    as heard, the best guess first. The same letters are the name, however they were split, but not in "the bolt is loose"
    when the name is Bolt. A word that only sounds the same counts when the transcript wrote it as a name, and from then on
    wherever it stands in this film. Everything else is told and never changed."""
    if not names:
        return words, [], []
    found, taken = [], set()
    for wanted in ("same", "sound", "near"):   # what is surely a name is looked for first, so nothing that is less sure takes its words
        ways = []
        for name in names:
            said = name["heard"] or name["name"]
            ands = bool(re.search(r"&", said))
            parts = said.split()
            target = "".join(_key(part, language, ands) for part in parts)
            for at, count in _spans(words, max(len(parts) + 2, 3)):
                span = words[at:at + count]
                pieces = [_key(w["word"], language, ands) for w in span]
                if not all(pieces):
                    continue
                fit = _match("".join(pieces), target, name, language)
                if (not fit or fit[0] != "same") and re.search(r"['’]s\W*$", span[-1]["word"]) and len(pieces[-1]) > 1:   # what belongs to the name
                    pieces[-1] = pieces[-1][:-1]
                    fit = (own[0], "'s") if (own := _match("".join(pieces), target, name, language)) else fit
                if not fit or fit[0] != wanted or (name["heard"] and _signs(name["heard"]) != _signs(" ".join(w["word"] for w in span))):
                    continue
                ways.append((name["heard"] is None, _apart("".join(pieces), target), -count, at, count, name, fit))
        for _, _, _, at, count, name, fit in sorted(ways, key=lambda way: way[:4]):
            if not taken & set(range(at, at + count)):
                taken |= set(range(at, at + count))
                found.append({"at": at, "count": count, "name": name, "fit": fit, "capital": _capital(words, at, count),
                              "heard": " ".join(w["word"] for w in words[at:at + count]).strip(".,;:!?…\"'“”‘’«»()¿¡")})
    found.sort(key=lambda one: one["at"])
    written = {id(f["name"]) for f in found if f["capital"] and f["fit"][0] == "same"}   # a name that the transcript knows as one
    proven = {(id(f["name"]), f["heard"]) for f in found if f["capital"] and f["fit"][0] == "sound"}   # a mishearing that this film has shown
    out, changes, doubts, at = [], [], [], 0
    for one in found:
        out += words[at:one["at"]]
        span, name, kind, bare = words[one["at"]:one["at"] + one["count"]], one["name"], one["fit"][0], one["heard"]
        at = one["at"] + one["count"]
        heard = " ".join(w["word"] for w in span)
        after_article = one["at"] > 0 and words[one["at"] - 1]["word"].casefold() in CLINGS   # "the bolt is loose"
        sure = one["capital"] or (id(name), bare) in proven or (one["count"] > 1 and len(name["name"].split()) > 1)
        left_alone = kind == "near" or (kind == "sound" and not sure) or (
            kind == "same" and not name["heard"] and bare == bare.lower() and name["name"] != name["name"].lower()
            and one["count"] == len(name["name"].split()) and (id(name) in written or after_article))
        if left_alone:
            if id(name) not in written or kind != "same":
                doubts.append({"at": span[0]["start"], "heard": bare, "name": name["name"]})
            out += span
            continue
        before = re.match(r"^[\"'“‘«(¿¡]*", span[0]["word"]).group()
        after = re.search(r"[.,;:!?…\"”’»)]*$", span[-1]["word"]).group()
        if name["heard"] and any(re.search(r"[.,;:!?…]$", text) for text in (name["heard"], name["name"])):
            after = ""   # "digo?=digo." says how it ends
        if name["heard"] and re.match(r"[¿¡]", name["heard"]):
            before = ""
        pieces = f"{before}{name['name']}{one['fit'][1]}{after}".split(" ")
        if " ".join(pieces) != heard:
            changes.append({"at": span[0]["start"], "heard": bare, "written": name["name"] + one["fit"][1]})
        out += _over(span, pieces)
    out += words[at:]
    there = {id(f["name"]) for f in found}
    for name in names:
        if not name["heard"]:   # one that was found can stand elsewhere too, written in another way, and there only what is very like it counts
            doubts += _guesses(words, name, taken, language, 0.62 if id(name) not in there else 0.86)
    return out, changes, doubts


def _guesses(words: list[dict], name: dict, taken: set[int], language: str | None, least: float = 0.62) -> list[dict]:
    """What may stand in the place of a name that was not found, the best guess first: at most two, each in every place
    where it stands. "Tennhult" for Tannhof. A guess is never more than the misheard name, because it is replaced whole."""
    target, parts, ways = fold(name["name"]), len(name["name"].split()), {}
    if len(target) < 4:
        return []
    for at, count in _spans(words, parts + 1):
        if taken & set(range(at, at + count)):
            continue
        heard = " ".join(w["word"] for w in words[at:at + count]).strip(".,;:!?…\"'“”‘’«»()¿¡")
        text = fold(heard)
        if len(text) < 3 or _leans(words[at], language) or _leans(words[at + count - 1], language):
            continue
        if re.search(r"\d", heard) and not re.search(r"\d", name["name"]):
            continue
        one, two = _sound(text, language), _sound(target, language)
        like = max(1 - _apart(text, target) / max(len(text), len(target)), 1 - _apart(one, two) / max(len(one), len(two)))
        like += 0.12 * _capital(words, at, count) + 0.05 * (one[0] == two[0]) - 0.08 * abs(count - parts)
        if like >= least:
            known = ways.setdefault(heard, {"like": like, "at": []})
            known["like"] = max(known["like"], like)
            known["at"].append(words[at]["start"])
    best = sorted(ways.items(), key=lambda way: -way[1]["like"])
    kept: list[tuple[str, dict]] = []
    for heard, way in best:   # not "Renholo 11" beside "Renholo", and nothing that is much further off than the best
        if way["like"] >= best[0][1]["like"] - 0.12 and not any(f" {other} " in f" {heard} " or f" {heard} " in f" {other} " for other, _ in kept):
            kept.append((heard, way))
    return [{"at": at, "heard": heard, "name": name["name"]} for heard, way in kept[:2] for at in way["at"]]


_POINTS_IN = frozenset("con coma punto point komma virgule virgola virgula y".split())   # what stands between the two halves of a price that is said in words


def _counts(words: list[dict], at: int, known: dict[str, str]) -> bool:
    """Whether a word is a number that is written out."""
    return at < len(words) and bool(fold(words[at]["word"])) and all(fold(part) in known for part in re.split(r"[-‐]", words[at]["word"].strip(".,;:!?…")))


def counted(words: list[dict], language: str | None = None) -> list[dict]:
    """Every price and number of the captions with its time, for a person to read: also two number words in a row."""
    out, known, at = [], numbers(language), 0
    while at < len(words):
        text = words[at]["word"].strip(".,;:!?…\"“”‘’«»()¿¡")
        if re.search(r"\d", text):
            more = at + 1 < len(words) and fold(words[at + 1]["word"]) in UNITS and not re.search(r"[.,;:!?]$", words[at]["word"])
            text += " " + words[at + 1]["word"].strip(".,;:!?…") if more else ""
            joined = out and at >= 2 and fold(words[at - 1]["word"]) in ("con", "and", "y", "und", "i") and out[-1]["last"] == at - 2 and more and out[-1]["unit"]
            if joined:   # "1 euro con 60 céntimos" is one price
                out[-1] |= {"text": f"{out[-1]['text']} {words[at - 1]['word']} {text}", "last": at + more}
            else:
                out.append({"at": words[at]["start"], "text": text, "last": at + more, "unit": bool(more)})
            at += 1 + more
            continue
        run = at
        while _counts(words, run, known) or at < run < len(words) and fold(words[run]["word"]) in _POINTS_IN and _counts(words, run + 1, known):   # "doce con cincuenta"
            run += 1
            if re.search(r"[.,;:!?]$", words[run - 1]["word"]):
                break
        if run - at > 1:
            out.append({"at": words[at]["start"], "text": " ".join(w["word"] for w in words[at:run]).strip(".,;:!?…"), "last": run - 1, "unit": False})
        at = max(run, at + 1)
    return [{"at": one["at"], "text": one["text"]} for one in out]


def _over(span: list[dict], pieces: list[str]) -> list[dict]:
    """The pieces of a name over the time of the words that it was heard as. They stay together on one line."""
    if len(pieces) == len(span):
        times = [(w["start"], w["end"]) for w in span]
    else:
        start, whole, letters, done, times = span[0]["start"], span[-1]["end"] - span[0]["start"], sum(map(len, pieces)), 0, []
        for piece in pieces:
            times.append((round(start + whole * done / letters, 3), round(start + whole * (done + len(piece)) / letters, 3)))
            done += len(piece)
    return [{"word": piece, "start": a, "end": b, **({"tied": True} if n < len(pieces) - 1 else {})}
            for n, (piece, (a, b)) in enumerate(zip(pieces, times))]


# --- phrases and lines ----------------------------------------------------------------------------------

def _leans(word: dict, language: str | None) -> float:
    """How much a word leans on the next one: 0 not at all, 1, 2 for a preposition, or 3 for an article."""
    text = word["word"].casefold().replace("’", "'")
    if re.fullmatch(r"[$€£#]?\d+([.,:]\d+)*", text):   # a number stays with what it counts
        return 2
    return (3 if text in CLINGS or text in JOINS else 2 if text in OPENS else 1) if text in _leaning(language) else 0


def _joined(words: list[dict], k: int, language: str | None) -> tuple[bool, bool]:
    """Whether a break in front of word k cuts through words that belong together ("so | that"), and whether it stands right
    after such words ("so that |"), where they would lose what they open."""
    groups = _together(language)
    texts = [w["word"].casefold().replace("’", "'") for w in words[max(0, k - 5):k + 4]]
    here = min(k, 5)
    inside = any(tuple(texts[a:a + n]) in groups for n in range(2, 5) for a in range(max(0, here - n + 1), here))
    after = any(here >= n and tuple(texts[here - n:here]) in groups for n in range(1, 5))
    return inside, after


@functools.lru_cache(maxsize=32)
def _together(language: str | None) -> frozenset[tuple[str, ...]]:
    return frozenset(tuple(phrase.split()) for phrase in TOGETHER.get(language or "", "").split("|") if phrase)


def _hangs(words: list[dict], k: int, language: str | None) -> float:
    """How much the word in front of a break at word k leans over it. A number leans on what it counts, and not on "and"."""
    last = words[k - 1]
    if last["word"][-1:].isdigit() and _opens(words[k], language):
        return 0
    two = k > 1 and _leans(last, language) >= 2 and words[k - 2]["word"].casefold() in JOINS   # "y a | las 6:00" hangs twice
    return _leans(last, language) + 1.5 * two


def _open_noun(words: list[dict], k: int, language: str | None) -> bool:
    """Whether a break in front of word k may part a describing word from its noun: "this magnetic | clip"."""
    if k < 2 or re.search(r"[.,;:!?…–—]$", words[k - 1]["word"]) or _leans(words[k], language):
        return False
    return words[k - 2]["word"].casefold() in POINTS and words[k]["start"] - words[k - 1]["end"] < BREATH_S / 2


def _break(words: list[dict], k: int, language: str | None) -> float:
    """What a break in front of word k costs by the words on both sides of it, whatever it is a break of."""
    inside, after = _joined(words, k, language)
    return 22 * inside + 14 * after + 1.5 * _open_noun(words, k, language)


def _tears(words: list[dict], k: int, language: str | None) -> tuple[float, float]:
    start = max(0, k - 5)
    return caption_grammar.tears([w["word"] for w in words[start:k + 4]], k - start, language, numbers(language))


def stands(words: list[dict], a: int, b: int) -> float:
    """How long a caption of the words a to b (without b) can stand: until the next word when that is near."""
    first, last = words[a]["start"], words[b - 1]["end"]
    return (words[b]["start"] if b < len(words) and words[b]["start"] - last < STAY_S + CHAIN_S else last + STAY_S) - first


def speed(words: list[dict], seconds: float) -> float:
    """How many characters a second a reader has to take in."""
    return (sum(len(w["word"]) + 1 for w in words) - 1) / max(seconds, 0.01)


def _starts(words: list[dict], k: int, language: str | None) -> float:
    """How good a place in front of word k is for a break: 3 before a word that opens a thought, 6 before several that do."""
    groups, texts = _together(language), [w["word"].casefold().replace("’", "'") for w in words[k:k + 4]]
    if _joined(words, k, language)[0]:
        return 0   # "auch | wenn"
    if texts[0] in caption_grammar.ASKS.get(language or "", "").split():
        return 5
    return 6 if any(tuple(texts[:n]) in groups for n in range(2, 5)) else 3 * _opens(words[k], language)


def _opens(word: dict, language: str | None) -> bool:
    """Whether a new thought starts at this word: "before the coffee", "and the day". An article opens nothing."""
    return _leans(word, language) > 0 and word["word"].casefold() in OPENS


def _leaning(language: str | None) -> frozenset[str]:
    if language not in _LEANING:
        _LEANING[language] = frozenset(LEANS.get(language, "").split())
    return _LEANING[language]


_LEANING: dict[str | None, frozenset[str]] = {}


def shown(words: list[dict]) -> list[str]:
    """The words of a caption as they are drawn: with no comma or full stop at its end, where nothing follows."""
    texts = [w["word"] for w in words]
    if texts and not texts[-1].endswith(("...", "…")):
        texts[-1] = re.sub(r"[.,;:]+(?=[\"”’»)]*$)", "", texts[-1]) or texts[-1]
    return texts


def _squeezed(width: float) -> float:
    """What it costs to set a line a little smaller, so that it stays whole. Nobody sees a few hundredths."""
    return 5 + 60 * (width - 1) if width > 1 else 0.0


def _lines(words: list[dict], wide: Callable[[str], float], language: str | None) -> tuple[float, int]:
    """The best way to set these words on one or two lines no wider than 1: what it costs, and the word that opens the
    second line (0 for one line)."""
    texts = shown(words)
    whole = wide(" ".join(texts))
    if whole <= 1:
        return 0.0, 0
    best = (_squeezed(whole), 0) if whole <= TIGHT else (float("inf"), 0)
    for k in range(1, len(words)):
        above, below = wide(" ".join(texts[:k])), wide(" ".join(texts[k:]))
        if max(above, below) > TIGHT:
            continue
        last = words[k - 1]
        if fold(words[k]["word"]) in UNITS and re.search(r"\d$", last["word"]):   # "20 minutes" is one thing
            continue
        cost = _squeezed(max(above, below)) + 7 * abs(above - below) + (1 if above > below else 0) + 6 * _hangs(words, k, language) + 100 * bool(last.get("tied"))
        cost += 40 * ((k == 1) + (k == len(words) - 1)) + _break(words, k, language) + _tears(words, k, language)[0]
        gap = words[k]["start"] - last["end"]
        cost += 34 * (not stops(last) and any(stops(w) for w in words[:-1]))
        cost += 8 * (not (CLAUSE.search(last["word"]) or stops(last)) and any(CLAUSE.search(w["word"]) for w in words[:-1]))
        cost -= _starts(words, k, language)
        cost -= 3 if stops(last) else 2 if CLAUSE.search(last["word"]) else 1.5 if gap >= BREATH_S / 2 else 0
        best = min(best, (cost, k))
    return best


def _phrase(words: list[dict], a: int, b: int, wide: Callable[[str], float], language: str | None, one_line: bool) -> tuple[float, int]:
    """What it costs to show words a to b (without b) as one caption, and where its second line opens."""
    inside = words[a:b]
    cost, k = _lines(inside, wide, language)
    if one_line and k:
        return (float("inf") if b - a > 1 else 500.0), 0
    if cost == float("inf"):
        return (500.0, 0) if b - a == 1 else (cost, 0)
    cost += 4
    if len(inside) == 1:
        alone = (a == 0 or inside[0]["start"] - words[a - 1]["end"] > SILENCE_S) and (b == len(words) or words[b]["start"] - inside[0]["end"] > SILENCE_S)
        near = [a == 0 or inside[0]["start"] - words[a - 1]["end"] > 0.15 or re.search(r"[.,;:!?]$", words[a - 1]["word"]),
                b == len(words) or re.search(r"[.,;:!?]$", inside[0]["word"])]
        price = (re.search(r"\d", inside[0]["word"]) and all(near)) or (   # a price that is said by itself may stand by itself, and so may "¿Volvería?"
            stops(inside[0]) and (a == 0 or stops(words[a - 1])))
        cost += 10 if alone else 12 if price else 60
    elif len(inside) == 2:
        cost += 6
    for one, two in zip(inside, inside[1:]):
        gap = two["start"] - one["end"]
        ends = bool(re.search(r"[.,;:!?…–—]$", one["word"]))
        cost += 90 if gap > SILENCE_S else 30 if gap > 2 * BREATH_S else 26 if gap > 0.28 and ends else 5 if gap > BREATH_S else 0
        begun = a > 0 and not stops(words[a - 1])   # the end of one sentence and the beginning of the next
        if stops(one):   # it may hold two short sentences, and not one and the beginning of another
            cost += 60 if begun else 14 if stops(inside[-1]) else 30
        else:
            cost += 8 if one["word"].endswith(";") else 1 if CLAUSE.search(one["word"]) else 0
    cost += 8 * max(0.0, inside[-1]["end"] - inside[0]["start"] - MOST_S)
    lasts = stands(words, a, b)   # in a fast passage a caption holds more, so that it stands long enough to be read
    fast = speed(inside, lasts + 0.08)   # its neighbours can give it that much
    cost += 5 * max(0.0, fast - EASY) + 40 * (fast > FASTEST - 0.5) + 60 * max(0.0, SHORTEST_S + 0.06 - lasts) + 30 * (lasts < SHORTEST_S)
    if b < len(words):
        cost += 1.4 * _break(words, b, language) + 6 * _open_noun(words, b, language)
        cost += _tears(words, b, language)[1]
        last, gap = inside[-1], words[b]["start"] - inside[-1]["end"]
        cost += 0 if stops(last) else 1 if CLAUSE.search(last["word"]) else 3 if gap >= BREATH_S else 6 if gap >= BREATH_S / 2 else 11
        cost += 10 * _hangs(words, b, language) - _starts(words, b, language) + 100 * bool(last.get("tied"))
    return cost, k


def phrases(words: list[dict], wide: Callable[[str], float], language: str | None = None, one_line: bool = False) -> list[dict]:
    """The captions: `words`, `lines` (each a list of texts), `start` and `end`. `wide` says how much of a line a text
    fills. Of all ways to cut the speech, the one that costs least is taken: a caption ends with a sentence, a clause or a
    breath, holds no word that leans on the next at its end, and leaves no word alone."""
    best: list[tuple[float, int, int]] = [(0.0, 0, 0)]
    for b in range(1, len(words) + 1):
        ways = []
        for a in range(max(0, b - MOST_WORDS), b):
            cost, k = _phrase(words, a, b, wide, language, one_line)
            ways.append((best[a][0] + cost, a, k))
        best.append(min(ways))
    out, b = [], len(words)
    while b:
        _, a, k = best[b]
        texts = shown(words[a:b])
        out.append({"words": words[a:b], "lines": [texts[:k], texts[k:]] if k else [texts]})
        b = a
    out.reverse()
    return timed(out)


def timed(captions: list[dict], cuts: list[float] = ()) -> list[dict]:
    """The captions with their `start` and `end`. One comes with its first word and stays a little after its last. When the
    next one follows within a breath, or in the same sentence, it stays until that one stands, so that no empty frame
    flickers between them. A change close to a cut falls on the cut, and none hangs a frame or two into the other shot.
    The first caption stands from the first picture when the speech starts soon, because people see that picture of a video
    that does not play yet."""
    for n, one in enumerate(captions):
        first, last = one["words"][0]["start"], one["words"][-1]["end"]
        if n == 0:
            one["start"] = 0.0 if first <= SOON_S else first - LEAD_S
        if n + 1 == len(captions):
            one["end"] = max(last + STAY_S, one["start"] + SHORTEST_S)
            if ends := [cut for cut in cuts if last - SLIP_S <= cut < one["end"] and cut - one["start"] >= SHORTEST_S]:
                one["end"] = ends[0] - 0.002
            break
        after = captions[n + 1]
        begins = after["words"][0]["start"]
        change = max(begins - LEAD_S, one["start"] + 0.1)
        beside = [cut for cut in cuts if last - SLIP_S <= cut <= begins + LATE_S and cut > one["start"] + 0.2]
        close = [cut for cut in beside if begins - cut <= PULL_S]
        if close:   # just before the first frame of the new shot, whatever its time rounds to
            one["end"] = after["start"] = close[-1] - 0.002
            continue
        rests = begins - (beside[0] if beside else last + STAY_S)   # how long nothing would stand there
        running = not stops(one["words"][-1]) and begins - last < SILENCE_S
        if running or rests < CHAIN_S:
            one["end"] = after["start"] = change
        else:
            one["end"], after["start"] = (beside[0] - 0.002 if beside else min(change, max(last + STAY_S, one["start"] + SHORTEST_S))), change
    _relax(captions, cuts)
    for one in captions:
        one["start"], one["end"] = round(one["start"], 3), round(max(one["end"], one["start"] + 0.05), 3)
    return captions


def _relax(captions: list[dict], cuts: list[float]) -> None:
    """Give a caption that is hard to read a little time of its neighbour, where one follows the other at once: no more than
    anybody notices against the voice."""
    def fast(one: dict) -> float:
        return speed(one["words"], one["end"] - one["start"])
    for a, b in zip(captions, captions[1:]):
        if a["end"] != b["start"] or any(abs(cut - 0.002 - a["end"]) < 0.001 for cut in cuts):
            continue
        begins = b["words"][0]["start"]
        if fast(a) > max(EASY, fast(b)):
            wanted = min(begins + 0.08, a["start"] + len(" ".join(w["word"] for w in a["words"])) / EASY)
            moved = max(a["end"], wanted)
        elif fast(b) > max(EASY, fast(a)):
            wanted = max(begins - 0.12, a["words"][-1]["end"] - 0.05, b["end"] - len(" ".join(w["word"] for w in b["words"])) / EASY)
            moved = min(a["end"], wanted)
        else:
            continue
        if not any(min(a["end"], moved) - 0.13 < cut < max(a["end"], moved) + 0.13 for cut in cuts):   # and never close to a cut
            a["end"] = b["start"] = moved


def rushed(captions: list[dict]) -> list[dict]:
    """The captions that nobody can read in the time that they stand, because the speech is faster than that."""
    return [one for one in captions if speed(one["words"], one["end"] - one["start"]) > FASTEST or one["end"] - one["start"] < SHORTEST_S - 0.04]


def srt(captions: list[dict]) -> str:
    """The captions as an SRT file, with the full stops and commas of the speech."""
    def at(seconds: float) -> str:
        ms = round(seconds * 1000)
        return f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
    blocks = []
    for n, one in enumerate(captions, 1):
        texts, k, lines = [w["word"] for w in one["words"]], 0, []
        for line in one["lines"]:
            lines.append(" ".join(texts[k:k + len(line)]))
            k += len(line)
        blocks.append("\n".join([str(n), f"{at(one['start'])} --> {at(one['end'])}", *lines]))
    return "\n\n".join(blocks) + "\n"


def standing(captions: list[dict], word: int) -> tuple[int, int]:
    """The number of the caption in which a word stands, and the line of the SRT file, both counted from 1."""
    line = 1
    for n, one in enumerate(captions, 1):
        first = word
        for k, row in enumerate(one["lines"]):
            if first < len(row):
                return n, line + 2 + k
            first -= len(row)
        word -= len(one["words"])
        line += len(one["lines"]) + 3
    return len(captions), max(1, line - 2)


_NAMED = {"english": "en", "spanish": "es", "portuguese": "pt", "french": "fr", "italian": "it", "german": "de", "dutch": "nl", "polish": "pl",
          "serbian": "sr", "croatian": "hr", "bosnian": "bs", "slovenian": "sl", "macedonian": "mk", "russian": "ru", "ukrainian": "uk"}


def code_of(language: str | None) -> str | None:
    """The code of a language that a transcript names in a word or in a longer code."""
    said = str(language or "").strip().lower()
    return _NAMED.get(said) or (re.split(r"[-_]", said)[0] or None)
