"""Cloud Streamable HTTP MCP adapter (Starlette + Uvicorn, zero `core/` imports).

Serves the stateless MCP JSON-RPC 2.0 protocol over Streamable HTTP (`POST /mcp`, `GET /health`,
`GET /ready`) so the exact same 9-tool core runs live in the Cloud (standalone or mounted inside
the OpenClips FastAPI backend) as well as locally over stdio.

Includes multi-tenant production hardening:
- Request body size limit (`max_body_bytes`, HTTP 413 before JSON parsing)
- Per-tenant concurrency limit on `tools/call` (`max_concurrent_per_tenant`, HTTP 429 + Retry-After)
- Correlation `X-Request-Id` header on every response (sanitized echo or generated `req_<12 hex>`)
- Readiness probe (`GET /ready`, HTTP 200 / 503)

All core callbacks are injected by the caller (`core/mcp.py`), keeping `adapters/` strictly free
of any `core/` imports per the repository gate.
"""
from __future__ import annotations

import hmac
import json
import re
import secrets
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
from anyio import to_thread
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

PROTOCOL_VERSION = "2025-03-26"
CALL_DEADLINE_S = 29.0   # every MCP call answers within 30 seconds
DEFAULT_MAX_BODY_BYTES = 2_000_000
DEFAULT_MAX_CONCURRENT_PER_TENANT = 8
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _extract_token(headers: dict[str, str]) -> str:
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return headers.get("x-auth-token", "").strip()


def _resolve_request_id(request: Request) -> str:
    incoming = (request.headers.get("x-request-id") or "").strip()
    if incoming and REQUEST_ID_RE.fullmatch(incoming):
        return incoming
    return f"req_{secrets.token_hex(6)}"


def _tenant_key(tenant: Any, headers: dict[str, str]) -> str:
    root = getattr(tenant, "root", None)
    if root is not None:
        return f"root:{root}"
    tid = getattr(tenant, "tenant_id", None)
    if tid is not None:
        return f"tenant:{tid}"
    if isinstance(tenant, (str, int, Path)):
        return f"val:{tenant}"
    ws_header = headers.get("x-workspace-id", "").strip()
    if ws_header:
        return f"header:{ws_header}"
    return f"obj:{id(tenant)}"


def _rpc_result(req_id: Any, result: dict[str, Any]) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": req_id, "result": result})


def _rpc_error(req_id: Any, code: int, message: str, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}},
        status_code=status_code,
    )


def create_mcp_asgi_app(
    *,
    list_tools: Callable[[], list[dict[str, Any]]],
    call_tool: Callable[[Any, str, dict[str, Any]], tuple[str, bool]],
    instructions: Callable[[Any], str],
    resolve_tenant: Callable[[dict[str, str]], Any],
    server_name: str,
    server_version: str,
    bearer_token: str | None = None,
    deadline_s: float = CALL_DEADLINE_S,
    max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
    max_concurrent_per_tenant: int = DEFAULT_MAX_CONCURRENT_PER_TENANT,
    readiness_check: Callable[[], bool] | None = None,
) -> Starlette:
    """Build a mountable Starlette ASGI app serving stateless Streamable HTTP MCP."""
    inflight_lock = threading.Lock()
    inflight: dict[str, int] = {}

    def _with_request_id(handler):
        async def wrapped(request: Request) -> Response:
            corr_id = _resolve_request_id(request)
            response = await handler(request)
            response.headers["X-Request-Id"] = corr_id
            return response

        return wrapped

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({
            "ok": True,
            "server": server_name,
            "version": server_version,
            "transport": "streamable-http",
            "tools": len(list_tools()),
        })

    async def ready(request: Request) -> JSONResponse:
        try:
            count = len(list_tools())
            ok = True if readiness_check is None else bool(readiness_check())
        except Exception as exc:
            return JSONResponse(
                {
                    "ready": False,
                    "server": server_name,
                    "version": server_version,
                    "error": str(exc),
                },
                status_code=503,
            )
        if not ok:
            return JSONResponse(
                {
                    "ready": False,
                    "server": server_name,
                    "version": server_version,
                    "tools": count,
                },
                status_code=503,
            )
        return JSONResponse(
            {
                "ready": True,
                "server": server_name,
                "version": server_version,
                "tools": count,
            },
            status_code=200,
        )

    async def mcp_endpoint(request: Request) -> Response:
        headers = {k.lower(): v for k, v in request.headers.items()}
        if bearer_token is not None:
            presented = _extract_token(headers)
            if not presented or not hmac.compare_digest(presented, bearer_token):
                return JSONResponse(
                    {"error": "unauthorized", "message": "Valid Authorization Bearer or X-Auth-Token required."},
                    status_code=401,
                )

        raw_body = await request.body()
        if max_body_bytes > 0 and len(raw_body) > max_body_bytes:
            return JSONResponse(
                {
                    "error": "payload_too_large",
                    "message": f"Request body exceeds maximum size of {max_body_bytes} bytes.",
                },
                status_code=413,
            )

        try:
            body = json.loads(raw_body.decode("utf-8"))
        except Exception:
            return _rpc_error(None, -32700, "Parse error: invalid JSON body", status_code=400)

        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or "method" not in body:
            return _rpc_error(body.get("id") if isinstance(body, dict) else None, -32600, "Invalid Request", status_code=400)

        req_id = body.get("id")
        method = body.get("method")
        params = body.get("params") or {}

        if method == "notifications/initialized":
            return Response(status_code=202)

        if method == "ping":
            return _rpc_result(req_id, {})

        try:
            tenant = resolve_tenant(headers)
        except Exception as exc:
            return _rpc_error(req_id, -32001, f"Tenant resolution failed: {exc}", status_code=400)

        if method == "initialize":
            return _rpc_result(req_id, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": server_name, "version": server_version},
                "instructions": instructions(tenant),
            })

        if method == "tools/list":
            return _rpc_result(req_id, {"tools": list_tools()})

        if method == "tools/call":
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return _rpc_error(req_id, -32602, "Invalid params: `name` string is required")
            name = params["name"]
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return _rpc_error(req_id, -32602, "Invalid params: `arguments` must be an object")

            tkey = _tenant_key(tenant, headers)
            acquired = False
            if max_concurrent_per_tenant > 0:
                with inflight_lock:
                    active = inflight.get(tkey, 0)
                    if active >= max_concurrent_per_tenant:
                        return JSONResponse(
                            {
                                "error": "rate_limited",
                                "message": "Per-tenant concurrency limit exceeded.",
                            },
                            status_code=429,
                            headers={"Retry-After": "1"},
                        )
                    inflight[tkey] = active + 1
                    acquired = True

            try:
                timed_out = False
                result_text, is_error = "", True
                with anyio.move_on_after(deadline_s) as cancel_scope:
                    result_text, is_error = await to_thread.run_sync(
                        call_tool, tenant, name, arguments, abandon_on_cancel=True
                    )
                if cancel_scope.cancelled_caught or cancel_scope.cancel_called:
                    timed_out = True
                if timed_out:
                    timeout_payload = json.dumps({
                        "ok": False,
                        "did": f"{name}: exceeded {deadline_s:.0f}s call deadline",
                        "errors": [{"class": "timeout", "field": "call", "rule": "every call answers within 30 seconds",
                                    "got": name, "fix": "Call `context` or `job` (`action: wait`) to inspect state."}],
                        "warnings": [],
                        "files": [],
                        "next": {"who": "agent", "tool": "context", "args": {}, "why": "Inspect current state after timeout."},
                    })
                    return _rpc_result(req_id, {
                        "content": [{"type": "text", "text": timeout_payload}],
                        "isError": True,
                    })
                return _rpc_result(req_id, {
                    "content": [{"type": "text", "text": result_text}],
                    "isError": bool(is_error),
                })
            finally:
                if acquired:
                    with inflight_lock:
                        rem = inflight.get(tkey, 1) - 1
                        if rem <= 0:
                            inflight.pop(tkey, None)
                        else:
                            inflight[tkey] = rem

        return _rpc_error(req_id, -32601, f"Method not found: {method}")

    return Starlette(routes=[
        Route("/health", _with_request_id(health), methods=["GET"]),
        Route("/ready", _with_request_id(ready), methods=["GET"]),
        Route("/mcp", _with_request_id(mcp_endpoint), methods=["POST"]),
    ])


def serve_http(app: Starlette, *, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Run the Streamable HTTP MCP ASGI app via Uvicorn."""
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_level="info")
