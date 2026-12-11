"""Cloud object-storage adapter (S3 / Cloudflare R2 compatible) satisfying `adapters.storage.Storage`.

Every operation is strictly confined under `<prefix>/<tenant_id>/<rel>` so multiple tenants sharing
one bucket / `ObjectStoreClient` are completely isolated. Signed read URLs pass through the SSRF
validator (`adapters.network.validate_url`) before leaving the adapter.

Adapters import nothing from `core/`.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
from fnmatch import fnmatchcase
from typing import Protocol, runtime_checkable
from urllib.parse import quote

from adapters import network
from adapters.storage import Storage, UnsafePathError, normalize_rel


@runtime_checkable
class ObjectStoreClient(Protocol):
    """Minimal S3 / Cloudflare R2 object-store client contract."""

    def get_object(self, key: str) -> bytes | None: ...
    def put_object(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        sha256: str = "",
    ) -> None: ...
    def delete_object(self, key: str) -> bool: ...
    def list_keys(self, prefix: str) -> list[str]: ...
    def presign_get(self, key: str, *, expires_s: int = 900) -> str: ...


class InMemoryObjectStore:
    """In-memory `ObjectStoreClient` for unit tests and local cloud-storage simulation."""

    def __init__(self, *, bucket: str = "openclips-workspaces", host: str = "r2.example.invalid") -> None:
        self.bucket = bucket
        self.host = host
        self._objects: dict[str, bytes] = {}
        self._meta: dict[str, dict[str, str]] = {}

    def get_object(self, key: str) -> bytes | None:
        data = self._objects.get(key)
        return bytes(data) if data is not None else None

    def put_object(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str = "application/octet-stream",
        sha256: str = "",
    ) -> None:
        raw = bytes(data)
        self._objects[key] = raw
        self._meta[key] = {
            "content_type": content_type,
            "sha256": sha256 or hashlib.sha256(raw).hexdigest(),
        }

    def delete_object(self, key: str) -> bool:
        self._meta.pop(key, None)
        return self._objects.pop(key, None) is not None

    def list_keys(self, prefix: str) -> list[str]:
        return sorted(k for k in self._objects if k.startswith(prefix))

    def presign_get(self, key: str, *, expires_s: int = 900) -> str:
        if isinstance(expires_s, bool) or not isinstance(expires_s, int) or expires_s <= 0:
            raise ValueError(f"expires_s must be a positive integer; got {expires_s!r}")
        sig = hashlib.sha256(f"{self.bucket}/{key}:{expires_s}".encode("utf-8")).hexdigest()[:32]
        encoded = quote(key.lstrip("/"), safe="/")
        return f"https://{self.host}/{self.bucket}/{encoded}?expires={expires_s}&sig={sig}"

    def metadata(self, key: str) -> dict[str, str] | None:
        meta = self._meta.get(key)
        return dict(meta) if meta is not None else None


def _validate_tenant_id(tenant_id: str) -> str:
    """Ensure `tenant_id` is a single safe path segment with no traversal or separators."""
    if not isinstance(tenant_id, str) or not tenant_id or tenant_id.strip() != tenant_id:
        raise UnsafePathError(f"tenant_id must be a non-empty single path segment; got {tenant_id!r}")
    if (
        "\x00" in tenant_id
        or "/" in tenant_id
        or "\\" in tenant_id
        or tenant_id in (".", "..")
        or ".." in tenant_id
    ):
        raise UnsafePathError(f"unsafe tenant_id: {tenant_id!r}")
    norm = normalize_rel(tenant_id)
    if not norm or "/" in norm or norm != tenant_id:
        raise UnsafePathError(f"unsafe tenant_id: {tenant_id!r}")
    return norm


def _match_segments(path_parts: list[str], pat_parts: list[str]) -> bool:
    if not pat_parts:
        return not path_parts
    head, *tail = pat_parts
    if head == "**":
        if _match_segments(path_parts, tail):
            return True
        if path_parts:
            return _match_segments(path_parts[1:], pat_parts)
        return False
    if not path_parts:
        return False
    return fnmatchcase(path_parts[0], head) and _match_segments(path_parts[1:], tail)


class CloudStorage:
    """Tenant-isolated `Storage` backed by any S3/R2-compatible `ObjectStoreClient`."""

    def __init__(
        self,
        client: ObjectStoreClient,
        *,
        tenant_id: str,
        prefix: str = "workspaces",
        bucket: str = "",
    ) -> None:
        self.client = client
        self.tenant_id = _validate_tenant_id(tenant_id)
        norm_prefix = normalize_rel(prefix) if prefix else ""
        self.prefix = norm_prefix
        self.bucket = bucket
        self._base_prefix = f"{norm_prefix}/{self.tenant_id}" if norm_prefix else self.tenant_id
        self._scope = f"{self._base_prefix}/"
        self._dirs: set[str] = {""}

    def object_key(self, rel: str) -> str:
        """Return the fully qualified object key confined under this tenant's prefix."""
        norm = normalize_rel(rel)
        if not norm:
            raise UnsafePathError("cannot address workspace root as an object key")
        return f"{self._scope}{norm}"

    def _rel_from_key(self, key: str) -> str | None:
        if not key.startswith(self._scope):
            return None
        return key[len(self._scope):]

    def _record_parents(self, norm: str) -> None:
        parts = norm.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            self._dirs.add("/".join(parts[:i]))

    def exists(self, rel: str) -> bool:
        norm = normalize_rel(rel)
        if not norm:
            return True
        if norm in self._dirs:
            return True
        key = f"{self._scope}{norm}"
        if self.client.get_object(key) is not None:
            return True
        return bool(self.client.list_keys(f"{key}/"))

    def read_bytes(self, rel: str) -> bytes:
        norm = normalize_rel(rel)
        if not norm:
            raise UnsafePathError("cannot read bytes from workspace root")
        data = self.client.get_object(f"{self._scope}{norm}")
        if data is None:
            raise FileNotFoundError(norm)
        return data

    def read_text(self, rel: str) -> str:
        return self.read_bytes(rel).decode("utf-8")

    def read_json(self, rel: str):
        return json.loads(self.read_text(rel))

    def write_bytes(self, rel: str, data: bytes, *, content_type: str | None = None) -> str:
        norm = normalize_rel(rel)
        if not norm:
            raise UnsafePathError("cannot write bytes to workspace root")
        raw = bytes(data)
        digest = hashlib.sha256(raw).hexdigest()
        ctype = content_type or mimetypes.guess_type(norm)[0] or "application/octet-stream"
        self.client.put_object(f"{self._scope}{norm}", raw, content_type=ctype, sha256=digest)
        self._record_parents(norm)
        return norm

    def write_text(self, rel: str, text: str) -> str:
        return self.write_bytes(rel, text.encode("utf-8"), content_type="text/plain; charset=utf-8")

    def write_json(self, rel: str, obj) -> str:
        encoded = (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        return self.write_bytes(rel, encoded, content_type="application/json; charset=utf-8")

    def delete(self, rel: str) -> bool:
        norm = normalize_rel(rel)
        if not norm:
            raise UnsafePathError("cannot delete workspace root")
        return bool(self.client.delete_object(f"{self._scope}{norm}"))

    def list_dir(self, rel: str = "") -> list[str]:
        norm = normalize_rel(rel)
        search_prefix = f"{self._scope}{norm}/" if norm else self._scope
        names: set[str] = set()
        for key in self.client.list_keys(search_prefix):
            if not key.startswith(search_prefix):
                continue
            rest = key[len(search_prefix):]
            if rest:
                names.add(rest.split("/", 1)[0])
        dir_prefix = f"{norm}/" if norm else ""
        for folder in self._dirs:
            if not folder or not folder.startswith(dir_prefix):
                continue
            rest = folder[len(dir_prefix):]
            if rest:
                names.add(rest.split("/", 1)[0])
        return sorted(name for name in names if not name.startswith("."))

    def glob(self, pattern: str) -> list[str]:
        norm = normalize_rel(pattern)
        if not norm:
            return []
        pat_parts = norm.split("/")
        matches: list[str] = []
        for key in self.client.list_keys(self._scope):
            rel = self._rel_from_key(key)
            if rel and _match_segments(rel.split("/"), pat_parts):
                matches.append(rel)
        return sorted(matches)

    def mkdir(self, rel: str, *, exist_ok: bool = True) -> None:
        norm = normalize_rel(rel)
        if not exist_ok:
            if not norm or norm in self._dirs or self.client.list_keys(f"{self._scope}{norm}/"):
                raise FileExistsError(norm or ".")
        if not norm:
            self._dirs.add("")
            return
        parts = norm.split("/")
        for i in range(1, len(parts) + 1):
            self._dirs.add("/".join(parts[:i]))

    def signed_read_url(self, rel: str, *, expires_s: int = 900) -> str:
        """Generate a presigned HTTPS read URL for `rel` and validate it against SSRF."""
        if isinstance(expires_s, bool) or not isinstance(expires_s, int) or expires_s <= 0:
            raise ValueError(f"expires_s must be a positive integer; got {expires_s!r}")
        key = self.object_key(rel)
        url = self.client.presign_get(key, expires_s=expires_s)
        return network.validate_url(url)


assert isinstance(CloudStorage(InMemoryObjectStore(), tenant_id="probe"), Storage)
