"""How a voice sounds, measured from a recording, and whether two recordings sound like one speaker.

`hear` reads the voiced moments of a sound: how high the voice is, how bright, and how quiet its pauses
are. `compare` sets two of them side by side. Nobody speaks on one note, so the limit is one semitone
beyond what the same voice does by itself in as much speech.

Measured on 29 December 2026. Each recording was cut in half, and the two halves have to pass as one voice.

| Recordings | Taken for two people | With a flat limit of one semitone |
|---|---|---|
| 269 takes of voice, video and presenter models | 3 | 93 |
| 187 people who read a sentence or two aloud, in 17 languages | 8 | 80 |
| 44 more takes that were not used to set the limits | 0 | 14 |

Two different voices of the same sex were told apart in 94 of 100 pairs, and two readers of one language in
90 of 100. What it misses: two voices that are close to each other, a gap of less than about two semitones,
and a room that changes while the voice stays the same."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from adapters import audio

HZ = 16_000
FRAME, STEP = 800, 160       # a look of 50 ms, a hundred times a second
STEPS_S = HZ // STEP
LOWEST, HIGHEST = 70.0, 400.0   # how low and how high a person speaks, in Hz
VOICED = 0.6                 # how much a moment repeats itself: a vowel does, a hiss and a room do not
UNDER_LOUD_DB = 20.0         # quieter than this below the loud moments, it is a pause
LEAST_S = 1.5                # voiced seconds under which nothing is said of a voice: about four seconds of talk
PHRASE = 50                  # voiced steps that count as one piece, to see how much the voice moves by itself
SEMITONE, MOVES = 1.0, 1.75   # the limit of the pitch: this many semitones, and this many times its own movement
TONE_ALWAYS, TONE_SHORT = 1.0, 2.0   # the limit of the tone, squared: what any voice may differ, and more in little speech
ROOM_HEARD_DB, ROOM_APART_DB = 45.0, 12.0   # pauses nearer than this to the voice are heard, and so far apart they differ. That is
#                                           said and never judged: in 37 of the 269 takes the two halves were as far apart

_SIZE = 2048
_EDGES = (100, 200, 300, 400, 510, 630, 770, 920, 1080, 1270, 1480, 1720, 2000, 2320, 2700, 3150, 3700, 4400, 5300, 6400, 7700)
_BANDS = len(_EDGES) - 1
_WINDOW = np.hanning(FRAME)
_LAG = np.fft.irfft(np.abs(np.fft.rfft(_WINDOW, _SIZE)) ** 2, _SIZE)[:FRAME // 2 + 1]
_TAPER = _LAG / _LAG[0]      # the window itself makes a long lag look weak
_SHAPE = np.array([[np.cos(np.pi * k * (n + 0.5) / _BANDS) for n in range(_BANDS)] for k in range(1, 13)]) * np.sqrt(2 / _BANDS)


def _read(path: Path) -> np.ndarray:
    raw = audio._run_ffmpeg(["-v", "error", "-i", str(path), "-vn", "-f", "f32le", "-ac", "1", "-ar", str(HZ), "-"], binary=True).stdout or b""
    return np.frombuffer(raw, dtype=np.float32).astype(np.float64)


def _steps(heard: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """For each step of a sound: its level in dB, its pitch in Hz, how much it repeats itself, and its bands."""
    looks = np.lib.stride_tricks.sliding_window_view(heard, FRAME)[::STEP]
    low, high = int(HZ / HIGHEST), int(HZ / LOWEST)
    freq = np.fft.rfftfreq(_SIZE, 1 / HZ)
    level, pitch, sure, bands = [], [], [], []
    for at in range(0, len(looks), 4000):   # in parts, so that a long film does not fill the memory
        part = looks[at:at + 4000]
        part = part - part.mean(axis=1, keepdims=True)
        power = np.abs(np.fft.rfft(part * _WINDOW, _SIZE, axis=1)) ** 2
        same = np.fft.irfft(power, _SIZE, axis=1)[:, :high + 2]
        same = same / (same[:, :1] + 1e-12) / _TAPER[:high + 2]
        lags = same[:, low:high + 2]
        # The first peak that is nearly as high as the highest: a later one is the same note an octave down.
        peaks = (lags[:, 1:-1] >= lags[:, :-2]) & (lags[:, 1:-1] >= lags[:, 2:]) & (lags[:, 1:-1] >= 0.88 * lags.max(axis=1, keepdims=True))
        found, first, row = peaks.any(axis=1), peaks.argmax(axis=1) + 1, np.arange(len(lags))
        before, top, after = lags[row, first - 1], lags[row, first], lags[row, first + 1]
        between = np.clip((before - after) / (2 * (before - 2 * top + after) - 1e-12), -1, 1)
        level.append(10 * np.log10((part ** 2).mean(axis=1) + 1e-12))
        pitch.append(HZ / (low + first + between))
        sure.append(np.where(found, top, 0.0))
        bands.append(np.stack([power[:, (freq >= a) & (freq < b)].sum(axis=1) for a, b in zip(_EDGES, _EDGES[1:])], axis=1))
    return np.concatenate(level), np.concatenate(pitch), np.concatenate(sure), np.concatenate(bands)


def track(path: Path) -> dict | None:
    """Every step of a sound, so that `hear` can be asked about several spans of one file. None without sound."""
    try:
        heard = _read(Path(path))
    except (OSError, RuntimeError):   # a silent clip, a file that is no sound, or a computer without the decoder
        return None
    if len(heard) < FRAME:
        return None
    level, pitch, sure, bands = _steps(heard)
    voiced = (sure >= VOICED) & (level >= np.percentile(level, 95) - UNDER_LOUD_DB) & (level > -65.0)
    return {"seconds": round(len(heard) / HZ, 3), "level": level, "pitch": pitch, "bands": bands, "voiced": voiced}


def hear(sound: dict | None, spans: list[tuple[float, float]] | None = None) -> dict | None:
    """What one speaker sounds like in some spans of a track, or in all of it. None when nobody can be measured."""
    if sound is None:
        return None
    inside = np.ones(len(sound["level"]), dtype=bool)
    if spans is not None:
        inside[:] = False
        for start, end in spans:
            inside[max(0, int(start * STEPS_S)):max(0, int(end * STEPS_S))] = True
    at = np.flatnonzero(inside & sound["voiced"])
    if len(at) < LEAST_S * STEPS_S:
        return None
    notes, bands = 12 * np.log2(sound["pitch"][at] / 100.0), sound["bands"][at]
    pieces = np.array_split(np.arange(len(at)), max(3, len(at) // PHRASE))
    level = sound["level"][inside]
    middle = np.sqrt(np.array(_EDGES[1:], dtype=float) * np.array(_EDGES[:-1], dtype=float))
    return {
        "voiced_s": round(len(at) / STEPS_S, 2), "from_s": round(at[0] / STEPS_S, 2), "to_s": round(at[-1] / STEPS_S, 2),
        "pitch_hz": round(100.0 * 2 ** (float(np.median(notes)) / 12), 1),
        "moves": 1.25 * float(np.std([np.median(notes[piece]) for piece in pieces], ddof=1)) / len(pieces) ** 0.5,
        "spread": float(np.subtract(*np.percentile(notes, [90, 10]))),
        "bright_hz": round(float((middle * bands.mean(axis=0)).sum() / bands.mean(axis=0).sum())),
        "pauses_db": round(float(np.median(sound["level"][at]) - np.percentile(level, 8)), 1),   # how far below the voice
        "notes": notes, "tone": 10 * np.log10(bands + 1e-9) @ _SHAPE.T,
    }


def begins(sound: dict | None, span: tuple[float, float]) -> float | None:
    """The second at which somebody starts to speak in a span of a track, or None when nobody does."""
    if sound is None:
        return None
    first = max(0, int(span[0] * STEPS_S))
    spoken = np.flatnonzero(sound["voiced"][first:max(first, int(span[1] * STEPS_S))])
    return round((first + int(spoken[0])) / STEPS_S, 2) if len(spoken) >= PHRASE else None


def _apart(a: np.ndarray, b: np.ndarray) -> float:
    """How far apart the tone of two voices is, counted in how much a voice changes from sound to sound."""
    inner = (np.cov(a.T) * len(a) + np.cov(b.T) * len(b)) / (len(a) + len(b))
    inner = 0.8 * inner + 0.2 * np.diag(np.diag(inner)) + 1e-6 * np.eye(len(inner))
    gap = a.mean(axis=0) - b.mean(axis=0)
    return float(np.sqrt(gap @ np.linalg.solve(inner, gap)))


def compare(a: dict | None, b: dict | None) -> dict | None:
    """How `b` sounds beside `a`: `semitones` higher (or lower, below zero), `tone` (above 1 the sound is clearly another
    one), and whether that is more than one speaker does by themselves (`differs`). None when one holds too little speech."""
    if a is None or b is None:
        return None
    semitones = 12 * float(np.log2(b["pitch_hz"] / a["pitch_hz"]))
    limit = SEMITONE + MOVES * float(np.hypot(a["moves"], b["moves"]))
    tone = _apart(a["tone"], b["tone"]) / float(np.sqrt(TONE_ALWAYS + TONE_SHORT * (1 / a["voiced_s"] + 1 / b["voiced_s"])))
    return {"semitones": round(semitones, 1), "limit": round(limit, 1), "tone": round(tone, 2),
            "higher": abs(semitones) > limit, "other_tone": tone > 1.0, "differs": abs(semitones) > limit or tone > 1.0}


def said(a: dict, b: dict, found: dict) -> str:
    """The difference in plain words: how `b` sounds beside `a`."""
    words, size = [], abs(found["semitones"])
    if found["higher"] or size >= SEMITONE:
        words.append(f"{size:.1f} semitones {'higher' if found['semitones'] > 0 else 'lower'} ({a['pitch_hz']:.0f} and {b['pitch_hz']:.0f} Hz)")
    bright = b["bright_hz"] / max(1, a["bright_hz"])
    if bright > 1.2 or bright < 1 / 1.2:
        words.append("brighter" if bright > 1 else "duller")
    near, far = sorted((a["pauses_db"], b["pauses_db"]))
    if near < ROOM_HEARD_DB and far - near > ROOM_APART_DB:
        words.append("drier" if b["pauses_db"] > a["pauses_db"] else "more echoing")
    if not words:
        words.append("clearly of another tone")
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def speech(sound: dict | None) -> str | None:
    """Why a recording cannot stand for a voice, or None when somebody speaks in it long enough."""
    heard = hear(sound)
    if heard is None:
        return "nobody can be heard speaking in it for long enough"
    if heard["spread"] < 1.0:   # a tone, a hum or an alarm stays on its note, and speech never does
        return "it holds one steady note and no speech"
    return None
