"""Accounts: the vertical channel/brand/client unit inside a Workspace (ADR-0001).

Hierarchy: Workspace -> Account -> Board -> Run.

Each Account lives under `accounts/<account_id>/` inside its Workspace and owns:
- `account.json` (identity, language, presenter_mode, voice strategy, optional external brand_id,
  budget guardrails including `auto_approve_under` defaulting to 0.0)
- `ACCOUNT.md` (bounded declarative Memory managed by `core/memory.py`)
- `memory.sqlite` (FTS5 episodic recall index managed by `core/memory.py`)
- `boards/<board_id>/` (Style/Manner/Playbook forks and Cast)
- `runs/<run_id>/` (outputs produced for this Account)
"""
from __future__ import annotations

import math
from pathlib import Path

from core import shape, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

ACCOUNT_VERSION = 1
ACCOUNT_ID = r"a_[0-9a-f]{8}"
PRESENTER_MODES = ("real_person", "virtual_figure", "faceless_narrator", "footage_only")
VOICE_STRATEGIES = ("native", "narrator", "cloned", "none")

_VOICE = {
    "type": "object",
    "additionalProperties": False,
    "required": ["strategy"],
    "properties": {
        "strategy": {"type": "string", "enum": list(VOICE_STRATEGIES)},
        "voice_id": {"type": "string", "minLength": 1},
        "notes": {"type": "string"},
    },
}

_COLOUR = {"type": "string", "pattern": "#[0-9a-f]{6}"}
BRAND = {     # what a person confirmed of their brand (`core/brand.py`): every new Board and film of the Account wears it
    "type": "object",
    "additionalProperties": False,
    "required": ["accent", "ink", "paper", "theme", "said", "by", "at"],
    "properties": {
        "accent": _COLOUR, "ink": _COLOUR, "paper": _COLOUR,            # as on a Board: `ink` is the dark one and `paper` the light one
        "theme": {"type": "string", "enum": ["dark", "light"]},         # the ground of the brand's own page
        "font": {"type": "string"}, "theirs": {"type": "string"}, "weight": {"type": "integer"},   # our font, and the one of the brand that it stands for
        "logo": {"type": "object", "additionalProperties": False, "required": ["file", "sha256", "on", "shape"],
                 "properties": {"file": {"type": "string"}, "drawing": {"type": "string"}, "sha256": {"type": "string"}, "on": _COLOUR, "shape": {"type": "number"}, "tile": {"type": "boolean"}, "letters_set_here": {"type": "boolean"}}},
        "url": {"type": "string"}, "name": {"type": "string"},          # the website, and how it calls itself
        "said": {"type": "string"}, "by": {"type": "string"}, "at": {"type": "string"},
    },
}

ACCOUNT = {
    "type": "object",
    "additionalProperties": False,
    "required": ["version", "id", "name", "language", "presenter_mode", "auto_approve_under", "by", "at"],
    "properties": {
        "version": {"type": "integer", "enum": [ACCOUNT_VERSION]},
        "id": {"type": "string", "pattern": ACCOUNT_ID},
        "name": {"type": "string", "minLength": 1},
        "language": {"type": "string", "minLength": 2},
        "dialect": {"type": "string", "minLength": 1},
        "presenter_mode": {"type": "string", "enum": list(PRESENTER_MODES)},
        "voice": _VOICE,
        "audience": {"type": "string"},
        "brand_id": {"type": "string", "minLength": 1},
        "brand": BRAND,
        "default_board": {"type": "string", "pattern": r"b_[0-9a-f]{8}"},
        "auto_approve_under": {"type": "number", "minimum": 0},
        "budget_ceiling": {"type": "number", "minimum": 0},
        "save_to_library": {"type": "boolean"},   # false: finished films stay on this computer until a person asks (`core/keep.py`)
        "by": {"type": "string"},
        "at": {"type": "string"},
    },
}


def scope(account_id: str) -> str:
    return f"accounts/{account_id}"


def account_file(ws: Workspace, account_id: str) -> Path:
    return ws.top.path("accounts", account_id, "account.json")


def ids(ws: Workspace) -> list[str]:
    """Every account id inside this Workspace, sorted."""
    root = ws.top.path("accounts")
    if not root.exists():
        return []
    return sorted(p.parent.name for p in root.glob("*/account.json"))


def _finite_non_negative(value, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise Refused(fault("shape", field, f"`{field}` is a finite non-negative number", value,
                            f"Set `{field}` to 0 or a positive number (never NaN or infinity)."))
    return float(value)


def get(ws: Workspace, account_id: str) -> dict:
    """Read and validate one Account. Refuses missing or malformed accounts."""
    top = ws.top
    known = ids(top)
    if account_id not in known:
        fix = f"Use one of: {', '.join(known)}." if known else "Create an account first: this workspace has none."
        raise Refused(fault("reference", "account", "`account` is the id of an account in this workspace",
                            account_id, fix, allowed=known))
    path = account_file(top, account_id)
    where = top.rel(path)
    try:
        record = top.read_json(path)
    except ValueError:
        raise Refused(fault("shape", where, "an account file is one JSON object", None,
                            "Restore the file from backup: this version cannot repair it.")) from None
    if not isinstance(record, dict) or record.get("version") != ACCOUNT_VERSION:
        got = record.get("version") if isinstance(record, dict) else None
        raise Refused(fault("version", where, f"this version reads account version {ACCOUNT_VERSION}", got,
                            "Open the workspace with the version that wrote it.", allowed=[ACCOUNT_VERSION]))
    if (errors := shape.faults(record, ACCOUNT, what=where)):
        raise Refused(*errors)
    if record["id"] != account_id:
        raise Refused(fault("shape", where, "an account file names the folder it lies in", record["id"],
                            f"Set `id` in {where} to {account_id}."))
    return record


def save(ws: Workspace, record: dict) -> Path:
    if (errors := shape.faults(record, ACCOUNT, what="account.json")):
        raise ValueError(f"refusing to write invalid account.json: {errors}")
    return ws.top.write_json(account_file(ws.top, record["id"]), record)


def create(
    ws: Workspace,
    *,
    name: str,
    language: str = "en",
    dialect: str | None = None,
    presenter_mode: str = "faceless_narrator",
    voice: dict | None = None,
    audience: str | None = None,
    brand_id: str | None = None,
    auto_approve_under: float = 0.0,
    budget_ceiling: float | None = None,
) -> tuple[dict, Path]:
    """Create a new Account in `ws` with isolated directory structure."""
    top = ws.top
    clean_name = name.strip()
    if not clean_name:
        raise Refused(fault("shape", "name", "an account has a non-empty name", name, "Give the account a name."))
    clean_lang = language.strip().lower()
    if len(clean_lang) < 2:
        raise Refused(fault("shape", "language", "language is a code of at least two letters", language,
                            "Provide a language code such as `en`, `sr`, or `es`."))
    if presenter_mode not in PRESENTER_MODES:
        raise Refused(fault("shape", "presenter_mode", "presenter_mode is one of the supported modes", presenter_mode,
                            f"Use one of: {', '.join(PRESENTER_MODES)}.", allowed=list(PRESENTER_MODES)))
    threshold = _finite_non_negative(auto_approve_under, "auto_approve_under")
    ceiling = _finite_non_negative(budget_ceiling, "budget_ceiling") if budget_ceiling is not None else None

    if voice is not None:
        if (v_errors := shape.faults(voice, _VOICE, what="voice")):
            raise Refused(*v_errors)

    account_id = top.mint("accounts", "a")
    at, by = workspace.now(), top.who()["user"]
    record: dict = {
        "version": ACCOUNT_VERSION,
        "id": account_id,
        "name": clean_name,
        "language": clean_lang,
        "presenter_mode": presenter_mode,
        "auto_approve_under": threshold,
        "by": by,
        "at": at,
    }
    if dialect is not None and str(dialect).strip():
        record["dialect"] = str(dialect).strip()
    if voice is not None:
        record["voice"] = voice
    if audience is not None and audience.strip():
        record["audience"] = audience.strip()
    if brand_id is not None and str(brand_id).strip():
        record["brand_id"] = str(brand_id).strip()
    if ceiling is not None:
        record["budget_ceiling"] = ceiling

    path = save(top, record)
    # Prepare isolated account subdirectories
    acc_ws = top.for_account(account_id)
    for sub in ("boards", "runs", "cast"):
        acc_ws.path(sub).mkdir(parents=True, exist_ok=True)
    return record, path


def update(ws: Workspace, account_id: str, **changes) -> tuple[dict, Path]:
    """Update mutable settings on an existing Account under its lease."""
    top = ws.top
    get(top, account_id)
    with top.lease(scope(account_id)):
        record = get(top, account_id)
        updated = dict(record)
        if "name" in changes and changes["name"] is not None:
            clean = str(changes["name"]).strip()
            if not clean:
                raise Refused(fault("shape", "name", "name must not be empty", changes["name"], "Provide a non-empty name."))
            updated["name"] = clean
        if "language" in changes and changes["language"] is not None:
            clean_lang = str(changes["language"]).strip().lower()
            if len(clean_lang) < 2:
                raise Refused(fault("shape", "language", "language is a code of at least two letters",
                                    changes["language"], "Provide a language code such as `en` or `sr`."))
            updated["language"] = clean_lang
        if "dialect" in changes:
            if changes["dialect"] is None or not str(changes["dialect"]).strip():
                updated.pop("dialect", None)
            else:
                updated["dialect"] = str(changes["dialect"]).strip()
        if "presenter_mode" in changes and changes["presenter_mode"] is not None:
            mode = changes["presenter_mode"]
            if mode not in PRESENTER_MODES:
                raise Refused(fault("shape", "presenter_mode", "presenter_mode is one of the supported modes",
                                    mode, f"Use one of: {', '.join(PRESENTER_MODES)}.", allowed=list(PRESENTER_MODES)))
            updated["presenter_mode"] = mode
        if "voice" in changes:
            if changes["voice"] is None:
                updated.pop("voice", None)
            else:
                if (v_errors := shape.faults(changes["voice"], _VOICE, what="voice")):
                    raise Refused(*v_errors)
                updated["voice"] = changes["voice"]
        if "audience" in changes:
            if changes["audience"] is None or not str(changes["audience"]).strip():
                updated.pop("audience", None)
            else:
                updated["audience"] = str(changes["audience"]).strip()
        if "brand_id" in changes:
            if changes["brand_id"] is None or not str(changes["brand_id"]).strip():
                updated.pop("brand_id", None)
            else:
                updated["brand_id"] = str(changes["brand_id"]).strip()
        if "default_board" in changes:
            if changes["default_board"] is None:
                updated.pop("default_board", None)
            else:
                updated["default_board"] = str(changes["default_board"])
        if "auto_approve_under" in changes and changes["auto_approve_under"] is not None:
            updated["auto_approve_under"] = _finite_non_negative(changes["auto_approve_under"], "auto_approve_under")
        if "budget_ceiling" in changes:
            if changes["budget_ceiling"] is None:
                updated.pop("budget_ceiling", None)
            else:
                updated["budget_ceiling"] = _finite_non_negative(changes["budget_ceiling"], "budget_ceiling")
        if "brand" in changes:
            updated["brand"] = changes["brand"]
        if "save_to_library" in changes:
            updated["save_to_library"] = changes["save_to_library"]
        if (errors := shape.faults(updated, ACCOUNT, what="account.json")):
            raise Refused(*errors)
        path = save(top, updated)
    return updated, path


def board_ids(ws: Workspace, account_id: str) -> list[str]:
    """Every board id belonging to `account_id`."""
    acc_ws = ws.top.for_account(account_id)
    boards_dir = acc_ws.path("boards")
    if not boards_dir.exists():
        return []
    return sorted(p.parent.name for p in boards_dir.glob("*/board.json"))


def run_ids(ws: Workspace, account_id: str) -> list[str]:
    """Every run id belonging to `account_id`."""
    acc_ws = ws.top.for_account(account_id)
    runs_dir = acc_ws.path("runs")
    if not runs_dir.exists():
        return []
    return sorted(p.parent.name for p in runs_dir.glob("*/run.json"))


def list_all(ws: Workspace) -> list[dict]:
    """Compact index of all Accounts in the Workspace (for progressive disclosure)."""
    top = ws.top
    out = []
    for account_id in ids(top):
        rec = get(top, account_id)
        out.append({
            "id": rec["id"],
            "name": rec["name"],
            "language": rec["language"],
            "presenter_mode": rec["presenter_mode"],
            "default_board": rec.get("default_board"),
            "boards": len(board_ids(top, account_id)),
            "runs": len(run_ids(top, account_id)),
        })
    return out
