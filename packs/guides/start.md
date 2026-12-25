---
guide: start
title: How a calling agent works with the 9-tool v2 server
evidence: >-
  ADR-0001 through ADR-0009 and docs/architecture.md (2026-12-17): four-level tenancy
  (Workspace -> Account -> Board -> Run), global Style Pack fork model, OpenClips tiered bounded
  memory & FTS5 reflection loop, single-key OPENCLIPS_API_KEY UX, and Lean 9-tool MCP surface
  under 4,096 characters.
---
OpenClips manages `Workspace -> Account -> Board -> Run`. Tools return `{ok, did, errors, warnings, files, next}`.

Follow `next` after every call:
- `who: agent`: run `next.tool` with `next.args` (supplying `next.fill`).
- `who: person`: stop and ask `next.ask` in plain words. Never invent a yes or verdict.
- `who: none`: nothing waits; read `next.why` (never repeat an identical render error).

Reference video → new Board ($0.00): after `account create`, use `style new`. For each clip call `account` with `action: scout, sub_action: deconstruct, payload: {source: PATH, board: BOARD_ID, telemetry_only: true, deep_audio: true}`. Then `style learn` with `style_parts` (drawn, colours, finish, avoid in plain words, never hex codes or numbers) and the returned `manner_patch`. `review` is for drafts. Reuse via `style show`.

The 9 tools:
1. `context` — Load `USER.md`/`ACCOUNT.md`, accounts, Boards, Runs, catalog and capabilities. Call first.
   See `capabilities.offline_examples` for timing exports and animation prices.
2. `account` — `create`/`update`/`list`, `memory_patch`/`memory_undo`, `recall`, plus `scout` (including `brand_crawl`, `yt_free`, `review`, `deconstruct`), `ideas`, `perf`.
3. `style` — `catalog`, `fork`, `new`, `learn`, `patch`, `decide`, `show`, `upstream`, `draft_pack`, `sync`.
4. `cast` — `list`, `register`, `avatar_status`, `add_ref`, `draw`, `keep`, `consent`.
5. `plan` — `guide` (part 1), `route` (`plan: {seconds: 60}` or Kit `plan: {mode: local, edit: {beats: [...]}}`), `check` (optional `plan.brief`, `dry_run: true` previews the Estimate without keys or Run changes), `variants`.
6. `generate` — Approved generation or `pick`.
7. `render` — `build`, `verify`, `both`, `snapshot`, `save` to the Library (free unless `critic: true`). For snapshots set `inspect` to `{"at_s":[0,1,3.2]}` for seconds, `{"frames":6}` for a count or `{"range_s":[0,3],"step_s":0.25}` for a strip. `storyboard: true`: a page for the person.
8. `job` — `wait` (up to 25 s, records manifest) or `settle` uncertain jobs.
9. `verdict` — Record checksum-bound human judgment and propose `reflection`.

## Upfront cost approval

Only `OPENCLIPS_API_KEY` is needed for image/video/voice/music/SFX/transcripts (`.env` reloads live). Local planning, rendering, `telemetry_only: true` review, spectral Audio DNA and 4-fps contact sheets cost `$0` with zero keys. Without `approve` paid calls spend nothing and return an `estimate` digest. Show wave and full Plan costs as `$X.XX` with `estimate.note` and wait for an explicit yes. `approve.ceiling_usd` covers all waves while picks pause for review. It also covers a later change of the Plan that stays under it, pays the same providers and sends no new file. Use `720p`/`1080p` for final clips. A `480p` sketch is made anew for `1080p`.

Skills: `openclips`, `openclips-setup`, `openclips-video-review`, `openclips-verdict`, `openclips-viral-clone`.

Before planning, call `plan` with `{"action":"guide","topic":"direct"}`. Follow the returned pages to Standing quality rules. Never use a rule number as `part`.

Formats, for `plan` (`action: guide`, `topic: format`):
{formats}

Workspace root is {workspace}. For local links, join `context.workspace_path` with each `render.workspace_outputs` path. It already includes the Account directory. Keep Account-relative `files` and `look` for tool calls.
