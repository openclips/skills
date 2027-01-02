"""The laptop's body of what the core asks of its host. A hosted product gives its own body of
the same calls: its sign-in for `who`, and its queue's lease for `lease`.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from adapters import env

try:
    import fcntl
except ImportError:   # Windows
    fcntl = None
    import msvcrt

HOME = Path(__file__).resolve().parent.parent   # the folder from which the core's packages are imported
# The laptop runs a job in a child process of the same core. This is its command, and no import.
WORKER = "core.work"


def setting(name: str) -> str:
    """One setting of this host that is no key and lies where its keys lie, such as the
    account's own id of a model: from the environment, else from the project's `.env`. Empty
    when it is not set. The value is the host's data: it goes into a request and into the job's
    record in the workspace, and into nothing that git holds."""
    return env.get(name)


class Lease:
    """One writer's hold on a board or a run. It ends when it is released, or when its holder dies."""

    def __init__(self, handle):
        self._handle = handle

    def release(self) -> None:
        self._handle.close()


class Local:
    """One user on one machine: the workspace is a folder, and whoever owns the folder is the user."""

    near = True   # whoever asks sits at this machine, so a page of it opens in their browser. A server for others says False.

    def __init__(self, folder: str | Path, *, wait_s: float = 5.0, sync_video: bool | None = None):
        self.folder = Path(folder).expanduser().resolve()
        self.wait_s = wait_s
        if sync_video is None:
            raw_sync = str(env.get("OPENCLIPS_SYNC_RENDER") or "").strip().lower()
            self.sync_video = raw_sync in ("1", "true", "yes", "on")
        else:
            self.sync_video = bool(sync_video)

    def who(self) -> dict:
        return {"user": "local", "workspace": "local"}

    def lease(self, name: str, seconds: float, wait: float | None = None) -> Lease | None:
        """A lease on `name`, or None when another writer still holds it after `wait` seconds
        (after `wait_s` when none is given; 0 only asks whether it is free).

        It is a file lock, so the system ends it with its holder and `seconds` is not needed
        here: a hosted lease, which no system ends, runs out after that time.
        """
        path = self.folder / ".locks" / (name.replace("/", "-") + ".lock")
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("w")
        deadline = time.monotonic() + (self.wait_s if wait is None else wait)
        while True:
            try:
                if fcntl:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                return Lease(handle)
            except (BlockingIOError, PermissionError):
                if time.monotonic() >= deadline:
                    handle.close()
                    return None
                time.sleep(0.05)

    def spawn(self, job: str) -> None:
        """Run this job's record, or this drawing of a run (`draw-<run>`), to its end after the
        call has returned: a child process that outlives the call, in a session of its own, so
        that the command line ends while it draws. What it could not say in its record, it says
        in `.locks/work.log`. It starts in the folder of the core, so it is told which project
        the call came from: the settings in that project's `.env` are the job's too. The engine
        that draws for it is told that it runs on by itself: it stops half way otherwise, when it
        sees that the call has ended."""
        log = self.folder / ".locks" / "work.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as errors:
            subprocess.Popen([sys.executable, "-m", WORKER, "--workspace", str(self.folder), job], cwd=HOME,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True,
                             env={**os.environ, **env.for_child(), "HYPERFRAMES_RENDER_DETACHED": "1"})

    def hold(self, job: str, usd: float) -> str | None:
        """Hold a job's estimate before it is sent. None when the money is held, else the limit
        or the balance that refused. A laptop has no wallet: the provider's own account pays."""
        return None

    def settle(self, job: str, usd: float) -> None:
        """Charge what the job cost and release the rest of its hold. Nothing to do on a laptop."""
