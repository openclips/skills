"""Starter Films: the finished films of the Catalog (`packs/films/<slug>/`) that a person can start from.

`rows` lists them, `start` brings one into an Account as a Run of its own at $0.00, `given` checks what a
person gives in its places, and `still` finds what a film that was made from it still says of our invented
example. `core/variants.py` makes the person's film, and `core/swaps.py` holds the places themselves.

A film is data. The core names none, and a film that is added needs no code.
"""
from __future__ import annotations

import functools
import json
import math
import re
import shutil
import time
from pathlib import Path

import yaml

from adapters import audio, film_files, pictures, video_engine
from core import accounts, brand, catalog, data, files, film_shots, fonts, frames, jobs, media, photos, plans, runs, shape, swaps, timeline, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

FOLDER, RECORD, PLAN, SHOW, KEPT = "films", "film.yaml", "plan.json", "film.mp4", "film.json"
NAME = r"[a-z0-9]+(?:-[a-z0-9]+)*"
FILE_MOST, FOLDER_MOST = 1_500_000, 3_000_000     # the bytes that one file and one film may add to the package
FETCH_S = 18.0                                    # how long one call fetches before it says how far it is
SEEN = (".jpg", ".jpeg", ".png", ".webp", ".svg", ".mp4", ".mov", ".webm")   # the endings of what a viewer sees
READABLE = 4.5                                    # the least contrast of words on their ground
_A = {"name": "a name", "address": "an address", "price": "a price", "claim": "a claim", "person": "a person"}
INVENTED = "Invented by us: {who}. Never say that a real customer or a real expert is seen there."
MADE = "The people in the shots that are made here are invented too. Never say that a real customer or a real expert is seen there."
BESIDE = "Hold each first picture beside the real product before it is picked, and compare the shape, the number of parts and every word on it: the shot repeats every fault of it."

_TEXT = {"type": "string", "minLength": 1}
_SHA = {"type": "string", "pattern": "[0-9a-f]{64}"}
_FILE = {"type": "string", "pattern": r"media/[a-z0-9][a-z0-9._-]*", "form": "`media/<name>` in small letters, digits, dots and dashes"}
_ID = {"type": "string", "pattern": files.ITEM_ID, "form": "a short name in small letters, digits and dashes"}
_MEASURED = {"sha256": _SHA, "bytes": {"type": "integer", "minimum": 1}, "width": {"type": "integer"}, "height": {"type": "integer"},
             "seconds": {"type": "number"}, "url": {"type": "string", "pattern": r"https://\S+", "form": "a public https address"}}


def _object(required: list[str], properties: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": required, "properties": properties}


SCHEMA = _object(
    ["version", "slug", "title", "summary", "works", "when", "language", "style", "seconds", "rights", "finished", "media", "people", "example", "swap"],
    {"version": {"type": "string", "pattern": r"\d+\.\d+\.\d+"}, "slug": {"type": "string", "pattern": NAME},
     **{key: _TEXT for key in ("title", "summary", "works", "when", "language", "style", "rights")},
     "seconds": {"type": "number", "minimum": 0.5},
     "finished": _object(["file", "sha256", "bytes", "width", "height"], {"file": {"type": "string", "enum": [SHOW]}, **_MEASURED}),
     "media": {"type": "array", "items": _object(["file", "what", "made_by", "ours", "sha256", "bytes"], {
         "file": _FILE, "what": _TEXT, "made_by": _TEXT, "ours": {"type": "boolean"}, "shows_example": {"type": "boolean"},
         "item": _ID, "model": _TEXT, **_MEASURED})},
     "people": {"type": "array", "items": _object(["who", "invented", "in"], {
         "who": _TEXT, "invented": {"type": "boolean"}, "consent": _TEXT, "in": {"type": "array", "minItems": 1, "items": _FILE}})},
     "example": {"type": "array", "minItems": 1, "items": _object(["says", "is"], {"says": _TEXT, "is": {"type": "string", "enum": list(swaps.KINDS)}})},
     "board": _object([], {"look": {"type": "object"}, "manner": {"type": "object"}, "style_parts": {"type": "object"}}),
     "swap": {"type": "array", "minItems": 1, "items": _object(["id", "what", "ask", "takes", "cost", "at"], {
         "id": _ID, "what": _TEXT, "ask": _TEXT, "takes": {"type": "string", "enum": list(swaps.TAKES)},
         "cost": {"type": "string", "enum": ["free", "estimate"]}, "most": {"type": "integer", "minimum": 1},
         "most_lines": {"type": "integer", "minimum": 1}, "optional": {"type": "boolean"}, "must": {"type": "boolean"},
         "make": film_shots.SCHEMA, "instead_of": _ID, "fit": {"type": "string", "enum": ["cutout"]}, "seconds": {"type": "number", "minimum": 0},
         "at": {"type": "array", "minItems": 1, "items": {"type": "object", "additionalProperties": False, "properties": {
             "plan": _TEXT, "scene": {"type": "string", "pattern": r"scenes/[\w.-]+\.html", "form": "`scenes/<name>.html`"}, "text": _TEXT,
             "part": _TEXT, "board": {"type": "string", "enum": list(swaps.COLOURS)}, "media": _FILE, "box": {"type": "string", "pattern": r"[1-9]\d*x[1-9]\d*", "form": "the box in which the scene shows it, such as `1080x1280`"}, "item": _ID,
             "drop": {"type": "array", "items": _ID}, "set": {"type": "object"}}}}})}})


# --- the Catalog ---------------------------------------------------------------------------------------

def folder(root: Path | None = None) -> Path:
    return (root / "packs" if root else data.packs_dir()) / FOLDER


def slugs(root: Path | None = None) -> list[str]:
    return sorted(p.parent.name for p in folder(root).glob(f"*/{RECORD}"))


def read(home: Path) -> dict:
    """One film from its folder: the record, the Plan, and the text of its scenes, drawings and transcripts that lie there."""
    record = yaml.safe_load((home / RECORD).read_text(encoding="utf-8"))
    plan = json.loads((home / PLAN).read_text(encoding="utf-8"))
    return {"record": record, "plan": plan, "texts": read_texts(home), "home": home}


def read_texts(home: Path) -> dict[str, str]:
    """The files of a film that hold words: its scenes, its drawings and its transcripts."""
    return {p.relative_to(home).as_posix(): p.read_text(encoding="utf-8", errors="replace")
            for p in sorted([*home.glob("scenes/*.html"), *home.glob("media/*.svg"), *home.glob("media/*.json")])}


def load(slug: str) -> dict:
    """One film of the Catalog. Its record also says which words of the example stand in each swap (`says`)."""
    if slug not in slugs():
        raise Refused(fault("reference", "pack", "a Starter Film of the Catalog", slug, f"Use one of: {', '.join(slugs())}.", allowed=slugs()))
    film = _known(folder() / slug, _mark(folder() / slug))
    return {**film, "record": swaps.with_says(film["record"], film["plan"], film["texts"])}


def _mark(home: Path) -> tuple:
    return tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in sorted([home / RECORD, home / PLAN, *home.glob("*/*")]))


@functools.lru_cache(maxsize=32)
def _known(home: Path, mark: tuple) -> dict:
    return read(home)


def size_of(plan: dict) -> dict:
    return frames.size(plan["sizes"][0]) or {"px": [0, 0], "shape": ""}


def rows() -> list[dict]:
    """The films as an agent chooses among them: one short row each."""
    out = []
    for slug in slugs():
        film = _known(folder() / slug, _mark(folder() / slug))
        record = film["record"]
        out.append({"slug": slug, "title": record["title"], "summary": record["summary"], "when": record["when"], "seconds": record["seconds"],
                    "shape": size_of(film["plan"])["shape"], "language": record["language"],
                    "free_to_change": [s["id"] for s in record["swap"] if s["cost"] == "free"],
                    **({"estimate_to_change": paid} if (paid := [s["id"] for s in record["swap"] if s["cost"] != "free"]) else {}),
                    **({"from_one_photo_usd": whole} if (whole := one_photo(film)) else {})})
    return out


def one_photo(film: dict) -> float:
    """What all shots of a film cost by the price tables when a person has one photo and no clip. 0 for a film that makes none."""
    return round(sum(film_shots.about(s, film) or 0.0 for s in film["record"]["swap"] if "make" in s), 2)


def asks(film: dict) -> list[dict]:
    """The swap list as an answer gives it: what to ask the person, what stands there now, what they give and what it costs."""
    keep = ("most", "most_lines", "optional", "must", "instead_of", "fit", "seconds")
    look = {**catalog.load_pack(film["record"]["style"])["look"], **(film["record"].get("board") or {}).get("look", {})}
    return [{"id": s["id"], "what": s["what"], "ask": s["ask"], "takes": s["takes"], "now": look.get(s["at"][0].get("board")) or swaps.now(film["plan"], s), "cost": s["cost"],
             **{k: s[k] for k in keep if k in s}, **({"says_example": True} if s.get("says") else {}), **({"make": _can_be_made(film, s)} if "make" in s else {})}
            for s in film["record"]["swap"]]


def _from_one_photo(film: dict) -> dict | None:
    """How somebody with one photo and no clip takes this film, and about what all its shots cost."""
    if not (usd := one_photo(film)):
        return None
    first = next(s["id"] for s in film["record"]["swap"] if s.get("make", {}).get("is") in ("shot", "speaker"))
    return {"about_usd": usd, "how": "Beside `swap` give `make_from`, the path of one photo of the product, and in `swap` what is seen in each shot, such as "
                                     f"{{\"{first}\": {{\"shows\": \"...\"}}}}. All of it is one Estimate, and any shot can be a file of their own instead."}


def _can_be_made(film: dict, swap: dict) -> dict:
    """How a shot can be made without a file for it: what to ask, what is seen when nobody says it, and about what it costs."""
    make = swap["make"]
    how = {"still": "From the shot `{of}`, at no cost.", "photo": "The person's photo itself (`make_from`)."}.get(make["is"], "").format(of=make.get("of"))
    return {**{k: make[k] for k in ("ask", "shows") if k in make}, **({"how": how} if how else {}), **({"about_usd": usd} if (usd := film_shots.about(swap, film)) else {})}


def unchanged(film: dict) -> list[str]:
    """What the film says that no swap touches: it stays as it is, in the film's own language, until somebody changes it by hand."""
    record = film["record"]
    values = {s["id"]: swaps.invented(s, n) for n, s in enumerate(record["swap"]) if "instead_of" not in s}
    plan, texts, _ = swaps.swapped(record, film["plan"], film["texts"], values)
    theirs = {str(v[0] if isinstance(v, list) else v) for v in values.values() if not isinstance(v, dict)}
    edit = {k: v for k, v in (plan.get("edit") or {}).items() if k in ("beats", "end_card", "captions", "words")}
    said = [line for name, text in texts.items() if name.startswith("scenes/") for line in swaps.lines_shown(text)]
    said += [text for path, text in _visible({"edit": edit, "items": [{k: i[k] for k in ("id", "text", "says", "shots", "seen", "prompt") if k in i} for i in plan["items"]]})
             if " " in text]
    return [line for line in dict.fromkeys(said) if not any(one in line for one in theirs)]


def people(film: dict, used: set[str] | None = None) -> list[str]:
    """What has to be said of the people in a film: that they are invented."""
    return [INVENTED.format(who=one["who"][:1].lower() + one["who"][1:]) for one in film["record"]["people"]
            if one["invented"] and (used is None or used & set(one["in"]))]


# --- the gate of one folder ----------------------------------------------------------------------------

_HOST = re.compile(r"(?<![\w@.-])(?:[a-z0-9-]+\.)+(?:example|com|net|org|io|ai|co|app|shop|store|dev|me|tv|uk|de|es|fr|it|rs|hr|eu|us)\b(?![\w(-])", re.I)
_HANDLE = re.compile(r"(?<![\w.])@[a-z][\w.]{2,}", re.I)
_MARKS = re.compile(r"[®™©℠]")


def faults(home: Path, styles: set[str]) -> list[str]:
    """Everything that is wrong with one film's folder, without drawing it. Empty for a film that can be given away."""
    try:
        film = read(home)
    except (OSError, ValueError, yaml.YAMLError) as no:
        return [f"{RECORD} or {PLAN} cannot be read ({type(no).__name__}: {str(no)[:160]})"]
    record, plan, texts = film["record"], film["plan"], film["texts"]
    if not isinstance(record, dict) or not isinstance(plan, dict):
        return [f"{RECORD} and {PLAN} each hold one object"]
    if (bad := [f"{RECORD}: `{e['field']}`: {e['rule']} (got {e['got']!r})" for e in shape.faults(record, SCHEMA, what="the record")]):
        return bad
    out = [f"{RECORD}: `{path}` still says TODO" for path, text in swaps.strings(record) if "TODO" in text]
    if record["slug"] != home.name:
        out.append(f"{RECORD}: `slug` is {record['slug']}, and the folder is {home.name}")
    if record["style"] not in styles:
        out.append(f"{RECORD}: `style` names no Style Pack ({record['style']})")
    if home.name in styles:
        out.append(f"{RECORD}: a Style Pack has this slug too, and `style` `action: fork` takes one name for both")
    out += [f"{PLAN}: leave out `{key}`: the Account that takes the film gives it" for key in ("board", "reuse_from") if key in plan]
    if (more := [e for e in shape.faults({**plan, "board": "b_00000000"}, files.PLAN, what="the Plan") if e["field"] != "items"]):
        out += [f"{PLAN}: `{e['field']}`: {e['rule']}" for e in more]
        return out
    return out + _files_faults(home, film) + _rights_faults(film) + _swap_faults(film)


def _files_faults(home: Path, film: dict) -> list[str]:
    record, plan, texts = film["record"], film["plan"], film["texts"]
    out: list[str] = []
    listed = {one["file"]: one for one in (*record["media"], record["finished"])}
    lying = {p.relative_to(home).as_posix(): p for p in home.rglob("*") if p.is_file() and p.name != ".DS_Store"}
    allowed = {RECORD, PLAN, *listed, *(name for name in lying if name.startswith("scenes/") and name.endswith(".html"))}
    out += [f"{name}: the record does not name this file" for name in sorted(set(lying) - allowed)]
    for name, one in listed.items():
        path = lying.get(name)
        if path is None:
            if not one.get("url"):
                out.append(f"{name}: it is neither in the folder nor at a `url`")
            continue
        blob = path.read_bytes()
        if one.get("url"):
            out.append(f"{name}: it lies in the folder and has a `url` too. Keep one of them")
        if files.sha256(path) != one["sha256"] or len(blob) != one["bytes"]:
            out.append(f"{name}: the file is not the one of the record (sha256 {files.sha256(path)}, {len(blob)} bytes)")
        if len(blob) > FILE_MOST:
            out.append(f"{name}: {len(blob)} bytes, and a shipped file has at most {FILE_MOST}. Give it a `url` and take it out of the folder")
    if (whole := sum(p.stat().st_size for p in lying.values())) > FOLDER_MOST:
        out.append(f"the folder has {whole} bytes, and a film adds at most {FOLDER_MOST} to the package")
    named = {text for _, text in swaps.strings(plan)}
    in_scenes = " ".join(text for name, text in texts.items() if name.startswith("scenes/"))
    ids = {item.get("id"): item for item in plan["items"] if isinstance(item, dict)}
    for one in record["media"]:
        if "item" in one:
            item = ids.get(one["item"])
            if item is None:
                out.append(f"{one['file']}: `item: {one['item']}` is no item of the Plan")
            elif "model" not in one:
                out.append(f"{one['file']}: the take of `{one['item']}` names its `model`")
        if Path(one["file"]).suffix in SEEN and "shows_example" not in one:
            out.append(f"{one['file']}: say with `shows_example` (true or false) whether it shows the example's own product, people or name. Look at it first")
        if "item" not in one and one["file"] not in named:
            out.append(f"{one['file']}: the Plan does not use it" + (". A scene does: name it in the `media` of its beat" if one["file"] in in_scenes else ""))
    takes = {one["sha256"]: one["item"] for one in record["media"] if "item" in one}
    out += [f"{one['file']}: it is the take of `{takes[one['sha256']]}`, and the Plan names it by its file. A new take would not be used: name the item instead"
            for one in record["media"] if "item" not in one and one["sha256"] in takes]
    out += [f"{PLAN}: {one['file']} is the take of `{one['item']}`. A new take would not be used: name the item instead" for one in record["media"] if "item" in one and one["file"] in named]
    taken = {one["item"] for one in record["media"] if "item" in one}
    out += [f"{PLAN}: the item `{name}` has no take in `media`, so nobody could start from this film at $0.00"
            for name, item in ids.items() if item.get("job") in swaps.MADE and name not in taken]
    scenes = {text for text in named if text.startswith("scenes/")}
    out += [f"{PLAN}: {name} is not in the folder" for name in sorted(scenes) if name not in texts]
    for beat in (plan.get("edit") or {}).get("beats") or ():     # the screens of a scene that never cuts name what stands on them
        page = swaps.named(texts.get(str(beat.get("scene")), "")) if beat.get("screens") else {}
        out += [f"{PLAN}: the screen `{screen.get('id')}` shows `{name}`, and {beat['scene']} has no element with this `id`" for screen in beat.get("screens") or () for name in screen.get("shows") or () if name not in page]
    out += [f"{name}: no beat of the Plan shows it" for name in sorted(texts) if name.startswith("scenes/") and name not in scenes]
    known = {one["file"] for one in record["media"]}
    out += [f"{PLAN}: {name} is not in `media` of the record" for name in sorted(t for t in named if t.startswith("media/") and " " not in t) if name not in known]   # `strings` also joins a list
    for name, text in texts.items():
        if name.startswith("scenes/"):
            out += [f"{name}: {found} is not in `media` of the record" for found in sorted(set(re.findall(r"media/[\w.-]+\.\w+", text)) - known)]
    return out


def _rights_faults(film: dict) -> list[str]:
    record, plan, texts = film["record"], film["plan"], film["texts"]
    out = [f"{one['file']}: `ours` is not true, and only what we made ourselves may ship" for one in record["media"] if not one["ours"]]
    known = {one["file"] for one in record["media"]}
    for one in record["people"]:
        if not one["invented"] and not one.get("consent"):
            out.append(f"`people`: {one['who']} is real, so `consent` says when and how they agreed that this film is given away")
        out += [f"`people`: {one['who']} is `in` {name}, which is no file of the film" for name in one["in"] if name not in known]
    ours = [word["says"] for word in record["example"]]
    for where, text in (*_visible(plan), *((name, swaps.shown_words(name, text)) for name, text in texts.items())):
        if (mark := _MARKS.search(text)):
            out.append(f"{where}: `{mark[0]}` marks somebody's brand. A film shows nobody else's")
        for found in dict.fromkeys(m[0] for m in (*_HOST.finditer(text), *_HANDLE.finditer(text))):
            if not any(swaps.said_in(says, found) is not None or swaps.said_in(found, says) is not None for says in ours):
                out.append(f"{where}: `{found}` is an address that `example` does not name. Whose is it?")
            elif not found.startswith("@") and not found.lower().endswith(".example"):
                out.append(f"{where}: `{found}` can be somebody's address, or become it. End an invented one in `.example`")
    return out


def _visible(plan: dict) -> list[tuple[str, str]]:
    """The texts of a Plan that people see or hear, without the names of files and things."""
    return [(f"{PLAN}: {path}", text) for path, text in swaps.strings(plan)
            if not re.search(r"(?:^|\.)(?:scene|source|file|media|id|kind|shows|\w+_file)(?:\[|$)", path)]


def _swap_faults(film: dict) -> list[str]:
    record, plan, texts = swaps.with_says(film["record"], film["plan"], film["texts"]), film["plan"], film["texts"]
    out: list[str] = []
    known, ids = {one["file"] for one in record["media"]}, [s["id"] for s in record["swap"]]
    out += [f"`swap`: the id `{one}` is there twice" for one in sorted({i for i in ids if ids.count(i) > 1})]
    out += [f"`example`: `{word['says']}` is too short to look for. Name the whole phrase, or give its swap `must: true`"
            for word in record["example"] if len(re.sub(r"[\W_]", "", word["says"])) < 2 or word["says"].isdigit()]
    for swap in record["swap"]:
        where = f"`swap.{swap['id']}`"
        if swap.get("instead_of") and swap["instead_of"] not in ids:
            out.append(f"{where}: `instead_of` names no swap ({swap['instead_of']})")
        for spot in swap["at"]:
            kinds = [k for k in swaps.PLACES if k in spot]
            if len(kinds) != 1:
                out.append(f"{where}: each entry of `at` names one of {', '.join(swaps.PLACES)}")
                continue
            kind, takes = kinds[0], swap["takes"]
            fits = {"plan": swaps.WORDS, "scene": ("words", "number", "colour"), "board": ("colour",), "media": swaps.OWN, "item": swaps.OWN}[kind]
            if takes not in fits:
                out.append(f"{where}: `takes: {takes}` cannot stand at `{kind}`")
            if swap.get("optional") and kind != "plan" and not (kind == "media" and not any(spot["media"] in text for text in texts.values())):
                out.append(f"{where}: only a field of the Plan, or a file that no scene shows, can be left out")
            try:
                if kind == "plan":
                    found = swaps.read(plan, spot["plan"])
                    if "part" in spot and (not isinstance(found, str) or not swaps.in_scene(found, found, spot["part"])):
                        out.append(f"{where}: `{spot['plan']}` does not hold `{spot['part']}`")
                    elif "part" not in spot and not isinstance(found, {"words": str, "lines": list, "number": (int, float)}.get(takes, object)):
                        out.append(f"{where}: `{spot['plan']}` holds {type(found).__name__}, and the swap takes {takes}")
                elif kind == "scene" and spot["scene"] not in texts:
                    out.append(f"{where}: {spot['scene']} is not in the folder")
                elif kind == "scene" and ("text" not in spot or not swaps.in_scene(texts[spot["scene"]], spot["text"], spot.get("part"))):
                    out.append(f"{where}: {spot['scene']} does not hold `{spot.get('part') or spot.get('text')}`")
                elif kind == "media" and spot["media"] not in known:
                    out.append(f"{where}: {spot['media']} is no file of the film")
                elif kind == "item" and spot["item"] not in {i.get("id") for i in plan["items"]}:
                    out.append(f"{where}: `{spot['item']}` is no item of the Plan")
            except swaps.NoPlace as no:
                out.append(f"{where}: {no}")
        if swap["takes"] in ("words", "lines") and "most" not in swap:
            out.append(f"{where}: say with `most` how many characters fit")
        now = swaps.now(plan, swap)
        if swap["takes"] == "words" and isinstance(now, str) and len(now) > swap.get("most", len(now)):
            out.append(f"{where}: our own text has {len(now)} characters, and `most` is {swap['most']}")
    out += film_shots.faults(record, plan, texts)
    if out:
        return out
    out += [f"`swap.{s['id']}`: `cost` is {'estimate' if swaps.paid(plan, s) else 'free'}, and the record says {s['cost']}"
            for s in record["swap"] if (s["cost"] == "estimate") != swaps.paid(plan, s)]
    # Every swap gets a value that nobody would write, and then nothing of the example may be left: once as the list
    # stands, once with every shot made, and once with each second way to change something (`instead_of`).
    values = {s["id"]: swaps.invented(s, n) for n, s in enumerate(record["swap"])}
    first = {s["id"]: values[s["id"]] for s in record["swap"] if "instead_of" not in s}
    ways = [("", first), *([(" with every shot made", {**first, **made})] if (made := film_shots.invented(record, plan, first)) else [])]
    ways += [(f" with `{s['id']}` instead of `{s['instead_of']}`", {**{k: v for k, v in first.items() if k != s["instead_of"]}, s["id"]: values[s["id"]]})
             for s in record["swap"] if "instead_of" in s]
    for with_, given in ways:
        try:
            new, pages, _ = swaps.swapped(record, plan, texts, given)
        except swaps.NoPlace as no:
            out.append(f"the swaps cannot be written{with_}: {no}")
            continue
        out += [f"after every swap{with_}, {PLAN}: {path} names an item that is no longer made. `drop` that too, or `set` it" for path in swaps.dangling(plan, new)]
        keep = {one["item"] for one in record["media"] if "item" in one} & _same_items(plan, new)
        for one in swaps.left(record, new, _in_use(record, new, pages, keep), given, keep):
            what = f"`{one['says']}` ({one['is']})" if "says" in one else f"{one['shows']} (`shows_example`)" if "shows" in one else f"`{one['must']}`"
            out.append(f"{what} stays in the film after every swap{with_}: {'; '.join(one['at'][:4])}. Change it in a swap")
    return list(dict.fromkeys(out))


def _same_items(old: dict, new: dict) -> set[str]:
    """The items that no swap touched: their own take of the film stays, and so does what stands on one that stays."""
    was = {i["id"]: i for i in old["items"]}
    same = {i["id"] for i in new["items"] if was.get(i["id"]) == i}
    while (gone := {i["id"] for i in new["items"] if i["id"] in same
                    and any(text in was and text not in same for _, text in swaps.strings({k: v for k, v in i.items() if k != "id"}))}):
        same -= gone
    return same


def _in_use(record: dict, plan: dict, texts: dict[str, str], takes: set[str]) -> dict[str, str]:
    """The texts that a film still shows: its scenes, and the drawings and transcripts that it or its takes use."""
    named = {text for _, text in swaps.strings(plan)}
    shown = {name: text for name, text in texts.items() if name in named}
    of_take = {one["file"] for one in record["media"] if one.get("item") in takes}
    return {**shown, **{name: text for name, text in texts.items() if name in of_take or any(name in page for page in shown.values())}}


# --- bringing a film into an Account --------------------------------------------------------------------

def _here(film: dict, until: float) -> dict[str, Path] | dict[str, int]:
    """Each file of a film, as it lies on this computer. While some are on their way: how many bytes are here and in all."""
    found: dict[str, Path] = {}
    listed = [one for one in (*film["record"]["media"], film["record"]["finished"])]
    late = False
    for one in listed:
        path = film["home"] / one["file"]
        if not path.is_file():
            try:
                path = None if late else film_files.fetch(one["url"], one["bytes"], one["sha256"], one["file"], until)
            except (film_files.NotHere, film_files.network.Failed) as no:
                raise Refused(fault("file", "pack", "a file of this film could not be fetched", one["file"],
                                    f"{no}. Connect this computer to the internet and make the same call again. What came already is kept.")) from None
            if path is None:
                late = True
                continue
        elif files.sha256(path) != one["sha256"]:
            raise Refused(fault("file", "pack", "a file of this film is damaged", one["file"], "Install OpenClips again: the package's own files changed."))
        found[one["file"]] = path
    if late:
        whole = sum(one["bytes"] for one in listed if one.get("url"))
        return {"bytes": whole, "here": whole - sum(film_files.missing(one["bytes"], one["sha256"], one["file"]) for one in listed if one.get("url"))}
    return found


def start(ws: Workspace, account_id: str, slug: str, *, name: str | None = None) -> dict:
    """Bring a film into an Account: a Board of its Style, and the film as a Run of that Board, made and paid by us.

    The Run has the film's Plan, scenes and media, and each take as a manifest row at $0.00 that names the
    film. Nothing is generated and nothing leaves the computer. While large files are still on their way
    the answer holds only `coming`, and nothing was made yet.
    """
    top, film = ws.top, load(slug)
    record = film["record"]
    acc = top.for_account(account_id)
    if name is None and (known := _brought(acc, record)):
        return {**_told(acc, film, known), "again": True, "files": []}
    got = _here(film, time.monotonic() + FETCH_S)
    if "here" in got:
        return {"coming": got}
    forked = catalog.fork_pack(top, account_id, record["style"], name=name or record["title"])
    run_id = acc.mint("runs", "r")
    try:
        written = _begin(acc, film, got, forked["board"], run_id)
        worn = brand.dress(top, account_id, forked["board"])
    except BaseException:     # a film comes in whole or not at all
        for half in (acc.path("runs", run_id), acc.path("boards", forked["board"])):
            shutil.rmtree(half, ignore_errors=True)
        if forked["default_board_set"]:
            accounts.update(top, account_id, default_board=None)
        raise
    return {**_told(acc, film, run_id), "files": list(dict.fromkeys([*forked["files"], *(top.rel(p) for p in written), *worn]))}


def _begin(acc: Workspace, film: dict, got: dict[str, Path], board: str, run_id: str) -> list[Path]:
    """Write a film into its new Board and Run."""
    top, record, slug = acc.top, film["record"], film["record"]["slug"]
    if (own := record.get("board")):     # what the film's own Board had beyond its Style Pack
        catalog.patch_board(top, str(acc.account_id), board, look_patch=own.get("look"), manner_patch=own.get("manner"), style_parts=own.get("style_parts"),
                            approve=True, reason=f"{brand.CAME} {slug}")
    written: list[Path] = []
    mark = {"slug": slug, "version": record["version"], "sha256": files.digest({k: v for k, v in record.items() if k != "swap"})}
    with acc.lease(runs.scope(run_id)):
        for rel, path in got.items():
            written.append(acc.write(acc.path("runs", run_id, rel), path.read_bytes()))
        for rel, text in film["texts"].items():
            if rel.startswith("scenes/"):
                written.append(acc.write(acc.path("runs", run_id, rel), text))
        plan = {"version": film["plan"]["version"], **{k: v for k, v in film["plan"].items() if k != "version"}, "board": board}
        plan = in_run(plan, run_id)
        state = {"version": files.RUN_VERSION, "id": run_id, "estimate": None, "takes": [], "film": mark, "by": top.who()["user"], "at": workspace.now()}
        checked = plans.check(acc, plan)
        if checked["errors"]:
            raise Refused(*checked["errors"])
        files.save_run(acc, {**state, "estimate": runs.stand(acc, state, plan, checked, keep=False)["estimate"]})
        takes = [_take(one, checked, run_id, mark) for one in record["media"] if "item" in one]
        if takes:     # the film holds its own takes, so its items are made and nothing is to pay
            files.save_manifest(acc, run_id, {"version": files.MANIFEST_VERSION, "rows": takes})
            plan["reuse_from"] = {"run": run_id, "items": [one["item"] for one in takes]}
            checked = plans.check(acc, plan)
        came = {"plan": files.digest(plan), "scenes": {name: files.sha256(acc.path("runs", run_id, name)) for name in film["texts"] if name.startswith("scenes/")}}
        written += [acc.write_json(acc.path("runs", run_id, KEPT), {**record, "as_it_came": came}), files.save_plan(acc, run_id, plan),
                    files.save_run(acc, {**state, "estimate": runs.stand(acc, state, plan, checked, keep=False)["estimate"]})]
        line = catalog.lineage_file(acc, board)
        acc.write_json(line, {**acc.read_json(line), "film": {**mark, "run": run_id}})
    return written


def _brought(acc: Workspace, record: dict) -> str | None:
    """The Run as which this Account has the film already, with its Board."""
    for run_id in files.run_ids(acc):
        try:
            mark = files.run(acc, run_id).get("film") or {}
            if mark.get("slug") == record["slug"] and mark.get("version") == record["version"] and "run" not in mark \
                    and files.plan(acc, run_id)["board"] in files.board_ids(acc):
                return run_id
        except Refused:
            continue
    return None


def _take(one: dict, checked: dict, run_id: str, mark: dict) -> dict:
    """The manifest row of an item whose file came with the film."""
    paid = next(p for p in checked["paid"] if p["item"] == one["item"])
    row = runs.reused_row_id(one["item"], one["sha256"])
    return {"id": row, "item": one["item"], "job": paid["kind"], "source": "reused",
            "reused_from": {"run": run_id, "row": row, "sha256": one["sha256"]}, "file": one["file"], "sha256": one["sha256"], "bytes": one["bytes"],
            "width": one.get("width"), "height": one.get("height"), **({"seconds": one["seconds"]} if "seconds" in one else {}),
            "model": one["model"], "usd": 0.0, "record": f"film:{mark['slug']}@{mark['version']}/{one['file']}",
            "from": runs.made_from(checked, paid), "at": workspace.now()}


def _told(acc: Workspace, film: dict, run_id: str) -> dict:
    record, board = film["record"], files.plan(acc, run_id)["board"]
    swap, has = brand.known(acc, film, board, asks(film))
    show = acc.path("runs", run_id, SHOW)
    return {"board": {"id": board, "name": files.board(acc, board)["name"]},
            "film": {"slug": record["slug"], "title": record["title"], "summary": record["summary"], "works": record["works"], "run": run_id,
                     "show": acc.top.rel(show), "seconds": record["seconds"], "shape": size_of(film["plan"])["shape"], "language": record["language"],
                     "rights": record["rights"], **({"people": said} if (said := people(film)) else {}),
                     **({"from_one_photo": how} if (how := _from_one_photo(film)) else {})},
            "swap": swap, **({"brand": has} if has else {}), **({"stays": stays} if (stays := unchanged(film)) else {})}


def in_run(plan: dict, run_id: str) -> dict:
    """A film's Plan as a Run holds it. An item reads a photo by its path in the Account, and so names the Run's folder."""
    return {**plan, "items": _renamed(plan["items"], lambda t: f"runs/{run_id}/{t}" if t.startswith("media/") else t)}


def out_of_run(plan: dict, run_id: str) -> dict:
    """The other way round: the places of the swap list name `media/<name>` everywhere."""
    return {**plan, "items": _renamed(plan["items"], lambda t: t.removeprefix(f"runs/{run_id}/"))}


def _renamed(value: object, name) -> object:
    if isinstance(value, dict):
        return {k: _renamed(v, name) for k, v in value.items()}
    if isinstance(value, list):
        return [_renamed(v, name) for v in value]
    return name(value) if isinstance(value, str) else value


# --- a film in an Account ------------------------------------------------------------------------------

def of(ws: Workspace, run_id: str) -> dict | None:
    """The film that a Run is, or was made from: its record as it was brought in, the Run that holds it, and what was
    given. None for any other Run."""
    try:
        mark = files.run(ws, run_id).get("film")
        if not mark:
            return None
        home = mark.get("run") or run_id
        path = ws.path("runs", home, KEPT)
        record = ws.read_json(path) if path.is_file() else load(mark["slug"])["record"]
    except (Refused, OSError, ValueError):
        return None
    return {"record": record, "mark": mark, "run": home, "itself": "run" not in mark, "given": mark.get("given") or {}}


def title(ws: Workspace, run_id: str, plan: dict) -> str:
    """What a film is called on each page that a person sees, and its file when they save it. One that was made from ours has the
    name of their Account and never our title. Any other has the name of its Board."""
    if ws.account_id and "run" in (files.run(ws, run_id).get("film") or {}):
        return accounts.get(ws.top, ws.account_id)["name"]
    return str((files.board(ws, plan["board"]) or {}).get("name") or "Film")


def pages(ws: Workspace, film: dict, run_id: str) -> dict[str, str]:
    """The texts of a film as a Run holds them now: a scene that was changed by hand counts as it is."""
    out: dict[str, str] = {}
    for home in dict.fromkeys((film["run"], run_id)):
        out |= read_texts(ws.path("runs", home))
    return out


def changed_by_hand(ws: Workspace, film: dict, plan: dict | None = None) -> list[dict]:
    """A fault when the film's own Run is not as it came, or a Plan for it is another one. A person's film is a Run of its own."""
    came = film["record"].get("as_it_came") or {}
    what = [name for name, was in (came.get("scenes") or {}).items()
            if not (path := ws.path("runs", film["run"], name)).is_file() or files.sha256(path) != was]
    what += ["its Plan"] if came and files.digest(plan if plan is not None else files.plan(ws, film["run"])) != came["plan"] else []
    return [fault("example", "run", f"the Run {film['run']} is our own film `{film['mark']['slug']}`, and it stays as it came. Here {', '.join(what)} is another one", film["run"],
                  f"Make the person's film from it with `plan` (`action: variants`, `run: {film['run']}`, `swap`), and change that Run by hand. When a file of ours was "
                  "changed already, bring the film in again with `style` (`action: fork`) under another `name`.")] if what else []


def _file_of(ws: Workspace, run_id: str, text: str, own: dict[str, str]) -> Path | None:
    """The file that a text of a Plan names, found as the timeline finds it. `own` says where a person's file lies until the Run has it."""
    if len(text) > 240 or not re.search(r"\.\w{2,5}$", text):
        return None
    text = own.get(text, text).removeprefix(f"accounts/{ws.account_id}/")
    try:
        inside = ws.path(text)
        beside = None if text.startswith(("runs/", "boards/")) else ws.path("runs", run_id, text)
    except ValueError:
        return None
    return beside if beside and beside.is_file() else inside if inside.is_file() else None


def looked_at(ws: Workspace, film: dict, plan: dict, run_id: str, *, pages_: dict[str, str] | None = None, own: dict[str, str] | None = None) -> dict:
    """What a Plan really shows, for the search after our example: the text of each file that it names, under whatever name, and
    our own media by the names that they have in the film, also when somebody copied them."""
    ours = {(one["bytes"], one["sha256"]): one["file"] for one in film["record"]["media"]}
    sizes = {size for size, _ in ours}
    texts = {name: text for name, text in read_texts(ws.path("runs", film["run"])).items() if name.startswith("media/")}
    same: dict[str, str] = {}
    for text in dict.fromkeys(text for _, text in swaps.strings(plan)):
        path = _file_of(ws, run_id, text, own or {})
        if path is None:
            continue
        size = path.stat().st_size
        if size in sizes and (name := ours.get((size, files.sha256(path)))):
            same[text] = name
        elif path.suffix.lower() in (".html", ".svg", ".json"):
            texts[text] = path.read_text(encoding="utf-8", errors="replace")
    return {"plan": _renamed(plan, lambda t: same.get(t, t)), "texts": {**texts, **(pages_ or {})}}


def given(ws: Workspace, film: dict, plan: dict, wanted: object, where: str, make_from: object = None) -> tuple[dict, list[dict], list[str]]:
    """What a person gives for a film's swaps, checked: the values as `swaps.swapped` takes them, every fault, and what
    was done to their files. A phone photo gets a JPEG copy, and one that a clip starts on is cut to its shape.

    `make_from` is one photo of their product: each shot that the film can make and that they gave nothing for is made from it."""
    record = film["record"]
    if not isinstance(wanted, dict):
        return {}, [fault("shape", where, "`swap` holds a value for each thing that changes, by its id", wanted,
                          f"Give an object such as {{\"{record['swap'][0]['id']}\": ...}}.")], []
    wanted, by_id = dict(wanted), {s["id"]: s for s in record["swap"]}
    if (logo := brand.logo(ws)):      # a logo that the person confirmed is not asked for again
        wanted |= {s["id"]: logo for s in record["swap"] if s["takes"] == "logo" and s["id"] not in wanted}
    out: dict[str, object] = {}
    bad: list[dict] = []
    said: list[str] = []
    making: dict[str, object] = {}
    photo = None
    if make_from is not None:
        photo, making = _made_from(ws, film, wanted, make_from, f"{where.removesuffix('.swap')}.make_from", bad, said)
    for name, value in wanted.items():
        at, swap = f"{where}.{name}", by_id.get(name)
        if swap is None:
            bad.append(fault("reference", at, "a swap of this film", name, f"Use one of: {', '.join(by_id)}.", allowed=list(by_id)))
            continue
        if swap.get("make", {}).get("is") in ("shot", "speaker") and isinstance(value, dict):
            making[name] = value
            continue
        try:
            out[name] = _value(ws, film, swap, plan, value, at, said)
        except Refused as no:
            bad += no.errors
    for name in by_id:
        if name in making:
            try:
                out[name] = _shot(ws, film, plan, by_id[name], making[name], photo, out, f"{where}.{name}", said)
            except Refused as no:
                bad += no.errors
    for swap in record["swap"]:
        if swap.get("make", {}).get("is") == "still" and swap["id"] not in wanted and (of := out.get(swap["make"]["of"])) and (photo or "items" in of):
            try:
                out[swap["id"]] = _still_of(ws, swap, of, f"{where}.{swap['id']}")
            except Refused as no:
                bad += no.errors
    for name in out:
        if (other := by_id[name].get("instead_of")) in out:
            bad.append(fault("shape", f"{where}.{name}", f"`{name}` stands instead of `{other}`, so a film has one of them", name, f"Leave out `{other}` or `{name}`."))
    made = [one for one in out.values() if isinstance(one, dict) and "items" in one]
    said += [*([MADE] if any("asset" not in one for one in made) else []), *([BESIDE] if any("make" in one for one in made) else [])]
    return out, bad, [*said, *_letters(record, plan, pages(ws, film, film["run"]), out)]


def _photo(ws: Workspace, film: dict, value: object, at: str, said: list[str]) -> str:
    """The path of a person's photo of their product, from which shots are made."""
    try:
        path = ws.path(value.strip()) if isinstance(value, str) and value.strip() else None
    except ValueError:
        path = None
    if path is None or not path.is_file():
        raise Refused(fault("file", at, "the path of a photo of the product in the Account folder", value,
                            f"Ask for one clear photo of the whole product. Copy it into the Account folder, such as {ws.root}/inbox/, and give its path from there, such as `inbox/mine.jpg`."))
    _not_ours(film, path, value, at, "Ask for a photo of the person's own product.")
    opened, notes = photos.opened(ws, {"value": ws.rel(path)})
    said += notes
    path = ws.path(opened["value"])
    head = path.read_bytes()
    if not media.whole(head):
        raise Refused(fault("file", at, "a photo is a whole JPEG, PNG or WebP file", value, "Save it again from the original."))
    if min(size := media.size(head) or (0, 0)) < plans.PHOTO_SIDE:
        raise Refused(fault("file", at, f"a photo from which shots are made has at least {plans.PHOTO_SIDE} px on its shorter side", f"{size[0]} x {size[1]}", "Ask for the original from the phone, not a copy out of a chat."))
    return ws.rel(path)


def _made_from(ws: Workspace, film: dict, wanted: dict, make_from: object, at: str, bad: list[dict], said: list[str]) -> tuple[str | None, dict]:
    """The one photo for all, and each shot that nothing was given for. The film's own photo is that photo too."""
    can = [s for s in film["record"]["swap"] if "make" in s]
    if not any(s["make"]["is"] in ("shot", "speaker") for s in can):
        bad.append(fault("reference", at, "no shot of this film is made from a photo", make_from, "Leave `make_from` out, and give the photo in `swap`."))
        return None, {}
    try:
        photo = _photo(ws, film, make_from, at, said)
    except Refused as no:
        bad += no.errors
        return None, {}
    for s in can:
        if s["make"]["is"] == "photo" and s["id"] not in wanted:
            wanted[s["id"]] = make_from
    return photo, {s["id"]: {} for s in can if s["make"]["is"] in ("shot", "speaker") and s["id"] not in wanted}


def _shot(ws: Workspace, film: dict, plan: dict, swap: dict, value: dict, photo: str | None, given_: dict, at: str, said: list[str]) -> dict:
    mine = _photo(ws, film, value["make"], at, said) if swap["make"]["is"] == "shot" and "make" in value else photo
    built, no = film_shots.answer(swap, value, at, shape=film_shots.shape_of(plan), photo=mine, spoken=given_.get(swap["make"].get("says")))
    if no:
        raise Refused(no)
    return built


def _still_of(ws: Workspace, swap: dict, of: dict, at: str) -> dict:
    """A picture of another shot. Of one that is made it is the picture that the shot starts on, which `take_in` puts there once it
    is picked: until then the person's photo lies in its place, so that the scene names a file."""
    if "items" in of:
        return {"name": f"media/{swap['id']}-own.png", "path": of["make"], "take": of["items"][0]["id"]}
    frame = photos.frame(ws, ws.path(of["path"]), 1.0)
    if frame is None:
        raise Refused(fault("file", at, "a frame of the person's clip could not be taken out", of["path"], swap["ask"]))
    return {"name": f"media/{swap['id']}-own.jpg", "path": ws.rel(frame)}


def take_in(ws: Workspace, run_id: str) -> list[Path]:
    """Put the picture that a made shot starts on where a scene of the film shows it, once the person picked it."""
    run = files.run(ws, run_id)
    wanted = {one["name"]: one["take"] for one in ((run.get("film") or {}).get("given") or {}).values() if isinstance(one, dict) and one.get("take")}
    rows_ = {row["id"]: row for row in files.manifest(ws, run_id)["rows"]} if wanted else {}
    out = []
    for name, item in wanted.items():
        row, there = runs._resolve_manifest_row(run, rows_, item), ws.path("runs", run_id, name)
        if row and (blob := ws.path("runs", run_id, row["file"]).read_bytes()) != (there.read_bytes() if there.is_file() else None):
            out.append(ws.write(there, blob))
    return out


def shots_said(shots: list[dict], sum_usd: float) -> str:
    """The one line that a person says yes to: each shot that is made with its price, what else is new, and the sum."""
    rest = round(sum_usd - sum(one["usd"] for one in shots), 4)
    each = "; ".join(f"`{one['swap']}` {one['price']} ({one['shows'].rstrip('.')})" for one in shots)
    return (f"What is made: {each}." + (f" The voice and what else is new: {jobs.dollars(rest)}." if rest > 0 else "") + f" Together {jobs.dollars(sum_usd)}, for all of it in one yes "
            f"(`approve.ceiling_usd`: {math.ceil(round(sum_usd * 100, 4)) / 100:.2f}). Each of these shots can be a file of their own instead, at no cost.")


def _letters(record: dict, plan: dict, texts: dict[str, str], given_: dict) -> list[str]:
    """A word about each line in letters that none of the film's fonts has: a font of the computer would step in and say nothing."""
    out, shelf = [], [data.font(name) for name in data.fonts()]
    for swap in record["swap"]:
        value = given_.get(swap["id"])
        lines = [one for one in (value if isinstance(value, list) else [value]) if isinstance(one, str)] if swap["takes"] in ("words", "lines") else []
        for spot in swap["at"]:
            if not lines or not ("scene" in spot or spot.get("plan", "").startswith("edit.")):
                continue
            page = texts.get(spot.get("scene"), "")
            style = re.sub(r"@font-face\s*\{[^}]*\}", "", page)
            set_ = [font for font in shelf if font["file"] in page and re.search(rf"[\s,\"':]{re.escape(font['family'])}[\s,;\"'}}]", style)] or shelf
            text = swaps.unmarked(" ".join(lines))
            if (missing := set.intersection(*(set(fonts.lacks(font, text)) for font in set_))):
                out.append(f"`{swap['id']}`: no font of this film has the letters {' '.join([one for one in dict.fromkeys(text) if one in missing][:8])}. The computer that draws the film would take a font of its "
                           "own there, which looks different on each one. Write the line in other letters when the language allows it. Else look at a still first and show it to the person.")
                break
    return out


def kept(given_: dict) -> dict:
    """What was given, as the Run keeps it: the items that make a shot stand in its Plan."""
    return {name: {k: v for k, v in one.items() if k not in ("items", "heard", "set")} if isinstance(one, dict) else one for name, one in given_.items()}


def _value(ws: Workspace, film: dict, swap: dict, plan: dict, value: object, at: str, said: list[str]) -> object:
    takes, most = swap["takes"], swap.get("most")
    if value is False and swap.get("optional"):
        return False
    if takes in ("words", "lines"):
        lines = value if takes == "lines" else [value]
        if not isinstance(lines, list) or not lines or not all(isinstance(one, str) and one.strip() for one in lines):
            raise Refused(fault("shape", at, f"`{swap['id']}` is {'a list of lines' if takes == 'lines' else 'a text'}", value,
                                f"{swap['ask']}" + (" `false` leaves it out." if swap.get("optional") else "")))
        lines = [one.strip() for one in lines]
        if (long := next((one for one in lines if most and len(swaps.unmarked(one)) > most), None)):
            raise Refused(fault("shape", at, f"at most {most} characters fit there, and this has {len(long)}", long, "Say it shorter, in the person's own sense, and show them the shorter line."))
        for spot in swap["at"] if takes == "words" else ():
            had = swaps.marks(str(spot.get("part") or swaps.read(plan, spot["plan"]))) if "plan" in spot else []
            if len({re.sub(r"\W", "", one) for one in had}) > 1 and (gone := [one for one in had if one not in swaps.marks(lines[0])]):
                raise Refused(fault("shape", at, "pictures of this film wait for words that ours marks, and the new text has no such marks", lines[0],
                                    f"Write {', '.join(f'`{one}`' for one in gone)} into the new text too, each pair around the words that its picture belongs to. "
                                    f"They are not spoken. Ours is: {spot.get('part') or swaps.read(plan, spot['plan'])}"))
        if takes == "lines" and len(lines) > swap.get("most_lines", len(lines)):
            raise Refused(fault("shape", at, f"at most {swap['most_lines']} lines fit there", len(lines), "Keep the strongest lines."))
        return lines if takes == "lines" else lines[0]
    if takes == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or (most and value > most):
            raise Refused(fault("shape", at, f"`{swap['id']}` is a number{f' up to {most}' if most else ''}", value, swap["ask"]))
        return value
    if takes == "colour":
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
            raise Refused(fault("shape", at, "a colour is written as #rrggbb", value, "Read the colour from the person's logo or website, and give it as #rrggbb."))
        return value.strip().lower()
    return _own_file(ws, film, swap, plan, value, at, said)


def _own_file(ws: Workspace, film: dict, swap: dict, plan: dict, value: object, at: str, said: list[str]) -> dict:
    what = swaps.OWN[swap["takes"]]
    value, focus = _where_it_is(swap, value, at)
    try:
        path = ws.path(value.strip()) if isinstance(value, str) and value.strip() else None
    except ValueError:
        path = None
    if path is None or not path.is_file():
        raise Refused(fault("file", at, f"`{swap['id']}` is the path of {what} in the Account folder", value,
                            f"{swap['ask']} Copy their file into the Account folder, such as {ws.root}/inbox/, and give its path from there, such as `inbox/mine.jpg`."))
    _not_ours(film, path, value, at, f"{swap['ask']} Give a file of the person's own.")
    opened, notes = photos.opened(ws, {"value": ws.rel(path)})
    said += notes
    path = ws.path(opened["value"])
    head = path.read_bytes()
    if swap["takes"] in ("photo", "logo"):
        kind = media.whole(head) or ("SVG" if swap["takes"] == "logo" and media.svg(head) else None)
        if not kind:
            raise Refused(fault("file", at, f"{what} is a whole JPEG, PNG or WebP{' or SVG' if swap['takes'] == 'logo' else ''} file", value, "Save it again from the original."))
        if swap.get("fit") == "cutout" and kind != "SVG" and not _cut_out(head):
            raise Refused(fault("file", at, "the film shows the thing alone there, so its photo has no background", value,
                                f"Run `openclips remove-background --input \"{path}\"`: it is free and works on this computer. Then give the PNG that it writes."))
        ending = media.PICTURES.get(kind, "svg")
        if kind != "SVG" and (shape_ := _shape_wanted(plan, swap)):
            path, note = photos.cut(ws, path, shape_, focus or (.5, .5))
            said += [note] if note else []
            ending, focus = path.suffix.lstrip("."), None
        elif swap["takes"] == "photo" and swap.get("fit") != "cutout" and not focus and (share := _much_goes(film, swap, media.size(head))):
            said.append(f"`{value}` has another shape than ours in this film, so up to {share:.0%} of it is out of the picture, and the film looks at its middle. Look at a still first. "
                        f"When the product is cut off, say where its middle is, from 0 to 1 from the left and from the top: \"{swap['id']}\": {{\"file\": \"{value}\", \"focus\": [0.3, 0.6]}}.")
    else:
        lasts, ending = _lasts(path, head, swap["takes"]), path.suffix.lower().lstrip(".")
        if not lasts:
            raise Refused(fault("file", at, f"{what} that can be opened", value, "Give an MP4 or MOV clip, or a WAV, MP3 or M4A sound."))
        if lasts + 0.05 < swap.get("seconds", 0):
            raise Refused(fault("file", at, f"the film uses {swap['seconds']:g} s of it, and this lasts {lasts:.1f} s", value, "Give a longer one, or make the film shorter there in its Plan."))
        if swap["takes"] == "clip" and (share := _much_goes(film, swap, _clip_size(path, head))):
            said.append(f"`{value}` has another shape than ours in this film, so up to {share:.0%} of it is out of the picture, and the film shows its middle. Look at a still first. "
                        "When the product is cut off, cut the clip to our shape around it and give that file.")
    return {"name": f"media/{swap['id']}-own.{ending}", "path": ws.rel(path), **({"focus": focus, "view": _view(focus, media.size(head), _box(film, swap))} if focus else {})}


def _not_ours(film: dict, path: Path, value: object, at: str, fix: str) -> None:
    if (ours := next((one for one in film["record"]["media"] if one.get("shows_example") and one["sha256"] == files.sha256(path)), None)):
        raise Refused(fault("example", at, f"this is our own `{ours['file']}`, which shows our invented example", value, fix))


def _where_it_is(swap: dict, value: object, at: str) -> tuple[object, list[float] | None]:
    """The file of a swap, and where in a photo the product is, when the person's agent says it: `{"file", "focus": [x, y]}`."""
    if not isinstance(value, dict):
        return value, None
    focus = value.get("focus")
    fine = isinstance(focus, list) and len(focus) == 2 and all(isinstance(n, (int, float)) and not isinstance(n, bool) and 0 <= n <= 1 for n in focus)
    if swap["takes"] != "photo" or swap.get("fit") == "cutout" or set(value) - {"file", "focus"} or not (fine or focus is None):
        how = "Give the path of the file." if swap["takes"] != "photo" or swap.get("fit") == "cutout" else "Write {\"file\": \"inbox/mine.jpg\", \"focus\": [0.3, 0.6]}: the middle of the product, from 0 to 1 from the left and from the top."
        raise Refused(fault("shape", at, f"`{swap['id']}` is a file" + (", and where the product is in it" if "focus" in how else ""), value, how))
    return value.get("file"), [round(float(n), 2) for n in focus] if focus else None


def as_asked(given_: dict) -> dict:
    """What was given, in the form in which it is asked for: the same call can be made with it again."""
    def one(value: object) -> object:
        if not isinstance(value, dict):
            return value
        if "path" not in value:
            return {k: value[k] for k in ("make", "shows", "voice", "asset") if k in value}
        return {"file": value["path"], "focus": value["focus"]} if value.get("focus") else value["path"]
    return {k: one(v) for k, v in given_.items() if not (isinstance(v, dict) and v.get("take"))}


def _box(film: dict, swap: dict) -> tuple[int, int] | None:
    """The box in which a scene shows the picture of a swap: the one that the record names, or else the shape of ours."""
    if (told := next((spot["box"] for spot in swap["at"] if spot.get("box")), None)):
        wide, high = told.split("x")
        return int(wide), int(high)
    ours = next((one for spot in swap["at"] for one in film["record"]["media"] if one["file"] == spot.get("media") and one.get("width")), None)
    return (ours["width"], ours["height"]) if ours else None


def _view(focus: list[float], size: tuple[int, int] | None, box: tuple[int, int] | None) -> dict:
    """How a photo that covers its box is moved so that the middle of the product comes to the middle of the box, as far as the photo
    reaches: `position` is what CSS calls `object-position`, and `at` is where the product then stands in the box."""
    position, at = [.5, .5], list(focus)
    if size and box:
        scale = max(box[0] / size[0], box[1] / size[1])
        for n in (0, 1):
            seen = min(1.0, box[n] / (size[n] * scale))
            left = min(max(0.0, focus[n] - seen / 2), 1 - seen)
            position[n], at[n] = (left / (1 - seen) if seen < .999 else .5), (focus[n] - left) / seen
    return {"position": [round(one, 3) for one in position], "at": [round(min(1.0, max(0.0, one)), 3) for one in at]}


def _much_goes(film: dict, swap: dict, size: tuple[int, int] | None) -> float:
    """How much of a person's picture is cut away where it takes the place of ours, when that is more than a tenth."""
    ours = next((one for spot in swap["at"] for one in film["record"]["media"] if one["file"] == spot.get("media") and one.get("width")), None)
    if not ours or not size:
        return 0.0
    box = _box(film, swap)

    def out(wide: int, high: int) -> tuple[float, bool]:
        ratio = (wide / high) / (box[0] / box[1])
        return 1 - min(ratio, 1 / ratio), ratio > 1   # how much, and whether it goes at the sides
    (share, sides), (as_ours, ours_sides) = out(*size), out(ours["width"], ours["height"])
    return share if share > .1 and (sides != ours_sides or share > as_ours + .1) else 0.0


def _clip_size(path: Path, blob: bytes) -> tuple[int, int] | None:
    seen = media.measure(blob) or {}
    if not seen.get("width"):
        try:
            seen = video_engine.probe_video(path)
        except Exception:   # as in `_lasts`: what cannot be measured has no size
            return None
    return (int(seen["width"]), int(seen["height"])) if seen.get("width") and seen.get("height") else None


def _lasts(path: Path, blob: bytes, takes: str) -> float | None:
    """How long a person's clip or sound lasts. None when it is none of these, or cannot be opened."""
    known = media.measure(blob) if takes == "clip" else media.measure_audio(blob)
    if known and (takes == "sound" or known["width"]):
        return float(known["seconds"])
    if takes == "sound":
        return audio.probe_duration(path)
    try:
        seen = video_engine.probe_video(path)
    except Exception:   # the program that looks into a file says no in many ways, and each means that it is no clip
        return None
    return float(seen["duration_s"]) if seen["width"] else None


def _cut_out(blob: bytes) -> bool:
    picture = pictures._decode_rgba(blob)
    return picture is not None and float((picture[:, :, 3] < 20).mean()) > 0.02


def _shape_wanted(plan: dict, swap: dict) -> str | None:
    """The shape of the clip that starts on this photo, when one does: a clip keeps the shape of its photo."""
    names = {spot["media"] for spot in swap["at"] if "media" in spot}
    return next((item["shape"] for item in plan.get("items") or () if isinstance(item, dict) and item.get("shape")
                 and {item.get("frame"), item.get("end_frame")} & names), None)


def colour_faults(ws: Workspace, film: dict, board_id: str, colours: dict[str, str], where: str, *, but: str = "") -> tuple[list[dict], list[str]]:
    """Whether a person's colours can go on the Board: no other film on it stands in other ones, and words can still be read.
    `but` is the Run whose own colours change."""
    if not colours:
        return [], []
    stands = {spot["board"]: swap["id"] for swap in film["record"]["swap"] for spot in swap["at"] if "board" in spot}
    for other in files.run_ids(ws):
        if other == but:
            continue
        mark = files.run(ws, other).get("film") or {}
        if mark.get("run") == film["run"] and files.plan(ws, other).get("board") == board_id:
            has = {k: v for k, swap in stands.items() if (v := (mark.get("given") or {}).get(swap)) and k in colours and v != colours[k]}
            if has:
                return [fault("shape", where, f"the film {other} on this Board has other colours ({', '.join(f'{k} {v}' for k, v in has.items())}), and all films of one Board have one set",
                              colours, "Leave the colours out to keep those. For other ones bring the film in again: `style` (`action: fork`) with the same `pack` and another `name`.")], []
    look = ws.read_json(files.look_file(ws, board_id))
    new = {**{k: look[k] for k in swaps.COLOURS}, **colours}
    of_words, was = timeline._contrast(new["ink"], new["paper"]), timeline._contrast(look["accent"], look["paper"])
    if of_words < READABLE:
        return [fault("shape", where, f"words in {new['ink']} on {new['paper']} cannot be read (contrast {of_words:.1f}, at least {READABLE})", colours,
                      "Give a dark and a light one of the person's colours as `ink` and `paper`, together.")], []
    if (accent := timeline._contrast(new["accent"], new["paper"])) < min(3.0, was):
        return [], [f"The accent {new['accent']} is faint on {new['paper']} (contrast {accent:.1f}). Look at the words that stand in it before you show the film."]
    return [], []


def own_takes(ws: Workspace, film: dict, plan: dict) -> set[str]:
    """The items of a Plan whose take is still the film's own file, through however many Runs it came."""
    ours = {one["sha256"] for one in film["record"]["media"] if "item" in one}
    reuse = plan.get("reuse_from") if isinstance(plan.get("reuse_from"), dict) else {}
    wanted = {item: reuse.get("run") for item in reuse.get("items") or ()}
    for item in plan.get("items") or ():
        if isinstance(item, dict) and isinstance(item.get("reuse_from"), dict):
            wanted[item.get("id")] = item["reuse_from"].get("run")
    out = set()
    for item, run_id in wanted.items():
        try:
            rows_ = files.manifest(ws, str(run_id))["rows"] if re.fullmatch(files.RUN_ID, str(run_id)) else []
        except Refused:
            continue
        if any(row["item"] == item and row["sha256"] in ours for row in rows_):
            out.add(item)
    return out


def in_use(film: dict, seen: dict, takes: set[str]) -> set[str]:
    """The media of a film that a Plan made from it still shows or plays (`looked_at`)."""
    named = {text for _, text in swaps.strings(out_of_run(seen["plan"], film["run"]))}
    return {one["file"] for one in film["record"]["media"] if one["file"] in named or one.get("item") in takes
            or any(one["file"] in text for name, text in seen["texts"].items() if name in named)}


def ours_still(film: dict, seen: dict, said: dict, told: set[str]) -> list[str]:
    """What to tell the person of the lines that are still ours, word for word, though they hold nothing of the example."""
    plan = out_of_run(seen["plan"], film["run"])
    lines = [f"`{name}`{' (spoken)' if spoken else ''}: \u201c{line}\u201d" for name, line, spoken in swaps.unanswered(film["record"], plan, seen["texts"], said) if name not in told]
    return [f"These lines are still ours, word for word: {'; '.join(lines)}. Read them to the person: the film says them in their name. Each one changes in `swap`."] if lines else []


def _left(film: dict, seen: dict, said: dict, takes: set[str]) -> list[dict]:
    plan = {k: v for k, v in out_of_run(seen["plan"], film["run"]).items() if k not in ("reuse_from", "board")}
    return swaps.left(film["record"], plan, _in_use(film["record"], plan, seen["texts"], takes), said, takes)


def still(film: dict, seen: dict, said: dict, takes: set[str], where: str = "swap") -> list[dict]:
    """A fault for everything of our invented example that a person's film still says or shows, with the place and the swap for it."""
    record, plan = film["record"], out_of_run(seen["plan"], film["run"])
    by_id = {s["id"]: s for s in record["swap"]}
    together: dict[tuple, list[dict]] = {}     # one question to the person is one fault, whatever it changes
    for one in _left(film, seen, said, takes):
        open_ = [name for name in one["swap"] if name not in said and by_id[name].get("instead_of") not in said] or one["swap"]
        together.setdefault(tuple(open_) or (len(together),), []).append(one)
    out = []
    for names, rows_ in together.items():
        says = [f"`{one['says']}` ({_A[one['is']]})" for one in rows_ if "says" in one]
        shows = [f"{one['shows']}: {one['what'].rstrip('.')}" for one in rows_ if "shows" in one]
        must = [f"`{one['must']}` would be untrue in another film: {one['what'].rstrip('.')}" for one in rows_ if "must" in one]
        rule = "; ".join([*([f"the film still says {', '.join(says)} of our invented example"] if says else []),
                          *([f"the film still shows {', '.join(shows)}"] if shows else []), *must])
        ask = " ".join(f"`{name}`: {by_id[name]['ask']}" for name in names if name in by_id)
        out.append(fault("example", "; ".join(dict.fromkeys(spot for one in rows_ for spot in one["at"][:4])), rule,
                         next(one.get("says") or one.get("shows") or one.get("must") for one in rows_),
                         (f"Give a value in `{where}` for {ask}" if ask else "Change it there by hand, or leave it out.") + _or_made({"record": record, "plan": plan}, [by_id[name] for name in names if name in by_id])
                         + (" When ours is true of the person's own product too, give it there again." if says or must else ""),
                         allowed=[name for name in names if name in by_id] or None))
    return out


def _or_made(film: dict, swaps_: list[dict]) -> str:
    can = [one for one in swaps_ if one.get("make", {}).get("is") in ("shot", "speaker")]
    if not can:
        return " Or `make_from` beside `swap`, one photo of the product, gives it too." if any("make" in one for one in swaps_) else ""
    whole = sum(film_shots.about(one, film) or 0.0 for one in can)
    return f" Or have it made{f' for about {jobs.dollars(whole)}' if whole else ''}: `make_from`, one photo of the product, beside `swap`, and here {{\"shows\": \"...\"}}. {can[0]['make']['ask']}"


def brought_back(ws: Workspace, run_id: str, plan: dict) -> bool:
    """Whether a Plan says something of our example that the saved Plan of a person's film does not. They may fill in their film
    step by step, and an agent goes on with it meanwhile: only the finished film waits until nothing of ours is in it (`held`)."""
    film = of(ws, run_id)

    def places(one: dict) -> set[tuple]:
        return {(row.get("says") or row.get("shows") or row.get("must"), at) for row in _left(film, looked_at(ws, film, one, run_id), film["given"], own_takes(ws, film, one)) for at in row["at"]}
    return film is None or film["itself"] or bool(places(plan) - places(files.plan(ws, run_id)))


def held(ws: Workspace, run_id: str | None, plan: dict) -> tuple[list[dict], list[dict]]:
    """What a Plan still says of a film's example: faults for a Run that was made from the film, and a warning for a Run
    that only takes something from it or stands on its Board."""
    if not isinstance(plan.get("items"), list) or not all(isinstance(item, dict) for item in plan["items"]):
        return [], []      # the check of the Plan says what is wrong with it
    film = of(ws, run_id) if run_id else None
    if film:
        return (changed_by_hand(ws, film, plan) if film["itself"] else
                still(film, looked_at(ws, film, plan, run_id), film["given"], own_takes(ws, film, plan))), []
    reuse = plan.get("reuse_from") if isinstance(plan.get("reuse_from"), dict) else {}
    source = reuse.get("run")
    if not source and re.fullmatch(files.BOARD_ID, str(plan.get("board"))) and (line := catalog.lineage_file(ws, plan["board"])).is_file():
        source = ((ws.read_json(line) or {}).get("film") or {}).get("run")
    film = of(ws, source) if source else None
    if not film:
        return [], []
    names = {**film, "record": {**film["record"], "example": [w for w in film["record"]["example"] if w["is"] in ("name", "address")], "swap": []}}
    found = still(names, {"plan": plan, "texts": {}}, film["given"], set())
    return [], [plans.warning("example_left", f"{one['rule'].capitalize()} ({one['field']}). It is not the person's brand.", film=film["mark"]["slug"]) for one in found]
