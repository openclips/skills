# Audio DNA Matching & Sound Design Recipe

Load this reference during Step 3 and Step 4 of `openclips-viral-clone` so the cloned video and graduated **Board** match the acoustic energy, pacing, and sound archetype of the **Reference** without ever reusing copyrighted audio — using **only `OPENCLIPS_API_KEY`** (zero extra vendor keys required).

## 1. Extract Objective Audio DNA (`deep_audio: true` — `$0` Local by Default)

- Run `account` (`action: scout`, `sub_action: deconstruct`) with `deep_audio: true`. On single-key (`OPENCLIPS_API_KEY`) and zero-key setups, OpenClips automatically runs the **`$0.00` local FFmpeg + numpy spectral Audio DNA analyzer** — **no `BYTEPLUS_API_KEY` is required**.
- Read these measured targets from `telemetry.audio_dna` / `reference_blueprint.json` -> `audio_dna`:
  - **Spoken pace (`wpm`):** Match within `±10%` by sizing word count to duration (`words ≈ target_wpm × (duration_s / 60)`) and choosing matching TTS pacing.
  - **Vocal register (`vocal_register`):** Align Account voice choice (`openclips-voice` / `eleven-v4` / `gemini-3.8-flash-lite-tts`) to the energy and register that fits the format (`bhs_male` Eric/`Charon`, `bhs_female` Sarah/`Leda`, etc.), respecting Account `language` and `dialect`.
  - **Audio archetype (`archetype` / `music_has_drums`):**
    - `voice_plus_sfx_only` (no BGM in reference): keep **zero music bed** — do not inject generic background music.
    - `voice_over_music`: generate an original instrumental music track matched to measured `bpm`, mood, and drum presence (`avoid: drums, percussion, vocals` when `music_has_drums: false`).
    - `music_plus_foley` (wordless visual hook/product): sync cuts to measured music onsets (`land_lift_at_s` / `land_end_at_s`) and layer tactile diegetic foley.
  - **Voice-to-BGM separation (`voice_to_bgm_db`):** Set `manner.yaml` `sound.duck_db` so the bed sits cleanly under voice (typically `-14` to `-20 dB`, never `< 8 dB` masking speech and never `> 28 dB` inaudible on phones).

## 2. Audition Pacing Before Full Generation

- On voice-led clones (`> 25s`), verify the opening `0–3s` hook timing first: first spoken word must land at or earlier than the reference's `speech_start_s` (cold-feed target `<= 1.0s` with zero dead intro silence).
- Enable `edit.tight_cut: true` (`pause_max_s: 0.16–0.22` for rapid reels, `0.24–0.34` for calm explainers) before generating any **Presenter Take** so avatar spend is never wasted on dead air.

## 3. Real-Material & Frame-Locked SFX Layering

- Start from bundled real-material **Kit** stems (`page-flip-1`, `scroll-1`, `pencil-glide-1`, `scribble-1`) when the reference uses paper/editorial foley, or generate custom SFX (`sfx` plan items, which automatically route through `openclips-sfx` using `OPENCLIPS_API_KEY`) naming material, action, and mic distance.
- Bound every UI/transition SFX cue (`end_s` or `max_duration_s` with `0.04s` fade-out) strictly inside its visual beat so typing/whoosh sounds never bleed across a cut.
- Keep SFX tucked roughly `10–17 dB` below voice (`~1 cue/s` max on dense motion explainers; zero synthetic whooshes/chimes in calm cinema styles).

## 4. Mandatory Sound & Speech Verification

- Master every delivery to **`-14.0 LUFS` (`±2.0 LU`)** and **`<= -1.5 dBTP`** (hard fail above `-1.0 dBTP`).
- When optional Critic credentials are configured (`context.capabilities.paid_layer2_review.ready`), run `render` (`action: verify`, `critic: true`, `critic_modes: ["speech", "sound"]`) on non-English spoken clones after approval.
- Automated checks never substitute for listening: always ask the person to listen before recording an accepted **Verdict**.
