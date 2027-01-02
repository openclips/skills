"""What a person changes themselves on the page of the preview (`core/preview.py`): a short form beside the player.

A Starter Film, and a film that was made from one, shows the free things of its swap list, with their questions. The
answers go through the same code as an agent's (`films.given`, `swaps.swapped`, `plans.check`). Any other film shows the
words that stand on the screen and its accent. Every film shows how long each scene lasts (`core/lengths.py`) and how loud
its music is. What a model would make again has a price, so it is no field: it stands apart, and never keeps a person from
the rest. Nothing here can start a paid job, and a change after which something has to be paid is refused.

A change is a list of places, each with what stood there (`was`) and what stands there `now`: a field of the Plan, a
stretch of a scene, a colour of the Board, an answer in the record of the Run. A place is only written when it still
holds what the person saw. So a change never takes away what an agent wrote meanwhile, and going back is the same list
the other way round.

`edit/preview-changes.json` holds the last changes, and an agent reads in it what the person did (`told`). A Plan that
an agent saves with the words from before is refused once (`guard`), because nothing of the person's goes in silence.
The film that we brought in stays as it came: whoever fills in its form gets a Run of their own (`become`). They need not
fill in all of it. What still speaks of our example is counted (`left`), and the finished film is refused as long as
something does (`films.held`). A finished film that was made before a change is out of date until it is made again.

The page can also have the finished film made (`core/preview.py`), and `finish` says whether this one can be: only when
nothing in it is to be paid, and nothing is left of our example."""
from __future__ import annotations

import base64
import copy
import difflib
import hashlib
import html
import math
import re
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from adapters import pictures
from core import accounts, catalog, colour_words, data, draw, files, films, lengths, media, plans, runs, swaps, timeline, variants, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

VERSION = 1
MOST_STEPS = 200       # how often a person can go back
MOST_FIELDS = 40       # of a film without a swap list
MOST_TEXT = 200        # characters of one text in such a film: nobody measured what fits there
MOST_PIXELS = 120_000_000
MOST_PATCHES = 8       # calm colours to press for one field, beside those of the brand
FILLED = ("words", "lines", "number", "colour", "photo", "logo")   # what a page can ask for. A clip or a sound goes to the agent
LOUDER = {"quieter": -4.0, "as now": 0.0, "louder": 4.0}
LOUDEST = 12.0         # how far the music can go from where the agent left it, up or down
WHOLE_FILM_S = 3600.0
OF_THE_PAGE = "the person set this on the preview page"
_TEXTS = ("kicker", "headline", "body", "label", "value", "cta", "url")
_ENTRY = ("label", "title", "headline", "text", "word")
_NONE = object()       # nothing stands there
_LONGER = "edit.longer."    # the length of a scene is a field of the Plan by the id of its beat, which may have dots
_UPLOADED = re.compile(r"inbox/from-the-preview-[0-9a-f]{16}\.(?:jpg|png|webp|heic|svg)")


# --- the book of changes ---------------------------------------------------------------------------

def changes_file(ws: Workspace, run_id: str) -> Path:
    return files.edit_folder(ws, run_id) / "preview-changes.json"


def _book(ws: Workspace, run_id: str) -> dict:
    """`steps`, each with its `fields` and `places`, the last one last. `doing` is the one that is being written now.
    `log` holds every place of the Plan that was written here, with the steps back too. `cut_off` names the fields of a
    change that did not come to its end. `began` says that the person got this Run on the page of our film, `became` names
    the Run that they got from this one, and `told` the Plan that was refused last (`guard`)."""
    path = changes_file(ws, run_id)
    try:
        book = ws.read_json(path) if path.is_file() else {}
    except (OSError, ValueError, RecursionError):
        book = {}
    if not isinstance(book, dict) or book.get("version") != VERSION:
        book = {}
    steps = [one for one in book["steps"] if _is_step(one)] if isinstance(book.get("steps"), list) else []
    log = [one for one in book["log"] if _is_step({"fields": [], "places": [one]}) and "plan" in one] if isinstance(book.get("log"), list) else []
    return {"version": VERSION, "steps": steps, "log": log, **{key: book[key] for key in ("doing", "cut_off", "began", "became", "told") if book.get(key)}}


def _is_step(step: object) -> bool:
    return (isinstance(step, dict) and isinstance(step.get("fields"), list) and isinstance(step.get("places"), list)
            and all(isinstance(one, dict) and len({"plan", "scene", "board", "given"} & set(one)) == 1 and "of" in one for one in step["places"])
            and all(re.fullmatch(r"[\w][\w ./-]*\.html", str(one["scene"])) and ".." not in one["scene"] for one in step["places"] if "scene" in one))


def _keep(ws: Workspace, run_id: str, book: dict) -> None:
    ws.write_json(changes_file(ws, run_id), {**book, "steps": book["steps"][-MOST_STEPS:], "log": book["log"][-10 * MOST_STEPS:]})


# --- a film while it is being changed ----------------------------------------------------------------

class _Film:
    """The Plan, the scenes, the colours and the answers of a Run as they are, and as they become."""

    def __init__(self, ws: Workspace, run_id: str):
        self.ws, self.run_id = ws, run_id
        self.run, self.plan = files.run(ws, run_id), files.plan(ws, run_id)
        self.film = films.of(ws, run_id)
        self.given = dict(self.film["given"]) if self.film else {}
        self.look = ws.read_json(path) if (path := files.look_file(ws, str(self.plan.get("board")))).is_file() else {}
        self.colours: dict[str, object] = {}
        self._was: dict[str, str] = {}
        self._now: dict[str, str] = {}
        self._others: set[str] | None = None

    def text(self, name: str) -> str:
        """A scene, by its path in the Account folder."""
        if name not in self._now:
            path = self.ws.path(name)
            self._was[name] = self._now[name] = path.read_text(encoding="utf-8") if path.is_file() else ""
        return self._now[name]

    def turn(self, bit: dict, *, over: bool = False) -> bool:
        """Write one place. False when something else stands there than the person saw: then nothing is written.
        `over` is for a field that shows what stands there now: it is written over whatever it is."""
        was, now = bit.get("was", _NONE), bit.get("now", _NONE)
        if "plan" in bit:
            here = _get(self.plan, bit["plan"])
            if here != was and not (over and isinstance(here, str) and here):
                return False
            if here is not _NONE:
                bit["was"] = here
            return _put(self.plan, bit["plan"], now)
        if "scene" in bit:
            text = self.text(bit["scene"])
            if not was or text.count(was) != 1:
                return False
            self._now[bit["scene"]] = text.replace(was, now)
        elif "board" in bit:
            if bit["board"] != "colours" and str(self.look.get(bit["board"])).lower() != was:
                return False
            self.look[bit["board"]] = self.colours[bit["board"]] = now
        elif now is _NONE:
            self.given.pop(bit["given"], None)
        else:
            self.given[bit["given"]] = now
        return True

    def elsewhere(self) -> set[str]:
        """The scenes that another film of the Account shows too: a new word there would stand in both."""
        if self._others is None:
            self._others = set()
            for other in files.run_ids(self.ws):
                try:
                    beats = (files.plan(self.ws, other).get("edit") or {}).get("beats") if other != self.run_id else ()
                except (Refused, OSError, ValueError, AttributeError):
                    continue
                self._others |= {name for beat in beats or () if isinstance(beat, dict) and (name := _scene_file(self.ws, other, beat))}
        return self._others

    def scenes(self) -> dict[str, str]:
        return {name: text for name, text in self._now.items() if text != self._was[name]}


def _get(plan: dict, path: str) -> object:
    if path.startswith(_LONGER):
        return ((plan.get("edit") or {}).get("longer") or {}).get(path[len(_LONGER):], _NONE)
    try:
        return swaps.read(plan, path)
    except swaps.NoPlace:
        return _NONE


def _put(plan: dict, path: str, value: object) -> bool:
    if path.startswith(_LONGER):
        longer = {**(plan["edit"].get("longer") or {}), path[len(_LONGER):]: value}
        plan["edit"]["longer"] = {name: by for name, by in longer.items() if by is not _NONE}
        if not plan["edit"]["longer"]:
            del plan["edit"]["longer"]
        return True
    try:
        here, key = swaps.holder(plan, path)
    except swaps.NoPlace:
        return False
    if value is _NONE:
        if not isinstance(here, dict):
            return False
        here.pop(key, None)
    else:
        here[key] = copy.deepcopy(value)
    return True


def _bit(of: str, kind: str, name: str, was: object, now: object) -> dict:
    return {"of": of, kind: name, **({} if was is _NONE else {"was": was}), **({} if now is _NONE else {"now": now})}


def _back(bit: dict) -> dict:
    return _bit(bit["of"], *next((k, bit[k]) for k in ("plan", "scene", "board", "given") if k in bit), bit.get("now", _NONE), bit.get("was", _NONE))


def _differ(old: object, new: object, path: str = "") -> Iterator[tuple[str, object, object]]:
    """Each field of a Plan that two of them hold differently, by its path. A list of another length is one field."""
    if isinstance(old, dict) and isinstance(new, dict) and all(re.fullmatch(r"[A-Za-z_][\w-]*", str(k)) for k in {**old, **new}):
        for key in {**old, **new}:
            yield from _differ(old.get(key, _NONE), new.get(key, _NONE), f"{path}.{key}" if path else key)
    elif isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        for n, (a, b) in enumerate(zip(old, new)):
            yield from _differ(a, b, f"{path}[{_name(old, n)}]")
    elif old is not new and old != new:
        yield path, old, new


def _name(entries: list, n: int) -> str | int:
    """How a path names an entry of a list: by its id, which stays when another entry comes before it, or by its number."""
    ids = [entry.get("id") if isinstance(entry, dict) else None for entry in entries]
    fine = isinstance(ids[n], str) and re.fullmatch(r"[^\]\[]+", ids[n]) and not ids[n].isdigit() and ids.count(ids[n]) == 1
    return ids[n] if fine else n


def _hunks(old: str, new: str) -> list[tuple[str, str]]:
    """What another text of a scene changes, as whole lines, each with as many lines around it as make it the only one."""
    a, b = old.splitlines(keepends=True), new.splitlines(keepends=True)
    found = [[i, j, m, n] for tag, i, j, m, n in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if tag != "equal"]
    while True:
        for one in found:
            while (one[0] or one[1] < len(a)) and not (one[0] < one[1] and one[2] < one[3] and old.count("".join(a[one[0]:one[1]])) == 1 == new.count("".join(b[one[2]:one[3]]))):
                up, down = min(1, one[0]), min(1, len(a) - one[1])
                one[:] = [one[0] - up, one[1] + down, one[2] - up, one[3] + down]
        whole: list[list[int]] = []
        for one in found:
            if whole and one[0] < whole[-1][1]:
                whole[-1] = [whole[-1][0], max(whole[-1][1], one[1]), whole[-1][2], max(whole[-1][3], one[3])]
            else:
                whole.append(one)
        if len(whole) == len(found):
            return [("".join(a[i:j]), "".join(b[m:n])) for i, j, m, n in whole]
        found = whole


# --- the form ----------------------------------------------------------------------------------------

def form(ws: Workspace, run_id: str, seen: dict) -> dict:
    """What the page shows beside the player: `fields`, `asks` (what only the agent changes), how many steps a person
    can go `back`, whether this film is still `ours`, and whether it `became` another one. `left` counts the things that
    still speak of our example, and `agent` says why only the agent can make the finished film, when that is so. `seen` tells
    of the film as it was made last: `said` (its words), its `scenes`, its `mix`, and how many shots are `dark`."""
    book, now = _book(ws, run_id), _Film(ws, run_id)
    if became(ws, run_id):
        return {"fields": [], "asks": [], "back": 0, "ours": True, "became": True, "left": 0, "agent": ""}
    rows, asks = _rows(now, seen)
    public = [{key: value for key, value in one.items() if not key.startswith("_")} for one in rows]
    return {"fields": public, "asks": asks, "back": len(book["steps"]), "ours": bool(now.film and now.film["itself"]), "became": False,
            "left": sum(bool(one.get("ours")) for one in (*rows, *asks)), "began": bool(book.get("began")) and len(book["steps"]) < 2, "agent": _only_with_the_agent(now, asks, seen)}


def _only_with_the_agent(now: _Film, asks: list[dict], seen: dict) -> str:
    """Why the page cannot have the finished film made, and what the agent does then: one sentence for the person, or nothing."""
    if (ours := [one for one in asks if one.get("ours")]):
        what = "; ".join(one["what"].rstrip(".") for one in ours)
        return (f"{what}: {'this is' if len(ours) == 1 else 'these are'} still from our example, so your agent changes {'it' if len(ours) == 1 else 'them'} with you"
                f"{', tells you the price first,' if any(one['price'] for one in ours) else ''} and then makes your film.")
    checked = plans.check(now.ws, now.plan, run_id=now.run_id)
    if checked["errors"]:
        return "Your agent has to repair the plan of this film first, and then it makes your film."
    if _price(now, checked) > (0.0, 0):
        return "Something in this film still has to be made and has a price, so your agent tells you the price first, has it made after your yes, and then makes your film."
    if seen.get("dark"):
        return "A shot of this film has no clip yet, so your agent sees to that first and then makes your film."
    return ""


def finish(ws: Workspace, run_id: str, seen: dict) -> None:
    """Let a film pass whose finished file can be made for nothing. Otherwise a `NotSo` says what it waits for."""
    told = form(ws, run_id, seen)
    if told["became"]:
        raise NotSo({}, "You made your own film from this one already. Open this page again, and it leads you there.")
    if told["agent"]:
        raise NotSo({}, told["agent"])
    left = {one["id"]: "This is still our example." for one in told["fields"] if one.get("ours")}
    if left or told["ours"]:
        raise NotSo(left, f"{len(left)} thing{' has' if len(left) == 1 else 's have'} to become yours first. The rest you may keep." if left else
                    "This is our example. Change something in it first, and it becomes your film.")
    if (held := films.held(ws, run_id, files.plan(ws, run_id))[0]):     # it stands where no field reaches
        raise NotSo({}, f"{_clean(held[0]['rule'])} Your agent has to change that first.")


def _rows(now: _Film, seen: dict) -> tuple[list[dict], list[dict]]:
    """Everything that a person can change in a film, and what only an agent can. A row says `in` which beats it is seen."""
    rows, asks = _of_film(now) if now.film else _of_any(now, seen)
    if (seen.get("mix") or {}).get("beside"):   # alone it is always made as loud as a film has to be
        rows.append({"id": "loudness", "ask": "How loud is the music?", "takes": "louder", "now": "as now", "_spot": ("loudness",)})
    return [*rows, *({"id": f"longer:{one['id']}", "ask": f"How long is scene {n}?", "takes": "longer", "in": [one["id"], *one["beats"][1:]], "at": one["start"], "seconds": round(one["end"] - one["start"], 2),
                      **({"host": one["beats"][0], "rests": one["rests"]} if "rests" in one else {}), "now": one["longer"], "least": one["least"], "most": max(one["longer"], lengths.MOST_S), "_spot": ("longer", one["id"])} for n, one in enumerate(seen.get("scenes") or (), 1))], asks


def _still(now: _Film) -> set[str]:
    """The swaps whose places still say or show something of our invented example."""
    seen = films.looked_at(now.ws, now.film, now.plan, now.run_id)
    return {name for one in films.still(now.film, seen, now.given, films.own_takes(now.ws, now.film, now.plan)) for name in one.get("allowed") or ()}


def _on_screens(beat: dict, names: set[str]) -> tuple[list[str], list[list]]:
    """The screens of a beat that never cuts on which one of these elements is seen, and where a scene draws it itself: the screen and its box."""
    here = [(screen["id"], screen["shows"]) for screen in timeline._screens(beat["screens"], "edit.beats[].screens", math.inf)]
    return [one for one, shows in here if names & set(shows)], [[one, *shows[name]] for one, shows in here for name in names & set(shows) if shows[name]]


def _seen_in(plan: dict, texts: dict[str, str], swap: dict) -> dict:
    """Where a person sees what a swap changes: `in` which beats or screens, and the `places` of what a scene draws itself. In none for
    what is in the whole film, such as a colour."""
    beats = [beat for beat in (plan.get("edit") or {}).get("beats") or () if isinstance(beat, dict)]
    out: list[str] = []
    places: list[list] = []
    for spot in swap["at"]:
        path = str(spot.get("plan") or "")
        if path.startswith("edit.end_card"):
            out.append(lengths.CARD)
        elif path.startswith("edit.beats["):
            name = str(swaps.steps(path)[2])
            out += [beats[int(name)].get("id")] if name.isdigit() and int(name) < len(beats) else [name[1:-1]]
        elif "scene" in spot or "media" in spot:
            for beat in beats:
                if not ("scene" in spot and spot["scene"] in (beat.get("scene"), beat.get("html")) or spot.get("media") in (beat.get("media") or ())):
                    continue
                if not beat.get("screens"):
                    out.append(beat.get("id"))
                    continue
                page = texts.get(beat.get("scene") or beat.get("html"), "")
                marks = [a for a, _ in swaps.in_scene(page, spot["text"], spot.get("part"))] if "scene" in spot else [found.start() for found in re.finditer(re.escape(spot["media"]), page)]
                here, boxes = _on_screens(beat, {name for name, (a, b, _) in swaps.named(page).items() if any(a <= mark < b for mark in marks)})
                out, places = out + here, places + boxes
    return {"in": list(dict.fromkeys(name for name in out if name)), **({"places": places} if places else {})}


def _of_film(now: _Film) -> tuple[list[dict], list[dict]]:
    """The free things of a swap list as fields, and the others as what to ask the agent for."""
    ws, film, rows, asks = now.ws, now.film, [], []
    bare = _bare(now)
    shared = _shared(now)
    chosen = {s.get("instead_of") for s in film["record"]["swap"] if s["id"] in now.given}
    still, texts = _still(now), films.read_texts(ws.path("runs", film["run"]))
    by_hand = not film["itself"] and _by_hand(now, bare)
    for swap in film["record"]["swap"]:
        if swap.get("instead_of") or swap["id"] in chosen:
            continue
        why = _only_agent(now, bare, swap) or ("shared" if swap["takes"] == "colour" and shared else "") or ("agent" if by_hand and not _as_answered(now, bare, swap) else "")
        if why:
            spoken = why == "price" and _is_spoken(bare, swap)
            what = "What the voice says." if spoken else "The shots, each as a clip of your own." if swap["takes"] == "clip" and why == "file" else swap["what"]
            if (one := next((one for one in asks if one["what"] == what), None)) is None:
                asks.append(one := {"what": what, "price": why == "price", **({"file": True} if why == "file" else {}), **({"shared": True} if why == "shared" else {})})
            one.update({"ours": True} if swap["id"] in still else {})
            continue
        row = {"id": swap["id"], "ask": swap["ask"], "takes": swap["takes"], "ours": swap["id"] not in now.given and swap["id"] in still, **_seen_in(bare, texts, swap),
               **{k: swap[k] for k in ("most", "most_lines", "optional") if swap.get(k)}, "_swap": swap}
        if swap["takes"] == "colour":
            key = swap["at"][0]["board"]
            row.update(now=str(now.look.get(key, "#000000")).lower(), ours=False, patches=_patches(now, key))
        elif swap["takes"] in ("photo", "logo"):
            path = _standing_file(now, swap)
            row.update(now={"out": True} if now.given.get(swap["id"]) is False else {}, picture=_picture(path, swap["takes"] == "logo" or swap.get("fit") == "cutout") if path else "",
                       **({"focus": (now.given.get(swap["id"]) or {}).get("focus") or [.5, .5]} if _takes_focus(now, swap) else {}))
        else:
            row["now"] = _standing(now, bare, swap)
        rows.append(row)
    return rows, asks


def _patches(now: _Film, key: str) -> list[list[str]]:
    """Colours to press for one of the three of a Board, each with its name: those of the confirmed brand first, and then calm
    ones. All of them hold with the two others that the film has now, by the rule that a colour is judged with (`films.colour_faults`)."""
    look = {one: str(now.look.get(one) or "") for one in swaps.COLOURS}
    if not all(re.fullmatch(r"#[0-9a-fA-F]{6}", one) for one in look.values()):
        return []
    brand, was = (accounts.get(now.ws.top, now.ws.account_id).get("brand") if now.ws.account_id else None) or {}, timeline._contrast(look["accent"], look["paper"])

    def holds(code: str) -> bool:
        new = {**look, key: code}
        return timeline._contrast(new["ink"], new["paper"]) >= films.READABLE and timeline._contrast(new["accent"], new["paper"]) >= min(3.0, was)
    theirs = [[f"Your {name} colour", brand[one]] for one, name in (("accent", "main"), ("ink", "dark"), ("paper", "light")) if one in brand and holds(brand[one])]
    calm = [[name.capitalize(), code] for name in colour_words.CALM[key] if holds(code := colour_words.code(name))]
    return [*sorted(theirs, key=lambda one: one[1] != brand[key]), *calm[:MOST_PATCHES]]


def _is_spoken(bare: dict, swap: dict) -> bool:
    """Whether a swap is a line of the one voice of a film. For a person it is all one voice, however many lines it has."""
    voices = [f"items[{item['id']}]" for item in bare.get("items") or () if item.get("job") == "voice"]
    return len(voices) == 1 and all(spot.get("plan", "").startswith(voices[0]) for spot in swap["at"])


def _bare(now: _Film) -> dict:
    """The Plan of the film that we made, as the places of its swap list read it."""
    home = now.film["run"]
    return films.out_of_run(files.plan(now.ws, home), home)


def _only_agent(now: _Film, bare: dict, swap: dict) -> str:
    """Why a swap is no field: it has a `price`, it is a `file` that a page cannot judge, or it is what somebody says.
    Empty for a field."""
    if swap["cost"] != "free" or swaps.paid(bare, swap):
        return "price"
    if swap["takes"] not in FILLED:
        return "file"
    if (speaker := next((s["id"] for s in now.film["record"]["swap"] if (s.get("make") or {}).get("says") == swap["id"]), None)):
        return "agent" if "path" in (now.given.get(speaker) or {}) else "price"     # their own clip says what it says, and a made voice is paid again
    texts = [str(value) for spot in swap["at"] if "plan" in spot and "part" not in spot and (value := _get(bare, spot["plan"])) is not _NONE]
    if any(swaps.marks(text) for text in [*texts, str(now.given.get(swap["id"]) or "")]):     # pictures wait for these words
        return "agent"
    return "agent" if any(spot.get("plan", "").startswith("items") or "item" in spot for spot in swap["at"]) else ""


def _by_hand(now: _Film, bare: dict) -> bool:
    """Whether a scene of this film is another one than the answers make: an agent went on with it."""
    texts = {file: text for file, text in films.read_texts(now.ws.path("runs", now.film["run"])).items() if file.startswith("scenes/")}
    try:
        return any(text != now.text(f"runs/{now.run_id}/{file}") for file, text in swaps.swapped(now.film["record"], bare, texts, now.given)[1].items())
    except swaps.NoPlace:
        return True


def _as_answered(now: _Film, bare: dict, swap: dict) -> bool:
    """Whether the scenes still say what this swap put there. Otherwise its field would show words that the film does not have."""
    try:
        places, _ = _replayed(now, bare, swap["id"], swaps.invented(swap, 1), now.given.get(swap["id"], _NONE))
    except (swaps.NoPlace, NotSo):
        return False
    return all(bit["now"] in now.text(bit["scene"]) for bit in places if "scene" in bit)


def _standing(now: _Film, bare: dict, swap: dict) -> object:
    """The words of a swap as the film says them now, also when an agent wrote them into the Plan by hand."""
    spot, value = swap["at"][0], now.given.get(swap["id"], _NONE)
    if value is False:
        return ""
    if "plan" in spot and "part" not in spot and (here := swaps.now(now.plan, swap)) is not None:
        value = here
    elif value is _NONE:
        value = swaps.now(bare, swap)
    if swap["takes"] == "number":
        return value if isinstance(value, (int, float)) else float(value) if re.fullmatch(r"\d+(?:\.\d+)?", str(value)) else 0
    return [swaps.unmarked(str(one)) for one in value] if isinstance(value, list) else swaps.unmarked(str(value))


def _standing_file(now: _Film, swap: dict) -> Path | None:
    """The photo or the logo that stands in the film now."""
    value = now.given.get(swap["id"], _NONE)
    if value is False:
        return None
    run_id, name = (now.film["run"], next((spot["media"] for spot in swap["at"] if "media" in spot), "")) if value is _NONE else (now.run_id, value["name"])
    path = now.ws.path("runs", run_id, name) if name else None
    return path if path and path.is_file() else None


def _takes_focus(now: _Film, swap: dict) -> bool:
    """Whether a photo can be looked at somewhere else than in its middle: a scene shows it, and reads where."""
    if swap["takes"] != "photo" or swap.get("fit") == "cutout":
        return False
    name = (now.given.get(swap["id"]) or {}).get("name") or next((spot["media"] for spot in swap["at"] if "media" in spot), "")
    home = now.film["run"] if now.film["itself"] else now.run_id
    return any("--focus-x" in text and name in text for text in films.read_texts(now.ws.path("runs", home)).values())


def _shared(now: _Film) -> bool:
    """Whether another film of the person stands on the same Board: its colours are not this film's alone."""
    ws, but = now.ws, {now.run_id, now.film["run"] if now.film else ""}
    for other in files.run_ids(ws):
        if other not in but:
            try:
                if files.plan(ws, other).get("board") == now.plan.get("board"):
                    return True
            except (Refused, OSError, ValueError):
                continue
    return False


def _picture(path: Path, clear: bool) -> str:
    """A small copy of a picture for the page. A logo keeps its clear ground."""
    if path.suffix.lower() == ".svg":
        return "data:image/svg+xml;base64," + base64.b64encode(path.read_bytes()).decode() if path.stat().st_size < 400_000 else ""
    try:
        return pictures.still_address(path, long_side=320 if clear else 720, clear=clear)
    except ValueError:
        return ""


# --- the form of any other film ------------------------------------------------------------------------

def _of_any(now: _Film, seen: dict) -> tuple[list[dict], list[dict]]:
    """The words on the screen in the order of the film, and then its accent. What the film does not show is left out, and
    so is every word that a scene writes with a script: another text there can break it."""
    edit = now.plan.get("edit") if isinstance(now.plan.get("edit"), dict) else {}
    said, rows, asks, left = {one.casefold() for one in seen.get("said") or ()}, [], [], False
    order = {name: n for n, one in reversed([*enumerate(seen.get("scenes") or ())]) for name in (one["id"], *one["beats"])}
    beats = [beat for beat in edit.get("beats") or ()]
    for n, beat in enumerate(beats):
        if not isinstance(beat, dict):
            continue
        named, where = str(beat.get("id") or f"beat-{n + 1:02d}"), f"edit.beats[{_name(beats, n)}]"
        rows += [_text(f"{where}.{path}", text, named, ("plan", f"{where}.{path}")) for path, text in _texts(beat) if text.casefold() in said]
        left = left or bool(_scene_file(now.ws, now.run_id, beat) and not _scene_of(now, beat))
        if (name := _scene_of(now, beat)):
            lines, more = _lines(now.text(name))
            left = left or more
            for number, start, end, text in lines:
                rows.append(_text(f"{name}:{number}", text, named, ("scene", name, start, end)))
                if beat.get("screens"):
                    here, boxes = _on_screens(beat, {one for one, (a, b, _) in swaps.named(now.text(name)).items() if a <= start < b})
                    rows[-1].update({"in": here or [named], **({"places": boxes} if boxes else {})})
    rows.sort(key=lambda row: order.get(row["in"][0], 0))
    card = edit.get("end_card") if isinstance(edit.get("end_card"), dict) else {}
    rows += [_text(f"edit.end_card.{path}", text, lengths.CARD, ("plan", f"edit.end_card.{path}")) for path, text in _texts(card) if text.casefold() in said]
    if len(rows) > MOST_FIELDS:
        rows, left = rows[:MOST_FIELDS], True
    if left:
        asks.append({"what": "Other words that you see in the film: they move in pieces, a scene writes them itself, or another film shows them too.", "price": False})
    accent = str(now.look.get("accent") or "")
    if re.fullmatch(r"#[0-9a-fA-F]{6}", accent) and _shows_accent(now, edit):
        if _shared(now):
            asks.append({"what": "The strong colour of the film.", "price": False, "shared": True})
        else:
            rows.append({"id": "accent", "ask": "The strong colour of the film", "takes": "colour", "now": accent.lower(), "patches": _patches(now, "accent"), "_spot": ("board", "accent")})
    made = {item.get("job") for item in now.plan.get("items") or () if isinstance(item, dict)} & set(swaps.MADE)
    if made & {"voice", "presenter"}:
        asks.append({"what": "What the voice says.", "price": True})
    if made & {"image", "video", "presenter"}:
        asks.append({"what": "The pictures and shots that a model made.", "price": True})
    return rows, asks


def _text(name: str, text: str, beat: str, spot: tuple) -> dict:
    return {"id": name, "ask": "Words on the screen", "takes": "words", "now": text, "in": [beat], "most": MOST_TEXT, "_spot": spot}


def _texts(beat: dict) -> Iterator[tuple[str, str]]:
    """The words of a beat or of the end card that a person can write anew, with their paths."""
    for key in _TEXTS:
        if isinstance(beat.get(key), str) and beat[key].strip():
            yield key, beat[key]
    for key in ("items", "bullets"):
        yield from _entries(beat.get(key), key)
    if (meta := data.video_widget(str(beat["widget"])) if beat.get("widget") else None):
        key = "widget_vars" if beat.get("widget_vars") is not None else "vars"
        for name, about in (meta.get("vars") or {}).items():
            value = (beat.get(key) or {}).get(name) if isinstance(beat.get(key), dict) else None
            if about.get("type") == "string" and not about.get("enum") and isinstance(value, str) and value.strip():
                yield f"{key}.{name}", value
            elif about.get("type") == "array":
                yield from _entries(value, f"{key}.{name}")


def _entries(value: object, path: str) -> Iterator[tuple[str, str]]:
    for n, entry in enumerate(value if isinstance(value, list) else ()):
        if isinstance(entry, str) and entry.strip():
            yield f"{path}[{n}]", entry
        elif isinstance(entry, dict):
            yield from ((f"{path}[{_name(value, n)}].{key}", entry[key]) for key in _ENTRY if isinstance(entry.get(key), str) and entry[key].strip())


def _scene_of(now: _Film, beat: dict) -> str | None:
    """The scene of a beat by its path in the Account folder, when it is this film's alone."""
    name = _scene_file(now.ws, now.run_id, beat)
    return name if name and name not in now.elsewhere() else None


def _scene_file(ws: Workspace, run_id: str, beat: dict) -> str | None:
    """Where the scene of a beat lies, found as the timeline finds it."""
    raw = beat.get("scene") or beat.get("html")
    if not isinstance(raw, str) or not re.fullmatch(r"[\w][\w ./-]*\.html", raw.strip()):
        return None
    try:
        name = timeline._safe_source(ws, raw, run_id=run_id)
    except Refused:
        return None
    return name if name and not name.startswith("boards/") and ws.path(name).is_file() else None


_BLOCK = re.compile(r"<(script|style|title)\b[^>]*>.*?</\1\s*>|<!--.*?-->", re.S | re.I)
_LEAF = re.compile(r"<([a-zA-Z][\w-]*)\b[^<>]*>([^<>]*\w[^<>]*)</\1\s*>")
_INLINE = {"span", "b", "i", "em", "strong", "tspan", "mark", "u", "small", "a"}


def _lines(page: str) -> tuple[list[tuple[int, int, int, str]], bool]:
    """Each line of a scene that stands whole in one element, with its number and where it is in the page, and whether
    some words are none: pieces of a line, and words that a script of the scene knows too."""
    bare = _BLOCK.sub(lambda block: " " * len(block[0]), page)
    scripts, out, left = " ".join(block[0] for block in _BLOCK.finditer(page) if (block[1] or "").lower() == "script"), [], False
    for number, leaf in enumerate(_LEAF.finditer(bare)):
        text = " ".join(html.unescape(leaf[2]).split())
        before, after = bare[:leaf.start()].rstrip()[-1:], bare[leaf.end():].lstrip()
        piece = leaf[1].lower() in _INLINE and (before not in (">", "") or not after.startswith("<")
                                                or re.match(rf"<{leaf[1]}\b", after) or bare[:leaf.start()].rstrip().endswith(f"</{leaf[1]}>"))
        if piece or text in scripts:
            left = True
            continue
        start = leaf.start(2) + len(leaf[2]) - len(leaf[2].lstrip())
        out.append((number, start, start + len(leaf[2].strip()), text))
    whole = " ".join(re.sub(r"<[^<>]*>", " ", bare).split())
    return out, left or len(re.sub(r"\W", "", html.unescape(whole))) > sum(len(re.sub(r"\W", "", one[3])) for one in out)


def _shows_accent(now: _Film, edit: dict) -> bool:
    beats = [beat for beat in edit.get("beats") or () if isinstance(beat, dict)]
    scenes = [_scene_file(now.ws, now.run_id, beat) for beat in beats]
    return bool(edit.get("end_card")) or edit.get("captions_enabled") is not False or not all(scenes) or any("--accent" in now.text(name) for name in scenes)


# --- a photo or a logo from the person's computer ---------------------------------------------------------

def take(ws: Workspace, run_id: str, blob: bytes, field: str) -> tuple[int, dict]:
    """Put a picture that the person chose into the Account's `inbox/`, under a name of ours, when the film can use it."""
    now = _Film(ws, run_id)
    one = next((row for row in (_of_film(now)[0] if now.film else ()) if row["id"] == field and row["takes"] in ("photo", "logo")), None)
    if one is None:
        return 404, {"why": "This film shows no picture of yours there. Open the page again."}
    kind = media.whole(blob) or ("SVG" if one["takes"] == "logo" and media.svg(blob) else None)
    if not kind:
        return 422, {"why": _NO_PICTURE[one["takes"]]}
    if (size := media.size(blob)) and size[0] * size[1] > MOST_PIXELS:
        return 422, {"why": "This picture has more pixels than can be opened here. Save it smaller and choose it again."}
    path = ws.path("inbox", f"from-the-preview-{hashlib.sha256(blob).hexdigest()[:16]}.{media.PICTURES.get(kind, media.SVG)}")
    there = path.is_file()
    if not there:
        ws.write(path, blob)
    values, faults, _ = films.given(ws, now.film, _bare(now), {field: ws.rel(path)}, "swap")
    if faults:
        if not there:
            path.unlink(missing_ok=True)
        return 422, {"why": _why(one, faults[0])}
    shown = ws.path(values[field]["path"])
    cut = one["takes"] == "photo" and "focus" in one and films._much_goes(now.film, one["_swap"], media.size(shown.read_bytes())) > 0
    return 200, {"file": ws.rel(path), "picture": _picture(shown, one["takes"] == "logo" or one["_swap"].get("fit") == "cutout"), "cut": cut}


_NO_PICTURE = {"photo": "This file is no photo that can be opened. Choose a JPEG, PNG, WebP or HEIC.",
               "logo": "This file is no logo that can be opened. Choose an SVG, a PNG or another picture."}


# --- a change ------------------------------------------------------------------------------------------

class NotSo(Exception):
    """What the person filled in cannot stand. `faults` holds the words for each field, and `why` what belongs to none."""

    def __init__(self, faults: dict[str, str], why: str = ""):
        super().__init__(why or str(faults))
        self.faults, self.why = faults, why or "Nothing was changed yet. Look at the lines in red."


def fill(ws: Workspace, run_id: str, wanted: object, seen: dict) -> dict:
    """The change that brings the person's values into this Run, checked field by field: its `fields` and its `places`."""
    now = _Film(ws, run_id)
    rows = {row["id"]: row for row in _rows(now, seen)[0]}
    if not isinstance(wanted, dict) or set(wanted) - set(rows):
        raise NotSo({}, "This form belongs to an earlier film. Open the page again.")
    values, faults = _answers(now, rows, wanted), {}
    step: dict = {"at": workspace.now(), "fields": [], "places": []}
    order = sorted(values, key=lambda name: -rows[name].get("_spot", ("", "", 0))[2] if rows[name].get("_spot", ("",))[0] == "scene" else 0)   # from the end of a page, so that a place stays where it is
    for name in order:
        try:
            was, value, places = (_of_swap if "_swap" in rows[name] else _of_spot)(now, rows[name], values[name])
        except NotSo as no:
            faults |= no.faults
            continue
        if not places:
            continue
        step["places"] += places
        step["fields"].append({"id": name, "what": _what(rows[name]), "was": was, "now": value, **({"in": rows[name]["in"]} if rows[name]["takes"] in ("words", "lines") else {})})
    step["fields"].sort(key=lambda one: list(rows).index(one["id"]))
    colours = [one for one in step["places"] if "board" in one]
    if colours and not faults:
        film = now.film or {"record": {"swap": []}, "run": None}
        dim, said = films.colour_faults(ws, film, now.plan["board"], {one["board"]: one["now"] for one in colours}, "swap", but=run_id)
        if dim:
            faults |= {one["of"]: _DIM if "cannot be read" in dim[0]["rule"] else _clean(dim[0]["rule"]) for one in colours}
        step["says"] = _FAINT if said else ""
        if not dim:   # the list of all colours of the Board, so that going back leaves nothing of this one in it
            main, had = [now.look[key] for key in swaps.COLOURS if key in now.look], now.look.get("colours") or []
            step["places"].append(_bit(colours[0]["of"], "board", "colours", had, list(dict.fromkeys([*main, *(one for one in had if one not in main)]))))
    if faults:
        raise NotSo(faults)
    if not step["places"]:
        raise NotSo({}, "Nothing is different yet. Change something first.")
    return step


def _what(row: dict) -> str:
    return row["_swap"]["what"] if "_swap" in row else row["ask"]


def long_enough(step: dict, seen: dict) -> str:
    """Whether the film as it was made with a change leaves the time to read its words: a scene that cannot be so short is a
    `NotSo`, and new words that need more time than their scene has are a line for the person."""
    scenes = {one["id"]: (n, one) for n, one in enumerate(seen.get("scenes") or (), 1)}
    for bit in step["places"]:
        name, wish = str(bit.get("plan") or "").removeprefix(_LONGER), bit.get("now")
        if name in scenes and str(bit["plan"]).startswith(_LONGER) and isinstance(wish, (int, float)) and wish < scenes[name][1]["longer"]:
            raise NotSo({bit["of"]: _SHORT})
    words = {name for one in step["fields"] for name in one.get("in") or ()}
    slow = [(n, one) for n, one in scenes.values() if words & ({one["id"]} if "rests" in one else set(one["beats"])) and one["reads"] > one["end"] - one["start"] + 0.05]
    return f"The words of scene {slow[0][0]} need about {slow[0][1]['reads']:.1f} seconds to be read. Make it longer." if slow else ""


_SHORT = "This scene cannot be shorter. Its words need the time."
_DIM = "Words in these colours cannot be read. Make one of them darker or lighter."
_FAINT = "The strong colour is faint on the background. Look at the words that stand in it."
_MOVED = "Your agent wrote this part of the film anew, so only your agent can change it. Write it down as a note."


def _answers(now: _Film, rows: dict[str, dict], wanted: dict) -> dict[str, object]:
    """What the page sent, in the form in which an agent gives it. What is as before is left out."""
    out: dict[str, object] = {}
    for name, value in wanted.items():
        row = rows[name]
        if row["takes"] == "colour" and isinstance(value, str):
            value = colour_words.code(value) or value
        if row["takes"] in ("photo", "logo"):
            if not isinstance(value, dict):
                raise NotSo({name: "Choose a file."})
            if value.get("out") is True and row.get("optional"):
                out[name] = False
                continue
            file, focus = value.get("file"), value.get("focus") if "focus" in row else None
            if file is None and focus is not None and now.given.get(name):
                file = _same_file(now, now.given[name])
            elif not (isinstance(file, str) and _UPLOADED.fullmatch(file)):
                raise NotSo({name: "Choose your own photo first." if row["takes"] == "photo" else "Choose a file."})
            out[name] = {"file": file, "focus": focus} if focus is not None else file
        elif value != row["now"] or row.get("ours"):
            out[name] = False if value == "" and row.get("optional") else value
    return out


def _same_file(now: _Film, given: dict) -> str:
    """Where a photo that is in the film already lies in the Account: where it came from, or the copy in the Run."""
    ws, own = now.ws, now.ws.path("runs", now.run_id, given["name"])
    came = ws.path(given["path"])
    return given["path"] if came.is_file() and own.is_file() and files.sha256(came) == files.sha256(own) else ws.rel(own)


def _of_swap(now: _Film, row: dict, value: object) -> tuple[object, object, list[dict]]:
    """One answer to a question of the swap list: what was given, what is given now, and each place that this changes."""
    ws, film, name, swap = now.ws, now.film, row["id"], row["_swap"]
    bare = _bare(now)
    good, bad, _ = films.given(ws, film, bare, {name: value}, "swap")
    if bad:
        raise NotSo({name: _why(row, bad[0], value)})
    new, was = good[name], now.given.get(name, _NONE)
    if isinstance(new, dict) and isinstance(was, dict) and was.get("take") and files.sha256(ws.path(new["path"])) == _sha(ws.path("runs", now.run_id, was["name"])):
        new = {**{key: value for key, value in was.items() if key not in ("focus", "view")}, **({"focus": new["focus"], "view": new["view"]} if new.get("focus") else {})}     # still the picture of a shot
    elif isinstance(new, dict):   # a file by its content: the one before it stays there, for the way back
        same = isinstance(was, dict) and files.sha256(ws.path(new["path"])) == _sha(ws.path("runs", now.run_id, was["name"]))
        new["name"] = was["name"] if same else f"media/{name}-own-{files.sha256(ws.path(new['path']))[:8]}{Path(new['name']).suffix}"
    if new == was and not (swap["takes"] == "colour" and new != row["now"]):     # an agent may have given the Board another one since
        return was, new, []
    try:
        places, colours = _replayed(now, bare, name, was, new)
    except swaps.NoPlace:
        raise NotSo({name: _MOVED}) from None
    places += [_bit(name, "board", key, str(now.look.get(key)).lower(), colours[key]) for key in (spot.get("board") for spot in swap["at"]) if key]
    whole = {spot["plan"] for spot in swap["at"] if "plan" in spot and "part" not in spot}
    if not all(now.turn(bit, over=bit.get("plan") in whole) for bit in places):
        raise NotSo({name: _MOVED})
    shown = now.look.get(swap["at"][0]["board"]) if swap["takes"] == "colour" else None
    before = row["now"] if row["takes"] not in ("photo", "logo") else _plainly(was) if was is not _NONE else "our example"
    places.append(_bit(name, "given", name, was, new))
    now.given[name] = new
    return before, shown or _plainly(new), places


def _replayed(now: _Film, bare: dict, name: str, was: object, new: object) -> tuple[list[dict], dict[str, str]]:
    """What one answer writes into the Plan and the scenes, beside all others as they are now, and the colours that it sets."""
    film = now.film
    texts = {file: text for file, text in films.read_texts(now.ws.path("runs", film["run"])).items() if file.startswith("scenes/")}
    others = {one: value for one, value in now.given.items() if one != name}
    old_plan, old_pages, _ = swaps.swapped(film["record"], bare, texts, others if was is _NONE else {**others, name: was})
    new_plan, new_pages, colours = swaps.swapped(film["record"], bare, texts, others if new is _NONE else {**others, name: new})
    if old_plan["items"] != new_plan["items"]:
        raise NotSo({name: "This has a price. Ask your agent to change it."})
    places = [_bit(name, "plan", path, a, b) for path, a, b in _differ(old_plan, new_plan)]
    return places + [_bit(name, "scene", f"runs/{now.run_id}/{file}", a, b) for file in texts for a, b in _hunks(old_pages[file], new_pages[file])], colours


def _sha(path: Path) -> str:
    return files.sha256(path) if path.is_file() else ""


def _plainly(value: object) -> object:
    """An answer as an agent reads it: a file by its path."""
    return {"file": value["path"], **({"focus": value["focus"]} if value.get("focus") else {})} if isinstance(value, dict) else "left out" if value is False else value


def _of_spot(now: _Film, row: dict, value: object) -> tuple[object, object, list[dict]]:
    """One change in a film without a swap list."""
    name, spot = row["id"], row["_spot"]
    if spot[0] == "board":
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
            raise NotSo({name: _NO_COLOUR})
        places = [_bit(name, "board", spot[1], row["now"], value.strip().lower())]
    elif spot[0] == "loudness":
        places, value = _louder(now, name, value)
    elif spot[0] == "longer":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value % lengths.STEP_S:
            raise NotSo({name: "A scene gets longer or shorter by half seconds."})
        if not row["least"] <= value <= row["most"]:
            raise NotSo({name: _SHORT if value < row["least"] else f"A scene gets at most {row['most']:g} seconds longer here."})
        path, seconds = f"{_LONGER}{spot[1]}", row["seconds"]
        places = [_bit(name, "plan", path, _get(now.plan, path), float(value) or _NONE)]
        if not now.turn(places[0]):
            raise NotSo({name: _MOVED})
        return f"{seconds:.1f} s", f"{seconds + value - row['now']:.1f} s", places
    else:
        value = " ".join("".join(c for c in value if c.isprintable() or c.isspace()).split()) if isinstance(value, str) else ""
        if not value:
            raise NotSo({name: "Write something here, or ask your agent to take the line out."})
        if len(value) > MOST_TEXT:
            raise NotSo({name: f"At most {MOST_TEXT} characters fit here, and this has {len(value)}."})
        if spot[0] == "plan":
            places = [_bit(name, "plan", spot[1], _get(now.plan, spot[1]), value)]
        else:
            page = now.text(spot[1])
            written = swaps._written(value, page, spot[2])
            places = [{**_bit(name, "scene", spot[1], a, b), "says": written} for a, b in _hunks(page, page[:spot[2]] + written + page[spot[3]:])]
    if value == row["now"]:
        return row["now"], value, []
    if not all(now.turn(bit) for bit in places):
        raise NotSo({name: _MOVED})
    return row["now"], value, places


def _louder(now: _Film, name: str, value: object) -> tuple[list[dict], str]:
    """The music a step quieter or louder: one stretch of the mix (`mix_automation`) over the whole film."""
    if value not in LOUDER:
        raise NotSo({name: "Choose one of the three."})
    edit = now.plan["edit"]
    audio = edit.get("audio") if isinstance(edit.get("audio"), dict) else None
    windows = [one for one in (audio or {}).get("mix_automation") or () if isinstance(one, dict)]
    mine = sum(one["gain_db"] for one in windows if one.get("reason") == OF_THE_PAGE)
    gain = mine + LOUDER[value]
    if abs(gain) > LOUDEST:
        raise NotSo({name: "It does not go further than this here. Ask your agent when it is still not right."})
    new = [one for one in windows if one.get("reason") != OF_THE_PAGE]
    if gain:
        new.append({"stem": "music", "start_s": 0, "end_s": WHOLE_FILM_S, "attack_s": 0, "release_s": 0, "gain_db": gain, "reason": OF_THE_PAGE})
    if audio is None:
        return [_bit(name, "plan", "edit.audio", _get(now.plan, "edit.audio"), {"mix_automation": new})], str(value)
    return [_bit(name, "plan", "edit.audio.mix_automation", _get(now.plan, "edit.audio.mix_automation"), new or _NONE)], str(value) if value == "as now" else f"{value} ({gain:+g} dB)"


_NO_COLOUR = "This colour is not known here. Press one of these, or write another one, such as dark green."


def _why(row: dict, no: dict, value: object = None) -> str:
    """A fault of the shared checks in words for the person who sees the field."""
    takes, most = row["takes"], row.get("most")
    if takes in ("words", "lines"):
        lines = value if isinstance(value, list) else [value]
        if not lines or not all(isinstance(one, str) and one.strip() for one in lines):
            return "Write something here."
        if (long := next((one for one in lines if most and len(swaps.unmarked(one.strip())) > most), None)) is not None:
            return f"At most {most} characters fit here, and this has {len(long.strip())}."
        if takes == "lines" and len(lines) > row.get("most_lines", len(lines)):
            return f"At most {row['most_lines']} lines fit here."
    if takes == "number":
        return f"Write a number{f' up to {most}' if most else ''}."
    if takes == "colour":
        return _NO_COLOUR
    if no["class"] == "example":
        return "This is the picture of our example. Choose one of your own."
    if "has no background" in no["rule"]:
        return "The film shows the thing alone here, so its photo needs a cut out background. Your agent can cut it out for free."
    if takes in _NO_PICTURE and "is a whole" in no["rule"]:
        return _NO_PICTURE[takes]
    return _clean(no["rule"])


def _clean(rule: str) -> str:
    text = " ".join(rule.replace("`", "").split())
    return f"{text[:1].upper()}{text[1:]}{'' if text.endswith('.') else '.'}"


def told_apart(refused: list[dict], step: dict) -> NotSo:
    """The faults of the whole film, each at the field that it speaks of when it speaks of one."""
    faults: dict[str, str] = {}
    rest = []
    for no in refused:
        near = [one["of"] for one in step["places"] if "plan" in one and str(no.get("field") or "").startswith(one["plan"])]
        near += [one["id"] for one in step["fields"] if one["id"] in (no.get("allowed") or ())]
        for name in near[:1]:
            faults.setdefault(name, _clean(no["rule"]))
        rest += [] if near else [_clean(no["rule"])]
    return NotSo(faults, f"The film cannot be made this way, so nothing was changed. {rest[0]}" if rest else "")


# --- writing it -----------------------------------------------------------------------------------------

@contextmanager
def trying(ws: Workspace, run_id: str, step: dict, *, back: bool = False):
    """Write a change, and take it back when the film cannot be made with it. The caller holds the Run's lease and makes
    the film inside. What is written is in the book first, so a process that dies here leaves nothing half done (`mend`)."""
    if (drawing := draw.on(ws, run_id)) and drawing["state"] == "drawing":
        raise Refused(fault("busy", "run", "the finished film is not being rendered", run_id, "Wait until `render` has finished the film."))
    book = _book(ws, run_id)
    _keep(ws, run_id, {**book, "doing": step})
    try:
        _write(ws, run_id, step)
        yield
    except BaseException:
        _take_back(ws, run_id)
        raise
    run = files.run(ws, run_id)
    if run.get("video_outputs"):     # the finished film shows what stood there before
        files.save_run(ws, {**run, "video_outputs": [{**record, "changed": step["at"]} for record in run["video_outputs"]]})
    _keep(ws, run_id, {**{key: value for key, value in book.items() if key not in ("told", "cut_off")}, "steps": book["steps"][:-1] if back else [*book["steps"], step],
                       "log": [*book["log"], *(bit for bit in step["places"] if "plan" in bit)]})


def unfinished(ws: Workspace, run_id: str) -> bool:
    """Whether a change on the page is being written now, or was when its process died."""
    return bool(_book(ws, run_id).get("doing"))


def mend(ws: Workspace, run_id: str) -> list[str]:
    """Take back a change whose process died before its end, and say so. The caller holds the Run's lease, so nobody writes it now."""
    if not unfinished(ws, run_id):
        return []
    fields = [one for one in (_book(ws, run_id)["doing"].get("fields") or ()) if isinstance(one, dict) and {"id", "now"} <= set(one)]
    _take_back(ws, run_id)
    _keep(ws, run_id, {**_book(ws, run_id), "cut_off": fields})
    return _cut_off(fields)


def _cut_off(fields: list[dict]) -> list[str]:
    return [f"The person was changing {', '.join(f'`{one["id"]}` to {_quoted(one["now"])}' for one in fields)} on the preview page when the program stopped. The film was half written, "
            "so the change was taken back. Tell them, and ask them to make it again."] if fields else []


def _take_back(ws: Workspace, run_id: str) -> None:
    """Write what stood there before a change that is not at its end."""
    book = _book(ws, run_id)
    if not (step := book.pop("doing", None)):
        return
    if _is_step(step):
        now = _Film(ws, run_id)
        for bit in reversed(step["places"]):
            now.turn(_back(bit))     # a place that was not written yet holds what it held, so it says no
        _save(now, price=None)
    _keep(ws, run_id, book)


def _write(ws: Workspace, run_id: str, step: dict) -> None:
    now = _Film(ws, run_id)
    price = _price(now, plans.check(ws, now.plan, run_id=run_id))
    for one in step["places"]:
        if "given" in one and isinstance(one.get("now"), dict) and not (there := ws.path("runs", run_id, one["now"]["name"])).is_file():
            ws.write(there, ws.path(one["now"]["path"]).read_bytes())
    if not all(now.turn(dict(bit)) for bit in step["places"]):
        raise NotSo({}, "Your agent has changed the same part of the film since then, so nothing was changed. Write it down as a note.")
    _save(now, price=price)


def _save(now: _Film, *, price: tuple | None) -> None:
    """Everything of a changed film, and then the checks of the Plan as an agent's call makes them. With the `price`
    from before, a change after which something has to be paid is refused."""
    ws, run_id = now.ws, now.run_id
    for name, text in now.scenes().items():
        ws.write(ws.path(name), text)
    files.save_plan(ws, run_id, now.plan)
    if now.colours:
        catalog.patch_board(ws.top, str(ws.account_id), now.plan["board"], look_patch=now.colours, approve=True, reason="the person chose this colour on the preview page")
    run = {**now.run, **({"film": {**now.run["film"], "given": now.given}} if now.film and not now.film["itself"] else {})}
    files.save_run(ws, run)
    checked = plans.check(ws, now.plan, run_id=run_id)
    if price is not None:
        if checked["errors"]:
            raise Refused(*checked["errors"])
        if _price(now, checked) > price:
            raise NotSo({}, "After this change a model would have to make something again, and that has a price. Nothing was changed. Ask your agent to do it.")
    if not checked["errors"]:
        files.save_run(ws, {**run, "estimate": runs.stand(ws, run, now.plan, checked, keep=False)["estimate"]})


def _price(now: _Film, checked: dict) -> tuple:
    """What is still to be paid for this film. Nobody is asked for a price here."""
    if checked["errors"] or not checked["paid"]:
        return (0.0, 0)
    stands = runs.stand(now.ws, now.run, now.plan, checked, keep=False)
    return (round(float(stands["estimate"].get("to_pay_usd") or 0.0), 4), len(stands["sends"]))


def undo(ws: Workspace, run_id: str) -> dict:
    """The last change the other way round."""
    if not (steps := _book(ws, run_id)["steps"]):
        raise NotSo({}, "There is nothing to go back to.")
    return {**steps[-1], "says": "", "places": [_back(one) for one in reversed(steps[-1]["places"])]}


def of_ours(ws: Workspace, run_id: str) -> bool:
    """Whether this Run is a film that we brought in, and not one that was made from it."""
    film = films.of(ws, run_id)
    return bool(film and film["itself"])


def become(ws: Workspace, run_id: str, wanted: object, seen: dict) -> str:
    """The film that we brought in as the person's own: a new Run with all of ours in it (`variants.plan_variants`), and then
    what they filled in so far as its first change, so that they can go back from it as from every other."""
    if told(ws, run_id).get("became"):
        raise NotSo({}, "You made your own film from this one already. Open this page again, and it leads you there.")
    made = variants.plan_variants(ws, source_run=run_id, variants=[{"label": "mine", "swap": {}}], account_id=ws.account_id, part=True)["variants"][0]
    if made["errors"]:
        raise NotSo({}, f"The film cannot be made this way. {_clean(made['errors'][0]['rule'])}")
    new = made["run"]
    try:
        with ws.lease(runs.scope(new)):
            _keep(ws, new, {**_book(ws, new), "began": True})
            with trying(ws, new, fill(ws, new, wanted, seen)):
                pass
    except BaseException:     # a Run is there whole or not at all
        shutil.rmtree(ws.path("runs", new), ignore_errors=True)
        raise
    _keep(ws, run_id, {**_book(ws, run_id), "became": new})
    return new


# --- what an agent hears of it ----------------------------------------------------------------------------

def told(ws: Workspace, run_id: str) -> dict:
    """What the person changed on the page: `changed` stands in the film, `lost` was changed again by somebody else, and
    `became` is the Run that they made from ours."""
    book = _book(ws, run_id)
    net: dict[str, dict] = {}
    last: dict[str, list[dict]] = {}
    for step in book["steps"]:
        for one in step["fields"]:
            net[one["id"]] = {**one, "was": net.get(one["id"], one)["was"]}
        for name in {one["id"] for one in step["fields"]}:
            last[name] = [bit for bit in step["places"] if bit["of"] == name]
    out: dict = {"changed": [], "lost": []}
    if net:
        now = _Film(ws, run_id)
        bare = _bare(now) if now.film else {}
        for name, one in net.items():
            if one["was"] != one["now"]:
                stands = _stands(now, bare, last.get(name, ()))
                out["changed" if stands else "lost"].append({"field": name, **{k: one[k] for k in ("what", "was", "now")}})
    if (new := became(ws, run_id)):
        out["became"] = new
    return out


def became(ws: Workspace, run_id: str) -> str | None:
    """The Run that the person made from this one on the page, while it is there."""
    new = _book(ws, run_id).get("became")
    return new if new and files.run_file(ws, new).is_file() else None


def _stands(now: _Film, bare: dict, places: list[dict]) -> bool:
    """Whether the film still has what one field wrote. Another field may have changed the same line since, so a line is
    looked for as it is with all answers of today."""
    answer = next((bit for bit in places if "given" in bit), None)
    if answer and now.film:
        try:
            places = [*(bit for bit in places if "board" in bit), *_replayed(now, bare, answer["given"], answer.get("was", _NONE), answer.get("now", _NONE))[0]]
        except (swaps.NoPlace, NotSo):
            return False
    for bit in places:
        if "plan" in bit and _get(now.plan, bit["plan"]) != bit.get("now", _NONE):
            return False
        if "scene" in bit and bit.get("says", bit["now"]) not in now.text(bit["scene"]):
            return False
        if bit.get("board", "colours") != "colours" and str(now.look.get(bit["board"])).lower() != bit["now"]:
            return False
    return True


def lost(ws: Workspace, run_id: str) -> list[str]:
    """What to say of a change of the person that is not in the film any more."""
    return _cut_off(_book(ws, run_id).get("cut_off") or []) + [f"The person changed `{one['field']}` on the preview page to {_quoted(one['now'])}, and the film has something else there now. Tell them, or put it back."
            for one in told(ws, run_id)["lost"]]


def _quoted(value: object) -> str:
    return f"\u201c{value}\u201d" if isinstance(value, str) else str(value)


def guard(ws: Workspace, run_id: str, plan: dict) -> tuple[list[dict], list[str]]:
    """What a Plan that an agent wants to save would do to the person's changes. Words from before are most likely an old
    copy of the Plan, so they are refused, once: the same Plan again passes. So are words that the person took back. Other
    words are a wish of the agent's own. Both are said."""
    book = _book(ws, run_id)
    if not book["log"] or not isinstance(plan, dict):
        return [], []
    saved, before, after, about = files.plan(ws, run_id), {}, {}, {}
    for one in book["log"]:
        before.setdefault(one["plan"], []).append(one.get("was", _NONE))
        after[one["plan"]], about[one["plan"]] = one.get("now", _NONE), one["of"]
    old, new = {}, {}
    for path, now in after.items():
        if _get(saved, path) == now != (theirs := _get(plan, path)):
            (old if any(theirs == was for was in before[path]) else new)[about[path]] = "nothing" if theirs is _NONE else _quoted(theirs)
    if old and book.get("told") != (mark := files.digest(plan)):
        _keep(ws, run_id, {**book, "told": mark})
        name = f"runs/{run_id}/plan.json"
        return [fault("changed", "plan", f"the person changed {', '.join(f'`{one}`' for one in old)} on the preview page, and this plan has what stood there before", old,
                      f"Read `{name}` as it is now, make your change in it, and send that. When the person asked you for what stood there before, send this same plan again.")], []
    return [], [f"This plan puts {theirs} where the person wrote something else on the preview page (`{one}`). Tell them." for one, theirs in {**new, **old}.items()]


def moved_on(ws: Workspace, run_id: str) -> dict | None:
    """A fault for the finished film of a Run that is still our example, when the person has made their own from it."""
    new = told(ws, run_id).get("became")
    return fault("example", "run", f"the person made their own film from this one on the preview page: it is the Run {new}", run_id,
                 f"Make the same call with `run: {new}`.") if new else None
