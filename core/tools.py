"""The table of tools, read once, and the one door through which every call goes.

`call` checks the arguments against the row's schema, runs the row's function and always
returns an answer with the six keys. A refused call changes nothing and still says what is next.
"""
from __future__ import annotations

import functools
import importlib
from pathlib import Path

import yaml

from core import scope, shape, v2_next, where
from core.answer import Refused, answer, fault, nobody
from core.workspace import Workspace

TABLE = Path(__file__).with_name("tools.yaml")


@functools.cache
def table() -> dict:
    return yaml.safe_load(TABLE.read_text())


def rows() -> list[dict]:
    """Every tool, in the fixed order of the table."""
    return table()["tools"]


def schema(row: dict) -> dict:
    """The input schema of one tool: flat, with nothing allowed that the row does not list."""
    return {"type": "object", "additionalProperties": False,
            "required": list(row["required"]), "properties": row["arguments"]}


def call(ws: Workspace, name: str, args: dict) -> dict:
    """Make one call. The answer is the same whoever asks: the command line, an MCP client or a host."""
    try:
        return _call(ws, name, args)
    except Exception as e:
        return answer(f"{name}: broke before it finished", nobody("Report this fault. Call `context` to see what the files say."),
                      errors=[fault("internal", "", "a call ends with an answer", f"{type(e).__name__}: {e}",
                                    "Call `context` to see what the files say, and report this fault.")])


def _call(ws: Workspace, name: str, args: dict) -> dict:
    row = next((r for r in rows() if r["name"] == name), None)
    if row is None:
        names = [r["name"] for r in rows()]
        return _refused(ws, name, {}, [fault("reference", "tool", "a call names a tool of the table", name,
                                             f"Call one of: {', '.join(names)}.", allowed=names)])
    if (errors := shape.faults(args, schema(row), what=f"`{name}`")):
        return _refused(ws, name, args, errors)
    module, function = row["call"].split(":")
    try:
        return getattr(importlib.import_module(module), function)(ws, args)
    except Refused as no:
        return _refused(ws, name, args, no.errors)


def _refused(ws: Workspace, name: str, args: dict, errors: list[dict]) -> dict:
    # A guessed action can belong to another tool. Resuming the Board here
    # can echo that same action as a recommendation and trap auto-following
    # clients in a retry loop. Stop the chain without walking the Workspace.
    invalid = next((err for err in errors if err.get("field") == "action" and err.get("allowed")), None)
    if invalid:
        return answer(f"{name}: refused, and nothing changed",
                      nobody(f"Do not retry this call. For `{name}`, {invalid['fix']}"),
                      errors=v2_next.adapt_errors(errors))
    scoped, account_id = ws, None
    try:
        scoped, account_id = scope.resolve(ws, args if isinstance(args, dict) else {}, require_account=False)
    except Refused:
        pass
    board, run = (args.get(key) if isinstance(args, dict) and isinstance(args.get(key), str) else None for key in ("board", "run"))
    # The newest Board of the Account has nothing to do with this call. And who asked for a changed film does not want the old one made.
    if board is None and run is None or name == "plan" and args.get("action") == "variants":
        return answer(f"{name}: refused, and nothing changed", nobody("Change what each error names, and make the same call again."),
                      errors=v2_next.adapt_errors(errors, account_id=account_id))
    step = v2_next.adapt(where.next_for(scoped, board, run), account_id=account_id)
    return answer(f"{name}: refused, and nothing changed", step, errors=v2_next.adapt_errors(errors, account_id=account_id))
