"""The slow work of an Agent Tool on this computer: making a long clip ready before it has a price, and finishing a paid
one. It runs beside the call that asks for it (`core/work.py`), because an agent stops a command after two minutes and
the work may take longer. The call waits as long as it may, and the next one goes on with the same work.

Each piece lies in the folder `here` of its use, by a mark of all that decides it: `<mark>.todo.json` is what to do, and
`<mark>.json` what came of it. The files in them lie beside, by their checksum. So the same work is done once. Only what
was made is kept: a refusal can come from a passing fault of this computer, so the next call looks again."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import core
from adapters import given
from core import files, workspace
from core.workspace import LEASE_S, Workspace

FOLDER = "here"
LOOK_S = 0.25       # how often a call looks whether the work is done
START_S = 15.0      # how long a worker may take to begin. After that it is gone, such as when the computer was turned off
TRIES = 3           # how often the same work is begun when its worker ends without a word
_NAME = re.compile(r"here-(u_[0-9a-f]{16})-([0-9a-f]{16})")


class Later(Exception):
    """The work goes on, and the call may not wait any longer."""


class Broke(RuntimeError):
    """The work ended with a fault of ours or of this computer."""


def of(name: str) -> tuple[str, str] | None:
    """The use and the mark that a name of `work` holds, or None for another name."""
    found = _NAME.fullmatch(name)
    return found.groups() if found else None


def where(ws: Workspace, scope: str, blob: bytes) -> Path:
    """Where these bytes lie in a use, when the work here had to do with them."""
    return ws.path(scope, FOLDER, f"{hashlib.sha256(blob).hexdigest()[:32]}.bin")


def _packed(ws: Workspace, scope: str, value: object) -> object:
    """A value as JSON holds it: a file in it is kept in the use, once, and its name stands for it."""
    if isinstance(value, bytes):
        path = where(ws, scope, value)
        if not path.is_file():
            ws.write(path, value)
        return {"$file": path.stem}
    if isinstance(value, dict):
        return {name: _packed(ws, scope, one) for name, one in value.items()}
    return [_packed(ws, scope, one) for one in value] if isinstance(value, (list, tuple)) else value


def _unpacked(ws: Workspace, scope: str, value: object) -> object:
    if isinstance(value, dict):
        if set(value) == {"$file"}:
            return ws.path(scope, FOLDER, f"{value['$file']}.bin").read_bytes()
        return {name: _unpacked(ws, scope, one) for name, one in value.items()}
    return [_unpacked(ws, scope, one) for one in value] if isinstance(value, list) else value


def _code(module: object) -> str:
    """The mark of the code that does the work: the module and what it uses of `adapters/`. Repaired code does it anew."""
    used = [module, *(one for one in vars(module).values() if getattr(one, "__name__", "").startswith("adapters."))]
    return files.digest(sorted(files.sha256(Path(path)) for one in used if (path := getattr(one, "__file__", None))))[:16]


def done(ws: Workspace, scope: str, work: str, module: object, what: str, args: list, until: float) -> dict:
    """What `what` (`take` or `finish`) of a module gives for these arguments, waited for until then. It raises what the
    module would raise: `given.Unusable`, or `Broke` for any other fault. `Later` says that it is still at work."""
    todo: dict = {}
    while True:
        with _kept(ws, scope):
            if not todo or not plan.is_file():   # the first look, or another call of this use has cleared the folder since
                todo = {"work": work, "what": what, "args": _packed(ws, scope, args), "version": core.__version__, "code": _code(module)}
                mark = files.digest(todo)[:16]
                out, plan = (ws.path(scope, FOLDER, f"{mark}{end}") for end in (".json", ".todo.json"))
            if out.is_file():
                got = ws.read_json(out)
                made = _unpacked(ws, scope, got["made"]) if "made" in got else None
                if "made" not in got or got["made"].get("passing"):   # the next call tries it again. `passing` says that something was missing
                    out.unlink(missing_ok=True)
                    plan.unlink(missing_ok=True)
                break
            was = ws.read_json(plan) if plan.is_file() else None
            if was is None or (workspace.age(was["at"]) > START_S and _idle(ws, scope, mark) and not out.is_file()):
                tries = (was or {}).get("tries", 0) + 1
                if tries > TRIES:
                    plan.unlink(missing_ok=True)
                    raise Broke(f"this computer stopped the work {TRIES} times before it was done, perhaps because it had too little memory")
                ws.write_json(plan, {**todo, "at": workspace.now(), "tries": tries})
                ws.spawn(f"{FOLDER}-{scope.rsplit('/', 1)[1]}-{mark}")
        if time.monotonic() >= until:
            raise Later
        time.sleep(LOOK_S)
    if "broke" in got:
        raise Broke(got["broke"])
    if no := got.get("no"):
        raise given.Unusable(no["rule"], no["fix"], field=no["field"], ask=no["ask"])
    return made


@contextmanager
def _kept(ws: Workspace, scope: str) -> Iterator[bool]:
    """While this lasts, no other call of the use clears its folder: calls for one film may run at the same time. It says
    whether the folder is ours."""
    held = ws.host.lease(f"{scope}/{FOLDER}", LEASE_S, wait=10)
    try:
        yield held is not None
    finally:
        if held:
            held.release()


def _lease(ws: Workspace, scope: str, mark: str, wait: float = 0):
    return ws.host.lease(f"{scope}/{FOLDER}-{mark}", LEASE_S, wait=wait)


def _idle(ws: Workspace, scope: str, mark: str, wait: float = 0) -> bool:
    """Whether no worker does this now, or within so many seconds."""
    if held := _lease(ws, scope, mark, wait):
        held.release()
    return held is not None


def forget(ws: Workspace, scope: str) -> None:
    """Clear what the work of a use left here, unless another call is still at it."""
    folder = ws.path(scope, FOLDER)
    with _kept(ws, scope) as ours:
        marks = {path.name.split(".")[0] for path in folder.glob("*.todo.json")}
        if ours and all(ws.path(scope, FOLDER, f"{mark}.json").is_file() and _idle(ws, scope, mark, 1.0) for mark in marks):   # a worker that has just written its answer needs a moment to end
            shutil.rmtree(folder, ignore_errors=True)


def run(ws: Workspace, scope: str, mark: str, module_of: Callable[[str], object]) -> None:
    """Do one piece of work to its end, as the worker. A second worker for the same piece goes away. Its passing files lie
    in the use, so that those of a worker that was killed are cleared by the next one."""
    out, plan = (ws.path(scope, FOLDER, f"{mark}{end}") for end in (".json", ".todo.json"))
    held = _lease(ws, scope, mark)
    if held is None:
        return
    try:
        if out.is_file() or not plan.is_file():
            return
        todo, before = ws.read_json(plan), tempfile.tempdir
        for left in ws.path(scope, FOLDER).glob("tmp-*"):
            if left.name == f"tmp-{mark}" or _idle(ws, scope, left.name[4:]):
                shutil.rmtree(left, ignore_errors=True)
        passing = ws.path(scope, FOLDER, f"tmp-{mark}")
        try:
            passing.mkdir()
            tempfile.tempdir = str(passing)
            got = {"made": _packed(ws, scope, getattr(module_of(todo["work"]), todo["what"])(*_unpacked(ws, scope, todo["args"])))}
            json.dumps(got)
        except given.Unusable as no:
            got = {"no": {"rule": no.rule, "fix": no.fix, "field": no.field, "ask": no.ask}}
        except Exception as e:
            got = {"broke": f"{type(e).__name__}: {e}"}
        finally:
            tempfile.tempdir = before
            shutil.rmtree(passing, ignore_errors=True)
        ws.write_json(out, got)
    finally:
        held.release()
