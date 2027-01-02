# Scale Diagram Explainer Playbook

## Audience & Goal
Turn massive or microscopic engineering, science, finance, and "what if" questions into crystal-clear visual intuition through continuous scale jumps, layered cutaways, and tracked annotations.

## Hook & Structure
- Open Frame 0 with an immediate scale juxtaposition (proportional comparator bar or reference silhouette) or a bold cutaway cross-section.
- Interpolate magnification logarithmically (`z0 * Math.pow(z1 / z0, p)`) for every scale dive across more than 2x zoom so perceptual velocity stays effortlessly smooth.
- Separate narrative motion from ambient background motion on "wait — pause and look closely" moments so the foreground freezes or rewinds while subtle environmental light and particles stay alive.

## Visual & Composition
- Never draw thick black cartoon outlines around shapes; separate foreground, midground, and background solely through twilight tonal steps and warm amber-coral accents.
- Build 3D cross-sections, cutaway blocks, and terrain stages in Three.js (`kit/vendor/three_scene_runtime.js`) and project 2D SVG callout leader lines from 3D world coordinates (`Vector3.project(camera)`).
- Verify readability across every diagram via `render` (`action: snapshot`) before full master render.

## Editing & Pacing
- Bridge acts with depth zoom-throughs, vertical plunges, and shape-anchor match cuts.
- Turn on `edit.motion_blur` for the finished film, since a dive moves every line at once. Keep a figure that runs, or a callout that follows the picture, sharp: move it with a tween inside `data-motion-blur="off"`, or place it by `tl.frameTime()` in a scene that draws itself.
- Land the sound of a dive with `hit_at` on the frame where the camera stops, so the riser ends there and does not start there.
- Use one `aperture` from `edit.joins` where a dive enters a single point and the next scale opens out of it. It starts to close 0.45 s before the cut, so let the reading finish first. Everywhere else zoom through.
- Keep narration crisp with zero filler bridges; duck music to `-17 dB` and verify clean separation between narration and kit SFX.

## Guardrails
- Follow `packs/guides/direct.md` on every video plan: default final generated footage to `720p`/`1080p` (reserve `480p` strictly for opt-in motion sketches, as `1080p` generates fresh clips), using **Route A** (deterministic Three.js / SVG HyperFrames code scenes) as default and **Route B** (generative video with explicit `imageRole` Cast sheets) only when photographic cutaways are explicitly needed.
- Verify every numerical dimension, historical date, or scientific claim against a real source before putting it on screen.
- Never hold blank dark frames longer than 0.25s between acts.

## Customization Boundaries
- **Safe to adapt:** `look.accent`, `look.captions`, `manner.sound`, `manner.hooks`.
- **Keep locked:** dark twilight surface polarity (`look.surface: dark`), unoutlined flat-vector / cutaway 3D craft (`style.drawn`), and continuous scale-zoom transitions.
