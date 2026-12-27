"""AI-native static creative composition, copy/CTA craft lint, quiet re-render briefs, and visual verify logic.

Reads every preset, archetype, vertical director brief, copy/CTA banlist, dialect guard, and
visual-verify schema declaratively from `packs/static/*.yaml` via `core/data.py`. Zero hardcoded
provider, model, style, format, sheet, size, layout, or font names live in this module.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from core import data

STATIC_COMPOSE_TASK = "static.compose"
STATIC_VERIFY_TASK = "static.verify"
IMAGE_MODES = ("photo", "compose", "rerender")
LOGO_CORNERS = ("auto", "top-center", "top-right", "top-left", "bottom-center", "bottom-right", "bottom-left")
LOGO_ONLY_DEFECTS = frozenset({"logo_collision_or_edge_clip", "logo_absent", "logo_misaligned_with_layout"})


def _shape_is_tall(shape: str | None) -> bool:
    raw = str(shape or "").strip()
    if ":" not in raw:
        return False
    try:
        w_str, h_str = raw.split(":", 1)
        w_val, h_val = float(w_str), float(h_str)
        return w_val > 0 and (h_val / w_val) >= 1.45
    except ValueError:
        return False


def resolve_logo_slot(
    item: dict[str, Any] | None,
    *,
    panel_logo_placement: str | None = None,
    safe_top_pct: float = 0.0,
) -> str:
    """Resolve the layout-aligned logo target slot without blindly forcing centered compositions to a side corner."""
    comp = item.get("composition") if isinstance(item, dict) and isinstance(item.get("composition"), dict) else {}
    for candidate in (panel_logo_placement, comp.get("logo_placement")):
        val = str(candidate or "").strip().lower()
        if val in LOGO_CORNERS and val != "auto":
            return val
    cues = " ".join(
        str(x or "")
        for x in (
            comp.get("typography"),
            comp.get("concept"),
            (item.get("seen") if isinstance(item, dict) else ""),
        )
    ).lower()
    wants_left = bool(re.search(r"\b(?:left[\s-]aligned|flush[\s-]left|top[\s-]left)\b", cues))
    wants_right = bool(re.search(r"\b(?:right[\s-]aligned|flush[\s-]right|top[\s-]right)\b", cues))
    wants_center = bool(re.search(r"\b(?:center(?:ed)?|centred|symmetr\w*|top[\s-]center|central\s+axis)\b", cues))
    if wants_left and not wants_center:
        return "top-left"
    if wants_right and not wants_center:
        return "top-right"
    shape = item.get("shape") if isinstance(item, dict) else None
    if wants_center or _shape_is_tall(shape) or float(safe_top_pct or 0.0) >= 10.0:
        return "top-center"
    return "top-right"


def _calm_zone_directive(
    slot: str,
    *,
    safe_top_pct: float = 0.0,
    safe_bottom_pct: float = 0.0,
) -> str:
    """Build an explicit negative-space reserve instruction matched to the chosen logo slot and safe-zone margin."""
    top_pct = max(0.0, float(safe_top_pct or 0.0))
    bot_pct = max(0.0, float(safe_bottom_pct or 0.0))
    if slot == "top-center":
        reserve = max(16, min(30, round(top_pct + 9.5)))
        if top_pct >= 10.0:
            return (
                f"Reserve an open, calm header band across the top {reserve}% of the canvas "
                f"(above {round(top_pct)}% is platform UI chrome; start the headline cleanly below {reserve}% from the top edge) "
                "so the centered brand mark sits on the headline's vertical axis with generous breathing space."
            )
        return (
            f"Reserve an open, calm centered header band across the top {reserve}% of the canvas "
            f"(start the headline cleanly below {reserve}% from the top edge) so the brand mark aligns on the headline's center axis."
        )
    if slot == "bottom-center":
        reserve = max(16, min(30, round(bot_pct + 9.5)))
        return (
            f"Reserve an open, calm centered footer band across the bottom {reserve}% of the canvas "
            f"(finish copy cleanly above the bottom {reserve}%) so the brand mark sits centered with clear breathing room."
        )
    if slot.startswith("top-") and top_pct >= 10.0:
        reserve = max(18, min(28, round(top_pct + 9.0)))
        return (
            f"Respect the top {round(top_pct)}% platform UI margin and keep the {slot} zone below it "
            f"(within the top {reserve}%) calm, natural, and completely clear of headlines."
        )
    if slot.startswith("bottom-") and bot_pct >= 10.0:
        reserve = max(18, min(30, round(bot_pct + 9.0)))
        return (
            f"Respect the bottom {round(bot_pct)}% platform UI margin and keep the {slot} zone above it "
            f"(within the bottom {reserve}%) calm and completely clear of text."
        )
    return f"Keep the {slot} corner calm, natural, and completely clear of headlines or badges."


def is_logo_only_failure(verdict_info: dict[str, Any] | None) -> bool:
    """True when every never-ship failure on a static output is solely a code-composited logo placement issue."""
    if not isinstance(verdict_info, dict):
        return False
    reasons = [str(r) for r in (verdict_info.get("never_ship_reasons") or ()) if r]
    return bool(reasons) and all(r in LOGO_ONLY_DEFECTS for r in reasons)

_HEX_CODE_RE = re.compile(r"#(?:[0-9a-f]{8}|[0-9a-f]{6})\b", re.I)
_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_EDGE_PUNCT_RE = re.compile(r"^[\s\u2190-\u21ff\u2500-\u27bf.,;:!?\"'«»„“”]+|[\s\u2190-\u21ff\u2500-\u27bf.,;:!?\"'«»„“”]+$")


def sanitize_copy_line(line: str | None) -> str:
    """Strip stray 6/8-hex CSS color machine tokens from copy while preserving short hashtags/years."""
    raw = str(line or "")
    if not raw:
        return ""
    stripped = _HEX_CODE_RE.sub("", raw)
    if stripped == raw:
        return raw.strip()
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", stripped)
    cleaned = re.sub(r" {2,}", " ", cleaned)
    return cleaned.strip()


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


def _strip_stress_markup(text: str | None) -> str:
    """Unwrap inline `*stress*` emphasis markers without removing standalone asterisks."""
    return _STRESS_MARK_RE.sub(r"\1", str(text or ""))


def _norm_nfc(text: str | None) -> str:
    """Accent-preserving NFC normalization (keeps č, ć, š, ž, đ distinct from ASCII, strips `*stress*`, folds quotes/dashes)."""
    clean = unicodedata.normalize("NFC", _strip_stress_markup(text)).translate(_TYPO_TRANS).strip().lower()
    clean = _EDGE_PUNCT_RE.sub("", clean)
    return re.sub(r"\s+", " ", clean)


def _tokens_nfc(text: str | None) -> list[str]:
    return _WORD_RE.findall(_norm_nfc(text))


def check_dialect_ijekavian(text: str | None) -> list[dict[str, str]]:
    """Return unambiguous ekavian words found inside `text` when ijekavian is required."""
    rules = data.static_copy_rules()
    leaks_map = rules.get("bhs_ekavian_leaks") or {}
    if not isinstance(leaks_map, dict) or not text:
        return []
    found: list[dict[str, str]] = []
    seen: set[str] = set()
    for tok in _tokens_nfc(text):
        replacement = leaks_map.get(tok)
        if isinstance(replacement, str) and replacement and replacement != tok and tok not in seen:
            seen.add(tok)
            found.append({"found": tok, "expected": replacement})
    return found


def _collect_copy_strings(comp: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract every human-readable copy string from a `composition` spec with its field label."""
    pairs: list[tuple[str, str]] = []
    for key in ("headline", "subline", "cta", "price", "was_price", "domain"):
        val = comp.get(key)
        if isinstance(val, str) and val.strip():
            pairs.append((key, val.strip()))
    for idx, step in enumerate(comp.get("steps") or ()):
        if isinstance(step, str) and step.strip():
            pairs.append((f"steps[{idx}]", step.strip()))
    for idx, row in enumerate(comp.get("comparison_rows") or ()):
        if isinstance(row, list):
            for col_i, cell in enumerate(row):
                if isinstance(cell, str) and cell.strip():
                    pairs.append((f"comparison_rows[{idx}][{col_i}]", cell.strip()))
    for idx, line in enumerate(comp.get("requester_lines") or ()):
        if isinstance(line, str) and line.strip():
            pairs.append((f"requester_lines[{idx}]", line.strip()))
    return pairs


def lint_copy(
    composition: dict[str, Any] | None,
    *,
    language: str = "en",
    dialect: str = "",
    pinned_lines: list[str] | tuple[str, ...] = (),
    item_id: str = "",
) -> list[dict[str, Any]]:
    """Run non-blocking Copy & CTA Craft lint (EN + BHS bans, headline clichés, ijekavian guard)."""
    if not isinstance(composition, dict) or not composition:
        return []
    rules = data.static_copy_rules()
    warnings: list[dict[str, Any]] = []
    pinned = {_norm_nfc(p) for p in (*pinned_lines, *(composition.get("pinned_lines") or ())) if isinstance(p, str) and p.strip()}

    headline = str(composition.get("headline") or "").strip()
    subline = str(composition.get("subline") or "").strip()
    cta = str(composition.get("cta") or "").strip()

    if headline:
        if len(headline) > 80:
            warnings.append({
                "code": "static_headline_long",
                "message": f"Static headline on `{item_id or 'item'}` is {len(headline)} chars (aim for <= 80 chars, 3-8 punchy words).",
                **({"item": item_id} if item_id else {}),
            })
        h_norm = _norm_nfc(headline)
        if h_norm not in pinned:
            for pat in rules.get("banned_headline_cliches") or ():
                if isinstance(pat, str) and re.search(pat, h_norm, re.I):
                    warnings.append({
                        "code": "static_headline_cliche",
                        "message": f"Headline `{headline}` uses a generic AI ad cliché. Replace with a concrete human truth or sharp payoff.",
                        **({"item": item_id} if item_id else {}),
                    })
                    break

    if subline and len(subline) > 72:
        warnings.append({
            "code": "static_subline_long",
            "message": f"Static subline on `{item_id or 'item'}` is {len(subline)} chars (keep supporting lines concise, ideally <= 56 chars).",
            **({"item": item_id} if item_id else {}),
        })

    if cta:
        cta_norm = _norm_nfc(cta)
        if cta_norm not in pinned:
            banned_block = rules.get("banned_ctas") or {}
            banned_all: set[str] = set()
            if isinstance(banned_block, dict):
                for group in banned_block.values():
                    if isinstance(group, list):
                        banned_all.update(_norm_nfc(entry) for entry in group if isinstance(entry, str))
            if cta_norm in banned_all:
                warnings.append({
                    "code": "static_generic_cta",
                    "message": (
                        f"CTA `{cta}` is a generic stock button that any rival could run. "
                        "Rewrite as a concrete 2-4 word brand-specific next step or omit CTA."
                    ),
                    **({"item": item_id} if item_id else {}),
                })
            elif not re.search(r"\d", cta_norm):
                for pat in rules.get("banned_cta_templates") or ():
                    if isinstance(pat, str) and re.fullmatch(pat, cta_norm, re.I):
                        warnings.append({
                            "code": "static_generic_cta_template",
                            "message": (
                                f"CTA `{cta}` follows a generic verb template that fails the rival substitution test. "
                                "Tie the button to a concrete product/brand action or omit CTA."
                            ),
                            **({"item": item_id} if item_id else {}),
                        })
                        break

    # Hex color leak check in any copy line
    for field_name, text in _collect_copy_strings(composition):
        if _HEX_CODE_RE.search(text):
            warnings.append({
                "code": "static_hex_in_copy",
                "message": f"Copy field `{field_name}` contains a raw hex code (`{text}`); strip machine codes from visible copy.",
                **({"item": item_id} if item_id else {}),
            })

    # Warn if `comparison_rows` is mis-shaped instead of silently dropping rows!
    raw_rows = composition.get("comparison_rows")
    if raw_rows is not None:
        if not isinstance(raw_rows, list) or any(
            not isinstance(r, list) or not any(isinstance(c, str) and c.strip() for c in r)
            for r in raw_rows
        ):
            warnings.append({
                "code": "static_comparison_rows_shape",
                "message": (
                    "`composition.comparison_rows` must be a list of keyless 2-element string arrays "
                    '(e.g. `[["Old way", "New way"], ["$12/day", "$0 roaming"]]`) — dict rows or bare strings are ignored '
                    "so JSON keys never leak as table headers."
                ),
                **({"item": item_id} if item_id else {}),
            })

    # Warn on unrecognized composition keys so copy fields are never silently dropped!
    known_comp_keys = frozenset({
        "headline", "subline", "cta", "price", "domain", "steps", "comparison_rows",
        "requester_lines", "pinned_lines", "props", "typography", "palette", "mood",
        "layout_hint", "badge", "visual_focus", "background", "camera", "lighting",
        "subject", "offer", "proof_note", "style_notes", "scene", "accent_word",
        "header", "footer", "subheadline", "tagline", "bullets", "caption",
    })
    unknown_keys = sorted(k for k in composition if isinstance(k, str) and k not in known_comp_keys)
    if unknown_keys:
        warnings.append({
            "code": "static_unknown_composition_key",
            "message": (
                f"Unrecognized `composition` key(s) ignored: {', '.join(unknown_keys)}. "
                "Use standard copy keys: `headline`, `subline`, `cta`, `price`, `domain`, `steps`, "
                "`comparison_rows` (list of string arrays), `requester_lines`."
            ),
            **({"item": item_id} if item_id else {}),
        })

    # Strict ijekavian dialect check when Account declares ijekavian (Montenegrin / BHS)
    if str(dialect or "").strip().lower() == "ijekavian":
        for field_name, text in _collect_copy_strings(composition):
            leaks = check_dialect_ijekavian(text)
            if leaks:
                pairs_txt = ", ".join(f"`{lk['found']}` -> `{lk['expected']}`" for lk in leaks)
                warnings.append({
                    "code": "static_bhs_ekavian_leak",
                    "message": f"Field `{field_name}` contains ekavian form(s) on an ijekavian Account: {pairs_txt}.",
                    **({"item": item_id} if item_id else {}),
                })

    return warnings


def family_for_preset(preset_doc: dict[str, Any] | None) -> str:
    """Resolve the composition family slug for a preset doc from `packs/static/archetypes.yaml`."""
    arch_doc = data.static_archetypes()
    mapping = arch_doc.get("archetype_to_family") or {}
    if isinstance(preset_doc, dict):
        arch = preset_doc.get("archetype")
        if isinstance(arch, str) and arch in mapping:
            return str(mapping[arch])
    return "lifestyle"


def is_graphic_preset(preset_doc: dict[str, Any] | None, composition: dict[str, Any] | None = None) -> bool:
    """Whether a static composition renders as a designed graphic rather than a full-bleed photograph."""
    if isinstance(composition, dict):
        explicit = str(composition.get("look") or "").strip().lower()
        if explicit == "graphic":
            return True
        if explicit == "photo":
            return False
    if isinstance(preset_doc, dict) and str(preset_doc.get("look") or "").strip().lower() == "graphic":
        return True
    family = family_for_preset(preset_doc)
    arch_doc = data.static_archetypes()
    return family in (arch_doc.get("type_led_families") or ())


def _look_line(preset_doc: dict[str, Any] | None, composition: dict[str, Any] | None) -> str:
    arch_doc = data.static_archetypes()
    looks = arch_doc.get("family_looks") or {}
    if isinstance(preset_doc, dict):
        if preset_doc.get("crude") or preset_doc.get("product_view") or preset_doc.get("stated_items") or preset_doc.get("property"):
            return ""
        if preset_doc.get("creator_post"):
            return str(looks.get("creator") or "")
        if preset_doc.get("found_snapshot"):
            return str(looks.get("snapshot") or "")
        arch = preset_doc.get("archetype")
        if isinstance(arch, str) and arch in (arch_doc.get("coarse_archetypes") or ()):
            return ""
    family = family_for_preset(preset_doc)
    return str(looks.get(family) or "")


def _clean_copy_block(comp: dict[str, Any], preset_doc: dict[str, Any] | None) -> dict[str, Any]:
    """Return sanitized on-image copy dict ready for the Art Director Spec JSON."""
    if comp.get("no_text") or (isinstance(preset_doc, dict) and preset_doc.get("deliverable") == "photo"):
        return {}
    out: dict[str, Any] = {}
    for key in ("headline", "subline", "price", "was_price", "domain"):
        val = sanitize_copy_line(comp.get(key))
        if val:
            out[key] = val
    cta = sanitize_copy_line(comp.get("cta"))
    if cta and not comp.get("no_cta"):
        out["cta"] = cta
    steps = [sanitize_copy_line(s) for s in (comp.get("steps") or ()) if isinstance(s, str) and sanitize_copy_line(s)]
    if steps:
        out["steps"] = steps
    # Comparison rows stay as keyless 2-element arrays so JSON keys never leak as table headers
    rows = []
    for row in comp.get("comparison_rows") or ():
        if isinstance(row, list):
            clean_row = [sanitize_copy_line(c) for c in row if isinstance(c, str) and sanitize_copy_line(c)]
            if clean_row:
                rows.append(clean_row)
    if rows:
        out["comparison_rows"] = rows
    req_lines = [sanitize_copy_line(l) for l in (comp.get("requester_lines") or ()) if isinstance(l, str) and sanitize_copy_line(l)]
    if req_lines:
        out["requester_lines"] = req_lines
    return out


def build_ad_plan(
    item: dict[str, Any],
    *,
    brand: str,
    colours: dict[str, str],
    preset_doc: dict[str, Any] | None,
    vertical_doc: dict[str, Any] | None,
    draw_logo: bool,
    logo_will_composite: bool,
    ref_roles: list[dict[str, str]],
    language: str = "en",
    dialect: str = "",
    panel_logo_placement: str | None = None,
    safe_top_pct: float = 0.0,
) -> dict[str, Any]:
    """Assemble the structured JSON Art Director Spec passed to the AI-native image composer."""
    comp = item.get("composition") if isinstance(item.get("composition"), dict) else {}
    palette = dict(colours)
    if isinstance(comp.get("palette"), dict):
        for k, v in comp["palette"].items():
            if isinstance(k, str) and isinstance(v, str) and v.strip():
                palette[k] = v.strip()

    spec: dict[str, Any] = {
        "brand": str(brand or "").strip(),
        "shape": str(item.get("shape") or "1:1"),
        "language": str(language or "en"),
        "palette": palette,
        "scene": str(item.get("seen") or "").strip(),
    }
    if dialect:
        spec["dialect"] = str(dialect)
    if isinstance(preset_doc, dict) and preset_doc.get("id"):
        spec["preset"] = preset_doc["id"]
        if preset_doc.get("archetype"):
            spec["archetype"] = preset_doc["archetype"]
        if preset_doc.get("step_marks"):
            spec["step_marks"] = preset_doc["step_marks"]
    if isinstance(vertical_doc, dict) and vertical_doc.get("id"):
        spec["vertical"] = vertical_doc["id"]
    if comp.get("human_truth"):
        spec["human_truth"] = str(comp["human_truth"]).strip()
    if comp.get("concept"):
        spec["concept"] = str(comp["concept"]).strip()

    copy_block = _clean_copy_block(comp, preset_doc)
    if copy_block:
        spec["copy"] = copy_block
    if comp.get("typography"):
        spec["typography"] = str(comp["typography"]).strip()
    if comp.get("product_treatment"):
        spec["product_treatment"] = str(comp["product_treatment"]).strip()
    props = [str(p).strip() for p in (comp.get("props") or ()) if isinstance(p, str) and str(p).strip()]
    if props:
        spec["props"] = props

    # Logo lane discipline: ONLY include logo placement when draw_logo is True; NEVER emit
    # a reserved_empty_corner key (which primes white placeholder boxes).
    if draw_logo and not logo_will_composite:
        spec["logo_placement"] = resolve_logo_slot(
            item, panel_logo_placement=panel_logo_placement, safe_top_pct=safe_top_pct
        )
    elif logo_will_composite and float(safe_top_pct or 0.0) >= 10.0:
        slot = resolve_logo_slot(
            item, panel_logo_placement=panel_logo_placement, safe_top_pct=safe_top_pct
        )
        if slot == "top-center":
            reserve = max(20, min(30, round(float(safe_top_pct) + 10.5)))
            spec["headline_vertical_start"] = f"below top {reserve}% of canvas (clean calm sky/ground above)"

    if ref_roles:
        spec["references"] = [
            f"Image {idx}: {ref['role']} ({ref['label']})"
            for idx, ref in enumerate(ref_roles, 1)
        ]
    return spec


def build_compose_prompt(
    item: dict[str, Any],
    *,
    brand: str,
    colours: dict[str, str],
    style_words: str = "",
    preset_doc: dict[str, Any] | None = None,
    vertical_doc: dict[str, Any] | None = None,
    draw_logo: bool = False,
    logo_will_composite: bool = False,
    ref_roles: list[dict[str, str]] = (),
    has_people: bool = False,
    language: str = "en",
    dialect: str = "",
    is_thumbnail: bool = False,
    panel_logo_placement: str | None = None,
    safe_top_pct: float = 0.0,
    safe_bottom_pct: float = 0.0,
) -> str:
    """Compile a complete contradiction-free AI-native Art Director Spec prompt (`mode: compose`)."""
    comp = item.get("composition") if isinstance(item.get("composition"), dict) else {}
    arch_doc = data.static_archetypes()
    rules = arch_doc.get("compose_rules") or {}

    ad_plan = build_ad_plan(
        item,
        brand=brand,
        colours=colours,
        preset_doc=preset_doc,
        vertical_doc=vertical_doc,
        draw_logo=draw_logo,
        logo_will_composite=logo_will_composite,
        ref_roles=list(ref_roles),
        language=language,
        dialect=dialect,
        panel_logo_placement=panel_logo_placement,
        safe_top_pct=safe_top_pct,
    )

    sections: list[str] = []
    if rules.get("preamble"):
        sections.append(str(rules["preamble"]).strip())

    # Vertical Creative Director guidance (subordinate to preset & brief)
    if isinstance(vertical_doc, dict):
        hero = str(vertical_doc.get("hero") or "").strip()
        mood = str(vertical_doc.get("mood") or "").strip()
        traps = [str(t).strip() for t in (vertical_doc.get("traps") or ()) if isinstance(t, str) and str(t).strip()]
        v_lines = [f"VERTICAL CRAFT ({vertical_doc.get('label', vertical_doc.get('id', ''))}):"]
        if hero:
            v_lines.append(f"- Visual hero: {hero}")
        if mood:
            v_lines.append(f"- Surface & mood: {mood}")
        if traps:
            v_lines.append(f"- Avoid category traps: {'; '.join(traps[:4])}.")
        sections.append("\n".join(v_lines))

    # Preset commitment & look cue
    if isinstance(preset_doc, dict):
        p_note = str(preset_doc.get("note") or "").strip()
        p_line = str(preset_doc.get("render_line") or "").strip()
        if p_note:
            sections.append(f"PRESET DIRECTION ({preset_doc.get('label', preset_doc.get('id', ''))}): {p_note}")
        if p_line:
            sections.append(p_line)
    look = _look_line(preset_doc, comp)
    if look:
        sections.append(look)

    # Structured Art Director Spec JSON
    sections.append("ART DIRECTOR SPEC (JSON):\n" + json.dumps(ad_plan, ensure_ascii=False, indent=2))

    # Contradiction-free composition locks
    locks: list[str] = []
    if not (isinstance(preset_doc, dict) and (preset_doc.get("screenshot") or preset_doc.get("snapshots"))):
        if rules.get("full_frame"):
            locks.append(str(rules["full_frame"]))
    if ad_plan.get("copy"):
        if rules.get("copy_verbatim"):
            locks.append(str(rules["copy_verbatim"]))
    elif rules.get("copy_none"):
        locks.append(str(rules["copy_none"]))

    # Logo lane swap
    if draw_logo and not logo_will_composite:
        if rules.get("logo_draw"):
            locks.append(str(rules["logo_draw"]))
    elif logo_will_composite:
        slot = resolve_logo_slot(item, panel_logo_placement=panel_logo_placement, safe_top_pct=safe_top_pct)
        calm_line = _calm_zone_directive(slot, safe_top_pct=safe_top_pct, safe_bottom_pct=safe_bottom_pct)
        if rules.get("logo_composite_later"):
            locks.append(str(rules["logo_composite_later"]) + " " + calm_line)
        else:
            locks.append(calm_line)
    elif rules.get("logo_none"):
        locks.append(str(rules["logo_none"]))

    # Product / subject lock swap
    has_subject_ref = any(r.get("kind") in ("product", "property", "reference") for r in ref_roles)
    if has_subject_ref:
        pview = (preset_doc or {}).get("product_view") if isinstance(preset_doc, dict) else None
        key = {"macro": "product_macro", "opened": "product_opened", "hidden": "product_hidden"}.get(str(pview or ""), "product_lock")
        if rules.get(key):
            locks.append(str(rules[key]))

    # People lock swap
    if isinstance(preset_doc, dict) and preset_doc.get("drawn"):
        if rules.get("people_drawn"):
            locks.append(str(rules["people_drawn"]))
    elif has_people and not item.get("no_people"):
        if rules.get("people_natural"):
            locks.append(str(rules["people_natural"]))
    elif item.get("no_people") or not has_people:
        if rules.get("no_people"):
            locks.append(str(rules["no_people"]))

    # Software / digital discipline
    if comp.get("software_mode") or (isinstance(vertical_doc, dict) and vertical_doc.get("digital_hint") and not has_subject_ref):
        if rules.get("software_abstract"):
            locks.append(str(rules["software_abstract"]))

    if rules.get("own_brand_only"):
        locks.append(str(rules["own_brand_only"]))
    if rules.get("visual_hierarchy"):
        locks.append(str(rules["visual_hierarchy"]))
    if is_thumbnail or comp.get("thumbnail"):
        if rules.get("thumbnail_craft"):
            locks.append(str(rules["thumbnail_craft"]))
    if isinstance(comp.get("fix"), str) and comp["fix"].strip():
        locks.append(f"PRIORITY FIX: {comp['fix'].strip()}")

    sections.append("COMPOSITION RULES:\n" + "\n".join(f"- {lk.strip()}" for lk in locks if lk.strip()))
    return "\n\n".join(s for s in sections if s.strip())


def _trim_words(text: str, limit: int) -> str:
    words = text.split()
    if len(words) <= limit:
        return text.strip()
    return " ".join(words[:limit]).rstrip(",;:") + "."


def build_quiet_rerender_brief(
    item: dict[str, Any],
    *,
    brand: str,
    colours: dict[str, str],
    preset_doc: dict[str, Any] | None = None,
    ref_roles: list[dict[str, str]] = (),
    fix: str = "",
    language: str = "en",
    dialect: str = "",
    panel_logo_placement: str | None = None,
    safe_top_pct: float = 0.0,
    safe_bottom_pct: float = 0.0,
) -> str:
    """Build a focused positive-only <=300-word quiet re-render brief (`mode: rerender`).

    Never mentions any logo or brand mark (the exact raster Cast logo is composited pixel-true
    post-render during `render build`).
    """
    comp = item.get("composition") if isinstance(item.get("composition"), dict) else {}
    arch_doc = data.static_archetypes()
    quiet_cfg = arch_doc.get("quiet_rerender") or {}
    max_words = int(quiet_cfg.get("max_words") or 300)

    # Strip any accidental logo words from shot prose so the model never draws a fake mark
    raw_shot = str(item.get("seen") or "").strip()
    shot_sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+", raw_shot)
        if s.strip() and not re.search(r"\b(?:logo|wordmark|watermark|brand\s+mark)\b", s, re.I)
    ]
    clean_shot = " ".join(shot_sentences) or raw_shot

    copy_block = _clean_copy_block(comp, preset_doc)
    copy_lines: list[str] = []
    if copy_block.get("headline"):
        copy_lines.append(f"«{copy_block['headline']}» — headline")
    if copy_block.get("subline"):
        copy_lines.append(f"«{copy_block['subline']}» — subline")
    if copy_block.get("price"):
        price_str = f"«{copy_block['price']}»"
        if copy_block.get("was_price"):
            price_str += f" (struck was-price: «{copy_block['was_price']}»)"
        copy_lines.append(f"{price_str} — price")
    if copy_block.get("cta"):
        copy_lines.append(f"«{copy_block['cta']}» — button")
    if copy_block.get("domain"):
        copy_lines.append(f"«{copy_block['domain']}» — domain")
    for idx, step in enumerate(copy_block.get("steps") or (), 1):
        copy_lines.append(f"«{step}» — item {idx}")
    for idx, row in enumerate(copy_block.get("comparison_rows") or (), 1):
        copy_lines.append(f"Row {idx}: " + " | ".join(f"«{cell}»" for cell in row))
    for line in copy_block.get("requester_lines") or ():
        copy_lines.append(f"«{line}»")

    ref_desc = "; ".join(f"Image {i} = {r['label']}" for i, r in enumerate(ref_roles, 1))
    palette_str = ", ".join(f"{k} {v}" for k, v in colours.items() if v)
    fix_line = (fix or str(comp.get("fix") or "")).strip()
    slot = resolve_logo_slot(item, panel_logo_placement=panel_logo_placement, safe_top_pct=safe_top_pct)
    calm_cue = _calm_zone_directive(slot, safe_top_pct=safe_top_pct, safe_bottom_pct=safe_bottom_pct)

    tail_parts: list[str] = []
    if ref_desc:
        tail_parts.append(f"THE SUBJECT: Preserve exact geometry, label, and identity of {ref_desc}.")
    if copy_lines:
        lang_tag = f" ({language}, {dialect})" if dialect else f" ({language})"
        tail_parts.append(
            f"THE COPY{lang_tag} — print every line ONCE verbatim with exact diacritics:\n"
            + "\n".join(f"- {ln}" for ln in copy_lines)
        )
    else:
        tail_parts.append("THE COPY: Zero overlaid text anywhere on the frame.")
    fmt_bits = [f"Full-bleed {item.get('shape', '1:1')} frame", f"brand palette ({palette_str})"]
    if comp.get("typography"):
        fmt_bits.append(f"type voice: {comp['typography']}")
    fmt_bits.append(calm_cue.rstrip("."))
    if isinstance(preset_doc, dict) and preset_doc.get("render_line"):
        fmt_bits.append(str(preset_doc["render_line"]).strip())
    tail_parts.append("FORMAT: " + "; ".join(fmt_bits) + ".")
    if fix_line:
        tail_parts.append(f"THE FIX: {fix_line}")

    tail_text = "\n\n".join(tail_parts)
    tail_words = len(tail_text.split())
    shot_cap = max(45, min(115, max_words - tail_words - 4))
    shot_block = f"THE SHOT: {_trim_words(clean_shot, shot_cap)}"
    return f"{shot_block}\n\n{tail_text}".strip()


def has_stem_break_duplication(intended: str, seen: str) -> bool:
    """Detect stem-break word stuttering where an image model prints `pro` then `product`."""
    want_tokens = set(_tokens_nfc(intended))
    seen_tokens = _tokens_nfc(seen)
    for i, a in enumerate(seen_tokens):
        if len(a) < 3 or a in want_tokens:
            continue
        for step in (1, 2):
            if i + step >= len(seen_tokens):
                continue
            if step == 2 and len(seen_tokens[i + 1]) > 2:
                continue
            b = seen_tokens[i + step]
            if len(b) > len(a) and b.startswith(a):
                return True
    return False


def build_verify_prompt(
    item: dict[str, Any] | None,
    *,
    brand_name: str = "",
    expected_logo: bool = False,
    logo_composited: bool = False,
    has_product_ref: bool = False,
    is_graphic: bool = False,
    language: str = "en",
    dialect: str = "",
    panel_words: dict[str, str] | None = None,
    post_copy: str = "",
) -> tuple[str, str, dict[str, Any]]:
    """Build `(system, prompt, schema)` for `static.verify` multimodal inspection."""
    rules = data.static_copy_rules()
    vcfg = rules.get("verify") or {}
    system = str(vcfg.get("system") or "Audit the static creative accurately and return strict JSON.")
    schema = dict(vcfg.get("schema") or {"type": "OBJECT", "properties": {}})

    comp = item.get("composition") if isinstance(item, dict) and isinstance(item.get("composition"), dict) else {}
    expected_lines: list[str] = []
    for key in ("headline", "subline", "cta", "price", "was_price", "domain"):
        val = _strip_stress_markup(str(comp.get(key) or "")).strip()
        if val:
            expected_lines.append(f"- {key}: «{val}»")
    for idx, step in enumerate(comp.get("steps") or (), 1):
        if isinstance(step, str) and step.strip():
            expected_lines.append(f"- step {idx}: «{_strip_stress_markup(step).strip()}»")
    for idx, row in enumerate(comp.get("comparison_rows") or (), 1):
        if isinstance(row, list) and row:
            expected_lines.append(f"- row {idx}: " + " | ".join(f"«{_strip_stress_markup(c).strip()}»" for c in row))
    if panel_words and not expected_lines:
        for slot_name, text in panel_words.items():
            if text.strip():
                expected_lines.append(f"- {slot_name}: «{_strip_stress_markup(text).strip()}»")

    copy_spec = "\n".join(expected_lines) if expected_lines else "- (no overlaid copy expected)"
    lang_desc = f"`{language}`" + (f" ({dialect} dialect)" if dialect else "")
    post_block = ""
    post_check = ""
    clean_post = str(post_copy or "").strip()
    if clean_post:
        post_block = f"\n\nACCOMPANYING POST COPY:\n{clean_post[:1200]}"
        post_check = (
            "6. Compare on-image numbers, prices, and claims against ACCOMPANYING POST COPY. "
            "Set `copy_aligned_with_post: false` and describe the exact contradiction in `post_alignment_note` "
            "if any fact or figure disagrees; otherwise set `copy_aligned_with_post: true`.\n"
        )
    prompt = (
        f"Audit Image 1 (our rendered static creative) for brand `{brand_name or 'unspecified'}`.\n"
        f"Copy language: {lang_desc}. Style mode: {'designed graphic' if is_graphic else 'photographic / editorial'}.\n"
        f"Logo expected: {expected_logo} (composited pixel-true in code: {logo_composited}). "
        f"Product/property reference attached: {has_product_ref}.\n\n"
        f"EXPECTED VERBATIM COPY:\n{copy_spec}{post_block}\n\n"
        "INSPECTION CHECKLIST:\n"
        "1. Transcribe EVERY visible text element verbatim into `headline_seen`, `subline_seen`, `cta_seen`, "
        "`domain_seen`, `price_seen`, `steps_seen`, and `all_text_seen`. NEVER fix spelling or accents — transcribe "
        "missing carons/diacritics (č, ć, š, ž, đ -> c, s, z, d) literally and set `missing_diacritics: true`.\n"
        "2. Set `garbled_or_misspelled_text: true` if ANY word is misspelled, duplicated, cut off, or garbled.\n"
        "3. Set `logo_present` and `logo_matches_reference` honestly (if a reference logo image is attached, compare carefully). "
        "Set `logo_collision: true` if the logo clips an edge, overlaps text, or sits over a face/subject. "
        "Set `logo_aligned_with_layout: false` if the logo floats off-axis in a side corner above a centered/symmetrical headline, "
        "crowds the headline shoulder without clear breathing space, or wears a jarring opaque box/pill that clashes with a refined scene.\n"
        "4. Check `anatomy_ok`, `person_framing_ok`, `product_present`, `product_is_hero`, `text_over_product`, "
        "`surface_text_clean`, `ad_fills_frame`, `other_brand_shown`, `software_as_object`, `invented_screen_text`, "
        "and `scene_matches_brand`.\n"
        "5. Give an honest `craft_score` (0-100), list every concrete defect in `defects`, and write ONE concise "
        "positive `fix_suggestion` if anything needs a quiet re-render.\n"
        f"{post_check}"
        "Return strict JSON matching the schema."
    )
    return system, prompt, schema


def _matches_verbatim(expected: str, seen: str, all_seen_joined: str) -> bool:
    want = _norm_nfc(expected)
    if not want:
        return True
    got = _norm_nfc(seen)
    if want == got or want in got:
        return True
    return want in _norm_nfc(all_seen_joined)


def interpret_static_verify(
    raw: dict[str, Any],
    *,
    expected: dict[str, Any] | None = None,
    logo_expected: bool = False,
    logo_composited: bool = False,
    logo_paste_trustworthy: bool = False,
    dead_band: dict[str, Any] | None = None,
    is_graphic: bool = False,
    has_product_ref: bool = False,
    dialect: str = "",
    has_post_copy: bool = False,
) -> dict[str, Any]:
    """Deterministic scoring and hard-floor evaluation of a static visual verify payload."""
    exp = expected if isinstance(expected, dict) else {}
    all_text = " ".join(str(x) for x in (raw.get("all_text_seen") or ()) if isinstance(x, str))
    combined_seen = " ".join(
        str(raw.get(k) or "") for k in ("headline_seen", "subline_seen", "cta_seen", "domain_seen", "price_seen")
    ) + " " + " ".join(str(x) for x in (raw.get("steps_seen") or ()) if isinstance(x, str)) + " " + all_text

    exp_headline = str(exp.get("headline") or "").strip()
    exp_cta = str(exp.get("cta") or "").strip()
    exp_subline = str(exp.get("subline") or "").strip()
    headline_ok = _matches_verbatim(exp_headline, str(raw.get("headline_seen") or ""), combined_seen)
    subline_ok = _matches_verbatim(exp_subline, str(raw.get("subline_seen") or ""), combined_seen)
    cta_ok = _matches_verbatim(exp_cta, str(raw.get("cta_seen") or ""), combined_seen)
    steps_ok = all(
        _matches_verbatim(str(st), "", combined_seen)
        for st in (exp.get("steps") or ())
        if isinstance(st, str) and st.strip()
    )

    stem_dup = (
        (bool(exp_headline) and has_stem_break_duplication(exp_headline, str(raw.get("headline_seen") or "")))
        or (bool(exp_cta) and has_stem_break_duplication(exp_cta, str(raw.get("cta_seen") or "")))
    )
    duplicate_text = bool(raw.get("duplicate_text")) or stem_dup
    garbled = bool(raw.get("garbled_or_misspelled_text"))
    missing_diacritics = bool(raw.get("missing_diacritics"))
    text_over_product = bool(raw.get("text_over_product")) and has_product_ref
    anatomy_ok = raw.get("anatomy_ok", True) is not False
    person_framing_ok = raw.get("person_framing_ok", True) is not False
    logo_collision = bool(raw.get("logo_collision")) or bool(raw.get("logo_over_person"))
    logo_aligned = raw.get("logo_aligned_with_layout", True) is not False
    ad_fills_frame = raw.get("ad_fills_frame", True) is not False
    other_brand = bool(raw.get("other_brand_shown"))
    software_obj = bool(raw.get("software_as_object"))
    invented_screen = bool(raw.get("invented_screen_text"))
    product_absent = has_product_ref and (raw.get("product_present") is False)
    dead_edge = bool(dead_band and dead_band.get("band") and not is_graphic)

    # Paste trust: a pixel-true transparent wordmark composited in code cannot be the wrong logo
    logo_present = bool(raw.get("logo_present"))
    raw_logo_match = raw.get("logo_matches_reference", True) is not False
    if logo_composited and logo_paste_trustworthy:
        logo_correct = logo_present
    else:
        logo_correct = logo_present and raw_logo_match

    never_ship: list[str] = []
    soft: list[str] = []

    if duplicate_text or garbled:
        never_ship.append("duplicate_or_garbled_text")
    if missing_diacritics:
        never_ship.append("missing_diacritics")
    if exp_headline and not headline_ok:
        never_ship.append("headline_not_verbatim")
    if exp_cta and not cta_ok:
        never_ship.append("cta_not_verbatim")
    if not steps_ok:
        never_ship.append("steps_not_verbatim")
    if exp_subline and not subline_ok:
        soft.append("subline_not_verbatim")
    if text_over_product:
        never_ship.append("text_over_product")
    if not anatomy_ok:
        never_ship.append("broken_anatomy")
    if logo_collision:
        never_ship.append("logo_collision_or_edge_clip")
    if logo_expected and logo_present and not logo_aligned:
        never_ship.append("logo_misaligned_with_layout")
    if logo_expected and not logo_present:
        never_ship.append("logo_absent")
    elif logo_expected and not logo_correct:
        if logo_composited and not logo_paste_trustworthy:
            soft.append("logo_paste_unconfirmed")
        else:
            never_ship.append("wrong_brand_logo")
    if not logo_expected and bool(raw.get("added_logo")) and not has_product_ref:
        never_ship.append("invented_logo")
    if product_absent:
        never_ship.append("product_completely_absent")
    if not ad_fills_frame:
        never_ship.append("ad_as_mockup")
    if dead_edge:
        never_ship.append("dead_edge_band")
    if other_brand:
        never_ship.append("other_brand_shown")
    if software_obj:
        never_ship.append("software_as_object")
    if invented_screen:
        never_ship.append("invented_screen_text")

    if str(dialect or "").strip().lower() == "ijekavian":
        ek_leaks = check_dialect_ijekavian(combined_seen)
        if ek_leaks:
            never_ship.append("bhs_ekavian_leak")

    if not person_framing_ok:
        soft.append("partial_person")
    if has_product_ref and raw.get("product_is_hero") is False:
        soft.append("product_not_hero")
    if raw.get("surface_text_clean") is False:
        soft.append("surface_text_noisy")
    if raw.get("scene_matches_brand") is False:
        soft.append("scene_off_category")
    copy_aligned_with_post = raw.get("copy_aligned_with_post", True) is not False
    post_alignment_note = str(raw.get("post_alignment_note") or "").strip()
    if has_post_copy and not copy_aligned_with_post:
        soft.append("post_copy_mismatch")

    craft_score = float(raw.get("craft_score") or 0.0)
    ship_ok = len(never_ship) == 0
    score = (100.0 if ship_ok else 0.0) - 25.0 * len(never_ship) - 2.0 * len(soft) + (craft_score / 20.0)
    return {
        "ship_ok": ship_ok,
        "needs_retry": not ship_ok,
        "score": round(score, 2),
        "craft_score": round(craft_score, 1),
        "never_ship_reasons": never_ship,
        "soft_warnings": soft,
        "headline_verbatim": headline_ok,
        "subline_verbatim": subline_ok,
        "cta_verbatim": cta_ok,
        "steps_verbatim": steps_ok,
        "logo_correct": logo_correct if logo_expected else True,
        "copy_aligned_with_post": copy_aligned_with_post,
        **({"post_alignment_note": post_alignment_note} if post_alignment_note else {}),
        "dead_band": dead_band,
        "defects": list(raw.get("defects") or ()),
        "suggested_fix": str(raw.get("fix_suggestion") or "").strip(),
    }
