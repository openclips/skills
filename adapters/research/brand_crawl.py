"""Pure I/O website brand intelligence crawler.

Extracts title, meta description, headlines, palette hex hints, social links, and key
offer/pricing copy via `adapters.network.request` and stdlib `html.parser`. Zero imports from `core/`.
"""
from __future__ import annotations

from collections import Counter
import html as htmllib
from html.parser import HTMLParser
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlparse

from adapters import network

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 5

_HEX_COLOR_RE = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_VALUE_RE = re.compile(r"[\w-]+\s*:\s*([^;{}]+)(?=[;}])")      # what a style sheet sets, and not what it sets it on
_SUBPAGE_HINTS = re.compile(
    r"/(?:pricing|plans|about|products?|services?|features?|offers?|solutions?|"
    r"shop|store|faq|contact|esim|buy[-_]?esim|countries|destinations|global|packages?|"
    r"cjenovnik|cenovnik|usluge|o-nama|proizvodi|ponuda|tarif\w*)",
    re.IGNORECASE,
)
_OFFER_COPY_RE = re.compile(
    r"(?:[$€£]\s?\d[\d,.]*|\b\d[\d,.]*\s?(?:€|eur|usd|rsd|km|bam)\b|"
    r"\b\d{1,2}\s?%\s?(?:off|cashback|back|popust\w*|ke[sš]bek\w*)\b|"
    r"\b\d[\d,.]*\+\s*(?:countries|regions|travell?ers|users|customers|zemalja|korisnika|putnika)\b|"
    r"\b(?:free\s+(?:trial|shipping|delivery|demo|consult\w*)|money[- ]back|book\s+a\s+demo|"
    r"no\s+roaming(?:\s+(?:fees?|charges?))?|unlimited\s+data|pay\s+as\s+you\s+go|no\s+contract|"
    r"instant\s+delivery|24/7\s+(?:customer\s+)?support|starting\s+at|per\s+month|/mo|"
    r"bez\s+rominga|neograni[cč]en\w*\s+(?:internet|podac\w*)|bez\s+ugovora|"
    r"besplatn\w*\s+(?:prob\w*|dostav\w*|konsultacij\w*)|"
    r"garancij\w*|povrat\s+novca|ve[cć]\s+od|mj?ese[cč]no|popust\w*|akcij\w*)\b)",
    re.IGNORECASE | re.UNICODE,
)

_SOCIAL_HOSTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("youtube", ("youtube.com", "youtu.be")),
    ("instagram", ("instagram.com",)),
    ("tiktok", ("tiktok.com",)),
    ("facebook", ("facebook.com", "fb.com")),
    ("linkedin", ("linkedin.com",)),
    ("x", ("x.com", "twitter.com")),
    ("threads", ("threads.net",)),
    ("pinterest", ("pinterest.com",)),
)

_NEUTRAL_HEX = frozenset({"#FFFFFF", "#000000", "#F5F5F5", "#EEEEEE", "#CCCCCC", "#333333", "#222222", "#111111"})


def _is_public_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True only when `ip_obj` is a globally routable public IP address."""
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return (
        ip_obj.is_global
        and not ip_obj.is_private
        and not ip_obj.is_loopback
        and not ip_obj.is_link_local
        and not ip_obj.is_multicast
        and not ip_obj.is_reserved
        and not ip_obj.is_unspecified
    )


def validate_crawl_url(url: str, *, resolve_dns: bool = True) -> str:
    """Validate that `url` is a safe public http(s) URL (blocks private, CGNAT, loopback, metadata,
    alternative IPv4 literals, and DNS-resolved non-public targets)."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError("URL must be a non-empty string")
    clean = url.strip()
    if any(ch in clean for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL contains forbidden control characters")
    parsed = urlparse(clean)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(f"only http(s) URLs are allowed; got {url}")
    if parsed.username or parsed.password:
        raise ValueError("credentials embedded in URL are forbidden")
    # Access port early so malformed ports raise ValueError.
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise ValueError(f"URL has no host: {url}")
    if host in network.BLOCKED_HOSTS or any(host.endswith(suf) for suf in network.BLOCKED_SUFFIXES):
        raise ValueError(f"internal or loopback host is forbidden: {host}")
    try:
        ip: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if not _is_public_ip(ip):
            raise ValueError(f"private or non-public IP address is forbidden: {host}")
        return clean

    # Reject alternative/obfuscated IPv4 literals such as `127.1`, `2130706433`, `0x7f000001`.
    try:
        packed = socket.inet_aton(host)
    except OSError:
        packed = None
    if packed is not None:
        alt_ip = ipaddress.IPv4Address(packed)
        if not _is_public_ip(alt_ip):
            raise ValueError(f"private or non-public IP address is forbidden: {host}")
        raise ValueError(f"non-canonical IPv4 address is forbidden: {host}")

    if resolve_dns:
        public_addresses(host, port)
    return clean


def public_addresses(host: str, port: int) -> tuple[str, ...]:
    """Where a name leads, when all of it is public. Whoever connects to one of these cannot be sent elsewhere by a second look."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError(f"DNS lookup failed for {host}: {exc}") from None
    if not infos:
        raise ValueError(f"DNS lookup returned no addresses for {host}")
    found: list[str] = []
    for info in infos:
        addr = str(info[4][0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr)
        except ValueError:
            raise ValueError(f"unparseable resolved IP for {host}: {addr}") from None
        if not _is_public_ip(resolved_ip):
            raise ValueError(f"host {host} resolves to non-public IP {addr}")
        found.append(addr)
    return tuple(dict.fromkeys(found))


def _normalize_hex(raw: str) -> str:
    digits = raw.lstrip("#").upper()
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits}"


class _BrandHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.og_title: str = ""
        self.meta_description: str = ""
        self.og_description: str = ""
        self.theme_colors: list[str] = []
        self.headlines: list[str] = []
        self.style_chunks: list[str] = []
        self.inline_styles: list[str] = []
        self.hrefs: list[str] = []
        self.logos: list[str] = []            # pictures that call themselves a logo, as they come: the owner's stands first
        self.logo_candidates: list[str] = []
        self.text_blocks: list[str] = []

        self._in_title = False
        self._in_style = False
        self._skip_depth = 0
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
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if attr_map.get("style"):
            self.inline_styles.append(attr_map["style"])

        if t == "title" and self._skip_depth == 0:     # a drawing has a title of its own
            self._in_title = True
        elif t == "style":
            self._in_style = True
            self._skip_depth += 1
        elif t in ("script", "noscript", "svg"):
            self._skip_depth += 1
        elif t == "meta":
            name = attr_map.get("name", "").strip().lower()
            prop = attr_map.get("property", "").strip().lower()
            content = attr_map.get("content", "").strip()
            if name == "description" and content and not self.meta_description:
                self.meta_description = content
            elif prop == "og:description" and content and not self.og_description:
                self.og_description = content
            elif prop == "og:title" and content and not self.og_title:
                self.og_title = content
            elif name == "theme-color" and content:
                self.theme_colors.append(content)
            elif prop == "og:image" and content:
                self.logo_candidates.append(content)
        elif t == "link":
            rel = attr_map.get("rel", "").strip().lower()
            href = attr_map.get("href", "").strip()
            if href and any(tok in rel for tok in ("icon", "apple-touch-icon", "mask-icon")):
                self.logo_candidates.append(href)
        elif t == "img":
            src = (attr_map.get("src") or attr_map.get("data-src") or "").strip()
            hints = " ".join((src, attr_map.get("alt", ""), attr_map.get("class", ""), attr_map.get("id", ""))).lower()
            is_payment_or_third_party = any(
                tok in hints for tok in ("payment", "stripe", "visa", "mastercard", "paypal", "apple_pay", "google_pay", "amex", "maestro")
            )
            if src and not src.startswith("data:") and not is_payment_or_third_party and ("logo" in hints or "brand" in hints):
                self.logos.append(src)
        elif t == "a" and attr_map.get("href"):
            self.hrefs.append(attr_map["href"].strip())
        elif t in ("h1", "h2", "h3") and self._skip_depth == 0:
            self._flush_block()
            self._heading_tag = t
            self._heading_buf = []
        elif t in ("p", "div", "li", "section", "article", "tr", "td", "span", "button", "br"):
            if t in ("p", "div", "li", "section", "article", "tr", "br"):
                self._flush_block()

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "title":
            self._in_title = False
        elif t == "style":
            self._in_style = False
            self._skip_depth = max(0, self._skip_depth - 1)
        elif t in ("script", "noscript", "svg"):
            self._skip_depth = max(0, self._skip_depth - 1)
        elif t == self._heading_tag:
            text = re.sub(r"\s+", " ", " ".join(self._heading_buf)).strip()
            if text and text not in self.headlines:
                self.headlines.append(text)
                self.text_blocks.append(text)
            self._heading_tag = None
            self._heading_buf = []
        elif t in ("p", "div", "li", "section", "article", "tr"):
            self._flush_block()

    def handle_data(self, data: str) -> None:
        if not data:
            return
        if self._in_title:
            self.title_parts.append(data)
        if self._in_style:
            self.style_chunks.append(data)
            return
        if self._skip_depth > 0:
            return
        if self._heading_tag is not None:
            self._heading_buf.append(data)
        else:
            self._block_buf.append(data)


def _classify_social_url(full_url: str) -> str | None:
    try:
        host = (urlparse(full_url).hostname or "").lower().removeprefix("www.").removeprefix("m.")
    except ValueError:
        return None
    for name, domains in _SOCIAL_HOSTS:
        if any(host == dom or host.endswith("." + dom) for dom in domains):
            return name
    return None


def parse_brand_html(raw_html: str, url: str, *, excerpt_budget: int = 4000) -> dict:
    """Parse one HTML page into structured brand intelligence signals."""
    parser = _BrandHTMLParser()
    parser.feed(raw_html or "")
    parser.close()
    parser._flush_block()

    title = re.sub(r"\s+", " ", " ".join(parser.title_parts)).strip() or parser.og_title
    meta_desc = parser.meta_description or parser.og_description

    # Palette hex hints from theme-color, <style> blocks, and inline style attributes.
    color_counts: Counter[str] = Counter()
    for tc in parser.theme_colors:
        for m in _HEX_COLOR_RE.finditer(tc):
            color_counts[_normalize_hex(m.group(1))] += 5
    for blob in (" ".join(_VALUE_RE.findall("\n".join(parser.style_chunks))), *parser.inline_styles):     # a name such as `#add` before a brace is no colour
        for m in _HEX_COLOR_RE.finditer(blob):
            color_counts[_normalize_hex(m.group(1))] += 1

    chromatic = [c for c, _ in color_counts.most_common() if c not in _NEUTRAL_HEX]
    neutrals = [c for c, _ in color_counts.most_common() if c in _NEUTRAL_HEX]
    palette_hex = (chromatic + neutrals)[:8]

    # Social links & high-value internal subpages.
    base_host = (urlparse(url).hostname or "").lower()
    social_links: dict[str, list[str]] = {}
    internal_links: list[str] = []
    seen_internal: set[str] = {url.rstrip("/")}

    for href in parser.hrefs:
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urljoin(url, htmllib.unescape(href)).split("#")[0].rstrip("/")
        parsed = urlparse(full)
        if parsed.scheme not in ("http", "https"):
            continue
        soc = _classify_social_url(full)
        if soc:
            bucket = social_links.setdefault(soc, [])
            if full not in bucket:
                bucket.append(full)
            continue
        if (parsed.hostname or "").lower() == base_host and full not in seen_internal:
            if not re.search(r"\.(?:pdf|jpg|jpeg|png|webp|svg|css|js|xml|ico)$", parsed.path, re.IGNORECASE):
                if _SUBPAGE_HINTS.search(parsed.path):
                    seen_internal.add(full)
                    internal_links.append(full)

    # Offer and pricing snippets.
    offer_copy: list[str] = []
    seen_offers: set[str] = set()
    for block in parser.text_blocks:
        if len(block) > 280:
            segments = re.split(r"(?<=[.!?])\s+", block)
        else:
            segments = [block]
        for seg in segments:
            clean = seg.strip()
            if 4 <= len(clean) <= 220 and _OFFER_COPY_RE.search(clean):
                low = clean.lower()
                if low not in seen_offers:
                    seen_offers.add(low)
                    offer_copy.append(clean)
            if len(offer_copy) >= 20:
                break
        if len(offer_copy) >= 20:
            break

    logo_urls: list[str] = []
    seen_logos: set[str] = set()
    for raw_logo in (*parser.logos, *parser.logo_candidates):
        full_logo = urljoin(url, htmllib.unescape(raw_logo)).split("#")[0].strip()
        if urlparse(full_logo).scheme in ("http", "https") and full_logo not in seen_logos:
            seen_logos.add(full_logo)
            logo_urls.append(full_logo)
        if len(logo_urls) >= 6:
            break

    body_excerpt = "\n".join(parser.text_blocks)[:excerpt_budget]
    return {
        "url": url,
        "domain": base_host.removeprefix("www."),
        "title": title,
        "meta_description": meta_desc,
        "headlines": parser.headlines[:25],
        "palette_hex": palette_hex,
        "logo_urls": logo_urls,
        "social_links": social_links,
        "offer_copy": offer_copy,
        "internal_links": internal_links,
        "body_excerpt": body_excerpt,
    }


def _http_get_text(url: str, timeout: int = 15) -> str:
    current_url = validate_crawl_url(url, resolve_dns=True)
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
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
            # Compatibility with simple test fakes monkeypatching `network.request` with legacy kwargs
            status, resp_headers, body = network.request("GET", current_url, headers=headers, timeout=timeout)
        hdr_lower = {str(k).lower(): str(v) for k, v in (resp_headers or {}).items()}
        final_url = hdr_lower.get(network.FINAL_URL.lower(), "").strip()
        if final_url and final_url != current_url:
            current_url = validate_crawl_url(final_url, resolve_dns=True)
        if status in (301, 302, 303, 307, 308):
            if hop >= MAX_REDIRECTS:
                raise ValueError(f"too many redirects (>{MAX_REDIRECTS}) while fetching {url}")
            location = hdr_lower.get("location", "").strip()
            if not location:
                raise ValueError(f"redirect ({status}) missing Location header from {current_url}")
            next_url = urljoin(current_url, location)
            current_url = validate_crawl_url(next_url, resolve_dns=True)
            continue
        if not 200 <= status < 300:
            raise network.HttpError(status, current_url, (body or b"")[:400].decode("utf-8", errors="replace"))
        return (body or b"")[:MAX_BODY_BYTES].decode("utf-8", errors="ignore")
    raise ValueError(f"too many redirects (>{MAX_REDIRECTS}) while fetching {url}")


def _clamp_subpages(value: object) -> int:
    if value is None:
        return 2
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("`max_subpages` must be an integer between 0 and 5")
    num = int(value)
    return max(0, min(5, num))


def _clamp_timeout(value: object) -> int:
    if value is None:
        return 10
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("`timeout` must be a number between 1 and 15")
    num = int(round(float(value)))
    return max(1, min(15, num))


def crawl_brand_site(
    url: str,
    *,
    max_subpages: int | None = 3,
    timeout: int | None = 15,
    fetcher=None,
) -> dict:
    """Crawl a brand homepage plus up to `max_subpages` (clamped 0..5) high-value internal pages."""
    clamped_subpages = _clamp_subpages(max_subpages)
    clamped_timeout = _clamp_timeout(timeout)
    resolve_dns = fetcher is None
    safe_url = validate_crawl_url(url, resolve_dns=resolve_dns)
    get_html = fetcher if callable(fetcher) else (lambda u: _http_get_text(u, timeout=clamped_timeout))
    max_subpages = clamped_subpages
    timeout = clamped_timeout

    home_html = get_html(safe_url)
    home = parse_brand_html(home_html, safe_url)

    headlines = list(home["headlines"])
    palette_counts: Counter[str] = Counter({c: 2 for c in home["palette_hex"]})
    social_links: dict[str, list[str]] = {k: list(v) for k, v in home["social_links"].items()}
    offer_copy = list(home["offer_copy"])
    seen_offers = {s.lower() for s in offer_copy}
    pages_crawled = [safe_url]
    excerpts = [home["body_excerpt"]] if home["body_excerpt"] else []

    for sub_url in home["internal_links"][: max(0, int(max_subpages))]:
        try:
            safe_sub = validate_crawl_url(sub_url, resolve_dns=resolve_dns)
            sub_html = get_html(safe_sub)
        except Exception:
            continue
        parsed = parse_brand_html(sub_html, safe_sub, excerpt_budget=2000)
        pages_crawled.append(safe_sub)
        for h in parsed["headlines"]:
            if h not in headlines and len(headlines) < 40:
                headlines.append(h)
        for col in parsed["palette_hex"]:
            palette_counts[col] += 1
        for plat, links in parsed["social_links"].items():
            bucket = social_links.setdefault(plat, [])
            for link in links:
                if link not in bucket:
                    bucket.append(link)
        for snippet in parsed["offer_copy"]:
            if snippet.lower() not in seen_offers and len(offer_copy) < 30:
                seen_offers.add(snippet.lower())
                offer_copy.append(snippet)
        if parsed["body_excerpt"]:
            excerpts.append(parsed["body_excerpt"])

    chromatic = [c for c, _ in palette_counts.most_common() if c not in _NEUTRAL_HEX]
    neutrals = [c for c, _ in palette_counts.most_common() if c in _NEUTRAL_HEX]

    return {
        "url": safe_url,
        "domain": home["domain"],
        "title": home["title"],
        "meta_description": home["meta_description"],
        "headlines": headlines,
        "palette_hex": (chromatic + neutrals)[:8],
        "logo_urls": list(home.get("logo_urls") or ()),
        "social_links": social_links,
        "offer_copy": offer_copy,
        "pages_crawled": pages_crawled,
        "body_excerpt": "\n\n".join(excerpts)[:6000],
    }
