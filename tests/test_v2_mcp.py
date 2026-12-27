"""End-to-end tests for Slice 1.4: Lean 9-tool v2 MCP (Local stdio + Cloud Streamable HTTP),
Account scoping, OpenClips default routing, OpenClips closed learning loop, and auto_approve_under."""
from __future__ import annotations

import json
import time
from pathlib import Path

import anyio
import pytest
from starlette.testclient import TestClient

from adapters import host
from core import accounts, catalog, cli, data, memory, tools, workspace
from core import mcp as core_mcp
from core.workspace import Workspace
from tests import corekit
from tests.corekit import png, put

EXPECTED_TOOLS = ["context", "account", "style", "cast", "plan", "generate", "render", "job", "verdict"]


def _asgi_rpc(client: TestClient, method: str, params: dict | None = None, *, headers: dict | None = None, req_id: int = 1):
    body = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        body["params"] = params
    return client.post("/mcp", json=body, headers=headers or {})


class TestV2DefaultsAndToolContract:
    def test_nine_tools_under_10k_and_flat_schemas(self):
        defs = core_mcp.tool_definitions()
        assert [d["name"] for d in defs] == EXPECTED_TOOLS
        assert len(json.dumps(defs)) < 10_000
        for d in defs:
            schema = d["inputSchema"]
            assert schema["type"] == "object"
            assert schema["additionalProperties"] is False
            assert not ({"oneOf", "anyOf", "allOf"} & set(schema))

    def test_openclips_api_is_default_provider_for_core_generation_tasks(self):
        for task_name, expected_model in (
            ("sheet.draw", "openclips-gpt-image-sunburst"),
            ("style.draw", "openclips-image"),
            ("picture.draw", "openclips-image"),
            ("clip.make", "openclips-video"),
        ):
            assert data.task(task_name)["default"] == expected_model
            assert data.model(expected_model)["provider"] == "openclips_api"
        # Direct BYOK providers remain available as optional overrides
        assert data.model("seedream-5.0-flash")["provider"] == "byteplus"
        assert data.model("seedance-2.5")["provider"] == "byteplus"


class TestCloudStreamableHTTPMCP:
    def test_health_initialize_list_call_auth_and_tenant_isolation(self, tmp_path):
        root = tmp_path / "tenants"
        app = core_mcp.http_app(core_mcp._multi_tenant_resolver(root), bearer_token="secret-token-123")
        client = TestClient(app)

        # Health endpoint works without auth
        h = client.get("/health")
        assert h.status_code == 200
        assert h.json()["tools"] == 9
        assert h.json()["transport"] == "streamable-http"

        # Missing or bad token -> 401
        assert _asgi_rpc(client, "tools/list").status_code == 401
        assert _asgi_rpc(client, "tools/list", headers={"Authorization": "Bearer wrong"}).status_code == 401

        auth_a = {"Authorization": "Bearer secret-token-123", "X-Workspace-Id": "tenant_alpha"}
        auth_b = {"X-Auth-Token": "secret-token-123", "X-Workspace-Id": "tenant_beta"}

        # Initialize & list tools
        init = _asgi_rpc(client, "initialize", {}, headers=auth_a)
        assert init.status_code == 200
        assert "instructions" in init.json()["result"]
        assert len(init.json()["result"]["instructions"]) < 4096

        listed = _asgi_rpc(client, "tools/list", {}, headers=auth_a)
        assert [t["name"] for t in listed.json()["result"]["tools"]] == EXPECTED_TOOLS

        # Tenant Alpha creates an account + saves memory
        created = _asgi_rpc(
            client,
            "tools/call",
            {"name": "account", "arguments": {"action": "create", "name": "Alpha YT", "language": "en"}},
            headers=auth_a,
        )
        payload_a = json.loads(created.json()["result"]["content"][0]["text"])
        assert payload_a["ok"] is True
        acc_a = payload_a["account"]

        # Tenant Beta cannot see Tenant Alpha's accounts
        ctx_b = _asgi_rpc(client, "tools/call", {"name": "context", "arguments": {}}, headers=auth_b)
        payload_b = json.loads(ctx_b.json()["result"]["content"][0]["text"])
        assert payload_b["ok"] is True
        assert payload_b["accounts"] == []

        # Tenant Alpha sees its own account
        ctx_a = _asgi_rpc(client, "tools/call", {"name": "context", "arguments": {}}, headers=auth_a)
        payload_a2 = json.loads(ctx_a.json()["result"]["content"][0]["text"])
        assert [a["id"] for a in payload_a2["accounts"]] == [acc_a]

        # Path traversal tenant header rejected
        bad_tenant = _asgi_rpc(
            client,
            "tools/call",
            {"name": "context", "arguments": {}},
            headers={"Authorization": "Bearer secret-token-123", "X-Workspace-Id": "../escape"},
        )
        assert "error" in bad_tenant.json()

    def test_http_deadline_enforces_timeout_envelope(self, tmp_path):
        import threading

        gate = threading.Event()

        def slow_call(ws, name, arguments):
            gate.wait(0.5)
            return json.dumps({"ok": True}), False

        app = core_mcp.http_server.create_mcp_asgi_app(
            list_tools=core_mcp.tool_definitions,
            call_tool=slow_call,
            instructions=lambda ws: "hi",
            resolve_tenant=lambda h: tmp_path,
            server_name="openclips-core",
            server_version="0.1",
            deadline_s=0.05,
        )
        try:
            client = TestClient(app)
            resp = _asgi_rpc(client, "tools/call", {"name": "context", "arguments": {}})
            result = resp.json()["result"]
            assert result["isError"] is True
            body = json.loads(result["content"][0]["text"])
            assert body["errors"][0]["class"] == "timeout"
        finally:
            gate.set()


class TestOpenClipsClosedLoopEndToEnd:
    def test_full_account_fork_plan_render_verdict_reflection_recall_flow(self, tmp_path, monkeypatch):
        from adapters import network
        from adapters.providers import openclips_api

        openclips_api.clear_cache()
        monkeypatch.setenv("OPENCLIPS_API_KEY", "test-oc-token")
        monkeypatch.setenv("OPENCLIPS_API_BASE", "https://api.openclips.test")
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", "ws_live_test")
        generated_png = png((24, 30, 48), 32)

        def fake_request(method, url, headers=None, data=None, timeout=60):
            if url.endswith("/presigned_upload_url/"):
                return 200, {}, json.dumps({
                    "uploadUrl": "https://upload.openclips.test/ref.jpg",
                    "publicUrl": "https://cdn.openclips.test/ref.jpg",
                }).encode()
            if method == "PUT" and url.startswith("https://upload.openclips.test/"):
                return 200, {}, b""
            if url.endswith("/marketplace_proxy/"):
                return 200, {}, json.dumps({"creative_id": "cr_e2e_1"}).encode()
            if "/generated_creatives/cr_e2e_1/" in url:
                return 200, {}, json.dumps({
                    "id": "cr_e2e_1", "status": "completed",
                    "imageUrl": "https://cdn.openclips.test/cr_e2e_1.png",
                    "creditsUsed": 4,
                }).encode()
            if url == "https://cdn.openclips.test/cr_e2e_1.png":
                return 200, {}, generated_png
            raise AssertionError(f"unexpected URL: {method} {url}")

        monkeypatch.setattr(network, "request", fake_request)
        corekit.press(monkeypatch)
        ws = corekit.stage(tmp_path / "ws")

        # 1. Context starts empty with global catalog index
        ctx = tools.call(ws, "context", {})
        assert ctx["ok"] is True
        assert ctx["next"]["tool"] == "account"
        slugs = [p["slug"] for p in ctx["catalog"]]
        assert "creator-talking-reel" in slugs

        # 2. Create an Account + set bounded memory
        created = tools.call(ws, "account", {
            "action": "create", "name": "Alex Tech Channel", "language": "sr",
            "presenter_mode": "real_person", "voice": {"strategy": "native"},
            "auto_approve_under": 0.10, "budget_ceiling": 5.0,
        })
        assert created["ok"] is True
        acc_id = created["account"]

        mem = tools.call(ws, "account", {
            "action": "memory_patch", "account": acc_id, "scope": "account", "mode": "append",
            "content": "- Keep headlines short and punchy, sentence case only.", "reason": "initial setup",
        })
        assert mem["ok"] is True
        assert mem["memory"]["chars"] > 0

        # 3. Fork a global Style Pack into an isolated Board
        forked = tools.call(ws, "style", {"action": "fork", "account": acc_id, "pack": "creator-talking-reel"})
        assert forked["ok"] is True
        board_id = forked["board"]["id"]

        # 4. Agent-native style patch (zero extra LLM API keys!)
        patched = tools.call(ws, "style", {
            "action": "patch", "account": acc_id, "board": board_id,
            "manner_patch": {"pacing": {"cuts_per_minute": 24}},
            "playbook_mode": "append_section", "section": "Guardrails",
            "new_text": "- Never open with a generic greeting.",
            "reason": "tighten hook",
        })
        assert patched["ok"] is True

        # 5. Read format guide -> automatically includes frozen MEMORY, PLAYBOOK, MANNER
        guided = tools.call(ws, "plan", {
            "action": "guide", "account": acc_id, "board": board_id,
            "topic": "format", "format": "plain-picture",
        })
        assert guided["ok"] is True
        assert "Keep headlines short and punchy" in guided["text"]
        assert "Never open with a generic greeting" in guided["text"]
        assert "cuts_per_minute: 24" in guided["text"]

        # 6. Check a static plan -> creates Run under Account
        plan_obj = {
            "version": 1, "kind": "static", "format": "plain-picture", "board": board_id,
            "sizes": ["2048x2048"],
            "items": [
                {"id": "bg", "job": "image", "shape": "1:1", "seen": "A glowing dark studio desk."},
                {"id": "p1", "job": "panel", "refs": ["bg"]},
            ],
        }
        checked = tools.call(ws, "plan", {"action": "check", "account": acc_id, "plan": plan_obj})
        assert checked["ok"] is True
        run_id = checked["run"]["id"]
        assert checked["next"]["tool"] == "generate"
        assert checked["next"]["args"]["account"] == acc_id

        # 7. Auto-approve under account threshold ($0.05 <= $0.10)!
        gen = tools.call(ws, "generate", {"account": acc_id, "run": run_id})
        assert gen["ok"] is True
        assert len(gen["started"]) == 1
        assert any("Auto-approved" in w for w in gen["warnings"])
        corekit.work(ws.for_account(acc_id))
        gen2 = tools.call(ws, "generate", {"account": acc_id, "run": run_id})
        assert gen2["ok"] is True
        assert len(gen2["recorded"]) == 1

        # 8. Render + Verify in one call (`action: both`)
        rendered = tools.call(ws, "render", {"account": acc_id, "run": run_id, "action": "both"})
        assert rendered["ok"] is True
        assert rendered["status"] == "ready"
        assert rendered["next"]["tool"] == "verdict"

        # 9. Record human Verdict -> auto-indexes into FTS5 + emits OpenClips reflection nudge!
        out_id = rendered["next"]["args"]["output"]
        seen_sha = rendered["next"]["args"]["seen"]
        verd = tools.call(ws, "verdict", {
            "account": acc_id, "run": run_id, "output": out_id, "seen": seen_sha,
            "status": "rejected", "said": "Too dark in the background; increase rim light contrast.",
            "ratings": [{"part": "picture", "rating": "bad", "said": "background too dark"}],
        })
        assert verd["ok"] is True
        assert "reflection" in verd
        assert verd["reflection"]["tier1_memory"] or verd["reflection"]["tier2_patches"]
        assert verd["next"]["tool"] in ("account", "style")

        # 10. Recall finds the verdict via FTS5!
        recalled = tools.call(ws, "account", {"action": "recall", "account": acc_id, "query": "rim light"})
        assert recalled["ok"] is True
        assert len(recalled["episodes"]) == 1
        assert "rim light" in recalled["episodes"][0]["said"]

    def test_budget_ceiling_blocks_overbudget_generation(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc = tools.call(ws, "account", {"action": "create", "name": "Strict Budget", "budget_ceiling": 0.001})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "plain"})["board"]["id"]
        checked = tools.call(ws, "plan", {
            "action": "check", "account": acc,
            "plan": {
                "version": 1, "kind": "static", "format": "plain-picture", "board": board, "sizes": ["2048x2048"],
                "items": [
                    {"id": "bg", "job": "image", "shape": "1:1", "seen": "A wooden table."},
                    {"id": "p1", "job": "panel", "refs": ["bg"]},
                ],
            },
        })
        run_id = checked["run"]["id"]
        blocked = tools.call(ws, "generate", {
            "account": acc, "run": run_id,
            "approve": {"estimate": checked["estimate"]["digest"], "said": "go"},
        })
        assert blocked["ok"] is False
        assert blocked["errors"][0]["class"] == "budget"

    def test_consent_shared_across_accounts_in_workspace(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        a1 = tools.call(ws, "account", {"action": "create", "name": "YT Main"})["account"]
        a2 = tools.call(ws, "account", {"action": "create", "name": "IG Clips"})["account"]
        cons = tools.call(ws, "cast", {
            "action": "consent", "account": a1, "person": "alex", "name": "Alex",
            "statement": "I consent to using my own face across my accounts.", "self": True, "adult": True,
        })
        assert cons["ok"] is True
        # Visible from Account 2 without re-recording consent!
        from core import files as core_files
        assert core_files.person(ws.for_account(a2), "alex") is not None
