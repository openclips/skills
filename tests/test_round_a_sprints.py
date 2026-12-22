"""Comprehensive offline unit tests for video craft, audio DSP, scene analysis, matte, and critic.

Covers:
- Gemini native video inline + Files API upload + `analyze_video`, voice `speed` & sinc
  upsampling, ElevenLabs negative-clause music routing & delivery/PCM, `trim_long_silences` /
  `apply_tight_cuts`, `visual_stage`, `framing.scale` over cover-scale, all-dark stage refusal,
  `virtual_figure` YuNet eye-band audit, and stale strip cleanup.
- `adapters/scene_analysis.py`, `adapters/matte.py`, Light-Mode warm-paper polarity,
  16:9 `full-overlay` & `behind-head` layout unlock + `z-index: 6` overlay + `layer.setTrackMatte`,
  `placement: upper` hooks & floating SVG (`edit.pasteSvg`), Scribe word-by-word captions, bundled
  OFL fonts + Latin Baskervville Italic fix, and all 4 closing layouts + non-black `fade_black`.
- `packs/guides/hooks.md` auto-injection, offline Three.js runtime in `kit/vendor/`,
  `kit/camera_rig.js`, bounded SFX trimming, Seed Audio 1.5, and `adapters/critic.py`.
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import wave
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
import pytest
import yaml

from adapters import audio as audio_adapter
from adapters import critic as critic_adapter
from adapters import matte as matte_adapter
from adapters import scene_analysis
from adapters import video_engine
from adapters.providers import elevenlabs as el_provider
from adapters.providers import google as google_provider
from core import data, frames, guide, video_verify
from tests import corekit

ROOT = Path(__file__).resolve().parent.parent


# --- Helpers ------------------------------------------------------------------------------------


def _make_wav(path: Path, segments: list[tuple[float, float]], *, sr: int = 48000) -> Path:
    """Write a mono 16-bit PCM WAV with alternating tone/silence segments `(dur_s, amp)`."""
    chunks: list[np.ndarray] = []
    for dur_s, amp in segments:
        n = int(round(dur_s * sr))
        t = np.arange(n, dtype=np.float64) / sr
        sig = amp * np.sin(2.0 * math.pi * 440.0 * t) if amp > 0 else np.zeros(n, dtype=np.float64)
        chunks.append(np.clip(sig * 32767.0, -32768, 32767).astype(np.int16))
    pcm = np.concatenate(chunks) if chunks else np.zeros(sr, dtype=np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def _make_mp4(
    path: Path,
    *,
    width: int = 320,
    height: int = 568,
    dur_s: float = 1.5,
    color: str = "0xf5f2eb",
    with_audio: bool = True,
) -> Path:
    """Create a tiny valid H.264/AAC MP4 via FFmpeg in < 0.3 s."""
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c={color}:s={width}x{height}:d={dur_s}:r=15",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={dur_s}:sample_rate=48000"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast"]
    if with_audio:
        cmd += ["-c:a", "aac", "-b:a", "64k", "-shortest"]
    cmd.append(str(path))
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, f"ffmpeg failed: {proc.stderr}"
    return path


# --- Sprint 1 Tests -----------------------------------------------------------------------------


def test_google_sinc_upsampling_and_voice_speed(tmp_path):
    # 24 kHz sine wave -> 48 kHz exact 2x length via Blackman half-band sinc
    sr_in = 24000
    t = np.arange(4800, dtype=np.float64) / sr_in  # 0.20 s
    pcm24 = np.clip(np.sin(2.0 * math.pi * 1000.0 * t) * 20000.0, -32768, 32767).astype("<i2")
    wav_path = tmp_path / "base.wav"
    google_provider._pcm24_to_wav48(pcm24.tobytes(), wav_path)
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getframerate() == 48000
        assert wf.getnframes() == 9600

    # Speed scaling via FFmpeg atempo (1.25x shortens duration proportionally in-place)
    google_provider._apply_wav_speed(wav_path, 1.25)
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getframerate() == 48000
        assert abs((wf.getnframes() / 48000.0) - (0.20 / 1.25)) < 0.03

    # prepare() forwards speed cleanly for Gemini voice record
    rec = data.model("gemini-3.8-flash-tts")
    prepared = google_provider.prepare(rec, {"say": "Hello world.", "voice": "Kore", "speed": 1.15})
    assert prepared["speed"] == 1.15


def test_google_analyze_video_inline_and_resumable_upload(tmp_path):
    small_vid = tmp_path / "small.mp4"
    small_vid.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 512)

    fake_json = {
        "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": '{"score": 9.1}'}]}}],
        "usageMetadata": {"promptTokenCount": 1200, "candidatesTokenCount": 80},
    }

    with (
        mock.patch("adapters.providers.google.env.require", return_value="test-key"),
        mock.patch("adapters.providers.google.network.call", return_value=fake_json) as m_call,
    ):
        out = google_provider.analyze_video(
            small_vid,
            system="Audit strictly.",
            prompt="Score this video.",
            schema={"type": "OBJECT", "properties": {"score": {"type": "NUMBER"}}},
            model="gemini-4-argon",
        )
    assert out["answer"] == {"score": 9.1}
    assert out["usage"]["in"] == 1200
    assert out["usd"] >= 0.0
    sent_payload = m_call.call_args.kwargs["payload"]
    parts = sent_payload["contents"][0]["parts"]
    assert any("inlineData" in p and p["inlineData"]["mimeType"] == "video/mp4" for p in parts)

    # Resumable Files API upload path when video > INLINE_VIDEO_MAX_BYTES
    with (
        mock.patch.object(google_provider, "INLINE_VIDEO_MAX_BYTES", 64),
        mock.patch("adapters.providers.google.env.require", return_value="test-key"),
        mock.patch(
            "adapters.providers.google._upload_file",
            return_value="https://files.example/abc123",
        ) as m_up,
        mock.patch("adapters.providers.google.network.call", return_value=fake_json) as m_big,
    ):
        out_big = google_provider.analyze_video(
            small_vid,
            system="Audit strictly.",
            prompt="Score big video.",
            schema={"type": "OBJECT", "properties": {"score": {"type": "NUMBER"}}},
        )
    assert m_up.called
    assert out_big["answer"] == {"score": 9.1}
    gen_payload = m_big.call_args.kwargs["payload"]
    assert any(
        "fileData" in p and p["fileData"]["fileUri"] == "https://files.example/abc123"
        for p in gen_payload["contents"][0]["parts"]
    )


def test_elevenlabs_music_negative_clauses_and_delivery_settings():
    sections = el_provider._build_music_sections(
        "warm acoustic solo piano, no drums, without percussion, zero heavy bass, gentle strings",
        24.0,
        energy="low",
    )
    assert sections and isinstance(sections, list)
    neg = " ".join(s for sec in sections for s in sec.get("negative_styles", [])).lower()
    pos = " ".join(s for sec in sections for s in sec.get("positive_styles", [])).lower()
    assert "drums" in neg and "percussion" in neg
    assert "driving beat" not in pos and "tight groove" not in pos and "no drums" not in pos

    # exact regression: plain newsroom prompt with "No drums, no vocals, no risers or hits"
    news_sections = el_provider._build_music_sections(
        "quiet muted-synth pulse. No drums, no vocals, no risers or hits",
        36.5,
        energy="low",
    )
    news_neg = " ".join(s for sec in news_sections for s in sec.get("negative_styles", [])).lower()
    news_pos = " ".join(s for sec in news_sections for s in sec.get("positive_styles", [])).lower()
    assert "drums" in news_neg and "vocals" in news_neg and "risers or hits" in news_neg
    assert "no drums" not in news_pos and "steady modern groove" not in news_pos
    assert "clean percussive pocket" not in news_pos and "clean rhythmic pulse" not in news_pos

    # Multi-line open:/groove:/avoid: override preserves explicit bands and exclusions
    ml_sections = el_provider._build_music_sections(
        "quiet muted-synth underscore\nopen: sparse analog pad\ngroove: soft muted arpeggio\navoid: drums, risers",
        30.0,
    )
    ml_neg = " ".join(s for sec in ml_sections for s in sec.get("negative_styles", [])).lower()
    ml_pos = " ".join(s for sec in ml_sections for s in sec.get("positive_styles", [])).lower()
    assert "drums" in ml_neg and "risers" in ml_neg
    assert "sparse analog pad" in ml_pos and "soft muted arpeggio" in ml_pos

    vs_fast = el_provider._delivery_voice_settings("energetic punchy", speed=1.12)
    vs_calm = el_provider._delivery_voice_settings("calm restrained warm", speed=0.95)
    assert vs_fast["speed"] == 1.12 and vs_fast["style"] > vs_calm["style"]
    assert vs_calm["stability"] > vs_fast["stability"]


def test_audio_tight_cuts_trims_dead_silences_and_remaps_words(tmp_path):
    # 0.6s speech -> 1.1s dead silence -> 0.6s speech
    src_wav = _make_wav(tmp_path / "raw.wav", [(0.6, 0.5), (1.1, 0.0), (0.6, 0.5)])
    words = [
        {"text": "First", "start": 0.05, "end": 0.50},
        {"text": "Second", "start": 1.75, "end": 2.20},
    ]
    out_wav = tmp_path / "tight.wav"
    res = audio_adapter.apply_tight_cuts(src_wav, out_wav, words=words, max_pause_s=0.25)
    assert res["removed_s"] > 0.5
    assert res["trimmed_s"] < 1.8
    assert res["words"][0]["start"] == pytest.approx(0.05, abs=0.05)
    assert res["words"][1]["start"] < 1.2


def test_visual_stage_framing_scale_dark_stage_and_stale_strip_cleanup(tmp_path):
    ig = frames.size("instagram/reel")
    assert ig["visual_stage"] == [60, 180, 1020, 1540]

    # framing.scale multiplies ABOVE cover-scale (never shrinks below cover!)
    clip = _make_mp4(tmp_path / "wide.mp4", width=640, height=360, dur_s=2.0)
    tl = {
        "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": ig["safe"], "visual_stage": ig["visual_stage"]},
        "duration_s": 2.0,
        "_media_root": str(tmp_path),
        "tracks": {
            "visuals": [
                {"id": "v1", "source": clip.name, "kind": "video", "start": 0.0, "end": 2.0,
                 "framing": {"shape": "full", "scale": 1.25}}
            ],
            "beats": [], "captions": [], "audio": {}, "end_card": {"enabled": False},
        },
    }
    cmds = video_engine.build_effectcraft_commands(tl)
    scale_cmds = [
        c for c in cmds
        if c["command"] == "prop.set"
        and c["params"].get("path") == "transform/scale"
        and str(c["params"].get("layer", "")).startswith("clip00.")
    ]
    assert scale_cmds
    assert scale_cmds[0]["params"]["value"][0] > 600.0

    # stale strip PNGs cleared before cut_review_strips writes new ones
    strips_dir = tmp_path / "strips"
    strips_dir.mkdir()
    stale = strips_dir / "strip-99-old.png"
    stale.write_bytes(b"stale")
    created = video_engine.cut_review_strips(clip, [0.5], strips_dir)
    assert created and not stale.exists()

    # all-dark rendered video fails `stage` check in video_verify.measure_output
    ws = corekit.stage(tmp_path / "ws")
    run_id = "r_dark001"
    out_dir = ws.path("runs", run_id, "final")
    out_dir.mkdir(parents=True, exist_ok=True)
    dark_vid = _make_mp4(out_dir / "black.mp4", width=320, height=568, dur_s=2.0, color="0x000000")
    tl_dark = {
        "canvas": {"width": 320, "height": 568, "fps": 15, "safe": [20, 40, 300, 520]},
        "duration_s": 2.0,
        "presenter": {"mode": "virtual_figure"},
        "tracks": {"visuals": [], "beats": [], "captions": [], "audio": {}},
    }
    record = {"id": "v_out", "file": "final/black.mp4", "size": "instagram/reel", "width": 320, "height": 568}
    rows, _look, _warnings, _written = video_verify.measure_output(ws, run_id, record, timeline_doc=tl_dark)
    stage_rows = [r for r in rows if r.get("check") == "stage"]
    assert stage_rows and stage_rows[0]["status"] == "fail"


# --- Sprint 2 Tests -----------------------------------------------------------------------------


def test_scene_analysis_and_foreground_matte_offline(tmp_path):
    bright_vid = _make_mp4(tmp_path / "daylight.mp4", width=270, height=480, dur_s=1.2, color="0xf6f3ee", with_audio=True)
    sa = scene_analysis.analyze_run_media([bright_vid], music_path=bright_vid)
    assert sa["surface_polarity"] == "light"
    shot0 = sa["clips"][0]["shots"][0]
    assert shot0["recommended_caption_band"] in ("lower-safe", "upper-safe", "mid-safe")
    assert shot0["recommended_poster_anchor"] in ("top", "bottom", "center", "split_top_bottom")
    assert sa["music"]["first_onset_s"] is not None

    matte_out = tmp_path / "matte.mp4"
    m_res = matte_adapter.generate_foreground_matte(bright_vid, matte_out, analysis_side=160)
    assert Path(m_res["matte_file"]).is_file() and Path(m_res["matte_file"]).stat().st_size > 500


def test_sprint2_dual_engine_parity_light_mode_layouts_words_and_closings(tmp_path):
    cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((160, 480, 4), np.uint8))
    clip = _make_mp4(tmp_path / "pres.mp4", width=640, height=360, dur_s=4.0, color="0xf6f3ee")
    matte_clip = _make_mp4(tmp_path / "matte.mp4", width=640, height=360, dur_s=4.0, color="0xffffff", with_audio=False)

    # Kit fonts CSS includes all 3 new Sprint 2 OFL fonts
    css = video_engine._kit_font_faces_css()
    for fam in ("JetBrains Mono", "Oswald", "Plus Jakarta Sans"):
        assert fam in css

    # 1. 16:9 `behind-head` layout unlock + foreground matte + floating SVG + Scribe word_starts + Light Mode
    tl_16x9 = {
        "canvas": {"width": 1920, "height": 1080, "fps": 30, "safe": [96, 54, 1824, 972]},
        "duration_s": 5.0,
        "_media_root": str(tmp_path),
        "surface": "light",
        "colours": {"accent": "#2d6a4f", "ink": "#18221e", "paper": "#f7f5f0", "on_accent": "#ffffff"},
        "presenter": {"layout": "behind-head", "source": clip.name, "matte": matte_clip.name},
        "tracks": {
            "visuals": [{"id": "v1", "source": clip.name, "matte": matte_clip.name, "kind": "video", "start": 0.0, "end": 5.0}],
            "beats": [
                {"id": "bh1", "device": "title", "placement": "behind-head", "start": 0.2, "end": 2.0, "text": "SCALE"},
                {"id": "fl1", "device": "floating", "placement": "overlay", "start": 1.0, "end": 2.8,
                 "svg": '<svg viewBox="0 0 40 40"><circle cx="20" cy="20" r="18" fill="#2d6a4f"/></svg>'},
                {"id": "up1", "device": "hook", "placement": "upper", "start": 0.0, "end": 1.8, "text": "Why *calm* wins"},
            ],
            "captions": [
                {"start": 0.4, "end": 2.2, "text": "Built for *real* craft", "ground": "none", "stress": "accent", "motion": "editorial",
                 "words": [{"text": "Built", "start": 0.4}, {"text": "for", "start": 0.65}, {"text": "real", "start": 0.95, "stress": True}, {"text": "craft", "start": 1.35}]}
            ],
            "end_card": {
                "enabled": True, "mode": "minimal_subject_aware", "anchor": "split_top_bottom",
                "start": 3.0, "duration_s": 2.0, "logo_file": "logo.png", "logo_max_w_pct": 0.48,
                "headline": "Calm *morning* visits", "url": "clinic.example",
            },
        },
    }
    comp = tmp_path / "comp1"
    comp.mkdir()
    hf = video_engine._build_hyperframes_html(tl_16x9, comp_dir=comp)
    assert 'id="composition" class="layout-behind-head surface-light"' in hf
    assert 'id="avatar-card"' not in hf
    assert 'id="presenter-full"' in hf
    assert 'id="fg-matte-canvas"' in hf
    assert 'class="beat d-floating over-presenter' in hf
    assert "data-word-starts='[0.4, 0.65, 0.95, 1.35]'" in hf
    assert "anchor-split_top_bottom" in hf and "split-top" in hf and "split-bottom" in hf
    assert '"Baskervville"' in hf

    ec = video_engine.build_effectcraft_commands(tl_16x9)
    ec_cmd_names = [c["command"] for c in ec]
    assert "layer.setTrackMatte" in ec_cmd_names
    assert "edit.pasteSvg" in ec_cmd_names
    exprs = [str(c["params"].get("expression") or "") for c in ec if c["command"] == "prop.setExpression"]
    assert any("[0.4, 0.65, 0.95, 1.35]" in e for e in exprs)
    shades = [c["params"] for c in ec if c["command"] == "layer.newSolid" and "shade" in str(c["params"].get("name", ""))]
    assert shades and all(s["color"].lower() != "#000000" for s in shades)

    # 2. All 4 new closing layouts + non-black `fade_black` across both engines
    for mode, hf_marker, ec_marker in (
        ("kinetic_poster_close", "kinetic-poster", "end.backdrop"),
        ("depth_reveal_close", 'id="end-depth"', "end.depth.blur"),
        ("clean_action_pill", 'id="end-pill"', "end.pill"),
        ("fade_black", 'id="end-fade"', "end.backdrop"),
    ):
        tl_m = {
            "canvas": {"width": 1080, "height": 1920, "fps": 30},
            "duration_s": 5.0,
            "_media_root": str(tmp_path),
            "colours": {"accent": "#e07a4f", "ink": "#18171a", "paper": "#f4f1ec", "on_accent": "#ffffff"},
            "tracks": {
                "visuals": [{"id": "v1", "source": clip.name, "kind": "video", "start": 0.0, "end": 5.0}],
                "beats": [], "captions": [],
                "end_card": {
                    "enabled": True, "mode": mode, "start": 3.0, "duration_s": 2.0,
                    "logo_file": "logo.png", "headline": "Make it *clear*", "cta": "Try free", "url": "brand.example",
                },
            },
        }
        hf_m = video_engine._build_hyperframes_html(tl_m)
        ec_m = video_engine.build_effectcraft_commands(tl_m)
        assert hf_marker in hf_m, f"{mode} missing {hf_marker} in HyperFrames"
        assert any(c["params"].get("name") == ec_marker for c in ec_m), f"{mode} missing {ec_marker} in EffectCraft"
        if mode == "fade_black":
            bd = [c["params"]["color"] for c in ec_m if c["params"].get("name") == "end.backdrop"]
            assert bd and bd[0].lower() != "#000000"


# --- Sprint 3 Tests -----------------------------------------------------------------------------


def test_hooks_guide_three_vendor_and_critic(tmp_path):
    # 1. hooks.md auto-injected by core.guide.direct()
    d_text = guide.direct()
    assert "Reference Beat-Map Script Adapter" in d_text
    assert "Frame-0" in d_text
    assert "Viral-Reference Ordinary Casting" in d_text
    assert 'resolution: "2k"' in d_text

    # 2. Offline Three.js vendor files present in kit/vendor/
    vdir = video_engine.kit_vendor_dir()
    assert (vdir / "three.min.js").is_file()
    assert (vdir / "three_scene_runtime.js").is_file()
    assert "OpenClipsThree" in (vdir / "three_scene_runtime.js").read_text(encoding="utf-8")

    # 3. Pre-Verdict Gemini Critic (mocked google.analyze_video)
    out_vid = _make_mp4(tmp_path / "out.mp4", dur_s=1.2)
    ref_vid = _make_mp4(tmp_path / "ref.mp4", dur_s=1.2)
    fake_critic = {
        "answer": {
            "overall_score": 8.4,
            "verdict": "local_fix",
            "hook_0_2s": {"score": 8.5, "notes": "Strong Frame-0 visual"},
            "reference_fidelity": {"score": 8.2, "notes": "Matches style"},
            "typography_and_layout": {"score": 7.6, "notes": "Shift upper hook down 24px"},
            "audio_and_pacing": {"score": 8.8, "notes": "Clean voice"},
            "closing_frame": {"score": 8.9, "notes": "Crisp poster close"},
            "strengths": ["Tight pacing"],
            "blocking_defects": [],
            "local_zero_cost_fixes": [{"target": "hook_overlay", "action": "shift_y", "detail": "Move +24px down"}],
        },
        "usd": 0.042,
        "usage": {"in": 1400, "out": 210},
        "finish": "STOP",
    }
    with mock.patch("adapters.critic.google_provider.analyze_video", return_value=fake_critic):
        c_res = critic_adapter.critique_render(out_vid, reference_mp4=ref_vid, style_slug="faceless-story", brand_name="Northwind")
    assert c_res["verdict"] == "local_fix"
    assert c_res["overall_score"] == 8.4
    assert len(c_res["local_zero_cost_fixes"]) == 1


def test_caption_safe_height_and_critic_prompt(tmp_path):
    # 1. Vertical 9:16 HyperFrames captions sit safely above bottom player bar (>= 18%) & honor explicit lower y
    tl_vert = {
        "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [96, 250, 984, 1500]},
        "duration_s": 5.0,
        "_media_root": str(tmp_path),
        "colours": {"accent": "#d99b26", "ink": "#14100f", "paper": "#f2eadc", "on_accent": "#14100f"},
        "tracks": {
            "visuals": [],
            "beats": [],
            "audio": {},
            "end_card": {"enabled": False},
            "captions": [
                {"start": 0.2, "end": 2.0, "text": "Beneath a quiet wall", "ground": "outline", "stress": "accent",
                 "font_px": 88, "words": [{"text": "Beneath"}, {"text": "a"}, {"text": "quiet"}, {"text": "wall", "stress": True}]},
                {"start": 2.1, "end": 4.0, "text": "Eighteen stories deep", "ground": "outline", "stress": "accent",
                 "font_px": 88, "y": 1480},
            ],
        },
    }
    hf_vert = video_engine._build_hyperframes_html(tl_vert)
    assert "bottom: 21.9%;" in hf_vert
    assert "-webkit-text-stroke: 9px #06070a;" in hf_vert
    assert ";bottom:396px" in hf_vert
    assert "const snapDur = Math.min(dur, 0.14);" in hf_vert
    # Accent highlight stays vivid gold rather than washing out to pale beige
    hi = video_engine._vivid_dark_highlight("#d99b26")
    assert hi.startswith("#") and int(hi[1:3], 16) >= 240 and int(hi[5:7], 16) <= 65

    # 2. Landscape 16:9 keeps bottom: 8.0%
    tl_land = {**tl_vert, "canvas": {"width": 1920, "height": 1080, "fps": 30}}
    assert "bottom: 8.0%;" in video_engine._build_hyperframes_html(tl_land)

    # 3. Pre-Verdict Critic enforces 4-second interactive state rule, 9:16 caption height, and presenter realism
    c_prompt = critic_adapter._build_critic_prompt(
        style_slug="natural-studio-presenter", brand_name="Lumen", has_reference=True
    )
    assert "4-SECOND INTERACTIVE VISUAL STATE RULE" in c_prompt
    assert "below 82% height" in c_prompt
    assert "plastic/waxy/over-smiling" in c_prompt


def test_wave2_voice_and_balanced_velvety_close() -> None:
    """Transparent studio voice, expressive ElevenLabs, and balanced velvety close."""
    from adapters import audio as audio_adapter, video_engine
    from adapters.providers import elevenlabs as el_provider

    # 1. Transparent voice DSP without breath-chopping agate or brickwall compressor
    assert "agate" not in audio_adapter.GATE
    assert "acompressor" not in audio_adapter.VOICE_EQ

    # 2. Natural expressive ElevenLabs voice settings (calm still steadier than fast, never flat 0.62)
    vs_calm = el_provider._delivery_voice_settings("calm authoritative documentary narrator", 1.0)
    vs_fast = el_provider._delivery_voice_settings("energetic punchy fast creator", 1.15)
    assert 0.38 <= vs_calm["stability"] <= 0.48
    assert vs_calm["stability"] > vs_fast["stability"]
    assert vs_calm["use_speaker_boost"] is True
    assert vs_calm["style"] >= 0.25

    # 3. Balanced zero-orphan velvety kinetic_poster_close
    tl = {
        "canvas": {"width": 1920, "height": 1080, "fps": 30},
        "duration_s": 10.0,
        "end_card": {
            "enabled": True,
            "mode": "kinetic_poster_close",
            "t0": 6.0,
            "headline": "Hear the full Northwind story",
            "url": "northwind.example",
        },
        "tracks": {"beats": [], "visuals": [], "captions": []},
    }
    html_out = video_engine._build_hyperframes_html(tl)
    assert "text-wrap: balance;" in html_out
    assert 'duration: 0.72, stagger: 0.13, ease: "power3.out"' in html_out


RIG = """
globalThis.window = globalThis; require(process.argv[1]);
const at = OpenClipsCameraRig.buildEvaluator([{t: 0, x: 540, y: 960, scale: 1}, {t: 2, x: 540, y: 960, scale: 1},
  {t: 2.5, x: 700, y: 640, scale: 8}, {t: 4, x: 700, y: 640, scale: 8}], {});
console.log(JSON.stringify([0, .5, 1.5, 2, 2.5, 3.2, 4].map((t) => [at(t).x, at(t).y, at(t).scale])));
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_the_camera_stands_still_while_it_holds():
    """It used to shrink the picture to 73% on its way to a dive that came after a hold."""
    rig = Path(__file__).resolve().parent.parent / "kit" / "camera_rig.js"
    done = subprocess.run(["node", "-e", RIG, str(rig)], capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True)
    held = json.loads(done.stdout)
    assert np.allclose(held[:4], [540, 960, 1]) and np.allclose(held[4:], [700, 640, 8])


def test_wave3_camera_rig_bounded_sfx_and_v3_voice(tmp_path) -> None:
    """Bounded SFX trim, eleven_v3 stability snap, and 3D camera rig."""
    import numpy as np
    from adapters import audio as audio_adapter
    from adapters.providers import elevenlabs as el_provider

    # 1. kit/camera_rig.js exists with smooth Van Wijk-Nuij log-scale spline & directional motion blur
    rig_js = (Path(__file__).resolve().parent.parent / "kit" / "camera_rig.js").read_text(encoding="utf-8")
    assert "OpenClipsCameraRig" in rig_js
    assert "Math.log" in rig_js and "Math.exp" in rig_js
    assert "stdDeviation" in rig_js

    # 2. Bounded SFX trimming stops long typing loops cleanly at max_duration_s (zero bleed past cut)
    long_sfx = tmp_path / "type_long.wav"
    sr = audio_adapter.SR
    tone = np.full((2, sr * 3), 0.35, dtype=np.float64)
    audio_adapter.write_wav(long_sfx, tone)
    out_wav = tmp_path / "mix.wav"
    audio_adapter.build_mixdown(
        out_wav,
        sfx_paths=[(long_sfx, 0.2, 0.0, 0.5, 0.04)],
        duration_s=2.5,
        clean_voice=False,
        work_dir=tmp_path / "work",
    )
    mixed = audio_adapter.read_pcm(out_wav, channels=2)
    active_rms = float(np.sqrt(np.mean(mixed[:, int(0.25 * sr):int(0.65 * sr)] ** 2)))
    tail_rms = float(np.sqrt(np.mean(mixed[:, int(1.6 * sr):] ** 2)))
    assert active_rms > 0.05
    assert tail_rms < active_rms * 0.02, f"Expected trimmed SFX tail well below active level (active={active_rms}, tail={tail_rms})"

    # 3. eleven_v3 discrete stability snap + cinematic emotional delivery preset
    v3_cin = el_provider._delivery_voice_settings("cinematic emotional warm", 1.0, model_id="eleven_v3")
    v3_doc = el_provider._delivery_voice_settings("calm documentary narrator", 1.0, model_id="eleven_v3")
    v4_cin = el_provider._delivery_voice_settings("cinematic emotional luxury", 1.0, model_id="eleven_multilingual_v2")
    assert v3_cin["stability"] in (0.0, 0.5, 1.0) and v3_cin["stability"] == 0.0
    assert v3_doc["stability"] == 0.5
    assert v4_cin["stability"] == 0.32 and v4_cin["style"] == 0.48


def test_wave4_seed_audio_and_audio_dna_and_seedance_native_audio(tmp_path):
    """Wave 4 systemic upgrades: Seed Audio 1.5 adapter, Audio DNA DSP analyzer, and Seedance native audio."""
    from adapters.providers import byteplus, openclips_api
    from tools import audio_analyze
    import yaml

    # 1. Registry holds `seed-audio-1.5` and `sound: true` on seedance models
    reg = yaml.safe_load((Path(__file__).resolve().parent.parent / "config" / "models.yaml").read_text())
    sa_rec = reg["models"]["seed-audio-1.5"]
    assert sa_rec["provider"] == "byteplus"
    assert sa_rec["api_id"] == "dola-seed-audio-1-5-261128"
    assert "audio_sfx" in sa_rec["does"] and "audio_separate" in sa_rec["does"]
    assert reg["models"]["openclips-video"]["makes"]["sound"] is True
    assert reg["models"]["seedance-2.5"]["makes"]["sound"] is True

    # 2. BytePlus & OpenClips API adapters honor `generate_audio` / `audio_mode: "native"`
    bp_rec = reg["models"]["seedance-2.5"]
    req_silent = byteplus.prepare(bp_rec, {"prompt": "test", "shape": "9:16", "resolution": "720p", "seconds": 8})
    req_native = byteplus.prepare(bp_rec, {"prompt": "test", "shape": "9:16", "resolution": "720p", "seconds": 8, "audio_mode": "native"})
    assert req_silent["generate_audio"] is False
    assert req_native["generate_audio"] is True

    oc_rec = reg["models"]["openclips-video"]
    oc_default = openclips_api.prepare(oc_rec, {"prompt": "test", "shape": "9:16", "resolution": "720p", "seconds": 10})
    oc_native = openclips_api.prepare(oc_rec, {"prompt": "test", "shape": "9:16", "resolution": "720p", "seconds": 10, "audio_mode": "native"})
    assert "generateAudio" not in oc_default["params"]
    assert oc_native["params"]["generateAudio"] is True

    # 3. Audio DNA DSP functions (spectrum, pitch F0, BPM, SFX event detection) on synthetic waveforms
    sr = 24000
    t = np.arange(sr * 4, dtype=np.float32) / sr
    # 220 Hz sine -> female_bright pitch register + lowmid/bass spectral peak
    female_tone = 0.25 * np.sin(2.0 * np.pi * 220.0 * t)
    p_info = audio_analyze.estimate_pitch_f0(female_tone, sr)
    assert p_info["register_hint"] == "female_bright"
    assert 205.0 <= p_info["median_f0_hz"] <= 235.0

    # 120 BPM pulse (0.5 s spacing) -> BPM estimate near 120
    pulse = np.zeros_like(t)
    for beat_t in np.arange(0.0, 3.8, 0.5):
        i0 = int(beat_t * sr)
        pulse[i0 : i0 + 1200] = 0.5 * np.sin(2.0 * np.pi * 100.0 * np.arange(1200) / sr)
    bpm_info = audio_analyze.estimate_bpm(pulse, sr)
    assert bpm_info["bpm"] is not None and 115.0 <= bpm_info["bpm"] <= 125.0

    # Discrete SFX transient hits at 0.5s and 2.2s
    sfx_wave = np.zeros_like(t)
    sfx_wave[int(0.5 * sr) : int(0.8 * sr)] = 0.4 * np.sin(2.0 * np.pi * 1800.0 * np.arange(int(0.3 * sr)) / sr)
    sfx_wave[int(2.2 * sr) : int(2.6 * sr)] = 0.35 * np.sin(2.0 * np.pi * 140.0 * np.arange(int(0.4 * sr)) / sr)
    events = audio_analyze.detect_sfx_events(sfx_wave, sr, threshold_dbfs=-30.0)
    assert len(events) == 2
    assert events[0]["character"] == "marker_or_paper_or_click"
    assert events[1]["character"] == "sub_hit_or_thump"

    spec = audio_analyze.analyze_spectrum_and_rms(sfx_wave, sr)
    assert spec["rms_dbfs"] > -30.0 and abs(sum(spec["bands_pct"].values()) - 100.0) < 1.5

    # 4. Seed Audio 1.5 separation helper builds valid BytePlus data:audio/mp3 payload (mocked network)
    fake_mp3 = tmp_path / "ref.mp3"
    fake_mp3.write_bytes(b"ID3FAKE")
    captured = {}

    def _fake_call(method, url, *, headers=None, payload=None, data=None, timeout=180):
        captured["url"] = url
        captured["payload"] = payload
        return {
            "id": "sa_1",
            "model": "dola-seed-audio-1-5-261128",
            "content": {"audios": [{"url": "https://example.test/sfx.wav", "type": "sfx"}]},
            "usage": {"duration_ms": 10000},
        }

    def _fake_dl(url, dest, **kw):
        Path(dest).write_bytes(b"RIFFWAVE")
        return Path(dest)

    with mock.patch("adapters.env.require", return_value="fake-key"), \
         mock.patch("adapters.network.call", side_effect=_fake_call), \
         mock.patch("adapters.network.download", side_effect=_fake_dl):
        sep = byteplus.seed_audio_separate(fake_mp3, tmp_path / "stems")
    assert captured["url"].endswith("/contents/generations")
    assert captured["payload"]["content"][0]["role"] == "separate_audio"
    assert captured["payload"]["content"][0]["audio_url"]["url"].startswith("data:audio/mp3;base64,")
    assert "sfx" in sep["stems"] and Path(sep["stems"]["sfx"]).is_file()
