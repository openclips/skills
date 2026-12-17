"""Pure I/O performance ingestion adapters: CSV normalizers and read-only analytics API connectors."""
from __future__ import annotations

from adapters.perf.connectors import (
    ConnectorConfigError,
    ConnectorHttpError,
    IG_TOKEN_ENV,
    META_ADS_TOKEN_ENV,
    YOUTUBE_TOKEN_ENV,
    fetch_ig_insights,
    fetch_meta_ads_insights,
    fetch_perf_source,
    fetch_youtube_analytics,
)
from adapters.perf.csv_import import (
    SUPPORTED_SOURCES,
    detect_csv_source,
    parse_csv_file,
    parse_csv_text,
)

__all__ = [
    "ConnectorConfigError",
    "ConnectorHttpError",
    "IG_TOKEN_ENV",
    "META_ADS_TOKEN_ENV",
    "SUPPORTED_SOURCES",
    "YOUTUBE_TOKEN_ENV",
    "detect_csv_source",
    "fetch_ig_insights",
    "fetch_meta_ads_insights",
    "fetch_perf_source",
    "fetch_youtube_analytics",
    "parse_csv_file",
    "parse_csv_text",
]
