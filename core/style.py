"""The style of a board, the check of a style's words, and the rounds in which a style is learned.

A board takes the style that a person approved last: its learned style (`style.md`, a copy of
one round) or, while it has learned none, the shipped style that `board.json` names. Its
fingerprint covers its words and the bytes of its kept pictures, so a change to either after an
approval shows as stale, and so does every asset that was approved in it.

A round is one try at a style. A reading model reads the board's look references and the
person's words, and writes the parts of a style; the check holds every part to its rule; a
picture model then draws three test pictures in it, each from the one function that writes every
prompt. A person approves a round or says what should change, and their words go into the next
round. A round is never written again: its state is computed from its files and its jobs.
"""
from __future__ import annotations

import re

from core import data, files, jobs, prompt
from core.answer import fault
from core.workspace import Workspace

PARTS = (*prompt.LOOK, prompt.AVOID)   # every part of a style, in the order of its file
GUIDE = "style"                         # the guide of platform data that a round reads
READ, DRAW = "style.learn", "style.draw"   # the tasks of the registry: the reading, and the test pictures
READING = "read"                        # the take of a round that the reading model makes
_KEYS = {part: part.lower() for part in PARTS}   # each part as the reading model's answer names it
# What the reading model answers: one JSON object. On a later round an empty part stays as it was.
ANSWER = {"type": "object",
          "properties": {"groups": {"type": "array", "items": {"type": "object", "properties": {
                             "pictures": {"type": "array", "items": {"type": "integer"}}, "look": {"type": "string"}}}},
                         "title": {"type": "string"},
                         **{key: {"type": "string"} for key in _KEYS.values()},
                         "feel": {"type": "string"}},
          "required": ["groups", "title", *_KEYS.values(), "feel"]}
# What the words of a style may not hold: the syntax of one model, which another reads as words.
_SYNTAX = (("a weight in brackets, such as (red:1.3)", re.compile(r"\([^()]*:\s*\d+(\.\d+)?\s*\)")),
           ("a flag, such as --ar", re.compile(r"(?<!\S)--[a-z]", re.I)),
           ("a picture named by its number, such as Image 1", re.compile(r"\b(image|picture|reference|photo)\s*#?\d+\b", re.I)),
           ("a hex value of a colour, such as #ff0000", re.compile(r"#[0-9a-f]{3,8}\b", re.I)))


def guide() -> dict:
    return data.guide(GUIDE)


# --- the check of a style's words --------------------------------------------------------------

def sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """The words before the first part, and each part as it stands: its name and its text, also
    when it is empty."""
    found = re.split(r"^## +(.+?) *$\n?", text, flags=re.M)
    return found[0], [(name, body.strip("\n")) for name, body in zip(found[1::2], found[2::2])]


def check(text: str, needs: tuple[str, ...] = PARTS, limits: dict | None = None) -> list[dict]:
    """Every fault of a style's words at once: a part that `needs` names and that is missing, a
    part that is empty, too long, or holds a model's syntax, and words that are no part. Each
    error names the part, the rule and the fix. `limits` are the guide's, unless given."""
    limits = limits or guide()["limits"]
    before, found = sections(text)
    errors = []
    if before.strip():
        errors.append(fault("style", "", "every word of a style stands under a part", before.strip()[:80],
                            f"Put the words under one of the parts {', '.join(PARTS)}, or remove them."))
    names = [name for name, _ in found]
    for name in names:
        if name not in PARTS:
            errors.append(fault("style", name, "a style has only its fixed parts", name,
                                f"Name the part as one of: {', '.join(PARTS)}.", allowed=list(PARTS)))
    for name in dict.fromkeys(n for n in names if names.count(n) > 1):
        errors.append(fault("style", name, f"a style has the part `{name}` once", names.count(name),
                            f"Keep one `## {name}` and join its words."))
    for part in needs:
        if part not in names:
            errors.append(fault("style", part, f"a style has the part `{part}`", None,
                                f"Add `## {part}` and under it {_WHAT[part]}"))
    for name, body in found:
        if name not in PARTS:
            continue
        if not body.strip():
            errors.append(fault("style", name, f"the part `{name}` holds words", body,
                                f"Write under `## {name}` {_WHAT[name]}"))
            continue
        count = len(body.split())
        if count > limits[name]:
            errors.append(fault("style", name, f"the part `{name}` holds at most {limits[name]} words", count,
                                f"Shorten `{name}` to {limits[name]} words or fewer."))
        for rule, pattern in _SYNTAX:
            if (hit := pattern.search(body)):
                errors.append(fault("style", name, f"the words of a style hold no {rule}", hit.group(0),
                                    "Say it in words that any picture model reads."))
    return errors


_WHAT = {"Drawn": "how things are drawn or made.", "Colours": "the colours, in words.",
         "Finish": "the light, the lens, the texture and the grade.",
         "Avoid": "only what cannot be said as a positive, in a few words."}


def names(text: str) -> list[str]:
    """Words of a style that may name someone: a capitalised word that does not open a sentence.
    A word all in capitals (an abbreviation such as 3D) is left out. A person reads these: the
    check does not decide whether a name may stand in a style."""
    found = []
    for _, body in sections(text)[1]:
        for sentence in re.split(r"(?<=[.!?:;])\s+|\n+", body):
            words = re.findall(r"[A-Za-z][\w'’-]*", sentence)
            found += [w for w in words[1:] if w[0].isupper() and not w.isupper()]
    return list(dict.fromkeys(found))


def compose(parts: dict[str, str]) -> str:
    """The words of a style from its parts, in the order of its file."""
    return "\n\n".join(f"## {part}\n{parts.get(part, '')}" for part in PARTS)


# --- the style that a board takes ----------------------------------------------------------------

def seen(words: str, pictures: list[dict]) -> str:
    """The fingerprint of a style: its words and the bytes of its pictures."""
    return files.fingerprint({"words": words, "pictures": [p["sha256"] for p in pictures]})


def shipped_seen(name: str) -> str:
    """The fingerprint of a shipped style. Empty when it is not shipped."""
    style = data.style(name)
    return seen(style["body"], []) if style else ""


def of(ws: Workspace, board: dict) -> dict:
    """The style that a board takes now: its words, its kept pictures (each as a file of the
    workspace with its bytes' SHA-256), its title, its frontmatter metadata, and its fingerprint."""
    path = files.style_file(ws, board["id"])
    if not path.is_file():
        style = data.style(board["style"]) or {}
        meta = {k: v for k, v in style.items() if k != "body"}
        return {"words": style.get("body", ""), "title": style.get("title", ""), "pictures": [], "learned": False,
                "meta": meta, "seen": shipped_seen(board["style"]), "round": None}
    try:
        style = data.parse(path)
        listed = [str(p) for p in style.get("pictures") or ()]
    except (OSError, UnicodeDecodeError, AttributeError, TypeError, ValueError):   # yaml's errors are ValueErrors too
        # a style file that cannot be read is no style: it differs from what was approved
        return {"words": "", "title": "", "pictures": [], "learned": True, "meta": {}, "seen": seen("", []), "round": None}
    pictures = []
    for name in listed:
        try:
            pictures.append({"file": ws.rel(ws.path("boards", board["id"], name)),
                             "sha256": files.sha256(ws.path("boards", board["id"], name))})
        except ValueError:   # a path that leaves the board names no picture of it
            pictures.append({"file": name, "sha256": ""})
    meta = {k: v for k, v in style.items() if k != "body"}
    return {"words": style["body"], "title": str(style.get("title", "")), "pictures": pictures, "learned": True,
            "meta": meta, "seen": seen(style["body"], pictures), "round": style.get("round")}


# --- the rounds ----------------------------------------------------------------------------------

def chosen(rounds: list[dict]) -> list[str] | None:
    """The group of references that the person chose last, as the ids of the newest round that
    read a chosen group; None while they chose none. Every later round reads that group, until
    the person names `references` again."""
    last = next((rnd for rnd in reversed(rounds) if rnd.get("chosen")), None)
    return [ref["id"] for ref in last["references"]] if last else None


def subjects(rnd: dict) -> list[str]:
    """The test pictures of a round, in its own order."""
    return [take for take in rnd["jobs"] if take != READING]


def written(ws: Workspace, board_id: str, rnd: dict, made: dict | None) -> dict:
    """The style that a round wrote: its title, its words, its feel, how its references group,
    what the check found and the words that a person should read for names. `made` is the
    reading job's record. A round whose words are on disk reads them; else they are put
    together from the reading model's answer and, on a later round, from the round it changes."""
    path = files.round_words(ws, board_id, rnd["round"])
    if path.is_file():
        kept = data.parse(path)
        return {"title": str(kept.get("title", "")), "words": kept["body"], "feel": str(kept.get("feel", "")),
                "groups": kept.get("groups") or [], "errors": [], "warnings": _named(kept["body"])}
    if made is None or made["state"] != "done":
        return {"title": "", "words": "", "feel": "", "groups": [], "errors": [], "warnings": []}
    try:
        said = ws.read_json(ws.path(made["files"][0]["file"]))
    except (OSError, ValueError):
        said = None
    if not isinstance(said, dict) or not all(isinstance(said.get(key), str) for key in (*_KEYS.values(), "title", "feel")):
        return {"title": "", "words": "", "feel": "", "groups": [], "warnings": [],
                "errors": [fault("style", "answer", "the reading model answers with every part as a text", said if not isinstance(said, dict) else sorted(said),
                                 "Learn the style again: this answer cannot be read.")]}
    base = _base(ws, board_id, rnd)
    parts = {part: said[_KEYS[part]].strip() or base["parts"].get(part, "") for part in PARTS}
    words = compose(parts)
    groups = [{"pictures": [n for n in g.get("pictures") or () if isinstance(n, int)], "look": str(g.get("look", ""))}
              for g in said.get("groups") or () if isinstance(g, dict)]
    errors = check(words)
    if len(rnd["references"]) > 1 and len(groups) > 1:
        reason = "; ".join(f"{', '.join(_ids(rnd, g['pictures']))}: {g['look']}" for g in groups)
        errors.insert(0, fault("style", "references", "the references of one round show one look", reason,
                               "Ask the person which look the board takes, and learn again with `references`: "
                               "the ids of that group's references."))
    return {"title": said["title"].strip() or base["title"], "words": words, "feel": said["feel"].strip() or base["feel"],
            "groups": groups, "errors": errors, "warnings": _named(words)}


def _ids(rnd: dict, numbers: list[int]) -> list[str]:
    refs = rnd["references"]
    return [refs[n - 1]["id"] if 1 <= n <= len(refs) else f"#{n}" for n in numbers]


def _base(ws: Workspace, board_id: str, rnd: dict) -> dict:
    """The round that a later round changes: its parts, title and feel. Empty for a first round."""
    redo = rnd.get("redo")
    path = files.round_words(ws, board_id, redo["round"]) if redo else None
    if not path or not path.is_file():
        return {"parts": {}, "title": "", "feel": ""}
    kept = data.parse(path)
    return {"parts": prompt.parts(kept["body"]), "title": str(kept.get("title", "")), "feel": str(kept.get("feel", ""))}


def _named(words: str) -> list[str]:
    found = names(words)
    return [f"The words name {', '.join(found)}: a person reads them before they approve, because a style names "
            "no person, show, studio or product."] if found else []


def view(ws: Workspace, board: dict, rnd: dict, by_id: dict) -> dict:
    """One round as an answer and the page show it, with its state as it is now.

    | State | When |
    |---|---|
    | `reading` | The reading job is not at its end |
    | `no` | The reading or a test picture ended with nothing, or the reading never started |
    | `stopped` | The reading is done, and its words fail the check or its references show more than one look |
    | `ready` | The words pass the check, and no test picture is paid yet: the same yes draws them |
    | `drawing` | A test picture is not at its end |
    | `done` | Its three test pictures are made: a person decides on it |
    """
    n, board_id = rnd["round"], board["id"]
    read = by_id.get(rnd["jobs"][READING])
    style = written(ws, board_id, rnd, read)
    pictures, made = [], []
    for subject in subjects(rnd):
        job = by_id.get(rnd["jobs"][subject])
        made.append(job)
        file = job["files"][0]["file"] if job and job["state"] == "done" else None
        pictures.append({"subject": subject, "file": file, "job": job["id"] if job else None,
                         "state": job["state"] if job else None, "model": job["model"] if job else None,
                         "usd": job["usd"] if job else None, "basis": job["basis"] if job else None,
                         "prompt": job["prompt"] if job else None})
    if read is None:
        state, why = "no", ("its reading was never started: the call that asked for it was cut off before the job's record was "
                            "saved, so nothing was sent")
    elif read["state"] in jobs.HELD:
        state, why = "reading", f"the reading model reads its references ({read['state']})"
    elif read["state"] != "done":
        state, why = "no", f"its reading ended {read['state']}: {read['error']}"
    elif style["errors"]:
        state, why = "stopped", "it stopped before any picture was drawn: " + "; ".join(
            f"{e['field'] or 'style'}: {e['rule']} ({e['got']})" for e in style["errors"])
    elif all(job is None for job in made):
        state, why = "ready", "its words pass the check, and its test pictures are not drawn yet"
    elif any(job is not None and job["state"] in jobs.HELD for job in made):
        state, why = "drawing", "its test pictures are being drawn"
    elif all(job is not None and job["state"] == "done" for job in made):
        state, why = "done", "its words and its three test pictures wait for a person"
    else:
        ended = next(job for job in made if job is None or job["state"] != "done")
        state, why = "no", f"a test picture ended {ended['state'] if ended else 'unstarted'}: {(ended or {}).get('error')}"
    kept = [{"file": p["file"], "sha256": files.sha256(ws.path(p["file"]))} for p in pictures if p["file"]]
    spent = [job for job in (read, *made) if job is not None]
    held = next((jobs.brief(job) for job in spent if job["state"] in jobs.HELD), None)
    return {"round": n, "take": f"r{n}", "file": ws.rel(files.round_words(ws, board_id, n)), "state": state, "why": why,
            "references": [r["id"] for r in rnd["references"]], "words_given": rnd["words"], "redo": rnd["redo"],
            "estimate": rnd["estimate"], "reading": jobs.brief(read) if read else None,
            "yes": read["approval"] if read else None,
            "title": style["title"], "words": style["words"], "parts": prompt.parts(style["words"]), "feel": style["feel"],
            "groups": style["groups"], "errors": style["errors"], "warnings": style["warnings"], "pictures": pictures,
            "seen": seen(style["words"], kept) if state == "done" else "", "kept": kept,
            "usd": round(sum(job["usd"] or 0 for job in spent), 4), "job": held,
            "at": max((stamp for job in spent for stamp in job["at"].values()), default=rnd["at"])}


# --- the colours of the look file ----------------------------------------------------------------

def measure(paths: list, colours: int = 5) -> dict:
    """The main colours of some pictures, measured, the most common first; and from them the
    three that every page reads: the darkest is `ink`, the lightest `paper`, and the most
    saturated `accent`."""
    import cv2   # only a measurement needs it: the core's other calls start without it
    import numpy as np
    read = [cv2.imread(str(p)) for p in paths]
    if all(img is None for img in read):
        raise ValueError("no picture of the style can be read, so no colour can be measured")
    pixels = np.vstack([cv2.resize(img, (64, 64)).reshape(-1, 3) for img in read if img is not None]).astype(np.float32)
    count = min(colours, len(np.unique(pixels, axis=0)))
    cv2.setRNGSeed(0)
    _, labels, centres = cv2.kmeans(pixels, count, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0), 3,
                                    cv2.KMEANS_PP_CENTERS)
    common = np.argsort(-np.bincount(labels.ravel(), minlength=count), kind="stable")
    rgb = [tuple(int(round(v)) for v in centres[i][::-1]) for i in common]

    def light(c):
        return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]

    def saturation(c):
        return (max(c) - min(c)) / max(c) if max(c) else 0.0
    hexes = ["#%02x%02x%02x" % c for c in rgb]
    return {"colours": list(dict.fromkeys(hexes)), "ink": hexes[min(range(len(rgb)), key=lambda i: light(rgb[i]))],
            "paper": hexes[max(range(len(rgb)), key=lambda i: light(rgb[i]))],
            "accent": hexes[max(range(len(rgb)), key=lambda i: saturation(rgb[i]))]}
