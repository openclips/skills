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

## A Scene of Your Own (`device: scene`)

A scene is one HTML file under the **Account**, named by a beat: `{"id": "turn", "device": "scene", "scene": "scenes/turn.html", "start": 0, "end": 4}`. This is a whole one:

```html
<template><div data-composition-id="turn" data-width="1920" data-height="1080">
<style>
  @font-face { font-family: Inter; src: url("fonts/inter-variable.ttf"); font-weight: 100 900 }
  [data-composition-id="turn"] { position: absolute; inset: 0; overflow: hidden; background: #f2ead9; font: 700 96px Inter }
  #turn-bar { position: absolute; left: 160px; top: 600px; width: 480px; height: 96px; background: #ff6a2b }
</style>
<div id="turn-bar"></div>
<script>(() => {
  const tl = window.OpenClipsTimeline.timeline({ paused: true });
  tl.fromTo("#turn-bar", { x: 0 }, { x: 1120, duration: 0.5, ease: "power2.inOut" }, 1);
  (window.__timelines ||= {}).turn = tl;
})()</script>
</div></template>
```

- `data-composition-id`, the key in `__timelines` and the beat's `id` are the same word. Start other ids with it, since all scenes share one page.
- Fonts load from `fonts/<file>.ttf`, the names in `kit/fonts/`. Nothing loads from the network.
- Time starts at 0 with the scene. A canvas draws from `onUpdate` of one tween that spans the scene, at `tl.time()`, never from a clock of its own.
- One scene may hold a whole film, with cuts inside it, or each shot may be a scene of its own so that `edit.joins` can cover the cut between them.
- `render` (`action: snapshot`) draws frames in seconds. When the script fails, the frame shows its error.

## Offline Three.js Code-Animation Runtime (`code_animation` Grammar)

Both `kit/vendor/three.min.js` (Three.js r149 UMD) and `kit/vendor/three_scene_runtime.js` (`window.OpenClipsThree`) are auto-copied into every HyperFrames composition's `vendor/` directory so 100% offline deterministic Three.js scenes work in both `faceless-story` (2D-in-3D diorama / 8-bit / stylized 3D + Seedream transparent RGBA props) and `data-news-breakdown` (continuous 3D/2.5D motion charts spanning `canvas.visual_stage`).

**Deterministic scene contract (zero `requestAnimationFrame`):**
- Load `../vendor/timeline.js`, `../vendor/three.min.js`, and `../vendor/three_scene_runtime.js`.
- Seed randomness via `OpenClipsThree.mulberry32(seed)`.
- Drive every transform, camera sweep, sprite billboard, and 3D bar/line value strictly from `(t, progress)` inside `stage.mountTimeline(compId, (t, p, ctx) => { ... })`, which registers `window.__timelines[compId]` (for HyperFrames) and `window.renderFrame(frameIndex)`.
- Keep critical labels inside `canvas.safe` (`[96, 250, 984, 1500]` on 9:16), while letting 3D worlds and charts breathe across the full `canvas.visual_stage` (`[60, 180, 1020, 1540]`).

## Motion Blur (`edit.motion_blur`)

`true` opens the shutter for half of each frame (180 degrees, as on a film camera); a number from 0 to 360 sets the angle. Each frame is drawn several times inside the open shutter (8 times at 30 frames a second, 4 times at 60) and averaged in linear light, so DOM, SVG, canvas and Three.js scenes all blur along their real path. Where something moves so fast that those pictures would show as separate edges, that stretch is drawn once more with up to 8 times as many. A render takes about 3 to 20 times as long, most of all when much of the film moves fast, and needs free disk space for all those pictures while it runs: keep a few GB free for a film of a minute. Previews (`range_s`, `draft`, `looks`) and snapshots are drawn without it.

These stay sharp:

- captions, the closing frame and every Kit widget, since they carry the words, the numbers and the price
- an element inside `data-motion-blur="off"`. Put it on a price, a date, a figure or a proof that moves in a scene of your own. Put it on what is animated itself: a word that only rides on a moving box blurs with the box. `data-motion-blur="on"` turns blur back on inside
- in a scene that draws itself, whatever is placed by `tl.frameTime()` in place of `tl.time()`
- each frame that shows footage, because footage has the blur of its own camera

A cut between two shots never blurs. A cut that a scene makes inside its own `onUpdate` belongs on a whole frame (`tl.frameTime() >= at`), or one frame shows both sides. Only the Kit's timeline can be slowed down for the second drawing: a stretch in which a scene runs on another clock keeps its first pictures.

## A Hand That Holds the Camera (`camera: "handheld"`, `kit/video/hand.json`)

`{"source": "inbox/cup.jpg", "kind": "image", "start": 4, "end": 7, "camera": "handheld"}` in `edit.visuals` moves a picture as a real hand moved a phone. The movement was recorded, it was not made up, so it has no rhythm that the eye finds. Each picture starts at another place of the record. A photo is pushed in slowly at the same time.

Use it for a photo that stands between phone clips, and for a take that came out too still. Leave it off for a product on a studio ground, a screen, a chart and anything with small words. The picture is drawn about 6% larger so that no edge shows, so keep what matters away from the rim.

## Joins (`edit.joins`, `kit/video/joins/`)

A join covers the cut between two shots, whatever they are: drawn scenes, footage or one of each. Without one, a cut is a hard cut, which is right for most cuts.

```json
{"joins": [{"kind": "carry", "at": 4.2, "from": [20, 70, 60, 10], "to": [10, 20, 80, 45]}]}
```

`at` is the second where the next shot starts (or `at_moment`, a Semantic Anchor). In a chapter of an episode, `at` counts from the start of the chapter, and the moment is one that is spoken in it. The frame is fully covered for one frame on each side of it. `duration_s` and `color` (`accent`, `ink` or `paper`) are optional.

- `carry`: a block that both shots share grows from its box (`from`), fills the frame, and settles into its box in the next shot (`to`). Boxes are `[left, top, width, height]` in percent of the frame. Draw the object in both shots at those boxes.
- `page`: a sheet slides over the old shot and off the new one (`dir`).
- `aperture`: the picture closes on a point of the old shot and opens from a point of the new one (`from`, `to` as `[across, down]`).

Each record names a sound of the Kit that suits it. Land it on the cut with `hit_at`. Captions stay readable on top of a join, and the end card covers both, so end on a scene when the last join should open onto the closing frame. `plan` (`action: check`) refuses joins that overlap, and a build says when a join covers no cut.

To add one, write a `.yaml` record and an `.html` that draws from `--in` (0 to 1 until the frame is covered) and `--out` (0 to 1 after the cut) in the colour `--c`. A number of its settings arrives as a CSS variable (`from` as `--from-0`, `--from-1`), a word as a `data-` attribute. No engine code is needed.

## Reusable Brand-Neutral Video Widgets (`kit/video/widgets/`)

Shipped offline HTML+CSS widgets (`<slug>.yaml` schema + `<slug>.html` template) exposed via `context` (`video_widgets`) and mounted from any beat via `beat.widget` + `beat.widget_vars`:

- `ranking-board` — top-N / tier / column / podium list with Semantic Anchor (`at_moment`) row reveals.
- `comment-sticker` — social reply / viewer question card bound to Board colour & type tokens.
- `depth-card-stack` — cascading proof/metric card stack that recedes gently as each new card lands.
- `emoji-reveal` — placeholder-to-symbol strip revealing icons/labels on exact spoken moments.
- `stacked-hook-box` — Frame-0 native TikTok/Reels stacked rounded-box opening hook (`lines`, `top_pct`, `size_vmin`, `align`) bound to Board `var(--ink)`, `var(--paper)`, and `var(--display)` (such as bundled `tiktok-sans`).

Every widget obeys `tools/validate.py:check_video_widgets`: zero hardcoded colours (Board tokens `var(--accent)`, `var(--ink)`, `var(--paper)`, `var(--on-accent)` only), zero machine fonts (`var(--display)` / `var(--carry)` only), zero external loads, and zero `<script>` tags.
