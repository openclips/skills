"""Google Gemini, for the platform core:
- Reading models (`text`): look at pictures and answer with one JSON object.
- Voice TTS models (`voice`): speak a script via Gemini Interactions API into a 48 kHz mono WAV.
- Omni clip models (`video`): film a clip with its own sound via the Interactions API, started on
  a first frame. A job is a clip when it says its length (`seconds`).

Stands on the core's one HTTP boundary (`adapters/network.py`) and its credentials (`adapters/env.py`),
so a test that closes that boundary closes this adapter too. A request is answered in one
exchange: the answer itself is the handle, and `collect` writes it down. The request is
sent once and never tried again here, because the provider may have read it. A clip's answer
names a file of the provider's, and `collect` fetches it once the provider says that it is ready.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
import time
import wave
from pathlib import Path

import numpy as np

from adapters import audio as audio_adapter, env, network, personal, pictures
from adapters.providers import Refused, said_no

API = "https://generativelanguage.googleapis.com/v1beta"
UPLOAD_API = "https://generativelanguage.googleapis.com/upload/v1beta/files"
KEY = "GOOGLE_API_KEY"
DONE = "STOP"   # the one way an answer ends whole
GEMINI_PCM_SR = 24000
INLINE_VIDEO_MAX_BYTES = 18 * 1024 * 1024   # videos up to 18 MB go inline; larger clips use Google Files resumable upload
DEFAULT_VIDEO_TOKENS_PER_SECOND = 300       # conservative Gemini video token estimate when metered usage is not yet known
FILE_POLL_S = 120.0                         # max seconds to wait for an uploaded reference video to turn ACTIVE

# An Omni clip. The request blocks until the clip is made, up to `CLIP_S` seconds.
CLIP_S = 1800
FIRST = "[# Sources <FIRST_FRAME>@Image1]"
CLIP_ANSWERED = ("completed", "succeeded")   # the statuses of an answer that holds the made clip
FILE_READY, FILE_FAILED, FILE_RUNNING = "ACTIVE", "FAILED", "PROCESSING"   # any other state is not known here

# The answers to the one request that are a clear no: nothing was read into an answer, and
# nothing is owed. An answer is one only when it has a status of this table AND is the provider's
# own error object, `{"error": {"code": ..., "message": ..., "status": ...}}`: the form of an
# error of Google's APIs by its API design guide ("Errors", the JSON of `google.rpc.Status`). The
# guide was not read again for this table, and no refusal of this model is on record here yet:
# the first one that is seen goes into `docs/models.md`. Not a clear no, so the job is uncertain
# and a person looks: every 5xx, a 408 or a 409, and a 4xx with no such object.
CLEAR_NO = {
    400: "the request is refused: INVALID_ARGUMENT or FAILED_PRECONDITION",
    401: "the key is not accepted",
    403: "the key may not use this model: PERMISSION_DENIED",
    404: "no such model: NOT_FOUND",
    429: "the quota is used up: RESOURCE_EXHAUSTED",
}


def _is_voice(record: dict, request_or_job: dict | None = None) -> bool:
    if isinstance(request_or_job, dict) and request_or_job.get("kind") == "voice":
        return True
    return "voice" in (record.get("does") or ()) and "audio_tokens_per_second" in record


def _resolve_voice(record: dict, requested: str | None) -> str:
    voices = record.get("voices") or {}
    raw = str(requested or "").strip()
    if not raw:
        return str(voices.get("male") or next(iter(voices.values()), "Charon"))
    if raw.lower() in voices:
        return str(voices[raw.lower()])
    return raw


def _extract_audio_b64(node) -> str:
    """Locate base64 audio data nested anywhere inside a Gemini Interactions API response."""
    if isinstance(node, dict):
        mime = str(node.get("mime_type") or node.get("mimeType") or "")
        if isinstance(node.get("data"), str) and (node.get("type") == "audio" or mime.startswith("audio/")):
            return node["data"]
        node = list(node.values())
    if isinstance(node, list):
        return next((found for child in node if (found := _extract_audio_b64(child))), "")
    return ""


def _upsample_2x_sinc(samples: np.ndarray, *, half_taps: int = 16) -> np.ndarray:
    """Band-limited 2x upsampling via symmetric Blackman-windowed half-band sinc kernel in pure NumPy.

    Preserves original samples verbatim at even indices and reconstructs half-sample midpoints at odd
    indices without the high-frequency aliasing / metallic sheen of linear interpolation.
    """
    n = len(samples)
    if n <= 1:
        return samples.copy()
    k = np.arange(-half_taps + 1, half_taps + 1, dtype=np.float64) - 0.5
    kernel = np.sinc(k) * np.blackman(len(k))
    kernel /= float(np.sum(kernel))
    padded = np.pad(samples, (half_taps - 1, half_taps), mode="edge")
    # Odd sample at i+0.5 aligns padded[i .. i + 2*half_taps - 1] with reversed convolution kernel
    windows = np.lib.stride_tricks.sliding_window_view(padded, len(kernel))
    mids = windows[:n] @ kernel
    out = np.empty(n * 2, dtype=np.float64)
    out[0::2] = samples
    out[1::2] = mids
    return out


def _pcm24_to_wav48(raw_pcm: bytes, dest: Path) -> None:
    """Upsample headerless 24 kHz mono 16-bit PCM to 48 kHz mono 16-bit WAV via windowed sinc."""
    if len(raw_pcm) % 2:
        raw_pcm = raw_pcm[:-1]
    samples = np.frombuffer(raw_pcm, dtype="<i2").astype(np.float64) / 32768.0
    up = _upsample_2x_sinc(samples) if len(samples) > 1 else samples
    pcm16 = (np.clip(up, -1.0, 1.0) * 32767.0).astype("<i2")
    with wave.open(str(dest), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(audio_adapter.SR)
        w.writeframes(pcm16.tobytes())


def _apply_wav_speed(path: Path, speed: float) -> None:
    """Apply pitch-preserving FFmpeg `atempo` speed adjustment in place on a 48 kHz mono WAV."""
    rate = float(speed)
    if abs(rate - 1.0) <= 0.01:
        return
    # Chain FFmpeg atempo stages so any valid [0.5, 2.0] (or beyond) factor is exact.
    stages: list[float] = []
    rem = rate
    while rem > 2.0:
        stages.append(2.0)
        rem /= 2.0
    while rem < 0.5:
        stages.append(0.5)
        rem /= 0.5
    stages.append(rem)
    flt = ",".join(f"atempo={s:.4f}" for s in stages)
    tmp_in = path.with_suffix(".speed.src.wav")
    path.replace(tmp_in)
    try:
        audio_adapter._run_ffmpeg([
            "-y", "-v", "error", "-i", str(tmp_in), "-vn",
            "-af", flt,
            "-ac", "1", "-ar", str(audio_adapter.SR), "-c:a", "pcm_s16le", "-f", "wav", str(path),
        ])
    finally:
        tmp_in.unlink(missing_ok=True)


def prepare(record: dict, job: dict) -> dict:
    """The request as it will be sent, with each picture/video as its path and fingerprint."""
    if "seconds" in job and "video" in (record.get("does") or ()):
        frame = job.get("frame")
        return {"kind": "clip", "model": record.get("api_id", record["name"]), "prompt": job["prompt"],
                "frame": {"file": frame["file"], "sha256": frame["sha256"]} if frame else None,
                "shape": job["shape"], "resolution": job["resolution"], "seconds": job["seconds"],
                "max_output_tokens": record["params"]["max_output_tokens"]}
    if _is_voice(record, job):
        params = record.get("params") or {}
        req = {
            "kind": "voice",
            "model": record.get("api_id", record["name"]),
            "text": str(job.get("prompt") or ""),
            "voice_id": _resolve_voice(record, job.get("voice_id")),
            "language": str(job.get("language") or "en"),
        }
        style = str(job.get("delivery") or "").strip()
        dialect = str(job.get("dialect") or "").strip()
        if dialect and dialect.lower() not in style.lower():
            # This model takes its direction in words, so the dialect is said there.
            cue = f"Speak in {dialect} dialect."
            style = f"{style.rstrip('.')}. {cue}" if style else cue
        if style:
            req["style"] = style
        raw_speed = job.get("speed") if job.get("speed") is not None else params.get("speed")
        if raw_speed is not None and abs(float(raw_speed) - 1.0) > 1e-4:
            req["speed"] = round(float(raw_speed), 3)
        return req
    req = {"model": record.get("api_id", record["name"]), "system": job["system"], "text": job["prompt"],
           "pictures": [{"file": p["file"], "sha256": p["sha256"]} for p in job.get("pictures") or ()],
           "schema": job["schema"], "max_tokens": job["tokens"], "thinking": record["params"]["thinking"]}
    if job.get("videos"):
        req["videos"] = [
            {
                "file": v["file"],
                "sha256": v["sha256"],
                **({"seconds": float(v["seconds"])} if v.get("seconds") is not None else {}),
            }
            for v in job["videos"]
        ]
    return req


def cost(record: dict, request: dict, usage: dict | None = None) -> dict:
    """With the provider's usage, what the call cost. Without it, an upper-bound list estimate."""
    price = _price(record)
    if request.get("kind") == "clip":
        if usage and usage.get("video"):
            usd = (usage["video"] * price["video"] + usage["in"] * price["in"] + usage["other"] * price["text"]) / 1_000_000
            return {"usd": math.ceil(usd * 10_000) / 10_000, "basis": "metered", "read": str(record["price_read"])}
        usd = record["usd_per_second"][request["resolution"]] * request["seconds"]
        return {"usd": round(usd, 4), "basis": "list", "read": str(record["price_read"])}
    if _is_voice(record, request):
        if usage:
            tokens_in, tokens_out, basis = int(usage.get("in") or 0), int(usage.get("out") or 0), "metered"
        else:
            text = str(request.get("text") or "")
            style = str(request.get("style") or "")
            tokens_in = math.ceil(len((text + style).encode("utf-8")) / 2)
            # Conservative speaking rate floor (8 chars/s) so estimates are never understated.
            est_seconds = max(2.0, len(text) / 8.0)
            tokens_out = math.ceil(est_seconds * float(record["audio_tokens_per_second"]))
            basis = "list"
        usd = (tokens_in * price["in"] + tokens_out * price["out"]) / 1_000_000
        return {"usd": math.ceil(usd * 10_000) / 10_000, "basis": basis, "read": str(record["price_read"])}
    if usage:
        tokens_in, tokens_out, basis = usage["in"], usage["out"], "metered"
    else:
        words = json.dumps([request["system"], request["text"], request["schema"]], ensure_ascii=False).encode()
        pic_tok = (record.get("takes") or {}).get("pictures", {}).get("tokens", 1600)
        vid_tps = float(((record.get("takes") or {}).get("videos") or {}).get("tokens_per_second", DEFAULT_VIDEO_TOKENS_PER_SECOND))
        vid_tokens = sum(math.ceil(max(10.0, float(v.get("seconds") or 60.0)) * vid_tps) for v in request.get("videos") or ())
        tokens_in = math.ceil(len(words) / 2) + len(request.get("pictures") or ()) * pic_tok + vid_tokens
        tokens_out, basis = request["max_tokens"], "list"
    usd = (tokens_in * price["in"] + tokens_out * price["out"]) / 1_000_000
    return {"usd": math.ceil(usd * 10_000) / 10_000, "basis": basis, "read": str(record["price_read"])}


def _header_ci(headers: dict, name: str) -> str:
    low = name.lower()
    for k, v in (headers or {}).items():
        if str(k).lower() == low:
            return str(v)
    return ""


def _upload_file(blob: bytes, mime: str, display_name: str, key: str) -> str:
    """Upload a media blob via Google Files API resumable protocol and wait until ACTIVE."""
    init_headers = {
        "x-goog-api-key": key,
        "X-Goog-Upload-Protocol": "resumable",
        "X-Goog-Upload-Command": "start",
        "X-Goog-Upload-Header-Content-Length": str(len(blob)),
        "X-Goog-Upload-Header-Content-Type": mime,
        "Content-Type": "application/json",
    }
    meta_bytes = json.dumps({"file": {"display_name": display_name}}).encode("utf-8")
    status, resp_hdrs, resp_body = network.request(
        "POST", f"{UPLOAD_API}?uploadType=resumable", headers=init_headers, data=meta_bytes, timeout=60,
    )
    if not 200 <= status < 300:
        err = resp_body.decode(errors="replace")
        if said_no(status, err, CLEAR_NO):
            raise Refused(f"HTTP {status} from {UPLOAD_API}: {err[:400]}")
        raise network.HttpError(status, UPLOAD_API, err)
    upload_url = _header_ci(resp_hdrs, "x-goog-upload-url")
    if not upload_url:
        raise RuntimeError("Google Files API upload initiation returned no x-goog-upload-url header")

    up_headers = {
        "Content-Length": str(len(blob)),
        "X-Goog-Upload-Offset": "0",
        "X-Goog-Upload-Command": "upload, finalize",
        "Content-Type": mime,
    }
    status, _, up_body = network.request("POST", upload_url, headers=up_headers, data=blob, timeout=600)
    if not 200 <= status < 300:
        err = up_body.decode(errors="replace")
        if said_no(status, err, CLEAR_NO):
            raise Refused(f"HTTP {status} from Google file upload: {err[:400]}")
        raise network.HttpError(status, upload_url, err)
    parsed = json.loads(up_body.decode("utf-8")) if up_body.strip() else {}
    info = parsed.get("file") if isinstance(parsed.get("file"), dict) else parsed
    file_name = str(info.get("name") or "")
    file_uri = str(info.get("uri") or "")
    state = info["state"].get("name", "") if isinstance(info.get("state"), dict) else str(info.get("state") or "")
    if not file_uri:
        raise RuntimeError(f"Google Files API returned no file URI: {json.dumps(parsed)[:300]}")

    deadline = time.monotonic() + FILE_POLL_S
    while state == FILE_RUNNING and file_name and time.monotonic() < deadline:
        time.sleep(2.0)
        got = network.retry(
            lambda: network.call("GET", f"{API}/{file_name}", headers={"x-goog-api-key": key}, timeout=60)
        )
        state = got["state"].get("name", "") if isinstance(got.get("state"), dict) else str(got.get("state") or "")
        file_uri = str(got.get("uri") or file_uri)
    if state == FILE_FAILED:
        raise Refused(f"Google Files API failed to process uploaded video {display_name}")
    if state and state != FILE_READY:
        raise RuntimeError(f"Uploaded video {display_name} stayed in state {state!r}")
    return file_uri


def _video_part(folder: Path, video: dict, key: str) -> dict:
    """Prepare one video part (`inlineData` <= 18 MB or `fileData` via resumable upload) after checksum verification."""
    path = folder / video["file"]
    blob = path.read_bytes()
    if hashlib.sha256(blob).hexdigest() != video["sha256"]:
        raise ValueError(f"{video['file']} changed after its estimate was approved")
    blob, _ = personal.clip(path, blob)
    mime = network.media_type(path)
    if len(blob) <= INLINE_VIDEO_MAX_BYTES:
        return {"inlineData": {"mimeType": mime, "data": base64.b64encode(blob).decode()}}
    uri = _upload_file(blob, mime, path.name, key)
    return {"fileData": {"mimeType": mime, "fileUri": uri}}


def submit(record: dict, request: dict, folder: Path) -> dict:
    if request.get("kind") == "clip":
        return _submit_clip(request, folder)
    if _is_voice(record, request):
        return _submit_voice(record, request, folder)
    try:
        key = env.require(KEY)   # a missing key is a clear no: nothing has left
        parts = [{"inlineData": _bytes(folder, p)} for p in request.get("pictures") or ()]
        for video in request.get("videos") or ():
            parts.append(_video_part(folder, video, key))
    except Refused:
        raise
    except (OSError, RuntimeError, ValueError) as e:
        raise Refused(str(e)) from None
    body = {"systemInstruction": {"parts": [{"text": request["system"]}]},
            "contents": [{"role": "user", "parts": [*parts, {"text": request["text"]}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseJsonSchema": request["schema"],
                                 "maxOutputTokens": request["max_tokens"],
                                 "thinkingConfig": {"thinkingLevel": request["thinking"]}}}
    try:
        got = network.call("POST", f"{API}/models/{request['model']}:generateContent", payload=body, timeout=600,
                           headers={"x-goog-api-key": key})
    except network.HttpError as e:
        if said_no(e.status, e.body, CLEAR_NO):   # the provider read the request and refused it
            raise Refused(str(e)) from None
        raise   # anything else does not say whether the request was read
    found = (got.get("candidates") or [{}])[0]
    usage = got.get("usageMetadata") or {}
    text = "".join(p.get("text", "") for p in (found.get("content") or {}).get("parts") or () if not p.get("thought"))
    return {"text": text, "finish": found.get("finishReason") or str(got.get("promptFeedback") or "no answer"),
            "usage": {"in": int(usage.get("promptTokenCount") or 0),
                      "out": int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)}}


def analyze_video(
    video_path: Path,
    *,
    system: str,
    prompt: str,
    schema: dict,
    record: dict | None = None,
    model: str = "gemini-4-argon",
    max_tokens: int = 8192,
    thinking: str = "low",
    seconds: float | None = None,
    extra_videos: list[tuple[Path, float | None]] = (),
) -> dict:
    """Analyze one or more local MP4 videos with Gemini multimodal reading and return parsed JSON + metered cost.

    Routes strictly through `submit` and `adapters/network.py` so offline tests mock network calls cleanly.
    """
    primary = Path(video_path).resolve()
    all_paths: list[tuple[Path, float | None]] = [(primary, seconds), *((Path(p).resolve(), s) for p, s in extra_videos)]
    folder = primary.parent
    videos_spec: list[dict] = []
    for path, dur in all_paths:
        if not path.is_file():
            raise Refused(f"video file not found: {path}")
        blob = path.read_bytes()
        rel = str(path.relative_to(folder)) if str(path).startswith(str(folder)) else str(path)
        entry: dict = {"file": rel, "sha256": hashlib.sha256(blob).hexdigest()}
        if dur is not None:
            entry["seconds"] = float(dur)
        videos_spec.append(entry)

    rec = record or {
        "name": model,
        "api_id": model,
        "usd_per_mtok": {"in": 4.0, "out": 20.0},
        "price_read": "2026-12-01",
        "params": {"thinking": thinking, "max_tokens": max_tokens},
        "takes": {"pictures": {"max": 10, "tokens": 1600}, "videos": {"max": 2, "tokens_per_second": DEFAULT_VIDEO_TOKENS_PER_SECOND}},
    }
    req = prepare(rec, {
        "system": system,
        "prompt": prompt,
        "schema": schema,
        "tokens": max_tokens,
        "pictures": [],
        "videos": videos_spec,
    })
    handle = submit(rec, req, folder)
    if handle["finish"] != DONE:
        raise RuntimeError(f"{model} stopped early with {handle['finish']}")
    parsed = _loads_json(handle["text"])
    metered = cost(rec, req, handle.get("usage"))
    return {"answer": parsed, "usage": handle.get("usage") or {}, "usd": metered["usd"], "finish": handle["finish"]}


def analyze_images(
    image_paths: list[Path],
    *,
    system: str,
    prompt: str,
    schema: dict,
    record: dict | None = None,
    model: str = "gemini-4-argon",
    max_tokens: int = 4096,
    thinking: str = "low",
) -> dict:
    """Analyze one or more local images with Gemini multimodal reading and return parsed JSON + metered cost.

    Routes strictly through `submit` and `adapters/network.py` so offline tests mock network calls cleanly.
    """
    resolved = [Path(p).resolve() for p in image_paths if p]
    if not resolved:
        raise Refused("at least one image path is required for image analysis")
    folder = resolved[0].parent
    pictures_spec: list[dict] = []
    for path in resolved:
        if not path.is_file():
            raise Refused(f"image file not found: {path}")
        blob = path.read_bytes()
        rel = str(path.relative_to(folder)) if str(path).startswith(str(folder) + "/") else str(path)
        pictures_spec.append({"file": rel, "sha256": hashlib.sha256(blob).hexdigest()})

    rec = record or {
        "name": model,
        "api_id": model,
        "usd_per_mtok": {"in": 4.0, "out": 20.0},
        "price_read": "2026-12-01",
        "params": {"thinking": thinking, "max_tokens": max_tokens},
        "takes": {"pictures": {"max": 10, "tokens": 1600}},
    }
    req = prepare(rec, {
        "system": system,
        "prompt": prompt,
        "schema": schema,
        "tokens": max_tokens,
        "pictures": pictures_spec,
    })
    handle = submit(rec, req, folder)
    if handle["finish"] != DONE:
        raise RuntimeError(f"{model} stopped early with {handle['finish']}")
    parsed = _loads_json(handle["text"])
    metered = cost(rec, req, handle.get("usage"))
    return {"answer": parsed, "usage": handle.get("usage") or {}, "usd": metered["usd"], "finish": handle["finish"]}


def _submit_clip(request: dict, folder: Path) -> dict:
    """Film one clip. The answer comes when the clip is made, and names its file: that is the handle."""
    try:
        key = env.require(KEY)   # a missing key is a clear no: nothing has left
        parts = []
        if request["frame"]:   # the file that leaves is the file that was approved
            blob, media, _ = pictures.read(folder, request["frame"])
            parts.append({"type": "image", "mime_type": media, "data": base64.b64encode(blob).decode()})
    except (OSError, RuntimeError, ValueError) as e:
        raise Refused(str(e)) from None
    text = f"{FIRST}\n{request['prompt']}" if parts else request["prompt"]
    body = {"model": request["model"], "input": [*parts, {"type": "text", "text": text}],
            "generation_config": {"max_output_tokens": request["max_output_tokens"]},
            "response_format": {"type": "video", "delivery": "uri", "aspect_ratio": request["shape"],
                                "resolution": request["resolution"], "duration": f"{request['seconds']}s"},
            "store": True, "background": False, "stream": False}
    try:
        got = network.call("POST", f"{API}/interactions", payload=body, timeout=CLIP_S, headers={"x-goog-api-key": key})
    except network.HttpError as e:
        if said_no(e.status, e.body, CLEAR_NO):   # the provider read the request and refused it
            raise Refused(str(e)) from None
        raise   # anything else does not say whether the clip was made
    videos = [part for step in got.get("steps") or () if step.get("type") == "model_output"
              for part in step.get("content") or () if part.get("type") == "video"]
    videos += [got["output_video"]] if got.get("output_video") else []
    found = re.search(r"files/([A-Za-z0-9_-]+)", (videos[-1].get("uri") or "") if videos else "")
    handle = {"kind": "clip", "interaction": got.get("id"), "usage": _clip_usage(got.get("usage") or {})}
    if got.get("status") not in CLIP_ANSWERED or not found:   # answered, and maybe billed, with no clip
        return {**handle, "error": f"{request['model']} made no clip (status {got.get('status')}): "
                                   f"{json.dumps(got, ensure_ascii=False)[:300]}"}
    return {**handle, "file": found.group(1)}


def _clip_usage(usage: dict) -> dict:
    """The tokens of a clip's answer, by what each is priced at; empty when the answer does not say them all."""
    video = sum(x.get("tokens", 0) for x in usage.get("output_tokens_by_modality") or () if x.get("modality") == "video")
    if not video or usage.get("total_input_tokens") is None or usage.get("total_output_tokens") is None:
        return {}
    return {"video": video, "in": int(usage["total_input_tokens"]),
            "other": int(usage["total_output_tokens"]) - video + int(usage.get("total_thought_tokens") or 0)}


def _collect_clip(handle: dict, dest: Path) -> dict:
    """Where a clip's file stands, and the clip once the provider has it ready. This only reads."""
    usage = handle.get("usage") or {}
    if handle.get("error"):
        return {"state": "failed", "usage": usage, "error": handle["error"]}
    at, headers = f"{API}/files/{handle['file']}", {"x-goog-api-key": env.require(KEY)}
    try:
        got = network.retry(lambda: network.call("GET", at, headers=headers, timeout=60))
    except network.HttpError as e:
        if e.status in (403, 404):   # made and billed, and its file is gone
            return {"state": "failed", "usage": usage, "error": f"the clip's file has ended: {e}"}
        raise
    state = got["state"].get("name", "") if isinstance(got.get("state"), dict) else str(got.get("state") or "")
    if state == FILE_FAILED:
        return {"state": "failed", "usage": usage, "error": "the provider could not process the clip's file"}
    if state == FILE_RUNNING:
        return {"state": "running", "said": state}
    if state != FILE_READY:
        return {"state": "unknown", "said": state}
    network.download(f"{at}:download?alt=media", dest, headers=headers)
    return {"state": "done", "usage": usage}


_LANG_NAMES = {
    "sr": "Serbian",
    "hr": "Croatian",
    "cnr": "Montenegrin",
    "bs": "Bosnian",
    "sl": "Slovenian",
    "mk": "Macedonian",
    "de": "German",
    "fr": "French",
    "es": "Spanish",
    "it": "Italian",
    "pt": "Portuguese",
    "pl": "Polish",
    "cs": "Czech",
    "sk": "Slovak",
    "ru": "Russian",
    "uk": "Ukrainian",
    "tr": "Turkish",
    "nl": "Dutch",
    "ja": "Japanese",
    "ko": "Korean",
    "zh": "Chinese",
    "ar": "Arabic",
}


def _voice_style_prompt(request: dict) -> str:
    """Compose the voice style direction, adding native language cue for non-English scripts when omitted."""
    parts: list[str] = []
    lang = str(request.get("language") or "en").strip().lower().split("-")[0]
    raw_style = str(request.get("style") or "").strip()
    if lang and lang != "en":
        lang_name = _LANG_NAMES.get(lang, lang)
        if lang_name.lower() not in raw_style.lower():
            parts.append(f"Speak in natural native {lang_name}.")
    if raw_style:
        parts.append(raw_style)
    speed = request.get("speed")
    if speed is not None and abs(float(speed) - 1.0) > 0.01:
        s_val = float(speed)
        parts.append(
            f"Speak at a brisk, natural {s_val:.2f}x cadence with crisp transitions and minimal pauses."
            if s_val > 1.0
            else f"Speak at a calm, unhurried {s_val:.2f}x cadence."
        )
    return " ".join(p for p in parts if p)


def _submit_voice(record: dict, request: dict, folder: Path) -> dict:
    try:
        key = env.require(KEY)
    except (OSError, RuntimeError, ValueError) as e:
        raise Refused(str(e)) from None
    style = _voice_style_prompt(request)
    speed = request.get("speed")
    endpoint = str((record.get("params") or {}).get("endpoint") or "interactions").strip().lower()
    if endpoint == "generate_content":
        if style:
            lead = style.rstrip(".")
            if not lead.lower().startswith(("speak ", "say ", "read ")):
                lead = f"Say in {lead}"
            prompt_text = f"{lead}: {request['text']}"
        else:
            prompt_text = request["text"]
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": request["voice_id"]}}},
            },
        }
        url = f"{API}/models/{request['model']}:generateContent"
    else:
        item = {"type": "text", "text": request["text"],
                **({"annotations": [{"type": "speech_metadata", "style": style}]} if style else {})}
        body = {
            "model": request["model"],
            "input": [{"type": "user_input", "content": [item]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": request["voice_id"]}]},
        }
        url = f"{API}/interactions"
    try:
        got = network.call("POST", url, payload=body, timeout=600, headers={"x-goog-api-key": key})
    except network.HttpError as e:
        if said_no(e.status, e.body, CLEAR_NO):
            raise Refused(str(e)) from None
        raise
    b64 = _extract_audio_b64(got)
    if not b64:
        return {"kind": "voice", "staged": None, "error": f"{request['model']} returned no audio", "usage": {"in": 0, "out": 0}}
    raw = base64.b64decode(b64)
    digest = hashlib.sha256(raw).hexdigest()
    stage_dir = folder / ".audio_stage"
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged = stage_dir / f"{digest[:24]}.bin"
    staged.write_bytes(raw)
    usage = got.get("usage") or got.get("usageMetadata") or {}
    est_s = (len(raw) / (GEMINI_PCM_SR * 2)) if raw[:4] != b"RIFF" else max(1.0, len(raw) / (GEMINI_PCM_SR * 2))
    out_tok = int(
        usage.get("total_output_tokens")
        or usage.get("candidatesTokenCount")
        or round(est_s * float(record["audio_tokens_per_second"]))
    )
    in_tok = int(
        usage.get("total_input_tokens")
        or usage.get("promptTokenCount")
        or math.ceil(len(request["text"].encode("utf-8")) / 2)
    )
    return {
        "kind": "voice",
        "staged": str(staged),
        "sha256": digest,
        **({"speed": round(float(speed), 3)} if speed is not None and abs(float(speed) - 1.0) > 0.01 else {}),
        "usage": {"in": in_tok, "out": out_tok},
    }


def _loads_json(text: str) -> dict:
    """The first JSON object in a model's answer, whatever stands before or after it. A backslash
    that starts no JSON escape was copied from a page (markdown writes `\\-`), so it is read as
    a backslash; a line break inside a string is read as one."""
    start = text.index("{")
    for body in (text, text[:start] + re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", text[start:])):
        try:
            return json.JSONDecoder(strict=False).raw_decode(body, start)[0]
        except ValueError:
            continue
    raise ValueError("not JSON")


def collect(record: dict, handle: dict, dest: Path) -> dict:
    """Write the answer down. An answer that ended early, or that is no JSON object, failed, and
    its tokens were still billed."""
    if handle.get("kind") == "clip":
        return _collect_clip(handle, dest)
    if handle.get("kind") == "voice":
        if not handle.get("staged"):
            return {"state": "failed", "usage": handle.get("usage"), "error": handle.get("error") or "the model returned no audio"}
        staged = Path(handle["staged"])
        raw = staged.read_bytes()
        if hashlib.sha256(raw).hexdigest() != handle["sha256"]:
            raise RuntimeError("staged audio bytes do not match their recorded checksum")
        dest.parent.mkdir(parents=True, exist_ok=True)
        if raw[:4] == b"RIFF" and raw[8:12] == b"WAVE":
            # Ensure 48 kHz mono 16-bit WAV (Gemini 3.8 TTS returns 24 kHz WAV).
            with wave.open(io.BytesIO(raw), "rb") as wf:
                ch, sw, sr = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
                frames = wf.readframes(wf.getnframes())
            if (ch, sw, sr) == (1, 2, audio_adapter.SR):
                dest.write_bytes(raw)
            elif (ch, sw, sr) == (1, 2, GEMINI_PCM_SR):
                _pcm24_to_wav48(frames, dest)
            else:
                tmp_src = dest.with_suffix(".wav.src")
                tmp_src.write_bytes(raw)
                try:
                    audio_adapter.transcode_wav(tmp_src, dest)
                finally:
                    tmp_src.unlink(missing_ok=True)
        else:
            _pcm24_to_wav48(raw, dest)
        if handle.get("time_stretch") and handle.get("speed") is not None and abs(float(handle["speed"]) - 1.0) > 0.01:
            _apply_wav_speed(dest, float(handle["speed"]))
        try:
            staged.unlink(missing_ok=True)
            if staged.parent.name == ".audio_stage" and not any(staged.parent.iterdir()):
                staged.parent.rmdir()
        except OSError:
            pass
        return {"state": "done", "usage": handle.get("usage")}
    if handle["finish"] != DONE:
        return {"state": "failed", "usage": handle["usage"], "error": f"the model stopped with {handle['finish']}"}
    try:
        answer = _loads_json(handle["text"])
    except ValueError:
        return {"state": "failed", "usage": handle["usage"], "error": "the model's answer is no JSON object"}
    dest.write_text(json.dumps(answer, ensure_ascii=False, indent=2) + "\n")
    return {"state": "done", "usage": handle["usage"]}


def _price(record: dict) -> dict:
    """The price per million tokens today: a dated change that has started replaces the list price."""
    price, today = record["usd_per_mtok"], time.strftime("%Y-%m-%d", time.gmtime())
    for change in sorted(record.get("price_changes") or (), key=lambda c: str(c["from"])):
        if str(change["from"]) <= today:
            price = change
    return price


def _bytes(folder: Path, picture: dict) -> dict:
    """A picture as the request carries it: the file that was approved, without the place it was taken at."""
    blob = (folder / picture["file"]).read_bytes()
    if hashlib.sha256(blob).hexdigest() != picture["sha256"]:
        raise ValueError(f"{picture['file']} changed after its estimate was approved")
    blob = personal.picture(blob)
    return {"mimeType": pictures.kind(blob, folder / picture["file"]), "data": base64.b64encode(blob).decode()}
