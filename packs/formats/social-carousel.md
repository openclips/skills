---
format: social-carousel
kind: static
title: A multi-slide social carousel
panels: [2, 10]
words: {max: 3}
allow_layout_slots: true
parts: [picture, words, type, layout, logo, colours, pacing, copy]
evidence: >-
  Designed on 2026-11-26 for v2 social channel coverage (docs/architecture.md, ADR-0007):
  swipeable multi-slide decks for Instagram 4:5 portrait (`instagram/post-portrait`), Instagram
  1:1 square (`instagram/post-square`) and TikTok Photo Mode (`tiktok/photo`). `panels: [2, 10]`
  reflects standard 2-to-10-slide carousels and `words: {max: 3}` allows kicker, headline and
  supporting body copy on `carousel-slide`. The pointer to rule 8 of the `direct` guide enforces
  the standing text, screen, and document quality rules.
---
A swipeable deck of 2 to 10 slides built from one board's style, colours and logo, rendered at
every size named in `sizes`. Each slide is its own `panel` item and may stand over a generated
picture or on the board's own dark accent-lit ground with no picture at all.

Write the plan with 2 to 10 `panel` items and one `image` item for each slide picture and shape.

1. `sizes` names each channel size of the deck, such as `instagram/post-portrait` (4:5),
   `instagram/post-square` (1:1) or `tiktok/photo` (9:16). If a slide uses a picture across two
   different aspect ratios, give it one `image` item per ratio so nothing is cropped.
2. An `image` item describes what is seen in plain words (`seen`) and names approved Cast assets in
   `assets` by id without describing them. Never describe the style or where the words stand: the
   board's style and the layout's room rules supply both.
3. A `panel` item names `carousel-slide` (or mixes in `quote-card` / `over-picture`) in `layout`.
   - `refs` names the slide's image item(s), or is omitted on pure typographic slides (which cost
     nothing to generate).
   - `words` holds up to 3 lines keyed by slot (`kicker`, `headline`, `body` on `carousel-slide`).
     Wrap the carrying phrase in `*asterisks*` for the italic serif accent.
   - `assets` places the board's exact logo file kept via `cast` (`action: keep`).
4. Structure the deck as a tight narrative arc: slide 1 is the scroll-stopping hook, middle slides
   deliver one concrete point each, and the final slide closes with a clear save or share ask.
5. Follow the standing quality rules in rule 8 of `plan` (`action: guide`, `topic: direct`): a
   four- or five-word headline sits on two balanced lines with no word alone (8c), no word lies
   on a face or a hand, a slide carrying a number shows one idea (8f), and a picture shows no
   readable document or screen that the model drew (8e).

**Optional Social Copy (`post` block):** Add an optional top-level `post` object (`source_url`, `variants`) to pair the slide deck with channel-native feed copy—each variant names its target `channel`, `text` (and/or `thread` where supported), optional `first_comment` for split-URL links, `hashtags`, `media_refs` referencing slide panel ids, and per-slide `alt_text`. Read `plan` (`action: guide`, `topic: social-copy`) for fold-hook, rewrite-mode, and BHS ijekavian copy rules; `render` emits `out/post.json`, offline `out/preview.html`, and `out/carousel.pdf` when targeting a PDF-carousel channel size.

After `plan` (`action: check`) passes: run `generate` (approve the estimate first if there are
paid image items), run `render` (`action: both`) to build and measure every slide, then show the
finished slides and record the person's judgment with `verdict`.

```json
{"version": 1, "kind": "static", "format": "social-carousel", "board": "<the board's id>",
 "sizes": ["instagram/post-square", "tiktok/photo"],
 "items": [
  {"id": "s1-sq", "job": "image", "shape": "1:1", "assets": ["mug"],
   "seen": "The red mug rests on a wooden counter beside freshly ground coffee beans."},
  {"id": "s1-tall", "job": "image", "shape": "9:16", "assets": ["mug"],
   "seen": "The red mug rests on a wooden counter beside freshly ground coffee beans."},
  {"id": "slide-1", "job": "panel", "layout": "carousel-slide", "refs": ["s1-sq", "s1-tall"], "assets": ["logo"],
   "words": [{"as": "kicker", "text": "01 / 02"},
             {"as": "headline", "text": "Three steps to *better* espresso"},
             {"as": "body", "text": "Fresh beans, right grind, hot cup."}]},
  {"id": "slide-2", "job": "panel", "layout": "carousel-slide", "assets": ["logo"],
   "words": [{"as": "kicker", "text": "02 / 02"},
             {"as": "headline", "text": "Save this for *morning*"},
             {"as": "body", "text": "Share with your coffee crew."}]}]}
```
