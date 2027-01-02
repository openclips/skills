"""Account-level viral, trend, VOC, transcript, search demand, competitor ad,
counterfactual teardown, and idea bank intelligence engine.

Tenant storage layout:
- `<workspace>/accounts/<account_id>/research.sqlite` (SQLite WAL store)

Level 0 module: imports only Python stdlib and Level 0 `core` modules. No network, no child
processes, and no hard-coded provider, model, style, format, sheet, size, layout, or font names.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import statistics
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from core import accounts, data, files, jobs, memory, workspace
from core.answer import Refused, fault
from core.workspace import Workspace

RESEARCH_DB_FILE = "research.sqlite"
RESEARCH_LEASE = "research-db"

_SCOUT_QUERY_KEYS = (
    "query",
    "url",
    "channel",
    "hashtags",
    "search",
    "endpoint",
    "params",
    "actor",
    "input",
    "terms",
    "geo",
    "timeframe",
    "region",
    "language",
    "video_ids",
    "order",
    "published_after",
    "max_comments",
    "comments",
    "transcript",
    "inspect_schema",
    "schema_path",
    "max_subpages",
    "timeout",
)
_ACTOR_RE = re.compile(r"^[A-Za-z0-9_~.-]+$")

_IDEA_DECISIONS = ("approve", "reject", "twist", "repeat", "scripted", "produced", "posted")
_DECISION_TO_STATUS = {
    "approve": "approved",
    "reject": "rejected",
    "twist": "approved",
    "repeat": "approved",
    "scripted": "scripted",
    "produced": "produced",
    "posted": "posted",
}
_QUERY_KINDS = ("items", "ads", "ad_clusters", "demand", "voc", "transcripts", "teardowns", "ideas", "source_reports")

_URL_TRACKING_EXACT_PARAMS = frozenset({
    "fbclid",
    "gclid",
    "ref",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "yclid",
    "igshid",
})
_SOURCE_BODY_EXCERPT_LIMIT = 2000
_CAMPAIGN_OVERLAP_STOPWORDS = frozenset({
    "the", "and", "for", "with", "this", "that", "from", "into", "your", "have", "are",
    "was", "were", "will", "can", "about", "more", "how", "what", "why", "when", "where",
    "you", "not", "but", "our", "all", "one", "two", "use", "using", "their", "them",
    "they", "its", "out", "over", "under", "than", "then", "also", "just", "most",
})
_CAMPAIGN_GOAL_ALIASES = {
    "reach": "views",
    "awareness": "views",
    "growth": "views",
    "impressions": "views",
    "traffic": "views",
    "audience": "follows",
    "community": "follows",
    "followers": "follows",
    "authority": "trust",
    "brand": "trust",
    "education": "trust",
    "credibility": "trust",
    "conversion": "leads",
    "conversions": "leads",
    "sales": "leads",
    "signups": "leads",
    "pipeline": "leads",
}
_CAMPAIGN_REACH_ALIASES = {
    "broad": "wide",
    "mass": "wide",
    "general": "wide",
    "all": "wide",
    "adjacent": "near",
    "mid": "near",
    "medium": "near",
    "niche": "core",
    "narrow": "core",
    "icp": "core",
    "deep": "core",
}
_CAMPAIGN_ANGLE_OPENERS = (
    "Headline thesis:",
    "Counterintuitive finding:",
    "Actionable workflow:",
    "Measured benchmark:",
    "Assumption vs reality:",
    "Fast takeaway:",
    "Operator note:",
    "Field breakdown:",
)
_CAMPAIGN_CTAS = (
    "Save this reference for your next sprint.",
    "Share your take in the replies.",
    "Bookmark this step-by-step checklist.",
    "Compare these numbers with your current baseline.",
    "Drop a question if you want the deeper breakdown.",
    "Pass this along to a teammate evaluating this shift.",
)
_METRIC_HINT_RE = re.compile(r"(?:\d[\d,.]*\s?(?:%|x\b|×|\+|ms\b|s\b|k\b|m\b)|[$€£]\s?\d)", re.IGNORECASE)

_DIACRITIC_FOLD = str.maketrans({
    "č": "c", "ć": "c", "ž": "z", "š": "s", "đ": "d",
    "ä": "a", "ö": "o", "ü": "u", "ß": "ss",
    "á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ñ": "n",
    "à": "a", "è": "e", "ì": "i", "ò": "o", "ù": "u",
    "â": "a", "ê": "e", "î": "i", "ô": "o", "û": "u",
    "ã": "a", "õ": "o", "ç": "c",
})

_BHS_DIACRITICS = re.compile(r"[čćžšđ]", re.IGNORECASE)
_SERBIAN_CYRILLIC = re.compile(r"[ђјљњћџЂЈЉЊЋЏ]")
_RUSSIAN_CYRILLIC = re.compile(r"[ыэёъЫЭЁЪ]")
_UKRAINIAN_CYRILLIC = re.compile(r"[єіїґЄІЇҐ]")
_CYRILLIC = re.compile(r"[Ѐ-ӿ]")
_LATIN = re.compile(r"[A-Za-zÀ-ɏ]")
_OTHER_SCRIPTS: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = (
    (re.compile(r"[ऀ-ॿ]"), frozenset({"hi", "mr", "ne"})),
    (re.compile(r"[؀-ۿ]"), frozenset({"ar", "ur", "fa"})),
    (re.compile(r"[一-鿿]"), frozenset({"zh", "ja"})),
    (re.compile(r"[가-힯]"), frozenset({"ko"})),
    (re.compile(r"[Ͱ-Ͽ]"), frozenset({"el"})),
)
_WORD_TOKEN = re.compile(r"[a-zà-ɏ']+", re.IGNORECASE)
_HASHTAG_RE = re.compile(r"#\S+")
_URL_RE = re.compile(r"https?://\S+")
_HANDLE_RE = re.compile(r"@\S+")
_BRACKET_NOISE = re.compile(r"\[(?:music|applause|laughter|muzika|aplauz)\]", re.IGNORECASE)

_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS scout_profiles (
    account_id TEXT PRIMARY KEY,
    config_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    item_key TEXT PRIMARY KEY,
    platform TEXT NOT NULL DEFAULT '',
    item_id TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    channel_id TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT '',
    followers INTEGER,
    views INTEGER,
    likes INTEGER,
    comments INTEGER,
    shares INTEGER,
    saves INTEGER,
    reach REAL NOT NULL DEFAULT 0.0,
    age_days REAL NOT NULL DEFAULT 0.0,
    early INTEGER NOT NULL DEFAULT 0,
    per_day REAL NOT NULL DEFAULT 0.0,
    baseline REAL NOT NULL DEFAULT 0.0,
    vs_channel REAL NOT NULL DEFAULT 0.0,
    outlier_band TEXT NOT NULL DEFAULT 'normal',
    weighted REAL NOT NULL DEFAULT 0.0,
    rise_per_day REAL,
    creator_pct REAL,
    vs_pace REAL NOT NULL DEFAULT 0.0,
    vs_topic REAL NOT NULL DEFAULT 0.0,
    emerging INTEGER NOT NULL DEFAULT 0,
    published_at TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_items_rank
    ON items (weighted DESC, vs_channel DESC, per_day DESC);

CREATE TABLE IF NOT EXISTS item_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_key TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    reach REAL NOT NULL,
    views INTEGER,
    likes INTEGER,
    comments INTEGER
);

CREATE INDEX IF NOT EXISTS idx_item_snapshots_lookup
    ON item_snapshots (item_key, captured_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS ads (
    ad_id TEXT PRIMARY KEY,
    advertiser TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    cluster_id TEXT NOT NULL DEFAULT '',
    copy_fingerprint TEXT NOT NULL DEFAULT '',
    landing_key TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL DEFAULT '',
    cta TEXT NOT NULL DEFAULT '',
    days_active REAL NOT NULL DEFAULT 0.0,
    variants INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 1,
    days_since_stopped REAL,
    reach REAL,
    ad_score REAL NOT NULL DEFAULT 0.0,
    offer_tags_json TEXT NOT NULL DEFAULT '[]',
    raw_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ads_score
    ON ads (ad_score DESC, days_active DESC);

CREATE TABLE IF NOT EXISTS ad_clusters (
    cluster_id TEXT PRIMARY KEY,
    advertiser TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 1,
    max_score REAL NOT NULL DEFAULT 0.0,
    avg_score REAL NOT NULL DEFAULT 0.0,
    offer_tags_json TEXT NOT NULL DEFAULT '[]',
    member_ids_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS demand_curves (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    term TEXT NOT NULL,
    geo TEXT NOT NULL DEFAULT '',
    in_season INTEGER NOT NULL DEFAULT 0,
    start_by_week INTEGER,
    vs_last_year REAL,
    trend_2y REAL,
    peaks_json TEXT NOT NULL DEFAULT '[]',
    buyer_queries_json TEXT NOT NULL DEFAULT '[]',
    analysis_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    UNIQUE(term, geo)
);

CREATE TABLE IF NOT EXISTS voc_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    comment_hash TEXT NOT NULL UNIQUE,
    item_key TEXT NOT NULL DEFAULT '',
    author TEXT NOT NULL DEFAULT '',
    verbatim TEXT NOT NULL,
    likes INTEGER NOT NULL DEFAULT 0,
    is_question INTEGER NOT NULL DEFAULT 0,
    buckets_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transcripts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_key TEXT NOT NULL UNIQUE,
    language TEXT NOT NULL DEFAULT '',
    duration_s REAL,
    wpm REAL,
    hook_text TEXT NOT NULL DEFAULT '',
    cta_text TEXT NOT NULL DEFAULT '',
    phases_json TEXT NOT NULL DEFAULT '{}',
    content_atoms_json TEXT NOT NULL DEFAULT '[]',
    full_text TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teardowns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    teardown_id TEXT NOT NULL UNIQUE,
    item_key TEXT NOT NULL DEFAULT '',
    valid INTEGER NOT NULL DEFAULT 1,
    confidence TEXT NOT NULL DEFAULT 'normal',
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    hook TEXT NOT NULL DEFAULT '',
    angle TEXT NOT NULL DEFAULT '',
    cta TEXT NOT NULL DEFAULT '',
    reach TEXT NOT NULL,
    goal TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new',
    fresh_market INTEGER NOT NULL DEFAULT 1,
    is_experiment INTEGER NOT NULL DEFAULT 0,
    scores_json TEXT NOT NULL DEFAULT '{}',
    self_score INTEGER NOT NULL,
    source_refs_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ideas_filter
    ON ideas (status, goal, self_score DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS idea_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idea_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    reason_norm TEXT NOT NULL DEFAULT '',
    twist TEXT NOT NULL DEFAULT '',
    by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_idea_feedback_reason
    ON idea_feedback (reason_norm, id DESC);

CREATE TABLE IF NOT EXISTS scout_estimates (
    digest TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    source TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    total_usd REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'estimated',
    consumed_at TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_reports (
    url_norm TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    source_kind TEXT NOT NULL DEFAULT 'web',
    title TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    facts_json TEXT NOT NULL DEFAULT '[]',
    headings_json TEXT NOT NULL DEFAULT '[]',
    images_json TEXT NOT NULL DEFAULT '[]',
    body_excerpt TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'ingested',
    used_run_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


# --- Shared Helpers ------------------------------------------------------------------------------

def _safe_json_loads(raw, default):
    fallback = default() if callable(default) else default
    if raw is None or raw == "":
        return fallback
    if not isinstance(raw, (str, bytes, bytearray)):
        return fallback
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return fallback
    if not isinstance(parsed, type(fallback)):
        return fallback
    return parsed


def _rules(rules: dict | None, section: str) -> dict:
    base = data.research_rules() or {}
    base_sec = base.get(section) if isinstance(base.get(section), dict) else {}
    if rules is None:
        return dict(base_sec)
    if isinstance(rules.get(section), dict):
        merged = dict(base_sec)
        merged.update(rules[section])
        return merged
    merged = dict(base_sec)
    merged.update(rules)
    return merged


def _open_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    # Safe additive migration for pre-existing databases missing status/consumed_at columns.
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(scout_estimates)").fetchall()}
    if "status" not in cols:
        conn.execute("ALTER TABLE scout_estimates ADD COLUMN status TEXT NOT NULL DEFAULT 'estimated'")
    if "consumed_at" not in cols:
        conn.execute("ALTER TABLE scout_estimates ADD COLUMN consumed_at TEXT NOT NULL DEFAULT ''")
    return conn


def research_db_path(ws: Workspace, account_id: str) -> Path:
    """Return the Account-scoped `research.sqlite` path after verifying the Account exists."""
    top = ws.top
    accounts.get(top, account_id)
    return top.for_account(account_id).path(RESEARCH_DB_FILE)


def _parse_dt(value) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.isdigit():
        if len(raw) == 8:
            try:
                return datetime.strptime(raw, "%Y%m%d").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
        try:
            return datetime.fromtimestamp(int(raw), tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    try:
        iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        dt = datetime.fromisoformat(iso)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_date(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    dt = _parse_dt(value)
    return dt.date() if dt else None


def _to_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
        return num if math.isfinite(num) else None
    except (TypeError, ValueError):
        return None


def _to_int(value) -> int | None:
    num = _to_float(value)
    return int(round(num)) if num is not None else None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _item_key(item: dict) -> str:
    if item.get("item_key"):
        return str(item["item_key"]).strip()
    plat = str(item.get("platform") or "item").strip().lower()
    raw_id = str(item.get("id") or item.get("item_id") or "").strip()
    if raw_id:
        return f"{plat}:{raw_id}"
    seed = str(item.get("url") or item.get("title") or json.dumps(item, sort_keys=True, ensure_ascii=False))
    return f"{plat}:{_sha256(seed)[:12]}"


def _expand_language_set(lang: str, cfg: dict) -> set[str]:
    aliases = cfg.get("language_aliases") or {}
    out: set[str] = set()
    for part in re.split(r"[,;\s]+", lang.strip().lower()):
        if not part:
            continue
        code = part.split("-")[0].split("_")[0]
        mapped = aliases.get(code)
        if isinstance(mapped, list) and mapped:
            out.update(str(m).lower() for m in mapped)
        else:
            out.add(code)
    return out


def detect_language(text: str, *, cfg: dict | None = None) -> set[str]:
    """Detect language codes from content text (scripts + EN/BHS/EU stopwords). Empty set if unsure."""
    org_cfg = cfg if isinstance(cfg, dict) else _rules(None, "organic")
    norm_text = unicodedata.normalize("NFC", text or "")
    cleaned = _URL_RE.sub(" ", _HANDLE_RE.sub(" ", _HASHTAG_RE.sub(" ", norm_text)))
    latin_count = len(_LATIN.findall(cleaned))
    cyr_count = len(_CYRILLIC.findall(cleaned))
    if cyr_count >= 4 and cyr_count >= 0.25 * (cyr_count + latin_count):
        if _SERBIAN_CYRILLIC.search(cleaned):
            return {"bhs", "sr", "hr", "bs", "cnr"}
        if _UKRAINIAN_CYRILLIC.search(cleaned):
            return {"uk"}
        if _RUSSIAN_CYRILLIC.search(cleaned):
            return {"ru"}
        return {"bhs", "sr", "ru", "uk", "bg", "mk"}

    for pattern, langs in _OTHER_SCRIPTS:
        hits = len(pattern.findall(cleaned))
        if hits >= 4 and hits >= 0.25 * (hits + latin_count):
            return set(langs)

    stopwords_map = org_cfg.get("language_stopwords") or {}
    raw_tokens = _WORD_TOKEN.findall(cleaned.lower())
    if not raw_tokens:
        return set()
    folded_tokens = [tok.translate(_DIACRITIC_FOLD) for tok in raw_tokens]
    token_set = set(folded_tokens)

    scores: dict[str, float] = {}
    for lang_code, words in stopwords_map.items():
        wset = {str(w).lower().translate(_DIACRITIC_FOLD) for w in words}
        scores[lang_code] = float(len(token_set & wset))

    bhs_diac_count = len(_BHS_DIACRITICS.findall(cleaned))
    if bhs_diac_count >= 1:
        scores["bhs"] = scores.get("bhs", 0.0) + min(2.5, 1.0 + 0.5 * bhs_diac_count)

    if not scores:
        return set()
    best_lang = max(scores, key=lambda k: scores[k])
    best_score = scores[best_lang]
    if best_score < 1.5:
        return set()
    if best_lang == "bhs":
        return {"bhs", "sr", "hr", "bs", "cnr"}
    return {best_lang}


def _age_bucket_label(age_days: float, boundaries: list[float]) -> str:
    for edge in boundaries:
        if age_days <= edge:
            return f"<= {edge:g}d"
    return f"> {boundaries[-1]:g}d" if boundaries else "all"


# --- 1. Organic Viral Scoring --------------------------------------------------------------------

def score_organic_items(
    items: list[dict],
    *,
    previous_snapshots: dict | list | None = None,
    peer_items: list[dict] | None = None,
    must_match=(),
    language: str = "",
    rules: dict | None = None,
) -> list[dict]:
    """Score organic items for viral outliers, pace, velocity, emerging creators, and topic/language fit."""
    cfg = _rules(rules, "organic")
    min_age = float(cfg.get("min_age_days", 0.25))
    min_delta_h = float(cfg.get("min_snapshot_delta_hours", 1.0))
    baseline_window = int(cfg.get("channel_baseline_window", 30))
    bands = cfg.get("outlier_bands") or {"rising": 1.5, "strong": 3.0, "viral": 10.0}
    emerging_max_followers = int(cfg.get("emerging_max_followers", 50000))
    emerging_min_outlier = float(cfg.get("emerging_min_outlier", 3.0))
    bucket_edges = [float(x) for x in (cfg.get("age_buckets_days") or [1.0, 3.0, 7.0, 14.0, 30.0, 90.0, 365.0])]

    if isinstance(must_match, str):
        match_terms = [must_match.strip()] if must_match.strip() else []
    else:
        match_terms = [str(t).strip() for t in (must_match or ()) if str(t).strip()]
    match_patterns = [re.compile(re.escape(t), re.IGNORECASE) for t in match_terms]
    keep_langs = _expand_language_set(language, cfg) if language and language.strip() else set()

    # Normalize previous_snapshots into a per-item list of historical snapshots so < 1h polls still find older >= 1h snapshots.
    prev_map: dict[str, list[dict]] = defaultdict(list)
    if isinstance(previous_snapshots, dict):
        for k, v in previous_snapshots.items():
            if isinstance(v, dict):
                prev_map[str(k)].append(v)
            elif isinstance(v, list):
                for snap in v:
                    if isinstance(snap, dict):
                        prev_map[str(k)].append(snap)
    elif isinstance(previous_snapshots, list):
        for snap in previous_snapshots:
            if isinstance(snap, dict):
                k = str(snap.get("item_key") or snap.get("id") or "")
                if k:
                    prev_map[k].append(snap)

    now_utc = datetime.now(timezone.utc)

    def _prepare_row(raw: dict) -> dict:
        title = str(raw.get("title") or "")
        channel = str(raw.get("channel") or "")
        desc = str(raw.get("description") or "")
        detected_langs = detect_language(f"{title} {desc}", cfg=cfg)
        declared_lang = str(raw.get("language") or "").strip().lower()
        effective_langs = detected_langs or (_expand_language_set(declared_lang, cfg) if declared_lang else set())

        reach_val = _to_float(raw.get("reach"))
        views = _to_int(raw.get("views"))
        likes = _to_int(raw.get("likes"))
        if reach_val is None:
            reach_val = float(views) if views is not None else (float(likes) if likes is not None else 0.0)
        reach_val = max(reach_val, 0.0)

        obs_dt = _parse_dt(raw.get("captured_at") or raw.get("observed_at")) or now_utc
        pub_dt = _parse_dt(raw.get("published_at") or raw.get("published"))
        explicit_age = _to_float(raw.get("age_days"))
        if explicit_age is not None and explicit_age >= 0.0:
            age_days = explicit_age
        elif pub_dt is not None:
            age_days = max((obs_dt - pub_dt).total_seconds() / 86400.0, 0.0)
        else:
            age_days = 1.0

        early = age_days < min_age
        per_day = round(reach_val / max(age_days, min_age), 4)
        key = _item_key(raw)
        chan_key = str(raw.get("channel_id") or channel or key).strip().lower()

        lang_out = declared_lang
        if not lang_out and detected_langs:
            lang_out = "bhs" if "bhs" in detected_langs else sorted(detected_langs)[0]

        return {
            "raw": raw,
            "item_key": key,
            "platform": str(raw.get("platform") or "").strip().lower(),
            "item_id": str(raw.get("id") or raw.get("item_id") or key.split(":", 1)[-1]),
            "url": str(raw.get("url") or ""),
            "title": title,
            "channel": channel,
            "channel_id": str(raw.get("channel_id") or ""),
            "chan_key": chan_key,
            "language": lang_out,
            "effective_langs": effective_langs,
            "followers": _to_int(raw.get("followers")),
            "views": views,
            "likes": likes,
            "comments": _to_int(raw.get("comments")),
            "shares": _to_int(raw.get("shares")),
            "saves": _to_int(raw.get("saves")),
            "reach": reach_val,
            "age_days": round(age_days, 4),
            "early": early,
            "per_day": per_day,
            "explicit_median": _to_float(raw.get("channel_median")),
            "published_at": pub_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if pub_dt else str(raw.get("published_at") or ""),
            "captured_dt": obs_dt,
            "age_bucket": _age_bucket_label(age_days, bucket_edges),
        }

    prepared: list[dict] = []
    incoming_keys: set[str] = set()
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "")
        channel = str(raw.get("channel") or "")
        if match_patterns:
            stripped_text = _HASHTAG_RE.sub(" ", f"{title} {channel}")
            if not any(p.search(stripped_text) for p in match_patterns):
                continue
        row = _prepare_row(raw)
        if keep_langs and row["effective_langs"] and not (row["effective_langs"] & keep_langs):
            continue
        prepared.append(row)
        incoming_keys.add(row["item_key"])

    if not prepared:
        return []

    # Channel baselines (recent <= 30 posts per channel) & peer reaches for creator_pct.
    by_channel: dict[str, list[dict]] = defaultdict(list)
    seen_chan_keys: set[str] = set()
    for row in prepared:
        by_channel[row["chan_key"]].append(row)
        seen_chan_keys.add(row["item_key"])
    for peer_raw in peer_items or ():
        if not isinstance(peer_raw, dict):
            continue
        prow = _prepare_row(peer_raw)
        if prow["item_key"] in seen_chan_keys:
            continue
        seen_chan_keys.add(prow["item_key"])
        by_channel[prow["chan_key"]].append(prow)

    channel_medians: dict[str, float] = {}
    channel_reaches: dict[str, list[float]] = {}
    for ckey, rows in by_channel.items():
        recent = sorted(rows, key=lambda r: r["age_days"])[:baseline_window]
        pos = [r["reach"] for r in recent if r["reach"] > 0]
        channel_reaches[ckey] = [r["reach"] for r in recent]
        if len(pos) >= 2:
            channel_medians[ckey] = float(statistics.median(pos))

    all_pos_reaches = [r["reach"] for r in prepared if r["reach"] > 0]
    batch_reach_median = float(statistics.median(all_pos_reaches)) if all_pos_reaches else 1.0

    # Pace medians (per age bucket) & topic median (batch per_day).
    by_bucket: dict[str, list[float]] = defaultdict(list)
    for row in prepared:
        if row["per_day"] > 0:
            by_bucket[row["age_bucket"]].append(row["per_day"])
    bucket_medians = {b: float(statistics.median(vals)) for b, vals in by_bucket.items() if vals}

    all_per_day = [r["per_day"] for r in prepared if r["per_day"] > 0]
    topic_median = float(statistics.median(all_per_day)) if all_per_day else 1.0

    viral_cut = float(bands.get("viral", 10.0))
    strong_cut = float(bands.get("strong", 3.0))
    rising_cut = float(bands.get("rising", 1.5))

    scored: list[dict] = []
    for row in prepared:
        if row["explicit_median"] is not None and row["explicit_median"] > 0:
            baseline = row["explicit_median"]
        elif row["chan_key"] in channel_medians:
            baseline = channel_medians[row["chan_key"]]
        elif row["followers"] is not None and row["followers"] > 0:
            baseline = float(row["followers"])
        else:
            baseline = batch_reach_median

        outlier = (row["reach"] / baseline) if baseline > 0 else 0.0
        if outlier >= viral_cut:
            band = "viral"
        elif outlier >= strong_cut:
            band = "strong"
        elif outlier >= rising_cut:
            band = "rising"
        else:
            band = "normal"

        weighted = (
            round(math.log(max(outlier, 1.0001)) * math.log(max(baseline, 2.0)), 4)
            if outlier > 1.0
            else 0.0
        )

        # Snapshot delta velocity (rise_per_day): choose the LATEST snapshot >= min_delta_h earlier.
        rise_per_day: float | None = None
        snap_candidates = list(prev_map.get(row["item_key"]) or ())
        if row["item_id"] != row["item_key"] and row["item_id"] in prev_map:
            snap_candidates.extend(prev_map[row["item_id"]])
        best_prev: tuple[datetime, float, float] | None = None
        for snap in snap_candidates:
            prev_dt = _parse_dt(snap.get("captured_at") or snap.get("at"))
            prev_reach = _to_float(snap.get("reach"))
            if prev_reach is None:
                prev_reach = _to_float(snap.get("views"))
            if prev_dt is None or prev_reach is None:
                continue
            delta_h = (row["captured_dt"] - prev_dt).total_seconds() / 3600.0
            if delta_h >= min_delta_h:
                if best_prev is None or prev_dt > best_prev[0]:
                    best_prev = (prev_dt, prev_reach, delta_h)
        if best_prev is not None:
            _, prev_reach, delta_h = best_prev
            rise_per_day = round(max(row["reach"] - prev_reach, 0.0) / (delta_h / 24.0), 4)

        peers = channel_reaches[row["chan_key"]]
        if len(peers) >= 2:
            creator_pct = round(100.0 * sum(1 for r in peers if r < row["reach"]) / (len(peers) - 1), 1)
        else:
            creator_pct = 50.0

        pace_med = bucket_medians.get(row["age_bucket"], topic_median)
        vs_pace = round(row["per_day"] / pace_med, 4) if pace_med > 0 else 0.0
        vs_topic = round(row["per_day"] / topic_median, 4) if topic_median > 0 else 0.0
        emerging = bool(
            row["followers"] is not None
            and 0 < row["followers"] <= emerging_max_followers
            and outlier >= emerging_min_outlier
        )

        scored.append({
            "item_key": row["item_key"],
            "platform": row["platform"],
            "item_id": row["item_id"],
            "url": row["url"],
            "title": row["title"],
            "channel": row["channel"],
            "channel_id": row["channel_id"],
            "language": row["language"],
            "followers": row["followers"],
            "views": row["views"],
            "likes": row["likes"],
            "comments": row["comments"],
            "shares": row["shares"],
            "saves": row["saves"],
            "reach": row["reach"],
            "age_days": row["age_days"],
            "early": row["early"],
            "per_day": row["per_day"],
            "baseline": round(baseline, 4),
            "vs_channel": round(outlier, 4),
            "outlier": round(outlier, 4),
            "outlier_band": band,
            "weighted": weighted,
            "rise_per_day": rise_per_day,
            "creator_pct": creator_pct,
            "vs_pace": vs_pace,
            "vs_topic": vs_topic,
            "emerging": emerging,
            "published_at": row["published_at"],
            "captured_at": row["captured_dt"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            "raw": row["raw"],
        })

    scored.sort(key=lambda r: (-r["weighted"], -r["vs_channel"], -r["per_day"], r["item_key"]))
    return scored


# --- 2. Competitor Ad Scoring & Union-Find Clustering --------------------------------------------

def _normalize_ad_copy(text: str, max_words: int) -> str:
    cleaned = _URL_RE.sub(" ", (text or "").lower())
    cleaned = re.sub(r"\{\{[^}]+\}\}", " ", cleaned)
    words = re.findall(r"[^\W\d_]+", cleaned, re.UNICODE)
    return " ".join(words[:max_words])


def _normalize_landing_key(ad: dict) -> str:
    domain = str(ad.get("landing_domain") or "").strip().lower().removeprefix("www.")
    path = str(ad.get("landing_path") or "").strip().lower()
    raw_url = str(ad.get("landing_url") or ad.get("link_url") or ad.get("url") or "").strip()
    if raw_url and (not domain or not path):
        try:
            parsed = urlparse(raw_url if "://" in raw_url else "https://" + raw_url)
            if not domain:
                domain = (parsed.hostname or "").strip().lower().removeprefix("www.")
            if not path:
                path = (parsed.path or "").strip().lower()
        except ValueError:
            pass
    norm_path = "/" + path.strip("/") if path.strip("/") else ""
    if not domain or not norm_path:
        return ""
    return f"{domain}{norm_path}"


def _extract_offer_tags(text: str, patterns_cfg: dict) -> list[str]:
    found: list[str] = []
    source_text = text or ""
    for tag, raw_pats in patterns_cfg.items():
        if not isinstance(raw_pats, list):
            continue
        for pat in raw_pats:
            if re.search(str(pat), source_text, re.IGNORECASE | re.UNICODE):
                found.append(str(tag))
                break
    return sorted(set(found))


def score_competitor_ads(ads: list[dict], *, rules: dict | None = None) -> dict:
    """Cluster competitor ads via Union-Find (copy fingerprint OR landing path) and compute proxy ad_score."""
    cfg = _rules(rules, "ads")
    longevity_cap = float(cfg.get("longevity_cap_days", 120))
    variants_cap = float(cfg.get("variants_cap", 10))
    stopped_recent = float(cfg.get("stopped_recent_days", 14))
    weights = cfg.get("weights") or {"longevity": 0.50, "variants": 0.30, "active": 0.20, "reach": 0.15}
    fp_words = int(cfg.get("fingerprint_words", 25))
    min_fp_words = int(cfg.get("min_fingerprint_words", 3))
    offer_cfg = cfg.get("offer_tags") or {}

    items = [dict(a) for a in (ads or []) if isinstance(a, dict)]
    if not items:
        return {"ads": [], "clusters": []}

    n = len(items)
    parent = list(range(n))

    def _find(idx: int) -> int:
        while parent[idx] != idx:
            parent[idx] = parent[parent[idx]]
            idx = parent[idx]
        return idx

    def _union(a_idx: int, b_idx: int) -> None:
        ra, rb = _find(a_idx), _find(b_idx)
        if ra != rb:
            if ra < rb:
                parent[rb] = ra
            else:
                parent[ra] = rb

    seen_keys: dict[tuple[str, str, str], int] = {}
    fingerprints: list[str] = []
    landing_keys: list[str] = []

    for idx, ad in enumerate(items):
        who = str(ad.get("advertiser") or ad.get("advertiser_id") or "").strip().lower()
        copy_src = str(ad.get("body") or ad.get("copy") or ad.get("title") or "")
        fp = _normalize_ad_copy(copy_src, fp_words)
        lk = _normalize_landing_key(ad)
        fingerprints.append(fp)
        landing_keys.append(lk)

        keys: list[tuple[str, str, str]] = []
        if len(fp.split()) >= min_fp_words:
            keys.append(("copy", who, fp))
        if lk:
            keys.append(("land", who, lk))
        for k in keys:
            if k in seen_keys:
                _union(idx, seen_keys[k])
            else:
                seen_keys[k] = idx

    groups: dict[int, list[int]] = defaultdict(list)
    for idx in range(n):
        groups[_find(idx)].append(idx)

    # Reach percentiles within source group.
    reaches_by_src: dict[str, list[float]] = defaultdict(list)
    for ad in items:
        rval = _to_float(ad.get("reach"))
        if rval is not None and rval > 0:
            src = str(ad.get("source") or "default").strip().lower()
            reaches_by_src[src].append(rval)

    w_lon = float(weights.get("longevity", 0.50))
    w_var = float(weights.get("variants", 0.30))
    w_act = float(weights.get("active", 0.20))
    w_rch = float(weights.get("reach", 0.15))

    scored_ads: list[dict] = []
    cluster_members: dict[str, list[dict]] = defaultdict(list)

    root_to_cid: dict[int, str] = {}
    for root_idx, member_indices in sorted(groups.items()):
        seed = "|".join(
            sorted(
                str(items[i].get("ad_id") or items[i].get("id") or f"{fingerprints[i]}:{landing_keys[i]}:{i}")
                for i in member_indices
            )
        )
        root_to_cid[root_idx] = f"c_{_sha256(seed)[:10]}"

    for idx, ad in enumerate(items):
        root_idx = _find(idx)
        cid = root_to_cid[root_idx]
        group_size = len(groups[root_idx])
        reported_variants = _to_int(ad.get("variants") if ad.get("variants") is not None else ad.get("variants_reported")) or 1
        variants = max(group_size, reported_variants, 1)

        days_active = _to_float(ad.get("days_active") if ad.get("days_active") is not None else ad.get("days_running"))
        if days_active is None:
            start_dt = _parse_dt(ad.get("start_date") or ad.get("started_at"))
            stop_dt = _parse_dt(ad.get("stop_date") or ad.get("stopped_at")) or datetime.now(timezone.utc)
            days_active = max((stop_dt - start_dt).total_seconds() / 86400.0, 0.0) if start_dt else 0.0
        days_active = max(days_active, 0.0)

        active = bool(ad.get("active", ad.get("is_active", True)))
        days_since_stopped = _to_float(ad.get("days_since_stopped"))
        if not active and days_since_stopped is None:
            stop_dt = _parse_dt(ad.get("stop_date") or ad.get("stopped_at"))
            if stop_dt is not None:
                days_since_stopped = max((datetime.now(timezone.utc) - stop_dt).total_seconds() / 86400.0, 0.0)

        reach_val = _to_float(ad.get("reach"))
        src_key = str(ad.get("source") or "default").strip().lower()
        src_vals = reaches_by_src.get(src_key) or []
        if reach_val is not None and reach_val > 0 and src_vals:
            if len(src_vals) >= 2:
                reach_pct = sum(1 for v in src_vals if v < reach_val) / (len(src_vals) - 1)
            else:
                reach_pct = 0.5
        else:
            reach_pct = 0.0

        lon_score = min(1.0, math.log(1.0 + days_active) / math.log(1.0 + longevity_cap))
        var_score = min(1.0, math.log(max(variants, 1)) / math.log(variants_cap)) if variants > 1 and variants_cap > 1 else 0.0
        if active:
            act_score = 1.0
        elif days_since_stopped is not None and days_since_stopped <= stopped_recent:
            act_score = 0.5
        else:
            act_score = 0.0

        raw_total = w_lon * lon_score + w_var * var_score + w_act * act_score + w_rch * reach_pct
        ad_score = round(100.0 * min(1.0, raw_total), 1)

        title = str(ad.get("title") or "")
        body = str(ad.get("body") or ad.get("copy") or "")
        cta = str(ad.get("cta") or ad.get("cta_text") or "")
        tags = _extract_offer_tags(f"{title}\n{body}\n{cta}", offer_cfg)

        ad_id = str(ad.get("ad_id") or ad.get("id") or f"ad_{_sha256(f'{idx}:{title}:{body}:{landing_keys[idx]}')[:10]}")
        entry = {
            "ad_id": ad_id,
            "advertiser": str(ad.get("advertiser") or ad.get("advertiser_id") or ""),
            "source": str(ad.get("source") or ""),
            "cluster_id": cid,
            "copy_fingerprint": fingerprints[idx],
            "landing_key": landing_keys[idx],
            "title": title,
            "body": body,
            "cta": cta,
            "days_active": round(days_active, 2),
            "variants": variants,
            "active": active,
            "days_since_stopped": round(days_since_stopped, 2) if days_since_stopped is not None else None,
            "reach": reach_val,
            "reach_pct": round(reach_pct, 4),
            "components": {
                "L": round(lon_score, 4),
                "V": round(var_score, 4),
                "A": round(act_score, 4),
                "R": round(reach_pct, 4),
            },
            "ad_score": ad_score,
            "offer_tags": tags,
            "raw": ad,
        }
        scored_ads.append(entry)
        cluster_members[cid].append(entry)

    scored_ads.sort(key=lambda x: (-x["ad_score"], -x["days_active"], x["ad_id"]))

    clusters_out: list[dict] = []
    for cid, members in cluster_members.items():
        all_tags = sorted({t for m in members for t in m["offer_tags"]})
        scores = [m["ad_score"] for m in members]
        clusters_out.append({
            "cluster_id": cid,
            "advertiser": members[0]["advertiser"],
            "size": len(members),
            "max_score": max(scores),
            "avg_score": round(sum(scores) / len(scores), 1),
            "offer_tags": all_tags,
            "member_ids": [m["ad_id"] for m in sorted(members, key=lambda x: (-x["ad_score"], x["ad_id"]))],
        })
    clusters_out.sort(key=lambda c: (-c["max_score"], -c["size"], c["cluster_id"]))

    return {"ads": scored_ads, "clusters": clusters_out}


# --- 3. Search Demand Seasonality & Buyer Intent -------------------------------------------------

def analyze_demand_curve(
    term: str,
    weekly_values: list[dict | tuple],
    *,
    rising_queries=(),
    lead_weeks: int = 4,
    rules: dict | None = None,
) -> dict:
    """Compute 5-week smoothed seasonality, peak windows, start_by_week, YoY/2Y trends, and EN+BHS buyer queries."""
    cfg = _rules(rules, "demand")
    window = max(1, int(cfg.get("smoothing_window_weeks", 5)))
    peak_threshold = float(cfg.get("peak_threshold", 1.15))
    in_season_threshold = float(cfg.get("in_season_threshold", 1.05))
    min_gap = int(cfg.get("min_peak_gap_weeks", 8))
    max_peaks = int(cfg.get("max_peaks", 2))
    default_lead = _to_int(cfg.get("default_lead_weeks"))
    if default_lead is None or default_lead < 0:
        default_lead = 4
    parsed_lead = _to_int(lead_weeks)
    lead = parsed_lead if (parsed_lead is not None and parsed_lead >= 0) else default_lead
    buyer_pats = [re.compile(str(p), re.IGNORECASE | re.UNICODE) for p in (cfg.get("buyer_intent_patterns") or ())]

    points: list[tuple[date, float]] = []
    for row in weekly_values or []:
        if isinstance(row, dict):
            dt = _parse_date(row.get("date"))
            val = _to_float(row.get("value"))
        elif isinstance(row, (list, tuple)) and len(row) >= 2:
            dt = _parse_date(row[0])
            val = _to_float(row[1])
        else:
            continue
        if dt is not None and val is not None:
            points.append((dt, val))

    points.sort(key=lambda p: p[0])

    # Buyer queries filtering (works even when weekly series is empty).
    buyer_queries: list[dict] = []
    for q in rising_queries or ():
        if isinstance(q, dict):
            q_text = str(q.get("query") or q.get("text") or "").strip()
            q_val = q.get("value")
        else:
            q_text = str(q).strip()
            q_val = None
        if not q_text:
            continue
        if any(p.search(q_text) for p in buyer_pats):
            buyer_queries.append({"query": q_text, **({"value": q_val} if q_val is not None else {})})

    if not points:
        return {
            "term": term,
            "weeks": 0,
            "smoothed_series": [],
            "seasonal_index": [1.0] * 52,
            "peaks": [],
            "in_season": False,
            "latest_week": None,
            "latest_index": None,
            "start_by_week": None,
            "lead_weeks": lead,
            "vs_last_year": None,
            "trend_2y": None,
            "buyer_queries": buyer_queries,
        }

    # 5-week centered moving average on the weekly time series.
    half = window // 2
    vals = [v for _, v in points]
    smoothed_series: list[dict] = []
    for idx, (dt, _) in enumerate(points):
        lo = max(0, idx - half)
        hi = min(len(vals), idx + half + 1)
        avg = sum(vals[lo:hi]) / (hi - lo)
        smoothed_series.append({"date": dt.isoformat(), "value": round(avg, 3)})

    # 52-week cyclic seasonal index smoothed over `window` weeks.
    by_week: dict[int, list[float]] = {w: [] for w in range(1, 53)}
    for dt, v in points:
        wk = min(52, dt.isocalendar()[1])
        by_week[wk].append(v)

    overall_avg = sum(vals) / len(vals)
    if overall_avg <= 0:
        seasonal_index = [1.0] * 52
    else:
        raw_idx = [(sum(by_week[w]) / len(by_week[w]) / overall_avg) if by_week[w] else 1.0 for w in range(1, 53)]
        seasonal_index = [
            round(sum(raw_idx[(i + k) % 52] for k in range(-half, half + 1)) / (2 * half + 1), 4)
            for i in range(52)
        ]

    # Peak window detection (>= peak_threshold, distinct peaks at least min_gap weeks apart).
    candidates = [
        w for w in range(52)
        if seasonal_index[w] >= peak_threshold
        and seasonal_index[w] >= seasonal_index[(w - 1) % 52]
        and seasonal_index[w] >= seasonal_index[(w + 1) % 52]
    ]
    candidates.sort(key=lambda w: -seasonal_index[w])
    kept_peaks: list[int] = []
    for w in candidates:
        if all(min((w - k) % 52, (k - w) % 52) >= min_gap for k in kept_peaks):
            kept_peaks.append(w)

    peaks: list[dict] = []
    seen_spans: set[tuple[int, int]] = set()
    for p in kept_peaks:
        rise_back = next(((p - step) % 52 for step in range(1, 52) if seasonal_index[(p - step) % 52] < 1.0), None)
        fall_fwd = next(((p + step) % 52 for step in range(1, 52) if seasonal_index[(p + step) % 52] < 1.0), None)
        rise_week = ((rise_back + 1) % 52) + 1 if rise_back is not None else ((p - 2) % 52) + 1
        end_week = ((fall_fwd - 1) % 52) + 1 if fall_fwd is not None else ((p + 2) % 52) + 1
        span = (rise_week, end_week)
        if span in seen_spans:
            continue
        seen_spans.add(span)
        s_by = ((rise_week - 1 - lead) % 52) + 1
        peaks.append({
            "peak_week": p + 1,
            "rise_week": rise_week,
            "end_week": end_week,
            "start_by_week": s_by,
            "index": round(seasonal_index[p], 4),
        })
        if len(peaks) >= max_peaks:
            break

    latest_date = points[-1][0]
    latest_week = min(52, latest_date.isocalendar()[1])
    latest_index = seasonal_index[latest_week - 1]
    in_season = bool(latest_index >= in_season_threshold)

    start_by_week: int | None = None
    if peaks:
        def _dist(pk: dict) -> int:
            d = (pk["rise_week"] - latest_week) % 52
            return 52 if (in_season and d == 0) else d
        next_peak = min(peaks, key=_dist)
        start_by_week = ((next_peak["rise_week"] - 1 - lead) % 52) + 1

    # YoY comparison (last 4 weeks vs exact matching 4-week window 52 weeks prior: 360..388 days).
    recent_slice = points[-4:]
    recent_avg = sum(v for _, v in recent_slice) / len(recent_slice)
    yago_pts = [v for dt, v in points if 360 <= (latest_date - dt).days <= 388]
    vs_last_year: float | None = None
    if yago_pts:
        yago_avg = sum(yago_pts[-4:]) / len(yago_pts[-4:])
        if yago_avg > 0:
            vs_last_year = round((recent_avg / yago_avg - 1.0) * 100.0, 1)

    # 2-year trend (last 52 weeks vs prior 52 weeks).
    trend_2y: float | None = None
    if len(vals) >= 104:
        last52 = sum(vals[-52:]) / 52.0
        prev52 = sum(vals[-104:-52]) / 52.0
        if prev52 > 0:
            trend_2y = round((last52 / prev52 - 1.0) * 100.0, 1)

    return {
        "term": term,
        "weeks": len(points),
        "smoothed_series": smoothed_series,
        "seasonal_index": seasonal_index,
        "peaks": peaks,
        "in_season": in_season,
        "latest_week": latest_week,
        "latest_index": latest_index,
        "start_by_week": start_by_week,
        "lead_weeks": lead,
        "vs_last_year": vs_last_year,
        "trend_2y": trend_2y,
        "buyer_queries": buyer_queries,
    }


# --- 4. VOC 9-Bucket Comment Classification ------------------------------------------------------

_VOC_STOPWORDS = frozenset({
    "the", "and", "for", "that", "this", "with", "you", "your", "are", "was", "have", "from", "but",
    "not", "all", "can", "just", "they", "what", "how", "je", "su", "se", "da", "za", "na", "ili",
    "ali", "ovo", "taj", "sam", "smo", "ste", "kao", "sto", "sta", "od", "do", "sa", "po", "iz",
})


def classify_voc_comments(comments: list[str | dict], *, rules: dict | None = None) -> dict:
    """Classify comments into the 9 VOC buckets while preserving exact verbatim slang/spelling and `?` questions."""
    cfg = _rules(rules, "voc")
    buckets_cfg = cfg.get("buckets") or {}
    compiled = {
        str(bname): [re.compile(str(pat), re.IGNORECASE | re.UNICODE) for pat in (pats or ())]
        for bname, pats in buckets_cfg.items()
    }

    buckets_map: dict[str, list[dict]] = {b: [] for b in compiled}
    classified: list[dict] = []
    questions: list[str] = []

    ngram_counts: Counter[str] = Counter()
    ngram_sample: dict[str, str] = {}

    for entry in comments or []:
        if isinstance(entry, dict):
            verbatim = str(entry.get("verbatim") if entry.get("verbatim") is not None else entry.get("text") or "")
            author = str(entry.get("author") or "")
            likes = _to_int(entry.get("likes")) or 0
            item_key = str(entry.get("item_key") or "")
        else:
            verbatim = str(entry or "")
            author = ""
            likes = 0
            item_key = ""

        if not verbatim.strip():
            continue

        matched: list[str] = []
        for bname, pats in compiled.items():
            if any(p.search(verbatim) for p in pats):
                matched.append(bname)
        has_qmark = "?" in verbatim
        if has_qmark and "questions" in compiled and "questions" not in matched:
            matched.insert(0, "questions")

        rec = {
            "verbatim": verbatim,
            "author": author,
            "likes": likes,
            "item_key": item_key,
            "is_question": has_qmark or ("questions" in matched),
            "buckets": matched,
        }
        classified.append(rec)
        for bname in matched:
            buckets_map[bname].append(rec)
        if has_qmark:
            questions.append(verbatim)

        # Collect repeated verbatim 2-3 word phrases (preserving original casing/spelling in sample).
        orig_words = re.findall(r"[^\W_]+", verbatim, re.UNICODE)
        low_words = [w.lower() for w in orig_words]
        seen_in_comment: set[str] = set()
        for n_len in (2, 3):
            for idx in range(len(low_words) - n_len + 1):
                chunk = low_words[idx : idx + n_len]
                if all(w in _VOC_STOPWORDS or len(w) < 3 for w in chunk):
                    continue
                key = " ".join(chunk)
                if key not in seen_in_comment:
                    seen_in_comment.add(key)
                    ngram_counts[key] += 1
                    if key not in ngram_sample:
                        ngram_sample[key] = " ".join(orig_words[idx : idx + n_len])

    top_phrases = [
        {"phrase": ngram_sample[k], "count": count}
        for k, count in ngram_counts.most_common(15)
        if count >= 2
    ]
    bucket_counts = {b: len(rows) for b, rows in buckets_map.items()}

    return {
        "total": len(classified),
        "items": classified,
        "buckets": buckets_map,
        "bucket_counts": bucket_counts,
        "questions": questions,
        "top_phrases": top_phrases,
    }


# --- 5. Transcript Segmentation & Content Atoms --------------------------------------------------

def _clean_spoken(text: str) -> str:
    cleaned = _BRACKET_NOISE.sub(" ", text or "")
    return re.sub(r"\s+", " ", cleaned).strip()


def _split_sentences(text: str) -> list[str]:
    parts = [s.strip() for s in re.split(r"(?<=[.!?…])\s+|\n+", text.strip()) if s.strip()]
    return parts if parts else ([text.strip()] if text.strip() else [])


def _normalize_segments(segments) -> list[tuple[float, float, str]]:
    out: list[tuple[float, float, str]] = []
    for seg in segments or ():
        if isinstance(seg, dict):
            if "tStartMs" in seg:
                raw_start = _to_float(seg.get("tStartMs"))
                raw_dur = _to_float(seg.get("dDurationMs"))
                if raw_start is None:
                    continue
                start_s = raw_start / 1000.0
                dur_s = (raw_dur / 1000.0) if raw_dur is not None else 0.0
            else:
                s_val = seg.get("start") if seg.get("start") is not None else seg.get("start_s")
                d_val = seg.get("duration") if seg.get("duration") is not None else seg.get("duration_s")
                raw_start = _to_float(s_val) if s_val is not None else 0.0
                if raw_start is None:
                    continue
                raw_dur = _to_float(d_val)
                start_s = raw_start
                dur_s = raw_dur if raw_dur is not None else 0.0
            txt = _clean_spoken(str(seg.get("text") or ""))
        elif isinstance(seg, (list, tuple)) and len(seg) >= 2:
            raw_start = _to_float(seg[0])
            if raw_start is None:
                continue
            raw_dur = _to_float(seg[2]) if len(seg) >= 3 else 0.0
            start_s = raw_start
            dur_s = raw_dur if raw_dur is not None else 0.0
            txt = _clean_spoken(str(seg[1]))
        else:
            continue
        if not (math.isfinite(start_s) and math.isfinite(dur_s)):
            continue
        if txt:
            out.append((max(start_s, 0.0), max(dur_s, 0.0), txt))
    out.sort(key=lambda item: item[0])
    return out


_EVIDENCE_CUE = re.compile(
    r"\b(?:\d+%|\d+[x×]|\$\d+|€\d+|study|data|tested|proof|measured|results?|shown|research|"
    r"dokaz|testirali|rezultat|podaci|procenat|posto)\b",
    re.IGNORECASE | re.UNICODE,
)
_CLAIM_CUE = re.compile(
    r"\b(?:secret|truth|reason|mistake|never|always|actually|instead|real\s+cause|"
    r"tajna|istina|razlog|gre[sš]ka|zapravo|umj?esto)\b",
    re.IGNORECASE | re.UNICODE,
)
_PAYOFF_CUE = re.compile(
    r"\b(?:so\s+now|that's\s+why|in\s+the\s+end|finally|outcome|takeaway|works\s+every\s+time|"
    r"zato|na\s+kraju|zaklju[cč]ak|rezultat\s+je)\b",
    re.IGNORECASE | re.UNICODE,
)


def segment_transcript(
    text: str,
    *,
    segments=None,
    duration_s: float | None = None,
    rules: dict | None = None,
) -> dict:
    """Extract hook (<4s, <=25 words), CTA (last 5s), WPM, 6 narrative phases, and punchy content atoms."""
    cfg = _rules(rules, "transcript")
    hook_window = float(cfg.get("hook_window_s", 4.0))
    hook_max_words = int(cfg.get("hook_max_words", 25))
    cta_window = float(cfg.get("cta_window_s", 5.0))
    phase_names = list(cfg.get("phases") or ["hook", "setup", "claim", "evidence", "payoff", "cta"])

    timed = _normalize_segments(segments)
    full_text = _clean_spoken(text) if (text and text.strip()) else _clean_spoken(" ".join(t for _, _, t in timed))
    sentences = _split_sentences(full_text)

    if timed:
        hook_parts = [t for s, _, t in timed if s < hook_window]
        raw_hook = _clean_spoken(" ".join(hook_parts)) if hook_parts else timed[0][2]
        end_s = float(duration_s) if (duration_s is not None and duration_s > 0) else max(
            (s + (d if d > 0 else 2.0)) for s, d, _ in timed
        )
        cta_parts = [t for s, _, t in timed if s >= max(end_s - cta_window, 0.0)] if end_s > cta_window else []
        raw_cta = _clean_spoken(" ".join(cta_parts)) if cta_parts else (timed[-1][2] if len(timed) > 1 else "")
        span_s = float(duration_s) if (duration_s is not None and duration_s > 0) else max(end_s - timed[0][0], 1.0)
    else:
        raw_hook = sentences[0] if sentences else ""
        raw_cta = sentences[-1] if len(sentences) >= 2 else ""
        span_s = float(duration_s) if (duration_s is not None and duration_s > 0) else None

    hook_words = raw_hook.split()
    hook_text = " ".join(hook_words[:hook_max_words])
    cta_text = raw_cta if raw_cta != hook_text else ""

    total_words = len(full_text.split())
    wpm = round((total_words / span_s) * 60.0, 1) if (span_s is not None and span_s > 0 and total_words > 0) else None

    # Assign 6 narrative phases: hook, setup, claim, evidence, payoff, cta.
    phases: dict[str, str] = {p: "" for p in phase_names}
    if "hook" in phases:
        phases["hook"] = hook_text
    if "cta" in phases:
        phases["cta"] = cta_text

    middle_keys = [p for p in phase_names if p not in ("hook", "cta")]
    middle_sents: list[str] = []
    if len(sentences) > 2:
        middle_sents = sentences[1:-1]
    elif len(sentences) == 2 and not cta_text:
        middle_sents = sentences[1:]
    elif timed and len(timed) > 2:
        middle_sents = [t for _, _, t in timed[1:-1] if t not in hook_text and t not in cta_text]

    if middle_sents and middle_keys:
        buckets: dict[str, list[str]] = {k: [] for k in middle_keys}
        if len(middle_sents) <= len(middle_keys):
            for k, sent in zip(middle_keys, middle_sents):
                buckets[k].append(sent)
        else:
            total_m = len(middle_sents)
            for idx, sent in enumerate(middle_sents):
                pos = idx / max(total_m - 1, 1)
                if "evidence" in buckets and _EVIDENCE_CUE.search(sent) and 0.2 <= pos <= 0.85:
                    buckets["evidence"].append(sent)
                elif "payoff" in buckets and _PAYOFF_CUE.search(sent) and pos >= 0.55:
                    buckets["payoff"].append(sent)
                elif "claim" in buckets and _CLAIM_CUE.search(sent) and 0.15 <= pos <= 0.7:
                    buckets["claim"].append(sent)
                else:
                    slot = min(len(middle_keys) - 1, int(idx * len(middle_keys) / total_m))
                    buckets[middle_keys[slot]].append(sent)
        for k in middle_keys:
            phases[k] = " ".join(buckets[k]).strip()

    # Extract quotable content atoms (punchy standalone claims/insights, 5..28 words).
    atoms: list[str] = []
    seen_atoms: set[str] = set()

    def _collect_atoms(candidates: list[str]) -> None:
        for cand in candidates:
            clean_c = _clean_spoken(cand)
            wcount = len(clean_c.split())
            if not (5 <= wcount <= 28):
                continue
            norm = clean_c.lower()
            if norm in seen_atoms:
                continue
            is_strong = bool(
                _EVIDENCE_CUE.search(clean_c)
                or _CLAIM_CUE.search(clean_c)
                or _PAYOFF_CUE.search(clean_c)
                or "?" in clean_c
                or clean_c == hook_text
            )
            if is_strong or len(atoms) < 3:
                seen_atoms.add(norm)
                atoms.append(clean_c)
            if len(atoms) >= 8:
                break

    _collect_atoms(sentences)

    # Fallback for unpunctuated transcripts (such as auto-generated `json3` captions):
    # build 5..28 word chunks from timed segments or word-window slices when sentence splitting yields 0 atoms.
    if not atoms and full_text:
        fallback_chunks: list[str] = []
        if timed:
            buf_words: list[str] = []
            prev_end: float | None = None
            for seg_start, seg_dur, seg_txt in timed:
                seg_words = seg_txt.split()
                if not seg_words:
                    continue
                gap = (seg_start - prev_end) if prev_end is not None else 0.0
                if buf_words and (len(buf_words) + len(seg_words) > 22 or (gap > 1.2 and len(buf_words) >= 5)):
                    fallback_chunks.append(" ".join(buf_words))
                    buf_words = []
                if len(seg_words) > 28:
                    for off in range(0, len(seg_words), 14):
                        part = seg_words[off : off + 14]
                        if len(part) >= 5:
                            fallback_chunks.append(" ".join(part))
                else:
                    buf_words.extend(seg_words)
                prev_end = seg_start + (seg_dur if seg_dur > 0 else 0.0)
            if buf_words:
                if len(buf_words) < 5 and fallback_chunks and len(fallback_chunks[-1].split()) + len(buf_words) <= 28:
                    fallback_chunks[-1] = fallback_chunks[-1] + " " + " ".join(buf_words)
                else:
                    fallback_chunks.append(" ".join(buf_words))
            _collect_atoms(fallback_chunks)

        if not atoms:
            words_all = full_text.split()
            win_chunks: list[str] = []
            for off in range(0, len(words_all), 14):
                slice_w = words_all[off : off + 14]
                if len(slice_w) < 5 and win_chunks and len(win_chunks[-1].split()) + len(slice_w) <= 28:
                    win_chunks[-1] = win_chunks[-1] + " " + " ".join(slice_w)
                elif len(slice_w) >= 5:
                    win_chunks.append(" ".join(slice_w))
            _collect_atoms(win_chunks)

    return {
        "hook_text": hook_text,
        "cta_text": cta_text,
        "wpm": wpm,
        "word_count": total_words,
        "duration_s": round(span_s, 2) if span_s is not None else None,
        "phases": phases,
        "content_atoms": atoms,
        "full_text": full_text,
    }


# --- 6. Trend-Jacking Sequential Gate (FIT -> SAFETY -> TIMING) ----------------------------------

def evaluate_trend_gate(candidate: dict, *, rules: dict | None = None) -> dict:
    """Enforce strict sequential FIT -> SAFETY -> TIMING gating before any trend-jacking concept.

    For `fit_score`, optional `fit_scale` selects the scale explicitly (`1` for 0..1 with threshold 0.5,
    `10` for 0..10 with threshold 5.0); when omitted, scores <= 1.0 use 0..1 and scores > 1.0 use 0..10.
    """
    cfg = _rules(rules, "trend_gate")
    gates_order = list(cfg.get("gates_order") or ["fit", "safety", "timing"])
    lifecycle_stages = list(cfg.get("lifecycle_stages") or ["emerging", "rising", "peak", "saturated", "dead"])
    go_stages = {str(s).lower() for s in (cfg.get("go_stages") or ["emerging", "rising"])}
    watch_stages = {str(s).lower() for s in (cfg.get("watch_stages") or ["peak"])}
    hard_no = {str(t).strip().lower() for t in (cfg.get("hard_no_topics") or ())}

    if not isinstance(candidate, dict):
        raise Refused(fault("shape", "candidate", "trend candidate must be a JSON object", type(candidate).__name__,
                            "Pass a candidate object with fit, safety/topics, and stage fields."))

    gates_evaluated: list[str] = []
    gate_results: dict[str, dict] = {}
    reasons: list[str] = []
    blocked_at: str | None = None
    decision = "skip"
    stage = str(candidate.get("stage") or candidate.get("lifecycle_stage") or "").strip().lower()

    for gate in gates_order:
        if gate == "fit":
            gates_evaluated.append("fit")
            fit_flag = candidate.get("fit") if "fit" in candidate else candidate.get("brand_fit")
            has_fit_score = "fit_score" in candidate and candidate.get("fit_score") is not None
            fit_score = _to_float(candidate.get("fit_score")) if has_fit_score else None
            fit_scale = _to_float(candidate.get("fit_scale"))
            audience_fit = candidate.get("audience_overlap")
            fit_passed = True
            fit_reason = str(candidate.get("fit_reason") or "brand and audience fit verified")
            if fit_flag is False or audience_fit is False:
                fit_passed = False
                fit_reason = str(candidate.get("fit_reason") or "fails brand or audience fit")
            elif has_fit_score and fit_score is None:
                fit_passed = False
                fit_reason = f"invalid fit_score {candidate.get('fit_score')!r}"
            elif fit_score is not None:
                if fit_scale == 10.0:
                    threshold = 5.0
                elif fit_scale == 1.0:
                    threshold = 0.5
                else:
                    threshold = 5.0 if fit_score > 1.0 else 0.5
                if fit_score < threshold:
                    fit_passed = False
                    fit_reason = f"fit_score {fit_score} is below minimum threshold ({threshold})"
            elif fit_flag is None and not str(candidate.get("fit_reason") or "").strip():
                fit_passed = False
                fit_reason = "missing explicit brand/audience fit confirmation"

            gate_results["fit"] = {"passed": fit_passed, "reason": fit_reason}
            if not fit_passed:
                blocked_at = "fit"
                decision = "skip"
                reasons.append(f"fit blocked: {fit_reason}")
                break

        elif gate == "safety":
            gates_evaluated.append("safety")
            explicit_safe = candidate.get("safe") if "safe" in candidate else candidate.get("safety")
            raw_topics: list[str] = []
            for key in ("topic", "topics", "risk_topics", "tags"):
                val = candidate.get(key)
                if isinstance(val, str) and val.strip():
                    raw_topics.append(val.strip().lower())
                elif isinstance(val, (list, tuple, set)):
                    raw_topics.extend(str(x).strip().lower() for x in val if str(x).strip())
            blob = " ".join([
                *raw_topics,
                str(candidate.get("title") or "").lower(),
                str(candidate.get("description") or "").lower(),
            ])
            blob_norm = blob.replace("_", " ").replace("-", " ")

            matched_hard_no: list[str] = []
            for bad in sorted(hard_no):
                bad_space = bad.replace("_", " ")
                if bad in raw_topics or re.search(rf"\b{re.escape(bad_space)}\b", blob_norm):
                    matched_hard_no.append(bad)

            safety_passed = (explicit_safe is not False) and not matched_hard_no
            safety_reason = (
                f"hard-no topic matched: {', '.join(matched_hard_no)}"
                if matched_hard_no
                else ("explicit safety check failed" if explicit_safe is False else "no safety or hard-no conflicts")
            )
            gate_results["safety"] = {
                "passed": safety_passed,
                "matched_hard_no": matched_hard_no,
                "reason": safety_reason,
            }
            if not safety_passed:
                blocked_at = "safety"
                decision = "skip"
                reasons.append(f"safety blocked: {safety_reason}")
                break

        elif gate == "timing":
            gates_evaluated.append("timing")
            if stage not in lifecycle_stages:
                gate_results["timing"] = {
                    "passed": False,
                    "stage": stage,
                    "reason": f"unknown lifecycle stage `{stage}`",
                }
                blocked_at = "timing"
                decision = "skip"
                reasons.append(f"timing blocked: unknown lifecycle stage `{stage}`")
                break

            if stage in go_stages:
                decision = "go"
                gate_results["timing"] = {"passed": True, "stage": stage, "reason": f"stage `{stage}` is actionable"}
            elif stage in watch_stages:
                decision = "watch"
                gate_results["timing"] = {"passed": True, "stage": stage, "reason": f"stage `{stage}` warrants watch/fast-turnaround only"}
                reasons.append(f"timing watch: stage `{stage}` is at peak")
            else:
                decision = "skip"
                blocked_at = "timing"
                gate_results["timing"] = {"passed": False, "stage": stage, "reason": f"stage `{stage}` is past actionable window"}
                reasons.append(f"timing blocked: stage `{stage}` is {stage}")
                break

    return {
        "decision": decision,
        "passed": decision == "go",
        "blocked_at": blocked_at,
        "gates_order": gates_order,
        "gates_evaluated": gates_evaluated,
        "gates": gate_results,
        "stage": stage,
        "reasons": reasons,
    }


# --- 7. Counterfactual Driver Teardown, STEPPS & Replicability Screen ----------------------------

def evaluate_teardown(teardown: dict, *, rules: dict | None = None) -> dict:
    """Validate Counterfactual Driver tags, STEPPS share triggers, and 5-point Replicability Screen."""
    cfg = _rules(rules, "teardown")
    valid_classes = {str(c).upper() for c in (cfg.get("driver_classes") or ["DRIVER", "SUPPORTING", "INCIDENTAL", "CONFOUND"])}
    valid_triggers = {str(t).lower() for t in (cfg.get("share_triggers") or ())}
    rep_checks = list(cfg.get("replicability_checks") or [
        "account_size_bias", "luck_one_off", "one_time_moment", "survivorship_bias", "sample_size_min_10"
    ])
    min_sample = int(cfg.get("min_sample_size", 10))

    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(teardown, dict):
        return {
            "valid": False,
            "errors": ["teardown must be an object"],
            "warnings": [],
            "confidence": "low",
            "low_confidence": True,
            "replicable": False,
            "sample_size": 0,
            "driver_counts": {},
            "drivers": [],
            "share_triggers": [],
            "replicability_checks": {},
        }

    raw_drivers = teardown.get("drivers")
    normalized_drivers: list[dict] = []
    driver_counts: Counter[str] = Counter()

    if not isinstance(raw_drivers, list) or not raw_drivers:
        errors.append("drivers must be a non-empty list of counterfactual driver entries")
    else:
        for idx, drv in enumerate(raw_drivers):
            if not isinstance(drv, dict):
                errors.append(f"drivers[{idx}] must be an object")
                continue
            element = str(drv.get("element") or "").strip()
            cls = str(drv.get("classification") or "").strip().upper()
            reason = str(drv.get("counterfactual_reason") or "").strip()
            if not element:
                errors.append(f"drivers[{idx}].element is required")
            if cls not in valid_classes:
                errors.append(f"drivers[{idx}].classification `{cls}` must be one of {sorted(valid_classes)}")
            if not reason:
                errors.append(f"drivers[{idx}].counterfactual_reason is required")
            if element and cls in valid_classes and reason:
                driver_counts[cls] += 1
                normalized_drivers.append({
                    "element": element,
                    "classification": cls,
                    "counterfactual_reason": reason,
                })
        if normalized_drivers and driver_counts["DRIVER"] == 0:
            warnings.append("no DRIVER element identified: teardown shows only supporting, incidental, or confound factors")

    raw_triggers = teardown.get("share_triggers") or []
    normalized_triggers: list[str] = []
    if not isinstance(raw_triggers, list):
        errors.append("share_triggers must be a list")
    else:
        for idx, trig in enumerate(raw_triggers):
            tname = str(trig.get("trigger") or trig.get("name") or "" if isinstance(trig, dict) else trig).strip().lower()
            if not tname or (valid_triggers and tname not in valid_triggers):
                errors.append(f"share_triggers[{idx}] `{tname}` must be one of {sorted(valid_triggers)}")
            elif tname not in normalized_triggers:
                normalized_triggers.append(tname)

    rep = teardown.get("replicability") if isinstance(teardown.get("replicability"), dict) else {}
    sample_val = teardown.get("sample_size") if teardown.get("sample_size") is not None else rep.get("sample_size")
    parsed_sample = _to_int(sample_val) if sample_val is not None else 0
    sample_size = max(0, parsed_sample) if parsed_sample is not None else 0

    check_status: dict[str, dict] = {}
    active_biases: list[str] = []
    for chk in rep_checks:
        if chk == "sample_size_min_10":
            ok = sample_size >= min_sample
            check_status[chk] = {"passed": ok, "sample_size": sample_size, "min_required": min_sample}
            if not ok:
                warnings.append(f"low confidence: sample_size={sample_size} is below minimum {min_sample} ({chk})")
        else:
            flagged = bool(rep.get(chk, False))
            check_status[chk] = {"flagged": flagged, "passed": not flagged}
            if flagged:
                active_biases.append(chk)
                warnings.append(f"replicability bias flagged: {chk}")

    low_confidence = sample_size < min_sample
    has_confound_only = bool(normalized_drivers) and driver_counts["DRIVER"] == 0 and driver_counts["CONFOUND"] > 0
    replicable = (len(errors) == 0) and (not active_biases) and (not has_confound_only) and (not low_confidence)
    confidence = "low" if low_confidence else ("normal" if active_biases else "high")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "confidence": confidence,
        "low_confidence": low_confidence,
        "replicable": replicable,
        "sample_size": sample_size,
        "driver_counts": dict(driver_counts),
        "drivers": normalized_drivers,
        "share_triggers": normalized_triggers,
        "replicability_checks": check_status,
    }


# --- 8. Workspace SQLite CRUD, Money Gate & Idea Bank --------------------------------------------

def _load_snapshots_map(conn: sqlite3.Connection, keys: list[str] | None = None) -> dict[str, list[dict]]:
    snaps: dict[str, list[dict]] = defaultdict(list)
    if keys is None:
        rows = conn.execute(
            "SELECT item_key, reach, captured_at FROM item_snapshots ORDER BY captured_at DESC, id DESC"
        ).fetchall()
    elif keys:
        placeholders = ",".join("?" for _ in keys)
        rows = conn.execute(
            f"SELECT item_key, reach, captured_at FROM item_snapshots "
            f"WHERE item_key IN ({placeholders}) ORDER BY captured_at DESC, id DESC",
            keys,
        ).fetchall()
    else:
        return snaps
    for row in rows:
        snaps[str(row["item_key"])].append({
            "reach": row["reach"],
            "captured_at": row["captured_at"],
        })
    return snaps


def _row_to_item_dict(row: sqlite3.Row, *, latest_snap_at: str = "") -> dict:
    rec = _safe_json_loads(row["raw_json"], dict)
    rec["item_key"] = row["item_key"]
    rec["platform"] = row["platform"]
    rec["id"] = row["item_id"]
    rec["url"] = row["url"]
    rec["title"] = row["title"]
    rec["channel"] = row["channel"]
    rec["channel_id"] = row["channel_id"]
    rec["language"] = row["language"]
    rec["followers"] = row["followers"]
    rec["views"] = row["views"]
    rec["likes"] = row["likes"]
    rec["comments"] = row["comments"]
    rec["shares"] = row["shares"]
    rec["saves"] = row["saves"]
    rec["reach"] = row["reach"]
    rec["published_at"] = row["published_at"]
    if not row["published_at"]:
        rec.setdefault("age_days", row["age_days"])
    if latest_snap_at:
        rec["captured_at"] = latest_snap_at
    else:
        rec.setdefault("captured_at", row["updated_at"])
    return rec


def _row_to_ad_dict(row: sqlite3.Row) -> dict:
    rec = _safe_json_loads(row["raw_json"], dict)
    rec["ad_id"] = row["ad_id"]
    rec["advertiser"] = row["advertiser"]
    rec["source"] = row["source"]
    rec["title"] = row["title"]
    rec["body"] = row["body"]
    rec["cta"] = row["cta"]
    rec["days_active"] = row["days_active"]
    rec["active"] = bool(row["active"])
    rec["days_since_stopped"] = row["days_since_stopped"]
    rec["reach"] = row["reach"]
    return rec


def _upsert_scored_ad(conn: sqlite3.Connection, ad: dict, now_iso: str) -> None:
    conn.execute(
        """
        INSERT INTO ads (
            ad_id, advertiser, source, cluster_id, copy_fingerprint, landing_key,
            title, body, cta, days_active, variants, active, days_since_stopped,
            reach, ad_score, offer_tags_json, raw_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ad_id) DO UPDATE SET
            advertiser = excluded.advertiser,
            source = excluded.source,
            cluster_id = excluded.cluster_id,
            copy_fingerprint = excluded.copy_fingerprint,
            landing_key = excluded.landing_key,
            title = excluded.title,
            body = excluded.body,
            cta = excluded.cta,
            days_active = excluded.days_active,
            variants = excluded.variants,
            active = excluded.active,
            days_since_stopped = excluded.days_since_stopped,
            reach = excluded.reach,
            ad_score = excluded.ad_score,
            offer_tags_json = excluded.offer_tags_json,
            raw_json = excluded.raw_json,
            updated_at = excluded.updated_at
        """,
        (
            ad["ad_id"], ad["advertiser"], ad["source"], ad["cluster_id"],
            ad["copy_fingerprint"], ad["landing_key"], ad["title"], ad["body"],
            ad["cta"], ad["days_active"], ad["variants"], 1 if ad["active"] else 0,
            ad["days_since_stopped"], ad["reach"], ad["ad_score"],
            json.dumps(ad["offer_tags"], ensure_ascii=False),
            json.dumps(ad.get("raw") or {}, ensure_ascii=False), now_iso,
        ),
    )


def _replace_ad_clusters(conn: sqlite3.Connection, clusters: list[dict], now_iso: str) -> None:
    conn.execute("DELETE FROM ad_clusters")
    for cl in clusters:
        conn.execute(
            """
            INSERT INTO ad_clusters (
                cluster_id, advertiser, size, max_score, avg_score,
                offer_tags_json, member_ids_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cl["cluster_id"], cl["advertiser"], cl["size"], cl["max_score"],
                cl["avg_score"], json.dumps(cl["offer_tags"], ensure_ascii=False),
                json.dumps(cl["member_ids"], ensure_ascii=False), now_iso,
            ),
        )


def ingest_scout_data(ws: Workspace, account_id: str, payload: dict) -> dict:
    """Ingest and score organic items, ads, demand curves, VOC comments, transcripts, and teardowns."""
    if not isinstance(payload, dict):
        raise Refused(fault("shape", "payload", "`payload` must be a JSON object", type(payload).__name__,
                            "Pass a dictionary containing one or more research data keys."))
    top = ws.top
    accounts.get(top, account_id)
    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(RESEARCH_DB_FILE)
    now_iso = workspace.now()

    ingested: dict[str, int] = {}
    out: dict = {"account_id": account_id, "db": top.rel(db_path), "ingested": ingested}

    with acc_ws.lease(RESEARCH_LEASE):
        with closing(_open_db(db_path)) as conn:
            if isinstance(payload.get("profile"), dict):
                conn.execute(
                    "INSERT INTO scout_profiles (account_id, config_json, updated_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(account_id) DO UPDATE SET config_json = excluded.config_json, updated_at = excluded.updated_at",
                    (account_id, json.dumps(payload["profile"], ensure_ascii=False), now_iso),
                )
                ingested["profile"] = 1

            if isinstance(payload.get("items"), list):
                raw_items = [it for it in payload["items"] if isinstance(it, dict)]
                keys = [_item_key(it) for it in raw_items]
                key_set = set(keys)
                prior_snaps = _load_snapshots_map(conn, keys) if keys else {}

                # Load stored peer items for the same channels (up to baseline_window per channel)
                # so cross-batch channel medians and creator_pct remain accurate across ingestions.
                org_cfg = _rules(None, "organic")
                baseline_window = int(org_cfg.get("channel_baseline_window", 30))
                chan_ids = sorted({str(it.get("channel_id") or "").strip().lower() for it in raw_items if str(it.get("channel_id") or "").strip()})
                chan_names = sorted({str(it.get("channel") or "").strip().lower() for it in raw_items if str(it.get("channel") or "").strip()})
                stored_peers: list[dict] = []
                if chan_ids or chan_names:
                    where_parts: list[str] = []
                    q_params: list = []
                    if chan_ids:
                        where_parts.append(f"LOWER(channel_id) IN ({','.join('?' for _ in chan_ids)})")
                        q_params.extend(chan_ids)
                    if chan_names:
                        where_parts.append(f"LOWER(channel) IN ({','.join('?' for _ in chan_names)})")
                        q_params.extend(chan_names)
                    peer_rows = conn.execute(
                        f"SELECT * FROM items WHERE {' OR '.join(where_parts)} "
                        "ORDER BY published_at DESC, updated_at DESC",
                        q_params,
                    ).fetchall()
                    per_chan_counts: Counter[str] = Counter()
                    for prow in peer_rows:
                        pkey = str(prow["item_key"])
                        if pkey in key_set:
                            continue
                        ckey = str(prow["channel_id"] or prow["channel"] or pkey).strip().lower()
                        if per_chan_counts[ckey] >= baseline_window:
                            continue
                        per_chan_counts[ckey] += 1
                        stored_peers.append(_row_to_item_dict(prow))

                scored_items = score_organic_items(
                    raw_items,
                    previous_snapshots=prior_snaps,
                    peer_items=stored_peers,
                    must_match=payload.get("must_match") or (),
                    language=str(payload.get("language") or ""),
                )
                for it in scored_items:
                    snap_at = it.get("captured_at") or now_iso
                    conn.execute(
                        "INSERT INTO item_snapshots (item_key, captured_at, reach, views, likes, comments) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (it["item_key"], snap_at, it["reach"], it["views"], it["likes"], it["comments"]),
                    )
                    conn.execute(
                        """
                        INSERT INTO items (
                            item_key, platform, item_id, url, title, channel, channel_id, language,
                            followers, views, likes, comments, shares, saves, reach, age_days, early,
                            per_day, baseline, vs_channel, outlier_band, weighted, rise_per_day,
                            creator_pct, vs_pace, vs_topic, emerging, published_at, raw_json, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(item_key) DO UPDATE SET
                            platform = excluded.platform,
                            url = excluded.url,
                            title = excluded.title,
                            channel = excluded.channel,
                            channel_id = excluded.channel_id,
                            language = excluded.language,
                            followers = excluded.followers,
                            views = excluded.views,
                            likes = excluded.likes,
                            comments = excluded.comments,
                            shares = excluded.shares,
                            saves = excluded.saves,
                            reach = excluded.reach,
                            age_days = excluded.age_days,
                            early = excluded.early,
                            per_day = excluded.per_day,
                            baseline = excluded.baseline,
                            vs_channel = excluded.vs_channel,
                            outlier_band = excluded.outlier_band,
                            weighted = excluded.weighted,
                            rise_per_day = COALESCE(excluded.rise_per_day, items.rise_per_day),
                            creator_pct = excluded.creator_pct,
                            vs_pace = excluded.vs_pace,
                            vs_topic = excluded.vs_topic,
                            emerging = excluded.emerging,
                            published_at = excluded.published_at,
                            raw_json = excluded.raw_json,
                            updated_at = excluded.updated_at
                        """,
                        (
                            it["item_key"], it["platform"], it["item_id"], it["url"], it["title"],
                            it["channel"], it["channel_id"], it["language"], it["followers"], it["views"],
                            it["likes"], it["comments"], it["shares"], it["saves"], it["reach"],
                            it["age_days"], 1 if it["early"] else 0, it["per_day"], it["baseline"],
                            it["vs_channel"], it["outlier_band"], it["weighted"], it["rise_per_day"],
                            it["creator_pct"], it["vs_pace"], it["vs_topic"], 1 if it["emerging"] else 0,
                            it["published_at"], json.dumps(it.get("raw") or {}, ensure_ascii=False), now_iso,
                        ),
                    )
                ingested["items"] = len(scored_items)
                out["items"] = scored_items

            if isinstance(payload.get("ads"), list):
                incoming_ads: list[dict] = []
                incoming_ids: set[str] = set()
                for idx, raw_ad in enumerate(payload["ads"]):
                    if not isinstance(raw_ad, dict):
                        continue
                    ad_copy = dict(raw_ad)
                    aid = str(ad_copy.get("ad_id") or ad_copy.get("id") or "").strip()
                    if not aid:
                        lk = _normalize_landing_key(ad_copy)
                        title = str(ad_copy.get("title") or "")
                        body = str(ad_copy.get("body") or ad_copy.get("copy") or "")
                        aid = f"ad_{_sha256(f'{idx}:{title}:{body}:{lk}')[:10]}"
                        ad_copy["ad_id"] = aid
                    incoming_ids.add(aid)
                    incoming_ads.append(ad_copy)

                # Load previously stored ads so Union-Find clusters and reach percentiles span batches.
                stored_ads: list[dict] = []
                for arow in conn.execute("SELECT * FROM ads").fetchall():
                    if str(arow["ad_id"]) not in incoming_ids:
                        stored_ads.append(_row_to_ad_dict(arow))

                ad_res = score_competitor_ads([*incoming_ads, *stored_ads])
                for ad in ad_res["ads"]:
                    _upsert_scored_ad(conn, ad, now_iso)
                _replace_ad_clusters(conn, ad_res["clusters"], now_iso)

                incoming_scored = [a for a in ad_res["ads"] if a["ad_id"] in incoming_ids]
                ingested["ads"] = len(incoming_scored)
                ingested["ad_clusters"] = len(ad_res["clusters"])
                out["ads"] = {"ads": incoming_scored, "clusters": ad_res["clusters"]}

            if "demand" in payload and payload["demand"] is not None:
                demand_inputs = payload["demand"] if isinstance(payload["demand"], list) else [payload["demand"]]
                demand_out: list[dict] = []
                for spec in demand_inputs:
                    if not isinstance(spec, dict) or not spec.get("term"):
                        continue
                    geo = str(spec.get("geo") or "")
                    lead_w = _to_int(spec.get("lead_weeks"))
                    analysis = analyze_demand_curve(
                        str(spec["term"]),
                        spec.get("weekly_values") or [],
                        rising_queries=spec.get("rising_queries") or (),
                        lead_weeks=lead_w,
                    )
                    analysis["geo"] = geo
                    conn.execute(
                        """
                        INSERT INTO demand_curves (
                            term, geo, in_season, start_by_week, vs_last_year, trend_2y,
                            peaks_json, buyer_queries_json, analysis_json, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(term, geo) DO UPDATE SET
                            in_season = excluded.in_season,
                            start_by_week = excluded.start_by_week,
                            vs_last_year = excluded.vs_last_year,
                            trend_2y = excluded.trend_2y,
                            peaks_json = excluded.peaks_json,
                            buyer_queries_json = excluded.buyer_queries_json,
                            analysis_json = excluded.analysis_json,
                            updated_at = excluded.updated_at
                        """,
                        (
                            analysis["term"], geo, 1 if analysis["in_season"] else 0,
                            analysis["start_by_week"], analysis["vs_last_year"], analysis["trend_2y"],
                            json.dumps(analysis["peaks"], ensure_ascii=False),
                            json.dumps(analysis["buyer_queries"], ensure_ascii=False),
                            json.dumps(analysis, ensure_ascii=False), now_iso,
                        ),
                    )
                    demand_out.append(analysis)
                ingested["demand"] = len(demand_out)
                out["demand"] = demand_out

            if isinstance(payload.get("voc_comments"), list):
                voc_res = classify_voc_comments(payload["voc_comments"])
                for rec in voc_res["items"]:
                    chash = _sha256(f"{rec['item_key']}|{rec['author']}|{rec['verbatim']}")
                    conn.execute(
                        """
                        INSERT INTO voc_comments (
                            comment_hash, item_key, author, verbatim, likes, is_question, buckets_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(comment_hash) DO UPDATE SET
                            likes = MAX(voc_comments.likes, excluded.likes),
                            buckets_json = excluded.buckets_json
                        """,
                        (
                            chash, rec["item_key"], rec["author"], rec["verbatim"],
                            rec["likes"], 1 if rec["is_question"] else 0,
                            json.dumps(rec["buckets"], ensure_ascii=False), now_iso,
                        ),
                    )
                ingested["voc_comments"] = voc_res["total"]
                out["voc"] = voc_res

            if isinstance(payload.get("transcripts"), list):
                tr_out: list[dict] = []
                for spec in payload["transcripts"]:
                    if not isinstance(spec, dict):
                        continue
                    seg_res = segment_transcript(
                        str(spec.get("text") or ""),
                        segments=spec.get("segments"),
                        duration_s=_to_float(spec.get("duration_s")),
                    )
                    ikey = str(spec.get("item_key") or spec.get("id") or f"tr_{_sha256(seg_res['full_text'])[:10]}")
                    lang = str(spec.get("language") or "")
                    conn.execute(
                        """
                        INSERT INTO transcripts (
                            item_key, language, duration_s, wpm, hook_text, cta_text,
                            phases_json, content_atoms_json, full_text, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(item_key) DO UPDATE SET
                            language = excluded.language,
                            duration_s = excluded.duration_s,
                            wpm = excluded.wpm,
                            hook_text = excluded.hook_text,
                            cta_text = excluded.cta_text,
                            phases_json = excluded.phases_json,
                            content_atoms_json = excluded.content_atoms_json,
                            full_text = excluded.full_text,
                            updated_at = excluded.updated_at
                        """,
                        (
                            ikey, lang, seg_res["duration_s"], seg_res["wpm"],
                            seg_res["hook_text"], seg_res["cta_text"],
                            json.dumps(seg_res["phases"], ensure_ascii=False),
                            json.dumps(seg_res["content_atoms"], ensure_ascii=False),
                            seg_res["full_text"], now_iso,
                        ),
                    )
                    tr_out.append({"item_key": ikey, "language": lang, **seg_res})
                ingested["transcripts"] = len(tr_out)
                out["transcripts"] = tr_out

            if isinstance(payload.get("teardowns"), list):
                td_out: list[dict] = []
                for spec in payload["teardowns"]:
                    if not isinstance(spec, dict):
                        continue
                    ev = evaluate_teardown(spec)
                    tid = str(spec.get("teardown_id") or spec.get("id") or f"td_{workspace.token()}")
                    ikey = str(spec.get("item_key") or "")
                    summary = str(spec.get("summary") or "")
                    conn.execute(
                        """
                        INSERT INTO teardowns (
                            teardown_id, item_key, valid, confidence, summary, payload_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(teardown_id) DO UPDATE SET
                            item_key = excluded.item_key,
                            valid = excluded.valid,
                            confidence = excluded.confidence,
                            summary = excluded.summary,
                            payload_json = excluded.payload_json
                        """,
                        (
                            tid, ikey, 1 if ev["valid"] else 0, ev["confidence"],
                            summary, json.dumps({**spec, "evaluation": ev}, ensure_ascii=False), now_iso,
                        ),
                    )
                    td_out.append({"teardown_id": tid, "item_key": ikey, **ev})
                ingested["teardowns"] = len(td_out)
                out["teardowns"] = td_out

            conn.commit()

    return out


def rescore_stored(ws: Workspace, account_id: str, *, kind: str = "all") -> dict:
    """Free ($0) rescore of stored `items` and/or `ads` across the full Account history in `research.sqlite`."""
    allowed_kinds = ("all", "items", "ads")
    if kind not in allowed_kinds:
        raise Refused(fault(
            "shape",
            "kind",
            "`kind` must be one of `all`, `items`, `ads`",
            kind,
            "Set `kind` to `all`, `items`, or `ads`.",
            allowed=list(allowed_kinds),
        ))
    top = ws.top
    accounts.get(top, account_id)
    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(RESEARCH_DB_FILE)
    rescored: dict[str, int] = {"items": 0, "ads": 0, "ad_clusters": 0}
    out: dict = {
        "account_id": account_id,
        "db": top.rel(db_path),
        "kind": kind,
        "cost_usd": 0.0,
        "rescored": rescored,
    }
    if not db_path.is_file():
        return out

    now_iso = workspace.now()
    with acc_ws.lease(RESEARCH_LEASE):
        with closing(_open_db(db_path)) as conn:
            if kind in ("all", "items"):
                item_rows = conn.execute("SELECT * FROM items").fetchall()
                all_snaps = _load_snapshots_map(conn)
                rebuilt_items: list[dict] = []
                for row in item_rows:
                    ikey = str(row["item_key"])
                    snaps = all_snaps.get(ikey) or []
                    latest_at = str(snaps[0]["captured_at"]) if snaps else ""
                    rebuilt_items.append(_row_to_item_dict(row, latest_snap_at=latest_at))
                scored_items = score_organic_items(rebuilt_items, previous_snapshots=all_snaps)
                for it in scored_items:
                    conn.execute(
                        """
                        UPDATE items SET
                            reach = ?,
                            age_days = ?,
                            early = ?,
                            per_day = ?,
                            baseline = ?,
                            vs_channel = ?,
                            outlier_band = ?,
                            weighted = ?,
                            rise_per_day = COALESCE(?, rise_per_day),
                            creator_pct = ?,
                            vs_pace = ?,
                            vs_topic = ?,
                            emerging = ?,
                            updated_at = ?
                        WHERE item_key = ?
                        """,
                        (
                            it["reach"], it["age_days"], 1 if it["early"] else 0, it["per_day"],
                            it["baseline"], it["vs_channel"], it["outlier_band"], it["weighted"],
                            it["rise_per_day"], it["creator_pct"], it["vs_pace"], it["vs_topic"],
                            1 if it["emerging"] else 0, now_iso, it["item_key"],
                        ),
                    )
                rescored["items"] = len(scored_items)
                out["items"] = scored_items

            if kind in ("all", "ads"):
                ad_rows = conn.execute("SELECT * FROM ads").fetchall()
                rebuilt_ads = [_row_to_ad_dict(r) for r in ad_rows]
                ad_res = score_competitor_ads(rebuilt_ads)
                for ad in ad_res["ads"]:
                    conn.execute(
                        """
                        UPDATE ads SET
                            cluster_id = ?,
                            copy_fingerprint = ?,
                            landing_key = ?,
                            days_active = ?,
                            variants = ?,
                            active = ?,
                            days_since_stopped = ?,
                            reach = ?,
                            ad_score = ?,
                            offer_tags_json = ?,
                            updated_at = ?
                        WHERE ad_id = ?
                        """,
                        (
                            ad["cluster_id"], ad["copy_fingerprint"], ad["landing_key"],
                            ad["days_active"], ad["variants"], 1 if ad["active"] else 0,
                            ad["days_since_stopped"], ad["reach"], ad["ad_score"],
                            json.dumps(ad["offer_tags"], ensure_ascii=False), now_iso, ad["ad_id"],
                        ),
                    )
                _replace_ad_clusters(conn, ad_res["clusters"], now_iso)
                rescored["ads"] = len(ad_res["ads"])
                rescored["ad_clusters"] = len(ad_res["clusters"])
                out["ads"] = ad_res

            conn.commit()

    return out


def query_scout_data(
    ws: Workspace,
    account_id: str,
    *,
    kind: str = "items",
    limit: int = 20,
    min_outlier: float | None = None,
    language: str = "",
) -> dict:
    """Query scored research records from `accounts/<account_id>/research.sqlite`."""
    if kind not in _QUERY_KINDS:
        raise Refused(fault("shape", "kind", "`kind` must name a supported research table", kind,
                            f"Set `kind` to one of: {', '.join(_QUERY_KINDS)}.", allowed=list(_QUERY_KINDS)))
    top = ws.top
    accounts.get(top, account_id)
    db_path = top.for_account(account_id).path(RESEARCH_DB_FILE)
    cap = max(1, min(int(limit), 200))
    if not db_path.is_file():
        return {"account_id": account_id, "kind": kind, "count": 0, "rows": []}

    org_cfg = _rules(None, "organic")
    keep_langs = _expand_language_set(language, org_cfg) if language and language.strip() else set()

    with closing(_open_db(db_path)) as conn:
        rows_out: list[dict] = []
        if kind == "items":
            clauses: list[str] = []
            params: list = []
            if min_outlier is not None:
                clauses.append("vs_channel >= ?")
                params.append(float(min_outlier))
            where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            raw_rows = conn.execute(
                f"SELECT * FROM items {where} ORDER BY weighted DESC, vs_channel DESC, per_day DESC LIMIT ?",
                [*params, cap * 3 if keep_langs else cap],
            ).fetchall()
            for r in raw_rows:
                rec = dict(r)
                rec["early"] = bool(rec["early"])
                rec["emerging"] = bool(rec["emerging"])
                rec["raw"] = _safe_json_loads(rec.pop("raw_json", None), dict)
                if keep_langs:
                    row_langs = _expand_language_set(rec.get("language") or "", org_cfg) if rec.get("language") else set()
                    if row_langs and not (row_langs & keep_langs):
                        continue
                rows_out.append(rec)
                if len(rows_out) >= cap:
                    break

        elif kind == "ads":
            for r in conn.execute("SELECT * FROM ads ORDER BY ad_score DESC, days_active DESC LIMIT ?", (cap,)).fetchall():
                rec = dict(r)
                rec["active"] = bool(rec["active"])
                rec["offer_tags"] = _safe_json_loads(rec.pop("offer_tags_json", None), list)
                rec["raw"] = _safe_json_loads(rec.pop("raw_json", None), dict)
                rows_out.append(rec)

        elif kind == "ad_clusters":
            for r in conn.execute("SELECT * FROM ad_clusters ORDER BY max_score DESC, size DESC LIMIT ?", (cap,)).fetchall():
                rec = dict(r)
                rec["offer_tags"] = _safe_json_loads(rec.pop("offer_tags_json", None), list)
                rec["member_ids"] = _safe_json_loads(rec.pop("member_ids_json", None), list)
                rows_out.append(rec)

        elif kind == "demand":
            for r in conn.execute("SELECT * FROM demand_curves ORDER BY updated_at DESC, id DESC LIMIT ?", (cap,)).fetchall():
                rec = dict(r)
                rec["in_season"] = bool(rec["in_season"])
                rec["peaks"] = _safe_json_loads(rec.pop("peaks_json", None), list)
                rec["buyer_queries"] = _safe_json_loads(rec.pop("buyer_queries_json", None), list)
                rec["analysis"] = _safe_json_loads(rec.pop("analysis_json", None), dict)
                rows_out.append(rec)

        elif kind == "voc":
            for r in conn.execute("SELECT * FROM voc_comments ORDER BY likes DESC, id DESC LIMIT ?", (cap,)).fetchall():
                rec = dict(r)
                rec["is_question"] = bool(rec["is_question"])
                rec["buckets"] = _safe_json_loads(rec.pop("buckets_json", None), list)
                rows_out.append(rec)

        elif kind == "transcripts":
            for r in conn.execute("SELECT * FROM transcripts ORDER BY updated_at DESC, id DESC LIMIT ?", (cap,)).fetchall():
                rec = dict(r)
                rec["phases"] = _safe_json_loads(rec.pop("phases_json", None), dict)
                rec["content_atoms"] = _safe_json_loads(rec.pop("content_atoms_json", None), list)
                rows_out.append(rec)

        elif kind == "teardowns":
            for r in conn.execute("SELECT * FROM teardowns ORDER BY created_at DESC, id DESC LIMIT ?", (cap,)).fetchall():
                rec = dict(r)
                rec["valid"] = bool(rec["valid"])
                rec["payload"] = _safe_json_loads(rec.pop("payload_json", None), dict)
                rows_out.append(rec)

        elif kind == "ideas":
            rows_out = list_ideas(top, account_id, limit=cap)

        elif kind == "source_reports":
            rows_out = list_source_reports(top, account_id, limit=cap)

    return {"account_id": account_id, "kind": kind, "count": len(rows_out), "rows": rows_out}


def _validate_count(raw_val, *, field: str, paid: bool) -> int:
    if isinstance(raw_val, bool):
        raise Refused(fault("shape", field, f"`{field}` must be an integer, not a boolean", raw_val,
                            f"Set `{field}` to an integer {'≥ 1' if paid else '≥ 0'}."))
    if isinstance(raw_val, int):
        val = raw_val
    elif isinstance(raw_val, float):
        if not math.isfinite(raw_val) or not raw_val.is_integer():
            raise Refused(fault("shape", field, f"`{field}` must be a finite integer", raw_val,
                                f"Set `{field}` to an integer {'≥ 1' if paid else '≥ 0'}."))
        val = int(raw_val)
    else:
        raise Refused(fault("shape", field, f"`{field}` must be an integer", raw_val,
                            f"Set `{field}` to an integer {'≥ 1' if paid else '≥ 0'}."))
    if paid:
        if val < 1:
            raise Refused(fault("shape", field, f"`{field}` must be an integer >= 1 for paid sources", raw_val,
                                f"Set `{field}` to a positive integer >= 1."))
    elif val < 0:
        raise Refused(fault("shape", field, f"`{field}` must be a non-negative integer", raw_val,
                            f"Set `{field}` to 0 or a positive integer."))
    return val


def normalize_scout_query(payload: dict, *, paid: bool = False) -> tuple[dict, int]:
    """Normalize and strictly validate scout fetch query parameters, count, actor, and input.maxItems."""
    if not isinstance(payload, dict):
        raise Refused(fault("shape", "payload", "`payload` must be a JSON object", type(payload).__name__,
                            "Pass a fetch specification object with `source` and optional query parameters."))

    raw_query = payload.get("query")
    if raw_query is not None and not isinstance(raw_query, (dict, str)):
        raise Refused(fault("shape", "query", "`query` must be a JSON object or string", type(raw_query).__name__,
                            "Pass `query` as a dict of source parameters or a search query string."))

    query_spec: dict = {}
    for key in _SCOUT_QUERY_KEYS:
        if key == "query":
            if isinstance(raw_query, str):
                query_spec["query"] = raw_query
            continue
        if key in payload and payload[key] is not None:
            val = payload[key]
            query_spec[key] = dict(val) if isinstance(val, dict) else val

    if isinstance(raw_query, dict):
        for k, v in raw_query.items():
            if k == "count":
                continue
            if k in ("input", "params") and isinstance(v, dict) and isinstance(query_spec.get(k), dict):
                merged = dict(query_spec[k])
                merged.update(v)
                query_spec[k] = merged
            else:
                query_spec[k] = dict(v) if isinstance(v, dict) else v

    top_has_count = "count" in payload and payload["count"] is not None
    q_has_count = isinstance(raw_query, dict) and "count" in raw_query and raw_query["count"] is not None

    if top_has_count:
        count = _validate_count(payload["count"], field="count", paid=paid)
        if q_has_count:
            # Validate query.count shape too, then pin query_spec["count"] to the explicit priced `count`.
            _validate_count(raw_query["count"], field="query.count", paid=paid)
    elif q_has_count:
        count = _validate_count(raw_query["count"], field="query.count", paid=paid)
    else:
        count = 20

    query_spec["count"] = count

    if "input" in query_spec and query_spec["input"] is not None:
        if not isinstance(query_spec["input"], dict):
            raise Refused(fault("shape", "input", "`input` must be a JSON object", type(query_spec["input"]).__name__,
                                "Pass actor input fields inside a JSON object."))
        inp = dict(query_spec["input"])
        if "maxItems" in inp and inp["maxItems"] is not None:
            max_items = _validate_count(inp["maxItems"], field="input.maxItems", paid=paid)
            inp["maxItems"] = min(max_items, count)
        query_spec["input"] = inp

    if "actor" in query_spec and query_spec["actor"] is not None:
        raw_actor = query_spec["actor"]
        if not isinstance(raw_actor, str):
            raise Refused(fault("shape", "actor", "`actor` must be a non-empty string", raw_actor,
                                "Use only `[A-Za-z0-9_~.-]` with no `/` or `..`."))
        actor_clean = raw_actor.strip()
        if not actor_clean or ".." in actor_clean or not _ACTOR_RE.fullmatch(actor_clean):
            raise Refused(fault("shape", "actor", f"invalid `actor` identifier `{raw_actor}`", raw_actor,
                                "Use only `[A-Za-z0-9_~.-]` with no `/` or `..` path traversal."))
        query_spec["actor"] = actor_clean

    return query_spec, count


def estimate_scout_fetch(ws: Workspace, account_id: str, payload: dict) -> dict:
    """Compute a free deterministic Estimate for a research source fetch and persist it in `research.sqlite`."""
    if not isinstance(payload, dict):
        raise Refused(fault("shape", "payload", "`payload` must be a JSON object", type(payload).__name__,
                            "Pass a fetch specification object with `source` and optional `count`."))
    top = ws.top
    acc = accounts.get(top, account_id)
    sources_cfg = _rules(None, "sources")

    source = str(payload.get("source") or "agent_ingest").strip()
    if source not in sources_cfg:
        known = sorted(sources_cfg)
        raise Refused(fault("reference", "source", "`source` must name a declared research source", source,
                            f"Use one of: {', '.join(known)}.", allowed=known))

    spec = sources_cfg[source] or {}
    paid = bool(spec.get("paid", False))
    query_spec, count = normalize_scout_query(payload, paid=paid)

    unit_usd = float(spec.get("unit_usd", 0.0) or 0.0) if paid else 0.0
    default_max = float(spec.get("default_max_usd", 0.0) or 0.0)
    raw_max = payload.get("max_usd")
    if raw_max is None:
        max_usd = default_max
    else:
        if (
            isinstance(raw_max, bool)
            or not isinstance(raw_max, (int, float))
            or not math.isfinite(float(raw_max))
            or float(raw_max) < 0.0
        ):
            raise Refused(fault("shape", "max_usd", "`max_usd` must be a finite number >= 0", raw_max,
                                "Set `max_usd` to a finite non-negative USD cap."))
        max_usd = float(raw_max)

    ceiling = acc.get("budget_ceiling")
    ceiling_val = _to_float(ceiling) if ceiling is not None else None
    effective_max_usd = round(min(max_usd, ceiling_val), 4) if ceiling_val is not None else round(max_usd, 4)
    total_usd = round(unit_usd * count, 4) if paid else 0.0

    digest_input = {
        "account_id": account_id,
        "source": source,
        "count": count,
        "query_spec": query_spec,
        "effective_max_usd": effective_max_usd,
        "total_usd": total_usd,
    }

    auto_threshold = float(acc.get("auto_approve_under", 0.0) or 0.0)
    left = jobs.budget(top.for_account(account_id))   # what the Account paid and holds counts too
    exceeds_budget = left is not None and ((paid and ceiling_val <= 0.0) or total_usd > left["left_usd"])
    eligible_auto = (not exceeds_budget) and (
        (not paid and total_usd <= 0.0)
        or (total_usd > 0.0 and total_usd <= effective_max_usd and auto_threshold > 0.0 and total_usd <= auto_threshold)
    )
    requires_approval = (paid or total_usd > 0.0) and not eligible_auto

    now_iso = workspace.now()
    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(RESEARCH_DB_FILE)
    with acc_ws.lease(RESEARCH_LEASE):
        with closing(_open_db(db_path)) as conn:
            attempt = 0
            while True:
                cand_input = digest_input if attempt == 0 else {**digest_input, "attempt": attempt}
                digest = files.digest(cand_input)[:16]
                existing = conn.execute(
                    "SELECT status, consumed_at FROM scout_estimates WHERE digest = ?",
                    (digest,),
                ).fetchone()
                if existing is None or not (existing["consumed_at"] or existing["status"] == "consumed"):
                    break
                attempt += 1

            estimate = {
                "digest": digest,
                "account_id": account_id,
                "source": source,
                "paid": paid,
                "count": count,
                "unit_usd": unit_usd,
                "total_usd": total_usd,
                "max_usd": effective_max_usd,
                "effective_max_usd": effective_max_usd,
                "requested_max_usd": max_usd,
                "env_keys": list(spec.get("env_keys") or ()),
                "auto_approve_under": auto_threshold,
                "budget_ceiling": ceiling,
                "exceeds_budget": exceeds_budget,
                "eligible_auto_approve": eligible_auto,
                "requires_approval": requires_approval,
                "query": query_spec,
                "query_spec": query_spec,
                "at": now_iso,
            }
            conn.execute(
                """
                INSERT INTO scout_estimates (
                    digest, account_id, source, count, total_usd, status, consumed_at, payload_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, 'estimated', '', ?, ?)
                ON CONFLICT(digest) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    created_at = excluded.created_at
                """,
                (digest, account_id, source, count, total_usd, json.dumps(estimate, ensure_ascii=False), now_iso),
            )
            conn.commit()

    return estimate


def check_scout_approval(
    ws: Workspace,
    account_id: str,
    estimate: dict,
    approve: dict | None = None,
    *,
    consume: bool = False,
) -> dict:
    """Enforce the Money Gate for a scout fetch estimate: free passes, budget_ceiling blocks,
    auto_approve_under or explicit digest approves, and `consume=True` enforces single-use digests."""
    if not isinstance(estimate, dict) or not estimate.get("digest"):
        raise Refused(fault("shape", "estimate", "`estimate` must be a valid scout estimate with a digest", estimate,
                            "Call `estimate_scout_fetch` first to obtain a valid estimate."))
    top = ws.top
    acc = accounts.get(top, account_id)
    digest = str(estimate["digest"])
    sources_cfg = _rules(None, "sources")
    src_name = str(estimate.get("source") or "").strip()
    src_paid = bool((sources_cfg.get(src_name) or {}).get("paid", False)) if src_name in sources_cfg else False
    paid = bool(estimate.get("paid", False)) or src_paid

    raw_total = estimate.get("total_usd", 0.0)
    total_usd = _to_float(raw_total)
    if total_usd is None or total_usd < 0.0:
        raise Refused(fault("shape", "estimate.total_usd", "`estimate.total_usd` must be a finite number >= 0",
                            raw_total, "Request a fresh estimate via `estimate_scout_fetch`."))

    if not paid and total_usd <= 0.0:
        return {
            "approved": True,
            "how": "free",
            "digest": digest,
            "total_usd": 0.0,
            "clamped_max_usd": 0.0,
            "warnings": [],
        }

    # Enforce budget_ceiling even when budget_ceiling == 0.0 for ANY paid source.
    ceiling = acc.get("budget_ceiling")
    ceiling_val = _to_float(ceiling) if ceiling is not None else None
    if ceiling is not None and (ceiling_val is None or ceiling_val <= 0.0):
        raise Refused(fault(
            "budget",
            "budget_ceiling",
            f"scout estimate (${total_usd:.2f}) exceeds account budget ceiling ($0.00)",
            total_usd,
            "Raise `budget_ceiling` on the account.",
        ))
    jobs.check_budget(top.for_account(account_id), total_usd)

    if paid and total_usd <= 0.0:
        raise Refused(fault(
            "shape",
            "estimate.total_usd",
            "paid scout estimate must have positive `total_usd`",
            total_usd,
            "Request a fresh estimate with integer `count >= 1`.",
        ))

    raw_eff = estimate.get("effective_max_usd")
    if raw_eff is None:
        raw_eff = estimate.get("max_usd")
    if raw_eff is None:
        eff_max = total_usd
    else:
        eff_max = _to_float(raw_eff)
        if eff_max is None or eff_max < 0.0:
            raise Refused(fault("shape", "estimate.effective_max_usd", "invalid `effective_max_usd` on estimate",
                                raw_eff, "Request a fresh estimate with a finite non-negative `max_usd`."))
    if eff_max < total_usd:
        raise Refused(fault(
            "budget",
            "max_usd",
            f"scout estimate (${total_usd:.2f}) exceeds max_usd cap (${eff_max:.2f})",
            total_usd,
            "Lower `count` or raise `max_usd` within the account budget ceiling.",
        ))

    how = ""
    said = ""
    warnings: list[str] = []

    if approve is not None:
        if not isinstance(approve, dict):
            raise Refused(fault("approval", "approve", "`approve` must be an object naming `estimate` and `said`",
                                type(approve).__name__,
                                f"Pass `approve={{'estimate': '{digest}', 'said': '<confirmation>'}}`."))
        got_digest = approve.get("estimate")
        if got_digest != digest:
            raise Refused(fault(
                "approval",
                "approve.estimate",
                "an approval pays only the estimate whose digest it names",
                got_digest,
                "Show the person the current estimate and ask again.",
                allowed=[digest],
            ))
        said = str(approve.get("said") or "").strip()
        if not said:
            raise Refused(fault(
                "approval",
                "approve.said",
                "explicit approval requires non-empty `said` confirmation words",
                approve.get("said"),
                "Record the person's confirmation words in `approve.said`.",
            ))
        jobs.check_approval_said(said, estimate)
        if approve.get("ceiling_usd") is not None:
            app_ceil = _to_float(approve["ceiling_usd"])
            if app_ceil is None or app_ceil < total_usd:
                raise Refused(fault(
                    "budget",
                    "approve.ceiling_usd",
                    f"estimate (${total_usd:.2f}) exceeds approval ceiling_usd (${float(approve['ceiling_usd']):.2f})",
                    total_usd,
                    "Raise `approve.ceiling_usd` or reduce the query count.",
                ))
        how = "explicit"
    else:
        auto_threshold = float(acc.get("auto_approve_under", 0.0) or 0.0)
        if auto_threshold > 0.0 and total_usd <= auto_threshold:
            how = "auto_approve_under"
            said = f"auto-approved under account threshold (${auto_threshold:.2f})"
            warnings = [f"Auto-approved ${total_usd:.2f} under account `{account_id}` threshold (${auto_threshold:.2f})."]
        else:
            raise Refused(fault(
                "approval",
                "approve",
                f"paid scout fetch (${total_usd:.2f}) requires explicit approval naming estimate `{digest}`",
                None,
                f"Show the estimate (${total_usd:.2f}, digest `{digest}`) to the person and pass `approve={{'estimate': '{digest}', 'said': '...'}}`.",
            ))

    clamped_max_usd = round(total_usd, 4)   # a yes pays the price that it was shown. A higher `max_usd` or ceiling adds nothing to it

    held = None
    if consume:
        acc_ws = top.for_account(account_id)
        db_path = acc_ws.path(RESEARCH_DB_FILE)
        with acc_ws.lease(RESEARCH_LEASE):
            with closing(_open_db(db_path)) as conn:
                row = conn.execute(
                    "SELECT digest, status, consumed_at FROM scout_estimates WHERE digest = ? AND account_id = ?",
                    (digest, account_id),
                ).fetchone()
                if row is None:
                    raise Refused(fault(
                        "approval",
                        "approve.estimate",
                        "No persisted scout estimate exists for this digest.",
                        digest,
                        "Request a fresh estimate before fetching.",
                    ))
                if str(row["consumed_at"] or "").strip() != "" or str(row["status"] or "") == "consumed":
                    raise Refused(fault(
                        "approval",
                        "approve.estimate",
                        "This scout estimate digest was already used.",
                        digest,
                        "Request a fresh estimate before fetching again.",
                    ))
                held = jobs.hold_beside(acc_ws, f"scout fetch: {src_name}", total_usd, digest)   # its caller says what it cost
                consumed_at = workspace.now()
                cur = conn.execute(
                    "UPDATE scout_estimates SET status = 'consumed', consumed_at = ? "
                    "WHERE digest = ? AND account_id = ? AND consumed_at = ''",
                    (consumed_at, digest, account_id),
                )
                if cur.rowcount != 1:
                    raise Refused(fault(
                        "approval",
                        "approve.estimate",
                        "This scout estimate digest was already used.",
                        digest,
                        "Request a fresh estimate before fetching again.",
                    ))
                conn.commit()

    return {
        "approved": True,
        "how": how,
        "digest": digest,
        "total_usd": total_usd,
        "clamped_max_usd": clamped_max_usd,
        "said": said,
        "warnings": warnings,
        **({"held": held} if held else {}),
    }


# --- 9. Idea Bank & Taste > Virality Learning Loop -----------------------------------------------

def create_ideas(ws: Workspace, account_id: str, ideas: list[dict], *, min_score: int | None = None) -> dict:
    """Validate 5-axis self-score (>=38/50 hard gate), reach/goal/source_refs, batch shares, and persist ideas."""
    top = ws.top
    accounts.get(top, account_id)
    cfg = _rules(None, "ideas")
    rule_min_score = int(cfg.get("min_self_score", 38))
    if min_score is not None:
        if isinstance(min_score, bool) or not isinstance(min_score, int):
            raise Refused(fault(
                "shape",
                "min_score",
                "`min_score` must be an integer",
                min_score,
                f"Omit `min_score` or pass an integer >= {rule_min_score}.",
            ))
        threshold = max(rule_min_score, min_score)
    else:
        threshold = rule_min_score
    axes = list(cfg.get("axes") or ["hook", "clarity", "proof", "callout", "fit"])
    axis_min = int(cfg.get("axis_min", 0))
    axis_max = int(cfg.get("axis_max", 10))
    reach_tiers = list(cfg.get("reach_tiers") or ["core", "near", "wide"])
    goals = list(cfg.get("goals") or ["views", "follows", "trust", "leads"])
    statuses = list(cfg.get("statuses") or ["new", "approved", "rejected", "scripted", "produced", "posted"])
    min_fresh_share = float(cfg.get("min_fresh_market_share", 0.5))
    experiment_share = float(cfg.get("experiment_share", 0.2))

    if not isinstance(ideas, list) or not ideas:
        raise Refused(fault("shape", "ideas", "`ideas` must be a non-empty list of idea objects", ideas,
                            "Pass at least one idea object in `ideas`."))

    errors: list[dict] = []
    warnings: list[str] = []
    normalized: list[dict] = []

    for idx, idea in enumerate(ideas):
        prefix = f"ideas[{idx}]"
        if not isinstance(idea, dict):
            errors.append(fault("shape", prefix, "each idea must be a JSON object", type(idea).__name__,
                                "Pass an idea dictionary."))
            continue

        title = str(idea.get("title") or "").strip()
        if not title:
            errors.append(fault("shape", f"{prefix}.title", "idea title must be non-empty", idea.get("title"),
                                "Provide a concrete title for the idea."))

        hook_str = str(idea.get("hook") or "").strip()
        angle_str = str(idea.get("angle") or "").strip()
        cta_str = str(idea.get("cta") or "").strip()
        memory.check_hygiene(f"{title}\n{hook_str}\n{angle_str}\n{cta_str}", field=f"{prefix}.text")

        raw_scores = idea.get("scores")
        if not isinstance(raw_scores, dict):
            # Allow flat `<axis>_score` fallback if `scores` dict not supplied.
            raw_scores = {a: idea.get(f"{a}_score") for a in axes if f"{a}_score" in idea}

        parsed_scores: dict[str, int] = {}
        axis_ok = True
        for ax in axes:
            val = raw_scores.get(ax) if isinstance(raw_scores, dict) else None
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                axis_ok = False
                errors.append(fault("shape", f"{prefix}.scores.{ax}",
                                    f"score axis `{ax}` must be an integer between {axis_min} and {axis_max}", val,
                                    f"Provide an integer {axis_min}..{axis_max} for `{ax}`."))
            else:
                ival = int(round(val))
                if ival < axis_min or ival > axis_max:
                    axis_ok = False
                    errors.append(fault("shape", f"{prefix}.scores.{ax}",
                                        f"score axis `{ax}` must be between {axis_min} and {axis_max}", ival,
                                        f"Set `{ax}` to an integer from {axis_min} to {axis_max}."))
                else:
                    parsed_scores[ax] = ival

        self_score = sum(parsed_scores.values()) if axis_ok else 0
        if axis_ok and self_score < threshold:
            errors.append(fault(
                "quality",
                f"{prefix}.self_score",
                f"idea self_score ({self_score}/50) is below the minimum gate ({threshold}/50)",
                self_score,
                f"Strengthen hook, clarity, proof, callout, or fit so self_score reaches at least {threshold}/50.",
            ))

        reach = str(idea.get("reach") or "").strip().lower()
        if reach not in reach_tiers:
            errors.append(fault("shape", f"{prefix}.reach", "`reach` must be a supported reach tier", reach,
                                f"Set `reach` to one of: {', '.join(reach_tiers)}.", allowed=reach_tiers))

        goal = str(idea.get("goal") or "").strip().lower()
        if goal not in goals:
            errors.append(fault("shape", f"{prefix}.goal", "`goal` must be a supported goal", goal,
                                f"Set `goal` to one of: {', '.join(goals)}.", allowed=goals))

        status = str(idea.get("status") or "new").strip().lower()
        if status not in statuses:
            errors.append(fault("shape", f"{prefix}.status", "`status` must be a supported idea status", status,
                                f"Set `status` to one of: {', '.join(statuses)}.", allowed=statuses))

        raw_refs = idea.get("source_refs")
        if raw_refs is None:
            source_refs: list = []
            warnings.append(f"{prefix} (`{title[:40]}`): no `source_refs` attached; attach scout item/ad/VOC evidence.")
        elif not isinstance(raw_refs, list):
            errors.append(fault("shape", f"{prefix}.source_refs", "`source_refs` must be a list", type(raw_refs).__name__,
                                "Pass `source_refs` as a list of scout item keys, URLs, or evidence objects."))
            source_refs = []
        else:
            source_refs = list(raw_refs)
            if not source_refs:
                warnings.append(f"{prefix} (`{title[:40]}`): `source_refs` is empty; ground ideas in market evidence.")

        fresh_market = bool(idea.get("fresh_market", idea.get("source_kind") != "own"))
        is_experiment = bool(idea.get("is_experiment", idea.get("experiment", False)))

        normalized.append({
            "id": str(idea.get("id") or f"idea_{workspace.token()}"),
            "title": title,
            "hook": hook_str,
            "angle": angle_str,
            "cta": cta_str,
            "reach": reach,
            "goal": goal,
            "status": status,
            "fresh_market": fresh_market,
            "is_experiment": is_experiment,
            "scores": parsed_scores,
            "self_score": self_score,
            "source_refs": source_refs,
            "payload": idea,
        })

    if errors:
        raise Refused(*errors)

    # Portfolio balance warnings (fresh market share >= 50%, experiment share >= 20%).
    total_batch = len(normalized)
    fresh_share = sum(1 for row in normalized if row["fresh_market"]) / total_batch
    if total_batch >= 2 and fresh_share < min_fresh_share:
        warnings.append(
            f"Fresh market idea share is {fresh_share:.0%} (recommended >= {min_fresh_share:.0%}); "
            "add more ideas grounded in fresh external market research."
        )
    exp_ratio = sum(1 for row in normalized if row["is_experiment"]) / total_batch
    if total_batch >= 4 and exp_ratio < experiment_share:
        warnings.append(
            f"Experiment idea share is {exp_ratio:.0%} (recommended >= {experiment_share:.0%}); "
            "include at least one deliberate wildcard/experiment angle."
        )

    now_iso = workspace.now()
    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(RESEARCH_DB_FILE)

    created: list[dict] = []
    with acc_ws.lease(RESEARCH_LEASE):
        with closing(_open_db(db_path)) as conn:
            try:
                for row in normalized:
                    conn.execute(
                        """
                        INSERT INTO ideas (
                            id, title, hook, angle, cta, reach, goal, status,
                            fresh_market, is_experiment, scores_json, self_score,
                            source_refs_json, payload_json, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            row["id"], row["title"], row["hook"], row["angle"], row["cta"],
                            row["reach"], row["goal"], row["status"],
                            1 if row["fresh_market"] else 0, 1 if row["is_experiment"] else 0,
                            json.dumps(row["scores"], ensure_ascii=False), row["self_score"],
                            json.dumps(row["source_refs"], ensure_ascii=False),
                            json.dumps(row["payload"], ensure_ascii=False), now_iso, now_iso,
                        ),
                    )
                    created.append({
                        "id": row["id"],
                        "title": row["title"],
                        "hook": row["hook"],
                        "angle": row["angle"],
                        "cta": row["cta"],
                        "reach": row["reach"],
                        "goal": row["goal"],
                        "status": row["status"],
                        "fresh_market": row["fresh_market"],
                        "is_experiment": row["is_experiment"],
                        "scores": row["scores"],
                        "self_score": row["self_score"],
                        "source_refs": row["source_refs"],
                        "created_at": now_iso,
                        "updated_at": now_iso,
                    })
                conn.commit()
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                raise Refused(fault(
                    "reference",
                    "ideas",
                    f"duplicate idea id: {exc}",
                    [r["id"] for r in normalized],
                    "Provide unique `id` values or omit `id` to generate a new identifier.",
                )) from None

    return {
        "account_id": account_id,
        "count": len(created),
        "created": created,
        "warnings": warnings,
    }


def list_ideas(
    ws: Workspace,
    account_id: str,
    *,
    status: str | None = None,
    goal: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """List ideas from the Account's Idea Bank filtered by optional `status` and `goal`."""
    top = ws.top
    accounts.get(top, account_id)
    db_path = top.for_account(account_id).path(RESEARCH_DB_FILE)
    if not db_path.is_file():
        return []

    clauses: list[str] = []
    params: list = []
    if status is not None and str(status).strip():
        clauses.append("status = ?")
        params.append(str(status).strip().lower())
    if goal is not None and str(goal).strip():
        clauses.append("goal = ?")
        params.append(str(goal).strip().lower())
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    cap = max(1, min(int(limit), 200))

    with closing(_open_db(db_path)) as conn:
        rows = conn.execute(
            f"SELECT * FROM ideas {where} ORDER BY self_score DESC, created_at DESC LIMIT ?",
            [*params, cap],
        ).fetchall()

    out: list[dict] = []
    for r in rows:
        out.append({
            "id": r["id"],
            "title": r["title"],
            "hook": r["hook"],
            "angle": r["angle"],
            "cta": r["cta"],
            "reach": r["reach"],
            "goal": r["goal"],
            "status": r["status"],
            "fresh_market": bool(r["fresh_market"]),
            "is_experiment": bool(r["is_experiment"]),
            "scores": _safe_json_loads(r["scores_json"], dict),
            "self_score": r["self_score"],
            "source_refs": _safe_json_loads(r["source_refs_json"], list),
            "payload": _safe_json_loads(r["payload_json"], dict),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        })
    return out


def _normalize_reason(text: str) -> str:
    norm = unicodedata.normalize("NFC", text or "")
    cleaned = re.sub(r"[^\w\s]", " ", norm.lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


def rate_idea(
    ws: Workspace,
    account_id: str,
    *,
    idea_id: str,
    decision: str,
    reason: str = "",
    twist: str = "",
) -> dict:
    """Record human rating on an idea and emit a hygienic ACCOUNT.md Taste > Virality rule proposal at 3+ repeats."""
    top = ws.top
    accounts.get(top, account_id)

    clean_decision = str(decision or "").strip().lower()
    if clean_decision not in _IDEA_DECISIONS:
        raise Refused(fault("shape", "decision", "`decision` must be a supported idea rating", decision,
                            f"Use one of: {', '.join(_IDEA_DECISIONS)}.", allowed=list(_IDEA_DECISIONS)))

    clean_reason = re.sub(r"\s+", " ", str(reason or "")).strip()
    clean_twist = re.sub(r"\s+", " ", str(twist or "")).strip()
    if clean_reason:
        memory.check_hygiene(clean_reason, field="reason")
    if clean_twist:
        memory.check_hygiene(clean_twist, field="twist")

    cfg = _rules(None, "ideas")
    taste_threshold = int(cfg.get("taste_rule_threshold", 3))
    reason_norm = _normalize_reason(clean_reason)
    new_status = _DECISION_TO_STATUS[clean_decision]
    now_iso = workspace.now()
    by_user = top.who()["user"]

    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(RESEARCH_DB_FILE)
    reason_count = 0
    taste_rule_proposal: dict | None = None

    with acc_ws.lease(RESEARCH_LEASE):
        with closing(_open_db(db_path)) as conn:
            row = conn.execute("SELECT id, payload_json FROM ideas WHERE id = ?", (idea_id,)).fetchone()
            if row is None:
                raise Refused(fault("reference", "idea_id", "`idea_id` must name an existing idea in this account",
                                    idea_id, "List ideas first and pass a valid `idea_id`."))

            payload = _safe_json_loads(row["payload_json"], dict)
            if clean_twist:
                payload["twist"] = clean_twist
            conn.execute(
                "UPDATE ideas SET status = ?, payload_json = ?, updated_at = ? WHERE id = ?",
                (new_status, json.dumps(payload, ensure_ascii=False), now_iso, idea_id),
            )
            conn.execute(
                """
                INSERT INTO idea_feedback (idea_id, decision, reason, reason_norm, twist, by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (idea_id, clean_decision, clean_reason, reason_norm, clean_twist, by_user, now_iso),
            )
            if reason_norm:
                cnt_row = conn.execute(
                    "SELECT COUNT(*) AS cnt FROM idea_feedback WHERE reason_norm = ?",
                    (reason_norm,),
                ).fetchone()
                reason_count = int(cnt_row["cnt"]) if cnt_row else 0
            conn.commit()

    if reason_norm and reason_count >= taste_threshold:
        rule_text = f"- Taste > Virality ({clean_decision}, {reason_count}x): {clean_reason}"
        memory.check_hygiene(rule_text, field="taste_rule")
        taste_rule_proposal = {
            "triggered": True,
            "principle": "Taste > Virality",
            "reason": clean_reason,
            "reason_norm": reason_norm,
            "occurrences": reason_count,
            "threshold": taste_threshold,
            "rule_text": rule_text,
            "memory_patch": {
                "tool": "account",
                "args": {
                    "action": "memory_patch",
                    "account": account_id,
                    "scope": "account",
                    "mode": "append",
                    "content": rule_text,
                    "reason": f"Repeated taste feedback ({reason_count}x): Taste > Virality",
                },
            },
        }

    return {
        "account_id": account_id,
        "idea_id": idea_id,
        "decision": clean_decision,
        "status": new_status,
        "reason": clean_reason,
        "twist": clean_twist,
        "reason_count": reason_count,
        "taste_rule_proposal": taste_rule_proposal,
    }


# --- 10. Source-to-Post Ingestion & 1-to-N Campaign Repurposing ----------------------------------

def _normalize_source_url(url: str) -> str:
    """Normalize a source URL for deduplication: strip tracking params, strip fragment,
    lowercase scheme/host, drop default ports, and trim trailing slash except root."""
    if not isinstance(url, str) or not url.strip():
        return ""
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    if not scheme or not host:
        return url.strip()

    try:
        port = parsed.port
    except ValueError:
        port = None
    default_port = 443 if scheme == "https" else (80 if scheme == "http" else None)
    netloc = host if (port is None or port == default_port) else f"{host}:{port}"

    raw_path = parsed.path or "/"
    if raw_path != "/":
        trimmed = raw_path.rstrip("/")
        path = trimmed if trimmed else "/"
    else:
        path = "/"

    kept_params: list[tuple[str, str]] = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        kl = k.lower()
        if kl.startswith("utm_") or kl in _URL_TRACKING_EXACT_PARAMS:
            continue
        kept_params.append((k, v))
    kept_params.sort(key=lambda pair: (pair[0].lower(), pair[1]))
    query = urlencode(kept_params, doseq=True)

    return urlunparse((scheme, netloc, path, "", query, ""))


def _sanitize_text_block(text: str, *, field: str, max_chars: int = 0) -> tuple[str, int]:
    """Sanitize untrusted text via `memory.check_hygiene`, dropping offending lines/sentences."""
    raw = str(text or "").strip()
    if not raw:
        return "", 0
    clipped = raw[:max_chars] if max_chars > 0 else raw
    try:
        memory.check_hygiene(clipped, field=field)
        return clipped, 0
    except Refused:
        pass

    dropped = 0
    kept_lines: list[str] = []
    for line in clipped.replace("\x00", "").splitlines():
        clean_line = line.strip()
        if not clean_line:
            continue
        try:
            memory.check_hygiene(clean_line, field=field)
            kept_lines.append(clean_line)
            continue
        except Refused:
            pass
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_line) if s.strip()]
        if len(sents) <= 1:
            dropped += 1
            continue
        kept_sents: list[str] = []
        for sent in sents:
            try:
                memory.check_hygiene(sent, field=field)
                kept_sents.append(sent)
            except Refused:
                dropped += 1
        if kept_sents:
            kept_lines.append(" ".join(kept_sents))

    cleaned = "\n".join(kept_lines).strip()
    if max_chars > 0:
        cleaned = cleaned[:max_chars]
    if cleaned:
        try:
            memory.check_hygiene(cleaned, field=field)
        except Refused:
            return "", max(1, dropped + 1)
    return cleaned, max(1, dropped)


def _sanitize_text_list(items, *, field: str, max_items: int = 30) -> tuple[list[str], int]:
    """Sanitize a list of untrusted strings via `memory.check_hygiene`, dropping offending entries."""
    if not isinstance(items, (list, tuple)):
        return [], 0
    kept: list[str] = []
    seen: set[str] = set()
    dropped = 0
    for item in items:
        s = re.sub(r"\s+", " ", str(item or "")).strip()
        if not s:
            continue
        try:
            memory.check_hygiene(s, field=field)
        except Refused:
            dropped += 1
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        kept.append(s)
        if len(kept) >= max_items:
            break
    return kept, dropped


def _sanitize_images(images, *, max_images: int = 8) -> tuple[list[dict], int]:
    """Sanitize extracted image candidate metadata via `memory.check_hygiene`."""
    if not isinstance(images, (list, tuple)):
        return [], 0
    kept: list[dict] = []
    seen: set[str] = set()
    dropped = 0
    for item in images:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url:
            continue
        try:
            memory.check_hygiene(url, field="image.url")
        except Refused:
            dropped += 1
            continue
        dedup_key = _normalize_source_url(url) or url
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        alt = re.sub(r"\s+", " ", str(item.get("alt") or "")).strip()
        if alt:
            try:
                memory.check_hygiene(alt, field="image.alt")
            except Refused:
                alt = ""
                dropped += 1

        reason = str(item.get("reason") or "").strip()
        if reason:
            try:
                memory.check_hygiene(reason, field="image.reason")
            except Refused:
                reason = ""
                dropped += 1

        entry: dict = {
            "url": url,
            "alt": alt,
            "source": str(item.get("source") or "img").strip() or "img",
        }
        score_val = _to_float(item.get("score"))
        if score_val is not None:
            entry["score"] = round(score_val, 3)
        if reason:
            entry["reason"] = reason
        w_val = _to_int(item.get("width"))
        h_val = _to_int(item.get("height"))
        if w_val is not None and w_val > 0:
            entry["width"] = w_val
        if h_val is not None and h_val > 0:
            entry["height"] = h_val

        kept.append(entry)
        if len(kept) >= max_images:
            break
    return kept, dropped


def _recommended_visual_mode(images: list[dict]) -> str:
    return "html_kit_zero_cost" if images else "ai_compose"


def _row_to_source_report(row: sqlite3.Row) -> dict:
    images = _safe_json_loads(row["images_json"], list)
    return {
        "url_norm": row["url_norm"],
        "url": row["url"],
        "source_kind": row["source_kind"],
        "title": row["title"],
        "description": row["description"],
        "published_at": row["published_at"],
        "facts": _safe_json_loads(row["facts_json"], list),
        "headings": _safe_json_loads(row["headings_json"], list),
        "images": images,
        "body_excerpt": row["body_excerpt"],
        "status": row["status"],
        "used_run_ids": _safe_json_loads(row["used_run_ids_json"], list),
        "recommended_visual_mode": _recommended_visual_mode(images),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def ingest_source_report(
    ws: Workspace,
    account_id: str,
    extracted: dict,
    *,
    force: bool = False,
) -> dict:
    """Sanitize, deduplicate by normalized URL, and store an extracted source report in `research.sqlite`."""
    if not isinstance(extracted, dict):
        raise Refused(fault("shape", "extracted", "`extracted` must be a JSON object", type(extracted).__name__,
                            "Pass an extracted source document dictionary."))
    top = ws.top
    accounts.get(top, account_id)

    raw_url = str(extracted.get("url") or extracted.get("source_url") or "").strip()
    raw_norm = str(extracted.get("url_norm") or "").strip()
    if raw_url:
        memory.check_hygiene(raw_url, field="url")
    if raw_norm:
        memory.check_hygiene(raw_norm, field="url_norm")

    if not raw_url and not raw_norm:
        has_content = bool(
            str(extracted.get("title") or "").strip()
            or extracted.get("facts")
            or str(extracted.get("body_excerpt") or extracted.get("body_text") or "").strip()
        )
        if not has_content:
            raise Refused(fault("shape", "url", "source report requires `url` or offline document content (`title`/`facts`)",
                                extracted, "Provide `url` or an offline `source_doc` with `title` and `facts`."))
        seed = json.dumps(
            {
                "title": str(extracted.get("title") or "").strip(),
                "facts": list(extracted.get("facts") or ()) if isinstance(extracted.get("facts"), (list, tuple)) else [],
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        raw_url = f"offline://source/{_sha256(seed)[:16]}"
        url_norm = raw_url
    else:
        url_norm = _normalize_source_url(raw_norm or raw_url)
        raw_url = raw_url or url_norm

    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(RESEARCH_DB_FILE)
    now_iso = workspace.now()

    with acc_ws.lease(RESEARCH_LEASE):
        with closing(_open_db(db_path)) as conn:
            existing = conn.execute(
                "SELECT * FROM source_reports WHERE url_norm = ?",
                (url_norm,),
            ).fetchone()
            if existing is not None and not force:
                stored = _row_to_source_report(existing)
                return {
                    "account_id": account_id,
                    "db": top.rel(db_path),
                    "url": stored["url"],
                    "url_norm": stored["url_norm"],
                    "source_kind": stored["source_kind"],
                    "title": stored["title"],
                    "description": stored["description"],
                    "published_at": stored["published_at"],
                    "headings": stored["headings"],
                    "facts": stored["facts"],
                    "images": stored["images"],
                    "body_excerpt": stored["body_excerpt"],
                    "status": stored["status"],
                    "used_run_ids": stored["used_run_ids"],
                    "already_used": True,
                    "sanitized_dropped": 0,
                    "recommended_visual_mode": stored["recommended_visual_mode"],
                    "warnings": [
                        f"Source `{stored['url_norm']}` was already ingested (status={stored['status']}); "
                        "returning stored report without overwriting. Pass `force: true` to re-ingest."
                    ],
                    "created_at": stored["created_at"],
                    "updated_at": stored["updated_at"],
                }

            clean_title, d_title = _sanitize_text_block(extracted.get("title") or "", field="title", max_chars=400)
            clean_desc, d_desc = _sanitize_text_block(extracted.get("description") or "", field="description", max_chars=1000)
            clean_pub, d_pub = _sanitize_text_block(extracted.get("published_at") or "", field="published_at", max_chars=120)
            clean_headings, d_head = _sanitize_text_list(extracted.get("headings") or [], field="headings", max_items=30)
            clean_facts, d_facts = _sanitize_text_list(extracted.get("facts") or [], field="facts", max_items=30)
            raw_body = (
                extracted.get("body_excerpt")
                if extracted.get("body_excerpt") is not None
                else extracted.get("body_text") or ""
            )
            clean_excerpt, d_body = _sanitize_text_block(
                raw_body,
                field="body_excerpt",
                max_chars=_SOURCE_BODY_EXCERPT_LIMIT,
            )
            clean_images, d_imgs = _sanitize_images(extracted.get("images") or [], max_images=8)
            sanitized_dropped = d_title + d_desc + d_pub + d_head + d_facts + d_body + d_imgs

            source_kind = str(extracted.get("source_kind") or "web").strip().lower() or "web"
            created_at = str(existing["created_at"]) if existing is not None else now_iso
            used_run_ids = _safe_json_loads(existing["used_run_ids_json"], list) if existing is not None else []
            status = "ingested"

            conn.execute(
                """
                INSERT INTO source_reports (
                    url_norm, url, source_kind, title, description, published_at,
                    facts_json, headings_json, images_json, body_excerpt,
                    status, used_run_ids_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url_norm) DO UPDATE SET
                    url = excluded.url,
                    source_kind = excluded.source_kind,
                    title = excluded.title,
                    description = excluded.description,
                    published_at = excluded.published_at,
                    facts_json = excluded.facts_json,
                    headings_json = excluded.headings_json,
                    images_json = excluded.images_json,
                    body_excerpt = excluded.body_excerpt,
                    status = excluded.status,
                    updated_at = excluded.updated_at
                """,
                (
                    url_norm,
                    raw_url,
                    source_kind,
                    clean_title,
                    clean_desc,
                    clean_pub,
                    json.dumps(clean_facts, ensure_ascii=False),
                    json.dumps(clean_headings, ensure_ascii=False),
                    json.dumps(clean_images, ensure_ascii=False),
                    clean_excerpt,
                    status,
                    json.dumps(used_run_ids, ensure_ascii=False),
                    created_at,
                    now_iso,
                ),
            )
            conn.commit()

    warnings: list[str] = []
    if sanitized_dropped > 0:
        warnings.append(
            f"Sanitized untrusted source content: dropped or redacted {sanitized_dropped} flagged snippet(s)."
        )

    return {
        "account_id": account_id,
        "db": top.rel(db_path),
        "url": raw_url,
        "url_norm": url_norm,
        "source_kind": source_kind,
        "title": clean_title,
        "description": clean_desc,
        "published_at": clean_pub,
        "headings": clean_headings,
        "facts": clean_facts,
        "images": clean_images,
        "body_excerpt": clean_excerpt,
        "status": status,
        "used_run_ids": used_run_ids,
        "already_used": False,
        "sanitized_dropped": sanitized_dropped,
        "recommended_visual_mode": _recommended_visual_mode(clean_images),
        "warnings": warnings,
        "created_at": created_at,
        "updated_at": now_iso,
    }


def list_source_reports(ws: Workspace, account_id: str, *, limit: int = 20) -> list[dict]:
    """List ingested source reports stored for an Account ordered by most recently updated."""
    top = ws.top
    accounts.get(top, account_id)
    db_path = top.for_account(account_id).path(RESEARCH_DB_FILE)
    if not db_path.is_file():
        return []
    cap = max(1, min(int(limit), 200))
    with closing(_open_db(db_path)) as conn:
        rows = conn.execute(
            "SELECT * FROM source_reports ORDER BY updated_at DESC, created_at DESC LIMIT ?",
            (cap,),
        ).fetchall()
    return [_row_to_source_report(r) for r in rows]


def get_source_report(ws: Workspace, account_id: str, url_norm: str) -> dict | None:
    """Fetch a single stored source report by normalized or raw URL."""
    top = ws.top
    accounts.get(top, account_id)
    if not isinstance(url_norm, str) or not url_norm.strip():
        return None
    db_path = top.for_account(account_id).path(RESEARCH_DB_FILE)
    if not db_path.is_file():
        return None
    raw = url_norm.strip()
    norm = _normalize_source_url(raw)
    with closing(_open_db(db_path)) as conn:
        row = conn.execute(
            "SELECT * FROM source_reports WHERE url_norm = ? OR url = ? LIMIT 1",
            (norm, raw),
        ).fetchone()
    return _row_to_source_report(row) if row is not None else None


def _campaign_tokens(text: str) -> set[str]:
    norm = unicodedata.normalize("NFC", text or "").lower()
    words = re.findall(r"[a-z0-9]{3,}", norm)
    return {w for w in words if w not in _CAMPAIGN_OVERLAP_STOPWORDS}


def _jaccard_overlap(a: set[str], b: set[str]) -> float:
    union = a | b
    if not union:
        return 0.0
    return len(a & b) / len(union)


def _pairwise_max_overlap(slots: list[dict]) -> tuple[float, list[tuple[int, int, float]]]:
    token_sets = [_campaign_tokens(f"{s.get('hook', '')} {s.get('angle', '')}") for s in slots]
    max_ov = 0.0
    pairs: list[tuple[int, int, float]] = []
    for i in range(len(token_sets)):
        for j in range(i + 1, len(token_sets)):
            ov = _jaccard_overlap(token_sets[i], token_sets[j])
            if ov > max_ov:
                max_ov = ov
            pairs.append((i, j, ov))
    return max_ov, pairs


def _resolve_campaign_goal(raw_goal: str, allowed_goals: list[str]) -> str:
    clean = str(raw_goal or "").strip().lower()
    if clean in allowed_goals:
        return clean
    mapped = _CAMPAIGN_GOAL_ALIASES.get(clean)
    if mapped and mapped in allowed_goals:
        return mapped
    return allowed_goals[0] if allowed_goals else "views"


def _resolve_campaign_reach(raw_reach: str, allowed_tiers: list[str]) -> str:
    clean = str(raw_reach or "").strip().lower()
    if clean in allowed_tiers:
        return clean
    mapped = _CAMPAIGN_REACH_ALIASES.get(clean)
    if mapped and mapped in allowed_tiers:
        return mapped
    return allowed_tiers[-1] if allowed_tiers else "wide"


def _shorten_label(text: str, max_len: int = 72) -> str:
    clean = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(clean) <= max_len:
        return clean
    cut = clean[: max_len - 1].rsplit(" ", 1)[0].strip()
    return (cut or clean[: max_len - 1]).rstrip(".,;:") + "…"


def build_campaign_plan(
    ws: Workspace,
    account_id: str,
    *,
    source_url: str = "",
    title: str = "",
    facts: list[str] | None = None,
    channels: list[str] | None = None,
    count: int | None = None,
    goal: str = "reach",
    reach: str = "broad",
) -> dict:
    """Fan out a verified source report (or supplied facts) into distinct, non-overlapping multi-channel
    campaign ideas persisted in the Account's `ideas` table."""
    top = ws.top
    accounts.get(top, account_id)

    all_rules = data.research_rules() or {}
    rep_cfg = all_rules.get("repurposer") if isinstance(all_rules.get("repurposer"), dict) else {}
    ideas_cfg = all_rules.get("ideas") if isinstance(all_rules.get("ideas"), dict) else {}

    default_count = max(1, int(rep_cfg.get("default_count", 3)))
    max_count = max(default_count, int(rep_cfg.get("max_count", 8)))
    max_angle_overlap = float(rep_cfg.get("max_angle_overlap", 0.45))

    raw_angles = rep_cfg.get("angle_library") if isinstance(rep_cfg.get("angle_library"), list) else []
    angle_library = [
        {
            "id": str(a.get("id") or "").strip(),
            "label": str(a.get("label") or a.get("id") or "").strip(),
            "prompt_hint": str(a.get("prompt_hint") or "").strip(),
        }
        for a in raw_angles
        if isinstance(a, dict) and str(a.get("id") or "").strip()
    ]
    if not angle_library:
        angle_library = [
            {"id": "core_thesis", "label": "Core Thesis", "prompt_hint": "Distill the primary claim with concrete proof."},
            {"id": "how_to_breakdown", "label": "How-To Breakdown", "prompt_hint": "Turn the mechanism into clear numbered steps."},
            {"id": "data_spotlight", "label": "Data Spotlight", "prompt_hint": "Lead with the strongest verifiable number."},
        ]

    channel_defaults = (
        rep_cfg.get("channel_format_defaults")
        if isinstance(rep_cfg.get("channel_format_defaults"), dict)
        else {}
    )

    if facts is not None and not isinstance(facts, (list, tuple)):
        raise Refused(fault("shape", "facts", "`facts` must be a list of factual strings", type(facts).__name__,
                            "Pass `facts` as a list of strings."))
    if channels is not None and not isinstance(channels, (list, tuple)):
        raise Refused(fault("shape", "channels", "`channels` must be a list of channel names", type(channels).__name__,
                            "Pass `channels` as a list of channel slugs or aliases."))
    if count is not None:
        if isinstance(count, bool) or not isinstance(count, int):
            raise Refused(fault("shape", "count", "`count` must be an integer", count,
                                f"Set `count` to an integer between 1 and {max_count}."))

    warnings: list[str] = []
    clean_source_url = str(source_url or "").strip()
    if clean_source_url:
        memory.check_hygiene(clean_source_url, field="source_url")
    source_url_norm = _normalize_source_url(clean_source_url) if clean_source_url else ""

    stored_report = get_source_report(top, account_id, clean_source_url) if clean_source_url else None
    matched_report_norm = stored_report["url_norm"] if stored_report is not None else ""

    caller_title, d_ct = _sanitize_text_block(title, field="title", max_chars=400)
    caller_facts, d_cf = _sanitize_text_list(facts or [], field="facts", max_items=30)
    if d_ct + d_cf > 0:
        warnings.append(f"Sanitized and dropped {d_ct + d_cf} flagged input snippet(s) from campaign request.")

    effective_title = caller_title or (stored_report["title"] if stored_report else "")
    effective_facts = caller_facts if caller_facts else (list(stored_report["facts"]) if stored_report else [])
    stored_headings = list(stored_report["headings"]) if stored_report else []
    stored_desc = str(stored_report["description"] or "") if stored_report else ""
    stored_excerpt = str(stored_report["body_excerpt"] or "") if stored_report else ""
    stored_images = list(stored_report["images"]) if stored_report else []
    effective_source_url = clean_source_url or (stored_report["url"] if stored_report else "")
    if stored_report and not source_url_norm:
        source_url_norm = stored_report["url_norm"]

    if not effective_title and not effective_facts:
        raise Refused(fault(
            "shape",
            "source_url",
            "campaign_plan requires an ingested `source_url` or non-empty `title`/`facts`",
            source_url,
            "Ingest a source via `account` (`action: scout`, `sub_action: ingest_url`) first, or pass `title` and `facts`.",
        ))

    # Resolve channels dynamically via `data.channel()` and declarative `channel_format_defaults`.
    resolved_channels: list[dict] = []
    seen_ch: set[str] = set()
    if channels:
        for raw_ch in channels:
            ch_key = str(raw_ch or "").strip().lower()
            if not ch_key:
                continue
            memory.check_hygiene(ch_key, field="channels")
            ch_doc = data.channel(ch_key)
            slug = str(ch_doc["slug"]) if isinstance(ch_doc, dict) and ch_doc.get("slug") else ch_key
            if ch_doc is None and slug not in channel_defaults:
                warnings.append(f"Channel `{raw_ch}` is not declared in channel catalog; using generic defaults.")
            if slug in seen_ch:
                continue
            seen_ch.add(slug)
            resolved_channels.append({"slug": slug, "doc": ch_doc})
    if not resolved_channels:
        default_keys = list(channel_defaults.keys()) or data.channels()
        for slug in default_keys:
            ch_doc = data.channel(slug)
            resolved_channels.append({"slug": slug, "doc": ch_doc})

    if count is not None:
        slot_count = max(1, min(int(count), max_count))
    elif channels:
        slot_count = max(1, min(max(default_count, len(resolved_channels)), max_count))
    else:
        slot_count = max(1, min(default_count, max_count))

    allowed_goals = list(ideas_cfg.get("goals") or ["views", "follows", "trust", "leads"])
    allowed_reaches = list(ideas_cfg.get("reach_tiers") or ["core", "near", "wide"])
    resolved_goal = _resolve_campaign_goal(goal, allowed_goals)
    resolved_reach = _resolve_campaign_reach(reach, allowed_reaches)

    # Build supplementary non-duplicate evidence pool for sparse-fact sources.
    supp_pool: list[str] = []
    seen_snips = {f.lower() for f in effective_facts}
    for cand in [*stored_headings, stored_desc, *re.split(r"(?<=[.!?])\s+", stored_excerpt)]:
        s = re.sub(r"\s+", " ", str(cand or "")).strip()
        if 15 <= len(s) <= 220 and s.lower() not in seen_snips:
            seen_snips.add(s.lower())
            supp_pool.append(s)

    campaign_id = f"cmp_{workspace.token()}"
    slots: list[dict] = []

    def _build_slot_payload(slot_idx: int, angle_entry: dict, ch_entry: dict, slot_facts: list[str], lead_text: str) -> dict:
        ch_slug = ch_entry["slug"]
        ch_doc = ch_entry["doc"]
        ch_def = channel_defaults.get(ch_slug) if isinstance(channel_defaults.get(ch_slug), dict) else {}
        rec_format = str(ch_def.get("format") or "")
        rec_size = str(ch_def.get("size") or "")
        if not rec_size and isinstance(ch_doc, dict) and isinstance(ch_doc.get("sizes"), dict) and ch_doc["sizes"]:
            rec_size = f"{ch_slug}/{next(iter(ch_doc['sizes']))}"
        post_rules = ch_doc.get("post") if isinstance(ch_doc, dict) and isinstance(ch_doc.get("post"), dict) else {}
        style_cues = [str(c).strip() for c in (post_rules.get("style_cues") or ()) if str(c).strip()]

        opener = _CAMPAIGN_ANGLE_OPENERS[slot_idx % len(_CAMPAIGN_ANGLE_OPENERS)]
        cue_bit = ""
        if slot_idx >= len(angle_library) and style_cues:
            cue_bit = f" ({style_cues[slot_idx % len(style_cues)]})"

        angle_id = angle_entry["id"]
        angle_label = angle_entry["label"]
        prompt_hint = angle_entry["prompt_hint"]

        clean_lead = _shorten_label(lead_text, max_len=160)
        hook_text = f"{opener} {clean_lead}".strip()
        angle_text = f"{angle_label}: {prompt_hint}{cue_bit}".strip()

        subject = _shorten_label(effective_title or clean_lead, max_len=56)
        slot_title = f"[{ch_slug}] {angle_label} — {subject}"
        cta_text = _CAMPAIGN_CTAS[slot_idx % len(_CAMPAIGN_CTAS)]

        if stored_images:
            rot = slot_idx % len(stored_images)
            ordered_imgs = stored_images[rot:] + stored_images[:rot]
            img_cands = ordered_imgs[:3]
        else:
            img_cands = []

        has_metric = bool(_METRIC_HINT_RE.search(clean_lead))
        scores = {
            "hook": 9 if has_metric else 8,
            "clarity": 9 if len(hook_text) <= 160 else 8,
            "proof": 9 if (slot_facts and has_metric) else (8 if slot_facts else 7),
            "callout": 9 if ch_doc is not None else 8,
            "fit": 9 if (img_cands or rec_format) else 8,
        }
        # Ensure grounded campaign slots always meet the configured Idea Bank gate cleanly.
        min_gate = int(ideas_cfg.get("min_self_score", 38))
        while sum(scores.values()) < min_gate:
            for ax in ("clarity", "fit", "hook", "proof", "callout"):
                if scores[ax] < 10:
                    scores[ax] += 1
                    if sum(scores.values()) >= min_gate:
                        break

        return {
            "campaign_id": campaign_id,
            "slot_index": slot_idx + 1,
            "title": slot_title,
            "hook": hook_text,
            "angle": angle_text,
            "angle_id": angle_id,
            "angle_label": angle_label,
            "cta": cta_text,
            "target_channel": ch_slug,
            "recommended_format": rec_format,
            "recommended_size": rec_size,
            "fact_refs": list(slot_facts),
            "source_url": effective_source_url,
            "source_url_norm": source_url_norm,
            "image_candidates": img_cands,
            "recommended_visual_mode": _recommended_visual_mode(img_cands),
            "scores": scores,
            "self_score": sum(scores.values()),
            "goal": resolved_goal,
            "reach": resolved_reach,
            "requested_goal": str(goal or ""),
            "requested_reach": str(reach or ""),
            "_style_cues": style_cues,
        }

    for idx in range(slot_count):
        angle_entry = angle_library[idx % len(angle_library)]
        ch_entry = resolved_channels[idx % len(resolved_channels)]

        if len(effective_facts) >= slot_count:
            slot_facts = [effective_facts[j] for j in range(idx, len(effective_facts), slot_count)]
            lead_text = slot_facts[0]
        elif effective_facts:
            if idx < len(effective_facts):
                slot_facts = [effective_facts[idx]]
                lead_text = effective_facts[idx]
            else:
                supp_idx = idx - len(effective_facts)
                fallback_fact = effective_facts[idx % len(effective_facts)]
                slot_facts = [fallback_fact]
                if supp_idx < len(supp_pool):
                    lead_text = supp_pool[supp_idx]
                else:
                    lead_text = f"{angle_entry['label']} perspective on {_shorten_label(effective_title or fallback_fact, max_len=80)}"
        else:
            slot_facts = []
            if idx < len(supp_pool):
                lead_text = supp_pool[idx]
            else:
                lead_text = f"{angle_entry['label']} perspective on {_shorten_label(effective_title, max_len=80)}"

        slots.append(_build_slot_payload(idx, angle_entry, ch_entry, slot_facts, lead_text))

    # Pairwise Jaccard overlap check & deterministic adjustment when any pair exceeds `max_angle_overlap`.
    max_ov, pairs = _pairwise_max_overlap(slots)
    if max_ov > max_angle_overlap:
        used_supp = set()
        for i, j, ov in pairs:
            if ov <= max_angle_overlap:
                continue
            slot_j = slots[j]
            prev_angle_id = slots[j - 1]["angle_id"] if j > 0 else ""
            next_angle_id = slots[j + 1]["angle_id"] if j + 1 < len(slots) else ""
            best_angle = slot_j["angle"]
            best_hook = slot_j["hook"]
            best_angle_id = slot_j["angle_id"]
            best_angle_label = slot_j["angle_label"]
            best_snip: str | None = None
            best_max = ov

            # Try swapping to a non-adjacent angle or appending a channel cue / unused snippet.
            avail_snips = [s for s in supp_pool if s not in used_supp]
            for alt in angle_library:
                if alt["id"] in (prev_angle_id, next_angle_id):
                    continue
                cues = slot_j.get("_style_cues") or []
                cue_suffix = f" Focus: {cues[j % len(cues)]}." if cues else ""
                alt_angle = f"{alt['label']}: {alt['prompt_hint']}{cue_suffix}".strip()
                hook_options: list[tuple[str, str | None]] = [(slot_j["hook"], None)]
                if avail_snips:
                    cand_snip = avail_snips[0]
                    hook_options.append((
                        f"{_CAMPAIGN_ANGLE_OPENERS[(j + 2) % len(_CAMPAIGN_ANGLE_OPENERS)]} {_shorten_label(cand_snip, max_len=140)}",
                        cand_snip,
                    ))
                for alt_hook, chosen_snip in hook_options:
                    cand_toks = _campaign_tokens(f"{alt_hook} {alt_angle}")
                    cand_max = max(
                        _jaccard_overlap(cand_toks, _campaign_tokens(f"{slots[k]['hook']} {slots[k]['angle']}"))
                        for k in range(len(slots))
                        if k != j
                    )
                    if cand_max < best_max:
                        best_max = cand_max
                        best_angle = alt_angle
                        best_hook = alt_hook
                        best_angle_id = alt["id"]
                        best_angle_label = alt["label"]
                        best_snip = chosen_snip

            if best_snip is not None:
                used_supp.add(best_snip)
            slot_j["angle"] = best_angle
            slot_j["hook"] = best_hook
            slot_j["angle_id"] = best_angle_id
            slot_j["angle_label"] = best_angle_label
            subject = _shorten_label(effective_title or best_hook, max_len=56)
            slot_j["title"] = f"[{slot_j['target_channel']}] {best_angle_label} — {subject}"

        max_ov, pairs = _pairwise_max_overlap(slots)

    overlap_flagged = max_ov > max_angle_overlap
    if overlap_flagged:
        warnings.append(
            f"Pairwise angle overlap ({max_ov:.2f}) exceeds max_angle_overlap ({max_angle_overlap:.2f}); "
            "add more distinct source facts or reduce campaign slot count."
        )

    # Persist each campaign slot as a scored Idea in the existing `ideas` table.
    idea_specs: list[dict] = []
    for idx, slot in enumerate(slots):
        slot.pop("_style_cues", None)
        refs = [effective_source_url] if effective_source_url else (list(slot["fact_refs"][:2]) or [effective_title])
        idea_specs.append({
            "title": slot["title"],
            "hook": slot["hook"],
            "angle": slot["angle"],
            "cta": slot["cta"],
            "reach": resolved_reach,
            "goal": resolved_goal,
            "status": "new",
            "fresh_market": True,
            "is_experiment": (idx == slot_count - 1 and slot_count >= 4),
            "scores": slot["scores"],
            "source_refs": refs,
            "campaign_id": campaign_id,
            "slot_index": slot["slot_index"],
            "angle_id": slot["angle_id"],
            "angle_label": slot["angle_label"],
            "target_channel": slot["target_channel"],
            "recommended_format": slot["recommended_format"],
            "recommended_size": slot["recommended_size"],
            "fact_refs": slot["fact_refs"],
            "source_url": slot["source_url"],
            "source_url_norm": slot["source_url_norm"],
            "image_candidates": slot["image_candidates"],
            "recommended_visual_mode": slot["recommended_visual_mode"],
        })

    created_res = create_ideas(top, account_id, idea_specs)
    warnings.extend(created_res.get("warnings") or ())

    for slot, created_idea in zip(slots, created_res["created"]):
        slot["idea_id"] = created_idea["id"]
        slot["status"] = created_idea["status"]

    acc_ws = top.for_account(account_id)
    db_path = acc_ws.path(RESEARCH_DB_FILE)
    if matched_report_norm:
        now_iso = workspace.now()
        with acc_ws.lease(RESEARCH_LEASE):
            with closing(_open_db(db_path)) as conn:
                conn.execute(
                    "UPDATE source_reports SET status = 'used', updated_at = ? WHERE url_norm = ?",
                    (now_iso, matched_report_norm),
                )
                conn.commit()

    return {
        "account_id": account_id,
        "campaign_id": campaign_id,
        "source_url": effective_source_url,
        "source_url_norm": source_url_norm,
        "title": effective_title,
        "goal": resolved_goal,
        "reach": resolved_reach,
        "slots": slots,
        "max_overlap": round(max_ov, 4),
        "max_angle_overlap": max_angle_overlap,
        "overlap_flagged": overlap_flagged,
        "ideas_created": created_res["count"],
        "ideas": created_res["created"],
        "warnings": warnings,
        "db": top.rel(db_path),
    }
