"""No child process that operator tools start reads the caller's standard input.

A child that inherits it can read what belongs to the caller: ffmpeg ate the next lines of a shell
loop's list (2026-11-25). Every call that starts a process therefore names its `stdin`, or gives
it `input`. The platform core (`core/`, `adapters/`) has rules of its own and is not read here.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STARTS = {"run", "Popen", "call", "check_call", "check_output"}


def open_calls(root: Path = ROOT, folders=("tools",)) -> list[str]:
    """Each `subprocess.<start>(...)` call that names neither `stdin` nor `input`, as file:line."""
    found = []
    for folder in folders:
        for path in sorted((root / folder).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(), str(path))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in STARTS
                        and isinstance(node.func.value, ast.Name) and node.func.value.id == "subprocess"
                        and not {k.arg for k in node.keywords} & {"stdin", "input"}):
                    found.append(f"{path.relative_to(root)}:{node.lineno}")
    return found


def test_no_child_process_reads_the_callers_standard_input():
    assert open_calls() == [], "give each of these calls stdin=subprocess.DEVNULL"


def test_the_check_finds_an_open_call(tmp_path):
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "x.py").write_text("import subprocess\nsubprocess.run(['ffmpeg'])\n"
                                             "subprocess.run(['ffprobe'], stdin=subprocess.DEVNULL)\n")
    assert open_calls(tmp_path, ("tools",)) == ["tools/x.py:2"]
