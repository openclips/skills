#!/usr/bin/env python3
"""Automated Offline Eval Runner for Declarative `packs/evals/*.json` Suites (ADR-0013).

Evaluates every declarative eval case offline and deterministically at `$0` by calling the
real platform functions:
  - `core.hooks.lint_video_hook`
  - `core.hooks.evaluate_hook_rubric`
  - `core.hooks.check_copy_overlap`
  - `core.research.evaluate_trend_gate`
  - `core.perf.diagnose_post`
  - `tools.script_bench.lint_script` + `tools.script_bench.load_script_profile`
  - `core.data.guide`

Default execution is 100% offline with zero network calls and zero API spend.
An explicit `--llm-judge` flag is reserved as opt-in advisory grading metadata and never
executes unapproved paid calls by default.

Usage:
    .venv/bin/python tools/eval_packs.py [--suite NAME] [--out-json PATH] [--out-md PATH] [--llm-judge]
"""
from __future__ import annotations

import argparse
import inspect
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SUPPORTED_EVALUATORS: tuple[str, ...] = (
    "hook_lint",
    "hook_rubric",
    "copy_overlap",
    "trend_gate",
    "script_lint",
    "guide_check",
    "perf_diagnose",
    "social_copy_lint",
    "seam_gate",
    "clone_virality_gate",
    "skill_contract",
)

_SUITE_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_OWN_PATH_RE = re.compile(r"(?<![\w.~-])(?:/Users/|/home/|/Volumes/|[A-Za-z]:\\[Uu]sers\\)[\w.-]+(?=[/\\])")


def _safe_rel_path(path: Path) -> str:
    """Format a suite path relative to repo root so saved reports never leak personal paths."""
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.name


def validate_suite_doc(doc: Any, *, source: str = "suite") -> list[str]:
    """Validate one declarative eval suite JSON document against the v1 schema."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return [f"{source}: top-level document must be a JSON object"]

    version = doc.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        errors.append(f"{source}: `version` must be an integer >= 1")

    suite = doc.get("suite")
    if not isinstance(suite, str) or not _SUITE_NAME_RE.fullmatch(suite):
        errors.append(f"{source}: `suite` must match `[a-z][a-z0-9_-]*`")

    desc = doc.get("description")
    if not isinstance(desc, str) or not desc.strip():
        errors.append(f"{source}: `description` must be a non-empty string")

    cases = doc.get("cases")
    if not isinstance(cases, list) or not cases:
        errors.append(f"{source}: `cases` must be a non-empty array")
        return errors

    seen_ids: set[str] = set()
    for idx, case in enumerate(cases):
        loc = f"{source}: cases[{idx}]"
        if not isinstance(case, dict):
            errors.append(f"{loc}: must be a JSON object")
            continue
        cid = case.get("id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append(f"{loc}: `id` must be a non-empty string")
        elif cid in seen_ids:
            errors.append(f"{loc}: duplicate case id `{cid}`")
        else:
            seen_ids.add(cid)

        evaluator = case.get("evaluator")
        if evaluator not in SUPPORTED_EVALUATORS:
            errors.append(
                f"{loc} (`{cid}`): unsupported evaluator `{evaluator}`; "
                f"expected one of {', '.join(SUPPORTED_EVALUATORS)}"
            )

        cdesc = case.get("description")
        if not isinstance(cdesc, str) or not cdesc.strip():
            errors.append(f"{loc} (`{cid}`): `description` must be a non-empty string")

        if not isinstance(case.get("input"), dict):
            errors.append(f"{loc} (`{cid}`): `input` must be a JSON object")

        expect = case.get("expect")
        if not isinstance(expect, dict) or not expect:
            errors.append(f"{loc} (`{cid}`): `expect` must be a non-empty JSON object")

    serialized = json.dumps(doc, ensure_ascii=False)
    if (found := _OWN_PATH_RE.search(serialized)):
        errors.append(f"{source}: contains personal computer path (`{found.group(0)}`)")

    return errors


# --- Adaptive invocation & result normalization helpers -------------------------------------------


def _call_adaptive(
    fn: Callable[..., Any],
    candidates: dict[str, Any],
    alias_groups: dict[str, tuple[str, ...]],
    *,
    positional_fallback: tuple[str, ...] = (),
) -> Any:
    """Invoke `fn` by matching canonical candidate keys against `fn`'s live signature."""
    sig = inspect.signature(fn)
    params = sig.parameters
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())

    # Reverse lookup: parameter name -> canonical key
    param_to_key: dict[str, str] = {}
    for canonical, aliases in alias_groups.items():
        param_to_key[canonical] = canonical
        for alias in aliases:
            param_to_key[alias] = canonical

    pos_args: list[Any] = []
    kwargs: dict[str, Any] = {}
    used_canonical: set[str] = set()

    for pname, param in params.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        canonical = param_to_key.get(pname)
        if canonical is not None and canonical in candidates:
            val = candidates[canonical]
            used_canonical.add(canonical)
            if param.kind == inspect.Parameter.POSITIONAL_ONLY:
                pos_args.append(val)
            else:
                kwargs[pname] = val

    if not pos_args and not kwargs and positional_fallback:
        for key in positional_fallback:
            if key in candidates:
                pos_args.append(candidates[key])
                used_canonical.add(key)

    if has_var_kw:
        for key, val in candidates.items():
            if key not in used_canonical and key not in kwargs:
                kwargs[key] = val

    return fn(*pos_args, **kwargs)


def _extract_codes(result: Any) -> list[str]:
    """Normalize warning/issue codes from `list[dict]`, `list[str]`, or `dict` outputs."""
    items: list[Any] = []
    if isinstance(result, list):
        items = result
    elif isinstance(result, dict):
        if isinstance(result.get("codes"), list):
            items.extend(result["codes"])
        for key in ("warnings", "issues", "findings", "errors", "violations"):
            val = result.get(key)
            if isinstance(val, list):
                items.extend(val)
        if isinstance(result.get("code"), str) and result["code"].strip():
            items.append(result["code"].strip())
    codes: list[str] = []
    seen: set[str] = set()
    for entry in items:
        code = ""
        if isinstance(entry, dict):
            code = str(entry.get("code") or entry.get("id") or entry.get("rule") or "").strip()
        elif isinstance(entry, str):
            raw_s = entry.strip()
            # Keep bare codes cleanly; for formatted strings like `word_count=18 ...`, take prefix token too
            if raw_s and " " not in raw_s and "=" not in raw_s:
                code = raw_s
        if code and code not in seen:
            seen.add(code)
            codes.append(code)
    return codes


def _extract_issue_strings(result: Any) -> list[str]:
    """Extract all human-readable issue/warning strings and codes for pattern assertions."""
    out: list[str] = []
    items: list[Any] = []
    if isinstance(result, list):
        items = result
    elif isinstance(result, dict):
        for key in ("issues", "warnings", "findings", "errors", "violations", "codes"):
            val = result.get(key)
            if isinstance(val, list):
                items.extend(val)
    for entry in items:
        if isinstance(entry, str) and entry.strip():
            out.append(entry.strip())
        elif isinstance(entry, dict):
            for field in ("code", "id", "rule", "message", "detail"):
                val = entry.get(field)
                if isinstance(val, str) and val.strip():
                    out.append(val.strip())
    return out


# --- Evaluator dispatch functions (lazy imports of real platform modules) -------------------------


def _eval_hook_lint(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import hooks as core_hooks  # lazy import

    fn = core_hooks.lint_video_hook
    sig = inspect.signature(fn)
    param_names = list(sig.parameters.keys())

    manner = case_input.get("manner") if isinstance(case_input.get("manner"), dict) else None
    max_words = case_input.get("max_words")
    if max_words is None and isinstance(manner, dict):
        hook_cfg = manner.get("hooks") if isinstance(manner.get("hooks"), dict) else (
            manner.get("hook") if isinstance(manner.get("hook"), dict) else {}
        )
        max_words = hook_cfg.get("max_words") if hook_cfg.get("max_words") is not None else manner.get("max_words")

    spoken = str(case_input.get("spoken") or "")
    frame0_text = str(case_input.get("frame0_text") or "")
    frame0_visual = str(case_input.get("frame0_visual") or "")
    language = str(case_input.get("language") or "en")
    dialect = str(case_input.get("dialect") or "")
    raw_facts = case_input.get("verified_facts")
    if isinstance(raw_facts, list):
        verified_facts: Any = "\n".join(str(x).strip() for x in raw_facts if str(x).strip())
    else:
        verified_facts = raw_facts
    reference_transcript = str(case_input.get("reference_transcript") or "")

    spoken_aliases = ("spoken", "spoken_text", "hook", "hook_text", "text", "script", "opener")
    plan_aliases = ("plan", "spec", "payload", "hook_spec")

    if param_names and param_names[0] in plan_aliases and not any(a in param_names for a in spoken_aliases):
        # Signature accepts a plan/spec dict as first argument.
        plan_obj: dict[str, Any] = {
            "spoken": spoken,
            "hook": spoken,
            "frame0_text": frame0_text,
            "frame0_visual": frame0_visual,
            "items": [{"id": "voice-1", "kind": "voice", "says": spoken}],
            "edit": {"frame0_text": frame0_text} if frame0_text else {},
        }
        candidates: dict[str, Any] = {
            "plan": plan_obj,
            "language": language,
            "dialect": dialect,
        }
        if manner is not None:
            candidates["manner"] = manner
        if max_words is not None:
            candidates["max_words"] = max_words
        if verified_facts is not None:
            candidates["verified_facts"] = verified_facts
        if reference_transcript:
            candidates["reference_transcript"] = reference_transcript
        raw = _call_adaptive(
            fn,
            candidates,
            {
                "plan": plan_aliases,
                "language": ("language", "lang"),
                "dialect": ("dialect",),
                "manner": ("manner", "manner_doc", "manner_cfg"),
                "max_words": ("max_words", "hook_max_words"),
                "verified_facts": ("verified_facts", "facts", "account_facts", "known_facts"),
                "reference_transcript": ("reference_transcript", "reference_text", "ref_transcript", "reference"),
            },
        )
    else:
        candidates = {
            "spoken": spoken,
            "language": language,
            "dialect": dialect,
        }
        if frame0_text:
            candidates["frame0_text"] = frame0_text
        if frame0_visual:
            candidates["frame0_visual"] = frame0_visual
        if manner is not None:
            candidates["manner"] = manner
        if max_words is not None:
            candidates["max_words"] = max_words
        if verified_facts is not None:
            candidates["verified_facts"] = verified_facts
        if reference_transcript:
            candidates["reference_transcript"] = reference_transcript
        raw = _call_adaptive(
            fn,
            candidates,
            {
                "spoken": spoken_aliases,
                "frame0_text": ("frame0_text", "on_screen_text", "frame_0_text", "overlay_text", "frame0", "visual_text"),
                "frame0_visual": ("frame0_visual", "visual_hook", "frame0_action"),
                "language": ("language", "lang"),
                "dialect": ("dialect",),
                "manner": ("manner", "manner_doc", "manner_cfg"),
                "max_words": ("max_words", "hook_max_words"),
                "verified_facts": ("verified_facts", "facts", "account_facts", "known_facts"),
                "reference_transcript": ("reference_transcript", "reference_text", "ref_transcript", "reference"),
            },
            positional_fallback=("spoken",),
        )

    codes = _extract_codes(raw)
    mismatches: list[str] = []

    for req_code in expect.get("must_contain_codes") or ():
        if req_code not in codes:
            mismatches.append(f"expected code `{req_code}` in {codes}")

    for ban_code in expect.get("must_not_contain_codes") or ():
        if ban_code in codes:
            mismatches.append(f"unexpected forbidden code `{ban_code}` in {codes}")

    if "exact_codes" in expect:
        expected_set = set(expect["exact_codes"] or ())
        actual_set = set(codes)
        if actual_set != expected_set:
            mismatches.append(f"expected exact codes {sorted(expected_set)}, got {sorted(actual_set)}")

    if "max_issues" in expect and len(codes) > int(expect["max_issues"]):
        mismatches.append(f"expected <= {expect['max_issues']} issues, got {len(codes)} ({codes})")

    if "min_issues" in expect and len(codes) < int(expect["min_issues"]):
        mismatches.append(f"expected >= {expect['min_issues']} issues, got {len(codes)} ({codes})")

    if "ok" in expect:
        actual_ok = bool(raw["ok"]) if isinstance(raw, dict) and "ok" in raw else (len(codes) == 0)
        if actual_ok is not bool(expect["ok"]):
            mismatches.append(f"expected ok={expect['ok']}, got {actual_ok} (codes={codes})")

    return len(mismatches) == 0, {"codes": codes, "raw": raw}, mismatches


def _eval_hook_rubric(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import data as core_data, hooks as core_hooks  # lazy import

    scores = dict(case_input.get("scores") or {})
    if case_input.get("other_axes_score") is not None:
        rules = core_data.hook_rules()
        declared_axes = rules.get("rubric_axes") or (rules.get("rubric") or {}).get("axes") or ()
        for ax in declared_axes:
            if isinstance(ax, str) and ax not in scores:
                scores[ax] = case_input["other_axes_score"]

    fn = core_hooks.evaluate_hook_rubric
    sig = inspect.signature(fn)
    param_names = set(sig.parameters.keys())
    dict_aliases = ("scores", "rubric", "ratings", "axes", "values", "axis_scores")
    if any(a in param_names for a in dict_aliases):
        raw = _call_adaptive(fn, {"scores": scores}, {"scores": dict_aliases}, positional_fallback=("scores",))
    elif scores and all(k in param_names for k in scores):
        raw = fn(**scores)
    else:
        raw = fn(scores)

    if isinstance(raw, dict):
        passed_val: bool | None = None
        for key in ("passed", "ok", "pass", "valid", "approved"):
            if key in raw:
                passed_val = bool(raw[key])
                break
        if passed_val is None:
            passed_val = not bool(raw.get("hard_failed") or raw.get("failed_gates") or raw.get("failures"))
        total = raw.get("total")
        if total is None:
            total = raw.get("score") if raw.get("score") is not None else raw.get("total_score")
        failed_parts: list[str] = []
        for fkey in ("failed_gates", "failed_axes", "hard_fail_axes", "hard_fails", "reasons", "failures", "issues"):
            fval = raw.get(fkey)
            if isinstance(fval, list):
                failed_parts.extend(str(x) for x in fval)
            elif isinstance(fval, str) and fval.strip():
                failed_parts.append(fval.strip())
    else:
        passed_val = bool(raw)
        total = None
        failed_parts = []

    mismatches: list[str] = []
    if "passed" in expect and passed_val is not bool(expect["passed"]):
        mismatches.append(f"expected passed={expect['passed']}, got {passed_val} (raw={raw})")
    if "min_total" in expect and total is not None and float(total) < float(expect["min_total"]):
        mismatches.append(f"expected total >= {expect['min_total']}, got {total}")
    if "max_total" in expect and total is not None and float(total) > float(expect["max_total"]):
        mismatches.append(f"expected total <= {expect['max_total']}, got {total}")
    if "hard_fail_axis" in expect:
        axis = str(expect["hard_fail_axis"]).lower()
        joined = " ".join(failed_parts).lower()
        if axis not in joined:
            mismatches.append(f"expected hard_fail_axis `{axis}` in {failed_parts}")

    return len(mismatches) == 0, {"passed": passed_val, "total": total, "failed_parts": failed_parts, "raw": raw}, mismatches


def _eval_copy_overlap(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import hooks as core_hooks  # lazy import

    fn = core_hooks.check_copy_overlap
    candidates: dict[str, Any] = {
        "script": str(case_input.get("script") or ""),
        "reference_transcript": str(case_input.get("reference_transcript") or ""),
    }
    if "min_words" in case_input:
        candidates["min_words"] = int(case_input["min_words"])

    raw = _call_adaptive(
        fn,
        candidates,
        {
            "script": ("script", "candidate", "candidate_text", "text", "hook", "spoken"),
            "reference_transcript": ("reference_transcript", "reference", "reference_text", "ref_transcript", "ref_text", "source"),
            "min_words": ("min_words", "ngram", "n", "window", "threshold", "max_consecutive"),
        },
        positional_fallback=("script", "reference_transcript"),
    )

    matches: list[str] = []
    max_overlap_words = 0
    if isinstance(raw, dict):
        for mkey in ("matches", "overlaps", "phrases", "spans", "shared_ngrams"):
            mval = raw.get(mkey)
            if isinstance(mval, list):
                for entry in mval:
                    if isinstance(entry, str) and entry.strip():
                        matches.append(entry.strip())
                    elif isinstance(entry, dict):
                        phrase = str(entry.get("phrase") or entry.get("text") or "").strip()
                        if phrase:
                            matches.append(phrase)
                        wlen = entry.get("words") or entry.get("length")
                        if isinstance(wlen, int):
                            max_overlap_words = max(max_overlap_words, wlen)
        for lkey in ("max_overlap", "max_overlap_words", "longest_match_words", "max_run"):
            if isinstance(raw.get(lkey), int):
                max_overlap_words = max(max_overlap_words, int(raw[lkey]))
        if "flagged" in raw:
            flagged = bool(raw["flagged"])
        elif "has_overlap" in raw:
            flagged = bool(raw["has_overlap"])
        elif "overlap" in raw and isinstance(raw["overlap"], bool):
            flagged = raw["overlap"]
        elif "ok" in raw:
            flagged = not bool(raw["ok"])
        elif "passed" in raw:
            flagged = not bool(raw["passed"])
        else:
            flagged = bool(matches or raw.get("warnings") or raw.get("issues"))
    elif isinstance(raw, (list, tuple)):
        matches = [str(x) for x in raw]
        flagged = len(matches) > 0
    else:
        flagged = bool(raw)

    for phrase in matches:
        max_overlap_words = max(max_overlap_words, len(re.findall(r"\w+", phrase)))

    mismatches: list[str] = []
    if "flagged" in expect and flagged is not bool(expect["flagged"]):
        mismatches.append(f"expected flagged={expect['flagged']}, got {flagged} (raw={raw})")
    if "min_overlap_words" in expect and max_overlap_words < int(expect["min_overlap_words"]):
        mismatches.append(
            f"expected overlap >= {expect['min_overlap_words']} words, got {max_overlap_words} (matches={matches})"
        )
    if "must_match_phrase" in expect:
        needle = str(expect["must_match_phrase"]).strip().lower()
        if not any(needle in m.lower() for m in matches):
            mismatches.append(f"expected matched phrase containing `{needle}` in {matches}")

    return len(mismatches) == 0, {"flagged": flagged, "matches": matches, "max_overlap_words": max_overlap_words, "raw": raw}, mismatches


def _eval_trend_gate(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import research as core_research  # lazy import

    fn = core_research.evaluate_trend_gate
    sig = inspect.signature(fn)
    param_names = list(sig.parameters.keys())

    candidate = dict(case_input.get("candidate") or {})
    if "stage" not in candidate and "lifecycle_stage" not in candidate and candidate.get("timing"):
        candidate["stage"] = candidate["timing"]
    policy = dict(case_input.get("account_policy") or {})
    dict_aliases = ("candidate", "trend", "item", "signal", "payload")

    if param_names and param_names[0] in dict_aliases:
        call_data: dict[str, Any] = {"candidate": candidate}
        if policy:
            call_data["account_policy"] = policy
        if "hard_no_topics" in policy:
            call_data["hard_no_topics"] = policy["hard_no_topics"]
        raw = _call_adaptive(
            fn,
            call_data,
            {
                "candidate": dict_aliases,
                "account_policy": ("account_policy", "policy", "account", "rules_override"),
                "hard_no_topics": ("hard_no_topics", "banned_topics"),
            },
            positional_fallback=("candidate",),
        )
    else:
        flat: dict[str, Any] = {
            "fit": candidate.get("fit", case_input.get("fit")),
            "safety": candidate.get("safe", candidate.get("safety", case_input.get("safe", True))),
            "timing": candidate.get("timing", candidate.get("lifecycle", candidate.get("stage", case_input.get("timing", "")))),
            "topic": candidate.get("topic", case_input.get("topic", "")),
            "title": candidate.get("title", case_input.get("title", "")),
        }
        if "hard_no_topics" in policy:
            flat["hard_no_topics"] = policy["hard_no_topics"]
        if policy:
            flat["account_policy"] = policy
        raw = _call_adaptive(
            fn,
            flat,
            {
                "fit": ("fit", "brand_fit", "fit_ok", "account_fit"),
                "safety": ("safety", "safe", "safety_ok", "is_safe"),
                "timing": ("timing", "lifecycle", "lifecycle_stage", "stage"),
                "topic": ("topic", "category", "topics"),
                "title": ("title", "text", "name"),
                "hard_no_topics": ("hard_no_topics", "banned_topics"),
                "account_policy": ("account_policy", "policy"),
            },
            positional_fallback=("fit", "safety", "timing"),
        )

    decision = ""
    blocked_at: str | None = None
    if isinstance(raw, dict):
        for dkey in ("decision", "action", "verdict", "status", "result"):
            if isinstance(raw.get(dkey), str) and raw[dkey].strip():
                decision = raw[dkey].strip().lower()
                break
        for bkey in ("blocked_at", "failed_gate", "failed_stage", "stage_failed", "gate_failed", "gate"):
            bval = raw.get(bkey)
            if isinstance(bval, str) and bval.strip():
                blocked_at = bval.strip().lower()
                break
        if blocked_at is None:
            gates = raw.get("gates") or raw.get("stages")
            if isinstance(gates, dict):
                for gname, gval in gates.items():
                    if gval is False or (isinstance(gval, dict) and gval.get("ok") is False):
                        blocked_at = str(gname).strip().lower()
                        break
            elif isinstance(gates, list):
                for entry in gates:
                    if isinstance(entry, dict) and (entry.get("passed") is False or entry.get("ok") is False):
                        blocked_at = str(entry.get("gate") or entry.get("stage") or entry.get("name") or "").strip().lower() or None
                        break
    elif isinstance(raw, str):
        decision = raw.strip().lower()

    mismatches: list[str] = []
    if "decision" in expect:
        exp_dec = str(expect["decision"]).strip().lower()
        if decision != exp_dec:
            mismatches.append(f"expected decision=`{exp_dec}`, got `{decision}` (raw={raw})")
    if "blocked_at" in expect:
        exp_block = expect["blocked_at"]
        if exp_block is None:
            if blocked_at not in (None, ""):
                mismatches.append(f"expected blocked_at=None, got `{blocked_at}`")
        else:
            if blocked_at != str(exp_block).strip().lower():
                mismatches.append(f"expected blocked_at=`{exp_block}`, got `{blocked_at}` (raw={raw})")

    return len(mismatches) == 0, {"decision": decision, "blocked_at": blocked_at, "raw": raw}, mismatches


def _eval_guide_check(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import data as core_data  # lazy import

    name = str(case_input.get("guide") or "").strip()
    available = core_data.guides()
    exists = name in available
    mismatches: list[str] = []

    expected_exists = bool(expect.get("exists", True))
    if exists is not expected_exists:
        mismatches.append(f"guide `{name}` exists={exists}, expected {expected_exists} (available={available})")
        return False, {"guide": name, "exists": exists}, mismatches

    if not exists:
        return True, {"guide": name, "exists": False}, []

    doc = core_data.guide(name)
    body = str(doc.get("body") or "")

    for key in expect.get("required_head_keys") or ():
        if not doc.get(key):
            mismatches.append(f"guide `{name}` missing required frontmatter key `{key}`")

    for needle in expect.get("must_contain") or ():
        if needle not in body:
            mismatches.append(f"guide `{name}` missing required text `{needle}`")

    body_low = body.lower()
    for needle in expect.get("must_contain_ci") or ():
        if needle.lower() not in body_low:
            mismatches.append(f"guide `{name}` missing required text (case-insensitive) `{needle}`")

    for forbidden in expect.get("must_not_contain") or ():
        if forbidden in body:
            mismatches.append(f"guide `{name}` contains forbidden text `{forbidden}`")

    if "min_body_chars" in expect and len(body) < int(expect["min_body_chars"]):
        mismatches.append(f"guide `{name}` body length {len(body)} < min_body_chars {expect['min_body_chars']}")

    return len(mismatches) == 0, {"guide": name, "exists": True, "body_chars": len(body)}, mismatches


def _eval_perf_diagnose(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import perf as core_perf  # lazy import

    fn = core_perf.diagnose_post
    call_data: dict[str, Any] = {
        "post": dict(case_input.get("post") or {}),
    }
    if "medians" in case_input:
        call_data["medians"] = dict(case_input["medians"] or {})
    if "prior_post" in case_input:
        call_data["prior_post"] = case_input["prior_post"]
    if "guardrails" in case_input:
        call_data["guardrails"] = case_input["guardrails"]

    raw = _call_adaptive(
        fn,
        call_data,
        {
            "post": ("post", "record", "metrics", "row", "snapshot"),
            "medians": ("medians", "band_medians", "baselines", "baseline", "benchmarks"),
            "prior_post": ("prior_snapshot", "prior_post", "previous", "prev_post", "prior", "previous_snapshot"),
            "guardrails": ("unit_econ", "guardrails", "account_guardrails", "limits", "config"),
        },
        positional_fallback=("post", "medians"),
    )

    diagnoses: list[str] = []
    recut_proposal: Any = None
    if isinstance(raw, dict):
        for dkey in ("diagnoses", "diagnostics", "rules_triggered", "triggered", "findings", "codes"):
            dval = raw.get(dkey)
            if isinstance(dval, list):
                for entry in dval:
                    if isinstance(entry, str) and entry.strip():
                        diagnoses.append(entry.strip())
                    elif isinstance(entry, dict):
                        rid = str(entry.get("id") or entry.get("rule") or entry.get("code") or "").strip()
                        if rid:
                            diagnoses.append(rid)
                        if recut_proposal is None and (entry.get("recut_proposal") or entry.get("recut")):
                            recut_proposal = entry.get("recut_proposal") or entry.get("recut")
        for skey in ("primary_diagnosis", "diagnosis", "code"):
            sval = raw.get(skey)
            if isinstance(sval, str) and sval.strip():
                diagnoses.append(sval.strip())
            elif isinstance(sval, dict):
                rid = str(sval.get("id") or sval.get("rule") or sval.get("code") or "").strip()
                if rid:
                    diagnoses.append(rid)
        for rkey in ("recut_proposal", "recut_proposals", "recut", "proposals"):
            if raw.get(rkey):
                recut_proposal = raw[rkey]
                break

    # Deduplicate while preserving order
    diagnoses = list(dict.fromkeys(diagnoses))
    has_recut = bool(recut_proposal)
    primary_recut = recut_proposal[0] if isinstance(recut_proposal, list) and recut_proposal else recut_proposal

    mismatches: list[str] = []
    for req_diag in expect.get("must_contain_diagnoses") or ():
        if req_diag not in diagnoses:
            mismatches.append(f"expected diagnosis `{req_diag}` in {diagnoses}")
    for ban_diag in expect.get("must_not_contain_diagnoses") or ():
        if ban_diag in diagnoses:
            mismatches.append(f"unexpected diagnosis `{ban_diag}` in {diagnoses}")
    if "has_recut_proposal" in expect and has_recut is not bool(expect["has_recut_proposal"]):
        mismatches.append(f"expected has_recut_proposal={expect['has_recut_proposal']}, got {has_recut} (raw={raw})")
    if "recut_variable" in expect:
        actual_var = str(primary_recut.get("variable") or "") if isinstance(primary_recut, dict) else ""
        if actual_var != str(expect["recut_variable"]):
            mismatches.append(f"expected recut variable `{expect['recut_variable']}`, got `{actual_var}`")
    if "recut_keep_body" in expect:
        actual_keep = primary_recut.get("keep_body") if isinstance(primary_recut, dict) else None
        if actual_keep is not bool(expect["recut_keep_body"]):
            mismatches.append(f"expected recut keep_body={expect['recut_keep_body']}, got {actual_keep}")

    return len(mismatches) == 0, {"diagnoses": diagnoses, "recut_proposal": recut_proposal, "raw": raw}, mismatches


def _eval_script_lint(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import data as core_data  # lazy import
    from tools import script_bench  # lazy import

    profile_name = case_input.get("profile")
    profile_doc: dict[str, Any] | None = None
    if profile_name:
        loader = getattr(script_bench, "load_script_profile", None)
        if callable(loader):
            profile_doc = loader(str(profile_name))
        else:
            profile_doc = core_data.script_profile(str(profile_name))
        if not isinstance(profile_doc, dict) or not profile_doc:
            return False, {"profile": profile_name}, [f"script profile `{profile_name}` could not be loaded"]

    fn = script_bench.lint_script
    sig = inspect.signature(fn)
    params = sig.parameters
    script_obj = dict(case_input.get("script_obj") or {})

    call_data: dict[str, Any] = {"script_obj": script_obj}
    if profile_doc is not None:
        prof_param = params.get("profile")
        if prof_param is not None:
            ann = str(prof_param.annotation or "")
            if ann == "str" or (ann.startswith("str") and "dict" not in ann):
                call_data["profile"] = str(profile_name)
            else:
                call_data["profile"] = profile_doc
        elif "word_range" in params and isinstance(profile_doc.get("word_range"), list) and len(profile_doc["word_range"]) == 2:
            call_data["word_range"] = (int(profile_doc["word_range"][0]), int(profile_doc["word_range"][1]))

    if case_input.get("language"):
        call_data["language"] = str(case_input["language"])
    if case_input.get("dialect"):
        call_data["dialect"] = str(case_input["dialect"])
    if case_input.get("reference_transcript"):
        call_data["reference_transcript"] = str(case_input["reference_transcript"])

    raw = _call_adaptive(
        fn,
        call_data,
        {
            "script_obj": ("script_obj", "candidate", "payload", "doc"),
            "profile": ("profile", "script_profile", "profile_doc"),
            "word_range": ("word_range",),
            "language": ("language", "lang"),
            "dialect": ("dialect",),
            "reference_transcript": ("reference_transcript", "reference_text", "ref_transcript", "reference"),
        },
        positional_fallback=("script_obj",),
    )

    ok_val = bool(raw.get("ok")) if isinstance(raw, dict) else bool(raw)
    lint_score = raw.get("lint_score") if isinstance(raw, dict) else None
    issues = _extract_issue_strings(raw)
    codes = _extract_codes(raw)
    searchable = [*issues, *codes]

    mismatches: list[str] = []
    if "ok" in expect and ok_val is not bool(expect["ok"]):
        mismatches.append(f"expected ok={expect['ok']}, got {ok_val} (issues={issues})")
    if "min_lint_score" in expect and lint_score is not None and float(lint_score) < float(expect["min_lint_score"]):
        mismatches.append(f"expected lint_score >= {expect['min_lint_score']}, got {lint_score}")
    if "max_lint_score" in expect and lint_score is not None and float(lint_score) > float(expect["max_lint_score"]):
        mismatches.append(f"expected lint_score <= {expect['max_lint_score']}, got {lint_score}")

    for pat in expect.get("must_contain_issue_patterns") or ():
        if not any(re.search(pat, entry, re.I) for entry in searchable):
            mismatches.append(f"expected issue matching `{pat}` in {searchable}")

    for pat in expect.get("must_not_contain_issue_patterns") or ():
        if any(re.search(pat, entry, re.I) for entry in searchable):
            mismatches.append(f"unexpected issue matching `{pat}` in {searchable}")

    for req_code in expect.get("must_contain_codes") or ():
        if req_code not in codes:
            mismatches.append(f"expected code `{req_code}` in {codes}")

    return len(mismatches) == 0, {
        "ok": ok_val,
        "lint_score": lint_score,
        "issues": issues,
        "codes": codes,
        "profile": profile_name,
        "raw": raw,
    }, mismatches


def _eval_social_copy_lint(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import data as core_data, social_copy as core_social_copy  # lazy import

    variant = dict(case_input.get("variant") or {})
    ch_name = str(variant.get("channel") or "")
    ch_doc = core_data.channel(ch_name) or {"platform": ch_name, "post": {}}
    valid_panels = set(case_input["valid_panel_ids"]) if case_input.get("valid_panel_ids") is not None else None
    errors, warnings, preview = core_social_copy.lint_variant(
        variant,
        channel_doc=ch_doc,
        language=str(case_input.get("language") or "en"),
        dialect=str(case_input.get("dialect") or ""),
        valid_panel_ids=valid_panels,
    )
    ok_val = len(errors) == 0
    codes: list[str] = []
    for entry in (*errors, *warnings):
        if isinstance(entry, dict):
            code = str(entry.get("code") or entry.get("rule") or "").strip()
            if code and code not in codes:
                codes.append(code)

    mismatches: list[str] = []
    if "ok" in expect and ok_val is not bool(expect["ok"]):
        mismatches.append(f"expected ok={expect['ok']}, got {ok_val} (errors={errors}, warnings={warnings})")
    if "exact_codes" in expect:
        want = sorted(str(c) for c in (expect["exact_codes"] or ()))
        if sorted(codes) != want:
            mismatches.append(f"expected exact_codes={want}, got {sorted(codes)}")
    for req_code in expect.get("must_contain_codes") or ():
        if req_code not in codes:
            mismatches.append(f"expected code `{req_code}` in {codes}")
    for ban_code in expect.get("must_not_contain_codes") or ():
        if ban_code in codes:
            mismatches.append(f"unexpected code `{ban_code}` in {codes}")

    return len(mismatches) == 0, {
        "ok": ok_val,
        "codes": codes,
        "errors": errors,
        "warnings": warnings,
        "preview": preview,
    }, mismatches


_SKILLS_FOLDER_NAME = "skills"
_RETIRED_MODEL_RE = re.compile(r"\bveo[- ]?3\.1\b", re.I)


def _eval_seam_gate(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    from core import seam_gate

    if "html" in case_input:
        res = seam_gate.lint_html_scene(str(case_input.get("html") or ""), scene_id=str(case_input.get("scene_id") or "scene"))
    else:
        res = seam_gate.lint_timeline_seams(dict(case_input.get("timeline") or {}))
    codes = sorted({str(it["code"]) for it in (res.get("issues") or ()) if isinstance(it, dict) and it.get("code")})
    ok_val = bool(res.get("ok"))
    mismatches: list[str] = []
    if "ok" in expect and ok_val is not bool(expect["ok"]):
        mismatches.append(f"expected ok={expect['ok']}, got {ok_val} (codes={codes})")
    if "exact_codes" in expect:
        want = sorted(str(c) for c in (expect["exact_codes"] or ()))
        if codes != want:
            mismatches.append(f"expected exact_codes={want}, got {codes}")
    for req_code in expect.get("must_contain_codes") or ():
        if req_code not in codes:
            mismatches.append(f"expected code `{req_code}` in {codes}")
    for ban_code in expect.get("must_not_contain_codes") or ():
        if ban_code in codes:
            mismatches.append(f"unexpected code `{ban_code}` in {codes}")
    return len(mismatches) == 0, {"ok": ok_val, "codes": codes, "issues": res.get("issues") or []}, mismatches


def _eval_clone_virality_gate(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    factors = [f for f in (case_input.get("why_it_went_viral") or ()) if isinstance(f, dict)]
    stays = [str(s).strip() for s in (case_input.get("stays_behind") or ()) if str(s).strip()]
    drivers = [f for f in factors if str(f.get("verdict") or "").strip().upper() == "DRIVER"]
    confounds = [f for f in factors if str(f.get("verdict") or "").strip().upper() == "CONFOUND"]
    has_confound_warning = len(confounds) > 0 and (len(drivers) == 0 or len(confounds) >= len(drivers))
    stays_ok = len(stays) > 0
    if has_confound_warning:
        decision = "warn_confound"
    elif drivers and stays_ok:
        decision = "clone_ready"
    else:
        decision = "insufficient_evidence"
    mismatches: list[str] = []
    if "decision" in expect and decision != expect["decision"]:
        mismatches.append(f"expected decision={expect['decision']!r}, got {decision!r}")
    if "has_confound_warning" in expect and has_confound_warning is not bool(expect["has_confound_warning"]):
        mismatches.append(f"expected has_confound_warning={expect['has_confound_warning']}, got {has_confound_warning}")
    if "stays_behind_enforced" in expect and stays_ok is not bool(expect["stays_behind_enforced"]):
        mismatches.append(f"expected stays_behind_enforced={expect['stays_behind_enforced']}, got {stays_ok}")
    return len(mismatches) == 0, {
        "decision": decision,
        "drivers": len(drivers),
        "confounds": len(confounds),
        "has_confound_warning": has_confound_warning,
        "stays_behind_enforced": stays_ok,
    }, mismatches


def _eval_skill_contract(case_input: dict[str, Any], expect: dict[str, Any]) -> tuple[bool, dict[str, Any], list[str]]:
    skill = str(case_input.get("skill") or "").strip()
    ref_name = str(case_input.get("reference") or "").strip()
    base = ROOT / "plugins" / "openclips" / _SKILLS_FOLDER_NAME / skill
    target = (base / "references" / ref_name) if ref_name else (base / "SKILL.md")
    exists = target.is_file()
    text = target.read_text(encoding="utf-8") if exists else ""
    retired_hits = [
        line.strip()
        for line in text.splitlines()
        if _RETIRED_MODEL_RE.search(line)
        and not any(tok in line.lower() for tok in ("never", "ban", "retired", "do not"))
    ]
    two_dec_money = bool(re.search(r"\$(?:[0-9]+\.[0-9]{2}|X\.XX)", text))
    mismatches: list[str] = []
    if "exists" in expect and exists is not bool(expect["exists"]):
        mismatches.append(f"expected exists={expect['exists']}, got {exists} ({target.name})")
    for needle in expect.get("must_contain") or ():
        if str(needle).lower() not in text.lower():
            mismatches.append(f"expected substring `{needle}` in {target.name}")
    for banned in expect.get("must_not_contain") or ():
        if str(banned).lower() in text.lower():
            mismatches.append(f"forbidden substring `{banned}` found in {target.name}")
    if expect.get("zero_retired_models") and retired_hits:
        mismatches.append(f"found retired model mention outside prohibition: {retired_hits[:2]}")
    if expect.get("money_gate_two_decimals") and not two_dec_money:
        mismatches.append(f"expected two-decimal `$X.XX` Money Gate format in {target.name}")
    return len(mismatches) == 0, {
        "exists": exists,
        "retired_hits": len(retired_hits),
        "money_gate_two_decimals": two_dec_money,
    }, mismatches


EVALUATOR_DISPATCH: dict[str, Callable[[dict[str, Any], dict[str, Any]], tuple[bool, dict[str, Any], list[str]]]] = {
    "hook_lint": _eval_hook_lint,
    "hook_rubric": _eval_hook_rubric,
    "copy_overlap": _eval_copy_overlap,
    "trend_gate": _eval_trend_gate,
    "script_lint": _eval_script_lint,
    "guide_check": _eval_guide_check,
    "perf_diagnose": _eval_perf_diagnose,
    "social_copy_lint": _eval_social_copy_lint,
    "seam_gate": _eval_seam_gate,
    "clone_virality_gate": _eval_clone_virality_gate,
    "skill_contract": _eval_skill_contract,
}


# --- Suite & aggregate runners --------------------------------------------------------------------


def run_case(case: dict[str, Any]) -> dict[str, Any]:
    """Run one declarative eval case and return a structured result record."""
    cid = str(case.get("id") or "unknown")
    evaluator = str(case.get("evaluator") or "")
    description = str(case.get("description") or "")
    handler = EVALUATOR_DISPATCH.get(evaluator)
    if handler is None:
        return {
            "id": cid,
            "evaluator": evaluator,
            "description": description,
            "passed": False,
            "mismatches": [f"unsupported evaluator `{evaluator}`"],
            "error": f"unsupported evaluator `{evaluator}`",
            "details": {},
        }
    try:
        passed, details, mismatches = handler(dict(case.get("input") or {}), dict(case.get("expect") or {}))
        return {
            "id": cid,
            "evaluator": evaluator,
            "description": description,
            "passed": bool(passed),
            "mismatches": mismatches,
            "error": None,
            "details": details,
        }
    except Exception as exc:  # noqa: BLE001 - capture missing module or runtime error cleanly per case
        err_msg = f"{type(exc).__name__}: {exc}"
        return {
            "id": cid,
            "evaluator": evaluator,
            "description": description,
            "passed": False,
            "mismatches": [err_msg],
            "error": err_msg,
            "details": {},
        }


def run_suite(path: Path, *, llm_judge: bool = False) -> dict[str, Any]:
    """Load, schema-validate, and execute one declarative eval suite JSON file."""
    rel = _safe_rel_path(path)
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "suite": path.stem,
            "description": "",
            "path": rel,
            "version": 0,
            "total": 0,
            "passed": 0,
            "failed": 1,
            "pass_rate": 0.0,
            "ok": False,
            "schema_errors": [f"{rel}: failed to read JSON ({exc})"],
            "cases": [],
        }

    schema_errors = validate_suite_doc(doc, source=rel)
    if schema_errors:
        return {
            "suite": str(doc.get("suite") or path.stem) if isinstance(doc, dict) else path.stem,
            "description": str(doc.get("description") or "") if isinstance(doc, dict) else "",
            "path": rel,
            "version": int(doc.get("version") or 0) if isinstance(doc, dict) and isinstance(doc.get("version"), int) else 0,
            "total": 0,
            "passed": 0,
            "failed": len(schema_errors),
            "pass_rate": 0.0,
            "ok": False,
            "schema_errors": schema_errors,
            "cases": [],
        }

    results = [run_case(case) for case in doc["cases"]]
    passed = sum(1 for r in results if r["passed"])
    failed = len(results) - passed
    total = len(results)
    suite_report: dict[str, Any] = {
        "suite": doc["suite"],
        "description": doc["description"],
        "path": rel,
        "version": doc["version"],
        "total": total,
        "passed": passed,
        "failed": failed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "ok": total > 0 and failed == 0,
        "schema_errors": [],
        "cases": results,
    }
    if llm_judge:
        suite_report["llm_judge"] = {
            "enabled": True,
            "status": "advisory_offline_only",
            "note": (
                "Deterministic offline evaluation completed at $0. Optional LLM-judge grading is "
                "explicitly opt-in and does not invoke paid network providers automatically."
            ),
        }
    return suite_report


def _default_evals_dir() -> Path:
    try:
        from core import data as core_data
        return core_data.packs_dir() / "evals"
    except Exception:  # noqa: BLE001
        return ROOT / "packs" / "evals"


def _matches_suite_filter(path: Path, doc_suite: str | None, suite_filter: str) -> bool:
    needle = suite_filter.strip().lower()
    candidates = {
        path.stem.lower(),
        path.stem.removesuffix("_evals").lower(),
    }
    if doc_suite:
        candidates.add(doc_suite.strip().lower())
    return needle in candidates


def run_all_evals(
    evals_dir: Path | None = None,
    *,
    suite_filter: str | None = None,
    llm_judge: bool = False,
) -> dict[str, Any]:
    """Discover and run all `*.json` suites in `packs/evals/` (or a filtered suite)."""
    folder = Path(evals_dir) if evals_dir is not None else _default_evals_dir()
    files = sorted(folder.glob("*.json")) if folder.is_dir() else []

    selected: list[Path] = []
    if suite_filter:
        for path in files:
            doc_suite: str | None = None
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("suite"), str):
                    doc_suite = raw["suite"]
            except (OSError, json.JSONDecodeError):
                pass
            if _matches_suite_filter(path, doc_suite, suite_filter):
                selected.append(path)
    else:
        selected = files

    if not selected:
        reason = (
            f"no eval suite matching `{suite_filter}` found in `{_safe_rel_path(folder)}`"
            if suite_filter
            else f"no eval suites (*.json) found in `{_safe_rel_path(folder)}`"
        )
        return {
            "ok": False,
            "mode": "llm_judge" if llm_judge else "offline_deterministic",
            "error": reason,
            "total_suites": 0,
            "passed_suites": 0,
            "failed_suites": 0,
            "total_cases": 0,
            "passed_cases": 0,
            "failed_cases": 0,
            "pass_rate": 0.0,
            "suites": [],
        }

    suites = [run_suite(p, llm_judge=llm_judge) for p in selected]
    total_cases = sum(s["total"] for s in suites)
    passed_cases = sum(s["passed"] for s in suites)
    failed_cases = sum(s["failed"] for s in suites)
    passed_suites = sum(1 for s in suites if s["ok"])
    failed_suites = len(suites) - passed_suites

    report: dict[str, Any] = {
        "ok": failed_suites == 0 and failed_cases == 0 and total_cases > 0,
        "mode": "llm_judge" if llm_judge else "offline_deterministic",
        "total_suites": len(suites),
        "passed_suites": passed_suites,
        "failed_suites": failed_suites,
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "failed_cases": failed_cases,
        "pass_rate": round(passed_cases / total_cases, 4) if total_cases else 0.0,
        "suites": suites,
    }
    if llm_judge:
        report["llm_judge"] = {
            "enabled": True,
            "status": "advisory_offline_only",
            "note": (
                "Deterministic offline evaluation ran at $0; optional LLM-judge audits remain "
                "explicitly opt-in and never trigger surprise paid API calls."
            ),
        }
    return report


def render_markdown(report: dict[str, Any]) -> str:
    """Render an eval runner report dict into a clean GitHub-Flavored Markdown summary."""
    status = "PASS" if report.get("ok") else "FAIL"
    pass_pct = float(report.get("pass_rate") or 0.0) * 100.0
    lines = [
        "# OpenClips Pack Evals Report",
        "",
        f"- **Status:** `{status}`",
        f"- **Mode:** `{report.get('mode', 'offline_deterministic')}`",
        f"- **Suites:** `{report.get('passed_suites', 0)}/{report.get('total_suites', 0)}` passed",
        f"- **Cases:** `{report.get('passed_cases', 0)}/{report.get('total_cases', 0)}` passed (`{pass_pct:.1f}%`)",
    ]
    if report.get("error"):
        lines.append(f"- **Error:** {report['error']}")
    lines.extend([
        "",
        "## Suites",
        "",
        "| Suite | Passed | Failed | Total | Pass Rate | Status |",
        "|---|---:|---:|---:|---:|---|",
    ])
    for suite in report.get("suites") or []:
        rate = float(suite.get("pass_rate") or 0.0) * 100.0
        st = "PASS" if suite.get("ok") else "FAIL"
        lines.append(
            f"| `{suite['suite']}` | {suite['passed']} | {suite['failed']} | {suite['total']} | {rate:.1f}% | {st} |"
        )

    failures: list[tuple[str, dict[str, Any]]] = []
    schema_issues: list[tuple[str, str]] = []
    for suite in report.get("suites") or []:
        for err in suite.get("schema_errors") or []:
            schema_issues.append((suite["suite"], err))
        for case in suite.get("cases") or []:
            if not case.get("passed"):
                failures.append((suite["suite"], case))

    if schema_issues:
        lines.extend(["", "## Schema Errors", ""])
        for sname, err in schema_issues:
            lines.append(f"- **`{sname}`**: {err}")

    if failures:
        lines.extend(["", "## Failures", ""])
        for sname, case in failures:
            reasons = "; ".join(case.get("mismatches") or ([case["error"]] if case.get("error") else ["failed"]))
            lines.append(f"- **`{sname}::{case['id']}`** (`{case['evaluator']}`): {reasons}")

    lines.extend(["", "## Case Details", ""])
    for suite in report.get("suites") or []:
        lines.append(f"### `{suite['suite']}` (`{suite['path']}`)")
        if suite.get("description"):
            lines.append(f"_{suite['description']}_")
        lines.append("")
        for case in suite.get("cases") or []:
            mark = "PASS" if case.get("passed") else "FAIL"
            lines.append(f"- [{mark}] `{case['id']}` (`{case['evaluator']}`) — {case['description']}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Run declarative offline pack eval suites (`packs/evals/*.json`). Default mode is 100% offline ($0)."
    )
    ap.add_argument("--suite", default=None, help="Run only one named suite (e.g. hooks, guides, scripts)")
    ap.add_argument("--evals-dir", default=None, help="Optional directory containing *.json eval suites")
    ap.add_argument("--out-json", default=None, help="Optional path to write full JSON report")
    ap.add_argument("--out-md", default=None, help="Optional path to write Markdown report")
    ap.add_argument(
        "--llm-judge",
        action="store_true",
        help="Opt-in advisory flag for supplemental LLM-judge metadata (default is 100%% offline $0 deterministic).",
    )
    args = ap.parse_args(argv)

    evals_dir = Path(args.evals_dir) if args.evals_dir else None
    report = run_all_evals(evals_dir, suite_filter=args.suite, llm_judge=bool(args.llm_judge))

    if args.out_json:
        out_json = Path(args.out_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.out_md:
        out_md = Path(args.out_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(render_markdown(report), encoding="utf-8")

    status = "ok" if report["ok"] else "FAIL"
    print(
        f"eval_packs: {status} | suites={report['passed_suites']}/{report['total_suites']} "
        f"| cases={report['passed_cases']}/{report['total_cases']} ({report['pass_rate'] * 100:.1f}%)"
    )
    if not report["ok"]:
        if report.get("error"):
            print(f"FAIL {report['error']}")
        for suite in report.get("suites") or []:
            for err in suite.get("schema_errors") or []:
                print(f"FAIL schema [{suite['suite']}]: {err}")
            for case in suite.get("cases") or []:
                if not case.get("passed"):
                    reasons = "; ".join(case.get("mismatches") or [])
                    print(f"FAIL {suite['suite']}::{case['id']} ({case['evaluator']}): {reasons}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
