"""Pure Level-0 Semantic Anchor parser, DP fuzzy speech aligner, and timeline projector (`core/anchors.py`).

Implements ADR-0014 word-anchored semantic timing with zero I/O, zero subprocesses, and zero
hardcoded provider, model, style, format, or font names:

- Inline script grammar (`parse_script`):
  - Named ranges (*Selections*): `@{name} ... @{/name}` plus boundary affinity `@{~name}` / `@{/name~}`
  - Named points (*Moments*): `@{name!}` / `@{~name!}`
  - Dual text (display vs. spoken): `<display | spoken>`, atomic group `<display|>`, spoken-only `<| spoken>`
  - Speaker role cues (`<HOST>`, `<GUEST>`) and caption cue handoffs (`||`)
  - Preserves OpenClips inline `*emphasis*` spans on display tokens while stripping markup from `spoken_text`
- Dynamic-programming fuzzy word-group aligner (`align_words`):
  - O(N) exact fast-path, 1:N / N:1 multi-token split/merge up to `max_group=4`, confidence-weighted
    edit distance, LCS boundary scoring, Latin + Cyrillic folding, and numeric/currency spoken-run matching
- Projection (`project_anchors` / `estimate_anchors`) & resolution helpers (`resolve_window` / `resolve_instant`).
"""
from __future__ import annotations

import math
import re
import unicodedata

ANCHOR_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_MARKER_BODY_RE = re.compile(r"^(~?)(/?)([a-z][a-z0-9_-]{0,63})(~?)(!?)$")
_ROLE_TAG_RE = re.compile(
    r"^[A-Za-z\u00C0-\u024F\u0400-\u04FF][A-Za-z0-9_\-\u00C0-\u024F\u0400-\u04FF]{0,31}$"
)
_COMMENT_RE = re.compile(r"<!--.*?-->", re.S)
_HAS_DIGIT_RE = re.compile(r"\d")
_SYMBOL_IN_TOKEN_RE = re.compile(r"[$€£¥%]")
_LEADING_CURRENCY_RE = re.compile(r"^[$€£¥]$")
_TRAILING_SYMBOL_RE = re.compile(r"^(?:[$€£¥%]|eur|usd|gbp|km|rsd|hrk|bam|mg|ml|kg|g|gb|mb|tb|ms|hz|khz|fps|px|db|lufs)$", re.I)

_FOLD_MAP = {
    "đ": "dj", "ß": "ss", "ø": "o", "ł": "l",
    "ђ": "dj", "љ": "lj", "њ": "nj", "џ": "dz",
    **dict(zip("абвгдежзијклмнопрстћуфхцчш", "abvgdezzijklmnoprstcufhccs")),
}

_SPOKEN_NUM_WORDS = frozenset({
    "zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    "hundred", "thousand", "million", "billion", "point", "dot", "and",
    "dollar", "dollars", "euro", "euros", "pound", "pounds", "percent", "per", "cent",
    "milligram", "milligrams", "gram", "grams", "kilogram", "kilograms", "milliliter", "milliliters",
    "liter", "liters", "second", "seconds", "minute", "minutes", "hour", "hours",
    "nula", "jedan", "jedna", "jedno", "dva", "dve", "dvije", "tri", "cetiri", "pet", "sest", "sedam", "osam", "devet",
    "deset", "jedanaest", "dvanaest", "trinaest", "cetrnaest", "petnaest", "sesnaest", "sedamnaest", "osamnaest", "devetnaest",
    "dvadeset", "trideset", "cetrdeset", "pedeset", "sezdeset", "sedamdeset", "osamdeset", "devedeset",
    "sto", "stotina", "stotine", "dvesta", "dvjesta", "dvijesta", "trista", "cetiristo", "petsto", "seststo",
    "sedamsto", "osamsto", "devetsto", "hiljada", "hiljade", "hiljadu", "tisuca", "tisuce", "tisucu",
    "milion", "miliona", "milijun", "milijuna", "milijarda", "milijarde", "zarez", "tacka", "tocka", "posto", "odsto",
    "evro", "evra", "evri", "euro", "eura", "dolar", "dolara", "dinar", "dinara", "miligrama", "grama", "kilograma",
    "sekundi", "minuta", "sati", "posto",
})

_SYMBOL_SPOKEN = frozenset({
    "dollar", "dollars", "euro", "euros", "evro", "evra", "eura", "pound", "pounds", "percent", "posto", "odsto",
})


def fold_word(text: str) -> str:
    """Fold text to lowercase ASCII alphanumeric string across Latin diacritics and Cyrillic."""
    cleaned = re.sub(r"[^\w]", "", str(text or ""), flags=re.UNICODE).casefold()
    mapped = "".join(_FOLD_MAP.get(ch, ch) for ch in cleaned)
    return "".join(c for c in unicodedata.normalize("NFD", mapped) if unicodedata.category(c) != "Mn")


def _is_spoken_num(raw_word: str) -> bool:
    folded = fold_word(raw_word)
    if not folded:
        return False
    return bool(_HAS_DIGIT_RE.search(folded)) or folded in _SPOKEN_NUM_WORDS


def _merge_spaced_symbols(tokens: list[str]) -> list[str]:
    """Keep currency/unit pairs like `$ 1,965` or `1.600 €` together as one display token."""
    merged: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if _LEADING_CURRENCY_RE.match(tok) and i + 1 < len(tokens) and _HAS_DIGIT_RE.search(tokens[i + 1]):
            merged.append(tok + tokens[i + 1])
            i += 2
            continue
        if (
            _HAS_DIGIT_RE.search(tok)
            and i + 1 < len(tokens)
            and _TRAILING_SYMBOL_RE.match(tokens[i + 1].rstrip(".,!?;:"))
        ):
            merged.append(f"{tok} {tokens[i + 1]}")
            i += 2
            continue
        merged.append(tok)
        i += 1
    return merged


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[-1]


def _exact_word_lcs(src_folded: list[str], ev_folded: list[str]) -> int:
    rows = [[0] * (len(ev_folded) + 1) for _ in range(len(src_folded) + 1)]
    for i in range(len(src_folded) - 1, -1, -1):
        for j in range(len(ev_folded) - 1, -1, -1):
            if src_folded[i] and src_folded[i] == ev_folded[j]:
                rows[i][j] = rows[i + 1][j + 1] + 1
            else:
                rows[i][j] = max(rows[i + 1][j], rows[i][j + 1])
    return rows[0][0]


def _exact_run_length(target: str, parts: list[str], start: int) -> int:
    if not target:
        return 0
    joined = ""
    for idx in range(start, len(parts)):
        joined += parts[idx]
        if joined == target:
            return idx - start + 1
        if not target.startswith(joined):
            return 0
    return 0


def _strip_emphasis(token: str, in_star: bool) -> tuple[str, bool, bool]:
    """Parse inline `*emphasis*` markers on one token -> `(clean_text, is_emph, next_in_star)`."""
    if "*" not in token:
        return token, in_star, in_star
    stars = token.count("*")
    clean = token.replace("*", "")
    if not in_star:
        if stars >= 2:
            return clean, True, False
        return clean, True, True
    if stars >= 1:
        return clean, True, False
    return clean, True, True


def _unescape(text: str) -> str:
    return re.sub(r"\\([@<>{}|\\])", r"\1", text)


def _split_prose_items(text: str) -> list[tuple[str, str]]:
    """Tokenize script prose into typed events: `marker`, `dual`, `role`, `break`, `text`."""
    cleaned = _COMMENT_RE.sub("", str(text or ""))
    events: list[tuple[str, str]] = []
    buf: list[str] = []
    i, n = 0, len(cleaned)

    def flush_buf() -> None:
        if buf:
            events.append(("text", "".join(buf)))
            buf.clear()

    while i < n:
        ch = cleaned[i]
        if ch == "\\" and i + 1 < n and cleaned[i + 1] in "@<>{}|\\":
            buf.append(cleaned[i + 1])
            i += 2
            continue
        if ch == "@" and i + 1 < n and cleaned[i + 1] == "{":
            end = cleaned.find("}", i + 2)
            if end != -1:
                flush_buf()
                events.append(("marker", cleaned[i + 2:end]))
                i = end + 1
                continue
        if ch == "|" and i + 1 < n and cleaned[i + 1] == "|":
            flush_buf()
            events.append(("break", "||"))
            i += 2
            continue
        if ch == "<":
            # Scan to unescaped `>`
            j = i + 1
            found_gt = -1
            while j < n:
                if cleaned[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if cleaned[j] == ">":
                    found_gt = j
                    break
                if cleaned[j] == "<":
                    break
                j += 1
            if found_gt != -1:
                inner = cleaned[i + 1:found_gt]
                # Check for unescaped `|` (Dual Text)
                pipe_idx = -1
                k = 0
                while k < len(inner):
                    if inner[k] == "\\" and k + 1 < len(inner):
                        k += 2
                        continue
                    if inner[k] == "|":
                        pipe_idx = k
                        break
                    k += 1
                if pipe_idx != -1:
                    flush_buf()
                    events.append(("dual", inner))
                    i = found_gt + 1
                    continue
                if _ROLE_TAG_RE.fullmatch(inner.strip()) and inner == inner.strip():
                    flush_buf()
                    events.append(("role", inner.strip()))
                    i = found_gt + 1
                    continue
        buf.append(ch)
        i += 1
    flush_buf()
    return events


def parse_script(raw: str) -> dict:
    """Parse a script string (plain or annotated with Semantic Anchors, Dual Text, Roles, and `||`).

    Returns a pure dict:
    - `ok`: bool
    - `errors`: list of `{kind, token, message}`
    - `has_markup`: bool (True if any anchor, dual-text, role, or `||` break appeared)
    - `spoken_text`: clean spoken string ready for TTS (zero anchor/cue/role/star syntax)
    - `spoken_tokens`: list of `{index, text, folded, role}`
    - `display_units`: list of `{text, spoken_start, spoken_end, emphasis, role, cue_break}`
    - `selections`: dict of `name -> {start_idx, end_idx, start_affinity, end_affinity}`
    - `moments`: dict of `name -> {idx, affinity}`
    - `roles`: ordered list of unique speaker roles encountered
    """
    events = _split_prose_items(raw)
    errors: list[dict] = []
    spoken_tokens: list[dict] = []
    display_units: list[dict] = []
    open_selections: dict[str, dict] = {}
    selections: dict[str, dict] = {}
    moments: dict[str, dict] = {}
    seen_names: set[str] = set()
    roles_seen: list[str] = []

    current_role: str | None = None
    pending_cue_break = False
    in_star = False
    has_markup = False

    def handle_marker(body: str) -> None:
        nonlocal has_markup
        has_markup = True
        trimmed = body.strip()
        m = _MARKER_BODY_RE.fullmatch(trimmed)
        if not m:
            errors.append({
                "kind": "marker_syntax",
                "token": f"@{{{body}}}",
                "message": f"invalid semantic anchor `@{{{body}}}`; use `@{{name}}`, `@{{/name}}`, or `@{{name!}}` with lowercase [a-z0-9_-]",
            })
            return
        lead_tilde, slash, name, trail_tilde, bang = m.groups()
        idx = len(spoken_tokens)

        if bang:
            if slash or trail_tilde:
                errors.append({
                    "kind": "marker_syntax",
                    "token": f"@{{{body}}}",
                    "message": f"moment anchor `@{{{body}}}` cannot combine `/` or trailing `~` with `!`",
                })
                return
            if name in seen_names:
                errors.append({
                    "kind": "duplicate_anchor",
                    "token": name,
                    "message": f"duplicate semantic anchor name `{name}`",
                })
                return
            seen_names.add(name)
            moments[name] = {"idx": idx, "affinity": "prev" if lead_tilde else "next"}
            return

        if slash:
            if lead_tilde:
                errors.append({
                    "kind": "marker_syntax",
                    "token": f"@{{{body}}}",
                    "message": f"closing selection `@{{{body}}}` puts `~` after the name (`@{{/{name}~}}`), not before `/`",
                })
                return
            opened = open_selections.pop(name, None)
            if opened is None:
                errors.append({
                    "kind": "unmatched_close",
                    "token": name,
                    "message": f"closing selection `@{{/{name}}}` has no matching opening `@{{{name}}}`",
                })
                return
            selections[name] = {
                "start_idx": opened["start_idx"],
                "end_idx": idx,
                "start_affinity": opened["start_affinity"],
                "end_affinity": "next" if trail_tilde else "prev",
            }
            return

        if trail_tilde:
            errors.append({
                "kind": "marker_syntax",
                "token": f"@{{{body}}}",
                "message": f"opening selection `@{{{body}}}` puts `~` before the name (`@{{~{name}}}`), not after",
            })
            return
        if name in seen_names:
            errors.append({
                "kind": "duplicate_anchor",
                "token": name,
                "message": f"duplicate semantic anchor name `{name}`",
            })
            return
        seen_names.add(name)
        open_selections[name] = {"start_idx": idx, "start_affinity": "prev" if lead_tilde else "next"}

    def add_spoken_text_chunk(chunk: str, *, emit_display: bool) -> None:
        nonlocal pending_cue_break, in_star
        raw_words = _merge_spaced_symbols([w for w in chunk.split() if w])
        for tok in raw_words:
            clean, is_emph, in_star = _strip_emphasis(tok, in_star)
            clean = _unescape(clean).strip()
            if not clean:
                continue
            start_idx = len(spoken_tokens)
            # Keep merged numeric+symbol/unit pairs like "1.600 €" or "60 %" as one spoken token
            parts = [p for p in clean.split() if p]
            added = 0
            if (
                len(parts) == 2
                and _HAS_DIGIT_RE.search(parts[0])
                and _TRAILING_SYMBOL_RE.match(parts[1].rstrip(".,!?;:"))
            ):
                spoken_tokens.append({
                    "index": len(spoken_tokens),
                    "text": clean,
                    "folded": fold_word(parts[0]),
                    **({"role": current_role} if current_role else {}),
                })
                added = 1
            else:
                for p in parts:
                    f = fold_word(p)
                    if f or _HAS_DIGIT_RE.search(p):
                        spoken_tokens.append({
                            "index": len(spoken_tokens),
                            "text": p,
                            "folded": f,
                            **({"role": current_role} if current_role else {}),
                        })
                        added += 1
            if added == 0:
                # Pure punctuation token attached to previous display unit if present
                if emit_display and display_units:
                    display_units[-1]["text"] = f"{display_units[-1]['text']}{clean}"
                continue
            end_idx = len(spoken_tokens)
            if emit_display:
                display_units.append({
                    "text": clean,
                    "spoken_start": start_idx,
                    "spoken_end": end_idx,
                    "emphasis": is_emph,
                    "role": current_role,
                    "cue_break": pending_cue_break,
                })
                pending_cue_break = False

    def handle_dual(inner: str) -> None:
        nonlocal pending_cue_break, has_markup, in_star
        has_markup = True
        # Find first unescaped pipe
        pipe_idx = -1
        k = 0
        while k < len(inner):
            if inner[k] == "\\" and k + 1 < len(inner):
                k += 2
                continue
            if inner[k] == "|":
                pipe_idx = k
                break
            k += 1
        left_raw = inner[:pipe_idx].strip()
        right_raw = inner[pipe_idx + 1:].strip()

        if not left_raw and not right_raw:
            errors.append({
                "kind": "empty_dual",
                "token": f"<{inner}>",
                "message": "dual text `<display | spoken>` cannot have both sides empty",
            })
            return

        # `<display|>` shorthand: left side supplies both display and spoken (markers allowed on left)
        if left_raw and not right_raw:
            spoken_src = left_raw
            # Display text strips any embedded `@{...}` markers
            disp_clean = re.sub(r"@\{[^}]*\}", "", left_raw).strip()
        else:
            spoken_src = right_raw
            disp_clean = re.sub(r"@\{[^}]*\}", "", left_raw).strip() if left_raw else ""

        disp_emph = False
        if disp_clean:
            disp_clean, disp_emph, in_star = _strip_emphasis(disp_clean, in_star)
            disp_clean = _unescape(disp_clean).strip()

        unit_start = len(spoken_tokens)
        for sub_kind, sub_val in _split_prose_items(spoken_src):
            if sub_kind == "marker":
                handle_marker(sub_val)
            elif sub_kind == "text":
                add_spoken_text_chunk(sub_val, emit_display=False)
        unit_end = len(spoken_tokens)

        if unit_end == unit_start:
            errors.append({
                "kind": "empty_dual_spoken",
                "token": f"<{inner}>",
                "message": f"dual text `<{inner}>` must contain at least one spoken word",
            })
            return

        if disp_clean:
            display_units.append({
                "text": disp_clean,
                "spoken_start": unit_start,
                "spoken_end": unit_end,
                "emphasis": disp_emph,
                "role": current_role,
                "cue_break": pending_cue_break,
            })
            pending_cue_break = False

    for ev_kind, ev_val in events:
        if ev_kind == "marker":
            handle_marker(ev_val)
        elif ev_kind == "break":
            has_markup = True
            pending_cue_break = True
        elif ev_kind == "role":
            has_markup = True
            if ev_val != current_role:
                if current_role is not None:
                    pending_cue_break = True
                current_role = ev_val
            if ev_val not in roles_seen:
                roles_seen.append(ev_val)
        elif ev_kind == "dual":
            handle_dual(ev_val)
        elif ev_kind == "text":
            add_spoken_text_chunk(ev_val, emit_display=True)

    for name in sorted(open_selections):
        errors.append({
            "kind": "unclosed_selection",
            "token": name,
            "message": f"selection `@{{{name}}}` was opened but never closed with `@{{/{name}}}`",
        })

    spoken_text = " ".join(tok["text"] for tok in spoken_tokens)
    return {
        "ok": not errors,
        "errors": errors,
        "has_markup": has_markup,
        "spoken_text": spoken_text,
        "spoken_tokens": spoken_tokens,
        "display_units": display_units,
        "selections": selections,
        "moments": moments,
        "roles": roles_seen,
    }


def strip_script_markup(raw: str) -> str:
    """Return clean spoken prose stripped of Semantic Anchors, Role tags, Dual-Text display sides, and `||`."""
    parsed = parse_script(raw)
    if parsed["spoken_text"]:
        return parsed["spoken_text"]
    return str(raw or "").strip()


def _reliability(group: list[dict]) -> float:
    scores = [
        float(w["score"]) for w in group
        if isinstance(w.get("score"), (int, float)) and not isinstance(w.get("score"), bool) and math.isfinite(float(w["score"]))
    ]
    if not scores:
        return 0.8
    avg = sum(max(0.0, min(1.0, s)) for s in scores) / len(scores)
    return 0.5 + 0.5 * avg


def _paired_cost(src_group: list[dict], ev_group: list[dict], ev_folded: list[str]) -> float:
    src_f = [t["folded"] for t in src_group]
    src_join = "".join(src_f)
    ev_join = "".join(ev_folded)
    if src_join and src_join == ev_join:
        return 0.0 if (len(src_group) == 1 and len(ev_group) == 1) else 0.055

    # Numeric/currency token paired with spoken number run (e.g. "$1,965" <-> "nineteen sixty five dollars")
    if (
        len(src_group) == 1
        and _HAS_DIGIT_RE.search(src_group[0]["text"])
        and all(_is_spoken_num(w.get("word") or w.get("text") or "") for w in ev_group)
    ):
        return 0.12 + 0.015 * max(0, len(ev_group) - 1)

    width = max(len(src_join), len(ev_join), 1)
    dist = _levenshtein(src_join, ev_join) / width
    grouping = 0.055 * max(0, len(src_group) + len(ev_group) - 2)
    lcs = _exact_word_lcs(src_f, ev_folded)
    unmatched = len(src_group) + len(ev_group) - 2 * lcs
    return dist * _reliability(ev_group) + grouping + 0.06 * unmatched


def _better_cell(cand: tuple, current: tuple | None) -> bool:
    """Compare DP cells `(cost, -exact, omissions, insertions, complexity, prev_s, prev_e)`."""
    if current is None:
        return True
    if cand[0] < current[0] - 1e-9:
        return True
    if cand[0] > current[0] + 1e-9:
        return False
    return cand[1:5] < current[1:5]


def align_words(
    script_or_parsed: str | dict,
    asr_words: list[dict],
    *,
    max_group: int = 4,
    duration_s: float | None = None,
) -> dict:
    """Align parsed script tokens against timed ASR words using dynamic programming.

    Returns:
    - `matched`: bool (False when alignment diverged too far on an unmarked off-script take)
    - `mean_cost`: float (average DP alignment cost per spoken token)
    - `words`: list of timed display word dicts `{word, start, end, emphasis?, role?, cue_break?}`
    - `spoken_times`: list of `(start, end)` per spoken token
    - `anchors`: `{selections: {name: {start, end}}, moments: {name: t}}`
    - `parsed`: the `parse_script` dict
    """
    parsed = script_or_parsed if isinstance(script_or_parsed, dict) and "spoken_tokens" in script_or_parsed else parse_script(str(script_or_parsed or ""))
    src = parsed["spoken_tokens"]
    heard: list[dict] = []
    for raw in asr_words or ():
        if not isinstance(raw, dict):
            continue
        wtext = str(raw.get("word") if raw.get("word") is not None else raw.get("text") or "").strip()
        if not wtext or not fold_word(wtext):
            continue
        s0 = max(0.0, float(raw.get("start", 0.0)))
        e0 = max(s0, float(raw.get("end", s0)))
        heard.append({**raw, "word": wtext, "start": s0, "end": e0, "_folded": fold_word(wtext)})

    s_len, e_len = len(src), len(heard)
    if s_len == 0 or e_len == 0:
        est_dur = float(duration_s) if duration_s is not None else (heard[-1]["end"] if heard else 0.0)
        est = estimate_anchors(parsed, duration_s=est_dur)
        return {
            "matched": False,
            "mean_cost": 1.0,
            "words": list(asr_words or ()),
            "spoken_times": est["spoken_times"],
            "anchors": est["anchors"],
            "parsed": parsed,
        }

    src_folded = [t["folded"] for t in src]
    ev_folded = [w["_folded"] for w in heard]
    inferred_dur = max(
        float(duration_s) if duration_s is not None else 0.0,
        max(w["end"] for w in heard),
    )

    # Fast exact O(N) path
    if s_len == e_len and src_folded == ev_folded:
        spoken_times = [(round(w["start"], 3), round(w["end"], 3)) for w in heard]
        return _materialize_alignment(parsed, spoken_times, heard, mean_cost=0.0, duration_s=inferred_dur)

    # Full DP fuzzy alignment
    dp: list[list[tuple | None]] = [[None] * (e_len + 1) for _ in range(s_len + 1)]
    dp[0][0] = (0.0, 0, 0, 0, 0, -1, -1)

    for si in range(s_len + 1):
        row_si = dp[si]
        for ei in range(e_len + 1):
            cell = row_si[ei]
            if cell is None:
                continue
            cost0, neg_exact0, om0, ins0, comp0, _, _ = cell

            def relax(ns: int, ne: int, step_cost: float, exact_add: int, om_add: int, ins_add: int, comp_add: int) -> None:
                cand = (cost0 + step_cost, neg_exact0 - exact_add, om0 + om_add, ins0 + ins_add, comp0 + comp_add, si, ei)
                if _better_cell(cand, dp[ns][ne]):
                    dp[ns][ne] = cand

            # Paired 1..max_group transitions
            max_sc = min(max_group, s_len - si)
            max_ec = min(max_group, e_len - ei)
            for sc in range(1, max_sc + 1):
                sg = src[si:si + sc]
                for ec in range(1, max_ec + 1):
                    eg = heard[ei:ei + ec]
                    ef = ev_folded[ei:ei + ec]
                    exact1 = 1 if (sc == 1 and ec == 1 and src_folded[si] == ef[0]) else 0
                    step_c = _paired_cost(sg, eg, ef)
                    relax(si + sc, ei + ec, step_c, exact1, 0, 0, max(0, sc + ec - 2))

            # Exact multi-token split/merge beyond max_group
            if si < s_len and ei < e_len:
                ev_run = _exact_run_length(src_folded[si], ev_folded, ei)
                if ev_run > max_group:
                    relax(si + 1, ei + ev_run, 0.055, 0, 0, 0, ev_run - 1)
                src_run = _exact_run_length(ev_folded[ei], src_folded, si)
                if src_run > max_group:
                    relax(si + src_run, ei + 1, 0.055, 0, 0, 0, src_run - 1)

                # Numeric/currency token absorbing spoken number run up to 12 ASR words
                if _HAS_DIGIT_RE.search(src[si]["text"]):
                    k = ei
                    while k < e_len and (k - ei) < 12 and _is_spoken_num(heard[k]["word"]):
                        k += 1
                    run_n = k - ei
                    if run_n > max_group:
                        relax(si + 1, ei + run_n, 0.12 + 0.015 * (run_n - 1), 0, 0, 0, run_n - 1)
                    # Also absorb trailing currency word when paired with digit+symbol token
                    if (
                        run_n >= 1
                        and _SYMBOL_IN_TOKEN_RE.search(src[si]["text"])
                        and k < e_len
                        and ev_folded[k] in _SYMBOL_SPOKEN
                    ):
                        relax(si + 1, k + 1, 0.12 + 0.015 * run_n, 0, 0, 0, run_n)

            # Source omission (ASR dropped a word)
            if si < s_len:
                relax(si + 1, ei, 0.55, 0, 1, 0, 0)
            # Evidence insertion (ASR hallucinated or ad-libbed a word)
            if ei < e_len:
                relax(si, ei + 1, 0.45, 0, 0, 1, 0)

    # Backtrack optimal path
    end_cell = dp[s_len][e_len]
    assert end_cell is not None
    total_cost = end_cell[0]
    mean_cost = total_cost / max(1, s_len)

    pairs: list[tuple[int, int, int, int]] = []
    si, ei = s_len, e_len
    while si > 0 or ei > 0:
        cell = dp[si][ei]
        assert cell is not None
        psi, pei = cell[5], cell[6]
        pairs.append((psi, si, pei, ei))
        si, ei = psi, pei
    pairs.reverse()

    # Assign spoken token intervals from paired ASR spans
    spoken_times: list[tuple[float, float] | None] = [None] * s_len
    for s0, s1, e0, e1 in pairs:
        if s1 > s0 and e1 > e0:
            span_start = heard[e0]["start"]
            span_end = heard[e1 - 1]["end"]
            count = s1 - s0
            step = (span_end - span_start) / count if count > 0 else 0.0
            for offset in range(count):
                ts = round(span_start + offset * step, 3)
                te = round(span_start + (offset + 1) * step, 3) if offset + 1 < count else round(span_end, 3)
                spoken_times[s0 + offset] = (ts, max(ts, te))

    # Interpolate any omitted spoken tokens smoothly between neighbors
    resolved_times = _fill_omitted_times(spoken_times, duration_s=inferred_dur)

    # On unmarked plain scripts, if the take strayed badly from the line (high mean cost & low match),
    # keep the ASR words untouched (preserving legacy `spelled()` off-script safety).
    if not parsed["has_markup"] and mean_cost > 0.48:
        return {
            "matched": False,
            "mean_cost": round(mean_cost, 4),
            "words": list(asr_words),
            "spoken_times": resolved_times,
            "anchors": project_anchors(parsed, resolved_times, duration_s=inferred_dur),
            "parsed": parsed,
        }

    return _materialize_alignment(parsed, resolved_times, heard, mean_cost=mean_cost, duration_s=inferred_dur)


def _fill_omitted_times(raw_times: list[tuple[float, float] | None], *, duration_s: float) -> list[tuple[float, float]]:
    n = len(raw_times)
    if n == 0:
        return []
    out: list[tuple[float, float] | None] = list(raw_times)
    i = 0
    while i < n:
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < n and out[j] is None:
            j += 1
        prev_t = out[i - 1][1] if i > 0 and out[i - 1] is not None else 0.0
        next_t = out[j][0] if j < n and out[j] is not None else max(prev_t, duration_s)
        span = max(0.0, next_t - prev_t)
        cnt = j - i
        for k in range(cnt):
            s = round(prev_t + (span * k) / cnt, 3)
            e = round(prev_t + (span * (k + 1)) / cnt, 3)
            out[i + k] = (s, max(s, e))
        i = j
    return [t if t is not None else (0.0, 0.0) for t in out]


def _materialize_alignment(
    parsed: dict,
    spoken_times: list[tuple[float, float]],
    heard: list[dict],
    *,
    mean_cost: float,
    duration_s: float,
) -> dict:
    words_out: list[dict] = []
    for unit in parsed["display_units"]:
        s_idx = unit["spoken_start"]
        e_idx = max(s_idx + 1, unit["spoken_end"]) - 1
        if s_idx >= len(spoken_times):
            continue
        e_idx = min(e_idx, len(spoken_times) - 1)
        t_start = spoken_times[s_idx][0]
        t_end = max(t_start, spoken_times[e_idx][1])
        entry: dict = {
            "word": unit["text"],
            "start": round(t_start, 3),
            "end": round(t_end, 3),
        }
        if unit.get("emphasis"):
            entry["emphasis"] = True
        if unit.get("role"):
            entry["role"] = unit["role"]
        if unit.get("cue_break"):
            entry["cue_break"] = True
        words_out.append(entry)

    anchors = project_anchors(parsed, spoken_times, duration_s=duration_s)
    return {
        "matched": True,
        "mean_cost": round(mean_cost, 4),
        "words": words_out,
        "spoken_times": spoken_times,
        "anchors": anchors,
        "parsed": parsed,
    }


def _boundary_time(idx: int, affinity: str, spoken_times: list[tuple[float, float]], *, duration_s: float) -> float:
    n = len(spoken_times)
    if n == 0:
        return 0.0
    if affinity == "prev":
        if idx <= 0:
            return 0.0
        return round(spoken_times[min(idx - 1, n - 1)][1], 3)
    # affinity == "next"
    if idx >= n:
        return round(max(duration_s, spoken_times[-1][1]), 3)
    return round(spoken_times[max(0, idx)][0], 3)


def project_anchors(parsed: dict, spoken_times: list[tuple[float, float]], *, duration_s: float = 0.0) -> dict:
    """Project parsed Selections and Moments onto timeline seconds using aligned spoken-token times."""
    n = len(spoken_times)
    eff_dur = max(float(duration_s or 0.0), spoken_times[-1][1] if n else 0.0)

    sel_out: dict[str, dict[str, float]] = {}
    for name, info in (parsed.get("selections") or {}).items():
        t0 = _boundary_time(info["start_idx"], info["start_affinity"], spoken_times, duration_s=eff_dur)
        t1 = _boundary_time(info["end_idx"], info["end_affinity"], spoken_times, duration_s=eff_dur)
        if t1 < t0:
            t1 = t0
        sel_out[name] = {"start": round(t0, 3), "end": round(t1, 3)}

    mom_out: dict[str, float] = {}
    for name, info in (parsed.get("moments") or {}).items():
        mom_out[name] = round(
            _boundary_time(info["idx"], info["affinity"], spoken_times, duration_s=eff_dur),
            3,
        )

    return {"selections": sel_out, "moments": mom_out}


def estimate_anchors(parsed: dict, *, duration_s: float = 0.0) -> dict:
    """Proportional word-count fallback projection when ASR timestamps are not yet available."""
    tokens = parsed.get("spoken_tokens") or []
    n = len(tokens)
    total = float(duration_s) if duration_s and duration_s > 0.0 else max(0.5, round(n / 2.6, 3))
    if n == 0:
        return {"spoken_times": [], "anchors": {"selections": {}, "moments": {}}}
    weights = [max(2, len(t.get("folded") or t.get("text") or "a")) for t in tokens]
    w_sum = float(sum(weights))
    spoken_times: list[tuple[float, float]] = []
    cur = 0.0
    for w in weights:
        dur = total * (w / w_sum)
        nxt = min(total, cur + dur)
        spoken_times.append((round(cur, 3), round(max(cur, nxt), 3)))
        cur = nxt
    return {
        "spoken_times": spoken_times,
        "anchors": project_anchors(parsed, spoken_times, duration_s=total),
    }


def resolve_window(
    entry: dict,
    anchors: dict | None,
    *,
    default_duration_s: float = 2.0,
) -> tuple[float | None, float | None, str | None]:
    """Resolve optional `during_selection` or `at_moment` on a visual/beat dict to `(start, end, anchor_ref)`.

    Returns `(None, None, None)` when the entry specifies no semantic anchor.
    """
    if not isinstance(entry, dict) or not isinstance(anchors, dict):
        return None, None, None
    sels = anchors.get("selections") or {}
    moms = anchors.get("moments") or {}
    offset = float(entry.get("offset_s") or 0.0)

    sel_name = entry.get("during_selection")
    if isinstance(sel_name, str) and sel_name.strip():
        key = sel_name.strip()
        win = sels.get(key)
        if isinstance(win, dict):
            pad_s = float(entry.get("pad_start_s") or 0.0)
            pad_e = float(entry.get("pad_end_s") or 0.0)
            t0 = round(max(0.0, float(win["start"]) + offset - pad_s), 3)
            t1 = round(max(t0 + 0.05, float(win["end"]) + offset + pad_e), 3)
            return t0, t1, f"selection:{key}"
        return None, None, f"missing_selection:{key}"

    mom_name = entry.get("at_moment")
    if isinstance(mom_name, str) and mom_name.strip():
        key = mom_name.strip()
        inst = moms.get(key)
        if isinstance(inst, (int, float)):
            t0 = round(max(0.0, float(inst) + offset), 3)
            dur = float(entry.get("duration_s") or entry.get("seconds") or default_duration_s)
            t1 = round(t0 + max(0.05, dur), 3)
            return t0, t1, f"moment:{key}"
        return None, None, f"missing_moment:{key}"

    return None, None, None


def resolve_instant(entry: dict, anchors: dict | None) -> tuple[float | None, str | None]:
    """Resolve optional `at_moment` or `hit_moment` (or start of `during_selection`) on an SFX entry to `(at_s, anchor_ref)`."""
    if not isinstance(entry, dict) or not isinstance(anchors, dict):
        return None, None
    moms = anchors.get("moments") or {}
    sels = anchors.get("selections") or {}
    offset = float(entry.get("offset_s") or 0.0)

    mom_name = entry.get("at_moment") or entry.get("hit_moment")
    if isinstance(mom_name, str) and mom_name.strip():
        key = mom_name.strip()
        inst = moms.get(key)
        if isinstance(inst, (int, float)):
            return round(max(0.0, float(inst) + offset), 3), f"moment:{key}"
        return None, f"missing_moment:{key}"

    sel_name = entry.get("during_selection")
    if isinstance(sel_name, str) and sel_name.strip():
        key = sel_name.strip()
        win = sels.get(key)
        if isinstance(win, dict):
            return round(max(0.0, float(win["start"]) + offset), 3), f"selection:{key}"
        return None, f"missing_selection:{key}"

    return None, None


def find_plan_script(plan: dict) -> str | None:
    """Locate the authoritative annotated script text in a plan (`edit.script` -> `speech.says` -> `voice.text`)."""
    if not isinstance(plan, dict):
        return None
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    if isinstance(edit.get("script"), str) and edit["script"].strip():
        return edit["script"]
    if isinstance(plan.get("script"), str) and plan["script"].strip():
        return plan["script"]
    items = plan.get("items") or ()
    for kind, key in (("speech", "says"), ("voice", "text"), ("video", "says")):
        for item in items:
            if isinstance(item, dict) and item.get("job") == kind:
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    if "@{" in val or "||" in val or ("<" in val and ("|" in val or ">" in val)):
                        return val
    # Fallback to first plain speech.says or voice.text if no marked script exists
    for kind, key in (("speech", "says"), ("voice", "text")):
        for item in items:
            if isinstance(item, dict) and item.get("job") == kind:
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    return val
    return None


def collect_anchor_refs(plan: dict) -> list[dict]:
    """Collect every `during_selection` and `at_moment` reference across `edit` visuals, beats, joins, and audio.sfx."""
    refs: list[dict] = []
    if not isinstance(plan, dict):
        return refs

    def scan_block(block: dict, prefix: str) -> None:
        for coll_name in ("visuals", "beats", "joins"):
            raw_list = block.get(coll_name)
            if not isinstance(raw_list, list):
                continue
            for idx, entry in enumerate(raw_list):
                if not isinstance(entry, dict):
                    continue
                if isinstance(entry.get("during_selection"), str) and entry["during_selection"].strip():
                    refs.append({
                        "kind": "selection",
                        "name": entry["during_selection"].strip(),
                        "field": f"{prefix}.{coll_name}[{idx}].during_selection",
                    })
                if isinstance(entry.get("at_moment"), str) and entry["at_moment"].strip():
                    refs.append({
                        "kind": "moment",
                        "name": entry["at_moment"].strip(),
                        "field": f"{prefix}.{coll_name}[{idx}].at_moment",
                    })
                if coll_name == "beats":
                    wvars = entry.get("widget_vars") if isinstance(entry.get("widget_vars"), dict) else {}
                    for vkey, vval in wvars.items():
                        if not isinstance(vval, list):
                            continue
                        for jdx, item in enumerate(vval):
                            if not isinstance(item, dict):
                                continue
                            if isinstance(item.get("during_selection"), str) and item["during_selection"].strip():
                                refs.append({
                                    "kind": "selection",
                                    "name": item["during_selection"].strip(),
                                    "field": f"{prefix}.beats[{idx}].widget_vars.{vkey}[{jdx}].during_selection",
                                })
                            if isinstance(item.get("at_moment"), str) and item["at_moment"].strip():
                                refs.append({
                                    "kind": "moment",
                                    "name": item["at_moment"].strip(),
                                    "field": f"{prefix}.beats[{idx}].widget_vars.{vkey}[{jdx}].at_moment",
                                })
        audio_blk = block.get("audio")
        if isinstance(audio_blk, dict) and isinstance(audio_blk.get("sfx"), list):
            for idx, entry in enumerate(audio_blk["sfx"]):
                if not isinstance(entry, dict):
                    continue
                for named in ("at_moment", "hit_moment"):
                    if isinstance(entry.get(named), str) and entry[named].strip():
                        refs.append({
                            "kind": "moment",
                            "name": entry[named].strip(),
                            "field": f"{prefix}.audio.sfx[{idx}].{named}",
                        })
                if isinstance(entry.get("during_selection"), str) and entry["during_selection"].strip():
                    refs.append({
                        "kind": "selection",
                        "name": entry["during_selection"].strip(),
                        "field": f"{prefix}.audio.sfx[{idx}].during_selection",
                    })

    edit = plan.get("edit")
    if isinstance(edit, dict):
        scan_block(edit, "edit")
        if isinstance(edit.get("chapters"), list):
            for idx, ch in enumerate(edit["chapters"]):
                if isinstance(ch, dict):
                    scan_block(ch, f"edit.chapters[{idx}]")
    return refs
