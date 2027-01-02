"""Pre-spend video hook, script craft, copy-test, dialect, and continuity linter (Level-0).

Reads every taxonomy, banned opener, AI-slop phrase, rubric gate, Frame-0 threshold, stat pattern,
and continuity field declaratively from `packs/guides/hook_rules.yaml` (`data.hook_rules()`) and
BHS ijekavian leak pairs from `packs/static/copy_rules.yaml` (`data.static_copy_rules()`).

Zero network, zero child processes, zero dynamic imports, and zero hardcoded provider, model,
style, format, sheet, size, layout, or font names.
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Any

from core import accounts, anchors, data, files, memory, prompt, static_compose
from core.answer import Refused
from core.workspace import Workspace

_TYPO_TRANS = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u00a0": " ",
})
_STRESS_MARK_RE = re.compile(r"\*([^*\n]+)\*")
_FIRST_SENTENCE_SPLIT_RE = re.compile(r"(?:(?<!\d)\.(?!\d)|[!?]+)(?:\s+|$)|\n+")
_WORD_RE = re.compile(r"\d+(?:[.,]\d+)*[^\W\d_]*|[^\W_]+(?:['’-][^\W_]+)*", re.UNICODE)
_TOKEN_RE = re.compile(r"[^\W_]+(?:'[^\W_]+)?", re.UNICODE)
_LEADING_PUNCT_RE = re.compile(r"^[\s.,;:!?\"'«»„“”()\[\]—–-]+")
_NUM_CORE_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _normalize_text(text: str | None) -> str:
    """NFC-normalize, unwrap `*stress*` markers, fold typographic quotes/dashes, lowercase, collapse spaces."""
    raw = _STRESS_MARK_RE.sub(r"\1", str(text or ""))
    clean = unicodedata.normalize("NFC", raw).translate(_TYPO_TRANS).strip().lower()
    return re.sub(r"\s+", " ", clean)


def _norm_tokens(text: str | None) -> list[str]:
    """Extract lowercase Unicode word tokens (preserving contractions and diacritics)."""
    return _TOKEN_RE.findall(_normalize_text(text))


def _words_of(text: str | None) -> list[str]:
    """Count human words in a hook or on-screen line (keeping numbers like `3.5x` as one word)."""
    raw = _STRESS_MARK_RE.sub(r"\1", str(text or ""))
    clean = unicodedata.normalize("NFC", raw).translate(_TYPO_TRANS).strip()
    return _WORD_RE.findall(clean)


def _first_sentence(text: str | None) -> str:
    """Extract the opening sentence (or opening line) from spoken script text."""
    raw = str(text or "").strip()
    if not raw:
        return ""
    return _FIRST_SENTENCE_SPLIT_RE.split(raw, maxsplit=1)[0].strip()


def _flatten_phrase_groups(block: Any) -> list[str]:
    """Flatten a dict of language -> list[str] (or flat list[str]) into deduplicated strings."""
    out: list[str] = []
    if isinstance(block, dict):
        for group in block.values():
            if isinstance(group, (list, tuple)):
                out.extend(str(item).strip() for item in group if isinstance(item, str) and item.strip())
    elif isinstance(block, (list, tuple)):
        out.extend(str(item).strip() for item in block if isinstance(item, str) and item.strip())
    return list(dict.fromkeys(out))


def check_copy_overlap(text: str, reference_transcript: str, *, min_words: int = 4) -> list[str]:
    """Find consecutive word spans of length >= `min_words` copied from `reference_transcript`.

    Normalizes Unicode, punctuation, and case before comparing n-grams, returning maximal
    overlapping phrases in order of appearance.
    """
    if not text or not reference_transcript or min_words < 1:
        return []
    t_tokens = _norm_tokens(text)
    r_tokens = _norm_tokens(reference_transcript)
    if len(t_tokens) < min_words or len(r_tokens) < min_words:
        return []

    ref_positions: dict[tuple[str, ...], list[int]] = {}
    for j in range(len(r_tokens) - min_words + 1):
        gram = tuple(r_tokens[j : j + min_words])
        ref_positions.setdefault(gram, []).append(j)

    spans: list[tuple[int, int]] = []
    for i in range(len(t_tokens) - min_words + 1):
        gram = tuple(t_tokens[i : i + min_words])
        starts = ref_positions.get(gram)
        if not starts:
            continue
        best_len = min_words
        for j in starts:
            cur = min_words
            while i + cur < len(t_tokens) and j + cur < len(r_tokens) and t_tokens[i + cur] == r_tokens[j + cur]:
                cur += 1
            if cur > best_len:
                best_len = cur
        end = i + best_len
        if spans and end <= spans[-1][1]:
            continue
        spans.append((i, end))

    phrases = [" ".join(t_tokens[start:end]) for start, end in spans]
    return list(dict.fromkeys(phrases))


def evaluate_hook_rubric(rubric: dict) -> dict:
    """Evaluate a 6-axis hook rubric (0..2 per axis) enforcing Truth and Pull hard gates."""
    rules = data.hook_rules()
    axes = [str(a) for a in (rules.get("rubric_axes") or ("gap", "specificity", "truth", "fit", "voice", "pull"))]
    hard_gates = [str(g) for g in (rules.get("hard_gates") or ("truth", "pull"))]
    hard_gate_min = int(rules.get("hard_gate_min", 1))
    scale = rules.get("rubric_scale") if isinstance(rules.get("rubric_scale"), dict) else {}
    max_per_axis = int(scale.get("max", 2))
    min_per_axis = int(scale.get("min", 0))

    raw_map: dict[str, Any] = {}
    if isinstance(rubric, dict):
        for k, v in rubric.items():
            if isinstance(k, str):
                raw_map[k.strip().lower()] = v

    scores: dict[str, int] = {}
    missing_axes: list[str] = []
    total = 0
    for axis in axes:
        val = raw_map.get(axis.lower())
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            missing_axes.append(axis)
            continue
        numeric = int(round(float(val)))
        scores[axis] = numeric
        total += max(min_per_axis, min(max_per_axis, numeric))

    failed_gates: list[str] = []
    for gate in hard_gates:
        if gate not in scores or scores[gate] < hard_gate_min:
            failed_gates.append(gate)

    passed = (not failed_gates) and (not missing_axes)
    return {
        "passed": passed,
        "total": total,
        "max": len(axes) * max_per_axis,
        "failed_gates": failed_gates,
        "missing_axes": missing_axes,
    }


def _stat_key(claim: str, rules: dict) -> tuple[str, str]:
    """Compare magnitudes AND units. A fact about a head count cannot back a percentage."""
    clean = _normalize_text(claim)
    num = _NUM_CORE_RE.search(clean)
    if not num:
        return "", clean
    unit = (clean[:num.start()] + clean[num.end():]).strip()
    for canonical, aliases in rules.get("stat_units", {}).items():
        if unit in aliases:
            unit = canonical
            break
    return num.group().replace(",", "."), unit


def _find_ai_slop(text: str, rules: dict) -> list[str]:
    """Return banned EN + BHS AI-slop phrases matched in `text`."""
    norm = _normalize_text(text)
    if not norm:
        return []
    matched: list[str] = []
    for phrase in _flatten_phrase_groups(rules.get("banned_ai_phrases")):
        p_norm = _normalize_text(phrase)
        if p_norm and re.search(rf"(?<!\w){re.escape(p_norm)}(?!\w)", norm, re.UNICODE):
            matched.append(phrase)
    return matched


def _find_unsourced_stats(text: str, verified_facts: str, rules: dict) -> list[str]:
    """Return strong numeric/stat claims in `text` not grounded in `verified_facts`."""
    stat_pat = str(rules.get("unsourced_stat_pattern") or "").strip()
    if not stat_pat or not text:
        return []
    try:
        compiled = re.compile(stat_pat, re.IGNORECASE | re.UNICODE)
    except re.error:
        return []
    unsourced: list[str] = []
    seen_claims: set[str] = set()
    supported = {_stat_key(m.group(), rules) for m in compiled.finditer(str(verified_facts or ""))}
    for match in compiled.finditer(text):
        claim = match.group(0).strip()
        key = claim.lower()
        if key in seen_claims:
            continue
        seen_claims.add(key)
        if _stat_key(claim, rules) not in supported:
            unsourced.append(claim)
    return unsourced


def _first_person_use(text: str, rules: dict) -> list[str]:
    """The sentences in which a speaker says that they use a product or what it did for them. A question
    about it is no claim."""
    patterns = [p for group in ((rules.get("testimony") or {}).get("first_person") or {}).values() for p in group]
    sentences = re.split(r"(?<=[.!?…])\s+|\n+", _STRESS_MARK_RE.sub(r"\1", str(text or "")))
    return [s.strip() for s in sentences
            if s.strip() and not s.strip().endswith("?") and any(re.search(p, _normalize_text(s)) for p in patterns)]


def _strings(value: Any) -> list[str]:
    """Every text inside a plan, wherever it stands."""
    if isinstance(value, str):
        return [value]
    inner = value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else ()
    return [text for one in inner for text in _strings(one)]


def _asks_for_a_real_person(ws: Workspace, plan: dict, board: dict, more: str, rules: dict) -> str | None:
    """The word that makes the product of a plan a supplement, a health or a beauty one, or None. It is
    looked for in the plan, in the Cast that the plan binds, and in what the Account says."""
    items = [item for item in plan.get("items") or () if isinstance(item, dict)]
    bound = {str(asset) for item in items for asset in (item.get("assets") or ())} | {str(item.get("asset") or "") for item in items}
    cast = [files.asset(ws, board["id"], asset) for asset in sorted(bound)
            if board.get("id") and re.fullmatch(files.ASSET_ID, asset)]
    words = _normalize_text(" ".join([*_strings(plan), more,
                                      *(str(asset.get(key) or "") for asset in cast if asset for key in files.WORDS)]))
    for pattern in ((rules.get("testimony") or {}).get("products") or {}).values():
        if found := re.search(pattern, words):
            return found.group(0)
    return None


def _testimony_warnings(ws: Workspace, plan: dict, board: dict, brief: dict, more: str, lines: list[tuple[str, str]],
                        rules: dict) -> list[str]:
    """Name each line in which a made-up speaker claims personal use or results of a supplement, a
    health or a beauty product. A real person's own words, with a yes to use them, are recorded in
    `brief.real_testimonial`."""
    if str(brief.get("real_testimonial") or "").strip():
        return []
    said: dict[str, str] = {}
    for label, text in lines:
        for sentence in _first_person_use(text, rules):
            said.setdefault(_normalize_text(sentence), f'"{sentence}" ({label})')
    product = _asks_for_a_real_person(ws, plan, board, more, rules) if said else None
    if not product:
        return []
    return [f"[made_up_testimony] This is about a health or beauty product (`{product}`), and the script claims personal use or results: "
            f"{'; '.join(list(said.values())[:4])}. No real person said it, so it is an invented testimonial, which advertising rules "
            "forbid. Say what the product is, what its label says and how it is taken. When these are a real customer's own words and "
            "they said yes to their use, record who and what they agreed to in `brief.real_testimonial`."]


def lint_video_hook(
    text: str,
    *,
    on_screen_text: str = "",
    language: str = "en",
    dialect: str = "",
    max_words: int | None = None,
    preferred_kinds: list[str] | tuple[str, ...] = (),
    hook_kind: str = "",
    reference_transcript: str = "",
    verified_facts: str = "",
) -> list[dict]:
    """Run declarative pre-spend hook & script craft checks on spoken text and Frame-0 on-screen copy."""
    rules = data.hook_rules()
    frame0 = rules.get("frame0") if isinstance(rules.get("frame0"), dict) else {}
    copy_cfg = rules.get("copy_test") if isinstance(rules.get("copy_test"), dict) else {}
    findings: list[dict] = []

    raw_text = str(text or "").strip()
    raw_screen = str(on_screen_text or "").strip()
    first = _first_sentence(raw_text)
    first_words = _words_of(first)

    # 1. Opening sentence word-count ceiling (manner.yaml hooks.max_words or declarative default).
    effective_max = (
        max_words
        if isinstance(max_words, int) and not isinstance(max_words, bool) and max_words > 0
        else int(frame0.get("max_spoken_hook_words") or 16)
    )
    if first_words and len(first_words) > effective_max:
        findings.append({
            "code": "hook_word_limit",
            "severity": "warning",
            "message": (
                f"Opening hook sentence has {len(first_words)} words (limit {effective_max}). "
                "Tighten the first spoken line so tension lands inside Frame-0."
            ),
        })

    # 2. Board Manner preferred hook-kind match.
    clean_preferred = [str(k).strip() for k in (preferred_kinds or ()) if isinstance(k, str) and k.strip()]
    clean_kind = str(hook_kind or "").strip()
    if clean_kind and clean_preferred:
        norm_allowed = {k.lower().replace("_", "-") for k in clean_preferred}
        if clean_kind.lower().replace("_", "-") not in norm_allowed:
            findings.append({
                "code": "hook_kind_mismatch",
                "severity": "warning",
                "message": (
                    f"Hook kind `{clean_kind}` is outside this Board's preferred kinds "
                    f"({', '.join(clean_preferred)})."
                ),
            })

    # 3. Banned EN + BHS openers on first sentence.
    if first:
        first_norm = _LEADING_PUNCT_RE.sub("", _normalize_text(first))
        for opener in _flatten_phrase_groups(rules.get("banned_openers")):
            op_norm = _normalize_text(opener)
            if not op_norm:
                continue
            if re.match(rf"^{re.escape(op_norm)}(?!\w)", first_norm, re.UNICODE):
                findings.append({
                    "code": "hook_banned_opener",
                    "severity": "warning",
                    "message": (
                        f"Opening line starts with banned generic opener `{opener}`. "
                        "Cut the throat-clearing and open directly on tension, stakes, or proof."
                    ),
                })
                break

    # 4. Banned EN + BHS AI-slop phrases across spoken hook and Frame-0 text.
    combined_raw = "\n".join(part for part in (raw_text, raw_screen) if part)
    if combined_raw:
        matched_slop = _find_ai_slop(combined_raw, rules)
        if matched_slop:
            listed = ", ".join(f"`{p}`" for p in matched_slop[:4])
            findings.append({
                "code": "hook_ai_slop",
                "severity": "warning",
                "message": f"Hook/script contains cliché AI phrasing ({listed}). Rewrite in concrete, natural speech.",
                "phrases": matched_slop,
            })

    # 5. BHS ijekavian dialect leak check (reusing declarative `bhs_ekavian_leaks` from copy_rules.yaml).
    if str(dialect or "").strip().lower() == "ijekavian" and combined_raw:
        leaks = static_compose.check_dialect_ijekavian(combined_raw)
        if leaks:
            pairs = ", ".join(f"`{item['found']}` -> `{item['expected']}`" for item in leaks[:8])
            findings.append({
                "code": "hook_bhs_ijekavian_leak",
                "severity": "warning",
                "message": f"Ijekavian dialect leak(s) in hook/copy: {pairs}. Keep speech and overlays strictly ijekavian.",
                "leaks": leaks,
            })

    # 6. Frame-0 on-screen word limit.
    max_screen_words = int(frame0.get("max_on_screen_words") or 6)
    if raw_screen:
        screen_words = _words_of(raw_screen)
        if len(screen_words) > max_screen_words:
            findings.append({
                "code": "frame0_text_long",
                "severity": "warning",
                "message": (
                    f"Frame-0 on-screen text has {len(screen_words)} words (max {max_screen_words}). "
                    f"Keep the opening text overlay to <= {max_screen_words} punchy words."
                ),
            })

    # 7. Frame-0 3-channel rule: on-screen text should add contrast/proof, not verbatim-mirror spoken opener.
    max_overlap_ratio = float(frame0.get("max_overlap_ratio", 0.70))
    if raw_screen and first:
        os_tokens = _norm_tokens(raw_screen)
        sp_set = set(_norm_tokens(first))
        if os_tokens and sp_set:
            overlap_ratio = sum(1 for tok in os_tokens if tok in sp_set) / len(os_tokens)
            if overlap_ratio >= max_overlap_ratio:
                pct = int(round(overlap_ratio * 100))
                findings.append({
                    "code": "frame0_verbatim_duplicate",
                    "severity": "warning",
                    "message": (
                        f"Frame-0 on-screen text verbatim-duplicates {pct}% of the spoken opener. "
                        "Use the 3-channel rule: let on-screen text add visual contrast, stakes, or proof."
                    ),
                })

    # 8. Copy-test guard: 4+ consecutive words overlapping with reference transcript.
    min_overlap = int(copy_cfg.get("min_overlap_words") or 4)
    if raw_text and str(reference_transcript or "").strip():
        overlaps = check_copy_overlap(raw_text, str(reference_transcript), min_words=min_overlap)
        if overlaps:
            quoted = ", ".join(f'"{phrase}"' for phrase in overlaps[:3])
            findings.append({
                "code": "reference_copy_overlap",
                "severity": "error",
                "message": (
                    f"Copy-test failed: script copies {min_overlap}+ consecutive words from the reference "
                    f"transcript ({quoted}). Rewrite completely in the Account's own words."
                ),
                "overlaps": overlaps,
            })

    # 9. FACTS guard: strong numeric claims must appear in `verified_facts`.
    if combined_raw:
        unsourced = _find_unsourced_stats(combined_raw, str(verified_facts or ""), rules)
        if unsourced:
            listed = ", ".join(f"`{c}`" for c in unsourced[:5])
            findings.append({
                "code": "unsourced_numeric_claim",
                "severity": "warning",
                "message": (
                    f"Numeric claim(s) {listed} are not grounded in `verified_facts`. "
                    "Verify against real Account facts or remove unverified statistics."
                ),
                "claims": unsourced,
            })

    return findings


def _resolve_account(ws: Workspace) -> dict | None:
    if not ws.account_id:
        return None
    try:
        return accounts.get(ws.top, ws.account_id)
    except (Refused, OSError, ValueError):
        return None


def _first_beat(edit: dict) -> dict | None:
    beats = edit.get("beats")
    if isinstance(beats, list) and beats and isinstance(beats[0], dict):
        return beats[0]
    chapters = edit.get("chapters")
    if isinstance(chapters, list):
        for ch in chapters:
            if isinstance(ch, dict):
                ch_beats = ch.get("beats")
                if isinstance(ch_beats, list) and ch_beats and isinstance(ch_beats[0], dict):
                    return ch_beats[0]
    return None


def _all_beats(edit: dict) -> list[tuple[str, dict]]:
    found: list[tuple[str, dict]] = []
    if isinstance(edit.get("beats"), list):
        for idx, beat in enumerate(edit["beats"]):
            if isinstance(beat, dict):
                found.append((f"edit.beats[{idx}]", beat))
    if isinstance(edit.get("chapters"), list):
        for c_idx, ch in enumerate(edit["chapters"]):
            if isinstance(ch, dict) and isinstance(ch.get("beats"), list):
                for b_idx, beat in enumerate(ch["beats"]):
                    if isinstance(beat, dict):
                        found.append((f"edit.chapters[{c_idx}].beats[{b_idx}]", beat))
    return found


def _facts_text(raw: Any) -> str:
    if isinstance(raw, str):
        return raw.strip()
    if isinstance(raw, (list, tuple)):
        return "\n".join(str(x).strip() for x in raw if isinstance(x, str) and x.strip())
    return ""


def _validate_brief(brief: dict, plan_kind: str, rules: dict) -> list[str]:
    """Validate optional `plan.brief` fields against declarative hook_rules.yaml."""
    warnings: list[str] = []

    goals = [str(g) for g in (rules.get("goals") or ())]
    if "goal" in brief and brief["goal"] is not None:
        val = str(brief["goal"]).strip()
        if goals and val not in goals:
            warnings.append(
                f"[brief_goal_invalid] `brief.goal` `{val}` is not one of the allowed goals ({', '.join(goals)})."
            )

    stages = [str(s) for s in (rules.get("awareness_stages") or ())]
    if "awareness_stage" in brief and brief["awareness_stage"] is not None:
        val = str(brief["awareness_stage"]).strip()
        if stages and val not in stages:
            warnings.append(
                f"[brief_awareness_stage_invalid] `brief.awareness_stage` `{val}` is not one of the "
                f"allowed awareness stages ({', '.join(stages)})."
            )

    formulas = [str(f) for f in (rules.get("formulas") or ())]
    if "formula" in brief and brief["formula"] is not None:
        val = str(brief["formula"]).strip()
        if formulas and val not in formulas:
            warnings.append(
                f"[brief_formula_invalid] `brief.formula` `{val}` is not one of the allowed formulas ({', '.join(formulas)})."
            )

    mechanisms = [str(m) for m in (rules.get("hook_mechanisms") or ())]
    if "hook_mechanism" in brief and brief["hook_mechanism"] is not None:
        val = str(brief["hook_mechanism"]).strip()
        if mechanisms and val not in mechanisms:
            warnings.append(
                f"[brief_hook_mechanism_invalid] `brief.hook_mechanism` `{val}` is not one of the "
                f"declarative hook mechanisms ({', '.join(mechanisms)})."
            )

    triggers = [str(t) for t in (rules.get("share_triggers") or ())]
    if triggers:
        for trig_key in ("share_trigger", "share_triggers"):
            if trig_key not in brief or brief[trig_key] is None:
                continue
            raw_trig = brief[trig_key]
            if isinstance(raw_trig, list):
                vals = [str(x).strip() for x in raw_trig]
                bad = [v for v in vals if not v or v not in triggers]
            elif trig_key == "share_triggers":
                if isinstance(raw_trig, str):
                    val = raw_trig.strip()
                    bad = [val] if (not val or val not in triggers) else []
                else:
                    bad = [str(raw_trig)]
            else:
                val = str(raw_trig).strip()
                bad = [val] if val not in triggers else []
            if bad:
                warnings.append(
                    f"[brief_share_trigger_invalid] `brief.{trig_key}` has unknown value(s) "
                    f"{', '.join(f'`{b}`' for b in bad)}; allowed: {', '.join(triggers)}."
                )

    if "hook_rubric" in brief and brief["hook_rubric"] is not None:
        res = evaluate_hook_rubric(brief["hook_rubric"])
        if res["failed_gates"]:
            warnings.append(
                f"[brief_hook_rubric_gate_failed] Hook rubric failed hard gate(s): "
                f"{', '.join(res['failed_gates'])} (score {res['total']}/{res['max']}). "
                "Revise the hook until both `truth` and `pull` score >= 1."
            )
        elif res["missing_axes"]:
            warnings.append(
                f"[brief_hook_rubric_incomplete] Hook rubric is missing axis score(s): "
                f"{', '.join(res['missing_axes'])} (score {res['total']}/{res['max']})."
            )

    if "staged_openers" in brief and brief["staged_openers"] is not None:
        openers = brief["staged_openers"]
        if not isinstance(openers, list) or len(openers) < 3:
            count = len(openers) if isinstance(openers, list) else 0
            warnings.append(
                f"[brief_staged_openers_few] `brief.staged_openers` has {count} option(s); "
                "stage at least 3 distinct opener candidates (each with `visual` and `spoken`) before choosing."
            )
        if isinstance(openers, list):
            seen: dict[tuple[str, str], int] = {}
            for idx, opener in enumerate(openers):
                if not isinstance(opener, dict):
                    warnings.append(
                        f"[brief_staged_opener_shape] `brief.staged_openers[{idx}]` must be an object with `visual` and `spoken`."
                    )
                    continue
                missing = [k for k in ("visual", "spoken") if not str(opener.get(k) or "").strip()]
                if missing:
                    warnings.append(
                        f"[brief_staged_opener_fields] `brief.staged_openers[{idx}]` is missing "
                        f"{', '.join(f'`{m}`' for m in missing)}."
                    )
                for field in ("visual", "spoken"):
                    value = " ".join(_norm_tokens(opener.get(field)))
                    if value and (field, value) in seen:
                        warnings.append(f"[brief_staged_opener_duplicate] Opener {idx + 1} repeats the {field} "
                                        f"of opener {seen[field, value]}. Try a different action and point of view.")
                    seen[field, value] = idx + 1

    if plan_kind == "video" and brief and not str(brief.get("payoff_beat") or "").strip():
        warnings.append(
            "[brief_payoff_beat_missing] Video `brief` has no `payoff_beat`. "
            "Define the single payoff beat first so every opening line earns its close."
        )

    if "continuity" in brief and brief["continuity"] is not None:
        req_fields = [
            str(f)
            for f in (rules.get("continuity_required_fields") or ("initial_state", "dominant_action", "completed_end_state"))
        ]
        cont = brief["continuity"]
        if not isinstance(cont, list):
            warnings.append(
                "[brief_continuity_invalid] `brief.continuity` must be a list of shot continuity objects."
            )
        else:
            for idx, entry in enumerate(cont):
                if not isinstance(entry, dict):
                    warnings.append(
                        f"[brief_continuity_entry] `brief.continuity[{idx}]` must be an object with {', '.join(req_fields)}."
                    )
                    continue
                missing = [f for f in req_fields if not str(entry.get(f) or "").strip()]
                if missing:
                    warnings.append(
                        f"[brief_continuity_missing_fields] `brief.continuity[{idx}]` is missing required "
                        f"continuity field(s): {', '.join(f'`{m}`' for m in missing)}."
                    )

    return warnings


def _spoken(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return anchors.strip_script_markup(value) if any(t in value for t in ("@{", "<", "||")) else value.strip()


def _script_sources(edit: dict, items: list[tuple[int, dict]], brief: dict) -> dict[str, str]:
    """Use the full spoken script, never count transcription or beat annotations twice."""
    beats = brief.get("script_beats")
    sources = {
        "edit.script": _spoken(edit.get("script")),
        "spoken items": " ".join(_spoken(it.get("text" if it["job"] == "voice" else "says"))
                                 for _, it in items if it.get("job") in ("voice", "video")),
        "speech.says": " ".join(_spoken(it.get("says")) for _, it in items if it.get("job") == "speech"),
        "brief.script_beats": " ".join(_spoken(b.get("text")) for b in beats if isinstance(b, dict))
        if isinstance(beats, list) else "",
    }
    return {key: text.strip() for key, text in sources.items() if text.strip()}


def _measurement(value: Any) -> float | None:
    """Accept zero timestamps, exclude booleans and unsafe numeric extremes from ratios."""
    if type(value) in (float, int) and (value == 0 or 1e-9 <= value <= 1e9):
        return float(value)
    return None


def _target_fields(doc: dict) -> dict:
    """Normalize one flat observation or a Board's nested Reference blueprint."""
    bp = doc.get("blueprint") if isinstance(doc.get("blueprint"), dict) else {}
    audio = doc.get("audio_dna") if isinstance(doc.get("audio_dna"), dict) else {}
    primary = doc.get("primary_reference") if isinstance(doc.get("primary_reference"), dict) else {}
    targets = {**doc, **bp}
    # A measured shot may contain several story turns, or only part of one.
    beats = targets.get("beat_map")
    if doc.get("status") == "measured_only" or not isinstance(beats, list) or any(
            isinstance(b, dict) and b.get("role") == "shot" for b in beats):
        beats = None
    return {k: v for k, v in {
        "wpm": _measurement(targets.get("target_wpm")) or _measurement(targets.get("spoken_wpm_estimate"))
               or _measurement(audio.get("spoken_wpm")),
        "duration": _measurement(primary.get("duration_s")) or _measurement(targets.get("duration_s")),
        "hook": _measurement(targets.get("hook_window_s")),
        "mechanism": targets.get("hook_mechanism") or targets.get("hook_mechanic"),
        "beats": beats,
    }.items() if v}


def script_targets(manner: dict, seconds: float | None = None) -> dict:
    """Scale the Board's editorial turns. Round cumulatively so word budgets add up."""
    script = manner.get("script") or {}
    if not script.get("beats"):
        return {}
    beats = script["beats"]
    duration = beats[-1]["end"]
    target = _measurement(seconds) or duration
    wpm = script.get("target_wpm")
    result = {"duration_s": target, "beats": []}
    if wpm:
        result.update(target_wpm=wpm, target_words=round(wpm * target / 60))
    if script.get("hook_mechanism"):
        result["hook_mechanism"] = script["hook_mechanism"]
    start, allocated = 0, 0
    for b in beats:
        end = round(b["end"] / duration * target, 4)
        row = {"role": b["role"], "start": start, "end": end}
        if wpm:
            total = round(b["end"] / duration * target * wpm / 60)
            row["target_words"] = total - allocated
            allocated = total
        result["beats"].append(row)
        start = end
    return result


def _compare_beats(reference: list, beats: list, timed: float, cfg: dict, warnings: list[str]) -> bool:
    """Compare script turns at the requested length. These are not shot or cut counts."""
    if not reference:
        return False
    if len(reference) != len(beats):
        warnings.append(f"[script_beat_count] The Reference has {len(reference)} beats and this draft has "
                        f"{len(beats)}. Map each turn and proof beat before compressing the sequence.")
        return False
    if any(not isinstance(b, dict) or not _measurement(b.get("t1_s")) for b in reference):
        warnings.append("[script_reference_timing] Supply a positive t1_s in every Reference beat.")
        return False
    scale = timed / reference[-1]["t1_s"]
    for i, (ref, draft) in enumerate(zip(reference, beats)):
        role = _normalize_text(ref.get("role"))
        if role in cfg["compare_roles"] and role != _normalize_text(draft.get("role")):
            warnings.append(f"[script_beat_role] Beat {i + 1} carries the Reference's `{role}`. "
                            "Keep that turn when changing the subject.")
            break
    for i, (ref, draft) in enumerate(zip(reference, beats)):
        for key, dest in (("t0_s", "start"), ("t1_s", "end")):
            observed = _measurement(ref.get(key))
            if observed is not None and abs(draft[dest] - observed * scale) > cfg["beat_tolerance_s"]:
                warnings.append(f"[script_beat_cadence] Beat {i + 1} {dest}s at {draft[dest]:g}s. Move the turn "
                                f"near {observed * scale:.1f}s to preserve the Reference rhythm at this length.")
                return True
    return True


def _review_windows(beats: list[dict], roles: list[str], cfg: dict, warnings: list[str]) -> list[dict]:
    """Flag stretches worth watching at phone size. Durations and roles cannot prove audience value."""
    windows = []

    def flag(code: str, first: int, last: int, advice: str):
        start = _measurement(beats[first]["start"])
        end = _measurement(beats[last]["end"])
        windows.append({"code": code, "start": start, "end": end, "beats": last - first + 1})
        warnings.append(f"[{code}] Review {start:g}–{end:g}s. {advice}")

    # Keep legitimate list formats. A closing beat that explicitly answers a question
    # breaks the sequence, even when the reference calls every answer a reveal.
    listings, repeats, previous = 0, 0, []
    minimum = cfg.get("showcase_run", 4)
    for i in range(len(beats) + 1):
        beat = beats[i] if i < len(beats) else {}
        visual = _norm_tokens(beat["visual"]) if isinstance(beat.get("visual"), str) else []
        if i < len(beats) and roles[i] in ("item", "reveal") and not _normalize_text(beat.get("closes")):
            listings += 1
        else:
            if listings >= minimum:
                flag("script_showcase_run", i - listings, i - 1,
                     f"{listings} item or reveal beats in a row. What can the viewer now choose or do? "
                     "Keep the rhythm and turn one example into a test with a visible result.")
            listings = 0
        if visual and visual == previous:
            repeats += 1
        else:
            if repeats >= cfg.get("unchanged_visual_run", 3):
                flag("script_repeated_visual", i - repeats, i - 1,
                     "The same visual direction repeats. Show what changes, or describe the continuous "
                     "action once if this is an intentional hold.")
            repeats = int(bool(visual))
        previous = visual
    return windows


def _script_preflight(ws: Workspace, board: dict, manner: dict, brief: dict, edit: dict, sources: dict[str, str],
                      facts: str, overlays: list[str], rules: dict, warnings: list[str]) -> dict:
    """Compare a timed draft with the scoped Board or supplied observations, never guess speech from cuts."""
    raw_beats = brief.get("script_beats")
    override = brief.get("reference_blueprint")
    transcript = _facts_text(brief.get("reference_transcript"))
    timed = (_measurement(edit.get("talk_s")) or _measurement(edit.get("duration_s"))
             or _measurement(brief.get("script_duration_s")))
    if raw_beats is None and override is None and not transcript and not (timed and sources):
        return {}
    try:
        doc = ws.read_json(ws.path("boards", board["id"], "reference_blueprint.json"))
    except (OSError, ValueError, KeyError):
        doc = {}
    targets = _target_fields(doc) if isinstance(doc, dict) else {}
    last = raw_beats[-1] if isinstance(raw_beats, list) and raw_beats else None
    span = timed or (_measurement(last.get("end")) if isinstance(last, dict) else None)
    if series := script_targets(manner, span):
        turns = series["beats"]
        targets["beats"] = [{"role": b["role"], "t0_s": b["start"], "t1_s": b["end"]} for b in turns]
        if turns[0]["role"] == "hook":
            targets["hook"] = turns[0]["end"]
        if "target_wpm" in series:
            targets["wpm"] = series["target_wpm"]
        if "hook_mechanism" in series:
            targets["mechanism"] = series["hook_mechanism"]
    if raw_beats is None and override is None and not transcript and not targets:
        return {}
    if isinstance(override, dict):
        targets.update(_target_fields(override))
    elif override is not None:
        warnings.append("[script_reference_invalid] Supply observed fields as an object in `brief.reference_blueprint`.")
    cfg = rules.get("script")
    if not cfg:  # Older Catalog installations retain the existing hook checks.
        return {}
    tolerance = cfg["beat_tolerance_s"]
    source, spoken = next(iter(sources.items()), ("", ""))
    words = len(_words_of(spoken))
    wpm = targets.get("wpm")
    if not wpm and transcript and targets.get("duration"):
        wpm = len(_words_of(transcript)) * 60 / targets["duration"] or None
    if not words:
        warnings.append("[script_missing] Supply the spoken lines before comparing pace or copy.")
    if "brief.script_beats" in sources:
        for label, text in sources.items():
            if label != "brief.script_beats" and _norm_tokens(text) != _norm_tokens(sources["brief.script_beats"]):
                warnings.append(f"[script_text_mismatch] {label} differs from `brief.script_beats`. "
                                "Align the words with the planned take before trusting its timing.")
    copy = "\n".join(_normalize_text(text) for text in [*sources.values(), *overlays])
    facts = _normalize_text(facts)
    for phrase in _flatten_phrase_groups(cfg["unsupported_promises"]):
        if _normalize_text(phrase) in copy and _normalize_text(phrase) not in facts:
            warnings.append(f"[script_unsupported_promise] Verify `{phrase}` against Account facts or replace it "
                            "with an observable result.")
    mechanism = targets.get("mechanism")
    if mechanism in rules["hook_mechanisms"] and brief.get("hook_mechanism") != mechanism:
        warnings.append(f"[script_hook_mechanism] The Reference uses `{mechanism}`. Restage that mechanism "
                        "in the opening action and name it in `brief.hook_mechanism`.")
    beats = raw_beats if isinstance(raw_beats, list) else []
    roles: list[str] = []
    ends: list[float] = []
    payoff_at = None
    loops: set[str] = set()
    if not beats:
        warnings.append("[script_beats_missing] Add `brief.script_beats` with start, end, role, text and visual "
                        "to compare the hook, proof and payoff.")
    for i, b in enumerate(beats):
        label = f"brief.script_beats[{i}]"
        b = b if isinstance(b, dict) else {}
        start, end = _measurement(b.get("start")), _measurement(b.get("end"))
        if start is None or end is None or end <= start or (ends and start < ends[-1]):
            warnings.append(f"[script_beat_timing] Fix {label}. Use increasing non-overlapping windows in seconds.")
            continue
        ends.append(end)
        role = _normalize_text(b.get("role"))
        roles.append(role)
        if not role or not _spoken(b.get("text")):
            warnings.append(f"[script_beat_content] Give {label} a role and a spoken line.")
        visual = _normalize_text(b["visual"]) if isinstance(b.get("visual"), str) else ""
        if not visual or visual.strip(" .") in cfg["placeholder_visuals"]:
            warnings.append(f"[script_visual_missing] Replace the placeholder in {label}.visual with the exact "
                            "action and visible change on the stressed word.")
        closing = _normalize_text(b.get("closes"))
        unanswered = bool(loops.difference([closing]))
        if role in cfg["payoff_roles"] and payoff_at is None and (role != "reveal" or not unanswered):
            payoff_at = start
        if role in cfg["ask_roles"] and (payoff_at is None or unanswered):
            warnings.append(f"[script_early_ask] Show the promised result before the ask at {start:g}s.")
        if closing:
            if closing not in loops:
                warnings.append(f"[script_loop_unknown] {label}.closes must name a loop opened earlier.")
            loops.discard(closing)
        if opens := _normalize_text(b.get("opens")):
            loops.add(opens)
    if loops:
        warnings.append(f"[script_loop_open] Resolve {', '.join(sorted(loops))} on screen and mark the "
                        "answering beat with `closes` before the ask.")
    valid = bool(ends) and len(ends) == len(beats)
    compared_beats = False
    windows = []
    if valid:
        windows = _review_windows(beats, roles, cfg, warnings)
        if roles[0] not in cfg["hook_roles"]:
            warnings.append("[script_hook_missing] Stage the opening promise in the first beat with role `hook`.")
        if payoff_at is None:
            warnings.append("[script_payoff_missing] Mark the beat that answers the opening promise as `payoff` "
                            "and show the outcome before asking for anything.")
        if timed and abs(timed - ends[-1]) > tolerance:
            warnings.append(f"[script_duration_mismatch] Beats end at {ends[-1]:g}s but the edit allows "
                            f"{timed:g}s. Reconcile the spoken timeline.")
        timed = timed or ends[-1]
        if targets.get("hook") and ends[0] > targets["hook"] + tolerance:
            warnings.append(f"[script_hook_late] The hook runs to {ends[0]:g}s. Land the first promise by "
                            f"{targets['hook']:g}s, as in the Reference.")
        compared_beats = _compare_beats(targets.get("beats", []), beats, timed, cfg, warnings)
    planned = words * 60 / timed if timed and words else None
    word_range = None
    if timed and wpm:
        target = timed * wpm / 60
        margin = cfg["wpm_tolerance"]
        word_range = [math.ceil(target * (1 - margin) - 1e-9), math.floor(target * (1 + margin) + 1e-9)]
        if word_range[0] > word_range[1]:
            word_range = [max(1, round(target))] * 2
        if planned and not word_range[0] <= words <= word_range[1]:
            warnings.append(f"[script_reference_pace] {words} words over {timed:g}s need {planned:.0f} WPM. "
                            f"Aim for {word_range[0]}–{word_range[1]} words near the Reference's {wpm:.0f} WPM.")
    checked = {
        "pace": bool(wpm and planned), "beat_cadence": compared_beats,
        "hook_window": bool(valid and targets.get("hook")),
        "declared_mechanism": mechanism in rules["hook_mechanisms"],
        "copy": bool(transcript and spoken),
    }
    return {
        "word_source": source or None, "words": words, "duration_s": timed,
        "planned_wpm": round(planned, 1) if planned else None, "target_wpm": round(wpm, 1) if wpm else None,
        "target_word_range": word_range, "beat_count": len(beats), "payoff_s": payoff_at,
        "review_windows": windows,
        "hook_window_s": targets.get("hook"), "comparisons": checked,
        "not_checked": ["recorded delivery", "claim truth", "visual execution", "viewer retention"],
    }


def check_plan_hooks(
    ws: Workspace,
    plan: dict,
    board: dict,
    items: list[tuple[int, dict]],
    manner: dict,
    *,
    script_report: dict | None = None,
) -> list[str]:
    """Run non-blocking pre-spend hook, brief, and BHS ijekavian dialect checks on a plan."""
    if not isinstance(plan, dict):
        return []
    plan_kind = str(plan.get("kind") or "").strip().lower()
    raw_brief = plan.get("brief")
    has_brief = isinstance(raw_brief, dict)
    if plan_kind != "video" and not has_brief:
        return []

    rules = data.hook_rules()
    brief: dict[str, Any] = raw_brief if has_brief else {}
    acct = _resolve_account(ws)
    language = str(plan.get("language") or (acct or {}).get("language") or "en").strip()
    dialect = prompt.dialect_for(acct, language) or ""   # never the Account's dialect on another family's language

    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    hooks_cfg = manner.get("hooks") if isinstance(manner, dict) and isinstance(manner.get("hooks"), dict) else {}
    raw_max_words = hooks_cfg.get("max_words")
    max_words = raw_max_words if isinstance(raw_max_words, int) and not isinstance(raw_max_words, bool) and raw_max_words > 0 else None
    preferred_kinds = hooks_cfg.get("preferred_kinds") if isinstance(hooks_cfg.get("preferred_kinds"), (list, tuple)) else ()
    hook_kind = str(brief.get("hook_kind") or edit.get("hook_kind") or "").strip()
    ref_transcript = _facts_text(brief.get("reference_transcript"))
    account_mem_text = ""
    if ws.account_id:
        try:
            account_mem_text = str(memory.read_account_memory(ws.top, ws.account_id).get("text") or "").strip()
        except (Refused, OSError, ValueError):
            account_mem_text = ""
    brief_facts = _facts_text(brief.get("verified_facts"))
    verified_facts = "\n".join(part for part in (brief_facts, account_mem_text) if part)

    # Join adjacent speech before checking the opening line and cross-cut copy overlap.
    sources = _script_sources(edit, items, brief)
    spoken_from_items = next(iter(sources.values()), "")

    beat0 = _first_beat(edit)
    beat0_screen = ""
    if isinstance(beat0, dict):
        for key in ("on_screen_text", "headline", "text"):
            val = str(beat0.get(key) or "").strip()
            if val:
                beat0_screen = val
                break
    brief_screen = str(brief.get("frame0_text") or "").strip()

    warnings_out: list[str] = []
    reported_ijekavian: set[str] = set()
    reported_slop: set[str] = set()
    reported_overlaps: set[str] = set()
    reported_claims: set[str] = set()

    frame0_cfg = rules.get("frame0") if isinstance(rules.get("frame0"), dict) else {}
    max_screen_words = int(frame0_cfg.get("max_on_screen_words") or 6)
    max_overlap_ratio = float(frame0_cfg.get("max_overlap_ratio", 0.70))
    copy_cfg = rules.get("copy_test") if isinstance(rules.get("copy_test"), dict) else {}
    min_overlap = int(copy_cfg.get("min_overlap_words") or 4)

    if plan_kind == "video" or spoken_from_items or brief_screen:
        if spoken_from_items:
            findings = lint_video_hook(
                spoken_from_items,
                on_screen_text=brief_screen or beat0_screen,
                language=language,
                dialect=dialect,
                max_words=max_words,
                preferred_kinds=preferred_kinds,
                hook_kind=hook_kind,
                reference_transcript=ref_transcript,
                verified_facts=verified_facts,
            )
            if brief_screen and beat0_screen and beat0_screen != brief_screen:
                b0_words = _words_of(beat0_screen)
                if len(b0_words) > max_screen_words:
                    findings.append({
                        "code": "frame0_text_long",
                        "severity": "warning",
                        "message": (
                            f"Frame-0 on-screen text in beat 0 has {len(b0_words)} words (max {max_screen_words}). "
                            f"Keep the opening text overlay to <= {max_screen_words} punchy words."
                        ),
                    })
                first_sp = _first_sentence(spoken_from_items)
                os_tokens = _norm_tokens(beat0_screen)
                sp_set = set(_norm_tokens(first_sp))
                if os_tokens and sp_set:
                    overlap_ratio = sum(1 for tok in os_tokens if tok in sp_set) / len(os_tokens)
                    if overlap_ratio >= max_overlap_ratio:
                        pct = int(round(overlap_ratio * 100))
                        findings.append({
                            "code": "frame0_verbatim_duplicate",
                            "severity": "warning",
                            "message": (
                                f"Frame-0 on-screen text in beat 0 verbatim-duplicates {pct}% of the spoken opener. "
                                "Use the 3-channel rule: let on-screen text add visual contrast, stakes, or proof."
                            ),
                        })
        elif beat0_screen and brief_screen and beat0_screen != brief_screen:
            findings = lint_video_hook(
                beat0_screen,
                on_screen_text=brief_screen,
                language=language,
                dialect=dialect,
                max_words=max_words,
                preferred_kinds=preferred_kinds,
                hook_kind=hook_kind,
                reference_transcript=ref_transcript,
                verified_facts=verified_facts,
            )
            b0_words = _words_of(beat0_screen)
            if len(b0_words) > max_screen_words:
                findings.append({
                    "code": "frame0_text_long",
                    "severity": "warning",
                    "message": (
                        f"Frame-0 on-screen text in beat 0 has {len(b0_words)} words (max {max_screen_words}). "
                        f"Keep the opening text overlay to <= {max_screen_words} punchy words."
                    ),
                })
        elif beat0_screen or brief_screen:
            only_text = brief_screen or beat0_screen
            findings = lint_video_hook(
                only_text,
                on_screen_text="",
                language=language,
                dialect=dialect,
                max_words=max_words,
                preferred_kinds=preferred_kinds,
                hook_kind=hook_kind,
                reference_transcript=ref_transcript,
                verified_facts=verified_facts,
            )
            only_words = _words_of(only_text)
            if len(only_words) > max_screen_words:
                findings.append({
                    "code": "frame0_text_long",
                    "severity": "warning",
                    "message": (
                        f"Frame-0 on-screen text has {len(only_words)} words (max {max_screen_words}). "
                        f"Keep the opening text overlay to <= {max_screen_words} punchy words."
                    ),
                })
        elif hook_kind and preferred_kinds:
            findings = lint_video_hook(
                "",
                language=language,
                dialect=dialect,
                preferred_kinds=preferred_kinds,
                hook_kind=hook_kind,
            )
        else:
            findings = []

        for finding in findings:
            code = finding.get("code")
            if code == "hook_bhs_ijekavian_leak":
                for leak in finding.get("leaks") or ():
                    if isinstance(leak, dict) and leak.get("found"):
                        reported_ijekavian.add(str(leak["found"]))
            elif code == "hook_ai_slop":
                for phrase in finding.get("phrases") or ():
                    reported_slop.add(_normalize_text(phrase))
            elif code == "reference_copy_overlap":
                for overlap in finding.get("overlaps") or ():
                    reported_overlaps.add(str(overlap))
            elif code == "unsourced_numeric_claim":
                for claim in finding.get("claims") or ():
                    reported_claims.add(str(claim).lower())
            warnings_out.append(f"[{code}] {finding['message']}")

    if has_brief:
        warnings_out.extend(_validate_brief(brief, plan_kind, rules))

    # Full-plan sweep across every voice.text, video.says, and edit.beats/captions/end_card line
    # for BHS ijekavian leaks, EN+BHS AI-slop phrases, 4-word reference copy overlap, and unsourced numeric claims.
    segments: list[tuple[str, str]] = []
    # Dual text can display a numeric claim while the spoken side spells out the figure.
    marked = [("edit.script", edit.get("script"))]
    marked.extend((f"items[{i}]", it.get("text" if it.get("job") == "voice" else "says")) for i, it in items)
    for label, raw in marked:
        if isinstance(raw, str) and "<" in raw and "|" in raw:
            displayed = " ".join(unit["text"] for unit in anchors.parse_script(raw)["display_units"])
            segments.append((f"{label} display text", displayed))
    for label, beat in _all_beats(edit):
        for key in ("text", "headline", "on_screen_text", "caption", "subline"):
            val = beat.get(key)
            if isinstance(val, str) and val.strip():
                segments.append((f"{label}.{key}", val))
    if isinstance(edit.get("captions"), list):
        for idx, cue in enumerate(edit["captions"]):
            if isinstance(cue, dict) and isinstance(cue.get("text"), str) and cue["text"].strip():
                segments.append((f"edit.captions[{idx}]", cue["text"]))
    end_card = edit.get("end_card")
    if isinstance(end_card, dict):
        for key in ("headline", "ask", "text", "line", "subline"):
            val = end_card.get(key)
            if isinstance(val, str) and val.strip():
                segments.append((f"edit.end_card.{key}", val))

    overlays = [brief_screen, *(text for _, text in segments)]
    segments.extend((key, text) for key, text in sources.items() if text != spoken_from_items)
    for label, seg_text in segments:
        if dialect.lower() == "ijekavian":
            fresh_leaks = [
                leak
                for leak in static_compose.check_dialect_ijekavian(seg_text)
                if leak["found"] not in reported_ijekavian
            ]
            if fresh_leaks:
                for leak in fresh_leaks:
                    reported_ijekavian.add(leak["found"])
                pairs = ", ".join(f"`{l['found']}` -> `{l['expected']}`" for l in fresh_leaks[:8])
                warnings_out.append(
                    f"[hook_bhs_ijekavian_leak] Ijekavian dialect leak(s) in {label}: {pairs}. "
                    "Keep all spoken narration and caption lines strictly ijekavian."
                )

        fresh_slop = [
            phrase
            for phrase in _find_ai_slop(seg_text, rules)
            if _normalize_text(phrase) not in reported_slop
        ]
        if fresh_slop:
            for phrase in fresh_slop:
                reported_slop.add(_normalize_text(phrase))
            listed = ", ".join(f"`{p}`" for p in fresh_slop[:4])
            warnings_out.append(
                f"[hook_ai_slop] Cliché AI phrasing in {label} ({listed}). Rewrite in concrete, natural speech."
            )

        if ref_transcript:
            fresh_overlaps = [
                phrase
                for phrase in check_copy_overlap(seg_text, ref_transcript, min_words=min_overlap)
                if phrase not in reported_overlaps
            ]
            if fresh_overlaps:
                for phrase in fresh_overlaps:
                    reported_overlaps.add(phrase)
                quoted = ", ".join(f'"{phrase}"' for phrase in fresh_overlaps[:3])
                warnings_out.append(
                    f"[reference_copy_overlap] Copy-test failed in {label}: copies {min_overlap}+ consecutive words "
                    f"from the reference transcript ({quoted}). Rewrite completely in the Account's own words."
                )

        fresh_claims = [
            claim
            for claim in _find_unsourced_stats(seg_text, verified_facts, rules)
            if claim.lower() not in reported_claims
        ]
        if fresh_claims:
            for claim in fresh_claims:
                reported_claims.add(claim.lower())
            listed = ", ".join(f"`{c}`" for c in fresh_claims[:5])
            warnings_out.append(
                f"[unsourced_numeric_claim] Numeric claim(s) in {label} ({listed}) are not grounded in "
                "`verified_facts` or `ACCOUNT.md`. Verify against real Account facts or remove unverified statistics."
            )

    if plan_kind == "video":
        warnings_out.extend(_testimony_warnings(ws, plan, board, brief, account_mem_text, [*sources.items(), *segments], rules))
        report = _script_preflight(ws, board, manner or {}, brief, edit, sources, verified_facts, overlays, rules, warnings_out)
        if script_report is not None and report:
            report["warning_codes"] = list(dict.fromkeys(w.split("]", 1)[0][1:] for w in warnings_out if w.startswith("[")))
            script_report.update(report)
    return warnings_out
