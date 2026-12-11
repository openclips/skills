#!/usr/bin/env python3
"""Out-of-core Publish Bridge CLI (`tools/publish_bridge.py`).

Reads a finished static social run (`<run_dir>/out/post.json`, `run.json`, `verdict.json`),
strictly verifies an `accepted` human Verdict bound to current SHA-256 checksums, and formats
(or with opt-in `--execute`, POSTs) payloads for Postiz, TryPost, or a generic HTTPS webhook.

Defaults strictly to `--dry-run` (zero network calls) and never imports from `core/`.

Examples:
    .venv/bin/python tools/publish_bridge.py --run-dir path/to/runs/r_12345678 --target postiz
    .venv/bin/python tools/publish_bridge.py --run-dir path/to/runs/r_12345678 --target trypost --channel linkedin
    .venv/bin/python tools/publish_bridge.py --run-dir path/to/runs/r_12345678 --target webhook --webhook-url https://hooks.example.com/publish --execute
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import mimetypes
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters import network  # noqa: E402
from adapters.research import brand_crawl  # noqa: E402

DEFAULT_POSTIZ_API_URL = "https://api.postiz.com/public/v1/posts"
DEFAULT_TIMEOUT_S = 30

_CHANNEL_ALIASES: dict[str, str] = {
    "x": "x-twitter",
    "twitter": "x-twitter",
    "x_twitter": "x-twitter",
    "x-twitter": "x-twitter",
    "ig": "instagram",
    "instagram": "instagram",
    "li": "linkedin",
    "linkedin": "linkedin",
    "linkedin-page": "linkedin",
    "fb": "facebook",
    "facebook": "facebook",
    "tt": "tiktok",
    "tiktok": "tiktok",
    "yt": "youtube",
    "youtube": "youtube",
    "bsky": "bluesky",
    "bluesky": "bluesky",
    "threads": "threads",
    "pinterest": "pinterest",
}

_POSTIZ_PROVIDER_MAP: dict[str, str] = {
    "linkedin": "linkedin",
    "instagram": "instagram",
    "x-twitter": "x",
    "tiktok": "tiktok",
    "threads": "threads",
    "bluesky": "bluesky",
    "facebook": "facebook",
    "pinterest": "pinterest",
    "youtube": "youtube",
}


class PublishGateError(ValueError):
    """Raised when a run fails strict accepted-Verdict or SHA-256 freshness verification."""


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_json_dict(path: Path, label: str) -> dict:
    if not path.is_file():
        raise PublishGateError(f"missing required {label}: {path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PublishGateError(f"invalid JSON in {label} ({path}): {exc}") from None
    if not isinstance(doc, dict):
        raise PublishGateError(f"{label} must be a JSON object: {path}")
    return doc


def _safe_run_file(run_dir: Path, rel_path: str, label: str) -> Path:
    if not isinstance(rel_path, str) or not rel_path.strip():
        raise PublishGateError(f"{label} is missing a relative file path")
    raw = Path(rel_path)
    if raw.is_absolute():
        raise PublishGateError(f"{label} must be relative to run_dir; got {rel_path!r}")
    resolved = (run_dir / raw).resolve()
    try:
        resolved.relative_to(run_dir)
    except ValueError:
        raise PublishGateError(f"{label} escapes run_dir: {rel_path!r}") from None
    return resolved


def _canonical_channel(channel: str) -> str:
    clean = str(channel or "").strip().lower()
    return _CHANNEL_ALIASES.get(clean, clean)


def validate_publish_url(url: str, *, resolve_dns: bool = True) -> str:
    """Validate that an outbound publish URL is a safe public HTTPS address (SSRF-safe)."""
    clean = str(url or "").strip()
    network.validate_url(clean, resolve_dns=False)
    brand_crawl.validate_crawl_url(clean, resolve_dns=resolve_dns)
    return clean


def verify_publish_gate(run_dir: Path | str) -> dict:
    """Strictly verify that `<run_dir>` has an `accepted` human Verdict matching current SHA-256s.

    Checks:
    1. `<run_dir>/out/post.json`, `<run_dir>/run.json`, and `<run_dir>/verdicts.json` exist and parse.
    2. Every output file recorded in `run.json["outputs"]` (and any `post_bundle` / `post.json` media
       with recorded SHA-256) still exists inside `run_dir` with an exact matching disk SHA-256.
    3. Either:
       - The latest Verdict for `post-bundle` (or `run.json["post_bundle"]["id"]`) is `accepted`
         and its `seen` hash equals the current `out/post.json` SHA-256 (or the verified
         `post_bundle.combined_sha256` while `post_bundle.sha256 == current out/post.json SHA-256`), OR
       - When no `post-bundle` Verdict exists, `run.json["outputs"]` is non-empty and EVERY output
         has a latest Verdict with `status == "accepted"` and `seen == current disk SHA-256`.

    Raises `PublishGateError` on any missing, rejected, revised, or stale checksum.
    """
    base = Path(run_dir).resolve()
    if not base.is_dir():
        raise PublishGateError(f"run directory does not exist: {base}")

    post_path = base / "out" / "post.json"
    run_path = base / "run.json"
    verdict_singular = base / "verdict.json"
    verdicts_path = verdict_singular if verdict_singular.is_file() else (base / "verdicts.json")

    bundle = _load_json_dict(post_path, "out/post.json")
    run_doc = _load_json_dict(run_path, "run.json")
    verdicts_doc = _load_json_dict(verdicts_path, verdicts_path.name)

    verdicts = verdicts_doc.get("verdicts")
    if not isinstance(verdicts, list):
        raise PublishGateError(f"{verdicts_path.name} missing `verdicts` list: {verdicts_path}")

    post_sha256 = _sha256_file(post_path)

    # Verify post_bundle metadata if recorded in run.json.
    post_bundle_rec = run_doc.get("post_bundle") if isinstance(run_doc.get("post_bundle"), dict) else None
    if post_bundle_rec is not None:
        recorded_post_sha = str(post_bundle_rec.get("sha256") or "").strip()
        if recorded_post_sha and recorded_post_sha != post_sha256:
            raise PublishGateError(
                f"stale out/post.json: current sha256 {post_sha256[:12]} != run.json post_bundle.sha256 {recorded_post_sha[:12]}"
            )
        pdf_rel = post_bundle_rec.get("pdf")
        pdf_sha = str(post_bundle_rec.get("pdf_sha256") or "").strip()
        if isinstance(pdf_rel, str) and pdf_rel.strip() and pdf_sha:
            pdf_path = _safe_run_file(base, pdf_rel, "post_bundle.pdf")
            if not pdf_path.is_file():
                raise PublishGateError(f"missing carousel PDF: {pdf_path}")
            actual_pdf_sha = _sha256_file(pdf_path)
            if actual_pdf_sha != pdf_sha:
                raise PublishGateError(
                    f"stale carousel PDF ({pdf_rel}): current sha256 {actual_pdf_sha[:12]} != {pdf_sha[:12]}"
                )

    # Verify every static output file recorded in run.json matches disk SHA-256.
    outputs = run_doc.get("outputs") if isinstance(run_doc.get("outputs"), list) else []
    verified_disk_outputs: list[dict] = []
    for out in outputs:
        if not isinstance(out, dict):
            continue
        out_id = str(out.get("id") or "").strip()
        rel = str(out.get("file") or "").strip()
        rec_sha = str(out.get("sha256") or "").strip()
        if not out_id or not rel or not rec_sha:
            raise PublishGateError(f"malformed output record in run.json: {out!r}")
        out_file = _safe_run_file(base, rel, f"outputs[{out_id}].file")
        if not out_file.is_file():
            raise PublishGateError(f"output file missing on disk for `{out_id}`: {out_file}")
        actual_sha = _sha256_file(out_file)
        if actual_sha != rec_sha:
            raise PublishGateError(
                f"stale output `{out_id}` ({rel}): disk sha256 {actual_sha[:12]} != run.json {rec_sha[:12]}"
            )
        verified_disk_outputs.append({"id": out_id, "file": rel, "sha256": actual_sha})

    # Verify any media files with recorded SHA-256 inside out/post.json itself.
    for media_key in ("media", "outputs", "assets"):
        media_list = bundle.get(media_key)
        if not isinstance(media_list, list):
            continue
        for idx, item in enumerate(media_list):
            if not isinstance(item, dict):
                continue
            rel = str(item.get("file") or item.get("path") or "").strip()
            rec_sha = str(item.get("sha256") or "").strip()
            if rel and rec_sha:
                m_path = _safe_run_file(base, rel, f"post.json {media_key}[{idx}]")
                if not m_path.is_file():
                    raise PublishGateError(f"media file missing on disk ({rel}): {m_path}")
                actual_sha = _sha256_file(m_path)
                if actual_sha != rec_sha:
                    raise PublishGateError(
                        f"stale media file in out/post.json ({rel}): disk sha256 {actual_sha[:12]} != {rec_sha[:12]}"
                    )

    # Index latest verdict per output id (chronological list: last entry wins).
    latest_by_output: dict[str, dict] = {}
    for entry in verdicts:
        if isinstance(entry, dict) and isinstance(entry.get("output"), str) and entry["output"].strip():
            latest_by_output[entry["output"].strip()] = entry

    if not latest_by_output:
        raise PublishGateError("no verdicts recorded in verdicts.json; human acceptance is required before publishing")

    bundle_id = str((post_bundle_rec or {}).get("id") or "post-bundle").strip() or "post-bundle"
    valid_bundle_hashes = {post_sha256}
    if post_bundle_rec is not None:
        combined_sha = str(post_bundle_rec.get("combined_sha256") or "").strip()
        recorded_post_sha = str(post_bundle_rec.get("sha256") or "").strip()
        if combined_sha and recorded_post_sha == post_sha256:
            valid_bundle_hashes.add(combined_sha)

    # Mode 1: Explicit `post-bundle` verdict.
    if bundle_id in latest_by_output:
        v = latest_by_output[bundle_id]
        status = str(v.get("status") or "").strip().lower()
        seen = str(v.get("seen") or "").strip()
        if status != "accepted":
            raise PublishGateError(
                f"latest verdict for `{bundle_id}` has status `{status or 'unknown'}` (must be `accepted`)"
            )
        if seen not in valid_bundle_hashes:
            raise PublishGateError(
                f"stale verdict for `{bundle_id}`: seen {seen[:12] or '<empty>'} does not match current out/post.json sha256 {post_sha256[:12]}"
            )
        return {
            "ok": True,
            "run_dir": str(base),
            "run_id": str(run_doc.get("id") or bundle.get("run_id") or ""),
            "mode": "post-bundle",
            "post_sha256": post_sha256,
            "verified_outputs": [
                {
                    "output": bundle_id,
                    "file": "out/post.json",
                    "sha256": seen,
                    "verdict_at": str(v.get("at") or ""),
                }
            ],
            "bundle": bundle,
            "run": run_doc,
        }

    # Also allow an accepted verdict directly naming out/post.json's SHA-256 under another output id.
    for out_id, v in latest_by_output.items():
        if str(v.get("status") or "").strip().lower() == "accepted" and str(v.get("seen") or "").strip() == post_sha256:
            return {
                "ok": True,
                "run_dir": str(base),
                "run_id": str(run_doc.get("id") or bundle.get("run_id") or ""),
                "mode": "post-bundle",
                "post_sha256": post_sha256,
                "verified_outputs": [
                    {
                        "output": out_id,
                        "file": str(v.get("file") or "out/post.json"),
                        "sha256": post_sha256,
                        "verdict_at": str(v.get("at") or ""),
                    }
                ],
                "bundle": bundle,
                "run": run_doc,
            }

    # Mode 2: No `post-bundle` verdict exists — require EVERY output PNG in run.json to have an accepted verdict matching its disk SHA-256.
    if not verified_disk_outputs:
        raise PublishGateError(
            "no accepted `post-bundle` verdict and no verified static outputs in run.json; cannot publish unverified post"
        )

    verified_list: list[dict] = []
    missing_or_bad: list[str] = []
    for out in verified_disk_outputs:
        v = latest_by_output.get(out["id"])
        if v is None:
            missing_or_bad.append(f"{out['id']}: no verdict")
            continue
        status = str(v.get("status") or "").strip().lower()
        seen = str(v.get("seen") or "").strip()
        if status != "accepted":
            missing_or_bad.append(f"{out['id']}: status={status or 'unknown'}")
            continue
        if seen != out["sha256"]:
            missing_or_bad.append(
                f"{out['id']}: stale verdict seen={seen[:12] or '<empty>'} != disk={out['sha256'][:12]}"
            )
            continue
        verified_list.append({
            "output": out["id"],
            "file": out["file"],
            "sha256": out["sha256"],
            "verdict_at": str(v.get("at") or ""),
        })

    if missing_or_bad:
        raise PublishGateError("unverified or stale output verdict(s): " + "; ".join(missing_or_bad))

    return {
        "ok": True,
        "run_dir": str(base),
        "run_id": str(run_doc.get("id") or bundle.get("run_id") or ""),
        "mode": "outputs",
        "post_sha256": post_sha256,
        "verified_outputs": verified_list,
        "bundle": bundle,
        "run": run_doc,
    }


def _collect_bundle_media(bundle: dict, run_dir: Path | None = None) -> list[dict]:
    """Normalize top-level media list from `out/post.json`."""
    raw_items = bundle.get("media")
    if not isinstance(raw_items, list):
        raw_items = bundle.get("outputs")
    if not isinstance(raw_items, list):
        raw_items = []
    out: list[dict] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        rel = str(item.get("file") or item.get("path") or "").strip()
        if not rel:
            continue
        mime = str(item.get("mime_type") or item.get("mime") or mimetypes.guess_type(rel)[0] or "image/png")
        entry = {
            "id": str(item.get("id") or item.get("panel") or Path(rel).stem),
            "panel": str(item.get("panel") or ""),
            "file": rel,
            "sha256": str(item.get("sha256") or ""),
            "alt_text": str(item.get("alt_text") or item.get("alt") or ""),
            "mime_type": mime,
        }
        if run_dir is not None:
            entry["abs_path"] = str((Path(run_dir).resolve() / rel).resolve())
        out.append(entry)
    return out


def _normalize_variants(
    bundle: dict,
    *,
    channel: str | None = None,
    run_dir: Path | None = None,
) -> list[dict]:
    """Extract and optionally channel-filter normalized post variants from a Publish Bundle."""
    if not isinstance(bundle, dict):
        raise ValueError("bundle must be a dict")

    global_media = _collect_bundle_media(bundle, run_dir=run_dir)
    media_by_key: dict[str, dict] = {}
    for m in global_media:
        for k in (m.get("id"), m.get("panel"), m.get("file")):
            if k and k not in media_by_key:
                media_by_key[k] = m

    raw_variants = bundle.get("variants")
    if not isinstance(raw_variants, list) and isinstance(bundle.get("posts_and_comments"), list):
        raw_variants = []
        for entry in bundle["posts_and_comments"]:
            if not isinstance(entry, dict):
                continue
            posts = entry.get("posts") if isinstance(entry.get("posts"), list) else []
            comments = entry.get("comments") if isinstance(entry.get("comments"), list) else []
            texts = [str(p.get("text") or "").strip() for p in posts if isinstance(p, dict) and str(p.get("text") or "").strip()]
            first_c = ""
            if comments and isinstance(comments[0], dict):
                first_c = str(comments[0].get("text") or "").strip()
            raw_variants.append({
                "channel": entry.get("channel") or "",
                "text": texts[0] if len(texts) == 1 else "",
                "thread": texts if len(texts) > 1 else [],
                "first_comment": first_c,
                "hashtags": list(entry.get("hashtags") or ()),
                "media": posts[0].get("media") if (posts and isinstance(posts[0], dict) and isinstance(posts[0].get("media"), list)) else [],
            })

    if not isinstance(raw_variants, list) or not raw_variants:
        raise ValueError("bundle contains no `variants` to publish")

    pdf_info = None
    raw_pdf = bundle.get("carousel_pdf") or bundle.get("pdf")
    if isinstance(raw_pdf, dict) and raw_pdf.get("file"):
        pdf_info = {
            "file": str(raw_pdf["file"]),
            "sha256": str(raw_pdf.get("sha256") or ""),
        }
    elif isinstance(raw_pdf, str) and raw_pdf.strip():
        pdf_info = {
            "file": raw_pdf.strip(),
            "sha256": str(bundle.get("pdf_sha256") or ""),
        }

    normalized: list[dict] = []
    for raw in raw_variants:
        if not isinstance(raw, dict):
            continue
        ch = _canonical_channel(str(raw.get("canonical_channel") or raw.get("channel") or ""))
        if not ch:
            continue
        text = str(raw.get("text") or "").strip()
        thread = [str(t).strip() for t in (raw.get("thread") or ()) if str(t).strip()]
        if text and thread and thread[0] != text:
            thread = [text, *thread]
        first_comment = str(raw.get("first_comment") or "").strip()
        pac = raw.get("posts_and_comments")
        if not text and not thread and isinstance(pac, list) and pac:
            pac_texts = [str(p.get("text") or "").strip() for p in pac if isinstance(p, dict) and str(p.get("text") or "").strip()]
            preview_obj = raw.get("preview") if isinstance(raw.get("preview"), dict) else {}
            has_fc = bool(preview_obj.get("has_first_comment"))
            if has_fc and len(pac_texts) >= 2 and not first_comment:
                first_comment = pac_texts[-1]
                pac_texts = pac_texts[:-1]
            if len(pac_texts) == 1:
                text = pac_texts[0]
            elif len(pac_texts) > 1:
                text = pac_texts[0]
                thread = pac_texts
        hashtags = [str(h).strip() for h in (raw.get("hashtags") or ()) if str(h).strip()]
        alt_map = raw.get("alt_text") if isinstance(raw.get("alt_text"), dict) else {}

        # Resolve per-variant media.
        v_media: list[dict] = []
        pac_media: list[dict] = []
        if isinstance(pac, list):
            for entry in pac:
                if isinstance(entry, dict) and isinstance(entry.get("media"), list):
                    pac_media.extend(m for m in entry["media"] if isinstance(m, dict))
        raw_media_src = raw.get("media") if (isinstance(raw.get("media"), list) and raw["media"]) else pac_media
        if raw_media_src:
            for m in raw_media_src:
                if isinstance(m, dict):
                    rel = str(m.get("file") or m.get("path") or "").strip()
                    mid = str(m.get("id") or m.get("panel") or Path(rel).stem)
                    alt = str(m.get("alt_text") or m.get("alt") or alt_map.get(mid) or alt_map.get(rel) or "")
                    v_media.append({
                        "id": mid,
                        "file": rel,
                        "sha256": str(m.get("sha256") or ""),
                        "alt_text": alt,
                        "mime_type": str(m.get("mime_type") or mimetypes.guess_type(rel)[0] or "image/png"),
                    })
        elif isinstance(raw.get("media_refs"), list) and raw["media_refs"]:
            for ref in raw["media_refs"]:
                matched = media_by_key.get(str(ref))
                if matched:
                    alt = str(alt_map.get(str(ref)) or alt_map.get(matched["id"]) or matched.get("alt_text") or "")
                    v_media.append({**matched, "alt_text": alt})
        else:
            for m in global_media:
                alt = str(alt_map.get(m["id"]) or alt_map.get(m.get("panel", "")) or alt_map.get(m["file"]) or m.get("alt_text") or "")
                v_media.append({**m, "alt_text": alt})

        normalized.append({
            "channel": ch,
            "text": text,
            "thread": thread,
            "first_comment": first_comment,
            "hashtags": hashtags,
            "media": v_media,
            "carousel_pdf": pdf_info if (pdf_info and ch == "linkedin") else None,
        })

    if channel:
        want = _canonical_channel(channel)
        filtered = [v for v in normalized if v["channel"] == want]
        if not filtered:
            avail = sorted({v["channel"] for v in normalized})
            raise ValueError(f"channel `{channel}` not found in bundle; available: {', '.join(avail)}")
        return filtered

    if not normalized:
        raise ValueError("bundle has no valid channel variants")
    return normalized


def _format_text_with_hashtags(text: str, hashtags: list[str]) -> str:
    clean = (text or "").strip()
    if not hashtags:
        return clean
    missing = [h if h.startswith("#") else f"#{h}" for h in hashtags if h.lstrip("#").lower() not in clean.lower()]
    if not missing:
        return clean
    sep = "\n\n" if clean else ""
    return f"{clean}{sep}{' '.join(missing)}"


def map_to_postiz(
    bundle: dict,
    *,
    channel: str | None = None,
    integration_ids: dict[str, str] | None = None,
    post_type: str = "draft",
    schedule_at: str | None = None,
    run_dir: Path | None = None,
) -> dict:
    """Format a verified Publish Bundle into a Postiz `/public/v1/posts` API payload."""
    variants = _normalize_variants(bundle, channel=channel, run_dir=run_dir)
    int_map = {_canonical_channel(k): str(v) for k, v in (integration_ids or {}).items()}
    effective_type = "schedule" if schedule_at else post_type

    posts_payload: list[dict] = []
    for var in variants:
        ch = var["channel"]
        provider_type = _POSTIZ_PROVIDER_MAP.get(ch, ch)
        images = [
            {
                "id": m["id"],
                "path": m["file"],
                "alt": m["alt_text"],
                "sha256": m["sha256"],
            }
            for m in var["media"]
        ]

        value_items: list[dict] = []
        if var["thread"]:
            for idx, item_text in enumerate(var["thread"]):
                content = _format_text_with_hashtags(item_text, var["hashtags"] if idx == len(var["thread"]) - 1 else [])
                value_items.append({
                    "content": content,
                    "image": images if idx == 0 else [],
                })
        else:
            value_items.append({
                "content": _format_text_with_hashtags(var["text"], var["hashtags"]),
                "image": images,
            })

        settings: dict = {"__type": provider_type}
        if var.get("carousel_pdf"):
            settings["carousel_pdf"] = var["carousel_pdf"]

        post_entry: dict = {
            "integration": {"id": int_map.get(ch) or f"<{ch}-integration-id>"},
            "channel": ch,
            "value": value_items,
            "settings": settings,
        }
        if var["first_comment"]:
            post_entry["comments"] = [{"content": var["first_comment"]}]
        posts_payload.append(post_entry)

    payload: dict = {
        "target": "postiz",
        "type": effective_type,
        "shortLink": False,
        "tags": [],
        "posts": posts_payload,
        "source_run_id": str(bundle.get("run_id") or ""),
    }
    if schedule_at:
        payload["date"] = schedule_at
    return payload


def map_to_trypost(
    bundle: dict,
    *,
    channel: str | None = None,
    schedule_at: str | None = None,
    run_dir: Path | None = None,
) -> dict:
    """Format a verified Publish Bundle into a TryPost `posts_and_comments` payload."""
    variants = _normalize_variants(bundle, channel=channel, run_dir=run_dir)
    entries: list[dict] = []
    for var in variants:
        media_list = [
            {
                "id": m["id"],
                "file": m["file"],
                "sha256": m["sha256"],
                "alt_text": m["alt_text"],
                "mime_type": m["mime_type"],
            }
            for m in var["media"]
        ]

        if var["thread"]:
            posts = [
                {
                    "text": item_text,
                    "media": media_list if idx == 0 else [],
                    "hashtags": var["hashtags"] if idx == len(var["thread"]) - 1 else [],
                }
                for idx, item_text in enumerate(var["thread"])
            ]
        else:
            posts = [
                {
                    "text": var["text"],
                    "media": media_list,
                    "hashtags": var["hashtags"],
                }
            ]

        entry: dict = {
            "channel": var["channel"],
            "posts": posts,
            "comments": [{"text": var["first_comment"]}] if var["first_comment"] else [],
        }
        if var.get("carousel_pdf"):
            entry["carousel_pdf"] = var["carousel_pdf"]
        entries.append(entry)

    payload: dict = {
        "target": "trypost",
        "run_id": str(bundle.get("run_id") or ""),
        "source_url": str(bundle.get("source_url") or ""),
        "posts_and_comments": entries,
    }
    if schedule_at:
        payload["schedule_at"] = schedule_at
    return payload


def map_to_webhook(
    bundle: dict,
    *,
    channel: str | None = None,
    run_dir: Path | None = None,
    verification: dict | None = None,
) -> dict:
    """Format a verified Publish Bundle into a generic signed-ready webhook event envelope."""
    variants = _normalize_variants(bundle, channel=channel, run_dir=run_dir)
    return {
        "target": "webhook",
        "event": "openclips.post.publish",
        "version": 1,
        "run_id": str((verification or {}).get("run_id") or bundle.get("run_id") or ""),
        "source_url": str(bundle.get("source_url") or ""),
        "post_sha256": str((verification or {}).get("post_sha256") or ""),
        "verified": bool((verification or {}).get("ok", False)),
        "variants": variants,
    }


def _resolve_target_endpoint(
    target: str,
    *,
    webhook_url: str = "",
    env_map: dict[str, str] | None = None,
) -> tuple[str, dict[str, str]]:
    env = env_map if env_map is not None else os.environ
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "openclips-publish-bridge/1.0",
    }

    if target == "postiz":
        api_key = str(env.get("POSTIZ_API_KEY") or "").strip()
        if not api_key:
            raise ValueError("POSTIZ_API_KEY environment variable is required with `--target postiz --execute`")
        endpoint = str(env.get("POSTIZ_API_URL") or DEFAULT_POSTIZ_API_URL).strip()
        headers["Authorization"] = api_key
        return endpoint, headers

    if target == "trypost":
        api_key = str(env.get("TRYPOST_API_KEY") or "").strip()
        api_url = str(env.get("TRYPOST_API_URL") or "").strip()
        if not api_key:
            raise ValueError("TRYPOST_API_KEY environment variable is required with `--target trypost --execute`")
        if not api_url:
            raise ValueError("TRYPOST_API_URL environment variable is required with `--target trypost --execute`")
        headers["Authorization"] = f"Bearer {api_key}"
        return api_url, headers

    if target == "webhook":
        endpoint = str(webhook_url or env.get("OPENCLIPS_WEBHOOK_URL") or "").strip()
        if not endpoint:
            raise ValueError("`--webhook-url` (or OPENCLIPS_WEBHOOK_URL) is required with `--target webhook --execute`")
        return endpoint, headers

    raise ValueError(f"unsupported publish target: {target!r}")


def execute_publish(
    target: str,
    payload: dict,
    *,
    webhook_url: str = "",
    env_map: dict[str, str] | None = None,
    timeout: int = DEFAULT_TIMEOUT_S,
    resolve_dns: bool = True,
) -> dict:
    """Validate the outbound HTTPS endpoint against SSRF and POST the verified JSON payload."""
    env = env_map if env_map is not None else os.environ
    endpoint, headers = _resolve_target_endpoint(target, webhook_url=webhook_url, env_map=env)
    safe_url = validate_publish_url(endpoint, resolve_dns=resolve_dns)

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if target == "webhook":
        secret = str(env.get("OPENCLIPS_WEBHOOK_SECRET") or "").strip()
        if secret:
            sig = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
            headers["X-OpenClips-Signature"] = f"sha256={sig}"

    try:
        status, _, resp_body = network.request(
            "POST",
            safe_url,
            headers=headers,
            data=body,
            timeout=timeout,
            follow_redirects=False,
        )
    except TypeError:
        status, _, resp_body = network.request("POST", safe_url, headers=headers, data=body, timeout=timeout)

    resp_text = (resp_body or b"").decode("utf-8", errors="replace")
    if not 200 <= status < 300:
        raise network.HttpError(status, safe_url, resp_text)

    try:
        parsed_resp = json.loads(resp_text) if resp_text.strip() else {}
    except ValueError:
        parsed_resp = {"raw": resp_text[:400]}

    return {
        "executed": True,
        "target": target,
        "endpoint": safe_url.split("?", 1)[0],
        "status": status,
        "response": parsed_resp,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify human Verdict SHA-256 and export/publish a finished static post bundle."
    )
    parser.add_argument("--run-dir", required=True, type=Path, help="Path to `<workspace>/.../runs/<run_id>`.")
    parser.add_argument(
        "--target",
        required=True,
        choices=("postiz", "trypost", "webhook"),
        help="Target publisher payload format.",
    )
    parser.add_argument("--channel", default=None, help="Optional single-channel filter (e.g. linkedin, x-twitter).")
    parser.add_argument("--webhook-url", default="", help="HTTPS webhook destination for `--target webhook --execute`.")
    parser.add_argument("--schedule-at", default=None, help="Optional ISO-8601 schedule timestamp for postiz/trypost.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=None,
        help="Verify gate and print mapped payload JSON without network calls (default).",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        default=False,
        help="Opt-in: actually POST the verified payload over HTTPS (requires target credentials/URL).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.dry_run and args.execute:
        parser.error("cannot combine `--dry-run` and `--execute`")
    dry_run = not bool(args.execute)

    try:
        gate = verify_publish_gate(args.run_dir)
        bundle = gate["bundle"]
        if args.target == "postiz":
            payload = map_to_postiz(bundle, channel=args.channel, schedule_at=args.schedule_at, run_dir=args.run_dir)
        elif args.target == "trypost":
            payload = map_to_trypost(bundle, channel=args.channel, schedule_at=args.schedule_at, run_dir=args.run_dir)
        else:
            payload = map_to_webhook(bundle, channel=args.channel, run_dir=args.run_dir, verification=gate)

        result: dict = {
            "ok": True,
            "dry_run": dry_run,
            "target": args.target,
            "verification": {
                "mode": gate["mode"],
                "run_id": gate["run_id"],
                "post_sha256": gate["post_sha256"],
                "verified_outputs": gate["verified_outputs"],
            },
            "payload": payload,
        }
        if not dry_run:
            result["delivery"] = execute_publish(args.target, payload, webhook_url=args.webhook_url)
    except Exception as exc:
        err = {"ok": False, "error": str(exc), "type": type(exc).__name__}
        print(json.dumps(err, indent=2, ensure_ascii=False))
        return 1

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
