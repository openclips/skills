---
status: accepted
---

# HeyGen Avatar 6 for Long-Form Presenter Takes

We introduce a dedicated `presenter` job kind (`presenter.speak` task in `config/models.yaml`) producing audio-driven **Presenter Take**s from an approved `Cast` portrait (or optional `reference_video`) plus a `voice` track and optional `motion_prompt`, with HeyGen Avatar 6 (`heygen-avatar-6`) configured as the default engine for long-form talking-head runs (`long-episode` or talking-head takes exceeding short-form video model duration). When a user explicitly requests a specific capable model in a plan, that requested model is always honored (emitting an informational warning on long-form runs if the chosen model is not tagged `longform_presenter: true`). As a pragmatic, reversible exception to [ADR-0004](0004-openclips-default-provider-and-single-core.md), we ship a direct `heygen` provider adapter (`adapters/providers/heygen.py`, `HEYGEN_API_KEY`, targeting HeyGen v3 Model API `POST /v3/models/avatars`) immediately because `openclips.ai`'s `marketplace_proxy` does not yet expose `heygen-avatar-6`, while registering a config-ready `openclips-avatar-6` seam in `config/models.yaml` so migrating to the unified OpenClips credit wallet requires zero Python changes once backend support lands.

## Considered Options

- **Stitch 30-second general video-model clips for long-form talking heads**: Stays inside `openclips_api` today, but suffers from face drift, gesture looping, audio-sync breaks across cuts, and high per-second cost for multi-minute narration.
- **Hard-refuse every non-Avatar-6 override on long-form plans**: Guarantees Avatar 6 exclusively, but blocks users who deliberately ask for a specific alternative model.
- **Direct HeyGen v3 adapter now + config-only `openclips_api` seam + Avatar 6 default with explicit user override**: Delivers native 1080p/2K script-aware long-form **Presenter Take**s by default immediately, respects explicit user model choices, keeps voice synthesis and `-14 LUFS` mastering unified via our `voice` pipeline, and auto-wires generated **Presenter Take**s directly into `core/timeline.py` and `core/chapters.py` (`avatar-right` / `split-top`).

## Consequences

- `core/files.py` places `presenter` after `voice`, `image`, `music`, and `video` and before `panel` and `speech` in `JOBS`, enabling `voice` + `Cast`/picked `image` + optional `reference_video` inputs and downstream `speech` (`scribe-v2`) transcription.
- `plan` (`action: check`) routes long-form talking-head items to `heygen-avatar-6` by default while honoring any explicitly requested capable model (warning if a non-long-form model is explicitly chosen on a long-form run).
- Every local media file uploaded to HeyGen passes through the Money Gate (`core/jobs.py`), disclosing cost (`$0.10/s` Pro 1080p, `$0.145/s` Pro 2K, `$0.05/s` Turbo 1080p) and every leaving file in `Estimate` before spend.
