---
format: social-post
kind: static
title: One post, in each size that is asked for
panels: [1, 1]
words: {max: 2}
allow_layout_slots: true
parts: [picture, words, type, layout, logo, colours, copy]
evidence: >-
  Defined on 2026-11-24 for platform static outputs (docs/architecture.md): panels whose words and
  logo are set by code from real Kit fonts and exact Cast files at every requested size. One panel
  with up to two text lines (`headline`, `ask`) is the baseline single-post format, with `parts`
  listing the review axes. The pointer to rule 8 of the `direct` guide enforces the standing text
  and document quality rules.
---
One post, made from a board: a picture with a headline and a short ask set in real type, and the
board's logo placed from its own file. The same panel is built at each size that the plan names.

Write the plan as one `panel` item and one `image` item for each way a size stands.

1. `sizes` names each size of the finished post, by the name of its size record. A tall size and
   a wide size are two different pictures, so write one `image` item for each: its `shape` is
   the ratio of the size that it serves.
2. An `image` item. `seen` says in plain words what is in the frame: who or what, where, doing
   what. Name each thing of the board that is in the picture in `assets`, by its id, and never
   describe it: the platform writes its own line into the prompt. Say nothing about the look:
   the board's style says that. Say nothing about where the words go either: the layout knows
   where they stand, and the platform tells the picture model which part to keep calm.
3. A `panel` item. `layout` names a layout of the kit. `refs` names the image items: at each size
   the panel shows the one whose shape fits. `words` holds each line with its slot in `as`
   (`headline`, `ask`) and its exact words in `text`. Keep them short: a headline of two to
   four words, an ask of one or two. A word between two asterisks carries the line and is set
   in the italic serif. `assets` names the exact file that the panel places, such as the logo
   that `cast` (`action: keep`) kept.

Follow the standing quality rules in rule 8 of `plan` (`action: guide`, `topic: direct`): a
headline of four words sits on two balanced lines with no word alone (8c), no word lies on a face
or a hand, and the picture shows no readable document or screen that the model drew (8e).

The plan holds no colour, no typeface and no pixel of a layout: the colours are the board's, the
fonts are the kit's, and the size record holds the pixels.

**AI-Native Compose Mode:** Set `mode: "compose"` (or `"rerender"`) with `preset`, `vertical`, and `composition` (`headline`, `subline`, `cta`, `steps`, `comparison_rows`, `props`, `typography`) on `image`, paired with a layout-less `panel` (`assets: ["logo"]`, `logo_placement: "auto"` for code logo compositing). Inspect the finished image and run free `render verify`.

**Optional Social Copy (`post` block):** Add top-level `post` (`source_url`, `variants` with `channel`, `text`/`thread`, `first_comment`, `hashtags`, `media_refs`, `alt_text`); see `plan` (`action: guide`, `topic: social-copy`). `render` emits `out/post.json` and `out/preview.html`.

After `plan` (`action: check`) passes: `generate` makes the pictures (it costs money, and a person says
yes to its estimate first), `render` (`action: both`) builds and measures one finished file for each size,
and the person looks at each file and says what they think (`verdict`).

```json
{"version": 1, "kind": "static", "format": "social-post", "board": "<the board's id>",
 "sizes": ["instagram/reel", "youtube/thumbnail"],
 "items": [
  {"id": "bg-tall", "job": "image", "shape": "9:16", "assets": ["mug"],
   "seen": "The red mug stands on a wooden table by a window, with steam rising from it."},
  {"id": "bg-wide", "job": "image", "shape": "16:9", "assets": ["mug"],
   "seen": "The red mug stands on a wooden table by a window, with steam rising from it."},
  {"id": "p1", "job": "panel", "layout": "over-picture", "refs": ["bg-tall", "bg-wide"], "assets": ["logo"],
   "words": [{"as": "headline", "text": "Still *warm*"}, {"as": "ask", "text": "Come in"}]}]}
```
