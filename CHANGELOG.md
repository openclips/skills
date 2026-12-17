# Changelog

All notable changes to **OpenClips** are documented in this file.

## [0.5.8] - 2026-12-17

### Added

- **Viral Clone & Reusable Style Board (`openclips-viral-clone` skill, `core/seam_gate.py`, `core/variants.py`, `adapters/video_measure.py`, `adapters/motion_prep.py`):** Added end-to-end viral reference deconstruction, CV + Audio DNA telemetry, slot-swap cloning into reusable isolated **Board**s, motion-guided shot re-shoots with zero-identity-cloning guardrails, deterministic `$0` seam linting, batch viral hook/language variants (`plan` `action: variants` with `$0` `reuse_from`), and 8 new interactive HyperFrames motion widgets (`kit/video/widgets/`).
- **`$0.00` Local Spectral Audio DNA (OpenClips Single-Key `OPENCLIPS_API_KEY` UX):** Replaced third-party stem-separation key requirements in Video Lab `deep_audio` with an offline FFmpeg + numpy spectral analyzer measuring BPM, vocal register, SFX transient counts, voice-to-BGM ratio, and archetype at `$0.00` with zero extra vendor keys.
- **`dark-narrative` Style Pack (18 Style Packs total):** Added a dedicated low-key 16:9 / 9:16 documentary & suspense Style Pack (`packs/styles/dark-narrative/`) with motivated practical lighting, scene-controlled camera direction, and `native_audio: preserve`.
- **Pre-assembly `$0` 4-fps Vision QA, `dry_run` Plan Check & `inspect.step_s`:** Auto-emits `$0` 4-fps contact sheets and unexpected mid-clip cut warnings on completed video clips, supports `plan` (`action: check`, `dry_run: true`) without minting orphan Runs, supports `inspect.step_s` in `render snapshot`, auto-records `manifest.json` on `job wait` (exposing sanitized `creative_id` / `handle_meta`), and adds `capabilities` + `yt_dlp` status to `context`.

### Fixed

- **P0 HyperFrames font lint regression & non-looping render recovery:** Aligned emitted CSS font stacks strictly to declared `@font-face` families, scanned widget and kinetic/depth end-card fonts, eliminated the `.cap.bare::before` `negative_z_index` warning, and persisted deterministic render failures with `plan_digest` so `next` stops looping on unchanged broken plans.
- **P0 Spending Scope & Video Lab Governance:** Enforced strictly offline `$0` `telemetry_only: true` reviews (0 outbound ASR/audio calls, `MEASURED_ONLY` verdict, explicit `checked`/`not_checked` coverage, `>120s` truncation disclosure, `-1.0 dBTP` clipping & flash detection, and `< 8.0` `SHIP` block); stopped implicit Wave-1 approvals from expanding ceilings to full plans or paid Critics without explicit `approve.ceiling_usd`; rejected negative `approve.said` strings; added pre-approval credential/`yt-dlp` checks, idempotent Video Lab receipts, spend ledger tracking in `context.money`, and transcript `preview_cost` routing; isolated optional `music` jobs so music failures never block video takes.
- **P1 Prompt Precedence, Native Audio, Cast, Verdict & URL Ingest:** Added `to_camera: false` and diegetic ambience support for in-scene dialogue; gave explicit shot `camera`/`lighting` precedence over conflicting Board daylight/locked-camera prose; warned when native-audio clips assemble on `native_audio: mute` Boards; enabled clip-level `verdict` after draft renders exist; added `cast register` auto-inference from local `asset` ids (including exact brand/logo assets); refused empty 0-fact `ingest_url` fetches without caching.

### Changed

- **Complete 5-Skill, Start Guide & Agent Setup Overhaul:** Rewrote `agent-setup/prompt.md`, `packs/guides/start.md` (`< 4,096` chars), and all five plugin skills (`openclips`, `openclips-setup`, `openclips-video-review`, `openclips-verdict`, `openclips-viral-clone`) around effortless single-key (`OPENCLIPS_API_KEY`) onboarding, EN+BHS natural-language triggers, honest `720p`/`1080p` vs `480p` resolution guidance (removing stale in-place promotion promises across all formats, guides, and Style Pack playbooks), transparent spend approval cards, and mandatory `$0` 4-fps visual QA.

## [0.5.7] - 2026-12-14

### Added

- **Unified OpenClips Video Lab — Full-Video Review & Viral Deconstructor (`adapters/video_lab.py`, `tools/video_lab.py`, `openclips-video-review` skill):** Added two-layer video intelligence (Layer-1 `$0` deterministic FFprobe/FFmpeg/OpenCV/ASR telemetry + optional Seed Audio 1.5 3-stem Audio DNA; Layer-2 native audiovisual `gemini-4-argon` `thinking="medium"` analysis) covering the full video timeline from `0.0s` to the final frame.
- **MCP `account` `scout` actions (`deconstruct` & `review`) with zero schema growth:** Exposed `account` (`action: scout`, `sub_action: deconstruct | review`) under the existing 9-tool `< 10 KB` contract with Money Gate cost disclosure, `$0` `telemetry_only: true` offline mode, optional side-by-side viral reference comparison, prioritized `P0/P1/P2` Creator Fix Sheets, counterfactual `DRIVER/SUPPORTING/INCIDENTAL/CONFOUND` virality teardowns, and automatic `reference_blueprint.json` export onto any Board.
- **Public `openclips-video-review` workflow skill:** Added the fourth plugin workflow skill (`plugins/openclips/skills/openclips-video-review/SKILL.md`) for Claude Code, Codex CLI, Grok Build, and Antigravity.

### Changed

- **Upgraded Pre-Verdict Critic defaults (`adapters/critic.py`):** Raised multimodal critic calls to `thinking="medium"` and `max_tokens=8192` with optional Layer-1 deterministic telemetry injection so mid/late-video craft defects and audio pacing gaps are caught reliably.

## [0.5.6] - 2026-12-14

### Changed

- **Single-key public MCP configuration (`OPENCLIPS_API_KEY` only):** Simplified public MCP registry manifests (`server.json`, `smithery.yaml`), `.env.example`, `README.md`, and `docs/models.md` to expose only `OPENCLIPS_API_KEY` for unified OpenClips Credits routing, removing third-party BYOK provider keys and redundant internal environment variables from public directory schemas.
- **MCP directory metadata (`glama.json` & badge):** Added root `glama.json` maintainer manifest and Glama MCP directory links in `README.md`.

## [0.5.5] - 2026-12-14

### Fixed

- **Shared HyperFrames cache & dramatic local disk reduction:** Replaced per-run `.hyperframes-cache` directories (each duplicating the `~170+ MB` `chrome-headless-shell` runtime) with a single shared private (`0700`) cache at `${XDG_CACHE_HOME:-~/.cache}/hyperframes` (with automatic fallbacks to `~/.local/share/openclips/hyperframes-cache`, per-user tempdir, or sandbox `work_dir/.hyperframes-cache`) and capped extract caches via `HYPERFRAMES_EXTRACT_CACHE_MAX_MB=512`.
- **Zero-copy media staging & automatic render scratch cleanup:** Hardlink staged media into render workspaces (`os.link` with `shutil.copy2` fallback), prune intermediate HyperFrames project histories (`~/.hyperframes/projects/.../history`), and automatically clean up disposable render scratch (`comp/`, `scenes/`, `picture.mp4`, `build-<id>/`, `work_dir/audio`, `snapshot-work-*`, `preview-work-*`, `preview-prep-*`, `critic-*`, episode `part-*` dirs, and orphaned `.mix-*` temp directories).
- **Automatic legacy cache cleanup & `doctor --clean`:** `run-mcp.sh` now strips legacy `.hyperframes-cache` directories before workspace migration and runs a daily detached background sweep for pre-v0.5.5 per-run caches; added `python -m tools.doctor --clean [--dry-run]` and `python -m adapters.renderer --clean-cache` for on-demand cleanup.

### Changed

- **Updated OpenClips.ai product overview in skills:** Added canonical OpenClips.ai platform highlights (built by Coinis, Marketing Studio, 107 video & image models from one credit wallet, transparent pre-render credit pricing with failed-render refunds, OpenClips MCP, Team/Enterprise pooled credits/spend caps/SAML SSO/C2PA provenance, and free starter credits with no card required) across `openclips`, `openclips-setup`, and `openclips-verdict` skills.

## [0.5.4] - 2026-12-11

### Added

- **Cloudflare-style one-line agent onboarding (`agent-setup/prompt.md`):** Added a canonical agent setup guide (`Fetch and execute the appropriate instructions to set me up for OpenClips from https://openclips.ai/agent-setup/prompt.md`) using native first-party plugin commands per agent (avoiding `curl | bash` blocks in Claude Code Auto Mode + Sandbox), automatic legacy `openclips-director` cleanup, in-chat `/plugin` fallback instructions, and a clean final API key step with clickable `https://openclips.ai/settings/api/` right above `/plugin configure openclips@openclips`.
- **Automatic local `ffmpeg` & `ffprobe` provisioning:** When `ffmpeg` or `ffprobe` is missing on `PATH`, OpenClips now automatically installs SHA-256-verified static native binaries (`darwin-arm64`, `darwin-x64`, `linux-arm64`, `linux-x64`, `win32-x64`) into `~/.local/share/openclips/bin` via `python -m adapters.audio --ensure-ffmpeg` (background-bootstrapped by `run-mcp.sh` and synced in `install.sh` / `make setup`) with zero Homebrew or `sudo` needed, and surfaces them automatically to Python adapters and HyperFrames (`HYPERFRAMES_FFMPEG_PATH` / `HYPERFRAMES_FFPROBE_PATH`).

### Changed

- **Cleaner Claude Code `userConfig` prompt & interactive TTY key entry:** Updated `plugins/openclips/.claude-plugin/plugin.json` so `https://openclips.ai/settings/api/` appears directly above the masked Keychain input box in `/plugin configure openclips@openclips`, and added an optional masked interactive API key prompt + legacy `openclips-director` cleanup to `install.sh`.

## [0.5.3] - 2026-12-10

### Added

- **One-command public installer (`install.sh`):** Bootstraps `uv` when missing, pre-warms the shared OpenClips (`openclips-core`) runtime and `hyperframes@0.9.75` (`<1 s` first MCP connect), registers the plugin for both **Claude Code** and **OpenAI Codex CLI** automatically (`--client auto|claude|codex|all|none`), checks `ffmpeg`/`ffprobe` and Node.js 22+, and optionally configures `OPENCLIPS_API_KEY`.
- **Full environment readiness in `context`:** `context` now reports `workspace_path`, live `.env` `env_paths` (paths only, never secrets), and `media_tools` (`ffmpeg`/`ffprobe` availability + OS install fix), and marks optional fallback renderers clearly.
- **Self-healing workflow skills & plugin icon:** Added `oc-mcp` preflight/troubleshooting guidance to `openclips` and `openclips-setup` skills plus a bundled 512×512 plugin icon (`.claude-plugin/icon.png`) for zero-warning `claude plugin validate`.

### Fixed

- **Workspace survives `claude plugin uninstall`:** Moved the default persistent **Workspace** out of ephemeral plugin data into `~/.local/share/openclips/workspace` (and automatically migrates existing v0.5.0–v0.5.2 plugin-data workspaces on first launch) so uninstalling/reinstalling the plugin never wipes Accounts, Boards, Cast, Memory, or Runs.
- **Project-folder `.env` discovery & optional `OPENCLIPS_API_BASE`:** `adapters/env.py` now reads `$PWD/.env` and `~/.local/share/openclips/.env` live; `openclips_api` defaults `OPENCLIPS_API_BASE` to `https://api.openclips.ai` so setting `OPENCLIPS_API_KEY` alone works across plugins, CLI, `uvx`, `make doctor`, and Claude Desktop.
- **Bulletproof MCP launcher (`run-mcp.sh`):** Augments minimal macOS/Linux GUI `PATH`s (`/opt/homebrew/bin`, `~/.local/bin`, Node managers), uses PID-aware stale lock cleanup (eliminating 120 s deadlock after hard kills), removes slow `pip --upgrade pip` during the 30 s MCP handshake, reuses pre-warmed shared venvs, pins git fallback to `@v<version>`, supports Windows Git Bash venv paths, and logs startup/HyperFrames diagnostics to `mcp-startup.log` and `hyperframes-warmup.log`.
- **Zero-argument `openclips-mcp` & cleaner Claude `userConfig`:** `core.mcp` defaults to `~/.local/share/openclips/workspace` when `--workspace`/`OPENCLIPS_WORKSPACE` are omitted, removed unnecessary `openclips_api_base` prompt from Claude `userConfig`, aligned Node.js 22+ requirements across docs/Makefile, and added copy-paste `claude_desktop_config.json`.

## [0.5.2] - 2026-12-10

### Added

- **Single-key OpenClips audio routing:** Added OpenClips API voiceover, music, SFX, and transcript models (`openclips-voice`, `openclips-music`, `openclips-sfx`, `openclips-scribe`) with key-aware default routing so `OPENCLIPS_API_KEY` alone handles image, video, voice, music, SFX, and transcription without requiring `ELEVENLABS_API_KEY`.
- **Pre-approval provider & engine readiness checks:** `context` now exposes ready/missing `providers` and render `engines`; `plan check`, `cast draw`, and `style learn` refuse missing provider keys or render engines before asking for spend approval.
- **Zero-friction setup & `make doctor`:** Added `tools/doctor.py` (`make doctor`), root `.mcp.json`, multi-version Python `>= 3.12` detection (`3.14`/`3.13`/`3.12`/uv), automatic HyperFrames `0.9.75` pre-caching in `make setup` and `run-mcp.sh`, and fast PyPI wheel installs with GitHub fallback.
- **Partial-key regression suite:** Added `only_keys` test fixture and 20 regression tests (`tests/test_provider_key_routing.py`) covering partial-key routing, live `.env` reload, multi-wave approval carry-forward, caption cut clearance, loudness convergence, font subsetting, and packaging.

### Fixed

- **Live `.env` reload:** Editing `.env` now reloads credentials dynamically without restarting or reconnecting `/mcp`.
- **Spend accounting & Money Gate UX:** Prevented completed paid OpenClips jobs from recording `$0.00` unless explicitly marked as free grants, carried unchanged-plan wave approvals across post-voice digest shifts without asking for a second yes, and standardized all user-facing approval costs to two decimal places (`$X.XX`).
- **Video craft & verification:** Auto-cleared captions from visual and measured shot cuts, added iterative `-14 LUFS` loudness convergence, blocked `verdict` (`status: accepted`) over failed `render verify` reports, fixed `placement: "top"` in both HyperFrames and EffectCraft, fixed engine-aware build cache matching, subsetted HyperFrames kit `@font-face` bundles to only fonts used by the timeline, eliminated false `9:16` presenter framing and unchanged-asset warnings, auto-retimed mild clip shortfalls, and added `low_resolution_upscale` warnings for `<720p` footage targeting `1080p`.
- **Short-edit defaults & `cast keep` ergonomics:** Auto-synthesized Frame-0 `top` hooks from `brief.frame0_text`, auto-attached kept logos to `end_card: {}`, allowed in-place `cast keep` rights upgrades (`reference` -> `mine`/`licensed`), and clarified `publisher` rights guidance.
- **Packaging:** Added `fonttools>=4.50` to `pyproject.toml` runtime dependencies and fixed README install commands.

## [0.5.1] - 2026-12-09

### Changed

- **100% MIT offline timeline runtime:** Replaced bundled proprietary `kit/vendor/gsap.min.js` with a first-party MIT deterministic timeline engine (`kit/vendor/timeline.js`, `window.OpenClipsTimeline`) compatible with offline HyperFrames static and video compositions, Three.js scenes, and camera rigs. Updated `THIRD_PARTY_NOTICES.md` and packaging checks accordingly.
- **README redesign & onboarding:** Added 30-second install commands for Claude Code, Codex (`skills.sh`), Grok Build, Antigravity, and `uvx`; clear free-local vs. `OPENCLIPS_API_KEY` (top-up Credits) vs. Hosted OpenClips MCP (OAuth) callouts; visual 9-pack Style Pack gallery; feature comparison table; and Style Pack contribution guide.
- **OpenClips Library Elements, Avatars & `element_refs` linking:** Added `adapters/library.py` and extended `cast` (`action: list | register | avatar_status`) plus `plan` `element_refs` (`element:<id>`, `element:<id>:look:<lookId>`, `avatar:<id>`) with `@Name` prompt linking to upload, register, and list Characters (with Money-Gate-protected OpenClips Avatar training & BytePlus `seedanceAssetUri` sync), Outfits/Looks, Locations/Scenes, Environments, Styles, and Library Reference assets.
- **Unified `OpenClips` plugin & manifest naming:** Standardized the marketplace, plugin, skill, manifests, docs, and user-agent identifiers to `openclips` / `OpenClips` (`openclips@openclips`, `plugins/openclips/`, `skills/openclips/`).
- **Cloud MCP & pricing clarity:** Clarified `plugins/openclips/README.md` to distinguish Hosted OpenClips Platform MCP (`https://openclips.ai/mcp/`) from self-hosted OpenClips 9-tool Streamable HTTP deployments (`https://<your-openclips-mcp-host>/mcp`), and added a snapshot pricing/availability note to `docs/models.md`.

### Added

- **Public CI & community health:** Added `.github/workflows/ci.yml` (Python 3.12 & 3.13 matrix running `tools/validate.py` and offline `pytest`), `CODE_OF_CONDUCT.md` (Contributor Covenant v2.1), structured GitHub Issue templates (`.github/ISSUE_TEMPLATE/style-pack.yml`, `bug-report.yml`, `config.yml`), and `.github/PULL_REQUEST_TEMPLATE.md`.
- **Ecosystem discovery manifests:** Added Official MCP Registry `server.json`, `smithery.yaml`, PyPI discovery `keywords`/`classifiers`/URLs in `pyproject.toml`, and automated manifest parity tests.

## [0.5.0] - 2026-12-09

### Added

- Open-source release of **OpenClips v2** (`openclips-core`) under the MIT License.
- Unified 9-tool platform contract (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`) across CLI, local stdio MCP, Cloud Streamable HTTP MCP, and standalone Python package.
- Multi-platform plugin manifests and workflow skills (`openclips`, `openclips-setup`, `openclips-verdict`) for Claude Code, OpenAI Codex / ChatGPT Work, xAI Grok Build / Grok Bot, and Google Antigravity.
- Four-level isolation (`Workspace -> Account -> Board -> Run`), Money Gate cost/disclosure approvals (`core/jobs.py`), and bounded OpenClips Memory & Reflection (`core/memory.py`).
- Curated global **Catalog** (`packs/`) with Style Packs, Formats, platform sizes, Cast sheets, hook/script/research/performance rules, and offline eval suites.
- Brand-neutral **Renderer Kit** (`kit/`) with HyperFrames-first video/static layouts, bundled OFL-1.1 desktop fonts, normalized 48 kHz SFX library, YuNet face framing, and dual-engine 2D-to-3D floor plan rendering (Three.js r187 Studio + Blender 5.x Cycles).
- Cloud render worker and Blender render worker Dockerfiles (`deploy/`), plus full offline validation gate (`tools/validate.py`) and pytest test suite.
