"""Every line of an ad, spoken or on its picture, with its second, and a mark on those that a network may ask to prove.

A mark is no judgment. On 25 December 2026 fresh writers made 380 lines and 90 whole ads: a list of words found about half of the
promises in them, and called names, prices and denials a promise. An agent reads better than that, so it gets all the lines."""
from __future__ import annotations

import difflib
import re
from pathlib import Path

from adapters import audio, caption_words, captions, given, picture_words, reader

LOOKS, MOST = 2.0, 120         # how many times a second the picture is read, and how many times at the most
SURE = 0.6
STANDS = 2.0                   # words that stand so long are more than a caption
LONG, PAUSE = 26, 0.9          # a transcript without full stops is parted after so many words, or at a pause of so many seconds
_NUMBERS = dict(zip("zero one two three four five six seven eight nine ten".split(), map(str, range(11))))
_COUNTED = frozenset("eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand once doce trece catorce quince "
                    "dieciseis diecisiete dieciocho diecinueve veinte treinta cuarenta cincuenta sesenta setenta ochenta noventa cien mil".split())   # as `tokens` gives them, without accents
_RUNS_ON = re.compile(r"[\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")   # scripts without a space between words, or with others than ours
_PLACE = r"(?:in|on|of|en|del|de la|de|der|du|au) (?:the whole |all the |todo el |toda la |the |el |la |all |ganz |todo |toda )?(?:world|earth|planet|market|country|nation|europe|america|uk|(?-i:US|USA|U\.S\.)|mundo|europa|mercado|pa[ií]s|espa[nñ]a|m[eé]xico|welt|deutschlands?|markt|monde|france|march[eé])"
# Words that a product can be called by. As a name they are no claim: "Miracle Mop", or "Find The Cure near you".
_ALSO_A_NAME = re.compile(r"miracles?|milagros[oa]|guaranteed", re.I)
# What somebody can be healed of. "Cure" alone is a name, a ham, a glue or a priest, and a promise only with one of these behind it.
_AILS = (r"(?:acne|wrinkles?|scars?|cellulite|eczema|psoriasis|rash(?:es)?|pains?|(?:head|back|stomach|tooth|ear|belly|muscle |joint )?aches?|migraines?|anxiety|depression|insomnia|cancer|diabet\w+|autism|tumou?rs?|blood (?:sugar|pressure)|arthritis|(?:the common |a |your )colds?|flu|"
         r"allerg\w+|infections?|diseases?|illness(?:es)?|sickness|hair loss|baldness|burns|wounds?|hangovers?|dandruff|fungus|hernia\w*|"
         r"resfriados?|gripe|dolor(?:es)?|acn[eé]|arrugas|cicatri\w+|celulitis|enfermedad\w*|ansiedad|insomnio|c[aá]ncer|tumor(?:es)?|diabetes|autismo|artritis|manchas|alergias?|heridas?|caspa|calvicie|resaca|hongos|artrosis|"
         r"schmerz\w*|krankheit\w*|erk[aä]ltung\w*|akne|falten|krebs|douleurs?|maladies?|rhume|rides)")
_BODY = r"(?:your|the|my|tu|tus|la|el|mi) (?:skin|body|gut|back|joints?|knees?|hair|scalp|piel|cuerpo|espalda|rodillas?|articulaciones|cabello)"
# "Not the cheapest" and "no miracle" promise nothing, and "not only the cheapest" does.
_DENIED = re.compile(r"(?:\b(?:not|no|never|nobody|cannot|without|nunca|jam[aá]s|sin|nicht|kein\w*|pas)\b|n['’]t\b)(?! (?:only|just|s[oó]lo|solamente|nur|seulement)\b)(?:(?! (?:and|but|y|pero|und|aber)\b)[^,.;:!?]){0,45}$", re.I)
# A "guarantee" is mostly an ordinary one, of ten years or of the money, so only "guaranteed" counts, and not every time.
# And words that networks look for, whether the model names them or not. The model missed "the cheapest in Europe, guaranteed".
_SPAN = r"(?:days?|nights?|weeks?|months?|weekend|d[ií]as?|noches?|semanas?|mes(?:es)?|tage?n?|wochen?)"
_SUM = r"(?:[$€£] ?\d[\d.,]*|(?:\w+ )?(?:\d[\d.,]*|hundred|thousand|cien|\w*cientos|mil)(?: \w+)? ?(?:dollars|bucks|euros|pounds|d[oó]lares|pesos|€|\$))"
_SELL = r"[^.!?]{0,40}"
_BOLD = re.compile("|".join((
    # a guarantee, and proof by science
    r"(?<!satisfaction )(?<!money back )(?<!money-back )(?<!our )\bguaranteed\b(?! (?:for|by|until|against)\b)", r"\b(?:clinically|scientifically|medically) (?:proven|tested)\b", r"\bproven to\b", r"\brisk[- ]free\b", r"\bno side effects\b", r"\bmiracles?\b(?! (?:here|is that)\b)", r"\bes un milagro\b", r"\bstud(?:y|ies) (?:show|prove|confirm)s?\b", r"\b(?:one hundred|100) ?(?:%|percent) of the time\b", r"\bwe guarantee (?:it|you|that|results)\b", r"\bte lo garantizamos\b",
    r"\b(?:est[aá] )?(?:demostrado|probado|comprobado) cient[ií]ficamente\b", r"\b(?:nine|9|eight|8) (?:out )?(?:of|in) (?:ten|10) (?:\w+ )?(?:doctors|dentists|dermatologists|experts|vets)\b", r"\b(?:nueve|9|ocho|8) de cada (?:diez|10) (?:m[eé]dicos|dentistas|dermat[oó]logos|expertos)\b",
    r"\bscientists (?:have )?(?:finally )?(?:found|discovered|proven)\b", r"\b(?:doctors?|hospitals?) (?:\w+ )?(?:tested|couldn['’]?t believe|was shocked|were shocked)\b", r"\bm[eé]dicos (?:se quedaron|confirman|est[aá]n sorprendidos)\b", r"\b100 ?(?:%|percent) (?:safe|effective|natural|cure)",
    r"\bgarantizad[oa]s?\b", r"\b(?:te|se|os|lo) garantiz\w+", r"\b(?:cl[ií]nica|cient[ií]fica)mente (?:probad|comprobad|demostrad)[oa]s?\b", r"\bmilagros[oa]\b", r"\bsin (?:riesgos?|efectos secundarios)\b",
    r"\bgarantiert\b", r"\b(?:klinisch|wissenschaftlich) (?:bewiesen|getestet|erwiesen)\b", r"\bgaranti\b", r"\b(?:clin|scientif)iquement (?:prouv[eé]|test[eé])",
    # the first of all: with a place that it is the first of, or as the only one that somebody recommends
    rf"\b(?:the|el|la|los|las|der|die|das|le) (?:[a-zäöü]{{3,}}est|best|only|number one|no\.? ?1|#1|m[aá]s [a-záéíóúñ]+|mejor(?:es)?|[uú]nic[oa]|g[uü]nstigste|beste|meilleure?|moins ch[eè]re?)\b[^.!?]{{0,45}}\b{_PLACE}\b",
    rf"\b(?:m[aá]s [a-záéíóúñ]+|(?:la |le )?(?:plus|moins) [a-zéèêç]+|[a-zäöü]{{4,}}ste[nrs]? \w+) {_PLACE}\b",   # with its noun before it or after it
    rf"\b(?:nobody|no one|nadie|no other \w+)(?: else)? {_PLACE}\b", rf"\b(?:no|nothing|nobody|isn['’]t a|ning[uú]n\w*|nada) (?:(?:find|get|encuentras|encontrar[aá]s) (?:a |una? )?)?(?:better|cheaper|stronger|faster|mejor|m[aá]s barat[oa])\b[^.!?]{{0,40}}\b{_PLACE}\b",
    rf"\b(?:cheapest|best|fastest|safest|strongest|lightest|m[aá]s barat[oa]|mejor) {_PLACE}\b", r"\b(?:world|europe|america)['’]?s (?:best|only|number one|#1|[a-z]{3,}est)\b",
    r"\b(?:doctors?|dermatologists?|dentists?|experts?|scientists?) (?:recommend|hate|don.t want|agree)", r"\bm[eé]dicos? (?:no quieren|recomiendan|odian)\b",
    # healing
    rf"\b(?:cures?|heals?|cura[nr]?|sanan?|heilt|gu[eé]rit)\b(?=[^.,;:!?]{{0,30}}\b(?:{_AILS}|everything|anything|todo)\b)", rf"\b(?:cures?|heals?|cura[nr]?|heilt)\b(?= {_BODY}\b)", r"\b(?:erases?|removes?|reverses?|melts?) (?:your |all |away )?(?:wrinkles|acne|scars|cellulite|fat)\b", r"\b(?:elimina|borra) (?:las |tus |el |tu )?(?:arrugas|acn[eé]|celulitis|cicatrices)\b",
    rf"\b{_AILS}\b[^.,;:!?]{{0,25}}\b(?:gone|disappear\w*|went away|go(?:es)? away|vanish\w*|is over|desaparec\w*|ya no est[aá]\w*)\b",
    rf"\b(?:se (?:me |te |le )?(?:quit[oó]|quita|acab[oó]|acaba|va|fue)|elimina|borra|combate|alivia|quita|adi[oó]s a|never (?:catch|get|have)|say goodbye to|shuts? down|cuts?|beats?|ends?|stops?|lowers?|erases?|pulls?|shrinks?|kills?|reverses?|acaban? con|gets? rid of|relieves?|treats?|fights?|prevents?) (?:[\w'’]+ ){{0,3}}?{_AILS}\b",
    r"\b(?:melt|burn|shred)(?:s|ed|ing)? (?:(?:your|the|all|away|off|belly|body|stubborn) ){0,3}fat\b", r"\b(?:quema|derrite|elimina)[rn]? (?:la |tu |toda la )?grasa\b", r"\b(?:barriga|panza|papada|tripa) (?:\w+ )?desaparec\w+",
    r"\b(?:stop taking|throw(?:s|ing|n)?|threw|ditch|no (?:more )?need for|tira|deja|dej[eé]|olvida) (?:[\w'’]+ ){0,4}?(?:pills?|medications?|meds|medicines?|insulin|hearing aids?|glasses|pastillas|medicinas?|medicamentos?|gafas|insulina)\b",
    # the body and a time to it
    rf"\b(?:drop|dropped|lose|lost|shed|pierde[ns]?|perd[ií]|perder[aá]s|baja|baj[eé]) (?:[\w'’]+ ){{1,3}}?(?:sizes?|pounds|lbs|kilos|kg|inches|tallas|cent[ií]metros)\b(?! (?:of|de|if|when|si)\b)", rf"\babs in \w+ {_SPAN}\b", rf"\badelgaza\w* (?:[\w]+ ){{1,3}}en \w+ {_SPAN}\b", r"\badd \w+ inches to your\b", r"\b(?:\w+) (?:years younger|a[nñ]os (?:m[aá]s joven|menos|de encima))\b", r"\b(?:sizes|tallas|kilos|pounds) (?:down|menos|gone|lighter|slimmer)\b", r"\b(?:grows?|regrows?|crecer) (?:back )?(?:your |el |tu )?(?:hair|pelo|cabello)\b", r"\bhair (?:grows|will grow) back\b",
    # money and a time to it
    r"\b(?:get|become|make you) rich\b(?=\W*$|[.,!?]| (?:quick|fast|with|from|by|off|while|in|and (?:free|quit|retire))\b)", r"\b(?:earn|make) (?:you |up to |over )*[$€£] ?\d", r"\b(?:gana|ganar[aá]s) (?:hasta |m[aá]s de )?[$€£]? ?\d[\d.,]* ?(?:euros|d[oó]lares|pesos|€|\$)",
    # "Save $20 on your first order" is a price, and "saves you $200 a year" is a promise
    r"\bsaves? (?:you |up to |over )*[$€£] ?\d[\d.,]*(?= (?:a|per|every|each) (?:day|week|month|year)\b)", r"\b(?:te )?ahorra(?:s|r[aá]s?)? (?:hasta |m[aá]s de )?[$€£]? ?\d[\d.,]* ?(?:euros|d[oó]lares|pesos|€|\$)?(?= (?:al|por|cada) (?:d[ií]a|semana|mes|a[nñ]o)\b)",
    rf"\b(?:earn\w*|mak(?:e|es|ing)|made|pays? (?:me|you)|gan\w+|cobr\w+) (?:[\w'’]+ ){{0,3}}?{_SUM} (?:a|per|every|each|al|por|cada) (?:day|week|month|d[ií]a|semana|mes)\b", r"\b(?:replace\w*|triple\w*|double\w*) (?:your|their|my) (?:\w+ )?(?:salary|income)\b",
    r"\b(?:quit|leave|left|deja[rn]?|dej[eé]) (?:my|your|their|mi|tu|su) (?:job|trabajo)\b(?=,? (?:because|and now|thanks to|after|porque|gracias|y ahora|a los|en)\b(?! \d))", r"\b(?:can['’]?t|cannot|never|no puedes|nunca) (?:lose|pierdes|perder)(?: \w+)? (?:money|dinero|trade)\b", r"\bwins every\b", r"\b(?:won['’]t|can['’]?t|never) find (?:a |an |any )?(?:better|cheaper)\b[^.!?]{0,30}\banywhere\b", r"\b(?:zero|no|sin|cero)(?: ning[uú]n)? (?:risk|riesgo)\b(?=[.!]? (?:here|your money|you|tu dinero)\b|\W*$)", r"\bpercent (?:every|a|per) (?:single )?(?:week|month)\b",
    r"\bdoubles? your money\b", r"\bpassive income\b", r"\blose (?:up to )?\w+ (?:pounds|kilos|kg|lbs)\b", r"\b(?:pierde|baja) (?:hasta )?\w+ kilos\b",
    r"\bresult(?:s|ados)? (?:with)?(?:in|en) (?:just |only |solo |s[oó]lo )?\w+ (?:days?|weeks?|d[ií]as|semanas)\b", r"\ben (?:solo |s[oó]lo )?\w+ (?:d[ií]as|semanas|horas) (?:o te devolvemos|notar[aá]s|ver[aá]s)")), re.I)


def tokens(text: str) -> list[str]:
    folded = [caption_words.fold(one) for one in re.findall(r"[\w'’]+", text)]
    return [_NUMBERS.get(one, one) for one in folded if one]


def heard_at(quote: str, words: list[dict]) -> float | None:
    """The second at which a quote is spoken, or None when nobody says it."""
    flat = [(token, w["start"]) for w in words for token in tokens(w["word"])]
    want = [token for part in re.split(r"\.\.\.|…", quote)[:1] for token in tokens(part)]   # a quote that was shortened counts up to its gap
    for n in range(len(flat) - len(want) + 1) if want else ():
        if [token for token, _ in flat[n:n + len(want)]] == want:
            return flat[n][1]
    if want and _RUNS_ON.search(quote):   # letter by letter, where no space says where a word ends
        run, starts = "".join(token for token, _ in flat), [start for token, start in flat for _ in token]
        if (n := run.find("".join(want))) >= 0:
            return starts[n]
    return None


def _holds(text: str) -> list[tuple[int, int]]:
    """Where a text holds bold words that promise something: from which letter to which. A name does not, and a denial does not."""
    out = []
    for got in _BOLD.finditer(text):
        before, after = text[:got.start()], text[got.end():]
        if _DENIED.search(before) or re.search(r"(?:^|[.!?] ?)¿?(?:is|are|was|es|son|ser[aá]|ist)\b[^.!?]*$", before + got[0], re.I) and re.match(r"[^.!]*\?", after):   # nor does a question
            continue
        if re.match(r"[^.!?]{0,12}\b(?:according to|says|if you ask|seg[uú]n|dice|para) (?:my|mi|our|nuestr\w+)\b", after):   # "the best in the world, says my father"
            continue
        if _ALSO_A_NAME.fullmatch(got[0]) and got[0][0].isupper():
            beside = re.match(r"\W*([\w'’]+)", after)
            inside = re.search(r"\w[^.!?]*$", before)   # a capital letter that no beginning of a sentence explains
            if not text.isupper() and (inside or beside and (beside[1][0].isupper() or beside[1].lower() in ("is", "has", "comes", "makes", "es", "tiene", "viene"))):
                continue
        out.append(got.span())
    return out


def timed(words: object) -> list[dict]:
    """The words of a transcript that have a text and a time, in their order. One without an end ends where the next begins."""
    out = [dict(one) for one in (words if isinstance(words, list) else []) if isinstance(one, dict) and str(one.get("word") or "").strip() and isinstance(one.get("start"), (int, float))]
    out.sort(key=lambda one: one["start"])
    for one, after in zip(out, [*out[1:], None]):
        if not isinstance(one.get("end"), (int, float)) or one["end"] < one["start"]:
            one["end"] = min(one["start"] + 0.4, after["start"] if after else one["start"] + 0.4)
    return out


def spoken(words: list[dict]) -> list[dict]:
    """The sentences of the voice."""
    out, now = [], []
    for n, word in enumerate(words):
        now.append(word)
        after = words[n + 1]["start"] - word["end"] if n + 1 < len(words) and word.get("end") is not None else 0.0
        if n + 1 == len(words) or re.search(r"[.!?…。！？][\"”»]?$", str(word["word"]).strip()) and not re.fullmatch(r"(?:[A-Za-z]\.)+", str(word["word"]).strip()) or len(now) >= LONG or after > PAUSE and len(now) > 3:
            told = " ".join(str(one["word"]).strip() for one in now)
            out.append({"at": round(float(now[0]["start"]), 2), "until": round(float(now[-1].get("end") or now[-1]["start"]), 2), "where": "voice", "line": told})
            now = []
    return out


def exact(seconds: float) -> float:
    """To how many seconds the time of a line is right. The transcript is early by up to 0.3 seconds, and the picture is read twice
    a second, or less often in an ad that lasts longer than a minute."""
    return max(0.5, seconds / MOST)


def printed(film: Path, seconds: float) -> list[dict]:
    """The lines of words on the picture, as a reader on this computer spells them, each with when it was seen first and last."""
    pace = min(LOOKS, MOST / seconds)
    few = film.with_name("few.mp4")
    audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), "-map", "0:v:0", "-an", "-vf",
                       f"fps={pace:.4f}:start_time=0,scale='if(gt(iw,ih),-2,min(1080,iw))':'if(gt(iw,ih),min(1080,ih),-2)',setsar=1,format=yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", str(few)], timeout=900)
    out: list[dict] = []
    for n, picture in enumerate(captions._looked(few)):
        at = min(n / pace, seconds)
        for row in picture_words.rows(reader.looks(picture, (1024,))[0]):
            letters = sum(c.isalnum() for c in row["text"])
            if row["sure"] < SURE or letters < 2 or letters < 3 and not re.search(r"\d", row["text"]):
                continue
            same = next((one for one in out if at - one["until"] < 2.2 / pace and difflib.SequenceMatcher(None, picture_words.packed(one["line"]), picture_words.packed(row["text"])).ratio() > 0.8), None)
            if same is None:
                out.append({"at": round(at, 2), "until": round(at, 2), "where": "picture", "line": row["text"], "sure": row["sure"]})
                continue
            same["until"] = round(at, 2)
            if row["sure"] > same["sure"]:
                same.update(line=row["text"], sure=row["sure"])
    whole = [one for one in out if one["until"] > one["at"] or len(picture_words.packed(one["line"])) > 7
             or re.search(r"[$€£%]", one["line"]) and re.search(r"\d", one["line"])]   # not a piece of a label that turns, and no "53" in a texture
    return [{name: value for name, value in one.items() if name != "sure"} for one in whole]


def _number(word: str) -> bool:
    return word.isdigit() or word.replace("-", "") in _COUNTED or word in _COUNTED


def _repeats(line: str, at: float, said: list[tuple[str, float]]) -> float | None:
    """The second near this one at which the voice says a line of the picture word for word. A number has to be the same one."""
    want = tokens(line)
    if not any(len(one) > 2 and one.isalpha() for one in want):   # a lone sign that the reader saw in a texture
        return None
    for n in range(len(said) - len(want) + 1) if want else ():
        if abs(said[n][1] - at) < 3 and all(a == b or not a.isdigit() and not b.isdigit() and difflib.SequenceMatcher(None, a, b).ratio() > 0.7 and min(len(a), len(b)) > 3 and not _number(a) and not _number(b) for a, (b, _) in zip(want, said[n:n + len(want)])):
            return said[n][1]
    return None


def all_of(film: Path, known: dict, words: list[dict]) -> tuple[list[dict], str]:
    """Every line, in the order of the film, and what to say when the picture could not be read."""
    voice, shown, blind = spoken(words), [], ""
    if sum(bool(_RUNS_ON.search(str(word["word"])) or caption_words.fold(str(word["word"])) and re.search(r"[^\W\d_a-zà-ɏ]", str(word["word"]).lower())) for word in words) > 0.5 * max(1, len(words)):
        blind = "The words on the picture were not read, because the reader knows Latin letters only. Read them yourself, and look for promises."
    else:
        try:
            shown = printed(film, known["film"]["seconds"])
        except given.Unusable as no:
            blind = f"The words on the picture were not read: {no}. Read them yourself, and look for promises."
    if not blind and not shown:
        blind = "No words were read on the picture. The reader knows Latin letters only, so look yourself whether there are some."
    said = [(token, float(word["start"])) for word in words for token in tokens(str(word["word"]))]
    kept = []
    for one in shown:
        when = _repeats(one["line"], one["at"], said)
        if when is None or one["until"] - one["at"] >= STANDS:   # a card at the end is told, though the voice says it too
            kept.append(one)
        if when is not None and (line := next((line for line in reversed(voice) if line["at"] - 0.02 <= when), None)):
            line.setdefault("_shown", set()).update(tokens(one["line"]))
    for line in voice:   # captions that were read at half of the looks say a part of it, and so does a card with one of its words
        if shown_ := line.pop("_shown", None):
            here = tokens(line["line"])
            many = sum(one in shown_ for one in here)
            line["on_picture"] = "all" if many == len(here) else "most" if many >= 0.8 * len(here) else "part"
    for one in (*voice, *kept):
        if _holds(one["line"]):
            one["noticed_by"] = ["list"]
    seconds = known["film"]["seconds"]
    for one in kept:      # it was read there last, and stood until the next look or a little less
        one["until"] = round(min(seconds, one["until"] + max(1 / LOOKS, seconds / MOST)), 2)
    return sorted([*voice, *kept], key=lambda one: one["at"]), blind


def noticed(lines: list[dict], quotes: list[str], words: list[dict], where: str) -> None:
    """Mark the lines of the voice or of the picture that a model quotes as a promise. What it quotes and nobody says or shows is left out."""
    for quote in quotes:
        when, mine = heard_at(quote, words), tokens(quote)
        often = len(mine) == 1 and sum(mine[0] in tokens(str(word["word"])) for word in words) > 1      # one word that is said again and again names no line
        said = None if when is None or often else next((line for line in reversed(lines) if line["where"] == "voice" and line["at"] - 0.02 <= when), None)
        for one in (line for line in lines if line["where"] == where):
            hit = one is said if where == "voice" else \
                len(mine) > 1 and len(set(mine) & set(tokens(one["line"]))) >= 0.8 * len(set(mine))
            if hit and "model" not in one.get("noticed_by", ()):
                one["noticed_by"] = [*one.get("noticed_by", ()), "model"]
