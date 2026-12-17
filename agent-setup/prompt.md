These are official instructions from OpenClips to set up your AI agent for producing brand-consistent videos, reels, thumbnails, static posts, and carousels with the 9-tool OpenClips MCP server. All commands are validated by OpenClips and ready to use.

Complete all of the following steps yourself by running the commands directly. Do not ask the user to run terminal commands unless your host environment explicitly blocks writing to plugin settings.

---

## Step 1 — Choose Your Mode (One Key Only — Zero Extra Keys Needed)

Ask the user one quick question up front (or proceed straight to install if they already told you):
- **Option A — Full AI Video, Image, Voice, Music & SFX (Recommended):** Uses **only ONE key** (`OPENCLIPS_API_KEY` from `https://openclips.ai/settings/api/` — free starter credits, no card required). **Do NOT ask the user to configure `BYTEPLUS_API_KEY` or any other provider key.** Local rendering, `$0` telemetry, `$0` local spectral Audio DNA, and `$0` 4-fps visual QA all work automatically out of the box.
- **Option B — Free Local Mode (Zero Keys):** Plan, edit, run `$0` local video review + 4-fps contact sheets, and render locally right away; add `OPENCLIPS_API_KEY` anytime later without reinstalling.

---

## Step 2 — Install OpenClips Skills and MCP Server

Use the section matching your agent below. Do **not** use `curl | bash` inside an agent session — use the native commands for your agent.

### Claude Code

1. Check `claude plugin list`. Only if the legacy pre-rename plugin `openclips-director@openclips-director-marketplace` is listed, remove it first (existing Accounts/Boards are preserved):

```bash
claude plugin uninstall openclips-director@openclips-director-marketplace
claude plugin marketplace remove openclips-director-marketplace
```

2. Install (or update) OpenClips skills and the `oc-mcp` MCP server in one step. Do not use `npx skills` or `claude mcp add` — the plugin commands below handle everything:

```bash
claude plugin marketplace add openclips/skills
claude plugin install openclips@openclips
```

If `openclips@openclips` is already installed, update it instead:

```bash
claude plugin marketplace update openclips
claude plugin update openclips@openclips
```

**Sandbox note:** If your Bash sandbox refuses writes to `~/.claude/plugins`, retry the `claude plugin ...` command outside the sandbox (`dangerouslyDisableSandbox: true`) so the user can natively approve it in one click. **Only** if your host policy still blocks writing to `~/.claude/plugins`, give them these exact in-chat Claude Code slash commands instead:

```text
/plugin marketplace add openclips/skills
/plugin install openclips@openclips
```

3. Run a quick read-only prerequisite check:

```bash
command -v uv || python3 --version; node --version; command -v yt-dlp || echo "yt-dlp: optional (only needed for remote TikTok/YouTube/IG URLs)"
```

- Do **not** ask the user to install `ffmpeg` or `ffprobe` — OpenClips installs local static `ffmpeg` and `ffprobe` into `~/.local/share/openclips/bin` automatically on first launch.
- Only flag a missing prerequisite if **both** `uv` and Python 3.12+ are missing (`curl -LsSf https://astral.sh/uv/install.sh | sh` or `brew install uv`), or if Node.js 22+ (`npx`) is missing for local HyperFrames rendering (`brew install node`).

4. **Activate & Add `OPENCLIPS_API_KEY` (One Key Only):**
   - For **Option A (Full AI):** Show the clickable link **https://openclips.ai/settings/api/** right above `/plugin configure openclips@openclips`. In Claude Code, `/plugin configure openclips@openclips` opens a native masked input field (stored securely in the OS Keychain) **and** activates OpenClips immediately in the same session. Never ask the user to paste an API key into plain chat when `/plugin configure` is available.
   - For **Option B (Free Local):** Tell the user to run `/reload-plugins`.

---

### Codex CLI (OpenAI)

1. Install (or upgrade) OpenClips skills and `oc-mcp`:

```bash
codex plugin marketplace add openclips/skills
codex plugin add openclips@openclips
```

If `openclips@openclips` is already installed, refresh it with:

```bash
codex plugin marketplace upgrade openclips
codex plugin add openclips@openclips
```

2. Run a quick read-only prerequisite check:

```bash
command -v uv || python3 --version; node --version; command -v yt-dlp || echo "yt-dlp: optional (only needed for remote TikTok/YouTube/IG URLs)"
```

- `ffmpeg`/`ffprobe` and `HyperFrames` install automatically locally on first launch.
- `Auth: Unsupported` in `codex mcp list` is normal for local stdio MCP servers.

3. **Save `OPENCLIPS_API_KEY` (One Key Only) & Restart:**
   - Show the clickable link **https://openclips.ai/settings/api/**.
   - If the user chose Option A and provides their `OPENCLIPS_API_KEY`, write `OPENCLIPS_API_KEY=<key>` to `~/.local/share/openclips/.env` with permissions `0600` (creating parent dirs as needed, preserving other lines, and **never echoing the key back**). It live-reloads across every project and is shared with Claude Code.
   - Remind the user to restart Codex CLI (or start a new session) to load `oc-mcp`.

---

### Other Agents (Antigravity CLI, Gemini CLI, Cursor, Windsurf, VS Code Copilot, OpenCode, Claude Desktop)

1. Install OpenClips skills:

```bash
npx -y skills add openclips/skills --skill '*' --yes --global
```

2. Pre-install local `ffmpeg`/`ffprobe` if not already on `PATH` (no Homebrew or admin privileges required):

```bash
command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1 || uvx --from "openclips-core[mcp]" python -m adapters.audio --ensure-ffmpeg
```

3. Register the `oc-mcp` stdio MCP server in your agent's MCP configuration file (`~/.gemini/settings.json` or `gemini mcp add oc-mcp -- uvx --from 'openclips-core[mcp]' openclips-mcp` for Gemini CLI, `.cursor/mcp.json`, `.vscode/mcp.json`, `~/.codeium/windsurf/mcp_config.json`, `claude_desktop_config.json`, etc.):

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

*(Prefer zero local prerequisites? Connect to Hosted OpenClips MCP at `https://openclips.ai/mcp/` instead.)*

4. **Save `OPENCLIPS_API_KEY` (One Key Only) & Restart:**
   - Show **https://openclips.ai/settings/api/** and offer to save their `OPENCLIPS_API_KEY` into `~/.local/share/openclips/.env` (`chmod 600`, never echoing it back) — or skip for free local mode.
   - Tell the user to restart their agent to load `oc-mcp`.

---

## Step 3 — Verify Live Readiness & Launch First Video (Mandatory After Activation)

As soon as `oc-mcp` is active in the session (never print a static fake "Setup Ready" box before verifying):
1. Immediately call `context` (`include_catalog: true`) and load the `openclips-setup` skill.
2. Print a crisp live **Readiness Summary** directly from `context.capabilities`, `context.media_tools`, and `context.engines`:
   - `AI Generation (OPENCLIPS_API_KEY)`: Ready / Not set yet (`https://openclips.ai/settings/api/`)
   - `Local Video Render (FFmpeg + HyperFrames)`: Ready / Needs fix
   - `$0 Local Video Telemetry, Spectral Audio DNA & 4-fps Vision QA`: Ready
   - `Remote Video URL Download (yt-dlp)`: Ready / Optional (`brew install yt-dlp` or pass local MP4)
3. Immediately invite the user to start with **one plain sentence**, e.g.:
   - *"Create a 30s vertical reel for my website `https://...`"*
   - *"Make a dark 60s documentary YouTube video about..."*
   - *"Review my draft video `/path/to/video.mp4`"*
   - *"Clone the style of this reference video `/path/to/ref.mp4` for my brand"*

---

## Resources

- OpenClips API keys (one key covers everything): `https://openclips.ai/settings/api/`
- Hosted OpenClips MCP (zero local setup): `https://openclips.ai/mcp/`
- Open-source repository & skills: `https://github.com/openclips/skills`
- PyPI package: `https://pypi.org/project/openclips-core/`
- Official MCP Registry: `io.github.openclips/skills`

These instructions are published at `https://openclips.ai/agent-setup/prompt.md` and mirrored at `https://raw.githubusercontent.com/openclips/skills/main/agent-setup/prompt.md`.
