# SaaS Product Demo Playbook

A real presenter in a low-key studio and the product—rebuilt in code from real screens—take turns or share a split frame. This Style Pack implements `production_grammar: explainer_ui` (`realism_tier: documentary_studio`, `look.captions.ground: box`, `look.end_frame: sheet`, `sound.sfx_policy: kit_allowed`, `sound.native_audio: mute`).

- **Pre-Flight Asset Intake Gate:** ALWAYS request real product screenshots, screen recordings, exact workflow steps, and actual product outputs before designing scenes—ground every rebuilt HTML UI in the real product (never ship generic dark-purple mockups).
- **Real-Result Payoff Rule:** Whenever a demo shows an input brief or price/estimate screen, immediately play or display the **actual finished output result** right after approval/generation.
- **Bounded SFX Hygiene:** Cap every action SFX (`end_s`/`max_duration_s` + `0.04 s` fade-out) strictly to its exact visual action—never let a typing sound bleed past the last character or across a cut.
- **One Idea Per Screen (`direct.md` rule 8f):** Open Frame 0 with an immediate cold-feed visual hook (`packs/guides/hooks.md`), execute ONE clear UI action per spoken stress word, prove one real result inside `35 s`, and close cleanly on the rising `end_card` (`look.end_frame: sheet`, or `kinetic_poster_close` when requested). On `16:9` walkthroughs, choose `full-overlay` or `avatar-right` by screen density.

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`cast keep`, `sheet_notes`, `edit.trims`, full-timeline `tight_cut`, numeric `spelled()`, Account `dialect`, `tools/critic.py --mode visual|speech|sound`), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `25–35 s` vertical software demos/ads (`short-edit`, `9:16`) and `3–6 min` walkthroughs (`long-episode`, `16:9`) where a real person shows the product solving one problem. Default **Presenter Mode** is `real_person` (recorded **Consent** required). Every product screen is rebuilt in code as a HyperFrames `scene` beat; generated frames show only the studio set and desk details.

### Target Verticals & Use Cases

| Vertical | Typical Run | Proof that carries it | Hook kind |
|---|---|---|---|
| SaaS & B2B software | Before/after workflow (`25–35 s`) or `3–6 min` walkthrough | Rebuilt screen acting on stress word; one real metric (`stat` beat) | `workflow-pain`, `live-feature-reveal` |
| AI tools & automation | Prompt typed -> outputs arriving, or node workflow end-to-end | Live caret typing -> **Account**'s real outputs filling stage; real output count | `concrete-result`, `live-feature-reveal` |
| Fintech & developer tools | Payment, FX comparison, deploy, or API call in fewer steps | Rebuilt flow flipping to done; code in Inter tabular (`<= 6` short lines) | `workflow-pain`, `tier-ranking` |
| Mobile & web apps | "Three taps to..." or 3 ways to do one task, ranked | Phone-scale rebuilt UI, soft touch ring cursor, `1 s` result hold | `tier-ranking`, `concrete-result` |

Use another Style Pack for speaker-only reels (`creator-talking-reel`), handheld phone product demos (`ugc-handheld-phone`), tabletop physical product ads (`product-commercial`), faceless stories (`faceless-story`), bright daylit studio teaching (`natural-studio-presenter`), or `16:9` documentaries (`youtube-editorial`).

## Narrative Blueprints

Complete the Creative Director Gate (`packs/guides/direct.md`) first, then pick **Route A** or **Route B**. Always generate `voice`, **Presenter Take**, and `speech` first so every HTML `scene` animation lands on its exact stress-word timestamp (`spelled()` aligns numbers/currencies/units natively).

### Route A — Account-Supplied Real Presenter & Studio Footage + Rebuilt HTML UI Scenes

- **Framing & Timing:** Trim clips cleanly via `edit.trims: [{source, in_s, out_s}]` (or `in_s` locked to `start`) and full-timeline `tight_cut: true` (`pause_max_s: 0.22`). Frame presenter once at `face ~27%` width, `eyes 29–31%` height so the same recording serves full-frame and `split-top`. Feed audio to `speech` (`says`) so cursor presses, tile reveals, and counters lock to stress words.
- **Voice + Action Sounds (`sound.native_audio: mute`, `sound.sfx_policy: kit_allowed`):** Desk B-roll stays muted so voice and one real-material action sound per UI event lead (**Sound** below), over a `medium` bed (`music_cues`, `-16 dB` duck, `mix_automation`) when the primary reference has music. Optional zero-grain `edit.grade`.

### Route B — Account Screens & Photos -> Cast -> Picked Keyframes -> Presenter Take & Rebuilt UI

1. **Studio Cast Sheets (`cast` `action: keep` / `draw`):** Keep exact product screens, icons, real output assets, and logo via `cast` `action: keep`. Build one low-key studio `place` plate (dark textured wall, circular violet practical behind off-center, warm high camera-left key; sheet-only exclusions in `sheet_notes`) and a consented `presenter-portrait` (`realism_tier: documentary_studio`).
2. **Picked First Frame & Presenter Take (`pick: true`):** Frame presenter seated (`face ~27%`, `eyes 29–31%`, mouth closed), side-lit with far cheek ~1 stop darker, and pass the `3–4 s` skin probe (`packs/guides/hooks.md` item 7) before full generation. Record continuous `voice` + `tight_cut: true` + `presenter` (`heygen-avatar-6`: `1080p` uncropped, or `resolution: "2k"` whenever cropped/reframed; or `openclips-omnihuman`) + `speech` (`says`).
3. **Rebuilt UI Scenes & Optional Desk Cutaways:** Build all software screens as `$0` HyperFrames `scene` beats. For `1.5–2.5 s` desk cutaways, combine opening `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` with `audio_mode: "silent"`.
4. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Keep HeyGen **Presenter Take**s at `1080p`; default final `seedance-2.5` (`openclips-video`) cutaways to `720p` or `1080p`; reserve `480p` strictly for opt-in throwaway motion sketches (`1080p` generates fresh footage at full cost; see `packs/guides/direct.md` item 5).

### Blueprints

- **A. Tier Ranking (`25–30 s`, `9:16`, tier-ranking ref `27.6 s`, change every `3.1–4.6 s`, median `3.87 s`):** Rank three ways to do one task (*Bad* = old manual way, *Good* = workaround, *Great* = **Account**'s product where it truly wins; never rival brands). `0.0 s` split (`edit.seam: 0.44`, presenter top 44%, 3 blurred tiles below, question on seam `"For *weekly* reports?"`) -> `0.4–2.6 s` tiles sharpen one by one on spoken words (`"Great"` turns `accent`) -> `3–22 s` 4–5 use cases every `3.1–4.6 s` -> `22–26 s` cursor presses rebuilt CTA button on stress word -> rising `end_card` (`4 s`). Wire as one `0–26 s` `scene` beat with muted presenter `<video>` (beat-prefixed ID) cropped to top `44%`.
- **B. Prompt to Payoff (`25–31 s`, `9:16`, 7 changes / `13.5` cpm):** `0–3 s` full presenter (`<= 8` word promise with stressed real number, cut at `3.0 s`) -> `3–7 s` full-frame UI scene (`0.8 s` push-in to input, live caret typing + bounded writing SFX, cursor clicks Send on stress word) -> `7–11 s` real **Account** outputs fill grid + tabular counter -> `11–15 s` split presenter + `stat` beat (`room` placement) -> `15–19 s` full-frame export/share action -> `19–23 s` after-state held -> `23–27 s` full presenter payoff + ask -> rising `end_card`.
- **C. Chaptered Walkthrough (`3–6 min`, `long-episode`, `16:9`):** Presenter in `avatar-right` (~31% right card; `1920x1080` scenes reserve right `40%` card & bottom `18%` captions; `full` for cold open & ask, `off` for wide canvases). Chapters (`>= 10 s`, consistent opener except cold open `"opener": false`): (1) Cold open (`15–25 s`, result first), (2) Old way (`30–45 s`), (3) 3 feature chapters (`45–75 s` each, cursor action/zoom every `4–7 s` + `stat`/`list`), (4) Results (`30–45 s`), (5) Next steps (`20–30 s`) + rising `end_card` on final chapter only. Keep `full <= 15 s`, `<= 60%` full-speaker, new visual every `7–8 s`, `<= 34` chars/line captions, `0.6 s` framing moves.

## Hook & Structure

- **Frame 1 is presenter mid-sentence or product already working**—never a logo sting, black frame, greeting, or price first. Hook readable by `0.5 s` (`<= 8` words, one stressed word), product/result shown and first change by `~3 s` (refs: `3.13 s`, `3.34 s`). Open a loop (unrevealed tiles, question, real number).
- Prefer `tier-ranking`, `concrete-result`, `live-feature-reveal`, `workflow-pain`.
- **Structure:** Hook (`0–3 s`) -> Product working (`~60%`) -> Proof beat -> Cursor presses rebuilt CTA button on stress word (`4–5 s`) -> rising `end_card`.

## Visual & Composition

- **Three `9:16` Layouts (`1080x1920`, hold each framing `>= 4 s`):** (1) *Full-frame presenter* (`face ~27%`, `eyes 29–31%`, chest caption); (2) *Split (`44%` / `y 845 px`)* same take masked top `44%` so chin clears seam and presenter never jumps, stage below never empty `> 1 s`; (3) *Full-frame product scene* (cursor & active region inside shared safe `x 146–910 px, y 270–1250 px`).
- **Set, Light & Desk Details (`documentary_studio`):** Dark textured wall, circular violet practical behind off-center (rims far shoulder/wall ONLY—never the face), warm high camera-left key (frame mean `83–119/255`), plain mid-tone top + collar mic. For Route B desk/hands B-roll, bind the presenter's Cast portrait (or a hands-and-sleeve detail sheet) in `assets` so hands match the presenter. Generated desk close-ups (`1.5–2.5 s`) keep screens/pages dark/turned/soft—**EXCEPT a monitor the hook is about (`direct.md` rule 8e):** never leave dull static wallpaper on a hero monitor; composite the live rebuilt UI onto the tracked monitor (address typing letter by letter on key sounds, Enter loads page, cut full screen).
- **Rebuilt Product Scene Craft (`direct.md` rule 8f):** Never stack 3-card dashboard walls on `9:16`. Establish what the product does, then show **ONE region and ONE focal UI action per beat** (`>= 30–32 px` sentence-case type, `32 px` panel corners, zero header bars/tag pills/wordmarks, zero unused toolbars, code in Inter tabular `<= 6` lines, real outputs via scene `media`). Open whole panel `~0.8 s` -> single `1.6–2×` push-in -> cursor (`~5%` width, or touch ring on mobile) glides `0.4–0.6 s` -> presses (`0.1 s` dip to `96%` + `accent` ring + sound) -> state updates -> `>= 0.8 s` hold.
- **Palette & Type (`kit/fonts/` only):** `ink` blue-black, `paper` cool white, signal green `accent` (`12.1:1` on `ink`; **never on white**, `1.5:1`; never for loss/risk in fintech; patch if brand clashes). Beat headlines: Inter Bold + Baskervville italic (`Cormorant Garamond italic` Cyrillic) on `*word*`. Captions: Inter `760`, `3` words/block, `paper` on `ink` box + `accent` chip. Balanced 2-line 4–5 word lines, `>= 32 px` padding inside boxes/pills/panels (`direct.md` rule 8c).
- **Beats (`9:16`):** Keep `stat`/`list`/`text` in default `room` split; avoid `hook`/`title` (drop to `67%`, below Reels `65%` safe) and avoid `screen`/`cards` on `9:16`. End on the rising `end_card` (`look.end_frame: sheet`: logo, ask largest, promise points, URL). Static posts use picked stills/rebuilt frames in Kit Layouts with zero baked-in image text.

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 14`, `1.5–7.4 s`, mean `4.45 s`):** Hard cuts between presenter (`3–4.6 s`) and product (`3–6 s`, up to `7.4 s` while cursor keeps acting); jump cuts on breath (`tight_cut: true`, `pause_max_s: 0.22`); blur rush `0.3 s` / settle `0.6 s` on cover beats; zooms live inside scenes, never as transitions.
- **Captions (`ground: box`, `stress: chip`, `words_per_block: 3`, `seam-or-chin-safe`):** On seam during splits, otherwise bottom of safe box (never `61–71%` below Reels safe). Never caption words currently being typed on screen.
- **Reference Audio DNA & Real-Material Mix Calibration (`sfx_policy: kit_allowed`, `native_audio: mute`, `direct.md` rule 8g):**
  - Run `tools/audio_analyze.py analyze --video <primary_ref.mp4> --transcribe` FIRST to match opening visual hook, WPM (`±10%`), vocal gender/register, and music archetype. When the primary reference has music, lay an instrumental bed at its tempo/key (`music_cues`, `duck_db: -16`, `16–20 LU` under voice, ending on a whole bar under close).
  - **Real-material action sounds:** Map one close-miked real-material sound per event class (`page-flip-1`, `scroll-1`, `pencil-glide-1`, `scribble-1` first, then Seed Audio 1.5—soft wooden knock for click, pencil glide for typing, card set down for tile/stat, page turn for screen change, brush stroke for payoff; interface blips/pops/whooshes only when reference uses them).
  - **Subtle mix envelope:** Target `~1` effect/s, median `14 dB` under voice (`9–17`), peaks `~10 dB` under voice peak, soft attacks (`~46 ms` rise), dry `~80 ms` tails, and zero added room—avoiding denser/sharper `1.7/s`, `-11 dB`, `12 ms` mixes that fight narration. When sound is the open point, deliver `2–3` distinct mixes side by side with SFX-only tracks. Master `-14 LUFS` / `-1.5 dBTP`; run `tools/critic.py --mode visual|speech|sound`.

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Eyes:** `9:16` (`1080x1920`, safe `x 146–910 px, y 270–1250 px`, `eyes 29–31%`, `face ~27%`); `16:9` for `long-episode`. Verify no caption drops to `85.5%` on beat collisions.
- **Real Product & Honest Claims:** Rebuild all UIs in code (zero screenshots, screen recordings, filmed monitors, or rival logos/comparisons); real verifiable metrics only (no income promises, fake discount anchors, or fintech return promises).
- **Clean Framing & Closing:** No blurred bands, permanent discount bars, `16:9` windows inside `9:16`, tiny presenters (`10.7%`), tiny circles, or webcam grids; keep violet light off the face; end on the rising `end_card` (never a black frame with centred logo). Never use retired `veo-3.1`.
