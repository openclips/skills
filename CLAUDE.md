# Agent Instructions

Canonical instructions for this repository; `AGENTS.md` points here. OpenClips is a v2-only Python 3.12+ platform (`openclips-core`) that produces brand-consistent videos, short-form reels, thumbnails, static posts, and carousels in any language.

## Choose Your Mode (Read First)

- **Using OpenClips to produce content (creating videos, reels, posts, carousels):**
  1. Use the `oc-mcp` MCP tools directly (root [`.mcp.json`](.mcp.json) auto-attaches `oc-mcp` in this checkout). If `.venv` is missing, run `make setup` once (finishes with a 1-second `make doctor` check).
  2. **Do NOT copy files out of `plugins/openclips/skills/` manually, and do NOT run `make check` or `pytest` during setup or content production**—the test suite is for repository contributors only.
  3. Always call `context` first (it reports ready `providers` and `engines`), follow `next` on every tool response, and format every spend approval amount shown to the user with **two decimal places** (`$X.XX`, e.g. `$2.36`, `$0.40`).
- **Developing this repository (changing `core/`, `adapters/`, `packs/`, `kit/`, or `tests/`):**
  1. Check `git status --short --branch` and preserve any existing edits.
  2. Read [GLOSSARY.md](GLOSSARY.md) and the relevant ADRs in `docs/adr/` (`0001`–`0015`) before designing or changing behavior. Use the exact canonical vocabulary and avoid every `_Avoid_` synonym listed in `GLOSSARY.md`.
  3. Never read or print `.env` for orientation; use [.env.example](.env.example) and [config/models.yaml](config/models.yaml).
  4. Run `make check` after repository code or pack changes (not during content production).

## Single V2 Execution Path (Mandatory)

OpenClips has **one** execution surface: the 9-tool v2 contract in [core/tools.yaml](core/tools.yaml) (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`), served with identical JSON parity across four interfaces:

- **CLI:** `.venv/bin/python -m core.cli --workspace <path> <tool> [--arg value ...]`
- **Local stdio MCP:** `.venv/bin/python -m core.mcp --workspace <path>`
- **Cloud Streamable HTTP MCP:** `.venv/bin/python -m core.mcp --http --workspaces-root <path>` (or mounted via `core.mcp.http_app` / `adapters/http_server.py`)
- **Python package (`openclips-core`):** `core.tools.call(ws, name, args)` using `Workspace` and `Storage`/`Host` adapters

**Explicit v1 prohibition:** Never recreate, import, or invoke retired v1 patterns. Specifically, do not introduce `lib/`, `runners/`, `skills/`, `library/`, `packs/looks/`, `packs/edits/`, `packs/industries/`, subprocess `recipe` bridges (`core/recipes.py`, `adapters/providers/recipe.py`, `OPENCLIPS_RECIPES`), or any **Format** file without `kind` (`static` or `video`). `tools/validate.py` mechanically fails `make check` on v1 imports or invalid pack contracts.

## Repository Layout

- `core/` — Platform core behind `core/tools.yaml`: the 9 steps (`core/steps/`), Money Gate (`core/jobs.py`), OpenClips **Memory** & **Reflection** (`core/memory.py`), **Account**/**Board**/**Run** state, planning, timelines, and verification. Read [core/README.md](core/README.md) before changing `core/` or `adapters/`.
- `adapters/` — Pure I/O layer (zero imports from `core/`): media providers (`adapters/providers/`: `openclips_api`, `google`, `byteplus`, `elevenlabs`), dual-engine video/static renderers (`renderer.py`, `video_engine.py`, `cloud_renderer.py`), audio mixdown, YuNet face framing, local/cloud `Storage`, `Host`, Streamable HTTP MCP (`http_server.py`), and the 3-tier asset resolver (`paths.py`).
- `packs/` — Platform **Catalog**: global **Style Pack**s (`styles/`), **Format**s (`formats/`), platform size standards (`sizes/`), **Cast** sheet layouts (`sheets/`), and agent guides (`guides/`). See [packs/README.md](packs/README.md).
- `kit/` — Brand-neutral **Kit**: static HTML shell and **Layout**s (`static/`), target video **Layout**s (`video/`), bundled desktop font shelf (`fonts/`), normalized 48 kHz SFX (`sounds/`), offline JS (`vendor/`), and YuNet ONNX face model (`models/`). See [kit/README.md](kit/README.md).
- `config/` — Active v2 model list (`models.yaml`, documented in [docs/models.md](docs/models.md)) and optional git-ignored host overrides (`host.example.yaml` -> `host.yaml`).
- `tools/` — Static validation gate (`validate.py`), font record helper (`fonts.py`), account export/import sync (`account_sync.py`), and model probe recorder (`model_test.py`).
- `deploy/` — Cloud render worker container (`deploy/cloud-render-worker/`).
- `docs/` — Architecture overview ([docs/architecture.md](docs/architecture.md)), active models guide ([docs/models.md](docs/models.md)), and ADRs (`docs/adr/0001..0015`).
- `tests/` — Offline pytest suite (`tests/conftest.py` blocks sockets, child workers, and live renderers).

## Core Architecture & Money Gate Rules

- **Hierarchy & separation:** Maintain strict four-level isolation (`Workspace → Account → Board → Run`, ADR-0001) and three-layer data separation (`packs/` **Catalog**, `kit/` **Kit**, and out-of-git **Workspace**). `adapters/paths.py` resolves platform data in 3 tiers: `OPENCLIPS_DATA_DIR` -> checkout root -> bundled `openclips-core` wheel data.
- **Layer boundaries:** In `core/`, imports go strictly down (`core.cli`/`core.mcp` -> `core.tools` -> `core.steps.*` -> Level 0 `core/*` -> `adapters/*`). Steps never import other steps. `adapters/` never imports `core/`. Only `adapters/` opens sockets or starts child processes. No file in `core/` may hardcode a provider, model, **Style Pack**, **Format**, sheet, size, **Layout**, or font name.
- **Money Gate (`core/jobs.py`):** Every paid action returns a free **Estimate** (cost + external file disclosure) first and never spends without explicit approval naming that **Estimate** digest (or an **Account**'s explicitly configured `auto_approve_under` ceiling, which defaults to `0`). Only `core/jobs.py` may reference a provider adapter's `submit`. Job records are written before dispatch, never paid twice, and `uncertain` states settle only by explicit human `job` (`action: settle`).
- **OpenClips Memory & Reflection (`core/memory.py`):** Keep `USER.md` (`<= 1,500` chars) and `ACCOUNT.md` (`<= 2,500` chars) strictly bounded and sanitized against prompt injection and secret leakage. Patch **Board** **Playbook** (`INSTRUCTIONS.md`) incrementally with backups, index **Verdict**s and **Run**s in `memory.sqlite` (FTS5), and trigger **Reflection** after every human **Verdict**.
- **Zero paid calls in tests:** Always mock paid providers and external renderers in tests. Make the smallest complete change; add new **Style Pack**s, **Format**s, sizes, **Layout**s, or fonts as data files before changing code.

## Quality Standards

These evergreen creative and technical standards come from human **Verdict**s and apply across every **Account**, **Board**, **Format**, and language. The canonical standing rules—including pacing, sound mix, presenter skin, and hook screens—are defined in `packs/guides/direct.md` (rule 8 and item 3) and applied in each **Style Pack**; change a rule there first.

- **Human Verdict comes first.** Measured metrics never prove a video or image is good to watch or hear. Record every human **Verdict** bound to its output checksum (`verdict`) and run **Reflection** to consolidate **Memory** and propose targeted patches to the **Board**'s **Style**, **Manner**, or **Playbook**.
- **Product in use & interactive motion graphics.** Never show static or mostly empty screenshots for SaaS or software UI screens. Rebuild product interfaces in code as interactive HTML/CSS motion graphics via HyperFrames, animating a clear action timed to the shot's stress word. Set UI labels in sentence case (never loud all-caps) and render ranked lists as clean bars.
- **Cutaways & visual consistency.** Keep one cohesive setting, lighting world, and cast continuity across a film. Start generated cutaways from picked keyframes anchored by the **Board**'s **Style** and **Cast** sheets rather than disconnected generic clips generated from words alone.
- **Presenter framing & smooth presence.** Keep the presenter's eyes inside the platform safe band (28–37% of frame height) in every steady frame. Change framing seldom and smoothly (never use unnatural tiny circular frames) and never leave the lower stage under a presenter band empty. Default 16:9 presenter videos to the universal `avatar-right` **Layout** (clean dark studio ground, rounded portrait card on the right at ~31% width, motion graphics on the left). Scale 9:16 motion graphics proportionally (`k = width / 1080`) with soft dark scrim separation over footage and vertically clear, non-colliding caption zones.
- **Typography & bundled Kit fonts only.** Size every word for phone legibility (no word under `30 px` or the **Format**'s `min_cap`). Keep grounds dark, clean, and accent-lit without clutter. Pair Inter Bold with warm italic serif Baskervville (falling back to Cormorant Garamond for Cyrillic coverage). Load every typeface exclusively from bundled desktop font files in `kit/fonts/`—never machine or OS fonts.
- **Text layout.** Set a headline of four or five words on two balanced lines, with no word alone on a line. Set a name title on two lines: the name, then position and company. Give text inner padding on every side of its box, and keep it off faces, hands and props.
- **Dual-Engine Video Routing (HyperFrames-first).** Use **HyperFrames** as the primary default video engine (`engine: "auto"`) for vertical (`9:16`), square (`1:1`), and landscape (`16:9`) videos, HTML/CSS surfaces, static posts, rebuilt product UI screens, `16:9` `avatar-right` views, and cloud/Linux workers (never layer per-frame noise or grain that bloats file size). Keep **EffectCraft** (`effectcraft-cli`) strictly as an optional/deprecated fallback for vertical non-HTML timelines via explicit `engine: "effectcraft"` (or automatic local host fallback when HyperFrames is unavailable).
- **Cohesive end card.** Bring the end card in smoothly as the final sheet rising into the frame, reading top-down and left-to-right (logo, clear ask as largest type, promise points, and address). Never cut to an empty dark frame and never stack elements awkwardly in the center. A premium brand's film (a **Style** built on camera moves) ends on a minimal end frame instead: the brand's logo, one line in the brand's own words and the address, faded in over the last moving shot, with no sheet, no promise points and no button.
- **End frame over footage.** One ask or offer is by far the largest type, the way to act (address or phone number) is its own element, and at most four elements appear, in more than one brand colour.
- **Mock-ups stay unreadable.** A generated shot never shows the readable face of a document, form, printout or screen: turn the paper away, show a closed folder, or keep it out of focus.
- **Audio & voice.** Use **`eleven-v4`** (`voice.speak` default: `bhs_male`/`male` Eric `cjVigY5qzO86Huf0OWal`, `bhs_female`/`female` Sarah `EXAVITQu4vr4xnSDxMaL`) or **`gemini-3.8-flash-lite-tts`** (fast/low-cost Google TTS co-primary: `bhs_male`/`male` `Charon`, `bhs_female`/`female` `Leda`) for every voiceover and audio-driven avatar (**Presenter Take**) across Croatian, Serbian (ekavian), and Serbian/Montenegrin (ijekavian). Deliver spoken scripts naturally and enthusiastically in one continuous take with a real conclusion and final ask. Never declare voice or sound good until a person has heard it (automated ratings are not evidence). Clean the voice track, duck the music bed cleanly under voice and SFX, and master to `-14 LUFS`.
- **On-camera speech by language.** When a person speaks inside a generated clip (the video model makes the face and the voice together; a separate voice-over or a **Presenter Take** driven by a voice track is not this case), choose the model by the spoken language. Use `openclips-video` / `seedance-2.5` with its own sound for English, Spanish, Korean, Japanese, Portuguese and Malay. Use Google Gemini Omni 1.2 (`openclips-omni-flash` / `gemini-omni-1.2-flash`) for every other language, including Serbian (ekavian), Montenegrin (ijekavian), Bosnian and Croatian. This rule decides the model even where a **Style Pack** or plan names one model for spoken clips.
- **Retired video model ban (`veo-3.1`):** Never use `veo-3.1` anywhere in workflows, plans, tests, or recommendations — it is an outdated model. Use current active video/presenter models (`openclips-video` / `seedance-2.5`, `openclips-omni-flash` / `omni-flash`, `openclips-kling`, `openclips-omnihuman`, or `heygen-avatar-6` at default `1080p`).
- **Strip review across cuts.** Inspect frame strips across every cut and transition—not only isolated single frames—to catch 1–2 frame flashes, jumps, or empty gaps before delivery.
- **Prepare video-grade materials before any clip; stills make a slideshow.** A **Style** built on camera moves (glides, walkthroughs, a host leading the viewer) needs moving footage of the place in one lighting world. Animating the **Account**'s marketing photos one by one does not give that: each clip still reads as a photo. Before any clip, prepare the materials and show them to the person: the **Account**'s own films, or a keyframe board (start frames drawn from **Cast** place sheets in the **Board**'s lighting world, framed for each camera move, with takes for the person to pick). Tell the **Account**'s own story in its own words, colours and logo. Keep **Kit** sound effects (whoosh, chime, riser) and blur, whip or flash cuts out of a premium film. Before delivery, watch the whole film next to its reference: a green `render verify` and clean cut strips do not show that a film is good.

## Verify and Hand Off (Repository Contributors)

- Use `.venv/bin/python` (Python 3.12+), not the system interpreter. Run `make doctor` for a 1-second local environment check.
- **Done (for repo code/pack changes) = `make check` passes** (`tools/validate.py` static gate + full offline pytest suite). Do not run `make check` just to onboard a user or render content.
- Commit one scoped change with a conventional commit message (for example `feat(core): ...` or `docs: ...`); git history is the changelog. Never commit `.env` or `_perf/steps.csv`.
