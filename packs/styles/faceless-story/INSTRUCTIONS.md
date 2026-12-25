# Faceless Visual Story Playbook

A narrator tells one gripping story while nobody speaks to camera. This Style Pack implements `production_grammar: code_animation` (`realism_tier: editorial_cinema`, `look.captions.ground: outline`, `look.end_frame: kinetic_poster_close`, `sound.sfx_policy: minimal`, `sound.native_audio: preserve`). For original illustrated, cutaway, or mystery stories, default to **Route C**—deterministic **Three.js 2D-in-3D / 8-bit / stylized 3D code-animation scenes** (`kit/vendor/three.min.js` + `kit/vendor/three_scene_runtime.js` + transparent RGBA cutouts) at `$0` render cost; when real footage or live-action AI cinema is supplied or required, **Route A** and **Route B** remain fully supported. Pair a tight **4-beat `125–145 word` script** (`165–195 WPM`) with Scribe word-by-word outlined captions and a balanced `kinetic_poster_close` (or brand-tinted `fade_black` when a quiet close fits—never flat `#000000`).

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`sheet_notes`, `edit.trims`, full-timeline `tight_cut`, numeric `spelled()`, Account `dialect`, the visual, speech and sound review in `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `25–75 s` vertical visual stories (`short-edit`, `9:16`) with no on-camera presenter—true history, psychology, science mysteries, and **Account** origin stories. Default **Presenter Mode** is `faceless_narrator` (one continuous `voice` take, no Presenter Take).

### Target Verticals & Use Cases

| Vertical | Typical Run | What carries it | Blueprint | Hook kind |
|---|---|---|---|---|
| Faceless storytelling & narrative channels | True or folk story (`45–75 s`): protagonist, place, strange turn | Named protagonist (after hook), unified **Cast** world, `~70%` turn, stressed payoff line | Arc A / Route C | `cold-open`, `quiet-turn` |
| History, psychology, science & mysteries | *"Why do people...?"*, paradox mysteries (`30–60 s`) | One concrete fact per shot, 3D cutaway or dashed ember scale beat, crisp mechanism | Route C / Arc A–B | `cold-open`, `why-question`, `counterintuitive-claim` |
| Origin stories & narrative entertainment | How an **Account** began, turning point as scene | **Account**'s own places/objects as **Cast**, dated milestone, quiet payoff before ask | Arc A or C | `quiet-turn`, `cold-open` |

Use another Style Pack for direct-to-camera speakers (`creator-talking-reel`), studio product commercials (`product-commercial`), twilight architectural tours (`cinematic-showcase`), software UI demos (`saas-product-demo`), data charts (`data-news-breakdown`), or `16:9` essays (`youtube-editorial`).

## Narrative Blueprints

Complete the Creative Director Gate (`packs/guides/direct.md`) first, then select **Route C** (default for original cartoon/cutaway stories), **Route A** (real atmospheric/licensed video), or **Route B** (live-action photographic AI cinema).

### Route C — Deterministic Three.js Code-Animation (Default for Cartoon / Cutaway Stories)

This Board uses `production_grammar: code_animation`. Start with `plan route` in local mode, `items: []`, Kit widgets, offline Three.js scenes and bundled sounds. Check for zero paid rows and no uploads. The `code_animation_video_mismatch` guard stops new clips or Presenter Takes unless `brief.live_action_reason` explains why they are needed. Use local RGBA cutouts when available. If a new prop truly needs generation, quote `openclips-image` (OpenClips API ID seedream-5.0-flash) separately and check the alpha channel before compositing.

- **Offline HyperFrames + Three.js Scenes:** Load `../vendor/timeline.js`, `../vendor/three.min.js`, and `../vendor/three_scene_runtime.js`. Drive every transform strictly from `(t, progress)` via `OpenClipsThree.createStage(...).mountTimeline(id, fn)`—zero `requestAnimationFrame`, seeded via `OpenClipsThree.mulberry32(seed)`. Never park the camera statically while flat cards fade! Use dynamic 2.5D/3D cutaway camera choreography:
  1. *Tight open -> fast zoom-out reveal* from hook prop to protagonist and room.
  2. *Fast lateral whip-pans with banking & speed streaks* (`camera.position.x` + subtle `camera.rotation.z`) synced to `whip-1`/`whip-2`.
  3. *Vertical plunges, worm's-eye POVs & crane-ups* (`plunge-1`, `zoom-in-1`, `crane-up-1`) down cutaway shafts and back up for echo payoffs.
  4. *Emotional whip-zoom punch-ins & damped camera recoil* (`±0.08..0.18` units) on slams, flashes, and speech-bubble pops.
  5. *Motivated transitions* (whip-pans, floor dives, zoom-throughs, radial/flash wipes) instead of flat fades.
- **Stage & Readability:** Visuals fill `canvas.visual_stage` (`[60, 180, 1020, 1540]`); text/captions stay inside `canvas.safe` (`[96, 250, 984, 1500]`). Keep one idea per scene (`direct.md` rule 8f: one focal object/diagram, `<= 1` short line + label besides caption, `>= 32 px` padding inside banners/scrolls/badges, no caption when scene already shows spoken words).

### Route A — Account-Supplied / Licensed Real Atmospheric Video Footage

- **Selection & Rhythm:** Trim cleanly via `edit.trims: [{source, in_s, out_s}]` (or `edit.visuals` `in_s`) so every shot opens already in motion (mist, flame, shadow, footsteps). Pair `4–6 s` atmospheric wides/mediums with `1.2–2.0 s` tactile inserts across `>= 3` scales (`ews`/`ws`, `ms`, `cu`/`macro`).
- **Native Ambience & Minimal Turn SFX (`sound.native_audio: preserve`, `sound.sfx_policy: minimal`):** Inherits `edit.audio.native_audio.enabled: true` (`80 Hz` high-pass, `0.04 s` crossfades). Bridge cuts with `0.3–0.6 s` `audio_pre_s`/`audio_post_s` J/L overlaps. Score via `music_cues` (`medium` energy, `-17 dB` duck) when primary reference has music, carving pre-turn silence via `mix_automation`. Optional zero-grain warm-sepia `edit.grade`.

### Route B — Account Photography (or Greenfield) -> Cast -> Picked Keyframes -> Multi-Shot AI Video Takes

Use Route B only for photographic live-action stories (never assemble `3+` static stills into a slideshow).
1. **Unified Low-Key Cast Sheets (`cast` `action: draw`):** Build `character`, `place`, and `prop` sheets locked to one low-key warm lighting world (sheet-only exclusions in `sheet_notes`; `realism_tier: editorial_cinema` avoids phone-camera/daylight leakage).
2. **Picked Keyframes (`image`, `pick: true`) & Multi-Shot Takes (`8–15 s`):** Check keyframe candidates at half phone brightness so subjects never vanish into shadow. Build `2–4` multi-shot `video` takes (`openclips-video` for worlds/objects/silhouettes; `openclips-omni-flash`/`openclips-kling` for close faces) combining `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"`, with `scale`, `lighting`, `sound`, `joins`, `audio_mode: "native"`, and `continuity_ref`.
3. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Default final `openclips-video` takes to `720p` or `1080p`; reserve `480p` strictly for opt-in motion sketches (`1080p` generates fresh footage at full cost; see `packs/guides/direct.md` item 5).

### Viral Script & Narrative Arcs

**Hook First, Backstory Second:** NEVER start Beat 1 with chronological date-and-name exposition (*"In 1953, a young mechanic..."*). Zero AI-slop filler words (*fascinating*, *incredible*, *delve*, *journey*, *imagine*). For flagship stories, A/B-test candidates via `tools/script_bench.py`.
- **4-Beat Structure (`125–145 words` for `42–46 s`, `165–195 WPM`):**
  1. *Beat 1 (`0–5 s`, Visceral Paradox Hook):* Spoken curiosity-gap/high-stakes paradox BEFORE naming protagonist or year (*"Every thirty seconds, one man's entire mind wiped completely blank..."*) + instant Frame-0 kinetic visual & crisp paradox badge (`EVERY 30 SECONDS: WIPED BLANK` or `STOP!` + punch SFX).
  2. *Beat 2 (`5–14 s`, Backstory & Escalation):* Reveal protagonist, place, and year AFTER the hook, escalating via cause-and-effect (`But`, `So`, `That night`, `Until`).
  3. *Beat 3 (`14–34 s`, Mechanism / Turn at `~65–70%`):* Step-by-step 3D cutaway/multi-scale escalation (`1.2–2.0 s` turn insert + held vocal breath `<= 0.8 s` + `riser`/`impact` on reveal word).
  4. *Beat 4 (`34–45 s`, Payoff & `kinetic_poster_close`):* Short `3–7` word climax punch + ironic/haunting close landing on `kinetic_poster_close` (brand-tinted dark slate, never flat `#000000`; or brand-tinted `fade_black` for a quiet close). Break 4–5 word closing headlines explicitly onto two balanced lines (*`"One shape." / "Infinite space."`*, zero orphan word; `direct.md` rule 8c).
- **Variant Arcs:** *Arc B — Why-Question (`30–45 s`):* upper-band question `scene` (`<= 10` words, never duplicated by captions) -> assumption -> mechanism -> 2 contrast beats -> payoff. *Arc C — Quiet Turn (`20–30 s`, ambience-led):* 2–3 moving `6–8 s` takes on one axis + rolling digit/state-change `scene` (`paper` `70%` opacity) turning at `~13 s`.

## Hook & Structure

- **Frame 1 is already the story** (`0.0 s` live motion, open-loop spoken hook `<= 10` words inside `1.8 s`, visual shift by `2.5 s`, first cut `<= 5.0 s`). Zero logo stings, blank opens, or greetings.
- Prefer `cold-open`, `why-question`, `counterintuitive-claim`, `quiet-turn`.

## Visual & Composition

- **Four Story Scales (`1080x1920`):** (1) *Wide world (`ews`/`ws`)* frontal/near-symmetric, dark edges, layered haze, focal points `y 25–45%`, calm shadow `55–76%`; (2) *Figure in place (`ms`)* middle distance, behind/profile/half-lit (`small and whole`); (3) *Close emotion (`cu`)* side-lit face/hands (eyes `28–37%`); (4) *Tactile/scale insert (`macro`)* `1.2–2.0 s` detail or dashed ember scale outline.
- **Motivated Low-Key Light (`editorial_cinema`):** One warm light (lamp, flame, low sun) carving rim light through haze; luminance `46–128/255` (verify at half phone brightness).
- **Palette & Outlined Typography (`kit/fonts/` only):**
  - Captions (`ground: outline`, `stress: accent`, `words_per_block: 3`): `paper` (`#f2eadc` bone) Inter `800` (`84–94 px`), thick `ink` (`#14100f` soot black) stroke, zero opaque box, stressed word in ember `accent` (`#ffb862`; **never ember on bone `paper`**, `1.43:1`). Position safely above `80%` height (`bottom: >= 20%`).
  - Upper-band `scene` titles (`y 300–560 px`, all scene words above `y 1050 px`): Inter `700–800` (`64–76 px`) + Baskervville italic ember (`Cormorant Garamond italic` for Cyrillic); balanced 2-line breaks on 4–5 words (`direct.md` rule 8c).
- **Closing (`look.end_frame: kinetic_poster_close`):** Avoid built-in `hook`/`title`/`screen`/`cards` on `9:16`; omit `sheet: true`.

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 12`, `1.2–8.0 s`):** Pair `4–6 s` story beats with `1.2–2.0 s` hook/turn inserts and a `6–8 s` resolution hold on hard cuts (`transitions.default: hard-cut`; date/place `scene` lines mark time jumps). Trim pauses `> 0.35 s` (`pause_max_s`) via full-timeline `tight_cut: true`, preserving one intentional pre-turn breath (`<= 0.8 s`).
- **Fast moves and joins (Route C):** Turn on `edit.motion_blur` when something falls, slams or runs across the frame. It changes nothing on Route A/B footage. When the story has an opening of its own (a door, a hole, a window), push through it and cut on the dark. Without one, a jump to another time or place may take one `aperture` from `edit.joins`, closing on something lit and with no `scene` line under it.
- **Outlined Captions (`ground: outline`, `words_per_block: 3`, `seam-or-lower-safe`):** Inside `y 270–1250 px` (above Reels/TikTok `77–81%` chrome), never duplicating simultaneous `scene` text.
- **Permanent Seed Audio 1.5 SFX Library & Mix (`sfx_policy: minimal`, `native_audio: preserve`):**
  - On Route C cartoon/cutaway stories, sound every visual event from `kit/sounds/CATALOG.json` with `hit_at` on the frame of contact (`scroll-1`, `pop-1/2`, `whip-1/2`, `zoom-in/out-1`, `plunge-1`, `crane-up-1`, `clock-tick-1`, `wipe-flash-1`, `card-slide-1`, `lamp-off-1`, `trapdoor-1`, `page-flip-1`, `scribble-1`, `pencil-glide-1`, `sparkle-1`, `gears-1`, `sub-reveal-1`), minting missing cues permanently via `.venv/bin/python tools/sfx_library.py add --name <stem> --prompt "..."` (`~$0.001`). On non-cartoon references, match the reference's real-material palette (`direct.md` rule 8g; on Route A/B restrict **Kit** SFX to turn `riser`, `impact`, and `<= 1` time-jump `whoosh`). Keep SFX `-10` to `-18 dB` under voice with soft attacks and dry tails.
  - Continuous `voice` (**`openclips-voice`** default, `~2.5` words/s or `165–195 WPM` for Route C) + `audio_pre_s`/`audio_post_s` (`0.3–0.6 s`) on Route A/B + `medium` dark pulse (`music_cues`, `duck_db: -17`) when reference has music. Master to `-14 LUFS` / `-1.5 dBTP`; run `tools/scene_analyze.py` and the visual, speech and sound review in `direct.md` rule 8b before human **Verdict**.

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Safe Zones:** `9:16` (`1080x1920`, `visual_stage` `[60, 180, 1020, 1540]`, shared safe `x 146–910 px`, `y 270–1250 px`, `scene` words `< 1050 px`, eyes `28–37%` on close faces).
- **No Unintended Black Flashes or Slideshows:** Never ship `3+` static stills or `4+` monotonous single-shot clips; never use flat `#000000` end frames or rising promo sheets (`sheet: true`). When writing a `1.2–2.0 s` turn insert under captioned voiceover, make the turn line `3–4` short words bounded by pauses so captions clear both cuts by `>= 0.2 s` (otherwise let the insert match the full spoken turn line).
- **Historical & Ethical Truth:** Never pass generated frames off as archival documentary evidence; frame legends/disputed claims honestly; never generate recognizable likenesses of real people (show historical/living figures from behind, in silhouette, or via places/objects); imply conflict without graphic violence; zero baked-in text/signage/readable letters (`direct.md` rule 8e). Never use retired `veo-3.1`.
