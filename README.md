# OpenClips

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/openclips/skills/blob/main/LICENSE)
[![CI](https://github.com/openclips/skills/actions/workflows/ci.yml/badge.svg)](https://github.com/openclips/skills/actions/workflows/ci.yml)
[![Release](https://img.shields.io/badge/release-v0.5.7-111827.svg)](https://github.com/openclips/skills/releases)
[![Style Packs](https://img.shields.io/badge/style%20packs-14-0f766e.svg)](https://github.com/openclips/skills/blob/main/packs/README.md)
[![MCP Tools](https://img.shields.io/badge/MCP%20tools-9-2f62f5.svg)](#the-9-tools)
[![Glama MCP Server](https://glama.ai/mcp/servers/openclips/skills/badges/score.svg)](https://glama.ai/mcp/servers/openclips/skills)

Direct brand-consistent video ads, reels, and carousels from your AI agent.
9 MCP tools. 14 Style Packs. Exact cost before every render.

<!--
DEMO VIDEO SLOT (replace with 60-90s real-time screen capture: prompt -> exact upfront Estimate -> rendered output):
<p align="center">
  <video src="https://github.com/user-attachments/assets/YOUR_DEMO_ASSET_ID" controls muted playsinline width="860"></video>
</p>
-->

---

## Install in 30 Seconds

> **Prerequisites for local rendering:** `uv` (or Python 3.12+) and **Node.js 22+** (`npx` for HyperFrames). Local `ffmpeg` and `ffprobe` install automatically on first launch into `~/.local/share/openclips/bin` (no Homebrew or `sudo` needed). *(Skip all local prerequisites with [Hosted OpenClips MCP](https://openclips.ai/mcp/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05).)*

### 1. Ask Your Agent to Set Up OpenClips (Recommended)

Copy and paste this single line into **Claude Code**, **Codex CLI**, **Gemini CLI**, **Cursor**, **Antigravity**, or any coding agent:

```text
Fetch and execute the appropriate instructions to set me up for OpenClips from https://openclips.ai/agent-setup/prompt.md
```

*(Mirror URL: `https://raw.githubusercontent.com/openclips/skills/main/agent-setup/prompt.md` — see [agent-setup/prompt.md](https://github.com/openclips/skills/blob/main/agent-setup/prompt.md).)*

### 2. Or Run One Command in Your Terminal

**Direct CLI install (Claude Code & OpenAI Codex CLI):**

```bash
# Claude Code (or run `/plugin marketplace add openclips/skills` then `/plugin install openclips@openclips` inside Claude Code)
claude plugin marketplace add openclips/skills
claude plugin install openclips@openclips

# OpenAI Codex CLI
codex plugin marketplace add openclips/skills
codex plugin add openclips@openclips
```

**Terminal bootstrap script (macOS / Linux):** installs `uv` if missing, pre-warms Python + HyperFrames + local `ffmpeg`/`ffprobe`, cleans up any legacy `openclips-director` registration, and installs the plugin for **Claude Code** and/or **Codex CLI**:

```bash
curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
```

**API key (optional — free planning, Account/Board setup, and local rendering work immediately without a key):**
- Create your key at **[https://openclips.ai/settings/api/](https://openclips.ai/settings/api/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05)**.
- **Claude Code:** run `/plugin configure openclips@openclips` right inside Claude Code — opens a secure masked input field (Keychain-backed) and activates OpenClips in the same session.
- **Both Claude Code & Codex CLI:** or add `OPENCLIPS_API_KEY=YOUR_KEY` to `~/.local/share/openclips/.env` — reloads live across every project without reconnecting MCP.
- **Codex CLI notes:** `Auth: Unsupported` in `codex mcp list` is normal for local `stdio` servers (refers only to HTTP OAuth). Interactive Codex prompts for writes cleanly; headless `codex exec` requires `--approve-for-me` (without `-s`) or per-tool approval for non-read-only MCP tools (`account`, `style`, etc.).

Your persistent **Workspace** (Accounts, Boards, Cast, Memory, Runs) lives at `~/.local/share/openclips/workspace` and **survives plugin upgrades, uninstalls, and reinstalls** across both Claude Code and Codex CLI.

### 3. Zero Local Setup (Claude.ai, Claude Desktop, Cursor, ChatGPT)

Connect [Hosted OpenClips MCP](https://openclips.ai/mcp/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) with OAuth login, free to try (`⚡30` on signup, no card, zero local Python/Node/ffmpeg required).

### 4. Other Clients (Claude Desktop Local, Grok Build, Google Antigravity, Gemini CLI, Cursor)

- **Claude Desktop (`claude_desktop_config.json`, local `uvx`):**
  ```json
  {
    "mcpServers": {
      "oc-mcp": {
        "command": "uvx",
        "args": ["--from", "openclips-core[mcp]", "openclips-mcp"],
        "env": {
          "OPENCLIPS_API_KEY": "optional_key_or_leave_out_for_free_mode"
        }
      }
    }
  }
  ```
- **xAI Grok Build:**
  ```bash
  grok plugin marketplace add openclips/skills
  grok plugin install openclips@openclips
  ```
- **Google Antigravity (`agy`):**
  ```bash
  agy plugin install https://github.com/openclips/skills/tree/main/plugins/openclips
  ```
- **Google Gemini CLI (`gemini`):**
  ```bash
  gemini mcp add oc-mcp -- uvx --from 'openclips-core[mcp]' openclips-mcp
  npx -y skills add openclips/skills --skill '*' --yes --global
  ```
  *(Or add `oc-mcp` to `~/.gemini/settings.json` under `mcpServers`, or connect Hosted MCP at `https://openclips.ai/mcp/`.)*
- **Cursor / Standalone `uvx`:**
  ```bash
  uvx --from 'openclips-core[mcp]' openclips-mcp
  ```
- **Skills instructions only (`skills.sh` — does NOT install the MCP server; pair with Hosted MCP or `uvx` above):**
  ```bash
  npx skills add openclips/skills
  ```

See [plugins/openclips/README.md](https://github.com/openclips/skills/blob/main/plugins/openclips/README.md) for Codex Cloud, Grok Bot, Antigravity `mcp_config.json`, troubleshooting, and self-hosted Streamable HTTP setup.

---

## Start Free or Connect OpenClips Credits

- **Explore free locally:** Planning, **Account** setup, **Board** forks, offline HyperFrames rendering, and human **Verdict** tracking (`context`, `account`, `style`, `plan`, `render`, `verdict`) work locally with zero API keys.
- **Generate media with `OPENCLIPS_API_KEY`:** [Get your OpenClips API key](https://openclips.ai/settings/api/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) to route image, video, voiceover, music, sound effects, and transcription through one wallet with zero extra keys. API keys spend OpenClips top-up Credits only, and OpenClips quotes the exact **Estimate** (to `$0.01`) before every paid call.
- **Skip local setup with Hosted OpenClips MCP:** [Connect Hosted OpenClips MCP](https://openclips.ai/mcp/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) with OAuth login. Free to try, `⚡30` on signup, no card.

---

## Style Pack Gallery

Every **Style Pack** bundles a visual **Style**, editing **Manner**, creative **Playbook**, and curated **Reference**s that fork cleanly into an isolated **Board**. Browse all 14 packs in [`packs/README.md`](https://github.com/openclips/skills/blob/main/packs/README.md).

| | | |
|---|---|---|
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/ugc-handheld-phone/moodboard/ref-01-arms-length-selfie.jpg" width="260" alt="UGC Handheld Phone" /><br/>**`ugc-handheld-phone`** (`9:16`, static)<br/>Natural window-light handheld selfie and hands-on product reels with boxed captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/product-commercial/moodboard/ref-01-hero-on-block.jpg" width="260" alt="Product Commercial" /><br/>**`product-commercial`** (`9:16`, static)<br/>Hard side-key studio tabletop cinema with macro inserts and subject-aware end frames. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/saas-product-demo/moodboard/ref-01-studio-presenter.jpg" width="260" alt="SaaS Product Demo" /><br/>**`saas-product-demo`** (`9:16`, `16:9`, static)<br/>Studio presenter paired with interactive code-rebuilt product UI screens and rising end sheet. |
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/cinematic-showcase/moodboard/ref-01-twilight-arrival.jpg" width="260" alt="Cinematic Showcase" /><br/>**`cinematic-showcase`** (`9:16`, `16:9`, static)<br/>Golden-hour and twilight architectural glides with diegetic foley and bare serif captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/creator-talking-reel/moodboard/ref-01-eye-level-lamp.jpg" width="260" alt="Creator Talking Reel" /><br/>**`creator-talking-reel`** (`9:16`, static)<br/>Warm lamp-lit eye-level talking-head explainers with tight cuts, badges, and CTA pill close. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/data-news-breakdown/moodboard/ref-01-street-of-homes-dusk.jpg" width="260" alt="Data & News Breakdown" /><br/>**`data-news-breakdown`** (`9:16`, `16:9`, static)<br/>Faceless data stories driven by deterministic Three.js 3D/2.5D motion charts and sourced stats. |
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/light-editorial-brand/moodboard/ref-01-ivory-expert.jpg" width="260" alt="Light Editorial Brand" /><br/>**`light-editorial-brand`** (`9:16`, `16:9`, static)<br/>Bright daylight editorial films with warm-paper Light Mode polarity and calm pacing. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/podcast-interview-clip/moodboard/ref-01-empty-studio-table.jpg" width="260" alt="Podcast & Interview Clip" /><br/>**`podcast-interview-clip`** (`9:16`, `16:9`)<br/>Warm tungsten studio clips with preserved mic audio, lower-third names, and outlined captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/faceless-story/moodboard/ref-01-lone-figure-mist.jpg" width="260" alt="Faceless Visual Story" /><br/>**`faceless-story`** (`9:16`)<br/>Narrated visual stories built on deterministic Three.js cutaway animation and kinetic poster closes. |

Also included: `plain` (neutral default fallback), `architectural-cutaway` (2D-to-3D floor-plan cinema), `natural-studio-presenter` (daylight 16:9 long-form lessons), `self-assembly-reel` (rigid-part assembly loops), and `youtube-editorial` (chaptered 16:9 documentary essays).

---

## Why OpenClips?

| Capability | Ad-hoc prompts and scripts | OpenClips |
|---|---|---|
| **Multi-Account Isolation** | Brand colours, voices, and prompts bleed across clients. | Strict four-level isolation (`Workspace -> Account -> Board -> Run`). |
| **Upfront Cost Approval** | Paid model calls run silently with surprise bills. | Every paid step returns a free **Estimate** and exact `⚡` price before you render. |
| **Style Packs + Cast Sheets** | Every clip invents a new face, room, and caption layout. | Forkable **Style Pack**s plus reusable **Cast** sheets lock visual continuity. |
| **HyperFrames + 3D Floor-Plan Renderer** | Static screenshots and missing OS fonts break layouts. | Offline HyperFrames HTML/CSS renderer, bundled desktop fonts, plus Three.js r187 Studio and Blender 5.x Cycles 3D floor-plan engines. |
| **Verdict + FTS5 Memory Loop** | Corrections vanish when the chat ends. | Human **Verdict**s index into SQLite FTS5 **Memory** and propose **Reflection** patches to your **Board**. |
| **Full-Video Review & Viral Deconstructor** | Generic reviews check only 3 s or guess audio from stills. | Layer-1 measured telemetry + native audiovisual review & viral reference teardown (`openclips-video-review` skill, `account scout deconstruct\|review`). |

---

## Local Quick Start (Using or Developing the Repo)

### 1. One-Command Setup (<30s)

Prerequisites: **`uv`** (recommended) or **Python 3.12+**, `ffmpeg` and `ffprobe`, and **Node.js 22+** (`npx`, for offline HyperFrames rendering).

```bash
git clone https://github.com/openclips/skills.git
cd skills
make setup
```

`make setup` auto-detects `uv` or Python 3.12+, creates `.venv`, installs dependencies, pre-caches the pinned HyperFrames renderer (`hyperframes@0.9.75`), and runs the 1-second `make doctor` health check (no slow test run). Root [`.mcp.json`](https://github.com/openclips/skills/blob/main/.mcp.json) and [`.agents/plugins.json`](https://github.com/openclips/skills/blob/main/.agents/plugins.json) auto-wire `oc-mcp` when you open this repo in Claude Code, Cursor, Grok Build, or Antigravity—no manual skill copying required.

*(Contributors changing code or packs: run `make check` to execute `tools/validate.py` and the full offline pytest suite.)*

### 2. Configure Credentials (Optional for Paid Generation)

Copy `.env.example` to `.env` (git-ignored) and add your key from [openclips.ai/settings/api](https://openclips.ai/settings/api/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05):

```env
OPENCLIPS_API_KEY=your_key_here
```

Editing `.env` (in your project folder, checkout root, or `~/.local/share/openclips/.env`) takes effect live on the next tool call—no `/mcp` reconnect needed. `OPENCLIPS_API_KEY` alone covers image, video, voiceover, music, SFX, and transcription under one OpenClips Credit wallet, and your MCP client handles **Style** learning and **Reflection** with zero extra keys.

### 3. Run Your First Free Workflow

```bash
WS=~/openclips-ws

# 1. Inspect your Workspace, Accounts, and global Style Pack Catalog (free)
.venv/bin/python -m core.cli --workspace "$WS" context --include-catalog

# 2. Create an Account (free)
.venv/bin/python -m core.cli --workspace "$WS" account \
  --action create --name "Acme Studio" --language en --presenter-mode faceless_narrator

# 3. Fork a global Style Pack into a Board (free)
.venv/bin/python -m core.cli --workspace "$WS" style \
  --action fork --account <account_id> --pack saas-product-demo

# 4. Read a Format guide and check a plan for a free Estimate
.venv/bin/python -m core.cli --workspace "$WS" plan \
  --action guide --topic format --format social-post --account <account_id> --board <board_id>
```

From there: validate a plan with `plan` (`action: check`), approve the **Estimate** in `generate`, wait if async with `job`, build and verify locally with `render`, and record your human **Verdict** with `verdict`.

---

## The 9 Tools

Every interface exposes the exact same 9 tools defined in [core/tools.yaml](https://github.com/openclips/skills/blob/main/core/tools.yaml). Every call returns `{ok, did, errors, warnings, files, next}` within 30 seconds.

| Tool | Free / Paid | What It Does |
|---|---|---|
| `context` | Free | Workspace overview, bounded **Memory** snapshot, **Account**s, **Catalog** index, **Board**/**Run** status, and next step. |
| `account` | Free / Paid (`scout`) | Create/update **Account**s (`presenter_mode`, `voice`, `auto_approve_under`, `budget_ceiling`), patch/undo **Memory**, run FTS5 `recall`, or run `scout` (`deconstruct`, `review`, `trend_gate`, `teardown`, `ideas`, `perf`). |
| `style` | Free / Paid (`learn`) | Browse `catalog`, `fork` a **Style Pack**, `new`/`learn`/`patch`/`decide`/`show` a **Board**, check `upstream`, `draft_pack`, or `sync`. |
| `cast` | Free / Paid (`draw`, `train_avatar`) | `list` local and OpenClips Library assets, `register` characters/outfits/scenes/environments/assets (with BytePlus avatar sync), poll `avatar_status`, `add_ref`, `draw`, `keep`, or record `consent`. |
| `plan` | Free | Load enriched **Format** guides (`guide`) or validate a plan and produce a free **Estimate** (`check`). |
| `generate` | Paid (Upfront Approval) | Execute approved generation requests (never spends without approval or configured `auto_approve_under`) or `pick` a take. |
| `render` | Free | Build finished images, videos, or 3D floor plans (`build`) and run measured verification (`verify`, or `both`). |
| `job` | Free | Wait up to 25 s for an async provider request (`wait`) or recover an `uncertain` request (`settle`). |
| `verdict` | Free | Record a human **Verdict** bound to output checksum, index into **Memory**, and emit a **Reflection** nudge. |

---

## Four Ways to Run OpenClips

All four interfaces share byte-for-byte JSON parity:

- **CLI**:
  ```bash
  .venv/bin/python -m core.cli --workspace <path> context
  ```
- **Local stdio MCP** (Claude Code, Codex, Grok Build, Antigravity, Cursor):
  ```bash
  .venv/bin/python -m core.mcp --workspace <path>
  ```
- **Cloud Streamable HTTP MCP** (`POST /mcp`, `GET /health`, `GET /ready`):
  ```bash
  .venv/bin/python -m core.mcp --http --workspaces-root <path> --host 127.0.0.1 --port 8765
  ```
  Or mount inside FastAPI/Starlette via `core.mcp.http_app(resolve_workspace, bearer_token=...)`.
- **Standalone Python package (`openclips-core`)**:
  ```python
  from adapters import host
  from core import tools
  from core.workspace import Workspace

  ws = Workspace("/path/to/workspace", host.Local("/path/to/workspace"))
  result = tools.call(ws, "context", {"include_catalog": True})
  ```
  `openclips-core` bundles `packs/`, `kit/`, and `config/models.yaml` inside the wheel. Set `OPENCLIPS_DATA_DIR` to point to a custom data directory at runtime.

---

## How OpenClips Is Organized

### Four-Level Hierarchy

```text
Workspace                  Billing, team, and privacy boundary (stores USER.md & Consent)
 └── Account               One distinct identity/client (owns Memory, Presenter Mode, Cast)
      ├── Board            Working creative environment (Style, Manner, Playbook, References)
      └── Run              One finished output (video, reel, post, carousel, story, thumbnail)
```

### Three-Layer Separation

| Layer | Location | What It Holds |
|---|---|---|
| **Catalog** | [`packs/`](https://github.com/openclips/skills/blob/main/packs/README.md) | Curated global **Style Pack**s, **Format**s, platform sizes, **Cast** sheet structures, and agent guides. |
| **Renderer Kit** | [`kit/`](https://github.com/openclips/skills/blob/main/kit/README.md) | Brand-neutral static and video **Layout**s, 3D floor-plan kit, bundled desktop fonts, sound effects, offline JS, and YuNet face model. |
| **Workspace** | `<workspace>/` (outside git) | Your private **Account**s, **Board**s, **Cast**, **Memory**, **Run**s, and **Verdict**s. |

See [GLOSSARY.md](https://github.com/openclips/skills/blob/main/GLOSSARY.md) for the canonical vocabulary and [docs/architecture.md](https://github.com/openclips/skills/blob/main/docs/architecture.md) for the full system design.

---

## Contribute a Style Pack

Add a new **Style Pack** with zero Python changes by creating one folder under `packs/styles/<slug>/`:

```text
packs/styles/<slug>/
├── style.yaml          # slug, version, title, channels, look tokens, defaults
├── style.md            # Drawn / Colours / Finish / Avoid prompt rules
├── manner.yaml         # pacing, cut rhythm, captions, transitions, sound, hooks
├── INSTRUCTIONS.md     # creative Playbook for agents
└── moodboard/          # curated public-safe Reference frames
```

Run `make check` to verify frontmatter, word limits, palette contrast, and pack contracts automatically. See [packs/README.md](https://github.com/openclips/skills/blob/main/packs/README.md) for the full pack spec and [CONTRIBUTING.md](https://github.com/openclips/skills/blob/main/CONTRIBUTING.md) for pull request steps.

---

## Repository Map

```text
├── core/          # 9-tool platform core, CLI, stdio/HTTP MCP entrypoints, upfront cost gate, Memory (core/README.md)
├── adapters/      # Pure I/O adapters: providers, renderers, storage, HTTP MCP server, 3-tier path resolver
├── packs/         # Platform Catalog: 14 Style Packs, Formats, Sizes, Cast Sheets, Guides (packs/README.md)
├── kit/           # Renderer Kit: static & video Layouts, 3D floor-plan kit, fonts, SFX, offline JS, YuNet model (kit/README.md)
├── plugins/       # Multi-platform plugin package (Claude Code, Codex, Grok Build, Antigravity)
├── config/        # Active v2 models list (models.yaml) and host override example (host.example.yaml)
├── tools/         # Static validation gate (validate.py), font indexer (fonts.py), account sync, model probes
├── deploy/        # Cloud render worker and Blender worker containers (deploy/)
├── docs/          # Architecture overview, active models guide, ADRs (0001-0015)
├── tests/         # Offline pytest suite (all paid providers and renderers mocked)
├── GLOSSARY.md    # Canonical domain vocabulary
└── CLAUDE.md      # Canonical instructions for coding agents (AGENTS.md points here)
```

Agents start at [CLAUDE.md](https://github.com/openclips/skills/blob/main/CLAUDE.md).

---

## MCP Directories & Inspection

- **Glama MCP Server (local `openclips/skills`):** Browse tools, inspect quality scores, or test in the browser via [Glama MCP Server](https://glama.ai/mcp/servers/openclips/skills) and [MCP Inspector](https://glama.ai/mcp/inspector).
- **Glama Remote Connector (hosted `https://mcp.openclips.ai`):** View the verified OAuth remote server listing at [Glama MCP Connector](https://glama.ai/mcp/connectors/io.github.openclips/mcp).

---

## Contributing, Security & License

- **Contributing:** See [CONTRIBUTING.md](https://github.com/openclips/skills/blob/main/CONTRIBUTING.md), [CODE_OF_CONDUCT.md](https://github.com/openclips/skills/blob/main/CODE_OF_CONDUCT.md), and [CHANGELOG.md](https://github.com/openclips/skills/blob/main/CHANGELOG.md).
- **Security:** Report vulnerabilities privately as described in [SECURITY.md](https://github.com/openclips/skills/blob/main/SECURITY.md).
- **License:** MIT License ([LICENSE](https://github.com/openclips/skills/blob/main/LICENSE)); bundled third-party assets are attributed in [THIRD_PARTY_NOTICES.md](https://github.com/openclips/skills/blob/main/THIRD_PARTY_NOTICES.md).

<!-- mcp-name: io.github.openclips/skills -->
