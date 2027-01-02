"""Pure I/O research source fetchers and cost estimators.

Supports free and optional paid research sources:
- `agent_ingest`: zero-key agent-supplied payload passthrough
- `yt_free`: `yt-dlp` metadata + `<lang>-orig` `json3` caption preference + top comments
- `yt_api`: YouTube Data API v3 search + batch video statistics enrichment
- `brand_crawl`: website brand intelligence crawl (`adapters/research/brand_crawl.py`)
- `apify_tiktok` / `apify_ig` / `apify_ads` / `apify_trends`: Apify actors with hard `max_usd` spend cap
- `scrapecreators`: ScrapeCreators REST API + JIT OpenAPI schema discovery

Zero imports from `core/`. Every HTTP call goes through `adapters.network.call`.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import time
from urllib.parse import urlencode, urlparse

import yaml

from adapters import env, network, paths
from adapters.research import brand_crawl

APIFY_BASE = "https://api.apify.com/v2"
APIFY_DEFAULT_MAX_USD = 0.50
APIFY_MAX_WAIT_SECONDS = 24.0
APIFY_POLL_INTERVAL_SECONDS = 0.5
SCRAPECREATORS_BASE = "https://api.scrapecreators.com"
SCRAPECREATORS_DOCS_BASE = "https://docs.scrapecreators.com"
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"

_YOUTUBE_ALLOWED_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"})
_APIFY_ACTOR_RE = re.compile(r"^[A-Za-z0-9_~.-]+$")

_APIFY_SOURCES = ("apify_tiktok", "apify_ig", "apify_ads", "apify_trends")
_DEFAULT_SOURCES: dict[str, dict] = {
    "agent_ingest": {"paid": False, "unit_usd": 0.0, "default_max_usd": 0.0, "env_keys": []},
    "yt_free": {"paid": False, "unit_usd": 0.0, "default_max_usd": 0.0, "env_keys": [], "platform": "youtube"},
    "yt_api": {"paid": False, "unit_usd": 0.0, "default_max_usd": 0.0, "env_keys": ["YOUTUBE_API_KEY"], "platform": "youtube"},
    "brand_crawl": {"paid": False, "unit_usd": 0.0, "default_max_usd": 0.0, "env_keys": []},
    "apify_tiktok": {"paid": True, "unit_usd": 0.005, "default_max_usd": 0.50, "env_keys": ["APIFY_TOKEN"], "platform": "tiktok", "actor": "clockworks~tiktok-scraper"},
    "apify_ig": {"paid": True, "unit_usd": 0.005, "default_max_usd": 0.50, "env_keys": ["APIFY_TOKEN"], "platform": "instagram", "actor": "apify~instagram-scraper"},
    "apify_ads": {"paid": True, "unit_usd": 0.01, "default_max_usd": 0.50, "env_keys": ["APIFY_TOKEN"], "actor": "curious_coder~facebook-ads-library-scraper"},
    "apify_trends": {"paid": True, "unit_usd": 0.005, "default_max_usd": 0.50, "env_keys": ["APIFY_TOKEN"], "actor": "apify~google-trends-scraper"},
    "scrapecreators": {"paid": True, "unit_usd": 0.01, "default_max_usd": 0.50, "env_keys": ["SCRAPECREATORS_API_KEY"], "base_url": SCRAPECREATORS_BASE},
}


class SpendCapError(ValueError):
    """Raised when a paid source request exceeds the configured per-run USD spend cap."""


def _load_sources_catalog(rules: dict | None = None) -> dict[str, dict]:
    if isinstance(rules, dict):
        src = rules.get("sources") if isinstance(rules.get("sources"), dict) else rules
        if src:
            return {k: dict(v) for k, v in src.items() if isinstance(v, dict)}
    rules_path = paths.packs_dir() / "research" / "rules.yaml"
    if rules_path.is_file():
        loaded = yaml.safe_load(rules_path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict) and isinstance(loaded.get("sources"), dict):
            return {k: dict(v) for k, v in loaded["sources"].items() if isinstance(v, dict)}
    return {k: dict(v) for k, v in _DEFAULT_SOURCES.items()}


def estimate_cost(source: str, count: int = 20, *, rules: dict | None = None) -> dict:
    """Estimate USD cost and required environment credentials for a research source without network I/O."""
    catalog = _load_sources_catalog(rules)
    if source not in catalog:
        raise ValueError(f"unknown research source `{source}`; allowed: {', '.join(sorted(catalog))}")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError(f"count must be a non-negative integer; got {count!r}")
    spec = catalog[source]
    paid = bool(spec.get("paid", False))
    unit_usd = float(spec.get("unit_usd", 0.0) or 0.0) if paid else 0.0
    default_max = float(spec.get("default_max_usd", 0.0) or 0.0)
    total_usd = round(unit_usd * count, 4) if paid else 0.0
    env_keys = list(spec.get("env_keys") or ())
    return {
        "source": source,
        "paid": paid,
        "count": count,
        "unit_usd": unit_usd,
        "total_usd": total_usd,
        "default_max_usd": default_max,
        "env_keys": env_keys,
        "missing_env": env.missing(env_keys),
    }


# --- 1. YouTube Free (`yt-dlp` + `<lang>-orig` json3 caption selection) --------------------------

def select_orig_caption_url(info: dict, preferred_lang: str = "") -> str:
    """Pick the public `json3` caption URL preferring `<lang>-orig` tracks to avoid AI-dubbed audio."""
    if not isinstance(info, dict):
        return ""
    pref = (preferred_lang or "").split("-")[0].split("_")[0].strip().lower()
    vid_lang = str(info.get("language") or "").split("-")[0].split("_")[0].strip().lower()

    def _pick_from_tracks(tracks: dict) -> str:
        if not isinstance(tracks, dict) or not tracks:
            return ""
        ordered_keys: list[str] = []
        for candidate in (
            f"{pref}-orig" if pref else "",
            f"{vid_lang}-orig" if vid_lang else "",
        ):
            if candidate and candidate in tracks and candidate not in ordered_keys:
                ordered_keys.append(candidate)
        for k in sorted(tracks):
            if isinstance(k, str) and k.endswith("-orig") and k not in ordered_keys:
                ordered_keys.append(k)
        for candidate in (pref, vid_lang, "en", "sr", "hr", "bs", "de", "es"):
            if candidate and candidate in tracks and candidate not in ordered_keys:
                ordered_keys.append(candidate)

        for key in ordered_keys:
            for fmt in tracks.get(key) or ():
                if isinstance(fmt, dict) and fmt.get("ext") == "json3" and fmt.get("url"):
                    return str(fmt["url"])
        return ""

    # Manual subtitles take precedence over automatic captions.
    for container_key in ("subtitles", "automatic_captions"):
        url = _pick_from_tracks(info.get(container_key) or {})
        if url:
            return url
    return ""


def parse_json3_segments(data: dict) -> list[dict]:
    """Convert YouTube `json3` caption payload into timed `{start, duration, text}` segments."""
    out: list[dict] = []
    for ev in (data or {}).get("events") or ():
        if not isinstance(ev, dict):
            continue
        txt = "".join(str(s.get("utf8") or "") for s in (ev.get("segs") or ()) if isinstance(s, dict)).strip()
        if not txt:
            continue
        start_s = round(float(ev.get("tStartMs") or 0) / 1000.0, 3)
        dur_s = round(float(ev.get("dDurationMs") or 0) / 1000.0, 3)
        out.append({"start": start_s, "duration": dur_s, "text": txt})
    return out


def _run_ytdlp(args: list[str], *, timeout: int = 60) -> dict:
    proc = subprocess.run(
        ["yt-dlp", "--dump-single-json", "--skip-download", "--no-warnings", *args],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp failed ({proc.returncode}): {(proc.stderr or proc.stdout).strip()[:300]}")
    return json.loads(proc.stdout or "{}")


def _validate_youtube_target_url(raw_url: str) -> str:
    """Strictly validate a user-supplied YouTube URL before passing it to `yt-dlp`."""
    if not isinstance(raw_url, str) or not raw_url.strip():
        raise ValueError("yt_free `url` must be a non-empty string")
    clean = raw_url.strip()
    if raw_url.startswith("-") or clean.startswith("-"):
        raise ValueError(f"yt_free `url` must not start with `-`: {raw_url!r}")
    if any(ch in clean for ch in ("\r", "\n", "\x00", " ", "\t")):
        raise ValueError(f"yt_free `url` contains forbidden whitespace or control characters: {raw_url!r}")
    parsed = urlparse(clean)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"yt_free `url` must use https:// scheme; got {raw_url!r}")
    if parsed.username or parsed.password:
        raise ValueError("yt_free `url` must not contain embedded credentials")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if host not in _YOUTUBE_ALLOWED_HOSTS:
        raise ValueError(
            f"yt_free `url` host `{host}` is not allowed; allowed: {', '.join(sorted(_YOUTUBE_ALLOWED_HOSTS))}"
        )
    return clean


def fetch_youtube_ytdlp(query_spec: dict, *, runner=None) -> dict:
    """Fetch YouTube metadata, `<lang>-orig` `json3` transcripts, and top comments via `yt-dlp`."""
    exec_fn = runner if callable(runner) else _run_ytdlp
    preferred_lang = str(query_spec.get("language") or "").strip().lower()
    max_comments = int(query_spec.get("max_comments", 15))
    include_comments = bool(query_spec.get("comments", True))
    include_transcript = bool(query_spec.get("transcript", True))
    max_seconds = max(5.0, min(25.0, float(query_spec.get("max_seconds", 22.0))))
    deadline = time.monotonic() + max_seconds

    raw_url = query_spec.get("url")
    if raw_url is not None and str(raw_url).strip():
        target = _validate_youtube_target_url(str(raw_url))
    else:
        query = str(query_spec.get("query") or "").strip()
        raw_limit = query_spec.get("count", 8)
        if isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or raw_limit < 1:
            raise ValueError(f"yt_free `count` must be a positive integer; got {raw_limit!r}")
        if not query:
            raise ValueError("yt_free requires `url` or `query` in query_spec")
        if any(ch in query for ch in ("\x00", "\r", "\n")):
            raise ValueError("yt_free `query` contains forbidden control characters")
        target = f"ytsearch{min(raw_limit, 25)}:{query}"

    cmd_args: list[str] = []
    if include_comments:
        cmd_args += [
            "--write-comments",
            "--extractor-args",
            f"youtube:max_comments={max_comments},{max_comments},0,0;comment_sort=top",
        ]
    cmd_args.append("--")
    cmd_args.append(target)

    raw = exec_fn(cmd_args)
    entries = raw.get("entries") if isinstance(raw, dict) and isinstance(raw.get("entries"), list) else [raw]

    items: list[dict] = []
    transcripts: list[dict] = []
    voc_comments: list[dict] = []
    warnings: list[str] = []
    caption_rate_limited = False
    caption_skipped = 0

    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        vid = str(entry["id"])
        item_key = f"youtube:{vid}"
        url = str(entry.get("webpage_url") or entry.get("url") or f"https://www.youtube.com/watch?v={vid}")
        items.append({
            "platform": "youtube",
            "id": vid,
            "item_key": item_key,
            "url": url,
            "title": str(entry.get("title") or ""),
            "description": str(entry.get("description") or "")[:2000],
            "channel": str(entry.get("channel") or entry.get("uploader") or ""),
            "channel_id": str(entry.get("channel_id") or ""),
            "followers": entry.get("channel_follower_count"),
            "views": entry.get("view_count"),
            "likes": entry.get("like_count"),
            "comments": entry.get("comment_count"),
            "duration": entry.get("duration"),
            "published_at": entry.get("timestamp") or entry.get("upload_date") or "",
            "language": str(entry.get("language") or ""),
        })

        if include_transcript and not caption_rate_limited and time.monotonic() < deadline:
            cap_url = select_orig_caption_url(entry, preferred_lang=preferred_lang)
            if cap_url:
                network.validate_url(cap_url, resolve_dns=True)
                rem_t = max(2, int(min(10.0, deadline - time.monotonic())))
                try:
                    cap_data = network.call("GET", cap_url, timeout=rem_t)
                except network.UnsafeURL:
                    raise
                except (network.HttpError, network.Failed, *network.TRANSIENT, OSError) as exc:
                    caption_skipped += 1
                    if isinstance(exc, network.HttpError) and exc.status == 429:
                        caption_rate_limited = True
                    cap_data = None
                segs = parse_json3_segments(cap_data) if cap_data is not None else []
                if segs:
                    transcripts.append({
                        "item_key": item_key,
                        "language": str(entry.get("language") or preferred_lang),
                        "duration_s": entry.get("duration"),
                        "caption_url": cap_url,
                        "segments": segs,
                        "text": " ".join(s["text"] for s in segs),
                    })
        elif include_transcript and caption_rate_limited:
            caption_skipped += 1

        if include_comments:
            for c in (entry.get("comments") or [])[:max_comments]:
                if not isinstance(c, dict):
                    continue
                if c.get("parent") not in (None, "root"):
                    continue
                txt = str(c.get("text") or "")
                if txt.strip():
                    voc_comments.append({
                        "item_key": item_key,
                        "author": str(c.get("author") or ""),
                        "verbatim": txt,
                        "likes": int(c.get("like_count") or 0),
                    })

    if caption_skipped:
        reason = "YouTube timedtext rate-limited (HTTP 429)" if caption_rate_limited else "caption fetch failed"
        warnings.append(f"yt_free: skipped transcripts for {caption_skipped} video(s) ({reason}); metadata and comments preserved.")

    out: dict = {
        "source": "yt_free",
        "items": items,
        "transcripts": transcripts,
        "voc_comments": voc_comments,
        "cost_usd": 0.0,
    }
    if warnings:
        out["warnings"] = warnings
    return out


# --- 2. YouTube Data API v3 ----------------------------------------------------------------------

def fetch_youtube_api(query_spec: dict) -> dict:
    """Search YouTube Data API v3 and enrich results with batch video statistics."""
    api_key = env.require("YOUTUBE_API_KEY")
    query = str(query_spec.get("query") or "").strip()
    video_ids = [str(v).strip() for v in (query_spec.get("video_ids") or ()) if str(v).strip()]
    max_results = max(1, min(int(query_spec.get("count", 20)), 50))

    if not video_ids:
        if not query:
            raise ValueError("yt_api requires `query` or `video_ids` in query_spec")
        search_params = {
            "part": "snippet",
            "type": "video",
            "q": query,
            "maxResults": max_results,
            "order": str(query_spec.get("order") or "viewCount"),
            "key": api_key,
        }
        if query_spec.get("published_after"):
            search_params["publishedAfter"] = str(query_spec["published_after"])
        if query_spec.get("language"):
            search_params["relevanceLanguage"] = str(query_spec["language"]).split("-")[0]
        search_url = f"{YOUTUBE_API_BASE}/search?{urlencode(search_params)}"
        search_data = network.call("GET", search_url, timeout=30)
        for row in search_data.get("items") or ():
            vid = ((row.get("id") or {}).get("videoId")) if isinstance(row, dict) else None
            if vid and vid not in video_ids:
                video_ids.append(str(vid))

    items: list[dict] = []
    for idx in range(0, len(video_ids), 50):
        batch = video_ids[idx : idx + 50]
        stats_params = {
            "part": "snippet,statistics,contentDetails",
            "id": ",".join(batch),
            "key": api_key,
        }
        stats_url = f"{YOUTUBE_API_BASE}/videos?{urlencode(stats_params)}"
        stats_data = network.call("GET", stats_url, timeout=30)
        for row in stats_data.get("items") or ():
            if not isinstance(row, dict) or not row.get("id"):
                continue
            vid = str(row["id"])
            snip = row.get("snippet") or {}
            stats = row.get("statistics") or {}
            items.append({
                "platform": "youtube",
                "id": vid,
                "item_key": f"youtube:{vid}",
                "url": f"https://www.youtube.com/watch?v={vid}",
                "title": str(snip.get("title") or ""),
                "description": str(snip.get("description") or "")[:2000],
                "channel": str(snip.get("channelTitle") or ""),
                "channel_id": str(snip.get("channelId") or ""),
                "views": int(stats["viewCount"]) if stats.get("viewCount") is not None else None,
                "likes": int(stats["likeCount"]) if stats.get("likeCount") is not None else None,
                "comments": int(stats["commentCount"]) if stats.get("commentCount") is not None else None,
                "published_at": str(snip.get("publishedAt") or ""),
                "language": str(snip.get("defaultAudioLanguage") or snip.get("defaultLanguage") or ""),
            })

    return {
        "source": "yt_api",
        "items": items,
        "cost_usd": 0.0,
    }


# --- 3. Apify Actors (Hard Per-Run Spend Cap) ----------------------------------------------------

def _apify_hard_cap() -> float:
    raw = env.get("APIFY_MAX_USD_PER_RUN")
    if not raw:
        return APIFY_DEFAULT_MAX_USD
    try:
        val = float(raw)
        if val <= 0:
            return APIFY_DEFAULT_MAX_USD
        return val
    except ValueError:
        return APIFY_DEFAULT_MAX_USD


def _first_non_none(*values):
    for val in values:
        if val is not None:
            return val
    return None


def _first_non_empty(*values) -> str:
    for val in values:
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def _normalize_apify_timeline(raw_timeline) -> list:
    if not isinstance(raw_timeline, list):
        return []
    out: list = []
    for pt in raw_timeline:
        if isinstance(pt, dict):
            dt = _first_non_empty(pt.get("date"), pt.get("time"), pt.get("formattedAxisTime"))
            raw_val = pt.get("value")
            if isinstance(raw_val, list):
                val = raw_val[0] if raw_val else None
            else:
                val = raw_val
            if dt and val is not None:
                out.append({"date": dt, "value": val})
        elif isinstance(pt, (list, tuple)) and len(pt) >= 2:
            out.append(pt)
    return out


def _normalize_apify_rows(source: str, raw_rows: list[dict]) -> dict:
    """Normalize raw Apify actor dataset rows into canonical `items`, `ads`, or `demand` payloads."""
    dicts = [r for r in (raw_rows or []) if isinstance(r, dict)]

    if source == "apify_ads":
        ads: list[dict] = []
        for row in dicts:
            snap = row.get("snapshot") if isinstance(row.get("snapshot"), dict) else {}
            snap_body = snap.get("body")
            snap_body_text = snap_body.get("text") if isinstance(snap_body, dict) else (snap_body if isinstance(snap_body, str) else None)
            ad_id = _first_non_empty(row.get("ad_id"), row.get("adArchiveID"), row.get("ad_archive_id"), row.get("id"))
            advertiser = _first_non_empty(row.get("advertiser"), row.get("pageName"), row.get("page_name"), snap.get("page_name"))
            copy_text = _first_non_empty(row.get("copy"), row.get("body"), snap_body_text)
            cta_text = _first_non_empty(row.get("cta"), row.get("cta_text"), snap.get("cta_text"), snap.get("ctaText"))
            landing_url = _first_non_empty(row.get("landing_url"), row.get("link_url"), snap.get("link_url"), snap.get("linkUrl"))
            active_val = _first_non_none(row.get("active"), row.get("isActive"), row.get("is_active"))
            started_at = _first_non_empty(row.get("started_at"), row.get("startDate"), row.get("start_date"), row.get("startDateFormatted"))
            norm = {**row}
            if ad_id:
                norm["ad_id"] = ad_id
            if advertiser:
                norm["advertiser"] = advertiser
            if copy_text:
                norm["copy"] = copy_text
                norm.setdefault("body", copy_text)
            if cta_text:
                norm["cta"] = cta_text
            if landing_url:
                norm["landing_url"] = landing_url
            if active_val is not None:
                norm["active"] = bool(active_val)
            if started_at:
                norm["started_at"] = started_at
            ads.append(norm)
        return {"ads": ads}

    if source == "apify_trends":
        demand: list[dict] = []
        for row in dicts:
            term = _first_non_empty(row.get("term"), row.get("searchTerm"), row.get("keyword"), row.get("query"))
            raw_tl = _first_non_none(row.get("weekly_values"), row.get("interestOverTime_timelineData"), row.get("timeline"))
            weekly_values = _normalize_apify_timeline(raw_tl)
            raw_rising = _first_non_none(row.get("rising_queries"), row.get("relatedQueries"), row.get("rising"))
            if isinstance(raw_rising, dict):
                rising_queries = list(raw_rising.get("rising") or raw_rising.get("top") or [])
            elif isinstance(raw_rising, list):
                rising_queries = list(raw_rising)
            else:
                rising_queries = []
            norm = {**row}
            if term:
                norm["term"] = term
            norm["weekly_values"] = weekly_values
            norm["rising_queries"] = rising_queries
            demand.append(norm)
        return {"demand": demand}

    default_platform = "tiktok" if source == "apify_tiktok" else ("instagram" if source == "apify_ig" else "")
    items: list[dict] = []
    for row in dicts:
        author_meta = row.get("authorMeta") if isinstance(row.get("authorMeta"), dict) else {}
        views = _first_non_none(row.get("views"), row.get("playCount"), row.get("videoPlayCount"), row.get("viewCount"))
        likes = _first_non_none(row.get("likes"), row.get("diggCount"), row.get("likesCount"))
        comments = _first_non_none(row.get("comments"), row.get("commentCount"), row.get("commentsCount"))
        shares = _first_non_none(row.get("shares"), row.get("shareCount"), row.get("sharesCount"))
        saves = _first_non_none(row.get("saves"), row.get("collectCount"), row.get("savesCount"))
        channel = _first_non_empty(
            row.get("channel"),
            author_meta.get("name"),
            author_meta.get("nickName"),
            row.get("ownerUsername"),
            row.get("ownerFullName"),
        )
        channel_id = _first_non_empty(row.get("channel_id"), author_meta.get("id"), row.get("ownerId"))
        followers = _first_non_none(row.get("followers"), author_meta.get("fans"), row.get("ownerFollowers"), row.get("followersCount"))
        title = _first_non_empty(row.get("title"), row.get("text"), row.get("caption"))
        url = _first_non_empty(row.get("url"), row.get("webVideoUrl"))
        published_at = _first_non_empty(row.get("published_at"), row.get("createTimeISO"), row.get("timestamp"), row.get("createTime"))
        item_id = _first_non_empty(row.get("id"), row.get("shortCode"), row.get("videoId"))

        norm = {**row}
        norm["platform"] = _first_non_empty(row.get("platform"), default_platform)
        if item_id:
            norm["id"] = item_id
        if views is not None:
            norm["views"] = views
        if likes is not None:
            norm["likes"] = likes
        if comments is not None:
            norm["comments"] = comments
        if shares is not None:
            norm["shares"] = shares
        if saves is not None:
            norm["saves"] = saves
        if channel:
            norm["channel"] = channel
        if channel_id:
            norm["channel_id"] = channel_id
        if followers is not None:
            norm["followers"] = followers
        if title:
            norm["title"] = title
        if url:
            norm["url"] = url
        if published_at:
            norm["published_at"] = published_at
        items.append(norm)
    return {"items": items}


def fetch_apify(
    source: str,
    query_spec: dict,
    *,
    max_usd: float | None = None,
    rules: dict | None = None,
    timeout: float = APIFY_MAX_WAIT_SECONDS,
) -> dict:
    """Invoke an Apify actor with strict client- and server-side USD spend caps."""
    if source not in _APIFY_SOURCES:
        raise ValueError(f"not an Apify source: `{source}`; allowed: {', '.join(_APIFY_SOURCES)}")

    hard_cap = _apify_hard_cap()
    if max_usd is None:
        effective_cap = hard_cap
    else:
        if isinstance(max_usd, bool) or not isinstance(max_usd, (int, float)) or not math.isfinite(float(max_usd)):
            raise SpendCapError(f"max_usd must be a finite number > 0; got {max_usd!r}")
        effective_cap = float(max_usd)
    if effective_cap <= 0:
        raise SpendCapError(f"max_usd must be > 0; got {effective_cap}")
    if effective_cap > hard_cap:
        raise SpendCapError(
            f"requested max_usd (${effective_cap:.2f}) exceeds APIFY_MAX_USD_PER_RUN hard cap (${hard_cap:.2f})"
        )

    raw_count = query_spec.get("count", 20)
    if isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 1:
        raise ValueError(f"Apify `count` must be an integer >= 1; got {raw_count!r}")
    count = raw_count
    est = estimate_cost(source, count, rules=rules)
    if est["total_usd"] > effective_cap:
        raise SpendCapError(
            f"estimated cost (${est['total_usd']:.2f} for {count} items on {source}) "
            f"exceeds spend cap (${effective_cap:.2f})"
        )

    token = env.require("APIFY_TOKEN")
    catalog = _load_sources_catalog(rules)
    spec = catalog.get(source) or {}
    actor = str(query_spec.get("actor") or spec.get("actor") or "").strip()
    if not actor or ".." in actor or not _APIFY_ACTOR_RE.fullmatch(actor):
        raise ValueError(f"invalid Apify actor identifier: {actor!r}")

    actor_input = dict(query_spec.get("input") or {})
    if not actor_input:
        actor_input = {k: v for k, v in query_spec.items() if k not in ("actor", "count")}
    if count >= 1:
        raw_max_items = actor_input.get("maxItems")
        if raw_max_items is None or isinstance(raw_max_items, bool):
            parsed_max_items = count
        else:
            try:
                parsed_max_items = int(raw_max_items)
            except (TypeError, ValueError):
                parsed_max_items = count
        actor_input["maxItems"] = min(parsed_max_items if parsed_max_items > 0 else count, count)

    wait_cap = min(max(float(timeout), 0.01), APIFY_MAX_WAIT_SECONDS)
    deadline = time.monotonic() + wait_cap

    run_qs = urlencode({"token": token, "maxTotalChargeUsd": f"{effective_cap:.4f}"})
    run_timeout = max(1, int(math.ceil(wait_cap)))
    run_resp = network.call("POST", f"{APIFY_BASE}/acts/{actor}/runs?{run_qs}", payload=actor_input, timeout=run_timeout)
    bill: dict = {}
    try:
        return _apify_rows(source, actor, token, run_resp, effective_cap, est["total_usd"], wait_cap, deadline, bill)
    except Exception as no:
        no.ordered, no.cost_usd = True, bill.get("usd")   # the run was started, whatever stopped the rest of it
        raise


def _apify_rows(source: str, actor: str, token: str, run_resp: dict, effective_cap: float, est_usd: float, wait_cap: float, deadline: float, bill: dict) -> dict:
    """Wait for a run that was started and read what it found. `bill` says what it cost as soon as Apify does."""
    run_data = run_resp.get("data") if isinstance(run_resp.get("data"), dict) else run_resp
    run_id = str(run_data.get("id") or "")
    status = str(run_data.get("status") or "SUCCEEDED")

    polls = 0
    while status in ("READY", "RUNNING") and run_id and polls < 60:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"Apify actor `{actor}` timed out after {wait_cap:.1f}s (status `{status}`)")
        time.sleep(min(APIFY_POLL_INTERVAL_SECONDS, remaining))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"Apify actor `{actor}` timed out after {wait_cap:.1f}s (status `{status}`)")
        polls += 1
        poll_timeout = max(1, int(math.ceil(min(15.0, remaining))))
        poll_resp = network.call("GET", f"{APIFY_BASE}/actor-runs/{run_id}?{urlencode({'token': token})}", timeout=poll_timeout)
        run_data = poll_resp.get("data") if isinstance(poll_resp.get("data"), dict) else poll_resp
        status = str(run_data.get("status") or "FAILED")

    if status not in ("READY", "RUNNING") and isinstance(run_data.get("usageTotalUsd"), (int, float)):
        bill["usd"] = round(float(run_data["usageTotalUsd"]), 4)
    if status not in ("SUCCEEDED", ""):
        raise RuntimeError(f"Apify actor `{actor}` ended with status `{status}`")

    dataset_id = str(run_data.get("defaultDatasetId") or "")
    raw_rows: list = []
    if dataset_id:
        ds_url = f"{APIFY_BASE}/datasets/{dataset_id}/items?{urlencode({'token': token, 'clean': 'true'})}"
        ds_timeout = max(1, int(math.ceil(min(30.0, max(1.0, deadline - time.monotonic())))))
        ds_data = network.call("GET", ds_url, timeout=ds_timeout)
        raw_rows = ds_data if isinstance(ds_data, list) else (ds_data.get("items") or [])

    cost_usd = bill.get("usd", est_usd)

    normalized = _normalize_apify_rows(source, [r for r in raw_rows if isinstance(r, dict)])
    result: dict = {
        "source": source,
        "actor": actor,
        "run_id": run_id,
        "max_usd": effective_cap,
        "cost_usd": cost_usd,
        "raw_count": len(raw_rows),
        **normalized,
    }
    return result


# --- 4. ScrapeCreators REST API + JIT OpenAPI Spec Helper ----------------------------------------

def fetch_openapi_spec(endpoint_path: str) -> dict:
    """Fetch a live ScrapeCreators OpenAPI schema JIT from `docs.scrapecreators.com/{path}/openapi.json`."""
    clean = str(endpoint_path or "").strip().strip("/")
    if not clean or ".." in clean or "://" in clean or "\x00" in clean:
        raise ValueError(f"invalid ScrapeCreators OpenAPI endpoint path: {endpoint_path!r}")
    url = f"{SCRAPECREATORS_DOCS_BASE}/{clean}/openapi.json"
    spec = network.call("GET", url, timeout=30)
    return spec if isinstance(spec, dict) else {}


def fetch_scrapecreators(query_spec: dict, *, max_usd: float = 0.50, rules: dict | None = None) -> dict:
    """Call ScrapeCreators REST API with optional JIT OpenAPI schema discovery and spend cap check."""
    raw_count = query_spec.get("count", 1)
    if isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 1:
        raise ValueError(f"scrapecreators `count` must be an integer >= 1; got {raw_count!r}")
    count = raw_count
    est = estimate_cost("scrapecreators", count, rules=rules)
    if isinstance(max_usd, bool) or not isinstance(max_usd, (int, float)) or not math.isfinite(float(max_usd)) or float(max_usd) <= 0 or est["total_usd"] > float(max_usd):
        raise SpendCapError(
            f"estimated ScrapeCreators cost (${est['total_usd']:.2f}) exceeds max_usd ({max_usd!r})"
        )

    api_key = env.require("SCRAPECREATORS_API_KEY")
    endpoint = str(query_spec.get("endpoint") or "").strip().lstrip("/")
    if not endpoint or ".." in endpoint or "://" in endpoint:
        raise ValueError("scrapecreators requires a safe relative `endpoint` path (e.g. `v1/tiktok/profile`)")

    schema: dict | None = None
    if query_spec.get("inspect_schema"):
        schema_path = str(query_spec.get("schema_path") or endpoint)
        schema = fetch_openapi_spec(schema_path)

    params = query_spec.get("params") if isinstance(query_spec.get("params"), dict) else {}
    qs = f"?{urlencode(params)}" if params else ""
    url = f"{SCRAPECREATORS_BASE}/{endpoint}{qs}"
    data = network.call("GET", url, headers={"x-api-key": api_key}, timeout=45)

    out: dict = {
        "source": "scrapecreators",
        "endpoint": endpoint,
        "data": data,
        "cost_usd": est["total_usd"],
    }
    if schema is not None:
        out["openapi_spec"] = schema
    return out


# --- 5. Unified Source Dispatch ------------------------------------------------------------------

def fetch_source(source: str, query_spec: dict, *, max_usd: float = 0.50) -> dict:
    """Dispatch a research fetch to the requested pluggable source adapter."""
    if not isinstance(query_spec, dict):
        raise ValueError("query_spec must be a dict")
    if source == "agent_ingest":
        return {"source": "agent_ingest", "cost_usd": 0.0, **query_spec}
    if source == "yt_free":
        return fetch_youtube_ytdlp(query_spec)
    if source == "yt_api":
        return fetch_youtube_api(query_spec)
    if source == "brand_crawl":
        url = str(query_spec.get("url") or "").strip()
        if not url:
            raise ValueError("brand_crawl requires `url` in query_spec")
        crawled = brand_crawl.crawl_brand_site(
            url,
            max_subpages=query_spec.get("max_subpages", 2),
            timeout=query_spec.get("timeout", 10),
        )
        return {"source": "brand_crawl", "cost_usd": 0.0, "brand": crawled}
    if source in _APIFY_SOURCES:
        return fetch_apify(source, query_spec, max_usd=max_usd)
    if source == "scrapecreators":
        return fetch_scrapecreators(query_spec, max_usd=max_usd)
    raise ValueError(f"unknown research source: `{source}`")
