---
format: floor-plan-3d
kind: static
title: Spatially verified 3D architectural floor plan render
panels: [1, 1]
words: {max: 0}
evidence: >-
  Defined on 2026-12-09 from Phase 0 dual-engine floor-plan benchmarks (Three.js r187 Studio and
  Blender 5.3 Cycles across CAD, watercolor, and duplex blueprints): delivers one uncropped 3D
  cutaway presentation frame (`panels: [1, 1]`, `words: {max: 0}`) backed by canonical `SceneSpec v1`
  geometry, 2D-to-3D overlay verification, `.glb` / `.blend` exports, and an interactive viewer.
---
One clean 3D architectural cutaway floor plan made from a verified 2D floor-plan blueprint, in the active board's style (defaulting to the studio architectural cutaway look, or overridden by the board's custom reference style). No words stand on the frame.

Before finalizing any frame, compile the 2D plan into canonical metric `SceneSpec v1` JSON via `adapters.scene3d.compile_blueprint`, visually check `overlay_check.png` against the 2D plan so every room, wall, door, window, stair, and fixture sits in its exact position, then render via `adapters.scene3d.render_floorplan` (`engine: "three"` for fast high-volume server renders + interactive viewer + `.glb`, `engine: "blender"` for hero Cycles GI + `.blend` + `.glb`, or `engine: "both"`).

Write the static plan as two items when tracking the output in a board run:

1. An `image` item describing the verified 3D floor plan view (or binding the rendered 3D cutaway via `cast` `action: keep` / `assets`) with clean studio margin and zero baked-in text.
2. A `panel` item whose `refs` names the image item, with no `words`.

`sizes` holds the size of the finished frame in pixels matching the ratio of `shape`.

```json
{"version": 1, "kind": "static", "format": "floor-plan-3d", "board": "<the board's id>",
 "sizes": ["1600x1600"],
 "items": [
  {"id": "cutaway", "job": "image", "shape": "1:1", "assets": ["blueprint"],
   "seen": "High oblique 73-degree architectural 3D floor plan cutaway of the blueprint centered on seamless studio paper with generous clean margin around the exterior walls, showing furnished living room, kitchen island, dining area, bedrooms, bathrooms, and balcony."},
  {"id": "p1", "job": "panel", "refs": ["cutaway"]}]}
```
