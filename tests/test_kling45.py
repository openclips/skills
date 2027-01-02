"""Live routes exclude the failed Preview. Preserve registry adapter coverage with an offline fixture."""
from __future__ import annotations

import hashlib
import json

import pytest

from adapters import providers
from adapters.providers import openclips_api
from core import data, files, jobs, plans, prompt, tools
from tests import corekit

RETIRED = "openclips-kling-4.5-preview"
MODEL = "fixture-registry-video"
ROUTE = "/api/workspaces/42/generated_creatives/generate/registry_proxy/"
KLING40 = "openclips-kling-4.0"
MARKET = "/api/workspaces/42/generated_creatives/generate/marketplace_proxy/"


@pytest.fixture(autouse=True)
def hosted_only(only_keys):
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    yield
    openclips_api.clear_cache()


@pytest.fixture
def registry_video(monkeypatch):
    """Exercise the former input contract under a synthetic id, only in offline adapter tests."""
    registry = data.registry
    seconds = list(range(3, 46))
    frame = {"pictures": False, "faces": "any", "min_side": 300, "side": 8192, "bytes": 29999999,
             "min_aspect": 0.4, "max_aspect": 2.5, "sets_aspect": True}

    def with_fixture():
        config = registry()
        config["models"][MODEL] = {
            "provider": "openclips_api", "api_id": MODEL, "proxy": "registry_proxy",
            "adaptive_first_frame": False, "audio_param": False, "flf_image_role": "first-last",
            "usd_per_credit": 0.0125, "credits_per_second": {"480p": 13.439, "1080p": 50.09},
            "round_credits_up": True, "price_read": "2026-12-20", "prompt_max_chars": 22000,
            "strict_inputs": True, "params": {"resolution": "1080p", "duration": 5, "aspectRatio": "auto"},
            "durations": seconds, "does": ["video"],
            "takes": {"text": {}, "pictures": {"max": 0}, "first_frame": frame, "last_frame": frame},
            "makes": {"seconds": seconds, "resolutions": ["480p", "1080p"],
                      "shapes": ["auto", "16:9", "9:16", "1:1", "4:3", "3:4", "21:9"],
                      "sound": True, "sound_required": True, "format": "mp4"},
            "prompt": config["_profiles"]["authored_keyframe_prompt"],
        }
        return config

    monkeypatch.setattr(data, "registry", with_fixture)


def test_explicit_version_and_default_request(monkeypatch, tmp_path, registry_video):
    rec = data.model(MODEL)
    assert data.provider_ready(rec["provider"])
    assert rec["provider"] == "openclips_api"
    assert data.model("openclips-kling")["api_id"] == "kling-3.0"
    assert data.default_model("clip.make") == "openclips-video"
    req = openclips_api.prepare(rec, {"prompt": "A courier leaps the gap."})
    wire = corekit.Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", ROUTE + "preview_cost/"): {"tokenCost": 251, "sufficient": True},
        ("POST", ROUTE): {"id": 14},
    })
    assert openclips_api.cost(rec, req)["credits"] == 251
    assert openclips_api.preview_cost(rec, req)["credits"] == 251
    assert openclips_api.submit(rec, req, tmp_path)["creative_id"] == "14"
    assert [json.loads(c["data"]) for c in wire.sent if ROUTE in c["url"]] == [{
        "model": MODEL, "prompt": "A courier leaps the gap.",
        "params": {"duration": 5, "aspectRatio": "auto", "resolution": "1080p"},
    }] * 2


@pytest.mark.parametrize("resolution,previews", [
    ("480p", {3: 41, 5: 68, 8: 108, 10: 135, 12: 162, 15: 202, 24: 323, 25: 336,
              29: 390, 34: 457, 41: 551, 45: 605}),
    ("1080p", {3: 151, 5: 251, 8: 401, 10: 501, 11: 551, 12: 602, 15: 752, 21: 1052, 22: 1102,
               24: 1203, 29: 1453, 31: 1553, 32: 1603, 33: 1653, 41: 2054, 42: 2104, 43: 2154,
               44: 2204, 45: 2255}),
])
def test_per_clip_rounding_matches_registry_previews(resolution, previews, registry_video):
    rec = data.model(MODEL)
    assert rec["makes"]["seconds"] == list(range(3, 46))
    for seconds, expected in previews.items():
        job = {"prompt": "A courier leaps the gap.", "shape": "9:16", "seconds": seconds,
               "resolution": resolution, "audio_mode": "native"}
        assert not jobs.faults({"model": MODEL, "kind": "video", "job": job})
        req = openclips_api.prepare(rec, job)
        assert req["params"] == {"duration": seconds, "aspectRatio": "9:16", "resolution": resolution}
        cost = openclips_api.cost(rec, req)
        assert cost["credits"] == expected
        assert cost["usd"] == round(expected * 0.0125, 4)
        assert openclips_api.cost(rec, req, {"credits": 40})["usd"] == 0.5


def test_text_shapes_and_missing_key(monkeypatch, only_keys, tmp_path, registry_video):
    rec = data.model(MODEL)
    for shape in ("auto", "9:16", "16:9", "1:1", "4:3", "3:4", "21:9"):
        req = openclips_api.prepare(rec, {"prompt": "Surf rolls in.", "shape": shape})
        assert req["params"]["aspectRatio"] == shape
    only_keys({})
    assert not data.provider_ready(rec["provider"])
    wire = corekit.Wire(monkeypatch, {})
    with pytest.raises(providers.Refused, match="OPENCLIPS_API_KEY"):
        openclips_api.submit(rec, req, tmp_path)
    assert not wire.sent


@pytest.mark.parametrize("job", [
    {"seconds": 2}, {"seconds": 46}, {"seconds": 3.5}, {"resolution": "720p"}, {"shape": "4:5"},
    {"audio_mode": "silent"}, {"generate_audio": False}, {"audio": {"file": "voice.wav"}},
    {"video": {"file": "motion.mp4"}}, {"motion_guide": {"source": "motion.mp4"}},
    {"pictures": [{"file": "ref.jpg"}]}, {"element_refs": ["element:42"]},
    {"end_frame": {"file": "last.png"}}, {"prompt": " "}, {"prompt": "x" * 22001},
])
def test_unsupported_jobs_refused_before_upload(job, registry_video):
    with pytest.raises(ValueError):
        openclips_api.prepare(data.model(MODEL), {"prompt": "Surf rolls in.", **job})


@pytest.mark.parametrize("paired", [False, True])
def test_keyframe_role_order_and_inherited_aspect(monkeypatch, tmp_path, paired, registry_video):
    rec = data.model(MODEL)
    frames = {}
    uploads = []
    for i, name in enumerate(["first_frame", "last_frame"] if paired else ["first_frame"]):
        pic = corekit.png((i, 60, 40), size=300)
        (tmp_path / f"{name}.png").write_bytes(pic)
        frames[name] = {"file": f"{name}.png", "sha256": hashlib.sha256(pic).hexdigest()}
        uploads.append({"uploadUrl": f"https://test.example/put/{i}", "publicUrl": f"https://test.example/{i}.png"})
    req = openclips_api.prepare(rec, {"shape": "1:1", **frames})
    assert [image["role"] for image in req["images"]] == list(frames)
    assert openclips_api.weigh(rec, req, tmp_path)["pictures"][0]["px"] == [300, 300]
    wire = corekit.Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", "/api/workspaces/42/generated_creatives/presigned_upload_url/"): uploads,
        ("PUT", "https://test.example/put/"): b"",
        ("POST", ROUTE): {"id": 14},
    })
    openclips_api.submit(rec, req, tmp_path)
    assert wire.body(ROUTE) == {
        "model": MODEL, "prompt": "",
        "params": {"duration": 5, "resolution": "1080p", "imageRole": "first-last" if paired else "first-frame"},
        "images": [f"https://test.example/{i}.png" for i in range(len(frames))],
    }


def test_invalid_picked_frame_refused_before_upload(monkeypatch, tmp_path, registry_video):
    rec = data.model(MODEL)
    pic = corekit.png(size=299)
    (tmp_path / "small.png").write_bytes(pic)
    req = openclips_api.prepare(rec, {"frame": {"file": "small.png", "sha256": hashlib.sha256(pic).hexdigest()}})
    wire = corekit.Wire(monkeypatch, {})
    with pytest.raises(ValueError, match="300 px"):
        openclips_api.weigh(rec, req, tmp_path)
    with pytest.raises(providers.Refused, match="300 px"):
        openclips_api.submit(rec, req, tmp_path)
    assert not wire.sent


@pytest.fixture
def scene(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Studio", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "plain"})["board"]["id"]
    item = {"id": "leap", "job": "video", "model": KLING40, "seconds": 8,
            "resolution": "720p", "shape": "9:16",
            "shots": [{"seconds": 8, "seen": "The courier jumps across a gap.", "sound": "Boots hit tiles."}]}
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
            "items": [item], "edit": {"audio": {"native_audio": {"enabled": True}}}}
    return ws, account, plan


@pytest.fixture
def registry_scene(scene, registry_video):
    scene[2]["items"][0].update(model=MODEL, resolution="480p")
    return scene


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize("scope", ["item", "plan"])
def test_retired_preview_cannot_be_quoted_or_substituted(scene, dry_run, scope):
    ws, account, plan = scene
    assert data.model(RETIRED) is None
    assert RETIRED not in data.registry()["short_video_routes"]["animation"]
    item = plan["items"][0]
    item.update(model=RETIRED, resolution="1080p")
    if scope == "plan":
        plan["models"] = {"video": item.pop("model")}
    result = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": dry_run})
    assert not result["ok"] and "estimate" not in result
    allowed = next(e["allowed"] for e in result["errors"] if e["got"] == RETIRED)
    assert KLING40 in allowed and RETIRED not in allowed and "openclips-happywan-prime" not in allowed
    assert not files.run_ids(ws.for_account(account)) and not ws.host.waiting


def test_direct_guide_promo_reaches_a_free_two_frame_estimate(scene):
    from core import guide
    from tests.test_core_clip import jpeg

    ws, account, _ = scene
    scoped = ws.for_account(account)
    heading = "Kling 4.0 action promo"
    assert heading in (corekit.ROOT / "plugins/openclips/skills/openclips/SKILL.md").read_text()
    page = tools.call(ws, "plan", {"action": "guide", "topic": "direct", "account": account})
    assert page["ok"] and page["part"] == 1 and len(page["text"]) <= guide.LIMIT
    section = page["text"].split(heading, 1)[1]
    example = guide.EXAMPLE.search(section)
    assert example and "invalid_input" in section and "Kling 4.5" not in page["text"]
    plan = json.loads(example[1])
    plan["board"] = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "dark-narrative"})["board"]["id"]
    scoped.write(scoped.path("inbox/roof.jpg"), jpeg(1280, 720))
    scoped.write(scoped.path("inbox/sky.jpg"), jpeg(1920, 1080))
    out = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
    assert out["ok"] and not out["warnings"], out
    assert not files.run_ids(scoped) and not ws.host.waiting
    assert [leaf["file"] for leaf in out["estimate"]["leaves"]] == ["inbox/roof.jpg", "inbox/sky.jpg"]
    assert out["estimate"]["total_usd"] == 3.20
    windows = [line.split(" ", 1)[0] for line in out["prompts"]["paper"].splitlines()]
    assert windows == ["[0–2s]", "[2–3s]", "[3–5s]", "[5–8s]"]


def test_credential_free_local_preview_cannot_open_a_paid_run(scene, only_keys):
    ws, account, plan = scene
    only_keys({})
    scoped = ws.for_account(account)
    args = {"action": "check", "account": account, "plan": plan}
    preview = tools.call(ws, "plan", {**args, "dry_run": True})
    assert preview["ok"] and preview["estimate"]["total_usd"] == 3.20
    assert preview["machine"]["missing_keys"] == ["OPENCLIPS_API_KEY"]
    assert preview["next"]["who"] == "none"
    assert "OPENCLIPS_API_KEY" in preview["next"]["why"]
    assert "leap" in preview["prompts"] and not files.run_ids(scoped)
    blocked = tools.call(ws, "plan", args)
    assert not blocked["ok"] and not files.run_ids(scoped) and not ws.host.waiting
    assert "OPENCLIPS_API_KEY" in blocked["errors"][0]["fix"]
    assert "Remove this explicit" not in blocked["errors"][0]["fix"]
    plan["items"][0]["seconds"] = 60
    assert not tools.call(ws, "plan", {**args, "dry_run": True})["ok"]


def test_dry_run_never_overwrites_an_existing_run(scene):
    ws, account, plan = scene
    args = {"action": "check", "account": account, "plan": plan}
    saved = tools.call(ws, "plan", args)
    scoped = ws.for_account(account)
    rid = saved["run"]["id"]
    old = files.plan(scoped, rid), files.run(scoped, rid)
    plan["items"][0]["resolution"] = "1080p"
    preview = tools.call(ws, "plan", {**args, "run": rid, "dry_run": True})
    assert preview["ok"] and preview["dry_run"] and preview["files"] == []
    assert preview["next"]["args"]["run"] == rid
    assert preview["estimate"]["total_usd"] == 4.80
    assert (files.plan(scoped, rid), files.run(scoped, rid)) == old
    assert files.run_ids(scoped) == [rid] and not ws.host.waiting


def test_plan_quotes_native_action_with_no_reference_files(scene):
    ws, account, plan = scene
    result = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
    assert result["ok"], result["errors"]
    assert result["estimate"]["total_usd"] == 3.20
    assert result["estimate"]["leaves"] == []
    job = plans.check(ws.for_account(account), plan)["paid"][0]["job"]
    assert job["audio_mode"] == "native"
    assert "Boots hit tiles" in job["prompt"]


def test_nine_tool_auto_aspect_preserves_numeric_canvas_and_exact_text(monkeypatch, registry_scene):
    ws, account, plan = registry_scene
    words = "A paper bird unfolds its wings above the water. Sound of a single bell."
    plan["sizes"] = ["854x480"]
    item = plan["items"][0]
    item.update(shape="16:9", seconds=5, shots=[{"seconds": 5, "seen": words}],
                direction={"prompt": "authored", "aspect": "auto"})
    wire = corekit.Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", ROUTE): {"id": 14},
        ("GET", "/api/workspaces/42/generated_creatives/14/"): {"status": "processing"},
    })
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    assert checked["ok"], checked["errors"]
    assert item["shape"] == "16:9" and checked["prompts"]["leap"] == words
    assert checked["estimate"]["total_usd"] == 0.85 and not checked["estimate"]["leaves"]
    assert "automatic_video_aspect" in str(checked["warnings"])
    assert "unknown_direction" not in str(checked["warnings"])
    assert not wire.sent
    started = tools.call(ws, "generate", {
        "account": account, "run": checked["run"]["id"],
        "approve": {"estimate": checked["estimate"]["digest"], "said": "approve the offline test (yes, do it)"},
    })
    assert started["ok"], started["errors"]
    corekit.work(ws)
    assert [json.loads(call["data"]) for call in wire.sent if call["method"] == "POST"] == [{
        "model": MODEL, "prompt": words,
        "params": {"duration": 5, "resolution": "480p", "aspectRatio": "auto"},
    }]


@pytest.mark.parametrize("change", [
    {"model": "openclips-video"}, {"direction": {"aspect": "16:9"}}, {"frame": "start.png"},
])
def test_automatic_text_aspect_requires_capability_and_no_frames(registry_scene, change):
    ws, account, plan = registry_scene
    scoped = ws.for_account(account)
    scoped.write(scoped.path("start.png"), corekit.png(size=720))
    plan["sizes"] = ["480x480"]
    item = plan["items"][0]
    item.update(shape="1:1", direction={"aspect": "auto"})
    item.update(change)
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
    assert not checked["ok"] and any(e["field"] == "items[0].direction.aspect" for e in checked["errors"])


def test_authored_shots_preserve_prose_music_and_exact_cut_windows(scene):
    ws, account, plan = scene
    item = plan["items"][0]
    item["direction"] = {"prompt": "authored"}
    item["shots"] = [
        {"seconds": 2.1, "seen": "Ink animation. The courier leaps.", "sound": "Strings rise."},
        {"seconds": 1.3, "seen": "A glove catches a line."},
        {"seconds": 2.3, "seen": "The line slices a wave.", "camera": "Pull wide."},
        {"seconds": 2.3, "seen": "The wave parts."},
    ]
    expected = ("[0–2.1s] Ink animation. The courier leaps. Sound: Strings rise.\n"
                "[2.1–3.4s] A glove catches a line.\n"
                "[3.4–5.7s] The line slices a wave. Camera: Pull wide.\n"
                "[5.7–8s] The wave parts.")
    for shots in (item["shots"], [{"seconds": 8, "seen": expected}]):
        item["shots"] = shots
        result = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
        assert result["ok"], result["errors"]
        assert result["prompts"]["leap"] == expected
        assert "unknown_direction" not in str(result["warnings"])
        assert result["estimate"]["total_usd"] == 3.20


def test_authored_direction_is_explicit_and_profile_specific():
    shots = [{"seconds": 3, "seen": "The courier leaps."}]
    intent = {"prompt": "authored"}
    opts = {"direction": intent, "manner_direction": {"camera_motion": "static"}}
    needs = data.model(KLING40)["prompt"]
    assert prompt.clip(shots, [], needs=needs, **opts) == shots[0]["seen"]
    assert "Single continuous take" in prompt.clip(shots, [], needs=needs)
    assert "Single continuous take" in prompt.clip(shots, [], needs=data.model("openclips-kling")["prompt"], **opts)
    assert "Follow me." in prompt.clip(shots, [], needs=needs, says="Follow me.", **opts)


def test_plan_discloses_both_frames_and_preserves_authored_text(scene):
    ws, account, plan = scene
    scoped = ws.for_account(account)
    plan["sizes"] = ["480x480"]
    item = plan["items"][0]
    item.update(shape="1:1", frame="open.png", end_frame="close.png", direction={"prompt": "authored"})
    scoped.write(scoped.path("open.png"), corekit.png(size=300))
    scoped.write(scoped.path("close.png"), corekit.png((20, 120, 120), size=300))

    def check():
        return tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})

    first = check()
    assert first["ok"], first["errors"]
    assert first["prompts"]["leap"] == "The courier jumps across a gap. Sound: Boots hit tiles."
    assert [leaf["file"] for leaf in first["estimate"]["leaves"]] == ["open.png", "close.png"]
    scoped.write(scoped.path("close.png"), corekit.png((90, 60, 60), size=300))
    assert check()["estimate"]["digest"] != first["estimate"]["digest"]
    item["element_refs"] = ["element:22"]
    assert not check()["ok"]
    item.pop("element_refs")
    item.pop("frame")
    assert not check()["ok"]


@pytest.mark.parametrize("field,value", [
    ("audio_mode", "silent"), ("audio_source", "audio.wav"), ("motion_guide", {"source": "motion.mp4"}),
    ("element_refs", ["element:42"]), ("resolution", "720p"), ("shots", [{"seconds": 8, "seen": "x" * 22001}]),
])
def test_plan_rejects_unsupported_modes_before_estimate(registry_scene, field, value):
    ws, account, plan = registry_scene
    scoped = ws.for_account(account)
    if field == "motion_guide":
        scoped.write(scoped.path("motion.mp4"), corekit.mp4())
        scoped.write(scoped.path("first.png"), corekit.png(size=300))
        plan["items"][0].update(shape="1:1", frame="first.png")
        plan["sizes"] = ["480x480"]
    plan["items"][0][field] = value
    out = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
    assert not out["ok"] and "estimate" not in out
    assert any(e["field"] == f"items[0].{field}" and e["class"] == "model" for e in out["errors"]), out["errors"]


@pytest.mark.parametrize("resolution,expected", [
    ("720p", [96, 160, 256, 320, 480, 640, 672, 704, 928, 960]),
    ("1080p", [144, 240, 384, 480, 720, 960, 1008, 1055, 1391, 1439]),
])
def test_explicit_marketplace_model_matches_live_previews(resolution, expected):
    record = data.model(KLING40)
    assert record["proxy"] == "marketplace_proxy" and record["api_id"] == "kling-4.0"
    assert record["makes"]["seconds"] == list(range(3, 31))
    assert record["prompt"] == data.model("openclips-happywan")["prompt"]
    assert data.default_model("clip.make") == "openclips-video"
    assert data.model("openclips-kling")["api_id"] == "kling-3.0"
    for seconds, credits in zip([3, 5, 8, 10, 15, 20, 21, 22, 29, 30], expected, strict=True):
        req = openclips_api.prepare(record, {"prompt": "Night falls.", "seconds": seconds, "resolution": resolution})
        assert req["params"] == {"duration": seconds, "resolution": resolution}
        assert openclips_api.cost(record, req)["credits"] == credits


@pytest.mark.parametrize("roles", [[], ["first_frame"], ["first_frame", "last_frame"]])
def test_nine_tool_marketplace_uses_ordered_keyframe_roles(scene, monkeypatch, roles):
    ws, account, plan = scene
    scoped = ws.for_account(account)
    plan["sizes"] = ["720x720"]
    item = plan["items"][0]
    item.update(model=KLING40, shape="1:1", seconds=5, resolution="720p", direction={"prompt": "authored"},
                shots=[{"seconds": 2, "seen": "A paper bird dives."}, {"seconds": 3, "seen": "It rises."}])
    words = "[0–2s] A paper bird dives.\n[2–5s] It rises."
    uploads, urls = [], []
    for i, role in enumerate(roles):
        path = f"{role}.png"
        scoped.write(scoped.path(path), corekit.png((i, 60, 40), size=300))
        item["frame" if i == 0 else "end_frame"] = path
        urls.append(f"https://test.example/{path}")
        uploads.append({"uploadUrl": f"https://test.example/put/{i}", "publicUrl": urls[-1]})
    wire = corekit.Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", "/api/workspaces/42/generated_creatives/presigned_upload_url/"): uploads,
        ("PUT", "https://test.example/put/"): b"",
        ("POST", MARKET): {"id": 41},
        ("GET", "/api/workspaces/42/generated_creatives/41/"): {"status": "processing"},
    })
    check = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    assert check["ok"], check["errors"]
    assert check["prompts"]["leap"] == words
    assert check["estimate"]["total_usd"] == 2.00
    assert [leaf["file"] for leaf in check["estimate"]["leaves"]] == [f"{role}.png" for role in roles]
    assert not wire.sent
    started = tools.call(ws, "generate", {
        "account": account, "run": check["run"]["id"],
        "approve": {"estimate": check["estimate"]["digest"], "said": "approve the offline test (yes, do it)"},
    })
    assert started["ok"], started["errors"]
    corekit.work(ws)
    assert wire.body(MARKET) == {
        "model": "kling-4.0", "prompt": words,
        "params": {"duration": 5, "resolution": "720p", "aspectRatio": "adaptive" if roles else "1:1",
                   **({"imageRoles": roles} if roles else {})},
        **({"images": urls} if urls else {}),
    }


@pytest.mark.parametrize("changes", [
    {"seconds": 2}, {"seconds": 31}, {"resolution": "480p"}, {"shape": "auto"},
    {"audio": {"file": "voice.wav"}}, {"video": {"file": "motion.mp4"}}, {"element_refs": ["element:1"]},
    {"pictures": [{"file": "ref.png"}]}, {"frame": {"file": "bird.png"}, "prompt": " "},
])
def test_marketplace_route_only_accepts_priced_text_and_keyframe_inputs(changes):
    with pytest.raises(ValueError):
        openclips_api.prepare(data.model(KLING40), {"prompt": "Night falls.", **changes})


def test_registry_refusal_never_purchases_a_marketplace_clip(monkeypatch, registry_scene):
    ws, account, plan = registry_scene
    wire = corekit.Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", ROUTE): (400, {"code": "invalid_input"}),
    })
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    started = tools.call(ws, "generate", {
        "account": account, "run": checked["run"]["id"],
        "approve": {"estimate": checked["estimate"]["digest"], "said": "approve the offline test (yes, do it)"},
    })
    assert started["ok"], started["errors"]
    corekit.work(ws)
    posts = [c for c in wire.sent if c["method"] == "POST"]
    assert len(posts) == 1 and posts[0]["url"].endswith(ROUTE)
    assert json.loads(posts[0]["data"])["model"] == MODEL


def test_marketplace_clip_and_native_audio_reach_the_full_edit(scene, monkeypatch):
    from tests.test_v2_audio_pipeline import TestAudioPipelineE2E

    seen = TestAudioPipelineE2E()._mock_video_and_mixdown(monkeypatch)
    ws, account, plan = scene
    item = plan["items"][0]
    item.update(model=KLING40, seconds=6, resolution="720p", direction={"prompt": "authored"},
                shots=[{"seconds": 6, "seen": "The courier leaps.", "sound": "Loose tiles clatter."}])
    plan["edit"]["visuals"] = [{"item": item["id"], "duration_s": 6}]
    url = "https://test.example/shot.mp4"
    wire = corekit.Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", MARKET): {"id": 41},
        ("GET", "/api/workspaces/42/generated_creatives/41/"): {
            "status": "completed", "videoUrl": url, "creditsUsed": 192,
        },
        ("GET", url): corekit.mp4(6, 720, 1280),
    })
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    assert checked["ok"], checked["errors"]
    assert checked["estimate"]["total_usd"] == 2.40
    scope = {"account": account, "run": checked["run"]["id"]}
    started = tools.call(ws, "generate", {
        **scope, "approve": {"estimate": checked["estimate"]["digest"], "said": "approve the offline test (yes, do it)"},
    })
    assert started["ok"], started["errors"]
    corekit.work(ws)
    recorded = tools.call(ws, "generate", scope)
    assert recorded["ok"] and len(recorded["recorded"]) == 1, recorded
    rendered = tools.call(ws, "render", {**scope, "action": "both"})
    assert rendered["ok"] and rendered["status"] == "ready", rendered
    assert len([c for c in wire.sent if c["method"] == "POST"]) == 1
    tracks = seen["renders"][0]["tl"]["tracks"]
    assert tracks["visuals"][0]["source"].endswith("/raw/leap-r1-a.mp4")
    assert tracks["audio"]["native_audio"]["enabled"] and tracks["audio"]["mix_file"].endswith(".wav")
    assert len(seen["mixes"][0]["kw"]["native_visuals"]) == 1
