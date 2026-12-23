# Connecting OpenClips

The OpenClips MCP server lives at `https://mcp.openclips.ai/mcp` and signs users in with OAuth in the browser. This plugin registers it under the name `openclips`.

## Which state are you in?

Some hosts list MCP tools by name only until they are loaded, so search your tools for a name ending in `list_my_workspaces` before deciding anything.

| What you see | What it means | Tell the user |
|---|---|---|
| No OpenClips server anywhere | The plugin is off, or only its skills were copied | The step for their host, below |
| An OpenClips server with no tools, or a notice that it needs authentication | Installed, not signed in | Claude Code: open `/mcp`, choose OpenClips, authenticate. claude.ai or Cowork: connect it in connector settings |
| OpenClips tools that used to work now fail with an authentication error | The sign-in expired | Sign in again the same way |
| Calls succeed | Ready | Nothing |

Installing the plugin registers the server but does **not** sign in, so "installed, not signed in" is normal right after install. Do not tell the user to reinstall.

## No server at all

- **Claude Code and Cowork:** check that the OpenClips plugin is installed and enabled, then sign in.
- **claude.ai chat:** open connector settings, add a custom connector named `OpenClips` with the address above, and connect it.
- **Any other host:** point the user at `https://openclips.ai/mcp`, which has the steps for each one.

## Troubleshooting

- **Signed in, but calls still fail with an authentication error:** sign out and in again through `/mcp`, or disconnect and reconnect the connector.
- **Two OpenClips servers are connected:** use the one named `openclips` or `OpenClips` unless the user says otherwise, and say which one you used.
- **Never** ask the user for a password or a key. Sign-in always happens in the browser.
