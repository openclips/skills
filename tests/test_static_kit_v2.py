"""Offline tests for ADR-0015 Phase 2: HTML Design System v2, local asset descriptions, PDF carousels, and image-copy alignment."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import host as host_adapter, pictures as pictures_adapter
from core import data, files, frames, static_compose, tools
from core.workspace import Workspace
import tools.validate as validate_tool

NEW_LAYOUTS = (
    "editorial-light",
    "split-editorial",
    "bento-stat",
    "comparison-card",
    "social-proof-card",
    "carousel-cover",
    "carousel-cta",
)


def _make_png(color_bgr: tuple[int, int, int], width: int = 360, height: int = 450, *, noisy_bottom: bool = False) -> bytes:
    img = np.zeros((height, width, 3), dtype=np.uint8)
    img[:, :] = color_bgr
    if noisy_bottom:
        rng = np.random.default_rng(7)
        img[height // 2 :, :] = rng.integers(0, 255, size=(height - height // 2, width, 3), dtype=np.uint8)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_all_new_layouts_pass_static_gate_and_render_both_themes():
    root = Path(__file__).resolve().parent.parent
    assert validate_tool.check_layouts(root) == []

    available = set(data.layouts())
    for slug in NEW_LAYOUTS:
        assert slug in available
        layout_doc = data.layout(slug)
        assert layout_doc is not None
        assert set(frames.grids(layout_doc)) == {"tall", "square", "wide"}

    colours_dark = {"accent": "#2f62f5", "ink": "#10141c", "paper": "#fbfaf7", "theme": "dark"}
    colours_light = {"accent": "#2f62f5", "ink": "#10141c", "paper": "#fbfaf7", "theme": "light"}
    size_rec = frames.size("instagram/post-portrait")
    assert size_rec is not None
    display_rec = data.font("inter-variable")
    assert display_rec is not None

    for slug in NEW_LAYOUTS:
        layout_doc = data.layout(slug)
        assert layout_doc is not None
        words = {
            slot_name: "Sample"
            for slot_name, spec in layout_doc["slots"].items()
            if spec["type"] == "text"
        }
        frame_dark = {
            "id": f"p-{slug}",
            "panel": {"id": "p1", "job": "panel", "layout": slug},
            "size": size_rec,
            "layout": layout_doc,
            "stands": "tall",
            "picture": None,
            "cropped": False,
            "words": words,
            "language": "en",
            "logo": None,
        }
        html_dark = frames.page(frame_dark, colours_dark, {"display": display_rec}, None, None)
        assert "--surface: #10141c;" in html_dark
        assert "--on-surface: #fbfaf7;" in html_dark

        frame_light = {**frame_dark, "panel": {"id": "p1", "job": "panel", "layout": slug, "theme": "light"}}
        html_light = frames.page(frame_light, colours_dark, {"display": display_rec}, None, None)
        assert "--surface: #fbfaf7;" in html_light
        assert "--on-surface: #10141c;" in html_light

        html_board_light = frames.page(frame_dark, colours_light, {"display": display_rec}, None, None)
        assert "--surface: #fbfaf7;" in html_board_light


def test_style_patch_look_theme_roundtrip(tmp_path: Path):
    ws = Workspace(tmp_path / "ws", host_adapter.Local(tmp_path / "ws"))
    acct_id = tools.call(ws, "account", {"action": "create", "name": "Atelier", "language": "en"})["account"]
    fork = tools.call(ws, "style", {"action": "fork", "account": acct_id, "pack": "plain", "name": "Light Board"})
    assert fork["ok"], fork
    board_id = fork["board"]["id"] if isinstance(fork["board"], dict) else fork["board"]

    patched = tools.call(
        ws,
        "style",
        {
            "action": "patch",
            "account": acct_id,
            "board": board_id,
            "look_patch": {"theme": "light", "accent": "#1d4ed8"},
            "reason": "Switch brand board to light editorial polarity",
        },
    )
    assert patched["ok"], patched
    look_tokens, warn = frames.look(ws.for_account(acct_id), board_id)
    assert warn is None
    assert look_tokens["theme"] == "light"
    assert look_tokens["accent"] == "#1d4ed8"


def test_describe_image_local_and_cast_keep_visual_meta(tmp_path: Path):
    light_png = _make_png((235, 240, 245), width=400, height=500, noisy_bottom=True)
    dark_png = _make_png((18, 22, 28), width=500, height=500)

    light_meta = pictures_adapter.describe_image_local(light_png)
    assert light_meta["shape"] == "4:5"
    assert light_meta["stands"] == "tall"
    assert light_meta["polarity"] in ("light", "mixed")
    assert light_meta["calm_zones"]
    assert any(z.startswith("top") for z in light_meta["calm_zones"][:3])
    assert len(light_meta["summary"]) <= 120

    dark_meta = pictures_adapter.describe_image_local(dark_png)
    assert dark_meta["shape"] == "1:1"
    assert dark_meta["stands"] == "square"
    assert dark_meta["polarity"] == "dark"
    assert dark_meta["recommended_theme"] == "dark"

    ws = Workspace(tmp_path / "ws", host_adapter.Local(tmp_path / "ws"))
    acct_id = tools.call(ws, "account", {"action": "create", "name": "Studio", "language": "en"})["account"]
    fork = tools.call(ws, "style", {"action": "fork", "account": acct_id, "pack": "plain", "name": "B"})
    board_id = fork["board"]["id"] if isinstance(fork["board"], dict) else fork["board"]

    photo_path = tmp_path / "hero.png"
    photo_path.write_bytes(light_png)
    keep_out = tools.call(
        ws,
        "cast",
        {
            "action": "keep",
            "account": acct_id,
            "board": board_id,
            "asset": "hero-shot",
            "file": str(photo_path),
            "name": "Hero",
            "what": "product studio shot",
            "rights": "mine",
        },
    )
    assert keep_out["ok"], keep_out
    stored = files.asset(ws.for_account(acct_id), board_id, "hero-shot")
    assert stored is not None
    assert stored["visual_meta"]["stands"] == "tall"
    assert keep_out["asset"]["visual_meta"]["shape"] == "4:5"


def test_images_to_pdf_produces_valid_multipage_pdf():
    slide1 = _make_png((240, 240, 240), width=540, height=675)
    slide2 = _make_png((30, 40, 60), width=540, height=675)
    pdf_bytes = pictures_adapter.images_to_pdf([slide1, slide2])
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert b"/Count 2" in pdf_bytes
    assert b"/DCTDecode" in pdf_bytes
    assert pdf_bytes.rstrip().endswith(b"%%EOF")
    with pytest.raises(ValueError):
        pictures_adapter.images_to_pdf([])


def test_static_verify_checks_post_copy_alignment():
    item = {"id": "img1", "job": "image", "shape": "4:5", "seen": "Product", "composition": {"headline": "Save 20% today"}}
    _sys, prompt, schema = static_compose.build_verify_prompt(
        item,
        brand_name="Acme",
        post_copy="Get 40% off every annual plan this week!",
    )
    assert "ACCOMPANYING POST COPY" in prompt
    assert "copy_aligned_with_post" in schema["properties"]

    verdict = static_compose.interpret_static_verify(
        {
            "headline_seen": "Save 20% today",
            "subline_seen": "",
            "cta_seen": "",
            "domain_seen": "",
            "price_seen": "",
            "steps_seen": [],
            "all_text_seen": ["Save 20% today"],
            "logo_present": False,
            "logo_matches_reference": True,
            "added_logo": False,
            "duplicate_text": False,
            "garbled_or_misspelled_text": False,
            "missing_diacritics": False,
            "text_over_product": False,
            "anatomy_ok": True,
            "person_framing_ok": True,
            "logo_collision": False,
            "logo_over_person": False,
            "logo_aligned_with_layout": True,
            "product_present": True,
            "product_is_hero": True,
            "surface_text_clean": True,
            "ad_fills_frame": True,
            "other_brand_shown": False,
            "software_as_object": False,
            "invented_screen_text": False,
            "scene_matches_brand": True,
            "craft_score": 88,
            "defects": [],
            "fix_suggestion": "",
            "copy_aligned_with_post": False,
            "post_alignment_note": "Image says 20% while post caption says 40%.",
        },
        expected={"headline": "Save 20% today"},
        has_post_copy=True,
    )
    assert verdict["copy_aligned_with_post"] is False
    assert "post_copy_mismatch" in verdict["soft_warnings"]
    assert "20%" in verdict["post_alignment_note"]


def test_multi_slot_html_layouts_pass_plan_check_in_social_post_and_carousel(tmp_path: Path):
    ws = Workspace(tmp_path / "ws", host_adapter.Local(tmp_path / "ws"))
    acct_id = tools.call(ws, "account", {"action": "create", "name": "Deck Lab", "language": "en"})["account"]
    fork = tools.call(ws, "style", {"action": "fork", "account": acct_id, "pack": "plain", "name": "Light"})
    board_id = fork["board"]["id"] if isinstance(fork["board"], dict) else fork["board"]

    # comparison-card (5 required text slots) passes plan check in social-post at $0 (no image generation)
    comp_plan = {
        "version": 1,
        "kind": "static",
        "format": "social-post",
        "board": board_id,
        "sizes": ["linkedin/post-portrait"],
        "items": [
            {
                "id": "p1",
                "job": "panel",
                "layout": "comparison-card",
                "theme": "light",
                "words": [
                    {"as": "headline", "text": "Old way vs *new way*"},
                    {"as": "left_title", "text": "Manual exports"},
                    {"as": "left_body", "text": "Hours lost resizing cards per network."},
                    {"as": "right_title", "text": "HTML Kit v2"},
                    {"as": "right_body", "text": "Zero-cost brand cards built in seconds."},
                ],
            }
        ],
    }
    chk_comp = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": comp_plan})
    assert chk_comp["ok"], chk_comp["errors"]
    assert (chk_comp.get("estimate") or {}).get("total_usd", 0) == 0

    # carousel-cover + bento-stat + carousel-cta (4 text slots) pass plan check in social-carousel at $0
    carousel_plan = {
        "version": 1,
        "kind": "static",
        "format": "social-carousel",
        "board": board_id,
        "sizes": ["linkedin/carousel"],
        "items": [
            {
                "id": "s1",
                "job": "panel",
                "layout": "carousel-cover",
                "theme": "light",
                "words": [
                    {"as": "kicker", "text": "BENCHMARK"},
                    {"as": "headline", "text": "Zero-cost *static* kit"},
                    {"as": "subline", "text": "Measured across 9 social networks."},
                ],
            },
            {
                "id": "s2",
                "job": "panel",
                "layout": "bento-stat",
                "theme": "light",
                "words": [
                    {"as": "kicker", "text": "COST DELTA"},
                    {"as": "stat", "text": "$0.00"},
                    {"as": "headline", "text": "Deterministic *HTML* render"},
                    {"as": "detail", "text": "Brand tokens and bundled fonts with zero AI drift."},
                ],
            },
            {
                "id": "s3",
                "job": "panel",
                "layout": "carousel-cta",
                "theme": "light",
                "words": [
                    {"as": "kicker", "text": "NEXT STEP"},
                    {"as": "headline", "text": "Try the *v2* kit"},
                    {"as": "body", "text": "Full guide inside openclips-core."},
                    {"as": "ask", "text": "Read docs"},
                ],
            },
        ],
    }
    chk_car = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": carousel_plan})
    assert chk_car["ok"], chk_car["errors"]
    assert (chk_car.get("estimate") or {}).get("total_usd", 0) == 0

    # plain-picture (words.max == 0) STILL refuses words even with a multi-slot layout
    bad_plain = {**comp_plan, "format": "plain-picture"}
    chk_plain = tools.call(ws, "plan", {"action": "check", "account": acct_id, "plan": bad_plain})
    assert not chk_plain["ok"]
    assert any(e["class"] == "format" and e["field"] == "items[0].words" for e in chk_plain["errors"])
