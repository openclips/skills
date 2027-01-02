"""Regression tests for the 6 platform bug clusters surfaced by the 12-run 3-way model bakeoff.

Covers:
  - P0-1: HyperFrames full-frame dark-surface footage opacity (1.0, never 0.42) & no forced video zoom
  - P0-2: HYPERFRAMES_EXTRACT_CACHE_DIR sandbox redirection, --no-browser-gpu + software-safe retry + render.log, OPENCLIPS_SYNC_RENDER
  - P1-3: Offline SVG rasterizer (<style> CSS classes, <linearGradient> url(#id), S/s/A/a path commands, nonzero winding)
  - P1-4: Bare/outline caption CSS ID specificity, caption z-index above over-presenter scenes, GSAP fromTo parallel-seek safety
  - P1-5: Static verify `*stress*` unwrapping, thin italic text detection, explicit logo corner honoring, offline measure logo collision check
  - P2-6: Account-prefixed `_safe_source`, per-plan `edit.presenter_mode`, in-place media digest cache invalidation, missing `voice_file` warning,
          `diegetic_only` file-foley warning fix, `speech_file: ""` opt-out, Rule 8f sequential multi-panel peak count, Sound/Visual Critic language context
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import critic as critic_adapter, host, pictures, renderer, video_engine
from core import accounts, files, frames, measure, plans, static_compose, timeline, video_build, video_verify
from core.workspace import Workspace


# --- P0-1 & P1-4: HyperFrames video HTML, opacity, caption specificity, z-index & GSAP ----------

def test_hyperframes_dark_surface_footage_full_opacity_and_no_forced_video_zoom(tmp_path):
    clip = tmp_path / "shot.mp4"
    clip.write_bytes(b"fake-mp4")
    tl = {
        "canvas": {"width": 1080, "height": 1920, "fps": 30},
        "surface": "dark",
        "duration_s": 6.0,
        "colours": {"accent": "#567afd", "ink": "#0c1945", "paper": "#f8fafc"},
        "tracks": {
            "visuals": [
                {"id": "v1", "kind": "video", "source": str(clip), "start": 0.0, "end": 4.0},
                {"id": "v2", "kind": "video", "source": str(clip), "start": 4.0, "end": 6.0, "opacity": 0.55},
            ],
            "captions": [
                {"id": "c1", "text": "Clean *editorial* words", "start": 0.5, "end": 3.5},
            ],
            "beats": [],
            "audio": {},
            "end_card": {"enabled": False},
        },
        "manner": {"captions": {"ground": "none", "motion": "editorial", "stress": "accent"}},
    }
    doc = video_engine._build_hyperframes_html(tl, comp_dir=tmp_path / "comp")

    # P0-1: no hardcoded 0.42 opacity dimming and no unconditional 1.05 zoom on moving video
    assert "opacity: 0.42" not in doc
    assert 'data-opacity="1.000"' in doc
    assert 'data-opacity="0.550"' in doc
    assert 'data-kind="video"' in doc
    assert 'const visOp = parseFloat(el.dataset.opacity || "1");' in doc
    assert 'visKind === "still"' in doc

    # P1-4: bare & outline captions have full #oc-captions specificity and captions sit above over-presenter scenes
    assert "#oc-captions .cap.bare > span, .surface-light #oc-captions .cap.bare > span" in doc
    assert "#oc-captions .cap.outline > span, .surface-light #oc-captions .cap.outline > span" in doc
    assert ".scene-host.over-presenter { z-index: 5; }" in doc
    assert ".cap { position: absolute;" in doc and "z-index: 6; }" in doc

    # P1-4: deterministic fromTo + immediateRender: false on caption fade-outs (no bare tl.to fade-outs)
    assert 'tl.fromTo(el, { opacity: 1, y: 0, filter: blur(0) }, { opacity: 0, y: -12 * k, filter: blur(6), duration: out, ease: "power2.in", immediateRender: false }, t1 - out);' in doc
    assert 'tl.fromTo(el, { opacity: 1 }, { opacity: 0, duration: f, ease: "power2.inOut", immediateRender: false }, t1 - f);' in doc


# --- P0-2: HyperFrames extract cache, GPU-safe retry & render.log, sync_video opt-in ------------

def test_renderer_environment_sets_writable_extract_cache_dir(tmp_path, monkeypatch):
    monkeypatch.delenv("HYPERFRAMES_CACHE_DIR", raising=False)
    monkeypatch.delenv("HYPERFRAMES_RENDER_LOCK_DIR", raising=False)
    monkeypatch.delenv("HYPERFRAMES_EXTRACT_CACHE_DIR", raising=False)
    monkeypatch.delenv("HYPERFRAMES_EXTRACT_CACHE_MAX_MB", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    env_map = renderer.environment(work_dir=tmp_path / "run-work")
    extract_dir = Path(env_map["HYPERFRAMES_EXTRACT_CACHE_DIR"])
    assert extract_dir.is_dir()
    assert extract_dir == fake_home / ".cache" / "hyperframes" / "extract"
    assert env_map["HYPERFRAMES_EXTRACT_CACHE_MAX_MB"] == renderer.DEFAULT_EXTRACT_CACHE_MAX_MB
    assert "HYPERFRAMES_EXTRACT_CACHE_DIR" in renderer.KEEP


def test_render_hyperframes_uses_no_browser_gpu_and_retries_software_safe(tmp_path, monkeypatch):
    calls: list[list[str]] = []

    def fake_run(args, cwd, timeout=None):
        calls.append(list(args))
        if args[0] == "lint":
            return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")
        if len([c for c in calls if c[0] == "render"]) == 1:
            return subprocess.CompletedProcess(args, 1, stdout="✗ Render failed", stderr="GPU init error")
        out_path = Path(args[args.index("-o") + 1])
        out_path.write_bytes(b"fake-silent-mp4")
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    def fake_ffmpeg(args, timeout=600):
        Path(args[-1]).write_bytes(b"0" * 2048)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(renderer, "run", fake_run)
    monkeypatch.setattr(video_engine, "_run_ffmpeg", fake_ffmpeg)

    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 2.0}
    res = video_engine.render_hyperframes(tl, tmp_path / "work", tmp_path / "out.mp4")
    assert res["bytes"] == 2048
    render_calls = [c for c in calls if c[0] == "render"]
    assert len(render_calls) == 2
    assert "--no-browser-gpu" in render_calls[0]
    assert "--low-memory-mode" in render_calls[1] and "--experimental-fast-capture=false" in render_calls[1]


def test_a_render_without_a_browser_says_how_to_get_one(tmp_path, monkeypatch):
    def fake_run(args, cwd, timeout=None):
        return subprocess.CompletedProcess(args, 0 if args[0] == "lint" else 1, stdout="ok", stderr="[BrowserManager] No verified browser to render with. Run `npx hyperframes browser ensure`")

    monkeypatch.setattr(renderer, "run", fake_run)
    with pytest.raises(video_engine.EngineError) as exc:
        video_engine.render_hyperframes({"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 2.0}, tmp_path / "work", tmp_path / "out.mp4")
    assert f"Run `{renderer.BROWSER}` once" in exc.value.fix and renderer.INSTALL not in exc.value.fix


def test_render_hyperframes_writes_render_log_when_both_attempts_fail(tmp_path, monkeypatch):
    def fake_run(args, cwd, timeout=None):
        if args[0] == "lint":
            return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")
        return subprocess.CompletedProcess(args, 1, stdout="✗ Render failed", stderr="chrome sandbox crash")

    monkeypatch.setattr(renderer, "run", fake_run)
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 2.0}
    with pytest.raises(video_engine.EngineError) as exc:
        video_engine.render_hyperframes(tl, tmp_path / "work", tmp_path / "out.mp4")
    log_path = tmp_path / "work" / "comp" / "render.log"
    assert log_path.is_file()
    assert "chrome sandbox crash" in log_path.read_text(encoding="utf-8")
    assert str(log_path) in exc.value.fix


def test_local_host_respects_openclips_sync_render_env(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENCLIPS_SYNC_RENDER", raising=False)
    assert host.Local(tmp_path).sync_video is False
    monkeypatch.setenv("OPENCLIPS_SYNC_RENDER", "1")
    assert host.Local(tmp_path).sync_video is True


# --- P1-3: Offline SVG Rasterizer (CSS classes, linearGradient, S/s/A/a, nonzero winding) -------

def test_offline_svg_rasterizer_supports_css_style_and_smooth_cubic_s_command():
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">
      <defs><style>.st0 { fill: #ffffff; }</style></defs>
      <path class="st0" d="M20,20h40c15,0,25,10,25,25s-10,25-25,25H20V20ZM30,30v30h28c8,0,14-6,14-15s-6-15-14-15H30Z"/>
    </svg>"""
    png = pictures._rasterize_svg_rgba(svg, 200, 100)
    arr = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
    assert arr is not None and arr.shape == (100, 200, 4)
    # Outer stroke is solid white; inner counter of the D is punched transparent via nonzero winding
    assert int(arr[25, 25, 3]) >= 200 and int(arr[25, 25, 2]) >= 240
    assert int(arr[45, 45, 3]) == 0
    info = pictures.inspect_logo(png)
    assert info["ok"] is True and info["is_light"] is True


def test_offline_svg_rasterizer_renders_linear_gradient_and_nonzero_overlapping_crossbar():
    svg = b"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100">
      <defs>
        <linearGradient id="g1" x1="0" y1="0" x2="80" y2="0" gradientUnits="userSpaceOnUse">
          <stop stop-color="#3A63FD"/>
          <stop offset="1" stop-color="#1A1F82"/>
        </linearGradient>
      </defs>
      <path d="M10,10H70V90H10Z" fill="url(#g1)"/>
      <path d="M135,10V90H155V10ZM110,40V60H180V40Z" fill="#FFFFFF"/>
    </svg>"""
    png = pictures._rasterize_svg_rgba(svg, 200, 100)
    arr = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_UNCHANGED)
    assert arr is not None
    # Gradient rectangle must be filled (blue channel strong, opaque) — NOT dropped to transparent
    assert int(arr[50, 20, 3]) >= 240 and int(arr[50, 20, 0]) > 150
    assert int(arr[50, 60, 3]) >= 240 and int(arr[50, 60, 0]) > 100
    # Same-winding overlapping `+` intersection (like letter `t`) MUST stay solid under nonzero fill rule
    assert int(arr[50, 145, 3]) >= 240 and int(arr[50, 145, 2]) >= 240


# --- P1-5: Static verify `*stress*`, explicit logo corner & measure.rows logo collision ---------

def test_static_verify_unwraps_inline_stress_asterisks():
    _, prompt, _ = static_compose.build_verify_prompt(
        {"composition": {"headline": "Land *connected* in 200+ countries", "cta": "Get *eSIM*"}},
        brand_name="WOW Connect",
    )
    assert "*connected*" not in prompt and "Land connected in 200+ countries" in prompt
    assert "*eSIM*" not in prompt and "Get eSIM" in prompt

    res = static_compose.interpret_static_verify(
        {
            "headline_seen": "Land connected in 200+ countries",
            "cta_seen": "Get eSIM",
            "all_text_seen": ["Land connected in 200+ countries", "Get eSIM"],
            "craft_score": 88,
        },
        expected={"headline": "Land *connected* in 200+ countries", "cta": "Get *eSIM*"},
    )
    assert res["headline_verbatim"] is True
    assert res["cta_verbatim"] is True
    assert res["ship_ok"] is True


def test_composite_logo_honors_explicit_corner_under_mild_edge_graze_and_measure_flags_heavy_collision(tmp_path):
    # Plain dark canvas with a tiny 10% text graze in bottom-right (below 20% explicit override ceiling)
    canvas = np.full((600, 600, 3), (30, 25, 20), dtype=np.uint8)
    # Paint a thin high-contrast bar barely grazing the bottom-right corner edge
    cv2.putText(canvas, "Detail", (450, 565), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 1, cv2.LINE_AA)
    _, cbuf = cv2.imencode(".png", canvas)

    logo = np.zeros((40, 120, 4), dtype=np.uint8)
    logo[6:34, 8:112] = (255, 255, 255, 255)
    _, lbuf = cv2.imencode(".png", logo)

    _, info = pictures.composite_logo(cbuf.tobytes(), lbuf.tobytes(), corner="top-left")
    assert info["corner"] == "top-left"
    assert info["requested_corner"] == "top-left"
    assert info["corner_overridden"] is False

    # Offline measure.rows fails logo check when placement records >= 20% text overlap
    ws = Workspace(tmp_path, host.Local(tmp_path))
    scope = "runs/r_col00001"
    out_p = ws.path(scope, "out/p1.png")
    still_p = ws.path(scope, "edit/p1.measure.png")
    logo_p = ws.path("boards/b_test/assets/logo.png")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    still_p.parent.mkdir(parents=True, exist_ok=True)
    logo_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_bytes(cbuf.tobytes())
    logo_p.write_bytes(lbuf.tobytes())

    still = np.zeros((600, 600, 3), dtype=np.uint8)
    col = frames.FLAT[0]
    bgr = (int(col[5:7], 16), int(col[3:5], 16), int(col[1:3], 16))
    cv2.rectangle(still, (20, 20), (140, 60), bgr, thickness=-1)
    still_p.write_bytes(cv2.imencode(".png", still)[1].tobytes())

    rec = {
        "id": "p1",
        "panel": "p1",
        "size": "600x600",
        "file": "out/p1.png",
        "sha256": files.sha256(out_p),
        "picture": None,
        "logo": {
            "asset": "logo",
            "sha256": files.sha256(logo_p),
            "width": 120,
            "height": 40,
            "placement": {"corner": "top-left", "text_overlap_frac": 0.35},
        },
        "measure": {
            "file": "edit/p1.measure.png",
            "sha256": files.sha256(still_p),
            "slots": {"logo": {"type": "logo", "colour": col}},
        },
    }
    rows = measure.rows(ws, scope, rec, frames.size("600x600"), logo_p)
    logo_row = next(r for r in rows if r["check"] == "logo")
    assert logo_row["status"] == "fail" and "overlaps detected text" in logo_row["got"]


# --- P2-6: Account-prefixed paths, per-plan presenter_mode, media digest, missing voice, 8f, Critic ---

def test_timeline_account_prefix_presenter_override_and_inplace_media_digest(tmp_path):
    top = Workspace(tmp_path, host.Local(tmp_path))
    acc, _ = accounts.create(top, name="Studio", language="en", presenter_mode="virtual_figure")
    ws = top.for_account(acc["id"])
    board_id = "b_test0001"
    (ws.path("boards", board_id)).mkdir(parents=True, exist_ok=True)
    ws.write_json(ws.path("boards", board_id, "look.json"), {"version": 1, "colours": {"accent": "#567afd", "ink": "#0c1945", "paper": "#f8fafc"}})

    run_id = "r_test0001"
    vo = ws.path("runs", run_id, "raw/voice.wav")
    vo.parent.mkdir(parents=True, exist_ok=True)
    vo.write_bytes(b"RIFF0000WAVEfmt-v1")

    # 1. Account-prefixed path copied from tool `files[]` resolves cleanly
    prefixed = f"accounts/{acc['id']}/runs/{run_id}/raw/voice.wav"
    assert timeline._safe_source(ws, prefixed, run_id=run_id) == f"runs/{run_id}/raw/voice.wav"

    # 2. Per-plan `edit.presenter_mode` overrides account `virtual_figure` -> `footage_only`
    plan_doc = {
        "version": files.PLAN_VERSION,
        "kind": "video",
        "format": "short-edit",
        "board": board_id,
        "sizes": ["1080x1920"],
        "items": [],
        "edit": {
            "presenter_mode": "footage_only",
            "audio": {"voice_file": prefixed},
        },
    }
    tl1 = timeline.compile_timeline(ws, run_id, plan=plan_doc, manifest_rows={}, account=acc, size_record=frames.size("1080x1920"))
    assert tl1["presenter"]["mode"] == "footage_only"
    assert tl1["tracks"]["audio"]["voice_file"] == f"runs/{run_id}/raw/voice.wav"

    # 3. Editing `raw/voice.wav` in place changes `tl["digest"]` without renaming the file
    vo.write_bytes(b"RIFF0000WAVEfmt-v2-edited")
    tl2 = timeline.compile_timeline(ws, run_id, plan=plan_doc, manifest_rows={}, account=acc, size_record=frames.size("1080x1920"))
    assert tl2["digest"] != tl1["digest"]


def test_prepare_audio_mix_warns_when_explicit_voice_file_is_missing(tmp_path):
    ws = Workspace(tmp_path, host.Local(tmp_path))
    mix_rel, summary, warns = video_build._prepare_audio_mix(
        ws,
        "r_miss0001",
        "film",
        {"voice_file": "runs/r_miss0001/raw/does-not-exist.wav"},
        duration_s=5.0,
        work_dir=tmp_path / "work",
    )
    assert mix_rel is None and summary is None
    assert any("does-not-exist.wav" in w and "voice_file" in w for w in warns)


def test_plan_warnings_honor_empty_speech_file_opt_out():
    # Explicit `speech_file: ""` suppresses `captions_overridden_by_speech`
    plan_cap = {
        "kind": "video",
        "edit": {
            "audio": {"speech_file": ""},
            "captions": [{"text": "Hello", "start": 0.0, "end": 2.0}],
        },
    }
    assert plans._captions_speech_conflict_warnings(plan_cap, [(0, {"id": "sp1", "job": "speech"})], {}) == []
    # Without `speech_file: ""`, the warning fires as expected
    plan_default = {
        "kind": "video",
        "edit": {
            "audio": {},
            "captions": [{"text": "Hello", "start": 0.0, "end": 2.0}],
        },
    }
    assert len(plans._captions_speech_conflict_warnings(plan_default, [(0, {"id": "sp1", "job": "speech"})], {})) == 1


def test_rule_8f_counts_peak_text_per_sequential_panel_not_whole_file_sum(tmp_path):
    ws = Workspace(tmp_path, host.Local(tmp_path))
    # 3 sequential panels × 3 text elements = 9 total across the file, but only 3 visible at once -> NO warning
    clean_scene = tmp_path / "clean_multi.html"
    clean_scene.write_text(
        '<div data-composition-id="b1">'
        '<div class="panel" data-panel="1"><h1>Step 1</h1><p>Pick a theme</p><span>7 days</span></div>'
        '<div class="panel" data-panel="2"><h1>Step 2</h1><p>Sync stock</p><span>Live ERP</span></div>'
        '<div class="panel" data-panel="3"><h1>Step 3</h1><p>Accept cards</p><span>HB CKB</span></div>'
        '</div>',
        encoding="utf-8",
    )
    warns_clean = video_verify.lint_timeline_craft(
        ws, "film", {"tracks": {"beats": [{"id": "b1", "scene": "clean_multi.html"}]}}
    )
    assert not any("rule 8f" in w for w in warns_clean)

    # One single panel with 7 text elements MUST still trigger rule 8f
    busy_scene = tmp_path / "busy_multi.html"
    busy_scene.write_text(
        '<div data-composition-id="b2">'
        '<div class="panel" data-panel="1"><h1>A</h1><p>B</p><p>C</p><p>D</p><p>E</p><p>F</p><p>G</p></div>'
        '<div class="panel" data-panel="2"><h1>Done</h1></div>'
        '</div>',
        encoding="utf-8",
    )
    warns_busy = video_verify.lint_timeline_craft(
        ws, "film", {"tracks": {"beats": [{"id": "b2", "scene": "busy_multi.html"}]}}
    )
    assert any("rule 8f" in w and "7 text elements" in w for w in warns_busy)


def test_sound_and_visual_critic_prompts_pass_language_and_guard_non_english(tmp_path, monkeypatch):
    seen_prompts: list[str] = []
    mp4 = tmp_path / "clip.mp4"
    mp4.write_bytes(b"fake-mp4")

    monkeypatch.setattr(critic_adapter, "prepare_critic_clip", lambda src, dst, max_s=90.0: src)

    def fake_analyze(video, *, system, prompt, schema, model, max_tokens=4096, thinking="medium", extra_videos=()):
        seen_prompts.append(prompt)
        return {
            "answer": {
                "overall_score": 8.6,
                "verdict": "pass",
                "voice_clarity": 8.8,
                "sfx_pleasantness": 8.5,
                "music_balance": 8.5,
                "archetype_match": True,
                "harsh_or_synthetic_cues": [],
                "blocking_defects": [],
                "local_zero_cost_fixes": [],
                "notes": "clean",
            },
            "usd": 0.01,
            "usage": {},
        }

    monkeypatch.setattr(critic_adapter.google_provider, "analyze_video", fake_analyze)
    critic_adapter.critique_sound(mp4, style_slug="cinematic-showcase", language="sr", dialect="ijekavian")
    assert len(seen_prompts) == 1
    assert "sr" in seen_prompts[0] and "ijekavian" in seen_prompts[0]
    assert "NEVER penalize non-English narration" in seen_prompts[0]


def test_vector_product_plate_is_an_image_in_hyperframes(tmp_path):
    item = tmp_path / "product.SVG"
    item.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="1080" height="1920"/>')
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 4.0,
          "tracks": {"visuals": [{"source": str(item), "kind": "image", "start": 0, "end": 4}]}}
    page = video_engine._build_hyperframes_html(tl)
    assert '<img class="vis-media" src="product.SVG"' in page
    assert '<video id="vis-0"' not in page and 'data-kind="still"' in page


def test_failed_scene_script_returns_the_actual_error_without_gpu_retry(tmp_path, monkeypatch):
    calls = []

    def fake_run(args, cwd, timeout=None):
        calls.append(args[0])
        if args[0] == "lint":
            return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")
        actual = "[Browser:ERROR] [HyperFrames] composition script error: mist TypeError: Cannot read properties of null (reading 'timeline')"
        return subprocess.CompletedProcess(args, 1, stdout="Lint: 0 error(s), 1 warning(s)\n✗ Render failed",
                                           stderr=actual + "\n[FrameCapture:sub_timeline_script_failure] issue")

    monkeypatch.setattr(renderer, "run", fake_run)
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 2}
    with pytest.raises(video_engine.EngineError) as exc:
        video_engine.render_hyperframes(tl, tmp_path / "work", tmp_path / "out.mp4")
    log = tmp_path / "work" / "comp" / "render.log"
    assert calls == ["lint", "render"]
    assert log.is_file() and "sub_timeline_script_failure" in log.read_text()
    assert "mist TypeError" in str(exc.value) and "Lint:" not in str(exc.value)
    assert "window.OpenClipsTimeline" in exc.value.fix and str(log) in exc.value.fix
