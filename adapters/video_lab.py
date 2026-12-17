"""Unified Multimodal Video Review & Trending Reference Deconstructor (`adapters/video_lab.py`).

Two workflows sharing one deterministic Layer-1 + native audiovisual Layer-2 engine:
1. `deconstruct_video`: Reverse-engineers any external trending/viral short-form or YouTube video
   (local MP4 or URL via `yt-dlp`) into a timestamped Hook + Beat Map + Counterfactual Virality
   Teardown (`DRIVER / SUPPORTING / INCIDENTAL / CONFOUND`) + Stays Behind + Remix Brief +
   a board-compatible `reference_blueprint.json`.
2. `review_video`: Reviews any team-made, creator, or rendered video across its full duration
   (0.0 s to end — never just the first 3 s), optionally side-by-side against a viral Reference
   video or `reference_blueprint.json`, producing a deterministic telemetry header, 7-dimension
   audit, beat-by-beat diagnosis, prioritized P0/P1/P2 fixes, and a ready-to-paste Creator Fix Sheet.

Architecture note: Pure adapter module (`adapters/`). Zero imports from `core/`. All HTTP traffic
flows through `adapters/network.py` and credentials through `adapters/env.py` so offline test
suites can mock network calls cleanly.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from adapters import audio as audio_adapter
from adapters import critic as critic_adapter
from adapters import env, network, video_engine
from adapters.providers import Refused, byteplus, elevenlabs, google as google_provider, openclips_api

DEFAULT_ANALYSIS_MODEL = critic_adapter.DEFAULT_CRITIC_MODEL
DEFAULT_THINKING = "medium"
DEFAULT_MAX_TOKENS = 16384
MAX_ANALYSIS_PROXY_SECONDS = 120.0

_WHISPER_OUTRO_HALLUCINATIONS = frozenset({
    "thanks for watching",
    "thank you for watching",
    "thanks for watching!",
    "thank you for watching!",
    "subscribe",
    "like and subscribe",
    "please subscribe",
    "bye",
    "bye.",
    "bye!",
    "you",
    "thank you",
    "thank you.",
    "music",
    "[music]",
    "(music)",
})

_URL_RE = re.compile(r"^https?://", re.I)
_SILENCE_START_RE = re.compile(r"silence_start:\s*([0-9.]+)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)")
_FREEZE_START_RE = re.compile(r"freeze_start:\s*([0-9.]+)")
_FREEZE_END_RE = re.compile(r"freeze_end:\s*([0-9.]+)")
_FREEZE_DUR_RE = re.compile(r"freeze_duration:\s*([0-9.]+)")


# ---------------------------------------------------------------------------
# Strict JSON Schemas (passed to Gemini `responseJsonSchema`)
# ---------------------------------------------------------------------------

DECONSTRUCT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "audio_check": {
            "type": "object",
            "properties": {
                "can_hear_audio": {"type": "boolean"},
                "verbatim_spoken_quotes": {"type": "array", "items": {"type": "string"}},
                "music_and_sfx": {"type": "string"},
                "voice_character": {"type": "string"},
            },
            "required": ["can_hear_audio", "verbatim_spoken_quotes", "music_and_sfx", "voice_character"],
        },
        "hook_0_3s": {
            "type": "object",
            "properties": {
                "visual_hook": {"type": "string"},
                "spoken_hook": {"type": "string"},
                "on_screen_text": {"type": "string"},
                "hook_mechanic": {"type": "string"},
                "hook_window_s": {"type": "number"},
                "scroll_stop_score": {"type": "number"},
            },
            "required": [
                "visual_hook",
                "spoken_hook",
                "on_screen_text",
                "hook_mechanic",
                "hook_window_s",
                "scroll_stop_score",
            ],
        },
        "beat_map": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "t_start": {"type": "number"},
                    "t_end": {"type": "number"},
                    "role": {"type": "string"},
                    "visual": {"type": "string"},
                    "camera_motion": {"type": "string"},
                    "text_overlay": {"type": "string"},
                    "audio_cue": {"type": "string"},
                    "why_it_retains": {"type": "string"},
                },
                "required": [
                    "t_start",
                    "t_end",
                    "role",
                    "visual",
                    "camera_motion",
                    "text_overlay",
                    "audio_cue",
                    "why_it_retains",
                ],
            },
        },
        "pacing_and_craft": {
            "type": "object",
            "properties": {
                "estimated_cuts_total": {"type": "integer"},
                "visual_change_cadence_s": {"type": "number"},
                "caption_strategy": {"type": "string"},
                "caption_style": {"type": "string"},
                "sound_design_role": {"type": "string"},
                "surface_polarity": {"type": "string", "enum": ["dark", "light", "mixed"]},
                "framing_mode": {"type": "string"},
                "music_has_drums": {"type": "boolean"},
                "end_frame_mode": {"type": "string"},
            },
            "required": [
                "estimated_cuts_total",
                "visual_change_cadence_s",
                "caption_strategy",
                "caption_style",
                "sound_design_role",
                "surface_polarity",
                "framing_mode",
                "music_has_drums",
                "end_frame_mode",
            ],
        },
        "why_it_went_viral": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "factor": {"type": "string"},
                    "tag": {"type": "string", "enum": ["DRIVER", "SUPPORTING", "INCIDENTAL", "CONFOUND"]},
                    "evidence": {"type": "string"},
                    "counterfactual_test": {"type": "string"},
                },
                "required": ["factor", "tag", "evidence", "counterfactual_test"],
            },
        },
        "stays_behind": {"type": "array", "items": {"type": "string"}},
        "steal_for_brand": {
            "type": "object",
            "properties": {
                "reusable_skeleton": {"type": "string"},
                "remix_concept": {"type": "string"},
                "hook_rewrite_0_3s": {"type": "string"},
                "shot_list": {"type": "array", "items": {"type": "string"}},
                "audio_recipe": {"type": "string"},
                "guardrail_notes": {"type": "string"},
            },
            "required": [
                "reusable_skeleton",
                "remix_concept",
                "hook_rewrite_0_3s",
                "shot_list",
                "audio_recipe",
                "guardrail_notes",
            ],
        },
    },
    "required": [
        "audio_check",
        "hook_0_3s",
        "beat_map",
        "pacing_and_craft",
        "why_it_went_viral",
        "stays_behind",
        "steal_for_brand",
    ],
}

_DIM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "number"},
        "status": {"type": "string", "enum": ["pass", "warn", "fail"]},
        "notes": {"type": "string"},
    },
    "required": ["score", "status", "notes"],
}

REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["SHIP", "FIX_AND_SHIP", "RESHOOT"]},
        "overall_score": {"type": "number"},
        "summary_one_liner": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "hook_0_3s": {
            "type": "object",
            "properties": {
                "score": {"type": "number"},
                "visual_hook": {"type": "string"},
                "audio_or_text_hook": {"type": "string"},
                "stops_scroll": {"type": "boolean"},
                "note": {"type": "string"},
            },
            "required": ["score", "visual_hook", "audio_or_text_hook", "stops_scroll", "note"],
        },
        "dimensions": {
            "type": "object",
            "properties": {
                "hook_0_3s": _DIM_SCHEMA,
                "pacing_and_cuts": _DIM_SCHEMA,
                "visual_craft_and_physics": _DIM_SCHEMA,
                "captions_and_safe_zones": _DIM_SCHEMA,
                "audio_and_speech": _DIM_SCHEMA,
                "brand_and_guardrails": _DIM_SCHEMA,
                "closing_and_cta": _DIM_SCHEMA,
            },
            "required": [
                "hook_0_3s",
                "pacing_and_cuts",
                "visual_craft_and_physics",
                "captions_and_safe_zones",
                "audio_and_speech",
                "brand_and_guardrails",
                "closing_and_cta",
            ],
        },
        "beat_by_beat_review": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "t_start": {"type": "number"},
                    "t_end": {"type": "number"},
                    "what_happens": {"type": "string"},
                    "status": {"type": "string", "enum": ["strong", "ok", "weak", "defect"]},
                    "note": {"type": "string"},
                },
                "required": ["t_start", "t_end", "what_happens", "status", "note"],
            },
        },
        "reference_comparison": {
            "type": "object",
            "properties": {
                "has_reference": {"type": "boolean"},
                "pacing_gap": {"type": "string"},
                "hook_gap": {"type": "string"},
                "audio_gap": {"type": "string"},
                "top_lessons_from_reference": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["has_reference", "pacing_gap", "hook_gap", "audio_gap", "top_lessons_from_reference"],
        },
        "blocking_defects": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "timestamp": {"type": "string"},
                    "category": {"type": "string"},
                    "severity": {"type": "string", "enum": ["p0_blocker", "p1_major", "p2_polish"]},
                    "issue": {"type": "string"},
                },
                "required": ["timestamp", "category", "severity", "issue"],
            },
        },
        "fix_instructions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "priority": {"type": "string", "enum": ["P0", "P1", "P2"]},
                    "timestamp": {"type": "string"},
                    "effort": {"type": "string", "enum": ["zero_cost_edit", "regenerate_clip", "reshoot"]},
                    "action": {"type": "string"},
                    "why_it_matters": {"type": "string"},
                },
                "required": ["priority", "timestamp", "effort", "action", "why_it_matters"],
            },
        },
    },
    "required": [
        "verdict",
        "overall_score",
        "summary_one_liner",
        "strengths",
        "hook_0_3s",
        "dimensions",
        "beat_by_beat_review",
        "reference_comparison",
        "blocking_defects",
        "fix_instructions",
    ],
}


# ---------------------------------------------------------------------------
# URL Acquisition (`yt-dlp`)
# ---------------------------------------------------------------------------

def is_url(source: str | Path) -> bool:
    return isinstance(source, str) and bool(_URL_RE.match(source.strip()))


def fetch_video_url(url: str, out_dir: Path, *, timeout: int = 180) -> dict[str, Any]:
    """Download a public TikTok, YouTube Shorts, Instagram Reel, or X video via `yt-dlp`."""
    cleaned = str(url).strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise Refused(f"Invalid video URL: {cleaned}")
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        raise Refused(
            "yt-dlp is required to download remote video URLs. Install with `brew install yt-dlp` or `pip install yt-dlp`, "
            "or pass a local MP4 file path."
        )
    dest_dir = Path(out_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    slug = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]
    tpl = str(dest_dir / f"source_{slug}.%(ext)s")
    cmd = [
        ytdlp,
        "--no-playlist",
        "--merge-output-format",
        "mp4",
        "-f",
        "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
        "--write-info-json",
        "-o",
        tpl,
        cleaned,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"yt-dlp failed for {cleaned}: {err}")

    mp4s = sorted(dest_dir.glob(f"source_{slug}*.mp4"))
    if not mp4s:
        candidates = [p for p in sorted(dest_dir.glob(f"source_{slug}*")) if p.suffix.lower() in {".mp4", ".mkv", ".mov", ".webm"}]
        if not candidates:
            raise RuntimeError(f"yt-dlp completed but no video file was written for {cleaned}")
        video_path = candidates[0]
    else:
        video_path = mp4s[0]

    meta: dict[str, Any] = {"source_url": cleaned}
    info_jsons = sorted(dest_dir.glob(f"source_{slug}*.info.json"))
    if info_jsons:
        try:
            raw = json.loads(info_jsons[0].read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                meta.update({
                    "id": raw.get("id"),
                    "title": raw.get("title"),
                    "uploader": raw.get("uploader") or raw.get("channel"),
                    "extractor": raw.get("extractor_key") or raw.get("extractor"),
                    "view_count": raw.get("view_count"),
                    "like_count": raw.get("like_count"),
                    "comment_count": raw.get("comment_count"),
                    "duration_s": raw.get("duration"),
                    "webpage_url": raw.get("webpage_url") or cleaned,
                })
        except (OSError, ValueError):
            pass
    return {"video_path": video_path, "metadata": meta}


# ---------------------------------------------------------------------------
# Layer 1 — Deterministic Video, Audio, Speech, and Optional Seed Audio 1.5 Telemetry
# ---------------------------------------------------------------------------

def _detect_audio_silence(video_path: Path, total_s: float) -> dict[str, Any]:
    """Detect audible silence spans (`<-38 dB` for `>=0.4s`) via FFmpeg `silencedetect`."""
    try:
        proc = audio_adapter._run_ffmpeg(
            ["-hide_banner", "-nostats", "-i", str(video_path), "-vn", "-af", "silencedetect=noise=-38dB:d=0.4", "-f", "null", "-"],
            timeout=120,
        )
        stderr = proc.stderr or ""
    except Exception:
        return {"silence_spans": [], "silent_intro_s": 0.0, "silent_tail_s": 0.0}

    starts = [float(m) for m in _SILENCE_START_RE.findall(stderr)]
    ends = [(float(e), float(d)) for e, d in _SILENCE_END_RE.findall(stderr)]
    spans: list[dict[str, float]] = []
    for idx, st in enumerate(starts):
        if idx < len(ends):
            en, dur = ends[idx]
        else:
            en = total_s
            dur = max(0.0, total_s - st)
        spans.append({"start": round(st, 2), "end": round(en, 2), "duration_s": round(dur, 2)})

    silent_intro = spans[0]["duration_s"] if spans and spans[0]["start"] <= 0.15 else 0.0
    silent_tail = spans[-1]["duration_s"] if spans and (total_s - spans[-1]["end"]) <= 0.25 else 0.0
    return {
        "silence_spans": spans[:20],
        "silent_intro_s": round(silent_intro, 2),
        "silent_tail_s": round(silent_tail, 2),
    }


def _detect_freeze_spans(video_path: Path, total_s: float) -> list[dict[str, float]]:
    """Detect static/frozen frames (`>=1.5s`, `-60dB` noise tolerance) via FFmpeg `freezedetect`."""
    try:
        proc = audio_adapter._run_ffmpeg(
            ["-hide_banner", "-nostats", "-i", str(video_path), "-an", "-vf", "freezedetect=n=-60dB:d=1.5", "-f", "null", "-"],
            timeout=120,
        )
        stderr = proc.stderr or ""
    except Exception:
        return []

    starts = [float(m) for m in _FREEZE_START_RE.findall(stderr)]
    ends = [float(m) for m in _FREEZE_END_RE.findall(stderr)]
    durs = [float(m) for m in _FREEZE_DUR_RE.findall(stderr)]
    out: list[dict[str, float]] = []
    for idx, st in enumerate(starts):
        en = ends[idx] if idx < len(ends) else total_s
        dur = durs[idx] if idx < len(durs) else max(0.0, en - st)
        out.append({"start": round(st, 2), "end": round(en, 2), "duration_s": round(dur, 2)})
    return out[:20]


def _filter_whisper_segments(raw_json: dict[str, Any]) -> dict[str, Any]:
    """Filter Whisper music-only hallucinations (`no_speech_prob >= 0.60` or known outro ghosts)."""
    segments = raw_json.get("segments") or []
    words = raw_json.get("words") or []
    raw_text = str(raw_json.get("text") or "").strip()

    kept_segments: list[dict[str, Any]] = []
    filtered = False
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        txt = str(seg.get("text") or "").strip()
        nsp = float(seg.get("no_speech_prob") or 0.0)
        norm = re.sub(r"\s+", " ", txt.lower()).strip(" .!?,;:\"'")
        if nsp >= 0.60 or (norm in _WHISPER_OUTRO_HALLUCINATIONS and nsp >= 0.25):
            filtered = True
            continue
        if txt:
            kept_segments.append(seg)

    if segments and not kept_segments:
        return {
            "has_speech": False,
            "hallucination_filtered": filtered,
            "raw_text": raw_text,
            "clean_transcript": "",
            "words": [],
        }

    if not segments and raw_text:
        norm_all = re.sub(r"\s+", " ", raw_text.lower()).strip(" .!?,;:\"'")
        if norm_all in _WHISPER_OUTRO_HALLUCINATIONS:
            return {
                "has_speech": False,
                "hallucination_filtered": True,
                "raw_text": raw_text,
                "clean_transcript": "",
                "words": [],
            }

    kept_ranges = [(float(s.get("start") or 0.0) - 0.05, float(s.get("end") or 0.0) + 0.05) for s in kept_segments]
    clean_words: list[dict[str, Any]] = []
    for w in words:
        if not isinstance(w, dict):
            continue
        ws = float(w.get("start") or 0.0)
        we = float(w.get("end") or ws)
        token = str(w.get("word") or w.get("text") or "").strip()
        if not token:
            continue
        if kept_ranges and not any(a <= ws <= b for a, b in kept_ranges):
            continue
        clean_words.append({"word": token, "start": round(ws, 2), "end": round(we, 2)})

    clean_text = " ".join(str(s.get("text") or "").strip() for s in kept_segments).strip() if kept_segments else raw_text
    return {
        "has_speech": bool(clean_text),
        "hallucination_filtered": filtered,
        "raw_text": raw_text,
        "clean_transcript": clean_text,
        "words": clean_words,
    }


def _summarize_speech(clean_text: str, words: list[dict[str, Any]], total_s: float, *, provider: str, hallucination_filtered: bool = False) -> dict[str, Any]:
    clean = str(clean_text or "").strip()
    if not clean:
        return {
            "provider": provider,
            "has_speech": False,
            "hallucination_filtered": hallucination_filtered,
            "clean_transcript": "",
            "word_count": 0,
            "speech_start_s": None,
            "speech_end_s": None,
            "wpm": 0.0,
            "hook_0_3s_text": "",
            "max_internal_gap_s": 0.0,
            "silent_tail_s": round(total_s, 2),
            "words_timed": [],
        }

    word_list = [w for w in words if isinstance(w, dict) and str(w.get("word") or "").strip()]
    word_count = len(word_list) if word_list else len(clean.split())
    if word_list:
        start_s = float(word_list[0].get("start") or 0.0)
        end_s = float(word_list[-1].get("end") or start_s)
        span = max(0.5, end_s - start_s)
        wpm = round((word_count / span) * 60.0, 1)
        hook_words = [str(w["word"]).strip() for w in word_list if float(w.get("start") or 0.0) <= 3.0]
        hook_text = " ".join(hook_words).strip()
        gaps = [
            max(0.0, float(word_list[i].get("start") or 0.0) - float(word_list[i - 1].get("end") or 0.0))
            for i in range(1, len(word_list))
        ]
        max_gap = round(max(gaps), 2) if gaps else 0.0
        silent_tail = round(max(0.0, total_s - end_s), 2)
    else:
        start_s, end_s = 0.0, total_s
        wpm = round((word_count / max(1.0, total_s)) * 60.0, 1)
        hook_text = " ".join(clean.split()[:12])
        max_gap = 0.0
        silent_tail = 0.0

    return {
        "provider": provider,
        "has_speech": True,
        "hallucination_filtered": hallucination_filtered,
        "clean_transcript": clean,
        "word_count": word_count,
        "speech_start_s": round(start_s, 2),
        "speech_end_s": round(end_s, 2),
        "wpm": wpm,
        "hook_0_3s_text": hook_text,
        "max_internal_gap_s": max_gap,
        "silent_tail_s": silent_tail,
        "words_timed": word_list[:200],
    }


def _transcribe_via_openai_whisper(audio_mp3: Path, *, language: str = "") -> dict[str, Any]:
    """Call OpenAI Whisper `verbose_json` with word timestamps via `adapters/network.py` multipart."""
    key = env.get("OPENAI_API_KEY").strip()
    if not key:
        raise Refused("OPENAI_API_KEY not configured")
    boundary = f"----OpenClipsLab{hashlib.sha256(audio_mp3.name.encode()).hexdigest()[:16]}"
    parts: list[bytes] = []

    def _field(name: str, val: str) -> None:
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode("utf-8")
        )

    _field("model", "whisper-1")
    _field("response_format", "verbose_json")
    _field("timestamp_granularities[]", "word")
    _field("timestamp_granularities[]", "segment")
    if language and len(language) >= 2:
        _field("language", language.split("-")[0].lower())

    blob = audio_mp3.read_bytes()
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{audio_mp3.name}\"\r\n"
            "Content-Type: audio/mpeg\r\n\r\n"
        ).encode("utf-8")
        + blob
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    status, _, raw = network.request(
        "POST",
        "https://api.openai.com/v1/audio/transcriptions",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        data=body,
        timeout=120,
    )
    if not 200 <= status < 300:
        raise RuntimeError(f"OpenAI Whisper HTTP {status}: {raw.decode(errors='replace')[:300]}")
    return json.loads(raw.decode("utf-8"))


def transcribe_video_audio(
    video_path: Path,
    total_s: float,
    *,
    language: str = "",
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Word-level speech transcription routing cleanly across available keys.

    Priority:
    1. `ELEVENLABS_API_KEY` (Scribe v2 — fast single-request word timings)
    2. `OPENAI_API_KEY` (Whisper-1 `verbose_json` + anti-hallucination filter)
    3. `OPENCLIPS_API_KEY` (OpenClips Scribe transcript job)
    4. Graceful zero-key skip (never fails offline or zero-key telemetry runs)
    """
    tmp_ctx = tempfile.TemporaryDirectory() if work_dir is None else None
    try:
        scratch = Path(work_dir).resolve() if work_dir is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
        scratch.mkdir(parents=True, exist_ok=True)
        audio_mp3 = scratch / "asr_audio.mp3"
        try:
            audio_adapter._run_ffmpeg(
                ["-y", "-loglevel", "error", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio_mp3)],
                timeout=90,
            )
        except Exception as exc:
            return {
                "provider": "none",
                "has_speech": False,
                "error": f"audio extract skipped: {exc}",
                "clean_transcript": "",
                "word_count": 0,
                "wpm": 0.0,
                "words_timed": [],
            }

        # 1) ElevenLabs Scribe v2 (direct, single HTTP request)
        if env.get("ELEVENLABS_API_KEY").strip():
            try:
                sha = hashlib.sha256(audio_mp3.read_bytes()).hexdigest()
                req = {"kind": "speech", "model": "scribe_v2", "audio": {"file": audio_mp3.name, "sha256": sha}}
                if language:
                    req["language"] = language.split("-")[0].lower()
                handle = elevenlabs.submit({"name": "scribe-v2", "does": ["speech"]}, req, scratch)
                tr = handle.get("transcript") or {}
                words = [
                    {"word": str(w.get("word") or w.get("text") or "").strip(), "start": float(w.get("start") or 0.0), "end": float(w.get("end") or 0.0)}
                    for w in (tr.get("words") or [])
                    if isinstance(w, dict) and str(w.get("word") or w.get("text") or "").strip()
                ]
                return _summarize_speech(str(tr.get("text") or ""), words, total_s, provider="elevenlabs_scribe")
            except Exception:
                pass

        # 2) OpenAI Whisper with anti-hallucination filter
        if env.get("OPENAI_API_KEY").strip():
            try:
                raw = _transcribe_via_openai_whisper(audio_mp3, language=language)
                cleaned = _filter_whisper_segments(raw)
                return _summarize_speech(
                    cleaned["clean_transcript"],
                    cleaned["words"],
                    total_s,
                    provider="openai_whisper",
                    hallucination_filtered=cleaned["hallucination_filtered"],
                )
            except Exception:
                pass

        # 3) OpenClips Scribe via OPENCLIPS_API_KEY (single-key public UX)
        if env.get("OPENCLIPS_API_KEY").strip():
            try:
                sha = hashlib.sha256(audio_mp3.read_bytes()).hexdigest()
                rec = {"name": "openclips-scribe", "provider": "openclips", "media_tool": "transcript", "does": ["speech"]}
                req = {"media_tool": "transcript", "audio": {"file": audio_mp3.name, "sha256": sha}}
                if language:
                    req["language"] = language.split("-")[0].lower()
                handle = openclips_api.submit(rec, req, scratch)
                out_json = scratch / "openclips_transcript.json"
                for _ in range(30):
                    got = openclips_api.collect(rec, handle, out_json)
                    if got.get("state") == "done" and out_json.is_file():
                        tr = json.loads(out_json.read_text(encoding="utf-8"))
                        words = [
                            {"word": str(w.get("word") or w.get("text") or "").strip(), "start": float(w.get("start") or 0.0), "end": float(w.get("end") or 0.0)}
                            for w in (tr.get("words") or [])
                            if isinstance(w, dict) and str(w.get("word") or w.get("text") or "").strip()
                        ]
                        return _summarize_speech(str(tr.get("text") or ""), words, total_s, provider="openclips_scribe")
                    if got.get("state") == "failed":
                        break
                    time.sleep(1.5)
            except Exception:
                pass

        return {
            "provider": "none",
            "has_speech": False,
            "skipped_reason": "No ASR API key configured (OPENCLIPS_API_KEY / ELEVENLABS_API_KEY / OPENAI_API_KEY); Gemini native audio still hears speech directly.",
            "clean_transcript": "",
            "word_count": 0,
            "wpm": 0.0,
            "words_timed": [],
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def extract_deep_audio_dna(video_path: Path, out_dir: Path) -> dict[str, Any]:
    """Separate a video soundtrack into `speaker`, `sfx`, and `bgm` stems via Seed Audio 1.5 and measure stem ratios."""
    if not env.get("BYTEPLUS_API_KEY").strip():
        return {"enabled": False, "skipped_reason": "BYTEPLUS_API_KEY not set"}
    dna_dir = Path(out_dir).resolve()
    dna_dir.mkdir(parents=True, exist_ok=True)
    full_mp3 = dna_dir / "full_mix.mp3"
    audio_adapter._run_ffmpeg(
        ["-y", "-loglevel", "error", "-i", str(video_path), "-vn", "-ac", "2", "-ar", "48000", "-b:a", "192k", str(full_mp3)],
        timeout=90,
    )
    sep = byteplus.seed_audio_separate(full_mp3, dna_dir)
    stems_measured: dict[str, dict[str, Any]] = {}
    for kind, stem_path in (sep.get("stems") or {}).items():
        p = Path(stem_path)
        if p.is_file():
            try:
                stems_measured[kind] = {
                    "file": str(p),
                    **audio_adapter.measure_loudness(p),
                }
            except Exception:
                stems_measured[kind] = {"file": str(p)}

    spk = (stems_measured.get("speaker") or {}).get("integrated_lufs")
    bgm = (stems_measured.get("bgm") or {}).get("integrated_lufs")
    sfx = (stems_measured.get("sfx") or {}).get("integrated_lufs")
    ratios: dict[str, float | None] = {
        "voice_to_bgm_db": round(float(spk) - float(bgm), 2) if spk is not None and bgm is not None else None,
        "sfx_to_voice_db": round(float(sfx) - float(spk), 2) if sfx is not None and spk is not None else None,
        "sfx_to_bgm_db": round(float(sfx) - float(bgm), 2) if sfx is not None and bgm is not None else None,
    }
    return {
        "enabled": True,
        "model": sep.get("model"),
        "estimated_usd": sep.get("estimated_usd", 0.0),
        "stems": stems_measured,
        "ratios_db": ratios,
    }


def _compute_deterministic_flags(telemetry: dict[str, Any]) -> list[dict[str, str]]:
    """Derive objective pass/warn/fail flags from measured video + audio telemetry."""
    flags: list[dict[str, str]] = []
    dur = float(telemetry.get("duration_s") or 0.0)
    w = int(telemetry.get("width") or 0)
    h = int(telemetry.get("height") or 0)
    lufs = telemetry.get("integrated_lufs")
    tp = telemetry.get("true_peak_db")
    black = telemetry.get("black_spans") or []
    freezes = telemetry.get("freeze_spans") or []
    max_hold = float(telemetry.get("max_static_hold_s") or 0.0)
    cuts_per_min = float(telemetry.get("cuts_per_min") or 0.0)
    mb_per_s = float(telemetry.get("mb_per_s") or 0.0)
    speech = telemetry.get("speech") or {}
    silence = telemetry.get("audio_silence") or {}

    if black:
        flags.append({
            "code": "black_frames_present",
            "severity": "p0_blocker",
            "detail": f"Detected {len(black)} unintended black frame span(s): {black[:3]}",
        })
    if tp is not None and float(tp) > -0.1:
        flags.append({
            "code": "clipping_true_peak",
            "severity": "p0_blocker",
            "detail": f"Audio clips at {tp} dBTP (limit <= -1.0 dBTP).",
        })
    if lufs is not None and (float(lufs) < -20.0 or float(lufs) > -9.0):
        flags.append({
            "code": "lufs_out_of_band",
            "severity": "p1_major",
            "detail": f"Integrated loudness is {lufs} LUFS (social target -16 to -12 LUFS).",
        })
    if float(silence.get("silent_intro_s") or 0.0) >= 0.8:
        flags.append({
            "code": "dead_hook_silence",
            "severity": "p1_major",
            "detail": f"Audible silence at video start: 0.0s-{silence['silent_intro_s']}s.",
        })
    if speech.get("has_speech") and speech.get("speech_start_s") is not None and float(speech["speech_start_s"]) >= 3.0:
        flags.append({
            "code": "delayed_spoken_hook",
            "severity": "p1_major",
            "detail": f"First spoken word starts late at {speech['speech_start_s']}s (cold-feed target <= 1.5s).",
        })
    if float(silence.get("silent_tail_s") or 0.0) >= 1.5:
        flags.append({
            "code": "dead_tail_silence",
            "severity": "p1_major",
            "detail": f"Audible dead silence at end of video: last {silence['silent_tail_s']}s.",
        })
    elif speech.get("has_speech") and float(speech.get("silent_tail_s") or 0.0) >= 3.5 and dur >= 10.0:
        flags.append({
            "code": "long_wordless_tail",
            "severity": "p2_polish",
            "detail": f"Last spoken word ends {speech['silent_tail_s']}s before video end (check if closing visual/CTA holds attention).",
        })
    if freezes:
        longest_freeze = max(float(f.get("duration_s") or 0.0) for f in freezes)
        if longest_freeze >= 2.5:
            flags.append({
                "code": "frozen_frames_detected",
                "severity": "p1_major",
                "detail": f"Static frozen picture detected for {longest_freeze:.2f}s ({freezes[:2]}).",
            })
    if dur >= 12.0 and max_hold >= 6.5:
        flags.append({
            "code": "long_uncut_hold",
            "severity": "p2_polish",
            "detail": f"Longest span without a hard visual cut is {max_hold:.1f}s (verify internal camera/UI motion keeps moving every 3-4s).",
        })
    if min(w, h) > 0 and min(w, h) < 720:
        flags.append({
            "code": "low_resolution",
            "severity": "p1_major",
            "detail": f"Resolution {w}x{h} is below 720p minimum for crisp mobile feeds.",
        })
    if mb_per_s > 2.5:
        flags.append({
            "code": "file_size_bloat",
            "severity": "p2_polish",
            "detail": f"High bitrate/file density ({mb_per_s:.2f} MB/s > 2.5 MB/s target).",
        })
    if dur >= 15.0 and cuts_per_min < 6.0 and not speech.get("has_speech"):
        flags.append({
            "code": "slow_visual_pacing",
            "severity": "p2_polish",
            "detail": f"Only {cuts_per_min:.1f} cuts/min with no narration — high scroll-off risk.",
        })
    return flags


def measure_video_telemetry(
    video_path: Path,
    *,
    transcribe: bool = True,
    deep_audio: bool = False,
    language: str = "",
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Run full Layer-1 deterministic telemetry on a local MP4 video."""
    src = Path(video_path).resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Video file not found: {src}")

    t0 = time.perf_counter()
    measured = video_engine.measure_video(src)
    dur = float(measured.get("duration_s") or 0.0)
    size_bytes = int(measured.get("bytes") or src.stat().st_size)
    size_mb = round(size_bytes / (1024.0 * 1024.0), 2)
    mb_per_s = round(size_mb / max(0.1, dur), 3) if dur > 0 else 0.0

    raw_cuts = [round(float(c), 2) for c in (measured.get("scene_cuts") or []) if 0.25 < float(c) < max(0.3, dur - 0.25)]
    bounds = [0.0, *raw_cuts, dur] if dur > 0 else [0.0]
    shot_durs = [round(b - a, 2) for a, b in zip(bounds, bounds[1:]) if b - a > 0.05]
    cuts_per_min = round((len(raw_cuts) / max(1.0, dur)) * 60.0, 1) if dur > 0 else 0.0
    median_shot = round(statistics.median(shot_durs), 2) if shot_durs else round(dur, 2)
    max_hold = round(max(shot_durs), 2) if shot_durs else round(dur, 2)

    silence = _detect_audio_silence(src, dur) if measured.get("has_audio") else {"silence_spans": [], "silent_intro_s": round(dur, 2), "silent_tail_s": round(dur, 2)}
    freezes = _detect_freeze_spans(src, dur)

    tmp_ctx = tempfile.TemporaryDirectory() if work_dir is None else None
    try:
        scratch = Path(work_dir).resolve() if work_dir is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
        speech = (
            transcribe_video_audio(src, dur, language=language, work_dir=scratch / "asr")
            if (transcribe and measured.get("has_audio"))
            else {"provider": "skipped", "has_speech": False, "clean_transcript": "", "word_count": 0, "wpm": 0.0, "words_timed": []}
        )
        audio_dna = extract_deep_audio_dna(src, scratch / "audio_dna") if (deep_audio and measured.get("has_audio")) else None
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

    w, h = int(measured.get("width") or 0), int(measured.get("height") or 0)
    aspect = "9:16" if h > w else ("16:9" if w > h else "1:1")
    out: dict[str, Any] = {
        "file": str(src),
        "filename": src.name,
        "duration_s": round(dur, 2),
        "width": w,
        "height": h,
        "aspect": aspect,
        "fps": round(float(measured.get("fps") or 0.0), 2),
        "has_audio": bool(measured.get("has_audio")),
        "size_mb": size_mb,
        "mb_per_s": mb_per_s,
        "integrated_lufs": measured.get("integrated_lufs"),
        "true_peak_db": measured.get("true_peak_db"),
        "lra": measured.get("lra"),
        "scene_cuts": raw_cuts[:60],
        "cut_count": len(raw_cuts),
        "cuts_per_min": cuts_per_min,
        "median_shot_s": median_shot,
        "max_static_hold_s": max_hold,
        "black_spans": measured.get("black_spans") or [],
        "dim_spans": measured.get("dim_spans") or [],
        "freeze_spans": freezes,
        "audio_silence": silence,
        "speech": speech,
        **({"audio_dna": audio_dna} if audio_dna is not None else {}),
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }
    out["deterministic_flags"] = _compute_deterministic_flags(out)
    return out


def format_telemetry_block(telemetry: dict[str, Any], *, label: str = "PRIMARY VIDEO") -> str:
    """Format Layer-1 telemetry as a compact, authoritative ground-truth block for Layer-2 prompts."""
    sp = telemetry.get("speech") or {}
    sil = telemetry.get("audio_silence") or {}
    flags = telemetry.get("deterministic_flags") or []
    lines = [
        f"=== LAYER-1 DETERMINISTIC TELEMETRY ({label} — GROUND TRUTH, DO NOT CONTRADICT) ===",
        f"File: {telemetry.get('filename')} | Duration: {telemetry.get('duration_s')}s | "
        f"Geometry: {telemetry.get('width')}x{telemetry.get('height')} ({telemetry.get('aspect')}) @ {telemetry.get('fps')} fps | "
        f"Size: {telemetry.get('size_mb')} MB ({telemetry.get('mb_per_s')} MB/s)",
        f"Visual Cuts: {telemetry.get('cut_count')} cuts ({telemetry.get('cuts_per_min')}/min), "
        f"median shot {telemetry.get('median_shot_s')}s, longest uncut span {telemetry.get('max_static_hold_s')}s | "
        f"cut timestamps: {telemetry.get('scene_cuts', [])[:25]}",
        f"Black spans: {telemetry.get('black_spans')} | Freeze spans: {telemetry.get('freeze_spans')}",
        f"Audio Loudness: LUFS={telemetry.get('integrated_lufs')}, TruePeak={telemetry.get('true_peak_db')} dBTP, LRA={telemetry.get('lra')} | "
        f"Silent intro={sil.get('silent_intro_s')}s, Silent tail={sil.get('silent_tail_s')}s",
    ]
    if sp.get("has_speech"):
        lines.append(
            f"ASR Transcript ({sp.get('provider')}): words={sp.get('word_count')}, WPM={sp.get('wpm')}, "
            f"first_word={sp.get('speech_start_s')}s, last_word={sp.get('speech_end_s')}s, "
            f"max_gap={sp.get('max_internal_gap_s')}s, hook_0_3s={sp.get('hook_0_3s_text')!r}"
        )
        lines.append(f"Full verbatim transcript: {str(sp.get('clean_transcript') or '')[:1800]!r}")
    else:
        lines.append(
            f"ASR Transcript ({sp.get('provider', 'none')}): no speech detected or ASR skipped "
            "(rely on your native audio hearing of the video track)."
        )
    adna = telemetry.get("audio_dna")
    if isinstance(adna, dict) and adna.get("enabled"):
        lines.append(f"Seed Audio 1.5 Stem Ratios (dB): {json.dumps(adna.get('ratios_db'))}")
    if flags:
        lines.append("Deterministic Flags: " + "; ".join(f"[{f['severity']}] {f['code']}: {f['detail']}" for f in flags))
    else:
        lines.append("Deterministic Flags: none")
    lines.append(f"=== END LAYER-1 TELEMETRY ({label}) ===")
    return "\n".join(lines)


def _compare_telemetries(draft: dict[str, Any], ref: dict[str, Any]) -> dict[str, Any]:
    """Compute objective numeric deltas between a team/draft video and a reference video."""
    d_sp = draft.get("speech") or {}
    r_sp = ref.get("speech") or {}
    return {
        "duration_s": {"draft": draft.get("duration_s"), "reference": ref.get("duration_s")},
        "cuts_per_min": {"draft": draft.get("cuts_per_min"), "reference": ref.get("cuts_per_min")},
        "median_shot_s": {"draft": draft.get("median_shot_s"), "reference": ref.get("median_shot_s")},
        "max_static_hold_s": {"draft": draft.get("max_static_hold_s"), "reference": ref.get("max_static_hold_s")},
        "integrated_lufs": {"draft": draft.get("integrated_lufs"), "reference": ref.get("integrated_lufs")},
        "wpm": {"draft": d_sp.get("wpm"), "reference": r_sp.get("wpm")},
        "speech_start_s": {"draft": d_sp.get("speech_start_s"), "reference": r_sp.get("speech_start_s")},
    }


# ---------------------------------------------------------------------------
# Cost Estimator (for Money Gate parity in CLI / MCP)
# ---------------------------------------------------------------------------

def estimate_video_lab_cost(
    mode: str,
    video_path: Path | None,
    *,
    reference_path: Path | None = None,
    deep_audio: bool = False,
    telemetry_only: bool = False,
    model: str = DEFAULT_ANALYSIS_MODEL,
    rate_in: float = 4.0,
    rate_out: float = 20.0,
    vid_tps: float = 300.0,
    provider: str = "google",
    duration_override_s: float | None = None,
) -> dict[str, Any]:
    """Deterministic Money Gate cost & file-disclosure estimate for `deconstruct` or `review`."""
    rows: list[dict[str, Any]] = []
    leaves: list[dict[str, Any]] = []

    def _dur(p: Path | None, fallback: float = 30.0) -> float:
        if duration_override_s is not None:
            return min(float(duration_override_s), MAX_ANALYSIS_PROXY_SECONDS)
        if p is None or not Path(p).is_file():
            return min(fallback, MAX_ANALYSIS_PROXY_SECONDS)
        try:
            info = video_engine.probe_video(Path(p))
            return min(max(5.0, float(info.get("duration_s") or fallback)), MAX_ANALYSIS_PROXY_SECONDS)
        except Exception:
            return min(fallback, MAX_ANALYSIS_PROXY_SECONDS)

    def _add_leave(p: Path | None, to_provider: str) -> None:
        if p is None or not Path(p).is_file():
            return
        rp = Path(p).resolve()
        digest = hashlib.sha256(rp.read_bytes()).hexdigest()
        leaves.append({"file": rp.name, "sha256": digest, "to": to_provider})

    total_usd = 0.0
    if not telemetry_only:
        prim_s = _dur(video_path)
        ref_s = _dur(reference_path) if reference_path is not None else 0.0
        in_toks = int(round((prim_s + ref_s) * vid_tps)) + 2200
        out_toks = 3200
        usd = round((in_toks * rate_in + out_toks * rate_out) / 1_000_000.0, 4)
        total_usd += usd
        rows.append({
            "step": f"video_lab.{mode}",
            "model": model,
            "provider": provider,
            "usd": usd,
            "basis": f"~{in_toks} in / ~{out_toks} out tokens ({prim_s:.1f}s primary" + (f" + {ref_s:.1f}s ref" if ref_s else "") + ")",
        })
        _add_leave(video_path, provider)
        if reference_path is not None:
            _add_leave(reference_path, provider)

    if deep_audio:
        dur_s = _dur(video_path)
        sep_usd = round((dur_s / 60.0) * 0.05, 4)
        total_usd += sep_usd
        rows.append({
            "step": "video_lab.deep_audio_separation",
            "model": byteplus.SEED_AUDIO_DEFAULT_MODEL,
            "provider": "byteplus",
            "usd": sep_usd,
            "basis": f"{dur_s:.1f}s 3-stem audio separation",
        })
        _add_leave(video_path, "byteplus")

    total_usd = round(total_usd, 4)
    digest_payload = json.dumps({"mode": mode, "rows": rows, "leaves": leaves}, sort_keys=True)
    digest = hashlib.sha256(digest_payload.encode("utf-8")).hexdigest()[:16]
    return {
        "mode": mode,
        "telemetry_only": telemetry_only,
        "to_pay_usd": total_usd,
        "rows": rows,
        "leaves": leaves,
        "digest": digest,
    }


# ---------------------------------------------------------------------------
# Mode 1 — External Trending / Viral Video Deconstructor
# ---------------------------------------------------------------------------

def _to_reference_blueprint(deconstruct: dict[str, Any], telemetry: dict[str, Any], *, source_meta: dict[str, Any]) -> dict[str, Any]:
    """Build a `reference_blueprint.json`-compatible object directly usable by `core/guide.py` and `tools/critic.py`."""
    hook = deconstruct.get("hook_0_3s") or {}
    pacing = deconstruct.get("pacing_and_craft") or {}
    audio = deconstruct.get("audio_check") or {}
    sp = telemetry.get("speech") or {}
    beats = []
    for b in deconstruct.get("beat_map") or []:
        if not isinstance(b, dict):
            continue
        txt = str(b.get("text_overlay") or "").strip()
        beats.append({
            "t0_s": round(float(b.get("t_start") or 0.0), 2),
            "t1_s": round(float(b.get("t_end") or 0.0), 2),
            "role": str(b.get("role") or "beat"),
            "visual_action": str(b.get("visual") or ""),
            "camera_motion": str(b.get("camera_motion") or ""),
            "overlay_type": txt if txt and txt.lower() != "none" else "none",
            "audio_cue": str(b.get("audio_cue") or ""),
            "text_density": "none" if (not txt or txt.lower() == "none") else ("low" if len(txt.split()) <= 5 else "medium"),
        })
    return {
        "version": 1,
        "aspect": telemetry.get("aspect") or "9:16",
        "surface": pacing.get("surface_polarity") or "dark",
        "status": "ready",
        "accepted_count": 1,
        "primary_reference": {
            "id": source_meta.get("id") or telemetry.get("filename"),
            "network": source_meta.get("extractor") or "local_file",
            "source_url": source_meta.get("source_url") or "",
            "local_video": telemetry.get("file"),
            "duration_s": telemetry.get("duration_s"),
        },
        "blueprint": {
            "hook_mechanic": hook.get("hook_mechanic") or hook.get("visual_hook") or "",
            "hook_window_s": round(float(hook.get("hook_window_s") or 2.5), 2),
            "opening_text_overlay": hook.get("on_screen_text") or "",
            "caption_style": pacing.get("caption_style") or pacing.get("caption_strategy") or "",
            "spoken_wpm_estimate": round(float(sp.get("wpm") or 0.0)) if sp.get("has_speech") else 0,
            "music_mood": audio.get("music_and_sfx") or "",
            "music_has_drums": bool(pacing.get("music_has_drums", False)),
            "end_frame_mode": pacing.get("end_frame_mode") or "none",
            "palette_surface": pacing.get("surface_polarity") or "dark",
            "framing_mode": pacing.get("framing_mode") or "full_bleed",
            "visual_change_cadence_s": pacing.get("visual_change_cadence_s"),
            "beat_map": beats,
        },
    }


def deconstruct_video(
    source: str | Path,
    *,
    brand_name: str = "",
    brand_context: str = "",
    target_platform: str = "tiktok",
    language: str = "",
    output_language: str = "en",
    deep_audio: bool = False,
    transcribe: bool = True,
    telemetry_only: bool = False,
    model: str = DEFAULT_ANALYSIS_MODEL,
    thinking: str = DEFAULT_THINKING,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Reverse-engineer an external trending/viral video (local MP4 or URL) into a Blueprint + Remix Brief."""
    tmp_ctx = tempfile.TemporaryDirectory() if work_dir is None else None
    try:
        scratch = Path(work_dir).resolve() if work_dir is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
        scratch.mkdir(parents=True, exist_ok=True)

        source_meta: dict[str, Any] = {}
        if is_url(source):
            dl = fetch_video_url(str(source), scratch / "download")
            video_path = Path(dl["video_path"]).resolve()
            source_meta = dl.get("metadata") or {}
        else:
            video_path = Path(source).resolve()
            if not video_path.is_file():
                raise FileNotFoundError(f"Video file not found: {video_path}")
            source_meta = {"id": video_path.stem, "extractor": "local_file"}

        telemetry = measure_video_telemetry(
            video_path,
            transcribe=transcribe,
            deep_audio=deep_audio,
            language=language,
            work_dir=scratch / "layer1",
        )

        if telemetry_only:
            return {
                "mode": "deconstruct",
                "telemetry_only": True,
                "source": source_meta,
                "telemetry": telemetry,
                "analysis": None,
                "reference_blueprint": None,
                "model": None,
                "cost_usd": 0.0,
                "tokens": {},
            }

        target_platform = target_platform.strip() or "tiktok"
        proxy_mp4 = critic_adapter.prepare_critic_clip(
            video_path,
            scratch / "deconstruct_proxy.mp4",
            max_s=MAX_ANALYSIS_PROXY_SECONDS,
        )
        t_block = format_telemetry_block(telemetry, label="VIRAL REFERENCE VIDEO")
        brand_clause = f"Target brand for remix: `{brand_name}`." if brand_name else "Target brand for remix: general creator / SaaS / consumer brand."
        ctx_clause = f"\nBrand positioning & guardrails:\n{brand_context.strip()}\n" if brand_context.strip() else ""
        lang_clause = (
            f"Write all prose fields in `{output_language}` (keep JSON keys and enum tags strictly in English)."
            if output_language and output_language.lower() != "en"
            else "Write all prose fields in clear, direct English."
        )

        prompt = (
            "Act as a senior Viral Video Reverse-Engineer & Creative Director.\n"
            f"Target platform: `{target_platform}`. {brand_clause}\n{ctx_clause}"
            f"{lang_clause}\n\n"
            "Watch AND listen to the entire video from 0.0s to the final frame.\n"
            "STRICT RULES:\n"
            "1. HONESTY: Report ONLY spoken words, SFX, music, and visual actions you actually hear/see or that appear in LAYER-1 TELEMETRY. Never invent audio cues or captions.\n"
            "2. FULL-VIDEO BEAT GRANULARITY: Create one entry in `beat_map` for EVERY distinct visual state change, cut cluster, or numbered point (if a video delivers 10 numbered tips, list each tip's time range — do NOT collapse the whole body into 1-2 lazy blocks).\n"
            "3. COUNTERFACTUAL VIRALITY TEST: In `why_it_went_viral`, classify every factor strictly as `DRIVER` (removing it kills performance), `SUPPORTING`, `INCIDENTAL`, or `CONFOUND` (e.g., celebrity face/authority halo or one-off news luck that a normal brand cannot replicate!).\n"
            "4. GUARDRAILS FOR `steal_for_brand`: Never fabricate fake years of experience, fake income claims, fake testimonials, or copyrighted assets. Produce a concrete, immediately shootable remix concept and 0-3s hook.\n\n"
            f"{t_block}\n\n"
            "Return strict JSON matching the schema."
        )

        res = google_provider.analyze_video(
            proxy_mp4,
            system="You are a ruthless, evidence-first viral video deconstructor and creative director. Return strict JSON.",
            prompt=prompt,
            schema=DECONSTRUCT_SCHEMA,
            model=model,
            max_tokens=DEFAULT_MAX_TOKENS,
            thinking=thinking,
            seconds=min(float(telemetry.get("duration_s") or 30.0), MAX_ANALYSIS_PROXY_SECONDS),
        )
        parsed = res.get("answer")
        if not isinstance(parsed, dict):
            raise RuntimeError("Multimodal deconstructor returned non-object JSON payload.")

        blueprint = _to_reference_blueprint(parsed, telemetry, source_meta=source_meta)
        total_cost = round(
            float(res.get("usd") or 0.0) + float((telemetry.get("audio_dna") or {}).get("estimated_usd") or 0.0),
            6,
        )
        return {
            "mode": "deconstruct",
            "telemetry_only": False,
            "source": source_meta,
            "telemetry": telemetry,
            "analysis": parsed,
            "reference_blueprint": blueprint,
            "model": model,
            "thinking": thinking,
            "cost_usd": total_cost,
            "tokens": res.get("usage") or {},
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


# ---------------------------------------------------------------------------
# Mode 2 — Full-Video Creative Review (Optional Side-by-Side Viral Reference)
# ---------------------------------------------------------------------------

def _apply_review_hard_guards(parsed: dict[str, Any], telemetry: dict[str, Any]) -> dict[str, Any]:
    """Prevent false `SHIP` verdicts when deterministic or P0 blockers exist."""
    out = dict(parsed)
    defects = list(out.get("blocking_defects") or [])
    flags = telemetry.get("deterministic_flags") or []

    existing_issues = {str(d.get("issue") or "").lower() for d in defects if isinstance(d, dict)}
    for fl in flags:
        if fl.get("severity") == "p0_blocker":
            detail = str(fl.get("detail") or fl.get("code") or "")
            if detail.lower() not in existing_issues:
                defects.append({
                    "timestamp": "measured",
                    "category": str(fl.get("code") or "technical"),
                    "severity": "p0_blocker",
                    "issue": detail,
                })
    out["blocking_defects"] = defects

    has_p0 = any(isinstance(d, dict) and d.get("severity") == "p0_blocker" for d in defects)
    if has_p0 and out.get("verdict") == "SHIP":
        out["verdict"] = "FIX_AND_SHIP"
    return out


def review_video(
    video_path: str | Path,
    *,
    reference_path: str | Path | None = None,
    reference_blueprint: dict[str, Any] | None = None,
    brief: str = "",
    creator_name: str = "",
    style_slug: str = "",
    brand_name: str = "",
    brand_guardrails: str = "",
    target_platform: str = "tiktok",
    language: str = "",
    dialect: str = "",
    output_language: str = "en",
    deep_audio: bool = False,
    transcribe: bool = True,
    telemetry_only: bool = False,
    model: str = DEFAULT_ANALYSIS_MODEL,
    thinking: str = DEFAULT_THINKING,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Audit a team/creator/rendered video end-to-end (0.0s to finish) with optional viral Reference comparison."""
    tmp_ctx = tempfile.TemporaryDirectory() if work_dir is None else None
    try:
        scratch = Path(work_dir).resolve() if work_dir is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
        scratch.mkdir(parents=True, exist_ok=True)

        if is_url(video_path):
            dl = fetch_video_url(str(video_path), scratch / "download_draft")
            draft_mp4 = Path(dl["video_path"]).resolve()
        else:
            draft_mp4 = Path(video_path).resolve()
            if not draft_mp4.is_file():
                raise FileNotFoundError(f"Video file not found: {draft_mp4}")

        ref_mp4: Path | None = None
        if reference_path is not None:
            if is_url(reference_path):
                dl_ref = fetch_video_url(str(reference_path), scratch / "download_ref")
                ref_mp4 = Path(dl_ref["video_path"]).resolve()
            else:
                cand = Path(reference_path).resolve()
                if cand.is_file() and cand.suffix.lower() == ".json":
                    reference_blueprint = json.loads(cand.read_text(encoding="utf-8"))
                elif cand.is_file():
                    ref_mp4 = cand
                else:
                    raise FileNotFoundError(f"Reference file not found: {cand}")

        draft_telemetry = measure_video_telemetry(
            draft_mp4,
            transcribe=transcribe,
            deep_audio=deep_audio,
            language=language,
            work_dir=scratch / "layer1_draft",
        )
        ref_telemetry: dict[str, Any] | None = None
        ref_delta: dict[str, Any] | None = None
        if ref_mp4 is not None:
            ref_telemetry = measure_video_telemetry(
                ref_mp4,
                transcribe=transcribe,
                deep_audio=False,
                language=language,
                work_dir=scratch / "layer1_ref",
            )
            ref_delta = _compare_telemetries(draft_telemetry, ref_telemetry)

        if telemetry_only:
            return {
                "mode": "review",
                "telemetry_only": True,
                "video": str(draft_mp4),
                "reference_video": str(ref_mp4) if ref_mp4 else None,
                "creator": creator_name,
                "telemetry": draft_telemetry,
                "reference_telemetry": ref_telemetry,
                "reference_delta": ref_delta,
                "review": None,
                "model": None,
                "cost_usd": 0.0,
                "tokens": {},
            }

        target_platform = target_platform.strip() or "tiktok"
        draft_proxy = critic_adapter.prepare_critic_clip(
            draft_mp4,
            scratch / "review_draft_proxy.mp4",
            max_s=MAX_ANALYSIS_PROXY_SECONDS,
        )
        extra_videos: list[tuple[Path, float | None]] = []
        if ref_mp4 is not None:
            ref_proxy = critic_adapter.prepare_critic_clip(
                ref_mp4,
                scratch / "review_ref_proxy.mp4",
                max_s=MAX_ANALYSIS_PROXY_SECONDS,
            )
            extra_videos.append((
                ref_proxy,
                min(float((ref_telemetry or {}).get("duration_s") or 30.0), MAX_ANALYSIS_PROXY_SECONDS),
            ))

        t_draft = format_telemetry_block(draft_telemetry, label="VIDEO 1: DRAFT UNDER REVIEW")
        t_ref = format_telemetry_block(ref_telemetry, label="VIDEO 2: VIRAL REFERENCE BENCHMARK") if ref_telemetry else ""
        delta_block = f"\nOBJECTIVE REFERENCE DELTAS:\n{json.dumps(ref_delta, indent=2)}\n" if ref_delta else ""
        bp_block = (
            f"\nREFERENCE BLUEPRINT TARGET:\n{json.dumps(reference_blueprint, ensure_ascii=False)[:2600]}\n"
            if isinstance(reference_blueprint, dict) and reference_blueprint
            else ""
        )
        brief_block = f"\nASSIGNED BRIEF / GOAL:\n{brief.strip()}\n" if brief.strip() else ""
        guard_block = f"\nBRAND GUARDRAILS:\n{brand_guardrails.strip()}\n" if brand_guardrails.strip() else ""
        lang_note = (
            f"Spoken video language: `{language}`" + (f" ({dialect} dialect)" if dialect else "") + ". NEVER penalize non-English speech for not being English."
            if language
            else "Video may be in any language — NEVER penalize non-English speech for not being English."
        )
        out_lang_note = (
            f"Write all human-facing prose (`summary_one_liner`, `strengths`, `notes`, `issue`, `action`, `why_it_matters`) in `{output_language}` (keep JSON keys and enum values strictly in English)."
            if output_language and output_language.lower() != "en"
            else "Write all human-facing prose in crisp, direct English."
        )
        ref_clause = (
            "You are watching TWO videos: Video 1 is the DRAFT UNDER REVIEW, and Video 2 is the VIRAL REFERENCE BENCHMARK. "
            "Compare Video 1 ruthlessly against Video 2 on hook speed, cut cadence, visual craft, and audio energy."
            if ref_mp4 is not None
            else (
                "You are watching ONE video (the DRAFT UNDER REVIEW) paired with a REFERENCE BLUEPRINT TARGET."
                if reference_blueprint
                else "You are watching ONE video (the DRAFT UNDER REVIEW). Evaluate it ruthlessly against commercial-grade social/YouTube standards."
            )
        )

        prompt = (
            "Act as a senior Creative Director & Retention Editor reviewing a team-made video before publication.\n"
            f"Platform: `{target_platform}` · Brand: `{brand_name or 'unspecified'}` · Style: `{style_slug or 'unspecified'}` · Creator: `{creator_name or 'unspecified'}`.\n"
            f"{ref_clause}\n{lang_note}\n{out_lang_note}\n"
            f"{brief_block}{guard_block}\n"
            "MANDATORY FULL-VIDEO AUDIT RULES:\n"
            "1. WATCH & LISTEN TO EVERY SECOND (0.0s to final frame) — NEVER stop after the 3-second hook! Cover the entire timeline in `beat_by_beat_review`.\n"
            "2. GROUND TRUTH HONESTY: Do NOT contradict LAYER-1 TELEMETRY and do NOT invent audio cues, voiceover, or captions not actually present.\n"
            "3. AI PHYSICS, ANATOMY & CRAFT CHECK: Inspect every motion beat for AI generation artifacts — detached/floating limbs, morphing props/faces, flickering clothing, warped hands, unreadable garbled AI text, or dead static holds > 5s.\n"
            "4. SAFE ZONES & CAPTIONS: On 9:16 video, flag captions/UI sitting below 82% height (covered by TikTok/Reels HUD), tiny illegible text, or text colliding with faces.\n"
            "5. AUDIO & RETENTION: Check dead intro silence, late spoken hook (>2-3s), unnatural TTS pauses, bad music/voice balance, and dead silent tail at the end.\n"
            "6. ACTIONABLE FIX SHEET: Every item in `fix_instructions` must name an exact timestamp (`0:08`, `0:00-0:03`, `0:32-0:38`), effort (`zero_cost_edit` vs `regenerate_clip` vs `reshoot`), and an exact instruction an editor can execute in minutes.\n"
            "7. VERDICT THRESHOLDS: `SHIP` = score >= 8.0 and ZERO `p0_blocker` defects; `FIX_AND_SHIP` = salvageable via targeted edits/clip swap; `RESHOOT` = broken core hook/concept/audio requiring rebuild.\n\n"
            f"{t_draft}\n{t_ref}{delta_block}{bp_block}\n"
            "Return strict JSON matching the schema."
        )

        res = google_provider.analyze_video(
            draft_proxy,
            system="You are a ruthless, constructive Creative Director auditing a video from 0.0s to final frame. Return strict JSON.",
            prompt=prompt,
            schema=REVIEW_SCHEMA,
            model=model,
            max_tokens=DEFAULT_MAX_TOKENS,
            thinking=thinking,
            seconds=min(float(draft_telemetry.get("duration_s") or 30.0), MAX_ANALYSIS_PROXY_SECONDS),
            extra_videos=extra_videos,
        )
        parsed = res.get("answer")
        if not isinstance(parsed, dict):
            raise RuntimeError("Multimodal reviewer returned non-object JSON payload.")

        guarded = _apply_review_hard_guards(parsed, draft_telemetry)
        total_cost = round(
            float(res.get("usd") or 0.0) + float((draft_telemetry.get("audio_dna") or {}).get("estimated_usd") or 0.0),
            6,
        )
        return {
            "mode": "review",
            "telemetry_only": False,
            "video": str(draft_mp4),
            "reference_video": str(ref_mp4) if ref_mp4 else None,
            "creator": creator_name,
            "brand": brand_name,
            "platform": target_platform,
            "telemetry": draft_telemetry,
            "reference_telemetry": ref_telemetry,
            "reference_delta": ref_delta,
            "review": guarded,
            "model": model,
            "thinking": thinking,
            "cost_usd": total_cost,
            "tokens": res.get("usage") or {},
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


# ---------------------------------------------------------------------------
# Human-Ready Markdown Renderers
# ---------------------------------------------------------------------------

def render_deconstruct_markdown(report: dict[str, Any]) -> str:
    """Render a `deconstruct_video` result into a clean Viral Blueprint + Remix Brief."""
    tel = report.get("telemetry") or {}
    src = report.get("source") or {}
    an = report.get("analysis")
    sp = tel.get("speech") or {}
    title = src.get("title") or tel.get("filename") or "Reference Video"

    lines = [
        f"# Viral Video Deconstruction — {title}",
        "",
        f"- **Source:** {src.get('webpage_url') or src.get('source_url') or tel.get('file')}",
        f"- **Measured Telemetry:** `{tel.get('duration_s')}s` · `{tel.get('width')}x{tel.get('height')}` (`{tel.get('aspect')}`) · "
        f"`{tel.get('cut_count')}` cuts (`{tel.get('cuts_per_min')}/min`, median `{tel.get('median_shot_s')}s`) · "
        f"`{sp.get('wpm', 0)} WPM` · `{tel.get('integrated_lufs')} LUFS`",
    ]
    adna = tel.get("audio_dna")
    if isinstance(adna, dict) and adna.get("enabled"):
        lines.append(f"- **Audio DNA (Seed Audio 1.5):** `{json.dumps(adna.get('ratios_db'))}`")
    if report.get("model"):
        lines.append(f"- **Model:** `{report.get('model')}` (`thinking={report.get('thinking')}`, `${float(report.get('cost_usd') or 0):.4f}`)")
    lines.append("")

    if not isinstance(an, dict):
        lines.append("_Telemetry-only mode (`analysis` skipped)._")
        return "\n".join(lines) + "\n"

    hook = an.get("hook_0_3s") or {}
    ac = an.get("audio_check") or {}
    pacing = an.get("pacing_and_craft") or {}
    steal = an.get("steal_for_brand") or {}

    lines += [
        f"## 1. Hook Breakdown (0.0–{hook.get('hook_window_s', 3.0)}s) — Score: {hook.get('scroll_stop_score', '?')}/10",
        f"- **Visual Hook:** {hook.get('visual_hook', '')}",
        f"- **Spoken Hook:** {hook.get('spoken_hook', '')}",
        f"- **On-Screen Text:** `{hook.get('on_screen_text', '')}`",
        f"- **Mechanism:** {hook.get('hook_mechanic', '')}",
        "",
        "## 2. Beat-by-Beat Timeline",
        "| Time | Role | Visual & Camera | On-Screen Text | Audio / SFX | Retention Mechanism |",
        "|---|---|---|---|---|---|",
    ]
    for b in an.get("beat_map") or []:
        lines.append(
            f"| `{b.get('t_start', 0):.1f}–{b.get('t_end', 0):.1f}s` | {b.get('role', '')} | "
            f"{str(b.get('visual', '')).replace('|', '/')} *({b.get('camera_motion', '')})* | "
            f"{str(b.get('text_overlay', '')).replace('|', '/')} | {str(b.get('audio_cue', '')).replace('|', '/')} | "
            f"{str(b.get('why_it_retains', '')).replace('|', '/')} |"
        )

    lines += [
        "",
        "## 3. Craft & Audio DNA",
        f"- **Caption Strategy:** {pacing.get('caption_strategy', '')}",
        f"- **Sound Design Role:** {pacing.get('sound_design_role', '')}",
        f"- **Music & SFX Heard:** {ac.get('music_and_sfx', '')}",
        f"- **Surface / Framing / Close:** `{pacing.get('surface_polarity')}` · `{pacing.get('framing_mode')}` · `{pacing.get('end_frame_mode')}`",
        "",
        "## 4. Counterfactual Virality Analysis (Why It Worked)",
    ]
    for item in an.get("why_it_went_viral") or []:
        lines.append(
            f"- **`[{item.get('tag')}]` {item.get('factor')}** — {item.get('evidence')} *(Counterfactual: {item.get('counterfactual_test')})*"
        )

    lines += ["", "## 5. Stays Behind (Do NOT Copy)"]
    for s in an.get("stays_behind") or []:
        lines.append(f"- {s}")

    lines += [
        "",
        "## 6. Actionable Remix Brief",
        f"- **Reusable Skeleton:** {steal.get('reusable_skeleton', '')}",
        f"- **Remix Concept:** {steal.get('remix_concept', '')}",
        f"- **0–3s Hook Rewrite:** {steal.get('hook_rewrite_0_3s', '')}",
        f"- **Audio Recipe:** {steal.get('audio_recipe', '')}",
        f"- **Guardrail Check:** {steal.get('guardrail_notes', '')}",
        "- **Shot List:**",
    ]
    for shot in steal.get("shot_list") or []:
        lines.append(f"  - {shot}")

    return "\n".join(lines) + "\n"


def render_review_markdown(report: dict[str, Any]) -> str:
    """Render a `review_video` result into a creator-ready Fix Sheet."""
    tel = report.get("telemetry") or {}
    rev = report.get("review")
    sp = tel.get("speech") or {}
    creator = report.get("creator") or "Creator"

    def _fmt_sec(val: Any) -> str:
        return "none" if val is None else f"{val}s"

    lines = [
        f"# Video Review & Fix Sheet — {tel.get('filename', 'video.mp4')}",
        "",
        f"- **Creator / Platform:** `{creator}` · `{report.get('platform', 'tiktok')}`",
        f"- **Measured Telemetry:** `{tel.get('duration_s')}s` · `{tel.get('width')}x{tel.get('height')}` (`{tel.get('aspect')}`) · "
        f"`{tel.get('cut_count')}` cuts (`{tel.get('cuts_per_min')}/min`, max hold `{tel.get('max_static_hold_s')}s`) · "
        f"`{sp.get('wpm', 0)} WPM` (first word `{_fmt_sec(sp.get('speech_start_s'))}`) · `{tel.get('integrated_lufs')} LUFS` / `{tel.get('true_peak_db')} dBTP`",
    ]
    if report.get("reference_delta"):
        rd = report["reference_delta"]
        lines.append(
            f"- **Reference Delta (Draft vs Ref):** cuts/min `{rd['cuts_per_min']['draft']} vs {rd['cuts_per_min']['reference']}` · "
            f"WPM `{rd['wpm']['draft']} vs {rd['wpm']['reference']}` · "
            f"first word `{_fmt_sec(rd['speech_start_s']['draft'])} vs {_fmt_sec(rd['speech_start_s']['reference'])}`"
        )
    if report.get("model"):
        lines.append(f"- **Audit Engine:** `{report.get('model')}` (`thinking={report.get('thinking')}`, `${float(report.get('cost_usd') or 0):.4f}`)")
    lines.append("")

    flags = tel.get("deterministic_flags") or []
    if flags:
        lines.append("## Deterministic Flags (Measured)")
        for fl in flags:
            lines.append(f"- **`[{fl.get('severity')}]` {fl.get('code')}:** {fl.get('detail')}")
        lines.append("")

    if not isinstance(rev, dict):
        lines.append("_Telemetry-only mode (`review` skipped)._")
        return "\n".join(lines) + "\n"

    verdict = rev.get("verdict", "FIX_AND_SHIP")
    score = rev.get("overall_score", 0.0)
    lines += [
        f"## Verdict: `{verdict}` ({float(score):.1f}/10)",
        f"> {rev.get('summary_one_liner', '')}",
        "",
        "### What Works (Keep This)",
    ]
    for st in rev.get("strengths") or []:
        lines.append(f"- {st}")

    lines += [
        "",
        "### Priority Fix Instructions (Do These Next)",
        "| Priority | Timestamp | Effort | Exact Action | Why It Matters |",
        "|---|---|---|---|---|",
    ]
    for fx in rev.get("fix_instructions") or []:
        lines.append(
            f"| **`{fx.get('priority')}`** | `{fx.get('timestamp')}` | `{fx.get('effort')}` | "
            f"{str(fx.get('action', '')).replace('|', '/')} | {str(fx.get('why_it_matters', '')).replace('|', '/')} |"
        )

    blockers = rev.get("blocking_defects") or []
    if blockers:
        lines += ["", "### Blocking Defects"]
        for b in blockers:
            lines.append(f"- **`[{b.get('severity')}]` `{b.get('timestamp')}` ({b.get('category')}):** {b.get('issue')}")

    dims = rev.get("dimensions") or {}
    lines += [
        "",
        "### 7-Dimension Scorecard",
        "| Dimension | Score | Status | Evidence |",
        "|---|---|---|---|",
    ]
    for dkey in (
        "hook_0_3s",
        "pacing_and_cuts",
        "visual_craft_and_physics",
        "captions_and_safe_zones",
        "audio_and_speech",
        "brand_and_guardrails",
        "closing_and_cta",
    ):
        d = dims.get(dkey) or {}
        lines.append(
            f"| `{dkey}` | {d.get('score', '?')}/10 | `{d.get('status', '?')}` | {str(d.get('notes', '')).replace('|', '/')} |"
        )

    lines += [
        "",
        "### Full-Video Beat-by-Beat Review",
        "| Time | Status | What Happens | Director Note |",
        "|---|---|---|---|",
    ]
    for b in rev.get("beat_by_beat_review") or []:
        lines.append(
            f"| `{b.get('t_start', 0):.1f}–{b.get('t_end', 0):.1f}s` | `{b.get('status')}` | "
            f"{str(b.get('what_happens', '')).replace('|', '/')} | {str(b.get('note', '')).replace('|', '/')} |"
        )

    rc = rev.get("reference_comparison") or {}
    if rc.get("has_reference"):
        lines += [
            "",
            "### Side-by-Side Reference Comparison",
            f"- **Hook Gap:** {rc.get('hook_gap', '')}",
            f"- **Pacing Gap:** {rc.get('pacing_gap', '')}",
            f"- **Audio Gap:** {rc.get('audio_gap', '')}",
        ]
        for lesson in rc.get("top_lessons_from_reference") or []:
            lines.append(f"- **Steal from Reference:** {lesson}")

    return "\n".join(lines) + "\n"
