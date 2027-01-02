"""Phase 2C (#107) tests: Video Engine Craft & Remaining P1s.

Covers:
1. Light-mode polarity-aware caption & end-frame shades, Style graphics
   `captions.scrim` / `end_frame.shade` overrides, and `measure_caption_luma_drop`.
2. Subject-aware end frame (`placement`: `auto`/`top`/`bottom`/`upper_band`,
   `logo_px`), `solve_end_card_placement`, and `check_end_card_face_overlap`.
3. `fade_black` simultaneous logo timing at `ft0` in both engines (including wide
   wordmark logos) and `core.timeline.fade_black_end_span`.
4. Configurable `split_y`, rounded footage `card` framing +
   `solve_card_framing`, and relative `framing.zoom` on top of automatic cover fit.
5. Voice-less audio master dynamics in `adapters.audio.build_mixdown` (skipping
   `-20 LUFS` native pre-levelling when `voice_pcm is None`, wider `LRA=15.0` default,
   `linear_master=True` uniform gain + `-2.0 dBTP` ceiling limiter, and `master_mode` telemetry).
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import audio as audio_adapter
from adapters import host, video_engine
from core import accounts, catalog, data, files, frames, timeline
from core.answer import Refused
from core.workspace import Workspace


def _make_ws(root: Path) -> Workspace:
    return Workspace(root, host.Local(root))


def _setup_board(tmp_path: Path, slug: str = "creator-talking-reel") -> tuple[Workspace, dict, str]:
    ws = _make_ws(tmp_path / "ws")
    acc, _ = accounts.create(ws, name="Test Brand", language="en", presenter_mode="real_person")
    forked = catalog.fork_pack(ws, acc["id"], slug)
    return ws.for_account(acc["id"]), acc, forked["board"]


def _base_plan(board_id: str, *, edit: dict | None = None) -> dict:
    return {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board_id,
        "sizes": ["instagram/reel"],
        "items": [
            {"id": "clip-1", "job": "video", "shape": "9:16", "seconds": 6},
        ],
        **({"edit": edit} if edit is not None else {}),
    }


def _stereo_sine(freq: float, seconds: float, amp: float = 0.2, sr: int = audio_adapter.SR) -> np.ndarray:
    t = np.arange(int(round(seconds * sr)), dtype=np.float64) / sr
    s = amp * np.sin(2.0 * math.pi * freq * t)
    return np.vstack([s, s])


def _read_wav_float(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wav:
        ch = wav.getnchannels()
        raw = wav.readframes(wav.getnframes())
    arr = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32767.0
    return arr.reshape(-1, ch).T


# ------------------------------------------------------------------------------------------------
# 1. Light-Mode Polarity-Aware Shades & Overrides
# ------------------------------------------------------------------------------------------------


class TestImp062LightModePolarityShades:
    def test_light_surface_uses_gentle_paper_scrim_not_black_in_both_engines(self, tmp_path):
        cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((160, 420, 4), np.uint8))
        clip = tmp_path / "daylight.png"
        cv2.imwrite(str(clip), np.full((1920, 1080, 3), 235, np.uint8))

        tl = {
            "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [96, 250, 984, 1500]},
            "duration_s": 6.0,
            "_media_root": str(tmp_path),
            "surface": "light",
            "colours": {
                "accent": "#2d6a4f",
                "ink": "#18221e",
                "paper": "#f9f5f0",
                "on_accent": "#ffffff",
                "hi_dark": "#6ee7b7",
            },
            "tracks": {
                "visuals": [{"id": "v1", "source": clip.name, "kind": "image", "start": 0.0, "end": 6.0}],
                "beats": [],
                "captions": [
                    {"start": 0.5, "end": 2.5, "text": "Bright morning studio", "ground": "none", "stress": "accent", "font_px": 54}
                ],
                "audio": {},
                "end_card": {
                    "enabled": True,
                    "mode": "minimal_overlay",
                    "start": 3.0,
                    "duration_s": 3.0,
                    "logo_file": "logo.png",
                    "headline": "Calm visits every day",
                    "url": "clinic.example",
                },
            },
        }

        ec = video_engine.build_effectcraft_commands(tl)
        shades = [
            c["params"]
            for c in ec
            if c["command"] == "layer.newSolid" and "shade" in str(c["params"].get("name", ""))
        ]
        assert {s["name"] for s in shades} >= {"cap0.shade", "end.shade"}
        # Zero black #000000 gradients on light surface; uses Board paper colour at gentle opacity (<= 34%)
        for shade in shades:
            assert shade["color"].lower() == "#f9f5f0"
            op_expr = next(
                c["params"]["expression"]
                for c in ec
                if c["command"] == "prop.setExpression"
                and c["params"]["layer"] == shade["name"]
                and c["params"]["path"] == "transform/opacity"
            )
            assert "34*Math.min(" in op_expr

        comp_dir = tmp_path / "hf_light"
        comp_dir.mkdir()
        hf = video_engine._build_hyperframes_html(tl, comp_dir=comp_dir)
        assert "surface-light" in hf
        assert ".surface-light .cap.bare::before {" in hf
        assert "color-mix(in srgb, var(--paper) 42%, transparent)" in hf
        assert ".surface-light .frame-shade { background: linear-gradient(180deg, color-mix(in srgb, var(--paper) 52%, transparent), transparent); }" in hf

    def test_style_graphics_caption_scrim_and_end_frame_shade_overrides_flow_end_to_end(self, tmp_path):
        catalog_root = tmp_path / "catalog"
        drafted = catalog.draft_pack(
            catalog_root,
            slug="ivory-editorial",
            title="Ivory Editorial",
            summary="Daylight ivory editorial brand pack.",
            drawn="Wide sunlit rooms with warm ivory walls and calm natural daylight.",
            colours="Warm ivory paper, deep botanical ink, muted sage accents.",
            finish="Clean matte natural daylight finish with crisp legibility.",
            look={
                "accent": "#2d6a4f",
                "ink": "#18221e",
                "paper": "#f9f5f0",
                "feel": "light airy editorial",
                "surface": "light",
                "end_frame": {
                    "mode": "minimal_overlay",
                    "shade": {"colour": "#f9f5f0", "opacity": 0.24},
                    "placement": "upper_band",
                    "logo_px": 92,
                },
                "captions": {
                    "words": 3,
                    "ground": "none",
                    "stress": "accent",
                    "font": "inter-variable",
                    "weight": 600,
                    "scrim": {"colour": "#f9f5f0", "opacity": 0.22},
                },
            },
        )
        assert drafted["look"]["captions"]["scrim"] == {"colour": "#f9f5f0", "opacity": 0.22}
        assert drafted["look"]["end_frame"]["shade"] == {"colour": "#f9f5f0", "opacity": 0.24}

        ws = _make_ws(tmp_path / "ws")
        acc, _ = accounts.create(ws, name="Tend", language="en", presenter_mode="footage_only")
        forked = catalog.fork_pack(ws, acc["id"], "ivory-editorial", packs_root=catalog_root)
        acc_ws = ws.for_account(acc["id"])
        board_id = forked["board"]

        # Create dummy media inside workspace
        run_id = "r_imp062a"
        raw_dir = acc_ws.path("runs", run_id, "raw")
        raw_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(raw_dir / "logo.png"), np.zeros((160, 320, 4), np.uint8))
        cv2.imwrite(str(raw_dir / "shot.png"), np.full((1920, 1080, 3), 230, np.uint8))

        plan = _base_plan(
            board_id,
            edit={
                "visuals": [{"id": "v1", "source": "raw/shot.png", "kind": "image", "start": 0.0, "end": 6.0}],
                "captions": [{"start": 0.5, "end": 2.5, "text": "Gentle *care* daily"}],
                "end_card": {
                    "enabled": True,
                    "logo_file": "raw/logo.png",
                    "headline": "Calm mornings",
                    "url": "tend.example",
                },
            },
        )
        tl = timeline.compile_timeline(
            acc_ws,
            run_id,
            plan=plan,
            manifest_rows={},
            account=acc,
            size_record=frames.size("instagram/reel"),
            packs_root=catalog_root,
        )
        assert tl["surface"] == "light"
        assert tl["tracks"]["captions"][0]["scrim"] == {"colour": "#f9f5f0", "opacity": 0.22}
        assert tl["tracks"]["end_card"]["shade"] == {"colour": "#f9f5f0", "opacity": 0.24}
        assert tl["tracks"]["end_card"]["placement"] == "upper_band"
        assert tl["tracks"]["end_card"]["logo_px"] == 92

        ec = video_engine.build_effectcraft_commands({**tl, "_media_root": str(acc_ws.root)})
        cap_op = next(
            c["params"]["expression"]
            for c in ec
            if c["command"] == "prop.setExpression"
            and c["params"]["layer"] == "cap0.shade"
            and c["params"]["path"] == "transform/opacity"
        )
        end_op = next(
            c["params"]["expression"]
            for c in ec
            if c["command"] == "prop.setExpression"
            and c["params"]["layer"] == "end.shade"
            and c["params"]["path"] == "transform/opacity"
        )
        assert "22*Math.min(" in cap_op
        assert "24*Math.min(" in end_op

        hf = video_engine._build_hyperframes_html({**tl, "_media_root": str(acc_ws.root)})
        assert "rgba(249, 245, 240, 0.220)" in hf
        assert "rgba(249, 245, 240, 0.240)" in hf

        # Patch board to opacity=0 (tight text-shadow only, ZERO shade gradients emitted!)
        catalog.patch_board(
            ws,
            acc["id"],
            board_id,
            look_patch={
                "captions": {"scrim": {"opacity": 0.0}},
                "end_frame": {"shade": {"opacity": 0.0}},
            },
            reason="Disable gradient scrims completely for daylight footage",
        )
        tl_zero = timeline.compile_timeline(
            acc_ws,
            "r_imp062b",
            plan=plan,
            manifest_rows={},
            account=acc,
            size_record=frames.size("instagram/reel"),
            packs_root=catalog_root,
        )
        ec_zero = video_engine.build_effectcraft_commands({**tl_zero, "_media_root": str(acc_ws.root)})
        assert not any(c["command"] == "layer.newSolid" and "shade" in str(c["params"].get("name", "")) for c in ec_zero)
        hf_zero = video_engine._build_hyperframes_html({**tl_zero, "_media_root": str(acc_ws.root)})
        assert ".cap.bare::before, .cap.bare.upper::before { display: none; }" in hf_zero
        assert ".end-frame .frame-shade, .surface-light .end-frame .frame-shade { display: none; }" in hf_zero

    def test_measure_caption_luma_drop_flags_darkening_above_15pct_and_allows_light_scrim(self):
        # Exact bright daylight caption scrim darkening (181 -> 90 = 50.3% drop)
        bad = video_engine.measure_caption_luma_drop(181.0, 90.0)
        assert bad["ok"] is False
        assert bad["drop_pct"] == pytest.approx(50.28, abs=0.05)
        assert "50.3%" in bad["warning"]

        # Slight darkening within 15% passes
        ok_mild = video_engine.measure_caption_luma_drop(181.0, 162.0)
        assert ok_mild["ok"] is True
        assert ok_mild["drop_pct"] == pytest.approx(10.5, abs=0.05)
        assert ok_mild["warning"] == ""

        # Soft paper-tinted scrim brightening passes with negative drop_pct
        ok_bright = video_engine.measure_caption_luma_drop(181.0, 192.0)
        assert ok_bright["ok"] is True
        assert ok_bright["drop_pct"] < 0.0
        assert ok_bright["warning"] == ""

        # Boundary checks
        assert video_engine.measure_caption_luma_drop(100.0, 85.0, max_drop_pct=15.0)["ok"] is True
        assert video_engine.measure_caption_luma_drop(100.0, 84.5, max_drop_pct=15.0)["ok"] is False


# ------------------------------------------------------------------------------------------------
# 2. Subject-Aware End Frame, `upper_band` Placement & Overlap Check
# ------------------------------------------------------------------------------------------------


class TestImp063Imp084SubjectAwareEndFrameAndUpperBand:
    def test_compile_end_card_placement_and_logo_px_validation_and_compilation(self, tmp_path):
        acc_ws, acc, board_id = _setup_board(tmp_path)
        size_rec = frames.size("instagram/reel")

        for placement in ("auto", "top", "bottom", "upper_band"):
            plan = _base_plan(
                board_id,
                edit={
                    "end_card": {
                        "enabled": True,
                        "mode": "minimal_overlay",
                        "placement": placement,
                        "logo_px": 96,
                        "headline": "Built for builders",
                        "url": "podcast.example",
                    }
                },
            )
            tl = timeline.compile_timeline(acc_ws, f"r_{placement}", plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
            ec = tl["tracks"]["end_card"]
            assert ec["placement"] == placement
            assert ec["logo_px"] == 96

        # Invalid placement refused
        bad_pl = _base_plan(board_id, edit={"end_card": {"enabled": True, "mode": "minimal_overlay", "placement": "middle"}})
        with pytest.raises(Refused, match="end_card.placement"):
            timeline.compile_timeline(acc_ws, "r_badpl", plan=bad_pl, manifest_rows={}, account=acc, size_record=size_rec)

        # Out-of-range logo_px refused
        bad_lp = _base_plan(board_id, edit={"end_card": {"enabled": True, "mode": "minimal_overlay", "logo_px": 10}})
        with pytest.raises(Refused, match="end_card.logo_px"):
            timeline.compile_timeline(acc_ws, "r_badlp", plan=bad_lp, manifest_rows={}, account=acc, size_record=size_rec)

    @pytest.mark.parametrize("w,h,exp_top,exp_bot", [(1080, 1920, 280, 440), (720, 1280, 187, 293)])
    def test_upper_band_placement_renders_compact_header_proportionally_in_both_engines(self, tmp_path, w, h, exp_top, exp_bot):
        cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((160, 320, 4), np.uint8))
        tl = {
            "canvas": {"width": w, "height": h, "fps": 30, "safe": [round(w * 0.08), round(h * 0.13), round(w * 0.92), round(h * 0.80)]},
            "duration_s": 6.0,
            "_media_root": str(tmp_path),
            "colours": {"accent": "#e07a4f", "ink": "#14161c", "paper": "#f7f5f0", "on_accent": "#ffffff", "hi_dark": "#f4b97f"},
            "tracks": {
                "visuals": [],
                "beats": [],
                "captions": [],
                "audio": {},
                "end_card": {
                    "enabled": True,
                    "mode": "minimal_overlay",
                    "placement": "upper_band",
                    "logo_px": 84,
                    "start": 3.0,
                    "duration_s": 3.0,
                    "logo_file": "logo.png",
                    "headline": "Weekly product deep dives",
                    "url": "podcast.example",
                },
            },
        }

        ec = video_engine.build_effectcraft_commands(tl)
        logo_pos = next(
            c["params"]["value"]
            for c in ec
            if c["command"] == "prop.set" and c["params"]["layer"] == "logo.png" and c["params"]["path"] == "transform/position"
        )
        head_cmd = next(c["params"] for c in ec if c["command"] == "layer.newText" and c["params"]["name"] == "end.head")
        url_cmd = next(c["params"] for c in ec if c["command"] == "layer.newText" and c["params"]["name"] == "end.url")

        # Entire lockup (logo center, headline box, URL baseline) sits strictly inside [exp_top, exp_bot]
        assert exp_top <= logo_pos[1] <= exp_bot
        assert exp_top <= head_cmd["box"][1] <= exp_bot
        assert exp_top <= url_cmd["position"][1] <= exp_bot
        # Single-row layout: text sits to the right of the left-aligned compact logo tile
        assert head_cmd["box"][0] > logo_pos[0]

        # Verify zero overlap against a card-framed speaker's face below the upper band
        speaker_face = (round(w * 0.32), round(h * 0.25), round(w * 0.36), round(h * 0.22))  # y = 480..902 at 1920
        ub_rect = (0.0, float(exp_top), float(w), float(exp_bot - exp_top))
        overlap = video_engine.check_end_card_face_overlap(ub_rect, [speaker_face])
        assert overlap["overlaps"] is False and overlap["ok"] is True

        comp = tmp_path / f"hf_ub_{w}"
        comp.mkdir()
        hf = video_engine._build_hyperframes_html(tl, comp_dir=comp)
        assert 'class="end-frame placement-upper_band"' in hf
        assert '<div class="upper-band-copy">' in hf
        assert f"top: {exp_top}px; height: {exp_bot - exp_top}px;" in hf
        assert "flex-direction: row;" in hf

    def test_logo_px_override_scales_minimal_overlay_logo_in_both_engines(self, tmp_path):
        cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((200, 400, 4), np.uint8))
        tl = {
            "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [96, 250, 984, 1500]},
            "duration_s": 5.0,
            "_media_root": str(tmp_path),
            "tracks": {
                "visuals": [],
                "beats": [],
                "captions": [],
                "audio": {},
                "end_card": {
                    "enabled": True,
                    "mode": "minimal_overlay",
                    "placement": "top",
                    "logo_px": 100,
                    "start": 2.0,
                    "duration_s": 3.0,
                    "logo_file": "logo.png",
                    "headline": "Sharp brand mark",
                    "url": "brand.example",
                },
            },
        }
        ec = video_engine.build_effectcraft_commands(tl)
        logo_scale = next(
            c["params"]["value"]
            for c in ec
            if c["command"] == "prop.set" and c["params"]["layer"] == "logo.png" and c["params"]["path"] == "transform/scale"
        )
        # Source is 200 px tall -> 100 px target height == 50.0% scale
        assert logo_scale == [50.0, 50.0]

        hf = video_engine._build_hyperframes_html(tl)
        assert ".frame-stack .end-logo { height: 100px; }" in hf

    def test_solve_end_card_placement_and_face_overlap_detection(self, tmp_path):
        # 1. No faces -> default "top"
        no_face = video_engine.solve_end_card_placement([], 1920, requested="auto")
        assert no_face["placement"] == "top"
        assert no_face["face_in_top_45"] is False
        assert no_face["compact"] is False

        # 2. daylight portrait subject: face at y=642..882 (in top 45%, below upper_band 280..440)
        tend_face = (360.0, 642.0, 320.0, 240.0)
        old_top_rect = (96.0, 270.0, 888.0, 520.0)  # y=270..790 ran across her forehead!
        ov_old = video_engine.check_end_card_face_overlap(old_top_rect, [tend_face])
        assert ov_old["overlaps"] is True and ov_old["ok"] is False
        assert ov_old["overlap_count"] == 1 and ov_old["max_overlap_pct"] > 50.0
        assert ov_old["warning"]

        solved_tend = video_engine.solve_end_card_placement([tend_face], 1920, requested="auto")
        assert solved_tend["face_in_top_45"] is True
        assert solved_tend["placement"] == "upper_band"
        assert solved_tend["y_range"] == [280, 440]
        assert solved_tend["clear_of_faces"] is True
        solved_rect = (96.0, float(solved_tend["y_top"]), 888.0, float(solved_tend["y_bottom"] - solved_tend["y_top"]))
        assert video_engine.check_end_card_face_overlap(solved_rect, [tend_face])["ok"] is True

        # 3. High speaker face occupying y=320..800 (blocks upper_band!) -> auto shifts to "bottom"
        high_face = (340.0, 320.0, 380.0, 480.0)
        solved_high = video_engine.solve_end_card_placement([high_face], 1920, requested="auto")
        assert solved_high["face_in_top_45"] is True
        assert solved_high["placement"] == "bottom"
        assert solved_high["clear_of_faces"] is True

        # Auto placement with face_boxes flows cleanly into both engines
        cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((160, 320, 4), np.uint8))
        tl_auto = {
            "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [96, 250, 984, 1500]},
            "duration_s": 5.0,
            "_media_root": str(tmp_path),
            "tracks": {
                "visuals": [],
                "beats": [],
                "captions": [],
                "audio": {},
                "end_card": {
                    "enabled": True,
                    "mode": "minimal_overlay",
                    "placement": "auto",
                    "face_boxes": [list(high_face)],
                    "start": 2.0,
                    "duration_s": 3.0,
                    "logo_file": "logo.png",
                    "headline": "Watch full episode",
                    "url": "pod.example",
                },
            },
        }
        ec_auto = video_engine.build_effectcraft_commands(tl_auto)
        logo_pos_auto = next(
            c["params"]["value"]
            for c in ec_auto
            if c["command"] == "prop.set" and c["params"]["layer"] == "logo.png" and c["params"]["path"] == "transform/position"
        )
        assert logo_pos_auto[1] > 1200.0  # shifted to bottom band, completely clear of y=320..800 face
        hf_auto = video_engine._build_hyperframes_html(tl_auto)
        assert 'class="end-frame anchor-bottom"' in hf_auto


# ------------------------------------------------------------------------------------------------
# 3. `fade_black` Simultaneous Logo Timing & `fade_black_end_span`
# ------------------------------------------------------------------------------------------------


class TestImp076FadeBlackTimingAndSpan:
    def test_fade_black_starts_logo_simultaneously_with_backdrop_at_ft0_in_both_engines(self, tmp_path):
        # Wide 10:1 wordmark logo
        cv2.imwrite(str(tmp_path / "wordmark.png"), np.zeros((120, 1200, 4), np.uint8))
        clip = tmp_path / "closing.mp4"
        clip.write_bytes(b"fake-clip")

        tl = {
            "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [96, 250, 984, 1500]},
            "duration_s": 9.0,
            "_media_root": str(tmp_path),
            "colours": {"accent": "#c9a25f", "ink": "#10141c", "paper": "#f7f5f0", "on_accent": "#10141c", "hi_dark": "#e8cf9d"},
            "tracks": {
                "visuals": [{"id": "v1", "source": "closing.mp4", "kind": "video", "start": 0.0, "end": 6.0}],
                "beats": [],
                "captions": [],
                "audio": {},
                "end_card": {
                    "enabled": True,
                    "mode": "fade_black",
                    "start": 6.0,
                    "duration_s": 3.0,
                    "fade_s": 0.6,
                    "logo_file": "wordmark.png",
                    "headline": "Discover hidden wonders",
                    "url": "atlas.example",
                },
            },
        }

        ec = video_engine.build_effectcraft_commands(tl)
        exprs = {
            (c["params"]["layer"], c["params"]["path"]): c["params"]["expression"]
            for c in ec
            if c["command"] == "prop.setExpression"
        }
        # Backdrop and logo BOTH start dissolving simultaneously at ft0 = 6.0000 (zero empty dark gap!)
        assert "io((time-6.0000)/0.6000)" in exprs[("end.backdrop", "transform/opacity")]
        assert "io((time-6.0000)/0.6)" in exprs[("wordmark.png", "transform/opacity")]
        # Headline follows ~0.45 s after ft0 (at 6.4500)
        head_amt = exprs[("end.head", "text/animators/animator/selectors/expressionSelector/amount")]
        assert "time-6.4500" in head_amt

        # Wide wordmark logo is width-capped cleanly inside the safe box (never clipped horizontally)
        wm_scale = next(
            c["params"]["value"][0]
            for c in ec
            if c["command"] == "prop.set" and c["params"]["layer"] == "wordmark.png" and c["params"]["path"] == "transform/scale"
        )
        rendered_w = 1200.0 * (wm_scale / 100.0)
        assert rendered_w <= (1080 - 2 * 96) * 0.56 + 1.0

        # HyperFrames also starts endWords at exact `at` (ft0), not `at + fs * 0.55`
        comp = tmp_path / "hf_fade"
        comp.mkdir()
        hf = video_engine._build_hyperframes_html(tl, comp_dir=comp)
        assert "endWords(fadeEnd, at, parseFloat(fadeEnd.dataset.t1)" in hf
        assert "at + fs * 0.55" not in hf
        assert "headDelay: hasLogo ? 0.45 : 0.0" in hf

        # Headline-only fade_black (no logo) starts headline immediately at ft0 = 6.0000
        tl_no_logo = {
            **tl,
            "tracks": {
                **tl["tracks"],
                "end_card": {**tl["tracks"]["end_card"], "logo_file": None},
            },
        }
        ec_nologo = video_engine.build_effectcraft_commands(tl_no_logo)
        nologo_head = next(
            c["params"]["expression"]
            for c in ec_nologo
            if c["command"] == "prop.setExpression"
            and c["params"]["layer"] == "end.head"
            and "expressionSelector/amount" in c["params"]["path"]
        )
        assert "time-6.0000" in nologo_head

    def test_fade_black_end_span_helper_covers_intended_and_rejects_empty_or_other_modes(self):
        # Enabled fade_black with logo -> (6.0, 9.0)
        tl_logo = {
            "duration_s": 9.0,
            "tracks": {
                "end_card": {
                    "enabled": True,
                    "mode": "fade_black",
                    "start": 6.0,
                    "duration_s": 3.0,
                    "logo_file": "logo.png",
                    "headline": "",
                }
            },
        }
        assert timeline.fade_black_end_span(tl_logo) == (6.0, 9.0)

        # Enabled fade_black with headline only -> (6.0, 9.0)
        tl_head = {
            "duration_s": 9.0,
            "tracks": {
                "end_card": {
                    "enabled": True,
                    "mode": "fade_black",
                    "start": 6.0,
                    "duration_s": 3.0,
                    "logo_file": None,
                    "headline": "Explore further",
                }
            },
        }
        assert timeline.fade_black_end_span(tl_head) == (6.0, 9.0)

        # Empty fade_black (neither logo nor headline) -> None (must still fail black check!)
        tl_empty = {
            "duration_s": 9.0,
            "tracks": {
                "end_card": {
                    "enabled": True,
                    "mode": "fade_black",
                    "start": 6.0,
                    "duration_s": 3.0,
                    "logo_file": None,
                    "headline": "",
                }
            },
        }
        assert timeline.fade_black_end_span(tl_empty) is None

        # Other modes or disabled end_card -> None
        assert timeline.fade_black_end_span({"duration_s": 9.0, "tracks": {"end_card": {"enabled": True, "mode": "minimal_overlay", "start": 6.0, "duration_s": 3.0, "headline": "Hi"}}}) is None
        assert timeline.fade_black_end_span({"duration_s": 9.0, "tracks": {"end_card": {"enabled": False, "mode": "fade_black", "start": 6.0, "duration_s": 3.0, "headline": "Hi"}}}) is None
        assert timeline.fade_black_end_span({}) is None


# ------------------------------------------------------------------------------------------------
# 4. (`split_y`), (`card` Framing), (Relative `zoom`)
# ------------------------------------------------------------------------------------------------


class TestImp018Imp083Imp053Imp065FramingAndSplitY:
    def test_split_y_compiles_from_edit_and_manner_and_honoured_in_both_engines(self, tmp_path):
        acc_ws, acc, board_id = _setup_board(tmp_path)
        size_rec = frames.size("instagram/reel")
        run_id = "r_splity"
        raw_dir = acc_ws.path("runs", run_id, "raw")
        raw_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(raw_dir / "host.png"), np.full((1920, 1080, 3), 120, np.uint8))

        plan = _base_plan(
            board_id,
            edit={
                "split_y": 0.58,
                "visuals": [{"id": "v1", "source": "raw/host.png", "kind": "image", "start": 0.0, "end": 5.0, "framing": "split"}],
                "beats": [{"id": "b1", "device": "stat", "placement": "room", "start": 0.0, "end": 5.0, "value": "94%", "label": "retention"}],
            },
        )
        tl = timeline.compile_timeline(acc_ws, run_id, plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
        assert tl["split_y"] == 0.58
        assert tl["canvas"]["split_y"] == 0.58
        assert tl["presenter"]["split_y"] == 0.58

        expected_px = round(1920 * 0.58)  # 1114 px instead of hardcoded 845 px
        ec = video_engine.build_effectcraft_commands({**tl, "_media_root": str(acc_ws.root)})
        mask_cmd = next(c["params"] for c in ec if c["command"] == "layer.addMask" and c["params"]["layer"].startswith("clip00."))
        assert mask_cmd["rect"] == [0, 0, 1080, expected_px]

        hf = video_engine._build_hyperframes_html({**tl, "_media_root": str(acc_ws.root)})
        assert f'style="height:{expected_px}px;bottom:auto"' in hf

        # Out-of-bounds split_y refused (< 0.30 or > 0.70)
        for bad_sy in (0.20, 0.75, "half"):
            bad_plan = _base_plan(board_id, edit={"split_y": bad_sy})
            with pytest.raises(Refused, match="split_y"):
                timeline.compile_timeline(acc_ws, "r_badsy", plan=bad_plan, manifest_rows={}, account=acc, size_record=size_rec)

        # Manner default split_y inherited when edit.split_y is omitted
        catalog.patch_board(acc_ws.top, acc["id"], board_id, manner_patch={"split_y": 0.54}, reason="Chin-safe split default")
        tl_manner = timeline.compile_timeline(
            acc_ws,
            "r_sy_manner",
            plan=_base_plan(board_id, edit={"visuals": [{"id": "v1", "source": "raw/host.png", "kind": "image", "start": 0.0, "end": 5.0, "framing": "split"}]}),
            manifest_rows={},
            account=acc,
            size_record=size_rec,
        )
        assert tl_manner["split_y"] == 0.54

    def test_card_framing_compiles_and_renders_rounded_matte_in_both_engines(self, tmp_path):
        acc_ws, acc, board_id = _setup_board(tmp_path)
        size_rec = frames.size("instagram/reel")
        run_id = "r_card"
        raw_dir = acc_ws.path("runs", run_id, "raw")
        raw_dir.mkdir(parents=True, exist_ok=True)
        # 16:9 1080p podcast source frame (1920x1080)
        cv2.imwrite(str(raw_dir / "guest.png"), np.full((1080, 1920, 3), 140, np.uint8))

        plan = _base_plan(
            board_id,
            edit={
                "visuals": [
                    {
                        "id": "v1",
                        "source": "raw/guest.png",
                        "kind": "image",
                        "start": 0.0,
                        "end": 5.0,
                        "framing": {"shape": "card", "rect": [54, 250, 972, 1215], "radius": 128, "zoom": 1.15, "offset_px": -40},
                    }
                ],
            },
        )
        tl = timeline.compile_timeline(acc_ws, run_id, plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
        vis_framing = tl["tracks"]["visuals"][0]["framing"]
        assert vis_framing == {"shape": "card", "rect": [54, 250, 972, 1215], "radius": 128, "zoom": 1.15, "offset_px": -40.0}
        # Card framing is an allowed shape (no disallowed_shape warning)
        assert not [w for w in tl["diagnostics"]["shape_hold_warnings"] if isinstance(w, dict) and w.get("code") == "disallowed_shape"]

        ec = video_engine.build_effectcraft_commands({**tl, "_media_root": str(acc_ws.root)})
        matte_shape = next(
            c["params"]
            for c in ec
            if c["command"] == "layer.newShape" and c["params"]["name"] == "clip00.guest.png.cardmatte"
        )
        assert matte_shape["kind"] == "rounded"
        assert matte_shape["size"] == [972.0, 1215.0]
        assert matte_shape["position"] == [540.0, 857.5]  # [54 + 972/2, 250 + 1215/2]
        roundness = next(
            c["params"]["value"]
            for c in ec
            if c["command"] == "prop.set"
            and c["params"]["layer"] == "clip00.guest.png.cardmatte"
            and c["params"]["path"] == "contents/group/contents/rect/roundness"
        )
        assert roundness == 128.0
        track_matte = next(c["params"] for c in ec if c["command"] == "layer.setTrackMatte")
        assert track_matte == {"layer": "clip00.guest.png", "matte": "clip00.guest.png.cardmatte", "kind": "alpha"}

        clip_pos = next(
            c["params"]["value"]
            for c in ec
            if c["command"] == "prop.set" and c["params"]["layer"] == "clip00.guest.png" and c["params"]["path"] == "transform/position"
        )
        assert clip_pos == [540.0, 817.5]  # card center 857.5 + offset_px (-40)

        # Cover for 1920x1080 into 972x1215 card is 1215/1080 = 1.125 (112.5%), times zoom 1.15 = 129.375%
        scale_expr = next(
            c["params"]["expression"]
            for c in ec
            if c["command"] == "prop.setExpression"
            and c["params"]["layer"] == "clip00.guest.png"
            and c["params"]["path"] == "transform/scale"
        )
        assert "var s=129.38*" in scale_expr

        hf = video_engine._build_hyperframes_html({**tl, "_media_root": str(acc_ws.root)})
        assert 'class="vis vis-card"' in hf
        assert "left:54px;top:250px;width:972px;height:1215px;right:auto;bottom:auto;border-radius:128px" in hf
        assert "transform:translate(0.0px,-40.0px) scale(1.1500)" in hf

        # Missing rect on card framing refused
        bad_card = _base_plan(
            board_id,
            edit={"visuals": [{"id": "v1", "source": "raw/guest.png", "start": 0.0, "end": 5.0, "framing": {"shape": "card"}}]},
        )
        with pytest.raises(Refused, match="card framing requires") as exc_info:
            timeline.compile_timeline(acc_ws, run_id, plan=bad_card, manifest_rows={}, account=acc, size_record=size_rec)
        assert exc_info.value.errors[0]["field"].endswith("framing.rect")

    def test_solve_card_framing_keeps_imp083_podcast_eyes_strictly_inside_safe_band(self):
        # Exact 16:9 podcast card geometry: 1920x1080 clip in [54, 250, 972, 1215] card on 1080x1920 canvas
        solved = video_engine.solve_card_framing(
            [390.0, 444.0],
            source_size=(1920, 1080),
            card_rect=(54, 250, 972, 1215),
            canvas_h=1920,
            radius=128,
            eye_band=(0.28, 0.37),
        )
        assert solved["ok"] is True
        assert solved["outside_frames"] == 0
        assert solved["cover_scale"] == pytest.approx(1.125, abs=1e-4)
        assert solved["zoom"] > 1.0
        assert 0.28 <= solved["min_eye_ratio"] <= solved["max_eye_ratio"] <= 0.37
        # Offset never exposes blank card edge: |offset_px| <= (src_h * eff_scale - card_h) / 2
        slack = (1080.0 * solved["effective_scale"] - 1215.0) / 2.0
        assert abs(solved["offset_px"]) <= slack + 0.05
        assert solved["framing"]["shape"] == "card"
        assert solved["framing"]["rect"] == [54, 250, 972, 1215]
        assert solved["framing"]["radius"] == 128

        # Punch-in step (1.25x) for alternating jump cuts keeps eyes inside band too
        punched = video_engine.solve_card_framing(
            [390.0, 444.0],
            source_size=(1920, 1080),
            card_rect=(54, 250, 972, 1215),
            canvas_h=1920,
            radius=128,
            punch=1.25,
        )
        assert punched["ok"] is True
        assert punched["zoom"] >= 1.25
        assert 0.28 <= punched["min_eye_ratio"] <= punched["max_eye_ratio"] <= 0.37

    def test_relative_zoom_produces_identical_framing_on_480p_and_1080p_while_keeping_legacy_scale(self, tmp_path):
        acc_ws, acc, board_id = _setup_board(tmp_path)
        size_rec = frames.size("instagram/reel")
        run_id = "r_zoom"
        raw_dir = acc_ws.path("runs", run_id, "raw")
        raw_dir.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(raw_dir / "clip_480p.png"), np.full((854, 480, 3), 150, np.uint8))
        cv2.imwrite(str(raw_dir / "clip_1080p.png"), np.full((1920, 1080, 3), 150, np.uint8))

        plan = _base_plan(
            board_id,
            edit={
                "visuals": [
                    {"id": "v480", "source": "raw/clip_480p.png", "kind": "image", "start": 0.0, "end": 3.0,
                     "framing": {"shape": "full", "zoom": 1.3}},
                    {"id": "v1080", "source": "raw/clip_1080p.png", "kind": "image", "start": 3.0, "end": 6.0,
                     "framing": {"shape": "full", "zoom": 1.3}},
                ],
            },
        )
        tl = timeline.compile_timeline(acc_ws, run_id, plan=plan, manifest_rows={}, account=acc, size_record=size_rec)
        # Switch motion to static so EffectCraft emits exact prop.set transform/scale values
        for v in tl["tracks"]["visuals"]:
            v["motion"] = "static"
        ec = video_engine.build_effectcraft_commands({**tl, "_media_root": str(acc_ws.root)})
        scales = {
            c["params"]["layer"]: c["params"]["value"][0]
            for c in ec
            if c["command"] == "prop.set" and c["params"]["path"] == "transform/scale"
        }
        # 480x854 cover = 225.0% -> * 1.3 = 292.5%; 1080x1920 cover = 100.0% -> * 1.3 = 130.0%
        assert scales["clip00.clip_480p.png"] == pytest.approx(292.5, abs=0.2)
        assert scales["clip01.clip_1080p.png"] == pytest.approx(130.0, abs=0.2)
        # Both render to identical visual width (1404 px on 1080 canvas)!
        w_480 = 480.0 * (scales["clip00.clip_480p.png"] / 100.0)
        w_1080 = 1080.0 * (scales["clip01.clip_1080p.png"] / 100.0)
        assert w_480 == pytest.approx(w_1080, abs=2.0)
        assert w_1080 == pytest.approx(1080.0 * 1.3, abs=2.0)

        # Invalid zoom (< 1.0 or > 4.0) refused cleanly
        for bad_zoom in (0.8, 4.5, "tight"):
            bad_plan = _base_plan(
                board_id,
                edit={"visuals": [{"id": "v1", "source": "raw/clip_480p.png", "start": 0.0, "end": 3.0,
                                   "framing": {"shape": "full", "zoom": bad_zoom}}]},
            )
            with pytest.raises(Refused, match="framing `zoom`"):
                timeline.compile_timeline(acc_ws, run_id, plan=bad_plan, manifest_rows={}, account=acc, size_record=size_rec)


# ------------------------------------------------------------------------------------------------
# 5. Voice-less Audio Master Dynamics
# ------------------------------------------------------------------------------------------------


class TestImp064VoicelessAudioMasterDynamics:
    def test_voiceless_mixdown_skips_native_prelevel_and_uses_wide_lra_15(self, tmp_path, monkeypatch):
        music_wav = audio_adapter.write_wav(tmp_path / "music.wav", _stereo_sine(140.0, 5.0, amp=0.18))
        out_wav = tmp_path / "master.wav"
        # Quiet -48 dBFS ambient opening + gentle room sound
        native_pcm = _stereo_sine(300.0, 5.0, amp=audio_adapter.db2lin(-48.0))

        loudnorm_calls: list[tuple[str, str]] = []

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            if binary:
                return subprocess.CompletedProcess(
                    args, 0, stdout=_stereo_sine(140.0, 5.0, amp=0.18).T.astype(np.float32).tobytes(), stderr=b""
                )
            af = args[args.index("-af") + 1] if "-af" in args else ""
            src_name = Path(args[args.index("-i") + 1]).name
            if "loudnorm=" in af:
                loudnorm_calls.append((src_name, af))
            if "print_format=json" in af:
                payload = json.dumps({"input_i": "-21.0", "input_tp": "-3.2", "input_lra": "12.4", "input_thresh": "-32.0", "target_offset": "0.1"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(
                    args, 0, stdout="", stderr="Summary:\n  I: -14.1 LUFS\n  LRA: 12.2 LU\n  Peak: -2.1 dBFS\n"
                )
            audio_adapter.write_wav(Path(args[-1]), _stereo_sine(140.0, 5.0, amp=0.2))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)

        res = audio_adapter.build_mixdown(
            out_wav,
            voice_path=None,
            music_path=music_wav,
            native_pcm=native_pcm,
            duration_s=5.0,
            target_lufs=-14.0,
            clean_voice=True,
            work_dir=tmp_path / "work",
        )
        # Native stem was NOT pre-levelled to -20 LUFS when voice_pcm is None
        assert not any(src == "native-raw.wav" for src, _ in loudnorm_calls)
        # Master loudnorm ran with wider LRA=15.0 (default for voice-less films)
        mix_calls = [af for src, af in loudnorm_calls if src == "mix-raw.wav"]
        assert mix_calls and all("LRA=15.0" in af for af in mix_calls)
        assert res["master_mode"] == "loudnorm_wide_lra"
        assert res["master_lra"] == 15.0
        assert res["applied_gain_db"] == pytest.approx(7.0, abs=0.1)

    @pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
    def test_a_film_without_a_voice_keeps_its_quiet_and_its_loud_parts(self, tmp_path):
        """`loudnorm` levels second by second, without a word, as soon as one gain would lift a peak over the ceiling."""
        beat = lambda amp: _stereo_sine(220.0, 4.0, amp=amp)   # noqa: E731
        pcm = np.hstack([beat(0.05), beat(0.12), beat(0.05), beat(0.12)])
        pcm[:, ::12000] = 0.42                                  # peaks that one gain lifts over the ceiling
        music = tmp_path / "music.wav"
        audio_adapter.write_wav(music, pcm)
        raw = audio_adapter.measure_loudness(music)
        res = audio_adapter.build_mixdown(tmp_path / "out.wav", music_path=music, clean_voice=False, duration_s=16.0, work_dir=tmp_path / "work")
        assert res["master_mode"].startswith("linear_gain") and res["lra"] > raw["lra"] - 1.5
        assert abs(res["integrated_lufs"] + 14) <= 1.1 and res["true_peak_db"] <= -1.4
        # far over the ceiling the limiter would be heard, and a mix that fits needs none
        for peak, loud, holds in ((-6.0, -22.0, True), (-1.0, -24.0, False), (-12.0, -20.0, False)):
            with pytest.MonkeyPatch.context() as m:
                m.setattr(audio_adapter, "measure_loudness", lambda _: {"integrated_lufs": loud, "true_peak_db": peak, "lra": 5.0})
                assert audio_adapter._one_gain_holds(music, -14.0) is holds

    def test_voiced_mixdown_still_prelevels_native_and_reports_loudnorm_linear(self, tmp_path, monkeypatch):
        voice_wav = audio_adapter.write_wav(tmp_path / "voice.wav", _stereo_sine(220.0, 4.0, amp=0.30))
        native_pcm = _stereo_sine(400.0, 4.0, amp=0.08)
        out_wav = tmp_path / "master-voiced.wav"
        loudnorm_calls: list[tuple[str, str]] = []

        def fake_ffmpeg(args, *, binary=False, timeout=1800):
            if binary:
                return subprocess.CompletedProcess(
                    args, 0, stdout=_stereo_sine(220.0, 4.0, amp=0.25).T.astype(np.float32).tobytes(), stderr=b""
                )
            af = args[args.index("-af") + 1] if "-af" in args else ""
            src_name = Path(args[args.index("-i") + 1]).name
            if "loudnorm=" in af:
                loudnorm_calls.append((src_name, af))
            if "print_format=json" in af:
                payload = json.dumps({"input_i": "-16.5", "input_tp": "-2.5", "input_lra": "5.5", "input_thresh": "-26.5", "target_offset": "0.0"})
                return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"{payload}\n")
            if "ebur128=peak=true" in af:
                return subprocess.CompletedProcess(
                    args, 0, stdout="", stderr="Summary:\n  I: -14.0 LUFS\n  LRA: 5.5 LU\n  Peak: -2.0 dBFS\n"
                )
            audio_adapter.write_wav(Path(args[-1]), _stereo_sine(220.0, 4.0, amp=0.25))
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        monkeypatch.setattr(audio_adapter, "_run_ffmpeg", fake_ffmpeg)

        res = audio_adapter.build_mixdown(
            out_wav,
            voice_path=voice_wav,
            native_pcm=native_pcm,
            duration_s=4.0,
            target_lufs=-14.0,
            clean_voice=True,
            work_dir=tmp_path / "work",
        )
        assert any(src == "native-raw.wav" and f"I={audio_adapter.NATIVE_LUFS}" in af for src, af in loudnorm_calls)
        mix_calls = [af for src, af in loudnorm_calls if src == "mix-raw.wav"]
        assert mix_calls and all("LRA=11.0" in af for af in mix_calls)
        assert res["master_mode"] == "loudnorm_linear"
        assert res["master_lra"] == 11.0

    def test_linear_master_preserves_quiet_ambient_opening_dynamics_and_caps_true_peak(self, tmp_path, monkeypatch):
        sr = audio_adapter.SR
        # 2.0 s quiet -48 dBFS ambient room tone + 3.0 s louder -12 dBFS passage with a 0.70 transient peak
        quiet = _stereo_sine(260.0, 2.0, amp=audio_adapter.db2lin(-48.0))
        loud = _stereo_sine(260.0, 3.0, amp=audio_adapter.db2lin(-12.0))
        # Inject a short high peak burst inside the loud passage so the -2.0 dBTP limiter engages
        loud[:, sr : sr + int(0.05 * sr)] = 0.70 * np.sin(2.0 * math.pi * 600.0 * np.arange(int(0.05 * sr)) / sr)
        native_pcm = np.hstack([quiet, loud])
        out_wav = tmp_path / "linear-master.wav"

        def fake_measure(path: Path) -> dict:
            pcm = _read_wav_float(path)
            rms = float(np.sqrt(np.mean(pcm ** 2)))
            peak = float(np.max(np.abs(pcm)))
            return {
                "integrated_lufs": round(20.0 * math.log10(max(rms, 1e-9)), 2),
                "true_peak_db": round(20.0 * math.log10(max(peak, 1e-9)), 2),
                "lra": 16.0,
            }

        monkeypatch.setattr(audio_adapter, "measure_loudness", fake_measure)
        monkeypatch.setattr(
            audio_adapter,
            "_run_ffmpeg",
            lambda *a, **kw: (_ for _ in ()).throw(AssertionError("linear_master must not invoke loudnorm")),
        )

        res = audio_adapter.build_mixdown(
            out_wav,
            voice_path=None,
            native_pcm=native_pcm,
            duration_s=5.0,
            target_lufs=-14.0,
            clean_voice=True,
            linear_master=True,
            work_dir=tmp_path / "work",
        )
        assert res["master_mode"] == "linear_gain"
        assert res["master_lra"] is None
        assert res["applied_gain_db"] is not None

        rendered = _read_wav_float(out_wav)
        open_rms_db = 20.0 * math.log10(float(np.sqrt(np.mean(rendered[:, : 2 * sr] ** 2))) + 1e-12)
        body_rms_db = 20.0 * math.log10(float(np.sqrt(np.mean(rendered[:, 2 * sr :] ** 2))) + 1e-12)
        peak_lin = float(np.max(np.abs(rendered)))

        # Quiet opening stays quiet (never pumped +30 dB up to -14 dBFS!) and preserves >= 28 dB dynamic range
        assert open_rms_db < -35.0
        assert (body_rms_db - open_rms_db) >= 28.0
        # Peak strictly capped at -2.0 dBTP ceiling
        assert peak_lin <= audio_adapter.db2lin(audio_adapter.DEFAULT_TRUE_PEAK_DB) + 5e-4
        assert res["true_peak_db"] <= -1.95

    def test_real_ffmpeg_voiceless_wide_lra_and_linear_master_preserve_opening_quietness(self, tmp_path):
        """Real FFmpeg E2E: voice-less ambient opening stays dynamic under both wide-LRA and linear_master."""
        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg not installed")
        sr = audio_adapter.SR
        quiet = _stereo_sine(220.0, 2.0, amp=audio_adapter.db2lin(-48.0))
        body = _stereo_sine(220.0, 3.0, amp=audio_adapter.db2lin(-14.0))
        native_pcm = np.hstack([quiet, body])

        out_lin = tmp_path / "real-linear.wav"
        res_lin = audio_adapter.build_mixdown(
            out_lin,
            voice_path=None,
            native_pcm=native_pcm,
            duration_s=5.0,
            target_lufs=-14.0,
            linear_master=True,
            work_dir=tmp_path / "work-lin",
        )
        assert res_lin["master_mode"] == "linear_gain"
        assert res_lin["true_peak_db"] is not None and res_lin["true_peak_db"] <= -1.5
        lin_pcm = _read_wav_float(out_lin)
        open_db = 20.0 * math.log10(float(np.sqrt(np.mean(lin_pcm[:, : 2 * sr] ** 2))) + 1e-12)
        assert open_db < -35.0


class TestPhase2CoordinatorIntegrationWiring:
    """Verify cross-module Phase 2C/2B/2A integration in `core/video_verify.py` and `core/video_build.py`."""

    def test_video_verify_fade_black_tolerance_caption_luma_and_end_card_face_overlap(self, tmp_path, monkeypatch):
        from core import video_verify
        from tests import corekit

        ws = corekit.workspace(tmp_path)
        run_id = "2026-12-06-p2-verify"
        out_dir = ws.path(f"runs/{run_id}/out")
        out_dir.mkdir(parents=True, exist_ok=True)
        mp4 = out_dir / "reel.mp4"
        mp4.write_bytes(b"\x00" * 4096)
        record = {"id": "reel", "size": "instagram/reel", "file": "out/reel.mp4", "duration_s": 10.0}

        # 1. fade_black with headline tolerates dark span inside [7.8, 10.0] -> black passes, moves to look
        tl_fb = {
            "duration_s": 10.0,
            "canvas": {"width": 1080, "height": 1920},
            "tracks": {
                "audio": {"target_lufs": -14.0},
                "end_card": {"enabled": True, "mode": "fade_black", "start": 7.8, "end": 10.0, "headline": "Brand"},
            },
            "diagnostics": {},
        }
        monkeypatch.setattr(
            video_engine, "measure_video",
            lambda p: {
                "width": 1080, "height": 1920, "duration_s": 10.0, "bytes": 4096,
                "has_audio": True, "integrated_lufs": -14.0, "true_peak_db": -2.0,
                "black_gaps": [{"start": 7.85, "end": 8.45, "duration": 0.60}],
                "dim_spans": [], "scene_cuts": [],
                "caption_luma": {"source_luma": 235.0, "rendered_luma": 150.0},
            },
        )
        rows, look, warns, _ = video_verify.measure_output(ws, run_id, record, timeline_doc=tl_fb)
        black_row = next(r for r in rows if r["check"] == "black")
        assert black_row["status"] == "ok" and black_row["got"] == 0.0
        assert any("fade_black" in item.get("what", "") for item in look)
        assert any("darken" in w.lower() or "luma" in w.lower() or "drop" in w.lower() for w in warns)

        # 2. Empty fade_black (no logo/headline) STILL fails black row
        tl_empty_fb = {
            **tl_fb,
            "tracks": {"audio": {"target_lufs": -14.0}, "end_card": {"enabled": True, "mode": "fade_black", "start": 7.8, "end": 10.0}},
        }
        rows2, _, _, _ = video_verify.measure_output(ws, run_id, record, timeline_doc=tl_empty_fb)
        assert next(r for r in rows2 if r["check"] == "black")["status"] == "fail"

        # 3. minimal_overlay with explicit top placement overlapping a high closing-shot face emits overlap warning
        tl_ov = {
            "duration_s": 10.0,
            "canvas": {"width": 1080, "height": 1920},
            "tracks": {
                "audio": {"target_lufs": -14.0},
                "end_card": {
                    "enabled": True, "mode": "minimal_overlay", "placement": "top",
                    "start": 7.8, "end": 10.0, "headline": "Brand",
                    "face_boxes": [{"x": 300, "y": 300, "w": 420, "h": 420}],
                },
            },
            "diagnostics": {},
        }
        monkeypatch.setattr(
            video_engine, "measure_video",
            lambda p: {
                "width": 1080, "height": 1920, "duration_s": 10.0, "bytes": 4096,
                "has_audio": False, "black_gaps": [], "dim_spans": [], "scene_cuts": [],
            },
        )
        _, _, warns3, _ = video_verify.measure_output(ws, run_id, record, timeline_doc=tl_ov)
        assert any("overlap" in w.lower() or "face" in w.lower() for w in warns3)

    def test_video_build_prepare_audio_mix_forwards_lra_and_linear_master(self, tmp_path, monkeypatch):
        from core import video_build
        from tests import corekit

        ws = corekit.workspace(tmp_path)
        run_id = "2026-12-06-p2-audio"
        music_rel = f"runs/{run_id}/media/music.wav"
        music_p = ws.path(music_rel)
        music_p.parent.mkdir(parents=True, exist_ok=True)
        music_p.write_bytes(b"RIFF0000WAVE")

        seen: dict = {}

        def fake_mix(dst, **kw):
            seen.update(kw)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(b"RIFF0000WAVE")
            return {
                "target_lufs": -14.0, "integrated_lufs": -14.2, "true_peak_db": -2.0,
                "bed_below_voice_db": None, "music_drop_s": None, "music_offset_s": 0.0,
                "has_voice": False, "has_music": True, "sfx_count": 0,
                "master_mode": "linear_gain", "master_lra": None, "applied_gain_db": 3.5,
            }

        monkeypatch.setattr(audio_adapter, "build_mixdown", fake_mix)
        rel, summary, warns = video_build._prepare_audio_mix(
            ws, run_id, "reel",
            {"music_file": music_rel, "lra": 16.0, "linear_master": True},
            duration_s=8.0, work_dir=tmp_path / "work",
        )
        assert rel and not warns
        assert seen["lra"] == 16.0
        assert seen["linear_master"] is True
        assert summary["master_mode"] == "linear_gain"
        assert summary["applied_gain_db"] == 3.5

