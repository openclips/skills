---
status: accepted
---

# Lean Nine-Tool MCP Surface and Configurable Micro-Approval Gate

We consolidate the 17 fine-grained tools in `core/tools.yaml` into 9 intent-oriented tools (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`) backed by identical CLI/MCP JSON parity and progressive disclosure (`context` returns compact indexes; `plan.guide` loads format details on demand). We retain the strict Money Gate so no paid call executes unapproved, while adding an optional Account-level `auto_approve_under` threshold (default `0`, always ask) so power users can opt into frictionless micro-steps like style learning rounds.

## Considered Options

- **Keep 17 granular tools (v1 `tools.yaml`)**: Explicitly maps every micro-action to a top-level tool, but increases LLM tool-selection noise and friction during everyday creator workflows.
- **Expose every low-level generation endpoint as a top-level MCP tool**: Overwhelms agents with catalog sprawl and mixes stateless generation endpoints with stateful Account/Board workflows.
- **Lean 9-tool intent-oriented MCP with strict Money Gate**: Minimizes prompt tool overhead, aligns cleanly with progressive disclosure, and preserves deterministic `<30s` stateless calls over both Local stdio and Cloud Streamable HTTP.

## Consequences

- `core/tools.yaml` performs a clean v2 cutover to the 9-tool contract for CLI, Local MCP, and Cloud MCP (rather than maintaining v1's 17 tools in parallel), paired with a one-time `migrate` helper for existing `_brands/` and `_library/cards/`.
- Every paid call still passes the one Money Gate with idempotent job keys and explicit cost estimates; `auto_approve_under` defaults to `0` for safety.
