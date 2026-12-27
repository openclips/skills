"""One-shot comparisons use the same list rates as dry-run video Estimates."""
import pytest

from core import data, files, tools
from tests import corekit
from tests.test_core_clip import jpeg

BASE = "openclips-happywan"
PRIME = "openclips-happywan-prime"
KLING = "openclips-kling-4.0"
PREVIEW = "openclips-kling-4.5-preview"


@pytest.fixture
def ws(tmp_path, only_keys):
    only_keys({})
    return corekit.stage(tmp_path / "ws")


def route(ws, **draft):
    return tools.call(ws, "plan", {"action": "route", "plan": {"mode": "animation", **draft}})


def test_compare_keyless_without_board_or_run(ws):
    result = route(ws, seconds=8, resolution="720p")
    assert result["ok"] and result["plan"] is None and result["next"]["who"] == "none"
    assert not result["files"] and "estimate" not in result and not ws.host.waiting
    assert "No live" in result["why"] and "switch models automatically" in result["why"]
    rows = {row["model"]: row for row in result["options"]}
    assert {name: r["credits"] for name, r in rows.items()} == {BASE: 163, KLING: 256}
    assert rows[BASE]["display"] == "$2.04" and rows[KLING]["display"] == "$3.20"
    assert all("generated" in row["runtime"] for row in rows.values())
    assert all(not row["configured"] and row["basis"] == "list" and row["price_read"] == "2026-12-20"
               for row in rows.values())
    assert not list(ws.root.rglob("*.json"))


@pytest.mark.parametrize("seconds,resolution,credits", [
    (8, "480p", {BASE: 82}),
    (8, "720p", {BASE: 163, KLING: 256}),
    (8, "1080p", {BASE: 326, KLING: 384}),
    (24, "720p", {BASE: 489, KLING: 768}),
    (24, "1080p", {BASE: 978, KLING: 1151}),
])
@pytest.mark.parametrize("pair", [False, True])
def test_one_shot_matches_actual_plan_check(ws, seconds, resolution, credits, pair):
    account = tools.call(ws, "account", {"action": "create", "name": "Studio", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "ink-and-impact"})["board"]["id"]
    scoped = ws.for_account(account)
    fields = {"seconds": seconds, "resolution": resolution, "shape": "16:9", "audio_mode": "native"}
    frames = {"frame": "inbox/roof.jpg", "end_frame": "inbox/sky.jpg"} if pair else {}
    # No frame files exist during the comparison.
    result = tools.call(ws, "plan", {"action": "route", "board": board, "account": account,
                                     "plan": {"mode": "animation", **fields, **frames}})
    assert result["ok"] and result["plan"] is None and not result["files"]
    assert {r["model"]: r["credits"] for r in result["options"]} == credits
    for file, size in zip(frames.values(), [(1280, 720), (1920, 1080)]):
        scoped.write(scoped.path(file), jpeg(*size))
    for row in result["options"]:
        item = {"id": "flight", "job": "video", "model": row["model"], **fields, **frames,
                "direction": {"prompt": "authored"},
                "shots": [{"seconds": seconds, "seen": "A folded paper bird flies off the roof."}]}
        plan = {"version": 1, "kind": "video", "format": "short-edit", "board": board, "sizes": ["1280x720"],
                "items": [item], "edit": {"audio": {"native_audio": {"enabled": True}}}}
        checked = tools.call(ws, "plan", {"action": "check", "plan": plan, "dry_run": True, "account": account})
        assert checked["ok"], checked["errors"]
        estimate = checked["estimate"]
        assert row["video_only_usd"] == estimate["total_usd"] == estimate["rows"][0]["usd"]
        assert row["price_read"] == estimate["rows"][0]["price_read"]
        assert row["seconds"] == [seconds] and row["resolution"] == resolution
        assert [leaf["file"] for leaf in estimate["leaves"]] == list(frames.values())
    assert not files.run_ids(scoped) and not ws.host.waiting


def test_missing_settings_stills_or_unsupported_requests_offer_no_paid_choices(ws):
    assert route(ws)["needs"] == ["seconds", "resolution"]
    assert route(ws, seconds=8)["options"] == []
    for draft in ({"seconds": True}, {"seconds": 2.5}, {"kind": "static"}, {"format": "social-post"},
                  {"shape": "auto"}, {"audio_source": "voice.wav"}, {"end_frame": "sky.jpg"}, {"frame": []},
                  {"items": [{"id": "existing", "job": "image"}]}):
        out = route(ws, **{"seconds": 8, "resolution": "720p", **draft})
        assert not out["ok"] and not out.get("options")
    for draft in ({"seconds": 46}, {"resolution": "4k"}, {"model": PREVIEW}, {"shape": "4:5"}):
        out = route(ws, **{"seconds": 8, "resolution": "720p", **draft})
        assert not out["options"] and out["next"]["who"] == "none"


def test_no_splitting_silent_generation_or_model_substitution(ws):
    def models(seconds, quality, **draft):
        return {r["model"] for r in route(ws, seconds=seconds, resolution=quality, **draft)["options"]}
    assert models(2, "1080p") == models(31, "720p") == models(8, "1080p", audio_mode="silent") == {BASE}
    assert models(45, "480p") == models(24, "1080p", shape="3:4") == {BASE}
    for resolution in ("480p", "720p", "1080p"):
        assert not models(8, resolution, model=PREVIEW)
    assert models(24, "1080p", model=KLING) == {KLING}


@pytest.mark.parametrize("resolution,credits", [("480p", 111), ("720p", 229), ("1080p", 457)])
def test_untested_generation_requires_an_explicit_request(ws, resolution, credits):
    assert PRIME not in data.registry()["short_video_routes"]["animation"]
    assert data.model(PRIME)["generation_status"] == "untested"
    assert PRIME not in data.models("video")
    result = route(ws, seconds=8, resolution=resolution, model=PRIME)
    assert result["ok"] and result["plan"] is None and not result["files"]
    assert [(r["model"], r["credits"]) for r in result["options"]] == [(PRIME, credits)]
    assert "untested" in result["options"][0]["runtime"].lower()
    assert not ws.host.waiting


def test_unverified_model_cannot_reenter_comparison_by_mistake(ws, monkeypatch):
    registry = data.registry()
    registry["models"][KLING]["generation_status"] = "untested"
    monkeypatch.setattr(data, "registry", lambda: registry)
    assert [row["model"] for row in route(ws, seconds=8, resolution="720p")["options"]] == [BASE]


def test_local_signals_take_priority(ws):
    account = tools.call(ws, "account", {"action": "create", "name": "Studio", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": account, "pack": "faceless-story"})["board"]["id"]
    for draft in ({"board": board}, {"route": "kit"}, {"faceless": True},
                  {"brief": {"clone_mode": "motion_graphics_clone"}}, {"edit": {"visuals": [{"source": "pic.jpg"}]}}):
        out = tools.call(ws, "plan", {"action": "route", "account": account,
                                      "plan": {"mode": "animation", "seconds": 8, "resolution": "720p", **draft}})
        assert out["ok"] and out["mode"] == "local" and out["video_only_usd"] == 0 and not out.get("options")
    assert not files.run_ids(ws.for_account(account)) and not ws.host.waiting


def test_missing_or_unpriced_models_do_not_inherit_a_rate(ws, monkeypatch):
    registry = data.registry()
    del registry["models"][PRIME]
    registry["short_video_routes"]["animation"]["missing"] = "Missing record"
    registry["short_video_routes"]["animation"]["openclips-image"] = "Wrong capability"
    del registry["models"][KLING]["credits_per_second"]["720p"]
    registry["models"][BASE]["credits_per_second"]["720p"] = 1.23
    monkeypatch.setattr(data, "registry", lambda: registry)
    result = route(ws, seconds=8, resolution="720p")
    assert [(r["model"], r["credits"]) for r in result["options"]] == [(BASE, 10)]
    assert result["unpriced"] == [KLING]
    assert not route(ws, seconds=8, resolution="480p", model=PRIME)["options"]


def test_private_endpoint_does_not_inherit_public_price_or_test_result(ws, monkeypatch):
    monkeypatch.setattr(data, "own_id", lambda name: "private-id" if name == BASE else None)
    result = route(ws, seconds=8, resolution="720p", model=BASE)
    assert result["options"] == [] and result["unpriced"] == [BASE]
    assert "private-id" not in str(result)
