"""The colours of a brand, from what a browser saw of its page: the ground, the words, and the one main colour.

`colours_of` takes what was measured (`brand_look.mjs`) and nothing else. Only a strong colour is a main colour. The one colour
of the logo leads, then what people are asked to press, then what covers a part of the page. Where two answers are good it gives
both, for one question to the person. When the page shows none it takes the one that the site shows elsewhere (`elsewhere`: its
icon, its preview picture), or says that there is none: the colour of the text, or a white, is no answer.
"""
from __future__ import annotations

import base64
import math
import re

import cv2
import numpy as np

from adapters import pictures
from adapters.research import brand_crawl

HIGH, FAIR, LOW = "high", "fair", "low"
LOGO, BUTTONS, LINES, PARTS, BEHIND, HEAD = SEEN_ON = "the logo", "the buttons", "its links and headlines", "its coloured parts", "the ground of the logo", "the head of the page"
STOCK = ("#0d6efd", "#007bff", "#007aff", "#0073aa", "#2271b1", "#3b82f6")      # the blue that a building kit gives a page until somebody chooses one
ICON = "its icon"
UNSET = ("#0000ee", "#551a8b")      # the colours that a browser gives a link when the site gives none
BORROWED = re.compile(r"^--(?:swiper|bs|wp|fa|plyr|toastify|mdc|mat)-", re.I)     # colours that came with a program of the page, and not from its owner
CHROMA = 0.045                      # from here on an eye calls it a colour, and not a grey (OKLab)
SAME = 0.075                        # how near two colours are that a person calls the same one (OKLab)
READABLE = 4.5                      # the least contrast of words on their ground


def rgb(colour: str) -> tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def _lab(colour: str) -> np.ndarray:
    """A colour in OKLab, where a distance is about what an eye sees."""
    return pictures.oklab(np.array(rgb(colour), np.float32))


def chroma(colour: str) -> float:
    return float(math.hypot(*_lab(colour)[1:]))


def apart(a: str, b: str) -> float:
    return float(np.linalg.norm(_lab(a) - _lab(b)))


def contrast(a: str, b: str) -> float:
    one, two = sorted((pictures._srgb_rel_lum(*rgb(a)), pictures._srgb_rel_lum(*rgb(b))), reverse=True)
    return (one + .05) / (two + .05)


def strong(colour: str) -> bool:
    """Whether a colour can carry a film: nobody takes it for a black, a grey or a white."""
    light = _lab(colour)[0]
    return chroma(colour) >= (.09 if light > .84 else CHROMA) and light > .2


def _same_hue(a: str, b: str) -> bool:
    """Whether two colours are shades of one, such as a green and a darker green."""
    one, two = _lab(a)[1:], _lab(b)[1:]
    return min(np.hypot(*one), np.hypot(*two)) > .06 and float(one @ two) / (np.hypot(*one) * np.hypot(*two)) > math.cos(math.radians(16))


def _alike(a: str, b: str) -> bool:
    return apart(a, b) < SAME or _same_hue(a, b)


def _hex(text: str) -> str:
    found = re.fullmatch(r"#?([0-9a-f]{6}|[0-9a-f]{3})", (text or "").strip(), re.I)
    return brand_crawl._normalize_hex(found[1]).lower() if found else ""


def listed(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]]) if len(names) > 1 else names[0]


def word(colour: str) -> str:
    """A colour in one word, for a question to a person."""
    light, a, b = _lab(colour)
    if math.hypot(a, b) < CHROMA or light < .2:
        return "black" if light < .35 else "white" if light > .93 else "grey"
    hue = math.degrees(math.atan2(b, a)) % 360
    name = next(name for upto, name in ((12, "pink"), (38, "red"), (75, "orange"), (112, "yellow"), (165, "green"), (215, "turquoise"), (278, "blue"), (338, "purple"), (361, "pink")) if hue < upto)
    if name == "red" and light > .78:
        name = "pink"
    if name in ("orange", "yellow") and light < .6:
        name = "brown"
    return f"dark {name}" if light < .38 and name != "brown" else f"light {name}" if light > .88 and name != "yellow" else name


# --- what is seen ------------------------------------------------------------------------------------------

def grounds(screen: dict, head: bool = False) -> dict[str, int]:
    """The colours that lie behind one screen of a page, by how many points show them, or behind its head alone, without the strip
    of news above it. What the page says of a point counts only where the picture of the screen shows it too: there can be a
    photo, a veil or a film above it."""
    picture = cv2.imdecode(np.frombuffer(base64.b64decode(screen["picture"]), np.uint8), cv2.IMREAD_COLOR)
    out: dict[str, int] = {}
    for x, y, colour, in_head in screen["points"]:
        if head and not (in_head and 40 < y < 260):
            continue
        near = np.median(picture[max(0, y - 2):y + 3, max(0, x - 2):x + 3].reshape(-1, 3), axis=0)[::-1]
        stops = colour.split() if colour.startswith("#") else []
        first = min(stops, key=lambda one: np.abs(near - rgb(one)).max(), default="")
        shown = first if first and (np.abs(near - rgb(first)).max() < 14 or len(stops) > 1 and apart("#%02x%02x%02x" % tuple(int(v) for v in near), first) < SAME) else "other" if head else None
        if shown:
            out[shown] = out.get(shown, 0) + 1
    return out


def shares(picture: np.ndarray) -> dict[str, float]:
    """The colours of a logo, each with how much of the logo stands in it."""
    solid = picture[picture[:, :, 3] > 200][:, :3]
    if len(solid) < 20:
        return {}
    solid = solid[:: max(1, len(solid) // 20_000)].astype(np.float32)
    count = min(5, len(np.unique(solid, axis=0)))
    cv2.setRNGSeed(0)
    _, labels, centres = cv2.kmeans(solid, count, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 3, cv2.KMEANS_PP_CENTERS)
    many = np.bincount(labels.ravel(), minlength=count) / len(labels)
    out = {}
    for n, much in enumerate(many):
        if much > .04:
            near = solid[labels.ravel() == n]
            exact, times = np.unique(near.astype(np.uint8), axis=0, return_counts=True)      # the colour itself, not a mean of its soft edges
            colour = "#%02x%02x%02x" % tuple(int(v) for v in exact[times.argmax()][::-1])
            out[colour] = round(out.get(colour, 0) + float(much), 3)
    return out


def own_colour(logo: dict[str, float]) -> str | None:
    """The one colour of a logo: half of what is coloured in it has it, and it is a flat colour. A logo in many colours, or in a
    play of light such as the gold of an anniversary, names none, and what looks black to an eye is none."""
    coloured = {colour: much for colour, much in logo.items() if chroma(colour) >= CHROMA and _lab(colour)[0] > .2}
    if not coloured:
        return None

    def beside(one: str, far_: float, hue: bool = False) -> float:
        return sum(much for colour, much in coloured.items() if apart(colour, one) < far_ or hue and _same_hue(colour, one))
    first = max(coloured, key=lambda one: (round(beside(one, SAME, True), 2), coloured[one]))
    alike = beside(first, SAME, True)
    return first if alike >= max(.12, .5 * sum(coloured.values())) and beside(first, .04) >= .65 * alike else None


def flat_colour(blob: bytes) -> str | None:
    """The one strong colour of an icon or a preview picture that is a drawing: a photo has none that lies flat over a part of it."""
    picture = pictures.opened(blob)
    if picture is None:
        return None
    small = cv2.resize(picture, (160, max(8, round(160 * picture.shape[0] / picture.shape[1]))), interpolation=cv2.INTER_NEAREST)
    solid = small[small[:, :, 3] > 200][:, :3]
    if len(solid) < 40:
        return None
    exact, times = np.unique(solid.astype(np.uint8) >> 2, axis=0, return_counts=True)
    found = {"#%02x%02x%02x" % tuple(int(v) << 2 | int(v) >> 4 for v in one[::-1]): many / len(solid) for one, many in zip(exact, times) if many > .08 * len(solid)}
    lively = {colour: much for colour, much in found.items() if strong(colour)}
    first = max(lively, key=lively.get, default=None)
    return first if first and sum(much for colour, much in lively.items() if _alike(colour, first)) >= .7 * sum(lively.values()) else None


# --- the choice -------------------------------------------------------------------------------------------

def colours_of(facts: dict, logo: dict[str, float], on: str = "#ffffff", elsewhere: list[tuple[str, str]] | None = None) -> dict:
    """The ground, the words and the main colour of a page. `logo` holds the colours of the logo by their share, `on` is the ground
    on which it stands, and `elsewhere` are the strong colours that the site shows beside the page, each with where."""
    seen: dict[str, float] = {}
    for n, behind in enumerate(facts["grounds"]):
        for colour, many in behind.items():
            seen[colour] = seen.get(colour, 0) + many * (1.6 if n == 0 else 1)
    whole = sum(seen.values()) or 1.0
    paper = max(seen, key=seen.get, default="#ffffff")
    share = sum(v for c, v in seen.items() if apart(c, paper) < .04) / whole
    texts = {key: much for key, much in facts["texts"].items() if key.split(" ")[0] not in UNSET}
    words = {key.split(" ")[0]: 0.0 for key in texts}
    for key, much in texts.items():
        words[key.split(" ")[0]] += much * (.5 if key.endswith(" link") else 1)
    readable = {c: v for c, v in words.items() if contrast(c, paper) >= READABLE and chroma(c) < .12} or {c: v for c, v in words.items() if contrast(c, paper) >= READABLE}
    enough = .12 * sum(readable.values())     # the strongest of the colours in which much of the text stands
    ink = max((c for c, v in readable.items() if v >= enough), key=lambda c: contrast(c, paper), default="#111111" if contrast("#111111", paper) > contrast("#ffffff", paper) else "#ffffff")

    pressed: dict[str, float] = {}
    for one in facts["buttons"]:
        if not one["foot"]:
            pressed[one["ground"]] = pressed.get(one["ground"], 0) + (1.5 if one["y"] < 900 else .7)
    families = _families(facts, logo, on, seen, texts, pressed, paper, ink)
    named = own_colour({colour: much for colour, much in logo.items() if apart(colour, ink) >= SAME})      # what the words have already is no answer
    if (first := next((one for one in families if named and named in one["also"]), None)):
        shade = max((one for one in pressed if one in first["also"]), key=pressed.get, default=named)
        first["is"] = shade if chroma(shade) > 1.7 * chroma(named) else named      # a dark logo and a bright button in one hue: the bright one is what people remember

    # The one colour of a logo is the brand. Without it, what covers something of the page is: a colour that nobody would miss is not.
    good = [one for one in families if strong(one["is"])]
    worn = [one for one in good if one["much"] >= 1.2 and ({BUTTONS, BEHIND, HEAD} & set(one["from"]) or one["from"].get(PARTS, 0) >= 1.2 or (LOGO in one["from"] and one["from"].get(LINES, 0) >= .6))]
    dark = {colour: much for colour, much in pressed.items() if not strong(colour) and _lab(colour)[0] < .4 and contrast(colour, paper) >= READABLE}      # people are asked to press black
    main = first if first in good else next(iter(worn), None)
    if main and main is not first and LOGO not in main["from"] and not {BEHIND, HEAD} & set(main["from"]) and main["from"].get(PARTS, 0) < 1.2 and 0 < _asked(main, pressed) <= sum(dark.values()):
        main = None      # as many buttons are black, and so is the logo
    if not main and not dark:
        main = next((one for one in good if one["much"] >= .8 and _on_page(one) + one["from"].get(LOGO, 0) >= .5), None)
    rival = _rival(main, [one for one in good if one is not main], pressed) if main else None
    if main is first and rival and LOGO in rival["from"] and apart(rival["is"], ink) >= SAME and _on_page(rival) > _on_page(main):      # a logo in two colours: the one that carries the page leads
        main, rival = rival, main
    if main:
        second = max((one["much"] for one in good if one is not main and apart(one["is"], ink) >= SAME), default=0)
        sure = FAIR if rival else HIGH if len(main["from"]) >= 2 and (main is first or main["much"] > max(3, 1.5 * second)) else FAIR if main is first or main in worn and (main["much"] > 1.25 * second or len(main["from"]) > 1) else LOW
        accent = {"is": main["is"], "sure": sure, "from": listed(sorted(main["from"], key=main["from"].get, reverse=True)[:3])}
        if rival:       # two answers are good, so the person hears of both
            accent["or"] = {"is": rival["is"], "from": listed(sorted(rival["from"], key=rival["from"].get, reverse=True)[:2])}
    else:
        accent = _beside_the_page(elsewhere, next((one for one in good if {LOGO, BUTTONS} & set(one["from"])), None))
    others: list[str] = []      # the other colours of the page, and the other shades of the main one: the person can mean any of them
    for colour in (*([accent["or"]["is"]] if "or" in accent else ()), *(one["is"] for one in good if one["much"] >= .8), *(main["also"] if main else ())):
        if (not accent["is"] or apart(colour, accent["is"]) >= SAME) and all(apart(colour, one) >= SAME for one in others) and min(apart(colour, ink), apart(colour, paper)) > .05:
            others.append(colour)
    return {"accent": accent, "paper": {"is": paper, "sure": HIGH if share > .6 else FAIR if share > .35 else LOW, "from": f"the ground of {share:.0%} of the page"},
            "ink": {"is": ink, "sure": HIGH if readable and readable.get(ink, 0) > .5 * sum(words.values()) else FAIR, "from": "the words on it"}, "others": others[:4]}


def _families(facts: dict, logo: dict, on: str, seen: dict, texts: dict, pressed: dict, paper: str, ink: str) -> list[dict]:
    """The colours of a page with their shades, the likeliest brand first: `is` the one that stands for all, `from` where each was
    seen and how much that says, and `much` all of it together. What is seen brings a colour up. What the site only says of itself
    can speak for one that is there, and for no other."""
    whole, lines = sum(seen.values()) or 1.0, sum(texts.values()) or 1.0
    votes: list[tuple[str, float, str]] = [(colour, 1.2 + 3.6 * much, LOGO) for colour, much in logo.items()]
    votes += [(colour, min(3.2, .3 + much * .9), BUTTONS) for colour, much in pressed.items()]
    votes += [(key.split(" ")[0], min(1.8, 9 * much / lines), LINES) for key, much in texts.items()]
    votes += [(colour, min(2.4, 7 * much / whole), PARTS) for colour, much in seen.items()]
    head = facts.get("head") or {}
    votes += [(colour, min(2.4, 5 * many / sum(head.values())), HEAD) for colour, many in head.items() if colour != "other" and many >= .16 * sum(head.values())]
    behind = next((colour for colour in facts["grounds"][0] if apart(colour, on) < .04), None)      # a ground of the page, and no photo that lies there
    votes += [(behind, .8 if any(chroma(one) >= CHROMA for one in logo) else 1.8, BEHIND)] if behind else []
    says = [(colour, 1.3, "the colour that the site gives a browser") for colour in filter(None, (_hex(facts["theme"]), _hex(facts["mask"])))]
    says += [(colour, .8 if re.search(r"brand|primary", name, re.I) else .4, "its style sheet") for name, colour in facts["vars"].items() if not BORROWED.match(name) and colour not in STOCK]
    out: list[dict] = []
    for colour, weight, source in [*sorted(votes, key=lambda one: (one[2] != LOGO, -one[1])), *says]:
        if chroma(colour) < CHROMA or apart(colour, paper) < .06:
            continue
        family = next((one for one in out if apart(one["is"], colour) < SAME), None) or next((one for one in out if _same_hue(one["is"], colour)), None)
        if family is None and source in SEEN_ON:
            out.append(family := {"is": colour, "best": 0.0, "from": {}, "also": []})
        if family:
            before = family["from"].get(source, 0)
            family["from"][source] = before + weight - 1.2 if source == LOGO and before else max(before, weight)      # two shades of a logo are one part of it
            if source != LOGO and (LOGO not in family["from"] or chroma(colour) > 1.7 * chroma(family["is"])) and (vivid := weight * (1 + 4 * chroma(colour))) > family["best"]:     # a logo says it best, unless it is a pale drawing
                family["is"], family["best"] = colour, vivid
            family["also"].append(colour)
    for one in out:
        one["much"] = sum(one["from"].values()) * (.75 + min(chroma(one["is"]), .2) * 1.8) * (.45 if apart(one["is"], ink) < SAME else 1)     # the words have it already
    return sorted(out, key=lambda one: -one["much"])


def _on_page(family: dict) -> float:
    return sum(much for where, much in family["from"].items() if where in SEEN_ON and where != LOGO)


def _asked(family: dict, pressed: dict[str, float]) -> float:
    return sum(pressed.get(colour, 0) for colour in set(family["also"]))


def _rival(main: dict, rest: list[dict], pressed: dict[str, float]) -> dict | None:
    """The other colour that a person could name as well: more buttons have it, or it covers a good part of the head of the page or of the logo."""
    for one in rest:
        if one["from"].get(BUTTONS, 0) >= max(1.6, main["from"].get(BUTTONS, 0) + .1) or {HEAD, BEHIND} & set(one["from"]) or one["from"].get(LOGO, 0) >= 1.2 + 3.6 * .25:
            return one
    return None


def _beside_the_page(elsewhere: list[tuple[str, str]] | None, hint: dict | None) -> dict:
    """The main colour when the page shows none that carries it: the one on which its icon, its preview picture and its own word for
    its colour agree best. Without one there is none, and the person names it: a black or a white is no answer, also on black buttons."""
    best = max(((colour, [where for other, where in elsewhere or () if _alike(other, colour)]) for colour, _ in elsewhere or ()), key=lambda one: len(one[1]) + (ICON in one[1]), default=None)
    if best:
        return {"is": best[0], "sure": FAIR, "from": f"{listed(best[1])}, because the page itself shows no strong colour", "unseen": listed(best[1])}
    if hint:
        return {"is": hint["is"], "sure": LOW, "from": listed(list(hint["from"])[:2])}
    return {"is": None, "sure": LOW, "from": "nothing: neither the page nor its icon shows a strong colour"}
