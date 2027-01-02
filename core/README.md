# OpenClips Platform Core (`core/`)

`core/` is the consolidated v2 platform engine of OpenClips (`openclips-core`), sitting above pure I/O adapters in `adapters/`. One declarative table ([core/tools.yaml](tools.yaml)) generates the CLI, Local stdio MCP, Cloud Streamable HTTP MCP, and Python call entrypoint with identical JSON parity.

- **Architecture:** [docs/architecture.md](../docs/architecture.md)
- **Vocabulary:** [GLOSSARY.md](../GLOSSARY.md)
- **Decisions:** [ADR-0001](../docs/adr/0001-four-level-tenant-hierarchy.md) through [ADR-0016](../docs/adr/0016-finished-films-are-saved-to-the-library.md) (including [ADR-0009](../docs/adr/0009-v2-only-architecture-and-kit-separation.md))

---

## 1. Hierarchy & Data Model

### Four-Level Workspace Layout (Local & Cloud)

Every **Workspace** sits behind `adapters.storage.Storage` (`LocalStorage` or `CloudStorage`) and `adapters.host.Host`:

```text
<workspace>/
├── USER.md                          # Bounded user Memory (<= 1,500 chars; .USER.md.prev undo)
├── people/<person_id>.json          # Recorded real-person Consent (face/voice)
└── accounts/<account_id>/
    ├── account.json                 # name, language, dialect, presenter_mode, voice, brand_id, auto_approve_under, budget_ceiling
    ├── ACCOUNT.md                   # Bounded Account Memory (<= 2,500 chars; .ACCOUNT.md.prev undo)
    ├── memory.sqlite                # SQLite FTS5 episodic index of Verdicts and Runs
    ├── research.sqlite              # Account research database (viral outliers, ads, demand, VOC, trend gates, ideas)
    ├── spent/                       # For `budget_ceiling`: what was paid without a job (p_<hex>.json), and what an approved Estimate has still to start (w_<hex>.json)
    ├── perf.sqlite                  # Post-publish performance KPI snapshots, duration-band baselines, and diagnostics
    ├── cast/<asset_id>/             # Recurring Cast sheets and kept exact files (logos, screens)
    ├── boards/<board_id>/
    │   ├── board.json               # name, derived_from (<pack>@<ver>), references, decisions
    │   ├── style.md + look.json     # Visual Style parts and measured/configured colour tokens
    │   ├── manner.yaml              # Editing Manner (pacing, captions, transitions, sound, hooks)
    │   ├── INSTRUCTIONS.md          # Board Playbook (.instructions-history/ backups)
    │   ├── references/              # Content-addressed Reference images
    │   └── jobs/                    # Money Gate job records (j_<hex>.json)
    └── runs/<run_id>/               # plan.json, run.json, manifest.json, timeline.json, raw/, out/, verify.json, verdict.json, prices.json, jobs/
```

### Catalog (`packs/`) vs Renderer Kit (`kit/`) + 3-Tier Asset Resolution

`core/data.py` reads platform data through `adapters/paths.py`, which resolves `packs/` (**Catalog**), `kit/` (**Renderer Kit**), and `config/models.yaml` in three deterministic tiers:

1. `OPENCLIPS_DATA_DIR` environment variable when set and non-empty.
2. Repository checkout root when `packs/`, `kit/`, and `config/models.yaml` exist beside the checkout.
3. Bundled wheel data (`adapters/_bundled/`) packaged inside `openclips-core` (`pyproject.toml`), allowing external backends to import `openclips-core` outside any git checkout.

---

## 2. The 9-Tool Contract (`core/tools.yaml` v2)

Every call passes through `core/tools.py:call(ws, name, args)`, validates arguments against the tool's strict JSON schema (`additionalProperties: false`), completes within 30 seconds, and returns the six-key envelope:

```json
{"ok": true, "did": "...", "errors": [], "warnings": [], "files": [], "next": {"who": "agent|person|none", ...}}
```

- `next.who == "agent"` — invoke `next.tool` with `next.args` (filling any fields listed in `next.fill`).
- `next.who == "person"` — stop and ask `next.ask` in plain words; never invent approval or a **Verdict**.
- `next.who == "none"` — no action is pending; inspect `next.why`.

| Tool | Entrypoint | Required | Actions / Arguments (exact `core/tools.yaml` v2) |
|---|---|---|---|
| `context` | `core.steps.context:run` | *(none)* | Read-only (`reads: true`, `repeat: true`). Optional: `account`, `board`, `run`, `include_catalog` (bool), `include_memory` (bool). Free, and it never opens the network: its `wallet` block says how the charged workspace is chosen (`OPENCLIPS_WORKSPACE_ID` pins it) and how to check the credits. |
| `account` | `core.steps.account:run` | `action` | `action`: `create \| update \| list \| memory_patch \| memory_undo \| recall \| scout \| ideas \| perf \| wallet` (`wallet`: two free reads of the workspace that the key is used with and what the key can spend there, `wallet.api_spendable`: top-up credits only; `update` with `payload.brand` keeps the brand that a person confirmed, `{said, accent?, ink?, paper?, font?, logo?}`, `core/brand.py`). Optional: `account`, `name`, `language`, `dialect`, `presenter_mode` (`real_person \| virtual_figure \| faceless_narrator \| footage_only`), `voice` (object), `audience`, `brand_id`, `default_board`, `auto_approve_under` (`>= 0`), `budget_ceiling` (`>= 0`), `scope` (`user \| account`), `mode` (`replace \| append \| patch`), `content`, `old_text`, `reason`, `query`, `output_format`, `status`, `kind`, `limit` (`1..50`), `sub_action` (`scout`: `ingest \| ingest_url \| query \| rescore \| estimate \| fetch \| trend_gate \| teardown \| brand_crawl`; `ideas`: `create \| list \| rate \| campaign_plan`; `perf`: `record \| import_csv \| fetch \| diagnose \| leaderboard`), `payload` (object), `approve` (`{estimate, said, ceiling_usd?}`). Free by default (paid `scout` crawlers route through `core/research.py`'s **Account**-scoped Money Gate). |
| `style` | `core.steps.style:run` | `action` | `action`: `catalog \| fork \| new \| learn \| patch \| decide \| show \| upstream \| draft_pack \| sync`. Optional: `account`, `board`, `pack`, `name`, `words`, `references` (array), `timing` (`show` only, `{first?, fps?}`), `style_parts` (object), `manner_patch` (object), `look_patch` (object), `playbook_mode` (`patch \| append_section \| replace_section \| undo`), `section`, `old_text`, `new_text`, `approve_style` (bool), `reason`, `item`, `decision` (`approve \| redo`), `seen`, `said`, `estimate`, `approve` (`{estimate, said, ceiling_usd?}`), `draft` (object), `source`, `dest`. |
| `cast` | `core.steps.cast:run` | `action` | `action`: `add_ref \| draw \| keep \| consent` (`repeat: true`). `keep` with `payload.voice` (`{run, item, take?}` or `{file, start_s?, end_s?, voice_id?}`) keeps the member's **Voice Sample** (`core/voices.py`). `{describe, line, language?, takes?}` answers with the plan that makes a voice up, and `{clone: true}` with a free Estimate for a voice that reads new words, made after `approve`. Optional: `account`, `board`, `files` (array), `file`, `rights` (`mine \| licensed \| study`), `note`, `shows`, `asset`, `kind`, `name`, `what`, `signature`, `real` (bool), `person`, `statement`, `self` (bool), `adult` (bool), `covers` (`face \| voice`), `model`, `approve` (`{estimate, said, ceiling_usd?}`). |
| `plan` | `core.steps.plan:run` | `action` | `action`: `guide \| route \| check \| variants`. Optional: `account`, `board`, `run`, `dry_run` (bool), `topic` (`start \| board \| format \| direct \| hooks \| static \| social-copy`), `format`, `part` (`>= 1`), `plan` (object). `guide` (`topic: format`) injects **Account** **Memory**, **Board** **Playbook**, **Manner**, recent **Verdict**s, `BLUEPRINT` pacing/hook targets, approved `IDEAS`, `CHANNELS` limits, and post-publish `PERF` attribution. Use `route` to compare options without creating a **Run**. Use `check` for validation and a free **Estimate** (`dry_run: true` leaves the **Run** untouched). Use `variants` to adapt a source **Run**; a **Run** that is a **Starter Film** takes `swap`, a value for each `id` of the film's swap list. |
| `generate` | `core.steps.generate:run` | `run` | `repeat: true`. Optional: `account`, `approve` (`{estimate, said, ceiling_usd?}`), `pick` (`{item, row, said}`). Executes paid generation requests through the Money Gate (respecting `auto_approve_under` / `budget_ceiling`) or records a take choice. |
| `render` | `core.steps.render:run` | `run` | `repeat: true`. Optional: `account`, `action` (`build \| verify \| both \| snapshot \| save \| export`; `save` sends the finished film to the Library, ADR-0016, and `export` lays it into a folder with its page, `core/take_along.py`), `engine` (`auto \| effectcraft \| hyperframes`), `critic` (bool), `critic_modes` (array of `visual \| speech \| sound`), `inspect` (object: `at_s`, `at_moments`, `range_s`, `frames`, `zoom`, `zoom_scale`, `against_ref`, `quality`, `motion_blur` with `range_s`, `review`). Builds static/video outputs (or fast partial previews), captures inspection snapshots, and runs measured verification (plus optional Critic benchmarking). Free. |
| `job` | `core.steps.job:run` | `action`, `job` | `repeat: true`. `action`: `wait \| settle`. Optional: `account`, `wait_s` (`0..25`), `accepted` (bool), `usd` (`>= 0`), `task`, `said`. Waits up to 25 s for async work or settles an `uncertain` job. Free. |
| `verdict` | `core.steps.verdict:run` | `run`, `output`, `status`, `said`, `seen` | `status`: `accepted \| rejected`. Optional: `account`, `judge`, `edited_text`, `auto_reflect` (bool), `ratings` (array of `{part, rating: good \| bad, said?}`). Binds judgment to output (or combined `post-bundle`) SHA-256, indexes into `memory.sqlite`, extracts explicit edit-diff signals, and emits an OpenClips **Reflection** nudge (max 1 pending proposal per **Board**). Free. |

---

## 3. Four Runtime Interfaces

All four entrypoints route through `core.tools.call` and return identical JSON:

1. **CLI (`core/cli.py`):**
   ```bash
   .venv/bin/python -m core.cli --workspace <path> context --include-catalog
   openclips context --json '{"include_catalog": true}'   # installed console script (`openclips = "core.cli:main"`)
   ```
   The Workspace is `--workspace <path>`, else `OPENCLIPS_WORKSPACE`, else the default data folder that the MCP server uses (`~/.local/share/openclips/workspace`, or under `XDG_DATA_HOME`). Arguments come as `--argument value` flags or as one `--json '<object>'` (inline, `@file.json`, or `-` for standard input); `--json` beside other flags is refused. Exits `0` when `ok` is true and `1` otherwise, and also `1` when `render` answers `status: fail`: `ok` says that the checks ran, and `status` what they found.
2. **Local stdio MCP (`core/mcp.py`):**
   ```bash
   .venv/bin/python -m core.mcp --workspace <path>
   ```
   Serves the 9 tools with `readOnlyHint` and `idempotentHint` annotations and server instructions from `packs/guides/start.md`.
3. **Cloud Streamable HTTP MCP (`core/mcp.py` + `adapters/http_server.py`):**
   ```bash
   .venv/bin/python -m core.mcp --http --workspaces-root <path> --host 127.0.0.1 --port 8765 --token <secret>
   ```
   Or mount inside FastAPI/Starlette via `core.mcp.http_app(resolve_workspace, bearer_token=...)`. Exposes `POST /mcp` (stateless JSON-RPC 2.0, protocol `2025-03-26`), `GET /health`, and `GET /ready`, with Bearer/`X-Auth-Token` authentication, `X-Workspace-Id` **Workspace** routing, `X-Request-Id` correlation, request body cap (`max_body_bytes`, HTTP 413), per-**Workspace** concurrency cap (`max_concurrent_per_tenant`, HTTP 429), and a 29 s call deadline.
4. **Standalone Python Package (`openclips-core`):**
   ```python
   from adapters import host
   from core import tools
   from core.workspace import Workspace

   ws = Workspace("/path/to/workspace", host.Local("/path/to/workspace"))
   out = tools.call(ws, "context", {"include_memory": True})
   ```
   Supports Python 3.12 and 3.13 (`pyproject.toml`), never claims the package name `app`, and bundles `packs/`, `kit/`, and `config/models.yaml`.

---

## 4. Money Gate, Memory, and Dual-Engine Rendering

### Money Gate (`core/jobs.py`)

Every paid request flows through `core/jobs.py`:

1. **Free Estimate (`quote`):** Reads the live price of each exact request where the provider can say it (`live_quotes` of `openclips_api`, over the free `preview_cost` route), and lists every file leaving the **Workspace** (`leaves`). Each distinct request is asked about once, six at a time, for at most 15 seconds a call with the look for the workspace included. The words of the request are sent, and no file. When the service does not answer, a live price of the very same question stands for 10 minutes after it was read (`FRESH_S`), and requests without one are asked about first, so a slow service cannot keep a large plan from being paid. A clear no counts at once. A **Board** is not locked while its prices are read (`priced`). `plan` (`action: check`, `variants`), `generate`, `cast` (`action: draw`) and `style` (`action: learn`) ask. Every other call reads the last live prices from `<scope>/prices.json` and opens no network. A row says `basis: live`, or `snapshot` with the reason: `no_key`, `unreachable`, `files` (the price hangs on a file that leaves only after a yes) or `not_asked`. A snapshot is the `price_read` rate of `config/models.yaml`. `estimate.note` says all of this in words, and which balance pays. Spends nothing.
2. **Approval (`pay`):** Requires `approve: {estimate, said}` matching the **Estimate** digest, unless the **Account** explicitly configured `auto_approve_under > 0` covering the **Estimate**. `said` passes only when the whole message is understood as a yes. Words with more in them need their meaning in brackets behind them, and a refusal, a condition, a wish for the free way or for a look first stays a refusal also with one (`core/yes.py`). A sum that the words name is the most that all payments under them cost together. `budget_ceiling` caps everything that the **Account** paid and holds together with the new **Estimate** (`check_budget`), under one lease, also for a yes. What no job pays (a Critic, a paid read of a video, a scout fetch, the training of an avatar) is written down in `<account>/spent/` before it leaves, at its price in the **Estimate** (`hold_beside`), and nobody settles it while that call runs. It stays counted until something says that it was not billed: the provider's sum, a clear no, or a person's word (`job`, `action: settle` with its `p_` id). When only a part is open, settling it keeps the known part. An **Estimate** that was approved as a whole keeps its rest free in the budget until the work is started, stopped or gone, until the **Plan** is changed beyond the yes (`runs.rest_approved`), or until a person gives it up (`job`, `action: settle` with its `w_` id). An **Agent Tool** belongs to no **Account**, so no ceiling counts it. The digest covers every price, and a live price and a snapshot are two prices. So a price that moved, or that can no longer be read live, needs a new yes. Neither `auto_approve_under` nor an earlier `ceiling_usd` pays a snapshot that stands in for an unreadable live price.
3. **State persistence & idempotency:** Writes `<scope>/jobs/j_<hex>.json` before dispatch (`reserved` -> `sent` -> `accepted` -> `done | refused | failed | uncertain`), with the approved price (`quote`). Just before the paid request the adapter reads the price of the finished body, with its uploaded files, and another price than the approved one ends the job as `refused` at `$0` with `price_now`. A price worked out from `files` also covers a lower one. Idempotent keys prevent double-charging on retries.
4. **Uncertain recovery:** A request whose network response was lost enters `uncertain` and never retries automatically; a person resolves it via `job` (`action: settle`) with `accepted`, `usd`, `task`, and `said`.

Provider adapters in `adapters/providers/<provider>.py` implement four functions: `prepare`, `cost`, `submit`, and `collect`. One that can say what a request costs adds `live_quotes`, `unquoted` and `price_key` (`adapters/providers/__init__.py`). Default generation routes through `openclips_api`; `google`, `byteplus`, `heygen` and `elevenlabs` remain available as explicit BYOK overrides.

No workflow needs a second key. The two reading tasks of the registry (`style.learn`, `static.verify`) are `host_native: true`: the calling agent reads **Reference**s itself and passes `style_parts`, and checks a finished static itself from the `host_review` checklist of `render` (`action: verify`, `critic: true`). Their `default` model is only the optional paid reading of a headless run, used when its own provider key is configured.

A refused payment (HTTP 402) says which credits the key can spend: an API key spends top-up credits only, while plan and bonus credits are spent in the app and through the hosted OAuth connector at `https://mcp.openclips.ai`.

### OpenClips Tiered Memory & Reflection (`core/memory.py`)

- **Tier 1 (Declarative Memory):** `USER.md` (`<= 1,500` chars) and `ACCOUNT.md` (`<= 2,500` chars) are loaded as frozen snapshots, reject overflow to force consolidation over append-only growth, keep 1-step undo backups (`.USER.md.prev`, `.ACCOUNT.md.prev`), and reject secret patterns or prompt-injection overrides.
- **Tier 2 (Procedural Playbook):** `boards/<board>/INSTRUCTIONS.md` is loaded on-demand by `plan` (`action: guide`) and patched incrementally (`style` `action: patch`) with timestamped backups in `.instructions-history/`.
- **Tier 3 (Episodic Recall):** `memory.sqlite` indexes **Verdict**s and **Run** summaries in SQLite FTS5 for `account` (`action: recall`).
- **Dual Reflection:** Recording a **Verdict** emits a structured `reflection` nudge in `next` so interactive MCP clients consolidate **Memory** and propose **Board** patches at zero extra LLM cost, with optional headless fallback.

### Dual-Engine Rendering & Verification (`core/render_ops.py`, `adapters/`)

- **Static outputs:** `adapters/renderer.py` renders `kit/static/page.html` + `kit/static/layouts/*.html` via HyperFrames (`hyperframes@0.9.75`) using bundled desktop fonts from `kit/fonts/` and exact **Cast** files.
- **Video outputs:** `adapters/video_engine.py` routes `engine: auto` **HyperFrames-first** for vertical (`9:16`), square (`1:1`), and landscape (`16:9` `avatar-right`) timelines, HTML/UI beats (`screen`, `cards`), and Linux cloud workers (`deploy/cloud-render-worker/`), keeping **EffectCraft** (`effectcraft-cli` 0.25.1) strictly as an optional/deprecated fallback via explicit `engine: effectcraft` (or local fallback when HyperFrames is unavailable). A film's record keeps `drawing`, the digest of everything its picture is drawn from: when the same comes again, only the sound under it is made anew (`video_engine._drawing_digest`).
- **Hosted render client:** `adapters/cloud_renderer.py` speaks the OpenClips render service under `/api/workspaces/{ws}/media/renders/`: a free page lint (`check_remote`, `POST check/`), a free price preview (`preview_remote_cost`, `POST preview_cost/`), the render itself (`render_remote`, one `POST` then `GET {render_id}/?waitS=`) and `resume_remote`, which fetches a started render without paying again. A hosted render is priced per render unit, so `render_remote` runs only with the `expected_credits` that a person approved from the preview, after `composition_leaves` named every file that leaves the machine. No step routes to it yet (`engine: auto` renders locally), and local rendering stays free.
- **Verification:** `render` (`action: verify` or `both`) measures dimensions, safe zones, `min_cap`, loudness (`-14 LUFS`), YuNet presenter eye-band framing, frozen/black spans, and generates frame strips across cuts (`core/measure.py`, `core/video_verify.py`).

### Who speaks, and when (`core/talk.py`, `core/timeline.py`)

Every **Spoken Part** of a Plan has its own script and its own transcript: a `voice` item (`text`), a `video` item that speaks (`says`), a **Presenter Take** with the voice that drives it, or a recording that a `speech` item reads (`source`, `says`). `talk.parts` lists them, and each keeps the seconds of its own file.

- **Marks** (`@{name}...@{/name}`, `@{name!}`) of all parts share one space of names. `plan check` names both places of a name that is used twice.
- **Places.** `timeline._voices` asks what the film sounds of (a voice track, the presenter's joined parts, trimmed recordings, or the clips on the visuals track) and where each part plays: later, from another second (`in_s`), at another `speed`, in pieces or twice. Words and marks move there. A mark is where its word is heard first.
- **A picture on a word** (`during_selection`, `at_moment`) lies over the talk and pushes no clip back. A clip may start on a word of another clip.
- **Captions** follow whoever speaks. Their role is the `<ROLE>` of the script, else the one Cast member in `speakers`, `speaker` or `asset`. When two speak at once, the captions stay with the one who began.
- **Sound.** Clips that a `speech` item reads are heard when the film has no voice track and the Plan says nothing about `native_audio`. Beside a voice-over they need `edit.audio.native_audio: {"enabled": true}`.
- **`tight_cut`** cuts each speaking clip for itself (`recording.cut_clips`), its picture and its sound by one list, and every other track moves along.
- A film with one voice from its first second is read by `_resolve_speech_and_anchors`, as before. The new reader never touches it, so its digest stays.

---

## 5. Static Validation Gate (`tools/validate.py`)

`make check` runs `tools/validate.py` before pytest and enforces every rule below:

1. **No step-to-step imports:** A module under `core/steps/` never imports another step; steps coordinate only through **Workspace** files.
2. **Strict downward layers:** `core.cli`/`core.mcp` (level 3) -> `core.tools` (level 2) -> `core.steps.*` (level 1) -> Level 0 `core/*` -> `adapters/*`. `adapters/` imports nothing from `core/`. `core/` never imports `lib`, `runners`, `tools`, `skills`, or `tests`.
3. **Socket & subprocess isolation:** Only `adapters/` may import socket/network modules (`NET`) or spawn child processes (`CHILD`, `os.system`/`popen`/`exec`/`spawn`/`fork`). Only `core/mcp.py` imports `mcp`/`anyio` for stdio.
4. **Zero hardcoded data names in `core/`:** No string, identifier, or YAML/JSON data file inside `core/` may name any provider, model, **Style Pack**, **Format**, sheet, size, **Layout**, or font from `config/models.yaml`, `packs/`, or `kit/` (docstrings are excluded).
5. **Standalone package contract (`check_package`):** `pyproject.toml` supports Python 3.12 and 3.13 and is never named `app`.
6. **Single Money Gate (`PAY_GATE`):** Only `core/jobs.py` may reference `submit` (as attribute, import, or string constant).
7. **Readable imports (`READABLE`):** Dynamic module loading (`importlib.import_module` / `__import__`) with non-literal names is allowed only in `core/tools.py` and `core/data.py`. `sys.modules`, `runpy`, `pkgutil`, and similar side roads are forbidden in `core/` and `adapters/`.
8. **Complete Catalog & Kit data:** `check_registry`, `check_shipped_styles`, `check_style_words`, `check_films` (each **Starter Film** is ours, whole, and keeps nothing of its example once it is changed), `check_guides` (every guide frontmatter + static `core/guide.py:TOPICS` registration), `check_hook_rules` (`packs/guides/hook_rules.yaml`), `check_script_profiles` (`packs/scripts/*.yaml`), `check_research_and_perf_rules` (`packs/research/rules.yaml` and `packs/perf/rules.yaml`), `check_eval_suites` (`packs/evals/*.json`), `check_static_catalog`, `check_sheets`, `check_formats` (all formats must declare `kind: static | video`), `check_sizes`, `check_fonts` (SHA-256 + glyph coverage + OFL/Apache licence), `check_layouts` (no fixed pixels, colours, machine fonts, or external URLs), `check_secrets`, and `check_plan` (no personal computer paths in canonical docs).

### What the gate cannot see

`tools/validate.py` reads the AST and text statically without executing code. These forms pass the static gate today (`tests/test_core_gate.py:test_the_forms_that_the_gate_cannot_see_pass_it_and_the_readme_says_so` plants each one in a copy of `core/` and asserts the gate stays honest—remove an item here when the gate learns to catch it):

- **Constructed names:** A data name assembled from concatenated strings (`'pla' + 'in'`), bytes, or f-strings is not a literal whole word, so rule 4 does not catch it. The same holds for `getattr(adapter, 'sub' + 'mit')` (rule 6) and built module names inside `core/tools.py` or `core/data.py` (rule 7).
- **Comments:** Rule 4 scans code strings and identifiers, not `#` comments.
- **Unlisted networking libraries:** Rules 3 check known module names (`NET` / `CHILD`); a new client library or C extension not in `NET` passes statically, so audit `requirements.txt` additions carefully.
- **Aliased values & star imports:** The gate tracks names directly bound by imports, not modules re-assigned to another variable, passed in containers, or imported via `from os import *`. Because it is scope-agnostic, a local variable shadowing an import is treated as the import.
- **Dynamic code execution:** `exec`, `eval`, `pickle`, `globals()`, `vars()`, and `__dict__`.
- **Adapter internals:** Adapters are allowed to open sockets and spawn processes; the gate checks only that adapters import nothing from `core/` and keep imports readable.
- **A face written with an escape:** `check_layouts` scans layout text without a full CSS tokenizer, so a property written with an escape such as `font-famil\79` is not matched as `font-family`.
- **A name in another case or alphabet:** `check_films` and the search after a **Starter Film**'s example (`core/swaps.py`) find a name with up to three more letters in a language that declines names (`Tern`, `Ternom`), and not one whose stem changes (Serbian `Marko`, `Marka`), one in another alphabet, or a price in words. List such a form in the film's `example`.
- **Non-home machine paths:** `check_plan` detects `/Users/`, `/home/`, `/Volumes/`, and `C:\Users\`, not arbitrary temporary directories.

Runtime defense backs up the static gate: `tests/conftest.py` blocks real network sockets, adapter HTTP calls, subprocess workers, and live renderers across the entire pytest suite.

---

## 6. Extending `core/`

- **Add a tool or action:** Update `core/tools.yaml` and the step module under `core/steps/`, then add parity cases in `tests/test_core_interfaces.py`.
- **Add a paid action:** Build requests with `core/prompt.py`, produce an **Estimate** via `core/jobs.py:quote`, dispatch via `core/jobs.py:pay`, and never call a provider adapter directly.
- **Add a Catalog or Kit item:** Add a file under `packs/` ([packs/README.md](../packs/README.md)) or `kit/` ([kit/README.md](../kit/README.md))—zero Python changes required.
- **Add a model or provider:** Add a record in `config/models.yaml` (and one adapter in `adapters/providers/` if introducing a new provider), then run `make check`.
