<h1 align="center">OpenClips Skills</h1>

<p align="center">
  <strong>Show your agent an ad you like and one photo of what you sell. You get an ad of your own.</strong>
</p>

<p align="center">
  <a href="https://openclips.ai/tools/remake-an-ad?utm_source=github&utm_medium=readme&utm_content=hero_remake">
    <img src="https://media.openclips.ai/skills/readme/remake-v1.webp" width="880" alt="Left, an ad for a bicycle light. In the middle, a phone photo of a pair of slippers. Right, a new ad for the slippers with the same cuts and pace." />
  </a>
</p>

<p align="center">
  The new ad keeps the cuts and the pace, and every shot, word and note in it is new. It cost $3.43 (274 credits).<br />
  You see the price first, and nothing is paid before you say yes. Both brands are invented.
</p>

```bash
curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
```

> Remake this ad for my product: `ad.mp4`. Here is a photo of it: `product.jpg`.

OpenClips Skills is an MIT plugin for Claude Code, Codex, Cursor and other agents. It plans the film, makes the shots, the voice and the music, cuts it together, and checks the finished file before you see it. Cutting, captions, new formats and cut-outs run on your own computer for nothing.

<p align="center">
  <a href="https://youtu.be/VzfAmMbPkEY"><strong>Watch 90s Real-Time Demo (Claude Code → Finished Ad)</strong></a> ·
  <a href="https://openclips.ai/chat?utm_source=github&utm_medium=readme&utm_content=try_browser"><strong>Try in Browser (OpenClips Director)</strong></a> ·
  <a href="https://openclips.ai/skills?utm_source=github&utm_medium=readme&utm_content=skills_hub">Explore Skills Hub</a> ·
  <a href="https://openclips.ai/mcp?utm_source=github&utm_medium=readme&utm_content=hosted_mcp">Hosted MCP (<code>mcp.openclips.ai</code>)</a> ·
  <a href="#multi-model-recipe-showcase">Recipes</a> ·
  <a href="https://github.com/openclips/skills/blob/main/README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="https://skills.sh/openclips/skills"><img src="https://img.shields.io/endpoint?style=flat&url=https%3A%2F%2Fskills.sh%2Fapi%2Fbadge%2Fopenclips%2Fskills" alt="skills.sh installs" /></a>
  <a href="https://github.com/openclips/skills/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" /></a>
  <a href="https://github.com/openclips/skills/actions/workflows/ci.yml"><img src="https://github.com/openclips/skills/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/openclips/skills/releases"><img src="https://img.shields.io/badge/release-v0.25.2-111827.svg" alt="Release" /></a>
  <a href="https://github.com/openclips/skills/blob/main/packs/README.md"><img src="https://img.shields.io/badge/style%20packs-25-0f766e.svg" alt="Style Packs" /></a>
  <a href="#the-9-tools"><img src="https://img.shields.io/badge/MCP%20tools-9-2f62f5.svg" alt="MCP Tools" /></a>
  <a href="https://glama.ai/mcp/servers/openclips/skills"><img src="https://glama.ai/mcp/servers/openclips/skills/badges/score.svg" alt="Glama MCP Server" /></a>
</p>

---

## Take a finished film and make it yours

<p align="center">
  <img src="https://media.openclips.ai/skills/readme/six-films-v1.webp" width="880" alt="Six of the films side by side: a cup, a bicycle light, a pair of slippers, a bicycle repair shop, a bakery, and two openings of one ad." />
</p>

> Take one of your finished films and make it about my product. Here is a photo: `boots.jpg`.

Eleven finished films come with the plugin, with their scenes, clips and sound, and you may use all of it in your own ads. Your agent asks for your words, your price and your pictures, puts them in, and refuses to finish while anything of our example is still there.

| Film | Take it when |
|---|---|
| One photo, three facts | you have one good photo and no film |
| Five things to check | the product does several small things right |
| An ad from one phone photo | you want to show how a plain photo became an ad |
| Explained above, said below | somebody can say in seven seconds how it works |
| Told as a story | your place has a story of a day |
| Which one would you stop for? | you want people to choose between two versions |
| One by one, or once | your software ends work that people do again and again by hand (wide, 16:9) |
| Until it stops dripping | you come to people's homes and end something that keeps them awake |
| Si quieres, las comes | you cook, and your menu of the day is in Spanish |
| One key has no name | your team looks for somebody |
| Behind the shutter | something of yours opens on a date |

The last five are drawn by code, so they need no clip and cost nothing, and only the shutter wants a photo of your place. For the first six one photo is enough. The first film is then free too. In the others your own clips are free, and OpenClips can make the missing shots from your photo. You see the price of each shot and the sum before anything is paid.

### Watch it before it is rendered

<p align="center">
  <img src="https://media.openclips.ai/skills/readme/preview-v1.png" width="880" alt="The film in a browser before it is rendered. Beside it are fields for the photo, the opening line and the facts." />
</p>

Say "show me the film first". It opens in your browser with its sound, on your own computer and for nothing. Change the words, the photo or the colour yourself, or stop where something is wrong and write a note. Your agent reads the notes. When the film is right, press **Make my film**, and the file that you save is the film you saw. The button is there when nothing in the film has to be paid, and otherwise your agent shows you the price first.

### Your brand, once

Say "take the brand from my website", and your agent opens the page, shows you the logo, the colours and the type that it found, and asks for one yes. Every film after that wears them, so you are not asked again. When a website lets no program read it, your agent asks you for the logo and the colour.

### Take it along

Say "give me the film with its source". You get one folder with the film and the page that it was drawn from, with its scenes, fonts, pictures and sound. It works without OpenClips: a README in it says how to open the page in a browser and how to draw the film again with the open engine. What you may not pass on, such as a photo under a licence, stays on your computer, and your agent tells you.

---

## Quick start

Start without a key. You can plan, create an **Account**, fork a **Board** and keep **Memory** locally. The plugin includes the core production skills (`openclips`, `openclips-setup`, `openclips-viral-clone`, `openclips-video-review`, `openclips-verdict`), outcome-focused workflow skills (`openclips-product-ad`, `openclips-ugc-video`, `openclips-3d-to-video`, `openclips-tiktok-shop`, `openclips-youtube-shorts`, `openclips-compare-models`), the nine-tool `oc-mcp` server, and skills for one job each: `upscale-image`, `add-captions-to-video`, `change-anything-in-a-video`, `extend-video`, `resize-video-for-every-format`, `translate-image-ad`, `video-ad-from-product-link`, `ad-variants`, `remake-an-ad`, `talking-head-from-photo`, `remove-background`, `upscale-video`, `edit-video-file` and `review-an-ad`. Their commands come with the Python package, such as `uvx --from openclips-core openclips upscale-image --input photo.jpg`.

### Free on your own computer

These commands work on a file that you have. They need no key, no account and no credits, no file leaves your computer, and the result carries no mark of ours. The [installer](#install-the-plugin) puts the command at `~/.local/bin/openclips` and ends with a line that you can paste. When that folder is on your `PATH`, `openclips` alone is enough.

| Job | Command |
|---|---|
| Cut parts out of a video, on the exact frame | `~/.local/bin/openclips edit-video-file --input clip.mp4 --do trim --parts "0:05-0:12, 0:30-end"` |
| Make a video fit in a size | `~/.local/bin/openclips edit-video-file --input clip.mp4 --do compress --size "10 MB"` |
| Join clips of different sizes and rates | `~/.local/bin/openclips edit-video-file --input first.mp4 --do join --with "second.mov, third.mp4"` |
| Get the sound of a video, or take it away | `~/.local/bin/openclips edit-video-file --input clip.mp4 --do extract-audio` or `--do remove-audio` |
| Make a GIF | `~/.local/bin/openclips edit-video-file --input clip.mp4 --do gif --parts "0:05-0:09"` |
| Give a video every format | `~/.local/bin/openclips resize-video-for-every-format --input clip.mp4 --formats "9:16, 1:1, 4:5"` |
| Add captions to a video | `~/.local/bin/openclips add-captions-to-video --input clip.mp4 --names "Your Brand"` |
| Remove the background of a photo | `~/.local/bin/openclips remove-background --input photo.jpg` |

The first captions fetch an open speech model once, about 520 MB, and the first cut-out an open model of about 140 MB. After that both work without a network. Each has a paid way too, `--where service`, which shows its price and waits for your yes: the paid transcript hears names, prices and less common languages better, and the paid cut-out keeps the one thing that you name. A computer that cannot run the free model shows that price as well, and pays nothing by itself.

### Install the plugin

On macOS or Linux, the installer sets up the Python runtime and registers the plugin with the Claude Code and Codex CLIs it finds. Run it once in a terminal.

```bash
curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
```

To add just the agent skills directly from [skills.sh](https://skills.sh/openclips/skills) into any compatible coding agent (alongside the local `openclips-core` runtime or the zero-setup [Hosted OpenClips MCP](https://openclips.ai/mcp) at `https://mcp.openclips.ai`):

```bash
npx skills add openclips/skills
```

To choose one client in `install.sh`, append `-s -- --client claude` or `-s -- --client codex` after `bash`. Use `--client none` to prepare just the runtime. For local rendering, install Node.js 22+ with `npx`. The installer tries to fetch missing FFmpeg tools, HyperFrames and the browser that draws films (about 100 MB, once). Without a network it says what is still missing and goes on. A normal install renders nothing. Registration and client sign-in are separate checks.

<details>
<summary>Try a free nine-second MP4 with a matching local build</summary>

Run this beside the installer and one matching wheel. No checkout, client login or media key is required.

```bash
bash install.sh --client none --spec ./openclips_core-*.whl --demo
```

This example turns a vague video hook into a concrete before-and-after. The installer checks for zero paid items and uploads, renders in a temporary Workspace and prints the verified MP4 path, with one command that makes a GIF of it. It leaves your Accounts, Boards and Runs untouched.

</details>

<details>
<summary>Native plugin commands and other installation options</summary>

With `uv` or Python 3.12+ available, use the commands for your client. The runtime installs on first launch.

```bash
# Claude Code
claude plugin marketplace add openclips/skills
claude plugin install openclips@openclips

# Codex CLI
codex plugin marketplace add openclips/skills
codex plugin add openclips@openclips
```

To have an agent set up your client, share the [setup guide](https://github.com/openclips/skills/blob/main/agent-setup/prompt.md) or ask it to follow `https://openclips.ai/agent-setup/prompt.md`.

If your agent already has an MCP connection, install the workflow skills separately with `npx skills add openclips/skills` or `gh skill install openclips/skills`. Skills alone leave the MCP connection to your client.

</details>

### Check the first session

Run `/reload-plugins` in Claude Code or start a fresh Codex session. Try this prompt.

> Use OpenClips to call context. Show my Workspace path and which tools are ready. Create an Account named Acme Studio and fork the saas-product-demo Style Pack into a Board. Keep this local and free.

Check `claude mcp list` or `codex mcp list --json` if the tools are missing. Codex can show `Auth: Unsupported` for local stdio servers. Approve the specific Account and Board writes if prompted.

**If Codex can read context but cancels setup**, start an interactive session with `codex` and review the local writes there. [Non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode) cannot show a human approval prompt. For an unattended test where your policy permits [automatic review](https://learn.chatgpt.com/docs/config-file/config-reference#approvals_reviewer), use `codex exec -c 'approvals_reviewer="auto_review"' "Use OpenClips to make a free local Kit Reel. No uploads or paid generation."`. The reviewer flag applies to this invocation. OpenClips still checks the Estimate and spending limits separately.

**Switching clients?** Both should report the same `workspace_path`. The default is `~/.local/share/openclips/workspace`. For custom paths, [set up the shared Workspace](https://github.com/openclips/skills/blob/main/plugins/openclips/README.md#shared-workspace-and-credentials) before creating a second Account.

**Ready to generate media?** Get an [OpenClips API key](https://openclips.ai/settings/api?utm_source=github&utm_medium=oss&utm_campaign=skills_v05). Use the masked `/plugin configure openclips@openclips` in Claude Code or store `OPENCLIPS_API_KEY` in the shared `~/.local/share/openclips/.env` with permissions `0600`. The file reloads on the next call. A configured key indicates presence only. Review the **Estimate** and files leaving the Workspace before approving paid generation.

**Upgrading from a BYOK-only setup?** Select a direct model explicitly on the relevant item or in the plan’s `models` map. A saved provider key alone no longer changes the media defaults. See [the migration notes](CHANGELOG.md#breaking-change-for-byok-users).

**Want to see a finished video before connecting a key?** The [local coffee grinder example](examples/README.md#make-a-first-film-for-0) draws five ad openings in code, generates its own bell and motor sounds, and checks the finished MP4. It uses a separate Workspace and spends $0.00.

### Other clients

- **Hosted OAuth MCP (`https://mcp.openclips.ai`, zero local setup):** Connect Claude, Claude Desktop, ChatGPT, or Cursor over OAuth at [openclips.ai/mcp](https://openclips.ai/mcp?utm_source=github&utm_medium=oss&utm_campaign=skills_v05). Free to try with `⚡30` on signup and no card required.
- **Claude Desktop (`claude_desktop_config.json`, local `uvx`):**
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
- **Any agent with a shell and no MCP (Pi, CI, scheduled jobs):** the same nine tools from the command line. It prints the same JSON as the MCP tool and uses the same default Workspace.
  ```bash
  uv tool install openclips-core
  openclips context --json '{"include_catalog": true}'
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
[⚡ Credit Estimate before spend -> Finished multi-format campaign: 3 video hooks + static ads + carousels]
```

Live model catalog and real-time rates are served dynamically from [`/api/catalog/`](https://openclips.ai/pricing.md) and mapped declaratively in [`config/models.yaml`](https://github.com/openclips/skills/blob/main/config/models.yaml) (zero hardcoded vendor lock-in).

---

## Multi-Model Recipe Showcase

Each recipe pairs multiple specialized models into one reproducible creative output. Every workflow returns a free **Estimate** with its `⚡` price before any paid render runs. Full step-by-step prompts and CLI commands live in [`examples/README.md`](https://github.com/openclips/skills/blob/main/examples/README.md).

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
- **Generate media with `OPENCLIPS_API_KEY`:** [Get your OpenClips API key](https://openclips.ai/settings/api?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) to route image, video, presenter, voiceover, music, sound effects, and transcription through one non-expiring top-up Credit wallet.
- **Know how a price is known:** With your OpenClips key, the **Estimate** reads the live price of images, clips, voices, music, sound effects and avatar training from OpenClips. For that the words of the request go out, and no file does. Presenter takes, transcripts, clips with a reference video and GPT Image requests with pictures are priced by their files, which stay on your computer until your yes. Their first price is worked out from dated rates, and it says so. Before a job is paid, its price is read once more: a live price that moved, or a worked-out price that was too low, stops the job, spends nothing and asks you again. A price that could not be read is called a snapshot or a list price.
- **Know which balance pays:** An API key spends top-up credits only. Plan credits and the `⚡30` from signup work through the hosted server at `https://mcp.openclips.ai`. Dollar figures are the price without a plan, at `$0.0125` a credit.
- **Skip local setup with Hosted OpenClips MCP:** [Connect Hosted OpenClips MCP](https://openclips.ai/mcp?utm_source=github&utm_medium=oss&utm_campaign=skills_v05) (`https://mcp.openclips.ai`) with OAuth login. Free to try, `⚡30` on signup, no card.

---

## Style Pack Gallery

Every **Style Pack** bundles a visual **Style**, editing **Manner** and creative **Playbook**. Fork one into an isolated **Board** and add your own **Reference**s. Browse the [local Catalog](packs/README.md) or see [published previews](https://openclips.ai/skills?utm_source=github&utm_medium=readme&utm_content=style_gallery).

Choose from 25 Style Packs. These six start from your own footage, photos or artwork.

- [`property-tour`](packs/styles/property-tour/INSTRUCTIONS.md) turns the photos of a property listing into a vertical tour, filmed room by room or as a free slideshow.
- [`prompts-kit`](packs/styles/prompts-kit/INSTRUCTIONS.md) pairs seven inputs with results. Use Kit graphics, photo treatments or product moves.
- [`one-photo-worlds`](packs/styles/one-photo-worlds/INSTRUCTIONS.md) changes three settings around a fixed detail, then shows how to reproduce the effect.
- [`two-frame-reveal`](packs/styles/two-frame-reveal/INSTRUCTIONS.md) connects a before and after with one decisive gesture and a pause for inspection.
- [`one-scene-nine-styles`](packs/styles/one-scene-nine-styles/INSTRUCTIONS.md) replays one action in nine materials and finishes with a moving comparison.
- [`ink-and-impact`](packs/styles/ink-and-impact/INSTRUCTIONS.md) turns a tiny gesture into an outsized consequence in hand-drawn action.

| | | |
|---|---|---|
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/ugc-handheld-phone/moodboard/ref-01-arms-length-selfie.jpg" width="260" alt="UGC Handheld Phone" /><br/>**`ugc-handheld-phone`** (`9:16`, static)<br/>Natural window-light handheld selfie and hands-on product reels with boxed captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/product-commercial/moodboard/ref-01-hero-on-block.jpg" width="260" alt="Product Commercial" /><br/>**`product-commercial`** (`9:16`, static)<br/>Hard side-key studio tabletop cinema with macro inserts and subject-aware end frames. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/saas-product-demo/moodboard/ref-01-studio-presenter.jpg" width="260" alt="SaaS Product Demo" /><br/>**`saas-product-demo`** (`9:16`, `16:9`, static)<br/>Studio presenter paired with interactive code-rebuilt product UI screens and rising end sheet. |
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/cinematic-showcase/moodboard/ref-01-twilight-arrival.jpg" width="260" alt="Cinematic Showcase" /><br/>**`cinematic-showcase`** (`9:16`, `16:9`, static)<br/>Golden-hour and twilight architectural glides with diegetic foley and bare serif captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/creator-talking-reel/moodboard/ref-01-eye-level-lamp.jpg" width="260" alt="Creator Talking Reel" /><br/>**`creator-talking-reel`** (`9:16`, static)<br/>Warm lamp-lit eye-level talking-head explainers with tight cuts, badges, and CTA pill close. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/data-news-breakdown/moodboard/ref-01-street-of-homes-dusk.jpg" width="260" alt="Data & News Breakdown" /><br/>**`data-news-breakdown`** (`9:16`, `16:9`, static)<br/>Faceless data stories driven by deterministic Three.js 3D/2.5D motion charts and sourced stats. |
| <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/light-editorial-brand/moodboard/ref-01-ivory-expert.jpg" width="260" alt="Light Editorial Brand" /><br/>**`light-editorial-brand`** (`9:16`, `16:9`, static)<br/>Bright daylight editorial films with warm-paper Light Mode polarity and calm pacing. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/podcast-interview-clip/moodboard/ref-01-empty-studio-table.jpg" width="260" alt="Podcast & Interview Clip" /><br/>**`podcast-interview-clip`** (`9:16`, `16:9`)<br/>Warm tungsten studio clips with preserved mic audio, lower-third names, and outlined captions. | <img src="https://raw.githubusercontent.com/openclips/skills/main/packs/styles/faceless-story/moodboard/ref-01-lone-figure-mist.jpg" width="260" alt="Faceless Visual Story" /><br/>**`faceless-story`** (`9:16`)<br/>Narrated visual stories built on deterministic Three.js cutaway animation and kinetic poster closes. |

Also included: `plain` (neutral default fallback), `architectural-cutaway` (2D-to-3D floor-plan cinema), `dark-narrative` (low-key motivated practical-light 16:9 / 9:16 documentary & suspense storytelling with preserved native audio), `launch-film` (one object carries a product launch from the first frame to the last), `lecture-explainer` (warm archival paper editorial breakdowns), `natural-studio-presenter` (daylight 16:9 long-form lessons), `scale-diagram-explainer` (twilight flat-vector & 3D scale dives), `self-assembly-reel` (rigid-part assembly loops), `ui-morph-reel` (deterministic tactile product-UI morphs), and `youtube-editorial` (chaptered 16:9 documentary essays).

---

## Why OpenClips?

| Capability | Raw Model APIs & Scripts | OpenClips Skills |
|---|---|---|
| **Multi-Model Pairing** | One model called in isolation with manual glue code. | Declarative task routing across image, video, presenter, voice, music, SFX, and offline motion engines. |
| **Multi-Account Isolation** | Brand colours, voices, and prompts bleed across clients. | Strict four-level isolation (`Workspace -> Account -> Board -> Run`). |
| **Upfront Cost Approval** | Paid model calls run silently with surprise bills. | Every paid step returns a free **Estimate** with its `⚡` price before you render, and says whether that price is live or worked out. |
| **Style Packs + Cast Sheets** | Every clip invents a new face, room, and caption layout. | Forkable **Style Pack**s plus reusable **Cast** sheets lock visual continuity. |
| **HyperFrames + 3D Floor-Plan Renderer** | Static screenshots and missing OS fonts break layouts. | Offline HyperFrames HTML/CSS renderer, bundled desktop fonts, plus Three.js r187 Studio and Blender 5.x Cycles 3D floor-plan engines. |
| **Verdict + FTS5 Memory Loop** | Corrections vanish when the chat ends. | Human **Verdict**s index into SQLite FTS5 **Memory** and propose **Reflection** patches to your **Board**. |
| **Viral Clone, Reusable Style Boards & Full-Video Review** | Generic tools copy blindly or check only 3 s. | Layer-1 CV + Audio DNA telemetry, counterfactual viral deconstruction, brand slot-swap cloning into reusable **Board**s, and full-video Fix Sheets (`openclips-viral-clone`, `openclips-video-review`, `account scout deconstruct\|review`). |

---

## Local Quick Start (Using or Developing the Repo)

### 1. Set up the checkout

Prerequisites: **`uv`** (recommended) or **Python 3.12+**, `ffmpeg` and `ffprobe`, and **Node.js 22+** (`npx`, for offline HyperFrames rendering).

```bash
git clone https://github.com/openclips/skills.git
cd skills
make setup
```

`make setup` auto-detects `uv` or Python 3.12+, creates `.venv`, installs dependencies, pre-caches the pinned HyperFrames renderer (`hyperframes@0.9.75`), and runs `make doctor` to check the local environment. Root [`.mcp.json`](https://github.com/openclips/skills/blob/main/.mcp.json) and [`.agents/plugins.json`](https://github.com/openclips/skills/blob/main/.agents/plugins.json) auto-wire `oc-mcp` when you open this repo in Claude Code, Cursor, Grok Build, or Antigravity with no manual skill copying required.

*(Contributors changing code or packs: run `make check` to execute `tools/validate.py` and the full offline pytest suite.)*

### 2. Configure Credentials (Optional for Paid Generation)

Add the following setting to your git-ignored `.env` using your key from [openclips.ai/settings/api](https://openclips.ai/settings/api?utm_source=github&utm_medium=oss&utm_campaign=skills_v05):

```env
OPENCLIPS_API_KEY=your_key_here
```

Editing `.env` (in your project folder, checkout root, or `~/.local/share/openclips/.env`) takes effect live on the next tool call with no `/mcp` reconnect needed. `OPENCLIPS_API_KEY` alone covers image, video, voiceover, music, SFX, and transcription under one OpenClips Credit wallet, and your MCP client handles **Style** learning and **Reflection** with zero extra keys.

### 3. Run Your First Free Workflow

```bash
PY=.venv/bin/python
WS="${OPENCLIPS_WORKSPACE:-${XDG_DATA_HOME:-$HOME/.local/share}/openclips/workspace}"

# Check the Workspace and local tools
"$PY" -m core.cli --workspace "$WS" context --include-catalog false

# Create an Account and use the returned ID
ACCOUNT_ID=$("$PY" -m core.cli --workspace "$WS" account \
  --action create --name "Acme Studio" --language en --presenter-mode faceless_narrator \
  | "$PY" -c 'import json, sys; print(json.load(sys.stdin)["account"])')

# Fork a Board and read the Format guide
BOARD_ID=$("$PY" -m core.cli --workspace "$WS" style \
  --action fork --account "$ACCOUNT_ID" --pack saas-product-demo \
  | "$PY" -c 'import json, sys; print(json.load(sys.stdin)["board"]["id"])')
"$PY" -m core.cli --workspace "$WS" plan --action guide \
  --topic format --format social-post --account "$ACCOUNT_ID" --board "$BOARD_ID"
```

When you're ready, validate a plan with `plan` (`action: check`), approve the **Estimate** in `generate`, wait if async with `job`, build and verify locally with `render`, and record your human **Verdict** with `verdict`.

---

## The 9 Tools

Every interface exposes the exact same 9 tools defined in [core/tools.yaml](https://github.com/openclips/skills/blob/main/core/tools.yaml). Every call returns `{ok, did, errors, warnings, files, next}` within 30 seconds.

| Tool | Free / Paid | What It Does |
|---|---|---|
| `context` | Free | Workspace overview, bounded **Memory** snapshot, **Account**s, **Catalog** index, **Board**/**Run** status, and next step. |
| `account` | Free / Paid (`scout`) | Create/update **Account**s (`presenter_mode`, `voice`, `auto_approve_under`, `budget_ceiling`), patch/undo **Memory**, run FTS5 `recall`, or run `scout` (`deconstruct`, `review`, `trend_gate`, `teardown`, `ideas`, `perf`). |
| `style` | Free / Paid (`learn`) | Browse `catalog`, `fork` a **Style Pack**, `new`/`learn`/`patch`/`decide`/`show` a **Board**, check `upstream`, `draft_pack`, or `sync`. |
| `cast` | Free / Paid (`draw`, `train_avatar`) | `list` local and OpenClips Library assets, `register` characters/outfits/scenes/environments/assets (with BytePlus avatar sync), poll `avatar_status`, `add_ref`, `draw`, `keep`, or record `consent`. |
| `plan` | Free | Load a **Format** guide (`guide`), compare local and paid options (`route`), validate a plan and get an **Estimate** (`check`), or derive alternatives from a **Run** (`variants`). |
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
├── packs/         # Platform Catalog: 25 Style Packs, Formats, Sizes, Cast Sheets, Guides (packs/README.md)
├── kit/           # Renderer Kit: static & video Layouts, 3D floor-plan kit, fonts, SFX, offline JS, YuNet model (kit/README.md)
├── examples/      # Reproducible multi-model pairing recipes and CLI walkthroughs (examples/README.md)
├── plugins/       # Multi-platform plugin package (Claude Code, Codex, Grok Build, Antigravity)
├── config/        # Active v2 models list (models.yaml) and host override example (host.example.yaml)
├── tools/         # Static validation gate (validate.py), font indexer (fonts.py), account sync, model probes
├── deploy/        # Cloud render worker and Blender worker containers (deploy/)
├── docs/          # Architecture overview, active models guide, ADRs (0001-0016)
├── tests/         # Offline pytest suite (all paid providers and renderers mocked)
├── GLOSSARY.md    # Canonical domain vocabulary
└── CLAUDE.md      # Canonical instructions for coding agents (AGENTS.md points here)
```

Agents start at [CLAUDE.md](https://github.com/openclips/skills/blob/main/CLAUDE.md).

---

## Security & Local Privacy

- **Zero unapproved spend:** Paid provider calls never run silently. Every plan returns a free **Estimate** with its `⚡` price before you approve execution (or stays under an explicit per-account `auto_approve_under` ceiling). [How a price is known](#start-free-or-connect-openclips-credits) says which prices are live, which are worked out, and when a job stops.
- **Local-first storage:** Your Accounts, Boards, Cast, and SQLite FTS5 Memory stay inside `~/.local/share/openclips/workspace` on your machine, completely outside git history.
- **Your finished film, in your Library:** When a film uses anything that you paid OpenClips for, such as a clip or a voice, the finished cut is saved to the Library of the same OpenClips workspace (under Uploads), one version for each cut, and the question before you pay says so. Turn it off for an Account with `account` (`action: update`, `payload: {"save_to_library": false}`). A film that you paid nothing for stays on your machine until you ask for `render` (`action: save`).
- **No administrator system permissions:** Local `ffmpeg`/`ffprobe` binaries install into your user-owned `~/.local/share/openclips/bin` folder with SHA-256 verification and no admin privileges required.
- **Scoped credentials:** `OPENCLIPS_API_KEY` stays in your OS Keychain (Claude Code `/plugin configure`) or `chmod 600` local `.env` and is never logged or echoed back. Report security issues privately via [SECURITY.md](https://github.com/openclips/skills/blob/main/SECURITY.md).

---

## Teams & Managed Brand Skills Setup

Want the open-source multi-model pipeline configured for your agency or in-house creative team? Our engineers can set up your isolated client Accounts, Brand Kits, Cast sheets, and custom Style Packs on **Team Pro** or **Team MAX** with pooled Credits and hosted browser access in OpenClips Director. [Explore OpenClips for Teams](https://openclips.ai/teams?utm_source=github&utm_medium=readme&utm_content=managed_setup).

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

---

## Support & Privacy

- **Support:** Reach the OpenClips team at [openclips.ai/contact](https://openclips.ai/contact) or [support@openclips.ai](mailto:support@openclips.ai), or open a bug report in [GitHub Issues](https://github.com/openclips/skills/issues).
- **Privacy Policy:** Read how OpenClips handles data and credentials in the [OpenClips Privacy Policy](https://openclips.ai/legal/privacy).

<!-- mcp-name: io.github.openclips/skills -->
