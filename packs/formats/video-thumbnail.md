---
format: video-thumbnail
kind: static
title: High-contrast 16:9 video thumbnails
panels: [1, 3]
words: {max: 2}
parts: [picture, words, type, layout, logo, colours]
evidence: >-
  Designed for native platform thumbnails rendered via the kit's `thumbnail-hero` layout at
  `youtube/thumbnail` (1280x720, `min_cap: 96`, `seen_at: [168, 120]`, keeping every word clear of
  the bottom-right length badge [794, 475, 1280, 720]). `panels: [1, 3]` supports single thumbnails
  or up to 3 A/B test concepts per run, and `words: {max: 2}` restricts each thumbnail to a punchy
  headline plus optional short kicker badge. The pointer to rule 8 of the `direct` guide enforces
  the standing text and document quality rules.
---
One to three high-contrast 16:9 video thumbnails rendered natively from the board's look, brand
colours, shelf fonts and exact logo, verified against YouTube's `120 px` readability floor
(`min_cap: 96`) and bottom-right length badge overlay.

Write the plan with 1 to 3 `panel` items (`layout: "thumbnail-hero"`) and one `16:9` `image` item
per thumbnail concept.

1. `sizes` names `youtube/thumbnail` (1280x720, `16:9`, stands `wide`).
2. Each `image` item describes one clear focal subject in `seen` and binds approved Cast sheets in
   `assets` without describing them. The `thumbnail-hero` layout automatically instructs the image
   model to place the subject in the right half and keep the left half plain for the words.
3. Each `panel` item uses `layout: "thumbnail-hero"`, links its `image` in `refs`, optionally
   places the exact logo kept via `cast` (`action: keep`) in `assets`, and sets at most 2 short
   text lines: `headline` (required, 2 to 4 punchy words, <= 22 characters) and optional `kicker`
   (1 to 2 words, <= 14 characters). Wrap the stress word in `*asterisks*`.
4. Use 2 or 3 panels in one run when testing competing visual hooks or word angles side by side.
5. Follow the standing quality rules in rule 8 of `plan` (`action: guide`, `topic: direct`): a
   four-word headline sits on two balanced lines with no word alone (8c), no word lies on the
   face, and the picture shows no readable document or screen that the model drew (8e).
6. **AI-Native Compose Mode:** For bespoke high-CTR 16:9 thumbnails that break out of the dark
   left-gradient card look, set `mode: "compose"`, `preset` (e.g. `editorial`, `bold-type`,
   `product-hero`, `travel-destination`, `influencer`), `vertical`, and `composition` (`headline`,
   `subline`, `thumbnail: true`) on the `16:9` `image` item, paired with a layout-less `panel`
   carrying `assets: ["logo"]` and `logo_placement: "top-left"` (or `"auto"`). On `thumbnail-hero`
   Kit layouts, the `kicker` badge declares `min_cap_scale: 0.38` so it stays proportional above
   the 96 px headline floor.

After `plan` (`action: check`) passes: approve the quote and run `generate`, run `render`
(`action: both`) to build the full-size PNG plus `168 px` and `120 px` feed previews and verify
every check, then record the pick with `verdict`.

```json
{"version": 1, "kind": "static", "format": "video-thumbnail", "board": "<the board's id>",
 "sizes": ["youtube/thumbnail"],
 "items": [
  {"id": "hero-a", "job": "image", "shape": "16:9", "assets": ["mug"],
   "seen": "Close-up of the red mug overflowing with glossy crema on a dark timber table."},
  {"id": "thumb-a", "job": "panel", "layout": "thumbnail-hero", "refs": ["hero-a"], "assets": ["logo"],
   "words": [{"as": "kicker", "text": "Tested"}, {"as": "headline", "text": "One *trick* works"}]}]}
```
