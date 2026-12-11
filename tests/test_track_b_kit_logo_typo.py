"""Offline unit and integration tests for Track B (#113):
- SVG logo rasterizer in `cast keep` (`adapters/pictures.py`, `core/board_ops.py`, `core/files.py`)
- Script-aware `carry` italic font (`kit/static/page.html`, `core/outputs.py`, `core/draw.py`)
- Subject-aware `thumbnail-hero` shade width (`kit/static/layouts/thumbnail-hero.html`, `core/outputs.py`, `core/draw.py`)
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import cv2
import numpy as np
import pytest

import validate
from adapters import face, pictures, renderer
from core import data, files, frames, media, outputs, timeline, tools
from tests import corekit
from tests.corekit import ROOT


CIRCLE_LOGO_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100">'
    b'<circle cx="150" cy="50" r="36" fill="#2f62f5"/>'
    b"</svg>"
)


def _make_static_shop(tmp_path: Path, monkeypatch):
    easel = corekit.easel(monkeypatch, tmp_path / "registry", corekit.SHAPES)
    press = corekit.press(monkeypatch)
    ws = corekit.stage(tmp_path / "ws")
    board = tools.call(ws, "style", {"action": "new", "name": "Track B Studio"})["board"]["id"]
    return ws, board, easel, press


# --- SVG Logo Rasterizer in `cast keep` ---------------------------------------------------


def test_cast_keep_svg_rasterizes_transparent_png_and_preserves_original_svg(tmp_path, monkeypatch):
    ws, board, easel, _ = _make_static_shop(tmp_path, monkeypatch)
    svg_path = corekit.put(tmp_path / "in", "brand-mark.svg", CIRCLE_LOGO_SVG)

    kept = tools.call(ws, "cast", {
        "action": "keep",
        "board": board,
        "asset": "logo",
        "file": svg_path,
        "name": "OpenClips Mark",
        "what": "cobalt circle emblem",
        "rights": "mine",
    })
    assert kept["ok"], kept["errors"]
    assert kept["asset"]["file"].endswith(".png")

    asset_rec = files.asset(ws, board, "logo")
    assert asset_rec is not None
    png_path = files.exact_file(ws, board, asset_rec)
    svg_kept_path = files.exact_svg_file(ws, board, asset_rec)
    assert png_path.is_file() and png_path.suffix == ".png"
    assert svg_kept_path is not None and svg_kept_path.is_file() and svg_kept_path.suffix == ".svg"
    assert svg_kept_path.read_bytes() == CIRCLE_LOGO_SVG
    assert asset_rec["svg_sha256"] == hashlib.sha256(CIRCLE_LOGO_SVG).hexdigest()

    png_bytes = png_path.read_bytes()
    assert media.whole(png_bytes) == "PNG"
    assert media.size(png_bytes) == (1536, 512)
    decoded = cv2.imdecode(np.frombuffer(png_bytes, np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded is not None and decoded.shape == (512, 1536, 4)
    assert int(decoded[0, 0, 3]) == 0, "outer corner remains transparent"
    assert int(decoded[256, 768, 3]) == 255, "center mark is opaque"

    # Idempotent repeat with identical SVG bytes; distinct SVG under same id is refused.
    again = tools.call(ws, "cast", {
        "action": "keep",
        "board": board,
        "asset": "logo",
        "file": svg_path,
        "name": "OpenClips Mark",
        "what": "cobalt circle emblem",
        "rights": "mine",
    })
    assert again["ok"] and again["files"] == [] and "kept already" in again["did"]

    other_svg = corekit.put(tmp_path / "in", "other.svg", CIRCLE_LOGO_SVG.replace(b"#2f62f5", b"#ff5500"))
    replaced = tools.call(ws, "cast", {
        "action": "keep",
        "board": board,
        "asset": "logo",
        "file": other_svg,
        "name": "Other",
        "what": "orange circle",
        "rights": "mine",
    })
    assert not replaced["ok"] and "never replaced" in replaced["errors"][0]["rule"]

    # Downstream video end-card (`logo_asset`) receives the exact rasterized `.png`.
    video_plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "clip-1", "job": "video", "shape": "16:9", "seconds": 5, "resolution": "480p",
             "shots": [{"seconds": 5, "seen": "Clean dark desk."}]},
        ],
        "end_card": {
            "sheet": True,
            "logo_asset": "logo",
            "headline": "Ship faster",
            "cta": "Try now",
            "url": "openclips.ai",
        },
    }
    tl = timeline.compile_timeline(
        ws,
        "r_00000001",
        plan=video_plan,
        manifest_rows={},
        size_record=frames.size("instagram/reel"),
    )
    assert tl["tracks"]["end_card"]["logo_file"].endswith(".png")
    assert ws.path(tl["tracks"]["end_card"]["logo_file"]) == png_path


def test_cast_keep_svg_uses_renderer_stills_when_mocked_and_refuses_live_text(tmp_path, monkeypatch):
    ws, board, _, _ = _make_static_shop(tmp_path, monkeypatch)
    seen_comps: list[dict] = []

    def fake_stills(comp: Path, at: list[float], out: Path) -> dict:
        html_text = (comp / "index.html").read_text(encoding="utf-8")
        seen_comps.append({
            "at": list(at),
            "html": html_text,
            "svg": (comp / "logo.svg").read_bytes(),
        })
        out.mkdir(parents=True, exist_ok=True)
        rgba = np.zeros((512, 1024, 4), dtype=np.uint8)
        rgba[100:412, 200:824] = (80, 120, 240, 255)
        frame_path = out / "frame-00-at-0s.png"
        frame_path.write_bytes(cv2.imencode(".png", rgba)[1].tobytes())
        return {"engine": renderer.ENGINE, "version": renderer.VERSION, "files": [frame_path]}

    monkeypatch.setattr(renderer, "stills", fake_stills)
    svg_2x1 = b'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#ef4444"/></svg>'
    kept = tools.call(ws, "cast", {
        "action": "keep",
        "board": board,
        "asset": "wordmark",
        "file": corekit.put(tmp_path / "in", "wordmark.svg", svg_2x1),
        "name": "Wordmark",
        "what": "2:1 red wordmark",
        "rights": "mine",
    })
    assert kept["ok"], kept["errors"]
    assert len(seen_comps) == 1
    assert seen_comps[0]["at"] == [0.0]
    assert seen_comps[0]["svg"] == svg_2x1
    assert 'data-width="1024"' in seen_comps[0]["html"] and 'data-height="512"' in seen_comps[0]["html"]
    assert "Content-Security-Policy" in seen_comps[0]["html"]
    assert media.size((ws.root / kept["asset"]["file"]).read_bytes()) == (1024, 512)

    live_svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 40"><text x="5" y="25">Brand</text></svg>'
    refused = tools.call(ws, "cast", {
        "action": "keep",
        "board": board,
        "asset": "bad-live",
        "file": corekit.put(tmp_path / "in", "bad.svg", live_svg),
        "name": "Bad",
        "what": "live text svg",
        "rights": "mine",
    })
    assert not refused["ok"] and len(seen_comps) == 1, "live-text SVG is refused before rasterizing"


# --- Script-Aware `carry` Italic Font ------------------------------------------


def test_kit_static_page_declares_baskervville_italic_for_latin_and_cormorant_for_cyrillic():
    assert validate.check_layouts(ROOT) == []
    assert validate.check_core(ROOT) == []
    page_meta = data.page(data.STILL)
    assert page_meta["type"]["carry"] == "baskervville-italic"
    assert page_meta["scripts"]["carry"] == {
        "latin": "baskervville-italic",
        "cyrillic": "cormorant-garamond-italic",
    }


@pytest.mark.parametrize("sample, expected", [
    ("", "baskervville-italic"),
    ("en", "baskervville-italic"),
    ("en-US", "baskervville-italic"),
    ("es", "baskervville-italic"),
    ("sr", "baskervville-italic"),
    ("sr-Latn", "baskervville-italic"),
    ("Still *warm*", "baskervville-italic"),
    ("Još *toplo*, Đorđe!", "baskervville-italic"),
    ("Be *bold* in UK", "baskervville-italic"),
    ("ru", "cormorant-garamond-italic"),
    ("ru-RU", "cormorant-garamond-italic"),
    ("uk", "cormorant-garamond-italic"),
    ("bg", "cormorant-garamond-italic"),
    ("mk", "cormorant-garamond-italic"),
    ("be", "cormorant-garamond-italic"),
    ("sr-cyrl", "cormorant-garamond-italic"),
    ("sr_Cyrl", "cormorant-garamond-italic"),
    ("Свежее *утро*", "cormorant-garamond-italic"),
    ("sr Увек *топло*", "cormorant-garamond-italic"),
    ("ru Fresh morning", "cormorant-garamond-italic"),
])
def test_carry_font_for_resolves_latin_vs_cyrillic(sample: str, expected: str):
    kit_tokens = data.page(data.STILL)["type"]
    assert outputs.carry_font_for(sample) == expected
    assert outputs.carry_font_for(sample, tokens=kit_tokens) == expected


def test_static_build_sets_baskervville_for_latin_and_cormorant_for_cyrillic_language(tmp_path, monkeypatch):
    ws, board, _, press = _make_static_shop(tmp_path, monkeypatch)

    en_plan = {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board,
        "language": "en",
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "bg", "job": "image", "shape": "9:16", "seen": "Warm ceramic cup on oak table."},
            {"id": "p1", "job": "panel", "layout": "over-picture", "refs": ["bg"],
             "words": [{"as": "headline", "text": "Still *warm*"}]},
        ],
    }
    en_checked = tools.call(ws, "plan", {"action": "check", "plan": en_plan})
    assert en_checked["ok"], en_checked["errors"]
    en_built = tools.call(ws, "render", {"action": "build", "run": en_checked["run"]["id"]})
    assert en_built["ok"], en_built["errors"]
    assert '--carry: "Baskervville";' in press.pages[-1]["html"]
    assert "fonts/baskervville-italic.ttf" in press.pages[-1]["files"]
    en_fonts = {f["as"]: f["font"] for f in en_built["outputs"][0]["fonts"]}
    assert en_fonts["carry"] == "baskervville-italic"

    ru_plan = {**en_plan, "language": "ru"}
    ru_checked = tools.call(ws, "plan", {"action": "check", "plan": ru_plan})
    assert ru_checked["ok"], ru_checked["errors"]
    ru_built = tools.call(ws, "render", {"action": "build", "run": ru_checked["run"]["id"]})
    assert ru_built["ok"], ru_built["errors"]
    assert '--carry: "Cormorant Garamond";' in press.pages[-1]["html"]
    assert "fonts/cormorant-garamond-italic.ttf" in press.pages[-1]["files"]
    ru_fonts = {f["as"]: f["font"] for f in ru_built["outputs"][0]["fonts"]}
    assert ru_fonts["carry"] == "cormorant-garamond-italic"
    assert ru_built["outputs"][0]["state"] == "built"

    # Repeat build must see matching digest (`built == []`).
    ru_again = tools.call(ws, "render", {"action": "build", "run": ru_checked["run"]["id"]})
    assert ru_again["ok"] and ru_again["built"] == []


# --- Subject-Aware `thumbnail-hero` Shade Width ------------------------------------------


def test_thumbnail_hero_default_shade_width_and_yunet_subject_clamping(tmp_path, monkeypatch):
    ws, board, easel, press = _make_static_shop(tmp_path, monkeypatch)
    easel.picture = cv2.imencode(".png", np.full((720, 1280, 3), (60, 140, 180), np.uint8))[1].tobytes()

    th_layout = data.layout("thumbnail-hero")
    assert th_layout is not None
    assert "var(--shade-width, 46%)" in th_layout["html"]
    assert "transparent var(--shade-width, 46%)" in th_layout["html"]

    base_plan = {
        "version": 1,
        "kind": "static",
        "format": "video-thumbnail",
        "board": board,
        "sizes": ["youtube/thumbnail"],
        "items": [
            {"id": "hero", "job": "image", "shape": "16:9", "seen": "Presenter holding brass horseshoe on right."},
            {"id": "t1", "job": "panel", "layout": "thumbnail-hero", "refs": ["hero"],
             "words": [{"as": "kicker", "text": "EPISODE 42"}, {"as": "headline", "text": "The *golden* horseshoe"}]},
        ],
    }

    # 1. No face detected -> tight 46% default shade width (does not bleed past 50%).
    outputs._SUBJECT_CACHE.clear()
    monkeypatch.setattr(face, "detect_face_box", lambda frame_bgr, **kw: None)
    c1 = tools.call(ws, "plan", {"action": "check", "plan": base_plan})
    assert c1["ok"], c1["errors"]
    r1 = c1["run"]["id"]
    assert tools.call(ws, "generate", {"run": r1, "approve": {"estimate": c1["estimate"]["digest"], "said": "yes"}})["ok"]
    corekit.work(ws)
    b1 = tools.call(ws, "render", {"action": "build", "run": r1})
    assert b1["ok"], b1["errors"]
    assert "--shade-width: 46%;" in press.pages[-1]["html"]

    # 2. YuNet detects right-side presenter near center (`x=560` on 1280px = 43.75% left edge) -> clamps 8% left to 35.75%.
    outputs._SUBJECT_CACHE.clear()
    monkeypatch.setattr(
        face,
        "detect_face_box",
        lambda frame_bgr, **kw: {"x": 560.0, "y": 140.0, "w": 180.0, "h": 220.0, "eye_y": 220.0, "eye_y_ratio": 0.3056, "score": 0.95},
    )
    easel.picture = cv2.imencode(".png", np.full((720, 1280, 3), (70, 150, 190), np.uint8))[1].tobytes()
    c2 = tools.call(ws, "plan", {"action": "check", "plan": base_plan})
    r2 = c2["run"]["id"]
    assert tools.call(ws, "generate", {"run": r2, "approve": {"estimate": c2["estimate"]["digest"], "said": "yes"}})["ok"]
    corekit.work(ws)
    b2 = tools.call(ws, "render", {"action": "build", "run": r2})
    assert b2["ok"], b2["errors"]
    found_pct = float(re.search(r"--shade-width:\s*([\d.]+)%;", press.pages[-1]["html"]).group(1))
    assert found_pct == pytest.approx(35.75)
    assert found_pct < (560.0 / 1280.0) * 100.0 - 7.5

    # Far-right face (`x=900` on 1280px = 70.3%) keeps the 46% default rather than widening the shade.
    far_right = outputs.shade_width_for(
        {"layout": "thumbnail-hero"},
        face_box={"x": 900.0, "y": 140.0, "w": 160.0, "h": 200.0},
        size_px=(1280, 720),
    )
    assert far_right == 46.0

    # 3. Explicit panel `shade_width` override (`0.34` -> 34%) wins cleanly and validates in `plan check`.
    override_plan = json.loads(json.dumps(base_plan))
    override_plan["items"][1]["shade_width"] = 0.34
    c3 = tools.call(ws, "plan", {"action": "check", "plan": override_plan})
    assert c3["ok"], c3["errors"]
    r3 = c3["run"]["id"]
    assert tools.call(ws, "generate", {"run": r3, "approve": {"estimate": c3["estimate"]["digest"], "said": "yes"}})["ok"]
    corekit.work(ws)
    b3 = tools.call(ws, "render", {"action": "build", "run": r3})
    assert b3["ok"], b3["errors"]
    assert "--shade-width: 34%;" in press.pages[-1]["html"]


def test_timeline_resolve_shelf_fonts_picks_carry_by_script(tmp_path):
    """`core/timeline.py` resolves `carry` to Baskervville for Latin and Cormorant for Cyrillic."""
    from core import timeline

    ws = corekit.workspace(tmp_path)
    latin = timeline._resolve_shelf_fonts(ws, None, script_sample="en Brew *clean* filter coffee")
    cyrillic = timeline._resolve_shelf_fonts(ws, None, script_sample="sr-cyrl Добродошли у *Боку*")
    assert latin["carry"]["font"] == "baskervville-italic"
    assert cyrillic["carry"]["font"] == "cormorant-garamond-italic"

