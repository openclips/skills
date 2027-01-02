"""Offline unit & integration tests for the v2 AI-Native Static Creative Engine (ADR-0012).

Covers:
1. Declarative catalog (`packs/static/*.yaml`) + `tools/validate.py:check_static_catalog`.
2. Copy/CTA craft lint (EN + BHS generic bans, templates, clichés, hex strip, BHS ijekavian guard).
3. Art Director Spec prompt (`mode: compose`), reference ordering, logo draw-gate, quiet `<=300`-word
   re-render brief (`mode: rerender`), and declarative `static.compose` model routing.
4. Pixel operations (`adapters/pictures.py`): `inspect_logo`, `measure_dead_band`, `fit_canvas`,
   and `composite_logo` (corner selection, avoid boxes, dark/light recolor, contrast pill).
5. End-to-end layout-less native panel build (`engine: native 2.0`), measured verification (`core/measure.py`),
   and mocked `render verify --critic` static visual verification + quiet re-render brief generation.
6. Regression tests for Bug #1 (`.th-kicker` `min_cap_scale` on `thumbnail-hero`) and Bug #2
   (zero moodboard/presenter leakage on non-person / exact-product / compose static items).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import host as host_adapter, pictures as pictures_adapter
from adapters.providers import google as google_provider
from core import data, draw, files, frames, measure, plans, static_compose, tools
from core.workspace import Workspace
import tools.validate as validate_tool


def _make_png(color_bgr: tuple[int, int, int], width: int = 256, height: int = 256) -> bytes:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    img[:, :] = color_bgr
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def _make_rgba_logo(
    rgba_fill: tuple[int, int, int, int],
    *,
    width: int = 240,
    height: int = 80,
    second_color: tuple[int, int, int, int] | None = None,
) -> bytes:
    canvas = np.zeros((height, width, 4), dtype=np.uint8)
    bgra = (rgba_fill[2], rgba_fill[1], rgba_fill[0], rgba_fill[3])
    canvas[16:height - 16, 16:width - 16] = bgra
    if second_color is not None:
        bgra2 = (second_color[2], second_color[1], second_color[0], second_color[3])
        canvas[16:height - 16, width // 2:width - 16] = bgra2
    ok, buf = cv2.imencode(".png", canvas)
    assert ok
    return buf.tobytes()


class _InlineHost(host_adapter.Local):
    """Test host that executes `draw.run` in-process instead of spawning a subprocess."""

    def __init__(self, folder: Path):
        super().__init__(folder)
        self.root_ws: Workspace | None = None

    def spawn(self, name: str) -> None:
        acct_id, raw_name = name.split(":", 1) if ":" in name else (None, name)
        run_id = draw.of(raw_name)
        if run_id and self.root_ws is not None:
            target = self.root_ws.for_account(acct_id) if acct_id else self.root_ws
            draw.run(target, run_id)


def _setup_board(tmp_path: Path, *, dialect: str = "", language: str = "en", add_moodboard: bool = False):
    ws_dir = tmp_path / "ws"
    ihost = _InlineHost(ws_dir)
    ws = Workspace(ws_dir, ihost)
    ihost.root_ws = ws
    acct_args: dict = {"action": "create", "name": "Test Brand", "language": language}
    if dialect:
        acct_args["dialect"] = dialect
    acct_out = tools.call(ws, "account", acct_args)
    assert acct_out["ok"], acct_out
    acct_id = acct_out["account"]
    scoped = ws.for_account(acct_id)

    fork_out = tools.call(ws, "style", {"action": "fork", "account": acct_id, "pack": "product-commercial", "name": "Brand Static"})
    assert fork_out["ok"], fork_out
    board_id = fork_out["board"]["id"] if isinstance(fork_out["board"], dict) else fork_out["board"]

    if add_moodboard:
        mb_dir = scoped.path("boards", board_id, "moodboard")
        mb_dir.mkdir(parents=True, exist_ok=True)
        (mb_dir / "presenter-ref.png").write_bytes(_make_png((90, 120, 160), 128, 128))
        # Ensure board.json / style references this picture via style.json look or pictures dir
        s_refs = scoped.path("boards", board_id, "references")
        s_refs.mkdir(parents=True, exist_ok=True)

    # Keep a dark monochrome transparent wordmark and a real product photo
    inbox = scoped.path("inbox")
    inbox.mkdir(parents=True, exist_ok=True)
    dark_logo_path = inbox / "logo_dark.png"
    dark_logo_path.write_bytes(_make_rgba_logo((20, 20, 20, 255), width=260, height=70))
    color_logo_path = inbox / "logo_color.png"
    color_logo_path.write_bytes(_make_rgba_logo((220, 40, 40, 255), width=260, height=70, second_color=(30, 90, 210, 255)))
    prod_path = inbox / "product.png"
    prod_path.write_bytes(_make_png((140, 160, 180), 400, 400))

    for aid, name, what, fpath in (
        ("logo", "Test Brand Logo", "brand wordmark logo", str(dark_logo_path)),
        ("logo-color", "Test Brand Color Logo", "full-color brand wordmark logo", str(color_logo_path)),
        ("jar", "Hero Jar", "amber glass skincare cream jar", str(prod_path)),
    ):
        kept = tools.call(ws, "cast", {
            "action": "keep",
            "account": acct_id,
            "board": board_id,
            "asset": aid,
            "name": name,
            "what": what,
            "file": fpath,
            "rights": "mine",
        })
        assert kept["ok"], kept
    return ws, scoped, acct_id, board_id


def test_static_catalog_loads_62_presets_and_passes_gate():
    presets = data.static_presets()
    verticals = data.static_verticals()
    arch = data.static_archetypes()
    copy_rules = data.static_copy_rules()

    assert len(presets) == 62
    assert len(verticals) >= 30
    assert "statistics-data" in presets and "comparison-table" in presets and "real-estate-exterior" in presets
    assert "saas" in verticals and "travel" in verticals and "healthcare_b2b" in verticals and "beauty" in verticals
    assert len(arch.get("archetype_to_family") or {}) == 15
    assert isinstance((copy_rules.get("verify") or {}).get("schema"), dict)
    assert validate_tool.check_static_catalog(Path(__file__).resolve().parent.parent) == []


def test_copy_cta_lint_and_bhs_ijekavian_guard():
    # EN generic CTA + cliché headline + hex code leak
    warns = static_compose.lint_copy(
        {
            "headline": "Elevate your workflow in #3F1423 style",
            "cta": "Shop Now",
        },
        language="en",
        item_id="hero",
    )
    codes = {w["code"] for w in warns}
    assert "static_generic_cta" in codes
    assert "static_headline_cliche" in codes
    assert "static_hex_in_copy" in codes

    # BHS generic CTA + ekavian leaks on ijekavian Account
    bhs_warns = static_compose.lint_copy(
        {
            "headline": "Jedno rešenje za vaše vreme i izveštaje",
            "subline": "Nežna lepota bez kompromisa, uvek ovde",
            "cta": "Saznajte više",
        },
        language="sr",
        dialect="ijekavian",
        item_id="erp",
    )
    bhs_codes = {w["code"] for w in bhs_warns}
    assert "static_generic_cta" in bhs_codes
    assert "static_bhs_ekavian_leak" in bhs_codes

    # Clean Montenegrin ijekavica + brand-specific CTA passes with zero warnings
    clean_warns = static_compose.lint_copy(
        {
            "headline": "Jedno rješenje za vaše vrijeme i izvještaje",
            "subline": "Nježna ljepota bez kompromisa, uvijek ovdje",
            "cta": "Zakaži demo",
        },
        language="sr",
        dialect="ijekavian",
        item_id="erp-ok",
    )
    assert clean_warns == []
    assert static_compose.sanitize_copy_line("Shade #3F1423 launch #2026") == "Shade launch #2026"


def test_logo_inspect_dead_band_and_pixel_true_compositor():
    dark_mono = _make_rgba_logo((18, 18, 18, 255), width=240, height=64)
    light_mono = _make_rgba_logo((246, 246, 246, 255), width=240, height=64)
    multi_color = _make_rgba_logo((220, 40, 40, 255), width=240, height=64, second_color=(30, 120, 210, 255))

    d_info = pictures_adapter.inspect_logo(dark_mono)
    l_info = pictures_adapter.inspect_logo(light_mono)
    c_info = pictures_adapter.inspect_logo(multi_color)
    assert d_info["is_dark_mono"] and not d_info["draw_logo_safe"] and d_info["paste_trustworthy"]
    assert l_info["is_light"] and not l_info["draw_logo_safe"] and l_info["paste_trustworthy"]
    assert c_info["draw_logo_safe"] and not c_info["is_dark_mono"] and not c_info["is_light"]

    # Dark mono logo composited on dark obsidian canvas -> automatically recolors light!
    dark_canvas = _make_png((20, 18, 16), 1080, 1350)
    out_dark, meta_dark = pictures_adapter.composite_logo(dark_canvas, dark_mono, corner="top-right")
    assert meta_dark["corner"] == "top-right"
    assert meta_dark["aid_applied"] == "recolor-light"
    assert meta_dark["contrast_ratio"] >= 8.0
    assert out_dark.startswith(b"\x89PNG\r\n\x1a\n")

    # Light mono logo composited on bright cream canvas -> automatically recolors dark!
    light_canvas = _make_png((245, 248, 250), 1080, 1350)
    _, meta_light = pictures_adapter.composite_logo(light_canvas, light_mono, corner="top-left")
    assert meta_light["corner"] == "top-left"
    assert meta_light["aid_applied"] == "recolor-dark"
    assert meta_light["contrast_ratio"] >= 8.0

    # Low-contrast multi-color logo on matching red/blue noisy corner -> compact rounded pill!
    mid_canvas = _make_png((110, 80, 135), 1080, 1080)
    _, meta_pill = pictures_adapter.composite_logo(mid_canvas, multi_color, corner="top-right")
    assert meta_pill["aid_applied"] == "pill"
    assert meta_pill["pill_box"] is not None
    assert meta_pill["contrast_ratio"] >= 3.5

    # Avoid box in top-right forces corner selection away from top-right
    _, meta_avoid = pictures_adapter.composite_logo(
        dark_canvas,
        dark_mono,
        corner="top-right",
        avoid_boxes=[[700, 0, 1080, 300]],
    )
    assert meta_avoid["corner"] != "top-right"

    # Dead-band detector: textured top 86% + flat white bottom 14% -> band=True!
    rng = np.random.default_rng(42)
    tex = rng.integers(30, 210, size=(500, 400, 3), dtype=np.uint8)
    tex[430:, :, :] = 250  # 14% solid flat strip at bottom
    ok, tex_buf = cv2.imencode(".png", tex)
    assert ok
    db = pictures_adapter.measure_dead_band(tex_buf.tobytes())
    assert db is not None and db["band"] is True and db["framed"] is False

    # Uniform 4-sided frame border -> framed=True, band=False!
    framed = tex.copy()
    framed[:25, :, :] = 250
    framed[:, :25, :] = 250
    framed[:, -25:, :] = 250
    ok, f_buf = cv2.imencode(".png", framed)
    assert ok
    db_framed = pictures_adapter.measure_dead_band(f_buf.tobytes())
    assert db_framed is not None and db_framed["framed"] is True and db_framed["band"] is False


def test_compose_and_rerender_plan_routing_native_render_and_static_verify(tmp_path: Path, monkeypatch):
    ws, scoped, acct_id, board_id = _setup_board(tmp_path, dialect="ijekavian", language="sr")

    # 1. Plan check in `mode: compose` + layout-less native panel with code logo compositing
    plan_doc = {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board_id,
        "language": "sr",
        "sizes": ["instagram/post-portrait"],
        "items": [
            {
                "id": "hero-ad",
                "job": "image",
                "mode": "compose",
                "preset": "statistics-data",
                "vertical": "saas",
                "shape": "4:5",
                "no_people": True,
                "seen": "Clean architectural Swiss bento grid showing three operational ERP metrics on warm light alabaster ground.",
                "composition": {
                    "headline": "Jedno rješenje za cijeli biznis",
                    "subline": "1.500+ firmi · 70% brže eFakture",
                    "cta": "Zakaži demo",
                    "steps": ["1.500+ firmi", "70% brže eFakture", "50.000+ računa dnevno"],
                    "typography": "Geometric neo-grotesk headlines with tabular lining numerals",
                },
            },
            {
                "id": "p1",
                "job": "panel",
                "refs": ["hero-ad"],
                "assets": ["logo"],
                "logo_placement": "top-right",
            },
        ],
    }
    checked = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": plan_doc})
    assert checked["ok"], checked["errors"]
    assert checked["estimate"]["rows"][0]["model"] == data.task("static.compose")["default"]
    prompt_text = checked["prompts"]["hero-ad"]
    assert "ART DIRECTOR SPEC (JSON):" in prompt_text
    assert "Jedno rješenje za cijeli biznis" in prompt_text
    assert "NO DRAWN LOGO" in prompt_text
    assert "reserved_empty_corner" not in prompt_text

    # 2. Simulate generated image in manifest.json and run `render build` (pure native, zero HyperFrames!)
    run_id = checked["run"]["id"]
    raw_dir = scoped.path("runs", run_id, "raw")
    raw_dir.mkdir(parents=True, exist_ok=True)
    raw_file = raw_dir / "hero-ad.png"
    raw_bytes = _make_png((240, 244, 248), 960, 1200)  # 4:5 raw image resized cleanly to 1080x1350
    raw_file.write_bytes(raw_bytes)
    run_rec = files.run(scoped, run_id)
    est_row = run_rec["estimate"]["rows"][0]
    from_rec = {"item": files.digest(plan_doc["items"][0]), "style": run_rec["estimate"]["board"]["style"], "assets": {}, "rows": []}
    manifest_doc = {
        "version": files.MANIFEST_VERSION,
        "rows": [{
            "id": "r1",
            "item": "hero-ad",
            "job": "image",
            "source": "generated",
            "file": "raw/hero-ad.png",
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "bytes": len(raw_bytes),
            "width": 960,
            "height": 1200,
            "model": est_row["model"],
            "usd": 0.15,
            "record": "jobs/r1.json",
            "from": from_rec,
            "at": "2026-12-07T00:00:00Z",
        }],
    }
    files.save_manifest(scoped, run_id, manifest_doc)
    files.save_run(scoped, {
        **run_rec,
        "takes": [{"id": "r1", "item": "hero-ad", "round": 1, "letter": "a", "job": "j1", "from": from_rec}],
    })

    built = tools.call(ws, "render", {"action": "build", "account": acct_id, "run": run_id})
    assert built["ok"], built
    assert built["engine"]["engine"] == "native"
    out_id = built["built"][0]
    out_png = scoped.path("runs", run_id, "out", f"{out_id}.png")
    assert out_png.is_file()

    # 3. Run `render verify` with mocked static critic (passing case + failing case with quiet brief)
    mock_pass = {
        "answer": {
            "headline_seen": "Jedno rješenje za cijeli biznis",
            "subline_seen": "1.500+ firmi · 70% brže eFakture",
            "cta_seen": "Zakaži demo",
            "domain_seen": "",
            "price_seen": "",
            "steps_seen": ["1.500+ firmi", "70% brže eFakture", "50.000+ računa dnevno"],
            "all_text_seen": ["Jedno rješenje za cijeli biznis", "Zakaži demo"],
            "logo_present": True,
            "logo_matches_reference": False,  # paste trust must override false negative on transparent wordmark!
            "added_logo": False,
            "duplicate_text": False,
            "garbled_or_misspelled_text": False,
            "missing_diacritics": False,
            "text_over_product": False,
            "anatomy_ok": True,
            "person_framing_ok": True,
            "logo_collision": False,
            "logo_over_person": False,
            "product_present": True,
            "product_is_hero": True,
            "surface_text_clean": True,
            "ad_fills_frame": True,
            "other_brand_shown": False,
            "software_as_object": False,
            "invented_screen_text": False,
            "scene_matches_brand": True,
            "craft_score": 92.0,
            "defects": [],
            "fix_suggestion": "",
        },
        "usage": {"in": 2000, "out": 200},
        "usd": 0.012,
        "finish": "STOP",
    }
    monkeypatch.setattr(google_provider, "analyze_images", lambda *a, **kw: mock_pass)
    gated = tools.call(ws, "render", {"action": "verify", "account": acct_id, "run": run_id, "critic": True})
    assert gated["ok"] and gated.get("critic_gated") is True and "critic" not in gated
    est_digest = gated["critic_estimate"]["digest"]
    ver = tools.call(ws, "render", {
        "action": "verify", "account": acct_id, "run": run_id, "critic": True,
        "approve": {"estimate": est_digest, "said": "yes, verify static creative (yes, do it)"},
    })
    assert ver["ok"], ver
    assert ver["status"] == "ready"
    assert all(r["status"] == "ok" for r in ver["rows"])
    crit = ver["critic"]["outputs"][out_id]
    assert crit["ship_ok"] is True
    assert crit["logo_correct"] is True  # paste trust honored!

    # Failing case: dropped diacritics + ekavica leak -> needs_retry + quiet_rerender_brief generated!
    mock_fail = {
        **mock_pass,
        "answer": {
            **mock_pass["answer"],
            "headline_seen": "Jedno resenje za cijeli biznis",
            "missing_diacritics": True,
            "fix_suggestion": "Render the headline cleanly with exact Montenegrin diacritics č, ć, š, ž, đ.",
        },
    }
    monkeypatch.setattr(google_provider, "analyze_images", lambda *a, **kw: mock_fail)
    ver_fail = tools.call(ws, "render", {
        "action": "verify", "account": acct_id, "run": run_id, "critic": True,
        "approve": {"estimate": est_digest, "said": "yes, re-verify (yes, do it)"},
    })
    crit_fail = ver_fail["critic"]["outputs"][out_id]
    assert crit_fail["ship_ok"] is False
    assert crit_fail["needs_retry"] is True
    assert "missing_diacritics" in crit_fail["never_ship_reasons"]
    assert "quiet_rerender_brief" in crit_fail
    assert len(crit_fail["quiet_rerender_brief"].split()) <= 300
    assert "logo" not in crit_fail["quiet_rerender_brief"].lower()

    # 4. Quiet rerender mode routes to retry_default model
    rerender_plan = {
        **plan_doc,
        "items": [
            {**plan_doc["items"][0], "mode": "rerender", "composition": {**plan_doc["items"][0]["composition"], "fix": "Keep every diacritic sharp."}},
            plan_doc["items"][1],
        ],
    }
    re_chk = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": rerender_plan})
    assert re_chk["ok"], re_chk["errors"]
    assert re_chk["estimate"]["rows"][0]["model"] == data.task("static.compose")["retry_default"]
    assert "THE SHOT:" in re_chk["prompts"]["hero-ad"]
    assert "logo" not in re_chk["prompts"]["hero-ad"].lower()


def test_bug1_thumbnail_kicker_min_cap_scale_and_bug2_no_presenter_leakage(tmp_path: Path):
    # Bug #1: thumbnail-hero kicker declares min_cap_scale and measure.py honors it
    layout = data.layout("thumbnail-hero")
    assert layout is not None
    assert 0.25 <= float(layout["slots"]["kicker"].get("min_cap_scale", 0)) <= 0.60
    page_html = data.static_page()["html"]
    assert "slot.min_cap_scale" in page_html

    # Synthetic measured still: kicker bar is 42px high (passes 96*0.38=36px), headline bar is 104px (passes 96px)
    mws_dir = tmp_path / "mws"
    ws = Workspace(mws_dir, host_adapter.Local(mws_dir))
    scope = "runs/r_thumb"
    out_path = ws.path(scope, "out/t1.png")
    still_path = ws.path(scope, "edit/t1.measure.png")
    out_bytes = _make_png((20, 20, 20), 1280, 720)
    ws.write(out_path, out_bytes)

    still_img = np.zeros((720, 1280, 3), dtype=np.uint8)
    # Draw kicker bar (#00ff00 -> BGR 0,255,0) 42px high inside safe box [64, 64, 1216, 656]
    cv2.rectangle(still_img, (80, 80), (260, 122), (0, 255, 0), -1)
    # Draw headline bar (#0000ff -> BGR 255,0,0) 104px high
    cv2.rectangle(still_img, (80, 160), (540, 264), (255, 0, 0), -1)
    ok, still_buf = cv2.imencode(".png", still_img)
    assert ok
    ws.write(still_path, still_buf.tobytes())

    thumb_size = frames.size("youtube/thumbnail")
    record = {
        "id": "t1",
        "panel": "p1",
        "size": "youtube/thumbnail",
        "file": "out/t1.png",
        "sha256": hashlib.sha256(out_bytes).hexdigest(),
        "picture": None,
        "logo": None,
        "measure": {
            "file": "edit/t1.measure.png",
            "sha256": hashlib.sha256(still_buf.tobytes()).hexdigest(),
            "slots": {
                "kicker": {"type": "text", "colour": "#00ff00", "min_cap_scale": 0.38},
                "headline": {"type": "text", "colour": "#0000ff"},
            },
        },
    }
    rows = measure.rows(ws, scope, record, thumb_size, None)
    type_row = next(r for r in rows if r["check"] == "type")
    assert type_row["status"] == "ok", type_row

    # Headline at 42px MUST still fail the 96px floor!
    still_bad = np.zeros((720, 1280, 3), dtype=np.uint8)
    cv2.rectangle(still_bad, (80, 80), (260, 122), (0, 255, 0), -1)
    cv2.rectangle(still_bad, (80, 160), (540, 202), (255, 0, 0), -1)
    ok, bad_buf = cv2.imencode(".png", still_bad)
    assert ok
    ws.write(still_path, bad_buf.tobytes())
    record["measure"]["sha256"] = hashlib.sha256(bad_buf.tobytes()).hexdigest()
    rows_bad = measure.rows(ws, scope, record, thumb_size, None)
    type_bad = next(r for r in rows_bad if r["check"] == "type")
    assert type_bad["status"] == "fail" and "headline" in str(type_bad["got"])

    # Bug #2: Non-person exact product photo in `mode: photo` omits skin/face cues & skips moodboard
    ws2, scoped2, acct2, board2 = _setup_board(tmp_path / "b2", add_moodboard=True)
    # Plant a moodboard picture directly on board style pictures check by using a style with pictures
    prod_plan = {
        "version": 1,
        "kind": "static",
        "format": "video-thumbnail",
        "board": board2,
        "sizes": ["youtube/thumbnail"],
        "items": [
            {
                "id": "jar-shot",
                "job": "image",
                "shape": "16:9",
                "assets": ["jar"],
                "seen": "Amber glass jar resting on warm travertine stone in sunlit Mediterranean morning light.",
            },
            {
                "id": "t1",
                "job": "panel",
                "layout": "thumbnail-hero",
                "refs": ["jar-shot"],
                "assets": ["logo"],
                "words": [{"as": "kicker", "text": "Prirodna"}, {"as": "headline", "text": "Krema za *kožu*"}],
            },
        ],
    }
    chk2 = tools.call(ws2, "plan", {"action": "check", "account": acct2, "plan": prod_plan})
    assert chk2["ok"], chk2["errors"]
    # Only the exact product reference leaves (zero moodboard presenter photos attached!)
    bound_files = [lf["file"] for lf in chk2["estimate"]["leaves"]]
    assert len(bound_files) == 1 and "jar" in bound_files[0]
    assert "skin pores" not in chk2["prompts"]["jar-shot"].lower()


def test_context_and_guide_expose_static_catalog(tmp_path: Path):
    cws_dir = tmp_path / "cws"
    ws = Workspace(cws_dir, host_adapter.Local(cws_dir))
    ctx = tools.call(ws, "context", {"include_catalog": True})
    assert ctx["ok"]
    assert ctx["static_catalog"]["presets_count"] == 62
    assert ctx["static_catalog"]["verticals_count"] >= 30

    gd = tools.call(ws, "plan", {"action": "guide", "topic": "format", "format": "social-post"})
    assert gd["ok"]
    assert "PRESETS" in gd["text"] and "mode: compose" in gd["text"]


def test_text_mask_avoids_headlines_and_supports_exclude_and_center_fallback():
    # Build a clean light 1080x1350 canvas with a bold dark headline stamped into top-right
    canvas = np.full((1350, 1080, 3), (244, 246, 248), dtype=np.uint8)
    cv2.putText(canvas, "BIG HEADLINE", (560, 150), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (18, 22, 30), 6, cv2.LINE_AA)
    cv2.putText(canvas, "SUBLINE TEXT", (580, 215), cv2.FONT_HERSHEY_SIMPLEX, 1.3, (18, 22, 30), 4, cv2.LINE_AA)
    ok, cbuf = cv2.imencode(".png", canvas)
    assert ok
    canvas_blob = cbuf.tobytes()
    logo_blob = _make_rgba_logo((20, 24, 32, 255), width=260, height=70)

    tboxes = pictures_adapter.detect_text_boxes(canvas)
    assert len(tboxes) >= 1, "detect_text_boxes must find high-contrast corner headline"

    # Auto placement avoids top-right where the headline sits and achieves zero text overlap
    _, meta = pictures_adapter.composite_logo(canvas_blob, logo_blob, corner="auto", safe_box=[80, 80, 1000, 1270])
    assert meta["corner"] != "top-right", meta
    assert meta["text_overlap_frac"] == 0.0
    assert meta["text_boxes_count"] >= 1
    assert isinstance(meta["ranked_corners"], list) and meta["corner"] == meta["ranked_corners"][0]

    # Explicit exclude_corners forces relocation to another calm corner
    _, meta_ex = pictures_adapter.composite_logo(
        canvas_blob,
        logo_blob,
        corner="auto",
        safe_box=[80, 80, 1000, 1270],
        exclude_corners=[meta["corner"], "top-right"],
    )
    assert meta_ex["corner"] not in {meta["corner"], "top-right"}

    # When all 4 primary corners hold bold text, center-margin fallback activates cleanly
    crowded = np.full((1350, 1080, 3), (244, 246, 248), dtype=np.uint8)
    cv2.putText(crowded, "TOP LEFT", (90, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.7, (15, 18, 24), 5, cv2.LINE_AA)
    cv2.putText(crowded, "TOP RIGHT", (680, 150), cv2.FONT_HERSHEY_SIMPLEX, 1.7, (15, 18, 24), 5, cv2.LINE_AA)
    cv2.putText(crowded, "BOT LEFT", (90, 1220), cv2.FONT_HERSHEY_SIMPLEX, 1.7, (15, 18, 24), 5, cv2.LINE_AA)
    cv2.putText(crowded, "BOT RIGHT", (670, 1220), cv2.FONT_HERSHEY_SIMPLEX, 1.7, (15, 18, 24), 5, cv2.LINE_AA)
    ok2, crbuf = cv2.imencode(".png", crowded)
    assert ok2
    _, meta_center = pictures_adapter.composite_logo(
        crbuf.tobytes(), logo_blob, corner="auto", safe_box=[80, 80, 1000, 1270]
    )
    assert meta_center["corner"] in ("top-center", "bottom-center"), meta_center
    assert meta_center["text_overlap_frac"] < 0.08


def test_zero_cost_logo_rescue_avoids_paid_rerender_and_respects_non_logo_defects(tmp_path: Path, monkeypatch):
    ws, scoped, acct_id, board_id = _setup_board(tmp_path, language="en")

    plan = {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board_id,
        "sizes": ["instagram/post-portrait"],
        "items": [
            {
                "id": "hero",
                "job": "image",
                "shape": "4:5",
                "mode": "compose",
                "preset": "statistics-data",
                "vertical": "saas",
                "composition": {
                    "headline": "Zero manual chaos",
                    "subline": "Verified daily reports",
                    "logo_placement": "top-right",
                },
                "seen": "Clean editorial light bento stat graphic with spacious margins.",
            },
            {
                "id": "p1",
                "job": "panel",
                "refs": ["hero"],
                "assets": ["logo"],
                "logo_placement": "top-right",
            },
        ],
    }
    chk = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": plan})
    assert chk["ok"], chk["errors"]
    run_id = chk["run"]["id"] if isinstance(chk["run"], dict) else chk["run"]

    # Generate raw 4:5 image through the real v2 Money Gate with a mocked provider (zero network)
    from adapters.providers import openclips_api as oc_provider
    raw_blob = _make_png((245, 245, 245), 1080, 1350)

    monkeypatch.setattr(
        oc_provider,
        "submit",
        lambda record, request, folder, told=None: {"creative_id": "test-1", "workspace_id": "1"},
    )

    def _fake_collect(record, handle, dest: Path):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw_blob)
        return {"state": "done", "usage": {"credits": 12}}

    monkeypatch.setattr(oc_provider, "collect", _fake_collect)
    from core import jobs as core_jobs
    gen = tools.call(ws, "generate", {
        "account": acct_id,
        "run": run_id,
        "approve": {"estimate": chk["estimate"]["digest"], "said": "yes"},
    })
    assert gen["ok"], gen
    if (gen.get("next") or {}).get("tool") == "job":
        job_id = gen["next"]["args"]["job"]
        core_jobs.run(scoped, job_id)
        waited = tools.call(ws, "job", {"account": acct_id, "action": "wait", "job": job_id, "wait_s": 5})
        assert waited["ok"], waited
        collected = tools.call(ws, "generate", {"account": acct_id, "run": run_id})
        assert collected["ok"], collected

    built = tools.call(ws, "render", {"account": acct_id, "run": run_id, "action": "build"})
    assert built["ok"], built
    run_before = files.run(scoped, run_id)
    out_rec_before = run_before["outputs"][0]
    assert out_rec_before.get("picture") is not None, out_rec_before
    corner_before = out_rec_before["logo"]["placement"]["corner"]
    assert corner_before == "top-right"
    sha_before = out_rec_before["sha256"]

    # 1) Logo-only failure on pass 1 -> $0 recomposite moves logo -> pass 2 clean -> NO quiet_rerender_brief!
    calls: list[int] = []

    def _fake_analyze_rescue(paths, *, system, prompt, schema, record=None, model="gemini-4-argon", max_tokens=4096, thinking="low"):
        calls.append(len(calls) + 1)
        is_first = len(calls) == 1
        return {
            "answer": {
                "headline_seen": "Zero manual chaos",
                "subline_seen": "Verified daily reports",
                "cta_seen": "",
                "domain_seen": "",
                "price_seen": "",
                "steps_seen": [],
                "all_text_seen": ["Zero manual chaos", "Verified daily reports"],
                "logo_present": True,
                "logo_matches_reference": True,
                "added_logo": False,
                "duplicate_text": False,
                "garbled_or_misspelled_text": False,
                "missing_diacritics": False,
                "text_over_product": False,
                "anatomy_ok": True,
                "person_framing_ok": True,
                "logo_collision": is_first,
                "logo_over_person": False,
                "product_present": True,
                "product_is_hero": True,
                "surface_text_clean": True,
                "ad_fills_frame": True,
                "other_brand_shown": False,
                "software_as_object": False,
                "invented_screen_text": False,
                "scene_matches_brand": True,
                "craft_score": 76 if is_first else 89,
                "defects": ["Logo touches card edge"] if is_first else [],
                "fix_suggestion": "Move logo to an open corner" if is_first else "",
            },
            "usage": {"in": 1200, "out": 200},
            "usd": 0.008,
            "finish": "done",
        }

    monkeypatch.setattr(google_provider, "analyze_images", _fake_analyze_rescue)
    est1 = tools.call(ws, "render", {"account": acct_id, "run": run_id, "action": "verify", "critic": True})["critic_estimate"]["digest"]
    ver = tools.call(ws, "render", {
        "account": acct_id, "run": run_id, "action": "verify", "critic": True,
        "approve": {"estimate": est1, "said": "yes"},
    })
    assert ver["ok"] and ver["status"] == "ready", ver
    assert len(calls) == 2, "Expected Pass-1 verify + Pass-2 rescued-corner verify"
    c_out = ver["critic"]["outputs"]["p1-instagram-post-portrait"]
    assert c_out["ship_ok"] is True
    assert c_out["needs_retry"] is False
    assert "quiet_rerender_brief" not in c_out
    assert c_out["logo_rescue"]["applied"] is True
    assert c_out["logo_rescue"]["saved_paid_rerender"] is True
    assert c_out["logo_rescue"]["from_corner"] == "top-right"
    assert c_out["logo_rescue"]["to_corner"] != "top-right"

    run_after = files.run(scoped, run_id)
    out_rec_after = run_after["outputs"][0]
    assert out_rec_after["logo"]["placement"]["corner"] == c_out["logo_rescue"]["to_corner"]
    assert out_rec_after["sha256"] != sha_before
    out_file = scoped.path("runs", run_id, out_rec_after["file"])
    assert files.sha256(out_file) == out_rec_after["sha256"]

    # 2) Mixed failure (garbled text + logo_collision) must NOT trigger $0 logo rescue -> emits quiet_rerender_brief
    mixed_calls: list[int] = []

    def _fake_analyze_mixed(paths, *, system, prompt, schema, record=None, model="gemini-4-argon", max_tokens=4096, thinking="low"):
        mixed_calls.append(1)
        return {
            "answer": {
                "headline_seen": "Zero manual chaoss",
                "subline_seen": "Verified daily reports",
                "cta_seen": "",
                "domain_seen": "",
                "price_seen": "",
                "steps_seen": [],
                "all_text_seen": ["Zero manual chaoss"],
                "logo_present": True,
                "logo_matches_reference": True,
                "added_logo": False,
                "duplicate_text": False,
                "garbled_or_misspelled_text": True,
                "missing_diacritics": False,
                "text_over_product": False,
                "anatomy_ok": True,
                "person_framing_ok": True,
                "logo_collision": True,
                "logo_over_person": False,
                "product_present": True,
                "product_is_hero": True,
                "surface_text_clean": True,
                "ad_fills_frame": True,
                "other_brand_shown": False,
                "software_as_object": False,
                "invented_screen_text": False,
                "scene_matches_brand": True,
                "craft_score": 40,
                "defects": ["Typo in headline", "Logo collision"],
                "fix_suggestion": "Spell 'Zero manual chaos' cleanly",
            },
            "usage": {"in": 1200, "out": 200},
            "usd": 0.008,
            "finish": "done",
        }

    monkeypatch.setattr(google_provider, "analyze_images", _fake_analyze_mixed)
    est2 = tools.call(ws, "render", {"account": acct_id, "run": run_id, "action": "verify", "critic": True})["critic_estimate"]["digest"]
    ver_m = tools.call(ws, "render", {
        "account": acct_id, "run": run_id, "action": "verify", "critic": True,
        "approve": {"estimate": est2, "said": "yes"},
    })
    assert ver_m["ok"], ver_m
    assert len(mixed_calls) == 1, "Non-logo defect must skip $0 logo rescue and escalate straight to quiet_rerender_brief"
    cm_out = ver_m["critic"]["outputs"]["p1-instagram-post-portrait"]
    assert cm_out["needs_retry"] is True
    assert "logo_rescue" not in cm_out
    assert "quiet_rerender_brief" in cm_out
    assert static_compose.is_logo_only_failure(cm_out) is False
