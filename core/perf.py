"""Post-publish performance ingestion, duration-banded median diagnostics, hook attribution,
1-variable hook re-cut proposals, and OpenClips Reflection candidates.

Tenant storage layout:
- `<workspace>/accounts/<account_id>/perf.sqlite` (SQLite WAL with `perf_posts`,
  `perf_snapshots`, and `perf_diagnostics` tables)

Level 0 module: imports only Python stdlib and Level 0 `core` modules. No network, no child
processes, and no hard-coded provider, model, style, format, sheet, size, layout, or font names.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import statistics

from core import accounts, data, files, memory, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

PERF_DB_FILE = "perf.sqlite"
PERF_LEASE_NAME = "perf-db"

_DEFAULT_BANDS: tuple[dict, ...] = (
    {"name": "micro", "min_s": 0, "max_s": 15},
    {"name": "short", "min_s": 15, "max_s": 35},
    {"name": "mid", "min_s": 35, "max_s": 65},
    {"name": "long", "min_s": 65, "max_s": 999999},
)

_DEFAULT_THRESHOLDS: dict[str, float | int] = {
    "min_band_sample": 3,
    "low_ratio": 0.75,
    "high_cost_ratio": 1.33,
    "strong_body_retention_ratio": 1.0,
    "strong_body_retention_floor": 0.55,
    "retention_cliff_drop_pct": 0.20,
    "mid_drop_max_t_pct": 0.50,
    "fatigue_freq_delta_pct": 0.15,
    "fatigue_ctr_delta_pct": -0.20,
    "min_attribution_samples": 2,
    "attribution_lift_threshold": 1.25,
    "attribution_drag_threshold": 0.75,
}

_DEFAULT_RULE_ORDER: tuple[str, ...] = (
    "low_hook",
    "mid_drop",
    "end_drop",
    "low_sends_shares",
    "low_saves",
    "low_follows",
    "low_ctr",
    "high_cpa",
    "creative_fatigue",
    "unit_econ_breach",
)

_DEFAULT_RULE_METRICS: dict[str, str] = {
    "low_hook": "hook_3s_rate",
    "mid_drop": "avg_pct_viewed",
    "end_drop": "completion_rate",
    "low_sends_shares": "share_rate",
    "low_saves": "save_rate",
    "low_follows": "follow_rate",
    "low_ctr": "ctr",
    "high_cpa": "cpa",
    "creative_fatigue": "frequency",
    "unit_econ_breach": "roas",
}

_DEFAULT_STATIC_RULES: tuple[dict, ...] = (
    {
        "id": "low_carousel_swipe_completion",
        "order": 11,
        "stage": "carousel_retention",
        "label": "Low Carousel Swipe Completion",
        "metric": "swipe_completion_rate",
        "direction": "low",
        "severity": "high",
        "applies_to": ["carousel"],
        "action": "Sharpen slide 1's hook promise and slide 2's payoff bridge; cut redundant middle slides.",
    },
    {
        "id": "low_static_save_per_reach",
        "order": 12,
        "stage": "engagement_static",
        "label": "Low Static Save-Per-Reach Rate",
        "metric": "save_per_reach",
        "direction": "low",
        "severity": "medium",
        "applies_to": ["static", "carousel"],
        "action": "Increase reference utility with a clearer comparison table, benchmark stat, or reusable checklist.",
    },
    {
        "id": "low_caption_engagement",
        "order": 13,
        "stage": "engagement_copy",
        "label": "Low Caption / Reply Engagement",
        "metric": "comment_rate",
        "direction": "low",
        "severity": "medium",
        "applies_to": ["static", "carousel", "thread"],
        "action": "Strengthen the opening line, take a clearer point of view, and close with one specific question.",
    },
    {
        "id": "low_link_ctr_split_url",
        "order": 14,
        "stage": "acquisition_static",
        "label": "Low Link CTR / Split-URL",
        "metric": "ctr",
        "alt_metric": "link_clicks",
        "direction": "low",
        "severity": "high",
        "applies_to": ["static", "carousel", "thread"],
        "action": "Move external links to `first_comment` on split-URL networks and align the visual CTA with the destination.",
    },
)

_VIDEO_RETENTION_METRICS: frozenset[str] = frozenset({
    "hook_3s_rate",
    "viewed_vs_swiped",
    "avg_pct_viewed",
    "completion_rate",
})

_NON_VIDEO_POST_KINDS: frozenset[str] = frozenset({
    "static",
    "carousel",
    "thread",
})

_POST_KIND_ALIASES: dict[str, str] = {
    "video": "video",
    "clip": "video",
    "static": "static",
    "image": "static",
    "photo": "static",
    "graphic": "static",
    "single": "static",
    "post": "static",
    "text": "static",
    "carousel": "carousel",
    "document": "carousel",
    "pdf": "carousel",
    "slides": "carousel",
    "slide": "carousel",
    "deck": "carousel",
    "thread": "thread",
}

_MEDIAN_METRICS: tuple[str, ...] = (
    "hook_3s_rate",
    "viewed_vs_swiped",
    "avg_watch_s",
    "avg_pct_viewed",
    "completion_rate",
    "views",
    "reach",
    "impressions",
    "share_rate",
    "save_rate",
    "follow_rate",
    "swipe_completion_rate",
    "save_per_reach",
    "comment_rate",
    "profile_visit_rate",
    "repost_rate",
    "ctr",
    "cvr",
    "cpc",
    "cpm",
    "cpa",
    "cpl",
    "roas",
    "frequency",
)

_NUMERIC_POST_FIELDS: tuple[str, ...] = (
    "duration_s",
    "views",
    "reach",
    "impressions",
    "hook_3s_rate",
    "viewed_vs_swiped",
    "avg_watch_s",
    "avg_pct_viewed",
    "completion_rate",
    "likes",
    "comments",
    "shares",
    "saves",
    "follows",
    "profile_visits",
    "clicks",
    "ctr",
    "cpc",
    "cpm",
    "spend",
    "leads",
    "conversions",
    "cvr",
    "cpa",
    "cpl",
    "revenue",
    "roas",
    "frequency",
    "share_rate",
    "save_rate",
    "follow_rate",
    "carousel_swipes",
    "carousel_last_slide_views",
    "link_clicks",
    "bookmarks",
    "reposts",
    "swipe_completion_rate",
    "save_per_reach",
    "comment_rate",
    "profile_visit_rate",
    "repost_rate",
)

_TEXT_POST_FIELDS: tuple[str, ...] = (
    "post_id",
    "channel",
    "run_id",
    "board_id",
    "style_pack",
    "output_format",
    "hook_mechanism",
    "goal",
    "topic",
    "published_at",
    "post_kind",
    "preset_id",
    "layout_id",
    "archetype",
)

_UNIT_RATE_FIELDS: frozenset[str] = frozenset({
    "hook_3s_rate",
    "viewed_vs_swiped",
    "completion_rate",
    "ctr",
    "cvr",
    "share_rate",
    "save_rate",
    "follow_rate",
    "swipe_completion_rate",
    "save_per_reach",
    "comment_rate",
    "profile_visit_rate",
    "repost_rate",
})

_KNOWN_INPUT_FIELDS: frozenset[str] = frozenset({
    *_TEXT_POST_FIELDS,
    *_NUMERIC_POST_FIELDS,
    "duration_band",
    "retention_curve",
    "snapshot_at",
})

_PERF_POST_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("post_kind", "TEXT NOT NULL DEFAULT ''"),
    ("preset_id", "TEXT NOT NULL DEFAULT ''"),
    ("layout_id", "TEXT NOT NULL DEFAULT ''"),
    ("archetype", "TEXT NOT NULL DEFAULT ''"),
    ("carousel_swipes", "REAL"),
    ("carousel_last_slide_views", "REAL"),
    ("link_clicks", "REAL"),
    ("bookmarks", "REAL"),
    ("reposts", "REAL"),
    ("swipe_completion_rate", "REAL"),
    ("save_per_reach", "REAL"),
    ("comment_rate", "REAL"),
    ("profile_visit_rate", "REAL"),
    ("repost_rate", "REAL"),
)

_EPS = 1e-9

_PERF_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS perf_posts (
    post_id TEXT PRIMARY KEY,
    channel TEXT NOT NULL DEFAULT '',
    run_id TEXT NOT NULL DEFAULT '',
    board_id TEXT NOT NULL DEFAULT '',
    style_pack TEXT NOT NULL DEFAULT '',
    output_format TEXT NOT NULL DEFAULT '',
    hook_mechanism TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT '',
    topic TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    post_kind TEXT NOT NULL DEFAULT '',
    preset_id TEXT NOT NULL DEFAULT '',
    layout_id TEXT NOT NULL DEFAULT '',
    archetype TEXT NOT NULL DEFAULT '',
    duration_s REAL,
    duration_band TEXT NOT NULL DEFAULT 'unknown',
    views REAL,
    reach REAL,
    impressions REAL,
    hook_3s_rate REAL,
    viewed_vs_swiped REAL,
    avg_watch_s REAL,
    avg_pct_viewed REAL,
    completion_rate REAL,
    likes REAL,
    comments REAL,
    shares REAL,
    saves REAL,
    follows REAL,
    profile_visits REAL,
    clicks REAL,
    ctr REAL,
    cpc REAL,
    cpm REAL,
    spend REAL,
    leads REAL,
    conversions REAL,
    cvr REAL,
    cpa REAL,
    cpl REAL,
    revenue REAL,
    roas REAL,
    frequency REAL,
    share_rate REAL,
    save_rate REAL,
    follow_rate REAL,
    carousel_swipes REAL,
    carousel_last_slide_views REAL,
    link_clicks REAL,
    bookmarks REAL,
    reposts REAL,
    swipe_completion_rate REAL,
    save_per_reach REAL,
    comment_rate REAL,
    profile_visit_rate REAL,
    repost_rate REAL,
    retention_curve_json TEXT NOT NULL DEFAULT '[]',
    extra_json TEXT NOT NULL DEFAULT '{}',
    snapshot_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_perf_posts_band
    ON perf_posts (duration_band, published_at DESC);

CREATE INDEX IF NOT EXISTS idx_perf_posts_hook
    ON perf_posts (hook_mechanism, style_pack);

CREATE TABLE IF NOT EXISTS perf_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id TEXT NOT NULL,
    snapshot_at TEXT NOT NULL,
    duration_band TEXT NOT NULL DEFAULT 'unknown',
    views REAL,
    impressions REAL,
    hook_3s_rate REAL,
    viewed_vs_swiped REAL,
    avg_pct_viewed REAL,
    completion_rate REAL,
    share_rate REAL,
    save_rate REAL,
    follow_rate REAL,
    clicks REAL,
    ctr REAL,
    spend REAL,
    leads REAL,
    conversions REAL,
    cpa REAL,
    cpl REAL,
    revenue REAL,
    roas REAL,
    frequency REAL,
    retention_curve_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_perf_snapshots_post
    ON perf_snapshots (post_id, snapshot_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS perf_diagnostics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id TEXT NOT NULL,
    diagnosed_at TEXT NOT NULL,
    duration_band TEXT NOT NULL DEFAULT 'unknown',
    median_source TEXT NOT NULL DEFAULT 'overall',
    rules_triggered_json TEXT NOT NULL DEFAULT '[]',
    findings_json TEXT NOT NULL DEFAULT '[]',
    recut_proposal_json TEXT,
    summary TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_perf_diagnostics_post
    ON perf_diagnostics (post_id, diagnosed_at DESC, id DESC);
"""


# --- Rules & Parsing Helpers ---------------------------------------------------------------------

def _load_rules(rules: dict | None = None) -> dict:
    loaded = data.perf_rules() if rules is None else rules
    if not isinstance(loaded, dict):
        loaded = {}
    bands = loaded.get("duration_bands")
    if not isinstance(bands, list) or not bands:
        bands = [dict(b) for b in _DEFAULT_BANDS]
    thresholds = dict(_DEFAULT_THRESHOLDS)
    raw_thresholds = loaded.get("thresholds")
    if isinstance(raw_thresholds, dict):
        thresholds.update(raw_thresholds)
    diag_rules = loaded.get("diagnostic_rules")
    if not isinstance(diag_rules, list):
        diag_rules = []
    static_diag_rules = loaded.get("static_diagnostic_rules")
    if not isinstance(static_diag_rules, list):
        static_diag_rules = []
    recut_policy = loaded.get("recut_policy")
    if not isinstance(recut_policy, dict):
        recut_policy = {}
    reflection_policy = loaded.get("reflection_policy")
    if not isinstance(reflection_policy, dict):
        reflection_policy = {}
    return {
        "version": loaded.get("version", 1),
        "duration_bands": bands,
        "thresholds": thresholds,
        "diagnostic_rules": diag_rules,
        "static_diagnostic_rules": static_diag_rules,
        "recut_policy": recut_policy,
        "reflection_policy": reflection_policy,
    }


def _rule_meta_map(cfg: dict) -> dict[str, dict]:
    by_id: dict[str, dict] = {}
    combined = [
        *(cfg.get("diagnostic_rules") or ()),
        *(cfg.get("static_diagnostic_rules") or ()),
    ]
    for idx, entry in enumerate(combined, 1):
        if isinstance(entry, dict) and entry.get("id"):
            rid = str(entry["id"])
            raw_applies = entry.get("applies_to")
            applies_to = (
                [_clean_text(k).lower() for k in raw_applies if _clean_text(k)]
                if isinstance(raw_applies, (list, tuple, set, frozenset))
                else []
            )
            by_id[rid] = {
                "id": rid,
                "order": int(entry.get("order") or idx),
                "stage": str(entry.get("stage") or "funnel"),
                "label": str(entry.get("label") or rid),
                "metric": str(entry.get("metric") or _DEFAULT_RULE_METRICS.get(rid, "")),
                "alt_metric": str(entry.get("alt_metric") or ""),
                "direction": str(entry.get("direction") or ""),
                "severity": str(entry.get("severity") or "medium"),
                "applies_to": applies_to,
                "action": str(entry.get("action") or ""),
            }
    for idx, rid in enumerate(_DEFAULT_RULE_ORDER, 1):
        if rid not in by_id:
            by_id[rid] = {
                "id": rid,
                "order": idx,
                "stage": "funnel",
                "label": rid,
                "metric": _DEFAULT_RULE_METRICS.get(rid, ""),
                "alt_metric": "",
                "direction": "",
                "severity": "critical" if rid == "unit_econ_breach" else "medium",
                "applies_to": [],
                "action": "",
            }
    for entry in _DEFAULT_STATIC_RULES:
        rid = str(entry["id"])
        if rid not in by_id:
            by_id[rid] = {
                "id": rid,
                "order": int(entry["order"]),
                "stage": str(entry["stage"]),
                "label": str(entry["label"]),
                "metric": str(entry["metric"]),
                "alt_metric": str(entry.get("alt_metric") or ""),
                "direction": str(entry.get("direction") or ""),
                "severity": str(entry["severity"]),
                "applies_to": list(entry.get("applies_to") or ()),
                "action": str(entry["action"]),
            }
    return by_id


def _clean_text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _parse_duration_str(text: str) -> float | None:
    cleaned = text.strip().lower()
    if not cleaned:
        return None
    hms = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)", cleaned)
    if hms:
        return float(int(hms.group(1)) * 3600 + int(hms.group(2)) * 60 + float(hms.group(3)))
    ms = re.fullmatch(r"(\d+):(\d{1,2}(?:\.\d+)?)", cleaned)
    if ms:
        return float(int(ms.group(1)) * 60 + float(ms.group(2)))
    sec = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?)", cleaned)
    if sec:
        return float(sec.group(1))
    return None


def _to_float(value, *, is_duration: bool = False, is_unit_rate: bool = False, is_pct_viewed: bool = False) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    has_pct_sign = False
    if isinstance(value, (int, float)):
        num = float(value)
    elif isinstance(value, str):
        raw = value.strip()
        if not raw or raw.lower() in ("-", "--", "n/a", "na", "null", "none", "nan"):
            return None
        if is_duration:
            dur = _parse_duration_str(raw)
            if dur is not None:
                return dur if math.isfinite(dur) else None
        if raw.endswith("%"):
            has_pct_sign = True
            raw = raw[:-1].strip()
        # Strip currency markers and handle US thousands vs European/BHS decimal commas cleanly.
        raw = re.sub(r"[$€£¥]", "", raw)
        raw = re.sub(r"\b(?:USD|EUR|GBP)\b", "", raw, flags=re.IGNORECASE).strip()
        if re.fullmatch(r"-?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", raw):
            raw = raw.replace(",", "")
        elif "," in raw and "." in raw and raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"-?\d+,\d+", raw):
            raw = raw.replace(",", ".")
        try:
            num = float(raw)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(num):
        return None
    if has_pct_sign:
        return num / 100.0
    if is_unit_rate and 1.0 < num <= 100.0:
        return num / 100.0
    if is_pct_viewed and num > 10.0:
        return num / 100.0
    return num


def _safe_div(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den <= 0:
        return None
    val = num / den
    return val if math.isfinite(val) else None


def _safe_segment(value: str) -> bool:
    return bool(value) and "/" not in value and "\\" not in value and ".." not in value and "\x00" not in value and not value.startswith(".")


def _normalize_retention_curve(raw, duration_s: float | None = None) -> list[dict]:
    if raw is None or raw == "":
        return []
    parsed = raw
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return []
    if not isinstance(parsed, list):
        return []

    temp: list[dict] = []
    max_sec = 0.0
    for item in parsed:
        if not isinstance(item, dict):
            continue
        pct_raw = item.get("pct")
        if pct_raw is None:
            pct_raw = item.get("retention")
        if pct_raw is None:
            pct_raw = item.get("value")
        pct = _to_float(pct_raw, is_pct_viewed=True)
        if pct is None:
            continue
        if pct > 1.5 and pct <= 100.0:
            pct = pct / 100.0
        t_pct = _to_float(item.get("t_pct"), is_unit_rate=True)
        sec_raw = item.get("sec")
        if sec_raw is None:
            sec_raw = item.get("t_s")
        if sec_raw is None:
            sec_raw = item.get("time_s")
        sec = _to_float(sec_raw, is_duration=True)
        if sec is not None and sec > max_sec:
            max_sec = sec
        point: dict = {"pct": round(pct, 6)}
        if t_pct is not None:
            point["t_pct"] = round(t_pct, 6)
        if sec is not None:
            point["sec"] = round(sec, 4)
        temp.append(point)

    ref_dur = duration_s if (duration_s is not None and duration_s > 0) else (max_sec if max_sec > 0 else None)
    normalized: list[dict] = []
    for idx, point in enumerate(temp):
        entry = dict(point)
        if "t_pct" not in entry and "sec" in entry and ref_dur is not None and ref_dur > 0:
            entry["t_pct"] = round(min(1.0, max(0.0, entry["sec"] / ref_dur)), 6)
        elif "t_pct" not in entry and len(temp) > 1:
            entry["t_pct"] = round(idx / (len(temp) - 1), 6)
        normalized.append(entry)

    normalized.sort(key=lambda pt: (pt.get("t_pct", 0.0), pt.get("sec", 0.0)))
    return normalized


def _first_pos(*vals: float | None) -> float | None:
    for val in vals:
        if val is not None and val > 0:
            return val
    return None


def _infer_post_kind(raw_kind: str, record: dict) -> str:
    """Resolve canonical `post_kind` (`video`, `static`, `carousel`, `thread`) from explicit value or KPIs."""
    cleaned = _clean_text(raw_kind).lower()
    if cleaned in _POST_KIND_ALIASES:
        return _POST_KIND_ALIASES[cleaned]
    if cleaned:
        return cleaned
    duration_s = record.get("duration_s")
    has_video_duration = duration_s is not None and duration_s > 0
    has_retention = (
        any(
            record.get(metric) is not None
            for metric in ("hook_3s_rate", "viewed_vs_swiped", "avg_watch_s", "avg_pct_viewed", "completion_rate")
        )
        or bool(record.get("retention_curve"))
    )
    if has_video_duration or has_retention:
        return "video"
    if (
        record.get("carousel_swipes") is not None
        or record.get("carousel_last_slide_views") is not None
        or record.get("swipe_completion_rate") is not None
    ):
        return "carousel"
    return "static"


def _compute_derived(record: dict) -> dict:
    """Fill derived rate and efficiency KPIs when missing from available raw metrics."""
    out = dict(record)
    views = out.get("views")
    reach = out.get("reach")
    impressions = out.get("impressions")
    duration_s = out.get("duration_s")
    avg_watch_s = out.get("avg_watch_s")
    comments = out.get("comments")
    shares = out.get("shares")
    saves = out.get("saves")
    bookmarks = out.get("bookmarks")
    reposts = out.get("reposts")
    follows = out.get("follows")
    profile_visits = out.get("profile_visits")
    clicks = out.get("clicks")
    link_clicks = out.get("link_clicks")
    carousel_swipes = out.get("carousel_swipes")
    carousel_last_slide_views = out.get("carousel_last_slide_views")
    spend = out.get("spend")
    leads = out.get("leads")
    conversions = out.get("conversions")
    revenue = out.get("revenue")

    eng_denom = views if (views is not None and views > 0) else (reach if (views is None and reach is not None and reach > 0) else None)
    static_denom = _first_pos(reach, impressions, views)

    if out.get("avg_pct_viewed") is None:
        out["avg_pct_viewed"] = _safe_div(avg_watch_s, duration_s)
    if out.get("share_rate") is None:
        out["share_rate"] = _safe_div(shares, eng_denom)
    if out.get("save_rate") is None:
        out["save_rate"] = _safe_div(saves, eng_denom)
    if out.get("follow_rate") is None:
        out["follow_rate"] = _safe_div(follows, eng_denom)

    if out.get("swipe_completion_rate") is None:
        if carousel_swipes is not None:
            out["swipe_completion_rate"] = _safe_div(carousel_last_slide_views, carousel_swipes)
        elif reach is not None and reach > 0:
            out["swipe_completion_rate"] = _safe_div(carousel_last_slide_views, reach)
    if out.get("save_per_reach") is None:
        save_num = saves if saves is not None else bookmarks
        out["save_per_reach"] = _safe_div(save_num, reach)
    if out.get("comment_rate") is None:
        out["comment_rate"] = _safe_div(comments, static_denom)
    if out.get("profile_visit_rate") is None:
        out["profile_visit_rate"] = _safe_div(profile_visits, static_denom)
    if out.get("repost_rate") is None:
        out["repost_rate"] = _safe_div(reposts, static_denom)

    ctr_denom = impressions if (impressions is not None and impressions > 0) else None
    if out.get("ctr") is None:
        out["ctr"] = _safe_div(clicks, ctr_denom)
    if out.get("ctr") is None and link_clicks is not None:
        out["ctr"] = _safe_div(link_clicks, _first_pos(impressions, reach))
    if out.get("cvr") is None:
        conv_num = conversions if conversions is not None else leads
        out["cvr"] = _safe_div(conv_num, clicks)
    if out.get("cpc") is None:
        out["cpc"] = _safe_div(spend, clicks)
    if out.get("cpm") is None and spend is not None and impressions is not None and impressions > 0:
        out["cpm"] = (spend * 1000.0) / impressions
    if out.get("cpa") is None:
        out["cpa"] = _safe_div(spend, conversions)
    if out.get("cpl") is None:
        out["cpl"] = _safe_div(spend, leads)
    if out.get("roas") is None:
        out["roas"] = _safe_div(revenue, spend)
    return out


def _effective_hook(post: dict) -> tuple[str | None, float | None]:
    h3 = post.get("hook_3s_rate")
    if h3 is not None:
        return "hook_3s_rate", h3
    vvs = post.get("viewed_vs_swiped")
    if vvs is not None:
        return "viewed_vs_swiped", vvs
    return None, None


# --- Public: Duration Banding --------------------------------------------------------------------

def duration_band(duration_s: float | None, rules: dict | None = None) -> str:
    """Classify a post runtime in seconds into its declarative duration band (`micro`, `short`, `mid`, `long`)."""
    dur = _to_float(duration_s, is_duration=True)
    if dur is None or dur < 0:
        return "unknown"
    cfg = _load_rules(rules)
    bands = cfg["duration_bands"]
    for idx, band in enumerate(bands):
        if not isinstance(band, dict):
            continue
        name = str(band.get("name") or "").strip()
        if not name:
            continue
        min_s = float(band.get("min_s", 0))
        max_s = float(band.get("max_s", 999999))
        is_last = idx == len(bands) - 1
        if is_last:
            if dur >= min_s:
                return name
        elif min_s <= dur < max_s:
            return name
    return "unknown"


# --- SQLite Storage & Run/Board Auto-Enrichment --------------------------------------------------

def _migrate_db(conn: sqlite3.Connection) -> None:
    """Idempotently add newer static/carousel/thread columns to an existing `perf.sqlite` database."""
    existing_cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(perf_posts)").fetchall()
    }
    added_post_kind = False
    for col_name, col_ddl in _PERF_POST_MIGRATIONS:
        if col_name not in existing_cols:
            conn.execute(f"ALTER TABLE perf_posts ADD COLUMN {col_name} {col_ddl}")
            if col_name == "post_kind":
                added_post_kind = True
    if added_post_kind:
        conn.execute(
            """
            UPDATE perf_posts
            SET post_kind = CASE
                WHEN (duration_s IS NOT NULL AND duration_s > 0)
                    OR hook_3s_rate IS NOT NULL
                    OR viewed_vs_swiped IS NOT NULL
                    OR avg_watch_s IS NOT NULL
                    OR avg_pct_viewed IS NOT NULL
                    OR completion_rate IS NOT NULL
                    OR (retention_curve_json IS NOT NULL AND retention_curve_json NOT IN ('', '[]'))
                THEN 'video'
                WHEN carousel_swipes IS NOT NULL
                    OR carousel_last_slide_views IS NOT NULL
                    OR swipe_completion_rate IS NOT NULL
                THEN 'carousel'
                ELSE 'static'
            END
            WHERE post_kind = ''
            """
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_perf_posts_static_dims ON perf_posts (post_kind, preset_id, layout_id)"
    )
    conn.commit()


def _open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(_PERF_SCHEMA)
    _migrate_db(conn)
    return conn


def _first_non_empty(*candidates) -> str:
    for item in candidates:
        cleaned = _clean_text(item)
        if cleaned:
            return cleaned
    return ""


def _read_json_if_exists(acc_ws: Workspace, *parts: str) -> dict | None:
    try:
        path = acc_ws.path(*parts)
    except ValueError:
        return None
    if not path.is_file():
        return None
    try:
        loaded = acc_ws.read_json(path)
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _enrich_from_account(acc_ws: Workspace, record: dict) -> tuple[dict, bool]:
    """Enrich missing attribution metadata from `runs/<run_id>/plan.json` and board lineage/style."""
    out = dict(record)
    enriched = False

    run_id = out.get("run_id") or ""
    if run_id and _safe_segment(run_id):
        plan_doc = _read_json_if_exists(acc_ws, "runs", run_id, "plan.json")
        if plan_doc is not None:
            meta = plan_doc.get("meta") if isinstance(plan_doc.get("meta"), dict) else {}
            brief = plan_doc.get("brief") if isinstance(plan_doc.get("brief"), dict) else {}
            script = plan_doc.get("script") if isinstance(plan_doc.get("script"), dict) else {}
            hook_obj = plan_doc.get("hook") if isinstance(plan_doc.get("hook"), dict) else {}
            edit_obj = plan_doc.get("edit") if isinstance(plan_doc.get("edit"), dict) else {}
            items = plan_doc.get("items") if isinstance(plan_doc.get("items"), list) else []
            item_preset = _first_non_empty(
                *(
                    _first_non_empty(it.get("preset_id"), it.get("preset"))
                    for it in items
                    if isinstance(it, dict)
                )
            )
            item_layout = _first_non_empty(
                *(
                    _first_non_empty(it.get("layout_id"), it.get("layout"))
                    for it in items
                    if isinstance(it, dict)
                )
            )
            item_archetype = _first_non_empty(
                *(it.get("archetype") for it in items if isinstance(it, dict))
            )

            enrichments = {
                "board_id": _first_non_empty(plan_doc.get("board"), plan_doc.get("board_id"), meta.get("board_id")),
                "output_format": _first_non_empty(plan_doc.get("format"), plan_doc.get("output_format"), meta.get("output_format")),
                "hook_mechanism": _first_non_empty(
                    plan_doc.get("hook_mechanism"),
                    hook_obj.get("mechanism"),
                    meta.get("hook_mechanism"),
                    brief.get("hook_mechanism"),
                    script.get("hook_mechanism"),
                    edit_obj.get("hook_mechanism"),
                ),
                "goal": _first_non_empty(
                    plan_doc.get("goal"),
                    meta.get("goal"),
                    brief.get("goal"),
                    script.get("goal"),
                ),
                "topic": _first_non_empty(
                    plan_doc.get("topic"),
                    plan_doc.get("title"),
                    meta.get("topic"),
                    brief.get("topic"),
                    script.get("topic"),
                ),
                "style_pack": _first_non_empty(
                    plan_doc.get("style_pack"),
                    meta.get("style_pack"),
                    brief.get("style_pack"),
                ),
                "preset_id": _first_non_empty(
                    plan_doc.get("preset_id"),
                    plan_doc.get("preset"),
                    meta.get("preset_id"),
                    brief.get("preset_id"),
                    item_preset,
                ),
                "layout_id": _first_non_empty(
                    plan_doc.get("layout_id"),
                    plan_doc.get("layout"),
                    meta.get("layout_id"),
                    brief.get("layout_id"),
                    item_layout,
                ),
                "archetype": _first_non_empty(
                    plan_doc.get("archetype"),
                    meta.get("archetype"),
                    brief.get("archetype"),
                    item_archetype,
                ),
            }
            for field, val in enrichments.items():
                if not out.get(field) and val:
                    out[field] = val
                    enriched = True

    board_id = out.get("board_id") or ""
    if not out.get("style_pack") and board_id and _safe_segment(board_id):
        lineage_doc = _read_json_if_exists(acc_ws, "boards", board_id, "lineage.json")
        derived = lineage_doc.get("derived_from") if isinstance(lineage_doc, dict) and isinstance(lineage_doc.get("derived_from"), dict) else {}
        pack_slug = _first_non_empty(
            derived.get("pack"),
            lineage_doc.get("pack") if isinstance(lineage_doc, dict) else "",
            lineage_doc.get("style_pack") if isinstance(lineage_doc, dict) else "",
        )
        if not pack_slug:
            board_doc = _read_json_if_exists(acc_ws, "boards", board_id, "board.json")
            if isinstance(board_doc, dict):
                pack_slug = _clean_text(board_doc.get("style"))
        if pack_slug:
            out["style_pack"] = pack_slug
            enriched = True

    return out, enriched


def _synthesize_post_id(raw: dict) -> str:
    basis = "|".join(
        _clean_text(raw.get(k))
        for k in ("channel", "run_id", "published_at", "topic", "hook_mechanism")
    )
    if not basis.strip("|"):
        basis = json.dumps(raw, sort_keys=True, ensure_ascii=False, default=str)
    return "p_" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:12]


def _normalize_row(raw: dict, rules: dict, *, default_snapshot_at: str) -> dict:
    rec: dict = {}
    for field in _TEXT_POST_FIELDS:
        rec[field] = _clean_text(raw.get(field))
    if not rec["post_id"]:
        rec["post_id"] = _synthesize_post_id(raw)

    for field in _NUMERIC_POST_FIELDS:
        rec[field] = _to_float(
            raw.get(field),
            is_duration=(field in ("duration_s", "avg_watch_s")),
            is_unit_rate=(field in _UNIT_RATE_FIELDS),
            is_pct_viewed=(field == "avg_pct_viewed"),
        )

    rec = _compute_derived(rec)
    rec["retention_curve"] = _normalize_retention_curve(raw.get("retention_curve"), rec.get("duration_s"))
    rec["post_kind"] = _infer_post_kind(rec.get("post_kind", ""), rec)

    explicit_band = _clean_text(raw.get("duration_band"))
    computed_band = duration_band(rec.get("duration_s"), rules)
    rec["duration_band"] = computed_band if computed_band != "unknown" else (explicit_band or "unknown")

    rec["snapshot_at"] = _clean_text(raw.get("snapshot_at")) or default_snapshot_at
    extra = {k: v for k, v in raw.items() if k not in _KNOWN_INPUT_FIELDS}
    rec["extra"] = extra
    return rec


def _row_to_post(row: sqlite3.Row) -> dict:
    try:
        curve = json.loads(row["retention_curve_json"] or "[]")
    except ValueError:
        curve = []
    try:
        extra = json.loads(row["extra_json"] or "{}")
    except ValueError:
        extra = {}
    out: dict = {
        "post_id": row["post_id"],
        "channel": row["channel"],
        "run_id": row["run_id"],
        "board_id": row["board_id"],
        "style_pack": row["style_pack"],
        "output_format": row["output_format"],
        "hook_mechanism": row["hook_mechanism"],
        "goal": row["goal"],
        "topic": row["topic"],
        "published_at": row["published_at"],
        "post_kind": row["post_kind"],
        "preset_id": row["preset_id"],
        "layout_id": row["layout_id"],
        "archetype": row["archetype"],
        "duration_s": row["duration_s"],
        "duration_band": row["duration_band"],
        "retention_curve": curve if isinstance(curve, list) else [],
        "snapshot_at": row["snapshot_at"],
        "updated_at": row["updated_at"],
    }
    for field in _NUMERIC_POST_FIELDS:
        if field != "duration_s":
            out[field] = row[field]
    if not out["post_kind"]:
        out["post_kind"] = _infer_post_kind("", out)
    if extra:
        out["extra"] = extra
    return out


def _row_to_snapshot(row: sqlite3.Row) -> dict:
    try:
        curve = json.loads(row["retention_curve_json"] or "[]")
    except ValueError:
        curve = []
    return {
        "id": row["id"],
        "post_id": row["post_id"],
        "snapshot_at": row["snapshot_at"],
        "duration_band": row["duration_band"],
        "views": row["views"],
        "impressions": row["impressions"],
        "hook_3s_rate": row["hook_3s_rate"],
        "viewed_vs_swiped": row["viewed_vs_swiped"],
        "avg_pct_viewed": row["avg_pct_viewed"],
        "completion_rate": row["completion_rate"],
        "share_rate": row["share_rate"],
        "save_rate": row["save_rate"],
        "follow_rate": row["follow_rate"],
        "clicks": row["clicks"],
        "ctr": row["ctr"],
        "spend": row["spend"],
        "leads": row["leads"],
        "conversions": row["conversions"],
        "cpa": row["cpa"],
        "cpl": row["cpl"],
        "revenue": row["revenue"],
        "roas": row["roas"],
        "frequency": row["frequency"],
        "retention_curve": curve if isinstance(curve, list) else [],
    }


_BASE_MERGE_KPI_FIELDS: tuple[str, ...] = (
    "views",
    "reach",
    "impressions",
    "hook_3s_rate",
    "viewed_vs_swiped",
    "avg_watch_s",
    "completion_rate",
    "likes",
    "comments",
    "shares",
    "saves",
    "follows",
    "profile_visits",
    "clicks",
    "spend",
    "leads",
    "conversions",
    "revenue",
    "frequency",
    "carousel_swipes",
    "carousel_last_slide_views",
    "link_clicks",
    "bookmarks",
    "reposts",
)

_DERIVED_MERGE_DEPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("avg_pct_viewed", ("avg_watch_s", "duration_s")),
    ("share_rate", ("shares", "views", "reach")),
    ("save_rate", ("saves", "views", "reach")),
    ("follow_rate", ("follows", "views", "reach")),
    ("swipe_completion_rate", ("carousel_last_slide_views", "carousel_swipes", "reach")),
    ("save_per_reach", ("saves", "bookmarks", "reach")),
    ("comment_rate", ("comments", "reach", "impressions", "views")),
    ("profile_visit_rate", ("profile_visits", "reach", "impressions", "views")),
    ("repost_rate", ("reposts", "reach", "impressions", "views")),
    ("ctr", ("clicks", "link_clicks", "impressions", "reach")),
    ("cvr", ("conversions", "leads", "clicks")),
    ("cpc", ("spend", "clicks")),
    ("cpm", ("spend", "impressions")),
    ("cpa", ("spend", "conversions")),
    ("cpl", ("spend", "leads")),
    ("roas", ("revenue", "spend")),
)


def _incoming_numeric_fields(raw: dict) -> set[str]:
    present: set[str] = set()
    for field in _NUMERIC_POST_FIELDS:
        if field not in raw:
            continue
        val = _to_float(
            raw.get(field),
            is_duration=(field in ("duration_s", "avg_watch_s")),
            is_unit_rate=(field in _UNIT_RATE_FIELDS),
            is_pct_viewed=(field == "avg_pct_viewed"),
        )
        if val is not None:
            present.add(field)
    return present


def _merge_existing_metadata(
    existing: sqlite3.Row | None,
    incoming: dict,
    rules: dict,
    *,
    incoming_present: set[str] | None = None,
    explicit_post_kind: bool = False,
) -> dict:
    """Preserve previously stored attribution metadata, omitted numeric KPIs, and retention curve
    when a later partial snapshot only carries a subset of KPI updates."""
    if existing is None:
        return incoming
    present = incoming_present if incoming_present is not None else set()
    merged = dict(incoming)
    for field in (
        "channel", "run_id", "board_id", "style_pack", "output_format",
        "hook_mechanism", "goal", "topic", "published_at",
        "preset_id", "layout_id", "archetype",
    ):
        if not merged.get(field) and existing[field]:
            merged[field] = existing[field]
    if merged.get("duration_s") is None and existing["duration_s"] is not None:
        merged["duration_s"] = existing["duration_s"]

    for field in _BASE_MERGE_KPI_FIELDS:
        if merged.get(field) is None and existing[field] is not None:
            merged[field] = existing[field]

    for derived_field, deps in _DERIVED_MERGE_DEPS:
        if merged.get(derived_field) is None and not (present & set(deps)) and existing[derived_field] is not None:
            merged[derived_field] = existing[derived_field]

    merged = _compute_derived(merged)

    for derived_field, _ in _DERIVED_MERGE_DEPS:
        if merged.get(derived_field) is None and existing[derived_field] is not None:
            merged[derived_field] = existing[derived_field]

    if not merged.get("retention_curve"):
        try:
            prev_curve = json.loads(existing["retention_curve_json"] or "[]")
        except ValueError:
            prev_curve = []
        if isinstance(prev_curve, list) and prev_curve:
            merged["retention_curve"] = prev_curve

    if not explicit_post_kind:
        prev_kind = _clean_text(existing["post_kind"])
        merged["post_kind"] = _infer_post_kind(prev_kind, merged)

    if merged.get("duration_s") is not None:
        merged["duration_band"] = duration_band(merged.get("duration_s"), rules)
    elif (not merged.get("duration_band") or merged["duration_band"] == "unknown") and existing["duration_band"]:
        merged["duration_band"] = existing["duration_band"]
    return merged


# --- Public: Record Posts & Snapshots ------------------------------------------------------------

def record_posts(ws: Workspace, account_id: str, rows: list[dict]) -> dict:
    """Normalize KPI rows, auto-enrich from Run plans/board lineage, upsert `perf_posts`,
    and append timestamped rows to `perf_snapshots` for fatigue tracking."""
    top = ws.top
    accounts.get(top, account_id)
    if not isinstance(rows, (list, tuple)):
        raise Refused(fault("shape", "rows", "`rows` must be a list of post KPI objects", type(rows).__name__,
                            "Pass `rows` as a list of dictionaries."))

    cfg = _load_rules()
    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(PERF_DB_FILE)
    now_stamp = workspace.now()

    recorded: list[dict] = []
    enriched_count = 0

    with acc_ws.lease(PERF_LEASE_NAME):
        with closing(_open_db(db_path)) as conn:
            with conn:
                for idx, raw in enumerate(rows):
                    if not isinstance(raw, dict):
                        raise Refused(fault(
                            "shape",
                            f"rows[{idx}]",
                            "each item in `rows` must be an object",
                            type(raw).__name__,
                            "Provide each performance row as a JSON object / dict.",
                        ))
                    incoming_present = _incoming_numeric_fields(raw)
                    explicit_post_kind = bool(_clean_text(raw.get("post_kind")))
                    norm = _normalize_row(raw, cfg, default_snapshot_at=now_stamp)
                    existing = conn.execute(
                        "SELECT * FROM perf_posts WHERE post_id = ?",
                        (norm["post_id"],),
                    ).fetchone()
                    norm = _merge_existing_metadata(
                        existing,
                        norm,
                        cfg,
                        incoming_present=incoming_present,
                        explicit_post_kind=explicit_post_kind,
                    )
                    norm, was_enriched = _enrich_from_account(acc_ws, norm)
                    if was_enriched:
                        enriched_count += 1
                    norm = _compute_derived(norm)
                    if not norm.get("post_kind"):
                        norm["post_kind"] = _infer_post_kind("", norm)
                    if norm.get("duration_s") is not None:
                        norm["duration_band"] = duration_band(norm.get("duration_s"), cfg)

                    curve_json = json.dumps(norm.get("retention_curve") or [], ensure_ascii=False)
                    extra_json = json.dumps(norm.get("extra") or {}, ensure_ascii=False, default=str)

                    conn.execute(
                        """
                        INSERT INTO perf_posts (
                            post_id, channel, run_id, board_id, style_pack, output_format,
                            hook_mechanism, goal, topic, published_at,
                            post_kind, preset_id, layout_id, archetype,
                            duration_s, duration_band,
                            views, reach, impressions, hook_3s_rate, viewed_vs_swiped,
                            avg_watch_s, avg_pct_viewed, completion_rate,
                            likes, comments, shares, saves, follows, profile_visits,
                            clicks, ctr, cpc, cpm, spend, leads, conversions, cvr,
                            cpa, cpl, revenue, roas, frequency,
                            share_rate, save_rate, follow_rate,
                            carousel_swipes, carousel_last_slide_views, link_clicks, bookmarks, reposts,
                            swipe_completion_rate, save_per_reach, comment_rate, profile_visit_rate, repost_rate,
                            retention_curve_json, extra_json, snapshot_at, updated_at
                        ) VALUES (
                            ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?,
                            ?, ?, ?, ?,
                            ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?,
                            ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?
                        )
                        ON CONFLICT(post_id) DO UPDATE SET
                            channel = excluded.channel,
                            run_id = excluded.run_id,
                            board_id = excluded.board_id,
                            style_pack = excluded.style_pack,
                            output_format = excluded.output_format,
                            hook_mechanism = excluded.hook_mechanism,
                            goal = excluded.goal,
                            topic = excluded.topic,
                            published_at = excluded.published_at,
                            post_kind = excluded.post_kind,
                            preset_id = excluded.preset_id,
                            layout_id = excluded.layout_id,
                            archetype = excluded.archetype,
                            duration_s = excluded.duration_s,
                            duration_band = excluded.duration_band,
                            views = excluded.views,
                            reach = excluded.reach,
                            impressions = excluded.impressions,
                            hook_3s_rate = excluded.hook_3s_rate,
                            viewed_vs_swiped = excluded.viewed_vs_swiped,
                            avg_watch_s = excluded.avg_watch_s,
                            avg_pct_viewed = excluded.avg_pct_viewed,
                            completion_rate = excluded.completion_rate,
                            likes = excluded.likes,
                            comments = excluded.comments,
                            shares = excluded.shares,
                            saves = excluded.saves,
                            follows = excluded.follows,
                            profile_visits = excluded.profile_visits,
                            clicks = excluded.clicks,
                            ctr = excluded.ctr,
                            cpc = excluded.cpc,
                            cpm = excluded.cpm,
                            spend = excluded.spend,
                            leads = excluded.leads,
                            conversions = excluded.conversions,
                            cvr = excluded.cvr,
                            cpa = excluded.cpa,
                            cpl = excluded.cpl,
                            revenue = excluded.revenue,
                            roas = excluded.roas,
                            frequency = excluded.frequency,
                            share_rate = excluded.share_rate,
                            save_rate = excluded.save_rate,
                            follow_rate = excluded.follow_rate,
                            carousel_swipes = excluded.carousel_swipes,
                            carousel_last_slide_views = excluded.carousel_last_slide_views,
                            link_clicks = excluded.link_clicks,
                            bookmarks = excluded.bookmarks,
                            reposts = excluded.reposts,
                            swipe_completion_rate = excluded.swipe_completion_rate,
                            save_per_reach = excluded.save_per_reach,
                            comment_rate = excluded.comment_rate,
                            profile_visit_rate = excluded.profile_visit_rate,
                            repost_rate = excluded.repost_rate,
                            retention_curve_json = excluded.retention_curve_json,
                            extra_json = excluded.extra_json,
                            snapshot_at = excluded.snapshot_at,
                            updated_at = excluded.updated_at
                        """,
                        (
                            norm["post_id"], norm["channel"], norm["run_id"], norm["board_id"],
                            norm["style_pack"], norm["output_format"], norm["hook_mechanism"],
                            norm["goal"], norm["topic"], norm["published_at"],
                            norm["post_kind"], norm["preset_id"], norm["layout_id"], norm["archetype"],
                            norm["duration_s"], norm["duration_band"],
                            norm["views"], norm["reach"], norm["impressions"],
                            norm["hook_3s_rate"], norm["viewed_vs_swiped"],
                            norm["avg_watch_s"], norm["avg_pct_viewed"], norm["completion_rate"],
                            norm["likes"], norm["comments"], norm["shares"], norm["saves"],
                            norm["follows"], norm["profile_visits"],
                            norm["clicks"], norm["ctr"], norm["cpc"], norm["cpm"],
                            norm["spend"], norm["leads"], norm["conversions"], norm["cvr"],
                            norm["cpa"], norm["cpl"], norm["revenue"], norm["roas"], norm["frequency"],
                            norm["share_rate"], norm["save_rate"], norm["follow_rate"],
                            norm["carousel_swipes"], norm["carousel_last_slide_views"],
                            norm["link_clicks"], norm["bookmarks"], norm["reposts"],
                            norm["swipe_completion_rate"], norm["save_per_reach"],
                            norm["comment_rate"], norm["profile_visit_rate"], norm["repost_rate"],
                            curve_json, extra_json, norm["snapshot_at"], now_stamp,
                        ),
                    )

                    snapshot_payload = {
                        k: norm.get(k) for k in (
                            "views", "reach", "impressions", "hook_3s_rate", "viewed_vs_swiped",
                            "avg_watch_s", "avg_pct_viewed", "completion_rate",
                            "comments", "shares", "saves", "follows", "profile_visits",
                            "share_rate", "save_rate", "follow_rate",
                            "carousel_swipes", "carousel_last_slide_views", "link_clicks",
                            "bookmarks", "reposts", "swipe_completion_rate", "save_per_reach",
                            "comment_rate", "profile_visit_rate", "repost_rate",
                            "clicks", "ctr", "cpc", "cpm", "spend", "leads", "conversions",
                            "cvr", "cpa", "cpl", "revenue", "roas", "frequency",
                        )
                        if norm.get(k) is not None
                    }
                    conn.execute(
                        """
                        INSERT INTO perf_snapshots (
                            post_id, snapshot_at, duration_band,
                            views, impressions, hook_3s_rate, viewed_vs_swiped,
                            avg_pct_viewed, completion_rate,
                            share_rate, save_rate, follow_rate,
                            clicks, ctr, spend, leads, conversions,
                            cpa, cpl, revenue, roas, frequency,
                            retention_curve_json, payload_json
                        ) VALUES (
                            ?, ?, ?,
                            ?, ?, ?, ?,
                            ?, ?,
                            ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?
                        )
                        """,
                        (
                            norm["post_id"], norm["snapshot_at"], norm["duration_band"],
                            norm["views"], norm["impressions"],
                            norm["hook_3s_rate"], norm["viewed_vs_swiped"],
                            norm["avg_pct_viewed"], norm["completion_rate"],
                            norm["share_rate"], norm["save_rate"], norm["follow_rate"],
                            norm["clicks"], norm["ctr"], norm["spend"],
                            norm["leads"], norm["conversions"],
                            norm["cpa"], norm["cpl"], norm["revenue"], norm["roas"],
                            norm["frequency"], curve_json,
                            json.dumps(snapshot_payload, ensure_ascii=False),
                        ),
                    )
                    stored_row = conn.execute(
                        "SELECT * FROM perf_posts WHERE post_id = ?",
                        (norm["post_id"],),
                    ).fetchone()
                    recorded.append(_row_to_post(stored_row))

    return {
        "account_id": account_id,
        "recorded": len(recorded),
        "snapshots_added": len(recorded),
        "enriched_from_runs": enriched_count,
        "post_ids": [p["post_id"] for p in recorded],
        "posts": recorded,
        "db_path": top.rel(db_path),
    }


def list_posts(ws: Workspace, account_id: str, *, limit: int = 100) -> list[dict]:
    """Read stored performance posts for an Account ordered by recency."""
    top = ws.top
    accounts.get(top, account_id)
    db_path = top.for_account(account_id).path(PERF_DB_FILE)
    if not db_path.is_file():
        return []
    with closing(_open_db(db_path)) as conn:
        rows = conn.execute(
            "SELECT * FROM perf_posts ORDER BY published_at DESC, snapshot_at DESC, post_id ASC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [_row_to_post(r) for r in rows]


def post_snapshots(ws: Workspace, account_id: str, post_id: str) -> list[dict]:
    """Read timestamped KPI snapshots for one post, newest first."""
    top = ws.top
    accounts.get(top, account_id)
    db_path = top.for_account(account_id).path(PERF_DB_FILE)
    if not db_path.is_file():
        return []
    with closing(_open_db(db_path)) as conn:
        rows = conn.execute(
            "SELECT * FROM perf_snapshots WHERE post_id = ? ORDER BY snapshot_at DESC, id DESC",
            (str(post_id),),
        ).fetchall()
    return [_row_to_snapshot(r) for r in rows]


# --- Public: Duration-Banded Medians -------------------------------------------------------------

def _median_map(items: list[dict]) -> tuple[dict[str, float], dict[str, int]]:
    medians: dict[str, float] = {}
    counts: dict[str, int] = {}
    for metric in _MEDIAN_METRICS:
        vals = [
            v for item in items
            if (v := _to_float(
                item.get(metric),
                is_duration=(metric == "avg_watch_s"),
                is_unit_rate=(metric in _UNIT_RATE_FIELDS),
                is_pct_viewed=(metric == "avg_pct_viewed"),
            )) is not None
        ]
        if vals:
            medians[metric] = float(statistics.median(vals))
            counts[metric] = len(vals)
    return medians, counts


def compute_band_medians(posts: list[dict], rules: dict | None = None) -> dict:
    """Compute duration-banded median KPIs, falling back to overall Account medians when a band
    has fewer than `min_band_sample` posts (default 3)."""
    cfg = _load_rules(rules)
    min_sample = int(cfg["thresholds"].get("min_band_sample", 3))

    prepared: list[dict] = []
    grouped: dict[str, list[dict]] = defaultdict(list)
    for raw in posts or ():
        if not isinstance(raw, dict):
            continue
        item = _compute_derived({
            **raw,
            **{
                f: _to_float(
                    raw.get(f),
                    is_duration=(f in ("duration_s", "avg_watch_s")),
                    is_unit_rate=(f in _UNIT_RATE_FIELDS),
                    is_pct_viewed=(f == "avg_pct_viewed"),
                )
                for f in _NUMERIC_POST_FIELDS
                if f in raw
            },
        })
        band = duration_band(item.get("duration_s"), cfg)
        if band == "unknown" and _clean_text(item.get("duration_band")):
            band = _clean_text(item.get("duration_band"))
        item["duration_band"] = band
        prepared.append(item)
        grouped[band].append(item)

    overall_metrics, overall_counts = _median_map(prepared)

    bands_out: dict[str, dict] = {}
    band_names = list(dict.fromkeys([
        *(str(b["name"]) for b in cfg["duration_bands"] if isinstance(b, dict) and b.get("name")),
        *sorted(grouped.keys()),
    ]))

    for band in band_names:
        band_posts = grouped.get(band, [])
        sample_size = len(band_posts)
        raw_band_metrics, band_counts = _median_map(band_posts)
        if sample_size >= min_sample:
            source = "band"
            effective: dict[str, float] = {}
            metric_sources: dict[str, str] = {}
            for metric in _MEDIAN_METRICS:
                if band_counts.get(metric, 0) >= min_sample:
                    effective[metric] = raw_band_metrics[metric]
                    metric_sources[metric] = "band"
                elif overall_counts.get(metric, 0) >= min_sample:
                    effective[metric] = overall_metrics[metric]
                    metric_sources[metric] = "overall_fallback"
                elif metric in raw_band_metrics:
                    effective[metric] = raw_band_metrics[metric]
                    metric_sources[metric] = "band"
                elif metric in overall_metrics:
                    effective[metric] = overall_metrics[metric]
                    metric_sources[metric] = "overall_fallback"
        else:
            source = "overall_fallback"
            effective = dict(overall_metrics)
            metric_sources = {m: "overall_fallback" for m in overall_metrics}

        bands_out[band] = {
            "sample_size": sample_size,
            "source": source,
            "metrics": effective,
            "band_metrics": raw_band_metrics,
            "metric_counts": band_counts,
            "metric_sources": metric_sources,
        }

    return {
        "min_band_sample": min_sample,
        "total_posts": len(prepared),
        "overall": {
            "sample_size": len(prepared),
            "metrics": overall_metrics,
            "metric_counts": overall_counts,
        },
        "bands": bands_out,
    }


# --- Public: 10-Rule Funnel Diagnostics + Re-Cut Trigger -----------------------------------------

def _resolve_medians_for_band(medians: dict | None, band: str) -> tuple[dict[str, float], str]:
    if not isinstance(medians, dict):
        return {}, "none"
    if "bands" in medians and isinstance(medians["bands"], dict):
        band_entry = medians["bands"].get(band)
        if isinstance(band_entry, dict) and isinstance(band_entry.get("metrics"), dict):
            return dict(band_entry["metrics"]), str(band_entry.get("source") or "overall_fallback")
        overall = medians.get("overall")
        if isinstance(overall, dict) and isinstance(overall.get("metrics"), dict):
            return dict(overall["metrics"]), "overall_fallback"
        return {}, "overall_fallback"
    flat = {k: float(v) for k, v in medians.items() if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}
    return flat, "flat"


def _detect_retention_cliffs(
    curve: list[dict],
    *,
    cliff_drop_pct: float,
    mid_max_t_pct: float,
) -> tuple[list[dict], list[dict]]:
    all_cliffs: list[dict] = []
    mid_cliffs: list[dict] = []
    if len(curve) < 2:
        return all_cliffs, mid_cliffs
    for idx in range(1, len(curve)):
        prev_pt = curve[idx - 1]
        curr_pt = curve[idx]
        prev_pct = prev_pt.get("pct")
        curr_pct = curr_pt.get("pct")
        if prev_pct is None or curr_pct is None:
            continue
        drop = prev_pct - curr_pct
        if drop >= cliff_drop_pct - _EPS:
            curr_t = curr_pt.get("t_pct")
            prev_t = prev_pt.get("t_pct")
            cliff = {
                "from_t_pct": prev_t,
                "to_t_pct": curr_t,
                "from_sec": prev_pt.get("sec"),
                "to_sec": curr_pt.get("sec"),
                "from_pct": round(prev_pct, 4),
                "to_pct": round(curr_pct, 4),
                "drop_pct": round(drop, 4),
            }
            all_cliffs.append(cliff)
            in_first_half = (
                (curr_t is not None and curr_t <= mid_max_t_pct + _EPS)
                or (curr_t is None and idx <= max(1, len(curve) // 2))
            )
            if in_first_half:
                mid_cliffs.append(cliff)
    return all_cliffs, mid_cliffs


def _rule_applies(rule_id: str, norm_post: dict, rule_meta: dict[str, dict]) -> bool:
    """Return True when `rule_id` should be evaluated for `norm_post` based on declarative
    `applies_to` and post-kind retention-metric guards."""
    meta = rule_meta.get(rule_id) or {}
    post_kind = _clean_text(norm_post.get("post_kind")).lower()
    applies_to = meta.get("applies_to")
    if isinstance(applies_to, (list, tuple, set, frozenset)) and applies_to:
        allowed = {_clean_text(k).lower() for k in applies_to if _clean_text(k)}
        return bool(post_kind) and post_kind in allowed
    primary_metric = _clean_text(meta.get("metric")).lower()
    if (
        primary_metric in _VIDEO_RETENTION_METRICS
        and post_kind in _NON_VIDEO_POST_KINDS
        and norm_post.get("duration_s") is None
    ):
        return False
    return True


def diagnose_post(
    post: dict,
    medians: dict,
    *,
    prior_snapshot: dict | None = None,
    unit_econ: dict | None = None,
    rules: dict | None = None,
) -> dict:
    """Run all funnel-ordered diagnostic rules (video + `applies_to`-scoped static/carousel/thread
    rules), retention cliff detection, and the 1-variable 0-3s hook re-cut trigger for one post."""
    cfg = _load_rules(rules)
    thresholds = cfg["thresholds"]
    rule_meta = _rule_meta_map(cfg)
    recut_cfg = cfg.get("recut_policy") or {}

    low_ratio = float(thresholds.get("low_ratio", 0.75))
    high_cost_ratio = float(thresholds.get("high_cost_ratio", 1.33))
    strong_body_ratio = float(thresholds.get("strong_body_retention_ratio", 1.0))
    strong_body_floor = float(thresholds.get("strong_body_retention_floor", 0.55))
    cliff_drop_pct = float(thresholds.get("retention_cliff_drop_pct", 0.20))
    mid_max_t_pct = float(thresholds.get("mid_drop_max_t_pct", 0.50))
    fatigue_freq_delta = float(thresholds.get("fatigue_freq_delta_pct", 0.15))
    fatigue_ctr_delta = float(thresholds.get("fatigue_ctr_delta_pct", -0.20))

    norm_post = _normalize_row(post, cfg, default_snapshot_at=_clean_text(post.get("snapshot_at")) or workspace.now())
    band = norm_post["duration_band"]
    med_map, median_source = _resolve_medians_for_band(medians, band)

    econ = unit_econ if isinstance(unit_econ, dict) else {}
    break_even_roas = _to_float(econ.get("break_even_roas"))
    max_cpa = _to_float(econ.get("max_cpa"))
    max_cpl = _to_float(econ.get("max_cpl"))

    findings: list[dict] = []

    def _add_finding(
        rule_id: str,
        *,
        metric: str,
        value: float | None,
        benchmark: float | None,
        ratio: float | None,
        message: str,
        severity_override: str | None = None,
        details: dict | None = None,
    ) -> None:
        meta = rule_meta[rule_id]
        findings.append({
            "rule": rule_id,
            "order": meta["order"],
            "stage": meta["stage"],
            "label": meta["label"],
            "severity": severity_override or meta["severity"],
            "metric": metric,
            "value": round(value, 6) if value is not None else None,
            "benchmark": round(benchmark, 6) if benchmark is not None else None,
            "ratio": round(ratio, 4) if ratio is not None else None,
            "message": message,
            "action": meta["action"],
            "details": details or {},
        })

    # Rule 1: low_hook (hook_3s_rate / viewed_vs_swiped < 0.75x band median)
    hook_metric, hook_val = _effective_hook(norm_post)
    hook_med = med_map.get(hook_metric) if hook_metric else None
    if hook_metric == "hook_3s_rate" and hook_med is None and norm_post.get("viewed_vs_swiped") is not None:
        hook_metric = "viewed_vs_swiped"
        hook_val = norm_post["viewed_vs_swiped"]
        hook_med = med_map.get("viewed_vs_swiped")
    low_hook_fired = False
    if (
        _rule_applies("low_hook", norm_post, rule_meta)
        and hook_metric
        and hook_val is not None
        and hook_med is not None
        and hook_med > 0
    ):
        hook_ratio = hook_val / hook_med
        if hook_val < low_ratio * hook_med - _EPS:
            low_hook_fired = True
            _add_finding(
                "low_hook",
                metric=hook_metric,
                value=hook_val,
                benchmark=hook_med,
                ratio=hook_ratio,
                message=(
                    f"{hook_metric} ({hook_val:.3f}) is below {low_ratio:.2f}x {band} median "
                    f"({hook_med:.3f}, ratio={hook_ratio:.2f}x)."
                ),
            )

    # Rule 2: mid_drop (retention curve cliff in first 50% or avg_pct_viewed < 0.75x band median)
    apv = norm_post.get("avg_pct_viewed")
    med_apv = med_map.get("avg_pct_viewed")
    all_cliffs: list[dict] = []
    mid_cliffs: list[dict] = []
    mid_drop_fired = False
    if _rule_applies("mid_drop", norm_post, rule_meta):
        all_cliffs, mid_cliffs = _detect_retention_cliffs(
            norm_post.get("retention_curve") or [],
            cliff_drop_pct=cliff_drop_pct,
            mid_max_t_pct=mid_max_t_pct,
        )
        apv_low = apv is not None and med_apv is not None and med_apv > 0 and apv < low_ratio * med_apv - _EPS
        mid_drop_fired = bool(mid_cliffs) or apv_low
        if mid_drop_fired:
            reasons: list[str] = []
            if mid_cliffs:
                first_cliff = mid_cliffs[0]
                reasons.append(
                    f"retention cliff of {first_cliff['drop_pct']:.0%} in first 50% "
                    f"(at t_pct={first_cliff['to_t_pct']})"
                )
            if apv_low and apv is not None and med_apv is not None:
                reasons.append(f"avg_pct_viewed ({apv:.3f}) < {low_ratio:.2f}x median ({med_apv:.3f})")
            _add_finding(
                "mid_drop",
                metric="avg_pct_viewed" if apv_low else "retention_curve",
                value=apv if apv_low else (mid_cliffs[0]["drop_pct"] if mid_cliffs else None),
                benchmark=med_apv if apv_low else cliff_drop_pct,
                ratio=(apv / med_apv) if (apv_low and apv is not None and med_apv) else None,
                message="Mid-video retention dropped: " + "; ".join(reasons) + ".",
                details={"cliffs": mid_cliffs},
            )

    # Rule 3: end_drop (completion_rate < 0.75x band median when mid retention holds)
    comp = norm_post.get("completion_rate")
    med_comp = med_map.get("completion_rate")
    if (
        _rule_applies("end_drop", norm_post, rule_meta)
        and not mid_drop_fired
        and comp is not None
        and med_comp is not None
        and med_comp > 0
    ):
        comp_ratio = comp / med_comp
        if comp < low_ratio * med_comp - _EPS:
            _add_finding(
                "end_drop",
                metric="completion_rate",
                value=comp,
                benchmark=med_comp,
                ratio=comp_ratio,
                message=(
                    f"completion_rate ({comp:.3f}) fell below {low_ratio:.2f}x {band} median "
                    f"({med_comp:.3f}) while mid retention held."
                ),
            )

    # Rule 4: low_sends_shares (share_rate < 0.75x band median)
    share_rate = norm_post.get("share_rate")
    med_share = med_map.get("share_rate")
    if (
        _rule_applies("low_sends_shares", norm_post, rule_meta)
        and share_rate is not None
        and med_share is not None
        and med_share > 0
    ):
        share_ratio = share_rate / med_share
        if share_rate < low_ratio * med_share - _EPS:
            _add_finding(
                "low_sends_shares",
                metric="share_rate",
                value=share_rate,
                benchmark=med_share,
                ratio=share_ratio,
                message=f"share_rate ({share_rate:.4f}) is below {low_ratio:.2f}x median ({med_share:.4f}).",
            )

    # Rule 5: low_saves (save_rate < 0.75x band median)
    save_rate = norm_post.get("save_rate")
    med_save = med_map.get("save_rate")
    if (
        _rule_applies("low_saves", norm_post, rule_meta)
        and save_rate is not None
        and med_save is not None
        and med_save > 0
    ):
        save_ratio = save_rate / med_save
        if save_rate < low_ratio * med_save - _EPS:
            _add_finding(
                "low_saves",
                metric="save_rate",
                value=save_rate,
                benchmark=med_save,
                ratio=save_ratio,
                message=f"save_rate ({save_rate:.4f}) is below {low_ratio:.2f}x median ({med_save:.4f}).",
            )

    # Rule 6: low_follows (follow_rate < 0.75x band median for follows goal or overall)
    follow_rate = norm_post.get("follow_rate")
    med_follow = med_map.get("follow_rate")
    if (
        _rule_applies("low_follows", norm_post, rule_meta)
        and follow_rate is not None
        and med_follow is not None
        and med_follow > 0
    ):
        follow_ratio = follow_rate / med_follow
        if follow_rate < low_ratio * med_follow - _EPS:
            is_follow_goal = norm_post.get("goal", "").lower() in ("follows", "follow", "followers", "growth")
            _add_finding(
                "low_follows",
                metric="follow_rate",
                value=follow_rate,
                benchmark=med_follow,
                ratio=follow_ratio,
                severity_override="high" if is_follow_goal else None,
                message=f"follow_rate ({follow_rate:.4f}) is below {low_ratio:.2f}x median ({med_follow:.4f}).",
                details={"goal": norm_post.get("goal") or "", "goal_aligned": is_follow_goal},
            )

    # Rule 7: low_ctr (ctr < 0.75x band median when impressions/spend present)
    impressions = norm_post.get("impressions")
    spend = norm_post.get("spend")
    ctr = norm_post.get("ctr")
    med_ctr = med_map.get("ctr")
    has_delivery = (impressions is not None and impressions > 0) or (spend is not None and spend > 0)
    if (
        _rule_applies("low_ctr", norm_post, rule_meta)
        and has_delivery
        and ctr is not None
        and med_ctr is not None
        and med_ctr > 0
    ):
        ctr_ratio = ctr / med_ctr
        if ctr < low_ratio * med_ctr - _EPS:
            _add_finding(
                "low_ctr",
                metric="ctr",
                value=ctr,
                benchmark=med_ctr,
                ratio=ctr_ratio,
                message=f"ctr ({ctr:.4f}) is below {low_ratio:.2f}x median ({med_ctr:.4f}).",
            )

    # Rule 8: high_cpa (cpa or cpl > 1.33x band median or > max_cpa/max_cpl)
    cpa = norm_post.get("cpa")
    cpl = norm_post.get("cpl")
    med_cpa = med_map.get("cpa")
    med_cpl = med_map.get("cpl")
    if _rule_applies("high_cpa", norm_post, rule_meta):
        cost_issues: list[dict] = []
        if cpa is not None:
            if med_cpa is not None and med_cpa > 0 and cpa > high_cost_ratio * med_cpa + _EPS:
                cost_issues.append({"metric": "cpa", "value": cpa, "benchmark": med_cpa, "ratio": cpa / med_cpa, "reason": "above_median"})
            elif max_cpa is not None and cpa > max_cpa + _EPS:
                cost_issues.append({"metric": "cpa", "value": cpa, "benchmark": max_cpa, "ratio": _safe_div(cpa, max_cpa), "reason": "above_max_cpa"})
        if cpl is not None:
            if med_cpl is not None and med_cpl > 0 and cpl > high_cost_ratio * med_cpl + _EPS:
                cost_issues.append({"metric": "cpl", "value": cpl, "benchmark": med_cpl, "ratio": cpl / med_cpl, "reason": "above_median"})
            elif max_cpl is not None and cpl > max_cpl + _EPS:
                cost_issues.append({"metric": "cpl", "value": cpl, "benchmark": max_cpl, "ratio": _safe_div(cpl, max_cpl), "reason": "above_max_cpl"})
        if cost_issues:
            primary = cost_issues[0]
            _add_finding(
                "high_cpa",
                metric=primary["metric"],
                value=primary["value"],
                benchmark=primary["benchmark"],
                ratio=primary["ratio"],
                message=(
                    f"{primary['metric'].upper()} ({primary['value']:.2f}) exceeded threshold "
                    f"(benchmark={primary['benchmark']:.2f})."
                ),
                details={"cost_issues": cost_issues},
            )

    # Rule 9: creative_fatigue (frequency up >= +15% and CTR down >= -20% vs prior snapshot)
    if _rule_applies("creative_fatigue", norm_post, rule_meta) and isinstance(prior_snapshot, dict):
        prior_freq = _to_float(prior_snapshot.get("frequency"))
        curr_freq = norm_post.get("frequency")
        prior_ctr = _to_float(prior_snapshot.get("ctr"), is_unit_rate=True)
        if prior_ctr is None:
            prior_ctr = _safe_div(_to_float(prior_snapshot.get("clicks")), _to_float(prior_snapshot.get("impressions")))
        if prior_freq is not None and prior_freq > 0 and curr_freq is not None and prior_ctr is not None and prior_ctr > 0 and ctr is not None:
            freq_delta = (curr_freq - prior_freq) / prior_freq
            ctr_delta = (ctr - prior_ctr) / prior_ctr
            if freq_delta >= fatigue_freq_delta - _EPS and ctr_delta <= fatigue_ctr_delta + _EPS:
                _add_finding(
                    "creative_fatigue",
                    metric="frequency",
                    value=curr_freq,
                    benchmark=prior_freq,
                    ratio=curr_freq / prior_freq,
                    message=(
                        f"Creative fatigue detected: frequency rose {freq_delta:+.1%} "
                        f"({prior_freq:.2f} -> {curr_freq:.2f}) while CTR fell {ctr_delta:+.1%} "
                        f"({prior_ctr:.4f} -> {ctr:.4f})."
                    ),
                    details={
                        "prior_snapshot_at": _clean_text(prior_snapshot.get("snapshot_at")),
                        "prior_frequency": prior_freq,
                        "current_frequency": curr_freq,
                        "freq_delta_pct": round(freq_delta, 4),
                        "prior_ctr": prior_ctr,
                        "current_ctr": ctr,
                        "ctr_delta_pct": round(ctr_delta, 4),
                    },
                )

    # Rule 10: unit_econ_breach (roas < break_even_roas or cpa > max_cpa or cpl > max_cpl)
    if _rule_applies("unit_econ_breach", norm_post, rule_meta):
        breaches: list[dict] = []
        roas = norm_post.get("roas")
        if break_even_roas is not None and roas is not None and roas < break_even_roas - _EPS:
            breaches.append({"metric": "roas", "value": roas, "limit": break_even_roas, "operator": "<"})
        if max_cpa is not None and cpa is not None and cpa > max_cpa + _EPS:
            breaches.append({"metric": "cpa", "value": cpa, "limit": max_cpa, "operator": ">"})
        if max_cpl is not None and cpl is not None and cpl > max_cpl + _EPS:
            breaches.append({"metric": "cpl", "value": cpl, "limit": max_cpl, "operator": ">"})
        if breaches:
            first_b = breaches[0]
            _add_finding(
                "unit_econ_breach",
                metric=first_b["metric"],
                value=first_b["value"],
                benchmark=first_b["limit"],
                ratio=_safe_div(first_b["value"], first_b["limit"]),
                severity_override="critical",
                message="Unit economics breached: " + ", ".join(
                    f"{b['metric']}={b['value']:.2f} {b['operator']} {b['limit']:.2f}" for b in breaches
                ) + ".",
                details={"breaches": breaches},
            )

    # Rule 11: low_carousel_swipe_completion (applies_to: [carousel])
    scr = norm_post.get("swipe_completion_rate")
    med_scr = med_map.get("swipe_completion_rate")
    if (
        _rule_applies("low_carousel_swipe_completion", norm_post, rule_meta)
        and scr is not None
        and med_scr is not None
        and med_scr > 0
    ):
        scr_ratio = scr / med_scr
        if scr < low_ratio * med_scr - _EPS:
            _add_finding(
                "low_carousel_swipe_completion",
                metric="swipe_completion_rate",
                value=scr,
                benchmark=med_scr,
                ratio=scr_ratio,
                message=(
                    f"swipe_completion_rate ({scr:.4f}) is below {low_ratio:.2f}x median "
                    f"({med_scr:.4f}, ratio={scr_ratio:.2f}x)."
                ),
            )

    # Rule 12: low_static_save_per_reach (applies_to: [static, carousel])
    spr = norm_post.get("save_per_reach")
    med_spr = med_map.get("save_per_reach")
    if (
        _rule_applies("low_static_save_per_reach", norm_post, rule_meta)
        and spr is not None
        and med_spr is not None
        and med_spr > 0
    ):
        spr_ratio = spr / med_spr
        if spr < low_ratio * med_spr - _EPS:
            _add_finding(
                "low_static_save_per_reach",
                metric="save_per_reach",
                value=spr,
                benchmark=med_spr,
                ratio=spr_ratio,
                message=(
                    f"save_per_reach ({spr:.4f}) is below {low_ratio:.2f}x median "
                    f"({med_spr:.4f}, ratio={spr_ratio:.2f}x)."
                ),
            )

    # Rule 13: low_caption_engagement (applies_to: [static, carousel, thread])
    comment_rate = norm_post.get("comment_rate")
    med_comment = med_map.get("comment_rate")
    if (
        _rule_applies("low_caption_engagement", norm_post, rule_meta)
        and comment_rate is not None
        and med_comment is not None
        and med_comment > 0
    ):
        comment_ratio = comment_rate / med_comment
        if comment_rate < low_ratio * med_comment - _EPS:
            _add_finding(
                "low_caption_engagement",
                metric="comment_rate",
                value=comment_rate,
                benchmark=med_comment,
                ratio=comment_ratio,
                message=(
                    f"comment_rate ({comment_rate:.4f}) is below {low_ratio:.2f}x median "
                    f"({med_comment:.4f}, ratio={comment_ratio:.2f}x)."
                ),
            )

    # Rule 14: low_link_ctr_split_url (applies_to: [static, carousel, thread])
    if (
        _rule_applies("low_link_ctr_split_url", norm_post, rule_meta)
        and ctr is not None
        and med_ctr is not None
        and med_ctr > 0
    ):
        link_ctr_ratio = ctr / med_ctr
        if ctr < low_ratio * med_ctr - _EPS:
            _add_finding(
                "low_link_ctr_split_url",
                metric="ctr",
                value=ctr,
                benchmark=med_ctr,
                ratio=link_ctr_ratio,
                message=(
                    f"link ctr ({ctr:.4f}) is below {low_ratio:.2f}x median "
                    f"({med_ctr:.4f}, ratio={link_ctr_ratio:.2f}x)."
                ),
                details={"link_clicks": norm_post.get("link_clicks")},
            )

    findings.sort(key=lambda item: item["order"])

    # 1-Variable Hook Re-Cut Trigger: low_hook fired AND body retention held.
    recut_proposal: dict | None = None
    body_held = (
        (apv is not None and med_apv is not None and med_apv > 0 and apv >= strong_body_ratio * med_apv - _EPS)
        or (apv is not None and apv >= strong_body_floor - _EPS)
        or (comp is not None and med_comp is not None and med_comp > 0 and comp >= strong_body_ratio * med_comp - _EPS)
    )
    if low_hook_fired and body_held and hook_metric and hook_val is not None and hook_med is not None:
        guardrail_ratio = float(recut_cfg.get("guardrail_retention_ratio", 0.90))
        if apv is not None:
            guardrail_metric = "avg_pct_viewed"
            guardrail_baseline = apv
        else:
            guardrail_metric = "completion_rate"
            guardrail_baseline = float(comp or 0.0)
        current_hook_mech = norm_post.get("hook_mechanism") or "unspecified"
        default_action = (
            f"Re-cut only the opening 0-3s hook (currently `{current_hook_mech}`); "
            "keep body footage, narration, and pacing identical to isolate 0-3s scroll-stop lift."
        )
        recut_run_id = norm_post.get("run_id")
        reuse_template = (
            {"run": recut_run_id, "items": []}
            if isinstance(recut_run_id, str) and re.fullmatch(files.RUN_ID, recut_run_id)
            else None
        )
        reuse_hint = (
            f"Pass `reuse_from: {{run: \"{recut_run_id}\", items: [...]}}` in the new Plan to reuse body voice/presenter/b-roll at $0 "
            "and pay only for the swapped 0-3s hook."
            if reuse_template is not None
            else "Attach `reuse_from` on unchanged body items in the new Plan to reuse verified body outputs at $0 and pay only for the new hook."
        )
        recut_proposal = {
            "post_id": norm_post["post_id"],
            "run_id": norm_post["run_id"],
            "board_id": norm_post["board_id"],
            "duration_band": band,
            "variable": str(recut_cfg.get("variable") or "hook_0_3s"),
            "variables_changed": 1,
            "keep_body": bool(recut_cfg.get("keep_body", True)),
            "current_hook_mechanism": current_hook_mech,
            "current_hook_metric": hook_metric,
            "current_hook_value": round(hook_val, 4),
            "target_hook_value": round(hook_med, 4),
            "success_threshold": {
                "metric": hook_metric,
                "operator": ">=",
                "target": round(hook_med, 4),
                "note": f"Lift {hook_metric} from {hook_val:.1%} to >= {hook_med:.1%} ({band} median).",
            },
            "guardrail": {
                "metric": guardrail_metric,
                "operator": ">=",
                "min_value": round(guardrail_baseline * guardrail_ratio, 4),
                "baseline": round(guardrail_baseline, 4),
                "note": f"Hold {guardrail_metric} within {(1.0 - guardrail_ratio):.0%} of original body retention.",
            },
            "suggested_action": str(recut_cfg.get("suggested_action") or default_action),
            "reuse_hint": reuse_hint,
            **({"reuse_from_template": reuse_template} if reuse_template is not None else {}),
        }

    triggered = [f["rule"] for f in findings]
    summary = (
        f"{norm_post['post_id']} ({band}): healthy (0 rules triggered)"
        if not triggered
        else f"{norm_post['post_id']} ({band}): {len(triggered)} issue(s) [{', '.join(triggered)}]"
    )
    if recut_proposal is not None:
        summary += " -> 1-variable hook_0_3s re-cut recommended"

    return {
        "post_id": norm_post["post_id"],
        "channel": norm_post["channel"],
        "run_id": norm_post["run_id"],
        "board_id": norm_post["board_id"],
        "style_pack": norm_post["style_pack"],
        "output_format": norm_post["output_format"],
        "hook_mechanism": norm_post["hook_mechanism"],
        "post_kind": norm_post["post_kind"],
        "preset_id": norm_post["preset_id"],
        "layout_id": norm_post["layout_id"],
        "archetype": norm_post["archetype"],
        "duration_s": norm_post["duration_s"],
        "duration_band": band,
        "median_source": median_source,
        "status": "healthy" if not findings else "needs_action",
        "rules_triggered": triggered,
        "findings": findings,
        "retention_cliffs": all_cliffs,
        "recut_proposal": recut_proposal,
        "summary": summary,
    }


# --- Public: Hook Attribution Leaderboard & Account Diagnosis ------------------------------------

def _mean_or_none(vals: list[float]) -> float | None:
    return float(statistics.mean(vals)) if vals else None


def _account_hook_median(posts: list[dict]) -> float | None:
    vals = [v for p in posts if (v := _effective_hook(p)[1]) is not None]
    return float(statistics.median(vals)) if vals else None


def _account_metric_median(posts: list[dict], metric: str) -> float | None:
    vals = [v for p in posts if (v := p.get(metric)) is not None]
    return float(statistics.median(vals)) if vals else None


def _build_hook_leaderboard(posts: list[dict]) -> list[dict]:
    acct_hook_med = _account_hook_median(posts)
    buckets: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for post in posts:
        hook_mech = _clean_text(post.get("hook_mechanism"))
        style_pack = _clean_text(post.get("style_pack"))
        if not hook_mech and not style_pack:
            continue
        buckets[(hook_mech, style_pack)].append(post)

    rows: list[dict] = []
    for (hook_mech, style_pack), group in buckets.items():
        hook_vals = [v for p in group if (v := _effective_hook(p)[1]) is not None]
        apv_vals = [p["avg_pct_viewed"] for p in group if p.get("avg_pct_viewed") is not None]
        share_vals = [p["share_rate"] for p in group if p.get("share_rate") is not None]
        comp_vals = [p["completion_rate"] for p in group if p.get("completion_rate") is not None]

        avg_hook = _mean_or_none(hook_vals)
        lift = _safe_div(avg_hook, acct_hook_med)
        rows.append({
            "hook_mechanism": hook_mech,
            "style_pack": style_pack,
            "posts": len(group),
            "avg_hook_3s_rate": round(avg_hook, 4) if avg_hook is not None else None,
            "avg_pct_viewed": round(_mean_or_none(apv_vals), 4) if apv_vals else None,
            "avg_share_rate": round(_mean_or_none(share_vals), 4) if share_vals else None,
            "avg_completion_rate": round(_mean_or_none(comp_vals), 4) if comp_vals else None,
            "lift_vs_account_hook": round(lift, 3) if lift is not None else None,
        })

    rows.sort(
        key=lambda item: (
            item["avg_hook_3s_rate"] is not None,
            item["avg_hook_3s_rate"] if item["avg_hook_3s_rate"] is not None else -1.0,
            item["posts"],
            item["hook_mechanism"],
        ),
        reverse=True,
    )
    return rows


def _build_dimension_leaderboard(posts: list[dict], field: str) -> list[dict]:
    acct_hook_med = _account_hook_median(posts)
    acct_apv_med = _account_metric_median(posts, "avg_pct_viewed")
    acct_spr_med = _account_metric_median(posts, "save_per_reach")
    acct_scr_med = _account_metric_median(posts, "swipe_completion_rate")
    acct_cr_med = _account_metric_median(posts, "comment_rate")
    acct_ctr_med = _account_metric_median(posts, "ctr")
    buckets: dict[str, list[dict]] = defaultdict(list)
    for post in posts:
        val = _clean_text(post.get(field))
        if val:
            buckets[val].append(post)

    rows: list[dict] = []
    for dim_val, group in buckets.items():
        hook_vals = [v for p in group if (v := _effective_hook(p)[1]) is not None]
        apv_vals = [p["avg_pct_viewed"] for p in group if p.get("avg_pct_viewed") is not None]
        share_vals = [p["share_rate"] for p in group if p.get("share_rate") is not None]
        spr_vals = [p["save_per_reach"] for p in group if p.get("save_per_reach") is not None]
        scr_vals = [p["swipe_completion_rate"] for p in group if p.get("swipe_completion_rate") is not None]
        cr_vals = [p["comment_rate"] for p in group if p.get("comment_rate") is not None]
        ctr_vals = [p["ctr"] for p in group if p.get("ctr") is not None]
        board_counts = Counter(_clean_text(p.get("board_id")) for p in group if _clean_text(p.get("board_id")))
        primary_board = board_counts.most_common(1)[0][0] if board_counts else ""

        avg_hook = _mean_or_none(hook_vals)
        avg_apv = _mean_or_none(apv_vals)
        avg_spr = _mean_or_none(spr_vals)
        avg_scr = _mean_or_none(scr_vals)
        avg_cr = _mean_or_none(cr_vals)
        avg_ctr = _mean_or_none(ctr_vals)
        hook_lift = _safe_div(avg_hook, acct_hook_med)
        apv_lift = _safe_div(avg_apv, acct_apv_med)
        spr_lift = _safe_div(avg_spr, acct_spr_med)
        scr_lift = _safe_div(avg_scr, acct_scr_med)
        cr_lift = _safe_div(avg_cr, acct_cr_med)
        ctr_lift = _safe_div(avg_ctr, acct_ctr_med)
        rows.append({
            field: dim_val,
            "posts": len(group),
            "primary_board_id": primary_board,
            "avg_hook_3s_rate": round(avg_hook, 4) if avg_hook is not None else None,
            "avg_pct_viewed": round(avg_apv, 4) if avg_apv is not None else None,
            "avg_share_rate": round(_mean_or_none(share_vals), 4) if share_vals else None,
            "avg_save_per_reach": round(avg_spr, 4) if avg_spr is not None else None,
            "avg_swipe_completion_rate": round(avg_scr, 4) if avg_scr is not None else None,
            "avg_comment_rate": round(avg_cr, 4) if avg_cr is not None else None,
            "avg_ctr": round(avg_ctr, 4) if avg_ctr is not None else None,
            "lift_vs_account_hook": round(hook_lift, 3) if hook_lift is not None else None,
            "lift_vs_account_retention": round(apv_lift, 3) if apv_lift is not None else None,
            "lift_vs_account_save_per_reach": round(spr_lift, 3) if spr_lift is not None else None,
            "lift_vs_account_swipe_completion": round(scr_lift, 3) if scr_lift is not None else None,
            "lift_vs_account_comment_rate": round(cr_lift, 3) if cr_lift is not None else None,
            "lift_vs_account_ctr": round(ctr_lift, 3) if ctr_lift is not None else None,
            "account_median_hook": round(acct_hook_med, 4) if acct_hook_med is not None else None,
            "account_median_retention": round(acct_apv_med, 4) if acct_apv_med is not None else None,
            "account_median_save_per_reach": round(acct_spr_med, 4) if acct_spr_med is not None else None,
            "account_median_swipe_completion": round(acct_scr_med, 4) if acct_scr_med is not None else None,
            "account_median_comment_rate": round(acct_cr_med, 4) if acct_cr_med is not None else None,
            "account_median_ctr": round(acct_ctr_med, 4) if acct_ctr_med is not None else None,
        })

    rows.sort(
        key=lambda item: (
            item["avg_hook_3s_rate"] is not None,
            item["avg_hook_3s_rate"] if item["avg_hook_3s_rate"] is not None else -1.0,
            item["avg_save_per_reach"] is not None,
            item["avg_save_per_reach"] if item["avg_save_per_reach"] is not None else -1.0,
            item["avg_swipe_completion_rate"] is not None,
            item["avg_swipe_completion_rate"] if item["avg_swipe_completion_rate"] is not None else -1.0,
            item["avg_comment_rate"] is not None,
            item["avg_comment_rate"] if item["avg_comment_rate"] is not None else -1.0,
            item["avg_ctr"] is not None,
            item["avg_ctr"] if item["avg_ctr"] is not None else -1.0,
            item["posts"],
            item[field],
        ),
        reverse=True,
    )
    return rows


# --- Public: Period-over-Period Comparison -------------------------------------------------------

_PERIOD_DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y-%m-%d %H:%M:%S",
    "%m/%d/%Y",
    "%d.%m.%Y",
    "%b %d, %Y",
)

_PERIOD_METRIC_KEYS: tuple[str, ...] = (
    "posts",
    "impressions",
    "reach",
    "saves",
    "comments",
    "clicks",
    "avg_save_per_reach",
    "avg_ctr",
)


def _parse_post_timestamp(post: dict) -> datetime | None:
    for key in ("published_at", "snapshot_at"):
        raw = _clean_text(post.get(key))
        if not raw:
            continue
        iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        try:
            dt = datetime.fromisoformat(iso_candidate)
            return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
        for fmt in _PERIOD_DATE_FORMATS:
            try:
                return datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
            except ValueError:
                continue
    return None


def _prepare_period_post(raw: dict) -> dict:
    item = dict(raw)
    for field in _NUMERIC_POST_FIELDS:
        if field in item:
            item[field] = _to_float(
                item.get(field),
                is_duration=(field in ("duration_s", "avg_watch_s")),
                is_unit_rate=(field in _UNIT_RATE_FIELDS),
                is_pct_viewed=(field == "avg_pct_viewed"),
            )
    item = _compute_derived(item)
    item["post_kind"] = _infer_post_kind(_clean_text(item.get("post_kind")), item)
    item["channel"] = _clean_text(item.get("channel"))
    return item


def _aggregate_period(items: list[dict]) -> dict:
    impressions = 0.0
    reach = 0.0
    saves = 0.0
    comments = 0.0
    clicks = 0.0
    spr_vals: list[float] = []
    ctr_vals: list[float] = []

    for item in items:
        if (v := item.get("impressions")) is not None:
            impressions += v
        if (v := item.get("reach")) is not None:
            reach += v
        save_v = item.get("saves") if item.get("saves") is not None else item.get("bookmarks")
        if save_v is not None:
            saves += save_v
        if (v := item.get("comments")) is not None:
            comments += v
        click_v = item.get("clicks") if item.get("clicks") is not None else item.get("link_clicks")
        if click_v is not None:
            clicks += click_v
        if (v := item.get("save_per_reach")) is not None:
            spr_vals.append(v)
        if (v := item.get("ctr")) is not None:
            ctr_vals.append(v)

    avg_spr = _mean_or_none(spr_vals)
    avg_ctr = _mean_or_none(ctr_vals)
    return {
        "posts": len(items),
        "impressions": round(impressions, 4),
        "reach": round(reach, 4),
        "saves": round(saves, 4),
        "comments": round(comments, 4),
        "clicks": round(clicks, 4),
        "avg_save_per_reach": round(avg_spr, 6) if avg_spr is not None else None,
        "avg_ctr": round(avg_ctr, 6) if avg_ctr is not None else None,
    }


def _delta_map(current: dict, previous: dict) -> dict[str, float | None]:
    deltas: dict[str, float | None] = {}
    for key in _PERIOD_METRIC_KEYS:
        curr_v = current.get(key)
        prev_v = previous.get(key)
        if curr_v is not None and prev_v is not None and prev_v > 0:
            deltas[key] = round((curr_v - prev_v) / prev_v, 4)
        else:
            deltas[key] = None
    return deltas


def compare_previous_period(posts: list[dict], *, days: int = 30) -> dict:
    """Split dated posts into the latest `days`-day window vs the immediately preceding `days`-day
    window and compute `current`, `previous`, `delta_pct` (relative fractional deltas), and
    `breakdowns` by `post_kind` and `channel`."""
    if isinstance(days, bool) or not isinstance(days, int) or days < 1:
        raise Refused(fault("shape", "days", "`days` must be a positive whole number", days,
                            "Set `days` to an integer >= 1."))

    dated: list[tuple[datetime, dict]] = []
    for raw in posts or ():
        if not isinstance(raw, dict):
            continue
        dt = _parse_post_timestamp(raw)
        if dt is None:
            continue
        dated.append((dt, _prepare_period_post(raw)))

    if not dated:
        empty_agg = _aggregate_period([])
        return {
            "days": days,
            "window": {
                "current_start": None,
                "current_end": None,
                "previous_start": None,
                "previous_end": None,
            },
            "current": empty_agg,
            "previous": empty_agg,
            "delta_pct": _delta_map(empty_agg, empty_agg),
            "breakdowns": {
                "post_kind": {},
                "channel": {},
            },
        }

    anchor = max(dt for dt, _ in dated)
    current_start = anchor - timedelta(days=days)
    previous_start = current_start - timedelta(days=days)

    current_posts: list[dict] = []
    previous_posts: list[dict] = []
    for dt, item in dated:
        if current_start < dt <= anchor:
            current_posts.append(item)
        elif previous_start < dt <= current_start:
            previous_posts.append(item)

    curr_agg = _aggregate_period(current_posts)
    prev_agg = _aggregate_period(previous_posts)

    def _breakdown(dim_key: str) -> dict[str, dict]:
        curr_groups: dict[str, list[dict]] = defaultdict(list)
        prev_groups: dict[str, list[dict]] = defaultdict(list)
        for item in current_posts:
            curr_groups[_clean_text(item.get(dim_key)) or "unknown"].append(item)
        for item in previous_posts:
            prev_groups[_clean_text(item.get(dim_key)) or "unknown"].append(item)
        keys = sorted(set(curr_groups) | set(prev_groups))
        out: dict[str, dict] = {}
        for k in keys:
            c_agg = _aggregate_period(curr_groups.get(k, []))
            p_agg = _aggregate_period(prev_groups.get(k, []))
            out[k] = {
                "current": c_agg,
                "previous": p_agg,
                "delta_pct": _delta_map(c_agg, p_agg),
            }
        return out

    def _iso(dt: datetime) -> str:
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "days": days,
        "window": {
            "current_start": _iso(current_start),
            "current_end": _iso(anchor),
            "previous_start": _iso(previous_start),
            "previous_end": _iso(current_start),
        },
        "current": curr_agg,
        "previous": prev_agg,
        "delta_pct": _delta_map(curr_agg, prev_agg),
        "breakdowns": {
            "post_kind": _breakdown("post_kind"),
            "channel": _breakdown("channel"),
        },
    }


def hook_leaderboard(ws: Workspace, account_id: str) -> list[dict]:
    """Aggregate recorded posts by `hook_mechanism` (and `style_pack`) sorted by `avg_hook_3s_rate` desc."""
    top = ws.top
    accounts.get(top, account_id)
    db_path = top.for_account(account_id).path(PERF_DB_FILE)
    if not db_path.is_file():
        return []
    with closing(_open_db(db_path)) as conn:
        rows = conn.execute("SELECT * FROM perf_posts").fetchall()
    posts = [_row_to_post(r) for r in rows]
    return _build_hook_leaderboard(posts)


def _generate_reflection_proposals(
    account_id: str,
    posts: list[dict],
    cfg: dict,
) -> tuple[list[dict], int]:
    thresholds = cfg["thresholds"]
    min_samples = int(thresholds.get("min_attribution_samples", 2))
    lift_threshold = float(thresholds.get("attribution_lift_threshold", 1.25))
    drag_threshold = float(thresholds.get("attribution_drag_threshold", 0.75))

    reflection_cfg = cfg.get("reflection_policy") or {}
    dimensions = reflection_cfg.get("dimensions")
    if not isinstance(dimensions, list) or not dimensions:
        dimensions = [
            {"field": "hook_mechanism", "playbook_section": "Hooks", "label": "Hook mechanism"},
            {"field": "style_pack", "playbook_section": "Style", "label": "Style pack"},
            {"field": "preset_id", "playbook_section": "Static Presets", "label": "Static preset"},
            {"field": "layout_id", "playbook_section": "Static Layouts", "label": "Static layout"},
        ]

    proposals: list[dict] = []
    skipped_unhygienic = 0

    for dim in dimensions:
        if not isinstance(dim, dict) or not dim.get("field"):
            continue
        field = str(dim["field"])
        section = str(dim.get("playbook_section") or "Structure")
        label = str(dim.get("label") or field)
        board_rows = _build_dimension_leaderboard(posts, field)

        for entry in board_rows:
            if entry["posts"] < min_samples:
                continue
            dim_val = entry[field]
            if entry["lift_vs_account_hook"] is not None:
                metric_used = "hook_3s_rate"
                avg_val = entry["avg_hook_3s_rate"]
                acct_med = entry["account_median_hook"]
                lift = entry["lift_vs_account_hook"]
            elif entry["lift_vs_account_retention"] is not None:
                metric_used = "avg_pct_viewed"
                avg_val = entry["avg_pct_viewed"]
                acct_med = entry["account_median_retention"]
                lift = entry["lift_vs_account_retention"]
            elif entry.get("lift_vs_account_save_per_reach") is not None:
                metric_used = "save_per_reach"
                avg_val = entry["avg_save_per_reach"]
                acct_med = entry["account_median_save_per_reach"]
                lift = entry["lift_vs_account_save_per_reach"]
            elif entry.get("lift_vs_account_swipe_completion") is not None:
                metric_used = "swipe_completion_rate"
                avg_val = entry["avg_swipe_completion_rate"]
                acct_med = entry["account_median_swipe_completion"]
                lift = entry["lift_vs_account_swipe_completion"]
            elif entry.get("lift_vs_account_comment_rate") is not None:
                metric_used = "comment_rate"
                avg_val = entry["avg_comment_rate"]
                acct_med = entry["account_median_comment_rate"]
                lift = entry["lift_vs_account_comment_rate"]
            elif entry.get("lift_vs_account_ctr") is not None:
                metric_used = "ctr"
                avg_val = entry["avg_ctr"]
                acct_med = entry["account_median_ctr"]
                lift = entry["lift_vs_account_ctr"]
            else:
                continue

            if lift >= lift_threshold - _EPS:
                direction = "winner"
                kind = "preference"
                tier1_text = (
                    f"Prefer {label.lower()} `{dim_val}`: averaged {avg_val:.1%} {metric_used} "
                    f"across {entry['posts']} posts ({lift:.2f}x account median {acct_med:.1%})."
                )
                tier2_text = (
                    f"Prioritize {label.lower()} `{dim_val}` in upcoming plans "
                    f"({entry['posts']} posts, {lift:.2f}x account median {metric_used})."
                )
            elif lift <= drag_threshold + _EPS:
                direction = "underperformer"
                kind = "constraint"
                tier1_text = (
                    f"Avoid or rework {label.lower()} `{dim_val}`: averaged {avg_val:.1%} {metric_used} "
                    f"across {entry['posts']} posts ({lift:.2f}x account median {acct_med:.1%})."
                )
                tier2_text = (
                    f"Retire or rework {label.lower()} `{dim_val}` before reusing "
                    f"({entry['posts']} posts, {lift:.2f}x account median {metric_used})."
                )
            else:
                continue

            evidence_text = (
                f"{label} `{dim_val}`: n={entry['posts']}, avg {metric_used}={avg_val:.4f} "
                f"vs account median={acct_med:.4f} (lift={lift:.2f}x)."
            )

            try:
                memory.check_hygiene(dim_val, field=field)
                memory.check_hygiene(tier1_text, field="tier1_memory")
                memory.check_hygiene(tier2_text, field="tier2_playbook")
                memory.check_hygiene(evidence_text, field="evidence")
            except Refused:
                skipped_unhygienic += 1
                continue

            raw_board_id = str(entry.get("primary_board_id") or "").strip()
            board_id = ""
            if raw_board_id and _safe_segment(raw_board_id):
                try:
                    memory.check_hygiene(raw_board_id, field="board_id")
                except Refused:
                    board_id = ""
                else:
                    board_id = raw_board_id
            playbook_path = (
                f"accounts/{account_id}/boards/{board_id}/{memory.PLAYBOOK_FILE}"
                if board_id
                else memory.PLAYBOOK_FILE
            )
            proposals.append({
                "dimension": field,
                "value": dim_val,
                "direction": direction,
                "sample_size": entry["posts"],
                "metric": metric_used,
                "avg_value": avg_val,
                "account_median": acct_med,
                "lift": lift,
                "tier1_memory": {
                    "scope": "account",
                    "account_id": account_id,
                    "target": memory.ACCOUNT_MEMORY_FILE,
                    "kind": kind,
                    "text": tier1_text,
                },
                "tier2_playbook": {
                    "target": memory.PLAYBOOK_FILE,
                    "path": playbook_path,
                    "board_id": board_id,
                    "section": section,
                    "proposed_change": tier2_text,
                    "requires_confirmation": True,
                    "action": "style.patch",
                },
                "evidence": evidence_text,
                "hygiene_checked": True,
            })

    proposals.sort(key=lambda item: (item["direction"] != "winner", -abs(item["lift"] - 1.0), -item["sample_size"]))
    return proposals, skipped_unhygienic


def diagnose_account(
    ws: Workspace,
    account_id: str,
    *,
    unit_econ: dict | None = None,
    limit: int = 20,
) -> dict:
    """Compute duration-banded medians across all recorded posts for an Account, diagnose recent posts,
    persist diagnostics to `perf.sqlite`, build the hook leaderboard, and emit 1-variable re-cut and
    OpenClips Reflection proposals."""
    top = ws.top
    accounts.get(top, account_id)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise Refused(fault("shape", "limit", "`limit` must be a positive whole number", limit,
                            "Set `limit` to an integer >= 1."))

    cfg = _load_rules()
    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(PERF_DB_FILE)
    if not db_path.is_file():
        empty_medians = compute_band_medians([], cfg)
        return {
            "account_id": account_id,
            "posts_total": 0,
            "posts_analyzed": 0,
            "medians": empty_medians,
            "diagnostics": [],
            "rule_counts": {},
            "hook_leaderboard": [],
            "style_pack_leaderboard": [],
            "preset_leaderboard": [],
            "layout_leaderboard": [],
            "period_comparison": compare_previous_period([]),
            "recut_proposals": [],
            "reflection_proposals": [],
            "skipped_unhygienic": 0,
            "db_path": top.rel(db_path),
        }

    diagnosed_at = workspace.now()
    diagnostics: list[dict] = []
    recut_proposals: list[dict] = []
    rule_counter: Counter[str] = Counter()

    with acc_ws.lease(PERF_LEASE_NAME):
        with closing(_open_db(db_path)) as conn:
            all_rows = conn.execute(
                "SELECT * FROM perf_posts ORDER BY published_at DESC, snapshot_at DESC, post_id ASC"
            ).fetchall()
            all_posts = [_row_to_post(r) for r in all_rows]
            medians = compute_band_medians(all_posts, cfg)
            target_posts = all_posts[:limit]

            with conn:
                for post in target_posts:
                    snaps = conn.execute(
                        "SELECT * FROM perf_snapshots WHERE post_id = ? ORDER BY snapshot_at DESC, id DESC LIMIT 2",
                        (post["post_id"],),
                    ).fetchall()
                    prior = _row_to_snapshot(snaps[1]) if len(snaps) >= 2 else None
                    diag = diagnose_post(
                        post,
                        medians,
                        prior_snapshot=prior,
                        unit_econ=unit_econ,
                        rules=cfg,
                    )
                    diagnostics.append(diag)
                    for rule_id in diag["rules_triggered"]:
                        rule_counter[rule_id] += 1
                    if diag["recut_proposal"] is not None:
                        recut_proposals.append(diag["recut_proposal"])

                    conn.execute(
                        """
                        INSERT INTO perf_diagnostics (
                            post_id, diagnosed_at, duration_band, median_source,
                            rules_triggered_json, findings_json, recut_proposal_json, summary
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            diag["post_id"],
                            diagnosed_at,
                            diag["duration_band"],
                            diag["median_source"],
                            json.dumps(diag["rules_triggered"], ensure_ascii=False),
                            json.dumps(diag["findings"], ensure_ascii=False),
                            json.dumps(diag["recut_proposal"], ensure_ascii=False)
                            if diag["recut_proposal"] is not None
                            else None,
                            diag["summary"],
                        ),
                    )

    leaderboard = _build_hook_leaderboard(all_posts)
    style_leaderboard = _build_dimension_leaderboard(all_posts, "style_pack")
    preset_leaderboard = _build_dimension_leaderboard(all_posts, "preset_id")
    layout_leaderboard = _build_dimension_leaderboard(all_posts, "layout_id")
    period_comparison = compare_previous_period(all_posts)
    reflection_proposals, skipped_unhygienic = _generate_reflection_proposals(account_id, all_posts, cfg)

    return {
        "account_id": account_id,
        "posts_total": len(all_posts),
        "posts_analyzed": len(diagnostics),
        "medians": medians,
        "diagnostics": diagnostics,
        "rule_counts": dict(sorted(rule_counter.items())),
        "hook_leaderboard": leaderboard,
        "style_pack_leaderboard": style_leaderboard,
        "preset_leaderboard": preset_leaderboard,
        "layout_leaderboard": layout_leaderboard,
        "period_comparison": period_comparison,
        "recut_proposals": recut_proposals,
        "reflection_proposals": reflection_proposals,
        "skipped_unhygienic": skipped_unhygienic,
        "db_path": top.rel(db_path),
    }
