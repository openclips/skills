# ADR-0015: First-Class Social Copy, Multi-Platform Channel Catalog, HTML Kit v2, Source-to-Post Repurposing, and Static Performance Loop

**Status:** Accepted  
**Date:** 2026-12-08  

## Context

OpenClips Director v2 (`openclips-core`) delivers industry-leading brand-consistent static visuals ([ADR-0012](0012-static-creative-engine-v2.md)), deterministic pixel measurement + multimodal visual verification (`core/measure.py`, `core/static_compose.py`, `adapters/critic.py`), OpenClips **Memory** and **Reflection** ([ADR-0003](0003-tiered-memory-learning-loop.md)), Money Gate spend governance ([ADR-0006](0006-lean-nine-tool-mcp-and-money-gate.md)), and video-focused research, hook linting, and post-publish performance loops ([ADR-0013](0013-account-research-hooks-and-perf-loop.md)).

Four structural gaps remained for end-to-end **social media post production (text + images)**:

1. **No first-class post copy / channel rules / publish bundle:** Static **Format**s (`social-post`, `social-carousel`, `social-story`) rendered only on-image pixels (`out/*.png`) with no accompanying feed caption, thread items, `first_comment`/split-URL, per-image `alt_text`, platform character/fold/hashtag validation, LinkedIn PDF carousel export, or offline post preview (`out/preview.html`). Platform records in `packs/sizes/` covered only 3 networks (`instagram`, `tiktok`, `youtube`).
2. **Dark-centric `$0` HTML `Kit` and unindexed local `Cast` visuals:** `kit/static/layouts/` shipped only 4 dark-veil layouts, forcing light-editorial, bento stat, comparison, social-proof, and multi-role carousel posts onto paid AI generation (`mode: compose`), while `Cast` exact files lacked `$0` local visual metadata (polarity, palette, faces, calm zones) and `static.verify` did not check copy alignment between on-image text and the accompanying post body.
3. **No Account-scoped Source-to-Post ingestion & 1-to-N repurposing:** `account scout` lacked a deterministic URL/GitHub/YouTube/RSS content & image extractor with `used_urls` deduplication, real-image ranking prior to paid generation, and 1-to-N multi-channel campaign planning without angle repetition.
4. **Video-skewed post-publish analytics & noisy reflection proposals:** `packs/perf/rules.yaml` lacked static/carousel/thread KPIs, period-over-period comparisons, and `preset_id`/`layout_id` attribution, while `verdict` lacked explicit `edited_text` diff reflection and a max-1 pending proposal gate per **Board**.

## Decision

We implement all four phases cleanly inside the existing v2 architecture while strictly preserving the 9-tool contract (`core/tools.yaml` `< 10 KB`), zero hardcoded platform/layout/model/style names in `core/`, zero new runtime pip dependencies (`pyproject.toml`), zero OAuth/scheduler monoliths inside `core/`, and full `tools/validate.py` + `tools/eval_packs.py` mechanical enforcement:

### Phase 1 — First-Class Social Copy, Multi-Platform Channel Catalog & Publish Bundle
- **Declarative Channel Catalog (`packs/sizes/*.yaml`):** Expand platform size records from 3 to 9 networks (`instagram`, `tiktok`, `youtube`, `linkedin`, `x-twitter` with `aliases: [x]`, `facebook`, `threads`, `bluesky`, `pinterest`) and co-locate a declarative `post:` rules block (`max_chars`, `recommended_chars`, `fold_chars`, `count_unit`, `url_char_cost`, `max_hashtags`, `recommended_hashtags`, `alt_text_max`, `max_images`, `supports_thread`, `supports_first_comment`, `split_url_recommended`, `supports_pdf_carousel`, `style_cues`) alongside each platform's pixel sizes (`core/data.py:channels()`, `core/data.py:channel()`).
- **Optional `plan.post` + Pure Domain Linter (`core/files.py`, `core/social_copy.py`, `packs/guides/social-copy.md`):** Extend `PLAN` with an optional backward-compatible `post` object (`source_url`, `variants[]`) validated by Level-0 pure module `core/social_copy.py` (character/grapheme/URL-cost limits, above-the-fold hook checks, split-URL recommendations, hashtag & alt-text limits, EN+BHS cliché and ijekavian dialect guards, and per-channel post preview stats). Expose `social-copy` via `plan` (`action: guide`) with dynamic 2-step `CHANNELS` discovery.
- **Publish Bundle, PDF Carousel & Offline Post Preview (`adapters/pictures.py`, `core/draw.py`, `core/render_ops.py`, `core/outputs.py`, `core/steps/verdict.py`):** Emit `out/post.json` (`posts_and_comments`-compatible Publish Bundle with media SHA-256 and `alt_text`), `$0` pure-Python+OpenCV `out/carousel.pdf` when a carousel targets a `supports_pdf_carousel` size, and read-only offline `out/preview.html` (CSP-locked, zero JS) showing visual + caption + fold line + `first_comment` + `alt_text`. Bind `verdict` (`output: "post-bundle"`) to combined visual + `post.json` SHA-256 so any text or image edit invalidates prior approval (`needs_review`).

### Phase 2 — `$0` HTML Design System v2, Auto Asset Descriptions & Image-Copy Alignment
- **Semantic Design Tokens & `light`/`dark` Themes (`kit/static/page.html`, `core/frames.py`, `core/files.py`):** Support optional `theme: dark | light` on `look.json` and `panel` items, emitting derived semantic tokens (`--surface`, `--surface-alt`, `--on-surface`, `--muted`, `--border`, `--radius`) while keeping existing dark layouts 100% identical.
- **Seven New Brand-Neutral `$0` `Layout`s (`kit/static/layouts/`):** Ship `editorial-light`, `split-editorial`, `bento-stat`, `comparison-card`, `social-proof-card`, `carousel-cover`, and `carousel-cta` using strictly `--u` units, Board tokens, and bundled `kit/fonts/` type tokens.
- **`$0` Local Auto Asset Descriptions (`adapters/pictures.py`, `core/board_ops.py`):** Compute deterministic local `visual_meta` (`polarity`, `dominant_hex`, `has_face`, `calm_zones`, `stands`) on `cast keep` / `add_ref` with zero paid API calls and surface concise summaries in `plan guide`.
- **Image-to-Post Copy Alignment (`packs/static/copy_rules.yaml`, `core/static_compose.py`, `core/render_ops.py`):** Add `copy_aligned_with_post` and `post_alignment_note` to `static.verify` so numeric or factual mismatches between on-image copy and accompanying post text are flagged before delivery.

### Phase 3 — Source-to-Post Ingestion, Real-Image Extraction & 1-to-N Repurposing
- **SSRF-Safe Source Extractor (`adapters/research/extract.py`):** Reuse `adapters/research/brand_crawl.py:validate_crawl_url` and `adapters/network.py` to extract clean facts and candidate images from web articles, GitHub repos/releases, RSS/Atom feeds, and YouTube URLs, ranking real images before any paid AI generation.
- **Fact-Grounded Reports & `used_urls` Dedupe (`core/research.py`, `core/steps/account.py`):** Add `source_reports` SQLite storage with normalized URL deduplication and hygiene filtering under `account` (`action: scout`, `sub_action: ingest_url`, supporting both live URL fetch and `$0` offline `source_doc`).
- **1-to-N Campaign Repurposer (`core/research.py`, `core/steps/account.py`, `packs/research/rules.yaml`):** Add `account` (`action: ideas`, `sub_action: campaign_plan`) to fan out one verified source report into non-overlapping multi-channel post ideas (`campaign_id`, `angle`, `target_channel`, `recommended_format`, overlap lint).

### Phase 4 — Static/Carousel Performance Loop, Edit-Diff Reflection & Publisher Handoff
- **Static/Carousel/Thread KPIs & Period Comparison (`packs/perf/rules.yaml`, `core/perf.py`, `adapters/perf/csv_import.py`):** Add static/carousel KPIs (`carousel_swipes`, `swipe_completion_rate`, `save_per_reach`, `comment_rate`, `link_clicks`, `preset_id`, `layout_id`, `archetype`, `post_kind`), `applies_to`-scoped static diagnostic rules, `preset_id`/`layout_id` attribution, period-over-period `compare_previous_period()`, and LinkedIn/X/Postiz/TryPost CSV column aliases.
- **Edit-Diff Reflection & Max-1 Pending Proposal (`core/tools.yaml`, `core/steps/verdict.py`, `core/memory.py`):** Accept optional `edited_text` on `verdict`, extract explicit deterministic edit-diff signals (`extract_edit_diff_signals`), and enforce a max-1 pending distilled rule proposal per **Board** (`pending_proposal.json`, rule `<= 90` chars) so **Playbook** proposals stay focused and noise-free.
- **Out-of-Core Publisher Bridge (`tools/publish_bridge.py`):** Provide an optional standalone CLI outside `core/` and `adapters/` that reads `out/post.json`, verifies an `accepted` SHA-256 **Verdict**, defaults to `--dry-run`, and formats payloads for Postiz, TryPost, or generic webhooks.

## Consequences

- `core/tools.yaml` stays strictly at 9 tools (`8,123 B` YAML / `8,577 B` serialized MCP `< 10 KB`) with byte-for-byte CLI/stdio MCP/HTTP MCP/Python parity.
- Static social media **Run**s produce complete, verified, multi-platform text + visual packages (`out/*.png`, `out/carousel.pdf`, `out/post.json`, `out/preview.html`) with zero new runtime pip dependencies and zero OAuth/scheduler coupling in `core/`.
- Adding another social network, HTML **Layout**, static KPI, or copy rule remains a pure declarative data edit under `packs/` or `kit/`, mechanically verified by `tools/validate.py` and `tools/eval_packs.py`.

## Verification

- `.venv/bin/python tools/validate.py` — static gate (`validate: ok`) covering 9 platform size files + `post:` schemas, 11 brand-neutral static **Layout**s + semantic tokens, `packs/research/rules.yaml` (`repurposer`), `packs/perf/rules.yaml` (`static_diagnostic_rules`), 4 offline eval suites, zero hardcoded names in `core/`, and strict layer isolation.
- `.venv/bin/python tools/eval_packs.py` — 100% pass across all 4 offline deterministic suites (`hooks`, `guides`, `scripts`, `social_copy` — 54/54 cases).
- `make check` — full static gate + offline pytest suite including:
  - `tests/test_social_copy_and_channels.py` (Phase 1: 9 channels, alias resolution, grapheme/URL-cost/BHS ijekavian copy lint, Publish Bundle, PDF carousel, offline preview, combined SHA-256 **Verdict** invalidation)
  - `tests/test_static_kit_v2.py` (Phase 2: 7 new `$0` HTML **Layout**s, `light`/`dark` semantic tokens, `$0` local `visual_meta`, PDF builder, image-copy alignment verify)
  - `tests/test_source_to_post.py` (Phase 3: SSRF-safe URL/GitHub/YouTube/RSS extractor, `used_urls` dedupe, hygiene stripping, 1-to-N campaign repurposer)
  - `tests/test_static_perf_and_reflection.py` (Phase 4: static/carousel KPIs, idempotent SQLite migration, `applies_to` static rules, `preset_id`/`layout_id` attribution, `compare_previous_period`, LinkedIn/X/Postiz/TryPost CSV import, `verdict` `edited_text` diff + max-1 `pending_proposal.json`, and `tools/publish_bridge.py` `--dry-run` + strict SHA-256 gate).
