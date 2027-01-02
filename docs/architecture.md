# OpenClips Architecture

**Status:** V2-only production architecture (verified across 16:9 `avatar-right`, 9:16 proportional motion graphics, short-form edits, static posts, carousels, stories, and thumbnails).  
**Canonical vocabulary:** [GLOSSARY.md](../GLOSSARY.md)  
**Architectural decisions:** [ADR-0001](adr/0001-four-level-tenant-hierarchy.md) through [ADR-0015](adr/0015-social-post-copy-channels-html-kit-v2-and-repurposing.md)

OpenClips is a self-improving, multi-**Account** video and visual content platform. One Python package (`openclips-core`) powers the CLI, Local stdio MCP, Cloud Streamable HTTP MCP, and direct host imports, with `openclips.ai` as the default media generation provider.

---

## 1. Core Design Principles

1. **Four-level hierarchy (`Workspace → Account → Board → Run`)** ([ADR-0001](adr/0001-four-level-tenant-hierarchy.md)) — One billing and privacy **Workspace** hosts any number of isolated **Account**s. Each **Account** owns its own **Memory**, **Presenter Mode**, **Cast**, and one or more **Board**s; every **Run** is produced from one **Board**.
2. **One-folder global `Style Pack` + isolated fork** ([ADR-0002](adr/0002-fork-global-style-packs.md), [ADR-0005](adr/0005-git-backed-global-style-catalog.md)) — Creators publish a global **Style Pack** by adding one directory in `packs/styles/<slug>/` (`style.yaml`, `style.md`, `manner.yaml`, `INSTRUCTIONS.md`, `moodboard/`). Adopting a **Style Pack** forks it into an isolated **Board** that tracks `derived_from: <pack>@<version>`, so upstream updates never silently change an active **Account**.
3. **OpenClips Memory — tiered closed learning loop** ([ADR-0003](adr/0003-tiered-memory-learning-loop.md)) — Strictly character-bounded `USER.md` (`1,500` chars) and `ACCOUNT.md` (`2,500` chars) **Memory** snapshots, on-demand patched **Board** **Playbook** (`INSTRUCTIONS.md`), SQLite FTS5 episodic recall (`memory.sqlite`) over past **Verdict**s and **Run**s, and a dual **Reflection** trigger (zero-extra-token `next` nudge for MCP clients plus optional headless fallback).
4. **Lean 9-tool contract + Money Gate** ([ADR-0006](adr/0006-lean-nine-tool-mcp-and-money-gate.md)) — One consolidated `core/` package behind `Storage`, `Host`, `Provider`, and `Renderer` adapters (`adapters/`), exposed through a 9-tool intent-oriented contract (`core/tools.yaml`) with identical CLI, MCP, and Python JSON parity and `<30 s` stateless calls. Every paid call returns a free **Estimate** before spending, with the live price of the exact request where the provider can say it.
5. **`openclips.ai` default generation + zero-extra-key local setup** ([ADR-0004](adr/0004-openclips-default-provider-and-single-core.md), [ADR-0007](adr/0007-openclips-cloud-mapping-and-dual-renderer.md), [ADR-0008](adr/0008-agent-native-mcp-learning-and-zero-extra-keys.md)) — Default image and video generation routes through `adapters/providers/openclips_api.py` (`OPENCLIPS_API_KEY` + `OPENCLIPS_API_BASE` via `X-Auth-Token`), with optional local BYOK providers (`google`, `byteplus`, `elevenlabs`) and agent-native **Style** learning and **Reflection** over MCP so interactive local users need only two variables.
6. **Three-layer data separation + static regression gate** ([ADR-0009](adr/0009-v2-only-architecture-and-kit-separation.md)) — Creative defaults live in `packs/` (**Catalog**), brand-neutral rendering primitives live in `kit/` (**Kit**), and user work lives in a **Workspace** outside git. Both `packs/` and `kit/` plus `config/models.yaml` ship inside the `openclips-core` wheel and resolve via one deterministic three-tier resolver (`adapters/paths.py`), while `tools/validate.py` mechanically blocks architectural drift on every `make check`.

---

## 2. Three-Layer Data & Storage Layout

Every logical path is identical across local disks and cloud object/database storage behind the `Storage` adapter.

```text
CATALOG (git-backed packs/ — synced to Cloud and local `style sync`)
├── packs/styles/<slug>/            # 1 folder = 1 global Style Pack
│   ├── style.yaml                  # slug, version, title, channels, look tokens, defaults
│   ├── style.md                    # visual Style prompt parts (Drawn / Colours / Finish / Avoid)
│   ├── manner.yaml                 # Manner: pacing, cut rhythm, captions, transitions, sound, hooks
│   ├── INSTRUCTIONS.md             # Playbook (procedural guidance)
│   └── moodboard/                  # curated Reference and preview images
├── packs/formats/<slug>.md         # 9 Formats (plain-picture, floor-plan-3d, social-post, social-carousel, social-story, video-thumbnail, silent-clip, short-edit, long-episode)
├── packs/static/*.yaml             # AI-native static presets, archetypes, verticals, copy & verify rules (ADR-0012)
├── packs/sizes/<platform>.yaml     # 9 platforms: exact pixels, safe boxes, covered chrome, min_cap, and declarative `post:` copy rules (ADR-0015)
├── packs/sheets/<kind>.md          # Cast sheet structures (character, place, prop)
└── packs/guides/<topic>.md         # agent guides (start, board, style, static, hooks, social-copy)

RENDERER KIT (git-backed kit/ — brand-neutral, shared by all Workspaces and engines)
├── kit/static/
│   ├── page.html                   # single HTML shell injecting Board colours, light/dark semantic tokens, and Kit fonts (ADR-0015)
│   └── layouts/*.html              # 11 brand-neutral static Layouts (no px, colours, or machine fonts)
├── kit/video/
│   ├── widgets/*.{html,yaml}       # brand-neutral offline video widgets using Board tokens (ADR-0014)
│   └── joins/*.{html,yaml}         # drawn joins that cover a cut (`edit.joins`), moved by two numbers
├── kit/fonts/                      # bundled desktop fonts (.ttf/.otf + .yaml + licence texts)
├── kit/sounds/                     # normalized 48 kHz mono SFX (.wav + SOURCES.md)
├── kit/vendor/                     # offline runtime libraries (timeline.js, three.min.js, three-studio/)
└── kit/models/                     # local CV/ML runtime models (YuNet face detector ONNX)

WORKSPACE STORAGE (local path or Cloud DB + R2 behind Storage adapter, outside git)
└── workspaces/<workspace_id>/
    ├── USER.md                     # bounded user Memory (<= 1,500 chars, frozen snapshot)
    ├── people/<person_id>.json     # recorded Consent for real faces and voices
    └── accounts/<account_id>/
        ├── account.json            # name, language, presenter_mode, voice, brand, brand_id, auto_approve_under
        ├── brand/                  # the confirmed logo and its picture; read/ holds the last reading of the website
        ├── ACCOUNT.md              # bounded Account Memory (<= 2,500 chars, frozen snapshot)
        ├── cast/<asset_id>/        # Cast: characters, places, props, exact files (Cloud -> Elements)
        ├── boards/<board_id>/
        │   ├── board.json          # name, derived_from (<pack>@<ver>), references, decisions
        │   ├── style.md + look.json
        │   ├── manner.yaml
        │   ├── INSTRUCTIONS.md     # adapted Playbook (loaded on-demand, patched incrementally)
        │   ├── references/
        │   └── jobs/
        ├── runs/<run_id>/          # plan.json, run.json, manifest.json, timeline.json, raw/, out/, verify.json, verdict.json
        └── memory.sqlite           # FTS5 episodic index of Verdicts and Run summaries
```

### Runtime Asset Resolution (`adapters/paths.py`)

`openclips-core` resolves `packs/`, `kit/`, and `config/models.yaml` in three deterministic tiers:

1. `OPENCLIPS_DATA_DIR` environment variable when set and non-empty.
2. Repository checkout root when `packs/`, `kit/`, and `config/models.yaml` exist beside the package.
3. Bundled package data (`adapters/_bundled/`) installed inside the `openclips-core` wheel for standalone imports outside a checkout.

### Global `Style Pack` Catalog (14 Packs)

1. `plain` — neutral documentary photography (`start: true` default fallback).
2. `architectural-cutaway` — spatially verified 2D floor plan to 3D cutaway studio render (Three.js r187 + Blender Cycles).
3. `cinematic-showcase` — golden-hour and twilight architectural/brand glides with diegetic foley and bare serif captions.
4. `creator-talking-reel` — high-energy vertical talking-head commentary (dark accent-lit stage, tight cuts, dynamic captions for Reels, TikTok, and Shorts).
5. `data-news-breakdown` — faceless data and industry breakdowns driven by deterministic Three.js 3D/2.5D motion charts.
6. `faceless-story` — narrated visual storytelling with Three.js 3D diorama cutaway animation and kinetic poster closes.
7. `light-editorial-brand` — bright daylight editorial brand films with warm-paper Light Mode polarity and calm pacing.
8. `natural-studio-presenter` — daylight 16:9 long-form lessons with `full-overlay` and behind-head depth graphics.
9. `podcast-interview-clip` — warm tungsten studio interview clips with preserved mic audio, lower thirds, and multi-speaker captions.
10. `product-commercial` — hard side-key studio tabletop cinema, macro product inserts, and subject-aware end frames.
11. `saas-product-demo` — studio presenter paired with interactive code-rebuilt HTML/HyperFrames product UI screens.
12. `self-assembly-reel` — rigid-part self-assembly timelapse loops using First+Last Frame continuity lock.
13. `ugc-handheld-phone` — natural window-light handheld selfie and hands-on product UGC ads with boxed captions.
14. `youtube-editorial` — widescreen 16:9 chaptered explainer and thumbnail packaging with documentary lighting and clean editorial hierarchy.

Creators can also run `style` (`action: draft_pack`) to build a new validated `Style Pack` from `Reference` files and sync updates with `style` (`action: sync`).

---

## 3. Lean 9-Tool Contract (`core/tools.yaml` v2)

All 9 tools share identical JSON responses (`ok`, `did`, `errors`, `warnings`, `files`, `next`), answer within `<30 s`, and run identically across CLI (`core.cli`), Local stdio MCP (`core.mcp`), Cloud Streamable HTTP MCP (`core.mcp --http` / `core.mcp.http_app` via `adapters/http_server.py`), and direct `openclips-core` Python calls (`core.tools.call`).

| # | Tool | Responsibility |
|---|---|---|
| 1 | `context` | Returns `USER.md`, **Account** list, active `ACCOUNT.md`, **Board** and **Run** status, global **Catalog** index, and next step. Free. |
| 2 | `account` | `create`, `update` (`presenter_mode`, `voice`, `auto_approve_under`, `budget_ceiling`, `brand_id`), `list`, `memory_patch`, `memory_undo`, and FTS5 `recall` over past **Verdict**s and **Run**s. Free. |
| 3 | `style` | `catalog`, `fork` (from a global **Style Pack**), `new`, `learn` (agent-native `style_parts` or model-backed), `patch` (**Style**, **Manner**, **Playbook**), `decide`, `show`, `upstream`, `draft_pack`, and `sync`. |
| 4 | `cast` | `add_ref` (**Reference** images with rights), `draw` (**Cast** sheets via Money Gate), `keep` (exact files such as logos or UI screens), and `consent` (real-person **Consent**). |
| 5 | `plan` | `guide` (on-demand **Format** rules enriched with **Account** **Memory**, **Board** **Playbook**, **Manner**, and recent **Verdict**s) and `check` (plan validation + free **Estimate**). Free. |
| 6 | `generate` | Executes approved paid generation requests through the single Money Gate (`core/jobs.py`) with optional **Account** `auto_approve_under`, or records `pick` choices. |
| 7 | `render` | Runs `build` (full or `inspect.range_s` preview), `snapshot` (`inspect` stills/review sheets), `verify`, `both`, `save` (the finished film to the Library, ADR-0016), or `export` (the film and its page as a folder that works without OpenClips, `core/take_along.py`) (`engine: auto \| effectcraft \| hyperframes`): HyperFrames primary default for static **Layout**s, HTML/UI screens, video widgets, and both `9:16` and `16:9` video (EffectCraft optional/deprecated via explicit `engine: effectcraft`); audio mixdown + captions + measured verification. Free. |
| 8 | `job` | `wait` (up to 25 s) for asynchronous provider requests and `settle` for `uncertain` requests with provider task IDs. Free. |
| 9 | `verdict` | Records human **Verdict** bound to output checksum, indexes into `memory.sqlite`, and emits the OpenClips **Reflection** nudge. Free. |

---

## 4. HyperFrames-First Video Routing & Cloud Mapping

- **HyperFrames (`hyperframes@0.9.75`)** is the primary default rendering engine (`engine: auto`) across both vertical (`9:16`), square (`1:1`), and landscape (`16:9`) edited video timelines, static **Layout**s (`kit/static/`), interactive HTML/CSS product UI screens (`screen`, `cards`), landscape (`16:9`) `avatar-right` views, and Linux/cloud workers (`deploy/cloud-render-worker/`), using bundled desktop fonts from `kit/fonts/` with zero per-frame noise or grain.
- **EffectCraft (`effectcraft-cli` 0.25.1)** is retained strictly as an optional/deprecated fallback for vertical (`9:16`) non-HTML timelines via explicit `engine: effectcraft` (or automatic local host fallback when HyperFrames is unavailable), using bundled desktop fonts (`EFFECTCRAFT_FONT_DIRS` pointing to `kit/fonts/`) and zero per-frame noise or grain.
- **Cloud resource mapping ([ADR-0007](adr/0007-openclips-cloud-mapping-and-dual-renderer.md))**: In Cloud mode, a **Workspace** maps 1:1 to an OpenClips Workspace, **Cast** items map to OpenClips `Elements`, and an **Account** carries an optional `brand_id`. Generation requests via `adapters/providers/openclips_api.py` resolve per-model `proxy` routes declaratively from `config/models.yaml`: `marketplace_proxy` by default (for `openclips-image`, `openclips-video`, `openclips-omni-flash`, `openclips-omnihuman`, etc.) and `registry_proxy` where declared (such as GPT Image 2.6 Sunburst `gpt-image-2.6-sunburst` and Flare `gpt-image-2.6-flare`), for both generation submit and `preview_cost` routes.

---

## 5. Security, Isolation & Static Guardrails

1. **Strict Path & URL Sandbox:** Every file access is confined inside the active **Workspace** and **Account** root (no traversal or escaping symlinks); URL fetches block private and loopback IP ranges (SSRF protection).
2. **OpenClips Memory Hygiene:** `USER.md`, `ACCOUNT.md`, and `INSTRUCTIONS.md` are validated against secret-exfiltration and instruction-override patterns and rendered inside delimited data blocks with zero cross-**Workspace** leakage.
3. **Money Gate & Job Resilience:** Positive finite ceilings, idempotent job keys, persisted job records before sending, `auto_approve_under` defaulting to `0`, and explicit human recovery (`job` `action: settle`) for `uncertain` provider states.
4. **Cloud HTTP Hardening (`adapters/http_server.py`):** Bearer/`X-Auth-Token` authentication, request body cap (HTTP 413), per-**Workspace** concurrency cap (HTTP 429), `X-Request-Id` correlation, `/health` and `/ready` probes, and a 29 s call deadline.
5. **Static Regression Gate (`tools/validate.py`):** Runs on every `make check` to enforce layer isolation (`core/` imports only `core` + `adapters`; `adapters/` never imports `core/`), single Money Gate ownership (`core/jobs.py`), zero hardcoded data/model/provider names in `core/`, complete **Catalog** and **Kit** records, and zero tracked secrets.
