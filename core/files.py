"""The stored files of the workspace: their version, their schema and their check.

`board.json` holds what a person brought and what a person decided, and no state: draft,
approved and stale are computed, each time, from an item's last decision and from a fingerprint
of what the person judged. `asset.json` holds the words of one asset, which a person approves,
apart from its bookkeeping: the takes that were asked for, each with the job that draws it and
the fingerprint of the style it was drawn in. New words for a kept asset wait apart, in
`proposed.json` beside it, until a yes pays for them: an estimate never changes what a person approved. An exact file, such as a logo, is an asset too: its
`asset.json` holds the file's name, its hash and whose it is, and no model draws it. A real
person's consent is one record at the workspace's root, `people/<person>.json`; an asset holds
only `real` and `person`. The record of a paid job has its home in `jobs.py`.

A style is learned in rounds. `style/r<n>.json` holds one round's bookkeeping, written once when
the person's yes starts it: what it read, the person's words, and the jobs that make it. What the
round made lies beside it and is never written again: the reading model's answer
(`r<n>-read.json`), the style it wrote (`r<n>.md`) and its three test pictures. When a person
approves a round, `style.md` becomes a copy of it with its pictures and its measured colours,
and `style/look.json` holds the three colours that every page reads.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from core import shape
from core.answer import Refused, fault
from core.workspace import Workspace

BOARD_VERSION = 1
BOARD_ID = r"b_[0-9a-f]{8}"
RIGHTS = ("study", "mine", "licensed")   # whose a reference is; the first holds when nothing is said
STYLE = "style"                          # the id of the item that every board has

_REFERENCE = {"type": "object", "additionalProperties": False,
              "required": ["id", "kind", "shows", "file", "sha256", "source", "rights", "by", "at"],
              "properties": {"id": {"type": "string"}, "kind": {"type": "string", "enum": ["picture"]},
                             "shows": {"type": "string"}, "file": {"type": "string"},
                             "sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                             "source": {"type": "string"}, "rights": {"type": "string", "enum": list(RIGHTS)},
                             "note": {"type": "string"}, "visual_meta": {"type": "object"},
                             "by": {"type": "string"}, "at": {"type": "string"}}}
_DECISION = {"type": "object", "additionalProperties": False,
             "required": ["item", "decision", "seen", "how", "by", "at"],
             "properties": {"item": {"type": "string"}, "decision": {"type": "string", "enum": ["approve", "redo"]},
                            "seen": {"type": "string"}, "said": {"type": "string"}, "how": {"type": "string"},
                            "file": {"type": "string"},   # the candidate that the person judged, when the item is drawn
                            "estimate": {"type": "string"},   # a run's estimate that the same words said yes to
                            "run": {"type": "string"},        # and that run
                            "by": {"type": "string"}, "at": {"type": "string"}}}
BOARD = {"type": "object", "additionalProperties": False,
         "required": ["version", "id", "name", "style", "references", "decisions", "by", "at"],
         "properties": {"version": {"type": "integer"}, "id": {"type": "string", "pattern": BOARD_ID},
                        "name": {"type": "string", "minLength": 1},
                        "style": {"type": "string"},   # the shipped style that the board takes while it has learned none
                        "references": {"type": "array", "items": _REFERENCE},
                        "decisions": {"type": "array", "items": _DECISION},
                        "by": {"type": "string"}, "at": {"type": "string"}}}

ASSET_VERSION = 1
ASSET_ID = r"[a-z][a-z0-9-]{0,39}"
PERSON_ID = ASSET_ID
WORDS = ("name", "what", "signature")    # the words of an asset: what a person approves
VARIANT = "default"                      # the one look of an asset, until an asset has a second one
LOOK_REFERENCE = "look"                  # what a reference shows when it shows no asset: the look
TAKEN = ("style", LOOK_REFERENCE)        # words that the board itself uses, and so no asset's id
EXACT = "exact"                          # the kind of an asset that is a file, which no model draws
EXACT_RIGHTS = (*RIGHTS[1:], "reference")  # mine, licensed, or internal unpublished `reference`; never `study`
_TAKE = {"type": "object", "additionalProperties": False, "required": ["id", "of", "round", "job"],
         "properties": {"id": {"type": "string"}, "of": {"type": "string"}, "round": {"type": "integer"},
                        "job": {"type": "string"},
                        "style": {"type": "string"}}}   # the fingerprint of the style that the take was drawn in
ASSET = {"type": "object", "additionalProperties": False,
         "required": ["version", "id", "kind", *WORDS, "takes", "by", "at"],
         "properties": {"version": {"type": "integer"}, "id": {"type": "string", "pattern": ASSET_ID},
                        "kind": {"type": "string"},
                        **{word: {"type": "string", "minLength": 1} for word in WORDS},
                        "sheet_notes": {"type": "string", "minLength": 1},   # sheet-only notes omitted from downstream prompts
                        "real": {"type": "boolean"},   # the user's statement that the asset is a real person
                        "person": {"type": "string", "pattern": PERSON_ID},   # whose consent, when it is real
                        "takes": {"type": "array", "items": _TAKE},   # bookkeeping: no word of a person
                        "by": {"type": "string"}, "at": {"type": "string"}}}
EXACT_ASSET = {"type": "object", "additionalProperties": False,
               "required": ["version", "id", "kind", "name", "what", "file", "sha256", "rights", "by", "at"],
               "properties": {"version": {"type": "integer"}, "id": {"type": "string", "pattern": ASSET_ID},
                              "kind": {"type": "string", "enum": [EXACT]},
                              "name": {"type": "string", "minLength": 1}, "what": {"type": "string", "minLength": 1},
                              "file": {"type": "string"},   # its name in the asset's folder: the hash of its bytes
                              "sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                              "svg_file": {"type": "string"},
                              "svg_sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                              "rights": {"type": "string", "enum": list(EXACT_RIGHTS)}, "note": {"type": "string"},
                              "visual_meta": {"type": "object"},
                              "source": {"type": "string"}, "by": {"type": "string"}, "at": {"type": "string"}}}

PERSON_VERSION = 1
COVERS = ("face", "voice")   # what a record of consent may cover
CONSENT_RIGHTS = ("self", "publisher")   # self consent, or published third-party recording rights
PERSON = {"type": "object", "additionalProperties": False,
          "required": ["version", "id", "name", "adult", "self", "covers", "statement", "how", "by", "at", "withdrawn"],
          "properties": {"version": {"type": "integer"}, "id": {"type": "string", "pattern": PERSON_ID},
                         "name": {"type": "string", "minLength": 1},
                         "adult": {"type": "boolean"}, "self": {"type": "boolean"},   # `self`: the user is the person
                         "rights": {"type": "string", "enum": list(CONSENT_RIGHTS)},
                         "source_url": {"type": "string", "minLength": 1},
                         "scope": {"type": "string", "minLength": 1},
                         "covers": {"type": "array", "items": {"type": "string", "enum": list(COVERS)}},
                         "statement": {"type": "string", "minLength": 1},   # the consent, in the words it was given
                         "how": {"type": "string"}, "by": {"type": "string"}, "at": {"type": "string"},
                         "withdrawn": {}}}   # None, or when the consent was withdrawn


def digest(obj) -> str:
    """The SHA-256 of JSON with sorted keys: equal content gives an equal digest."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def fingerprint(judged) -> str:
    """A short code of what a person judged. A decision keeps it as `seen`."""
    return digest(judged)[:8]


def state(decisions: list[dict], item: str, seen: str) -> str:
    """The state of an item, from its last decision and from the fingerprint of what it is now."""
    last = last_decision(decisions, item)
    if last is None or last["decision"] != "approve":
        return "draft"
    return "approved" if last["seen"] == seen else "stale"


def last_decision(decisions: list[dict], item: str) -> dict | None:
    return next((d for d in reversed(decisions) if d["item"] == item), None)


def board_file(ws: Workspace, board_id: str) -> Path:
    return ws.path("boards", board_id, "board.json")


def board_ids(ws: Workspace) -> list[str]:
    """Every board of the workspace, by its id."""
    return sorted(p.parent.name for p in ws.path("boards").glob("*/board.json"))


def board(ws: Workspace, board_id: str) -> dict:
    """One checked board. A board that is not there, or that this version cannot read, is refused."""
    if board_id not in board_ids(ws):
        known = board_ids(ws)
        fix = f"Use one of: {', '.join(known)}." if known else "Make a board first: the workspace has none."
        raise Refused(fault("reference", "board", "`board` is the id of a board of this workspace", board_id, fix,
                            allowed=known))
    where = ws.rel(board_file(ws, board_id))
    try:
        data = ws.read_json(board_file(ws, board_id))
    except ValueError:
        raise Refused(fault("shape", where, "a board file is one JSON object", None,
                            "Restore the file from a copy: this version cannot repair it.")) from None
    if not isinstance(data, dict) or data.get("version") != BOARD_VERSION:
        got = data.get("version") if isinstance(data, dict) else None
        raise Refused(fault("version", where, f"this version of the core reads a board of version {BOARD_VERSION}",
                            got, "Open the board with the version of the core that wrote it.",
                            allowed=[BOARD_VERSION]))
    if (errors := shape.faults(data, BOARD, what=where)):
        raise Refused(*errors)
    if data["id"] != board_id:   # a folder that was copied by hand would write into the board it came from
        raise Refused(fault("shape", where, "a board file names the folder it lies in", data["id"],
                            f"Set `id` in {where} to {board_id}, or remove the copied folder."))
    return data


def save_board(ws: Workspace, data: dict) -> Path:
    """Write a board whole. A board that would not pass its own check is a fault of the caller."""
    if (errors := shape.faults(data, BOARD, what="board.json")):
        raise ValueError(f"refusing to write a board that fails its check: {errors}")
    return ws.write_json(board_file(ws, data["id"]), data)


def there(ws: Workspace, name: object) -> Path | None:
    """The file of the workspace that a plan names, or None when it names none."""
    if not isinstance(name, str) or not name.strip():
        return None
    try:
        path = ws.path(name.strip())
    except ValueError:
        return None
    return path if path.is_file() else None


def sha256(path: Path) -> str:
    """The SHA-256 of a file's bytes as they are now. Empty when the file is gone."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def asset_file(ws: Workspace, board_id: str, asset_id: str) -> Path:
    return ws.path("boards", board_id, "assets", asset_id, "asset.json")


def asset_ids(ws: Workspace, board_id: str) -> list[str]:
    """Every asset of a board, by its id."""
    return sorted(p.parent.name for p in ws.path("boards", board_id, "assets").glob("*/asset.json"))


def asset(ws: Workspace, board_id: str, asset_id: str) -> dict | None:
    """One checked asset, or None when the board has none with this id."""
    if asset_id not in asset_ids(ws, board_id):
        return None
    where = ws.rel(asset_file(ws, board_id, asset_id))
    try:
        data = ws.read_json(asset_file(ws, board_id, asset_id))
    except ValueError:
        raise Refused(fault("shape", where, "an asset file is one JSON object", None,
                            "Restore the file from a copy: this version cannot repair it.")) from None
    if not isinstance(data, dict) or data.get("version") != ASSET_VERSION:
        got = data.get("version") if isinstance(data, dict) else None
        raise Refused(fault("version", where, f"this version of the core reads an asset of version {ASSET_VERSION}",
                            got, "Open the board with the version of the core that wrote it.",
                            allowed=[ASSET_VERSION]))
    if (errors := shape.faults(data, _schema(data), what=where)):
        raise Refused(*errors)
    return data


def exact_file(ws: Workspace, board_id: str, asset: dict) -> Path:
    """The one file of an exact asset, as it is kept in the asset's folder."""
    return ws.path("boards", board_id, "assets", asset["id"], asset["file"])


def exact_svg_file(ws: Workspace, board_id: str, asset: dict) -> Path | None:
    """The original SVG file kept alongside a rasterized exact PNG asset, or None."""
    svg_name = asset.get("svg_file") if isinstance(asset, dict) else None
    return ws.path("boards", board_id, "assets", asset["id"], svg_name) if svg_name else None


def exact(asset: dict | None) -> bool:
    """Whether an asset is an exact file, which no model draws."""
    return bool(asset) and asset.get("kind") == EXACT


def _schema(data: dict) -> dict:
    return EXACT_ASSET if exact(data) else ASSET


def save_asset(ws: Workspace, board_id: str, data: dict) -> Path:
    """Write an asset whole. An asset that would not pass its own check is a fault of the caller."""
    if (errors := shape.faults(data, _schema(data), what="asset.json")):
        raise ValueError(f"refusing to write an asset that fails its check: {errors}")
    return ws.write_json(asset_file(ws, board_id, data["id"]), data)


PROPOSED_VERSION = 1
PROPOSED = {"type": "object", "additionalProperties": False, "required": ["version", "given", "estimate", "by", "at"],
            "properties": {"version": {"type": "integer"},
                           "given": {"type": "object"},      # the words of the call, as it gave them
                           "estimate": {"type": "string"},   # the digest of the estimate that a yes to them names
                           "by": {"type": "string"}, "at": {"type": "string"}}}


def proposed_file(ws: Workspace, board_id: str, asset_id: str) -> Path:
    """New words of a kept asset that wait apart until a yes pays for them."""
    return ws.path("boards", board_id, "assets", asset_id, "proposed.json")


def proposed(ws: Workspace, board_id: str, asset_id: str) -> dict | None:
    """The words that wait apart for an asset, or None. A file that cannot be read as one is none."""
    path = proposed_file(ws, board_id, asset_id)
    if not path.is_file():
        return None
    try:
        data = ws.read_json(path)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("version") != PROPOSED_VERSION or shape.faults(data, PROPOSED):
        return None
    return data


def save_proposed(ws: Workspace, board_id: str, asset_id: str, data: dict) -> Path:
    if (errors := shape.faults(data, PROPOSED, what="proposed.json")):
        raise ValueError(f"refusing to write words that fail their check: {errors}")
    return ws.write_json(proposed_file(ws, board_id, asset_id), data)


VOICE_VERSION = 1
VOICE = {"type": "object", "additionalProperties": False,
         "required": ["version", "asset", "file", "sha256", "seconds", "pitch_hz", "source", "by", "at"],
         "properties": {"version": {"type": "integer"}, "asset": {"type": "string", "pattern": ASSET_ID},
                        "file": {"type": "string"},   # its name in the asset's folder, with the hash of its bytes
                        "sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                        "seconds": {"type": "number"}, "pitch_hz": {"type": "number"},
                        "source": {"type": "string"},   # the item of a run that spoke it, or the name of the person's file
                        "person": {"type": "string", "pattern": PERSON_ID},   # whose voice it is, when it is a real person's
                        "rights": {"type": "string", "enum": list(EXACT_RIGHTS)},   # of a recording that no run made
                        "voice_id": {"type": "string", "minLength": 1},   # the voice that read it, for the voice-over
                        "described": {"type": "string"},   # the words that an invented voice was made from
                        "language": {"type": "string"},    # what it was made to speak
                        # the voice that the service made of the sample, and the words with which the person said that they may use it
                        "clone": {"type": "object", "additionalProperties": False, "required": ["workspace", "said", "by", "at"],
                                  "properties": {"workspace": {"type": "string"}, "said": {"type": "string"}, "by": {"type": "string"}, "at": {"type": "string"}}},
                        "model": {"type": "string"}, "by": {"type": "string"}, "at": {"type": "string"}}}


def voice_record(ws: Workspace, board_id: str, asset_id: str) -> Path:
    """The record of a Cast member's Voice Sample, beside the asset's own: a new voice changes no word that a person approved."""
    return ws.path("boards", board_id, "assets", asset_id, "voice.json")


def voice(ws: Workspace, board_id: str, asset_id: str) -> dict | None:
    """The Voice Sample that a Cast member owns, or None. A record that cannot be read as one is none."""
    path = voice_record(ws, board_id, asset_id)
    if not path.is_file():
        return None
    try:
        data = ws.read_json(path)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("version") != VOICE_VERSION or shape.faults(data, VOICE):
        return None
    return data


def save_voice(ws: Workspace, board_id: str, data: dict) -> Path:
    if (errors := shape.faults(data, VOICE, what="voice.json")):
        raise ValueError(f"refusing to write a Voice Sample that fails its check: {errors}")
    return ws.write_json(voice_record(ws, board_id, data["asset"]), data)


def person_file(ws: Workspace, person_id: str) -> Path:
    return ws.top.path("people", f"{person_id}.json")


def person(ws: Workspace, person_id: str) -> dict | None:
    """One checked record of consent, or None when the workspace has none for this person, or
    when the record cannot be read as one: a record that is not whole is no consent."""
    top = ws.top
    path = person_file(top, person_id)
    if shape.faults(person_id, PERSON["properties"]["id"]) or not path.is_file():
        return None
    try:
        data = top.read_json(path)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("version") != PERSON_VERSION or shape.faults(data, PERSON):
        return None
    return data


def save_person(ws: Workspace, data: dict) -> Path:
    if (errors := shape.faults(data, PERSON, what="a record of consent")):
        raise ValueError(f"refusing to write a record of consent that fails its check: {errors}")
    return ws.top.write_json(person_file(ws.top, data["id"]), data)


ROUND_VERSION = 1
_ROUND_REFERENCE = {"type": "object", "additionalProperties": False, "required": ["id", "file", "sha256", "rights"],
                    "properties": {"id": {"type": "string"}, "file": {"type": "string"},
                                   "sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                                   "rights": {"type": "string", "enum": list(RIGHTS)}}}
ROUND = {"type": "object", "additionalProperties": False,
         "required": ["version", "round", "estimate", "references", "words", "redo", "jobs", "by", "at"],
         "properties": {"version": {"type": "integer"}, "round": {"type": "integer", "minimum": 1},
                        "estimate": {"type": "string"},   # the digest of the estimate that the person's yes named
                        "references": {"type": "array", "items": _ROUND_REFERENCE},   # what the reading model reads, in order
                        "words": {"type": "string"},      # the person's own words about the look; empty when none
                        "redo": {},                       # {round, said}: the round and the person's words it takes in, or None
                        "jobs": {"type": "object", "additionalProperties": {"type": "string"}},   # each take of the round: its job
                        "chosen": {"type": "boolean"},   # it read a group that the person chose: later rounds read it too
                        "by": {"type": "string"}, "at": {"type": "string"}}}
STYLE_VERSION = 1   # the head of a round's words (`r<n>.md`) and of an approved style (`style.md`)
LOOK_VERSION = 1
_COLOUR = {"type": "string", "pattern": "#[0-9a-f]{6}"}
LOOK = {"type": "object", "additionalProperties": False,
        "required": ["version", "accent", "ink", "paper", "colours", "from", "round"],
        "properties": {"version": {"type": "integer"}, "accent": _COLOUR, "ink": _COLOUR, "paper": _COLOUR,
                       "theme": {"type": "string", "enum": ["dark", "light"]},
                       "font": {"type": "string"},   # the font of our shelf in which a line is read large, when the Board has one of its own
                       "colours": {"type": "array", "items": _COLOUR},   # every measured colour, the most common first
                       "from": {"type": "array"},   # the pictures they were measured from: file and sha256
                       "round": {"type": "integer"}}}


def style_folder(ws: Workspace, board_id: str) -> Path:
    return ws.path("boards", board_id, "style")


def style_file(ws: Workspace, board_id: str) -> Path:
    """The board's approved learned style. A board that has learned none has no such file."""
    return ws.path("boards", board_id, "style.md")


def look_file(ws: Workspace, board_id: str) -> Path:
    return style_folder(ws, board_id) / "look.json"


def round_file(ws: Workspace, board_id: str, n: int) -> Path:
    return style_folder(ws, board_id) / f"r{n}.json"


def round_words(ws: Workspace, board_id: str, n: int) -> Path:
    """The style that round `n` wrote, once its reading passed the check: written once."""
    return style_folder(ws, board_id) / f"r{n}.md"


def first_frame(record: dict) -> dict | None:
    """What a model's record says of a first frame: None when it starts no clip on a picture, else
    its rules: whether reference pictures go with it (`pictures`) and whether it may show a face
    (`faces`, as `takes.faces` when it says nothing)."""
    takes = record.get("takes") or {}
    first = takes.get("first_frame")
    if not first:
        return None
    rules = first if isinstance(first, dict) else {}
    return {"pictures": bool(rules.get("pictures")), "faces": rules.get("faces", takes.get("faces"))}


def last_frame(record: dict) -> dict | None:
    """What a model's record says of an ending keyframe (`last_frame` for First+Last Frame clips):
    None when the model cannot lock an ending keyframe, else its rules (`pictures`, `faces`)."""
    takes = record.get("takes") or {}
    last = takes.get("last_frame")
    if not last:
        return None
    rules = last if isinstance(last, dict) else {}
    return {"pictures": bool(rules.get("pictures")), "faces": rules.get("faces", takes.get("faces"))}


def most_pictures(record: dict) -> int:
    """How many pictures one request of a model may bind, by its record."""
    return ((record.get("takes") or {}).get("pictures") or {}).get("max", 0)


def prompt_max_chars(record: dict) -> int | None:
    """The declared maximum compiled prompt length in characters for a model, or None when unbounded."""
    if not isinstance(record, dict):
        return None
    prompt_cfg = record.get("prompt") if isinstance(record.get("prompt"), dict) else {}
    takes_text = (record.get("takes") or {}).get("text") if isinstance(record.get("takes"), dict) else {}
    takes_text = takes_text if isinstance(takes_text, dict) else {}
    for candidate in (
        record.get("prompt_max_chars"),
        prompt_cfg.get("prompt_max_chars"),
        prompt_cfg.get("max_chars"),
        takes_text.get("prompt_max_chars"),
        takes_text.get("max_chars"),
    ):
        if isinstance(candidate, int) and not isinstance(candidate, bool) and candidate > 0:
            return candidate
    return None


def rounds(ws: Workspace, board_id: str) -> list[dict]:
    """Every round of the board's style, checked, the first one first."""
    found = []
    for path in style_folder(ws, board_id).glob("r*.json"):
        if not path.stem[1:].isdigit():
            continue
        where = ws.rel(path)
        try:
            data = ws.read_json(path)
        except ValueError:
            raise Refused(fault("shape", where, "a round file is one JSON object", None,
                                "Restore the file from a copy: this version cannot repair it.")) from None
        if not isinstance(data, dict) or data.get("version") != ROUND_VERSION:
            raise Refused(fault("version", where, f"this version of the core reads a round of version {ROUND_VERSION}",
                                data.get("version") if isinstance(data, dict) else None,
                                "Open the board with the version of the core that wrote it.", allowed=[ROUND_VERSION]))
        if (errors := shape.faults(data, ROUND, what=where)):
            raise Refused(*errors)
        found.append(data)
    return sorted(found, key=lambda r: r["round"])


def save_round(ws: Workspace, board_id: str, data: dict) -> Path:
    """Write a new round. A round is written once: one that is there already is a fault of the caller."""
    if (errors := shape.faults(data, ROUND, what="a round file")):
        raise ValueError(f"refusing to write a round that fails its check: {errors}")
    path = round_file(ws, board_id, data["round"])
    if path.exists():
        raise ValueError(f"the round {data['round']} is written already: a round is never written again")
    return ws.write_json(path, data)


def save_look(ws: Workspace, board_id: str, data: dict) -> Path:
    if (errors := shape.faults(data, LOOK, what="look.json")):
        raise ValueError(f"refusing to write a look file that fails its check: {errors}")
    return ws.write_json(look_file(ws, board_id), data)


# --- a run: the plan, the state of the run and the manifest ------------------------------------------
# Three files keep planning, generation and editing apart. `plan.json` says what will be made: the
# calling agent writes it, the core checks it and is the one writer of the file, and it holds no
# price, no path and no prompt text. `run.json` is the state of the run, which only the platform
# writes: the estimate of the plan, and each take that a yes asked for, with the job that makes it
# and the digests that it is made from. `manifest.json` has one row for each raw file, written once.

RUN_ID = r"r_[0-9a-f]{8}"
ITEM_ID = ASSET_ID
PHOTO = r"(?:[A-Za-z0-9_][\w .-]*/)*[A-Za-z0-9_][\w .-]*\.(?:jpe?g|png|webp|JPE?G|PNG|WEBP)"   # a photo in the account's folder
OUTPUTS = ("video", "static")                                     # the two kinds of output
JOBS = ("voice", "image", "music", "video", "presenter", "sfx", "panel", "speech")    # the kinds of job, in the one order in which they are made
_HEX = {"type": "string", "pattern": "[0-9a-f]{64}"}
_NAMES = {"type": "array", "items": {"type": "string", "pattern": ITEM_ID, "form": "a short name in small letters, digits and dashes"}}
_ITEM_ID = {"type": "string", "pattern": ITEM_ID, "form": "a short name in small letters, digits and dashes, such as `bg`",
            "description": "the name of the item, which other items and the manifest use"}

PLAN_VERSION = 1
MOST_TAKES = 4   # the most takes of one item that one yes makes
SIZE = r"[a-z][a-z0-9-]*/[a-z][a-z0-9-]*|[1-9][0-9]{1,4}x[1-9][0-9]{1,4}"   # a size by its name, or in bare pixels
# An item is one thing to make. Each kind of job has its own fields; a kind that is not here is
# not checked by this version of the core.
WORDS_ONLY = "words"   # an image item's `style`: the board's style in words, with none of its pictures
VIDEO_AUDIO_MODES = ("native", "silent", "speech")
VIDEO_JOIN = {
    "type": "object",
    "additionalProperties": False,
    "required": ["after_shot", "kind", "anchor"],
    "properties": {
        "after_shot": {
            "type": "integer",
            "minimum": 1,
            "description": "1-based index of the shot that this transition follows (1 to len(shots) - 1)",
        },
        "kind": {
            "type": "string",
            "minLength": 1,
            "description": "transition kind, such as motivated_cut, continuous_move, physical_occlusion, match_cut, hard_cut, whip_pan, or sound_cut",
        },
        "anchor": {
            "type": "string",
            "minLength": 1,
            "description": "visual or motion anchor carrying the eye across the transition",
        },
        "sound_bridge": {
            "type": "string",
            "minLength": 1,
            "description": "optional audio or foley bridge carrying across the transition",
        },
    },
}
REUSE_ITEM = {
    "type": "object",
    "additionalProperties": False,
    "required": ["run"],
    "properties": {
        "run": {"type": "string", "pattern": RUN_ID, "description": "earlier run id of the same Account to reuse from"},
        "item": _ITEM_ID,
        "row": {"type": "string", "minLength": 1},
        "sha256": _HEX,
    },
}
REUSE_PLAN = {
    "type": "object",
    "additionalProperties": False,
    "required": ["run", "items"],
    "properties": {
        "run": {"type": "string", "pattern": RUN_ID, "description": "earlier run id of the same Account to reuse from"},
        "items": {"type": "array", "minItems": 1, "items": _ITEM_ID},
    },
}
ELEMENT_REF = r"(?:element:[1-9][0-9]{0,18}(?::look:[1-9][0-9]{0,18})?|avatar:[1-9][0-9]{0,18})"
_ELEMENT_REFS = {
    "type": "array",
    "minItems": 1,
    "items": {
        "type": "string",
        "pattern": ELEMENT_REF,
        "form": "`element:<id>`, `element:<id>:look:<lookId>`, or `avatar:<id>`",
    },
    "description": "remote library refs linked via `@Name`",
}
MOTION_GUIDE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["source"],
    "properties": {
        "source": {"type": "string", "minLength": 1,
                   "description": "workspace-relative path to a local motion-guide video shot inside the active Account"},
        "start_s": {"type": "number", "minimum": 0.0,
                    "description": "optional shot window start timestamp in seconds"},
        "end_s": {"type": "number", "minimum": 0.1,
                  "description": "optional shot window end timestamp in seconds (must exceed start_s)"},
        "mask_boxes": {"type": "array", "maxItems": 8,
                       "items": {"type": "array", "minItems": 4, "maxItems": 4,
                                 "items": {"type": "number", "minimum": 0.0, "maximum": 1.0}},
                       "description": "optional tight normalized [x, y, w, h] boxes erasing burned-in text on the motion guide"},
        "clean_plate": {"type": "boolean",
                        "description": "true to request `$0` local clean-plate inpainting of masked boxes before submission"},
        "playback_rate": {"type": "number", "minimum": 0.25, "maximum": 4.0,
                          "description": "optional playback retiming multiplier for the motion guide clip"},
    },
}
DESCRIBED = "an invented voice in words, such as a warm low voice, about sixty, slightly hoarse. Never the name of a person"
ITEMS = {
    "voice": {"type": "object", "additionalProperties": False, "required": ["id", "job", "text"],
              "properties": {"id": _ITEM_ID, "job": {"type": "string"},
                             "text": {"type": "string", "minLength": 1,
                                      "description": "the exact spoken narration to read in one continuous take"},
                             "language": {"type": "string", "minLength": 2,
                                          "description": "ISO 639-1 language code, such as en or sr"},
                             "voice_id": {"type": "string", "minLength": 1,
                                          "description": "provider voice id or voice preset key (such as male or female)"},
                             "delivery": {"type": "string", "minLength": 1,
                                          "description": "delivery note for speaking tone, such as enthusiastic"},
                             "dialect": {"type": "string",
                                         "description": "dialect of the spoken words, such as ijekavian. Leave it out to "
                                                        "inherit the Account's dialect when the language is of its family; "
                                                        "an empty string turns the dialect off"},
                             "speed": {"type": "number", "minimum": 0.5, "maximum": 2.0,
                                       "description": "speaking speed multiplier (0.5 to 2.0)"},
                             "person": {"type": "string", "pattern": PERSON_ID,
                                        "description": "person consent id when speaking in a cloned real-person voice"},
                             "speaker": {"type": "string", "pattern": ASSET_ID,
                                         "description": "the Cast member who reads: with no `voice_id`, the voice of their Voice Sample"},
                             "describe": {"type": "string", "minLength": 3, "description": DESCRIBED},
                             "takes": {"type": "integer", "minimum": 1, "maximum": MOST_TAKES,
                                       "description": f"with `describe`: how many voices are made from the same words, 1 to {MOST_TAKES}"},
                             "reuse_from": REUSE_ITEM,
                             "model": {"type": "string"}}},
    "music": {"type": "object", "additionalProperties": False, "required": ["id", "job", "prompt", "seconds"],
              "properties": {"id": _ITEM_ID, "job": {"type": "string"},
                             "prompt": {"type": "string", "minLength": 1,
                                        "description": "instrumental music direction (style, mood, instruments, avoid)"},
                             "seconds": {"type": "number", "minimum": 3, "maximum": 600,
                                         "description": "target music bed length in seconds"},
                             "energy": {"type": "string", "enum": ["low", "medium", "high"],
                                        "description": "overall music energy band"},
                             "sections": {"type": "array", "minItems": 1,
                                          "description": "ordered film parts for section-aware composition",
                                          "items": {"type": "object", "additionalProperties": False, "required": ["part", "seconds"],
                                                    "properties": {"part": {"type": "string", "minLength": 1},
                                                                   "seconds": {"type": "number", "minimum": 1}}}},
                             "reuse_from": REUSE_ITEM,
                             "model": {"type": "string"}}},
    "sfx": {"type": "object", "additionalProperties": False, "required": ["id", "job", "prompt"],
            "properties": {"id": _ITEM_ID, "job": {"type": "string"},
                           "prompt": {"type": "string", "minLength": 1,
                                      "description": "targeted sound effect or video-synced diegetic foley description"},
                           "seconds": {"type": "number", "minimum": 1, "maximum": 30,
                                       "description": "target sound effect length in seconds"},
                           "ref": {"type": "string", "pattern": ITEM_ID,
                                   "form": "the id of an earlier video or presenter item of this plan",
                                   "description": "optional earlier video or presenter item that the sound follows, for a model that is sent the clip"},
                           "reuse_from": REUSE_ITEM,
                           "model": {"type": "string"}}},
    "speech": {"type": "object", "additionalProperties": False, "required": ["id", "job"],
               "properties": {"id": _ITEM_ID, "job": {"type": "string"},
                              "ref": {"type": "string", "pattern": ITEM_ID,
                                      "form": "the id of an earlier voice or video item of this plan",
                                      "description": "earlier voice or video item whose audio is transcribed"},
                              "source": {"type": "string", "minLength": 1,
                                         "description": "workspace-relative path to a local audio or video file to transcribe"},
                              "language": {"type": "string", "minLength": 2,
                                           "description": "ISO 639-1 language code (pass whenever known to prevent misdetection)"},
                              "says": {"type": "string", "minLength": 1,
                                       "description": "the script the audio says, so that the captions keep its spelling and stops"},
                              "seconds": {"type": "number", "minimum": 0.5,
                                          "description": "estimated duration in seconds for upfront quoting"},
                              "reuse_from": REUSE_ITEM,
                              "model": {"type": "string"}}},
    "image": {"type": "object", "additionalProperties": False, "required": ["id", "job", "shape"],
              "properties": {"id": _ITEM_ID, "job": {"type": "string"},
                             "shape": {"type": "string", "pattern": "[1-9][0-9]?:[1-9][0-9]?", "form": "a ratio, such as 1:1",
                                       "description": "the ratio of the picture, such as 1:1"},
                             "seen": {"type": "string", "minLength": 1,
                                      "description": "what is in the frame, in simple words. It names an asset and never describes it"},
                             "assets": _NAMES,   # ids of the board's assets, in the order in which their sheets are bound
                             "element_refs": _ELEMENT_REFS,
                             "takes": {"type": "integer", "minimum": 1, "maximum": MOST_TAKES,
                                       "description": f"how many pictures of the item are made, 1 to {MOST_TAKES}"},
                             "pick": {"type": "boolean",
                                      "description": "true when a person picks one of its takes before anything that names the item is paid"},
                             "style": {"type": "string", "enum": [WORDS_ONLY],
                                       "description": f"`{WORDS_ONLY}`: the board's style goes with the prompt in its words alone, and none "
                                                      "of its pictures is bound. Such an item names no asset, so nothing leaves with it"},
                             "mode": {"type": "string", "enum": ["photo", "compose", "rerender", "edit", "crop", "paste"],
                                      "description": "`photo` (default), `compose` (AI-native Art Director Spec), `rerender` (quiet <=300-word retry), `edit` (chained zero-drift step edit from `source_image`), `crop` (zero-cost deterministic zoom-in), or `paste` (zero-cost deterministic zoom-out composite)"},
                             "source_image": {"type": "string", "pattern": f"{ITEM_ID}|{PHOTO}",
                                              "form": "the id of an earlier image item of this plan, or the path of a photo in the account's folder",
                                              "description": "upstream image item or workspace photo used as the single base frame for `mode: edit` or `mode: crop`. With no `mode`, a workspace photo of the thing that the new picture shows, in the scene of `seen`"},
                             "crop": {"type": "object", "additionalProperties": False, "required": ["cx", "top", "width"],
                                      "properties": {"cx": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                                                     "top": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                                                     "width": {"type": "number", "minimum": 0.15, "maximum": 1.0}},
                                      "description": "deterministic zoom-in box (normalized centre x, top y, and width fraction)"},
                             "paste": {"type": "object", "additionalProperties": False, "required": ["wide", "close"],
                                       "properties": {"wide": {"type": "string", "pattern": f"{ITEM_ID}|{PHOTO}"},
                                                      "close": {"type": "string", "pattern": f"{ITEM_ID}|{PHOTO}"},
                                                      "from_crop": {"type": "string", "pattern": ITEM_ID},
                                                      "box": {"type": "array", "minItems": 4, "maxItems": 4,
                                                              "items": {"type": "integer", "minimum": 0}},
                                                      "feather": {"type": "number", "minimum": 0.0, "maximum": 0.25}},
                                       "description": "deterministic zoom-out paste compositing `close` back into `wide` at the saved crop box"},
                             "preset": {"type": "string", "minLength": 1,
                                        "description": "static creative preset slug from `packs/static/presets.yaml`"},
                             "vertical": {"type": "string", "minLength": 1,
                                          "description": "vertical Creative Director brief slug from `packs/static/verticals.yaml`"},
                             "composition": {"type": "object",
                                             "description": "structured Art Director Spec (headline, subline, cta, steps, comparison_rows, props, typography, palette, fix)"},
                             "no_people": {"type": "boolean",
                                           "description": "true on subject-only/product/graphic frames to exclude human cues and presenter moodboards"},
                             "include_moodboard": {"type": "boolean",
                                                   "description": "override whether Board style moodboard pictures attach to this image item"},
                             "reuse_from": REUSE_ITEM,
                             "model": {"type": "string"}}},
    # One clip, made by a video model from its shots. It carries speech only where it says words
    # (`says`), on a model whose record makes a clip with its own sound.
    "video": {"type": "object", "additionalProperties": False, "required": ["id", "job", "seconds", "shape", "resolution", "shots"],
              "properties": {"id": _ITEM_ID, "job": {"type": "string"},
                             "seconds": {"type": "integer", "minimum": 1, "description": "the length of the clip in whole seconds"},
                             "language": {"type": "string", "minLength": 2},
                             "audio_source": {"type": "string", "minLength": 1,
                                              "description": "Account WAV or MP3 performance reference for a supporting video model"},
                             "speakers": {"type": "array", "minItems": 1, "items": {"type": "string", "pattern": ASSET_ID},
                                          "description": "the Cast members who say the words, in the order in which they begin: each one's "
                                                         "Voice Sample goes along as how the voice sounds, and the words come from `says`"},
                             "describe": {"type": "string", "minLength": 3, "description": DESCRIBED},
                             "shape": {"type": "string", "pattern": "[1-9][0-9]?:[1-9][0-9]?", "form": "a ratio, such as 16:9",
                                       "description": "the ratio of the clip, such as 16:9"},
                             "resolution": {"type": "string", "minLength": 1, "description": "the quality that the model renders, such as 720p"},
                             "shots": {"type": "array", "minItems": 1, "description": "each shot of the clip, in order", "items": {
                                 "type": "object", "additionalProperties": False, "required": ["seconds", "seen"],
                                 "properties": {"seconds": {"type": "number", "minimum": 0.5, "description": "how long the shot lasts, in seconds"},
                                                "seen": {"type": "string", "minLength": 1,
                                                         "description": "what is in the frame and what happens. It names an asset and never describes it"},
                                                "camera": {"type": "string", "minLength": 1, "description": "how the camera moves, such as slow push in"},
                                                "scale": {"type": "string", "minLength": 1,
                                                          "description": "framing scale, such as ews, ws, ms, cu, or macro"},
                                                "lighting": {"type": "string", "minLength": 1,
                                                             "description": "light quality, direction, and temperature for this shot"},
                                                "sound": {"type": "string", "minLength": 1,
                                                          "description": "diegetic foley and location ambience heard in this shot"}}}},
                             "joins": {"type": "array", "items": VIDEO_JOIN,
                                       "description": "ordered visual and audio transitions between consecutive shots"},
                             "audio_mode": {"type": "string", "enum": list(VIDEO_AUDIO_MODES),
                                            "description": "audio intent for the clip: native (diegetic foley only), silent, or speech"},
                             "to_camera": {"type": "boolean",
                                           "description": "whether spoken dialogue is delivered directly to camera (false = in-scene dialogue preserving diegetic ambience)"},
                             "continuity_ref": {"type": "string", "minLength": 1,
                                                "description": "optional prior video item id or cross-clip continuity note"},
                             "assets": _NAMES,   # ids of the board's assets, in the order in which their sheets are bound
                             "element_refs": _ELEMENT_REFS,
                             "frame": {"type": "string", "pattern": f"{ITEM_ID}|{PHOTO}",
                                       "form": "the id of an image item of this plan, or the path of a photo in the account's "
                                               "folder, such as `inbox/bay.jpg`",
                                       "description": "the picture that the clip starts on: a picked image item of this plan, or "
                                                      "a photo of the account's own"},
                             "end_frame": {"type": "string", "pattern": f"{ITEM_ID}|{PHOTO}",
                                           "form": "the id of an image item of this plan, or the path of a photo in the account's "
                                                   "folder, such as `inbox/finished.jpg`",
                                           "description": "optional ending keyframe that the clip lands on (First+Last Frame animation)"},
                             "says": {"type": "string", "minLength": 1,
                                      "description": "the exact words that the person in the frame says to the camera, in one take"},
                             "delivery": {"type": "string", "minLength": 1,
                                          "description": "how the words are said, such as warm and quick"},
                             "dialect": {"type": "string",
                                         "description": "dialect of the spoken words, such as ijekavian. Leave it out to "
                                                        "inherit the Account's dialect when the language is of its family; "
                                                        "an empty string turns the dialect off"},
                             "continuous": {"type": "boolean",
                                            "description": "true to render all shot beats as one continuous uncut take"},
                             "direction": {"type": "object",
                                           "description": "declarative directing axes resolved from the model's Prompt Profile"},
                             "include_moodboard": {"type": "boolean",
                                                   "description": "override whether Board style moodboard pictures attach to this video item"},
                             "motion_guide": MOTION_GUIDE,
                             "reuse_from": REUSE_ITEM,
                             "model": {"type": "string"}}},
    "presenter": {"type": "object", "additionalProperties": False, "required": ["id", "job"],
                  "properties": {"id": _ITEM_ID, "job": {"type": "string"},
                                 "asset": {"type": "string", "pattern": ASSET_ID,
                                           "description": "approved Cast asset id (single-frame portrait) to animate"},
                                 "frame": {"type": "string", "pattern": ITEM_ID, "form": "the id of an image item of this plan",
                                           "description": "earlier picked image item of this plan to animate"},
                                 "reference_video": {"type": "string", "minLength": 1,
                                                     "description": "earlier video item id or workspace-relative video file (>= 2 s)"},
                                 "motion_guide": MOTION_GUIDE,
                                 "audio_ref": {"type": "string", "pattern": ITEM_ID,
                                               "form": "the id of an earlier voice or video item of this plan",
                                               "description": "earlier voice item of this plan driving speech and gestures"},
                                 "audio_source": {"type": "string", "minLength": 1,
                                                  "description": "workspace-relative path to a local audio file driving speech"},
                                 "motion_prompt": {"type": "string", "minLength": 1,
                                                   "description": "acting, posture, expression, and gesture direction"},
                                 "expressiveness": {"type": "string", "enum": ["low", "default", "high", "less"],
                                                    "description": "gesture and facial expressiveness intensity"},
                                 "dialect": {"type": "string",
                                             "description": "dialect of the speech that the take performs; an empty "
                                                            "string turns the Account's dialect off for this item"},
                                 "resolution": {"type": "string", "minLength": 1,
                                                "description": "output video quality (e.g. 1080p or 2k)"},
                                 "shape": {"type": "string", "pattern": "[1-9][0-9]?:[1-9][0-9]?", "form": "a ratio, such as 9:16",
                                           "description": "optional target aspect ratio, such as 9:16 or 16:9"},
                                 "seconds": {"type": "number", "minimum": 1,
                                             "description": "speech duration estimate for a pending audio_ref. The measured audio_source sets the actual duration."},
                                 "tight_cut": {"type": "boolean",
                                               "description": "true to trim dead pauses from the voice WAV before lip-sync"},
                                 "pause_max_s": {"type": "number", "minimum": 0.05, "maximum": 2.0,
                                                 "description": "maximum pause kept when tight_cut trims voice before lip-sync"},
                                 "takes": {"type": "integer", "minimum": 1, "maximum": MOST_TAKES,
                                           "description": f"how many presenter takes are made, 1 to {MOST_TAKES}"},
                                 "pick": {"type": "boolean",
                                          "description": "true when a person picks one take before downstream items run"},
                                 "direction": {"type": "object",
                                               "description": "declarative directing axes resolved from the model's Prompt Profile"},
                                 "reuse_from": REUSE_ITEM,
                                 "model": {"type": "string"}}},
    "panel": {"type": "object", "additionalProperties": False, "required": ["id", "job"],
              "properties": {"id": _ITEM_ID, "job": {"type": "string"},
                             "refs": _NAMES,     # the items whose pictures the panel shows
                             "layout": {"type": "string", "minLength": 1,
                                        "description": "the layout of the kit that says where the panel's parts stand"},
                             "assets": _NAMES,   # ids of the board's exact files that the panel places, such as its logo
                             "logo_placement": {"type": "string", "enum": ["auto", "top-center", "top-right", "top-left", "bottom-center", "bottom-right", "bottom-left"],
                                                "description": "target slot (corner or centered top/bottom header) for pixel-true code logo compositing on layout-less native panels"},
                             "logo_max_width_pct": {"type": "number", "minimum": 0.05, "maximum": 0.40,
                                                    "description": "optional max logo width share (0.05..0.40) for native code compositing"},
                             "logo_pill_bg": {"type": "string", "pattern": "#[0-9a-fA-F]{6}",
                                              "description": "optional hex fill color when native code compositing draws a contrast pill"},
                             "shade_width": {"type": "number", "minimum": 0, "maximum": 100,
                                             "description": "optional text-side shade width override (0..1 ratio or 0..100 percent)"},
                             "theme": {"type": "string", "enum": ["dark", "light"],
                                       "description": "optional surface theme polarity override (`dark` or `light`) for Kit HTML layouts"},
                             "words": {"type": "array", "items": {
                                 "type": "object", "additionalProperties": False, "required": ["as", "text"],
                                 "properties": {"as": {"type": "string", "minLength": 1, "description": "the role of the line, such as headline"},
                                                "text": {"type": "string", "minLength": 1, "description": "the exact words"}}}}}},
}
NATIVE_AUDIO = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "enabled": {"type": "boolean"},
        "gain_db": {"type": "number", "minimum": -60, "maximum": 24},
        "crossfade_s": {"type": "number", "minimum": 0, "maximum": 5},
        "duck_under_voice_db": {"type": "number", "minimum": -60, "maximum": 0},
        "highpass_hz": {"type": "number", "minimum": 0, "maximum": 2000},
    },
}
MUSIC_CUE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["file"],
    "properties": {
        "file": {"type": "string", "minLength": 1},
        "from_s": {"type": "number", "minimum": 0},
        "at_s": {"type": "number", "minimum": 0},
        "land_lift_at_s": {"type": "number", "minimum": 0},
        "land_end_at_s": {"type": "number", "minimum": 0},
        "duration_s": {"type": "number", "minimum": 0.01},
        "gain_db": {"type": "number", "minimum": -60, "maximum": 24},
        "fade_in_s": {"type": "number", "minimum": 0, "maximum": 30},
        "fade_out_s": {"type": "number", "minimum": 0, "maximum": 30},
    },
}
MIX_AUTOMATION_STEMS = ("music", "native", "voice", "sfx")
MIX_AUTOMATION = {
    "type": "object",
    "additionalProperties": False,
    "required": ["stem", "start_s", "end_s", "gain_db"],
    "properties": {
        "stem": {"type": "string", "enum": list(MIX_AUTOMATION_STEMS)},
        "start_s": {"type": "number", "minimum": 0},
        "end_s": {"type": "number", "minimum": 0},
        "attack_s": {"type": "number", "minimum": 0, "maximum": 30},
        "release_s": {"type": "number", "minimum": 0, "maximum": 30},
        "gain_db": {"type": "number", "minimum": -60, "maximum": 24},
        "reason": {"type": "string", "minLength": 1},
    },
}
SFX_ENTRY = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "kind": {"type": "string", "minLength": 1},
        "file": {"type": "string", "minLength": 1},
        "at": {"type": "number", "minimum": 0},
        "at_s": {"type": "number", "minimum": 0},
        "hit_at": {"type": "number", "minimum": 0},
        "hit_moment": {"type": "string", "minLength": 1},
        "hit_s": {"type": "number", "minimum": 0},
        "at_moment": {"type": "string", "minLength": 1},
        "during_selection": {"type": "string", "minLength": 1},
        "offset_s": {"type": "number"},
        "end_s": {"type": "number", "minimum": 0.01},
        "fade_out_s": {"type": "number", "minimum": 0},
        "max_duration_s": {"type": "number", "minimum": 0.01},
        "duration_s": {"type": "number", "minimum": 0.01},
        "gain_db": {"type": "number", "minimum": -60, "maximum": 24},
    },
}
VISUAL_AUDIO_PROPERTIES = {
    "audio_gain_db": {"type": "number", "minimum": -60, "maximum": 24},
    "audio_mute": {"type": "boolean"},
    "audio_pre_s": {"type": "number", "minimum": 0},
    "audio_post_s": {"type": "number", "minimum": 0},
}
ANCHOR_WINDOW_PROPERTIES = {
    "during_selection": {"type": "string", "minLength": 1},
    "at_moment": {"type": "string", "minLength": 1},
    "offset_s": {"type": "number"},
    "pad_start_s": {"type": "number", "minimum": 0},
    "pad_end_s": {"type": "number", "minimum": 0},
}
# Everything that `edit.audio` listens to, with what it does. Any other name changes nothing, and `plan check` says so.
AUDIO_SETTINGS = {
    "voice_file": "the recording that speaks", "speech_file": "its transcript", "music_file": "one piece of music from the first second",
    "music_cues": "music from a second on: {file, from_s, at_s, land_lift_at_s, land_end_at_s, duration_s, gain_db, fade_in_s, fade_out_s}",
    "music_in_s": "how long the music fades in", "music_duck_db": "how far the music goes down under a voice",
    "mix_automation": "a part louder or quieter for some seconds: {stem, start_s, end_s, gain_db}",
    "mix_file": "a finished mix, used as it is", "sfx": "sounds, each at its second", "native_audio": "the sound of the clips",
    "tight_cut": "cuts the pauses out", "pause_max_s": "the longest pause that stays", "keep_takes": "which take of a line stays",
    "target_lufs": "how loud the film is", "lra": "how far quiet and loud may lie apart",
    "linear_master": "one gain for the whole film", "hook_end_s": "where the opening ends",
    "align_drop": "puts the drop of the music on the end of the opening", "clean_voice": "cleans the voice",
}
_EDIT_AUDIO = {
    "type": "object",
    "properties": {
        "native_audio": NATIVE_AUDIO,
        "music_cues": {"type": "array", "items": MUSIC_CUE},
        "mix_automation": {"type": "array", "items": MIX_AUTOMATION},
        "sfx": {"type": "array", "items": SFX_ENTRY},
        "keep_takes": {"type": "array", "items": {"type": "number", "minimum": 0},
                       "description": "a second inside each take that `tight_cut` keeps, where a line was said more than "
                                      "once: seconds of the recording. The last take stays when none is named"},
    },
}
_EDIT_VISUAL = {
    "type": "object",
    "properties": {
        **VISUAL_AUDIO_PROPERTIES,
        **ANCHOR_WINDOW_PROPERTIES,
        "out_s": {"type": "number", "minimum": 0.05},
        "speed": {"type": "number", "minimum": 0.25, "maximum": 4.0},
        "hold_s": {"type": "number", "minimum": 0.0, "maximum": 10.0},
        "drop_last_frame": {"type": "boolean"},
        "sharpen": {},
    },
}
EDIT_TRIM = {
    "type": "object",
    "additionalProperties": False,
    "required": ["source", "in_s", "out_s"],
    "properties": {
        "source": {"type": "string", "minLength": 1},
        "in_s": {"type": "number", "minimum": 0},
        "out_s": {"type": "number", "minimum": 0},
        "crossfade_s": {"type": "number", "minimum": 0, "maximum": 1.0},
    },
}
POST_VARIANT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["channel"],
    "properties": {
        "channel": {"type": "string", "minLength": 1},
        "text": {"type": "string"},
        "thread": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
        "first_comment": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string", "minLength": 1}},
        "alt_text": {"type": "object", "additionalProperties": {"type": "string"}},
        "media_refs": _NAMES,
    },
}
POST_PLAN = {
    "type": "object",
    "additionalProperties": False,
    "required": ["variants"],
    "properties": {
        "source_url": {"type": "string", "minLength": 1},
        "variants": {"type": "array", "minItems": 1, "items": POST_VARIANT},
    },
}
PLAN = {"type": "object", "additionalProperties": False, "required": ["version", "kind", "format", "board", "sizes", "items"],
        "properties": {"version": {"type": "integer", "enum": [PLAN_VERSION], "description": f"the version of the plan's shape: {PLAN_VERSION}"},
                       "kind": {"type": "string", "enum": list(OUTPUTS), "description": "the kind of output"},
                       "format": {"type": "string", "description": "the name of a format of the platform"},
                       "board": {"type": "string", "description": "the id of the board that the output is made from"},
                       "language": {"type": "string", "minLength": 1},
                       "sizes": {"type": "array", "minItems": 1,
                                 "description": "each size of the finished output: the name of a size record, or pixels such as 1080x1350",
                                 "items": {"type": "string", "pattern": SIZE,
                                           "form": "the name of a size record, or a size in pixels such as 1080x1350"}},
                       "models": {"type": "object"},   # a model for a kind of job, where the person chose one
                       "reuse_from": REUSE_PLAN,       # optional cross-Run reuse of verified outputs from the same Account (ADR-0014)
                       "brief": {"type": "object"},    # optional creative brief (goal, awareness_stage, formula, hook_mechanism, share_trigger, hook_rubric, staged_openers, payoff_beat, continuity)
                       "post": POST_PLAN,              # optional accompanying multi-channel social post copy, thread, first_comment, and alt_text (ADR-0015)
                       "edit": {"type": "object",      # optional video assembly spec (script, beats, captions, audio, footage, trims, end_card)
                                "properties": {"script": {"type": "string"},
                                               "audio": _EDIT_AUDIO,
                                               "visuals": {"type": "array", "items": _EDIT_VISUAL},
                                               "trims": {"type": "array", "items": EDIT_TRIM}}},
                       "items": {"type": "array", "minItems": 1, "items": {"type": "object"},
                                 "description": "each thing to make, as an object with `id` and `job`"}}}

RUN_VERSION = 1
_FROM = {"type": "object", "additionalProperties": False, "required": ["item", "style", "assets", "rows"],
         "properties": {"item": _HEX,                      # the digest of the item as the plan held it
                        "style": {"type": "string"},       # the fingerprint of the board's style
                        "assets": {"type": "object"},      # the fingerprint of each asset that the item names
                        "rows": {"type": "array", "items": {"type": "string"}}}}   # the rows whose files went with it
_MADE = {"type": "object", "additionalProperties": False, "required": ["id", "item", "round", "job", "from"],
         "properties": {"id": {"type": "string"}, "item": {"type": "string"}, "round": {"type": "integer", "minimum": 1},
                        "letter": {"type": "string", "pattern": "[a-z]"},   # which take of its round; `a` when it is not there
                        "job": {"type": "string"}, "from": _FROM}}
# A person's pick of one take of an item, bound to the checksum of the file that they saw.
_PICK = {"type": "object", "additionalProperties": False, "required": ["row", "sha256", "said", "how", "by", "at"],
         "properties": {"row": {"type": "string"}, "sha256": _HEX, "said": {"type": "string", "minLength": 1},
                        "how": {"type": "string"}, "by": {"type": "string"}, "at": {"type": "string"}}}
_ESTIMATE = {"type": "object", "additionalProperties": False,
             "required": ["digest", "plan", "board", "total_usd", "to_pay_usd", "rows", "leaves"],
             "properties": {"digest": {"type": "string"}, "plan": _HEX, "board": {"type": "object"},
                            "total_usd": {"type": "number"}, "to_pay_usd": {"type": "number"},
                            "saved_usd": {"type": "number"},
                            "reused_items": {"type": "array", "items": {"type": "object"}},
                            "rows": {"type": "array", "items": {"type": "object"}},
                            "leaves": {"type": "array", "items": {"type": "object"}},
                            "note": {"type": "string"}}}   # how the prices are known and which balance pays
# The record of one finished file, which `edit build` writes: what it is, the engine that drew it
# with its version, the fonts that were set, and what `verify` needs to measure it.
_OUTPUT = {"type": "object", "additionalProperties": False,
           "required": ["id", "panel", "size", "file", "sha256", "bytes", "width", "height", "engine", "version", "fonts",
                        "layout", "picture", "logo", "measure", "from", "at"],
           "properties": {"id": {"type": "string"}, "panel": {"type": "string"}, "size": {"type": "string"},
                          "file": {"type": "string"}, "sha256": _HEX, "bytes": {"type": "integer"},   # measured from the file
                          "width": {}, "height": {},
                          "engine": {"type": "string"}, "version": {"type": "string"},   # the engine that drew it
                          "fonts": {"type": "array", "items": {   # each font that was set, and the font it stands for when it replaced one
                              "type": "object", "required": ["font", "family", "file", "sha256", "as"],
                              "properties": {"font": {"type": "string"}, "family": {"type": "string"}, "file": {"type": "string"},
                                             "sha256": _HEX, "as": {"type": "string"}, "stands_for": {"type": "string"}}}},
                          "layout": {},      # the layout of the kit, or None for a picture alone
                          "picture": {},     # the manifest row under the words, or None while no picture is made
                          "logo": {},        # the exact file that was placed: the asset, its file and its checksum; or None
                          "measure": {"type": "object", "required": ["file", "sha256", "slots"],   # the measured still, and the flat colour of each slot in it
                                      "properties": {"file": {"type": "string"}, "sha256": _HEX, "slots": {"type": "object"}}},
                          "from": _HEX,      # the digest of everything that the file was built from
                          "at": {"type": "string"}}}
_VIDEO_OUTPUT = {"type": "object", "additionalProperties": False,
                 "required": ["id", "size", "file", "sha256", "bytes", "width", "height", "duration_s", "fps",
                              "engine", "version", "reason", "fallback", "timeline", "from", "at"],
                 "properties": {"id": {"type": "string"}, "size": {"type": "string"},
                                "file": {"type": "string"}, "sha256": _HEX, "bytes": {"type": "integer"},
                                "width": {}, "height": {}, "duration_s": {"type": "number"}, "fps": {"type": "number"},
                                "engine": {"type": "string"}, "version": {"type": "string"},
                                "reason": {"type": "string"}, "fallback": {"type": "boolean"},
                                "timeline": {"type": "string"}, "episode": {"type": "string"},
                                "chapters_txt": {"type": "string"}, "chapters": {"type": "integer", "minimum": 1},
                                "audio_mix": {"type": "object"},
                                "words": {"type": "object"},   # what the engine read of the words on the page (`renderer.check_words`)
                                "drawing": _HEX,   # what its picture was drawn from: the same again needs only a new sound
                                "changed": {"type": "string"},   # when the person changed the film after this file was made (`core/changes.py`)
                                "made_of": {"type": "string"},                           # what the film was made of (`outputs.made_of`), so an old one is known
                                "from": _HEX, "at": {"type": "string"}}}
_RUN_APPROVAL = {
    "type": "object",
    "additionalProperties": False,
    "required": ["plan", "board", "ceiling_usd", "said", "by", "at"],
    "properties": {
        "plan": _HEX,
        "board": {"type": "object"},
        "estimate": {"type": "string"},
        "explicit_ceiling": {"type": "boolean"},
        "how": {"type": "string", "enum": ["told", "auto"]},   # a person said it, or the threshold of the Account did
        "picks": {"type": "object"},
        "ceiling_usd": {"type": "number", "minimum": 0},
        # what the yes let out besides money: an edited plan that lets out more needs another yes
        "lets_out": {"type": "object", "additionalProperties": False, "required": ["providers", "files"],
                     "properties": {"providers": {"type": "array", "items": {"type": "string"}},
                                    "workspaces": {"type": "array", "items": {"type": "string"}},   # which ones may pay
                                    "files": {"type": "array", "items": {
                                        "type": "object", "additionalProperties": False, "required": ["file", "sha256", "to"],
                                        "properties": {"file": {"type": "string"}, "sha256": _HEX, "to": {"type": "string"}}}}}},
        # each estimate that was paid, oldest first; `carried` when an earlier yes covered it
        "chain": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["estimate", "plan", "projected_usd", "carried", "at"],
            "properties": {"estimate": {"type": "string"}, "plan": _HEX, "projected_usd": {"type": "number"},
                           "carried": {"type": "boolean"}, "at": {"type": "string"}}}},
        "said": {"type": "string", "minLength": 1},
        "by": {"type": "string"},
        "at": {"type": "string"},
    },
}
_POST_BUNDLE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["id", "file", "sha256", "combined_sha256", "preview", "from", "at"],
    "properties": {
        "id": {"type": "string"},
        "file": {"type": "string"},
        "sha256": _HEX,
        "combined_sha256": _HEX,
        "preview": {"type": "string"},
        "pdf": {},
        "pdf_sha256": {},
        "from": _HEX,
        "at": {"type": "string"},
    },
}
RUN = {"type": "object", "additionalProperties": False, "required": ["version", "id", "estimate", "takes", "by", "at"],
       "properties": {"version": {"type": "integer"}, "id": {"type": "string", "pattern": RUN_ID},
                      "estimate": _ESTIMATE,                           # of the plan as it was checked last
                      "approval": _RUN_APPROVAL,                       # the last yes, and what it still covers
                      "takes": {"type": "array", "items": _MADE},      # bookkeeping: each take that a yes asked for
                      "picks": {"type": "object", "additionalProperties": _PICK},   # the person's pick of each item that asks for one
                      "outputs": {"type": "array", "items": _OUTPUT},  # each finished static file as it was built last
                      "post_bundle": _POST_BUNDLE,                     # canonical Publish Bundle (`out/post.json` + `out/preview.html` + optional `out/carousel.pdf`)
                      "video_outputs": {"type": "array", "items": _VIDEO_OUTPUT},  # each rendered video output as built last
                      "film": {"type": "object", "additionalProperties": False, "required": ["slug", "version", "sha256"],   # the Starter Film that this Run is,
                               "properties": {"slug": {"type": "string"}, "version": {"type": "string"}, "sha256": _HEX,       # or that it was made from: `run`
                                              "run": {"type": "string", "pattern": RUN_ID}, "given": {"type": "object"}}},     # holds it, and `given` is the person's
                      "by": {"type": "string"}, "at": {"type": "string"}}}

MANIFEST_VERSION = 1
_ROW = {"type": "object", "additionalProperties": False,
        "required": ["id", "item", "job", "source", "file", "sha256", "bytes", "width", "height", "model", "usd", "record",
                     "from", "at"],
        "properties": {"id": {"type": "string"}, "item": {"type": "string"}, "job": {"type": "string", "enum": list(JOBS)},
                       "source": {"type": "string", "enum": ["generated", "reused", "derived"]},   # a model made it, reused, or deterministically derived
                       "reused_from": {"type": "object", "additionalProperties": False, "required": ["run", "row", "sha256"],
                                       "properties": {"run": {"type": "string", "pattern": RUN_ID},
                                                      "row": {"type": "string"}, "sha256": _HEX}},
                       "file": {"type": "string"}, "sha256": _HEX, "bytes": {"type": "integer"},   # measured from the file
                       "width": {}, "height": {},            # measured too; empty for a kind of file that nobody measures yet
                       "seconds": {"type": "number"},        # the measured length of a clip
                       "shots_measured": {"type": "array", "items": {"type": "array", "items": {"type": "number"}}},
                       "contact_sheets": {"type": "array", "items": {"type": "string"}},
                       "eye_audit": {"type": "object"},
                       "safe_framing": {"type": "object"},
                       "letterbox": {"type": "object"},
                       "caption_face_collision": {"type": "object"},
                       "music_analysis": {"type": "object"},
                       "flf_qa": {"type": "object"},
                       "crop_box": {"type": "object"},
                       "model": {"type": "string"}, "usd": {"type": "number"},
                       "record": {"type": "string"},         # the record of the job that made it, which keeps the request as sent
                       "from": _FROM, "at": {"type": "string"}}}
MANIFEST = {"type": "object", "additionalProperties": False, "required": ["version", "rows"],
            "properties": {"version": {"type": "integer"}, "rows": {"type": "array", "items": _ROW}}}


VERIFY_VERSION = 1
# The measured rows of a static output, in the order of a report: its pixels, its type, its safe box, its exact file,
# whether it is the file that was built, and whether the raw picture under its words is the one of its row.
CHECKS = ("size", "type", "safe", "logo", "built", "picture")
OPTIONAL_STATIC_CHECKS = ("face",)   # emitted on static outputs when YuNet detects >=1 face
FILM_CHECKS = ("size", "length", "whole", "audio", "black", "flash", "words", "eyes", "captions", "stage", "filesize")   # the measured rows of a finished video
CRITIC_CHECKS = ("critic_visual", "critic_speech", "critic_sound", "critic_static")   # blocking Pre-Verdict Critic rows
_MEASURED = {"type": "object", "additionalProperties": False, "required": ["check", "output", "status", "got", "limit", "fix"],
             "properties": {"check": {"type": "string", "enum": list(dict.fromkeys(CHECKS + OPTIONAL_STATIC_CHECKS + FILM_CHECKS + CRITIC_CHECKS))}, "output": {"type": "string"},
                            "status": {"type": "string", "enum": ["ok", "fail"]}, "got": {}, "limit": {}, "fix": {"type": "string"}}}
# A report of `verify`. Its status is `fail` (a measured row or blocking critic check failed) or `ready` (a person can
# look), and never a word that reads as "good".
VERIFY = {"type": "object", "additionalProperties": False, "required": ["version", "status", "rows", "look", "outputs", "usd", "at"],
          "properties": {"version": {"type": "integer"}, "status": {"type": "string", "enum": ["fail", "ready"]},
                         "rows": {"type": "array", "items": _MEASURED},
                         "look": {"type": "array", "items": {"type": "object"}},   # what a person looks at
                         "outputs": {"type": "object"},   # the checksum of each file as it was measured
                         "usd": {"type": "number"}, "at": {"type": "string"},
                         "critic": {"type": "object"},
                         "reference_parity": {"type": "object"}}}

DRAWING_VERSION = 1
DRAWINGS = ("drawing", "done", "failed")
# The drawing of a run's finished files, which outlives the call that asked for it (`core/draw.py`): when it was
# asked for and taken up, and once it ends what it built, its warnings and the files it wrote, or the errors that
# stopped it. `answered` is set once a call has given that end as its answer.
DRAWING = {"type": "object", "additionalProperties": False, "required": ["version", "state", "asked", "taken", "at"],
           "properties": {"version": {"type": "integer"}, "state": {"type": "string", "enum": list(DRAWINGS)},
                          "kind": {"type": "string", "enum": list(OUTPUTS)},
                          "requested_engine": {"type": "string"},
                          "plan_digest": {"type": "string"},
                          "asked": {"type": "string"}, "taken": {"type": "string"},   # empty while no worker has taken it up
                          "built": {"type": "array", "items": {"type": "string"}},
                          "warnings": {"type": "array", "items": {"type": "string"}},
                          "files": {"type": "array", "items": {"type": "string"}},
                          "errors": {"type": "array", "items": {"type": "object"}},
                          "engine": {"type": "object"},
                          "timeline": {"type": "string"},
                          "episode": {"type": "string"},
                          "chapters_txt": {"type": "string"},
                          "chapters_rendered": {"type": "array", "items": {"type": "string"}},
                          "chapters_cached": {"type": "array", "items": {"type": "string"}},
                          "video_outputs": {"type": "array", "items": _VIDEO_OUTPUT},
                          "previous": {"type": "array", "items": {"type": "string"}},   # the films that made room for the new ones
                          "same_picture": {"type": "array", "items": {"type": "string"}},   # the films that kept their picture and got a new sound
                          "answered": {"type": "boolean"}, "at": {"type": "string"}}}

VERDICT_VERSION = 1
VERDICTS = ("accepted", "rejected")
RATINGS = ("good", "bad")
_RATING = {"type": "object", "additionalProperties": False, "required": ["part", "rating"],
           "properties": {"part": {"type": "string", "minLength": 1}, "rating": {"type": "string", "enum": list(RATINGS)},
                          "said": {"type": "string"}}}
# What a person said about one finished file, in their own words, bound to the checksum of the
# file that they saw. A run keeps every verdict: an output that is built again keeps its history.
# `judge` names who judged, as the one who records it was told; `by` is the workspace's user who
# recorded it. On a laptop every verdict has one `by`, so two judges differ only by `judge`.
_VERDICT = {"type": "object", "additionalProperties": False,
            "required": ["output", "file", "seen", "status", "said", "ratings", "how", "by", "at"],
            "properties": {"output": {"type": "string"}, "file": {"type": "string"}, "seen": _HEX,
                           "status": {"type": "string", "enum": list(VERDICTS)}, "said": {"type": "string", "minLength": 1},
                           "ratings": {"type": "array", "items": _RATING},
                           "edited_text": {"type": "string"},
                           "edit_signals": {"type": "array", "items": {"type": "object"}},
                           "how": {"type": "string"}, "judge": {"type": "string", "minLength": 1},
                           "by": {"type": "string"}, "at": {"type": "string"}}}
VERDICT = {"type": "object", "additionalProperties": False, "required": ["version", "verdicts"],
           "properties": {"version": {"type": "integer"}, "verdicts": {"type": "array", "items": _VERDICT}}}


def run_ids(ws: Workspace) -> list[str]:
    """Every run of the workspace, by its id."""
    return sorted(p.parent.name for p in ws.path("runs").glob("*/run.json"))


def plan_file(ws: Workspace, run_id: str) -> Path:
    return ws.path("runs", run_id, "plan.json")


def run_file(ws: Workspace, run_id: str) -> Path:
    return ws.path("runs", run_id, "run.json")


def manifest_file(ws: Workspace, run_id: str) -> Path:
    return ws.path("runs", run_id, "manifest.json")


def out_folder(ws: Workspace, run_id: str) -> Path:
    """Where the finished files of a run lie."""
    return ws.path("runs", run_id, "out")


def edit_folder(ws: Workspace, run_id: str) -> Path:
    """What `edit` keeps beside the finished files: the measured still of each."""
    return ws.path("runs", run_id, "edit")


def drawing_file(ws: Workspace, run_id: str) -> Path:
    return ws.path("runs", run_id, "edit", "drawing.json")


def drawing(ws: Workspace, run_id: str) -> dict | None:
    """The record of the last drawing of a run's finished files, checked, or None when none was asked for."""
    path = drawing_file(ws, run_id)
    return _stored(ws, path, DRAWING, DRAWING_VERSION, "the record of a drawing") if path.is_file() else None


def save_drawing(ws: Workspace, run_id: str, data: dict) -> Path:
    if (errors := shape.faults(data, DRAWING, what="drawing.json")):
        raise ValueError(f"refusing to write the record of a drawing that fails its check: {errors}")
    return ws.write_json(drawing_file(ws, run_id), data)


def verify_file(ws: Workspace, run_id: str) -> Path:
    return ws.path("runs", run_id, "verify.json")


def verdict_file(ws: Workspace, run_id: str) -> Path:
    return ws.path("runs", run_id, "verdict.json")


def _stored(ws: Workspace, path: Path, schema: dict, version: int, what: str) -> dict:
    """One stored file of a run, checked: a file that is no JSON object, of another version or
    of another shape is refused, and nothing is built on it."""
    where = ws.rel(path)
    try:
        data = ws.read_json(path)
    except ValueError:
        raise Refused(fault("shape", where, f"{what} is one JSON object", None,
                            "Restore the file from a copy: this version cannot repair it.")) from None
    if not isinstance(data, dict) or data.get("version") != version:
        raise Refused(fault("version", where, f"this version of the core reads {what} of version {version}",
                            data.get("version") if isinstance(data, dict) else None,
                            "Open the run with the version of the core that wrote it.", allowed=[version]))
    if (errors := shape.faults(data, schema, what=where)):
        raise Refused(*errors)
    return data


def run(ws: Workspace, run_id: str) -> dict:
    """The checked state of one run. A run that is not there is refused."""
    if run_id not in run_ids(ws):
        known = run_ids(ws)
        fix = f"Use one of: {', '.join(known)}." if known else "Check a plan first with `plan_check`: the workspace has no run."
        raise Refused(fault("reference", "run", "`run` is the id of a run of this workspace", run_id, fix, allowed=known))
    data = _stored(ws, run_file(ws, run_id), RUN, RUN_VERSION, "the state of a run")
    if data["id"] != run_id:   # a folder that was copied by hand would pay for the run it came from
        where = ws.rel(run_file(ws, run_id))
        raise Refused(fault("shape", where, "the state of a run names the folder it lies in", data["id"],
                            f"Set `id` in {where} to {run_id}, or remove the copied folder."))
    return data


def plan(ws: Workspace, run_id: str) -> dict:
    """The plan of a run as it lies on disk, in the version that this core reads. Its content
    is checked by the plan check, each time it is used."""
    return _stored(ws, plan_file(ws, run_id), {"type": "object"}, PLAN_VERSION, "a plan")


def manifest(ws: Workspace, run_id: str) -> dict:
    """The checked manifest of a run: empty while nothing is made."""
    path = manifest_file(ws, run_id)
    if not path.is_file():
        return {"version": MANIFEST_VERSION, "rows": []}
    return _stored(ws, path, MANIFEST, MANIFEST_VERSION, "a manifest")


def report(ws: Workspace, run_id: str) -> dict | None:
    """The last report of `verify` on a run, checked, or None when it was never measured."""
    path = verify_file(ws, run_id)
    return _stored(ws, path, VERIFY, VERIFY_VERSION, "a report of verify") if path.is_file() else None


def save_report(ws: Workspace, run_id: str, data: dict) -> Path:
    if (errors := shape.faults(data, VERIFY, what="verify.json")):
        raise ValueError(f"refusing to write a report that fails its check: {errors}")
    return ws.write_json(verify_file(ws, run_id), data)


def verdicts(ws: Workspace, run_id: str) -> dict:
    """The checked verdicts of a run: empty while no person has judged it."""
    path = verdict_file(ws, run_id)
    if not path.is_file():
        return {"version": VERDICT_VERSION, "verdicts": []}
    return _stored(ws, path, VERDICT, VERDICT_VERSION, "the verdicts of a run")


def save_verdicts(ws: Workspace, run_id: str, data: dict) -> Path:
    if (errors := shape.faults(data, VERDICT, what="verdict.json")):
        raise ValueError(f"refusing to write verdicts that fail their check: {errors}")
    return ws.write_json(verdict_file(ws, run_id), data)


def save_plan(ws: Workspace, run_id: str, data: dict) -> Path:
    """Write a plan whole, as it passed its check. The core is the one writer of this file."""
    return ws.write_json(plan_file(ws, run_id), data)


def save_run(ws: Workspace, data: dict) -> Path:
    if (errors := shape.faults(data, RUN, what="run.json")):
        raise ValueError(f"refusing to write the state of a run that fails its check: {errors}")
    return ws.write_json(run_file(ws, data["id"]), data)


def save_manifest(ws: Workspace, run_id: str, data: dict) -> Path:
    if (errors := shape.faults(data, MANIFEST, what="manifest.json")):
        raise ValueError(f"refusing to write a manifest that fails its check: {errors}")
    return ws.write_json(manifest_file(ws, run_id), data)
