"""HappyWan through the nine-tool contract. All network calls use offline fixtures."""
from __future__ import annotations

import json

import pytest

from adapters.providers import openclips_api
from core import data, files, tools
from tests import corekit
from tests.test_core_clip import jpeg

BASE = "openclips-happywan"
PRIME = "openclips-happywan-prime"
ROUTE = "/api/workspaces/42/generated_creatives/generate/registry_proxy/"


@pytest.fixture(autouse=True)
def hosted_only(only_keys):
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-inert", "OPENCLIPS_API_BASE": "https://api.openclips.test"})
    yield
    openclips_api.clear_cache()


@pytest.mark.parametrize("name,resolution,previews", [
    (BASE, "480p", {2: 21, 5: 51, 8: 82, 11: 112, 45: 459}),
    (BASE, "720p", {2: 41, 5: 102, 8: 163, 45: 917}),
    (BASE, "1080p", {2: 82, 5: 204, 8: 326, 29: 1182, 45: 1833}),
    (PRIME, "480p", {2: 28, 5: 70, 13: 181, 45: 624}),
    (PRIME, "720p", {2: 58, 5: 143, 45: 1283}),
    (PRIME, "1080p", {2: 115, 5: 286, 45: 2566}),
])
def test_static_rates_match_registry_cost_previews(name, resolution, previews):
    rec = data.model(name)
    assert rec["makes"]["seconds"] == list(range(2, 46))
    assert rec["provider"] == "openclips_api" and rec["proxy"] == "registry_proxy"
    for seconds, credits in previews.items():
        req = openclips_api.prepare(rec, {"prompt": "Sunrise.", "resolution": resolution, "seconds": seconds})
        assert req["params"] == {"resolution": resolution.upper(), "duration": seconds,
                                 "aspectRatio": "adaptive", "audio": True}
        estimate = openclips_api.cost(rec, req)
        assert estimate["credits"] == credits and estimate["usd"] == round(credits * 0.0125, 4)
        assert openclips_api.cost(rec, req, {"credits": 10})["usd"] == 0.125


@pytest.fixture
def video(tmp_path):
    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Studio", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "ink-and-impact"})["board"]["id"]
    item = {"id": "flight", "job": "video", "model": BASE, "seconds": 5, "shape": "16:9",
            "resolution": "720p", "audio_mode": "native", "direction": {"prompt": "authored"},
            "shots": [{"seconds": 2, "seen": "A single folded paper bird lifts off the roof."},
                      {"seconds": 3, "seen": "Follow it into the sun.", "sound": "Paper rustles."}]}
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["1280x720"],
            "items": [item], "edit": {"audio": {"native_audio": {"enabled": True}}}}
    return ws, account, plan


@pytest.mark.parametrize("name,credits", [(BASE, 102), (PRIME, 143)])
@pytest.mark.parametrize("role,audio", [(None, True), (None, False), ("first-frame", True), ("first-last", True)])
def test_paid_dispatch_only_after_the_named_estimate(video, monkeypatch, name, credits, role, audio):
    ws, account, plan = video
    item = plan["items"][0]
    item.update(model=name, audio_mode="native" if audio else "silent")
    if not audio:
        item["shots"][-1].pop("sound")
    scoped = ws.for_account(account)
    uploads, urls, names = [], [], []
    fields = ["frame", "end_frame"] if role == "first-last" else ["frame"] if role else []
    for i, field in enumerate(fields):
        path = f"inbox/{field}.jpg"
        item[field] = path
        scoped.write(scoped.path(path), jpeg(1280 if i == 0 else 1920, 720 if i == 0 else 1080))
        names.append(path)
        urls.append(f"https://test.example/{field}.jpg")
        uploads.append({"uploadUrl": f"https://test.example/put/{i}", "publicUrl": urls[-1]})
    wire = corekit.Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", "/api/workspaces/42/generated_creatives/presigned_upload_url/"): uploads,
        ("PUT", "https://test.example/put/"): b"",
        ("POST", ROUTE): {"id": 31},
        ("GET", "/api/workspaces/42/generated_creatives/31/"): {"status": "processing"},
    })
    checked = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan})
    assert checked["ok"], checked["errors"]
    assert ("untested_generation" in str(checked["warnings"])) == (name == PRIME)
    estimate = checked["estimate"]
    assert estimate["total_usd"] == round(credits * 0.0125, 4)
    assert [leaf["file"] for leaf in estimate["leaves"]] == names
    assert estimate["rows"][0]["model"] == name and not wire.sent
    text = checked["prompts"]["flight"]
    if audio:
        assert text == ("[0–2s] A single folded paper bird lifts off the roof.\n"
                        "[2–5s] Follow it into the sun. Sound: Paper rustles.")
    scope = {"account": account, "run": checked["run"]["id"]}
    started = tools.call(ws, "generate", {**scope, "approve": {"estimate": estimate["digest"], "said": "yes"}})
    assert started["ok"] and len(started["started"]) == 1, started["errors"]
    corekit.work(ws)
    assert [json.loads(row["data"]) for row in wire.sent if row["url"].endswith(ROUTE)] == [{
        "model": name.removeprefix("openclips-"), "prompt": text,
        "params": {"duration": 5, "resolution": "720P", "audio": audio,
                   "aspectRatio": "adaptive" if role else "16:9", **({"imageRole": role} if role else {})},
        **({"images": urls} if urls else {}),
    }]
    assert not any("/marketplace_proxy/" in row["url"] for row in wire.sent)


@pytest.mark.parametrize("name,credits", [(BASE, 102), (PRIME, 143)])
def test_both_registry_endpoints_use_the_same_explicit_model(name, credits, monkeypatch, tmp_path):
    rec = data.model(name)
    req = openclips_api.prepare(rec, {"prompt": "Wind stirs the grass."})
    wire = corekit.Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", ROUTE + "preview_cost/"): {"tokenCost": credits, "sufficient": True},
        ("POST", ROUTE): {"id": 123},
    })
    assert openclips_api.preview_cost(rec, req)["credits"] == credits
    assert openclips_api.submit(rec, req, tmp_path)["creative_id"] == "123"
    assert [json.loads(row["data"]) for row in wire.sent if ROUTE in row["url"]] == [{
        "model": name.removeprefix("openclips-"), "prompt": req["prompt"],
        "params": {"resolution": "720P", "duration": 5, "aspectRatio": "adaptive", "audio": True},
    }] * 2
    assert data.default_model("clip.make") == "openclips-video"


def test_documented_example_is_checkable_in_the_cli_and_mcp(video, capsys):
    from core import cli, guide
    from tests.test_core_interfaces import over_mcp

    ws, account, plan = video
    section = (corekit.ROOT / "docs/models.md").read_text().split("### Choose HappyWan", 1)[1]
    example = json.loads(guide.EXAMPLE.search(section)[1])
    assert example == plan["items"][0]
    status = cli.main(["--workspace", str(ws.root), "plan", "--action", "check", "--account", account,
                       "--plan", json.dumps(plan), "--dry-run"])
    checked = json.loads(capsys.readouterr().out)
    assert status == 0 and checked["estimate"]["total_usd"] == 1.275
    mcp, failed = over_mcp(ws.root, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
    assert not failed and json.loads(mcp) == checked
    assert not files.run_ids(ws.for_account(account)) and not ws.host.waiting


@pytest.mark.parametrize("name", [BASE, PRIME])
def test_unsupported_inputs_are_refused_before_upload(video, name, monkeypatch):
    ws, account, plan = video
    scoped = ws.for_account(account)
    scoped.write(scoped.path("inbox/roof.jpg"), jpeg(1280, 720))
    scoped.write(scoped.path("motion.mp4"), corekit.mp4())
    wire = corekit.Wire(monkeypatch, {})
    item = {**plan["items"][0], "model": name}
    for bad in (
        {"audio_source": "speech.wav"}, {"element_refs": ["element:42"]},
        {"frame": "inbox/roof.jpg", "element_refs": ["avatar:2"]},
        {"frame": "inbox/roof.jpg", "motion_guide": {"source": "motion.mp4"}},
        {"end_frame": "inbox/roof.jpg"}, {"shots": [{"seconds": 5, "seen": "x" * 25001}]},
        {"resolution": "4k"}, {"model": name + "-extend"}, {"model": name + "-edit"},
    ):
        out = tools.call(ws, "plan", {"action": "check", "account": account,
                                     "plan": {**plan, "items": [{**item, **bad}]}})
        assert not out["ok"] and out["errors"] and "estimate" not in out, out
    assert not files.run_ids(scoped) and not wire.sent and not ws.host.waiting


@pytest.mark.parametrize("name", [BASE, PRIME])
def test_prepared_video_enforces_limits_and_does_not_upload_references(name):
    rec = data.model(name)
    frame = {"file": "first.png", "sha256": "a" * 64}
    req = openclips_api.prepare(rec, {"frame": frame})
    assert req["images"] == [{**frame, "role": "first_frame"}]
    for shape in ("16:9", "9:16", "1:1", "4:3", "3:4", "21:9"):
        req = openclips_api.prepare(rec, {"prompt": "x" * 25000, "shape": shape, "audio_mode": "silent"})
        assert req["params"]["aspectRatio"] == shape and req["params"]["audio"] is False
    for bad in ({"prompt": " "}, {"prompt": "x" * 25001}, {"seconds": 1}, {"seconds": 46},
                {"seconds": 5.5}, {"shape": "4:5"}, {"resolution": "2k"}, {"pictures": [frame]},
                {"frame": frame, "pictures": [frame]}, {"last_frame": frame}, {"audio": {"file": "a.wav"}},
                {"video": {"file": "v.mp4"}}, {"element_refs": ["element:50"]}):
        with pytest.raises(ValueError):
            openclips_api.prepare(rec, {"prompt": "Surf.", **bad})
