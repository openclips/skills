---
status: accepted
---

# Declarative Prompt Profiles and Neutral-Ground Cast Sheets

To eliminate plastic, airbrushed outputs across every image and video model without breaking the static rule that `core/` never names a model or provider, we move all model-specific prompt translation into declarative **Prompt Profile** blocks under `config/models.yaml` consumed by `core/prompt.py` (CTLT camera-first ordering for still photography, single-take prose vs timed multi-cut shot grammar, scope-locked reference bindings, positive-only anti-inverse-priming exclusions, acting/eye-aliveness cues, and per-model anti-retouch/anti-oversharpen counter-biases with a safe neutral fallback for unlisted models). Simultaneously, we replace the five-view `1:1` character sheet (`packs/sheets/character.md`) with a three-panel `16:9` single-face reference sheet on flat neutral mid-grey (`#B8B8B8`) isolated from graded photographic `Board` `Style` lighting and style test pictures, and add a dedicated `presenter-portrait` sheet (`packs/sheets/presenter-portrait.md`) for clean single-frame portraits ready for talking-head **Presenter Take**s.

## Considered Options

- **One flat prompt string for every model + five-view `1:1` character sheet inheriting full Board `Style`**: Simplest code, but five tiny faces dilute face detail, graded lighting bakes into the reference sheet and leaks into scenes, commercial-gloss `Style` words and stacked negative prompts trigger inverse priming and waxy skin, and model-specific biases (over-retouching, oversharpening, premature cuts on timestamps) go uncorrected.
- **Hardcoded `if model == ...` branches in `core/prompt.py`**: Quickly tunes individual models, but violates the v2 data-driven boundary (`tools/validate.py`), creates brittle code coupling, and fails on newly added models.
- **Declarative `Prompt Profile`s in `config/models.yaml` + neutral-ground 3-panel `character` sheet + `presenter-portrait` sheet**: Keeps `core/` 100% model-agnostic, gives every model realistic skin/optical direction tuned to its tendencies, isolates multi-angle `Cast` identity from scene lighting, and supplies clean single-face portraits directly to talking-head engines.

## Consequences

- `sheet.draw` defaults to `openclips-gpt-image-sunburst` (`gpt-image-2.6-sunburst`, routed declaratively via `proxy: registry_proxy`, alongside fast-iteration `openclips-gpt-image` / `gpt-image-2.6-flare`) for character sheets and avatar generation (chosen empirically from multi-model A/B human verdicts for highest skin/identity fidelity and edit consistency), while `picture.draw` and `style.draw` stay on fast `openclips-image` via `marketplace_proxy`.
- Photographic `character` sheets (`neutral_ground: true`) omit Board lighting/colour grade and style test pictures so the reference stays on a seamless flat neutral mid-grey canvas (one large 30° three-quarter face close-up + neck-cropped headless front/back body views, keeping human Cast assets simple at exactly two sheets: `character` for multi-scene/full-body continuity and `presenter-portrait` for single-frame talking-head/UGC scenes), while illustrated/stylized `Board`s continue applying their `Style` and `presenter-portrait` sheets inherit the `Board`'s realistic environment/lighting.
- Shipped photographic **Style Pack**s (`packs/styles/`) and `packs/guides/style.md` drop glossy commercial triggers and inverse-priming negative lists, joined by dedicated `ugc-handheld-phone` and `natural-studio-presenter` packs.
