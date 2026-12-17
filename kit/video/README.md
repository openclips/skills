# Video Layouts & Offline Scene Runtime (`kit/video/`)

This directory documents the universal video layout contract and offline scene runtimes implemented in `adapters/video_engine.py` and shared by both video engines (**EffectCraft** `0.25.1` and **HyperFrames** `0.9.75`).

## Dual-Engine Capabilities

- **HyperFrames** (`hyperframes@0.9.75`) — primary default engine (`auto`) for vertical (`9:16`), square (`1:1`), and landscape (`16:9`) edited timelines (`avatar-right`, `full-overlay`, `behind-head`); supports universal beats (`hook`, `title`, `stat`, `list`, `end_card`), HTML/UI/Three.js scene beats (`screen`, `cards`, `scene`), Light-Mode warm-paper polarity (`surface: light`), `behind-subject` / `behind-head` depth sandwiches, `placement: upper` editorial hooks, Scribe word-by-word captions, and all 7 closing modes.
- **EffectCraft** (`effectcraft-cli` 0.25.1) — optional/deprecated fallback for explicit vertical (`9:16`) non-HTML timelines or hosts without HyperFrames.

## Universal Closing Modes (`look.end_frame` / `edit.end_card.mode`)

1. `minimal_overlay` — logo + 1 editorial line + URL over the moving final shot with polarity-aware soft scrim.
2. `minimal_subject_aware` — same clean overlay anchored to `scene_analysis.json`'s clear zone (`top`, `bottom`, `center`, `split_top_bottom`) with width-capped logo (`<= 52%`).
3. `kinetic_poster_close` — bold uppercase word-by-word poster slam (`Oswald` / display bold + italic keyword) on a rich non-black brand slate (or warm paper in Light Mode).
4. `depth_reveal_close` — moving footage softened behind a subtle large watermark + centered editorial word-by-word reveal.
5. `clean_action_pill` — keeps the presenter / hero shot unobstructed while lifting a sleek bottom-third frosted CTA pill (logo + 1-line CTA + URL).
6. `fade_black` — rich brand-tinted deep slate fade (never flat `#000000` dead black) with subtle accent glow and centered word-by-word editorial reveal.
7. `sheet` — rising panel sheet reserved for explicit structured summaries / multi-bullet offers (`saas-product-demo`, explicit offer sheets).

## Offline Three.js Code-Animation Runtime (`code_animation` Grammar)

Both `kit/vendor/three.min.js` (Three.js r149 UMD) and `kit/vendor/three_scene_runtime.js` (`window.OpenClipsThree`) are auto-copied into every HyperFrames composition's `vendor/` directory so 100% offline deterministic Three.js scenes work in both `faceless-story` (2D-in-3D diorama / 8-bit / stylized 3D + Seedream transparent RGBA props) and `data-news-breakdown` (continuous 3D/2.5D motion charts spanning `canvas.visual_stage`).

**Deterministic scene contract (zero `requestAnimationFrame`):**
- Load `../vendor/timeline.js`, `../vendor/three.min.js`, and `../vendor/three_scene_runtime.js`.
- Seed randomness via `OpenClipsThree.mulberry32(seed)`.
- Drive every transform, camera sweep, sprite billboard, and 3D bar/line value strictly from `(t, progress)` inside `stage.mountTimeline(compId, (t, p, ctx) => { ... })`, which registers `window.__timelines[compId]` (for HyperFrames) and `window.renderFrame(frameIndex)`.
- Keep critical labels inside `canvas.safe` (`[96, 250, 984, 1500]` on 9:16), while letting 3D worlds and charts breathe across the full `canvas.visual_stage` (`[60, 180, 1020, 1540]`).

## Reusable Brand-Neutral Video Widgets (`kit/video/widgets/`)

Shipped offline HTML+CSS widgets (`<slug>.yaml` schema + `<slug>.html` template) exposed via `context` (`video_widgets`) and mounted from any beat via `beat.widget` + `beat.widget_vars`:

- `ranking-board` — top-N / tier / column / podium list with Semantic Anchor (`at_moment`) row reveals.
- `comment-sticker` — social reply / viewer question card bound to Board colour & type tokens.
- `depth-card-stack` — cascading proof/metric card stack that recedes gently as each new card lands.
- `emoji-reveal` — placeholder-to-symbol strip revealing icons/labels on exact spoken moments.
- `stacked-hook-box` — Frame-0 native TikTok/Reels stacked rounded-box opening hook (`lines`, `top_pct`, `size_vmin`, `align`) bound to Board `var(--ink)`, `var(--paper)`, and `var(--display)` (such as bundled `tiktok-sans`).

Every widget obeys `tools/validate.py:check_video_widgets`: zero hardcoded colours (Board tokens `var(--accent)`, `var(--ink)`, `var(--paper)`, `var(--on-accent)` only), zero machine fonts (`var(--display)` / `var(--carry)` only), zero external loads, and zero `<script>` tags.
