"""The command line, generated from the 9-tool table (`core/tools.yaml`).

    python -m core.cli --workspace <folder> context --include-catalog
    python -m core.cli --workspace <folder> account --action create --name "Studio" --language en
    python -m core.cli --workspace <folder> style --action fork --account <id> --pack <slug>

It prints the same JSON that the MCP tool of the same row returns, and exits with 0 when `ok`.
"""
from __future__ import annotations

import json
import sys

from adapters import host
from core import tools
from core.answer import answer, fault, nobody, text
from core.workspace import ENV, Workspace, folder_in


def main(argv: list[str] | None = None) -> int:
    folder, words = folder_in(list(sys.argv[1:] if argv is None else argv))
    if not words or words[0] in ("-h", "--help"):
        print(usage())
        return 0
    if not folder:
        print(text(answer("nothing: no workspace was named", nobody("Name the workspace folder, then call `context`."),
                          errors=[fault("shape", "workspace", "a call runs in one workspace folder", None,
                                        f"Put `--workspace <folder>` before the command, or set {ENV}.")])))
        return 1
    command = words[:_split(words)]
    row = next((r for r in tools.rows() if r["command"].split() == command), None)
    name = row["name"] if row else " ".join(command)
    args = arguments(row, words[len(command):]) if row else {}
    out = tools.call(Workspace(folder, host.Local(folder)), name, args)
    print(text(out))
    return 0 if out["ok"] else 1


def _split(words: list[str]) -> int:
    """How many leading words are the command: all those before the first `--argument`."""
    return next((i for i, w in enumerate(words) if w.startswith("--")), len(words))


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
    lines = ["usage: python -m core.cli --workspace <folder> <command> [--argument value ...]", "",
             "Every command prints one JSON object with the keys ok, did, errors, warnings, files and next.", ""]
    for row in tools.rows():
        lines.append(f"  {row['command']}")
        lines.append(f"      {' '.join(row['summary'].split())}")
        for name, spec in row["arguments"].items():
            need = "required" if name in row["required"] else "optional"
            many = " ..." if spec.get("type") == "array" else ""
            lines.append(f"      --{name.replace('_', '-')} <{spec.get('type', 'value')}{many}>  ({need}) "
                         f"{' '.join(spec.get('description', '').split())}")
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
