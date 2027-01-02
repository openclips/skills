"""OpenClips registry video contracts verified from /models/<slug>/openapi.json."""
from __future__ import annotations

import hashlib
import json

import pytest

from adapters.providers import openclips_api
from core import data, jobs
from tests.corekit import Wire, png

BASE = "https://api.openclips.test"
ROUTE = "/api/workspaces/42/generated_creatives/generate/registry_proxy/"


@pytest.fixture(autouse=True)
def hosted_only(only_keys):
    openclips_api.clear_cache()
    only_keys({"OPENCLIPS_API_KEY": "oc-test", "OPENCLIPS_API_BASE": BASE})
    yield
    openclips_api.clear_cache()


@pytest.mark.parametrize("seconds,credits", [(4, 66), (5, 82), (30, 489)])
def test_native_dialogue_matches_registry_wire_contract(monkeypatch, tmp_path, seconds, credits):
    rec = data.model("openclips-muse-video-2")
    assert rec["provider"] == "openclips_api"
    job = {"prompt": "A presenter explains the pour.", "seconds": seconds, "resolution": "720p",
           "shape": "9:16", "generate_audio": True}
    ask = {"model": rec["name"], "kind": "video", "job": job, "speaks": True}
    assert not jobs.faults(ask)
    req = openclips_api.prepare(rec, job)
    wire = Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", ROUTE + "preview_cost/"): {"tokenCost": credits, "sufficient": True},
        ("POST", ROUTE): {"id": 14},
    })
    assert openclips_api.cost(rec, req)["credits"] == credits
    assert openclips_api.preview_cost(rec, req)["credits"] == credits
    assert openclips_api.submit(rec, req, tmp_path)["creative_id"] == "14"
    bodies = [json.loads(c["data"]) for c in wire.sent if "/registry_proxy/" in c["url"]]
    assert bodies == [{"model": "muse-video-2", "prompt": job["prompt"],
                       "params": {"duration": seconds, "aspectRatio": "9:16", "resolution": "720p"}}] * 2


def test_muse_first_frame_retains_vertical_ratio(monkeypatch, tmp_path):
    pic = png(size=48)
    (tmp_path / "host.png").write_bytes(pic)
    rec = data.model("openclips-muse-video-2")
    req = openclips_api.prepare(rec, {
        "prompt": "The host continues.", "seconds": 26, "shape": "9:16", "resolution": "720p",
        "frame": {"file": "host.png", "sha256": hashlib.sha256(pic).hexdigest()},
    })
    wire = Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", "/api/workspaces/42/generated_creatives/presigned_upload_url/"): {
            "uploadUrl": "https://test.example/put", "publicUrl": "https://test.example/frame.png"},
        ("PUT", "https://test.example/put"): b"",
        ("POST", ROUTE): {"id": 47},
    })
    openclips_api.submit(rec, req, tmp_path)
    body = json.loads(wire.sent[-1]["data"])
    assert body["images"] == ["https://test.example/frame.png"]
    assert body["params"] == {"imageRole": "first-frame", "aspectRatio": "9:16",
                              "resolution": "720p", "duration": 26}


@pytest.mark.parametrize("closes", [False, True])
def test_a_room_opens_on_its_photo_without_a_name_for_the_role(monkeypatch, tmp_path, closes):
    """The service answers 422 to `imageRole: first-frame` on this model: one picture opens the clip by itself."""
    pic = png(size=48)
    (tmp_path / "room.png").write_bytes(pic)
    photo = {"file": "room.png", "sha256": hashlib.sha256(pic).hexdigest()}
    rec = data.model("openclips-p-video-2-pro")
    req = openclips_api.prepare(rec, {"prompt": "The camera moves slowly forward.", "seconds": 5, "shape": "9:16", "resolution": "480p",
                                      "audio_mode": "silent", "frame": photo, **({"end_frame": photo} if closes else {})})
    wire = Wire(monkeypatch, {
        ("GET", "/api/auth/me/"): {"workspaces": [{"id": 42}]},
        ("POST", "/api/workspaces/42/generated_creatives/presigned_upload_url/"): {
            "uploadUrl": "https://test.example/put", "publicUrl": "https://test.example/room.png"},
        ("PUT", "https://test.example/put"): b"",
        ("POST", ROUTE.replace("registry_proxy", "marketplace_proxy")): {"id": 48},
    })
    openclips_api.submit(rec, req, tmp_path)
    body = json.loads(wire.sent[-1]["data"])
    assert body["model"] == "p-video-2-pro" and len(body["images"]) == (2 if closes else 1)
    assert body["params"] == {"duration": 5, "resolution": "480p", "aspectRatio": "9:16", "mode": "cost",
                              **({"imageRole": "first-last"} if closes else {})}


@pytest.mark.parametrize("seconds,resolution", [(3, "720p"), (31, "720p"), (30, "1080p")])
def test_muse_limits_apply_before_spend(seconds, resolution):
    assert jobs.faults({"model": "openclips-muse-video-2", "kind": "video", "job": {
        "seconds": seconds, "shape": "9:16", "resolution": resolution, "prompt": "Hello."}})


@pytest.mark.parametrize("model,rate", [("openclips-avatar-6", 21), ("openclips-avatar-6-turbo", 11)])
def test_presenter_price_tracks_audio_seconds_without_unsupported_params(model, rate):
    rec = data.model(model)
    req = openclips_api.prepare(rec, {"prompt": "Plain speech.", "seconds": 41.2, "shape": "9:16"})
    assert rec["provider"] == "openclips_api" and rec["proxy"] == "registry_proxy"
    assert req["params"] == {"resolution": "1080p"}
    assert req["billable_seconds"] == 42
    assert openclips_api.cost(rec, req)["credits"] == 42 * rate
    assert openclips_api.cost(rec, req, {"credits": 10})["usd"] == 0.125


@pytest.fixture
def classroom(tmp_path, monkeypatch):
    from core import accounts, catalog, files
    from tests import corekit
    from tests.test_realistic_avatar_engine import _approve_cast_asset

    ws = corekit.stage(tmp_path / "ws")
    account = accounts.create(ws, name="Acoustics class", language="en", presenter_mode="virtual_figure")[0]["id"]
    scoped = ws.for_account(account)
    board = catalog.fork_pack(ws, account, "natural-studio-presenter")["board"]
    _approve_cast_asset(scoped, board, "teacher", kind="presenter-portrait", name="Morgan")
    wire = Wire(monkeypatch, {})

    yield ws, scoped, account, board
    assert not wire.sent and not ws.host.waiting and not files.run_ids(scoped)


@pytest.fixture
def episode(classroom):
    from core import tools

    ws, scoped, account, board = classroom

    def check(recording, filename="lesson.wav", **overrides):
        scoped.write(scoped.path(filename), recording)
        item = {"id": "lesson", "job": "presenter", "asset": "teacher", "audio_source": filename, **overrides}
        plan = {"version": 1, "kind": "video", "format": "long-episode", "board": board,
                "sizes": ["youtube/video-1080p"], "items": [item]}
        return tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})

    return check


@pytest.mark.parametrize("resolution,rate", [("1080p", 21), ("2k", 30)])
@pytest.mark.parametrize("duration,billed", [(2, 2), (12.1, 13), (120, 120)])
def test_default_presenter_bills_measured_audio_even_with_inaccurate_hint(episode, resolution, rate, duration, billed):
    from tests.test_realistic_avatar_engine import _wav_bytes

    audio = _wav_bytes(duration)
    result = episode(audio, seconds=10, resolution=resolution)
    assert result["ok"], result["errors"]
    estimate = result["estimate"]
    assert estimate["rows"][0]["model"] == "openclips-avatar-6"
    assert estimate["total_usd"] == round(billed * rate * 0.0125, 4)
    assert any(leaf["sha256"] == hashlib.sha256(audio).hexdigest() for leaf in estimate["leaves"])


@pytest.mark.parametrize("model", ["openclips-avatar-6", "openclips-avatar-6-turbo"])
@pytest.mark.parametrize("duration", [1.999, 120.001])
def test_presenter_cannot_hide_out_of_range_audio_behind_a_duration_hint(episode, model, duration):
    from tests.test_realistic_avatar_engine import _wav_bytes

    result = episode(_wav_bytes(duration), seconds=10, model=model)
    assert not result["ok"] and "estimate" not in result
    error = next(e for e in result["errors"] if e["field"] == "items[0].audio_source")
    assert error["got"] == duration and "2–120 s" in error["fix"]
    assert error["fits"] == [] and "heygen-avatar-6" not in error["fix"]


def test_long_episode_bills_and_binds_each_chapters_own_take(classroom):
    from core import chapters, frames, tools
    from tests.test_realistic_avatar_engine import _wav_bytes

    ws, scoped, account, board = classroom
    items, parts, rows = [], [], {}
    for name, seconds in [("intro", 90), ("experiment", 120), ("recap", 90)]:
        scoped.write(scoped.path(f"{name}.wav"), _wav_bytes(seconds))
        items.append({"id": name, "job": "presenter", "asset": "teacher", "audio_source": f"{name}.wav"})
        parts.append({"id": name, "title": name.title(), "opener": False, "item_ids": [name]})
        rows[name] = {"id": f"{name}-a", "item": name, "job": "presenter", "file": f"raw/{name}.mp4",
                      "seconds": seconds, "fps": 25}

    plan = {"version": 1, "kind": "video", "format": "long-episode", "board": board,
            "sizes": ["youtube/video-1080p"], "items": items, "edit": {"chapters": parts}}
    result = tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})
    assert result["ok"], result["errors"]
    assert result["estimate"]["total_usd"] == 78.75
    assert [r["item"] for r in result["estimate"]["rows"]] == list(rows)

    # A completed-take manifest is enough to compile the edit without a provider or renderer.
    film = chapters.compile_episode(scoped, "r_test5min", plan=plan, manifest_rows=rows,
                                    size_record=frames.size(plan["sizes"][0]))
    assert film["total_duration_s"] == 300
    for chapter in film["chapters"]:
        row = rows[chapter["id"]]
        assert chapter["duration_s"] == row["seconds"]
        assert chapter["timeline"]["presenter"]["source"] == f"runs/r_test5min/{row['file']}"


def test_invalid_presenter_recordings_stop_before_an_estimate(episode):
    from tests.test_realistic_avatar_engine import _wav_bytes

    for blob, name in [(b"not audio", "lesson.wav"), (_wav_bytes(5), "lesson.mp3"),
                       (_wav_bytes(80, rate=96000), "lesson.wav")]:
        result = episode(blob, name, seconds=10)
        assert not result["ok"] and "estimate" not in result
        assert any(e["field"] == "items[0].audio_source" for e in result["errors"])


def test_variable_bitrate_presenter_uses_the_probed_duration(episode, monkeypatch):
    from adapters import audio

    # The first frame's bitrate alone would suggest a recording shorter than two seconds.
    mp3 = b"\xff\xfb\x90\x00" + bytes(16000)
    monkeypatch.setattr(audio, "probe_duration", lambda path: 18.25)
    result = episode(mp3, "lesson.mp3", seconds=3)
    assert result["ok"], result["errors"]
    assert result["estimate"]["total_usd"] == round(19 * 21 * 0.0125, 4)


def test_muse_performance_binds_owned_audio_and_identity(tmp_path):
    import io
    import wave
    from core import plans

    from tests.corekit import stage
    ws = stage(tmp_path / "ws")
    with io.BytesIO() as data_out:
        with wave.open(data_out, "wb") as out:
            out.setparams((1, 2, 48000, 0, "NONE", ""))
            out.writeframes(bytes(48000 * 2 * 5))
        wav = data_out.getvalue()
    ws.write(ws.path("owned.wav"), wav)
    rec = data.model("openclips-muse-video-2")
    item = {"seconds": 27, "audio_source": "owned.wav"}
    ref = plans._performance_audio(ws, rec, item)
    req = openclips_api.prepare(rec, {
        "prompt": "Follow @Audio1.", "seconds": 27, "shape": "9:16", "audio": ref,
        "frame": {"file": "test.png", "sha256": "a" * 64},
    })
    assert req["audio"]["sha256"] == hashlib.sha256(wav).hexdigest()
    assert req["images"][0]["role"] == "reference"
    assert openclips_api.cost(rec, req)["credits"] == 440
    for invalid in ({"seconds": 4}, {"audio_mode": "silent"}, {"audio_source": "../test.wav"},
                    {"audio_source": "/etc/hosts"}, {"audio_source": "unavailable.mp3"}):
        with pytest.raises(ValueError):
            plans._performance_audio(ws, rec, {**item, **invalid})
    with pytest.raises(ValueError):
        plans._performance_audio(ws, data.model("openclips-video"), item)


def test_performance_audio_is_disclosed_and_bound_to_money_gate(tmp_path):
    from core import tools
    from tests import corekit
    from tests.test_provider_key_routing import _wav_bytes

    ws = corekit.stage(tmp_path / "ws")
    account = tools.call(ws, "account", {"action": "create", "name": "Test", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "plain"})["board"]["id"]
    scoped = ws.for_account(account)
    item = {"id": "opening", "job": "video", "model": "openclips-muse-video-2", "seconds": 4,
            "resolution": "720p", "shape": "9:16", "language": "en", "says": "Watch the label.",
            "shots": [{"seconds": 4, "seen": "Host looks at the lens."}], "audio_source": "audio.wav"}
    plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["instagram/reel"],
            "items": [item], "edit": {"audio": {"native_audio": {"enabled": True}}}}

    def check():
        return tools.call(ws, "plan", {"action": "check", "account": account, "plan": plan, "dry_run": True})

    assert not check()["ok"]
    scoped.write(scoped.path("audio.wav"), _wav_bytes(3))
    first = check()
    assert first["ok"], first["errors"]
    assert first["estimate"]["leaves"][0]["file"] == "audio.wav"
    scoped.write(scoped.path("audio.wav"), _wav_bytes(3, freq=620))
    assert first["estimate"]["digest"] != check()["estimate"]["digest"]
    item["model"] = "openclips-video"
    assert not check()["ok"]
