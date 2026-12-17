# Slot-Swap Contract, Clone Mode Routing & Style Board Graduation

Consult this reference at Step 3 (mode routing and slot confirmation) and Step 6 (graduating a reusable **Board**) of `openclips-viral-clone`.

## 1. Clone Mode Auto-Router (4 Production Lanes)

Confirm the `clone_mode` detected in `reference_blueprint.json` before proposing replacements:

| `clone_mode` | When it applies | Preserved structure | Brand replacement path |
|---|---|---|---|
| `talking_head_edit_clone` | Person speaking to camera with jump cuts, punch-ins, captions, and graphic/B-roll inserts | Exact cut cadence, punch-in rhythm (`1.0x <-> 1.18x`), caption y-band/timing, behind-head typography (`adapters/matte.py`), insert beats | User's own footage (`edit.trims` + `tight_cut`), OR ordinary **Cast** portrait + `heygen-avatar-6` (`2K`) on `eleven-v4` / `gemini-3.8-flash-lite-tts`, OR direct on-camera speech routed by spoken language (`seedance-2.5` for EN/ES/KO/JA/PT/MS; `gemini-omni-1.2-flash` for SR/CG/HR/BS and all other languages) |
| `motion_graphics_clone` | Kinetic typography, UI/SaaS product demos, charts, explainers, 2.5D/3D worlds with no primary talking head | Exact beat durations, camera choreography (`kit/camera_rig.js`), palette polarity, measured font heights, easing curves, transition vectors | Rebuilt interactive HTML/CSS/GSAP/SVG scenes + `kit/video/widgets/` + real product UI captures / **Account** numbers & hex palette + Seed Audio 1.5 / Kit tactile SFX |
| `product_ugc_clone` | Handheld creator holding, pouring, unboxing, or demonstrating a physical product | Frame-0 friction/action hook, handheld framing, raw native-app captions (thin sans/serif, zero glossy agency pills), natural room acoustics | Exact raster product photos (`cast keep`) + `branded-prop` **Cast** sheet + single-model person+product generation (`seedance-2.5` or `gemini-omni-1.2-flash` per language — never static avatar + floating prop) |
| `cinematic_broll_clone` | Camera-led visual story, luxury brand, travel, architecture, or faceless narrative montage | 3+ framing scales (`ews`/`ws`/`ms`/`macro`), kinetic life inside every frame, lighting polarity, music/foley cadence, minimal closing frame | Account's own moving footage OR unified-lighting keyframe board (`pick: true`) anchored to **Cast** place/prop sheets -> 2–3 choreographed multi-shot takes (or single-shot takes for hero vehicles/products) + `audio_mode: "native"` |

## 2. Interactive "What to Swap" Slot Matrix

Before calling `plan` (`action: check`), convert `swappable_slots` (or `beat_map` + `steal_for_brand`) into one scannable table and wait for the person's choices:

| Window | Reference Slot | Preserved Mechanic | Proposed Brand Swap (`ACCOUNT.md` / `Cast`) | Mode (`ai_writes` / `mine` / `upload` / `generate`) | Est. Cost |
|---|---|---|---|---|---|
| `0:00–0:02` | Opening hook claim + title | 2-line contrast, hard cut at `1.8s` | Brand-truth hook aligned to `awareness_stage` | `AI writes` / `Type` | `$0.00` |
| `0:02–0:06` | On-camera presenter / hero | `1.15x` punch-in at `3.4s`, eyes `32%` | Account presenter / ordinary Cast + voice | `Upload` / `Generate` | `$X.XX` |
| `0:06–0:14` | Proof screen / product UI | 3–4s interactive state changes, `1.3x` zoom | Rebuilt HTML product UI or real screen capture | `Upload` / `HTML ($0.00)` | `$0.00` |
| `0:14–0:20` | Closing payoff & CTA | Minimal overlay / action pill (`<= 4` items) | Account offer, logo (`cast keep`), URL | `AI writes` / `Type` | `$0.00` |

**Slot-Swap Rules:**
- Every slot in `stays_behind` is forced to swap—never offer `"Keep original"` for third-party logos, voices, faces, music, or copyrighted footage.
- Quote every `Generate` row with two decimal places (`$X.XX`) and roll the exact total into `plan` (`action: check`) before spending.
- Reuse approved body/presenter/music assets across hook, awareness-stage, or language variants automatically via `plan` (`action: variants`, `run: <source_run>`, `plan: {variants: [...]}`) or explicit `reuse_from: {run, item}` (`$0.00`).

## 3. Graduating the Cloned Video into a Reusable Style Board

Once `Run #1` passes verification and receives an accepted human **Verdict** (or immediately in **Mode B — Extract Style Only**), distill its invariants onto the **Board** so every future topic reproduces the look and feel automatically:

1. **`style.md` via `style` (`action: learn`, `style_parts`):**
   - `drawn` (`<= 80` words): camera/capture style or motion-design grammar, framing scales, subject placement.
   - `colours` (`<= 30` words): surface polarity (`dark` / `light` / `mixed`), measured palette roles, warmth/saturation feel.
   - `finish` (`<= 80` words): lens optics, lighting direction, skin/surface texture, grade contrast, clean grain note (positive CTLT craft; zero creator/brand names).
   - `avoid` (`<= 25` words): hard exclusions only (watermarks, baked-in synthetic print, glossy stock tropes).
   - `feel` (2–4 words): emotional/editorial mood.
2. **`manner.yaml` & `look` via `style` (`action: learn` / `patch`, `manner_patch`, `look_patch`):**
   - Lock measured `cuts_per_minute`, `median_shot_s`, `target_wpm`, `transitions.default`, `captions` (band y-position, font scale `>= 30 px`, highlight accent, switch style), `sound` (`target_lufs: -14`, `duck_db`, `music_has_drums`, `archetype`), `look.end_frame`, and `direction` axes.
3. **`INSTRUCTIONS.md` (Playbook) via `style` (`action: patch`, `playbook_mode: replace_section`):**
   - Write a compact reusable **Series Playbook** containing:
     - *Clone Mode & Hook Grammar* (`0.0–2.5s` opening pattern + Frame-0 visual requirement).
     - *Beat Skeleton* (ordered beat roles with target durations and visual change cadence).
     - *Swappable Slot Schema* (which slots a new brief must supply each episode).
     - *Motion, Typography & Audio Constants* (distilled absolute px, ease curves, SFX cues, WPM).
     - *Guardrails (`stays_behind`)* (what never enters any episode).
4. **Multi-Reference Series Refinement & Pack Promotion:**
   - When 2–3 references of the same style are analyzed onto one **Board**, keep only mechanics that recur across references in `manner.yaml` and `INSTRUCTIONS.md`, demoting one-off topic quirks.
   - After 2–3 accepted **Run**s prove the **Board**, offer `style` (`action: draft_pack`) to promote it into a team/catalog **Style Pack**.
