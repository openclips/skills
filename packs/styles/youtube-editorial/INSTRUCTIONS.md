# YouTube Editorial Playbook

A real presenter takes the viewer through one case, decision, or investigative claim from a dark, quiet documentary studio. This Style Pack implements `production_grammar: longform_presenter` (`realism_tier: documentary_studio`, `look.captions.ground: box`, `look.end_frame: kinetic_poster_close`, `defaults.presenter_layout: full-overlay`, `sound.sfx_policy: minimal`, `sound.native_audio: mute`, `captions.enabled: false` by default for YouTube).

- **Layouts, Camera Rig & Expressive Documentary Craft:** Default to **`full-overlay`** or **`behind-head`** (`adapters/matte.py` foreground luma depth sandwich tucking oversized background display headlines/numerals slightly behind head/shoulders—never awkward floating side boxes), reserving `avatar-right` (~31% right card) for wide UI walkthroughs. Integrate the **Hook Thumbnail** tension visual into `0.0–2.0 s`, narrate with brisk expressive **`openclips-voice`** (`165–180 WPM`, natural breaths) over an audible investigative score when the primary reference carries one (`openclips-music`, onset-verified, `-12` to `-14 dB` or `-18 dB` on quiet essays; `packs/guides/direct.md` rule 8g), animate chapters with **`kit/camera_rig.js`** (`OpenClipsCameraRig`: true logarithmic Van Wijk–Nuij zoom `0.40× ↔ 2.30×`, C1 spline velocity, 3D banking, velocity-coupled directional motion blur on whips, visual beat every `1.2–2.2 s`), and close on a balanced zero-orphan **`kinetic_poster_close`**.

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`sheet_notes`, `edit.trims`, full-timeline `tight_cut`, numeric `spelled()`, Account `dialect`, the visual, speech and sound review in `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `16:9` long-form video (`long-episode`, `1920x1080` or `4K`) and paired thumbnails (`video-thumbnail`, `1280x720`): video essays/mini-docs (`10–20 min`), business/brand case studies (`6–15 min`), and investigative explainers (`5–10 min`). Core pattern: **one claim, one piece of visible proof** (licensed archive, evidence print, qualified figure, timeline, or rebuilt screen). Default **Presenter Mode** is `real_person` (recorded **Consent** required).

### Target Verticals & Use Cases

| Vertical | Typical Run | Proof that carries it | Hook kinds | Blueprint |
|---|---|---|---|---|
| Video essays & mini-documentaries | `12–18 min` essay on one decision, era, or idea | Licensed archival dossier stills/footage; year timeline; qualified figures | `how-did-it-happen`, `myth-correction` | A, then C |
| Tech, business & brand case studies | `6–12 min` company/campaign case; `5–8 min` breakdown | Rebuilt product in code; qualified figures (*"Reportedly"*, *"Company figure"*); evidence prints | `either-or-question`, `visual-payoff-preview` | B (A if long), then C |
| Investigative explainers & creator docs | `5–10 min` investigation of one claim, rule, or myth | Evidence prints with `accent` ring + arrow; dated sourced timeline; record vs myth | `myth-correction`, `how-did-it-happen`, `visual-payoff-preview` | B, then C |

Use another Style Pack for sunlit teaching studios (`natural-studio-presenter`), faceless data charts (`data-news-breakdown`), software-only demos (`saas-product-demo`), faceless stories (`faceless-story`), or vertical talking reels (`creator-talking-reel`).

## Narrative Blueprints

Verify every archival licence (archive name + year) and figure publisher during the Creative Director Gate (`packs/guides/direct.md`), then pick **Route A** or **Route B**.

### Route A — Account-Supplied Real Presenter & Licensed Archival Footage (Preferred)

- **Tightened Presenter & Licensed Archive:** Trim via declarative `edit.trims: [{source, in_s, out_s}]` + full-timeline `tight_cut: true` (`pause_max_s: 0.35`) and wire to `edit.presenter.source` + `speech` (`source`) across `3–8` chapters timed on the cut recording (`edit/recording-episode.json`; `>= 10 s`, `2.5 s` `title` opener except cold open `"opener": false`, `full <= 15 s`, `off` for archival montages/wide scenes). Never generate synthetic archival footage of real events.
- **Voice-First Mix (`sound.native_audio: mute`, `sound.sfx_policy: minimal`):** Cutaway/montage stems stay muted (enable `native_audio` per visual only for a licensed archival soundbite) over a restrained `low` bed (`music_cues`, `-18 dB` duck, `mix_automation`) when the primary reference has music, with appear/disappear SFX pairs on every graphic (**Sound** below). Optional zero-grain `edit.grade`.

### Route B — Account Photography (or Greenfield) -> Cast -> Picked Keyframes -> Presenter Take & Cutaways

1. **Cast Sheets (`cast` `action: draw`):** Build one dark petrol-teal/charcoal `place` plate (oiled-wood desk, brass/stone accent, soft wall light pool, zero glowing lamps/LED strips; sheet-only exclusions in `sheet_notes`), a consented `presenter-portrait`, and a `character` sheet for hands cutaways (`realism_tier: documentary_studio`).
2. **Picked 16:9 First Frame & Presenter Take (`pick: true`):** Side-lit from camera-left with far cheek ~1 stop darker (`eyes 30–35%`, mouth closed); pass the `3–4 s` skin probe (`packs/guides/hooks.md` item 7) before full take. Record each segment with the same `voice` + `tight_cut: true` + `presenter` (`openclips-avatar-6`: `1080p` uncropped, or `resolution: "2k"` whenever reframed/cropped into `avatar-right`/punch-ins, calm `motion_prompt`) + `speech` (`ref`).
   For `openclips-avatar-6` and `openclips-avatar-6-turbo`, split longer narration at sentence boundaries into **2–120 s** segments. Give each **Presenter Take** its own audio, keep the same approved portrait and voice, and check the cut between chapters by ear.
3. **Editorial Scenes & Non-Archival Cutaways:** Build all 8 editorial stage beats as `$0` HyperFrames scenes. For `4–6 s` non-archival atmospheric cutaways (`off`), generate multi-shot `video` takes (`openclips-video`) combining `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` with `audio_mode: "silent"`.
4. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Default to `1080p` for an uncropped **Presenter Take**. Use `720p` or `1080p` for final `openclips-video` cutaways. Reserve `480p` strictly for opt-in throwaway motion sketches (`1080p` generates fresh footage at full cost; see `packs/guides/direct.md` item 5).

### Blueprints

- **A. Chaptered Case Study (`12–18 min`, economics ref `38.7` cpm, median `1.0 s`):** `0–9 s` (`off`) archival stakes montage (strongest still pushing in at `0.0 s`, cut at `2.0 s`, 3–4 stills/clips at `1.2–1.8 s`, spoken hook `<= 12` words) -> `9–13 s` (`off`) file title sequence -> `13–30 s` `0.6 s` move into card + promise + `list` roadmap -> Ch 2–5 (`2–4 min` each, `2.5 s` `title` opener: claim `4–6 s` -> dossier/evidence/figure `4–6 s` -> `12–25 s` archival montage `off` -> one `6–8 s` `full` sharpest line; visual change every `2–6 s`; `~67%` turn on timeline playhead + `impact` + `1.5 s` hold; `<= 1` soft subscribe nudge after Ch 3) -> Final chapter (`60–90 s`, rule + `<= 3` takeaways `list` + `6–8 s` `full` conclusion/ask + `kinetic_poster_close`).
- **B. Investigative Explainer / Brand Case (`5–8 min`, doc-tutorial ref `14.0` cpm, median `2.6 s`, first cut `1.0 s`):** `0–4 s` `full` presenter mid-sentence (`<= 12` words) -> `4–8 s` (`off`) evidence print payoff preview (ring draws on stress word, cut at `~6 s`) -> `8–12 s` file title -> `12 s` card + qualified figure (`5 s`) + `list` roadmap (`5 s`) -> Ch 2–4 (`60–120 s` each: numbered point `4–5 s` -> dossier/timeline/rebuilt screen `5–7 s`/action -> `6–8 s` `full` meaning) -> `~67%` turn -> Final chapter (`30–45 s`, `full` takeaway + ask + `kinetic_poster_close`). For `60–120 s` muted social cuts, keep cold open + 1 chapter and enable captions.
- **C. Thumbnail Set (`video-thumbnail`, `1280x720`, `layout: "thumbnail-hero"`):** `1–3` panels testing angles (`"One *mistake*"`, sourced number, `"They got it *wrong*"`), lit presenter (or non-document evidence object) right half (`eyes 33–38%`, intent expression, closed mouth), dark left half with `2–4` words (`<= 22` chars, `*stress*` italic vermilion, never repeating video title; omit kicker unless 1 word earns it). Safe `x 64–1152, y 43–677`, clear length badge (`x >= 794, y >= 475`) & watch-later (`x >= 1158, y <= 209`), capitals `>= 96 px`; inspect `168 px`/`120 px`.

## Hook & Structure

- **Frame 1 shows strongest evidence or presenter mid-sentence**, speaking from frame 1—never an offer, sponsor read, logo sting, or greeting (do not copy the economics ref's `6.7 s` opening course offer). Hook `<= 12` words (`hooks.max_words`, finished by `~4 s`), first visual change `~2 s` (ref median `2.1 s`), title sequence by `~12 s`, thumbnail question named inside `30 s`.
- Prefer `how-did-it-happen`, `either-or-question`, `myth-correction`, `visual-payoff-preview`.
- **Structure:** One question -> Chapters opening/closing mini-loops with visible proof per claim (source spoken once + credited on screen) -> `~67%` turn -> Strongest counter-reading -> Lesson + single ask -> `kinetic_poster_close`.

## Visual & Composition

- **Framing & Light (`1920x1080`, `documentary_studio`):** Full-frame centred medium shot (`face ~10%` width, `eyes 30–35%`—both long refs sat too high at `23.9%`/`26.8%`). Boom mic enters camera-right below chin (mouth clear); solid matte black/charcoal/deep-green top (no logos/caps). One petrol-teal/charcoal wall + oiled-wood desk + brass/stone accent; soft 45° camera-left key + subtle wall light pool; moderate aperture; **zero glowing lamps or LED strips** (2026-11-28 Verdict); check stills at half phone brightness. Cutaways (`4–6 s`, `off`) keep screens/pages dark/turned/soft unless composited with a live rebuilt interface (`direct.md` rule 8e).
- **Palette (`kit/fonts/` only):** `ink` `#0f1517` petrol graphite, `paper` `#f2eee4` archival cream (`15.9:1`), vermilion `accent` `#f0503c` editor's mark ONLY (`5.2:1` on `ink`, `3.1:1` on `paper`—**never `accent` text on `paper`**; `3:1` strokes/rings over prints are fine). Keep red out of generated imagery so vermilion always reads as editorial annotation.
- **Eight Editorial Stage Beats (`x 96–1152, y 54–886` with card; `x 96–1824` `off`; reserve bottom `18%`; `<= 3` text elements besides caption per `direct.md` rule 8f; min `44 px` = `32 px` capitals; `>= 32 px` padding inside bars/cards/pills; first frame never empty):**
  1. *File title sequence (`4 s`, `off`):* `2 px` mid-height hairline (`40% paper`), `80–150` dots/dashes (`4–10 px`, ~10% `accent`) converging into left-third ring (`1.6–2.0 s`), four `48 px` corner brackets (`50% paper`), top-left `44 px` file label after `12 px` `accent` dot, right-half `88–112 px` `Inter 700` title (2-line balanced break, 1 `*word*` Baskervville italic `accent`); zero timecode.
  2. *Archival dossier (`4–6 s`):* Licensed photo in `ink->paper` petrol duotone (`3–5%` push), 2-line name title (`56 px` `ink` on wiping `accent` bar + `44 px` `paper` role/place/year, clear of faces), lower-left archive + year credit.
  3. *Evidence print (`4–6 s`):* `16 px` `paper` border, `1.5–2.5°` tilt, soft shadow, `64 px` `<= 8`-word heading, concentric `4 px`/`2 px` `accent` ring + `6 px` hand-drawn arrow drawing on stress word, credit below.
  4. *Qualified figure (`4–6 s`):* `180–240 px` tabular `Inter 800` count-up (`70%` unit), `3°`-tilted `44 px` `paper` qualifier sticker (`"Reportedly"`/`"Estimated"`/`"Company figure"`—required for any non-audited figure; counts toward 3-element limit), `8 px` `accent` underline, publisher + date credit.
  5. *Year timeline (`4–8 s`):* `y 800–850 px` `2 px` `paper` ruler (`40%`), year ticks + `44 px` decade labels, `accent` playhead (`4 px` + `16 px` dot) moving on stress word, `<= 2` events.
  6. *Numbered point (`4–5 s`):* Top-left `280–340 px` `Inter 800` numeral (`90% paper`) over `72–88 px` `<= 6`-word point (`"Trust beats *reach*."`).
  7. *Archival montage (`12–25 s`, `off`):* `6–20` licensed stills/clips at `1.0–2.0 s` hard cuts (B&W takes duotone, colour stays colour), persistent lower-left credit, beat-prefixed `<video>` IDs.
  8. *Rebuilt screen (`5–7 s`/action):* HTML UI in `24 px`-corner window (`1 px` `12%` hairline), 1 cursor action/stress word, sentence case, ranked lists as bars, `<= 1` `accent` element (`off` for wide screens).
- **Type & Layouts:** `Inter 500–800` + `Baskervville italic` (`Cormorant Garamond italic` Cyrillic); tabular figures replace typewriter faces. Built-in `title` (`2.5 s` chapter opener), `stat`, `list`, `cards` sit cleanly on `ink`; close on `kinetic_poster_close` (final chapter only).

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 22`, ref median `38.7/16/14/28`, `0.6–8.0 s`, mean `4.3 s`):** Stage beats `4–6 s`, archival montage `1.0–2.0 s`, `full` `6–8 s` (`<= 15 s`, `<= 60%`), framing moves `0.6 s` held `>= 4 s`, hard cuts only (`transitions.default: hard-cut`). Enable `tight_cut: true` (`pause_max_s: 0.35`) on voice-only / presenter-off spans BEFORE lip-sync generation; under a continuous on-camera presenter take allow natural pauses up to `~0.9 s`, and plan `2` presenter takes when needed to pick the calmer documentary delivery.
- **Scene Motion:** Still push `3–5%`, print drop `0.4 s`, ring `0.5 s`, arrow `0.4 s`, label bar wipe `0.3 s` (`~30 chars/s`), figure count-up `0.8 s` + `0.3 s` rule, playhead `0.6 s`, heading rise `32 px / 0.5 s`; zero bounce, spin, shake, or grain. Audit dense `2–4 fps` strips across every pan and closing cut for zero vanishing elements or frozen avatar frames.
- **Captions (`enabled: false` default; `true` for muted LinkedIn/web):** When on: `4` words/block, `<= 34` chars/line, `<= 2` rows, `paper` on `ink` box + `accent` chip, above `y 972 px`, never duplicating stage text.
- **Sound (`sfx_policy: minimal`, `native_audio: mute`):** Voice first, `-18 dB` (or `-12` to `-14 dB` on high-energy investigative cuts) onset-verified bed (`music_cues`, lifting `8–10 s` at `~67%` turn via `mix_automation`) only when primary reference has music (`direct.md` rule 8g).
  - **Every graphic sounds IN and OUT:** Pair every appear/disappear transition (`reveal-in-1`↔`dismiss-out-1`, `card-slide-1`↔`card-out-1`, `zoom-text-in-1`↔`zoom-text-out-1`, `data-pop-1`, `whip-1/2`, `zoom-in/out-1`, `page-flip-1`, `pencil-glide-1`, `sub-reveal-1`, `sparkle-1`; mint missing cues permanently via `tools/sfx_library.py add`). Quiet brands change to soft real-material pairs, not zero cues. A list = 1 graphic in + 1 out.
  - **Audible Gain Calibration:** Mix primary appear/disappear/whip hits at **`gain_db: -3.5 to -7.0 dB`** (secondary ticks `-7.5 to -9.0 dB`) on `-20 dBFS` kit WAVs—NEVER `-11` to `-14 dB` (buried under ducking!). `sfx_policy: minimal` forbids sounds on montage cuts (`<= 1` non-graphic cue per `3 s`). Master `-14 LUFS` / `-1.5 dBTP`; run the visual, speech and sound review in `direct.md` rule 8b.

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Safe Zones:** `16:9` `1920x1080` (`x 96–1824, y 54–972`, `x 96–1152, y <= 886` with card, clear scrub bar & top-right info pill); thumbnails `1280x720`.
- **Archive & Editorial Integrity:** Archive comes ONLY from owned/licensed sources credited with archive + year—never generate synthetic archival photos, footage, documents, or likenesses/voices of real historical/living figures (except consented presenter). Every figure cites publisher + date; non-audited figures carry a qualifier sticker; zero pre-hook offers/sponsors or invented social proof.
- **Framing, Contrast & Closing:** Never `accent` text on `paper` (`3.1:1`); no glowing lamps/LED strips, split-screen stacks, blurred pillarbox backgrounds, tiny circles, or screenshots; close on `kinetic_poster_close` (never flat black or rising promo sheet `sheet: true`). Never use retired `veo-3.1`.
