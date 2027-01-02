"""The one prompt compiler for every model (`Prompt Profile`, ADR-0010).

A prompt has three homes: what is in the picture (the caller's content, with each asset's own
line), how it looks (the parts of the board's style, pasted unchanged unless a neutral-ground
photographic reference sheet isolates identity from graded scene light, or a neutral-hour sheet
leaves the style's time of day to the shots made from it), and what the target model needs (its
declarative `prompt:` Prompt Profile in `config/models.yaml`).

When a model record carries no Prompt Profile directives (only `names` / `avoid` / `always`),
`build` and `clip` stay byte-for-byte compatible with minimal test models. When a Prompt Profile is
present, this module applies CTLT camera-first ordering, scope-locked reference wording, positive
photographic micro-realism cues, per-model counter-bias fixes, inverse-priming protection on
`Avoid`, single-shot prose vs timed multi-cut video syntax, and talking-head eye/motion cues —
with zero hardcoded provider, model, or style names.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
import os
from pathlib import Path
import re

from core import data, files

LOOK = ("Drawn", "Colours", "Finish")   # the parts of a style that stand in every prompt, in this order
AVOID = "Avoid"                         # the part that stands only where a model has a place for it
REALISM_TIERS = ("ugc_raw", "documentary_studio", "editorial_cinema", "none")
DEFAULT_REALISM_TIER = "ugc_raw"
_NTH = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
        "eleventh", "twelfth", "thirteenth", "fourteenth")
MAX_MOTION_PROMPT = 1200
OPENING_FRAME_CUE = "is the opening frame of this clip: open directly on {ref}'s exact framing, subjects, and light"
SINGLE_FRAME_CUE = "One single unbroken full-bleed photograph, never a grid or collage."
WIDE_SCALES = frozenset({"ews", "ws", "ls", "extreme_wide", "wide", "long"})
CLOSE_SCALES = frozenset({"mcu", "cu", "ecu", "macro", "close", "close_up", "closeup"})
NATIVE_AUDIO_CUE = (
    "Natural diegetic foley and location ambience matching every visible action; "
    "no background music, no spoken narration, no burned-in subtitles."
)
SILENT_AUDIO_CUE = (
    "Silent visual take: no spoken dialogue, no narration, no background music, "
    "and no burned-in subtitles."
)
SPEECH_AUDIO_CUE = (
    "Natural spoken dialogue matching the scene; no background music and no burned-in subtitles."
)

_STYLIZED_RE = re.compile(
    r"\b(?:cut from felt|felt|3d render|hand-painted|cartoon|anime|watercolor|watercolour|"
    r"folded from paper|paper craft|illustrated|illustration|vector|claymation|cel-shaded|"
    r"oil painting|pixel art|comic book|gouache|woodcut|charcoal sketch|line drawing)\b",
    re.I,
)
_PHOTO_RE = re.compile(
    r"\b(?:photograph|photographic|photoreal|photorealistic|camera|lens|footage|cinematography|"
    r"selfie|studio portrait|35mm|documentary|live-action|skin tone|skin texture|smartphone|"
    r"handheld|candid|iphone|prosumer|dslr|mirrorless)\b",
    re.I,
)
# Clauses that trigger diffusion inverse-priming (naming "plastic skin" pulls models toward plastic skin).
_INVERSE_PRIME_RE = re.compile(
    r"\b(?:plastic|waxy|airbrushed|cgi|uncanny|artificial skin|skin smoothing|smooth(?:ed)? skin|"
    r"beauty filter|retouch(?:ed|ing)?|synthetic film grain|oversharpen(?:ed|ing)?|glossy skin|"
    r"ai[\s-]?look|ai[\s-]?smoothed|wax figure|mannequin|porcelain skin)\b",
    re.I,
)
_LOCKED_CAMERA_RE = re.compile(r"\b(?:locked|static|tripod|fixed|stationary|still camera)\b", re.I)
_TALKING_RE = re.compile(r"\b(?:talk(?:s|ing)?|speak(?:s|ing)?|say(?:s|ing)?|present(?:s|er|ing)?|deliver(?:s|ing)?|dialogue|address(?:es|ing)?|podcast|interview|vlog|explains?)\b", re.I)
_WIDE_FRAMING_RE = re.compile(
    r"\b(?:extreme wide|wide shot|full[\s-]?body|head to toe|distant|at a distance|long shot|"
    r"establishing wide|small and whole|middle distance|walk(?:s|ing)? away|in profile|"
    r"from behind|silhouette(?:d|s)?)\b",
    re.I,
)
_CLOSE_FRAMING_RE = re.compile(
    r"\b(?:close[\s-]?up|closeup|chest[\s-]?up|head[\s-]?and[\s-]?shoulders|tight portrait|extreme close|macro)\b",
    re.I,
)
_FACIAL_PORE_RE = re.compile(
    r"\b(?:pores?|peach fuzz|vellus hair|cheek redness|chapped|under-eye creases|"
    r"limbal ring|t-zone sheen|forehead and cheek|facial asymmetry|raw skin)\b",
    re.I,
)
_DAYLIGHT_WB_RE = re.compile(r"\bneutral daylight white balance\b", re.I)
# Words that set the hour of a picture. A sheet whose head says `neutral_hour: true` is
# the reference of every keyframe and clip made from it: its prompt leaves the style's hour out,
# so that each shot sets its own.
_HOUR_RE = re.compile(
    r"\b(?:(?:golden|blue|magic)[\s-]?hours?|dusk|twilight|sunsets?|sundown|sunrise|dawn|daybreak|morning|midday|"
    r"noon|afternoon|evening|night(?:time|fall|s)?|midnight|after[\s-]dark|"
    r"(?:moon|star|lamp|lantern|candle)[\s-]?(?:light|lit)|(?:low|raking|setting|rising) sun)\b",
    re.I,
)
_SENTENCE_END_RE = re.compile(r"(?<=[.!?])\s+")
_CLAUSE_END_RE = re.compile(r"(?<=[,;:])\s+")
_UNIT_END_RE = re.compile(r"(?<=;)\s+|(?<=,)\s+(?=while\b)")   # the parts of a sentence that stand alone
# Words that put a person, their hands or the one subject of a shot into a picture. A sheet whose
# head says `nobody: true` shows a place with nobody in it: a sentence led by one of these words draws that person
# or subject, so it stays out whole.
_SUBJECT_RE = re.compile(
    r"\b(?:persons?|people|figures?|man|woman|men|women|presenter|they|hands?|"
    r"(?:one|an?|the|this|that)\s+(?:\w+\s+)?(?:subject|object)|subjects?\s+(?:sits?|stands?|holds?))\b",
    re.I,
)
# Negative-space / band or pronoun clauses that lean on a removed subject.
_DANGLING_REF_RE = re.compile(
    r"\b(?:above and below|around|behind|below|beside|over|under)\s+(?:it|them)\b"
    r"|\bband of\s+(?:dark\s+)?(?:wall|sky|floor|shadow)\b",
    re.I,
)
# ...with the words of a body and its skin: elsewhere only the clause that holds one of them stays out.
_BODY_RE = re.compile(
    r"\b(?:human|faces?|eyes|irises|lashes|cheeks?|nose|lips?|mouth|chin|forehead|head|headroom|chest|shoulders|"
    r"knuckles|wrists?|skin|pores?|peach fuzz|hairs?|posture|catchlights)\b",
    re.I,
)
# Signals that a prompt or shot actually involves a human figure or face, rather than
# water, landscape, architecture, tabletop objects, or hands-only close-ups without a face.
_NO_PEOPLE_CUE_RE = re.compile(
    r"\b(?:nobody\s+is\s+in\s+it|with\s+nobody\s+in\s+it|empty\s+of\s+people|no\s+person\b|no\s+people\b)\b",
    re.I,
)
_PERSON_CUE_RE = re.compile(
    r"\b(?:persons?|people|humans?|man|woman|men|women|boys?|girls?|child|children|adults?|"
    r"presenters?|hosts?|speakers?|narrators?|creators?|founders?|guests?|listeners?|"
    r"interviewees?|interviewers?|protagonists?|actors?|actresses?|figures?|"
    r"portraits?|selfies?|headshots?|craftspersons?|craftspeople|artisans?|architects?|"
    r"concierges?|designers?|doctors?|clinicians?|nurses?|patients?|chefs?|baristas?|"
    r"athletes?|runners?|swimmers?|drivers?|engineers?|developers?|customers?|viewers?|"
    r"crowds?|couples?|friends?|family|"
    r"he|she|him|her|his|hers|himself|herself|themselves|someone|somebody|"
    r"facial|eyes|eye\s+contact|eyebrows?|brows?|eyelashes|lashes|irises|cheeks?|jawline|"
    r"forehead|lips|mouth|smile[sd]?|smiling|grin(?:s|ning)?|laugh(?:s|ing|ed)?|"
    r"nod(?:s|ding|ded)?|blink(?:s|ing)?|hairs?|beard|stubble|"
    r"chest[\s-]?up|waist[\s-]?up|head[\s-]?and[\s-]?shoulders|"
    r"in\s+profile|from\s+behind|small\s+and\s+whole|footsteps?|"
    r"faces\s+the\s+(?:front\s+)?(?:camera|lens)|(?:her|his|their|human|person'?s|presenter'?s)\s+face|"
    r"speak(?:s|ing)?|spoke|talk(?:s|ing)?|say(?:s|ing)?|speech:|explain(?:s|ing)?|"
    r"walk(?:s|ing|ed)?|stroll(?:s|ing)?|seated|kneel(?:s|ing)?|listen(?:s|ing|ed)?|"
    r"wear(?:s|ing)|dressed)\b",
    re.I,
)
_NAMED_ACTOR_VERB_RE = re.compile(
    r"\b(?!(?:The|An?|One|Two|Three|Four|Five|This|That|These|Those|Each|Every|Its|No|Nothing|"
    r"Camera|Light|Lighting|Sound|Audio|Join|Continuity|Shot|Single|Wide|Close|Macro|Medium|Extreme|"
    r"Open|Calm|Quiet|Warm|Cool|Soft|Hard|Bright|Dark|Deep|Morning|Midday|Afternoon|Evening|Night|"
    r"Dawn|Dusk|Twilight|Golden|Blue|Water|Wave|Waves|Ripple|Ripples|Steam|Smoke|Mist|Fog|Sun|"
    r"Sunlight|Shadow|Shadows|Wind|Rain|Cloud|Clouds|Sky|Sea|Ocean|Bay|Harbor|Harbour|River|Lake|"
    r"Stone|Limestone|Marble|Wood|Timber|Glass|Porcelain|Ceramic|Metal|Brass|Bottle|Cup|Mug|Kettle|"
    r"Tumbler|Can|Jar|Box|Packet|Sachet|Dropper|Serum|Table|Tabletop|Counter|Desk|Window|Door|Room|"
    r"Kitchen|Studio|Terrace|Balcony|Quay|Pier|Boat|Boats|Lantern|Lanterns|Flame|Coffee|Espresso|"
    r"Tea|Ice|Powder|Liquid|Cream|Crema)\b)"
    r"[A-Z][a-z]{2,}\s+(?:pauses?|crosses|steps|turns|stands|sits|holds|looks|reaches|lifts|adjusts|"
    r"enters|arrives|leans|gazes|watches|waits)\b"
)
# Neutral-ground turnaround layouts ask for a solid neutral light/medium-grey reference ground,
# so Style set/colour-blocked paper sweeps and backdrop prose must stay out.
_NEUTRAL_GROUND_SHEET_RE = re.compile(
    r"\bneutral\s+(?:light|medium|mid)[\s-]?gr[ae]y\s+(?:ground|backdrop|canvas)\b",
    re.I,
)
_SET_BACKDROP_RE = re.compile(
    r"\b(?:paper\s+(?:sweeps?|colours?|colors?|sheets?|fibres?|fibers?|backdrops?)|"
    r"across\s+the\s+paper|coloured\s+sheets?|colored\s+sheets?|"
    r"colour[\s-]?block(?:ed|ing)?|color[\s-]?block(?:ed|ing)?|"
    r"matte\s+blocks?|seamless\s+paper|backdrop\s+softens|"
    r"(?:warm\s+gr[ae]y|off[\s-]?white|soft\s+gr[ae]y|taupe|beige)[^.,;:]*\b(?:grounds?|walls?|surroundings?)|"
    r"one\s+(?:echoing|opposing)\b)\b",
    re.I,
)
_SCALE_TAG_LINE_RE = re.compile(r"^\s*\[([a-z0-9_,\s-]+)\]\s*:?\s*(.+)$", re.I)
_HANDS_CLOSE_SCALES = frozenset({
    "cu", "ecu", "macro", "close", "close_up", "closeup", "extreme_close", "extreme_close_up",
    "hands", "hand", "product", "tabletop", "object", "detail", "insert",
})
_SELFIE_SCALES = frozenset({"ms", "mcu", "medium", "medium_shot", "medium_close_up", "selfie", "portrait", "talking_head"})
_SCALE_ALIASES: dict[str, frozenset[str]] = {
    "ms": _SELFIE_SCALES,
    "mcu": _SELFIE_SCALES,
    "medium": _SELFIE_SCALES,
    "medium_shot": _SELFIE_SCALES,
    "medium_close_up": _SELFIE_SCALES,
    "selfie": _SELFIE_SCALES,
    "portrait": _SELFIE_SCALES,
    "talking_head": _SELFIE_SCALES,
    "cu": _HANDS_CLOSE_SCALES,
    "ecu": _HANDS_CLOSE_SCALES,
    "macro": _HANDS_CLOSE_SCALES,
    "close": _HANDS_CLOSE_SCALES,
    "close_up": _HANDS_CLOSE_SCALES,
    "closeup": _HANDS_CLOSE_SCALES,
    "extreme_close": _HANDS_CLOSE_SCALES,
    "extreme_close_up": _HANDS_CLOSE_SCALES,
    "hands": _HANDS_CLOSE_SCALES,
    "hand": _HANDS_CLOSE_SCALES,
    "product": _HANDS_CLOSE_SCALES,
    "tabletop": _HANDS_CLOSE_SCALES,
    "object": _HANDS_CLOSE_SCALES,
    "detail": _HANDS_CLOSE_SCALES,
    "insert": _HANDS_CLOSE_SCALES,
    "ws": WIDE_SCALES,
    "ews": WIDE_SCALES,
    "ls": WIDE_SCALES,
    "wide": WIDE_SCALES,
    "long": WIDE_SCALES,
    "extreme_wide": WIDE_SCALES,
}
_EXPLICIT_HANDS_NO_FACE_RE = re.compile(
    r"\b(?:hands[\s-]only|no\s+face|without\s+(?:a\s+)?face|face\s+out\s+of\s+frame|overhead\s+tabletop)\b",
    re.I,
)
_SELFIE_FACE_FRAMING_RE = re.compile(
    r"\b(?:front\s+camera|selfie|at\s+arm'?s\s+length|chest[\s-]?up|head[\s-]?and[\s-]?shoulders|"
    r"face\s+(?:about|under|around|two|one|a\s+third)|"
    r"eyes\s+(?:about\s+|just\s+|near\s+)?(?:a\s+third|the\s+upper\s+third)|"
    r"person\s+(?:in\s+medium|faces\s+the|squares\s+up|either\s+squares))\b",
    re.I,
)
_LETTERING_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9'-]*[A-Za-z0-9]|[A-Za-z]{2,}")


class _PromptText(str):
    """Compiled clip string that also carries non-printed shot metadata (`mood`, `omit_drawn`, `scales`)
    into `build()` when callers chain `build(shows=clip(...), ...)`."""

    mood: bool
    omit_drawn: bool
    scales: tuple[str, ...]

    def __new__(
        cls,
        text: str,
        *,
        mood: bool = False,
        omit_drawn: bool = False,
        scales: Iterable[str] = (),
    ) -> _PromptText:
        obj = super().__new__(cls, text)
        obj.mood = mood
        obj.omit_drawn = omit_drawn
        obj.scales = tuple(scales)
        return obj
OCCLUSION = "physical_occlusion"   # a join that passes behind a real object in front of the camera
# Words that a video model reads as an edit effect rather than as a thing in the frame: it draws
# "wipes in" as a screen wipe and "split frame" as two pictures side by side.
WIPE_RE = re.compile(r"\b(?:wip(?:e|es|ed|ing)|split[\s_-]?(?:frames?|screens?))\b", re.I)
_WIPE_PHRASE_RE = re.compile(
    WIPE_RE.pattern + r"(?:\s+(?:in|into|out|on|onto|off|over|across|past|through|behind|by|away|from|to|towards?|of|with)\b)*", re.I)
_DETERMINER_RE = re.compile(r"(?:the|a|an|this|that|these|those|its|his|her|their|our|your|my)\b|\S+'s\b", re.I)
_DEFAULT_MOTION_CUE = (
    "Calm understated documentary delivery facing camera with minimal restrained eyebrow and forehead "
    "movement, relaxed unexaggerated mouth articulation, steady engaged eye contact with occasional "
    "natural blinks, and subtle natural breathing while keeping the exact brightness, exposure, white "
    "balance, and lighting of the reference image completely unchanged."
)


def parts(style: str) -> dict[str, str]:
    """The parts of a style's words: the text under each `## Part`, byte for byte."""
    found = re.split(r"^## +(.+?) *\n", style, flags=re.M)
    return {name: text.strip("\n") for name, text in zip(found[1::2], found[2::2]) if text.strip()}


def _declared_tier(meta: dict | None) -> str:
    """Return a validated `realism_tier` declared in style frontmatter or structured defaults, or ''."""
    if not isinstance(meta, dict):
        return ""
    for raw in (
        meta.get("realism_tier"),
        meta["defaults"].get("realism_tier") if isinstance(meta.get("defaults"), dict) else None,
    ):
        norm = str(raw or "").strip().lower()
        if norm in REALISM_TIERS:
            return norm
    return ""


def is_photographic(style: str, *, meta: dict | None = None) -> bool:
    """Whether a style describes live-action / photographic realism rather than stylized art."""
    if isinstance(meta, dict):
        tier = _declared_tier(meta)
        if tier == "none":
            return False
        medium = str(meta.get("medium") or "").strip().lower()
        if medium in ("photography", "photographic", "photorealistic", "photo", "live-action"):
            return True
        if medium in ("stylized", "illustration", "3d", "animation", "graphic", "cartoon", "anime"):
            return False
        if tier in ("ugc_raw", "documentary_studio", "editorial_cinema"):
            return True
    look = parts(style)
    sample = " ".join(look.get(key, "") for key in ("Drawn", "Finish")).strip()
    if not sample:
        return False
    if _STYLIZED_RE.search(sample):
        return False
    return bool(_PHOTO_RE.search(sample))


def resolve_realism_tier(
    style: str = "",
    *,
    meta: dict | None = None,
    explicit: str | None = None,
    photographic: bool | None = None,
) -> str:
    """Resolve the active `realism_tier` (`ugc_raw`, `documentary_studio`, `editorial_cinema`, or `none`)."""
    norm_explicit = str(explicit or "").strip().lower()
    if norm_explicit in REALISM_TIERS:
        return norm_explicit
    declared = _declared_tier(meta)
    if declared:
        return declared
    is_photo = is_photographic(style, meta=meta) if photographic is None else bool(photographic)
    return DEFAULT_REALISM_TIER if is_photo else "none"


def is_wide_framing(
    shows: str,
    style: str = "",
    *,
    neutral_ground: bool = False,
    scales: tuple[str, ...] | list[str] | None = None,
) -> bool:
    """Whether a shot or scene frames human subjects wide, distant, in profile, from behind,
    in silhouette, or with a wide framing `scale` (`ews`, `ws`) so close-up facial-pore
    directives must be suppressed."""
    if neutral_ground:
        return False
    norm_scales = [str(sc).strip().lower() for sc in (scales or ()) if str(sc).strip()]
    if any(sc in WIDE_SCALES for sc in norm_scales):
        return True
    scene_text = shows or ""
    if _WIDE_FRAMING_RE.search(scene_text):
        return True
    has_close_scale = any(sc in CLOSE_SCALES for sc in norm_scales)
    if style and not (_CLOSE_FRAMING_RE.search(scene_text) or has_close_scale):
        drawn = parts(style).get("Drawn", "")
        if _WIDE_FRAMING_RE.search(drawn):
            return True
    return False


def filter_avoid(avoid: str, policy: str = "standard") -> str:
    """Apply a model's `avoid_policy` (`standard`, `lean`, or `positive_only`) to prevent inverse priming."""
    raw = str(avoid or "").strip()
    if not raw:
        return ""
    mode = str(policy or "standard").strip().lower()
    if mode == "positive_only":
        return ""
    if mode != "lean":
        return raw
    # Split comma/semicolon/newline clauses and drop inverse-priming skin/CGI clichés.
    trailing_period = raw.endswith(".")
    cleaned = raw.rstrip(".")
    clauses = [c.strip() for c in re.split(r"[,;\n]+", cleaned) if c.strip()]
    kept: list[str] = []
    for clause in clauses:
        sub = re.sub(r"^(?:or|and)\s+", "", clause, flags=re.I).strip()
        if not sub or _INVERSE_PRIME_RE.search(sub):
            continue
        kept.append(sub)
    if not kept:
        return ""
    out = ", ".join(kept)
    return f"{out}." if trailing_period else out


def _without_hour(part: str, text: str) -> str:
    """A part of a style without the words that set the hour (`_HOUR_RE`). Colours is a palette
    whose tones stand between commas: only a tone that names the hour goes, so the stone and the
    sand beside a dusk sky stay. Drawn and Finish are prose: a sentence that names the hour goes
    whole, so that no clause is left without the words it leans on."""
    if not _HOUR_RE.search(text):
        return text
    kept = []
    for sentence in _SENTENCE_END_RE.split(text.strip()):
        if not _HOUR_RE.search(sentence):
            kept.append(sentence)
        elif part == "Colours":
            tones = " ".join(c for c in _CLAUSE_END_RE.split(sentence) if not _HOUR_RE.search(c)).rstrip(",;: ")
            if tones:
                kept.append(tones if tones.endswith((".", "!", "?")) else f"{tones}.")
    return " ".join(kept)


_LEADING_CONJ_RE = re.compile(r"^(?:while|whereas|and|but)\s+", re.I)
_PRESENTER_FRAMING_RE = re.compile(
    r"\b(?:locked-off camera at seated eye level|squares up to the lens|eyes near (?:the )?upper third|"
    r"eyes near a third|eye level,?\s*straight on|facing the lens|arm'?s length,?\s*a person faces)\b",
    re.I,
)
_HAND_ENTERING_RE = re.compile(r"\bhand(?:s)?\s+entering\s+from\s+(?:the\s+)?(?:lower|bottom|side)\s+edge\b", re.I)
_EXPLICIT_BRAND_MARK_RE = re.compile(r"\b(?:logo|wordmark|label|branded|lettering|embossed\s+mark|badge)\b", re.I)
_PRODUCT_OBJECT_RE = re.compile(
    r"\b(?:headphone[s]?|ear[\s-]?cup|yoke|kettle|bottle|can|jar|tube|dropper|serum|box|pack(?:et|age)?|"
    r"sachet|tumbler|flask|thermos|mug|watch|phone|smartphone|laptop|keyboard|monitor|tablet|device|"
    r"speaker|camera|lens|machine|appliance|gadget|product|tool|brush|toothbrush|container|carton|case)\b",
    re.I,
)
_OWN_CAMERA_MOVE_RE = re.compile(
    r"\b(?:slow(?:ly)?\s+(?:slide|push|pull|pan|tilt|track|glide|orbit|drift)|dolly|slider|tracking\s+shot|crane|"
    r"handheld\s+(?:camera|move|follow|track|drift)|panning|tilting|pushing\s+in|pulling\s+back|arc\s+around)\b",
    re.I,
)
_DARK_PRACTICAL_LIGHT_RE = re.compile(
    r"\b(?:dark\s+room|pitch\s+dark|screen[\s-]?(?:only|lit|glow)|laptop\s+(?:glow|screen\s+light)|"
    r"dimly\s+lit|low[\s-]?key|night(?:time)?\s+(?:interior|room|scene)|candle[\s-]?light|moon[\s-]?light|"
    r"practical\s+(?:lamp|light|neon)|only\s+lit\s+by|shadows?\s+only)\b",
    re.I,
)
_STUDIO_DAYLIGHT_RE = re.compile(
    r"\b(?:soft\s+window\s+light|window\s+daylight|natural\s+window\s+(?:light|daylight)|"
    r"sunlit|bright\s+daylight|studio\s+key\s+light|keyed\s+by\s+(?:a\s+)?(?:soft\s+)?window|"
    r"clean\s+bright\s+natural\s+window|daylight[\s-]balanced)\b",
    re.I,
)


def _without_locked_camera(text: str) -> str:
    """Strip locked-off / stationary presenter framing clauses when a shot explicitly directs camera motion."""
    if not (_LOCKED_CAMERA_RE.search(text) or _PRESENTER_FRAMING_RE.search(text)):
        return text
    kept: list[str] = []
    for sentence in _SENTENCE_END_RE.split(text.strip()):
        if not (_LOCKED_CAMERA_RE.search(sentence) or _PRESENTER_FRAMING_RE.search(sentence)):
            kept.append(sentence)
            continue
        clauses = _CLAUSE_END_RE.split(sentence)
        surviving = [
            c for c in clauses
            if not (_LOCKED_CAMERA_RE.search(c) or _PRESENTER_FRAMING_RE.search(c))
        ]
        if surviving:
            joined = " ".join(surviving).rstrip(",;: ")
            joined = _LEADING_CONJ_RE.sub("", joined).strip()
            if joined:
                kept.append(joined[0].upper() + joined[1:] + ("" if joined.endswith((".", "!", "?")) else "."))
    return " ".join(kept)


def _without_studio_daylight(text: str) -> str:
    """Strip conflicting window/studio daylight clauses when a shot explicitly directs dark/practical lighting."""
    if not _STUDIO_DAYLIGHT_RE.search(text):
        return text
    kept: list[str] = []
    for sentence in _SENTENCE_END_RE.split(text.strip()):
        if not _STUDIO_DAYLIGHT_RE.search(sentence):
            kept.append(sentence)
            continue
        clauses = _CLAUSE_END_RE.split(sentence)
        surviving = [c for c in clauses if not _STUDIO_DAYLIGHT_RE.search(c)]
        if surviving:
            joined = " ".join(surviving).rstrip(",;: ")
            joined = _LEADING_CONJ_RE.sub("", joined).strip()
            if joined:
                kept.append(joined[0].upper() + joined[1:] + ("" if joined.endswith((".", "!", "?")) else "."))
    return " ".join(kept)


def _without_people(text: str) -> str:
    """A part of a style without its words about people. A sentence, or its part between semicolons, whose lead
    clause names a person, their hands or the one subject of a shot (`_SUBJECT_RE`) goes whole, with the words that
    lean on it (including dangling negative-space/band clauses referencing the dropped subject).
    Elsewhere only a clause that names one, or a body or its skin (`_BODY_RE`), goes: the lens, the light, the
    palette and the materials beside it stay. Removes dangling leading conjunctions (`while`, `and`, `but`) left
    behind when a preceding clause is dropped."""
    def says(words: str) -> bool:
        return bool(_SUBJECT_RE.search(words) or _BODY_RE.search(words))

    if not says(text):
        return text
    kept = []
    prev_dropped_subject = False
    for sentence in _SENTENCE_END_RE.split(text.strip()):
        if not says(sentence):
            if prev_dropped_subject and _DANGLING_REF_RE.search(sentence):
                continue
            prev_dropped_subject = False
            kept.append(sentence)
            continue
        units = []
        dropped_subject = False
        for unit in _UNIT_END_RE.split(sentence):
            clauses = _CLAUSE_END_RE.split(unit)
            if _SUBJECT_RE.search(clauses[0]):
                dropped_subject = True
                continue
            if (dropped_subject or prev_dropped_subject) and _DANGLING_REF_RE.search(unit):
                continue
            surviving: list[str] = []
            dropped_in_unit = False
            for c in clauses:
                if says(c) or ((dropped_subject or prev_dropped_subject) and _DANGLING_REF_RE.search(c)):
                    dropped_in_unit = True
                    continue
                cleaned_c = _LEADING_CONJ_RE.sub("", c.strip()) if (dropped_in_unit or (dropped_subject and not surviving)) else c
                dropped_in_unit = False
                if cleaned_c.strip():
                    surviving.append(cleaned_c)
            left = " ".join(surviving)
            if left:
                units.append(left.rstrip(",:; ") + ";" if unit.endswith(";") else left)
        said = " ".join(units).rstrip(",;: ")
        if said:
            prev_dropped_subject = dropped_subject
            kept.append(said[0].upper() + said[1:] + ("" if said.endswith((".", "!", "?")) else "."))
        else:
            prev_dropped_subject = dropped_subject
    return " ".join(kept)


def _without_skin_and_presenter(text: str) -> str:
    """Strip skin/facial-detail clauses and presenter-facing framing from non-person cutaways & sheets."""
    if not (_BODY_RE.search(text) or _PRESENTER_FRAMING_RE.search(text)):
        return text
    kept: list[str] = []
    for sentence in _SENTENCE_END_RE.split(text.strip()):
        if not (_BODY_RE.search(sentence) or _PRESENTER_FRAMING_RE.search(sentence)):
            kept.append(sentence)
            continue
        units: list[str] = []
        for unit in _UNIT_END_RE.split(sentence):
            if _PRESENTER_FRAMING_RE.search(unit):
                continue
            clauses = _CLAUSE_END_RE.split(unit)
            surviving: list[str] = []
            dropped_prev = False
            for c in clauses:
                if _BODY_RE.search(c) or _PRESENTER_FRAMING_RE.search(c):
                    dropped_prev = True
                    continue
                cleaned_c = _LEADING_CONJ_RE.sub("", c.strip()) if dropped_prev else c
                dropped_prev = False
                if cleaned_c.strip():
                    surviving.append(cleaned_c)
            left = " ".join(surviving)
            if left:
                units.append(left.rstrip(",:; ") + ";" if unit.endswith(";") else left)
        said = " ".join(units).rstrip(",;: ")
        if said:
            kept.append(said[0].upper() + said[1:] + ("" if said.endswith((".", "!", "?")) else "."))
    return " ".join(kept)


def _shows_mentions_person(text: str) -> bool:
    """Whether `text` names or describes a person, presenter, face, or speaking human subject."""
    sample = str(text or "").strip()
    if not sample or _NO_PEOPLE_CUE_RE.search(sample):
        return False
    return bool(_PERSON_CUE_RE.search(sample) or _NAMED_ACTOR_VERB_RE.search(sample))


def _involves_person(shows: str, pictures: list[dict]) -> bool:
    """Whether a prompt binds a human identity/sheet reference or describes a person/face in `shows`."""
    for pic in pictures or ():
        if (
            isinstance(pic, dict)
            and not pic.get("opening_frame")
            and pic.get("people", True)
            and (pic.get("role") in ("identity", "sheet") or pic.get("lock") is True)
        ):
            return True
    return _shows_mentions_person(shows)


def _without_set_backdrops(text: str) -> str:
    """Strip colour-blocked paper, matte-block set, and wall/ground clauses so neutral-ground
    turnaround sheets keep optical/lighting/material cues without colored backdrops leaking in."""
    if not _SET_BACKDROP_RE.search(text):
        return text
    backdrop_unit_re = re.compile(r"(?<=;)\s+|(?<=,)\s+(?=while\b)|\s+(?=while\s+the\s+backdrop\b)", re.I)
    kept: list[str] = []
    for sentence in _SENTENCE_END_RE.split(text.strip()):
        if not _SET_BACKDROP_RE.search(sentence):
            kept.append(sentence)
            continue
        units: list[str] = []
        for unit in backdrop_unit_re.split(sentence):
            if _SET_BACKDROP_RE.search(unit) and unit.lower().startswith("while "):
                continue
            clauses = _CLAUSE_END_RE.split(unit)
            left_clauses: list[str] = []
            for clause in clauses:
                if _SET_BACKDROP_RE.search(clause):
                    continue
                cleaned = re.sub(r"^(?:and|or)\s+", "", clause.strip(), flags=re.I) if left_clauses and clause.strip() else clause
                if cleaned.strip():
                    left_clauses.append(cleaned)
            left = " ".join(c.rstrip() for c in left_clauses).rstrip(",:; ")
            if left and not re.fullmatch(r"[\w\s-]+:", left + (":" if unit.strip().endswith(":") else "")):
                units.append(left + ";" if unit.endswith(";") else left)
            elif left and ":" in unit and len(left_clauses) == 1 and unit.strip().endswith(":"):
                # Keep lead label such as "Mid-key and mostly neutral:" when later clauses survive
                units.append(unit.strip())
        # Re-check lead label without body
        non_header = [u for u in units if not u.endswith(":")]
        if not non_header:
            continue
        said = " ".join(units).rstrip(",;: ")
        said = re.sub(r":\s+and\s+", ": ", said, flags=re.I)
        if said:
            kept.append(said[0].upper() + said[1:] + ("" if said.endswith((".", "!", "?")) else "."))
    return " ".join(kept)


def _expand_scale_tokens(tokens: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for raw in tokens:
        norm = re.sub(r"[\s-]+", "_", str(raw or "").strip().lower())
        if not norm:
            continue
        out.add(norm)
        out.update(_SCALE_ALIASES.get(norm, ()))
    return out


def _select_drawn(
    drawn: str,
    *,
    shows: str,
    scales: list[str],
    effective_people: bool,
    nobody: bool = False,
) -> str:
    """Select scale-appropriate lines from a Style's `Drawn` section.

    Styles may prefix scale-specific lines with `[ms, selfie]: ...` or `[cu, macro, hands]: ...`;
    tag prefixes are always stripped from the compiled prompt and only matching lines are emitted.
    On untagged Styles, explicit close/hands/macro scales without a human face omit selfie-framing
    sentences while keeping camera, surface, and room lines intact.
    """
    raw_lines = drawn.splitlines()
    has_tagged = any(_SCALE_TAG_LINE_RE.match(ln) for ln in raw_lines)
    expanded_scales = _expand_scale_tokens(scales)
    explicit_no_face = bool(_EXPLICIT_HANDS_NO_FACE_RE.search(shows or ""))

    if not has_tagged:
        out_drawn = drawn
        if (expanded_scales & _HANDS_CLOSE_SCALES and not effective_people) or explicit_no_face:
            kept_sentences = [
                s for s in _SENTENCE_END_RE.split(out_drawn.strip())
                if s.strip() and not _SELFIE_FACE_FRAMING_RE.search(s) and not _PRESENTER_FRAMING_RE.search(s)
            ]
            out_drawn = " ".join(kept_sentences)
        # keep hand-entering-from-edge cues out of explicitly medium/wide shots
        if expanded_scales and not (expanded_scales & _HANDS_CLOSE_SCALES) and _HAND_ENTERING_RE.search(out_drawn):
            kept_no_hand = [
                s for s in _SENTENCE_END_RE.split(out_drawn.strip())
                if s.strip() and not _HAND_ENTERING_RE.search(s)
            ]
            out_drawn = " ".join(kept_no_hand)
        return out_drawn

    if expanded_scales:
        target_tags = expanded_scales
    elif explicit_no_face:
        target_tags = set(_HANDS_CLOSE_SCALES)
    elif effective_people:
        target_tags = set(_SELFIE_SCALES)
    elif nobody or _NO_PEOPLE_CUE_RE.search(shows or ""):
        target_tags = set()
    else:
        target_tags = set(_HANDS_CLOSE_SCALES)

    chosen: list[str] = []
    for ln in raw_lines:
        stripped = ln.strip()
        if not stripped:
            continue
        match = _SCALE_TAG_LINE_RE.match(stripped)
        if not match:
            chosen.append(stripped)
            continue
        line_tags = {
            re.sub(r"[\s-]+", "_", tok.strip().lower())
            for tok in match.group(1).split(",")
            if tok.strip()
        }
        if line_tags & target_tags:
            body = match.group(2).strip()
            if body:
                chosen.append(body)
    return " ".join(chosen)


def line(asset: dict) -> str:
    """The one sentence that says what an asset is. It stands unchanged in every prompt that
    shows the asset, so a plan names an asset and never describes it."""
    if not asset.get("signature"):
        return f"{asset['name']}, {asset['what']}."
    return "{name}, {what}, with {signature}.".format(**{word: asset[word] for word in files.WORDS})


def sheet(layout: str, asset: dict) -> str:
    """What is in the picture of an asset's sheet: the layout's words around the asset's line,
    plus optional sheet-only `sheet_notes` that never leak into downstream `line()` prompts."""
    base = layout.replace(data.SLOT, line(asset))
    notes = str(asset.get("sheet_notes") or "").strip()
    return f"{base.rstrip()}\n\n{notes}" if notes else base


def scene(seen: str, assets: list[dict], room=()) -> str:
    """What is in a picture that a plan asks for: what the plan says is seen, then where things
    stand so that the words of its panel have room (`room`, the sentences of the panel's
    layout), then the own line of each asset that it names. The plan names an asset; only the
    line describes it."""
    return "\n".join([seen.strip(), *room, *(line(asset) for asset in assets)])


def wide_talking_head_risk(shots: list[dict], *, has_people: bool) -> bool:
    """Whether a people-bearing talking clip asks for wide/full-body framing that starves face detail."""
    if not has_people:
        return False
    for shot in shots or ():
        if not isinstance(shot, dict):
            continue
        scale = str(shot.get("scale") or "").strip().lower()
        text = f"{shot.get('seen') or ''} {shot.get('camera') or ''}"
        if _TALKING_RE.search(text) and (_WIDE_FRAMING_RE.search(text) or scale in WIDE_SCALES):
            return True
    return False


LANGUAGES = {
    "en": "English",
    "sr": "Serbian",
    "sr-latn": "Serbian (Latin)",
    "sr-cyrl": "Serbian (Cyrillic)",
    "hr": "Croatian",
    "bs": "Bosnian",
    "cnr": "Montenegrin",
    "bhs": "Bosnian/Croatian/Serbian/Montenegrin",
    "es": "Spanish",
    "de": "German",
    "fr": "French",
    "it": "Italian",
    "pt": "Portuguese",
}   # how a prompt names a plan's language

# Languages that share one set of dialects. An Account's dialect goes only with words in a
# language of the Account's own family: Montenegrin ijekavian never rides on an English line.
LANGUAGE_FAMILIES = {"bhs": ("sr", "hr", "bs", "cnr", "bhs", "sh", "me", "mne")}
DIALECT_FAMILIES = {
    "ijekavian": "bhs", "ekavian": "bhs", "ikavian": "bhs",
    "ijekavica": "bhs", "ekavica": "bhs", "ikavica": "bhs",
    "ijekavski": "bhs", "ekavski": "bhs", "ikavski": "bhs",
}


def language_family(code: object) -> str:
    """The family of a language tag: the family that lists its base code, else the base code itself."""
    base = str(code or "").strip().lower().replace("_", "-").split("-")[0]
    return next((family for family, codes in LANGUAGE_FAMILIES.items() if base in codes), base)


def dialect_fits(dialect: object, language: object) -> bool:
    """Whether a dialect can be spoken in a language. A dialect of a known family goes with that
    family only; a dialect that no family lists, or words with no language named, are left alone."""
    family = DIALECT_FAMILIES.get(str(dialect or "").strip().lower())
    return not family or not str(language or "").strip() or language_family(language) == family


def dialect_for(account: dict | None, spoken_language: object, explicit: object = None, *,
                has_explicit: bool = False) -> str | None:
    """The dialect of words in `spoken_language`, or None.

    A dialect that the item itself names wins (`has_explicit`), and an empty one turns it off.
    Otherwise the Account's dialect is inherited only when the words are in a language of the
    Account's own family; words with no language named are in the Account's language.
    """
    if has_explicit:
        return str(explicit or "").strip() or None
    acct = account if isinstance(account, dict) else {}
    dialect = str(acct.get("dialect") or "").strip()
    if not dialect:
        return None
    home = str(acct.get("language") or "").strip()
    spoken = str(spoken_language or "").strip() or home
    if home and language_family(spoken) != language_family(home):
        return None
    return dialect if dialect_fits(dialect, spoken) else None


def _speech_lines(
    says: str | None,
    delivery: str | None,
    language: str | None,
    dialect: str | None = None,
    *,
    to_camera: bool | None = None,
    has_ambience: bool = False,
) -> list[str]:
    if not says:
        return []
    lang_key = str(language or "").strip().lower()
    lang_name = LANGUAGES.get(lang_key) or LANGUAGES.get(lang_key.split("-")[0].split("_")[0]) or language
    clean_dialect = str(dialect or "").strip()
    if clean_dialect and not dialect_fits(clean_dialect, language):
        clean_dialect = ""   # the last guard: a dialect never rides on a language outside its family
    if lang_name and clean_dialect:
        tongue = f" in {lang_name} ({clean_dialect} dialect)"
    elif lang_name:
        tongue = f" in {lang_name}"
    elif clean_dialect:
        tongue = f" ({clean_dialect} dialect)"
    else:
        tongue = ""
    tone = f" Tone: {delivery.strip().rstrip('.')}." if delivery else ""
    if to_camera is False:
        return [
            f"Speech: the speaker delivers these words naturally inside the scene{tongue}, in one take (not addressing the camera).{tone} "
            f'The words: "{says.strip()}"',
            "Preserve the natural diegetic room tone and location ambience alongside the voice; no background music and no subtitles.",
        ]
    if has_ambience:
        return [
            f"Speech: the person in the frame says these words{tongue}, in one take.{tone} "
            f'The words: "{says.strip()}"',
            "Keep the natural diegetic ambience of the scene alongside the voice; no background music and no subtitles.",
        ]
    return [
        f"Speech: the person in the frame says these words to the camera{tongue}, in one take.{tone} "
        f'The words: "{says.strip()}"',
        "No music and no subtitles. The only sound is the voice.",
    ]


def _audio_lines(
    audio_mode: str | None,
    says: str | None,
    delivery: str | None,
    language: str | None,
    dialect: str | None = None,
    *,
    to_camera: bool | None = None,
    has_ambience: bool = False,
) -> list[str]:
    """Compile clip audio intent (`native`, `silent`, `speech`, or legacy default from `says`)."""
    mode = str(audio_mode or "").strip().lower()
    if mode == "native":
        return [NATIVE_AUDIO_CUE]
    if mode == "silent":
        return [SILENT_AUDIO_CUE]
    if mode == "speech":
        return _speech_lines(says, delivery, language, dialect=dialect, to_camera=to_camera, has_ambience=has_ambience) if says else [SPEECH_AUDIO_CUE]
    return _speech_lines(says, delivery, language, dialect=dialect, to_camera=to_camera, has_ambience=has_ambience)


def _voice_lines(needs: dict | None, voices: list[str]) -> list[str]:
    """Whose voice each bound Voice Sample is, by the name that this model gives a recording: how it sounds, and never what it
    says. A recording that the clip follows word for word (`audio_source`) is directed in the shots instead."""
    called = ((needs or {}).get("names") or {}).get("voice")
    if voices and not called:
        raise ValueError("the record of this model names no recording, so no voice can be bound to it")
    if len(voices) == 1:
        track = called.format(n=1)
        return [f"Voice: the person who speaks has the voice from {track}. {track} is that voice, its sound only, not its words: "
                "the same pitch, tone and accent. Only the words written here are spoken."]
    each = " ".join(f"{name} has the voice from {called.format(n=n)}." for n, name in enumerate(voices, 1))
    return [f"Voices: {each} Each recording is that voice, its sound only, not its words: the same pitch, tone and accent. "
            "Only the words written here are spoken."] if voices else []


def described_voice(needs: dict | None, voice: str, line: str, delivery: str = "") -> str:
    """What a model that makes a voice up is asked for: how it sounds and what it says, in the words of its own record."""
    rules = needs or {}
    return rules["described_voice"].format(voice=voice.strip().rstrip("."), delivery=(delivery or rules["delivery"]).strip().rstrip("."),
                                           line=line.strip().replace('"', "'")).strip()


def _shot_clauses(shot: dict) -> str:
    """Format visual, camera, lighting, and diegetic sound for one directed shot, omitting absent fields."""
    seen = str(shot.get("seen") or "").strip()
    camera = f" Camera: {shot['camera'].strip().rstrip('.')}." if shot.get("camera") else ""
    light = f" Light: {shot['lighting'].strip().rstrip('.')}." if shot.get("lighting") else ""
    sound = f" Sound: {shot['sound'].strip().rstrip('.')}." if shot.get("sound") else ""
    return f"{seen}{camera}{light}{sound}"


def _join_lines(shots: list[dict], joins: list[dict] | None) -> list[str]:
    """Compile deterministic join directives sorted by `after_shot` with cumulative cut timestamps."""
    if not joins:
        return []
    ends: list[float] = []
    at = 0.0
    for shot in shots:
        at += float(shot["seconds"])
        ends.append(at)
    ordered = sorted(
        (j for j in joins if isinstance(j, dict) and isinstance(j.get("after_shot"), int) and not isinstance(j.get("after_shot"), bool)),
        key=lambda j: j["after_shot"],
    )
    lines: list[str] = []
    for join in ordered:
        idx = join["after_shot"]
        if not (1 <= idx <= len(ends)):
            continue
        t = _s(ends[idx - 1])
        kind = str(join.get("kind") or "").strip()
        anchor = str(join.get("anchor") or "").strip().rstrip(".")
        bridge = str(join.get("sound_bridge") or "").strip().rstrip(".")
        audio = f"; Audio: {bridge}" if bridge else ""
        if kind.lower() == OCCLUSION:   # one move of the camera, which a model draws in the frame
            lines.append(f"Join {t}s ({kind}): the camera passes close behind {_occluder(anchor)}, which fills the whole "
                         f"frame for a moment, then comes out into the next shot in one continuous move{audio}.")
        else:
            lines.append(f"Join {t}s ({kind}): {anchor}{audio}.")
    return lines


def _occluder(anchor: str) -> str:
    """The object that an occlusion join passes behind, named without the words of an edit effect
    (`WIPE_RE`): "door jamb wipes in" is the door jamb."""
    while found := _WIPE_PHRASE_RE.search(anchor):
        anchor = anchor[:found.start()].strip(" ,;:-") or anchor[found.end():].strip(" ,;:-")
    anchor = anchor or "a foreground object"
    return anchor if _DETERMINER_RE.match(anchor) else f"the {anchor}"


def authored_shots(needs: dict | None, direction: dict | None) -> bool:
    """A Prompt Profile may let an item supply its own complete shot and sound directions."""
    syntax = (needs or {}).get("video_syntax")
    selector = syntax.get("authored_when") if isinstance(syntax, dict) else None
    return bool(selector and isinstance(direction, dict) and all(direction.get(k) == v for k, v in selector.items()))


def resolve_direction_axes(
    needs: dict | None,
    *,
    item_direction: dict | None = None,
    manner_direction: dict | None = None,
    apply_defaults: bool = False,
) -> tuple[list[str], list[dict]]:
    """Resolve declarative `direction_axes` from a model's Prompt Profile (`needs`) with zero hardcoded
    axis, choice, or model names. Merge priority: `item_direction` > `manner_direction` > axis `default`
    (defaults emitted only when `apply_defaults=True` or `needs.get('direction_axes_apply_defaults')`).

    Returns `(resolved_cues, warnings)` where every invalid axis or choice produces a structured warning
    dict (never silently dropped).
    """
    axes = (needs or {}).get("direction_axes") if isinstance(needs, dict) else None
    merged: dict[str, object] = {}
    authored = authored_shots(needs, item_direction)
    if not authored and isinstance(manner_direction, dict):
        merged.update(manner_direction)
    if isinstance(item_direction, dict):
        merged.update(item_direction)
    if authored:
        for key in needs["video_syntax"]["authored_when"]:
            merged.pop(key)

    cues: list[str] = []
    warnings: list[dict] = []

    if not isinstance(axes, dict) or not axes:
        if merged:
            warnings.append({
                "code": "unsupported_direction_axes",
                "axes": sorted(str(k) for k in merged.keys()),
                "message": "This model's Prompt Profile does not declare `direction_axes`.",
            })
        return cues, warnings

    emit_defaults = not authored and bool(apply_defaults or (isinstance(needs, dict) and needs.get("direction_axes_apply_defaults")))
    handled: set[str] = set()

    for axis_name, axis_spec in axes.items():
        if not isinstance(axis_spec, dict):
            continue
        choices = axis_spec.get("choices") if isinstance(axis_spec.get("choices"), dict) else {}
        if axis_name in merged and merged[axis_name] is not None:
            handled.add(axis_name)
            val = str(merged[axis_name]).strip()
            if val not in choices:
                warnings.append({
                    "code": "unknown_direction_value",
                    "axis": axis_name,
                    "value": merged[axis_name],
                    "allowed": sorted(choices.keys()),
                    "message": f"Unknown value `{val}` for direction axis `{axis_name}`; allowed: {', '.join(sorted(choices.keys()))}.",
                })
                continue
            cue_text = str(choices[val]).strip()
            if cue_text:
                cues.append(cue_text)
        elif emit_defaults:
            default_val = str(axis_spec.get("default") or "").strip()
            if default_val and default_val in choices:
                cue_text = str(choices[default_val]).strip()
                if cue_text:
                    cues.append(cue_text)

    for raw_axis in sorted(merged.keys()):
        if raw_axis in handled or merged[raw_axis] is None:
            continue
        warnings.append({
            "code": "unknown_direction_axis",
            "axis": str(raw_axis),
            "value": merged[raw_axis],
            "allowed": sorted(axes.keys()),
            "message": f"Unknown direction axis `{raw_axis}`; allowed: {', '.join(sorted(axes.keys()))}.",
        })

    return cues, warnings


def clip(
    shots: list[dict],
    assets: list[dict],
    *,
    needs: dict | None = None,
    continuous: bool | None = None,
    has_people: bool = False,
    says: str | None = None,
    delivery: str | None = None,
    language: str | None = None,
    dialect: str | None = None,
    photo: bool = False,
    has_end_frame: bool = False,
    realism_tier: str | None = None,
    joins: list[dict] | None = None,
    audio_mode: str | None = None,
    to_camera: bool | None = None,
    continuity_ref: str | None = None,
    mood: bool | None = None,
    omit_drawn: bool | None = None,
    direction: dict | None = None,
    manner_direction: dict | None = None,
    voices: list[str] | tuple[str, ...] = (),
    describe: str | None = None,
) -> str:
    """What happens in a clip that a plan asks for: each shot in order, adapted by the model's
    optional `video_syntax` Prompt Profile (single-shot flowing prose vs explicit timed cuts, or
    directed multi-shot `[start–end]` blocks with lighting/sound/joins/continuity/audio_mode),
    plus anti-statue and talking-head eye/motion cues, then the clip's audio/speech intent,
    followed by each asset's fixed line. A clip that starts on a photo of a real place (`photo`)
    takes the profile's `photo_frame_cue`: keep what the photo shows, and move the camera. `voices` names
    each speaker whose Voice Sample goes with the clip, in the order in which the samples are bound, and `describe` says how
    a voice sounds that is made up here."""
    vs = (needs or {}).get("video_syntax") if isinstance(needs, dict) else None
    authored = authored_shots(needs, direction)
    mode = str(audio_mode or "").strip().lower()
    has_ambience = any(isinstance(s, dict) and bool(str(s.get("sound") or "").strip()) for s in shots)
    audio = _audio_lines(
        audio_mode, says, delivery, language, dialect=dialect, to_camera=to_camera, has_ambience=has_ambience,
    ) + _voice_lines(needs, list(voices)) + ([f"Voice: {describe.strip().rstrip('.')}. The same voice from the first word to the last."] if describe else [])
    if authored:
        if mode == "native":
            audio = []  # Sound is directed per shot. Generic foley instructions can contradict an authored score.
    elif has_end_frame and isinstance(vs, dict) and vs.get("flf_cue"):
        audio = [str(vs["flf_cue"]).strip(), *audio]
    elif photo and isinstance(vs, dict) and vs.get("photo_frame_cue"):
        audio = [str(vs["photo_frame_cue"]).strip(), *audio]
    join_cues = _join_lines(shots, joins)
    continuity = (
        [f"Continuity: {continuity_ref.strip().rstrip('.')}."]
        if isinstance(continuity_ref, str) and continuity_ref.strip()
        else []
    )
    has_cinema = bool(joins) or any(
        isinstance(s, dict) and any(s.get(k) for k in ("lighting", "sound", "scale"))
        for s in shots
    )
    shot_scales = [str(s.get("scale") or "").strip().lower() for s in shots if isinstance(s, dict) and s.get("scale")]
    clip_mood = bool(mood) if mood is not None else (
        bool(shots) and all(isinstance(s, dict) and bool(s.get("mood")) for s in shots)
    )
    clip_omit_drawn = bool(omit_drawn) if omit_drawn is not None else (
        bool(shots) and all(isinstance(s, dict) and bool(s.get("omit_drawn")) for s in shots)
    )

    def _wrap(text: str) -> str:
        if clip_mood or clip_omit_drawn or shot_scales:
            return _PromptText(text, mood=clip_mood, omit_drawn=clip_omit_drawn, scales=shot_scales)
        return text

    if authored:
        lines = ["One continuous take."] if continuous is True else []
        at = 0.0
        for shot in shots:
            end = at + shot["seconds"]
            when = f"[{_s(at)}–{_s(end)}s] " if len(shots) > 1 else ""
            lines.append(when + _shot_clauses(shot))
            at = end
        cues, _ = resolve_direction_axes(needs, item_direction=direction)
        return _wrap("\n".join([*lines, *join_cues, *continuity, *audio, *cues, *(line(asset) for asset in assets)]))

    if not isinstance(vs, dict):
        said, at = [], 0.0
        for n, shot in enumerate(shots, 1):
            end = at + shot["seconds"]
            if has_cinema:
                said.append(f"[{_s(at)}–{_s(end)}s] {_shot_clauses(shot)}")
            else:
                camera = f" Camera: {shot['camera'].strip().rstrip('.')}." if shot.get("camera") else ""
                said.append(f"Shot {n}, {_s(at)} to {_s(end)} s: {shot['seen'].strip()}{camera}")
            at = end
        return _wrap("\n".join([*said, *join_cues, *continuity, *audio, *(line(asset) for asset in assets)]))

    total_s = sum(float(shot["seconds"]) for shot in shots)
    is_single = (len(shots) == 1 and continuous is not False) or continuous is True
    blocks: list[str] = []

    combined_text = " ".join(f"{s.get('seen') or ''} {s.get('camera') or ''}" for s in shots)
    has_wide_scale = any(sc in WIDE_SCALES for sc in shot_scales)
    tier_norm = str(realism_tier or "").strip().lower()
    effective_has_people = bool(has_people) and (
        bool(says)
        or bool(assets)
        or _shows_mentions_person(combined_text)
    )
    lock_cue = str(vs.get("camera_lock_cue") or "").strip() if (effective_has_people and tier_norm != "none") else ""
    shot_lock_flags = [bool(_LOCKED_CAMERA_RE.search(f"{s.get('seen') or ''} {s.get('camera') or ''}")) for s in shots]
    # apply camera_lock_cue take-wide ONLY on single-shot takes or when EVERY shot asks for locked camera;
    # on mixed multi-shot takes, attach it exclusively inside the specific shot that asks for it.
    per_shot_lock = bool(lock_cue) and len(shots) > 1 and any(shot_lock_flags) and not all(shot_lock_flags)
    take_wide_lock = bool(lock_cue) and any(shot_lock_flags) and not per_shot_lock

    def _shot_suffix(shot: dict, is_locked: bool) -> str:
        extras: list[str] = []
        if per_shot_lock and is_locked:
            extras.append(lock_cue)
        # prevent diffusion models from hallucinating gibberish lettering on macro/close object shots
        sc = str(shot.get("scale") or "").strip().lower()
        seen_txt = str(shot.get("seen") or "")
        is_macro_close = (sc in _HANDS_CLOSE_SCALES) or bool(re.search(r"\b(?:macro|extreme close[\s-]?up)\b", seen_txt, re.I))
        if (
            is_macro_close
            and _PRODUCT_OBJECT_RE.search(seen_txt)
            and not _EXPLICIT_BRAND_MARK_RE.search(seen_txt)
            and not _shows_mentions_person(seen_txt)
        ):
            extras.append("Clean, unbranded surfaces with no lettering or logos.")
        return (" " + " ".join(extras)) if extras else ""

    if is_single and vs.get("single_shot") == "prose":
        cameras = [shot["camera"].strip().rstrip(".") for shot in shots if shot.get("camera")]
        lights = [shot["lighting"].strip().rstrip(".") for shot in shots if shot.get("lighting")]
        sounds = [shot["sound"].strip().rstrip(".") for shot in shots if shot.get("sound")]
        cam_part = f" Camera: {cameras[0]}." if cameras else ""
        light_part = f" Light: {'; '.join(lights)}." if lights else ""
        sound_part = f" Sound: {'; '.join(sounds)}." if sounds else ""
        prose = " ".join(shot["seen"].strip() for shot in shots if shot.get("seen"))
        macro_extra = _shot_suffix(shots[0], False) if shots else ""
        blocks.append(f"Single continuous take, 0 to {_s(total_s)} s (no cuts, no jumps).{cam_part}{light_part}{sound_part} {prose}{macro_extra}".strip())
    elif has_cinema:
        at = 0.0
        for shot, is_locked in zip(shots, shot_lock_flags):
            end = at + shot["seconds"]
            blocks.append(f"[{_s(at)}–{_s(end)}s] {_shot_clauses(shot)}{_shot_suffix(shot, is_locked)}")
            at = end
    else:
        at = 0.0
        for n, (shot, is_locked) in enumerate(zip(shots, shot_lock_flags), 1):
            end = at + shot["seconds"]
            camera = f" Camera: {shot['camera'].strip().rstrip('.')}." if shot.get("camera") else ""
            cut = " HARD CUT." if vs.get("multi_shot") == "timed_cuts" and n < len(shots) else ""
            blocks.append(f"Shot {n}, {_s(at)} to {_s(end)} s: {shot['seen'].strip()}{camera}{_shot_suffix(shot, is_locked)}{cut}")
            at = end

    blocks.extend(join_cues)
    blocks.extend(continuity)
    blocks.extend(audio)

    if effective_has_people and tier_norm != "none":
        if take_wide_lock:
            blocks.append(lock_cue)
        if (
            vs.get("talking_head_cue")
            and to_camera is not False
            and mode not in ("native", "silent")
            and (bool(says) or _TALKING_RE.search(combined_text))
            and tier_norm != "editorial_cinema"
            and not _WIDE_FRAMING_RE.search(combined_text)
            and not has_wide_scale
        ):
            blocks.append(str(vs["talking_head_cue"]).strip())

    dir_cues, _ = resolve_direction_axes(
        needs, item_direction=direction, manner_direction=manner_direction,
    )
    if dir_cues:
        blocks.append(" ".join(dir_cues))

    blocks.extend(line(asset) for asset in assets)
    return _wrap("\n".join(b for b in blocks if b))


def motion_prompt(
    direction: str = "",
    *,
    style: str = "",
    needs: dict | None = None,
    assets: list[dict] = (),
    meta: dict | None = None,
    direction_axes: dict | None = None,
    manner_direction: dict | None = None,
) -> str:
    """Build a positive-only, <= 1,200-char acting & motion prompt for audio-driven Presenter Takes.

    Never appends image-generation `## Finish` lighting/camera prose into `motion_prompt`: the
    reference portrait already carries the scene's light, exposure, and camera optics, and feeding
    phrases such as `low-light`, `shadows`, or `auto-exposure drift` into a diffusion presenter
    model causes it to relight or darken the video.
    """
    chunks: list[str] = []
    clean_dir = str(direction or "").strip()
    if clean_dir:
        chunks.append(clean_dir)

    axis_cues, _ = resolve_direction_axes(
        needs, item_direction=direction_axes, manner_direction=manner_direction,
    )
    if axis_cues:
        chunks.extend(axis_cues)

    cues = (needs or {}).get("motion_prompt_cues") if isinstance(needs, dict) else None
    if isinstance(cues, list) and cues:
        chunks.extend(str(c).strip() for c in cues if str(c).strip())
    elif not clean_dir and not axis_cues:
        chunks.append(_DEFAULT_MOTION_CUE)

    if assets:
        # Lock identity AND original reference brightness/exposure/lighting unchanged.
        names = ", ".join(asset["name"] for asset in assets if asset.get("name"))
        if names:
            chunks.append(
                f"Keep {names}'s facial features, natural unretouched skin texture, wardrobe, "
                "and the exact brightness, exposure, and lighting of the reference image unchanged."
            )
    elif style and is_photographic(style, meta=meta):
        chunks.append(
            "Preserve the exact brightness, exposure, white balance, and lighting of the reference image unchanged."
        )

    text = " ".join(chunks).strip()
    if len(text) <= MAX_MOTION_PROMPT:
        return text
    return text[: MAX_MOTION_PROMPT - 1].rstrip() + "…"


def _s(seconds: float) -> str:
    return f"{seconds:g}"


def _cue_items(raw) -> list:
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, (list, tuple)):
        return list(raw)
    return []


def _realism_cues(needs: dict, tier: str, *, people: bool, wide: bool) -> list[str]:
    """Resolve photographic realism cues for `tier`, falling back to legacy `realism_cues` and
    suppressing close-up facial-pore directives on wide or distant framing."""
    if tier == "none" or not people:
        return []
    tiers_map = needs.get("realism_tiers")
    if isinstance(tiers_map, dict) and tier in tiers_map:
        raw = _cue_items(tiers_map.get(tier))
    else:
        raw = _cue_items(needs.get("realism_cues"))
    out: list[str] = []
    for entry in raw:
        text = str(entry).strip()
        if not text:
            continue
        if wide and _FACIAL_PORE_RE.search(text):
            continue
        out.append(text)
    return out


def _bias_fixes(needs: dict, tier: str, *, people: bool, wide: bool) -> list[str]:
    """Resolve declarative `model_bias_fix` rules for `tier` and framing scale without naming any model."""
    if tier == "none":
        return []
    raw = needs.get("model_bias_fix")
    if isinstance(raw, dict):
        entries = _cue_items(raw.get(tier))
    else:
        entries = _cue_items(raw)
    out: list[str] = []
    for entry in entries:
        if isinstance(entry, dict):
            text = str(entry.get("text") or "").strip()
            if not text:
                continue
            allowed = entry.get("tiers")
            if allowed is not None and tier not in {str(t).strip().lower() for t in allowed}:
                continue
            omitted = entry.get("omit_tiers")
            if omitted is not None and tier in {str(t).strip().lower() for t in omitted}:
                continue
            if entry.get("people_only") and not people:
                continue
            if entry.get("close_up_only") and (wide or not people):
                continue
            if wide and _FACIAL_PORE_RE.search(text):
                continue
            out.append(text)
        else:
            text = str(entry).strip()
            if not text:
                continue
            if tier == "editorial_cinema" and _DAYLIGHT_WB_RE.search(text):
                continue
            if wide and _FACIAL_PORE_RE.search(text):
                continue
            out.append(text)
    return out


def build(
    *,
    shows: str,
    style: str,
    needs: dict,
    pictures=(),
    neutral_ground: bool = False,
    neutral_hour: bool = False,
    nobody: bool = False,
    photographic: bool | None = None,
    meta: dict | None = None,
    look: bool = True,
    people: bool = True,
    realism_tier: str | None = None,
    scales: tuple[str, ...] | list[str] | None = None,
    scale: str | None = None,
    mood: bool = False,
    omit_drawn: bool = False,
    single_frame: bool | None = None,
) -> str:
    """One prompt compiled from content (`shows`), board style (`style`), bound references
    (`pictures`), and the target model's declarative Prompt Profile (`needs`). Without `look`
    (a clip that starts on a photo, which already shows the look) the style's parts that draw the
    frame and the realism cues stay out; what to avoid stays in. Without `people` (or when neither
    bound references nor `shows` involves a person/face) the realism cues, which are
    written for skin and faces, stay out; the model's own bias fix stays in. With `mood` or
    `omit_drawn` the style's `Drawn` composition sentences stay out while
    `Colours`, `Finish`, and `Avoid` stay intact. Neutral-ground reference sheets isolate
    the sheet's neutral grey ground from Style set/paper-sweep/colour-block prose. Scale-tagged
    `Drawn` lines emit only the framing line matching `scale`/`scales` or subject kind.
    With `neutral_hour` (a sheet whose head says so) the style's words that set the hour stay out,
    and its palette, materials and optics stay in. With `nobody` (a sheet whose head says so: a
    place with nobody in it) the style's words that draw a person, their hands, the one subject of
    a shot or skin stay out (`_without_people`). `realism_tier` (`ugc_raw`, `documentary_studio`,
    `editorial_cinema`, or `none`) selects tier-appropriate cues and declarative bias rules, while
    wide/distant framing suppresses close-up facial-pore directives across all tiers."""
    style_parts = parts(style)
    needs = needs or {}
    resolved_tier = resolve_realism_tier(style, meta=meta, explicit=realism_tier, photographic=photographic)
    photo = (
        (is_photographic(style, meta=meta) if photographic is None else bool(photographic))
        and look
        and resolved_tier != "none"
    )
    raw_scales: list[str] = []
    if scale and str(scale).strip():
        raw_scales.append(str(scale).strip().lower())
    for sc in (scales if scales is not None else getattr(shows, "scales", None)) or ():
        if str(sc).strip():
            raw_scales.append(str(sc).strip().lower())
    is_mood = bool(mood) or bool(getattr(shows, "mood", False)) or (bool(raw_scales) and all(sc == "mood" for sc in raw_scales))
    is_omit_drawn = bool(omit_drawn) or bool(getattr(shows, "omit_drawn", False))
    active_scales = [sc for sc in raw_scales if sc != "mood"]
    pictures_list = list(pictures)
    effective_people = (
        bool(people)
        and not (is_mood and not _shows_mentions_person(shows))
        and _involves_person(shows, pictures_list)
    )
    medium_norm = str((meta or {}).get("medium") or "").strip().lower() if isinstance(meta, dict) else ""
    explicit_none = str(realism_tier or "").strip().lower() == "none" or _declared_tier(meta) == "none"
    is_stylized = (
        medium_norm in ("stylized", "illustration", "3d", "animation", "graphic", "cartoon", "anime")
        or explicit_none
        or bool(_STYLIZED_RE.search(" ".join(style_parts.get(k, "") for k in ("Drawn", "Finish"))))
    )
    is_neutral_turnaround = bool(_NEUTRAL_GROUND_SHEET_RE.search(shows)) and not is_stylized

    look_parts = {part: text for part, text in style_parts.items() if look or part == AVOID}
    if is_mood or is_omit_drawn or (is_neutral_turnaround and look):
        look_parts.pop("Drawn", None)
    elif "Drawn" in look_parts:
        selected_drawn = _select_drawn(
            look_parts["Drawn"],
            shows=shows,
            scales=active_scales,
            effective_people=effective_people,
            nobody=nobody,
        )
        if selected_drawn:
            look_parts["Drawn"] = selected_drawn
        else:
            look_parts.pop("Drawn", None)
    if is_neutral_turnaround and look:
        look_parts = {
            part: kept
            for part, text in look_parts.items()
            if (kept := text if part == AVOID else _without_set_backdrops(_without_people(text)))
        }
    if neutral_hour:
        look_parts = {part: kept for part, text in look_parts.items()
                      if (kept := text if part == AVOID else _without_hour(part, text))}
    if nobody or (neutral_ground and not people):
        look_parts = {part: kept for part, text in look_parts.items()
                      if (kept := text if part == AVOID else _without_people(text))}
    elif (
        not effective_people
        and look
        and not is_mood
        and not is_omit_drawn
        and bool(_OWN_CAMERA_MOVE_RE.search(shows or ""))
    ):
        # non-person cutaways/inserts naming their own camera move keep the Style's
        # palette (`Colours`) and optical/lighting world while dropping presenter-facing framing
        # (`Drawn`) and facial skin-pore cues (`Finish`).
        look_parts = {
            part: kept
            for part, text in look_parts.items()
            if (kept := text if part in (AVOID, "Colours") else _without_skin_and_presenter(text))
        }
    # Explicit shot-level camera movement or dark/practical lighting always overrides conflicting
    # Board `Drawn` / `Finish` locked-camera or studio window-daylight prose.
    shows_has_own_cam = bool(_OWN_CAMERA_MOVE_RE.search(shows or ""))
    shows_is_dark_practical = bool(_DARK_PRACTICAL_LIGHT_RE.search(shows or ""))
    if look and shows_has_own_cam:
        look_parts = {
            part: kept
            for part, text in look_parts.items()
            if (kept := text if part in (AVOID, "Colours") else _without_locked_camera(text))
        }
    if look and shows_is_dark_practical:
        look_parts = {
            part: kept
            for part, text in look_parts.items()
            if (kept := text if part in (AVOID, "Colours") else _without_studio_daylight(text))
        }
    refs_block = _named(needs, pictures_list)
    order = str(needs.get("order") or "standard").strip().lower()

    blocks: list[str] = [refs_block]
    if neutral_ground and (photo or not is_stylized):
        # Photographic / non-stylized neutral-ground Cast sheets isolate identity or object geometry
        # on flat neutral-grey lighting without Board set/colour leakage (ADR-0010).
        blocks.append(shows)
    elif order == "ctlt" and photo:
        # CTLT photographic order: Camera/Finish + Drawn framing -> Subject/Shows -> Colours.
        camera_lines = [look_parts[p] for p in ("Finish", "Drawn") if p in look_parts]
        if camera_lines:
            blocks.append("\n".join(camera_lines))
        blocks.append(shows)
        if "Colours" in look_parts:
            blocks.append(look_parts["Colours"])
    else:
        blocks.append(shows)
        blocks.append("\n".join(look_parts[part] for part in LOOK if part in look_parts))

    if photo:
        wide = is_wide_framing(
            shows,
            style if (look and "Drawn" in look_parts) else "",
            neutral_ground=neutral_ground,
            scales=active_scales,
        )
        realism_lines = [
            *_realism_cues(needs, resolved_tier, people=effective_people, wide=wide),
            *_bias_fixes(needs, resolved_tier, people=effective_people, wide=wide),
        ]
        if shows_is_dark_practical:
            realism_lines = [
                cleaned
                for rl in realism_lines
                if (cleaned := _without_studio_daylight(rl))
            ]
        if realism_lines:
            blocks.append(" ".join(realism_lines))

    # prevent single-frame keyframe images from inheriting a multi-cell grid/collage from a Cast sheet
    use_single_frame = (
        bool(single_frame)
        if single_frame is not None
        else (not neutral_ground and any(isinstance(p, dict) and p.get("role") == "sheet" for p in pictures_list))
    )
    if photo and use_single_frame and SINGLE_FRAME_CUE not in shows:
        blocks.append(SINGLE_FRAME_CUE)

    if AVOID in look_parts and needs.get("avoid"):
        filtered = filter_avoid(look_parts[AVOID], needs.get("avoid_policy", "standard"))
        if filtered:
            blocks.append(needs["avoid"].format(avoid=filtered))

    always_line = " ".join(needs.get("always") or ())
    if always_line:
        blocks.append(always_line)
    return "\n\n".join(block for block in blocks if block)


def _named(needs: dict, pictures: list[dict]) -> str:
    """Each bound picture by the name that this model gives it, with scope-locked identity wording
    when the model's Prompt Profile declares `reference_lock` and the picture may show a person
    (`people`, true when unsaid): the wording keeps a face, which a place has not. When a picture
    carries `opening_frame: True` (a clip's opening frame bound as reference `Image 1` alongside
    Cast sheets), it receives an explicit opening-frame directive naming that bound picture.
    The Style's pictures that go with a clip (`example: True`) are named together: what to take from
    them, that nobody and nothing in them is in the film, and in which pictures the cast is (`cast`)."""
    if not pictures:
        return ""
    name = (needs.get("names") or {}).get("picture")
    if not name:
        raise ValueError("the record of this model names no picture, so none can be bound to it")
    ref_lock = needs.get("reference_lock")
    opening_cue = str(needs.get("opening_frame_cue") or OPENING_FRAME_CUE).strip().rstrip(".")
    said, examples, people_in = [], [], []
    for i, picture in enumerate(pictures):
        called = name.format(n=i + 1, i=i, nth=_NTH[i] if i < len(_NTH) else f"{i + 1}th")
        if picture.get("cast"):
            people_in.append(called)
        if picture.get("example"):
            examples.append(called)
            continue
        if picture.get("opening_frame") and not picture.get("shows"):
            clause = opening_cue.replace("{ref}", called)
        else:
            clause = str(picture["shows"]).strip().rstrip(".").replace("{ref}", called)
        if (
            not picture.get("opening_frame")
            and ref_lock
            and picture.get("people", True)
            and (picture.get("role") in ("identity", "sheet") or picture.get("lock") is True)
        ):
            clause = str(ref_lock).format(shows=clause, name=picture.get("name", "")).strip().rstrip(".")
        said.append(f"{called[0].upper()}{called[1:]} {clause}.")
    if examples:
        guide = data.guide("style")
        if people_in:
            said.append(guide["bound_cast"].format(refs=_listed(people_in)))
        said.append(guide["bound_clip"].format(refs=_listed(examples)))
    return " ".join(said)


def _listed(names: list[str]) -> str:
    """Names as a sentence lists them: `a`, `a and b`, `a, b and c`."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _ocr_read_text(image_path: Path) -> Iterable[str] | str | None:
    """Best-effort local OCR reader for optional background-lettering checks.
    Returns None cleanly when no local OCR package is installed or if reading fails."""
    if not image_path.is_file():
        return None
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore[import-not-found]
    except Exception:
        RapidOCR = None
    if RapidOCR is not None:
        try:
            engine = RapidOCR()
            result, _ = engine(str(image_path))
            return [str(row[1]) for row in (result or ()) if isinstance(row, (list, tuple)) and len(row) >= 2]
        except Exception:
            return None
    try:
        import pytesseract  # type: ignore[import-not-found]
        from PIL import Image  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        with Image.open(image_path) as img:
            return str(pytesseract.image_to_string(img))
    except Exception:
        return None


def check_unexpected_lettering(
    image_path: str | os.PathLike[str],
    allowed_words: Iterable[str] = (),
    *,
    ocr_fn: Callable[[Path], Iterable[str] | str | None] | None = None,
    min_length: int = 2,
) -> list[str]:
    """Check a picked keyframe or plate for unexpected background lettering or third-party brand
    marks when an OCR backend is available, returning non-blocking warning strings.

    Gracefully returns `[]` when no OCR backend is available, when `image_path` cannot be read,
    or when every detected word matches `allowed_words`.
    """
    try:
        path = Path(image_path)
    except (TypeError, ValueError):
        return []
    reader = ocr_fn or _ocr_read_text
    try:
        raw = reader(path)
    except Exception:
        return []
    if raw is None:
        return []
    chunks = [raw] if isinstance(raw, str) else [str(item) for item in raw if item is not None]
    allowed: set[str] = set()
    for word in allowed_words or ():
        text = str(word or "").strip().lower()
        if not text:
            continue
        allowed.add(text)
        allowed.add(re.sub(r"[^a-z0-9]+", "", text))
        for tok in _LETTERING_WORD_RE.findall(text):
            allowed.add(tok.lower())
            allowed.add(re.sub(r"[^a-z0-9]+", "", tok.lower()))

    unexpected: list[str] = []
    seen_norm: set[str] = set()
    floor = max(2, int(min_length))
    for chunk in chunks:
        for token in _LETTERING_WORD_RE.findall(chunk):
            letters = re.sub(r"[^A-Za-z]+", "", token)
            norm = token.lower()
            compact = re.sub(r"[^a-z0-9]+", "", norm)
            if len(letters) < floor or norm in allowed or compact in allowed or compact in seen_norm:
                continue
            seen_norm.add(compact)
            unexpected.append(token)
    if not unexpected:
        return []
    label = path.name or str(path)
    return [
        f"Unexpected background lettering or brand mark detected in {label}: {', '.join(unexpected)}. "
        "Pick or redraw a clean keyframe so downstream video takes do not inherit third-party marks."
    ]
