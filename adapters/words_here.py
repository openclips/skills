"""The words of a sound with their times, made on this computer by an open model (Whisper small, through faster-whisper). It
gives the same as the paid transcript: `text`, `language` and `words`, each with its `start` and `end`.

Measured on 26 December 2026 on 13 clips of ours in English, Spanish and German, beside the paid transcript of the same sound:
0 to 13 of 100 words differ, 5 on average, nearly all of them names and the way in which a number is written, and two prices of about 60 were wrong. Against the times
that were known for eight of them, nine words of ten start within 0.17 s, as they do in the paid one."""
from __future__ import annotations

import functools
import io
import os
import tempfile
import wave
from pathlib import Path

import numpy as np

from adapters import audio, engines, given

SET = "words"              # its name in `kit/models/engines.yaml`
HZ = 16000
LATE_S = 0.07              # the model hears each word begin this much before it does
MOST_THREADS = 8
# Of 100 words, how many this transcript gets wrong: 15 sentences of FLEURS, read by different people, for each language, on 26 December 2026
WRONG = {"es": 4, "en": 6, "pt": 7, "de": 8, "fr": 10, "it": 11, "ru": 11, "tr": 15, "nl": 18, "pl": 19, "sv": 22, "uk": 23, "sr": 28, "el": 30, "ro": 30, "hr": 33, "cs": 36}
FEW = 12                   # so many are few enough to read once and put right
NEAR = {"bs": "hr", "gl": "es", "nn": "no"}   # a language that was not tried, and the one it is heard like
NAMES = dict(zip("af az be bg bn bs ca cs cy da de el en es et eu fa fi fo fr gl ha haw hi hr ht hu id is it ja jw kk ko la lb ln lt lv mg mi mk ms mt nl nn no oc pl pt ro ru sk sl sn so sq sr su sv sw tg tk tl tr tt uk ur uz vi yo zh ar he ta th".split(),
                 "Afrikaans Azerbaijani Belarusian Bulgarian Bengali Bosnian Catalan Czech Welsh Danish German Greek English Spanish Estonian Basque Persian Finnish Faroese French Galician Hausa Hawaiian Hindi Croatian "
                 "Haitian Hungarian Indonesian Icelandic Italian Japanese Javanese Kazakh Korean Latin Luxembourgish Lingala Lithuanian Latvian Malagasy Maori Macedonian Malay Maltese Dutch Norwegian Norwegian Occitan Polish "
                 "Portuguese Romanian Russian Slovak Slovenian Shona Somali Albanian Serbian Sundanese Swedish Swahili Tajik Turkmen Tagalog Turkish Tatar Ukrainian Urdu Uzbek Vietnamese Yoruba Chinese Arabic Hebrew Tamil Thai".split()))
SURE, MAYBE = 0.6, 0.1     # how likely a language is before it is taken without a word, and before it is named as the other one that it can be
CERTAIN = 0.95             # and how likely one in letters that cannot be drawn: an accent is often taken for one
GAP_S, VOICE_S = 1.2, 0.6  # seconds without a word that are listened to again, and how much voice there has to be in them


@functools.lru_cache(maxsize=1)
def _model(folder: Path):
    import ctranslate2
    from faster_whisper import WhisperModel

    ctranslate2.set_log_level(40)
    return WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=min(MOST_THREADS, os.cpu_count() or 4))


def _samples(sound: bytes) -> np.ndarray:
    """A sound in one channel at the rate of the model, from -1 to 1."""
    with wave.open(io.BytesIO(sound)) as told:
        if (told.getframerate(), told.getnchannels(), told.getsampwidth()) != (HZ, 1, 2):
            raise ValueError("the sound is not in one channel of 16 bits at 16 kHz")
        return np.frombuffer(told.readframes(told.getnframes()), np.int16).astype(np.float32) / 32768


def heard(sound: bytes, language: str | None, reads: frozenset[str] = frozenset()) -> dict:
    """What is said in a WAV file, as the paid transcript would answer. `language` is a code, or None to find it out, and `reads` are
    the ones whose letters can be used. When it is not certain, `unsure` names what else it can be."""
    samples = _samples(sound)
    model = _model(engines.ready(SET))
    if language and language not in model.supported_languages:
        raise given.Unusable(f"the transcript of this computer does not know the language `{language}`",
                             "Use --where service for this one. It shows its price first.", field="language")
    unsure = []
    if language is None:
        language, unsure = _spoken(model, samples, reads)
    words = _said(model, samples, language)
    with tempfile.TemporaryDirectory(prefix="openclips-words-") as held:   # a word that lasts for five seconds hides what was said in them
        kept = Path(held) / "sound.wav"
        kept.write_bytes(sound)
        words = audio.believable(words, kept)
    for begins, ends in _silent(words, samples):   # a line that is said twice is often written once, and a pause can hide what comes after it
        more = _said(model, samples[round(begins * HZ):round(ends * HZ)], language, begins, strict=True)
        words += [one for one in more if begins - 0.05 <= one["start"] and one["end"] <= ends + 0.3]
    words.sort(key=lambda one: one["start"])
    return {"text": " ".join(one["word"] for one in words), "language": language, "words": words, **({"unsure": unsure} if unsure else {})}


def _spoken(model, samples: np.ndarray, reads: frozenset[str]) -> tuple[str, list[str]]:
    """The language that is spoken, by three looks of 30 seconds, and what else it can be when that is not clear."""
    looks = [samples[at:at + 30 * HZ] for at in range(0, max(1, len(samples) - 5 * HZ), 30 * HZ)][:3]
    likely: dict[str, float] = {}
    for look in looks:
        for code, share in model.detect_language(look)[2]:
            likely[code] = likely.get(code, 0.0) + share / len(looks)
    order = sorted(likely, key=lambda code: -likely[code])
    best = order[0]
    if reads and best not in reads and likely[best] < CERTAIN:
        best = next((code for code in order if code in reads and likely[code] >= MAYBE), best)
    return best, [code for code in order if code != best and likely[code] >= MAYBE][:2] if likely[best] < SURE else []


def _said(model, samples: np.ndarray, language: str, begins: float = 0.0, strict: bool = False) -> list[dict]:
    """The words of a stretch of sound. `strict` leaves out what the model itself does not believe."""
    parts, _ = model.transcribe(samples, language=language, word_timestamps=True, beam_size=5, condition_on_previous_text=True, prompt_reset_on_temperature=0.1,   # so that a name and the way of writing stay the same in a long film
                                temperature=(0.0, 0.2, 0.4, 0.6))
    words: list[dict] = []
    for part in parts:
        if strict and (part.avg_logprob < -0.8 or part.no_speech_prob > 0.5 or part.compression_ratio > 2.4):
            continue
        for n, one in enumerate(part.words or ()):
            if n and not one.word[:1].isspace():   # a piece of the word before it, such as the ".75" of 14.75
                words[-1] = {**words[-1], "word": words[-1]["word"] + one.word.strip(), "end": _late(begins + one.end)}
            elif one.word.strip():
                words.append({"word": one.word.strip(), "start": _late(begins + one.start), "end": _late(begins + one.end)})
    return words


def _silent(words: list[dict], samples: np.ndarray) -> list[tuple[float, float]]:
    """The stretches that have a voice in them and no words: as loud as the speech around them, for more than a moment."""
    if not words or len(samples) < HZ:
        return []
    step, whole = HZ // 100, len(samples) / HZ
    level = np.sqrt((samples[:len(samples) // step * step].reshape(-1, step) ** 2).mean(axis=1) + 1e-10)
    level = np.convolve(level, np.ones(5) / 5, "same")
    speaks = np.concatenate([level[int(one["start"] * 100):int(one["end"] * 100) + 1] for one in words])
    if not len(speaks):
        return []
    usual = float(np.percentile(speaks, 50))
    edge = max(usual * 0.35, min(float(np.percentile(level, 5)) * 3, usual * 0.6))   # over the noise of the place
    ends = [0.0, *(one["end"] for one in words)]
    begins = [*(one["start"] for one in words), whole]
    return [(a, b) for a, b in zip(ends, begins) if b - a > GAP_S and float((level[int(a * 100):int(b * 100)] > edge).sum()) / 100 > VOICE_S][:20]


def weak(language: str | None) -> str:
    """What a person has to know when this transcript is not good in a language, or nothing when it is."""
    wrong, name = WRONG.get(NEAR.get(language or "", language or "")), NAMES.get(language or "", "this language")
    if wrong is None:
        return f"Nobody has tried how well this computer hears {name}. Compare every caption with the voice, or take the paid transcript."
    if wrong <= FEW:
        return ""
    return f"In {name} about {wrong} of 100 words came out wrong when it was tried on a computer. Compare every caption with the voice, or take the paid transcript."


def _late(second: float) -> float:
    return round(float(second) + LATE_S, 3)
