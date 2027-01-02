"""The laptop's worker: one process that takes one piece of work to its end after the call that
started it has returned: a paid job, the drawing of a run's finished files (`draw-<run>`), or
their way to the Library (`save-<run>`), its preview in the browser (`preview-<run>`), the finished film that a person asked
for there (`make-<run>`), or the slow part of an Agent Tool (`here-<use>-<mark>`).
The laptop's host starts it; a hosted worker calls `take` itself.

    python -m core.work --workspace <folder> <job>
    python -m core.work --workspace <folder> draw-<run>
"""
from __future__ import annotations

import sys

from adapters import engines, host
from core import agent_tools, draw, jobs, keep, local_work, preview, tools
from core.answer import Refused
from core.workspace import ENV, Workspace, folder_in


START_S = 2.0   # how long a worker waits for its job: a reader may hold it for a moment
STAY_S = 1800.0   # how long a worker stays with a task that the provider still runs, and asks again; `job wait` starts another after it


def main(argv: list[str] | None = None) -> int:
    folder, words = folder_in(list(sys.argv[1:] if argv is None else argv))
    if not folder or len(words) != 1:
        print(f"usage: python -m core.work --workspace <folder> <job or draw-run>   (or set {ENV})", file=sys.stderr)
        return 2
    try:
        take(Workspace(folder, host.Local(folder)), words[0])
    except Refused as no:   # a job that this workspace does not have, or a record that this version cannot read
        print(f"core.work: {no}", file=sys.stderr)
        return 1
    return 0


def take(ws: Workspace, name: str) -> None:
    """Take one piece of work, by the name that `host.spawn` was given, to its end."""
    if ":" in name:
        account_id, _, inner = name.partition(":")
        ws = ws.top.for_account(account_id)
        name = inner
    run_id = draw.of(name)
    if run_id is not None:
        draw.run(ws, run_id, wait=draw.START_S)
    elif (run_id := keep.of(name)) is not None:
        keep.run(ws, run_id, wait=START_S)
    elif (run_id := preview.of(name)) is not None:
        preview.run(ws, run_id)
    elif (run_id := preview.wanted(name)) is not None:     # the very call that an agent makes, so an agent finds the film as if it had made it
        preview.make(ws, run_id, lambda: tools.call(ws.top, "render", {"account": ws.account_id, "run": run_id, "action": "both"}))
    elif (piece := local_work.of(name)) is not None:
        engines.near = ws.top.root
        local_work.run(ws.top, f"{agent_tools.FOLDER}/{piece[0]}", piece[1], agent_tools.module_of)
    else:
        jobs.run(ws, name, wait=START_S, stay=STAY_S)


if __name__ == "__main__":
    sys.exit(main())
