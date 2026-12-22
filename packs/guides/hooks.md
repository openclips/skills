---
guide: hooks
title: Cold-Feed Scroll-Stop Hooks, Beat-Map Script Adapter, and Closing Craft
evidence: >-
  Distilled from multi-style production audits across all bundled Style Packs, high-retention
  short-form storytelling studies (4-beat paradox -> contrast -> mechanism -> payoff structure),
  and multimodal reference blueprints. Items 5, 7, 10, 11, 16, and 17 align with the standing
  quality rules in direct.md rule 8, with item 7's default Cast/portrait engine set to
  openclips-gpt-image-sunburst (gpt-image-2.6-sunburst via registry_proxy). Item 19 operationalizes
  Eugene Schwartz's 5-stage buyer awareness framework under OpenClips truth >= 1 and Account-tone rules.
  Item 2 uses the free plan checks exercised by tests/test_script_preflight.py. The timing
  tolerances are editing aids. Viewer retention requires observed performance data.
---
Before locking a script or storyboard, enforce these cold-feed retention rules:

1. **Frame-0 Visual + Verbal Hook (0.0–2.0 s).**
   - Choose Line 1 by buyer awareness (`brief.awareness_stage`, item 19). Skip fades, greetings and generic titles.
   - Pair an unmistakable **Frame-0 visual pattern interrupt** (unexpected object/contrast, striking scale jump, 3D motion reveal, or tight hook headline in the upper band) with a spoken hook that completes its first tension clause inside **`1.8 s`**.
   - On `16:9` YouTube / presenter episodes, integrate the **Hook Thumbnail** concept into `0.0–2.0 s` (or open directly on the tension visual that matches the thumbnail) before settling into the teaching layout.

2. **Reference Beat-Map Script Adapter**
   - Keep approved words verbatim. Watch the whole Reference. Preserve promise, turns and ask. Write the payoff first, then try three openings. Show a real action and result on each step. Return to one telling detail before the ask. Change examples for new topics.
   - Label illustrations and skipped waits. Time real actions and remove unsupported claims.
   - For series, use `style patch` with `manner_patch.script`. Give `beats` as ordered `{role,end}` in cumulative seconds. Add observed `target_wpm` and `hook_mechanism`. `plan route` scales these turns in `script_targets`. A visual cut cannot tell you when the story turns.
   - Run `plan check` with `dry_run: true`. Add `brief.script_beats` rows of `{start,end,role,text,visual}` in seconds. Match the spoken script. Use `hook`, `step` or `proof`, `payoff`, then optional `cta`. Pair `opens` with a later `closes`.
   - Supply `brief.hook_mechanism`, `brief.payoff_beat`, `brief.verified_facts` and, for four-word overlap, `brief.reference_transcript`. Optional `brief.reference_blueprint` overrides Board observations with `target_wpm`, `duration_s`, `hook_window_s`, `hook_mechanism` or `beat_map` rows of `{t0_s,t1_s,role}`.
   - Read `script_preflight`. False `comparisons` signal missing evidence. Aim for observed WPM ±10%. Verify take and claims.
   - Watch each `review_windows` span at phone size. Four consecutive items or reveals and three identical visual directions are review cues. Keep a useful list when every example changes a real decision. Otherwise keep the timing, replace a label with a test and let the viewer see its consequence. A `reveal` inside an open question needs a matching `closes` to count as its answer.
   - Example. Ask which still sells the mug. Let viewers find the tiny person on the rim. Show the real close-up that sells the glaze, then play the two-shot ad. If the brand name disappeared, what could someone repeat today?

3. **4-Beat Narrative Arc for High-Retention Faceless & Explainer Shorts (125–145 words for ~45 s; 75–95 words for ~30 s).**
   - **Beat 1 — Paradox / Contrast Hook (`0–3 s`, 8–14 words):** State a surprising contradiction, hidden cost, or counter-intuitive fact immediately.
   - **Beat 2 — Concrete Escalation (`3–14 s`):** Ground the claim in one specific human scene, tangible number, or real-world contrast (no abstract jargon).
   - **Beat 3 — Mechanism / Proof (`14–34 s`):** Show *how* or *why* it works through escalating visual reveals (3D/2.5D motion diagrams, code-drawn UI interactions, or multi-scale footage inserts—never a frozen chart or talking head for > 5 s).
   - **Beat 4 — Single Payoff & Earned Close (`34–45 s`):** Deliver one memorable reframe that answers Beat 1, then land cleanly in the Style Pack's closing grammar (`kinetic_poster_close`, `minimal_subject_aware`, `depth_reveal_close`, `clean_action_pill`, or `fade_black`).

4. **Spoken Pace & Caption Hygiene.**
   - Target **`165–195 WPM`** for creator, UGC, SaaS demo, and faceless storytelling; **`135–160 WPM`** for luxury cinema, light editorial brand, and calm documentary presenter.
   - Keep every caption block **`<= 6 words`** (prefer `2–4` words on vertical reels), synced word-by-word to Scribe ASR timestamps. Never display a wall of prose or duplicate a giant static headline on top of identical captions.
   - Trim dead pauses `> 0.35 s` (`tight_cut: true`) on voice-led presenters **before** lip-sync video generation so cadence stays tight and avatar spend is not wasted on silence.

5. **Zero-Cost Local Layout & Pre-Verdict Craft Loop.**
   - After assets exist, inspect frames, clear zones, and surface polarity (`light` vs `dark`) for `$0` via `render` (`action: "snapshot"`, `inspect: {at_s, range_s, zoom, review}`) so titles, captions, and closing frames never collide with subjects or drop a black veil over bright daylight footage (optional local checkout CLI: `tools/scene_analyze.py`).
   - Run `render` with `action: verify`, inspect cut strips and listen through the edit. Correct local timing, typography, scrims and framing first. See direct.md rule 8b for the optional Pre-Verdict Critic.

6. **4-Second Interactive Visual State Rule (Zero Static Diagrams or UI Holds).**
   - Never hold a single wide platform diagram, SaaS UI screen, or chart motionless for `> 4–5 s`.
   - Split any `12–20 s` product/architecture explanation into rapid `3–4 s` interactive micro-scenes: `1.3×` macro zooms into active regions, animated cursors clicking buttons, live typing + API response bursts, real-time dual-panel state updates, and brief presenter punch-in cutbacks synced to spoken beats.
   - Size EVERY in-scene label, date banner, parchment scroll, badge, and UI callout for mobile legibility (never tiny fine print that vanishes on a phone).

7. **Viral-Reference Ordinary Casting & Anti-Plastic Presenter Realism (when User Supplies No Avatar).**
   - Use an approved portrait or design an original adult Cast member. Match camera distance, light direction and texture. Change the person, room, props and wardrobe.
   - **Step 1 — Viral-Reference Ordinary Casting.** Use the `sheet.draw` default `openclips-gpt-image-sunburst` (gpt-image-2.6-sunburst via registry_proxy) for recurring `character` and `presenter-portrait` Cast sheets. Describe the observed camera and lighting in words. Keep third-party frames local. For an owned or licensed optical anchor, compare `openclips-nano-banana-pro` at 2K and check the proposed upload in the Estimate. Aim for a lived-in setting, natural skin texture, candid posture, ordinary clothing, unbranded props and closed lips.
   - **Step 2 — Presenter animation.** Compare `plan route` modes before paying. For exact speech, use `openclips-avatar-6` at `1080p` with `openclips-voice` or an owned voice file. Compare `openclips-avatar-6-turbo` for economy. Reserve `resolution: "2k"` for a crop that needs extra detail. For a requested natural performance, `openclips-muse-video-2` accepts up to 30 seconds per take. Check the words and sync at both ends and across any join. Use an authorized portrait and disclose every input.
   - **Skin check before the full take.** Use soft window light with the far cheek about a stop darker. Check texture and eyes at 1:1 on existing material. Only propose a paid `3–4 s` skin probe if it would resolve a specific uncertainty. Show the Estimate first.
   - **Aggressive Cut Cadence:** On high-energy creator reels, cut away from the presenter face every **`2.2–4.0 s`** to eye-matched punch-ins (`1.0× ↔ 1.18×`) and animated proof/metric scenes — never stare at a static AI face uninterrupted for `> 8–10 s`.

8. **Continuous Camera Choreography & Infinite-Canvas World Motion (Zero Static Slides).**
   - Documentary explainers, data breakdowns, SaaS demos, and brand commercials must feel **filmed by a living camera**, never like a sequence of static HTML slides with timid 2% drift.
   - For multi-beat documentary/editorial sequences (`youtube-editorial`, `data-news-breakdown`, `saas-product-demo`), stage archival photos, newspaper clippings, red highlight circles, timelines, maps, and charts inside **one continuous 2.5D/3D virtual camera world**: smoothly glide, pan, push in (`1.0× -> 1.35×+`), pull back to travel (`1.35× -> 0.88×`), and dive into the next focal detail using smooth ease-in-out camera curves. Never stop the camera completely dead during holds—maintain gentle directional drift toward the next destination.

9. **Reference Geometry Lock (Framing & Vertical Text-Band Fidelity).**
   - Always honor the accepted primary reference's exact framing (`framing_mode`) and text coordinates (`headline_y_pct`, `caption_y_pct`) from `reference_blueprint.json`.
   - If the reference is full-bleed `9:16` multi-cam speakers cutting rapidly back and forth, deliver full-bleed `9:16` framing—never shrink it into a small `1:1` horizontal strip boxed between dead black bars. Position headlines and captions inside the reference's measured vertical band (never pinned to the extreme top edge or orphaned in an empty black bottom void).
   - Never accept an outdoor street/vox-pop interview as a reference for an indoor studio podcast Style Pack (`is_street_interview_in_studio`).

10. **Human-Grade Expressive Voice & Audible Melodic Score.**
    - Leave the model unset for `openclips-voice`. Use a supported name such as Eric or Sarah. Direct natural breaths, roughly 0.24–0.36 s on calm documentaries and 0.16–0.22 s on rapid Reels. Check the actual delivery. Keep quiet detail and vocal dynamics intact.
    - When the primary reference has music (direct.md rule 8g), the documentary, explainer, demo, commercial or podcast bed is **audible and genre-matched**, never an inaudible `-80 dB` drone: verify non-silent musical onset (`from_s` where RMS > `-26 dB`) and set the bed under the voice at the level the reference measures (item 16).

11. **Balanced, Velvety Closing Frame (Zero Orphan Words).**
    - Closing headlines break as direct.md rule 8c says (the break written in, never left to `text-wrap: balance` alone; zero single-word orphans like a lone `"STORY"` on a third line), an end frame over footage follows direct.md rule 8d, and the words melt in smoothly (`0.65–0.85 s` velvety `power3.out` reveal with gentle stagger `0.12–0.15 s`)—never slam words in abruptly with jarring bouncy snaps.

12. **Smooth 3D Virtual Camera Physics & Reference-Matched Cadence (`kit/camera_rig.js`).**
    - Never drive documentary/motion-graphics virtual cameras with stop-and-go linear `x/y` + linear `scale` tweens that decelerate to zero velocity at every station and only zoom `0.85×–1.15×`.
    - Use `kit/camera_rig.js` (`OpenClipsCameraRig.attach`) for true Van Wijk–Nuij logarithmic zoom, C1-continuous spline velocity (no stop-start stutter), 3D perspective banking (`rotateX/rotateY`), and velocity-coupled SVG directional motion blur (`feGaussianBlur`) during whip-pans and macro dives.
    - Match the accepted reference's full focal dynamic range (`0.40×` wide overview / rolling timeline ↔ `2.1×–2.4×` macro ink/number dive) and faster visual escalation cadence (one distinct physical/interactive event every `1.2–2.2 s`).

13. **SaaS Product-UI Intake Gate, Real-Result Payoff, & Bounded SFX Hygiene.**
    - For `saas-product-demo` runs, **always request or ingest real product UI screenshots, screen recordings, desired workflow steps, and actual product outputs** before inventing mockups. Never ship generic dark-purple abstract UI cards when real product screens and real output previews exist.
    - Whenever a demo displays an input prompt, workflow step, or upfront price/cost screen, it MUST immediately play or display the **actual finished output result** (e.g., real rendered video clip, real before/after deliverable) right after approval/generation—never show a price card without showing what the user gets.
    - Bound every Kit/UI SFX cue (`end_s` or `max_duration_s` with `0.04 s` fade-out) strictly to the exact visual action window—never let a `2.4 s` typing loop bleed past the last keystroke or across a shot cut into the next scene.

14. **Physical Product Continuity, Emotional Cinema Voice, & Core-Service Visual Authenticity.**
    - Product commercials must strictly obey real-world physics for the featured product across every shot (e.g., a pour-over kettle brews clean dark glossy filter coffee in every cup—never mix foamy espresso crema cups with black filter coffee). Use expressive **`openclips-voice`** (`delivery: "cinematic emotional warm"`) for luxury commercial narration so the voice carries genuine warmth and cinema depth instead of dry monotone announcer reads.
    - Light-editorial service brands (clinics, dentistry, wellness) must visually center their **actual core service** (e.g., bright sunlit dental suite, modern dental chair, warm clinician in crisp scrubs, radiant smile)—never let secondary hospitality perks (headphones, diffusers) crowd out the core business.

15. **Reference Virality, Format-Match, & Anti-AI Gate.**
    - When sourcing viral reference outliers via `account` (`action: scout`), enforce clear engagement thresholds (`min_views >= 10,000` and outlier ratio `>= 2.0×`) and verify format and audio match before adopting a clip as a reference blueprint.
    - Hard-reject low-view non-viral clips (`< 10,000` views), obvious AI-generated slop inside live-action commercial styles (`is_obvious_ai_generated_slop`), and silent music-only/lip-sync montages inside spoken/talking styles (`is_silent_music_only_in_talking_style`).
16. **Reference Audio DNA and original sound effects**
    - Read the Board's `BLUEPRINT` Audio DNA summary (injected automatically in `plan` `action: "guide"`, `topic: "format"` when a `reference_blueprint.json` exists) to align integrated LUFS, Voice-to-BGM dB ratio, BPM/tempo, spoken WPM, and audio archetype. Local checkout operators authoring new Style Packs can generate `audio_dna.json` via the optional CLI helper `tools/audio_analyze.py analyze --video <primary_ref.mp4> --out-dir <dir> --transcribe`.
    - Match the reference's **exact audio archetype, WPM (`±10%`), vocal register/gender, and BGM level** — never inject cheesy stock corporate music when the reference uses clean voice + crisp SFX, and never use a slow dull narrator when the reference uses punchy rapid-fire beats or pure music + tactile ASMR foley.
    - Try the bundled Kit stems in `edit.audio.sfx` first. See SOUNDS in the Format guide for felt-tip strokes, page turns, taps and snaps. If a material sound is missing, describe it in an `openclips-sfx` item and check the Estimate. Let `render` mix to `-14.0 LUFS` / `-1.5 dBTP`.
17. **One Video Model for Person and Product in Product-Interaction UGC (`ugc-handheld-phone`):**
    - Whenever a UGC creator **holds, shows, pours, shakes, opens, or actively interacts with a physical product** on camera, generate the person and the product together in one video model (bound ordinary creator portrait and real product photo) instead of static talking-head avatar engines (which produce plastic skin and cannot physically manipulate props). When the creator speaks in the clip, direct.md rule 8a picks the model: `openclips-video` with `audio_mode: "native"` for its six languages, `openclips-omni-flash` for other languages.
    - Keep UGC text overlays **intentionally raw, informal, and native-app-like** (clean thin white/serif native IG/TikTok text with subtle drop shadow — NEVER glossy agency highlight pills or sleek corporate graphics) and preserve raw handheld camera-mic room acoustics.
18. **Behind-Head Depth Typography & Zero Frame-Flicker / Freeze Audits (`youtube-editorial` & `natural-studio-presenter`):**
    - Whenever large display typography accompanies a framed talking-head presenter, tuck the display text **naturally behind the presenter's head/shoulders** using `adapters/matte.py` foreground alpha cutouts (`z-index`: background < display text < matted presenter foreground) rather than boxing text awkwardly to the sides with empty margins. Pair giant background numerals/headlines with sculpted, subordinate editorial sub-words for cohesive creative motion graphics.
    - Before rendering final delivery, audit dense frame strips (`>= 2–4 fps`) across every camera pan, card handoff, and presenter-to-end-card transition to verify **zero vanishing/flickering elements** mid-pan and **zero frozen avatar frames** entering transitions.
19. **Buyer Awareness-Stage Hook Routing (`brief.awareness_stage`, video & static):**
    - `hook_mechanism` picks *how* attention fires; `awareness_stage` (`packs/guides/hook_rules.yaml`) picks *what enters Line 1 vs. the body*:
      - **`unaware`** *(no felt problem)*: Open mid-scene on 1 person + 1 lived conflict; keep problem and product out of Line 1 (reveal in story). Frame 0 = human tension, no product/logo. (`in_media_res`, `curiosity_gap`, `story`).
      - **`problem_aware`** *(feels symptom, no fix)*: Name 1 checkable symptom in buyer VOC words, call out who it fits, or give a familiar symptom a verified new cause; keep Account name out of Line 1. Frame 0 = visible friction/before-state. (`identity_callout`, `mistake_negativity`, `stakes_cost`; VOC `pains`).
      - **`solution_aware`** *(knows fixes, hasn't picked)*: Name the **category** in Line 1 with a verified speed/result, or rule out tried fixes; save Account name for body. Frame 0 = mechanism/proof contrast. (`contrarian`, `specificity_numbers`, `authority_proof`; VOC `alternatives`).
      - **`product_aware`** *(knows Account, hasn't bought)*: Say the **Account/product name in Line 1** and voice the real objection (price, doubt, fit)—or flip via candid warning ("Don't buy X if…") answered in body. Frame 0 = product on screen. (`contrarian`, `mistake_negativity`; VOC `objections`).
      - **`most_aware`** *(ready to buy, needs why now)*: Lead with the **verified offer** + real reason to act. Statics put the deal in the headline; video makes value tangible (unboxing, price-game, real offer reason). (`timeliness_fomo`, `specificity_numbers`; VOC `buying_intent`, `offer_tags`).
    - **Truth & Tone Gate:** Use the stage mechanics, never hype or shock gimmicks—every cause, speed claim, caveat, and deal reason stays grounded in `verified_facts` (`truth >= 1`) and matches the **Account**'s tone.
