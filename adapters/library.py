"""OpenClips Platform Library adapter: Elements, Avatars (BytePlus Seedance sync), Environments, and Uploads.

Pure adapter: zero imports from `core/`. All HTTP traffic flows through `adapters.network` via
`adapters.providers.openclips_api`, and all image reading/resizing flows through `adapters.pictures`.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import time
from pathlib import Path

from adapters import env, pictures
from adapters.providers import Refused, openclips_api

MAX_POLL_WAIT_S = 25
POLL_INTERVAL_S = 3.0
AVATAR_TRAIN_LIST_CREDITS = 25.0
AVATAR_PHOTO_MAX_SIDE = 2048
AVATAR_PHOTO_MAX_BYTES = 5_000_000

_AVATAR_READY_STATES = frozenset({"ready", "succeeded", "completed", "done"})
_AVATAR_FAILED_STATES = frozenset({"failed", "error", "cancelled", "canceled"})
_AVATAR_RUNNING_STATES = frozenset({"training", "pending", "queued", "processing", "running", "in_progress"})
_MEDIA_EXT_TO_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def configured() -> bool:
    """Return True when `OPENCLIPS_API_KEY` is configured (`OPENCLIPS_API_BASE` defaults to https://api.openclips.ai)."""
    return bool(env.get(openclips_api.KEY_ENV).strip())


def supported_types() -> dict:
    """Return canonical remote Library asset types, accepted aliases, and upload defaults."""
    return {
        "canonical": ["character", "outfit", "location", "environment", "style", "reference"],
        "aliases": dict(openclips_api.CAST_TO_ELEMENT_TYPE),
        "upload_default_labels": dict(openclips_api.ELEMENT_UPLOAD_DEFAULT_LABEL),
        "environment_categories": sorted(openclips_api.ENVIRONMENT_CATEGORIES),
    }


def _normalize_asset_type(raw_type: str) -> tuple[str, bool]:
    """Return `(element_type, is_environment)` for a user-supplied asset type or alias."""
    norm = str(raw_type or "").strip().lower()
    if norm == "environment":
        return "location", True
    mapped = openclips_api.CAST_TO_ELEMENT_TYPE.get(norm)
    if not mapped:
        allowed = sorted({*openclips_api.CAST_TO_ELEMENT_TYPE.keys(), "environment"})
        raise Refused(f"Unknown library asset type {raw_type!r}; expected one of: {', '.join(allowed)}.")
    return mapped, False


def _digest(obj: object) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _prepare_local_image(path: Path) -> tuple[bytes, str, str, str]:
    """Read, validate, and size-fit a local image file. Returns `(blob, content_type, filename, sha256)`."""
    p = Path(path).expanduser().resolve()
    if not p.is_file():
        raise Refused(f"Image file does not exist: {path}")
    raw_bytes = p.read_bytes()
    if not raw_bytes:
        raise Refused(f"Image file is empty: {path}")
    sha = hashlib.sha256(raw_bytes).hexdigest()
    ext = p.suffix.lower()
    guess_ct = _MEDIA_EXT_TO_MIME.get(ext) or mimetypes.guess_type(p.name)[0] or "image/jpeg"
    if not guess_ct.startswith("image/"):
        raise Refused(f"File is not a supported image ({guess_ct}): {p.name}")

    # Resize/re-encode oversized photos cleanly using adapters.pictures (matches OpenClips 2048px / 5MB limits).
    try:
        blob, content_type, _ = pictures.read(
            p.parent,
            {"file": p.name, "sha256": sha},
            (AVATAR_PHOTO_MAX_SIDE, AVATAR_PHOTO_MAX_BYTES),
        )
    except pictures.TooLarge as exc:
        raise Refused(str(exc)) from None
    except Exception:
        blob, content_type = raw_bytes, guess_ct

    filename = openclips_api._upload_filename(p.name, content_type)
    return blob, content_type, filename, sha


def _normalize_avatar(raw: dict) -> dict:
    aid = raw.get("id")
    seedance_uri = raw.get("seedanceAssetUri") or raw.get("seedance_asset_uri")
    status_raw = raw.get("trainingStatus") if "trainingStatus" in raw else raw.get("training_status")
    is_stock = bool(raw.get("isStock") if "isStock" in raw else raw.get("is_stock", False))
    status = str(status_raw).strip().lower() if status_raw is not None else ("ready" if is_stock else "unknown")
    return {
        "id": int(aid) if aid is not None else None,
        "ref": openclips_api.avatar_ref(aid) if aid is not None else None,
        "name": str(raw.get("name") or ""),
        "gender": raw.get("gender"),
        "is_stock": is_stock,
        "training_status": status,
        "seedance_asset_uri": str(seedance_uri) if seedance_uri else None,
        "seedance_ready": bool(seedance_uri) and status in _AVATAR_READY_STATES,
        "heygen_avatar_id": raw.get("heygenAvatarId") or raw.get("heygen_avatar_id"),
        "image_url": raw.get("imageUrl") or raw.get("image_url"),
        "error_message": raw.get("errorMessage") or raw.get("error_message"),
        "retryable": raw.get("retryable"),
    }


def _normalize_element(raw: dict, avatar_by_id: dict[int, dict]) -> dict:
    eid = int(raw["id"])
    name = str(raw.get("name") or "")
    owner_id = raw.get("ownerElementId") if "ownerElementId" in raw else raw.get("owner_element_id")
    ref = openclips_api.element_ref(owner_id, eid) if owner_id is not None else openclips_api.element_ref(eid)
    avatar_id = raw.get("avatarId") if "avatarId" in raw else raw.get("avatar_id")
    linked_avatar = avatar_by_id.get(int(avatar_id)) if avatar_id is not None else None
    looks_out = []
    for look in raw.get("looks") or ():
        if isinstance(look, dict) and look.get("id") is not None:
            lid = int(look["id"])
            looks_out.append({
                "id": lid,
                "ref": openclips_api.element_ref(eid, lid),
                "name": str(look.get("name") or ""),
                "mention": f"@{look.get('name') or ''}",
                "status": look.get("status"),
                "cover_url": look.get("coverUrl") or look.get("cover_url"),
            })
    images_out = []
    for img in raw.get("images") or ():
        if isinstance(img, dict):
            images_out.append({
                "id": img.get("id"),
                "creative_id": img.get("creativeId") if "creativeId" in img else img.get("creative_id"),
                "label": img.get("label"),
                "position": img.get("position"),
                "image_url": img.get("imageUrl") or img.get("image_url"),
                "broken": bool(img.get("broken", False)),
            })
    return {
        "id": eid,
        "ref": ref,
        "mention": f"@{name}",
        "type": str(raw.get("type") or ""),
        "name": name,
        "description": raw.get("description"),
        "status": str(raw.get("status") or ""),
        "cover_url": raw.get("coverUrl") or raw.get("cover_url"),
        "image_count": int(raw.get("imageCount") if "imageCount" in raw else len(images_out)),
        "broken": bool(raw.get("broken", False)),
        "images": images_out,
        "owner_element_id": int(owner_id) if owner_id is not None else None,
        "looks": looks_out,
        "avatar_id": int(avatar_id) if avatar_id is not None else None,
        "avatar_ref": openclips_api.avatar_ref(avatar_id) if avatar_id is not None else None,
        "seedance_asset_uri": linked_avatar["seedance_asset_uri"] if linked_avatar else None,
        "seedance_ready": bool(linked_avatar["seedance_ready"]) if linked_avatar else False,
        "avatar_training_status": linked_avatar["training_status"] if linked_avatar else None,
        "voice_id": raw.get("voiceId") if "voiceId" in raw else raw.get("voice_id"),
    }


def _normalize_environment(raw: dict) -> dict:
    return {
        "id": raw.get("id"),
        "label": str(raw.get("label") or ""),
        "category": raw.get("category"),
        "source": raw.get("source"),
        "status": raw.get("status"),
        "thumb_url": raw.get("thumbUrl") or raw.get("thumb_url"),
        "is_stock": bool(raw.get("isStock") if "isStock" in raw else raw.get("is_stock", False)),
    }


def list_assets(
    *,
    element_type: str | None = None,
    search: str | None = None,
    owner_element_id: int | None = None,
    include_avatars: bool = True,
    include_stock: bool = False,
    include_environments: bool = True,
    include_creatives: bool = False,
    include_products: bool = False,
    include_kinds: bool = False,
    limit: int = 50,
) -> dict:
    """List remote OpenClips Library assets (Elements, Avatars, Environments, optional Creatives/Products)."""
    base, headers = openclips_api._auth()
    ws_id = openclips_api.discover_workspace(headers, base)
    size = max(1, min(100, int(limit)))

    el_types: list[str] = []
    if element_type and str(element_type).strip():
        mapped_type, _ = _normalize_asset_type(element_type)
        el_types.append(mapped_type)

    el_page = openclips_api.list_elements(
        base,
        headers,
        ws_id,
        element_types=el_types,
        search=search,
        owner_element_id=owner_element_id,
        page=1,
        size=size,
    )
    raw_elements = [e for e in (el_page.get("items") or ()) if isinstance(e, dict)]

    avatars_list: list[dict] = []
    avatar_by_id: dict[int, dict] = {}
    if include_avatars:
        av_page = openclips_api.list_avatars(
            base,
            headers,
            ws_id,
            is_stock=None if include_stock else False,
            search=search,
            page=1,
            size=size,
        )
        for item in av_page.get("items") or ():
            if isinstance(item, dict):
                norm = _normalize_avatar(item)
                avatars_list.append(norm)
                if norm["id"] is not None:
                    avatar_by_id[norm["id"]] = norm

    # Ensure every Character Element's linked avatar is hydrated so seedanceAssetUri is always accurate.
    for el in raw_elements:
        aid = el.get("avatarId") if "avatarId" in el else el.get("avatar_id")
        if aid is not None and int(aid) not in avatar_by_id:
            try:
                raw_av = openclips_api.get_avatar(base, headers, ws_id, int(aid))
                if raw_av:
                    norm_av = _normalize_avatar(raw_av)
                    if norm_av["id"] is not None:
                        avatar_by_id[norm_av["id"]] = norm_av
            except Exception:
                pass

    elements_out = [_normalize_element(el, avatar_by_id) for el in raw_elements]

    environments_out: list[dict] = []
    if include_environments:
        env_page = openclips_api.list_environments(base, headers, ws_id, page=1, size=size)
        for item in env_page.get("items") or ():
            if isinstance(item, dict):
                norm_env = _normalize_environment(item)
                if not search or search.strip().lower() in norm_env["label"].lower():
                    environments_out.append(norm_env)

    out: dict = {
        "workspace_id": ws_id,
        "elements_total": int(el_page.get("total") or len(elements_out)),
        "elements": elements_out,
        "avatars": avatars_list,
        "environments": environments_out,
    }
    if include_kinds:
        out["kinds"] = openclips_api.list_element_kinds(base, headers, ws_id)
    if include_creatives:
        cr_page = openclips_api.list_creatives(base, headers, ws_id, page=1, size=min(size, 50))
        out["creatives_total"] = int(cr_page.get("total") or 0)
        out["creatives"] = [
            {
                "id": c.get("id"),
                "name": c.get("name"),
                "media_kind": c.get("mediaKind") or c.get("media_kind"),
                "image_url": c.get("imageUrl") or c.get("image_url"),
                "video_url": c.get("videoUrl") or c.get("video_url"),
                "status": c.get("actionStatus") or c.get("action_status"),
            }
            for c in (cr_page.get("items") or ())
            if isinstance(c, dict)
        ]
    if include_products:
        pr_page = openclips_api.list_products(base, headers, ws_id, page=1, size=min(size, 50))
        out["products_total"] = int(pr_page.get("total") or 0)
        out["products"] = [
            {
                "id": p.get("id"),
                "name": p.get("name"),
                "brand_id": p.get("brandId") or p.get("brand_id"),
                "image_urls": list(p.get("imageUrls") or ()),
            }
            for p in (pr_page.get("items") or ())
            if isinstance(p, dict)
        ]
    return out


def preview_register(
    *,
    name: str,
    element_type: str,
    files: list[str] | tuple[str, ...] = (),
    creative_ids: list[int] | tuple[int, ...] = (),
    label: str | None = None,
    description: str | None = None,
    element_id: int | None = None,
    owner_element_id: int | None = None,
    avatar_id: int | None = None,
    train_avatar: bool = False,
    gender: str | None = None,
    rights_attested: bool = False,
    category: str | None = None,
    also_create_element: bool = True,
) -> dict:
    """Validate inputs and return a free Money Gate estimate before any paid Avatar training."""
    clean_name = str(name or "").strip()
    if not clean_name:
        raise Refused("Library asset `name` must be non-empty.")
    mapped_type, is_env = _normalize_asset_type(element_type)
    if category is not None and str(category).strip():
        norm_cat = str(category).strip().lower()
        if norm_cat not in openclips_api.ENVIRONMENT_CATEGORIES:
            raise Refused(
                f"Unknown environment category {category!r}; expected one of: {', '.join(sorted(openclips_api.ENVIRONMENT_CATEGORIES))}."
            )
    if gender is not None and str(gender).strip():
        if str(gender).strip().lower() not in ("male", "female"):
            raise Refused(f"Avatar `gender` must be 'Male' or 'Female'; got {gender!r}.")

    file_records: list[dict] = []
    for raw_path in files or ():
        blob, ct, fname, sha = _prepare_local_image(Path(raw_path))
        file_records.append({"file": str(Path(raw_path).expanduser()), "filename": fname, "content_type": ct, "bytes": len(blob), "sha256": sha})

    cids = [int(openclips_api._valid_positive_id(cid, "creative_id")) for cid in (creative_ids or ())]

    if is_env and not file_records:
        raise Refused("Registering an `environment` requires at least one local image in `file` or `files`.")

    if train_avatar:
        if mapped_type != "character":
            raise Refused("`train_avatar: true` is only supported for `character` (or `avatar` / `person`) assets.")
        if rights_attested is not True:
            raise Refused(
                "Avatar training requires explicit `rights_attested: true` confirming permission for the person's likeness."
            )
        if not file_records and element_id is None:
            raise Refused("`train_avatar: true` requires 1 to 6 local photo files (or an existing `element_id` with photos).")
        if len(file_records) > 6:
            raise Refused(f"Avatar training accepts at most 6 source photos; got {len(file_records)}.")

    if not train_avatar:
        return {"free": True, "total_usd": 0.0, "credits": 0.0, "element_type": mapped_type, "is_environment": is_env}

    credits = AVATAR_TRAIN_LIST_CREDITS
    usd = round(credits * openclips_api.USD_PER_CREDIT, 4)
    basis = "list"
    rows = [{
        "item": clean_name,
        "action": "avatar_train",
        "credits": credits,
        "usd": usd,
        "basis": basis,
    }]
    leaves = [{"file": rec["file"], "sha256": rec["sha256"], "bytes": rec["bytes"], "to": "openclips_api"} for rec in file_records]
    digest_input = {
        "op": "library_register_avatar",
        "name": clean_name,
        "element_type": mapped_type,
        "element_id": element_id,
        "gender": gender,
        "files": [r["sha256"] for r in file_records],
        "creative_ids": cids,
        "credits": credits,
    }
    return {
        "free": False,
        "digest": _digest(digest_input)[:16],
        "total_usd": usd,
        "credits": credits,
        "rows": rows,
        "leaves": leaves,
        "element_type": mapped_type,
        "is_environment": is_env,
    }


def check_avatar(avatar_id: int | str, *, wait_s: int = 0) -> dict:
    """Read or poll an OpenClips Avatar (`GET .../avatars/{id}/`) up to `wait_s` (<= 25 s)."""
    base, headers = openclips_api._auth()
    ws_id = openclips_api.discover_workspace(headers, base)
    clamped = max(0, min(MAX_POLL_WAIT_S, int(wait_s or 0)))
    deadline = time.monotonic() + clamped

    raw = openclips_api.get_avatar(base, headers, ws_id, avatar_id)
    norm = _normalize_avatar(raw)
    while (
        norm["training_status"] in _AVATAR_RUNNING_STATES
        and not norm["seedance_ready"]
        and time.monotonic() < deadline
    ):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(POLL_INTERVAL_S, remaining))
        raw = openclips_api.get_avatar(base, headers, ws_id, avatar_id)
        norm = _normalize_avatar(raw)
    return {
        "workspace_id": ws_id,
        "avatar": norm,
        "ready": norm["seedance_ready"] or norm["training_status"] in _AVATAR_READY_STATES,
        "failed": norm["training_status"] in _AVATAR_FAILED_STATES,
        "running": norm["training_status"] in _AVATAR_RUNNING_STATES,
    }


def register_asset(
    *,
    name: str,
    element_type: str,
    files: list[str] | tuple[str, ...] = (),
    creative_ids: list[int] | tuple[int, ...] = (),
    label: str | None = None,
    description: str | None = None,
    element_id: int | None = None,
    owner_element_id: int | None = None,
    avatar_id: int | None = None,
    voice_id: int | None = None,
    train_avatar: bool = False,
    gender: str | None = None,
    rights_attested: bool = False,
    category: str | None = None,
    also_create_element: bool = True,
    wait_s: int = 0,
) -> dict:
    """Upload local image(s) into OpenClips Library and create/update Element, Environment, and/or Avatar."""
    # Re-run local validation before opening the network.
    preview_register(
        name=name,
        element_type=element_type,
        files=files,
        creative_ids=creative_ids,
        label=label,
        description=description,
        element_id=element_id,
        owner_element_id=owner_element_id,
        avatar_id=avatar_id,
        train_avatar=train_avatar,
        gender=gender,
        rights_attested=rights_attested,
        category=category,
        also_create_element=also_create_element,
    )

    clean_name = str(name).strip()
    mapped_type, is_env = _normalize_asset_type(element_type)
    base, headers = openclips_api._auth()
    ws_id = openclips_api.discover_workspace(headers, base)

    uploaded_creatives: list[dict] = []
    for raw_path in files or ():
        blob, ct, fname, sha = _prepare_local_image(Path(raw_path))
        up = openclips_api.upload_creative(base, headers, ws_id, blob, ct, fname)
        uploaded_creatives.append({
            "creative_id": up["creative_id"],
            "image_url": up["image_url"],
            "content_type": ct,
            "filename": fname,
            "sha256": sha,
        })

    all_cids = [int(c["creative_id"]) for c in uploaded_creatives] + [
        int(openclips_api._valid_positive_id(cid, "creative_id")) for cid in (creative_ids or ())
    ]
    # Preserve order while deduplicating creative IDs
    dedup_cids = list(dict.fromkeys(all_cids))

    result: dict = {
        "workspace_id": ws_id,
        "uploaded_creatives": uploaded_creatives,
        "element": None,
        "environment": None,
        "avatar": None,
    }

    if is_env:
        first_up = uploaded_creatives[0]
        env_raw = openclips_api.upload_environment(
            base,
            headers,
            ws_id,
            label=clean_name,
            thumb_url=first_up["image_url"],
            category=category,
            mime_type=first_up["content_type"],
        )
        result["environment"] = _normalize_environment(env_raw)
        if not also_create_element:
            return result

    upload_label = (
        str(label).strip()
        if label and str(label).strip()
        else openclips_api.ELEMENT_UPLOAD_DEFAULT_LABEL[mapped_type]
    )

    synced = openclips_api.sync_cast_element(
        base,
        headers,
        ws_id,
        name=clean_name,
        kind=mapped_type,
        creative_ids=dedup_cids,
        description=description,
        element_id=element_id,
        label=upload_label,
        avatar_id=avatar_id,
        voice_id=voice_id,
        owner_element_id=owner_element_id,
    )

    avatar_norm: dict | None = None
    if train_avatar and mapped_type == "character":
        source_urls = [u["image_url"] for u in uploaded_creatives if u.get("image_url")]
        if not source_urls:
            for img in synced.get("images") or ():
                if isinstance(img, dict) and img.get("label") != "sheet" and not img.get("broken"):
                    u = img.get("imageUrl") or img.get("image_url")
                    if u:
                        source_urls.append(str(u))
        source_urls = source_urls[:6]
        if not source_urls:
            raise Refused("Could not find a non-sheet source photo URL on this character to train an avatar.")

        raw_av = openclips_api.train_avatar(
            base,
            headers,
            ws_id,
            name=clean_name,
            source_image_urls=source_urls,
            rights_attested=True,
            gender=gender,
        )
        new_aid = int(raw_av["id"])
        synced = openclips_api.sync_cast_element(
            base,
            headers,
            ws_id,
            name=clean_name,
            kind="character",
            creative_ids=(),
            element_id=synced["id"],
            avatar_id=new_aid,
        )
        if wait_s and int(wait_s) > 0:
            polled = check_avatar(new_aid, wait_s=int(wait_s))
            avatar_norm = polled["avatar"]
        else:
            avatar_norm = _normalize_avatar(raw_av)
    elif synced.get("avatar_id") is not None:
        try:
            raw_av = openclips_api.get_avatar(base, headers, ws_id, int(synced["avatar_id"]))
            if raw_av:
                avatar_norm = _normalize_avatar(raw_av)
        except Exception:
            pass

    avatar_map = {avatar_norm["id"]: avatar_norm} if (avatar_norm and avatar_norm.get("id") is not None) else {}
    el_raw = synced.get("raw") if isinstance(synced.get("raw"), dict) and synced["raw"].get("id") is not None else {
        "id": synced["id"],
        "type": synced["type"],
        "name": synced["name"],
        "status": synced["status"],
        "avatarId": synced.get("avatar_id"),
        "ownerElementId": synced.get("owner_element_id"),
        "coverUrl": synced.get("cover_url"),
        "images": synced.get("images") or [],
    }
    result["element"] = _normalize_element(el_raw, avatar_map)
    result["avatar"] = avatar_norm
    return result
