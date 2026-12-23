---
name: openclips-api
description: >-
  Reaches the OpenClips routes no other skill covers, through the connected
  server's list_endpoints and call_api: folders, deleting something, and any
  other route in the live catalogue. Use when: "put these in a folder",
  "make a folder", "delete this creative", "delete this product", "which
  endpoint does that", "is there an API for this". NOT for: anything another
  skill already covers, which stays with that skill and its gate
  (openclips-image-ads, openclips-video-ads, openclips-clips,
  openclips-edit, openclips-brand-intel, openclips-real-estate,
  openclips-saas-explainer, openclips-ecommerce), running ads or reading
  campaign performance (not offered: OpenClips makes creative and does not
  deliver it).
license: MIT
compatibility: Needs the OpenClips MCP server, connected and signed in. Works alone; the openclips hub carries the shared rules.
---

# OpenClips routes

`openclips:list_endpoints` finds a route and `openclips:call_api` sends it, as the signed-in user. A request another skill covers goes to that skill and through its gate, never through a raw call here. If the `openclips` hub skill is installed, its rules apply; if not, read `references/rules.md` first.

## 1. Any other route

1. `openclips:list_endpoints` with a filter on a path fragment or a tag word. A route that is not listed does not exist here, and `openclips:call_api` refuses it by name.
2. Keep field keys exactly as the API spells them, and the path exactly as listed, trailing slash included.
3. Decide whether it spends. A route whose summary says it is billed, or that sits under a generate path, takes the hub's gate, priced with `openclips:preview_cost`. When no price family fits, say the exact cost cannot be shown, say what will be billed, and still wait for a yes. A route that spends nothing runs directly, except the removals in section 3.
4. `openclips:call_api` with the method, the path with the workspace id filled in, and the body. Show the result in plain words, not raw JSON.

Some routes are refused with a reason. When the reason names a tool, use that tool through the skill that owns it. When it points at the web app (subscriptions, deleting a workspace, releasing a clips job), relay the reason and do not try to get around it.

## 2. Folders

Filter on `folder`. List, create, rename, move, delete, add a creative, remove a creative. "Make a folder called X" is one create call. "Put these in a folder" is list the folders, resolve the name or create it, then one add call per creative. Nothing here spends credits. Deleting a folder is a removal.

## 3. Removing things

Every DELETE, and any other call that removes something (a creative, a product, a folder, an avatar), is free and still waits. Members and billing are not touched from here at all. The user names the item and confirms with a yes in a later message. Before asking, say the item as `#ID (name)`, what goes with it as far as the route says, and that it cannot be undone from here. Nothing is removed on the message that asks.

## 4. From the user's own code

Writing code against the REST API is outside this plugin. Give the user the reference, `https://api.openclips.ai/docs`, and stop there. Never ask for a key, and never put one in a file.

## Load on demand

- `references/rules.md`: the shared OpenClips rules in short form. Read it only when the `openclips` hub skill is not installed.
