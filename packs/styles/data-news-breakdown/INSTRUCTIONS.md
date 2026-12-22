# Data & News Breakdown Playbook

A narrator explains one number or piece of news with nobody on camera. This Style Pack implements `production_grammar: explainer_ui` (`realism_tier: documentary_studio`, `look.captions.ground: box`, `look.end_frame: kinetic_poster_close`, `sound.sfx_policy: minimal`, `sound.native_audio: mute`). Open on the claim and its contradiction spoken and shown from frame 0 with no title block above it, put **one idea on every screen** with its keyword the largest thing in frame (`packs/guides/direct.md` rule 8f), animate living charts with **`kit/camera_rig.js`** and **Three.js 3D/2.5D motion charts** (`kit/vendor/three.min.js` + `three_scene_runtime.js`) across `canvas.visual_stage` (`[60, 180, 1020, 1540]` on `9:16`, zero frozen chart holds `> 2.5 s`), keep sourced units/period on every data frame, and close via **`kinetic_poster_close`** (never a corporate bullet sheet).

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`sheet_notes`, `edit.trims`, full-timeline `tight_cut`, numeric/currency/unit `spelled()`, Account `dialect`, the visual, speech and sound review in `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `30–50 s` vertical breakdowns (`short-edit`, `9:16`) and `6–10 min` deep dives (`long-episode`, `16:9`) on money, markets, rules, and records. **Put the viewer inside the number:** personal framing drove reach in our references (an age today vs 1983: `1.27M` views; a couple's two paychecks: `363,702` views; voiceless macro chart: `921` views)—name an age, paycheck, rent, or season, then show the number. Default **Presenter Mode** is `faceless_narrator` (one continuous `voice` take, no Presenter Take).

### Target Verticals & Use Cases

| Vertical | Typical Run | What carries it | Blueprint | Hook kind |
|---|---|---|---|---|
| Finance, investing, real estate & crypto | Salary/rent vs wages since 1990; asset drop | Line race (subject orange, benchmark slate), base-100 index when units differ, *"Not financial advice"* | A, B | `then-vs-now`, `versus-chart`, `shock-number` |
| Business news & market intelligence | 10-day index drop, rate decision, earnings miss | Index level + signed change + period; quote attribution; consequence hero figure | A, C | `shock-number`, `expert-claim` |
| Legal, tax & regulatory explainers | 3-step rule, income threshold, deadline | Step canvas (bars + value pills, worked example), *"General information, not legal or tax advice"* | B, C | `how-to-promise`, `shock-number` |
| Sports analytics & journalism | Player vs league, record growth, money trail | Ranked bars (subject orange, field slate), dated sourced timeline, reported attribution | A, C | `versus-chart`, `then-vs-now`, `expert-claim` |

Use another Style Pack for direct-to-camera creators (`creator-talking-reel`), non-data stories (`faceless-story`), software demos (`saas-product-demo`), or `16:9` presenters (`youtube-editorial`, `natural-studio-presenter`). For an **Account** wanting a light paper canvas, draw scenes on `paper` with `ink` words and patch `style.md` toward daylight; zones and chart rules stay identical.

## Narrative Blueprints

Verify every figure's publisher, units, period, and read date during the Creative Director Gate (`packs/guides/direct.md`), then pick **Route A** or **Route B**.

### Route A — Account-Supplied / Licensed Documentary Footage + Rebuilt Data Canvases

- **Footage Window & Canvases:** Trim licensed clips cleanly via `edit.trims: [{source, in_s, out_s}]`. Mount landscape footage inside a full-width `16:9` window (`1080x608 px`) under one supporting line (`edit.seam: ~0.59`, eyes cropped to `33–37%`—do not copy the reference's `44.2%`, credit in source line), alternating with `$0` HyperFrames data `scene` beats.
- **Voice-First Mix (`sound.native_audio: mute`, `sound.sfx_policy: minimal`):** Illustrative clips stay muted; enable `native_audio` per clip only for a licensed interview soundbite. Score via `music_cues` (`low`, `-18 dB` duck, `mix_automation`) when reference has music; cap SFX at `<= 1` cue per `3 s`. Optional zero-grain `edit.grade`.

### Route B — Verified Data + Cast Plates -> Scene Canvases & Optional Cutaways

1. **Cast & `$0` Scene Canvases:** Build cool low-key `place` plates (`realism_tier: documentary_studio`, sheet-only exclusions in `sheet_notes`). Draw every chart, hero figure, step canvas, and quote as HyperFrames/Three.js `scene` beats (`1080x1920` or `1920x1080`, first frame already visible; split canvases `> 10 s` via seamless continuations).
2. **Optional Illustration Cutaways (`4–6 s`, labelled `"Generated illustration"`):** Pick keyframes (`pick: true`) anchored by **Cast** `assets`, then generate `video` takes (`openclips-video`) combining `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` with `audio_mode: "silent"`.
3. **Voice, Captions & Resolution (`720p`/`1080p` vs `480p` sketch):** Continuous `voice` (`~2.3` words/s, calm correspondent) + `tight_cut: true` (`pause_max_s: 0.40`) + `speech` (`says` written naturally as `"$39.5 trillion"`, `"$2,690."`, `"14.9%"`—`spelled()` aligns numbers/currencies/units automatically). Default final generated `openclips-video` cutaways to `720p` or `1080p`; reserve `480p` strictly for opt-in motion sketches (`1080p` generates fresh footage; see `packs/guides/direct.md` item 5).

### Arcs

- **A. Chart Reveal (`35–45 s`, `9:16`, line-race ref `35.6 s`):** `0.0 s` claim + contradiction as the one large line on stage (spoken verbatim, personal terms, over chart state 1 + source line, zero pinned title above) -> `0–2.5 s` line steps down to supporting slot, two series drawing with end labels, ghost year rolling (`<= 5` text elements total) -> `2.5–20 s` two continuing `8–10 s` beats (constant draw rate, smooth axis rescale, `<= 2` event labels, something new every `4–6 s`) -> `20–28 s` crossover/turn at `~63–67%` (camera eases in, `1.5 s` hold, one `impact`, sentence ends on number) -> `28–33 s` cool `"Generated illustration"` photo -> `33–38 s` hero figure takeaway + ask -> `38–42 s` `kinetic_poster_close`.
- **B. Step Explainer (`40–50 s`, `9:16`, paycheck ref `49.2 s`):** `0.0 s` 2-line problem/payoff (payoff word in Baskervville italic orange) over 2 bars + value pills (`"Hers $4,200"`) + source/disclaimer (`4` text elements) -> `0–6 s` conflict -> `6–36 s` three `10 s` continuing step beats (step name in supporting line, no chips; bar fills, value pill updates, sentence ends on `"$2,690."`) -> `36–44 s` settled result + ask -> `44–48 s` `kinetic_poster_close`. Five continuing scene beats (`$0` video spend).
- **C. Chaptered Deep Dive (`6–10 min`, `long-episode`, `16:9`, broadcast ref `3.0` cpm, median `9.48 s`):** No `edit.presenter`; scenes own `1920x1080` minus bottom `18%` captions. Cold open (`0:00–0:20`, `"opener": false`, claim + contradiction + final chart state) -> Ch 1 What it measures (`~1 min`) -> Ch 2 History (`2–3 min`, `6–8 s` line-race phases + photo breathers) -> Ch 3 Drivers (`1.5–2 min`, ranked bars + quotes) -> Ch 4 Counter-reading (`~1 min`) -> Ch 5 Worked example + disclaimer + takeaway + `kinetic_poster_close`. Chapters 1–5 share `2.5 s` `title` opener; new visual every `7–8 s`. Pair `video-thumbnail` (`thumbnail-hero`: `2–4` word claim/figure left, cool photo right).

## Hook & Structure

- **Screen Simplicity (`direct.md` rule 8f):** Never stack `7–25` elements on one screen (header bar, tag pill, title, 2 cards, source, caption pill, wordmark). Hold every screen to `2–5` text elements with zero pinned top title so the core metric reads instantaneously on a phone.
- **Rules:** Frame 1 shows the claim + contradiction as the stage's one large line (`<= 10` words, sentence case, `<= 1` stressed word in Baskervville italic orange—never italicize numbers; balanced 2-line break on 4–5 words) over the first data state, spoken verbatim (captions hidden while stage shows spoken words). Something moves by `2.5 s`, first number spoken by `3 s`. Prefer `then-vs-now`, `shock-number`, `versus-chart`, `how-to-promise`, `expert-claim`.
- **Structure:** One question, one answer (`~67%` turn), one number per sentence, source named once in voice and always on screen, strongest counter-reading before takeaway, then `kinetic_poster_close`.

## Visual & Composition

- **Five Canvases:** (1) *Chart* (line race or ranked bars), (2) *Figure* (hero number + label + period), (3) *Steps* (updating bars + value pills), (4) *Claim* (unframed quote + attribution), (5) *Photograph* (`"Generated illustration"` cool low-key visual).
- **One Idea Per Screen (`direct.md` rule 8f):** `<= 3` text elements besides caption (`<= 5` for a 2-value comparison). Zero header bars, tag pills, card frames, or wordmarks (logo on closing frame only). Count text elements from frame strips and redesign if over limit.
- **Zones (`1080x1920`, shared safe `x 146–910 px`, `y 270–1250 px`):** Supporting line `y 290–480` (left `x 146`, changes with idea—never pinned; on photos over `85% -> 0%` top `ink` gradient ending by `y 620`); Stage `y 540–960` (`visual_stage` `[60, 180, 1020, 1540]` for Three.js 3D/2.5D motion charts); Source/disclaimer slot `y 975–1050` (keep all scene words `< 1050 px` to clear captions). On `16:9` (`x 96–1824, y 54–972`): supporting `x 96–1200, y 70–230`, stage `y 260–820`, source `y 830–870`, bottom `18%` captions (`<= 34` chars/line, `<= 2` rows).
- **Chart Mark Specs (at `1080` wide; scale `k = width / 1080`):**
  - Ground: `ink` with subtle `5% paper` radial center lift (zero grain/noise).
  - Lines: `6 px` round caps; subject in `accent` + `16 px / 35%` glow; benchmark in slate (`60% paper` in `ink`, no glow); `<= 2` series (more -> ranked bars or small multiples). End dots `22 px` + `6 px` ground ring; end labels `Inter 700/500` `36 px` `paper` beside `6 px` colour key bar (never colour the text; leader lines if converging).
  - Grid/Axis: `3–5` solid `2 px` lines (`10–14% paper`), `32 px` tabular ticks (`paper 62%`), ONE y-axis only (index to 100 if units differ; dashed strictly for `"projection"`).
  - Bars: `<= 64 px` thick from zero baseline, `12 px` rounded data ends, `6 px` gap, subject `accent` / rest slate.
  - Ghost counter: `Inter 800` `160–200 px` tabular (`14% paper`) behind upper left.
- **Figures, Pills & Quotes (`kit/fonts/` only):** Hero figure `Inter 800` `180–300 px` in `accent` (`70%` unit on baseline); signed changes use true minus (`−16.2%`) + `▲/▼` in `paper` (orange = subject, never red/green). Supporting/step line `Inter 600–700` `42 px` (`56–64 px` for hook); value pills `34 px` (`12% paper` plate or `accent` with `ink` text, `12 px` corners, `>= 32 px` padding); quotes `Baskervville italic` `52–58 px` (`<= 6` lines, attribution `34 px` `paper 62%`: name, role, outlet, date); min size `32 px`.
- **Palette & Light:** Chart luminance `~25/255`, photos `45–110/255` (check at half phone brightness). `ink` fills `>= 75%` of chart frames; `accent` orange marks subject ONLY (`8.2:1` on `ink`, `2.0:1` on `paper`—**never orange on `paper`**). EffectCraft brightens accents below `0.55` luminance (`0.40` here), so lift accent or render in HyperFrames when caption orange must match stage orange.
- **Beats & Static:** On `9:16`, use `scene` beats only—avoid built-in `hook`/`title`/`stat`/`list`/`text`/`screen`/`cards`. Static posts use `carousel-slide`, `quote-card`, or `over-picture`.

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 3`, `3.0–10.0 s`, mean `6.5 s`):** New canvas every `15–20 s` (refs `2.3–3.0` cpm, median shots `6.83–9.48 s`), photos `4–6 s`, new event inside a canvas every `4–6 s`, captions `~1/s`.
- **Living Camera World (`kit/camera_rig.js`, `direct.md` rule 8f):** Connect stations inside one camera world—push in to the number, morph number into bar, depth-push into next chart, whip only after departing words fade (never sideways card slides). Turn on `edit.motion_blur` when the camera whips or dives, and put every number that must be read on a layer outside the camera world, since a mark inside it does not keep it sharp. Between two canvases that share a bar, let it make the cut with one `carry` from `edit.joins`: draw the bar at the same box in both, and fade the words near it first. Never use `page` here, because it is a sideways slide. Hard cuts between scenes (`transitions.default: hard-cut`). Inside canvases: constant draw rate, `0.6–1.0 s` tabular count-up, `0.5–0.7 s` bar ease-out, `12 px / 0.3 s` label rise, `0.8 s` smooth axis rescale, `3–5%` photo push. Trim pauses `> 0.40 s` (`pause_max_s`) via full-timeline `tight_cut: true` (keeping one short beat after key numbers).
- **Captions (`ground: box`, `stress: accent`, `words_per_block: 3`, `<= 20` chars, `seam-or-lower-safe`):** End sentences on the key number; mark ONLY the spoken keyword `*word*` in `says` so the hero term stands out clearly. Hide captions whenever the stage already shows spoken words. Never copy refs that dropped captions to `81%` or sources to `90%`.
- **Sound (`sfx_policy: minimal`, `native_audio: mute`):** Calm authoritative correspondent voice first. When primary reference has music (`direct.md` rule 8g), run a `low` restrained pulse (`music_cues`, `duck_db: -18`, no drums before turn, no vocals, `mix_automation` on emphasis). Sparse real-material SFX (`<= 1` cue per `3 s`: pencil glide, card set down, soft wooden knock; `riser` + `impact` on `~67%` crossover; interface cues only if reference uses them). Land each one with `hit_at` on the frame where the number or the bar stops. Master `-14 LUFS` / `-1.5 dBTP`; run the visual, speech and sound review in `direct.md` rule 8b.

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Safe Zones:** `9:16` (`1080x1920`, words `x 146–910 px`, `y 270–1250 px`, scene words `< 1050 px`); `16:9` (`1920x1080`) for `long-episode`.
- **Data Integrity & Attribution:** Every figure names its publisher, units, period, read date, and nominal vs inflation-adjusted year; bars start at zero; one y-axis per chart; label log scales and projections explicitly; distinguish `%` change vs percentage points; carry financial/legal/tax disclaimers on every actionable frame; attribute reported claims and allegations accurately.
- **No Fake Evidence or Scraped Graphics:** Never generate likenesses/voices of real people or synthetic archival charts/documents/screenshots; rebuild all charts from verified numbers; mark generated photos `"Generated illustration"`; zero fake platform buttons (`Following`/save) or scrolling tickers.
- **Closing & Framing:** Close cleanly via `kinetic_poster_close` (never flat black or rising corporate sheet); zero tiny circles, blurred backgrounds, or side-by-side grids; never orange text on `paper`. Never use retired `veo-3.1`.
