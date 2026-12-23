---
name: openclips-real-estate
description: >-
  Makes listing ads for estate agents, agencies and rental managers with
  OpenClips: listing images in the property looks, a short property video
  animated from the listing's own photos, a furnished render of a floor
  plan, and light clean-ups of listing photos. Every claim comes from the
  listing. Use when: "property video", "listing video", "real estate ad",
  "apartment for rent ad", "make an ad for this listing", a pasted listing
  URL, "listing images for the portal", "turn this floor plan into 3D". NOT
  for: a product that is not a property (openclips-image-ads,
  openclips-video-ads, openclips-clips), altering what a property physically
  has (not offered), a virtual tour (not offered), a listing already made
  into a creative that needs a change (openclips-edit), a whole portfolio of
  products (openclips-ecommerce).
license: MIT
compatibility: Needs the OpenClips MCP server, connected and signed in. Works alone; the openclips hub carries the shared rules.
---

# OpenClips real estate

A listing is a product in the workspace, so the listing ad starts where every other ad starts, and its facts come from the listing page. If the `openclips` hub skill is installed, its rules apply; if not, read `references/rules.md` first.

## 1. The listing

- **Already imported:** find it with `openclips:list_products` or, from a URL, `openclips:get_product_by_url`; refer to it as `#ID (name)`.
- **A listing URL with no product:** import it first, for free. One line of consent (it creates a product and may create a brand, nothing is charged), then `openclips:start_product_analysis` with the URL and `openclips:await_product` with the returned correlation id. Show the user what was read before anything is spent.
- **No listing at all:** ask for the URL, or for the photos and the facts in the user's own words. Price, size, rooms and amenities are never invented.

## 2. Pick what to make

| The user wants | Route | Tool |
|---|---|---|
| Listing images: exterior, interior, the location, day to night | the property looks in `openclips:image_presets`, with the listing's photo in `referenceImageUrls` | `openclips:generate_image_preset_agent` |
| A furnished 3D render of a floor plan | the floor-plan look; the plan is the first reference image | `openclips:generate_image_preset_agent` |
| A property video | a listing photo as the first frame, with a slow camera move | `openclips:generate_marketplace_video` |
| Brighter or sharper listing photos | enhance: relight, sharpen, upscale | `openclips:enhance_asset_proxy` |
| Portal and social sizes of what exists | reframe | `openclips:reframe_media` |

**Images.** Each look states what it needs; most need a photo of the property, and the labelled ones print only the facts the brief lists.

**Video.** Follow `openclips-video-ads`: load `openclips:load_skill("generate-marketplace-proxy-video")`, bind the photo, and keep the prompt to a camera move through what the photo shows. A room with no photo behind it is a room that is not for sale. Several rooms are several clips; say so and price them together.

## 3. What this skill refuses

- **Changing the property.** Clean-ups stop at lighting, sharpness and resolution. A pool, a wall, a window, a view that is not there: decline that part in one sentence and make the honest version. A furnished floor-plan render is an illustration, and is called one.
- **Calling it a virtual tour.** It is a video made from the listing's photos.
- **Inventing facts.** Every figure and feature is the listing's. When the listing lacks something the user asks to feature, say so instead of filling it in.
- **Steering.** No language that welcomes or discourages any kind of buyer or tenant; describe the property, not the people.

## 4. Gate, wait, show

The hub's gate for every credit-spending call: price the exact body, show cost and balance, list every field under its key, wait for an explicit yes, send the same body. Then `openclips:wait_for_creative` until it settles, show or link the result, name the look and the frame, offer a save. Several at once follow the hub's batch rule: one confirmation, one family, at most ten.

## Load on demand

- `references/rules.md`: the shared OpenClips rules in short form. Read it only when the `openclips` hub skill is not installed.
