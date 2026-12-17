# Motion Doctrine, Seam Craft & Pixel-Accurate Reference Reconstruction

Load this reference during Step 4 and Step 5 of `openclips-viral-clone` whenever cloning motion graphics, SaaS UI demos, kinetic typography, or hybrid HTML/video overlays.

## 1. The Vector Law (Continuous Camera Feel Across Cuts)

Every cut between HTML scenes or motion beats must preserve momentum instead of feeling like disconnected slides:

1. **Axis:** Keep X on X, Y on Y, and Z on Z across a cut; never trade axes mid-transition.
2. **Direction (including Z scale-sign):** Never mirror direction across a cut. On Z, growing scale = forward push and shrinking scale = pull back. Do not answer a receding exit with a grow-from-small entry.
3. **Matched Velocity:** Mirror eases across a cut (`power4.in` exit -> `power4.out` entry over matched distance and duration) so incoming velocity picks up where outgoing velocity left off.
4. **Cut Mid-Motion:** Place the seam while both sides are moving—settling to zero velocity before a cut creates a dead beat.
5. **One Dominant Film Current:** Pick one default directional current (e.g., LEFT for "next beat") and reserve vertical or Z-axis moves for meaning (UP = conclusion/elevation, Z-forward = diving into proof, Z-back = big reveal arrival).
6. **Perform, Never Wobble:** Ban aimless idle bobbing/floating between beats. Hold with purposeful stillness before a climax or keep a gentle directional drift toward the next camera station (`kit/camera_rig.js`).

## 2. Seam Render Hygiene (Zero White-Flash Guard)

- **Opaque stage ground:** Always paint the root canvas (`#root { background: var(--canvas-deep, var(--canvas, #09090B)); }`) so crossfades, opacity dips, or zoom-through seams never flash white on dark films. Verified automatically at `$0` by `core/seam_gate.py` during `plan check` and `render verify` (checks `seam_transparent_root`, `seam_dead_gap`, `seam_vector_law`, `seam_overlay_collision`, `seam_external_load`, `seam_nondeterministic_js`, `seam_idle_wobble`, `seam_per_frame_noise`, `seam_machine_font`).
- **Initialize states before timelines:** Always initialize hidden/starting transforms with `OpenClipsTimeline.set(...)` or `gsap.set(...)` before `fromTo(..., { immediateRender: false })` to eliminate 1-frame cut flashes.
- **Exact frame math:** Compute beat/cut timestamps as `floor(frame / fps)` to 6 decimals (e.g., frame 83 at 30 fps = `2.766666`, not `2.767` which lands 1 frame late).
- **Hard switches vs tweens:** If the reference pops an element onto screen in 1 frame, use an instant `.set()`—tween only elements that visibly move across multiple frames in the reference.

## 3. Absolute-Target Iteration Protocol

When refining against the reference via `render` (`action: snapshot`, `inspect: {at_s, range_s, zoom, against_ref, review}`):

1. **Correct one axis at a time** (timing -> layout/position -> typography size/weight -> color/backdrop -> easing/blur) and freeze every axis that already matches.
2. **Always state absolute targets, never relative nudges:**
   - Avoid: `"make the title a bit bigger and move it up slightly"`
   - Use: `"set headline font-size: 76px, letter-spacing: -0.02em, top: 18%, color: #F5F2EB, ease: power3.out over 0.34s"`
3. **Measure text from ink, not by eye:** Match measured `caption_band` / `ink_metrics` height in pixels first, then adjust `letter-spacing` and weight (bundled `kit/fonts/` only, minimum `30 px` phone legibility).
4. **Captions switch on exact visual events:** Use ASR (`Scribe`) for verbatim words, and align caption appearance/disappearance to measured pixel switches in `caption_band` (or exact word boundaries cleanly `>= 0.20s` away from hard cuts per `video_verify.py`).
5. **Distill converged constants:** Once a round locks the exact values (px, hex, timing, ease), copy those constants into the **Board**'s `manner.yaml` and `INSTRUCTIONS.md` during Step 6.

## 4. Seek-Safe HTML/CSS/SVG Recipes (Deterministic in HyperFrames)

All effects must be purely seek-driven (no `requestAnimationFrame` drift) and never layer full-frame per-frame noise that bloats bitrate (`> 2.5 MB/s`):

- **Sweeping fill across letters:** Stack two copies of the word; tween the lit top copy's `clip-path: inset(0 100% 0 0)` -> `inset(0 0 0 0)` over the measured duration and direction.
- **Gradient typography:** `background: linear-gradient(<deg>, <c1>, <c2>); -webkit-background-clip: text; color: transparent;`.
- **Glass refraction type over footage:** Duplicate the shot inside an SVG `<clipPath>` containing `<text>`, apply `<feTurbulence baseFrequency="0.02" seed="7">` -> `<feDisplacementMap scale="48">`, add a `2px` dark stroke + light top rim, and group inside the shot's camera transform.
- **Outline display type:** `-webkit-text-stroke: <measured_px> <hex>; color: transparent;`.
- **Directional motion blur (whip pans / fast slides):** Attach an SVG `<feGaussianBlur stdDeviation="0 0">` to the moving wrapper and tween `stdDeviation` along the travel axis (`"24 0"` horizontal, `"0 24"` vertical); avoid symmetric CSS `blur()`.
- **Ghost trail on kinetic sweeps:** Place 2–3 trailing clones along the motion vector at `opacity: 0.45, 0.25, 0.12`.
- **Behind-subject depth typography:** Stack `background footage < display text < adapters/matte.py foreground cutout` so headlines tuck naturally behind a presenter's head/shoulders.
- **3D continuous virtual camera:** Use `kit/camera_rig.js` (`OpenClipsCameraRig.attach`) for Van Wijk–Nuij logarithmic zoom (`0.4x` overview <-> `2.2x` macro dive) with C1-continuous velocity instead of stop-and-go linear tweens.
