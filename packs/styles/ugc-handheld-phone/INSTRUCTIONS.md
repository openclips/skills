# UGC Handheld Phone Playbook

A real-feeling person films a find, test, or honest warning on their own phone in natural window daylight. This Style Pack implements `production_grammar: ugc_authentic` (`realism_tier: ugc_raw`, `look.captions.ground: box`, `look.end_frame: minimal_overlay`, `sound.sfx_policy: none`, `sound.native_audio: preserve`). Arm's-length selfies cut straight to high-angle hands-on-product shots on jump cuts, preserving raw phone room tone and handling foley with zero stock SFX. Open with an immediate `placement: upper` cold-feed visual hook (`packs/guides/hooks.md`), protect real packaging via exact raster product photo binding (`cast keep`) + `branded-prop` (`keep_label`), cast virtual presenters via **Viral-Reference Ordinary Casting** (`hooks.md` Rule 7: `openclips-avatar-6` `2K` `expressiveness: "less"` + `openclips-voice` + full-timeline `tight_cut: true` for voice-track **Presenter Take**s; spoken-in-clip takes follow `packs/guides/direct.md` rule 8a), sync word-by-word captions, and close via `minimal_overlay`.

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`cast keep`, `branded-prop`, `sheet_notes`, `edit.trims`, `tight_cut`, numeric `spelled()`, Account `dialect`, the visual, speech and sound review in `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `15–75 s` vertical social ads and organic posts (`short-edit`, `9:16`) that feel like an authentic friend's phone video rather than a polished commercial. Default **Presenter Mode** is `virtual_figure` (generated **Cast** presenter who demonstrates features honestly and never poses as a real customer with personal results); real creators use `real_person` with recorded **Consent**; hands-only footage uses `footage_only`.

### Target Verticals & Use Cases

| Vertical | Typical Run | Proof that carries it | Hook kind |
|---|---|---|---|
| E-commerce & DTC consumer brands | One chore solved, "3 finds" countdown, or unboxing (`15–35 s`) | Product working in real hands, after-state held `2–3 s` | `product-in-action`, `honest-rating` |
| Skincare, cosmetics & wellness | Texture test, morning routine, or honest breakdown (`20–45 s`) | Real texture on hand in window light; before/after strictly from real **Account** footage with **Consent** | `honest-rating`, `concrete-result` |
| Supplements & fitness | Daily stack, taste test, or training check-in (`20–45 s`) | Scoop, mix, and first sip in continuous action; one real number from the label; what it is and how it is taken, never "I take it" or "my hair" from a generated presenter | `insider-warning`, `honest-rating` |
| Mobile apps & local services | "Three taps to..." or handheld visit (`20–40 s`) | App rebuilt in code as interactive HTML `scene` beat; real handheld visit | `insider-warning`, `concrete-result` |

Use another Style Pack for warm lamp-lit founder talking reels (`creator-talking-reel`), hard-lit studio tabletop ads (`product-commercial`), airy clinical films (`light-editorial-brand`), full software demos (`saas-product-demo`), faceless stories (`faceless-story`), or `16:9` episodes (`natural-studio-presenter`, `youtube-editorial`).

## Narrative Blueprints

Complete the Creative Director Gate (`packs/guides/direct.md`) first—speak like a friend, never ad copy—then pick **Route A** or **Route B**.

### Route A — Account-Supplied Real Phone Footage (Preferred; Mandatory for Personal Results)

All personal skin, body, health, or before-and-after proofs MUST use Route A with recorded **Consent**.
- **Selection & Rhythm:** Cut cleanly with declarative `edit.trims: [{source, in_s, out_s}]` (or `edit.visuals` `in_s`) and full-timeline `tight_cut: true` (`pause_max_s: 0.25`) so frame 1 opens mid-action or mid-sentence. Alternate arm's-length selfie stretches (`2–3 s` between jump cuts) with high-angle hands-on actions (`0.8–1.5 s`/step) and close proof holds (`2–3 s`) across `>= 3` scales (`ms` selfie/room, `cu` hands + product, `macro` texture/after-state). A photo between phone clips takes `camera: "handheld"` in `edit.visuals`, so that it does not stand still among them.
- **Pure Native Phone Audio & Zero Stock SFX (`sound.native_audio: preserve`, `sound.sfx_policy: none`):** Inherits `edit.audio.native_audio.enabled: true` (`80 Hz` high-pass, `0.04 s` crossfades). Bridge jump cuts with `0.08–0.25 s` `audio_pre_s`/`audio_post_s` J/L overlaps and `audio_gain_db`/`audio_mute` balancing. Add a `low` bed (`music_cues`, ducked `-20 dB`) only when the primary reference has music (`direct.md` rule 8g). Never add **Kit** SFX (`sfx_policy: none` rejects kind-only entries). Optional zero-grain `edit.grade` only for exposure matching.

### Route B — Account Photography (or Greenfield) -> Cast -> Picked Keyframes -> Video / Presenter Takes

1. **Authentic `ugc_raw` Cast Sheets (`cast` `action: keep` / `draw`):** Keep exact raster product photos via `cast` `action: keep` (`rights: mine|licensed|reference`) to bind directly in `image`/`video` `assets`, and draw a `branded-prop` sheet (`packs/sheets/branded-prop.md`) for real labelled packaging (`prop` for unmarked items). Draw `presenter-portrait` (`9:16`, chest-up, closed mouth) and one lived-in home `place` plate (counter, vanity, sofa; sheet-only exclusions in `sheet_notes`). `realism_tier: ugc_raw` keeps 24mm phone optics, deep focus, window daylight, and unretouched skin.
2. **Picked Opening Keyframes (`image`, `pick: true`):** Apply the camera-roll test—pick the candid, most believable natural frame rather than the glossiest render.
3. **Video Takes & Spoken Delivery:**
   - **Spoken Product-Interaction UGC (Mandatory):** Whenever the creator talks while holding, showing, shaking, opening, pouring, or using a physical product, generate talking + handling together in ONE video model bound to the ordinary portrait + exact product photo (never a static talking-head avatar engine). Spoken language picks the model per `packs/guides/direct.md` rule 8a (`openclips-video` with `audio_mode: "native"` for `en/es/ko/ja/pt/ms`; Gemini Omni 1.2 / `openclips-omni-flash` for every other language, with Account `dialect` set). For Omni multi-clip reads, cut `4–8 s` clips on jump cuts (2 short sentences each, one shared tone line, zero per-clip delivery words, every start frame derived from one picked still), check pronunciation and dialect on each clip, and keep readable small print out of spoken clips. Any post-gen label fix must be surface-tracked and proved in a pack-locked crop of every frame (`<= ~0.3 px` residual jitter); where a turning container cannot be locked cleanly, keep the model's label (`direct.md` rule 8e).
   - **Hands-on sequences:** Build **2–3 multi-shot `video` takes** (`6–14 s`) combining opening `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"`, with `scale`, `lighting`, `sound`, jump-cut `joins`, `audio_mode: "native"`, and `continuity_ref`.
   - **Voice-track Presenter Takes (no product handling):** Continuous `voice` + `tight_cut: true` + `presenter` (`openclips-avatar-6` `1080p` / `2k` with `expressiveness: "less"` or `openclips-omnihuman`) + `speech` (`says`).
4. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Keep HeyGen **Presenter Take**s at `1080p`; default final `openclips-video` takes to `720p` or `1080p`; reserve `480p` strictly for opt-in throwaway motion sketches (`1080p` generates fresh footage at full cost; see `packs/guides/direct.md` item 5).

### Arcs

- **A. Find in Action (`15–25 s`, `9:16`):** `0.0–1.2 s` (`cu`) product already working in real hands, hook (`<= 8` words) on frame 1, cut by `1.2 s` -> `1.2–9.0 s` `5–7` brisk action shots (`0.8–1.5 s`) carried by native product sound -> `9.0–13.0 s` (`macro`/`cu`) clean daylight after-state held `2–3 s` -> `13.0–18.0 s` casual ask over moving hands + `minimal_overlay` over final `2.5–3.0 s`.
- **B. Selfie Warning, Proof, Ask (`30–45 s`, `9:16`):** `0.0–2.3 s` (`ms`) arm's-length selfie mid-reaction (`eyes 28–37%`), insider line (`<= 8` words) on frame 1 -> `2.3–6.0 s` (`cu`) hands-on cutaway or rebuilt HTML app `scene` while voice continues -> `6.0–32.0 s` alternate `2–3 s` jump-cut selfies with `2–4 s` proof cutaways -> `32.0–40.0 s` payoff + casual ask + `minimal_overlay`.
- **C. Honest Rating Run (`45–75 s`, `9:16`):** `0.0–2.8 s` (`cu`) hands reaching into grouped items with rating promise -> `6–10 s`/item held high-angle hands-in-action takes (captions updating every `<= 2 s`) progressing good -> best -> last `6–8 s` optional `list` ranking + ask + `minimal_overlay`.

## Hook & Structure

- **Frame 1 is already moving:** Product working in hands or face mid-reaction speaking word 1—zero logo sting, blank frame, or greeting.
- **Short conversational hook (`<= 0.5 s`):** `<= 8` words (`hooks.max_words`), sentence case, one stressed word on teal `accent` chip. First cut `<= 1.2 s` (hands-only) or `<= 2.5 s` (selfie); visible proof by `3.0 s`. Prefer `product-in-action`, `honest-rating`, `insider-warning`, `concrete-result`.
- **Structure:** Hook (`0–3 s`) -> Tangible proof (`65–75%`) -> Payoff + single casual friend-to-friend ask (`15–20%`) -> `minimal_overlay`.

## Visual & Composition

- **Framing (`1080x1920`):** Selfie (`ms`) arm's length, phone just below eye level, face `~40%` width, eyes `28–37%`. Hands & product (`cu`/`macro`) high handheld tilt over lived-in home counter/vanity/sofa, spanning `60–90%` width, one action per shot. One home location held in `place` plate.
- **Honest Daylight Optics (`ugc_raw`):** Soft window daylight + warm room fill (luminance `121–157/255`, median `140`), deep phone-camera focus, unretouched skin—zero glossy bokeh or beauty filters.
- **Palette & Native Captions (`kit/fonts/` only):**
  - Captions (`ground: box`, `stress: chip`, `words_per_block: 4`): `paper` (`#f8f6f1`) Inter `700` on `ink` (`#1a1714`) boxes with stressed word on teal `accent` (`#34e3c3`) chip in `ink` letters (patch `accent` if product is teal/green). Match raw native IG/TikTok text energy (`tools/audio_analyze.py analyze --transcribe` on primary reference—avoid glossy corporate nutrition cards or agency highlight pills).
  - Beat text pairs Inter Bold + Baskervville italic (`Cormorant Garamond italic` for Cyrillic); apply `packs/guides/direct.md` rule 8c (balanced 2-line 4–5 word hooks, `>= 32 px` padding, clear of face/hands/product).
- **Beats & Closing (`look.end_frame: minimal_overlay`):** Full-frame footage with boxed chip captions is default. Rebuild app screens as HTML `scene` beats (never built-in `screen` on `9:16`); use `split-top` only when presenter and proof must share frame (`eyes 28–30%`, never empty lower stage `> 1 s`). `minimal_overlay` omits `sheet`/`bullets`/`cta` (logo omitted if product already shows it, ask largest type, address on its own native line or plain brand-colour pill, `<= 4` elements; `direct.md` rule 8d).

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 18`, `0.8–5.6 s`):** Strictly jump cuts (`transitions.default: jump-cut`)—zero dissolves, whips, or flashy zooms. Product steps `0.8–1.5 s`, selfie stretches `2–3 s`, held hands-on takes up to `6–10 s` only while hands move and captions update `<= 2 s`. Trim pauses `> 0.25 s` (`pause_max_s`) via `tight_cut: true`.
- **Boxed Captions (`ground: box`, `stress: chip`, `words_per_block: 4`, `seam-or-chin-safe`):** Inside shared safe box (`y 270–1250 px`, above Reels `65%` bottom safe line), never over eyes/mouth or duplicating beat text.
- **Native Audio & Strictly Zero Stock SFX (`sfx_policy: none`, `native_audio: preserve`):** Voice, raw phone room tone, and tactile handling sounds lead with `0.08–0.25 s` `audio_pre_s`/`audio_post_s` J/L overlaps. Add a `low` bed (`music_cues`, `duck_db: -20`) only when the primary reference has music (`direct.md` rule 8g). `sfx_policy: none` forbids stock **Kit** SFX (`whoosh`/`tap`/`click`/`swipe`/`chime` blocked by `plan check`). Master to `-14 LUFS` / `-1.5 dBTP`; run the visual, speech and sound review in `direct.md` rule 8b before human **Verdict**.

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Mandatory A/V Mouth-Occlusion Check:** Inspect `4 fps` strips around every drink, sip, bite, application, and jump cut against Scribe timestamps. Spoken dialogue MUST NEVER overlap frames where a mug, bottle, food, or hand covers the mouth (cover with a clean hands-only B-roll cutaway or re-shoot).
- **Canvas & Eyes:** `9:16` (`1080x1920`, safe `x 146–910 px`, `y 270–1250 px`); verify eyes `28–37%` on strips (essential under `virtual_figure`).
- **No Stock SFX or Corporate End Sheets:** Never add **Kit** SFX (`sfx_policy: none`) or set `edit.end_card.sheet: true` (`end_card_style_conflict`); never end on a dead black frame.
- **Honest Proof & Clean Frames:** Never generate skin/body/health/income before-and-after results (real **Account** footage + **Consent** only), fake 5-star review cards, invented customer testimonials, or glossy AI studio polish; a `virtual_figure` never poses as a real customer or resembles a real person; keep generated frames free of unreadable labels/receipts/screens except real product labels bound via `cast keep`/`branded-prop` (`keep_label`), or live real-capture/faithful app interfaces tracked onto phone screens (`direct.md` rule 8e). Never use retired `veo-3.1`.
