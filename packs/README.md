# OpenClips Platform Catalog (`packs/`)

`packs/` is the platform's **Catalog** (see [GLOSSARY.md](../GLOSSARY.md)): the curated, git-backed collection of global **Style Pack**s, **Format**s, platform size standards, **Cast** sheet structures, and agent guides.

One folder or file adds a new **Catalog** item with zero Python changes. `core/` never hardcodes any **Catalog** name (`tools/validate.py` enforces this on every `make check`).

---

## Catalog vs Renderer Kit vs Workspace

| Layer | Location | Owns | Guide |
|---|---|---|---|
| **Catalog** | `packs/` | Creative defaults: **Style Pack**s (`styles/`), **Format**s (`formats/`), platform sizes (`sizes/`), **Cast** sheets (`sheets/`), static rules (`static/`), guides & hook rules (`guides/`), script definitions (`scripts/`), research & performance rules (`research/`, `perf/`), and offline eval suites (`evals/`). | This file |
| **Renderer Kit** | `kit/` | Brand-neutral rendering primitives: static & video **Layout**s, bundled desktop fonts, sound effects, offline JS, and YuNet face model. | [kit/README.md](../kit/README.md) |
| **Workspace** | `<workspace>/` (outside git) | Private **Account**s, forked **Board**s, **Cast**, **Memory**, **Run**s, and **Verdict**s. | [core/README.md](../core/README.md) |

> **Keep Catalog and Kit separate:** Put creative rules, prompts, dimensions, and **Style Pack**s here in `packs/`. Put brand-neutral **Layout** HTML/video files, `.ttf`/`.otf` desktop fonts, `.wav` SFX, and runtime assets in [`kit/`](../kit/README.md).

---

## Active Catalog Folders

| Folder | What One Item Defines | Active V2 Items |
|---|---|---|
| `packs/styles/<slug>/` | One global **Style Pack** forked into an **Account** **Board** (`style` `action: fork`). | `plain` (`start: true`), `architectural-cutaway`, `cinematic-showcase`, `creator-talking-reel`, `dark-narrative`, `data-news-breakdown`, `faceless-story`, `ink-and-impact`, `launch-film`, `lecture-explainer`, `light-editorial-brand`, `natural-studio-presenter`, `one-photo-worlds`, `one-scene-nine-styles`, `podcast-interview-clip`, `product-commercial`, `prompts-kit`, `saas-product-demo`, `scale-diagram-explainer`, `self-assembly-reel`, `two-frame-reveal`, `ugc-handheld-phone`, `ui-morph-reel`, `youtube-editorial` |
| `packs/formats/<slug>.md` | One output **Format** (every file declares `kind: static` or `kind: video`) read by `plan` (`guide` & `check`). | `plain-picture`, `floor-plan-3d`, `social-post`, `social-carousel`, `social-story`, `video-thumbnail`, `silent-clip`, `short-edit`, `long-episode` |
| `packs/sizes/<platform>.yaml` | Exact output dimensions, safe boxes, covered platform chrome, `min_cap`, and declarative `post:` copy/media rules per platform (ADR-0015). | `instagram` (`reel`, `story`, `post-portrait`, `post-square`), `tiktok` (`video`, `photo`), `youtube` (`thumbnail`, `shorts`, `video-1080p`, `video-4k`), `linkedin`, `x-twitter` (`aliases: [x]`), `facebook`, `threads`, `bluesky`, `pinterest` |
| `packs/sheets/<kind>.md` | Multi-view reference sheet layout for a **Cast** kind (`cast` `action: draw`). | `character`, `place`, `prop`, `branded-prop`, `presenter-portrait` |
| `packs/static/<name>.yaml` | Declarative AI-native static creative catalog: 62 presets, 15 archetypes, 31 vertical director briefs, copy/CTA bans (EN + BHS), and visual-verify rubric. | `presets.yaml`, `archetypes.yaml`, `verticals.yaml`, `copy_rules.yaml` |
| `packs/guides/<topic>.md` | Agent workflow & **Style** learning guides served via `plan` (`action: guide`) and MCP instructions, plus declarative EN+BHS video hook, Frame-0, copy-test, rubric, and shot continuity rules (`packs/guides/hook_rules.yaml`). | `start`, `board`, `style`, `direct`, `hooks`, `static`, `social-copy`, `hook_rules.yaml` |
| `packs/scripts/<slug>.yaml` | Multi-style, multi-language declarative script benchmark profiles (word/beat ranges, hook/Frame-0 caps, staged openers, and doctrine) read by `tools/script_bench.py`. | `creator-talking-reel`, `data-news-breakdown`, `faceless-story`, `saas-product-demo`, `ugc-handheld-phone`, `youtube-editorial` |
| `packs/research/rules.yaml` | Declarative **Account** research rules: viral outlier & ad longevity scoring, buyer-intent demand patterns, 9-bucket VOC cues, sequential `FIT -> SAFETY -> TIMING` trend gate, idea scoring, 1-to-N `repurposer` angle library & channel defaults, and source pricing (`account` `action: scout` / `ideas`). | `rules.yaml` |
| `packs/perf/rules.yaml` | Post-publish performance rules: 49-KPI canonical schema (video + static/carousel/thread), duration bands, 10 video + 4 static/carousel/thread diagnostic rules, 1-variable re-cut policy, period comparison, and OpenClips **Reflection** attribution (`account` `action: perf`; platform CSV column normalization lives in `adapters/perf/csv_import.py`). | `rules.yaml` |
| `packs/evals/<suite>.json` | Declarative offline regression suites executed at `$0` by `tools/eval_packs.py` covering EN+BHS hooks, copy-overlap, trend gates, guide invariants, script linting, social copy rules, and performance diagnosis. | `hooks_evals.json`, `guides_evals.json`, `scripts_evals.json`, `social_copy_evals.json` |

---

## Choosing a demonstration Style Pack

Choose a Style Pack by the comparison you want viewers to make. Fork it into a Board and bring the Account’s own material. The three applications of `prompts-kit` share one 17-beat Manner.

| Playbook | Material to supply | What to preserve on a new subject |
|---|---|---|
| [one-scene-nine-styles](styles/one-scene-nine-styles/INSTRUCTIONS.md) | A short scene with one trigger and one surprise | Keep the action in sync while the material changes. Let the final action continue into a moving grid. |
| [prompts-kit](styles/prompts-kit/INSTRUCTIONS.md) | Seven pairs of Kit graphics, photo treatments or product moves | Show one change at a time. Keep the starting point visible and teach how to repeat the strongest result. |
| [one-photo-worlds](styles/one-photo-worlds/INSTRUCTIONS.md) | A photo with a distinct detail and three alternate settings | Keep the detail fixed through all three reveals. Teach one choice in 25–35 s or follow the full 65 s Reference. |
| [two-frame-reveal](styles/two-frame-reveal/INSTRUCTIONS.md) | Two endpoint frames and the motion between them | Tease the action, show the inputs and freeze on the transformation. |
| [ink-and-impact](styles/ink-and-impact/INSTRUCTIONS.md) | Original animation or picked keyframes | Set up an overwhelming threat, isolate one movement, then delay the reaction. |

Use the local Kit to recut existing footage. When new media is needed, check the Estimate and files before approving it. A Board carries direction and timing. Supply new evidence for each video.

## 1. Add a Global `Style Pack` (`packs/styles/<slug>/`)

Create one self-contained folder under `packs/styles/<slug>/` (or draft one from **Reference**s via `style` `action: draft_pack`):

```text
packs/styles/<slug>/
├── style.yaml          # version, slug, title, summary, channels, look tokens (accent/ink/paper/captions/panel), defaults
├── style.md            # frontmatter (style, title, evidence, optional start: true) + ## Drawn / ## Colours / ## Finish / ## Avoid
├── manner.yaml         # pacing, captions, transitions, sound (-14 LUFS, ducking), hooks
├── INSTRUCTIONS.md     # creative Playbook (hooks, story structure, quality checks)
└── moodboard/          # curated Reference and preview images (zero private user content)
```

Key rules enforced by `make check`:
- `style.md` frontmatter `style` must match the folder name `<slug>`, include `title` and `evidence`, and pass `core/style.py:check` (fixed parts `Drawn`, `Colours`, `Finish`, optional `Avoid` within word limits from `packs/guides/style.md`, and zero provider/model flags).
- Exactly **one** **Style Pack** sets `start: true` (`plain`), used as the fallback starting **Style**.
- Forked **Board**s record `derived_from: <pack>@<version>` so **Account**s evolve safely and opt into upstream updates explicitly (`style` `action: upstream` / `sync`).

---

## 2. Add a `Format` (`packs/formats/<slug>.md`)

Every **Format** in `packs/formats/` must declare `kind` (`static` or `video`) in YAML frontmatter between `---` lines:

```yaml
---
format: my-format
kind: static                 # static | video (required)
title: Short human title
panels: [1, 1]               # optional [min, max] static panels
videos: [0, 8]               # optional [min, max] video clips
words: {max: 2}              # optional max text lines per panel
parts: [picture, words, type, layout, logo, colours]
evidence: Factual source, date, and Verdict or measurement behind these rules.
---
Plain-English guidance for writing a valid plan, plus one ```json``` example plan.
```

Rules:
- `format` must match the filename stem `<slug>`.
- Include one complete `json` example plan in the markdown body; automated tests verify that the example passes `plan` (`action: check`).
- Pick a hyphenated slug that does not collide with everyday code identifiers in `core/` (since `tools/validate.py` forbids any **Format** name from appearing in `core/`).

---

## 3. Add a Platform Size (`packs/sizes/<platform>.yaml`)

Add an entry under `sizes:` in an existing platform file (`instagram.yaml`, `tiktok.yaml`, `youtube.yaml`) or create `packs/sizes/<platform>.yaml`:

```yaml
platform: instagram
sizes:
  post-portrait:
    title: A portrait feed post or carousel slide
    px: [1080, 1350]
    shape: "4:5"
    safe: [86, 86, 994, 1264]     # [left, top, right, bottom] inside px
    covered:                      # optional platform UI overlays
      - {what: "top bar", box: [0, 0, 1080, 120]}
    seen_at: [390]                # optional preview widths (px) generated by render verify
    min_cap: 22                   # minimum capital letter height in px
    evidence: Measured source and date for every number above.
```

Plans reference sizes as `<platform>/<size>` (for example `instagram/reel` or `youtube/video-1080p`). `make check` rejects any size missing `evidence`, out-of-bounds boxes, or mismatched `shape` ratios.

---

## 4. Add a `Cast` Sheet (`packs/sheets/<kind>.md`)

Write `packs/sheets/<kind>.md` to define a new recurring **Cast** kind for `cast` (`action: draw`):

- **Required frontmatter:** `sheet` (matching `<kind>`), `title`, `shape` (aspect ratio supported by `sheet.draw`), `bound` (clause with `{name}` explaining how the sheet constrains future frames), `identity` (clause with `{name}` describing identity photos), and `evidence`.
- **Optional frontmatter:** `people: true` (flags real-person **Consent** and face checks) and `study: first` (allows a `study` **Reference** on the initial draw only).
- **Body:** Describes the multi-view sheet on a plain neutral ground and contains `{line}` **exactly once** (where the **Cast** item's own description is injected). Never put lighting, colour, or finish rules in a sheet—those belong to the **Board**'s **Style**.

---

## 5. Guides & Validation Rules

- `packs/guides/` holds `start.md` (MCP server instructions, kept compact under 4,096 chars), `board.md` (**Board**/**Reference** guide), `style.md` (**Style** learning word limits, reference caps, and neutral test subjects), `static.md` (AI-native static creative direction), `direct.md` + `hooks.md` (served together as `plan` `action: guide`, `topic: direct`, and put in front of every video **Format** guide), and `hook_rules.yaml` (declarative EN+BHS hook lint, Frame-0, copy-test, 6-axis rubric, and shot continuity rules).
- **Standing quality rules live in rule 8 of `direct.md`** (spoken clips by language, the Critic and speech gate, text layout, end frames over footage, unreadable generated documents, explainer screens, sound, physical plausibility). Each rule is stated there once; a **Style Pack**'s `INSTRUCTIONS.md` applies it in its own sizes and zones and points back to it, and `start.md` and the static **Format**s point agents to it.
- **Evidence first:** Every rule added to `packs/` must state its factual `evidence` (human **Verdict** with date or verified measurement).
- When a change is meant to make films better, compare finished films and not only checks: `tools/film_bench.py` deals two films of the same brief to blind judges, people or agents, and counts the votes with the odds of chance beside them.
- Run `make check` after every change to verify frontmatter, JSON/YAML schemas, static `core/guide.py:TOPICS` registration, safe boxes, and zero name collisions with `core/`, and run `.venv/bin/python tools/eval_packs.py` to execute every declarative offline regression suite in `packs/evals/*.json` at `$0`.
