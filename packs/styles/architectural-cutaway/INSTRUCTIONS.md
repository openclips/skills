# Architectural Cutaway 3D Playbook

Turns 2D architectural floor plans into spatially verified 3D cutaway models and presentation renders (`.glb`, `.blend`, interactive HTML viewer, and 1600 px studio PNGs) using one canonical **`SceneSpec v1`** JSON compiled identically into **Three.js r187 Studio** (`N8AO` + 48-sample overhead softbox GI + `AgX` + PBR) and **Blender 5.3 Cycles** (`rust-blender-mcp` warm daemon).

## Audience & Goal

Serves real-estate developers, architects, interior designers, and property marketers who need accurate, fast, server-scalable 2D-to-3D floor plan visualizations and clean 3D models ready for interactive embedding or future 3D camera walkthrough references.

- **Spatial accuracy comes first:** Never hallucinate room layouts with direct image-to-image models alone. Always compile the 2D plan into metric `SceneSpec v1` via `adapters.scene3d.compile_blueprint`, inspect `overlay_check.png`, and confirm high wall alignment (`wall_f1_within_18cm`) before rendering final outputs.
- **Default style + custom Reference overrides:** The bundled default look (`kit/3d/emerald_look.json`) renders warm stone-ivory cyclorama paper, matte charcoal cut walls, European oak flooring, honed limestone wet rooms, Calacatta marble worktops, cream bouclé upholstery, and muted eucalyptus-sage accents. Any **Account** or **Board** can supply custom **Reference** images or `look_override` palette/camera/preset tokens (including `evening_warm` with practical lamps) without altering underlying room geometry.

## Hook & Structure

For static architectural deliverables (`floor-plan-3d`), open cleanly on the full uncropped cutaway centered with generous studio cyclorama margin (`~6.5%`) and zero overlaid dimensions, labels, or marketing clutter. When presenting a 2D-to-3D transformation reel (`short-edit` or `long-episode`), lead with the crisp 2D floor plan dissolving or cutting directly into the spatially locked 3D cutaway from the matching angle (`process-to-result`), followed by smooth room-by-room orbit or walkthrough glides.

## Visual & Composition

- **Canonical Camera (`73 deg` pitch, `70 mm` equivalent lens):** Eliminates wide-angle wall splay while showing both exact plan geometry and interior furniture depth cleanly.
- **Route A — Deterministic Dual-Engine 3D Pipeline (`adapters/scene3d/`, `$0` API cost, Preferred):**
  - **`engine: "three"` (server high-volume default, `~0.2–0.5 s` warm GPU):** Uses `kit/3d/studio_engine.js` with `N8AO 2.1` full-resolution 3D ambient occlusion, 48-sample Fibonacci overhead softbox accumulation, Blender `AgXToneMapping`, and paired PBR `map` / `roughnessMap` / `bumpMap` / `clearcoat` / `sheen` textures. Outputs `render_three.png`, validated binary `model_three.glb`, and an offline interactive `viewer_three/viewer.html` supporting `Emerald Studio` and `Evening Warm` presets.
  - **`engine: "blender"` (hero studio quality & editable `.blend`, `~9–14 s` CPU OIDN or `~2–3 s` CUDA/OptiX):** Uses `kit/3d/blender_floorplan.py` through a warm persistent `rust-blender-mcp` session (or direct `blender -b` fallback). Outputs editable `scene.blend`, `model_blender.glb`, `render_cycles.png`, and exact camera projection matrices (`camera.json`).
  - **`engine: "both"`:** Produces both engines from the exact same `scene.json` for side-by-side **Verdict** comparison.
- **Route B — Restyled Presentation & Video Walkthrough Takes (`packs/guides/direct.md`):**
  - Bind the verified Route A 3D render (or custom **Reference** style shots) via `cast` `action: keep` under `imageRole: "reference"` when generating custom editorial stills or camera-guided interior walkthrough clips.
  - Default final generated motion takes to `720p`/`1080p` (reserve `480p` strictly for opt-in throwaway motion sketches, as moving to `1080p` generates brand-new footage at full `1080p` cost).

## Editing & Pacing

For static `floor-plan-3d` runs, deliver the full uncropped render (`1` panel, `0` words). For video presentations built from the 3D outputs, keep calm `2.5–5.0 s` holds on the full cutaway and smooth steady orbital or spline camera transitions (`packs/guides/direct.md` rule 8), minimal subtle sound design (`-14 LUFS`, zero whoosh/whip SFX), and a minimal subject-aware closing frame (`look.end_frame: minimal_subject_aware`).

## Guardrails

- Always verify `overlay_check.png` against the source 2D plan before delivering final 3D renders; every wall, doorway, window, stair, and major fixture must sit in its true 2D position.
- Never bake labels, room names, square-meter callouts, logos, arrows, or watermarks into the 3D render itself; keep the architectural render clean so **Account** branding or captions can be composed separately.
- Never introduce harsh diagonal directional sunbeams in the default studio look; use diffused overhead softbox illumination with soft contact AO and feathered ground shadows.
- Validate every exported `.glb` binary with `adapters.scene3d.validate_glb` before handoff.
