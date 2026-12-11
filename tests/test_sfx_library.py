"""Offline tests for `tools/sfx_library.py` ()."""
from __future__ import annotations

import json
import math
import wave
from pathlib import Path

import numpy as np

import tools.sfx_library as sfx_lib
from core import data, timeline


def _write_test_wav(path: Path, freq: float = 440.0, dur_s: float = 0.5, amp: float = 0.4) -> None:
    n = int(sfx_lib.SR * dur_s)
    t = np.arange(n, dtype=np.float64) / sfx_lib.SR
    sig = amp * np.sin(2.0 * math.pi * freq * t)
    # Pad with silence on both ends to exercise silence trimming
    pad = np.zeros(int(sfx_lib.SR * 0.25), dtype=np.float64)
    full = np.concatenate([pad, sig, pad])
    pcm = np.clip(np.round(full * 32767.0), -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sfx_lib.SR)
        wf.writeframes(pcm.tobytes())


def test_normalize_kit_sfx_trims_and_levels(tmp_path: Path):
    raw = tmp_path / "raw.wav"
    out = tmp_path / "out.wav"
    _write_test_wav(raw, freq=520.0, dur_s=0.4, amp=0.5)

    stats = sfx_lib.normalize_kit_sfx(raw, out, max_s=1.0)
    assert out.is_file()
    assert 0.35 <= stats["duration_s"] <= 0.55
    assert -22.5 <= stats["rms_dbfs"] <= -18.0
    assert stats["peak_lin"] <= sfx_lib.MAX_PEAK + 0.01

    with wave.open(str(out), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getframerate() == sfx_lib.SR
        assert wf.getsampwidth() == 2


def test_core_story_sfx_present_and_resolvable_in_kit():
    available = set(data.sounds())
    for entry in sfx_lib.CORE_STORY_SFX:
        stem = entry["name"]
        assert stem in available, f"Missing permanent Seed Audio 1.5 SFX in kit/sounds/: {stem}"
        resolved = timeline.resolve_kit_sound(stem)
        assert resolved is not None and resolved[0] == stem
        assert resolved[1].is_file()

    assert sfx_lib.CATALOG_PATH.is_file()
    cat = json.loads(sfx_lib.CATALOG_PATH.read_text())
    assert cat["count"] == len(available)
    names = {item["name"] for item in cat["sounds"]}
    assert names == available


def test_build_audition_reel(tmp_path: Path):
    out = tmp_path / "audition.wav"
    info = sfx_lib.build_audition_reel(["whip-1", "pop-1", "sparkle-1"], out, gap_s=0.2)
    assert out.is_file()
    assert len(info["items"]) == 3
    assert info["total_s"] > 0.8
