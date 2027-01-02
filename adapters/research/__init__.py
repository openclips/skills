"""Pure I/O research source adapters and website brand crawler (zero imports from `core/`)."""
from __future__ import annotations

from adapters.research.brand_crawl import crawl_brand_site, parse_brand_html, validate_crawl_url
from adapters.research.sources import (
    SpendCapError,
    estimate_cost,
    fetch_apify,
    fetch_openapi_spec,
    fetch_scrapecreators,
    fetch_source,
    fetch_youtube_api,
    fetch_youtube_ytdlp,
    parse_json3_segments,
    select_orig_caption_url,
)

__all__ = [
    "SpendCapError",
    "crawl_brand_site",
    "estimate_cost",
    "fetch_apify",
    "fetch_openapi_spec",
    "fetch_scrapecreators",
    "fetch_source",
    "fetch_youtube_api",
    "fetch_youtube_ytdlp",
    "parse_brand_html",
    "parse_json3_segments",
    "select_orig_caption_url",
    "validate_crawl_url",
]
