# ADR-0014: Word-Anchored Semantic Timelines, Cross-Run Variant Reuse, Fast Partial Inspection, Kit Video Widgets, and Declarative Directing Axes

**Status:** Accepted  
**Date:** 2026-12-08  

## Context

OpenClips Director v2 (`openclips-core`) excels at multi-**Account** isolation ([ADR-0001](0001-four-level-tenant-hierarchy.md)), cryptographic Money Gate spend governance ([ADR-0006](0006-lean-nine-tool-mcp-and-money-gate.md)), broadcast-grade audio mastering (`adapters/audio.py`), measured verification + Pre-Verdict Gemini Multimodal Critic (`core/video_verify.py`, `adapters/critic.py`), AI-native static creatives ([ADR-0012](0012-static-creative-engine-v2.md)), and closed-loop research, hook linting, and performance attribution ([ADR-0013](0013-account-research-hooks-and-perf-loop.md)).

However, five structural gaps remained in video editing agility, fast visual iteration, and A/B or multi-language variant scaling:

1. **Seconds-coupled timelines (`core/timeline.py`):** While captions align to ASR words (`spelled()`), `edit.visuals`, `edit.beats`, and `edit.audio.sfx` require raw floating-point seconds (`start`, `end`, `at`). Regenerating a voiceover, running `tight_cut`, or localizing between English and BHS invalidates every manual timestamp. Furthermore, `spelled()` uses a greedy scan that drops alignment on multi-word ASR splits, insertions, omissions, or BHS inflections, and has no dual-text display-vs-spoken notation (e.g., displaying `2012` or `API` while speaking `"dvije hiljade dvanaeste"` or `"ej-pi-aj"`).
2. **No explicit cross-Run artifact reuse (`core/plans.py`, `core/runs.py`, `core/jobs.py`):** Although `account` (`action: perf`) recommends 1-variable re-cuts (replacing only a 0–3 s hook while keeping the body) and Accounts frequently swap a single host, SKU, or language across variants, a new **Run** could not declaratively bind verified SHA-256 outputs from an earlier **Run** of the same **Account** at `$0` through the Money Gate.
3. **Full-encode iteration loop (`core/render_ops.py`, `adapters/video_engine.py`, `adapters/renderer.py`):** Checking a 2-second animation, caption adjustment, or cut handoff required encoding the entire MP4—even though our pinned `hyperframes@0.9.75` binary already supports native `snapshot --at/--range/--zoom/--against/--review` and `render --start/--end --quality=draft`. Reference forensics also lacked a `$0` transcript-linked dense frame grid printing spoken words strictly below each cell without covering original captions or graphics.
4. **Under-utilized `kit/video/` and single-style captions (`adapters/video_engine.py`, `adapters/face.py`):** Multi-speaker formats (`podcast-interview-clip`, street interviews) lacked speaker-role caption styles, joined multi-line karaoke highlight boxes, optional YuNet per-frame head-tracked speaker regions, and reusable brand-neutral offline HTML motion-graphics widgets in `kit/video/widgets/`.
5. **Coarse video directing controls (`config/models.yaml`, `core/prompt.py`):** Declarative **Prompt Profile**s ([ADR-0010](0010-prompt-profiles-and-neutral-cast-sheets.md)) enforce skin and optical realism well, but lacked declarative orthogonal directing axes (`composition_stability`, `camera_motion`, `edit_rhythm`, `performance`, `gesture`) and documented 3-angle master-shot continuity guidance.

## Decision

We adopt a five-part extension inside the existing Python 3.12+ v2 architecture, strictly preserving the 9-tool contract (`core/tools.yaml` serialized MCP tool schemas `< 10,000` bytes; MCP server instructions `packs/guides/start.md` `< 4,096` chars), layer isolation (`core/` data-agnostic & I/O-free; `adapters/` zero imports from `core/`), and Money Gate guarantees:

1. **Word-Anchored Semantic Timelines & DP Fuzzy Aligner (`core/anchors.py`, `core/timeline.py`, `core/plans.py`, `core/files.py`):**
   - Introduce Level-0 pure module `core/anchors.py` parsing optional inline **Semantic Anchor** markup in `edit.script` or item `says`:
     - Named ranges (*Selections*): `@{name} ... @{/name}` plus boundary affinity variants `@{~name}` / `@{/name~}` to bind inter-word pauses cleanly to incoming or outgoing visuals.
     - Named points (*Moments*): `@{name!}` / `@{~name!}`.
     - Dual text (display vs. spoken): `<display | spoken>`, atomic group `<display|>`, and spoken-only non-captioned span `<| spoken>`.
     - Speaker role cues (`<HOST>`, `<GUEST>`) and explicit caption cue breaks (`||`).
   - Upgrade `spelled()` to a fuzzy word-group aligner (`align_words`, since 29 December 2026 `core/speech_match.py`) handling O(N) exact fast-path, 1:N / N:1 splits and merges up to `max_group=4`, confidence weighting, Latin/Cyrillic script folding, and numeric/currency spans while staying 100% backward compatible with unmarked scripts.
   - Strip markup automatically into clean `spoken_text` before TTS dispatch (`voice.speak`) while keeping `display` tokens for captions.
   - Allow `edit.visuals`, `edit.beats`, and `edit.audio.sfx` to declare `during_selection` or `at_moment` (with optional `offset_s`, `duration_s`, `pad_start_s`, `pad_end_s`), resolved deterministically in `compile_timeline()`, persisted in `timeline.json["anchors"]`, and remapped cleanly across `tight_cut` in `remap_timeline_by_cuts()`.
   - Since 30 December 2026 a film may have any number of **Spoken Part**s (`core/talk.py`): each `voice`, each `video` or `presenter` item that speaks, and each recording with its `speech` transcript has its own script. Their **Semantic Anchor**s share one space of names, and one name in two scripts is a fault. A mark gets its second from the transcript of its own part. It then moves to the place where the film plays that part, also when the clip starts later, is trimmed (`in_s`, `out_s`, `edit.trims`), runs at another `speed`, plays twice or loses its pauses to `tight_cut`. A film with one voice that runs from its start is still read by `_resolve_speech_and_anchors`, so its timeline keeps its digest. `edit.script` stays the one script of a whole film, and no other line is then read for marks.
   - A script with marks whose recording says something else is the warning `recording_says_other_words` at `plan check`. `render` refuses the film when a picture, a beat, a sound or a join waits for one of those words, and the captions show what was said (`speech_match.OTHER_MARKED`).
   - Emit structured non-silent warnings for unused anchors (`unused_semantic_anchor`) and refuse missing referenced anchors at `plan check`.

2. **Explicit Cross-Run Artifact Reuse (`core/files.py`, `core/plans.py`, `core/runs.py`, `core/perf.py`):**
   - Support declarative `reuse_from: {run: "r_...", item?: "...", sha256?: "..."}` on individual paid items (plus top-level plan shorthand `reuse_from: {run: "r_...", items: [...]}`).
   - Enforce strict ADR-0001 tenant isolation in `core/plans.py:check()`: source **Run** must live inside the active **Account**, the referenced manifest row must exist with matching item kind, and its on-disk SHA-256 digest must match (refusing cross-**Account**, missing, or tampered files).
   - Satisfy verified reused items in `core/runs.py:stand()` at **`$0.00`**—materializing a self-contained copy into the new **Run**'s `raw/` folder with manifest provenance `reused_from: {run, row, sha256}`, excluding them from `core/jobs.py:quote()` billing while reporting `reused_items` and `saved_usd` in the **Estimate**, and feeding downstream items (`frame`, `ref`, `audio_ref`, `video_ref`) seamlessly.
   - Emit ready-to-use `reuse_from` hints inside `core/perf.py` 1-variable re-cut proposals.

3. **Fast Partial Inspection (`render` `snapshot` & `range_s`) + Word-Labeled Reference Grids (`core/tools.yaml`, `core/render_ops.py`, `adapters/renderer.py`, `adapters/video_engine.py`, `tools/scene_analyze.py`):**
   - Stay strictly within the `10,000`-byte serialized MCP schema ceiling by adding only `snapshot` to `render.action` and one flat object argument `inspect: {type: object}` (carrying validated keys `at_s`, `at_moments`, `range_s`, `frames`, `zoom`, `against_ref`, `quality`, `review`; rejecting unknown keys so typos are never silently dropped).
   - Wire `render` (`action: snapshot`) directly to pinned `hyperframes@0.9.75` `snapshot` (`--at`, `--range`, `--frames`, `--zoom`, `--against`, `--review`, `--no-end`, `--describe false`, `--no-browser-gpu`, `--json`), resolving `at_moments` through `timeline["anchors"]["moments"]` and saving stills into `edit/snapshots/` at `$0` without MP4 encoding.
   - Wire `render` (`action: build`, `inspect: {range_s: [s0, s1], quality?: "draft"}`) to native `hyperframes render --start s0 --end s1` + synced audio slicing, writing strictly to `edit/preview-<size>-<s0>-<s1>.mp4` so final `out/` deliverables and `run.json["video_outputs"]` caches remain untouched.
   - Add `$0` `adapters/video_engine.py:build_transcript_grid()` (exposed via `tools/scene_analyze.py --grid`) rendering dense or frame-exact contact sheets (`--every-frame`, `--around "<phrase>"`) with spoken transcript words strictly below each picture cell.

4. **Kit Video Widgets & Multi-Speaker / Head-Tracked Captions (`kit/video/widgets/`, `core/data.py`, `core/steps/context.py`, `adapters/face.py`, `adapters/video_engine.py`, `tools/validate.py`):**
   - Ship four brand-neutral, 100% offline HTML/CSS/GSAP widgets under `kit/video/widgets/` (`ranking-board`, `comment-sticker`, `depth-card-stack`, `emoji-reveal`), inheriting active **Board** tokens and `kit/fonts/` exclusively (zero machine fonts, zero hardcoded brand colours, zero network URLs), resolved across all 3 tiers (`adapters/paths.py`), exposed in `context` (`include_catalog: true`) as `video_widgets`, and statically verified by `tools/validate.py:check_video_widgets()`.
   - Add per-role caption styling (`captions.roles`), joined multi-line highlight-box karaoke (`stress: "joined-box"` / `karaoke: "trail"`), and optional YuNet per-frame `region_track` head-tracking (`adapters/face.py:track_speaker_regions()`) where `null` frames on cuts or occlusion hide that role's cue instead of fabricating positions.

5. **Declarative Directing Axes in `Prompt Profile`s & 3-Angle Continuity (`config/models.yaml`, `core/prompt.py`, `core/plans.py`, `packs/guides/direct.md`, `packs/styles/podcast-interview-clip/INSTRUCTIONS.md`):**
   - Add declarative `direction_axes` maps (`composition_stability`, `camera_motion`, `edit_rhythm`, `performance`, `gesture`) inside `config/models.yaml` `_profiles`, consumed generically by `core/prompt.py` (priority: item `direction` > `manner.yaml` `direction` > profile default; zero axis or model names hardcoded in `core/`).
   - Validate declared `direction` keys/values in `core/plans.py` with structured warnings on unknown keys (zero silent drop) and document the 3-angle master-shot continuity pattern in `packs/guides/direct.md` and `packs/styles/podcast-interview-clip/INSTRUCTIONS.md`.

## Considered Options

- **Adopt an XML-like custom video DSL and multi-package compiler graph:** Verbose for AI agents (~300+ lines per 20 s clip), violates our lean 9-tool `< 10,000`-byte JSON MCP contract, and duplicates `packs/` + `core/timeline.py`.
- **Embed or fork a third-party Node video compiler:** Prohibited both architecturally (external Node monorepo vs. pure Python `openclips-core`) and by license/maintenance boundaries. The features under this ADR are Python code of this repository.
- **Add multiple top-level arguments (`at_s`, `range_s`, `zoom`, `against_ref`) directly to `render` in `core/tools.yaml`:** Serialized MCP tool schemas are already at `9,889 / 10,000` bytes; adding multiple top-level arguments would breach the `< 10,000`-byte contract ceiling. Grouping inspection parameters under one flat `inspect: {type: object}` stays well under budget while maintaining strict runtime key validation.
- **Build a full bidirectional browser NLE with AST writeback or replace HyperFrames now:** Deferred; `hyperframes@0.9.75` already supplies native `--start`/`--end`/`snapshot --against/--zoom` capabilities at zero new engine risk.

## Consequences

- `core/tools.yaml` stays at strictly **9 tools** and `< 10,000` serialized MCP bytes; `packs/guides/start.md` stays `< 4,096` chars.
- Existing `plan.json` files using raw seconds, unmarked scripts, and single-style captions remain 100% backward compatible.
- `core/` remains 100% data-agnostic, I/O-free, and guarded by `tools/validate.py` + `tools/eval_packs.py` + offline pytest (`make check`).
- `GLOSSARY.md` adds **Semantic Anchor** as a canonical domain term.

## Verification

- `tools/validate.py` validates `kit/video/widgets/`, `direction_axes` in `config/models.yaml`, and layer/name hygiene across `core/anchors.py`.
- Full offline `make check` covers unit, integration, Money Gate, tenant isolation, CLI/MCP byte-parity, and deterministic pack evals across all five capabilities with zero live API calls.
