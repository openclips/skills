"""Unit tests for Slice 2.2 native audio, YuNet face framing, and dual-engine video adapters.

Zero network calls; external CLI subprocesses are mocked while DSP math, beat-drop detection,
audio ducking, tight-cut energy/retake logic, safe-zone eye framing geometry, EffectCraft
command compilation, and OpenCV contact-strip tiling run on real NumPy/OpenCV data.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
import wave
from pathlib import Path

import cv2
import numpy as np
import pytest

from adapters import audio, face, renderer, video_engine


def _make_sine(freq_hz: float, duration_s: float, *, amp: float = 0.5, sr: int = audio.SR) -> np.ndarray:
    t = np.arange(int(round(duration_s * sr)), dtype=np.float64) / sr
    return amp * np.sin(2.0 * np.pi * freq_hz * t)


def _write_synthetic_video(path: Path, *, width: int = 160, height: int = 240, fps: int = 30, frames_bgr: list[np.ndarray]) -> Path:
    """Write a real local video readable by cv2.VideoCapture for strip & audit tests."""
    for codec, suffix in (("mp4v", ".mp4"), ("MJPG", ".avi")):
        target = path.with_suffix(suffix)
        writer = cv2.VideoWriter(str(target), cv2.VideoWriter_fourcc(*codec), float(fps), (width, height))
        if writer.isOpened():
            for frame in frames_bgr:
                writer.write(frame)
            writer.release()
            cap = cv2.VideoCapture(str(target))
            ok = cap.isOpened() and int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) >= len(frames_bgr) - 2
            cap.release()
            if ok:
                return target
        else:
            writer.release()
    raise RuntimeError("No working OpenCV VideoWriter codec available in test environment")


# =============================================================================
# Architecture purity checks
# =============================================================================


def test_adapters_never_import_core():
    root = Path(__file__).resolve().parent.parent
    for name in ("audio.py", "face.py", "video_engine.py"):
        tree = ast.parse((root / "adapters" / name).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not (alias.name == "core" or alias.name.startswith("core.")), f"{name} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not (mod == "core" or mod.startswith("core.")), f"{name} imports from {mod}"


# =============================================================================
# adapters/audio.py tests
# =============================================================================


def test_audio_constants_and_db2lin():
    assert audio.SR == 48000
    assert audio.DEFAULT_TARGET_LUFS == -14.0
    assert audio.DEFAULT_DUCK_DB == -16.0
    assert audio.DEFAULT_TRUE_PEAK_DB == -2.0
    assert audio.db2lin(0.0) == pytest.approx(1.0)
    assert audio.db2lin(-20.0) == pytest.approx(0.1)
    assert audio.db2lin(-6.0) == pytest.approx(0.501187, rel=1e-3)


def test_write_wav_and_read_pcm(tmp_path, monkeypatch):
    stereo = np.vstack([_make_sine(440.0, 0.2, amp=0.5), _make_sine(880.0, 0.2, amp=0.25)])
    wav_path = audio.write_wav(tmp_path / "sub" / "tone.wav", stereo)
    assert wav_path.is_file()
    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getframerate() == audio.SR
        assert wf.getsampwidth() == 2
        assert wf.getnframes() == stereo.shape[1]

    # Mock FFmpeg seam for read_pcm
    raw_bytes = stereo.T.astype(np.float32).tobytes()
    seen_args = []

    def fake_ffmpeg(args, *, binary=False, timeout=1800):
        seen_args.append((args, binary))
        return subprocess.CompletedProcess(args, 0, stdout=raw_bytes if binary else "", stderr=b"" if binary else "")

    monkeypatch.setattr(audio, "_run_ffmpeg", fake_ffmpeg)
    decoded = audio.read_pcm(wav_path, channels=2)
    assert decoded.shape == stereo.shape
    assert decoded.dtype == np.float64
    assert np.allclose(decoded, stereo, atol=1e-5)
    assert seen_args[0][1] is True


def test_loudnorm_two_pass_and_measure_loudness(tmp_path, monkeypatch):
    calls = []

    def fake_ffmpeg(args, *, binary=False, timeout=1800):
        calls.append(args)
        af = args[args.index("-af") + 1] if "-af" in args else ""
        if "print_format=json" in af:
            payload = json.dumps({
                "input_i": "-18.40",
                "input_tp": "-3.20",
                "input_lra": "6.50",
                "input_thresh": "-28.80",
                "target_offset": "0.35",
            })
            return subprocess.CompletedProcess(args, 0, stdout="", stderr=f"[Parsed_loudnorm]\n{payload}\n")
        if "ebur128=peak=true" in af:
            summary = (
                "Summary:\n"
                "  Integrated loudness:\n"
                "    I:         -14.1 LUFS\n"
                "  Loudness range:\n"
                "    LRA:         5.4 LU\n"
                "  True peak:\n"
                "    Peak:       -1.6 dBFS\n"
            )
            return subprocess.CompletedProcess(args, 0, stdout="", stderr=summary)
        Path(args[-1]).write_bytes(b"RIFFfake")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(audio, "_run_ffmpeg", fake_ffmpeg)
    src = tmp_path / "in.wav"
    dst = tmp_path / "out.wav"
    src.write_bytes(b"RIFFin")

    res = audio.loudnorm(src, dst, target=-14.0, pre="highpass=f=90", lra=9.0)
    assert len(calls) == 2
    assert "highpass=f=90,loudnorm=I=-14.0:TP=-2.0:LRA=9.0:print_format=json" in calls[0]
    assert "linear=true" in calls[1][calls[1].index("-af") + 1]
    assert res == {
        "file": str(dst),
        "measured_i": -18.4,
        "measured_tp": -3.2,
        "measured_lra": 6.5,
        "target_lufs": -14.0,
    }

    measured = audio.measure_loudness(dst)
    assert measured == {"integrated_lufs": -14.1, "true_peak_db": -1.6, "lra": 5.4}


def test_envelope_space_and_put():
    # Envelope rises on loud speech burst and decays in silence
    n = audio.SR * 2
    sig = np.zeros((2, n), dtype=np.float64)
    burst = _make_sine(300.0, 0.5, amp=0.5)
    audio.put(sig, burst, at=0.5)
    env = audio.envelope(sig, attack=0.03, release=0.2)
    assert env.shape == (n,)
    assert env.min() >= 0.0 and env.max() <= 1.0
    assert env[int(0.2 * audio.SR)] < 0.05
    assert env[int(0.8 * audio.SR)] > 0.85
    assert env[int(1.8 * audio.SR)] < 0.1

    # Negative-offset put clips leading portion accurately
    buf = np.zeros((2, audio.SR), dtype=np.float64)
    ramp = np.linspace(0.0, 1.0, audio.SR)
    audio.put(buf, ramp, at=-0.5)
    assert buf[0, 0] == pytest.approx(0.5, abs=1e-3)
    assert buf[0, audio.SR // 2] == pytest.approx(0.0)

    # Space reverb preserves 12 ms dry pre-delay before wet tail begins
    impulse = np.zeros((2, audio.SR), dtype=np.float64)
    impulse[:, 100] = 1.0
    wet = audio.space(impulse, wet_db=-12.0, decay=0.5, seed=7)
    pre_delay_samples = int(0.012 * audio.SR)
    # Between sample 101 and sample 100 + pre_delay_samples - 1, reverb must be strictly silent
    assert np.max(np.abs(wet[:, 101:100 + pre_delay_samples])) < 1e-10
    # After 12 ms pre-delay, reverb tail is present
    assert np.max(np.abs(wet[:, 100 + pre_delay_samples:100 + pre_delay_samples + 4000])) > 1e-3


def test_detect_drop_from_pcm_and_path(tmp_path, monkeypatch):
    # Quiet 6.0 s build (-42 dB) followed by loud 4.0 s drop (-6 dB) -> drop at ~6.0 s
    quiet = _make_sine(220.0, 6.0, amp=audio.db2lin(-42.0))
    loud = _make_sine(220.0, 4.0, amp=audio.db2lin(-6.0))
    song = np.concatenate([quiet, loud])
    drop_s = audio.detect_drop_from_pcm(song, within=90.0, rise_db=12.0)
    assert drop_s is not None
    assert abs(drop_s - 6.0) <= 0.05

    # Steady song with no break returns None
    flat = _make_sine(220.0, 10.0, amp=0.3)
    assert audio.detect_drop_from_pcm(flat, within=90.0, rise_db=12.0) is None

    # Too short (< 6 s) returns None
    short = _make_sine(220.0, 3.0, amp=0.5)
    assert audio.detect_drop_from_pcm(short) is None

    # Path wrapper calls read_pcm -> detect_drop_from_pcm
    monkeypatch.setattr(audio, "read_pcm", lambda path, channels=1: song[np.newaxis, :])
    assert audio.detect_drop(tmp_path / "song.wav") == drop_s


def test_find_tight_cuts_edges_pauses_retakes_and_frame_snapping():
    # Build 12 s mono audio with:
    # - Phrase 1 (retake take 1, 0.5-1.5s): "Today we show you how"
    # - Phrase 2 (retake take 2, 2.5-3.8s): "Today we show you how it works" -> KEPT (last take!)
    # - Long 2.0s dead silence (3.8-5.8s)
    # - Phrase 3 (5.8-7.0s): "Watch this result" (real speech starts 0.15s earlier than ASR says!)
    total_s = 10.0
    mono = np.random.default_rng(42).normal(0.0, audio.db2lin(-58.0), int(total_s * audio.SR))

    def add_speech(t0: float, t1: float):
        a, b = int(t0 * audio.SR), int(t1 * audio.SR)
        mono[a:b] += _make_sine(260.0, (b - a) / audio.SR, amp=0.25)

    add_speech(0.50, 1.50)   # retake 1 (should be dropped)
    add_speech(2.50, 3.80)   # final take (should be kept)
    add_speech(5.65, 7.00)   # real speech starts at 5.65s even though ASR claims 5.80s!

    words = [
        # Retake 1 (indices 0..4)
        {"word": "Today", "start": 0.50, "end": 0.68},
        {"word": "we", "start": 0.70, "end": 0.85},
        {"word": "show", "start": 0.87, "end": 1.05},
        {"word": "you", "start": 1.07, "end": 1.25},
        {"word": "how", "start": 1.27, "end": 1.50},
        # Final take (indices 5..11) — repeats 5/5 opening words within 4 phrases / 45s
        {"word": "Today", "start": 2.50, "end": 2.68},
        {"word": "we", "start": 2.70, "end": 2.85},
        {"word": "show", "start": 2.87, "end": 3.05},
        {"word": "you", "start": 3.07, "end": 3.25},
        {"word": "how", "start": 3.27, "end": 3.45},
        {"word": "it", "start": 3.47, "end": 3.60},
        {"word": "works", "start": 3.62, "end": 3.80},
        # Next phrase after 2.0s dead silence (indices 12..14), ASR start 0.15s late
        {"word": "Watch", "start": 5.80, "end": 6.10},
        {"word": "this", "start": 6.12, "end": 6.45},
        {"word": "result", "start": 6.48, "end": 7.00},
    ]

    fps = 30
    cuts = audio.find_tight_cuts(mono, words, fps=fps, max_pause_s=0.25, breath_s=0.12)
    assert len(cuts) == 2

    # Retake 1 (words 0..4) dropped; kept cuts begin at word index 5
    assert cuts[0]["words"] == [5, 11]
    assert cuts[0]["after"] == ""
    assert cuts[1]["words"] == [12, 14]
    assert cuts[1]["after"] == "pause"

    # Audio-energy edge finding pulled cut 1's start back before ASR's late 5.80s timestamp!
    assert cuts[1]["src_in"] < 5.70

    # Long 2.0 s pause was removed: removed gap > 1.5 s
    removed_silence = cuts[1]["src_in"] - cuts[0]["src_out"]
    assert removed_silence > 1.5

    # Every single boundary is snapped to an exact whole video frame (1/fps)
    for seg in cuts:
        assert abs(seg["src_in"] * fps - round(seg["src_in"] * fps)) < 1e-9
        assert abs(seg["src_out"] * fps - round(seg["src_out"] * fps)) < 1e-9
        assert abs(seg["at"] * fps - round(seg["at"] * fps)) < 1e-9
        assert seg["frames"] == seg["out_frame"] - seg["in_frame"]


def test_find_tight_cuts_three_takes_cyrillic_and_far_callback():
    # Verify 3-take chain (including Cyrillic/Latin diacritic folding & partial break-off) keeps ONLY the 3rd take,
    # while a callback >45s later is preserved!
    total_s = 60.0
    mono = np.full(int(total_s * audio.SR), 1e-5, dtype=np.float64)

    def burst(t0: float, t1: float):
        a, b = int(t0 * audio.SR), int(t1 * audio.SR)
        mono[a:b] = _make_sine(240.0, (b - a) / audio.SR, amp=0.3)

    burst(1.0, 1.8)    # take 1 (breaks off mid-word)
    burst(3.0, 4.0)    # take 2 (Serbian Cyrillic)
    burst(5.5, 6.8)    # take 3 (Serbian Latin with diacritics -> KEPT)
    burst(55.0, 56.2)  # intentional callback >45s later -> KEPT

    words = [
        # Take 1 (0..2)
        {"word": "Pokazacu", "start": 1.0, "end": 1.25},
        {"word": "vam", "start": 1.27, "end": 1.45},
        {"word": "ka", "start": 1.47, "end": 1.8},
        # Take 2 (3..6)
        {"word": "Показаћу", "start": 3.0, "end": 3.25},
        {"word": "вам", "start": 3.27, "end": 3.45},
        {"word": "како", "start": 3.47, "end": 3.70},
        {"word": "ovo", "start": 3.72, "end": 4.0},
        # Take 3 (7..11) -> LAST take!
        {"word": "Pokazaću", "start": 5.5, "end": 5.75},
        {"word": "vam", "start": 5.77, "end": 5.95},
        {"word": "kako", "start": 5.97, "end": 6.20},
        {"word": "ovo", "start": 6.22, "end": 6.45},
        {"word": "radi", "start": 6.47, "end": 6.80},
        # Far callback >45s later (12..15)
        {"word": "Pokazaću", "start": 55.0, "end": 55.3},
        {"word": "vam", "start": 55.32, "end": 55.5},
        {"word": "kako", "start": 55.52, "end": 55.8},
        {"word": "opet", "start": 55.82, "end": 56.2},
    ]

    cuts = audio.find_tight_cuts(mono, words, fps=30)
    assert len(cuts) == 2
    assert cuts[0]["words"] == [7, 11]
    assert cuts[1]["words"] == [12, 15]


def test_measure_bed_below_voice():
    voice = np.vstack([_make_sine(300.0, 1.0, amp=audio.db2lin(-12.0))] * 2)
    bed = np.vstack([_make_sine(120.0, 1.0, amp=audio.db2lin(-28.0))] * 2)
    sep = audio.measure_bed_below_voice(voice, bed)
    assert sep == pytest.approx(16.0, abs=0.2)

    silent_bed = np.zeros_like(voice)
    assert audio.measure_bed_below_voice(voice, silent_bed) is None


def test_mix_tracks_ducking_beat_drop_alignment_and_sfx():
    duration_s = 6.0
    n = int(duration_s * audio.SR)

    # Voice speaks only from t=0.5s to t=2.5s
    voice = np.zeros((2, n), dtype=np.float64)
    audio.put(voice, _make_sine(240.0, 2.0, amp=0.4), at=0.5)

    # Music is quiet until its drop at t=5.0s, then loud after 5.0s
    music_quiet = _make_sine(110.0, 5.0, amp=0.08)
    music_loud = _make_sine(110.0, 5.0, amp=0.55)
    music = np.concatenate([music_quiet, music_loud])

    # SFX impulse at t=3.5s
    sfx_click = np.zeros((2, 1000), dtype=np.float64)
    sfx_click[:, 50] = 0.6

    # Align music_drop_s=5.0 to hook_end_s=3.0 -> music_offset_s == -2.0
    mixed, stats = audio.mix_tracks(
        voice,
        music=music,
        sfx=[(sfx_click, 3.5)],
        duration_s=duration_s,
        duck_db=-16.0,
        music_gain_db=-6.0,
        hook_end_s=3.0,
        music_drop_s=5.0,
    )
    assert mixed.shape == (2, n)
    assert mixed.dtype == np.float64
    assert stats["duration_s"] == pytest.approx(duration_s)
    assert stats["music_offset_s"] == pytest.approx(-2.0)
    assert stats["bed_below_voice_db"] is not None
    assert stats["bed_below_voice_db"] > 15.0  # voice strongly above ducked quiet bed
    assert stats["peak_db"] <= 0.0

    # Verify beat drop landed at t=3.0s: energy right after 3.0s >> energy right before 3.0s (both voice-silent)
    before_drop = mixed[:, int(2.75 * audio.SR):int(2.95 * audio.SR)]
    after_drop = mixed[:, int(3.05 * audio.SR):int(3.25 * audio.SR)]
    rms_before = float(np.sqrt(np.mean(before_drop ** 2)))
    rms_after = float(np.sqrt(np.mean(after_drop ** 2)))
    assert rms_after > rms_before * 4.0

    # Verify voice ducking directly with constant music bed
    const_music = _make_sine(150.0, duration_s, amp=0.3)
    voice_half = np.zeros((2, n), dtype=np.float64)
    audio.put(voice_half, _make_sine(320.0, 2.0, amp=0.45), at=0.5)
    mixed_duck, stats_duck = audio.mix_tracks(
        voice_half, music=const_music, duration_s=duration_s, duck_db=-16.0, music_gain_db=-6.0
    )
    assert stats_duck["bed_below_voice_db"] is not None
    # Compare music-only residual during voice (by subtracting voice_half) vs during silence at t=4.0s
    music_during_voice = mixed_duck[:, int(1.0 * audio.SR):int(2.0 * audio.SR)] - voice_half[:, int(1.0 * audio.SR):int(2.0 * audio.SR)]
    music_during_silence = mixed_duck[:, int(3.8 * audio.SR):int(4.8 * audio.SR)]
    duck_ratio_db = 20.0 * np.log10(
        np.sqrt(np.mean(music_during_voice ** 2)) / np.sqrt(np.mean(music_during_silence ** 2))
    )
    assert duck_ratio_db < -12.0


# =============================================================================
# adapters/face.py tests
# =============================================================================


def test_face_model_available_and_detect_box(monkeypatch):
    assert face.MODEL_PATH.name == "face_detection_yunet_2023mar.onnx"
    assert face.MODEL_PATH.is_file()
    assert face.available() is True
    assert face.EYE_BAND == (0.28, 0.37)

    # Blank frame returns None with real YuNet model
    blank = np.zeros((320, 180, 3), dtype=np.uint8)
    assert face.detect_face_box(blank) is None

    # Mock detector returning two faces -> picks larger face and rescales from 540px detection width
    class FakeDetector:
        def __init__(self):
            self.size = None

        def setInputSize(self, sz):
            self.size = sz

        def detect(self, img):
            # Format: [x, y, w, h, re_x, re_y, le_x, le_y, ..., score]
            small = np.array([10, 10, 40, 40, 20, 22, 35, 22, 0, 0, 0, 0, 0, 0, 0.85], dtype=np.float32)
            large = np.array([120, 200, 200, 240, 180, 300, 260, 304, 0, 0, 0, 0, 0, 0, 0.96], dtype=np.float32)
            return 1, np.vstack([small, large])

    monkeypatch.setattr(face, "_create_detector", lambda path, thr: FakeDetector())
    hd_frame = np.zeros((1920, 1080, 3), dtype=np.uint8)
    box = face.detect_face_box(hd_frame)
    assert box is not None
    # Scale factor is 1080 / 540 = 2.0
    assert box["x"] == pytest.approx(240.0)
    assert box["y"] == pytest.approx(400.0)
    assert box["w"] == pytest.approx(400.0)
    assert box["h"] == pytest.approx(480.0)
    assert box["eye_y"] == pytest.approx(604.0)
    assert box["eye_y_ratio"] == pytest.approx(604.0 / 1920.0, abs=1e-4)
    assert box["score"] == pytest.approx(0.96, abs=1e-3)


def test_compute_safe_framing_geometry():
    # 1. Eyes too high under top platform bar -> pan downward (+offset_px)
    res_high = face.compute_safe_framing([0.18, 0.20, 0.21], source_h=1920, target_h=1920)
    assert res_high["offset_px"] > 0
    assert res_high["min_eye_ratio"] >= 0.28
    assert res_high["max_eye_ratio"] <= 0.37
    assert res_high["outside_frames"] == 0
    assert res_high["ok"] is True
    assert res_high["scale"] > 1.0

    # 2. Highest head position rule: median is inside band, but ONE frame nods up to 0.26
    res_nod = face.compute_safe_framing([0.33, 0.34, 0.35, 0.26], source_h=1920, target_h=1920)
    assert res_nod["offset_px"] > 0
    assert res_nod["min_eye_ratio"] >= 0.28
    assert res_nod["max_eye_ratio"] <= 0.37
    assert res_nod["outside_frames"] == 0
    assert res_nod["ok"] is True

    # 3. Already strictly inside band -> zero pan, scale 1.0
    res_ok = face.compute_safe_framing([0.30, 0.32, 0.35], source_h=1920, target_h=1920)
    assert res_ok["offset_px"] == 0.0
    assert res_ok["outside_frames"] == 0
    assert res_ok["ok"] is True
    assert res_ok["scale"] == 1.0

    # 4. Head bobbing exceeds band height (0.25 > 0.09) -> pins highest head at 0.28, counts outside
    res_bob = face.compute_safe_framing([0.20, 0.25, 0.45], source_h=1920, target_h=1920)
    assert res_bob["min_eye_ratio"] == pytest.approx(0.28, abs=1e-3)
    assert res_bob["outside_frames"] == 1
    assert res_bob["ok"] is False

    # 5. Oversized source supplies native pan headroom without extra zoom
    res_headroom = face.compute_safe_framing([0.22, 0.23], source_h=2600, target_h=1920)
    assert res_headroom["ok"] is True
    assert res_headroom["scale"] == 1.0

    # 6. Eyes too low -> negative offset_px pans footage upward into safe band
    res_low = face.compute_safe_framing([0.48, 0.50, 0.52], source_h=1920, target_h=1920)
    assert res_low["offset_px"] < 0
    assert res_low["min_eye_ratio"] >= 0.28
    assert res_low["max_eye_ratio"] <= 0.37
    assert res_low["outside_frames"] == 0
    assert res_low["ok"] is True

    # 7. Empty input
    res_empty = face.compute_safe_framing([], source_h=1920, target_h=1920)
    assert res_empty["ok"] is False
    assert res_empty["min_eye_ratio"] is None


def test_audit_video_eyes_on_real_video(tmp_path, monkeypatch):
    frames = [np.full((240, 160, 3), 40, dtype=np.uint8) for _ in range(15)]
    vid = _write_synthetic_video(tmp_path / "presenter.mp4", width=160, height=240, fps=15, frames_bgr=frames)

    # Real detector finds no faces on solid gray frames
    empty_audit = face.audit_video_eyes(vid, sample_fps=3.0)
    assert empty_audit["sampled"] >= 3
    assert empty_audit["detected"] == 0
    assert empty_audit["ok"] is False

    # Mock detect_face_box with all eyes in band -> ok=True
    monkeypatch.setattr(face, "detect_face_box", lambda img: {"eye_y_ratio": 0.32})
    good_audit = face.audit_video_eyes(vid, sample_fps=3.0)
    assert good_audit["sampled"] == good_audit["detected"] >= 3
    assert good_audit["outside_frames"] == 0
    assert good_audit["min_eye_ratio"] == pytest.approx(0.32)
    assert good_audit["max_eye_ratio"] == pytest.approx(0.32)
    assert good_audit["ok"] is True

    # Mock detect_face_box with one high frame outside band -> ok=False
    ratios = iter([0.32, 0.21, 0.34, 0.33, 0.31])
    monkeypatch.setattr(face, "detect_face_box", lambda img: {"eye_y_ratio": next(ratios, 0.32)})
    bad_audit = face.audit_video_eyes(vid, sample_fps=3.0)
    assert bad_audit["outside_frames"] == 1
    assert bad_audit["min_eye_ratio"] == pytest.approx(0.21)
    assert bad_audit["ok"] is False


# =============================================================================
# adapters/video_engine.py tests
# =============================================================================


def test_effectcraft_env_strips_api_keys_and_sets_kit_fonts(tmp_path, monkeypatch):
    for key in ("OPENCLIPS_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "FAL_KEY"):
        monkeypatch.setenv(key, "fake-secret-value")

    env = video_engine.effectcraft_env(tmp_path)
    for key in ("OPENCLIPS_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "FAL_KEY"):
        assert key not in env
    assert env["DO_NOT_TRACK"] == "1"
    assert Path(env["EFFECTCRAFT_FONT_DIRS"]) == video_engine.KIT_FONTS_DIR.resolve()
    assert Path(env["EFFECTCRAFT_CONFIG_DIR"]) == (tmp_path / "settings").resolve()

    # Also verify actual subprocess.run invocation inside _run_effectcraft passes clean env + kit fonts
    captured_envs = []

    def fake_subprocess_run(cmd, *, cwd=None, env=None, capture_output=True, text=True, timeout=None, stdin=None):
        captured_envs.append(env)
        return subprocess.CompletedProcess(cmd, 0, stdout="effectcraft-cli 0.25.1\n", stderr="")

    monkeypatch.setattr(video_engine, "_which_effectcraft", lambda: "/fake/effectcraft-cli")
    monkeypatch.setattr(video_engine.subprocess, "run", fake_subprocess_run)
    ready = video_engine.effectcraft_ready()
    assert ready["ok"] is True
    assert len(captured_envs) == 1
    for key in ("OPENCLIPS_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ELEVENLABS_API_KEY", "FAL_KEY"):
        assert key not in captured_envs[0]
    assert Path(captured_envs[0]["EFFECTCRAFT_FONT_DIRS"]) == video_engine.KIT_FONTS_DIR.resolve()


def test_effectcraft_ready_states(monkeypatch):
    # Not on PATH
    monkeypatch.setattr(video_engine, "_which_effectcraft", lambda: None)
    r = video_engine.effectcraft_ready()
    assert r["ok"] is False
    assert r["engine"] == video_engine.EFFECTCRAFT_TOOL
    assert r["version"] == video_engine.EFFECTCRAFT_VERSION
    assert r["why"] and r["fix"]

    # Wrong version
    monkeypatch.setattr(video_engine, "_which_effectcraft", lambda: "/usr/local/bin/effectcraft-cli")
    monkeypatch.setattr(
        video_engine,
        "_run_effectcraft",
        lambda args, cwd, timeout=15: subprocess.CompletedProcess(args, 0, stdout="effectcraft-cli 0.24.0\n", stderr=""),
    )
    r_wrong = video_engine.effectcraft_ready()
    assert r_wrong["ok"] is False
    assert "0.24.0" in r_wrong["why"]

    # Exact pinned version
    monkeypatch.setattr(
        video_engine,
        "_run_effectcraft",
        lambda args, cwd, timeout=15: subprocess.CompletedProcess(args, 0, stdout="effectcraft-cli 0.25.1\n", stderr=""),
    )
    r_ok = video_engine.effectcraft_ready()
    assert r_ok == {
        "engine": "effectcraft-cli",
        "version": "0.25.1",
        "ok": True,
        "why": "",
        "fix": "",
    }


def test_choose_engine_decision_matrix():
    vertical = {"width": 1080, "height": 1920, "beats": [{"id": "b1", "device": "title"}]}
    square = {"width": 1080, "height": 1080, "beats": [{"id": "b1", "device": "title"}]}
    landscape = {"width": 1920, "height": 1080, "beats": []}
    with_screen = {"width": 1080, "height": 1920, "beats": [{"id": "b1", "device": "screen"}]}
    with_card = {"width": 1080, "height": 1920, "beats": [{"id": "b1", "device": "card"}]}
    with_html_flag = {"width": 1080, "height": 1920, "needs_html": True, "beats": []}
    with_beat_html = {"width": 1080, "height": 1920, "beats": [{"id": "b1", "device": "title", "needs_html": True}]}

    # Auto defaults to HyperFrames for vertical, square, landscape, and HTML/UI films (#109)
    for tl in (vertical, square, landscape, with_screen, with_card, with_html_flag, with_beat_html):
        res = video_engine.choose_engine(tl, requested="auto", effectcraft_ok=True, hyperframes_ok=True)
        assert res["engine"] == "hyperframes"
        assert res["fallback"] is False

    # Auto without EffectCraft (e.g. Cloud Linux) still uses HyperFrames as primary (non-fallback)
    c_cloud = video_engine.choose_engine(vertical, requested="auto", effectcraft_ok=False, hyperframes_ok=True)
    assert c_cloud["engine"] == "hyperframes" and c_cloud["fallback"] is False

    # Auto falls back to EffectCraft on vertical non-HTML when HyperFrames is unavailable
    c_fb = video_engine.choose_engine(vertical, requested="auto", effectcraft_ok=True, hyperframes_ok=False)
    assert c_fb["engine"] == "effectcraft" and c_fb["fallback"] is True

    # Explicit HyperFrames
    c_hf = video_engine.choose_engine(vertical, requested="hyperframes", effectcraft_ok=True, hyperframes_ok=True)
    assert c_hf["engine"] == "hyperframes" and c_hf["fallback"] is False

    # Explicit EffectCraft succeeds on vertical non-HTML when ready (opt-in / deprecated fallback)
    c_ec = video_engine.choose_engine(vertical, requested="effectcraft", effectcraft_ok=True, hyperframes_ok=True)
    assert c_ec["engine"] == "effectcraft" and c_ec["fallback"] is False

    # Explicit EffectCraft raises EngineError with fix for landscape, HTML, or missing binary
    for bad_tl, ec_ok in ((landscape, True), (with_screen, True), (with_html_flag, True), (vertical, False)):
        with pytest.raises(video_engine.EngineError) as exc_info:
            video_engine.choose_engine(bad_tl, requested="effectcraft", effectcraft_ok=ec_ok, hyperframes_ok=True)
        assert exc_info.value.fix

    # Neither engine ready raises EngineError
    with pytest.raises(video_engine.EngineError):
        video_engine.choose_engine(vertical, requested="auto", effectcraft_ok=False, hyperframes_ok=False)


def test_build_effectcraft_commands_deterministic_no_grain_min_caption_px():
    timeline = {
        "name": "Reel",
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "duration_s": 12.0,
        "palette": {"accent": "#e11d48", "ink": "#0f172a"},
        "clips": [
            {"id": "presenter", "src": "/media/aroll.mp4", "t0": 0.0, "t1": 9.0, "framing": {"offset_px": 64.0, "scale": 1.07, "split": True}},
            {"id": "broll1", "src": "/media/still.png", "kind": "still", "motion": "ken_burns", "t0": 3.0, "t1": 6.0},
        ],
        "beats": [
            {"id": "hook1", "device": "hook", "t0": 0.0, "t1": 2.5, "vars": {"items": [{"text": "Stop *scrolling*", "at": 0.0}, {"text": "NOW", "at": 1.5}]}},
            {"id": "t1", "device": "title", "t0": 2.6, "t1": 4.8, "vars": {"num": "01", "text": "Cut *dead* air"}},
            {"id": "s1", "device": "stat", "t0": 4.9, "t1": 6.8, "vars": {"value": "340%", "label": "Watch time"}},
            {"id": "l1", "device": "list", "t0": 6.9, "t1": 8.9, "vars": {"title": "Steps", "items": [{"text": "Hook", "at": 7.0}, {"text": "Proof", "at": 7.8}]}},
            {"id": "x1", "device": "text", "t0": 9.0, "t1": 10.0, "vars": {"text": "Ship *faster* / every day"}},
        ],
        "captions": [
            {"t0": 0.1, "t1": 1.2, "text": "Too small", "size": 18},
            {"t0": 1.3, "t1": 2.4, "words": [{"text": "Big", "stress": True}, {"text": "energy"}], "size": 56},
        ],
        "end_card": {
            "t0": 10.0,
            "t1": 12.0,
            "logo": "/media/logo.png",
            "headline": "Start *creating*",
            "sub": "One command",
            "points": ["Fast edits", "Clean sound"],
            "url": "openclips.ai",
        },
    }

    cmds_a = video_engine.build_effectcraft_commands(timeline)
    cmds_b = video_engine.build_effectcraft_commands(timeline)
    assert cmds_a == cmds_b  # deterministic

    assert cmds_a[0]["command"] == "comp.new"
    assert cmds_a[0]["params"]["width"] == 1080
    assert cmds_a[0]["params"]["height"] == 1920

    # STRICTLY ZERO grain or noise effects anywhere!
    effects_applied = [c["params"]["effect"] for c in cmds_a if c["command"] == "effect.apply"]
    assert "Vignette" in effects_applied
    for eff in effects_applied:
        assert "grain" not in eff.lower()
        assert "noise" not in eff.lower()
    raw_json = json.dumps(cmds_a).lower()
    assert "add grain" not in raw_json
    assert "fractal noise" not in raw_json

    # Every text layer (including caption requested at 18px) is >= 30px
    text_cmds = [c for c in cmds_a if c["command"] == "layer.newText"]
    assert text_cmds
    for tc in text_cmds:
        assert tc["params"]["size"] >= video_engine.MIN_CAPTION_PX

    # End card rising sheet present
    layer_names = {c["params"].get("name") for c in cmds_a}
    assert {"stage.ground", "stage.light", "end.ground", "end.head", "end.url", "cap0.box", "cap0"} <= layer_names


def test_the_end_sheet_fits_a_wide_logo_on_the_safe_box_and_no_box_cuts_through_it(tmp_path):
    """A wordmark (1177 x 215) is as tall as the HyperFrames sheet's logo, 76 px, with its left edge on the safe box:
    not drawn at its own size over the frame's edge. No fixed box is drawn that ends between the points."""
    cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((215, 1177, 4), np.uint8))
    timeline = {"canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [146, 270, 934, 1250]}, "duration_s": 6.0,
                "_media_root": str(tmp_path),
                "end_card": {"t0": 2.0, "t1": 6.0, "logo": "logo.png", "headline": "Send your first *link*.", "cta": "Sign up free",
                             "bullets": ["Any video you love", "In your own words", "Ready to post"], "url": "openclips.ai"}}

    cmds = video_engine.build_effectcraft_commands(timeline)

    logo = {c["params"]["path"]: c["params"].get("value", c["params"].get("expression")) for c in cmds if c["params"].get("layer") == "logo.png"}
    assert logo["transform/scale"] == [35.35, 35.35]
    assert logo["transform/position"].endswith("[354.0, 488.0+up]")
    assert "end.card" not in {c["params"].get("name") for c in cmds}


def _layer_timing(cmds: list[dict]) -> dict:
    return {c["params"]["layers"][0]: (c["params"]["in"], c["params"]["out"]) for c in cmds if c["command"] == "layer.timing"}


def test_bare_captions_stand_on_a_soft_shade_with_a_soft_shadow_and_fade_and_a_boxed_one_keeps_its_box():
    """`ground: none` draws no box: a soft shade from the nearer edge of the frame, the display face (here italic)
    with a soft shadow; `motion: calm` fades the words in and out over 0.6 s. The shade's solid reaches one feather
    past its mask, so no hard line shows where the layer ends. A caption without it keeps its box."""
    timeline = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 6.0,
                "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
                "captions": [{"t0": 0.5, "t1": 2.5, "text": "where days move slow", "ground": "none", "motion": "calm"},
                             {"t0": 3.0, "t1": 5.0, "text": "Boxed words"},
                             {"t0": 5.0, "t1": 6.0, "text": "and your time is yours", "ground": "none", "position": {"y": 330}}]}

    cmds = video_engine.build_effectcraft_commands(timeline)

    names = {c["params"].get("name") for c in cmds}
    assert {"cap0", "cap0.shade", "cap1", "cap1.box", "cap2.shade"} <= names and "cap0.box" not in names and "cap1.shade" not in names

    def shade(name: str) -> tuple[float, list]:   # the centre of its solid and its mask
        y = next(c["params"]["value"][1] for c in cmds if c["params"].get("layer") == name and c["params"].get("path") == "transform/position")
        return y, next(c["params"]["rect"] for c in cmds if c["command"] == "layer.addMask" and c["params"]["layer"] == name)

    assert shade("cap0.shade") == (2103.0, [0, 384, 1080, 1920])   # from the bottom, soft across 1335 px
    assert shade("cap2.shade") == (-131.0, [0, 0, 1080, 1920])     # words high in the frame: from the top, soft across 637 px
    cap0 = next(c["params"] for c in cmds if c["command"] == "layer.newText" and c["params"]["name"] == "cap0")
    assert (cap0["font"], cap0["style"]) == ("Baskervville", "SemiBold Italic")
    assert {"effect": "Drop Shadow", "layers": ["cap0"]} in [c["params"] for c in cmds if c["command"] == "effect.apply"]
    fade = next(c["params"]["expression"] for c in cmds
                if c["params"].get("layer") == "cap0" and c["params"].get("path") == "transform/opacity")
    assert "io((time-0.5000)/0.6000)" in fade and "1-io((time-1.9000)/0.6000)" in fade
    assert _layer_timing(cmds)["cap0.shade"] == (0.5, 2.5)


def test_a_stressed_word_keeps_its_colour_when_the_caption_gives_its_text():
    timeline = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 3.0,
                "captions": [{"t0": 0.0, "t1": 2.0, "text": "HarborBay, Calm Sea",
                              "words": [{"text": "HarborBay,"}, {"text": "Calm", "stress": True}, {"text": "Sea", "stress": True}]}]}

    cmds = video_engine.build_effectcraft_commands(timeline)

    assert [c["params"]["range"] for c in cmds if c["command"] == "layer.setText" and c["params"]["layer"] == "cap0"] == [[11, 15], [16, 19]]


def test_an_end_frame_brings_in_logo_line_and_address_over_the_last_shot_with_no_sheet(tmp_path):
    """`sheet: false`: no sheet rises and the last shot runs to the film's end. Over a soft shade at the top, centred:
    the logo rises into focus, a hairline draws out under it, the line's words rise into focus one by one, and the
    address (spaced capitals of the Kit's sans) tracks in."""
    cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((380, 600, 4), np.uint8))
    timeline = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 8.0, "_media_root": str(tmp_path),
                "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
                "clips": [{"src": "last.mp4", "t0": 0.0, "t1": 8.0}],
                "end_card": {"sheet": False, "start": 4.0, "duration_s": 4.0, "logo_file": "logo.png",
                             "headline": "The address that becomes your home", "url": "harborbay.example"}}

    cmds = video_engine.build_effectcraft_commands(timeline)

    names = {c["params"].get("name") for c in cmds}
    assert "end.shade" in names and not names & {"end.ground", "end.light", "end.go", "end.rule"}
    url = next(c["params"] for c in cmds if c["command"] == "layer.newText" and c["params"]["name"] == "end.url")
    assert (url["text"], url["font"], url["tracking"], url["justify"]) == ("HARBORBAY.EXAMPLE", "Inter", 260, "center")
    logo = {c["params"]["path"]: c["params"]["value"] for c in cmds if c["command"] == "prop.set" and c["params"].get("layer") == "logo.png"}
    assert logo == {"transform/scale": [50.0, 50.0], "transform/position": [540.0, 345.0]}   # 190 px tall, centred on the safe top
    moves = {(c["params"]["layer"], c["params"]["path"]): c["params"]["expression"] for c in cmds if c["command"] == "prop.setExpression"}
    assert "100*io((time-4.2500)/0.9)" in moves[("logo.png", "transform/opacity")]
    assert "10.0*(1-p3((time-4.2500)/0.9))" in moves[("logo.png", "effects/#1/blurriness")]   # into focus
    assert "+22.0*(1-p3((time-4.2500)/1.1))" in moves[("logo.png", "transform/position")]      # rising
    assert "p3((time-4.8500)/0.75)" in moves[("end.hairline", "transform/scale")]              # drawn out from its centre
    assert "(time-5.0500-(textIndex-1)*0.1000)/0.7500" in moves[("end.head", "text/animators/animator/selectors/expressionSelector/amount")]
    assert "4.80*(1-p3((time-5.9000)/1.2))" in moves[("end.url", "text/animators/animator/properties/tracking")]   # 420 to 260
    assert "100*io((time-5.9000)/0.9)" in moves[("end.url", "transform/opacity")]
    assert "end.head.halo" not in names   # no marked words, no keyword halo
    timing = _layer_timing(cmds)
    assert timing["clip00.last.mp4"] == (0.0, 8.0) and timing["end.url"] == (4.0, 8.0) and timing["end.hairline"] == (4.85, 8.0)


def test_a_clip_starts_at_its_in_point_and_holds_its_last_frame_under_the_rising_sheet(tmp_path, monkeypatch):
    """A clip's file is placed `in_s` before its shot. Where the end sheet rises over the last shot past the end
    of its file, the file's last frame holds: the sheet never rises over an empty frame."""
    for name in ("a.mp4", "b.mp4"):
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(video_engine, "probe_video", lambda path: {"width": 1080, "height": 1920, "duration_s": 5.0})
    timeline = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 12.0, "_media_root": str(tmp_path),
                "clips": [{"src": "a.mp4", "t0": 0.0, "t1": 4.0}, {"src": "b.mp4", "t0": 4.0, "t1": 8.0, "in_s": 1.0}],
                "end_card": {"t0": 8.0, "t1": 12.0, "push_s": 0.6, "headline": "Book a *viewing*"}}

    cmds = video_engine.build_effectcraft_commands(timeline)

    assert {c["params"]["item"]: c["params"]["time"] for c in cmds if c["command"] == "layer.addItem"} == {"a.mp4": 0.0, "b.mp4": 3.0}
    assert _layer_timing(cmds)["clip01.b.mp4"] == (4.0, 8.6)
    remap = [c["params"] for c in cmds if c["command"] == "prop.setExpression" and c["params"]["path"] == "timeRemap"]
    assert [(r["layer"], r["expression"]) for r in remap] == [("clip01.b.mp4", "Math.min(Math.max(time-(3.0000),0),4.9667)")]


def test_two_shots_of_one_file_around_an_insert_are_two_layers_each_with_its_own_name_and_span(tmp_path, monkeypatch):
    """The take runs, an insert cuts in, then the take comes back further on (a punch-in). Each shot of the one file
    is its own layer, renamed the moment it is added, so its span, scale and framing reach it and not the other."""
    for name in ("take.mp4", "insert.mp4"):
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(video_engine, "probe_video", lambda path: {"width": 1080, "height": 1920, "duration_s": 20.0})
    timeline = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 9.0, "_media_root": str(tmp_path),
                "clips": [{"src": "take.mp4", "t0": 0.0, "t1": 3.0},
                          {"src": "insert.mp4", "t0": 3.0, "t1": 5.0},
                          {"src": "take.mp4", "t0": 5.0, "t1": 9.0, "in_s": 5.0, "framing": {"scale": 1.2, "offset_px": 40}}]}

    cmds = video_engine.build_effectcraft_commands(timeline)

    steps = [(c["command"], c["params"].get("item") or c["params"].get("name")) for c in cmds
             if c["command"] in ("layer.addItem", "layer.rename")]
    assert steps == [("layer.addItem", "take.mp4"), ("layer.rename", "clip00.take.mp4"),
                     ("layer.addItem", "insert.mp4"), ("layer.rename", "clip01.insert.mp4"),
                     ("layer.addItem", "take.mp4"), ("layer.rename", "clip02.take.mp4")]
    assert [c["params"]["time"] for c in cmds if c["command"] == "layer.addItem"] == [0.0, 3.0, 0.0]   # the file starts in_s before
    timing = _layer_timing(cmds)
    assert (timing["clip00.take.mp4"], timing["clip02.take.mp4"]) == ((0.0, 3.0), (5.0, 9.0))
    assert "take.mp4" not in timing
    scaled = {c["params"]["layer"]: c["params"]["value"] for c in cmds
              if c["command"] == "prop.set" and c["params"]["path"] == "transform/scale"}
    assert scaled == {"clip02.take.mp4": [120.0, 120.0]}, "only the punch-in is scaled"
    moved = {c["params"]["layer"] for c in cmds if c["command"] == "prop.set" and c["params"]["path"] == "transform/position"}
    assert moved == {"clip02.take.mp4"}
    blurred = next(c["params"]["layers"] for c in cmds if c["command"] == "layer.setSwitch")
    assert {"clip00.take.mp4", "clip01.insert.mp4", "clip02.take.mp4"} <= set(blurred)


def test_hyperframes_draws_bare_captions_and_the_end_frame_as_effectcraft_does(tmp_path):
    cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((380, 600, 4), np.uint8))
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 8.0, "_media_root": str(tmp_path),
          "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
          "tracks": {"visuals": [], "beats": [], "audio": {},
                     "captions": [{"start": 0.5, "end": 2.5, "text": "where days move slow", "ground": "none"},
                                  {"start": 3.0, "end": 3.9, "text": "and your time is yours", "ground": "none", "position": {"y": 330}}],
                     "end_card": {"enabled": True, "sheet": False, "start": 4.0, "duration_s": 4.0, "logo_file": "logo.png",
                                  "headline": "The address that becomes your home", "url": "harborbay.example"}}}
    comp_dir = tmp_path / "comp"
    comp_dir.mkdir()

    doc = video_engine._build_hyperframes_html(tl, comp_dir=comp_dir)

    assert 'class="cap bare"' in doc and 'id="end-card"' not in doc
    assert 'class="cap bare upper" style="font-size:54px;top:298px;bottom:auto;--cap-top:298px"' in doc   # high words stand where the timeline puts them
    assert '<section id="end-frame" class="end-frame" data-t0="4.0000">' in doc
    assert "<h1 class=frame-head>The address that becomes your home</h1><div class=frame-url>HARBORBAY.EXAMPLE</div>" in doc
    assert '.cap.bare { font-family: "Baskervville", serif; font-style: italic;' in doc
    assert (comp_dir / "media" / "end-logo.png").is_file()


def _moves(cmds: list[dict]) -> dict:
    return {(c["params"]["layer"], c["params"]["path"]): c["params"]["expression"] for c in cmds if c["command"] == "prop.setExpression"}


_BRAND = {"accent": "#5fbac4", "ink": "#0d1420", "paper": "#f4ede1", "on_accent": "#0d1420", "hi_dark": "#92cfd7"}


def test_editorial_captions_set_mixed_type_and_bring_each_word_into_focus():
    """Bare words move `editorial` by default. Mixed type: the lead words in the Kit's sans, 1.23 times smaller, in
    the paper colour; the stressed keyword at full size in the italic display face and the keyword colour, over a
    blurred twin of itself (its halo). Each word rises 26 px into focus 0.11 s after the one before while the line
    closes in from wider tracking. A hairline draws out under the last keyword, placed by two unseen twins that
    measure it. The line leaves upward into a soft blur."""
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 4.0, "colours": _BRAND,
          "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
          "captions": [{"t0": 0.3, "t1": 2.8, "text": "An unspoiled northern escape", "ground": "none", "stress": "accent", "font_px": 64,
                        "words": [{"text": "An"}, {"text": "unspoiled"}, {"text": "northern", "stress": True}, {"text": "escape"}]}]}

    cmds = video_engine.build_effectcraft_commands(tl)

    texts = {c["params"]["name"]: c["params"] for c in cmds if c["command"] == "layer.newText"}
    cap = texts["cap0"]
    assert (cap["font"], cap["style"], cap["size"], cap["fill"], cap["tracking"]) == ("Inter", "Regular", 52.0, "#f4ede1", 16)
    assert [c["params"] for c in cmds if c["command"] == "layer.setText" and c["params"]["layer"] == "cap0"] == [
        {"layer": "cap0", "range": [13, 21], "font": "Baskervville", "style": "SemiBold Italic", "size": 64, "fill": "#92cfd7", "tracking": 0}]
    halo = [c["params"] for c in cmds if c["command"] == "layer.setText" and c["params"]["layer"] == "cap0.halo"]
    assert [h["range"] for h in halo if h.get("applyFill") is False] == [[0, 13], [21, 28]]   # only the keyword shows
    assert (texts["cap0.upto"]["text"], texts["cap0.kw"]["text"]) == ("An unspoiled northern", "northern")
    hidden = {c["params"]["layer"] for c in cmds if c["command"] == "prop.set" and c["params"]["path"] == "transform/opacity" and c["params"]["value"] == 0}
    assert {"cap0.upto", "cap0.kw"} <= hidden

    moves = _moves(cmds)
    assert "(time-0.3000-(textIndex-1)*0.1100)/0.6200" in moves[("cap0", "text/animators/animator/selectors/expressionSelector/amount")]
    assert "1.46*(1-p3((time-0.3000)/1.0000))" in moves[("cap0", "text/animators/animator#2/properties/tracking")]
    assert "6.0*ei((time-2.3800)/0.4200)" in moves[("cap0", "effects/#2/blurriness")]               # leaves into a soft blur
    assert "-12.0*p3((time-2.3800)/0.4200)" in moves[("cap0", "transform/position")]                # and upward
    assert "100*(1-io((time-2.3800)/0.4200))" in moves[("cap0", "transform/opacity")]
    assert "p3((time-0.9900)/0.75)" in moves[("cap0.rule", "transform/scale")]                       # as the keyword lands
    rule_at = moves[("cap0.rule", "transform/position")]
    assert 'thisComp.layer("cap0.upto").sourceRectAtTime(' in rule_at and 'thisComp.layer("cap0.kw").sourceRectAtTime(' in rule_at
    assert _layer_timing(cmds)["cap0.rule"] == (0.99, 2.8)
    _assert_zero_grain_or_noise_effectcraft(cmds)


def test_boxed_captions_move_kinetic_and_a_stressed_word_pops_past_its_size():
    """Boxed words move `kinetic` by default: each word snaps up 0.06 s after the one before, with no blur, and each
    stressed word grows from 72 % past its size and settles. Its chip comes in with it."""
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 4.0, "colours": _BRAND,
          "captions": [{"t0": 0.5, "t1": 3.0, "text": "Golden harbour light", "font_px": 54,
                        "words": [{"text": "Golden"}, {"text": "harbour", "stress": True}, {"text": "light"}]}]}

    cmds = video_engine.build_effectcraft_commands(tl)

    animators = [c["params"]["properties"] for c in cmds if c["command"] == "layer.addTextAnimator" and c["params"]["layer"] == "cap0"]
    assert animators == [["position", "opacity"], ["scale"]]
    props = {c["params"]["path"]: c["params"]["value"] for c in cmds if c["command"] == "prop.set" and c["params"].get("layer") == "cap0"}
    assert props["text/moreOptions/anchorGrouping"] == 1 and props["text/animators/animator#2/properties/scale"] == [72, 72, 100]
    moves = _moves(cmds)
    assert "(time-0.5000-(textIndex-1)*0.0600)/0.3000" in moves[("cap0", "text/animators/animator/selectors/expressionSelector/amount")]
    assert "[2].indexOf(textIndex)" in moves[("cap0", "text/animators/animator#2/selectors/expressionSelector/amount")]
    assert "100*eo((time-0.5600)/0.1500)" in moves[("cap0.chip0", "transform/opacity")]
    assert "Math.max(time,1.6200)" in moves[("cap0.box", "contents/group/contents/rect/size")]   # measured once the words settle


def test_end_sheet_promise_dots_take_the_board_accent_in_both_engines():
    """the end sheet's promise-point dots were a fixed green, a colour that the brand does not use."""
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 6.0, "colours": _BRAND,
          "tracks": {"visuals": [], "beats": [], "audio": {}, "captions": [],
                     "end_card": {"enabled": True, "start": 3.0, "duration_s": 3.0, "headline": "Book a *viewing*",
                                  "bullets": ["Waterfront residences", "Private marina"], "url": "example.com"}}}

    cmds = video_engine.build_effectcraft_commands(tl)
    doc = video_engine._build_hyperframes_html(tl)

    dots = [c["params"]["fill"] for c in cmds if c["command"] == "layer.newShape" and c["params"]["name"].startswith("end.t")]
    assert dots == [_BRAND["accent"]] * 2
    rule = doc.split(".li-check {", 1)[1].split("}", 1)[0]
    assert "color: var(--hi-dark);" in rule and "#29c76f" not in rule and "41, 199, 111" not in rule
    assert ".surface-light .li-check { background: color-mix(in srgb, var(--accent) 18%, transparent); color: var(--accent); }" in doc
    assert doc.count('<span class="li-check">') == 2
    assert "#22b455" not in json.dumps(cmds)


def test_stressed_words_side_by_side_share_one_chip_and_words_apart_keep_their_own():
    assert video_engine._chip_spans("HarborBay, Calm Sea", [(11, 15), (16, 19)]) == [(11, 19)]
    assert video_engine._chip_spans("Calm and Sea", [(0, 4), (9, 12)]) == [(0, 4), (9, 12)]
    assert video_engine._chip_spans("Nobody filmed it.", [(0, 6)]) == [(0, 6)]
    assert video_engine._render_caption_html("HarborBay, Calm Sea", [(11, 15), (16, 19)], "chip") == \
        'HarborBay, <span class="cap-stress-chip">Calm Sea</span>'
    assert video_engine._render_caption_html("HarborBay, Calm Sea", [(11, 15), (16, 19)], "accent") == \
        'HarborBay, <span class="cap-stress-accent">Calm</span> <span class="cap-stress-accent">Sea</span>'


def test_a_chip_measures_its_own_words_with_two_unseen_twins_of_the_line():
    """A chip's width is its words' own width, not a share of the line by its letter count: wide letters ("Nobody",
    "$50K/mo") were clipped. Two unseen twins of the line, set in its face, hold the line up to the chip's end and the
    chip's words alone; the chip stands centred on its words and moves with the line."""
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 6.0, "colours": _BRAND,
          "captions": [{"t0": 0.5, "t1": 2.5, "text": "Nobody filmed it.", "font_px": 54, "ground": "none", "motion": "editorial",
                        "words": [{"text": "Nobody", "stress": True}, {"text": "filmed"}, {"text": "it."}]},
                       {"t0": 3.0, "t1": 5.5, "text": "around $50K/mo", "font_px": 54,
                        "words": [{"text": "around"}, {"text": "$50K/mo", "stress": True}]}]}

    cmds = video_engine.build_effectcraft_commands(tl)

    texts = {c["params"]["name"]: c["params"] for c in cmds if c["command"] == "layer.newText"}
    for cap, upto, word in (("cap0", "Nobody", "Nobody"), ("cap1", "around $50K/mo", "$50K/mo")):
        line = {k: v for k, v in texts[cap].items() if k not in ("name", "text")}
        assert (texts[f"{cap}.upto0"]["text"], texts[f"{cap}.kw0"]["text"]) == (upto, word)
        assert all({k: v for k, v in texts[f"{cap}.{twin}0"].items() if k not in ("name", "text")} == line for twin in ("upto", "kw"))
        unseen = {c["params"]["layer"] for c in cmds if c["command"] == "prop.set" and c["params"]["path"] == "transform/opacity"
                  and c["params"]["value"] == 0}
        assert {f"{cap}.upto0", f"{cap}.kw0"} <= unseen
    moves = _moves(cmds)
    size = moves[("cap1.chip0", "contents/group/contents/rect/size")]
    assert 'k=thisComp.layer("cap1.kw0").sourceRectAtTime(Math.max(time,' in size and "[Math.min(k.width*s+34, 1040), 68]" in size
    place = moves[("cap1.chip0", "transform/position")]
    assert 'u=thisComp.layer("cap1.upto0").sourceRectAtTime(' in place
    assert "[t.transform.position[0]+(f.left+u.width-k.width/2)*s, t.transform.position[1]-18*s]" in place
    assert "r.width*" not in size + place   # no share of the line by its letter count
    assert _layer_timing(cmds)["cap0.kw0"] == (0.5, 2.5)


def test_marked_end_frame_words_keep_their_keyword_type_in_both_engines(tmp_path):
    """A `*marked*` phrase in the end frame's line keeps its mixed type, in both engines and both end frame modes:
    the keyword face and colour with a halo in EffectCraft, `<em class="serif-em">` in HyperFrames, under a hairline
    that the logo and the line share."""
    cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((380, 600, 4), np.uint8))
    for mode, section in (("minimal_overlay", "frame"), ("fade_black", "fade")):
        tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 8.0, "_media_root": str(tmp_path), "colours": _BRAND,
              "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
              "tracks": {"visuals": [], "beats": [], "audio": {}, "captions": [],
                         "end_card": {"enabled": True, "mode": mode, "sheet": False, "start": 4.0, "duration_s": 4.0, "logo_file": "logo.png",
                                      "headline": "The address that *becomes your home*", "url": "harborbay.example"}}}
        comp_dir = tmp_path / mode
        comp_dir.mkdir()

        cmds = video_engine.build_effectcraft_commands(tl)
        doc = video_engine._build_hyperframes_html(tl, comp_dir=comp_dir)

        head = next(c["params"] for c in cmds if c["command"] == "layer.newText" and c["params"]["name"] == "end.head")
        assert (head["text"], head["font"], head["fill"]) == ("The address that becomes your home", "Inter", "#f4ede1")
        keyword = [c["params"] for c in cmds if c["command"] == "layer.setText" and c["params"]["layer"] == "end.head"]
        assert [(k["range"], k["style"], k["fill"]) for k in keyword] == [([17, 34], "SemiBold Italic", "#92cfd7")]
        assert {"end.head.halo", "end.hairline"} <= {c["params"].get("name") for c in cmds}
        dom = doc.split('<script id="timeline-data"', 1)[0]
        tag = "<h1 class=frame-head>" if section == "frame" else '<h1 class="fade-head">'
        assert f'<i class="end-rule"></i>{tag}The address that <em class="serif-em">becomes your home</em></h1>' in dom
        assert f"endWords({'frame' if section == 'frame' else 'fadeEnd'}, " in doc
        assert ".frame-head .serif-em, .fade-head .serif-em" in doc and "font-size: 1.23em" in doc


def test_hyperframes_captions_carry_their_motion_and_set_keywords_as_effectcraft_does():
    """HyperFrames moves each caption as its `motion` says (`editorial` for bare words, `kinetic` for boxed or outlined
    ones, or the caption's own), splitting the words at build time; bare editorial words get the same mixed type."""
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 9.0, "colours": _BRAND,
          "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
          "tracks": {"visuals": [], "beats": [], "audio": {}, "end_card": {"enabled": False},
                     "captions": [{"start": 0.3, "end": 2.8, "text": "Where days move slow", "ground": "none", "stress": "accent",
                                   "words": [{"text": "Where"}, {"text": "days"}, {"text": "move"}, {"text": "slow", "stress": True}]},
                                  {"start": 3.0, "end": 5.0, "text": "Boxed words"},
                                  {"start": 5.0, "end": 7.0, "text": "Outlined words", "ground": "outline"},
                                  {"start": 7.0, "end": 9.0, "text": "Quiet words", "ground": "none", "motion": "calm"}]}}

    doc = video_engine._build_hyperframes_html(tl)

    motions = re.findall(r'<div id="cap-\d" [^>]*data-motion="(\w+)">', doc)
    assert motions == ["editorial", "kinetic", "kinetic", "calm"]
    assert 'Where days move <span class="cap-stress-accent">slow</span>' in doc
    assert '.cap.bare[data-motion="editorial"]:has(.cap-stress-accent) > span' in doc and "--lead: #f4ede1;" in doc
    assert "function words(root)" in doc and 'key.classList.add("ruled")' in doc and "[stagger, dur] = [0.11, 0.62]" in doc
    _assert_zero_grain_or_noise_hyperframes(doc)


# What HyperFrames lint refuses in a tween (`gsap_non_transform_motion`): layout and text-reflow properties snap to whole
# pixels and stutter frame by frame. width and height reflow too.
_REFLOW = {"letterSpacing", "wordSpacing", "fontSize", "left", "top", "right", "bottom", "width", "height", "roundProps",
           "margin", "marginLeft", "marginRight", "marginTop", "marginBottom"}


def _tween_keys(script: str) -> list[tuple[str, str]]:
    """Each property named in a literal object of a `to`, `from` or `fromTo` tween, read as lint reads them."""
    found = []
    for call in re.finditer(r"\b(?:tl|gsap)\.(?:to|from|fromTo)\(", script):
        depth, end = 1, call.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(script[end], 0)
            end += 1
        found += [(script[call.start():end], key) for key in re.findall(r"[{,]\s*\"?([\w-]+)\"?\s*:", script[call.end():end])]
    return found


def test_hyperframes_page_moves_words_by_transform_only_so_lint_passes(tmp_path):
    """every tween of the page animates transforms, opacity, filter or a CSS variable, never letter spacing or a
    layout property: the line closes in by each word's x and the address rises into focus with its spacing held."""
    cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((380, 600, 4), np.uint8))
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 9.0, "_media_root": str(tmp_path), "colours": _BRAND,
          "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
          "tracks": {"visuals": [], "beats": [], "audio": {},
                     "captions": [{"start": 0.3, "end": 2.8, "text": "Where days move slow", "ground": "none", "stress": "accent",
                                   "words": [{"text": "Where"}, {"text": "slow", "stress": True}]},
                                  {"start": 3.0, "end": 5.0, "text": "Nobody filmed it.", "words": [{"text": "Nobody", "stress": True}]}],
                     "end_card": {"enabled": True, "sheet": False, "start": 5.0, "duration_s": 4.0, "logo_file": "logo.png",
                                  "headline": "The address that *becomes your home*", "url": "harborbay.example"}}}

    doc = video_engine._build_hyperframes_html(tl, comp_dir=tmp_path / "comp")

    script = doc.rsplit("<script>", 1)[1]
    keys = _tween_keys(script)
    assert {"x", "y", "opacity", "filter", "scale"} <= {k for _, k in keys}
    assert [(call, k) for call, k in keys if k in _REFLOW] == []
    assert "letterSpacing" not in doc and "tl.fromTo(u, { x: dx }, { x: 0" in script


def test_a_refused_lint_names_every_error_before_its_warnings_and_keeps_the_whole_log(tmp_path, monkeypatch):
    """the message holds each error line and its fix, then the count, however long the warnings after them;
    the whole lint output stays in the comp folder, and the fix names it."""
    said = ("  ✗ gsap_non_transform_motion: GSAP tween on \".frame-url\" uses letterSpacing.\n    Fix: hold the final value statically.\n"
            "  ✗ gsap_non_transform_motion: GSAP tween on \"el\" uses letterSpacing.\n    Fix: animate each glyph's x.\n"
            + "  ⚠ negative_z_index: a layer sits behind the composition. " * 30 + "\n\n◇  2 error(s), 1 warning(s)\n")
    monkeypatch.setattr(renderer, "run", lambda args, cwd, timeout=None: subprocess.CompletedProcess(args, 1, stdout=said, stderr=""))
    tl = {"canvas": {"width": 1080, "height": 1920, "fps": 30}, "duration_s": 2.0}

    with pytest.raises(video_engine.EngineError) as refused:
        video_engine.render_hyperframes(tl, tmp_path / "work", tmp_path / "out.mp4")

    why, log = refused.value.why, tmp_path / "work" / "comp" / "lint.txt"
    assert why.count("gsap_non_transform_motion") == 2 and "Fix: animate each glyph's x." in why and why.endswith("2 error(s), 1 warning(s)")
    assert "negative_z_index" not in why and log.read_text(encoding="utf-8") == said and str(log) in refused.value.fix


def test_render_effectcraft_hyperframes_and_render_timeline(tmp_path, monkeypatch):
    ec_calls = []
    hf_calls = []
    ff_calls = []

    def fake_ec(args, cwd, timeout=600, fonts_dir=None):
        ec_calls.append((args, cwd))
        if "--out" in args:
            Path(args[args.index("--out") + 1]).write_bytes(b"fake-silent-mp4")
        elif "--save-as" in args:
            Path(args[args.index("--save-as") + 1]).write_bytes(b"fake-ecproj")
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    hf_staged: dict[str, object] = {}

    def fake_hf(args, cwd, timeout=600):
        cwd_path = Path(cwd)
        hf_calls.append((args, cwd_path))
        hf_staged["has_index"] = (cwd_path / "index.html").is_file()
        hf_staged["fonts"] = [p.name for p in (cwd_path / "fonts").glob("*.ttf")] if (cwd_path / "fonts").is_dir() else []
        if "-o" in args:
            Path(args[args.index("-o") + 1]).write_bytes(b"fake-hf-silent")
        return subprocess.CompletedProcess(args, 0, stdout="ok", stderr="")

    def fake_ffmpeg(args, timeout=600):
        ff_calls.append(args)
        Path(args[-1]).write_bytes(b"0" * 2048)
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    def fake_ffprobe(args, timeout=60):
        payload = {
            "streams": [
                {"codec_type": "video", "width": 1080, "height": 1920, "avg_frame_rate": "30/1", "codec_name": "h264"},
                {"codec_type": "audio", "codec_name": "aac"},
            ],
            "format": {"duration": "5.000", "size": "2048"},
        }
        return subprocess.CompletedProcess(args, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(video_engine, "_which_effectcraft", lambda: "/fake/effectcraft-cli")
    monkeypatch.setattr(video_engine, "_run_effectcraft", fake_ec)
    monkeypatch.setattr(renderer, "run", fake_hf)
    monkeypatch.setattr(video_engine, "_run_ffmpeg", fake_ffmpeg)
    monkeypatch.setattr(video_engine, "_run_ffprobe", fake_ffprobe)

    mix_wav = tmp_path / "mix.wav"
    mix_wav.write_bytes(b"RIFFmix")
    tl_vertical = {"width": 1080, "height": 1920, "fps": 30, "duration_s": 5.0, "audio": str(mix_wav), "beats": [{"id": "b1", "device": "title", "t0": 0.0, "t1": 3.0, "vars": {"text": "Hello"}}]}

    # 1. Default ("auto") HyperFrames path on vertical 9:16 (even when EffectCraft is ready, #109)
    monkeypatch.setattr(video_engine, "effectcraft_ready", lambda: {"engine": "effectcraft-cli", "version": "0.25.1", "ok": True, "why": "", "fix": ""})
    monkeypatch.setattr(renderer, "ready", lambda: {"engine": "hyperframes", "version": renderer.VERSION, "ok": True})
    out_hf = tmp_path / "out_hf.mp4"
    res_hf = video_engine.render_timeline(tl_vertical, tmp_path / "work_hf", out_hf)
    assert res_hf["engine"] == "hyperframes"
    assert res_hf["version"] == renderer.VERSION
    assert res_hf["fallback"] is False
    assert res_hf["bytes"] == 2048
    assert res_hf["width"] == 1080 and res_hf["height"] == 1920
    assert hf_staged.get("has_index") is True
    assert hf_staged.get("fonts")
    assert not (tmp_path / "work_hf" / "comp").exists()
    assert not (tmp_path / "work_hf" / "picture.mp4").exists()
    assert sorted(c[0][0] for c in hf_calls) == ["check", "lint", "render"]
    assert any("-i" in c and str(mix_wav) in c for c in ff_calls)

    # 2. Explicit EffectCraft path (opt-in / deprecated fallback)
    out_ec = tmp_path / "out_ec.mp4"
    res_ec = video_engine.render_timeline(tl_vertical, tmp_path / "work_ec", out_ec, requested_engine="effectcraft")
    assert res_ec["engine"] == "effectcraft"
    assert res_ec["version"] == "0.25.1"
    assert res_ec["fallback"] is False
    assert (tmp_path / "work_ec" / "commands.json").is_file()

    # 3. EffectCraft host fallback when HyperFrames is unavailable
    monkeypatch.setattr(renderer, "ready", lambda: {"engine": "hyperframes", "version": renderer.VERSION, "ok": False})
    out_fb = tmp_path / "out_fb.mp4"
    res_fb = video_engine.render_timeline(tl_vertical, tmp_path / "work_fb", out_fb)
    assert res_fb["engine"] == "effectcraft"
    assert res_fb["version"] == "0.25.1"
    assert res_fb["fallback"] is True


def test_probe_video_and_measure_video(tmp_path, monkeypatch):
    fake_mp4 = tmp_path / "film.mp4"
    fake_mp4.write_bytes(b"x" * 4096)

    probe_payload = {
        "streams": [
            {"codec_type": "video", "width": 1080, "height": 1920, "avg_frame_rate": "30000/1000", "codec_name": "h264"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
        "format": {"duration": "15.250", "size": "4096"},
    }
    monkeypatch.setattr(
        video_engine,
        "_run_ffprobe",
        lambda args, timeout=60: subprocess.CompletedProcess(args, 0, stdout=json.dumps(probe_payload), stderr=""),
    )
    monkeypatch.setattr(
        audio,
        "measure_loudness",
        lambda path: {"integrated_lufs": -14.0, "true_peak_db": -1.5, "lra": 4.8},
    )

    # Clean video: no black frames
    monkeypatch.setattr(
        video_engine,
        "_run_ffmpeg",
        lambda args, timeout=600: subprocess.CompletedProcess(args, 0, stdout="", stderr=""),
    )
    probed = video_engine.probe_video(fake_mp4)
    assert probed == {
        "width": 1080,
        "height": 1920,
        "fps": 30.0,
        "duration_s": 15.25,
        "has_audio": True,
        "codec": "h264",
        "bytes": 4096,
    }

    measured = video_engine.measure_video(fake_mp4)
    assert measured["ok"] is True
    assert measured["has_black_frames"] is False
    assert measured["integrated_lufs"] == -14.0

    # Video with black flash fails measurement
    black_log = "[blackdetect @ 0x1] black_start:2.400 black_end:2.750 black_duration:0.350\n"
    monkeypatch.setattr(
        video_engine,
        "_run_ffmpeg",
        lambda args, timeout=600: subprocess.CompletedProcess(args, 0, stdout="", stderr=black_log),
    )
    bad = video_engine.measure_video(fake_mp4)
    assert bad["ok"] is False
    assert bad["has_black_frames"] is True
    assert bad["black_spans"] == [{"start": 2.4, "duration_s": 0.35}]


def test_cut_review_strips_tiles_real_frames_across_cut(tmp_path):
    # Create a real 2.0s 30fps video: frames 0..29 are Red (BGR 0,0,220), frames 30..59 are Blue (BGR 220,0,0)
    w, h, fps = 180, 240, 30
    red = np.zeros((h, w, 3), dtype=np.uint8)
    red[:, :] = (0, 0, 220)
    blue = np.zeros((h, w, 3), dtype=np.uint8)
    blue[:, :] = (220, 0, 0)
    vid = _write_synthetic_video(tmp_path / "cut_test.mp4", width=w, height=h, fps=fps, frames_bgr=[red] * 30 + [blue] * 30)

    offsets = (-0.15, -0.04, 0.0, 0.04, 0.15)
    strips = video_engine.cut_review_strips(vid, [1.0], tmp_path / "strips", offsets=offsets)
    assert len(strips) == 1
    assert strips[0].suffix == ".png"
    assert strips[0].is_file()

    img = cv2.imread(str(strips[0]))
    assert img is not None
    expected_w = len(offsets) * w + (len(offsets) - 1) * 2
    assert img.shape == (h, expected_w, 3)

    # First tile (t=0.85s, before cut) center pixel must be Red-dominant (R > B)
    left_center = img[h // 2, w // 2]
    assert int(left_center[2]) > int(left_center[0]) + 100

    # Last tile (t=1.15s, after cut) center pixel must be Blue-dominant (B > R)
    right_x = expected_w - w // 2
    right_center = img[h // 2, right_x]
    assert int(right_center[0]) > int(right_center[2]) + 100

    # Multiple cut timestamps produce one PNG strip each
    multi = video_engine.cut_review_strips(vid, [0.5, 1.0, 1.5], tmp_path / "multi_strips")
    assert len(multi) == 3
    assert all(p.is_file() and p.suffix == ".png" for p in multi)


def _waves(width: int, period: int, level: int) -> np.ndarray:
    """A soft grey wave pattern 240 px tall: a pan moves it, a cut replaces it."""
    x, y = np.arange(width)[None, :], np.arange(240)[:, None]
    return np.clip(level + 60 * np.sin(2 * np.pi * x / period) * np.cos(2 * np.pi * y / 120), 0, 255).astype(np.uint8)


def _pan(canvas: np.ndarray, step_px: int, frames: int) -> list[np.ndarray]:
    return [np.ascontiguousarray(canvas[:, k * step_px:k * step_px + 160]) for k in range(frames)]


def test_scan_frames_finds_a_hard_cut_and_no_cut_in_a_smooth_or_fast_pan():
    # a pan over one place, then a hard cut to another place at frame 36 (1.5 s at 24 fps)
    bright, dark = _waves(2000, 90, 150), _waves(2000, 37, 70)
    assert video_engine.scan_frames(_pan(bright, 6, 36) + _pan(dark, 6, 24), 24)["cuts"] == [1.5]

    # A fast pan changes every frame as much as a cut may (about 24 of 255), but no frame stands out
    fast = _pan(bright, 15, 60)
    assert video_engine.scan_frames(fast, 24) == {"cuts": [], "dim_spans": []}

    # Two spikes closer than CUT_MERGE_S (a one-frame flash) are one cut, at the first
    flash = _pan(bright, 6, 24) + [np.full((240, 160), 250, np.uint8)] + _pan(bright, 6, 30)[24:]
    assert video_engine.scan_frames(flash, 24)["cuts"] == [1.0]


def test_scan_frames_reports_near_dark_spans_and_leaves_short_dips_bright_and_black_frames_out():
    def grey(level: int, frames: int) -> list[np.ndarray]:
        return [np.full((240, 160), level, np.uint8)] * frames

    # 1 s bright, 0.625 s at luma 35, 1 s bright, a 0.21 s dip, 1 s bright, then 0.75 s of black frames
    film = grey(120, 24) + grey(35, 15) + grey(120, 24) + grey(35, 5) + grey(120, 24) + grey(5, 18)
    dim = {"start_s": 1.0, "end_s": 1.625, "duration_s": 0.625, "mean_luma": 35.0}

    # The black row speaks for black frames (`measure_video` passes its black spans): they are no near-dark span
    assert video_engine.scan_frames(film, 24, black_spans=[{"start": 92 / 24, "duration_s": 0.75}])["dim_spans"] == [dim]
    # Without a black span the dark tail is near-dark too
    assert video_engine.scan_frames(film, 24)["dim_spans"] == [
        dim, {"start_s": 3.833, "end_s": 4.583, "duration_s": 0.75, "mean_luma": 5.0}]
    # Colour frames read the same, and a film with no dark frame has no span
    assert video_engine.scan_frames([cv2.cvtColor(f, cv2.COLOR_GRAY2BGR) for f in film[:63]], 24)["dim_spans"] == [dim]
    assert video_engine.scan_frames(grey(120, 48), 24)["dim_spans"] == []


def test_measure_video_reads_cuts_and_near_dark_spans_from_a_real_file(tmp_path, monkeypatch):
    # A real 3 s file at 30 fps: a bright place, a near-dark pass (1-2 s), then another place
    bgr = [cv2.cvtColor(f, cv2.COLOR_GRAY2BGR) for f in
           _pan(_waves(1200, 90, 150), 4, 30) + [np.full((240, 160), 30, np.uint8)] * 30 + _pan(_waves(1200, 37, 110), 4, 30)]
    vid = _write_synthetic_video(tmp_path / "film.mp4", width=160, height=240, fps=30, frames_bgr=bgr)
    probe = {"streams": [{"codec_type": "video", "width": 160, "height": 240, "avg_frame_rate": "30/1", "codec_name": "mpeg4"}],
             "format": {"duration": "3.0"}}
    monkeypatch.setattr(video_engine, "_run_ffprobe",
                        lambda args, timeout=60: subprocess.CompletedProcess(args, 0, stdout=json.dumps(probe), stderr=""))
    monkeypatch.setattr(video_engine, "_run_ffmpeg",
                        lambda args, timeout=600: subprocess.CompletedProcess(args, 0, stdout="", stderr=""))

    measured = video_engine.measure_video(vid)

    assert measured["scene_cuts"] == [1.0, 2.0]
    (span,) = measured["dim_spans"]
    assert (span["start_s"], span["end_s"]) == (1.0, 2.0) and span["mean_luma"] < video_engine.DIM_LUMA
    assert measured["ok"] is True, "cuts and near-dark spans never fail a measure"

    # A file that OpenCV cannot open has neither
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"x" * 4096)
    assert video_engine.scan_video(junk) == {"cuts": [], "dim_spans": []}


def test_16_9_universal_avatar_right_view_and_elevated_icon_cards(tmp_path):
    avatar = tmp_path / "presenter.png"
    cv2.imwrite(str(avatar), np.full((600, 400, 3), 80, dtype=np.uint8))
    tl = {
        "canvas": {"width": 1920, "height": 1080, "fps": 30},
        "duration_s": 6.0,
        "colours": {"accent": "#ef6347", "ink": "#111827", "paper": "#f8fafc"},
        "presenter": {"mode": "real_person", "layout": "avatar-right", "source": str(avatar)},
        "tracks": {
            "visuals": [],
            "beats": [
                {
                    "id": "c1",
                    "device": "cards",
                    "start": 0.0,
                    "end": 4.0,
                    "headline": "No other *subscriptions*",
                    "items": [
                        {"icon": "video", "color": "#ef6347", "label": "$ / month"},
                        {"icon": "scissors", "color": "#5b8def", "label": "$ / month"},
                        {"icon": "image", "color": "#29c76f", "label": "$ / month"},
                    ],
                }
            ],
            "captions": [],
            "audio": {},
            "end_card": {"enabled": False},
        },
    }
    choice = video_engine.choose_engine(tl, requested="auto", effectcraft_ok=True, hyperframes_ok=True)
    assert choice["engine"] == "hyperframes" and choice["fallback"] is False

    comp_dir = tmp_path / "comp"
    comp_dir.mkdir()
    doc = video_engine._build_hyperframes_html(tl, comp_dir=comp_dir)
    assert 'class="layout-avatar-right"' in doc
    assert '<aside id="avatar-card" class="avatar-card">' in doc
    assert '<em class="serif-em">subscriptions</em>' in doc
    assert doc.count('class="icon-tile"') == 3
    assert doc.count('class="card-icon"') == 3
    assert 'window.__timelines["film"] = tl;' in doc
    assert (comp_dir / "media" / "avatar-presenter.png").is_file()


def test_effectcraft_720p_proportional_scaling_veil_and_zero_caption_collision():
    tl = {
        "canvas": {"width": 720, "height": 1280, "fps": 30, "safe": [48, 120, 672, 1140]},
        "duration_s": 5.0,
        "colours": {"accent": "#3b82f6", "ink": "#111827"},
        "tracks": {
            "visuals": [{"id": "clip1", "source": "/media/clip.mp4", "kind": "video", "start": 0.0, "end": 5.0, "framing": "full"}],
            "beats": [
                {"id": "h1", "device": "hook", "start": 0.2, "end": 2.4, "headline": "One *core*"},
                {"id": "t1", "device": "title", "start": 2.5, "end": 4.8, "headline": "Ship *every* format"},
            ],
            "captions": [
                # Even if a caption asks for y right on top of the beat (858 px), engine moves it clear!
                {"text": "One core powers", "start": 0.2, "end": 2.4, "font_px": 42, "position": {"y": 858}},
            ],
            "audio": {},
            "end_card": {"enabled": False},
        },
    }
    cmds = video_engine.build_effectcraft_commands(tl)
    names = {c["params"].get("name") for c in cmds if c["command"] in ("layer.newShape", "layer.newText", "layer.newSolid")}
    assert "stage.veil" in names          # dark backdrop veil beneath full-frame beats
    assert "b.t1.card" in names           # full-frame title sits inside sleek dark card (never raw floating text)
    assert "b.t1.echo" not in names       # no unscaled clipped echo on full-frame card

    # Hook glass card is proportionally scaled (sc = 720 / 1080 = 0.667 -> height ~99 px, not 200 px!)
    hook_glass = next(c for c in cmds if c["command"] == "layer.newShape" and c["params"].get("name") == "b.h1.glass")
    assert hook_glass["params"]["size"][1] <= 110

    # Caption box moved cleanly out of the overlapping hook beat's vertical band (zero collision!)
    cap_box = next(c for c in cmds if c["command"] == "layer.newShape" and c["params"].get("name") == "cap0.box")
    beat_y = hook_glass["params"]["position"][1]
    assert abs(cap_box["params"]["position"][1] - beat_y) >= 120


def test_the_presenter_card_grows_and_shrinks_over_a_scene_and_never_beside_an_empty_stage():
    # The episode opens on the presenter full frame and shrinks to the card as the first scene starts under it.
    assert video_engine._card_moves([{"start": 0.0, "end": 4.708, "presenter": "full"}], 25.292) == (
        "full", [{"at": 4.708, "from": "full", "to": "card", "s": 0.6}])
    # It grows over the scene that runs until its span, and the end sheet covers it after.
    assert video_engine._card_moves([{"start": 10.417, "end": 17.333, "presenter": "full"}], 17.333) == (
        "card", [{"at": 9.817, "from": "card", "to": "full", "s": 0.6}])
    # `off` fades the card inside its span, over the scene that fills the frame; a short scene halves the move.
    assert video_engine._card_moves([{"start": 2.0, "end": 3.0, "presenter": "off"},
                                     {"start": 3.5, "end": 6.0, "presenter": "full"}], 9.0) == ("card", [
        {"at": 1.65, "from": "card", "to": "off", "s": 0.35}, {"at": 2.65, "from": "off", "to": "card", "s": 0.35},
        {"at": 3.25, "from": "card", "to": "full", "s": 0.25}, {"at": 6.0, "from": "full", "to": "card", "s": 0.6}])
    assert video_engine._card_moves([], 9.0) == ("card", [])


# =============================================================================
# Dual-engine parity: end_frame modes, caption ground/stress, zero-grain grade
# =============================================================================


def _assert_zero_grain_or_noise_effectcraft(cmds: list[dict]) -> None:
    for c in cmds:
        if c.get("command") == "effect.apply":
            eff = str(c["params"].get("effect") or "").lower()
            assert "grain" not in eff, f"Forbidden grain effect in EffectCraft: {eff}"
            assert "noise" not in eff, f"Forbidden noise effect in EffectCraft: {eff}"
    blob = json.dumps(cmds).lower()
    for banned in ("add grain", "film grain", "fractal noise", "turbulent noise"):
        assert banned not in blob


def _assert_zero_grain_or_noise_hyperframes(doc: str) -> None:
    low = doc.lower()
    for banned in ("feturbulence", "film-grain", "film_grain", "add grain", "noise-overlay", "grain-overlay"):
        assert banned not in low, f"Forbidden grain/noise pattern in HyperFrames HTML: {banned}"


def test_dual_engine_end_frame_parity_across_all_three_modes(tmp_path):
    cv2.imwrite(str(tmp_path / "logo.png"), np.zeros((200, 400, 4), np.uint8))
    clip_path = tmp_path / "shot.mp4"
    clip_path.write_bytes(b"fake-clip")

    def make_tl(mode: str, *, start: float, duration_s: float) -> dict:
        return {
            "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [96, 250, 984, 1500]},
            "duration_s": duration_s,
            "_media_root": str(tmp_path),
            "colours": {"accent": "#c9a25f", "ink": "#10141c", "paper": "#f7f5f0", "on_accent": "#10141c", "hi_dark": "#e8cf9d"},
            "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
            "tracks": {
                "visuals": [{"id": "v1", "source": "shot.mp4", "kind": "video", "start": 0.0, "end": 6.0}],
                "beats": [],
                "captions": [],
                "audio": {},
                "end_card": {
                    "enabled": True,
                    "mode": mode,
                    "sheet": mode == "sheet",
                    "start": start,
                    "duration_s": 3.0,
                    "push_s": 0.6,
                    "fade_s": 0.6,
                    "logo_file": "logo.png",
                    "headline": "Quiet harbour mornings",
                    "cta": "Book now",
                    "bullets": ["Waterfront residences", "Private marina"],
                    "url": "example.com",
                },
            },
        }

    # 1. sheet: rising dark panel with logo, headline, bullets, CTA, URL
    tl_sheet = make_tl("sheet", start=6.0, duration_s=9.0)
    ec_sheet = video_engine.build_effectcraft_commands(tl_sheet)
    comp_sheet = tmp_path / "comp_sheet"
    comp_sheet.mkdir()
    hf_sheet = video_engine._build_hyperframes_html(tl_sheet, comp_dir=comp_sheet)
    ec_sheet_names = {c["params"].get("name") for c in ec_sheet}
    assert {"end.ground", "end.light", "end.head", "end.rule", "end.p0", "end.go", "end.url"} <= ec_sheet_names
    assert not (ec_sheet_names & {"end.shade", "end.backdrop"})
    assert 'id="end-card" class="end-sheet"' in hf_sheet
    assert 'id="end-frame"' not in hf_sheet and 'id="end-fade"' not in hf_sheet
    assert "Waterfront residences" in hf_sheet and "Book now" in hf_sheet

    # 2. minimal_overlay: logo + 1 line + URL over moving footage with soft gradient scrim, ZERO boxes/bullets/buttons
    tl_min = make_tl("minimal_overlay", start=3.0, duration_s=6.0)
    ec_min = video_engine.build_effectcraft_commands(tl_min)
    comp_min = tmp_path / "comp_min"
    comp_min.mkdir()
    hf_min = video_engine._build_hyperframes_html(tl_min, comp_dir=comp_min)
    hf_min_dom = hf_min.split('<script id="timeline-data"', 1)[0]
    ec_min_names = {c["params"].get("name") for c in ec_min}
    assert {"end.shade", "end.head", "end.url"} <= ec_min_names
    assert not (ec_min_names & {"end.ground", "end.light", "end.rule", "end.go", "end.p0", "end.sub", "end.backdrop"})
    assert '<section id="end-frame" class="end-frame" data-t0="3.0000">' in hf_min_dom
    assert 'id="end-card"' not in hf_min_dom and 'id="end-fade"' not in hf_min_dom
    assert "Waterfront residences" not in hf_min_dom and "Book now" not in hf_min_dom
    assert "Quiet harbour mornings" in hf_min_dom and "EXAMPLE.COM" in hf_min_dom

    # 3. fade_black: clean 0.6s fade of final footage into deep dark background with centered logo, 1 line, URL
    tl_fade = make_tl("fade_black", start=6.0, duration_s=9.0)
    ec_fade = video_engine.build_effectcraft_commands(tl_fade)
    comp_fade = tmp_path / "comp_fade"
    comp_fade.mkdir()
    hf_fade = video_engine._build_hyperframes_html(tl_fade, comp_dir=comp_fade)
    hf_fade_dom = hf_fade.split('<script id="timeline-data"', 1)[0]
    ec_fade_names = {c["params"].get("name") for c in ec_fade}
    assert {"end.backdrop", "end.head", "end.url"} <= ec_fade_names
    assert not (ec_fade_names & {"end.ground", "end.light", "end.rule", "end.go", "end.p0", "end.sub", "end.shade"})
    # EffectCraft backdrop fades cleanly over 0.6s while last shot extends through the 0.6s fade
    fade_expr = next(
        c["params"]["expression"] for c in ec_fade
        if c["command"] == "prop.setExpression" and c["params"]["layer"] == "end.backdrop" and c["params"]["path"] == "transform/opacity"
    )
    assert "io((time-6.0000)/0.6000)" in fade_expr
    assert _layer_timing(ec_fade)["clip00.shot.mp4"] == (0.0, 6.6)
    assert _layer_timing(ec_fade)["end.backdrop"] == (6.0, 9.0)
    # Centered text & logo in EffectCraft
    ec_fade_url = next(c["params"] for c in ec_fade if c["command"] == "layer.newText" and c["params"]["name"] == "end.url")
    assert (ec_fade_url["text"], ec_fade_url["justify"]) == ("EXAMPLE.COM", "center")
    ec_fade_head = next(c["params"] for c in ec_fade if c["command"] == "layer.newText" and c["params"]["name"] == "end.head")
    assert ec_fade_head["justify"] == "center"
    # HyperFrames fade_black parity
    assert 'id="end-fade" class="end-fade" data-t0="6.0000"' in hf_fade_dom
    assert 'data-fade="0.600"' in hf_fade_dom
    assert 'class="fade-backdrop"' in hf_fade_dom
    assert 'class="fade-head"' in hf_fade_dom and "Quiet harbour mornings" in hf_fade_dom
    assert 'class="fade-url"' in hf_fade_dom and "EXAMPLE.COM" in hf_fade_dom
    assert 'id="end-card"' not in hf_fade_dom and 'id="end-frame"' not in hf_fade_dom
    assert "Waterfront residences" not in hf_fade_dom and "Book now" not in hf_fade_dom
    assert 'data-t1="6.6000"' in hf_fade_dom  # final visual held through 0.6s fade

    for cmds in (ec_sheet, ec_min, ec_fade):
        _assert_zero_grain_or_noise_effectcraft(cmds)
    for doc in (hf_sheet, hf_min, hf_fade):
        _assert_zero_grain_or_noise_hyperframes(doc)


@pytest.mark.parametrize("ground", ["box", "outline", "none"])
@pytest.mark.parametrize("stress", ["chip", "accent", "none"])
def test_dual_engine_captions_ground_and_stress_full_parity(ground, stress):
    hi_dark = "#f4b97f"
    on_accent = "#10141c"
    accent = "#c97a2b"
    tl = {
        "canvas": {"width": 1080, "height": 1920, "fps": 30, "safe": [96, 250, 984, 1500]},
        "duration_s": 4.0,
        "colours": {"accent": accent, "ink": "#10141c", "paper": "#ffffff", "on_accent": on_accent, "hi_dark": hi_dark},
        "fonts": {"display": {"family": "Baskervville", "style": "italic"}},
        "tracks": {
            "visuals": [],
            "beats": [],
            "audio": {},
            "end_card": {"enabled": False},
            "captions": [
                {
                    "start": 0.5,
                    "end": 3.0,
                    "text": "Golden harbour light",
                    "ground": ground,
                    "stress": stress,
                    "font_px": 54,
                    "words": [
                        {"word": "Golden", "start": 0.5, "end": 1.2},
                        {"word": "harbour", "start": 1.2, "end": 2.1, "emphasis": True},
                        {"word": "light", "start": 2.1, "end": 3.0, "stress": True},
                    ],
                }
            ],
        },
    }

    cmds = video_engine.build_effectcraft_commands(tl)
    doc = video_engine._build_hyperframes_html(tl)
    _assert_zero_grain_or_noise_effectcraft(cmds)
    _assert_zero_grain_or_noise_hyperframes(doc)

    names = {c["params"].get("name") for c in cmds}
    cap_cmd = next(c["params"] for c in cmds if c["command"] == "layer.newText" and c["params"]["name"] == "cap0")
    set_text_cmds = [c["params"] for c in cmds if c["command"] == "layer.setText" and c["params"]["layer"] == "cap0"]

    # Ground parity
    if ground == "box":
        assert "cap0.box" in names and "cap0.shade" not in names
        assert not cap_cmd.get("applyStroke")
        assert 'class="cap"' in doc and 'class="cap bare"' not in doc and 'class="cap outline"' not in doc
    elif ground == "outline":
        assert "cap0.box" not in names and "cap0.shade" not in names
        assert cap_cmd.get("applyFill") is True and cap_cmd.get("applyStroke") is True
        assert cap_cmd.get("strokeOverFill") is False and cap_cmd.get("strokeWidth", 0) >= 4
        assert 'class="cap outline"' in doc
        assert "-webkit-text-stroke:" in doc and "paint-order: stroke fill;" in doc
    else:  # none
        assert "cap0.shade" in names and "cap0.box" not in names
        assert 'class="cap bare"' in doc

    # Stress parity (verifies both `emphasis: True` and `stress: True` word flags)
    if stress == "chip":   # the two stressed words side by side stand on one chip
        assert "cap0.chip0" in names and "cap0.chip1" not in names
        chip_shape = next(c["params"] for c in cmds if c["command"] == "layer.newShape" and c["params"]["name"] == "cap0.chip0")
        assert chip_shape["fill"] == accent
        assert [(c["range"], c["fill"]) for c in set_text_cmds] == [([7, 14], on_accent), ([15, 20], on_accent)]
        assert '<span class="cap-stress-chip">harbour light</span>' in doc
        assert f"--accent: {accent};" in doc and f"--on-accent: {on_accent};" in doc
    elif stress == "accent":
        assert "cap0.chip0" not in names and "cap0.chip1" not in names
        assert [(c["range"], c["fill"]) for c in set_text_cmds] == [([7, 14], hi_dark), ([15, 20], hi_dark)]
        assert '<span class="cap-stress-accent">harbour</span> <span class="cap-stress-accent">light</span>' in doc
        assert f"--hi-dark: {hi_dark};" in doc
        assert ".cap-stress-accent { color: var(--hi-dark); }" in doc
    else:  # none
        assert "cap0.chip0" not in names and "cap0.chip1" not in names
        assert set_text_cmds == []
        dom = doc.split("<body>", 1)[1].split("<script", 1)[0]
        assert "cap-stress-chip" not in dom and "cap-stress-accent" not in dom
        assert "<span>Golden harbour light</span>" in doc


def test_dual_engine_zero_grain_grade_adjustments(tmp_path):
    clip = tmp_path / "shot.mp4"
    clip.write_bytes(b"fake-clip")
    tl_graded = {
        "canvas": {"width": 1080, "height": 1920, "fps": 30},
        "duration_s": 5.0,
        "_media_root": str(tmp_path),
        "tracks": {
            "visuals": [{"id": "v1", "source": "shot.mp4", "kind": "video", "start": 0.0, "end": 5.0}],
            "beats": [],
            "captions": [],
            "audio": {},
            "end_card": {"enabled": False},
        },
        "grade": {"contrast": 1.12, "saturation": 1.08, "warmth": 0.15, "vignette": 24.0},
    }

    cmds = video_engine.build_effectcraft_commands(tl_graded)
    doc = video_engine._build_hyperframes_html(tl_graded)

    # STRICTLY ZERO grain or noise in either engine
    _assert_zero_grain_or_noise_effectcraft(cmds)
    _assert_zero_grain_or_noise_hyperframes(doc)

    # EffectCraft applies lightweight Vignette + Color Grading on `finish` adjustment layer
    finish_effects = [c["params"]["effect"] for c in cmds if c["command"] == "effect.apply" and "finish" in (c["params"].get("layers") or ())]
    assert finish_effects == ["Vignette", "Color Grading"]
    finish_props = {
        c["params"]["path"]: c["params"]["value"]
        for c in cmds
        if c["command"] == "prop.set" and c["params"].get("layer") == "finish"
    }
    assert finish_props["effects/#1/amount"] == pytest.approx(24.0)
    assert finish_props["effects/#2/basicCorrection/tone/contrast"] == pytest.approx(12.0)
    assert finish_props["effects/#2/basicCorrection/saturation"] == pytest.approx(108.0)
    assert finish_props["effects/#2/basicCorrection/whiteBalance/temperature"] == pytest.approx(15.0)

    # HyperFrames applies lightweight CSS filter + warmth wash + vignette overlay (zero noise/grain)
    assert "contrast(1.120)" in doc
    assert "saturate(1.080)" in doc
    assert 'class="grade-vignette"' in doc
    assert 'class="grade-warmth"' in doc

    # Neutral grade with vignette=0 emits neither Vignette nor Color Grading / CSS filter
    tl_neutral = {**tl_graded, "grade": {"contrast": 1.0, "saturation": 1.0, "warmth": 0.0, "vignette": 0.0}}
    cmds_neutral = video_engine.build_effectcraft_commands(tl_neutral)
    doc_neutral = video_engine._build_hyperframes_html(tl_neutral)
    assert not any(c["command"] == "layer.newAdjustment" and c["params"].get("name") == "finish" for c in cmds_neutral)
    assert 'class="grade-vignette"' not in doc_neutral
    assert 'class="grade-warmth"' not in doc_neutral
    assert "contrast(" not in doc_neutral
    _assert_zero_grain_or_noise_effectcraft(cmds_neutral)
    _assert_zero_grain_or_noise_hyperframes(doc_neutral)

