"""Storage boundary for tenant workspaces.

Every tenant file read and write passes through a Storage implementation. On a laptop this is
`LocalStorage` rooted at one folder with strict confinement (no path traversal, no escaping
symlinks, atomic writes). On a hosted service, a cloud implementation backs the exact same
interface with object storage and database rows.

Adapters import nothing from `core/`.
"""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from typing import Protocol, runtime_checkable


class UnsafePathError(ValueError):
    """Raised when a relative path attempts to escape the tenant storage root."""


@runtime_checkable
class Storage(Protocol):
    """Minimal storage contract shared by local folders and cloud tenant prefixes."""

    def exists(self, rel: str) -> bool: ...
    def read_bytes(self, rel: str) -> bytes: ...
    def read_text(self, rel: str) -> str: ...
    def read_json(self, rel: str): ...
    def write_bytes(self, rel: str, data: bytes) -> str: ...
    def write_text(self, rel: str, text: str) -> str: ...
    def write_json(self, rel: str, obj) -> str: ...
    def delete(self, rel: str) -> bool: ...
    def list_dir(self, rel: str = "") -> list[str]: ...
    def glob(self, pattern: str) -> list[str]: ...
    def mkdir(self, rel: str, *, exist_ok: bool = True) -> None: ...


def normalize_rel(rel: str) -> str:
    """Validate and normalize a tenant-relative POSIX path.

    Rejects absolute paths, parent traversal (`..`), drive prefixes, and NUL bytes.
    """
    if not isinstance(rel, str):
        raise UnsafePathError(f"path must be a string; got {type(rel).__name__}")
    if "\x00" in rel:
        raise UnsafePathError("path contains NUL byte")
    cleaned = rel.replace("\\", "/")
    if cleaned.startswith("/") or (len(cleaned) >= 2 and cleaned[1] == ":"):
        raise UnsafePathError(f"absolute path is forbidden: {rel!r}")
    parts = [p for p in cleaned.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise UnsafePathError(f"path traversal is forbidden: {rel!r}")
    return "/".join(parts)


class LocalStorage:
    """Filesystem-backed tenant storage confined strictly under `root`."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()

    def resolve_path(self, rel: str = "") -> Path:
        """Resolve `rel` under `self.root` and verify it cannot escape via symlinks.

        Works cleanly even before `self.root` exists on disk: walks each segment under `self.root`
        and verifies any existing segment or symlink resolves inside `self.root`.
        """
        norm = normalize_rel(rel)
        target = (self.root / norm) if norm else self.root
        if not norm:
            return self.root
        cursor = self.root
        for part in norm.split("/"):
            cursor = cursor / part
            if cursor.is_symlink() or cursor.exists():
                try:
                    cursor.resolve().relative_to(self.root)
                except ValueError:
                    raise UnsafePathError(f"path escapes workspace root via symlink: {rel!r}") from None
        try:
            target.resolve().relative_to(self.root)
        except ValueError:
            raise UnsafePathError(f"path escapes workspace root: {rel!r}") from None
        return target

    def exists(self, rel: str) -> bool:
        return self.resolve_path(rel).exists()

    def read_bytes(self, rel: str) -> bytes:
        return self.resolve_path(rel).read_bytes()

    def read_text(self, rel: str) -> str:
        return self.resolve_path(rel).read_text(encoding="utf-8")

    def read_json(self, rel: str):
        return json.loads(self.read_text(rel))

    def write_bytes(self, rel: str, data: bytes) -> str:
        norm = normalize_rel(rel)
        if not norm:
            raise UnsafePathError("cannot write bytes to workspace root")
        path = self.resolve_path(norm)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Re-check parent after mkdir in case an intermediate symlink was swapped.
        path = self.resolve_path(norm)
        part = path.with_name(f".{path.name}.{secrets.token_hex(4)}.part")
        with part.open("wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(part, path)
        return norm

    def write_text(self, rel: str, text: str) -> str:
        return self.write_bytes(rel, text.encode("utf-8"))

    def write_json(self, rel: str, obj) -> str:
        return self.write_text(rel, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")

    def delete(self, rel: str) -> bool:
        norm = normalize_rel(rel)
        if not norm:
            raise UnsafePathError("cannot delete workspace root")
        path = self.resolve_path(norm)
        if path.is_file() or path.is_symlink():
            path.unlink()
            return True
        return False

    def list_dir(self, rel: str = "") -> list[str]:
        path = self.resolve_path(rel)
        if not path.is_dir():
            return []
        return sorted(entry.name for entry in path.iterdir() if not entry.name.startswith("."))

    def glob(self, pattern: str) -> list[str]:
        norm = normalize_rel(pattern)
        if not norm or not self.root.exists():
            return []
        found = []
        for match in sorted(self.root.glob(norm)):
            try:
                match.resolve().relative_to(self.root)
            except ValueError:
                continue
            found.append(match.relative_to(self.root).as_posix())
        return found

    def mkdir(self, rel: str, *, exist_ok: bool = True) -> None:
        path = self.resolve_path(rel)
        path.mkdir(parents=True, exist_ok=exist_ok)


class MemoryStorage:
    """In-memory Storage implementation for fast unit tests and cloud contract verification."""

    def __init__(self) -> None:
        self._files: dict[str, bytes] = {}
        self._dirs: set[str] = {""}

    def exists(self, rel: str) -> bool:
        norm = normalize_rel(rel)
        return norm in self._files or norm in self._dirs

    def read_bytes(self, rel: str) -> bytes:
        norm = normalize_rel(rel)
        if norm not in self._files:
            raise FileNotFoundError(norm)
        return self._files[norm]

    def read_text(self, rel: str) -> str:
        return self.read_bytes(rel).decode("utf-8")

    def read_json(self, rel: str):
        return json.loads(self.read_text(rel))

    def write_bytes(self, rel: str, data: bytes) -> str:
        norm = normalize_rel(rel)
        if not norm:
            raise UnsafePathError("cannot write bytes to workspace root")
        parts = norm.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            self._dirs.add("/".join(parts[:i]))
        self._files[norm] = bytes(data)
        return norm

    def write_text(self, rel: str, text: str) -> str:
        return self.write_bytes(rel, text.encode("utf-8"))

    def write_json(self, rel: str, obj) -> str:
        return self.write_text(rel, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")

    def delete(self, rel: str) -> bool:
        norm = normalize_rel(rel)
        if not norm:
            raise UnsafePathError("cannot delete workspace root")
        return self._files.pop(norm, None) is not None

    def list_dir(self, rel: str = "") -> list[str]:
        norm = normalize_rel(rel)
        prefix = f"{norm}/" if norm else ""
        names = set()
        for key in (*self._files.keys(), *self._dirs):
            if not key or not key.startswith(prefix):
                continue
            rest = key[len(prefix):]
            if rest:
                names.add(rest.split("/", 1)[0])
        return sorted(n for n in names if not n.startswith("."))

    def glob(self, pattern: str) -> list[str]:
        from fnmatch import fnmatchcase

        norm = normalize_rel(pattern)
        return sorted(k for k in self._files if fnmatchcase(k, norm))

    def mkdir(self, rel: str, *, exist_ok: bool = True) -> None:
        norm = normalize_rel(rel)
        if not exist_ok and norm in self._dirs:
            raise FileExistsError(norm)
        parts = norm.split("/") if norm else []
        for i in range(1, len(parts) + 1):
            self._dirs.add("/".join(parts[:i]))
