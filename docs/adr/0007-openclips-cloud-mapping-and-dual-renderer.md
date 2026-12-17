---
status: accepted
---

# OpenClips Cloud Resource Mapping and Pragmatic Dual-Engine Rendering

In Cloud mode, `Workspace` maps 1:1 to an OpenClips Workspace, `Cast` items map directly to OpenClips `Elements` (avoiding duplicate cast storage), and `Account` holds an optional `brand_id` reference to an OpenClips `Brand` rather than requiring every channel to be an e-commerce brand; in Local mode, tenant state lives in a local directory while media generation calls `OPENCLIPS_API_BASE` via `X-Auth-Token`. Rather than blocking launch on backend changes, `adapters/providers/openclips_api.py` routes each model declaratively via its `proxy` field in `config/models.yaml`—defaulting to `marketplace_proxy` (`generate/marketplace_proxy/` and `generate/marketplace_proxy/preview_cost/`) for marketplace-served models (`seedream-5.0-flash`, `seedance-2.5`, `omni-flash`, `omnihuman-2.0`, etc.) and selecting `registry_proxy` (`generate/registry_proxy/` returning HTTP 202 and `generate/registry_proxy/preview_cost/`) for registry-served models such as GPT Image 2.6 Sunburst (`gpt-image-2.6-sunburst`) and Flare (`gpt-image-2.6-flare`), with zero hardcoded model names in adapter or core code (enabling `raw: true` once exposed to API tokens). Meanwhile, `adapters/video_engine.py` + `adapters/renderer.py` run **HyperFrames-first** as the primary default engine (`engine: auto`) for both vertical (`9:16`), square (`1:1`), and landscape (`16:9`) video, HTML/UI screens, and static **Layout**s locally and in the Cloud (using the OpenClips HyperFrames render service), while keeping EffectCraft (`effectcraft-cli`) strictly as an optional/deprecated fallback via explicit `engine: "effectcraft"` (or automatic local host fallback when HyperFrames is unavailable) for vertical non-HTML timelines.

## Considered Options

- **Block cloud integration until `raw` prompt mode, private R2 buckets, and cloud EffectCraft workers exist**: Cleanest end-state, but stalls delivery on external backend infrastructure work.
- **Duplicate Cast and render infrastructure in a second server**: Doubles maintenance and breaks wallet/element unity with `openclips.ai`.
- **Pragmatic immediate integration with explicit backend upgrade seams**: Delivers live Cloud + Local generation over `openclips.ai` immediately while isolating `raw` prompt pass-through, private signed R2 storage, and cloud EffectCraft workers as clean drop-in upgrades.

## Consequences

- Local users get zero-config access to 100+ OpenClips models using `OPENCLIPS_API_KEY` + `OPENCLIPS_API_BASE` while keeping full offline editing/planning and local state portability.
- Local and Cloud modes share HyperFrames as the primary default rendering engine across `9:16` and `16:9` (with EffectCraft retained strictly as an optional/deprecated local fallback), eliminating engine divergence between local workstations and Linux cloud workers.
- Cloud and Local modes share one `core/` package behind `Storage`, `Host`, `Provider`, and `Renderer` adapters.
