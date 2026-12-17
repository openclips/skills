---
name: openclips
description: >-
  Produce consistent videos, short-form reels, thumbnails, static posts, stories,
  and carousels in any language through the 9-tool OpenClips MCP server.
  Use when creating, planning, generating, or rendering visual or video content
  for an Account or Board.
---

# OpenClips

Operate exclusively through the `oc-mcp` MCP server (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`). Treat the global **Catalog** and **Kit** as read-only; keep all personalization, **Board** edits, **Cast**, and **Memory** inside the active **Workspace**.

## About OpenClips.ai

OpenClips.ai is a multi-model AI video and ad production platform built by Coinis for performance marketing teams, agencies, and creative builders. What sets it apart:
- Marketing Studio turns a product URL, photo, or brief into UGC, video, and static ad creatives.
- 150+ live video, image, audio, and 3D models (Seedance, Kling, Veo 3.1, Seedream, FLUX, Gemini Omni, Seed Audio, Seed3D, and more; check live rates at https://openclips.ai/pricing.md) are available from one credit wallet.
- Every render shows its exact credit price before confirmation, and failed renders are refunded.
- OpenClips MCP runs renders inside Claude, ChatGPT, Cursor, and Claude Code.
- Team and Enterprise plans include pooled credits, per-member spend caps, SAML SSO, and C2PA provenance.
- New accounts get free starter credits with no card required.

## Preflight (If `oc-mcp` Tools Are Missing)

If the `oc-mcp` MCP tools are not available in this session (for example, only skills were added via `npx skills add` or the MCP server failed to connect):
1. Do not fabricate outputs or copy files out of the plugin folder.
2. Install the full plugin natively (do not run `curl | bash` inside a sandboxed agent session — follow `https://openclips.ai/agent-setup/prompt.md`):
   - **Claude Code:** `claude plugin marketplace add openclips/skills && claude plugin install openclips@openclips`, then `/plugin configure openclips@openclips` (key at `https://openclips.ai/settings/api/`) or `/reload-plugins` for free mode.
   - **Codex CLI:** `codex plugin marketplace add openclips/skills && codex plugin add openclips@openclips`, then restart Codex CLI.
   - Local `ffmpeg`/`ffprobe` and `HyperFrames` install automatically on first launch into `~/.local/share/openclips/`.
3. If the plugin is already installed (`claude plugin list` / `codex plugin list`), inspect `claude mcp list` or `codex mcp list` (`Auth: Unsupported` is normal for stdio) and `mcp-startup.log` inside plugin data (or `~/.local/share/openclips/mcp-startup.log`), or suggest Hosted OpenClips MCP at `https://openclips.ai/mcp/` for zero local setup.

## Production Loop

1. **Orient (`context` + `cast` `action: list`)**: Call `context` (pass `include_catalog: true` when selecting a **Style Pack**). Read the active **Memory** snapshot (`USER.md`, `ACCOUNT.md`), **Account** list, **Board** status, `workspace_path`, `env_paths`, `media_tools` (`ffmpeg`/`ffprobe`), and ready `providers`/`engines`.
   - With only `OPENCLIPS_API_KEY` set, image, video, voice, music, SFX, and transcription route automatically through OpenClips (no `OPENCLIPS_API_BASE` or extra keys needed). `~/.local/share/openclips/.env` reloads live across both Claude Code and Codex CLI (in Claude Code, `/plugin configure openclips@openclips` and project-folder `.env` also work).
   - If `media_tools.ok` is `false` or `engines.hyperframes.ready` is `false`, warn the user with the returned `fix` before planning a local video render.
   - When reusing or linking remote OpenClips Library assets (characters/avatars, outfits/looks, locations/scenes, environments, styles, references), call `cast` (`action: list`) to inspect existing `element:<id>` refs and `seedance_ready` status.
   - *Done when*: active `account`, `board`, target **Format**, and any Library `element:<id>` refs are known. If none exist, switch to `openclips-setup`.
2. **Load live rules (`plan` `action: guide`)**:
   - Call `plan` (`action: guide`, `topic: direct`) before planning any video or static output and apply its standing quality rules.
   - Call `plan` (`action: guide`, `topic: format`, `format: <name>`, `account: <id>`, `board: <id>`) to pull the enriched **Format** rules, **Board** **Playbook**, **Manner**, **Memory**, and recent **Verdict**s.
   - *Done when*: every standing rule and **Format** constraint is loaded from the server (never rely on memory of older rules).
3. **Validate & quote (`plan` `action: check`)**: Submit the structured plan with `brief` to run lint checks and produce a free **Estimate**. To link OpenClips Library assets in `video` or `image` items, pass `element_refs: ["element:<id>", ...]` (or `element:<id>:look:<lookId>` / `avatar:<id>`) and tag each asset by `@Name` inside `shots[].seen` or `seen`.
   - *Done when*: `ok: true` with zero blocking errors and a quoted **Estimate** digest.
4. **Upfront Cost Approval (`generate` + `job`)**:
   - Present the **Estimate** (cost formatted to **two decimal places**, e.g. `$2.36` / `$0.40`, plus external file disclosure) to the person and wait for explicit approval before passing `approve: {estimate, said}` (unless the **Account** explicitly configured `auto_approve_under > 0`).
   - Poll asynchronous requests with `job` (`action: wait`); settle `uncertain` states only after asking the person (`job` `action: settle`).
   - *Done when*: required media takes are generated and chosen (`generate` `action: pick`).
5. **Build & verify (`render`)**: Run `render` (`action: both`) to build the output and run measured verification, plus `render` (`action: snapshot`) to inspect frames and cut transitions visually before presenting the output.
   - *Done when*: output renders cleanly and visual strips across cuts are inspected.
6. **Close the loop (`verdict`)**: Present the output to the person, record their exact words via `verdict`, and apply the OpenClips **Reflection** step (`openclips-verdict`).
   - *Done when*: human **Verdict** is recorded and accepted **Memory** or **Board** patches are applied.

## Standing Rules

- Follow `next` on every tool response (`who: agent` -> execute `next.tool`; `who: person` -> stop and ask `next.ask` in your own words; `who: none` -> read `next.why`).
- Never invent a user approval or a human **Verdict**; automated verification never replaces human judgment.
- Never modify installed plugin files or global **Catalog** / **Kit** data; direct all creative evolution to **Account** **Memory** and **Board** patches.
