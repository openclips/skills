# Dark Narrative Documentary Playbook

Follow `packs/guides/direct.md` on every video plan.

## Audience & Goal
Built for suspenseful documentary episodes, true-crime reconstructions, investigative explainers, and character-driven dark stories in **16:9** (`youtube/video-1080p`) or **9:16** (`instagram/reel`, `tiktok/9x16`). Goal: sustain atmosphere, visual continuity, and emotional tension without bright studio wash, jarring AI cuts, or synthetic social-ad gimmicks.

## Hook & Structure
1. **Cold Open (0–5 s):** Start inside the decisive physical moment (an eerie room detail, a quiet human gesture, or a single stark documentary fact) instead of a presenter greeting.
2. **Production Routes (Route A vs Route B):**
   - **Route A (Real footage):** Trim Account-supplied documentary footage with `edit.trims`, preserve ambient room tone with J/L overlaps (`audio_pre_s`, `audio_post_s`), and keep `native_audio: preserve`.
   - **Route B (Generated dramatization):** Anchor every scene to picked opening keyframes (`frame`) and **Cast** sheets (`assets` / `imageRole: "reference"`) rather than disconnected text-only clips.
3. **Escalating Beats (4–8 s per shot) & Quiet Close:** Alternate wide establishing geography, tight character/action beats, and tactile physical inserts, ending cleanly on `fade_black`.

## Visual & Composition
- **Motivated practical light only:** Name the single real light source in every shot (`lighting: "only lit by cool blue laptop screen glow in a pitch-dark room"`). Never inject studio key fill or daylight windows.
- **Explicit camera direction:** State exact camera movement per shot (`camera: "slow push-in toward her profile"`). Shot camera and lighting override generic Style prose.
- **Identity & wardrobe continuity:** Keep permanent appearance (face, hair, complete head-to-toe outfit including pants and footwear) in **Cast** `what`. Keep temporary scene-specific states (injuries, props held for one beat, lighting) in the shot's `seen`, never in global Cast identity.
- **Unreadable screens and papers:** Keep documents, phones, and laptop displays angled away or softly out of focus so AI models never generate garbled text.
- **Optional moodboard:** Set `include_moodboard: false` on keyframe and clip items whenever strict shot-specific dark lighting or exact Cast continuity matters.

## Editing & Pacing
- **Preserve native sound (`native_audio: preserve`):** Keep diegetic room tone, footsteps, breathing, and in-scene dialogue intact during assembly (use `audio_pre_s` / `audio_post_s` for natural J/L sound bridges across cuts).
- **In-scene dialogue with ambience:** For characters speaking inside the scene (whispering to another person, muttering at a screen) rather than addressing the viewer, set `to_camera: false` alongside `says` and specify room ambience in `shots[].sound`.
- **Resolution honesty (`720p`/`1080p` vs `480p`):** Default to `720p` or `1080p` for shots you intend to ship. Reserve `480p` strictly as a disposable motion/timing sketch—moving from `480p` to `1080p` generates brand-new video footage at full `1080p` cost rather than upscaling the same take in place.
- **Pre-assembly 4-fps QA:** After every clip completes, inspect `shots_measured` (catch unexpected mid-clip cuts on single-shot clips) and open the `$0` `contact_sheets` strip to verify prop continuity, hand-object contact, gaze, and lighting before assembling.

## Guardrails
- Never fabricate real-person accusations, unverified forensic claims, or copyrighted archival footage.
- Never use retired video models (`veo-3.1`); pick spoken video models by language (English/Spanish/Korean/Japanese/Portuguese/Malay on `openclips-video`; BHS and other languages on `openclips-omni-flash`).
- Master audio to `-14 LUFS` and `<= -1.5 dBTP`, avoid generic whoosh/chime Kit SFX, and record clip-level human **Verdict**s on every rejected or accepted take.
