"""OpenClips.ai API provider adapter for the platform core: default image and video generation.

Routes generation requests through the OpenClips generation proxies (`marketplace_proxy` by default,
or per-model declarative `proxy: registry_proxy` in `config/models.yaml`) using `OPENCLIPS_API_KEY`
+ `OPENCLIPS_API_BASE` authenticated via `X-Auth-Token`, so both Cloud and Local modes share one
credit wallet and access 100+ upstream image/video models without per-provider keys.

All HTTP traffic flows through `adapters/network.py` and all settings through `adapters/env.py`,
so tests that close `adapters.network.request` automatically seal this adapter. Bound local
pictures stay as path and SHA-256 fingerprint inside the prepared request on record; `submit`
verifies each hash and resizes within record limits (`adapters/pictures.py`), uploads via presigned
URL, and sends the paid generation request once with a deterministic `Idempotency-Key` header.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import threading
from pathlib import Path
from urllib.parse import urlparse

from adapters import audio as audio_adapter, env, network, pictures
from adapters.providers import PreSendError, Refused, format_host_error, is_pre_send_network_error, said_no

KEY_ENV = "OPENCLIPS_API_KEY"
BASE_ENV = "OPENCLIPS_API_BASE"
DEFAULT_API_BASE = "https://api.openclips.ai"
WORKSPACE_ENV = "OPENCLIPS_WORKSPACE_ID"
USER_AGENT = "openclips/2.0"
USD_PER_CREDIT = 0.0125   # list price of one OpenClips credit in USD (`docs/models.md`)

SENT = "pictures_sent"    # request-record metadata for picture limits; stripped before HTTP send
EDIT_MODES = ("generate", "extend", "edit")
PROXY_ROUTES = ("marketplace_proxy", "registry_proxy")
DEFAULT_PROXY = "marketplace_proxy"

# OpenClips Elements API mappings (`element:<id>`, `element:<id>:look:<look_id>`, `avatar:<id>`).
CAST_TO_ELEMENT_TYPE = {
    "character": "character",
    "avatar": "character",
    "person": "character",
    "presenter": "character",
    "presenter-portrait": "character",
    "outfit": "outfit",
    "wardrobe": "outfit",
    "clothing": "outfit",
    "look": "outfit",
    "location": "location",
    "scene": "location",
    "place": "location",
    "backdrop": "location",
    "set": "location",
    "style": "style",
    "reference": "reference",
    "asset": "reference",
    "library_asset": "reference",
    "library-asset": "reference",
    "prop": "reference",
    "branded-prop": "reference",
    "product": "reference",
    "vehicle": "reference",
    "object": "reference",
    "exact": "reference",
    "logo": "reference",
    "wordmark": "reference",
    "brand": "reference",
}
ELEMENT_DEFAULT_LABEL = {
    "character": "sheet",
    "outfit": "sheet",
    "location": "wide",
    "style": "sample",
    "reference": "image",
}
ELEMENT_UPLOAD_DEFAULT_LABEL = {
    "character": "front",
    "outfit": "front",
    "location": "wide",
    "style": "sample",
    "reference": "image",
}
ENVIRONMENT_CATEGORIES = frozenset({
    "studio",
    "kitchen",
    "office",
    "street",
    "cafe",
    "gym",
    "living_room",
    "outdoor_nature",
    "indoor",
    "outdoor",
    "urban",
    "nature",
    "other",
})
_POSITIVE_INT_ID_RE = re.compile(r"^[1-9][0-9]{0,18}$")
ELEMENT_REF_RE = re.compile(
    r"^(?:element:[1-9][0-9]{0,18}(?::look:[1-9][0-9]{0,18})?|avatar:[1-9][0-9]{0,18})$"
)

# Creative states reported by `GET /api/workspaces/{ws_id}/generated_creatives/{creative_id}/`
# (`pending`, `processing`, `success`, `failed` — plus compatibility aliases).
# Anything outside these tables is returned as `unknown` so the gate polls for `STUCK_S` and then
# pauses for a person rather than guessing what was billed.
RUNNING = ("pending", "queued", "processing", "running", "in_progress")
DONE = ("success", "completed", "succeeded", "done", "ready")
ENDED = ("failed", "error", "cancelled", "canceled")

# The answers to the one paid request that are a clear no: nothing was started, and nothing is owed.
# An answer is a clear no only when its status is in this table AND its body is a JSON error object
# from the OpenClips API (`{"error": {"code"|"status"|"message": ...}}`, `{"detail": ...}`, or
# `{"message": ...}` — never an HTML proxy/gateway error page).
# Source, and its limits: HTTP status semantics and the OpenClips `marketplace_proxy` and
# `registry_proxy` contracts (`docs/adr/0007-openclips-cloud-mapping-and-dual-renderer.md`,
# `docs/architecture.md`), including `registry_proxy` HTTP 400 (`model_spec_rejected`,
# `registry_model_served_by_marketplace`) and HTTP 404 (`model_spec_not_found`) JSON errors.
# The live backend's complete error-code table was not read for this file, so this table errs on
# the safe side.
# Not a clear no: every 5xx, 408, 409, 413, non-JSON proxy or gateway pages, and any 2xx response
# that holds no creative id (all left uncertain so a person can settle without double billing).
CLEAR_NO = {
    400: "the request, prompt, or parameters were refused",
    401: "OPENCLIPS_API_KEY was rejected or expired",
    402: "insufficient OpenClips workspace credits",
    403: "the token lacks permission for this workspace or model",
    404: "the workspace, model, or endpoint was not found",
    422: "the request failed OpenClips schema validation",
    429: "rate limit or concurrency limit reached",
}

_CACHE_LOCK = threading.Lock()
_WORKSPACE_CACHE: dict[tuple[str, str], str] = {}
_VOICE_CACHE: dict[tuple[str, str], list[dict]] = {}

MEDIA_TOOLS = frozenset({"voiceover", "music", "transcript", "sfx"})
VOICEOVER_TONES = frozenset({"premium", "educational", "direct-sell", "soft-sell", "testimonial", "viral", "hype"})
_MALE_ALIASES = frozenset({"male", "bhs_male", "bhs_narrator", "documentary", "narrator", "conversational", "founder", "creator", "brian"})
_FEMALE_ALIASES = frozenset({"female", "bhs_female", "female_warm", "female_edu", "lily"})


def clear_cache() -> None:
    """Clear the discovered-workspace and voice caches (intended for tests and token rotation)."""
    with _CACHE_LOCK:
        _WORKSPACE_CACHE.clear()
        _VOICE_CACHE.clear()


def _auth() -> tuple[str, dict[str, str]]:
    """Return `(base_url, headers)` from `OPENCLIPS_API_KEY` and optional `OPENCLIPS_API_BASE`.

    Defaults `OPENCLIPS_API_BASE` to `https://api.openclips.ai` when unset. Raises `Refused`
    before any network call when the API key is missing or an explicit base URL is not a valid
    `http(s)` URL. Never includes the API key in exception messages.
    """
    key = env.get(KEY_ENV).strip()
    if not key:
        raise Refused(f"{KEY_ENV} is not set. Add it to .env or configure your plugin; .env.example lists the names.")
    raw_base = env.get(BASE_ENV).strip()
    base = (raw_base or DEFAULT_API_BASE).rstrip("/")
    parsed = urlparse(base)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise Refused(f"{BASE_ENV} must be a valid http(s) URL.")
    return base, {"X-Auth-Token": key, "User-Agent": USER_AGENT}


def _cache_key(base: str, headers: dict[str, str]) -> tuple[str, str]:
    token = headers.get("X-Auth-Token", "")
    return (base.rstrip("/"), hashlib.sha256(token.encode()).hexdigest())


def _is_clear_no(status: int, body: str) -> bool:
    """Whether an HTTP error is a clear refusal from the OpenClips API (nothing started)."""
    if status not in CLEAR_NO:
        return False
    if said_no(status, body, CLEAR_NO):
        return True
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        return False
    if not isinstance(parsed, dict):
        return False
    for field in ("detail", "error", "message"):
        val = parsed.get(field)
        if isinstance(val, str) and val.strip():
            return True
        if isinstance(val, (list, dict)) and val:
            return True
    return False


def _extract_workspace_id(payload: object) -> str | None:
    """Extract the first workspace id from an `/api/auth/me/` JSON payload."""
    if not isinstance(payload, dict):
        return None
    workspaces = payload.get("workspaces")
    if isinstance(workspaces, list) and workspaces:
        first = workspaces[0]
        if isinstance(first, dict):
            for key in ("id", "workspace_id", "workspaceId"):
                val = first.get(key)
                if val is not None and str(val).strip():
                    return str(val).strip()
        elif first is not None and str(first).strip():
            return str(first).strip()
    for key in ("workspace_id", "workspaceId", "defaultWorkspaceId", "default_workspace_id"):
        val = payload.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    ws = payload.get("workspace")
    if isinstance(ws, dict):
        for key in ("id", "workspace_id", "workspaceId"):
            val = ws.get(key)
            if val is not None and str(val).strip():
                return str(val).strip()
    elif ws is not None and str(ws).strip():
        return str(ws).strip()
    for nested_key in ("user", "data"):
        nested = payload.get(nested_key)
        if isinstance(nested, dict):
            found_id = _extract_workspace_id(nested)
            if found_id:
                return found_id
    return None


def discover_workspace(headers: dict[str, str], base: str) -> str:
    """Resolve the active OpenClips workspace id.

    Checks `OPENCLIPS_WORKSPACE_ID` first; otherwise calls `GET {base}/api/auth/me/` and extracts
    the first workspace id, caching by `(base, sha256(token))`.
    """
    override = env.get(WORKSPACE_ENV).strip()
    if override:
        return override
    clean_base = base.rstrip("/")
    key = _cache_key(clean_base, headers)
    with _CACHE_LOCK:
        cached = _WORKSPACE_CACHE.get(key)
    if cached:
        return cached
    try:
        me = network.retry(lambda: network.call("GET", f"{clean_base}/api/auth/me/", headers=headers, timeout=30))
    except network.HttpError as e:
        if _is_clear_no(e.status, e.body):
            raise Refused(str(e)) from None
        raise
    ws_id = _extract_workspace_id(me)
    if not ws_id:
        raise Refused(
            f"OpenClips /api/auth/me/ returned no workspace id; set {WORKSPACE_ENV} explicitly."
        )
    with _CACHE_LOCK:
        _WORKSPACE_CACHE[key] = ws_id
    return ws_id


def upload_reference(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    data: bytes,
    content_type: str,
    filename: str,
) -> str:
    """Upload raw reference bytes to OpenClips presigned storage and return the public URL."""
    clean_base = base.rstrip("/")
    got = network.call(
        "POST",
        f"{clean_base}/api/workspaces/{ws_id}/generated_creatives/presigned_upload_url/",
        headers=headers,
        payload={"filename": filename, "contentType": content_type},
        timeout=60,
    )
    upload_url = got.get("uploadUrl") or got.get("upload_url")
    public_url = (
        got.get("publicUrl")
        or got.get("public_url")
        or got.get("url")
        or got.get("assetKey")
        or got.get("asset_key")
    )
    if not upload_url or not public_url:
        raise RuntimeError(f"presigned upload response missing uploadUrl/publicUrl: {str(got)[:300]}")
    status, _, body = network.request(
        "PUT",
        upload_url,
        headers={"Content-Type": content_type},
        data=data,
        timeout=180,
    )
    if not 200 <= status < 300:
        raise network.HttpError(status, upload_url, body.decode(errors="replace"))
    return str(public_url)


def _valid_positive_id(value: int | str, field: str) -> str:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{field} must be a positive integer; got {value!r}")
    raw = str(value).strip()
    if not _POSITIVE_INT_ID_RE.fullmatch(raw):
        raise ValueError(f"{field} must be a positive integer (1..19 digits); got {value!r}")
    return raw


def element_ref(element_id: int | str, look_id: int | str | None = None) -> str:
    """Format an OpenClips Element reference (`element:<id>` or `element:<id>:look:<lookId>`)."""
    eid = _valid_positive_id(element_id, "element_id")
    if look_id is not None:
        lid = _valid_positive_id(look_id, "look_id")
        return f"element:{eid}:look:{lid}"
    return f"element:{eid}"


def avatar_ref(avatar_id: int | str) -> str:
    """Format an OpenClips Avatar identity-lock reference (`avatar:<id>`)."""
    aid = _valid_positive_id(avatar_id, "avatar_id")
    return f"avatar:{aid}"


def upload_creative(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    data: bytes,
    content_type: str,
    filename: str,
    *,
    product_id: int | None = None,
    brand_id: int | None = None,
) -> dict:
    """Upload local image bytes to presigned R2 storage and register an `is_uploaded` Library creative."""
    public_url = upload_reference(base, headers, ws_id, data, content_type, filename)
    clean_base = base.rstrip("/")
    payload: dict = {"imageUrl": public_url}
    if product_id is not None:
        payload["productId"] = int(_valid_positive_id(product_id, "product_id"))
    if brand_id is not None:
        payload["brandId"] = int(_valid_positive_id(brand_id, "brand_id"))
    try:
        got = network.call(
            "POST",
            f"{clean_base}/api/workspaces/{ws_id}/generated_creatives/upload/",
            headers=headers,
            payload=payload,
            timeout=60,
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    cid = _extract_creative_id(got)
    if not cid:
        raise RuntimeError(f"OpenClips creative upload returned no id: {str(got)[:300]}")
    image_url = (
        (got.get("imageUrl") if isinstance(got, dict) else None)
        or (got.get("image_url") if isinstance(got, dict) else None)
        or public_url
    )
    return {
        "creative_id": int(_valid_positive_id(cid, "creative_id")),
        "image_url": str(image_url),
        "raw": got,
    }


def list_element_kinds(base: str, headers: dict[str, str], ws_id: str) -> dict:
    """Fetch authoritative Element types, labels, pick order, and image caps."""
    clean_base = base.rstrip("/")
    try:
        got = network.retry(
            lambda: network.call(
                "GET",
                f"{clean_base}/api/workspaces/{ws_id}/elements/kinds/",
                headers=headers,
                timeout=30,
            )
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {}


def list_elements(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    element_types: list[str] | tuple[str, ...] = (),
    search: str | None = None,
    owner_element_id: int | None = None,
    page: int = 1,
    size: int = 50,
) -> dict:
    """List workspace Elements (`GET /api/workspaces/{ws_id}/elements/`)."""
    from urllib.parse import urlencode

    clean_base = base.rstrip("/")
    query_pairs: list[tuple[str, str]] = [("page", str(max(1, int(page)))), ("size", str(max(1, min(100, int(size)))))]
    for raw_t in element_types or ():
        norm_t = str(raw_t or "").strip().lower()
        if not norm_t:
            continue
        mapped = CAST_TO_ELEMENT_TYPE.get(norm_t)
        if not mapped:
            raise Refused(
                f"Unknown cast element kind {raw_t!r}; expected one of {', '.join(sorted(CAST_TO_ELEMENT_TYPE))}."
            )
        query_pairs.append(("type", mapped))
    if search and str(search).strip():
        query_pairs.append(("search", str(search).strip()))
    if owner_element_id is not None:
        query_pairs.append(("ownerElementId", _valid_positive_id(owner_element_id, "owner_element_id")))
    url = f"{clean_base}/api/workspaces/{ws_id}/elements/?{urlencode(query_pairs)}"
    try:
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=30))
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {"items": list(got) if isinstance(got, list) else [], "total": 0, "pages": 0}


def get_element(base: str, headers: dict[str, str], ws_id: str, element_id: int | str) -> dict:
    """Fetch one Element by id (`GET /api/workspaces/{ws_id}/elements/{id}/`)."""
    eid = _valid_positive_id(element_id, "element_id")
    clean_base = base.rstrip("/")
    try:
        got = network.retry(
            lambda: network.call(
                "GET",
                f"{clean_base}/api/workspaces/{ws_id}/elements/{eid}/",
                headers=headers,
                timeout=30,
            )
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {}


def list_avatars(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    is_stock: bool | None = None,
    search: str | None = None,
    page: int = 1,
    size: int = 50,
) -> dict:
    """List workspace/stock Avatars (`GET /api/workspaces/{ws_id}/avatars/`)."""
    from urllib.parse import urlencode

    clean_base = base.rstrip("/")
    query_pairs: list[tuple[str, str]] = [("page", str(max(1, int(page)))), ("size", str(max(1, min(500, int(size)))))]
    if is_stock is not None:
        query_pairs.append(("is_stock", "true" if is_stock else "false"))
    if search and str(search).strip():
        query_pairs.append(("search", str(search).strip()))
    url = f"{clean_base}/api/workspaces/{ws_id}/avatars/?{urlencode(query_pairs)}"
    try:
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=30))
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {"items": list(got) if isinstance(got, list) else [], "total": 0, "pages": 0}


def get_avatar(base: str, headers: dict[str, str], ws_id: str, avatar_id: int | str) -> dict:
    """Fetch one Avatar (`GET /api/workspaces/{ws_id}/avatars/{id}/`) including `seedanceAssetUri`."""
    aid = _valid_positive_id(avatar_id, "avatar_id")
    clean_base = base.rstrip("/")
    try:
        got = network.retry(
            lambda: network.call(
                "GET",
                f"{clean_base}/api/workspaces/{ws_id}/avatars/{aid}/",
                headers=headers,
                timeout=30,
            )
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {}


def _avatar_train_payload(
    *,
    name: str,
    source_image_urls: list[str] | tuple[str, ...],
    rights_attested: bool,
    gender: str | None = None,
) -> dict:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise Refused("Avatar name must be non-empty.")
    urls = [str(u).strip() for u in (source_image_urls or ()) if str(u or "").strip()]
    if not urls or len(urls) > 6:
        raise Refused(f"Avatar training requires 1 to 6 source image URLs; got {len(urls)}.")
    if rights_attested is not True:
        raise Refused(
            "Avatar training requires explicit `rights_attested: true` confirming permission for the person's likeness."
        )
    payload: dict = {
        "name": clean_name,
        "sourceImageUrls": urls,
        "rightsAttested": True,
    }
    if gender is not None and str(gender).strip():
        norm_g = str(gender).strip().lower()
        if norm_g not in ("male", "female"):
            raise Refused(f"Avatar gender must be 'Male' or 'Female'; got {gender!r}.")
        payload["gender"] = "Male" if norm_g == "male" else "Female"
    return payload


def preview_avatar_train_cost(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    name: str,
    source_image_urls: list[str] | tuple[str, ...],
    rights_attested: bool = True,
    gender: str | None = None,
) -> dict:
    """Preview credit/USD cost of training a custom Avatar (free, no reservation)."""
    payload = _avatar_train_payload(
        name=name,
        source_image_urls=source_image_urls,
        rights_attested=rights_attested,
        gender=gender,
    )
    clean_base = base.rstrip("/")
    try:
        got = network.retry(
            lambda: network.call(
                "POST",
                f"{clean_base}/api/workspaces/{ws_id}/avatars/train/preview_cost/",
                headers=headers,
                payload=payload,
                timeout=30,
            )
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    raw_credits = _first_present(got, "tokenCost", "token_cost", "credits", "cost")
    credits = round(float(raw_credits), 4) if raw_credits is not None else 25.0
    usd = round(credits * USD_PER_CREDIT, 4)
    raw_bal = _first_present(got, "currentBalance", "current_balance", "balance")
    balance = round(float(raw_bal), 4) if raw_bal is not None else None
    raw_suf = _first_present(got, "sufficient", "hasEnoughCredits")
    sufficient = bool(raw_suf) if raw_suf is not None else (balance >= credits if balance is not None else None)
    return {"credits": credits, "usd": usd, "balance": balance, "sufficient": sufficient, "raw": got}


def train_avatar(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    name: str,
    source_image_urls: list[str] | tuple[str, ...],
    rights_attested: bool,
    gender: str | None = None,
) -> dict:
    """Train a custom OpenClips Avatar (syncs `seedanceAssetUri` on BytePlus automatically)."""
    payload = _avatar_train_payload(
        name=name,
        source_image_urls=source_image_urls,
        rights_attested=rights_attested,
        gender=gender,
    )
    clean_base = base.rstrip("/")
    try:
        got = network.call(
            "POST",
            f"{clean_base}/api/workspaces/{ws_id}/avatars/train",
            headers=headers,
            payload=payload,
            timeout=60,
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    if not isinstance(got, dict) or got.get("id") is None:
        raise RuntimeError(f"OpenClips avatar training returned no avatar id: {str(got)[:300]}")
    return got


def list_environments(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    page: int = 1,
    size: int = 50,
) -> dict:
    """List workspace Environments (`GET /api/workspaces/{ws_id}/environments/`)."""
    clean_base = base.rstrip("/")
    url = f"{clean_base}/api/workspaces/{ws_id}/environments/?page={max(1, int(page))}&size={max(1, min(100, int(size)))}"
    try:
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=30))
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {"items": list(got) if isinstance(got, list) else [], "total": 0, "pages": 0}


def upload_environment(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    label: str,
    thumb_url: str,
    category: str | None = None,
    mime_type: str | None = None,
) -> dict:
    """Register an uploaded Environment image (`POST /api/workspaces/{ws_id}/environments/upload/`)."""
    clean_label = str(label or "").strip()
    clean_url = str(thumb_url or "").strip()
    if not clean_label:
        raise Refused("Environment label must be non-empty.")
    if not clean_url:
        raise Refused("Environment thumb_url must be non-empty.")
    payload: dict = {"label": clean_label, "thumbUrl": clean_url}
    if category is not None and str(category).strip():
        norm_cat = str(category).strip().lower()
        if norm_cat not in ENVIRONMENT_CATEGORIES:
            raise Refused(
                f"Unknown environment category {category!r}; expected one of {', '.join(sorted(ENVIRONMENT_CATEGORIES))}."
            )
        payload["category"] = norm_cat
    if mime_type is not None and str(mime_type).strip():
        payload["mimeType"] = str(mime_type).strip()
    clean_base = base.rstrip("/")
    try:
        got = network.call(
            "POST",
            f"{clean_base}/api/workspaces/{ws_id}/environments/upload/",
            headers=headers,
            payload=payload,
            timeout=60,
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {}


def list_creatives(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    page: int = 1,
    size: int = 20,
) -> dict:
    """List workspace Library creatives (`GET /api/workspaces/{ws_id}/generated_creatives/`)."""
    clean_base = base.rstrip("/")
    url = f"{clean_base}/api/workspaces/{ws_id}/generated_creatives/?page={max(1, int(page))}&size={max(1, min(100, int(size)))}"
    try:
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=30))
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {"items": list(got) if isinstance(got, list) else [], "total": 0, "pages": 0}


def list_products(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    page: int = 1,
    size: int = 20,
) -> dict:
    """List workspace Products (`GET /api/workspaces/{ws_id}/products/`)."""
    clean_base = base.rstrip("/")
    url = f"{clean_base}/api/workspaces/{ws_id}/products/?page={max(1, int(page))}&size={max(1, min(100, int(size)))}"
    try:
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=30))
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {"items": list(got) if isinstance(got, list) else [], "total": 0, "pages": 0}


def sync_cast_element(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    *,
    name: str,
    kind: str,
    creative_ids: list[int] | tuple[int, ...] = (),
    description: str | None = None,
    element_id: int | None = None,
    label: str | None = None,
    avatar_id: int | None = None,
    voice_id: int | None = None,
    owner_element_id: int | None = None,
) -> dict:
    """Create or update an OpenClips Element corresponding to a Cast asset.

    Maps Cast kinds (`character`, `outfit`, `location`, `scene`, `place`, `style`, `reference`,
    `prop`, `product`, `library_asset`, `avatar`, `person`, `look`, etc.) to the live OpenClips
    Elements API types and labels. Uses `POST .../elements/` to create a new element or
    `PATCH .../elements/{id}/` + `POST .../elements/{id}/images/` to update an existing one.
    """
    norm_kind = str(kind or "").strip().lower()
    if norm_kind not in CAST_TO_ELEMENT_TYPE:
        raise Refused(
            f"Unknown cast element kind {kind!r}; expected one of {', '.join(sorted(CAST_TO_ELEMENT_TYPE))}."
        )
    el_type = CAST_TO_ELEMENT_TYPE[norm_kind]
    img_label = str(label).strip() if label else ELEMENT_DEFAULT_LABEL[el_type]
    clean_name = str(name or "").strip()
    if not clean_name:
        raise Refused("Element name must be non-empty.")

    try:
        cids = [int(_valid_positive_id(cid, "creative_id")) for cid in (creative_ids or ())]
        eid = int(_valid_positive_id(element_id, "element_id")) if element_id is not None else None
        aid = int(_valid_positive_id(avatar_id, "avatar_id")) if avatar_id is not None else None
        vid = int(_valid_positive_id(voice_id, "voice_id")) if voice_id is not None else None
        oid = int(_valid_positive_id(owner_element_id, "owner_element_id")) if owner_element_id is not None else None
    except ValueError as exc:
        raise Refused(str(exc)) from None

    clean_base = base.rstrip("/")
    try:
        if eid is None:
            create_payload: dict = {
                "type": el_type,
                "name": clean_name,
                "images": [{"creativeId": cid, "label": img_label} for cid in cids],
            }
            if description is not None:
                create_payload["description"] = description
            if aid is not None:
                create_payload["avatarId"] = aid
            if vid is not None:
                create_payload["voiceId"] = vid
            if oid is not None:
                create_payload["ownerElementId"] = oid
            got = network.call(
                "POST",
                f"{clean_base}/api/workspaces/{ws_id}/elements/",
                headers=headers,
                payload=create_payload,
                timeout=60,
            )
        else:
            patch_payload: dict = {"name": clean_name}
            if description is not None:
                patch_payload["description"] = description
            if aid is not None:
                patch_payload["avatarId"] = aid
            if vid is not None:
                patch_payload["voiceId"] = vid
            got = network.call(
                "PATCH",
                f"{clean_base}/api/workspaces/{ws_id}/elements/{eid}/",
                headers=headers,
                payload=patch_payload,
                timeout=60,
            )
            existing_cids: set[int] = set()
            for img in got.get("images") or ():
                if isinstance(img, dict):
                    raw_cid = img.get("creativeId") if "creativeId" in img else img.get("creative_id")
                    if raw_cid is not None:
                        existing_cids.add(int(raw_cid))
            for cid in cids:
                if cid not in existing_cids:
                    got = network.call(
                        "POST",
                        f"{clean_base}/api/workspaces/{ws_id}/elements/{eid}/images/",
                        headers=headers,
                        payload={"creativeId": cid, "label": img_label},
                        timeout=60,
                    )
                    existing_cids.add(cid)
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise

    raw_id = got.get("id") if isinstance(got, dict) else None
    final_id_raw = raw_id if raw_id is not None else eid
    if final_id_raw is None:
        raise RuntimeError(f"OpenClips Elements API returned no element id: {str(got)[:300]}")
    final_id = int(_valid_positive_id(final_id_raw, "id"))
    final_name = str((got.get("name") if isinstance(got, dict) else None) or clean_name)
    final_owner = (got.get("ownerElementId") if isinstance(got, dict) else None) or oid
    ref = element_ref(final_owner, final_id) if final_owner is not None else element_ref(final_id)
    default_status = "ready" if (cids or (isinstance(got, dict) and got.get("images"))) else "making"
    return {
        "id": final_id,
        "ref": ref,
        "mention": f"@{final_name}",
        "type": str((got.get("type") if isinstance(got, dict) else None) or el_type),
        "name": final_name,
        "status": str((got.get("status") if isinstance(got, dict) else None) or default_status),
        "avatar_id": (got.get("avatarId") if isinstance(got, dict) else None) or aid,
        "owner_element_id": final_owner,
        "cover_url": got.get("coverUrl") if isinstance(got, dict) else None,
        "images": list(got.get("images") or ()) if isinstance(got, dict) else [],
        "raw": got,
    }


def _model_id(record: dict) -> str:
    if record.get("own_id"):
        return str(record["api_id"])
    return str(record.get("marketplace_model") or record["api_id"])


def _proxy_route(record: dict) -> str:
    """Return the validated OpenClips generation proxy route for a model record.

    Reads declarative `record.get("proxy")`, defaulting to `"marketplace_proxy"` when omitted or
    empty. Invalid values fail fast via `Refused` before any network call.
    """
    raw = record.get("proxy")
    if raw is None or raw == "":
        return DEFAULT_PROXY
    if not isinstance(raw, str):
        raise Refused(
            f"Invalid OpenClips proxy route {raw!r}; expected one of {', '.join(PROXY_ROUTES)}."
        )
    route = raw.strip()
    if route not in PROXY_ROUTES:
        raise Refused(
            f"Invalid OpenClips proxy route {route!r}; expected one of {', '.join(PROXY_ROUTES)}."
        )
    return route


def _sized(record: dict, request: dict) -> dict:
    """Record active picture limits on the prepared request so a limit change alters the digest."""
    bound = pictures.limits(record)
    first = pictures.limits(record, first_frame=True)
    rules = {
        **({"side": bound[0]} if bound[0] else {}),
        **({"bytes": bound[1]} if bound[1] else {}),
        **({"first_frame": {"side": first[0], "bytes": first[1]}} if first != bound else {}),
    }
    return {**request, SENT: rules} if rules and _bound(request) else request


def _bound(request: dict) -> list[tuple[dict, tuple[int | None, int | None]]]:
    """Each bound picture in a prepared request paired with its `(side, bytes)` limits."""
    rules = request.get(SENT) or {}
    plain = (rules.get("side"), rules.get("bytes"))
    first = (
        (rules["first_frame"].get("side"), rules["first_frame"].get("bytes"))
        if "first_frame" in rules
        else plain
    )
    return [
        (img, first if img.get("role") in ("first_frame", "last_frame") else plain)
        for img in request.get("images") or ()
        if isinstance(img, dict) and "file" in img
    ]


def _media_tool(record: dict) -> str | None:
    raw = record.get("media_tool")
    if isinstance(raw, str) and raw.strip().lower() in MEDIA_TOOLS:
        return raw.strip().lower()
    return None


def _pace_stats(words: list[dict]) -> dict:
    if not words:
        return {
            "words": 0,
            "first_word_s": None,
            "last_word_s": None,
            "wpm": 0.0,
            "longest_pause_s": 0.0,
            "longest_pause_at": None,
        }
    span = words[-1]["end"] - words[0]["start"]
    gaps = [(b["start"] - a["end"], a["end"]) for a, b in zip(words, words[1:])]
    gap, at = max(gaps, default=(0.0, None))
    return {
        "words": len(words),
        "first_word_s": round(words[0]["start"], 3),
        "last_word_s": round(words[-1]["end"], 3),
        "wpm": round(len(words) / span * 60.0, 1) if span > 0 else 0.0,
        "longest_pause_s": round(max(gap, 0.0), 3),
        "longest_pause_at": round(at, 3) if at is not None else None,
    }


def list_voices(base: str, headers: dict[str, str]) -> list[dict]:
    """Fetch and cache the available OpenClips voice catalog (`GET /api/voices/`)."""
    clean_base = base.rstrip("/")
    key = _cache_key(clean_base, headers)
    with _CACHE_LOCK:
        cached = _VOICE_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        got = network.retry(
            lambda: network.call("GET", f"{clean_base}/api/voices/?size=200", headers=headers, timeout=30)
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    items = got.get("items") if isinstance(got, dict) else (got if isinstance(got, list) else [])
    voices = [v for v in (items or ()) if isinstance(v, dict) and v.get("id") is not None]
    with _CACHE_LOCK:
        _VOICE_CACHE[key] = voices
    return voices


def _resolve_voice_id(
    base: str,
    headers: dict[str, str],
    requested: str | int | None,
    *,
    language: str | None = None,
) -> int:
    """Resolve an integer OpenClips `voiceId` from an int, externalId, name, or gender alias."""
    if isinstance(requested, int) and not isinstance(requested, bool) and requested > 0:
        return requested
    raw = str(requested or "").strip()
    if raw and _POSITIVE_INT_ID_RE.fullmatch(raw):
        return int(raw)
    voices = list_voices(base, headers)
    if not voices:
        raise Refused(
            "OpenClips /api/voices/ returned no voices. Pass a numeric `voice_id` or configure a voice in your workspace."
        )
    low = raw.lower()
    if raw:
        # 1. Exact externalId (e.g. ElevenLabs voice ID saved in Account settings)
        for v in voices:
            if str(v.get("externalId") or "").strip() == raw:
                return int(v["id"])
        # 2. Exact name or first-word name match
        for v in voices:
            vname = str(v.get("name") or "").strip().lower()
            if vname == low or (vname and vname.split()[0].strip("-:,") == low):
                return int(v["id"])
    # 3. Gender + optional language preference
    want_gender: str | None = None
    if low in _MALE_ALIASES:
        want_gender = "male"
    elif low in _FEMALE_ALIASES:
        want_gender = "female"
    lang_low = str(language or "").strip().lower().split("-")[0]

    def _lang_ok(v: dict) -> bool:
        vl = str(v.get("language") or "").strip().lower()
        return bool(lang_low and vl and (vl == lang_low or vl.startswith(lang_low + "-") or lang_low in vl))

    def _gender_ok(v: dict) -> bool:
        vg = str(v.get("gender") or "").strip().lower()
        return bool(want_gender and vg == want_gender)

    if want_gender:
        for pred in (lambda v: _gender_ok(v) and _lang_ok(v), _gender_ok):
            for v in voices:
                if pred(v):
                    return int(v["id"])
    if lang_low:
        for v in voices:
            if _lang_ok(v):
                return int(v["id"])
    return int(voices[0]["id"])


def _delivery_to_tone(delivery: str | None) -> str | None:
    raw = str(delivery or "").strip().lower()
    if not raw:
        return None
    if raw in VOICEOVER_TONES:
        return raw
    if any(tok in raw for tok in ("hype", "energetic", "excited", "fast", "upbeat")):
        return "hype"
    if any(tok in raw for tok in ("viral", "punchy", "bold")):
        return "viral"
    if any(tok in raw for tok in ("educational", "explainer", "documentary", "authoritative", "measured")):
        return "educational"
    if any(tok in raw for tok in ("testimonial", "conversational", "casual", "ugc", "friendly", "natural")):
        return "testimonial"
    if any(tok in raw for tok in ("direct", "sales", "urgent")):
        return "direct-sell"
    if any(tok in raw for tok in ("soft", "warm", "gentle", "intimate")):
        return "soft-sell"
    if any(tok in raw for tok in ("premium", "luxury", "cinematic", "calm", "poetic", "solemn")):
        return "premium"
    return None


def _upload_media_creative(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    data: bytes,
    content_type: str,
    filename: str,
) -> int:
    """Presign, PUT, and register a local audio/video file as a workspace creative for transcription."""
    clean_base = base.rstrip("/")
    got = network.call(
        "POST",
        f"{clean_base}/api/workspaces/{ws_id}/generated_creatives/presigned_upload_url/",
        headers=headers,
        payload={"filename": filename, "contentType": content_type},
        timeout=60,
    )
    upload_url = got.get("uploadUrl") or got.get("upload_url")
    asset_key = got.get("assetKey") or got.get("asset_key")
    if not upload_url or not asset_key:
        raise RuntimeError(f"presigned upload response missing uploadUrl/assetKey: {str(got)[:300]}")
    status, _, body = network.request(
        "PUT",
        upload_url,
        headers={"Content-Type": content_type},
        data=data,
        timeout=180,
    )
    if not 200 <= status < 300:
        raise network.HttpError(status, upload_url, body.decode(errors="replace"))
    key_field = "videoKey" if content_type.startswith("video/") else "audioKey"
    created = network.call(
        "POST",
        f"{clean_base}/api/workspaces/{ws_id}/generated_creatives/",
        headers=headers,
        payload={key_field: str(asset_key)},
        timeout=60,
    )
    cid = _extract_creative_id(created)
    if not cid:
        raise RuntimeError(f"OpenClips media creative registration returned no id: {str(created)[:300]}")
    return int(_valid_positive_id(cid, "creative_id"))


def _prepare_media_tool(tool: str, record: dict, job: dict) -> dict:
    if tool == "voiceover":
        params = record.get("params") or {}
        raw_speed = float(job.get("speed") if job.get("speed") is not None else params.get("speed", 1.0))
        req: dict = {
            "media_tool": "voiceover",
            "model": _model_id(record),
            "text": str(job.get("prompt") if job.get("prompt") is not None else (job.get("text") or "")),
            "language": str(job.get("language") or "en"),
            "speed": round(max(0.7, min(1.2, raw_speed)), 3),
        }
        if job.get("voice_id") is not None and str(job["voice_id"]).strip():
            req["voice_id"] = str(job["voice_id"]).strip()
        if job.get("delivery"):
            req["delivery"] = str(job["delivery"])
        return req
    if tool == "music":
        seconds = float(job.get("seconds") or 15.0)
        req = {
            "media_tool": "music",
            "model": _model_id(record),
            "prompt": str(job.get("prompt") or ""),
            "seconds": round(seconds, 2),
            "instrumental": True,
        }
        if job.get("energy"):
            req["energy"] = str(job["energy"])
        if job.get("sections"):
            req["sections"] = list(job["sections"])
        return req
    if tool == "transcript":
        audio_ref = job.get("audio")
        ref = {"file": audio_ref["file"], "sha256": audio_ref["sha256"]} if isinstance(audio_ref, dict) and audio_ref.get("file") else None
        req = {
            "media_tool": "transcript",
            "model": _model_id(record),
            "audio": ref,
            "seconds": float(job.get("seconds") or 60.0),
        }
        if job.get("language"):
            req["language"] = str(job["language"])
        return req
    if tool == "sfx":
        seconds = float(job.get("seconds") or 5.0)
        return {
            "media_tool": "sfx",
            "model": _model_id(record),
            "prompt": str(job.get("prompt") or ""),
            "seconds": round(max(0.5, min(22.0, seconds)), 2),
        }
    raise ValueError(f"unsupported OpenClips media_tool: {tool}")


def prepare(record: dict, job: dict) -> dict:
    """Build the deterministic request record (never holding raw bytes of any picture)."""
    if (tool := _media_tool(record)):
        return _prepare_media_tool(tool, record, job)
    is_presenter = "presenter" in (record.get("does") or ())
    clip = is_presenter or ("seconds" in job)
    params: dict = {}
    if clip:
        if job.get("shape"):
            params["aspectRatio"] = job["shape"]
        raw_res = job.get("resolution") or (record.get("params") or {}).get("resolution", "1080p" if is_presenter else "720p")
        if str(record.get("resolution_case") or "").strip().lower() == "upper":
            raw_res = str(raw_res).upper()
        params["resolution"] = raw_res
        params["duration"] = max(1, math.ceil(float(job.get("seconds") or 10.0))) if is_presenter else int(job["seconds"])
        if not is_presenter:
            audio_param = record.get("audio_param", "generateAudio")
            if audio_param is not False:
                gen_audio = job.get("generate_audio")
                if gen_audio is None:
                    amode = str(job.get("audio_mode") or "").strip().lower()
                    if amode == "native":
                        gen_audio = True
                    elif amode == "silent":
                        gen_audio = False
                if gen_audio is not None:
                    params[str(audio_param)] = bool(gen_audio)
        if is_presenter and job.get("expressiveness"):
            params["motionExpressiveness"] = str(job["expressiveness"])
        only = record.get("params_only")
        if isinstance(only, list) and only:
            params = {k: v for k, v in params.items() if k in only}
    else:
        base_params = dict(record.get("params") or {})
        sizes = (record.get("makes") or {}).get("sizes") or {}
        if base_params:
            params.update(base_params)
        if record.get("size_param") == "aspect_ratio":
            if job.get("shape"):
                params["aspectRatio"] = job["shape"]
        elif job.get("shape") and job["shape"] in sizes:
            # Explicit WxH size already encodes aspect ratio; OpenClips Seedream schemas forbid
            # combining `aspectRatio` with an explicit `<W>x<H>` size.
            params["size"] = sizes[job["shape"]]
        elif job.get("shape"):
            params["aspectRatio"] = job["shape"]

    edit_mode = job.get("editMode") if "editMode" in job else job.get("edit_mode")
    if edit_mode is not None:
        if edit_mode not in EDIT_MODES:
            raise ValueError(f"editMode must be one of {', '.join(EDIT_MODES)}; got {edit_mode!r}")
        params["editMode"] = edit_mode

    images = [
        {"file": p["file"], "sha256": p["sha256"], "role": p.get("role", "reference")}
        for p in job.get("pictures") or ()
    ]
    frame = job.get("frame") or job.get("first_frame")
    if frame:
        images.append({"file": frame["file"], "sha256": frame["sha256"], "role": "reference" if is_presenter else "first_frame"})
    end_frame = job.get("end_frame") or job.get("last_frame")
    if end_frame and not is_presenter:
        images.append({"file": end_frame["file"], "sha256": end_frame["sha256"], "role": "last_frame"})

    request: dict = {
        "model": _model_id(record),
        "prompt": job["prompt"],
        "params": params,
        "images": images,
    }
    if is_presenter:
        audio_ref = job.get("audio")
        if isinstance(audio_ref, dict) and audio_ref.get("file"):
            request["audio"] = {"file": audio_ref["file"], "sha256": audio_ref["sha256"]}
    video_ref = job.get("video")
    if isinstance(video_ref, dict) and video_ref.get("file"):
        request["video"] = {"file": video_ref["file"], "sha256": video_ref["sha256"]}
    if isinstance(job.get("motion_guide"), dict):
        mg = dict(job["motion_guide"])
        request["motion_guide"] = mg
        if mg.get("mask_boxes"):
            params["motionMaskBoxes"] = mg["mask_boxes"]
        if mg.get("playback_rate") is not None and abs(float(mg["playback_rate"]) - 1.0) > 1e-3:
            params["motionPlaybackRate"] = float(mg["playback_rate"])
    raw_flag = job.get("raw") if "raw" in job else record.get("raw")
    if bool(raw_flag):
        request["raw"] = True

    raw_element_refs = job.get("element_refs")
    if raw_element_refs is not None:
        if isinstance(raw_element_refs, (str, bytes)) or not isinstance(raw_element_refs, (list, tuple)):
            raise ValueError("element_refs must be a list of 'element:<id>' strings")
        validated_refs: list[str] = []
        for ref in raw_element_refs:
            if not isinstance(ref, str) or not ELEMENT_REF_RE.fullmatch(ref):
                raise ValueError(f"invalid element ref: {ref!r}")
            validated_refs.append(ref)
        if validated_refs:
            request["element_refs"] = validated_refs

    attach = job.get("attach_to_element") if "attach_to_element" in job else job.get("attachToElement")
    if attach is not None:
        if not isinstance(attach, dict):
            raise ValueError("attach_to_element must be a mapping with element_id and label")
        raw_eid = attach["element_id"] if "element_id" in attach else attach.get("elementId")
        eid = int(_valid_positive_id(raw_eid, "attach_to_element.element_id"))
        attach_label = str(attach.get("label") or "").strip()
        if not attach_label:
            raise ValueError("attach_to_element.label must be a non-empty string")
        request["attach_to_element"] = {"elementId": eid, "label": attach_label}

    return _sized(record, request)


def weigh(record: dict, request: dict, folder: Path) -> dict | None:
    """Return the size of bound pictures as they will leave, or None when nothing is bound."""
    bound = _bound(request)
    if not bound:
        return None
    return pictures.weight(folder, bound)


def cost(record: dict, request: dict, usage: dict | None = None) -> dict:
    """Compute list estimate or metered cost in both USD and OpenClips credits."""
    rate = float(record.get("usd_per_credit", USD_PER_CREDIT))
    read = str(record.get("price_read", ""))
    tool = request.get("media_tool") or _media_tool(record)
    params = request.get("params") or {}
    is_video = (not tool) and ("duration" in params)

    if usage:
        if usage.get("credits") is not None:
            credits = round(float(usage["credits"]), 4)
            return {
                "usd": round(credits * rate, 4),
                "credits": credits,
                "basis": "metered",
                "read": read,
            }
        if is_video and usage.get("tokens") is not None:
            tps_map = record.get("tokens_per_second") or {}
            ups_map = record.get("usd_per_second") or {}
            cps_map = record.get("credits_per_second") or {}
            raw_res = params.get("resolution") or (record.get("params") or {}).get("resolution")
            res = raw_res if raw_res in tps_map else str(raw_res or "").lower()
            tps = tps_map.get(res)
            if tps:
                per_second = ups_map.get(res)
                if per_second is None and res in cps_map:
                    per_second = cps_map[res] * rate
                if per_second is not None:
                    usd = math.ceil(round(per_second * usage["tokens"] / tps * 10_000, 6)) / 10_000
                    credits = round(usd / rate, 4) if rate else 0.0
                    return {"usd": usd, "credits": credits, "basis": "metered", "read": read}
        if usage.get("usd") is not None:
            usd = round(float(usage["usd"]), 4)
            credits = round(usd / rate, 4) if rate else 0.0
            return {"usd": usd, "credits": credits, "basis": "metered", "read": read}

    if tool == "voiceover":
        chars = len(str(request.get("text") or ""))
        usd = math.ceil((chars / 1000.0) * float(record.get("usd_per_1k_chars", 0.08)) * 10_000) / 10_000
        credits = round(usd / rate, 4) if rate else 0.0
        return {"usd": usd, "credits": credits, "basis": "list", "read": read}
    if tool == "music":
        secs = max(10.0, float(request.get("seconds") or 15.0))
        usd = math.ceil((secs / 60.0) * float(record.get("usd_per_minute", 0.15)) * 10_000) / 10_000
        credits = round(usd / rate, 4) if rate else 0.0
        return {"usd": usd, "credits": credits, "basis": "list", "read": read}
    if tool == "transcript":
        secs = max(1.0, float(request.get("seconds") or 60.0))
        credits = round(max(1, math.ceil(secs / 10.0)) * float(record.get("credits_per_10s", 1)), 4)
        usd = round(credits * rate, 4)
        return {"usd": usd, "credits": credits, "basis": "list", "read": read}
    if tool == "sfx":
        secs = max(0.5, float(request.get("seconds") or 5.0))
        min_usd = float(record.get("credits_per_sfx", 1)) * rate
        usd = round(max(min_usd, secs * float(record.get("usd_per_second", 0.0125))), 4)
        credits = round(usd / rate, 4) if rate else 0.0
        return {"usd": usd, "credits": credits, "basis": "list", "read": read}

    if is_video:
        cps = record.get("credits_per_second") or {}
        ups = record.get("usd_per_second") or {}
        raw_res = params.get("resolution") or (record.get("params") or {}).get("resolution") or next(iter(cps or ups), "1080p")
        res = raw_res if (raw_res in cps or raw_res in ups) else str(raw_res).lower()
        duration = params["duration"]
        if res in cps:
            credits = round(float(cps[res]) * duration, 4)
            usd = round(float(ups[res]) * duration, 4) if res in ups else round(credits * rate, 4)
        else:
            usd = round(float(ups[res]) * duration, 4)
            credits = round(usd / rate, 4) if rate else 0.0
        return {"usd": usd, "credits": credits, "basis": "list", "read": read}

    if record.get("credits_per_image") is not None:
        credits = round(float(record["credits_per_image"]), 4)
        usd = (
            round(float(record["usd_per_image"]), 4)
            if record.get("usd_per_image") is not None
            else round(credits * rate, 4)
        )
    else:
        usd = round(float(record["usd_per_image"]), 4)
        credits = round(usd / rate, 4) if rate else 0.0
    return {"usd": usd, "credits": credits, "basis": "list", "read": read}


def preview_cost(record: dict, request: dict, folder: Path | None = None) -> dict:
    """Query OpenClips live `preview_cost` endpoint for exact credits, USD, balance, and sufficiency."""
    tool = request.get("media_tool") or _media_tool(record)
    route = None if tool else _proxy_route(record)
    base, headers = _auth()
    ws_id = discover_workspace(headers, base)
    if tool == "voiceover":
        voice_id = _resolve_voice_id(base, headers, request.get("voice_id"), language=request.get("language"))
        payload = {"blocks": [{"id": "b1", "text": str(request.get("text") or "")[:5000]}], "voiceId": voice_id}
        url = f"{base}/api/workspaces/{ws_id}/media/voiceovers/preview_cost/"
    elif tool == "music":
        payload = _build_music_payload(request)
        url = f"{base}/api/workspaces/{ws_id}/media/music/preview_cost/"
    elif tool == "sfx":
        payload = {
            "prompt": str(request.get("prompt") or "")[:500],
            "durationS": round(max(0.5, min(22.0, float(request.get("seconds") or 5.0))), 2),
        }
        url = f"{base}/api/workspaces/{ws_id}/media/sound-effects/preview_cost/"
    elif tool == "transcript":
        dur_s = round(max(1.0, float(request.get("seconds") or 10.0)), 2)
        payload = {"durationS": dur_s}
        if request.get("language"):
            payload["language"] = str(request["language"])
        url = f"{base}/api/workspaces/{ws_id}/media/transcripts/preview_cost/"
    else:
        payload = {
            "model": request["model"],
            "prompt": request.get("prompt", ""),
            "params": dict(request.get("params") or {}),
        }
        if request.get("element_refs"):
            payload["images"] = list(request["element_refs"])
            if "duration" in payload["params"] and "imageRole" not in payload["params"] and "imageRoles" not in payload["params"]:
                payload["params"]["imageRole"] = "reference"
        if request.get("raw"):
            payload["raw"] = True
        url = f"{base}/api/workspaces/{ws_id}/generated_creatives/generate/{route}/preview_cost/"
    try:
        got = network.retry(
            lambda: network.call(
                "POST",
                url,
                headers=headers,
                payload=payload,
                timeout=30,
            )
        )
    except network.HttpError as e:
        if _is_clear_no(e.status, e.body):
            raise Refused(str(e)) from None
        raise

    rate = float(record.get("usd_per_credit", USD_PER_CREDIT))
    raw_credits = _first_present(
        got, "tokenCost", "token_cost", "credits", "estimatedCredits", "estimated_credits", "cost"
    )
    if raw_credits is None:
        raise RuntimeError(f"OpenClips preview_cost response missing credits: {str(got)[:300]}")
    credits = round(float(raw_credits), 4)
    raw_usd = got.get("usd")
    usd = round(float(raw_usd), 4) if raw_usd is not None else round(credits * rate, 4)
    raw_balance = _first_present(
        got, "currentBalance", "current_balance", "balance", "availableCredits", "available_credits",
        "walletBalance", "wallet_balance", "remainingCredits", "remaining_credits",
    )
    balance = round(float(raw_balance), 4) if raw_balance is not None else None
    raw_sufficient = _first_present(
        got, "sufficient", "hasEnoughCredits", "has_enough_credits", "canAfford", "can_afford"
    )
    if raw_sufficient is not None:
        sufficient: bool | None = bool(raw_sufficient)
    elif balance is not None:
        sufficient = balance >= credits
    else:
        sufficient = None
    return {"credits": credits, "usd": usd, "balance": balance, "sufficient": sufficient}


def _idempotency_key(request: dict) -> str:
    canonical = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def _upload_filename(rel_file: str, content_type: str) -> str:
    path = Path(rel_file)
    if content_type == "image/jpeg" and path.suffix.lower() not in (".jpg", ".jpeg"):
        return f"{path.stem}.jpg"
    return path.name


def _build_music_payload(request: dict) -> dict:
    prompt_text = str(request.get("prompt") or "").strip()
    energy = str(request.get("energy") or "").strip().lower()
    if energy in ("low", "medium", "high") and energy not in prompt_text.lower():
        energy_cue = {"low": "subtle restrained dynamics", "medium": "balanced engaging groove", "high": "energetic punchy drive"}[energy]
        prompt_text = f"{prompt_text}, {energy_cue}" if prompt_text else energy_cue
    secs = round(max(10.0, min(300.0, float(request.get("seconds") or 15.0))), 2)
    return {
        "prompt": (prompt_text or "modern editorial instrumental underscore")[:2000],
        "durationS": secs,
        "instrumental": bool(request.get("instrumental", True)),
    }


def _submit_media_tool(tool: str, record: dict, request: dict, folder: Path) -> dict:
    try:
        base, headers = _auth()
        audio_upload: tuple[bytes, str, str] | None = None
        if tool == "transcript":
            audio_ref = request.get("audio")
            if not isinstance(audio_ref, dict) or not audio_ref.get("file"):
                raise Refused("speech transcription requires a resolved workspace audio file")
            src_path = folder / audio_ref["file"]
            raw_bytes = src_path.read_bytes()
            if audio_ref.get("sha256") and hashlib.sha256(raw_bytes).hexdigest() != audio_ref["sha256"]:
                raise ValueError(f"{audio_ref['file']} changed after its estimate was approved")
            ext = src_path.suffix.lower()
            ctype = {
                ".wav": "audio/wav",
                ".mp3": "audio/mpeg",
                ".m4a": "audio/mp4",
                ".ogg": "audio/ogg",
                ".mp4": "video/mp4",
                ".mov": "video/quicktime",
            }.get(ext, "audio/wav")
            audio_upload = (raw_bytes, ctype, src_path.name)
    except Refused:
        raise
    except Exception as e:
        raise Refused(
            f"{type(e).__name__}: {e}" if not isinstance(e, (OSError, RuntimeError, ValueError)) else str(e)
        ) from None

    try:
        ws_id = discover_workspace(headers, base)
    except Refused:
        raise
    except Exception as e:
        raise PreSendError(format_host_error(base, e, stage="workspace discovery")) from None

    submit_headers = {**headers, "Idempotency-Key": _idempotency_key(request)}

    if tool == "voiceover":
        text = str(request.get("text") or "").strip()
        if not text:
            raise Refused("OpenClips voiceover requires non-empty text.")
        try:
            voice_id = _resolve_voice_id(base, headers, request.get("voice_id"), language=request.get("language"))
        except Refused:
            raise
        except Exception as e:
            raise PreSendError(format_host_error(base, e, stage="voice catalog lookup")) from None
        payload: dict = {
            "blocks": [{"id": "b1", "text": text[:5000]}],
            "voiceId": voice_id,
        }
        if request.get("speed") is not None:
            payload["speed"] = round(max(0.7, min(1.2, float(request["speed"]))), 3)
        if request.get("language"):
            payload["language"] = str(request["language"])[:20]
        tone = _delivery_to_tone(request.get("delivery"))
        if tone:
            payload["tone"] = tone
        url = f"{base}/api/workspaces/{ws_id}/media/voiceovers/"
        try:
            got = network.call("POST", url, headers=submit_headers, payload=payload, timeout=180)
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise
        except Exception as e:
            if is_pre_send_network_error(e):
                raise PreSendError(format_host_error(url, e, stage="voiceover submit")) from None
            raise
        vo_id = _first_present(got, "voiceoverId", "voiceover_id", "id") if isinstance(got, dict) else None
        job_ref = (got.get("job") if isinstance(got, dict) else None) or (f"voiceover:{vo_id}" if vo_id is not None else None)
        if not job_ref:
            raise RuntimeError(f"OpenClips voiceover answered with no voiceoverId/job: {str(got)[:300]}")
        credits_val = _first_present(got, "credits", "tokenCost", "token_cost") if isinstance(got, dict) else None
        return {
            "media_tool": "voiceover",
            "workspace_id": ws_id,
            "voiceover_id": str(vo_id) if vo_id is not None else str(job_ref).split(":", 1)[-1],
            "job": str(job_ref),
            **({"submit_credits": float(credits_val)} if isinstance(credits_val, (int, float)) and float(credits_val) > 0 else {}),
            **({"initial": got} if isinstance(got, dict) else {}),
        }

    if tool == "music":
        payload = _build_music_payload(request)
        url = f"{base}/api/workspaces/{ws_id}/media/music/"
        try:
            got = network.call("POST", url, headers=submit_headers, payload=payload, timeout=180)
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise
        except Exception as e:
            if is_pre_send_network_error(e):
                raise PreSendError(format_host_error(url, e, stage="music submit")) from None
            raise
        cid = _extract_creative_id(got)
        job_ref = (got.get("job") if isinstance(got, dict) else None) or (f"creative:{cid}" if cid else None)
        if not cid and not job_ref:
            raise RuntimeError(f"OpenClips music answered with no creativeId/job: {str(got)[:300]}")
        credits_val = _first_present(got, "credits", "tokenCost", "token_cost") if isinstance(got, dict) else None
        return {
            "media_tool": "music",
            "workspace_id": ws_id,
            "creative_id": str(cid) if cid else str(job_ref).split(":", 1)[-1],
            "job": str(job_ref or f"creative:{cid}"),
            **({"submit_credits": float(credits_val)} if isinstance(credits_val, (int, float)) and float(credits_val) > 0 else {}),
            **({"initial": got} if isinstance(got, dict) else {}),
        }

    if tool == "sfx":
        prompt_text = str(request.get("prompt") or "").strip()
        if not prompt_text:
            raise Refused("OpenClips sound-effects requires a non-empty prompt.")
        payload = {
            "prompt": prompt_text[:500],
            "durationS": round(max(0.5, min(22.0, float(request.get("seconds") or 5.0))), 2),
        }
        url = f"{base}/api/workspaces/{ws_id}/media/sound-effects/"
        try:
            got = network.call("POST", url, headers=submit_headers, payload=payload, timeout=180)
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise
        except Exception as e:
            if is_pre_send_network_error(e):
                raise PreSendError(format_host_error(url, e, stage="sound-effects submit")) from None
            raise
        cid = _extract_creative_id(got)
        job_ref = (got.get("job") if isinstance(got, dict) else None) or (f"creative:{cid}" if cid else None)
        if not cid and not job_ref:
            raise RuntimeError(f"OpenClips sound-effects answered with no creativeId/job: {str(got)[:300]}")
        credits_val = _first_present(got, "credits", "tokenCost", "token_cost") if isinstance(got, dict) else None
        return {
            "media_tool": "sfx",
            "workspace_id": ws_id,
            "creative_id": str(cid) if cid else str(job_ref).split(":", 1)[-1],
            "job": str(job_ref or f"creative:{cid}"),
            **({"submit_credits": float(credits_val)} if isinstance(credits_val, (int, float)) and float(credits_val) > 0 else {}),
            **({"initial": got} if isinstance(got, dict) else {}),
        }

    if tool == "transcript":
        assert audio_upload is not None
        try:
            creative_id = _upload_media_creative(base, headers, ws_id, *audio_upload)
        except Refused:
            raise
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise PreSendError(format_host_error(base, e, stage="transcript media upload")) from None
        except Exception as e:
            raise PreSendError(format_host_error(base, e, stage="transcript media upload")) from None
        payload = {"creativeId": creative_id}
        if request.get("language"):
            payload["language"] = str(request["language"])[:20]
        url = f"{base}/api/workspaces/{ws_id}/media/transcripts/"
        try:
            got = network.call("POST", url, headers=submit_headers, payload=payload, timeout=180)
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise
        except Exception as e:
            if is_pre_send_network_error(e):
                raise PreSendError(format_host_error(url, e, stage="transcript submit")) from None
            raise
        job_id = _first_present(got, "jobId", "job_id", "id") if isinstance(got, dict) else None
        if not job_id:
            raise RuntimeError(f"OpenClips transcript answered with no jobId: {str(got)[:300]}")
        return {
            "media_tool": "transcript",
            "workspace_id": ws_id,
            "job_id": str(job_id),
            "job": str((got.get("job") if isinstance(got, dict) else None) or f"transcript:{job_id}"),
            "creative_id": str(creative_id),
            "seconds": float(request.get("seconds") or 60.0),
            **({"language": request["language"]} if request.get("language") else {}),
        }

    raise Refused(f"unsupported OpenClips media_tool: {tool}")


def submit(record: dict, request: dict, folder: Path) -> dict:
    """Upload bound pictures (and optional audio/video for presenter models) and submit once."""
    if (tool := request.get("media_tool") or _media_tool(record)):
        return _submit_media_tool(tool, record, request, folder)
    is_presenter = "presenter" in (record.get("does") or ())
    try:
        route = _proxy_route(record)
        base, headers = _auth()
        prepared_uploads: list[tuple[dict, bytes, str, str]] = []
        for pic, limit in _bound(request):
            blob, content_type, _ = pictures.read(folder, pic, limit)
            prepared_uploads.append((pic, blob, content_type, _upload_filename(pic["file"], content_type)))
        audio_upload: tuple[bytes, str, str] | None = None
        if isinstance(request.get("audio"), dict) and request["audio"].get("file"):
            a_ref = request["audio"]
            a_path = folder / a_ref["file"]
            a_blob = a_path.read_bytes()
            if a_ref.get("sha256") and hashlib.sha256(a_blob).hexdigest() != a_ref["sha256"]:
                raise ValueError(f"{a_ref['file']} changed after its estimate was approved")
            a_ct = "audio/mpeg" if a_path.suffix.lower() == ".mp3" else "audio/wav"
            audio_upload = (a_blob, a_ct, a_path.name)
        video_upload: tuple[bytes, str, str] | None = None
        if isinstance(request.get("video"), dict) and request["video"].get("file"):
            v_ref = request["video"]
            v_path = folder / v_ref["file"]
            v_blob = v_path.read_bytes()
            if v_ref.get("sha256") and hashlib.sha256(v_blob).hexdigest() != v_ref["sha256"]:
                raise ValueError(f"{v_ref['file']} changed after its estimate was approved")
            video_upload = (v_blob, "video/mp4", v_path.name)
    except Refused:
        raise
    except Exception as e:
        raise Refused(
            f"{type(e).__name__}: {e}" if not isinstance(e, (OSError, RuntimeError, ValueError)) else str(e)
        ) from None

    # All workspace discovery & reference uploads happen BEFORE the paid generation POST, so any
    # network/proxy/R2 failure here spent $0 and must fail cleanly rather than turning `uncertain`.
    try:
        ws_id = discover_workspace(headers, base)
    except Refused:
        raise
    except Exception as e:
        raise PreSendError(format_host_error(base, e, stage="workspace discovery")) from None

    uploaded_urls: list[str] = []
    uploaded_roles: list[str] = []
    for pic, blob, content_type, filename in prepared_uploads:
        try:
            url = upload_reference(base, headers, ws_id, blob, content_type, filename)
        except Refused:
            raise
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise PreSendError(format_host_error(base, e, stage=f"reference upload ({filename})")) from None
        except Exception as e:
            raise PreSendError(format_host_error(base, e, stage=f"reference upload ({filename})")) from None
        role = pic.get("role", "reference")
        uploaded_urls.append(url)
        uploaded_roles.append(role)

    audio_url: str | None = None
    if audio_upload is not None:
        try:
            audio_url = upload_reference(base, headers, ws_id, *audio_upload)
        except Refused:
            raise
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise PreSendError(format_host_error(base, e, stage="audio reference upload")) from None
        except Exception as e:
            raise PreSendError(format_host_error(base, e, stage="audio reference upload")) from None
    video_url: str | None = None
    if video_upload is not None:
        try:
            video_url = upload_reference(base, headers, ws_id, *video_upload)
        except Refused:
            raise
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise PreSendError(format_host_error(base, e, stage="video reference upload")) from None
        except Exception as e:
            raise PreSendError(format_host_error(base, e, stage="video reference upload")) from None

    element_refs: list[str] = []
    for ref in request.get("element_refs") or ():
        if not isinstance(ref, str) or not ELEMENT_REF_RE.fullmatch(ref):
            raise Refused(f"invalid element ref in request: {ref!r}")
        element_refs.append(ref)

    all_images = [*element_refs, *uploaded_urls]
    all_roles = [*("reference" for _ in element_refs), *uploaded_roles]

    params = dict(request.get("params") or {})
    is_video = "duration" in params and not is_presenter
    adaptive_ok = record.get("adaptive_first_frame", True)
    if is_video and all_images:
        norm_roles = [r if r in ("first_frame", "last_frame") else "reference" for r in all_roles]
        if norm_roles == ["first_frame"]:
            params["imageRole"] = "first-frame"
            if adaptive_ok:
                params["aspectRatio"] = "adaptive"
        elif norm_roles == ["first_frame", "last_frame"] and record.get("flf_image_role"):
            params["imageRole"] = str(record["flf_image_role"])
            if adaptive_ok:
                params["aspectRatio"] = "adaptive"
        elif all(r == "reference" for r in norm_roles):
            params["imageRole"] = "reference"
        else:
            params["imageRoles"] = ["reference_image" if r == "reference" else r for r in norm_roles]
            if "first_frame" in norm_roles and adaptive_ok:
                params["aspectRatio"] = "adaptive"

    body: dict = {
        "model": request["model"],
        "prompt": request["prompt"],
        "params": params,
    }
    if request.get("raw"):
        body["raw"] = True
    if all_images:
        body["images"] = all_images
    if audio_url:
        body["audioUrls"] = [audio_url]
    if video_url:
        body["videoUrl"] = video_url
    if request.get("attach_to_element"):
        body["attachToElement"] = dict(request["attach_to_element"])

    submit_headers = {**headers, "Idempotency-Key": _idempotency_key(request)}
    submit_url = f"{base}/api/workspaces/{ws_id}/generated_creatives/generate/{route}/"
    try:
        got = network.call(
            "POST",
            submit_url,
            headers=submit_headers,
            payload=body,
            timeout=180,
        )
    except network.HttpError as e:
        if _is_clear_no(e.status, e.body):
            raise Refused(str(e)) from None
        raise
    except Exception as e:
        if is_pre_send_network_error(e):
            raise PreSendError(format_host_error(submit_url, e, stage=f"{route} submit")) from None
        raise

    creative_id = _extract_creative_id(got)
    if not creative_id:
        raise RuntimeError(f"OpenClips API answered with no creative id: {str(got)[:300]}")
    submit_usage = _extract_usage(_unwrap_creative(got)) if isinstance(got, dict) else None
    handle = {"creative_id": str(creative_id), "workspace_id": ws_id}
    if submit_usage and submit_usage.get("credits") is not None and float(submit_usage["credits"]) > 0:
        handle["submit_credits"] = float(submit_usage["credits"])
    return handle


def found(record: dict, request: dict, task: str) -> dict | None:
    """Recover a creative handle from a creative id (optionally `workspace_id:creative_id`).

    Never opens the network: `core/jobs.py:adopts()` probes `found(..., "")` during read-only
    status checks. If no workspace id is configured or cached yet, `collect` discovers it lazily.
    """
    raw = str(task).strip()
    ws_id: str | None = None
    creative_id = raw
    for sep in (":", "/"):
        if sep in raw:
            left, right = raw.split(sep, 1)
            if left.strip() and right.strip():
                ws_id, creative_id = left.strip(), right.strip()
                break
    if not ws_id:
        ws_id = env.get(WORKSPACE_ENV).strip() or None
    if not ws_id:
        key = env.get(KEY_ENV).strip()
        base = env.get(BASE_ENV).strip().rstrip("/")
        if key and base:
            with _CACHE_LOCK:
                ws_id = _WORKSPACE_CACHE.get(_cache_key(base, {"X-Auth-Token": key}))
    handle = {"creative_id": creative_id}
    if ws_id:
        handle["workspace_id"] = ws_id
    return handle


def _download_wav(link: str, dest: Path) -> None:
    """Download an audio URL and ensure the final artifact at `dest` is a 48 kHz mono WAV."""
    tmp = dest.with_suffix(".dl")
    dest.parent.mkdir(parents=True, exist_ok=True)
    network.download(link, tmp, headers={"User-Agent": USER_AGENT})
    try:
        head = tmp.read_bytes()[:12]
        if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
            tmp.replace(dest)
        else:
            audio_adapter.transcode_wav(tmp, dest, channels=1)
    finally:
        tmp.unlink(missing_ok=True)


def _collect_media_tool(tool: str, record: dict, handle: dict, dest: Path) -> dict:
    base, headers = _auth()
    ws_id = handle.get("workspace_id") or discover_workspace(headers, base)
    submit_credits = handle.get("submit_credits")

    if tool == "transcript":
        job_id = handle["job_id"]
        got = network.retry(
            lambda: network.call(
                "GET",
                f"{base}/api/workspaces/{ws_id}/media/transcripts/{job_id}/",
                headers=headers,
                timeout=60,
            )
        )
        raw_status = str(_first_present(got, "status", "state") or "").strip().lower() if isinstance(got, dict) else ""
        if raw_status in RUNNING or raw_status in ("authoring", "scheduled"):
            return {"state": "running", "said": raw_status}
        if raw_status in ENDED:
            reason = _extract_error(got) if isinstance(got, dict) else ""
            return {"state": "failed", "usage": {"credits": 0}, "error": f"transcript {raw_status}: {reason or 'no reason given'}"}
        if raw_status not in DONE:
            return {"state": "unknown", "said": raw_status}
        raw_words = got.get("words") or []
        words = [
            {
                "word": str(w.get("word") or w.get("text") or "").strip(),
                "start": round(float(w["start"]), 3),
                "end": round(float(w["end"]), 3),
            }
            for w in raw_words
            if isinstance(w, dict) and str(w.get("word") or w.get("text") or "").strip()
        ]
        full_text = str(got.get("text") or "").strip() or " ".join(w["word"] for w in words)
        transcript = {
            "text": full_text,
            "words": words,
            "language": got.get("language") or handle.get("language"),
            "pace": _pace_stats(words),
        }
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(transcript, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        dur_s = got.get("durationS") or (words[-1]["end"] if words else None) or handle.get("seconds") or 10.0
        usage = _extract_usage(got)
        if usage is None:
            usage = {"credits": float(max(1, math.ceil(float(dur_s) / 10.0)) * float(record.get("credits_per_10s", 1)))}
        return {"state": "done", "usage": usage}

    if tool == "voiceover":
        initial = handle.get("initial") if isinstance(handle.get("initial"), dict) else {}
        init_status = str(initial.get("status") or "").strip().lower()
        init_blocks = initial.get("blocks") if isinstance(initial.get("blocks"), list) else []
        init_url = next((b.get("audioUrl") for b in init_blocks if isinstance(b, dict) and b.get("audioUrl")), None)
        if init_status in DONE and init_url:
            result = initial
            status = init_status
        else:
            job_ref = handle.get("job") or f"voiceover:{handle['voiceover_id']}"
            got = network.retry(
                lambda: network.call(
                    "GET",
                    f"{base}/api/workspaces/{ws_id}/media/jobs/{job_ref}/",
                    headers=headers,
                    timeout=60,
                )
            )
            status = str(_first_present(got, "status", "state") or "").strip().lower() if isinstance(got, dict) else ""
            result = got.get("result") if isinstance(got, dict) and isinstance(got.get("result"), dict) else (got if isinstance(got, dict) else {})
        if status in RUNNING or status in ("authoring", "scheduled"):
            return {"state": "running", "said": status}
        if status in ENDED:
            reason = _extract_error(result) or (_extract_error(got) if 'got' in locals() and isinstance(got, dict) else "")
            return {"state": "failed", "usage": {"credits": 0}, "error": f"voiceover {status}: {reason or 'no reason given'}"}
        if status not in DONE:
            return {"state": "unknown", "said": status}
        blocks = result.get("blocks") if isinstance(result.get("blocks"), list) else []
        link = next((b.get("audioUrl") or b.get("audio_url") for b in blocks if isinstance(b, dict) and (b.get("audioUrl") or b.get("audio_url"))), None)
        if not link:
            link = _first_present(result, "audioUrl", "audio_url") or _extract_media_url(result, is_video=False)
        if not link:
            return {"state": "failed", "usage": _extract_usage(result) or ({"credits": float(submit_credits)} if submit_credits else None), "error": "voiceover completed and gave no audioUrl"}
        usage = _extract_usage(result) or (_extract_usage(got) if 'got' in locals() and isinstance(got, dict) else None)
        if usage is None and blocks and isinstance(blocks[0], dict):
            usage = _extract_usage(blocks[0])
        if usage is None and submit_credits:
            usage = {"credits": float(submit_credits)}
        try:
            _download_wav(str(link), dest)
        except RuntimeError as e:
            if re.search(r"HTTP (403|404|410)\b", str(e)):
                return {"state": "failed", "usage": usage, "error": f"voiceover media link has ended: {e}"}
            raise
        return {"state": "done", "usage": usage}

    if tool in ("music", "sfx"):
        initial = handle.get("initial") if isinstance(handle.get("initial"), dict) else {}
        init_status = str(initial.get("status") or "").strip().lower()
        init_url = initial.get("audioUrl") or initial.get("audio_url")
        result: dict = initial
        status = init_status
        if not (init_status in DONE and init_url):
            job_ref = handle.get("job") or f"creative:{handle['creative_id']}"
            got = network.retry(
                lambda: network.call(
                    "GET",
                    f"{base}/api/workspaces/{ws_id}/media/jobs/{job_ref}/",
                    headers=headers,
                    timeout=60,
                )
            )
            status = str(_first_present(got, "status", "state") or "").strip().lower() if isinstance(got, dict) else ""
            result = got.get("result") if isinstance(got, dict) and isinstance(got.get("result"), dict) else (got if isinstance(got, dict) else {})
        if status in RUNNING or status in ("authoring", "scheduled"):
            return {"state": "running", "said": status}
        if status in ENDED:
            reason = _extract_error(result)
            return {"state": "failed", "usage": {"credits": 0}, "error": f"{tool} {status}: {reason or 'no reason given'}"}
        if status not in DONE:
            return {"state": "unknown", "said": status}
        link = _first_present(result, "audioUrl", "audio_url", "mediaUrl", "media_url", "url")
        creative_item: dict = {}
        if not link and handle.get("creative_id"):
            fetched = network.retry(
                lambda: network.call(
                    "GET",
                    f"{base}/api/workspaces/{ws_id}/generated_creatives/{handle['creative_id']}/",
                    headers=headers,
                    timeout=60,
                )
            )
            creative_item = _unwrap_creative(fetched)
            link = _first_present(creative_item, "audioUrl", "audio_url", "videoUrl", "video_url", "mediaUrl", "media_url", "url")
        usage = (
            _extract_usage(result)
            or (_extract_usage(got) if 'got' in locals() and isinstance(got, dict) else None)
            or _extract_usage(creative_item)
            or ({"credits": float(submit_credits)} if submit_credits else None)
        )
        if not link:
            return {"state": "failed", "usage": usage, "error": f"{tool} completed and gave no audio url"}
        try:
            if tool == "sfx":
                _download_wav(str(link), dest)
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                network.download(str(link), dest, headers={"User-Agent": USER_AGENT})
        except RuntimeError as e:
            if re.search(r"HTTP (403|404|410)\b", str(e)):
                return {"state": "failed", "usage": usage, "error": f"{tool} media link has ended: {e}"}
            raise
        return {"state": "done", "usage": usage}

    return {"state": "failed", "error": f"unknown OpenClips media_tool: {tool}"}


def collect(record: dict, handle: dict, dest: Path) -> dict:
    """Poll creative status and download the finished media to `dest`. Read-only and retry-safe."""
    if (tool := handle.get("media_tool") or _media_tool(record)):
        return _collect_media_tool(tool, record, handle, dest)
    base, headers = _auth()
    creative_id = handle["creative_id"]
    ws_id = handle.get("workspace_id") or discover_workspace(headers, base)
    got = network.retry(
        lambda: network.call(
            "GET",
            f"{base}/api/workspaces/{ws_id}/generated_creatives/{creative_id}/",
            headers=headers,
            timeout=60,
        )
    )
    item = _unwrap_creative(got)
    raw_status = _first_present(item, "actionStatus", "action_status", "status", "state")
    status = str(raw_status).strip().lower() if raw_status is not None else ""

    if status in RUNNING:
        return {"state": "running", "said": str(raw_status)}
    if status in ENDED:
        usage = _extract_usage(item, allow_zero=True)
        reason = _extract_error(item)
        return {
            "state": "failed",
            "usage": usage if usage is not None else {"credits": 0},
            "error": f"creative {status}: {reason or 'no reason given'}",
        }
    if status not in DONE:
        return {"state": "unknown", "said": str(raw_status)}

    usage = _extract_usage(item, allow_zero=False)
    if usage is None and handle.get("submit_credits") is not None and float(handle["submit_credits"]) > 0:
        usage = {"credits": float(handle["submit_credits"])}

    is_video = (
        "video" in (record.get("does") or ())
        or "presenter" in (record.get("does") or ())
        or bool((record.get("makes") or {}).get("seconds"))
        or (record.get("makes") or {}).get("format") == "mp4"
    )
    link = _extract_media_url(item, is_video=is_video)
    if not link:
        return {
            "state": "failed",
            "usage": usage,
            "error": "creative completed and gave no media url",
        }
    try:
        network.download(link, dest, headers={"User-Agent": USER_AGENT})
    except RuntimeError as e:
        if re.search(r"HTTP (403|404|410)\b", str(e)):
            return {
                "state": "failed",
                "usage": usage,
                "error": f"creative media link has ended: {e}",
            }
        raise
    return {"state": "done", "usage": usage}


def _first_present(mapping: dict, *keys: str):
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _extract_creative_id(got: dict) -> str | None:
    if not isinstance(got, dict):
        return None
    for key in ("creative_id", "creativeId", "id"):
        val = got.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    for nested_key in ("creative", "data"):
        nested = got.get(nested_key)
        if isinstance(nested, dict):
            found_id = _extract_creative_id(nested)
            if found_id:
                return found_id
    return None


def _unwrap_creative(got: dict) -> dict:
    if not isinstance(got, dict):
        return {}
    if any(k in got for k in ("actionStatus", "action_status", "status", "state")):
        return got
    for nested_key in ("creative", "data"):
        nested = got.get(nested_key)
        if isinstance(nested, dict) and any(k in nested for k in ("actionStatus", "action_status", "status", "state")):
            return nested
    return got


def _extract_usage(item: dict, *, allow_zero: bool = False) -> dict | None:
    if not isinstance(item, dict):
        return None
    usage_block = item.get("usage") if isinstance(item.get("usage"), dict) else {}
    is_free_grant = bool(_first_present(item, "isFreeGrant", "is_free_grant", "freeGrant", "free_grant"))
    zero_ok = allow_zero or is_free_grant
    out: dict = {}
    credits = _first_present(
        usage_block, "credits", "creditsUsed", "credits_used", "creditsCharged", "credits_charged",
        "creditCost", "credit_cost", "tokenCost", "token_cost",
        "aiGenerationTokenCost", "ai_generation_token_cost", "cost",
    )
    if credits is None:
        credits = _first_present(
            item, "aiGenerationTokenCost", "ai_generation_token_cost",
            "creditsUsed", "credits_used", "creditsCharged", "credits_charged",
            "creditCost", "credit_cost", "credits", "tokenCost", "token_cost", "cost",
        )
    if credits is not None:
        c_val = float(credits)
        if c_val > 0 or zero_ok:
            out["credits"] = c_val
    tokens = _first_present(usage_block, "tokens", "completion_tokens", "completionTokens")
    if tokens is None:
        tokens = _first_present(item, "completion_tokens", "completionTokens")
    if tokens is not None:
        t_val = int(tokens)
        if t_val > 0 or zero_ok:
            out["tokens"] = t_val
    usd = _first_present(usage_block, "usd")
    if usd is None:
        usd = _first_present(item, "usd")
    if usd is not None:
        u_val = float(usd)
        if u_val > 0 or zero_ok:
            out["usd"] = u_val
    if is_free_grant and out:
        out["free_grant"] = True
    return out or None


def _extract_error(item: dict) -> str:
    err = _first_present(item, "error", "errorMessage", "error_message", "failureReason", "failure_reason", "message")
    if isinstance(err, dict):
        return f"{err.get('code', '')}: {err.get('message', '')}".strip(": ")
    return str(err).strip() if err is not None else ""


def _extract_media_url(item: dict, *, is_video: bool) -> str | None:
    keys = (
        ("videoUrl", "video_url", "mediaUrl", "media_url", "outputUrl", "output_url", "url", "imageUrl", "image_url")
        if is_video
        else ("imageUrl", "image_url", "audioUrl", "audio_url", "mediaUrl", "media_url", "outputUrl", "output_url", "url", "videoUrl", "video_url")
    )
    for key in keys:
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    for nested_key in ("output", "result", "content", "media"):
        nested = item.get(nested_key)
        if isinstance(nested, dict):
            for key in keys:
                val = nested.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return None
