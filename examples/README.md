# Multi-Model Pairing Recipes

Every recipe below pairs multiple specialized models into one cohesive creative output using the 9 OpenClips MCP tools. Local planning, Board forks, HyperFrames HTML/CSS motion graphics, and 3D floor-plan renders run at `$0`. Paid media calls return a free **Estimate** with the exact `⚡` price before you confirm execution.

Live model IDs and rates are served dynamically from [`/api/catalog/`](https://openclips.ai/pricing.md) and configured in [`config/models.yaml`](https://github.com/openclips/skills/blob/main/config/models.yaml).

---

## Quick Prerequisite

Install OpenClips Skills in Claude Code, Codex, Cursor, Gemini CLI, or Antigravity:

```bash
npx skills add openclips/skills
```

Or connect zero-install [Hosted OpenClips MCP (`https://mcp.openclips.ai`)](https://openclips.ai/mcp/?utm_source=github&utm_medium=examples&utm_content=setup) (`⚡30` on signup, free to try, no card).

---

## Recipe 1: SaaS Product Launch Reel (`saas-product-demo`)

**Best for:** Founder launches, feature drops, landing page hero reels, and LinkedIn / X product demos.

### Model Pairing Stack
1. **Brand & Memory (`$0` local):** Create an isolated **Account** and fork `saas-product-demo` into a **Board**.
2. **Presenter Cast (`sheet.draw`):** Generate one reusable presenter identity sheet via `openclips-gpt-image-sunburst`.
3. **Talking-Head Presenter (`presenter.speak`):** Generate a lip-synced studio presenter take (`openclips-avatar-6` or `openclips-omnihuman`) driven by a 48 kHz voice track (`voice.speak`).
4. **Interactive Product UI (`render`, `$0` local):** Rebuild crisp animated UI cards, pricing charts, and end sheets in offline **HyperFrames** (zero blurry screen recordings).
5. **Measured QA (`render --action verify` + `verdict`, `$0` local):** Verify `-14 LUFS` loudness, framing safe zones, and record your human **Verdict** into SQLite FTS5 **Memory**.

### Remake for Your URL (Paste Into Your Agent)

```text
Create a new OpenClips Account for https://your-saas-url.com, fork the saas-product-demo Style Pack, and plan a 3-hook 9:16 launch reel plus 2 static ads. Show me the exact ⚡ Estimate before generating anything paid.
```

### Equivalent Local CLI Flow

```bash
WS=~/openclips-ws
.venv/bin/python -m core.cli --workspace "$WS" account --action create --name "My SaaS" --language en --presenter-mode presenter
.venv/bin/python -m core.cli --workspace "$WS" style --action fork --account <account_id> --pack saas-product-demo
.venv/bin/python -m core.cli --workspace "$WS" plan --action guide --topic format --format reel --account <account_id> --board <board_id>
```

---

## Recipe 2: Handheld UGC Product Ad (`ugc-handheld-phone`)

**Best for:** Performance marketing teams testing 3 hook variants across Meta Reels, TikTok, and YouTube Shorts.

### Model Pairing Stack
1. **Product & Creator Cast (`cast` + `picture.draw`):** Lock your physical product reference and window-light handheld setting (`openclips-image` / Seedream 5.5).
2. **Natural-Motion Shots (`clip.make`):** Route product-in-hand shots through `openclips-video` (`seedance-2.5`) or `openclips-omni-flash` for natural handheld motion and speech.
3. **Word-Level Timing (`speech.read`):** Transcribe spoken audio (`openclips-scribe`) to lock boxed captions onto the exact spoken beat.
4. **Hook Auditions & Compositing (`render`, `$0` local):** Render 3 distinct opening hooks against the same body cut in offline **HyperFrames** with IG `3:4` safe-zone validation.

### Remake for Your URL

```text
Inspect https://your-store.com/product, set up an Account with the ugc-handheld-phone Style Pack, and build a 3-hook 9:16 UGC ad plan with boxed captions. Quote the exact ⚡ cost before running paid shots.
```

---

## Recipe 3: Tabletop Product Commercial (`product-commercial`)

**Best for:** E-commerce hero launches, CPG packaging showcases, and brand awareness cutdowns.

### Model Pairing Stack
1. **Hero Keyframes (`picture.draw` + `static.compose`):** Generate side-key studio tabletop start and end frames (`openclips-image` / `openclips-nano-banana-pro`) plus matched static ad layouts.
2. **Rigid First+Last Frame Motion (`clip.make`):** Animate exact transitions between start and end frames via `openclips-video` (`seedance-2.5`) or `openclips-wan-video` (`wan-3.0-video`).
3. **Sound Design (`audio.sfx` + `music.compose`):** Layer diegetic tabletop foley (`openclips-sfx` / Seed Audio 1.5) over a custom instrumental bed (`openclips-music`), mastered to `-14 LUFS`.
4. **Subject-Aware End Frame (`render`, `$0` local):** Composite typography and CTA cleanly over open negative space without colliding with the product silhouette.

### Remake for Your URL

```text
Use the product-commercial Style Pack to plan a 15-second studio tabletop commercial and 2 static ad variants for our product photos in ./assets/. Show the free Estimate first.
```

---

## Recipe 4: 2D-to-3D Architectural Cutaway (`architectural-cutaway`)

**Best for:** Real estate developments, interior designers, hospitality launches, and architectural walkthroughs.

### Model Pairing Stack
1. **Floor-Plan Geometry (`$0` local):** Convert a 2D floor plan into a structured 3D scene using the bundled Three.js r187 Studio engine or Blender 5.x Cycles pipeline.
2. **Narrated Voiceover & Music (`voice.speak` + `music.compose`):** Pair a calm architectural narrator (`openclips-voice`) with a subtle music bed (`openclips-music`).
3. **Typography & Pacing (`render`, `$0` local):** Add room callout badges, square-footage overlays, and clean end cards in **HyperFrames**.

### Remake for Your Floor Plan

```text
Create an Account with the architectural-cutaway Style Pack and plan a 9:16 3D floor-plan cutaway video from ./floorplan.png with room callouts and narration. Return the free Estimate before any paid audio calls.
```

---

## Recipe 5: Faceless Data & News Breakdown (`data-news-breakdown`)

**Best for:** Editorial channels, B2B research recaps, industry benchmarks, and high-save educational reels.

### Model Pairing Stack
1. **Sourced Script & Board (`$0` local):** Turn an article, report, or dataset into a beat-timed script inside the `data-news-breakdown` **Board**.
2. **Deterministic 3D Motion Charts (`render`, `$0` local):** Render crisp Three.js 3D/2.5D data charts and cited source tags with bundled desktop fonts (zero garbled AI chart text).
3. **Voiceover & Rhythm Bed (`voice.speak` + `music.compose`):** Pair authoritative narration with subtle section-aligned music, verified at `-14 LUFS`.
4. **Optional Editorial B-Roll (`clip.make`):** Blend targeted cinematic establishing shots only where needed, quoted upfront before spend.

### Remake for Your Article or Report

```text
Read https://your-report-url.com, fork the data-news-breakdown Style Pack, and plan a 45-second 9:16 visual data breakdown with 3 sourced chart beats. Quote the exact ⚡ cost before generating audio.
```

---

## Contribute a Recipe or Style Pack

Have a multi-model workflow that produces sharp results for your vertical? Open a PR adding a new Style Pack under `packs/styles/<slug>/` or a reproducible recipe here. See [CONTRIBUTING.md](https://github.com/openclips/skills/blob/main/CONTRIBUTING.md) and run `make check` before opening your pull request.
