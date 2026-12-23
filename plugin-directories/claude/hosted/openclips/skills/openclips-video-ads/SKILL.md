---
name: openclips-video-ads
description: >-
  Makes new video ads with OpenClips from a marketplace video model, with no
  one talking on screen: text-to-video, a product photo animated as the
  first frame, first and last frames, a reference-held product clip. Use
  when: "make a video ad", "animate this product photo", "image to video",
  "ten-second product video", "product spin", "loop for Stories", "use a
  video model by name". NOT for: a creator, testimonial, unboxing,
  presenter, talking reel, two people talking, a cinematic or paper-collage
  film, or the same film in several languages (openclips-clips), a software
  explainer or app demo (openclips-saas-explainer), a property video
  (openclips-real-estate), changing a video that exists (openclips-edit), a
  still image (openclips-image-ads), a product not yet in the workspace
  (openclips-brand-intel), hooks, scripts or storyboards with nothing to
  render (openclips-ad-craft).
license: MIT
compatibility: Needs the OpenClips MCP server, connected and signed in. Works alone; the openclips hub carries the shared rules.
---

# OpenClips video ads

New video creative from a marketplace video model, the default for a bare "video ad". A person talking, a named film style (cinematic, paper collage, two voices) or one film in several languages belongs to `openclips-clips`. If the `openclips` hub skill is installed, its rules apply; if not, read `references/rules.md` first.

## 1. Resolve the product and bind the image

- Find the product with `openclips:list_products` or `openclips:get_product_by_url`; refer to it as `#ID (name)`. Several match: ask. None, and the user gave its page: import it first, free, as `openclips-brand-intel` does.
- **A product id gives brand context only; it does not put the product in frame.** To show the real product, read its images with `openclips:get_product` and send one in `images` on a model whose contract takes a reference. On a model that takes only frames, that picture becomes the exact first frame. Say at the gate which image is bound. Without one, the model invents a stand-in.
- "Animate this" with a link: it goes into `images` as the first frame. A file on the user's device goes through `openclips:upload_media`, then `openclips:await_media_upload`.

## 2. Compose

Load `openclips:load_skill("generate-marketplace-proxy-video")` for fields and validation, and `prompt-preflight` before pricing the prompt.

- **Read the model's contract first** with `openclips:marketplace_models`: duration, resolution, aspect ratio, audio and image roles differ per model, and an omitted one becomes a server default that still bills. Choose with `references/model-choice.md` and state one default.
- **Exact words never go into the video prompt.** Prices, captions and calls to action come out misspelled; make the clip without text and say that they are added afterwards.
- Longer than one render allows: load `ad-video-craft`, plan the shots, and price the whole film before the first one.

Then the hub's gate, priced with the `marketplace_proxy` family. Tool: `openclips:generate_marketplace_video`.

## 3. Wait and show

`openclips:wait_for_creative` again while a creative reports `stillProcessing: true`; videos take several waits. Link the video rather than embedding it, name the model, offer a save. One next step at most: another frame size, a trim, or a creator version, which is a clips film.

## Load on demand

- `references/model-choice.md`: user phrasings to a kind of video model, with a default. Read it when the user has not named a model.
- `references/rules.md`: the shared OpenClips rules in short form. Read it only when the `openclips` hub skill is not installed.
