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
import time
import unicodedata
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlencode, urlparse

from adapters import audio as audio_adapter, env, network, personal, pictures
from adapters.providers import PreSendError, PriceChanged, Refused, format_host_error, is_pre_send_network_error, said_no

KEY_ENV = "OPENCLIPS_API_KEY"
BASE_ENV = "OPENCLIPS_API_BASE"
DEFAULT_API_BASE = "https://api.openclips.ai"
WORKSPACE_ENV = "OPENCLIPS_WORKSPACE_ID"
USER_AGENT = "openclips/2.0"
USD_PER_CREDIT = 0.0125   # list price of one OpenClips credit in USD (`docs/models.md`)

SENT = "pictures_sent"    # request-record metadata for picture limits; stripped before HTTP send
EDIT_MODES = ("generate", "extend", "edit")
ENHANCE = "enhance_proxy"   # changes a picture or clip that exists: its body has a source and no prompt (ADR-0017)
PROXY_ROUTES = ("marketplace_proxy", "registry_proxy", ENHANCE)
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
# (`waiting_for_assets`, `queued`, `awaiting_approval`, `pending`, `processing`,
# `processing_unknown`, `success`, `failed` — plus compatibility aliases).
# Anything outside these tables is returned as `unknown` so the gate polls for `STUCK_S` and then
# pauses for a person rather than guessing what was billed.
RUNNING = ("pending", "queued", "processing", "running", "in_progress",
           "waiting_for_assets", "awaiting_approval", "processing_unknown")
DONE = ("success", "completed", "succeeded", "done", "ready")
ENDED = ("failed", "error", "cancelled", "canceled")

# The answers to the one paid request that are a clear no: nothing was started, and nothing is owed.
# An answer is a clear no only when its status is in this table AND its body is a JSON error object
# from the OpenClips API (`{"error": {"code"|"status"|"message": ...}}`, `{"detail": ...}`,
# `{"message": ...}` or `{"code": ...}` — never an HTML proxy/gateway error page).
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
_WORKSPACE_INFO: dict[tuple[str, str], dict] = {}
_VOICE_CACHE: dict[tuple[str, str], list[dict]] = {}
_VOICE_ID_CACHE: dict[tuple[str, str, str, str], dict] = {}

# The one media route that is still its own endpoint. Voice, music and effects are registry
# creatives (`registry_audio` in the model's record); their old `/media/...` routes are gone.
MEDIA_TOOLS = frozenset({"transcript", "review"})
RETIRED_MEDIA_TOOLS = frozenset({"voiceover", "music", "sfx"})
RETIRED_MEDIA_TOOL_FIX = (
    "This request was prepared by an older OpenClips version for the retired `{tool}` audio route. "
    "Nothing was sent and nothing was spent. Run `plan` (`action: check`) again for a fresh Estimate, "
    "then approve that Estimate."
)
VOICEOVER_TONES = frozenset({"premium", "educational", "direct-sell", "soft-sell", "testimonial", "viral", "hype"})
HOSTED_MCP_URL = "https://mcp.openclips.ai"
TOPUP_ONLY_NOTE = (
    "An API key spends top-up credits only. Plan and bonus (free) credits are spent in the app and "
    f"through the hosted OAuth connector at {HOSTED_MCP_URL}, never by an API key."
)
# What a person hears wherever a price of this provider is asked about: which balance pays, and what the dollars are.
HOSTED_SAID = f"Plan credits and the ⚡30 from signup work through the hosted server at {HOSTED_MCP_URL}. "   # not said of a tool that is not there
SPEND_NOTE = (
    f"An API key spends top-up credits only. {HOSTED_SAID}The dollar figure is the price without a plan, at ${USD_PER_CREDIT} a credit."
)
PICK_READS = 8        # how many workspaces with credits are asked at once what a key can spend there
PICK_MOST = 40        # and how many in all, the largest balances first
PICK_S = 8.0          # how long those answers are waited for
PICK_AGAIN_S = 60.0   # how long a pick stands when one of them did not answer
QUOTES_AT_ONCE = 6    # how many live prices of one Estimate are asked for side by side
# Stands for the photos of an avatar whose training is only being priced. The route wants an https address
# there, opens none, and has one price for every training (adz backend-prod-release-250, `avatars/api/avatar.py`).
# It stands for the source of an enhance model with a flat price in the same way (tried on the live route, 2026-12-25).
PHOTO_NOT_SENT = "https://openclips.ai/photo-not-sent-yet"
_MALE_ALIASES = frozenset({"male", "bhs_male", "bhs_narrator", "documentary", "narrator", "conversational", "founder", "creator", "brian"})
_FEMALE_ALIASES = frozenset({"female", "bhs_female", "female_warm", "female_edu", "lily"})


def clear_cache() -> None:
    """Clear the discovered-workspace and voice caches (intended for tests and token rotation)."""
    with _CACHE_LOCK:
        _WORKSPACE_CACHE.clear()
        _WORKSPACE_INFO.clear()
        _VOICE_CACHE.clear()
        _VOICE_ID_CACHE.clear()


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
    for field in ("detail", "error", "message", "code"):   # the live refusals are `{code, message, ...}`
        val = parsed.get(field)
        if isinstance(val, str) and val.strip():
            return True
        if isinstance(val, (list, dict)) and val:
            return True
    return False


def _clean_text(value: object, limit: int = 120) -> str:
    """Text from the service as a status answer shows it: one line, no control characters, capped."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(value if value is not None else ""))
    return " ".join(text.split())[:limit]


def _credits(value: object) -> float | None:
    """A credit count from a JSON value, or None when the service gave no number."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _plain_id(mapping: dict, *keys: str) -> str | None:
    for key in keys:
        val = mapping.get(key)
        if val is not None and not isinstance(val, (dict, list, bool)) and str(val).strip():
            return str(val).strip()
    return None


def _workspace_rows(payload: object) -> list[dict]:
    """Each workspace of an `/api/auth/me/` answer, in the order the service lists them. What a key
    can spend there (`api_spendable`) is None until somebody has read it: this answer leaves it out."""
    workspaces = payload.get("workspaces") if isinstance(payload, dict) else None
    rows: list[dict] = []
    for entry in workspaces if isinstance(workspaces, list) else ():
        if isinstance(entry, dict):
            wid = _plain_id(entry, "id", "workspace_id", "workspaceId")
            if wid:
                rows.append({
                    "id": wid,
                    "name": _clean_text(entry.get("name"), 80),
                    "api_spendable": _credits(entry.get("apiSpendable")),
                    "token_balance": _credits(entry.get("tokenBalance")) or 0.0,
                })
        elif entry is not None and not isinstance(entry, (list, bool)) and str(entry).strip():
            rows.append({"id": str(entry).strip(), "name": "", "api_spendable": None, "token_balance": 0.0})
    return rows


def _pick_workspace(rows: list[dict]) -> tuple[dict | None, str]:
    """The workspace that pays when nobody chose one, and why.

    Money alone decides: the one with the most credits that a key can spend, else the one with the
    largest balance. The service's own order settles a tie, so the same answer always gives the
    same workspace. `hasAccessToken` of the service says that a Meta account is linked, and nothing
    about this key, so it plays no part. `OPENCLIPS_WORKSPACE_ID` overrides all of this.
    """
    if len(rows) <= 1:
        return (rows[0], "only") if rows else (None, "")
    payers = [row for row in rows if (row["api_spendable"] or 0) > 0]
    if payers:
        return max(payers, key=lambda row: row["api_spendable"]), "can_pay" if len(payers) == 1 else "can_pay_most"
    funded = [row for row in rows if row["token_balance"] > 0]
    return (max(funded, key=lambda row: row["token_balance"]), "balance") if funded else (rows[0], "first")


def _read_spendable(rows: list[dict], base: str, headers: dict[str, str], timeout: float) -> bool:
    """Read what a key can spend in each workspace that holds credits (`PICK_READS` side by side,
    free) into `rows`. Whether every one of them answered. Nothing to choose from is not read."""
    todo = sorted((row for row in rows if row["api_spendable"] is None and row["token_balance"] > 0),
                  key=lambda row: -row["token_balance"])
    if len(todo) < 2:
        return True
    asked, until = todo[:PICK_MOST], time.monotonic() + min(timeout, PICK_S)
    left = asked[::-1]

    def ask() -> None:
        while time.monotonic() < until:
            try:
                row = left.pop()
            except IndexError:
                return
            try:
                row["api_spendable"] = get_token_balance(base, headers, row["id"], timeout=_left(until))["api_spendable"]
            except Exception:   # one that cannot be read is never picked for what a key can spend there
                pass

    _in_time(ask, until, min(PICK_READS, len(asked)))
    return len(asked) == len(todo) and all(row["api_spendable"] is not None for row in asked)


def _extract_workspace_id(payload: object) -> str | None:
    """The workspace id of an `/api/auth/me/` answer that lists no workspaces, wherever it names one."""
    if not isinstance(payload, dict):
        return None
    if (rows := _workspace_rows(payload)):
        return _pick_workspace(rows)[0]["id"]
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


def discover_workspace(headers: dict[str, str], base: str, *, timeout: int = 30, attempts: int = 3) -> str:
    """Resolve the active OpenClips workspace id.

    Checks `OPENCLIPS_WORKSPACE_ID` first; otherwise calls `GET {base}/api/auth/me/`, reads what the
    key can spend where several workspaces hold credits, and picks one (`_pick_workspace`), caching
    by `(base, sha256(token))`. A paid job does not ask here: its yes named the workspace (`_payer_id`).
    """
    override = env.get(WORKSPACE_ENV).strip()
    if override:
        return override
    clean_base = base.rstrip("/")
    key = _cache_key(clean_base, headers)
    with _CACHE_LOCK:
        cached = _WORKSPACE_CACHE.get(key)
        info = _WORKSPACE_INFO.get(key) or {}
    if cached and time.monotonic() < info.get("again", math.inf):
        return cached
    try:
        me = network.retry(
            lambda: network.call("GET", f"{clean_base}/api/auth/me/", headers=headers, timeout=timeout),
            attempts=max(1, int(attempts)),
        )
    except network.HttpError as e:
        if _is_clear_no(e.status, e.body):
            raise Refused(str(e)) from None
        raise
    rows = _workspace_rows(me)
    known = _read_spendable(rows, clean_base, headers, timeout)
    picked, why = _pick_workspace(rows)
    ws_id = picked["id"] if picked else _extract_workspace_id(me)
    if not ws_id:
        raise Refused(
            f"OpenClips /api/auth/me/ returned no workspace id; set {WORKSPACE_ENV} explicitly."
        )
    with _CACHE_LOCK:
        _WORKSPACE_CACHE[key] = ws_id
        _WORKSPACE_INFO[key] = {
            "id": ws_id,
            "name": picked["name"] if picked else "",
            **({"api_spendable": picked["api_spendable"]} if picked and picked["api_spendable"] is not None else {}),
            "picked_by": why if picked else "account",
            "others": [{"id": row["id"], "name": row["name"],
                        **({"api_spendable": row["api_spendable"]} if row["api_spendable"] is not None else {})}
                       for row in rows if row["id"] != ws_id][:20],
            # A balance that did not answer may belong to the one that can pay: look again soon.
            **({} if known else {"again": time.monotonic() + PICK_AGAIN_S}),
        }
    return ws_id


def _texts_in(value: object) -> list[str]:
    if isinstance(value, dict | list):
        return [text for one in (value.values() if isinstance(value, dict) else value) for text in _texts_in(one)]
    return [value] if isinstance(value, str) else []


AHEAD = AFTER = timedelta(hours=1)   # how far the clock of this computer may be wrong, either way
LOOK_BACK = 100                 # so many pages are looked through at most, of the creatives of that time


def left_behind(request: dict, sent_at: str, told: dict | None = None, sent: dict | None = None) -> list[str]:
    """The creatives that came out of one request which the service turned away as busy, the newest first. It says that it began
    nothing then (11 of 11 on 25 December 2026), and sending again would be charged a second time if it did all the same.

    What was `sent` tells them apart for certain: each upload has an address of its own, and the library keeps it. A request without
    a file is known by its very words, its model and its settings, such as the voice, all of which the library keeps as they were
    sent (139 of 139 jobs). Only the time around the request is looked through, however many came later. One that failed was paid
    back and does not count. It only reads, and raises when nobody can know."""
    if request.get("media_tool"):   # a transcript or a review leaves nothing in the library
        return []
    base, headers = _auth()
    words, model = str((sent or request).get("prompt") or "").strip(), str((sent or request).get("model") or "")
    marks = [one if isinstance(one, int) else str(one).rstrip("/").rsplit("/", 1)[-1] for one in (sent or {}).get("files") or []]
    if not marks and not words and not model:
        return []
    at = datetime.fromisoformat(sent_at.rstrip("Z")[:19])
    since, until, seen = (at - AHEAD).isoformat(), (at + AFTER).isoformat(), {}

    def page(number: int) -> list[dict]:
        if number not in seen:
            got = network.call("GET", f"{base}/api/workspaces/{_payer_id(told, headers, base)}/generated_creatives/?page={number}", headers=headers, timeout=30)
            if not isinstance(got, dict) or not isinstance(got.get("items"), list):
                raise RuntimeError("the list of creatives could not be read")
            seen[number] = [one for one in got["items"] if isinstance(one, dict)]
            seen["last"] = max(1, int(got.get("pages") or 1))
        return seen[number]

    def made(one: dict) -> str:
        return str(one.get("createdAt") or "")[:19]
    low, high = 1, 1
    if page(1) and made(page(1)[-1]) > until:   # the newest come first, so the page where that time begins is found by halves
        low, high = 1, seen["last"]
        while low < high:
            middle = (low + high) // 2
            low, high = (middle + 1, high) if page(middle) and made(page(middle)[-1]) > until else (low, middle)
        low = max(1, low - 1)   # new ones may have moved the list on meanwhile
    out: list[str] = []
    for number in range(low, low + LOOK_BACK):
        if number > seen["last"]:
            return out
        for one in page(number):
            asked = one.get("requestJson")
            if not since <= made(one) <= until or not isinstance(asked, dict) or str(one.get("actionStatus") or "").lower() in ("failed", "cancelled", "canceled", "error"):
                continue
            if marks:
                held = {text.rstrip("/").rsplit("/", 1)[-1] for text in _texts_in(asked)}
                ours = all(one.get("parentId") == mark if isinstance(mark, int) else mark in held for mark in marks)
            else:
                kept, asks = asked.get("params") or {}, (sent or {}).get("params") or {}
                ours = str(asked.get("prompt") or "").strip() == words and (asked.get("modelId") or (model if words else None)) == model \
                    and all(str(kept[name]) == str(value) for name, value in asks.items() if name in kept)
                if ours and not words:   # what an older version of this command turned away kept no mark. After a day a person decides
                    if datetime.now(timezone.utc).replace(tzinfo=None) - at > timedelta(days=1):
                        continue
                    raise RuntimeError(f"creative {one.get('id')} of the same model stands in the library, and an older version of this command kept no mark by which it could be told apart. "
                                       "Look at it there. If it is not this film, this stops being asked a day after the first try")
            if ours and marks:   # there is only one with these files
                return [str(one.get("id"))]
            if ours and str(one.get("id")) not in out:
                out.append(str(one.get("id")))
        if page(number) and made(page(number)[-1]) < since:
            return out
    raise RuntimeError("too many creatives of that time stand in the library to look through them")


def get_token_balance(base: str, headers: dict[str, str], ws_id: str, *, timeout: int = 15) -> dict:
    """Read a workspace's credit buckets (`GET /api/workspaces/{ws_id}/tokens/balance/`, free).

    `api_spendable` is what a call made with an API key can spend right now: top-up credits only.
    Plan and bonus (free) credits are spent in the app and through the hosted OAuth connector,
    never by an API key. A bucket is None while the service has not split the workspace's credits.
    One read, never tried again here: a caller that needs the figure asks again.
    """
    from urllib.parse import quote

    clean_base = base.rstrip("/")
    try:
        got = network.call(
            "GET",
            f"{clean_base}/api/workspaces/{quote(str(ws_id).strip(), safe='')}/tokens/balance/",
            headers=headers,
            timeout=timeout,
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    if not isinstance(got, dict):
        raise RuntimeError(f"OpenClips token balance answer is not an object: {str(got)[:200]}")
    expires = got.get("expiresAt")
    return {
        "workspace_id": str(got.get("workspaceId") if got.get("workspaceId") is not None else ws_id).strip(),
        "token_balance": _credits(got.get("tokenBalance")),
        "api_spendable": _credits(got.get("apiSpendable")),
        "plan_credits": _credits(got.get("planCredits")),
        "bonus_credits": _credits(got.get("bonusCredits")),
        "topup_credits": _credits(got.get("topupCredits")),
        "expiring_credits": _credits(got.get("expiringCredits")),
        "expires_at": _clean_text(expires, 40) if isinstance(expires, str) and expires.strip() else None,
    }


def _spend_note(ws_id: object, token_balance: float | None, api_spendable: float | None,
                quoted: float | None = None) -> str:
    """What a person must know when a key cannot pay: which credits it spends, and the two ways on."""
    where = f"workspace {ws_id}" if ws_id else "the workspace"
    needs = f" This request needs {quoted:g}." if quoted is not None else ""
    if api_spendable is not None and api_spendable <= 0 and (token_balance or 0) > 0:
        return (f"The balance of {where} is {token_balance:g} credits, but an API key can spend 0 of them.{needs} "
                f"{TOPUP_ONLY_NOTE} Buy a top-up pack for {where}, or connect {HOSTED_MCP_URL} to spend "
                "its plan and bonus credits.")
    if api_spendable is not None:
        return (f"An API key can spend {api_spendable:g} credits in {where}.{needs} {TOPUP_ONLY_NOTE} "
                f"Buy a top-up pack, or connect {HOSTED_MCP_URL}.")
    return f"{TOPUP_ONLY_NOTE} Buy a top-up pack for {where}, or connect {HOSTED_MCP_URL}."


def _body_credits(body: str) -> dict:
    """The credit figures that a refusal's JSON body carries, whatever object holds them."""
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        return {}
    found: dict = {}
    names = {
        "api_spendable": ("apiSpendable", "api_spendable"),
        "token_balance": ("tokenBalance", "token_balance", "balance", "currentBalance", "current_balance"),
        "quoted": ("quoted", "required", "tokenCost", "token_cost"),
    }
    stack = [parsed]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        for field, keys in names.items():
            if field not in found:
                for key in keys:
                    number = _credits(node.get(key))
                    if number is not None:
                        found[field] = number
                        break
        stack.extend(v for v in node.values() if isinstance(v, dict))
    return found


def _refused(exc: network.HttpError, base: str | None = None, headers: dict | None = None,
             ws_id: object = None, told: dict | None = None) -> Refused:
    """A clear no in the service's own words. A 402 also says which credits the key can spend, and so
    does a 403 that waits for a payment (`plan_feature_required`): it names the workspace that was
    asked, because another one of the same key may be the one with the credits. A job runs in a process
    that has looked for no workspace, so what the yes named (`told`) is known better than what it found.

    The figures come from the refusal's body; when it holds none, one free read of the balance
    is tried, and a read that fails changes nothing: the refusal stands as the service gave it.
    """
    locked = exc.status == 403 and "plan_feature_required" in (exc.body or "")
    if exc.status != 402 and not locked:
        return Refused(str(exc))
    seen = _body_credits(exc.body)
    if "api_spendable" not in seen and base and headers and ws_id:
        try:
            live = get_token_balance(base, headers, str(ws_id), timeout=8)
        except Exception:   # the refusal is already certain; the explanation is a best effort
            live = {}
        for field in ("api_spendable", "token_balance"):
            if live.get(field) is not None:
                seen[field] = live[field]
    if locked:
        spendable = seen.get("api_spendable")
        holds = f", where an API key can spend {spendable:g} credits" if spendable is not None else ""
        return Refused(f"{exc} The request went to {_workspace_said(ws_id, base, headers, told)}{holds}.{_others_said(base, headers, told)}")
    note = _spend_note(ws_id, seen.get("token_balance"), seen.get("api_spendable"), seen.get("quoted"))
    return Refused(f"{exc} {note}{_others_said(base, headers, told)}")


def _known_workspace(base: str | None, headers: dict | None) -> dict:
    """What the last look for the workspace found, without asking again."""
    with _CACHE_LOCK:
        return dict(_WORKSPACE_INFO.get(_cache_key(base.rstrip("/"), headers)) or {}) if base and headers else {}


def _named(told: dict | None) -> dict:
    """The workspace that a yes named, with the others that could pay too."""
    return (told or {}).get("workspace") or {}


def _workspace_said(ws_id: object, base: str | None, headers: dict | None, told: dict | None = None) -> str:
    """A workspace as a person reads it: by its name, where it is known, and its number."""
    info = _known_workspace(base, headers)
    rows = [_named(told), info, *info.get("others", ())]
    name = next((row["name"] for row in rows if row.get("id") == str(ws_id) and row.get("name")), "")
    return f'the OpenClips workspace "{name}" ({ws_id})' if name else f"the OpenClips workspace {ws_id}"


def _others_said(base: str | None, headers: dict | None, told: dict | None = None) -> str:
    """The other workspaces of the key, for a refusal that is about money. Empty when there are none."""
    others = _known_workspace(base, headers).get("others") or _named(told).get("or") or []
    if not others:
        return ""
    names = ", ".join(f'"{row["name"]}" ({row["id"]})' if row.get("name") else str(row["id"]) for row in others[:5])
    return f" The key also belongs to {names}. Set {WORKSPACE_ENV} to choose the workspace that is charged."


def payer(until: float, before: str | None = None) -> dict | None:
    """The workspace that pays for what the key asks for: its `id`, its `name` where it is known, in `or`
    the others that can pay too, when nobody chose one, and `unsure` when a balance did not answer, so
    that there may be more of them. The `id` is empty when none could be found in time. None without a
    key. It never raises, and it asks nothing that is known already.

    `before` is the workspace that the last answer about the same work named. It stays while it can
    still pay, or while nobody can say: a yes would otherwise miss each time that two balances pass
    each other, or that one of them answers and then does not."""
    if not env.get(KEY_ENV).strip():
        return None
    if (chosen := env.get(WORKSPACE_ENV).strip()):
        return {"id": chosen}
    got: dict = {}

    def look() -> None:
        try:
            base, headers = _auth()
            ws_id = discover_workspace(headers, base, timeout=_left(until), attempts=1)
        except Exception:   # the question then says that nobody could be found, and nothing is paid on it
            return
        info = _known_workspace(base, headers)
        rows = [{"id": ws_id, "name": info.get("name") or "", "api_spendable": info.get("api_spendable")}, *info.get("others", ())]
        kept = next((row for row in rows if row["id"] == before and (row.get("api_spendable") is None or row["api_spendable"] > 0)), None)
        mine = kept or rows[0]
        others = [{"id": row["id"], "name": row["name"]} for row in rows if row is not mine and (row.get("api_spendable") or 0) > 0]
        got.update({"id": mine["id"], **({"name": mine["name"]} if mine["name"] else {}), **({"or": others} if others else {}),
                    **({"unsure": True} if "again" in info else {})})

    base = (env.get(BASE_ENV) or DEFAULT_API_BASE).strip().rstrip("/")
    with _CACHE_LOCK:
        cached = bool(_WORKSPACE_CACHE.get(_cache_key(base, {"X-Auth-Token": env.get(KEY_ENV).strip()})))
    if cached:
        look()
    else:
        _in_time(look, until)
    return dict(got) or {"id": ""}


def payer_said(workspace: dict) -> str:
    """The workspace that pays, as a sentence for the question before money, and how to choose another."""
    if not workspace.get("id"):
        return "The OpenClips workspace that would pay could not be found, so nothing can be paid yet: read the price again."
    name = f'"{workspace["name"]}" ({workspace["id"]})' if workspace.get("name") else str(workspace["id"])
    said = f"It is paid from the OpenClips workspace {name}."
    if workspace.get("or"):
        others = ", ".join(f'"{row["name"]}" ({row["id"]})' if row.get("name") else str(row["id"]) for row in workspace["or"][:5])
        said += (f" The same key can also pay from {others}: to use another one, set {WORKSPACE_ENV} to its number and read "
                 "the price again.")
    elif workspace.get("unsure"):
        said += " Not every workspace of the key answered, so another one may be able to pay too."
    return said


def _payer_id(told: dict | None, headers: dict[str, str], base: str) -> str:
    """The workspace of a paid job: the one that its yes named. A job runs in a process of its own,
    where a setting can be missing or the credits can have moved since, so it never picks again."""
    if "workspace" not in (told or {}):   # a job that an older version stored: its yes named none
        return discover_workspace(headers, base)
    named = str(_named(told).get("id") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", named):
        raise Refused(f"The approved Estimate names no valid workspace ({named[:40]!r}), so nothing was sent and nothing was "
                      "spent. Read the price again.")
    return named


def wallet_status(*, timeout: int = 8) -> dict:
    """Which workspace the configured key is used with and what it can spend there. Never raises.

    Two free reads (`/api/auth/me/` unless the workspace is set or cached, then the balance), each
    tried once with a short wait, for a status answer that a person reads before any paid call.
    `checked` is False with `why` and `fix` when the key is missing or rejected, or nothing answered.
    """
    pinned = bool(env.get(WORKSPACE_ENV).strip())
    pin_fix = f"Set {WORKSPACE_ENV} to choose the workspace that is charged."
    try:
        base, headers = _auth()
    except Refused as no:
        return {"checked": False, "why": str(no), "fix": f"Add {KEY_ENV} to use paid generation. Local planning and rendering need no key."}
    try:
        ws_id = discover_workspace(headers, base, timeout=timeout, attempts=1)
    except Refused as no:
        return {"checked": False, "why": _clean_text(no, 300),
                "fix": f"Check that {KEY_ENV} is current and has API access to a workspace. {pin_fix}"}
    except Exception as exc:
        return {"checked": False, "why": _clean_text(f"{type(exc).__name__}: {exc}", 300),
                "fix": "The service did not answer. Paid calls still return a free Estimate before anything is spent."}
    with _CACHE_LOCK:
        info = dict(_WORKSPACE_INFO.get(_cache_key(base, headers)) or {})
    out: dict = {
        "checked": False,
        "workspace_id": ws_id,
        "workspace_pinned": pinned,
        "picked_by": "env" if pinned else info.get("picked_by") or "account",
        **({"workspace_name": info["name"]} if info.get("name") and not pinned else {}),
        **({"other_workspaces": info["others"]} if info.get("others") and not pinned else {}),
    }
    try:
        balance = get_token_balance(base, headers, ws_id, timeout=timeout)
    except Refused as no:
        return {**out, "why": _clean_text(no, 300),
                "fix": f"Check that {KEY_ENV} may read workspace {ws_id}. {pin_fix}"}
    except Exception as exc:
        return {**out, "why": _clean_text(f"{type(exc).__name__}: {exc}", 300),
                "fix": "The balance could not be read now. Paid calls still return a free Estimate before anything is spent."}
    spendable, total = balance["api_spendable"], balance["token_balance"]
    out.update({k: v for k, v in balance.items() if k != "workspace_id"})
    out["checked"] = True
    out["key_can_pay"] = bool(spendable and spendable > 0)
    out["usd_per_credit"] = USD_PER_CREDIT
    out["note"] = f"{TOPUP_ONLY_NOTE} Dollars are counted at ${USD_PER_CREDIT} a credit, the price without a plan."
    if not out["key_can_pay"]:
        out["fix"] = _spend_note(ws_id, total, spendable if spendable is not None else 0.0)
    if out.get("other_workspaces"):
        out["workspace_fix"] = pin_fix
    return out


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
        raise RuntimeError(f"presigned upload response missing uploadUrl/publicUrl: it holds {', '.join(sorted(got)) or 'nothing'}")
    status, _, body = network.request(
        "PUT",
        upload_url,
        headers={"Content-Type": content_type},
        data=data,
        timeout=180,
    )
    if not 200 <= status < 300:
        raise network.HttpError(status, upload_url.split("?")[0], body.decode(errors="replace"))   # what follows is a signature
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
    timeout: int = 30,
    attempts: int = 3,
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
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=timeout), attempts=max(1, attempts))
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
    timeout: int = 30,
    attempts: int = 3,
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
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=timeout), attempts=max(1, attempts))
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise
    return got if isinstance(got, dict) else {"items": list(got) if isinstance(got, list) else [], "total": 0, "pages": 0}


def get_avatar(base: str, headers: dict[str, str], ws_id: str, avatar_id: int | str, *,
               timeout: int = 30, attempts: int = 3) -> dict:
    """Fetch one Avatar (`GET /api/workspaces/{ws_id}/avatars/{id}/`) including `seedanceAssetUri`."""
    aid = _valid_positive_id(avatar_id, "avatar_id")
    clean_base = base.rstrip("/")
    try:
        got = network.retry(
            lambda: network.call(
                "GET",
                f"{clean_base}/api/workspaces/{ws_id}/avatars/{aid}/",
                headers=headers,
                timeout=timeout,
            ),
            attempts=max(1, attempts),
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
    timeout: float = 30,
    attempts: int = 3,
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
                timeout=timeout,
            ),
            attempts=attempts,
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
    timeout: int = 30,
    attempts: int = 3,
) -> dict:
    """List workspace Environments (`GET /api/workspaces/{ws_id}/environments/`)."""
    clean_base = base.rstrip("/")
    url = f"{clean_base}/api/workspaces/{ws_id}/environments/?page={max(1, int(page))}&size={max(1, min(100, int(size)))}"
    try:
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=timeout), attempts=max(1, attempts))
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
    search: str | None = None,
    page: int = 1,
    size: int = 20,
    timeout: int = 30,
    attempts: int = 3,
) -> dict:
    """List workspace Products (`GET /api/workspaces/{ws_id}/products/`)."""
    from urllib.parse import quote

    clean_base = base.rstrip("/")
    url = f"{clean_base}/api/workspaces/{ws_id}/products/?page={max(1, int(page))}&size={max(1, min(100, int(size)))}"
    if search and search.strip():
        url += f"&search={quote(search.strip())}"
    try:
        got = network.retry(lambda: network.call("GET", url, headers=headers, timeout=timeout), attempts=attempts)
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


def _enhance_request(record: dict, job: dict) -> dict:
    """The request of a model that changes one file, a picture or a clip. `mode` is one of the record's own names for the
    model's settings, and `target` the new size. `measured` is what the price is worked out from while the file is still
    here. A later take of the same request carries its number: it stays out of the body and makes another idempotency key,
    so the service cannot answer it with the take that failed."""
    mode = (record.get("modes") or {}).get(job.get("mode") or "", {})
    params, target = {**(record.get("params") or {}), **mode, **(job.get("params") or {})}, job.get("target")
    if target and record.get("target_as") == "pixels":
        params |= {"outputWidth": target["width"], "outputHeight": target["height"]}
    elif target and record.get("target_as") == "resolution":
        params["resolution"] = target["size"]
    clip = job.get("video")
    return _sized(record, {
        "model": _model_id(record),
        "params": params,
        "images": [{"file": p["file"], "sha256": p["sha256"], "role": "source"} for p in job.get("pictures") or ()],
        **({"video": {"file": clip["file"], "sha256": clip["sha256"]}} if clip else {}),
        **({"measured": job["measured"]} if job.get("measured") else {}),
    })


def _edit_request(record: dict, job: dict) -> dict:
    """The request of a model that changes a clip by words (`edits_clip`). It has no length of its own: the service bills
    the whole seconds of the clip twice, as source and as result, so `measured` prices it while the clip is still here.
    `people` says whether someone in it becomes another person, and `rights_said` holds the person's words about that:
    both stay with the job and are never sent."""
    seconds, asked = math.ceil(round(job["measured"]["seconds"], 3)), str(job["quality"]).lower()
    return {
        "model": _model_id(record),
        "prompt": job["prompt"],
        "params": {**(record.get("params") or {}), "resolution": next(size for size in record["makes"]["resolutions"] if size.lower() == asked)},
        "images": [],
        "video": {"file": job["video"]["file"], "sha256": job["video"]["sha256"]},
        "billable_seconds": min(seconds, record["bills_at_most_seconds"]),
        "reference_video_seconds": seconds,
        **{name: job[name] for name in ("people", "rights_said") if job.get(name)},
    }


def _extend_request(record: dict, job: dict) -> dict:
    """The request of a model that makes the seconds after a clip (`extends_clip`). It gives back the new part alone. The
    service bills the new seconds and those of the clip that it gets, which count for at least a set share of the new ones."""
    asked = str(job["quality"]).lower()
    return {
        "model": _model_id(record),
        "prompt": job["prompt"],
        "params": {**(record.get("params") or {}), "duration": int(job["adds_seconds"]), "generateAudio": bool(job["sound"]),
                   "resolution": next(size for size in record["makes"]["resolutions"] if size.lower() == asked)},
        "images": [],
        "video": {"file": job["video"]["file"], "sha256": job["video"]["sha256"]},
        "reference_video_seconds": math.ceil(round(job["measured"]["seconds"], 3)),
    }


def script_seconds(pace: dict, script: str) -> int:
    """How many seconds the service counts for a script, by the pace in the model's record: the words, where each digit is
    one and "kora-linen" are two, or the letters, whichever takes longer, and the signs of a script without spaces. It bills
    these seconds."""
    signs = [c for c in script if "\u3040" <= c <= "\u30ff" or "\u4e00" <= c <= "\u9fff" or "\uac00" <= c <= "\ud7af"]
    letters = sum(c.isalnum() for c in script) - len(signs)
    words, inside = 0, False
    for c in script:
        letter = c.isalpha() or inside and (c in "'’" or unicodedata.category(c)[0] == "M")
        words += c.isdigit() or letter and not inside
        inside = letter
    return max(1, math.ceil(round(max(words / pace["words"], letters / pace["letters"], len(signs) / pace["signs"]), 6)))


def _talk_request(record: dict, job: dict) -> dict:
    """The request of a model that makes the person in a photo speak (`talks`): the script word for word as its prompt, or a
    finished recording in its place, which is billed by its own length. The voice belongs to a script alone."""
    recording = job.get("audio")
    spoken = recording or "voice" not in job   # a voice that is still being made has its length, and no file yet
    return _sized(record, {
        "model": _model_id(record),
        "prompt": "" if spoken else job["prompt"],
        "params": {**(record.get("params") or {}), "resolution": job["resolution"], **({"videoPrompt": job["direction"]} if job.get("direction") else {}),
                   **({} if spoken else {"voice": job["voice"], "voiceLanguage": job["voice_language"], "voicePrompt": job["delivery"]})},
        "images": [{"file": p["file"], "sha256": p["sha256"], "role": "reference"} for p in job["pictures"]],
        **({"audio": {"file": recording["file"], "sha256": recording["sha256"]}} if recording else {}),
        **({"billable_seconds": math.ceil(job["seconds"])} if spoken else {}),
    })


def _enhance_body(request: dict, source: str | int) -> dict:
    """`source` is the address of an uploaded picture, or the number of a file in the library."""
    return {"model": request["model"], "parentId" if isinstance(source, int) else "imageUrl": source,
            **({"params": request["params"]} if request.get("params") else {})}


def _enhance_credits(record: dict, request: dict) -> int:
    """What an enhance request costs by the record's own rates, from the new size or the length of the clip."""
    price, params, seen = record["enhance_price"], request.get("params") or {}, request.get("measured") or {}
    if price["per"] == "megapixels":
        steps = math.ceil(params["outputWidth"] * params["outputHeight"] / 1_000_000 / price["step"])
        return math.ceil(round(max(1, steps) * price["credits"], 6))
    pixels, sizes = seen["width"] * seen["height"], list(price["credits"])
    billed = next(size for size in sizes[sizes.index(params["resolution"]):] if pixels <= price["fits"][size])
    twice = 2 if seen["fps"] > price["double_above_fps"] else 1
    return math.ceil(round(price["credits"][billed] * twice * math.ceil(round(seen["frames"] / seen["fps"], 3)), 6))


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


def _check_frame(record: dict, image: dict, sent: dict) -> None:
    """Validate the transmitted image after any resize, including a picked frame from another job."""
    role = image.get("role")
    if role not in ("first_frame", "last_frame"):
        return
    rules = (record.get("takes") or {}).get(role) or {}
    if not rules.get("min_side"):
        return
    size = sent.get("px")
    if not size or min(size) < rules["min_side"]:
        raise ValueError(f"{image['file']} needs at least {rules['min_side']} px on both sides.")
    if not rules.get("min_aspect", 0) <= size[0] / size[1] <= rules.get("max_aspect", math.inf):
        raise ValueError(f"{image['file']} has an unsupported aspect ratio for {role}.")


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
    """Fetch and cache the global OpenClips voice catalog (`GET /api/voices/`)."""
    clean_base = base.rstrip("/")
    key = _cache_key(clean_base, headers)
    with _CACHE_LOCK:
        cached = _VOICE_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        got = network.retry(
            lambda: network.call("GET", f"{clean_base}/api/voices/?size=500", headers=headers, timeout=30)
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


RECORDING_ONLY = "clone_"   # begins the outside id of a voice that is only its recording: a clip can speak in it, and no voice model reads with it


def own_voices(*, search: str = "", timeout: int = 15) -> tuple[str, list[dict]]:
    """The cloned voices of the workspace that pays, with its id: each with its `id`, the id at its maker and its name. A free read."""
    base, headers = _auth()
    ws_id = discover_workspace(headers, base, timeout=timeout, attempts=1)
    asked = urlencode({"is_stock": "false", "category": "cloned", "size": 500, **({"search": search} if search else {})})
    try:
        got = network.call("GET", f"{base.rstrip('/')}/api/workspaces/{ws_id}/voices/?{asked}", headers=headers, timeout=timeout)
    except network.HttpError as exc:
        raise Refused(f"the service answered {exc.status} when it was asked for the workspace's voices") from None
    rows = got.get("items") if isinstance(got, dict) else got
    return str(ws_id), [{"id": str(row["id"]), "external_id": str(row.get("externalId") or ""), "name": str(row.get("name") or "")}
                        for row in rows or () if isinstance(row, dict) and row.get("id") is not None
                        and str(row.get("category") or "cloned").strip().lower() == "cloned" and row.get("isStock") is not True]


def _why_no_clone(exc: network.HttpError) -> str:
    """Why the service made no voice, in plain words, with its own reason where it gives one."""
    try:
        body = json.loads(exc.body)
    except (ValueError, TypeError):
        body = {}
    body = body if isinstance(body, dict) else {}
    own = body.get("message") or body.get("detail")
    own = f" It said: {_clean_text(own, 240)}" if isinstance(own, str) and own.strip() else ""
    code = str(body.get("code") or "")
    if exc.status in (401, 403):
        return f"This key may not make a voice in this workspace.{own}"
    if exc.status == 409 or code == "price_changed":
        asks = body.get("credits")
        return f"The service does not make a voice for free any more{f' and asks {asks} credits' if isinstance(asks, (int, float)) else ''}. Nothing was made and nothing was spent."
    if exc.status == 402 or code == "USER_TOKEN_LIMIT_EXCEEDED":
        return f"The service asks for credits that this workspace cannot spend.{own}"
    if exc.status in (404, 405, 501, 503):
        return f"The service cannot make a voice right now.{own}"
    return f"The service did not take the recording.{own}"


def clone_voice(path: Path, *, sha256: str, name: str, language: str | None = None, description: str | None = None) -> dict:
    """Have the service make a voice of a recording, for a person who has said that they may use it. It is asked for at no
    price (`expectedCredits: 0`), so a service that wants money for it does nothing. A voice that is there under this name
    already is taken as it is: a call whose answer was lost is sent again, and no second voice is made."""
    recording = path.read_bytes()
    if hashlib.sha256(recording).hexdigest() != sha256:
        raise Refused("the recording changed after it was shown")
    ws_id, there = own_voices(search=name)
    if (same := next((one for one in there if one["name"] == name and not one["external_id"].startswith(RECORDING_ONLY)), None)):
        return {"voice_id": same["id"], "workspace": ws_id, "made": False}
    base, headers = _auth()
    try:
        creative = _upload_media_creative(base, headers, ws_id, recording, "audio/wav", personal.plain_name(".wav", sound=True),
                                          says={"headline": name[:255], "contentHash": sha256})
    except network.HttpError as exc:
        raise Refused(f"The recording could not be sent: the service answered {exc.status}. No voice was made.") from None
    except Refused:
        raise
    except Exception as exc:   # the address of an upload is a signed one, so its error is not repeated
        raise Refused(f"The recording could not be sent ({type(exc).__name__}). No voice was made.") from None
    try:
        made = network.call("POST", f"{base.rstrip('/')}/api/workspaces/{ws_id}/media/voices/clone/", headers=headers, timeout=180, payload={
            "name": name[:255], "creativeId": creative, "rightsAttested": True, "expectedCredits": 0,
            **({"language": language[:20]} if language else {}), **({"description": description[:500]} if description else {})})
    except network.HttpError as exc:
        if exc.status < 500 or exc.status in (501, 503):
            raise Refused(_why_no_clone(exc)) from None
        raise
    if not isinstance(made, dict) or made.get("id") is None:
        raise RuntimeError(f"the service answered without the id of the voice: {str(made)[:200]}")
    return {"voice_id": _valid_positive_id(made["id"], "voice id"), "workspace": ws_id, "made": True}


def resolve_voice(base: str, headers: dict[str, str], ws_id: str, voice_id: int | str) -> dict:
    """The voice model's own id for an OpenClips voice id (`"288"`), with whether it is a clone.

    A plan, an Account and a Library element store a voice by its OpenClips id; the voice model
    takes the id of the voice at its maker (`externalId`). The workspace's own route is read first
    (`GET /api/workspaces/{ws}/voices/{id}/`: a catalogue voice or one of the workspace's clones),
    then the global catalogue (`GET /api/voices/`). A voice that neither knows is a clear no:
    another voice is never used in its place.
    """
    vid = _valid_positive_id(voice_id, "voice_id")
    clean_base = base.rstrip("/")
    key = (*_cache_key(clean_base, headers), str(ws_id), vid)
    with _CACHE_LOCK:
        cached = _VOICE_ID_CACHE.get(key)
    if cached:
        return cached
    found: dict | None = None
    try:
        got = network.retry(
            lambda: network.call("GET", f"{clean_base}/api/workspaces/{ws_id}/voices/{vid}/", headers=headers, timeout=30)
        )
        if isinstance(got, dict) and str(got.get("externalId") or "").strip():
            found = got
    except network.HttpError as exc:
        if exc.status != 404:
            if _is_clear_no(exc.status, exc.body):
                raise Refused(str(exc)) from None
            raise
    if found is None:
        found = next((v for v in list_voices(clean_base, headers)
                      if str(v.get("id")) == vid and str(v.get("externalId") or "").strip()), None)
    if found is None:
        raise Refused(
            f"OpenClips voice id {vid} is not a voice that workspace {ws_id} can use. Nothing was sent. "
            "Use a preset voice name, a voice id of this workspace, or the voice's own ElevenLabs id."
        )
    if str(found["externalId"]).strip().startswith(RECORDING_ONLY):
        raise Refused(
            f"OpenClips voice id {vid} is only a recording, so no voice model reads with it. Nothing was sent. Keep the recording for a Cast "
            "member and let the service make a voice of it: `cast` (`action: keep`, `payload: {voice: {clone: true}}`)."
        )
    voice = {
        "id": vid,
        "external_id": str(found["externalId"]).strip(),
        "name": _clean_text(found.get("name"), 80),
        "cloned": str(found.get("category") or "").strip().lower() == "cloned",
    }
    with _CACHE_LOCK:
        _VOICE_ID_CACHE[key] = voice
    return voice


# How a plan's free words about delivery (`delivery: "enthusiastic"`) map onto the voice model's
# tones. The first row with a word that the delivery holds wins; no match keeps the record's tone.
_TONE_WORDS = (
    ("hype", ("hype", "energetic", "energy", "excited", "exciting", "enthusias", "upbeat", "fast", "lively", "dynamic")),
    ("viral", ("viral", "punchy", "bold", "snappy", "hook")),
    ("educational", ("educational", "explainer", "explain", "documentary", "authoritative", "measured",
                     "informative", "teach", "tutorial", "clear", "neutral")),
    ("direct-sell", ("direct", "sales", "selling", "urgent", "persuasive", "confident", "assertive")),
    ("soft-sell", ("soft", "warm", "gentle", "intimate", "tender", "reassuring", "friendly")),
    ("testimonial", ("testimonial", "conversational", "casual", "ugc", "natural", "relaxed", "honest", "everyday")),
    ("premium", ("premium", "luxury", "luxurious", "cinematic", "calm", "poetic", "solemn", "elegant",
                 "sophisticated", "serious", "slow")),
)


def _delivery_to_tone(delivery: str | None) -> str | None:
    """The voice model's tone for a delivery note in free words, or None when no word of it says one."""
    raw = str(delivery or "").strip().lower()
    if not raw:
        return None
    if raw in VOICEOVER_TONES:
        return raw
    for tone, words in _TONE_WORDS:
        if any(word in raw for word in words):
            return tone
    return None


def _upload_media_creative(
    base: str,
    headers: dict[str, str],
    ws_id: str,
    data: bytes,
    content_type: str,
    filename: str,
    *,
    says: dict | None = None,
    timeout: int = 180,
) -> int:
    """Presign, PUT, and register a local audio/video file as a workspace creative: for its transcript,
    or because it is a finished film. `says` is what the Library shows of it."""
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
        raise RuntimeError(f"presigned upload response missing uploadUrl/assetKey: it holds {', '.join(sorted(got)) or 'nothing'}")
    status, _, body = network.request(
        "PUT",
        upload_url,
        headers={"Content-Type": content_type},
        data=data,
        timeout=timeout,
    )
    if not 200 <= status < 300:
        raise network.HttpError(status, upload_url.split("?")[0], body.decode(errors="replace"))   # what follows is a signature
    key_field = "videoKey" if content_type.startswith("video/") else "audioKey"
    created = network.call(
        "POST",
        f"{clean_base}/api/workspaces/{ws_id}/generated_creatives/",
        headers=headers,
        payload={key_field: str(asset_key), **(says or {})},
        timeout=60,
    )
    cid = _extract_creative_id(created)
    if not cid:
        raise RuntimeError(f"OpenClips media creative registration returned no id: {str(created)[:300]}")
    return int(_valid_positive_id(cid, "creative_id"))


MOST_FILM_BYTES = 500_000_000   # a longer film is not read into memory and sent


def save_film(path: Path, *, sha256: str, title: str, description: str, workspace_id: str | None = None) -> dict:
    """Save a finished film to the Library of a workspace: free, and the same bytes are never there twice
    (`contentHash`). Which creative it is now, and in which workspace."""
    size = path.stat().st_size
    if size > MOST_FILM_BYTES:
        raise Refused(f"The film has {size / 1_000_000:.0f} MB, and at most {MOST_FILM_BYTES / 1_000_000:.0f} MB are sent.")
    film = path.read_bytes()   # read once: another build can take the file's name while this one is on its way
    if hashlib.sha256(film).hexdigest() != sha256:
        raise Refused("another build replaced it before it was sent")
    base, headers = _auth()
    ws_id = _payer_id({"workspace": {"id": workspace_id}}, headers, base) if workspace_id else discover_workspace(headers, base)
    try:
        creative = _upload_media_creative(base, headers, ws_id, film, "video/mp4", path.name, timeout=900,
                                          says={"headline": title[:255], "description": description, "contentHash": sha256})
    # The address of an upload is a signed one: it opens the file to whoever holds it, and a failure can repeat it.
    except network.HttpError as exc:
        raise Refused(f"the service answered {exc.status} to the upload") from None
    except Refused:
        raise
    except Exception as exc:
        raise Refused(f"the upload did not get through ({type(exc).__name__})") from None
    return {"creative_id": str(creative), "workspace": ws_id}


def _retired(tool: object) -> str | None:
    """The retired audio route that a record or a stored request names, if it names one."""
    name = str(tool or "").strip().lower()
    return name if name in RETIRED_MEDIA_TOOLS else None


def _prepare_media_tool(tool: str, record: dict, job: dict) -> dict:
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
    if tool == "review":   # a model looks at stills of a finished film and reads the words of its voice
        video, words = job.get("video"), job.get("words")
        return {"media_tool": "review", "model": _model_id(record), "video": {key: video[key] for key in ("file", "sha256")},
                "stills": int(job.get("stills") or 8), **({"moments": list(job["moments"])} if job.get("moments") else {}), **({"words": {key: words[key] for key in ("file", "sha256")}} if isinstance(words, dict) else {}),
                **{name: str(job[name]) for name in ("size", "language") if job.get(name)}}
    raise ValueError(f"unsupported OpenClips media_tool: {tool}")


_LANGUAGE_SPLIT_RE = re.compile(r"[-_]")
_UNKNOWN_PARAMS_RE = re.compile(r"Unrecognized key\(s\) in object: (.+)$")
_MUSIC_ENERGY_CUES = {
    "low": "subtle restrained dynamics",
    "medium": "balanced engaging groove",
    "high": "energetic punchy drive",
}


def _voice_language(record: dict, raw: object) -> str | None:
    """A plan's language as the voice model's own list spells it, or None to leave it out.

    The record maps codes that the model does not list onto the one it reads them in
    (`language_aliases`: Montenegrin and the shared Bosnian/Croatian/Serbian code read as Serbian).
    A code outside the model's list is never sent: the service refuses the whole request for it,
    while the model's default reads each part of the script in the language it is written in.
    """
    code = str(raw or "").strip().lower()
    if not code:
        return None
    aliases = {str(k).lower(): str(v).lower() for k, v in (record.get("language_aliases") or {}).items()}
    known = {str(c).lower() for c in record.get("languages") or ()}
    base = _LANGUAGE_SPLIT_RE.split(code)[0]
    for candidate in (aliases.get(code), aliases.get(base), code if code in known else None, base):
        if candidate and (not known or candidate in known):
            return candidate
    return None


def _audio_seconds(record: dict, seconds: object, low: int, high: int) -> int:
    """A whole number of seconds inside the span that the model makes (its record, else the given span)."""
    makes = record.get("makes") or {}
    lo = int(math.ceil(float(makes.get("min_seconds", low))))
    hi = int(math.floor(float(makes.get("max_seconds", high))))
    try:
        asked = math.ceil(float(seconds))
    except (TypeError, ValueError):
        asked = lo
    return max(lo, min(hi, asked))


def _music_prompt(record: dict, job: dict, prompt: str) -> str:
    """The music direction with the plan's `energy` and `sections` said in words: the model has no field for them."""
    text = prompt.strip()
    limit = record.get("prompt_max_chars")
    hints: list[str] = []
    energy = str(job.get("energy") or "").strip().lower()
    if energy in _MUSIC_ENERGY_CUES and energy not in text.lower():
        hints.append(_MUSIC_ENERGY_CUES[energy])
    parts = []
    for section in job.get("sections") or ():
        if isinstance(section, dict) and str(section.get("part") or "").strip():
            try:
                secs = float(section.get("seconds"))
            except (TypeError, ValueError):
                continue
            parts.append(f"{_clean_text(section['part'], 60)} {secs:g} s")
    if parts:
        hints.append("Structure in order: " + ", ".join(parts))
    for hint in hints:   # a hint that would pass the model's prompt limit is left out, never the direction
        joined = f"{text.rstrip('. ')}. {hint}." if text else f"{hint}."
        if not limit or len(joined) <= int(limit):
            text = joined
    return text


def _registry_audio_request(record: dict, job: dict) -> dict:
    """Build audio jobs for the same creative API used by video and image models.

    Nothing here opens the network, so an Estimate stays offline: a voice that the plan names by
    its OpenClips id is kept as `voice_ref` and looked up when the request is priced live or sent.
    """
    kind = record["registry_audio"]
    params = dict(record.get("params") or {})
    prompt = str(job.get("prompt") or job.get("text") or "")
    req: dict = {"model": _model_id(record), "prompt": prompt, "params": params, "images": []}
    if job.get("described"):   # the voice is in the words, and this model knows no field for a voice, a language or a tone
        if job.get("speed") and float(job["speed"]) != 1.0:
            req["local_speed"] = float(job["speed"])
        return req
    if kind == "voice":
        raw = str(job.get("voice_id") or "").strip()
        names = {str(name).lower(): str(name) for name in record.get("voice_names") or ()}
        aliases = record.get("voice_aliases") or {}
        if raw.lower() in names:
            params["voiceName"] = names[raw.lower()]
        elif raw.lower() in _MALE_ALIASES | _FEMALE_ALIASES:
            alias = "male" if raw.lower() in _MALE_ALIASES else "female"
            if aliases.get(alias):
                params["voiceName"] = aliases[alias]
        elif _POSITIVE_INT_ID_RE.fullmatch(raw):
            params.pop("voiceName", None)
            req["voice_ref"] = {"id": raw}
        elif raw:
            params.pop("voiceName", None)
            params["voiceId"] = raw
        language = _voice_language(record, job.get("language"))
        if language:
            params["language"] = language
        tone = _delivery_to_tone(job.get("delivery"))
        if tone:
            params["tone"] = tone
        if job.get("person") or job.get("clone"):
            params["clone"] = True   # a cloned real-person voice: the read keeps closer to its recording
        # No speed parameter on this model. Apply it on the downloaded WAV.
        if job.get("speed") and float(job["speed"]) != 1.0:
            req["local_speed"] = float(job["speed"])
    elif kind == "music":
        req["prompt"] = _music_prompt(record, job, prompt)
        params["duration"] = _audio_seconds(record, job.get("seconds"), 10, 300)
    else:
        params["duration"] = _audio_seconds(record, job.get("seconds"), 1, 22)
    return req


def _wire_params(record: dict, request: dict, base: str, headers: dict[str, str], ws_id: str) -> dict:
    """A request's params as they leave: a voice named by its OpenClips id goes as the model's own id."""
    params = dict(request.get("params") or {})
    ref = request.get("voice_ref")
    if isinstance(ref, dict) and ref.get("id"):
        voice = resolve_voice(base, headers, ws_id, ref["id"])
        params.pop("voiceName", None)
        params["voiceId"] = voice["external_id"]
        if voice["cloned"]:
            params["clone"] = True
    return params


def _unknown_params(exc: network.HttpError) -> list[str]:
    """The params that the model's live spec does not know, when a refusal names them. The service
    checks a body against the spec before it makes or charges anything, so this answer is free."""
    if exc.status != 400:
        return []
    try:
        said = json.loads(exc.body)
    except (ValueError, TypeError):
        return []
    if not isinstance(said, dict) or said.get("code") != "model_spec_rejected":
        return []
    named = _UNKNOWN_PARAMS_RE.search(str(said.get("detail") or ""))
    return re.findall(r"'([^']+)'", named.group(1)) if named else []


def _in_live_spelling(record: dict, body: dict, send: Callable[[dict], object]) -> object:
    """Send a body, and send it again under a param's other name when the live spec refuses the first.

    A record lists the names that one param has had at the service (`param_spellings`). The
    service can rename it at any hour, and a plugin that is already installed cannot follow. Only
    the free refusal of a listed name is answered, each name is tried once, and a param with no
    name left is left out: the model then uses its own default. Every other error goes on as it came.
    """
    spellings = {name: list(names) for name, names in (record.get("param_spellings") or {}).items()}
    tried: set[str] = set()
    while True:
        try:
            return send(body)
        except network.HttpError as exc:
            params = dict(body.get("params") or {})
            again = False
            for unknown in _unknown_params(exc):
                names = next((names for names in spellings.values() if unknown in names), None)
                if names is None or unknown not in params:
                    continue
                value = params.pop(unknown)
                tried.add(unknown)
                if (other := next((name for name in names if name not in tried), None)):
                    params[other] = value
                again = True
            if not again:
                raise
            body = {**body, "params": params}


def _check_audio_words(record: dict, request: dict) -> None:
    """An audio request with no words is refused before any call: the service would bill a blank read."""
    if record.get("registry_audio") and not str(request.get("prompt") or "").strip():
        what = "text to speak" if record["registry_audio"] == "voice" else "prompt"
        raise Refused(f"The {record['registry_audio']} request holds no {what}. Nothing was sent. "
                      "Give the item its words and ask for a fresh Estimate.")


def _check_video_inputs(record: dict, job: dict, frame: dict | None, duration, resolution, shape) -> None:
    """Check a strict video contract before coercing fields or preparing any uploads."""
    takes, makes = record["takes"], record["makes"]
    if makes.get("sound_required") and (job.get("audio_mode") == "silent" or job.get("generate_audio") is False):
        raise ValueError("This model always generates sound. Mute the clip during assembly.")
    if not (takes.get("pictures") or {}).get("max") and (job.get("pictures") or job.get("element_refs")):
        raise ValueError("This video model takes no reference images.")
    if (job.get("video") or job.get("motion_guide")) and not takes.get("motion_video"):
        raise ValueError("This video model takes no motion reference.")
    if (job.get("audio") or job.get("audio_source")) and not takes.get("audio_reference") or job.get("voices") and not takes.get("voice_reference"):
        raise ValueError("This video model takes no audio reference.")
    if (job.get("end_frame") or job.get("last_frame")) and not frame and "frame" not in job:
        raise ValueError("An ending frame requires an opening frame.")
    prompt = job.get("prompt") or ""
    if (takes.get("text") or {}).get("required") and not prompt.strip():
        raise ValueError("A prompt is required even with keyframes.")
    if not frame and not prompt.strip():
        raise ValueError("Supply a prompt or an opening frame.")
    if record.get("prompt_max_chars") and len(prompt) > record["prompt_max_chars"]:
        raise ValueError(f"The prompt exceeds {record['prompt_max_chars']} characters.")
    if duration not in makes["seconds"]:
        raise ValueError(f"Unsupported video duration: {duration!r}.")
    if resolution not in makes["resolutions"]:
        raise ValueError(f"Unsupported video resolution: {resolution!r}.")
    if shape and shape not in makes["shapes"]:
        raise ValueError(f"Unsupported video shape: {shape!r}.")


def _reference_clip_seconds(record: dict, job: dict, video_ref: dict) -> dict:
    """How many seconds of a reference clip a model bills, for a record that prices them.

    The plan's measured length comes first (`video.seconds`), then the window that the motion
    guide names. With neither, the longest clip that the record takes stands in, so the Estimate
    is an upper bound and never low.
    """
    cap = ((record.get("takes") or {}).get("motion_video") or {}).get("max_seconds")
    guide = job.get("motion_guide") if isinstance(job.get("motion_guide"), dict) else {}
    known = _credits(video_ref.get("seconds"))
    if known is None and guide.get("start_s") is not None and guide.get("end_s") is not None:
        known = max(0.0, float(guide["end_s"]) - float(guide["start_s"]))
    if known is not None and known > 0:
        seconds, basis = known, "list"   # as measured, never shortened: the service bills the clip that it gets
    elif cap:
        seconds, basis = float(cap), "list_upper_bound"
    else:
        raise ValueError("A reference clip needs its length to be priced: give the motion guide `start_s` and `end_s`.")
    return {"reference_video_seconds": round(seconds, 3), "reference_video_basis": basis}


def prepare(record: dict, job: dict) -> dict:
    """The request of a job, with what tells it apart from another one of the same words: a later `take`, so that the
    service cannot answer with the one that failed, and the `step` of a use that needs several requests."""
    marks = {name: job[name] for name, plain in (("take", 1), ("step", None)) if job.get(name, plain) != plain}
    return {**_prepare(record, job), **marks}


def _prepare(record: dict, job: dict) -> dict:
    """Build the deterministic request record (never holding raw bytes of any picture)."""
    if (gone := _retired(record.get("media_tool"))):
        raise Refused(RETIRED_MEDIA_TOOL_FIX.format(tool=gone))
    if (tool := _media_tool(record)):
        return _prepare_media_tool(tool, record, job)
    if record.get("registry_audio"):
        return _registry_audio_request(record, job)
    if record.get("proxy") == ENHANCE:
        return _enhance_request(record, job)
    if record.get("edits_clip"):
        return _edit_request(record, job)
    if record.get("extends_clip"):
        return _extend_request(record, job)
    if record.get("talks"):
        return _talk_request(record, job)
    is_presenter = "presenter" in (record.get("does") or ())
    defaults = record.get("params") or {}
    clip = is_presenter or "seconds" in job or ("video" in (record.get("does") or ()) and "duration" in defaults)
    params: dict = {}
    if clip:
        shape = job.get("shape") or defaults.get("aspectRatio")
        takes = record.get("takes") or {}
        frame = job.get("frame") or job.get("first_frame")
        if shape and not (frame and (takes.get("first_frame") or {}).get("sets_aspect")):
            params["aspectRatio"] = shape
        raw_res = job.get("resolution") or defaults.get("resolution", "1080p" if is_presenter else "720p")
        duration = job.get("seconds", defaults.get("duration"))
        if record.get("strict_inputs"):
            _check_video_inputs(record, job, frame, duration, raw_res, shape)
        # Validate the plan's quality first. Some APIs use a different letter case.
        if str(record.get("resolution_case") or "").strip().lower() == "upper":
            raw_res = str(raw_res).upper()
        params["resolution"] = raw_res
        params["duration"] = max(1, math.ceil(float(duration or 10.0))) if is_presenter else int(duration)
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
                    else:
                        gen_audio = defaults.get(audio_param)
                if gen_audio is not None:
                    # Most models take a boolean. One that takes words lists them in its record.
                    words = record.get("audio_values") or {}
                    params[str(audio_param)] = words["native" if gen_audio else "silent"] if words else bool(gen_audio)
        params.update(record.get("always_sends") or {})   # such as the way of making that sets the price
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
        elif job.get("size"):   # one that was worked out for a picture, so that the answer lies on it
            params["size"] = job["size"]
        elif job.get("shape") and job["shape"] in sizes:
            # Explicit WxH size already encodes aspect ratio; OpenClips Seedream schemas forbid
            # combining `aspectRatio` with an explicit `<W>x<H>` size.
            params["size"] = str(sizes[job["shape"]]).replace("x", str(record.get("size_separator") or "x"))
        elif job.get("shape"):
            params["aspectRatio"] = job["shape"]

    edit_mode = job.get("editMode") if "editMode" in job else job.get("edit_mode")
    if edit_mode is not None:
        if edit_mode not in EDIT_MODES:
            raise ValueError(f"editMode must be one of {', '.join(EDIT_MODES)}; got {edit_mode!r}")
        params["editMode"] = edit_mode

    performance = bool(job.get("audio") and (record.get("takes") or {}).get("audio_reference"))
    voices = [{"file": one["file"], "sha256": one["sha256"]} for one in job.get("voices") or ()]   # how each speaker sounds
    if voices and (not (record.get("takes") or {}).get("voice_reference") or job.get("audio")):
        raise ValueError("A Voice Sample goes only with a model that takes one, and never beside a recorded performance.")
    # A model whose record says so takes frames or references in one request, never both: a
    # frame that goes with a reference clip or reference audio is sent as a reference itself.
    with_refs = bool(record.get("frames_exclusive_with_references")) and bool(
        (isinstance(job.get("video"), dict) and job["video"].get("file")) or performance or voices
    )
    images = [
        {"file": p["file"], "sha256": p["sha256"], "role": p.get("role", "reference")}
        for p in job.get("pictures") or ()
    ]
    frame = job.get("frame") or job.get("first_frame")
    if frame:
        images.append({"file": frame["file"], "sha256": frame["sha256"],
                       "role": "reference" if is_presenter or performance or voices or with_refs else "first_frame"})
    end_frame = job.get("end_frame") or job.get("last_frame")
    if end_frame and not is_presenter:
        images.append({"file": end_frame["file"], "sha256": end_frame["sha256"], "role": "last_frame"})

    request: dict = {
        "model": _model_id(record),
        "prompt": job.get("prompt") or "",
        "params": params,
        "images": images,
    }
    if record.get("tiled_image_price") and job.get("pending_pictures"):
        request["pending_pictures"] = job["pending_pictures"]
    if is_presenter:
        # Voice-driven registry models infer duration from the uploaded
        # audio. Keep the billed length in the digest, outside wire params.
        if "duration" not in params:
            request["billable_seconds"] = math.ceil(float(job["seconds"]))
    if is_presenter or performance:
        audio_ref = job.get("audio")
        if isinstance(audio_ref, dict) and audio_ref.get("file"):
            request["audio"] = {"file": audio_ref["file"], "sha256": audio_ref["sha256"]}
    if voices:
        request["voices"] = voices
    video_ref = job.get("video")
    if isinstance(video_ref, dict) and video_ref.get("file"):
        request["video"] = {"file": video_ref["file"], "sha256": video_ref["sha256"]}
        if record.get("credits_per_second_with_clip"):
            request.update(_reference_clip_seconds(record, job, video_ref))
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
    weight = pictures.weight(folder, bound)
    for (image, _), sent in zip(bound, weight["pictures"], strict=True):
        _check_frame(record, image, sent)
    return weight


def _tiled_image_credits(price: dict, request: dict) -> tuple[int, str]:
    """Price a static output at its requested dimensions plus the actual packed images."""
    params = request.get("params") or {}
    size = params.get("size") or "auto"
    if size == "auto":
        size = price["auto_size"]
    if not re.fullmatch(r"[1-9][0-9]*x[1-9][0-9]*", str(size)):
        raise ValueError(f"Cannot estimate image size {size!r}. Use WIDTHxHEIGHT or auto.")
    width, height = map(int, size.split("x"))
    quality = params.get("quality") or "auto"
    if quality == "auto":
        quality = price["auto_quality"]
    if quality not in price["tokens_per_tile"] or params.get("outputFormat") == "gif":
        raise ValueError("A static image Estimate needs a supported quality and output format.")
    # Mirror the catalog's still-image tile calculation. Keep fractional credits
    # through all references and outputs, then round up once per request.
    tiles = price["tokens_per_tile"][quality]
    short = round(Fraction(tiles * min(width, height), max(width, height)))
    tokens = math.ceil(Fraction(tiles * short * (2_000_000 + width * height), 4_000_000))
    multiplier = Fraction(str(price["billed_multiplier"].get(quality, 1)))
    billed = math.floor(tokens * multiplier + Fraction(1, 2))
    remote = request.get("element_refs") or ()
    expands = any(ref.startswith("element:") for ref in remote)
    # An avatar supplies one cover. An element may resolve to several images
    # before the service prices the request. A local Estimate must cover them all.
    refs = len(_bound(request)) + len(remote) + request.get("pending_pictures", 0)
    if expands:
        refs = price["reference_capacity"]
    credits = (billed * Fraction(str(price["credits_per_output_token"]))
               + refs * Fraction(str(price["credits_per_reference"])))
    return math.ceil(credits * int(params.get("n") or 1)), "list_upper_bound" if expands else "list"


def cost(record: dict, request: dict, usage: dict | None = None) -> dict:
    """Compute list estimate or metered cost in both USD and OpenClips credits."""
    rate = float(record.get("usd_per_credit", USD_PER_CREDIT))
    read = str(record.get("price_read", ""))
    tool = request.get("media_tool") or _media_tool(record)
    params = request.get("params") or {}
    duration = params.get("duration", request.get("billable_seconds"))
    if duration is None and record.get("talks"):
        duration = script_seconds(record["takes"]["script"]["per_second"], request["prompt"])
    is_video = not tool and not record.get("registry_audio") and duration is not None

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

    if record.get("registry_audio") and (not tool or _retired(tool)):
        # A request that an older version stored for a retired route is priced as the record
        # prices the same work today, so that an old job can still be settled.
        if record["registry_audio"] == "voice":
            words = request.get("prompt") if request.get("prompt") is not None else request.get("text")
            credits = math.ceil(len(str(words or "")) * record["credits_per_million_chars"] / 1_000_000)
        else:
            seconds = params.get("duration", request.get("seconds") or 0)
            credits = math.ceil(float(seconds) * record["credits_per_second"])
        return {"usd": round(credits * rate, 4), "credits": credits, "basis": "list", "read": read}
    if tool == "transcript":
        secs = max(1.0, float(request.get("seconds") or 60.0))
        credits = round(max(1, math.ceil(secs / 10.0)) * float(record.get("credits_per_10s", 1)), 4)
        usd = round(credits * rate, 4)
        return {"usd": usd, "credits": credits, "basis": "list", "read": read}
    if tool == "review":
        credits = round(float(record["credits_per_request"]), 4)
        return {"usd": round(credits * rate, 4), "credits": credits, "basis": "list", "read": read}
    if tool:
        raise Refused(RETIRED_MEDIA_TOOL_FIX.format(tool=tool) if _retired(tool)
                      else f"unsupported OpenClips media_tool: {tool}")

    if is_video:
        cps = record.get("credits_per_second") or {}
        ups = record.get("usd_per_second") or {}
        raw_res = params.get("resolution") or (record.get("params") or {}).get("resolution") or next(iter(cps or ups), "1080p")
        res = raw_res if (raw_res in cps or raw_res in ups) else str(raw_res).lower()
        clip_cps = record.get("credits_per_second_with_clip") or {}
        clip_seconds = _credits(request.get("reference_video_seconds"))
        if clip_cps and clip_seconds:
            # The clip is billed with the output at the lower rate, and counts for at least a
            # set share of the output's seconds (the service's own formula, in the record).
            share = record.get("clip_min_share") or (2, 3)
            billed = max(clip_seconds, math.ceil(Fraction(int(duration) * int(share[0]), int(share[1]))))
            clip_res = raw_res if raw_res in clip_cps else str(raw_res).lower()
            credits = math.ceil(round(float(clip_cps[clip_res]) * (duration + billed), 6))
            return {"usd": round(credits * rate, 4), "credits": credits,
                    "basis": str(request.get("reference_video_basis") or "list"), "read": read}
        if res in cps:
            credits = round(float(cps[res]) * duration, 4)
            if record.get("round_credits_up"):
                credits = math.ceil(credits)
            usd = round(float(ups[res]) * duration, 4) if res in ups else round(credits * rate, 4)
        else:
            usd = round(float(ups[res]) * duration, 4)
            credits = round(usd / rate, 4) if rate else 0.0
        return {"usd": usd, "credits": credits, "basis": "list", "read": read}

    if record.get("enhance_price"):
        credits = _enhance_credits(record, request)
        return {"usd": round(credits * rate, 4), "credits": credits, "basis": "list", "read": read}
    if price := record.get("tiled_image_price"):
        credits, basis = _tiled_image_credits(price, request)
        return {"usd": round(credits * rate, 4), "credits": credits, "basis": basis, "read": read}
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


def preview_cost(record: dict, request: dict, folder: Path | None = None, *, timeout: float = 30,
                 attempts: int = 3, told: dict | None = None) -> dict:
    """Get a live preview, or a labeled local Estimate for a request that cannot be quoted privately.
    With `told`, the price that a yes named, it is read in the workspace of that yes.

    A request that one of the workspace's free generations would cover is previewed at 0 credits.
    `full_credits` then holds what it costs without one, because a plan can hold more requests
    than there are free generations. `up_to` says that the credits are the most it can cost.
    """
    if (gone := _retired(request.get("media_tool") or record.get("media_tool"))):
        raise Refused(RETIRED_MEDIA_TOOL_FIX.format(tool=gone))
    tool = request.get("media_tool") or _media_tool(record)
    route = None if tool else _proxy_route(record)
    _check_audio_words(record, request)
    if (record.get("tiled_image_price") and (_bound(request) or request.get("pending_pictures"))) \
            or request.get("reference_video_seconds"):
        # The registry prices the resolved image list, and a reference clip by its own seconds.
        # A text-only preview would omit them, and an Estimate must never send local files.
        estimate = cost(record, request)
        return {"credits": estimate["credits"], "usd": estimate["usd"], "balance": None, "sufficient": None,
                "basis": "local_upper_bound" if estimate["basis"] == "list_upper_bound" else "local_estimate"}
    base, headers = _auth()
    ws_id = _payer_id(told, headers, base) if told else discover_workspace(headers, base, timeout=timeout, attempts=attempts)
    if tool == "transcript":
        if not request.get("creative_id"):
            raise Refused("A binding transcript preview needs an existing creative_id. "
                          "Use the local duration estimate until the approved upload.")
        payload = {"creativeId": int(_valid_positive_id(request["creative_id"], "creative_id"))}
        if request.get("language"):
            payload["language"] = str(request["language"])
        url = f"{base}/api/workspaces/{ws_id}/media/transcripts/preview_cost/"
    elif tool == "review":
        payload = {"creativeId": int(_valid_positive_id(request.get("creative_id"), "creative_id"))}
        url = f"{base}/api/workspaces/{ws_id}/media/review/preview_cost/"
    elif tool:
        raise Refused(f"unsupported OpenClips media_tool: {tool}")
    elif route == ENHANCE:
        payload = _enhance_body(request, PHOTO_NOT_SENT)
        url = f"{base}/api/workspaces/{ws_id}/generated_creatives/generate/{route}/preview_cost/"
    else:
        payload = {
            "model": request["model"],
            "prompt": request.get("prompt", ""),
            "params": _wire_params(record, request, base, headers, ws_id),
        }
        if request.get("element_refs"):
            payload["images"] = list(request["element_refs"])
            if "duration" in payload["params"] and "imageRole" not in payload["params"] and "imageRoles" not in payload["params"]:
                payload["params"]["imageRole"] = "reference"
        if record.get("talks"):   # it has no price without a photo, and every photo has the same one
            payload["images"] = [PHOTO_NOT_SENT]
        if request.get("raw"):
            payload["raw"] = True
        url = f"{base}/api/workspaces/{ws_id}/generated_creatives/generate/{route}/preview_cost/"
    try:
        got = _in_live_spelling(
            record,
            payload,
            lambda body: network.retry(
                lambda: network.call(
                    "POST",
                    url,
                    headers=headers,
                    payload=body,
                    timeout=timeout,
                ),
                attempts=attempts,
            ),
        )
    except network.HttpError as e:
        if _is_clear_no(e.status, e.body):
            raise _refused(e, base, headers, ws_id, told) from None
        raise

    return _previewed(record, got)


def _previewed(record: dict, got: dict) -> dict:
    """The answer of a `preview_cost` route, in the names that this file uses."""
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
    free = bool(_first_present(got, "freeGrant", "free_grant")) or bool(_first_present(got, "freeGeneration", "free_generation"))
    full = _credits(_first_present(got, "fullTokenCost", "full_token_cost")) if free else None
    return {"credits": credits, "usd": usd, "balance": balance, "sufficient": sufficient,
            **({"full_credits": full} if full is not None else {}),
            **({"up_to": True} if _first_present(got, "upTo", "up_to") else {})}


# --- the live price of an Estimate -----------------------------------------------------------------

def _priced_with_files(record: dict, request: dict) -> bool:
    """Whether the service prices a request by a file that leaves the computer only after a yes:
    the length of a recording or of a reference clip, or the pictures of a model that bills each."""
    if request.get("media_tool") or _media_tool(record):
        return not request.get("creative_id")
    if record.get("proxy") == ENHANCE:
        return not record.get("flat_price")
    if record.get("tiled_image_price") and (_bound(request) or request.get("pending_pictures")):
        return True
    return bool(request.get("video") or request.get("reference_video_seconds") or request.get("billable_seconds"))


def unquoted(record: dict, request: dict) -> str | None:
    """Why the service cannot be asked for the price of a request now, or None when it can. No call is made.

    `no_key`: there is no key to ask with. `files`: the price hangs on a file that leaves only
    after a yes, so `submit` asks for it once the file is there."""
    if not env.get(KEY_ENV).strip():
        return "no_key"
    return "files" if _priced_with_files(record, request) else None


def price_key(record: dict, request: dict) -> str:
    """The mark of the very question that the service is asked about the price of a request: all
    that a preview holds. A picture that goes with the request is not in it, because it is not sent."""
    return hashlib.sha256(json.dumps(
        {"model": request.get("model"), "prompt": request.get("prompt"), "params": request.get("params"),
         "refs": request.get("element_refs"), "raw": request.get("raw"), "route": _proxy_route(record)},
        sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _price(record: dict, got: dict) -> dict:
    """A price of the service as an Estimate holds it. One that a free generation covers is stated in full."""
    credits = got.get("full_credits", got["credits"])
    rate = float(record.get("usd_per_credit", USD_PER_CREDIT))
    return {"credits": int(credits) if float(credits).is_integer() else credits,
            "usd": round(credits * rate, 4) if "full_credits" in got or "usd" not in got else got["usd"],
            "basis": "live_upper_bound" if got.get("up_to") or "full_credits" in got else "live"}


def _left(until: float) -> float:
    return max(1.0, until - time.monotonic())


def _quote_now(record: dict, request: dict, until: float) -> dict:
    """One live price. A slow answer may take all the time that is left, and a quick failure is tried once more."""
    if not str(request.get("prompt") or "").strip() and not record.get("registry_audio") and record.get("proxy") != ENHANCE:
        # The words are not written yet, or the opening picture says it all. The route wants some, and only
        # an audio model is priced by them.
        request = {**request, "prompt": "One picture or clip as described."}
    try:
        return _price(record, preview_cost(record, request, timeout=_left(until), attempts=1))
    except (network.HttpError, *network.TRANSIENT):   # a clear no is `Refused`, and is not asked again
        if until - time.monotonic() < 3:
            raise
    time.sleep(1)
    return _price(record, preview_cost(record, request, timeout=_left(until), attempts=1))


def _no_price(exc: Exception) -> dict:
    """Why a request has no live price, in the service's own words where it gave some: a person reads
    it. `refused` says that the service did answer, with a no to this very request."""
    text = str(exc)
    refused = isinstance(exc, Refused) and not text.startswith("HTTP 429")
    if (got := re.match(r"HTTP (\d+) from \S+: ?(.*)", text, re.S)):
        text, ours = f"the service answered {got[1]}", ""
        try:
            said, end = json.JSONDecoder().raw_decode(got[2])
            ours = got[2][end:].strip()   # what `_refused` added about the workspace and its credits
            said = _first_present(said, "detail", "message", "error") if isinstance(said, dict) else None
        except ValueError:   # a page of something between us and the service, or a body that was cut short
            said = None
        if isinstance(said, list) and said and isinstance(said[0], dict):   # the checks of a body: the first that failed
            said = f"{'.'.join(str(part) for part in said[0].get('loc') or ())}: {said[0].get('msg')}"
        elif isinstance(said, dict):
            said = said.get("message") or said.get("code")
        text += (f": {said}" if said else "") + (f" {ours}" if ours else "")
    elif isinstance(exc, TimeoutError) or "timed out" in text:
        text = "no answer in time"
    return {"why": "unreachable", "said": _clean_text(text, 500) or type(exc).__name__, **({"refused": True} if refused else {})}


def _in_time(do: Callable[[], None], until: float, crew: int = 1) -> None:
    """Run `do` in some threads and wait for them until then. They are daemons: one that hangs
    holds up neither the answer nor the end of the process."""
    threads = [threading.Thread(target=do, daemon=True) for _ in range(crew)]
    for one in threads:
        one.start()
    for one in threads:
        one.join(max(0.0, until - time.monotonic()))


def live_quotes(asks: list[tuple[dict, dict]], until: float) -> list[dict]:
    """The service's own price of each request, in the order of `asks`. It never raises.

    Each distinct request is asked once, the first ones first, at most `QUOTES_AT_ONCE` side by
    side. Nothing is waited for after `until` (`time.monotonic`), the look for the workspace
    included. A price is `{credits, usd, basis}`. A request with no price has `why` instead
    (`unreachable`), what was `said`, and `refused` when the service said no to it. The words of a
    request are sent, and no file.
    """
    late = {"why": "unreachable", "said": "no answer in time"}
    keys = [_idempotency_key({"model": record["name"], "request": request}) for record, request in asks]
    todo = list(dict(zip(keys, asks)).items())[::-1]
    done: dict[str, dict] = {}
    place: dict[str, dict] = {}

    def find_workspace() -> None:   # once for all of them, so that they do not look for it side by side
        try:
            base, headers = _auth()
            discover_workspace(headers, base, timeout=_left(until), attempts=1)
            place["found"] = {}
        except Exception as exc:
            place["no"] = _no_price(exc)

    def ask_all() -> None:
        while time.monotonic() < until:
            try:
                key, (record, request) = todo.pop()
            except IndexError:
                return
            try:
                done[key] = _quote_now(record, request, until)
            except Exception as exc:   # whatever the cause, there is no live price, and the Estimate says so
                done[key] = _no_price(exc)

    _in_time(find_workspace, until)
    if "found" not in place:
        return [dict(place.get("no") or late) for _ in asks]
    _in_time(ask_all, until, min(QUOTES_AT_ONCE, len(todo)))
    return [dict(done.get(key) or late) for key in keys]


def avatar_training_price(*, name: str, gender: str | None = None, wait_s: float = 15.0) -> dict:
    """The service's own price of one avatar training, or why there is none, as `live_quotes` answers
    it. No photo is sent: the price is the same for every training. It never raises."""
    if not env.get(KEY_ENV).strip():
        return {"why": "no_key"}
    until, got = time.monotonic() + wait_s, {}

    def ask() -> None:
        try:
            base, headers = _auth()
            ws_id = discover_workspace(headers, base, timeout=_left(until), attempts=1)
            got.update(_price({}, preview_avatar_train_cost(base, headers, ws_id, name=name, source_image_urls=[PHOTO_NOT_SENT],
                                                            gender=gender, timeout=_left(until), attempts=1)))
        except Exception as exc:
            got.update(_no_price(exc))
    _in_time(ask, until)
    return dict(got) or {"why": "unreachable", "said": "no answer in time"}


def check_avatar_training_price(told: dict, base: str, headers: dict[str, str], ws_id: str, *, name: str,
                                source_image_urls: list[str], gender: str | None = None) -> None:
    """The last look at the price of a training, with its photos, before anything is paid (`_check_price`)."""
    body = _avatar_train_payload(name=name, source_image_urls=source_image_urls or [PHOTO_NOT_SENT], rights_attested=True, gender=gender)
    try:
        _check_price({}, told, body, f"{base.rstrip('/')}/api/workspaces/{ws_id}/avatars/train/preview_cost/", headers, base, ws_id)
    except PreSendError as exc:
        raise Refused(f"The price could not be read once more, so nothing was made and nothing was spent. {exc}") from None


def _still_the_price(told: dict, now: dict) -> None:
    """Refuse a request whose price is no longer the one that the person said yes to.

    A price that was the service's own, or stood in for it, holds only when it is the same. One
    that this computer worked out because the files were still here, and one that was the most
    the request can cost, also cover a lower price."""
    approved, asked = math.ceil(round(float(told["credits"]), 4)), math.ceil(round(float(now["credits"]), 4))
    at_most = told.get("snapshot") == "files" or str(told.get("basis")).endswith("upper_bound")
    if asked == approved or (at_most and asked < approved):
        return
    raise PriceChanged(f"The price is not the one that was approved: the yes was to ⚡{approved}, and the service now asks "
                       f"⚡{asked}. Nothing was made and nothing was spent.", now)


def _check_price(record: dict, told: dict, body: dict, url: str, headers: dict, base: str, ws_id: object) -> None:
    """Ask for the price of the very body that is about to be paid, and stop unless it is the approved one.

    The preview runs the same checks and the same sums as the paid route, so what it refuses the
    paid route would refuse too. When nothing answers, only a yes to a snapshot goes on: that
    person was told that the live price could not be read."""
    try:
        got = _in_live_spelling(record, body, lambda same: network.retry(
            lambda: network.call("POST", url, headers=headers, payload=same, timeout=30)))
        now = _price(record, _previewed(record, got))
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise _refused(exc, base, headers, ws_id, told) from None
        cause: Exception = exc
    except Exception as exc:
        cause = exc
    else:
        return _still_the_price(told, now)
    if told.get("snapshot") != "unreachable":
        raise PreSendError(format_host_error(url, cause, stage="the last look at the price"))


def _once_measured(look: Callable[[], None]) -> None:
    """A file that has just been uploaded may still be measured by the service, and has no price until then."""
    for delay in (2, 4, 8, 15, 25, 0):
        try:
            return look()
        except Refused as no:
            if delay == 0 or "measured" not in str(no).lower():
                raise
        time.sleep(delay)


def _idempotency_key(request: dict) -> str:
    canonical = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def _upload_filename(rel_file: str, content_type: str) -> str:
    path = Path(rel_file)
    if content_type == "image/jpeg" and path.suffix.lower() not in (".jpg", ".jpeg"):
        return f"{path.stem}.jpg"
    return path.name


def _media_said(record: dict) -> tuple[str, str]:
    """What a media tool is called, and what to say when it costs more than the yes."""
    if _media_tool(record) == "review":
        return "Review", "The review costs more now than the approved Estimate. Request a fresh Estimate."
    return "Transcript", "The measured audio costs more than the approved transcript Estimate. Check the actual duration and request a fresh Estimate."


def _check_media_price(record: dict, request: dict, creative_id: int, told: dict | None = None) -> float:
    """The live price in credits. New uploads may still be measuring. Retry free previews only, never a paid POST."""
    approved = (told or cost(record, request))["credits"]
    for delay in (0, 1, 2, 4, 8, 15, 25):
        if delay:
            time.sleep(delay)
        try:
            preview = preview_cost(record, {**request, "creative_id": creative_id}, told=told)
        except (Refused, network.HttpError) as exc:
            if "still being measured" in str(exc).lower():
                continue
            raise Refused(f"{_media_said(record)[0]} preview refused before dispatch: {exc}") from None
        except Exception as exc:
            raise PreSendError(f"Could not verify the {_media_said(record)[0].lower()} price before dispatch.") from exc
        if preview["sufficient"] is False:
            raise Refused(f"Insufficient OpenClips credits for the {_media_said(record)[0].lower()}. {TOPUP_ONLY_NOTE}")
        if preview["credits"] > approved:
            raise PriceChanged(_media_said(record)[1], _price(record, preview))
        return preview["credits"]
    raise Refused(f"OpenClips is still measuring the {'film. No review' if _media_tool(record) == 'review' else 'audio. No transcription'} was submitted.")


def _submit_review(record: dict, request: dict, folder: Path, told: dict | None) -> dict:
    """Send a finished film and have it read. The service answers in the same request, so the answer is kept in the handle."""
    try:
        base, headers = _auth()
        files = {name: folder / request[name]["file"] for name in ("video", "words") if request.get(name)}
        for name, path in files.items():
            if hashlib.sha256(path.read_bytes()).hexdigest() != request[name]["sha256"]:
                raise ValueError(f"{request[name]['file']} changed after its estimate was approved")
        blob, ending = personal.clip(files["video"], files["video"].read_bytes())
        said = json.loads(files["words"].read_text(encoding="utf-8")) if "words" in files else {}
        ws_id = _payer_id(told, headers, base)
        creative_id = _upload_media_creative(base, headers, ws_id, blob, "video/quicktime" if ending == ".mov" else "video/mp4", personal.plain_name(ending))
    except Refused:
        raise
    except network.HttpError as e:
        if _is_clear_no(e.status, e.body):
            raise Refused(str(e)) from None
        raise PreSendError(format_host_error("the OpenClips API", e, stage="film upload")) from None
    except (OSError, ValueError) as e:
        raise Refused(str(e)) from None
    except Exception as e:
        raise PreSendError(format_host_error("the OpenClips API", e, stage="film upload")) from None
    credits = _check_media_price(record, request, creative_id, told)
    body = {"creativeId": creative_id, "count": request["stills"], **{name: request[name] for name in ("size", "language") if request.get(name)},
            **({"transcript": str(said["text"])[:20_000]} if str(said.get("text") or "").strip() else {}),
            "expectedCredits": int(credits)}
    url = f"{base}/api/workspaces/{ws_id}/media/review/"
    try:
        for delay in (2, 3, 5, 8, 13, 20, 0):   # a film that has just arrived is not measured yet: a clear no, and nothing is charged for it
            try:
                got = network.call("POST", url, headers={**headers, "Idempotency-Key": _idempotency_key(request)}, payload=body, timeout=180)
                break
            except network.HttpError as e:
                if not delay or e.status != 422 or "not measured yet" not in e.body:
                    raise
                time.sleep(delay)
    except network.HttpError as e:
        if _is_clear_no(e.status, e.body):
            raise _refused(e, base, headers, ws_id, told) from None
        raise
    except Exception as e:
        if is_pre_send_network_error(e):
            raise PreSendError(format_host_error(url, e, stage="review submit")) from None
        raise
    if not isinstance(got, dict) or not isinstance(got.get("gates"), list):
        raise RuntimeError(f"OpenClips review answered without its findings: {str(got)[:300]}")
    kept = {**{name: got.get(name) for name in ("verdict", "score", "gates")}, "frames": [{"atS": one.get("atS")} for one in got.get("frames") or () if isinstance(one, dict)],
            **({"moments": request["moments"]} if request.get("moments") else {})}   # which second of the film each still stands for
    return {"media_tool": "review", "workspace_id": ws_id, "creative_id": str(creative_id), "answer": kept, "credits": credits}


def _submit_media_tool(tool: str, record: dict, request: dict, folder: Path, told: dict | None = None) -> dict:
    if tool == "review":
        return _submit_review(record, request, folder, told)
    if tool != "transcript":
        raise Refused(RETIRED_MEDIA_TOOL_FIX.format(tool=tool) if _retired(tool)
                      else f"unsupported OpenClips media_tool: {tool}")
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
            if personal.is_clip(src_path):   # the sound is all that a transcript needs
                raw_bytes, ext = personal.clip(src_path, raw_bytes, sound_only=True)
                ctype = "audio/mp4" if ext == ".m4a" else ctype
            audio_upload = (raw_bytes, ctype, personal.plain_name(ext, sound=True))
    except Refused:
        raise
    except Exception as e:
        raise Refused(
            f"{type(e).__name__}: {e}" if not isinstance(e, (OSError, RuntimeError, ValueError)) else str(e)
        ) from None

    try:
        ws_id = _payer_id(told, headers, base)
    except Refused:
        raise
    except Exception as e:
        raise PreSendError(format_host_error(base, e, stage="workspace discovery")) from None

    submit_headers = {**headers, "Idempotency-Key": _idempotency_key(request)}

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
        _check_media_price(record, request, creative_id, told)
        payload = {"creativeId": creative_id}
        if request.get("language"):
            payload["language"] = str(request["language"])[:20]
        url = f"{base}/api/workspaces/{ws_id}/media/transcripts/"
        try:
            got = network.call("POST", url, headers=submit_headers, payload=payload, timeout=180)
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise _refused(e, base, headers, ws_id, told) from None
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


def submit(record: dict, request: dict, folder: Path, told: dict | None = None) -> dict:
    """Upload bound pictures (and optional audio/video for presenter models) and submit once.

    `told` is the price that the person said yes to, as the Estimate held it. The service is asked
    once more for the price of the final body, with its uploaded files, and another price raises
    `PriceChanged` before anything is paid."""
    if request.get("pending_pictures"):
        raise Refused("The edit is still waiting for its source image. Refresh the Estimate when it is ready.")
    # What the stored request says comes before the record: a request that an older version
    # stored for a retired audio route is refused here and never reaches a route that is gone.
    if (gone := _retired(request.get("media_tool") or record.get("media_tool"))):
        raise Refused(RETIRED_MEDIA_TOOL_FIX.format(tool=gone))
    if (tool := request.get("media_tool") or _media_tool(record)):
        return _submit_media_tool(tool, record, request, folder, told)
    _check_audio_words(record, request)
    is_presenter = "presenter" in (record.get("does") or ())
    try:
        route = _proxy_route(record)
        base, headers = _auth()
        prepared_uploads: list[tuple[dict, bytes, str, str]] = []
        for pic, limit in _bound(request):
            blob, content_type, sent = pictures.read(folder, pic, limit)
            _check_frame(record, pic, sent)
            prepared_uploads.append((pic, blob, content_type, _upload_filename(pic["file"], content_type)))
        audio_uploads: list[tuple[bytes, str, str]] = []   # a performance or a presenter's voice alone, or how each speaker sounds
        one_audio = request["audio"] if isinstance(request.get("audio"), dict) and request["audio"].get("file") else None
        for a_ref in [one_audio] if one_audio else request.get("voices") or ():
            a_path = folder / a_ref["file"]
            a_blob = a_path.read_bytes()
            if a_ref.get("sha256") and hashlib.sha256(a_blob).hexdigest() != a_ref["sha256"]:
                raise ValueError(f"{a_ref['file']} changed after its estimate was approved")
            limit = ((record.get("takes") or {}).get("audio") or {}).get("bytes")
            if limit and len(a_blob) > limit:
                raise Refused(f"Presenter audio exceeds {limit} bytes. Use a shorter WAV or compress it to MP3.")
            a_ct = "audio/mpeg" if a_path.suffix.lower() == ".mp3" else "audio/wav"
            a_blob, a_ext = personal.clip(a_path, a_blob)
            audio_uploads.append((a_blob, a_ct, personal.plain_name(a_ext, sound=True)))
        video_upload: tuple[bytes, str, str] | None = None
        if isinstance(request.get("video"), dict) and request["video"].get("file"):
            v_ref = request["video"]
            v_path = folder / v_ref["file"]
            v_blob = v_path.read_bytes()
            if v_ref.get("sha256") and hashlib.sha256(v_blob).hexdigest() != v_ref["sha256"]:
                raise ValueError(f"{v_ref['file']} changed after its estimate was approved")
            v_blob, v_ext = personal.clip(v_path, v_blob)
            video_upload = (v_blob, "video/mp4", personal.plain_name(v_ext))
    except Refused:
        raise
    except Exception as e:
        raise Refused(
            f"{type(e).__name__}: {e}" if not isinstance(e, (OSError, RuntimeError, ValueError)) else str(e)
        ) from None

    # All workspace discovery & reference uploads happen BEFORE the paid generation POST, so any
    # network/proxy/R2 failure here spent $0 and must fail cleanly rather than turning `uncertain`.
    try:
        ws_id = _payer_id(told, headers, base)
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

    audio_urls: list[str] = []
    for audio_upload in audio_uploads:
        try:
            audio_urls.append(upload_reference(base, headers, ws_id, *audio_upload))
        except Refused:
            raise
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise PreSendError(format_host_error(base, e, stage="audio reference upload")) from None
        except Exception as e:
            raise PreSendError(format_host_error(base, e, stage="audio reference upload")) from None
    video_url: str | None = None
    source: str | int | None = uploaded_urls[0] if route == ENHANCE and uploaded_urls else None
    if video_upload is not None and record.get("source") == "library":   # this model takes only a file of the library
        try:
            source = _upload_media_creative(base, headers, ws_id, *video_upload)
        except Refused:
            raise
        except network.HttpError as e:
            if _is_clear_no(e.status, e.body):
                raise Refused(str(e)) from None
            raise PreSendError(format_host_error(base, e, stage="clip upload")) from None
        except Exception as e:
            raise PreSendError(format_host_error(base, e, stage="clip upload")) from None
    elif video_upload is not None:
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

    try:   # a voice named by its OpenClips id is looked up before the paid request: a failure here spent $0
        params = _wire_params(record, request, base, headers, ws_id)
    except Refused:
        raise
    except Exception as e:
        raise PreSendError(format_host_error(base, e, stage="voice lookup")) from None
    is_video = "duration" in params and not is_presenter and not record.get("registry_audio")
    adaptive_ok = record.get("adaptive_first_frame", True)
    if is_video and all_images:
        norm_roles = [r if r in ("first_frame", "last_frame") else "reference" for r in all_roles]
        if norm_roles == ["first_frame"] and not record.get("per_image_roles"):
            if record.get("first_frame_role", True):   # some models open on the one picture they get, and refuse a name for it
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

    body: dict = _enhance_body(request, source) if route == ENHANCE else {
        "model": request["model"],
        "prompt": request["prompt"],
        "params": params,
    }
    if request.get("raw"):
        body["raw"] = True
    if all_images and route != ENHANCE:
        body["images"] = all_images
    if audio_urls:
        body["audioUrls"] = audio_urls
    if video_url and route != ENHANCE:
        # The registry route takes reference clips as a list; the marketplace route takes one.
        if route == "registry_proxy":
            body["videoUrls"] = [video_url]
        else:
            body["videoUrl"] = video_url
    if request.get("attach_to_element"):
        body["attachToElement"] = dict(request["attach_to_element"])

    submit_url = f"{base}/api/workspaces/{ws_id}/generated_creatives/generate/{route}/"
    if told:
        look = lambda: _check_price(record, told, body, f"{submit_url}preview_cost/", headers, base, ws_id)   # noqa: E731
        _once_measured(look) if route == ENHANCE or audio_urls else look()

    def send(paid: dict) -> object:
        # A body that was refused under one spelling is another request: it takes a key of its own.
        key = _idempotency_key(request if paid is body else {**request, "params": paid["params"]})
        return network.call(
            "POST",
            submit_url,
            headers={**headers, "Idempotency-Key": key},
            payload=paid,
            timeout=180,
        )

    try:
        got = _in_live_spelling(record, body, send)
    except network.HttpError as e:
        if _is_clear_no(e.status, e.body):
            no = _refused(e, base, headers, ws_id, told)
            if e.status == 429:   # should it have taken the work all the same, this is how it is known again
                no.sent = {"model": str(body["model"]), "prompt": str(body.get("prompt") or ""), "params": dict(body.get("params") or {}),
                           "files": [one for one in (*uploaded_urls, *audio_urls, video_url, source if isinstance(source, int) else None) if one]}
            raise no from None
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
    if request.get("local_speed"):
        handle["local_speed"] = request["local_speed"]
    if submit_usage and submit_usage.get("credits") is not None and float(submit_usage["credits"]) > 0:
        handle["submit_credits"] = float(submit_usage["credits"])
    return handle


def found(record: dict, request: dict, task: str, told: dict | None = None) -> dict | None:
    """Recover a creative handle from a creative id (optionally `workspace_id:creative_id`). It is in
    the workspace that the job's yes named (`told`), unless the id says another one.

    Never opens the network: `core/jobs.py:adopts()` probes `found(..., "")` during read-only
    status checks. If no workspace id is configured or cached yet, `collect` discovers it lazily.
    """
    if _media_tool(record) == "review":   # its answer came with the request itself, so a lost one cannot be fetched
        return None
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
        ws_id = str(_named(told).get("id") or "").strip() or env.get(WORKSPACE_ENV).strip() or None
    if not ws_id:
        key = env.get(KEY_ENV).strip()
        base = (env.get(BASE_ENV).strip() or DEFAULT_API_BASE).rstrip("/")
        if key:
            with _CACHE_LOCK:
                ws_id = _WORKSPACE_CACHE.get(_cache_key(base, {"X-Auth-Token": key}))
    handle = {"creative_id": creative_id}
    if ws_id:
        handle["workspace_id"] = ws_id
    if request.get("local_speed"):   # what is done to the file once it is here, as after a send
        handle["local_speed"] = request["local_speed"]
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

    if tool == "review":
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(handle["answer"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"state": "done", "usage": {"credits": handle["credits"]}}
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
                "end": round(float(w["end"] if w.get("end") is not None else float(w["start"]) + 0.3), 3),   # it is paid for, so one odd word must not lose it
            }
            for w in raw_words
            if isinstance(w, dict) and str(w.get("word") or w.get("text") or "").strip() and w.get("start") is not None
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
            raise _no_link_yet(tool)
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
            raise _no_link_yet(tool)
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
    if record.get("registry_audio"):
        link = _first_present(item, "audioUrl", "audio_url", "mediaUrl", "media_url")
    else:
        link = _extract_media_url(item, is_video=is_video)
    if not link:
        raise _no_link_yet("creative")
    try:
        if record.get("registry_audio") and record["makes"]["format"] == "wav":
            tmp = dest.with_suffix(".download")
            try:
                network.download(link, tmp, headers={"User-Agent": USER_AGENT})
                audio_adapter.transcode_wav(tmp, dest, speed=handle.get("local_speed", 1.0))
            finally:
                tmp.unlink(missing_ok=True)
        else:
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


def _no_link_yet(what: str) -> RuntimeError:
    """A finished task whose answer has no media link. The API can say `success` before the link of a
    watermarked copy is written, and the credits are spent by then. So this is a fetch that did not
    work this time and never a failed job: the core asks again for a stated time, and then a person
    looks at the task that the job still holds."""
    return RuntimeError(f"the {what} is finished and paid, and its media link is not there yet.")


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
