"""Regression tests for global static & video craft fixes.

Covers:
- Global static logo alignment (`top-center`/`bottom-center` schema, axis inference, safe-zone header band reserve,
  centered-headline optical placement, monochrome contrast dead-zone fix + soft optical shadow, `logo_aligned_with_layout` verify gate)
- Video bare-caption daylight legibility + flush canvas-edge scrim (`--cap-bot` / `--cap-top`, zero floating dark band)
- Native end-frame safe-box clearance (never hiding under 9:16 platform UI) + end-sheet long-URL stacking + `\n` -> `<br/>`
- Automatic WCAG luminance lift on dark-surface accent highlights (`.serif-em` / `_vivid_dark_highlight`)
- Smarter Rule 8f threshold (`<= 14` for interactive UI mockup scenes, strict `<= 5` for editorial/explainer screens)
- Critic style-pack lineage resolution from forked boards' `derived_from`
- `spelled()` spaced currency & percent symbol preservation (`1.600 €`, `60 %`)
"""
from __future__ import annotations

import cv2
import numpy as np

from adapters import host as host_adapter, pictures, video_engine
from core import data, files, static_compose, timeline, tools, video_verify
from core.workspace import Workspace


def _make_rgba_logo(rgba: tuple[int, int, int, int], width: int = 240, height: int = 58) -> bytes:
    img = np.zeros((height, width, 4), dtype=np.uint8)
    cv2.rectangle(img, (8, 8), (width - 8, height - 8), (rgba[2], rgba[1], rgba[0], rgba[3]), thickness=-1)
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


def test_panel_schema_and_compose_support_center_logo_slots():
    enum_vals = files.ITEMS["panel"]["properties"]["logo_placement"]["enum"]
    assert "top-center" in enum_vals
    assert "bottom-center" in enum_vals
    assert "top-center" in static_compose.LOGO_CORNERS
    assert "bottom-center" in static_compose.LOGO_CORNERS
    assert "logo_misaligned_with_layout" in static_compose.LOGO_ONLY_DEFECTS


def test_resolve_logo_slot_and_safe_header_band_reserve_in_compose_and_rerender():
    story_item = {
        "id": "st_img",
        "job": "image",
        "shape": "9:16",
        "seen": "Golden-hour architectural courtyard framed symmetrically with calm open sky above.",
        "composition": {
            "headline": "Privatni park *oaza* mira",
            "typography": "Centered crisp sans with serif italic stress word",
        },
    }
    assert static_compose.resolve_logo_slot(story_item, safe_top_pct=13.5) == "top-center"

    prompt = static_compose.build_compose_prompt(
        story_item,
        brand="Park Residence",
        colours={"ink": "#0f2419", "paper": "#f7f5f0", "accent": "#c8a96e"},
        logo_will_composite=True,
        safe_top_pct=13.5,
        safe_bottom_pct=18.75,
    )
    assert "top 23%" in prompt
    assert "vertical axis" in prompt

    rerender = static_compose.build_quiet_rerender_brief(
        story_item,
        brand="Park Residence",
        colours={"ink": "#0f2419", "paper": "#f7f5f0", "accent": "#c8a96e"},
        panel_logo_placement="bottom-center",
        safe_top_pct=13.5,
        safe_bottom_pct=18.75,
    )
    assert "bottom 28%" in rerender

    left_item = {
        "id": "left_img",
        "job": "image",
        "shape": "4:5",
        "seen": "Clean product hero on warm studio linen.",
        "composition": {"headline": "Built to last", "typography": "Left-aligned bold grotesk"},
    }
    assert static_compose.resolve_logo_slot(left_item) == "top-left"
    assert static_compose.resolve_logo_slot(left_item, panel_logo_placement="top-center") == "top-center"


def test_composite_logo_centers_above_centered_headline_and_avoids_monochrome_deadzone_pill():
    # 1080x1920 vertical canvas with mid-bright golden sky (luma ~ 0.29: previous monochrome recolor dead-zone)
    # and a centered headline starting cleanly at y=500 (below the top safe zone [90, 260, 990, 1560])
    canvas = np.full((1920, 1080, 3), (125, 146, 162), dtype=np.uint8)  # warm sky BGR -> rel_lum ~ 0.285
    font = cv2.FONT_HERSHEY_SIMPLEX
    txt = "PRIVATNI PARK MIRA"
    (tw, th), _ = cv2.getTextSize(txt, font, 2.2, 6)
    tx = (1080 - tw) // 2
    cv2.putText(canvas, txt, (tx, 540), font, 2.2, (250, 250, 248), 6, cv2.LINE_AA)
    ok, cbuf = cv2.imencode(".png", canvas)
    assert ok

    light_mono = _make_rgba_logo((250, 250, 250, 255), width=280, height=58)
    _, meta = pictures.composite_logo(
        cbuf.tobytes(),
        light_mono,
        corner="auto",
        safe_box=[90, 260, 990, 1560],
    )
    assert meta["centered_layout"] is True, meta
    assert meta["corner"] == "top-center", meta
    x0, y0, x1, y1 = meta["paste_box"]
    assert abs(((x0 + x1) / 2.0) - 540.0) <= 6.0, meta["paste_box"]
    assert y0 >= 260 and y1 < 490, meta["paste_box"]
    assert meta["pill_box"] is None, f"monochrome logo should recolor cleanly instead of slapping a boxy pill: {meta}"
    assert meta["aid_applied"] in ("recolor-dark", "recolor-light", "soft-shadow", "none"), meta
    assert meta["contrast_ratio"] >= 4.0, meta


def test_static_verify_flags_misaligned_logo_as_logo_only_failure():
    rules = data.static_copy_rules()
    props = rules["verify"]["schema"]["properties"]
    assert "logo_aligned_with_layout" in props
    assert "logo_aligned_with_layout" in rules["verify"]["schema"]["required"]

    base_raw = {
        "headline_seen": "Privatni park oaza mira",
        "subline_seen": "",
        "cta_seen": "",
        "domain_seen": "parkresidence.example",
        "price_seen": "",
        "steps_seen": [],
        "all_text_seen": ["Privatni park oaza mira", "parkresidence.example"],
        "logo_present": True,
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
        "logo_aligned_with_layout": False,
        "product_present": True,
        "product_is_hero": True,
        "surface_text_clean": True,
        "ad_fills_frame": True,
        "other_brand_shown": False,
        "software_as_object": False,
        "invented_screen_text": False,
        "scene_matches_brand": True,
        "craft_score": 76.0,
        "defects": ["Logo floats off-axis in top-right above centered headline"],
        "fix_suggestion": "Center logo above headline",
    }
    verdict = static_compose.interpret_static_verify(
        base_raw,
        expected={"headline": "Privatni park *oaza* mira"},
        logo_expected=True,
        logo_composited=True,
        logo_paste_trustworthy=True,
    )
    assert verdict["ship_ok"] is False
    assert verdict["never_ship_reasons"] == ["logo_misaligned_with_layout"]
    assert static_compose.is_logo_only_failure(verdict) is True

    # Legacy mocks omitting `logo_aligned_with_layout` stay compatible
    legacy_raw = {k: v for k, v in base_raw.items() if k != "logo_aligned_with_layout"}
    verdict_legacy = static_compose.interpret_static_verify(
        legacy_raw,
        expected={"headline": "Privatni park *oaza* mira"},
        logo_expected=True,
        logo_composited=True,
        logo_paste_trustworthy=True,
    )
    assert verdict_legacy["ship_ok"] is True


def test_render_marked_html_preserves_newlines_and_wcag_accent_contrast():
    assert video_engine._render_marked_html("Jedan ERP.\nWebshop za *7 dana*.") == (
        'Jedan ERP.<br/>Webshop za <em class="serif-em">7 dana.</em>'
    )
    assert video_engine._render_marked_html("Line one\r\n*Line two*") == (
        'Line one<br/><em class="serif-em">Line two</em>'
    )

    # Gold stays vivid gold
    gold_hi = video_engine._vivid_dark_highlight("#d99b26", bg_hex="#0c0d10")
    assert int(gold_hi[1:3], 16) >= 240 and int(gold_hi[5:7], 16) <= 65

    # Deep crimson on dark navy lifts to >= 5.5:1 WCAG contrast
    red_hi = video_engine._vivid_dark_highlight("#f52124", bg_hex="#0a2540")
    navy_lum = video_engine._srgb_rel_lum_hex("#0a2540")
    red_lum = video_engine._srgb_rel_lum_hex(red_hi)
    assert navy_lum is not None and red_lum is not None
    assert video_engine._wcag_contrast_ratio(red_lum, navy_lum) >= 5.5, (red_hi, red_lum, navy_lum)

    # Deep cobalt on near-black lifts to >= 5.5:1 WCAG contrast
    blue_hi = video_engine._vivid_dark_highlight("#1d4ed8", bg_hex="#0c0d10")
    dark_lum = video_engine._srgb_rel_lum_hex("#0c0d10")
    blue_lum = video_engine._srgb_rel_lum_hex(blue_hi)
    assert dark_lum is not None and blue_lum is not None
    assert video_engine._wcag_contrast_ratio(blue_lum, dark_lum) >= 5.5, blue_hi

    # Auto CTA button ink: crisp white on saturated red/blue, crisp dark ink on bright gold
    assert video_engine._auto_on_accent("#f52124") == "#ffffff"
    assert video_engine._auto_on_accent("#1d4ed8") == "#ffffff"
    assert video_engine._auto_on_accent("#d99b26") == "#0c0d10"


def test_bare_caption_scrim_edge_anchor_safe_end_frame_and_long_url_stacking():
    tl = {
        "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [90, 250, 990, 1500]},
        "duration_s": 12.0,
        "surface": "dark",
        "palette": {"ink": "#0a2540", "paper": "#f8fafc", "accent": "#f52124"},
        "tracks": {
            "visuals": [],
            "beats": [],
            "captions": [
                {"start": 0.5, "end": 3.0, "text": "Novi *webshop* odmah", "ground": "none", "stress": "accent", "y": 1360},
                {"start": 3.5, "end": 6.0, "text": "Gornji *tekst*", "ground": "none", "stress": "accent", "y": 320},
            ],
            "end_card": {
                "enabled": True,
                "mode": "rising_sheet",
                "start": 8.5,
                "duration_s": 3.5,
                "headline": "Jedan ERP.\nWebshop za *7 dana*.",
                "cta": "Poručite odmah",
                "url": "novaerp.example/me/e-commerce",
            },
        },
    }
    html_out = video_engine._build_hyperframes_html(tl)

    # 1. Bare caption scrim anchors dynamically via --cap-bot / --cap-top (no floating 161px cut-off band)
    assert "--cap-bot:533px" in html_out
    assert "--cap-top:288px" in html_out
    assert "bottom: calc(-1 * var(--cap-bot));" in html_out
    assert "top: calc(-1 * var(--cap-top));" in html_out
    assert "rgba(0, 0, 0, 0.64) 0%, rgba(0, 0, 0, 0.34) 55%" in html_out

    # 2. Native end-frame honors 9:16 safe box (bottom >= 420px above edge, top >= 250px from edge)
    assert ".end-frame.anchor-bottom .frame-stack { top: auto; bottom: 442px; }" in html_out
    assert ".frame-stack { position: absolute; left: 8%; right: 8%; top: 266px;" in html_out
    assert ".end-pill { position: absolute; left: 6.5%; right: 6.5%; bottom: 442px;" in html_out

    # 3. End sheet honors `\n`, stacks long URL cleanly with nowrap, uses dark-safe `.serif-em` and `var(--on-accent)`
    assert 'Jedan ERP.<br/>Webshop za <em class="serif-em">7 dana.</em>' in html_out
    assert 'class="end-row end-row-stack"' in html_out
    assert "white-space: nowrap; overflow-wrap: normal;" in html_out
    assert "color: var(--hi-dark);" in html_out
    assert ".surface-light .serif-em { color: var(--accent); }" in html_out
    assert "color: var(--on-accent);" in html_out


def test_rule_8f_allows_interactive_ui_mockups_up_to_14_and_keeps_explainers_strict_5(tmp_path):
    ws = Workspace(tmp_path, host_adapter.Local(tmp_path))

    # Interactive product UI scene with 12 visible text elements -> allowed (<= 14)
    ui_path = tmp_path / "ui_scene.html"
    ui_path.write_text(
        '<div class="ui-window">'
        + "".join(f"<span>Item {i}</span>" for i in range(11))
        + "<button>Poručite odmah</button></div>",
        encoding="utf-8",
    )
    # Overcrowded UI scene with 16 visible text elements -> flagged (> 14)
    ui_busy_path = tmp_path / "ui_busy.html"
    ui_busy_path.write_text(
        '<div data-ui-mockup="true">' + "".join(f"<p>Row {i}</p>" for i in range(16)) + "</div>",
        encoding="utf-8",
    )
    # Plain explainer screen with 7 visible text elements -> still strictly flagged (> 5)
    explainer_path = tmp_path / "explainer.html"
    explainer_path.write_text(
        '<div class="stage">' + "".join(f"<p>Metric {i}</p>" for i in range(7)) + "</div>",
        encoding="utf-8",
    )

    tl = {
        "tracks": {
            "beats": [
                {"id": "b_ui_ok", "scene": "ui_scene.html"},
                {"id": "b_ui_busy", "scene": "ui_busy.html"},
                {"id": "b_explainer", "scene": "explainer.html"},
            ]
        }
    }
    warns = video_verify.lint_timeline_craft(ws, "film-test", tl)
    assert not any("b_ui_ok" in w for w in warns), warns
    assert any("b_ui_busy" in w and "> 14" in w for w in warns), warns
    assert any("b_explainer" in w and "> 5" in w for w in warns), warns


def test_spelled_preserves_spaced_currency_and_percent_symbols():
    def _w(toks: list[str]) -> list[dict]:
        return [{"word": t, "start": i * 0.4, "end": (i + 1) * 0.4} for i, t in enumerate(toks)]

    # Digits + spoken currency word
    res1 = timeline.spelled(_w(["Samo", "1600", "eura", "plus", "PDV"]), "Samo 1.600 € plus PDV.")
    assert [w["word"] for w in res1] == ["Samo", "1.600 €", "plus", "PDV."]

    # Full spoken BHS numerals + currency word
    res2 = timeline.spelled(
        _w(["Samo", "hiljadu", "šeststo", "eura", "plus", "PDV"]),
        "Samo 1.600 € plus PDV.",
    )
    assert [w["word"] for w in res2] == ["Samo", "1.600 €", "plus", "PDV."]

    # ASR already emitted spaced symbol token
    res3 = timeline.spelled(_w(["Samo", "1.600", "€", "plus", "PDV"]), "Samo 1.600 € plus PDV.")
    assert [w["word"] for w in res3] == ["Samo", "1.600 €", "plus", "PDV."]

    # Spaced percent at end of sentence
    res4 = timeline.spelled(_w(["Popust", "do", "šezdeset", "posto"]), "Popust do 60 %.")
    assert [w["word"] for w in res4] == ["Popust", "do", "60 %."]


def test_critic_resolves_style_slug_from_forked_board_derived_from(tmp_path, monkeypatch):
    from core import accounts, render_ops

    ws = Workspace(tmp_path, host_adapter.Local(tmp_path))
    acct, _ = accounts.create(ws.top, name="Emerald Test", language="sr", dialect="ijekavian")
    scoped = ws.for_account(acct["id"])
    forked = tools.call(ws, "style", {"action": "fork", "account": acct["id"], "pack": "cinematic-showcase", "name": "EG Board"})
    board_id = forked["board"]["id"]
    bdoc = files.board(scoped, board_id)
    # Forked boards store `style: "plain"` in board.json while keeping true pack lineage in lineage.json / style.md
    assert bdoc.get("style") == "plain"

    run_id = "r_1234abcd"
    run_dir = scoped.path(f"runs/{run_id}")
    (run_dir / "out").mkdir(parents=True, exist_ok=True)
    mp4_path = run_dir / "out" / "film-instagram-reel.mp4"
    mp4_path.write_bytes(b"\x00" * 64)
    files.save_plan(scoped, run_id, {
        "version": 1,
        "kind": "video",
        "format": "instagram-reel",
        "board": board_id,
        "sizes": ["instagram/reel"],
        "items": [],
        "language": "sr",
    })
    files.save_run(scoped, {
        "version": 1,
        "id": run_id,
        "estimate": {
            "digest": "0" * 64,
            "plan": "0" * 64,
            "board": {"id": board_id},
            "total_usd": 0.0,
            "to_pay_usd": 0.0,
            "rows": [],
            "leaves": [],
        },
        "takes": [],
        "video_outputs": [{
            "id": "film-instagram-reel",
            "size": "instagram/reel",
            "file": "out/film-instagram-reel.mp4",
            "sha256": files.sha256(mp4_path),
            "bytes": 64,
            "width": 1080,
            "height": 1920,
            "duration_s": 10.0,
            "fps": 30,
            "engine": "hyperframes",
            "version": "1.0",
            "reason": "test",
            "fallback": False,
            "timeline": "edit/timeline.json",
            "from": "0" * 64,
            "at": "2026-12-07T00:00:00Z",
        }],
        "outputs": [],
        "by": "local",
        "at": "2026-12-07T00:00:00Z",
    })
    files.save_manifest(scoped, run_id, {"version": 1, "rows": []})

    seen_styles: list[str] = []
    monkeypatch.setattr(
        video_verify,
        "measure_output",
        lambda *_a, **_kw: ([{"check": "size", "output": "film-instagram-reel", "status": "ok", "got": [1080, 1920], "limit": [1080, 1920], "fix": ""}], [], [], []),
    )
    monkeypatch.setattr(
        render_ops.critic_adapter,
        "critique_render",
        lambda _p, **kw: (seen_styles.append(kw.get("style_slug", "")) or {"verdict": "pass", "score": 8.5}),
    )

    out = render_ops.verify(scoped, {"run": run_id, "critic": True, "critic_modes": ["visual"]})
    assert out["status"] == "ready"
    assert seen_styles == ["cinematic-showcase"]
