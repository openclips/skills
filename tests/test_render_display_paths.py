"""The artifact path an agent hands to a person starts at the Workspace root."""
from __future__ import annotations

import json

from starlette.testclient import TestClient

from core import guide, mcp, tools
from core.steps.render import _workspace_outputs
from tests import corekit


def test_render_handoff_survives_verify_repeat_resume_and_http(tmp_path, monkeypatch, only_keys):
    only_keys({})
    corekit.press(monkeypatch)
    ws = corekit.stage(tmp_path / "private workspace")
    account = tools.call(ws, "account", {"action": "create", "name": "Harbour Studio"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "saas-product-demo"})["board"]["id"]
    checked = tools.call(ws, "plan", {
        "action": "check", "account": account,
        "plan": {
            "version": 1, "kind": "static", "format": "social-story", "board": board,
            "sizes": ["instagram/story"],
            "items": [{"id": "q1", "job": "panel", "layout": "quote-card", "words": [
                {"as": "quote", "text": "Small details make the difference."},
                {"as": "attribution", "text": "Harbour Studio"},
            ]}],
        },
    })
    assert checked["ok"] and checked["estimate"]["total_usd"] == 0
    run = checked["run"]["id"]
    relative = f"runs/{run}/out/q1-instagram-story.png"
    display = f"accounts/{account}/{relative}"
    built = tools.call(ws, "render", {"account": account, "run": run, "action": "both"})
    assert built["ok"] and built["status"] == "ready"
    assert relative in built["files"] and relative in [row["file"] for row in built["look"]]
    assert ws.path(display).is_file() and not ws.path(relative).exists()
    # Resolve the Account from a Run ID, even after another Account has been created.
    tools.call(ws, "account", {"action": "create", "name": "Another Studio"})
    for response in (built, tools.call(ws, "render", {"run": run, "action": "build"}),
                     tools.call(ws, "render", {"run": run, "action": "verify"})):
        assert response["ok"] and response["workspace_outputs"] == [display]
        assert response["next"]["ask"].startswith(f"Open {display} ")
        assert response["next"]["args"]["account"] == account
    resumed = tools.call(ws, "context", {"run": run})
    assert resumed["next"]["ask"].startswith(f"Open {display} ")
    assert "workspace_outputs" in guide.start(ws) and len(guide.start(ws)) < 4096

    with TestClient(mcp.http_app(lambda _: ws)) as client:
        resp = client.post("/mcp", json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": "render", "arguments": {"account": account, "run": run, "action": "verify"}},
        })
    http = json.loads(resp.json()["result"]["content"][0]["text"])
    assert http["workspace_outputs"] == [display] and str(ws.root) not in json.dumps(http)


def test_display_paths_are_scoped_and_exclude_internal_files(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    scoped = ws.for_account("a_example")
    first = "runs/r_demo/out/first.mp4"
    second = "runs/r_demo/out/second.png"
    snap = "runs/r_demo/edit/snapshots/frame-001.png"
    rows = {"ok": True, "files": [
        first, second, first, "runs/r_demo/verify.json", "runs/other/out/image.png",
        "runs/r_demo/out/../../outside.png", "/private/server.png",
    ]}
    assert _workspace_outputs(ws, "r_demo", rows) == [first, second]
    for key in ("snapshots", "preview_files"):
        assert _workspace_outputs(scoped, "r_demo", {**rows, key: [snap]}) == ["accounts/a_example/" + snap]
    assert not _workspace_outputs(scoped, "r_demo", {**rows, "drawing": True})
