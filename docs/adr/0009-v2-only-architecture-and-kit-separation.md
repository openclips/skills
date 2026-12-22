---
status: accepted
---

# V2-Only Architecture, Kit Separation, and Static Regression Gate

We permanently remove the legacy v1 surface (`lib/`, `runners/`, `skills/`, `library/`, `packs/{looks,edits,industries}/`, non-`kind` formats, and legacy docs/tools) along with the subprocess `recipe` bridge (`core/recipes.py`, `adapters/providers/recipe.py`, `OPENCLIPS_RECIPES`), enforcing a single v2 execution path through the 9-tool `core/` + `adapters/` stack (`openclips-core`). Simultaneously, we separate platform-bundled renderer resources into a dedicated top-level `Kit` (`kit/` — brand-neutral static and video `Layout`s, desktop fonts, SFX, GSAP, and the YuNet face-detection model) distinct from the creative `Catalog` (`packs/`), package both cleanly with `config/models.yaml` for standalone wheel imports by external host backends, and enforce a hard static gate in `tools/validate.py` so v1 directories, imports, or subprocess recipes cannot re-enter the repository.

## Considered Options

- **Keep v1 frozen alongside v2 with a `recipe` bridge**: Preserves historical scripts in-tree, but allows agents and users to accidentally invoke legacy runners, duplicates model/provider configuration, and leaves `adapters/` coupled to `lib/`.
- **Merge `Layout`s and fonts into `packs/` or inside `core/`**: Keeps fewer top-level folders, but mixes brand-neutral rendering primitives with creative `Style Pack`s/`Format`s (or buries non-Python assets inside Python source modules).
- **Hard v2-only cut + top-level `kit/` vs `packs/` split + static gate**: Keeps a crystal-clear 3-layer model (`packs/` Catalog, `kit/` Renderer Kit, Workspace `Board`/`Run`), makes `openclips-core` truly self-contained, and mechanically prevents v1 regressions on every `make check`.

## Consequences

- Agents and users have exactly one execution path (the 9-tool v2 CLI, Local stdio MCP, Cloud Streamable HTTP MCP, and importable `openclips-core` package).
- `adapters/` owns its own lightweight HTTP/env helpers with zero dependency on `lib/`; `config/models.yaml`, `requirements.txt`, and `.env.example` contain only active v2 providers, tasks, and models.
- `kit/` provides a symmetric home for `kit/static/` (`page.html` + `layouts/*.html`) and future `kit/video/` `Layout`s, plus `kit/fonts/`, `kit/sounds/`, `kit/vendor/`, and `kit/models/`.
- `tools/validate.py` fails `make check` immediately if any forbidden v1 directory, `recipe` bridge file, `lib`/`skills`/`runners` reference, or non-`kind` format appears.
