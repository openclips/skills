# ADR-0013: Account Research, Video Hook Craft, Multi-Style Scripting, Post-Publish Performance Loop, and Declarative Pack Evals

**Status:** Accepted  
**Date:** 2026-12-07  

## Context

OpenClips Director v2 (`openclips-core`) excels at four-level multi-Account production (`Workspace -> Account -> Board -> Run`, [ADR-0001](0001-four-level-tenant-hierarchy.md)), multimodal craft forensics (`tools/critic.py`, `tools/audio_analyze.py`, `tools/scene_analyze.py`), AI-native static creative direction ([ADR-0012](0012-static-creative-engine-v2.md)), OpenClips **Memory** and **Reflection** ([ADR-0003](0003-tiered-memory-learning-loop.md)), and strict Money Gate spend governance ([ADR-0006](0006-lean-nine-tool-mcp-and-money-gate.md)).

However, six structural gaps remained between upstream content strategy and post-publish creative learning:

1. **No Account-scoped research and idea pipeline:** Agents lacked a first-class way inside a **Workspace** to capture viral outliers, competitor ad patterns, Voice-of-Customer (VOC) evidence, demand signals, and trend fit/safety/timing gates, or to maintain a taste-filtered idea bank per **Account**.
2. **No deterministic video hook & script craft linting in `core/plans.py`:** Cold-feed scroll-stop rules in `packs/guides/hooks.md` were prose-only; `plan` (`action: check`) did not deterministically lint EN/BHS banned openers, AI-slop phrasing, BHS `ijekavian` dialect leaks, `Manner` hook word limits, 3-channel Frame-0 text hygiene, 4-word consecutive copy overlap against a **Reference** transcript, 6-axis hook rubric floors, or unsourced numeric claims.
3. **Single-style script benchmarking:** `tools/script_bench.py` was hardcoded to one English `faceless-story` prompt rather than supporting declarative multi-style, multi-language script profiles across **Style Pack**s.
4. **Unwired `Run` indexing and Critic `reference_mp4` parity:** `core/memory.py:index_run()` existed without live production calls during `render`, and `render` (`action: verify`, `critic: true`) needed direct parity with `reference_mp4` benchmarking.
5. **No post-publish performance feedback loop:** Human **Verdict**s captured pre-publish craft judgment, but actual published retention, 3-second hook hold, engagement, and conversion KPIs never fed back into **Memory**, **Reflection**, **Board** **Playbook**s, or `plan` (`action: guide`).
6. **No executable regression suite for `packs/` rules and guides:** Static YAML/schema checks lived in `tools/validate.py`, but hook lints, copy-overlap checks, trend gates, script profiles, guide invariants, and funnel diagnostics had no declarative offline eval suites.

## Decision

We adopt a unified P0 + P1 + P2 closed-loop architecture across **Catalog** data (`packs/`), pure domain logic (`core/`), pure I/O adapters (`adapters/`), and offline verification (`tools/`):

1. **Preserve the Lean 9-Tool v2 Contract ([ADR-0006](0006-lean-nine-tool-mcp-and-money-gate.md)):**
   - Keep `core/tools.yaml` strictly at 9 tools (`context`, `account`, `style`, `cast`, `plan`, `generate`, `render`, `job`, `verdict`) and `< 10 KB` total schema budget, preserving byte-for-byte parity across CLI, Local stdio MCP, Cloud Streamable HTTP MCP, and the `openclips-core` Python package.
   - Host Account-scoped `scout` (viral/trend/VOC/competitor-ad research & trend gating), `ideas` (idea bank scoring, approval, and brief promotion), and `perf` (post-publish KPI ingestion, duration-banded diagnosis, hook leaderboard, and 1-variable re-cut proposals) cleanly as actions on `account`.
   - Expose `hooks` and `static` topics directly on `plan` (`action: guide`) alongside `start`, `board`, `format`, and `direct`.

2. **Enforce Zero-Extra-Key Agent-Native Default ([ADR-0008](0008-agent-native-mcp-learning-and-zero-extra-keys.md)):**
   - Calling agents can ingest research payloads (from web research or manual entries), run `$0` `rescore` re-scoring of stored ads and items (`account` `action: scout`, `sub_action: rescore`), run trend gates, curate ideas, and import post-publish CSV performance reports at **`$0`** with zero additional API keys.
   - Any optional paid research crawler or API source (`adapters/research/sources.py`) passes through `core/research.py`'s **Account**-scoped Money Gate (`estimate_scout_fetch` + single-use `scout_estimates` digest consumption in `check_scout_approval`, respecting the **Account**'s configured `auto_approve_under` and `budget_ceiling` guardrails — matching `core/jobs.py` semantics): free **Estimate** first, explicit `approve` naming that **Estimate** digest, and zero unapproved spend.

3. **Keep `core/` 100% Data-Agnostic and Socket/Subprocess-Free ([ADR-0009](0009-v2-only-architecture-and-kit-separation.md)):**
   - All platform identifiers, scoring weights, EN+BHS hook rules, script profiles, canonical KPI definitions, duration bands, diagnostic rules, and executable eval cases live declaratively in the **Catalog** under `packs/`:
     - `packs/guides/hook_rules.yaml` — hook mechanisms, 6-axis hook rubric floors, EN+BHS banned openers and AI-slop phrases, Frame-0 limits, copy-test thresholds, unsourced numeric-claim pattern, and shot continuity rules (while `packs/static/copy_rules.yaml` owns the BHS `ijekavian` leak pairs reused by `core/hooks.py`).
     - `packs/scripts/*.yaml` — multi-style, multi-language declarative script profiles (`faceless-story`, `creator-talking-reel`, `ugc-handheld-phone`, `data-news-breakdown`, `saas-product-demo`, `youtube-editorial`) consumed by `tools/script_bench.py`.
     - `packs/research/rules.yaml` — platform taxonomy, viral outlier/ad longevity scoring, VOC extraction cues, demand scoring, and sequential `FIT -> SAFETY -> TIMING` trend-gate policy.
     - `packs/perf/rules.yaml` — 40 canonical KPIs, duration-banded median cohorts, 10 funnel-ordered diagnostic rules, 1-variable re-cut policy, and OpenClips **Reflection** attribution policy (while `adapters/perf/csv_import.py` owns platform CSV column header normalization).
     - `packs/evals/*.json` — executable declarative offline evaluation suites (`hooks_evals.json`, `guides_evals.json`, `scripts_evals.json`).
   - Pure domain modules (`core/hooks.py`, `core/research.py`, `core/perf.py`) read declarative data via `core/data.py` and never hardcode provider, model, **Style Pack**, **Format**, or platform names, nor open sockets or spawn child processes.
   - All network, crawler, and CSV/API I/O lives strictly in `adapters/research/` and `adapters/perf/` (with zero imports from `core/`).

4. **Close the Full Creative-to-Performance Loop:**
   - **Research & Ideas (`account` `scout` / `ideas`):** Filter candidate opportunities with a *taste > virality* sequential gate (`FIT -> SAFETY -> TIMING`) before promoting approved ideas into an Account's idea bank.
   - **Context-Enriched Planning (`plan` `guide`):** Enrich planning guides automatically with `reference_blueprint.json` pacing/hook skeletons, approved Account ideas, active **Memory**, **Board** **Playbook** and **Manner**, and the **Account**'s post-publish hook leaderboard.
   - **Pre-Spend Craft Linting (`plan` `check`):** Run deterministic video hook, 3-channel Frame-0, 4-word copy-overlap, continuity, unsourced-fact, and EN/BHS dialect checks in `core/plans.py` before any paid **Estimate** is approved.
   - **Production & Verification (`render`):** Support `reference_mp4` Pre-Verdict Critic parity during `render` (`action: verify`, `critic: true`) and index completed **Run** metadata live into FTS5 **Memory** via `core/memory.py:index_run()`.
   - **Human Verdict & Multilingual Reflection (`verdict`):** Record human **Verdict**s bound to output SHA-256 checksums and run EN+BHS OpenClips **Reflection** to consolidate bounded `USER.md` / `ACCOUNT.md` **Memory** and propose targeted **Style**, **Manner**, or **Playbook** patches. Human **Verdict** remains primary: measured metrics complement—never override—human creative judgment.
   - **Post-Publish Performance Attribution (`account` `perf`):** Ingest 40 canonical KPIs from CSV (with platform CSV column header normalization in `adapters/perf/csv_import.py`) or API snapshots, compute duration-banded medians, evaluate 10 funnel-ordered deterministic diagnostic rules, attribute hook patterns back into OpenClips **Reflection** and `plan` (`action: guide`), and generate focused **1-variable re-cut proposals** (such as replacing only the 0–3 s hook when body retention is already strong).

5. **Executable Offline Pack Evals & Extended Static Gate:**
   - Ship declarative evaluation suites in `packs/evals/*.json` executed at `$0` offline by `tools/eval_packs.py` (with optional opt-in `--llm-judge` reserved for manual deep audits; default execution is 100% deterministic and network-free).
   - Extend `tools/validate.py` to validate every new declarative **Catalog** YAML/JSON file (`packs/guides/hook_rules.yaml`, `packs/scripts/*.yaml`, `packs/research/rules.yaml`, `packs/perf/rules.yaml`, `packs/evals/*.json`) and guide cross-references on every `make check`.

## Considered Options

- **Add top-level `research`, `ideas`, and `perf` MCP tools (expanding to 12+ tools):** Violates [ADR-0006](0006-lean-nine-tool-mcp-and-money-gate.md), increases agent tool-selection ambiguity, and expands the MCP schema budget beyond `< 10 KB`.
- **Keep hook, research, and performance rules as prose guides or Python constants inside `core/`:** Prose rules drift silently without enforcement, while Python constants in `core/` violate the data-agnostic architecture enforced by `tools/validate.py`.
- **Require external paid crawler or LLM judge API keys by default:** Breaks [ADR-0008](0008-agent-native-mcp-learning-and-zero-extra-keys.md) zero-extra-key local setup and prevents deterministic offline CI testing.
- **9-tool action extension + declarative Catalog files (`packs/`) + `$0` agent-native default + executable offline evals (Selected):** Preserves the lean MCP surface, maintains strict `core/` vs `adapters/` vs `packs/` boundaries, enforces Money Gate discipline on paid sources, and closes the full research-to-performance loop with deterministic regression tests.

## Consequences

- `core/tools.yaml` remains a 9-tool contract (`< 10 KB`) across CLI, stdio MCP, Cloud HTTP MCP, and Python with full backward compatibility for existing **Workspace**s, **Account**s, **Board**s, and **Run**s.
- Adding a new hook rule, BHS dialect pair, script profile, research source weight, KPI field, funnel rule, or eval case requires only declarative data edits under `packs/`—zero changes to `core/`.
- Every **Account** gains a closed learning loop connecting upstream research (`scout`/`ideas`), pre-spend hook/script craft linting (`plan check`), live `Run` FTS5 indexing (`render`), human **Verdict** **Reflection** (`verdict`), and post-publish KPI diagnosis (`perf`).
- `tools/eval_packs.py` and `tools/validate.py` mechanically guard creative craft rules, guide invariants, and declarative **Catalog** integrity offline at `$0`.

## Verification

- **Static architecture & Catalog gate:** `.venv/bin/python tools/validate.py` verifies `core/` layer isolation, zero hardcoded platform/model/style names, zero personal computer paths, and declarative **Catalog** schema integrity.
- **Deterministic offline pack evals:** `.venv/bin/python tools/eval_packs.py` executes every case in `packs/evals/*.json` against `core.hooks`, `core.research`, `core.perf`, `tools.script_bench`, and `core.data.guide` at `$0` offline (exit `0` on 100% pass, `1` on any mismatch).
- **Offline pytest suite:** `make check` (`tools/validate.py` + full pytest suite under `tests/conftest.py` network/socket lock) validates unit, integration, Money Gate, and CLI/MCP parity with zero live API spend.
