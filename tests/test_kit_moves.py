"""Check the local Kit example through the public tool surface."""
import io
import json
import wave

import pytest

from core import files, tools
from examples import kit_moves
from tests import corekit


@pytest.mark.parametrize("fps", [30, 60])
def test_lesson_and_standalone_export_share_the_same_shop_scene(tmp_path, only_keys, monkeypatch, fps):
    only_keys({})
    plans = []
    call = tools.call

    def inspect_plan(ws, tool, args):
        if tool == "plan" and args["action"] == "check":
            plans.append(args["plan"])
        return call(ws, tool, args)

    monkeypatch.setattr(tools, "call", inspect_plan)
    artwork, scores = [], []
    for short in (False, True):
        ws = corekit.stage(tmp_path / ("ad" if short else "lesson"))
        report = kit_moves.render_sample(ws, check_only=True, ad_only=short, fps=fps)
        assert report["estimate_usd"] == 0 and report["uploads"] == []
        scoped = ws.for_account(report["account"])
        assert not files.run_ids(scoped) and not ws.host.waiting
        artwork.append(scoped.read_text(scoped.path("scenes", "ad.html")))
        with wave.open(io.BytesIO(scoped.path("scenes", "score.wav").read_bytes())) as score:
            assert score.getframerate() == 48_000
            scores.append(score.readframes(score.getnframes()))
        if not short:
            for section in ("opener", "finish"):
                scene = scoped.read_text(scoped.path("scenes", section + ".html"))
                assert f'fill="url(#{section}-tile)"' in scene
                assert "OpenClips Skills" in scene
            assert "Ruby's Corner" in scene and "Lark Bakery" in scene
            with pytest.raises(ValueError, match="empty Workspace"):
                kit_moves.render_sample(ws, check_only=True)
    assert artwork[0] == artwork[1] and "Lark Bakery" in artwork[0]
    assert "OpenClips Skills" not in artwork[1] and "github.com" not in artwork[1]
    assert "Ruby's Corner" not in artwork[1]
    assert len(scores[0]) == 22 * 96_000 and len(scores[1]) == 8 * 96_000
    assert scores[1] == scores[0][8 * 96_000:16 * 96_000]
    assert [p["edit"]["fps"] for p in plans] == [fps, fps]
    assert [b["id"] for b in plans[0]["edit"]["beats"]] == ["opener", "ad", "finish"]
    assert [(b["id"], b["start"], b["end"]) for b in plans[1]["edit"]["beats"]] == [("ad", 0, 8)]
    assert all(0 <= cue["at"] < 8 for cue in plans[1]["edit"]["audio"]["sfx"])


def test_bad_bakery_rate_stops_before_creating_an_account(tmp_path, only_keys):
    only_keys({})
    ws = corekit.stage(tmp_path / "preview")
    with pytest.raises(ValueError, match="30 or 60"):
        kit_moves.render_sample(ws, fps=0)
    assert tools.call(ws, "context", {})["accounts"] == []


def test_custom_offer_changes_the_lesson_and_ad_as_data(tmp_path, only_keys):
    only_keys({})
    ws = corekit.stage(tmp_path / "studio")
    offer = {"shop": "Ruby's Corner", "product": "donuts", "count": 4, "deal": "$6 for all four",
             "time": "4:15 PM", "deadline": "4:30 PM", "draft": "An example </script> line"}
    path = tmp_path / "offer.json"
    path.write_text(json.dumps(offer))
    result = kit_moves.render_sample(ws, check_only=True, offer_path=path)
    scoped = ws.for_account(result["account"])
    for section in ("opener", "ad", "finish"):
        source = scoped.read_text(scoped.path("scenes", section + ".html"))
        assert "Ruby's Corner" in source and "donuts" in source and "$6 for all four" in source
        assert '"minutes": 15' in source and "Lark Bakery" not in source
        assert "An example </script>" not in source
        if section == "finish":
            assert "second=null" in source


@pytest.mark.parametrize("field, invalid", [
    ("count", 0), ("count", 7), ("count", True), ("deadline", "3:00 PM"),
    ("deal", ""), ("shop", "secret\nsecond line"), ("draft", "x" * 45),
])
def test_rejects_inconsistent_or_unreadable_offers(tmp_path, field, invalid):
    offer = json.loads((kit_moves.FOLDER / "offer.json").read_text())
    offer[field] = invalid
    path = tmp_path / "broken.json"
    path.write_text(json.dumps(offer))
    with pytest.raises(ValueError):
        kit_moves.read_offer(path)


@pytest.mark.parametrize("field, value, dry_run", [
    ("rows", [{"usd": 1}], True),
    ("leaves", [{"file": "private.png"}], True),
    ("total_usd", 1, True),
    ("to_pay_usd", 1, False),
])
def test_kit_moves_checks_both_estimates(tmp_path, only_keys, monkeypatch, field, value, dry_run):
    only_keys({})
    ws = corekit.stage(tmp_path / "fresh")
    call = tools.call
    seen = []

    def changed_estimate(workspace, tool, args):
        seen.append(tool)
        result = call(workspace, tool, args)
        if tool == "plan" and args["action"] == "check" and args["dry_run"] is dry_run:
            result["estimate"][field] = value
        return result

    monkeypatch.setattr(tools, "call", changed_estimate)
    with pytest.raises(RuntimeError, match="no uploads"):
        kit_moves.render_sample(ws)
    assert seen == ["context", "account", "style"] + ["plan"] * (2 if dry_run else 3)
    assert not ws.host.waiting


@pytest.mark.parametrize("change", ["mode", "items"])
def test_kit_moves_requires_local_graphics(tmp_path, only_keys, monkeypatch, change):
    only_keys({})
    ws = corekit.stage(tmp_path / "fresh")
    call = tools.call

    def changed_route(workspace, tool, args):
        result = call(workspace, tool, args)
        if tool == "plan" and args["action"] == "route":
            if change == "mode":
                result["mode"] = "performance"
            else:
                result["plan"]["items"].append({"id": "new", "job": "video"})
        return result

    monkeypatch.setattr(tools, "call", changed_route)
    with pytest.raises(RuntimeError, match="no generated items"):
        kit_moves.render_sample(ws)
    assert not ws.host.waiting


@pytest.mark.parametrize("product, art", [
    ("Croissant", "crescent"), ("croissants", "crescent"),
    ("Donut", "ring"), ("doughnuts", "ring"),
    ("croissant boxes", "bag"), ("donut stickers", "bag"), ("bagels", "bag"),
])
def test_only_the_named_pastries_get_illustrated(tmp_path, product, art):
    offer = json.loads((kit_moves.FOLDER / "offer.json").read_text())
    path = tmp_path / "offer.json"
    path.write_text(json.dumps({**offer, "product": product}))
    assert kit_moves.read_offer(path)["art"] == art


@pytest.mark.parametrize("product, count, time, deadline, minutes", [
    ("doughnuts", 1, "11:59 AM", "12:00 PM", 1),
    ("Tea & biscuits", 6, "12:15 PM", "1:54 PM", 99),
])
def test_custom_export_keeps_scene_and_sounds_but_omits_the_draft(tmp_path, product, count, time, deadline, minutes,
                                                                monkeypatch):
    offer = {"shop": "Ray's </script> Café", "product": product, "count": count, "deal": "/* second */",
             "time": time, "deadline": deadline, "draft": "A private draft"}
    path = tmp_path / "inputs.json"
    path.write_text(json.dumps(offer))
    data = kit_moves.read_offer(path)
    assert data["minutes"] == minutes
    monkeypatch.setattr(kit_moves, "_score", lambda *args: b"audio checked separately")
    lesson, ad = [corekit.stage(tmp_path / name) for name in ("lesson", "ad")]
    full = kit_moves.prepare(lesson, data, False)
    short = kit_moves.prepare(ad, data, True)
    source = ad.read_text(ad.path("scenes", "ad.html"))
    assert source == lesson.read_text(lesson.path("scenes", "ad.html"))
    assert "A private draft" not in source and source.count("</script>") == 1
    assert "/* second */" not in source and "Lark Bakery" not in source and "Ruby's Corner" not in source
    assert product in source and '"count": ' + str(count) in source
    for beat in full["edit"]["beats"]:
        markup = lesson.read_text(lesson.path(beat["scene"]))
        assert f'data-composition-id="{beat["id"]}"' in markup
        assert f'data-duration="{beat["end"] - beat["start"]}"' in markup
        assert "window.__timelines[id]=tl" in markup
        assert all(f"/* {name} */" not in markup for name in ("art", "shop", "ticket", "offer"))
    assert short["edit"]["audio"]["sfx"] == [
        {**cue, "at": round(cue["at"] - 8, 4)}
        for cue in full["edit"]["audio"]["sfx"] if 8 <= cue["at"] < 16
    ]
    assert all(cue["at"] + cue["max_duration_s"] <= 8 for cue in short["edit"]["audio"]["sfx"])


def test_slow_render_waits_for_the_existing_run_and_verification(tmp_path, only_keys, monkeypatch):
    only_keys({})
    workspace = corekit.stage(tmp_path / "new")
    original = tools.call
    requests = []

    def wait_for_worker(ws, tool, args):
        if tool != "render":
            return original(ws, tool, args)
        requests.append(args)
        if len(requests) < 3:
            return {"ok": True, "drawing": True, "next": {"tool": "render", "args": args}}
        assert len(requests) == 3
        ws.write(ws.path("finished.mp4"), corekit.mp4(22, 1080, 1920))
        return {"ok": True, "status": "ready", "workspace_outputs": ["finished.mp4"]}

    monkeypatch.setattr(tools, "call", wait_for_worker)
    monkeypatch.setattr(kit_moves, "_score", lambda *args: b"audio checked separately")
    result = kit_moves.render_sample(workspace)
    assert result["verified"] and result["video"].endswith("finished.mp4")
    assert requests[0] == requests[1] == requests[2]
    assert requests[0]["action"] == "both" and requests[0]["engine"] == "hyperframes"
    assert files.run_ids(workspace.for_account(result["account"])) == [requests[0]["run"]]
