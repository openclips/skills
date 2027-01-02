"""Issue #109 (Option A): HyperFrames is the primary default video engine for 9:16, 1:1, and 16:9.

EffectCraft remains strictly an explicit opt-in / deprecated fallback (`requested="effectcraft"`),
or an automatic host fallback (`fallback=True`) when HyperFrames is unavailable on a host where
`effectcraft-cli` is installed and the timeline is vertical and non-HTML.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from adapters import renderer, video_engine


def _timeline(width: int, height: int, *, beats: list[dict] | None = None, needs_html: bool = False) -> dict:
    return {
        "canvas": {"width": width, "height": height, "fps": 30},
        "duration_s": 5.0,
        "needs_html": needs_html,
        "tracks": {
            "beats": beats if beats is not None else [{"id": "b1", "device": "title", "t0": 0.0, "t1": 3.0}],
            "visuals": [],
            "captions": [],
            "audio": {},
            "end_card": {"enabled": False},
        },
    }


@pytest.mark.parametrize(
    "label,width,height",
    [
        ("vertical_9_16_1080p", 1080, 1920),
        ("vertical_9_16_720p", 720, 1280),
        ("square_1_1", 1080, 1080),
        ("landscape_16_9", 1920, 1080),
    ],
)
def test_auto_selects_hyperframes_by_default_across_all_aspects(label: str, width: int, height: int):
    tl = _timeline(width, height)

    # Both engines ready -> HyperFrames wins as primary default (fallback=False)
    choice_default = video_engine.choose_engine(tl, effectcraft_ok=True, hyperframes_ok=True)
    assert choice_default["engine"] == renderer.ENGINE, f"{label}: default omitted should pick HyperFrames"
    assert choice_default["fallback"] is False

    choice_auto = video_engine.choose_engine(tl, requested="auto", effectcraft_ok=True, hyperframes_ok=True)
    assert choice_auto["engine"] == renderer.ENGINE, f"{label}: requested='auto' should pick HyperFrames"
    assert choice_auto["fallback"] is False

    # Only HyperFrames ready (e.g., Linux cloud worker without EffectCraft) -> still non-fallback primary
    choice_hf_only = video_engine.choose_engine(tl, requested="auto", effectcraft_ok=False, hyperframes_ok=True)
    assert choice_hf_only["engine"] == renderer.ENGINE
    assert choice_hf_only["fallback"] is False


def test_explicit_effectcraft_opt_in_still_works_on_vertical_and_guards_incompatible_timelines():
    vertical = _timeline(1080, 1920)
    square = _timeline(1080, 1080)
    landscape = _timeline(1920, 1080)
    html_vertical = _timeline(1080, 1920, beats=[{"id": "b1", "device": "screen"}])
    needs_html_vertical = _timeline(1080, 1920, needs_html=True)

    # Explicit opt-in succeeds cleanly on vertical non-HTML when EffectCraft is ready
    chosen = video_engine.choose_engine(vertical, requested="effectcraft", effectcraft_ok=True, hyperframes_ok=True)
    assert chosen["engine"] == "effectcraft"
    assert chosen["fallback"] is False
    assert "effectcraft" in chosen["reason"].lower()

    # Still rejects landscape, square, HTML/UI, or missing binary with actionable EngineError.fix
    for bad_tl, ec_ok in (
        (landscape, True),
        (square, True),
        (html_vertical, True),
        (needs_html_vertical, True),
        (vertical, False),
    ):
        with pytest.raises(video_engine.EngineError) as exc_info:
            video_engine.choose_engine(bad_tl, requested="effectcraft", effectcraft_ok=ec_ok, hyperframes_ok=True)
        assert exc_info.value.fix


def test_fallback_to_effectcraft_when_hyperframes_unavailable_and_error_when_neither_ready():
    vertical = _timeline(1080, 1920)
    square = _timeline(1080, 1080)
    landscape = _timeline(1920, 1080)
    html_vertical = _timeline(1080, 1920, beats=[{"id": "b1", "device": "screen"}])
    scene_vertical = _timeline(1080, 1920, beats=[{"id": "s1", "device": "scene", "scene": "scenes/s1.html", "needs_html": True}])

    # Vertical non-HTML falls back cleanly to EffectCraft when HyperFrames is unavailable
    fb = video_engine.choose_engine(vertical, requested="auto", effectcraft_ok=True, hyperframes_ok=False)
    assert fb["engine"] == "effectcraft"
    assert fb["fallback"] is True
    assert "unavailable" in fb["reason"].lower() or "fallback" in fb["reason"].lower()

    # Landscape, square, HTML beats, and scene beats cannot fall back to EffectCraft -> EngineError
    for hf_required_tl in (landscape, square, html_vertical, scene_vertical):
        with pytest.raises(video_engine.EngineError) as exc_info:
            video_engine.choose_engine(hf_required_tl, requested="auto", effectcraft_ok=True, hyperframes_ok=False)
        assert exc_info.value.fix

    # Neither engine ready -> clean EngineError with actionable fix
    with pytest.raises(video_engine.EngineError) as exc_info:
        video_engine.choose_engine(vertical, requested="auto", effectcraft_ok=False, hyperframes_ok=False)
    assert exc_info.value.fix


def test_render_timeline_defaults_to_hyperframes_and_supports_explicit_effectcraft_and_fallback(tmp_path, monkeypatch):
    hf_calls: list[list[str]] = []
    ec_calls: list[list[str]] = []

    def fake_hf(args, cwd, timeout=600):
        hf_calls.append(list(args))
        if "-o" in args:
            Path(args[args.index("-o") + 1]).write_bytes(b"fake-hf-mp4")
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    def fake_ec(args, cwd, timeout=600, fonts_dir=None):
        ec_calls.append(list(args))
        if "--out" in args:
            Path(args[args.index("--out") + 1]).write_bytes(b"fake-ec-mp4")
        elif "--save-as" in args:
            Path(args[args.index("--save-as") + 1]).write_bytes(b"fake-ecproj")
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    def fake_ffmpeg(args, timeout=600):
        Path(args[-1]).write_bytes(b"0" * 2048)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    def fake_ffprobe(args, timeout=60):
        payload = {
            "streams": [{"codec_type": "video", "width": 1080, "height": 1920, "avg_frame_rate": "30/1", "codec_name": "h264"}],
            "format": {"duration": "5.000", "size": "2048"},
        }
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(renderer, "run", fake_hf)
    monkeypatch.setattr(renderer, "ready", lambda: {"engine": renderer.ENGINE, "version": renderer.VERSION, "ok": True})
    monkeypatch.setattr(video_engine, "_which_effectcraft", lambda: "/fake/effectcraft-cli")
    monkeypatch.setattr(video_engine, "_run_effectcraft", fake_ec)
    monkeypatch.setattr(
        video_engine,
        "effectcraft_ready",
        lambda: {"engine": video_engine.EFFECTCRAFT_TOOL, "version": video_engine.EFFECTCRAFT_VERSION, "ok": True, "why": "", "fix": ""},
    )
    monkeypatch.setattr(video_engine, "_run_ffmpeg", fake_ffmpeg)
    monkeypatch.setattr(video_engine, "_run_ffprobe", fake_ffprobe)

    vertical = _timeline(1080, 1920)

    # 1. Default ("auto") on vertical 9:16 renders with HyperFrames even when EffectCraft is ready
    res_auto = video_engine.render_timeline(vertical, tmp_path / "work_auto", tmp_path / "auto.mp4")
    assert res_auto["engine"] == renderer.ENGINE
    assert res_auto["fallback"] is False
    assert sorted(c[0] for c in hf_calls) == ["check", "lint", "render"]
    assert ec_calls == []

    # 2. Explicit requested_engine="effectcraft" routes cleanly to EffectCraft
    res_ec = video_engine.render_timeline(vertical, tmp_path / "work_ec", tmp_path / "ec.mp4", requested_engine="effectcraft")
    assert res_ec["engine"] == "effectcraft"
    assert res_ec["fallback"] is False
    assert [c[0] for c in ec_calls] == ["run", "render"]

    # 3. HyperFrames unavailable -> "auto" falls back cleanly to EffectCraft (fallback=True)
    ec_calls.clear()
    monkeypatch.setattr(renderer, "ready", lambda: {"engine": renderer.ENGINE, "version": renderer.VERSION, "ok": False})
    res_fb = video_engine.render_timeline(vertical, tmp_path / "work_fb", tmp_path / "fb.mp4", requested_engine="auto")
    assert res_fb["engine"] == "effectcraft"
    assert res_fb["fallback"] is True
    assert [c[0] for c in ec_calls] == ["run", "render"]
