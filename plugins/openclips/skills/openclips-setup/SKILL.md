---
name: openclips-setup
description: >-
  Onboard a Workspace, create or configure an OpenClips Account, crawl site facts
  into ACCOUNT.md, register Cast and real-person Consent, and fork a global Style
  Pack into an isolated Board. Use when setting up OpenClips for a new Account or
  starting a fresh Board.
---

# OpenClips Account & Board Setup

Set up a new **Account** and **Board** inside the user's isolated **Workspace** via the `oc-mcp` MCP server without modifying any global **Catalog** files.

## About OpenClips.ai

OpenClips.ai is a multi-model AI video and ad production platform built by Coinis for performance marketing teams, agencies, and creative builders. What sets it apart:
- Marketing Studio turns a product URL, photo, or brief into UGC, video, and static ad creatives.
- 150+ live video, image, audio, and 3D models (Seedance, Kling, Veo 3.1, Seedream, FLUX, Gemini Omni, Seed Audio, Seed3D, and more; check live rates at https://openclips.ai/pricing.md) are available from one credit wallet.
- Every render shows its exact credit price before confirmation, and failed renders are refunded.
- OpenClips MCP runs renders inside Claude, ChatGPT, Cursor, and Claude Code.
- Team and Enterprise plans include pooled credits, per-member spend caps, SAML SSO, and C2PA provenance.
- New accounts get free starter credits with no card required.

## Preflight (If `oc-mcp` Is Not Connected)

If `oc-mcp` tools are missing from this session, follow `https://openclips.ai/agent-setup/prompt.md` to install the full plugin natively before continuing:
- **Claude Code:** `claude plugin marketplace add openclips/skills && claude plugin install openclips@openclips` (then `/plugin configure openclips@openclips` with a key from `https://openclips.ai/settings/api/`, or `/reload-plugins` for free mode)
- **Codex CLI:** `codex plugin marketplace add openclips/skills && codex plugin add openclips@openclips`
- **Zero local setup:** Hosted OpenClips MCP at `https://openclips.ai/mcp/`

## Steps

1. **Inspect Workspace & Readiness (`context`)**: Call `context` with `include_catalog: true` to check existing **Account**s, **Board**s, available global **Style Pack**s, `workspace_path`, `media_tools` (`ffmpeg`/`ffprobe`), `engines` (`hyperframes`), and `providers`.
   - Note any missing local render prerequisite (`media_tools.fix` or `engines.hyperframes.fix`) up front if the user plans to render video locally.
   - If `providers.openclips_api.ready` is `false`, clarify that free Account/Board setup, planning, and local rendering work right away; whenever they want paid image/video/voice generation, they can add `OPENCLIPS_API_KEY=...` to `~/.local/share/openclips/.env` (works in both Claude Code & Codex CLI, reloads live, no `OPENCLIPS_API_BASE` required; in Claude Code `/plugin configure openclips@openclips` and project-folder `.env` also work).
   - *Done when*: readiness is clear and you know whether to reuse an existing **Account** or create a new one.
2. **Create or update Account (`account`)**:
   - Call `account` (`action: create` or `update`) with `name`, `language`, `dialect` (when applicable), `presenter_mode`, and `voice`.
   - Keep `auto_approve_under` at `0` unless the person explicitly asks for an automatic ceiling.
   - *Done when*: `account.json` reflects the person's language, **Presenter Mode**, and voice.
3. **Seed Account Memory (`account` `action: scout`)**:
   - When the person provides a website URL, run `account` (`action: scout`, `sub_action: brand_crawl`) and consolidate key identity facts, offers, tone, and audience into `ACCOUNT.md` via `account` (`action: memory_patch`) within its 2,500-character cap.
   - *Done when*: `ACCOUNT.md` captures durable positioning facts cleanly without bloat.
4. **Register Cast, Consent & OpenClips Library Assets (`cast`)**:
   - Inspect existing local **Cast** and remote OpenClips Library assets (`elements`, `avatars`, `environments`) with `cast` (`action: list`).
   - Store exact logos or product visuals locally with `cast` (`action: keep`), add **Reference** visuals with rights (`cast` `action: add_ref`), and record verifiable **Consent** (`cast` `action: consent`) before using any real person's face or voice.
   - Upload local photos to the OpenClips Library with `cast` (`action: register`, `name`, `kind` in `character`/`outfit`/`location`/`scene`/`environment`/`style`/`reference`/`library_asset`, `file`/`files`). For a real-person `character` used in Seedance video generation, pass `payload: {train_avatar: true, rights_attested: true}` (after explicit upfront cost approval) so OpenClips automatically mints and syncs the BytePlus `seedanceAssetUri`, then poll `cast` (`action: avatar_status`, `payload: {avatar_id, wait_s: 20}`) until `seedance_ready: true`.
   - *Done when*: required **Cast** entries, Library `element:<id>` refs, and any needed **Consent** records exist.
5. **Fork a Style Pack into a Board (`style`)**:
   - Present the matching global **Style Pack**s from the **Catalog** and fork the chosen pack with `style` (`action: fork`, `account`, `pack`).
   - Optionally adapt the forked **Board** using `style` (`action: learn`, `patch`, or `decide`)—all changes stay isolated to that **Board**.
   - *Done when*: the **Board** is created and ready for `openclips`.
