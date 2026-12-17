"""Offline tests for P2 Declarative Pack Evals (`packs/evals/*.json`), `tools/eval_packs.py`, and ADR-0013."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from core import data as core_data
from tools import eval_packs

ROOT = Path(__file__).resolve().parent.parent
EVALS_DIR = ROOT / "packs" / "evals"
ADR_0013 = ROOT / "docs" / "adr" / "0013-account-research-hooks-and-perf-loop.md"


# --- Schema & Catalog integrity tests -------------------------------------------------------------


def test_all_shipped_eval_suites_pass_strict_schema():
    files = sorted(EVALS_DIR.glob("*.json"))
    names = {p.name for p in files}
    assert {"hooks_evals.json", "guides_evals.json", "scripts_evals.json", "social_copy_evals.json"}.issubset(names)
    assert core_data.eval_suites() == files

    counts: dict[str, int] = {}
    for path in files:
        doc = json.loads(path.read_text(encoding="utf-8"))
        errors = eval_packs.validate_suite_doc(doc, source=path.name)
        assert errors == [], f"Schema errors in {path.name}: {errors}"
        counts[doc["suite"]] = len(doc["cases"])

    assert counts["hooks"] >= 10
    assert counts["guides"] >= 6
    assert counts["scripts"] >= 6
    assert counts["social_copy"] >= 10


def test_validate_suite_doc_rejects_malformed_suites():
    bad_docs = [
        "not-a-dict",
        {"version": 0, "suite": "BadName", "description": "", "cases": []},
        {
            "version": 1,
            "suite": "dup",
            "description": "Duplicate ids and bad evaluator",
            "cases": [
                {"id": "c1", "evaluator": "unknown_eval", "description": "bad", "input": {}, "expect": {"ok": True}},
                {"id": "c1", "evaluator": "guide_check", "description": "", "input": "nope", "expect": {}},
            ],
        },
        {
            "version": 1,
            "suite": "leak",
            "description": "Contains personal path",
            "cases": [
                {
                    "id": "c1",
                    "evaluator": "guide_check",
                    "description": "Path leak test",
                    "input": {"guide": "/" + "Users" + "/alice/local.md"},
                    "expect": {"exists": True},
                }
            ],
        },
    ]
    for idx, doc in enumerate(bad_docs):
        errs = eval_packs.validate_suite_doc(doc, source=f"bad_{idx}.json")
        assert errs, f"Expected schema validation errors for case {idx}"


def test_adr_0013_exists_and_uses_clean_canonical_structure():
    assert ADR_0013.is_file()
    text = ADR_0013.read_text(encoding="utf-8")
    for heading in ("## Context", "## Decision", "## Consequences", "## Verification"):
        assert heading in text
    for term in ("Workspace", "Account", "Board", "Run", "Catalog", "Style Pack", "Manner", "Playbook", "Memory", "Reflection", "Verdict", "Estimate"):
        assert term in text
    assert not eval_packs._OWN_PATH_RE.search(text)


# --- Evaluator dispatch & mismatch reporting tests ------------------------------------------------


def test_run_case_mismatch_reporting_across_evaluators():
    cases = [
        {
            "id": "bad_hook_expect",
            "evaluator": "hook_lint",
            "description": "Intentionally expects clean pass on a banned opener",
            "input": {"spoken": "Hey guys, welcome back to today's update.", "language": "en"},
            "expect": {"exact_codes": []},
        },
        {
            "id": "bad_rubric_expect",
            "evaluator": "hook_rubric",
            "description": "Intentionally expects pass when truth is 0",
            "input": {"scores": {"gap": 2, "specificity": 2, "truth": 0, "fit": 2, "voice": 2, "pull": 2}},
            "expect": {"passed": True},
        },
        {
            "id": "bad_overlap_expect",
            "evaluator": "copy_overlap",
            "description": "Intentionally expects unflagged on 4-word copy",
            "input": {
                "script": "We built a quiet billing engine overnight.",
                "reference_transcript": "They built a quiet billing system last year.",
            },
            "expect": {"flagged": False},
        },
        {
            "id": "bad_trend_expect",
            "evaluator": "trend_gate",
            "description": "Intentionally expects go when fit is false",
            "input": {"candidate": {"title": "Off-topic meme", "topic": "gossip", "fit": False, "safe": True, "stage": "emerging"}},
            "expect": {"decision": "go", "blocked_at": None},
        },
        {
            "id": "bad_guide_expect",
            "evaluator": "guide_check",
            "description": "Intentionally expects nonexistent text in static guide",
            "input": {"guide": "static"},
            "expect": {"exists": True, "must_contain": ["THIS_SENTINEL_DOES_NOT_EXIST_999"]},
        },
        {
            "id": "bad_perf_expect",
            "evaluator": "perf_diagnose",
            "description": "Intentionally expects no recut when low hook + strong body triggers recut",
            "input": {
                "post": {"post_id": "p1", "duration_s": 40, "views": 5000, "hook_3s_rate": 0.12, "avg_pct_viewed": 0.70, "completion_rate": 0.50},
                "medians": {"bands": {"mid": {"sample_size": 6, "source": "band", "metrics": {"hook_3s_rate": 0.40, "avg_pct_viewed": 0.55, "completion_rate": 0.35}}}},
            },
            "expect": {"has_recut_proposal": False},
        },
        {
            "id": "bad_script_expect",
            "evaluator": "script_lint",
            "description": "Intentionally expects ok on an 8-word faceless-story script",
            "input": {
                "profile": "faceless-story",
                "script_obj": {"title": "Short", "script": "In 1953 one room changed everything forever.", "beats": [{"beat": 1}]},
            },
            "expect": {"ok": True},
        },
    ]

    for case in cases:
        res = eval_packs.run_case(case)
        assert res["passed"] is False, f"Expected mismatch failure for {case['id']}"
        assert res["error"] is None, f"Expected assertion mismatch (not exception) for {case['id']}: {res['error']}"
        assert res["mismatches"], f"Expected non-empty mismatches list for {case['id']}"


def test_run_case_unsupported_evaluator_reports_clean_error():
    res = eval_packs.run_case({
        "id": "bad_eval",
        "evaluator": "not_a_real_evaluator",
        "description": "Invalid evaluator name",
        "input": {},
        "expect": {"ok": True},
    })
    assert res["passed"] is False
    assert "unsupported evaluator" in (res["error"] or "")


def test_run_suite_and_markdown_failure_rendering(tmp_path: Path):
    failing_suite = {
        "version": 1,
        "suite": "demo_fail",
        "description": "Synthetic suite verifying failure reporting and Markdown output.",
        "cases": [
            {
                "id": "passing_static_guide",
                "evaluator": "guide_check",
                "description": "Verifies static guide exists.",
                "input": {"guide": "static"},
                "expect": {"exists": True, "must_contain": ["Logo Axis"]},
            },
            {
                "id": "failing_static_guide",
                "evaluator": "guide_check",
                "description": "Intentionally fails missing string check.",
                "input": {"guide": "static"},
                "expect": {"exists": True, "must_contain": ["NONEXISTENT_CANARY_TOKEN"]},
            },
        ],
    }
    suite_path = tmp_path / "demo_fail_evals.json"
    suite_path.write_text(json.dumps(failing_suite, indent=2), encoding="utf-8")

    report = eval_packs.run_all_evals(tmp_path)
    assert report["ok"] is False
    assert report["total_suites"] == 1
    assert report["passed_suites"] == 0
    assert report["failed_suites"] == 1
    assert report["total_cases"] == 2
    assert report["passed_cases"] == 1
    assert report["failed_cases"] == 1
    assert report["pass_rate"] == pytest.approx(0.5)

    md = eval_packs.render_markdown(report)
    assert "# OpenClips Pack Evals Report" in md
    assert "- **Status:** `FAIL`" in md
    assert "## Failures" in md
    assert "demo_fail::failing_static_guide" in md
    assert "NONEXISTENT_CANARY_TOKEN" in md
    assert not eval_packs._OWN_PATH_RE.search(md)

    out_json = tmp_path / "report.json"
    out_md = tmp_path / "report.md"
    exit_code = eval_packs.main([
        "--evals-dir", str(tmp_path),
        "--out-json", str(out_json),
        "--out-md", str(out_md),
    ])
    assert exit_code == 1
    assert out_json.is_file()
    assert out_md.is_file()
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded["ok"] is False


def test_run_suite_handles_invalid_json_and_missing_filter(tmp_path: Path):
    broken = tmp_path / "broken_evals.json"
    broken.write_text("{not valid json", encoding="utf-8")
    res = eval_packs.run_suite(broken)
    assert res["ok"] is False
    assert res["schema_errors"]

    missing_filter = eval_packs.run_all_evals(EVALS_DIR, suite_filter="no_such_suite")
    assert missing_filter["ok"] is False
    assert "no eval suite matching" in missing_filter["error"]
    assert eval_packs.main(["--suite", "no_such_suite"]) == 1


# --- Full live offline end-to-end execution across all packs/evals/*.json -------------------------


def test_full_run_all_evals_passes_100_percent_offline(tmp_path: Path):
    report = eval_packs.run_all_evals()
    assert report["ok"] is True, json.dumps(report, indent=2, ensure_ascii=False)
    assert report["mode"] == "offline_deterministic"
    assert report["total_suites"] == 4
    assert report["passed_suites"] == 4
    assert report["failed_suites"] == 0
    assert report["failed_cases"] == 0
    assert report["total_cases"] >= 40
    assert report["pass_rate"] == 1.0

    md = eval_packs.render_markdown(report)
    assert "- **Status:** `PASS`" in md
    assert "## Failures" not in md
    assert not eval_packs._OWN_PATH_RE.search(md)
    assert not eval_packs._OWN_PATH_RE.search(json.dumps(report, ensure_ascii=False))

    # Verify CLI single-suite filter + --out-json + --out-md + opt-in --llm-judge metadata (still $0 offline)
    out_json = tmp_path / "hooks.json"
    out_md = tmp_path / "hooks.md"
    code = eval_packs.main([
        "--suite", "hooks",
        "--out-json", str(out_json),
        "--out-md", str(out_md),
        "--llm-judge",
    ])
    assert code == 0
    saved = json.loads(out_json.read_text(encoding="utf-8"))
    assert saved["ok"] is True
    assert saved["mode"] == "llm_judge"
    assert saved["llm_judge"]["status"] == "advisory_offline_only"
    assert saved["total_suites"] == 1
    assert saved["suites"][0]["suite"] == "hooks"
    assert "- **Status:** `PASS`" in out_md.read_text(encoding="utf-8")
