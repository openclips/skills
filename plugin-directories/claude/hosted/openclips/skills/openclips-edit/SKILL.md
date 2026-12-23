---
name: openclips-edit
description: >-
  Changes a creative that already exists in OpenClips instead of making a
  new one: another aspect ratio, a trim, a translation, a variation, a
  change described in words, or a signal-level clean-up (sharpen, denoise,
  relight, remove a background, vectorise, upscale, lip-sync a video), or
  the OpenClips watermark by name. Use when: "make it square", "resize for
  Stories", "translate this to German", "upscale it", "make it sharper",
  "remove the background", "cut the first three seconds", "make three
  versions of this", "lip-sync this to my audio". NOT for: a brand-new image
  or video (openclips-image-ads, openclips-video-ads, openclips-clips), a
  competitor's ad as the source (not offered), editing a product's details
  (openclips-brand-intel), deleting a creative (openclips-api), sizes or
  markets across a whole catalogue (openclips-ecommerce), ad copy
  (openclips-ad-craft), the user's own logo as a watermark (not offered).
license: MIT
compatibility: Needs the OpenClips MCP server, connected and signed in. Works alone; the openclips hub carries the shared rules.
---

# OpenClips edit

Something exists and one thing about it should change. Regenerating from scratch loses the approved composition, so this skill is chosen over the generation skills whenever the user points at a creative. If the `openclips` hub skill is installed, its rules apply; if not, read `references/rules.md` first.

## 1. Find the source

- **A library creative** is the usual source: `openclips:list_creatives` or `openclips:get_creative`; "my latest" is the newest finished one. Refer to it as `#ID (name)` and pass it by id, never by a URL read off a card, because a card URL can be a display rendition.
- **An image at a link:** `openclips:import_creative_from_url` makes it a creative. **A file on the user's device:** `openclips:upload_media`, then `openclips:await_media_upload`.
- Several candidates: ask by name. Nothing to point at: this is generation, not editing.

## 2. Pick the operation

| The user wants | Operation | Tool | Price family |
|---|---|---|---|
| Another frame for an image or video, cropping or a blurred surround is fine | reframe; one ratio per call | `openclips:reframe_media` | `media_tools_reframe` |
| Another frame for an **image** with the scene extended or the layout rebuilt | an edit that asks for the new ratio | `openclips:generate_marketplace_image` | `marketplace_proxy` |
| **A change described in words**: a new background, remove the badge, swap the colour, the same image in German, N versions | an edit; one result per call, always with a prompt | `openclips:generate_marketplace_image` | `marketplace_proxy` |
| **A clean-up** with no content described: sharpen, denoise, relight, restore, cut out the subject, remove the background, vectorise, upscale; and a video upscale, smoothing or lip-sync | enhance; the operation is the `model` field, whose values are in the tool's schema | `openclips:enhance_asset_proxy` | `enhance_proxy` |
| A shorter video | trim, from one second mark to another | `openclips:trim_video` | `media_tools_trim` |
| The OpenClips watermark, asked for in so many words | watermark; free | `openclips:watermark_creative` | none |

The line that matters most: **words about content mean an edit; a named signal fix means enhance.**

## 3. Compose

- **An edit** puts the source in `images` and its id in `parentId`, on the image model the `generate-marketplace-proxy-image` playbook recommends for edits. The prompt says what changes and that everything else stays. For a translation, write the translated words into the prompt and show them to the user first. N variations are N calls under one confirmation.
- **Enhance:** load `openclips:load_skill("enhance-asset")` for what each operation takes. Some need a second input (a mask, a prompt for a new background, an audio track), and the request is refused without it. Ask; never guess a mask or substitute a track.
- **Reframe:** `fill` crops, `blur` keeps the whole picture. When a crop would cut off words or a face, say so and offer the other one.
- **Watermark:** never offer it. It stamps the OpenClips logo, not the user's, and the creative then serves the branded copy. Confirm with the `#ID` and act only on a yes in a later message.
- An edit that uses another edit's output waits for the first to land: two steps, two gates.

Then the hub's gate for every credit-spending call: price the exact body, show cost and balance, wait for an explicit yes, send the same body.

## 4. Wait and show

Each edit makes a new creative and leaves the source as it was; the watermark is the exception. Use `openclips:wait_for_creative`, or `openclips:wait_for_job` when a job reference came back. Show the result, name what changed, keep the source's `#ID` in view, offer a save.

## Load on demand

- `references/rules.md`: the shared OpenClips rules in short form. Read it only when the `openclips` hub skill is not installed.
