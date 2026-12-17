# Self-Assembly Reel Playbook

Follow `packs/guides/direct.md` for every core director workflow rule, craft gate, and review discipline.

## Audience & Goal
Built for vertical short-form discovery on TikTok, Instagram Reels, and YouTube Shorts where scroll-stopping visual satisfaction drives watch-through, replays, and saves without voiceover dependency. Every frame shows a space, structure, or setup assembling itself cleanly from bare ground or raw shell to finished reality with zero people and zero hands in frame.

### Cross-Vertical Applications
| Vertical | Viral Transformation Arc | Recommended Route |
|---|---|---|
| Fast Construction & Real Estate | Empty plot -> foundations -> concrete structure -> ventilated facade & glass -> lush park & lighting | Route C (Backward Deconstruction from real architectural render/photo) |
| Renovation & Trades | Bare wall/floor -> framing & hardware -> close-up detail (`crop`/`paste`) -> finished room | Route A (real site steps) or Route B (1 before photo) |
| Interior Design & Staging | Empty concrete shell -> flooring & walls -> custom furniture -> lighting, textiles & plants | Route C (from real finished interior) or Route B (from empty unit photo) |
| Landscaping & Pools | Dirt yard -> excavation & shell -> coping & water -> stone terrace, palms & warm evening light | Route C or Route B |
| E-commerce, Desk & Studio Setups | Bare desk -> acoustic panels -> monitor arm & gear -> cable-clean ambient glow | Route B (with `crop`/`paste` detail inserts) |
| Hospitality, Cafes & Event Spaces | Empty hall -> lighting rig -> tables & florals -> warm candlelit service-ready room | Route C or Route B |
| Automotive & Camper Van Builds | Stripped cargo shell -> insulation & timber framing -> cabinetry -> finished expedition camper | Route B or Route A |

## Hook & Structure
- **Frame-0 Hook (`0.0–3.0 s`):** Place one `stacked-hook-box` widget beat on `edit.beats` from `start: 0.0` to `end: 3.0` with 2 short lines (2–4 words per line, e.g. `["How to build", "Emerald Garden"]` or `["Kako se gradi", "Emerald Garden"]`). The widget renders hard-on at Frame 0 using bundled `tiktok-sans` (`var(--display)`) over Board `var(--ink)` / `var(--paper)` pills at `top_pct: 20.1` (clear of platform top chrome) and cuts cleanly off at `3.0 s`.
- **No running voiceover or subtitles:** Keep `captions.enabled: false` (`captions.ground: none`). The visual assembly IS the narrative; viewers read the 3-second hook and watch every physical layer snap into place.
- **Arc (5 to 7 FLF clips -> 18 to 32 s finished runtime):**
  1. **Clip 1 (`0–3 s`):** Dramatic opening motion right under the hook box (site clearing, foundation pour, or first major structural element rising).
  2. **Clips 2–5:** Escalating physical assembly beats. Insert one deterministic `mode: "crop"` zoom-in -> `mode: "edit"` detail step -> `mode: "paste"` zoom-out when intricate hardware, facade detailing, or interior fixtures need close-up payoff without wide-frame drift.
  3. **Final Clip + Landing Hold:** Final finishes, landscaping, and warm golden-hour or ambient lighting landing squarely on the hero finished state, held cleanly via `hold_s: 1.5` to `2.0` under a crisp `minimal_overlay` end frame (Account logo + short line + URL).

## Visual & Composition
Choose one of three production routes before writing the Plan:

- **Route A (Real Sequential Site Photos):** Use real on-site step photos (`inbox/step01.jpg`..`stepN.jpg`) as `frame` and `end_frame` directly on `video` items. Zero image-generation spend; every pixel matches reality.
- **Route B (Forward Build from Start Photo or Greenfield):** Start from 1 real "before" photo (`source_image: "inbox/before.jpg"`) or an opening `mode: "photo"` still, then chain sequential `mode: "edit"` image items (`openclips-image`, 4 credits each) where each step adds ONE clear physical layer. For close-up detail work, insert a `$0` `mode: "crop"` (`crop: {cx, top, width}`) -> `mode: "edit"` -> `$0` `mode: "paste"` (`paste: {wide, close, from_crop, feather: 0.03}`) so 100% of pixels outside the work zone stay untouched.
- **Route C (Backward Deconstruction from a Real Finished Asset — Best for Real Estate, Architecture & Products):** Start from the real authentic finished photo or architectural render (`inbox/hero-finished.jpg`). Chain `mode: "edit"` steps **backward** stripping one layer per step (`finished -> remove lighting/greenery -> strip facade/glazing -> bare concrete shell -> empty site/plot`). Then wire the FLF `video` clips **forward** (`bare_site -> shell -> structure -> facade -> inbox/hero-finished.jpg`) so the final video lands pixel-perfectly on the genuine Account asset!

### First+Last Frame Video Model Discipline
- **Primary FLF model:** `openclips-wan-video` (`wan-3.0-video`) with `frame` + `end_frame`, `audio_mode: "silent"`, `seconds: 5` (or `4`–`6`). Default final FLF takes to `720p` (`~102 cr`) or `1080p` (`~204 cr`); reserve `480p` (`~51 cr / $0.64` per 5 s clip) strictly for opt-in motion sketches (`720p`/`1080p` generates new takes at full price). Notice `openclips-wan-video` preserves rigid straight metal, concrete, and architectural geometry cleanly without warping.
- **Alternative FLF models:** `openclips-omni-flash` (routes 2 images via `imageRole: "first-last"` at `360p`/`720p`/`1080p`) or `openclips-video` (`seedance-2.5` via `imageRoles: ["first_frame", "last_frame"]` at `480p`/`720p`/`1080p`). Never use retired `veo-3.1`, and never use models lacking `takes.last_frame`.
- **Single-Change Motion Prompting:** Describe ONLY how the new element enters, rises, snaps, or installs from `frame` to `end_frame` with locked tripod camera, zero people, zero hands, rigid physical motion, and no teleporting or morphing.
- **Automatic `$0` FLF QA (`flf_qa`):** Every recorded FLF clip is automatically measured for `start_match`, `end_match`, `max_jump`, `local_max_jump`, and `still_share`. Inspect any clip flagged with `max_jump > 18`, `local_max_jump > 35`, or `still_share > 0.35`, and either trim dead lead/tail seconds (`in_s`/`out_s` — note some FLF models snap across the last 2 frames so `out_s: 4.6–4.9` cleanly removes it) or redo that single take before rendering.

## Editing & Pacing
- **Seamless Boundary Stitching (`drop_last_frame: true`):** Because Clip `k` ends on Step `k+1` and Clip `k+1` starts on Step `k+1`, set `drop_last_frame: true` on every clip except the last so consecutive clips never stutter on a duplicated boundary frame.
- **Kinetic Retiming (`speed` + `in_s`/`out_s`):** Use `speed: 1.25` to `1.65` in `edit.visuals[]` (faster `1.5–1.65x` on structural/repetitive assembly, `1.1–1.25x` on satisfying hero finishes) and trim any static lead-in/tail via `in_s` and `out_s`. Target `2.5–3.8 s` finished screen time per clip.
- **Crisp Upscaling (`sharpen: true`):** Enable `sharpen: true` (or numeric `1.2–1.3` to blend a `480p` preceding clip into a `720p` hero closing clip) on `edit.visuals[]` when rendering `480p` drafts onto `1080x1920` (`instagram/reel`).
- **Final Payoff Hold (`hold_s: 1.5–2.0`) & Daylight End Frame:** Hold the last frame of the closing clip cleanly via `hold_s`. On daylight exterior/architectural footage, set `edit.surface: "dark"` with `edit.end_card: {mode: "minimal_overlay", placement: "top", logo_asset: "<kept_logo_id>", logo_px: 220, headline: "...", subline: "..."}` so white brand marks and text read cleanly over a gentle top scrim instead of washing the bright scene milky white.
- **Audio (`native_audio: mute`, music-only `-14 LUFS`):** Compose one upbeat, rhythmic instrumental track (`music-v2.5`, 115–128 BPM, crisp percussive drive, zero vocals) matched to the total timeline duration (`edit.audio.music_cues`). Keep `sfx_policy: minimal` (optional subtle mechanical clicks only on key lock-in moments, never cheesy whooshes).

## Guardrails
- **One change per step image:** Asking an image edit to jump from bare plot straight to finished building causes hallucinated morphs in the FLF clip. Keep every step incremental and physically plausible.
- **Zero people or hands:** Never introduce workers, passersby, or hands into step photos or FLF motion prompts—self-assembly magic breaks the instant a distorted AI hand appears.
- **Zero camera drift across steps:** Every step image in a wide sequence must preserve exact camera height, focal length, horizon line, and unchanged background elements. On far-end Route C deconstruction steps (e.g. raw empty plot), explicitly list every anchor to keep (curb/sidewalk, sky tone, boundary wall). When running `crop` -> `edit` -> `paste`, instruct the close-up edit to leave a thin untouched margin at the crop box borders so the feathered paste shows zero seam.
- **Zero moodboard contamination:** Keep `include_moodboard: false` (default on `mode: "edit"` and FLF clips) so reference photos never overwrite the real site's geometry or colours.
- **Verify every render:** Always inspect both the step-photo contact sheet before paying for FLF clips AND `render verify` + cut-review strips before delivering the final MP4.

## Narrative Blueprints

### Blueprint 1: Fast Construction & Real Estate (Route C Backward Deconstruction)
1. Start from real finished hero render/photo (`inbox/finished.jpg`).
2. Backward `mode: "edit"` chain: `s_done` (`inbox/finished.jpg`) -> `s_facade` (strip landscaping, pool loungers, warm interior glow -> raw daylight plaza & clean facade) -> `s_structure` (strip facade panels & glazing -> raw reinforced concrete frame & slabs) -> `s_foundation` (concrete foundation & ground slab on graded earth) -> `s_plot` (empty cleared site with natural surrounding hills/trees intact).
3. Forward FLF `video` chain (`openclips-wan-video`, `720p`/`1080p` final or opt-in `480p` sketch, `audio_mode: "silent"`): `c1` (`s_plot -> s_foundation`), `c2` (`s_foundation -> s_structure`), `c3` (`s_structure -> s_facade`), `c4` (`s_facade -> inbox/finished.jpg`), plus optional deterministic `crop` -> `edit` -> `paste` terrace/courtyard detail step.
4. `edit`: `stacked-hook-box` (`0.0–3.0 s`), `speed: 1.3–1.6`, `drop_last_frame: true` on `c1..c3`, `hold_s: 1.8` on final clip, upbeat architectural electronic instrumental (`music-v2.5`), `minimal_overlay` close with Account logo and domain.

### Blueprint 2: Renovation / Interior / Desk Setup (Route B Forward + Crop/Paste)
1. Start from 1 real before photo (`inbox/before.jpg`).
2. Forward `mode: "edit"` chain with 1 detail zoom cycle: `s1` (prep/base layer) -> `s2` (`mode: "crop"` on work zone) -> `s3` (`mode: "edit"` close-up installation) -> `s4` (`mode: "paste"` back into `s1` with zero drift) -> `s5` (final hero finish & warm ambient lighting).
3. Wire 4–5 FLF clips (`inbox/before.jpg -> s1 -> s2 -> s3 -> s4 -> s5`), `stacked-hook-box` (`0.0–3.0 s`), upbeat rhythmic music bed, `hold_s: 1.5`, `minimal_overlay` close.
