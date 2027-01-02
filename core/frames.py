"""A static frame: one panel of a plan at one size, and the page that it is drawn from.

A plan lists the words of a panel by their role and its sizes by name. Everything else is data
of the platform: a size record gives the pixels, the safe box and the smallest type; a layout of
the kit says where the parts stand, in shares of the frame and with no colour and no typeface
of its own; the board's look file gives the three colours; the fonts are files of the kit's
shelf. This file puts them together as the text of one page. It holds no size, no colour and no
face of its own: only the flat colours of the measured still, and how the eye weighs a colour.

The page is drawn three times from one load: as it is; with every word as a flat bar from the
foot to the top of its capitals, in the colour of its slot, and the logo as a flat box; and as
its font report, one band for each face that it names, in the colour of what the engine says of
that face: loaded from its file, or not. `verify` reads the second still, so a measured row
comes from pixels and never from what the page says, and `edit build` reads the third.
"""
from __future__ import annotations

import html as markup
import json
import math
import re

from core import data, files, fonts, shape
from core.workspace import Workspace

AT = (0.25, 0.75, 0.95)   # the three moments of the page: the frame as it is, its measured still and its font report
# The flat colour of a face's band in the font report: loaded from its file, failed to load, or anything else
# (not asked for, still loading, or not in the page at all). Only `loaded` means that no font of the machine set it.
REPORT = {"loaded": "#ffffff", "error": "#ff0000", "other": "#0000ff"}
# The flat colour of each slot in the measured still, in the order of the layout's slots.
FLAT = ("#ff0000", "#00ff00", "#0000ff", "#ffff00", "#ff00ff", "#00ffff", "#ff8000", "#8000ff")
PIXELS = r"([1-9][0-9]{1,4})x([1-9][0-9]{1,4})"
WHOLE = '<img data-slot="picture" class="whole" alt="" />'   # a panel with no layout: its picture fills the frame
CARRIED = re.compile(r"\*([^*]+)\*")   # the words of a line that carry it stand between two asterisks
DISPLAY = "display"                     # the kit's type token for every word that is read large
CARRY = "carry"                         # the kit's type token for those words; a slot names its own token in `face`


def size(name: str) -> dict | None:
    """The record of a size that a plan names: a size of `packs/sizes/`, or a size in bare
    pixels, which gets the kit's plain margin and its smallest type. None for an unknown name."""
    found = data.size(name)
    if found or not (bare := re.fullmatch(PIXELS, name)):
        return found
    width, height = int(bare.group(1)), int(bare.group(2))
    own, short, cut = data.page(data.STILL)["bare"], min(width, height), math.gcd(width, height)
    margin = round(short * own["margin"])
    return {"name": name, "px": [width, height], "shape": f"{width // cut}:{height // cut}",
            "safe": [margin, margin, width - margin, height - margin], "min_cap": max(1, round(short * own["min_cap"])),
            "evidence": "a size in bare pixels: the kit's own margin"}


def video_size(name: str) -> dict | None:
    """The record of a size as a film uses it. A tall film in bare pixels, such as one that keeps the
    pixels of its clips, goes to the same phones as a named size, and the interface of a channel
    lies over it there. Its words then stay in the part that is free on every channel of that
    shape, which is centred. A picture in bare pixels keeps the kit's plain margin (`size`)."""
    record = size(name)
    if record is None or data.size(name) or stands(*record["px"]) != "tall":
        return record
    width, height = record["px"]
    tall = [one for one in map(data.size, data.sizes()) if stands(*one["px"]) == "tall"]
    off = {one["name"]: abs(one["px"][0] / one["px"][1] - width / height) for one in tall}
    near = min(off.values(), default=1.0)
    if near > SAME_FEED:
        return record
    like = [one for one in tall if off[one["name"]] == near]

    def free(boxes: list[tuple[dict, list]]) -> list[int]:
        """The part that all of the boxes share, each as a share of its own frame, in the pixels of this one."""
        side = max(max(box[0], one["px"][0] - box[2]) / one["px"][0] for one, box in boxes)
        top, bottom = max(box[1] / one["px"][1] for one, box in boxes), min(box[3] / one["px"][1] for one, box in boxes)
        return [round(side * width), round(top * height), width - round(side * width), round(bottom * height)]
    stages = [(one, one["visual_stage"]) for one in like if one.get("visual_stage")]
    return {**record, "safe": free([(one, one["safe"]) for one in like]), **({"visual_stage": free(stages)} if stages else {}),
            "evidence": f"a film in bare pixels: the part that is free on {', '.join(one['name'] for one in like)}"}


SAME_FEED = 0.12   # how far the width-to-height ratio of a tall film may be from a channel's to be shown like it
STANDS = ("tall", "wide", "square")   # the ways a frame can stand
QUALITY = re.compile(r"([1-9][0-9]{2,3})[pP]")   # a clip's quality by the pixels of its short side, such as 720p or 480P


def stands(width: float, height: float) -> str:
    """How a frame stands: `tall`, `wide` or `square`. A layout has a grid for some of them."""
    return "tall" if height > width else "wide" if width > height else "square"


def grids(layout: dict) -> list[str]:
    """The ways a frame can stand that a layout has a grid for: the keys of its `room`. A size
    that stands another way is refused by the plan check, and the guide says so from this list."""
    return [way for way in STANDS if way in (layout.get("room") or {})]


def length(text: str) -> int:
    """How long a line of words is, as a slot's `max` counts it: every character that is read,
    spaces included, and not the asterisks around the words that carry it."""
    return len(spoken(text))


def limit(slot: dict) -> str:
    """The limit of a text slot, as the check's rule and the guide both say it."""
    rows = slot.get("rows", 1)
    return (f"at most {slot['max']} characters in all, spaces included and the asterisks not counted, set in up to "
            f"{rows} row{'' if rows == 1 else 's'}")


def _even(n: float) -> int:
    """Round to the nearest positive even integer so video encoders (yuv420p) never receive odd pixels."""
    return max(2, int(round(n / 2.0)) * 2)


def clip_size(shape: str, resolution: str) -> str | None:
    """The size of a clip in pixels: its shape at the short side of its quality, rounded to even
    pixels on the long side (such as 1280x720 for 16:9 at 720p, or 480x854 for 9:16 at 480p).
    None for a quality that does not name its short side."""
    found = QUALITY.fullmatch(resolution)
    if not found:
        return None
    short, (width, height) = int(found.group(1)), _sides(shape)
    return f"{_even(short * width / height)}x{short}" if width >= height else f"{short}x{_even(short * height / width)}"


def _sides(ratio: str) -> tuple[int, int]:
    width, _, height = ratio.partition(":")
    return int(width), int(height)


def shape_stands(ratio: str) -> str:
    return stands(*_sides(ratio))


def ratio(shape: str) -> float:
    """A ratio such as 16:9 as one number: its width over its height."""
    width, height = _sides(shape)
    return width / height


def frame_id(panel: str, size_name: str) -> str:
    """The name of one frame, which its finished file carries."""
    return f"{panel}-{size_name.replace('/', '-')}"


def spoken(text: str) -> str:
    """The words of a line as they are read: without the marks around the words that carry it."""
    return CARRIED.sub(r"\1", text)


def text_slots(layout: dict) -> dict:
    return {name: slot for name, slot in layout["slots"].items() if slot["type"] == "text"}


def room(plan: dict, item: dict) -> list[str]:
    """The sentences that keep room for the words in a picture: where the subject stands and
    which part stays plain, as the layout of the first panel that shows the picture says them
    for the way the picture stands. Empty when no layout shows it."""
    for panel in plan["items"]:
        layout = data.layout(panel["layout"]) if panel["job"] == "panel" and isinstance(panel.get("layout"), str) else None
        if layout and item["id"] in panel.get("refs", ()):
            return list((layout.get("room") or {}).get(shape_stands(item["shape"]), ()))
    return []


def of(plan: dict) -> list[dict]:
    """Every frame of a static plan that passed its check: each panel at each size, with the
    layout, the picture that fits the size best, the words by their slot and the exact file."""
    by_id = {item["id"]: item for item in plan["items"]}
    out = []
    for panel in plan["items"]:
        if panel["job"] != "panel":
            continue
        layout = data.layout(panel["layout"]) if "layout" in panel else None
        for name in plan["sizes"]:
            record = size(name)
            pictures = [by_id[ref] for ref in panel.get("refs", ()) if "shape" in by_id[ref]]
            want = ratio(record["shape"])
            best = min(pictures, key=lambda item: abs(math.log(ratio(item["shape"]) / want)), default=None)
            out.append({"id": frame_id(panel["id"], name), "panel": panel, "size": record, "layout": layout,
                        "stands": stands(*record["px"]), "picture": best["id"] if best else None,
                        "cropped": bool(best) and ratio(best["shape"]) != want,
                        "words": {row["as"]: row["text"] for row in panel.get("words", ())},
                        "language": plan.get("language", "en"),
                        "logo": next(iter(panel.get("assets", ())), None)})
    return out


def look(ws: Workspace, board_id: str) -> tuple[dict, str | None]:
    """The three colours (and optional surface theme polarity and font) that a page of this board reads:
    the board's look file, or the kit's own values, with a warning, while the board has learned no look."""
    path, names = files.look_file(ws, board_id), ("accent", "ink", "paper")
    if path.is_file():
        try:
            held = ws.read_json(path)
            if not shape.faults(held, files.LOOK):
                out = {name: held[name] for name in names}
                if held.get("theme") in ("dark", "light"):
                    out["theme"] = held["theme"]
                if held.get("font"):
                    out["font"] = held["font"]
                return out, None
        except ValueError:
            pass
        return dict(data.page(data.STILL)["look"]), "The board's look file cannot be read: the kit's own three colours are set."
    return dict(data.page(data.STILL)["look"]), ("The board has no look file yet, because it has learned no style: the kit's own "
                                                "three colours are set. A style that the board learns brings its own.")


def theme_for(frame: dict, colours: dict) -> str:
    """Resolve surface theme polarity (`dark` or `light`) from panel override, board look, or default dark."""
    panel = frame.get("panel") if isinstance(frame, dict) else None
    raw = (panel.get("theme") if isinstance(panel, dict) else None) or (colours.get("theme") if isinstance(colours, dict) else None)
    return raw if raw in ("dark", "light") else "dark"


def semantic_tokens(colours: dict, theme: str = "dark") -> list[str]:
    """Derive semantic surface/text/border/radius CSS variables from the board's three colours and theme."""
    ink, paper = colours["ink"], colours["paper"]
    if theme == "light":
        return [
            f"--surface: {paper};",
            f"--surface-alt: color-mix(in srgb, {ink} 5%, {paper});",
            f"--on-surface: {ink};",
            f"--muted: color-mix(in srgb, {ink} 64%, {paper});",
            f"--border: color-mix(in srgb, {ink} 15%, transparent);",
            "--radius: calc(var(--u) * 2.2);",
        ]
    return [
        f"--surface: {ink};",
        f"--surface-alt: color-mix(in srgb, {paper} 7%, {ink});",
        f"--on-surface: {paper};",
        f"--muted: color-mix(in srgb, {paper} 70%, {ink});",
        f"--border: color-mix(in srgb, {paper} 16%, transparent);",
        "--radius: calc(var(--u) * 2.2);",
    ]


def _light(colour: str) -> float:
    """How light a colour is, from 0 to 1, as the eye weighs its three parts."""
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _on(ground: str, colours: dict) -> str:
    """Which of the board's dark and light colours reads better on a ground."""
    def contrast(a: str, b: str) -> float:
        high, low = sorted((_light(a), _light(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)
    return max((colours["ink"], colours["paper"]), key=lambda colour: contrast(colour, ground))


def slots(frame: dict, picture: str | None, logo: str | None) -> dict:
    """What stands in each slot of a frame, as the page reads it, each with its flat colour for
    the measured still. A panel with no layout has one slot, its picture."""
    if frame["layout"] is None:
        return {"picture": {"type": "picture", "file": picture}}
    out = {}
    for n, (name, slot) in enumerate(frame["layout"]["slots"].items()):
        flat = FLAT[n % len(FLAT)]
        if slot["type"] == "text":
            out[name] = {
                "type": "text",
                "text": frame["words"].get(name, ""),
                "rows": slot.get("rows", 1),
                "colour": flat,
                **({"min_cap_scale": float(slot["min_cap_scale"])} if "min_cap_scale" in slot else {}),
            }
        elif slot["type"] == "logo":
            out[name] = {"type": "logo", "file": logo, "colour": flat}
        else:
            out[name] = {"type": "picture", "file": picture}
    return out


def set_in(frame: dict) -> dict[str, str]:
    """The words of a frame by the type token that sets them: the face of each slot that holds
    words, which also sizes the words that carry its line, and the token of those words. So a
    letter can be held against the font that sets it, and a frame names only the fonts that set
    a word of it."""
    out: dict[str, str] = {}
    for name, slot in text_slots(frame["layout"]).items() if frame["layout"] else ():
        text = frame["words"].get(name, "")
        if not text.strip():
            continue
        out[slot["face"]] = out.get(slot["face"], "") + " " + CARRIED.sub(" ", text)
        if (carried := CARRIED.findall(text)):
            out[CARRY] = out.get(CARRY, "") + " " + " ".join(carried)
    return out


def faces(chosen: dict) -> list[dict]:
    """The faces that a page names, each once, in the order of its font report: for each font
    that is set, its record's name, its family, its style and its lowest weight."""
    out = {}
    for record in chosen.values():
        face = fonts.face(record)
        out.setdefault(face["file"], {"font": record["font"], "family": face["family"], "style": face["style"], "weight": face["low"]})
    return list(out.values())


def page(frame: dict, colours: dict, faces_: dict, picture: str | None, logo: str | None) -> str:
    """The text of the page of one frame. `faces_` gives, for each of the kit's type tokens that
    sets a word of the frame, the record of the font that is set. `picture` and `logo` are the names of the files beside the
    page, or None. Nothing of a user's text enters the markup: the words go in as data."""
    kit = data.page(data.STILL)
    width, height = frame["size"]["px"]
    left, top, right, bottom = frame["size"]["safe"]
    set_ = {token: fonts.face(record) for token, record in faces_.items()}
    rules = []
    for face in {f["file"]: f for f in set_.values()}.values():
        form = "opentype" if face["file"].endswith(".otf") else "truetype"
        rules.append(f'      @font-face {{ font-family: "{face["family"]}"; src: url("fonts/{face["file"]}") format("{form}"); '
                     f'font-style: {face["style"]}; font-weight: {face["low"]} {face["high"]}; font-display: block; }}')
    tokens = [f"--{name}: {colours[name]};" for name in ("accent", "ink", "paper")]
    tokens += [f"--on-accent: {_on(colours['accent'], colours)};"]
    tokens += semantic_tokens(colours, theme_for(frame, colours))
    tokens += [f'--{token}: "{face["family"]}";' for token, face in set_.items()]   # a family of the shelf, and no fallback
    tokens += [f"--u: {min(width, height) / 100:g}px;", f"--safe-l: {left}px;", f"--safe-t: {top}px;",
               f"--safe-w: {right - left}px;", f"--safe-h: {bottom - top}px;"]
    laid = frame["layout"]["html"] if frame["layout"] else WHOLE
    style = "\n".join(re.findall(r"<style>(.*?)</style>", laid, re.S))
    body = re.sub(r"<style>.*?</style>", "", laid, flags=re.S).strip()
    content = {"unit": min(width, height) / 100, "min_cap": frame["size"]["min_cap"],
               "faces": [{key: face[key] for key in ("family", "style", "weight")} for face in faces(faces_)],
               "report": REPORT, "slots": slots(frame, picture, logo)}
    filled = {"LANG": markup.escape(frame["language"], quote=True), "W": str(width), "H": str(height), "FRAME": frame["stands"],
              "FACES": "\n".join(rules), "TOKENS": "\n".join(f"        {line}" for line in tokens), "STYLE": style, "BODY": body,
              "DATA": json.dumps(content, ensure_ascii=False).replace("<", "\\u003c")}
    return re.sub(r"%%([A-Z]+)%%", lambda found: filled[found.group(1)], kit["html"])
