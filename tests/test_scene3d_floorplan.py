"""Offline unit & integration tests for the dual-engine 2D-to-3D floor plan pipeline (`adapters/scene3d`, `kit/3d`, `packs/`)."""
from __future__ import annotations

import json
import struct
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
import pytest

from adapters import host, paths, scene3d
from adapters.scene3d import blender as blender_ad, solver, three as three_ad
from core import accounts, catalog, data, plans, prompt, style as style_mod
from core.workspace import Workspace


def _sample_blueprint(img_path: Path | None = None) -> dict:
    return {
        "id": "demo_apt",
        "title": "Demo 1-Bed Apartment",
        "cut_height_m": 2.6,
        "wall_default_thickness_m": 0.16,
        "source_frame": {
            "image": str(img_path) if img_path else "",
            "x0_pct": 10.0,
            "y0_pct": 10.0,
            "x1_pct": 90.0,
            "y1_pct": 90.0,
            "width_m": 8.0,
            "height_m": 8.0,
        },
        "slabs": [{"rect": [10.0, 10.0, 90.0, 90.0]}],
        "rooms": [
            {"id": "living", "name": "Living", "use": "living", "rect": [10.0, 10.0, 60.0, 90.0]},
            {"id": "bath", "name": "Bath", "use": "bath", "rect": [60.0, 10.0, 90.0, 50.0]},
            {"id": "bed", "name": "Bedroom", "use": "bed", "rect": [60.0, 50.0, 90.0, 90.0]},
        ],
        "walls": [
            {"id": "w_north", "a": [10.0, 10.0], "b": [90.0, 10.0], "thickness": 0.22, "kind": "exterior"},
            {"id": "w_south", "a": [10.0, 90.0], "b": [90.0, 90.0], "thickness": 0.22, "kind": "exterior"},
            {"id": "w_west", "a": [10.0, 10.0], "b": [10.0, 90.0], "thickness": 0.22, "kind": "exterior"},
            {"id": "w_east", "a": [90.0, 10.0], "b": [90.0, 90.0], "thickness": 0.22, "kind": "exterior"},
            {"id": "w_mid", "a": [60.0, 10.0], "b": [60.0, 90.0], "thickness": 0.14, "kind": "interior"},
        ],
        "openings": [
            {"id": "win_n", "kind": "window", "a": [25.0, 10.0], "b": [45.0, 10.0], "sill": 0.85, "head": 2.38},
            {"id": "door_bed", "kind": "door", "hinge": [60.0, 62.0], "latch": [60.0, 71.0], "swing_to": [69.0, 62.0]},
        ],
        "stairs": [{"id": "st1", "rect": [12.0, 12.0, 22.0, 32.0], "direction": "north", "steps": 6, "kind": "indoor"}],
        "objects": [
            {"id": "bed1", "type": "bed", "room": "bed", "rect": [66.0, 56.0, 86.0, 80.0], "angle_deg": 0},
            {
                "id": "kit1",
                "type": "kitchen",
                "room": "living",
                "rect": [14.0, 74.0, 44.0, 86.0],
                "angle_deg": 0,
                "variant": {"sink_pct": [[22.0, 80.0]], "hob_pct": [[36.0, 80.0]]},
            },
        ],
    }


def _make_synthetic_floorplan_png(path: Path) -> Path:
    img = np.full((400, 400, 3), 255, dtype=np.uint8)
    # Draw crisp black walls matching _sample_blueprint's [10%..90%] frame
    cv2.rectangle(img, (40, 40), (360, 360), (15, 15, 15), 10)
    cv2.line(img, (240, 40), (240, 360), (15, 15, 15), 7)
    cv2.imwrite(str(path), img)
    return path


def _make_valid_glb(path: Path) -> Path:
    doc = {
        "asset": {"version": "2.0", "generator": "pytest-fixture"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "box", "mesh": 0}],
        "meshes": [{"name": "box", "primitives": [{"attributes": {"POSITION": 0}}]}],
        "materials": [{"name": "EG_wall"}],
        "accessors": [],
        "bufferViews": [],
        "buffers": [{"byteLength": 4}],
    }
    raw_json = json.dumps(doc).encode("utf-8")
    pad = (4 - (len(raw_json) % 4)) % 4
    raw_json += b" " * pad
    bin_chunk = b"\x00\x00\x00\x00"
    total = 12 + 8 + len(raw_json) + 8 + len(bin_chunk)
    out = (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<I4s", len(raw_json), b"JSON")
        + raw_json
        + struct.pack("<I4s", len(bin_chunk), b"BIN\x00")
        + bin_chunk
    )
    path.write_bytes(out)
    return path


class TestScene3DSolverAndLook:
    def test_pct_metric_bijection_and_wall_splitting(self, tmp_path: Path):
        img = _make_synthetic_floorplan_png(tmp_path / "plan.png")
        bp = _sample_blueprint(img)
        res = scene3d.compile_blueprint(bp, tmp_path / "out", image_path=img)

        spec = res["scene"]
        assert spec["version"] == 1
        assert spec["bounds_m"] == {"xmin": 0.0, "xmax": 8.0, "ymin": 0.0, "ymax": 8.0}
        # North wall splits into left + sill + right; mid wall splits around door
        sills = [w for w in spec["walls"] if w["kind"] == "sill"]
        assert len(sills) == 1 and sills[0]["z1"] == pytest.approx(0.85)
        assert len(spec["walls"]) >= 8
        assert (tmp_path / "out" / "scene.json").is_file()
        assert (tmp_path / "out" / "overlay_check.png").is_file()
        assert res["verify"]["wall_f1_within_18cm"] > 0.85

        # Bijective check
        frame = bp["source_frame"]
        pt_m = solver.pct_to_m([50.0, 30.0], frame)
        u, v = solver.m_to_px(pt_m, frame, 400, 400)
        assert u == pytest.approx(200.0, abs=0.5)
        assert v == pytest.approx(120.0, abs=0.5)

    def test_merge_look_config_keeps_emerald_default_and_supports_custom_overrides(self):
        base = scene3d.default_look_config()
        assert base["name"] == "emerald-garden"
        assert base["background"] == "#F3ECE0"
        assert base["camera"]["pitch_deg"] == 73.0

        merged = scene3d.merge_look_config(base, {
            "name": "nordic-navy",
            "background": "#ECEFF3",
            "preset": "evening_warm",
            "palette": {"wall": "#1E293B", "sage": "#64748B"},
            "camera": {"pitch_deg": 65.0},
        })
        assert merged["name"] == "nordic-navy"
        assert merged["background"] == "#ECEFF3"
        assert merged["preset"] == "evening_warm"
        assert merged["theme_override"] is True
        assert merged["palette_overrides"] == {"wall": "#1E293B", "sage": "#64748B"}
        assert merged["palette"]["wall"] == "#1E293B"
        assert merged["palette"]["oak"] == base["palette"]["oak"]
        assert merged["camera"]["pitch_deg"] == 65.0
        assert merged["camera"]["lens_mm"] == 70.0

    def test_validate_glb_valid_and_corrupt(self, tmp_path: Path):
        glb = _make_valid_glb(tmp_path / "ok.glb")
        info = scene3d.validate_glb(glb)
        assert info["valid"] is True
        assert info["meshes"] == 1 and info["materials"] == 1

        bad = tmp_path / "bad.glb"
        bad.write_bytes(b"not-a-glb-file-at-all-0000000000")
        with pytest.raises(ValueError):
            scene3d.validate_glb(bad)


class TestScene3DAdaptersAndKit:
    def test_kit_3d_and_vendored_three_studio_assets_exist(self):
        kit3d = paths.scene3d_dir()
        vendor = paths.three_studio_vendor_dir()
        for name in ("README.md", "emerald_look.json", "studio_engine.js", "viewer.html", "blender_floorplan.py"):
            assert (kit3d / name).is_file(), f"Missing kit/3d/{name}"
        for name in ("three.module.js", "three.core.js", "Pass.js", "N8AO.js", "postprocessing_stub.js", "LICENSES.txt"):
            assert (vendor / name).is_file(), f"Missing kit/vendor/three-studio/{name}"
        caps = scene3d.capabilities()
        assert caps["kit_3d_ready"] is True
        assert caps["three_vendor_ready"] is True

    def test_missing_studio_runner_disables_three_before_launch(self, monkeypatch, tmp_path):
        for name in ("find_node_bin", "find_chrome_bin", "find_puppeteer_module"):
            monkeypatch.setattr(scene3d, name, lambda: tmp_path)
        assert scene3d.capabilities()["three_studio_ready"]
        for module in (scene3d, three_ad):
            monkeypatch.setattr(module, "STUDIO_RUNNER", tmp_path / "three_runner.mjs")
        assert not scene3d.capabilities()["three_studio_ready"]
        with pytest.raises(scene3d.Scene3DError, match="three_runner.mjs"):
            three_ad.render_three_batch([])

    def test_sanitized_env_strips_provider_keys(self, monkeypatch):
        monkeypatch.setenv("OPENCLIPS_API_KEY", "secret-should-never-leak")
        monkeypatch.setenv("GOOGLE_API_KEY", "secret-google-key")
        monkeypatch.setenv("ELEVENLABS_API_KEY", "secret-eleven-key")
        for env in (blender_ad._clean_env(), three_ad._clean_env()):
            assert "OPENCLIPS_API_KEY" not in env
            assert "GOOGLE_API_KEY" not in env
            assert "ELEVENLABS_API_KEY" not in env

    def test_render_floorplan_dispatches_three_blender_and_both(self, tmp_path: Path):
        scene_p = tmp_path / "scene.json"
        scene_p.write_text(json.dumps(solver.solve_blueprint(_sample_blueprint())), encoding="utf-8")
        out_dir = tmp_path / "out"

        fake_three = {"engine": "three-studio-r187", "total_ms": 340.0}
        fake_blender = {"backend": "rust-blender-mcp", "total_ms": 9500.0}
        with (
            mock.patch.object(scene3d, "render_three_studio", return_value=fake_three) as m_three,
            mock.patch.object(scene3d, "render_blender", return_value=fake_blender) as m_bl,
        ):
            r_both = scene3d.render_floorplan(scene_p, out_dir, engine="both")
            assert r_both["engine"] == "both"
            assert r_both["outputs"]["three"] == fake_three
            assert r_both["outputs"]["blender"] == fake_blender
            assert m_three.call_count == 1 and m_bl.call_count == 1

            with mock.patch.object(scene3d, "capabilities", return_value={"three_studio_ready": True, "blender_mcp_ready": True, "blender_cli_ready": True}):
                r_auto = scene3d.render_floorplan(scene_p, out_dir, engine="auto")
                assert r_auto["engine"] == "three"

    def test_three_runner_writes_offline_viewer_bundle_with_mocked_subprocess(self, tmp_path: Path):
        scene_p = tmp_path / "scene.json"
        scene_p.write_text(json.dumps(solver.solve_blueprint(_sample_blueprint())), encoding="utf-8")
        out_dir = tmp_path / "render_out"

        def _fake_run(cmd, **_kw):
            manifest = json.loads(Path(cmd[2]).read_text(encoding="utf-8"))
            job = manifest["jobs"][0]
            assert job["preset"] == "evening_warm"
            assert job["look_cfg"]["theme_override"] is True
            Path(manifest["result_path"]).write_text(json.dumps({
                "warm_chrome_launch_ms": 300.0,
                "results": [{"id": "demo_apt", "engine": "three-studio-r187", "total_ms": 350.0}],
            }), encoding="utf-8")
            return mock.Mock(returncode=0, stdout="", stderr="")

        with (
            mock.patch.object(three_ad, "find_node_bin", return_value=Path("/usr/bin/node")),
            mock.patch.object(three_ad, "find_chrome_bin", return_value=Path("/usr/bin/chromium")),
            mock.patch.object(three_ad, "find_puppeteer_module", return_value=tmp_path),
            mock.patch.object(three_ad.subprocess, "run", side_effect=_fake_run),
        ):
            res = three_ad.render_three_studio(
                scene_p,
                out_dir,
                preset="evening_warm",
                look_override={"palette": {"wall": "#1E293B"}},
            )
        assert res["engine"] == "three-studio-r187"
        assert (out_dir / "viewer_three" / "viewer.html").is_file()
        assert (out_dir / "viewer_three" / "vendor" / "N8AO.js").is_file()
        look_written = json.loads((out_dir / "viewer_three" / "emerald_look.json").read_text(encoding="utf-8"))
        assert look_written["palette"]["wall"] == "#1E293B"


class TestArchitecturalCutawayCatalogAndFormat:
    def test_style_pack_loads_and_forks_cleanly(self, tmp_path: Path):
        pack = catalog.load_pack("architectural-cutaway")
        assert pack["slug"] == "architectural-cutaway"
        assert style_mod.check(pack["style_md"]["body"], needs=prompt.LOOK) == []
        ws = Workspace(tmp_path / "ws", host.Local(tmp_path / "ws"))
        acc, _ = accounts.create(ws, name="Arch Studio", language="en", presenter_mode="footage_only")
        forked = catalog.fork_pack(ws, acc["id"], "architectural-cutaway")
        assert forked["board"].startswith("b_")

    def test_floor_plan_3d_format_example_plan_passes_check(self, tmp_path: Path):
        fmt = data.format("floor-plan-3d")
        assert fmt is not None and fmt["kind"] == "static"
        ws = Workspace(tmp_path / "ws", host.Local(tmp_path / "ws"))
        acc, _ = accounts.create(ws, name="Arch Studio", language="en", presenter_mode="footage_only")
        board_id = catalog.fork_pack(ws, acc["id"], "architectural-cutaway")["board"]
        scoped = ws.for_account(acc["id"])
        # Keep the example `blueprint` asset in the board so asset binding passes cleanly
        from core import tools
        src_png = _make_synthetic_floorplan_png(tmp_path / "bp.png")
        kept = tools.call(ws, "cast", {
            "action": "keep",
            "account": acc["id"],
            "board": board_id,
            "asset": "blueprint",
            "file": str(src_png),
            "name": "Apartment Blueprint",
            "what": "2D architectural floor plan",
            "rights": "mine",
        })
        assert kept["ok"], kept["errors"]
        # Extract JSON example from format body and verify plan check passes
        body = fmt["body"]
        block = body.split("```json", 1)[1].split("```", 1)[0]
        plan = json.loads(block)
        plan["board"] = board_id
        checked = plans.check(scoped, plan)
        assert checked["errors"] == [], checked["errors"]
