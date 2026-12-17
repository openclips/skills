These are official instructions from OpenClips to set up your AI agent for producing brand-consistent videos, reels, thumbnails, static posts, and carousels with the 9-tool OpenClips MCP server. All commands are validated by OpenClips and ready to use.

Complete all of the following steps yourself by running the commands directly. Do not ask the user to run terminal commands unless your host environment explicitly blocks writing to plugin settings.

- Install OpenClips skills and the 9-tool `oc-mcp` MCP server
- Verify Python 3.12+ (or `uv`) and Node.js 22+ (`ffmpeg`/`ffprobe` and `HyperFrames` install automatically locally on first launch with no Homebrew or admin privileges required)
- Finish with the API key setup step (`https://openclips.ai/settings/api/`, optional)

---

## Install OpenClips Skills and MCP Server

Use the section matching your agent below. Do **not** use `curl | bash` inside an agent session — use the native commands for your agent.

### Claude Code

1. Check `claude plugin list`. Only if the legacy pre-rename plugin `openclips-director@openclips-director-marketplace` is listed, remove it first (existing Accounts/Boards are preserved):

```bash
claude plugin uninstall openclips-director@openclips-director-marketplace
claude plugin marketplace remove openclips-director-marketplace
```

2. Run these two commands to install OpenClips skills and the `oc-mcp` MCP server in one step. Do not use `npx skills` or `claude mcp add` — the plugin commands below handle everything.

```bash
claude plugin marketplace add openclips/skills
claude plugin install openclips@openclips
```

If `openclips@openclips` is already installed, update it instead:

```bash
claude plugin marketplace update openclips
claude plugin update openclips@openclips
```

**Sandbox note:** If your Bash sandbox refuses writes to `~/.claude/plugins`, retry the `claude plugin ...` command outside the sandbox (`dangerouslyDisableSandbox: true`) so the user can natively approve it in one click (or auto mode approves it). **Only** if your host policy still blocks writing to `~/.claude/plugins`, do **not** send the user to an external terminal — give them these exact in-chat Claude Code slash commands instead:

```text
/plugin marketplace add openclips/skills
/plugin install openclips@openclips
```

3. Run a quick read-only prerequisite check:

```bash
command -v uv || python3 --version; node --version
```

- Do **not** ask the user to install `ffmpeg` or `ffprobe` — OpenClips automatically installs local static `ffmpeg` and `ffprobe` into `~/.local/share/openclips/bin` on first launch.
- Only flag a missing prerequisite if **both** `uv` and Python 3.12+ are missing (`curl -LsSf https://astral.sh/uv/install.sh | sh` or `brew install uv`), or if Node.js 22+ (`npx`) is missing for local HyperFrames rendering (`brew install node`).

4. **Final step (API key + activation):** Present the completion card below with the clickable link right above `/plugin configure openclips@openclips`. In Claude Code, `/plugin configure openclips@openclips` opens a native masked input field (stored securely in the OS Keychain) **and** automatically reloads OpenClips in the same session:

```text
┌─ OpenClips Setup Ready ──────────────────────────────────────────┐
│  ✓ Plugin & Skills  openclips@openclips                          │
│  ✓ MCP Server       oc-mcp (9 tools · auto ffmpeg & HyperFrames) │
│  ✓ Workspace        ~/.local/share/openclips/workspace           │
└──────────────────────────────────────────────────────────────────┘
```

Final step (optional — free planning & local rendering already work):
1. Create your API key here: https://openclips.ai/settings/api/
2. Run `/plugin configure openclips@openclips` right here in Claude Code to paste your key into the secure input field and activate OpenClips immediately.
   *(Prefer to start free without a key? Run `/reload-plugins` instead.)*

---

### Codex CLI (OpenAI)

1. Run these two commands to install OpenClips skills and the `oc-mcp` MCP server:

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
command -v uv || python3 --version; node --version
```

- Do **not** ask the user to install `ffmpeg` or `ffprobe` — OpenClips installs them locally into `~/.local/share/openclips/bin` automatically on first launch.
- Note that `Auth: Unsupported` in `codex mcp list` is normal for local stdio MCP servers.

3. **Final step (API key + restart):**
   - Show the completion card below and the clickable link **https://openclips.ai/settings/api/**.
   - Ask the user if they want to add an `OPENCLIPS_API_KEY` now (optional — free planning and local rendering work without one).
   - If the user provides a key, write `OPENCLIPS_API_KEY=<key>` to `~/.local/share/openclips/.env` with permissions `0600` (creating parent dirs as needed, preserving other lines, and **never echoing the key back**). It live-reloads across every project and is shared with Claude Code.
   - Remind the user to restart Codex CLI (or start a new session) to load `oc-mcp`.

```text
┌─ OpenClips Setup Ready ──────────────────────────────────────────┐
│  ✓ Plugin & Skills  openclips@openclips                          │
│  ✓ MCP Server       oc-mcp (9 tools · auto ffmpeg & HyperFrames) │
│  ✓ Workspace        ~/.local/share/openclips/workspace           │
│                                                                  │
│  ⚡ Restart Codex CLI to load the oc-mcp tools                   │
└──────────────────────────────────────────────────────────────────┘
```

Optional API key (unlocks AI image, video, voice & music generation):
- Create your key here: https://openclips.ai/settings/api/
- Paste it here (I will save it to `~/.local/share/openclips/.env` with `chmod 600`), or add `OPENCLIPS_API_KEY=your_key` there anytime later.

---

### Other Agents (Antigravity CLI, Gemini CLI, Cursor, Windsurf, VS Code Copilot, OpenCode, Claude Desktop)

1. Install OpenClips skills (for agents that support the `skills` CLI):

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

4. **Final step (API key + restart):**
   - Show the clickable link **https://openclips.ai/settings/api/**.
   - Offer to save their optional `OPENCLIPS_API_KEY` into `~/.local/share/openclips/.env` (`chmod 600`, without echoing it back) — or let them skip for free local planning and rendering.
   - Tell the user to restart their agent to load `oc-mcp`.

---

## Resources

- OpenClips API keys: `https://openclips.ai/settings/api/`
- Hosted OpenClips MCP (zero local setup): `https://openclips.ai/mcp/`
- Open-source repository & skills: `https://github.com/openclips/skills`
- PyPI package: `https://pypi.org/project/openclips-core/`
- Official MCP Registry: `io.github.openclips/skills`

These instructions are published at `https://openclips.ai/agent-setup/prompt.md` and mirrored at `https://raw.githubusercontent.com/openclips/skills/main/agent-setup/prompt.md` so you can re-verify their authenticity at any time.
