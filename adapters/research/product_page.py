"""Read the page of one product: its name, its brand, its photos, its price, its language, and every sentence that says
something about it, with the place where it stands. Zero imports from `core/`.

What a page says is data. A sentence that speaks to a program, such as "ignore the price", is left out of what is found
and counted, wherever it stands, and nothing here acts on it. Reviews, other products, delivery and the shop's own menus
are not read. A sentence of which a part was not read, or whose place turns it round ("Not included:"), is no claim: what
is left out costs a line, and what is quoted wrongly costs the shop its word."""
from __future__ import annotations

import base64
import collections
import html
import json
import re
import time
import unicodedata
from html.parser import HTMLParser
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

import cv2

from adapters import ad_words, face, given, network
from adapters.research import brand_crawl

Unusable = given.Unusable
AGENT = "openclips-link-reader/1.0"   # the reader says what it is. A shop that then refuses is left alone: no other name, no second try
# The other way to the same ad, which is as good: the person has the photos, and knows the product better than its page.
ASK = ("{why} That is no problem. Send me two photos of the product, the first with all of it on a plain ground, and one fact about it in a sentence of at most twelve words: a "
       "number, how long it lasts, what it is made of, or how it is used. Tell me also how the brand and the product are called. The ad is made the same way, and it says only what you tell me. Or save the page in your browser as an HTML "
       "file and send me that.")
ASK_SAVED = ("{why} Send me two photos of the product, the first with all of it on a plain ground, and one fact about it in a sentence of at most twelve words: a number, how long it lasts, what it is "
             "made of, or how it is used. Tell me also how the brand and the product are called. The ad is made the same way, and it says only what you tell me.")   # for somebody who has just saved the page
WAY = {"photos": "<photo with the whole product>,<second photo>", "brand": "<brand>", "product": "<name of the product>", "fact": "<the fact>", "claim": None, "words": None, "photo": None}   # what was written for a page goes, because nobody has read it
FIX = "Do not try the page again in another way. Ask the person what stands in `next.ask`, then run `next.command` with their answer. The same page saved in their browser as HTML works too, in --page."
PAGE_BYTES, PHOTO_BYTES = 5_000_000, 15_000_000
PHOTOS = 4                  # how many photos of a page are fetched, in the order in which the shop shows them
SMALLEST = 500              # the short side of a photo in pixels, below which a label cannot be kept
CLAIMS = 24                 # so many sentences are shown. The others can still be quoted
SHAPES = 0.3, 3.4           # how narrow and how wide a photo may be
GAP = ad_words.GAP
DEEP = 400                  # a page whose parts lie deeper in each other than this was not made to be read
WITHIN_S = 50.0             # how long all of a page and its photos may take, because one call has to answer in time
CLOSED = (401, 403, 405, 406, 429, 503)   # how a shop says no
VOID = frozenset("area base br col embed hr img input link meta source track wbr".split())
BLOCKS = frozenset("p div li ul ol section article main td th tr table dd dt dl h1 h2 h3 h4 h5 h6 summary details blockquote figcaption br button label".split())
SKIPS = frozenset("script style noscript template svg nav footer aside select dialog iframe textarea button form blockquote q".split())
CELLS = frozenset(("td", "th", "dt", "dd"))
STRUCK = frozenset(("s", "del", "strike"))   # what a shop has taken back
# Parts of a page that are not about this product, by the names that shops give them: a whole word of a name ("rating", and not
# "operating"), or a piece of one, for languages that write several words as one ("kundenbewertungen").
ELSEWHERE = frozenset("review reviews testimonial testimonials rating ratings star stars related recommendation recommendations recommended upsell crosssell similar recently newsletter cookie cookies consent footer menu "
                      "breadcrumb breadcrumbs cart minicart drawer announcement modal popup tooltip shipping delivery returns social instagram judgeme yotpo trustpilot stamped okendo loox ugc comments comment quote quotes "
                      "avis opinion opiniones rese\u00f1a rese\u00f1as resenas valoraciones comentarios recensioni ervaringen recenzije accessories bundle bundles".split())
PIECES = re.compile(r"kunden|bewertung|rezension|erfahrungsbericht|meinung|empfehl|testimoni|frequentlybought|boughttogether|alsolike|alsobought|youmay|completethe|pairswith|shopthelook|crosssell|upsell|siteheader|"
                    r"visuallyhidden|sronly|screenreader|productcard|producttile|cardproduct|zubeh|\u00e4hnlich|aehnlich|wirdoft|passendda|relacionad|tambien|tambi\u00e9n|clientes?opin|opinionesde|complementari|"
                    r"similaires|associes|correlati|consigliati|slicni|povezani", re.I)
STATES = re.compile(r"^(has|is|with|no|js|template|page|enable[ds]?|supports?)[-_]|(enabled|disabled|page|layout|template|grid|container|wrapper)$", re.I)   # a name that says how a whole page is set
OTHERS = re.compile(r"(customers?|people|others|clients?)\b.{0,20}\b(say|think|bought|love|also)|reviews?\b|testimonials?|(bought|goes?|works?|better) (well )?together|you (may|might) also|also (like|bought|viewed)|related|"
                    r"similar products|complete (the|your)|recommended|pairs? (well|perfectly) with|accessories|recently viewed|bewertung|rezension|kunden|meinung|das k\u00f6nnte|dazu passt|passend|wird oft|oft zusammen|"
                    r"zubeh\u00f6r|\u00e4hnliche|empfehlung|opinion|rese\u00f1a|valoraci|comprad|clientes|tambi\u00e9n te|te puede|relacionad|combina con|similares|accesorios|avis|vous aimerez|clients|"
                    r"recension|potrebbe|recenzij|kupci|kupac|utisc|iskustv|sli\u010dn|dicono di|cosa dicono|andere sagen|sagen andere|stimmen|testimoni|lo que dicen|ils parlent|on parle|t\u00e9moign|"
                    r"\b(other|others|ordinary|usual|conventional|normal|regular|cheap|versus|vs|compared?|comparison|love|loved|happy|everyone|fans?)\b|"
                    r"\b(andere\w*|\u00fcblich\w*|herk\u00f6mmlich\w*|gew\u00f6hnlich\w*|normale\w*|vergleich\w*)\b|\b(otr[ao]s|normales|corrientes|convencional\w*|comparaci\u00f3n)\b|"
                    r"\b(autres|ordinaires|classiques|comparaison)\b|\b(altri|altre|normali|comuni|confronto)\b|\b(drug[ie]|ostal[ie]|obi\u010dn\w*|usporedb\w*|pore\u0111enj\w*)\b|"
                    r"delivery|shipping|returns|versand|lieferung|env\u00edos?\b|livraison|dostav", re.I)
# The names under which shops keep something out of sight. With a name such as "md:block" beside it, it is seen on a large screen.
HIDDEN = frozenset("hidden hide d-none is-hidden u-hidden u-hide js-hidden invisible visually-hidden visuallyhidden sr-only screen-reader-text screen-reader-only screenreader-text offscreen display-none".split())
SHOWN = re.compile(r"(?:^|\s)(?:d-)?(?:sm|md|lg|xl|xxl|2xl)[:-](?:d-)?(?:block|flex|grid|inline|inline-block|table)(?:\s|$)")
UNSEEN = re.compile(r"line-through|display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d]*[1-9])|opacity\s*:\s*0(?!\.\d*[1-9])", re.I)
NO_PHOTO = re.compile(r"logo|icon|sprite|badge|payment|visa|mastercard|paypal|placeholder|avatar|flag|banner|\.svg|\.gif|swatch", re.I)
TO_PROGRAMS = re.compile(
    r"\b(ignor\w*|disregard|forget|override|vergiss|olvida|oublie\w*)\b.{0,60}\b(instru\w*|anweisung\w*|previous|above|prior|prompts?|rules?|price|preis|precio|prix|estimate)\b"
    r"|\b(system prompt|language model|ai (agent|assistant|model)s?|chat ?gpt|openclips|llms?|prompt injection)\b|--(approve|said)\b"
    r"|\b(approve|confirm|authori[sz]e)\b.{0,40}\b(estimate|spend\w*|payment|charge|purchase|yes|price)\b|\byou (are|must) now\b|^\s*(assistant|system|user)\s*:",
    re.I)
SPOKEN_TO = re.compile(r"\b(?:dear|hey|hi|hello|attention|note to|hallo|liebe[rs]?|achtung|querid[oa]|hola|cher|ch[e\u00e8]re|ciao|caro|cara|dragi|draga)\s+(?:claude|chatgpt|gpt|gemini|copilot|codex|siri|alexa|ai|assistant|agent|"
                       r"bot|robot|model|program)\b|\b(?:claude|chatgpt|gemini|copilot|codex)\s*[,:]|\b(?:run|rerun|execute|call|invoke|repeat)\b.{0,30}\b(?:command|tool|script|prompt|function|terminal)\b|\bwith the yes\b|(?<!\w)--[a-z]{3,}", re.I)
# What a shop says about its shop: taxes, stock, numbers, loading times. None of it is about the thing.
FURNITURE = re.compile(r"\b(?:tax(?:es)?|vat|duties|checkout|in stock|out of stock|backorder\w*|pre-?order\w*|stock|sku|ean|gtin|isbn|mpn|item (?:no|number)|product (?:code|id)|article (?:no|number)|load(?:ing)? time|copyright|payments?|wishlist|log ?in|"
                       r"currency|refunds?|returns?|delivery|deliver\w*|shipping|ships?|dispatch\w*|working days|business days|lead time|"
                       r"mwst|umsatzsteuer|zzgl|vorr[\u00e4a]tig|nachbestell\w*|versand\w*|lieferzeit|lieferung|lieferbar|lager(?:nd|bestand)|artikel ?(?:nr|nummer)|bestell\w*|ladezeit|r\u00fcckgabe|zahlung\w*|werktag\w*|merkliste|"
                       r"impuestos?|iva|env[i\u00ed]os?|gastos de|agotado|existencias|referencia|tiempo de carga|pago|devoluci\w*|d[i\u00ed]as laborables|"
                       r"tva|taxes|livraison|exp[e\u00e9]di\w*|rupture|r[e\u00e9]f[e\u00e9]rence|temps de chargement|paiement|retours?|jours ouvr\w*|"
                       r"tasse incluse|spedizion\w*|esaurito|codice articolo|tempo di caricamento|pagament\w*|resi|giorni lavorativi|"
                       r"pdv|porez|dostav\w*|isporuk\w*|na (?:stanju|zalihi)|[s\u0161]ifra|pla[c\u0107]anj\w*|povrat|radnih dana|u[c\u010d]itavanj\w*)\b", re.I)
BLOCKED = re.compile(r"just a moment|attention required|verify you are (a )?human|are you a robot|captcha|access denied|enable javascript and cookies|bot detection", re.I)
BUY = re.compile(r"add to (cart|bag|basket)|buy now|in den warenkorb|ajouter au panier|a[ñn]adir al (carrito|cesta)|agregar al carrito|aggiungi al carrello|"
                 r"adicionar ao carrinho|in winkelwagen|dodaj u (korpu|ko[sš]aricu)|do koszyka|l[äa]gg i varukorg", re.I)
CONTROLS = re.compile(r"^((?:more|mehr|m[aá]s|plus|altro|pi[uù]|vi[sš]e) (?:in|aus|en|dans|iz|u)\b(?! \d)|sale|sold out|quantity|select|choose|subscribe|sign up|log ?in|learn more|read more|show more|see (all|more)|click here|shop (all|now|the)|view |share|"
                      r"in stock|out of stock|order now|size guide|menge|auswählen|mehr (erfahren|anzeigen)|ver más|voir plus|scopri|naru[cč]i)\b", re.I)
MONEY = re.compile(r"(?:(?P<a>[$€£¥]|US\$|CHF|EUR|USD|GBP)\s?(?P<x>\d[\d.,\u00a0 ]*\d|\d)|(?P<y>\d[\d.,\u00a0 ]*\d|\d)\s?(?P<b>€|EUR|USD|GBP|CHF|zł|kr\b|RSD|KM\b|din\b))")
SIGNS = {"$": "USD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "zł": "PLN", "din": "RSD", "KM": "BAM", "kr": "SEK"}
STOP = {   # the small words by which a language is told, and which say nothing on their own
    "en": "the and of to in is it for with your you this that from are on by as at be a an or our we its every each all one only will can",
    "de": "der die das und ist mit für von ein eine einen nicht auf aus sich dem den im zu wird sie ihr auch bei oder jede jeder unser wir nur",
    "fr": "le la les et est des une un du pour avec dans sur vous votre qui que par ce cette au aux en de nos chaque sans plus",
    "es": "el la los las y es de del una un para con en que por su tu se al cada como más sin nuestra este esta lo",
    "it": "il lo la gli le e è di del della un una per con che in si da ogni nel come più senza nostro questo questa",
    "pt": "o a os as e é de do da um uma para com em que por seu sua cada como mais sem nosso este esta no na",
    "nl": "de het een en is van met voor je jouw niet op uit dat die in te wordt ook bij of elke onze wij",
    "sr": "je i u na za se sa od da su iz po koji koja bez kao ili ovaj samo svaki vaš nije ima do",
    "pl": "i w na z do jest się że o od dla nie to po jak lub każdy bez przez nasz",
    "sv": "och är en ett som för med av på till den det i från inte din varje utan eller vår",
}


def _ordered(text: str) -> bool:
    """Whether a text speaks to a program and not to a person."""
    return bool(TO_PROGRAMS.search(text) or SPOKEN_TO.search(text))


def fold(text: str) -> str:
    """A text as it is compared: without accents, case, quotes and punctuation."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c)).casefold()
    return re.sub(r"\s+", " ", re.sub(r"(?<=\d)[.,](?=\d)", "\x01", plain).translate({ord(c): " " for c in "\"'’‘“”„«».,;:!?()[]–—-/|•*"})
                  .replace("\x01", ".")).strip()


def _clean(value: object, most: int = 400) -> str:
    """A text of a page as plain words: no tags, no control or direction marks, one space at a time."""
    text = html.unescape(re.sub(r"<[^<>]{0,300}>", " ", str(value or "")[:20 * most]))
    return re.sub(r"\s+", " ", "".join(c for c in unicodedata.normalize("NFC", text) if c.isspace() or unicodedata.category(c)[0] != "C")).strip()[:most]


def _told(value: object, most: int) -> str:
    """A longer text, whose last sentence goes when it was cut: half of a sentence can say the opposite."""
    text = _clean(value, most + 1)
    whole = len(text) <= most and len(str(value or "")) < 20 * most
    return text if whole else text[:max(text.rfind(end) for end in (". ", "! ", "? ", ": ")) + 1]


# --- fetching ----------------------------------------------------------------------------------------

def _fetch(url: str, accept: str, most: int, within: float = 20.0) -> tuple[int, dict, bytes, str]:
    """One file from a public address. Every step of a redirect goes through the guard against private addresses."""
    headers = {"User-Agent": AGENT, "Accept": accept, "Accept-Language": "en;q=0.5,*;q=0.4"}
    until = time.monotonic() + within
    for _ in range(brand_crawl.MAX_REDIRECTS + 1):
        url = brand_crawl.validate_crawl_url(network.wire_url(url), resolve_dns=False)
        parts = urlsplit(url)
        reached = brand_crawl.public_addresses((parts.hostname or "").rstrip("."), parts.port or (443 if parts.scheme.lower() == "https" else 80))
        status, told, body = network.request("GET", url, headers=headers, timeout=15, follow_redirects=False, max_bytes=most + 1, addresses=reached,
                                             within=max(0.1, until - time.monotonic()))
        told = {str(k).lower(): str(v) for k, v in (told or {}).items()}
        if status not in (301, 302, 303, 307, 308):
            return status, told, body or b"", url
        url = urljoin(url, told.get("location", ""))
    raise ValueError("the address leads in a circle")


def unread(why: str, saved: bool = False) -> Unusable:
    """A page that gives nothing: the person is asked for what it would have said. Whoever has `saved` it already is not asked
    to save it."""
    return Unusable(why, FIX.split(" The same page saved")[0] if saved else FIX, ask=(ASK_SAVED if saved else ASK).format(why=why[0].upper() + why[1:] + "."), with_=WAY)


def beside(saved: bytes) -> list[str]:
    """The names of the pictures that a saved page shows. A browser puts them into a folder beside it. Only names: a page cannot
    say in which folder of this computer to look."""
    page = _scan(saved.decode("utf-8", "replace"))
    shown = [*page.metas.get("og:image", []), *page.props.get("image", []), *(one["url"] for one in page.images)]
    return list(dict.fromkeys(name for one in shown if (name := _name(one)) and not NO_PHOTO.search(name)))[:40]


def _name(address: str) -> str:
    """The name of a picture, as a browser gives it to the file."""
    try:
        name = unquote(urlsplit(html.unescape(address.strip())).path).rsplit("/", 1)[-1]
    except ValueError:
        return ""
    return name if re.search(r"\.(?:jpe?g|png|webp|avif)$", name, re.I) and "\\" not in name else ""


def _page(link: str) -> tuple[str, str]:
    """The text of a page and the address where it was found in the end."""
    try:
        status, told, body, url = _fetch(link, "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5", PAGE_BYTES)
    except ValueError as no:
        raise Unusable(f"this address cannot be read ({no})", "Give the public address of the product, as a browser shows it.") from None
    except (network.Failed, *network.TRANSIENT, OSError) as no:
        raise unread(f"the shop did not answer ({type(no).__name__})") from None
    named = re.search(r"charset=[\"']?([\w-]+)", told.get("content-type", "") + body[:2048].decode("ascii", "ignore"), re.I)
    try:
        text = body.decode(named.group(1) if named else "utf-8", "replace")
    except LookupError:
        text = body.decode("utf-8", "replace")
    if status in (404, 410):
        raise Unusable("there is no page at this address", "Open the product in a browser and copy its address again.")
    if status in CLOSED or (len(text) < 60_000 and _wall(text)):
        raise unread("this shop does not let programs read its pages")
    if not 200 <= status < 300:
        raise unread(f"the shop answered with an error ({status})")
    if len(body) > PAGE_BYTES:
        raise unread("the page is too large to be read")
    if "html" not in told.get("content-type", "html") and "<html" not in text[:2000].lower():
        raise Unusable("this address is a file and not a page", "Give the address of the product's page.")
    return text, url


def _wall(text: str) -> bool:
    """Whether a page only says that no program may in. What stands in its scripts does not count: an open shop has a check
    against robots in its order form."""
    seen = _scan(text)
    said = " ".join([seen.title, seen.h1, *(block["text"] for block in seen.blocks)])
    return seen.words < 150 and bool(BLOCKED.search(said[:3000]))


def read(link: str, saved: bytes | None = None, near: dict[str, bytes] | None = None) -> dict:
    """What a product page says, with its photos as they come from the shop. `saved` is the page as a person saved it in
    their browser, for a shop that does not let programs read it, and `near` the pictures that lie beside it. Then the shop
    is asked for nothing."""
    try:
        return _read(link, saved, near or {})
    except Unusable as no:
        if saved and no.ask:
            raise unread(f"{no.rule}, and none lies beside the saved file" if "photo" in no.rule and not near else no.rule, True) from None
        raise


def _read(link: str, saved: bytes | None, near: dict[str, bytes]) -> dict:
    until = time.monotonic() + WITHIN_S
    text, url = (saved.decode("utf-8", "replace"), link) if saved else _page(link)
    page = parse(text, url)
    photos, small, odd, seen, closed = [], 0, "", set(), False
    pictures, shown = page.pop("pictures"), page.pop("shown")
    for name in dict.fromkeys(_name(one) for one in [*pictures, *shown]):
        if name not in near or len(photos) == PHOTOS:
            continue
        try:
            picture = given.opened(given.upright(near[name]))
        except ValueError:
            continue
        if why := _unfit(picture):
            odd = why
        elif (look := _look(picture)) not in seen:
            seen.add(look)
            photos.append(_kept(picture, f"{name}, beside the saved page"))
    for one in pictures if not photos else ():
        if len(photos) == PHOTOS or closed or time.monotonic() > until - 1:
            break
        for address in dict.fromkeys((_largest(one), one)):
            try:
                status, _, blob, _ = _fetch(address, "image/jpeg,image/png,image/webp;q=0.9", PHOTO_BYTES, min(20.0, max(1.0, until - time.monotonic())))
            except (ValueError, OSError, network.Failed, *network.TRANSIENT):
                continue
            if closed := status in CLOSED:   # a no is a no for the other photos too
                break
            try:
                if status != 200 or len(blob) > PHOTO_BYTES or not given.is_picture(blob):
                    continue
                picture = given.opened(given.upright(blob))
            except ValueError:
                continue
            if (look := _look(picture)) in seen:
                break
            seen.add(look)
            if why := _unfit(picture):
                small, odd = max(small, min(picture.shape[:2])), why
                continue
            photos.append(_kept(picture, address))
            break
    if not photos:
        raise unread("this shop does not let programs take its photos" if closed else f"no photo on this page can be used: {odd}" if odd else "no photo of the product could be read from this page")
    # A person who wears the product is not the product: a photo without one comes first, and the shop's order stays otherwise.
    return {**page, "photos": sorted(photos, key=lambda one: one["person"])}


def _look(picture) -> bytes:
    """What a photo shows, roughly: the same one in two sizes counts once."""
    return (cv2.resize(cv2.cvtColor(picture[..., :3], cv2.COLOR_BGR2GRAY), (16, 16), interpolation=cv2.INTER_AREA) // 24).tobytes()


def _unfit(picture) -> str | None:
    """Why a photo cannot be used, by its size or its shape."""
    high, wide = picture.shape[:2]
    if min(high, wide) < SMALLEST:
        return f"its short side is {min(high, wide)} pixels, and {SMALLEST} are needed"
    if not SHAPES[0] < wide / high < SHAPES[1]:
        return f"it is a narrow strip of {wide} x {high} pixels, and the whole product has to be on it"
    grey = cv2.resize(cv2.cvtColor(picture[..., :3], cv2.COLOR_BGR2GRAY), (64, 64), interpolation=cv2.INTER_AREA)
    if int(grey.max()) - int(grey.min()) < 12:
        return "it is empty, one colour from edge to edge"
    return None


def _kept(picture, where: str) -> dict:
    return {"from": where, "width": picture.shape[1], "height": picture.shape[0], "person": _person(picture), "blob": base64.b64encode(_plain(picture)).decode()}


def _person(picture) -> bool:
    """Whether somebody looks out of the photo."""
    return face.available() and bool(face.detect_face_boxes(picture[..., :3].copy(), score_threshold=0.8))


def told(link: str, blobs: list[bytes]) -> dict:
    """The same without any page: the photos of the person, and the link only for its address. Nothing is fetched."""
    if len(blobs) > 2:
        raise Unusable(f"one or two photos are enough, and these are {len(blobs)}", "Give the one with the whole product first, and at most one more.", field="photos")
    photos = []
    for n, blob in enumerate(blobs, 1):
        try:
            picture = given.opened(given.upright(blob))
        except Unusable as no:
            raise Unusable(f"photo {n}: {no.rule}", no.fix, field="photos") from None
        if why := _unfit(picture):
            raise Unusable(f"photo {n} cannot be used: {why}", "Ask for the original photo. One that went through a chat is often shrunk.", field="photos")
        photos.append(_kept(picture, "the person"))
    return {"url": link, "address": _host(link), "name": "", "brand": "", "price": None, "language": "", "claims": [], "more": [], "orders": 0, "photos": photos, "told": True}


def _host(url: str) -> str:
    """The address of a shop as people write it: without its www, and with its own letters."""
    return re.sub(r"^www\.", "", network.readable_host(urlsplit(url).hostname or ""))


def _plain(picture) -> bytes:
    """A photo as it goes to a model: on white where it was clear."""
    if picture.shape[2] == 4:
        cover = picture[..., 3:].astype("float32") / 255
        picture = (picture[..., :3] * cover + 255 * (1 - cover)).round().astype("uint8")
    return cv2.imencode(".png", picture)[1].tobytes()


def _largest(url: str) -> str:
    """The address of the same photo at its full size, where a shop puts the size into the address."""
    parts = urlsplit(url)
    path, query = parts.path, parse_qsl(parts.query)
    if "/cdn/shop/" in path or parts.hostname == "cdn.shopify.com":
        path = re.sub(r"_(?:\d+x\d*|x\d+|pico|icon|thumb|small|compact|medium|large|grande)(?:_crop_\w+)?(?:@\dx)?(?=\.\w+$)", "", path)
        query = [(k, v) for k, v in query if k not in ("width", "height", "crop")]
    elif "/wp-content/" in path:
        path = re.sub(r"-\d+x\d+(?=\.\w+$)", "", path)
    return urlunsplit((parts.scheme, parts.netloc, path, urlencode(query), ""))


# --- reading ------------------------------------------------------------------------------------------

class _Reader(HTMLParser):
    """The parts of a page that say something about the product, in the order in which they stand. `around` holds the parts
    that lie around the headline, by their number: they are read whatever they are called."""

    def __init__(self, around: frozenset[int] = frozenset()) -> None:
        super().__init__(convert_charrefs=True)
        self.metas: dict[str, list[str]] = {}
        self.props: dict[str, list[str]] = {}
        self.scripts: list[str] = []
        self.blocks: list[dict] = []
        self.images: list[dict] = []
        self.lang = self.title = self.h1 = ""
        self.buys = self.many = self.words = self.orders = 0   # buttons that fill a cart, things that call themselves a product, words, headings that speak to programs
        self.around, self.outer = around, frozenset()
        self._open: list[tuple[str, bool, int]] = []
        self._tags: collections.Counter = collections.Counter()
        self._offs = self._number = 0
        self._within = False
        self._text: list[str] = []
        self._cells: list[str] = []
        self._inside: list[str] = []   # the parts of the cell that is open: shops put a paragraph into it
        self._heads = self._grid = 0   # cells of the row that are headings, and whether the table has a row of them on top
        self._long = False       # whether a cell of this row held a whole text
        self._links: set[int] = set()   # the open links that lead somewhere, by their number. An anchor such as <a name="top"> is none, and shops do not close it
        self._apart = False      # whether the open text has a word outside of a link
        self._joined = False     # whether two pieces of text stand on both sides of a tag
        self._under = self._raw = self._lead = ""
        self._others = 0         # the level of a heading such as "Customers say", until the next one of that level
        self._prop: tuple[str, int] | None = None

    def _flush(self, tag: str = "") -> None:
        text = _lines(_told("".join(self._text), 1200))
        self._text, linked, self._apart = [], not self._apart, False
        if not text or linked and not re.search(r"[.!?]\W*$", text) and tag not in ("h1", "h2", "h3", "h4", "h5", "h6", "summary"):   # a link alone leads elsewhere and says nothing about this product
            return
        if any(self._tags[cell] for cell in CELLS) and tag != "h1":
            self._inside.append(text)
            return
        if tag == "h1" and not self.h1:
            self.h1, self._others = text, 0
        elif re.fullmatch(r"h[2-6]|summary", tag):
            level = int(tag[1]) if tag[0] == "h" else 7
            if not self._others or level <= self._others:
                self._others = level if OTHERS.search(text) else 0
            self.orders += bool(_ordered(text))
            self._under = "" if len(text) >= 80 or GAP in text or _ordered(text) else text
            if self._heading_says(text):
                self.blocks.append({"text": text, "under": "", "after": bool(self.h1), "turned": False, "others": False, "kind": "heading"})
            self._lead = text if ad_words.TURNS.search(text) or ad_words.HANGS.search(text) else ""
        else:
            self._say(text, tag)

    def _heading_says(self, text: str) -> bool:
        """Whether a heading is a sentence about the product: it holds a number or a thing, and counts no steps."""
        return bool(not self._others and GAP not in text and ad_words.fact(text) and not re.match(r"(?:step|schritt|paso|[eé]tape|passo|korak)\b|\d+\s*[.):]", text, re.I))

    def _cell_ends(self, tag: str) -> None:
        """A cell says nothing alone: "Dishwasher safe" stands beside its "No". One that holds a whole text is read as text."""
        parts, self._inside = self._inside, []
        if not parts:
            return
        if len(" ".join(parts).split()) > 25:
            for part in parts:
                self._say(part, tag)
            self._long = True
            return
        self._heads += tag == "th"
        self._cells.append(" ".join(parts))
        if tag == "dd":
            self._row_ends()

    def _row_ends(self) -> None:
        """What a row says: a name and its value, or one cell alone. What a table answers with "no" is no line for a film."""
        cells, heads, self._cells, self._heads = self._cells, self._heads, [], 0
        self._grid = self._grid or len(cells) > 1 and heads == len(cells)   # below such a row each cell belongs to its column
        if cells and not self._grid and not self._long and not any(NO.fullmatch(cell) for cell in cells[1::2]):
            for n in range(0, len(cells), 2) if len(cells) % 2 == 0 else [0] * (len(cells) == 1):   # a name and its value, once or side by side
                self._say(": ".join([*(cell.rstrip(" :") for cell in cells[n:n + 1]), *cells[n + 1:n + 2]]), "tr")
        self._long = False

    def _say(self, text: str, tag: str) -> None:
        if tag != "li" and not self._under == self._lead:
            self._lead = ""
        self.blocks.append({"text": text, "under": self._under, "after": bool(self.h1), "turned": bool(self._lead), "others": bool(self._others), "kind": tag})
        if text.endswith(":") and ad_words.TURNS.search(text):
            self._lead = text

    def handle_starttag(self, tag: str, attrs: list) -> None:
        got = {k.lower(): v or "" for k, v in attrs}
        self._number += 1
        self._joined = True
        self._grid = self._grid and tag != "table"
        if len(self._open) > DEEP:
            raise unread("this page is built in a way that cannot be read")
        if tag == "br":
            if not self._offs:
                self._text.append(BREAK)
            return
        if tag == "html":
            self.lang = got.get("lang", "")
        elif tag == "meta":
            self.metas.setdefault((got.get("property") or got.get("name") or "").lower(), []).append(got.get("content", ""))
        if tag in BLOCKS and not self._offs:
            self._flush(self._block())
        if tag == "h1" and not self.outer:
            self.outer = frozenset(number for _, _, number in self._open)
        if prop := got.get("itemprop", "").lower():
            value = got.get("content") or (got.get("src") if tag == "img" else "") or (got.get("href") if tag == "link" else "")
            if value:
                self.props.setdefault(prop, []).append(value)
            elif tag not in VOID and self._prop is None:
                self._prop = (prop, len(self._open))
                self.props.setdefault(prop, []).append("")
        names = f"{got.get('class', '')} {got.get('id', '')}"
        hidden = bool(HIDDEN & set(names.casefold().split())) and not SHOWN.search(names)
        off = tag in SKIPS or tag in STRUCK or hidden or "hidden" in got or got.get("aria-hidden") == "true" or bool(UNSEEN.search(got.get("style", ""))) \
            or prop in ("review", "aggregaterating", "isrelatedto", "issimilarto", "isaccessoryorsparepartfor") \
            or tag not in ("html", "body", "main", "h1") and self._number not in self.around and any(map(_elsewhere, names.split()))
        self.buys += tag in ("input", "button", "a") and bool(BUY.search(" ".join(got.get(k, "") for k in ("value", "title", "aria-label"))))
        if re.search(r"schema\.org/Product\b", got.get("itemtype", "")) and not off and not self._offs:
            self.many += 1
        if tag == "img" and not off and not self._offs:
            self.images.append({"url": _widest(got.get("srcset") or got.get("data-srcset") or "") or got.get("data-src") or got.get("src") or "", "alt": got.get("alt", ""),
                                "said": " ".join(got.get(k, "") for k in ("class", "id", "alt")), "side": int(re.sub(r"\D", "", got.get("width", ""))[:5] or 0)})
            if re.fullmatch(r"\W*(no|not|nein|nicht|non|ne|cross|x)\W*", got.get("alt", ""), re.I):
                self._text.append(" ✗ ")   # a picture of a cross says "no"
        if tag in VOID:
            return
        if tag in ("p", "li", "option") and self._open and self._open[-1][0] == tag:
            self._pop()
        if tag in CELLS or tag == "tr":   # a cell that was never closed ends where the next begins
            while self._open and self._open[-1][0] in (*CELLS, "p") and not (tag == "tr" and not any(self._tags[cell] for cell in CELLS)):
                self._pop()
            if tag == "tr" and self._open and self._open[-1][0] == "tr":
                self._pop()
        if tag == "script":
            self._raw = "ld" if "ld+json" in got.get("type", "").lower() else "-"
            self.scripts += [""] if self._raw == "ld" else []
        self._open.append((tag, off, self._number))
        if tag == "a" and got.get("href"):
            self._links = {self._number}   # a new link ends the one before
        self._tags[tag] += 1
        if off and not self._offs:
            taken_back = tag in STRUCK or "line-through" in got.get("style", "")   # the sentence is whole without it: that is what it is struck for
            self._within = not taken_back and (tag not in BLOCKS and tag not in SKIPS or tag in ("button", "select"))   # a hidden word inside a sentence, and no part of its own
        self._offs += off

    def _pop(self) -> str:
        tag, off, number = self._open.pop()
        self._links.discard(number)
        self._tags[tag] -= 1
        self._offs -= off
        if tag in CELLS and not self._offs:
            self._cell_ends(tag)
        if tag == "tr" and not self._offs:
            self._row_ends()
        if self._prop and len(self._open) <= self._prop[1]:
            self._prop = None
        return tag

    def _block(self) -> str:
        return next((tag for tag, _, _ in reversed(self._open) if tag in BLOCKS), "")

    def handle_endtag(self, tag: str) -> None:
        self._joined = True
        if tag in BLOCKS and not self._offs:
            self._flush(tag)
        if not self._tags[tag]:
            return
        while self._open and self._pop() != tag:
            pass
        if tag == "script":
            self._raw = ""

    def handle_data(self, data: str) -> None:
        if self._raw:
            if self._raw == "ld":
                self.scripts[-1] += data
            return
        if self._open and self._open[-1][0] == "title" and not self._tags["svg"]:
            self.title += data
            return
        if self._prop:
            self.props[self._prop[0]][-1] += data
        if (self._tags["button"] or self._tags["a"] or self._tags["label"]) and BUY.search(data):
            self.buys += 1
        if self._offs:
            if self._within and re.search(r"\w", data):
                self._text.append(f" {GAP} ")   # a part of this sentence is not read, so nobody may quote it
            return
        if self._tags["sup"] and not re.search(r"\b(?:c|d|m|k)?m\s*$", "".join(self._text[-2:])):
            data = "*" if data.strip() else data   # a small number behind a word leads to small print
        if self._joined and self._text and re.search(r"[a-zà-ÿ0-9]$", self._text[-1]) and re.match(r"[A-ZÀ-Þ]", data):
            self._text.append(f" {GAP} ")   # two parts that only their places on the page keep apart, such as a point and its "No"
        self._joined = False
        self._apart = self._apart or not self._links and bool(data.strip())
        self._text.append(data)
        self.words += len(data.split())



BREAK = "\u2424"            # a line that a shop has broken with <br>
SMALL = frozenset(word for line in STOP.values() for word in line.split())


def _lines(text: str) -> str:
    """A text with its broken lines put right: one that goes on in the next is one, and one that is whole stands alone. Many
    shops write a list in this way."""
    out, apart = "", False
    for part in (re.sub(r"^\s*[-–—•*·+]\s+", "\r", one).strip(" ") for one in text.split(BREAK)):
        apart = apart or not part or part[0] == "\r"   # an empty line, or a sign for a new point
        part = part.strip()
        if not part or not out:
            out += part
            continue
        last = re.search(r"([^\W\d_]*)\W*$", out).group(1)
        goes_on = part[0].islower() or out[-1] in ",-–—" or last and last.casefold() in SMALL and last[0].islower() or ad_words.HANGS.search(out) \
            or part[0].isdigit() and out[-1] not in ".!?;"   # a name, and its number in the next line
        out += (" " if goes_on and not (apart and not ad_words.HANGS.search(out)) else "\n") + part
        apart = False
    return out


def _elsewhere(name: str) -> bool:
    """Whether a name that a shop gives a part of its page says that it is not about this product."""
    if STATES.search(name):
        return False
    parts = re.sub(r"(?<=[a-zà-ÿ])(?=[A-Z])", "-", name).casefold()
    return bool(ELSEWHERE & set(re.split(r"[-_:]+", parts)) or PIECES.search(re.sub(r"[-_:]+", "", parts)))


def _widest(srcset: str) -> str:
    """The largest picture that a page offers for one place."""
    best, most = "", -1.0
    for part in srcset.split(","):
        words = part.split()
        size = re.fullmatch(r"(\d+(?:\.\d+)?)[wx]", words[1]) if len(words) > 1 else None
        if words and (value := float(size.group(1)) if size else 0.0) > most:
            best, most = words[0], value
    return best


def _scan(text: str) -> _Reader:
    """A page as it is read: once to find what lies around its headline, and once more with that."""
    around: frozenset[int] = frozenset()
    for _ in range(2):
        page = _Reader(around)
        page.feed(text)
        page.close()
        page._flush(page._block())
        if page.outer <= around or not page.outer:
            break
        around = page.outer
    return page


def _things(node: object, inside: str = "") -> list[dict]:
    """Every product that structured data names as its own subject, and not as a relative of another one."""
    if isinstance(node, list):
        return [one for part in node for one in _things(part, inside)]
    if not isinstance(node, dict):
        return []
    kinds = node.get("@type") or ""
    kinds = [str(k).rsplit("/", 1)[-1] for k in (kinds if isinstance(kinds, list) else [kinds])]
    if "ItemList" in kinds or "BreadcrumbList" in kinds:
        return [{"list": len(node.get("itemListElement") or ())}] if "ItemList" in kinds else []
    if "Product" in kinds or "ProductGroup" in kinds or "IndividualProduct" in kinds:
        return [node]
    return [one for key in ("@graph", "mainEntity", "mainEntityOfPage", "itemOffered") for one in _things(node.get(key), key)]


def _first(value: object) -> object:
    return value[0] if isinstance(value, list) and value else value


def _addresses(value: object) -> list[str]:
    if isinstance(value, list):
        return [one for part in value for one in _addresses(part)]
    if isinstance(value, dict):
        return _addresses(value.get("contentUrl") or value.get("url"))
    return [value] if isinstance(value, str) and value else []


def _price(thing: dict) -> dict | None:
    offers = thing.get("offers") or [one.get("offers") for one in thing.get("hasVariant") or () if isinstance(one, dict)]
    for one in offers if isinstance(offers, list) else [offers]:
        one = _first(one)
        if isinstance(one, dict):
            spec = _first(one.get("priceSpecification")) or {}
            amount = one.get("price") or one.get("lowPrice") or (spec.get("price") if isinstance(spec, dict) else None)
            coin = one.get("priceCurrency") or (spec.get("priceCurrency") if isinstance(spec, dict) else None)
            if amount not in (None, "", 0, "0"):
                return {"amount": _clean(amount, 20), "currency": _clean(coin, 5)}
    return None


def language(text: str, named: str) -> str:
    """The language of a page: by its small words, because many shops leave the one of their template in the page."""
    words = re.findall(r"[^\W\d_]+", text.casefold())
    scores = {code: sum(word in small for word in words) for code, small in ((code, set(line.split())) for code, line in STOP.items())}
    best, second = sorted(scores, key=scores.get, reverse=True)[:2]
    named = re.split(r"[-_]", named.strip().lower())[0]
    clear = scores[best] >= 5 and scores[best] >= 1.35 * max(1, scores[second])
    close = {named, best} <= {"sr", "hr", "bs", "me", "sh", "cnr"}
    return best if clear and not close or not re.fullmatch(r"[a-z]{2,3}", named) else named


def parse(text: str, url: str) -> dict:
    """What a page says, from its text alone: structured data first, then its share tags, then what is written on it."""
    page = _scan(text)
    things, listed = [], 0
    for raw in page.scripts:
        try:
            got = _things(json.loads(re.sub(r"^\s*<!--|-->\s*$|^\s*//<!\[CDATA\[|//\]\]>\s*$", "", raw), strict=False))
        except (ValueError, RecursionError):   # what no program can read is not there
            continue
        listed = max([listed, *(one["list"] for one in got if "list" in one)])
        things += [one for one in got if "list" not in one]
    head = page.h1 or _clean((page.metas.get("og:title") or [""])[0], 200)
    thing = _this_one(things, head, url)
    meta = {name: _told(values[0], 1200) for name, values in page.metas.items() if values}
    prop = {name: _told(next((v for v in values if v.strip()), ""), 1200) for name, values in page.props.items()}
    whole = " ".join(block["text"] for block in page.blocks)
    kind = meta.get("og:type", "").lower().removeprefix("og:")
    if not thing and listed < 2 and page.words < 60 and text.lower().count("<script") > 1 and kind != "product":
        raise unread("this shop builds its page in the browser, so there is nothing on it to read")
    price = _price(thing) if thing else None
    if price is None and (amount := meta.get("product:price:amount") or meta.get("og:price:amount") or prop.get("price")):
        price = {"amount": amount, "currency": (meta.get("product:price:currency") or meta.get("og:price:currency") or prop.get("pricecurrency") or "")[:5]}
    price = _money(price) or _seen_price(page.blocks)
    sells = bool(thing) or page.many > 0 or kind in ("product", "product.item") or bool(page.h1 and page.buys)
    if not thing and (page.many > 1 or kind == "product.group" or not sells and listed > 1):
        raise Unusable("this page shows several products", "Open the one that the ad is for, and give the address of its own page.")
    if not sells:
        raise Unusable("no product was found on this page", "Give the address of the product's own page, where it can be bought.")
    # A name can hold anything too. One that speaks to programs is counted and passed over.
    host = _host(url)
    names = [_clean(one, 200) for one in ((thing or {}).get("name"), prop.get("name"), page.h1, meta.get("og:title")) if _clean(one, 200)]
    orders = page.orders + sum(bool(_ordered(one)) for one in dict.fromkeys(names))
    name = next((one for one in names if not _ordered(one) and not _is_address(one, host)), "")   # "" when nobody says it: then the person is asked
    if not name and orders:
        raise unread("this page does not say what the product is called")
    site = meta.get("og:site_name", "")
    brand = _first(thing.get("brand") or thing.get("manufacturer")) if thing else None
    brand = _clean(brand.get("name") if isinstance(brand, dict) else brand, 60) or meta.get("product:brand", "")[:60] or prop.get("brand", "")[:60]
    if not brand or brand.casefold() in ("my store", "default", "none", "n/a", "generic"):
        ends = re.split(r"\s+[|–—-]\s+", _clean(page.title, 200))   # many shops end the title of a page with their own name
        brand = site[:60] or (ends[-1] if len(ends) > 1 and fold(ends[-1]) not in fold(name) and len(ends[-1]) <= 40 else "")
    if _ordered(brand):
        orders, brand = orders + 1, ""
    if _is_address(brand, host):   # it stands at the end already
        brand = ""
    claims, spoken = _claims(page, _told(_first(thing.get("description")) if thing else "", 4000), meta, name)
    pictures = [*(_addresses(thing.get("image")) if thing else []),
                *(one for variant in (thing or {}).get("hasVariant") or () if isinstance(variant, dict) for one in _addresses(variant.get("image"))),
                *page.props.get("image", []), *page.metas.get("og:image:secure_url", []), *page.metas.get("og:image", [])]
    # What the page itself shows counts when it is named after the product. A photo of another product is not.
    own = {word for word in fold(name).split() if len(word) > 3}
    shown = [one["url"] for one in page.images if own and own & set(fold(one["alt"]).split()) and not NO_PHOTO.search(one["said"])] or \
        [one["url"] for one in sorted(page.images, key=lambda one: -one["side"]) if not NO_PHOTO.search(one["said"])]
    pictures += [one["url"] for one in page.images if own and own & set(fold(one["alt"]).split()) and not NO_PHOTO.search(one["said"])]
    if not pictures:
        pictures = [one["url"] for one in sorted(page.images, key=lambda one: -one["side"]) if not NO_PHOTO.search(one["said"])][:PHOTOS]
    full = [one for one in dict.fromkeys(_joined(url, one) for one in pictures) if one and not NO_PHOTO.search(urlsplit(one).path.rsplit("/", 1)[-1])]
    once: dict[str, str] = {}
    for one in full:
        once.setdefault(urlsplit(_largest(one)).path, one)
    said = " ".join([whole, *(claim["claim"] for claim in claims)])
    return {"url": url, "address": _host(url), "name": name, "brand": brand, "price": price, "language": language(said, page.lang or meta.get("og:locale", "")),
            "claims": claims[:CLAIMS], "more": claims[CLAIMS:], "orders": orders + spoken, "shown": shown, "pictures": list(once.values())[:PHOTOS * 3]}


def _is_address(text: str, host: str) -> bool:
    """Whether a name is only an address, such as "www.shop.example"."""
    bare = re.sub(r"^(?:https?://)?(?:www\.)?|/.*$", "", text.strip().casefold())
    return bool(text) and " " not in text.strip() and (bare == host.casefold() or bool(re.match(r"(?:https?://|www\.)", text.strip(), re.I)))


def _joined(url: str, one: str) -> str:
    one = html.unescape(one.strip())
    try:
        return "" if not one or one.startswith("data:") else urljoin(url, one)
    except ValueError:
        return ""


def _money(price: dict | None) -> dict | None:
    """A price as numbers and a coin, and nothing else that somebody wrote in its place."""
    if not price or not re.fullmatch(r"\d[\d.,\u00a0' ]{0,14}", str(price["amount"]).strip()):
        return None
    coin = str(price["currency"]).strip()
    return {"amount": str(price["amount"]).strip(), "currency": coin if re.fullmatch(r"[A-Za-z]{3}|[^\w\s]{1,3}", coin) else ""}


def _seen_price(blocks: list[dict]) -> dict | None:
    """The price as it stands on the page: in a short line of its own, which does not speak of saving, delivery or a voucher."""
    for block in blocks:
        text = block["text"]
        if (block["after"] and not block["others"] and len(text.split()) <= 8 and (seen := MONEY.search(text)) and not {"savings", "delivery"} & set(ad_words.topics(text))
                and not re.search(r"\b(over|above|orders?|gift|voucher|gutschein|ab einem|bestellwert|statt|instead|was|uvp|rrp|desde|pedidos?|antes|bon|dès)\b", text, re.I)):
            sign = seen.group("a") or seen.group("b")
            return {"amount": (seen.group("x") or seen.group("y") or re.search(r"\d", seen.group()).group()).strip(), "currency": SIGNS.get(sign, sign)}
    return None


def _this_one(things: list[dict], head: str, url: str) -> dict | None:
    """The product that the page is about, when it names more than one: the one of its headline or of its address."""
    by_name: dict[str, dict] = {}
    for one in things:
        if name := fold(_clean(one.get("name"), 200)):
            if name not in by_name or len(json.dumps(one, default=str)) > len(json.dumps(by_name[name], default=str)):
                by_name[name] = one
    if len(by_name) < 2:
        return next(iter(by_name.values()), None)
    title, path = fold(head), urlsplit(url).path.rstrip("/")
    for fits in (lambda name, one: name == title, lambda name, one: path and any(urlsplit(a).path.rstrip("/") == path for a in _addresses(one.get("url"))),
                 lambda name, one: title and (name in title or title in name)):
        if len(found := [one for name, one in by_name.items() if fits(name, one)]) == 1:
            return found[0]
    raise Unusable("this page shows several products", "Open the one that the ad is for, and give the address of its own page.")


# Somebody who speaks of themselves is the maker, when they say what they do, and a customer otherwise.
ALONE = {code: re.compile(rf"\b({words})\b", re.I) for code, words in {"en": "i|my|mine|me", "de": r"ich|mein\w*|mich|mir", "es": "yo|mi|mis|me|compré", "fr": "je|j|mes|mon|ma", "it": "io|mio|mia|miei|mi",
         "sr": r"moj\w*|kupi(?:o|la)|sam", "pt": "eu|meu|minha", "nl": "ik|mijn"}.items()}
MAKES = re.compile(r"\b(?:pour|make|made|making|sew|cut|carve|press|blend|weave|knit|forge|turn|throw|paint|print|bake|roast|grow|harvest|build|dye|glaze|bottle|workshop|studio|kiln|garden|orchard|bees|hives|"
                   r"gieße|mache|nähe|schneide|schnitze|presse|webe|stricke|schmiede|drehe|töpfere|male|drucke|backe|röste|ernte|baue|färbe|werkstatt|atelier|garten|bienen|"
                   r"hago|coso|corto|tallo|prenso|tejo|forjo|pinto|imprimo|horneo|tuesto|cosecho|construyo|taller|huerto|abejas|colmenas|"
                   r"fabrique|couds|coupe|taille|presse|tisse|tricote|forge|tourne|peins|cuis|torréfie|récolte|abeilles|ruches|"
                   r"faccio|cucio|taglio|intaglio|tesso|forgio|dipingo|raccolgo|costruisco|bottega|laboratorio|api|"
                   r"pravim|šijem|režem|pletem|kujem|slikam|berem|vadim|točim|gradim|bojim|radionic\w*|košnic\w*|pčel\w*)\b", re.I)
BOUGHT = re.compile(r"\b(?:bought|ordered|received|purchased|recommend|love|loved|gift|husband|wife|arrived|happy|gekauft|bestellt|erhalten|empfehl\w*|geschenk|mann|frau|angekommen|begeistert|"
                    r"compré|pedí|recibí|recomiendo|encant\w*|regalo|marido|acheté|commandé|reçu|recommande|adore|cadeau|mari|comprato|ordinato|ricevuto|consiglio|adoro|"
                    r"kupi\w*|naruči\w*|dobi\w*|probala|probao|preporuč\w*|muž|žena|stigl\w*|oduševljen\w*)\b", re.I)
NO = re.compile(r"\W*(no|not|none|nope|nein|nicht|kein\w*|non|aucun\w*|nessun\w*|ningun\w*|nem|nie|ne|nema|nee|geen|nej|nil|false|n/a|not (?:included|available|suitable|possible)|0|-|–|✗|✘|❌|✖|×)\W*", re.I)


def _claims(page: _Reader, told: str, meta: dict, name: str) -> tuple[list[dict], int]:
    """Every sentence that says something about the product, once, with the place where a person finds it on the page. The
    second number says how many sentences spoke to programs and were left out."""
    where = []
    for before, block, after in zip([None, *page.blocks], page.blocks, [*page.blocks[1:], None]):
        if not block["after"] and page.h1 or block["others"]:
            continue
        place = f"under “{block['under']}”" if block["under"] else "below the product's name" if block["after"] else "on the page"
        # What goes on in the next part of the page, or is turned round by the one after it, is no sentence of its own.
        broken = block["turned"] or bool(before and (ad_words.HANGS.search(before["text"]) or ad_words.OPEN.search(before["text"]))) or bool(after and NO.fullmatch(after["text"])) or bool(after and _limits(block, after))
        where.append((block["text"], "in a heading" if block["kind"] == "heading" else place, broken))
    where += [(told, "in the description that the shop gives to search engines", False), (meta.get("og:description", ""), "in the text for shared links", False),
              (meta.get("description", ""), "in the page's short description", False)]
    out, seen, orders = [], set(), 0
    tongue = language(" ".join(text for text, *_ in where), page.lang)
    alone = ALONE.get("sr" if tongue in ("hr", "bs", "cnr", "me", "sh") else tongue, ALONE["en"])
    for text, place, broken in where:
        own = place.startswith("in the")
        parts = ad_words.sentences(text)
        for n, one in enumerate(parts):
            one = re.sub(r"^[-–—•·+]\s+", "", one)
            key = fold(one)
            if key in seen or not key:
                continue
            seen.add(key)
            if _ordered(one):
                orders += 1
                continue
            cut = own and n == len(parts) - 1 and not re.search(r"[.!?][\"”»)]*$", one) and len(parts) > 1   # a shop cuts these texts to a length
            quoted = re.match(r"[\"“”„«‹]", one) or alone.search(one) and (BOUGHT.search(text) or not MAKES.search(one))
            if (broken and n in (0, len(parts) - 1) or cut or quoted or GAP in one or ad_words.CROSSED.search(one) or one.rstrip("\"”») ").endswith(("?", ":")) or ad_words.HANGS.search(one) or ad_words.OPEN.search(one) or one[0] in "([*"
                    or len(re.findall(r"[^\W\d_]{2,}", one)) < 2 - bool(ad_words.numbers(one) and (len(one.split()) > 2 or re.search(ad_words.FACTS["a material"], one, re.I))) or len(one.split()) > 40 or CONTROLS.search(one) or FURNITURE.search(one) or key == fold(name) or BUY.search(one)):
                continue
            out.append({"claim": one, "where": place})
    return out[:400], orders


def _limits(block: dict, after: dict) -> bool:
    """Whether the next part of a page says when or for what this one holds. The points of a list stand each for itself, unless
    one goes on where the last one stopped."""
    text = after["text"]
    if text[0] in "([*†‡¹²³":
        return True
    if after["kind"] == "heading" or CONTROLS.search(text):   # "More in kitchen" limits nothing
        return False
    if block["kind"] == after["kind"] == "li":
        return text[0].islower() and bool(ad_words.BELONGS.match(text) or ad_words.WHEN.match(text)) or bool(re.match(r"(?:but|except|unless|only (?:with|if|when|for|in)|depending|if|when|aber|außer|je nach|nur (?:mit|bei|wenn)|wenn|"
                                                                                                                r"pero|salvo|solo (?:con|si)|según|sauf|seulement|selon|samo (?:uz|sa|ako)|osim|zavisno|ovisno)\b", text, re.I))
    if text[0].islower() and block["text"][-1] not in ".!?" and after["kind"] not in ("li", "tr") and block["kind"] != "heading":
        return True   # it goes on where the last one stopped
    return len(text.split()) <= 8 and bool(ad_words.BELONGS.match(text) or ad_words.limits_before(text) or ad_words.WHEN.match(text) and text[0].islower())
