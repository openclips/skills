# Light Editorial Brand Playbook

A real smiling expert or client speaks at eye level in bright, airy ivory daylight while careful macro shots prove one step and its result. This Style Pack implements `production_grammar: editorial_brand` (`realism_tier: editorial_cinema`, `look.surface: light`, `look.captions.ground: none`, `look.end_frame: minimal_subject_aware`, `sound.sfx_policy: minimal`, `sound.native_audio: preserve`).

- **True Light-Mode Warm-Paper Polarity (`look.surface: light`):** Captions and closing overlays use soft warm-paper scrims and dark `ink` typography—never drop a black vignette or dark gradient over bright daylight footage.
- **Core-Service Authenticity Rule:** Visually center the brand's actual core service in the majority of shots (e.g., for a dental studio, show the sunlit architectural suite, sleek modern chair, warm clinician in crisp scrubs, and radiant healthy smile—never let lifestyle perks like headphones or diffusers replace the core service). Pair expressive **`openclips-voice`** voice delivery with `tools/scene_analyze.py` (`$0`) so `minimal_subject_aware` lands cleanly in the uncluttered region of the closing frame.

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`cast keep`, `branded-prop`, `sheet_notes`, `edit.trims`, `tight_cut`, numeric `spelled()`, Account `dialect`, the visual, speech and sound review in `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `15–40 s` vertical films (`short-edit`, `9:16`) and `3–6 min` widescreen consultations (`long-episode`, `16:9`) for trust-led **Account**s—clinics, dermatology, wellness studios, clean lifestyle products, and modern architecture/B2B teams. Default **Presenter Mode** is `real_person` (recorded **Consent** required). Real clinical or cosmetic results come exclusively from the **Account**'s own footage (**Route A**).

### Target Verticals & Use Cases

| Vertical | Typical Run | Proof that carries it | Hook kind |
|---|---|---|---|
| Medical clinics, dentistry & aesthetics | One treatment step-to-result, or clinician answering one question | Continuous real macro footage, real client outcome with **Consent**, approved fee on light paper chip | `process-to-result`, `name-and-price`, `client-result` |
| Dermatology, skincare & wellness | 4–5 step kinetic ritual or expert explaining one ingredient/protocol | Tactile daylight ritual beats, natural texture, mechanism diagram on light paper card | `routine-promise`, `expert-explains` |
| Clean fashion, beauty & lifestyle | Styling routine, atelier detail, or material craft story | Tactile macro of weave/seam/finish, piece worn in daylight, `3–4 s` closing hold | `routine-promise`, `client-result` |
| Modern corporate B2B & architecture | Founder/architect explaining one design choice detail-to-space | Material sample/joint macro -> sunlit finished space; verified figure on paper card | `expert-explains`, `process-to-result` |

Use another Style Pack for dark lamp-lit creator reels (`creator-talking-reel`), raw handheld home phone reviews (`ugc-handheld-phone`), hard-lit studio tabletop ads (`product-commercial`), software demos (`saas-product-demo`), twilight architectural hospitality (`cinematic-showcase`), dark narrated stories (`faceless-story`), or `16:9` virtual studio/documentary (`natural-studio-presenter`, `youtube-editorial`).

## Narrative Blueprints

Complete the Creative Director Gate (`packs/guides/direct.md`) first—skip dry clinical checklists—keeping scale contrast across establishing space, eye-level expert/client medium, and tactile macro proof. Choose **Route A** or **Route B**.

### Route A — Account-Supplied Real Daylight Footage (Preferred; Mandatory for Clinical Outcomes)

All clinical, dental, skin, or body before-and-after results MUST come from Route A with recorded **Consent**.
- **Selection & Rhythm:** Trim cleanly with declarative `edit.trims: [{source, in_s, out_s}]` (or `edit.visuals` `in_s`) and full-timeline `tight_cut: true` (`pause_max_s: 0.30`). Hold calm expert/result frames `4–5 s` intercut with `1.6–2.5 s` macro process details across `>= 3` scales (`ws` airy room, `ms` eye-level expert/client, `cu`/`macro` careful hands/texture).
- **Native Audio, Calm Score & Minimal SFX (`sound.native_audio: preserve`, `sound.sfx_policy: minimal`):** Inherits `edit.audio.native_audio.enabled: true` (`80 Hz` high-pass, `0.04 s` crossfades). Bridge cuts with `0.25–0.5 s` `audio_pre_s`/`audio_post_s` J/L overlaps. When the primary reference has music (`direct.md` rule 8g), lay a `low` bed (`music_cues`, `-18 dB` duck, `mix_automation`); cap SFX at `1–2` soft real-material accents on paper card arrivals (`page-flip-1`, card set down—zero whooshes on cuts). Optional zero-grain `edit.grade`.

### Route B — Account Photography (or Greenfield) -> Cast -> Picked Keyframes -> Video / Presenter Takes

1. **Exact Product Binding & Unified-Light Cast Sheets (`cast` `action: keep` / `draw`):** Keep exact raster product photos via `cast` `action: keep` (`rights: mine|licensed|reference`) to bind directly in `image`/`video` `assets` and draw a `branded-prop` sheet (`packs/sheets/branded-prop.md`) for real labelled consumer packaging (`prop` for unmarked items). Draw one airy daylight `place` plate (sheet-only exclusions in `sheet_notes`) and a consented `presenter-portrait` (`mouth closed`, airy side daylight). `realism_tier: editorial_cinema` holds clean daylight and natural skin without phone-camera noise or pore distortion.
2. **Picked Opening Keyframes (`image`, `pick: true`):** Pick the cleanest daylight framing with uncluttered pale negative space before paying for video.
3. **Video Takes, Spoken Delivery & Unreadable Mockups:**
   - Build **2–3 multi-shot `video` takes** (`8–14 s`) combining opening `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` (`openclips-video` for rooms/hands/objects; `openclips-omni-flash`/`openclips-kling` for faces), with `scale`, `lighting`, `sound`, `joins`, `audio_mode: "native"`, and `continuity_ref`.
   - For voice-track expert delivery, use continuous `voice` + `tight_cut: true` + `presenter` (`openclips-avatar-6` `1080p` default or `openclips-omnihuman`) + `speech` (`says`); spoken-in-clip takes follow `direct.md` rule 8a + Account `dialect`.
   - **Closed-Folder / Unreadable Mockup Rule (`direct.md` rule 8e):** Stage every form, chart, printout, and monitor closed, edge-on, or side-view (never top-down blank forms or readable model-drawn screens). Inspect every shot at full size and verify no synthetic document text is readable.
4. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Keep HeyGen **Presenter Take**s at `1080p`; default final `openclips-video` takes to `720p` or `1080p`; reserve `480p` strictly for opt-in throwaway motion sketches (`1080p` generates fresh footage at full cost; see `packs/guides/direct.md` item 5).

### Arcs

- **A. Process-to-Result & Kinetic Sensory Ritual (`15–20 s`, `9:16`):** Never collapse a product/skincare film into 4 slow `4.5 s` still-lifes of a stationary bottle dead-center!
  - *8–10 kinetic beats (`1.4–2.2 s` each) with physical verbs:* Frame 0 mid-action (pump burst, mist, water & lather, linen towel reach, balm absorbing matte in raking light, oblique tilt placement, gallery pull-back, poised hero close).
  - *`ANGLES` + Orientation Law:* Every cut changes BOTH camera angle/lens/height AND product orientation; spend the lone square-to-lens front-on upright bottle frame **once** on the closing hero reveal.
  - *`SUPPORT` & `HANDS` Law:* Name what supports the product (hand contact or named stone/plinth); on skin, ONE hand applies while the other limb receives (prevents 3-hand artifacts).
  - *Branded Packaging Fidelity:* Never strip real packaging into a blank generic bottle/tube—bind official packshots via `cast keep` + `branded-prop` (preserving authentic amber glass, cream paper labels, caps, and typography), inspect full-res frames, and if a label is fixed in post, surface-track and prove in a pack-locked crop or keep the model's label (`direct.md` rule 8e).
  - *Arc:* `0.0–3.5 s` (`ecu`/`macro`) immediate physical action -> `3.5–12.5 s` (`1.5–2.2 s` kinetic ritual beats, `~74–92 BPM` minimalist arpeggio + original water/pump/linen ASMR) -> `12.5–18.0 s` (`ws` pull-back -> lone square-to-lens hero) over warm ivory `#F7F3EC` landing cleanly on charcoal `#231A17` `minimal_subject_aware` typography.
- **B. Expert Answer, Proof, Ask (`30–40 s`, `9:16`):** `0.0–3.7 s` (`ms`) expert at eye level (`30–35%`), mid-sentence (`<= 7` words bare captions) -> `3.7–8.0 s` light `paper` mechanism card (`scene`, `ink` drawing + sky-blue `accent` fill on stress word) -> `8.0–17.0 s` two `4.5 s` macro/daylight proof shots (or 4 calm `4–4.5 s` routine steps with small paper chips) -> `17.0–25.0 s` expert (`3.5 s`) + verified figure paper card (`4.5 s`) -> `25.0–34.0 s` finished space/result (`4.5 s`) + expert takeaway (`4.5 s`) + `minimal_subject_aware`.
- **C. Chaptered Consultation (`3–6 min`, `long-episode`, `16:9`, HyperFrames):** Expert in `avatar-right` (`openclips-avatar-6` `1080p` or filmed) with light `paper` proof sheets (`20 px` corners, `ink` type, one `accent` fill) on left stage (`x 96–1152 px`, right `40%` card, bottom `18%` captions). Chapters: Cold open (`15–25 s`, `"opener": false`), What it is (`40–60 s`), Who it is for (`30–45 s`), Process (`60–90 s`, macro with presenter `off`), Cost/aftercare (`30–45 s`), Next steps (`20–30 s`, closing on `minimal_subject_aware`). Keep `full <= 15 s`, `<= 60%` full-speaker share, new visual every `7–8 s`.

## Hook & Structure

- **Frame 1 is real work or a real expert** (macro underway, sunlit result, or expert mid-sentence—never a logo sting, black frame, or greeting). Readable by `0.5 s` (`<= 7` words, bare or light paper chip). Calm first hold `2.5–4.0 s` (up to `5.5 s` for continuous macro; kinetic `1.4–2.2 s` beats in Arc A). Prefer `process-to-result`, `name-and-price`, `client-result`, `routine-promise`, `expert-explains`.
- **Structure:** Claim -> Proof (`60%` of film) -> Calm takeaway & single ask (`15–20%`) -> `minimal_subject_aware`.

## Visual & Composition

- **Framing (`1080x1920` / `1920x1080`):** Expert/client (`ms`) eye-level, straight on, face `35–45%` width on `9:16`, eyes `28–37%`, generous pale headroom (never a corner box over footage). Macro (`macro`/`cu`) keeps action in `y 20–45%` so the lower band stays clean for captions/chips; hands enter from bottom/sides. Airy space (`ws`) keeps true verticals and generous ivory negative space.
- **Motivated Airy Light (`editorial_cinema`):** Diffuse daylight (`5000–5600 K`, target luminance `160–210/255`), open shadows, clear catchlights, preserved white highlight detail (coats/porcelain/linen never clip flat).
- **Palette & Bare Typography (`kit/fonts/` only):**
  - `paper` (`#f9f5f0` porcelain ivory) bare captions (`ground: none`, `inter-variable` `600`, `4` words/block) with stressed word in soft sky blue `accent` (`#a5cff0`, lum `0.59 >= 0.55`), over calm lower tonal contrast—zero dark boxes.
  - Light paper `scene` cards (`20 px` corners, `0.4–0.6 s` calm ease-out rise, first frame visible) use `ink` (`#231a17` espresso, `15.7:1`) on `paper`, reserving `accent` strictly for bars/fills/step dots (**never `accent` text on `paper`**, `1.5:1`). On `9:16`, avoid dark built-in `hook`/`title`/`stat`/`list`/`text`/`screen`/`cards` beats.
  - Headings pair Inter Bold + Baskervville italic (`Cormorant Garamond italic` for Cyrillic); apply `packs/guides/direct.md` rule 8c (2-line 4–5 word headings, `>= 32 px` padding inside cards/pills, 2-line lower-third expert name title `~56 px`/`30 px` with captions hidden).
- **Closing (`look.end_frame: minimal_subject_aware`):** Omit `sheet`/`bullets`/`cta`; supply `logo_asset`/`logo_file`, calm `headline`, and `url`.
  - **Clinic/Contact End Frame (`direct.md` rule 8d):** Draw as a paper `scene` beat over the closing shot: logo, ask as largest type (`~84 px`), phone number alone in a filled brand-colour pill (`~50 px`), address on its own line (`~42 px`), `<= 4` elements, nothing the voice just said—never a crammed 5-item stack.
- **Static Posts (`static-social`):** Bright picked stills in `over-picture` or `carousel-slide`, zero baked-in image text.

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 12`, `1.6–7.0 s`):** Hold expert/result/paper cards `4–5 s`, macros `1.6–2.5 s`, single process takes `5.5–7.0 s` (kinetic product rituals run `1.4–2.2 s` per Arc A). Hard cuts only (`transitions.default: hard-cut`); trim pauses `> 0.30 s` (`pause_max_s`) via `tight_cut: true`. Inspect cut strips tightly—1-frame dark flashes are glaring in a bright film.
- **Bare Captions (`ground: none`, `stress: accent`, `words_per_block: 4`, `seam-or-lower-safe`):** Stay `<= 65%` height on Reels, clear of eyes/mouth, never duplicating paper card text.
- **Native Audio, Calm Score & Minimal SFX (`sfx_policy: minimal`, `native_audio: preserve`):** Voice leads cleanly in one warm take with `0.25–0.5 s` `audio_pre_s`/`audio_post_s` J/L overlaps. When primary reference has music (`direct.md` rule 8g), run a `low` bed (`music_cues`, `duck_db: -18`, `mix_automation`); cap SFX at `1–2` soft real-material accents on paper card arrivals (never whooshes/impacts on cuts). Master to `-14 LUFS` / `-1.5 dBTP`; run the visual, speech and sound review in `direct.md` rule 8b before human **Verdict**.

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Contrast:** `9:16` (`1080x1920`, safe `x 146–910 px`, `y 270–1250 px`); `16:9` (`1920x1080`) for `long-episode`. Never set `accent` text on `paper` (`1.5:1`), never drop black scrims over bright footage, never set `edit.end_card.sheet: true` (`end_card_style_conflict`), never cut to a dead black card.
- **Clinical Proof & Compliance:** Never generate before-and-after results for teeth, skin, body, health, or finance (real **Account** footage + **Consent** only); no beauty filters, skin smoothing, synthetic neon washes, fake 5-star review cards, or invented SaaS overlays; never generate a figure posing as a real clinician/client; follow approved medical/ad claims without guarantees or invented prices.
- **Clean Framing & Mockups:** No corner presenter boxes, tiny circles, blurred pillarbox backgrounds, readable forms/charts/monitors (`direct.md` rule 8e), or baked-in text. Keep hand-entering cues strictly on close-up/macro shots (`[cu, macro, hands]`), ask for a locked-off camera on end holds (add subtle push in edit), never ask for condensation drips across a labelled pack, and name both the specific clinical probe and screen image explicitly in medical shots. Never use retired `veo-3.1`.
