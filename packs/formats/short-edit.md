---
format: short-edit
kind: video
title: Multi-clip short edit for Reels, Shorts and TikTok
videos: [0, 8]
parts: [hook, pacing, clips, captions, sound, look]
evidence: >-
  Designed for short-form video production across Instagram Reels (`instagram/reel`), YouTube Shorts
  (`youtube/shorts`), and TikTok (`tiktok/video`). `videos: [0, 8]` allows 0 generated clips (for
  footage-only or still-driven cuts) up to 8 multi-beat clips in one short edit, pairing board style
  consistency, Cast asset sheets, and platform safe-zone discipline.
---
A short vertical edit of 0 to 8 generated clips, stills or own footage in one Board's Style, for
Instagram Reels, YouTube Shorts and TikTok.

For faceless graphics, set `faceless: true` in `plan route`. A plain-text brief becomes the topic. Reserve
`brief.goal` for an audience goal such as `views` and describe the visual payoff in `brief.payoff_beat`.
Use `items: []` with timed `edit.beats` containing Kit widgets or offline HTML scenes, such as
`{"widget":"kinetic-type-swap","widget_vars":{"mode":"spotlight","words":["One photo","Five openers"]},"start":0,"end":3}`.
Show one action and result. For a consistent illustrated bottle, can or box, use a single `product-stage`
beat with `silhouette`, `label` and timed `words`. Use actual product media for a likeness.
Use `start` and `end` in seconds for each beat. A beat can also use `at` with `duration_s`.
Consecutive widgets with only durations play in sequence. Phrases swap at equal intervals by default.
Nested `at` times are absolute unless the list starts at 0 and fits inside a later beat, in which
case the list uses offsets from that beat. The free path goes from `plan check` to `render`. A Board with `production_grammar: code_animation`
or a plan with `brief.faceless: true` or `brief.clone_mode: motion_graphics_clone` rejects new video and Presenter Take charges unless
`brief.live_action_reason` explains a specific performance that code or existing material cannot supply.

For a recording that the person filmed, set `edit: {"presenter":{"source":"inbox/me.mp4"},"tight_cut":true}` and
`items: [{"id":"words","job":"speech","source":"inbox/me.mp4","language":"en"}]`. Its picture and sound are cut
together, its sound is the voice, and `visuals` lay cutaways over it. The transcript gives captions and finds
lines said twice. With `items: []` only the pauses go, for $0.00.

When adding product inserts to a routed performance, keep both takes in the cut list. For example,
`"visuals": [{"item":"take1"},{"source":"inbox/product.png","kind":"image","duration_s":2},{"item":"take2"}]`.
An explicit `source` overrides a generated item. Give the insert its own slot. Reuse a
presenter file that you already have, without a new Presenter Take.

1. `sizes` names the delivery canvas. Without an `edit`, match the clip's shape and resolution.
   - For `instagram/reel`, `tiktok/video` or `youtube/shorts` use `9:16` at `720p` or `1080p`. Name the
     channel: the hook and the captions then use the room that it really leaves free. A tall film in
     bare pixels (`720x1280`) keeps them in the part that is free on all of them.
     `480p` is for requested rough sketches at native size. A `480p` to `1080p` stretch gives a
     `low_resolution_upscale` warning. A new resolution means a new full-price generation.
     Check the Estimate for cached Cast sheets, keyframes, Presenter Takes, music and transcripts.
   - A local assembly can use any channel size. A `cinematic_film` Board warns about three
     or more stills with no clips (`slideshow_mismatch`).
2. Give each `video` item `seconds` (supported by the chosen video model), `shape`, `resolution`,
   and ordered `shots` whose `seconds` sum to the clip's length. Prefer 2–3 choreographed
   multi-shot takes (`10–15 s`) with per-shot `scale` (`ews`, `ws`, `ms`, `cu`, `macro`),
   `lighting`, and `sound`, plus item-level `joins` (`after_shot`, `kind`, `anchor`, optional
   `sound_bridge`) and `audio_mode` (`native`, `silent`, `speech`) instead of stacking 4+ slow
   single-shot clips (`monotonous_screensaver` warning). Name approved Cast assets in `assets` by
   id (or combine a picked opening `frame: "<image-id>"` (`pick: true`) with Cast `assets` on
   models supporting `as_reference_with_pictures`). With default prompts, keep asset descriptions
   and the Board's Style out of `seen`.
   For **Kling 4.0** with `direction.prompt` set to `authored`, write the visual direction in
   `shots` and place Cast in the opening still. See the eight-second example on the first page
   of `plan` with `{"action":"guide","topic":"direct"}`.
   When generating human talking-head or close-up face clips with `openclips-omni-flash`,
   prefer starting from a picked scene still via `frame: "<image-id>"` (`pick: true`) rather than
   passing a bare face reference alone in `assets`.
3. Pace for retention, hook text, and end card: open with an immediate visual hook in the first
   2 to 3 seconds, keep each shot focused on one clear action, and include both an opening hook
   overlay (`edit.beats` at `start: 0` with `placement: "top"`, or `brief.frame0_text` which
   auto-synthesizes a Frame-0 hook beat) and a closing `edit.end_card` (a kept board `logo` asset
   attaches automatically when `logo_asset`/`logo_file` are omitted). Pass `edit.auto_hook: false`
   or `edit.end_card: {"enabled": false}` only when intentionally skipping them. Leave the
   platform's safe band clear for captions and on-screen graphics.
4. Native audio, Presenter Takes & auto-captions (optional): add a `voice` item (`text`,
   `language`, optional `voice_id`/`delivery`) for narration, an optional `presenter` item
   (`audio_ref: "<voice-id>"` or `audio_source`, `asset: "<cast-portrait-id>"` or picked `frame`,
   optional `motion_prompt`, `resolution`, `model`) for an audio-synced talking-head Presenter Take
   (automatically wired into `split-top` on 9:16 or `avatar-right` on 16:9), a `music` item
   (`prompt`, `seconds`, optional `sections`) for a composed instrumental bed, and a `speech` item
   (`ref: "<voice-or-presenter-or-video-id>"` or `source: "<workspace-path>"`, `language`, and
   `says`: the script it says, so that the captions keep its spelling and stops) for word-level
   ASR timestamps. `render` automatically hydrates boxed captions from the `speech` transcript,
   aligns the music drop to the hook end, ducks the bed under speech, and masters to `-14 LUFS`.
5. Scenes, Widgets & Semantic Anchors (optional): `edit.beats` may hold declarative motion-graphics
   beats for a 1080x1920 canvas. For a Kit widget set `widget` and `widget_vars`. See `context.video_widget_schemas`.
   For custom motion, write an offline scene inside the Account and time it with
   `{"id":"demo","device":"scene","scene":"scenes/demo.html","media":[],"start":0,"end":4}`.
   Put the root under `<template>` with `data-composition-id="demo"`, `data-width="1080"` and
   `data-height="1920"`. Register its seekable timeline at `window.__timelines["demo"]` in the
   template's script. Use the bundled `OpenClipsTimeline`, Board tokens and Kit fonts, with type
   at least 30 px. Keep every dependency local. HyperFrames combines scenes, captions,
   visuals, and `edit.end_card` cleanly in one pass (see `EDIT` above for all `edit` keys, `sfx`
   stems, and Semantic Anchors `@{name}...@{/name}` / `@{name!}` with `during_selection` /
   `at_moment`). A scene that draws its own split (such as the product above the presenter) names
   its seam in `edit.seam`, as a share of the height (such as `0.4`), or as steps `[[seconds,
   share], ...]` when the split moves (such as `[[0, 0.375], [7.7, 0.167]]` while a phone fills the
   frame from 7.7 s): when the board's captions go on the seam, each caption sits on the seam in
   force at its start. Keep every word inside the size's safe box, and inspect cuts or HTML scenes
   for `$0` via `render` (`action: snapshot`, `inspect: {range_s: [t0, t1], step_s: 0.25}`).

After `plan` (`action: check`) passes, follow `next`: the Estimate and the person's yes, `generate`, `job`,
`render`, and a `verdict` in the person's words.

```json
{"version": 1, "kind": "video", "format": "short-edit", "board": "<the board's id>",
 "sizes": ["720x720"],
 "items": [
  {"id": "hook", "job": "video", "seconds": 6, "shape": "1:1", "resolution": "720p",
   "assets": ["mug"],
   "shots": [
    {"seconds": 2, "seen": "Close-up of the red mug landing on a timber counter as steam rises.", "camera": "fast push in"},
    {"seconds": 4, "seen": "Hands pour rich espresso into the red mug in bright morning light.", "camera": "steady handheld"}]},
  {"id": "payoff", "job": "video", "seconds": 6, "shape": "1:1", "resolution": "720p",
   "assets": ["mug"],
   "shots": [
    {"seconds": 6, "seen": "The red mug rests beside a fresh pastry on a sunlit table.", "camera": "slow pull back"}]}],
 "edit": {
  "beats": [
   {"id": "open-hook", "device": "hook", "placement": "top", "start": 0.0, "end": 2.5,
    "headline": "Morning starts here."}],
  "end_card": {
   "headline": "Brew better at home.",
   "url": "roaster.example"}}}
```

```json code_animation
{"version": 1, "kind": "video", "format": "short-edit", "board": "<the board's id>",
 "sizes": ["instagram/reel"],
 "items": [],
 "edit": {
  "beats": [
   {"id": "open-hook", "widget": "kinetic-type-swap", "start": 0.0, "end": 3.0,
    "widget_vars": {"mode": "spotlight", "words": ["Morning starts here.", "Roasted at 6 AM."]}},
   {"id": "closer", "widget": "glass-title", "start": 3.0, "end": 6.0,
    "widget_vars": {"headline": "Brew better at home.", "kicker": "Fresh roast"}}],
  "end_card": {"enabled": false}}}
```
