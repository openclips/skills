"""Tests for Wave 2B static validation gate extensions (`tools/validate.py`) and packaging
updates (`pyproject.toml`) covering declarative guides, hook rules, script profiles, research &
performance rules, and offline eval suites (ADR-0013).
"""
from __future__ import annotations

import copy
import json
import shutil
import tomllib
from pathlib import Path

import pytest
import yaml

from validate import (
    check_eval_suites,
    check_guides,
    check_hook_rules,
    check_package,
    check_plan,
    check_research_and_perf_rules,
    check_script_profiles,
)

ROOT = Path(__file__).resolve().parent.parent


# --- 1. Real repository passes all 5 new checks + packaging --------------------------------------


def test_all_wave2b_static_gate_checks_pass_on_real_repo():
    assert check_guides(ROOT) == []
    assert check_hook_rules(ROOT) == []
    assert check_script_profiles(ROOT) == []
    assert check_research_and_perf_rules(ROOT) == []
    assert check_eval_suites(ROOT) == []
    assert check_package(ROOT) == []
    assert check_plan(ROOT) == []


def test_pyproject_includes_research_and_perf_adapter_packages():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    packages = cfg["tool"]["setuptools"]["packages"]
    assert "adapters.research" in packages
    assert "adapters.perf" in packages
    assert check_package(ROOT) == []


# --- 2. check_guides fault injection -------------------------------------------------------------


def _guide_md(name: str, *, title: str = "Guide title", evidence: str = "ADR-0013", body: str = "Body text.") -> str:
    lines = ["---"]
    if name is not None:
        lines.append(f"guide: {name}")
    if title is not None:
        lines.append(f"title: {title}")
    if evidence is not None:
        lines.append(f"evidence: {evidence}")
    lines.append("---")
    if body is not None:
        lines.append(body)
    return "\n".join(lines) + "\n"


def test_check_guides_catches_orphan_guide_not_in_topics(tmp_path):
    (tmp_path / "core").mkdir(parents=True)
    (tmp_path / "core" / "guide.py").write_text('TOPICS = ("start", "board", "format")\n', encoding="utf-8")
    guides_dir = tmp_path / "packs" / "guides"
    guides_dir.mkdir(parents=True)
    (guides_dir / "start.md").write_text(_guide_md("start"), encoding="utf-8")
    (guides_dir / "style.md").write_text(_guide_md("style"), encoding="utf-8")
    assert check_guides(tmp_path) == []

    # Plant an unreachable guide not listed in `core/guide.py:TOPICS`
    (guides_dir / "orphan.md").write_text(_guide_md("orphan"), encoding="utf-8")
    failures = check_guides(tmp_path)
    assert len(failures) == 1
    assert "packs/guides/orphan.md" in failures[0]
    assert "TOPICS" in failures[0]


def test_check_guides_gracefully_skips_topics_when_guide_py_absent(tmp_path):
    guides_dir = tmp_path / "packs" / "guides"
    guides_dir.mkdir(parents=True)
    (guides_dir / "standalone.md").write_text(_guide_md("standalone"), encoding="utf-8")
    assert check_guides(tmp_path) == []


@pytest.mark.parametrize(
    "content, expected",
    [
        ("plain text with no frontmatter\n", "no head"),
        (_guide_md("wrong"), "guide 'wrong' != file name"),
        (_guide_md("demo", title=None), "no `title`"),
        (_guide_md("demo", evidence=None), "no `evidence`"),
        (_guide_md("demo", body=""), "no `body`"),
    ],
)
def test_check_guides_catches_frontmatter_and_body_faults(tmp_path, content, expected):
    guides_dir = tmp_path / "packs" / "guides"
    guides_dir.mkdir(parents=True)
    (guides_dir / "demo.md").write_text(content, encoding="utf-8")
    failures = check_guides(tmp_path)
    assert any("packs/guides/demo.md" in f and expected in f for f in failures), failures


# --- 3. check_hook_rules fault injection ---------------------------------------------------------


def _load_real_hook_rules() -> dict:
    return yaml.safe_load((ROOT / "packs" / "guides" / "hook_rules.yaml").read_text(encoding="utf-8"))


def _write_hook_rules(root: Path, doc: dict) -> Path:
    dest = root / "packs" / "guides" / "hook_rules.yaml"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return dest


def test_check_hook_rules_passes_clean_copy_and_catches_invalid_regex(tmp_path):
    doc = _load_real_hook_rules()
    _write_hook_rules(tmp_path, doc)
    assert check_hook_rules(tmp_path) == []

    bad = copy.deepcopy(doc)
    bad["unsourced_stat_pattern"] = "[unclosed-regex("
    _write_hook_rules(tmp_path, bad)
    failures = check_hook_rules(tmp_path)
    assert any("unsourced_stat_pattern" in f and "valid regex" in f for f in failures), failures


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda d: d.__setitem__("hard_gates", ["truth", "nonexistent_axis"]), "subset of `rubric_axes`"),
        (lambda d: d.__setitem__("awareness_stages", d["awareness_stages"][:3]), "at least 5"),
        (lambda d: d.__setitem__("hook_mechanisms", d["hook_mechanisms"][:5]), "at least 10"),
        (lambda d: d.__setitem__("share_triggers", d["share_triggers"][:3]), "at least 6"),
        (lambda d: d["copy_test"].__setitem__("min_overlap_words", 1), "min_overlap_words"),
        (lambda d: d["frame0"].__setitem__("max_on_screen_words", 0), "max_on_screen_words"),
        (lambda d: d["banned_openers"].__setitem__("bhs", []), "banned_openers.bhs"),
        (lambda d: d["banned_ai_phrases"].pop("en"), "banned_ai_phrases.en"),
        (lambda d: d.__setitem__("continuity_required_fields", []), "continuity_required_fields"),
    ],
)
def test_check_hook_rules_fault_injection(tmp_path, mutate, expected):
    doc = _load_real_hook_rules()
    mutate(doc)
    _write_hook_rules(tmp_path, doc)
    failures = check_hook_rules(tmp_path)
    assert any("packs/guides/hook_rules.yaml" in f and expected in f for f in failures), failures


# --- 4. check_script_profiles fault injection ----------------------------------------------------


def _load_real_script_profile() -> dict:
    return yaml.safe_load((ROOT / "packs" / "scripts" / "creator-talking-reel.yaml").read_text(encoding="utf-8"))


def _write_script_profile(root: Path, stem: str, doc: dict) -> Path:
    dest = root / "packs" / "scripts" / f"{stem}.yaml"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    return dest


def test_check_script_profiles_passes_clean_copy_and_catches_faults(tmp_path):
    doc = _load_real_script_profile()
    _write_script_profile(tmp_path, "creator-talking-reel", doc)
    assert check_script_profiles(tmp_path) == []


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda d: d.__setitem__("profile", "other-slug"), "!= file name"),
        (lambda d: d.__setitem__("word_range", [140, 80]), "word_range"),
        (lambda d: d.__setitem__("beats_range", [5, 2]), "beats_range"),
        (lambda d: d.__setitem__("hook_max_words", 0), "hook_max_words"),
        (lambda d: d.__setitem__("frame0_max_words", 9), "frame0_max_words"),
        (lambda d: d.__setitem__("min_staged_openers", 0), "min_staged_openers"),
        (lambda d: d.__setitem__("preferred_hook_mechanisms", []), "preferred_hook_mechanisms"),
        (lambda d: d.__setitem__("doctrine", []), "doctrine"),
        (lambda d: d.pop("production_grammar"), "no `production_grammar`"),
    ],
)
def test_check_script_profiles_fault_injection(tmp_path, mutate, expected):
    doc = _load_real_script_profile()
    mutate(doc)
    _write_script_profile(tmp_path, "creator-talking-reel", doc)
    failures = check_script_profiles(tmp_path)
    assert any("packs/scripts/creator-talking-reel.yaml" in f and expected in f for f in failures), failures


# --- 5. check_research_and_perf_rules fault injection --------------------------------------------


def _copy_research_and_perf(root: Path) -> tuple[Path, Path]:
    r_dst = root / "packs" / "research" / "rules.yaml"
    p_dst = root / "packs" / "perf" / "rules.yaml"
    r_dst.parent.mkdir(parents=True, exist_ok=True)
    p_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "packs" / "research" / "rules.yaml", r_dst)
    shutil.copy2(ROOT / "packs" / "perf" / "rules.yaml", p_dst)
    return r_dst, p_dst


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda d: d.pop("trend_gate"), "missing required key `trend_gate`"),
        (lambda d: d["ideas"].__setitem__("taste_rule_threshold", 1), "taste_rule_threshold"),
        (lambda d: d["ideas"].__setitem__("min_self_score", "high"), "min_self_score"),
        (lambda d: d["voc"]["buckets"].pop("questions"), "exactly 9 buckets"),
        (lambda d: d["ads"]["offer_tags"].__setitem__("broken", ["[bad-regex"]), "ads.offer_tags.broken"),
        (lambda d: d["demand"].__setitem__("buyer_intent_patterns", ["(unclosed"]), "buyer_intent_patterns"),
    ],
)
def test_check_research_rules_fault_injection(tmp_path, mutate, expected):
    r_path, _ = _copy_research_and_perf(tmp_path)
    assert check_research_and_perf_rules(tmp_path) == []

    doc = yaml.safe_load(r_path.read_text(encoding="utf-8"))
    mutate(doc)
    r_path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    failures = check_research_and_perf_rules(tmp_path)
    assert any("packs/research/rules.yaml" in f and expected in f for f in failures), failures


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda d: d.pop("diagnostic_rules"), "missing required key `diagnostic_rules`"),
        (lambda d: d.__setitem__("diagnostic_rules", d["diagnostic_rules"][:9]), "exactly 10 entries"),
        (lambda d: d.__setitem__("duration_bands", []), "non-empty list"),
        (
            lambda d: d.__setitem__(
                "duration_bands",
                [
                    {"name": "micro", "min_s": 0, "max_s": 20},
                    {"name": "short", "min_s": 15, "max_s": 40},
                ],
            ),
            "not monotonic",
        ),
        (
            lambda d: d.__setitem__(
                "duration_bands",
                [{"name": "inverted", "min_s": 30, "max_s": 10}],
            ),
            "0 <= min_s < max_s",
        ),
    ],
)
def test_check_perf_rules_fault_injection(tmp_path, mutate, expected):
    _, p_path = _copy_research_and_perf(tmp_path)
    assert check_research_and_perf_rules(tmp_path) == []

    doc = yaml.safe_load(p_path.read_text(encoding="utf-8"))
    mutate(doc)
    p_path.write_text(yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")
    failures = check_research_and_perf_rules(tmp_path)
    assert any("packs/perf/rules.yaml" in f and expected in f for f in failures), failures


# --- 6. check_eval_suites fault injection --------------------------------------------------------


def _valid_eval_suite() -> dict:
    return {
        "version": 1,
        "suite": "sample_suite",
        "description": "Synthetic offline eval suite for gate tests.",
        "cases": [
            {
                "id": "case_one",
                "evaluator": "hook_lint",
                "description": "Checks a simple English hook.",
                "input": {"spoken": "Hey guys welcome back", "language": "en"},
                "expect": {"must_contain_codes": ["hook_banned_opener"]},
            }
        ],
    }


def test_check_eval_suites_passes_clean_and_catches_bad_and_duplicate_cases(tmp_path):
    evals_dir = tmp_path / "packs" / "evals"
    evals_dir.mkdir(parents=True)
    suite_path = evals_dir / "sample.json"
    doc = _valid_eval_suite()
    suite_path.write_text(json.dumps(doc), encoding="utf-8")
    assert check_eval_suites(tmp_path) == []

    # Duplicate case id
    dup = copy.deepcopy(doc)
    dup["cases"].append(copy.deepcopy(doc["cases"][0]))
    suite_path.write_text(json.dumps(dup), encoding="utf-8")
    failures = check_eval_suites(tmp_path)
    assert any("packs/evals/sample.json" in f and "duplicate case id" in f for f in failures), failures

    # Unknown evaluator
    bad_eval = copy.deepcopy(doc)
    bad_eval["cases"][0]["evaluator"] = "not_a_real_evaluator"
    suite_path.write_text(json.dumps(bad_eval), encoding="utf-8")
    failures = check_eval_suites(tmp_path)
    assert any("packs/evals/sample.json" in f and "unsupported evaluator" in f for f in failures), failures

    # Invalid JSON syntax
    suite_path.write_text("{not valid json", encoding="utf-8")
    failures = check_eval_suites(tmp_path)
    assert any("packs/evals/sample.json" in f and "invalid JSON" in f for f in failures), failures


# --- 7. check_plan scans docs/adr/ for personal computer paths -----------------------------------


def test_check_plan_scans_docs_adr_and_catches_personal_paths(tmp_path):
    adr_dir = tmp_path / "docs" / "adr"
    adr_dir.mkdir(parents=True)
    adr13 = adr_dir / "0013-account-research-hooks-and-perf-loop.md"
    adr13.write_text("# ADR-0013\nWorkspace paths use `<workspace>/accounts/`.\n", encoding="utf-8")
    assert check_plan(tmp_path) == []

    adr13.write_text(
        "# ADR-0013\nCached at /Users/alice/work/openclips/run1.\n",
        encoding="utf-8",
    )
    other_adr = adr_dir / "0099-sample-adr.md"
    other_adr.write_text(
        "# ADR-0099\nExported from /home/bob/exports/metrics.csv.\n",
        encoding="utf-8",
    )
    failures = check_plan(tmp_path)
    assert any(
        "docs/adr/0013-account-research-hooks-and-perf-loop.md:2" in f and "/Users/alice" in f
        for f in failures
    ), failures
    assert any(
        "docs/adr/0099-sample-adr.md:2" in f and "/home/bob" in f
        for f in failures
    ), failures
