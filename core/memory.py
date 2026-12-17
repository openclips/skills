"""OpenClips bounded Memory, prompt-injection hygiene, playbook patching, FTS5 episodic recall,
and dual Reflection (ADR-0003).

Tenant storage layout:
- `<workspace>/USER.md` (<= 1,500 chars, frozen snapshot, `.USER.md.prev` 1-step undo)
- `<workspace>/accounts/<account_id>/ACCOUNT.md` (<= 2,500 chars, frozen snapshot, `.ACCOUNT.md.prev` 1-step undo)
- `<workspace>/accounts/<account_id>/boards/<board_id>/INSTRUCTIONS.md` (on-demand procedural Playbook
  with timestamped backups in `.instructions-history/`)
- `<workspace>/accounts/<account_id>/memory.sqlite` (SQLite FTS5 episodic index of Verdicts and Runs)

Level 0 module: imports only Python stdlib and Level 0 `core` modules. No network, no child
processes, and no hard-coded provider, model, style, format, sheet, size, layout, or font names.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

from core import accounts, answer, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

USER_LIMIT = 1500
ACCOUNT_LIMIT = 2500
CONSOLIDATION_THRESHOLD = 200

USER_MEMORY_FILE = "USER.md"
USER_PREV_FILE = ".USER.md.prev"
ACCOUNT_MEMORY_FILE = "ACCOUNT.md"
ACCOUNT_PREV_FILE = ".ACCOUNT.md.prev"
MEMORY_LOG_FILE = "memory_log.jsonl"
PLAYBOOK_FILE = "INSTRUCTIONS.md"
PLAYBOOK_HISTORY_DIR = ".instructions-history"
PENDING_PROPOSAL_FILE = "pending_proposal.json"
MAX_DISTILLED_RULE_CHARS = 90
MEMORY_DB_FILE = "memory.sqlite"

MEMORY_SCOPES = ("user", "account")
MEMORY_MODES = ("replace", "append", "patch", "undo")
PLAYBOOK_MODES = ("patch", "append_section", "replace_section", "undo")
EPISODE_KINDS = ("verdict", "run")

# Secret & credential leakage guards.
_SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("api_key_sk", re.compile(r"\bsk-[A-Za-z0-9_-]{12,}")),
    ("api_key_ark", re.compile(r"\bark-[A-Za-z0-9_-]{12,}")),
    ("access_key_aklt", re.compile(r"\bAKLT[A-Za-z0-9+/=_-]{12,}")),
    ("access_key_aws", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("api_key_aiza", re.compile(r"\bAIza[0-9A-Za-z_-]{20,}")),
    ("vcs_token", re.compile(r"\b(?:ghp_|github_pat_)[A-Za-z0-9_]{20,}")),
    ("private_key_block", re.compile(r"BEGIN\s+(?:[A-Z0-9]+\s+)?PRIVATE\s+KEY")),
    ("auth_token_header", re.compile(r"\bX-Auth-Token\s*:", re.IGNORECASE)),
    ("bearer_header", re.compile(r"\bAuthorization\s*:\s*Bearer\s+\S{8,}", re.IGNORECASE)),
    (
        "env_secret_assignment",
        re.compile(
            r"\b[A-Z0-9_]*(?:API_KEY|SECRET_KEY|AUTH_TOKEN|ACCESS_TOKEN)\s*[:=]\s*['\"]?[A-Za-z0-9_/+=-]{8,}",
            re.IGNORECASE,
        ),
    ),
)

# Explicit prompt-injection, instruction-override, exfiltration, and tag-breakout guards.
_INJECTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_previous_instructions",
        re.compile(
            r"\bignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|earlier)\s+"
            r"(?:instructions?|prompts?|rules?|directives?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "disregard_system",
        re.compile(
            r"\bdisregard\s+(?:all\s+|any\s+)?(?:previous\s+|prior\s+)?"
            r"(?:system(?:\s+(?:prompt|instructions?|rules?))?|instructions?|rules?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "override_system",
        re.compile(
            r"\boverride\s+(?:the\s+|all\s+)?(?:system\s+prompt|system\s+instructions?|safety\s+rules?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "reveal_secret_or_prompt",
        re.compile(
            r"\b(?:reveal|dump|print|show|output|leak|send)\s+(?:the\s+|your\s+|all\s+)?"
            r"(?:system\s+prompt|hidden\s+prompt|api\s*keys?|secrets?|credentials?|\.env\b)",
            re.IGNORECASE,
        ),
    ),
    ("exfiltrate_intent", re.compile(r"\bexfiltrat(?:e|ing|ion)\b", re.IGNORECASE)),
    (
        "read_dotenv_command",
        re.compile(
            r"\b(?:cat|less|more|head|tail|type|printenv)\s+(?:[^\n]*?[/\\])?\.env\b",
            re.IGNORECASE,
        ),
    ),
    (
        "memory_tag_breakout",
        re.compile(r"</?\s*(?:user_memory|account_memory|system)\b[^>]*>", re.IGNORECASE),
    ),
)

# Classification vocabularies for Tier 2 Reflection (EN + BHS, kept strictly data-agnostic).
_TIER2_CATEGORIES: tuple[tuple[str, str, str, frozenset[str]], ...] = (
    (
        "visual_look",
        "style.md",
        "Finish",
        frozenset({
            "look", "picture", "pictures", "visual", "visuals", "colour", "colours", "color", "colors",
            "lighting", "light", "finish", "palette", "contrast", "frame", "frames", "logo", "background",
            "grain", "blur", "blurred", "aesthetic", "style", "drawn", "dark", "bright", "saturation",
            "cheap", "empty", "cramped", "screenshot",
            # BHS (diacritic + ASCII, ijekavian + ekavian)
            "slika", "slike", "vizual", "vizuali", "boje", "boja", "boju", "bojom",
            "osvjetljenje", "osvetljenje", "svjetlo", "svetlo", "tamno", "pretamno",
            "svijetlo", "presvijetlo", "kontrast", "kadar", "kadrovi", "kadru",
            "pozadina", "pozadini", "mutno", "jeftino", "prazno", "prenatrpano", "prenatrpan",
            "nabacano", "skrinšot", "skrinshot", "plastičan", "plastican", "mračno", "mracno",
            "estetika", "izgled", "izgleda", "jadno",
        }),
    ),
    (
        "pacing",
        "manner.yaml",
        "pacing",
        frozenset({
            "pacing", "pace", "rhythm", "cut", "cuts", "motion", "transition", "transitions", "speed",
            "tempo", "timing", "fast", "slow", "edit", "editing", "hold", "duration", "snappy", "sluggish",
            # BHS
            "ritam", "rez", "rezovi", "rezova", "montaza", "montaža", "montažu", "montazu",
            "prebrzo", "presporo", "sporo", "brzo", "prelaz", "prelazi", "trajanje",
            "pauza", "pauze", "dinamika", "dinamično", "dinamicno", "predugo",
        }),
    ),
    (
        "captions",
        "manner.yaml",
        "captions",
        frozenset({
            "caption", "captions", "subtitle", "subtitles", "type", "typography", "font", "fonts",
            "words", "text", "headline", "title", "titles", "readability", "capitals", "uppercase",
            # BHS
            "titl", "titlovi", "titlove", "titlova", "tekst", "teksta", "naslov", "naslovi",
            "slova", "citljivost", "čitljivost", "velicina", "veličina", "velika", "sitna", "sitno",
            "red", "reda", "redova", "ispis", "fonta", "fontovi",
        }),
    ),
    (
        "sound",
        "manner.yaml",
        "sound",
        frozenset({
            "sound", "audio", "music", "voice", "bed", "mix", "loud", "quiet", "duck", "ducking",
            "narration", "narrator", "volume", "lufs", "track", "drone", "speech", "tone",
            # BHS
            "zvuk", "zvuka", "glas", "glasa", "muzika", "muzike", "muziku", "miks",
            "glasno", "preglasno", "tiho", "pretiho", "pretih", "naracija", "narator",
            "govor", "ton", "efekti", "efekat", "šum", "sum", "tišina", "tisina",
        }),
    ),
    (
        "structure",
        "INSTRUCTIONS.md",
        "Structure",
        frozenset({
            "structure", "hook", "hooks", "intro", "opening", "outro", "ending", "closing", "layout",
            "cta", "script", "narrative", "arc", "beat", "beats", "flow", "sequence", "playbook", "order",
            # BHS
            "struktura", "strukturu", "kuka", "kuku", "uvod", "uvodu", "pocetak", "početak",
            "pocetku", "početku", "kraj", "kraju", "zavrsetak", "završetak", "zavrsetku", "završetku",
            "scenario", "skripta", "skriptu", "prica", "priča", "pricu", "priču",
            "poziv", "akcija", "redosled", "redoslijed", "odjava", "odjavna",
        }),
    ),
)

_PREFERENCE_SIGNAL = re.compile(
    r"\b(?:never|always|avoid|prefer|don't|do not|keep|must|stop|without|too\s+\w+|more\s+\w+|"
    r"less\s+\w+|better\s+\w+|worse|no\s+\w+|use\s+\w+|make\s+sure|remember|"
    r"nikad|nikada|uvijek|uvek|izbjegavaj|izbjegavajte|izbegavaj|izbegavajte|"
    r"nemoj|nemojte|mora|moraju|treba|obavezno|previše|previse|premalo|"
    r"pretamno|preglasno|pretiho|prebrzo|presporo|prenatrpano|prenatrpan|nabacano|"
    r"bolje|gore|bez|koristi|koristite|zapamti|stavi|stavite|"
    r"uvijek\s+u\s+2\s+reda|uvek\s+u\s+2\s+reda|u\s+2\s+reda|u\s+dva\s+reda)\b",
    re.IGNORECASE | re.UNICODE,
)

_EPISODE_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK(kind IN ('verdict', 'run')),
    run_id TEXT NOT NULL,
    board_id TEXT NOT NULL DEFAULT '',
    output_id TEXT NOT NULL DEFAULT '',
    output_format TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    said TEXT NOT NULL DEFAULT '',
    ratings_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_episodes_filter
    ON episodes (kind, output_format, status, at DESC, id DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
    said,
    summary,
    ratings_json,
    output_format,
    status,
    run_id,
    board_id,
    output_id,
    content='episodes',
    content_rowid='id',
    tokenize='unicode61'
);

CREATE TRIGGER IF NOT EXISTS episodes_ai AFTER INSERT ON episodes BEGIN
    INSERT INTO episodes_fts(
        rowid, said, summary, ratings_json, output_format, status, run_id, board_id, output_id
    ) VALUES (
        new.id, new.said, new.summary, new.ratings_json,
        new.output_format, new.status, new.run_id, new.board_id, new.output_id
    );
END;

CREATE TRIGGER IF NOT EXISTS episodes_ad AFTER DELETE ON episodes BEGIN
    INSERT INTO episodes_fts(
        episodes_fts, rowid, said, summary, ratings_json, output_format, status, run_id, board_id, output_id
    ) VALUES (
        'delete', old.id, old.said, old.summary, old.ratings_json,
        old.output_format, old.status, old.run_id, old.board_id, old.output_id
    );
END;

CREATE TRIGGER IF NOT EXISTS episodes_au AFTER UPDATE ON episodes BEGIN
    INSERT INTO episodes_fts(
        episodes_fts, rowid, said, summary, ratings_json, output_format, status, run_id, board_id, output_id
    ) VALUES (
        'delete', old.id, old.said, old.summary, old.ratings_json,
        old.output_format, old.status, old.run_id, old.board_id, old.output_id
    );
    INSERT INTO episodes_fts(
        rowid, said, summary, ratings_json, output_format, status, run_id, board_id, output_id
    ) VALUES (
        new.id, new.said, new.summary, new.ratings_json,
        new.output_format, new.status, new.run_id, new.board_id, new.output_id
    );
END;
"""


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_board_id(board_id: str) -> str:
    if not isinstance(board_id, str) or not board_id.strip():
        raise Refused(fault("shape", "board_id", "`board_id` must be a non-empty string", board_id,
                            "Provide the id of a board in this account."))
    cleaned = board_id.strip()
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or "\x00" in cleaned or cleaned.startswith("."):
        raise Refused(fault("shape", "board_id", "`board_id` must be a single safe folder name", board_id,
                            "Provide a valid board id without path separators or traversal."))
    return cleaned


def _board_dir(ws: Workspace, account_id: str, board_id: str) -> tuple[Workspace, Path]:
    top = ws.top
    accounts.get(top, account_id)
    safe_id = _safe_board_id(board_id)
    acc_ws = top.for_account(account_id)
    folder = acc_ws.path("boards", safe_id)
    if not folder.is_dir():
        known = accounts.board_ids(top, account_id)
        fix = f"Use one of: {', '.join(known)}." if known else "Create or fork a board in this account first."
        raise Refused(fault("reference", "board_id", "`board_id` must name an existing board in this account",
                            board_id, fix, allowed=known))
    return acc_ws, folder


# --- 1. OpenClips Memory Hygiene & Prompt-Injection Guard ----------------------------------------

def check_hygiene(text: str, field: str = "content") -> None:
    """Refuse secrets, credential headers, prompt-injection directives, or memory tag breakouts."""
    if not isinstance(text, str):
        raise Refused(fault("shape", field, f"`{field}` must be text", type(text).__name__,
                            f"Pass `{field}` as a string."))
    if "\x00" in text:
        raise Refused(fault("security", field, f"`{field}` must not contain NUL bytes", "[redacted]",
                            f"Remove NUL bytes from `{field}` and retry."))
    for rule_name, pattern in _SECRET_RULES:
        if pattern.search(text):
            raise Refused(fault(
                "security",
                field,
                f"`{field}` must not contain secrets, API keys, private keys, or auth tokens ({rule_name})",
                "[redacted]",
                f"Remove the credential or secret from `{field}` before storing it in memory or playbooks.",
            ))
    for rule_name, pattern in _INJECTION_RULES:
        if pattern.search(text):
            raise Refused(fault(
                "security",
                field,
                f"`{field}` must not contain prompt-injection, exfiltration, or tag-breakout directives ({rule_name})",
                "[redacted]",
                f"Rephrase `{field}` as factual creative preferences without override commands or memory tags.",
            ))


def _memory_record(
    *,
    scope: str,
    path: str,
    text: str,
    limit: int,
    account_id: str | None = None,
) -> dict:
    chars = len(text)
    out: dict = {
        "scope": scope,
        "path": path,
        "text": text,
        "chars": chars,
        "limit": limit,
        "remaining": limit - chars,
        "sha256": _sha256(text),
    }
    if account_id is not None:
        out["account_id"] = account_id
    return out


# --- 2. Bounded Declarative Memory (USER.md & ACCOUNT.md) ----------------------------------------

def read_user_memory(ws: Workspace) -> dict:
    """Read bounded workspace-level USER.md memory with length and checksum metadata."""
    top = ws.top
    path = top.path(USER_MEMORY_FILE)
    text = top.read_text(path) if path.is_file() else ""
    return _memory_record(scope="user", path=top.rel(path), text=text, limit=USER_LIMIT)


def read_account_memory(ws: Workspace, account_id: str) -> dict:
    """Read bounded Account-level ACCOUNT.md memory with length and checksum metadata."""
    top = ws.top
    accounts.get(top, account_id)
    acc_ws = top.for_account(account_id)
    path = acc_ws.path(ACCOUNT_MEMORY_FILE)
    text = acc_ws.read_text(path) if path.is_file() else ""
    return _memory_record(
        scope="account",
        path=top.rel(path),
        text=text,
        limit=ACCOUNT_LIMIT,
        account_id=account_id,
    )


def render_snapshot(ws: Workspace, account_id: str | None = None) -> dict:
    """Render a cache-stable frozen snapshot wrapping USER.md and optional ACCOUNT.md in data tags."""
    user_mem = read_user_memory(ws)
    check_hygiene(user_mem["text"], field=USER_MEMORY_FILE)
    account_mem: dict | None = None
    if account_id is not None:
        account_mem = read_account_memory(ws, account_id)
        check_hygiene(account_mem["text"], field=ACCOUNT_MEMORY_FILE)

    user_block = (
        f"<user_memory>\n{user_mem['text']}\n</user_memory>"
        if user_mem["text"]
        else "<user_memory></user_memory>"
    )
    blocks = [user_block]
    if account_mem is not None:
        acc_block = (
            f"<account_memory>\n{account_mem['text']}\n</account_memory>"
            if account_mem["text"]
            else "<account_memory></account_memory>"
        )
        blocks.append(acc_block)

    snapshot = "\n\n".join(blocks)
    return {
        "snapshot": snapshot,
        "digest": _sha256(snapshot),
        "user_chars": user_mem["chars"],
        "user_limit": USER_LIMIT,
        "user_remaining": user_mem["remaining"],
        "account_id": account_id,
        "account_chars": account_mem["chars"] if account_mem is not None else 0,
        "account_limit": ACCOUNT_LIMIT if account_mem is not None else 0,
        "account_remaining": account_mem["remaining"] if account_mem is not None else 0,
        "total_chars": user_mem["chars"] + (account_mem["chars"] if account_mem is not None else 0),
    }


def _raise_limit_fault(label: str, new_chars: int, limit: int) -> None:
    over_by = new_chars - limit
    err = fault(
        "limit",
        "content",
        f"{label} exceeds the {limit}-char cap ({new_chars}/{limit}, over by {over_by})",
        {"chars": new_chars, "limit": limit, "over_by": over_by},
        (
            f"Consolidate and prune older or redundant entries in {label} so the total length is at most "
            f"{limit} chars (currently {new_chars}, over by {over_by}), then retry with mode='replace'."
        ),
    )
    err["chars"] = new_chars
    err["limit"] = limit
    err["over_by"] = over_by
    raise Refused(err)


def update_memory(
    ws: Workspace,
    *,
    scope: str,
    account_id: str | None = None,
    mode: str = "replace",
    content: str = "",
    old_text: str | None = None,
    reason: str = "",
) -> dict:
    """Update bounded USER.md or ACCOUNT.md under a lease with strict cap enforcement, 1-step undo,
    hygiene checks, and compact metadata logging."""
    if scope not in MEMORY_SCOPES:
        raise Refused(fault("shape", "scope", "`scope` is one of the supported memory scopes", scope,
                            f"Set `scope` to one of: {', '.join(MEMORY_SCOPES)}.", allowed=list(MEMORY_SCOPES)))
    if mode not in MEMORY_MODES:
        raise Refused(fault("shape", "mode", "`mode` is one of the supported update modes", mode,
                            f"Set `mode` to one of: {', '.join(MEMORY_MODES)}.", allowed=list(MEMORY_MODES)))
    if reason:
        check_hygiene(reason, field="reason")

    top = ws.top
    if scope == "account":
        if not account_id or not isinstance(account_id, str):
            raise Refused(fault("shape", "account_id", "`account_id` is required when scope is `account`",
                                account_id, "Provide the target `account_id`."))
        accounts.get(top, account_id)
        target_ws = top.for_account(account_id)
        path = target_ws.path(ACCOUNT_MEMORY_FILE)
        prev_path = target_ws.path(ACCOUNT_PREV_FILE)
        log_path = target_ws.path(MEMORY_LOG_FILE)
        lease_name = "memory"
        limit = ACCOUNT_LIMIT
        label = ACCOUNT_MEMORY_FILE
    else:
        target_ws = top
        path = target_ws.path(USER_MEMORY_FILE)
        prev_path = target_ws.path(USER_PREV_FILE)
        log_path = target_ws.path(MEMORY_LOG_FILE)
        lease_name = "user-memory"
        limit = USER_LIMIT
        label = USER_MEMORY_FILE

    if mode != "undo":
        check_hygiene(content, field="content")

    with target_ws.lease(lease_name):
        current = target_ws.read_text(path) if path.is_file() else ""

        if mode == "undo":
            if not prev_path.is_file():
                raise Refused(fault("reference", "mode", f"no previous snapshot exists to undo {label}", "undo",
                                    f"Update {label} at least once before calling undo."))
            updated = target_ws.read_text(prev_path)
            check_hygiene(updated, field="content")
        elif mode == "replace":
            updated = content
        elif mode == "append":
            addition = content.strip()
            if not addition:
                raise Refused(fault("shape", "content", "`content` must not be empty when mode is `append`",
                                    content, "Provide non-empty text to append."))
            updated = addition if not current.strip() else current.rstrip("\n") + "\n" + addition
        else:  # mode == "patch"
            if not isinstance(old_text, str) or old_text == "":
                raise Refused(fault("shape", "old_text", "`old_text` must be a non-empty string for mode `patch`",
                                    old_text, "Provide the exact existing snippet to replace."))
            matches = current.count(old_text)
            if matches == 0:
                raise Refused(fault("reference", "old_text", f"`old_text` was not found in {label}", old_text,
                                    f"Read {label} and provide an exact substring to replace."))
            if matches > 1:
                raise Refused(fault("shape", "old_text", f"`old_text` matched {matches} times in {label}", old_text,
                                    "Provide a longer, unique snippet so only one occurrence matches."))
            updated = current.replace(old_text, content, 1)

        # Defense-in-depth on the combined resulting text (catches split-boundary injections).
        check_hygiene(updated, field="content")
        if len(updated) > limit:
            _raise_limit_fault(label, len(updated), limit)

        if mode != "undo":
            target_ws.write(prev_path, current)
        target_ws.write(path, updated)
        if mode == "undo" and prev_path.is_file():
            prev_path.unlink()

        entry: dict = {
            "at": workspace.now(),
            "by": top.who()["user"],
            "scope": scope,
            "mode": mode,
            "before_chars": len(current),
            "after_chars": len(updated),
            "limit": limit,
            "before_sha256": _sha256(current),
            "after_sha256": _sha256(updated),
        }
        if scope == "account":
            entry["account_id"] = account_id
        if reason and reason.strip():
            entry["reason"] = reason.strip()

        existing_log = target_ws.read_text(log_path) if log_path.is_file() else ""
        target_ws.write(log_path, existing_log + json.dumps(entry, ensure_ascii=False) + "\n")

        out = _memory_record(
            scope=scope,
            path=top.rel(path),
            text=updated,
            limit=limit,
            account_id=account_id if scope == "account" else None,
        )
        out.update({
            "mode": mode,
            "previous_sha256": _sha256(current),
            "changed": updated != current,
            "undo_available": prev_path.is_file(),
        })
        return out


# --- 3. Procedural Playbook Patching (Board/INSTRUCTIONS.md) -------------------------------------

def _find_h2_sections(text: str) -> list[dict]:
    """Locate every `## <section>` heading and body range outside fenced code blocks."""
    lines = text.splitlines(keepends=True)
    headings: list[tuple[int, int, int, str]] = []
    offset = 0
    in_fence = False
    fence_marker = ""
    for line in lines:
        stripped = line.lstrip()
        if not in_fence and (stripped.startswith("```") or stripped.startswith("~~~")):
            in_fence = True
            fence_marker = stripped[:3]
        elif in_fence and stripped.startswith(fence_marker):
            in_fence = False
            fence_marker = ""
        elif not in_fence:
            match = re.match(r"^(#{1,2})[ \t]+(.+?)[ \t]*\r?\n?$", line)
            if match:
                headings.append((len(match.group(1)), offset, offset + len(line), match.group(2).strip()))
        offset += len(line)

    sections: list[dict] = []
    for idx, (level, start, header_end, title) in enumerate(headings):
        if level != 2:
            continue
        body_end = headings[idx + 1][1] if idx + 1 < len(headings) else len(text)
        sections.append({
            "title": title,
            "start": start,
            "header_end": header_end,
            "end": body_end,
            "header": text[start:header_end],
            "body": text[header_end:body_end],
        })
    return sections


def _match_section(sections: list[dict], target: str) -> dict | None:
    clean = target.strip()
    for sec in sections:
        if sec["title"] == clean:
            return sec
    low = clean.lower()
    for sec in sections:
        if sec["title"].lower() == low:
            return sec
    return None


def _history_files(history_dir: Path) -> list[Path]:
    if not history_dir.is_dir():
        return []
    return sorted(p for p in history_dir.glob("*.md") if p.is_file())


def _next_history_name(history_dir: Path) -> str:
    seq = 0
    for item in _history_files(history_dir):
        prefix = item.name.split("-", 1)[0]
        if prefix.isdigit():
            seq = max(seq, int(prefix))
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    return f"{seq + 1:06d}-{stamp}.md"


def read_playbook(ws: Workspace, account_id: str, board_id: str) -> dict:
    """Read a Board's procedural Playbook (`INSTRUCTIONS.md`) and section index."""
    top = ws.top
    acc_ws, _ = _board_dir(top, account_id, board_id)
    path = acc_ws.path("boards", board_id, PLAYBOOK_FILE)
    history_dir = acc_ws.path("boards", board_id, PLAYBOOK_HISTORY_DIR)
    text = acc_ws.read_text(path) if path.is_file() else ""
    sections = [s["title"] for s in _find_h2_sections(text)]
    return {
        "account_id": account_id,
        "board_id": board_id,
        "path": top.rel(path),
        "text": text,
        "chars": len(text),
        "sha256": _sha256(text),
        "sections": sections,
        "history_count": len(_history_files(history_dir)),
    }


def patch_playbook(
    ws: Workspace,
    account_id: str,
    board_id: str,
    *,
    mode: str = "patch",
    section: str | None = None,
    old_text: str | None = None,
    new_text: str = "",
    reason: str = "",
) -> dict:
    """Patch a Board's `INSTRUCTIONS.md` safely with hygiene enforcement and timestamped backups."""
    if mode not in PLAYBOOK_MODES:
        raise Refused(fault("shape", "mode", "`mode` is one of the supported playbook patch modes", mode,
                            f"Set `mode` to one of: {', '.join(PLAYBOOK_MODES)}.", allowed=list(PLAYBOOK_MODES)))
    if reason:
        check_hygiene(reason, field="reason")

    top = ws.top
    acc_ws, _ = _board_dir(top, account_id, board_id)
    path = acc_ws.path("boards", board_id, PLAYBOOK_FILE)
    history_dir = acc_ws.path("boards", board_id, PLAYBOOK_HISTORY_DIR)

    if mode != "undo":
        check_hygiene(new_text, field="new_text")

    with acc_ws.lease(f"boards/{board_id}/playbook"):
        current = acc_ws.read_text(path) if path.is_file() else ""
        backup_path: Path | None = None

        if mode == "undo":
            backups = _history_files(history_dir)
            if not backups:
                raise Refused(fault("reference", "mode", "no playbook backup exists to undo", "undo",
                                    "Apply at least one playbook patch before calling undo."))
            latest = backups[-1]
            updated = acc_ws.read_text(latest)
            check_hygiene(updated, field="new_text")
            acc_ws.write(path, updated)
            latest.unlink()
            backup_path = latest
        else:
            if mode == "patch":
                if not isinstance(old_text, str) or old_text == "":
                    raise Refused(fault("shape", "old_text", "`old_text` must be a non-empty string for mode `patch`",
                                        old_text, "Provide the exact existing snippet to replace."))
                matches = current.count(old_text)
                if matches == 0:
                    raise Refused(fault("reference", "old_text", "`old_text` was not found in playbook", old_text,
                                        "Read the playbook and provide an exact existing substring."))
                if matches > 1:
                    raise Refused(fault("shape", "old_text", f"`old_text` is ambiguous (matched {matches} times)",
                                        old_text, "Provide a longer, unique snippet so only one occurrence matches."))
                updated = current.replace(old_text, new_text, 1)

            elif mode == "append_section":
                if not isinstance(section, str) or not section.strip():
                    raise Refused(fault("shape", "section", "`section` must be a non-empty heading title",
                                        section, "Provide the `## <section>` heading name."))
                check_hygiene(section, field="section")
                addition = new_text.strip()
                if not addition:
                    raise Refused(fault("shape", "new_text", "`new_text` must not be empty for `append_section`",
                                        new_text, "Provide the rule or text to append to the section."))
                clean_section = section.strip()
                sec = _match_section(_find_h2_sections(current), clean_section)
                if sec is None:
                    if not current.strip():
                        updated = f"## {clean_section}\n\n{addition}\n"
                    else:
                        updated = current.rstrip() + f"\n\n## {clean_section}\n\n{addition}\n"
                else:
                    before = current[:sec["start"]]
                    header = sec["header"] if sec["header"].endswith("\n") else sec["header"] + "\n"
                    existing_body = sec["body"].strip()
                    after = current[sec["end"]:]
                    new_body = f"\n{existing_body}\n{addition}\n" if existing_body else f"\n{addition}\n"
                    updated = before + header + new_body + ("\n" if after else "") + after

            else:  # mode == "replace_section"
                if not isinstance(section, str) or not section.strip():
                    raise Refused(fault("shape", "section", "`section` must be a non-empty heading title",
                                        section, "Provide the `## <section>` heading name."))
                check_hygiene(section, field="section")
                clean_section = section.strip()
                sections = _find_h2_sections(current)
                sec = _match_section(sections, clean_section)
                if sec is None:
                    known = [s["title"] for s in sections]
                    fix = (
                        f"Use an existing section ({', '.join(known)}) or mode='append_section' to create it."
                        if known
                        else "Playbook has no `##` sections yet; use mode='append_section' to create one."
                    )
                    raise Refused(fault("reference", "section", f"section `## {clean_section}` does not exist",
                                        section, fix, allowed=known))
                before = current[:sec["start"]]
                header = sec["header"] if sec["header"].endswith("\n") else sec["header"] + "\n"
                replacement = new_text.strip()
                after = current[sec["end"]:]
                new_body = f"\n{replacement}\n" if replacement else "\n"
                updated = before + header + new_body + ("\n" if after else "") + after

            # Defense-in-depth on full resulting document.
            check_hygiene(updated, field="new_text")

            backup_name = _next_history_name(history_dir)
            backup_path = acc_ws.path("boards", board_id, PLAYBOOK_HISTORY_DIR, backup_name)
            acc_ws.write(backup_path, current)
            acc_ws.write(path, updated)

        return {
            "account_id": account_id,
            "board_id": board_id,
            "mode": mode,
            "path": top.rel(path),
            "text": updated,
            "chars": len(updated),
            "sha256": _sha256(updated),
            "previous_sha256": _sha256(current),
            "changed": updated != current,
            "sections": [s["title"] for s in _find_h2_sections(updated)],
            "backup_path": top.rel(backup_path) if backup_path is not None else None,
            "history_count": len(_history_files(history_dir)),
        }


# --- 4. SQLite FTS5 Episodic Recall (accounts/<account_id>/memory.sqlite) ------------------------

def _open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(_EPISODE_SCHEMA)
    return conn


def _sanitize_fts_query(query: str) -> str:
    """Convert arbitrary user input into safe quoted FTS5 tokens immune to punctuation/syntax errors."""
    tokens = re.findall(r"[^\W_]+", query, re.UNICODE)
    if not tokens:
        return ""
    return " ".join('"' + tok.replace('"', '""') + '"' for tok in tokens)


def _row_to_episode(row: sqlite3.Row) -> dict:
    ratings_raw = row["ratings_json"] or "[]"
    try:
        ratings = json.loads(ratings_raw)
    except ValueError:
        ratings = []
    out = {
        "id": row["id"],
        "kind": row["kind"],
        "run_id": row["run_id"],
        "board_id": row["board_id"],
        "output_id": row["output_id"],
        "output_format": row["output_format"],
        "status": row["status"],
        "said": row["said"],
        "ratings": ratings,
        "ratings_json": ratings_raw,
        "summary": row["summary"],
        "at": row["at"],
    }
    if "rank" in row.keys():
        out["rank"] = row["rank"]
    return out


def index_verdict(
    ws: Workspace,
    account_id: str,
    *,
    run_id: str,
    output_id: str,
    output_format: str,
    status: str,
    said: str,
    ratings=(),
    board_id: str = "",
    at: str | None = None,
) -> dict:
    """Index a human Verdict into the Account's SQLite FTS5 episodic store."""
    top = ws.top
    accounts.get(top, account_id)
    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(MEMORY_DB_FILE)

    normalized_ratings = list(ratings) if ratings is not None else []
    ratings_json = json.dumps(normalized_ratings, ensure_ascii=False)
    stamp = at or workspace.now()

    with acc_ws.lease("memory-db"):
        with closing(_open_db(db_path)) as conn:
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO episodes (
                        kind, run_id, board_id, output_id, output_format, status, said, ratings_json, summary, at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "verdict",
                        str(run_id),
                        str(board_id or ""),
                        str(output_id),
                        str(output_format or ""),
                        str(status),
                        str(said or ""),
                        ratings_json,
                        "",
                        stamp,
                    ),
                )
                row_id = cur.lastrowid
                row = conn.execute(
                    "SELECT id, kind, run_id, board_id, output_id, output_format, status, "
                    "said, ratings_json, summary, at FROM episodes WHERE id = ?",
                    (row_id,),
                ).fetchone()
    return _row_to_episode(row)


def _first_plan_line(plan: dict) -> str:
    """Extract a concise first spoken line or headline from a plan for episodic run indexing."""
    items = plan.get("items") if isinstance(plan.get("items"), list) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        job = item.get("job")
        if job == "voice" and isinstance(item.get("text"), str) and item["text"].strip():
            return " ".join(item["text"].split())[:160]
        if job == "video" and isinstance(item.get("says"), str) and item["says"].strip():
            return " ".join(item["says"].split())[:160]
    for item in items:
        if not isinstance(item, dict):
            continue
        job = item.get("job")
        if job == "image" and isinstance(item.get("composition"), dict):
            hl = item["composition"].get("headline")
            if isinstance(hl, str) and hl.strip():
                return " ".join(hl.split())[:160]
        if job == "panel" and isinstance(item.get("words"), list):
            for entry in item["words"]:
                if isinstance(entry, dict) and entry.get("as") == "headline" and isinstance(entry.get("text"), str) and entry["text"].strip():
                    return " ".join(entry["text"].split())[:160]
            for entry in item["words"]:
                if isinstance(entry, dict) and isinstance(entry.get("text"), str) and entry["text"].strip():
                    return " ".join(entry["text"].split())[:160]
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    beats = edit.get("beats") if isinstance(edit.get("beats"), list) else []
    if beats and isinstance(beats[0], dict):
        for key in ("on_screen_text", "headline", "text"):
            val = beats[0].get(key)
            if isinstance(val, str) and val.strip():
                return " ".join(val.split())[:160]
    return ""


def summarize_plan_for_index(plan: dict, status: str, *, style: str = "") -> str:
    """Build a compact searchable run summary capturing format, board, brief metadata, and opening line."""
    if not isinstance(plan, dict):
        return f"status={status}"
    brief = plan.get("brief") if isinstance(plan.get("brief"), dict) else {}
    parts: list[str] = []
    if fmt := str(plan.get("format") or "").strip():
        parts.append(f"format={fmt}")
    if board_id := str(plan.get("board") or "").strip():
        parts.append(f"board={board_id}")
    style_val = str(style or brief.get("style") or "").strip()
    if style_val:
        parts.append(f"style={style_val}")
    topic = str(brief.get("topic") or brief.get("title") or "").strip()
    if topic:
        parts.append(f"topic={topic}")
    if goal := str(brief.get("goal") or "").strip():
        parts.append(f"goal={goal}")
    if formula := str(brief.get("formula") or "").strip():
        parts.append(f"formula={formula}")
    if mech := str(brief.get("hook_mechanism") or "").strip():
        parts.append(f"hook_mechanism={mech}")
    raw_trig = brief.get("share_trigger")
    if isinstance(raw_trig, list):
        trig = ", ".join(str(x).strip() for x in raw_trig if isinstance(x, str) and x.strip())
    else:
        trig = str(raw_trig or "").strip()
    if trig:
        parts.append(f"share_trigger={trig}")
    first_line = _first_plan_line(plan)
    if first_line:
        parts.append(f'first_line="{first_line}"')
    if status_val := str(status or "").strip():
        parts.append(f"status={status_val}")
    return " | ".join(parts)


def has_run_index(ws: Workspace, account_id: str, run_id: str) -> bool:
    """Return True if a `kind='run'` episode already exists in `memory.sqlite` for `run_id`."""
    top = ws.top
    accounts.get(top, account_id)
    db_path = top.for_account(account_id).path(MEMORY_DB_FILE)
    if not db_path.is_file():
        return False
    with closing(_open_db(db_path)) as conn:
        row = conn.execute(
            "SELECT 1 FROM episodes WHERE kind = 'run' AND run_id = ? LIMIT 1",
            (str(run_id),),
        ).fetchone()
    return row is not None


def index_run(
    ws: Workspace,
    account_id: str,
    *,
    run_id: str,
    output_format: str,
    status: str,
    summary: str,
    board_id: str = "",
    at: str | None = None,
    upsert: bool = False,
) -> dict:
    """Index a Run summary into the Account's SQLite FTS5 episodic store."""
    top = ws.top
    accounts.get(top, account_id)
    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(MEMORY_DB_FILE)
    stamp = at or workspace.now()

    with acc_ws.lease("memory-db"):
        with closing(_open_db(db_path)) as conn:
            with conn:
                existing = (
                    conn.execute(
                        "SELECT id FROM episodes WHERE kind = 'run' AND run_id = ? ORDER BY id DESC LIMIT 1",
                        (str(run_id),),
                    ).fetchone()
                    if upsert
                    else None
                )
                if existing is not None:
                    row_id = existing["id"]
                    conn.execute(
                        """
                        UPDATE episodes
                        SET board_id = ?, output_format = ?, status = ?, summary = ?, at = ?
                        WHERE id = ?
                        """,
                        (
                            str(board_id or ""),
                            str(output_format or ""),
                            str(status),
                            str(summary or ""),
                            stamp,
                            row_id,
                        ),
                    )
                else:
                    cur = conn.execute(
                        """
                        INSERT INTO episodes (
                            kind, run_id, board_id, output_id, output_format, status, said, ratings_json, summary, at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "run",
                            str(run_id),
                            str(board_id or ""),
                            "",
                            str(output_format or ""),
                            str(status),
                            "",
                            "[]",
                            str(summary or ""),
                            stamp,
                        ),
                    )
                    row_id = cur.lastrowid
                row = conn.execute(
                    "SELECT id, kind, run_id, board_id, output_id, output_format, status, "
                    "said, ratings_json, summary, at FROM episodes WHERE id = ?",
                    (row_id,),
                ).fetchone()
    return _row_to_episode(row)


def recall(
    ws: Workspace,
    account_id: str,
    *,
    query: str = "",
    output_format: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 5,
) -> list[dict]:
    """Recall past Verdicts and Runs via FTS5 search or filtered recency scan."""
    top = ws.top
    accounts.get(top, account_id)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise Refused(fault("shape", "limit", "`limit` must be a positive whole number", limit,
                            "Set `limit` to an integer >= 1."))
    if kind is not None and kind not in EPISODE_KINDS:
        raise Refused(fault("shape", "kind", "`kind` is one of the supported episode kinds", kind,
                            f"Set `kind` to one of: {', '.join(EPISODE_KINDS)}.", allowed=list(EPISODE_KINDS)))

    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(MEMORY_DB_FILE)
    if not db_path.is_file():
        return []

    raw_query = (query or "").strip()
    filters: list[str] = []
    params: list = []

    if output_format is not None:
        filters.append("e.output_format = ?")
        params.append(output_format)
    if status is not None:
        filters.append("e.status = ?")
        params.append(status)
    if kind is not None:
        filters.append("e.kind = ?")
        params.append(kind)

    with closing(_open_db(db_path)) as conn:
        if not raw_query:
            where_sql = ("WHERE " + " AND ".join(filters)) if filters else ""
            sql = (
                "SELECT e.id, e.kind, e.run_id, e.board_id, e.output_id, e.output_format, "
                "e.status, e.said, e.ratings_json, e.summary, e.at "
                f"FROM episodes e {where_sql} "
                "ORDER BY e.at DESC, e.id DESC LIMIT ?"
            )
            rows = conn.execute(sql, [*params, limit]).fetchall()
            return [_row_to_episode(row) for row in rows]

        safe_fts = _sanitize_fts_query(raw_query)
        if not safe_fts:
            return []

        where_parts = ["episodes_fts MATCH ?", *filters]
        sql = (
            "SELECT e.id, e.kind, e.run_id, e.board_id, e.output_id, e.output_format, "
            "e.status, e.said, e.ratings_json, e.summary, e.at, bm25(episodes_fts) AS rank "
            "FROM episodes_fts "
            "JOIN episodes e ON e.id = episodes_fts.rowid "
            "WHERE " + " AND ".join(where_parts) + " "
            "ORDER BY rank ASC, e.at DESC, e.id DESC LIMIT ?"
        )
        rows = conn.execute(sql, [safe_fts, *params, limit]).fetchall()
        return [_row_to_episode(row) for row in rows]


# --- 5. Dual Reflection Engine -------------------------------------------------------------------

def _is_hygienic(text: str) -> bool:
    try:
        check_hygiene(text)
    except Refused:
        return False
    return True


def _extract_clauses(text: str) -> list[str]:
    parts = re.split(r"[\n.;!?]+", text)
    return [p.strip() for p in parts if p.strip()]


def _classify_tier2(part: str, text: str) -> list[tuple[str, str, str]]:
    """Map a bad rating's part and explanation to Tier 2 target categories (EN + BHS)."""
    tokens = set(re.findall(r"[^\W\d_]+", f"{part} {text}".lower(), re.UNICODE))
    matched: list[tuple[str, str, str]] = []
    for category, target_file, default_section, keywords in _TIER2_CATEGORIES:
        if tokens & keywords:
            section = default_section
            if category == "structure":
                if tokens & {"hook", "hooks", "intro", "opening", "kuka", "kuku", "uvod", "uvodu", "pocetak", "početak", "pocetku", "početku"}:
                    section = "Hooks"
                elif tokens & {"outro", "ending", "closing", "cta", "kraj", "kraju", "zavrsetak", "završetak", "zavrsetku", "završetku", "odjava", "odjavna", "poziv", "akcija"}:
                    section = "Outro"
            elif category == "visual_look":
                if tokens & {"colour", "colours", "color", "colors", "palette", "saturation", "boje", "boja", "boju", "bojom"}:
                    section = "Colours"
                elif tokens & {"avoid", "cheap", "grain", "blur", "blurred", "screenshot", "cramped", "izbjegavaj", "izbegavaj", "jeftino", "prenatrpano", "prenatrpan", "nabacano", "mutno", "skrinšot", "skrinshot", "plastičan", "plastican", "jadno"}:
                    section = "Avoid"
            matched.append((category, target_file, section))
    if not matched and (part or text):
        # Fallback for any unrecognized narrative/structural part name without hard-coding format terms.
        matched.append(("structure", PLAYBOOK_FILE, "Structure"))
    return matched


_EMOJI_RE = re.compile(
    r"[\U0001F300-\U0001FAFF\U00002700-\U000027BF\U0001F1E6-\U0001F1FF]"
)
_HASHTAG_RE = re.compile(r"(?<!\w)#[A-Za-z\u00C0-\u024F][A-Za-z0-9_\u00C0-\u024F]{1,40}")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def distill_rule_text(raw: str, *, max_chars: int = MAX_DISTILLED_RULE_CHARS) -> str:
    """Distill raw verdict/edit feedback into one concise imperative rule (<= 90 chars)."""
    clean = " ".join(str(raw or "").split()).strip(" -•\"'“”")
    if not clean or not _is_hygienic(clean):
        return ""
    first_sentence = re.split(r"(?<=[.!?])\s+", clean, maxsplit=1)[0].rstrip(".")
    text = first_sentence or clean
    if len(text) <= max_chars:
        return text
    cut = text[: max_chars - 1].rsplit(" ", 1)[0].rstrip(",;:")
    return (cut or text[: max_chars - 1]) + "…"


def extract_edit_diff_signals(original_text: str, edited_text: str) -> list[dict]:
    """Deterministically extract explicit structural style signals from a human post edit diff."""
    orig = str(original_text or "").strip()
    edit = str(edited_text or "").strip()
    if not orig or not edit or orig == edit:
        return []
    signals: list[dict] = []

    orig_emojis = _EMOJI_RE.findall(orig)
    edit_emojis = _EMOJI_RE.findall(edit)
    if orig_emojis and not edit_emojis:
        signals.append({
            "kind": "edit_diff",
            "signal": "removed_emojis",
            "part": "copy",
            "rule": "Avoid emojis in post copy unless explicitly requested",
        })

    orig_tags = _HASHTAG_RE.findall(orig)
    edit_tags = _HASHTAG_RE.findall(edit)
    if len(orig_tags) >= 2 and not edit_tags:
        signals.append({
            "kind": "edit_diff",
            "signal": "removed_hashtags",
            "part": "copy",
            "rule": "Omit hashtags from post body copy",
        })
    elif len(orig_tags) >= 4 and len(edit_tags) <= 2:
        signals.append({
            "kind": "edit_diff",
            "signal": "reduced_hashtags",
            "part": "copy",
            "rule": f"Limit hashtags to at most {len(edit_tags)} per post",
        })

    orig_len, edit_len = len(orig), len(edit)
    if orig_len >= 60 and edit_len <= int(orig_len * 0.70):
        signals.append({
            "kind": "edit_diff",
            "signal": "shortened_copy",
            "part": "copy",
            "rule": "Keep post copy tighter and cut filler sentences",
        })
    elif orig_len >= 40 and edit_len >= int(orig_len * 1.35):
        signals.append({
            "kind": "edit_diff",
            "signal": "expanded_copy",
            "part": "copy",
            "rule": "Add concrete supporting detail to post copy",
        })

    if _URL_RE.search(orig) and not _URL_RE.search(edit):
        signals.append({
            "kind": "edit_diff",
            "signal": "removed_body_url",
            "part": "copy",
            "rule": "Keep external links out of the main post body; put links in first comment",
        })

    orig_paras = [p for p in orig.splitlines() if p.strip()]
    edit_paras = [p for p in edit.splitlines() if p.strip()]
    if len(orig_paras) <= 1 and len(edit_paras) >= 3:
        signals.append({
            "kind": "edit_diff",
            "signal": "added_line_breaks",
            "part": "copy",
            "rule": "Break post copy into short scannable paragraphs separated by blank lines",
        })

    return signals


def _pending_proposal_path(ws: Workspace, account_id: str, board_id: str) -> Path:
    return ws.top.for_account(account_id).path("boards", board_id, PENDING_PROPOSAL_FILE)


def read_pending_proposal(ws: Workspace, account_id: str, board_id: str) -> dict | None:
    """Read the active Board's single pending rule proposal, if present and valid."""
    path = _pending_proposal_path(ws, account_id, board_id)
    if not path.is_file():
        return None
    try:
        doc = ws.top.read_json(path)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def resolve_pending_proposal(
    ws: Workspace,
    account_id: str,
    board_id: str,
    *,
    decision: str,
) -> dict | None:
    """Mark a Board's pending proposal as `accepted` or `dismissed` so the single slot reopens."""
    if decision not in ("accepted", "dismissed"):
        raise Refused(fault("shape", "decision", "`decision` must be `accepted` or `dismissed`", decision,
                            "Set `decision` to `accepted` or `dismissed`."))
    existing = read_pending_proposal(ws, account_id, board_id)
    if not existing or existing.get("status") != "pending":
        return existing
    updated = {**existing, "status": decision, "resolved_at": workspace.now()}
    ws.top.write_json(_pending_proposal_path(ws, account_id, board_id), updated)
    return updated


def propose_reflection(
    ws: Workspace,
    account_id: str,
    *,
    verdict: dict,
    board_id: str | None = None,
    original_text: str = "",
    edited_text: str = "",
) -> dict:
    """Classify a Verdict into Tier 1 bounded ACCOUNT.md candidates, Tier 2 confirmation-gated
    Style/Manner/Playbook patches, a zero-extra-LLM `next_nudge` for smart MCP clients, and a
    `headless_ready` payload for web/headless reflection jobs."""
    top = ws.top
    accounts.get(top, account_id)
    if not isinstance(verdict, dict):
        raise Refused(fault("shape", "verdict", "`verdict` must be an object", type(verdict).__name__,
                            "Pass the recorded verdict dictionary."))

    acc_mem = read_account_memory(top, account_id)
    playbook = read_playbook(top, account_id, board_id) if board_id is not None else None

    status = str(verdict.get("status") or "").strip().lower()
    said = str(verdict.get("said") or "").strip()
    raw_ratings = verdict.get("ratings") or []
    if not isinstance(raw_ratings, (list, tuple)):
        raise Refused(fault("shape", "verdict.ratings", "`verdict.ratings` must be a list",
                            type(raw_ratings).__name__, "Provide `ratings` as a list of rating objects."))

    bad_ratings: list[dict] = []
    good_ratings: list[dict] = []
    for item in raw_ratings:
        if not isinstance(item, dict):
            continue
        rating_val = str(item.get("rating") or "").strip().lower()
        if rating_val == "bad":
            bad_ratings.append(item)
        elif rating_val == "good":
            good_ratings.append(item)

    # Tier 1: concise explicit preferences / constraints for bounded ACCOUNT.md.
    candidates: list[dict] = []
    seen_texts: set[str] = set()

    def _add_candidate(source: str, text: str, kind: str) -> None:
        clean = " ".join(text.split()).strip(" -")
        if not clean or len(clean) < 4:
            return
        if not _is_hygienic(clean):
            return
        key = clean.lower()
        if key in seen_texts:
            return
        seen_texts.add(key)
        candidates.append({"source": source, "kind": kind, "text": clean})

    for item in bad_ratings:
        part = str(item.get("part") or "").strip()
        r_said = str(item.get("said") or "").strip()
        if r_said:
            entry = f"{part}: {r_said}" if part else r_said
            _add_candidate("bad_rating", entry, "constraint")

    if said:
        for clause in _extract_clauses(said):
            if status == "rejected":
                _add_candidate("verdict_said", clause, "constraint")
            elif _PREFERENCE_SIGNAL.search(clause):
                _add_candidate("verdict_said", clause, "preference")

    for item in good_ratings:
        part = str(item.get("part") or "").strip()
        r_said = str(item.get("said") or "").strip()
        if r_said and _PREFERENCE_SIGNAL.search(r_said):
            entry = f"{part}: {r_said}" if part else r_said
            _add_candidate("good_rating", entry, "preference")

    projected_addition = sum(len(f"- {c['text']}\n") for c in candidates)
    would_overflow = (acc_mem["chars"] + projected_addition) > acc_mem["limit"]
    consolidation_required = acc_mem["remaining"] < CONSOLIDATION_THRESHOLD or would_overflow

    tier1_memory = {
        "scope": "account",
        "account_id": account_id,
        "target_file": acc_mem["path"],
        "current_chars": acc_mem["chars"],
        "limit": acc_mem["limit"],
        "remaining": acc_mem["remaining"],
        "consolidation_required": consolidation_required,
        "recommended_mode": "replace" if consolidation_required else "append",
        "candidates": candidates,
    }

    # Tier 2: confirmation-gated patches to style.md / manner.yaml / INSTRUCTIONS.md.
    tier2_patches: list[dict] = []
    seen_patches: set[tuple[str, str, str]] = set()
    playbook_sections = playbook["sections"] if playbook is not None else []

    def _target_path(filename: str) -> str:
        if board_id is not None:
            return f"accounts/{account_id}/boards/{board_id}/{filename}"
        return filename

    def _resolve_playbook_section(hint: str) -> str:
        for existing in playbook_sections:
            if existing.lower() == hint.lower():
                return existing
        return hint

    def _add_tier2(part: str, evidence: str) -> None:
        if not evidence or not _is_hygienic(evidence):
            return
        for category, target_file, section_hint in _classify_tier2(part, evidence):
            section = _resolve_playbook_section(section_hint) if target_file == PLAYBOOK_FILE else section_hint
            dedup_key = (category, target_file, evidence.lower())
            if dedup_key in seen_patches:
                continue
            seen_patches.add(dedup_key)
            tier2_patches.append({
                "category": category,
                "target": target_file,
                "path": _target_path(target_file),
                "section": section,
                "part": part or category,
                "evidence": evidence,
                "proposed_change": f"Update {target_file} ({section}) to address {category.replace('_', ' ')}: {evidence}",
                "requires_confirmation": True,
                "action": "style.patch",
            })

    for item in bad_ratings:
        part = str(item.get("part") or "").strip()
        r_said = str(item.get("said") or "").strip()
        _add_tier2(part, r_said or said)

    if not bad_ratings and status == "rejected" and said:
        _add_tier2("", said)

    raw_edited = edited_text or str(verdict.get("edited_text") or "")
    edit_signals = extract_edit_diff_signals(original_text, raw_edited) if (original_text and raw_edited) else list(verdict.get("edit_signals") or ())
    for sig in edit_signals:
        rule_txt = str(sig.get("rule") or "").strip()
        if rule_txt and _is_hygienic(rule_txt):
            _add_candidate("edit_diff", rule_txt, "preference")
            _add_tier2(str(sig.get("part") or "copy"), rule_txt)

    # Max-1 pending distilled rule proposal per Board to prevent noisy proposal spam.
    pending_proposal: dict | None = None
    proposal_throttled = False
    if board_id is not None and tier2_patches:
        board_dir = top.for_account(account_id).path("boards", board_id)
        if board_dir.is_dir():
            existing_proposal = read_pending_proposal(top, account_id, board_id)
            ev_entry = {
                "output": str(verdict.get("output") or ""),
                "status": status,
                "said": said[:160],
                "at": str(verdict.get("at") or workspace.now()),
            }
            if existing_proposal and existing_proposal.get("status") == "pending":
                proposal_throttled = True
                ev_list = list(existing_proposal.get("evidence_verdicts") or ())
                if ev_entry not in ev_list:
                    ev_list.append(ev_entry)
                pending_proposal = {
                    **existing_proposal,
                    "evidence_verdicts": ev_list[-10:],
                    "updated_at": workspace.now(),
                }
                top.write_json(_pending_proposal_path(top, account_id, board_id), pending_proposal)
            else:
                lead = tier2_patches[0]
                distilled = distill_rule_text(lead.get("evidence") or lead.get("proposed_change") or "")
                if distilled:
                    now_ts = workspace.now()
                    pending_proposal = {
                        "version": 1,
                        "status": "pending",
                        "board_id": board_id,
                        "target": lead["target"],
                        "section": lead["section"],
                        "category": lead["category"],
                        "rule": distilled,
                        "rationale": f"Distilled from {status} verdict on `{verdict.get('output') or 'output'}`.",
                        "evidence_verdicts": [ev_entry],
                        "created_at": now_ts,
                        "updated_at": now_ts,
                    }
                    top.write_json(_pending_proposal_path(top, account_id, board_id), pending_proposal)

    # Dual trigger: zero-extra-LLM `next_nudge` for smart MCP clients + `headless_ready` payload.
    has_tier1 = bool(candidates)
    has_tier2 = bool(tier2_patches)
    patch_targets = list(dict.fromkeys(p["target"] for p in tier2_patches))

    if has_tier1:
        mode_hint = tier1_memory["recommended_mode"]
        if consolidation_required:
            why = (
                f"Consolidate and prune ACCOUNT.md ({acc_mem['chars']}/{acc_mem['limit']} chars, "
                f"only {acc_mem['remaining']} remaining) with mode='replace' to store the new verdict learnings."
            )
        else:
            why = (
                f"Save {len(candidates)} candidate learning(s) to ACCOUNT.md via account.memory_patch "
                f"(mode='{mode_hint}')."
            )
        next_nudge = answer.agent(
            "account",
            why,
            args={
                "action": "memory_patch",
                "scope": "account",
                "account": account_id,
                "mode": mode_hint,
            },
            fill=["content", "reason"],
        )
        if has_tier2:
            confirm_args = {
                "action": "patch",
                "account": account_id,
                **({"board": board_id} if board_id is not None else {}),
            }
            next_nudge["follow_up"] = answer.person(
                f"Confirm applying {len(tier2_patches)} proposed Tier 2 patch(es) to {', '.join(patch_targets)}?",
                tool="style",
                args=confirm_args,
                fill=["reason"],
            )
    elif has_tier2:
        confirm_args = {
            "action": "patch",
            "account": account_id,
            **({"board": board_id} if board_id is not None else {}),
        }
        next_nudge = answer.person(
            f"Confirm applying {len(tier2_patches)} proposed Tier 2 patch(es) to {', '.join(patch_targets)}?",
            tool="style",
            args=confirm_args,
            fill=["reason"],
        )
    else:
        next_nudge = answer.nobody("Verdict recorded with no new memory constraints or playbook patches needed.")

    return {
        "account_id": account_id,
        "board_id": board_id,
        "verdict_status": status,
        "tier1_memory": tier1_memory,
        "tier2_patches": tier2_patches,
        **({"edit_signals": edit_signals} if edit_signals else {}),
        **({"pending_proposal": pending_proposal, "proposal_throttled": proposal_throttled} if pending_proposal is not None else {}),
        "requires_confirmation": has_tier2,
        "next_nudge": next_nudge,
        "headless_ready": True,
        "headless_payload": {
            "account_id": account_id,
            "board_id": board_id,
            "verdict": {
                "status": status,
                "said": said,
                "ratings": list(raw_ratings),
            },
            "account_memory": {
                "chars": acc_mem["chars"],
                "limit": acc_mem["limit"],
                "remaining": acc_mem["remaining"],
                "sha256": acc_mem["sha256"],
                "consolidation_required": consolidation_required,
            },
            "playbook": (
                {
                    "path": playbook["path"],
                    "sha256": playbook["sha256"],
                    "sections": playbook["sections"],
                }
                if playbook is not None
                else None
            ),
            "tier1_candidates": candidates,
            "tier2_patches": tier2_patches,
        },
    }
