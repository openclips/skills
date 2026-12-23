---
name: openclips-image-ads
description: >-
  Makes new static image ads with OpenClips: an ad, post, banner or story in
  one of the house preset looks by default, or on a marketplace image model
  when the user names a model or writes out the picture. Use when: "make an
  image ad", "static ad", "Instagram post for my product", "banner",
  "product photo for ads", "four image ads for this product", "make an ad
  from this photo", "what looks do you have", "use an image model by name".
  NOT for: changing a creative that exists, resizing, translating, upscaling
  or variations of it (openclips-edit), a competitor's ad as the source (not
  offered), any video (openclips-video-ads, or openclips-clips for a person
  on camera), listing images (openclips-real-estate), a whole store or a
  listing set (openclips-ecommerce), a product not yet in the workspace
  (openclips-brand-intel), ad copy or hooks alone (openclips-ad-craft).
license: MIT
compatibility: Needs the OpenClips MCP server, connected and signed in. Works alone; the openclips hub carries the shared rules.
---

# OpenClips image ads

New static image creative. Two routes, one default. If the `openclips` hub skill is installed, its rules apply; if not, read `references/rules.md` first.

## 1. Resolve the source

- **A product in the workspace** is the usual source: find it with `openclips:list_products` or `openclips:get_product_by_url` and refer to it as `#ID (name)`. Several match: ask by name. None, and the user gave its page: import it first, free, as `openclips-brand-intel` does.
- **A photo** with "make an ad from this" is a reference for a new ad. A link goes in as it is; a file on the user's device goes through `openclips:upload_media`, then `openclips:await_media_upload`. Only when the user wants *that image itself* changed is it editing.
- Nothing to go on: ask one short question, a link or what the image promotes.

## 2. Pick the route

| The user wants | Route | Tool |
|---|---|---|
| Anything that promotes something: an ad, post, banner, story, or several of them | **A preset look.** The default | `openclips:generate_image_preset_agent` |
| A model by name, a picture written out in full, or an image that promotes nothing | **A marketplace model** | `openclips:generate_marketplace_image` |

## 3. A preset image

1. `openclips:image_presets` returns the live menu: each look, what it needs, the placements with their aspect ratios, and how to propose one. It is free.
2. Pick one look that fits the product and the ask, and at most two alternatives. Show the whole menu only when asked. Never pick a look whose `needs` are not met: an offer needs a real offer, social proof a real review. When nothing fits, leave `preset` out and the agent picks.
3. The body: `prompt` is the user's ask in their words plus the product's facts and the language of the ad; `aspectRatio` comes from where it will run; add `productId`, `productUrl`, `brandId` and `referenceImageUrls` when known.
4. The gate, priced with the `image_agent_runs` family. N images are N runs, each with its own brief, under one confirmation.

## 4. A marketplace image

Load `openclips:load_skill("generate-marketplace-proxy-image")` for fields and validation. Read the chosen model with `openclips:marketplace_models` before composing: every model accepts different settings, and an omitted one becomes a server default that still bills. Pick with `references/model-choice.md` and state one default. The product's own photo goes in `images` when the product must look like itself. Check the prompt against the `prompt-preflight` playbook, then the gate, priced with the `marketplace_proxy` family.

## 5. Wait and show

`openclips:wait_for_creative` until a creative settles. Show the image inline, name the look or model that made it, and offer a save. One next step at most: a size, a translation or a variation, all of which are editing.

## Load on demand

- `references/model-choice.md`: user phrasings to a kind of image model, with a default. Read it on the marketplace route when the user has not named a model.
- `references/rules.md`: the shared OpenClips rules in short form. Read it only when the `openclips` hub skill is not installed.
