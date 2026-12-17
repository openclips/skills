---
name: openclips
description: >-
  Create, direct, revise, or finish a video, Reel, Short, TikTok, YouTube episode
  or documentary, ad creative, thumbnail, carousel, or visual post with OpenClips
  (`oc-mcp`). Load before the first `oc-mcp` production call and whenever the user
  asks to script, storyboard, generate video clips, fix a shot, or assemble visual
  content (e.g., "napravi video", "napravi reel/klip/epizodu", "izgeneriši kadrove",
  "sredi kadar") — even if they do not mention OpenClips, Accounts, or Boards.
---

# OpenClips Production Director

Use this skill for agent conduct around the 9-tool `oc-mcp` server (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`). Let `start.md` and `next` drive tool mechanics; use this playbook for fast onboarding, transparent spend UX, `$0` visual QA, creative directing, and clean failure recovery.

## Quick Start (Zero Friction)

1. **Missing `oc-mcp` tools?** Do not fabricate outputs. Point to `openclips-setup` or `https://openclips.ai/agent-setup/prompt.md` (Claude Code: `claude plugin marketplace add openclips/skills && claude plugin install openclips@openclips` -> `/plugin configure openclips@openclips`; Codex: `codex plugin marketplace add openclips/skills && codex plugin add openclips@openclips`; Hosted zero-setup: `https://openclips.ai/mcp/`).
2. **Orient in one call:** Call `context` (`include_catalog: true`). If no **Account** or **Board** exists yet, switch to `openclips-setup` for a 60-second setup. If the user wants to clone a viral **Reference** video into a reusable **Board**, switch to `openclips-viral-clone`.
3. **Establish the brief without interrogating:** Infer what you can; only ask missing essentials (platform/aspect ratio, language/dialect, real footage vs generated vs presenter, budget comfort). Load live rules via `plan` (`action: guide`, `topic: direct`) and `topic: format` before drafting any plan.
4. **Test the hardest shot first:** On a new multi-shot narrative (low light, character continuity, camera move, dialogue), validate the single hardest representative shot before scaling to a full 8-shot plan.

## Single-Key Capability Matrix (Only `OPENCLIPS_API_KEY` Needed)

Never ask users to add `BYTEPLUS_API_KEY` or multiple vendor keys.

| Capability | Key Required | Notes |
|---|---|---|
| Planning, `render` build/snapshot/verify, local telemetry, `$0` 4-fps contact sheets, `$0` local spectral Audio DNA | **None (`$0`)** | Works immediately out of the box. |
| AI image, video, voice, music, SFX (`openclips-sfx`), transcription, Cast Library (`element:<id>`) | **`OPENCLIPS_API_KEY` only** | One key covers full generation. Live-reloads from `~/.local/share/openclips/.env` or `/plugin configure`. |
| Downloading remote TikTok/YouTube/IG/X URLs | **None** (`yt-dlp` binary) | Local MP4 files need nothing; check `context.media_tools.yt_dlp`. |
| Optional paid Layer-2 audiovisual review / AI Critic | Optional analysis key | Check `context.capabilities.paid_layer2_review`; `$0` Host-Agent 4-fps Vision QA works without it. |

## Spend & Approval Conduct (Mandatory)

1. **Validate first without orphan runs:** Use `plan` (`action: check`, `dry_run: true`) while iterating drafts so you do not mint orphan `r_*` Runs; run without `dry_run` once ready to commit. Reuse already-generated approved clips/audio across child Runs or hook variants at `$0.00` via `reuse_from` (`plan` `action: variants`).
2. **Present one clear Approval Card before spending:** Always show:
   - **Immediate wave cost AND Full plan total** formatted to two decimals (`$X.XX`) + approximate credits (`$0.0125/cr`),
   - What starts now vs which dependent waves wait for creative `pick`s,
   - Exact workspace files leaving the machine (`estimate.leaves`),
   - A clear choice: *"Approve just Wave 1 (`$X.XX`), or approve the full plan (`$Y.YY`) once via `approve.ceiling_usd` (creative picks still pause for your visual choice without extra spend prompts)?"*
3. **Honest `approve.said`:** Pass ONLY the person's explicit affirmative words from the current turn *after* seeing the quote. Never pass casual commands (`"novi v4"`) or negative phrases (`"no"`, `"ne"`). When `next` carries forward a previously approved ceiling, explicitly state what is starting and for how much.

## Resolution Honesty
<!-- remove-when: native-draft-finalize -->
Default final footage to **`720p`** or **`1080p`**. State bluntly before generating `480p`: *`480p` is a disposable motion/timing sketch, NOT a provider-finalizable draft.* Moving to `1080p` generates brand-new video pixels at full `1080p` cost, and upscaling `480p` softens small faces and eyes.

## Mandatory Pre-Assembly Clip QA (`$0` Host-Agent Vision)

After every generated video clip finishes (`job` `action: wait` auto-records `manifest.json` and emits `$0` contact sheets):
1. **Check `shots_measured` / warnings:** If a single-shot clip shows an `unexpected mid-clip cut`, flag it immediately — do not hide it inside an edit.
2. **Inspect the `$0` 4-fps contact sheet visually:** Open the generated `contact_sheets` PNGs (or capture a dense cut strip with `render` `action: snapshot`, `inspect: {range_s: [t0, t1], step_s: 0.25}`) using your own vision before assembling or spending on dependent shots.
3. **Check six concrete things:** (a) unplanned mid-clip cuts, (b) appearing/disappearing props, (c) stray studio/window light or flashes, (d) hand-prop physical contact & gesture chronology, (e) face/eye identity & gaze direction, (f) garbled on-screen text.

## Directing Dark Narrative, Dialogue & Native Audio

- **Pick the right Style Pack:** Use `dark-narrative` (16:9 / 9:16, motivated practical light, `native_audio: preserve`) for moody documentary / true-crime / suspense stories instead of sunlit studio packs (`youtube-editorial`).
- **Prevent prompt bleed:** Inspect `prompts` returned by `plan check` before spending. Pass `include_moodboard: false` when strict dark practical lighting or exact Cast continuity matters. Explicit shot `camera` and `lighting` override conflicting Board prose.
- **In-scene dialogue + ambience:** When a character speaks inside the scene (whispering to another person, talking at a laptop) rather than addressing the viewer, set `to_camera: false` alongside `says` and specify diegetic ambience in `shots[].sound`.
- **Protect native clip audio:** If assembling native-audio or spoken clips on a Board whose `manner.yaml` sets `native_audio: mute`, explicitly pass `edit.audio.native_audio: {enabled: true}` (heeding `plan check`'s warning).
- **Keep Cast permanent:** Store permanent identity & full head-to-toe wardrobe in Cast `what`; keep temporary scene details (e.g., injuries, one-shot props) inside the shot's `seen`, never in global Cast.
- **Language rule:** Use `openclips-video` (`seedance-2.5`) for English, Spanish, Korean, Japanese, Portuguese, Malay on-camera speech; use `openclips-omni-flash` (`gemini-omni-1.2-flash`) for BHS (Serbian/Croatian/Bosnian/Montenegrin) and all other languages. Never use retired `veo-3.1`.

## Deterministic Recovery & External-Assembly Handoff

| Situation | Required Conduct |
|---|---|
| Deterministic `render` lint/engine failure | **STOP retrying identical builds.** Preserve the exact error + lint log path and report what needs fixing. |
| Music job refused / 404 | Optional music does not block video takes — offer local licensed audio, defer music, or remove the music item and continue. |
| Optional Layer-2 / Critic key missing | Run free measured `render verify` + `$0` Host-Vision 4-fps contact-sheet review and list what was not checked. |
| Clip rejected during production | Immediately record a clip-level `verdict` (`openclips-verdict`) in the person's own words before regenerating so Memory learns mid-project. |
| Final assembly/upscaling done off-plugin | Share `job.creative_id` / file provenance cleanly, then close the loop via `openclips-verdict` (clip verdicts + `memory_patch` + `perf record`). |

## Standing Rules

- Follow `next` on every response; never fabricate an approval or human **Verdict**.
- Keep global **Catalog** and **Kit** read-only; route all learning into **Account** **Memory** and **Board** patches.
