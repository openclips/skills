"""Comprehensive offline tests for the Realistic Avatar Generation Engine & HeyGen Avatar 6
(ADR-0010, ADR-0011):

1. HeyGen v3 Model API adapter (`adapters/providers/heygen.py`) + OpenClips presenter seam.
2. Cross-model declarative `Prompt Profile` compiler (`core/prompt.py` + `config/models.yaml`).
3. Neutral-ground 3-panel `character` sheets vs `presenter-portrait` & photographic Style Packs.
4. Long-form talking-head `presenter` pipeline (`core/plans.py`, `core/runs.py`, `core/jobs.py`,
   `core/timeline.py`, `core/chapters.py`), including default `heygen-avatar-6` and honoring
   explicit user model overrides.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import wave
from pathlib import Path

import pytest

from adapters import env, network, providers
from adapters.providers import heygen, openclips_api
from core import accounts, catalog, chapters, data, files, frames, jobs, plans, prompt, runs, timeline, tools
from tests import corekit
from tests.corekit import Wire, mp4, png

ROOT = Path(__file__).resolve().parent.parent
HEYGEN_KEY = "hg-test-secret-key"
OPENCLIPS_BASE = "https://api.openclips.example"
OPENCLIPS_TOKEN = "oc-test-token-456"
WS_ID = "ws_99"


def _wav_bytes(seconds: float = 2.0, rate: int = 16000) -> bytes:
    """Create a valid silent PCM WAV file of exact duration `seconds`."""
    buf = io.BytesIO()
    n_frames = max(1, int(round(seconds * rate)))
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def _write_file(folder: Path, rel: str, blob: bytes) -> dict:
    path = folder / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    return {"file": rel, "sha256": hashlib.sha256(blob).hexdigest()}


def _approve_cast_asset(ws, board_id: str, asset_id: str, *, kind: str, name: str, blob: bytes | None = None) -> None:
    """Register and approve a Cast asset on a board via the real v2 `style(decide)` flow (zero spend)."""
    asset_dir = ws.path("boards", board_id, "assets", asset_id)
    asset_dir.mkdir(parents=True, exist_ok=True)
    img_bytes = blob or png((140, 120, 110), 64)
    img_path = asset_dir / "default-r1-a.png"
    img_path.write_bytes(img_bytes)
    rel_file = f"boards/{board_id}/assets/{asset_id}/default-r1-a.png"
    job_id = "j_" + hashlib.sha256(f"{board_id}:{asset_id}".encode()).hexdigest()[:8]
    ws.write_json(
        ws.path("boards", board_id, "jobs", f"{job_id}.json"),
        {
            "version": 1,
            "id": job_id,
            "scope": f"boards/{board_id}",
            "item": asset_id,
            "take": "r1-a",
            "kind": "image",
            "key": hashlib.sha256(job_id.encode()).hexdigest(),
            "approval": {"estimate": "seed0000", "said": "seed"},
            "provider": "openclips_api",
            "model": "openclips-image-pro",
            "state": "done",
            "held_usd": 0.2375,
            "usd": 0.2375,
            "basis": "list",
            "prompt": "seed test portrait",
            "request": {"model": "seedream-5.0-pro"},
            "leaves": [],
            "makes": f"boards/{board_id}/assets/{asset_id}/default-r1-a",
            "handle": {"creative_id": "cr_seed"},
            "files": [{"file": rel_file, "sha256": hashlib.sha256(img_bytes).hexdigest()}],
            "error": None,
            "at": {"reserved": "2026-11-27T00:00:00Z", "done": "2026-11-27T00:00:01Z"},
        },
    )
    asset_doc = {
        "version": files.ASSET_VERSION,
        "id": asset_id,
        "kind": kind,
        "name": name,
        "what": "founder in a relaxed charcoal knit sweater",
        "signature": "natural short wavy brown hair and calm expression",
        "real": False,
        "takes": [{
            "id": "default-r1-a",
            "of": files.VARIANT,
            "round": 1,
            "job": job_id,
        }],
        "by": "local",
        "at": "2026-11-27T00:00:00Z",
    }
    ws.write_json(asset_dir / "asset.json", asset_doc)
    shown = tools.call(ws, "style", {"action": "show", "board": board_id})
    assert shown["ok"], shown.get("errors")
    item = next(it for it in shown["items"] if it["id"] == asset_id)
    seen = item["candidates"][0]["seen"]
    dec = tools.call(ws, "style", {
        "action": "decide",
        "board": board_id,
        "item": asset_id,
        "decision": "approve",
        "seen": seen,
        "said": "approved for presenter tests",
    })
    assert dec["ok"], dec.get("errors")


# --- 1. HeyGen Avatar 6 Adapter & OpenClips Presenter Seam ---------------------------------------


class TestHeyGenAvatar6Adapter:
    @pytest.fixture(autouse=True)
    def _heygen_env(self, monkeypatch):
        monkeypatch.setenv("HEYGEN_API_KEY", HEYGEN_KEY)

    def test_prepare_cost_and_weigh_across_pro_turbo_and_resolutions(self, tmp_path):
        portrait = _write_file(tmp_path, "portrait.png", png((180, 140, 120), 64))
        audio = _write_file(tmp_path, "voice.wav", _wav_bytes(45.2))
        ref_vid = _write_file(tmp_path, "ref.mp4", mp4())

        pro = data.model("heygen-avatar-6")
        turbo = data.model("heygen-avatar-6-turbo")

        req_1080 = heygen.prepare(pro, {
            "prompt": "Natural relaxed delivery. " + ("x" * 1500),
            "resolution": "1080p",
            "seconds": 45.2,
            "audio": audio,
            "pictures": [portrait],
            "video": ref_vid,
            "shape": "9:16",
            "expressiveness": "high",
        })
        assert req_1080["model"] == "heygen-avatar-6"
        assert req_1080["motion_expressiveness"] == "high"
        assert len(req_1080["motion_prompt"]) == heygen.MAX_MOTION_PROMPT
        assert req_1080["pictures"][0]["file"] == "portrait.png"
        assert req_1080["audio"]["file"] == "voice.wav"
        assert req_1080["video"]["file"] == "ref.mp4"
        assert req_1080["pictures_sent"] == {"side": 2048, "bytes": 10000000}

        # Weight measurement checks bound portraits cleanly
        weight = heygen.weigh(pro, req_1080, tmp_path)
        assert weight is not None and weight["bytes"] > 0

        # Pro 1080p: ceil(45.2) = 46s * $0.10 = $4.60
        assert heygen.cost(pro, req_1080) == {"usd": 4.6, "basis": "list", "read": str(pro["price_read"])}
        # Pro 2k: 46s * $0.145 = $6.67
        req_2k = heygen.prepare(pro, {"resolution": "2k", "seconds": 45.2, "audio": audio, "pictures": [portrait]})
        assert heygen.cost(pro, req_2k) == {"usd": 6.67, "basis": "list", "read": str(pro["price_read"])}
        # Turbo 1080p: 46s * $0.05 = $2.30; Turbo 2k: 46s * $0.09 = $4.14
        req_t1080 = heygen.prepare(turbo, {"resolution": "1080p", "seconds": 45.2, "audio": audio, "pictures": [portrait]})
        req_t2k = heygen.prepare(turbo, {"resolution": "2k", "seconds": 45.2, "audio": audio, "pictures": [portrait]})
        assert heygen.cost(turbo, req_t1080)["usd"] == 2.3
        assert heygen.cost(turbo, req_t2k)["usd"] == 4.14
        # Metered duration overrides list estimate
        metered = heygen.cost(pro, req_1080, usage={"seconds": 44.1})
        assert metered == {"usd": 4.5, "basis": "metered", "read": str(pro["price_read"])}

    def test_submit_uploads_audio_and_ref_video_and_collects_mp4(self, monkeypatch, tmp_path):
        portrait = _write_file(tmp_path, "portrait.png", png((190, 150, 130), 32))
        audio = _write_file(tmp_path, "voice.wav", _wav_bytes(3.0))
        ref_vid = _write_file(tmp_path, "clip.mp4", mp4())
        out_mp4 = mp4()
        cdn_url = "https://cdn.heygen.example/avatar6-out.mp4"

        sent = Wire(monkeypatch, {
            ("POST", "https://api.heygen.com/v3/assets"): [
                {"data": {"asset_id": "asset_audio_1"}},
                {"data": {"asset_id": "asset_image_2"}},
                {"data": {"asset_id": "asset_video_3"}},
            ],
            ("POST", "https://api.heygen.com/v3/models/avatars"): {
                "data": {"video_id": "vid_hg_001"},
            },
            ("GET", "https://api.heygen.com/v3/videos/vid_hg_001"): [
                {"data": {"status": "processing"}},
                {"data": {"status": "completed", "video_url": cdn_url, "duration": 3.2}},
            ],
            ("GET", cdn_url): out_mp4,
        })

        rec = data.model("heygen-avatar-6")
        req = heygen.prepare(rec, {
            "prompt": "Warm steady founder delivery with living eyes.",
            "resolution": "1080p",
            "seconds": 3.0,
            "audio": audio,
            "pictures": [portrait],
            "video": ref_vid,
            "motion_expressiveness": "less",
        })

        handle = heygen.submit(rec, req, tmp_path)
        assert handle == {"video_id": "vid_hg_001"}
        assert heygen.found(rec, req, "vid_hg_001") == {"video_id": "vid_hg_001"}

        # Inspect multipart `/v3/assets` uploads (audio, portrait image, reference video) and avatar payload
        uploads = [s for s in sent.sent if s["url"] == heygen.UPLOAD_URL]
        assert len(uploads) == 3
        assert all(u["headers"]["Content-Type"].startswith("multipart/form-data; boundary=") for u in uploads)
        assert b"Content-Type: audio/wav" in uploads[0]["data"]
        assert b"Content-Type: image/png" in uploads[1]["data"]
        assert b"Content-Type: video/mp4" in uploads[2]["data"]

        avatar_post = next(s for s in sent.sent if s["url"].endswith("/v3/models/avatars"))
        assert avatar_post["headers"]["x-api-key"] == HEYGEN_KEY
        assert len(avatar_post["headers"]["Idempotency-Key"]) == 64
        body = json.loads(avatar_post["data"])
        assert body["model"] == "heygen-avatar-6"
        assert body["audio"] == {"type": "asset_id", "asset_id": "asset_audio_1"}
        assert body["reference_images"] == [{"type": "asset_id", "asset_id": "asset_image_2"}]
        assert body["reference_videos"] == [{"type": "asset_id", "asset_id": "asset_video_3"}]
        assert body["motion_expressiveness"] == "less"
        assert "living eyes" in body["motion_prompt"]

        # Poll running -> completed download
        dest = tmp_path / "out.mp4"
        poll1 = heygen.collect(rec, handle, dest)
        assert poll1 == {"state": "running", "said": "processing"}
        poll2 = heygen.collect(rec, handle, dest)
        assert poll2 == {"state": "done", "usage": {"seconds": 3.2}}
        assert dest.read_bytes() == out_mp4

    def test_submit_refuses_missing_key_tampered_media_and_clear_no_while_leaving_5xx_uncertain(self, monkeypatch, tmp_path):
        portrait = _write_file(tmp_path, "portrait.png", png((150, 110, 100), 16))
        audio = _write_file(tmp_path, "voice.wav", _wav_bytes(2.0))
        rec = data.model("heygen-avatar-6")
        req = heygen.prepare(rec, {"seconds": 2.0, "audio": audio, "pictures": [portrait]})

        # 1. Missing API key refuses before network
        sent = Wire(monkeypatch, {})
        monkeypatch.delenv("HEYGEN_API_KEY", raising=False)
        monkeypatch.setattr(env, "_file", {})
        with pytest.raises(providers.Refused, match="HEYGEN_API_KEY"):
            heygen.submit(rec, req, tmp_path)
        assert sent.sent == []

        # Restore key
        monkeypatch.setenv("HEYGEN_API_KEY", HEYGEN_KEY)

        # 2. Tampered audio SHA-256 refuses before network
        (tmp_path / "voice.wav").write_bytes(_wav_bytes(2.5))
        with pytest.raises(providers.Refused, match="changed after its estimate"):
            heygen.submit(rec, req, tmp_path)
        assert sent.sent == []

        # Rewrite matching audio
        audio2 = _write_file(tmp_path, "voice.wav", _wav_bytes(2.0))
        req2 = heygen.prepare(rec, {"seconds": 2.0, "audio": audio2, "pictures": [portrait]})

        # 3. Clear-no JSON 400 raises Refused (zero cost)
        Wire(monkeypatch, {
            ("POST", heygen.UPLOAD_URL): [
                {"data": {"asset_id": "a1"}},
                {"data": {"asset_id": "i1"}},
            ],
            ("POST", "https://api.heygen.com/v3/models/avatars"): (400, {"error": {"message": "invalid portrait"}}),
        })
        with pytest.raises(providers.Refused):
            heygen.submit(rec, req2, tmp_path)

        # 4. 503 server error raises HttpError (leaves job `uncertain`, never double-bills)
        Wire(monkeypatch, {
            ("POST", heygen.UPLOAD_URL): [
                {"data": {"asset_id": "a1"}},
                {"data": {"asset_id": "i1"}},
            ],
            ("POST", "https://api.heygen.com/v3/models/avatars"): (503, {"error": "temporarily unavailable"}),
        })
        with pytest.raises(network.HttpError):
            heygen.submit(rec, req2, tmp_path)

        # 5. HTML 400 gateway page is NOT a clear no
        Wire(monkeypatch, {
            ("POST", heygen.UPLOAD_URL): [
                {"data": {"asset_id": "a1"}},
                {"data": {"asset_id": "i1"}},
            ],
            ("POST", "https://api.heygen.com/v3/models/avatars"): (400, "<html>Bad Gateway</html>"),
        })
        with pytest.raises(network.HttpError):
            heygen.submit(rec, req2, tmp_path)

        # 6. Collect failed & expired download links return clean failed states
        Wire(monkeypatch, {
            ("GET", "https://api.heygen.com/v3/videos/v_fail"): {"data": {"status": "failed", "error": {"message": "face obscured"}}},
            ("GET", "https://api.heygen.com/v3/videos/v_nolink"): {"data": {"status": "completed"}},
            ("GET", "https://api.heygen.com/v3/videos/v_exp"): {"data": {"status": "completed", "video_url": "https://cdn.heygen.example/expired.mp4", "duration": 5.0}},
            ("GET", "https://cdn.heygen.example/expired.mp4"): (410, "Gone"),
        })
        f1 = heygen.collect(rec, {"video_id": "v_fail"}, tmp_path / "f1.mp4")
        assert f1["state"] == "failed" and "face obscured" in f1["error"]
        f2 = heygen.collect(rec, {"video_id": "v_nolink"}, tmp_path / "f2.mp4")
        assert f2["state"] == "failed" and "no video_url" in f2["error"]
        f3 = heygen.collect(rec, {"video_id": "v_exp"}, tmp_path / "f3.mp4")
        assert f3["state"] == "failed" and "ended" in f3["error"]

    def test_openclips_api_presenter_seam_supports_openclips_avatar_6_and_omnihuman(self, monkeypatch, tmp_path):
        openclips_api.clear_cache()
        monkeypatch.setenv("OPENCLIPS_API_KEY", OPENCLIPS_TOKEN)
        monkeypatch.setenv("OPENCLIPS_API_BASE", OPENCLIPS_BASE)
        monkeypatch.delenv("OPENCLIPS_WORKSPACE_ID", raising=False)

        portrait = _write_file(tmp_path, "portrait.png", png((120, 140, 160), 24))
        audio = _write_file(tmp_path, "voice.wav", _wav_bytes(4.0))
        out_mp4 = mp4()
        media_url = "https://cdn.openclips.example/avatar6-proxy.mp4"

        sent = Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/presigned_upload_url/"): [
                {"uploadUrl": "https://r2.example/put/portrait", "publicUrl": "https://storage.openclips.example/portrait.png"},
                {"uploadUrl": "https://r2.example/put/voice", "publicUrl": "https://storage.openclips.example/voice.wav"},
            ],
            ("PUT", "https://r2.example/put/portrait"): b"",
            ("PUT", "https://r2.example/put/voice"): b"",
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/"): {
                "creative_id": "cr_pres_1",
            },
            ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/cr_pres_1/"): {
                "status": "completed",
                "videoUrl": media_url,
                "creditsUsed": 32,
            },
            ("GET", media_url): out_mp4,
        })

        rec = data.model("openclips-avatar-6")
        assert rec["provider"] == "openclips_api" and rec["api_id"] == "heygen-avatar-6"
        req = openclips_api.prepare(rec, {
            "prompt": "Natural steady presenter delivery.",
            "resolution": "1080p",
            "seconds": 4.0,
            "audio": audio,
            "pictures": [portrait],
            "expressiveness": "default",
        })
        handle = openclips_api.submit(rec, req, tmp_path)
        assert handle == {"creative_id": "cr_pres_1", "workspace_id": WS_ID}

        post = next(s for s in sent.sent if "/registry_proxy/" in s["url"])
        payload = json.loads(post["data"])
        assert payload["model"] == "heygen-avatar-6"
        assert payload["params"] == {"resolution": "1080p", "motionExpressiveness": "default"}
        assert payload["audioUrls"] == ["https://storage.openclips.example/voice.wav"]
        assert payload["images"] == ["https://storage.openclips.example/portrait.png"]

        # OmniHuman 2.0 restricts params to `duration` only (matching OpenClips schema)
        omni_rec = data.model("openclips-omnihuman")
        omni_req = openclips_api.prepare(omni_rec, {
            "prompt": "Natural steady presenter delivery.",
            "resolution": "1080p",
            "seconds": 4.2,
            "audio": audio,
            "pictures": [portrait],
        })
        assert omni_req["params"] == {"duration": 5}

        # Nano Banana Pro uses aspectRatio + imageSize instead of size
        nbp_rec = data.model("openclips-nano-banana-pro")
        nbp_req = openclips_api.prepare(nbp_rec, {"prompt": "raw candid portrait", "shape": "9:16"})
        assert nbp_req["params"] == {"imageSize": "2K", "aspectRatio": "9:16"}

        # GPT Image 2.6 Sunburst & Flare declare `proxy: registry_proxy` and use explicit WxH `size`
        # without `aspectRatio` or `raw`.
        sun_rec = data.model("openclips-gpt-image-sunburst")
        flare_rec = data.model("openclips-gpt-image")
        assert sun_rec["api_id"] == "gpt-image-2.6-sunburst"
        assert sun_rec["marketplace_model"] == "gpt-image-2.6-sunburst"
        assert sun_rec["proxy"] == "registry_proxy"
        assert flare_rec["api_id"] == "gpt-image-2.6-flare"
        assert flare_rec["marketplace_model"] == "gpt-image-2.6-flare"
        assert flare_rec["proxy"] == "registry_proxy"
        for rec_gpt, expected_tag in (
            (sun_rec, "gpt-image-2.6-sunburst"),
            (flare_rec, "gpt-image-2.6-flare"),
        ):
            for shape_name, expected_size in (
                ("9:16", "1440x2560"),
                ("16:9", "2560x1440"),
                ("1:1", "2048x2048"),
                ("4:3", "2368x1776"),
                ("4:5", "1792x2240"),
            ):
                gpt_req = openclips_api.prepare(rec_gpt, {"prompt": "raw candid portrait", "shape": shape_name})
                assert gpt_req["model"] == expected_tag
                assert gpt_req["params"] == {"size": expected_size}
                assert "aspectRatio" not in gpt_req["params"]
                assert "raw" not in gpt_req

        dest = tmp_path / "proxy_out.mp4"
        res = openclips_api.collect(rec, handle, dest)
        assert res["state"] == "done" and dest.read_bytes() == out_mp4

        sent_gpt = Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/preview_cost/"): [
                {"tokenCost": 46, "currentBalance": 1000, "sufficient": True},
                {"tokenCost": 46, "currentBalance": 1000, "sufficient": True},
            ],
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/"): [
                (202, {"id": 85089, "actionStatus": "pending"}),
                (202, {"id": 85090, "actionStatus": "pending"}),
            ],
        })
        sun_req = openclips_api.prepare(sun_rec, {"prompt": "raw candid portrait", "shape": "16:9"})
        sun_cost = openclips_api.preview_cost(sun_rec, sun_req)
        assert sun_cost["credits"] == 46.0
        sun_handle = openclips_api.submit(sun_rec, sun_req, tmp_path)
        assert sun_handle == {"creative_id": "85089", "workspace_id": WS_ID}

        flare_req = openclips_api.prepare(flare_rec, {"prompt": "raw candid portrait", "shape": "9:16"})
        flare_cost = openclips_api.preview_cost(flare_rec, flare_req)
        assert flare_cost["credits"] == 46.0
        flare_handle = openclips_api.submit(flare_rec, flare_req, tmp_path)
        assert flare_handle == {"creative_id": "85090", "workspace_id": WS_ID}

        gpt_posts = [json.loads(s["data"]) for s in sent_gpt.sent if s["url"].endswith("/registry_proxy/")]
        assert gpt_posts == [
            {
                "model": "gpt-image-2.6-sunburst",
                "prompt": "raw candid portrait",
                "params": {"size": "2560x1440"},
            },
            {
                "model": "gpt-image-2.6-flare",
                "prompt": "raw candid portrait",
                "params": {"size": "1440x2560"},
            },
        ]
        assert all("/marketplace_proxy/" not in s["url"] for s in sent_gpt.sent)
        openclips_api.clear_cache()

        # Cast sheet roles (`sheet`) normalize cleanly to `imageRole: "reference"` for video models (Seedance / Omni Flash)
        vid_rec = data.model("openclips-omni-flash")
        vid_req = openclips_api.prepare(vid_rec, {
            "prompt": "Natural calm kitchen talking head.",
            "shape": "9:16",
            "resolution": "1080p",
            "seconds": 8,
            "pictures": [{**portrait, "role": "sheet"}],
        })
        sent_vid = Wire(monkeypatch, {
            ("GET", "/api/auth/me/"): {"workspaces": [{"id": WS_ID}]},
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/presigned_upload_url/"): {
                "uploadUrl": "https://r2.example/put/sheet",
                "publicUrl": "https://storage.openclips.example/sheet.png",
            },
            ("PUT", "https://r2.example/put/sheet"): b"",
            ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/registry_proxy/"): (202, {
                "creative_id": "cr_omni_1",
            }),
        })
        openclips_api.submit(vid_rec, vid_req, tmp_path)
        vid_post = json.loads(next(s for s in sent_vid.sent if "/registry_proxy/" in s["url"])["data"])
        assert vid_post["params"]["imageRole"] == "reference"
        assert "imageRoles" not in vid_post["params"]
        openclips_api.clear_cache()


# --- 2. Cross-Model Declarative Prompt Profiles --------------------------------------------------


class TestCrossModelPromptProfiles:
    PHOTO_STYLE = (
        "## Drawn\n"
        "Candid 50mm documentary portrait framed chest-up in a bright home office.\n\n"
        "## Colours\n"
        "Natural daylight skin tones, deep matte charcoal, and warm walnut.\n\n"
        "## Finish\n"
        "Soft directional window key light with honest unretouched pores and fine optical texture.\n\n"
        "## Avoid\n"
        "Embedded text, plastic skin, airbrushed smoothing, CGI glow, watermarks, split screens.\n"
    )
    STYLIZED_STYLE = (
        "## Drawn\n"
        "Everything is cut from felt in bold graphic diorama compositions.\n\n"
        "## Colours\n"
        "Deep crimson, charcoal shadow, and warm cream.\n\n"
        "## Finish\n"
        "Soft paper-craft diorama light with crisp matte textures.\n\n"
        "## Avoid\n"
        "Embedded text, glossy plastic, watermarks.\n"
    )

    def test_is_photographic_and_filter_avoid_policies(self):
        assert prompt.is_photographic(self.PHOTO_STYLE) is True
        assert prompt.is_photographic(self.STYLIZED_STYLE) is False
        assert prompt.is_photographic(self.STYLIZED_STYLE, meta={"medium": "photography"}) is True
        assert prompt.is_photographic(self.PHOTO_STYLE, meta={"medium": "stylized"}) is False

        raw_avoid = "Embedded text, plastic skin, airbrushed smoothing, CGI look, beauty filter, watermarks, split screens."
        assert prompt.filter_avoid(raw_avoid, "standard") == raw_avoid
        assert prompt.filter_avoid(raw_avoid, "positive_only") == ""
        lean = prompt.filter_avoid(raw_avoid, "lean")
        assert "Embedded text" in lean and "watermarks" in lean and "split screens" in lean
        for banned in ("plastic", "airbrushed", "cgi", "beauty filter"):
            assert banned not in lean.lower()

    def test_ctlt_ordering_scope_locked_refs_and_per_model_bias_fixes(self):
        pics = [
            {"role": "sheet", "name": "Mara", "shows": "shows Mara across three neutral-grey panels"},
            {"role": "style", "shows": "shows the look only"},
        ]

        # Seedream Pro: CTLT order, scope-locked identity ref, positive-only (no Exclude:)
        sd_prompt = prompt.build(
            shows="Mara speaks calmly beside a sunlit desk.",
            style=self.PHOTO_STYLE,
            needs=data.model("openclips-image-pro")["prompt"],
            pictures=pics,
            meta={"medium": "photography"},
        )
        assert "do not beautify or smooth the skin" in sd_prompt
        assert "The second reference picture shows the look only." in sd_prompt
        assert sd_prompt.index("Soft directional window key light") < sd_prompt.index("Mara speaks calmly")
        assert sd_prompt.index("Mara speaks calmly") < sd_prompt.index("Natural daylight skin tones")
        assert "enlarged pores" in sd_prompt
        assert "peach fuzz" in sd_prompt
        assert "limbal ring" in sd_prompt
        assert "Exclude:" not in sd_prompt

        # Nano Banana Pro: soft lens micro-contrast counter-bias + lean Avoid (no "plastic skin")
        nbp_prompt = prompt.build(
            shows="Mara speaks calmly beside a sunlit desk.",
            style=self.PHOTO_STYLE,
            needs=data.model("openclips-nano-banana-pro")["prompt"],
            pictures=pics,
            meta={"medium": "photography"},
        )
        assert "micro-contrast" in nbp_prompt
        assert "Exclude: Embedded text, watermarks, split screens." in nbp_prompt
        assert "plastic skin" not in nbp_prompt.lower()

        # Nano Banana 2: raw unretouched texture retention counter-bias
        nb2_prompt = prompt.build(
            shows="Mara speaks calmly.",
            style=self.PHOTO_STYLE,
            needs=data.model("openclips-nano-banana-2")["prompt"],
            meta={"medium": "photography"},
        )
        assert "raw unretouched candid skin texture" in nb2_prompt

        # GPT Image: neutral daylight white balance counter-bias against amber tint
        gpt_prompt = prompt.build(
            shows="Mara speaks calmly.",
            style=self.PHOTO_STYLE,
            needs=data.model("openclips-gpt-image")["prompt"],
            meta={"medium": "photography"},
        )
        assert "neutral daylight white balance" in gpt_prompt

        # Stylized Board NEVER receives photographic realism cues or CTLT reordering!
        stylized_out = prompt.build(
            shows="A fox reads a letter.",
            style=self.STYLIZED_STYLE,
            needs=data.model("openclips-nano-banana-pro")["prompt"],
            meta={"medium": "stylized"},
        )
        assert "visible pores" not in stylized_out
        assert "micro-contrast" not in stylized_out
        assert stylized_out.index("A fox reads a letter.") < stylized_out.index("Everything is cut from felt")

    def test_a_place_alone_takes_no_skin_cues_and_no_face_lock(self):
        needs = data.model("openclips-nano-banana-pro")["prompt"]
        bay = {"role": "sheet", "name": "the bay", "people": False, "shows": "shows the bay from three sides"}
        mara = {"role": "sheet", "name": "Mara", "shows": "shows Mara across three neutral-grey panels"}

        place = prompt.build(shows="The bay at sunset.", style=self.PHOTO_STYLE, needs=needs, pictures=[bay],
                             meta={"medium": "photography"}, people=False)
        assert "enlarged pores" not in place and "peach fuzz" not in place and "facial structure" not in place
        assert "shows the bay from three sides." in place
        assert "micro-contrast" in place, "the model's own bias fix is about its lens, so it stays"

        both = prompt.build(shows="Mara walks along the bay.", style=self.PHOTO_STYLE, needs=needs, pictures=[bay, mara],
                            meta={"medium": "photography"})
        assert "enlarged pores" in both
        assert "shows the bay from three sides." in both and both.count("Preserve exact facial structure") == 1
        assert both.index("Preserve exact facial structure") > both.index("Mara across"), "the lock binds the person's sheet only"

    def test_video_syntax_single_shot_prose_vs_multi_shot_hard_cut_and_talking_head_cues(self):
        needs = data.model("openclips-video")["prompt"]
        assets = [{"name": "Mara", "what": "founder", "signature": "wavy hair"}]

        # Single-shot locked talking head -> flowing prose + camera_lock_cue + talking_head_cue
        single = prompt.clip(
            [{"seconds": 6, "seen": "Mara speaks directly to camera explaining the roadmap.", "camera": "locked tripod eye level"}],
            assets,
            needs=needs,
            has_people=True,
        )
        assert single.startswith("Single continuous take, 0 to 6 s (no cuts, no jumps).")
        assert "HARD CUT" not in single
        assert "locked off" in single.lower() and "no parallax" in single.lower()
        assert "medium close-up" in single.lower()

        # Multi-shot -> timed HARD CUT markers
        multi = prompt.clip(
            [
                {"seconds": 3, "seen": "Mara listens at a wooden desk.", "camera": "slow push in"},
                {"seconds": 3, "seen": "Close-up of hands opening a leather notebook.", "camera": "handheld"},
            ],
            assets,
            needs=needs,
            has_people=True,
        )
        assert "Shot 1, 0 to 3 s:" in multi and "HARD CUT." in multi
        assert "Shot 2, 3 to 6 s:" in multi and not multi.splitlines()[1].endswith("HARD CUT.")

        # Explicit continuous=True combines multi-beat shots into prose without cuts
        cont = prompt.clip(
            [
                {"seconds": 3, "seen": "Mara leans forward.", "camera": "handheld"},
                {"seconds": 3, "seen": "Mara smiles naturally.", "camera": "handheld"},
            ],
            assets,
            needs=needs,
            continuous=True,
            has_people=True,
        )
        assert cont.startswith("Single continuous take, 0 to 6 s (no cuts, no jumps).")
        assert "HARD CUT" not in cont

        # Wide talking-head risk detector
        assert prompt.wide_talking_head_risk(
            [{"seconds": 6, "seen": "Full-body wide shot of Mara speaking to camera across the studio."}],
            has_people=True,
        ) is True
        assert prompt.wide_talking_head_risk(
            [{"seconds": 6, "seen": "Chest-up close-up of Mara speaking to camera."}],
            has_people=True,
        ) is False

        # Gemini Omni Flash (1.2) enforces positive-only, and retired veo-3.1 is absent from registry
        assert data.model("openclips-veo") is None
        assert data.model("seedream-5.5")["api_id"] == "dola-seedream-5-5-261028"
        omni_out = prompt.build(
            shows=single,
            style=self.PHOTO_STYLE,
            needs=data.model("openclips-omni-flash")["prompt"],
            meta={"medium": "photography"},
        )
        assert "Exclude:" not in omni_out

    def test_motion_prompt_stays_positive_capped_and_never_leaks_style_finish_lighting(self):
        dark_finish_style = (
            "## Drawn\nRaw smartphone front-camera snapshot.\n\n"
            "## Colours\nNatural room colours.\n\n"
            "## Finish\nUneven window light, slight auto-exposure drift, visible low-light digital sensor noise in shadows.\n\n"
            "## Avoid\nEmbedded text, watermarks.\n"
        )
        mp = prompt.motion_prompt(
            "Deliver the opening hook with calm confidence.",
            style=dark_finish_style,
            needs=data.model("heygen-avatar-6")["prompt"],
            assets=[{"name": "Mara"}],
            meta={"medium": "photography"},
        )
        assert len(mp) <= prompt.MAX_MOTION_PROMPT
        assert "Mara" in mp
        assert "natural blinks" in mp
        assert "brightness, exposure" in mp
        assert "Exclude:" not in mp
        # Regression guard: Style Pack `## Finish` lighting/exposure prose must never leak into motion_prompt
        for leaked in ("low-light", "auto-exposure drift", "in shadows"):
            assert leaked not in mp.lower()


# --- 3. Neutral-Ground Cast Sheets & New Realistic Style Packs -----------------------------------


class TestNeutralCastSheetsAndStylePacks:
    def test_character_sheet_isolates_neutral_ground_on_photo_board_while_presenter_portrait_inherits_style(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Founder Channel", language="en", presenter_mode="virtual_figure")
        forked_photo = catalog.fork_pack(ws, acc["id"], "natural-studio-presenter")
        acc_ws = ws.for_account(acc["id"])
        board_photo = forked_photo["board"]

        # Attach a real style picture to the board's learned style.md so we verify neutral_ground omits it
        mood_rel = "references/mood.png"
        mood_path = acc_ws.path("boards", board_photo, mood_rel)
        mood_path.parent.mkdir(parents=True, exist_ok=True)
        mood_path.write_bytes(png((20, 40, 80), 32))
        style_path = files.style_file(acc_ws, board_photo)
        raw_style = style_path.read_text(encoding="utf-8")
        if "pictures: []" in raw_style:
            style_text = raw_style.replace("pictures: []", f"pictures:\n  - {mood_rel}", 1)
        else:
            style_text = raw_style.replace("\n---\n", f"\npictures:\n  - {mood_rel}\n---\n", 1)
        style_path.write_text(style_text, encoding="utf-8")
        # Re-approve style fingerprint with the attached picture
        shown_s = tools.call(acc_ws, "style", {"action": "show", "board": board_photo})
        assert shown_s["ok"], shown_s.get("errors")
        style_item = next(it for it in shown_s["items"] if it["id"] == files.STYLE)
        assert len(style_item["pictures"]) == 1
        tools.call(acc_ws, "style", {
            "action": "decide",
            "board": board_photo,
            "item": files.STYLE,
            "decision": "approve",
            "seen": style_item["seen"],
            "said": "approved with style ref",
        })

        # 1. Neutral-ground 3-view character sheet on photographic board:
        #    uses openclips-gpt-image-sunburst by default, 16:9 shape, omits graded Board style words & moodboard pictures
        char_out = tools.call(acc_ws, "cast", {
            "action": "draw",
            "board": board_photo,
            "asset": "mara-sheet",
            "kind": "character",
            "name": "Mara",
            "what": "founder in a navy crewneck",
            "signature": "short wavy brown hair",
            "real": False,
        })
        assert char_out["ok"], char_out["errors"]
        assert char_out["estimate"]["rows"][0]["model"] == "openclips-gpt-image-sunburst"
        assert "Three-view photographic character reference sheet" in char_out["prompt"]
        assert "30-degree three-quarter" in char_out["prompt"]
        assert "crops cleanly through the neck" in char_out["prompt"]
        photo_drawn_lead = catalog.load_pack("natural-studio-presenter")["style_md"]["parts"]["Drawn"][:40]
        assert photo_drawn_lead not in char_out["prompt"]
        assert char_out["estimate"]["leaves"] == [], "neutral_ground character sheet must not leak graded moodboard pictures"

        # 2. Single-frame 9:16 presenter-portrait on the SAME photographic board:
        #    inherits Board lighting/style words AND binds the board's moodboard reference picture
        port_out = tools.call(acc_ws, "cast", {
            "action": "draw",
            "board": board_photo,
            "asset": "mara-presenter",
            "kind": "presenter-portrait",
            "name": "Mara",
            "what": "founder in a navy crewneck",
            "signature": "short wavy brown hair",
            "real": False,
        })
        assert port_out["ok"], port_out["errors"]
        assert "Raw unedited vertical 9:16 candid camera still" in port_out["prompt"]
        assert photo_drawn_lead in port_out["prompt"]
        assert len(port_out["estimate"]["leaves"]) == 1

        # 3. Character sheet on a stylized (illustration) board KEEPS the stylized Board's look
        forked_stylized = catalog.fork_pack(ws, acc["id"], "faceless-story")
        board_stylized = forked_stylized["board"]
        stylized_style = files.style_file(acc_ws, board_stylized)
        stylized_style.write_text(
            "---\nstyle: stylized-test\ntitle: Stylized ink test\nmedium: illustration\nevidence: unit test\n---\n"
            "## Drawn\nExpressive cinematic realism painted in bold ink brushwork.\n\n"
            "## Colours\nDeep indigo shadows and warm lantern amber.\n\n"
            "## Finish\nTextured gouache wash with crisp contour ink lines.\n\n"
            "## Avoid\nText, words, logos, or watermarks.\n",
            encoding="utf-8",
        )
        shown_st = tools.call(acc_ws, "style", {"action": "show", "board": board_stylized})
        assert shown_st["ok"], shown_st.get("errors")
        st_item = next(it for it in shown_st["items"] if it["id"] == files.STYLE)
        tools.call(acc_ws, "style", {
            "action": "decide",
            "board": board_stylized,
            "item": files.STYLE,
            "decision": "approve",
            "seen": st_item["seen"],
            "said": "approved stylized test board",
        })
        stylized_char = tools.call(acc_ws, "cast", {
            "action": "draw",
            "board": board_stylized,
            "asset": "narrator",
            "kind": "character",
            "name": "Kael",
            "what": "hooded archivist",
            "signature": "brass lantern",
            "real": False,
        })
        assert stylized_char["ok"], stylized_char["errors"]
        assert "Raw unedited consumer-camera capture" not in stylized_char["prompt"]
        assert "Expressive cinematic realism" in stylized_char["prompt"]

        # 4. Simplified Cast taxonomy: exactly two human sheets (`character` + `presenter-portrait`)
        human_sheets = sorted(k for k in data.sheets() if (data.sheet(k) or {}).get("people") is True)
        assert human_sheets == ["character", "presenter-portrait"]

    def test_place_sheet_on_a_dusk_style_holds_no_hour_while_its_scenes_and_prop_sheets_keep_it(self, tmp_path):
        # every daytime place sheet came out at blue hour from daytime photos
        hour_words = ("golden-hour", "golden hour", "blue-hour", "blue hour", "dusk", "twilight", "sunset", "lamplight")
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Bay Residences", language="en", presenter_mode="footage_only")
        board = catalog.fork_pack(ws, acc["id"], "cinematic-showcase")["board"]
        acc_ws = ws.for_account(acc["id"])
        assert [k for k in data.sheets() if (data.sheet(k) or {}).get("neutral_hour")] == ["place"]

        place = tools.call(acc_ws, "cast", {"action": "draw", "board": board, "asset": "villa-terrace", "kind": "place",
                                            "name": "Villa terrace", "what": "waterfront villa terrace above a bay",
                                            "signature": "a potted olive tree and a long wooden dining table"})
        assert place["ok"], place["errors"]
        assert not [word for word in hour_words if word in place["prompt"].lower()]
        for kept in ("Cinema prime optics with natural optical depth",                  # optics
                     "Honed stone, timber grain, woven linen, brushed metal",           # materials
                     "Mid-key editorial warm-cool balance: ivory stone, sand, and champagne highlights",   # palette
                     "Horizons stay level and architectural verticals true",            # framing
                     "Clean, natural, readable daylight"):                              # the sheet's own light
            assert kept in place["prompt"], kept

        # A prop sheet and a scene of the same board keep the style's hour
        prop = tools.call(acc_ws, "cast", {"action": "draw", "board": board, "asset": "glass", "kind": "prop",
                                           "name": "Crystal glass", "what": "a chilled crystal tumbler",
                                           "signature": "a heavy faceted base"})
        assert prop["ok"], prop["errors"]
        assert "golden-hour raking sun" in prop["prompt"] and "dusk blue skies" in prop["prompt"]
        scene = tools.call(acc_ws, "plan", {"action": "check", "account": acc["id"], "plan": {
            "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
            "items": [{"id": "terrace", "job": "image", "shape": "9:16", "seen": "An empty stone terrace above the bay."}],
        }})
        assert scene["ok"], scene["errors"]
        for word in ("golden-hour", "blue-hour twilight", "dusk blue skies", "lamplight"):
            assert word in scene["prompts"]["terrace"], word

    @pytest.mark.parametrize("pack, mode, kept", [
        ("creator-talking-reel", "real_person", ("Sharp 35mm documentary-studio", "lived-in room")),
        ("product-commercial", "footage_only", ("A cinema macro or short-telephoto prime", "near 5500 kelvin",
                                                "Seamless paper sweeps and overlapping coloured sheets",
                                                "paper fibre, glass refraction, brushed metal")),
    ])
    def test_place_sheet_holds_no_person_hands_subject_or_skin_of_its_style_but_keeps_lens_and_materials(
            self, tmp_path, pack, mode, kept):
        # creator-talking-reel place sheets drew a stranger; tabletop place sheets drew hands and a product
        people = ("One real person", "Real hands", "One hero subject", "They sit", "pores", "peach fuzz", "lip lines",
                  "forehead sheen", "skin", "cheek", "catchlights")
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Set Studio", language="en", presenter_mode=mode)
        board = catalog.fork_pack(ws, acc["id"], pack)["board"]
        acc_ws = ws.for_account(acc["id"])
        assert [k for k in data.sheets() if (data.sheet(k) or {}).get("nobody")] == ["place"]

        place = tools.call(acc_ws, "cast", {"action": "draw", "board": board, "asset": "studio-set", "kind": "place",
                                            "name": "Studio set", "what": "a tabletop studio set",
                                            "signature": "a matte charcoal block on seamless paper"})

        assert place["ok"], place["errors"]
        assert not [word for word in people if word in place["prompt"]]
        for word in kept:
            assert word in place["prompt"], word
        assert "stands empty and ready for the product" in place["prompt"]

        # A scene of the same board keeps the style's people words
        scene = tools.call(acc_ws, "plan", {"action": "check", "account": acc["id"], "plan": {
            "version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
            "items": [{"id": "shot", "job": "image", "shape": "9:16", "seen": "Hands set a cup on the block."}],
        }})
        assert scene["ok"], scene["errors"]
        assert ("One real person" if pack == "creator-talking-reel" else "Real hands") in scene["prompts"]["shot"]


# --- 4. Long-Form Presenter Pipeline, Q13 Override, Money Gate & Timeline Wiring -----------------


class TestLongFormPresenterPipelineAndOverrides:
    def test_long_episode_defaults_to_heygen_avatar_6_and_honors_explicit_model_override(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Longform YT", language="en", presenter_mode="virtual_figure")
        forked = catalog.fork_pack(ws, acc["id"], "natural-studio-presenter")
        acc_ws = ws.for_account(acc["id"])
        board_id = forked["board"]

        _approve_cast_asset(acc_ws, board_id, "mara-port", kind="presenter-portrait", name="Mara")
        _approve_cast_asset(acc_ws, board_id, "mara-turnaround", kind="character", name="Mara")
        ref_vid_path = acc_ws.path("media", "ref_motion.mp4")
        ref_vid_path.parent.mkdir(parents=True, exist_ok=True)
        ref_vid_path.write_bytes(mp4())

        # A. Without an override, default to the hosted portrait route at 1080p.
        plan_default = {
            "version": 1,
            "kind": "video",
            "format": "long-episode",
            "board": board_id,
            "sizes": ["youtube/video-1080p"],
            "items": [
                {"id": "vo", "job": "voice", "text": "Welcome back to the channel. " * 25, "language": "en"},
                {
                    "id": "host",
                    "job": "presenter",
                    "asset": "mara-port",
                    "audio_ref": "vo",
                    "motion_prompt": "Speak clearly with subtle relaxed gestures.",
                },
                {"id": "asr", "job": "speech", "ref": "host", "language": "en"},
            ],
        }
        checked = plans.check(acc_ws, plan_default)
        assert checked["errors"] == [], checked["errors"]
        host_paid = next(p for p in checked["paid"] if p["item"] == "host")
        assert host_paid["model"] == "openclips-avatar-6"
        assert host_paid["job"]["resolution"] == "1080p"
        assert "video" not in host_paid["job"]
        direct = {**plan_default["items"][1], "reference_video": "media/ref_motion.mp4"}
        assert plans.check(acc_ws, {**plan_default, "items": [plan_default["items"][0], direct]})["errors"]
        direct["model"] = "heygen-avatar-6"
        legacy = plans.check(acc_ws, {**plan_default, "items": [plan_default["items"][0], direct]})
        assert not legacy["errors"]
        assert legacy["paid"][1]["job"]["video"]["file"] == "media/ref_motion.mp4"
        assert not any("recommended default" in w for w in checked["warnings"])

        # B. Explicit user override to heygen-avatar-6-turbo (still longform_presenter=True -> zero warning)
        plan_turbo = {
            **plan_default,
            "items": [
                plan_default["items"][0],
                {**plan_default["items"][1], "model": "heygen-avatar-6-turbo", "resolution": "2k"},
            ],
        }
        checked_turbo = plans.check(acc_ws, plan_turbo)
        assert checked_turbo["errors"] == [], checked_turbo["errors"]
        turbo_paid = next(p for p in checked_turbo["paid"] if p["item"] == "host")
        assert turbo_paid["model"] == "heygen-avatar-6-turbo"
        assert turbo_paid["job"]["resolution"] == "2k"
        assert not any("recommended default" in w for w in checked_turbo["warnings"])

        # C. Q13 Explicit user override to a non-longform presenter model (`openclips-omnihuman`):
        #    MUST be honored (never refused or overwritten), emitting only an informational warning!
        plan_override = {
            **plan_default,
            "items": [
                {"id": "vo", "job": "voice", "text": "Short chapter narration for override test.", "language": "en"},
                {
                    "id": "host",
                    "job": "presenter",
                    "asset": "mara-port",
                    "audio_ref": "vo",
                    "seconds": 20,
                    "model": "openclips-omnihuman",
                },
            ],
        }
        checked_ov = plans.check(acc_ws, plan_override)
        assert checked_ov["errors"] == [], checked_ov["errors"]
        ov_paid = next(p for p in checked_ov["paid"] if p["item"] == "host")
        assert ov_paid["model"] == "openclips-omnihuman", "explicit user model override MUST be honored (Q13)"
        assert any("honored as requested" in w and "openclips-avatar-6" in w for w in checked_ov["warnings"])

        # D. Multi-panel `character` sheet used on `presenter` emits a helpful warning
        plan_multipanel = {
            **plan_default,
            "items": [
                plan_default["items"][0],
                {"id": "host", "job": "presenter", "asset": "mara-turnaround", "audio_ref": "vo"},
            ],
        }
        checked_mp = plans.check(acc_ws, plan_multipanel)
        assert checked_mp["errors"] == [], checked_mp["errors"]
        assert any("multi-panel" in w for w in checked_mp["warnings"])

    def test_end_to_end_money_gate_order_voice_then_heygen_presenter_then_timeline_and_chapters(self, monkeypatch, tmp_path):
        monkeypatch.setenv("HEYGEN_API_KEY", HEYGEN_KEY)
        monkeypatch.setenv("GOOGLE_API_KEY", "goog-test-key")

        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Studio YT", language="en", presenter_mode="virtual_figure")
        forked = catalog.fork_pack(ws, acc["id"], "natural-studio-presenter")
        acc_ws = ws.for_account(acc["id"])
        board_id = forked["board"]
        _approve_cast_asset(acc_ws, board_id, "mara-port", kind="presenter-portrait", name="Mara")

        # Provide a local workspace WAV audio file so we can exercise HeyGen directly through Money Gate
        wav_rel = "media/ep1_voice.wav"
        wav_path = acc_ws.path(wav_rel)
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        wav_path.write_bytes(_wav_bytes(12.0))

        plan = {
            "version": 1,
            "kind": "video",
            "format": "long-episode",
            "board": board_id,
            "sizes": ["youtube/video-1080p"],
            "items": [
                {
                    "id": "host",
                    "job": "presenter",
                    "asset": "mara-port",
                    "audio_source": wav_rel,
                    "model": "heygen-avatar-6",
                    "motion_prompt": "Natural founder explanation with warm direct eye contact.",
                },
            ],
            "edit": {
                "presenter": {"item": "host"},
                "chapters": [
                    {"id": "intro", "title": "Opening hook", "opener": False, "item_ids": ["host"]},
                    {"id": "deep", "title": "Core breakdown", "opener": {"device": "title", "duration_s": 2.0}, "item_ids": ["host"]},
                    {"id": "wrap", "title": "Takeaway", "opener": {"device": "title", "duration_s": 2.0}, "item_ids": ["host"]},
                ],
            },
        }
        checked = plans.check(acc_ws, plan)
        assert checked["errors"] == [], checked["errors"]

        # Create/check the run via `plan` (`action: check`) and inspect estimate before spend
        created = tools.call(acc_ws, "plan", {"action": "check", "plan": plan})
        assert created["ok"], created["errors"]
        run_id = created["run"]["id"]
        est = created["estimate"]
        assert est["rows"][0]["model"] == "heygen-avatar-6"
        assert est["rows"][0]["usd"] == pytest.approx(1.20, abs=1e-4)  # 12s * $0.10/s (default 1080p)

        # Wire HeyGen HTTP mocks and execute through `generate` Money Gate
        out_mp4 = mp4()
        cdn_url = "https://cdn.heygen.example/ep1-host.mp4"
        Wire(monkeypatch, {
            ("POST", heygen.UPLOAD_URL): [
                {"data": {"asset_id": "asset_ep1_audio"}},
                {"data": {"asset_id": "asset_ep1_image"}},
            ],
            ("POST", "https://api.heygen.com/v3/models/avatars"): {"data": {"video_id": "vid_ep1"}},
            ("GET", "https://api.heygen.com/v3/videos/vid_ep1"): {
                "data": {"status": "completed", "video_url": cdn_url, "duration": 12.0},
            },
            ("GET", cdn_url): out_mp4,
        })

        gen = tools.call(acc_ws, "generate", {
            "run": run_id,
            "approve": {"estimate": est["digest"], "said": "approved for HeyGen Avatar 6 (approved)"},
        })
        assert gen["ok"], gen.get("errors")
        corekit.work(acc_ws)

        # Record manifest row by calling `generate` or `runs.record`
        after = tools.call(acc_ws, "generate", {"run": run_id})
        assert after["ok"], after.get("errors")
        manifest = files.manifest(acc_ws, run_id)
        assert len(manifest["rows"]) == 1
        row = manifest["rows"][0]
        assert row["item"] == "host" and row["job"] == "presenter" and row["model"] == "heygen-avatar-6"
        rows_map = {r["item"]: r for r in manifest["rows"]}

        # Compile 16:9 timeline -> presenter auto-wires into `avatar-right` layout with valid duration
        size_16_9 = frames.size("youtube/video-1080p")
        tl_16_9 = timeline.compile_timeline(
            acc_ws,
            run_id,
            plan=plan,
            manifest_rows=rows_map,
            account=acc,
            size_record=size_16_9,
        )
        assert tl_16_9["presenter"]["layout"] == "avatar-right"
        assert tl_16_9["presenter"]["source"].endswith(row["file"])
        assert tl_16_9["duration_s"] > 0

        # Compile 9:16 timeline -> presenter auto-wires into `split-top` layout
        size_9_16 = frames.size("instagram/reel")
        tl_9_16 = timeline.compile_timeline(
            acc_ws,
            run_id,
            plan=plan,
            manifest_rows=rows_map,
            account=acc,
            size_record=size_9_16,
        )
        assert tl_9_16["presenter"]["layout"] == "split-top"
        assert tl_9_16["presenter"]["source"].endswith(row["file"])

        # Compile multi-chapter episode -> every chapter carries the wired presenter source
        ep = chapters.compile_episode(
            acc_ws,
            run_id,
            plan=plan,
            manifest_rows=rows_map,
            account=acc,
            size_record=size_16_9,
        )
        assert len(ep["chapters"]) == 3
        for ch in ep["chapters"]:
            assert ch["timeline"]["presenter"]["layout"] == "avatar-right"
            assert ch["timeline"]["presenter"]["source"].endswith(row["file"])

    def test_presenter_waits_for_voice_audio_ref_before_money_gate_spend(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Gated Order", language="en", presenter_mode="virtual_figure")
        forked = catalog.fork_pack(ws, acc["id"], "ugc-handheld-phone")
        acc_ws = ws.for_account(acc["id"])
        board_id = forked["board"]
        _approve_cast_asset(acc_ws, board_id, "mara-port", kind="presenter-portrait", name="Mara")

        plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {"id": "vo", "job": "voice", "text": "Here is the real reason avatars used to look plastic.", "language": "en"},
                {"id": "host", "job": "presenter", "asset": "mara-port", "audio_ref": "vo"},
                {"id": "asr", "job": "speech", "ref": "host", "language": "en"},
            ],
        }
        checked = plans.check(acc_ws, plan)
        assert checked["errors"] == [], checked["errors"]
        created = tools.call(acc_ws, "plan", {"action": "check", "plan": plan})
        assert created["ok"], created["errors"]

        # `voice` is ready to pay immediately; `presenter` waits on `audio_ref` (`vo`); `speech` waits on `ref` (`host`)
        rows_by_item = {r["item"]: r for r in created["estimate"]["rows"]}
        assert rows_by_item["vo"]["pays"] is True and rows_by_item["vo"]["waits"] is None
        assert rows_by_item["host"]["pays"] is False and "vo" in (rows_by_item["host"]["waits"] or "")
        assert rows_by_item["asr"]["pays"] is False and "host" in (rows_by_item["asr"]["waits"] or "")


# --- 5. Contextual `realism_tier` & Scale-Aware Prompt Profiles (#87) ----------------------------


class TestContextualRealismTiersAndScaleGating:
    @staticmethod
    def _set_board_realism_tier(
        acc_ws,
        board_id: str,
        tier: str,
        *,
        drawn_override: str | None = None,
        finish_override: str | None = None,
    ) -> None:
        style_path = files.style_file(acc_ws, board_id)
        doc = data.parse(style_path)
        body = doc["body"]
        if drawn_override is not None or finish_override is not None:
            parts_map = prompt.parts(body)
            if drawn_override is not None:
                parts_map["Drawn"] = drawn_override
            if finish_override is not None:
                parts_map["Finish"] = finish_override
            body = "\n\n".join(f"## {k}\n{v}" for k, v in parts_map.items())
        head = {k: v for k, v in doc.items() if k != "body"}
        head["realism_tier"] = tier
        import yaml as _yaml
        style_path.write_text("---\n" + _yaml.safe_dump(head, sort_keys=False) + "---\n" + body + "\n", encoding="utf-8")
        shown = tools.call(acc_ws, "style", {"action": "show", "board": board_id})
        assert shown["ok"], shown.get("errors")
        style_item = next(it for it in shown["items"] if it["id"] == files.STYLE)
        dec = tools.call(acc_ws, "style", {
            "action": "decide",
            "board": board_id,
            "item": files.STYLE,
            "decision": "approve",
            "seen": style_item["seen"],
            "said": f"approved with realism_tier={tier}",
        })
        assert dec["ok"], dec.get("errors")

    def test_models_yaml_exposes_image_and_video_realism_tiers_on_photographic_models(self):
        reg = data.registry()
        profiles = reg.get("_profiles") or {}
        for key in ("image_realism_tiers", "video_realism_tiers"):
            assert key in profiles
            assert set(profiles[key]) >= {"ugc_raw", "documentary_studio", "editorial_cinema"}
            ed_text = " ".join(profiles[key]["editorial_cinema"]).lower()
            for banned in ("consumer-camera", "window daylight", "moody darkness", "enlarged pores",
                           "skin pores", "cheek redness", "chapped", "peach fuzz", "vellus"):
                assert banned not in ed_text, f"{key}.editorial_cinema leaked {banned!r}"

        for model_id in (
            "openclips-image", "openclips-image-pro", "openclips-nano-banana-pro",
            "openclips-nano-banana-2", "openclips-gpt-image", "openclips-gpt-image-sunburst",
            "openclips-qwen-image", "openclips-wan-image",
            "openclips-video", "openclips-kling", "openclips-omni-flash",
            "openclips-minimax", "openclips-wan-video", "openclips-flux-video",
            "seedance-2.5", "seedream-5.5", "gemini-omni-1.2-flash",
        ):
            rec = data.model(model_id)
            assert rec is not None and isinstance(rec.get("prompt", {}).get("realism_tiers"), dict), model_id
            assert set(rec["prompt"]["realism_tiers"]) >= {"ugc_raw", "documentary_studio", "editorial_cinema"}

    def test_editorial_cinema_nine_tool_dispatch_omits_ugc_pores_and_daylight_wb_override(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Harbor Resort", language="en", presenter_mode="footage_only")
        forked = catalog.fork_pack(ws, acc["id"], "plain")
        acc_ws = ws.for_account(acc["id"])
        board_id = forked["board"]
        self._set_board_realism_tier(
            acc_ws,
            board_id,
            "editorial_cinema",
            drawn_override="Cinematic photography from a stabilised 35mm cinema lens along a quiet harbour promenade.",
        )
        # Replace Finish so the style itself is motivated twilight rather than plain window daylight
        patched = tools.call(acc_ws, "style", {
            "action": "patch",
            "account": acc["id"],
            "board": board_id,
            "style_parts": {
                "Colours": "Deep twilight navy sky, pale limestone, and warm 2700 kelvin amber lamp highlights.",
                "Finish": "Motivated blue-hour twilight answered by warm practical terrace lamps with gentle highlight rolloff and crisp stonework.",
            },
            "approve_style": True,
            "reason": "Blue-hour hospitality look",
        })
        assert patched["ok"], patched.get("errors")

        _approve_cast_asset(acc_ws, board_id, "elena", kind="character", name="Elena")

        plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "still-gpt",
                    "job": "image",
                    "model": "openclips-gpt-image",
                    "shape": "9:16",
                    "assets": ["elena"],
                    "seen": "Elena pauses beside warm amber lantern light overlooking the twilight harbour.",
                    "pick": True,
                },
                {
                    "id": "still-sunburst",
                    "job": "image",
                    "model": "openclips-gpt-image-sunburst",
                    "shape": "9:16",
                    "assets": ["elena"],
                    "seen": "Elena steps out onto the limestone balcony at golden hour.",
                },
                {
                    "id": "still-nb2",
                    "job": "image",
                    "model": "openclips-nano-banana-2",
                    "shape": "9:16",
                    "assets": ["elena"],
                    "seen": "Elena adjusts a woven linen shawl near warm interior sconces.",
                },
                {
                    "id": "clip-main",
                    "job": "video",
                    "model": "openclips-omni-flash",
                    "shape": "9:16",
                    "seconds": 6,
                    "resolution": "1080p",
                    "assets": ["elena"],
                    "shots": [
                        {
                            "seconds": 6,
                            "seen": "Elena turns calmly toward the sunlit marina while presenting the promenade.",
                            "camera": "slow smooth dolly push",
                        },
                    ],
                },
            ],
        }
        checked = tools.call(acc_ws, "plan", {"action": "check", "account": acc["id"], "plan": plan})
        assert checked["ok"], checked.get("errors")
        prompts = checked["prompts"]

        banned = (
            "consumer-camera",
            "window daylight",
            "moody darkness",
            "enlarged pores",
            "skin pores",
            "visible pores",
            "cheek redness",
            "chapped",
            "peach fuzz",
            "vellus hair",
            "neutral daylight white balance",
            "warm amber cast",
        )
        for item_id in ("still-gpt", "still-sunburst", "still-nb2", "clip-main"):
            low = prompts[item_id].lower()
            for bad in banned:
                assert bad not in low, f"{item_id} leaked {bad!r} under editorial_cinema:\n{prompts[item_id]}"
            assert "cinema-camera" in low

    @pytest.mark.parametrize("phrase", [
        "small and whole",
        "middle distance",
        "walks away",
        "in profile",
        "from behind",
        "silhouette",
    ])
    @pytest.mark.parametrize("tier", ["ugc_raw", "documentary_studio", "editorial_cinema"])
    def test_wide_and_distant_human_framing_suppresses_pores_via_nine_tool_dispatch(self, tmp_path, phrase, tier):
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Wide Framing Check", language="en", presenter_mode="footage_only")
        forked = catalog.fork_pack(ws, acc["id"], "plain")
        acc_ws = ws.for_account(acc["id"])
        board_id = forked["board"]
        self._set_board_realism_tier(
            acc_ws,
            board_id,
            tier,
            drawn_override="Natural 35mm location photography with honest depth and balanced negative space.",
            finish_override="Motivated afternoon sunlight with natural shadow falloff and clean optical grain.",
        )
        _approve_cast_asset(acc_ws, board_id, "elena", kind="character", name="Elena")

        plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "wide-still",
                    "job": "image",
                    "model": "openclips-image",
                    "shape": "9:16",
                    "assets": ["elena"],
                    "seen": f"Elena crosses the courtyard, {phrase}, under late afternoon light.",
                },
                {
                    "id": "wide-clip",
                    "job": "video",
                    "model": "openclips-video",
                    "shape": "9:16",
                    "seconds": 5,
                    "resolution": "1080p",
                    "assets": ["elena"],
                    "shots": [
                        {
                            "seconds": 5,
                            "seen": f"Elena moves along the pier, {phrase}, as boats drift past.",
                            "camera": "steady glide",
                        },
                    ],
                },
            ],
        }
        checked = tools.call(acc_ws, "plan", {"action": "check", "account": acc["id"], "plan": plan})
        assert checked["ok"], checked.get("errors")
        for item_id in ("wide-still", "wide-clip"):
            low = checked["prompts"][item_id].lower()
            for pore_term in ("enlarged pores", "skin pores", "visible natural pores", "peach fuzz", "vellus hair", "chapped"):
                assert pore_term not in low, f"{item_id} ({tier}, {phrase}) leaked {pore_term!r}"

    def test_realism_tier_none_injects_zero_camera_or_skin_realism_cues(self, tmp_path):
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Illustrated Brand", language="en", presenter_mode="faceless_narrator")
        forked = catalog.fork_pack(ws, acc["id"], "plain")
        acc_ws = ws.for_account(acc["id"])
        board_id = forked["board"]
        # Even when the underlying style started as `plain` (medium: photography), setting
        # `realism_tier: none` suppresses ALL photographic camera and human-skin realism cues.
        self._set_board_realism_tier(acc_ws, board_id, "none")
        _approve_cast_asset(acc_ws, board_id, "hero", kind="character", name="Hero")

        plan = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_id,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "art-still",
                    "job": "image",
                    "model": "openclips-gpt-image",
                    "shape": "9:16",
                    "assets": ["hero"],
                    "seen": "Hero holds a brass compass on a cliff edge.",
                },
                {
                    "id": "art-clip",
                    "job": "video",
                    "model": "openclips-omni-flash",
                    "shape": "9:16",
                    "seconds": 6,
                    "resolution": "1080p",
                    "assets": ["hero"],
                    "shots": [{"seconds": 6, "seen": "Hero turns toward the horizon.", "camera": "slow pan"}],
                },
            ],
        }
        checked = tools.call(acc_ws, "plan", {"action": "check", "account": acc["id"], "plan": plan})
        assert checked["ok"], checked.get("errors")
        for item_id in ("art-still", "art-clip"):
            low = checked["prompts"][item_id].lower()
            for leaked in (
                "consumer-camera",
                "cinema-camera",
                "documentary camera",
                "enlarged pores",
                "skin pores",
                "peach fuzz",
                "neutral daylight white balance",
                "optical grain",
            ):
                assert leaked not in low, f"{item_id} under realism_tier=none leaked {leaked!r}"

    def test_style_guide_separates_ugc_from_editorial_and_character_sheet_preserves_described_wardrobe(self, tmp_path):
        # 1. Style guide separates UGC/presenter camera-roll skin checks from editorial/cinematic motivated lighting
        guide = data.guide("style")
        body = guide["body"]
        formatted = body.format_map(guide["limits"])
        low_guide = formatted.lower()
        assert "editorial" in low_guide and "cinematic" in low_guide
        assert "camera-roll" in low_guide
        assert "motivated" in low_guide
        assert "editorial_cinema" in low_guide and "ugc_raw" in low_guide

        # 2. Character Cast sheet requests exact described wardrobe with authentic fabric drape & weave
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Luxury Hotel", language="en", presenter_mode="footage_only")
        forked = catalog.fork_pack(ws, acc["id"], "cinematic-showcase")
        acc_ws = ws.for_account(acc["id"])
        out = tools.call(acc_ws, "cast", {
            "action": "draw",
            "account": acc["id"],
            "board": forked["board"],
            "asset": "concierge",
            "kind": "character",
            "name": "Luka",
            "what": "hotel concierge in a tailored ivory linen suit and navy silk pocket square",
            "signature": "neatly parted dark hair and warm composed smile",
            "real": False,
        })
        assert out["ok"], out.get("errors")
        low_char = out["prompt"].lower()
        assert "exact described wardrobe" in low_char
        assert "drape" in low_char and "weave" in low_char
        assert "lightly worn" not in low_char
        assert "lived-in everyday wardrobe" not in low_char

    def test_documentary_studio_style_yaml_defaults_and_drawn_wide_gating_through_nine_tool_dispatch(self, tmp_path):
        import shutil as _shutil
        import yaml as _yaml

        # 1. `documentary_studio` keeps authentic studio pores without consumer-camera/window-daylight noise
        ws = corekit.stage(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Studio Host", language="en", presenter_mode="virtual_figure")
        forked = catalog.fork_pack(ws, acc["id"], "natural-studio-presenter")
        acc_ws = ws.for_account(acc["id"])
        board_doc = forked["board"]
        self._set_board_realism_tier(acc_ws, board_doc, "documentary_studio")
        _approve_cast_asset(acc_ws, board_doc, "mara", kind="character", name="Mara")

        plan_doc = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_doc,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "studio-still",
                    "job": "image",
                    "model": "openclips-image",
                    "shape": "9:16",
                    "assets": ["mara"],
                    "seen": "Chest-up portrait of Mara presenting at a clean wooden desk.",
                },
                {
                    "id": "studio-clip",
                    "job": "video",
                    "model": "openclips-video",
                    "shape": "9:16",
                    "seconds": 5,
                    "resolution": "1080p",
                    "assets": ["mara"],
                    "shots": [
                        {
                            "seconds": 5,
                            "seen": "Mara speaks calmly at a studio desk.",
                            "camera": "locked tripod",
                        },
                    ],
                },
            ],
        }
        res_doc = tools.call(acc_ws, "plan", {"action": "check", "account": acc["id"], "plan": plan_doc})
        assert res_doc["ok"], res_doc.get("errors")
        still_low = res_doc["prompts"]["studio-still"].lower()
        assert "documentary camera capture" in still_low and "visible natural pores" in still_low
        assert "consumer-camera" not in still_low and "sensor noise" not in still_low
        clip_low = res_doc["prompts"]["studio-clip"].lower()
        assert "documentary live-action" in clip_low

        # 2. Style Pack declaring `defaults.realism_tier: editorial_cinema` ONLY in `style.yaml`
        #    propagates cleanly through fork -> plan check -> prompt compilation
        cat_root = tmp_path / "catalog"
        _shutil.copytree(catalog.default_root(), cat_root)
        cs_meta_path = cat_root / "cinematic-showcase" / "style.yaml"
        cs_meta = _yaml.safe_load(cs_meta_path.read_text(encoding="utf-8"))
        cs_meta["defaults"]["realism_tier"] = "editorial_cinema"
        cs_meta_path.write_text(_yaml.safe_dump(cs_meta, sort_keys=False), encoding="utf-8")

        forked_cs = catalog.fork_pack(ws, acc["id"], "cinematic-showcase", packs_root=cat_root)
        board_cs = forked_cs["board"]
        _approve_cast_asset(acc_ws, board_cs, "host", kind="character", name="Luka")
        plan_cs = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_cs,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "villa-still",
                    "job": "image",
                    "model": "openclips-gpt-image",
                    "shape": "9:16",
                    "assets": ["host"],
                    "seen": "Luka stands near warm terrace lanterns at blue hour.",
                },
            ],
        }
        res_cs = tools.call(acc_ws, "plan", {"action": "check", "account": acc["id"], "plan": plan_cs})
        assert res_cs["ok"], res_cs.get("errors")
        villa_low = res_cs["prompts"]["villa-still"].lower()
        assert "cinema-camera" in villa_low
        assert "neutral daylight white balance" not in villa_low
        assert "consumer-camera" not in villa_low

        # 3. `Drawn` wide-framing rule ("People, when present, stay small and whole.") suppresses
        #    facial-pore cues even under `ugc_raw` when `seen` does not request a close-up, while
        #    an explicit close-up in `seen` retains them.
        forked_dw = catalog.fork_pack(ws, acc["id"], "plain")
        board_dw = forked_dw["board"]
        self._set_board_realism_tier(
            acc_ws,
            board_dw,
            "ugc_raw",
            drawn_override="Candid 24mm photography. People, when present, stay small and whole.",
            finish_override="Natural daylight with clean shadow falloff and authentic optical grain.",
        )
        _approve_cast_asset(acc_ws, board_dw, "mara", kind="character", name="Mara")
        plan_drawn_wide = {
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board_dw,
            "sizes": ["instagram/reel"],
            "items": [
                {
                    "id": "ambient-wide",
                    "job": "image",
                    "model": "openclips-image",
                    "shape": "9:16",
                    "assets": ["mara"],
                    "seen": "Mara crosses the stone square at dusk.",
                },
                {
                    "id": "explicit-closeup",
                    "job": "image",
                    "model": "openclips-image",
                    "shape": "9:16",
                    "assets": ["mara"],
                    "seen": "Tight chest-up close-up portrait of Mara speaking to camera.",
                },
                {
                    "id": "wide-talking-clip",
                    "job": "video",
                    "model": "openclips-video",
                    "shape": "9:16",
                    "seconds": 5,
                    "resolution": "1080p",
                    "assets": ["mara"],
                    "shots": [
                        {
                            "seconds": 5,
                            "seen": "Mara walks away from behind while explaining the courtyard layout.",
                            "camera": "slow tracking",
                        },
                    ],
                },
            ],
        }
        res_dw = tools.call(acc_ws, "plan", {"action": "check", "account": acc["id"], "plan": plan_drawn_wide})
        assert res_dw["ok"], res_dw.get("errors")
        assert "enlarged pores" not in res_dw["prompts"]["ambient-wide"].lower()
        assert "enlarged pores" in res_dw["prompts"]["explicit-closeup"].lower()
        assert "skin pores" not in res_dw["prompts"]["wide-talking-clip"].lower()


