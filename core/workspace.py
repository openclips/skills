"""The workspace: everything that belongs to one tenant, behind a Storage adapter and a Host.

Every path of the core is confined strictly inside the workspace root (no traversal, no escaping
symlinks), and every stored file is written whole or not at all. An `Account` gets a scoped
`Workspace` view via `ws.for_account(account_id)` rooted at `accounts/<account_id>/` while
sharing the parent workspace's Host (with account-scoped leases) and Consent store (`people/`).
"""
from __future__ import annotations

import calendar
import json
import os
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

from adapters.storage import LocalStorage, Storage, UnsafePathError, normalize_rel
from core.answer import Refused, fault

ENV = "OPENCLIPS_WORKSPACE"   # names the workspace folder when a command does not
LEASE_S = 30.0   # the longest a call may hold a board, account or run: one call answers within this time


def now() -> str:
    """The time of a record, to the second, in UTC."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def age(at: str) -> float:
    """How many seconds ago a record's time was."""
    return time.time() - calendar.timegm(time.strptime(at, "%Y-%m-%dT%H:%M:%SZ"))


def token() -> str:
    """The part of an id that names nothing: eight random hex digits."""
    return secrets.token_hex(4)


def folder_in(words: list[str]) -> tuple[str | None, list[str]]:
    """The workspace folder that a command names, and the command's words without it. The folder
    is never an argument of a tool: it comes as `--workspace <folder>`, or from the environment."""
    for i, word in enumerate(words):
        if word == "--workspace" and i + 1 < len(words):
            return words[i + 1], words[:i] + words[i + 2:]
        if word.startswith("--workspace="):
            return word.partition("=")[2], words[:i] + words[i + 1:]
    return os.environ.get(ENV), words


class Workspace:
    """One tenant's workspace (or an Account-scoped view inside it) backed by Storage and Host."""

    def __init__(
        self,
        folder: str | Path,
        host,
        *,
        storage: Storage | None = None,
        parent: Workspace | None = None,
        account_id: str | None = None,
    ):
        self.root = Path(folder).expanduser().resolve()
        self.host = host
        self.storage: Storage = storage if storage is not None else LocalStorage(self.root)
        self.parent = parent
        self.account_id = account_id

    @property
    def top(self) -> Workspace:
        """The top-level Workspace (for shared Workspace resources like `USER.md` and `people/`)."""
        return self.parent.top if self.parent is not None else self

    def for_account(self, account_id: str) -> Workspace:
        """Return an Account-scoped Workspace view rooted at `accounts/<account_id>/`.

        All boards, runs, cast, memory, and jobs created through this view stay confined inside
        `accounts/<account_id>/`, while leases are prefixed on the parent Host and `people/`
        consent records remain shared at the top Workspace.
        """
        root_ws = self.top
        acc_root = root_ws.path("accounts", account_id)
        return Workspace(acc_root, root_ws.host, storage=LocalStorage(acc_root), parent=root_ws, account_id=account_id)

    def path(self, *parts: str) -> Path:
        """A path confined inside this workspace. Traversal, absolute parts, and escaping symlinks are refused."""
        for part in parts:
            if not isinstance(part, str):
                raise ValueError(f"not a path inside the workspace: {part!r}")
            pieces = Path(part).parts
            if not pieces or Path(part).is_absolute() or ".." in pieces or "\x00" in part:
                raise ValueError(f"not a path inside the workspace: {part!r}")
        rel = "/".join(parts)
        if isinstance(self.storage, LocalStorage):
            try:
                return self.storage.resolve_path(rel)
            except UnsafePathError as exc:
                raise ValueError(str(exc)) from None
        try:
            norm = normalize_rel(rel)
        except UnsafePathError as exc:
            raise ValueError(str(exc)) from None
        return self.root.joinpath(norm) if norm else self.root

    def rel(self, path: Path) -> str:
        """A path as every answer gives it: from the workspace's root, with forward slashes."""
        return path.relative_to(self.root).as_posix()

    def read_text(self, path: Path) -> str:
        if isinstance(self.storage, LocalStorage):
            return self.storage.read_text(self.rel(path))
        return path.read_text(encoding="utf-8")

    def read_json(self, path: Path):
        if isinstance(self.storage, LocalStorage):
            return self.storage.read_json(self.rel(path))
        return json.loads(path.read_text(encoding="utf-8"))

    def write(self, path: Path, content: bytes | str) -> Path:
        """Write a whole file: a reader sees the old file or the new one, never a part."""
        data = content.encode("utf-8") if isinstance(content, str) else content
        if isinstance(self.storage, LocalStorage):
            self.storage.write_bytes(self.rel(path), data)
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(f".{path.name}.{token()}.part")
        with part.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, path)
        return path

    def write_json(self, path: Path, obj) -> Path:
        return self.write(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")

    def mint(self, folder: str, prefix: str) -> str:
        """Make `<folder>/<prefix>_<token>/` and return its id. The id holds no words. The folder
        is claimed by the mkdir itself, so two calls at once never get the same one."""
        while True:
            name = f"{prefix}_{token()}"
            try:
                self.path(folder, name).mkdir(parents=True)
                return name
            except FileExistsError:
                continue

    def who(self) -> dict:
        return self.host.who()

    def spawn(self, name: str) -> None:
        """Ask the host to run one background task (`<job>` or `draw-<run>`), scoped to this Account if set."""
        self.host.spawn(f"{self.account_id}:{name}" if self.account_id else name)

    @contextmanager
    def lease(self, name: str, wait: float | None = None):
        """Hold `name` (an account, a board or a run) as its one writer for the length of the block."""
        scoped = f"accounts/{self.account_id}/{name}" if self.account_id else name
        held = self.host.lease(scoped, LEASE_S) if wait is None else self.host.lease(
            scoped, LEASE_S, wait=min(wait, getattr(self.host, "wait_s", wait))
        )
        if held is None:
            raise Refused(fault("busy", name, "one call writes a board or a run at a time", name,
                                "Make the same call again in a few seconds."))
        try:
            yield
        finally:
            held.release()
