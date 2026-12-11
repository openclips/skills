"""Cloud Linux render-worker manifest and remote render-job client adapter.

Pure adapter: zero imports from `core/`. Engine names and pinned versions are sourced exclusively
from `adapters.video_engine` and `adapters.renderer` (never duplicated), and all HTTP traffic passes
through `adapters.network` after strict SSRF URL validation (`adapters.network.validate_url`).
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

import yaml

from adapters import network, renderer, video_engine

USER_AGENT = "openclips/2.0"
CONTAINER_FONTS_PATH = "/app/kit/fonts"
DESKTOP_FONT_EXTS = frozenset({".ttf", ".otf"})
REMOTE_DONE = frozenset({"success", "completed", "done"})
REMOTE_FAILED = frozenset({"failed", "error", "cancelled", "canceled"})


def worker_manifest(*, fonts_dir: Path | None = None) -> dict:
    """Build the deterministic Linux cloud render-worker specification and verify the kit font shelf.

    Scans `fonts_dir` (defaulting to `video_engine.kit_fonts_dir()`) for `*.yaml` font records, checks
    every bundled `.ttf`/`.otf` file's existence and SHA-256 digest, and declares pinned engine
    versions alongside the zero-machine-font container invariant.
    """
    shelf = Path(fonts_dir) if fonts_dir is not None else video_engine.kit_fonts_dir()
    shelf_resolved = shelf.resolve()
    fonts: list[dict] = []

    if shelf.is_dir():
        for yaml_path in sorted(shelf.glob("*.yaml")):
            rec = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
            if not isinstance(rec, dict):
                rec = {}
            font_id = str(rec.get("font") or yaml_path.stem)
            family = str(rec.get("family") or "")
            file_name = str(rec.get("file") or "")
            expected_sha = str(rec.get("sha256") or "").strip().lower()

            present = False
            actual_sha = ""
            sha256_ok = False
            if file_name and Path(file_name).suffix.lower() in DESKTOP_FONT_EXTS:
                candidate = (shelf / file_name).resolve()
                try:
                    candidate.relative_to(shelf_resolved)
                except ValueError:
                    candidate = None
                if candidate is not None and candidate.is_file():
                    present = True
                    actual_sha = hashlib.sha256(candidate.read_bytes()).hexdigest()
                    sha256_ok = bool(expected_sha) and actual_sha == expected_sha

            fonts.append({
                "font": font_id,
                "family": family,
                "file": file_name,
                "sha256": actual_sha or expected_sha,
                "present": present,
                "sha256_ok": sha256_ok,
            })

    fonts.sort(key=lambda entry: entry["font"])
    all_verified = bool(fonts) and all(f["present"] and f["sha256_ok"] for f in fonts)

    return {
        "worker_schema": 1,
        "os": "linux",
        "engines": {
            "default": {
                "name": video_engine.EFFECTCRAFT_TOOL,
                "version": video_engine.EFFECTCRAFT_VERSION,
            },
            "html_fallback": {
                "name": renderer.ENGINE,
                "version": renderer.VERSION,
            },
        },
        "font_shelf": {
            "env_var": "EFFECTCRAFT_FONT_DIRS",
            "container_path": CONTAINER_FONTS_PATH,
            "machine_fonts_allowed": False,
            "fonts": fonts,
        },
        "all_fonts_verified": all_verified,
    }


def _extract_job_id(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return None
    for key in ("job_id", "jobId", "id"):
        val = payload.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    for nested_key in ("job", "data"):
        nested = payload.get(nested_key)
        if isinstance(nested, dict):
            found = _extract_job_id(nested)
            if found:
                return found
    return None


def _unwrap_job(payload: object) -> dict:
    if not isinstance(payload, dict):
        return {}
    if any(k in payload for k in ("status", "state")):
        return payload
    for nested_key in ("job", "data"):
        nested = payload.get(nested_key)
        if isinstance(nested, dict) and any(k in nested for k in ("status", "state")):
            return nested
    return payload


def _extract_job_error(job: dict) -> str:
    for key in ("error", "errorMessage", "error_message", "failureReason", "message", "detail"):
        val = job.get(key)
        if isinstance(val, dict):
            code = str(val.get("code") or "").strip()
            msg = str(val.get("message") or "").strip()
            joined = f"{code}: {msg}".strip(": ")
            if joined:
                return joined
        elif val is not None and str(val).strip():
            return str(val).strip()
    return "no reason given"


def render_remote(
    timeline: dict,
    out_mp4: Path,
    *,
    base_url: str,
    auth_token: str,
    workspace_id: str,
    requested_engine: str = "auto",
    timeout_s: float = 300.0,
    poll_interval_s: float = 1.0,
) -> dict:
    """Submit a timeline to a Cloud Linux render worker, poll to completion, and download the MP4.

    Validates both `base_url` and the returned `videoUrl` through `adapters.network.validate_url`
    for SSRF protection. Raises `video_engine.EngineError` with an actionable `fix` on worker
    errors or timeouts.
    """
    validated_base = network.validate_url(base_url).rstrip("/")
    token = str(auth_token or "").strip()
    if not token:
        raise video_engine.EngineError(
            "Cloud render auth_token is empty.",
            "Configure OPENCLIPS_API_KEY or pass a valid X-Auth-Token.",
        )
    ws = str(workspace_id or "").strip()
    if not ws or "/" in ws or "\\" in ws or ".." in ws:
        raise video_engine.EngineError(
            f"Invalid workspace_id for cloud render: {workspace_id!r}",
            "Pass a valid single-segment OpenClips workspace_id.",
        )

    headers = {"X-Auth-Token": token, "User-Agent": USER_AGENT}
    submit_url = f"{validated_base}/api/workspaces/{ws}/render_jobs/"
    payload = {
        "timeline": timeline,
        "requestedEngine": requested_engine,
        "workerManifest": {
            "effectcraftVersion": video_engine.EFFECTCRAFT_VERSION,
            "hyperframesVersion": renderer.VERSION,
        },
    }

    try:
        created = network.call(
            "POST",
            submit_url,
            headers=headers,
            payload=payload,
            timeout=max(10, min(60, int(timeout_s) or 30)),
        )
    except (network.HttpError, *network.TRANSIENT, OSError, ValueError) as exc:
        raise video_engine.EngineError(
            f"Cloud render job submission failed: {exc}",
            "Verify cloud render worker availability, X-Auth-Token, and timeline payload, then retry.",
        ) from None

    job_id = _extract_job_id(created)
    if not job_id:
        raise video_engine.EngineError(
            f"Cloud render worker returned no job_id: {str(created)[:300]}",
            "Check cloud render_jobs API response format.",
        )

    poll_url = f"{validated_base}/api/workspaces/{ws}/render_jobs/{job_id}/"
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    last_status = "pending"

    while True:
        try:
            polled = network.call("GET", poll_url, headers=headers, timeout=30)
        except (network.HttpError, *network.TRANSIENT, OSError, ValueError) as exc:
            raise video_engine.EngineError(
                f"Cloud render job {job_id} status poll failed: {exc}",
                "Check cloud render worker connectivity and poll job status again.",
            ) from None

        job = _unwrap_job(polled)
        raw_status = job.get("status") if job.get("status") is not None else job.get("state")
        status = str(raw_status or "").strip().lower()
        if status:
            last_status = status

        if status in REMOTE_DONE:
            video_url = job.get("videoUrl") or job.get("video_url") or job.get("url")
            if not isinstance(video_url, str) or not video_url.strip():
                raise video_engine.EngineError(
                    f"Cloud render job {job_id} finished with status '{status}' but returned no videoUrl.",
                    "Inspect cloud render worker logs and retry the render.",
                )
            safe_video_url = network.validate_url(video_url.strip())
            out_path = Path(out_mp4)
            try:
                network.download(safe_video_url, out_path, headers={"User-Agent": USER_AGENT})
            except (RuntimeError, OSError) as exc:
                raise video_engine.EngineError(
                    f"Cloud render job {job_id} finished but downloading video failed: {exc}",
                    "Retry downloading the finished MP4 from the cloud render worker.",
                ) from None

            used_engine = str(
                job.get("engine")
                or (renderer.ENGINE if requested_engine == renderer.ENGINE else "effectcraft")
            )
            default_version = (
                renderer.VERSION if used_engine == renderer.ENGINE else video_engine.EFFECTCRAFT_VERSION
            )
            used_version = str(job.get("version") or job.get("engineVersion") or default_version)
            reason = str(job.get("reason") or f"rendered remotely on cloud Linux worker ({used_engine})")
            return {
                "engine": used_engine,
                "version": used_version,
                "job_id": job_id,
                "file": str(out_path),
                "bytes": out_path.stat().st_size if out_path.is_file() else 0,
                "remote": True,
                "reason": reason,
            }

        if status in REMOTE_FAILED:
            detail = _extract_job_error(job)
            raise video_engine.EngineError(
                f"Cloud render job {job_id} {status}: {detail}",
                "Inspect timeline inputs and cloud worker logs, or retry with requested_engine='hyperframes'.",
            )

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise video_engine.EngineError(
                f"Cloud render job {job_id} timed out after {timeout_s:g}s (last status: {last_status}).",
                "Increase timeout_s or inspect cloud render worker queue capacity.",
            )
        time.sleep(min(max(0.0, float(poll_interval_s)), remaining))
