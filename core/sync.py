"""Portable Account export, integrity verification, diffing, and import sync.

Transfers a single Account cleanly across workspaces and platforms (for example, local macOS
to hosted Linux) as a self-contained deterministic `.zip` bundle:
- Account metadata (`account/account.json`)
- Bounded declarative memory (`account/ACCOUNT.md`) and optional workspace `user_memory.md`
- Isolated boards (`account/boards/<board_id>/...`), cast assets, and optional runs
- Referenced consent records (`people/<person_id>.json`)
- Portable JSON episode dump (`episodes.json`), re-indexed into SQLite FTS5 on import so raw
  database binaries and WAL files never cross machine boundaries

Level 0 module: imports only Python stdlib and Level 0 `core` modules. No network, no child
processes, and no hard-coded provider, model, style, format, sheet, size, layout, or font names.
"""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import zipfile
import zlib

from core import accounts, files, memory, shape, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

BUNDLE_VERSION = 1
MANIFEST_FILE = "manifest.json"
EPISODES_FILE = "episodes.json"
CONFLICT_POLICIES = ("skip", "rename", "merge")
EXCLUDED_NAMES = frozenset({
    ".env",
    ".locks",
    ".preview",              # a film as it is shown in the browser now, with the secret of its address
    "preview-notes.json",    # what the person at this computer wrote on it: nobody else's notes may pass for theirs
    "preview-changes.json",  # and what they changed on it themselves
    "memory.sqlite",
    "memory.sqlite-wal",
    "memory.sqlite-shm",
})

_USER_MEMORY_ARC = "user_memory.md"
_EXTRA_IGNORED = frozenset({".DS_Store", "__pycache__"})
_FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)
_ACCOUNT_ID_RE = re.compile(rf"^{accounts.ACCOUNT_ID}$")
_PERSON_ID_RE = re.compile(rf"^{files.PERSON_ID}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_excluded_name(name: str) -> bool:
    return name in EXCLUDED_NAMES or name in _EXTRA_IGNORED or name.endswith(".part")


def _episode_key(ep: dict) -> tuple[str, str, str, str, str, str]:
    """Stable deduplication key for portable episodic rows."""
    return (
        str(ep.get("kind") or ""),
        str(ep.get("run_id") or ""),
        str(ep.get("output_id") or ""),
        str(ep.get("status") or ""),
        str(ep.get("said") or ""),
        str(ep.get("at") or ""),
    )


def _sqlite_ro_uri(db_path: Path, *, immutable: bool) -> str:
    escaped = db_path.as_posix().replace("%", "%25").replace("?", "%3F").replace("#", "%23")
    suffix = "&immutable=1" if immutable else ""
    return f"file:{escaped}?mode=ro{suffix}"


def _dump_episodes(acc_ws: Workspace, *, read_only: bool = False) -> list[dict]:
    """Dump every episodic row from `memory.sqlite` as deterministic JSON-serializable dicts."""
    db_path = acc_ws.path(memory.MEMORY_DB_FILE)
    if not db_path.is_file() or db_path.is_symlink():
        return []

    resolved = db_path.resolve()
    try:
        resolved.relative_to(acc_ws.root)
    except ValueError:
        return []

    sql = (
        "SELECT id, kind, run_id, board_id, output_id, output_format, status, "
        "said, ratings_json, summary, at "
        "FROM episodes ORDER BY at ASC, id ASC"
    )

    rows: list[sqlite3.Row] = []
    if read_only:
        has_wal = resolved.with_name(f"{resolved.name}-wal").exists()
        uri = _sqlite_ro_uri(resolved, immutable=not has_wal)
        try:
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                conn.row_factory = sqlite3.Row
                rows = conn.execute(sql).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table" in str(exc).lower():
                return []
            if has_wal:
                with closing(sqlite3.connect(_sqlite_ro_uri(resolved, immutable=True), uri=True)) as conn:
                    conn.row_factory = sqlite3.Row
                    try:
                        rows = conn.execute(sql).fetchall()
                    except sqlite3.OperationalError:
                        return []
            else:
                return []
    else:
        with closing(memory._open_db(resolved)) as conn:
            rows = conn.execute(sql).fetchall()

    out: list[dict] = []
    for row in rows:
        raw_ratings = row["ratings_json"] or "[]"
        try:
            parsed_ratings = json.loads(raw_ratings)
            ratings = parsed_ratings if isinstance(parsed_ratings, list) else []
        except ValueError:
            ratings = []
        out.append({
            "kind": str(row["kind"]),
            "run_id": str(row["run_id"]),
            "board_id": str(row["board_id"] or ""),
            "output_id": str(row["output_id"] or ""),
            "output_format": str(row["output_format"] or ""),
            "status": str(row["status"] or ""),
            "said": str(row["said"] or ""),
            "ratings": ratings,
            "summary": str(row["summary"] or ""),
            "at": str(row["at"]),
        })
    return out


def _collect_account_files(acc_root: Path, *, include_runs: bool) -> dict[str, bytes]:
    """Walk `accounts/<account_id>/` safely, skipping symlinks, locks, `.env`, SQLite binaries, and temp parts."""
    resolved_root = acc_root.resolve()
    payload: dict[str, bytes] = {}
    if not resolved_root.is_dir():
        return payload

    for current, dirs, filenames in os.walk(resolved_root, followlinks=False):
        cur_path = Path(current)
        kept_dirs: list[str] = []
        for dname in sorted(dirs):
            if _is_excluded_name(dname):
                continue
            if not include_runs and cur_path == resolved_root and dname == "runs":
                continue
            cand = cur_path / dname
            if cand.is_symlink():
                continue
            try:
                cand.resolve().relative_to(resolved_root)
            except ValueError:
                continue
            kept_dirs.append(dname)
        dirs[:] = kept_dirs

        for fname in sorted(filenames):
            if _is_excluded_name(fname):
                continue
            fpath = cur_path / fname
            if fpath.is_symlink():
                continue
            try:
                resolved_file = fpath.resolve()
                resolved_file.relative_to(resolved_root)
            except (OSError, ValueError):
                continue
            if not resolved_file.is_file():
                continue
            rel = fpath.relative_to(resolved_root).as_posix()
            if any(_is_excluded_name(seg) for seg in rel.split("/")):
                continue
            payload[f"account/{rel}"] = resolved_file.read_bytes()

    return payload


def _collect_referenced_people(top: Workspace, account_payload: dict[str, bytes]) -> dict[str, bytes]:
    """Scan board and cast JSON records for `person` references and export matching consent records."""
    referenced: set[str] = set()
    for arcname, raw in sorted(account_payload.items()):
        if not arcname.endswith(".json"):
            continue
        parts = arcname.split("/")
        in_board_assets = len(parts) >= 5 and parts[0] == "account" and parts[1] == "boards" and parts[3] == "assets"
        in_board_people = len(parts) >= 5 and parts[0] == "account" and parts[1] == "boards" and parts[3] == "people"
        in_cast = len(parts) >= 3 and parts[0] == "account" and parts[1] == "cast"
        if not (in_board_assets or in_board_people or in_cast):
            continue
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            continue
        if not isinstance(obj, dict):
            continue
        person_id = obj.get("person")
        if isinstance(person_id, str) and _PERSON_ID_RE.fullmatch(person_id):
            referenced.add(person_id)

    people_root = top.path("people")
    if not people_root.is_dir() or people_root.is_symlink():
        return {}
    resolved_people = people_root.resolve()
    try:
        resolved_people.relative_to(top.root)
    except ValueError:
        return {}

    collected: dict[str, bytes] = {}
    for person_id in sorted(referenced):
        consent_path = people_root / f"{person_id}.json"
        if consent_path.is_symlink() or not consent_path.is_file():
            continue
        try:
            resolved_consent = consent_path.resolve()
            resolved_consent.relative_to(resolved_people)
        except (OSError, ValueError):
            continue
        collected[f"people/{person_id}.json"] = resolved_consent.read_bytes()
    return collected


def _check_bundle_memory_hygiene(payload: dict[str, bytes], *, context_prefix: str = "") -> None:
    """Validate UTF-8 and run `memory.check_hygiene` on every memory and playbook file in `payload`."""
    def _verify_text_entry(arcname: str, field: str) -> None:
        raw = payload.get(arcname)
        if raw is None:
            return
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise Refused(
                fault(
                    "integrity",
                    field,
                    f"`{field}` must be valid UTF-8 text",
                    arcname,
                    f"Repair encoding of `{arcname}` before syncing.",
                )
            ) from None
        memory.check_hygiene(text, field=field)

    _verify_text_entry(f"account/{memory.ACCOUNT_MEMORY_FILE}", f"{context_prefix}{memory.ACCOUNT_MEMORY_FILE}")
    _verify_text_entry(f"account/{memory.ACCOUNT_PREV_FILE}", f"{context_prefix}{memory.ACCOUNT_PREV_FILE}")
    _verify_text_entry(_USER_MEMORY_ARC, memory.USER_MEMORY_FILE)

    for arcname in sorted(payload):
        parts = arcname.split("/")
        if len(parts) == 4 and parts[0] == "account" and parts[1] == "boards" and parts[3] == memory.PLAYBOOK_FILE:
            _verify_text_entry(arcname, f"{context_prefix}boards/{parts[2]}/{memory.PLAYBOOK_FILE}")
        elif (
            len(parts) == 5
            and parts[0] == "account"
            and parts[1] == "boards"
            and parts[3] == memory.PLAYBOOK_HISTORY_DIR
            and parts[4].endswith(".md")
        ):
            _verify_text_entry(arcname, f"{context_prefix}boards/{parts[2]}/{memory.PLAYBOOK_HISTORY_DIR}/{parts[4]}")


def _boards_in_payload(payload: dict[str, bytes]) -> list[str]:
    boards: list[str] = []
    for arcname in sorted(payload):
        parts = arcname.split("/")
        if len(parts) == 4 and parts[0] == "account" and parts[1] == "boards" and parts[3] == "board.json":
            boards.append(parts[2])
    return boards


def _people_in_payload(payload: dict[str, bytes]) -> list[str]:
    out: list[str] = []
    for arcname in sorted(payload):
        parts = arcname.split("/")
        if len(parts) == 2 and parts[0] == "people" and parts[1].endswith(".json"):
            out.append(parts[1][:-5])
    return out


def _validate_zip_info(info: zipfile.ZipInfo) -> str:
    """Strictly verify a ZipInfo path and Unix attributes before reading any bytes."""
    name = info.filename
    if not isinstance(name, str) or not name:
        raise Refused(
            fault("security", "bundle", "bundle entry name must be a non-empty string", name, "Reject untrusted bundle.")
        )

    unix_mode = info.external_attr >> 16
    if unix_mode:
        file_type = stat.S_IFMT(unix_mode)
        if stat.S_ISLNK(unix_mode) or (file_type != 0 and file_type != stat.S_IFREG):
            raise Refused(
                fault(
                    "security",
                    name,
                    "bundle entries must be regular files (symlinks and special files are forbidden)",
                    oct(unix_mode),
                    "Re-export the bundle without symlinks or special filesystem nodes.",
                )
            )

    if (
        "\x00" in name
        or "\\" in name
        or name.startswith("/")
        or name.endswith("/")
        or (len(name) >= 2 and name[1] == ":")
    ):
        raise Refused(
            fault(
                "security",
                name,
                "bundle entry path must be a strictly normalized relative POSIX file path",
                name,
                "Reject untrusted bundles containing absolute paths, backslashes, directory markers, or NUL bytes.",
            )
        )

    segments = name.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        raise Refused(
            fault(
                "security",
                name,
                "bundle entry path must not contain traversal (`..`), `.`, or empty segments",
                name,
                "Reject untrusted bundles containing zip-slip path traversal.",
            )
        )

    if any(_is_excluded_name(seg) for seg in segments):
        raise Refused(
            fault(
                "security",
                name,
                "bundle must not contain excluded secret, lock, temp, or raw database files",
                name,
                "Re-export the account bundle using `export_account`.",
            )
        )

    return name


def _is_allowed_payload_arcname(arcname: str) -> bool:
    if arcname in (EPISODES_FILE, _USER_MEMORY_ARC):
        return True
    parts = arcname.split("/")
    if parts[0] == "account" and len(parts) >= 2:
        return True
    if parts[0] == "people" and len(parts) == 2 and parts[1].endswith(".json"):
        person_id = parts[1][:-5]
        return bool(_PERSON_ID_RE.fullmatch(person_id))
    return False


def _validate_episodes(raw: bytes) -> list[dict]:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused(
            fault("integrity", EPISODES_FILE, "episodes.json must be valid UTF-8 JSON", None, "Re-export the bundle.")
        ) from None
    if not isinstance(parsed, list):
        raise Refused(
            fault(
                "integrity",
                EPISODES_FILE,
                "episodes.json must be a JSON list of episode objects",
                type(parsed).__name__,
                "Re-export the bundle.",
            )
        )
    normalized: list[dict] = []
    str_fields = ("run_id", "board_id", "output_id", "output_format", "status", "said", "summary", "at")
    for idx, item in enumerate(parsed):
        if not isinstance(item, dict):
            raise Refused(
                fault("integrity", f"{EPISODES_FILE}[{idx}]", "each episode must be a JSON object", type(item).__name__, "Re-export the bundle.")
            )
        kind = item.get("kind")
        if kind not in memory.EPISODE_KINDS:
            raise Refused(
                fault(
                    "integrity",
                    f"{EPISODES_FILE}[{idx}].kind",
                    "episode `kind` must be a supported episode kind",
                    kind,
                    f"Use one of: {', '.join(memory.EPISODE_KINDS)}.",
                    allowed=list(memory.EPISODE_KINDS),
                )
            )
        entry: dict = {"kind": kind}
        for key in str_fields:
            val = item.get(key, "")
            if not isinstance(val, str):
                raise Refused(
                    fault("integrity", f"{EPISODES_FILE}[{idx}].{key}", f"`{key}` must be a string", val, "Re-export the bundle.")
                )
            entry[key] = val
        if not entry["run_id"] or not entry["at"]:
            raise Refused(
                fault("integrity", f"{EPISODES_FILE}[{idx}]", "episode requires non-empty `run_id` and `at`", item, "Re-export the bundle.")
            )
        ratings = item.get("ratings", [])
        if not isinstance(ratings, list):
            raise Refused(
                fault("integrity", f"{EPISODES_FILE}[{idx}].ratings", "`ratings` must be a list", type(ratings).__name__, "Re-export the bundle.")
            )
        entry["ratings"] = ratings
        normalized.append(entry)
    return normalized


def _inspect_bundle_with_payload(bundle_path: str | Path) -> tuple[dict, dict[str, bytes]]:
    """Verify bundle structure, zip safety, SHA-256 digests, schemas, and memory hygiene."""
    path = Path(bundle_path).expanduser()
    if not path.is_file():
        raise Refused(
            fault(
                "reference",
                "bundle",
                "bundle archive must exist",
                str(bundle_path),
                "Provide the path to an existing account export `.zip` bundle.",
            )
        )

    try:
        zf = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError):
        raise Refused(
            fault(
                "integrity",
                "bundle",
                "bundle must be a valid zip archive",
                str(bundle_path),
                "Re-export the account bundle and retry.",
            )
        ) from None

    with zf:
        infos = zf.infolist()
        seen: set[str] = set()
        for info in infos:
            arcname = _validate_zip_info(info)
            if arcname in seen:
                raise Refused(
                    fault(
                        "integrity",
                        arcname,
                        "bundle archive must not contain duplicate entries",
                        arcname,
                        "Reject tampered archives and re-export cleanly.",
                    )
                )
            seen.add(arcname)

        if MANIFEST_FILE not in seen:
            raise Refused(
                fault(
                    "integrity",
                    MANIFEST_FILE,
                    "bundle must contain manifest.json",
                    None,
                    "Re-export the account bundle using `export_account`.",
                )
            )

        try:
            manifest_raw = zf.read(MANIFEST_FILE)
            manifest = json.loads(manifest_raw.decode("utf-8"))
        except (zipfile.BadZipFile, RuntimeError, zlib.error, UnicodeDecodeError, ValueError):
            raise Refused(
                fault(
                    "integrity",
                    MANIFEST_FILE,
                    "manifest.json must be valid UTF-8 JSON",
                    None,
                    "Re-export the account bundle: manifest is corrupted.",
                )
            ) from None

        if not isinstance(manifest, dict):
            raise Refused(
                fault(
                    "integrity",
                    MANIFEST_FILE,
                    "manifest.json must be a JSON object",
                    type(manifest).__name__,
                    "Re-export the account bundle.",
                )
            )

        if manifest.get("version") != BUNDLE_VERSION:
            raise Refused(
                fault(
                    "version",
                    MANIFEST_FILE,
                    f"this version reads bundle version {BUNDLE_VERSION}",
                    manifest.get("version"),
                    "Export the bundle with a compatible version.",
                    allowed=[BUNDLE_VERSION],
                )
            )

        manifest_account_id = manifest.get("account_id")
        if not isinstance(manifest_account_id, str) or not _ACCOUNT_ID_RE.fullmatch(manifest_account_id):
            raise Refused(
                fault(
                    "integrity",
                    f"{MANIFEST_FILE}.account_id",
                    "manifest account_id must be a valid account identifier",
                    manifest_account_id,
                    "Re-export the account bundle.",
                )
            )

        if not isinstance(manifest.get("account_name"), str) or not manifest["account_name"].strip():
            raise Refused(
                fault(
                    "integrity",
                    f"{MANIFEST_FILE}.account_name",
                    "manifest account_name must be a non-empty string",
                    manifest.get("account_name"),
                    "Re-export the account bundle.",
                )
            )

        declared_files = manifest.get("files")
        if not isinstance(declared_files, dict):
            raise Refused(
                fault(
                    "integrity",
                    f"{MANIFEST_FILE}.files",
                    "manifest `files` must be a mapping of entry names to checksum metadata",
                    type(declared_files).__name__,
                    "Re-export the account bundle.",
                )
            )

        if MANIFEST_FILE in declared_files:
            raise Refused(
                fault(
                    "integrity",
                    f"{MANIFEST_FILE}.files",
                    "manifest `files` must not declare manifest.json itself",
                    MANIFEST_FILE,
                    "Re-export the account bundle.",
                )
            )

        actual_payload_names = seen - {MANIFEST_FILE}
        declared_names = set(declared_files.keys())

        extra = sorted(actual_payload_names - declared_names)
        if extra:
            raise Refused(
                fault(
                    "integrity",
                    extra[0],
                    "bundle contains undeclared file(s) not listed in manifest.json",
                    extra,
                    "Reject tampered bundles and re-export cleanly.",
                )
            )

        missing = sorted(declared_names - actual_payload_names)
        if missing:
            raise Refused(
                fault(
                    "integrity",
                    missing[0],
                    "manifest.json declares file(s) missing from the zip archive",
                    missing,
                    "Re-export the account bundle: archive is incomplete.",
                )
            )

        payload: dict[str, bytes] = {}
        for arcname in sorted(declared_names):
            if not _is_allowed_payload_arcname(arcname):
                raise Refused(
                    fault(
                        "security",
                        arcname,
                        "bundle entry path is outside allowed bundle prefixes",
                        arcname,
                        "Reject untrusted bundles.",
                    )
                )
            meta = declared_files[arcname]
            if not isinstance(meta, dict):
                raise Refused(
                    fault(
                        "integrity",
                        f"{MANIFEST_FILE}.files.{arcname}",
                        "manifest file entry must be an object with `sha256` and `bytes`",
                        type(meta).__name__,
                        "Re-export the account bundle.",
                    )
                )
            expected_sha = meta.get("sha256")
            expected_bytes = meta.get("bytes")
            if (
                not isinstance(expected_sha, str)
                or not _SHA256_RE.fullmatch(expected_sha)
                or isinstance(expected_bytes, bool)
                or not isinstance(expected_bytes, int)
                or expected_bytes < 0
            ):
                raise Refused(
                    fault(
                        "integrity",
                        f"{MANIFEST_FILE}.files.{arcname}",
                        "manifest entry must declare a 64-hex `sha256` and non-negative integer `bytes`",
                        meta,
                        "Re-export the account bundle.",
                    )
                )

            try:
                raw = zf.read(arcname)
            except (zipfile.BadZipFile, RuntimeError, zlib.error):
                raise Refused(
                    fault(
                        "integrity",
                        arcname,
                        "bundle file entry could not be decompressed cleanly",
                        arcname,
                        "Re-export the account bundle: archive data is corrupted.",
                    )
                ) from None

            if len(raw) != expected_bytes:
                raise Refused(
                    fault(
                        "integrity",
                        arcname,
                        f"file size mismatch for `{arcname}` (expected {expected_bytes} bytes, got {len(raw)})",
                        len(raw),
                        "Reject tampered or truncated bundle and re-export cleanly.",
                    )
                )

            actual_sha = _sha256_bytes(raw)
            if actual_sha != expected_sha:
                raise Refused(
                    fault(
                        "integrity",
                        arcname,
                        f"SHA-256 mismatch for `{arcname}`",
                        actual_sha,
                        "Reject tampered or corrupted bundle and re-export cleanly.",
                    )
                )
            payload[arcname] = raw

    # Validate account/account.json schema and consistency with manifest.
    if "account/account.json" not in payload:
        raise Refused(
            fault(
                "integrity",
                "account/account.json",
                "bundle must contain account/account.json",
                None,
                "Re-export the account bundle.",
            )
        )
    try:
        account_record = json.loads(payload["account/account.json"].decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused(
            fault(
                "integrity",
                "account/account.json",
                "account/account.json must be valid UTF-8 JSON",
                None,
                "Re-export the account bundle.",
            )
        ) from None
    if not isinstance(account_record, dict) or account_record.get("version") != accounts.ACCOUNT_VERSION:
        raise Refused(
            fault(
                "version",
                "account/account.json",
                f"this version reads account version {accounts.ACCOUNT_VERSION}",
                account_record.get("version") if isinstance(account_record, dict) else None,
                "Export the account with a compatible version.",
                allowed=[accounts.ACCOUNT_VERSION],
            )
        )
    if (acc_errors := shape.faults(account_record, accounts.ACCOUNT, what="account/account.json")):
        raise Refused(*acc_errors)
    if account_record["id"] != manifest_account_id:
        raise Refused(
            fault(
                "integrity",
                "account/account.json",
                "account.json `id` must match manifest.json `account_id`",
                account_record["id"],
                "Reject inconsistent bundle and re-export cleanly.",
            )
        )

    # Validate board.json records inside bundle.
    boards = _boards_in_payload(payload)
    for board_id in boards:
        arcname = f"account/boards/{board_id}/board.json"
        try:
            board_rec = json.loads(payload[arcname].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise Refused(
                fault("integrity", arcname, "board.json must be valid UTF-8 JSON", None, "Re-export the bundle.")
            ) from None
        if not isinstance(board_rec, dict) or board_rec.get("version") != files.BOARD_VERSION:
            raise Refused(
                fault(
                    "version",
                    arcname,
                    f"this version reads board version {files.BOARD_VERSION}",
                    board_rec.get("version") if isinstance(board_rec, dict) else None,
                    "Export the bundle with a compatible version.",
                    allowed=[files.BOARD_VERSION],
                )
            )
        if (b_errors := shape.faults(board_rec, files.BOARD, what=arcname)):
            raise Refused(*b_errors)
        if board_rec["id"] != board_id:
            raise Refused(
                fault(
                    "integrity",
                    arcname,
                    "board.json `id` must match its board folder name",
                    board_rec["id"],
                    "Re-export the bundle.",
                )
            )

    # Validate consent JSON records inside bundle.
    people = _people_in_payload(payload)
    for person_id in people:
        arcname = f"people/{person_id}.json"
        try:
            person_rec = json.loads(payload[arcname].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise Refused(
                fault("integrity", arcname, "consent record must be valid UTF-8 JSON", None, "Re-export the bundle.")
            ) from None
        if not isinstance(person_rec, dict):
            raise Refused(
                fault("integrity", arcname, "consent record must be a JSON object", type(person_rec).__name__, "Re-export the bundle.")
            )
        if "id" in person_rec and person_rec["id"] != person_id:
            raise Refused(
                fault(
                    "integrity",
                    arcname,
                    "consent record `id` must match its filename",
                    person_rec["id"],
                    "Re-export the bundle.",
                )
            )

    # Validate portable episodes dump.
    episodes = _validate_episodes(payload[EPISODES_FILE]) if EPISODES_FILE in payload else []

    # Enforce memory & playbook hygiene BEFORE returning anything to caller.
    _check_bundle_memory_hygiene(payload)

    inspected = {
        "manifest": manifest,
        "account_record": account_record,
        "boards": boards,
        "episodes": episodes,
        "people": people,
    }
    return inspected, payload


# --- Public API ----------------------------------------------------------------------------------


def export_account(
    ws: Workspace,
    account_id: str,
    dest_path: str | Path,
    *,
    include_runs: bool = False,
    include_user_memory: bool = False,
) -> dict:
    """Export one Account into a portable, integrity-checked, deterministic `.zip` bundle."""
    top = ws.top
    acc_record = accounts.get(top, account_id)
    acc_ws = top.for_account(account_id)

    payload = _collect_account_files(acc_ws.root, include_runs=include_runs)

    # Ensure ACCOUNT.md, every board's INSTRUCTIONS.md, and optional USER.md pass hygiene before packing.
    if include_user_memory:
        user_path = top.path(memory.USER_MEMORY_FILE)
        if user_path.is_file() and not user_path.is_symlink():
            payload[_USER_MEMORY_ARC] = user_path.resolve().read_bytes()

    _check_bundle_memory_hygiene(payload, context_prefix=f"accounts/{account_id}/")

    # Export SQLite episodes portably as JSON rather than raw database binaries.
    episodes = _dump_episodes(acc_ws, read_only=False)
    payload[EPISODES_FILE] = (json.dumps(episodes, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    # Export any referenced consent records from shared `people/`.
    people_payload = _collect_referenced_people(top, payload)
    payload.update(people_payload)

    boards = _boards_in_payload(payload)
    people_ids = _people_in_payload(payload)

    files_meta = {
        arcname: {"sha256": _sha256_bytes(blob), "bytes": len(blob)}
        for arcname, blob in sorted(payload.items())
    }
    manifest = {
        "version": BUNDLE_VERSION,
        "account_id": account_id,
        "account_name": acc_record["name"],
        "exported_at": workspace.now(),
        "include_runs": bool(include_runs),
        "counts": {
            "files": len(files_meta),
            "boards": len(boards),
            "episodes": len(episodes),
            "people": len(people_ids),
        },
        "files": files_meta,
    }
    manifest_bytes = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")

    dest = Path(dest_path).expanduser().resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(f".{dest.name}.{workspace.token()}.part")

    try:
        with part.open("wb") as raw_handle:
            with zipfile.ZipFile(raw_handle, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
                entries: list[tuple[str, bytes]] = [(MANIFEST_FILE, manifest_bytes)]
                entries.extend(sorted(payload.items()))
                for arcname, blob in entries:
                    zinfo = zipfile.ZipInfo(filename=arcname, date_time=_FIXED_ZIP_TIME)
                    zinfo.compress_type = zipfile.ZIP_DEFLATED
                    zinfo.external_attr = 0o100644 << 16
                    zf.writestr(zinfo, blob)
            raw_handle.flush()
            os.fsync(raw_handle.fileno())
        os.replace(part, dest)
    except Exception:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass
        raise

    bundle_sha256 = _sha256_bytes(dest.read_bytes())
    return {
        "ok": True,
        "bundle": str(dest),
        "account_id": account_id,
        "account_name": acc_record["name"],
        "files": len(files_meta),
        "boards": boards,
        "episodes": len(episodes),
        "people": len(people_ids),
        "sha256": bundle_sha256,
    }


def inspect_bundle(bundle_path: str | Path) -> dict:
    """Safely validate a bundle archive (paths, checksums, schemas, and memory hygiene) without writing."""
    inspected, _ = _inspect_bundle_with_payload(bundle_path)
    return inspected


def diff_account(ws: Workspace, bundle_path: str | Path, *, account_id: str | None = None) -> dict:
    """Compare an export bundle against a target workspace read-only (writes zero files)."""
    inspected, payload = _inspect_bundle_with_payload(bundle_path)
    top = ws.top
    source_account_id = inspected["manifest"]["account_id"]

    if account_id is not None:
        if not isinstance(account_id, str) or not _ACCOUNT_ID_RE.fullmatch(account_id):
            raise Refused(
                fault(
                    "shape",
                    "account_id",
                    "`account_id` must be a valid account identifier",
                    account_id,
                    "Provide an account id like `a_12345678` or omit `account_id`.",
                )
            )
        target_account_id = account_id
    else:
        target_account_id = source_account_id

    exists = target_account_id in accounts.ids(top)
    existing_boards = set(accounts.board_ids(top, target_account_id)) if exists else set()

    incoming_boards = list(inspected["boards"])
    boards_added = [b for b in incoming_boards if b not in existing_boards]
    boards_existing = [b for b in incoming_boards if b in existing_boards]

    incoming_mem_bytes = payload.get(f"account/{memory.ACCOUNT_MEMORY_FILE}", b"")
    incoming_chars = len(incoming_mem_bytes.decode("utf-8"))
    if exists:
        acc_ws = top.for_account(target_account_id)
        cur_mem_path = acc_ws.path(memory.ACCOUNT_MEMORY_FILE)
        current_chars = len(acc_ws.read_text(cur_mem_path)) if cur_mem_path.is_file() else 0
        existing_keys = {_episode_key(ep) for ep in _dump_episodes(acc_ws, read_only=True)}
    else:
        current_chars = 0
        existing_keys = set()

    seen_keys = set(existing_keys)
    new_episodes = 0
    for ep in inspected["episodes"]:
        key = _episode_key(ep)
        if key not in seen_keys:
            seen_keys.add(key)
            new_episodes += 1

    people_added = [
        pid for pid in inspected["people"] if not top.path("people", f"{pid}.json").is_file()
    ]

    return {
        "exists": exists,
        "target_account_id": target_account_id,
        "source_account_id": source_account_id,
        "boards_added": boards_added,
        "boards_existing": boards_existing,
        "memory_chars": {
            "current": current_chars,
            "incoming": incoming_chars,
        },
        "new_episodes": new_episodes,
        "people_added": people_added,
    }


def import_account(
    ws: Workspace,
    bundle_path: str | Path,
    *,
    conflict_policy: str = "skip",
    new_name: str | None = None,
    restore_user_memory: bool = False,
) -> dict:
    """Validate and import a portable Account bundle into `ws` with conflict handling and FTS5 re-indexing."""
    if conflict_policy not in CONFLICT_POLICIES:
        raise Refused(
            fault(
                "shape",
                "conflict_policy",
                "`conflict_policy` must be one of the supported policies",
                conflict_policy,
                f"Set `conflict_policy` to one of: {', '.join(CONFLICT_POLICIES)}.",
                allowed=list(CONFLICT_POLICIES),
            )
        )
    if new_name is not None and (not isinstance(new_name, str) or not new_name.strip()):
        raise Refused(
            fault(
                "shape",
                "new_name",
                "`new_name` must be a non-empty string when provided",
                new_name,
                "Provide a non-empty account name or omit `new_name`.",
            )
        )

    # Full validation BEFORE any workspace mutation or lock creation.
    inspected, payload = _inspect_bundle_with_payload(bundle_path)

    acc_mem_arc = f"account/{memory.ACCOUNT_MEMORY_FILE}"
    if acc_mem_arc in payload:
        acc_mem_text = payload[acc_mem_arc].decode("utf-8")
        memory.check_hygiene(acc_mem_text, field=memory.ACCOUNT_MEMORY_FILE)
        if len(acc_mem_text) > memory.ACCOUNT_LIMIT:
            over_by = len(acc_mem_text) - memory.ACCOUNT_LIMIT
            raise Refused(
                fault(
                    "limit",
                    memory.ACCOUNT_MEMORY_FILE,
                    f"{memory.ACCOUNT_MEMORY_FILE} exceeds the {memory.ACCOUNT_LIMIT}-char cap "
                    f"({len(acc_mem_text)}/{memory.ACCOUNT_LIMIT}, over by {over_by})",
                    {"chars": len(acc_mem_text), "limit": memory.ACCOUNT_LIMIT, "over_by": over_by},
                    f"Consolidate {memory.ACCOUNT_MEMORY_FILE} to at most {memory.ACCOUNT_LIMIT} chars before importing.",
                )
            )

    if restore_user_memory and _USER_MEMORY_ARC in payload:
        user_mem_text = payload[_USER_MEMORY_ARC].decode("utf-8")
        memory.check_hygiene(user_mem_text, field=memory.USER_MEMORY_FILE)
        if len(user_mem_text) > memory.USER_LIMIT:
            over_by = len(user_mem_text) - memory.USER_LIMIT
            raise Refused(
                fault(
                    "limit",
                    memory.USER_MEMORY_FILE,
                    f"{memory.USER_MEMORY_FILE} exceeds the {memory.USER_LIMIT}-char cap "
                    f"({len(user_mem_text)}/{memory.USER_LIMIT}, over by {over_by})",
                    {"chars": len(user_mem_text), "limit": memory.USER_LIMIT, "over_by": over_by},
                    f"Consolidate {memory.USER_MEMORY_FILE} to at most {memory.USER_LIMIT} chars before importing.",
                )
            )

    top = ws.top
    source_id = inspected["manifest"]["account_id"]
    source_record = dict(inspected["account_record"])
    exists = source_id in accounts.ids(top)

    if exists and conflict_policy == "skip":
        return {
            "ok": True,
            "action": "skipped",
            "account_id": source_id,
            "source_account_id": source_id,
            "boards": [],
            "episodes_imported": 0,
            "people_imported": 0,
            "files_written": 0,
            "reason": "account already exists",
        }

    if not exists:
        action = "imported"
        target_id = source_id
        target_record = dict(source_record)
        if new_name is not None:
            target_record["name"] = new_name.strip()
    elif conflict_policy == "rename":
        action = "renamed"
        target_id = top.mint("accounts", "a")
        target_record = dict(source_record)
        target_record["id"] = target_id
        target_record["name"] = new_name.strip() if new_name is not None else f"{source_record['name']} (imported)"
    else:
        action = "merged"
        target_id = source_id
        target_record = None

    acc_ws = top.for_account(target_id)
    files_written = 0
    people_imported = 0

    with top.lease(accounts.scope(target_id)):
        if action in ("imported", "renamed"):
            assert target_record is not None
            accounts.save(top, target_record)
            files_written += 1
            for sub in ("boards", "runs", "cast"):
                acc_ws.path(sub).mkdir(parents=True, exist_ok=True)
            for arcname, blob in sorted(payload.items()):
                if not arcname.startswith("account/"):
                    continue
                rel = arcname[len("account/"):]
                if rel == "account.json":
                    continue
                acc_ws.write(acc_ws.path(rel), blob)
                files_written += 1
            imported_boards = list(inspected["boards"])
        else:
            for sub in ("boards", "runs", "cast"):
                acc_ws.path(sub).mkdir(parents=True, exist_ok=True)
            existing_boards = set(accounts.board_ids(top, target_id))
            imported_boards = [b for b in inspected["boards"] if b not in existing_boards]
            for arcname, blob in sorted(payload.items()):
                if not arcname.startswith("account/"):
                    continue
                rel = arcname[len("account/"):]
                if rel == "account.json":
                    continue
                parts = rel.split("/")
                if len(parts) >= 2 and parts[0] == "boards" and parts[1] in existing_boards:
                    continue
                dest = acc_ws.path(rel)
                if dest.exists():
                    continue
                acc_ws.write(dest, blob)
                files_written += 1

        # Restore referenced consent records without overwriting existing local records.
        for person_id in inspected["people"]:
            arcname = f"people/{person_id}.json"
            dest = top.path("people", f"{person_id}.json")
            if dest.exists():
                continue
            top.write(dest, payload[arcname])
            people_imported += 1
            files_written += 1

        # Optionally restore USER.md only when currently missing or empty.
        if restore_user_memory and _USER_MEMORY_ARC in payload:
            user_path = top.path(memory.USER_MEMORY_FILE)
            current_user_text = top.read_text(user_path) if user_path.is_file() else ""
            if not current_user_text.strip():
                incoming_user_text = payload[_USER_MEMORY_ARC].decode("utf-8")
                if incoming_user_text:
                    top.write(user_path, incoming_user_text)
                    files_written += 1

    # Re-index imported episodes through `core.memory` so FTS5 recall works immediately.
    episodes_imported = 0
    if inspected["episodes"]:
        existing_keys = (
            {_episode_key(ep) for ep in _dump_episodes(acc_ws, read_only=True)}
            if action == "merged"
            else set()
        )
        for ep in inspected["episodes"]:
            key = _episode_key(ep)
            if action == "merged" and key in existing_keys:
                continue
            if ep["kind"] == "verdict":
                memory.index_verdict(
                    top,
                    target_id,
                    run_id=ep["run_id"],
                    output_id=ep["output_id"],
                    output_format=ep["output_format"],
                    status=ep["status"],
                    said=ep["said"],
                    ratings=ep["ratings"],
                    board_id=ep["board_id"],
                    at=ep["at"],
                )
            else:
                memory.index_run(
                    top,
                    target_id,
                    run_id=ep["run_id"],
                    output_format=ep["output_format"],
                    status=ep["status"],
                    summary=ep["summary"],
                    board_id=ep["board_id"],
                    at=ep["at"],
                )
            existing_keys.add(key)
            episodes_imported += 1

    return {
        "ok": True,
        "action": action,
        "account_id": target_id,
        "source_account_id": source_id,
        "boards": imported_boards,
        "episodes_imported": episodes_imported,
        "people_imported": people_imported,
        "files_written": files_written,
    }
