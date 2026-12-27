"""Offline tests for exact product refs, branded-prop sheet, and reference & publisher rights."""
from __future__ import annotations

from pathlib import Path

from adapters import host
from core import cast, data, files, tools
from core.workspace import Workspace
from tests import corekit


def _ws(tmp_path: Path) -> Workspace:
    return Workspace(tmp_path / "ws", host.Local(tmp_path / "ws"))


def test_branded_prop_sheet_exists_and_preserves_labels():
    sheet = data.sheet("branded-prop")
    assert sheet is not None
    assert sheet["sheet"] == "branded-prop"
    assert sheet["shape"] == "1:1"
    assert "label" in sheet["bound"].lower()
    assert "printed label" in sheet["body"].lower()


def test_exact_raster_product_photo_binds_to_image_and_video_items(tmp_path):
    ws = _ws(tmp_path)
    acct = tools.call(ws, "account", {"action": "create", "name": "Solis Botanics", "language": "sr"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]

    jar_png = corekit.put(tmp_path / "in", "jar.png", corekit.png((180, 140, 120), size=128))
    kept = tools.call(ws, "cast", {
        "action": "keep",
        "account": acct,
        "board": board,
        "asset": "cream-jar",
        "file": jar_png,
        "name": "Solis Hand Cream Jar",
        "what": "50ml frosted amber glass jar with matte white printed label",
        "rights": "mine",
    })
    assert kept["ok"], kept["errors"]

    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {
                "id": "kf-jar",
                "job": "image",
                "shape": "9:16",
                "pick": True,
                "takes": 2,
                "assets": ["cream-jar"],
                "seen": "The frosted amber jar rests on warm travertine stone beside morning light.",
            },
            {
                "id": "clip-jar",
                "job": "video",
                "shape": "9:16",
                "seconds": 6,
                "resolution": "480p",
                "frame": "kf-jar",
                "assets": ["cream-jar"],
                "shots": [{"seconds": 6, "seen": "Hand lifts the jar gently off the travertine stone."}],
            },
        ],
        "edit": {
            "visuals": [{"id": "v1", "item": "clip-jar", "start": 0.0, "end": 6.0}],
        },
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": plan})
    assert checked["ok"], checked["errors"]
    assert "Solis Hand Cream Jar" in checked["prompts"]["kf-jar"]
    assert "printed label" in checked["prompts"]["kf-jar"].lower()
    # Estimate leaves must include the kept exact raster file!
    kf_row = next(r for r in checked["estimate"]["rows"] if r["item"] == "kf-jar")
    assert any("cream-jar" in str(leaf) for leaf in kf_row["leaves"])


def test_exact_svg_logo_rasterized_for_image_and_legacy_raw_svg_still_refused(tmp_path):
    from core import status

    ws = _ws(tmp_path)
    acct = tools.call(ws, "account", {"action": "create", "name": "Brand SVG", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]
    svg_path = corekit.put(tmp_path / "in", "logo.svg", corekit.LOGO)
    kept = tools.call(ws, "cast", {
        "action": "keep",
        "account": acct,
        "board": board,
        "asset": "logo",
        "file": svg_path,
        "name": "Logo",
        "what": "red bar mark",
        "rights": "mine",
    })
    assert kept["ok"] and kept["asset"]["file"].endswith(".png")

    # `cast keep` rasterizes SVG to PNG so downstream image items can bind it cleanly.
    checked_png = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "bg", "job": "image", "shape": "9:16", "assets": ["logo"], "seen": "Minimal tabletop."},
            {"id": "p1", "job": "panel", "layout": "over-picture", "refs": ["bg"], "assets": ["logo"],
             "words": [{"as": "headline", "text": "Fresh *drop*"}]},
        ],
    }})
    assert checked_png["ok"], checked_png["errors"]

    # Legacy unrasterized `.svg` exact assets on disk are still refused in paid image items.
    scoped = ws.for_account(acct)
    asset_rec = files.asset(scoped, board, "logo")
    legacy_svg = {k: v for k, v in asset_rec.items() if k not in ("svg_file", "svg_sha256")}
    legacy_svg.update({"file": asset_rec["svg_file"], "sha256": asset_rec["svg_sha256"]})
    files.save_asset(scoped, board, legacy_svg)
    board_rec = files.board(scoped, board)
    board_rec["decisions"][-1]["seen"] = status.exact_seen(scoped, board, legacy_svg)
    files.save_board(scoped, board_rec)

    checked = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board,
        "sizes": ["instagram/post-square"],
        "items": [
            {"id": "bg", "job": "image", "shape": "1:1", "assets": ["logo"], "seen": "Minimal tabletop."},
            {"id": "p1", "job": "panel", "layout": "over-picture", "refs": ["bg"], "assets": ["logo"],
             "words": [{"as": "headline", "text": "Fresh *drop*"}]},
        ],
    }})
    assert not checked["ok"]
    assert any(e["field"] == "items[0].assets[0]" and "Remove `logo`" in e["fix"] for e in checked["errors"])


def test_imp_059_cast_keep_reference_rights_allowed_with_unpublished_warning(tmp_path):
    ws = _ws(tmp_path)
    acct = tools.call(ws, "account", {"action": "create", "name": "Pilot Brand", "language": "en"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acct, "pack": "plain"})["board"]["id"]
    pack_png = corekit.put(tmp_path / "in", "pack.png", corekit.png((90, 180, 120), size=128))

    kept = tools.call(ws, "cast", {
        "action": "keep",
        "account": acct,
        "board": board,
        "asset": "pack",
        "file": pack_png,
        "name": "Pilot Pack",
        "what": "green aluminum beverage can",
        "rights": "reference",
    })
    assert kept["ok"], kept["errors"]

    checked = tools.call(ws, "plan", {"action": "check", "account": acct, "plan": {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "bg", "job": "image", "shape": "9:16", "assets": ["pack"], "seen": "Can on chilled stone."},
            {"id": "p1", "job": "panel", "layout": "over-picture", "refs": ["bg"],
             "words": [{"as": "headline", "text": "Cold *pour*"}]},
        ],
    }})
    assert checked["ok"], checked["errors"]
    codes = [w["code"] for w in checked["warnings"] if isinstance(w, dict)]
    assert "reference_rights_unpublished" in codes


def test_imp_088_publisher_consent_recorded_for_third_party_episode_and_never_allows_ai_face_draw(tmp_path):
    ws = _ws(tmp_path)
    acct = tools.call(ws, "account", {"action": "create", "name": "Podcast Brand", "language": "en"})["account"]
    res = tools.call(ws, "cast", {
        "action": "consent",
        "account": acct,
        "person": "guest-tom",
        "name": "Tom Guest",
        "rights": "publisher",
        "source_url": "https://example.com/episodes/42",
        "scope": "short clips from published episode 42",
        "statement": "Published on the brand's official podcast channel with guest release.",
        "adult": True,
        "covers": ["face", "voice"],
    })
    assert res["ok"], res["errors"]
    rec = files.person(ws, "guest-tom")
    assert rec is not None and rec["rights"] == "publisher" and rec["self"] is False
    assert rec["source_url"] == "https://example.com/episodes/42"

    # Publisher rights must require source_url
    bad = tools.call(ws, "cast", {
        "action": "consent",
        "account": acct,
        "person": "guest-no-url",
        "name": "No URL",
        "rights": "publisher",
        "statement": "Missing URL",
        "adult": True,
    })
    assert not bad["ok"] and bad["errors"][0]["field"] == "source_url"

    # Safety invariant: AI drawing a third-party real person via cast.consent() is still refused (`self` is False)
    faults = cast.consent(ws, {"real": True, "person": "guest-tom"})
    assert faults and any("only the user's own face is drawn" in f["rule"] for f in faults)
