"""Put the start of a word where the sound has it. A transcript often sets the first word after a pause into the silence
before it, a fifth of a second early or more, and now and then too late. The level of the sound says which."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

STEP = 100             # how many times a second the level is read
EARLIEST, LATEST = 0.5, 0.5   # how far a start may be moved back and forth, in seconds
CLEAR = 14.0           # speech stands at least this many decibels over the pauses, or nothing is moved
LISTENS_S = 120        # how much of a sound is looked at for a voice, in seconds
SYLLABLES, BREATHS = 0.09, 0.45   # how much of its loudness comes and goes as syllables do, and how much of the time it is soft
LASTS = 4              # steps for which the level has to stay up: a click is no word


def levels(sound: Path) -> np.ndarray:
    """The level of a sound in decibels, `STEP` times a second."""
    with wave.open(str(sound)) as told:
        heard, hz = np.frombuffer(told.readframes(told.getnframes()), np.int16).astype(np.float32) / 32768, told.getframerate()
    size = hz // STEP
    whole = len(heard) // size
    return 20 * np.log10(np.sqrt((heard[:whole * size].reshape(whole, size) ** 2).mean(axis=1)) + 1e-5)


def only_music(sound: Path) -> bool:
    """Whether nobody seems to speak in a sound. A voice gets louder and softer with its syllables, three to eight times a
    second, and it stops for breath. Music and noise hardly do. Tried on 25 December 2026 on 36 sounds of ours, and tuned on
    the same ones: 13 of 16 with music alone were found, and none of the 20 with speech was taken for one."""
    with wave.open(str(sound)) as told:
        hz = told.getframerate()
        heard = np.frombuffer(told.readframes(min(told.getnframes(), LISTENS_S * hz)), np.int16).astype(np.float32) / 32768
    size, step = round(0.025 * hz), hz // STEP
    if len(heard) < 3 * hz + size:
        return False
    frames = np.lib.stride_tricks.sliding_window_view(heard, size)[::step]
    pitch = np.fft.rfftfreq(512, 1 / hz)
    voice = (pitch > 250) & (pitch < 3500)
    loud = np.concatenate([np.sqrt((np.abs(np.fft.rfft(frames[at:at + 2000] * np.hanning(size), 512, axis=1))[:, voice] ** 2 + 1e-9).sum(axis=1))
                           for at in range(0, len(frames), 2000)])
    often = np.fft.rfftfreq(3 * STEP, 1 / STEP)
    beats, still = [], []
    for at in range(0, len(loud) - 3 * STEP + 1, STEP):
        part = loud[at:at + 3 * STEP] / (loud[at:at + 3 * STEP].mean() + 1e-9)
        power = np.abs(np.fft.rfft((part - part.mean()) * np.hanning(3 * STEP))) ** 2
        beats.append(float(power[(often >= 2.5) & (often <= 8)].sum()) * 4 / (3 * STEP) ** 2)
        still.append(float((part < 0.5).mean()))
    return bool(np.percentile(beats, 75) < SYLLABLES and np.percentile(still, 75) < BREATHS)


def on_sound(words: list[dict], level: np.ndarray) -> list[dict]:
    """The words with the start of each one that follows a pause moved to where its sound begins. Where the pause cannot be
    told from the speech, as in loud music, nothing is moved."""
    if len(level) < STEP or not words:
        return words
    out = [dict(w) for w in words]
    for n, word in enumerate(out):
        if n:   # the word before may have been moved past it
            word["start"] = max(word["start"], round(out[n - 1]["start"] + 0.06, 3))
        at, last = round(word["start"] * STEP), round(out[n - 1]["end"] * STEP) if n else 0
        around = level[max(0, at - 3 * STEP):at + 3 * STEP]
        low, high = (np.percentile(around, 5), np.percentile(around, 80)) if len(around) >= STEP else (0.0, 0.0)
        if high - low >= CLEAR:
            loud = level > max(high - 26, low + 0.42 * (high - low))
            if not loud[at:at + LASTS].any():   # it starts in silence: forward to the sound, also when the whole word was set too early
                found = next((k for k in range(at, min(len(level) - LASTS, at + round(LATEST * STEP))) if loud[k:k + LASTS].all()), None)
                if found is not None and found > at + 1:
                    word["start"] = round(found / STEP, 3)
            elif at - last > 0.12 * STEP:   # sound goes on before it that no word has: back to where that sound begins
                k = at
                while k > max(last, at - round(EARLIEST * STEP)) and loud[k - 1]:
                    k -= 1
                if k > last and not loud[max(last, k - 5):k].any() and at - k > 0.2 * STEP:   # less than that is the end of the word before
                    word["start"] = round(k / STEP, 3)
        word["end"] = round(max(word["end"], word["start"] + 0.06), 3)
    return out
