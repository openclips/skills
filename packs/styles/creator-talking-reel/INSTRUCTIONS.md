# Creator Talking Reel Playbook

A real person talks straight into an eye-level camera in a crisp, lived-in studio or home office. This Style Pack implements `production_grammar: explainer_reel` (`realism_tier: documentary_studio`, `look.captions.ground: box`, `look.end_frame: clean_action_pill`, `sound.sfx_policy: minimal`, `sound.native_audio: mute`).

- **Literal Reference Visual Grammar (Mandatory):** When the primary reference is a continuous solo talking-head countdown reel (zero full-screen UI cutaways, one short bold punch-banner on the chest at `y ~ 50–62%`), follow that exact grammar—do NOT invent full-screen UI walls or cram multi-badge banners at the top edge. Place ONE short bold high-contrast punch-banner (`3–5` words, e.g. `#1 ...`) at chest level, keep the presenter full-frame with eye-matched jump-cut punch-ins (`1.0× ↔ 1.15×`), and close over the live gesturing speaker (`clean_action_pill`, never a black sheet).
- **Anti-AI-Slop Presenter & Voice Realism Gate:** When natural gesturing, head movement, and authentic human vocal energy are required, prefer a video model that speaks the line itself, bound to an original `2K` ordinary creator portrait—selected by spoken language per `packs/guides/direct.md` rule 8a (`openclips-video` with `audio_mode: "native"` for `en/es/ko/ja/pt/ms`; Gemini Omni 1.2 / `openclips-omni-flash` for every other language, Serbian/Montenegrin/Bosnian/Croatian included, with Account `dialect` set). For Omni, cut `4–8 s` clips on jump cuts with one shared tone line and zero per-clip delivery words (delivery adjectives like *"teasing"* or *"earnest"* shift pitch by `1–3` semitones across cuts); review speech per clip and regenerate any clip that fails pronunciation or drifts `> ~1` semitone in median pitch. Whenever TTS is used, audition candidates directly against the reference's extracted `stem_speaker.wav` (energy, breath rhythm, WPM) and reject generic announcer reads.

Follow standing craft, Creative Director Gate, Draft-to-Master caching, native platform capabilities (`sheet_notes`, `edit.trims`, full-timeline `tight_cut`, numeric `spelled()`, Account `dialect`, the visual, speech and sound review in `direct.md` rule 8b), and guardrails in `packs/guides/direct.md` and `packs/guides/hooks.md`.

## Audience & Goal

Serves `30–75 s` vertical authority reels (`short-edit`, `9:16`) where a founder, consultant, or creator speaks straight to camera with visible proof under or beside their point. Default **Presenter Mode** is `real_person` (recorded **Consent** required for any real speaker's face and voice).

### Target Verticals & Use Cases

| Vertical | Typical Run | Proof that carries it | Hook kind |
|---|---|---|---|
| B2B founders & executives | Contrarian company lesson or one metric that moved | Real number, or rebuilt product in use under presenter | `contrarian-question`, `concrete-result` |
| Marketing & creative agencies | "The 5 tactics working now" or campaign teardown | One `stat` beat per tactic; creative rebuilt in code before/after | `numbered-promise` |
| Consultants, coaches & educators | One framework in under a minute, or myth vs fact | Framework steps as `list` beat; one real client result | `numbered-promise`, `contrarian-question` |
| Personal brand authority & commentary | Reaction to a claim/news, or story with a turn | Subject rebuilt as `scene` beat; quote card | `contrarian-question`, `proof-in-frame` |

Use another Style Pack when nobody is on camera (`faceless-story`), the software screen is the whole film (`saas-product-demo`), for handheld phone product demos (`ugc-handheld-phone`), tabletop product ads (`product-commercial`), airy daylight clinics (`light-editorial-brand`), or `16:9` long-form (`youtube-editorial`, `natural-studio-presenter`).

## Narrative Blueprints

All three arcs use `short-edit` at `1080x1920` (`instagram/reel`, `tiktok/video`, or `youtube/shorts`). Complete the Creative Director Gate (`packs/guides/direct.md`) first, then pick **Route A** or **Route B**.

### Route A — Account-Supplied Real Camera Footage (Preferred)

- **Tightened Continuous Take:** Name the raw take in `edit.presenter.source` (or keep only some seconds with `edit.trims: [{source, in_s, out_s}]`) and set `tight_cut: true` (`pause_max_s: 0.20`): pauses and repeated takes leave the picture and the sound together, and every other track follows. Read the takes that `render` lists and keep a better one with `edit.audio.keep_takes`. Punch in (`zoom-cut`) on every second or third stress beat; layer proof (`split-top`, `stat`, `list`, or rebuilt HTML `scene` beats with `edit.seam`). Give the same file to `speech` (`source`; numeric `spelled()` handles figures natively).
- **Voice-First Mix (`sound.native_audio: mute`, `sound.sfx_policy: minimal`):** Cutaway clips default to muted so the speaker stays crisp over a `low` bed (`music_cues`, ducked `-16 dB`, `mix_automation`) when the primary reference has music. Enable `native_audio` per cutaway only when its room sound proves the point. Keep SFX to `1–2` soft real-material accents. Optional zero-grain `edit.grade`.

### Route B — Account Photography (or Greenfield) -> Cast -> Picked Keyframes -> Presenter Take & Cutaways

1. **Cast Sheets (`cast` `action: draw`):** Build one `place` plate of the warm `3000 K` lamp-lit room (put sheet-only exclusions in `sheet_notes`) and a consented `presenter-portrait` (`9:16`, eye level, mouth closed). `realism_tier: documentary_studio` preserves natural camera optics and unretouched skin.
2. **Picked Keyframes & Presenter Take (`pick: true`):** Light the first frame from one side with the far cheek ~1 stop darker (never flat/even—flat lighting turns animated skin plastic) and run the `3–4 s` skin probe check (`packs/guides/hooks.md` item 7) before paying for the full take. Record continuous `voice` + `tight_cut: true` + `presenter` (`openclips-avatar-6`: `1080p` uncropped, or `resolution: "2k"` whenever reframed/punched-in; or `openclips-omnihuman` when requested) + `speech` (`says`).
3. **Multi-Shot Proof Cutaways (Optional):** Combine opening `frame` (`Image 1`) + **Cast** `assets` (`Image 2..N`) under unified `imageRole: "reference"` with explicit `scale`, `lighting`, `sound`, `joins`, and `audio_mode: "silent"`.
4. **Resolution Honesty (`720p`/`1080p` vs `480p` sketch):** Keep HeyGen **Presenter Take**s at `1080p`; default final generated `openclips-video` cutaways to `720p` or `1080p`; reserve `480p` strictly for opt-in motion sketches (`1080p` generates fresh footage at full cost; see `packs/guides/direct.md` item 5).

### Arcs

- **A. Hook, proof, ask (`30–40 s`, split-screen trading ref: `38 s`, first cut `2.9 s`):** `0.0–0.3 s` presenter speaking, hook set -> `0.3–2.5 s` claim (`<= 8` words), result number in `accent` by `2.5 s` -> `3.0 s` first `zoom-cut` on stress word -> `3–12 s` proof starts in `split-top` (presenter top, rebuilt product/chart below, caption on seam) -> `12–28 s` two `6–8 s` proof beats with punch-ins every 2nd–3rd cut -> `28–34 s` full-frame takeaway -> `34–40 s` ask + `clean_action_pill` lifting in lower third over the live speaker.
- **B. Numbered countdown (`55–70 s`, numbered-tips ref: `67 s`, single framing):** `0–2.5 s` numbered promise (`"The 5 ..."`) in upper third above head -> `2.5–10 s` why now + item 1 -> each item `~10 s` (item-number chip, at most one `stat` beat above head, 3-word boxed captions with accent chip; jump cuts remove breaths; first hard cut up to `12 s` only while captions update `>= 1/s`) -> last `6–8 s` one-line recap + ask + `clean_action_pill`.
- **C. Contrarian clip (`45–75 s`, interview ref: `16.2` cpm, median shot `2.97 s`):** `0–3 s` chest-height `hook` question card (`<= 9` words) with live captions above, speaker mid-thought -> `3–20 s` setup with punch-ins every `~3 s` -> `20–50 s` story with turn (`<= 1` cutaway/screen beat per `10 s`, `1–3` word captions) -> `50–62 s` close-up insight -> last `6–10 s` ask + `clean_action_pill`.

## Hook & Structure

At `0.5 s`, all four references showed the speaker's face plus written hook (split-screen formula pill on seam with result number at `2.5 s`; upper-third `"The Top 5"` title; chest-height question card + live accent captions; mid-sentence cold open).
1. **Frame 1 is the presenter** mid-thought (sceptical glance or half-smile, never posed smile), eyes in band, speaking immediately—no logo sting, black frame, or greeting.
2. **Hook on screen by `0.5 s`** in ONE shape only: upper-third title above head, chest-height question card, or split-seam formula pill (`<= 8` words, sentence case, stress word in Baskervville italic, rest in Inter).
3. **Proof by `2.5 s`** (number, result, or product in use) and **first cut/punch-in by `~3 s`** (fastest two refs cut at `2.9 s` and `3.3 s`).
4. Prefer `contrarian-question`, `numbered-promise`, `concrete-result`, `proof-in-frame`.

## Visual & Composition

- **Framing (`1080x1920`):** Medium close-up with face `35–40%` width (ref median `38%`), punching in to `~55%` on stress beats. Eyes inside `28–37%` height in every steady frame (ref median `32.7%`, re-verify after punch-ins). Tight headroom; look into lens for direct address, just past for interview excerpts.
- **Light:** One motivated warm `~3000 K` practical lamp or soft side key falling off naturally across the far cheek with eye catchlights. Dark-to-mid frame luminance (ref median `87/255`), never bright and flat; keep one room and light throughout.
- **Palette & Type (`kit/fonts/` only):** Warm room/skin/shadow dominate; `ink` (warm near-black) for boxes/grounds, `paper` (warm off-white) for words, vivid yellow `accent` for ONE element per frame (stressed caption chip, result number, or seam pill).
  - Hook titles & stat numbers: Inter Bold + Baskervville italic (`Cormorant Garamond italic` for Cyrillic) on stress word, upper third.
  - Captions: Inter `760`, `3` words/block, `paper` on `ink` box, stressed word on `accent` chip in `ink` letters.
  - Apply `packs/guides/direct.md` rule 8c: 4–5 word hooks/banners on two balanced lines, `>= 32 px` padding inside boxes/pills, and 2-line lower-third name titles (`~56 px` name / `~30 px` position & company, captions hidden while shown, never stacked with hook title).
- **Layouts (`9:16`):** `split-top` default for proof (ref split at `58%` height, rebuilt HTML `screen`/`scene` below, caption on seam); full-frame for hooks/takeaways; `stat` above head; `hook` card at chest; `list` item chips; `end_card` via `clean_action_pill` in lower third over live speaker (logo, 1-line `headline` as largest type, `url` alone in accent pill—omit `cta` so pill renders `url`; `direct.md` rule 8d). For `16:9` copies (e.g. LinkedIn), use `avatar-right`.

## Editing & Pacing

- **Cut Rhythm (`cuts_per_minute: 16`, `1.3–4.4 s`, default beat `2.85 s` matching ref median `2.86 s`):** Measured rate of vertical cutting refs is `16.1–16.2` cpm (all-network hard-cut median `5.1` because creators trim inside one take). Presenter takes may hold `8–12 s` between punch-ins while captions update. Trim pauses `> 0.20 s` (`pause_max_s`, vertical refs had `<= 1` silence `>= 0.3 s` in minute 1) via full-timeline `tight_cut: true`. Punch in (`zoom-cut`) every 2nd–3rd cut on stress words; hold any Layout `>= 4 s`; reserve blur rush (`0.8 s` rush / `2.0 s` settle) strictly for full-frame cover beats.
- **Captions (`ground: box`, `stress: chip`, `words_per_block: 3`, `seam-or-chin-safe`):** Ride seam during splits, otherwise lower safe zone below chin (refs placed text `58–75%` height). Never cross eyes/mouth or duplicate stage text.
- **Sound (`sfx_policy: minimal`, `native_audio: mute`):** Voice first, compressed cleanly for phone speakers (`2.7–2.9 LU` LRA), mastered to `-14 LUFS` / `-1.5 dBTP`. When primary reference has music (`direct.md` rule 8g), run a `low` bed (`music_cues`, `duck_db: -16`, lift at hook end, `mix_automation` dips under punchlines); otherwise voice alone. At most `1–2` subtle real-material SFX accents (soft wooden knock or card set down on a result number; `whoosh` on blur-rush cover beat only if reference uses one).

## Guardrails

All standing rules in `packs/guides/direct.md` (rules 8a–8g and item 9) apply. Style-specific non-negotiables:
- **Canvas & Eyes:** Default `9:16` (`1080x1920`); re-check eyes (`28–37%`) after every punch-in. Keep every word clear of top chrome, right action rail, bottom chrome, and face.
- **Closing:** End cleanly on `clean_action_pill` over the live speaker—never a dead black frame or heavy dark corporate marketing sheet.
- **Clean Framing & Real-Story UI (`direct.md` rule 8f):** No side-by-side webcam grids, tiny circular frames, blurred footage backgrounds, static blurry screenshots, invented placeholder dashboards, fake progress checkmarks, floating glassmorphism buzzword pills, or baked-in words/logos/readable screens in generated frames (`direct.md` rule 8e). Never use retired `veo-3.1`.
