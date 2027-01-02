Install the OpenClips plugin and its nine-tool MCP server for the current client. Keep existing Workspaces, credentials and plugin settings intact. Use the client's normal permission controls and sandbox: when a step needs an approval or a command is blocked, show the command and let the user decide.

## Step 1 — Start locally

Start in free local mode unless the user has already asked for media generation. Planning, Accounts, Boards and Memory work without credentials. Local rendering and review also require the tools checked below.

For generation, offer one `OPENCLIPS_API_KEY` from [OpenClips settings](https://openclips.ai/settings/api). **Never request `BYTEPLUS_API_KEY` or any other provider key.** Keep secrets out of chat, shell arguments and logs. Use native masked input or an authorized secret manager.

An API key spends top-up credits only. Plan and bonus credits are spendable through the hosted OAuth connector at `https://mcp.openclips.ai`, and the `⚡30` from signup are bonus credits.

---

## Step 2 — Install OpenClips Skills and MCP Server

Use the section matching your agent below. Do **not** use `curl | bash` inside an agent session — use the native commands for your agent.

### Claude Code

1. Check `claude plugin list`. Only if the legacy pre-rename plugin `openclips-director@openclips-director-marketplace` is listed, remove it first (existing Accounts/Boards are preserved):

```bash
claude plugin uninstall openclips-director@openclips-director-marketplace
claude plugin marketplace remove openclips-director-marketplace
```

2. Install (or update) OpenClips skills and the `oc-mcp` MCP server in one step. In Claude Code the plugin commands below install both, so `npx skills` and `claude mcp add` are not needed here:

```bash
claude plugin marketplace add openclips/skills
claude plugin install openclips@openclips
```

If `openclips@openclips` is already installed, update it instead:

```bash
claude plugin marketplace update openclips
claude plugin update openclips@openclips
```

If your host blocks plugin installation, offer Claude Code's native commands.

```text
/plugin marketplace add openclips/skills
/plugin install openclips@openclips
```

3. Run `/reload-plugins` in Claude Code and check `claude mcp list` for a connected `plugin:openclips:oc-mcp`. For paid generation, open [OpenClips settings](https://openclips.ai/settings/api) and enter the key through the masked `/plugin configure openclips@openclips` field.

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

2. Check `codex mcp list --json` for an enabled `oc-mcp`. The local stdio transport can show `Auth: Unsupported`. Start a fresh session to activate the plugin. If a tool write needs approval, approve the specific operation interactively.

3. Codex may start the server in its plugin cache and filter shell variables. If the user chose a custom `XDG_DATA_HOME` or `OPENCLIPS_WORKSPACE`, run `bash install.sh --client codex` from an OpenClips checkout with those variables set. Confirm the actual Workspace in Step 3.

---

### Google Antigravity

```bash
agy plugin install https://github.com/openclips/skills/tree/main/plugins/openclips
agy plugin list --json
```

Confirm `openclips` lists its skills, `openclips` and `upscale-image` among them, and one `oc-mcp` server. Restart the client.

---

### Other Agents (Gemini CLI, Cursor, Windsurf, VS Code Copilot, OpenCode, Claude Desktop)

1. Install OpenClips skills:

```bash
npx -y skills add openclips/skills --skill '*' --yes --global
```

2. If local rendering or review is requested, check for working media tools and install them when missing.

```bash
ffmpeg -version >/dev/null 2>&1 && ffprobe -version >/dev/null 2>&1 || uvx --from "openclips-core[mcp]" python -m adapters.audio --ensure-ffmpeg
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

*(Prefer zero local prerequisites? Add the hosted OAuth connector at `https://mcp.openclips.ai` instead. It lists its own tools and spends plan, bonus and top-up credits.)*

4. Restart the agent to load `oc-mcp`.

---

### Agents with a shell and no MCP (Pi, CI, scheduled jobs)

The same nine tools run from the command line. Install the package, then call a tool with its argument object:

```bash
uvx --from openclips-core openclips context --json '{"include_catalog": true}'
```

With the package installed (`uv tool install openclips-core` or `pip install openclips-core`), the command is `openclips <tool> --json '{...}'`. It prints the same six-key answer as the MCP tool and exits with 0 when `ok` is true, and with 1 when the checks of `render` failed (`status: fail`). Use `--json @args.json` for a large plan. The Workspace is `--workspace <folder>`, else `OPENCLIPS_WORKSPACE`, else `~/.local/share/openclips/workspace`.

---

## Step 3 — Verify in the active client

When the installer supports `--demo`, it can report local sign-in for the clients it registers. Keep raw status output private. If signed out, the user can run `claude auth login` or `codex login` in their own terminal. An unknown status is inconclusive. Neither sign-in nor a media key is needed for the local demo. Verify the plugin in a fresh session in each client.

1. Once connected, call `context` with `include_catalog: true` and follow the `openclips-setup` skill. If the server cannot start, check for `uv` or Python 3.12+ in the server's PATH. Standalone `uvx` configurations require `uvx` on that PATH.
2. Show `workspace_path` and existing Accounts. When switching clients, compare paths before creating anything. The default is `~/.local/share/openclips/workspace`. If the user chooses shared key storage, save only the requested `OPENCLIPS_API_KEY` in `${XDG_DATA_HOME:-$HOME/.local/share}/openclips/.env` with mode `0600`, preserving other settings. Check `env_paths` and call `context` again after an edit.
3. Report only the observed results. Use `capabilities.ai_generation.ready` to say whether the key is configured. This check does not authenticate or verify credits. Read `capabilities.local_render.ready` and `local_telemetry_and_vision_qa.ready` separately. If `media_tools.installing` is true, retry after setup. Surface any `fix`, including Node.js 22+ for HyperFrames. The first successful build confirms rendering. Missing `yt-dlp` affects remote URLs only.
4. Distinguish plugin registration from sign-in and a working session. If local rendering is ready and the runtime supports a plan with `items: []`, offer a first $0.00 video. Ask the client to show a vague hook, rewrite it with the result first and render a nine-second vertical MP4 using only Kit graphics. Verify the file before reporting success. Show the Estimate and file disclosure before any paid action.

---

## Resources

- OpenClips API keys: `https://openclips.ai/settings/api`
- Hosted OpenClips MCP (OAuth, zero local setup): `https://mcp.openclips.ai`
- Command line: `openclips <tool> --json '{...}'` from the `openclips-core` package
- Open-source repository & skills: `https://github.com/openclips/skills`
- PyPI package: `https://pypi.org/project/openclips-core/`
- Official MCP Registry: `io.github.openclips/skills`

These instructions are published at `https://openclips.ai/agent-setup/prompt.md` and mirrored at `https://raw.githubusercontent.com/openclips/skills/main/agent-setup/prompt.md`.
