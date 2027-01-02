"""The answer of every call: one JSON object with six fixed keys.

`ok`, `did`, `errors`, `warnings`, `files` and `next` are always there, and a tool adds its own
keys between `did` and `errors`. `next` names one step and who takes it, so a client needs to
remember nothing between two calls. An error names the field, the rule, the value it got and the
fix, so a weak client can repair its call without reading prose.
"""
from __future__ import annotations

import json

KEYS = ("ok", "did", "errors", "warnings", "files", "next")
WHO = ("agent", "person", "none")


def fault(kind: str, field: str, rule: str, got, fix: str, *, allowed: list | None = None,
          fits: list | None = None) -> dict:
    """One error. `class` says what kind of thing is wrong: `shape` (the call's arguments),
    `reference` (it names what does not exist), `file` (a file the workspace does not take),
    `version` (a stored file of another version), `busy` (another writer holds it), `model` (the
    model cannot do it: `fits` then lists the models that can), `rights` (whose a file is, or a
    person's consent) or `internal` (a fault of the platform)."""
    out = {"class": kind, "field": field, "rule": rule, "got": got}
    if allowed is not None:
        out["allowed"] = allowed
    if fits is not None:
        out["fits"] = fits
    return {**out, "fix": fix}


class Refused(Exception):
    """A call that changes nothing. It carries the errors that say why."""

    def __init__(self, *errors: dict):
        super().__init__("; ".join(e["rule"] for e in errors))
        self.errors = list(errors)


def agent(tool: str, why: str, *, args: dict | None = None, fill: list[str] | None = None) -> dict:
    """The agent makes this call now. `fill` names the arguments it still has to give."""
    return {"who": "agent", "tool": tool, "args": args or {}, "fill": fill or [], "why": why}


def person(ask: str, *, tool: str | None = None, args: dict | None = None, fill: list[str] | None = None) -> dict:
    """The agent stops and asks the person this. When a call follows the person's answer, `tool`
    names it, and `fill` names the arguments that take the answer."""
    then = {"tool": tool, "args": args or {}, "fill": fill or []} if tool else {}
    return {"who": "person", "ask": ask, **then}


def nobody(why: str) -> dict:
    """No step is open."""
    return {"who": "none", "why": why}


def answer(did: str, step: dict, *, errors=(), warnings=(), files=(), **more) -> dict:
    """The one shape. `ok` is true when no error stands in it."""
    errors = list(errors)
    return {"ok": not errors, "did": did, **more,
            "errors": errors, "warnings": list(warnings), "files": list(files), "next": step}


def text(obj: dict) -> str:
    """An answer as the text that the command line prints and an MCP tool returns."""
    return json.dumps(obj, ensure_ascii=False, indent=2)
