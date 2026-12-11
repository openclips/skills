"""Pure domain linter, previewer, publish-bundle builder, and offline HTML preview renderer for social copy.

Level-0 module: zero network imports, zero subprocess/child-process imports, zero imports from
`core.steps.*`, and zero hardcoded platform, model, style, format, sheet, size, layout, or font
names. Reads channel specifications declaratively from `packs/sizes/*.yaml` via `core/data.py`,
copy banlists from `packs/static/copy_rules.yaml`, and AI-phrase banlists from
`packs/guides/hook_rules.yaml`.
"""
from __future__ import annotations

import html
from pathlib import Path
import re
from typing import Any
import unicodedata

import yaml

from core import data, static_compose
from core.answer import fault

BUNDLE_VERSION = 1

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_WWW_URL_RE = re.compile(r"(?<!@)\bwww\.[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/[^\s<>\"']*)?", re.IGNORECASE)
_HASHTAG_RE = re.compile(r"(?<![\w#])#([^\W_][\w]*)", re.UNICODE)
_HEX_CODE_RE = re.compile(r"#(?:[0-9a-f]{8}|[0-9a-f]{6})\b", re.IGNORECASE)
_HEX_BODY_RE = re.compile(r"(?:[0-9a-f]{6}|[0-9a-f]{8})", re.IGNORECASE)
_LEADING_NONWORD_RE = re.compile(r"^[^\w]+", re.UNICODE)
_TYPO_TRANS = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u00a0": " ",
})
_UNSAFE_IMG_SCHEME_RE = re.compile(r"^(?:https?:|data:|javascript:|vbscript:|//)", re.IGNORECASE)


# --- Declarative channel loading (uses data.channel/data.channels when available) ----------------


def _load_size_packs_fallback() -> dict[str, dict[str, Any]]:
    """Fallback loader scanning `packs/sizes/*.yaml` when `data.channel` is not yet wired."""
    sizes_dir = data.packs_dir() / "sizes"
    if not sizes_dir.is_dir():
        return {}
    docs: dict[str, dict[str, Any]] = {}
    for path in sorted(sizes_dir.glob("*.yaml")):
        try:
            loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError):
            continue
        if isinstance(loaded, dict):
            stem = str(loaded.get("platform") or path.stem).strip()
            if stem:
                docs[stem] = loaded
    return docs


def _list_channels() -> list[str]:
    """List every canonical channel slug declared in `packs/sizes/*.yaml`."""
    channels_fn = getattr(data, "channels", None)
    if callable(channels_fn):
        res = channels_fn()
        if isinstance(res, dict):
            return sorted(str(k) for k in res)
        if isinstance(res, (list, tuple, set)):
            return sorted(str(k) for k in res)
    return sorted(_load_size_packs_fallback())


def _get_channel(name: str) -> dict[str, Any] | None:
    """Resolve one channel record (supporting canonical names and declarative aliases)."""
    raw = str(name or "").strip()
    if not raw:
        return None
    channel_fn = getattr(data, "channel", None)
    if callable(channel_fn):
        found = channel_fn(raw)
        if isinstance(found, dict):
            return found
    needle = raw.lower()
    docs = _load_size_packs_fallback()
    for canonical, doc in docs.items():
        if canonical.lower() == needle:
            return doc
        aliases = doc.get("aliases")
        if isinstance(aliases, (list, tuple)):
            for alias in aliases:
                if isinstance(alias, str) and alias.strip().lower() == needle:
                    return doc
    return None


# --- Length, grapheme, URL, and hashtag helpers --------------------------------------------------


def _is_grapheme_extend(ch: str) -> bool:
    """Return True when `ch` extends the preceding Unicode grapheme cluster."""
    cp = ord(ch)
    if unicodedata.category(ch) in ("Mn", "Mc", "Me"):
        return True
    if cp == 0x200C:  # ZWNJ
        return True
    if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:  # Variation selectors
        return True
    if 0x1F3FB <= cp <= 0x1F3FF:  # Emoji skin-tone modifiers
        return True
    if 0xE0020 <= cp <= 0xE007F:  # Tag codepoints for subdivision flags
        return True
    return False


def _iter_graphemes(text: str) -> list[str]:
    """Segment `text` into Unicode grapheme clusters (combining marks, ZWJ, variation selectors, flags)."""
    if not text:
        return []
    clusters: list[str] = []
    idx = 0
    total = len(text)
    while idx < total:
        start = idx
        ch = text[idx]
        cp = ord(ch)
        if ch == "\r" and idx + 1 < total and text[idx + 1] == "\n":
            idx += 2
            clusters.append(text[start:idx])
            continue
        if 0x1F1E6 <= cp <= 0x1F1FF:
            idx += 1
            if idx < total and 0x1F1E6 <= ord(text[idx]) <= 0x1F1FF:
                idx += 1
            while idx < total and _is_grapheme_extend(text[idx]):
                idx += 1
            clusters.append(text[start:idx])
            continue
        idx += 1
        while idx < total:
            nxt = text[idx]
            if nxt == "\u200d":
                idx += 1
                if idx < total and text[idx] not in ("\r", "\n"):
                    idx += 1
                continue
            if _is_grapheme_extend(nxt):
                idx += 1
                continue
            break
        clusters.append(text[start:idx])
    return clusters


def _unit_length(text: str, count_unit: str) -> int:
    """Measure string length in either Unicode grapheme clusters or Python codepoints."""
    if not text:
        return 0
    if str(count_unit or "chars").strip().lower() == "graphemes":
        return len(_iter_graphemes(text))
    return len(text)


def _url_spans(text: str) -> list[tuple[int, int]]:
    """Find `(start, end)` spans of `http(s)://` URLs with trailing sentence punctuation trimmed."""
    spans: list[tuple[int, int]] = []
    for match in _URL_RE.finditer(text):
        start, end = match.span()
        token = text[start:end]
        while token and token[-1] in ".,;:!?]}":
            token = token[:-1]
            end -= 1
        while token.endswith(")") and token.count(")") > token.count("("):
            token = token[:-1]
            end -= 1
        if end > start:
            spans.append((start, end))
    return spans


def _strip_urls(text: str) -> str:
    """Remove `http(s)://` and `www.` URLs from `text` while keeping surrounding prose intact."""
    if not text:
        return ""
    spans = _url_spans(text)
    if spans:
        parts: list[str] = []
        cursor = 0
        for start, end in spans:
            parts.append(text[cursor:start])
            parts.append(" ")
            cursor = end
        parts.append(text[cursor:])
        cleaned = "".join(parts)
    else:
        cleaned = text
    return _WWW_URL_RE.sub(" ", cleaned)


def effective_length(text: str, *, count_unit: str = "chars", url_char_cost: int = 0) -> int:
    """Compute effective channel length respecting `count_unit` (`chars`|`graphemes`) and `url_char_cost`."""
    raw = str(text or "")
    if not raw:
        return 0
    cost = int(url_char_cost or 0)
    if cost <= 0:
        return _unit_length(raw, count_unit)
    spans = _url_spans(raw)
    if not spans:
        return _unit_length(raw, count_unit)
    total = 0
    cursor = 0
    for start, end in spans:
        if start > cursor:
            total += _unit_length(raw[cursor:start], count_unit)
        total += cost
        cursor = end
    if cursor < len(raw):
        total += _unit_length(raw[cursor:], count_unit)
    return total


def _truncate_to_units(text: str, limit: int, *, count_unit: str = "chars") -> str:
    """Return prefix of `text` up to `limit` units without splitting a grapheme cluster."""
    raw = str(text or "")
    if limit <= 0 or not raw:
        return ""
    if str(count_unit or "chars").strip().lower() == "graphemes":
        return "".join(_iter_graphemes(raw)[:limit])
    return raw[:limit]


def extract_hashtags(text: str, extra_tags: list[str] | tuple[str, ...] = ()) -> list[str]:
    """Extract deduplicated hashtags from `text` and `extra_tags`, ignoring 6/8-char CSS hex tokens."""
    found: list[str] = []
    seen: set[str] = set()

    stripped = _strip_urls(str(text or ""))
    for match in _HASHTAG_RE.finditer(stripped):
        body = match.group(1)
        if _HEX_BODY_RE.fullmatch(body):
            continue
        if not any(ch.isalpha() for ch in body):
            continue
        key = body.lower()
        if key not in seen:
            seen.add(key)
            found.append(f"#{body}")

    for raw_tag in extra_tags or ():
        if not isinstance(raw_tag, str):
            continue
        trimmed = raw_tag.strip()
        if not trimmed:
            continue
        has_hash = trimmed.startswith("#")
        body = trimmed.lstrip("#").strip()
        if not body:
            continue
        if has_hash and _HEX_BODY_RE.fullmatch(body):
            continue
        key = body.lower()
        if key not in seen:
            seen.add(key)
            found.append(f"#{body}")

    return found


def contains_external_url(text: str) -> bool:
    """Return True if `text` contains an external `http(s)://` or `www.` URL."""
    raw = str(text or "")
    if not raw:
        return False
    return bool(_URL_RE.search(raw) or _WWW_URL_RE.search(raw))


# --- Text hygiene helpers ------------------------------------------------------------------------


def _normalize_text(text: str) -> str:
    """NFC-normalize, fold typographic quotes/dashes, lowercase, and collapse spaces."""
    clean = unicodedata.normalize("NFC", str(text or "")).translate(_TYPO_TRANS).strip().lower()
    return re.sub(r"\s+", " ", clean)


def _flatten_phrase_groups(block: Any) -> list[str]:
    """Flatten a dict of language -> list[str] (or flat list) into deduplicated phrases."""
    out: list[str] = []
    if isinstance(block, dict):
        for group in block.values():
            if isinstance(group, (list, tuple)):
                out.extend(str(item).strip() for item in group if isinstance(item, str) and item.strip())
    elif isinstance(block, (list, tuple)):
        out.extend(str(item).strip() for item in block if isinstance(item, str) and item.strip())
    return list(dict.fromkeys(out))


def _find_cliches(texts: list[str]) -> list[str]:
    """Detect banned headline clichés (`copy_rules.yaml`) and AI phrases (`hook_rules.yaml`)."""
    if not texts:
        return []
    copy_rules = data.static_copy_rules()
    hook_rules = data.hook_rules()
    headline_pats = [
        p for p in (copy_rules.get("banned_headline_cliches") or ())
        if isinstance(p, str) and p.strip()
    ]
    ai_phrases = _flatten_phrase_groups(hook_rules.get("banned_ai_phrases"))

    matched: list[str] = []
    seen_low: set[str] = set()

    def _record(label: str) -> None:
        key = label.strip().lower()
        if key and key not in seen_low:
            seen_low.add(key)
            matched.append(label.strip())

    for raw in texts:
        cleaned = _strip_urls(raw)
        for line in cleaned.splitlines():
            line_norm = _LEADING_NONWORD_RE.sub("", _normalize_text(line))
            if not line_norm:
                continue
            for pat in headline_pats:
                try:
                    m = re.search(pat, line_norm, re.IGNORECASE | re.UNICODE)
                except re.error:
                    continue
                if m:
                    _record(m.group(0))

        full_norm = _normalize_text(cleaned)
        if not full_norm:
            continue
        for phrase in ai_phrases:
            p_norm = _normalize_text(phrase)
            if p_norm and re.search(rf"(?<!\w){re.escape(p_norm)}(?!\w)", full_norm, re.UNICODE):
                _record(phrase)

    return matched


def _find_hex_leaks(texts: list[str]) -> list[str]:
    """Return raw 6/8-char CSS hex color tokens leaked into human copy."""
    found: list[str] = []
    seen: set[str] = set()
    for raw in texts:
        cleaned = _strip_urls(raw)
        for match in _HEX_CODE_RE.finditer(cleaned):
            tok = match.group(0)
            low = tok.lower()
            if low not in seen:
                seen.add(low)
                found.append(tok)
    return found


def _err(
    code: str,
    kind: str,
    field: str,
    rule: str,
    got: Any,
    fix: str,
    *,
    allowed: list[Any] | None = None,
    channel: str | None = None,
) -> dict[str, Any]:
    """Build a standard `core.answer.fault` dict tagged with a deterministic `code`."""
    base = fault(kind, field, rule, got, fix, allowed=allowed)
    extra: dict[str, Any] = {"code": code}
    if channel:
        extra["channel"] = channel
    return {**{k: v for k, v in base.items() if k != "fix"}, **extra, "fix": base["fix"]}


def _empty_preview(raw_channel: str, canonical: str = "") -> dict[str, Any]:
    return {
        "channel": raw_channel,
        "canonical_channel": canonical,
        "effective_chars": 0,
        "max_chars": 0,
        "recommended_chars": 0,
        "utilization_pct": 0.0,
        "fold_chars": 0,
        "above_fold_text": "",
        "below_fold_truncated": False,
        "hashtag_count": 0,
        "posts_and_comments": [],
        "alt_text": {},
    }


# --- Core variant and plan validation ------------------------------------------------------------


def lint_variant(
    variant: dict[str, Any],
    *,
    channel_doc: dict[str, Any],
    language: str = "en",
    dialect: str = "",
    valid_panel_ids: set[str] | None = None,
    variant_index: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Validate one channel copy variant against its declarative `post:` rules.

    Returns `(errors, warnings, preview)` where `errors` are hard blocking faults built with
    `core.answer.fault`, `warnings` are non-blocking structured craft advisories, and `preview`
    carries utilization metrics, fold truncation state, `posts_and_comments`, and `alt_text`.
    """
    prefix = f"post.variants[{variant_index}]"
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if not isinstance(variant, dict):
        errors.append(_err(
            "social_copy_invalid_variant",
            "shape",
            prefix,
            "each entry in `post.variants` must be a JSON object",
            type(variant).__name__,
            "Provide an object with `channel` and `text` (or `thread`).",
        ))
        return errors, warnings, _empty_preview("")

    raw_channel = str(variant.get("channel") or "").strip()
    post_rules = channel_doc.get("post") if isinstance(channel_doc, dict) else None
    if not raw_channel or not isinstance(post_rules, dict):
        known = _list_channels()
        if not raw_channel:
            errors.append(_err(
                "social_copy_missing_channel",
                "shape",
                f"{prefix}.channel",
                "each post variant must name a target `channel`",
                variant.get("channel"),
                f"Set `channel` to one of: {', '.join(known)}." if known else "Set `channel` to a valid platform slug.",
                allowed=known,
            ))
        else:
            errors.append(_err(
                "social_copy_unknown_channel",
                "reference",
                f"{prefix}.channel",
                "`channel` must match a platform (or alias) declared in `packs/sizes/*.yaml`",
                raw_channel,
                f"Use one of: {', '.join(known)}." if known else "Use a declared channel slug.",
                allowed=known,
            ))
        return errors, warnings, _empty_preview(raw_channel)

    canonical = str(channel_doc.get("platform") or raw_channel).strip()
    max_chars = int(post_rules.get("max_chars") or 0)
    recommended_chars = int(post_rules.get("recommended_chars") or 0)
    fold_chars = int(post_rules.get("fold_chars") or 0)
    count_unit = str(post_rules.get("count_unit") or "chars").strip().lower()
    url_char_cost = int(post_rules.get("url_char_cost") or 0)
    max_hashtags = post_rules.get("max_hashtags")
    alt_text_max = post_rules.get("alt_text_max")
    max_images = post_rules.get("max_images")
    supports_thread = bool(post_rules.get("supports_thread", False))
    supports_first_comment = bool(post_rules.get("supports_first_comment", False))
    split_url_recommended = bool(post_rules.get("split_url_recommended", False))

    # --- Parse & validate text and thread ---
    raw_text = variant.get("text")
    text = ""
    if raw_text is not None:
        if not isinstance(raw_text, str):
            errors.append(_err(
                "social_copy_invalid_text",
                "shape",
                f"{prefix}.text",
                "`text` must be a string",
                type(raw_text).__name__,
                "Provide post copy as a string in `text`.",
                channel=canonical,
            ))
        else:
            text = raw_text.strip()

    raw_thread = variant.get("thread")
    thread_items: list[str] = []
    has_thread_input = False
    if raw_thread is not None:
        if not isinstance(raw_thread, list):
            has_thread_input = True
            errors.append(_err(
                "social_copy_invalid_thread",
                "shape",
                f"{prefix}.thread",
                "`thread` must be an array of non-empty strings",
                type(raw_thread).__name__,
                "Provide `thread` as a list of post strings or omit `thread`.",
                channel=canonical,
            ))
        else:
            has_thread_input = len(raw_thread) > 0
            for idx, entry in enumerate(raw_thread):
                if not isinstance(entry, str) or not entry.strip():
                    errors.append(_err(
                        "social_copy_invalid_thread_item",
                        "shape",
                        f"{prefix}.thread[{idx}]",
                        "each `thread` item must be a non-empty string",
                        entry,
                        f"Write non-empty copy in `{prefix}.thread[{idx}]` or remove it.",
                        channel=canonical,
                    ))
                else:
                    thread_items.append(entry.strip())

    if not text and not thread_items:
        errors.append(_err(
            "social_copy_empty_text",
            "shape",
            f"{prefix}.text",
            "each post variant must supply `text` or a non-empty `thread` list",
            None,
            "Provide post copy in `text` (or `thread` on channels that support multi-post thread items).",
            channel=canonical,
        ))

    if has_thread_input and not supports_thread:
        errors.append(_err(
            "social_copy_thread_unsupported",
            "format",
            f"{prefix}.thread",
            f"channel `{canonical}` does not support multi-post `thread` items",
            len(thread_items),
            f"Merge the copy into `{prefix}.text` (or move follow-up notes to `first_comment` when supported).",
            channel=canonical,
        ))

    # --- Parse & validate first_comment ---
    raw_fc = variant.get("first_comment")
    first_comment = ""
    if raw_fc is not None:
        if not isinstance(raw_fc, str):
            errors.append(_err(
                "social_copy_invalid_first_comment",
                "shape",
                f"{prefix}.first_comment",
                "`first_comment` must be a string",
                type(raw_fc).__name__,
                "Provide `first_comment` as a string or omit it.",
                channel=canonical,
            ))
        else:
            first_comment = raw_fc.strip()

    if first_comment and not supports_first_comment:
        errors.append(_err(
            "social_copy_first_comment_unsupported",
            "format",
            f"{prefix}.first_comment",
            f"channel `{canonical}` does not support `first_comment`",
            first_comment[:80],
            "Remove `first_comment` and include essential context directly in `text` (or `thread`).",
            channel=canonical,
        ))

    # --- Parse & validate media_refs ---
    raw_media = variant.get("media_refs")
    media_refs: list[str] = []
    if raw_media is not None:
        if not isinstance(raw_media, list):
            errors.append(_err(
                "social_copy_invalid_media_refs",
                "shape",
                f"{prefix}.media_refs",
                "`media_refs` must be an array of panel id strings",
                type(raw_media).__name__,
                "Pass panel ids as a JSON array of strings in `media_refs`.",
                channel=canonical,
            ))
        else:
            for idx, ref in enumerate(raw_media):
                if not isinstance(ref, str) or not ref.strip():
                    errors.append(_err(
                        "social_copy_invalid_media_ref",
                        "shape",
                        f"{prefix}.media_refs[{idx}]",
                        "each `media_refs` entry must be a non-empty panel id string",
                        ref,
                        f"Set `{prefix}.media_refs[{idx}]` to a valid panel id.",
                        channel=canonical,
                    ))
                else:
                    media_refs.append(ref.strip())

    if isinstance(max_images, int) and not isinstance(max_images, bool) and len(media_refs) > max_images:
        errors.append(_err(
            "social_copy_too_many_images",
            "format",
            f"{prefix}.media_refs",
            f"channel `{canonical}` accepts at most {max_images} image(s) per post",
            len(media_refs),
            f"Trim `media_refs` on `{canonical}` to at most {max_images} panel id(s).",
            channel=canonical,
        ))

    if valid_panel_ids is not None:
        allowed_panels = sorted(valid_panel_ids)
        for idx, ref in enumerate(media_refs):
            if ref not in valid_panel_ids:
                errors.append(_err(
                    "social_copy_unknown_media_ref",
                    "reference",
                    f"{prefix}.media_refs[{idx}]",
                    "`media_refs` must name panel item id(s) defined in the plan",
                    ref,
                    (
                        f"Use one of the plan's panel ids: {', '.join(allowed_panels)}."
                        if allowed_panels
                        else "Add a `panel` item to the plan or omit `media_refs`."
                    ),
                    allowed=allowed_panels,
                    channel=canonical,
                ))

    # --- Parse & validate alt_text ---
    raw_alt = variant.get("alt_text")
    alt_map: dict[str, str] = {}
    if raw_alt is not None:
        if not isinstance(raw_alt, dict):
            errors.append(_err(
                "social_copy_invalid_alt_text",
                "shape",
                f"{prefix}.alt_text",
                "`alt_text` must be an object mapping panel id to description string",
                type(raw_alt).__name__,
                'Set `alt_text` to a mapping like `{"p1": "Description of the visual"}`.',
                channel=canonical,
            ))
        else:
            for ref_key, alt_val in raw_alt.items():
                key_str = str(ref_key).strip()
                if not isinstance(alt_val, str):
                    errors.append(_err(
                        "social_copy_invalid_alt_text_value",
                        "shape",
                        f"{prefix}.alt_text.{key_str}",
                        "each `alt_text` entry must be a string",
                        type(alt_val).__name__,
                        f"Provide a descriptive string for `{prefix}.alt_text.{key_str}`.",
                        channel=canonical,
                    ))
                    continue
                alt_str = alt_val.strip()
                alt_map[key_str] = alt_str
                if valid_panel_ids is not None and key_str not in valid_panel_ids:
                    allowed_panels = sorted(valid_panel_ids)
                    errors.append(_err(
                        "social_copy_unknown_alt_text_ref",
                        "reference",
                        f"{prefix}.alt_text.{key_str}",
                        "`alt_text` keys must name panel item id(s) defined in the plan",
                        key_str,
                        (
                            f"Use one of the plan's panel ids: {', '.join(allowed_panels)}."
                            if allowed_panels
                            else "Add a `panel` item to the plan or remove unknown `alt_text` entries."
                        ),
                        allowed=allowed_panels,
                        channel=canonical,
                    ))
                if isinstance(alt_text_max, int) and not isinstance(alt_text_max, bool) and alt_text_max > 0:
                    alt_len = effective_length(alt_str, count_unit=count_unit, url_char_cost=0)
                    if alt_len > alt_text_max:
                        errors.append(_err(
                            "social_copy_alt_text_too_long",
                            "format",
                            f"{prefix}.alt_text.{key_str}",
                            f"`alt_text` on `{canonical}` must not exceed {alt_text_max} {count_unit}",
                            alt_len,
                            f"Shorten `{prefix}.alt_text.{key_str}` to <= {alt_text_max} {count_unit}.",
                            channel=canonical,
                        ))

    # --- Assemble ordered post segments & posts_and_comments ---
    post_segments: list[tuple[str, str]] = []
    if text:
        post_segments.append((f"{prefix}.text", text))
    for idx, item_text in enumerate(thread_items):
        post_segments.append((f"{prefix}.thread[{idx}]", item_text))

    primary_text = post_segments[0][1] if post_segments else ""
    primary_eff = effective_length(primary_text, count_unit=count_unit, url_char_cost=url_char_cost)

    posts_and_comments: list[dict[str, Any]] = []
    for seg_idx, (_, seg_text) in enumerate(post_segments):
        posts_and_comments.append({
            "text": seg_text,
            "media_refs": list(media_refs) if seg_idx == 0 else [],
        })
    if first_comment and supports_first_comment:
        posts_and_comments.append({
            "text": first_comment,
            "media_refs": [],
        })

    # --- Length hard errors (max_chars) and craft warnings (recommended_chars) ---
    above_rec_warned = False
    for field_path, seg_text in post_segments:
        seg_eff = effective_length(seg_text, count_unit=count_unit, url_char_cost=url_char_cost)
        if max_chars > 0 and seg_eff > max_chars:
            target_95 = max(1, int(max_chars * 0.95))
            errors.append(_err(
                "social_copy_max_chars_exceeded",
                "format",
                field_path,
                f"copy on `{canonical}` must not exceed {max_chars} {count_unit}",
                seg_eff,
                f"Shorten `{field_path}` by at least {seg_eff - max_chars} {count_unit} (target <= {target_95}).",
                channel=canonical,
            ))
        elif recommended_chars > 0 and seg_eff > recommended_chars and not above_rec_warned:
            above_rec_warned = True
            warnings.append({
                "code": "social_copy_above_recommended",
                "channel": canonical,
                "field": field_path,
                "effective_chars": seg_eff,
                "recommended_chars": recommended_chars,
                "message": (
                    f"Copy at `{field_path}` on `{canonical}` is {seg_eff} {count_unit} "
                    f"(recommended <= {recommended_chars}). Consider tightening for faster feed reading."
                ),
            })

    if first_comment and supports_first_comment and max_chars > 0:
        fc_eff = effective_length(first_comment, count_unit=count_unit, url_char_cost=url_char_cost)
        if fc_eff > max_chars:
            errors.append(_err(
                "social_copy_max_chars_exceeded",
                "format",
                f"{prefix}.first_comment",
                f"`first_comment` on `{canonical}` must not exceed {max_chars} {count_unit}",
                fc_eff,
                f"Shorten `{prefix}.first_comment` to <= {max_chars} {count_unit}.",
                channel=canonical,
            ))

    # --- Craft warning: above-the-fold hook ---
    below_fold_truncated = bool(fold_chars > 0 and primary_eff > fold_chars)
    above_fold_text = (
        _truncate_to_units(primary_text, fold_chars, count_unit=count_unit)
        if below_fold_truncated
        else primary_text
    )
    if below_fold_truncated:
        first_line = primary_text.split("\n", 1)[0].strip()
        first_line_eff = effective_length(first_line, count_unit=count_unit, url_char_cost=url_char_cost)
        if first_line_eff > fold_chars:
            warnings.append({
                "code": "social_copy_fold_hook",
                "channel": canonical,
                "first_line_chars": first_line_eff,
                "fold_chars": fold_chars,
                "message": (
                    f"Opening line on `{canonical}` is {first_line_eff} {count_unit}, exceeding the "
                    f"{fold_chars}-{count_unit} fold cutoff. Tighten the first line before '...see more'."
                ),
            })

    # --- Craft warning: split-URL recommendation ---
    if split_url_recommended and primary_text and contains_external_url(primary_text) and not first_comment:
        warnings.append({
            "code": "social_copy_split_url",
            "channel": canonical,
            "message": (
                f"Main copy on `{canonical}` embeds an external URL without `first_comment`. "
                "Move the link into `first_comment` so feed distribution is not suppressed."
            ),
        })

    # --- Craft warning: hashtag cap ---
    extra_tags = variant.get("hashtags") if isinstance(variant.get("hashtags"), (list, tuple)) else ()
    all_post_copy = "\n".join(seg for _, seg in post_segments)
    hashtags = extract_hashtags(all_post_copy, extra_tags=extra_tags)
    if isinstance(max_hashtags, int) and not isinstance(max_hashtags, bool) and len(hashtags) > max_hashtags:
        warnings.append({
            "code": "social_copy_too_many_hashtags",
            "channel": canonical,
            "hashtag_count": len(hashtags),
            "max_hashtags": max_hashtags,
            "hashtags": hashtags,
            "message": (
                f"Variant on `{canonical}` uses {len(hashtags)} hashtag(s) (max {max_hashtags}). "
                f"Trim to at most {max_hashtags} focused tag(s)."
            ),
        })

    # --- Craft warning: missing alt_text ---
    expected_panels = media_refs if media_refs else (sorted(valid_panel_ids) if valid_panel_ids else [])
    if (
        isinstance(alt_text_max, int)
        and not isinstance(alt_text_max, bool)
        and alt_text_max > 0
        and expected_panels
    ):
        missing_alt = [pid for pid in expected_panels if not str(alt_map.get(pid) or "").strip()]
        if missing_alt:
            warnings.append({
                "code": "social_copy_missing_alt_text",
                "channel": canonical,
                "missing_panels": missing_alt,
                "message": (
                    f"Missing `alt_text` on `{canonical}` for panel(s): {', '.join(missing_alt)}. "
                    f"Add concise visual descriptions (<= {alt_text_max} {count_unit}) for accessibility."
                ),
            })

    # --- Craft warnings: cliché, hex leak, and BHS ijekavian guard ---
    all_copy_texts = [seg for _, seg in post_segments]
    if first_comment:
        all_copy_texts.append(first_comment)

    cliches = _find_cliches(all_copy_texts)
    if cliches:
        listed = ", ".join(f"`{c}`" for c in cliches[:4])
        warnings.append({
            "code": "social_copy_cliche",
            "channel": canonical,
            "phrases": cliches,
            "message": (
                f"Copy on `{canonical}` contains generic AI/ad cliché phrasing ({listed}). "
                "Replace with concrete proof, tension, or specific observation."
            ),
        })

    all_human_texts = [*all_copy_texts, *alt_map.values()]
    hex_leaks = _find_hex_leaks(all_human_texts)
    if hex_leaks:
        warnings.append({
            "code": "social_copy_hex_leak",
            "channel": canonical,
            "tokens": hex_leaks,
            "message": (
                f"Copy on `{canonical}` contains raw CSS hex token(s) ({', '.join(hex_leaks)}). "
                "Remove machine color codes from reader-facing copy."
            ),
        })

    if str(dialect or "").strip().lower() == "ijekavian" and all_human_texts:
        joined_clean = "\n".join(_strip_urls(t) for t in all_human_texts if t)
        leaks = static_compose.check_dialect_ijekavian(joined_clean)
        if leaks:
            pairs = ", ".join(f"`{lk['found']}` -> `{lk['expected']}`" for lk in leaks[:8])
            warnings.append({
                "code": "social_copy_bhs_ekavian_leak",
                "channel": canonical,
                "leaks": leaks,
                "message": (
                    f"Ekavian form(s) detected on an ijekavian Account for `{canonical}`: {pairs}. "
                    "Keep all post copy, comments, and alt text strictly ijekavian."
                ),
            })

    utilization_pct = round((primary_eff / max_chars) * 100.0, 1) if max_chars > 0 else 0.0
    preview: dict[str, Any] = {
        "channel": raw_channel,
        "canonical_channel": canonical,
        "effective_chars": primary_eff,
        "max_chars": max_chars,
        "recommended_chars": recommended_chars,
        "utilization_pct": utilization_pct,
        "fold_chars": fold_chars,
        "above_fold_text": above_fold_text,
        "below_fold_truncated": below_fold_truncated,
        "hashtag_count": len(hashtags),
        "posts_and_comments": posts_and_comments,
        "alt_text": dict(alt_map),
    }
    return errors, warnings, preview


def check_post_plan(
    plan: dict[str, Any],
    *,
    language: str = "en",
    dialect: str = "",
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate optional `plan.post` block across all declared channel variants.

    Returns `([], [], [])` cleanly when `"post"` is absent from `plan`.
    """
    if not isinstance(plan, dict) or "post" not in plan or plan["post"] is None:
        return [], [], []

    post = plan["post"]
    if not isinstance(post, dict):
        return (
            [_err(
                "social_copy_invalid_post",
                "shape",
                "post",
                "`post` must be a JSON object holding `variants`",
                type(post).__name__,
                "Set `post` to an object with a non-empty `variants` list.",
            )],
            [],
            [],
        )

    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    previews: list[dict[str, Any]] = []

    if "source_url" in post and post["source_url"] is not None:
        src = post["source_url"]
        if not isinstance(src, str) or not src.strip():
            errors.append(_err(
                "social_copy_invalid_source_url",
                "shape",
                "post.source_url",
                "`post.source_url` must be a non-empty string when provided",
                src,
                "Set `post.source_url` to a valid source URL or omit it.",
            ))

    variants = post.get("variants")
    if not isinstance(variants, list) or not variants:
        errors.append(_err(
            "social_copy_missing_variants",
            "shape",
            "post.variants",
            "`post.variants` must be a non-empty array of channel copy objects",
            variants,
            "Add at least one channel object with `channel` and `text` (or `thread`) to `post.variants`.",
        ))
        return errors, warnings, previews

    valid_panel_ids: set[str] | None = None
    if "items" in plan and isinstance(plan["items"], list):
        valid_panel_ids = {
            str(item["id"]).strip()
            for item in plan["items"]
            if isinstance(item, dict) and item.get("job") == "panel" and isinstance(item.get("id"), str) and item["id"].strip()
        }

    eff_lang = str(language or plan.get("language") or "en").strip() or "en"
    eff_dialect = str(dialect or plan.get("dialect") or "").strip()

    for idx, variant in enumerate(variants):
        ch_name = str(variant.get("channel") or "").strip() if isinstance(variant, dict) else ""
        ch_doc = _get_channel(ch_name) if ch_name else None
        v_errs, v_warns, v_prev = lint_variant(
            variant,
            channel_doc=ch_doc or {},
            language=eff_lang,
            dialect=eff_dialect,
            valid_panel_ids=valid_panel_ids,
            variant_index=idx,
        )
        errors.extend(v_errs)
        warnings.extend(v_warns)
        previews.append(v_prev)

    return errors, warnings, previews


# --- Publish bundle (`out/post.json`) builder ----------------------------------------------------


def _resolve_media_for_refs(
    media_refs: list[str],
    canonical_channel: str,
    media_list: list[dict[str, Any]],
    alt_map: dict[str, str],
) -> list[dict[str, Any]]:
    """Map panel `media_refs` to rendered media entries, preferring sizes matching `canonical_channel`."""
    if not media_list:
        return []
    target_refs = media_refs or list(dict.fromkeys(str(m.get("panel") or m.get("id") or "") for m in media_list))
    resolved: list[dict[str, Any]] = []
    prefix = f"{canonical_channel}/" if canonical_channel else ""

    for ref in target_refs:
        if not ref:
            continue
        matches = [m for m in media_list if m.get("panel") == ref or m.get("id") == ref]
        if not matches:
            continue
        chosen = next((m for m in matches if prefix and str(m.get("size") or "").startswith(prefix)), matches[0])
        entry = dict(chosen)
        if ref in alt_map:
            entry["alt_text"] = alt_map[ref]
        resolved.append(entry)
    return resolved


def build_publish_bundle(
    run_id: str,
    plan: dict[str, Any],
    output_records: list[dict[str, Any]],
    *,
    pdf_record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble the canonical `out/post.json` v1 Publish Bundle from plan + rendered outputs."""
    plan_obj = plan if isinstance(plan, dict) else {}
    post = plan_obj.get("post") if isinstance(plan_obj.get("post"), dict) else {}
    language = str(plan_obj.get("language") or "en").strip() or "en"
    dialect = str(plan_obj.get("dialect") or "").strip()

    media_list: list[dict[str, Any]] = []
    for rec in output_records or ():
        if not isinstance(rec, dict):
            continue
        item: dict[str, Any] = {
            "id": str(rec.get("id") or ""),
            "panel": str(rec.get("panel") or ""),
            "size": str(rec.get("size") or ""),
            "file": str(rec.get("file") or ""),
            "sha256": str(rec.get("sha256") or ""),
        }
        if rec.get("px"):
            item["px"] = rec["px"]
        media_list.append(item)

    valid_panel_ids: set[str] | None = None
    if "items" in plan_obj and isinstance(plan_obj["items"], list):
        valid_panel_ids = {
            str(item["id"]).strip()
            for item in plan_obj["items"]
            if isinstance(item, dict) and item.get("job") == "panel" and isinstance(item.get("id"), str) and item["id"].strip()
        }

    variant_entries: list[dict[str, Any]] = []
    for idx, variant in enumerate(post.get("variants") or ()):
        if not isinstance(variant, dict):
            continue
        ch_name = str(variant.get("channel") or "").strip()
        ch_doc = _get_channel(ch_name) or {}
        errs, warns, preview = lint_variant(
            variant,
            channel_doc=ch_doc,
            language=language,
            dialect=dialect,
            valid_panel_ids=valid_panel_ids,
            variant_index=idx,
        )
        canonical = preview["canonical_channel"] or ch_name
        raw_text = str(variant.get("text") or "").strip()
        thread_list = [s.strip() for s in (variant.get("thread") or ()) if isinstance(s, str) and s.strip()]
        extra_tags = variant.get("hashtags") if isinstance(variant.get("hashtags"), (list, tuple)) else ()
        combined = "\n".join(part for part in (raw_text, *thread_list) if part)
        hashtags = extract_hashtags(combined, extra_tags=extra_tags)
        alt_map = preview["alt_text"]

        enriched_pac: list[dict[str, Any]] = []
        for entry in preview["posts_and_comments"]:
            refs = list(entry.get("media_refs") or ())
            resolved_media = _resolve_media_for_refs(refs, canonical, media_list, alt_map) if refs else []
            enriched_pac.append({
                "text": entry["text"],
                "media_refs": refs,
                "media": resolved_media,
            })

        first_comment_txt = str(variant.get("first_comment") or "").strip()
        media_refs_list = [str(r).strip() for r in (variant.get("media_refs") or ()) if isinstance(r, str) and r.strip()]
        variant_entries.append({
            "channel": preview["channel"],
            "canonical_channel": canonical,
            "text": raw_text,
            "thread": thread_list,
            "first_comment": first_comment_txt,
            "media_refs": media_refs_list,
            "posts_and_comments": enriched_pac,
            "hashtags": hashtags,
            "alt_text": alt_map,
            "preview": preview,
            "errors": errs,
            "warnings": warns,
        })

    src_url = str(post.get("source_url") or "").strip() or None
    return {
        "version": BUNDLE_VERSION,
        "run_id": str(run_id or ""),
        "format": str(plan_obj.get("format") or ""),
        "language": language,
        "source_url": src_url,
        "media": media_list,
        "pdf": dict(pdf_record) if isinstance(pdf_record, dict) else None,
        "variants": variant_entries,
    }


# --- Offline read-only HTML preview renderer (`out/preview.html`) --------------------------------


def _safe_local_img_src(raw_file: str) -> str:
    """Resolve a safe relative filename for `<img src>` inside `out/preview.html`."""
    cleaned = str(raw_file or "").strip().replace("\\", "/")
    if not cleaned or _UNSAFE_IMG_SCHEME_RE.match(cleaned) or ".." in cleaned.split("/"):
        return ""
    if "/out/" in cleaned:
        return cleaned.split("/out/", 1)[1]
    if cleaned.startswith("out/"):
        return cleaned[len("out/"):]
    return Path(cleaned).name


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _render_verify_summary(verify_report: dict[str, Any] | None) -> str:
    if not isinstance(verify_report, dict) or not verify_report:
        return '<span class="badge badge-muted">verify: pending</span>'
    status = str(verify_report.get("status") or "unknown").strip().lower()
    cls = "badge-ok" if status in ("pass", "ok", "passed") else "badge-fail" if status in ("fail", "failed", "error") else "badge-warn"
    rows = verify_report.get("rows") or verify_report.get("failed") or ()
    failed_count = sum(
        1 for r in rows
        if isinstance(r, dict) and str(r.get("status") or "").lower() == "fail"
    )
    suffix = f" ({failed_count} failed)" if failed_count else ""
    return f'<span class="badge {cls}">verify: {_esc(status)}{_esc(suffix)}</span>'


def render_post_preview_html(
    run_id: str,
    plan: dict[str, Any],
    bundle: dict[str, Any],
    *,
    verify_report: dict[str, Any] | None = None,
) -> str:
    """Render a read-only, zero-JS, strict-CSP offline HTML preview (`out/preview.html`)."""
    plan_obj = plan if isinstance(plan, dict) else {}
    bundle_obj = bundle if isinstance(bundle, dict) else {}
    fmt_name = str(bundle_obj.get("format") or plan_obj.get("format") or "")
    language = str(bundle_obj.get("language") or plan_obj.get("language") or "en")
    source_url = bundle_obj.get("source_url")
    pdf_info = bundle_obj.get("pdf") if isinstance(bundle_obj.get("pdf"), dict) else None
    all_media = bundle_obj.get("media") if isinstance(bundle_obj.get("media"), list) else []
    variants = bundle_obj.get("variants") if isinstance(bundle_obj.get("variants"), list) else []

    header_badges = [
        f'<span class="badge badge-info">run: {_esc(run_id)}</span>',
        f'<span class="badge badge-muted">format: {_esc(fmt_name or "static")}</span>',
        f'<span class="badge badge-muted">lang: {_esc(language)}</span>',
        _render_verify_summary(verify_report),
    ]
    if pdf_info:
        pdf_name = _safe_local_img_src(str(pdf_info.get("file") or "carousel.pdf")) or "carousel.pdf"
        pages = pdf_info.get("pages")
        pages_note = f" ({pages} pages)" if isinstance(pages, int) and pages > 0 else ""
        header_badges.append(f'<span class="badge badge-ok">PDF: {_esc(pdf_name)}{_esc(pages_note)}</span>')

    source_block = (
        f'<p class="meta-line"><strong>Source:</strong> <code>{_esc(source_url)}</code></p>'
        if source_url
        else ""
    )

    cards_html: list[str] = []
    for v_idx, variant in enumerate(variants):
        if not isinstance(variant, dict):
            continue
        preview = variant.get("preview") if isinstance(variant.get("preview"), dict) else {}
        ch_raw = str(variant.get("channel") or preview.get("channel") or f"variant-{v_idx + 1}")
        ch_canon = str(variant.get("canonical_channel") or preview.get("canonical_channel") or ch_raw)
        ch_label = ch_canon if ch_canon == ch_raw else f"{ch_canon} ({ch_raw})"

        eff = int(preview.get("effective_chars") or 0)
        max_c = int(preview.get("max_chars") or 0)
        rec_c = int(preview.get("recommended_chars") or 0)
        util = float(preview.get("utilization_pct") or 0.0)
        fold_c = int(preview.get("fold_chars") or 0)
        truncated = bool(preview.get("below_fold_truncated"))
        above_fold = str(preview.get("above_fold_text") or "")
        pac = variant.get("posts_and_comments") if isinstance(variant.get("posts_and_comments"), list) else (
            preview.get("posts_and_comments") if isinstance(preview.get("posts_and_comments"), list) else []
        )
        hashtags = variant.get("hashtags") if isinstance(variant.get("hashtags"), list) else []
        alt_map = variant.get("alt_text") if isinstance(variant.get("alt_text"), dict) else (
            preview.get("alt_text") if isinstance(preview.get("alt_text"), dict) else {}
        )
        v_errs = variant.get("errors") if isinstance(variant.get("errors"), list) else []
        v_warns = variant.get("warnings") if isinstance(variant.get("warnings"), list) else []

        # Visual gallery for this variant
        variant_media: list[dict[str, Any]] = []
        if pac and isinstance(pac[0], dict) and isinstance(pac[0].get("media"), list) and pac[0]["media"]:
            variant_media = [m for m in pac[0]["media"] if isinstance(m, dict)]
        elif all_media:
            prefix = f"{ch_canon}/"
            matched = [m for m in all_media if isinstance(m, dict) and str(m.get("size") or "").startswith(prefix)]
            variant_media = matched or [m for m in all_media if isinstance(m, dict)]

        gallery_parts: list[str] = []
        for m in variant_media:
            src = _safe_local_img_src(str(m.get("file") or ""))
            if not src:
                continue
            panel_id = str(m.get("panel") or m.get("id") or "")
            alt_desc = str(m.get("alt_text") or alt_map.get(panel_id) or "")
            size_lbl = str(m.get("size") or "")
            gallery_parts.append(
                "<figure class=\"media-tile\">"
                f"<img src=\"{_esc(src)}\" alt=\"{_esc(alt_desc)}\" />"
                f"<figcaption>{_esc(panel_id)} · {_esc(size_lbl)}</figcaption>"
                "</figure>"
            )
        gallery_html = f'<div class="media-grid">{"".join(gallery_parts)}</div>' if gallery_parts else ""

        # Main caption with explicit fold divider when truncated
        primary_text = str(pac[0].get("text") or "") if pac and isinstance(pac[0], dict) else ""
        if truncated and above_fold and primary_text.startswith(above_fold):
            below_fold = primary_text[len(above_fold):]
            caption_inner = (
                f'<div class="caption-text">{_esc(above_fold)}</div>'
                f'<div class="fold-divider"><span>...see more (fold at {fold_c})</span></div>'
                f'<div class="caption-text caption-below">{_esc(below_fold)}</div>'
            )
        else:
            caption_inner = f'<div class="caption-text">{_esc(primary_text)}</div>'

        # Distinguish thread items vs first_comment from remaining posts_and_comments
        ch_doc = _get_channel(ch_canon) or {}
        ch_post = ch_doc.get("post") if isinstance(ch_doc.get("post"), dict) else {}
        tail_entries = [e for e in pac[1:] if isinstance(e, dict) and str(e.get("text") or "").strip()]
        fc_text = ""
        thread_replies: list[str] = []
        if tail_entries:
            if ch_post.get("supports_first_comment") and not ch_post.get("supports_thread"):
                fc_text = str(tail_entries[-1]["text"])
                thread_replies = [str(e["text"]) for e in tail_entries[:-1]]
            else:
                # If raw plan variant has explicit first_comment, check match against last entry
                raw_variants = (plan_obj.get("post") or {}).get("variants") if isinstance(plan_obj.get("post"), dict) else None
                raw_fc_val = ""
                if isinstance(raw_variants, list) and v_idx < len(raw_variants) and isinstance(raw_variants[v_idx], dict):
                    raw_fc_val = str(raw_variants[v_idx].get("first_comment") or "").strip()
                if raw_fc_val and str(tail_entries[-1]["text"]).strip() == raw_fc_val:
                    fc_text = raw_fc_val
                    thread_replies = [str(e["text"]) for e in tail_entries[:-1]]
                else:
                    thread_replies = [str(e["text"]) for e in tail_entries]

        replies_html = ""
        if thread_replies:
            items_html = "".join(
                f'<div class="reply-box"><div class="sub-label">Part {r_idx + 2}</div>'
                f'<div class="caption-text">{_esc(r_text)}</div></div>'
                for r_idx, r_text in enumerate(thread_replies)
            )
            replies_html = f'<div class="thread-list">{items_html}</div>'

        fc_html = (
            '<div class="comment-box">'
            '<div class="sub-label">First comment</div>'
            f'<div class="caption-text">{_esc(fc_text)}</div>'
            '</div>'
            if fc_text
            else ""
        )

        tags_html = (
            '<div class="tags-row">' + "".join(f'<span class="tag-pill">{_esc(t)}</span>' for t in hashtags) + '</div>'
            if hashtags
            else ""
        )

        alt_rows = "".join(
            f'<li><code>{_esc(pid)}</code>: {_esc(desc)}</li>'
            for pid, desc in alt_map.items()
        )
        alt_html = (
            f'<div class="alt-box"><div class="sub-label">Alt text</div><ul>{alt_rows}</ul></div>'
            if alt_rows
            else ""
        )

        diag_items: list[str] = []
        for err in v_errs:
            if isinstance(err, dict):
                diag_items.append(
                    f'<li class="diag-err"><strong>{_esc(err.get("code") or err.get("class") or "error")}</strong>: '
                    f'{_esc(err.get("rule") or err.get("message") or "")}</li>'
                )
        for warn in v_warns:
            if isinstance(warn, dict):
                diag_items.append(
                    f'<li class="diag-warn"><strong>{_esc(warn.get("code") or "warning")}</strong>: '
                    f'{_esc(warn.get("message") or "")}</li>'
                )
        diag_html = f'<ul class="diag-list">{"".join(diag_items)}</ul>' if diag_items else ""

        status_badge = (
            f'<span class="badge badge-fail">{len(v_errs)} error(s)</span>'
            if v_errs
            else (
                f'<span class="badge badge-warn">{len(v_warns)} warning(s)</span>'
                if v_warns
                else '<span class="badge badge-ok">copy clean</span>'
            )
        )
        count_badge = f'<span class="badge badge-muted">{eff} / {max_c} ({util:.1f}% · rec {rec_c})</span>'
        hash_badge = f'<span class="badge badge-muted">{len(hashtags)} tag(s)</span>'

        cards_html.append(
            '<section class="card">'
            '<header class="card-head">'
            f'<h2>{_esc(ch_label)}</h2>'
            f'<div class="badge-row">{status_badge}{count_badge}{hash_badge}</div>'
            '</header>'
            f'{gallery_html}'
            f'<div class="caption-box">{caption_inner}</div>'
            f'{replies_html}'
            f'{fc_html}'
            f'{tags_html}'
            f'{alt_html}'
            f'{diag_html}'
            '</section>'
        )

    body_content = "".join(cards_html) if cards_html else (
        '<section class="card"><p class="meta-line">No post copy variants in this run.</p></section>'
    )

    return (
        "<!doctype html>\n"
        f'<html lang="{_esc(language)}">\n'
        "<head>\n"
        '  <meta charset="utf-8" />\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1" />\n'
        '  <meta http-equiv="Content-Security-Policy" '
        'content="default-src \'none\'; img-src \'self\' file:; style-src \'unsafe-inline\'" />\n'
        f"  <title>Post Preview · {_esc(run_id)}</title>\n"
        "  <style>\n"
        "    * { box-sizing: border-box; }\n"
        "    body { margin: 0; padding: 24px; background: #0f1115; color: #eef2f7; "
        "font-family: system-ui, -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; line-height: 1.5; }\n"
        "    main { max-width: 980px; margin: 0 auto; display: grid; gap: 20px; }\n"
        "    .top-bar { background: #171a21; border: 1px solid #282e3a; border-radius: 12px; padding: 18px 20px; }\n"
        "    .top-bar h1 { margin: 0 0 10px 0; font-size: 20px; font-weight: 700; }\n"
        "    .badge-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }\n"
        "    .badge { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; }\n"
        "    .badge-info { background: #1e3a5f; color: #b8dcff; }\n"
        "    .badge-muted { background: #232833; color: #c5ccd8; }\n"
        "    .badge-ok { background: #173c2a; color: #9cf0c0; }\n"
        "    .badge-warn { background: #473614; color: #ffd98a; }\n"
        "    .badge-fail { background: #4d1c22; color: #ffadb6; }\n"
        "    .meta-line { margin: 10px 0 0 0; font-size: 13px; color: #b8c0ce; }\n"
        "    code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }\n"
        "    .card { background: #171a21; border: 1px solid #282e3a; border-radius: 12px; padding: 18px 20px; display: grid; gap: 14px; }\n"
        "    .card-head { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; }\n"
        "    .card-head h2 { margin: 0; font-size: 17px; text-transform: uppercase; letter-spacing: 0.04em; }\n"
        "    .media-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(180px, 1fr)); gap: 12px; }\n"
        "    .media-tile { margin: 0; background: #101319; border: 1px solid #252b37; border-radius: 8px; overflow: hidden; }\n"
        "    .media-tile img { display: block; width: 100%; height: auto; }\n"
        "    .media-tile figcaption { padding: 6px 8px; font-size: 11px; color: #9ea8b8; }\n"
        "    .caption-box { background: #11141a; border: 1px solid #252b37; border-radius: 8px; padding: 14px; }\n"
        "    .caption-text { white-space: pre-wrap; word-break: break-word; font-size: 14px; color: #f2f5fa; }\n"
        "    .caption-below { opacity: 0.85; }\n"
        "    .fold-divider { display: flex; align-items: center; gap: 10px; margin: 10px 0; color: #f5b942; font-size: 12px; font-weight: 600; }\n"
        "    .fold-divider::before, .fold-divider::after { content: ''; flex: 1; border-top: 1px dashed #f5b942; }\n"
        "    .thread-list { display: grid; gap: 10px; }\n"
        "    .reply-box, .comment-box, .alt-box { background: #121720; border-left: 3px solid #4a78c2; border-radius: 6px; padding: 10px 12px; }\n"
        "    .comment-box { border-left-color: #3da36c; }\n"
        "    .alt-box { border-left-color: #8b7ec8; font-size: 13px; color: #cfd6e3; }\n"
        "    .alt-box ul { margin: 6px 0 0 0; padding-left: 18px; }\n"
        "    .sub-label { font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em; color: #9bb0cf; margin-bottom: 4px; }\n"
        "    .tags-row { display: flex; flex-wrap: wrap; gap: 6px; }\n"
        "    .tag-pill { background: #202633; color: #a7c7f9; padding: 2px 8px; border-radius: 999px; font-size: 12px; }\n"
        "    .diag-list { margin: 0; padding-left: 18px; font-size: 13px; display: grid; gap: 4px; }\n"
        "    .diag-err { color: #ffadb6; }\n"
        "    .diag-warn { color: #ffd98a; }\n"
        "  </style>\n"
        "</head>\n"
        "<body>\n"
        "  <main>\n"
        '    <header class="top-bar">\n'
        f"      <h1>Social Post Preview · {_esc(run_id)}</h1>\n"
        f'      <div class="badge-row">{"".join(header_badges)}</div>\n'
        f"      {source_block}\n"
        "    </header>\n"
        f"    {body_content}\n"
        "  </main>\n"
        "</body>\n"
        "</html>\n"
    )


# --- Dynamic 2-step channel discovery block (`channels_guide_block`) -----------------------------


def channels_guide_block(channel_names: list[str] | None = None) -> str:
    """Build a compact 2-step channel discovery summary read dynamically from `packs/sizes/*.yaml`.

    - With `channel_names=None`: returns Step 1 compact table across all declared channels.
    - With specific `channel_names`: returns Step 2 detailed limits, sizes, and `style_cues`.
    """
    if channel_names:
        sections: list[str] = ["CHANNELS  Detailed rules for requested channel(s):"]
        for raw_name in channel_names:
            doc = _get_channel(raw_name)
            if not isinstance(doc, dict):
                sections.append(f"          `{raw_name}`: unknown channel (available: {', '.join(_list_channels())})")
                continue
            canonical = str(doc.get("platform") or raw_name)
            aliases = [str(a) for a in (doc.get("aliases") or ()) if isinstance(a, str) and a.strip()]
            alias_note = f" (aliases: {', '.join(aliases)})" if aliases else ""
            post_cfg = doc.get("post") if isinstance(doc.get("post"), dict) else {}
            sizes_map = doc.get("sizes") if isinstance(doc.get("sizes"), dict) else {}
            size_list = ", ".join(
                f"`{canonical}/{s_name}` ({s_rec.get('shape', '?')})"
                for s_name, s_rec in sizes_map.items()
                if isinstance(s_rec, dict)
            )
            unit = post_cfg.get("count_unit", "chars")
            url_cost = int(post_cfg.get("url_char_cost") or 0)
            url_note = f" · url_cost={url_cost}" if url_cost > 0 else ""
            flags = [
                label
                for key, label in (
                    ("supports_thread", "thread"),
                    ("supports_first_comment", "first_comment"),
                    ("split_url_recommended", "split_url"),
                    ("supports_pdf_carousel", "pdf_carousel"),
                )
                if post_cfg.get(key)
            ]
            sections.append(
                f"          `{canonical}`{alias_note}: max {post_cfg.get('max_chars', '?')} {unit} "
                f"(rec {post_cfg.get('recommended_chars', '?')}, fold {post_cfg.get('fold_chars', 0)}{url_note}) · "
                f"tags <= {post_cfg.get('max_hashtags')} · alt <= {post_cfg.get('alt_text_max')} · "
                f"imgs <= {post_cfg.get('max_images', 0)} · flags: {', '.join(flags) or 'none'}"
            )
            if size_list:
                sections.append(f"            sizes: {size_list}")
            cues = [str(c).strip() for c in (post_cfg.get("style_cues") or ()) if isinstance(c, str) and c.strip()]
            for cue in cues:
                sections.append(f"            - {cue}")
        return "\n".join(sections)

    rows: list[str] = [
        "CHANNELS  Declarative social copy rules (step 1 summary; request specific channel names for full style cues):"
    ]
    for canonical in _list_channels():
        doc = _get_channel(canonical)
        if not isinstance(doc, dict):
            continue
        post_cfg = doc.get("post")
        if not isinstance(post_cfg, dict):
            continue
        aliases = [str(a) for a in (doc.get("aliases") or ()) if isinstance(a, str) and a.strip()]
        alias_str = f" [{', '.join(aliases)}]" if aliases else ""
        unit = "gr" if str(post_cfg.get("count_unit") or "chars") == "graphemes" else "ch"
        url_cost = int(post_cfg.get("url_char_cost") or 0)
        url_bit = f" url={url_cost}" if url_cost > 0 else ""
        caps = [
            tag
            for key, tag in (
                ("supports_thread", "thread"),
                ("supports_first_comment", "1st-comment"),
                ("split_url_recommended", "split-url"),
                ("supports_pdf_carousel", "pdf"),
            )
            if post_cfg.get(key)
        ]
        rows.append(
            f"          `{canonical}`{alias_str}: max={post_cfg.get('max_chars')}{unit} "
            f"rec={post_cfg.get('recommended_chars')} fold={post_cfg.get('fold_chars')}{url_bit} "
            f"tags<={post_cfg.get('max_hashtags')} alt<={post_cfg.get('alt_text_max')} "
            f"imgs<={post_cfg.get('max_images')} ({', '.join(caps) or 'standard'})"
        )
    return "\n".join(rows)
