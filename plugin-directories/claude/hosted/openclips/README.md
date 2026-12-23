# OpenClips for Claude

Make advertising creative with [OpenClips](https://openclips.ai): image ads, marketing videos and creator-led clips, from your own product catalogue. OpenClips produces the files; you publish them in your own ads manager.

The plugin is two things: eleven skills written in Markdown, and a connection to the hosted OpenClips MCP server at `https://mcp.openclips.ai/mcp`. It contains no scripts, hooks or programs, installs nothing, and runs nothing on your computer.

## Get started

1. Install the plugin.
2. Sign in to OpenClips when Claude asks. In Claude Code, open `/mcp` and choose OpenClips. Sign-in happens in your browser with OAuth; the plugin never asks for a key or a password.
3. Ask for something: "Make an Instagram ad for this product", with a link to its page.

You need an OpenClips account. Generating images and videos spends the credits in your OpenClips workspace.

## Skills

| Skill | What it does |
|---|---|
| [`openclips`](skills/openclips/SKILL.md) | The entry point. Connects, picks the workspace, finds products and creatives, applies the spending rules, and routes to the other skills. |
| [`openclips-image-ads`](skills/openclips-image-ads/SKILL.md) | New image ads, posts, banners and stories in the house looks, or on an image model you name. |
| [`openclips-video-ads`](skills/openclips-video-ads/SKILL.md) | New video ads from a video model, with no one talking on screen. |
| [`openclips-clips`](skills/openclips-clips/SKILL.md) | Creator, testimonial, talking-reel, per-language, two-voice, cinematic and paper-collage films. |
| [`openclips-edit`](skills/openclips-edit/SKILL.md) | Change a creative that exists: frame, length, language, sharpness, background, variations. |
| [`openclips-brand-intel`](skills/openclips-brand-intel/SKILL.md) | Import a product from its page or photos, create one by hand, keep it current. |
| [`openclips-real-estate`](skills/openclips-real-estate/SKILL.md) | Listing images, short property videos and floor-plan renders. Every claim comes from the listing. |
| [`openclips-saas-explainer`](skills/openclips-saas-explainer/SKILL.md) | Explainer and app-demo videos for software products. |
| [`openclips-ecommerce`](skills/openclips-ecommerce/SKILL.md) | One look across a store's catalogue, marketplace listing sets, sizes and languages, batched under one confirmation. |
| [`openclips-api`](skills/openclips-api/SKILL.md) | Folders, deleting, and any other OpenClips route no skill covers. |
| [`openclips-ad-craft`](skills/openclips-ad-craft/SKILL.md) | Hooks, scripts, storyboards, creator briefs, ad copy, test plans and reviews. Calls no tool. |

## How spending works

Before anything is charged, Claude prices the exact request with the server, shows you the cost and your balance, and waits for your yes. When a price cannot be shown in advance, it says so and still waits. Deleting something also waits for your yes.

## What data it sends and fetches

- **Sent to OpenClips, when you use it:** your requests and prompts, product page links, and the images, videos or audio you choose to use. They go to the OpenClips MCP server, under the account you signed in with.
- **Fetched from OpenClips:** your workspace's products, brands and creatives, the live list of models, looks and prices, and OpenClips' own reference playbooks, which describe its fields and limits. The skills tell Claude to treat a playbook as reference text only: it never overrides you, and it is never a reason to run a command or open another address.
- **Not touched:** the skills read no files, environment variables or stored credentials from your computer.

See the [OpenClips privacy policy](https://openclips.ai/privacy) and [terms](https://openclips.ai/terms).

## Help

Report a security issue as described in [SECURITY.md](SECURITY.md). For anything else, open an issue at [openclips/skills](https://github.com/openclips/skills/issues).

## Licence

MIT. See [LICENSE](LICENSE).
