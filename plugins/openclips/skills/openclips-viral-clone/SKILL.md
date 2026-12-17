---
name: openclips-viral-clone
description: >-
  Clone, recreate, or remix a viral/Reference video (MP4 or TikTok/YouTube/Instagram/X
  URL) for a user's brand/Account and graduate its measured pacing, framing, motion,
  caption, and Audio DNA into a reusable isolated Board so future videos reproduce
  that exact style on new topics. Use whenever the user asks to clone, remake,
  remix a viral video, or extract a reusable style ("kloniraj ovaj video", "napravi
  u ovom stilu", "izvuci stil iz ovog reela").
---

# OpenClips Viral Clone & Reusable Style Board

Turn any winning **Reference** video into two durable assets through `oc-mcp` using **only `OPENCLIPS_API_KEY`** (zero `BYTEPLUS_API_KEY` or extra vendor keys required): (1) a brand-faithful, side-by-side verified **Run** for the user's **Account**, and (2) a locked, isolated **Board** (`style.md`, `manner.yaml`, `INSTRUCTIONS.md`, `reference_blueprint.json`) so every future **Run** reproduces the exact pacing, hooks, framing, motion, typography, and **Audio DNA** on brand-new topics.

## Two Entry Modes

- **Mode A — Clone + Graduate Style (default):** Rebuild the **Reference** video for the user's **Account** (`Run #1`, the calibration clone), verify it side-by-side against the original, record a human **Verdict**, then graduate the converged constants onto a reusable **Board** for `Run #2..#N`.
- **Mode B — Extract Style Only:** When the user supplies 1–3 **Reference** videos of one format and asks only to capture the repeatable **Style** for original topics, run Steps 1–2 across the references, graduate the **Board** directly (Step 6), and immediately plan the first original **Run** on their new topic.

## End-to-End Protocol

1. **Orient & Create Target Board (`context` + `style`)**:
   - Call `context` to verify the active **Account**, `ACCOUNT.md`, **Cast**, `capabilities`, `media_tools` (`ffmpeg`, `yt_dlp`), and `engines.hyperframes`. If no **Account** exists, switch to `openclips-setup` first.
   - Create a dedicated isolated **Board** via `style` (`action: new`, `account`, `name: "<descriptive style name>"`). Never name another creator, channel, or competitor in the Board name or `style.md`.
   - *Done when*: target `account`, `board`, and existing **Cast** assets (`cast` `action: list`) are known.

2. **Deconstruct & Virality Gate (`account` `action: scout`, `sub_action: deconstruct`)**:
   - **Single-key / `$0` start:** Pass `payload: {source: "<url_or_mp4>", brand: "<account_name>", platform: "<platform>", board: "<board_id>", deep_audio: true, telemetry_only: true}` for an instant **`$0.00`** offline pass (local telemetry + `$0` local spectral Audio DNA + `$0` 4-fps contact sheets — **zero `BYTEPLUS_API_KEY` or extra keys needed**). If the reference is a remote URL, verify `context.media_tools.yt_dlp.ok` first (local MP4s work without `yt-dlp`).
   - **Optional full Layer-2 Blueprint v2:** If `context.capabilities.paid_layer2_review.ready` is true and the user wants automated multimodal `beat_map` + `swappable_slots` + `why_it_went_viral`, quote `telemetry_only: false` (`$X.XX` + file disclosure) and wait for explicit approval. Otherwise, build the slot matrix directly from the `$0` telemetry + contact sheets with your own vision!
   - **Counterfactual Virality Check & Copyright Firewall:** Warn if primary drivers are `CONFOUND` (celebrity halo / news fluke) before spending. Lock every item in `stays_behind` (original brand marks, music, voices, faces, copyrighted footage) as strictly non-copyable.
   - *Done when*: reference measurements/blueprint and the confined reference clip are saved on the **Board**.

3. **Route Clone Mode & Confirm the "What to Swap" Slot Matrix**:
   - Read [references/slot-swap-contract.md](references/slot-swap-contract.md) and confirm the `clone_mode` (`talking_head_edit_clone`, `motion_graphics_clone`, `product_ugc_clone`, or `cinematic_broll_clone`).
   - Present the timestamped **"What to Swap" Slot Matrix** showing each slot's window, preserved structure, proposed replacement from `ACCOUNT.md` / **Cast**, and 4 per-slot choices (`AI writes`, `User types`, `Upload`, `Generate` with `$X.XX` estimate).
   - For audio-heavy references, load [references/audio-dna-matching.md](references/audio-dna-matching.md) to match WPM (`±10%`), vocal register, Voice-to-BGM ratio, and real-material SFX (`openclips-sfx` routes automatically under `OPENCLIPS_API_KEY`).
   - *Done when*: the person approves the slot replacements and any new **Cast** / **Consent** records are registered.

4. **Draft Plan, Motion Craft & Transparent Cost Approval (`plan` + `generate` + `job`)**:
   - Load `plan` (`action: guide`, `topic: direct`), `topic: hooks`, and `topic: format`.
   - For `motion_graphics_clone` or mixed HTML overlays/transitions, read [references/motion-and-seam-doctrine.md](references/motion-and-seam-doctrine.md) and prefer the 13 bundled offline widgets in `kit/video/widgets/`. Every video plan and HTML scene is checked at `$0` by the deterministic `seam_gate` linter.
   - For motion-guided shot re-shoots on `video` or `presenter` items, pass `motion_guide: {source, start_s, end_s, mask_boxes, clean_plate, playback_rate}` — always anchored to an explicit brand opening `frame` or approved **Cast** `assets` (strict zero-identity-cloning firewall).
   - Validate with `plan` (`action: check`, `dry_run: true` while drafting, then commit), present immediate wave + full plan total (`$X.XX` + credits) + file disclosure, get explicit approval, generate takes (`generate` + `job` `action: wait`), inspect `$0` 4-fps contact sheets on every clip (`openclips-video-review` Mode 1), and pick winners (`generate` `action: pick`).
   - *Done when*: all required media takes are visually inspected, picked, and ready for assembly.

5. **Build, `$0` Against-Reference Iteration & Side-by-Side Verification (`render`)**:
   - Inspect key timestamps and cut windows at `$0.00` before full render via `render` (`action: snapshot`, `inspect: {at_s, range_s, step_s, zoom, against_ref, review}`) and fast partial previews (`action: build`, `inspect: {range_s: [0, 3], quality: "draft"}`).
   - **Absolute-Target Iteration:** Fix one axis at a time using exact numbers (`px`, `%`, `hex`, `s`, GSAP ease) and freeze every axis that already matches.
   - Run full `render` (`action: both`; add `critic: true` only when `context.capabilities.paid_layer2_review.ready` is true and approved). Inspect cut strips, `reference_parity` deltas, and `edit/sbs-vs-ref.mp4` before presenting.
   - *Done when*: measured verification passes, `reference_parity` holds within tolerance, and the person watches the output alongside the reference.

6. **Verdict & Style Board Graduation (`verdict` + `style`)**:
   - Record the person's exact judgment via `verdict` (`openclips-verdict`).
   - **Graduate the Reusable Style Board:**
     - `style` (`action: learn`, `style_parts: {drawn, colours, finish, avoid, feel}`, `manner_patch`, `look_patch`, `approve_style: true`) — writes validated `style.md` (zero creator/brand names), `manner.yaml`, and `look` palette.
     - `style` (`action: patch`, `playbook_mode: replace_section`, `section`, `new_text`) — saves the reusable beat skeleton, 0–3s hook grammar, motion/seam rules, slot template, and `stays_behind` list into `INSTRUCTIONS.md`.
   - **Batch Viral Variant Factory (`plan` `action: variants`):** Spawn 3–10 low-cost hook, awareness-stage, or multi-language/dialect (`en`, `sr` ekavian/ijekavian, `hr`) child **Run**s (`dry_run: true` first to show exact `$X.XX` delta costs and `$0.00` `reuse_from` savings).
   - After 2–3 accepted **Run**s, offer `style` (`action: draft_pack`) to promote the graduated **Board** into a reusable **Style Pack**.

## Standing Rules

- Only `OPENCLIPS_API_KEY` is needed for generation — never ask users to configure `BYTEPLUS_API_KEY`.
- Follow `next` on every tool response and format all spend approvals to two decimal places (`$X.XX`).
- Keep `stays_behind` strict: copy editing rhythm, visual craft, and retention mechanics — never copy a third party's face, voice, soundtrack, brand marks, or raw whole-frame footage.
- Use active models only (`openclips-video` / `seedance-2.5`, `openclips-omni-flash`, `openclips-kling`, `openclips-avatar-6` / `heygen-avatar-6`, `openclips-voice` / `eleven-v4`, `openclips-sfx`); never recommend retired `veo-3.1`.
