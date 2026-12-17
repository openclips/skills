---
guide: start
title: How a calling agent works with the 9-tool v2 server
evidence: >-
  ADR-0001 through ADR-0009 and docs/architecture.md (2026-11-26): four-level tenancy
  (Workspace -> Account -> Board -> Run), global Style Pack fork model, OpenClips tiered bounded
  memory & FTS5 reflection loop, and Lean 9-tool MCP surface under 4,096 characters. The pointer
  to rule 8 of the `direct` guide carries the standing quality rules to every agent.
---
This server manages multi-account visual/video production (`Workspace -> Account -> Board -> Run`) with global style packs and an OpenClips learning loop. Every tool returns `{ok, did, errors, warnings, files, next}`.

Follow `next` after every call:
- `who: agent`: run `next.tool` with `next.args` (supplying any `next.fill` fields).
- `who: person`: stop and ask `next.ask` in your own words. Never invent a yes or verdict.
- `who: none`: nothing waits; read `next.why`.

The 9 tools:
1. `context` — Load `USER.md`/`ACCOUNT.md`, accounts, boards/runs, catalog, static presets/verticals, research/perf, and ready `providers`/`engines`. Call first.
2. `account` — `create`/`update`/`list`, `memory_patch`/`memory_undo`, FTS5 `recall`, plus:
   - `scout` (`brand_crawl`, `ingest_url`, `estimate`, `fetch` [incl. `$0` `yt_free`], `query`, `ingest`, `rescore`, `trend_gate`, `teardown`)
   - `ideas` (`create` [>= 38/50], `list`, `rate` [3x taste -> `ACCOUNT.md`], `campaign_plan`)
   - `perf` (`record`, `import_csv`, `fetch`, `diagnose`, `leaderboard`)
3. `style` — `catalog`, `fork` pack to board, `learn`, `patch` style/manner/playbook, `decide`, `show`, `upstream`, `draft_pack`, `sync`.
4. `cast` — `add_ref`, `draw` sheets (paid), `keep` exact brand files, record real-person `consent`.
5. `plan` — `guide` (`start|board|format|direct|hooks|static|social-copy`; `format` injects memory, playbook, manner, `CHANNELS`, `IDEAS`, `PERF`, `BLUEPRINT`, `DIRECT`/`STATIC`, `plan.brief`) and `check` (lint + free `Estimate`).
6. `generate` — Run approved paid generation with upfront cost approval (or record `pick`).
7. `render` — `build`/`inspect`, `snapshot`, `verify` (`action: both`; free unless paid `critic: true`).
8. `job` — `wait` (<=25 s) or `settle` uncertain jobs.
9. `verdict` — Record human judgment bound to checksum; indexes memory and emits `reflection` proposals.

Upfront cost approval: Paid calls without `approve` spend nothing and return an `estimate` digest. Format every user-facing approval cost to **2 decimals** (`$X.XX`). Wait for explicit approval before `approve: {estimate, said}` (unless `auto_approve_under > 0`). With only `OPENCLIPS_API_KEY`, image/video/voice/music/SFX/transcripts route via OpenClips; `.env` edits reload live without reconnecting MCP.

Flow:
1. `context` -> `account` (`create`, set `language`/`dialect`) -> `scout` (`brand_crawl`, `$0` `yt_free`/`ingest`, `trend_gate`) -> `ideas` (`create`/`rate`).
2. `style` (`fork`) -> `plan` (`guide` `topic: format`) -> `plan` (`check` with `brief`).
3. `generate` (estimate -> yes -> `approve` -> `job wait`) -> `render` (`both`) -> `verdict` -> apply `reflection` -> `account` (`perf`).

Standing rules: read rule 8 of `plan` (`action: guide`, `topic: direct`) before planning any video or static output.

Formats, for `plan` (`action: guide`, `topic: format`):
{formats}

Every call answers within 30 seconds and is safe to repeat. Paths start at {workspace}.
