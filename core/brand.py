"""The brand of an Account: its logo, its colours and its typeface, confirmed once by a person and then worn by all that is made.

`propose` reads them from the brand's own page (`adapters/research/brand_look.py`) into `accounts/<id>/brand/read/` and draws
the picture on which a person says yes. `confirm` keeps on the Account what they said yes to, or corrected. From then on
`dress` puts it on a Board when the Board is made, and `on_film` into the scenes of a film that is made from a Starter Film.

A Board takes the brand as a copy. So a Board that somebody set up on purpose, and one on which something was made, keep
their own look, and an Account without a brand works as if this file were not there.
"""
from __future__ import annotations

import html
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

import cv2

from adapters import brand_card, pictures
from adapters.research import brand_colours, brand_look
from core import accounts, board_ops, catalog, data, files, fonts, frames, media, swaps, timeline, workspace, yes
from core.answer import Refused, fault
from core.workspace import Workspace

FOLDER, READING, CARD = "brand", "read", "brand.png"
LOGO, MARK = "logo", "the brand of the Account"      # the id under which every closing frame looks for a logo, and who put it there
CAME = "as in the film"                              # how a Starter Film gives its own look to its Board
FIELDS = ("accent", "ink", "paper", "font", "logo")
IN_SCENE = "media/brand-logo.png"
SAMPLE = "The headline of a film"
WORDMARK = 1.9                                       # from this shape on a logo says the name and can stand in its place


def of(ws: Workspace, account_id: str) -> dict | None:
    return accounts.get(ws, account_id).get("brand")


# --- reading and confirming ------------------------------------------------------------------------------

def propose(ws: Workspace, account_id: str, url: str) -> dict:
    """What the page shows of the brand, each finding with how sure it is and what it was taken from, and the picture of it.
    Raises `brand_look.Unread` when no browser could read the page."""
    acc = ws.top.for_account(account_id)
    out, new = acc.path(FOLDER, READING), acc.path(FOLDER, f"{READING}.new")
    shutil.rmtree(new, ignore_errors=True)
    try:
        seen = brand_look.read(url, new)
    except (brand_look.Unread, OSError):
        if (last := out / "read.json").is_file() and _host(acc.read_json(last)["url"]) != _host(url):      # what another site showed is not this brand
            shutil.rmtree(out)
        raise
    shutil.rmtree(out, ignore_errors=True)      # the last reading stands until there is another
    new.rename(out)
    page = seen.pop("html")
    ground, words = seen["colours"]["paper"], seen["colours"]["ink"]
    dark = frames._light(ground["is"]) < frames._light(words["is"])
    ink, paper = (ground, words) if dark else (words, ground)
    kept = {"url": seen["url"], "name": seen.get("name") or "", **({"led_to": _host(seen["url"])} if _elsewhere(url, seen["url"]) else {}), "accent": seen["colours"]["accent"], "ink": ink, "paper": paper, "theme": "dark" if dark else "light", "others": seen["colours"]["others"],
            "logo": seen["logo"], "other_logos": seen["other_logos"], "type": seen["type"]}
    acc.write_json(out / "read.json", kept)
    _draw(acc, out / CARD, {**{key: kept[key]["is"] for key in ("accent", "ink", "paper")}, "font": (kept["type"] or {}).get("ours"), "weight": (kept["type"] or {}).get("weight")},
          out / kept["logo"]["file"] if kept["logo"] else None, kept)
    return {"look": _told(acc, kept), "page": page, "files": [acc.top.rel(out / CARD), acc.top.rel(out / "page.jpg")]}


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _elsewhere(asked: str, seen: str) -> bool:
    """Whether an address ended at a site with another name: a sold domain can lead to a stranger, whose brand this is not."""
    one, two = (max(_host(url).split(".")[:-1], key=len, default="") for url in (asked, seen))
    return not (one in two or two in one)


def _told(acc: Workspace, kept: dict) -> dict:
    """A reading as an answer gives it: under the names that `confirm` takes."""
    def where(name: str) -> str:
        return acc.top.rel(acc.path(FOLDER, READING, name))
    logo, type_ = kept["logo"], kept["type"]
    return {**({"led_to": kept["led_to"]} if kept.get("led_to") else {}), "logo": {"file": where(logo.get("drawing") or logo["file"]), "sure": logo["sure"], "from": logo["from"], **({"small": True} if logo.get("small") else {})} if logo else None,
            **({"other_logos": [{"logo": n, "file": where(one["file"]), "from": one["from"]} for n, one in enumerate(kept["other_logos"], 2)]} if kept["other_logos"] else {}),
            **{key: kept[key] for key in ("accent", "paper", "ink")}, "ground": kept["theme"], "other_colours": kept["others"],
            "font": {"theirs": f"{type_['theirs']}, weight {type_['weight']}, {type_['width']} width, {'with' if type_['serif'] else 'no'} serifs", "is": type_["ours"],
                     "how": "their own font" if type_["same"] else "the nearest of ours by its shape: theirs was not copied", "sure": type_["sure"], "from": type_["from"]} if type_ else None}


def confirm(ws: Workspace, account_id: str, said: dict) -> dict:
    """Keep the brand on the Account: what was read last, with what the person corrects."""
    if not isinstance(said, dict) or (odd := sorted(set(said) - {*FIELDS, "said"})):
        raise Refused(fault("shape", "payload.brand", f"`brand` holds `said`, and of {', '.join(f'`{one}`' for one in FIELDS)} what the person corrects", odd if isinstance(said, dict) else said,
                            "Give `{\"said\": \"<their own words>\"}`, and for a correction the field too, such as `\"accent\": \"#1f7a3d\"`."))
    acc, words = ws.top.for_account(account_id), said.get("said")
    changed = {key: said[key] for key in FIELDS if key in said}
    if not isinstance(words, str) or not words.strip():
        raise Refused(fault("shape", "payload.brand.said", "`said` holds the person's own words", words, "Show them the picture, ask, and give what they answered."))
    if not changed and (no := yes.why_not(words)):
        raise Refused(fault("approval", "payload.brand.said", f"these words are no yes ({no})", words,
                            "Ask what is wrong and give the field that they correct. To a longer yes add its meaning: `da, to je to (yes)`."))
    note = acc.path(FOLDER, READING, "read.json")
    read = acc.read_json(note) if note.is_file() else None
    if "accent" not in changed and not (read and read["accent"]["is"]):
        raise Refused(fault("missing", "payload.brand.accent", "the main colour of this Account is not known yet", None,
                            "Ask the person for it. When nothing was read yet, read the website first with `scout` (`sub_action: brand_crawl`), or give `accent` as #rrggbb, and `logo` as the path of a file."))
    base = read or {"accent": {}, "ink": {"is": "#111111"}, "paper": {"is": "#ffffff"}, "theme": "light", "logo": None, "other_logos": [], "type": None, "others": []}
    look = {key: catalog._normalize_hex(changed[key], f"payload.brand.{key}") if key in changed else base[key]["is"] for key in ("accent", "ink", "paper")}
    look["ink"], look["paper"] = sorted((look["ink"], look["paper"]), key=frames._light)
    if (of_words := timeline._contrast(look["ink"], look["paper"])) < brand_colours.READABLE:
        raise Refused(fault("shape", "payload.brand", f"words in {look['ink']} on {look['paper']} cannot be read (contrast {of_words:.1f}, at least {brand_colours.READABLE})", look,
                            "Give a dark `ink` and a light `paper` of the brand, together."))
    font = changed.get("font", (base["type"] or {}).get("ours"))
    if font is not None and font not in data.fonts():
        raise Refused(fault("reference", "payload.brand.font", "a font of our own shelf", font, f"Use one of: {', '.join(data.fonts())}.", allowed=data.fonts()))
    logo = _logo(acc, base, changed.get("logo", True), look["accent"])
    record = {**look, "theme": base["theme"], **({"font": font} if font else {}), **({"logo": logo} if logo else {}), **({key: base[key] for key in ("url", "name") if base.get(key)}),
              **({"weight": base["type"]["weight"], "theirs": base["type"]["theirs"]} if base["type"] else {}), "said": words.strip(), "by": ws.top.who()["user"], "at": workspace.now()}
    card = _draw(acc, acc.path(FOLDER, CARD), record, acc.path(logo["file"]) if logo else None, base)
    account, path = accounts.update(ws.top, account_id, brand=record)
    worn, kept = [], []
    for board_id in accounts.board_ids(ws, account_id):
        (worn if _open(acc, board_id) else kept).append(board_id)
    written = [one for board_id in worn for one in dress(ws, account_id, board_id)]
    return {"record": account, "brand": record, "wear_it": worn, "keep_their_own": kept, "files": [acc.top.rel(card), acc.top.rel(path), *written]}


def _logo(acc: Workspace, read: dict, wanted: object, accent: str) -> dict | None:
    """The logo that is kept, as a clear PNG in the ways in which it stands on a dark ground, a light one and the main colour, and as
    the drawing when there is one."""
    home, drawing, on, tile = acc.path(FOLDER), None, "#ffffff", False
    letters = False
    if wanted is False or (wanted is True and not read["logo"]):
        return None
    if wanted is True or isinstance(wanted, int) or str(wanted).isdigit():
        found = [one for one in (read["logo"], *read["other_logos"]) if one]
        n = 1 if wanted is True else int(wanted)
        if not 1 <= n <= len(found):
            raise Refused(fault("reference", "payload.brand.logo", "the number of a logo that was found", wanted, f"Give 1 to {len(found)}, or the path of their file." if found else "Give the path of their file."))
        one = found[n - 1]
        blob, on, tile = (home / READING / one["file"]).read_bytes(), one["on"], bool(one.get("tile"))
        drawing = (home / READING / one["drawing"]).read_bytes() if one.get("drawing") else None
    else:
        blob, kind = board_ops._exact(str(wanted), ws=acc, letters=True)
        if kind == media.SVG:       # letters that are text look otherwise on each computer: as a picture they stay as the person sees them now
            letters = bool(media.svg_text(blob))
            blob, drawing = pictures.rasterize_svg(blob, size=media.svg_size(blob)), None if letters else blob
    picture = pictures.opened(blob) if tile else brand_look.cleared(blob)
    if picture is None:
        raise Refused(fault("file", "payload.brand.logo", "a logo is a picture that can be opened", wanted, "Give it as an SVG, or as a PNG on a clear ground."))
    for name in ("logo.svg", "logo.png", "logo-on-dark.png", "logo-on-light.png", "logo-on-accent.png"):
        (home / name).unlink(missing_ok=True)
    if drawing:
        acc.write(home / "logo.svg", drawing)
    def turned(ground: tuple[int, int, int]):
        return picture if tile else pictures.on_ground(picture, ground, brand_colours.rgb(on))      # a logo in its own tile reads everywhere
    for name, shown in (("logo.png", picture), ("logo-on-dark.png", turned((16, 17, 20))), ("logo-on-light.png", turned((250, 250, 248))), ("logo-on-accent.png", turned(brand_colours.rgb(accent)))):
        acc.write(home / name, cv2.imencode(".png", shown)[1].tobytes())
    return {"file": f"{FOLDER}/logo.png", "sha256": files.sha256(home / "logo.png"), "on": on, "shape": round(picture.shape[1] / picture.shape[0], 2), **({"drawing": f"{FOLDER}/logo.svg"} if drawing else {}), **({"tile": True} if tile else {}), **({"letters_set_here": True} if letters else {})}


def _draw(acc: Workspace, path: Path, look: dict, logo: Path | None, read: dict) -> Path:
    font, type_ = data.font(look.get("font") or data.page(data.STILL)["type"]["display"]), read.get("type")
    sample = (type_ or {}).get("sample") or SAMPLE
    sample = sample if len(sample) <= 44 else sample[:44].rsplit(" ", 1)[0]
    stands = f"{font['family']}" + (f", the nearest of ours to {type_['theirs']}" if type_ and not type_["same"] else "")
    shown = look.get("logo") or read.get("logo") or {}
    two = (read["accent"].get("or") or {}).get("is") if "said" not in look else None      # both stand there until the person chose
    return acc.write(path, brand_card.drawn({**{key: look[key] for key in ("accent", "ink", "paper")}, "others": read.get("others") or [], "or": two, "file": font["file"], "weight": look.get("weight") or 700, "on": shown.get("on", "#ffffff"), "tile": shown.get("tile"),
                                             "sample": SAMPLE if fonts.lacks(font, sample) else sample, "type": f"Type: {stands}"}, logo))


# --- the brand on a Board --------------------------------------------------------------------------------

def _open(acc: Workspace, board_id: str) -> bool:
    """Whether a Board still looks as it came, and nothing of the person's was made on it: such a one takes the brand too."""
    for run_id in files.run_ids(acc):
        try:
            if files.plan(acc, run_id)["board"] == board_id and "run" in (files.run(acc, run_id).get("film") or {"run": None}):
                return False
        except (Refused, KeyError):
            continue
    if (kept := files.asset(acc, board_id, LOGO)) and kept.get("note") != MARK:
        return False
    look, line = files.look_file(acc, board_id), catalog.lineage_file(acc, board_id)
    if look.is_file() and acc.read_json(look).get("round"):      # it learned its look from the person's own pictures
        return False
    patches = acc.read_json(line).get("patches") or () if line.is_file() else ()
    return not any("look" in one["parts"] and not str(one.get("reason") or "").startswith((MARK, CAME)) for one in patches)


def logo(ws: Workspace) -> str | None:
    """The confirmed logo by its path in the Account folder."""
    brand = of(ws, str(ws.account_id)) if ws.account_id else None
    return (brand or {}).get("logo", {}).get("file")


def known(ws: Workspace, film: dict, board_id: str, asked: list[dict]) -> tuple[list[dict], dict | None]:
    """What a Starter Film still asks of a person whose brand is on its Board, and what their film will wear by itself. It names
    nothing that the film cannot take: letters that are a part of its idea stay, and a name that is drawn stays in words."""
    if (files.asset(ws, board_id, LOGO) or {}).get("note") != MARK and not any(one.get("reason") == MARK for one in ws.read_json(catalog.lineage_file(ws, board_id)).get("patches") or ()):
        return asked, None
    swap, scenes, brand = {s["id"]: s for s in film["record"]["swap"]}, _scenes(film["texts"]), of(ws, str(ws.account_id)) or {}
    has = {one["id"] for one in asked if (one["takes"] == "colour" and all("board" in spot for spot in swap[one["id"]]["at"])) or (one["takes"] == "logo" and logo(ws))}
    slot = any(one["takes"] == "logo" for one in swap.values())
    signs = _wordmark(brand) and any(_room(scenes[spot["scene"]], spot["text"], brand["logo"]["shape"]) for _, spot in _spots(film, scenes))
    font = data.font(brand.get("font", ""))
    on_it = ["colours", *(["type"] if font and _headline(scenes) and not _lacks(font, scenes) else []), *(["logo"] if logo(ws) and (slot or signs) else [])]
    why = ["The film that `plan` makes for the person has these of their confirmed brand by itself. Do not ask for them again."]
    if signs and not slot:
        why.append("The logo stands where the name does, when the name that they give is the one of the brand and nothing else. Another name stays in words.")
    if "type" not in on_it:
        why.append("The film keeps its own letters, so do not say that it has the type of the brand.")
    if logo(ws) and "logo" not in on_it:
        why.append("It has no room for the logo, and shows the name in words.")
    return [one for one in asked if one["id"] not in has], {"on_it": on_it, "not_asked": sorted(has), "why": " ".join(why)}


def dress(ws: Workspace, account_id: str, board_id: str) -> list[str]:
    """Put the brand of the Account on a Board: its colours, its type on every line that is read large, and its logo for the
    closing frame. Does nothing for an Account without one. Returns the files that were written."""
    if not (brand := of(ws, account_id)):
        return []
    acc = ws.top.for_account(account_id)
    written = catalog.patch_board(ws.top, account_id, board_id, look_patch={key: brand[key] for key in ("accent", "ink", "paper", "theme", "font") if key in brand}, approve=True, reason=MARK)["files"]
    if brand.get("logo"):
        surface = timeline.load_graphics_look(acc, board_id)["surface"]
        file = acc.path(FOLDER, f"logo-on-{surface}.png")
        if (kept := files.asset(acc, board_id, LOGO)) and kept.get("note") == MARK and kept["sha256"] != files.sha256(file):
            shutil.rmtree(acc.path("boards", board_id, "assets", LOGO))
            kept = None
        if kept is None:
            written += [acc.top.rel(acc.path(one)) for one in board_ops.keep(acc, {"board": board_id, "asset": LOGO, "file": str(file), "name": accounts.get(ws, account_id)["name"],
                                                                                "what": "the logo of the brand", "rights": "mine", "note": MARK})["files"]]
    return written


# --- the brand in the scenes of a film -------------------------------------------------------------------

_FACE = re.compile(r"@font-face\s*\{[^}]*?font-family:\s*[\"']?([^;\"'}]+)[\"']?\s*;[^}]*?url\([\"']?fonts/([\w.-]+)[\"']?\)[^}]*\}")
SMALLEST = 32                                        # the least height in pixels of the letters of a logo that stands in a line
OF_THEIRS = "TheirType"                               # what a scene calls the brand's type: under the film's own name the page can hold another font
_SET = re.compile(r"font:\s*(?:italic\s+|normal\s+)?(?:\d{3}\s+)?([\d.]+)px[^;}\"']*?\s[\"']?([A-Z][\w ]*?)[\"']?\s*(?=[;,}\"'])")


def on_film(ws: Workspace, film: dict, plan: dict, pages: dict[str, str], given: dict, own: dict[str, str]) -> list[str]:
    """The brand in a person's film: its type where the film's own headlines stand, and its logo where its name stood alone.
    The colours need nothing here, because the scenes take them from the Board. Changes `plan`, `pages` and `own` in place, and
    returns what the person's own words kept off the film."""
    brand = of(ws, str(ws.account_id)) if ws.account_id else None
    if not brand:
        return []
    scenes, notes = _scenes(pages), []
    if (font := data.font(brand.get("font", ""))) and _headline(scenes):
        if missing := _lacks(font, scenes):
            notes.append(f"{font['family']}, the type of the brand, has no `{' '.join(missing[:6])}`, so this film keeps its own letters.")
        pages |= _typeset(scenes, font, brand.get("weight") or 700)
    if _wordmark(brand):
        _signed(ws, film, brand, plan, pages, given, own)
    return notes


def _scenes(texts: dict[str, str]) -> dict[str, str]:
    return {name: text for name, text in texts.items() if name.startswith("scenes/")}


def _wordmark(brand: dict) -> bool:
    return (brand.get("logo") or {}).get("shape", 0) >= WORDMARK


def _headline(scenes: dict[str, str]) -> set[str]:
    """The fonts in which a film sets its headlines: on each scene the one of its largest words. A numeral or a letter that stands
    alone is a sign and no headline. A scene that draws its words says it itself (`data-headline-font`), or keeps its own."""
    out = set()
    for text in scenes.values():
        told = re.search(r"data-headline-font=\"([\w ]+)\"", text)
        signs = {name for name, (_, _, words) in swaps.named(text).items() if words and sum(map(str.isalpha, words)) < 2}
        sizes = [(float(px), family.strip()) for px, family in _SET.findall(re.sub(r"#([\w-]+)\s*\{[^{}]*\}", lambda rule: "" if rule[1] in signs else rule[0], text))]
        named = re.findall(r"font-family:\s*[\"']?(\w[\w ]*)", _FACE.sub("", text))      # a scene that sizes its lines itself names a second family for them
        if (large := told[1] if told else max(sizes)[1] if sizes else named[-1].strip() if named else None):
            out.add(large)
    return out


def _lacks(font: dict, scenes: dict[str, str]) -> list[str]:
    return fonts.lacks(font, " ".join(line for text in scenes.values() for line in swaps.lines_shown(text)))


def _typeset(scenes: dict[str, str], font: dict, weight: int) -> dict[str, str]:
    """The scenes with our font for the brand where the film sets its headlines. It is drawn no wider than the film's own, so
    that every line still fits, and no heavier than the brand itself. Nothing when it has not all the letters."""
    if _lacks(font, scenes):
        return {}
    families, style = _headline(scenes), font["styles"][0]
    low, high = style["weight"]
    top = min(high, max(low, weight, 500))
    out = {}
    for name, text in scenes.items():
        for face in _FACE.finditer(text):
            if face[1].strip() in families and face[2] != font["file"] and (data.fonts_dir() / face[2]).is_file():
                ours = min(1.0, brand_card.wide(face[2], 700) / brand_card.wide(font["file"], min(top, 700)))
                new = re.sub(r"fonts/[\w.-]+", f"fonts/{font['file']}", face[0])
                new = re.sub(r"\s*;?\s*font-weight:[^;}]*", "", new).rstrip("} ").rstrip(";") + f"; font-weight: {min(low, top)} {top}" + (f"; size-adjust: {ours:.1%}" if ours < .995 else "") + " }"
                page = out.get(name, text).replace(face[0], new)
                said = re.escape(face[1].strip())
                out[name] = re.sub(rf"((?:font-family:|px(?:/[\w.%]+)?\s)\s*[\"']?){said}(?=[\"'`;,}}\s])|([\"']){said}(?=\2)", lambda one: (one[1] or one[2]) + OF_THEIRS, page)
    return out


def _spots(film: dict, scenes: dict[str, str]) -> list[tuple[str, dict]]:
    """Where a film shows a name, with the id of its swap: the last scene first, because a film signs at its end."""
    named = [word["says"] for word in film["record"]["example"] if word["is"] == "name"]
    order = [beat.get("scene") for beat in ((film.get("plan") or {}).get("edit") or {}).get("beats") or ()]
    found = [(swap["id"], spot) for swap in film["record"]["swap"] for spot in swap["at"] if spot.get("scene") in scenes and "part" not in spot and any(name in spot["text"] for name in named)]
    return sorted(found, key=lambda one: -order.index(one[1]["scene"]) if one[1]["scene"] in order else 0)


def _room(page: str, words: str, shape: float) -> tuple[re.Match, re.Match | None] | None:
    """The element in which words stand alone, with the place that a scene keeps for a logo instead of them (`data-logo-for`).
    None where a logo cannot stand: words in a line of others, words that a scene reads from a hidden element and draws, and a
    small line in which a logo of this shape could not be read."""
    said = "|".join(re.escape(form) for form in {words, html.escape(words, quote=False), html.escape(words, quote=True)})
    if not (alone := re.search(rf"<(\w+)\b([^<>]*)>\s*(?:{said})\s*</\1>", page)):
        return None
    name = re.search(r"\bid=[\"']([\w-]+)", alone[2])
    kept = re.search(rf"<(\w+)\b([^<>]*\bdata-logo-for=\"{re.escape(name[1])}\"[^<>]*)>(?=</\1>)", page) if name else None
    drawn = re.search(r"<(\w+)\b[^<>]*\shidden\b[^<>]*>(?:(?!</\1>).)*$", page[:alone.start()], re.S)
    set_ = re.search(rf"#{re.escape(name[1])}\s*\{{[^}}]*?font:[^;}}]*?([\d.]+)px", page) if name else None
    small = set_ and float(set_[1]) * min(1, shape / 4) < SMALLEST      # a logo on two lines has letters of half its height
    return (alone, kept) if kept or not drawn and not small else None


def _is_ours(ws: Workspace, brand: dict, name: str) -> bool:
    """Whether a name is the one of the brand: as the Account, its website or its domain has it. The name of a product or of a
    feature is another one, also when it begins with the brand's."""
    def bare(text: str) -> str:
        return re.sub(r"[\W_]", "", re.sub(r"\W+(?:ltd|limited|inc|llc|gmbh|uk|usa)\W*$", "", text.casefold()))
    host = _host(brand.get("url") or "")
    return bare(name) in {bare(one) for one in (accounts.get(ws, str(ws.account_id))["name"], brand.get("name") or "", host, max(host.split(".")[:-1], key=len, default="")) if one}


def _signed(ws: Workspace, film: dict, brand: dict, plan: dict, pages: dict[str, str], given: dict, own: dict[str, str]) -> None:
    """The logo in the place of the brand's own name, once. Any other name stays in words."""
    slot = next((given.get(swap["id"]) for swap in film["record"]["swap"] if swap["takes"] == "logo"), None)
    for swap, spot in _spots({**film, "plan": plan}, _scenes(pages)):
        whole, page = given.get(swap), pages[spot["scene"]]
        name, _, more = whole.partition(",") if isinstance(whole, str) else ("", "", "")      # `Marrowby, the plumbers`: the logo, and then what it is
        if not _is_ours(ws, brand, name):
            continue
        if slot:      # the film has a place of its own for the logo: when ours stands there, it says the name already
            if isinstance(slot, dict) and slot.get("path") == brand["logo"]["file"] and (alone := re.search(rf"(<(\w+)\b[^<>]*>)\s*{re.escape(html.escape(name, quote=True))}\s*(?=</\2>)", page)):
                pages[spot["scene"]] = page[:alone.start()] + alone[1] + page[alone.end():]
            return
        if not (found := _room(page, whole, brand["logo"]["shape"])) or more.strip() and not found[1]:
            continue
        (alone, kept), said = found, html.escape(name, quote=True)
        if kept:
            ground = (re.search(r"data-ground=\"(dark|light|accent)\"", kept[2]) or [None, "light"])[1]
            picture = f'<img src="{IN_SCENE}" alt="{said}" style="display: block; width: 100%; height: 100%; object-fit: contain; object-position: inherit">'
            changes = [(kept.end(), kept.end(), picture), (alone.end(2) + 1, alone.end() - len(f"</{alone[1]}>"), html.escape(more.strip(), quote=True))]
        else:
            ground = "light" if _is_dark(page, alone[2]) else "dark"
            picture = f'<img src="{IN_SCENE}" alt="{said}" style="display: block; height: 1em; max-width: 820px; object-fit: contain; object-position: left center">'
            changes = [(alone.end(2) + 1, alone.end() - len(f"</{alone[1]}>"), picture)]
        for start, end, new in sorted(changes, reverse=True):
            page = page[:start] + new + page[end:]
        pages[spot["scene"]] = page
        own[IN_SCENE] = f"{FOLDER}/logo-on-{ground}.png"
        for beat in (plan.get("edit") or {}).get("beats") or ():
            if beat.get("scene") == spot["scene"]:
                beat["media"] = [*(beat.get("media") or ()), IN_SCENE]
        return


def _is_dark(page: str, tag: str) -> bool:
    """Whether the words of an element are dark, so that a light ground lies under them. A scene says so in the rule of its id, or
    in the one of the whole scene."""
    name = re.search(r"id=[\"']([\w-]+)", tag)
    rules = [re.search(pattern + r"\s*\{([^}]*)\}", page) for pattern in (*([rf"#{re.escape(name[1])}"] if name else []), r"\[data-composition-id=[^\]]*\]")]
    said = next((colour[1].strip() for rule in rules if rule and (colour := re.search(r"(?<![-\w])color:\s*([^;}]+)", rule[1]))), "#fff")
    if said.startswith("var("):
        return "--ink" in said
    short = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?", said)
    return bool(short) and frames._light(catalog._normalize_hex("#" + (short[1] if len(short[1]) == 6 else "".join(c * 2 for c in short[1])), "colour")) < .25
