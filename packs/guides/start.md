---
guide: start
title: How a calling agent works with the 9-tool v2 server
evidence: >-
  ADR-0001 through ADR-0009 and docs/architecture.md (2026-12-17): four-level tenancy
  (Workspace -> Account -> Board -> Run), global Style Pack fork model, OpenClips tiered bounded
  memory & FTS5 reflection loop, single-key OPENCLIPS_API_KEY UX, and Lean 9-tool MCP surface
  under 4,096 characters.
---
This server manages multi-account visual/video production (`Workspace -> Account -> Board -> Run`) with global style packs and an OpenClips learning loop. Every tool returns `{ok, did, errors, warnings, files, next}`.

Follow `next` after every call:
- `who: agent`: run `next.tool` with `next.args` (supplying `next.fill`).
- `who: person`: stop and ask `next.ask` in plain words. Never invent a yes or verdict.
- `who: none`: nothing waits; read `next.why` (never loop on an identical deterministic render error).

The 9 tools:
1. `context` — Load `USER.md`/`ACCOUNT.md`, accounts, boards/runs, catalog, `capabilities`, `media_tools` (`ffmpeg`/`ffprobe`/`yt_dlp`), and ready `providers`/`engines`. Call first.
2. `account` — `create`/`update`/`list`, `memory_patch`/`memory_undo`, `recall`, plus `scout` (`brand_crawl`, `ingest_url`, `yt_free`, `review`, `deconstruct`, `estimate`, `fetch`, `query`, `ingest`, `rescore`, `trend_gate`, `teardown`), `ideas` (`create`/`list`/`rate`/`campaign_plan`), `perf` (`record`/`import_csv`/`fetch`/`diagnose`/`leaderboard`).
3. `style` — `catalog`, `fork`, `new`, `learn`, `patch`, `decide`, `show`, `upstream`, `draft_pack`, `sync`.
4. `cast` — `list`, `register`, `avatar_status`, `add_ref`, `draw`, `keep`, `consent`.
5. `plan` — `guide` (`start|board|format|direct|hooks|static|social-copy`), `check` (lint + free `Estimate`; optional `plan.brief`; `dry_run: true` skips minting a Run), `variants`.
6. `generate` — Run approved paid generation (or `pick`).
7. `render` — `build`, `snapshot` (`inspect: {at_s|range_s|step_s|frames|against_ref}`), `verify`, `both` (free unless `critic: true`).
8. `job` — `wait` (<=25 s; auto-records manifest on completion) or `settle` uncertain jobs.
9. `verdict` — Record human judgment on clips or rendered outputs bound to checksum; emits `reflection` proposals.

Upfront cost approval & single-key safety: Users only need `OPENCLIPS_API_KEY` (covers image/video/voice/music/SFX/transcripts; no `BYTEPLUS_API_KEY` needed; `.env` reloads live). Free local planning, rendering, `telemetry_only: true` review, `$0` local spectral Audio DNA, and 4-fps contact sheets work with zero keys. Paid calls without `approve` spend nothing and return an `estimate` digest; format costs as `$X.XX`, show wave vs full plan total (`approve.ceiling_usd` approves all waves once while picks pause visually), and wait for an explicit yes. Default final video clips to `720p`/`1080p` (`480p` is a rough sketch; upgrading to `1080p` generates new footage).

Plugin skills (when host supports skills): `openclips` (production & 4-fps QA), `openclips-setup` (onboarding & readiness), `openclips-video-review` (clip/draft/reference QA), `openclips-verdict` (clip/final feedback & metrics), `openclips-viral-clone` (reference clone & Board graduation).

Standing rules: read rule 8 of `plan` (`action: guide`, `topic: direct`) before planning any video or static output.

Formats, for `plan` (`action: guide`, `topic: format`):
{formats}

Every call answers within 30 seconds and is safe to repeat. Paths start at {workspace}.
