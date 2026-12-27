# Product Commercial Playbook

The product is the hero—never a behind-the-scenes cardstock tutorial, filming-setup hack, or AI-slop reference. This Style Pack implements `production_grammar: cinematic_film` (`realism_tier: editorial_cinema`, `look.captions.ground: none`, `look.end_frame: minimal_subject_aware`, `sound.sfx_policy: minimal`, `sound.native_audio: preserve`). Shoot clean studio tabletop cinema under one hard side key on matte stone, anodized metal, or colour-blocked surfaces; enforce strict **physical product continuity** across every shot (e.g., a pour-over kettle brews glossy dark filter coffee in every cup—never mix foamy espresso crema with filter coffee); pair `1.2–2.0 s` macro texture/pour/steam inserts with crisp hard cuts on action; preserve real diegetic product foley; narrate (when voice-led) with rich expressive **`openclips-voice`** (`delivery: "cinematic emotional warm"`, never dry monotone announcer reads); set Latin editorial stress in `Baskervville` Italic (`Cormorant Garamond` Italic for Cyrillic); run `tools/scene_analyze.py` (`$0`) before closing; and close via **`minimal_subject_aware`** (`anchor: "split_top_bottom"` by default so the logo—omitted if the pack in shot already shows it—sits above and the line + URL sit below, keeping the hero unobstructed center frame).

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`cast keep` exact raster product photos, `branded-prop`, `sheet_notes`, `edit.trims`, `tight_cut`, local review under `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `12–35 s` vertical commercials and organic product films (`short-edit`, `9:16`) where the product carries the story without lecturing to camera. Default **Presenter Mode** is `footage_only`. Never turn a `cinematic_film` product **Run** into a still-photo slideshow: cut real moving product footage (**Route A**) or bind real **Account** product photos into **Cast** sheets, picked keyframes, and moving video takes (**Route B**).

### Target Verticals & Use Cases

| Vertical | Typical Run | Proof that carries it | Hook kind |
|---|---|---|---|
| E-commerce & DTC performance ads | One hero product, benefit, and ask in `12–20 s` | Product working in macro -> hero held `2.5–3 s`; one real stat (`stat` beat) | `set-build-reveal`, `concrete-result` |
| Consumer electronics & gadgets | One feature working: turning under hard key -> live action | Static close-up action (light, fold, click); 3 specs (`list` beat) | `hero-reveal`, `macro-texture` |
| Food, beverage & FMCG | Sensory opener (pour, fizz, crack, crumb) -> colour-matched sweep | `1.2–1.8 s` macro texture with preserved foley -> pack hero -> lineup | `macro-texture`, `hero-reveal` |
| Fashion, accessories & home goods | Material first (weave, stitch, buckle, glaze) -> colour-blocked set/hand | Raking light across material; piece worn, held, or placed | `set-build-reveal`, `macro-texture` |

Use another Style Pack for handheld home phone UGC (`ugc-handheld-phone`), talking-head reels (`creator-talking-reel`), software demos (`saas-product-demo`), architectural spaces (`cinematic-showcase`), airy daylight clinics (`light-editorial-brand`), faceless stories (`faceless-story`), or `16:9` long-form (`youtube-editorial`, `natural-studio-presenter`).

## Narrative Blueprints

Complete the **Creative Director Gate** (`packs/guides/direct.md`) before drafting shots or requesting an **Estimate**, then choose **Route A** or **Route B** (`3+` un-animated stills trigger `slideshow_mismatch`).

### Route A — Account-Supplied Real Video Footage (Preferred)

- **Selection & Rhythm:** Trim clips with declarative `edit.trims: [{source, in_s, out_s}]` or `edit.visuals` `in_s` offsets so every shot opens already in motion. Cut build actions (`0.8–1.4 s`), tactile macro proofs (`1.2–1.8 s`), and hero holds (`2.5–3.0 s`) across `>= 3` framing scales (`ws`/`ms` tabletop, `cu` hands + product, `macro` texture/liquid).
- **Native Foley, Score & Minimal SFX (`sound.native_audio: preserve`, `sound.sfx_policy: minimal`):** Inherits `edit.audio.native_audio.enabled: true` (`80 Hz` high-pass, `0.04 s` crossfades). Preserve pours, fizzes, cap snaps, switches, and paper slides with `0.15–0.4 s` J/L overlaps (`audio_pre_s`, `audio_post_s`) and `audio_gain_db`/`audio_mute`. Score reveals with `music_cues` + `mix_automation`; cap **Kit** SFX at `1–2` restrained accents (`impact` on reveal or `tap` on `stat`) only where native foley is absent. Optional zero-grain `edit.grade`.

### Route B — Account Photography (or Greenfield) -> Cast -> Picked Keyframes -> Video Takes

1. **Exact Product Binding & Cast Sheets (`cast` `action: keep` / `draw`):** Keep exact raster product photographs via `cast` `action: keep` (`rights: mine|licensed|reference`) to bind directly in `image` and `video` `assets` (`packs/guides/direct.md` item 9), and draw a `branded-prop` **Cast** sheet (`packs/sheets/branded-prop.md`) whenever real printed labels/logos must stay faithful across angles (use `prop` only for unmarked props). Draw one `place` plate of the tabletop set (colour-blocked papers, matte block, one hard side key; put sheet-only exclusions in `sheet_notes`) and an optional `character` sheet if a person recurs. `realism_tier: editorial_cinema` holds motivated raking light with zero phone-camera or pore leakage.
2. **Picked Opening Keyframes (`image`, `pick: true`):** Draw `2–3` keyframes (`takes: 2..4`, `pick: true`, `shape: "9:16"`) anchored by **Cast** `assets`. Verify the caption-band clearance (`<= 52%` hero/block top edge, below) and draw start frames in the **"before" state** when the clip must act (can closed, device dark).
3. **Choreographed Video Takes:** Build **2–3 multi-shot `video` takes** (`6–14 s`) combining opening `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` (`openclips-video` for product/hands; `openclips-omni-flash` / `openclips-kling` when a face appears), declaring `scale`, `lighting`, `sound`, `joins` (`motivated_cut`, `match_cut`, `physical_occlusion`), `audio_mode: "native"`, and `continuity_ref`. Whenever the product must keep its exact form in a new angle, use one single-shot clip per angle from its own checked start frame (`direct.md` item 3).
4. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Default final `openclips-video` takes to `720p` or `1080p` (reserve `480p` strictly for opt-in motion sketches—moving to `1080p` generates brand-new footage; see `packs/guides/direct.md` item 5). Render (`render` `action: both`) and watch with sound for a human **Verdict**.

### Arcs

- **A. Set-Build Reveal (`15–20 s`, `9:16`):** `0.0–1.8 s` (`ms`/`cu`) hands already building set (coloured paper landing or product placed on block edge), bare hook (`<= 7` words) by `0.5 s`, cut mid-motion -> `1.8–6.0 s` 3–4 action beats (`0.8–1.4 s`) + tactile macro with native foley -> `6.0–9.0 s` (`ms`) finished hero held `2.5–3.0 s` on music lift + at most one `impact` -> `9.0–12.0 s` (`macro`) two `1.2–1.8 s` material proofs or one real `stat` -> `12.0–16.0 s` turning hero with `minimal_subject_aware` closing overlay over the final `3.0–3.5 s`.
- **B. Hero, Proof, Offer (`12–15 s`, `9:16`):** `0.0–2.4 s` lit hero turning or set down by hand, bare promise (`<= 7` words) by `0.5 s` -> `2.4–7.0 s` three `1.2–1.8 s` macro/hand proofs with foley -> `7.0–10.0 s` real stat or 3-benefit list -> `10.0–14.0 s` hero return + closing overlay over motion.
- **C. Maker Story, Cut Short (`25–35 s`, `9:16`):** `0.0–2.0 s` strongest moving product frame -> `2.0–8.0 s` consented maker's real line (`eyes 28–37%`) covered by 2–3 hands-on inserts -> `8.0–20.0 s` `1.2–2.0 s` workshop/counter shots with bare captions + ambient sound -> `20.0–28.0 s` hero `2.5–3.0 s` + real stat -> closing overlay over motion.

## Hook & Structure

- **Frame 1 is alive:** Product or real hands already acting at `0.0 s`—never a logo sting, black frame, or frozen packshot.
- **Immediate promise (`<= 0.5 s`):** `<= 7` words (`hooks.max_words`), sentence case, bare with one amber `accent` stressed word; first cut `<= 2.0 s` mid-motion; tactile proof by `3.0 s`. Prefer `set-build-reveal`, `hero-reveal`, `macro-texture`, `concrete-result`.
- **Arc:** Build -> Reveal (by `6–9 s`) -> Prove (`3–6 s` macro/real figure) -> Ask & closing overlay. The product's defining action (pour, fizz, fold, click) is the film's peak, cut on the score's measured drop (`packs/guides/direct.md` item 3).

## Visual & Composition

- **3-Scale Tabletop Framing (`1080x1920`):**
  - **Hero Placement Rule (Mandatory):** Place the hero (`ms`) above center (`34–42%` height) and keep the **hero product base and block top edge `<= 52%` of frame height** so the plain matte block face spans the entire `instagram/reel` lower-safe caption box (`y 1138–1240 px`, `59–65%`) cleanly without plinth edges, cups, or hands intruding. Keep the product inside `x 146–910 px`. **Keep captions off push-in hero shots** (a slow push-in lowers the product base further into the caption box).
  - *Split frame:* Under a `stat`/`list` beat, keep the whole product in the top `40%` (center `22–28%`).
  - *Macro (`cu`/`macro`):* Isolate one moving texture with calm ground in the lower caption band; hands enter from bottom/sides only, never obscuring the front label; faces (if any) keep eyes `28–37%`.
- **Sets & Light (`editorial_cinema`):** One tabletop set held in the `place` plate (neutral off-white/warm grey/charcoal + two colour-blocked papers, one echoing and one opposing the product). One hard `5500 K` side/back key for crisp shadows and specular highlights on glass/metal (softer side key for cosmetics/fabric/food), shadow direction locked across every shot.
- **Palette & Bare Typography (`kit/fonts/` only):** `paper` (`#f6f4f1`) bare captions (`ground: none`, `inter-variable` `760`, `3` words/block) with one stressed word in amber `accent` (`#ffbe3d`, `11.3:1` on `ink`; never amber on white). `ink` (`#141213`) grounds split stages and subtle scrims—never opaque caption boxes or rising sheets. Headlines pair Inter Bold + Baskervville italic (`Cormorant Garamond italic` for Cyrillic); follow `packs/guides/direct.md` rule 8c (2-line balanced 4–5 word headlines, `>= 32 px` pill padding, never cross front label/hand/face).
- **Closing (`look.end_frame: minimal_subject_aware`):** Inherited automatically when `edit.end_card` omits `sheet`. Supply `logo_asset`/`logo_file` (omit if the pack in shot already shows it), one concise `headline`, and `url`—omit `bullets`, `cta`, `sheet: true`.
  - **Offer End Screen (`direct.md` rule 8d):** Draw as a `scene` beat over the moving hero: offer by far the largest type on two balanced lines (`~92 px`, with payoff word in a second brand colour at `~116 px` italic); address alone in a filled brand-colour pill (`~42 px`); end date on its own quiet line in words (`~38 px`, `"Offer ends January 4"`, never joined with a dot); `<= 4` elements; no duplicate logo; nothing the voice just said—never a monochrome crammed 5-item stack. Build 3 still variants and pick the cleanest before rendering.
- **Beats & Static Posts:** Use `scene` beats (`1080x1920`) for offer/range cards; avoid built-in `hook`/`title`/`screen`/`cards` on `9:16`. Static posts reuse picked hero stills in `over-picture` or `carousel-slide`.

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 30`, `0.8–3.0 s`):** Hard cuts on physical motion (`transitions.default: hard-cut`). Build shots `0.8–1.4 s`, macro inserts `1.2–1.8 s`, hero holds `2.5–3.0 s` — except the closing hero shot under `minimal_overlay`, which holds `4.0–4.5 s` so logo, headline, and address resolve cleanly over one moving shot. Use full-timeline `tight_cut: true` (`pause_max_s: 0.20`) on voice-led cuts. Zero whip/flash transitions.
- **Bare Captions (`ground: none`, `stress: accent`, `words_per_block: 3`, `seam-or-lower-safe`):** Place bare words over the plain matte block face (never over push-in hero shots); on music-led films update `edit.captions` every `<= 2 s`. Never duplicate beat and caption text.
- **Reference Audio DNA, Foley & Score (`sfx_policy: minimal`, `native_audio: preserve`):**
  - Run `tools/audio_analyze.py analyze --video <primary_ref.mp4>` FIRST to match the reference's audio archetype (`music_plus_foley_asmr` vs `voice_plus_music`), BPM, Hz balance, and foley-to-music dB ratio. Run `tools/audio_analyze.py v2a-sfx` (Seed Audio 1.5) on the rendered cut for frame-locked tactile ASMR (`clicks`, `snaps`, `beans`, `dial ticks`, `pours`) and mix via `layer-mix`.
  - Preserve native product foley with `0.15–0.4 s` `audio_pre_s`/`audio_post_s` J/L overlaps. When the primary reference has music (`direct.md` rule 8g), align a rhythmic `medium` bed's drop (`music_cues`) to the reveal cut and dip via `mix_automation`. Cap **Kit** SFX at `1–2` deliberate accents (`impact`/`tap`) where native foley is absent. Master to `-14 LUFS` / `-1.5 dBTP` (`-12 dB` duck under VO).

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Hero Clearance:** `9:16` (`1080x1920`, shared safe `x 146–910 px`, `y 270–1250 px`), hero base & block top edge `<= 52%`, zero captions on push-in heroes. Never pillarbox or blur-pad.
- **No Slideshows, Screensavers, Boxed Captions, or Rising Sheets:** Keep `captions.ground: none` and `end_frame: minimal_subject_aware`; never set `edit.end_card.sheet: true` (`end_card_style_conflict`), never ship `3+` static stills (`slideshow_mismatch`) or `4+` monotonous slow shots (`monotonous_screensaver`), never end on a dead black/white card.
- **Labels, Realism & Claims:** Bind real packaging via `cast keep` / `branded-prop`; any post-gen label fix must be surface-tracked and proved in a pack-locked crop of every frame, otherwise keep the model's label (`direct.md` rule 8e). Ban stock-AI staging clichés (wet obsidian plinths, volumetric smoke, neon cyan/magenta glow, floating glass shards, glassmorphism benefit pills) and zero baked-in mockups, readable receipts/screens, or fabricated claims/discounts. Never use retired `veo-3.1`.
