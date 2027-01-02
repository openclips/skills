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
| `packs/styles/<slug>/` | One global **Style Pack** forked into an **Account** **Board** (`style` `action: fork`). | `plain` (`start: true`), `architectural-cutaway`, `cinematic-showcase`, `creator-talking-reel`, `dark-narrative`, `data-news-breakdown`, `faceless-story`, `ink-and-impact`, `launch-film`, `lecture-explainer`, `light-editorial-brand`, `natural-studio-presenter`, `one-photo-worlds`, `one-scene-nine-styles`, `podcast-interview-clip`, `product-commercial`, `prompts-kit`, `property-tour`, `saas-product-demo`, `scale-diagram-explainer`, `self-assembly-reel`, `two-frame-reveal`, `ugc-handheld-phone`, `ui-morph-reel`, `youtube-editorial` |
| `packs/films/<slug>/` | One **Starter Film**: a finished film of ours with the Plan, scenes, media and sound it was made from, that an **Account** brings in and changes into its own film (`style` `action: fork` with the film's slug as `pack`). Data only, see section 6. | see the folder |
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

---

## 6. Add a Starter Film (`packs/films/<slug>/`)

A **Starter Film** is a finished film that OpenClips made and gives away with everything it was made from. A person sees it, says "this one, but for my product", and the agent starts from that film's own **Plan**, scenes and takes. A new film is a new folder and never new code.

```text
packs/films/<slug>/
├── film.yaml     # the record: what the film is, its media, its example brand and its swap list
├── plan.json     # the Plan of the finished film, without `board` and without `reuse_from`
├── film.mp4      # a small copy of the finished film, to show (540 px wide is enough)
├── scenes/       # each scene file that the Plan names, as `scenes/<name>.html`
└── media/        # photos, clips, voice, music, transcripts and takes, as `media/<name>`
```

**Make the folder with the command, from a finished Run:**

```bash
.venv/bin/python tools/starter_film.py --workspace <folder> --account <a_id> --run <r_id> --slug <slug>
```

It copies the Plan, the scenes, the media and the take of each item, measures every file, makes `film.mp4` and writes a `film.yaml` in which each open answer reads `TODO`. The `swap` list in it is a draft with everything that the film says and shows: take out what nobody needs to change, and join the entries that belong together. Run the same command again, or `--check <slug>`: it keeps your answers, measures the files anew, and names each line and file of our example that no swap changes yet. `--media-base <https address>` gives an address to each file that is too large to ship. The command puts those files into `drafts/film-media/` (or `--upload <folder>`) and lists what you then upload.

### `film.yaml`

```yaml
version: "1.0.0"
slug: one-cup-one-price              # the folder's name. No Style Pack may have the same one
title: One cup, one price
summary: What the viewer sees, in one sentence.
works: Why it holds a viewer, in one sentence.
when: Take it when ...               # the one line by which an agent chooses
language: en
style: light-editorial-brand         # the Style Pack whose Board the film stands on
seconds: 10.0
rights: OpenClips made this film and gives it away. You may use, change and publish every part of it in your own work, also in paid ads.

board: {look: {accent: "#c9502b"}}   # only what the film's Board has beyond its Style Pack: look, manner, style_parts

finished: {file: film.mp4, sha256: ..., bytes: ..., width: 540, height: 960}

media:                               # every file under media/, and nothing else
  - file: media/cup.jpg
    what: Two hands around a stoneware cup.
    made_by: openclips-image, 25 December 2026        # the model and date, or "drawn by code"
    ours: true                       # we made it and may give it away. Nothing else ships
    shows_example: true              # it shows the example's product, people or name, so nobody else can keep it. Say true or false for each picture and clip
    sha256: ...
    bytes: 204330
    width: 1080
    height: 1920
  - file: media/voice.mp3
    what: The voice-over.
    made_by: openclips-voice, 28 December 2026
    ours: true
    item: voice                      # the take of this item of the Plan. It becomes its manifest row, at $0.00
    model: openclips-voice
    seconds: 9.4
    sha256: ...
    bytes: 151000
    url: https://...                 # only for a file that is not in the folder

people:                              # everybody who is seen or heard. [] when nobody is
  - who: The woman at the table
    invented: true                   # she may never be presented as a real customer, and the core says so
    in: [media/host.mp4]

example:                             # every word that belongs to the invented brand
  - {says: Tern & Clay, is: name}
  - {says: Tern, is: name}           # also the short form, when the film uses it
  - {says: ternandclay.example, is: address}        # an invented web address ends in .example: any other may be somebody's
  - {says: "$38", is: price}
  - {says: fired twice, is: claim}

swap:                                # what a person changes, in the order in which you would ask
  - id: headline
    what: The opening line.
    ask: What is the one thing people should know first?
    takes: words
    most: 32                         # the most characters that fit
    cost: free
    at:
      - plan: edit.beats[open].widget_vars.headline
```

| `takes` | What the person gives | `at` may name |
|---|---|---|
| `words`, `lines`, `number` | a line, a list of up to `most_lines` lines, a number | `plan`, `scene` |
| `colour` | `#rrggbb` | `board` (`accent`, `ink`, `paper`), `scene` |
| `photo`, `clip`, `logo`, `sound` | the path of their own file in the **Account** folder. For a photo also `{"file": ..., "focus": [0.3, 0.6]}`: where the middle of the product is, from the left and from the top | `media`, `item` |

| Place | Means |
|---|---|
| `plan: edit.end_card.headline` | one field of `plan.json`. A list is entered by the `id` of its entry (`items[voice].text`) or by its number (`words[0].text`) |
| `scene: scenes/open.html` with `text: "Only 3 left"` | every place in the scene that holds exactly this text |
| `part: "3"` beside `plan` or `text` | only this part of it is the person's, and the rest of the line stays |
| `board: accent` | a colour of the **Board**. Widgets, captions, the end card and every scene that uses `var(--accent)`, `var(--ink)` and `var(--paper)` follow it |
| `media: media/cup.jpg` | the person's file takes the place of this one wherever the film uses it |
| `item: host` | the person's file takes the place of what this item makes, and the item is not made any more. `drop` names other items that go with it, and `set` gives plan fields that change with it (`"{file}"` stands for their file) |

Beside `takes`, `fit: cutout` asks for a photo without a background, and `seconds` for a clip or sound that lasts at least so long. `cost` is `estimate` when a place lies in something that a model makes (a voice, a generated shot), else `free`. `optional: true` lets a person leave out, with `false`, a `plan` place or a file that no scene shows. `must: true` says that keeping ours would be untrue in another film, such as a number in stock. `instead_of: <id>` marks the second way to change the same thing, such as their own recording in place of a new voice. Their own recording has no transcript, so either `drop` ours and the captions with it, or keep it: it is then made anew from their file, for an Estimate. For a presenter, the swap names the presenter's `item` and drops the voice that drove it.

### Say how a shot is made for somebody who has one photo

Few shops have a clip of each thing that a film shows. So a swap that takes a `clip`, and a `photo` that is a view of one, says in `make` how it is made from one photo of the product:

```yaml
  - id: clip-1
    takes: clip
    seconds: 2.6                     # what the film uses of it
    make:
      is: shot
      ask: What is seen while the voice says thing number 1? ...   # the question for `shows`
      shows: It stands alone, and the light slowly moves over it.  # what is seen when nobody says it. Leave it out when it differs for each product: then the person is asked
      scene: Evening. A dark, plain surface ... The upper third is almost black and empty.   # where it is, its light, and where the words of the film stand
      seconds: 5                     # a length that the model makes
```

| `is` | What is made | What it needs |
|---|---|---|
| `shot` | A first picture with the product of the photo, which the person picks, and the clip that starts on it | `ask`, `scene`, `seconds` |
| `speaker` | The words of another swap in a voice, spoken by an invented face, or by a Cast member with their **Consent** (`asset`) | `ask`, `shows`, `scene`, `says` (the swap with the words), `voice`. `set` gives plan fields that change with it |
| `still` | Nothing new: the first picture of the shot in `of`, or one frame of the person's own clip | `of` |
| `photo` | Nothing: the photo itself | |

The person's agent gives `make_from` beside `swap` in `plan` (`action: variants`), and each shot that has no answer is made:

```json
{"label": "boots", "make_from": "inbox/boots.jpg", "swap": {"clip-1": {"shows": "A thumb pulls the lace tight."}, "clip-2": "inbox/my-own.mp4", "name": "..."}}
```

`{"make": "inbox/other.jpg", "shows": "..."}` makes one shot from another photo. All of it stands in one **Estimate**, with the price of each shot in `shots`. The models, and the words that go with every request, are in `packs/films/make.yaml`.

- **A shot claims what it shows.** Write a default `shows` only for what is true of every product: it stands there, a hand takes it, light moves over it. Never turn the product round, because one photo does not say how its back looks. Where the shot shows water, weight or time, say in `ask` that the person confirms it.
- Say in `scene` where the picture stays calm, as our own shot does: the film's words stand there.

### Rules that `tools/validate.py` holds

- **Nothing of the example may stay.** The gate gives every swap an invented value and reads the whole film again. When a word of `example` or a file with `shows_example` is still there, the film fails and the place is named. So every line about the example brand needs its swap, also in `brief`, `post`, captions and transcripts. Write `brief` without the brand's name.
- Every place exists, and every `scene` text is found. Each `cost` is the true one.
- With every shot made from an invented photo, nothing of the example is left and `plan check` passes.
- Every file has its right checksum. A file ships when it is at most 1.5 MB and the whole folder at most 3 MB. A larger one is left out of the folder and has a `url` (public, `https`). It is fetched once, checked against the checksum and kept in `~/.local/share/openclips/films/`.
- Media are ours. Nothing of another brand, no web address or handle that `example` does not name, and no invented web address with another ending than `.example`: anybody can buy it later, and our film would send people there. Also no real person without a recorded yes (`invented: false` needs `consent`), and no name of a person, channel or company as the source of a style.

### Make the film so that it can be changed

A person opens the film in the preview right after it was brought in, clicks on words in the picture, and changes them without an agent. So the swap list and the beats name what they see:

- **Every line on the screen is a swap of its own** with `cost: free`: headline, facts, price, name, address, also a small label. Its `scene` and `text` are what the page looks for in the picture. What the voice says is a swap beside it and never the same one: it has a price, and it stands apart on the page.
- **Every colour that a scene takes from the Board is a swap too** (`accent`, `ink`, `paper`), and no other: a field that shows changes something. `tests/test_starter_films.py` holds this and the next two rules for every film.
- **Every screen that a viewer sees after another one is a beat of its own**, with one scene file. Each beat gets the buttons *Longer* and *Shorter*, so one scene with six lines one after the other has one pair for all of them.
- **A scene that never cuts names its screens.** One moving camera or one Three.js scene stays one beat, and the beat says which screens it holds. Each of them then has its fields, its buttons and its place in the film, as a beat has:

  ```json
  "screens": [{"id": "price", "rests": [16.6, 18], "shows": {"menu-price": [84, 610, 900, 120]}},
              {"id": "place", "rests": [19.2, 21], "shows": ["menu-address"]}]
  ```

  `rests` says from when to when the screen stands still, in seconds of the scene. *Longer* holds the scene, and the music with it, in the last frame of that rest, and *Shorter* passes the rest sooner. So name only the time in which nothing is on its way: a camera that drifts may go on, and a word that comes or goes may not. `shows` names the elements by their `id`. A list is enough for text of the page, because a click finds it. What the scene draws on a canvas cannot be found, so give each word, logo and photo its box while it rests: left, top, width and height in pixels of the film. The scene itself needs nothing for this: `kit/vendor/timeline.js` gives it another second, and it draws that one.
- **A scene ends at rest.** It is held at its end when a person makes it longer, so let nothing leave the picture there: the next scene brings its own. A slow move of the camera goes on in the next scene from where this one stopped.
- **A scene that draws its words on a canvas says where a brand goes.** `data-headline-font="Inter"` on the composition names the font of its headlines, which the type of the brand then replaces. An empty `<span data-logo-for="sign-name" data-ground="dark">` keeps the place of the logo (`dark`, `light` or `accent`): it holds an `<img>` instead of the name when the name is the one of the brand, and the scene draws it. Leave both out where the letters are the idea, as chalk is, and give the name a line of its own in the file.
- `ask` is read by the person beside the field. Write it for them, without `#rrggbb` or the name of a field.
- Keep every word in the Plan (widgets, captions, end card, `items`) or as plain text in a scene. Words inside a picture, a clip or a drawn outline cannot be swapped.
- Use `var(--accent)`, `var(--ink)` and `var(--paper)` in scenes, not fixed colours. The person's colours then arrive by themselves. For the accent over footage or on a dark ground take `var(--hi-dark, var(--accent))`: the same colour, made light enough to be read there.
- Show a photo in a box with `object-fit: cover` and `object-position: var(--focus-x, 50%) var(--focus-y, 50%)`, because theirs has another shape and its product another place. A camera that moves in on it has the same two as its `transform-origin`. Let text boxes wrap and shrink, because their words are longer. Fill each line with as many letters as its `most` allows and look at a still: no two lines may lie on each other.
- Hang what follows a voice on its words (`at_moment`, `during_selection`), not on seconds. A new voice-over then moves the pictures with it. A new line keeps the one mark that ours had by itself. For a text with several marks, say in `ask` which part of the text each of them belongs to. When several clips speak, each line carries its own marks and is a swap of its own (`items[guest-1].says`), with the transcript that reads its clip.
- A voice, a transcript and a generated shot stay items of the Plan with their takes. Then a changed line makes only itself again.
