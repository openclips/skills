"""HeyGen Avatar 6 provider adapter for the platform core (`presenter` talking-head takes).

Targets the HeyGen v3 Model API (`POST https://api.heygen.com/v3/assets`,
`POST https://api.heygen.com/v3/models/avatars`, `GET https://api.heygen.com/v3/videos/{video_id}`)
using `HEYGEN_API_KEY` (`x-api-key`). Supports `heygen-avatar-6` (Pro) and `heygen-avatar-6-turbo`
at `1080p` and `2k` resolutions, driven by a workspace audio track (`audio`) paired with a portrait
reference image (`pictures`) and/or optional reference video (`video`, >= 2 s), plus optional
`motion_prompt` (<= 1,200 chars).

All HTTP calls flow through `adapters/network.py`, credentials through `adapters/env.py`, and
image resizing/hash checks through `adapters/pictures.py` so offline tests seal this adapter
completely. Prepared request records store only workspace-relative paths and SHA-256 checksums,
never raw bytes.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import uuid
from pathlib import Path

from adapters import env, network, personal, pictures
from adapters.providers import Refused, said_no

KEY_ENV = "HEYGEN_API_KEY"
API_BASE = "https://api.heygen.com"
UPLOAD_URL = f"{API_BASE}/v3/assets"
USER_AGENT = "openclips/2.0"

SENT = "pictures_sent"
MAX_MOTION_PROMPT = 1200

RUNNING = ("pending", "queued", "processing", "running", "in_progress", "waiting")
DONE = ("completed", "succeeded", "success", "done", "ready")
ENDED = ("failed", "error", "cancelled", "canceled")

# Clear refusal HTTP statuses from the HeyGen v3 API when accompanied by a JSON error object
# (`{"error": ...}`, `{"message": ...}`, or `{"detail": ...}` — never an HTML gateway page).
# Source, and its limits: HeyGen v3 Model API HTTP contract (`docs/adr/0011-heygen-avatar-6-longform-presenter.md`).
# Not a clear no: every 5xx, 408, 409, non-JSON proxy pages, and any 2xx response missing `video_id`
# (left `uncertain` for explicit Money Gate human settlement without double billing).
CLEAR_NO = {
    400: "the HeyGen Avatar 6 request parameters or media were refused",
    401: "HEYGEN_API_KEY was rejected or expired",
    402: "insufficient HeyGen API credits",
    403: "the HeyGen key lacks permission for this Avatar 6 model",
    404: "the HeyGen Avatar 6 endpoint or asset was not found",
    410: "the HeyGen endpoint or asset has been retired",
    422: "the request failed HeyGen Avatar 6 schema validation",
    429: "HeyGen rate limit or concurrency cap reached",
}

_AUDIO_CONTENT_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
}
_VIDEO_CONTENT_TYPES = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
}


def _api_key() -> str:
    key = env.get(KEY_ENV).strip()
    if not key:
        raise Refused(f"{KEY_ENV} is not set. Add it to .env; .env.example lists the names.")
    return key


def _is_clear_no(status: int, body: str) -> bool:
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
    for field in ("error", "message", "detail"):
        val = parsed.get(field)
        if isinstance(val, str) and val.strip():
            return True
        if isinstance(val, (dict, list)) and val:
            return True
    return False


def _sized(record: dict, request: dict) -> dict:
    bound = pictures.limits(record)
    rules = {
        **({"side": bound[0]} if bound[0] else {}),
        **({"bytes": bound[1]} if bound[1] else {}),
    }
    return {**request, SENT: rules} if rules and _bound(request) else request


def _bound(request: dict) -> list[tuple[dict, tuple[int | None, int | None]]]:
    rules = request.get(SENT) or {}
    plain = (rules.get("side"), rules.get("bytes"))
    return [
        (img, plain)
        for img in request.get("pictures") or ()
        if isinstance(img, dict) and "file" in img
    ]


def _idempotency_key(request: dict) -> str:
    canonical = json.dumps(request, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(canonical).hexdigest()


def _media_content_type(rel_file: str, table: dict[str, str], default: str) -> str:
    return table.get(Path(rel_file).suffix.lower(), default)


def _read_checked(folder: Path, ref: dict, label: str) -> bytes:
    if not isinstance(ref, dict) or not ref.get("file"):
        raise Refused(f"HeyGen Avatar 6 requires a valid {label} file")
    path = folder / ref["file"]
    try:
        blob = path.read_bytes()
    except OSError as exc:
        raise Refused(f"cannot read {label} file {ref['file']}: {exc}") from None
    expected = str(ref.get("sha256") or "")
    if expected and hashlib.sha256(blob).hexdigest() != expected:
        raise Refused(f"{ref['file']} changed after its estimate was approved")
    return blob


def _multipart_file(blob: bytes, filename: str, content_type: str) -> tuple[bytes, str]:
    """Encode one binary file as a standards-compliant `multipart/form-data` payload (`file` field)."""
    boundary = f"----OpenClipsHeyGen{uuid.uuid4().hex}"
    safe_name = re.sub(r'["\r\n\\]', "_", Path(filename).name) or "upload.bin"
    body = b"".join([
        f"--{boundary}\r\n".encode("ascii"),
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'.encode("utf-8"),
        f"Content-Type: {content_type}\r\n\r\n".encode("ascii"),
        blob,
        f"\r\n--{boundary}--\r\n".encode("ascii"),
    ])
    return body, f"multipart/form-data; boundary={boundary}"


def _upload_asset(key: str, blob: bytes, filename: str, content_type: str) -> str:
    body_bytes, multipart_ct = _multipart_file(blob, filename, content_type)
    status, _, body = network.request(
        "POST",
        UPLOAD_URL,
        headers={
            "x-api-key": key,
            "Content-Type": multipart_ct,
            "User-Agent": USER_AGENT,
        },
        data=body_bytes,
        timeout=180,
    )
    text = body.decode(errors="replace")
    if not 200 <= status < 300:
        if _is_clear_no(status, text):
            raise Refused(f"HTTP {status} from {UPLOAD_URL}: {text[:400]}")
        raise network.HttpError(status, UPLOAD_URL, text)
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise RuntimeError(f"HeyGen asset upload returned non-JSON: {text[:300]}") from exc
    data_obj = parsed.get("data") if isinstance(parsed, dict) and isinstance(parsed.get("data"), dict) else parsed
    asset_id = (
        data_obj.get("asset_id")
        or data_obj.get("id")
        or data_obj.get("assetId")
        if isinstance(data_obj, dict)
        else None
    )
    if not asset_id:
        raise RuntimeError(f"HeyGen asset upload response missing asset_id: {text[:300]}")
    return str(asset_id)


def prepare(record: dict, job: dict) -> dict:
    """Build the deterministic HeyGen Avatar 6 request record (paths + hashes, zero raw bytes)."""
    params = record.get("params") or {}
    resolution = str(job.get("resolution") or params.get("resolution", "1080p")).strip().lower()
    seconds = float(job.get("seconds") or 10.0)
    motion_prompt = str(job.get("prompt") or job.get("motion_prompt") or "").strip()[:MAX_MOTION_PROMPT]
    motion_expressiveness = str(job.get("motion_expressiveness") or job.get("expressiveness") or "").strip()

    audio_ref = job.get("audio")
    audio = (
        {"file": audio_ref["file"], "sha256": audio_ref["sha256"]}
        if isinstance(audio_ref, dict) and audio_ref.get("file")
        else None
    )
    pics = [
        {"file": p["file"], "sha256": p["sha256"], "role": p.get("role", "reference")}
        for p in (job.get("pictures") or ())
        if isinstance(p, dict) and p.get("file")
    ]
    frame = job.get("frame")
    if isinstance(frame, dict) and frame.get("file"):
        pics = [{"file": frame["file"], "sha256": frame["sha256"], "role": "reference"}, *pics]
    # HeyGen Avatar 6 accepts one primary reference image
    pics = pics[:1]

    vid_ref = job.get("video")
    video = (
        {"file": vid_ref["file"], "sha256": vid_ref["sha256"]}
        if isinstance(vid_ref, dict) and vid_ref.get("file")
        else None
    )

    request: dict = {
        "model": str(record.get("api_id") or record["name"]),
        "resolution": resolution,
        "seconds": round(seconds, 3),
        "audio": audio,
        "pictures": pics,
        **({"video": video} if video else {}),
        **({"motion_guide": dict(job["motion_guide"])} if isinstance(job.get("motion_guide"), dict) else {}),
        **({"motion_prompt": motion_prompt} if motion_prompt else {}),
        **({"motion_expressiveness": motion_expressiveness} if motion_expressiveness and motion_expressiveness != "default" else {}),
        **({"shape": job["shape"]} if job.get("shape") else {}),
    }
    return _sized(record, request)


def weigh(record: dict, request: dict, folder: Path) -> dict | None:
    """Measure bound portrait pictures as they will leave."""
    bound = _bound(request)
    if not bound:
        return None
    return pictures.weight(folder, bound)


def cost(record: dict, request: dict, usage: dict | None = None) -> dict:
    """Compute list estimate or metered USD cost billed per whole second at the chosen resolution."""
    read = str(record.get("price_read", ""))
    resolution = str(request.get("resolution") or "1080p").lower()
    rates = record.get("usd_per_second") or {}
    per_sec = float(rates.get(resolution) or next(iter(rates.values()), 0.10))

    if usage:
        if usage.get("usd") is not None:
            return {"usd": round(float(usage["usd"]), 4), "basis": "metered", "read": read}
        if usage.get("seconds") is not None:
            billed_s = max(1, math.ceil(float(usage["seconds"])))
            return {"usd": round(billed_s * per_sec, 4), "basis": "metered", "read": read}

    est_s = max(1, math.ceil(float(request.get("seconds") or 10.0)))
    return {"usd": round(est_s * per_sec, 4), "basis": "list", "read": read}


def submit(record: dict, request: dict, folder: Path) -> dict:
    """Verify local media, upload assets via `POST /v3/assets`, and submit one Avatar 6 job once."""
    try:
        key = _api_key()
        audio_blob = _read_checked(folder, request.get("audio"), "audio")
        audio_blob, ending = personal.clip(folder / request["audio"]["file"], audio_blob)
        audio_name = personal.plain_name(ending, sound=True)
        audio_ctype = _media_content_type(request["audio"]["file"], _AUDIO_CONTENT_TYPES, "audio/wav")

        prepared_images: list[tuple[bytes, str, str]] = []
        for pic, limit in _bound(request):
            blob, content_type, _ = pictures.read(folder, pic, limit)
            pic_name = Path(pic["file"]).name
            if content_type == "image/jpeg" and Path(pic_name).suffix.lower() not in (".jpg", ".jpeg"):
                pic_name = f"{Path(pic_name).stem}.jpg"
            prepared_images.append((blob, pic_name, content_type))

        video_blob: bytes | None = None
        video_name = "reference.mp4"
        video_ctype = "video/mp4"
        if request.get("video"):
            video_blob = _read_checked(folder, request["video"], "reference_video")
            video_blob, ending = personal.clip(folder / request["video"]["file"], video_blob)
            video_name = personal.plain_name(ending)
            video_ctype = _media_content_type(request["video"]["file"], _VIDEO_CONTENT_TYPES, "video/mp4")

        if not prepared_images and video_blob is None:
            raise Refused("HeyGen Avatar 6 requires a portrait reference image or a reference video")
    except Refused:
        raise
    except Exception as exc:
        raise Refused(
            f"{type(exc).__name__}: {exc}" if not isinstance(exc, (OSError, RuntimeError, ValueError)) else str(exc)
        ) from None

    audio_asset_id = _upload_asset(key, audio_blob, audio_name, audio_ctype)
    ref_images_payload: list[dict] = []
    for img_blob, img_name, img_ct in prepared_images:
        img_asset_id = _upload_asset(key, img_blob, img_name, img_ct)
        ref_images_payload.append({"type": "asset_id", "asset_id": img_asset_id})
    ref_videos_payload: list[dict] = []
    if video_blob is not None:
        video_asset_id = _upload_asset(key, video_blob, video_name, video_ctype)
        ref_videos_payload.append({"type": "asset_id", "asset_id": video_asset_id})

    payload: dict = {
        "model": request["model"],
        "audio": {"type": "asset_id", "asset_id": audio_asset_id},
        "resolution": request.get("resolution", "1080p"),
    }
    if ref_images_payload:
        payload["reference_images"] = ref_images_payload
    if ref_videos_payload:
        payload["reference_videos"] = ref_videos_payload
    if request.get("motion_prompt"):
        payload["motion_prompt"] = str(request["motion_prompt"])[:MAX_MOTION_PROMPT]
    expr = str(request.get("motion_expressiveness") or request.get("expressiveness") or "").strip().lower()
    if expr and expr != "default":
        payload["motion_expressiveness"] = {"low": "less", "high": "more"}.get(expr, expr)

    headers = {
        "x-api-key": key,
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "Idempotency-Key": _idempotency_key(request),
    }
    try:
        got = network.call(
            "POST",
            f"{API_BASE}/v3/models/avatars",
            headers=headers,
            payload=payload,
            timeout=180,
        )
    except network.HttpError as exc:
        if _is_clear_no(exc.status, exc.body):
            raise Refused(str(exc)) from None
        raise

    data_obj = got.get("data") if isinstance(got, dict) and isinstance(got.get("data"), dict) else got
    video_id = (
        data_obj.get("video_id") or data_obj.get("videoId") or data_obj.get("id")
        if isinstance(data_obj, dict)
        else None
    )
    if not video_id:
        raise RuntimeError(f"HeyGen Avatar 6 response missing video_id: {str(got)[:300]}")
    return {"video_id": str(video_id)}


def found(record: dict, request: dict, task: str) -> dict | None:
    """Recover a HeyGen Avatar 6 handle from a video_id without opening the network."""
    clean = str(task).strip()
    return {"video_id": clean}


def collect(record: dict, handle: dict, dest: Path) -> dict:
    """Poll HeyGen v3 video status (`GET /v3/videos/{video_id}`) and download the finished MP4 to `dest`."""
    key = _api_key()
    video_id = handle["video_id"]
    headers = {"x-api-key": key, "User-Agent": USER_AGENT}
    got = network.retry(
        lambda: network.call(
            "GET",
            f"{API_BASE}/v3/videos/{video_id}",
            headers=headers,
            timeout=60,
        )
    )
    item = got.get("data") if isinstance(got, dict) and isinstance(got.get("data"), dict) else (got if isinstance(got, dict) else {})
    raw_status = item.get("status") or item.get("state")
    status = str(raw_status).strip().lower() if raw_status is not None else ""

    duration = item.get("duration") or item.get("duration_seconds")
    usage = {"seconds": round(float(duration), 3)} if duration is not None else None

    if status in RUNNING:
        return {"state": "running", "said": str(raw_status)}
    if status in ENDED:
        err = item.get("error") or item.get("error_message") or item.get("message")
        if isinstance(err, dict):
            err = err.get("message") or err.get("detail") or json.dumps(err)
        return {
            "state": "failed",
            "usage": usage if usage is not None else {"seconds": 0},
            "error": f"HeyGen Avatar 6 {status}: {err or 'no reason given'}",
        }
    if status not in DONE:
        return {"state": "unknown", "said": str(raw_status)}

    link = item.get("video_url") or item.get("videoUrl") or item.get("url")
    if not link:
        return {
            "state": "failed",
            "usage": usage,
            "error": "HeyGen Avatar 6 completed and returned no video_url",
        }
    try:
        network.download(str(link), dest, headers={"User-Agent": USER_AGENT})
    except RuntimeError as exc:
        if re.search(r"HTTP (403|404|410)\b", str(exc)):
            return {
                "state": "failed",
                "usage": usage,
                "error": f"HeyGen video link has ended: {exc}",
            }
        raise
    return {"state": "done", "usage": usage}
