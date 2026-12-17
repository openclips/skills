<p align="center">
  <a href="https://openclips.ai/skills/?utm_source=github&utm_medium=readme&utm_content=hero_banner">
    <img src="https://media.openclips.ai/site/og/skills-a363e741.jpg" width="880" alt="OpenClips Skills: Multi-Model AI Creative Production Engine" />
  </a>
</p>

<h1 align="center">OpenClips Skills</h1>

<p align="center">
  <a href="https://skills.sh/openclips/skills"><img src="https://img.shields.io/endpoint?style=flat&url=https%3A%2F%2Fskills.sh%2Fapi%2Fbadge%2Fopenclips%2Fskills" alt="skills.sh installs" /></a>
  <a href="https://github.com/openclips/skills/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" /></a>
  <a href="https://github.com/openclips/skills/actions/workflows/ci.yml"><img src="https://github.com/openclips/skills/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/openclips/skills/releases"><img src="https://img.shields.io/badge/release-v0.5.8-111827.svg" alt="Release" /></a>
  <a href="https://github.com/openclips/skills/blob/main/packs/README.md"><img src="https://img.shields.io/badge/style%20packs-18-0f766e.svg" alt="Style Packs" /></a>
  <a href="#the-9-tools"><img src="https://img.shields.io/badge/MCP%20tools-9-2f62f5.svg" alt="MCP Tools" /></a>
  <a href="https://glama.ai/mcp/servers/openclips/skills"><img src="https://glama.ai/mcp/servers/openclips/skills/badges/score.svg" alt="Glama MCP Server" /></a>
</p>

<p align="center">
  <strong>Raw model APIs make clips. OpenClips Skills ship finished campaigns.</strong>
</p>

<p align="center">
  <strong>OpenClips.ai (by Coinis)</strong> pairs frontier video, image, audio, and offline motion models into one MIT production pipeline with durable Brand Memory and an exact ⚡ price before every render.
</p>

<p align="center">
  <a href="https://openclips.ai/chat/?utm_source=github&utm_medium=readme&utm_content=try_browser"><strong>Try in Browser (OpenClips Director)</strong></a> ·
  <a href="https://openclips.ai/skills/?utm_source=github&utm_medium=readme&utm_content=skills_hub">Explore Skills Hub</a> ·
  <a href="https://openclips.ai/mcp/?utm_source=github&utm_medium=readme&utm_content=hosted_mcp">Hosted MCP (<code>mcp.openclips.ai</code>)</a> ·
  <a href="#multi-model-recipe-showcase">Recipes</a> ·
  <a href="https://github.com/openclips/skills/blob/main/README.zh-CN.md">简体中文</a>
</p>

---

## Install in 30 Seconds

> **Prerequisites for local rendering:** `uv` (or Python 3.12+) and **Node.js 22+** (`npx` for HyperFrames). Local `ffmpeg` and `ffprobe` install automatically on first launch into `~/.local/share/openclips/bin` with no Homebrew or admin privileges required. *(Skip all local setup with [Hosted OpenClips MCP](https://openclips.ai/mcp/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) at `https://mcp.openclips.ai` or run zero-install in [OpenClips Director](https://openclips.ai/chat/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05).)*

### 1. One-Command Agent Skills Install (`skills.sh` & GitHub CLI)

Install all OpenClips agent playbooks across Claude Code, Codex, Cursor, Gemini CLI, Windsurf, and Antigravity:

```bash
# Recommended: Vercel skills.sh CLI (tracks live installs on skills.sh/openclips/skills)
npx skills add openclips/skills

# Or via GitHub CLI
gh skill install openclips/skills
```

Pair the installed skills with either the **9-tool local MCP plugin** below or [Hosted OpenClips MCP (`https://mcp.openclips.ai`)](https://openclips.ai/mcp/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) (`⚡30` on signup, free to try, no card).

### 2. Ask Your Agent to Wire Everything Automatically (Plugin + 9-Tool MCP)

Paste this single line into **Claude Code**, **Codex CLI**, **Gemini CLI**, **Cursor**, **Antigravity**, or any coding agent:

```text
Fetch and execute the appropriate instructions to set me up for OpenClips from https://openclips.ai/agent-setup/prompt.md
```

*(Mirror URL: `https://raw.githubusercontent.com/openclips/skills/main/agent-setup/prompt.md`. See [agent-setup/prompt.md](https://github.com/openclips/skills/blob/main/agent-setup/prompt.md).)*

### 3. Direct Plugin Install (Claude Code, Codex CLI, or Terminal Bootstrap)

```bash
# Claude Code (or run `/plugin marketplace add openclips/skills` then `/plugin install openclips@openclips` inside Claude Code)
claude plugin marketplace add openclips/skills
claude plugin install openclips@openclips

# OpenAI Codex CLI
codex plugin marketplace add openclips/skills
codex plugin add openclips@openclips
```

**macOS / Linux bootstrap script** (installs `uv` if missing, pre-warms Python + HyperFrames + local `ffmpeg`/`ffprobe`, and registers the plugin for Claude Code and/or Codex CLI):

```bash
curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
```

**API key (optional: local planning, Account/Board setup, Memory, and offline HyperFrames rendering work immediately at `$0`):**
- Create your key at **[https://openclips.ai/settings/api/](https://openclips.ai/settings/api/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05)**.
- **Claude Code:** run `/plugin configure openclips@openclips` inside Claude Code to open a masked OS Keychain field and activate OpenClips in the same session.
- **Both Claude Code & Codex CLI:** or add `OPENCLIPS_API_KEY=YOUR_KEY` to `~/.local/share/openclips/.env`. It reloads live across every project without reconnecting MCP.
- **Codex CLI notes:** `Auth: Unsupported` in `codex mcp list` is normal for local `stdio` servers (applies only to HTTP OAuth). Headless `codex exec` requires `--approve-for-me` (without `-s`) or per-tool approval for non-read-only MCP tools (`account`, `style`, etc.).

Your persistent **Workspace** (Accounts, Boards, Cast, Memory, Runs) lives at `~/.local/share/openclips/workspace` and **survives plugin upgrades, uninstalls, and reinstalls** across both Claude Code and Codex CLI.

### 4. Other Clients (Hosted OAuth MCP, Claude Desktop, Grok Build, Antigravity, Gemini CLI, Cursor)

- **Hosted OAuth MCP (`https://mcp.openclips.ai`, zero local setup):** Connect Claude, Claude Desktop, ChatGPT, or Cursor over OAuth at [openclips.ai/mcp/](https://openclips.ai/mcp/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05). Free to try with `⚡30` on signup and no card required.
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
- **Cursor / Standalone `uvx`:**
  ```bash
  uvx --from 'openclips-core[mcp]' openclips-mcp
  ```

See [plugins/openclips/README.md](https://github.com/openclips/skills/blob/main/plugins/openclips/README.md) for Codex Cloud, Grok Bot, Antigravity `mcp_config.json`, troubleshooting, and self-hosted Streamable HTTP setup.

---

## How OpenClips Pairs Models Into One Production System

Single-model wrappers hand an agent a raw video API and leave it to guess framing, brand rules, audio balance, and pacing. OpenClips treats each creative task as a **5-layer multi-model pipeline**, routing every shot to the specialized model best suited for that job under one Credit wallet:

```text
[1 Brand URL + 1 Reference Reel]
   |
   +--> 1. Brand, Script & Memory ($0 local)
   |       Workspace -> Account -> Board + ACCOUNT.md Memory (SQLite FTS5 + Reflection)
   |
   +--> 2. Cast & Visual Keyframes (Image Models)
   |       Cast sheets, product stills, and static ad layouts (Seedream 5.5, Nano Banana Pro, GPT Image)
   |
   +--> 3. Scene-Matched Video & Presenters (Video Models)
   |       Best model per shot: Seedance 2.5, Kling, Wan 3.0 First+Last Frame, Gemini Omni Flash, Presenter Takes
   |
   +--> 4. Voice, Music, SFX & Timing (Audio Models)
   |       48 kHz voiceover, music beds, foley SFX, and word-level timing mastered to -14 LUFS
   |
   +--> 5. Local Compositing, 3D & Layer-1 QA ($0 offline)
           HyperFrames HTML/CSS motion graphics, Three.js / Blender 3D floor plans, measured audiovisual review
   |
[Exact ⚡ Credit Estimate before spend -> Finished multi-format campaign: 3 video hooks + static ads + carousels]
```

Live model catalog and real-time rates are served dynamically from [`/api/catalog/`](https://openclips.ai/pricing.md) and mapped declaratively in [`config/models.yaml`](https://github.com/openclips/skills/blob/main/config/models.yaml) (zero hardcoded vendor lock-in).

---

## Multi-Model Recipe Showcase

Each recipe pairs multiple specialized models into one reproducible creative output. Every workflow returns a free **Estimate** with the exact `⚡` price before any paid render runs. Full step-by-step prompts and CLI commands live in [`examples/README.md`](https://github.com/openclips/skills/blob/main/examples/README.md).

| Recipe | Style Pack | Model Pairing Pipeline | Output Format | Remake Prompt |
|---|---|---|---|---|
| **1. SaaS Product Launch Reel** | `saas-product-demo` | Cast portrait (`sheet.draw`) + Presenter take (`presenter.speak`) + HyperFrames interactive UI motion (`$0` local) + 48 kHz VO (`voice.speak`) | `9:16` / `16:9` Video + Static Ads | *"Build a 3-hook SaaS demo reel for `https://your-url.com` using `saas-product-demo`."* |
| **2. Handheld UGC Product Ad** | `ugc-handheld-phone` | Product & persona refs (`picture.draw`) + natural-motion shots (`clip.make`) + word-timed captions (`speech.read` + HyperFrames `$0`) | `9:16` Reel + 3 Hook Variants | *"Turn `https://your-store.com/product` into 3 handheld UGC hooks with `ugc-handheld-phone`."* |
| **3. Tabletop Product Commercial** | `product-commercial` | Macro hero keyframes (`picture.draw`) + First+Last Frame motion (`clip.make`) + foley SFX (`audio.sfx`) + subject-aware end frame (`$0` local) | `9:16` Cinema Ad + Carousel | *"Create a studio tabletop commercial for our flagship SKU with `product-commercial`."* |
| **4. 2D-to-3D Architectural Cutaway** | `architectural-cutaway` | Floor-plan parse + Three.js r187 / Blender Cycles 3D render (`$0` local) + narrated walkthrough (`voice.speak` + `music.compose`) | `9:16` / `16:9` 3D Tour | *"Convert this 2D floor plan PNG into a 3D cutaway video tour using `architectural-cutaway`."* |
| **5. Faceless Data & News Breakdown** | `data-news-breakdown` | Verified stat cards + deterministic Three.js 3D motion charts (`$0` local) + `voice.speak` + `music.compose` + Layer-1 QA | `9:16` / `16:9` Explainer | *"Turn this research URL into a 45s visual breakdown with `data-news-breakdown`."* |

See all 5 full reproducible recipes and CLI scripts in **[examples/README.md](https://github.com/openclips/skills/blob/main/examples/README.md)**.

---

## Start Free or Connect OpenClips Credits

- **Explore free locally (`$0`):** Planning, **Account** setup, **Board** forks, offline HyperFrames rendering, 3D floor-plan previews, and human **Verdict** tracking (`context`, `account`, `style`, `plan`, `render`, `verdict`) work locally with zero API keys.
- **Generate media with `OPENCLIPS_API_KEY`:** [Get your OpenClips API key](https://openclips.ai/settings/api/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) to route image, video, presenter, voiceover, music, sound effects, and transcription through one non-expiring top-up Credit wallet. OpenClips quotes the exact **Estimate** before every paid call.
- **Skip local setup with Hosted OpenClips MCP:** [Connect Hosted OpenClips MCP](https://openclips.ai/mcp/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) (`https://mcp.openclips.ai`) with OAuth login. Free to try, `⚡30` on signup, no card.

---

## Style Pack Gallery

Every **Style Pack** bundles a visual **Style**, editing **Manner**, creative **Playbook**, and curated **Reference**s that fork cleanly into an isolated **Board**. Browse all 18 packs in [`packs/README.md`](https://github.com/openclips/skills/blob/main/packs/README.md) or preview them live at [openclips.ai/skills/](https://openclips.ai/skills/?utm_source=github&utm_medium=readme&utm_content=style_gallery).

| | | |
|---|---|---|
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/ugc-handheld-phone/moodboard/ref-01-arms-length-selfie.jpg" width="260" alt="UGC Handheld Phone" /><br/>**`ugc-handheld-phone`** (`9:16`, static)<br/>Natural window-light handheld selfie and hands-on product reels with boxed captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/product-commercial/moodboard/ref-01-hero-on-block.jpg" width="260" alt="Product Commercial" /><br/>**`product-commercial`** (`9:16`, static)<br/>Hard side-key studio tabletop cinema with macro inserts and subject-aware end frames. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/saas-product-demo/moodboard/ref-01-studio-presenter.jpg" width="260" alt="SaaS Product Demo" /><br/>**`saas-product-demo`** (`9:16`, `16:9`, static)<br/>Studio presenter paired with interactive code-rebuilt product UI screens and rising end sheet. |
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/cinematic-showcase/moodboard/ref-01-twilight-arrival.jpg" width="260" alt="Cinematic Showcase" /><br/>**`cinematic-showcase`** (`9:16`, `16:9`, static)<br/>Golden-hour and twilight architectural glides with diegetic foley and bare serif captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/creator-talking-reel/moodboard/ref-01-eye-level-lamp.jpg" width="260" alt="Creator Talking Reel" /><br/>**`creator-talking-reel`** (`9:16`, static)<br/>Warm lamp-lit eye-level talking-head explainers with tight cuts, badges, and CTA pill close. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/data-news-breakdown/moodboard/ref-01-street-of-homes-dusk.jpg" width="260" alt="Data & News Breakdown" /><br/>**`data-news-breakdown`** (`9:16`, `16:9`, static)<br/>Faceless data stories driven by deterministic Three.js 3D/2.5D motion charts and sourced stats. |
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/light-editorial-brand/moodboard/ref-01-ivory-expert.jpg" width="260" alt="Light Editorial Brand" /><br/>**`light-editorial-brand`** (`9:16`, `16:9`, static)<br/>Bright daylight editorial films with warm-paper Light Mode polarity and calm pacing. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/podcast-interview-clip/moodboard/ref-01-empty-studio-table.jpg" width="260" alt="Podcast & Interview Clip" /><br/>**`podcast-interview-clip`** (`9:16`, `16:9`)<br/>Warm tungsten studio clips with preserved mic audio, lower-third names, and outlined captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/faceless-story/moodboard/ref-01-lone-figure-mist.jpg" width="260" alt="Faceless Visual Story" /><br/>**`faceless-story`** (`9:16`)<br/>Narrated visual stories built on deterministic Three.js cutaway animation and kinetic poster closes. |

Also included: `plain` (neutral default fallback), `architectural-cutaway` (2D-to-3D floor-plan cinema), `dark-narrative` (low-key motivated practical-light 16:9 / 9:16 documentary & suspense storytelling with preserved native audio), `lecture-explainer` (warm archival paper editorial breakdowns), `natural-studio-presenter` (daylight 16:9 long-form lessons), `scale-diagram-explainer` (twilight flat-vector & 3D scale dives), `self-assembly-reel` (rigid-part assembly loops), `ui-morph-reel` (deterministic tactile product-UI morphs), and `youtube-editorial` (chaptered 16:9 documentary essays).

---

## Why OpenClips?

| Capability | Raw Model APIs & Scripts | OpenClips Skills |
|---|---|---|
| **Multi-Model Pairing** | One model called in isolation with manual glue code. | Declarative task routing across image, video, presenter, voice, music, SFX, and offline motion engines. |
| **Multi-Account Isolation** | Brand colours, voices, and prompts bleed across clients. | Strict four-level isolation (`Workspace -> Account -> Board -> Run`). |
| **Upfront Cost Approval** | Paid model calls run silently with surprise bills. | Every paid step returns a free **Estimate** and exact `⚡` price before you render. |
| **Style Packs + Cast Sheets** | Every clip invents a new face, room, and caption layout. | Forkable **Style Pack**s plus reusable **Cast** sheets lock visual continuity. |
| **HyperFrames + 3D Floor-Plan Renderer** | Static screenshots and missing OS fonts break layouts. | Offline HyperFrames HTML/CSS renderer, bundled desktop fonts, plus Three.js r187 Studio and Blender 5.x Cycles 3D floor-plan engines. |
| **Verdict + FTS5 Memory Loop** | Corrections vanish when the chat ends. | Human **Verdict**s index into SQLite FTS5 **Memory** and propose **Reflection** patches to your **Board**. |
| **Viral Clone, Reusable Style Boards & Full-Video Review** | Generic tools copy blindly or check only 3 s. | Layer-1 CV + Audio DNA telemetry, counterfactual viral deconstruction, brand slot-swap cloning into reusable **Board**s, and full-video Fix Sheets (`openclips-viral-clone`, `openclips-video-review`, `account scout deconstruct\|review`). |

---

## Local Quick Start (Using or Developing the Repo)

### 1. One-Command Setup (<30s)

Prerequisites: **`uv`** (recommended) or **Python 3.12+**, `ffmpeg` and `ffprobe`, and **Node.js 22+** (`npx`, for offline HyperFrames rendering).

```bash
git clone https://github.com/openclips/skills.git
cd skills
make setup
```

`make setup` auto-detects `uv` or Python 3.12+, creates `.venv`, installs dependencies, pre-caches the pinned HyperFrames renderer (`hyperframes@0.9.75`), and runs the 1-second `make doctor` health check (no slow test run). Root [`.mcp.json`](https://github.com/openclips/skills/blob/main/.mcp.json) and [`.agents/plugins.json`](https://github.com/openclips/skills/blob/main/.agents/plugins.json) auto-wire `oc-mcp` when you open this repo in Claude Code, Cursor, Grok Build, or Antigravity with no manual skill copying required.

*(Contributors changing code or packs: run `make check` to execute `tools/validate.py` and the full offline pytest suite.)*

### 2. Configure Credentials (Optional for Paid Generation)

Copy `.env.example` to `.env` (git-ignored) and add your key from [openclips.ai/settings/api](https://openclips.ai/settings/api/?utm_source=github&utm_medium=oss&utm_campaign=skills_v05):

```env
OPENCLIPS_API_KEY=your_key_here
```

Editing `.env` (in your project folder, checkout root, or `~/.local/share/openclips/.env`) takes effect live on the next tool call with no `/mcp` reconnect needed. `OPENCLIPS_API_KEY` alone covers image, video, voiceover, music, SFX, and transcription under one OpenClips Credit wallet, and your MCP client handles **Style** learning and **Reflection** with zero extra keys.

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
├── packs/         # Platform Catalog: 17 Style Packs, Formats, Sizes, Cast Sheets, Guides (packs/README.md)
├── kit/           # Renderer Kit: static & video Layouts, 3D floor-plan kit, fonts, SFX, offline JS, YuNet model (kit/README.md)
├── examples/      # Reproducible multi-model pairing recipes and CLI walkthroughs (examples/README.md)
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

## Security & Local Privacy

- **Zero unapproved spend:** Paid provider calls never run silently. Every plan returns a free **Estimate** with the exact `⚡` price before you approve execution (or stays under an explicit per-account `auto_approve_under` ceiling).
- **Local-first storage:** Your Accounts, Boards, Cast, and SQLite FTS5 Memory stay inside `~/.local/share/openclips/workspace` on your machine, completely outside git history.
- **No administrator system permissions:** Local `ffmpeg`/`ffprobe` binaries install into your user-owned `~/.local/share/openclips/bin` folder with SHA-256 verification and no admin privileges required.
- **Scoped credentials:** `OPENCLIPS_API_KEY` stays in your OS Keychain (Claude Code `/plugin configure`) or `chmod 600` local `.env` and is never logged or echoed back. Report security issues privately via [SECURITY.md](https://github.com/openclips/skills/blob/main/SECURITY.md).

---

## Teams & Managed Brand Skills Setup

Want the open-source multi-model pipeline configured for your agency or in-house creative team? Our engineers can set up your isolated client Accounts, Brand Kits, Cast sheets, and custom Style Packs on **Team Pro** or **Team MAX** with pooled Credits and hosted browser access in OpenClips Director. [Explore OpenClips for Teams](https://openclips.ai/teams/?utm_source=github&utm_medium=readme&utm_content=managed_setup).

---

## MCP Directories & Inspection

- **skills.sh Registry:** Install tracking and skill catalog at [skills.sh/openclips/skills](https://skills.sh/openclips/skills).
- **Glama MCP Server (local `openclips/skills`):** Browse tools, inspect quality scores, or test in the browser via [Glama MCP Server](https://glama.ai/mcp/servers/openclips/skills) and [MCP Inspector](https://glama.ai/mcp/inspector).
- **Glama Remote Connector (hosted `https://mcp.openclips.ai`):** View the verified OAuth remote server listing at [Glama MCP Connector](https://glama.ai/mcp/connectors/io.github.openclips/mcp).

---

## Contributing, Security & License

- **Contributing:** See [CONTRIBUTING.md](https://github.com/openclips/skills/blob/main/CONTRIBUTING.md), [CODE_OF_CONDUCT.md](https://github.com/openclips/skills/blob/main/CODE_OF_CONDUCT.md), and [CHANGELOG.md](https://github.com/openclips/skills/blob/main/CHANGELOG.md).
- **Security:** Report vulnerabilities privately as described in [SECURITY.md](https://github.com/openclips/skills/blob/main/SECURITY.md).
- **License:** MIT License ([LICENSE](https://github.com/openclips/skills/blob/main/LICENSE)). Bundled third-party assets are attributed in [THIRD_PARTY_NOTICES.md](https://github.com/openclips/skills/blob/main/THIRD_PARTY_NOTICES.md).

<!-- mcp-name: io.github.openclips/skills -->
