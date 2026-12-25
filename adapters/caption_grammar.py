"""What belongs together in a sentence, so that no line and no caption is broken there: a verb and what it is about, an
adjective and its noun, a pronoun and its verb, the words of one name. Small lists by language, and no parser: they catch
what readers trip over, and they are not a grammar. English, Spanish and German are worked out, the others hold the plain cases."""
from __future__ import annotations

import functools
import re
from typing import Container

# A question word waits for its sentence: "cuánto | cuesta", "why | nobody told me".
ASKS = {"en": "what which who whom whose why how where when whether that than", "es": "qué que cuánto cuánta cuántos cuántas cómo como dónde donde cuándo cuando quién quien cuál cual",
        "de": "was wer wen wem wie wo wohin woher wann warum welche welcher welches ob dass wenn weil", "fr": "que qui quoi quand comment combien où pourquoi si",
        "it": "che chi quando come quanto quanta dove perché quale se", "pt": "que quem quando como quanto quanta onde porque qual se"}
# A word that opens the rest of the noun before it: "every photo | of me", "un fin | de semana".
BACK = {"en": "of", "es": "de del", "fr": "de du des d'", "it": "di del della dei delle", "pt": "de do da dos das"}
# An adjective that follows its noun: "el queso | bueno".
FOLLOWS = {"es": "bueno buena buenos buenas malo mala malos malas nuevo nueva nuevos nuevas viejo vieja grande grandes pequeño pequeña pequeños pequeñas mejor peor "
                 "mismo misma solo sola blanco blanca negro negra rojo roja azul verde largo larga corto corta fresco fresca frescos frescas caliente frío fría "
                 "propio propia entero entera pasado pasada próximo próxima favorito favorita caro cara barato barata rico rica casero casera",
           "fr": "blanc blanche noir noire rouge froid froide chaud chaude entier entière dernier dernière",
           "it": "buono buona nuovo nuova grande piccolo piccola bianco bianca nero nera freddo fredda caldo calda intero intera",
           "pt": "bom boa novo nova grande pequeno pequena branco branca preto preta frio fria quente inteiro inteira"}
PRONOUNS = {"en": "i you he she it we they", "es": "yo tú él ella nosotros nosotras ellos ellas usted ustedes", "de": "ich du er sie es wir ihr man",
            "fr": "je tu il elle on nous vous ils elles", "it": "io tu lui lei noi voi loro", "pt": "eu você ele ela nós vocês eles elas"}
SOMEBODY = {"en": "nobody somebody everybody anybody everyone someone anyone", "es": "nadie alguien", "de": "niemand jemand jeder", "fr": "personne quelqu'un",
            "it": "nessuno qualcuno", "pt": "ninguém alguém"}   # they wait for their verb as "he" does
ANDS = {"en": "and or but nor", "es": "y e o u pero ni", "de": "und oder aber", "fr": "et ou mais", "it": "e o ma", "pt": "e ou mas"}
MORE = {"en": "too very so more less really quite pretty most", "es": "muy más menos tan demasiado", "de": "sehr zu mehr ganz ziemlich viel", "fr": "très trop plus si", "it": "molto più troppo così",
        "pt": "muito mais tão demais"}
BETWEEN = {"en": "last first just never always still only really even ever also then now already almost actually usually often", "es": "ya nunca siempre todavía también solo sólo casi apenas",
           "de": "schon noch nie immer auch nur gerade fast", "fr": "ne n'", "it": "non mai sempre già", "pt": "não nunca sempre já"}
# What makes a verb with the next word: "could | see", "didn't | open", "estás | bailando".
HELPS = {"en": "am is are was were be been being have has had do does did can could will would shall should may might must don't doesn't didn't isn't aren't wasn't weren't "
               "haven't hasn't hadn't can't couldn't won't wouldn't shouldn't i'm you're we're they're he's she's it's i've you've we've they've i'll you'll we'll i'd not let's",
         "es": "es son era eran fue será he has ha hemos han había estoy estás está estamos están voy vas va vamos van puedo puedes puede podemos pueden debo debe quiero quieres quiere se me te nos os le les lo no",
         "de": "bin bist ist sind war waren habe hast hat haben hatte hatten werde wird werden kann kannst können konnte muss müssen will wollen soll sollen darf nicht",
         "fr": "ai as a avons avez ont suis es est sommes êtes sont ne n'", "it": "ho hai ha abbiamo avete hanno sono sei è siamo siete non", "pt": "estou está estamos estão tenho tem temos têm não"}
INTO = {"en": "about at in on to for from with of into over under", "es": "a de en con por para sobre", "de": "in an auf mit bei von zu aus um", "fr": "à de en dans avec pour sur",
        "it": "a di in con per su da del della delle dei al alla alle nel nella dal dalla", "pt": "a de em com por para"}
TAKES = {"en": "have has had get got make makes made buy buys bought take takes took need needs want wants see saw bring brought give gave tell tells told ask asked find found "
               "use used pay paid cost costs keep kept open opened try tried send sent show showed love loved put said say know",
         "es": "tiene tengo tienes tienen hace hago haces compra compras compro come comes comen prueba pruebas busca busco quita quitan da dan dame cuesta cuestan paga pago lleva llevo abre abren dice dicen pide pides",
         "de": "bekommen bekommt bekomme nehmen nimmt nehme brauchen braucht brauche machen macht mache kaufen kauft kaufe bauen baue baut finden findet finde kostet kosten zahlen gibt geben"}
# Whom the verb is about: "told | me". The second list only counts right after a verb, because these can open a thought too.
OBJECTS = {"en": "me him us them", "es": "me te nos", "de": "mich dich uns euch mir dir ihm ihn ihnen", "fr": "moi toi", "it": "me te", "pt": "me te"}
MAYBE = {"en": "you it her this that", "es": "", "de": "es sie sich"}
ARTICLES = {"en": "a an the my your his her its our their this that these those every each some any no", "es": "un una unos unas el la los las mi mis tu tus su sus este esta estos estas ese esa cada",
            "de": "der die das den dem des ein eine einen einem einer eines mein meine meinen meinem meiner meines dein deine deinen deinem deiner deines sein seine seinen seinem seiner seines ihr ihre ihren ihrem ihrer "
                  "unser unsere unseren unserem unserer unseres kein keine keinen keinem keiner dieser diese dieses diesen diesem jeder jede jedes jeden",
            "fr": "un une le la les mon ma mes ton ta tes son sa ses ce cette ces notre votre", "it": "un una uno il la lo i gli le mio mia tuo tua suo sua questo questa",
            "pt": "um uma o a os as meu minha teu tua seu sua este esta esse essa"}
_PLAIN = r"(old|new|big|small|good|bad|best|worst|same|whole|first|last|next|wrong|right|quiet|little|long|short|great|own|only|other|single|full|real|free|fast|night|late|early|open|" \
         r"\w{3,}(?:ic|al|ous|ful|ive|able|ible|less|ing|ish))"
BEFORE_NOUN = {"en": _PLAIN, "es": r"(primer|primera|segundo|segunda|buen|buena|buenos|gran|grandes|mal|mejor|mejores|peor|nuevo|nueva|mismo|misma|otro|otra|último|última|antiguo|antigua|pequeño|pequeña)",
               "de": r"\w{3,}(?:e|en|er|es|em)", "fr": r"(petit|petite|grand|grande|bon|bonne|nouveau|nouvelle|premier|première|dernier|dernière|même|autre)",
               "it": r"(primo|prima|buon|buona|gran|grande|nuovo|nuova|stesso|stessa|altro|altra|ultimo|ultima)", "pt": r"(primeiro|primeira|bom|boa|grande|novo|nova|mesmo|mesma|outro|outra|último|última)"}
WHOLE = {"en": "of course|each other|right now|last night|this morning|every day|all day|a little|a bit|no one|as well|so far|too much|too many|how much|how many|by the way|on top of|next to|thank you",
         "es": "fin de semana|fines de semana|por favor|a veces|de verdad|de repente|todo el mundo|de vez en cuando|a la vez|por supuesto|de acuerdo|por ejemplo|en casa|al final|un poco|otra vez|tal vez|de nuevo|a pie|ya no",
         "de": "auf jeden fall|auf keinen fall|ein bisschen|auf einmal|zu hause|nach hause|von hand|jeden tag|noch einmal|gar nicht|immer noch|ab und zu|so weit|in ruhe",
         "fr": "s'il vous plaît|tout le monde|bien sûr|un peu|tout de suite|d'accord|par exemple", "it": "per favore|tutto il mondo|un po'|di nuovo|per esempio|a casa",
         "pt": "fim de semana|por favor|todo o mundo|de novo|um pouco|por exemplo|em casa"}

# What an amount is for, or its cents: "$1.80 | each", "$139 | a night", "2 euros | con 90 céntimos".
PER = re.compile(r"(each|per \w+|an? (piece|person|head|hour|day|night|week|month|year)|al? (mes|día|año|hora|semana)|cada un[oa]|(pro|je) \w+|im (monat|jahr)|am tag|"
                 r"par \w+|ao (mês|dia|ano)|(and|con|y|und|e|et) \S*\d\S* (cents?|céntimos|centavos|centimes|centesimi|cêntimos))\b")


@functools.lru_cache(maxsize=256)
def _set(name: str, language: str) -> frozenset[str]:
    return frozenset({"asks": ASKS, "back": BACK, "follows": FOLLOWS, "pronouns": PRONOUNS, "between": BETWEEN, "helps": HELPS, "takes": TAKES, "articles": ARTICLES, "into": INTO, "somebody": SOMEBODY, "objects": OBJECTS, "maybe": MAYBE, "ands": ANDS, "more": MORE}[name]
                     .get(language, "").split())


@functools.lru_cache(maxsize=32)
def _whole(language: str) -> frozenset[tuple[str, ...]]:
    return frozenset(tuple(phrase.split()) for phrase in WHOLE.get(language, "").split("|") if phrase)


def _bare(word: str) -> str:
    return word.casefold().replace("’", "'").strip(".,;:!?…\"“”«»¿¡()")


def tears(words: list[str], k: int, language: str | None, counts: Container[str] = ()) -> tuple[float, float]:
    """What a break in front of word k costs because of what it tears apart, for a line and for a caption. 0 where it is
    fine, or where a comma or a full stop stands. `counts` are the number words of the language."""
    if language is None or k < 1 or k >= len(words) or re.search(r"[.,;:!?…–—]$", words[k - 1]):
        return 0.0, 0.0
    a, b = _bare(words[k - 1]), _bare(words[k])
    two = _bare(words[k - 2]) if k > 1 and not re.search(r"[.,;:!?…]$", words[k - 2]) else ""
    near = [_bare(word) for word in words[max(0, k - 4):k + 4]]
    here = min(k, 4)
    if any(tuple(near[at:at + n]) in _whole(language) for n in range(2, 6) for at in range(max(0, here - n + 1), here)):
        return 25.0, 40.0
    if re.search(r"\d", f"{two} {a}") and PER.match(" ".join(_bare(word) for word in words[k:k + 3])):
        return 18.0, 28.0
    if a in ("why", "warum") and two in ("is", "that's", "ist"):
        return 0.0, 2.0   # "which is why" is whole
    joins = b in _set("ands", language) or b in _set("helps", language) and language == "en"
    if a in _set("articles", language) and not joins and not (a in ("each", "any") and re.search(r"\d", two)):   # "this | is" and "that one or this | and" stand without a noun
        return 36.0, 40.0
    if a in _set("ands", language):
        return 14.0, 18.0
    if a in _set("more", language) and not joins and b not in _set("asks", language) and b not in _set("into", language):
        return 14.0, 26.0
    if a in _set("asks", language):
        return 22.0, 32.0
    if b in _set("follows", language) and a not in _set("helps", language):
        return 16.0, 28.0
    if a in _set("pronouns", language) and two in _set("takes", language) | _set("helps", language) and language == "de":
        return 0.0, 4.0   # "baue ich" has its verb
    if language == "de" and b in _set("pronouns", language) and a not in _set("ands", language):
        return 10.0, 20.0   # "mag | ich"
    if a in _set("maybe", language) and two in _set("takes", language):
        return 0.0, 6.0   # "to show you" has its verb
    if a in _set("somebody", language):
        return 8.0, 18.0
    if a in _set("pronouns", language) or (two in _set("pronouns", language) and a in _set("between", language)):
        return 20.0, 28.0
    if b in _set("objects", language) and a not in _set("into", language) or b in _set("maybe", language) and a in _set("takes", language):
        return 24.0, 36.0
    if language == "en" and b == "it" and a.isalpha() and not any(a in _set(name, language) for name in ("ands", "asks", "between", "helps", "into", "pronouns")):
        return 14.0, 24.0   # "carry | it"
    if a in _set("helps", language):
        if b in _set("into", language):
            return 2.0, 16.0
        return (8.0, 12.0) if b in _set("articles", language) else (14.0, 24.0)
    known = b in _set("back", language) or b in _set("asks", language) or b in _set("helps", language) or b in _set("articles", language) or b in _set("pronouns", language) or joins
    if a in counts and not known and not a.isdigit():
        return 14.0, 26.0   # "one | thing", "forty | people"
    known = known or (b in counts and _bare(words[k + 1] if k + 1 < len(words) else "") in _set("back", language))   # "every single | one of them"
    if two in _set("articles", language) and language in BEFORE_NOUN and re.fullmatch(BEFORE_NOUN[language], a) and not known \
            and (language != "de" or words[k][:1].isupper()):
        return 22.0, 30.0
    if language != "de" and words[k - 1][:1].isupper() and words[k][:1].isupper() and k > 1 and not re.search(r"[.!?…]$", words[k - 2]) and a not in _set("articles", language):
        return 16.0, 30.0   # two parts of a name
    if b in _set("back", language):
        return 5.0, 28.0
    if a in _set("takes", language) and (b in _set("articles", language) or words[k][:1].isdigit() or words[k][:1] in "$€£"):
        return 4.0, 14.0
    if a in _set("into", language) and not joins:
        return 10.0, 14.0
    if b in _set("helps", language) and len(b) > 1 and b not in ("no", "se", "me", "te", "nos", "os", "le", "les", "lo", "ne", "non", "nicht", "let's"):
        return 0.0, 8.0   # who and what they do: "el queso bueno | era el otro"
    return 0.0, 0.0
