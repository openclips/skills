"""Translate internal workflow `next` steps to the Lean 9-Tool MCP v2 contract (ADR-0006).

Internal modules (`where`, `status`, `plans`, `board_ops`) compute deterministic workflow
steps; `adapt()` normalizes every `next` object so all CLI and MCP answers emit ONLY the 9 public v2
tool names (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`)
and preserve `account` scoping whenever an Account is active.
"""
from __future__ import annotations

import re

V2_TOOLS = ("context", "account", "style", "cast", "plan", "generate", "render", "job", "verdict")

_MAP: dict[str, tuple[str, dict]] = {
    "status": ("context", {}),
    "guide": ("plan", {"action": "guide"}),
    "plan_check": ("plan", {"action": "check"}),
    "board_new": ("style", {"action": "new"}),
    "board_show": ("style", {"action": "show"}),
    "board_learn": ("style", {"action": "learn"}),
    "board_decide": ("style", {"action": "decide"}),
    "board_add": ("cast", {"action": "add_ref"}),
    "board_draw": ("cast", {"action": "draw"}),
    "board_keep": ("cast", {"action": "keep"}),
    "person_add": ("cast", {"action": "consent"}),
    "generate_start": ("generate", {}),
    "edit_build": ("render", {"action": "build"}),
    "verify_run": ("render", {"action": "verify"}),
    "verdict_record": ("verdict", {}),
    "job_wait": ("job", {"action": "wait"}),
    "job_settle": ("job", {"action": "settle"}),
}

_TEXT_LABELS: dict[str, str] = {
    old: (f"`{new}` (`action: {extra['action']}`)" if "action" in extra else f"`{new}`")
    for old, (new, extra) in _MAP.items()
    if old not in ("status", "guide")
}
_LEGACY_TEXT_RE = re.compile(r"`(" + "|".join(re.escape(k) for k in sorted(_TEXT_LABELS, key=len, reverse=True)) + r")`")


def adapt_text(text: str) -> str:
    """Replace backticked legacy v1 tool names inside prose (`fix`, `why`, `ask`, `warnings`) with v2 names."""
    if not isinstance(text, str) or "`" not in text:
        return text
    return _LEGACY_TEXT_RE.sub(lambda m: _TEXT_LABELS[m.group(1)], text)


def adapt(step: dict, account_id: str | None = None) -> dict:
    """Return a copy of `step` mapped onto the 9 v2 tools, injecting `account` when scoped."""
    if not isinstance(step, dict):
        return step
    if step.get("who") == "none":
        out = dict(step)
        if isinstance(out.get("why"), str):
            out["why"] = adapt_text(out["why"])
        return out
    out = dict(step)
    for text_key in ("why", "ask"):
        if isinstance(out.get(text_key), str):
            out[text_key] = adapt_text(out[text_key])
    tool = out.get("tool")
    args = dict(out.get("args") or {})
    if tool in _MAP:
        new_tool, extra = _MAP[tool]
        out["tool"] = new_tool
        merged = {**extra, **args}
        if account_id and "account" not in merged and new_tool in V2_TOOLS:
            merged["account"] = account_id
        out["args"] = merged
    elif tool in V2_TOOLS:
        if account_id and "account" not in args:
            args["account"] = account_id
        out["args"] = args
    # Keep the same human-facing path when a later context call resumes a Verdict.
    if account_id and out.get("tool") == "verdict" and isinstance(out.get("ask"), str):
        prefix = f"Open runs/{out['args'].get('run')}/out/"
        if out["ask"].startswith(prefix):
            out["ask"] = f"Open accounts/{account_id}/" + out["ask"].removeprefix("Open ")
    return out


def adapt_entries(entries: list[dict], account_id: str | None = None) -> list[dict]:
    """Adapt nested `next` steps on every board or run summary entry."""
    out: list[dict] = []
    for entry in entries:
        if isinstance(entry, dict) and isinstance(entry.get("next"), dict):
            out.append({**entry, "next": adapt(entry["next"], account_id=account_id)})
        else:
            out.append(entry)
    return out


def adapt_errors(errors: list[dict], account_id: str | None = None) -> list[dict]:
    """Adapt nested `step` recommendations and v1 prose inside error objects."""
    out: list[dict] = []
    for err in errors:
        if not isinstance(err, dict):
            out.append(err)
            continue
        item = dict(err)
        if isinstance(item.get("fix"), str):
            item["fix"] = adapt_text(item["fix"])
        if isinstance(item.get("step"), dict):
            item["step"] = adapt(item["step"], account_id=account_id)
        out.append(item)
    return out


def adapt_rows(rows: list[dict]) -> list[dict]:
    """Normalize legacy v1 tool mentions inside verification report row `fix` messages."""
    out: list[dict] = []
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("fix"), str):
            out.append({**row, "fix": adapt_text(row["fix"])})
        else:
            out.append(row)
    return out


def adapt_answer(resp: dict, account_id: str | None = None, **extra) -> dict:
    """Normalize `next`, nested board/run `next`, warnings, rows, and error `step`/`fix`."""
    if not isinstance(resp, dict):
        return resp
    tail_keys = ("errors", "warnings", "files", "next")
    head = {k: resp[k] for k in ("ok", "did") if k in resp}
    mid = {k: v for k, v in resp.items() if k not in ("ok", "did", *tail_keys)}
    if account_id and "account" not in mid:
        mid["account"] = account_id
    mid.update(extra)
    for list_key in ("boards", "runs"):
        if isinstance(mid.get(list_key), list):
            mid[list_key] = adapt_entries(mid[list_key], account_id=account_id)
    if isinstance(mid.get("rows"), list):
        mid["rows"] = adapt_rows(mid["rows"])
    tail = {k: resp[k] for k in tail_keys if k in resp}
    if isinstance(tail.get("errors"), list):
        tail["errors"] = adapt_errors(tail["errors"], account_id=account_id)
    if isinstance(tail.get("warnings"), list):
        tail["warnings"] = [
            adapt_text(w) if isinstance(w, str)
            else ({**w, "message": adapt_text(w["message"])} if isinstance(w, dict) and isinstance(w.get("message"), str) else w)
            for w in tail["warnings"]
        ]
    if "next" in tail:
        tail["next"] = adapt(tail["next"], account_id=account_id)
    return {**head, **mid, **tail}
