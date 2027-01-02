"""What a person changes in a Starter Film (`packs/films/<slug>/`): the places of its swap list, what is
written there instead, and the search for whatever still speaks of the film's invented brand.

Nothing here opens a file or knows a Workspace. A film is its record (`film.yaml`), its Plan and the text
of its files (`texts`: each scene and transcript by its path in the film). So the same code changes a
person's film, and lets the gate (`tools/validate.py`) and the command that makes a film's folder
(`tools/starter_film.py`) prove that nothing of the example is left behind.
"""
from __future__ import annotations

import copy
import functools
import html
import json
import re
import unicodedata
from collections.abc import Iterator

from core import files

WORDS = ("words", "lines", "number")             # what a person says
OWN = {"photo": "a photo", "clip": "a clip", "logo": "a logo", "sound": "a sound"}   # what a person gives as a file
TAKES = (*WORDS, "colour", *OWN)
COLOURS = ("accent", "ink", "paper")             # the colours of a Board that a film may hand over
KINDS = ("name", "address", "price", "claim", "person")
PLACES = ("plan", "scene", "board", "media", "item")
MADE = tuple(kind for kind in files.JOBS if kind != "panel")   # what a model makes: a change there is paid
FILE = "{file}"                                  # stands for the person's file in `set`
_THEIRS = "\u01c2"                               # stands for an answer of the person: a letter that no word of ours has
_HOLE = object()                                 # an entry of a list that goes, until all places are written

_STEP = re.compile(r"\.?([A-Za-z_][\w-]*)|\[([^\]\[]+)\]")
_BLOCK = re.compile(r"<(script|style)\b[^>]*>(.*?)</\1\s*>", re.S | re.I)
_TAG = re.compile(r"<[^<>]*>")
_ESCAPED = re.compile(r"\\u\{([0-9a-fA-F]{1,6})\}|\\u([0-9a-fA-F]{4})|\\x([0-9a-fA-F]{2})")
_MARK = re.compile(r"@\{(/?)~?([\w-]+)([~!]?)\}")      # a moment or a stretch of a spoken text that a picture or a sound waits for
_NAMES_A_FILE = re.compile(r"(?:^|\.)(?:scene|source|file|media|path|frame|end_frame|source_image|audio_source|reference_video|\w+_file)(?:\[\w+\])?$")   # a field of a Plan that nobody reads
_SIGNS = "$€£¥₹₽%"                                # signs that belong to a price or a claim, and so are read with it


class NoPlace(LookupError):
    """A place that is not there. The text says which one and why."""


# --- places in a Plan ----------------------------------------------------------------------------------

def steps(path: str) -> list[str | int]:
    """`edit.beats[open].words[0].text` as its steps. A step into a list is a number or the `id` of an entry."""
    out: list[str | int] = []
    at = 0
    while at < len(path):
        found = _STEP.match(path, at)
        if not found or (at == 0 and path.startswith(".")):
            raise NoPlace(f"`{path}` is no path: write names and dots, and `[id]` or `[0]` for an entry of a list")
        name, entry = found.groups()
        out.append(name if name is not None else int(entry) if entry.isdigit() else f"[{entry}]")
        at = found.end()
    if not out:
        raise NoPlace("a path names a field of the Plan")
    return out


def holder(plan: dict, path: str) -> tuple[dict | list, str | int]:
    """The object or list that holds a field, and the field's own key in it. The field may be missing in an object."""
    here: object = plan
    way = steps(path)
    for n, step in enumerate(way):
        key: str | int = step
        if isinstance(step, str) and step.startswith("["):
            ids = [entry.get("id") if isinstance(entry, dict) else None for entry in here] if isinstance(here, list) else []
            if step[1:-1] not in ids:
                raise NoPlace(f"`{path}`: no entry has the id `{step[1:-1]}`" + (f" (there are: {', '.join(str(i) for i in ids if i)})" if any(ids) else ""))
            key = ids.index(step[1:-1])
        elif isinstance(step, int):
            if not isinstance(here, list) or step >= len(here):
                raise NoPlace(f"`{path}`: there is no entry {step}")
        elif not isinstance(here, dict):
            raise NoPlace(f"`{path}`: `{step}` is no field there")
        if n == len(way) - 1:
            return here, key
        if isinstance(key, str) and key not in here:
            raise NoPlace(f"`{path}`: there is no `{key}`")
        here = here[key]
    raise NoPlace(f"`{path}` names no field")


def read(plan: dict, path: str) -> object:
    """What stands at a place."""
    here, key = holder(plan, path)
    if isinstance(here, dict) and key not in here:
        raise NoPlace(f"`{path}`: there is no `{key}`")
    return here[key]


def strings(value: object, path: str = "") -> Iterator[tuple[str, str]]:
    """Each text in a Plan with its path, and each list of words read as one line too: a name can be split over them."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield from strings(inner, f"{path}.{key}" if path else str(key))
    elif isinstance(value, list):
        said = [entry if isinstance(entry, str) else next((entry[k] for k in ("text", "word", "headline", "label")
                if isinstance(entry.get(k), str)), "") if isinstance(entry, dict) else "" for entry in value]
        if sum(map(bool, said)) > 1:
            yield path, " ".join(said)
        for n, entry in enumerate(value):
            name = entry.get("id") if isinstance(entry, dict) and isinstance(entry.get("id"), str) else n
            yield from strings(entry, f"{path}[{name}]")


# --- places in a scene ---------------------------------------------------------------------------------

def _spans(text: str, part: str) -> list[tuple[int, int]]:
    """Where a text stands in another one, as a whole: `3` is not found in `30`."""
    left = r"(?<!\w)" if re.match(r"\w", part) else ""
    right = r"(?!\w)" if re.search(r"\w$", part) else ""
    return [found.span() for found in re.finditer(left + re.escape(part) + right, text)]


def _forms(text: str) -> list[str]:
    """A text as a page may write it: as it is, or with its signs written for HTML."""
    return list(dict.fromkeys([text, html.escape(text, quote=False), html.escape(text)]))


def in_scene(scene: str, text: str, part: str | None = None) -> list[tuple[int, int]]:
    """Each stretch of a scene that a place means: the whole text, or the one part of it."""
    whole = sorted({span for form in _forms(text) for span in _spans(scene, form)})
    if part is None:
        return whole
    return sorted({(start + a, start + b) for start, end in whole for form in _forms(part)
                   for a, b in _spans(scene[start:end], form)})


_NAMED = re.compile(r"""<[a-zA-Z][\w-]*\b(?=[^<>]*?\bid\s*=\s*["']([\w-]+)["'])[^<>]*>([^<>]*)""")


def named(scene: str) -> dict[str, tuple[int, int, str]]:
    """The elements of a page that have an `id`: where each one starts, where its words end, and its words."""
    return {found[1]: (found.start(), found.end(), " ".join(html.unescape(found[2]).split())) for found in _NAMED.finditer(scene)}


def _written(value: str, scene: str, at: int) -> str:
    """A person's words as this place of a page takes them. They stay words: no tag, no code and no end of a text."""
    for block in _BLOCK.finditer(scene):
        if block.start(2) <= at < block.end(2):
            if block[1].lower() == "style":
                return "".join(c if c.isalnum() or c in "#%-_. " else f"\\{ord(c):x} " for c in value)
            return _in_script(value)
    return html.escape(" ".join(value.split("\n")), quote=True)


def marks(text: str) -> list[str]:
    """The marks of a spoken text, as they are written in it."""
    return [found[0] for found in _MARK.finditer(text)]


def unmarked(text: str) -> str:
    return _MARK.sub("", text)


def _marked(ours: str, value: str) -> str:
    """A new spoken line with the one mark that ours had: a moment comes at its start, and a stretch is all of it. A line that
    brings its marks stays as it is."""
    had = marks(ours)
    if not had or marks(value) or len({found[2] for found in _MARK.finditer(ours)}) > 1:
        return value
    closing = [one for one in had if one.startswith("@{/")]
    opening = "".join(one for one in had if one not in closing)
    return f"{opening}{' ' if opening.endswith('!}') else ''}{value}{''.join(closing)}"


def _in_script(value: str) -> str:
    safe = " _-.,:;!?()+*#%&@/=|~[]"
    return "".join(c if c.isalnum() or c in safe else "".join(f"\\u{int.from_bytes(pair, 'big'):04x}" for pair in _pairs(c)) for c in value)


def _pairs(char: str) -> list[bytes]:
    raw = char.encode("utf-16-be")
    return [raw[i:i + 2] for i in range(0, len(raw), 2)]


# --- writing a person's things in ----------------------------------------------------------------------

def swapped(record: dict, plan: dict, texts: dict[str, str], given: dict[str, object]) -> tuple[dict, dict[str, str], dict[str, str]]:
    """The Plan, the texts and the Board's colours of a film with a person's own things in their places.

    `given` holds what was given for each swap, checked: a text, a list of lines, a number, a `#rrggbb`
    colour, `False` for a place that is left out, or `{"name", "path"}` for a file: its name in the new
    film (`media/...`) and its path in the Account folder, by which an item of the Plan takes it. A photo may have a `focus`.
    A shot that a model makes has `items` in place of a path: the items of the Plan that make it, and its `name` is the last one's id.
    A line that is not there any more is a `NoPlace`, and never a swap that did nothing.
    """
    out, pages = copy.deepcopy(plan), dict(texts)
    whole: list[tuple[dict | list, str | int, object]] = []
    parts: dict[tuple[int, str | int], tuple[dict | list, list[tuple[int, int, str]]]] = {}
    gone: list[tuple[dict | list, str | int]] = []
    edits: dict[str, list[tuple[int, int, str]]] = {name: [] for name in texts}
    colours: dict[str, str] = {}
    own: list[tuple[dict, dict]] = []
    for swap in record["swap"]:
        if swap["id"] not in given:
            continue
        value = given[swap["id"]]
        for spot in swap["at"]:
            if "plan" in spot:
                here, key = holder(out, spot["plan"])
                if value is False:
                    gone.append((here, key))
                elif "part" in spot:
                    if not (found := _spans(str(here[key]), spot["part"])):
                        raise NoPlace(f"`{spot['plan']}` does not hold `{spot['part']}` any more")
                    parts.setdefault((id(here), key), (here, []))[1].extend((a, b, _marked(spot["part"], str(value))) for a, b in found)
                else:
                    whole.append((here, key, value))
            elif "scene" in spot:
                page = texts.get(spot["scene"], "")
                if not (found := in_scene(page, spot["text"], spot.get("part"))):
                    raise NoPlace(f"{spot['scene']} does not hold `{spot.get('part') or spot['text']}` any more")
                edits[spot["scene"]] += [(a, b, _written(unmarked(str(value)), page, a)) for a, b in found]
            elif value is False:
                gone += [found for path, text in strings(out) if text == spot["media"] and (found := holder(out, path))]
            elif "board" in spot:
                colours[spot["board"]] = str(value)
            else:
                own.append((spot, value))
    for (_, key), (here, wanted) in parts.items():     # all at once: one answer is never searched for the next one's place
        here[key] = _edited(str(here[key]), wanted)
    for here, key, value in whole:    # a new line stands above a new word in the old one
        was = here.get(key) if isinstance(here, dict) else here[key]
        here[key] = _lines(was, value) if isinstance(value, list) else _marked(was, value) if isinstance(was, str) and isinstance(value, str) else value
    for here, key in gone:
        if isinstance(here, dict):
            here.pop(key, None)
        else:
            here[key] = _HOLE
    for spot, file in own:
        if "media" in spot:
            if "items" in file:
                _made(out, spot["media"], file)
            _take_over(out, spot["media"], file)
            for name, page in texts.items():
                edits[name] += [(a, b, file["name"] + _looks_at(file, page, a, b)) for a, b in _spans(page, spot["media"])]
        else:
            _instead(out, spot, file)
    _without_holes(out)
    for name, wanted in edits.items():
        pages[name] = _edited(texts[name], wanted)
    return out, pages, colours


def _looks_at(file: dict, page: str, a: int, b: int) -> str:
    """Where the product is in a person's photo, as CSS variables on its `<img>`: they follow the address in its `src`."""
    if not file.get("focus") or page[b:b + 1] not in ("'", '"') or not re.search(r"<img\b[^<>]*\bsrc\s*=\s*['\"]$", page[:a]):
        return ""
    view = file.get("view") or {"position": file["focus"], "at": file["focus"]}
    (x, y), (left, top) = ([f"{round(n * 100, 1):g}%" for n in view[key]] for key in ("position", "at"))
    return f"{page[b]} style={page[b]}--focus-x:{x};--focus-y:{y};--at-x:{left};--at-y:{top}"


def _lines(was: object, lines: list[str]) -> list:
    """New lines in the shape of the old ones: plain texts, or entries with their text and what else they carry."""
    old = was if isinstance(was, list) else []
    if not old or not isinstance(old[0], dict):
        return list(lines)
    key = next((k for k in ("text", "word", "headline", "label") if k in old[0]), "text")
    more = {k: v for k, v in old[-1].items() if k not in ("at", "id")}
    return [{**(old[n] if n < len(old) else more), key: line} for n, line in enumerate(lines)]


def _edited(page: str, wanted: list[tuple[int, int, str]]) -> str:
    """A page with every stretch written anew. A stretch inside a larger one goes with the larger one."""
    kept: list[tuple[int, int, str]] = []
    for start, end, value in sorted(set(wanted), key=lambda e: (e[0], -e[1])):
        if not kept or start >= kept[-1][1]:
            kept.append((start, end, value))
    for start, end, value in reversed(kept):
        page = page[:start] + value + page[end:]
    return page


def _made(plan: dict, name: str, shot: dict) -> None:
    """The items that make a shot, before the others. When somebody speaks in it (`heard`), the words are read from that voice, and
    the voice is played by itself. `set` gives the fields of the Plan that change with it."""
    edit = plan.setdefault("edit", {})
    if shot.get("heard"):
        for item in plan["items"]:
            if item.get("source") == name:
                item.pop("source")
                item.pop("says", None)
                item["ref"] = shot["heard"]
        if (edit.get("presenter") or {}).get("source") == name:
            edit["presenter"] = {**{k: v for k, v in edit["presenter"].items() if k != "source"}, "item": shot["name"]}
        for row in edit.get("visuals") or ():
            if row.get("source") == name:
                row["audio_mute"] = True
    plan["items"] = [*copy.deepcopy(shot["items"]), *plan["items"]]
    for path, value in (shot.get("set") or {}).items():
        here, key = holder(plan, path)
        here[key] = copy.deepcopy(value)


def _take_over(plan: dict, name: str, file: dict) -> None:
    """The person's file wherever the Plan names this one. An item reads it from the Account folder, the edit from the Run."""
    def through(value: object, inside: str) -> object:
        if isinstance(value, dict):
            return {k: through(v, inside) for k, v in value.items()}
        if isinstance(value, list):
            return [through(v, inside) for v in value]
        return file.get(inside, file["name"]) if value == name else value
    for key in list(plan):
        plan[key] = through(plan[key], "path" if key == "items" else "name")


def _instead(plan: dict, spot: dict, file: dict) -> None:
    """The person's file in place of what an item makes. The item goes, and what stood on it takes the file."""
    name = spot["item"]
    item = next((i for i in plan["items"] if i.get("id") == name), {})
    drop = {name, *spot.get("drop", ())}
    plan["items"] = [i for i in plan["items"] if i.get("id") not in drop]
    for other in plan["items"]:
        if other.get("ref") in drop:       # a transcript of the old sound becomes one of the person's file
            other.pop("ref")
            other.pop("says", None)
            other["source"] = file["path"]
        for field in ("frame", "end_frame", "source_image"):
            if other.get(field) == name:
                other[field] = file["path"]
    edit = plan.setdefault("edit", {})
    for kind in ("visuals", "trims"):
        for row in edit.get(kind) or ():
            if isinstance(row, dict) and (row.get("source") == name or ("source" not in row and name in (row.get("item"), row.get("id")))):
                row.pop("item", None)
                row["source"] = file["name"]
    for beat in edit.get("beats") or ():
        if isinstance(beat, dict) and name in (beat.get("media") or ()):
            beat["media"] = [file["name"] if one == name else one for one in beat["media"]]
    if item.get("job") == "presenter":
        edit["presenter"] = {**{k: v for k, v in (edit.get("presenter") or {}).items() if k != "item"}, "source": file["name"]}
    if item.get("job") in ("voice", "music"):
        edit["audio"] = {**(edit.get("audio") or {}), f"{item['job']}_file": file["name"]}
    for path, value in (spot.get("set") or {}).items():
        here, key = holder(plan, path)
        here[key] = _filled(value, file)


def dangling(old: dict, new: dict) -> list[str]:
    """Each place of a changed Plan that still names an item which is no longer made."""
    gone = {i["id"] for i in old["items"]} - {i["id"] for i in new["items"]}
    kept = {**new, "edit": {**(new.get("edit") or {}), "visuals": [{k: v for k, v in row.items() if k != "id" or "source" not in row}
                                                                  for row in (new.get("edit") or {}).get("visuals") or () if isinstance(row, dict)]}}
    return [path for path, text in strings(kept) if text in gone and re.search(r"(?:^|\.|\])(?:id|ref|refs|item|source|frame|end_frame|source_image|audio_ref|reference_video|media)(?:\[\w+\])?$", path)
            and not (path.startswith("edit.beats") and path.endswith(".id"))]


def _filled(value: object, file: dict) -> object:
    if isinstance(value, dict):
        return {k: _filled(v, file) for k, v in value.items()}
    if isinstance(value, list):
        return [_filled(v, file) for v in value]
    return file["name"] if value == FILE else value


def _without_holes(value: object) -> None:
    if isinstance(value, dict):
        for inner in value.values():
            _without_holes(inner)
    elif isinstance(value, list):
        value[:] = [entry for entry in value if entry is not _HOLE]
        for inner in value:
            _without_holes(inner)


# --- what a swap touches -------------------------------------------------------------------------------

def paid(plan: dict, swap: dict) -> bool:
    """Whether a model makes something again when this changes: one of its places lies in an item that is paid for."""
    items = [i for i in plan.get("items") or () if isinstance(i, dict) and i.get("job") in MADE]
    names = {i.get("id") for i in items}
    for spot in swap["at"]:
        if "plan" in spot:
            way = steps(spot["plan"])
            if way[0] == "items" and len(way) > 1:
                entry = plan["items"][way[1]].get("id") if isinstance(way[1], int) else way[1][1:-1]
                if entry in names:
                    return True
        elif "media" in spot and any(text == spot["media"] for item in items for _, text in strings(item)):
            return True
        elif "item" in spot:
            gone = {spot["item"], *spot.get("drop", ())}
            if any(text in gone for i in items if i.get("id") not in gone for _, text in strings({k: v for k, v in i.items() if k != "id"})):
                return True
            if any(steps(path)[0] == "items" for path in spot.get("set") or {}):
                return True
    return False


def now(plan: dict, swap: dict) -> object:
    """What the film says or shows there now: what a person sees beside the question."""
    spot = swap["at"][0]
    if "part" in spot:
        return spot["part"]
    if "plan" in spot:
        try:
            found = read(plan, spot["plan"])
        except NoPlace:
            return None
        return [e if isinstance(e, str) else next((e[k] for k in ("text", "word", "headline", "label") if k in e), "") for e in found] \
            if isinstance(found, list) else found
    return spot.get("text") or spot.get("media") or spot.get("item") or spot.get("board")


# --- what still speaks of the example ------------------------------------------------------------------

@functools.lru_cache(maxsize=512)
def _letters(text: str) -> tuple[str, list[int]]:
    """A text as its letters, digits and money signs alone, each with where it stood."""
    kept, at = [], []
    for n, char in enumerate(text):
        for one in unicodedata.normalize("NFKD", char).casefold():
            if one.isalnum() or one in _SIGNS:
                kept.append(one)
                at.append(n)
    return "".join(kept), at


def said_in(text: str, says: str, endings: int = 0) -> int | None:
    """Where a text says something, however it is written: in capitals, over two lines, letter by letter, with other
    signs between the words. None when it does not, or only as a piece of a longer word. `endings` is how many more
    letters its last word may have, for a language that declines a name (`Tern`, `Ternom`)."""
    want, _ = _letters(says)
    have, at = _letters(text)
    start = have.find(want) if want else -1
    while start >= 0:
        first, last = at[start], at[start + len(want) - 1]
        before = text[first - 1:first] if first else ""
        more = len(re.match(r"\w*", text[last + 1:last + 32])[0])
        if not (want[0].isalnum() and before.isalnum()) and not (want[-1].isalnum() and more > endings):
            return first
        start = have.find(want, start + 1)
    return None


def lines_shown(page: str) -> list[str]:
    """Each line of text that stands on a page."""
    return [" ".join(html.unescape(line).split()) for line in re.findall(r">([^<>]*\w[^<>]*)<", _BLOCK.sub("><", page))]


def shown_words(name: str, text: str) -> str:
    """The words that a file of a film can put on the screen: the text of a page, and the texts that its script holds."""
    if name.endswith(".json"):
        return next(_readings(name, text))[1]
    scripts = " ".join(block[2] for block in _BLOCK.finditer(text) if block[1].lower() == "script")
    held = " ".join(found[2] for found in re.finditer(r"""(["'`])((?:\\.|(?!\1).)*)\1""", scripts, re.S))
    titles = " ".join(re.findall(r"""\b(?:alt|title|aria-label)\s*=\s*["']([^"']*)["']""", text))
    return html.unescape(" ".join([_TAG.sub(" ", _BLOCK.sub(" ", text)), titles, held]))


def _readings(name: str, text: str) -> Iterator[tuple[str, str]]:
    """A file's text in every way that it can hold a word: as written, as its attributes and scripts mean it, and as a page
    shows it, where a tag may stand inside a word or between two."""
    if name.endswith(".json"):
        try:
            yield "", "\n".join(line for _, line in strings(json.loads(text)))
            return
        except ValueError:
            pass
    yield "", text
    if name.endswith((".html", ".svg")):
        yield "as written", (meant := html.unescape(_ESCAPED.sub(lambda m: chr(int(next(filter(None, m.groups())), 16)), text)))
        yield "as shown", _TAG.sub("", meant)
        yield "as shown", _TAG.sub(" ", meant)


def _ways(word: dict) -> list[str]:
    """The ways in which one of our words is written: a brand with `&` or `and`, which is also its handle and its domain."""
    says = word["says"]
    ways = [says]
    if word["is"] == "name":
        ways += [says.replace("&", " and "), re.sub(r"\band\b", "&", says)]
    if word["is"] == "address" and says.lower().endswith(".example"):
        ways.append(says[:-len(".example")])     # our invented address with any other ending
    return list(dict.fromkeys(ways))


def speaks(text: str, word: dict, endings: int = 0) -> int | None:
    """Where a text says one of our words, in any way it is written."""
    return next((at for says in _ways(word) if (at := said_in(text, says, endings)) is not None), None)


def _said(given: dict[str, object], words: list[dict]) -> list[str]:
    """Each answer of the person that holds one of our words, as a page or a Plan may write it. It is theirs where it stands
    whole, and nowhere else: `$38 off today` says nothing about the price beside the product."""
    out: list[str] = []
    for value in given.values():
        value = value.get("shows") if isinstance(value, dict) else value     # what they say is seen in a shot that is made
        for one in value if isinstance(value, list) else [value]:
            if isinstance(one, str) and any(speaks(one, word) is not None for word in words):
                one = unmarked(one)
                out += [one, html.escape(one), html.escape(one, quote=False), _in_script(one)]
    return sorted(set(out), key=len, reverse=True)


def left(record: dict, plan: dict, texts: dict[str, str], given: dict[str, object] | None = None,
         takes: set[str] = frozenset()) -> list[dict]:
    """What a film still says or shows of the example, each with its places and the swaps that change it.

    `takes` names the items whose take is still the film's own one. What the person said themselves is not counted.
    """
    theirs = _said(given or {}, record["example"])

    def ours(text: str) -> str:
        for one in theirs:
            text = text.replace(one, f" {_THEIRS} ")
        return text
    found: list[dict] = []
    named = [text for _, text in strings(plan)]
    lines = [(path, ours(unmarked(text))) for path, text in strings(plan) if not _NAMES_A_FILE.search(path)]     # `media/bed-oven.mp3` says nothing to anybody
    readings = {name: [(how, ours(reading)) for how, reading in _readings(name, text)] for name, text in texts.items()}
    for word in record["example"]:
        endings = 3 if word["is"] in ("name", "person") and not str(record["language"]).lower().startswith("en") else 0
        at = [f"plan: {path}" for path, text in lines if speaks(text, word, endings) is not None]
        for name, read_as in readings.items():
            for how, reading in read_as:
                where = speaks(reading, word, endings)
                if where is not None:
                    at.append(f"{name}, line {reading.count(chr(10), 0, where) + 1}" if not how else f"{name}, {how}")
                    break
        if at:
            found.append({"says": word["says"], "is": word["is"], "at": list(dict.fromkeys(at)), "swap": _by(record, word["says"])})
    for media in record["media"]:
        if media.get("shows_example") and (media["file"] in named or any(media["file"] in text for text in texts.values()) or media.get("item") in takes):
            found.append({"shows": media["file"], "what": media["what"], "at": [media["file"]],
                          "swap": [s["id"] for s in record["swap"] if any(media["file"] == p.get("media") or (media.get("item") and (
                              media["item"] == p.get("item") or media["item"] in p.get("drop", ()) or f"[{media['item']}]" in p.get("plan", "")))
                              for p in s["at"])]})
    for swap in record["swap"]:
        if swap.get("must") and swap["id"] not in (given or {}):
            found.append({"must": swap["id"], "what": swap["what"], "at": [_told(spot) for spot in swap["at"]], "swap": [swap["id"]]})
    return found


def _told(spot: dict) -> str:
    kind = next(k for k in PLACES if k in spot)
    return f"{kind}: {spot[kind]}"


def _by(record: dict, says: str) -> list[str]:
    """The swaps whose own places hold this word, as the record tells them."""
    return [swap["id"] for swap in record["swap"] if says in (swap.get("says") or ())]


def with_says(record: dict, plan: dict, texts: dict[str, str]) -> dict:
    """The record with, for each swap, the words of the example that stand at its places."""
    out = copy.deepcopy(record)
    for swap in out["swap"]:
        lines: list[str] = []
        for spot in swap["at"]:
            try:
                if "plan" in spot:
                    here = [spot["part"]] if "part" in spot else [text for _, text in strings(read(plan, spot["plan"]))]
                    swap.setdefault("ours", here[0] if here else "")
                    lines += here
                elif "scene" in spot:
                    lines.append(spot.get("part") or spot["text"])
                elif "media" in spot:     # words drawn in a file, such as the name in a logo
                    lines += [texts[spot["media"]]] if spot["media"] in texts else []
                elif "item" in spot:     # their own file stands in for all that the item says
                    lines += [text for name in (spot["item"], *spot.get("drop", ())) for _, text in strings(read(plan, f"items[{name}]"))]
            except NoPlace:
                continue
        swap["says"] = [word["says"] for word in record["example"] if any(speaks(line, word) is not None for line in lines)]
    return out


def unanswered(record: dict, plan: dict, texts: dict[str, str], given: dict[str, object]) -> list[tuple[str, str, bool]]:
    """Each line of ours that nobody answered and that the film still has, word for word: its swap, the line, and whether it
    is spoken. It holds no word of the example, so it may stay, but the person has to know that it is ours."""
    out = []
    for swap in record["swap"]:
        if swap["takes"] not in ("words", "lines") or swap["id"] in given or any(swap["id"] == s.get("instead_of") and s["id"] in given for s in record["swap"]):
            continue
        for spot in swap["at"]:
            line = spot.get("part") or spot.get("text") or swap.get("ours")
            try:
                stands = [text for _, text in strings(read(plan, spot["plan"]))] if "plan" in spot else [texts.get(spot["scene"], "")]
            except NoPlace:
                continue
            if line and any(one == line or in_scene(one, line) for one in stands):
                out.append((swap["id"], line, "plan" in spot and spot["plan"].startswith(("items[", "edit.script"))))
                break
    return out


def invented(swap: dict, n: int) -> object:
    """A value that nobody would write, for a check of the places themselves."""
    word = "Q" + "".join(chr(ord("a") + (n * 7 + k * 5) % 26) for k in range(6))
    if swap["takes"] == "lines":
        return [word]
    if swap["takes"] == "number":
        return swap.get("most", 97)
    if swap["takes"] == "colour":
        return "#1b2a3c"
    if swap["takes"] in OWN:
        ending = {"photo": "jpg", "clip": "mp4", "logo": "png", "sound": "wav"}[swap["takes"]]
        return {"name": f"media/{swap['id']}-own.{ending}", "path": f"inbox/{swap['id']}-own.{ending}"}
    return word[:int(swap.get("most", 99))]
