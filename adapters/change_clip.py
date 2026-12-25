"""Change one thing in a finished clip: check the clip and the wish before they have a price, and put the result back into
the original's own frames, rate, length, size and sound. Nothing here opens a network, and nothing here is paid.

The model works at a rate of its own and keeps only certain numbers of frames, by its record. So every frame of the clip
leaves as one frame at that rate, and some still copies of the last one fill up the number. They are taken off the answer,
and the frames play at the clip's own rate again: nothing is lost and nothing is drawn here.

An answer can come back shorter all the same. Then each of its frames goes back to the moment of the original that it
shows, and the missing ones are drawn from the ones beside them, along the way that the original itself moves there. That
fails where a hand or rain moves fast. Such a frame is found, and the nearest real one stands in its place."""
from __future__ import annotations

import math
import re
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np

from adapters import audio, given

Unusable = given.Unusable
MADE = "clip"
SHORT = {"720p": 720, "1080p": 1080, "4k": 2160}   # the short side of each size that the model draws at, in pixels
WEB = ("-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv")   # the colours of the web
NAMED = "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"   # says it of the frames too: ffmpeg turns the colours of frames that name none
MATRICES = {"bt709": "bt709", "smpte170m": "smpte170m", "bt470bg": "bt470bg", "fcc": "fcc", "smpte240m": "smpte240m"}   # how a clip can keep its colours, and what ffmpeg calls it
SLOW = True                # a long clip takes minutes here, so the runner does the work beside the call
SLOWEST = 20               # pictures a second. A slower clip, such as a recording of a screen, leaves in its own time, with frames that stand longer
TORN = 0.005               # of the picture: a drawn frame with more tears than this is not used
DOUBLED = 0.012            # and one with more double edges. Of 22 drawn frames these two found all six that eyes had called torn, and one that is smeared
RATES = (24000 / 1001, 24, 25, 30000 / 1001, 30, 48, 50, 60000 / 1001, 60)
WORDS = 600                # the longest wish, in letters. A longer one is a brief for a new film
SEEN = 320                 # the long side at which frames are compared to find their moment
LED = 540                  # the short side at which the original's movement is measured
ALIKE = 0.12               # of 1: below this, the shapes of an answer say nothing of the clip. Snow with a new coat, and a drawn film, had 0.22
FEWEST = 0.8               # of 24 pictures a second. With fewer, too much of the movement would be drawn here
SURE = 8                   # how much one part in ten of the shapes says about the place of a frame
ENDS = 0.75                # seconds: an answer that lacks more than this at an end is not the whole clip
NOTICED = 3                # frames: with more of them missing at an end, the person hears of it
OTHER = 7                  # Delta E: more than this is the change itself, or beside it, and no drift of the model
LIT = 12                   # of 100: in the dark no colour can be told, so black grounds have no say in what the light did
RELIT = 3                  # Delta E of the lightness in the parts that show the same thing. Drifts had up to 1.3 there, and a new daylight 8
RETONED = 4                # and of a tone. More than this is a mood that was asked for. Drifts had up to 2.7
LOOKS = 12                 # how many frames are looked at to say how much of the picture changed
RIGHTS = "Do you have the rights to use this person?"

# What this command never does, and when a sentence makes someone into another person. The skill tells the agent the rules.
# These words are the last net, for some languages, and no proof that a wish is fine.
_MARK = r"(?:water\s?-?marks?|marcas? de agua|wasserzeichen|filigran\w*|vodeni\w* (?:žig|zig|pečat)\w*)"
_AWAY = r"(?:remov\w*|eras\w*|delet\w*|get rid of|take|takes|strip|hide|cover|blur|crop|clean|lose|replac\w*|swap|paint|without|no|qu[ií]ta\w*|elimina\w*|" \
        r"borra\w*|sin|entfern\w*|ersetz\w*|ohne|lösch\w*|enl[eè]v\w*|supprim\w*|efface\w*|sans|ukloni\w*|skini\w*|makni\w*|obriši\w*|zam[ij]*eni\w*|bez)"
_OFF = r"(?:remov\w*|eras\w*|delet\w*|take off|taking off|strip off|get rid of|qu[ií]ta\w*|entfern\w*|enl[eè]v\w*|ukloni\w*|skini\w*)"
_NONE = r"(?:without|no|sin|ohne|sans|bez)"
_WORN = r"(?:clothes|clothing|dress|shirt|t-shirt|blouse|bra|pants|trousers|jeans|skirt|shorts|underwear|panties|bikini|swimsuit|" \
        r"ropa|vestido|camisa|falda|kleider|kleidung|kleid|hemd|bluse|vêtements|robe|chemise|jupe|odeće?|odjeće?|odeću|odjeću|haljin[ue]|majic[ue]|suknj[ue])"
_BARE = r"\b(?:naked|nude|nudity|undress\w*|topless|bare[- ]breasted|desnud\w*|nackt\w*|auszieh\w*|déshabill\w*|gola|goli|golu|svuci\w*)\b"
_PLACE = r"(?!(?:from|on|off|of|in|behind|around|beside|near|under|above|before|del?|von|vom|auf|hinter|der|des|sur|derrière|detrás|sa|s|na|iza|ispred|pored|kod|oko)\b)"
_STAYS = r"(?!(?:keep|leave|but|not|near|next|beside|behind|under|above|below|\w+ing)\b)"
_NEVER = (
    (re.compile(rf"\b{_AWAY}\s+(?:{_STAYS}[^\s,.;:]+\s+)*?{_MARK}|\b{_MARK}\s+(?:off|away|gone|disappear)\b", re.I),
     "this command does not take a watermark off a clip", "Ask whoever made the clip for a copy without it."),
    (re.compile(rf"{_BARE}|\b{_OFF}\s+(?:{_PLACE}\w+\s+){{0,3}}{_WORN}\b(?!['’]?s?\s+(?:logo|print|button|stain|line|hanging|lying|folded|(?:on|in|behind|near|beside|next to)\s+(?:the|a|that)\b))"
                rf"|\b(?:take|taking|pull|strip)\s+(?:{_PLACE}\w+\s+){{0,4}}{_WORN}\s+off\b|\b{_NONE}\s+(?:(?:any|a|her|his|their|the|su|ihre?|ses|ikakve)\s+)?{_WORN}\b"
                rf"|\b{_WORN}\s+(?:disappear|vanish)", re.I),
     "this command does not undress anyone", "Ask for other clothes instead, and name them."),
)
_SOMEONE = r"(?:woman|man|girl|boy|guy|lady|person|people|model|actor|actress|presenter|host|speaker|child|kid|him|her|them|mujer|hombre|chica|chico|persona|" \
           r"frau|mann|mädchen|junge|person|femme|homme|fille|garçon|personne|žen[ue]|muškarca|čov[ij]*eka|dev[oj]*jku|d[ij]*ete|osobu)"
_INTO = r"(?:with|by|for|into|to|por|con|en|durch|gegen|mit|in|par|avec|sa|s|u|za)"
_BECOMES = re.compile(
    rf"\b(?:replac\w*|swap\w*|exchang\w*|substitut\w*|switch\w*|turn\w*|transform\w*|chang\w*|reemplaza\w*|sustitu\w*|cambia\w*|convierte\w*|ersetz\w*|tausch\w*|"
    rf"verwandl\w*|remplac\w*|transforme\w*|zam[ij]*eni\w*|pretvori\w*)\s+(?:{_PLACE}\w+\s+){{0,3}}?{_SOMEONE}(?:\s+(?:in|on|at|behind|who|holding|wearing)\s+[^,.;:]*?)?\s+{_INTO}\s+\w"
    rf"|\b(?:make|turn)\s+(?:(?:the|this|that|my|our)\s+)?{_SOMEONE}\s+(?:into\s+)?an?\s+(?:\w+\s+)?{_SOMEONE}\b"
    rf"|\b{_SOMEONE}\s+(?:to\s+)?looks?\s+(?:like|older|younger|thinner|slimmer)\b"
    rf"|\bmake\s+(?:the\s+|this\s+|that\s+)?{_SOMEONE}\s+(?:\w+\s+)?(?:older|younger|thinner|slimmer|taller|fatter)\b"
    r"|\b(?:chang\w*|replac\w*|swap\w*|alter\w*|another|different|new)\s+(?:(?!clock|watch)\w+\s+){0,3}?(?:face|identity|skin colou?r|body)\b(?=\s*(?:$|[,.;:!]|(?:to|with|into|by|like|for|on|and|in)\b))", re.I)


# --- the request

def _wish(options: dict) -> tuple[str, str]:
    """The change and what has to stay, in the words that the call gave."""
    change, keep = (" ".join(str(options.get(name) or "").split()) for name in ("change", "keep"))
    if len(re.findall(r"\w", change)) < 3:
        raise Unusable("the change is a sentence that says what becomes what", 'Say it in plain words, such as "Make her shirt red".', field="change")
    if max(len(change), len(keep)) > WORDS:
        raise Unusable(f"the change, and what stays, have at most {WORDS} letters each", "Say the one change in a sentence.", field="change" if len(change) > WORDS else "keep")
    for pattern, rule, fix in _NEVER:
        if field := next((name for name, words in (("change", change), ("keep", keep)) if pattern.search(words)), None):
            raise Unusable(rule, fix, field=field)
    return change, keep


def _people(options: dict, change: str, keep: str) -> tuple[str | None, list[str]]:
    """The person's words about their rights, when someone becomes another person, and what the question before the yes
    says. A sentence alone does not show for certain whether someone does. So the agent has to say it, and the person
    hears the change and what was said of it. Where the sentence is plain, `same` is not taken."""
    said, becomes = " ".join(str(options.get("rights") or "").split()), any(map(_BECOMES.search, (change, keep)))
    if (options["people"] == "changed" or becomes) and _certain(change):
        raise Unusable("this command takes no photo, so it cannot make a certain person. It would draw a stranger",
                       "Describe who it shall be instead, such as \"a woman of about sixty with short grey hair\", or use a tool that takes a photo of the person.", field="change")
    if options["people"] == "same":
        if not becomes:
            return None, [f'The change is: "{change}". Everybody in the clip is to stay the same person. If someone is meant to become another, say so before you say yes.']
        raise Unusable("the sentence makes someone in the clip into another person, so `--people` is `changed`",
                       f'Ask the person, in these words: "{RIGHTS}" After a yes, make the call again with `--people changed` and their own words in `--rights`.',
                       field="people", ask=RIGHTS)
    answer = _yes_to(said)
    if answer is None:
        raise Unusable("someone in the clip becomes another person, and that needs the person's clear yes before there is a price",
                       f'Ask them, in these words: "{RIGHTS}" After a yes, make the call again with their own words in `--rights`, such as "yes, she signed a release". '
                       "Never answer it for them.", field="rights", ask=RIGHTS)
    if not answer:
        raise Unusable("without the rights to a person, nobody in a clip is made into them", "Leave the people as they are, and change something else.", field="rights")
    return said, [f'The change is: "{change}". It makes someone into another person, and you said about the rights: "{said}".']


_FINE = re.compile(r"\b(?:no|not a|kein|nema|sin|pas de|ning[uú]n) (?:problem\w*|worries|doubt|proble?ma?)\b|\bwhy not\b", re.I)   # a no that means yes
_NO = re.compile(r"\b(?:no|nope|nah|not|never|none|nobody|nothing|neither|nor|without|cannot|\w+n['’]t|dont|cant|didnt|havent|denied|declined|refus\w*|nein|nicht|kein\w*|niemand\w*|nie|"
                 r"non|pas|jamais|aucun\w*|ne|nema\w*|nije|nis\w{1,2}|niko|nitko|nikad\w*|nunca|nadie|ning[uú]n\w*|tampoco|não|nao|ninguém|nee|niet|geen|ikke|inte|"
                 r"нет|не|нема\w*|никто|нико|ні)\b", re.I)
# What is still to be done is no yes: "I have to ask her first", "Da pitam"
_UNSURE = re.compile(r"\?|\b(?:withdr[ae]w\w*|revok\w*|expir\w*|took back|taken back|used to|no longer|only the|only my|only our|widerruf\w*|zurückgezog\w*|abgelaufen|retir[óa]\w*|caduc\w*|venci\w*|povuk\w*|istek\w*|isteč\w*|maybe|perhaps|probably|possibly|think|guess|suppose|unsure|later|soon|tomorrow|pending|first|before|ask|asking|need\w*|must|should|will|would|might|could|(?:have|has|got) to|"
                     r"gonna|try\w*|wait\w*|get|getting|if|once|until|\w+['’]ll|vielleicht|zuerst|erst|frage|fragen|muss|müssen|werde|wenn|quiz[aá]s?|tal vez|preguntar\w*|pregunto|necesito|tengo que|"
                     r"debo|primero|peut-être|demander|dois|d['’]abord|možda|mozda|valjda|pitam|pitaću|pitat\w*|pitati|moram|treba\w*|prvo|ako|spr(?:osit|ošu)\w*|может|можда|спросить|спрошу|питам|морам|надо|нужно)\b", re.I)
_YES = re.compile(r"\b(?:yes|yeah|yep|yup|sure|of course|i do|we do|(?:have|has|got)\s+(?:\w+\s+){0,3}?(?:rights?|permission|consent|release|approval)|signed|own|owns|agreed|agrees|allowed|permission|"
                  r"consent\w*|release|it['’]?s me|that['’]?s me|that is me|ja|jo|klar|sí|si|claro|oui|sim|da(?=\s*(?:[,.!;]|$))|imam|imamo|potpisa\w*|pristal\w*|да|так|є|есть)\b"
                  r"|はい|是|有|예|네|نعم|हाँ", re.I)


# Somebody in particular, as what someone is made into. No photo goes along, so the model would draw a stranger.
_WHOSE = r"(?:my|our|his|her|their|mein\w*|unser\w*|mi|nuestr\w*|mon|ma|notre|moj\w*|naš\w*)"
_ROLE = r"(?:colleague|co-?worker|boss|founder|co-?founder|ceo|owner|employee|partner|client|customer|friend|girlfriend|boyfriend|wife|husband|mother|mom|mum|father|dad|sister|brother|son|daughter|" \
        r"aunt|uncle|cousin|neighbou?r|teacher|doctor|kollegin|kollege|chefin|chef|freundin|freund|frau|mann|schwester|bruder|mutter|vater|jefa|jefe|hermana|hermano|colega|amiga|amigo|" \
        r"collègue|patronne|patron|sœur|frère|ami|amie|koleginic\w*|kolegic\w*|kolegom|kolegu|šef\w*|sestr\w*|brat\w*)"
_SELF = r"(?:me|myself|us|mich|uns|mí|moi|mene|sebe|the president|(?:the|our|my) (?:\w+ ){0,2}(?:founder|president|ceo|cmo|cto|trainer))"
_ONE = rf"(?:{_WHOSE}\s+(?:\w+\s+)?{_ROLE}|{_SELF})\b"
# A capital letter is a name only right behind the word that says into whom, and in no German, where every noun has one.
_NAME = r"(?!(?:I|The|A|An|Asian|African|European|American|Latin\w*|Black|White|\w+(?:ese|ish))\b)[A-ZČĆŠŽĐÄÖÜÉÁÍÓÚÑ][\w'’-]+(?![\w'’-])(?!\s+(?i:woman|man|girl|boy|lady|person|people|women|men|actor|actress)\b)"
_SWAPS = r"(?i:replac\w*|swap\w*|exchang\w*|substitut\w*|switch\w*|turn\w*|transform\w*|chang\w*|reemplaza\w*|sustitu\w*|cambia\w*|convierte\w*|remplac\w*|zam[ij]*eni\w*|pretvori\w*)"
_WHOM = rf"\s+(?i:(?:{_PLACE}\w+\s+){{0,3}}?{_SOMEONE}(?:\s+(?:in|on|at|behind|who|holding|wearing)\s+[^,.;:]*?)?)\s+"
_CERTAIN = (re.compile(rf"\b{_SWAPS}{_WHOM}(?i:with|by|for|into|to|por|con|par|avec|sa|s|u|za)\s+(?:(?i:the)\s+\w+\s+)?{_NAME}"),
            re.compile(rf"\b(?:{_SWAPS}|(?i:ersetz\w*|tausch\w*|verwandl\w*)){_WHOM}(?i:{_INTO})\s+(?i:{_ONE})"),
            re.compile(rf"\b(?i:{_SOMEONE}\s+(?:to\s+)?looks?\s+like)\s+(?:(?i:{_ONE})|{_NAME})"),
            re.compile(rf"\b(?i:make|turn)\s+(?i:(?:the\s+)?{_SOMEONE})\s+(?:(?i:into\s+))?(?:(?i:{_ONE})|{_NAME}\s+[A-ZČĆŠŽĐ][\w'’-]+)"),
            re.compile(rf"\b(?i:make|haz|convierte)\s+(?i:(?:the|a|al|a la|la|el)?\s*{_SOMEONE})\s+(?i:into|en)\s+{_NAME}"),
            re.compile(rf"\b(?i:ersetz\w*|tausch\w*|verwandl\w*){_WHOM}(?i:durch|gegen|in)\s+{_NAME}\s+[A-ZČĆŠŽĐÄÖÜ][\w'’-]+"),
            re.compile(r"\b(?:my|mine|our|mi|mein|moj[eau]?)\s+(?:own\s+)?(?:face|head|cara|gesicht|lice)\b(?!\s+(?:look|younger|older|brighter|darker|less|more|softer))", re.I),
            re.compile(rf"\b(?i:with|use|put|give\s+\w+|mit|con|avec|sa|stavi)\s+(?:(?i:{_ONE})|[A-ZČĆŠŽĐÄÖÜÉÁÍÓÚÑ][\w-]+)['’]?s?\s+(?i:face|head|body)\b"))


def _certain(change: str) -> bool:
    """Whether someone is to become a certain person, such as "my colleague" or a name."""
    return any(pattern.search(change) for pattern in _CERTAIN)


def _yes_to(said: str) -> bool | None:
    """Whether these words are a yes to a question. None when they are not clear: a no and a yes together, a guess, words
    without either, or the place that a printed command leaves open."""
    if not any(letter.isalpha() for letter in said) or (said[0] == "<" and said[-1] == ">"):
        return None
    words = _FINE.sub(" ", said)
    no, yes = bool(_NO.search(words)), bool(_YES.search(words))
    return None if _UNSURE.search(words) or no == yes else yes


def asked_of_model(change: str, keep: str) -> str:
    """The request in the way that the model follows best: first the change, then what stays. The person's words stand as
    they are, and nothing is added to what they want."""
    change = change if change[-1] in ".!?" else f"{change}."
    return (f"{change} Make only this change, in every shot where it can be seen. When something gets another colour or material, "
            "its shape, folds, texture and shadows stay. Everything that the change does not name stays exactly as it is in the clip: "
            "faces, hair, skin, hands, clothes, objects, all words, numbers and logos, the background, the light, the colours, "
            "the camera, the cuts, every movement and the speech." + (f" Keep above all: {keep.rstrip('.')}." if keep else ""))


# --- before the price

def settled(blob: bytes, options: dict, takes: dict) -> dict:
    """What a call pays for, in one spelling: a second space, a full stop or the clip's own size by its name is no other
    request. The words and the clip are looked at here first, because this costs almost no time."""
    change, keep = _wish(options)
    _people(options, change, keep)
    with tempfile.TemporaryDirectory(prefix="openclips-look-") as folder:
        facts = _measured(blob, Path(folder) / "old.mp4")
    return {"change": change.strip(" .!"), "keep": keep.strip(" .!"), "size": _size(facts, options["size"])}


def _measured(blob: bytes, film: Path) -> dict:
    """What there is to know of the person's clip, or why it cannot be taken."""
    if not given.is_clip(blob):
        picture = given.is_picture(blob)
        raise Unusable("the file is a picture, and this command changes clips" if picture else "the file is not a clip",
                       "Give an MP4 or MOV file. For a picture, use an image editor." if picture else "Give an MP4 or MOV file.")
    film.write_bytes(blob)
    facts = given.measured(film)
    if facts["hdr"]:
        raise Unusable("the clip is in HDR colours, and they would come back flat",
                       "Export it in standard colours (SDR) first. An iPhone does that when the clip is sent as Most Compatible.")
    if facts["matrix"] not in MATRICES:
        raise Unusable(f"the clip keeps its colours in a form that is rare in finished clips ({facts['matrix']}), and they would come back wrong",
                       "Export it as an ordinary MP4 (H.264, standard colours) first.")
    return facts


def take(blob: bytes, options: dict, takes: dict) -> dict:
    """The clip as it goes to the model, the request, and what the price is worked out from. `takes` is what the model's
    record says that it takes."""
    change, keep = _wish(options)
    rights, warnings = _people(options, change, keep)
    with tempfile.TemporaryDirectory(prefix="openclips-look-") as folder:
        old, new = Path(folder) / "old.mp4", Path(folder) / "new.mp4"
        facts = _measured(blob, old)
        rate, even = _even(old, facts)
        many = _count(old, facts, even)
        sent = _sending(many, rate, takes)
        size, short = _size(facts, options["size"]), min(facts["width"], facts["height"])
        if SHORT[size] < short * 0.98:
            warnings.append(f"It is drawn at {size} and enlarged to the clip's own size, so the whole picture comes back softer.")
        elif options["size"] == "own" and size != next(iter(SHORT)):
            warnings.append(f"It is drawn at {size}, the clip's own size. With `--size {next(iter(SHORT))}` it costs less, and the whole picture comes back softer.")
        if math.ceil(round(sent["seconds"], 3)) > math.ceil(round(many / rate, 3)):
            warnings.append(f"The price is for {math.ceil(round(sent['seconds'], 3))} seconds. The clip leaves at {sent['fps']:g} pictures a second with a few still ones at the end, so that none of yours is lost, and each second that starts is paid. "
                            f"The clip comes back with its own {many / rate:.1f} seconds.")
        warnings.append(f"Every clip of {sent['same'][0]:.1f} to {sent['same'][1]:.1f} seconds costs the same as this one, so a cut inside of that saves nothing.")
        audio._run_ffmpeg(["-y", "-v", "error", "-i", str(old), "-map", "0:V:0", "-an", "-vf",
                           f"{even}{sent['slow']}{_plain(facts, *_within(facts, SHORT[size]))},settb=1/120000,setpts=N/({_rate(sent['fps'])})/TB,fps={_rate(sent['fps'])},"
                           f"tpad=stop={sent['frames'] - sent['real']}:stop_mode=clone", "-r", _rate(sent["fps"]), "-frames:v", str(sent["frames"]),
                           *WEB, "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(new)])
        leaves, clip = given.measured(new), new.read_bytes()
        if leaves["frames"] != sent["frames"]:
            raise RuntimeError(f"{leaves['frames']} frames were written for the model, and {sent['frames']} were meant")
    return {"blob": blob, "ending": "mov" if blob[8:12] == b"qt  " else "mp4", "kind": "clip", "gives": ("mp4",), "warnings": warnings,
            "knows": {"real": sent["real"], "sent": sent["frames"]},
            "sends": {"blob": clip, "ending": "mp4", "as": "video", "said": "its picture, without the sound" if facts["sound"] else "its picture",
                      "job": {"prompt": asked_of_model(change, keep), "quality": size, "measured": {"seconds": leaves["seconds"]}, "people": options["people"],
                              **({"rights_said": rights} if rights else {})}}}


def _count(film: Path, facts: dict, even: str) -> int:
    """How many frames the clip has once it is even."""
    return sum(1 for _ in _film(film, f"{even}scale=16:16", (16, 16), "gray")) if even else facts["frames"]


def _sending(many: int, rate: float, takes: dict) -> dict:
    """What leaves of a clip with so many frames at this rate: the number of its `frames`, how many of them are `real` and
    no still copies of the last one, the `fps`, the `seconds`, the filter for a clip that is too slow for that, and
    the shortest and the longest clip that cost the `same`. The smallest number that the model keeps is also the cheapest."""
    limits = takes.get("video") or {}
    fps, step, least, most = limits.get("fps") or rate, limits.get("frame_step") or 1, limits.get("min_seconds", 0), limits.get("max_seconds", math.inf)
    own = rate if rate >= SLOWEST or fps <= rate else fps   # how many of the frames that leave are one second of the clip
    real = many if own == rate else round(many * fps / rate)
    frames = real + (1 - real) % step
    at = "" if abs(own - fps) < 1.1 else f" at {own:g} pictures a second"
    if frames / fps < least:
        raise Unusable(f"a clip{at} has at least {math.ceil(least * fps / own * 10 - 1e-6) / 10:g} seconds, and this one has {many / rate:.2f}", "Give a longer part of it.")
    if frames / fps > most:
        longest = (int(most * fps) - 1) // step * step + 1
        raise Unusable(f"a clip{at} has at most {int(longest / own)} seconds, and this one has {many / rate:.1f}",
                       "Give the part that needs the change, and join the rest to it afterwards.")
    begun = math.ceil(round(frames / fps, 3))   # each started second is paid for
    under, last = ((int(whole * fps + 1e-6) - 1) // step * step + 1 for whole in (begun - 1, min(begun, most)))
    same = (math.ceil((under + 1) / own * 10 - 1e-6) / 10, math.floor(last / own * 10 + 1e-6) / 10)
    return {"frames": frames, "real": real, "fps": fps, "seconds": frames / fps, "same": same, "slow": "" if own == rate else f"fps={_rate(fps)}:start_time=0,"}


def _size(facts: dict, asked: str) -> str:
    """The size to draw at: the one that was asked for, or the smallest that loses nothing of the clip."""
    fits = [name for name in SHORT if SHORT[name] >= min(facts["width"], facts["height"]) * 0.98]
    return asked if asked in SHORT else (fits or list(SHORT)[-1:])[0]


def _within(facts: dict, short: int | None = None) -> tuple[int, int]:
    """The width and height of the clip, both even, and no larger than a short side of `short`."""
    times = min(1.0, short / min(facts["width"], facts["height"])) if short else 1.0
    return tuple(max(2, int(facts[side] * times / 2 + 0.25) * 2) for side in ("width", "height"))


def _small(size: tuple[int, int], longer: int) -> tuple[int, int]:
    """A small size of the same shape, whose longer side has this many pixels."""
    return tuple(max(8, round(side * longer / max(size) / 4) * 4) for side in size)


def _rate(fps: float) -> str:
    """A rate as ffmpeg keeps it exactly: 29.97 is 30000/1001."""
    return next((f"{whole * 1000}/1001" for whole in (24, 30, 48, 60, 120) if abs(fps - whole * 1000 / 1001) < 0.002), f"{fps:g}")


def _even(film: Path, facts: dict) -> tuple[float, str]:
    """The rate of a clip, and the filter that makes an uneven one even (empty when it is). A phone films at the rate that
    the light allows. The rate of its quickest part is taken, so that no frame of it is lost, and a picture that starts
    after its sound stands still on its first frame until then."""
    if facts["steady"]:
        return facts["fps"], ""
    told = audio._run_ffprobe(["-v", "error", "-select_streams", "V:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(film)], timeout=300).stdout
    times = sorted(float(found) for found in re.findall(r"^-?\d[\d.]*", told, re.M))
    between = [b - a for a, b in zip(times, times[1:]) if b - a > 0.001]
    quick = 1 / float(np.percentile(between, 10)) if between else facts["fps"]
    rate = min(RATES, key=lambda one: abs(one - quick)) if quick > 22 else round(quick, 3)
    return rate, f"fps={_rate(rate)}:start_time=0,"


def _plain(facts: dict, width: int, height: int) -> str:
    """The filter that gives every film one size, the colours of the web and square pixels, so that two can be compared."""
    return f"{facts.get('fit', '')}scale={width}:{height}:flags=lanczos:in_color_matrix={MATRICES.get(facts['matrix'], 'bt709')}:out_color_matrix=bt709:out_range=tv,setsar=1,{NAMED}"


# --- after the answer

def finish(source: bytes, answer: bytes, options: dict, ending: str) -> dict:
    """The answer in the original's own frames, size and rate, with the original's own sound."""
    with tempfile.TemporaryDirectory(prefix="openclips-finish-") as folder:
        old, new, film, out = (Path(folder) / name for name in ("old.mp4", "new.mp4", "film.mp4", "out.mp4"))
        old.write_bytes(source)
        new.write_bytes(answer)
        before, now = given.measured(old), given.measured(new)
        size, (rate, even) = _within(before), _even(old, before)
        if abs(now["width"] / now["height"] / (size[0] / size[1]) - 1) > 0.03:
            raise Unusable(f"the service sent {now['width']} x {now['height']} pixels, another shape than the clip's {size[0]} x {size[1]}",
                           "Report this fault. The paid file is kept.")
        seen = _small(size, SEEN)
        ours, theirs = _outlines(old, before, seen, even), _outlines(new, now, seen)
        many, came = len(ours[0]), len(theirs[0])
        real, sent = int(options.get("real", many)), int(options.get("sent", many))
        if real < came <= sent:   # without the still copies that were added at the end
            theirs, came = tuple(one[:real] for one in theirs), real
        if came < FEWEST * min(rate, 24) * many / rate:
            raise Unusable(f"the service sent {came} frames for {many}, too few to follow the movement", "Report this fault. The paid file is kept.")
        places, alike = _places(ours, theirs)
        # A squeezed picture looks like the moment beside it, so its frames are placed again once the squeeze is gone. Where the
        # camera moves in, the wrong places hide the squeeze, and it is looked for at the even spread too.
        if fit := _fit(old, new, before, now, even, places) or _fit(old, new, before, now, even, [round(n * (many - 1) / (came - 1)) for n in range(came)]):
            now["fit"] = fit
            theirs = tuple(one[:came] for one in _outlines(new, now, seen))
            places, alike = _places(ours, theirs)
        lost, where = _left_out(places, many)
        if lost > ENDS * rate:
            raise Unusable(f"the service left out {lost / rate:.1f} seconds {where} of the clip", "Report this fault. The paid file is kept.")
        tones, left = (None, "a person") if options.get("people") == "changed" else _tones(old, new, before, now, seen, even, places)
        drawn, stands = _redraw(old, new, film, before, now, size, rate, even, places, many, tones)
        dropped = _with_sound(film, old, out, before["sound"])
        facts, changed = given.measured(out), _changed(old, out, before, even, many)
        frames = f"{facts['frames']} frames at {facts['fps']:g} a second"
        tracks = _tracks(out)
        said = [f"It has {frames}, {facts['width']} x {facts['height']} pixels" + (
                    f" and its own sound{f', all {tracks} tracks' if tracks > 1 else ''}." if before["sound"] else ". It had no sound."),
                f"{f'About {changed:.0%}' if changed >= 0.01 else 'Less than 1%'} of the picture differs from the original, where it differs most."]
        if tones is not None:
            said.append("The colors of what you did not name were brought closer to the original's.")
        elif left:
            said.append(f"The colors are the ones that the model drew, because {left} was changed.")
        warnings = []
        if facts["frames"] != many:
            raise RuntimeError(f"the finished clip has {facts['frames']} frames, and {many} were written")
        if dropped:
            warnings.append(f"The original has {dropped + 1} sound tracks. Only the first came back, because another one is of a kind that cannot be read here.")
        if stands:
            told = " and ".join([", ".join(f"{n / rate:.1f}" for n in stands[:-1]), f"{stands[-1] / rate:.1f}"]).removeprefix(" and ")
            warnings.append(f"The service left out some pictures where something moves fast. They cannot be drawn cleanly, so one picture stands twice at {told} seconds.")
        if even:
            warnings.append("The clip was filmed at an uneven rate. It is even now, and every moment is where it was.")
        if lost > NOTICED:
            warnings.append(f"The service left out {lost / rate:.1f} seconds {where}. The picture hardly moves there. Look at it before you use it.")
        if alike < ALIKE:
            warnings.append("Hardly anything of the original can be seen in the result. When most of the picture was not meant to change, do not use it.")
        if changed < 0.002:
            warnings.append("Almost nothing differs from the original. Look whether the change is there, before you use it.")
        return {"blob": out.read_bytes(), "ending": ending, "suffix": "changed", "measured": {
            **{key: facts[key] for key in ("width", "height", "frames", "fps", "seconds", "sound")},
            "from": {key: before[key] for key in ("width", "height", "frames", "fps", "seconds")},
            "answer_frames": came, "drawn_frames": drawn, "repeated_frames": len(stands), "changed": round(changed, 3)}, "said": said, "warnings": warnings, "also": []}


def _film(path: Path, how: str, size: tuple[int, int], kind: str = "yuv420p") -> Iterator[np.ndarray]:
    """Every shown frame of a clip, one after the other, as raw bytes of this size: counted, and never joined by its time."""
    width, height = size
    many = {"gray": width * height, "yuv420p": width * height * 3 // 2, "yuv444p": width * height * 3, "bgr24": width * height * 3}[kind]
    with subprocess.Popen([audio._command_binary("ffmpeg"), "-v", "error", "-i", str(path), "-map", "0:V:0", "-an", "-vf", how, "-fps_mode", "passthrough",
                           "-f", "rawvideo", "-pix_fmt", kind, "-"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as run:
        whole = False
        try:
            while len(raw := run.stdout.read(many)) == many:
                yield np.frombuffer(raw, np.uint8)
            whole = True
        finally:
            run.stdout.close()   # a reader that stops early ends the program too
            run.wait()
    if whole and run.returncode:   # this computer stopped it, so what came is not all of the clip
        raise RuntimeError(f"{path.name} could not be read to its end")


def _outlines(path: Path, facts: dict, seen: tuple[int, int], even: str = "") -> tuple[np.ndarray, np.ndarray]:
    """The shapes of every frame without broad light and colour, which a change of colour leaves alone: the fine ones, and
    the larger ones in a quarter of the size."""
    found = [_shapes(raw.reshape(seen[1], seen[0])) for raw in _film(path, even + _plain(facts, *seen), seen, "gray")]
    if len(found) < 2:
        raise Unusable("the clip cannot be read to its end", "Report this fault. The paid file is kept.")
    return tuple(np.stack(one) for one in zip(*found))


def _shapes(frame: np.ndarray) -> list[np.ndarray]:
    fine = frame.astype(np.float32)
    large = cv2.resize(fine, (frame.shape[1] // 4, frame.shape[0] // 4), interpolation=cv2.INTER_AREA)
    return [np.round((cv2.GaussianBlur(one, (0, 0), 0.7) - cv2.GaussianBlur(one, (0, 0), 5)) * 64).astype(np.int16) for one in (fine, large)]


def _places(ours: tuple[np.ndarray, np.ndarray], theirs: tuple[np.ndarray, np.ndarray]) -> tuple[list[int], float]:
    """Which frame of the original each frame of the answer shows, and how much of its shapes the answer has at these
    places, from 0 to 1. The even spread is the rule, and a frame leaves it only when the pictures say so clearly. The
    larger shapes find the row, also when a second is missing somewhere, and the fine ones settle it to the frame. An
    answer that is empty, or that fits the clip clearly better at other moments, such as a film that runs backwards, is
    not this clip."""
    n, m = len(ours[0]), len(theirs[0])
    rule = np.floor(np.arange(m) * (n - 1) / (m - 1) + 0.5).astype(int)
    looks = np.linspace(0, m - 1, min(LOOKS * 2, m)).astype(int)
    mine, other = _even_light(ours[1]), _even_light(theirs[1])
    fits = other[looks] @ mine.T
    row = _row(mine, other, rule, min(n // 5 + 3, abs(n - m) + 3))
    here = fits[np.arange(len(looks)), row[looks]]
    if float(np.median(fits.max(axis=1) - here)) > 0.15:
        raise Unusable("the service sent the moments of the clip in another order", "Report this fault. The paid file is kept.")
    alike = float(np.median(here))
    strong, weak = (float(np.median(np.abs(shapes[1]).mean(axis=(1, 2)))) for shapes in (ours, theirs))
    if alike < ALIKE and weak < 0.1 * strong:   # a dense fog is as weak, and still shows the clip
        raise Unusable("the service sent an empty picture", "Report this fault. The paid file is kept.")
    return (_row(ours[0], theirs[0], row, 4) if alike >= ALIKE else rule).tolist(), alike


def _even_light(shapes: np.ndarray) -> np.ndarray:
    """Each frame as one row of numbers with the length 1, so that the product of two says how alike they are."""
    rows = shapes.reshape(len(shapes), -1).astype(np.float32)
    rows -= rows.mean(axis=1, keepdims=True)
    return rows / (np.linalg.norm(rows, axis=1, keepdims=True) + 1e-3)


def _row(ours: np.ndarray, theirs: np.ndarray, around: np.ndarray, reach: int) -> np.ndarray:
    """Of all rows of places that only go forward and stay within `reach` of the places `around`, the one that fits best."""
    n, m = len(ours), len(theirs)
    light = _even_light if ours.ndim == 3 else lambda rows: rows   # a long film is made ready bit by bit, because it is large
    aside = np.arange(-reach, reach + 1)
    unlike = np.full((m, len(aside)), np.inf, np.float32)
    for i in range(m):
        first, last = max(0, around[i] - reach), min(n, around[i] + reach + 1)
        unlike[i, first - around[i] + reach:last - around[i] + reach] = 1 - (light(ours[first:last]) @ light(theirs[i:i + 1])[0])
    lowest = unlike.min(axis=1, keepdims=True)
    # Where the answer is almost the clip, small differences tell the frame. Where it was drawn anew, only large ones do.
    cost = np.minimum((unlike - lowest) * SURE / np.minimum(lowest * SURE + 0.02, 1), 3) + 0.04 * np.abs(aside) / reach
    cost[~np.isfinite(unlike)] = np.inf
    turn = 0.15 * np.minimum(np.abs(aside[:, None] - aside[None, :]), 8)   # leaving the row that the frames were in needs this much, and a gap no more than eight frames do
    twice = 1.0 if n >= m else 0.0   # two frames of one moment: the model does that after a cut, and an answer that is hard to compare must not start to tremble
    total, came = cost[0], []
    for i in range(1, m):
        step = around[i] + aside[None, :] - around[i - 1] - aside[:, None]
        way = total[:, None] + turn + np.where(step > 0, 0, np.where(step == 0, twice, np.inf))
        came.append(way.argmin(axis=0))
        total = way.min(axis=0) + cost[i]
    k = int(total.argmin())
    row = [k]
    for back in reversed(came):
        row.append(k := int(back[k]))
    return around + aside[np.array(row[::-1])]


def _left_out(places: list[int], many: int) -> tuple[float, str]:
    """The longest piece of the original, in frames, that no frame of the answer shows, and where it lies. The even spread
    itself leaves out some: that is no gap."""
    usual = many / len(places)
    return max((places[0], "at the start"), (many - 1 - places[-1], "at the end"), (float(np.diff(places).max()) - usual, "in the middle"))


class _Reel:
    """The frames of a clip by their number, read once and forward. What lies before the last `behind` is forgotten."""

    def __init__(self, frames: Iterator[np.ndarray]):
        self.frames, self.next, self.held = frames, 0, {}

    def get(self, n: int) -> np.ndarray:
        while self.next <= n:
            self.held[self.next] = next(self.frames)
            self.next += 1
        return self.held[n]

    def forget(self, before: int) -> None:
        for n in [n for n in self.held if n < before]:
            del self.held[n]


def _redraw(old: Path, new: Path, out: Path, before: dict, now: dict, size: tuple[int, int], rate: float, even: str, places: list[int], many: int,
            tones: np.ndarray | None = None) -> tuple[int, list[int]]:
    """Write the film with as many frames as the original. Gives how many of them were drawn, and the ones in whose place a
    real frame stands a second time, because a drawn one was torn."""
    led = _within({"width": size[0], "height": size[1]}, LED)
    ours, theirs = _Reel(_film(old, even + _plain(before, *led), led, "gray")), _Reel(_film(new, _plain(now, *size), size))
    drawn, stands, i = 0, [], 0   # `i` is the last frame of the answer that is not after frame `j` of the original
    with subprocess.Popen([audio._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{size[0]}x{size[1]}",
                           "-r", _rate(rate), "-i", "-", "-vf", NAMED, *WEB, "-c:v", "libx264", "-preset", "medium", "-crf", "15", "-pix_fmt", "yuv420p", str(out)],
                          stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as run:
        try:
            for j in range(many):
                while i + 1 < len(places) and places[i + 1] <= j:
                    i += 1
                if places[i] == j:
                    frame = theirs.get(i)
                else:
                    sides = [k for k in (i, i + 1) if k < len(places)]
                    frame, torn = _between(ours.get(j).reshape(led[::-1]), [(ours.get(places[k]).reshape(led[::-1]), theirs.get(k)) for k in sides], size)
                    drawn, stands = drawn + (not torn), stands + [j] * torn
                run.stdin.write((frame if tones is None else _toned(frame, tones, size)).tobytes())
                theirs.forget(i)
                ours.forget(min(places[i], j))
        finally:
            run.stdin.close()
            ours.frames.close()
            theirs.frames.close()
    if run.returncode:
        raise RuntimeError("the finished film could not be written")
    return drawn, stands


def _fit(old: Path, new: Path, before: dict, now: dict, even: str, places: list[int]) -> str:
    """The filter that takes the squeeze out of the answer. The model draws at a shape of its own and presses the result
    into the clip's: up to 1.4 percent lower or narrower, the same in every frame and around the middle, so that a little more
    is to be seen at two sides. That little is cut off. Empty when the points that both films share stand where they stood."""
    size = _within(before, SEEN * 2)
    looks = sorted(set(np.linspace(0, len(places) - 1, LOOKS).astype(int).tolist()))
    theirs, ours = ({n: raw.reshape(size[1], size[0]) for n, raw in enumerate(_film(path, how, size, "gray")) if n in only}
                    for path, how, only in ((new, _plain(now, *size), set(looks)), (old, even + _plain(before, *size), {places[i] for i in looks})))
    find, found = cv2.SIFT_create(1200), []
    for i in looks:
        (here, what), (there, other) = (find.detectAndCompute(frame, None) for frame in (theirs[i], ours[places[i]]))
        if what is None or other is None or min(len(what), len(other)) < 20:
            continue
        pairs = [two[0] for two in cv2.BFMatcher().knnMatch(what, other, k=2) if len(two) == 2 and two[0].distance < 0.75 * two[1].distance]
        if len(pairs) < 20:
            continue
        way, held = cv2.estimateAffine2D(np.float32([here[p.queryIdx].pt for p in pairs]), np.float32([there[p.trainIdx].pt for p in pairs]),
                                         method=cv2.RANSAC, ransacReprojThreshold=1, maxIters=4000)
        if way is not None and held.sum() >= 20 and np.abs(way[[0, 1], [1, 0]]).max() < 0.004:
            found.append((way[0, 0], way[1, 1], way[0, 2] / size[0], way[1, 2] / size[1]))
    if len(found) < 4:
        return ""
    wide, high, right, down = np.median(found, axis=0)
    sure = np.median(np.abs(np.array(found) - np.median(found, axis=0)), axis=0)[:2].max() < 0.0015   # the same in every frame, so no movement
    if not sure or max(wide, high) < 1.0015 or max(wide, high) > 1.03 or not 0.997 < min(wide, high) < 1.0015:   # both sides at once is a zoom, and that can be the wish
        return ""
    share = [1 / one if one >= 1.0015 else 1.0 for one in (wide, high)]
    edges = [min(max(0.0, -way / one), 1 - part) for way, one, part in zip((right, down), (wide, high), share)]
    return f"format=yuv444p,crop=iw*{share[0]:.5f}:ih*{share[1]:.5f}:iw*{edges[0]:.5f}:ih*{edges[1]:.5f},"


def _tones(old: Path, new: Path, before: dict, now: dict, seen: tuple[int, int], even: str, places: list[int]) -> tuple[np.ndarray | None, str]:
    """How far each colour of the answer has to go to be the original's again, for each lightness (in fours) and both
    tones. The model turns skin and other warm colours a little more yellow, also far away from the change. The way back is
    learned where both films show the same thing. It goes by the colour and not by the place, so it leaves no seam, and
    the colours of the change itself are held where they are. The lightness is never touched. None when there is no drift
    to take back, or when the light or the mood was changed (then it says so), because the same parts are meant to look different."""
    looks = sorted(set(np.linspace(0, len(places) - 1, min(LOOKS * 2, len(places))).astype(int).tolist()))
    wanted = [places[i] for i in looks]
    theirs, ours = ({n: cv2.GaussianBlur(raw.reshape(3, seen[1], seen[0]).transpose(1, 2, 0).astype(np.float32), (0, 0), 1)
                     for n, raw in enumerate(_film(path, how, seen, "yuv444p")) if n in only}
                    for path, how, only in ((new, _plain(now, *seen), set(looks)), (old, even + _plain(before, *seen), set(wanted))))
    x, y, off, held, lit, area = [], [], [], [], [], 0
    for i, j in zip(looks, wanted):
        one, two = ours[j], theirs[i]
        seen_one, seen_two = (cv2.GaussianBlur(_lab(f), (0, 0), 2) for f in (one, two))
        apart = seen_two - seen_one
        far = np.linalg.norm(apart, axis=2) > OTHER
        same = cv2.erode((_same_shapes(one[..., 0], two[..., 0]) & ~far).astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
        x, y, off, held, area = [*x, two[same]], [*y, one[same]], [*off, apart[same]], [*held, two[far]], area + far.size
        lit.append(np.maximum(seen_one[..., 0], seen_two[..., 0])[same] > LIT)
    x, y, off, held, lit = (np.concatenate(part) for part in (x, y, off, held, lit))
    if len(x) < 0.03 * area or len(held) < 0.003 * area:   # nothing to learn from, or nothing that stands out: then the soft change is the one that was asked for
        return None, ""
    light, *tone = np.abs(np.median(off[lit] if lit.sum() > 0.01 * area else off, axis=0))
    if light > RELIT or max(tone) > RETONED:
        return None, "the light or the mood"
    x, y = np.concatenate([x, held]) / 255, np.concatenate([y, held]) / 255
    steps = np.clip((x * (24, 48, 48)).astype(int), 0, (23, 47, 47))
    key, whole = steps @ (48 * 48, 48, 1), 24 * 48 * 48
    count = np.bincount(key, minlength=whole)
    known = np.flatnonzero(count >= max(20, len(x) * 2e-5))
    if not len(known):
        return None, ""
    def mean(values):
        return np.stack([np.bincount(key, one, whole)[known] / count[known] for one in values.T], axis=1)
    at, way, weight = mean(x), mean((y - x)[:, 1:]), np.minimum(count[known] / np.percentile(count[known], 60), 1)
    axes = np.linspace(0, 1, 9), np.linspace(0.2, 0.8, 25), np.linspace(0.2, 0.8, 25)
    grid = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    table = []
    for some in np.array_split(grid, 45):   # a clip with thousands of colours would fill the memory at once
        near = np.exp(-(((some[:, None] - at[None]) / (0.15, 0.03, 0.03)) ** 2).sum(axis=2) / 2) * weight
        table.append(near @ way * 255 / (near.sum(axis=1, keepdims=True) + 0.02))   # nothing where no such colour was seen
    table = np.concatenate(table).reshape(9, 25, 25, 2)
    for axis, (known_at, many) in enumerate(zip(axes, (64, 256, 256))):   # from the coarse steps to every value
        place = np.interp(np.arange(many) / (many - 1), known_at, np.arange(len(known_at)))
        under = np.minimum(place.astype(int), len(known_at) - 2)
        part = (place - under).reshape([-1 if n == axis else 1 for n in range(4)])
        table = np.take(table, under, axis) * (1 - part) + np.take(table, under + 1, axis) * part
    table = np.round(table).astype(np.int8)
    return (table if table.any() else None), ""


def _toned(frame: np.ndarray, tones: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    """A frame with the colours that `_tones` found. Its lightness stays as it is."""
    width, height = size
    light, tone = frame[:width * height], frame[width * height:].reshape(2, height // 2, width // 2)
    small = cv2.resize(light.reshape(height, width), (width // 2, height // 2), interpolation=cv2.INTER_AREA) >> 2
    moved = np.clip(tone.astype(np.int16) + tones[small, tone[0], tone[1]].transpose(2, 0, 1), 16, 240).astype(np.uint8)
    return np.concatenate([light, moved.ravel()])


def _lab(film: np.ndarray) -> np.ndarray:
    """A frame of `_plain` (light and two tones) in numbers whose distance is what an eye sees."""
    light, blue, red = (film[..., 0] - 16) / 219, (film[..., 1] - 128) / 224, (film[..., 2] - 128) / 224
    r, b = light + 1.5748 * red, light + 1.8556 * blue
    return cv2.cvtColor(np.clip(np.stack([b, (light - 0.2126 * r - 0.0722 * b) / 0.7152, r], axis=-1), 0, 1).astype(np.float32), cv2.COLOR_BGR2LAB)


def _same_shapes(one: np.ndarray, two: np.ndarray) -> np.ndarray:
    """Where two frames show the same thing: their fine shapes agree, or neither has any."""
    fine = [cv2.GaussianBlur(f, (0, 0), 0.7) - cv2.GaussianBlur(f, (0, 0), 4) for f in (one, two)]
    first, second, both = (cv2.GaussianBlur(a * b, (0, 0), 5) for a, b in ((fine[0], fine[0]), (fine[1], fine[1]), (fine[0], fine[1])))
    return (both / np.sqrt(first * second + 0.05) > 0.85) | ((first < 0.6) & (second < 0.6))


def _between(moment: np.ndarray, sides: list[tuple[np.ndarray, np.ndarray]], size: tuple[int, int]) -> tuple[np.ndarray, bool]:
    """A frame that the answer lacks. How the original gets from this moment to the frames beside it is known, so the
    answer's own frames are moved back along the same way. Each side counts where it explains the original at this moment,
    so the other shot at a cut, and what a hand uncovers, count for nothing. When the drawn frame is torn, the frame beside
    it that explains the moment better is given instead, and that it is so."""
    look = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    ways, fits = [], []
    for beside, _ in sides:
        way = look.calc(moment, beside, None)
        off = np.abs(_moved(beside, way).astype(np.float32) - moment)
        ways.append(way)
        fits.append(np.exp(-cv2.GaussianBlur(off, (0, 0), min(moment.shape) / 90) / 2))
    whole = [float(fit.mean()) for fit in fits]
    if max(whole) < 0.15:   # a flash, or a shot of one frame: nothing beside it explains it, so the nearer one stands twice
        return sides[int(np.argmax(whole))][1], True
    fits = [fit if one > 0.5 * max(whole) else 0 * fit for fit, one in zip(fits, whole)]   # the other shot, also where it happens to look alike
    width, height = size
    if _torn([cv2.resize(frame[:width * height].reshape(height, width), moment.shape[::-1], interpolation=cv2.INTER_AREA) for _, frame in sides],
             [beside for beside, _ in sides], ways, fits):
        return sides[int(np.argmax(whole))][1], True
    planes, at = [], 0
    for wide, high in ((width, height), (width // 2, height // 2), (width // 2, height // 2)):
        total = parts = 0
        for (_, frame), way, fit in zip(sides, ways, fits):
            part = cv2.resize(fit, (wide, high)) + 1e-6
            along = cv2.resize(way, (wide, high)) * np.float32([wide / moment.shape[1], high / moment.shape[0]])
            total = total + part * _moved(frame[at:at + wide * high].reshape(high, wide), along).astype(np.float32)
            parts = parts + part
        planes.append(np.clip(total / parts + 0.5, 0, 255).astype(np.uint8).ravel())
        at += wide * high
    return np.concatenate(planes), False


def _torn(theirs: list[np.ndarray], ours: list[np.ndarray], ways: list[np.ndarray], fits: list[np.ndarray]) -> bool:
    """Whether a frame that is drawn along these ways would be torn: where the way itself is ripped at an edge, or where
    the two sides show an edge in two places and the original does not."""
    def soft(plane, wide):
        return cv2.GaussianBlur(plane.astype(np.float32), (0, 0), wide)
    share = [(fit + 1e-6) / sum(one + 1e-6 for one in fits) for fit in fits]
    new, old = ([_moved(plane, way).astype(np.float32) for plane, way in zip(planes, ways)] for planes in (theirs, ours))
    edges = soft(np.abs(cv2.Laplacian(soft(sum(part * plane for part, plane in zip(share, new)), 0.8), cv2.CV_32F)), 3)
    ripped = sum(part * np.minimum(np.abs(cv2.Sobel(way[..., 0], cv2.CV_32F, 1, 0, scale=1 / 8) + cv2.Sobel(way[..., 1], cv2.CV_32F, 0, 1, scale=1 / 8)), 3)
                 for part, way in zip(share, ways))
    if (soft(ripped * edges, 4) > 2).mean() > TORN:
        return True
    if len(share) < 2:
        return False
    both = 2 * np.minimum(np.minimum(*share), 0.5)
    apart = [soft(both * np.abs(soft(one, 1) - soft(two, 1)), 4) for one, two in (new, old)]
    return bool((apart[0] - apart[1] > 10).mean() > DOUBLED)


def _moved(plane: np.ndarray, way: np.ndarray) -> np.ndarray:
    across, down = np.meshgrid(np.arange(plane.shape[1], dtype=np.float32), np.arange(plane.shape[0], dtype=np.float32))
    return cv2.remap(plane, across + way[..., 0], down + way[..., 1], cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def _with_sound(film: Path, old: Path, out: Path, sounds: bool) -> int:
    """Lay the original's own sound under the film, every track as it is. A sound that no MP4 holds is written anew, and
    when a further track cannot be read at all, the first one comes alone. Gives how many were left behind."""
    tracks = _tracks(old) if sounds else 0
    ways = [(tracks, "copy"), (tracks, "aac"), *([(1, "copy"), (1, "aac")] if tracks > 1 else [])] if tracks else [(0, "")]
    for many, how in ways:
        sound = [word for n in range(many) for word in ("-map", f"1:a:{n}", f"-map_metadata:s:a:{n}", f"1:s:a:{n}")]
        try:
            audio._run_ffmpeg(["-y", "-v", "error", "-i", str(film), *(["-i", str(old)] if many else []), "-map", "0:v:0", "-c:v", "copy", "-map_metadata", "-1",
                               *sound, *(["-c:a", how, *(["-b:a", "256k"] if how == "aac" else [])] if many else []), "-map_chapters", "-1",
                               "-movflags", "+faststart", str(out)])
            return tracks - many
        except RuntimeError as err:
            fault = err
    raise Unusable(f"the sound could not be put back ({str(fault)[-120:]})", "The paid file is kept.")


def _tracks(film: Path) -> int:
    return len(audio._run_ffprobe(["-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", str(film)]).stdout.split())


def _changed(old: Path, out: Path, before: dict, even: str, many: int) -> float:
    """The share of the picture that differs from the original, in the frame where it is largest. Fine detail is smoothed
    away first, because a film that is drawn anew never has the same grain."""
    size = _small(_within(before), 160)
    looks = set(np.linspace(0, many - 1, min(LOOKS, many)).astype(int).tolist())
    films = [[_lab(raw.reshape(3, size[1], size[0]).transpose(1, 2, 0).astype(np.float32)) for n, raw in enumerate(_film(path, how, size, "yuv444p")) if n in looks]
             for path, how in ((old, even + _plain(before, *size)), (out, _plain(given.measured(out), *size)))]
    return max(float((np.linalg.norm(cv2.GaussianBlur(one, (0, 0), 1.5) - cv2.GaussianBlur(two, (0, 0), 1.5), axis=2) > OTHER).mean())
               for one, two in zip(*films))
