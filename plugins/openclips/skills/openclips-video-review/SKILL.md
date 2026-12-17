---
name: openclips-video-review
description: >-
  Watch, inspect, or audit a generated AI clip, draft video, or reference video
  (MP4 or TikTok/YouTube/Instagram/X URL) for visual continuity bugs, unexpected
  mid-clip cuts, frozen hands/limbs, flashes, lighting/prop defects, audio loudness,
  pacing, or viral structure. Use before assembling generated clips, before
  publishing a draft, or whenever asked "pregledaj video/klip", "šta ne valja u
  kadru", "da li se ruka čudno pomjera", or "analiziraj ovaj video".
---

# OpenClips Video Review & Reference Deconstructor

Audit individual generated clips, full draft videos, or viral **Reference** videos honestly through `account` (`action: scout`, `sub_action: review | deconstruct`) and your own multimodal vision — with **zero extra keys required** for `$0` telemetry + 4-fps visual QA.

## Honest 3-Tier Inspection Model

Never overclaim what automated telemetry alone can see. Always route through the right tier:

| Tier | Cost & Keys | What It Checks | What It CANNOT Check |
|---|---|---|---|
| **Tier 1 — Local Telemetry + Spectral Audio DNA** (`telemetry_only: true`) | **`$0.00` · Zero keys · Strictly offline** | Geometry, FPS, hard/soft cuts, flashes, full-frame freezes, black spans, silence, EBU R128 loudness (`LUFS`, `dBTP <= -1.0`), visual look, caption band, and `$0` local spectral Audio DNA (`deep_audio: true` needs **no `BYTEPLUS_API_KEY`**). | Object continuity, appearing/disappearing props, stray light, partial-frame freezes (e.g. frozen hand in moving scene), hand/eye anatomy, text spelling, spoken pronunciation. |
| **Tier 2 — Host-Agent 4-fps Vision QA** (Default Visual QA) | **`$0.00` OpenClips credits · Zero extra keys** | Open the generated `$0` 4-fps contact-sheet PNGs (from `telemetry.contact_sheets`, manifest `contact_sheets`, or `render` `action: snapshot`, `inspect: {range_s, step_s: 0.25}`) directly in your multimodal vision to inspect continuity, props, hands, gaze, lighting, flashes, and typography. | Speech pronunciation and audio mix nuances (ask the person to listen). |
| **Tier 3 — Optional Paid Layer-2 Audiovisual Audit** (`telemetry_only: false`) | Paid (Money-Gated) · Check `context.capabilities.paid_layer2_review` | Multimodal video + audio review (`SHIP` requires score `>= 8.0` and zero P0 blockers) or full Viral Blueprint v2 deconstruction (`beat_map`, `swappable_slots`, `why_it_went_viral`). | Draft `review` proxy covers up to `120s` (disclose `truncated_at_s` on longer videos). |

## Three Workflows

### Mode 1 — Pre-Assembly Single-Clip QA Gate (Run After Every Generated Clip)
1. Check `runs` warnings and `shots_measured` — flag any unexpected mid-clip cut on a single-shot clip immediately.
2. Open the clip's `$0` 4-fps `contact_sheets` PNG (or run `account` `action: scout`, `sub_action: review`, `payload: {source: "<clip.mp4>", telemetry_only: true}`) and visually inspect every panel for appearing props, stray light, partial freezes, hand contact, gesture order, eyes/face drift, and garbled text.
3. Decide **accept**, **trim**, or **regenerate** — and if rejecting, immediately log a clip-level `verdict` (`openclips-verdict`).

### Mode 2 — Draft / Team Video Audit (`sub_action: review`)
1. **Default fast single-key path (`$0.00`):** Call `account` (`action: scout`, `sub_action: review`, `payload: {source: "<draft.mp4>", reference: "<optional_ref>", telemetry_only: true}`). It makes **zero** network calls, generates `$0` contact sheets, and returns `MEASURED_ONLY` + `coverage`.
2. **Inspect contact sheets visually (Tier 2):** Open every generated contact sheet (plus dense frames around cuts or `flash_frames_detected` timestamps) and write timestamped `P0 / P1 / P2` fix instructions with exact numeric targets (`px`, `%`, `s`, `WPM`, `LUFS`, `hex`).
3. **Optional Tier 3 Paid Audit:** Only if `context.capabilities.paid_layer2_review.ready` is true AND the user wants paid audiovisual scoring, quote `telemetry_only: false` (`$X.XX`), wait for explicit approval, and deliver the 7-dimension Fix Sheet.

### Mode 3 — Viral Reference Deconstructor (`sub_action: deconstruct`)
1. **URL check:** Local MP4s work everywhere. For TikTok/YouTube/IG/X URLs, verify `context.media_tools.yt_dlp.ok` first (if missing, offer local MP4 or `brew install yt-dlp`). Treat `ingest_url` failures as failed fetches, never empty briefs.
2. **Run `$0` local preview or paid Blueprint v2:**
   - `$0` local telemetry + local spectral Audio DNA + contact sheets: `payload: {source: "<url_or_mp4>", brand: "<brand>", platform: "tiktok", board: "<optional_board_id>", deep_audio: true, telemetry_only: true}` (**zero `BYTEPLUS_API_KEY` needed**).
   - Full Layer-2 deconstruction (`beat_map`, `swappable_slots`, counterfactual `DRIVER` vs `CONFOUND`, `stays_behind`): quote `telemetry_only: false` only when `context.capabilities.paid_layer2_review.ready` is true and wait for `$X.XX` approval.
3. When the user wants to clone the reference and graduate a reusable **Board**, hand off to `openclips-viral-clone`.

## Mandatory Output Rule — Checked vs. Not Checked

Every review response MUST end with an explicit coverage block:
- **Checked:** exact duration covered, telemetry checks, number of contact-sheet frames visually inspected, and any Layer-2 window.
- **Not Checked:** every unchecked category (e.g., speech pronunciation, audio listening, frames past `120s`, or visual inspection if skipped).
- Never emit `SHIP` on a `telemetry_only` run (use `MEASURED_ONLY` until visual + human listening checks pass), and never tell the user to `"apply listed P0/P1 edits"` if no Layer-2 Fix Sheet ran.
