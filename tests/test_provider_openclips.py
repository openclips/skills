"""Unit tests for the OpenClips.ai default generation provider (`adapters/providers/openclips_api.py`).

All HTTP traffic is mocked at `adapters.network.request` (zero live network calls).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from adapters import env, network, pictures, providers
from adapters.providers import openclips_api
from core import data, jobs
from tests import corekit
from tests.corekit import Wire, mp4, png
from validate import check_core, check_registry

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://api.openclips.example"
TOKEN = "oc-test-token-123"
WS_ID = "ws_42"


@pytest.fixture(autouse=True)
def _openclips_env(monkeypatch):
    openclips_api.clear_cache()
    monkeypatch.setenv("OPENCLIPS_API_KEY", TOKEN)
    monkeypatch.setenv("OPENCLIPS_API_BASE", BASE + "/")
    monkeypatch.delenv("OPENCLIPS_WORKSPACE_ID", raising=False)
    yield
    openclips_api.clear_cache()


def image_record(**overrides) -> dict:
    return {**data.model("openclips-image"), **overrides}


def video_record(**overrides) -> dict:
    return {**data.model("openclips-video"), **overrides}


# --- Auth & Workspace Discovery ------------------------------------------------------------------


class TestAuthAndWorkspaceDiscovery:
    def test_missing_api_key_raises_refused_before_any_network_call(self, monkeypatch, tmp_path):
        sent = Wire(monkeypatch, {})
        monkeypatch.delenv("OPENCLIPS_API_KEY", raising=False)
        monkeypatch.setattr(env, "_file", {"OPENCLIPS_API_BASE": BASE})

        rec = image_record()
        req = openclips_api.prepare(rec, {"prompt": "a red mug", "shape": "1:1"})
        with pytest.raises(providers.Refused, match="OPENCLIPS_API_KEY"):
            openclips_api.submit(rec, req, tmp_path)
        assert sent.sent == []

    def test_missing_api_base_defaults_and_invalid_api_base_raises_refused_before_any_network_call(self, monkeypatch, tmp_path):
        sent = Wire(monkeypatch, {})
        monkeypatch.delenv("OPENCLIPS_API_BASE", raising=False)
        monkeypatch.setattr(env, "_file", {"OPENCLIPS_API_KEY": TOKEN})

        base, headers = openclips_api._auth()
        assert base == openclips_api.DEFAULT_API_BASE == "https://api.openclips.ai"
        assert headers["X-Auth-Token"] == TOKEN

        rec = image_record()
        req = openclips_api.prepare(rec, {"prompt": "a red mug", "shape": "1:1"})
        monkeypatch.setenv("OPENCLIPS_API_BASE", "not-a-url")
        with pytest.raises(providers.Refused, match="valid http"):
            openclips_api.submit(rec, req, tmp_path)
        assert sent.sent == []

    def test_workspace_override_skips_network_discovery(self, monkeypatch):
        sent = Wire(monkeypatch, {})
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", "ws_explicit")

        assert openclips_api.discover_workspace({"X-Auth-Token": TOKEN}, BASE) == "ws_explicit"
        assert sent.sent == []

    def test_discover_workspace_from_workspaces_list_and_caches_per_base_and_token(self, monkeypatch):
        sent = Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}, {"id": "ws_99"}]},
        })
        headers = {"X-Auth-Token": TOKEN}

        assert openclips_api.discover_workspace(headers, BASE) == WS_ID
        assert openclips_api.discover_workspace(headers, BASE + "/") == WS_ID
        assert len(sent.sent) == 1
        assert sent.sent[0]["headers"]["X-Auth-Token"] == TOKEN

        # Different token triggers a separate discovery call (separate cache slot).
        assert openclips_api.discover_workspace({"X-Auth-Token": "other-token"}, BASE) == WS_ID
        assert len(sent.sent) == 2

        # Clearing cache forces a fresh lookup.
        openclips_api.clear_cache()
        assert openclips_api.discover_workspace(headers, BASE) == WS_ID
        assert len(sent.sent) == 3

    @pytest.mark.parametrize("payload, expected", [
        ({"workspace_id": "ws_snake"}, "ws_snake"),
        ({"defaultWorkspaceId": "ws_camel"}, "ws_camel"),
        ({"data": {"workspaces": [{"id": 77}]}}, "77"),
        ({"user": {"workspace": {"id": "ws_nested"}}}, "ws_nested"),
    ])
    def test_discover_workspace_handles_response_variants(self, monkeypatch, payload, expected):
        Wire(monkeypatch, {("GET", "/api/auth/me/"): payload})
        assert openclips_api.discover_workspace({"X-Auth-Token": TOKEN}, BASE) == expected

    def test_discover_workspace_empty_or_unauthorized_raises_refused(self, monkeypatch):
        Wire(monkeypatch, {("GET", "/api/auth/me/"): {"workspaces": []}})
        with pytest.raises(providers.Refused, match="no workspace id"):
            openclips_api.discover_workspace({"X-Auth-Token": TOKEN}, BASE)

        openclips_api.clear_cache()
        Wire(monkeypatch, {("GET", "/api/auth/me/"): (401, {"detail": "Invalid token"})})
        with pytest.raises(providers.Refused, match="HTTP 401"):
            openclips_api.discover_workspace({"X-Auth-Token": TOKEN}, BASE)


# --- prepare, weigh, cost, preview_cost ----------------------------------------------------------


class TestPrepareWeighAndCost:
    @pytest.mark.parametrize("model", ["openclips-gpt-image", "openclips-gpt-image-sunburst"])
    @pytest.mark.parametrize("shape,expected", [
        ("9:16", {0: 46, 1: 47, 2: 49, 3: 51, 4: 52, 5: 54, 6: 56, 7: 57, 8: 59}),
        ("16:9", {0: 46, 1: 47, 2: 49, 8: 59}),
        ("1:1", {0: 88, 1: 89, 2: 91, 8: 101}),
        ("4:3", {0: 66, 1: 68, 2: 69, 8: 80}),
        ("4:5", {0: 68, 1: 70, 2: 72, 8: 82}),
    ])
    def test_image_size_and_reference_counts_match_registry_previews(self, model, shape, expected):
        rec = data.model(model)
        if model.endswith("sunburst") and shape in ("9:16", "1:1"):
            expected = {**expected, 16: 73 if shape == "9:16" else 115}
        for count, credits in expected.items():
            inputs = [{"file": f"{i}.png", "sha256": "a" * 64, "role": "sheet"} for i in range(count)]
            req = openclips_api.prepare(rec, {"prompt": "Sea.", "shape": shape, "pictures": inputs})
            cost = openclips_api.cost(rec, req)
            assert cost["credits"] == credits and cost["usd"] == round(credits * 0.0125, 4)
            assert cost["basis"] == "list"

    def test_image_estimate_uses_packed_size_quality_and_metered_overrides(self):
        rec = data.model("openclips-gpt-image")
        req = openclips_api.prepare(rec, {"prompt": "Sea.", "shape": "9:16"})
        assert openclips_api.cost(rec, {**req, "params": {"size": "auto"}})["credits"] == 43
        high = {**req, "params": {**req["params"], "quality": "high"}}
        assert openclips_api.cost(rec, high)["credits"] == 12
        two = {**req, "params": {**req["params"], "n": 2}}
        assert openclips_api.cost(rec, two)["credits"] == 91
        with pytest.raises(ValueError, match="image size"):
            openclips_api.cost(rec, {**req, "params": {"size": "surprise"}})
        assert openclips_api.cost(rec, req, {"credits": 2})["usd"] == 0.025
        assert openclips_api.cost(rec, req, {"usd": 0.50})["credits"] == 40

    def test_unuploaded_image_preview_is_local_and_cannot_disclose_files(self, monkeypatch, tmp_path):
        wire = Wire(monkeypatch, {})
        rec = data.model("openclips-gpt-image")
        job = {"prompt": "Private edit", "shape": "16:9",
               "pictures": [{"file": "private.png", "sha256": "b" * 64}]}
        req = openclips_api.prepare(rec, job)
        assert openclips_api.preview_cost(rec, req, tmp_path) == {
            "basis": "local_estimate", "credits": 47, "usd": 0.5875, "balance": None, "sufficient": None,
        }
        cover = openclips_api.prepare(rec, {**job, "element_refs": ["avatar:17"]})
        assert openclips_api.preview_cost(rec, cover)["credits"] == 49
        mixed = openclips_api.prepare(rec, {**job, "element_refs": ["element:42:look:7"]})
        assert openclips_api.preview_cost(rec, mixed) == {
            "basis": "local_upper_bound", "credits": 73, "usd": 0.9125, "balance": None, "sufficient": None,
        }
        assert openclips_api.cost(rec, mixed, {"credits": 49})["basis"] == "metered"
        pending = openclips_api.prepare(rec, {"prompt": "Later edit", "shape": "9:16", "pending_pictures": 1})
        assert openclips_api.preview_cost(rec, pending)["credits"] == 47
        with pytest.raises(providers.Refused, match="waiting"):
            openclips_api.submit(rec, pending, tmp_path)
        assert not wire.sent

    def test_remote_element_expansion_is_bounded_offline_and_priced_by_service(self, monkeypatch):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        wire = Wire(monkeypatch, {("POST", "registry_proxy/preview_cost/"): {"tokenCost": 51, "balance": 64}})
        rec = data.model("openclips-gpt-image-sunburst")
        req = openclips_api.prepare(rec, {"prompt": "Sky.", "shape": "9:16", "element_refs": ["element:42"]})
        estimate = openclips_api.cost(rec, req)
        assert estimate["basis"] == "list_upper_bound" and estimate["credits"] == 73
        assert openclips_api.preview_cost(rec, req)["credits"] == 51
        assert wire.body("preview_cost")["images"] == ["element:42"]

    def test_prepare_image_deterministic_and_excludes_raw_bytes(self):
        rec = image_record()
        bound = {"file": "boards/b_1/ref.png", "sha256": "a" * 64}
        job = {"prompt": "warm kitchen mug", "shape": "4:5", "pictures": [bound]}

        req1 = openclips_api.prepare(rec, job)
        req2 = openclips_api.prepare(rec, job)

        assert req1 == req2
        assert req1["model"] == rec["api_id"]
        assert req1["prompt"] == "warm kitchen mug"
        assert req1["params"] == {"size": "1792x2240"}
        assert req1["images"] == [{"file": "boards/b_1/ref.png", "sha256": "a" * 64, "role": "reference"}]
        assert "raw" not in req1

    def test_prepare_image_with_raw_and_edit_mode(self):
        rec = image_record(raw=True, marketplace_model="custom-flux-pro")
        req = openclips_api.prepare(rec, {"prompt": "clean poster", "shape": "1:1", "editMode": "edit"})

        assert req["model"] == "custom-flux-pro"
        assert req["raw"] is True
        assert req["params"]["editMode"] == "edit"

        with pytest.raises(ValueError, match="editMode"):
            openclips_api.prepare(rec, {"prompt": "x", "shape": "1:1", "editMode": "teleport"})

    def test_prepare_video_with_first_frame_and_edit_mode(self):
        rec = video_record()
        frame = {"file": "runs/r_1/raw/still.png", "sha256": "b" * 64}
        req = openclips_api.prepare(rec, {
            "prompt": "camera slowly pushes in",
            "shape": "9:16",
            "resolution": "1080p",
            "seconds": 8,
            "frame": frame,
            "editMode": "extend",
        })

        assert req["model"] == rec["api_id"]
        assert req["params"] == {
            "aspectRatio": "9:16",
            "resolution": "1080p",
            "duration": 8,
            "editMode": "extend",
        }
        assert req["images"] == [{"file": frame["file"], "sha256": frame["sha256"], "role": "first_frame"}]
        assert openclips_api.SENT in req

    def test_weigh_reports_bound_pictures_and_none_when_unbound(self, tmp_path):
        rec = image_record()
        unbound = openclips_api.prepare(rec, {"prompt": "plain mug", "shape": "1:1"})
        assert openclips_api.weigh(rec, unbound, tmp_path) is None

        blob = png((120, 40, 200), 64)
        (tmp_path / "ref.png").write_bytes(blob)
        bound = {"file": "ref.png", "sha256": hashlib.sha256(blob).hexdigest()}
        req = openclips_api.prepare(rec, {"prompt": "plain mug", "shape": "1:1", "pictures": [bound]})

        weight = openclips_api.weigh(rec, req, tmp_path)
        assert weight is not None
        assert weight["bytes"] > 0
        assert weight["pictures"][0]["file"] == "ref.png"
        assert weight["pictures"][0]["as"] == pictures.AS_IS

    def test_cost_image_and_video_list_and_metered(self):
        img_rec = image_record()
        img_req = openclips_api.prepare(img_rec, {"prompt": "mug", "shape": "1:1"})
        est = openclips_api.cost(img_rec, img_req)
        assert est == {"usd": 0.05, "credits": 4.0, "basis": "list", "read": str(img_rec["price_read"])}

        metered_credits = openclips_api.cost(img_rec, img_req, usage={"credits": 6})
        assert metered_credits["basis"] == "metered"
        assert metered_credits["credits"] == 6.0
        assert metered_credits["usd"] == round(6 * 0.0125, 4)

        vid_rec = video_record()
        vid_req = openclips_api.prepare(vid_rec, {"prompt": "walk", "shape": "16:9", "resolution": "720p", "seconds": 10})
        vid_est = openclips_api.cost(vid_rec, vid_req)
        assert vid_est["basis"] == "list"
        assert vid_est["credits"] == 280.0
        assert vid_est["usd"] == round(280.0 * 0.0125, 4)

        # Metered by tokens
        metered_tokens = openclips_api.cost(vid_rec, vid_req, usage={"tokens": 216000})
        assert metered_tokens["basis"] == "metered"
        assert metered_tokens["usd"] == round(vid_rec["usd_per_second"]["720p"] * 10, 4)
        assert metered_tokens["credits"] == round(metered_tokens["usd"] / 0.0125, 4)

    def test_preview_cost_calls_live_endpoint(self, monkeypatch):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        sent = Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/preview_cost/"): {
                "tokenCost": 12,
                "currentBalance": 200,
                "sufficient": True,
            },
        })
        rec = image_record()
        req = openclips_api.prepare(rec, {"prompt": "editorial portrait", "shape": "4:5"})
        preview = openclips_api.preview_cost(rec, req)

        assert preview == {"credits": 12.0, "usd": 0.15, "balance": 200.0, "sufficient": True}
        assert sent.sent[0]["headers"]["X-Auth-Token"] == TOKEN
        assert sent.sent[0]["headers"]["User-Agent"] == openclips_api.USER_AGENT
        assert sent.body("preview_cost")["model"] == rec["api_id"]
        assert "imageCount" not in sent.body("preview_cost")

    def test_preview_cost_computes_sufficient_from_balance_when_omitted(self, monkeypatch):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        Wire(monkeypatch, {
            ("POST", "preview_cost/"): {"estimatedCredits": 50, "availableCredits": 10},
        })
        rec = video_record()
        req = openclips_api.prepare(rec, {"prompt": "clip", "shape": "9:16", "resolution": "480p", "seconds": 4})
        preview = openclips_api.preview_cost(rec, req)

        assert preview == {"credits": 50.0, "usd": 0.625, "balance": 10.0, "sufficient": False}


# --- upload_reference & submit -------------------------------------------------------------------


class TestUploadAndSubmit:
    def test_submit_uploads_references_and_sends_deterministic_idempotency_key(self, monkeypatch, tmp_path):
        ref_bytes = png((10, 120, 220), 48)
        frame_bytes = png((220, 90, 10), 48)
        (tmp_path / "ref.png").write_bytes(ref_bytes)
        (tmp_path / "first.png").write_bytes(frame_bytes)
        ref = {"file": "ref.png", "sha256": hashlib.sha256(ref_bytes).hexdigest()}
        frame = {"file": "first.png", "sha256": hashlib.sha256(frame_bytes).hexdigest()}

        sent = Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/presigned_upload_url/"): [
                {"uploadUrl": "https://r2.example/put/1", "publicUrl": "https://cdn.example/ref-1.png"},
                {"uploadUrl": "https://r2.example/put/2", "publicUrl": "https://cdn.example/frame-1.png"},
            ],
            ("PUT", "https://r2.example/put/1"): b"",
            ("PUT", "https://r2.example/put/2"): b"",
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/"): {
                "creative_id": "cr_9001"
            },
        })
        rec = video_record()
        req = openclips_api.prepare(rec, {
            "prompt": "slow dolly shot",
            "shape": "16:9",
            "resolution": "720p",
            "seconds": 6,
            "pictures": [ref],
            "frame": frame,
        })

        handle = openclips_api.submit(rec, req, tmp_path)

        assert handle == {"creative_id": "cr_9001", "workspace_id": WS_ID}
        puts = [s for s in sent.sent if s["method"] == "PUT"]
        assert len(puts) == 2
        assert puts[0]["data"] == ref_bytes and "X-Auth-Token" not in puts[0]["headers"]
        assert puts[1]["data"] == frame_bytes and puts[1]["headers"]["Content-Type"] == "image/png"

        proxy_call = next(s for s in sent.sent if "marketplace_proxy/" in s["url"])
        expected_idem = hashlib.sha256(
            json.dumps(req, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest()
        assert proxy_call["headers"]["Idempotency-Key"] == expected_idem
        assert proxy_call["headers"]["X-Auth-Token"] == TOKEN

        body = json.loads(proxy_call["data"])
        assert openclips_api.SENT not in body
        assert body["model"] == rec["api_id"]
        assert body["params"]["imageRoles"] == ["reference_image", "first_frame"]
        assert body["params"]["aspectRatio"] == "adaptive"
        assert body["images"] == [
            "https://cdn.example/ref-1.png",
            "https://cdn.example/frame-1.png",
        ]

    def test_submit_combined_opening_frame_and_cast_references_emits_unified_image_role_reference(self, monkeypatch, tmp_path):
        """Payload builder test for #88: opening frame (Image 1) + Cast sheets (Image 2..N)
        all carrying `role: "reference"` and no separate `frame` field dispatch cleanly under
        unified `params.imageRole == "reference"` in exact Image 1..N order."""
        open_bytes = png((220, 90, 10), 48)
        cast1_bytes = png((10, 120, 220), 48)
        cast2_bytes = png((30, 200, 90), 48)
        (tmp_path / "open.png").write_bytes(open_bytes)
        (tmp_path / "cast1.png").write_bytes(cast1_bytes)
        (tmp_path / "cast2.png").write_bytes(cast2_bytes)
        pics = [
            {"file": "open.png", "sha256": hashlib.sha256(open_bytes).hexdigest(), "role": "reference"},
            {"file": "cast1.png", "sha256": hashlib.sha256(cast1_bytes).hexdigest(), "role": "reference"},
            {"file": "cast2.png", "sha256": hashlib.sha256(cast2_bytes).hexdigest(), "role": "reference"},
        ]

        sent = Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/presigned_upload_url/"): [
                {"uploadUrl": "https://r2.example/put/1", "publicUrl": "https://cdn.example/img1-open.png"},
                {"uploadUrl": "https://r2.example/put/2", "publicUrl": "https://cdn.example/img2-cast1.png"},
                {"uploadUrl": "https://r2.example/put/3", "publicUrl": "https://cdn.example/img3-cast2.png"},
            ],
            ("PUT", "https://r2.example/put/1"): b"",
            ("PUT", "https://r2.example/put/2"): b"",
            ("PUT", "https://r2.example/put/3"): b"",
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/"): {
                "creative_id": "cr_80909"
            },
        })
        rec = video_record()
        req = openclips_api.prepare(rec, {
            "prompt": "Image 1 is the opening frame of this clip: open directly on Image 1's exact framing, subjects, and light.",
            "shape": "16:9",
            "resolution": "480p",
            "seconds": 6,
            "pictures": pics,
        })
        assert [img["role"] for img in req["images"]] == ["reference", "reference", "reference"]
        assert [img["file"] for img in req["images"]] == ["open.png", "cast1.png", "cast2.png"]

        handle = openclips_api.submit(rec, req, tmp_path)
        assert handle == {"creative_id": "cr_80909", "workspace_id": WS_ID}
        proxy_call = next(s for s in sent.sent if "marketplace_proxy/" in s["url"])
        body = json.loads(proxy_call["data"])
        assert body["params"]["imageRole"] == "reference"
        assert "imageRoles" not in body["params"]
        assert body["params"]["aspectRatio"] == "16:9"
        assert body["images"] == [
            "https://cdn.example/img1-open.png",
            "https://cdn.example/img2-cast1.png",
            "https://cdn.example/img3-cast2.png",
        ]

    def test_submit_rejects_tampered_file_before_any_network_call(self, monkeypatch, tmp_path):
        orig = png((5, 5, 5), 32)
        (tmp_path / "ref.png").write_bytes(orig)
        ref = {"file": "ref.png", "sha256": hashlib.sha256(orig).hexdigest()}
        rec = image_record()
        req = openclips_api.prepare(rec, {"prompt": "test", "shape": "1:1", "pictures": [ref]})

        # Mutate the file after prepare (simulating post-approval modification).
        (tmp_path / "ref.png").write_bytes(png((250, 250, 250), 32))
        sent = Wire(monkeypatch, {})
        with pytest.raises(providers.Refused, match="changed after its estimate was approved"):
            openclips_api.submit(rec, req, tmp_path)
        assert sent.sent == []

    @pytest.mark.parametrize("status, body", [
        (400, {"error": {"code": "BAD_PROMPT", "message": "unsafe prompt"}}),
        (401, {"detail": "Token expired"}),
        (402, {"detail": "Insufficient workspace credits"}),
        (403, {"error": {"code": "FORBIDDEN", "message": "workspace denied"}}),
        (404, {"detail": "Model not found"}),
        (422, {"detail": [{"loc": ["body", "params"], "msg": "invalid duration"}]}),
        (429, {"message": "Rate limit exceeded"}),
    ])
    def test_submit_maps_clear_4xx_refusals_to_refused(self, monkeypatch, tmp_path, status, body):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        Wire(monkeypatch, {("POST", "marketplace_proxy/"): (status, body)})
        rec = image_record()
        req = openclips_api.prepare(rec, {"prompt": "test", "shape": "1:1"})

        with pytest.raises(providers.Refused, match=f"HTTP {status}"):
            openclips_api.submit(rec, req, tmp_path)

    @pytest.mark.parametrize("answer", [
        (500, {"error": {"code": "INTERNAL", "message": "server exploded"}}),
        (502, b"<html>502 Bad Gateway</html>"),
        (503, {"detail": "upstream unavailable"}),
        (400, b"<html>400 Proxy Bad Request</html>"),
        (408, {"error": {"code": "TIMEOUT", "message": "timed out"}}),
        (409, {"error": {"code": "CONFLICT", "message": "in flight"}}),
        (200, {"ok": True}),   # 2xx missing creative_id -> uncertain!
    ])
    def test_submit_leaves_5xx_proxy_pages_and_missing_id_uncertain(self, monkeypatch, tmp_path, answer):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        Wire(monkeypatch, {("POST", "marketplace_proxy/"): answer})
        rec = image_record()
        req = openclips_api.prepare(rec, {"prompt": "test", "shape": "1:1"})

        with pytest.raises(Exception) as exc_info:
            openclips_api.submit(rec, req, tmp_path)
        assert not isinstance(exc_info.value, providers.Refused)

    def test_submit_timeout_leaves_job_uncertain(self, monkeypatch, tmp_path):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)

        def broken(method, url, **_):
            raise TimeoutError("read timed out")

        monkeypatch.setattr(network, "request", broken)
        rec = image_record()
        req = openclips_api.prepare(rec, {"prompt": "test", "shape": "1:1"})
        with pytest.raises(TimeoutError):
            openclips_api.submit(rec, req, tmp_path)


# --- Declarative Per-Model Proxy Routing (`marketplace_proxy` vs `registry_proxy`) ---------------


class TestProxyRouting:
    @pytest.mark.parametrize("model_key, expected_api_id", [
        ("openclips-gpt-image-sunburst", "gpt-image-2.6-sunburst"),
        ("openclips-gpt-image", "gpt-image-2.6-flare"),
    ])
    def test_gpt_image_26_models_declare_registry_proxy_and_route_preview_and_submit(
        self, monkeypatch, tmp_path, model_key, expected_api_id
    ):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        rec = data.model(model_key)
        assert rec["api_id"] == expected_api_id
        assert rec["marketplace_model"] == expected_api_id
        assert rec["proxy"] == "registry_proxy"
        assert openclips_api._proxy_route(rec) == "registry_proxy"

        req = openclips_api.prepare(rec, {"prompt": "candid sunlit portrait", "shape": "9:16"})
        assert req["model"] == expected_api_id
        assert req["params"] == {"size": "1440x2560"}

        sent = Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/preview_cost/"): {
                "tokenCost": 46,
                "currentBalance": 500,
                "sufficient": True,
            },
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/"): (
                202,
                {"id": 85089, "actionStatus": "pending"},
            ),
        })

        preview = openclips_api.preview_cost(rec, req)
        assert preview == {"credits": 46.0, "usd": 0.575, "balance": 500.0, "sufficient": True}

        handle = openclips_api.submit(rec, req, tmp_path)
        assert handle == {"creative_id": "85089", "workspace_id": WS_ID}

        urls = [s["url"] for s in sent.sent]
        assert urls == [
            f"{BASE}/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/preview_cost/",
            f"{BASE}/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/",
        ]
        assert all("/marketplace_proxy/" not in u for u in urls)

    @pytest.mark.parametrize("model_key, job", [
        ("openclips-image", {"prompt": "warm ceramic mug", "shape": "1:1"}),
        ("openclips-video", {"prompt": "slow dolly shot", "shape": "16:9", "resolution": "720p", "seconds": 6}),
        ("openclips-omnihuman", {"prompt": "steady presenter", "shape": "9:16", "resolution": "1080p", "seconds": 4}),
    ])
    def test_default_marketplace_proxy_models_remain_on_marketplace_proxy(
        self, monkeypatch, tmp_path, model_key, job
    ):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        rec = data.model(model_key)
        assert rec.get("proxy") in (None, "marketplace_proxy")
        assert openclips_api._proxy_route(rec) == "marketplace_proxy"

        req = openclips_api.prepare(rec, job)
        sent = Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/preview_cost/"): {
                "tokenCost": 4,
                "currentBalance": 250,
                "sufficient": True,
            },
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/"): {
                "creative_id": "cr_mkt_1",
            },
        })

        preview = openclips_api.preview_cost(rec, req)
        assert preview["credits"] == 4.0
        handle = openclips_api.submit(rec, req, tmp_path)
        assert handle == {"creative_id": "cr_mkt_1", "workspace_id": WS_ID}

        urls = [s["url"] for s in sent.sent]
        assert urls == [
            f"{BASE}/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/preview_cost/",
            f"{BASE}/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/",
        ]
        assert all("/registry_proxy/" not in u for u in urls)

    @pytest.mark.parametrize("bad_proxy", ["unknown_proxy", "   ", "registry_proxy/extra", 123, True, ["registry_proxy"]])
    def test_invalid_proxy_value_fails_fast_with_refused_before_any_network_call(
        self, monkeypatch, tmp_path, bad_proxy
    ):
        sent = Wire(monkeypatch, {})
        rec = image_record(proxy=bad_proxy)
        req = openclips_api.prepare(rec, {"prompt": "mug", "shape": "1:1"})

        with pytest.raises(providers.Refused, match="Invalid OpenClips proxy route"):
            openclips_api._proxy_route(rec)
        with pytest.raises(providers.Refused, match="Invalid OpenClips proxy route"):
            openclips_api.preview_cost(rec, req)
        with pytest.raises(providers.Refused, match="Invalid OpenClips proxy route"):
            openclips_api.submit(rec, req, tmp_path)
        assert sent.sent == []

    @pytest.mark.parametrize("payload, expected_id", [
        ({"id": 85089, "actionStatus": "pending"}, "85089"),
        ({"creative_id": "85090"}, "85090"),
        ({"creativeId": 85091}, "85091"),
        ({"creative": {"id": 85092, "status": "queued"}}, "85092"),
    ])
    def test_http_202_registry_proxy_submit_unpacks_creative_id(
        self, monkeypatch, tmp_path, payload, expected_id
    ):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        rec = data.model("openclips-gpt-image-sunburst")
        req = openclips_api.prepare(rec, {"prompt": "character sheet", "shape": "16:9"})
        Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/"): (202, payload),
        })

        handle = openclips_api.submit(rec, req, tmp_path)
        assert handle == {"creative_id": expected_id, "workspace_id": WS_ID}

    @pytest.mark.parametrize("status, body", [
        (400, {"detail": "Model spec rejected", "code": "model_spec_rejected"}),
        (400, {"detail": "Served by marketplace_proxy", "code": "registry_model_served_by_marketplace"}),
        (404, {"detail": "Model spec not found", "code": "model_spec_not_found"}),
    ])
    def test_registry_proxy_400_and_404_json_errors_raise_refused_without_retry(
        self, monkeypatch, tmp_path, status, body
    ):
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        rec = data.model("openclips-gpt-image-sunburst")
        req = openclips_api.prepare(rec, {"prompt": "test", "shape": "1:1"})

        sent_preview = Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/preview_cost/"): (status, body),
        })
        with pytest.raises(providers.Refused, match=f"HTTP {status}"):
            openclips_api.preview_cost(rec, req)
        assert len(sent_preview.sent) == 1

        sent_submit = Wire(monkeypatch, {
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/"): (status, body),
        })
        with pytest.raises(providers.Refused, match=f"HTTP {status}"):
            openclips_api.submit(rec, req, tmp_path)
        assert len(sent_submit.sent) == 1


# --- found & collect -----------------------------------------------------------------------------


class TestFoundAndCollect:
    def test_found_recovers_handle_without_network_calls(self, monkeypatch):
        sent = Wire(monkeypatch, {})
        rec = video_record()
        req = openclips_api.prepare(rec, {"prompt": "x", "shape": "16:9", "resolution": "720p", "seconds": 5})

        # Probe call from core/jobs.py:adopts() with empty task string
        assert openclips_api.found(rec, req, "") == {"creative_id": ""}
        # Explicit ws:creative syntax
        assert openclips_api.found(rec, req, "ws_9:cr_55") == {"creative_id": "cr_55", "workspace_id": "ws_9"}
        # Env workspace override
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        assert openclips_api.found(rec, req, "cr_55") == {"creative_id": "cr_55", "workspace_id": WS_ID}
        assert sent.sent == []

    @pytest.mark.parametrize("status", ["pending", "queued", "processing", "running", "in_progress"])
    def test_collect_running_states(self, monkeypatch, tmp_path, status):
        Wire(monkeypatch, {
            ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/cr_1/"): {"status": status},
        })
        out = openclips_api.collect(image_record(), {"creative_id": "cr_1", "workspace_id": WS_ID}, tmp_path / "out.png")
        assert out == {"state": "running", "said": status}

    @pytest.mark.parametrize("status, url_key, media_bytes, is_video", [
        ("success", "imageUrl", png((1, 2, 3), 16), False),
        ("completed", "imageUrl", png((1, 2, 3), 16), False),
        ("succeeded", "videoUrl", mp4(4.0, 640, 360), True),
        ("done", "mediaUrl", png((4, 5, 6), 16), False),
        ("ready", "url", png((7, 8, 9), 16), False),
    ])
    def test_collect_done_states_download_media_and_return_usage(self, monkeypatch, tmp_path, status, url_key, media_bytes, is_video):
        media_link = "https://cdn.example/output.bin"
        Wire(monkeypatch, {
            ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/cr_2/"): {
                "actionStatus": status,
                url_key: media_link,
                "aiGenerationTokenCost": 8,
            },
            ("GET", media_link): media_bytes,
        })
        dest = tmp_path / "made.bin"
        rec = video_record() if is_video else image_record()
        out = openclips_api.collect(rec, {"creative_id": "cr_2", "workspace_id": WS_ID}, dest)

        assert out == {"state": "done", "usage": {"credits": 8.0}}
        assert dest.read_bytes() == media_bytes

    @pytest.mark.parametrize("status", ["failed", "error", "cancelled", "canceled"])
    def test_collect_failed_states(self, monkeypatch, tmp_path, status):
        Wire(monkeypatch, {
            ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/cr_3/"): {
                "status": status,
                "errorMessage": "content policy rejected",
            },
        })
        out = openclips_api.collect(image_record(), {"creative_id": "cr_3", "workspace_id": WS_ID}, tmp_path / "out.png")
        assert out["state"] == "failed"
        assert "content policy rejected" in out["error"]
        assert out["usage"] == {"credits": 0}

    def test_collect_unknown_state_and_missing_url_and_lazy_workspace(self, monkeypatch, tmp_path):
        Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/cr_4/"): {"status": "paused_for_review"},
        })
        # Handle without workspace_id (e.g. recovered via found() before workspace discovery)
        out = openclips_api.collect(image_record(), {"creative_id": "cr_4"}, tmp_path / "out.png")
        assert out == {"state": "unknown", "said": "paused_for_review"}

        Wire(monkeypatch, {
            ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/cr_5/"): {"status": "completed"},
        })
        with pytest.raises(RuntimeError, match="media link is not there yet"):   # paid, so never a failed job
            openclips_api.collect(image_record(), {"creative_id": "cr_5", "workspace_id": WS_ID}, tmp_path / "out.png")


# --- Registry & validate.py Compliance -----------------------------------------------------------


class TestRegistryAndGateCompliance:
    def test_validate_core_and_registry_pass_with_openclips_api(self):
        assert check_core(ROOT) == []
        assert check_registry(ROOT) == []

    def test_v2_tasks_and_models_resolve_to_openclips_api_adapter(self):
        for task_name, expected_model, expected_kind in (
            ("sheet.draw", "openclips-gpt-image-sunburst", "image"),
            ("style.draw", "openclips-image", "image"),
            ("picture.draw", "openclips-image", "image"),
            ("clip.make", "openclips-video", "video"),
        ):
            task = data.task(task_name)
            assert task["kind"] == expected_kind
            assert task["default"] == expected_model
            rec = data.model(expected_model)
            assert rec["provider"] == "openclips_api"
            assert data.adapter(rec) is openclips_api

    def test_registry_is_strictly_v2_only(self):
        import yaml

        reg = yaml.safe_load((ROOT / "config" / "models.yaml").read_text())
        assert set(reg["providers"]) == {"openclips_api", "heygen", "google", "byteplus", "elevenlabs"}
        assert "languages" not in reg
        assert set(reg["tasks"]) == {
            "sheet.draw",
            "style.learn",
            "style.draw",
            "picture.draw",
            "static.compose",
            "static.verify",
            "clip.make",
            "presenter.speak",
            "voice.speak",
            "voice.make",
            "voice.clone",
            "music.compose",
            "audio.sfx",
            "speech.read",
        }
        for name, task in reg["tasks"].items():
            assert task.get("kind"), f"task {name} missing kind"
            default = reg["models"][task["default"]]
            assert task["kind"] in default["does"]
        for name, model in reg["models"].items():
            assert model["provider"] in reg["providers"], f"model {name} has unknown provider"
            assert model.get("does"), f"model {name} missing does capability"

    def test_clear_no_table_documents_sources_and_uncertain_boundaries(self):
        assert {400, 401, 402, 403, 404, 422, 429} == set(openclips_api.CLEAR_NO)
        text = Path(openclips_api.__file__).read_text()
        above = text[:text.index("CLEAR_NO = {")].rsplit("\n\n", 1)[1]
        assert "clear no" in above and "Source" in above
        assert "not read" in above
        assert "Not a clear no" in above


# --- Core Money Gate (`core/jobs.py`) Integration ------------------------------------------------


class TestCoreJobsGateIntegration:
    def test_image_edit_estimate_includes_local_and_deferred_inputs_without_phantom_files(self, tmp_path, monkeypatch):
        from core import tools
        from tests.test_core_clip import jpeg

        ws = corekit.stage(tmp_path / "ws")
        account = tools.call(ws, "account", {"action": "create", "name": "Studio", "language": "en"})["account"]
        board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "plain"})["board"]["id"]
        scoped = ws.for_account(account)
        # A square source edited into a portrait is priced by the requested output.
        scoped.write(scoped.path("inbox/cover.jpg"), jpeg(1024, 1024))
        settings = {"job": "image", "model": "openclips-gpt-image", "shape": "9:16", "include_moodboard": False}
        plan = {"version": 1, "kind": "video", "board": board, "format": "short-edit", "sizes": ["instagram/reel"],
                "items": [
                    {**settings, "id": "first", "seen": "A boat at dawn.", "pick": True},
                    {**settings, "id": "last", "mode": "edit", "source_image": "first", "seen": "Raise its sail."},
                    {**settings, "id": "cover", "mode": "edit", "source_image": "inbox/cover.jpg", "seen": "Add clouds."},
                ], "edit": {"visuals": [{"item": "cover", "duration_s": 3}]}}
        out = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
        assert out["ok"], out["errors"]
        estimate = out["estimate"]
        assert estimate["total_usd"] == 1.75 and estimate["to_pay_usd"] == 1.1625
        assert [row["usd"] for row in estimate["rows"]] == [0.575, 0.5875, 0.5875]
        assert not estimate["rows"][1]["pays"] and estimate["rows"][1]["waits"]
        assert [leaf["file"] for leaf in estimate["leaves"]] == ["inbox/cover.jpg"]
        assert not ws.host.waiting

        # After the pick the real file replaces the estimated slot exactly once.
        plan["items"].pop()
        plan["edit"]["visuals"][0]["item"] = "last"
        checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
        assert checked["ok"], checked["errors"]
        assert checked["estimate"]["total_usd"] == 1.1625 and checked["estimate"]["to_pay_usd"] == 0.575
        link = "https://cdn.example/first.png"
        wire = Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("POST", "/generate/registry_proxy/"): {"id": 42},
            ("GET", "/generated_creatives/42/"): {"status": "completed", "imageUrl": link, "creditsUsed": 46},
            ("GET", link): png(size=720),
        })
        scope = {"account": account, "run": checked["run"]["id"]}
        start = tools.call(ws, "generate", {**scope, "approve": {"estimate": checked["estimate"]["digest"], "said": "yes"}})
        assert start["ok"] and len(start["started"]) == 1
        corekit.work(ws)
        tools.call(ws, "generate", scope)
        picked = tools.call(ws, "generate", {**scope, "pick": {"item": "first", "row": "first-r1-a", "said": "this one"}})
        assert picked["ok"], picked["errors"]
        refreshed = picked["estimate"]
        assert refreshed["total_usd"] == 1.1625 and refreshed["to_pay_usd"] == 0.5875
        assert [leaf["file"] for leaf in refreshed["leaves"]] == [f"runs/{scope['run']}/raw/first-r1-a.png"]
        assert len([c for c in wire.sent if c["method"] == "POST"]) == 1 and not ws.host.waiting

    def test_image_job_runs_end_to_end_through_core_jobs_gate(self, monkeypatch, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        made = png((30, 180, 90), 32)
        media_url = "https://cdn.example/gate-out.png"
        sent = Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/"): {
                "creative_id": "cr_gate_1",
            },
            ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/cr_gate_1/"): [
                {"status": "processing"},
                {"status": "completed", "imageUrl": media_url, "creditsUsed": 5},
            ],
            ("GET", media_url): made,
        })
        ask = {
            "item": "hero",
            "take": "r1-a",
            "kind": "image",
            "model": "openclips-image",
            "job": {"prompt": "warm ceramic mug on oak table", "shape": "1:1", "pictures": []},
            "makes": "boards/b_00000001/assets/hero/r1-a",
        }
        estimate, sends = jobs.quote(ws, "boards/b_00000001", [ask])
        assert estimate["total_usd"] == 0.05

        (record,) = jobs.pay(ws, "boards/b_00000001", estimate, sends, {"estimate": estimate["digest"], "said": "yes"})
        corekit.work(ws)
        in_flight = corekit.job_json(ws, record["id"])
        assert in_flight["state"] == "accepted" and in_flight["task"]["state"] == "running"

        jobs.run(ws, record["id"])
        finished = corekit.job_json(ws, record["id"])
        assert finished["state"] == "done"
        assert finished["handle"] == {"creative_id": "cr_gate_1", "workspace_id": WS_ID}
        assert finished["basis"] == "metered" and finished["usd"] == round(5 * 0.0125, 4)
        assert (ws.root / finished["files"][0]["file"]).read_bytes() == made
        assert len([s for s in sent.sent if "marketplace_proxy/" in s["url"]]) == 1

    def test_uncertain_video_job_recovers_via_settle_and_found(self, monkeypatch, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        clip = mp4(6.0, 1280, 720)
        video_url = "https://cdn.example/recovered.mp4"
        Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/"): (502, b"bad gateway"),
            ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/cr_found_7/"): {
                "status": "succeeded",
                "videoUrl": video_url,
                "creditsUsed": 120,
            },
            ("GET", video_url): clip,
        })
        ask = {
            "item": "clip1",
            "take": "r1-a",
            "kind": "video",
            "model": "openclips-video",
            "job": {"prompt": "slow push in", "shape": "16:9", "resolution": "720p", "seconds": 6, "pictures": []},
            "makes": "runs/r_00000001/raw/clip1-r1-a",
        }
        estimate, sends = jobs.quote(ws, "runs/r_00000001", [ask])
        (record,) = jobs.pay(ws, "runs/r_00000001", estimate, sends, {"estimate": estimate["digest"], "said": "yes"})
        corekit.work(ws)
        assert corekit.job_json(ws, record["id"])["state"] == "uncertain"

        settled = jobs.settle(ws, record["id"], accepted=True, said="found on dashboard", task="cr_found_7")
        assert settled["state"] == "accepted"
        corekit.work(ws)
        done = corekit.job_json(ws, record["id"])
        assert done["state"] == "done" and done["usd"] == round(120 * 0.0125, 4)
        assert (ws.root / done["files"][0]["file"]).read_bytes() == clip

    @pytest.mark.parametrize("model_name, seconds, resolution", [
        ("openclips-video", 6, "480p"),
        ("openclips-omni-flash", 6, "720p"),
    ])
    def test_nine_tool_combined_frame_and_cast_dispatches_unified_image_role_reference_in_exact_order(
        self, monkeypatch, tmp_path, model_name, seconds, resolution
    ):
        """End-to-end offline 9-tool dispatch (`core.tools.call`) through `openclips_api` verifying:
        - `frame` + `assets` dispatches Image 1 (picked opening frame) followed by Image 2..N (Cast sheets)
          under unified `params.imageRole == "reference"` with zero `imageRoles` and zero `first_frame` role;
        - `frame` alone (no `assets`) retains `params.imageRole == "first-frame"` unchanged.
        """
        from core import tools

        corekit.made_up_packs(monkeypatch, tmp_path / "packs")
        corekit.figure_layout(tmp_path / "packs")
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)

        ws = corekit.stage(tmp_path / "ws")
        board = tools.call(ws, "style", {"action": "new", "name": "HarborBay"})["board"]["id"]

        # Create & approve two Cast sheets (place + prop, no faces so untried short-test never blocks openclips-video)
        sheet_bytes = [png((10, 80, 160), 32), png((160, 80, 10), 32)]
        still_bytes = [png((40, 180, 90), 32), png((90, 40, 180), 32)]
        clip_bytes = mp4(float(seconds), 1280, 720)
        made_urls = {
            "cr_s1": ("https://cdn.example/s1.png", sheet_bytes[0]),
            "cr_s2": ("https://cdn.example/s2.png", sheet_bytes[1]),
            "cr_kf1": ("https://cdn.example/kf1.png", still_bytes[0]),
            "cr_kf2": ("https://cdn.example/kf2.png", still_bytes[1]),
            "cr_v_comb": ("https://cdn.example/v_comb.mp4", clip_bytes),
            "cr_v_only": ("https://cdn.example/v_only.mp4", clip_bytes),
        }
        create_queue = ["cr_s1", "cr_s2", "cr_kf1", "cr_kf2", "cr_v_comb", "cr_v_only"]
        upload_n = {"i": 0}
        uploaded_files: list[str] = []

        def fake_net(method, url, *, headers=None, data=None, timeout=0):
            if method == "POST" and "presigned_upload_url/" in url:
                upload_n["i"] += 1
                idx = upload_n["i"]
                fname = json.loads(data)["filename"]
                uploaded_files.append(fname)
                return 200, {}, json.dumps({
                    "uploadUrl": f"https://r2.example/put/{idx}",
                    "publicUrl": f"https://cdn.example/up-{idx}-{fname}",
                }).encode()
            if method == "PUT" and "r2.example/put/" in url:
                return 200, {}, b""
            if method == "POST" and ("marketplace_proxy/" in url or "registry_proxy/" in url):
                cid = create_queue.pop(0)
                sent_bodies.append(json.loads(data))
                status_code = 202 if "registry_proxy/" in url else 200
                return status_code, {}, json.dumps({"creative_id": cid}).encode()
            if method == "GET" and "/generated_creatives/" in url:
                cid = url.rstrip("/").split("/")[-1]
                media_url, _ = made_urls[cid]
                key = "videoUrl" if media_url.endswith(".mp4") else "imageUrl"
                return 200, {}, json.dumps({"status": "completed", key: media_url, "creditsUsed": 4}).encode()
            for media_url, blob in made_urls.values():
                if method == "GET" and url == media_url:
                    return 200, {}, blob
            raise AssertionError(f"unexpected request: {method} {url}")

        sent_bodies: list[dict] = []
        monkeypatch.setattr(network, "request", fake_net)

        for asset_id, name in (("marina", "The Marina"), ("terrace", "The Terrace")):
            est = tools.call(ws, "cast", {
                "action": "draw", "board": board, "asset": asset_id, "kind": corekit.KIND,
                "name": name, "what": "waterfront limestone architecture", "signature": "arched stone colonnade",
            })["estimate"]
            assert tools.call(ws, "cast", {
                "action": "draw", "board": board, "asset": asset_id,
                "approve": {"estimate": est["digest"], "said": "yes"},
            })["ok"]
            corekit.work(ws)
            item = next(i for i in tools.call(ws, "style", {"action": "show", "board": board})["items"] if i["id"] == asset_id)
            assert tools.call(ws, "style", {
                "action": "decide", "board": board, "item": asset_id, "decision": "approve",
                "seen": item["candidates"][-1]["seen"], "said": "ok",
            })["ok"]

        sent_bodies.clear()
        uploaded_files.clear()
        upload_n["i"] = 0

        # 1) Combined frame + assets on multi-reference video model
        size_str = "853x480" if resolution == "480p" else "1280x720"
        combined_plan = {
            "version": 1,
            "kind": "video",
            "format": corekit.FILM,
            "board": board,
            "sizes": [size_str],
            "models": {"video": model_name},
            "items": [
                {"id": "kf-open", "job": "image", "shape": "16:9", "assets": ["marina", "terrace"], "takes": 2, "pick": True,
                 "seen": "Dawn light across The Marina and The Terrace."},
                {"id": "take-1", "job": "video", "seconds": seconds, "shape": "16:9", "resolution": resolution,
                 "frame": "kf-open", "assets": ["marina", "terrace"],
                 "shots": [
                     {"seconds": seconds / 2, "seen": "Slow glide across The Marina.", "camera": "slow dolly"},
                     {"seconds": seconds / 2, "seen": "Cut to The Terrace colonnade.", "camera": "steady track"},
                 ]},
            ],
        }
        chk = tools.call(ws, "plan", {"action": "check", "plan": combined_plan})
        assert chk["ok"], chk["errors"]
        run_id = chk["run"]["id"]
        assert tools.call(ws, "generate", {"run": run_id, "approve": {"estimate": chk["estimate"]["digest"], "said": "yes"}})["ok"]
        corekit.work(ws)
        tools.call(ws, "generate", {"run": run_id})
        picked = tools.call(ws, "generate", {"run": run_id, "pick": {"item": "kf-open", "row": "kf-open-r1-b", "said": "pick b"}})
        assert picked["ok"], picked["errors"]

        sent_bodies.clear()
        assert tools.call(ws, "generate", {"run": run_id, "approve": {"estimate": picked["estimate"]["digest"], "said": "yes"}})["ok"]
        corekit.work(ws)

        (vid_body,) = sent_bodies
        assert vid_body["params"]["imageRole"] == "reference"
        assert "imageRoles" not in vid_body["params"]
        assert vid_body["params"]["aspectRatio"] == "16:9"
        assert len(vid_body["images"]) == 3
        assert "kf-open-r1-b" in vid_body["images"][0], f"Image 1 must be the picked opening frame; got {vid_body['images']}"
        assert vid_body["prompt"].startswith(
            "Image 1 is the opening frame of this clip: open directly on Image 1's exact framing, subjects, and light. "
            "Image 2 shows The Marina from three sides. Image 3 shows The Terrace from three sides."
        )

        # 2) Frame-only video item (no assets) retains pixel-locked imageRole: "first-frame"
        sent_bodies.clear()
        frame_only_plan = {
            **combined_plan,
            "items": [
                combined_plan["items"][0],
                {k: v for k, v in combined_plan["items"][1].items() if k != "assets"},
            ],
        }
        chk2 = tools.call(ws, "plan", {"action": "check", "run": run_id, "plan": frame_only_plan})
        assert chk2["ok"], chk2["errors"]
        assert "Image 1 is the opening frame" not in chk2["prompts"]["take-1"]
        assert tools.call(ws, "generate", {"run": run_id, "approve": {"estimate": chk2["estimate"]["digest"], "said": "yes"}})["ok"]
        corekit.work(ws)

        (only_body,) = sent_bodies
        assert only_body["params"]["imageRole"] == "first-frame"
        assert "imageRoles" not in only_body["params"]
        assert len(only_body["images"]) == 1 and "kf-open-r1-b" in only_body["images"][0]


