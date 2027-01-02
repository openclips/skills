# Podcast & Interview Clip Playbook

A real conversation, distilled to one sharp thought. This Style Pack implements `production_grammar: talking_clip` (`realism_tier: ugc_raw`, `look.captions.ground: outline`, `look.end_frame: minimal_overlay`, `sound.sfx_policy: none`, `sound.native_audio: preserve`). Use **indoor seated podcast/interview references only** (never outdoor street interviews: `is_street_interview_in_studio` hard-reject). Honour each podcast's actual recording environment honestly—whether a warm tungsten studio set or remote daylight webcam calls—match the reference's framing geometry (rounded `4:5` card on `ink` for `16:9 1080p` recordings, or full-bleed `9:16` when vertical/`1440p`/`4K` angles exist; never a thin letterbox strip with huge dead black bars), keep real microphone audio intact with zero stock SFX, and add a restrained melodic bed (`music_energy: low`, `-18` to `-20 dB` duck) only when the primary reference has music (`packs/guides/direct.md` rule 8g).

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`rights: publisher`, declarative `edit.trims`, full-timeline `tight_cut`, numeric `spelled()`, Account `dialect`, the visual, speech and sound review in `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Turns real podcast episodes and expert interviews into `20–75 s` vertical clips (`short-edit`, `9:16`) and `12–30 min` chaptered conversations (`long-episode`, `16:9`): one complete truthful thought per clip (claim, reason, uncut landing line), authentic microphone presence, visible speaker credentials by `3 s`, and one understated ask pointing to the full episode.

Default **Presenter Mode** is `real_person`. Cut clips from the **Account**'s own recordings with recorded **Consent** for every speaker, OR from public third-party episodes authorized via `cast` (`action: consent`, `rights: publisher`, `source_url`, `scope`—no `self` required; `packs/guides/direct.md` item 9). **Never** fabricate a guest's face or voice or stage an interview that never happened.

### Target Verticals & Use Cases

| Vertical | Typical Run | What carries it | Hook kinds | Blueprint |
|---|---|---|---|---|
| Founder & executive podcasts | `20–45 s` clip of one decision/figure; `16:9` episode cut | Uncut founder insight, sourced figure, 2-line name title by `3 s` | `soundbite-cold-open`, `guest-credential` | Arc A, then C |
| Expert Q&A & industry interviews | `45–75 s` clip: host question into expert answer | Crisp question hook, long uninterrupted answer takes, sourced figure | `host-question`, `claim-title` | Arc B |
| Coaching, medical & legal panels | `45–90 s` qualified answer or panel turn | Credential by `3 s`, speaker's qualifiers preserved, concise 3-point list | `host-question`, `guest-credential` | Arc B |
| B2B authority repurposing clips | `5–10` clips from one episode + `16:9` full conversation | Consistent card geometry, typography, and `minimal_overlay` across series | `claim-title`, `soundbite-cold-open` | Arc A & B, then C |

Use another Style Pack for solo direct-to-camera creators (`creator-talking-reel`), `16:9` evidence video essays (`youtube-editorial`), sunlit teaching studios (`natural-studio-presenter`), faceless stories (`faceless-story`), or software demos (`saas-product-demo`).

## Narrative Blueprints

Complete the Creative Director Gate (`packs/guides/direct.md`) by auditioning `2–3` candidate soundbites for immediate `2 s` tension, a complete thought with turn/reason, and an uncut landing line. Follow **Route A** for all real interviews; reserve **Route B** strictly for supplementary host framing or non-guest context B-roll.

### Route A — Account-Supplied or Publisher-Authorized Real Footage (Primary)

- **Declarative Trims & Rhythm:** Cut one complete thought preserving exact wording and order using `edit.trims: [{source, in_s, out_s}]` (automatic word-timestamp remapping + crossfaded splice, no manual `ffmpeg` pre-cut) and full-timeline `tight_cut` (`pause_max_s: 0.30`, keeping a natural `0.15 s` breath before the landing line). Switch camera angles every `8–12 s` (close guest single -> `2.3–4 s` reverse host reaction or wide two-shot -> close guest single), or use subtle eye-matched punch-ins on single-camera remote calls.
- **Native Mic Audio & Zero Stock SFX (`sound.native_audio: preserve`, `sound.sfx_policy: none`):** Inherits `edit.audio.native_audio.enabled: true` (`80 Hz` high-pass, `0.04 s` crossfades). Bridge angle cuts with `0.15–0.4 s` J/L overlaps (`audio_pre_s`, `audio_post_s`) and per-angle `audio_gain_db` matching. Never add **Kit** SFX (`sfx_policy: none` rejects kind-only entries).
- **Verbatim Captions & Card Scene (`9:16`):** Feed the clip to `speech` (`source`, verbatim `says` with `*asterisks*` on ~1 in 3 blocks; `spelled()` aligns figures automatically) for word-timed outlined captions (`edit.seam: 0.6`). Mount `16:9 1080p` recordings inside a HyperFrames `scene` beat (`1080x1920`, rounded `4:5` card `972x1215 px`, `128 px` corners on `ink`); native vertical or `4K` recordings can run full frame.
- **Optional Bed & Grade:** Add a `low` warm pad/keys bed (`music_cues`, `-20 dB` duck, `mix_automation`) only when the primary reference has music (`direct.md` rule 8g). Keep skin tones honest (zero-grain `edit.grade` only to match mismatched cameras).

### Route B — Supplementary Host Set & Non-Guest B-Roll Only

Strictly for a consented host intro/outro or non-guest studio/context cutaways (desk, notebook, referenced object)—**never** synthesize a guest's face or voice.
1. **Cast Sheets (`cast` `action: draw`):** Build one `place` plate matching the real show's room (`sheet_notes` for sheet-only exclusions), optional `prop` sheets, and—only with recorded **Consent**—the host's `presenter-portrait` (`realism_tier: ugc_raw` matches real camera texture).
2. **Picked Keyframes & B-Roll Takes (`pick: true`):** Pick `2–3` keyframes matching the real recording's lighting, then generate `1–2` multi-shot `video` takes (`6–12 s`, `openclips-video`) combining `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` with `audio_mode: "silent"` (or `"native"` for room air). For a consented host intro/outro only, use `voice` + `presenter` (`openclips-avatar-6` `1080p` default) + `speech`.
3. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Keep HeyGen **Presenter Take**s at `1080p`; default final generated `openclips-video` B-roll to `720p` or `1080p`; reserve `480p` strictly for opt-in motion sketches (`1080p` generates fresh footage; see `packs/guides/direct.md` item 5).
4. **3-Angle Master-Shot Continuity (ADR-0014):** When staging a consented host/studio multi-angle sequence (or syncing multi-cam real cuts), lock spatial continuity across three coordinated angles:
   - *Master Wide Two-Shot:* Establish room geometry, light direction, mic height, and seating left/right positions first (`direction: {composition_stability: locked_off, camera_motion: static}`).
   - *Angle A (Primary Speaker Close Single) & Angle B (Reverse Reaction Close Single):* Derive both close stills/clips from the same room plate + Cast sheet (`frame` + `assets`), preserving identical key-light side and eye-line direction (`continuity_ref`).
   - *`$0` Reuse:* On hook re-cuts, reuse unchanged body angles at `$0` via `reuse_from`.

### Two Speakers, Each With Their Own Words

Give every recording or clip its own `speech` item with its own `says`, and mark the words that a picture, an angle or a name title waits for. Marks have one name in the whole film. They stay on their word when a clip is trimmed or `tight_cut` takes the pauses out, and a repeated question is never taken for a second take.

```json
{"items": [
  {"id": "read-host", "job": "speech", "source": "inbox/host.mp4", "says": "<HOST> And how many kiosks do you have today?"},
  {"id": "read-ana", "job": "speech", "source": "inbox/ana.mp4", "says": "<GUEST> Today we have @{kiosks} forty kiosks. @{/kiosks}"}],
 "edit": {"tight_cut": true,
  "trims": [{"source": "inbox/host.mp4", "in_s": 12.4, "out_s": 15.0}, {"source": "inbox/ana.mp4", "in_s": 15.1, "out_s": 21.0}],
  "beats": [{"id": "count", "device": "stat", "during_selection": "kiosks", "value": "40", "label": "Kiosks"}],
  "caption_roles": {"GUEST": {"ink": "#fdf346"}, "HOST": {"ink": "#f8f2ec"}}}}
```

When both speak in one recording, it is one part: tag the turns with `<HOST>` / `<GUEST>` inside its `says`. `says` may hold the whole recording while the film plays 20 seconds of it. A mark whose word is not in those seconds is refused by name.

### Arcs

- **A. Soundbite Clip (`20–40 s`, `9:16`):** `0.0 s` guest mid-sentence in close single (`4:5` rounded card or full frame, eyes `32–34%`), first 2-word outlined caption on word 1 -> `~1.0–4.0 s` 2-line lower-third name title slides in low in card (~3 s hold) -> `0–10 s` uncut opening take (captions every `0.6–0.9 s`) -> `~10 s` hard cut to `2.5–3 s` reverse reaction or wider angle with `audio_pre_s`/`audio_post_s` J/L overlap -> `13–30 s` close single for core story (sourced figure in upper band for `2.5–4 s` only when no always-on headline runs) -> last `6–8 s` uncut landing line + `minimal_overlay` over final `2.5–3.5 s`.
- **B. Question & Answer (`45–75 s`, `9:16`):** `0.0–3.0 s` host question (`<= 8` words, `host-question`) or guest under upper-band `claim-title`, hard cut to guest at `1.5–3.0 s` -> `3.0–7.0 s` 2-line lower-third name title (~3 s), held `10–12 s` answer takes broken by `2.3–4 s` reverse/two-shot reactions -> last `6–8 s` uncut payoff + `minimal_overlay`.
- **C. Chaptered Conversation (`12–30 min`, `long-episode`, `16:9`, HyperFrames):** Cold open (`0–30 s`, `"opener": false`, `full` -> `avatar-right` at `4 s` with lower-third name title + left-stage ideas `x 96–1152 px` + `list` roadmap) -> `3–6 min` chapters (`2.5 s` `title` opener, fresh left-stage visual every `6–8 s`, `full` spans `6–15 s` for exchanges, `<= 60%` full-speaker share) -> takeaway (`full`), concise ask, and `minimal_overlay`.

## Hook & Structure

- **Frame 1 is a real speaker mid-sentence** (voice speaks from frame 1—never cover art, logo sting, or *"welcome back"*). First 2-word outlined caption lands on word 1 (`<= 0.5 s`, hook `<= 8` words).
- **Credentials early:** Two-line lower-third name title arrives ~1 s after the first caption and holds `~3 s`.
- **Hold the opening take** `8–12 s` (or cut `1.5–3 s` after a host question). Prefer `soundbite-cold-open`, `host-question`, `claim-title`, `guest-credential`.
- **Structure:** Complete thought: Claim -> Reason/story (preserving every qualifier) -> Uncut landing line -> `minimal_overlay`.

## Visual & Composition

- **Two `9:16` Compositions (Pick One Per Clip):**
  1. *Framed `4:5` card (default for `16:9 1080p`, studio or remote webcam):* `972x1215 px` card (`x 54–1026`, `y 250–1465`, `128 px` corners, zero border/shadow) on `ink` (`#0c0908`), eyes `32–34%`, `<= 1.3×` crop. This is the layout that cleanly carries an always-on headline.
  2. *Full frame (native vertical or `4K 16:9`):* Fills `1080x1920` with eyes `32–34%`; full-bleed punch-ins allow a hook banner for the opening seconds only.
- **Zones (`1080x1920`):** Upper band `y 280–440 px` (`x 180–900`) holds the headline alone over a soft top `ink` gradient; name titles sit low in the card as lower-thirds (`~y 1338–1441 px`); face zone 100% clear; chest captions ride `edit.seam: 0.6` (`~1152 px`, verified via `tools/scene_analyze.py`); nothing below `y 1465 px` (social chrome).
- **Light (`ugc_raw`):** Preserve filmed camera lighting honestly—warm `3200 K` tungsten key with matte charcoal depth on studio episodes, or natural room daylight on remote webcam episodes. Boom mic stays below the chin.
- **Palette & Outlined Typography (`kit/fonts/` only):**
  - Captions (`ground: outline`, `stress: accent`, `words_per_block: 2`): `paper` (`#f8f2ec`) Inter `800` edged with `ink` (`#0c0908`) outline, stressing ~1 in 3 blocks in lemon yellow `accent` (`#fdf346`, `17.1:1` on `ink`; never yellow on porcelain `paper`, `1.05:1`).
  - Upper-band hook titles: Inter `800` (`56–60 px`) + Baskervville italic (`Cormorant Garamond italic` for Cyrillic) in `accent`; balanced 2-line break on 4–5 words (`direct.md` rule 8c). Figures `96–104 px` tabular, min `34 px`.
  - **Name Title (`direct.md` rule 8c):** Exactly TWO lines—name and surname (`~56 px`, Inter `800`), then position and company (`~30 px`)—as a lower-third over the lower card/table, left-aligned on the speaker's side over a soft dark gradient, ~1 s after caption 1, held `~3 s`. Never shrink name titles below phone readability (`~31 px`/`24 px`) or stack them into a multi-line top block with the headline. Keep one caption face/size throughout, clear of faces, hands, mic, and props (`>= 32 px` padding inside cards/pills).
- **Closing (`look.end_frame: minimal_overlay`):** Omit `sheet`, `bullets`, `cta`; supply `logo_asset`/`logo_file`, concise `headline` (*"Watch the full conversation"* — largest type), and `url` as its own element (`<= 4` elements, nothing the speaker just said; `direct.md` rule 8d).

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 5`, `2.3–13.8 s`):** Hold main speaker `6–14 s`, hard-cutting (`transitions.default: hard-cut`) to `2.3–4 s` reverse/wide reactions (or subtle punch-ins on remote single-cam) when thought turns—zero zoom transitions, whips, or flashes. Tighten pauses `> 0.30 s` (`pause_max_s`), keeping `0.15 s` landing breath.
- **Outlined Captions (`ground: outline`, `words_per_block: 2`, `seam-or-chin-safe` at `edit.seam: 0.6`):** Captions drive tempo while the camera holds; never duplicate caption text with an upper-band title/list.
- **Native Dialogue & Zero Stock SFX (`sfx_policy: none`, `native_audio: preserve`):** Dialogue and studio/room presence lead with `0.15–0.4 s` `audio_pre_s`/`audio_post_s` J/L overlaps and matched speaker loudness. Add a `low` pad/keys bed (`music_cues`, `-20 dB` duck) only when the primary reference has music (never drums/vocals). `sfx_policy: none` forbids stock **Kit** SFX (`whoosh`/`tap`/`click`/`chime` blocked by `plan check`). Master to `-14 LUFS` / `-1.5 dBTP`; review visuals, speech and sound under `direct.md` rule 8b.

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Eyes:** `9:16` (`1080x1920`, drawn words `x 180–900 px`, `y 280–1250 px`); `16:9` (`1920x1080`) for `long-episode`. Keep eyes `28–37%` across every cut (relaxing to `32–35%` on moving close webcams, where upper-band titles stay on one line of `4–5` words inside `y 280–372 px` clear of the face box). On single-angle remote recordings, tighten only pauses `> 0.6 s` at thought turns, keep emphatic pauses inside the landing line, and alternate `1.0x` / `1.15–1.25x` card zooms at cuts instead of multi-camera switches.
- **Consent & Truthful Attribution:** Cut clips only from owned recordings with recorded **Consent** or public episodes authorized under `rights: publisher` (`source_url`, `scope`). Never generate a guest's face/voice, stage a fake conversation, splice words to alter meaning, or drop medical/legal/financial qualifiers.
- **Zero Stock SFX or Rising Sheets:** Never add **Kit** SFX (`sfx_policy: none`) or set `edit.end_card.sheet: true` (`end_card_style_conflict`); never end on a dead black card or network-icon grid.
- **Clean Frames:** No pre-word-1 cover art/stings, no persistent handles/badges (logo belongs in `minimal_overlay` only), no blurred pillarbox backgrounds, tiny circles, or stacked webcam grids, and no readable notebooks/screens in B-roll (`direct.md` rule 8e). Never use retired `veo-3.1`.
