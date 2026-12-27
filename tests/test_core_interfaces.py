"""One table of 9 v2 tools, two interfaces: the command line and the MCP server give the exact
same JSON, and a new process that knows only the workspace folder continues where another stopped."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import anyio
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from core import cli, data, tools, workspace
from core import mcp as core_mcp
from tests import corekit
from tests.corekit import ROOT, png, put

ENV = {**os.environ, "PYTHONPATH": str(ROOT)}
BOARD = "b_0a1b2c3d"
RUN = "r_0a1b2c3d"
TOOLS = ["context", "account", "style", "cast", "plan", "generate", "render", "job", "verdict"]


def plan() -> dict:
    """A plan that the shipped format takes: one picture from words alone, on one panel."""
    static_format = [n for n in data.formats() if data.format(n)["kind"] == "static"][0]
    return {"version": 1, "kind": "static", "format": static_format,
            "board": BOARD, "sizes": ["2048x2048"],
            "items": [{"id": "bg", "job": "image", "shape": "1:1", "seen": "A bare wooden table by a window."},
                      {"id": "p1", "job": "panel", "refs": ["bg"]}]}


@pytest.fixture
def fixture_workspace(monkeypatch):
    """Builds a workspace with one board that holds one reference, deterministically."""
    monkeypatch.setattr(workspace, "now", lambda: "2026-11-26T10:00:00Z")
    corekit.press(monkeypatch)

    def build(folder, inbox) -> None:
        shutil.rmtree(folder, ignore_errors=True)
        monkeypatch.setattr(workspace, "token", lambda: BOARD[2:])
        ws = corekit.workspace(folder)
        assert tools.call(ws, "style", {"action": "new", "name": "Evening kitchen"})["board"]["id"] == BOARD
        assert tools.call(ws, "cast", {"action": "add_ref", "board": BOARD,
                                       "files": [put(inbox, "first.png", png((9, 9, 9)))], "rights": "mine"})["ok"]
        assert tools.call(ws, "plan", {"action": "check", "plan": plan()})["run"]["id"] == RUN
        monkeypatch.setattr(workspace, "token", lambda: "1111aaaa")
    return build


def calls(inbox) -> dict[str, list[dict]]:
    """For every row of the 9-tool table: parity calls (valid and refused)."""
    picture = put(inbox, "second.png", png((1, 2, 3)))
    return {
        "context": [{}, {"board": BOARD}, {"board": "b_99999999"}, {"run": RUN}, {"colour": "red"}],
        "account": [
            {"action": "list"},
            {"action": "create", "name": "Demo YT", "language": "en"},
            {"action": "create"},
            {"action": "unknown"},
            {"action": "scout", "sub_action": "query"},
            {"action": "ideas", "sub_action": "list"},
            {"action": "perf", "sub_action": "diagnose"},
        ],
        "style": [{"action": "catalog"}, {"action": "new", "name": "Neon arcade"},
                  {"action": "show", "board": BOARD}, {"action": "show", "board": "b_99999999"},
                  {"action": "learn", "board": BOARD},
                  {"action": "decide", "board": BOARD, "item": "style", "decision": "approve", "seen": "0badc0de", "said": "ok"}],
        "cast": [{"action": "add_ref", "board": BOARD, "files": [picture], "rights": "licensed", "note": "contract"},
                 {"action": "draw", "board": BOARD, "asset": "mug", "kind": corekit.thing_kind(),
                  "name": "The red mug", "what": "enamel mug", "signature": "glossy red enamel"},
                 {"action": "keep", "board": BOARD, "asset": "logo",
                  "file": put(inbox, "logo.svg", b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
                  "name": "The logo", "what": "wordmark", "rights": "mine"},
                 {"action": "consent", "person": "alex", "name": "Alex", "statement": "I agree.", "self": True, "adult": True},
                 {"action": "consent", "person": "ana", "name": "Ana", "statement": "No.", "self": False, "adult": True}],
        "plan": [
            {"action": "guide", "topic": "start"},
            {"action": "guide", "topic": "hooks"},
            {"action": "guide", "topic": "static"},
            {"action": "guide", "topic": "format", "format": data.formats()[0], "board": BOARD},
            {"action": "check", "plan": plan()},
            {"action": "check", "plan": plan(), "run": RUN},
            {"action": "check", "plan": {**plan(), "format": "poster-wall", "usd": 2}},
        ],
        "generate": [{"run": RUN}, {"run": RUN, "approve": {"estimate": "0000000000000000", "said": "yes"}},
                     {"run": "r_99999999"}],
        "render": [{"run": RUN, "action": "build"}, {"run": RUN, "action": "verify"},
                   {"run": RUN, "action": "snapshot", "inspect": {"at_s": [0.5]}},
                   {"run": "r_99999999"}],
        "job": [{"action": "wait", "job": "j_00000000"}, {"action": "wait", "job": "j_00000000", "wait_s": 60},
                {"action": "settle", "job": "j_00000000", "accepted": False, "said": "gone"}],
        "verdict": [{"run": RUN, "output": "p1-2048x2048", "status": "accepted", "said": "good", "seen": "0" * 64,
                     "ratings": [{"part": "picture", "rating": "good"}]},
                    {"run": "r_99999999", "output": "p1", "status": "rejected", "said": "no", "seen": "0" * 64}],
    }


def flags(args: dict) -> list[str]:
    words: list[str] = []
    for name, value in args.items():
        said = [json.dumps(v) if isinstance(v, dict) else v for v in value] if isinstance(value, list) else \
            [json.dumps(value) if isinstance(value, (dict, bool)) else str(value)]
        words += [f"--{name.replace('_', '-')}", *said]
    return words


def over_mcp(folder, name: str, args: dict) -> tuple[str, bool]:
    async def ask():
        async with Client(core_mcp.server(corekit.workspace(folder))) as client:
            result = await client.call_tool(name, args)
            assert [c.type for c in result.content] == ["text"], "one answer is one text block"
            return result.content[0].text, result.is_error
    return anyio.run(ask)


def test_every_row_of_the_table_has_its_parity_calls(tmp_path):
    assert list(calls(tmp_path)) == [row["name"] for row in tools.rows()] == TOOLS


@pytest.mark.parametrize("name", [row["name"] for row in tools.rows()])
def test_the_command_line_prints_the_same_json_as_the_mcp_tool_returns(name, tmp_path, capsys, fixture_workspace):
    row = next(r for r in tools.rows() if r["name"] == name)
    folder, inbox = tmp_path / "ws", tmp_path / "in"
    for args in calls(inbox)[name]:
        fixture_workspace(folder, inbox)
        code = cli.main(["--workspace", str(folder), *row["command"].split(), *flags(args)])
        printed = capsys.readouterr().out

        fixture_workspace(folder, inbox)
        returned, is_error = over_mcp(folder, name, args)

        assert printed == returned + "\n", f"{name} {args}"
        answer = json.loads(returned)
        assert list(answer)[:2] == ["ok", "did"] and list(answer)[-4:] == ["errors", "warnings", "files", "next"]
        assert (code == 0) is answer["ok"] and is_error is (not answer["ok"])


def test_the_mcp_server_lists_the_9_tools_with_flat_schemas_under_10k(tmp_path):
    async def ask():
        async with Client(core_mcp.server(corekit.workspace(tmp_path / "ws"))) as client:
            return client.instructions, (await client.list_tools()).tools
    instructions, listed = anyio.run(ask)

    assert [t.name for t in listed] == [r["name"] for r in tools.rows()] == TOOLS
    for tool, row in zip(listed, tools.rows()):
        schema = tool.input_schema
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert not {"oneOf", "anyOf", "allOf"} & set(schema)
        assert schema["required"] == row["required"] and list(schema["properties"]) == list(row["arguments"])
        assert tool.description and tool.annotations.read_only_hint is row["reads"]

    assert len(json.dumps([t.model_dump() for t in listed])) < 10_000
    assert len(instructions) < 4_096


def test_command_line_without_workspace_or_unknown_command_answers_in_shape(tmp_path, capsys, monkeypatch):
    # A call that names no workspace runs in the default data folder, as the MCP server does.
    monkeypatch.delenv(workspace.ENV, raising=False)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    assert cli.main(["context", "--include-catalog", "false", "--include-memory", "false"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert os.path.realpath(out["workspace_path"]) == os.path.realpath(tmp_path / "data" / "openclips" / "workspace")

    assert cli.main(["--workspace", str(tmp_path), "does-not-exist"]) == 1
    out2 = json.loads(capsys.readouterr().out)
    assert out2["ok"] is False and out2["errors"][0]["field"] == "tool"


def test_mcp_stdio_real_subprocess_roundtrip(tmp_path):
    folder = tmp_path / "ws"
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "core.mcp", "--workspace", str(folder)],
        env=ENV,
    )

    async def walk():
        async with Client(params) as client:
            listed = (await client.list_tools()).tools
            assert [t.name for t in listed] == TOOLS
            r1 = await client.call_tool("account", {"action": "create", "name": "Studio"})
            d1 = json.loads(r1.content[0].text)
            assert d1["ok"] is True
            r2 = await client.call_tool("style", {"action": "fork", "account": d1["account"], "pack": "plain"})
            d2 = json.loads(r2.content[0].text)
            assert d2["ok"] is True and d2["board"]["id"].startswith("b_")

    anyio.run(walk)


def test_account_scout_ideas_perf_cli_mcp_parity(tmp_path, capsys, monkeypatch):
    """CLI and MCP return byte-identical JSON for account scout/ideas/perf and plan hooks/static."""
    monkeypatch.setattr(workspace, "now", lambda: "2026-12-07T10:00:00Z")
    corekit.press(monkeypatch)

    def build_account(folder) -> str:
        shutil.rmtree(folder, ignore_errors=True)
        monkeypatch.setattr(workspace, "token", lambda: "a1b2c3d4")
        ws = corekit.workspace(folder)
        created = tools.call(ws, "account", {"action": "create", "name": "Parity Lab", "language": "en"})
        assert created["ok"] is True
        acc_id = created["account"]
        # Seed one organic item and one approved idea so query/list/rate/diagnose can be tested cleanly.
        assert tools.call(ws, "account", {
            "action": "scout", "account": acc_id, "sub_action": "ingest",
            "payload": {"items": [
                {"platform": "yt", "id": "v1", "title": "Why 3 seconds decide everything", "views": 12000, "channel": "Lab", "channel_median": 2000, "age_days": 2.0},
            ]},
        })["ok"]
        monkeypatch.setattr(workspace, "token", lambda: "11223344")
        assert tools.call(ws, "account", {
            "action": "ideas", "account": acc_id, "sub_action": "create",
            "payload": {"ideas": [{
                "title": "Why 3 seconds decide everything",
                "hook": "Stop greeting viewers.",
                "reach": "core",
                "goal": "views",
                "scores": {"hook": 9, "clarity": 8, "proof": 8, "callout": 8, "fit": 9},
                "source_refs": ["yt:v1"],
            }]},
        })["ok"]
        monkeypatch.setattr(workspace, "token", lambda: "55667788")
        return acc_id

    folder = tmp_path / "ws"
    acc_seed = build_account(folder)
    idea_id = "idea_11223344"

    cases: list[tuple[str, dict]] = [
        ("account", {"action": "scout", "account": acc_seed, "sub_action": "ingest",
                     "payload": {"voc_comments": ["How much does this cost?", "Love this breakdown!"]}}),
        ("account", {"action": "scout", "account": acc_seed, "sub_action": "query",
                     "payload": {"kind": "items", "limit": 5}}),
        ("account", {"action": "scout", "account": acc_seed, "sub_action": "trend_gate",
                     "payload": {"fit": True, "safe": True, "stage": "rising", "title": "Quick espresso hack"}}),
        ("account", {"action": "scout", "account": acc_seed, "sub_action": "estimate",
                     "payload": {"source": "apify_tiktok", "count": 10}}),
        ("account", {"action": "scout", "account": acc_seed, "sub_action": "bad_sub"}),
        ("account", {"action": "ideas", "account": acc_seed, "sub_action": "list"}),
        ("account", {"action": "ideas", "account": acc_seed, "sub_action": "create",
                     "payload": {"ideas": [{
                         "title": "Weak concept", "reach": "core", "goal": "views",
                         "scores": {"hook": 5, "clarity": 5, "proof": 5, "callout": 5, "fit": 5},
                     }]}}),
        ("account", {"action": "ideas", "account": acc_seed, "sub_action": "rate",
                     "payload": {"idea_id": idea_id, "decision": "approve", "reason": "Sharp hook"}}),
        ("account", {"action": "ideas", "account": acc_seed, "sub_action": "bad_sub"}),
        ("account", {"action": "perf", "account": acc_seed, "sub_action": "record",
                     "payload": {"posts": [
                         {"post_id": "p1", "duration_s": 25, "views": 5000, "hook_3s_rate": 0.48, "avg_pct_viewed": 0.62, "hook_mechanism": "curiosity_gap"},
                     ]}}),
        ("account", {"action": "perf", "account": acc_seed, "sub_action": "import_csv",
                     "payload": {"csv_text": "post_id,duration_s,views,hook_3s_rate,avg_pct_viewed,hook_mechanism\np2,28,8000,52%,65%,contrarian\n"}}),
        ("account", {"action": "perf", "account": acc_seed, "sub_action": "diagnose"}),
        ("account", {"action": "perf", "account": acc_seed, "sub_action": "leaderboard"}),
        ("account", {"action": "perf", "account": acc_seed, "sub_action": "bad_sub"}),
        ("plan", {"action": "guide", "account": acc_seed, "topic": "hooks"}),
        ("plan", {"action": "guide", "account": acc_seed, "topic": "static"}),
    ]

    for name, args in cases:
        row = next(r for r in tools.rows() if r["name"] == name)
        build_account(folder)
        code = cli.main(["--workspace", str(folder), *row["command"].split(), *flags(args)])
        printed = capsys.readouterr().out

        build_account(folder)
        returned, is_error = over_mcp(folder, name, args)

        assert printed == returned + "\n", f"{name} {args}"
        parsed = json.loads(returned)
        assert list(parsed)[:2] == ["ok", "did"] and list(parsed)[-4:] == ["errors", "warnings", "files", "next"]
        assert (code == 0) is parsed["ok"] and is_error is (not parsed["ok"])
