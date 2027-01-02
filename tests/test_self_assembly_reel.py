"""Offline tests for Self-Assembly Reel v2 capabilities:
- `tiktok-sans` bundled font + `stacked-hook-box` Frame-0 video widget
- Declarative First+Last Frame (`end_frame`, `takes.last_frame`) across OpenClips & BytePlus models
- Chained zero-drift `mode: edit`, `$0` deterministic `mode: crop` & `mode: paste`
- Per-visual FFmpeg retiming (`speed`, `out_s`, `hold_s`, `drop_last_frame`, `sharpen`)
- Zero-cost OpenCV FLF QA (`measure_flf_clip` + `runs.record` manifest integration)
- Global `self-assembly-reel` Style Pack fork, plan check, and multi-wave chained run
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import pictures, video_engine
from adapters.providers import byteplus, openclips_api
from core import data, files, frames, jobs, plans, runs, timeline, tools
from tests import corekit
from tools import validate


def _solid_png(path: Path, rgb: tuple[int, int, int], size: tuple[int, int] = (720, 1280)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    bgr = (rgb[2], rgb[1], rgb[0])
    arr = np.full((h, w, 3), bgr, dtype=np.uint8)
    ok, buf = cv2.imencode(".png", arr)
    assert ok
    path.write_bytes(buf.tobytes())
    return path


def _gradient_png(path: Path, size: tuple[int, int] = (720, 1280)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    arr = np.stack([
        np.full((h, w), 96, dtype=np.uint8),
        ((yy * 255) // max(1, h - 1)).astype(np.uint8),
        ((xx * 255) // max(1, w - 1)).astype(np.uint8),
    ], axis=-1)
    assert cv2.imwrite(str(path), arr)
    return path


def _make_mp4(path: Path, *, duration_s: float = 4.0, width: int = 480, height: int = 854, fps: int = 24, colour: str = "#224466") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"color=c={colour}:s={width}x{height}:r={fps}:d={duration_s}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-f", "mp4", str(path),
        ],
        stdin=subprocess.DEVNULL,
        check=True,
    )
    return path


def test_tiktok_sans_font_and_stacked_hook_box_widget(tmp_path: Path):
    font_rec = data.font("tiktok-sans")
    assert font_rec is not None
    assert font_rec["family"] == "TikTok Sans"
    assert validate.check_fonts(Path(__file__).resolve().parent.parent) == []
    assert validate.check_video_widgets(Path(__file__).resolve().parent.parent) == []

    # Verify Montenegrin/BHS diacritics are covered in TikTok Sans
    held = {
        code
        for run in font_rec["covers"]
        for code in range(int(run.split("-")[0], 16), int(run.split("-")[1], 16) + 1)
    }
    for ch in "ČĆŠŽĐčćšžđ":
        assert ord(ch) in held, f"Missing BHS glyph {ch!r} in tiktok-sans"

    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {"action": "create", "name": "Build Co", "language": "sr", "dialect": "ijekavian"})["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "self-assembly-reel"})["board"]["id"]
    acc_ws = ws.for_account(acc)

    tl = timeline.compile_timeline(
        acc_ws,
        "r_00112233",
        plan={
            "version": 1,
            "kind": "video",
            "format": "short-edit",
            "board": board,
            "sizes": ["instagram/reel"],
            "items": [],
            "edit": {
                "beats": [{
                    "id": "hook",
                    "start": 0.0,
                    "end": 3.0,
                    "widget": "stacked-hook-box",
                    "widget_vars": {
                        "lines": ["Kako se gradi", "Emerald Garden"],
                        "top_pct": 20.1,
                        "size_vmin": 6.1,
                    },
                }],
            },
        },
        manifest_rows={},
        size_record=frames.size("instagram/reel"),
    )
    assert tl["needs_html"] is True
    assert tl["fonts"]["display"]["family"] == "TikTok Sans"
    comp_dir = video_engine._stage_hyperframes_comp(tl, tmp_path / "work")
    html_text = (comp_dir / "index.html").read_text(encoding="utf-8")
    assert "TikTok Sans" in html_text
    assert 'data-widget="stacked-hook-box"' in html_text
    assert "Kako se gradi" in html_text
    assert "Emerald Garden" in html_text
    assert 'el.dataset.widget === "stacked-hook-box"' in html_text
    assert (comp_dir / "fonts" / "tiktok-sans.ttf").is_file()


def test_openclips_and_byteplus_flf_model_dispatch_and_kling_refusal(monkeypatch, tmp_path: Path):
    f1 = _solid_png(tmp_path / "f1.png", (30, 40, 50))
    f2 = _solid_png(tmp_path / "f2.png", (200, 180, 150))
    ref1 = {"file": "f1.png", "sha256": files.sha256(f1)}
    ref2 = {"file": "f2.png", "sha256": files.sha256(f2)}

    # 1. openclips-wan-video: uppercase 480P, audio=False on silent, imageRoles=[first_frame, last_frame]
    wan_rec = data.model("openclips-wan-video")
    wan_req = openclips_api.prepare(wan_rec, {
        "prompt": "Smooth self-assembly from start to end.",
        "shape": "9:16",
        "resolution": "480p",
        "seconds": 5,
        "audio_mode": "silent",
        "frame": ref1,
        "end_frame": ref2,
    })
    assert wan_req["params"]["resolution"] == "480P"
    assert wan_req["params"]["audio"] is False
    assert "generateAudio" not in wan_req["params"]
    assert [im["role"] for im in wan_req["images"]] == ["first_frame", "last_frame"]
    wan_cost = openclips_api.cost(wan_rec, wan_req)
    assert wan_cost["credits"] == pytest.approx(51.0)
    assert wan_cost["usd"] == pytest.approx(0.6375)

    # 2. openclips-omni-flash: flf_image_role="first-last", audio_param=False (omitted)
    omni_rec = data.model("openclips-omni-flash")
    omni_req = openclips_api.prepare(omni_rec, {
        "prompt": "Assemble frame to end frame.",
        "shape": "9:16",
        "resolution": "720p",
        "seconds": 6,
        "audio_mode": "silent",
        "frame": ref1,
        "end_frame": ref2,
    })
    assert "audio" not in omni_req["params"] and "generateAudio" not in omni_req["params"]
    assert [im["role"] for im in omni_req["images"]] == ["first_frame", "last_frame"]

    # Intercept openclips_api.submit payloads for wan & omni
    sent_bodies: list[dict] = []
    monkeypatch.setenv("OPENCLIPS_API_KEY", "test-key")
    monkeypatch.setenv("OPENCLIPS_API_BASE", "https://api.openclips.test")
    monkeypatch.setenv("OPENCLIPS_WORKSPACE_ID", "163")
    monkeypatch.setattr(openclips_api, "upload_reference", lambda _b, _h, _w, _blob, _ct, fn: f"https://cdn.test/{fn}")

    def _fake_call(method: str, url: str, *, headers=None, payload=None, timeout=60):
        sent_bodies.append(payload)
        return {"creative_id": "cr_flf_1"}

    monkeypatch.setattr(openclips_api.network, "call", _fake_call)
    openclips_api.submit(wan_rec, wan_req, tmp_path)
    openclips_api.submit(omni_rec, omni_req, tmp_path)
    assert sent_bodies[0]["params"]["imageRoles"] == ["first_frame", "last_frame"]
    assert sent_bodies[0]["params"]["aspectRatio"] == "adaptive"
    assert sent_bodies[0]["params"]["resolution"] == "480P"
    assert sent_bodies[0]["params"]["audio"] is False
    assert sent_bodies[1]["params"]["imageRole"] == "first-last"
    assert "imageRoles" not in sent_bodies[1]["params"]

    # 3. BytePlus seedance-2.5 emits first_frame + last_frame
    bp_rec = data.model("seedance-2.5")
    bp_req = byteplus.prepare(bp_rec, {
        "prompt": "Animate start to end.",
        "shape": "9:16",
        "resolution": "480p",
        "seconds": 5,
        "audio_mode": "silent",
        "frame": ref1,
        "end_frame": ref2,
    })
    roles = [p["role"] for p in bp_req["content"] if p.get("type") == "image_url"]
    assert roles == ["first_frame", "last_frame"]
    assert bp_req["generate_audio"] is False

    # 4. openclips-kling refuses end_frame and recommends FLF-capable models
    kling_faults = jobs.faults({
        "model": "openclips-kling",
        "kind": "video",
        "job": {"shape": "9:16", "resolution": "720p", "seconds": 5, "frame": ref1, "end_frame": ref2},
    })
    assert len(kling_faults) == 1
    assert kling_faults[0]["need"] == "end_frame"
    assert "openclips-wan-video" in kling_faults[0]["fits"]
    assert "openclips-video" in kling_faults[0]["fits"]


def test_crop_zoom_and_paste_zoom_preserve_outer_pixels_deterministically(tmp_path: Path):
    wide_src = _gradient_png(tmp_path / "wide.png", (720, 1280))
    cropped = tmp_path / "close.png"
    meta = pictures.crop_zoom(wide_src, cropped, cx=0.5, top=0.25, width=0.5)
    box_file = cropped.with_suffix(".box.json")
    assert cropped.is_file() and box_file.is_file()
    x0, y0, x1, y1 = meta["box"]
    assert (x1 - x0) == 360 and (y1 - y0) == 640

    # Paint a bright emerald block inside the cropped image
    edited_close = _solid_png(tmp_path / "close_edited.png", (16, 185, 129), (720, 1280))

    pasted = tmp_path / "pasted.png"
    pictures.paste_zoom(wide_src, edited_close, box_file, pasted, feather=0.03)
    assert pasted.is_file()

    orig_arr = cv2.imread(str(wide_src), cv2.IMREAD_COLOR)
    out_arr = cv2.imread(str(pasted), cv2.IMREAD_COLOR)
    # 100% of pixels outside [x0:x1, y0:y1] are strictly identical (zero drift)
    assert np.array_equal(orig_arr[:y0, :], out_arr[:y0, :])
    assert np.array_equal(orig_arr[y1:, :], out_arr[y1:, :])
    assert np.array_equal(orig_arr[:, :x0], out_arr[:, :x0])
    assert np.array_equal(orig_arr[:, x1:], out_arr[:, x1:])
    # Center of pasted box holds the edited emerald color (BGR -> RGB)
    cy, cx_px = (y0 + y1) // 2, (x0 + x1) // 2
    b, g, r = (int(v) for v in out_arr[cy, cx_px])
    assert (r, g, b) == (16, 185, 129)


def test_chained_edit_crop_paste_and_flf_multi_wave_run(tmp_path: Path, monkeypatch):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {
        "action": "create",
        "name": "Emerald Garden Residence",
        "language": "sr",
        "dialect": "ijekavian",
        "presenter_mode": "footage_only",
    })["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "self-assembly-reel"})["board"]["id"]
    acc_ws = ws.for_account(acc)

    # Real finished hero asset in inbox/ (Route C backward deconstruction)
    _gradient_png(acc_ws.path("inbox", "finished.png"), (720, 1280))

    plan = {
        "version": 1,
        "kind": "video",
        "format": "short-edit",
        "board": board,
        "sizes": ["instagram/reel"],
        "items": [
            {
                "id": "s-shell",
                "job": "image",
                "mode": "edit",
                "shape": "9:16",
                "source_image": "inbox/finished.png",
                "seen": "Strip exterior landscaping and facade glass down to raw concrete shell.",
            },
            {
                "id": "s-zoom",
                "job": "image",
                "mode": "crop",
                "shape": "9:16",
                "source_image": "s-shell",
                "crop": {"cx": 0.5, "top": 0.25, "width": 0.52},
            },
            {
                "id": "s-detail",
                "job": "image",
                "mode": "edit",
                "shape": "9:16",
                "source_image": "s-zoom",
                "seen": "Install sleek anodized dark bronze window frames on the facade.",
            },
            {
                "id": "s-facade",
                "job": "image",
                "mode": "paste",
                "shape": "9:16",
                "paste": {"wide": "s-shell", "close": "s-detail", "from_crop": "s-zoom", "feather": 0.03},
            },
            {
                "id": "c1",
                "job": "video",
                "model": "openclips-wan-video",
                "seconds": 5,
                "shape": "9:16",
                "resolution": "480p",
                "audio_mode": "silent",
                "frame": "s-shell",
                "end_frame": "s-facade",
                "shots": [{"seconds": 5, "seen": "Facade glazing panels slide cleanly into the concrete frame."}],
            },
            {
                "id": "c2",
                "job": "video",
                "model": "openclips-wan-video",
                "seconds": 5,
                "shape": "9:16",
                "resolution": "480p",
                "audio_mode": "silent",
                "frame": "s-facade",
                "end_frame": "inbox/finished.png",
                "shots": [{"seconds": 5, "seen": "Lush courtyard park, lighting, and finishes materialize cleanly."}],
            },
        ],
        "edit": {
            "fps": 30,
            "visuals": [
                {"id": "c1", "speed": 1.5, "drop_last_frame": True, "sharpen": True},
                {"id": "c2", "speed": 1.35, "hold_s": 1.5, "sharpen": True},
            ],
            "beats": [{
                "id": "hook",
                "start": 0.0,
                "end": 3.0,
                "widget": "stacked-hook-box",
                "widget_vars": {"lines": ["Kako se gradi", "Emerald Garden"]},
            }],
        },
    }

    chk = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})
    assert chk["ok"], chk["errors"]
    warn_codes = {w.get("code") for w in chk["warnings"] if isinstance(w, dict)}
    assert "monotonous_screensaver" not in warn_codes
    assert "slow_shot_pace" not in warn_codes
    # FLF clips take flf_cue, NOT photo_frame_cue
    assert "exact starting frame to the exact ending frame" in chk["prompts"]["c1"]
    assert "Keep its architecture, furniture" not in chk["prompts"]["c1"]

    run_id = chk["run"]["id"]

    # Mock openclips_api submit + collect to produce real local PNGs / MP4s
    def _fake_submit(record: dict, request: dict, folder: Path, told: dict | None = None) -> dict:
        is_vid = "duration" in (request.get("params") or {})
        return {"creative_id": f"cr_{'v' if is_vid else 'i'}_{len(request.get('images') or ())}", "workspace_id": "163"}

    def _fake_collect(record: dict, handle: dict, dest: Path) -> dict:
        if handle["creative_id"].startswith("cr_v_"):
            _make_mp4(dest, duration_s=2.0, width=480, height=854, fps=24)
            return {"state": "done", "usage": {"credits": 51.0}}
        _solid_png(dest, (110, 145, 130), (720, 1280))
        return {"state": "done", "usage": {"credits": 4.0}}

    monkeypatch.setattr(openclips_api, "submit", _fake_submit)
    monkeypatch.setattr(openclips_api, "collect", _fake_collect)

    # Wave 1: starts s-shell only (s-zoom, s-detail, s-facade, c1, c2 wait)
    g1 = tools.call(ws, "generate", {
        "account": acc, "run": run_id,
        "approve": {"estimate": chk["estimate"]["digest"], "ceiling_usd": 5.0, "said": "ok wave 1"},
    })
    assert g1["ok"], g1["errors"]
    assert [s["item"] for s in g1["started"]] == ["s-shell"]
    corekit.work(ws)
    j1 = jobs.find(acc_ws, g1["started"][0]["id"])
    assert j1["state"] == "done", j1

    # Wave 2: records s-shell, auto-materializes $0 s-zoom (derived!), and carries forward ceiling to start s-detail
    g2 = tools.call(ws, "generate", {"account": acc, "run": run_id})
    assert g2["ok"], g2["errors"]
    assert [s["item"] for s in g2["started"]] == ["s-detail"], g2
    manifest_after_w2 = files.manifest(acc_ws, run_id)["rows"]
    zoom_row = next(r for r in manifest_after_w2 if r["item"] == "s-zoom")
    assert zoom_row["source"] == "derived" and zoom_row["usd"] == 0.0 and zoom_row["crop_box"]["box"]
    corekit.work(ws)

    # Wave 3: records s-detail, auto-materializes $0 s-facade (derived paste!), and starts c1 + c2 in parallel
    g3 = tools.call(ws, "generate", {"account": acc, "run": run_id})
    assert g3["ok"], g3["errors"]
    assert sorted(s["item"] for s in g3["started"]) == ["c1", "c2"], g3
    corekit.work(ws)

    # Record finished FLF clips and confirm automatic $0 flf_qa metrics attached
    g4 = tools.call(ws, "generate", {"account": acc, "run": run_id})
    assert g4["ok"]
    rows_final = {r["item"]: r for r in files.manifest(acc_ws, run_id)["rows"]}
    assert rows_final["s-facade"]["source"] == "derived" and rows_final["s-facade"]["usd"] == 0.0
    for cid in ("c1", "c2"):
        assert "flf_qa" in rows_final[cid], f"{cid} missing automatic flf_qa"
        assert "start_match" in rows_final[cid]["flf_qa"]
        assert "end_match" in rows_final[cid]["flf_qa"]
        assert "max_jump" in rows_final[cid]["flf_qa"]


def test_prepare_visual_clip_and_measure_flf_clip(tmp_path: Path):
    src = _make_mp4(tmp_path / "src.mp4", duration_s=4.0, width=480, height=854, fps=30, colour="#335577")
    dst = tmp_path / "prepped.mp4"
    res = video_engine.prepare_visual_clip(
        src,
        dst,
        width=1080,
        height=1920,
        fps=30,
        in_s=0.2,
        out_s=3.2,
        speed=1.5,
        hold_s=1.0,
        drop_last_frame=True,
        sharpen=True,
    )
    assert dst.is_file()
    assert (res["width"], res["height"]) == (1080, 1920)
    assert res["duration_s"] == pytest.approx(2.97, abs=0.25)

    # Clean FLF clip matching start & end color
    start_img = _solid_png(tmp_path / "start.png", (0x33, 0x55, 0x77), (480, 854))
    end_img = _solid_png(tmp_path / "end.png", (0x33, 0x55, 0x77), (480, 854))
    qa_clean = video_engine.measure_flf_clip(src, start_frame_path=start_img, end_frame_path=end_img)
    assert qa_clean["start_match"] < 5.0
    assert qa_clean["end_match"] < 5.0
    assert qa_clean["max_jump"] < 5.0
    # Solid video is 100% still -> still_share warning should fire
    assert qa_clean["still_share"] > 0.9
    assert any("still" in w for w in qa_clean["warnings"])

    # Teleport clip (black -> white jump mid-clip) flags max_jump
    jump_mp4 = tmp_path / "jump.mp4"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=#050505:s=320x568:r=24:d=0.6",
            "-f", "lavfi", "-i", "color=c=#fafafa:s=320x568:r=24:d=0.6",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(jump_mp4),
        ],
        stdin=subprocess.DEVNULL,
        check=True,
    )
    qa_jump = video_engine.measure_flf_clip(jump_mp4)
    assert qa_jump["ok"] is False
    assert qa_jump["max_jump"] > 100.0
    assert qa_jump["local_max_jump"] > 100.0
    assert any("jump" in w.lower() for w in qa_jump["warnings"])

    # Localized bottom-strip snap under a static sky (whole-frame MAD stays < 18,
    # but local_max_jump catches the pop-in AND steady localized motion isn't flagged dead-still).
    import cv2
    import numpy as np

    sky_mp4 = tmp_path / "sky_localized.mp4"
    writer = cv2.VideoWriter(str(sky_mp4), cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (160, 288))
    try:
        for i in range(30):
            frame = np.full((288, 160, 3), (200, 140, 80), dtype=np.uint8)
            # Bottom 15% moves smoothly every frame (simulating excavation under static sky)
            val = min(255, 20 + i * 7)
            frame[244:, :, :] = (val, val, val)
            writer.write(frame)
    finally:
        writer.release()
    qa_sky = video_engine.measure_flf_clip(sky_mp4)
    assert qa_sky["still_share"] < 0.2, f"active lower strip falsely flagged dead still: {qa_sky}"

    pop_mp4 = tmp_path / "sky_local_pop.mp4"
    writer = cv2.VideoWriter(str(pop_mp4), cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (160, 288))
    try:
        for i in range(20):
            frame = np.full((288, 160, 3), (200, 140, 80), dtype=np.uint8)
            if i == 19:
                frame[252:, :, :] = (255, 255, 255)  # 12.5% band suddenly flashes white
            else:
                frame[252:, :, :] = (10, 10, 10)
            writer.write(frame)
    finally:
        writer.release()
    qa_pop = video_engine.measure_flf_clip(pop_mp4)
    assert qa_pop["local_max_jump"] > 35.0
    assert any("pop-in" in w.lower() or "jump" in w.lower() for w in qa_pop["warnings"])


def test_flf_end_frame_no_false_panel_warning_and_30fps_drop_last_frame(tmp_path: Path):
    ws = corekit.stage(tmp_path / "ws")
    acc = tools.call(ws, "account", {
        "action": "create",
        "name": "Emerald Garden Check",
        "language": "sr",
        "dialect": "ijekavian",
        "presenter_mode": "footage_only",
    })["account"]
    board = tools.call(ws, "style", {"action": "fork", "account": acc, "pack": "self-assembly-reel"})["board"]["id"]
    acc_ws = ws.for_account(acc)
    _solid_png(acc_ws.path("inbox", "hero.png"), (120, 160, 200), (720, 1280))
    plan = {
        "version": 1,
        "board": board,
        "kind": "video",
        "format": "short-edit",
        "sizes": ["instagram/reel"],
        "items": [
            {
                "id": "s-bare",
                "job": "image",
                "mode": "edit",
                "shape": "9:16",
                "source_image": "inbox/hero.png",
                "model": "openclips-image",
                "seen": "Strip finish back to raw shell.",
            },
            {
                "id": "s-end",
                "job": "image",
                "mode": "edit",
                "shape": "9:16",
                "source_image": "s-bare",
                "model": "openclips-image",
                "seen": "Restore polished facade.",
            },
            {
                "id": "c1",
                "job": "video",
                "shape": "9:16",
                "model": "openclips-wan-video",
                "seconds": 5,
                "resolution": "480p",
                "audio_mode": "silent",
                "frame": "s-bare",
                "end_frame": "s-end",
                "shots": [{"seen": "Facade snaps into place.", "seconds": 5}],
            },
        ],
        "edit": {"surface": "dark"},
    }
    checked = plans.check(acc_ws, plan)
    assert not checked["errors"], checked["errors"]
    assert not any("No panel shows" in str(w) for w in checked["warnings"]), checked["warnings"]

    # Verify drop_last_frame subtracts 1/30 s (from flf_qa.fps) rather than 1/24 s
    from core import timeline as tl_mod
    from core import video_build

    run = tools.call(ws, "plan", {"action": "check", "account": acc, "plan": plan})["run"]
    _make_mp4(acc_ws.path(f"runs/{run}/raw/c1-r1-a.mp4"), duration_s=5.0, width=480, height=854, fps=30)
    plan_with_edit = {
        **plan,
        "edit": {
            "visuals": [
                {"id": "c1", "item": "c1", "speed": 1.5, "drop_last_frame": True},
            ],
        },
    }
    manifest_rows = {
        "c1": {
            "id": "c1-r1-a",
            "item": "c1",
            "job": "video",
            "file": f"runs/{run}/raw/c1-r1-a.mp4",
            "seconds": 5.0,
            "flf_qa": {"fps": 30.0},
        },
    }
    tl = tl_mod.compile_timeline(
        acc_ws,
        run,
        plan=plan_with_edit,
        manifest_rows=manifest_rows,
        size_record=frames.size("instagram/reel"),
    )
    vis = tl["tracks"]["visuals"][0]
    expected_dur = round((5.0 - 1.0 / 30.0) / 1.5, 3)  # 3.311 s (not 3.306 s from 1/24)
    assert vis["duration_s"] == pytest.approx(expected_dur, abs=0.002)

    # Confirm compile_preview_timelines retimes visuals identically to full render build
    written: list[str] = []
    prepped_tl = video_build._prepare_retimed_visuals(
        acc_ws, tl, frames.size("instagram/reel"), acc_ws.path(f"runs/{run}/edit/preview-prep"), written,
    )
    prepped_vis = prepped_tl["tracks"]["visuals"][0]
    assert "prep-00-c1.mp4" in prepped_vis["source"]
    assert "speed" not in prepped_vis and "drop_last_frame" not in prepped_vis
    assert (acc_ws.path(prepped_vis["source"])).is_file()
