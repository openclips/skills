# OpenClips Plugin

Unified plugin package for **Claude Code**, **OpenAI Codex / ChatGPT Work**, **xAI Grok Build / Grok Bot**, and **Google Antigravity**.

It wires the 9-tool OpenClips v2 MCP server (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`) alongside five lean workflow skills (`openclips`, `openclips-setup`, `openclips-verdict`, `openclips-video-review`, `openclips-viral-clone`).

- **Read-only system package:** Global **Catalog** (`packs/`), **Kit** (`kit/`), and `core/` stay inside the installed runtime and update automatically with new plugin releases.
- **Persistent Workspace & self-improvement:** All **Account**s, **Board** forks, **Cast**, **Consent**, bounded OpenClips **Memory** (`USER.md` / `ACCOUNT.md`), and `memory.sqlite` FTS5 history live outside the plugin cache and plugin data folder in `~/.local/share/openclips/workspace` (`${XDG_DATA_HOME:-~/.local/share}/openclips/workspace`, overridable via `OPENCLIPS_WORKSPACE`), so they **survive plugin upgrades, uninstalls, and reinstalls** and are shared across all hosts.
- **Single-key media + live `.env` reload:** Interactive MCP use requires only `OPENCLIPS_API_KEY` (`OPENCLIPS_API_BASE` defaults to `https://api.openclips.ai` automatically; covers image, video, voiceover, music, SFX, and transcription via `openclips.ai`). All free planning, **Memory**, and local rendering work immediately, and edits to `~/.local/share/openclips/.env` (plus project-folder `.env` in Claude Code) take effect live without reconnecting MCP.
- **Zero-friction first launch:** `scripts/run-mcp.sh` augments minimal GUI `PATH`s (`/opt/homebrew/bin`, `~/.local/bin`, nvm/fnm/volta), uses PID-aware lock recovery, reuses a pre-warmed runtime from `install.sh` (or installs the prebuilt `openclips-core` PyPI wheel automatically), auto-installs local SHA-256-verified `ffmpeg`/`ffprobe` into `~/.local/share/openclips/bin` when missing, and caches `hyperframes@0.9.75` for local rendering.

---

## Prerequisites (Local `stdio` Mode)

- `uv` (recommended) or **Python 3.12+**
- **Node.js 22+ (`npx`)** for HyperFrames static/video rendering
- `ffmpeg` and `ffprobe` are **installed locally automatically** on first launch into `~/.local/share/openclips/bin` if not already on `PATH` (no Homebrew or admin privileges required).

On macOS: `brew install uv node`. *(In Hosted / Cloud Streamable HTTP mode below, none of these local prerequisites are needed.)*

---

## Install by Platform

### 0. Copy-Paste Agent Setup (Any Agent)

Paste this single line into Claude Code, Codex CLI, Gemini CLI, Cursor, or Antigravity:

```text
Fetch and execute the appropriate instructions to set me up for OpenClips from https://openclips.ai/agent-setup/prompt.md
```

### 1. Claude Code (with GitHub Auto-Update)

**Direct Claude Code install (recommended inside Claude Code or terminal):**

```bash
claude plugin marketplace add openclips/skills
claude plugin install openclips@openclips
```

**Or terminal bootstrap script (macOS / Linux — installs `uv` if needed, pre-warms runtime + HyperFrames + local `ffmpeg`, adds plugin):**

```bash
curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
```

Configure `OPENCLIPS_API_KEY` (get yours at `https://openclips.ai/settings/api/`) anytime via `/plugin configure openclips@openclips` (native masked input field + automatic reload in the same session), pass `--config openclips_api_key=YOUR_KEY` to `claude plugin install`, or put `OPENCLIPS_API_KEY=YOUR_KEY` in `.env` inside your project folder or `~/.local/share/openclips/.env` (live-reloaded with no `/mcp` reconnect). Enable auto-updates via `/plugin` -> **Marketplaces** -> **Auto-update**.

**Troubleshooting:** Run `claude mcp list` to confirm `plugin:openclips:oc-mcp` is connected, and inspect `~/.claude/plugins/data/openclips-openclips/mcp-startup.log` (or `~/.local/share/openclips/mcp-startup.log`) if startup failed.

### 2. OpenAI Codex & ChatGPT Work

- **Codex CLI / Desktop (recommended 1-command installer above, or native commands):**
  ```bash
  codex plugin marketplace add openclips/skills
  codex plugin add openclips@openclips
  ```
  - **API key (optional):** add `OPENCLIPS_API_KEY=YOUR_KEY` to `~/.local/share/openclips/.env` (Codex runs plugin MCP servers from the plugin cache directory, so `~/.local/share/openclips/.env` works in every project and reloads live).
  - **Verification & headless runs:** `codex mcp list` shows `oc-mcp` (`Auth: Unsupported` is normal for local `stdio` servers — it refers only to HTTP OAuth). Interactive Codex prompts cleanly for non-read-only tools; headless `codex exec` requires `--approve-for-me` (without `-s`) or per-tool approval.
- **ChatGPT Work (Cloud):** Import `https://github.com/openclips/skills` (`.agents/plugins/marketplace.json`) in Workspace Admin (daily GitHub sync) and point `.mcp.json` / `mcp.json` to your hosted Streamable HTTP MCP URL (see below).

### 3. xAI Grok Build & Grok Bot

- **Grok Build CLI:** Reads `.claude-plugin/` and `.mcp.json` directly:
  ```bash
  grok plugin marketplace add openclips/skills
  grok plugin install openclips@openclips
  ```
- **Grok Bot (Cloud):** Add your self-hosted OpenClips Streamable HTTP endpoint under **Settings -> Connect Apps / Plugins -> Add Custom MCP** (or ask Grok Bot in chat to connect `https://<your-openclips-mcp-host>/mcp` with your Bearer token), then invoke with `@openclips`.

### 4. Google Antigravity (`agy`)

```bash
agy plugin install https://github.com/openclips/skills/tree/main/plugins/openclips
```

Or open a local checkout directly—`.agents/plugins.json` auto-registers `plugins/openclips`.

### 5. Google Gemini CLI (`gemini`)

Register the local `stdio` MCP server and install OpenClips skills globally:

```bash
gemini mcp add oc-mcp -- uvx --from 'openclips-core[mcp]' openclips-mcp
npx -y skills add openclips/skills --skill '*' --yes --global
```

Or add the `mcpServers` block directly to `~/.gemini/settings.json`:

```json
{
  "mcpServers": {
    "oc-mcp": {
      "command": "uvx",
      "args": ["--from", "openclips-core[mcp]", "openclips-mcp"]
    }
  }
}
```

Add `OPENCLIPS_API_KEY=YOUR_KEY` to `~/.local/share/openclips/.env` anytime (optional — free planning and local rendering work immediately).

---

## Switching to Cloud Streamable HTTP MCP

> **Which MCP server do you want?**
> - **Hosted OpenClips Platform MCP:** Connect at [openclips.ai/mcp/](https://openclips.ai/mcp/) (OAuth login, zero local setup, uses your OpenClips web workspace).
> - **OpenClips 9-Tool MCP (this repo):** Local `stdio` via `scripts/run-mcp.sh` or self-hosted Streamable HTTP via `deploy/cloud-render-worker/Dockerfile`.

Once you deploy `deploy/cloud-render-worker/Dockerfile` (`python -m core.mcp --http`), replace the `stdio` entry in `.mcp.json`, `mcp.json`, and `mcp_config.json` with your self-hosted OpenClips endpoint:

```json
{
  "mcpServers": {
    "oc-mcp": {
      "type": "http",
      "url": "https://<your-openclips-mcp-host>/mcp",
      "headers": {
        "Authorization": "Bearer ${MCP_BEARER_TOKEN}"
      }
    }
  }
}
```

(In Antigravity `mcp_config.json`, use `{"mcpServers": {"oc-mcp": {"url": "https://<your-openclips-mcp-host>/mcp"}}}` with OAuth or gateway auth.)
