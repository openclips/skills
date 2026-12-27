---
format: social-story
kind: static
title: A vertical story sequence of 1 to 5 frames
panels: [1, 5]
words: {max: 2}
parts: [picture, words, type, layout, logo, colours, copy]
evidence: >-
  Designed for vertical story channels (`instagram/story` at 1080x1920 with safe box
  [90, 250, 990, 1620] and `tiktok/photo` at 1080x1920 with safe box [90, 220, 910, 1440]).
  `panels: [1, 5]` covers single announcements through 5-frame narrative sequences and
  `words: {max: 2}` keeps every frame glanceable within a 2-second tap window on `over-picture` or
  `quote-card`. The pointer to rule 8 of the `direct` guide enforces the standing text and document
  quality rules.
---
A vertical 9:16 story sequence of 1 to 5 frames built from one board, keeping every word and logo
strictly inside the platform's story safe zone (below the top profile bar and above the bottom
reply bar).

Write the plan with 1 to 5 `panel` items sized for `instagram/story` (or `tiktok/photo`).

1. `sizes` names `instagram/story` (and optionally `tiktok/photo` if cross-posting). Both are
   `9:16`, so one vertical `image` item per visual frame serves both cleanly with no crop.
2. Mix visual frames (`layout: "over-picture"`, requiring an `image` in `refs`, with `headline`
   and optional `ask`) and punchy typographic pull-quote frames (`layout: "quote-card"`, with
   `quote` and optional `attribution`, where `refs` is optional).
3. Keep copy ultra-short — at most 2 text slots per frame — so viewers grasp the beat before
   tapping forward. Put the key word between `*asterisks*` to set it in the italic serif.
4. Place the board's exact logo kept via `cast` (`action: keep`) in `assets` when brand presence
   is needed.
5. Follow the standing quality rules in rule 8 of `plan` (`action: guide`, `topic: direct`): a
   four- or five-word headline sits on two balanced lines with no word alone (8c), no word lies
   on a face or a hand, and a picture shows no readable document or screen that the model drew
   (8e).

**Optional Social Copy (`post` block):** Add an optional top-level `post` object (`source_url`, `variants`) when pairing story frames with cross-posted channel captions, sticker/link notes, or accessibility descriptions—each variant names its target `channel`, `text` (and/or `thread` where supported), optional `first_comment`, `hashtags`, `media_refs` referencing frame panel ids, and per-frame `alt_text`. Read `plan` (`action: guide`, `topic: social-copy`) for copy craft rules; `render` emits `out/post.json` and offline `out/preview.html` alongside the story frames.

After `plan` (`action: check`) passes: run `generate` after human approval of the estimate, run
`render` (`action: both`) to build and verify safe zones and type sizes, then collect the person's
feedback via `verdict`.

```json
{"version": 1, "kind": "static", "format": "social-story", "board": "<the board's id>",
 "sizes": ["instagram/story"],
 "items": [
  {"id": "s1-bg", "job": "image", "shape": "9:16", "assets": ["mug"],
   "seen": "The red mug steams on a dark stone bar counter at sunrise."},
  {"id": "frame-1", "job": "panel", "layout": "over-picture", "refs": ["s1-bg"], "assets": ["logo"],
   "words": [{"as": "headline", "text": "Fresh *roast*"}, {"as": "ask", "text": "Tap in"}]},
  {"id": "frame-2", "job": "panel", "layout": "quote-card", "assets": ["logo"],
   "words": [{"as": "quote", "text": "Good coffee *never* rushes the morning."},
             {"as": "attribution", "text": "Corner Roastery"}]}]}
```
