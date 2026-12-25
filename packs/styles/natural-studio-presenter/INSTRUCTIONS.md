# Natural Studio Presenter Playbook

A calm, credible presenter talks straight to the lens from a real room lit by window daylight. This Style Pack implements `production_grammar: longform_presenter` (`realism_tier: documentary_studio`, `look.captions.ground: box`, `look.end_frame: kinetic_poster_close`, `defaults.presenter_layout: full-overlay`, `sound.sfx_policy: minimal`, `sound.native_audio: mute`).

- **Presenter Layouts & 4-Second Visual State Rule:** Default to **`full-overlay`** (full-bleed studio presenter with `z-index: 6` floating proof cards/diagrams) or **`behind-head`** (kinetic keywords behind the presenter via `adapters/matte.py` foreground luma masking), reserving `avatar-right` (~31% right card) for dense live software demos. Never hold one wide diagram or UI motionless for `> 4–5 s`—split long walkthroughs into `3–4 s` interactive micro-scenes (macro zooms, cursor clicks, live code/JSON responses, presenter cutbacks).
- **Ordinary Casting & Side-Lit Skin Probe (`hooks.md` Rule 7):** When no presenter is supplied, draw the recurring **Cast** `presenter-portrait` / `character` sheet and `16:9` studio still with `openclips-gpt-image-sunburst` (`gpt-image-2.6-sunburst` via `registry_proxy`, the `sheet.draw` default—or `openclips-nano-banana-pro` at `2K` when image-to-image optical/room anchoring from a real `16:9` creator frame is desired) to invent a 100% original ordinary person in a new lived-in office (boom mic below chin, mouth closed), driven by `openclips-voice` + full-timeline `tight_cut: true` + `openclips-avatar-6` (`2K`, `expressiveness: "less"`—never `openclips-omni-flash` for voice-track **Presenter Take**s; spoken-in-clip takes follow `packs/guides/direct.md` rule 8a). Light the first frame from camera-left with the far cheek ~1 stop darker and run a `3–4 s` skin probe at 1:1 before paying for the full take—flat, even front lighting turns animated skin plastic, while directional side daylight preserves natural texture. Integrate the Hook Thumbnail concept into `0.0–2.0 s` and close on `kinetic_poster_close`.

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`sheet_notes`, `edit.trims`, full-timeline `tight_cut`, numeric `spelled()`, Account `dialect`, the visual, speech and sound review in `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `16:9` long-form video (`long-episode`, `1920x1080` or `4K`) and paired thumbnails (`video-thumbnail`, `1280x720`): lessons/course modules (`3–15 min`), founder explainers/onboarding (`1–5 min`), and consulting deep-dives/VSLs (`4–12 min`). Default **Presenter Mode** is `virtual_figure` (lifelike generated **Cast** presenter never resembling a real person); real presenters use `real_person` with recorded **Consent**.

### Target Verticals & Use Cases

| Vertical | Typical Run | Proof that carries it | Hook kinds | Blueprint |
|---|---|---|---|---|
| YouTube educational & online courses | `8–15 min` chaptered lesson or `3–8 min` course module | Step-built diagram per stress word; worked example on stage; real `stat` | `thesis-promise`, `start-over-advice` | A, then C |
| B2B founder explainers & SaaS onboarding | `60–150 s` LinkedIn/site explainer; `2–5 min` onboarding | Product rebuilt as `scene` beats (1 cursor action/stress word); real customer metric | `mid-story-open`, `thesis-promise` | B, then C |
| Consulting deep-dives & product VSLs | `6–12 min` deep-dive or `4–8 min` VSL | Framework diagram; consented client proof sheets; offer `list` | `saying-unpacked`, `thesis-promise` | A / B (long), then C |

Use another Style Pack for vertical lamp-lit reels (`creator-talking-reel`), screen-led SaaS demos (`saas-product-demo`), dark documentary essays (`youtube-editorial`), faceless data charts (`data-news-breakdown`), bright vertical clinics (`light-editorial-brand`), or faceless stories (`faceless-story`).

## Narrative Blueprints

Complete the Creative Director Gate (`packs/guides/direct.md`) first, then pick **Route A** or **Route B**.

### Route A — Account-Supplied Real Studio Presenter & Cutaway Footage

- **Framing & Chapters:** Trim raw takes cleanly with `edit.trims: [{source, in_s, out_s}]` + full-timeline `tight_cut: true` (`pause_max_s: 0.45`), wire to `edit.presenter.source` + `speech` (`source`) across `3–8` chapters timed on the cut recording (`edit/recording-episode.json`; `>= 10 s`, `2.5 s` `title` opener except cold open `"opener": false`, `full` spans `<= 15 s`, `off` spans for cutaways/wide screens).
- **Voice-First Mix (`sound.native_audio: mute`, `sound.sfx_policy: minimal`):** Cutaways stay muted over a `low` bed (`music_cues`, `-18 dB` duck, `mix_automation`) when the primary reference has music, with appear/disappear SFX pairs on every graphic (**Sound** below). Optional zero-grain `edit.grade`.

### Route B — Account Photography (or Greenfield) -> Cast -> Picked Keyframes -> Presenter Take & Cutaways

1. **Cast Sheets (`cast` `action: draw`):** Build `presenter-portrait`, one window-lit `place` plate (matte pale wall, blinds/sheer curtains camera-left, shelving, pale wood, plant, one terracotta note; sheet-only exclusions in `sheet_notes`), and a `character` sheet for hands cutaways (`realism_tier: documentary_studio`).
2. **Picked 16:9 First Frame & Presenter Take (`pick: true`):** Draw one `16:9` still (`eyes 30–35%`, mouth closed, hands low, side window light from camera-left with far cheek ~1 stop darker). Pass the `3–4 s` skin probe before full generation (`openclips-avatar-6`: `1080p` uncropped, or `resolution: "2k"` whenever cropped/reframed into `avatar-right` or punch-ins; or `openclips-omnihuman`), driven by each segment’s `voice` + `tight_cut: true` + `speech` (`ref`).
   For `openclips-avatar-6` and `openclips-avatar-6-turbo`, split longer narration at sentence boundaries into **2–120 s** segments. Give each **Presenter Take** its own audio, keep the same approved portrait and voice, and check the cut between chapters by ear.
3. **Stage Scenes & Optional Cutaways:** Build keyword pairs, diagrams, rebuilt product UIs, and proof sheets as `$0` HyperFrames `scene` beats. For `3–6 s` desk/product cutaways (presenter `off`), generate multi-shot `video` takes (`openclips-video`) combining `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` with `audio_mode: "silent"`.
4. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Default to `1080p` for an uncropped **Presenter Take**. Use `720p` or `1080p` for final `openclips-video` cutaways. Reserve `480p` strictly for opt-in throwaway motion sketches (`1080p` generates fresh footage at full cost; see `packs/guides/direct.md` item 5). `render verify` audits eyes card-relative automatically on `avatar-right` in both `real_person` and `virtual_figure` modes.

### Blueprints

- **A. Chaptered Lesson (`8–12 min`; course module `3–8 min`, long refs `5.3` & `12.0` cpm, median `8.1 s` / `3.75 s`):** `0–5 s` `full` presenter mid-sentence (`<= 8` word thesis, caption by `0.5 s`, behind-head type) -> `5 s` `0.6 s` move into layout + thesis keyword pair (`"No *budget* needed"`, `3 s`) -> `8–14 s` payoff preview -> `14–20 s` `list` roadmap -> `20 s` Ch 1–4 (`90–150 s` each, `2.5 s` `title` opener; Name -> Diagram -> Rebuilt screen / `3–6 s` cutaway `off` -> `stat`/proof sheet; new visual every `6–8 s`, one `6–10 s` `full` span/chapter; `<= 1` soft mid-episode follow nudge `2.5–3 s` on stage) -> Final chapter `"Next steps"` (`30–45 s`, 3-point `list` + `6–10 s` `full` ask + `kinetic_poster_close` `3.5–4.0 s`).
- **B. Founder Explainer / Onboarding / VSL (`60–150 s`; VSL `4–8 min`):** `0–4 s` `full` mid-story/saying -> `4–12 s` problem keyword pair + real `stat` -> `12–50 s` rebuilt product scenes (cursor action every `5–7 s`) or step-built diagram -> `50–62 s` consented client proof sheet + metric -> `62–72 s` `full` takeaway + ask -> `kinetic_poster_close`. Three `>= 10 s` chapters (`"opener": false` for short explainer; title openers for `4–8 min` VSL).
- **C. Thumbnail Set (`video-thumbnail`, `1280x720`, `layout: "thumbnail-hero"`):** `1–3` panels testing angles (`"No *budget* needed"`, `"Stop *hiring* first"`, `"*Three* calls a week"`), presenter right half (`eyes 33–38%`, closed mouth/slight smile), plain pale wall left, `2–4` words (`<= 22` chars, `*stress*`), optional `1–2` word kicker (`<= 14` chars). Safe `x 64–1152, y 43–677`, clear length badge (`x >= 794, y >= 475`) & watch-later icons, capitals `>= 96 px`; inspect `168 px` & `120 px` previews.

## Hook & Structure

- **Frame 1 is the presenter mid-sentence** looking into the lens (`<= 8` words, first caption by `0.5 s`, first visual shift by `~5 s`). Open with one spoken stake and behind-head type—**never floating number cards beside the head**.
- Prefer `thesis-promise`, `start-over-advice`, `saying-unpacked`, `mid-story-open`.
- **Structure:** Cold open (`15–25 s`) -> Chapters (`85–90%`, Name -> Explain -> Show -> Prove) -> Recap + single ask (`30–45 s`, `full`) -> `kinetic_poster_close`.

## Visual & Composition

- **Framing (`1920x1080`):** Full-frame medium close-up centred, face `12–19%` width, eyes `30–35%` (inside `28–37%`; 3 refs sat too high at `22.9–26.2%`). In `avatar-right`, rounded right card at `~31%` width keeps eyes `28–37%` card-relative. Solid matte black/charcoal/mid-grey wardrobe (zero fine checks/houndstooth that shimmer). Visible mic stays below chin (mouth clear); calm chest-height hands. Cutaways (`3–6 s`, `off`) keep generated screens/pages dark, turned away, or soft unless composited with a live rebuilt interface (`direct.md` rule 8e).
- **Light (`documentary_studio`):** Soft window daylight from camera-left (far cheek ~1 stop darker), eye catchlights, open shadows, frame mean `85–140/255` (ref median `85.5`). **Zero glowing desk lamps, coloured LED strips, smeared bokeh, or smoothed skin.**
- **Palette & Type (`kit/fonts/` only):** `ink` `#18171a`, `paper` `#f4f1ec` (`15.9:1`), terracotta `accent` `#e07a4f` (`6.0:1` on `ink`; **never `accent` text on `paper`**, `2.6:1`—put an `accent` underline under `ink` text instead; patch `accent` >= `4.5:1` on `ink` for brand colour). Keyword pairs `Inter 700–800` `140–180 px` + `Baskervville italic` (`Cormorant Garamond italic` for Cyrillic); tabular numbers + `40–48 px` labels; min `32 px` (`youtube/video-1080p` `min_cap`); 2-line `56 px`/`30 px` name titles.
- **Stage Beats & Padding (`direct.md` rules 8c & 8f):** On `avatar-right`, keep left stage inside `x 96–1152 px, y 54–886 px` (right `40%` card, bottom `18%` captions); one idea per beat (`<= 3` text elements besides caption); **`>= 32 px` inner padding on every side** of cards, sheets, stickers, and pills so words never touch box edges; proof sheets use `paper` with `24 px` corners; rebuilt HTML screens show 1 cursor action per stress word. First frame always shows ground + heading; prefix timed `<video>` IDs with beat ID.
- **Reference-Matched Kinetic Zoom & Timeline Blur Rule (Mandatory):** Inspect a `10 fps` strip of the primary reference's text transitions—never use flat opacity fades or plain `24 px` vertical slides:
  - *Behind-head headlines:* word-by-word optical depth-zoom (`scale 0.65 -> 1.03 -> 1.00`, `blur 12px -> 0px`), continuous forward drift (`scale 1.00 -> 1.14`), kinetic zoom-blur/split-zoom exit.
  - *Floating cards/checklists:* spring-zoom (`scale 0.55 -> 1.04 -> 1.00`, `blur 6px -> 0px`), live interactive micro-motion, kinetic retract (`scale 1.00 -> 0.72`, `blur 0 -> 8px`).
  - **Timeline blur rule:** NEVER put `filter: "blur()"` on the same tween as an overshooting ease (`back.out`/`elastic.out`)—overshoot creates negative `blur(-px)` flicker; tween `filter` on a separate monotonic `power3.out`/`expo.out` tween while `scale` uses `back.out`.

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 9`, ref median `8.8`, `1.0–10.0 s`, mean `5.5 s`):** New visual every `6–8 s`, `full <= 15 s`, full-speaker `<= 60%`, framing moves `0.6 s` held `>= 4 s` (`card -> off` finishes cleanly before cutaways), hard cuts only (`transitions.default: hard-cut`). Trim pauses `> 0.45 s` (`pause_max_s`) via full-timeline `tight_cut: true`.
- **Captions (`enabled: true`, `ground: box`, `stress: accent`, `words_per_block: 5`, `lower-safe`):** `<= 34` chars/line, `<= 2` rows, above `y 972 px`. Set `captions.enabled: false` in **Manner** for YouTube-only lessons preferring native subtitles. Never duplicate stage text.
- **Sound (`sfx_policy: minimal`, `native_audio: mute`):** Voice first, `-18 dB` ducked `low` bed (`music_cues`) only when primary reference has music (`direct.md` rule 8g), mastered to `-14 LUFS` / `-1.5 dBTP`.
  - **Every graphic sounds IN and OUT:** Pair every behind-head zoom (`zoom-text-in/out-1`), card/callout (`reveal-in-1`/`dismiss-out-1`, `card-slide-1`/`card-out-1`), data pop (`data-pop-1`), and UI click (`click-1`, `scroll-1`, `sparkle-1`) with pleasant `-20 dBFS` Seed Audio 1.5 cues at **`gain_db: -4.0 to -7.5 dB`** (never buried at `-12 dB`). A list counts as one graphic (one in, one out). Quiet brands switch to soft real-material pairs (card set down/lifted, pencil glide, paper slide), not zero cues. `sfx_policy: minimal` prohibits hits on cuts. Run the visual, speech and sound review in `direct.md` rule 8b before human **Verdict**.

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Safe Zones:** `16:9` `1920x1080` (`x 96–1824, y 54–972`, clear scrub bar `y >= 990` & top-right info pill `x >= 1660, y <= 110`); thumbnails `1280x720`.
- **Consistent Room & Portrait Rules:** One `place` plate & picked first frame across episode; never pass a multi-panel `character` sheet straight into `presenter`; closed mouth unobstructed by mic/hands; no glowing lamps, LED strips, or smoothed skin; never `accent` text on `paper` (`2.6:1`).
- **Layouts & Closing:** Only `full-overlay`, `behind-head`, or `avatar-right` (zero tiny circles, blurred backgrounds, or webcam grids). Close on `kinetic_poster_close`—never flat black or rising promo sheet (`sheet: true`).
- **Truth & Real-Story Product Screens:** Prefer clean, zoomed real product captures/recordings animated in HyperFrames (or code-rebuilt UI strictly grounded in real supplied screens and verified data); keep generated AI desk screens dark/unreadable, ban invented placeholder dashboards/checkmarks/glassmorphism buzzword pills, and use real consented proof only (no invented testimonials, ratings, or guarantees). Never use retired `veo-3.1`.
