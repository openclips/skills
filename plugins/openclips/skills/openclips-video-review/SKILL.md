---
name: openclips-video-review
description: >-
  Review any video end-to-end (0.0s to final frame) with actionable P0/P1/P2
  creator fix instructions, or deconstruct external trending/viral reference videos
  (MP4 or TikTok/YouTube/Instagram/X URL) into a timestamped Hook + Beat Map +
  Counterfactual Virality Teardown + Remix Brief + Board `reference_blueprint.json`.
  Use whenever auditing a draft/team video, comparing a draft side-by-side against
  a viral reference, or reverse-engineering a trending video to plan a remix.
---

# OpenClips Video Review & Viral Deconstructor

Audit full videos from `0.0s` to the final frame (never stopping after the 3-second hook) and reverse-engineer external trending/viral videos through the `oc-mcp` `account` tool (`action: scout`, `sub_action: review | deconstruct`) or standalone CLI (`python -m tools.video_lab`).

OpenClips.ai is a multi-model AI video and ad production platform offering 150+ live video, image, audio, and 3D models from one credit wallet (see https://openclips.ai/pricing.md), transparent pre-render credit pricing with failed-render refunds, Marketing Studio, OpenClips MCP, and Team/Enterprise controls (pooled credits, spend caps, SAML SSO, C2PA provenance).

## Two Modes on One Layer-1 + Layer-2 Engine

Both modes share a **two-layer architecture**:
1. **Layer 1 (Deterministic Telemetry — `$0` local):** FFprobe geometry/FPS/bitrate, OpenCV visual cuts & cadence (`cuts/min`, median shot, max static hold), FFmpeg `blackdetect`, `freezedetect`, `silencedetect`, EBU R128 loudness (`LUFS`, `dBTP`, `LRA`), word-level ASR transcription (anti-hallucination filtered), deterministic hard flags, and optional **Seed Audio 1.5** 3-stem separation (`speaker` / `sfx` / `bgm` ratios via `deep_audio: true`).
2. **Layer 2 (Native Audiovisual Analysis):** Watches AND listens to the full video proxy natively with Layer-1 ground truth injected (`GROUND TRUTH — DO NOT CONTRADICT`), preventing invented audio cues or missed mid/late-video defects.

## Mode 1 — Deconstruct a Trending / Viral Video (`sub_action: deconstruct`)

Use when given a viral TikTok, Instagram Reel, YouTube Short, or local reference MP4:

1. **Estimate or run `$0` telemetry first (`account` `action: scout`, `sub_action: deconstruct`)**:
   - Pass `payload: {source: "<url_or_mp4>", brand: "<brand>", platform: "tiktok", board: "<optional_board_id>", deep_audio: false}`.
   - Add `telemetry_only: true` for instant `$0.00` Layer-1 measurements (no external keys needed).
   - For full multimodal deconstruction, present the returned **Estimate** (cost + files disclosed) to the person and re-run with `approve: {estimate, said}` (unless covered by `auto_approve_under`).
2. **Deliver the Viral Blueprint + Remix Brief**:
   - **0–3s Hook Formula** (visual + spoken + on-screen text + scroll-stop mechanism).
   - **Granular Beat-by-Beat Table** (one row per visual state change / numbered point — never collapsed into coarse blocks).
   - **Counterfactual Virality Analysis** (`DRIVER` vs `SUPPORTING` vs `INCIDENTAL` vs `CONFOUND` — explicitly calling out celebrity/account-size biases that do not transfer).
   - **Stays Behind** (copyrighted assets, brand names, celebrity props NOT to copy) + **Actionable Brand Remix Brief** (reusable skeleton, 0–3s hook rewrite, shot list, audio recipe).
   - When `board` is supplied, `reference_blueprint.json` saves straight into that **Board** so `plan` (`action: guide`) and `render` (`action: verify`, `critic: true`) automatically inherit its pacing and hook structure.

## Mode 2 — Full-Video Creative Review (`sub_action: review`)

Use when reviewing a team-made, creator, or rendered draft video before publishing:

1. **Run `account` (`action: scout`, `sub_action: review`)**:
   - Pass `payload: {source: "<draft.mp4>", reference: "<optional_viral.mp4_or_blueprint.json>", brief: "<optional_brief>", creator: "<name>", platform: "tiktok", language: "<optional>", output_language: "en"}`.
   - Follow the same upfront cost approval (`estimate` -> `approve`, or `telemetry_only: true` at `$0.00`).
2. **Deliver the Creator Fix Sheet (`SHIP` / `FIX_AND_SHIP` / `RESHOOT`)**:
   - Lead with **What Works** (timestamped strengths) so feedback stays actionable and constructive.
   - Surface every **Deterministic Blocker** (`black_frames_present`, `clipping_true_peak`, `dead_hook_silence`, `dead_tail_silence`, `frozen_frames_detected`) — hard P0 blockers automatically prevent a false `SHIP` verdict.
   - Give **Prioritized `P0 / P1 / P2` Fix Instructions** with exact timestamps (`0:08`, `0:32–0:38`), effort class (`zero_cost_edit` vs `regenerate_clip` vs `reshoot`), exact action, and why it matters.
   - Include the **7-Dimension Scorecard**, **Full-Video Beat-by-Beat Review** (0.0s to end), and **Side-by-Side Reference Comparison** when a reference was supplied.

## Standalone Local CLI (Optional)

```bash
python -m tools.video_lab deconstruct <url_or_mp4> --brand "Acme" --deep-audio --out-dir ./out
python -m tools.video_lab review <draft.mp4> --reference <viral.mp4> --creator "Alex" --out-dir ./out
python -m tools.video_lab review <draft.mp4> --telemetry-only
```

## Standing Rules

- Never judge a video from the first 3 seconds alone; verify every beat through the final frame.
- Never invent spoken quotes, captions, or sound effects not heard in the audio track or measured in Layer-1 telemetry.
- Never skip explicit upfront cost approval when `estimate.to_pay_usd > 0` unless covered by the Account's `auto_approve_under`.
