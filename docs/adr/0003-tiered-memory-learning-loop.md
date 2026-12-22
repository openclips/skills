---
status: accepted
---

# OpenClips Tiered Memory and Closed Learning Loop

To make OpenClips Director continuously improve from user input without context bloat or unapproved style drift, we adopt a tiered bounded Memory and closed learning loop (`OpenClips Memory`): `USER.md` (1,500 chars max) and `ACCOUNT.md` (2,500 chars max) are loaded as frozen prompt snapshots and reject overflows to force consolidation rather than append-only growth; `Board/INSTRUCTIONS.md` is loaded on-demand and updated via targeted patches requiring one-step approval; and `memory.sqlite` (FTS5) indexes past Verdicts and Run summaries for episodic recall. Reflection uses a dual trigger: smart MCP clients are nudged via `next` to apply patches directly at zero extra LLM cost, while headless/web clients invoke an optional built-in `reflect` job. This deliberately supersedes the earlier v1 "no model reads or summarizes verdicts" constraint, while preserving strict tenant isolation so user learnings never leak globally without maintainer curation.

## Considered Options

- **Manual append-only notes (v1 model)**: Safe, but creates dead-end Verdicts, unbounded contradicting notes, and zero autonomous personalization.
- **Fully autonomous silent edits**: Maximum convenience, but risks silently drifting a channel's locked visual identity or editing rhythm.
- **Server-only reflection LLM on every turn**: Doubles LLM cost and duplicates context already held by Claude Code / Codex / Antigravity clients.
- **Tiered bounded learning with dual reflection trigger**: Consolidates declarative preferences automatically within hard character caps (preserving prompt cache stability), gates procedural/visual patches behind one-click approval, and avoids redundant LLM calls for intelligent MCP clients.

## Consequences

- `verdict` becomes an active learning trigger rather than a write-only log.
- Hard character caps (`1,500` / `2,500`) force consolidation and contradiction pruning instead of append-only growth.
