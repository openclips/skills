# OpenClips 3D Floor Plan Kit (`kit/3d/`)

Brand-neutral procedural 3D architectural cutaway & floor-plan assets shared by both rendering engines from one canonical **`SceneSpec v1`** JSON:

| Asset | Role |
|---|---|
| `emerald_look.json` | Default architectural cutaway palette, 73 deg / 70 mm camera framing, and room-use floor materials (overridable per **Board** or custom **Reference** style). |
| `studio_engine.js` | Offline Three.js r187 WebGL2 Studio renderer (`N8AO 2.1` full-resolution 3D ambient occlusion + 48-sample Fibonacci overhead softbox accumulation + Blender `AgXToneMapping` + paired PBR `map`/`roughnessMap`/`bumpMap`/`clearcoat`/`sheen` + binary glTF 2.0 `.glb` exporter + `emerald_studio` / `evening_warm` presets). |
| `viewer.html` | Zero-CDN interactive 3D orbit/pan/zoom HTML viewer with progressive 48-sample Studio GI refinement, preset switcher, camera angles (`73°`, `45° Iso`, `Top 2D`), and `.glb` download. |
| `blender_floorplan.py` | Blender 5.x procedural builder, Cycles + OIDN studio renderer, `.blend` project saver, and `.glb` exporter (invoked via warm `rust-blender-mcp` or standalone `blender -b`). |

## Custom Style / Reference Override

Both engines load `emerald_look.json` by default and merge any custom look override JSON (`background`, `camera`, `palette`, `floor_mat_by_use`, `preset`, `theme_override: true`) so an **Account** or **Board** can switch to any custom visual **Reference** style without modifying geometry.
