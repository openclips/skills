# Multi-Model Pairing Recipes

Every recipe below pairs multiple specialized models into one cohesive creative output using the 9 OpenClips MCP tools. Local planning, Board forks, HyperFrames HTML/CSS motion graphics, and 3D floor-plan renders run at `$0`. Paid media calls return a free **Estimate** with the `⚡` price before you confirm execution. An API key spends top-up credits only.

Live model IDs and rates are served dynamically from [`/api/catalog/`](https://openclips.ai/pricing.md) and configured in [`config/models.yaml`](https://github.com/openclips/skills/blob/main/config/models.yaml).

---

## Make a first film for $0

The [quick start](../README.md#quick-start) installs the local runtime. The skills-only command adds guidance for an agent that already has the MCP server. For a full checkout with Python 3.12+, Node 22+, FFmpeg and `make setup` complete, try this from the repository root.

```bash
.venv/bin/python -m examples.first_film
```

You get a 12-second vertical animation, a path to the MP4 and a fresh local Workspace. Add `--check-only` to stop at the free Estimate or `--parent` to select an existing parent directory for the Workspace. With a standalone installed runtime, use that interpreter to run `examples/first_film.py`. HyperFrames may need to download its renderer or browser on first use.

The [example](first_film.py) calls `context`, creates an Account, forks a Board and asks `plan route` to choose the engine. It refuses any generated item, upload or paid row. It renders one [original scene](first-film/grind.html) with the [timed edit and sound cues](first-film/brief.json). Listen for the alarm and the grinding burr. The script builds both sounds locally and uses Kit sounds for the other cues. No API key or human Verdict is needed for the test.

To make a different clip, keep the scene ID, duration and file path in sync with the plan. Replace the product drawing, five reveals and final question. Use the last beat to show the answer to the opening challenge.

## Fix a closing-time ad for $0

Lark Bakery has three croissants left and closes in ten minutes. Its draft says “Fresh pastries every day.” Give people a reason to come in now with three facts from the baker. The [22-second lesson](kit_moves.py) shows the rewrite, plays the eight-second ad and ends on a prompt you can save.

```bash
.venv/bin/python -m examples.kit_moves
```

Use the setup above. The local Kit draws the shop, makes an original score and verifies the MP4 in a fresh Workspace. No API keys or media credits are needed. HyperFrames may download its renderer or browser on first use. Add `--check-only` to stop at the $0.00 Estimate or `--parent` to choose where to create the Workspace.

Both shops are fictional. From 8 to 16 seconds the lesson plays the same [shop scene](kit-moves/ad.html) and music as the standalone export. The tray, sign and clock are drawn from the [offer](kit-moves/offer.json). Then the lesson swaps to [Ruby’s Corner](kit-moves/second-offer.json) to show the same idea with four donuts. Custom lessons skip the comparison.

The default draws 30 frames per second. Add `--fps 60` to draw twice as many positions along each movement. Both versions keep the price, sound and timing in sync. The higher frame rate takes more local rendering time.

To replay both eight-second ads from the repository root, run the following commands.

```bash
.venv/bin/python -m examples.kit_moves --ad-only --fps 60
.venv/bin/python -m examples.kit_moves --offer examples/kit-moves/second-offer.json --ad-only --fps 60
```

To make your own cut, copy [offer.json](kit-moves/offer.json) to `my-offer.json`. Replace the sample shop, draft and offer with confirmed details. Use the product name as it follows the count, from one to six items. Use “croissant”, “donut” or “doughnut” in singular or plural for the matching illustration. Other names appear with paper bags. Enter the brief time and deadline on the same day, 1–99 minutes apart.

```bash
.venv/bin/python -m examples.kit_moves --offer my-offer.json --ad-only
```

Omit `--ad-only` to see your offer in the full lesson. Recheck stock and the deadline before posting. For a different story, give your agent the [timed edit](kit-moves/brief.json), [shop motion](kit-moves/shop.js) and [drawings](kit-moves/art.js) with this prompt.

> Use the local Kit to make an eight-second ad from my stock, deal and closing time. Use only my facts. Show the item count, reveal the offer and hold the deadline. Check the Estimate before rendering.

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
Create a new OpenClips Account for https://your-saas-url.com, fork the saas-product-demo Style Pack, and plan a 3-hook 9:16 launch reel plus 2 static ads. Show me the ⚡ Estimate before generating anything paid.
```

### Equivalent Local CLI Flow

```bash
WS=~/openclips-ws
.venv/bin/python -m core.cli --workspace "$WS" account --action create --name "My SaaS" --language en --presenter-mode virtual_figure
.venv/bin/python -m core.cli --workspace "$WS" style --action fork --account <account_id> --pack saas-product-demo
.venv/bin/python -m core.cli --workspace "$WS" plan --action guide --topic format --format short-edit --account <account_id> --board <board_id>
```

---

## Recipe 2: Handheld UGC Product Ad (`ugc-handheld-phone`)

**Best for:** Performance marketing teams testing 3 hook variants across Meta Reels, TikTok, and YouTube Shorts.

### Model Pairing Stack
1. **Product & Creator Cast (`cast` + `picture.draw`):** Lock your physical product reference and window-light handheld setting (`openclips-image` (OpenClips API ID seedream-5.0-flash)).
2. **Natural-Motion Shots (`clip.make`):** Route product-in-hand shots through `openclips-video` (OpenClips API ID seedance-2.5) or `openclips-omni-flash` for natural handheld motion and speech.
3. **Word-Level Timing (`speech.read`):** Transcribe spoken audio (`openclips-scribe`) to lock boxed captions onto the exact spoken beat.
4. **Hook Auditions & Compositing (`render`, `$0` local):** Render 3 distinct opening hooks against the same body cut in offline **HyperFrames** with IG `3:4` safe-zone validation.

### Remake for Your URL

```text
Inspect https://your-store.com/product, set up an Account with the ugc-handheld-phone Style Pack, and build a 3-hook 9:16 UGC ad plan with boxed captions. Show the ⚡ cost before running paid shots.
```

---

## Recipe 3: Tabletop Product Commercial (`product-commercial`)

**Best for:** E-commerce hero launches, CPG packaging showcases, and brand awareness cutdowns.

### Model Pairing Stack
1. **Hero Keyframes (`picture.draw` + `static.compose`):** Generate side-key studio tabletop start and end frames (`openclips-image` / `openclips-nano-banana-pro`) plus matched static ad layouts.
2. **Rigid First+Last Frame Motion (`clip.make`):** Animate exact transitions between start and end frames via `openclips-video` (OpenClips API ID seedance-2.5) or `openclips-wan-video` (`wan-3.0-video`).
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
Read https://your-report-url.com, fork the data-news-breakdown Style Pack, and plan a 45-second 9:16 visual data breakdown with 3 sourced chart beats. Show the ⚡ cost before generating audio.
```

---

## Contribute a Recipe or Style Pack

Have a multi-model workflow that produces sharp results for your vertical? Open a PR adding a new Style Pack under `packs/styles/<slug>/` or a reproducible recipe here. See [CONTRIBUTING.md](https://github.com/openclips/skills/blob/main/CONTRIBUTING.md) and run `make check` before opening your pull request.
