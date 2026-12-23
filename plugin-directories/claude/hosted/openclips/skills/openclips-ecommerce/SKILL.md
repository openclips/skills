---
name: openclips-ecommerce
description: >-
  Makes ads across an online store's catalogue with OpenClips: one
  consistent look per product, marketplace listing sets, creator videos for
  hero products, and sizes or languages for what exists, batched under one
  confirmation per family. Use when: "ads for my Shopify store", "ads for
  every product", "the same style for all my products", "Amazon listing
  images", "creator videos for my bestsellers", "ads for my top ten
  products", "these in German and French too". NOT for: a single one-off ad
  (openclips-image-ads, openclips-video-ads), one creator video for one
  product (openclips-clips), adding one product (openclips-brand-intel),
  changing one creative (openclips-edit), a property listing
  (openclips-real-estate), a software product's explainer or demo video
  (openclips-saas-explainer), certifying that an image meets a marketplace's
  listing policy (not offered).
license: MIT
compatibility: Needs the OpenClips MCP server, connected and signed in. Works alone; the openclips hub carries the shared rules.
---

# OpenClips e-commerce

The unit of work is the catalogue, not the creative: which products, one look across them, every size, every market, and a batch rule that keeps N calls honest. If the `openclips` hub skill is installed, its rules apply; if not, read `references/rules.md` first.

## 1. The products

- `openclips:list_products` for what the workspace has; the user names the subset ("top ten", "these three", "everything"). Refer to each as `#ID (name)`. "Everything" on a large catalogue runs in rounds of at most ten.
- Product pages not yet imported: `openclips:get_product_by_url` first, then the free import (consent, `openclips:start_product_analysis`, `openclips:await_product`) per page, as `openclips-brand-intel` does.
- Check with `openclips:get_product` that each product carries a photo before composing, so the product in the ad is the product in the store.

## 2. Pick the route

| The user wants | Route | Tool |
|---|---|---|
| One look across many products | one preset from `openclips:image_presets`, one run per product, the same preset and frame each time | `openclips:generate_image_preset_agent` |
| Marketplace listing images | the listing set: a packshot, an infographic and a lifestyle image of one product, filed in one folder | `openclips:generate_listing_set` |
| A creator video for a hero product | the single-creator lane, format from the live catalogue | `openclips:generate_clips_video` |
| Other sizes of what exists | reframe, one ratio per call | `openclips:reframe_media` |
| The same images for other markets | an edit with the translated words in the prompt | `openclips:generate_marketplace_image` |

Load `openclips:load_skill("creative-generation")` before the image families and `openclips:load_skill("clips")` before the creator lane. The listing set is always those three looks; another look is a separate image. Price it as three images: the packshot body, with the `image_agent_runs` family, times three.

## 3. The batch rule

A catalogue job is several calls. Price every body first. Then one confirmation that lists each call with its own cost, the total and the balance; one explicit yes covers exactly the listed calls. One family per confirmation: never a generation and an edit together, and never an edit of a creative that does not exist yet, so sizes and translations of new images are a second round. At most ten calls per confirmation. If the total exceeds the balance, say so before asking and offer the subset that fits.

## 4. What this skill refuses

- **Compliance.** It makes clean product images; it cannot certify that an image meets any marketplace's listing policy, and never says an image is compliant. Point at the marketplace's own rules and make the image the user describes.
- **Publishing.** OpenClips produces files; the user uploads them to the store.

## 5. Wait and show

`openclips:wait_for_creative` per creative until each settles. Show images inline grouped by product, link videos, name what each product got, and offer the second round: sizes or markets for what landed.

## Load on demand

- `references/rules.md`: the shared OpenClips rules in short form. Read it only when the `openclips` hub skill is not installed.
