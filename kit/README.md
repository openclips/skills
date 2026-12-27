# OpenClips Renderer Kit (`kit/`)

`kit/` is the platform's **Kit** (see `GLOSSARY.md`): the bundled, brand-neutral collection of rendering resources shared across all Workspaces, Accounts, Boards, and rendering engines (HyperFrames and EffectCraft).

## Three-Layer Architecture

OpenClips separates platform data into three distinct layers:

| Layer | Location | Owns | Changes when |
|---|---|---|---|
| **Catalog** | `packs/` | Curated creative defaults — `Style Pack`s (`styles/`), `Format`s (`formats/`), asset sheets (`sheets/`), platform size standards (`sizes/`), and creative guides (`guides/`). | Adding a new creative style, format, or platform spec. |
| **Renderer Kit** | `kit/` | Brand-neutral rendering primitives — static & video `Layout`s, desktop font shelf, sound effects, vendor JS, and local runtime models. | Adding a layout, bundled desktop font, SFX take, or runtime asset. |
| **Workspace** | `<workspace>/` (outside git) | Per-tenant Accounts, Boards (Style, Manner, Playbook, References, Cast, look colours), Runs, and Verdicts. | Creating content for a specific brand or channel. |

All platform data (`packs/`, `kit/`, and `config/models.yaml`) is bundled inside the `openclips-core` wheel and resolved at runtime via one deterministic three-tier resolver (`adapters/paths.py`, exposed through `core/data.py`):

1. `OPENCLIPS_DATA_DIR` environment variable (when set and non-empty).
2. Repository checkout root (when `packs/`, `kit/`, and `config/models.yaml` exist beside the checkout).
3. Bundled package data installed with `openclips-core` (for standalone wheel imports outside a checkout).

## Symmetric Structure

```text
kit/
├── README.md                  # This guide
├── static/                    # Static frame renderer (HyperFrames stills)
│   ├── page.html              # Single HTML shell injecting Board colours, light/dark semantic tokens, fonts, and layout
│   └── layouts/               # Brand-neutral static Layouts (*.html)
│       ├── bento-stat.html
│       ├── carousel-cover.html
│       ├── carousel-cta.html
│       ├── carousel-slide.html
│       ├── comparison-card.html
│       ├── editorial-light.html
│       ├── over-picture.html
│       ├── quote-card.html
│       ├── social-proof-card.html
│       ├── split-editorial.html
│       └── thumbnail-hero.html
├── video/                     # Target home for extracted universal video Layouts
│   └── README.md              # Video Layout contract guide
├── 3d/                        # Procedural 3D floor-plan kit (SceneSpec v1 -> Three.js r187 Studio & Blender 5.x)
│   ├── README.md              # 3D floor-plan kit guide
│   ├── emerald_look.json      # Default architectural cutaway palette, camera, and room floor defaults
│   ├── studio_engine.js       # Three.js r187 WebGL2 Studio renderer (N8AO + 48-sample Softbox GI + AgX + PBR + GLB)
│   ├── viewer.html            # Zero-CDN interactive 3D orbit viewer
│   └── blender_floorplan.py   # Blender 5.x procedural builder, Cycles OIDN renderer, .blend & .glb exporter
├── fonts/                     # Bundled desktop font shelf (*.ttf/*.otf + *.yaml + *-OFL.txt)
├── sounds/                    # Normalized 48 kHz mono SFX library (*.wav + SOURCES.md)
├── vendor/                    # Offline JS runtime libraries loaded beside pages (timeline.js, three.min.js, three-studio/)
└── models/                    # Local CV/ML runtime models (YuNet face detector ONNX + license)
```

## Adding a Brand-Neutral Static Layout

Static `Layout`s live in `kit/static/layouts/<id>.html`. One file adds a layout — no Python code names it (`core/data.py` discovers every `*.html` file dynamically).

Every static layout MUST follow these rules (mechanically enforced by `tools/validate.py` on `make check`):

1. **JSON header (`<!--layout { ... } -->`)** declaring:
   - `layout`: matches the filename stem (`<id>`).
   - `what` & `when`: concise description and usage guidance for planners.
   - `slots`: named `picture`, `text` (`max`, `rows`, `face`), and `logo` slots. Each text slot's `face` MUST be a type token defined by `kit/static/page.html` (`display` or `carry`).
   - `room`: two composition sentences per supported frame orientation (`tall`, `square`, `wide`) describing where the subject stands and which zone stays calm for copy.
   - `evidence`: factual design rationale and measurements.
2. **Zero fixed pixels (`px`, `pt`, `cm`, etc.)** — express every length as a share of the frame's short side using `var(--u)` (`1%` of `min(width, height)`), with `--most` and `--tall` controlling text fit.
3. **Zero hard-coded colours** — use only the Board's colour tokens (`var(--accent)`, `var(--ink)`, `var(--paper)`, `var(--on-accent)`) and page-derived semantic theme tokens (`var(--surface)`, `var(--surface-alt)`, `var(--on-surface)`, `var(--muted)`, `var(--border)`, `var(--radius)`, with `color-mix(...)` and `transparent` allowed).
4. **Zero machine fonts or external loads** — reference only `var(--display)` or `var(--carry)` and never load external URLs, `@import`, `@font-face`, `<script>`, or `<link>`.
5. **Never redefine page tokens** (`--accent`, `--ink`, `--paper`, `--on-accent`, `--surface`, `--surface-alt`, `--on-surface`, `--muted`, `--border`, `--radius`, `--u`, `--safe-*`, `--display`, `--carry`).

After adding `kit/static/layouts/<id>.html`, run `make check` to validate every invariant automatically.

## Adding a Bundled Desktop Font

Every output renders exclusively with bundled desktop font files from `kit/fonts/` — never machine/OS fonts (`EFFECTCRAFT_FONT_DIRS` points to `kit/fonts/` and HyperFrames loads `@font-face` files copied beside each page).

To add a new font:

1. Verify its licence permits redistribution (`OFL-1.1` or `Apache-2.0`) and place the licence text file in `kit/fonts/` (e.g., `<Family>-OFL.txt`).
2. Place the desktop font binary (`.ttf` or `.otf`, never `.woff2`) at `kit/fonts/<name>.ttf`.
3. Generate its verified metadata record (`kit/fonts/<name>.yaml`) using `tools/fonts.py`:
   ```bash
   .venv/bin/python tools/fonts.py record <name> \
       --source "https://<pinned-commit-or-release-url>" \
       --licence OFL-1.1 \
       --licence-file <Family>-OFL.txt \
       --nearest <existing-font-id>
   ```
4. Run `make check`. `tools/validate.py` verifies the SHA-256 checksum, glyph coverage (`covers`), licence file presence, pinned HTTPS source URL, and nearest fallback font.
