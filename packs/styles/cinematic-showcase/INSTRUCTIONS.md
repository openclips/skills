# Cinematic Showcase Playbook

The place—or a crafted object living inside it—carries the film. This Style Pack implements `production_grammar: cinematic_film` (`realism_tier: editorial_cinema`, `look.captions.ground: none`, `look.end_frame: minimal_overlay`, `sound.sfx_policy: diegetic_only`, `sound.native_audio: preserve`). Measured architectural glides pair with `1.5–2.5 s` tactile inserts in motivated golden/blue-hour light (a performing vehicle or object cuts at performance pace instead, Arc C), grounded in real location ambience and closed by a restrained `minimal_overlay` over the final moving shot. Grounded in coherent architectural/hospitality references (`9–14` cuts/min).

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`branded-prop`, exact raster photos, `sheet_notes`, `edit.trims`, `tight_cut`, local review under `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `22–35 s` vertical films (`short-edit`, `9:16`) and `2–4 min` widescreen showcase films (`long-episode`, `16:9`) where atmosphere, light, craft, and space persuade without lecturing to camera. Default **Presenter Mode** is `footage_only`. Never turn a `cinematic_film` **Run** into a still-photo slideshow: cut real moving footage (**Route A**) or elevate **Account** photography into unified-light **Cast** sheets, picked keyframes, and moving video takes (**Route B**).

### Target Verticals & Use Cases

| Vertical | Typical Run | Visual world and proof | Hook kind |
|---|---|---|---|
| Real estate, luxury villas & residences | `25–30 s` arrival-to-view teaser; `2–3 min` chaptered showcase | Blue-hour facade with warm `2700 K` lamps, threshold into signature room, tactile stone/water/linen inserts, sea/skyline reveal last | `threshold-glide`, `twilight-reveal` |
| Hotels, resorts & hospitality | `25–35 s` stay atmosphere film: arrival, terrace dusk, hospitality details, evening reveal | Golden-to-blue hour arc, small unposed host/guest silhouettes in space, natural water/breeze/footstep foley | `twilight-reveal`, `sense-of-place` |
| Restaurants & gastronomy | `20–30 s` evening craft film: dusk dining room, kitchen pass, `1.5–2.5 s` pour/flame/plating macro | Real **Account** dish footage or unified-light **Cast** tableware/rooms, candlelight vs twilight glass, preserved table foley | `tactile-arrival`, `threshold-glide` |
| Architecture, interiors & luxury goods | `22–35 s` material-and-space film: approach glide, raking light across honed surfaces | True verticals, stone/timber/metal/leather inserts, natural acoustic ambience, restrained spec line | `tactile-arrival`, `sense-of-place` |
| Automotive & performing objects | `22–26 s` performance film (Arc C): first-second event, details, motion, defining launch peak | Lights waking, launch with real figure, wheel-height/roadside/aerial angles, minimal end frame over motion | First-second event (Arc C) |

Use another Style Pack for direct-to-camera speakers (`creator-talking-reel`), studio tabletop commercials (`product-commercial`), handheld phone reviews (`ugc-handheld-phone`), software UI demos (`saas-product-demo`), bright airy daylight clinics (`light-editorial-brand`), narrated dark stories (`faceless-story`), or `16:9` presenter episodes (`youtube-editorial`, `natural-studio-presenter`).

## Narrative Blueprints

Complete the **Creative Director Gate** (`packs/guides/direct.md`) first. For hotels, resorts, villas, restaurants, or destinations, crawl the site with `account` (`action: scout`, `sub_action: brand_crawl`) to inventory **8–10 distinct real spaces**: a `24–32 s` showcase must visit **at least `7` distinct physical spaces** across `8–11` shots (`2.0–3.5 s` rhythm) with **at most `2` shots in any single space category** (never spend 5 of 6 shots around one pool).

### Route A — Account-Supplied Real Video Footage (Preferred)

Use Route A whenever the **Account** supplies real stabilised footage (with recorded **Consent** for identifiable people).

- **Selection & Rhythm:** Trim cleanly with declarative `edit.trims: [{source, in_s, out_s}]` or `edit.visuals` `in_s` offsets so every shot opens already in motion. Alternate `4–7.5 s` architectural glides with `1.5–2.5 s` tactile inserts across `>= 3` framing scales (`ews`/`ws`, `ms`, `cu`/`macro`). On cold `9:16` feeds, place bare serif captions in `upper-safe` when lower-third scenery is rich (`tools/scene_analyze.py`, `$0`).
- **Native Foley & J/L Cuts (`sound.native_audio: preserve`, `sound.sfx_policy: diegetic_only`):** Inherits `edit.audio.native_audio.enabled: true` (`80 Hz` high-pass, `0.04 s` crossfades). Use per-visual `audio_pre_s` (`0.3–0.6 s` J-cut) and `audio_post_s` (`0.3–0.6 s` L-cut), plus `audio_gain_db` / `audio_mute` balancing. Score with `edit.audio.music_cues` and duck around signature foley via `edit.audio.mix_automation`. Never add stock **Kit** SFX (`diegetic_only` blocks kind-only entries).
- **Optional Unification:** Light zero-grain `edit.grade` (`contrast`, `saturation`, `warmth`, `vignette`) only when matching disparate cameras.

### Route B — Account Photography (or Greenfield) -> Cast -> Picked Keyframes -> Video Takes

Never assemble still photos into a slideshow (`slideshow_mismatch`).

1. **Cast Sheets (`cast` `action: draw` / `keep`):** Draw `place` sheets in neutral light (`place.md` sets `neutral_hour: true`—never hardcode dusk/blue-hour into the place description so keyframes control time-of-day) and put sheet-only exclusions in `sheet_notes`. Keep exact raster brand object photos via `cast` `action: keep` (`rights: mine|licensed|reference`) to bind directly in `image`/`video` `assets`, or draw `branded-prop` for real labelled objects (`prop` for unmarked props). `realism_tier: editorial_cinema` keeps human **Cast** in tailored drape and motivated light with zero pore/phone-camera leakage.
2. **Picked Opening Keyframes (`image`, `pick: true`):** Draw `2–3` keyframes (`takes: 2..4`, `pick: true`) anchored by **Cast** `assets`. For vehicles or performing objects, draw each start frame in the **"before" state** (lights off, car still) so the clip creates the action.
3. **Choreographed Video Takes:**
   - *Places:* Build **2–3 multi-shot `video` takes** (`10–15 s`, `27–30 s` total across `8–11` shots) combining opening `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` on models with `first_frame.as_reference_with_pictures: true` (`openclips-video` or `openclips-omni-flash`). Declare per-shot `seconds`, `seen`, `camera`, `scale` (`ews`/`ws`/`ms`/`cu`/`macro`), `lighting`, `sound`, in-clip `joins` (`motivated_cut`, `continuous_move`, `physical_occlusion`, `match_cut`, `anchor`, `sound_bridge`), `audio_mode: "native"`, and `continuity_ref`.
   - *Vehicles & exact objects:* Use one single-shot clip per new angle from its own checked start frame (Arc C)—native multi-shot takes can drift bespoke vehicles into generic geometry and draw unreadable screens.
4. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Default final `openclips-video` takes to `720p` or `1080p` (reserve `480p` strictly for opt-in throwaway motion sketches—moving to `1080p` generates brand-new footage; see `packs/guides/direct.md` item 5). Render (`render` `action: both`) and watch with sound next to a Reference for human **Verdict**.

### Arc A — Twilight Hospitality & Architectural Film (`26–30 s`, `short-edit`, `9:16`)

For coastal residences, hotels, resorts, and destination hospitality:
- **Take 1 (`0–14 s`, 4–5 shots, `audio_mode: "native"`):** `0.0–3.5 s` (`ews`) golden-to-blue hour approach glide with `3–6` word bare serif line -> `3.5–5.5 s` (`macro`) `2.0 s` water/timber insert (`motivated_cut`) -> `5.5–10.0 s` (`ws`) threshold glide (`physical_occlusion` past jamb, `2700 K` lamps vs dusk glass) -> `10.0–14.0 s` (`ms`) parallax past linen/stone or unposed host (`continuous_move`).
- **Take 2 (`14–27 s`, 4–5 shots, `continuity_ref: "take-1"`):** `14.0–16.0 s` (`cu`/`macro`) `2.0 s` flame/pour/drapery detail while `mix_automation` dips music -> `16.0–20.5 s` (`ws`) terrace rail (`audio_pre_s: 0.4` J-cut) -> `20.5–27.0 s` (`ews` signature view + closing hold): final `3.5–4.0 s` fades `minimal_overlay` (logo, one line, address) over motion.

### Arc B — Chaptered Showcase Film (`2–4 min`, `long-episode`, `16:9`, HyperFrames)

- **Cold Open (`0–8 s`, `"opener": false`):** Twilight establishing glide with native ambience and one premise line.
- **Chapters 1–4 (`25–45 s` each):** One space/craft pillar per chapter (Arrival, Architecture & Light, Craft & Material, The View), consistent `2.5 s` `title` opener, refreshing every `7–8 s` with `1.5–2.5 s` tactile inserts. Optional consented host uses `avatar-right` with `framing: off` during all architectural glides.
- **Close:** `minimal_overlay` over the last moving shot (never a rising dark sheet).

### Arc C — Vehicle & Object Performance Film (`22–26 s`, `short-edit`, `9:16`)

Passive gentle moves on a parked vehicle can pass technical checks and still feel slow (`packs/guides/direct.md` item 3). Open on an unmistakable first-second physical event and cut at performance cadence:
- `0.0–1.5 s`: An event inside the first second (headlights switch on with thunder crack at `0.5 s`), then scale change on cut 1.
- `1.5–7.5 s`: `1–2 s` details (paint, wheel, cockpit); subject moving by `~5.6 s`.
- **Peak (`~7.5 s`):** Defining performance (launch) on the score's measured drop with its real figure large (`"0-100 km/h"` / `"in *1.72 s*"`).
- **Run:** New angle every `1–2.5 s` (wheel-height, roadside pass, cockpit, side pan, aerial—never one long aerial); closing shot `~4 s` carrying `minimal_overlay` over motion.
- **Total:** `15` shots in `24 s` (mean `1.6 s`, none `> 2.5 s` before close), hard cuts only, zero Kit sounds. Patch **Board** **Manner** to `cuts_per_minute: 35`, `shot_seconds_min: 1.0`, `shot_seconds_max: 2.5`. Draw every start frame in "before" state, generate one single-shot clip per angle, and measure the score's real beat grid and drop before cutting.

## Hook & Structure

- **Frame 1 is alive:** Camera already gliding or physical motion underway at `0.0 s` (first-second event in Arc C). Never open on a logo sting, black frame, or frozen still.
- **Immediate visual question (`1.5–2.0 s`):** Motivated golden/blue-hour light with glowing practical lamps; hold the ultimate signature view for the closing reveal.
- **Opening line:** `<= 8` words (`hooks.max_words`), sentence case, bare over calm ground or upper sky `scene` beat. Prefer `threshold-glide`, `twilight-reveal`, `tactile-arrival`, or `sense-of-place`.
- **Arc:** Arrive (`ews`) -> Feel (`macro`) -> Enter (`ws`/`ms`) -> Turn (`cu`/`macro` with foley breath) -> Reveal (`ews`) -> `minimal_overlay`. Move forward through one unified time-of-day progression (golden hour -> blue hour). Arc C: Wake -> Scale change -> Details -> Motion -> Peak on drop -> Changing angles -> `minimal_overlay`.

## Visual & Composition

- **3-Scale Framing (`1080x1920` / `1920x1080`):** Mix wide glides (`ews`/`ws`, horizon `50–57%` height, true verticals), composed mediums (`ms`, leading lines), and `1.5–2.5 s` tactile inserts (`cu`/`macro`). Keep key openings inside `x 146–910 px` on `9:16`. Every frame carries subtle physical movement (water, breeze, flame, reflection, unposed `small and whole` figure); if a face is readable, keep eyes inside `28–37%` height.
- **Motivated Light (`editorial_cinema`):** Low golden-hour sun or blue-hour twilight (`20–40 min` post-sunset) answered by `2700–3000 K` practical lamps with outside sky detail preserved. Keep whites warm ivory—never heavy orange LUTs or flat daylight overrides.
- **Palette & Bare Editorial Typography (`kit/fonts/` only):**
  - `paper` (`#f4ede1` warm ivory) carries bare captions (`ground: none`) in `baskervville-italic` (`weight: 600`; `Cormorant Garamond italic` for Cyrillic) with one stressed word in lamplight gold `accent` (`#f2c274`, luminance `0.59 >= 0.55` so EffectCraft renders it verbatim). No dark pill or caption box behind words.
  - `ink` (`#0d1420` blue-hour navy) is reserved for subtle atmospheric gradients or static layouts—never opaque caption boxes or rising end-card sheets.
  - Follow `packs/guides/direct.md` rule 8c (balanced 2-line 4–5 word headlines, no orphan words, clear of faces/hands).
- **Closing (`look.end_frame: minimal_overlay`):** Inherited automatically when `edit.end_card` omits `sheet`. Supply `logo_asset`/`logo_file`, one concise `headline` in the **Account**'s own words, and `url`—omit `bullets`, `cta`, and `sheet: true` (a heavy rising sheet clutters cinematic closing motion).
- **Static Posts (`static-social`):** `over-picture` or `carousel-slide` (`5–8` slides) from **Account** photography or approved plates, copy in calm sky/stone margins, zero baked-in image text.

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 13`, `1.5–7.5 s`):** Pair `4–7.5 s` architectural glides with `1.5–2.5 s` tactile inserts on hard cuts (`transitions.default: hard-cut`) or motivated hidden cuts (Arc C cuts at `~35` cpm). Zero whip pans, flash cuts, or zoom blurs.
- **Bare Editorial Captions (`ground: none`, `words_per_block: 3`, `lower-safe`):** Sparse—`3–6` blocks per `25–30 s` film (or timed to optional calm VO). Mark each caption's hero keyword with `*...*` (`"An unspoiled *coastal* escape"` and `"The address that *becomes your home*"`): bare `editorial` captions set lead words in Inter and the keyword larger in italic gold with a soft halo and drawn hairline. Keep every caption strictly inside one shot (`>= 0.2 s` after cut-in, `>= 0.2 s` before cut-out; never cross a cut).
- **Native Foley, Multi-Cue Score & Zero Stock SFX (`sfx_policy: diegetic_only`, `native_audio: preserve`):** Mix diegetic stems (`water`, `footsteps`, `breeze`, `glassware`, `hearth`) with `0.3–0.6 s` `audio_pre_s`/`audio_post_s` J/L overlaps. When the primary reference has music (`packs/guides/direct.md` rule 8g), score with a warm `medium` acoustic/string/piano bed via `music_cues` (or rhythmic drop score for Arc C), dipping `-6` to `-10 dB` via `mix_automation` during foley moments. Never add **Kit** `whoosh`/`riser`/`chime` (`diegetic_only` blocks kind-only SFX). Master to `-14 LUFS` / `-1.5 dBTP` (`-12 dB` duck if VO present).

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Safe Box:** `9:16` (`1080x1920`, shared safe `x 146–910 px`, `y 270–1250 px`); `16:9` (`1920x1080`) for `long-episode`. Never pillarbox or blur-pad footage.
- **No Slideshows or Screensavers:** Never ship `3+` un-animated stills (`slideshow_mismatch`) or `4+` single-shot `>= 4.5 s` clips without scale contrast and `1.5–2.5 s` inserts (`monotonous_screensaver`). When an Account has stills-only masters (`>= 2560 px` tall, no walkthrough footage), cut `9:16` crops with slow directional pushes (`2–6 s`), at most one generated mood glide, and reveal on the Account's real view. For single-object or vehicle films, use the `vehicle` sheet and count distinct subject zones (exterior, structure, cockpit, wheel, aero, place) with at most `2` wide shots per backdrop.
- **No Stock SFX or Rising Sheets:** Never add kind-only **Kit** SFX (`sfx_policy: diegetic_only`) and never set `edit.end_card.sheet: true` over `minimal_overlay` (`end_card_style_conflict`).
- **Truth & Clean Frames:** Real properties, dishes, and figures stay truthful (label conceptual visuals on screen); ban synthetic AI-slop aesthetics (neon cyan/magenta washes, volumetric smoke, synthwave gloss, floating glassmorphism overlays); never bake words, signage, or logos into generated frames (exact logo belongs in `minimal_overlay` only), and never show readable menus, forms, or screens (`direct.md` rule 8e). Never use retired `veo-3.1`.
