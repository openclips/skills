"""Optional read-only OAuth/API performance fetchers for Instagram Insights, YouTube Analytics,
and Meta Ads Insights.

Pure I/O adapter: ZERO imports from `core/`. Routes every read-only GET call through
`adapters.network.request` (matching the single network seal), validates required environment
tokens (`IG_ACCESS_TOKEN`, `YOUTUBE_ACCESS_TOKEN`, `META_ADS_ACCESS_TOKEN`) without ever
exposing token values in error messages, and returns normalized canonical KPI dicts.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
import urllib.parse

from adapters import env as adapter_env, network

IG_TOKEN_ENV = "IG_ACCESS_TOKEN"
YOUTUBE_TOKEN_ENV = "YOUTUBE_ACCESS_TOKEN"
META_ADS_TOKEN_ENV = "META_ADS_ACCESS_TOKEN"

GRAPH_API_BASE = "https://graph.facebook.com/v21.0"
YOUTUBE_ANALYTICS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"

DEFAULT_TIMEOUT_S = 30


class ConnectorConfigError(RuntimeError):
    """Raised when a required OAuth token or source identifier is missing."""


class ConnectorHttpError(RuntimeError):
    """Raised when an upstream read-only analytics API returns a non-2xx or malformed response."""

    def __init__(self, status: int, source: str, detail: str):
        super().__init__(f"{source} API request failed (HTTP {status}): {detail[:300]}")
        self.status = status
        self.source = source
        self.detail = detail


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_token(env_name: str, explicit_token: str | None = None) -> str:
    if explicit_token and str(explicit_token).strip():
        return str(explicit_token).strip()
    val = os.environ.get(env_name) or adapter_env.get(env_name)
    if not val or not val.strip():
        raise ConnectorConfigError(
            f"{env_name} is not set. Export {env_name} or add it to `.env` to fetch read-only performance insights."
        )
    return val.strip()


def _to_float(val) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _get_json(url: str, *, headers: dict[str, str] | None = None, source: str, timeout: int = DEFAULT_TIMEOUT_S) -> dict:
    req_headers = {"Accept": "application/json", **(headers or {})}
    try:
        status, _, body = network.request("GET", url, headers=req_headers, timeout=timeout)
    except (*network.TRANSIENT, OSError) as exc:
        detail = str(getattr(exc, "reason", None) or exc)
        raise ConnectorHttpError(0, source, detail) from None

    if not (200 <= int(status) < 300):
        raise ConnectorHttpError(int(status), source, body.decode("utf-8", errors="replace"))
    try:
        decoded = json.loads(body.decode("utf-8")) if body else {}
    except ValueError as exc:
        raise ConnectorHttpError(int(status), source, f"invalid JSON response: {exc}") from None
    if not isinstance(decoded, dict):
        raise ConnectorHttpError(int(status), source, "expected top-level JSON object")
    return decoded


def _extract_ig_insights_map(item: dict) -> dict[str, float]:
    metrics: dict[str, float] = {}
    insights = item.get("insights")
    entries = insights.get("data", []) if isinstance(insights, dict) else (insights if isinstance(insights, list) else [])
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip().lower()
        if not name:
            continue
        values = entry.get("values")
        raw_val = None
        if isinstance(values, list) and values and isinstance(values[0], dict):
            raw_val = values[0].get("value")
        elif "value" in entry:
            raw_val = entry.get("value")
        num = _to_float(raw_val)
        if num is not None:
            metrics[name] = num
    return metrics


def fetch_ig_insights(
    *,
    account_ref: str = "",
    media_ids: list[str] | None = None,
    limit: int = 25,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> list[dict]:
    """Fetch read-only Instagram media insights via Graph API and normalize to canonical KPI dicts."""
    access_token = _require_token(IG_TOKEN_ENV, token)
    if not account_ref and not media_ids:
        raise ConnectorConfigError("Provide `account_ref` (IG business account ID) or `media_ids` for fetch_ig_insights.")

    headers = {"Authorization": f"Bearer {access_token}"}
    snapshot_at = _utc_now()
    raw_items: list[dict] = []

    if media_ids:
        fields = (
            "id,caption,timestamp,media_type,permalink,like_count,comments_count,"
            "insights.metric(plays,views,reach,impressions,saved,shares,follows,profile_visits,ig_reels_avg_watch_time)"
        )
        for mid in media_ids:
            query = urllib.parse.urlencode({"fields": fields})
            url = f"{GRAPH_API_BASE}/{urllib.parse.quote(str(mid), safe='')}?{query}"
            raw_items.append(_get_json(url, headers=headers, source="meta_ig", timeout=timeout))
    else:
        fields = (
            "id,caption,timestamp,media_type,permalink,like_count,comments_count,"
            "insights.metric(plays,views,reach,impressions,saved,shares,follows,profile_visits,ig_reels_avg_watch_time)"
        )
        query = urllib.parse.urlencode({"fields": fields, "limit": str(int(limit))})
        url = f"{GRAPH_API_BASE}/{urllib.parse.quote(str(account_ref), safe='')}/media?{query}"
        payload = _get_json(url, headers=headers, source="meta_ig", timeout=timeout)
        raw_items = [item for item in (payload.get("data") or []) if isinstance(item, dict)]

    normalized: list[dict] = []
    for item in raw_items:
        m = _extract_ig_insights_map(item)
        views = m.get("plays") if "plays" in m else m.get("views")
        avg_watch_ms = m.get("ig_reels_avg_watch_time")
        avg_watch_s = (avg_watch_ms / 1000.0) if (avg_watch_ms is not None and avg_watch_ms > 300) else avg_watch_ms
        rec: dict = {
            "post_id": str(item.get("id") or item.get("permalink") or ""),
            "channel": "instagram",
            "topic": str(item.get("caption") or "").strip()[:160],
            "published_at": str(item.get("timestamp") or ""),
            "duration_s": _to_float(item.get("duration_s") or item.get("video_duration")),
            "views": views,
            "reach": m.get("reach"),
            "impressions": m.get("impressions"),
            "avg_watch_s": avg_watch_s,
            "likes": _to_float(item.get("like_count")) if item.get("like_count") is not None else m.get("likes"),
            "comments": _to_float(item.get("comments_count")) if item.get("comments_count") is not None else m.get("comments"),
            "shares": m.get("shares"),
            "saves": m.get("saved") if "saved" in m else m.get("saves"),
            "follows": m.get("follows"),
            "profile_visits": m.get("profile_visits"),
            "snapshot_at": snapshot_at,
        }
        if "plays_3s" in m and views and views > 0:
            rec["hook_3s_rate"] = round(m["plays_3s"] / views, 6)
        normalized.append({k: v for k, v in rec.items() if v is not None and v != ""})
    return normalized


def fetch_youtube_analytics(
    *,
    channel_id: str = "MINE",
    start_date: str = "",
    end_date: str = "",
    max_results: int = 25,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> list[dict]:
    """Fetch read-only YouTube Analytics report rows and normalize to canonical KPI dicts."""
    access_token = _require_token(YOUTUBE_TOKEN_ENV, token)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    start = start_date or "2024-01-01"
    end = end_date or today
    if channel_id is None or (isinstance(channel_id, str) and not channel_id.strip()):
        chan_clean = "MINE"
    elif isinstance(channel_id, str):
        chan_clean = channel_id.strip()
    else:
        raise ValueError(f"`channel_id` must be a string; got {type(channel_id).__name__}")
    ids_param = "channel==MINE" if chan_clean.upper() == "MINE" else f"channel=={chan_clean}"

    params = {
        "ids": ids_param,
        "startDate": start,
        "endDate": end,
        "dimensions": "video",
        "metrics": "views,averageViewDuration,averageViewPercentage,likes,comments,shares,subscribersGained",
        "sort": "-views",
        "maxResults": str(int(max_results)),
    }
    url = f"{YOUTUBE_ANALYTICS_URL}?{urllib.parse.urlencode(params)}"
    payload = _get_json(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
        source="youtube_analytics",
        timeout=timeout,
    )

    col_headers = [
        str(col.get("name") or "")
        for col in (payload.get("columnHeaders") or [])
        if isinstance(col, dict)
    ]
    rows = payload.get("rows") or []
    snapshot_at = _utc_now()

    normalized: list[dict] = []
    for raw_row in rows:
        if not isinstance(raw_row, (list, tuple)) or not col_headers:
            continue
        row_map = dict(zip(col_headers, raw_row))
        avg_pct = _to_float(row_map.get("averageViewPercentage"))
        if avg_pct is not None and avg_pct > 3.0:
            avg_pct = avg_pct / 100.0
        ctr_raw = _to_float(row_map.get("impressionsClickThroughRate"))
        if ctr_raw is not None and ctr_raw > 1.0:
            ctr_raw = ctr_raw / 100.0
        vvs_raw = _to_float(row_map.get("viewedVsSwiped") or row_map.get("stayedToWatch"))
        if vvs_raw is not None and vvs_raw > 1.0:
            vvs_raw = vvs_raw / 100.0

        rec: dict = {
            "post_id": str(row_map.get("video") or ""),
            "channel": "youtube",
            "duration_s": _to_float(row_map.get("duration") or row_map.get("durationSeconds")),
            "views": _to_float(row_map.get("views")),
            "impressions": _to_float(row_map.get("impressions")),
            "ctr": ctr_raw,
            "viewed_vs_swiped": vvs_raw,
            "avg_watch_s": _to_float(row_map.get("averageViewDuration")),
            "avg_pct_viewed": avg_pct,
            "likes": _to_float(row_map.get("likes")),
            "comments": _to_float(row_map.get("comments")),
            "shares": _to_float(row_map.get("shares")),
            "follows": _to_float(row_map.get("subscribersGained")),
            "snapshot_at": snapshot_at,
        }
        if rec["post_id"]:
            normalized.append({k: v for k, v in rec.items() if v is not None and v != ""})
    return normalized


def _sum_meta_actions(actions, target_types: tuple[str, ...]) -> float | None:
    if not isinstance(actions, list):
        return None
    total = 0.0
    found = False
    for entry in actions:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("action_type") or "") in target_types:
            val = _to_float(entry.get("value"))
            if val is not None:
                total += val
                found = True
    return total if found else None


def fetch_meta_ads_insights(
    *,
    ad_account_id: str,
    date_preset: str = "last_30d",
    limit: int = 50,
    token: str | None = None,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> list[dict]:
    """Fetch read-only Meta Ads Insights at ad level and normalize to canonical KPI dicts."""
    access_token = _require_token(META_ADS_TOKEN_ENV, token)
    if not ad_account_id or not str(ad_account_id).strip():
        raise ConnectorConfigError("Provide `ad_account_id` (e.g. `act_123456`) for fetch_meta_ads_insights.")
    acct_clean = str(ad_account_id).strip()
    if not acct_clean.startswith("act_"):
        acct_clean = f"act_{acct_clean}"

    fields = ",".join((
        "ad_id",
        "ad_name",
        "date_start",
        "date_stop",
        "impressions",
        "reach",
        "frequency",
        "spend",
        "clicks",
        "ctr",
        "cpc",
        "cpm",
        "actions",
        "action_values",
        "purchase_roas",
        "video_avg_time_watched_actions",
        "video_p100_watched_actions",
    ))
    params = {
        "level": "ad",
        "date_preset": date_preset,
        "limit": str(int(limit)),
        "fields": fields,
    }
    url = f"{GRAPH_API_BASE}/{urllib.parse.quote(acct_clean, safe='')}/insights?{urllib.parse.urlencode(params)}"
    payload = _get_json(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
        source="meta_ads",
        timeout=timeout,
    )

    snapshot_at = _utc_now()
    normalized: list[dict] = []
    for row in (payload.get("data") or []):
        if not isinstance(row, dict):
            continue
        impressions = _to_float(row.get("impressions"))
        spend = _to_float(row.get("spend"))
        ctr_raw = _to_float(row.get("ctr"))
        # Meta Marketing API returns CTR on a 0..100 percentage scale (e.g. "2.45" = 2.45%).
        ctr = (ctr_raw / 100.0) if ctr_raw is not None else None

        actions = row.get("actions") or []
        action_values = row.get("action_values") or []
        plays_3s = _sum_meta_actions(actions, ("video_view",))
        leads = _sum_meta_actions(actions, ("lead", "onsite_conversion.lead_grouped"))
        conversions = _sum_meta_actions(actions, ("purchase", "omni_purchase", "offsite_conversion.fb_pixel_purchase"))
        shares = _sum_meta_actions(actions, ("post",))
        saves = _sum_meta_actions(actions, ("onsite_conversion.post_save", "post_save"))
        likes = _sum_meta_actions(actions, ("post_reaction",))
        comments = _sum_meta_actions(actions, ("comment",))
        revenue = _sum_meta_actions(action_values, ("purchase", "omni_purchase", "offsite_conversion.fb_pixel_purchase"))

        raw_roas = row.get("purchase_roas")
        roas = _sum_meta_actions(raw_roas, ("omni_purchase", "purchase"))
        if roas is None and isinstance(raw_roas, list) and raw_roas:
            first = raw_roas[0]
            if isinstance(first, dict):
                roas = _to_float(first.get("value"))
            else:
                roas = _to_float(first)

        avg_watch_s = _sum_meta_actions(row.get("video_avg_time_watched_actions"), ("video_view",))
        p100 = _sum_meta_actions(row.get("video_p100_watched_actions"), ("video_view",))

        rec: dict = {
            "post_id": str(row.get("ad_id") or row.get("ad_name") or ""),
            "channel": "meta_ads",
            "topic": str(row.get("ad_name") or "").strip(),
            "published_at": str(row.get("date_start") or ""),
            "impressions": impressions,
            "reach": _to_float(row.get("reach")),
            "frequency": _to_float(row.get("frequency")),
            "spend": spend,
            "clicks": _to_float(row.get("clicks")),
            "ctr": ctr,
            "cpc": _to_float(row.get("cpc")),
            "cpm": _to_float(row.get("cpm")),
            "leads": leads,
            "conversions": conversions,
            "revenue": revenue,
            "roas": roas,
            "shares": shares,
            "saves": saves,
            "likes": likes,
            "comments": comments,
            "avg_watch_s": avg_watch_s,
            "snapshot_at": snapshot_at,
        }
        if plays_3s is not None and impressions and impressions > 0:
            rec["hook_3s_rate"] = round(plays_3s / impressions, 6)
        if p100 is not None and impressions and impressions > 0:
            rec["completion_rate"] = round(p100 / impressions, 6)
        if rec["post_id"]:
            normalized.append({k: v for k, v in rec.items() if v is not None and v != ""})
    return normalized


_SOURCE_DISPATCH = {
    "meta_ig": fetch_ig_insights,
    "ig": fetch_ig_insights,
    "instagram": fetch_ig_insights,
    "youtube": fetch_youtube_analytics,
    "youtube_analytics": fetch_youtube_analytics,
    "youtube_studio": fetch_youtube_analytics,
    "meta_ads": fetch_meta_ads_insights,
}


def fetch_perf_source(source: str, **kwargs) -> list[dict]:
    """Dispatch a read-only performance connector call by source name."""
    key = str(source or "").strip().lower()
    fn = _SOURCE_DISPATCH.get(key)
    if fn is None:
        supported = ", ".join(sorted({"meta_ig", "youtube", "meta_ads"}))
        raise ValueError(f"Unsupported performance connector `{source}`. Supported sources: {supported}.")
    return fn(**kwargs)
