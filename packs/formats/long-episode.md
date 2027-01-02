---
format: long-episode
kind: video
longform: true
title: Multi-chapter 16:9 long-form YouTube episode
videos: [0, 30]
parts: [hook, chapters, pacing, visuals, screens, captions, sound, look, ending]
evidence: >-
  Designed for multi-chapter 16:9 long-form YouTube production, built in independent per-chapter
  parts and joined seamlessly with a generated `chapters.txt` timestamp list. Grounded in measured
  long-form retention rules: pause tightening past 0.45 s, landscape captions capped at 34
  characters across up to 2 rows, visual re-energize cadence (`still_max_s: 7.0`, static span
  ceiling 8.0 s), uninterrupted full-speaker ceiling `full_max_s: 15.0`, total full-speaker share
  ceiling `full_share_max: 0.6`, presenter shape hold `band_hold_s: 4.0`, and `-14 LUFS` audio
  mastering (`master_lufs: -14`). `videos: [0, 30]` allows 0 generated clips (footage-only or
  interactive screen-walkthrough episodes) up to 30 multi-chapter clips. The presenter parts' model
  follows the spoken language (rule 8a of the `direct` guide).
---
Use `edit.chapters` for 3–8 ordered chapters, 0–30 `video` items and optional `image` items
for keyframes or backdrops. Each chapter has its own digest. Rebuilds reuse unchanged
chapters and join them into a 16:9 video with timestamps in `chapters.txt`.

1. `sizes` names the 16:9 delivery canvas: `["youtube/video-1080p"]` (`1920x1080`) or
   `["youtube/video-4k"]` (`3840x2160`). Give every generated `video` item `"shape": "16:9"` and a
   supported `resolution`, with `shots` whose `seconds` sum to the clip's length (using per-shot
   `scale`, `lighting`, `sound`, and item-level `joins` / `audio_mode` for multi-shot takes).
   Use `720p` or `1080p` cutaways and `1080p` Presenter Takes. Reserve `480p` for requested
   motion sketches. Explain up front that `1080p` requires new footage at full cost. Reuse
   unchanged Cast sheets, keyframes, audio, Presenter Takes and chapters. Give approved Cast
   ids in `assets` and keep descriptions of Cast and the Board's Style out of `seen`.
2. Structure `edit.chapters` with 3 to 8 chapters, each >= 10 seconds so YouTube chapter markers
   activate cleanly from `00:00`:
   - `id`: unique lowercase kebab-case slug (e.g. `"intro"`, `"walkthrough"`, `"next-steps"`).
   - `title`: concise chapter heading rendered on the chapter opener and exported to `chapters.txt`.
   - `opener`: use one consistent chapter opener device across chapters (e.g.
     `{"device": "title", "duration_s": 2.5}`), or `"opener": false` to skip an opener explicitly
     (such as a cold-open hook).
   - `item_ids` or `visuals`: map chapter visuals to plan `items` or footage segments, holding
     each presenter framing shape (`full` vs `split`) for at least `4.0 s`.
   - `beats`: place motion graphics (`cards` elevated icon grids, `title`, `stat`, `list`) and
     interactive HTML `screen` beats for UI/SaaS walkthroughs so tables, charts and product screens
     render cleanly in HTML rather than static screenshots. When the episode has a presenter/avatar
     (`edit.presenter.source` or `presenter_mode: real_person | virtual_figure`), 16:9 defaults to
     the universal `avatar-right` view: tall rounded portrait avatar card on the right over a clean
     dark charcoal stage with motion graphics on the left.
   - `words` or `captions`: landscape pacing tightened past `0.45 s` pauses, formatted to at most
     34 characters per line across up to 2 rows inside the safe box clearing the bottom scrub bar.
3. Hold long-form retention targets:
   - Keep uninterrupted full-speaker runs at or under `15.0 s` and total full-speaker share at or
     under `60%`.
   - Re-energize every visual or still at least every `7.0` to `8.0 s` with a cut or beat
     transition.
   - Mix speech and ducked music bed to `-14 LUFS`, and place the rising `end_card` sheet on the
     final chapter only so intermediate chapters join without mid-episode end cards.
4. For a **Presenter Take**, use `openclips-avatar-6` at `1080p` by default. Both it and
   `openclips-avatar-6-turbo` take **2–120 s** of audio. Split longer speech between sentences.
   Reuse the same approved portrait (`asset` or picked `frame`) and voice. Give each `presenter`
   a separate `voice` via `audio_ref` or a WAV/MP3 `audio_source` under 15 MB. Use `motion_prompt`
   for gestures. Bind each take in its chapter's `item_ids` and omit a global `edit.presenter.item`.
   Check each Estimate and listen across the joins. For continuous episode audio, `render`
   slices the `speech` transcript into chapter captions and mixes the voice and `music` bed.
   For a recording that the person filmed, name it in `edit.presenter.source` for the whole episode. Each chapter
   goes on where the one before ended. With `edit.trims` or `edit.tight_cut`, `render` cuts the recording first and
   the chapters run on what is left, so time them from the words and `seconds` in `edit/recording-episode.json` after the
   first build.
5. A presenter who says the script on camera (optional): write one `video` item per part, 4 to
   8 seconds each, on a model whose record makes a clip with its own sound, chosen by the spoken
   language (`openclips-video` for English, Spanish, Korean, Japanese, Portuguese and Malay;
   `openclips-omni-flash` for every other: rule 8a of `plan` `action: guide`, `topic: direct`),
   with `says` (the exact words), `delivery` (the tone) and `frame`
   (the picked `image` item of the presenter at the set). Add one `speech` item with
   `ref: "<part id>"` for each part, so that each part is cut to its words. Name the parts in
   order in `edit.presenter.parts`, and give each chapter its `parts`: each part once, in that
   order. `render` cuts each part just before its first word and just after its line, on whole
   frames, joins the cuts into one presenter track and one voice (`edit/presenter.mp4`,
   `edit/presenter.wav`, and `edit/presenter.json` with each part's place and words), and starts
   each chapter where its parts start. A chapter lasts exactly as long as its parts, so time its
   beats and visuals in the chapter's own seconds, read from `edit/presenter.json` after the
   first build. Set `edit.fps` to the parts' frame rate, so that every chapter ends on a frame
   of the voice.
   - `framing`: the spans of a chapter where the presenter leaves the card, in the chapter's
     seconds: `{"start": 0, "end": 6, "presenter": "full"}` fills the frame (it counts as full
     speaker in the pacing audit), and `"presenter": "off"` hides the card. Spans run forward and
     never overlap. Change the framing seldom: each change is a 0.6 s move.
   - Scene beats: a beat with `scene` (an HTML file of the run, such as
     `scenes/<beat id>.html`) and `media` (the files that the scene shows) mounts that file over
     the full frame for the beat's span, under the presenter card. Write the scene as a
     HyperFrames scene file: everything inside `<template>`; the root
     `<div id="root" data-composition-id="<beat id>" data-width="1920" data-height="1080">`;
     its timeline registered as `window.__timelines["<beat id>"]`, built from `fromTo` tweens;
     every other id prefixed with the beat id; each media file named `media/<file name>`; each
     Kit font loaded with its own `@font-face` from `fonts/<file>` (such as
     `fonts/inter-variable.ttf`). Keep the right 40% of the frame for the presenter card (or set
     the presenter `off` for the span) and the bottom 18% for captions. Its first frame already
     shows its ground and its heading: a scene never opens on an empty frame.
   - `visuals[].in_s`: where in its file a footage segment starts.
   - `end_card.logo_file`: the logo at the top of the rising end sheet (a file of the run).

After `plan` (`action: check`) passes: inspect the estimate, generate clips with human approval
(or account auto-approve ceiling), compile per-chapter timelines and `chapters.txt`, render and
verify the joined 16:9 episode, and record a `verdict` across the format's parts.

```json
{"version": 1, "kind": "video", "format": "long-episode", "board": "<the board's id>",
 "sizes": ["youtube/video-1080p"],
 "items": [
  {"id": "ch1-hook", "job": "video", "seconds": 6, "shape": "16:9", "resolution": "720p",
   "assets": ["mug"],
   "shots": [
    {"seconds": 6, "seen": "The red mug sits on a clean studio desk beside an open notebook.", "camera": "slow push in"}]},
  {"id": "ch2-demo", "job": "video", "seconds": 6, "shape": "16:9", "resolution": "720p",
   "assets": ["mug"],
   "shots": [
    {"seconds": 6, "seen": "Hands type beside the red mug while a bright display lights the desk.", "camera": "static"}]},
  {"id": "ch3-wrap", "job": "video", "seconds": 6, "shape": "16:9", "resolution": "720p",
   "assets": ["mug"],
   "shots": [
    {"seconds": 6, "seen": "The red mug rests in warm side light as the desk clears.", "camera": "slow pull back"}]}],
 "edit": {
  "chapters": [
   {"id": "intro", "title": "Why the workflow stalls", "opener": {"device": "title", "duration_s": 2.5}, "item_ids": ["ch1-hook"]},
   {"id": "walkthrough", "title": "Live screen walkthrough", "opener": {"device": "title", "duration_s": 2.5}, "item_ids": ["ch2-demo"],
    "beats": [{"id": "ui-1", "device": "screen", "placement": "room", "start": 2.5, "end": 6.0, "headline": "Live metrics"}]},
   {"id": "next-steps", "title": "Next steps", "opener": {"device": "title", "duration_s": 2.5}, "item_ids": ["ch3-wrap"]}],
  "end_card": {"headline": "Try the workflow", "cta": "Start free", "url": "https://example.com"}}}
```
