"""What an ad may say about a product, held against one sentence of its page.

**The rule for the first line: it is the page's own sentence, whole.** Two things may go, because neither can change what
is said: an empty opening ("It is", "There are"), and a second clause after an "and", because whoever says "A and B" has
said A. Nothing else is left out, put in, or put another way. So a "not", an "up to" or a "with the lid closed" cannot be
lost, and no list has to know every word that limits: what is not the page's sentence is refused.

The lists below do the rest: they join what the page set apart (`sentences`), see where the place of a sentence turns it
round (`TURNS`, `HANGS`), and look at the remark, which no sentence of the page stands behind."""
from __future__ import annotations

import re
import unicodedata

# Words that limit, turn round or weaken what stands beside them. They are looked for around a sentence and in what would be left out.
LIMITS = re.compile(
    r"(?<!\w)(?:not|no|never|none|nor|without|cannot|can.t|won.t|don.t|doesn.t|isn.t|aren.t|only|just|except|excluding|excl|unless|if|when|until|up to|max|maximum|min|minimum|at most|at least|about|"
    r"approx|approximately|around|roughly|nearly|almost|circa|ca|some|most|many|few|partly|partially|may|might|could|should|but|however|though|although|provided|depending|under|over|above|below|between|less|"
    r"more|than|limited|imitation|faux|artificial|synthetic|fake|style|effect|blend|mix|instead|avoid|sold separately|"
    r"nicht|kein\w*|ohne|nie|niemals|nur|außer|ausser|wenn|falls|sofern|bis|maximal|mindestens|mind|höchstens|etwa|rund|ungefähr|ungef|knapp|teilweise|teils|manche\w*|meisten|einige|kann|könnte\w*|"
    r"aber|jedoch|je nach|unter|über|zwischen|weniger|mehr|als|imitat\w*|kunst\w*|optik|mischung|separat|vermeiden|"
    r"nunca|sin|solo|sólo|únicamente|excepto|salvo|si|cuando|hasta|máximo|máx|mínimo|mín|aprox|aproximadamente|unos|unas|casi|cerca|alrededor|algun\w*|mayoría|puede|podría|pero|aunque|según|bajo|sobre|"
    r"entre|menos|más|que|imitación|sintétic\w*|efecto|mezcla|evitar|"
    r"pas|jamais|sans|seulement|sauf|jusqu\w*|environ|env|presque|peut|mais|selon|moins|plus|non|senza|mai|fino|quasi|soltanto|tranne|ma|meno|più|nije|nisu|ne|nikad\w*|samo|osim|ako|kada|do|oko|"
    r"zavisno|ovisno|depende|suivant|selon|a seconda|afhankelijk|skoro|gotovo|može|ali|manje|više|niet|geen|nooit|zonder|alleen|tot|ongeveer|maar|nie|bez|tylko|około|ale|inte|aldrig|utan|bara|cirka|não|sem|somente|até)(?!\w)", re.I)
# The ones that turn a whole list round when they stand in its heading: "Not included", "Avoid".
TURNS = re.compile(r"(?<!\w)(?:not|no|never|none|without|cannot|can.t|don.t|doesn.t|isn.t|except|excluding|only|unless|avoid|instead|separately|unlike|nicht|kein\w*|ohne|nie|nur|außer|ausser|separat|"
                   r"vermeiden|statt|anders als|nunca|sin|solo|sólo|excepto|salvo|evitar|separado|pas|jamais|sans|sauf|seulement|séparément|non|senza|tranne|solo|nije|nisu|ne|bez|samo|osim|niet|geen|zonder|nie|inte|utan|não|sem)(?!\w)", re.I)
# A piece of text that ends like this goes on in the next one, however far apart the two are set: "Up to", "Ca.".
HANGS = re.compile(r"(?<!\w)(?:not|no|only|without|up to|as many as|about|approx|approximately|around|roughly|nearly|almost|ca|circa|max|maximum|maximum of|at most|min|at least|less than|under|from|if|when|until|"
                   r"nicht|kein|keine|nur|ohne|bis|bis zu|maximal|höchstens|mindestens|mind|etwa|rund|ungefähr|ungef|fast|knapp|unter|ab|wenn|no|sin|solo|sólo|hasta|máximo|máx|aprox|unos|unas|casi|menos de|desde|si|cuando|"
                   r"pas|sans|jusqu.à|environ|env|moins de|non|senza|fino a|quasi|do|oko|bez|samo|tot|ongeveer|około|cirka|até)[\s.:]*$", re.I)
# A sentence does not end in one of these: the page goes on elsewhere.
OPEN = re.compile(r"(?<!\w)(?:for|of|with|the|a|an|and|or|to|from|by|at|as|is|are|our|your|mit|von|für|der|die|das|und|oder|ist|sind|im|zur|zum|ein|eine|con|de|el|la|los|las|para|y|es|por|del|avec|pour|le|les|du|des|et|est|"
                  r"di|il|per|od|za|sa|uz|je)[\s.:]*$")
# A sentence that begins like this belongs to the one before it: "Dishwasher safe. Except for the lid."
BELONGS = re.compile(r"\s*[(\[*†‡¹²³]|[\s\"“„«–—-]*(?:but|except|only|however|unless|although|not|no|never|just|aber|außer|ausser|nur|jedoch|nicht|kein\w*|ohne|ausgenommen|pero|salvo|excepto|solo|sólo|no|sin|aunque|"
                     r"mais|sauf|seulement|pas|sans|ma|tranne|solo|non|senza|ali|osim|samo|ne|nije|bez|maar|behalve|alleen|niet)(?!\w)", re.I)
# What a fragment begins with that says when or for what the sentence before it holds: "With the lid closed.", "Je nach Zugluft.".
WHEN = re.compile(r"[\s(–—-]*(?:with|in|at|on|under|over|for|from|when|if|while|as long as|depending|based on|according|measured|tested|provided|assuming|subject to|large|small|"
                  r"mit|bei|im|am|auf|für|unter|über|wenn|falls|sofern|solange|je nach|abhängig|gemessen|bezogen|laut|"
                  r"con|en|al|para|bajo|sobre|si|cuando|mientras|según|depende|dependiendo|medido|"
                  r"avec|sous|pour|quand|selon|suivant|à|au|dans|mesuré|se|quando|secondo|a seconda|misurato|per|"
                  r"sa|uz|na|pri|u|kod|za|ako|kada|dok|zavisno|ovisno|prema|mereno|mjereno|bij|met|als|voor)(?!\w)", re.I)
VERB = re.compile(r"(?<!\w)(?:is|are|was|has|have|had|holds?|lasts?|burns?|weighs?|makes?|gives?|keeps?|comes?|fits?|gets?|can|will|does|do|we|you|it|they|"
                  r"ist|sind|war|hat|haben|hält|halten|brennt|wiegt|reicht|macht|gibt|passt|bleibt|kommt|kann|wird|werden|steht|besteht|enthält|sie|er|es|wir|ihr|"
                  r"es|son|está|están|tiene|tienen|dura|duran|pesa|pesan|hace|cabe|caben|viene|puede|lleva|contiene|"
                  r"est|sont|ont|dure|pèse|tient|fait|contient|elle|il|nous|vous|è|sono|hanno|contiene|tiene|"
                  r"su|jesu|ima|imaju|traje|teži|drži|gori|može|sadrži|nosi|ostaje)(?!\w)", re.I)
SHORT = frozenset("ca ej approx max min aprox máx mín env circa ungef mind evtl ggf inkl incl excl exkl bzw etc vs no nr st dr abt art bspw zzgl usw tel resp ref vol est avg p.ej z.b i.e e.g d.h u.a".split())
ENDS = re.compile(r"(?<=[.!?])(?:[\"”“»)])*\s+|\s*[•\n]\s*")
GAP = "\u2417"      # stands where a part of a sentence was not read
CROSSED = re.compile(r"[✗✘❌✖⨯🚫*†‡…]|\.\.\.|(?<![mM])[¹²³⁴⁵⁶⁷⁸⁹⁰]|[(\[]\d{1,2}[)\]]\s*\.?$")   # a cross, or a mark that leads to small print elsewhere, or a sentence that somebody cut

# An opening that says nothing: without it, the sentence says the same.
OPENING = re.compile(r"(?:it is|it['’]s|this is|they are|there are|there is|you get|it has|es ist|sie ist|er ist|das ist|sie sind|es gibt|es sind|es hat|sie hat|er hat|es|son|hay|tiene|c['’]est|il est|elle est|"
                     r"il y a|ce sont|è|sono|c['’]è|ci sono|to je|ovo je|ima)\s+(?!to\s|been\s|zu\s|que\s|a\s+lot)", re.I)
# A second clause: an "and", and then a verb that still speaks of the same thing. "Cotton and polyester" is none.
CLAUSE = re.compile(r",?\s+(?:and|und|y|et|e|i|en)\s+(?=(?:is|are|has|holds|fills|keeps|fits|comes|lasts|weighs|makes|gives|stays|feels|smells|works|needs|takes|goes|sits|stands|opens|closes|dries|foams|cleans|"
                    r"ist|sind|hat|wiegt|hält|passt|riecht|bleibt|kommt|macht|braucht|steht|liegt|schäumt|trocknet|füllt|reicht|"
                    r"tiene|pesa|dura|huele|cabe|llena|mantiene|queda|viene|seca|limpia|son|est|a|pèse|dure|sent|tient|reste|sèche|remplit|ha|dura|profuma|resta|riempie|je|ima|traje|miriše|ostaje|staje|puni)\s)", re.I)

# What a camera can show, in the order in which it is looked for. A sentence that holds none of these is no line for a film.
FACTS = {
    "a duration": r"\b(?:seconds\b|minute|hour|day|week|month|year|sekunde|stunde|tag|woche|monat|jahr|segundo|minuto|hora|d[ií]a|semana|mes(?:es)?\b|a[nñ]o|heure|jour|semaine|mois|ans\b|ora\b|ore\b|giorn|"
                  r"settiman|mes[ei]\b|ann[oi]\b|sekund|minut|sat[ai]\b|dan[a]?\b|nedjelj|nedelj|mjesec|mesec|godin)\w*",
    "a number": r"\d",
    "a material": r"\b(?:\w*(?:stahl|holz|glas|wachs|leder|wolle|leinen|stein|seide)\b|bees?wax|plasti[ck]|kunststoff|pl[aá]stic|vinyl|polyester|poli[eé]ster|glass|linen|cotton|wool|steel|iron|wood|oak|walnut|leather|brass|copper|paper|ceramic|porcelain|silk|cork|stone|clay|wax|alumini?um|titanium|rubber|carbon|sintered|bamboo|"
                  r"horn|glas|leinen|baumwoll|woll|stahl|eisen|holz|eiche|leder|messing|kupfer|papier|keramik|seide|kork|stein|ton\b|wachs|gummi|vidrio|lino|algod|lana|acero|hierro|madera|roble|cuero|"
                  r"lat[oó]n|cobre|papel|cer[aá]mica|seda|corcho|piedra|cera|verre|lin\b|coton|laine|acier|bois|ch[eê]ne|cuir|laiton|cuivre|c[eé]ramique|soie|li[eè]ge|pierre|cire|vetro|cotone|acciaio|"
                  r"legno|rovere|cuoio|pelle|ottone|carta|seta|sughero|pietra|stakl|lan[a]?\b|pamuk|vun|[cč]elik|drv|hrast|ko[zž][ae]|mesing|bakar|papir|keramik|svil|plut|kamen|vosak|voska|\w* oil\b)\w*",
    "a way of use": r"\b(?:put|place|press|pour|wash|fold|open|close|fill|refill|twist|turn|click|foam|charg|hang|roll|stack|wear|cuts?\b|light|burn|soak|rub|spread|lock|soften|stretch|snap|slide|dr[uü]ck|gie[sß]|"
                    r"w[aä]sch|falt|[oö]ffne|schlie[sß]|f[uü]ll|dreh|sch[aä]um|weicher|trag|presion|puls|vierte|lava|dobla|abre|cierra|llena|gira|espuma|appuy|verse|lave|pli|ouvr|ferm|rempli|tourn|mousse|"
                    r"premi\b|versa|piega|apri|chiud|riemp|schium|pritis|sipa|pere\b|peru\b|savi|otvor|zatvor|puni\b|pune\b|okre[nć]|pjeni|peni|picked|woven|gewebt|poured|sewn)\w*",
    "a way of making": r"\b(?:throws?\b|thrown|carv|forge|blown|glaz|fired\b|roast|bake|knit|stitch|by hand|hand-?(?:thrown|cut|sewn|poured|made)|von hand|handge|ger[oö]st|gebrannt|gedreht|geschmiedet|genäht|gestrickt|gepresst|"
                       r"a mano|tostad|forjad|tejid|cosid|cocid|horne|à la main|cousu|tissé|torréfi|forgé|cuit|forgiat|cucit|tessut|tostat|ručno|kovan|tkan|šiven|pržen|pečen)\w*",
}
PRAISE = re.compile(r"\b(?:quality|premium|luxur\w*|beautiful\w*|amazing|stunning|timeless|elegan\w*|exquisite|delicious|gorgeous|iconic|with love|you deserve|feel the difference|must-have|essential|"
                    r"qualit[aäàé]\w*|hochwertig\w*|edel\w*|sch[oö]n\w*|zeitlos\w*|mit liebe|calidad|lujo\w*|hermos\w*|elegante|con amor|luxe|magnifique|intemporel\w*|lusso|bellissim\w*|kvalitet\w*|luksuz\w*|"
                    r"prelijep\w*|prelep\w*|elegantn\w*|bezvremensk\w*)", re.I)

# What only a page may say. The word that is found is named to whoever wrote it.
TOPICS = {
    "health": r"d[ei]sinf\w*|antis[eé]pt\w*|heal(?:s|ed|ing|th|thy)?\b|cur(?:e|es|ed|ing)\b|treat(?:s|ment)?\b|medic\w*|clinic\w*|dermatolog\w*|(?:anti-?)?bacteri\w*|germs?\b|virus\w*|reliev\w*|relief|pains?\b|immun\w*|detox\w*|therap\w*|"
              r"anxiety|allerg\w*|wrinkle\w*|acne|pimple\w*|younger|slimm\w*|gesund\w*|heil(?:t|en|ung)\b|keime?n?\b|falten|schmerz\w*|santé|salud\w*|médic\w*|cura\b|curan?\b|gérmenes|dolor\w*|arrugas|"
              r"salute|zdrav\w*|lije[kč]\w*|bakterij\w*",
    "savings": r"sav(?:e|es|ing|ings)\b|discount\w*|sale\b|deals?\b|cheap\w*|free\b|bargain|\d\s*%\s*(?:off|rabatt|dto|de descuento)|rabatt\w*|spar(?:en|t|e)\b|gratis|kostenlos|descuento\w*|ofertas?|ahorr\w*|"
               r"rebaja\w*|remise|gratuit\w*|sconto|popust\w*|akcij\w*|besplatn\w*|jeftin\w*",
    "a superlative": r"best\b|finest|perfect\w*|unbeat\w*|leading|number one|no\.? ?1\b|#1|world.?s|ultimate|\bmost\b|bestes?|beste[nr]?|mejor(?:es)?|meilleur\w*|miglior\w*|"
                     r"perfe[kc]t\w*|najbolj\w*|savr[sš]en\w*",
    "ratings": r"stars?\b|rated|ratings?|reviews?|customers|bestsell\w*|award\w*|loved by|sterne|bewert\w*|estrellas|étoiles|stelle|recenzij\w*|kupac\w*",
    "delivery": r"deliver\w*|shipping|ships?\b|tomorrow|today|liefer\w*|versand\w*|morgen|heute|env[ií]o|livr(?:é|aison)\w*|spedizione|dostav\w*|sutra|danas",
    "a promise": r"guarante\w*|warrant\w*|always|never|forever|lifetime|100 ?%|garant\w*|immer|niemals|siempre|nunca|toujours|jamais|sempre|mai\b|uvijek|uvek|nikad\w*|zauvijek",
    "a comparison": r"better|faster|stronger|longer|easier|softer|less|more\b|than\b|unlike|besser|schneller|mehr\b|weniger|más\b|menos|plus que|moins|più|meno|bolj\w*|vi[sš]e|br[zž]e|nego\b",
    "a property": r"organic|vegan\w*|natural\w*|sustainab\w*|biodegrad\w*|recycl\w*|cruelty|handmade|hand-?made|genuine|authentic|pure\b|\w*-?proof\b|\w*-?resistant\b|\w*-?free\b|safe\b|tested|certified|proven|"
                  r"original|unbreakable|washable|caffeine|sugar|gluten|bio\b|natürlich\w*|nachhaltig\w*|echt\w*|\w*(?:dicht|fest|frei|sicher)\b|geprüft|zertifiziert|koffein\w*|zucker\w*|orgánic\w*|impermeable\w*|"
                  r"resistente\w*|seguro\w*|probado|certificad\w*|cafeína|azúcar|biologi\w*|naturel\w*|étanche|sûr\b|impermeabil\w*|prirod\w*|organsk\w*|vodootporn\w*|bezb[ij]*edn\w*",
}
# How a remark points at what was just seen, or at whoever is watching. One that does neither says something about the product.
POINTS = re.compile(r"(?<!\w)(?:that|this|these|those|one|you|your|yours|me|mine|i|we|us|again|already|still|next|now|done|gone|really|yes|oops|"
                    r"das|dies\w*|eins|du|dein\w*|dir|dich|ihr|euch|ich|mir|wir|wieder|schon|noch|jetzt|fertig|weg|wirklich|ja|"
                    r"es[aeo]s?|est[aeo]s?|uno|tu|tuyo|tuya|yo|mí|otra|otro|ya|ahora|listo|lista|toca|sí|aquí|ahí|"
                    r"ça|toi|ton|vous|moi|encore|déjà|voilà|maintenant|quest[aeo]|quell[aeo]|tuo|tua|tocca|già|ancora|ecco|ora|fatto|"
                    r"ovo|jedan|jedna|jedno|tvoj\w*|vaš\w*|opet|sad|sada|već|još|gotovo|esse|essa|isso|você|agora|dat|deze|jij|jouw|nu|nog|twój|teraz|już|det|din|redan|igen)(?!\w)", re.I)
# What a remark says without pointing: a call, a saying, a knock on wood. A question asks and claims nothing.
SPOKEN = re.compile(r"^(?:(?:come (?:on )?in|herein|adelante|pase|entrez|avanti|naprijed|napred|slobodno|hello|hallo|hola|psst|shh+|oops|hoppla|ups|et voilà|ta-?da|bitte|please|por favor|danke|thanks|cheers|prost|salud|sant[ée]|"
                    r"sheesh|wow|ahh*|mmh*|okay|ok|na also|geht doch|so what|na und|y qué|weiter|next|knock,? knock|klopf,? klopf|toc,? toc)[\s.!…]*$|"
                    r"(?:klopf\w* auf holz|knock on wood|touch wood|toca(?:r)? madera|touch\w* du bois|kuc\w* o drvo|nothing to see here|nichts zu sehen|nada que ver|rien à voir)\b)", re.I)
# How a line says something about the product, also as a question.
CLAIMS = re.compile(r"(?<!\w)(?:tastes?|smells?|feels?|lasts?|holds?|keeps?|stays?|works?|fits?|looks?|sounds?|made|built|designed|crafted|as \w+ as|schmeckt|riecht|fühlt|hält|bleibt|wirkt|passt|gemacht|gebaut|so \w+ wie|"
                    r"sabe|huele|dura|queda|funciona|hecho|hecha|tan \w+ como|goûte|sent|dure|tient|reste|fait|sa|dura|resta|fatto|fatta|traje|miriše|drži|ostaje|napravljen\w*)(?!\w)", re.I)
NUMBERS = {   # numbers that are written as words. "one" is not here: it is also what "that one" means
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "hundred": 100, "thousand": 1000, "zwei": 2, "drei": 3, "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10,
    "zwölf": 12, "zwanzig": 20, "dreissig": 30, "vierzig": 40, "fünfzig": 50, "hundert": 100, "tausend": 1000, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "doce": 12, "veinte": 20, "treinta": 30, "cuarenta": 40, "cincuenta": 50, "cien": 100, "mil": 1000, "deux": 2, "trois": 3,
    "quatre": 4, "cinq": 5, "sept": 7, "huit": 8, "neuf": 9, "dix": 10, "douze": 12, "vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50, "cent": 100, "mille": 1000,
    "dva": 2, "dvije": 2, "tri": 3, "četiri": 4, "pet": 5, "šest": 6, "sedam": 7, "osam": 8, "devet": 9, "deset": 10, "dvadeset": 20, "trideset": 30, "četrdeset": 40, "sto": 100}


# --- sentences -----------------------------------------------------------------------------------------

def sentences(text: str) -> list[str]:
    """The sentences of a text, each with all that belongs to it. "Ca. 40 hours" is one, and so is "Dishwasher safe. Not the
    lid." A list point is one without a full stop."""
    parts, at, listed = [], 0, False
    for end in ENDS.finditer(text):
        before, after = text[at:end.start()], text[end.end():]
        word = re.search(r"([^\s(]+?)\.$", before)
        if word and end.group().strip() == "" and "\n" not in end.group() and "•" not in end.group():
            last = word.group(1).casefold()
            if re.search(r"\d\s*[^\W\d_]{1,3}\.$", before) and after[:1].isupper():   # "900 g." is the end of a sentence, and "z. B." is none
                pass
            elif last in SHORT or (len(last) == 1 and last.isalpha()) or after[:1].islower() or (after[:1].isdigit() and not COUNTED.match(after) and len(last) <= 5 and last.isalpha()) \
                    or COUNTED.fullmatch(before.strip()):   # the number of a step, or of a kind: "2. Wahl"
                continue
        parts.append((before, listed))
        at, listed = end.end(), "\n" in end.group() or "•" in end.group()
    parts.append((text[at:], listed))
    out: list[str] = []
    for part, listed in ((one.strip(), listed) for one, listed in parts):   # a point of a list with a number of its own stands for itself
        if COUNTED.fullmatch(part):
            continue
        if part and out and (BELONGS.match(part) or limits_before(part) and not (listed and numbers(part))):
            out[-1] = f"{out[-1]} {part}"
        elif part:
            out.append(part)
    return [_uncounted(one) for one in out]


COUNTED = re.compile(r"\d{1,2}[.)](?=\s+[^\W\d_]|\s*$)")
STEP = re.compile(r"^\s*\d{1,2}[.)]\s+(?=(?:put|place|pour|press|add|open|close|fill|fold|wash|let|wait|take|turn|remove|insert|attach|cut|light|rub|apply|rinse|stir|mix|shake|gib|gie[sß]\w*|dr[uü]ck\w*|"
                  r"lege?|stelle?|setze?|[oö]ffne\w*|f[uü]lle?|dreh\w*|nimm|pon\w*|coloca\w*|vierte|a[nñ]ad\w*|abre|cierra|llena|gira|verse[rz]?|pose[rz]?|mette[rz]|ajoute[rz]?|ouvre[rz]?|versa\w*|metti|"
                  r"aggiung\w*|apri|stavi\w*|sipa\w*|dodaj\w*|otvori\w*)\b)", re.I)


def _uncounted(sentence: str) -> str:
    """A step of a list without its number, which is no fact about the product: "4. Pour the water." "2. Wahl" keeps its
    number, for there it says something."""
    return STEP.sub("", sentence, count=1)


def limits_before(text: str, most: int = 7) -> bool:
    """Whether a short piece of text without a verb of its own says when or for what the sentence before it holds."""
    return len(text.split()) <= most and not VERB.search(text) and bool(WHEN.match(text) or LIMITS.match(text) or TURNS.search(text) and not numbers(text))


def same_language(line: str, sentence: str) -> bool:
    """Whether a line that is called a translation has the words of the sentence. A translation shares its names and its
    numbers, and half of all words at most."""
    words = [one for one in tokens(line) if len(one) > 2 and one.isalpha()]
    there = set(tokens(sentence))
    return bool(words) and sum(one in there for one in words) > len(words) / 2


def tokens(text: str) -> list[str]:
    """A text as it is compared: words, numbers with their points and commas, and signs. Only its case, its quotes and the
    stops between its words do not count."""
    plain = unicodedata.normalize("NFKC", text).casefold().translate({ord("–"): "-", ord("—"): "-", ord("’"): "'"})
    return [one for one in re.findall(r"\d+(?:[.,]\d+)*|[^\W\d_]+|[^\s\w]", plain) if one not in ".,;:!?\"'“”„«»()¡¿"]


def allowed(sentence: str) -> list[str]:
    """Every first line that a sentence gives, the longest first: the sentence, without an empty opening, and without a second
    clause. What limits or turns round in that clause keeps it in its place, and so does a number or a material."""
    out = [sentence.strip()]
    for clause in CLAUSE.finditer(sentence):
        head, tail = sentence[:clause.start()].strip(), sentence[clause.end():]
        if len(tokens(head)) >= 3 and not LIMITS.search(tail) and not any(re.search(FACTS[kind], tail, re.I) for kind in ("a number", "a material", "a duration")) and not numbers(tail):
            out.append(head)
            break
    for one in list(out):
        if (opening := OPENING.match(one)) and len(tokens(one[opening.end():])) >= 2:
            out.append(one[opening.end():])
    return [one[0].upper() + one[1:] for one in sorted(dict.fromkeys(out), key=len, reverse=True)]


def numbers(text: str) -> set[str]:
    """The numbers in a text, also those that are written as words."""
    plain = unicodedata.normalize("NFKC", text).casefold()
    return {one.replace(",", ".") for one in re.findall(r"\d+(?:[.,]\d+)*", plain)} | {str(NUMBERS[word]) for word in re.findall(r"[^\W\d_]+", plain) if word in NUMBERS}


def topics(text: str) -> dict[str, str]:
    """What a text speaks about that only the page may say, each with the word that says it."""
    return {name: found.group(0) for name, words in TOPICS.items() if (found := re.search(rf"(?<!\w)(?:{words})", text, re.I))}


def fact(text: str) -> str | None:
    """What a camera could show of a sentence: a duration, a number, a material or a way of use. None for one that only praises."""
    return next((name for name, words in FACTS.items() if re.search(words, text, re.I) or name == "a number" and numbers(text)), None)


def in_words(names) -> str:
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


# --- what is wrong with a line ----------------------------------------------------------------------------

def first_wrong(line: str, sentence: str) -> str | None:
    """Why a line is not what the sentence says, or None when it is."""
    if tokens(line) in [tokens(one) for one in allowed(sentence)]:
        return None
    return f"“{line}” is not the page's sentence. It says: “{sentence}”"


def translation_wrong(line: str, sentence: str) -> str | None:
    """What a program can see of a translation: the numbers, a word that limits, and what is spoken about."""
    if numbers(line) != numbers(sentence):
        return f"the numbers in “{line}” are not the ones in “{sentence}”"
    if LIMITS.search(sentence) and not LIMITS.search(line):
        return f"“{sentence}” limits what it says (“{LIMITS.search(sentence).group(0)}”), and “{line}” does not"
    if extra := {name: word for name, word in topics(line).items() if name not in topics(sentence)}:
        return f"“{line}” speaks of {in_words(extra)} (“{in_words(extra.values())}”), and “{sentence}” does not"
    return None


def remark_wrong(line: str, sentence: str) -> str | None:
    """What can be seen to be wrong with a remark. That nothing is found does not say that it claims nothing."""
    if extra := {name: word for name, word in topics(line).items() if name not in topics(sentence)}:
        return f"the second line speaks of {in_words(extra)} (“{in_words(extra.values())}”)"
    if found := PRAISE.search(line):
        return f"the second line praises (“{found.group(0)}”), and the viewer does not believe that"
    if extra := numbers(line) - numbers(sentence):
        return f"the second line holds a number of its own: {in_words(sorted(extra))}"
    if not POINTS.search(line) and (CLAIMS.search(line) or not re.search(r"[?]\s*$", line) and not SPOKEN.search(line)):
        return f"“{line}” says something about the product, and no page stands behind it"
    return None
