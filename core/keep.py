"""The finished film of a run in the Library of the person's workspace, and its earlier versions here.

The clips of a film are in the Library already, because the service made them. The film itself is cut
on this computer, so a person who opened the Library found the pieces and not the film. Once a film
holds its measured rows, it is saved there too (ADR-0016):

- by itself, when the run paid for work of a provider that has a Library. The film goes to the
  workspace that paid, and the question before that money said so. An **Account** that wants none
  of it says so once (`save_to_library: false`).
- a film that was made without any paid work leaves this computer only when a person asks for it
  (`render`, `action: save`), as nothing of its run has left before.

Each version is a file of its own there, by the checksum of its bytes, so a new cut never replaces an
earlier one. Here the film before the last build moves to `out/history/`.

The upload outlives the call that asked for it, as a drawing does (`core/draw.py`): the host runs
`save-<run>`, and `library.json` of the run says where each film stands: `saving`, `saved` or `failed`.
A film that could not be saved is still finished: nothing here ever fails a run.
"""
from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path

from adapters import library
from core import accounts, data, files, jobs, workspace
from core.answer import Refused
from core.workspace import Workspace

WORK = "save-"       # the name of this work as the host starts it: this, then the run's id
VERSION = 1
SAVE_S = 1800.0      # the longest a worker may hold the uploads of a run
GRACE_S = 20.0       # how long a worker that was asked for may take to start
WAIT_S = 6.0         # how long a call waits for the upload before it says that it is on its way
POLL_S = 0.25
MOST_VERSIONS = 10   # how many earlier films of one output stay here, besides those that a person judged


def work(run_id: str) -> str:
    return f"{WORK}{run_id}"


def of(name: str) -> str | None:
    """The run whose films a name of `work` saves, or None for another name."""
    found = re.fullmatch(rf"{re.escape(WORK)}({files.RUN_ID})", name)
    return found.group(1) if found else None


# --- the versions on this computer ---------------------------------------------------------------

def history(ws: Workspace, run_id: str, out_id: str) -> list[Path]:
    """The earlier films of one output, the oldest first."""
    folder = files.out_folder(ws, run_id) / "history"
    number = lambda path: int(path.stem.rsplit(".v", 1)[1])   # noqa: E731
    return sorted((p for p in folder.glob(f"{out_id}.v*.mp4") if p.stem.rsplit(".v", 1)[1].isdigit()), key=number)


def version(ws: Workspace, run_id: str, out_id: str) -> int:
    """The number of the film that stands in `out/` now."""
    before = history(ws, run_id, out_id)
    return int(before[-1].stem.rsplit(".v", 1)[1]) + 1 if before else 1


def set_aside(ws: Workspace, run_id: str, out_id: str, new: Path) -> Path | None:
    """Keep the film that stands in `out/` in its history too, before `new` takes its place. None when
    there is none, or when it is the same film. The one in `out/` stays until it is replaced, so a
    build that breaks half way loses nothing (`video_build._commit_result`)."""
    out = files.out_folder(ws, run_id) / f"{out_id}.mp4"
    if not out.is_file() or files.sha256(out) == files.sha256(new):
        return None
    kept = out.parent / "history" / f"{out_id}.v{version(ws, run_id, out_id)}.mp4"
    kept.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(out, kept)
    except OSError:   # a disk that knows no links
        shutil.copy2(out, kept)
    return kept


def let_go(ws: Workspace, run_id: str, out_id: str) -> None:
    """Remove the oldest films of an output beyond `MOST_VERSIONS`, and never one that a person judged."""
    old = history(ws, run_id, out_id)[:-MOST_VERSIONS]
    judged = {verdict["seen"] for verdict in files.verdicts(ws, run_id)["verdicts"]} if old else set()
    for path in old:
        if files.sha256(path) not in judged:
            path.unlink(missing_ok=True)


# --- the Library ---------------------------------------------------------------------------------

def _file(ws: Workspace, run_id: str) -> Path:
    return ws.path("runs", run_id, "library.json")


def films(ws: Workspace, run_id: str) -> list[dict]:
    """What the run's record says of each film that was saved, or was to be, the last one last."""
    path = _file(ws, run_id)
    return ws.read_json(path)["films"] if path.is_file() else []


def _write(ws: Workspace, run_id: str, rows: list[dict]) -> None:
    ws.write_json(_file(ws, run_id), {"version": VERSION, "films": rows})


def _lease(run_id: str) -> str:
    return f"runs/{run_id}/save"


def on(ws: Workspace) -> bool:
    """Whether the Account lets its films go to the Library by themselves. It does unless it said no."""
    return ws.account_id is None or accounts.get(ws.top, ws.account_id).get("save_to_library", True) is not False


def _paid_from(ws: Workspace, run_id: str) -> tuple[bool, str | None]:
    """Whether the run paid for work of a provider that has a Library, and the workspace that paid last."""
    found, payer = False, None
    for job in jobs.records(ws, f"runs/{run_id}"):
        record = data.model(job["model"])
        if job["state"] != "done" or record is None or not hasattr(data.adapter(record), "save_film"):
            continue
        found = True
        payer = str((job.get("handle") or {}).get("workspace_id") or ((job.get("quote") or {}).get("workspace") or {}).get("id") or "") or payer
    return found, payer


def told(ws: Workspace, plan: dict, rows: list[dict]) -> str:
    """The sentence of the question before money that says where the finished film goes. Empty when it goes nowhere."""
    if plan.get("kind") != "video" or not on(ws):
        return ""
    if not any((row.get("pays") or row.get("waits")) and row.get("model") and (record := data.model(row["model"])) and hasattr(data.adapter(record), "save_film") for row in rows):
        return ""
    return f" A film that is cut from this run is saved to the Library of the same workspace (under {library.FILM_SHELF}) once it is finished."


def save(ws: Workspace, run_id: str, *, asked: bool = False, wait_s: float | None = None) -> list[dict]:
    """See that the finished films of a run are in the Library, and say where each one stands. By itself
    it saves the films of a run that paid for its clips; with `asked` a person wants it, whatever the
    run paid. A film that is there is not sent again, and one that failed is tried again only when
    it is asked for. Empty when nothing is to be saved."""
    outputs = [out for out in files.run(ws, run_id).get("video_outputs") or ()
               if ws.path("runs", run_id, out["file"]).is_file() and not out.get("changed")]   # nobody wants the film from before a change
    if not outputs or not library.configured():
        return []
    paid, payer = _paid_from(ws, run_id)
    if not asked and not (paid and payer and on(ws)):   # by itself it goes where the clips were paid, and nowhere else
        return []
    with ws.lease(f"runs/{run_id}"):
        rows = films(ws, run_id)
        known = {row["sha256"]: row for row in rows}
        fresh = []
        for out in outputs:
            row = known.get(out["sha256"])
            if row and (row["state"] == "saved" or (row["state"] == "failed" and not asked) or _alive(ws, run_id, row)):
                continue
            fresh.append({"output": out["id"], "sha256": out["sha256"], "version": version(ws, run_id, out["id"]), "state": "saving",
                          **({"asked": True} if asked else {}), **({"workspace": payer} if payer else {}), "at": workspace.now()})
        if fresh:
            again = {row["sha256"] for row in fresh}
            _write(ws, run_id, [*(row for row in rows if row["sha256"] not in again), *fresh])
    if fresh:
        ws.spawn(work(run_id))
    now, until = {out["sha256"] for out in outputs}, time.monotonic() + (WAIT_S if wait_s is None else wait_s)
    while True:
        mine = [row for row in films(ws, run_id) if row["sha256"] in now]
        if all(row["state"] != "saving" for row in mine) or time.monotonic() >= until:
            return mine
        time.sleep(POLL_S)


def _alive(ws: Workspace, run_id: str, row: dict) -> bool:
    """Whether somebody still saves a film whose record says so: a worker holds the uploads, or can still start."""
    if row["state"] != "saving":
        return False
    held = ws.host.lease(f"accounts/{ws.account_id}/{_lease(run_id)}" if ws.account_id else _lease(run_id), SAVE_S, wait=0)
    if held is None:
        return True
    held.release()
    return workspace.age(row["at"]) < GRACE_S


def run(ws: Workspace, run_id: str, wait: float = 0.0) -> None:
    """The worker: send every film of the run that waits to be saved. What stops one is written in its record."""
    held = ws.host.lease(f"accounts/{ws.account_id}/{_lease(run_id)}" if ws.account_id else _lease(run_id), SAVE_S, wait=wait)
    if held is None:
        return
    try:
        while (row := next((row for row in films(ws, run_id) if row["state"] == "saving"), None)):
            if not row.get("asked") and not on(ws):   # the Account said no while the film waited
                _put(ws, run_id, row, None)
                continue
            try:
                end = {"state": "saved", **_send(ws, run_id, row)}
            except Exception as no:   # the film is finished and here: why it is not there is told, and no more
                why = f"{no}" if isinstance(no, (ValueError, RuntimeError, Refused)) else f"{type(no).__name__}: {no}"
                end = {"state": "failed", "why": why[:300] or type(no).__name__}
            _put(ws, run_id, row, end)
    finally:
        held.release()


def _put(ws: Workspace, run_id: str, row: dict, end: dict | None) -> None:
    """Write how the saving of a film ended, or take it off the record. Another call may hold the run for a while."""
    for last in (False, False, False, False, False, True):
        try:
            with ws.lease(f"runs/{run_id}"):
                rows = films(ws, run_id)
                _write(ws, run_id, [{**one, **(end or {}), "at": workspace.now()} if one["sha256"] == row["sha256"] else one
                                    for one in rows if end is not None or one["sha256"] != row["sha256"]])
                return
        except Refused:
            if last:
                raise


def _board_label(ws: Workspace, run_id: str, state: dict) -> str:
    """The board name from the run's plan (where `board` lives), falling back to `run_id` if gone."""
    board_id = None
    try:
        board_id = (files.plan(ws, run_id) or {}).get("board")
    except (Refused, FileNotFoundError, OSError, KeyError, ValueError):
        board_id = None
    board_id = board_id or state.get("board")
    if board_id:
        try:
            name = (files.board(ws, board_id) or {}).get("name")
            if name:
                return str(name)
        except (Refused, FileNotFoundError, OSError, KeyError, ValueError):
            pass
    return run_id


def _send(ws: Workspace, run_id: str, row: dict) -> dict:
    state = files.run(ws, run_id)
    out = next((one for one in state.get("video_outputs") or () if one["sha256"] == row["sha256"]), None)
    path = ws.path("runs", run_id, out["file"]) if out else None
    if path is None or not path.is_file():
        raise ValueError("another build replaced it before it was sent")
    board = _board_label(ws, run_id, state)
    account = f"{accounts.get(ws.top, ws.account_id)['name']}: " if ws.account_id else ""
    return library.save_film(path, sha256=row["sha256"], workspace_id=row.get("workspace"),
                             title=f"{account}{board}, version {row['version']}"[:255],
                             description=f"Finished film of {run_id}, {out['width']}x{out['height']}, {out['duration_s']:.1f} s")


def said(rows: list[dict]) -> tuple[str, list[str]]:
    """What an answer says of the films: a few words for its `did`, and a warning for each one that failed."""
    done = [row for row in rows if row["state"] == "saved"]
    going = [row for row in rows if row["state"] == "saving"]
    words = []
    if done:
        words.append(f"in the Library of workspace {done[-1]['workspace']}, under {library.FILM_SHELF} ("
                     + ", ".join(f"version {row['version']}, creative {row['creative_id']}" for row in done) + ")")
    if going:
        words.append("on its way to the Library: `render` (`action: save`) says when it is there")
    return "; ".join(words), [f"The film {row['output']} is finished and on this computer, and could not be saved to the Library: "
                              f"{row['why']} `render` (`action: save`) tries again." for row in rows if row["state"] == "failed"]
