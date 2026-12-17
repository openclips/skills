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
A short-form video edit combining 0 to 8 generated clips (plus optional reference stills or first
frames) built from one board's style, Cast sheets and manner rules, targeting Instagram Reels,
YouTube Shorts and TikTok.

Write the plan with 0 to 8 `video` items (and optional `image` items for picked first frames or
title plates).

1. `sizes` names the delivery resolution(s) matching the clips' `shape` and `resolution` (or the target delivery canvas when `edit` is present).
   - For vertical 1080p delivery (`instagram/reel`, `tiktok/video`, `youtube/shorts`, all
     `1080x1920`), set each clip's `shape` to `"9:16"` and `resolution` to `"720p"` (standard) or
     `"1080p"` (master) so the picture stays sharp. Upscaling `"480p"` (`480x854`) onto `1080x1920`
     triggers a `low_resolution_upscale` warning because the 2.25x stretch softens footage and text.
   - **Optional Draft (480p) -> Human Verdict -> Master (1080p) protocol:** Only when validating
     rough motion and pacing cheaply first, set `seedance-2.5` (`openclips-video`) `video` items to
     `resolution: "480p"` (matching `sizes` to `"480x854"` / `"480x480"` when no `1080p` master is
     needed yet; HeyGen **Presenter Take**s remain at `1080p`). After `render` (`action: both`) and
     an approving human `verdict`, promote the **same** run via `plan` (`action: check`, `run: "<run-id>"`)
     upgrading only the `video` items to `resolution: "1080p"`: content-addressed caching
     automatically reuses Board Cast sheets, picked keyframes, Presenter Takes, and music tracks
     (`pays: false`) and bills only the 1080p video takes.
   - When `videos` is 0 (footage-only or still-only assembly), any channel size record applies; on a
     Board with `production_grammar: cinematic_film`, 3+ stills with 0 video clips emits a
     `slideshow_mismatch` warning before spend.
2. Give each `video` item `seconds` (supported by the chosen video model), `shape`, `resolution`,
   and ordered `shots` whose `seconds` sum to the clip's length. Prefer 2–3 choreographed
   multi-shot takes (`10–15 s`) with per-shot `scale` (`ews`, `ws`, `ms`, `cu`, `macro`),
   `lighting`, and `sound`, plus item-level `joins` (`after_shot`, `kind`, `anchor`, optional
   `sound_bridge`) and `audio_mode` (`native`, `silent`, `speech`) instead of stacking 4+ slow
   single-shot clips (`monotonous_screensaver` warning). Name approved Cast assets in `assets` by
   id (or combine a picked opening `frame: "<image-id>"` (`pick: true`) with Cast `assets` on
   models supporting `as_reference_with_pictures`) and never describe an asset or the style inside
   `seen`. When generating human talking-head or close-up face clips with `openclips-omni-flash`,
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
   beats on a 1080x1920 root — either a bundled brand-neutral video widget (`type: "scene"`,
   `widget: "<slug>"`, `vars: {...}`, see `WIDGETS` above or `context` -> `video_widget_schemas`) or
   a self-contained offline HTML/CSS scene file saved under the active Account workspace
   (`html: "scenes/<name>.html"`, zero external URLs/CDNs, using Board tokens `var(--accent)`,
   `var(--ink)`, `var(--paper)`, `var(--display)`, `var(--carry)`, phone copy `>= 30 px`, animated
   via CSS `@keyframes` or `window.__hfTime`). HyperFrames renders each scene and layers captions,
   visuals, and `edit.end_card` cleanly in one pass (see `EDIT` above for all `edit` keys, `sfx`
   stems, and Semantic Anchors `@{name}...@{/name}` / `@{name!}` with `during_selection` /
   `at_moment`). A scene that draws its own split (such as the product above the presenter) names
   its seam in `edit.seam`, as a share of the height (such as `0.4`), or as steps `[[seconds,
   share], ...]` when the split moves (such as `[[0, 0.375], [7.7, 0.167]]` while a phone fills the
   frame from 7.7 s): when the board's captions go on the seam, each caption sits on the seam in
   force at its start. Keep every word inside the size's safe box, and inspect cuts or HTML scenes
   for `$0` via `render` (`action: snapshot`, `inspect: {range_s: [t0, t1], step_s: 0.25}`).

After `plan` (`action: check`) passes: inspect the estimate, run `generate` with human approval
(or account auto-approve ceiling), poll async video jobs with `job` (`action: wait`), then assemble
or verify with `render` and record feedback via `verdict` so the account's memory and board
playbook improve on the next edit.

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
