# Changelog

All notable changes to **OpenClips** are documented in this file.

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
