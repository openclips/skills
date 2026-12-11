---
status: accepted
---

# Agent-Native MCP Learning for Zero-Extra-Key Local Setup

Because `openclips.ai` handles all media generation (images, video, voices, avatars, audio, and `media_tools`) via `OPENCLIPS_API_KEY` but does not expose a generic LLM/vision completion proxy to external API tokens, `core` supports two modes for style learning, manner extraction, and reflection: **agent-native** (default over MCP) where the calling vision-capable agent (Claude Code, Codex, Antigravity, or the OpenClips Web Agent) inspects references and submits strictly validated `style.md`, `manner.yaml`, and `memory_patch` payloads directly—requiring only `OPENCLIPS_API_KEY` and `OPENCLIPS_API_BASE` locally—and a **headless/video-with-audio fallback** using `config/models.yaml` (`gemini-4-argon` for multimodal video+audio reading) whenever no smart calling agent is present or raw video+audio analysis is required.

## Considered Options

- **Server-side reading model always required (v1 design)**: Forces every local MCP user to configure `GOOGLE_API_KEY` in addition to `OPENCLIPS_API_KEY`, even though their MCP host already runs a frontier multimodal model.
- **Agent-native only**: Breaks headless CLI automation, scheduled/batch workflows, and full video-with-audio `Manner` analysis where text/image-only agents cannot hear audio tracks.
- **Agent-native default with headless model fallback**: Zero extra API keys for interactive MCP users while preserving full headless and multimodal video capabilities.

## Consequences

- MCP `style` and `account` tools accept validated structured style/manner/memory payloads directly from the calling agent as well as optional model-backed analysis jobs.
- Local setup reduces to `OPENCLIPS_API_KEY` and `OPENCLIPS_API_BASE` for standard interactive use.
