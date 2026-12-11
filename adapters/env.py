"""Credentials and host settings for the platform adapters.

Read from the process environment or `.env` files (`ROOT/.env`, `~/.local/share/openclips/.env`,
`OPENCLIPS_PLUGIN_DATA/.env`, `OPENCLIPS_WORKSPACE/.env`, `$PWD/.env`, or `OPENCLIPS_ENV_FILE`);
a value never leaves this module in a message, a log line or an exception.

`.env` files are stat-cached and automatically reloaded when modified on disk so updating an API
key in `.env` takes effect on the next call without restarting the MCP server.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_ROOT = ROOT
_lock = threading.Lock()
_file: dict[str, str] | None = None
_loaded_by_module: dict[str, str] | None = None
_file_sig: tuple[tuple[str, int, int], ...] | None = None
_file_mtime_ns: int = 0
_PROCESS_START_NS = time.time_ns()
_STARTUP_ENV: dict[str, str] = dict(os.environ)


def default_data_dir() -> Path:
    """Default persistent OpenClips user data directory (`~/.local/share/openclips` or `$XDG_DATA_HOME/openclips`)."""
    xdg = (os.environ.get("XDG_DATA_HOME") or "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return base / "openclips"


def _candidate_paths() -> list[Path]:
    """Candidate `.env` files in lowest-to-highest precedence order."""
    paths: list[Path] = []
    # In tests (`ROOT` monkeypatched) or local repo checkouts (`pyproject.toml` beside `ROOT`), read `ROOT/.env`.
    # In installed wheel environments (`ROOT` is `site-packages`), skip `site-packages/.env`.
    if ROOT != _DEFAULT_ROOT or (ROOT / "pyproject.toml").is_file():
        paths.append(ROOT / ".env")
    # When tests monkeypatch `ROOT` to a temporary directory, do not leak host/cwd `.env` files.
    if ROOT == _DEFAULT_ROOT:
        paths.append(default_data_dir() / ".env")
        for env_name in ("OPENCLIPS_PLUGIN_DATA", "CLAUDE_PLUGIN_DATA", "PLUGIN_DATA", "OPENCLIPS_WORKSPACE"):
            raw = (os.environ.get(env_name) or "").strip()
            if raw and "${" not in raw:
                paths.append(Path(raw).expanduser() / ".env")
        try:
            cwd = Path.cwd()
        except OSError:
            cwd = None
        if cwd is not None:
            paths.append(cwd / ".env")
    explicit = (os.environ.get("OPENCLIPS_ENV_FILE") or "").strip()
    if explicit:
        paths.append(Path(explicit).expanduser())
    # Deduplicate preserving last (highest-precedence) position.
    unique: list[Path] = []
    seen: set[str] = set()
    for p in reversed(paths):
        key = str(p)
        if key not in seen:
            seen.add(key)
            unique.append(p)
    unique.reverse()
    return unique


def search_paths() -> list[str]:
    """Candidate `.env` paths inspected at runtime (paths only, never secret values)."""
    return [str(p) for p in _candidate_paths()]


def _parse_dotenv(path: Path) -> dict[str, str]:
    loaded: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export ") and "=" in line[7:]:
            line = line[7:].strip()
        key, _, value = line.partition("=")
        k = key.strip()
        if not k:
            continue
        loaded[k] = value.strip().strip('"').strip("'")
    return loaded


def _dotenv() -> tuple[dict[str, str], bool, int]:
    """Return `(values, is_live_disk, newest_mtime_ns)` with stat-cached automatic reload.

    If a test explicitly monkeypatches `_file` to another dict object, that dict is returned
    verbatim so test isolation is preserved.
    """
    global _file, _loaded_by_module, _file_sig, _file_mtime_ns
    with _lock:
        if _file is not None and _file is not _loaded_by_module:
            return _file, False, 0
        paths = _candidate_paths()
        sig_items: list[tuple[str, int, int]] = []
        newest = 0
        for p in paths:
            try:
                st = p.stat()
                if p.is_file():
                    sig_items.append((str(p), st.st_mtime_ns, st.st_size))
                    if st.st_mtime_ns > newest:
                        newest = st.st_mtime_ns
                else:
                    sig_items.append((str(p), -1, -1))
            except OSError:
                sig_items.append((str(p), -1, -1))
        sig = tuple(sig_items)
        if _file is None or sig != _file_sig:
            merged: dict[str, str] = {}
            for p, (_, mtime, _) in zip(paths, sig):
                if mtime >= 0:
                    try:
                        merged.update(_parse_dotenv(p))
                    except OSError:
                        pass
            _file = merged
            _loaded_by_module = merged
            _file_sig = sig
            _file_mtime_ns = newest
        return _file, True, _file_mtime_ns


def reload() -> None:
    """Force the next `get()` call to re-read `.env` files from disk."""
    global _file, _loaded_by_module, _file_sig, _file_mtime_ns
    with _lock:
        _file = None
        _loaded_by_module = None
        _file_sig = None
        _file_mtime_ns = 0


def get(key: str) -> str:
    """One setting, or "" when it is not set.

    Process environment wins over `.env`, except when a `.env` file was modified after process
    start while the process environment still holds its original startup value (live key reload).
    """
    dotenv, is_live, mtime_ns = _dotenv()
    env_val = os.environ.get(key)
    dot_val = dotenv.get(key, "")
    if is_live and dot_val and mtime_ns > _PROCESS_START_NS:
        if env_val is None or env_val == _STARTUP_ENV.get(key):
            return dot_val
    return env_val or dot_val


def require(key: str) -> str:
    value = get(key)
    if not value:
        raise RuntimeError(f"{key} is not set. Add it to .env; .env.example lists the names.")
    return value


def missing(keys) -> list[str]:
    """The names in `keys` that have no value. Names only."""
    return [k for k in keys if not get(k)]
