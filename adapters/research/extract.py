"""Pure I/O source extractor for URLs, GitHub repositories, YouTube videos, and RSS/Atom feeds.

Zero imports from `core/`. Reuses `adapters.research.brand_crawl.validate_crawl_url` for SSRF
and DNS-rebinding protection and `adapters.network.request` for bounded HTTP fetches.
"""
from __future__ import annotations

import html as htmllib
from html.parser import HTMLParser
import json
import re
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlparse, urlunparse
import xml.etree.ElementTree as ET

from adapters import network
from adapters.research import brand_crawl

MAX_BODY_BYTES = brand_crawl.MAX_BODY_BYTES  # 2 MB
MAX_REDIRECTS = brand_crawl.MAX_REDIRECTS
MAX_BODY_CHARS = 8000
MAX_FACTS = 12
DEFAULT_TIMEOUT = 15

_TRACKING_EXACT_PARAMS = frozenset({
    "fbclid",
    "gclid",
    "ref",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "yclid",
    "igshid",
})

_RSS_CONTENT_TYPES = frozenset({
    "application/rss+xml",
    "application/atom+xml",
    "application/xml",
    "text/xml",
})

_GITHUB_HOSTS = frozenset({
    "github.com",
    "raw.githubusercontent.com",
    "gist.github.com",
})

_YOUTUBE_HOSTS = frozenset({
    "youtube.com",
    "youtu.be",
    "music.youtube.com",
})

_YOUTUBE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")

_BAD_IMAGE_HOSTS = (
    "shields.io",
    "badgen.net",
    "gravatar.com",
    "avatars.githubusercontent.com",
    "doubleclick.net",
    "google-analytics.com",
    "googletagmanager.com",
    "bat.bing.com",
    "scorecardresearch.com",
    "pixel.wp.com",
    "quantserve.com",
    "codecov.io",
    "travis-ci.org",
    "coveralls.io",
    "badge.fury.io",
    "flat.badgen.net",
)

_BAD_IMAGE_URL_RE = re.compile(
    r"(?:^|[/._?&=-])("
    r"favicon|apple-touch-icon|icon|icons|sprite|spacer|pixel|tracker|tracking|beacon|"
    r"1x1|blank|transparent|badge|badges|shield|shields|avatar|avatars|emoji|emojis|"
    r"smiley|logo|logos|brandmark|wordmark|watermark|gravatar|analytics"
    r")(?:[/._?&=-]|$)",
    re.IGNORECASE,
)

_BAD_IMAGE_ALT_RE = re.compile(
    r"\b(?:logo|avatar|profile\s+pic(?:ture)?|favicon|icon|badge|build\s+(?:passing|failing|status)|"
    r"license|coverage|npm\s+version|pypi|downloads?|stars?|tracking\s+pixel|spacer)\b",
    re.IGNORECASE,
)

_DIAGRAM_CUE_RE = re.compile(
    r"\b(?:diagram|chart|graph|plot|benchmark|architecture|workflow|pipeline|infographic|"
    r"comparison|metrics|funnel|roadmap|matrix|blueprint|topology|flow)\b",
    re.IGNORECASE,
)

_HERO_CUE_RE = re.compile(
    r"\b(?:hero|screenshot|screen[-_]?shot|preview|cover|featured|dashboard|interface|"
    r"product|demo|showcase|mockup|banner|slide|overview|og[-_]?image|social[-_]?card)\b",
    re.IGNORECASE,
)

_FACT_METRIC_RE = re.compile(
    r"(?:[$€£¥]\s?\d[\d,.]*|\b\d[\d,.]*\s?(?:%|percent|x\b|×|ms\b|s\b|sec\b|secs\b|min\b|mins\b|"
    r"hr\b|hrs\b|hours?\b|days?\b|weeks?\b|months?\b|years?\b|kb\b|mb\b|gb\b|tb\b|px\b|fps\b|"
    r"k\b|m\b|b\b|million\b|billion\b|thousand\b|users?\b|customers?\b|clients?\b|teams?\b|"
    r"repos?\b|stars?\b|downloads?\b|countries\b|languages?\b|models?\b|formats?\b|layouts?\b|"
    r"€|eur\b|usd\b)|\b(?:19|20)\d{2}\b|\b\d[\d,.]*\+)",
    re.IGNORECASE,
)

_FACT_CLAIM_RE = re.compile(
    r"\b(?:reduces?|increases?|improves?|faster|slower|compared\s+to|versus|vs\.?|benchmark|"
    r"measured|supports?|ships?|eliminates?|replaces?|requires?|introduces?|launches?|"
    r"achieves?|delivers?|cuts?|saves?|doubles?|triples?|cuts?\s+cost|outperforms?)\b",
    re.IGNORECASE,
)

_STOPWORDS = frozenset({
    "the", "and", "for", "with", "this", "that", "from", "into", "your", "have", "are",
    "was", "were", "will", "can", "about", "more", "how", "what", "why", "when", "where",
    "image", "photo", "picture", "img", "png", "jpg", "jpeg", "webp", "svg", "gif",
})

_XML_FORBIDDEN_RE = re.compile(r"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
_MD_HTML_IMG_RE = re.compile(r"<img\b([^>]+)>", re.IGNORECASE)
_HTML_ATTR_RE = re.compile(r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s\"'>]+))")
_HTML_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_HTML_DOC_CUE_RE = re.compile(r"<\s*(?:!doctype\s+html|html|head|body|article|main|section|div|p|h1)\b", re.IGNORECASE)


def normalize_source_url(url: str) -> str:
    """Normalize a source URL for deduplication: strip tracking params (`utm_*`, `fbclid`,
    `gclid`, `ref`), strip fragment, lowercase scheme/host, and trim trailing slash except root."""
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
        if kl.startswith("utm_") or kl in _TRACKING_EXACT_PARAMS:
            continue
        kept_params.append((k, v))
    kept_params.sort(key=lambda pair: (pair[0].lower(), pair[1]))
    query = urlencode(kept_params, doseq=True)

    return urlunparse((scheme, netloc, path, "", query, ""))


def detect_source_kind(url: str, content_type: str = "") -> str:
    """Detect source kind (`github`, `youtube`, `rss`, or `web`) from URL and content type."""
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct in _RSS_CONTENT_TYPES or (ct.endswith("+xml") and "xhtml" not in ct and "svg" not in ct):
        return "rss"

    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    path = (parsed.path or "").lower()
    query = (parsed.query or "").lower()

    if (
        path.endswith((".rss", ".atom", ".xml"))
        or re.search(r"/(?:feed|feeds|rss|atom)(?:/|$)", path)
        or "format=rss" in query
        or "format=atom" in query
    ):
        return "rss"
    if host in _GITHUB_HOSTS:
        return "github"
    if host in _YOUTUBE_HOSTS or host.endswith(".youtube.com"):
        return "youtube"
    return "web"


def _parse_int_dim(value) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = int(round(float(value)))
        return num if num > 0 else None
    text = str(value).strip().lower()
    m = re.match(r"^(\d+)(?:px)?$", text)
    if not m:
        return None
    num = int(m.group(1))
    return num if num > 0 else None


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    return {w for w in words if w not in _STOPWORDS}


def _is_filtered_image(url: str, alt: str, width: int | None, height: int | None) -> bool:
    if not url or not isinstance(url, str):
        return True
    clean = url.strip()
    parsed = urlparse(clean)
    if parsed.scheme.lower() not in ("http", "https"):
        return True
    host = (parsed.hostname or "").lower()
    if not host:
        return True
    if any(host == bad or host.endswith("." + bad) for bad in _BAD_IMAGE_HOSTS):
        return True
    path_lower = (parsed.path or "").lower()
    if path_lower.endswith(".ico"):
        return True
    if host.endswith("facebook.com") and path_lower.startswith("/tr"):
        return True
    if width is not None and width <= 64:
        return True
    if height is not None and height <= 64:
        return True
    url_check = f"{parsed.path}?{parsed.query}" if parsed.query else parsed.path
    if _BAD_IMAGE_URL_RE.search(url_check):
        return True
    if alt and _BAD_IMAGE_ALT_RE.search(alt) and not _DIAGRAM_CUE_RE.search(alt) and not _HERO_CUE_RE.search(alt):
        return True
    return False


_SOURCE_PRIORITY = {
    "youtube_thumbnail": 5,
    "og:image": 4,
    "twitter:image": 3,
    "meta": 3,
    "figure": 2,
    "media:content": 2,
    "enclosure": 2,
    "article": 2,
    "markdown": 1,
    "img": 1,
}


def rank_extracted_images(
    images: list[dict],
    *,
    context_text: str = "",
    max_images: int = 8,
) -> list[dict]:
    """Filter noise/tracker/icon/logo/avatar images, deduplicate, and score candidate visuals."""
    limit = max(0, int(max_images))
    if limit == 0 or not images:
        return []

    ctx_tokens = _tokens(context_text)
    merged: dict[str, dict] = {}
    order: list[str] = []

    for idx, raw in enumerate(images):
        if not isinstance(raw, dict):
            continue
        url = str(raw.get("url") or "").strip()
        alt = re.sub(r"\s+", " ", str(raw.get("alt") or "")).strip()
        source = str(raw.get("source") or "img").strip() or "img"
        width = _parse_int_dim(raw.get("width"))
        height = _parse_int_dim(raw.get("height"))

        if _is_filtered_image(url, alt, width, height):
            continue

        dedup_key = normalize_source_url(url) or url.split("#", 1)[0]
        existing = merged.get(dedup_key)
        if existing is None:
            merged[dedup_key] = {
                "url": url.split("#", 1)[0],
                "alt": alt,
                "source": source,
                "width": width,
                "height": height,
                "_idx": idx,
            }
            order.append(dedup_key)
        else:
            if _SOURCE_PRIORITY.get(source, 0) > _SOURCE_PRIORITY.get(existing["source"], 0):
                existing["source"] = source
            if len(alt) > len(existing["alt"]):
                existing["alt"] = alt
            if width is not None and (existing["width"] is None or width > existing["width"]):
                existing["width"] = width
            if height is not None and (existing["height"] is None or height > existing["height"]):
                existing["height"] = height

    scored: list[tuple[float, int, dict]] = []
    for key in order:
        item = merged[key]
        url = item["url"]
        alt = item["alt"]
        source = item["source"]
        width = item["width"]
        height = item["height"]
        parsed = urlparse(url)
        path_lower = (parsed.path or "").lower()
        cue_text = f"{parsed.path} {alt}"

        score = 1.0
        reasons: list[str] = []

        if source == "youtube_thumbnail":
            score += 3.5
            reasons.append("youtube_thumbnail")
            if "maxresdefault" in path_lower:
                score += 1.0
                reasons.append("maxres")
        elif source in ("og:image", "twitter:image", "meta"):
            score += 3.0
            reasons.append(source)
        elif source in ("figure", "article", "media:content", "enclosure"):
            score += 1.0
            reasons.append(source)

        has_diagram = bool(_DIAGRAM_CUE_RE.search(cue_text))
        if has_diagram:
            score += 2.5
            reasons.append("diagram_or_chart")
        if _HERO_CUE_RE.search(cue_text):
            score += 1.5
            reasons.append("hero_or_screenshot")

        if width is not None or height is not None:
            w = width or 0
            h = height or 0
            if w >= 1200 or (w >= 800 and h >= 400):
                score += 2.0
                reasons.append(f"large_dim({w}x{h})" if h else f"wide({w})")
            elif w >= 600 or (w >= 400 and h >= 250):
                score += 1.0
                reasons.append(f"medium_dim({w}x{h})" if h else f"medium_w({w})")
            elif width is not None and height is not None and max(w, h) < 200:
                score -= 1.0
                reasons.append("small_dim")

        if alt and ctx_tokens:
            alt_tokens = _tokens(alt)
            overlap = len(alt_tokens & ctx_tokens)
            if overlap > 0:
                boost = min(2.5, 0.6 * overlap + 1.0 * (overlap / max(1, len(alt_tokens))))
                score += boost
                reasons.append(f"alt_overlap({overlap})")

        if len(alt.split()) >= 3:
            score += 0.4
            reasons.append("descriptive_alt")

        if path_lower.endswith((".png", ".jpg", ".jpeg", ".webp", ".avif")):
            score += 0.3
        elif path_lower.endswith(".svg") and not has_diagram:
            score -= 0.5

        entry: dict = {
            "url": url,
            "alt": alt,
            "source": source,
            "score": round(score, 3),
            "reason": ", ".join(reasons) if reasons else "content_image",
        }
        if width is not None:
            entry["width"] = width
        if height is not None:
            entry["height"] = height
        scored.append((entry["score"], -item["_idx"], entry))

    scored.sort(key=lambda tup: (tup[0], tup[1]), reverse=True)
    return [entry for _, _, entry in scored[:limit]]


def _github_repo_info(url: str) -> tuple[str, str, str, str] | None:
    """Return `(owner, repo, branch, subpath_dir)` for a `github.com/<owner>/<repo>` URL."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if host != "github.com":
        return None
    parts = [p for p in (parsed.path or "").split("/") if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    branch = "main"
    sub_dir = ""
    if len(parts) >= 4 and parts[2] in ("blob", "tree", "raw"):
        branch = parts[3]
        rest = parts[4:]
        if parts[2] == "blob" and rest:
            rest = rest[:-1]
        sub_dir = "/".join(rest)
    return owner, repo, branch, sub_dir


def _resolve_image_url(raw_src: str, base_url: str, *, github_info: tuple[str, str, str, str] | None = None) -> str:
    clean = htmllib.unescape((raw_src or "").strip())
    if not clean or clean.startswith(("data:", "javascript:", "blob:")):
        return ""

    if github_info is not None:
        owner, repo, branch, sub_dir = github_info
        raw_root = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/"
        raw_base = f"{raw_root}{sub_dir}/" if sub_dir else raw_root
        if not urlparse(clean).scheme:
            if clean.startswith("//"):
                full = f"https:{clean}"
            elif clean.startswith(f"/{owner}/{repo}/"):
                full = f"https://github.com{clean}"
            elif clean.startswith("/"):
                full = urljoin(raw_root, clean.lstrip("/"))
            else:
                full = urljoin(raw_base, clean)
        else:
            full = clean
        # Rewrite github.com/<owner>/<repo>/(blob|raw)/<branch>/<path> to raw.githubusercontent.com
        m = re.match(
            r"^https?://(?:www\.)?github\.com/([^/]+)/([^/]+)/(?:blob|raw)/([^/]+)/(.+)$",
            full,
            flags=re.IGNORECASE,
        )
        if m:
            raw_path = m.group(4).split("?", 1)[0]
            return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}/{m.group(3)}/{raw_path}"
        return full

    return urljoin(base_url, clean)


def _pick_srcset_url(srcset: str) -> str:
    best_url = ""
    best_weight = -1.0
    for part in (srcset or "").split(","):
        tokens = part.strip().split()
        if not tokens:
            continue
        cand_url = tokens[0]
        weight = 0.0
        if len(tokens) > 1:
            m = re.match(r"^(\d+(?:\.\d+)?)[wx]$", tokens[1].lower())
            if m:
                weight = float(m.group(1))
        if weight >= best_weight:
            best_weight = weight
            best_url = cand_url
    return best_url


def _extract_facts(blocks: list[str], *, limit: int = MAX_FACTS) -> list[str]:
    """Extract up to `limit` concise factual sentences carrying concrete metrics, dates, or claims."""
    metric_facts: list[str] = []
    claim_facts: list[str] = []
    seen: set[str] = set()

    for block in blocks:
        clean_block = re.sub(r"\s+", " ", str(block or "")).strip()
        if not clean_block:
            continue
        sentences = re.split(r"(?<=[.!?])\s+", clean_block)
        for sent in sentences:
            s = sent.strip().strip("-•* ")
            if not (18 <= len(s) <= 280):
                continue
            key = s.lower()
            if key in seen:
                continue
            has_metric = bool(_FACT_METRIC_RE.search(s))
            has_claim = bool(_FACT_CLAIM_RE.search(s))
            if has_metric:
                seen.add(key)
                metric_facts.append(s)
            elif has_claim and len(claim_facts) < limit:
                seen.add(key)
                claim_facts.append(s)
            if len(metric_facts) >= limit:
                return metric_facts[:limit]

    combined = metric_facts + claim_facts
    return combined[:limit]


class _SourceHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.og_title: str = ""
        self.twitter_title: str = ""
        self.meta_description: str = ""
        self.og_description: str = ""
        self.twitter_description: str = ""
        self.published_at: str = ""
        self.author: str = ""
        self.headings: list[str] = []
        self.text_blocks: list[str] = []
        self.raw_images: list[dict] = []

        self._in_title = False
        self._skip_depth = 0
        self._figure_depth = 0
        self._article_depth = 0
        self._heading_tag: str | None = None
        self._heading_buf: list[str] = []
        self._block_buf: list[str] = []

    def _flush_block(self) -> None:
        if self._block_buf:
            chunk = re.sub(r"\s+", " ", " ".join(self._block_buf)).strip()
            if chunk:
                self.text_blocks.append(chunk)
            self._block_buf.clear()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        amap = {k.lower(): (v or "") for k, v in attrs}

        if t == "title":
            self._in_title = True
        elif t in ("script", "style", "noscript", "svg", "template", "iframe"):
            self._skip_depth += 1
        elif t == "figure":
            self._figure_depth += 1
        elif t in ("article", "main"):
            self._article_depth += 1
        elif t == "meta":
            name = amap.get("name", "").strip().lower()
            prop = amap.get("property", "").strip().lower()
            itemprop = amap.get("itemprop", "").strip().lower()
            content = amap.get("content", "").strip()
            if not content:
                return
            if prop == "og:title" and not self.og_title:
                self.og_title = content
            elif name == "twitter:title" and not self.twitter_title:
                self.twitter_title = content
            elif name == "description" and not self.meta_description:
                self.meta_description = content
            elif prop == "og:description" and not self.og_description:
                self.og_description = content
            elif name == "twitter:description" and not self.twitter_description:
                self.twitter_description = content
            elif prop in ("og:image", "og:image:secure_url"):
                self.raw_images.append({"url": content, "alt": "", "source": "og:image"})
            elif name in ("twitter:image", "twitter:image:src") or prop == "twitter:image":
                self.raw_images.append({"url": content, "alt": "", "source": "twitter:image"})
            elif (
                prop in ("article:published_time", "og:published_time", "og:updated_time")
                or name in ("pubdate", "publishdate", "publish_date", "date", "dc.date", "dc.date.issued", "article:published_time")
                or itemprop in ("datepublished", "uploaddate")
            ) and not self.published_at:
                self.published_at = content
            elif (name == "author" or prop == "article:author" or itemprop == "author") and not self.author:
                self.author = content
        elif t == "link":
            itemprop = amap.get("itemprop", "").strip().lower()
            content = amap.get("content", "").strip()
            if itemprop == "name" and content and not self.author:
                self.author = content
        elif t == "time":
            dt = amap.get("datetime", "").strip()
            if dt and not self.published_at:
                self.published_at = dt
        elif t == "img" and self._skip_depth == 0:
            src = (
                amap.get("src")
                or amap.get("data-src")
                or amap.get("data-original")
                or _pick_srcset_url(amap.get("srcset", ""))
                or _pick_srcset_url(amap.get("data-srcset", ""))
            ).strip()
            if src:
                img_source = "figure" if self._figure_depth > 0 else ("article" if self._article_depth > 0 else "img")
                self.raw_images.append({
                    "url": src,
                    "alt": amap.get("alt", "").strip(),
                    "source": img_source,
                    "width": amap.get("width"),
                    "height": amap.get("height"),
                })
        elif t in ("h1", "h2", "h3") and self._skip_depth == 0:
            self._flush_block()
            self._heading_tag = t
            self._heading_buf = []
        elif t in ("p", "div", "li", "section", "article", "tr", "blockquote", "pre", "br", "figcaption"):
            self._flush_block()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t in ("script", "style", "noscript", "svg", "template", "iframe"):
            self._skip_depth = max(0, self._skip_depth - 1)
        elif t == "figure":
            self._figure_depth = max(0, self._figure_depth - 1)
        elif t in ("article", "main"):
            self._article_depth = max(0, self._article_depth - 1)
        elif t == self._heading_tag:
            text = re.sub(r"\s+", " ", " ".join(self._heading_buf)).strip()
            if text:
                if text not in self.headings:
                    self.headings.append(text)
                self.text_blocks.append(text)
            self._heading_tag = None
            self._heading_buf = []
        elif t in ("p", "div", "li", "section", "article", "tr", "blockquote", "pre", "figcaption"):
            self._flush_block()

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self._in_title:
            self.title_parts.append(data)
        if self._skip_depth > 0:
            return
        if self._heading_tag is not None:
            self._heading_buf.append(data)
        else:
            self._block_buf.append(data)


def parse_html_source(url: str, html_text: str, *, max_images: int = 8) -> dict:
    """Parse an HTML page into structured source fields, concrete facts, and ranked candidate images."""
    parser = _SourceHTMLParser()
    parser.feed(html_text or "")
    parser.close()
    parser._flush_block()

    title_tag = re.sub(r"\s+", " ", " ".join(parser.title_parts)).strip()
    headings = parser.headings[:30]
    title = parser.og_title or title_tag or parser.twitter_title or (headings[0] if headings else "")
    description = parser.meta_description or parser.og_description or parser.twitter_description

    github_info = _github_repo_info(url)
    resolved_images: list[dict] = []
    for img in parser.raw_images:
        full_url = _resolve_image_url(img.get("url", ""), url, github_info=github_info)
        if full_url:
            resolved_images.append({**img, "url": full_url})

    context_text = " ".join(part for part in (title, description, *headings[:8]) if part)
    ranked_images = rank_extracted_images(resolved_images, context_text=context_text, max_images=max_images)

    body_text = "\n".join(parser.text_blocks)[:MAX_BODY_CHARS]
    fact_blocks = ([description] if description else []) + parser.text_blocks
    facts = _extract_facts(fact_blocks, limit=MAX_FACTS)
    kind = detect_source_kind(url)

    out = {
        "url": url,
        "url_norm": normalize_source_url(url),
        "source_kind": kind,
        "title": title,
        "description": description,
        "published_at": parser.published_at,
        "headings": headings,
        "body_text": body_text,
        "facts": facts,
        "images": ranked_images,
    }
    if parser.author:
        out["author"] = parser.author
    return out


def _parse_markdown_source(url: str, md_text: str, *, max_images: int = 8) -> dict:
    """Parse raw Markdown (e.g. a GitHub README) into the uniform source structure."""
    text = md_text or ""
    github_info = _github_repo_info(url)

    headings: list[str] = []
    raw_images: list[dict] = []
    text_blocks: list[str] = []
    in_code_fence = False

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_fence = not in_code_fence
            continue
        if in_code_fence or not stripped:
            continue

        # Collect Markdown images ![alt](src)
        for m in _MD_IMAGE_RE.finditer(stripped):
            alt_text, src = m.group(1).strip(), m.group(2).strip()
            full_url = _resolve_image_url(src, url, github_info=github_info)
            if full_url:
                raw_images.append({"url": full_url, "alt": alt_text, "source": "markdown"})

        # Collect inline HTML <img ...> inside Markdown
        for m in _MD_HTML_IMG_RE.finditer(stripped):
            attrs = {}
            for am in _HTML_ATTR_RE.finditer(m.group(1)):
                k = am.group(1).lower()
                v = am.group(2) if am.group(2) is not None else (am.group(3) if am.group(3) is not None else (am.group(4) or ""))
                attrs[k] = v
            src = (attrs.get("src") or "").strip()
            full_url = _resolve_image_url(src, url, github_info=github_info)
            if full_url:
                raw_images.append({
                    "url": full_url,
                    "alt": attrs.get("alt", "").strip(),
                    "source": "markdown",
                    "width": attrs.get("width"),
                    "height": attrs.get("height"),
                })

        hm = re.match(r"^(#{1,3})\s+(.+)$", stripped)
        if hm:
            h_text = re.sub(r"[`*_~]", "", hm.group(2)).strip()
            if h_text and h_text not in headings:
                headings.append(h_text)
                text_blocks.append(h_text)
            continue

        # Strip Markdown image/link markup for readable body text.
        plain = _MD_IMAGE_RE.sub("", stripped)
        plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", plain)
        plain = _HTML_TAG_STRIP_RE.sub(" ", plain)
        plain = re.sub(r"[`*_~]+", "", plain)
        plain = re.sub(r"\s+", " ", plain).strip()
        if plain:
            text_blocks.append(plain)

    title = headings[0] if headings else ""
    description = next((b for b in text_blocks if b != title and len(b) >= 20), "")
    context_text = " ".join(part for part in (title, description, *headings[:8]) if part)
    ranked_images = rank_extracted_images(raw_images, context_text=context_text, max_images=max_images)
    body_text = "\n".join(text_blocks)[:MAX_BODY_CHARS]
    facts = _extract_facts(text_blocks, limit=MAX_FACTS)

    return {
        "url": url,
        "url_norm": normalize_source_url(url),
        "source_kind": detect_source_kind(url),
        "title": title,
        "description": description,
        "published_at": "",
        "headings": headings[:30],
        "body_text": body_text,
        "facts": facts,
        "images": ranked_images,
    }


def _local_tag(tag: str) -> str:
    if not isinstance(tag, str):
        return ""
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _strip_html_fragment(raw: str, base_url: str) -> tuple[str, list[dict]]:
    if not raw:
        return "", []
    unescaped = htmllib.unescape(raw)
    imgs: list[dict] = []
    for m in _MD_HTML_IMG_RE.finditer(unescaped):
        attrs = {}
        for am in _HTML_ATTR_RE.finditer(m.group(1)):
            k = am.group(1).lower()
            v = am.group(2) if am.group(2) is not None else (am.group(3) if am.group(3) is not None else (am.group(4) or ""))
            attrs[k] = v
        src = (attrs.get("src") or "").strip()
        full = _resolve_image_url(src, base_url)
        if full:
            imgs.append({
                "url": full,
                "alt": attrs.get("alt", "").strip(),
                "source": "img",
                "width": attrs.get("width"),
                "height": attrs.get("height"),
            })
    plain = re.sub(r"\s+", " ", _HTML_TAG_STRIP_RE.sub(" ", unescaped)).strip()
    return plain, imgs


def parse_rss_source(
    url: str,
    xml_text: str,
    *,
    max_items: int = 5,
    max_images: int = 8,
) -> dict:
    """Parse an RSS 2.0 or Atom 1.0 feed with stdlib `xml.etree.ElementTree`."""
    raw_xml = (xml_text or "").strip()
    if not raw_xml:
        raise ValueError("RSS/Atom XML text is empty")
    if _XML_FORBIDDEN_RE.search(raw_xml):
        raise ValueError("XML DTD/ENTITY declarations are forbidden")

    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError as exc:
        raise ValueError(f"invalid RSS/Atom XML: {exc}") from None

    root_tag = _local_tag(root.tag)
    feed_title = ""
    feed_desc = ""
    feed_published = ""
    feed_images: list[dict] = []
    items: list[dict] = []
    item_limit = max(0, int(max_items))

    if root_tag == "feed":
        # Atom 1.0
        for child in root:
            ctag = _local_tag(child.tag)
            if ctag == "title" and not feed_title:
                feed_title = (child.text or "").strip()
            elif ctag in ("subtitle", "tagline") and not feed_desc:
                feed_desc = (child.text or "").strip()
            elif ctag in ("updated", "published") and not feed_published:
                feed_published = (child.text or "").strip()
            elif ctag == "entry" and len(items) < item_limit:
                it_title = ""
                it_link = ""
                it_summary = ""
                it_pub = ""
                it_imgs: list[dict] = []
                for ec in child:
                    etag = _local_tag(ec.tag)
                    if etag == "title" and not it_title:
                        it_title = (ec.text or "").strip()
                    elif etag == "link":
                        href = (ec.attrib.get("href") or "").strip()
                        rel = (ec.attrib.get("rel") or "alternate").strip().lower()
                        ltype = (ec.attrib.get("type") or "").strip().lower()
                        if rel == "enclosure" and ltype.startswith("image/") and href:
                            it_imgs.append({"url": urljoin(url, href), "alt": it_title, "source": "enclosure"})
                        elif href and (rel == "alternate" or not it_link):
                            it_link = urljoin(url, href)
                    elif etag in ("summary", "content"):
                        plain, emb_imgs = _strip_html_fragment(ec.text or "", it_link or url)
                        if plain and (not it_summary or len(plain) > len(it_summary)):
                            it_summary = plain
                        it_imgs.extend(emb_imgs)
                    elif etag in ("published", "updated") and not it_pub:
                        it_pub = (ec.text or "").strip()
                    elif etag in ("content", "thumbnail") and ec.attrib.get("url"):
                        mtype = (ec.attrib.get("type") or "").lower()
                        medium = (ec.attrib.get("medium") or "").lower()
                        if etag == "thumbnail" or not mtype or mtype.startswith("image/") or medium == "image":
                            it_imgs.append({
                                "url": urljoin(url, ec.attrib["url"].strip()),
                                "alt": it_title,
                                "source": "media:content",
                                "width": ec.attrib.get("width"),
                                "height": ec.attrib.get("height"),
                            })
                ranked_item_imgs = rank_extracted_images(it_imgs, context_text=f"{it_title} {it_summary}", max_images=max_images)
                feed_images.extend(it_imgs)
                items.append({
                    "title": it_title,
                    "link": it_link,
                    "summary": it_summary[:1200],
                    "published_at": it_pub,
                    "images": ranked_item_imgs,
                })
    else:
        # RSS 2.0 (or RDF)
        channel = next((c for c in root if _local_tag(c.tag) == "channel"), root)
        for child in channel:
            ctag = _local_tag(child.tag)
            if ctag == "title" and not feed_title:
                feed_title = (child.text or "").strip()
            elif ctag == "description" and not feed_desc:
                feed_desc, _ = _strip_html_fragment(child.text or "", url)
            elif ctag in ("lastbuilddate", "pubdate") and not feed_published:
                feed_published = (child.text or "").strip()
            elif ctag == "image":
                img_u = next(((ic.text or "").strip() for ic in child if _local_tag(ic.tag) == "url"), "")
                if img_u:
                    feed_images.append({"url": urljoin(url, img_u), "alt": feed_title, "source": "meta"})
            elif ctag == "item" and len(items) < item_limit:
                it_title = ""
                it_link = ""
                it_summary = ""
                it_pub = ""
                it_imgs: list[dict] = []
                for ic in child:
                    itag = _local_tag(ic.tag)
                    if itag == "title" and not it_title:
                        it_title = (ic.text or "").strip()
                    elif itag == "link" and not it_link:
                        it_link = urljoin(url, (ic.text or "").strip())
                    elif itag in ("description", "encoded"):
                        plain, emb_imgs = _strip_html_fragment(ic.text or "", it_link or url)
                        if plain and (not it_summary or len(plain) > len(it_summary)):
                            it_summary = plain
                        it_imgs.extend(emb_imgs)
                    elif itag in ("pubdate", "date", "published", "updated") and not it_pub:
                        it_pub = (ic.text or "").strip()
                    elif itag == "enclosure":
                        eurl = (ic.attrib.get("url") or "").strip()
                        etype = (ic.attrib.get("type") or "").lower()
                        if eurl and (not etype or etype.startswith("image/")):
                            it_imgs.append({"url": urljoin(url, eurl), "alt": it_title, "source": "enclosure"})
                    elif itag in ("content", "thumbnail") and ic.attrib.get("url"):
                        mtype = (ic.attrib.get("type") or "").lower()
                        medium = (ic.attrib.get("medium") or "").lower()
                        if itag == "thumbnail" or not mtype or mtype.startswith("image/") or medium == "image":
                            it_imgs.append({
                                "url": urljoin(url, ic.attrib["url"].strip()),
                                "alt": it_title,
                                "source": "media:content",
                                "width": ic.attrib.get("width"),
                                "height": ic.attrib.get("height"),
                            })
                ranked_item_imgs = rank_extracted_images(it_imgs, context_text=f"{it_title} {it_summary}", max_images=max_images)
                feed_images.extend(it_imgs)
                items.append({
                    "title": it_title,
                    "link": it_link,
                    "summary": it_summary[:1200],
                    "published_at": it_pub,
                    "images": ranked_item_imgs,
                })

    headings = [it["title"] for it in items if it.get("title")]
    blocks = [part for part in (feed_title, feed_desc) if part]
    for it in items:
        if it.get("title"):
            blocks.append(it["title"])
        if it.get("summary"):
            blocks.append(it["summary"])

    body_text = "\n".join(blocks)[:MAX_BODY_CHARS]
    facts = _extract_facts(blocks, limit=MAX_FACTS)
    ranked_images = rank_extracted_images(
        feed_images,
        context_text=" ".join(part for part in (feed_title, feed_desc, *headings) if part),
        max_images=max_images,
    )

    return {
        "url": url,
        "url_norm": normalize_source_url(url),
        "source_kind": "rss",
        "title": feed_title or (headings[0] if headings else ""),
        "description": feed_desc,
        "published_at": feed_published,
        "headings": headings,
        "body_text": body_text,
        "facts": facts,
        "images": ranked_images,
        "items": items,
    }


def _extract_youtube_video_id(url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    path_parts = [p for p in (parsed.path or "").split("/") if p]
    cand = ""
    if host == "youtu.be" and path_parts:
        cand = path_parts[0]
    elif path_parts and path_parts[0] == "watch":
        params = dict(parse_qsl(parsed.query))
        cand = params.get("v", "")
    elif len(path_parts) >= 2 and path_parts[0] in ("shorts", "embed", "live", "v"):
        cand = path_parts[1]
    cand = cand.strip()
    return cand if _YOUTUBE_ID_RE.fullmatch(cand) else ""


def _youtube_thumbnail_candidates(video_id: str, title: str = "") -> list[dict]:
    if not video_id:
        return []
    return [
        {
            "url": f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
            "alt": title or f"YouTube video {video_id} thumbnail",
            "source": "youtube_thumbnail",
            "width": 1280,
            "height": 720,
        },
        {
            "url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            "alt": title or f"YouTube video {video_id} thumbnail",
            "source": "youtube_thumbnail",
            "width": 480,
            "height": 360,
        },
    ]


def _http_get_source(
    url: str,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    resolve_dns: bool = True,
    accept: str = "text/html,application/xhtml+xml,application/xml,application/rss+xml,application/json;q=0.9,*/*;q=0.8",
) -> tuple[str, str, str]:
    """Fetch a public URL via `adapters.network.request` with hop-by-hop SSRF validation and 2 MB cap."""
    current_url = brand_crawl.validate_crawl_url(url, resolve_dns=resolve_dns)
    headers = {
        "User-Agent": brand_crawl.USER_AGENT,
        "Accept": accept,
    }
    for hop in range(MAX_REDIRECTS + 1):
        try:
            status, resp_headers, body = network.request(
                "GET",
                current_url,
                headers=headers,
                timeout=timeout,
                follow_redirects=False,
                max_bytes=MAX_BODY_BYTES,
            )
        except TypeError:
            status, resp_headers, body = network.request("GET", current_url, headers=headers, timeout=timeout)

        hdr_lower = {str(k).lower(): str(v) for k, v in (resp_headers or {}).items()}
        final_url = hdr_lower.get(network.FINAL_URL.lower(), "").strip()
        if final_url and final_url != current_url:
            current_url = brand_crawl.validate_crawl_url(final_url, resolve_dns=resolve_dns)
        if status in (301, 302, 303, 307, 308):
            if hop >= MAX_REDIRECTS:
                raise ValueError(f"too many redirects (>{MAX_REDIRECTS}) while fetching {url}")
            location = hdr_lower.get("location", "").strip()
            if not location:
                raise ValueError(f"redirect ({status}) missing Location header from {current_url}")
            next_url = urljoin(current_url, location)
            current_url = brand_crawl.validate_crawl_url(next_url, resolve_dns=resolve_dns)
            continue
        if not 200 <= status < 300:
            raise network.HttpError(status, current_url, (body or b"")[:400].decode("utf-8", errors="replace"))
        resp_ct = hdr_lower.get("content-type", "")
        text = (body or b"")[:MAX_BODY_BYTES].decode("utf-8", errors="ignore")
        return text, resp_ct, current_url
    raise ValueError(f"too many redirects (>{MAX_REDIRECTS}) while fetching {url}")


def _extract_youtube_source(
    url: str,
    *,
    html_override: str | None = None,
    content_type: str = "",
    max_images: int = 8,
    resolve_dns: bool = True,
) -> dict:
    video_id = _extract_youtube_video_id(url)
    title = ""
    author = ""
    description = ""
    published_at = ""
    headings: list[str] = []
    body_text = ""
    facts: list[str] = []
    raw_images: list[dict] = []

    def _merge_oembed(doc: dict) -> None:
        nonlocal title, author
        if isinstance(doc.get("title"), str) and doc["title"].strip() and not title:
            title = doc["title"].strip()
        if isinstance(doc.get("author_name"), str) and doc["author_name"].strip() and not author:
            author = doc["author_name"].strip()
        thumb = doc.get("thumbnail_url")
        if isinstance(thumb, str) and thumb.strip():
            raw_images.append({
                "url": thumb.strip(),
                "alt": title,
                "source": "youtube_thumbnail",
                "width": doc.get("thumbnail_width"),
                "height": doc.get("thumbnail_height"),
            })

    def _merge_html(raw_html: str) -> None:
        nonlocal title, author, description, published_at, headings, body_text, facts
        parsed = parse_html_source(url, raw_html, max_images=max_images)
        if not title and parsed["title"]:
            title = parsed["title"]
        if not author and parsed.get("author"):
            author = str(parsed["author"])
        if not description and parsed["description"]:
            description = parsed["description"]
        if not published_at and parsed["published_at"]:
            published_at = parsed["published_at"]
        if not headings and parsed["headings"]:
            headings = parsed["headings"]
        if not body_text and parsed["body_text"]:
            body_text = parsed["body_text"]
        if not facts and parsed["facts"]:
            facts = parsed["facts"]
        raw_images.extend(parsed["images"])

    if html_override is not None:
        stripped = html_override.lstrip()
        if stripped.startswith("{") or "json" in (content_type or "").lower():
            try:
                oembed_doc = json.loads(html_override)
            except ValueError:
                oembed_doc = {}
            if isinstance(oembed_doc, dict):
                _merge_oembed(oembed_doc)
                if isinstance(oembed_doc.get("description"), str) and oembed_doc["description"].strip():
                    description = oembed_doc["description"].strip()
        else:
            _merge_html(html_override)
    else:
        oembed_url = f"https://www.youtube.com/oembed?url={quote(url, safe='')}&format=json"
        got_html_fallback = False
        try:
            oe_text, oe_ct, _ = _http_get_source(oembed_url, resolve_dns=resolve_dns, accept="application/json,*/*;q=0.8")
            if oe_text.lstrip().startswith("{"):
                _merge_oembed(json.loads(oe_text))
            elif _HTML_DOC_CUE_RE.search(oe_text[:1024]):
                _merge_html(oe_text)
                got_html_fallback = True
        except Exception:
            pass

        if not got_html_fallback and (not description or not title):
            try:
                page_text, _, _ = _http_get_source(url, resolve_dns=resolve_dns)
                if page_text.lstrip().startswith("{"):
                    _merge_oembed(json.loads(page_text))
                else:
                    _merge_html(page_text)
            except Exception:
                if not title and not video_id:
                    raise

    raw_images.extend(_youtube_thumbnail_candidates(video_id, title))
    if not body_text:
        body_parts = [p for p in (title, f"By {author}" if author else "", description) if p]
        body_text = "\n".join(body_parts)[:MAX_BODY_CHARS]
    if not headings and title:
        headings = [title]
    if not facts:
        facts = _extract_facts([title, description, body_text], limit=MAX_FACTS)

    ranked_images = rank_extracted_images(
        raw_images,
        context_text=" ".join(p for p in (title, author, description) if p),
        max_images=max_images,
    )

    return {
        "url": url,
        "url_norm": normalize_source_url(url),
        "source_kind": "youtube",
        "title": title,
        "author": author,
        "video_id": video_id,
        "description": description,
        "published_at": published_at,
        "headings": headings,
        "body_text": body_text[:MAX_BODY_CHARS],
        "facts": facts[:MAX_FACTS],
        "images": ranked_images,
    }


def _looks_like_rss_xml(text: str) -> bool:
    head = (text or "").lstrip()[:600].lower()
    if "<html" in head or "<!doctype html" in head:
        return False
    return bool(re.search(r"<(?:rss|feed|rdf:rdf)\b", head))


def _looks_like_markdown(text: str, content_type: str = "") -> bool:
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct in ("text/markdown", "text/x-markdown", "text/plain"):
        return True
    head = (text or "").lstrip()[:1024]
    if _HTML_DOC_CUE_RE.search(head):
        return False
    return bool(re.search(r"(?:^|\n)#{1,3}\s+\S", text or "") or _MD_IMAGE_RE.search(text or ""))


def extract_source(
    url: str,
    *,
    html_override: str | None = None,
    content_type: str = "",
    max_images: int = 8,
    resolve_dns: bool = True,
) -> dict:
    """Safely validate and extract structured facts and ranked images from a web, GitHub, YouTube, or RSS URL."""
    safe_url = brand_crawl.validate_crawl_url(url, resolve_dns=resolve_dns)
    initial_kind = detect_source_kind(safe_url, content_type=content_type)

    if initial_kind == "youtube":
        return _extract_youtube_source(
            safe_url,
            html_override=html_override,
            content_type=content_type,
            max_images=max_images,
            resolve_dns=resolve_dns,
        )

    if html_override is None:
        raw_text, resp_ct, final_url = _http_get_source(safe_url, resolve_dns=resolve_dns)
        effective_ct = content_type or resp_ct
    else:
        raw_text = html_override
        effective_ct = content_type
        final_url = safe_url

    kind = detect_source_kind(final_url, content_type=effective_ct)
    if kind == "web" and _looks_like_rss_xml(raw_text):
        kind = "rss"

    if kind == "rss":
        result = parse_rss_source(final_url, raw_text, max_images=max_images)
    elif kind == "youtube":
        result = _extract_youtube_source(
            final_url,
            html_override=raw_text,
            content_type=effective_ct,
            max_images=max_images,
            resolve_dns=resolve_dns,
        )
    elif kind == "github" and _looks_like_markdown(raw_text, content_type=effective_ct):
        result = _parse_markdown_source(final_url, raw_text, max_images=max_images)
        result["source_kind"] = "github"
    else:
        result = parse_html_source(final_url, raw_text, max_images=max_images)
        result["source_kind"] = kind

    result["url"] = final_url
    result["url_norm"] = normalize_source_url(final_url)
    result["body_text"] = str(result.get("body_text") or "")[:MAX_BODY_CHARS]
    result["facts"] = list(result.get("facts") or ())[:MAX_FACTS]
    result["images"] = list(result.get("images") or ())[: max(0, int(max_images))]
    return result
