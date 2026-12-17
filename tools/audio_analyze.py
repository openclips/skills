#!/usr/bin/env python3
"""Universal Reference Audio DNA Analyzer & Seed Audio 1.5 SFX Layering CLI.

Works across ALL OpenClips Style Packs (`youtube-editorial`, `product-commercial`,
`saas-product-demo`, `ugc-handheld-phone`, `light-editorial-brand`, etc.) to:

1. `analyze`: Extract objective acoustic & creative Audio DNA from any viral reference video:
   - Separates the reference soundtrack into 3 clean WAV stems (`speaker`, `sfx`, `bgm`) via
     BytePlus Seed Audio 1.5 (`dola-seed-audio-1-5-261128`, `role: "separate_audio"`).
   - Measures EBU R128 loudness (`LUFS`, `dBTP`, `LRA`), RMS, Voice-to-BGM ratio (dB),
     SFX-to-Voice / SFX-to-BGM ratios, 5-band Hz FFT energy distribution + spectral centroid,
     BGM tempo/BPM estimate, SFX transient onset timeline (automatically slicing clean
     individual SFX hits into `sfx_slices/*.wav`), speaker pitch F0 (vocal register / gender
     hint), and optional ElevenLabs Scribe v2 word-level WPM + 0-3 s hook transcript.
   - Writes `audio_dna.json` with an actionable `director_recipe` for the production pipeline.

2. `v2a-sfx`: Generate a frame-synchronized SFX-only stereo WAV layer directly from a rendered
   video via Seed Audio 1.5 (`role: "reference_video"`), chunking automatically with smooth
   crossfades for videos longer than `--chunk-s` so every motion beat stays razor-locked.

3. `gen-sfx`: Generate a targeted custom SFX hit (e.g. felt-tip highlighter marker stroke,
   kettle lid click, mechanical keyboard burst, title slide) via Seed Audio 1.5, optionally
   timbre-conditioned on an isolated reference SFX slice (`role: "reference_audio"`).

4. `layer-mix`: Mix a base voice/music track with a Seed Audio 1.5 SFX stem (plus optional
   explicit timed SFX hits), applying clean 45 Hz high-pass filtering, gentle speech-sidechain
   ducking, and final broadcast `-14.0 LUFS` / `-1.5 dBTP` loudness normalization.

Usage:
    .venv/bin/python tools/audio_analyze.py analyze --video <ref.mp4> --out-dir <dir> [--transcribe]
    .venv/bin/python tools/audio_analyze.py v2a-sfx --video <out.mp4> --out <sfx.wav> --prompt "..."
    .venv/bin/python tools/audio_analyze.py gen-sfx --prompt "..." --out <hit.wav> [--ref-audio <slice.wav>]
    .venv/bin/python tools/audio_analyze.py layer-mix --base <base.wav> --sfx <sfx.wav> --out <final.wav>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters import audio as audio_adapter  # noqa: E402
from adapters.providers import Refused, byteplus, elevenlabs, openclips_api  # noqa: E402

SR = 48000
FREQ_BANDS = (
    ("sub_20_80hz", 20.0, 80.0),
    ("bass_80_250hz", 80.0, 250.0),
    ("lowmid_250_800hz", 250.0, 800.0),
    ("presence_800_4000hz", 800.0, 4000.0),
    ("air_4000_16000hz", 4000.0, 16000.0),
)


def _run_ffmpeg(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-y", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )


def _probe_duration(path: Path) -> float:
    res = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1",
            str(path),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    return float(res.stdout.strip() or 0.0)


def _read_mono_wav(path: Path, target_sr: int = 24000) -> tuple[np.ndarray, int]:
    """Decode any audio file to float32 mono numpy array in [-1, 1] via FFmpeg."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        _run_ffmpeg([
            "-loglevel", "error", "-i", str(path),
            "-vn", "-ac", "1", "-ar", str(target_sr), "-c:a", "pcm_s16le",
            str(tmp_path),
        ])
        with wave.open(str(tmp_path), "rb") as wf:
            n = wf.getnframes()
            sr = wf.getframerate()
            raw = wf.readframes(n)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        return samples, sr
    finally:
        tmp_path.unlink(missing_ok=True)


def measure_ebu_loudness(path: Path) -> dict[str, Any]:
    """Measure integrated LUFS, true peak dBTP, and LRA via FFmpeg loudnorm filter."""
    res = subprocess.run(
        [
            "ffmpeg", "-nostdin", "-hide_banner", "-i", str(path),
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
            "-f", "null", "-",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
    )
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", res.stderr, flags=re.S)
    if not matches:
        return {"lufs": None, "true_peak_dbtp": None, "lra_lu": None}
    data = json.loads(matches[-1])

    def _f(val: Any) -> float | None:
        try:
            x = float(val)
            return None if (math.isnan(x) or math.isinf(x)) else round(x, 2)
        except (TypeError, ValueError):
            return None

    return {
        "lufs": _f(data.get("input_i")),
        "true_peak_dbtp": _f(data.get("input_tp")),
        "lra_lu": _f(data.get("input_lra")),
    }


def analyze_spectrum_and_rms(samples: np.ndarray, sr: int) -> dict[str, Any]:
    """Compute RMS dBFS, peak dBFS, 5-band Hz energy share, and spectral centroid (Hz)."""
    if samples.size == 0:
        return {
            "duration_s": 0.0,
            "rms_dbfs": -96.0,
            "peak_dbfs": -96.0,
            "spectral_centroid_hz": 0.0,
            "bands_pct": {name: 0.0 for name, _, _ in FREQ_BANDS},
        }
    rms = float(np.sqrt(np.mean(samples * samples)))
    peak = float(np.max(np.abs(samples)))
    rms_db = round(20.0 * math.log10(max(rms, 1e-6)), 2)
    peak_db = round(20.0 * math.log10(max(peak, 1e-6)), 2)

    # Welch-style averaged power spectrum over 2048-sample Hann windows (50% overlap)
    win_n = 2048
    hop = 1024
    if samples.size < win_n:
        padded = np.pad(samples, (0, win_n - samples.size))
        frames = padded[None, :]
    else:
        n_frames = 1 + (samples.size - win_n) // hop
        idx = np.arange(win_n)[None, :] + np.arange(n_frames)[:, None] * hop
        frames = samples[idx]
    window = np.hanning(win_n).astype(np.float32)
    spec = np.fft.rfft(frames * window[None, :], axis=1)
    power = np.mean(np.abs(spec) ** 2, axis=0)
    freqs = np.fft.rfftfreq(win_n, d=1.0 / sr)

    valid = freqs >= 20.0
    total_p = float(np.sum(power[valid])) + 1e-12
    centroid = float(np.sum(freqs[valid] * power[valid]) / total_p)
    bands_pct: dict[str, float] = {}
    for name, lo, hi in FREQ_BANDS:
        mask = (freqs >= lo) & (freqs < hi)
        bands_pct[name] = round(100.0 * float(np.sum(power[mask])) / total_p, 1)

    return {
        "duration_s": round(samples.size / float(sr), 2),
        "rms_dbfs": rms_db,
        "peak_dbfs": peak_db,
        "spectral_centroid_hz": round(centroid, 1),
        "bands_pct": bands_pct,
    }


def estimate_bpm(samples: np.ndarray, sr: int) -> dict[str, Any]:
    """Estimate dominant tempo (BPM in 72..164) from half-wave-rectified energy onset flux."""
    if samples.size < sr * 3:
        return {"bpm": None, "confidence": 0.0}
    hop = 512
    n_frames = samples.size // hop
    trimmed = samples[: n_frames * hop].reshape(n_frames, hop)
    env = np.sqrt(np.mean(trimmed * trimmed, axis=1))
    flux = np.maximum(0.0, np.diff(env, prepend=env[0]))
    if float(np.max(flux)) < 1e-4:
        return {"bpm": None, "confidence": 0.0}
    flux = flux - np.mean(flux)
    ac = np.correlate(flux, flux, mode="full")[n_frames - 1 :]
    ac0 = float(ac[0]) + 1e-12
    fps = sr / float(hop)
    min_lag = max(1, int(round(fps * 60.0 / 164.0)))
    max_lag = min(ac.size - 1, int(round(fps * 60.0 / 72.0)))
    if max_lag <= min_lag:
        return {"bpm": None, "confidence": 0.0}
    region = ac[min_lag : max_lag + 1]
    best_idx = int(np.argmax(region))
    best_lag = min_lag + best_idx
    bpm = round(60.0 * fps / float(best_lag), 1)
    conf = round(max(0.0, min(1.0, float(region[best_idx]) / ac0)), 3)
    return {"bpm": bpm, "confidence": conf}


def estimate_pitch_f0(samples: np.ndarray, sr: int) -> dict[str, Any]:
    """Estimate median fundamental pitch (F0 Hz) on voiced segments -> speaker register hint."""
    frame_len = int(sr * 0.04)  # 40 ms
    hop = int(sr * 0.02)
    if samples.size < frame_len:
        return {"median_f0_hz": None, "voiced_ratio": 0.0, "register_hint": "unknown"}
    min_lag = int(sr / 340.0)  # 340 Hz
    max_lag = int(sr / 75.0)   # 75 Hz
    f0s: list[float] = []
    voiced = 0
    total = 0
    for start in range(0, samples.size - frame_len, hop):
        seg = samples[start : start + frame_len]
        rms = float(np.sqrt(np.mean(seg * seg)))
        total += 1
        if rms < 0.015:
            continue
        seg = seg - np.mean(seg)
        ac = np.correlate(seg, seg, mode="full")[frame_len - 1 :]
        if ac[0] <= 1e-9:
            continue
        sub = ac[min_lag : min(max_lag, ac.size)]
        if sub.size == 0:
            continue
        pk = int(np.argmax(sub))
        if float(sub[pk]) / float(ac[0]) >= 0.42:
            voiced += 1
            f0s.append(sr / float(min_lag + pk))
    voiced_ratio = round(voiced / float(max(total, 1)), 3)
    if len(f0s) < 5:
        return {"median_f0_hz": None, "voiced_ratio": voiced_ratio, "register_hint": "no_clear_speech"}
    med = round(float(np.median(f0s)), 1)
    if med >= 175.0:
        hint = "female_bright"
    elif med <= 145.0:
        hint = "male_warm"
    else:
        hint = "mid_androgynous"
    return {"median_f0_hz": med, "voiced_ratio": voiced_ratio, "register_hint": hint}


def detect_sfx_events(
    samples: np.ndarray,
    sr: int,
    *,
    sfx_wav_path: Path | None = None,
    slice_dir: Path | None = None,
    threshold_dbfs: float = -30.0,
    max_slices: int = 16,
) -> list[dict[str, Any]]:
    """Detect discrete SFX transient windows in an isolated SFX stem and optionally slice WAV clips."""
    if samples.size == 0:
        return []
    hop = int(sr * 0.025)  # 25 ms frames
    n_frames = samples.size // hop
    if n_frames == 0:
        return []
    rms_frames = np.sqrt(np.mean(samples[: n_frames * hop].reshape(n_frames, hop) ** 2, axis=1))
    db_frames = 20.0 * np.log10(np.maximum(rms_frames, 1e-6))
    active = db_frames >= threshold_dbfs

    # Merge gaps shorter than 160 ms (6 frames) and discard micro-glitches < 75 ms
    raw_spans: list[list[int]] = []
    for i, flag in enumerate(active):
        if flag:
            if raw_spans and (i - raw_spans[-1][1]) <= 6:
                raw_spans[-1][1] = i
            else:
                raw_spans.append([i, i])

    events: list[dict[str, Any]] = []
    if slice_dir is not None and sfx_wav_path is not None and sfx_wav_path.is_file():
        slice_dir.mkdir(parents=True, exist_ok=True)

    for idx, (s_f, e_f) in enumerate(raw_spans, 1):
        start_s = max(0.0, (s_f * hop) / float(sr) - 0.04)
        end_s = min(samples.size / float(sr), ((e_f + 1) * hop) / float(sr) + 0.08)
        dur_s = round(end_s - start_s, 3)
        if dur_s < 0.10:
            continue
        seg = samples[int(start_s * sr) : int(end_s * sr)]
        spec = analyze_spectrum_and_rms(seg, sr)
        c = spec["spectral_centroid_hz"]
        if c < 280:
            char = "sub_hit_or_thump"
        elif c < 1100:
            char = "whoosh_or_sweep" if dur_s >= 0.35 else "tactile_pop_or_knock"
        elif c < 3000:
            char = "marker_or_paper_or_click"
        else:
            char = "crisp_tick_or_shimmer"
        ev: dict[str, Any] = {
            "index": len(events) + 1,
            "start_s": round(start_s, 2),
            "end_s": round(end_s, 2),
            "duration_s": dur_s,
            "peak_dbfs": spec["peak_dbfs"],
            "centroid_hz": c,
            "character": char,
        }
        if slice_dir is not None and sfx_wav_path is not None and len(events) < max_slices:
            out_slice = slice_dir / f"sfx_{len(events)+1:02d}_{start_s:05.2f}s_{char}.wav"
            _run_ffmpeg([
                "-loglevel", "error",
                "-ss", f"{start_s:.3f}", "-t", f"{dur_s:.3f}",
                "-i", str(sfx_wav_path),
                "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
                str(out_slice),
            ])
            ev["slice_file"] = str(out_slice)
        events.append(ev)
    return events


def transcribe_voice_stem(voice_wav: Path, *, force: bool = False) -> dict[str, Any]:
    """Run ElevenLabs Scribe v2 on an isolated speaker stem -> exact WPM & 0-3s hook text."""
    folder = voice_wav.parent
    out_json = folder / "speaker_transcript.json"
    if not out_json.is_file() or force:
        rec = {"name": "scribe-v2", "api_id": "scribe_v2", "does": ["speech"], "usd_per_hour": 0.22, "price_read": "2026-11-06"}
        sha = hashlib.sha256(voice_wav.read_bytes()).hexdigest()
        req = elevenlabs.prepare(rec, {"audio": {"file": voice_wav.name, "sha256": sha}, "seconds": _probe_duration(voice_wav)})
        handle = elevenlabs.submit(rec, req, folder)
        res = elevenlabs.collect(rec, handle, out_json)
        if res.get("state") != "done" or not out_json.is_file():
            return {"error": res.get("error") or "transcription_failed"}
    data = json.loads(out_json.read_text())
    words = [
        w for w in (data.get("words") or [])
        if w.get("type", "word") == "word" and str(w.get("word") or w.get("text") or "").strip()
    ]
    if not words:
        return {"text": data.get("text", ""), "word_count": 0, "wpm": 0.0, "hook_0_3s_text": ""}
    first_s = float(words[0].get("start", 0.0))
    last_s = float(words[-1].get("end", 0.0))
    span_s = max(0.5, last_s - first_s)
    wpm = round(len(words) * 60.0 / span_s, 1)
    hook_words = [
        str(w.get("word") or w.get("text") or "").strip()
        for w in words if float(w.get("start", 0.0)) <= 3.2
    ]
    # Compute average pause gap > 0.20s
    pauses = [
        round(float(words[i]["start"]) - float(words[i - 1]["end"]), 3)
        for i in range(1, len(words))
        if float(words[i]["start"]) - float(words[i - 1]["end"]) >= 0.20
    ]
    return {
        "text": str(data.get("text") or "").strip(),
        "word_count": len(words),
        "speech_span_s": round(span_s, 2),
        "wpm": wpm,
        "hook_0_3s_text": " ".join(hook_words),
        "pause_count_gt_200ms": len(pauses),
        "median_pause_s": round(float(np.median(pauses)), 3) if pauses else 0.0,
        "transcript_file": str(out_json),
    }


def cmd_analyze(args: argparse.Namespace) -> int:
    video = Path(args.video).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    if not video.is_file():
        raise FileNotFoundError(f"Reference video not found: {video}")

    total_dur = _probe_duration(video)
    start_s = max(0.0, float(getattr(args, "start_s", 0.0) or 0.0))
    rem_dur = max(1.0, total_dur - start_s)
    analyze_dur = min(rem_dur, float(args.max_s)) if args.max_s > 0 else rem_dur

    full_wav = out_dir / "full.wav"
    full_mp3 = out_dir / "full_for_sep.mp3"
    ss_args = ["-ss", f"{start_s:.3f}"] if start_s > 0 else []
    _run_ffmpeg([
        "-loglevel", "error", *ss_args, "-t", f"{analyze_dur:.3f}", "-i", str(video),
        "-vn", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", str(full_wav),
    ])
    _run_ffmpeg([
        "-loglevel", "error", "-i", str(full_wav),
        "-ar", "44100", "-ac", "2", "-b:a", "192k", str(full_mp3),
    ])

    sep_info: dict[str, Any] = {"skipped": True, "stems": {}, "estimated_usd": 0.0}
    existing_stems = {
        k: str(out_dir / f"stem_{k}.wav")
        for k in ("speaker", "sfx", "bgm")
        if (out_dir / f"stem_{k}.wav").is_file()
    }
    if not args.skip_separate:
        if existing_stems and not getattr(args, "force", False):
            sep_info = {"cached": True, "model": byteplus.SEED_AUDIO_DEFAULT_MODEL, "stems": existing_stems, "estimated_usd": 0.0}
        else:
            try:
                sep_info = byteplus.seed_audio_separate(full_mp3, out_dir)
            except Refused as exc:
                msg = str(exc)
                # If copyrighted BGM triggered OutputAudioSensitiveContentDetected, retry requesting
                # ONLY speaker + SFX (no music stem) on the cleaner window so we still recover SFX!
                if "OutputAudioSensitiveContentDetected" in msg:
                    try:
                        sep_info = byteplus.seed_audio_separate(
                            full_mp3,
                            out_dir,
                            prompt=(
                                "Separate this audio into 2 tracks ONLY (do NOT output background music): "
                                "1) spoken voice narration (speaker), "
                                "2) sound effects and foley (sfx: marker highlights, whooshes, ticks, clicks, impacts)."
                            ),
                        )
                        sep_info["note"] = "bgm_omitted_due_to_copyright_filter"
                    except Refused as exc2:
                        sep_info = {
                            "fallback_mode": "dsp_full_mix",
                            "refused_reason": str(exc2)[:300],
                            "stems": {},
                            "estimated_usd": 0.0,
                        }
                else:
                    sep_info = {
                        "fallback_mode": "dsp_full_mix",
                        "refused_reason": msg[:300],
                        "stems": {},
                        "estimated_usd": 0.0,
                    }

    stems = sep_info.get("stems") or {}
    speaker_path = Path(stems["speaker"]) if "speaker" in stems else None
    sfx_path = Path(stems["sfx"]) if "sfx" in stems else None
    bgm_path = Path(stems["bgm"]) if "bgm" in stems else None

    def _measure_file(p: Path | None) -> dict[str, Any] | None:
        if p is None or not p.is_file():
            return None
        s, sr = _read_mono_wav(p, target_sr=24000)
        return {
            "file": str(p),
            **measure_ebu_loudness(p),
            **analyze_spectrum_and_rms(s, sr),
        }

    full_stats = _measure_file(full_wav)
    speaker_stats = _measure_file(speaker_path)
    sfx_stats = _measure_file(sfx_path)
    bgm_stats = _measure_file(bgm_path)

    # Detailed stem features (gracefully fall back to full_wav DSP when stems were copyright-blocked)
    pitch_info = None
    if speaker_path and speaker_path.is_file():
        sp_s, sp_sr = _read_mono_wav(speaker_path, target_sr=24000)
        pitch_info = estimate_pitch_f0(sp_s, sp_sr)
    else:
        fl_s, fl_sr = _read_mono_wav(full_wav, target_sr=24000)
        pitch_info = estimate_pitch_f0(fl_s, fl_sr)

    bpm_info = None
    if bgm_path and bgm_path.is_file():
        bg_s, bg_sr = _read_mono_wav(bgm_path, target_sr=24000)
        bpm_info = estimate_bpm(bg_s, bg_sr)
    else:
        fl_s, fl_sr = _read_mono_wav(full_wav, target_sr=24000)
        bpm_info = estimate_bpm(fl_s, fl_sr)

    sfx_events: list[dict[str, Any]] = []
    if sfx_path and sfx_path.is_file():
        sx_s, sx_sr = _read_mono_wav(sfx_path, target_sr=24000)
        sfx_events = detect_sfx_events(
            sx_s, sx_sr,
            sfx_wav_path=sfx_path,
            slice_dir=out_dir / "sfx_slices",
            threshold_dbfs=float(args.sfx_threshold_db),
        )
    else:
        # High-pass > 2.5 kHz transient audit on full mix to quantify tactile ASMR/foley cadence
        hp_wav = out_dir / "full_hp2500.wav"
        _run_ffmpeg([
            "-loglevel", "error", "-i", str(full_wav),
            "-af", "highpass=f=2500", "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(hp_wav),
        ])
        hp_s, hp_sr = _read_mono_wav(hp_wav, target_sr=24000)
        sfx_events = detect_sfx_events(hp_s, hp_sr, threshold_dbfs=float(args.sfx_threshold_db) + 4.0)
        hp_wav.unlink(missing_ok=True)

    transcript = None
    has_voice = bool(speaker_stats and speaker_stats["rms_dbfs"] > -36.0)
    if args.transcribe and speaker_path and speaker_path.is_file() and has_voice:
        transcript = transcribe_voice_stem(speaker_path)
    elif args.transcribe and speaker_path is None and pitch_info and pitch_info.get("voiced_ratio", 0) >= 0.25:
        transcript = transcribe_voice_stem(full_wav)
        if isinstance(transcript, dict) and transcript.get("word_count", 0) >= 12:
            has_voice = True

    has_bgm = bool(bgm_stats and bgm_stats["rms_dbfs"] > -42.0) or (
        bgm_stats is None and bool(full_stats and full_stats["rms_dbfs"] > -24.0)
    )
    has_sfx = bool(sfx_stats and sfx_stats["rms_dbfs"] > -42.0) or bool(sfx_events)

    def _diff(a: dict | None, b: dict | None, key: str = "rms_dbfs") -> float | None:
        if not a or not b or a.get(key) is None or b.get(key) is None:
            return None
        return round(float(a[key]) - float(b[key]), 2)

    voice_to_bgm_db = _diff(speaker_stats, bgm_stats)
    sfx_to_voice_db = _diff(sfx_stats, speaker_stats)
    sfx_to_bgm_db = _diff(sfx_stats, bgm_stats)

    if has_voice and has_bgm:
        audio_archetype = "voice_plus_music_and_sfx" if has_sfx else "voice_plus_music"
    elif has_voice and not has_bgm:
        audio_archetype = "voice_plus_sfx_no_music" if has_sfx else "voice_only_raw"
    elif not has_voice and has_bgm:
        audio_archetype = "music_plus_foley_asmr" if has_sfx else "music_only"
    else:
        audio_archetype = "ambient_or_foley_only"

    sfx_per_10s = round(len(sfx_events) * 10.0 / max(analyze_dur, 1.0), 2)
    recipe = {
        "audio_archetype": audio_archetype,
        "has_voice": has_voice,
        "has_music": has_bgm,
        "has_sfx": has_sfx,
        "target_wpm": transcript.get("wpm") if isinstance(transcript, dict) else None,
        "speaker_register": pitch_info.get("register_hint") if pitch_info else None,
        "speaker_median_f0_hz": pitch_info.get("median_f0_hz") if pitch_info else None,
        "target_bgm_bpm": bpm_info.get("bpm") if bpm_info else None,
        "recommended_bgm_below_voice_db": (
            round(max(8.0, min(26.0, voice_to_bgm_db)), 1)
            if (has_voice and has_bgm and voice_to_bgm_db is not None and voice_to_bgm_db > 0)
            else None
        ),
        "recommended_sfx_below_voice_db": (
            round(max(2.0, min(18.0, -sfx_to_voice_db)), 1)
            if (has_voice and has_sfx and sfx_to_voice_db is not None)
            else None
        ),
        "sfx_events_per_10s": sfx_per_10s,
        "dominant_sfx_characters": sorted({e["character"] for e in sfx_events}),
    }

    report = {
        "source_video": str(video),
        "total_duration_s": round(total_dur, 2),
        "analyzed_duration_s": round(analyze_dur, 2),
        "seed_audio_separation": {
            "model": sep_info.get("model"),
            "duration_ms": sep_info.get("duration_ms"),
            "estimated_usd": sep_info.get("estimated_usd"),
            "stems": stems,
        },
        "full_mix": full_stats,
        "stems": {
            "speaker": speaker_stats,
            "sfx": sfx_stats,
            "bgm": bgm_stats,
        },
        "ratios_db": {
            "voice_to_bgm_db": voice_to_bgm_db,
            "sfx_to_voice_db": sfx_to_voice_db,
            "sfx_to_bgm_db": sfx_to_bgm_db,
        },
        "pitch": pitch_info,
        "tempo": bpm_info,
        "transcript": transcript,
        "sfx_events": sfx_events,
        "director_recipe": recipe,
    }
    dna_path = out_dir / "audio_dna.json"
    dna_path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"audio_dna": str(dna_path), "director_recipe": recipe, "sfx_events": len(sfx_events),
                      "estimated_usd": sep_info.get("estimated_usd", 0.0)}, indent=2))
    return 0


V2A_MIN_SEGMENT_S = 4.0


def normalize_v2a_segments(
    segments: list[tuple[float, float, str]],
    total_duration_s: float,
    *,
    min_segment_s: float = V2A_MIN_SEGMENT_S,
) -> list[tuple[float, float, str]]:
    """Validate and merge cue segments shorter than `min_segment_s` into neighbours before V2A upload."""
    dur = max(0.0, float(total_duration_s))
    cleaned: list[list[Any]] = []
    for raw_s, raw_e, raw_p in segments:
        s = max(0.0, min(dur, float(raw_s)))
        e = max(s, min(dur, float(raw_e)))
        if e <= s + 1e-4:
            continue
        cleaned.append([s, e, str(raw_p or "").strip()])
    if not cleaned:
        return []
    cleaned.sort(key=lambda seg: (seg[0], seg[1]))

    def _join_prompts(a: str, b: str) -> str:
        if not a:
            return b
        if not b or b == a:
            return a
        return f"{a}; {b}"

    while len(cleaned) > 1:
        short_idx = next((i for i, seg in enumerate(cleaned) if (seg[1] - seg[0]) < min_segment_s - 1e-6), None)
        if short_idx is None:
            break
        s, e, prompt = cleaned.pop(short_idx)
        # Merge into the shorter adjacent neighbour (preferring previous when tied) to keep chunk sizes balanced.
        if short_idx == 0:
            target = 0
        elif short_idx >= len(cleaned):
            target = len(cleaned) - 1
        else:
            prev_len = cleaned[short_idx - 1][1] - cleaned[short_idx - 1][0]
            next_len = cleaned[short_idx][1] - cleaned[short_idx][0]
            target = (short_idx - 1) if prev_len <= next_len else short_idx
        if target < short_idx:
            cleaned[target][0] = min(cleaned[target][0], s)
            cleaned[target][1] = max(cleaned[target][1], e)
            cleaned[target][2] = _join_prompts(cleaned[target][2], prompt)
        else:
            cleaned[target][0] = min(s, cleaned[target][0])
            cleaned[target][1] = max(e, cleaned[target][1])
            cleaned[target][2] = _join_prompts(prompt, cleaned[target][2])
    return [(round(s, 3), round(e, 3), p) for s, e, p in cleaned]


def cmd_v2a_sfx(args: argparse.Namespace) -> int:
    """Generate frame-synchronized SFX-only stereo WAV on a rendered video via Seed Audio 1.5."""
    video = Path(args.video).resolve()
    out_wav = Path(args.out).resolve()
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    if not video.is_file():
        raise FileNotFoundError(f"Video not found: {video}")

    dur = _probe_duration(video)
    chunk_s = float(args.chunk_s)
    overlap_s = 0.5
    oc_base, oc_headers = openclips_api._auth()
    oc_ws = openclips_api.discover_workspace(oc_headers, oc_base)

    # Optional per-chunk cue schedule JSON: [{"start_s": 0, "end_s": 25, "prompt": "..."}]
    cues: list[dict[str, Any]] = []
    if args.cues_json:
        cues = json.loads(Path(args.cues_json).read_text())

    with tempfile.TemporaryDirectory(prefix="seed_v2a_") as td:
        tmp = Path(td)
        if dur <= chunk_s + 4.0 and not cues:
            segments = [(0.0, dur, args.prompt)]
        elif cues:
            raw_segments = [(float(c["start_s"]), min(dur, float(c["end_s"])), str(c.get("prompt") or args.prompt)) for c in cues]
            segments = normalize_v2a_segments(raw_segments, dur, min_segment_s=V2A_MIN_SEGMENT_S)
        else:
            segments = []
            t = 0.0
            while t < dur - 0.5:
                end = min(dur, t + chunk_s)
                if dur - end < V2A_MIN_SEGMENT_S:
                    end = dur
                segments.append((t, end, args.prompt))
                t = end
            segments = normalize_v2a_segments(segments, dur, min_segment_s=V2A_MIN_SEGMENT_S)

        chunk_wavs: list[tuple[float, float, Path]] = []
        total_usd = 0.0
        total_ms = 0
        for idx, (s, e, seg_prompt) in enumerate(segments):
            seg_len = max(1.0, e - s)
            proxy_mp4 = tmp / f"chunk_{idx:02d}.mp4"
            _run_ffmpeg([
                "-loglevel", "error",
                "-ss", f"{s:.3f}", "-t", f"{seg_len:.3f}",
                "-i", str(video),
                "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "26",
                "-vf", "scale='min(720,iw)':-2",
                str(proxy_mp4),
            ])
            https_url = openclips_api.upload_reference(
                oc_base, oc_headers, oc_ws,
                proxy_mp4.read_bytes(), "video/mp4", proxy_mp4.name,
            )
            raw_wav = tmp / f"chunk_{idx:02d}_raw.wav"
            meta = byteplus.seed_audio_v2a(https_url, raw_wav, prompt=seg_prompt)
            total_usd += float(meta.get("estimated_usd") or 0.0)
            total_ms += int(meta.get("duration_ms") or 0)
            # Conform chunk cleanly to exact segment length @ 48 kHz stereo
            norm_wav = tmp / f"chunk_{idx:02d}_48k.wav"
            _run_ffmpeg([
                "-loglevel", "error", "-i", str(raw_wav),
                "-af", f"apad,atrim=0:{seg_len:.4f},afade=t=in:st=0:d=0.02,afade=t=out:st={max(0.0, seg_len - 0.04):.4f}:d=0.04",
                "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
                str(norm_wav),
            ])
            chunk_wavs.append((s, e, norm_wav))

        if len(chunk_wavs) == 1 and abs(chunk_wavs[0][0]) < 1e-3:
            _run_ffmpeg([
                "-loglevel", "error", "-i", str(chunk_wavs[0][2]),
                "-af", f"apad,atrim=0:{dur:.4f}",
                "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
                str(out_wav),
            ])
        else:
            # Place each chunk at its exact timeline start offset on a silent bed of length `dur`
            inputs = ["-f", "lavfi", "-t", f"{dur:.4f}", "-i", f"anullsrc=r={SR}:cl=stereo"]
            filt = []
            mix_labels = ["[0:a]"]
            for i, (s, _e, wpath) in enumerate(chunk_wavs, 1):
                inputs += ["-i", str(wpath)]
                delay_ms = int(round(s * 1000.0))
                filt.append(f"[{i}:a]adelay={delay_ms}|{delay_ms}[c{i}]")
                mix_labels.append(f"[c{i}]")
            filt.append(
                f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0,"
                f"atrim=0:{dur:.4f}[out]"
            )
            _run_ffmpeg([
                "-loglevel", "error", *inputs,
                "-filter_complex", ";".join(filt),
                "-map", "[out]", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
                str(out_wav),
            ])

    stats = measure_ebu_loudness(out_wav)
    print(json.dumps({
        "sfx_wav": str(out_wav),
        "chunks": len(chunk_wavs),
        "video_duration_s": round(dur, 2),
        "metered_duration_ms": total_ms,
        "estimated_usd": round(total_usd, 4),
        "loudness": stats,
    }, indent=2))
    return 0


def cmd_gen_sfx(args: argparse.Namespace) -> int:
    """Generate a single targeted SFX clip via Seed Audio 1.5 (optionally styled by `--ref-audio`)."""
    out_wav = Path(args.out).resolve()
    ref_audio = Path(args.ref_audio).resolve() if args.ref_audio else None
    meta = byteplus.seed_audio_text(args.prompt, out_wav, ref_audio_path=ref_audio)
    # Standardize to 48 kHz stereo WAV and optional trim
    if args.max_s and args.max_s > 0:
        tmp = out_wav.with_suffix(".tmp.wav")
        _run_ffmpeg([
            "-loglevel", "error", "-i", str(out_wav),
            "-af", f"atrim=0:{float(args.max_s):.3f},afade=t=out:st={max(0.0, float(args.max_s) - 0.05):.3f}:d=0.05",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", str(tmp),
        ])
        tmp.replace(out_wav)
    print(json.dumps(meta, indent=2))
    return 0


def cmd_layer_mix(args: argparse.Namespace) -> int:
    """Layer a Seed Audio 1.5 SFX WAV (+ optional extra timed hits) onto a base mix and normalize."""
    base = Path(args.base).resolve()
    sfx = Path(args.sfx).resolve()
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    dur = _probe_duration(base)
    sfx_gain_db = float(args.sfx_gain_db)
    hp_hz = float(args.highpass_hz)
    target_lufs = float(args.target_lufs)

    # Extra explicit hits JSON: [{"file": "...", "at_s": 20.1, "gain_db": -2.0, "max_s": 1.2}]
    hits: list[dict[str, Any]] = []
    if args.hits_json:
        hits = json.loads(Path(args.hits_json).read_text())

    inputs = ["-i", str(base), "-i", str(sfx)]
    filt = [
        f"[0:a]aresample={SR},aformat=channel_layouts=stereo,atrim=0:{dur:.4f}[base]",
        f"[1:a]aresample={SR},aformat=channel_layouts=stereo,highpass=f={hp_hz:.1f},volume={sfx_gain_db:+.2f}dB,apad,atrim=0:{dur:.4f}[sfx0]",
    ]
    mix_labels = ["[base]", "[sfx0]"]

    next_idx = 2
    for hit in hits:
        hpath = Path(hit["file"]).resolve()
        if not hpath.is_file():
            continue
        inputs += ["-i", str(hpath)]
        delay_ms = max(0, int(round(float(hit.get("at_s", 0.0)) * 1000.0)))
        gain_db = float(hit.get("gain_db", 0.0))
        max_s = hit.get("max_s")
        chain = [f"aresample={SR}", "aformat=channel_layouts=stereo", f"highpass=f={hp_hz:.1f}"]
        if max_s is not None and float(max_s) > 0:
            ms_f = float(max_s)
            chain.append(f"atrim=0:{ms_f:.4f}")
            chain.append(f"afade=t=out:st={max(0.0, ms_f - 0.04):.4f}:d=0.04")
        chain.append(f"volume={gain_db:+.2f}dB")
        chain.append(f"adelay={delay_ms}|{delay_ms}")
        filt.append(f"[{next_idx}:a]{','.join(chain)}[h{next_idx}]")
        mix_labels.append(f"[h{next_idx}]")
        next_idx += 1

    if args.duck_by_voice:
        voice = Path(args.duck_by_voice).resolve()
        inputs += ["-i", str(voice)]
        v_idx = next_idx
        # Combine SFX tracks first, then gently sidechain-duck SFX by -3 dB under speech peaks
        sfx_only = mix_labels[1:]
        if len(sfx_only) == 1:
            filt.append(f"{sfx_only[0]}anull[sfxbus]")
        else:
            filt.append(f"{''.join(sfx_only)}amix=inputs={len(sfx_only)}:duration=longest:normalize=0,atrim=0:{dur:.4f}[sfxbus]")
        filt.append(f"[{v_idx}:a]aresample={SR},aformat=channel_layouts=stereo,apad,atrim=0:{dur:.4f}[vside]")
        filt.append("[sfxbus][vside]sidechaincompress=threshold=0.04:ratio=2.2:attack=15:release=140:makeup=1[sfxduck]")
        filt.append(f"[base][sfxduck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.89[pre]")
    else:
        filt.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0,"
            f"alimiter=limit=0.89[pre]"
        )

    # Single-pass loudnorm measurement -> two-pass linear loudnorm for exact LUFS & natural dynamics
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        pre_wav = Path(tmp.name)
    try:
        _run_ffmpeg([
            "-loglevel", "error", *inputs,
            "-filter_complex", ";".join(filt),
            "-map", "[pre]", "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
            str(pre_wav),
        ])
        res = subprocess.run(
            [
                "ffmpeg", "-nostdin", "-hide_banner", "-i", str(pre_wav),
                "-af", f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11:print_format=json",
                "-f", "null", "-",
            ],
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
        )
        m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", res.stderr, flags=re.S)
        if m:
            st = json.loads(m[-1])
            af = (
                f"loudnorm=I={target_lufs:.1f}:TP=-1.5:LRA=11:linear=true:"
                f"measured_I={st['input_i']}:measured_TP={st['input_tp']}:"
                f"measured_LRA={st['input_lra']}:measured_thresh={st['input_thresh']}:"
                f"offset={st['target_offset']}"
            )
            _run_ffmpeg([
                "-loglevel", "error", "-i", str(pre_wav),
                "-af", af, "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le",
                str(out),
            ])
        else:
            pre_wav.replace(out)
    finally:
        pre_wav.unlink(missing_ok=True)

    final_stats = measure_ebu_loudness(out)
    print(json.dumps({"out_wav": str(out), "duration_s": round(dur, 2), "loudness": final_stats}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Universal Audio DNA Analyzer & Seed Audio 1.5 SFX Layering")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_an = sub.add_parser("analyze", help="Separate reference stems & measure full Audio DNA")
    p_an.add_argument("--video", required=True)
    p_an.add_argument("--out-dir", required=True)
    p_an.add_argument("--start-s", type=float, default=0.0)
    p_an.add_argument("--max-s", type=float, default=45.0)
    p_an.add_argument("--sfx-threshold-db", type=float, default=-30.0)
    p_an.add_argument("--transcribe", action="store_true")
    p_an.add_argument("--skip-separate", action="store_true")
    p_an.add_argument("--force", action="store_true")
    p_an.set_defaults(func=cmd_analyze)

    p_v2a = sub.add_parser("v2a-sfx", help="Generate frame-synchronized SFX WAV on a rendered video")
    p_v2a.add_argument("--video", required=True)
    p_v2a.add_argument("--out", required=True)
    p_v2a.add_argument("--prompt", required=True)
    p_v2a.add_argument("--chunk-s", type=float, default=24.0)
    p_v2a.add_argument("--cues-json", default="")
    p_v2a.set_defaults(func=cmd_v2a_sfx)

    p_gen = sub.add_parser("gen-sfx", help="Generate a targeted SFX clip via Seed Audio 1.5")
    p_gen.add_argument("--prompt", required=True)
    p_gen.add_argument("--out", required=True)
    p_gen.add_argument("--ref-audio", default="")
    p_gen.add_argument("--max-s", type=float, default=0.0)
    p_gen.set_defaults(func=cmd_gen_sfx)

    p_mix = sub.add_parser("layer-mix", help="Layer Seed Audio 1.5 SFX onto base mix & loudnorm")
    p_mix.add_argument("--base", required=True)
    p_mix.add_argument("--sfx", required=True)
    p_mix.add_argument("--out", required=True)
    p_mix.add_argument("--sfx-gain-db", type=float, default=-4.0)
    p_mix.add_argument("--highpass-hz", type=float, default=45.0)
    p_mix.add_argument("--duck-by-voice", default="")
    p_mix.add_argument("--hits-json", default="")
    p_mix.add_argument("--target-lufs", type=float, default=-14.0)
    p_mix.set_defaults(func=cmd_layer_mix)

    ns = ap.parse_args(argv)
    return int(ns.func(ns))


if __name__ == "__main__":
    raise SystemExit(main())
