---
status: accepted
---

# OpenClips.ai as Default Provider and Single Consolidated Core

We route all media generation through `openclips.ai` (`OPENCLIPS_API_KEY` and `OPENCLIPS_API_BASE`) as the default provider adapter in both Cloud MCP and Local modes, keeping direct provider adapters (BytePlus, Google, ElevenLabs, HeyGen) as optional BYOK overrides for local users. Simultaneously, we retire legacy v1 `lib/` and `runners/` and consolidate into a single Dual-Layer `core/` (Smart Core + Lean MCP over Cloud HTTP and Local stdio), embedding all model-handling and video-editing logic directly in `core/` and `adapters/` instead of maintaining subprocess `recipe` bridges.

## Considered Options

- **Direct provider keys by default + subprocess `OPENCLIPS_RECIPES` (v1 architecture)**: Requires users to configure multiple provider API keys locally and maintains separate subprocess recipe codebases.
- **Unified `openclips.ai` default provider + single consolidated `core/`**: Zero-config access to 100+ models under one credit wallet in both cloud and local modes, and one clean codebase to evolve and scale.

## Consequences

- `adapters/providers/openclips_api.py` becomes the primary generation adapter; `OPENCLIPS_API_KEY` and `OPENCLIPS_API_BASE` become the primary local credentials.
- Editing, audio mixdown, captioning, and model-parameter logic live natively inside `core/` and `adapters/`.
