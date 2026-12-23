---
name: openclips-clips
description: >-
  Makes specialised marketing films with OpenClips on the clips lanes: a
  talking creator, a testimonial, an unboxing or before-and-after, a selling
  reel, the same film per language, two people talking, a cinematic
  commercial, or a paper-collage film. Use when: "UGC video", "a creator
  talking about my product", "testimonial video", "unboxing video", "make me
  a reel", "the same ad in Spanish and German", "two people talking",
  "cinematic commercial", "paper collage video", "use this avatar". NOT for:
  a bare video ad with no person or named style (openclips-video-ads), an
  explainer or app demo for software (openclips-saas-explainer), a property
  video (openclips-real-estate), a still image (openclips-image-ads),
  creator videos across many products (openclips-ecommerce), changing a film
  that exists (openclips-edit), a product not yet in the workspace
  (openclips-brand-intel), a script with nothing to shoot
  (openclips-ad-craft).
license: MIT
compatibility: Needs the OpenClips MCP server, connected and signed in. Works alone; the openclips hub carries the shared rules.
---

# OpenClips clips

One tool, `openclips:generate_clips_video`, serves several lanes, and the same body means different things on each. What a lane needs, which fields it silently drops and bills anyway, and which format ids are real all come from `openclips:clips_catalog`, never from memory. If the `openclips` hub skill is installed, its rules apply; if not, read `references/rules.md` first.

## 1. Catalogue first, always

Call `openclips:clips_catalog` for the workspace before composing anything. For the lane you choose, read its `inputs`: `required`, `conditional`, `locked` (one value only, refused before spend) and `ignored` (mostly accepted, dropped, and rendered at full price anyway). Take the `format` id from that lane's own list. The lane's default duration is what an omitted duration is billed at.

## 2. Pick the lane from the kind of film

| The user describes | Lane kind | Watch for |
|---|---|---|
| One creator talking to camera, phone-shot, a testimonial, an unboxing, a before-and-after | the single-creator lane | the default when a person is on screen |
| The same ad in several languages | the per-language creator lane | **one language per submit**: several languages means several films; a creator is required |
| Two people talking to each other | the two-voice lane | the only lane that binds two creators |
| A short, punchy product commercial | the short cinematic lane | duration is locked; `hook` and `cta` are burned in letter for letter; no person can be cast |
| A premium filmic commercial with pacing | the cinematic lane | no person can be cast |
| A narrated torn-paper editorial film | the paper-collage lane | takes no format; a product or a software category, never both |
| A presenter walking through a software product's screens | the presenter-plus-app-screens lane | owned by `openclips-saas-explainer`; route there |

Several languages beats every other row. A product whose printed label must stay readable, or a clip under ten seconds, fits no lane: that is `openclips-video-ads`.

## 3. A selling reel

When the ask is a Reel, TikTok or Short that sells and someone talks, the words come first. Get the open questions from `openclips:brief_questions` with the flow set to `reel`, load `openclips:load_skill("reel-maker")`, write the script, and run it through `openclips:check_script`, which is free. The user approves the script before anything is priced.

## 4. Cast, brief, compose

- **Creators** are avatar rows from `openclips:list_avatars`, cast by their `externalId`, never the numeric id; a trained one must be ready. A refusal that an avatar is not available costs nothing: pick another. The cinematic lanes ignore creators; say so if the user asked for a face there.
- **The brief is the film.** One field, the user's own words as far as possible, short and concrete. Do not paraphrase their direction into marketing copy.
- **Language:** only the codes the catalogue lists for that lane sell. Several lanes are locked to English; there, refuse another language and offer a creator lane that lists it.
- Load `openclips:load_skill("clips")` for the remaining field rules.

## 5. Gate, wait, show

The hub's gate, priced with the `v2_clips` family: show cost and balance, list every field under its key, wait for an explicit yes, send the same body. Clips prices change, so any number remembered is wrong.

A job that returns `awaiting_approval` is alive and holding credits: it needs approval in the OpenClips app, cannot be released from here, and must never be resubmitted. Otherwise `openclips:wait_for_creative` until it settles, link the film, name the lane and format, offer a save.

## Load on demand

- `references/rules.md`: the shared OpenClips rules in short form. Read it only when the `openclips` hub skill is not installed.
