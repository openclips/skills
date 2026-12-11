"""Pure I/O CSV performance importer and platform column normalizer.

Zero imports from `core/`. Detects organic, static, and paid platform export headers (`meta_ig`,
`tiktok`, `youtube_studio`, `meta_ads`, `tiktok_ads`, `linkedin`, `x_twitter`, `postiz`, `trypost`,
`generic`), handles UTF-8 BOM, comma and semicolon delimiters, percentage strings, currency strings,
and `mm:ss` / `hh:mm:ss` durations, and returns normalized canonical KPI dicts.
"""
from __future__ import annotations

import csv
import io
import json
import math
from pathlib import Path
import re

SUPPORTED_SOURCES = (
    "meta_ig",
    "tiktok",
    "youtube_studio",
    "meta_ads",
    "tiktok_ads",
    "linkedin",
    "x_twitter",
    "postiz",
    "trypost",
    "generic",
)

_DEFAULT_CHANNELS: dict[str, str] = {
    "meta_ig": "instagram",
    "tiktok": "tiktok",
    "youtube_studio": "youtube",
    "meta_ads": "meta_ads",
    "tiktok_ads": "tiktok_ads",
    "linkedin": "linkedin",
    "x_twitter": "x-twitter",
    "postiz": "",
    "trypost": "",
    "generic": "",
}

_NULL_TOKENS: frozenset[str] = frozenset({
    "", "-", "--", "—", "n/a", "na", "null", "none", "nan",
})

# Header normalization helper.
def _norm_header(header: str) -> str:
    cleaned = str(header or "").lstrip("\ufeff").strip().lower()
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned


def _norm_slug(header: str) -> str:
    cleaned = _norm_header(header)
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned


# --- Value Parsers -------------------------------------------------------------------------------

def _parse_numeric_raw(raw: str) -> float | None:
    text = raw.strip()
    if text.lower() in _NULL_TOKENS:
        return None
    # Strip trailing K / M shorthand (e.g. "12.5K", "1.2M").
    mult = 1.0
    m_suffix = re.fullmatch(r"(-?[\d.,]+)\s*([km])\b", text, flags=re.IGNORECASE)
    if m_suffix:
        text = m_suffix.group(1)
        mult = 1_000.0 if m_suffix.group(2).lower() == "k" else 1_000_000.0

    # Distinguish European "1.234,56" / "42,5" / "0,025" from US "1,234.56" / "1,234".
    if re.fullmatch(r"-?[1-9]\d{0,2}(?:,\d{3})+(?:\.\d+)?", text):
        text = text.replace(",", "")
    elif "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif re.fullmatch(r"-?\d+,\d+", text):
        text = text.replace(",", ".")

    try:
        val = float(text) * mult
    except ValueError:
        return None
    return val if math.isfinite(val) else None


def parse_number(value) -> float | None:
    """Parse a plain count or metric value (handles thousands separators, K/M shorthand, blanks)."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    return _parse_numeric_raw(str(value))


def parse_currency(value) -> float | None:
    """Parse a currency string such as `$12.40`, `€1.234,56`, or `USD 18.50`."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    text = str(value).strip()
    if text.lower() in _NULL_TOKENS:
        return None
    text = re.sub(r"[$€£¥]", "", text)
    text = re.sub(r"\b(?:USD|EUR|GBP|CAD|AUD|RSD|BAM|HRK)\b", "", text, flags=re.IGNORECASE)
    text = text.replace(" ", "").strip()
    return _parse_numeric_raw(text)


def parse_percent(value, *, scale_100: bool = False, allow_above_one: bool = False) -> float | None:
    """Parse a percentage or ratio into a decimal ratio (`"42.5%" -> 0.425`).

    When `scale_100` is True (for platform columns exported on a 0..100 percent scale such as
    YouTube `Average percentage viewed (%)` or Meta Ads `CTR (all)`), bare numbers without `%`
    are also divided by 100.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            return None
        num = float(value)
        if scale_100:
            return num / 100.0
        if not allow_above_one and 1.0 < num <= 100.0:
            return num / 100.0
        if allow_above_one and num > 10.0:
            return num / 100.0
        return num

    text = str(value).strip()
    if text.lower() in _NULL_TOKENS:
        return None
    has_pct = text.endswith("%")
    if has_pct:
        text = text[:-1].strip()
    num = _parse_numeric_raw(text)
    if num is None:
        return None
    if has_pct or scale_100:
        return num / 100.0
    if not allow_above_one and 1.0 < num <= 100.0:
        return num / 100.0
    if allow_above_one and num > 10.0:
        return num / 100.0
    return num


def parse_duration(value) -> float | None:
    """Parse `mm:ss`, `hh:mm:ss`, `45s`, or numeric seconds into float seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    text = str(value).strip()
    if text.lower() in _NULL_TOKENS:
        return None
    hms = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2}(?:\.\d+)?)", text)
    if hms:
        return float(int(hms.group(1)) * 3600 + int(hms.group(2)) * 60 + float(hms.group(3)))
    ms = re.fullmatch(r"(\d+):(\d{1,2}(?:\.\d+)?)", text)
    if ms:
        return float(int(ms.group(1)) * 60 + float(ms.group(2)))
    sec_match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(?:s|sec|secs|seconds?)", text, flags=re.IGNORECASE)
    if sec_match:
        return _parse_numeric_raw(sec_match.group(1))
    min_match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(?:m|min|mins?)", text, flags=re.IGNORECASE)
    if min_match:
        val = _parse_numeric_raw(min_match.group(1))
        return val * 60.0 if val is not None else None
    return _parse_numeric_raw(text)


# --- Source Auto-Detection -----------------------------------------------------------------------

_META_ADS_SIGNALS: frozenset[str] = frozenset({
    "amount spent",
    "amount spent (usd)",
    "amount spent (eur)",
    "purchase roas",
    "purchase roas (return on ad spend)",
    "cost per result",
    "cost per results",
    "cost per purchase",
    "ctr (all)",
    "ctr (link click-through rate)",
    "cpc (cost per link click)",
    "cpm (cost per 1,000 impressions)",
    "ad set name",
    "ad set id",
    "3-second video plays",
    "thruplays",
    "thumbstop rate",
})

_TIKTOK_ADS_SIGNALS: frozenset[str] = frozenset({
    "ad group name",
    "ad group id",
    "total cost",
    "2-second video views",
    "6-second video views",
    "video play actions",
    "clicks (destination)",
    "ctr (destination)",
    "cpc (destination)",
    "conversion rate (cvr)",
    "cost per conversion",
    "cost per acquisition",
    "complete payment roas",
    "total complete payment value",
    "paid likes",
    "paid shares",
    "paid followers",
})

_YOUTUBE_SIGNALS: frozenset[str] = frozenset({
    "video publish time",
    "average percentage viewed (%)",
    "average percentage viewed",
    "average view duration",
    "viewed vs. swiped away",
    "viewed (vs. swiped away)",
    "viewed (vs. swiped away) (%)",
    "stayed to watch",
    "stayed to watch (%)",
    "impressions click-through rate (%)",
    "impressions click-through rate",
    "watch time (hours)",
})

_META_IG_SIGNALS: frozenset[str] = frozenset({
    "accounts reached",
    "reels plays",
    "initial plays",
    "3-second video views",
    "ig_post_id",
    "ig_media_id",
    "account username",
    "post type",
})

_TIKTOK_ORGANIC_SIGNALS: frozenset[str] = frozenset({
    "video link",
    "video views",
    "total play time",
    "average time watched",
    "watched full video",
    "watched full video (%)",
    "full video watched rate",
    "reached audience",
    "new followers",
})

_POSTIZ_SIGNALS: frozenset[str] = frozenset({
    "postiz_id",
    "postiz id",
    "postiz_post_id",
    "postiz post id",
    "integration",
    "integration_name",
    "integration name",
    "provider_identifier",
    "release_id",
})

_TRYPOST_SIGNALS: frozenset[str] = frozenset({
    "trypost_id",
    "trypost id",
    "trypost_post_id",
    "trypost post id",
    "post_bundle_id",
    "post bundle id",
    "workspace_post_id",
    "split_url_clicks",
})

_X_TWITTER_SIGNALS: frozenset[str] = frozenset({
    "tweet id",
    "tweet permalink",
    "tweet text",
    "post text",
    "retweets",
    "url clicks",
    "user profile clicks",
    "detail expands",
    "media engagements",
    "x_post_id",
    "x post id",
})

_LINKEDIN_SIGNALS: frozenset[str] = frozenset({
    "post link",
    "update link",
    "update title",
    "linkedin_post_id",
    "linkedin post id",
    "click through rate (ctr)",
    "click-through rate (ctr)",
    "offsite views",
    "offsite clicks",
    "document clicks",
    "carousel clicks",
    "members reached",
    "unique impressions",
})


def detect_csv_source(headers: list[str]) -> str:
    """Auto-detect export platform (`meta_ig`, `tiktok`, `youtube_studio`, `meta_ads`,
    `tiktok_ads`, `linkedin`, `x_twitter`, `postiz`, `trypost`, or `generic`) from CSV headers."""
    normed = {_norm_header(h) for h in headers if _norm_header(h)}
    slugs = {_norm_slug(h) for h in headers if _norm_slug(h)}

    # Paid ad managers first (more specific than organic reach/impressions columns).
    if (normed & _META_ADS_SIGNALS) or any(h.startswith("amount spent") for h in normed):
        return "meta_ads"
    if (normed & _TIKTOK_ADS_SIGNALS) or any("tiktok" in h and ("cost" in normed or "spend" in normed or "ad_group_name" in slugs) for h in normed):
        return "tiktok_ads"

    # YouTube Studio (long-form & Shorts).
    if normed & _YOUTUBE_SIGNALS:
        return "youtube_studio"
    if "subscribers" in normed and ({"content", "video", "video title"} & normed):
        return "youtube_studio"

    # TikTok Creator / Studio organic (exclude shared "new followers" when another platform's explicit signals match).
    tiktok_hits = normed & _TIKTOK_ORGANIC_SIGNALS
    if tiktok_hits and (
        tiktok_hits != {"new followers"}
        or not (normed & (_LINKEDIN_SIGNALS | _X_TWITTER_SIGNALS | _POSTIZ_SIGNALS | _TRYPOST_SIGNALS))
    ):
        return "tiktok"
    if "post time" in normed and ({"likes", "shares", "comments"} & normed) and "favorites" in normed:
        return "tiktok"

    # Cross-network publishers (Postiz & TryPost) before single-network heuristics.
    if (normed & _POSTIZ_SIGNALS) or any("postiz" in h for h in normed):
        return "postiz"
    if (normed & _TRYPOST_SIGNALS) or any("trypost" in h for h in normed):
        return "trypost"

    # X / Twitter Analytics (checked before LinkedIn because X exports also include "Post Link").
    if normed & _X_TWITTER_SIGNALS:
        return "x_twitter"
    if "bookmarks" in normed and ({"reposts", "replies", "new follows", "impressions"} & normed) and not ({"accounts reached", "reels plays", "reactions"} & normed):
        return "x_twitter"

    # LinkedIn Analytics (checked before Meta IG because LinkedIn exports also include "Post type").
    if normed & _LINKEDIN_SIGNALS:
        return "linkedin"
    if "reposts" in normed and ({"reactions", "post title", "engagement rate", "impressions"} & normed):
        return "linkedin"

    # Instagram / Meta Business Suite organic.
    if normed & _META_IG_SIGNALS:
        return "meta_ig"
    if ({"permalink", "post id"} & normed) and ({"plays", "reach", "saves", "follows", "profile visits"} & normed):
        return "meta_ig"
    if "publish time" in normed and ({"plays", "reach", "saves", "follows"} & normed):
        return "meta_ig"

    return "generic"


# --- Column Mapping Tables -----------------------------------------------------------------------
# Each entry maps normalized header -> (canonical_field, parser_kind)
# parser_kind: "str", "num", "currency", "duration", "pct", "pct_100", "pct_viewed", "pct_viewed_100", "curve"

_COMMON_ATTRIBUTION_MAP: dict[str, tuple[str, str]] = {
    "post_id": ("post_id", "str"),
    "channel": ("channel", "str"),
    "platform": ("channel", "str"),
    "run_id": ("run_id", "str"),
    "run": ("run_id", "str"),
    "board_id": ("board_id", "str"),
    "board": ("board_id", "str"),
    "style_pack": ("style_pack", "str"),
    "style": ("style_pack", "str"),
    "output_format": ("output_format", "str"),
    "format": ("output_format", "str"),
    "hook_mechanism": ("hook_mechanism", "str"),
    "hook_type": ("hook_mechanism", "str"),
    "goal": ("goal", "str"),
    "topic": ("topic", "str"),
    "published_at": ("published_at", "str"),
    "snapshot_at": ("snapshot_at", "str"),
    "retention_curve": ("retention_curve", "curve"),
    "post_kind": ("post_kind", "str"),
    "post kind": ("post_kind", "str"),
    "content_kind": ("post_kind", "str"),
    "preset_id": ("preset_id", "str"),
    "preset": ("preset_id", "str"),
    "static_preset": ("preset_id", "str"),
    "layout_id": ("layout_id", "str"),
    "layout": ("layout_id", "str"),
    "archetype": ("archetype", "str"),
}

_GENERIC_MAP: dict[str, tuple[str, str]] = {
    **_COMMON_ATTRIBUTION_MAP,
    "id": ("post_id", "str"),
    "title": ("topic", "str"),
    "date": ("published_at", "str"),
    "duration_s": ("duration_s", "duration"),
    "duration": ("duration_s", "duration"),
    "length": ("duration_s", "duration"),
    "views": ("views", "num"),
    "plays": ("views", "num"),
    "reach": ("reach", "num"),
    "impressions": ("impressions", "num"),
    "hook_3s_rate": ("hook_3s_rate", "pct"),
    "hook_rate": ("hook_3s_rate", "pct"),
    "thumbstop_rate": ("hook_3s_rate", "pct"),
    "viewed_vs_swiped": ("viewed_vs_swiped", "pct"),
    "avg_watch_s": ("avg_watch_s", "duration"),
    "avg_watch_time": ("avg_watch_s", "duration"),
    "avg_pct_viewed": ("avg_pct_viewed", "pct_viewed"),
    "avg_view_pct": ("avg_pct_viewed", "pct_viewed"),
    "completion_rate": ("completion_rate", "pct"),
    "likes": ("likes", "num"),
    "comments": ("comments", "num"),
    "shares": ("shares", "num"),
    "sends": ("shares", "num"),
    "saves": ("saves", "num"),
    "bookmarks": ("bookmarks", "num"),
    "reposts": ("reposts", "num"),
    "retweets": ("reposts", "num"),
    "follows": ("follows", "num"),
    "profile_visits": ("profile_visits", "num"),
    "clicks": ("clicks", "num"),
    "link_clicks": ("link_clicks", "num"),
    "outbound_clicks": ("link_clicks", "num"),
    "url_clicks": ("link_clicks", "num"),
    "carousel_swipes": ("carousel_swipes", "num"),
    "carousel swipes": ("carousel_swipes", "num"),
    "swipes": ("carousel_swipes", "num"),
    "slide_swipes": ("carousel_swipes", "num"),
    "carousel_last_slide_views": ("carousel_last_slide_views", "num"),
    "carousel last slide views": ("carousel_last_slide_views", "num"),
    "last_slide_views": ("carousel_last_slide_views", "num"),
    "last slide views": ("carousel_last_slide_views", "num"),
    "swipe_completion_rate": ("swipe_completion_rate", "pct"),
    "save_per_reach": ("save_per_reach", "pct"),
    "comment_rate": ("comment_rate", "pct"),
    "profile_visit_rate": ("profile_visit_rate", "pct"),
    "repost_rate": ("repost_rate", "pct"),
    "ctr": ("ctr", "pct"),
    "cpc": ("cpc", "currency"),
    "cpm": ("cpm", "currency"),
    "spend": ("spend", "currency"),
    "cost": ("spend", "currency"),
    "leads": ("leads", "num"),
    "conversions": ("conversions", "num"),
    "cvr": ("cvr", "pct"),
    "cpa": ("cpa", "currency"),
    "cpl": ("cpl", "currency"),
    "revenue": ("revenue", "currency"),
    "roas": ("roas", "num"),
    "frequency": ("frequency", "num"),
}

_SOURCE_MAPS: dict[str, dict[str, tuple[str, str]]] = {
    "generic": _GENERIC_MAP,
    "meta_ig": {
        **_GENERIC_MAP,
        "post id": ("post_id", "str"),
        "ig_post_id": ("post_id", "str"),
        "ig_media_id": ("post_id", "str"),
        "permalink": ("post_id", "str"),
        "description": ("topic", "str"),
        "caption": ("topic", "str"),
        "publish time": ("published_at", "str"),
        "duration (sec)": ("duration_s", "duration"),
        "duration (seconds)": ("duration_s", "duration"),
        "reels plays": ("views", "num"),
        "initial plays": ("views", "num"),
        "plays": ("views", "num"),
        "accounts reached": ("reach", "num"),
        "reach": ("reach", "num"),
        "impressions": ("impressions", "num"),
        "3-second video views": ("_plays_3s", "num"),
        "3-second video plays": ("_plays_3s", "num"),
        "3-second retention": ("hook_3s_rate", "pct"),
        "3-second hold rate": ("hook_3s_rate", "pct"),
        "average watch time": ("avg_watch_s", "duration"),
        "average play time": ("avg_watch_s", "duration"),
        "average percentage viewed": ("avg_pct_viewed", "pct_viewed"),
        "completion rate": ("completion_rate", "pct"),
        "likes": ("likes", "num"),
        "comments": ("comments", "num"),
        "shares": ("shares", "num"),
        "sends": ("shares", "num"),
        "saves": ("saves", "num"),
        "follows": ("follows", "num"),
        "profile visits": ("profile_visits", "num"),
        "link clicks": ("clicks", "num"),
    },
    "tiktok": {
        **_GENERIC_MAP,
        "video id": ("post_id", "str"),
        "video link": ("post_id", "str"),
        "video title": ("topic", "str"),
        "post time": ("published_at", "str"),
        "video length": ("duration_s", "duration"),
        "duration": ("duration_s", "duration"),
        "video views": ("views", "num"),
        "reached audience": ("reach", "num"),
        "average time watched": ("avg_watch_s", "duration"),
        "avg. watch time": ("avg_watch_s", "duration"),
        "watched full video": ("completion_rate", "pct"),
        "watched full video (%)": ("completion_rate", "pct_100"),
        "full video watched rate": ("completion_rate", "pct"),
        "3s hold rate": ("hook_3s_rate", "pct"),
        "hook rate": ("hook_3s_rate", "pct"),
        "average percentage watched": ("avg_pct_viewed", "pct_viewed"),
        "likes": ("likes", "num"),
        "comments": ("comments", "num"),
        "shares": ("shares", "num"),
        "favorites": ("saves", "num"),
        "saves": ("saves", "num"),
        "new followers": ("follows", "num"),
        "profile views": ("profile_visits", "num"),
    },
    "youtube_studio": {
        **_GENERIC_MAP,
        "content": ("post_id", "str"),
        "video": ("post_id", "str"),
        "video id": ("post_id", "str"),
        "video title": ("topic", "str"),
        "video publish time": ("published_at", "str"),
        "duration": ("duration_s", "duration"),
        "views": ("views", "num"),
        "impressions": ("impressions", "num"),
        "impressions click-through rate (%)": ("ctr", "pct_100"),
        "impressions click-through rate": ("ctr", "pct_100"),
        "average view duration": ("avg_watch_s", "duration"),
        "average percentage viewed (%)": ("avg_pct_viewed", "pct_viewed_100"),
        "average percentage viewed": ("avg_pct_viewed", "pct_viewed_100"),
        "viewed vs. swiped away": ("viewed_vs_swiped", "pct"),
        "viewed (vs. swiped away)": ("viewed_vs_swiped", "pct"),
        "viewed (vs. swiped away) (%)": ("viewed_vs_swiped", "pct_100"),
        "stayed to watch": ("viewed_vs_swiped", "pct"),
        "stayed to watch (%)": ("viewed_vs_swiped", "pct_100"),
        "likes": ("likes", "num"),
        "comments": ("comments", "num"),
        "shares": ("shares", "num"),
        "subscribers": ("follows", "num"),
    },
    "meta_ads": {
        **_GENERIC_MAP,
        "ad id": ("post_id", "str"),
        "ad name": ("_ad_name", "str"),
        "reporting starts": ("published_at", "str"),
        "reporting ends": ("snapshot_at", "str"),
        "day": ("published_at", "str"),
        "impressions": ("impressions", "num"),
        "reach": ("reach", "num"),
        "frequency": ("frequency", "num"),
        "amount spent": ("spend", "currency"),
        "amount spent (usd)": ("spend", "currency"),
        "amount spent (eur)": ("spend", "currency"),
        "amount spent (gbp)": ("spend", "currency"),
        "link clicks": ("clicks", "num"),
        "clicks (all)": ("_clicks_all", "num"),
        "ctr (link click-through rate)": ("ctr", "pct_100"),
        "ctr (all)": ("_ctr_all", "pct_100"),
        "cpc (cost per link click)": ("cpc", "currency"),
        "cpc (all)": ("_cpc_all", "currency"),
        "cpm (cost per 1,000 impressions)": ("cpm", "currency"),
        "cpm (cost per 1000 impressions)": ("cpm", "currency"),
        "3-second video plays": ("_plays_3s", "num"),
        "thumbstop rate": ("hook_3s_rate", "pct"),
        "video plays at 100%": ("_plays_100", "num"),
        "thruplays": ("_thruplays", "num"),
        "video average play time": ("avg_watch_s", "duration"),
        "leads": ("leads", "num"),
        "purchases": ("conversions", "num"),
        "results": ("_results", "num"),
        "cost per purchase": ("cpa", "currency"),
        "cost per result": ("_cost_per_result", "currency"),
        "cost per results": ("_cost_per_result", "currency"),
        "cost per lead": ("cpl", "currency"),
        "purchase conversion value": ("revenue", "currency"),
        "purchase roas": ("roas", "num"),
        "purchase roas (return on ad spend)": ("roas", "num"),
        "post reactions": ("likes", "num"),
        "post comments": ("comments", "num"),
        "post shares": ("shares", "num"),
        "post saves": ("saves", "num"),
    },
    "tiktok_ads": {
        **_GENERIC_MAP,
        "ad id": ("post_id", "str"),
        "ad name": ("_ad_name", "str"),
        "stat time": ("published_at", "str"),
        "date": ("published_at", "str"),
        "total cost": ("spend", "currency"),
        "cost": ("spend", "currency"),
        "impressions": ("impressions", "num"),
        "reach": ("reach", "num"),
        "frequency": ("frequency", "num"),
        "clicks (destination)": ("clicks", "num"),
        "clicks": ("_clicks_all", "num"),
        "ctr (destination)": ("ctr", "pct_100"),
        "ctr": ("_ctr_all", "pct_100"),
        "cpc (destination)": ("cpc", "currency"),
        "cpc": ("_cpc_all", "currency"),
        "cpm": ("cpm", "currency"),
        "video views": ("views", "num"),
        "video play actions": ("views", "num"),
        "2-second video views": ("_plays_2s", "num"),
        "6-second video views": ("_plays_6s", "num"),
        "video views at 100%": ("_plays_100", "num"),
        "average play time per video view": ("avg_watch_s", "duration"),
        "conversions": ("conversions", "num"),
        "results": ("_results", "num"),
        "leads": ("leads", "num"),
        "cost per conversion": ("cpa", "currency"),
        "cost per acquisition": ("cpa", "currency"),
        "cost per lead": ("cpl", "currency"),
        "conversion rate (cvr)": ("cvr", "pct_100"),
        "total complete payment value": ("revenue", "currency"),
        "complete payment roas": ("roas", "num"),
        "paid likes": ("likes", "num"),
        "paid comments": ("comments", "num"),
        "paid shares": ("shares", "num"),
        "paid followers": ("follows", "num"),
    },
    "linkedin": {
        **_GENERIC_MAP,
        "post id": ("post_id", "str"),
        "linkedin_post_id": ("post_id", "str"),
        "linkedin post id": ("post_id", "str"),
        "post link": ("post_id", "str"),
        "update link": ("post_id", "str"),
        "post title": ("topic", "str"),
        "update title": ("topic", "str"),
        "created date": ("published_at", "str"),
        "published date": ("published_at", "str"),
        "date": ("published_at", "str"),
        "content type": ("post_kind", "str"),
        "post type": ("post_kind", "str"),
        "impressions": ("impressions", "num"),
        "unique impressions": ("reach", "num"),
        "members reached": ("reach", "num"),
        "reach": ("reach", "num"),
        "views": ("views", "num"),
        "clicks": ("clicks", "num"),
        "link clicks": ("link_clicks", "num"),
        "offsite clicks": ("link_clicks", "num"),
        "document clicks": ("carousel_swipes", "num"),
        "carousel clicks": ("carousel_swipes", "num"),
        "carousel swipes": ("carousel_swipes", "num"),
        "carousel last slide views": ("carousel_last_slide_views", "num"),
        "last slide views": ("carousel_last_slide_views", "num"),
        "click through rate (ctr)": ("ctr", "pct"),
        "click-through rate (ctr)": ("ctr", "pct"),
        "reactions": ("likes", "num"),
        "likes": ("likes", "num"),
        "comments": ("comments", "num"),
        "reposts": ("reposts", "num"),
        "shares": ("shares", "num"),
        "saves": ("saves", "num"),
        "bookmarks": ("bookmarks", "num"),
        "follows": ("follows", "num"),
        "new followers": ("follows", "num"),
        "profile views": ("profile_visits", "num"),
        "profile visits": ("profile_visits", "num"),
    },
    "x_twitter": {
        **_GENERIC_MAP,
        "tweet id": ("post_id", "str"),
        "post id": ("post_id", "str"),
        "x_post_id": ("post_id", "str"),
        "x post id": ("post_id", "str"),
        "tweet permalink": ("post_id", "str"),
        "post link": ("post_id", "str"),
        "tweet text": ("topic", "str"),
        "post text": ("topic", "str"),
        "time": ("published_at", "str"),
        "date": ("published_at", "str"),
        "created at": ("published_at", "str"),
        "post type": ("post_kind", "str"),
        "content type": ("post_kind", "str"),
        "impressions": ("impressions", "num"),
        "reach": ("reach", "num"),
        "media views": ("views", "num"),
        "likes": ("likes", "num"),
        "replies": ("comments", "num"),
        "comments": ("comments", "num"),
        "retweets": ("reposts", "num"),
        "reposts": ("reposts", "num"),
        "shares": ("shares", "num"),
        "bookmarks": ("bookmarks", "num"),
        "saves": ("saves", "num"),
        "url clicks": ("link_clicks", "num"),
        "link clicks": ("link_clicks", "num"),
        "clicks": ("clicks", "num"),
        "user profile clicks": ("profile_visits", "num"),
        "profile visits": ("profile_visits", "num"),
        "new follows": ("follows", "num"),
        "follows": ("follows", "num"),
    },
    "postiz": {
        **_GENERIC_MAP,
        "postiz_id": ("post_id", "str"),
        "postiz id": ("post_id", "str"),
        "postiz_post_id": ("post_id", "str"),
        "postiz post id": ("post_id", "str"),
        "post id": ("post_id", "str"),
        "integration": ("channel", "str"),
        "integration_name": ("channel", "str"),
        "integration name": ("channel", "str"),
        "provider_identifier": ("channel", "str"),
        "network": ("channel", "str"),
        "publish_date": ("published_at", "str"),
        "publish date": ("published_at", "str"),
        "content": ("topic", "str"),
        "caption": ("topic", "str"),
        "post type": ("post_kind", "str"),
        "content type": ("post_kind", "str"),
        "impressions": ("impressions", "num"),
        "reach": ("reach", "num"),
        "views": ("views", "num"),
        "clicks": ("clicks", "num"),
        "link clicks": ("link_clicks", "num"),
        "reactions": ("likes", "num"),
        "likes": ("likes", "num"),
        "replies": ("comments", "num"),
        "comments": ("comments", "num"),
        "shares": ("shares", "num"),
        "reposts": ("reposts", "num"),
        "saves": ("saves", "num"),
        "bookmarks": ("bookmarks", "num"),
        "follows": ("follows", "num"),
        "profile visits": ("profile_visits", "num"),
        "carousel swipes": ("carousel_swipes", "num"),
        "carousel last slide views": ("carousel_last_slide_views", "num"),
    },
    "trypost": {
        **_GENERIC_MAP,
        "trypost_id": ("post_id", "str"),
        "trypost id": ("post_id", "str"),
        "trypost_post_id": ("post_id", "str"),
        "trypost post id": ("post_id", "str"),
        "post_bundle_id": ("post_id", "str"),
        "post bundle id": ("post_id", "str"),
        "workspace_post_id": ("post_id", "str"),
        "post id": ("post_id", "str"),
        "network": ("channel", "str"),
        "posted_at": ("published_at", "str"),
        "caption": ("topic", "str"),
        "post type": ("post_kind", "str"),
        "content type": ("post_kind", "str"),
        "impressions": ("impressions", "num"),
        "reach": ("reach", "num"),
        "views": ("views", "num"),
        "clicks": ("clicks", "num"),
        "link clicks": ("link_clicks", "num"),
        "split_url_clicks": ("link_clicks", "num"),
        "reactions": ("likes", "num"),
        "likes": ("likes", "num"),
        "replies": ("comments", "num"),
        "comments": ("comments", "num"),
        "shares": ("shares", "num"),
        "reposts": ("reposts", "num"),
        "saves": ("saves", "num"),
        "bookmarks": ("bookmarks", "num"),
        "follows": ("follows", "num"),
        "profile visits": ("profile_visits", "num"),
        "carousel swipes": ("carousel_swipes", "num"),
        "carousel last slide views": ("carousel_last_slide_views", "num"),
    },
}


def _sniff_delimiter(text: str) -> str:
    first_line = ""
    for line in text.splitlines():
        if line.strip():
            first_line = line
            break
    if not first_line:
        return ","
    # Count delimiters outside double quotes on the header line.
    counts = {",": 0, ";": 0, "\t": 0}
    in_quotes = False
    for ch in first_line:
        if ch == '"':
            in_quotes = not in_quotes
        elif not in_quotes and ch in counts:
            counts[ch] += 1
    if counts[";"] > counts[","] and counts[";"] >= counts["\t"]:
        return ";"
    if counts["\t"] > counts[","] and counts["\t"] > counts[";"]:
        return "\t"
    return ","


def _parse_value(raw_val: str, kind: str):
    if kind == "str":
        return str(raw_val or "").strip()
    if kind == "num":
        return parse_number(raw_val)
    if kind == "currency":
        return parse_currency(raw_val)
    if kind == "duration":
        return parse_duration(raw_val)
    if kind == "pct":
        return parse_percent(raw_val, scale_100=False, allow_above_one=False)
    if kind == "pct_100":
        return parse_percent(raw_val, scale_100=True, allow_above_one=False)
    if kind == "pct_viewed":
        return parse_percent(raw_val, scale_100=False, allow_above_one=True)
    if kind == "pct_viewed_100":
        return parse_percent(raw_val, scale_100=True, allow_above_one=True)
    if kind == "curve":
        text = str(raw_val or "").strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except ValueError:
            return None
        return parsed if isinstance(parsed, list) else None
    return raw_val


def _lookup_mapping(header: str, mapping: dict[str, tuple[str, str]]) -> tuple[str, str] | None:
    norm = _norm_header(header)
    if norm in mapping:
        return mapping[norm]
    slug = _norm_slug(header)
    if slug in mapping:
        return mapping[slug]
    # Handle currency-parameterized Meta headers like "amount spent (cad)".
    if norm.startswith("amount spent"):
        return ("spend", "currency")
    return None


def _finalize_row(rec: dict, helpers: dict, *, source: str, default_channel: str) -> dict:
    out = dict(rec)
    if not out.get("post_id") and helpers.get("_ad_name"):
        out["post_id"] = helpers["_ad_name"]
    if not out.get("topic") and helpers.get("_ad_name"):
        out["topic"] = helpers["_ad_name"]

    if out.get("clicks") is None and helpers.get("_clicks_all") is not None:
        out["clicks"] = helpers["_clicks_all"]
    if out.get("ctr") is None and helpers.get("_ctr_all") is not None:
        out["ctr"] = helpers["_ctr_all"]
    if out.get("cpc") is None and helpers.get("_cpc_all") is not None:
        out["cpc"] = helpers["_cpc_all"]
    if out.get("conversions") is None and helpers.get("_results") is not None:
        out["conversions"] = helpers["_results"]
    if out.get("cpa") is None and helpers.get("_cost_per_result") is not None:
        out["cpa"] = helpers["_cost_per_result"]

    # Derive hook_3s_rate from 3s / 2s / 6s video plays when available.
    if out.get("hook_3s_rate") is None:
        plays_3s = helpers.get("_plays_3s")
        if plays_3s is None:
            plays_3s = helpers.get("_plays_2s")
        if plays_3s is None:
            plays_3s = helpers.get("_plays_6s")
        denom = out.get("impressions") if source in ("meta_ads", "tiktok_ads") else out.get("views")
        if not denom:
            denom = out.get("views") or out.get("impressions") or out.get("reach")
        if plays_3s is not None and denom and denom > 0:
            out["hook_3s_rate"] = round(plays_3s / denom, 6)

    # Derive completion_rate from 100% plays / ThruPlays when available.
    if out.get("completion_rate") is None:
        p100 = helpers.get("_plays_100")
        if p100 is None:
            p100 = helpers.get("_thruplays")
        denom = out.get("views") or out.get("impressions")
        if p100 is not None and denom and denom > 0:
            out["completion_rate"] = round(p100 / denom, 6)

    if not out.get("channel"):
        out["channel"] = default_channel or _DEFAULT_CHANNELS.get(source, "")
    return out


def parse_csv_text(
    csv_text: str,
    *,
    source: str = "auto",
    default_channel: str = "",
) -> list[dict]:
    """Parse raw CSV text into normalized canonical KPI dicts."""
    cleaned = str(csv_text or "").lstrip("\ufeff")
    if not cleaned.strip():
        return []

    delimiter = _sniff_delimiter(cleaned)
    reader = csv.DictReader(io.StringIO(cleaned), delimiter=delimiter)
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        return []

    resolved_source = detect_csv_source(headers) if source == "auto" else source
    if resolved_source not in _SOURCE_MAPS:
        raise ValueError(
            f"Unsupported CSV source `{resolved_source}`. Use `auto` or one of: {', '.join(SUPPORTED_SOURCES)}."
        )
    mapping = _SOURCE_MAPS[resolved_source]

    results: list[dict] = []
    for raw_row in reader:
        if not any(str(v or "").strip() for v in raw_row.values()):
            continue
        rec: dict = {}
        helpers: dict = {}
        for header, cell in raw_row.items():
            if header is None:
                continue
            target = _lookup_mapping(header, mapping)
            if target is None:
                continue
            field, kind = target
            parsed = _parse_value(cell, kind)
            if parsed is None or parsed == "":
                continue
            if field.startswith("_"):
                helpers[field] = parsed
            elif field not in rec:
                rec[field] = parsed

        # Skip YouTube Studio's aggregate "Total" summary row.
        if resolved_source == "youtube_studio" and str(rec.get("post_id") or "").strip().lower() == "total":
            continue
        if not rec and not helpers:
            continue
        results.append(_finalize_row(rec, helpers, source=resolved_source, default_channel=default_channel))

    return results


def parse_csv_file(
    path: Path,
    *,
    source: str = "auto",
    default_channel: str = "",
) -> list[dict]:
    """Read a CSV file from disk (handling UTF-8 with or without BOM) and normalize rows."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8-sig")
    return parse_csv_text(text, source=source, default_channel=default_channel)
