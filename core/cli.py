"""The command line, generated from the 9-tool table (`core/tools.yaml`).

    openclips context --json '{"include_catalog": true}'
    openclips account --json '{"action": "create", "name": "Studio", "language": "en"}'
    openclips plan --json @plan-args.json
    python -m core.cli --workspace <folder> style --action fork --account <id> --pack <slug>

It prints the same JSON that the MCP tool of the same row returns, and exits with 0 when `ok`. A `render` whose checks
failed (`status: fail`) did its work and is `ok`, and exits with 1, so that a script never goes on with that file.

The workspace folder is `--workspace <folder>`, else the `OPENCLIPS_WORKSPACE` environment
variable, else the default data folder that the MCP server uses
(`~/.local/share/openclips/workspace`, or under `XDG_DATA_HOME`).

Beside the nine tools stand the Agent Tools (`core/agent_tools.py`, ADR-0017), each one thing done to one file:

    openclips <tool> --input <file>

They are commands of this line only. Their exit code is 0 when the finished file is there, 1 when the call stopped,
and 3 when it waits for a person's yes or the work still runs.

A call's arguments come one way or the other, never both: `--json` with the whole argument
object (inline, `@file.json`, or `-` for standard input), or `--argument value` flags.
"""
from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

import core
from adapters import env as adapter_env, host
from core import agent_tools, tools
from core.answer import answer, fault, nobody, text
from core.workspace import ENV, Workspace, folder_in

PROGRAM = "openclips"
WHOLE = "--json"   # the flag that carries the whole argument object of one call
JSON_RULE = f"`{WHOLE}` holds the whole argument object of one call, as one JSON object"
JSON_FIX = (f"Pass `{WHOLE} '{{\"action\": \"...\"}}'`, `{WHOLE} @file.json`, or `{WHOLE} -` to read the object from "
            "standard input.")


class _Unreadable(Exception):
    """The words after the command do not make one argument object. It carries the error."""

    def __init__(self, error: dict):
        super().__init__(error["rule"])
        self.error = error


def default_workspace() -> Path:
    """The workspace folder of a call that names none: the same one as the MCP server's."""
    return adapter_env.default_data_dir() / "workspace"


def main(argv: list[str] | None = None) -> int:
    folder, words = folder_in(list(sys.argv[1:] if argv is None else argv))
    if not words or words[0] in ("-h", "--help"):
        print(usage())
        return 0
    if words[0] in ("-V", "--version"):
        print(core.__version__)
        return 0
    command = words[:_split(words)]
    row = next((r for r in tools.rows() if r["command"].split() == command), None)
    single = agent_tools.row(command[0]) if row is None and len(command) == 1 else None
    if (row or single) and ("--help" in words or "-h" in words):
        print("\n".join(_said(row or single)))
        return 0
    meant = command[0].replace("_", "-") if row is None and single is None else None
    if meant and (tool := agent_tools.row(meant)):   # a slip in a command for one job is no reason to open a Board
        first = tool["required"][0]
        given_ = f"--{first} {shlex.quote(command[1])}" if len(command) > 1 else f"--{first} <file>"
        print(text(answer(f"{meant}: the arguments were not read, and nothing was paid", nobody("Give the command as the fix says."),
                          errors=[fault("shape", first, "every argument of this command has its name", " ".join(command),
                                        f"Write `{agent_tools.program()} {meant} {given_}`.")])))
        return 1
    name = (row or single)["name"] if row or single else " ".join(command)
    try:
        args = _call_arguments(row or single, words[len(command):])
    except _Unreadable as no:
        print(text(answer(f"{name or 'nothing'}: the arguments were not read, and nothing changed",
                          nobody("Give the arguments again, then run the command."), errors=[no.error])))
        return 1
    if not folder:
        try:
            home = default_workspace()
            home.mkdir(parents=True, exist_ok=True)
        except OSError as no:
            print(text(answer("nothing: no workspace folder could be opened", nobody("Name the workspace folder, then call `context`."),
                              errors=[fault("shape", "workspace", "a call runs in one workspace folder", type(no).__name__,
                                            f"Put `--workspace <folder>` before the command, or set {ENV}.")])))
            return 1
        folder = str(home)
    ws = Workspace(folder, host.Local(folder))
    if single:
        elsewhere = Path(folder).expanduser().resolve() != default_workspace().resolve()   # by the flag or by the environment
        out = agent_tools.call(ws, name, args, at=folder if elsewhere else None)
        print(text(out))
        return agent_tools.code(out)
    out = tools.call(ws, name, args)
    print(text(out))
    return 0 if out["ok"] and out.get("status") != "fail" else 1


def _split(words: list[str]) -> int:
    """How many leading words are the command: all those before the first `--argument` or `-h`."""
    return next((i for i, w in enumerate(words) if w.startswith("-")), len(words))


def _call_arguments(row: dict | None, words: list[str]) -> dict:
    """The arguments of one call, from `--json` or from `--argument value` flags. Both at once
    are refused, so no value is ever replaced without the caller seeing it."""
    at = next((i for i, w in enumerate(words) if w == WHOLE or w.startswith(f"{WHOLE}=")), None)
    if at is None:
        return arguments(row, words) if row else {}
    if words[at] == WHOLE:
        given, rest = words[at + 1:at + 2], words[:at] + words[at + 2:]
    else:
        given, rest = [words[at].partition("=")[2]], words[:at] + words[at + 1:]
    if rest:
        named = sorted({w.partition("=")[0] for w in rest if w.startswith("--")}) or rest[:1]
        raise _Unreadable(fault("shape", "json", f"a call gives its arguments as `{WHOLE}` or as `--argument value` flags, never both",
                                named, f"Move {', '.join(f'`{n}`' for n in named)} into the `{WHOLE}` object, or drop `{WHOLE}`."))
    if not given or not given[0].strip():
        raise _Unreadable(fault("shape", "json", JSON_RULE, None, JSON_FIX))
    return _whole(given[0])


def _whole(source: str) -> dict:
    """The argument object that `--json` names: inline, a file (`@path`), or standard input (`-`)."""
    raw = source
    try:
        if source == "-":
            raw = sys.stdin.read()
        elif source.startswith("@"):
            raw = Path(source[1:]).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as no:
        raise _Unreadable(fault("file", "json", f"`{WHOLE} @file` reads one JSON object from a file", type(no).__name__,
                                JSON_FIX)) from None
    try:
        parsed = json.loads(raw)
    except ValueError as no:
        raise _Unreadable(fault("shape", "json", JSON_RULE, f"not JSON: {str(no)[:120]}", JSON_FIX)) from None
    if not isinstance(parsed, dict):
        raise _Unreadable(fault("shape", "json", JSON_RULE, type(parsed).__name__, JSON_FIX))
    return parsed


def arguments(row: dict, words: list[str]) -> dict:
    """`--name value ...` as the arguments of a call. Each value is read as the row's schema
    types it; a name that the row does not list is passed on, so the one check refuses it."""
    raw: dict[str, list[str]] = {}
    key = None
    for word in words:
        if word.startswith("--"):
            key, _, value = word[2:].partition("=")
            key = key.replace("-", "_")
            raw.setdefault(key, [])
            if value:
                raw[key].append(value)
        elif key is not None:
            raw[key].append(word)
    return {key: _typed(row["arguments"].get(key, {}), values) for key, values in raw.items()}


def _typed(spec: dict, values: list[str]):
    kind = spec.get("type")
    if kind == "array":   # a list of objects comes as one JSON object for each value
        return [_typed(spec.get("items", {}), [value]) for value in values] if spec.get("items", {}).get("type") == "object" else values
    if kind == "boolean" and not values:
        return True
    one = values[0] if len(values) == 1 else " ".join(values)
    try:
        if kind == "integer":
            return int(one)
        if kind == "number":
            return float(one)
        if kind in ("boolean", "object"):
            return json.loads(one)
    except ValueError:
        pass   # the check names the type that it needs
    return one


def usage() -> str:
    lines = [f"usage: {PROGRAM} [--workspace <folder>] <command> [{WHOLE} '<object>' | --argument value ...]",
             f"       python -m core.cli [--workspace <folder>] <command> [{WHOLE} '<object>' | --argument value ...]", "",
             "Every command prints one JSON object with the keys ok, did, errors, warnings, files and next,",
             "and exits with 0 when ok is true. It exits with 1 also when the checks of render failed (status: fail).", "",
             f"Workspace: `--workspace <folder>`, else the {ENV} environment variable, else the default data",
             "folder (~/.local/share/openclips/workspace, or under XDG_DATA_HOME).", "",
             f"Arguments: `{WHOLE}` takes the whole argument object of the call: inline, `{WHOLE} @file.json`, or",
             f"`{WHOLE} -` to read it from standard input. Or give each argument as `--argument value`.",
             f"A call uses one way or the other: `{WHOLE}` beside `--argument` flags is refused.", ""]
    for row in tools.rows():
        lines += [*_said(row), ""]
    if not agent_tools.rows():
        return "\n".join(lines)
    lines += ["Agent Tools: one thing done to one file. These work on this computer for nothing, without a key:",
              f"{', '.join(agent_tools.free_ones())}.",
              "The others show their price in the first call and pay nothing before a yes. They exit with 0 when the",
              "finished file is there, with 1 when they stopped, and with 3 while they wait for a yes or the work.", ""]
    for row in agent_tools.rows():
        lines += [*_said(row), ""]
    return "\n".join(lines)


def _said(row: dict) -> list[str]:
    """One command and its arguments, as the help shows them."""
    lines = [f"  {row['command']}", f"      {' '.join(row['summary'].split())}"]
    for name, spec in row["arguments"].items():
        need = "required" if name in row["required"] else "optional"
        many = " ..." if spec.get("type") == "array" else ""
        lines.append(f"      --{name.replace('_', '-')} <{spec.get('type', 'value')}{many}>  ({need}) "
                     f"{' '.join(spec.get('description', '').split())}")
    return lines


if __name__ == "__main__":
    sys.exit(main())
