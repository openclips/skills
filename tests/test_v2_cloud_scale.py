"""Tests for Phase 3 Slice 3.3: Cloud R2 Storage, Cloud Linux Render Worker,
OpenClips Elements / raw pass-through, and HTTP MCP multi-tenant scale hardening.

Zero live network calls: every HTTP exchange is mocked at `adapters.network.request`.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from adapters import cloud_renderer, cloud_storage, http_server, network, providers, renderer, video_engine
from adapters.cloud_storage import CloudStorage, InMemoryObjectStore, ObjectStoreClient
from adapters.providers import openclips_api
from adapters.storage import Storage, UnsafePathError
from core import data
from tests.corekit import Wire, mp4, png

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://api.openclips.example"
TOKEN = "oc-scale-test-token"
WS_ID = "ws_77"
RENDERS = f"/api/workspaces/{WS_ID}/media/renders/"   # the live hosted render route


def _render_body() -> dict:
    """One checked render body: a vertical three-second page with nothing bound."""
    return cloud_renderer.build_render_request(
        [{"path": "index.html", "text": "<!doctype html><html><body><div id=\"root\"></div></body></html>"}],
        duration_s=3.0,
        width=1080,
        height=1920,
        quality="standard",
    )


# --- 1. CloudStorage (S3 / Cloudflare R2 Adapter) ------------------------------------------------


class TestCloudStorage:
    def test_satisfies_storage_protocol_and_full_crud(self):
        client = InMemoryObjectStore(bucket="prod-r2")
        assert isinstance(client, ObjectStoreClient)

        cs = CloudStorage(client, tenant_id="tenant_alpha", prefix="workspaces", bucket="prod-r2")
        assert isinstance(cs, Storage)

        # Bytes roundtrip + SHA-256 metadata passed to put_object
        raw = b"\x89PNG\r\n\x1a\nhello"
        assert cs.write_bytes("assets/hero.png", raw) == "assets/hero.png"
        assert cs.exists("assets/hero.png") is True
        assert cs.read_bytes("assets/hero.png") == raw
        meta = client.metadata("workspaces/tenant_alpha/assets/hero.png")
        assert meta is not None
        assert meta["sha256"] == hashlib.sha256(raw).hexdigest()
        assert meta["content_type"] == "image/png"

        # Text and JSON roundtrip
        cs.write_text("notes/brief.txt", "hello cloud")
        assert cs.read_text("notes/brief.txt") == "hello cloud"
        cs.write_json("accounts/a_1/account.json", {"id": "a_1", "lang": "en"})
        assert cs.read_json("accounts/a_1/account.json") == {"id": "a_1", "lang": "en"}

        # mkdir, exists, list_dir, glob
        cs.mkdir("renders/2026")
        assert cs.exists("renders/2026") is True
        with pytest.raises(FileExistsError):
            cs.mkdir("renders/2026", exist_ok=False)

        assert cs.list_dir("") == ["accounts", "assets", "notes", "renders"]
        assert cs.list_dir("accounts") == ["a_1"]
        assert cs.list_dir("accounts/a_1") == ["account.json"]
        assert cs.glob("accounts/*/account.json") == ["accounts/a_1/account.json"]
        assert cs.glob("**/*.json") == ["accounts/a_1/account.json"]
        assert cs.glob("*.png") == []
        assert cs.glob("assets/*.png") == ["assets/hero.png"]

        # Delete
        assert cs.delete("notes/brief.txt") is True
        assert cs.delete("notes/brief.txt") is False
        assert cs.exists("notes/brief.txt") is False
        with pytest.raises(FileNotFoundError):
            cs.read_bytes("notes/brief.txt")

    def test_strict_multi_tenant_isolation_on_shared_object_store(self):
        shared = InMemoryObjectStore(bucket="shared-r2")
        tenant_a = CloudStorage(shared, tenant_id="tenant_a")
        tenant_b = CloudStorage(shared, tenant_id="tenant_b")

        tenant_a.write_json("accounts/a_1/secret.json", {"owner": "A"})
        tenant_b.write_json("accounts/b_1/secret.json", {"owner": "B"})
        tenant_b.write_text("shared_name.txt", "belongs-to-b")

        # Tenant A cannot see, list, glob, read, or delete Tenant B's keys
        assert tenant_a.exists("accounts/b_1/secret.json") is False
        assert tenant_a.exists("shared_name.txt") is False
        assert tenant_a.list_dir("accounts") == ["a_1"]
        assert tenant_a.glob("**/*") == ["accounts/a_1/secret.json"]
        with pytest.raises(FileNotFoundError):
            tenant_a.read_json("accounts/b_1/secret.json")
        assert tenant_a.delete("shared_name.txt") is False

        # Tenant B's data remains untouched
        assert tenant_b.read_text("shared_name.txt") == "belongs-to-b"
        assert tenant_b.glob("**/*") == ["accounts/b_1/secret.json", "shared_name.txt"]

    @pytest.mark.parametrize("bad_rel", ["../other", "a/../../other", "/etc/passwd", "a\x00b", "C:/Windows"])
    def test_path_traversal_and_unsafe_paths_raise_unsafe_path_error(self, bad_rel):
        cs = CloudStorage(InMemoryObjectStore(), tenant_id="tenant_a")
        with pytest.raises(UnsafePathError):
            cs.read_bytes(bad_rel)
        with pytest.raises(UnsafePathError):
            cs.write_text(bad_rel, "nope")
        with pytest.raises(UnsafePathError):
            cs.delete(bad_rel)
        with pytest.raises(UnsafePathError):
            cs.signed_read_url(bad_rel)

    @pytest.mark.parametrize("bad_tenant", ["", " ", "a/b", "a\\b", "..", ".", "a..b", "t\x001", " lead"])
    def test_invalid_tenant_id_rejected(self, bad_tenant):
        with pytest.raises(UnsafePathError):
            CloudStorage(InMemoryObjectStore(), tenant_id=bad_tenant)

    def test_signed_read_url_validates_ssrf_and_https(self):
        store = InMemoryObjectStore(bucket="r2-bucket")
        cs = CloudStorage(store, tenant_id="tenant_a")
        cs.write_text("runs/r1/film.mp4", "video")

        url = cs.signed_read_url("runs/r1/film.mp4", expires_s=600)
        assert url.startswith("https://r2.example.invalid/r2-bucket/workspaces/tenant_a/runs/r1/film.mp4?")
        assert "sig=" in url
        assert network.validate_url(url) == url

        # Evil store returning non-HTTPS or internal SSRF URLs MUST be blocked
        class BadPresignStore(InMemoryObjectStore):
            def __init__(self, bad_url: str):
                super().__init__()
                self._bad_url = bad_url

            def presign_get(self, key: str, *, expires_s: int = 900) -> str:
                return self._bad_url

        for bad_url in (
            "http://r2.example.invalid/bucket/key?sig=1",
            "https://127.0.0.1/bucket/key?sig=1",
            "https://169.254.169.254/latest/meta-data/",
            "https://localhost/internal",
        ):
            evil_cs = CloudStorage(BadPresignStore(bad_url), tenant_id="tenant_a")
            with pytest.raises(network.UnsafeURL):
                evil_cs.signed_read_url("runs/r1/film.mp4")


# --- 2. Cloud Linux Render Worker & Remote Render Client -----------------------------------------


class TestCloudRenderer:
    def test_worker_manifest_verifies_real_bundled_font_shelf(self):
        manifest = cloud_renderer.worker_manifest()

        assert manifest["worker_schema"] == 1
        assert manifest["os"] == "linux"
        assert manifest["engines"]["default"] == {
            "name": video_engine.EFFECTCRAFT_TOOL,
            "version": video_engine.EFFECTCRAFT_VERSION,
        }
        assert manifest["engines"]["html_fallback"] == {
            "name": renderer.ENGINE,
            "version": renderer.VERSION,
        }
        shelf = manifest["font_shelf"]
        assert shelf["env_var"] == "EFFECTCRAFT_FONT_DIRS"
        assert shelf["container_path"] == "/app/kit/fonts"
        assert shelf["machine_fonts_allowed"] is False

        font_ids = [f["font"] for f in shelf["fonts"]]
        assert font_ids == sorted(font_ids)
        assert {"baskervville-italic", "cormorant-garamond-italic", "inter-variable"}.issubset(set(font_ids))
        for entry in shelf["fonts"]:
            assert entry["present"] is True
            assert entry["sha256_ok"] is True
            assert len(entry["sha256"]) == 64
        assert manifest["all_fonts_verified"] is True

    def test_worker_manifest_flags_corrupted_or_missing_font(self, tmp_path):
        shutil.copytree(video_engine.KIT_FONTS_DIR, tmp_path / "fonts")
        corrupted = tmp_path / "fonts" / "inter-variable.ttf"
        corrupted.write_bytes(b"corrupted-font-bytes")
        (tmp_path / "fonts" / "baskervville-italic.ttf").unlink()

        manifest = cloud_renderer.worker_manifest(fonts_dir=tmp_path / "fonts")
        assert manifest["all_fonts_verified"] is False
        by_id = {f["font"]: f for f in manifest["font_shelf"]["fonts"]}
        assert by_id["inter-variable"]["present"] is True
        assert by_id["inter-variable"]["sha256_ok"] is False
        assert by_id["baskervville-italic"]["present"] is False
        assert by_id["baskervville-italic"]["sha256_ok"] is False
        assert by_id["cormorant-garamond-italic"]["present"] is True
        assert by_id["cormorant-garamond-italic"]["sha256_ok"] is True

    def test_render_remote_submits_polls_and_downloads_mp4(self, monkeypatch, tmp_path):
        clip = mp4(3.0, 1080, 1920)
        video_url = "https://cdn.openclips.example/renders/101.mp4"
        sent = Wire(monkeypatch, {
            ("POST", RENDERS): (202, {"renderId": 101, "credits": 12, "job": "render:101"}),
            ("GET", f"{RENDERS}101/"): [
                {"id": 101, "status": "authoring"},
                {"id": 101, "status": "running"},
                {
                    "id": 101,
                    "status": "done",
                    "output": "mp4",
                    "video": {"creativeId": 9001, "url": video_url, "posterUrl": None},
                    "durationS": 3.0,
                    "width": 1080,
                    "height": 1920,
                    "snapshots": [],
                    "lint": {"errors": [], "warnings": ["one soft warning"]},
                },
            ],
            ("GET", video_url): clip,
        })

        out_mp4 = tmp_path / "out" / "film.mp4"
        body = _render_body()
        result = cloud_renderer.render_remote(
            body,
            out_mp4,
            base_url=BASE,
            auth_token=TOKEN,
            workspace_id=WS_ID,
            expected_credits=12,
            timeout_s=30.0,
        )

        assert result == {
            "engine": renderer.ENGINE,
            "version": "hosted",
            "render_id": 101,
            "job": "render:101",
            "credits": 12,
            "expected_credits": 12,
            "file": str(out_mp4),
            "bytes": len(clip),
            "remote": True,
            "output": "mp4",
            "creative_id": 9001,
            "url": video_url,
            "poster_url": None,
            "duration_s": 3.0,
            "width": 1080,
            "height": 1920,
            "snapshots": [],
            "lint": {"errors": [], "warnings": ["one soft warning"]},
            "reason": "rendered by the OpenClips render service (media/renders)",
        }
        assert out_mp4.read_bytes() == clip

        # The paid request leaves exactly once, on the live route, naming the approved price.
        posts = [c for c in sent.sent if c["method"] == "POST"]
        assert len(posts) == 1 and posts[0]["url"] == f"{BASE}{RENDERS}"
        assert "render_jobs" not in "".join(c["url"] for c in sent.sent)
        post_call = posts[0]
        assert post_call["headers"]["X-Auth-Token"] == TOKEN
        assert post_call["headers"]["User-Agent"] == "openclips/2.0"
        post_body = json.loads(post_call["data"])
        assert post_body == {**body, "expectedCredits": 12}
        assert post_call["headers"]["Idempotency-Key"] == cloud_renderer.request_digest(post_body)
        polls = [c["url"] for c in sent.sent if c["method"] == "GET" and RENDERS in c["url"]]
        assert len(polls) == 3 and all(u.startswith(f"{BASE}{RENDERS}101/?waitS=") for u in polls)
        assert polls[0].endswith("waitS=20")

    @pytest.mark.parametrize("bad_base", [
        "http://localhost:8000",
        "https://169.254.169.254",
        "https://127.0.0.1/api",
        "http://api.openclips.example",
    ])
    def test_render_remote_rejects_ssrf_base_url(self, monkeypatch, tmp_path, bad_base):
        sent = Wire(monkeypatch, {})
        with pytest.raises(network.UnsafeURL):
            cloud_renderer.render_remote(
                _render_body(),
                tmp_path / "out.mp4",
                base_url=bad_base,
                auth_token=TOKEN,
                workspace_id=WS_ID,
                expected_credits=12,
            )
        assert sent.sent == []

    @pytest.mark.parametrize("bad_video_url", [
        "http://cdn.openclips.example/out.mp4",
        "https://169.254.169.254/latest/meta-data/",
        "https://127.0.0.1/out.mp4",
    ])
    def test_render_remote_rejects_ssrf_video_url(self, monkeypatch, tmp_path, bad_video_url):
        sent = Wire(monkeypatch, {
            ("POST", RENDERS): (202, {"renderId": 7, "credits": 12, "job": "render:7"}),
            ("GET", f"{RENDERS}7/"): {
                "id": 7,
                "status": "done",
                "output": "mp4",
                "video": {"creativeId": 1, "url": bad_video_url},
            },
        })
        with pytest.raises(network.UnsafeURL):
            cloud_renderer.render_remote(
                _render_body(),
                tmp_path / "out.mp4",
                base_url=BASE,
                auth_token=TOKEN,
                workspace_id=WS_ID,
                expected_credits=12,
            )
        assert not (tmp_path / "out.mp4").exists()
        assert all(bad_video_url not in c["url"] for c in sent.sent)   # the unsafe address is never fetched

    def test_render_remote_raises_engine_error_on_worker_failure_and_timeout(self, monkeypatch, tmp_path):
        Wire(monkeypatch, {
            ("POST", RENDERS): (202, {"renderId": 8, "credits": 12, "job": "render:8"}),
            ("GET", f"{RENDERS}8/"): {
                "id": 8,
                "status": "failed",
                "error": "missing input clip",
                "lint": {"errors": ["index.html: <video> source not found"], "warnings": []},
            },
        })
        with pytest.raises(video_engine.EngineError, match="missing input clip") as exc_info:
            cloud_renderer.render_remote(
                _render_body(),
                tmp_path / "out.mp4",
                base_url=BASE,
                auth_token=TOKEN,
                workspace_id=WS_ID,
                expected_credits=12,
            )
        assert exc_info.value.fix
        assert exc_info.value.render_id == 8

        Wire(monkeypatch, {
            ("POST", RENDERS): (202, {"renderId": 9, "credits": 12, "job": "render:9"}),
            ("GET", f"{RENDERS}9/"): {"id": 9, "status": "running"},
        })
        with pytest.raises(video_engine.EngineError, match="timed out") as timeout_info:
            cloud_renderer.render_remote(
                _render_body(),
                tmp_path / "out.mp4",
                base_url=BASE,
                auth_token=TOKEN,
                workspace_id=WS_ID,
                expected_credits=12,
                timeout_s=0.0,
            )
        # A render that timed out keeps running and is paid for: the fix fetches it, and never starts it again.
        assert "resume_remote(9" in timeout_info.value.fix
        assert timeout_info.value.uncertain is True


# --- 3. Cloud Linux Render Worker Dockerfile -----------------------------------------------------


class TestCloudWorkerDockerfile:
    def test_dockerfile_pins_engines_font_shelf_zero_system_fonts_and_healthcheck(self):
        dockerfile = ROOT / "deploy" / "cloud-render-worker" / "Dockerfile"
        assert dockerfile.is_file()
        text = dockerfile.read_text(encoding="utf-8")

        assert "FROM python:3.12-slim" in text
        assert f"hyperframes@{renderer.VERSION}" in text
        assert f"EFFECTCRAFT_VERSION={video_engine.EFFECTCRAFT_VERSION}" in text
        assert "EFFECTCRAFT_DOWNLOAD_URL" in text
        assert "EFFECTCRAFT_FONT_DIRS=/app/kit/fonts" in text
        assert "DO_NOT_TRACK=1" in text
        assert "PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium" in text
        assert "CHROME_PATH=/usr/bin/chromium" in text
        assert "/usr/share/fonts" in text
        assert "fc-list" in text
        assert "HEALTHCHECK" in text and "/ready" in text
        assert "8765" in text
        assert "core.mcp" in text and "--http" in text


# --- 4. OpenClips Elements API & Per-Job `raw` Pass-Through --------------------------------------


class TestOpenClipsElementsAndRaw:
    @pytest.fixture(autouse=True)
    def _env(self, monkeypatch):
        openclips_api.clear_cache()
        monkeypatch.setenv("OPENCLIPS_API_KEY", TOKEN)
        monkeypatch.setenv("OPENCLIPS_API_BASE", BASE)
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        yield
        openclips_api.clear_cache()

    def test_per_job_raw_override_flows_to_preview_cost_and_submit(self, monkeypatch, tmp_path):
        rec_default = dict(data.model("openclips-image"))
        req_raw_on = openclips_api.prepare(rec_default, {"prompt": "exact prompt", "shape": "1:1", "raw": True})
        assert req_raw_on["raw"] is True

        rec_raw_true = {**rec_default, "raw": True}
        req_raw_off = openclips_api.prepare(rec_raw_true, {"prompt": "exact prompt", "shape": "1:1", "raw": False})
        assert "raw" not in req_raw_off

        sent = Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/preview_cost/"): [
                {"tokenCost": 4, "currentBalance": 100, "sufficient": True},
                {"tokenCost": 4, "currentBalance": 100, "sufficient": True},
            ],
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/"): [
                {"creative_id": "cr_raw_1"},
                {"creative_id": "cr_raw_2"},
            ],
        })

        openclips_api.preview_cost(rec_default, req_raw_on)
        openclips_api.preview_cost(rec_raw_true, req_raw_off)
        openclips_api.submit(rec_default, req_raw_on, tmp_path)
        openclips_api.submit(rec_raw_true, req_raw_off, tmp_path)

        preview_bodies = [json.loads(s["data"]) for s in sent.sent if "preview_cost/" in s["url"]]
        submit_bodies = [json.loads(s["data"]) for s in sent.sent if s["url"].endswith("/marketplace_proxy/")]
        assert preview_bodies[0]["raw"] is True
        assert "raw" not in preview_bodies[1]
        assert submit_bodies[0]["raw"] is True
        assert "raw" not in submit_bodies[1]

    def test_element_ref_formatting_and_validation(self):
        assert openclips_api.element_ref(42) == "element:42"
        assert openclips_api.element_ref("42") == "element:42"
        assert openclips_api.element_ref(42, 7) == "element:42:look:7"
        assert openclips_api.element_ref("1234567890", "98") == "element:1234567890:look:98"

        for bad_args in ((0,), (-5,), ("01",), ("abc",), (True,), (42, 0), (42, -1), (42, "bad")):
            with pytest.raises((providers.Refused, ValueError)):
                openclips_api.element_ref(*bad_args)

    def test_prepare_and_submit_includes_element_refs_and_attach_to_element(self, monkeypatch, tmp_path):
        ref_bytes = png((30, 60, 90), 32)
        (tmp_path / "ref.png").write_bytes(ref_bytes)
        pic = {"file": "ref.png", "sha256": hashlib.sha256(ref_bytes).hexdigest()}

        rec = dict(data.model("openclips-image"))
        req = openclips_api.prepare(rec, {
            "prompt": "@Maya standing in sunlit studio",
            "shape": "4:5",
            "pictures": [pic],
            "element_refs": ["element:42", "element:42:look:7"],
            "attach_to_element": {"element_id": 42, "label": "sheet"},
        })
        assert req["element_refs"] == ["element:42", "element:42:look:7"]
        assert req["attach_to_element"] == {"elementId": 42, "label": "sheet"}

        with pytest.raises(ValueError, match="invalid element ref"):
            openclips_api.prepare(rec, {"prompt": "x", "shape": "1:1", "element_refs": ["element:0"]})

        sent = Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/presigned_upload_url/"): {
                "uploadUrl": "https://r2.example.invalid/put/1",
                "publicUrl": "https://cdn.example/ref.png",
            },
            ("PUT", "https://r2.example.invalid/put/1"): b"",
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/"): {
                "creative_id": "cr_el_1",
            },
        })

        handle = openclips_api.submit(rec, req, tmp_path)
        assert handle == {"creative_id": "cr_el_1", "workspace_id": WS_ID}
        body = sent.body("marketplace_proxy/")
        assert body["images"] == ["element:42", "element:42:look:7", "https://cdn.example/ref.png"]
        assert body["attachToElement"] == {"elementId": 42, "label": "sheet"}

    def test_sync_cast_element_create_update_and_kind_mapping(self, monkeypatch):
        headers = {"X-Auth-Token": TOKEN, "User-Agent": openclips_api.USER_AGENT}
        sent = Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/elements/101/images/"): {
                "id": 101,
                "type": "character",
                "name": "Maya Updated",
                "status": "ready",
                "images": [
                    {"id": 1, "creativeId": 501, "label": "sheet"},
                    {"id": 2, "creativeId": 509, "label": "sheet"},
                ],
            },
            ("POST", f"/api/workspaces/{WS_ID}/elements/"): [
                {"id": 101, "type": "character", "name": "Maya", "status": "ready", "images": [{"creativeId": 501, "label": "sheet"}]},
                {"id": 102, "type": "location", "name": "Espresso Bar", "status": "ready", "images": [{"creativeId": 502, "label": "wide"}]},
                {"id": 103, "type": "reference", "name": "Copper Kettle", "status": "ready", "images": [{"creativeId": 503, "label": "image"}]},
            ],
            ("PATCH", f"/api/workspaces/{WS_ID}/elements/101/"): {
                "id": 101,
                "type": "character",
                "name": "Maya Updated",
                "status": "ready",
                "images": [{"id": 1, "creativeId": 501, "label": "sheet"}],
            },
        })

        # Create character
        ch = openclips_api.sync_cast_element(
            BASE, headers, WS_ID, name="Maya", kind="character", creative_ids=[501], description="Lead presenter"
        )
        assert ch["id"] == 101
        assert ch["ref"] == "element:101"
        assert ch["type"] == "character"
        assert ch["status"] == "ready"
        create_ch_body = json.loads(sent.sent[0]["data"])
        assert create_ch_body == {
            "type": "character",
            "name": "Maya",
            "description": "Lead presenter",
            "images": [{"creativeId": 501, "label": "sheet"}],
        }

        # Map Cast place -> location (wide) and prop -> reference (image)
        pl = openclips_api.sync_cast_element(BASE, headers, WS_ID, name="Espresso Bar", kind="place", creative_ids=[502])
        assert pl["ref"] == "element:102" and pl["type"] == "location"
        assert json.loads(sent.sent[1]["data"])["images"] == [{"creativeId": 502, "label": "wide"}]

        pr = openclips_api.sync_cast_element(BASE, headers, WS_ID, name="Copper Kettle", kind="prop", creative_ids=[503])
        assert pr["ref"] == "element:103" and pr["type"] == "reference"
        assert json.loads(sent.sent[2]["data"])["images"] == [{"creativeId": 503, "label": "image"}]

        # Update existing element: PATCH + POST only the new creative_id (509, skipping 501)
        upd = openclips_api.sync_cast_element(
            BASE, headers, WS_ID, name="Maya Updated", kind="character", creative_ids=[501, 509], element_id=101
        )
        assert upd["id"] == 101 and upd["ref"] == "element:101" and upd["name"] == "Maya Updated"
        patch_calls = [s for s in sent.sent if s["method"] == "PATCH"]
        img_add_calls = [s for s in sent.sent if s["url"].endswith("/elements/101/images/")]
        assert len(patch_calls) == 1
        assert len(img_add_calls) == 1
        assert json.loads(img_add_calls[0]["data"]) == {"creativeId": 509, "label": "sheet"}

        # Unknown kind refused
        with pytest.raises(providers.Refused, match="Unknown cast element kind"):
            openclips_api.sync_cast_element(BASE, headers, WS_ID, name="Bad", kind="spaceship")


# --- 5. HTTP MCP Multi-Tenant Hardening ----------------------------------------------------------


class TestHTTPMCPHardening:
    def _make_app(self, *, call_tool=None, max_body_bytes=2_000_000, max_concurrent_per_tenant=8, readiness_check=None):
        def _default_call(tenant, name, args):
            return json.dumps({"ok": True, "tenant": str(tenant), "tool": name}), False

        return http_server.create_mcp_asgi_app(
            list_tools=lambda: [{"name": "context"}, {"name": "account"}],
            call_tool=call_tool or _default_call,
            instructions=lambda t: "ready",
            resolve_tenant=lambda h: h.get("x-workspace-id") or "default",
            server_name="openclips-core",
            server_version="2.0.0",
            max_body_bytes=max_body_bytes,
            max_concurrent_per_tenant=max_concurrent_per_tenant,
            readiness_check=readiness_check,
        )

    def test_ready_endpoint_200_and_503(self):
        state = {"ok": True}
        app = self._make_app(readiness_check=lambda: state["ok"])
        client = TestClient(app)

        r_ok = client.get("/ready")
        assert r_ok.status_code == 200
        assert r_ok.json() == {"ready": True, "server": "openclips-core", "version": "2.0.0", "tools": 2}
        assert re.fullmatch(r"req_[0-9a-f]{12}", r_ok.headers["X-Request-Id"])

        state["ok"] = False
        r_fail = client.get("/ready")
        assert r_fail.status_code == 503
        assert r_fail.json()["ready"] is False
        assert "X-Request-Id" in r_fail.headers

        def boom():
            raise RuntimeError("storage unreachable")

        app_boom = self._make_app(readiness_check=boom)
        r_boom = TestClient(app_boom).get("/ready")
        assert r_boom.status_code == 503
        assert r_boom.json()["ready"] is False
        assert "storage unreachable" in r_boom.json()["error"]

    def test_request_id_echoed_when_valid_and_generated_when_absent_or_invalid(self):
        client = TestClient(self._make_app())

        r1 = client.get("/health", headers={"X-Request-Id": "trace-abc_123.9"})
        assert r1.status_code == 200
        assert r1.headers["X-Request-Id"] == "trace-abc_123.9"

        r2 = client.get("/health")
        assert re.fullmatch(r"req_[0-9a-f]{12}", r2.headers["X-Request-Id"])

        for bad_id in ("bad id with spaces", "a" * 65, "../evil", "semi;colon"):
            r_bad = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
                headers={"X-Request-Id": bad_id},
            )
            assert r_bad.status_code == 200
            assert re.fullmatch(r"req_[0-9a-f]{12}", r_bad.headers["X-Request-Id"])
            assert r_bad.headers["X-Request-Id"] != bad_id

    def test_max_body_bytes_returns_413_before_json_parsing(self):
        client = TestClient(self._make_app(max_body_bytes=64))

        # Send oversized invalid JSON to prove 413 fires before JSON parsing (not 400).
        resp = client.post(
            "/mcp",
            content=b"not-json-" + b"x" * 100,
            headers={"Content-Type": "application/json", "X-Request-Id": "big-req-1"},
        )
        assert resp.status_code == 413
        assert resp.json()["error"] == "payload_too_large"
        assert resp.headers["X-Request-Id"] == "big-req-1"

    def test_per_tenant_concurrency_limit_returns_429_while_other_tenant_proceeds(self):
        entered_a = threading.Event()
        release_a = threading.Event()

        def gated_call(tenant, name, args):
            if tenant == "tenant_a":
                entered_a.set()
                release_a.wait(timeout=5.0)
            return json.dumps({"ok": True, "tenant": tenant}), False

        app = self._make_app(call_tool=gated_call, max_concurrent_per_tenant=1)
        rpc_body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "context", "arguments": {}}}

        def call_as(tenant_id: str, req_id: str):
            with TestClient(app) as c:
                return c.post("/mcp", json=rpc_body, headers={"X-Workspace-Id": tenant_id, "X-Request-Id": req_id})

        try:
            with ThreadPoolExecutor(max_workers=3) as pool:
                fut_a1 = pool.submit(call_as, "tenant_a", "req-a-1")
                assert entered_a.wait(timeout=3.0), "tenant_a first call did not enter handler"

                # Second concurrent request for tenant_a is immediately rate-limited with 429
                resp_a2 = call_as("tenant_a", "req-a-2")
                assert resp_a2.status_code == 429
                assert resp_a2.headers["Retry-After"] == "1"
                assert resp_a2.headers["X-Request-Id"] == "req-a-2"
                assert resp_a2.json()["error"] == "rate_limited"

                # Meanwhile, tenant_b proceeds unblocked!
                resp_b = call_as("tenant_b", "req-b-1")
                assert resp_b.status_code == 200
                assert resp_b.headers["X-Request-Id"] == "req-b-1"
                assert json.loads(resp_b.json()["result"]["content"][0]["text"])["tenant"] == "tenant_b"

                # Release tenant_a's first request
                release_a.set()
                resp_a1 = fut_a1.result(timeout=5.0)
                assert resp_a1.status_code == 200
                assert resp_a1.headers["X-Request-Id"] == "req-a-1"

            # After completion, tenant_a's slot is freed and subsequent calls succeed
            resp_a3 = call_as("tenant_a", "req-a-3")
            assert resp_a3.status_code == 200
        finally:
            release_a.set()
