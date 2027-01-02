"""An Agent Tool that costs nothing, and one that gives several files (ADR-0017, section 9). The tool here is made up, so this
file needs none that ships."""
from __future__ import annotations

import copy
import json

import pytest
import yaml

from adapters import given, network
from core import agent_tools, data, local_work
from tests import corekit
from tests.corekit import ROOT
from tools import agent_tools as writer

SLUG = "split-note"
BASE = yaml.safe_load((ROOT / "packs" / "agent-tools" / "upscale-image.yaml").read_text(encoding="utf-8"))
TOOL = {**copy.deepcopy(BASE), "slug": SLUG, "work": "split_note", "models": {"first": None, "fallback": None, "reasons": {}}, "paid_options": [],
        "price": {"free": True, "basis": "it is done on this computer"}, "command": {"run": f"openclips {SLUG} --input a.txt", "example": f"openclips {SLUG} --input a.txt"},
        "options": [{"name": "loud", "type": "string", "required": False, "default": "no", "allowed": ["no", "yes"], "what": "In capitals."},
                    {"name": "output", "type": "folder", "required": False, "what": "The folder for the files."}]}
TOOL.pop("example_answer", None)


class Work:
    """Gives each line of a text as a file of its own."""

    @staticmethod
    def take(blob, options, takes):
        assert takes == {}
        if not blob.strip():
            raise given.Unusable("the note is empty", "Write something first.")
        return {"blob": blob, "ending": "txt", "kind": "note", "gives": ("txt",), "warnings": ["Read it."]}

    @staticmethod
    def finish(source, answer, options, ending):
        assert answer == b""
        lines = (source.upper() if options["loud"] == "yes" else source).split(b"\n")
        return {"files": [{"suffix": f"part{n}", "ending": ending, "blob": one} for n, one in enumerate(lines, 1)], "said": [f"{len(lines)} parts."],
                "warnings": [], "measured": {"parts": len(lines)}, "also": [{"what": "In capitals", "options": {"loud": "yes"}}]}


@pytest.fixture
def desk(tmp_path, monkeypatch, only_keys):
    only_keys({})   # no key at all
    monkeypatch.setattr(network, "request", lambda *a, **k: pytest.fail("a free tool opened the network"))
    monkeypatch.setattr(data, "agent_tools", lambda: [TOOL])
    monkeypatch.setitem(agent_tools.WORK, "split_note", Work)
    home = tmp_path / "home"
    home.mkdir()
    (home / "note.txt").write_bytes(b"one\ntwo")
    ws = corekit.stage(tmp_path / "ws")
    return lambda **args: agent_tools.call(ws, SLUG, {"input": str(home / "note.txt"), **args}), home


def test_it_does_the_work_at_once_without_a_key_a_price_or_a_yes(desk):
    call, home = desk
    out = call()
    assert out["state"] == "done" and agent_tools.code(out) == 0 and "estimate" not in out and "job" not in out
    assert out["files"] == [str(home / "note-part1.txt"), str(home / "note-part2.txt")] and (home / "note-part2.txt").read_bytes() == b"two"
    assert "cost nothing" in out["did"] and "Read it." in out["warnings"] and out["next"]["who"] == "none"
    assert out["also"][0]["command"].endswith("--loud yes")
    assert not call(approve="abc", said="yes")["ok"]   # there is nothing to say yes to


def test_the_same_call_replaces_its_own_files_and_no_others(desk):
    call, home = desk
    first = call()["files"]
    assert call()["files"] == first
    (home / "note-part2.txt").write_bytes(b"mine now")
    again = call()["files"]
    assert again == [str(home / "note-part1-2.txt"), str(home / "note-part2-2.txt")], "all get one number together"
    assert (home / "note-part2.txt").read_bytes() == b"mine now"
    assert call(loud="yes")["files"][0].endswith("part1-3.txt")


def test_the_files_go_into_the_folder_that_is_named(desk):
    call, home = desk
    assert call(output=str(home / "ads"))["errors"][0]["field"] == "output"
    (home / "ads").mkdir()
    assert call(output=str(home / "ads"))["files"] == [str(home / "ads" / "note-part1.txt"), str(home / "ads" / "note-part2.txt")]
    assert not call(output=str(home / "note.txt"))["ok"]


def test_an_input_that_cannot_be_used_is_refused(desk):
    call, home = desk
    (home / "note.txt").write_bytes(b" ")
    out = call()
    assert agent_tools.code(out) == 1 and out["errors"][0]["rule"] == "the note is empty"


def test_slow_work_says_that_it_goes_on_and_leaves_nothing_behind(desk, monkeypatch, tmp_path):
    call, _ = desk
    monkeypatch.setattr(Work, "SLOW", True, raising=False)

    def later(*_):
        raise local_work.Later
    with monkeypatch.context() as at_work:
        at_work.setattr(local_work, "done", later)
        out = call()
    assert out["state"] == "running" and agent_tools.code(out) == 3 and "price" not in json.dumps(out) and out["next"]["command"].startswith("openclips split-note")
    monkeypatch.setattr(local_work, "done", lambda ws, scope, work, module, what, args, until: getattr(module, what)(*args))
    out = call()
    assert out["state"] == "done" and not list((tmp_path / "ws").rglob("here/*"))


def test_the_skill_of_a_free_tool_speaks_of_no_yes_to_the_command():
    assert writer.wrong(TOOL, writer.FIELDS, "file") == []
    told = writer.skill(TOOL)
    assert "costs nothing, needs no key, no account and no yes" in told and "--approve" not in told and "Nothing is paid twice" not in told and "You get:" in told
