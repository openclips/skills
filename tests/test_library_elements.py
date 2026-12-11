"""Offline tests for OpenClips Platform Library integration:
- Listing existing local Cast + remote Elements, Avatars, Environments, Creatives, and Products (`cast list`)
- Uploading local images and registering Elements (`character`, `outfit`/look, `location`/`scene`,
  `environment`, `style`, `reference`/`library_asset`) and BytePlus-synced Avatars (`cast register` + Money Gate)
- Polling avatar training readiness (`cast avatar_status`)
- Linking `element:<id>` / `element:<id>:look:<lookId>` / `avatar:<id>` + `@Name` prompts through `plan check` -> `generate`
"""
from __future__ import annotations

import hashlib
import json

import pytest

from adapters import library, network, providers
from adapters.providers import openclips_api
from core import data, jobs, tools
from tests.corekit import png, workspace

BASE = "https://api.openclips.example"
TOKEN = "oc_lib_test_token"
WS_ID = "163"


class Wire:
    """Fake HTTP router over `adapters.network.request` (zero live sockets)."""

    def __init__(self, monkeypatch, routes: dict[tuple[str, str], object]):
        self.routes = {k: list(v) if isinstance(v, list) else [v] for k, v in routes.items()}
        self.sent: list[dict] = []
        openclips_api.clear_cache()
        monkeypatch.setenv("OPENCLIPS_API_KEY", TOKEN)
        monkeypatch.setenv("OPENCLIPS_API_BASE", BASE)
        monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", WS_ID)
        monkeypatch.setattr(network, "request", self.request)
        monkeypatch.setattr(network, "retry", lambda fn, **kw: fn())

    def request(self, method, url, *, headers=None, data=None, timeout=60, retries=0):
        self.sent.append({"method": method, "url": url, "headers": dict(headers or {}), "data": data})
        # Exact path-suffix match, longest suffix wins so `/avatars/train/preview_cost/` beats `/avatars/train`
        url_no_query = url.split("?", 1)[0]
        matches = [
            (suffix, queue)
            for (m, suffix), queue in self.routes.items()
            if m == method and (url.endswith(suffix) or url_no_query.endswith(suffix) or url == suffix)
        ]
        matches.sort(key=lambda pair: len(pair[0]), reverse=True)
        for _, queue in matches:
            reply = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(reply, Exception):
                raise reply
            if isinstance(reply, tuple):
                status, body = reply
                payload = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
                return status, {}, payload
            if isinstance(reply, (dict, list)):
                return 200, {}, json.dumps(reply).encode()
            return 200, {}, reply
        raise AssertionError(f"unmocked request: {method} {url}")

    def calls(self, method: str, needle: str) -> list[dict]:
        return [s for s in self.sent if s["method"] == method and needle in s["url"]]


def _seed_photo(tmp_path, name: str = "portrait.png", colour: tuple[int, int, int] = (40, 80, 120)):
    p = tmp_path / name
    p.write_bytes(png(colour, 64))
    return p


def test_cast_list_returns_local_and_remote_library_with_seedance_status(monkeypatch, tmp_path):
    ws = workspace(tmp_path / "ws")
    created = tools.call(ws, "style", {"action": "new", "name": "Studio Board"})
    assert created["ok"]
    board_id = created["board"]["id"]
    logo_path = _seed_photo(tmp_path, "logo.png")
    kept = tools.call(ws, "cast", {
        "action": "keep",
        "board": board_id,
        "asset": "brand-logo",
        "file": str(logo_path),
        "name": "Brand Logo",
        "what": "wordmark",
        "rights": "mine",
    })
    assert kept["ok"]

    Wire(monkeypatch, {
        ("GET", f"/api/workspaces/{WS_ID}/elements/"): {
            "total": 2,
            "pages": 1,
            "items": [
                {
                    "id": 194,
                    "type": "character",
                    "name": "Dan",
                    "status": "ready",
                    "avatarId": 731,
                    "coverUrl": "https://cdn.example/dan.jpg",
                    "imageCount": 1,
                    "images": [{"id": 1, "creativeId": 41538, "label": "front", "position": 0, "imageUrl": "https://cdn.example/dan.jpg", "broken": False}],
                    "looks": [{"id": 205, "name": "Black Jacket", "status": "ready", "coverUrl": "https://cdn.example/look.jpg"}],
                },
                {
                    "id": 210,
                    "type": "location",
                    "name": "Studio Loft",
                    "status": "ready",
                    "coverUrl": "https://cdn.example/loft.jpg",
                    "imageCount": 1,
                    "images": [{"id": 2, "creativeId": 42001, "label": "wide", "position": 0, "imageUrl": "https://cdn.example/loft.jpg", "broken": False}],
                    "looks": [],
                },
            ],
        },
        ("GET", f"/api/workspaces/{WS_ID}/avatars/"): {
            "total": 1,
            "pages": 1,
            "items": [
                {
                    "id": 731,
                    "name": "Dan",
                    "gender": "Male",
                    "isStock": False,
                    "trainingStatus": "ready",
                    "seedanceAssetUri": "asset://asset-20261022164231-gz8c9",
                    "imageUrl": "https://cdn.example/avatar-731.jpg",
                }
            ],
        },
        ("GET", f"/api/workspaces/{WS_ID}/environments/"): {
            "total": 1,
            "pages": 1,
            "items": [
                {
                    "id": 9,
                    "label": "Sunlit Kitchen",
                    "category": "kitchen",
                    "source": "upload",
                    "status": "ready",
                    "thumbUrl": "https://cdn.example/kitchen.jpg",
                    "isStock": False,
                }
            ],
        },
        ("GET", f"/api/workspaces/{WS_ID}/generated_creatives/"): {
            "total": 1,
            "pages": 1,
            "items": [{"id": 41538, "name": "Dan Front", "mediaKind": "image", "imageUrl": "https://cdn.example/dan.jpg", "actionStatus": "success"}],
        },
        ("GET", f"/api/workspaces/{WS_ID}/products/"): {
            "total": 1,
            "pages": 1,
            "items": [{"id": 2594, "name": "Demo Sneaker", "brandId": 10, "imageUrls": ["https://cdn.example/sneaker.jpg"]}],
        },
        ("GET", f"/api/workspaces/{WS_ID}/elements/kinds/"): {
            "maxImages": 10,
            "types": [{"type": "character", "labels": ["front", "sheet"], "linksAvatar": True}],
        },
    })

    out = tools.call(ws, "cast", {
        "action": "list",
        "payload": {
            "include_creatives": True,
            "include_products": True,
            "include_kinds": True,
        },
    })
    assert out["ok"] is True
    assert len(out["local"]) == 1
    assert out["local"][0]["assets"][0]["id"] == "brand-logo"

    remote = out["remote"]
    assert remote["workspace_id"] == WS_ID
    assert remote["elements_total"] == 2
    dan = remote["elements"][0]
    assert dan["ref"] == "element:194"
    assert dan["mention"] == "@Dan"
    assert dan["avatar_id"] == 731
    assert dan["seedance_asset_uri"] == "asset://asset-20261022164231-gz8c9"
    assert dan["seedance_ready"] is True
    assert dan["looks"][0]["ref"] == "element:194:look:205"

    assert remote["avatars"][0]["ref"] == "avatar:731"
    assert remote["environments"][0]["label"] == "Sunlit Kitchen"
    assert remote["creatives"][0]["id"] == 41538
    assert remote["products"][0]["id"] == 2594
    assert remote["kinds"]["maxImages"] == 10


def test_cast_list_local_only_works_without_api_key(monkeypatch, tmp_path):
    from adapters import env as adapter_env
    monkeypatch.setattr(adapter_env, "_file", {})
    monkeypatch.delenv("OPENCLIPS_API_KEY", raising=False)
    monkeypatch.delenv("OPENCLIPS_API_BASE", raising=False)
    ws = workspace(tmp_path / "ws")
    out = tools.call(ws, "cast", {"action": "list", "payload": {"source": "all"}})
    assert out["ok"] is True
    assert out["remote"] is None
    assert any("not configured" in w.lower() for w in out["warnings"])


def test_cast_register_character_with_avatar_training_money_gate_and_status(monkeypatch, tmp_path):
    ws = workspace(tmp_path / "ws")
    photo = _seed_photo(tmp_path, "dan.png")
    sent = Wire(monkeypatch, {
        ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/presigned_upload_url/"): {
            "uploadUrl": "https://r2.example.invalid/put/dan",
            "publicUrl": "https://cdn.example/dan-uploaded.png",
        },
        ("PUT", "https://r2.example.invalid/put/dan"): b"",
        ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/upload/"): {
            "id": 9001,
            "imageUrl": "https://cdn.example/dan-uploaded.png",
        },
        ("POST", f"/api/workspaces/{WS_ID}/elements/"): {
            "id": 301,
            "type": "character",
            "name": "Dan Test",
            "status": "ready",
            "avatarId": None,
            "coverUrl": "https://cdn.example/dan-uploaded.png",
            "images": [{"id": 11, "creativeId": 9001, "label": "front", "position": 0, "imageUrl": "https://cdn.example/dan-uploaded.png", "broken": False}],
        },
        ("POST", f"/api/workspaces/{WS_ID}/avatars/train"): {
            "id": 801,
            "name": "Dan Test",
            "gender": "Male",
            "isStock": False,
            "trainingStatus": "training",
            "seedanceAssetUri": None,
        },
        ("PATCH", f"/api/workspaces/{WS_ID}/elements/301/"): {
            "id": 301,
            "type": "character",
            "name": "Dan Test",
            "status": "ready",
            "avatarId": 801,
            "coverUrl": "https://cdn.example/dan-uploaded.png",
            "images": [{"id": 11, "creativeId": 9001, "label": "front", "position": 0, "imageUrl": "https://cdn.example/dan-uploaded.png", "broken": False}],
        },
        ("GET", f"/api/workspaces/{WS_ID}/avatars/801/"): [
            {
                "id": 801,
                "name": "Dan Test",
                "gender": "Male",
                "isStock": False,
                "trainingStatus": "ready",
                "seedanceAssetUri": "asset://asset-20261209195000-abc12",
                "imageUrl": "https://cdn.example/avatar-801.jpg",
            }
        ],
    })

    # 1. Missing rights_attested refused before any network call
    no_rights = tools.call(ws, "cast", {
        "action": "register",
        "name": "Dan Test",
        "kind": "character",
        "file": str(photo),
        "payload": {"train_avatar": True},
    })
    assert no_rights["ok"] is False
    assert sent.sent == []

    # 2. Without approve -> Money Gate returns free estimate, zero network calls
    quoted = tools.call(ws, "cast", {
        "action": "register",
        "name": "Dan Test",
        "kind": "character",
        "file": str(photo),
        "payload": {"train_avatar": True, "rights_attested": True, "gender": "Male"},
    })
    assert quoted["ok"] is True
    assert quoted["estimate"]["credits"] == 25.0
    assert quoted["estimate"]["total_usd"] == round(25.0 * openclips_api.USD_PER_CREDIT, 4)
    assert sent.sent == []

    # 3. With approve -> uploads photo, creates Character Element (label='front'), trains Avatar, links avatarId!
    reg = tools.call(ws, "cast", {
        "action": "register",
        "name": "Dan Test",
        "kind": "character",
        "file": str(photo),
        "payload": {"train_avatar": True, "rights_attested": True, "gender": "Male"},
        "approve": {"estimate": quoted["estimate"]["digest"], "said": "approved"},
    })
    assert reg["ok"] is True
    assert reg["element"]["ref"] == "element:301"
    assert reg["element"]["mention"] == "@Dan Test"
    assert reg["element"]["avatar_id"] == 801
    assert reg["avatar"]["ref"] == "avatar:801"
    assert reg["avatar"]["training_status"] == "training"

    el_create = json.loads(sent.calls("POST", "/elements/")[0]["data"])
    assert el_create["type"] == "character"
    assert el_create["images"] == [{"creativeId": 9001, "label": "front"}]
    train_body = json.loads(sent.calls("POST", "/avatars/train")[0]["data"])
    assert train_body == {
        "name": "Dan Test",
        "sourceImageUrls": ["https://cdn.example/dan-uploaded.png"],
        "rightsAttested": True,
        "gender": "Male",
    }
    patch_body = json.loads(sent.calls("PATCH", "/elements/301/")[0]["data"])
    assert patch_body["avatarId"] == 801

    # 4. Poll avatar_status -> ready with BytePlus seedanceAssetUri
    st = tools.call(ws, "cast", {"action": "avatar_status", "payload": {"avatar_id": 801, "wait_s": 0}})
    assert st["ok"] is True
    assert st["ready"] is True
    assert st["avatar"]["seedance_ready"] is True
    assert st["avatar"]["seedance_asset_uri"] == "asset://asset-20261209195000-abc12"


def test_cast_register_all_other_asset_types_scene_outfit_environment_library_asset(monkeypatch, tmp_path):
    ws = workspace(tmp_path / "ws")
    photo = _seed_photo(tmp_path, "asset.png")
    sent = Wire(monkeypatch, {
        ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/presigned_upload_url/"): {
            "uploadUrl": "https://r2.example.invalid/put/asset",
            "publicUrl": "https://cdn.example/asset.png",
        },
        ("PUT", "https://r2.example.invalid/put/asset"): b"",
        ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/upload/"): [
            {"id": 5001, "imageUrl": "https://cdn.example/asset.png"},
            {"id": 5002, "imageUrl": "https://cdn.example/asset.png"},
            {"id": 5003, "imageUrl": "https://cdn.example/asset.png"},
            {"id": 5004, "imageUrl": "https://cdn.example/asset.png"},
            {"id": 5005, "imageUrl": "https://cdn.example/asset.png"},
        ],
        ("POST", f"/api/workspaces/{WS_ID}/environments/upload/"): {
            "id": 77,
            "label": "Neon Rooftop",
            "category": "urban",
            "source": "upload",
            "status": "ready",
            "thumbUrl": "https://cdn.example/asset.png",
            "isStock": False,
        },
        ("POST", f"/api/workspaces/{WS_ID}/elements/"): [
            {"id": 401, "type": "location", "name": "City Alley", "status": "ready", "images": [{"creativeId": 5001, "label": "wide"}]},
            {"id": 402, "type": "outfit", "name": "Leather Jacket", "status": "ready", "ownerElementId": 301, "images": [{"creativeId": 5002, "label": "front"}]},
            {"id": 403, "type": "location", "name": "Neon Rooftop", "status": "ready", "images": [{"creativeId": 5003, "label": "wide"}]},
            {"id": 404, "type": "reference", "name": "Espresso Cup", "status": "ready", "images": [{"creativeId": 5004, "label": "image"}]},
            {"id": 405, "type": "style", "name": "Warm Film", "status": "ready", "images": [{"creativeId": 5005, "label": "sample"}]},
        ],
    })

    # Scene -> location (wide)
    r_scene = tools.call(ws, "cast", {"action": "register", "name": "City Alley", "kind": "scene", "file": str(photo)})
    assert r_scene["ok"] and r_scene["element"]["type"] == "location" and r_scene["element"]["ref"] == "element:401"

    # Outfit / Look owned by Character 301 -> outfit (front), ref element:301:look:402
    r_outfit = tools.call(ws, "cast", {"action": "register", "name": "Leather Jacket", "kind": "outfit", "file": str(photo), "payload": {"owner_element_id": 301}})
    assert r_outfit["ok"] and r_outfit["element"]["type"] == "outfit" and r_outfit["element"]["ref"] == "element:301:look:402"

    # Environment -> BOTH environments/upload/ AND location Element
    r_env = tools.call(ws, "cast", {"action": "register", "name": "Neon Rooftop", "kind": "environment", "file": str(photo), "payload": {"category": "urban"}})
    assert r_env["ok"] and r_env["environment"]["id"] == 77 and r_env["element"]["ref"] == "element:403"

    # Library asset -> reference (image)
    r_ref = tools.call(ws, "cast", {"action": "register", "name": "Espresso Cup", "kind": "library_asset", "file": str(photo)})
    assert r_ref["ok"] and r_ref["element"]["type"] == "reference" and r_ref["element"]["ref"] == "element:404"

    # Style -> style (sample)
    r_style = tools.call(ws, "cast", {"action": "register", "name": "Warm Film", "kind": "style", "file": str(photo)})
    assert r_style["ok"] and r_style["element"]["type"] == "style" and r_style["element"]["ref"] == "element:405"

    el_posts = [json.loads(c["data"]) for c in sent.calls("POST", "/elements/")]
    assert [p["type"] for p in el_posts] == ["location", "outfit", "location", "reference", "style"]
    assert [p["images"][0]["label"] for p in el_posts] == ["wide", "front", "wide", "image", "sample"]
    assert el_posts[1]["ownerElementId"] == 301


def test_plan_check_and_submit_links_element_refs_and_at_mentions_for_seedance(monkeypatch, tmp_path):
    ws = workspace(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Seedance Board"})
    assert board["ok"]
    board_id = board["board"]["id"]

    plan = {
        "version": 1,
        "kind": "video",
        "format": "silent-clip",
        "board": board_id,
        "sizes": ["1080x1920"],
        "items": [
            {
                "id": "v1",
                "job": "video",
                "model": "openclips-video",
                "seconds": 5,
                "shape": "9:16",
                "resolution": "720p",
                "audio_mode": "silent",
                "element_refs": ["element:301", "element:401"],
                "shots": [
                    {
                        "seconds": 5,
                        "seen": "@Dan Test walks through @City Alley and smiles naturally toward the camera",
                        "camera": "gentle handheld push-in",
                    }
                ],
            }
        ],
        "edit": {"fps": 30, "tracks": [{"clip": "v1"}]},
    }

    checked = tools.call(ws, "plan", {"action": "check", "plan": plan})
    assert checked["ok"] is True, checked.get("errors")
    run_id = checked["run"]["id"]

    # Verify the quoted request carries element_refs and preserves @Mentions without leaking unrelated moodboards
    rec = data.model("openclips-video")
    sent = Wire(monkeypatch, {
        ("POST", f"/api/workspaces/{WS_ID}/generated_creatives/generate/marketplace_proxy/"): {
            "creative_id": "cr_seedance_5s",
        }
    })
    # Inspect compiled job in run estimate / submit via openclips_api directly from checked plan
    from core import plans as core_plans
    rechecked = core_plans.check(ws, plan, run_id=run_id)
    v1_paid = rechecked["paid"][0]
    assert v1_paid["job"]["element_refs"] == ["element:301", "element:401"]
    assert v1_paid["job"]["pictures"] == []
    assert "@Dan Test" in v1_paid["job"]["prompt"]
    assert "@City Alley" in v1_paid["job"]["prompt"]

    req = openclips_api.prepare(rec, v1_paid["job"])
    assert req["element_refs"] == ["element:301", "element:401"]
    handle = openclips_api.submit(rec, req, ws.root)
    assert handle == {"creative_id": "cr_seedance_5s", "workspace_id": WS_ID}
    body = json.loads(sent.calls("POST", "marketplace_proxy/")[0]["data"])
    assert body["model"] == "seedance-2.5"
    assert body["images"] == ["element:301", "element:401"]
    assert body["params"]["imageRole"] == "reference"
    assert body["params"]["duration"] == 5
    assert "@Dan Test" in body["prompt"]
    assert "@City Alley" in body["prompt"]

    # Invalid element_refs rejected cleanly by plan check
    bad_plan = json.loads(json.dumps(plan))
    bad_plan["items"][0]["element_refs"] = ["element:0"]
    bad_checked = tools.call(ws, "plan", {"action": "check", "plan": bad_plan})
    assert bad_checked["ok"] is False
