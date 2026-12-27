"""BytePlus ModelArk, for the platform core: Seedream pictures and Seedance clips.

It stands on the core's one HTTP boundary (`adapters/network.py`) and credentials
(`adapters/env.py`), so a test that closes that boundary closes this adapter too. A picture's
request is answered in one exchange: the answer holds the picture's link, and that link is the
handle. A clip is a task: the answer to the one request is the task's id, which is the handle,
and `collect` asks for the task until it has ended.

A job is a clip when it says its length (`seconds`). Its request names each bound picture and its
first frame by path and fingerprint, and `submit` reads the bytes, once they are checked. A
picture that is larger than the model's record allows leaves as a smaller copy
(`adapters/pictures.py`), and `weigh` says how large the request is, for the estimate.

Which answers to the one request are a clear no is said in `CLEAR_NO`, and which states of a
task this file knows in `RUNNING`, `DONE` and `ENDED`. Everything else is left open on purpose:
an answer that is no clear no leaves the job uncertain, and a state that is not known here stops
for a person after the time that the gate states.
"""
from __future__ import annotations

import base64
import hashlib
import math
import re
from pathlib import Path

from adapters import env, network, personal, pictures
from adapters.providers import Refused, said_no

API = "https://ark.ap-southeast.bytepluses.com/api/v3"
KEY = "BYTEPLUS_API_KEY"
SEED_AUDIO_DEFAULT_MODEL = "dola-seed-audio-1-5-261128"

# Task lifecycle states observed from live BytePlus ModelArk generation tasks:
# terminal states (`succeeded`, `failed`, `canceled`, `cancelled`, `expired`) and active
# states (`queued`, `running`). Any unrecognized status is preserved in `task.said`, polled up
# to the gate timeout, and then paused for human settlement rather than guessing billing state.
RUNNING = ("queued", "running")
ENDED = ("failed", "canceled", "cancelled", "expired")   # a task that ended with no clip
DONE = "succeeded"

# The answers to the one request that are a clear no: nothing was started, and nothing is owed.
# An answer is one only when it has a status of this table AND is the provider's own error object,
# `{"error": {"code": ..., "message": ...}}`: then the provider's API read the request and refused
# it before it made a task.
# Source, and its limits. Observed behavior: a provider refusal comes with its own code and
# words and costs nothing (for example `InputImageSensitiveContentDetected.PrivacyInformation`,
# "the input image may contain real person"; `docs/models.md`). That record kept the code and the words, and neither the HTTP
# status nor the body's form: the form above is the one in which a task's own `error` comes back
# (`_task`), and the statuses are what HTTP itself says of each (a request that is malformed, not
# let in, not allowed, not routed, or over a rate limit). The provider's list of error codes
# was NOT read for this table (its pages need a browser). So the table is this project's
# reading, made to err one way only: what is not surely a no is left uncertain, and a person
# looks. A 429 ends the job as refused and is not sent again by itself, though nothing started:
# to ask again is a new yes.
# Not a clear no: every 5xx, a 408 or a 409, a 4xx from something between us and the provider
# (a gateway's page, a proxy's 413), and a 2xx that holds no task id or no picture.
CLEAR_NO = {
    400: "the request, its words or one of its pictures is refused",
    401: "the key is not accepted",
    403: "the account may not use this model",
    404: "the account has no such model or endpoint",
    429: "too many requests, or the account's quota is used up",
}


def _headers() -> dict:
    return {"Authorization": "Bearer " + env.require(KEY)}


def _image_body(prompt: str, rec: dict, *, ratio: str, refs=()) -> dict:
    """The request for one Seedream still. `refs` are the pictures that guide it, each as the
    request carries it: a path/fingerprint record or a data URL. The registry holds the sizes
    the model makes."""
    refs = list(refs)
    if len(refs) > rec["max_refs"]:
        raise ValueError(f"{len(refs)} references; this model takes at most {rec['max_refs']}")
    return {"model": rec["api_id"], "prompt": prompt, "size": rec["makes"]["sizes"][ratio], "response_format": "url",
            "output_format": rec["makes"]["format"], "watermark": False, **({"image": refs} if refs else {})}


def _image_send(body: dict) -> str:
    """Send one still's request, once -> the link of the picture. This is the paid call."""
    item = (network.call("POST", f"{API}/images/generations", headers=_headers(), payload=body, timeout=180).get("data") or [{}])[0]
    if not item.get("url"):
        raise RuntimeError("Seedream returned no image")
    return item["url"]


def _image_fetch(url: str, out: Path) -> Path:
    """Save a picture that is already paid for. A broken transfer is tried again."""
    return network.download(url, out, headers={"User-Agent": "Mozilla/5.0"})


def _is_sfx_record(record: dict) -> bool:
    does = record.get("does") or ()
    return "sfx" in does or "audio_sfx" in does


def _is_sfx_request(request: dict) -> bool:
    return request.get("kind") == "sfx"


def _sfx_request(record: dict, job: dict) -> dict:
    """Build the Money-Gate request record for a Seed Audio 1.5 text-to-SFX or video-to-audio foley job."""
    req: dict = {
        "kind": "sfx",
        "model": record["api_id"],
        "prompt": job["prompt"],
        "seconds": float(job.get("seconds") or 5),
    }
    if isinstance(job.get("video"), dict) and job["video"].get("file"):
        req["video"] = {"file": job["video"]["file"], "sha256": job["video"]["sha256"]}
    elif isinstance(job.get("video_url"), str) and job["video_url"].strip():
        req["video_url"] = job["video_url"].strip()
    if isinstance(job.get("audio"), dict) and job["audio"].get("file"):
        req["audio"] = {"file": job["audio"]["file"], "sha256": job["audio"]["sha256"]}
    return req


def prepare(record: dict, job: dict) -> dict:
    if _is_sfx_record(record) or job.get("kind") == "sfx":
        return _sfx_request(record, job)
    if "seconds" in job:
        return _sized(record, _clip(record, job))
    return _sized(record, _image_body(job["prompt"], record, ratio=job["shape"],
                                      refs=[{"file": p["file"], "sha256": p["sha256"]} for p in job.get("pictures") or ()]))


SENT = "pictures_sent"   # the key of a request on record that says how large its pictures leave; it is no part of what is sent


def _sized(record: dict, request: dict) -> dict:
    """A request with the limits that its pictures are sent under, when the record has any. They
    stand in the request on record, so another limit is another request and another estimate."""
    bound = pictures.limits(record)
    first = pictures.limits(record, first_frame=True)
    rules = {**({"side": bound[0]} if bound[0] else {}), **({"bytes": bound[1]} if bound[1] else {}),
             **({"first_frame": {"side": first[0], "bytes": first[1]}} if first != bound else {})}
    return {**request, SENT: rules} if rules and _bound(request) else request


def _bound(request: dict) -> list[tuple[dict, tuple]]:
    """Each picture of a request, with the limits that it is sent under."""
    if _is_sfx_request(request):
        return []
    rules = request.get(SENT) or {}
    plain = (rules.get("side"), rules.get("bytes"))
    first = (rules["first_frame"].get("side"), rules["first_frame"].get("bytes")) if "first_frame" in rules else plain
    if "duration" not in request:
        return [(p, plain) for p in request.get("image") or ()]
    return [(part["image_url"], first if part.get("role") in ("first_frame", "last_frame") else plain)
            for part in request["content"] if part.get("type") == "image_url"]


def weigh(record: dict, request: dict, folder: Path) -> dict | None:
    """How large the request is as it leaves, and what each bound picture leaves as. None for a
    request that binds nothing: its words are all of it."""
    bound = _bound(request)
    if not bound:
        return None
    return pictures.weight(folder, bound)


def found(record: dict, request: dict, task: str) -> dict | None:
    """The handle of a task that a person found in the provider's own list, by its id. Only a
    clip is a task: a picture is answered in one exchange, and nothing of it can be looked up."""
    return {"task_id": task} if "duration" in request else None


def _clip(record: dict, job: dict) -> dict:
    """The request for one clip. With a first frame the clip keeps that picture's shape, so the
    ratio is `adaptive`, the one value that Seedance 2.5 takes then. Native audio is enabled when
    `generate_audio: True` or `audio_mode: 'native'` is requested."""
    content = [{"type": "text", "text": job["prompt"]}]
    content += [{"type": "image_url", "image_url": {"file": p["file"], "sha256": p["sha256"]}, "role": "reference_image"}
                for p in job.get("pictures") or ()]
    frame = job.get("frame")
    if frame:
        content.append({"type": "image_url", "image_url": {"file": frame["file"], "sha256": frame["sha256"]}, "role": "first_frame"})
    end_frame = job.get("end_frame")
    if end_frame:
        content.append({"type": "image_url", "image_url": {"file": end_frame["file"], "sha256": end_frame["sha256"]}, "role": "last_frame"})
    vid_ref = job.get("video")
    if isinstance(vid_ref, dict) and vid_ref.get("file"):
        content.append({"type": "video_url", "video_url": {"file": vid_ref["file"], "sha256": vid_ref["sha256"]}, "role": "reference_video"})
    gen_audio = bool(job.get("generate_audio") or job.get("audio_mode") == "native")
    req = {"model": record["api_id"], "content": content, "ratio": "adaptive" if frame else job["shape"],
           "resolution": job["resolution"], "duration": job["seconds"], "generate_audio": gen_audio, "watermark": False}
    if isinstance(job.get("motion_guide"), dict):
        req["motion_guide"] = dict(job["motion_guide"])
    return req


def cost(record: dict, request: dict, usage: dict | None = None) -> dict:
    """A picture: its list price; the provider reports no usage for one. A clip: the list price
    of each second at its quality, and with the tokens that the provider counted, what it cost.
    An SFX job: per-second list price, or metered by returned `duration_ms`."""
    read = str(record["price_read"])
    if _is_sfx_request(request):
        raw_rate = record.get("usd_per_second")
        if isinstance(raw_rate, dict):
            per_second = float(next(iter(raw_rate.values())))
        elif raw_rate is not None:
            per_second = float(raw_rate)
        else:
            per_min = record.get("usd_per_minute")
            rate_min = float(per_min.get("generate", 0.15)) if isinstance(per_min, dict) else float(per_min or 0.15)
            per_second = rate_min / 60.0
        if usage and usage.get("duration_ms"):
            secs = float(usage["duration_ms"]) / 1000.0
            return {"usd": round(per_second * secs, 4), "basis": "metered", "read": read}
        secs = float(request.get("seconds") or 5.0)
        return {"usd": round(per_second * secs, 4), "basis": "list", "read": read}
    if "duration" not in request:
        return {"usd": record["usd_per_image"], "basis": "list", "read": read}
    per_second = record["usd_per_second"][request["resolution"]]
    if usage and usage.get("tokens") is not None:
        usd = per_second * usage["tokens"] / record["tokens_per_second"][request["resolution"]]
        return {"usd": math.ceil(usd * 10_000) / 10_000, "basis": "metered", "read": read}
    return {"usd": round(per_second * request["duration"], 4), "basis": "list", "read": read}


def _verified_file(folder: Path, ref: dict) -> Path:
    """Resolve a workspace-relative media ref inside `folder` and confirm its SHA-256 matches."""
    root = folder.resolve()
    target = (root / ref["file"]).resolve()
    if root not in target.parents and target != root:
        raise ValueError(f"{ref['file']} escapes workspace root")
    if not target.is_file():
        raise FileNotFoundError(f"{ref['file']} is missing from the workspace")
    actual = hashlib.sha256(target.read_bytes()).hexdigest()
    if ref.get("sha256") and actual != ref["sha256"]:
        raise ValueError(f"{ref['file']} changed after its estimate was approved")
    return target


def _video_data_url(video_path: Path) -> str:
    """Encode a local `.mp4`/`.mov`/`.webm` video clip as a BytePlus `data:video/...;base64,...` URL."""
    path = Path(video_path)
    ext = path.suffix.lower().lstrip(".")
    subtype = "quicktime" if ext == "mov" else ("webm" if ext == "webm" else "mp4")
    return f"data:video/{subtype};base64,{base64.b64encode(personal.clip(path)[0]).decode('ascii')}"


def _sfx_submit(record: dict, request: dict, folder: Path) -> dict:
    """Send a Seed Audio 1.5 text-to-SFX or video-to-audio request through `network.call`."""
    try:
        content: list[dict] = []
        if isinstance(request.get("video"), dict) and request["video"].get("file"):
            vpath = _verified_file(folder, request["video"])
            content.append({"type": "video_url", "video_url": {"url": _video_data_url(vpath)}, "role": "reference_video"})
        elif isinstance(request.get("video_url"), str) and request["video_url"].strip():
            content.append({"type": "video_url", "video_url": {"url": request["video_url"].strip()}, "role": "reference_video"})
        if isinstance(request.get("audio"), dict) and request["audio"].get("file"):
            apath = _verified_file(folder, request["audio"])
            content.append({"type": "audio_url", "audio_url": {"url": _audio_data_url(apath)}, "role": "reference_audio"})
        content.append({"type": "text", "text": request["prompt"]})
        _headers()   # missing key is a clear no: nothing has left
    except Exception as e:
        raise Refused(f"{type(e).__name__}: {e}" if not isinstance(e, (OSError, RuntimeError, ValueError)) else str(e)) from None
    res = _seed_audio_call(content, model=request.get("model") or record["api_id"])
    audios = (res.get("content") or {}).get("audios") or []
    if not audios or not audios[0].get("url"):
        raise RuntimeError(f"Seed Audio 1.5 returned no audio: {str(res)[:300]}")
    usage = res.get("usage") or {}
    dur_ms = int(usage.get("final_duration_ms") or usage.get("duration_ms") or 0)
    return {
        "kind": "sfx",
        "url": audios[0]["url"],
        **({"duration_ms": dur_ms} if dur_ms else {}),
    }


def submit(record: dict, request: dict, folder: Path) -> dict:
    if _is_sfx_request(request):
        return _sfx_submit(record, request, folder)
    clip = "duration" in request
    try:
        limit = dict((id(picture), rule) for picture, rule in _bound(request))
        body = {key: value for key, value in request.items() if key not in (SENT, "motion_guide")}
        if clip:
            body["content"] = [_item(folder, part, limit) for part in request["content"]]
        elif request.get("image"):
            body["image"] = [pictures.data_url(folder, p, limit[id(p)]) for p in request["image"]]
        _headers()   # a missing key is a clear no: nothing has left
    except Exception as e:   # all of this is the work of this machine: nothing has left, whatever broke
        raise Refused(f"{type(e).__name__}: {e}" if not isinstance(e, (OSError, RuntimeError, ValueError)) else str(e)) from None
    try:
        if not clip:
            return {"url": _image_send(body)}
        got = network.call("POST", f"{API}/contents/generations/tasks", headers=_headers(), payload=body, timeout=180)
    except network.HttpError as e:
        if said_no(e.status, e.body, CLEAR_NO):   # the provider read the request and refused it
            raise Refused(str(e)) from None
        raise   # anything else does not say whether a task was made
    if not got.get("id"):   # an answer with no task: nobody can say what was started
        raise RuntimeError(f"the provider answered with no task id: {str(got)[:300]}")
    return {"task_id": got["id"]}


def collect(record: dict, handle: dict, dest: Path) -> dict:
    if handle.get("kind") == "sfx":
        usage = {"duration_ms": handle["duration_ms"]} if handle.get("duration_ms") else None
        try:
            network.download(handle["url"], dest)
        except RuntimeError as e:
            if re.search(r"HTTP (403|404|410)\b", str(e)):
                return {"state": "failed", **({"usage": usage} if usage else {}), "error": f"the audio link has ended: {e}"}
            raise
        return {"state": "done", **({"usage": usage} if usage else {})}
    if "task_id" in handle:
        return _task(handle, dest)
    try:
        _image_fetch(handle["url"], dest)
    except RuntimeError as e:
        if re.search(r"HTTP (403|404|410)\b", str(e)):
            return {"state": "failed", "error": f"the picture's link has ended: {e}"}
        raise
    return {"state": "done"}


def _task(handle: dict, dest: Path) -> dict:
    """Where one clip's task stands, and its clip once it is made. This only reads."""
    task = network.retry(lambda: network.call("GET", f"{API}/contents/generations/tasks/{handle['task_id']}",
                                              headers=_headers(), timeout=60))
    status, tokens = task.get("status"), (task.get("usage") or {}).get("completion_tokens")
    if status in ENDED:
        error = task.get("error") or {}
        said = f"{error.get('code', '')}: {error.get('message', '')}".strip(": ") if isinstance(error, dict) else str(error)
        return {"state": "failed", "usage": {"tokens": tokens or 0}, "error": f"the task {status}: {said or 'no reason given'}"}
    if status in RUNNING:
        return {"state": "running", "said": status}
    if status != DONE:   # a word that this file does not know: nobody can say what it means for the money
        return {"state": "unknown", "said": str(status)}
    link = (task.get("content") or {}).get("video_url")
    if not link:   # made and billed, and nothing to fetch
        return {"state": "failed", "usage": {"tokens": tokens}, "error": "the task succeeded and gave no link to its clip"}
    try:
        network.download(link, dest)
    except RuntimeError as e:
        if re.search(r"HTTP (403|404|410)\b", str(e)):
            return {"state": "failed", "usage": {"tokens": tokens}, "error": f"the clip's link has ended: {e}"}
        raise
    return {"state": "done", "usage": {"tokens": tokens}}


def _item(folder: Path, part: dict, limit: dict) -> dict:
    """One part of a clip's request as it is sent: a bound picture as its bytes, the approved
    file or the smaller copy that the model's record asks for, or a motion-guide video."""
    if part.get("type") == "video_url" and isinstance(part.get("video_url"), dict) and part["video_url"].get("file"):
        vpath = _verified_file(folder, part["video_url"])
        return {**part, "video_url": {"url": _video_data_url(vpath)}}
    if part.get("type") != "image_url":
        return part
    return {**part, "image_url": {"url": pictures.data_url(folder, part["image_url"], limit[id(part["image_url"])])}}


def _audio_data_url(audio_path: Path) -> str:
    """Encode a local `.mp3` or `.wav` file as a BytePlus-accepted `data:audio/{mp3|wav};base64,...` URL."""
    path = Path(audio_path)
    ext = path.suffix.lower().lstrip(".")
    subtype = "wav" if ext == "wav" else "mp3"
    return f"data:audio/{subtype};base64,{base64.b64encode(personal.clip(path)[0]).decode('ascii')}"


def _seed_audio_call(content: list[dict], *, model: str = SEED_AUDIO_DEFAULT_MODEL, timeout: int = 240) -> dict:
    """Call BytePlus ModelArk `/contents/generations` for Seed Audio 1.5 and return the raw payload."""
    body = {"model": model, "content": content}
    try:
        return network.call("POST", f"{API}/contents/generations", headers=_headers(), payload=body, timeout=timeout)
    except network.HttpError as e:
        if said_no(e.status, e.body, CLEAR_NO):
            raise Refused(str(e)) from None
        raise


def seed_audio_separate(
    audio_path: Path,
    out_dir: Path,
    *,
    prompt: str = (
        "Separate this audio into 3 clean tracks: "
        "1) spoken voice narration, "
        "2) sound effects and foley (SFX, marker highlight, whooshes, clicks, impacts), "
        "3) background music."
    ),
    model: str = SEED_AUDIO_DEFAULT_MODEL,
) -> dict:
    """Separate a mixed audio file (`.mp3` or `.wav`) into `speaker`, `sfx`, and `bgm` WAV stems via Seed Audio 1.5."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    res = _seed_audio_call(
        [
            {"type": "audio_url", "audio_url": {"url": _audio_data_url(Path(audio_path))}, "role": "separate_audio"},
            {"type": "text", "text": prompt},
        ],
        model=model,
    )
    audios = (res.get("content") or {}).get("audios") or []
    stems: dict[str, str] = {}
    for idx, item in enumerate(audios):
        url = item.get("url")
        if not url:
            continue
        kind = str(item.get("type") or f"track_{idx}").strip().lower()
        safe_kind = re.sub(r"[^a-z0-9_]+", "_", kind) or f"track_{idx}"
        dest = out / f"stem_{safe_kind}.wav"
        if dest.exists() and safe_kind in stems:
            dest = out / f"stem_{safe_kind}_{idx}.wav"
        network.download(url, dest)
        stems[safe_kind] = str(dest)
    usage = res.get("usage") or {}
    dur_ms = int(usage.get("final_duration_ms") or usage.get("duration_ms") or 0)
    return {
        "id": res.get("id"),
        "model": res.get("model") or model,
        "stems": stems,
        "duration_ms": dur_ms,
        "estimated_usd": round((dur_ms / 60000.0) * 0.05, 4) if dur_ms else 0.0,
        "raw_audios": [
            {"type": a.get("type"), "description": a.get("description")}
            for a in audios
        ],
    }


def seed_audio_v2a(
    video_https_url: str,
    out_wav: Path,
    *,
    prompt: str,
    model: str = SEED_AUDIO_DEFAULT_MODEL,
) -> dict:
    """Generate a frame-synchronized audio/SFX WAV track conditioned on a public `https://` video via Seed Audio 1.5."""
    dest = Path(out_wav)
    dest.parent.mkdir(parents=True, exist_ok=True)
    res = _seed_audio_call(
        [
            {"type": "video_url", "video_url": {"url": video_https_url}, "role": "reference_video"},
            {"type": "text", "text": prompt},
        ],
        model=model,
    )
    audios = (res.get("content") or {}).get("audios") or []
    if not audios or not audios[0].get("url"):
        raise RuntimeError(f"Seed Audio 1.5 returned no audio for video-to-audio request: {str(res)[:300]}")
    network.download(audios[0]["url"], dest)
    usage = res.get("usage") or {}
    dur_ms = int(usage.get("final_duration_ms") or usage.get("duration_ms") or 0)
    return {
        "id": res.get("id"),
        "model": res.get("model") or model,
        "file": str(dest),
        "duration_ms": dur_ms,
        "estimated_usd": round((dur_ms / 60000.0) * 0.15, 4) if dur_ms else 0.0,
    }


def seed_audio_text(
    prompt: str,
    out_wav: Path,
    *,
    ref_audio_path: Path | None = None,
    model: str = SEED_AUDIO_DEFAULT_MODEL,
) -> dict:
    """Generate targeted SFX or audio from text (optionally timbre-conditioned on a reference audio file)."""
    dest = Path(out_wav)
    dest.parent.mkdir(parents=True, exist_ok=True)
    content: list[dict] = []
    if ref_audio_path is not None:
        content.append(
            {"type": "audio_url", "audio_url": {"url": _audio_data_url(Path(ref_audio_path))}, "role": "reference_audio"}
        )
    content.append({"type": "text", "text": prompt})
    res = _seed_audio_call(content, model=model)
    audios = (res.get("content") or {}).get("audios") or []
    if not audios or not audios[0].get("url"):
        raise RuntimeError(f"Seed Audio 1.5 returned no audio for text-to-audio request: {str(res)[:300]}")
    network.download(audios[0]["url"], dest)
    usage = res.get("usage") or {}
    dur_ms = int(usage.get("final_duration_ms") or usage.get("duration_ms") or 0)
    return {
        "id": res.get("id"),
        "model": res.get("model") or model,
        "file": str(dest),
        "duration_ms": dur_ms,
        "estimated_usd": round((dur_ms / 60000.0) * 0.15, 4) if dur_ms else 0.0,
    }
