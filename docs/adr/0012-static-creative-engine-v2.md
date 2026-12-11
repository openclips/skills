# ADR-0012: AI-Native Static Creative Engine v2

**Status:** Accepted  
**Date:** 2026-12-07  

## Context

Early multi-vertical static evaluations exposed two structural weaknesses in static generation:
1. **Cookie-cutter HTML overlay monotony:** Every brand was forced through the same 4 dark-gradient Kit HTML templates (`over-picture`, `carousel-slide`, `quote-card`, `thumbnail-hero`), producing identical typography and dark gradients even for sunlit skincare, coastal boat tours, luxury architecture, and clinical medical distribution.
2. **Two systemic bugs:**
   - `.th-kicker` in `kit/static/layouts/thumbnail-hero.html` had its cap-height floor inflated to the full `youtube/thumbnail` `min_cap: 96` in `kit/static/page.html`, making small kicker badges explode to 135 px font size and collide with faces and logos.
   - Non-person static `image` items did not pass `nobody=True` and attached Style Pack `moodboard/` reference images (which can contain human presenters) onto product-only frames, causing presenter leakage.

## Decision

1. **Declarative Static Catalog (`packs/static/`):** Store all 62 AI-native creative presets (`presets.yaml`), 15 archetypes / 10 composition families / compose rules (`archetypes.yaml`), 31 vertical Creative Director briefs (`verticals.yaml`), and copy/CTA craft + BHS ijekavian dialect + visual-verify rules (`copy_rules.yaml`) purely as platform data, validated by `tools/validate.py:check_static_catalog`. Zero preset, model, or vertical names are hardcoded in `core/`.
2. **Declarative Model Tasks (`config/models.yaml`):** Add `static.compose` (`default: openclips-nano-banana-pro`, `retry_default: openclips-gpt-image-sunburst`) and `static.verify` (`default: gemini-4-argon`), leaving `picture.draw` unchanged for backward compatibility.
3. **AI-Native Compose + Quiet Re-Render (`core/static_compose.py`, `core/plans.py`):** Extend `image` items with optional `mode` (`photo` | `compose` | `rerender`), `preset`, `vertical`, `composition`, `no_people`, and `include_moodboard`. `mode: compose` builds a structured JSON Art Director Spec with contradiction-free composition rules; `mode: rerender` compiles a positive-only `<=300`-word quiet brief on `retry_default` with zero logo mention.
4. **Logo Draw-Gate + Pixel-True Code Compositor (`adapters/pictures.py`, `core/draw.py`):** Evaluate raster logo luminance/monochrome properties (`inspect_logo`); route light logos, dark-monochrome logos, and all layout-less native panels with `assets: ["logo"]` through pixel-true post-render compositing (`composite_logo`) with YuNet face avoidance, OpenCV high-contrast text/badge region masking (`detect_text_boxes`), sub-tile corner calmness scoring, compact/center-margin fallbacks, monochrome contrast recoloring, and frosted contrast pills only when needed. Layout-less native panels render directly in Python (`engine: native 2.0`) while emitting standard measured stills verified by `core/measure.py`.
5. **Static Visual Verification & `$0` Logo Rescue (`adapters/providers/google.py`, `adapters/critic.py`, `core/render_ops.py`):** Enable `render` (`action: verify`, `critic: true`) on static runs, combining `$0` pixel dead-band detection (`measure_dead_band`), multimodal verbatim/diacritic/logo/anatomy inspection (`critique_static`), deterministic hard-floor scoring (`interpret_static_verify`), automatic `$0` secondary-corner logo re-compositing (`core/draw.py:recomposite_native_logo`) whenever a native output fails solely on code-composited logo placement, and `quiet_rerender_brief` generation only when a paid retry is genuinely required.
6. **Systemic Bug Fixes:**
   - Support declarative per-slot `min_cap_scale` in `kit/static/page.html`, `core/frames.py`, and `core/measure.py`, setting `min_cap_scale: 0.38` on `thumbnail-hero`'s `kicker` slot.
   - Pass `people=False, nobody=True` and skip moodboard attachments on `no_people: true`, `compose`/`rerender`, and exact-product non-person static items unless explicitly overridden via `include_moodboard: true`.

## Consequences

- Existing 9-tool CLI/MCP contract (`core/tools.yaml`) and all Kit HTML layouts remain 100% backward compatible.
- Static creatives adapt genuinely to each brand's vertical, surface polarity, typography, and real imagery, while maintaining pixel-true exact logos and deterministic BHS/EN quality verification.
