"""The MCP server over Local stdio AND Cloud Streamable HTTP, generated from the 9-tool table.

Local stdio:
    python -m core.mcp --workspace <folder>

Cloud Streamable HTTP:
    python -m core.mcp --http --workspaces-root <folder> [--host 127.0.0.1] [--port 8765] [--token <secret>]

Hosted FastAPI mount:
    app = core.mcp.http_app(resolve_workspace, bearer_token=...)
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable
from pathlib import Path

import anyio
from anyio import to_thread
import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

import core
from adapters import env as adapter_env, host, http_server
from core import guide, tools
from core.answer import text
from core.workspace import ENV, Workspace, folder_in

TENANT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")


def tool_definitions() -> list[dict]:
    """The 9 tool definitions in JSON-schema form (shared by stdio and Streamable HTTP)."""
    return [
        {
            "name": row["name"],
            "description": " ".join(row["summary"].split()),
            "inputSchema": tools.schema(row),
            "annotations": {"readOnlyHint": row["reads"], "idempotentHint": row["repeat"]},
        }
        for row in tools.rows()
    ]


def server(ws: Workspace) -> Server:
    """The stdio MCP server of one workspace: the 9 tools of the table in fixed order."""

    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(tools=[
            types.Tool(name=row["name"], description=" ".join(row["summary"].split()), input_schema=tools.schema(row),
                       annotations=types.ToolAnnotations(read_only_hint=row["reads"], idempotent_hint=row["repeat"]))
            for row in tools.rows()])

    async def call_tool(ctx, params) -> types.CallToolResult:
        out = await to_thread.run_sync(tools.call, ws, params.name, params.arguments or {})
        return types.CallToolResult(content=[types.TextContent(type="text", text=text(out))], is_error=not out["ok"])

    return Server("openclips-core", version=core.__version__, instructions=guide.start(ws),
                  on_list_tools=list_tools, on_call_tool=call_tool)


def http_app(
    resolve_workspace: Callable[[dict[str, str]], Workspace],
    *,
    bearer_token: str | None = None,
    deadline_s: float = http_server.CALL_DEADLINE_S,
    max_body_bytes: int = http_server.DEFAULT_MAX_BODY_BYTES,
    max_concurrent_per_tenant: int = http_server.DEFAULT_MAX_CONCURRENT_PER_TENANT,
    readiness_check: Callable[[], bool] | None = None,
):
    """Build a mountable Cloud Streamable HTTP ASGI app serving the exact same 9 tools."""

    def _call(ws: Workspace, name: str, arguments: dict) -> tuple[str, bool]:
        ws.host.near = False   # the call came over HTTP: the person's browser is on another machine
        out = tools.call(ws, name, arguments)
        return text(out), not out["ok"]

    return http_server.create_mcp_asgi_app(
        list_tools=tool_definitions,
        call_tool=_call,
        instructions=lambda ws: guide.start(ws),
        resolve_tenant=resolve_workspace,
        server_name="openclips-core",
        server_version=core.__version__,
        bearer_token=bearer_token,
        deadline_s=deadline_s,
        max_body_bytes=max_body_bytes,
        max_concurrent_per_tenant=max_concurrent_per_tenant,
        readiness_check=readiness_check,
    )


def _multi_tenant_resolver(root: Path) -> Callable[[dict[str, str]], Workspace]:
    base = root.expanduser().resolve()

    def resolve(headers: dict[str, str]) -> Workspace:
        tenant = (headers.get("x-workspace-id") or "default").strip()
        if not TENANT_RE.fullmatch(tenant):
            raise ValueError(f"invalid X-Workspace-Id: {tenant!r}")
        folder = (base / tenant).resolve()
        folder.relative_to(base)
        return Workspace(folder, host.Local(folder))

    return resolve


def _flag(words: list[str], name: str, default: str | None = None) -> str | None:
    for i, w in enumerate(words):
        if w == name and i + 1 < len(words):
            return words[i + 1]
        if w.startswith(f"{name}="):
            return w.partition("=")[2]
    return default


def main(argv: list[str] | None = None) -> int:
    words = list(sys.argv[1:] if argv is None else argv)
    if "--http" in words:
        root_dir = _flag(words, "--workspaces-root") or _flag(words, "--workspace") or os.environ.get(ENV)
        if not root_dir:
            print(f"usage: python -m core.mcp --http --workspaces-root <folder> [--host 127.0.0.1] [--port 8765] [--token <secret>]",
                  file=sys.stderr)
            return 2
        bind_host = _flag(words, "--host", "127.0.0.1") or "127.0.0.1"
        port = int(_flag(words, "--port", "8765") or "8765")
        token = _flag(words, "--token") or os.environ.get("MCP_BEARER_TOKEN")
        app = http_app(_multi_tenant_resolver(Path(root_dir)), bearer_token=token)
        http_server.serve_http(app, host=bind_host, port=port)
        return 0

    folder, _ = folder_in(words)
    if not folder:
        default_ws = adapter_env.default_data_dir() / "workspace"
        default_ws.mkdir(parents=True, exist_ok=True)
        folder = str(default_ws)
    app = server(Workspace(folder, host.Local(folder)))

    async def serve() -> None:
        async with stdio_server() as (read, write):
            await app.run(read, write, app.create_initialization_options())

    anyio.run(serve)
    return 0


if __name__ == "__main__":
    sys.exit(main())
