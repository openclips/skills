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

import contextlib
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

import yaml

from adapters import audio as audio_adapter
from adapters import critic as critic_adapter
from adapters import env, network, pace as film_pace, paths, turns, video_engine, video_measure
from adapters.providers import Refused, byteplus, elevenlabs, google as google_provider, may_be_billed, openclips_api

DEFAULT_ANALYSIS_MODEL = critic_adapter.DEFAULT_CRITIC_MODEL
DEFAULT_THINKING = "medium"
DEFAULT_MAX_TOKENS = 16384
MAX_ANALYSIS_PROXY_SECONDS = 120.0
MAX_LONGFORM_CHUNKS = 6
CLONE_MODES = (
    "talking_head_edit_clone",
    "motion_graphics_clone",
    "product_ugc_clone",
    "cinematic_broll_clone",
)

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
        "clone_mode": {
            "type": "string",
            "enum": [
                "talking_head_edit_clone",
                "motion_graphics_clone",
                "product_ugc_clone",
                "cinematic_broll_clone",
            ],
        },
        "swappable_slots": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "slot_id": {"type": "string"},
                    "t_start": {"type": "number"},
                    "t_end": {"type": "number"},
                    "label": {"type": "string"},
                    "kind": {"type": "string", "enum": ["hook_text", "presenter", "product_visual", "ui_screen", "broll", "caption_style", "audio_voice", "cta_end_frame"]},
                    "original_element": {"type": "string"},
                    "preserved_mechanic": {"type": "string"},
                    "proposed_brand_swap": {"type": "string"},
                    "default_mode": {"type": "string", "enum": ["ai_writes", "user_types", "upload", "generate"]},
                    "stay_behind": {"type": "boolean"},
                },
                "required": [
                    "slot_id",
                    "t_start",
                    "t_end",
                    "label",
                    "kind",
                    "original_element",
                    "preserved_mechanic",
                    "proposed_brand_swap",
                    "default_mode",
                    "stay_behind",
                ],
            },
        },
        "style_dna": {
            "type": "object",
            "properties": {
                "drawn": {"type": "string"},
                "colours": {"type": "string"},
                "finish": {"type": "string"},
                "avoid": {"type": "string"},
                "feel": {"type": "string"},
            },
            "required": ["drawn", "colours", "finish", "avoid", "feel"],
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
        "clone_mode",
        "swappable_slots",
        "style_dna",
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
        "virality_diagnosis": {
            "type": "object",
            "properties": {
                "viral_potential": {
                    "type": "string",
                    "enum": ["high_viral_potential", "needs_hook_or_format_fix", "low_viral_ceiling"],
                },
                "scroll_stop_0_3s_cause": {"type": "string"},
                "retention_engine": {"type": "string"},
                "share_save_trigger": {"type": "string"},
                "comment_dm_trigger": {"type": "string"},
                "primary_viral_bottleneck": {"type": "string"},
            },
            "required": [
                "viral_potential",
                "scroll_stop_0_3s_cause",
                "retention_engine",
                "share_save_trigger",
                "comment_dm_trigger",
                "primary_viral_bottleneck",
            ],
        },
        "competitor_gap": {
            "type": "object",
            "properties": {
                "closest_viral_benchmark": {"type": "string"},
                "what_competitor_does_better": {"type": "string"},
                "stealable_mechanic": {"type": "string"},
            },
            "required": [
                "closest_viral_benchmark",
                "what_competitor_does_better",
                "stealable_mechanic",
            ],
        },
        "constructive_rewrites": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "element": {"type": "string"},
                    "what_you_did": {"type": "string"},
                    "viral_upgrade_example": {"type": "string"},
                    "expected_metric_lift": {"type": "string"},
                },
                "required": [
                    "element",
                    "what_you_did",
                    "viral_upgrade_example",
                    "expected_metric_lift",
                ],
            },
        },
        "next_video_drill": {"type": "string"},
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
        "virality_diagnosis",
        "competitor_gap",
        "constructive_rewrites",
        "next_video_drill",
        "fix_instructions",
    ],
}


# ---------------------------------------------------------------------------
# URL Acquisition (`yt-dlp`)
# ---------------------------------------------------------------------------

def is_url(source: str | Path) -> bool:
    return isinstance(source, str) and bool(_URL_RE.match(source.strip()))


def yt_dlp_available() -> bool:
    return bool(audio_adapter.resolve_yt_dlp())


def fetch_video_url(url: str, out_dir: Path, *, timeout: int = 180) -> dict[str, Any]:
    """Download a public TikTok, YouTube Shorts, Instagram Reel, or X video via `yt-dlp`."""
    cleaned = str(url).strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise Refused(f"Invalid video URL: {cleaned}")
    ytdlp = audio_adapter.resolve_yt_dlp()
    if not ytdlp:
        raise Refused(
            "yt-dlp is required to download remote video URLs. Install with `brew install yt-dlp` or `pip install yt-dlp`, "
            "or pass a local MP4 file path."
        )
    dest_dir = Path(out_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    slug = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:12]
    tpl = str(dest_dir / f"source_{slug}.%(ext)s")
    ffmpeg_bin = audio_adapter.resolve_media_binary("ffmpeg")
    ffmpeg_args = ["--ffmpeg-location", str(Path(ffmpeg_bin).parent)] if ffmpeg_bin else []
    cmd = [
        ytdlp,
        "--no-playlist",
        *ffmpeg_args,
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


# The services that write down what is said, in the order in which they are taken: the first one whose key is set. Their prices are in
# the registry, so an Estimate can name them, and no other service ever takes the place of the one that was named.
_SCRIBES = (("elevenlabs", "scribe-v2", "ELEVENLABS_API_KEY", {"kind": "speech"}), ("openclips_api", "openclips-scribe", "OPENCLIPS_API_KEY", {"media_tool": "transcript"}))


def transcript_price(seconds: float) -> dict[str, Any] | None:
    """Which service would write down the speech of a film of this length, and what it costs. None when no key for one is set."""
    for provider, model, key, request in _SCRIBES:
        if env.get(key).strip():
            record = {"name": model, **yaml.safe_load(paths.registry_path().read_text(encoding="utf-8"))["models"][model]}
            cost = {"elevenlabs": elevenlabs, "openclips_api": openclips_api}[provider].cost(record, {**request, "seconds": seconds})
            return {"provider": provider, "model": model, "usd": cost["usd"], "record": record, "seconds": seconds}
    return None


class Bill:
    """What the paid requests of one read cost: `paid` is known, and nobody knows whether `unsure` was billed."""

    def __init__(self) -> None:
        self.paid = self.unsure = 0.0

    @contextlib.contextmanager
    def one(self, usd: float):
        """The block sends one paid request of about `usd`, and may put its true cost into the list that it gets. Only a clear no, or
        a request that never left, costs nothing."""
        cost = [float(usd)]
        try:
            yield cost
        except Exception as no:
            self.unsure += cost[0] if may_be_billed(no) else 0.0
            raise
        self.paid += cost[0]

    def on(self, no: Exception) -> None:
        """Write the bill on the error that ended the read."""
        no.spent_usd, no.unsure_usd = round(self.paid, 6), round(self.unsure, 6)


def transcribe_video_audio(
    video_path: Path,
    total_s: float,
    *,
    language: str = "",
    work_dir: Path | None = None,
    bill: Bill | None = None,
) -> dict[str, Any]:
    """Word-level speech transcription by the one service that `transcript_price` names. What it cost goes on the `bill`. Without a
    key it is skipped and costs nothing.
    """
    bill = bill or Bill()
    by = transcript_price(total_s)
    tmp_ctx = tempfile.TemporaryDirectory() if work_dir is None else None
    try:
        scratch = Path(work_dir).resolve() if work_dir is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
        scratch.mkdir(parents=True, exist_ok=True)
        audio_mp3 = scratch / "asr_audio.mp3"
        try:
            audio_adapter._run_ffmpeg(
                ["-y", "-loglevel", "error", "-i", str(video_path), "-vn", "-map_metadata", "-1", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(audio_mp3)],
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

        asr_errors: list[str] = []

        def _words(transcript: dict[str, Any]) -> list[dict[str, Any]]:
            return [
                {"word": str(w.get("word") or w.get("text") or "").strip(), "start": float(w.get("start") or 0.0), "end": float(w.get("end") or 0.0)}
                for w in (transcript.get("words") or [])
                if isinstance(w, dict) and str(w.get("word") or w.get("text") or "").strip()
            ]

        if by is not None:
            sound = {"file": audio_mp3.name, "sha256": hashlib.sha256(audio_mp3.read_bytes()).hexdigest()}
            spoken = {"language": language.split("-")[0].lower()} if language else {}
            try:
                with bill.one(by["usd"]):
                    if by["provider"] == "elevenlabs":
                        handle = elevenlabs.submit(by["record"], {"kind": "speech", "model": "scribe_v2", "audio": sound, **spoken}, scratch)
                        tr, name = handle.get("transcript") or {}, "elevenlabs_scribe"
                    else:   # the length goes along, so that the price that is checked before it is sent is the one that was approved
                        handle = openclips_api.submit(by["record"], {"media_tool": "transcript", "audio": sound, "seconds": by["seconds"], **spoken}, scratch)
                        out_json, name = scratch / "openclips_transcript.json", "openclips_scribe"
                        for _ in range(30):
                            got = openclips_api.collect(by["record"], handle, out_json)
                            if got.get("state") == "failed" or got.get("state") == "done" and out_json.is_file():
                                break
                            time.sleep(1.5)
                        if got.get("state") != "done" or not out_json.is_file():   # it was ordered, and no words came
                            raise RuntimeError(got.get("error") or "the transcript did not come")
                        tr = json.loads(out_json.read_text(encoding="utf-8"))
                return _summarize_speech(str(tr.get("text") or ""), _words(tr), total_s, provider=name)
            except Exception as exc:
                asr_errors.append(f"{by['provider']}: {exc}")

        if asr_errors:
            err_msg = "; ".join(asr_errors)
            return {
                "provider": "none",
                "has_speech": False,
                "error": err_msg,
                "skipped_reason": f"ASR provider error(s): {err_msg}",
                "clean_transcript": "",
                "word_count": 0,
                "wpm": 0.0,
                "words_timed": [],
            }

        return {
            "provider": "none",
            "has_speech": False,
            "skipped_reason": "No ASR API key configured (OPENCLIPS_API_KEY).",
            "clean_transcript": "",
            "word_count": 0,
            "wpm": 0.0,
            "words_timed": [],
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def _stem_acoustic_summary(stems_measured: dict[str, dict[str, Any]], ratios: dict[str, float | None]) -> dict[str, Any]:
    """Compute lightweight BPM, F0 vocal register, SFX event count, and audio archetype from separated stems."""
    import wave as _wave
    import numpy as _np

    def _read_mono(wav_path: Path) -> tuple[Any, int] | None:
        if not wav_path.is_file():
            return None
        try:
            with _wave.open(str(wav_path), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                raw = wf.readframes(wf.getnframes())
            arr = _np.frombuffer(raw, dtype=_np.int16).astype(_np.float32) / 32768.0
            if ch > 1 and arr.size >= ch:
                arr = arr.reshape(-1, ch).mean(axis=1)
            return arr, sr
        except Exception:
            return None

    bpm_val: float | None = None
    bgm_file = Path(str((stems_measured.get("bgm") or {}).get("file") or ""))
    bgm_read = _read_mono(bgm_file) if bgm_file.suffix.lower() == ".wav" else None
    if bgm_read is not None:
        arr, sr = bgm_read
        if arr.size >= sr * 3:
            hop = 512
            n_f = arr.size // hop
            env_b = _np.sqrt(_np.mean(arr[: n_f * hop].reshape(n_f, hop) ** 2, axis=1))
            flux = _np.maximum(0.0, _np.diff(env_b, prepend=env_b[0]))
            if float(_np.max(flux)) >= 1e-4:
                flux = flux - _np.mean(flux)
                ac = _np.correlate(flux, flux, mode="full")[n_f - 1:]
                fps_b = sr / float(hop)
                lo = max(1, int(round(fps_b * 60.0 / 164.0)))
                hi = min(ac.size - 1, int(round(fps_b * 60.0 / 72.0)))
                if hi > lo:
                    best = lo + int(_np.argmax(ac[lo:hi + 1]))
                    bpm_val = round(60.0 * fps_b / float(best), 1)

    vocal_reg = "unknown"
    spk_file = Path(str((stems_measured.get("speaker") or {}).get("file") or ""))
    spk_read = _read_mono(spk_file) if spk_file.suffix.lower() == ".wav" else None
    if spk_read is not None:
        arr, sr = spk_read
        flen, hop = int(sr * 0.04), int(sr * 0.02)
        min_l, max_l = int(sr / 340.0), int(sr / 75.0)
        f0s: list[float] = []
        for st in range(0, max(0, arr.size - flen), hop):
            seg = arr[st:st + flen]
            if float(_np.sqrt(_np.mean(seg * seg))) < 0.015:
                continue
            seg = seg - float(_np.mean(seg))
            ac = _np.correlate(seg, seg, mode="full")[flen - 1:]
            if ac[0] <= 1e-9 or max_l <= min_l:
                continue
            sub = ac[min_l:min(max_l, ac.size)]
            if sub.size and float(_np.max(sub)) / float(ac[0]) >= 0.42:
                f0s.append(sr / float(min_l + int(_np.argmax(sub))))
        if len(f0s) >= 5:
            med_f0 = float(_np.median(f0s))
            vocal_reg = "female_bright" if med_f0 >= 175.0 else ("male_warm" if med_f0 <= 145.0 else "mid_androgynous")

    sfx_count = 0
    sfx_file = Path(str((stems_measured.get("sfx") or {}).get("file") or ""))
    sfx_read = _read_mono(sfx_file) if sfx_file.suffix.lower() == ".wav" else None
    if sfx_read is not None:
        arr, sr = sfx_read
        hop = max(1, int(sr * 0.025))
        n_f = arr.size // hop
        if n_f > 0:
            rms_f = _np.sqrt(_np.mean(arr[: n_f * hop].reshape(n_f, hop) ** 2, axis=1))
            active = (20.0 * _np.log10(_np.maximum(rms_f, 1e-6))) >= -30.0
            in_run = False
            gap = 0
            for flag in active:
                if flag:
                    if not in_run:
                        sfx_count += 1
                        in_run = True
                    gap = 0
                elif in_run:
                    gap += 1
                    if gap > 6:
                        in_run = False

    spk_lufs = (stems_measured.get("speaker") or {}).get("integrated_lufs")
    bgm_lufs = (stems_measured.get("bgm") or {}).get("integrated_lufs")
    has_spk = isinstance(spk_lufs, (int, float)) and float(spk_lufs) > -42.0
    has_bgm = isinstance(bgm_lufs, (int, float)) and float(bgm_lufs) > -48.0
    if has_spk and has_bgm:
        archetype = "voice_over_music"
    elif has_spk:
        archetype = "voice_plus_sfx_only"
    elif has_bgm:
        archetype = "music_plus_foley"
    else:
        archetype = "ambient_or_silent"

    return {
        "bpm": bpm_val,
        "vocal_register": vocal_reg,
        "sfx_events_count": sfx_count,
        "archetype": archetype,
        "voice_to_bgm_db": ratios.get("voice_to_bgm_db"),
        "sfx_to_voice_db": ratios.get("sfx_to_voice_db"),
    }


def _mixed_audio_bpm(band_power: Any, fps: float, *, bpm_range: tuple[float, float] = (40.0, 240.0)) -> float | None:
    """Estimate a dominant pulse from mixed frame powers in full-scale squared units.

    Each frequency band gets a vote. Demand repeating onsets through both
    halves of the clip. Weak, competing or speech-like irregular peaks are
    insufficient evidence of musical meter. No stem separation is implied.
    """
    import numpy as np

    power = np.asarray(band_power, dtype=float)
    if power.ndim != 2 or not power.size or not np.isfinite(power).all() or power.min() < 0:
        return None
    n = len(power) - 1
    if not np.isfinite(fps) or fps <= 0 or n < 3 * fps or n < 6:
        return None
    duration = n / fps
    size = 1 << (8 * n - 1).bit_length()  # Zero-pad for linear correlation and finer frequency bins.
    hz = np.fft.rfftfreq(size, 1 / fps)
    # At least six cycles, with enough frames to resolve each onset.
    search = (hz >= max(6 / duration, bpm_range[0] / 60)) & (hz <= min(fps / 4, bpm_range[1] / 60))
    rates = hz[search]
    if not rates.size:
        return None
    lags = fps / rates[:, None] * np.arange(1, 4)
    envelopes = np.sqrt(power.T)
    floor = max(.0003, .01 * envelopes.max())
    candidates: list[tuple[float, float, float]] = []
    for env in envelopes:
        flux = np.maximum(0, np.diff(env))
        cap = np.quantile(flux, .98)
        if cap <= max(floor, .06 * np.quantile(env, .97)):
            continue  # Reject steady tones, leakage and negligible transients.
        flux = np.minimum(flux, cap)
        spectrum = np.abs(np.fft.rfft(flux - flux.mean(), size))
        ac = np.fft.irfft(spectrum**2)[:n]
        if ac[0] <= 0:
            continue
        # Demand phase concentration and repetition at one, two and three periods.
        corr = np.interp(lags, np.arange(n), ac / ac[0]) * n / (n - lags)
        scores = spectrum[search] / flux.sum() * corr.mean(axis=1)
        scores[corr.min(axis=1) < .08] = 0
        i = scores.argmax()
        # Demand stronger periodicity on short clips where chance matches are common.
        if scores[i] < max(.06, 2.35 / duration):
            continue
        rate = rates[i]
        if np.any(scores[np.abs(rates - rate) > 1 / duration] >= .8 * scores[i]):
            continue
        # Correct FFT bin rounding using phase drift. Require support across both halves.
        vec = flux * np.exp(2j * np.pi * rate * np.arange(n) / fps)
        cross = vec[:n // 2].sum().conjugate() * vec[n // 2:].sum()
        if cross.real < (.065 * flux.sum())**2:
            continue
        bpm = 60 * (rate - np.angle(cross) / (np.pi * duration))
        candidates.append((scores[i], bpm, cap))
    if not candidates:
        return None
    score, bpm, cap = max(candidates)
    if any(s >= .75 * score and c >= .3 * cap and abs(b - bpm) > .025 * bpm for s, b, c in candidates):
        return None  # Competing pulses, including half/double-time ambiguity.
    return round(float(bpm), 1) if bpm_range[0] <= bpm <= bpm_range[1] else None


def _level_shape(audio: dict[str, Any]) -> list[float] | None:
    """Only eight bounded relative levels can travel to a new story."""
    profile = audio.get("relative_levels_db")
    if (isinstance(profile, list) and len(profile) == 8
            and all(type(v) in (int, float) and -60 <= v <= 10 for v in profile)):
        return [round(v, 1) for v in profile]
    return None


def _extract_local_audio_dna(video_path: Path, out_dir: Path) -> dict[str, Any]:
    """Extract $0.00 local acoustic Audio DNA via FFmpeg + numpy spectral analysis (zero extra API keys)."""
    import wave as _wave
    import numpy as _np

    dna_dir = Path(out_dir).resolve()
    dna_dir.mkdir(parents=True, exist_ok=True)
    try:
        # PCM is an intermediate, never a reusable Reference asset.
        with tempfile.TemporaryDirectory(dir=dna_dir) as scratch:
            mono_wav = Path(scratch) / "mono.wav"
            audio_adapter._run_ffmpeg(
                ["-y", "-loglevel", "error", "-i", str(video_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(mono_wav)],
                timeout=90,
            )
            with _wave.open(str(mono_wav), "rb") as wf:
                sr = wf.getframerate()
                raw = wf.readframes(wf.getnframes())
        arr = _np.frombuffer(raw, dtype=_np.int16).astype(_np.float32) / 32768.0
    except Exception as exc:
        return {"enabled": False, "source": "local_ffmpeg_spectral", "estimated_usd": 0.0, "skipped_reason": f"local audio extract failed: {exc}"}

    if arr.size < max(1, int(sr * 0.25)):
        return {
            "enabled": True,
            "source": "local_ffmpeg_spectral",
            "model": "local-ffmpeg-spectral",
            "estimated_usd": 0.0,
            "stems": {},
            "ratios_db": {"voice_to_bgm_db": None, "sfx_to_voice_db": None, "sfx_to_bgm_db": None},
            "bpm": None,
            "vocal_register": "unknown",
            "sfx_events_count": 0,
            "archetype": "ambient_or_silent",
            "voice_to_bgm_db": None,
            "sfx_to_voice_db": None,
        }

    # Spectral band separation (speech 300-3400 Hz, bass/bgm < 260 Hz, transient/sfx > 3600 Hz)
    win = 1024
    hop = 512
    n_frames = max(1, (arr.size - win) // hop + 1)
    freqs = _np.fft.rfftfreq(win, d=1.0 / float(sr))
    bass_mask = (freqs >= 35.0) & (freqs < 260.0)
    voice_mask = (freqs >= 300.0) & (freqs <= 3400.0)
    sfx_mask = freqs > 3600.0
    hann = _np.hanning(win).astype(_np.float32)

    bass_e = _np.zeros(n_frames, dtype=_np.float32)
    voice_e = _np.zeros(n_frames, dtype=_np.float32)
    sfx_e = _np.zeros(n_frames, dtype=_np.float32)
    # Reuse the existing FFT. Separating bass and transients helps when a
    # foreground speaker masks the pulse in the full-band energy envelope.
    cuts = _np.unique(_np.searchsorted(freqs, (30, 100, 250, 500, 1000, 2000, 3000, 4000)))
    cuts = cuts[cuts < freqs.size]
    beat_power = _np.empty((n_frames, cuts.size), dtype=_np.float32)
    for idx in range(n_frames):
        st = idx * hop
        seg = arr[st:st + win]
        if seg.size < win:
            seg = _np.pad(seg, (0, win - seg.size))
        spec = _np.abs(_np.fft.rfft(seg * hann)) ** 2
        bass_e[idx] = float(_np.mean(spec[bass_mask])) if _np.any(bass_mask) else 0.0
        voice_e[idx] = float(_np.mean(spec[voice_mask])) if _np.any(voice_mask) else 0.0
        sfx_e[idx] = float(_np.mean(spec[sfx_mask])) if _np.any(sfx_mask) else 0.0
        beat_power[idx] = _np.add.reduceat(spec, cuts)

    voice_db = 10.0 * math.log10(max(float(_np.mean(voice_e)), 1e-12))
    bgm_db = 10.0 * math.log10(max(float(_np.mean(bass_e)), 1e-12))
    sfx_db = 10.0 * math.log10(max(float(_np.mean(sfx_e)), 1e-12))
    ratios: dict[str, float | None] = {
        "voice_to_bgm_db": round(voice_db - bgm_db, 2),
        "sfx_to_voice_db": round(sfx_db - voice_db, 2),
        "sfx_to_bgm_db": round(sfx_db - bgm_db, 2),
    }

    bpm_val = _mixed_audio_bpm(beat_power / (win * _np.sum(hann**2) / 2), sr / hop)
    # A coarse level change can be repeated without carrying any words,
    # voice identity, waveform or soundtrack into the Board.
    power = float(_np.mean(arr * arr))
    levels = [round(max(-60.0, 10 * math.log10(max(1e-10, float(_np.mean(x * x)) / power))), 1)
              for x in _np.array_split(arr, 8)] if power >= 1e-8 else None

    # Vocal pitch register (F0 via short-frame autocorrelation)
    vocal_reg = "unknown"
    flen_f0, hop_f0 = int(sr * 0.04), int(sr * 0.02)
    min_l, max_l = int(sr / 340.0), int(sr / 75.0)
    f0s: list[float] = []
    for st in range(0, max(0, arr.size - flen_f0), hop_f0):
        seg = arr[st:st + flen_f0]
        if float(_np.sqrt(_np.mean(seg * seg))) < 0.015:
            continue
        seg = seg - float(_np.mean(seg))
        ac = _np.correlate(seg, seg, mode="full")[flen_f0 - 1:]
        if ac[0] <= 1e-9 or max_l <= min_l:
            continue
        sub = ac[min_l:min(max_l, ac.size)]
        if sub.size and float(_np.max(sub)) / float(ac[0]) >= 0.42:
            f0s.append(float(sr) / float(min_l + int(_np.argmax(sub))))
    if len(f0s) >= 5:
        med_f0 = float(_np.median(f0s))
        vocal_reg = "female_bright" if med_f0 >= 175.0 else ("male_warm" if med_f0 <= 145.0 else "mid_androgynous")

    # High-band transient spike count as SFX proxy
    sfx_count = 0
    sfx_flux = _np.maximum(0.0, _np.diff(_np.sqrt(_np.maximum(sfx_e, 0.0)), prepend=0.0))
    med_flux = float(_np.median(sfx_flux))
    thr = max(med_flux * 4.5, 1e-3)
    in_run = False
    gap = 0
    for val in sfx_flux:
        if float(val) >= thr:
            if not in_run:
                sfx_count += 1
                in_run = True
            gap = 0
        elif in_run:
            gap += 1
            if gap > 5:
                in_run = False

    overall_rms = float(_np.sqrt(_np.mean(arr * arr)))
    has_voice = overall_rms >= 0.01 and (len(f0s) >= 5 or voice_db > bgm_db - 6.0)
    has_bgm = overall_rms >= 0.01 and (bgm_db > voice_db - 18.0)
    if overall_rms < 0.005:
        archetype = "ambient_or_silent"
    elif has_voice and has_bgm:
        archetype = "voice_over_music"
    elif has_voice:
        archetype = "voice_plus_sfx_only"
    else:
        archetype = "music_plus_foley"

    return {
        "enabled": True,
        "source": "local_ffmpeg_spectral",
        "model": "local-ffmpeg-spectral",
        "estimated_usd": 0.0,
        "stems": {},
        "ratios_db": ratios,
        "bpm": bpm_val,
        "relative_levels_db": levels,
        "vocal_register": vocal_reg,
        "sfx_events_count": sfx_count,
        "archetype": archetype,
        "voice_to_bgm_db": ratios["voice_to_bgm_db"],
        "sfx_to_voice_db": ratios["sfx_to_voice_db"],
    }


def _separation_usd(seconds: float) -> float:
    return round((float(seconds) / 60.0) * 0.05, 4)


def extract_deep_audio_dna(video_path: Path, out_dir: Path, *, allow_external: bool = False, bill: Bill | None = None) -> dict[str, Any]:
    """Extract Audio DNA cleanly without requiring extra keys.

    Single-key (`OPENCLIPS_API_KEY`) and zero-key setups automatically use the `$0.00` local
    FFmpeg + numpy spectral analyzer (`local_ffmpeg_spectral`). Optional developer BYOK stem
    separation (`byteplus.seed_audio_separate`) runs only when `allow_external=True` and
    `BYTEPLUS_API_KEY` is explicitly configured.
    """
    if not allow_external or not env.get("BYTEPLUS_API_KEY").strip():
        return _extract_local_audio_dna(video_path, out_dir)
    dna_dir = Path(out_dir).resolve()
    dna_dir.mkdir(parents=True, exist_ok=True)
    full_mp3 = dna_dir / "full_mix.mp3"
    audio_adapter._run_ffmpeg(
        ["-y", "-loglevel", "error", "-i", str(video_path), "-vn", "-map_metadata", "-1", "-ac", "2", "-ar", "48000", "-b:a", "192k", str(full_mp3)],
        timeout=90,
    )
    seconds = video_engine.probe_video(Path(video_path)).get("duration_s") or 0.0
    try:
        with (bill or Bill()).one(_separation_usd(seconds)) as cost:
            sep = byteplus.seed_audio_separate(full_mp3, dna_dir)
            cost[0] = float(sep.get("estimated_usd") or cost[0])
    except Exception:
        return _extract_local_audio_dna(video_path, out_dir)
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
    acoustic = _stem_acoustic_summary(stems_measured, ratios)
    return {
        "enabled": True,
        "source": "byteplus_seed_audio_byok",
        "model": sep.get("model"),
        "estimated_usd": sep.get("estimated_usd", 0.0),
        "stems": stems_measured,
        "ratios_db": ratios,
        **acoustic,
    }


def _measure_camera_optical_flow(
    video_path: Path, sample_fps: float = 2.0, *, cuts: list[float] | None = None,
) -> dict[str, Any] | None:
    """$0 OpenCV dense optical-flow camera motion, jitter & static-frame telemetry."""
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]
    except Exception:
        return None
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return None
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        step = max(1, int(round(fps / max(0.5, sample_fps))))
        prev_gray = None
        mags: list[float] = []
        pans_x: list[float] = []
        pans_y: list[float] = []
        whips: list[dict[str, float]] = []
        static_count = 0
        pairs = 0
        idx = 0
        cut_samples = {math.ceil(round(t * fps) / step) * step for t in cuts or []}
        while cap.grab():
            if idx % step == 0:
                ret, frame = cap.retrieve()
                if not ret:
                    break
                h, w = frame.shape[:2]
                tw = 240
                th = max(64, int(round(h * (tw / max(w, 1)))))
                small = cv2.resize(frame, (tw, th))
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                if prev_gray is not None and idx not in cut_samples:
                    flow = cv2.calcOpticalFlowFarneback(
                        prev_gray, gray, None, 0.5, 3, 15, 3, 5, 1.2, 0
                    )
                    fx, fy = flow[..., 0], flow[..., 1]
                    mag = np.sqrt(fx * fx + fy * fy)
                    mean_mag = float(np.mean(mag))
                    mags.append(mean_mag)
                    pans_x.append(float(np.median(fx)))
                    pans_y.append(float(np.median(fy)))
                    pairs += 1
                    if mean_mag < 0.35:
                        static_count += 1
                    if mean_mag > 9.0 and len(whips) < 12:
                        whips.append({"t_s": round(idx / max(fps, 1.0), 1), "flow_px": round(mean_mag, 2)})
                prev_gray = gray
            idx += 1
    finally:
        cap.release()
    if not pairs:
        return None
    mean_m = float(np.mean(mags))
    p90_m = float(np.percentile(mags, 90))
    jitter = float(np.mean(np.abs(np.diff(pans_x)) + np.abs(np.diff(pans_y)))) if len(pans_x) > 1 else 0.0
    static_pct = round((static_count / pairs) * 100.0, 1)
    if static_pct >= 65.0:
        cam_style = "static_tripod_or_screencast"
    elif jitter > 2.2:
        cam_style = "high_energy_handheld_or_rapid_cuts"
    elif mean_m >= 1.5:
        cam_style = "cinematic_controlled_motion"
    else:
        cam_style = "gentle_lock_or_talking_head"
    return {
        "sampled_pairs": pairs,
        "sample_interval_s": round(step / fps, 4),
        "sample_width_px": tw,
        "mean_flow_px": round(mean_m, 2),
        "p90_flow_px": round(p90_m, 2),
        "jitter_index": round(jitter, 2),
        "static_frame_pct": static_pct,
        "whip_spikes": whips,
        "camera_style": cam_style,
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
    if tp is not None and float(tp) > -1.0:
        flags.append({
            "code": "clipping_true_peak",
            "severity": "p0_blocker",
            "detail": f"Audio exceeds safe peak ceiling at {tp} dBTP (limit <= -1.0 dBTP).",
        })
    cc = telemetry.get("classified_cuts")
    if isinstance(cc, dict) and int(cc.get("flash_count") or 0) > 0:
        flash_ts = [e.get("t_s") for e in (cc.get("events") or ()) if isinstance(e, dict) and e.get("kind") == "flash"][:6]
        flags.append({
            "code": "flash_frames_detected",
            "severity": "p1_high",
            "detail": f"Detected {cc['flash_count']} brief luminance flash(es) at {flash_ts}s — inspect contact sheets around those timestamps.",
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
    # Speech-fill ceiling (from audit-video-realtime: >0.97 risks clipped final word)
    sp_end = speech.get("speech_end_s")
    if speech.get("has_speech") and sp_end is not None and dur >= 5.0:
        fill_ratio = round(float(sp_end) / max(0.1, dur), 3)
        if fill_ratio > 0.97:
            flags.append({
                "code": "speech_cutoff_risk",
                "severity": "p1_major",
                "detail": f"Speech fills {fill_ratio * 100:.1f}% of runtime (ends at {sp_end}s / {dur}s > 97% ceiling) — risk of clipped final word on IG/TikTok.",
            })
    # Voice-to-BGM masking check from 3-stem Audio DNA (catches music louder than voiceover)
    adna = telemetry.get("audio_dna")
    if isinstance(adna, dict) and adna.get("enabled") and int(speech.get("word_count") or 0) >= 10:
        v2b = adna.get("voice_to_bgm_db")
        if v2b is None and isinstance(adna.get("ratios_db"), dict):
            v2b = adna["ratios_db"].get("voice_to_bgm_db")
        if v2b is not None and adna.get("source") == "byteplus_seed_audio_byok" and float(v2b) < 2.0:
            flags.append({
                "code": "voice_masked_by_bgm",
                "severity": "p1_major",
                "detail": f"3-stem mix shows voice_to_bgm={v2b} dB (target >= +4.0 dB) — music masks narration on phone speakers.",
            })
    # Dense optical-flow static-screen check
    cam = telemetry.get("camera_motion")
    if isinstance(cam, dict) and dur >= 30.0 and float(cam.get("static_frame_pct") or 0.0) >= 50.0:
        flags.append({
            "code": "high_static_screen_share",
            "severity": "p2_polish",
            "detail": f"Optical flow measured {cam['static_frame_pct']}% static frames (mean_flow={cam.get('mean_flow_px')}px) — add punch-ins or B-roll motion.",
        })
    return flags


def _classify_aspect(width: int, height: int) -> str:
    """Classify pixel dimensions into canonical display aspect ratios."""
    if width <= 0 or height <= 0:
        return "1:1"
    ratio = width / float(height)
    candidates = (
        (16.0 / 9.0, "16:9"),
        (9.0 / 16.0, "9:16"),
        (4.0 / 3.0, "4:3"),
        (3.0 / 4.0, "3:4"),
        (4.0 / 5.0, "4:5"),
        (1.0, "1:1"),
    )
    nearest_ratio, label = min(candidates, key=lambda item: abs(ratio - item[0]))
    if abs(ratio - nearest_ratio) <= 0.06:
        return label
    return "9:16" if height > width else "16:9"


def measure_video_telemetry(
    video_path: Path,
    *,
    transcribe: bool = True,
    deep_audio: bool = False,
    allow_external_deep_audio: bool = False,
    language: str = "",
    work_dir: Path | None = None,
    contact_sheets_dir: Path | None = None,
    cue_region: list[float] | None = None,
    move: dict[str, Any] | None = None,
    turns_dir: Path | None = None,
    bill: Bill | None = None,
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

    # Layer-1 CV precision suite ($0 local): rational FPS, classified cuts, visual look, energy, caption band
    rational_info: dict[str, Any] = {}
    sampled_frames = []
    classified_cuts: dict[str, Any] | None = None
    visual_look: dict[str, Any] | None = None
    motion_energy: dict[str, Any] | None = None
    caption_band: dict[str, Any] | None = None
    framing: dict[str, Any] = {}
    try:
        rational_info = video_measure.probe_rational_fps(src)
    except Exception:
        rational_info = {}
    try:
        cv_cuts = video_measure.detect_classified_cuts(
            src, samples=sampled_frames, **({"cue_region": cue_region} if cue_region is not None else {}))
        if cv_cuts.get("frame_count", 0) >= 2:
            classified_cuts = {
                "hard_count": cv_cuts["hard_count"],
                "soft_count": cv_cuts["soft_count"],
                "flash_count": cv_cuts["flash_count"],
                "fast_count": cv_cuts["fast_count"],
                "events": cv_cuts["all_events"][:80],
            }
    except Exception as exc:
        if cue_region is not None:
            raise ValueError(f"Could not measure cue_region. {exc}") from exc
        cv_cuts = None
        sampled_frames.clear()
    if cue_region is not None and not (cv_cuts or {}).get("cue_changes"):
        raise ValueError("No frames could be decoded for cue_region.")
    try:
        if sampled_frames:
            sampled_fps = float(cv_cuts.get("fps") or 30.0)
        else:
            sampled_frames, sampled_fps = video_measure._sample_video_frames(src, max_samples=24)
        if sampled_frames:
            visual_look = video_measure.measure_look_from_frames(sampled_frames)
            motion_energy = video_measure.measure_motion_energy_from_frames(sampled_frames)
            step_s = (dur / max(1, len(sampled_frames))) if dur > 0 else (1.0 / max(1.0, sampled_fps))
            sample_ts = [round(i * step_s, 2) for i in range(len(sampled_frames))]
            framing, caption_band = video_measure.measure_overlay_geometry(sampled_frames)
            if not caption_band:
                caption_band = video_measure.estimate_caption_band(sampled_frames, sample_times_s=sample_ts)
            if isinstance(caption_band, dict) and caption_band.get("detected"):
                cb_top, cb_bot = caption_band.get("y_top_pct"), caption_band.get("y_bottom_pct")
                if cb_top is None or not cb_bot or (float(cb_bot) - float(cb_top)) > 15.0:
                    caption_band = {
                        "detected": False,
                        "region": "none",
                        "y_top_pct": None,
                        "y_bottom_pct": None,
                        "median_line_height_px": 0,
                        "switch_times_s": [],
                    }
    except Exception:
        pass
    del sampled_frames

    if isinstance(cv_cuts, dict) and cv_cuts.get("frame_count", 0) >= 2 and dur <= 300.0:
        raw_cuts = [float(c) for c in (cv_cuts.get("cut_timestamps") or []) if 0.25 < float(c) < max(0.3, dur - 0.25)]
    else:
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
            transcribe_video_audio(src, dur, language=language, work_dir=scratch / "asr", bill=bill)
            if (transcribe and measured.get("has_audio"))
            else {"provider": "skipped", "has_speech": False, "clean_transcript": "", "word_count": 0, "wpm": 0.0, "words_timed": []}
        )
        audio_dna = (
            extract_deep_audio_dna(src, scratch / "audio_dna", allow_external=allow_external_deep_audio, bill=bill)
            if measured.get("has_audio")
            else None
        )
        camera_motion = _measure_camera_optical_flow(src, cuts=raw_cuts) if dur > 0 else None
        contact_sheets: list[str] = []
        if contact_sheets_dir is not None and dur > 0:
            try:
                step_s = 0.25 if dur <= 18.0 else max(0.5, round(dur / 48.0, 2))
                grid = video_engine.build_transcript_grid(
                    src,
                    Path(contact_sheets_dir),
                    words=speech.get("words_timed") or None,
                    every_s=step_s,
                    cols=4,
                    rows=3,
                    cell_w=420,
                )
                contact_sheets = list(grid.get("files") or ())
            except Exception:
                contact_sheets = []
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()

    w, h = int(measured.get("width") or 0), int(measured.get("height") or 0)
    aspect = _classify_aspect(w, h)
    turned = turns.inside(src, Path(turns_dir), dur) if turns_dir is not None and dur > 0 else {}
    moving = film_pace.inside(src, raw_cuts, dur) if turns_dir is not None and dur > 0 else {}
    if move is not None:
        left, top, wide, high = move["box"]
        moved = video_measure.measure_motion_curve(src, move["from_s"], move["to_s"] - move["from_s"],
                                                   (round(left * w), round(top * h), round(wide * w), round(high * h)))
        turned["move"] = {**move, "moves": moved["moves"]}
    sp_end_val = speech.get("speech_end_s")
    if speech.get("has_speech") and sp_end_val is not None and dur > 0:
        speech = {
            **speech,
            "speech_fill_ratio": round(float(sp_end_val) / dur, 3),
            "cutoff_risk_gt_097": bool(float(sp_end_val) / dur > 0.97),
        }
    out: dict[str, Any] = {
        "file": str(src),
        "filename": src.name,
        "duration_s": round(dur, 2),
        "width": w,
        "height": h,
        "aspect": aspect,
        "fps": round(float(measured.get("fps") or 0.0), 2),
        "fps_rational": rational_info.get("fps_rational") or (f"{round(float(measured.get('fps') or 30))}/1"),
        "frame_count": int(rational_info.get("frame_count") or round(dur * float(measured.get("fps") or 30.0))),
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
        **({"classified_cuts": classified_cuts} if classified_cuts is not None else {}),
        **({"cue_changes": cv_cuts["cue_changes"]} if cue_region is not None else {}),
        **({"visual_look": visual_look} if visual_look is not None else {}),
        **({"motion_energy": motion_energy} if motion_energy is not None else {}),
        **({"camera_motion": camera_motion} if camera_motion is not None else {}),
        **({"framing": framing} if framing else {}),
        **({"caption_band": caption_band} if caption_band is not None else {}),
        "black_spans": measured.get("black_spans") or [],
        "dim_spans": measured.get("dim_spans") or [],
        "freeze_spans": freezes,
        "audio_silence": silence,
        "speech": speech,
        **({"turns": turned["turns"]} if turned.get("turns") else {}),
        **({"turns_strip": turned["strip"]} if turned.get("strip") else {}),
        **({"turns_unread": turned["unread"]} if turned.get("unread") else {}),
        **({"move": turned["move"]} if turned.get("move") else {}),
        **({"movement": moving["movement"]} if moving.get("movement") else {}),
        **({"movement_unread": moving["unread"]} if moving.get("unread") else {}),
        **({"audio_dna": audio_dna} if audio_dna is not None else {}),
        **({"contact_sheets": contact_sheets, "contact_sheet_step_s": step_s} if contact_sheets else {}),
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
        fill_note = f", speech_fill={sp.get('speech_fill_ratio')}" if sp.get("speech_fill_ratio") is not None else ""
        lines.append(
            f"ASR Transcript ({sp.get('provider')}): words={sp.get('word_count')}, WPM={sp.get('wpm')}, "
            f"first_word={sp.get('speech_start_s')}s, last_word={sp.get('speech_end_s')}s{fill_note}, "
            f"max_gap={sp.get('max_internal_gap_s')}s, hook_0_3s={sp.get('hook_0_3s_text')!r}"
        )
        lines.append(f"Full verbatim transcript: {str(sp.get('clean_transcript') or '')[:1800]!r}")
    else:
        lines.append(
            f"ASR Transcript ({sp.get('provider', 'none')}): no speech detected or ASR skipped "
            "(rely on your native audio hearing of the video track)."
        )
    cc = telemetry.get("classified_cuts")
    if isinstance(cc, dict):
        lines.append(
            f"Cut Breakdown: hard={cc.get('hard_count', 0)}, soft_punch_in={cc.get('soft_count', 0)}, "
            f"flash_rejected={cc.get('flash_count', 0)}, fast_whip_rejected={cc.get('fast_count', 0)}"
        )
    if telemetry.get("turns"):
        lines.append("Turns (Measured, also inside shots): " + "; ".join(
            f"{turn['from_s']}-{turn['to_s']}s {'+'.join(turn['what'])} at {turn['where']}" for turn in telemetry["turns"][:40]))
    vl = telemetry.get("visual_look")
    if isinstance(vl, dict) and vl.get("frames"):
        lines.append(
            f"Visual Look (Measured): polarity={vl.get('surface_polarity')}, luma={vl.get('luma')}, "
            f"contrast={vl.get('contrast')}, sat={vl.get('saturation')}, warmth={vl.get('warmth')}, "
            f"dominant_hexes={vl.get('dominant_hexes')}"
        )
    cb = telemetry.get("caption_band")
    if isinstance(cb, dict) and cb.get("detected"):
        lines.append(
            f"Caption Band (Pixel-Measured): region={cb.get('region')}, y={cb.get('y_top_pct')}-{cb.get('y_bottom_pct')}%, "
            f"line_height={cb.get('median_line_height_px')}px, switches={cb.get('switch_times_s', [])[:12]}"
        )
    cam = telemetry.get("camera_motion")
    if isinstance(cam, dict):
        lines.append(
            f"Camera Optical Flow ($0 CV): style={cam.get('camera_style')}, mean_flow={cam.get('mean_flow_px')}px, "
            f"p90_flow={cam.get('p90_flow_px')}px, jitter={cam.get('jitter_index')}, "
            f"static_frames={cam.get('static_frame_pct')}%, whip_spikes={len(cam.get('whip_spikes') or [])}"
        )
    adna = telemetry.get("audio_dna")
    if isinstance(adna, dict) and adna.get("enabled"):
        lines.append(
            f"Audio DNA ({adna.get('source', 'spectral')}): ratios={json.dumps(adna.get('ratios_db'))}, "
            f"archetype={adna.get('archetype')}, bpm={adna.get('bpm')}, "
            f"vocal_register={adna.get('vocal_register')}, sfx_events={adna.get('sfx_events_count')}"
        )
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


def _compare_measurements(draft: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
    """Compare available draft observations with the primary Reference, without loading it."""
    delta = {}
    for section, keys in (
        ("primary_reference", ("duration_s",)),
        ("blueprint", ("cuts_per_min", "median_shot_s", "max_static_hold_s")),
        ("framing", ("split_y", "median_eye_y_pct")),
        ("caption_band", ("y_top_pct", "y_bottom_pct")),
        ("camera_motion", ("mean_flow_px", "static_frame_pct")),
        ("audio_dna", ("integrated_lufs", "lra", "bpm")),
    ):
        reference = doc.get(section)
        if not isinstance(reference, dict):
            continue
        for key in keys:
            target = reference.get(key)
            value = (draft.get(section) or {}).get(key, draft.get(key))
            if not isinstance(target, (float, int)) or isinstance(target, bool):
                continue
            delta[key] = {"reference": target, "draft": value}
            if isinstance(value, (float, int)):
                delta[key]["difference"] = round(value - target, 4)
    src = doc.get("audio_dna")
    mix = draft.get("audio_dna")
    if isinstance(src, dict) and (reference_shape := _level_shape(src)):
        draft_shape = _level_shape(mix) if isinstance(mix, dict) else None
        row = {"reference": reference_shape, "draft": draft_shape}
        if draft_shape:
            row["mean_abs_delta_db"] = round(sum(abs(a - b) for a, b in zip(reference_shape, draft_shape)) / 8, 2)
        delta["relative_levels_db"] = row
    return delta


# ---------------------------------------------------------------------------
# Cost Estimator (for Money Gate parity in CLI / MCP)
# ---------------------------------------------------------------------------

def _reading(seconds: float, chunks: int = 1, rate_in: float = 4.0, rate_out: float = 20.0, vid_tps: float = 300.0) -> tuple[float, int, int]:
    """What the model that watches this much film is expected to cost, with the tokens in and out."""
    in_toks, out_toks = int(round(seconds * vid_tps)) + 2200 * chunks, 3200 * chunks
    return round((in_toks * rate_in + out_toks * rate_out) / 1_000_000.0, 4), in_toks, out_toks


def estimate_video_lab_cost(
    mode: str,
    video_path: Path | None,
    *,
    reference_path: Path | None = None,
    source_key: str = "",
    reference_key: str = "",
    deep_audio: bool = False,
    transcribe: bool = False,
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
        max_cap = MAX_ANALYSIS_PROXY_SECONDS * MAX_LONGFORM_CHUNKS if mode in ("deconstruct", "review") else MAX_ANALYSIS_PROXY_SECONDS
        if duration_override_s is not None:
            return min(float(duration_override_s), max_cap)
        if p is None or not Path(p).is_file():
            return min(fallback, max_cap)
        try:
            info = video_engine.probe_video(Path(p))
            return min(max(5.0, float(info.get("duration_s") or fallback)), max_cap)
        except Exception:
            return min(fallback, max_cap)

    def _add_leave(p: Path | None, to_provider: str) -> None:
        if p is None or not Path(p).is_file():
            return
        rp = Path(p).resolve()
        digest = hashlib.sha256(rp.read_bytes()).hexdigest()
        leaves.append({"file": rp.name, "sha256": digest, "to": to_provider})

    total_usd = 0.0
    if not telemetry_only:
        prim_s = _dur(video_path)
        ref_s = _dur(reference_path) if reference_path is not None or is_url(reference_key) else 0.0
        n_chunks = max(1, min(MAX_LONGFORM_CHUNKS, int(math.ceil(prim_s / MAX_ANALYSIS_PROXY_SECONDS)))) if mode in ("deconstruct", "review") else 1
        usd, in_toks, out_toks = _reading(prim_s + ref_s, n_chunks, rate_in, rate_out, vid_tps)
        total_usd += usd
        chunk_note = f", {n_chunks} chunks" if n_chunks > 1 else ""
        rows.append({
            "step": f"video_lab.{mode}",
            "model": model,
            "provider": provider,
            "usd": usd,
            "basis": f"~{in_toks} in / ~{out_toks} out tokens ({prim_s:.1f}s primary" + (f" + {ref_s:.1f}s ref" if ref_s else "") + f"{chunk_note})",
        })
        _add_leave(video_path, provider)
        if reference_path is not None:
            _add_leave(reference_path, provider)
        for film, whose in ((video_path, ""), *(((reference_path, " of the reference"),) if ref_s else ())) if transcribe else ():
            seconds, sound = 30.0, True   # a film behind a link is measured once it is here
            if film is not None and Path(film).is_file():
                try:
                    info = video_engine.probe_video(Path(film))
                    seconds, sound = float(info.get("duration_s") or seconds), bool(info.get("has_audio", True))
                except Exception:
                    pass
            if sound and (words := transcript_price(seconds)):
                total_usd += words["usd"]
                rows.append({"step": "video_lab.transcript", "model": words["model"], "provider": words["provider"], "usd": words["usd"], "basis": f"the words{whose}, {seconds:.1f}s of sound"})
                _add_leave(film, words["provider"])

    if deep_audio:
        dur_s = _dur(video_path)
        has_byok_bp = bool(env.get("BYTEPLUS_API_KEY").strip())
        if not telemetry_only and has_byok_bp:
            sep_usd = _separation_usd(dur_s)
            total_usd += sep_usd
            rows.append({
                "step": "video_lab.deep_audio_separation",
                "model": byteplus.SEED_AUDIO_DEFAULT_MODEL,
                "provider": "byteplus",
                "usd": sep_usd,
                "basis": f"{dur_s:.1f}s 3-stem audio separation (BYOK)",
            })
            _add_leave(video_path, "byteplus")
        else:
            rows.append({
                "step": "video_lab.deep_audio_local",
                "model": "local-ffmpeg-spectral",
                "provider": "local",
                "usd": 0.0,
                "basis": f"{dur_s:.1f}s local spectral Audio DNA ($0, no extra key)",
            })

    total_usd = round(total_usd, 4)
    digest_payload = json.dumps(
        {
            "mode": mode,
            "source_key": source_key or (str(video_path.resolve()) if video_path is not None else ""),
            "reference_key": reference_key or (str(reference_path.resolve()) if reference_path is not None else ""),
            "telemetry_only": bool(telemetry_only),
            "deep_audio": bool(deep_audio),
            "transcribe": bool(transcribe and not telemetry_only),
            "rows": rows,
            "leaves": leaves,
        },
        sort_keys=True,
    )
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

def stage_board_reference_video(src_path: Path, dest_path: Path) -> Path | None:
    """Hardlink or copy a local reference clip inside a Board directory for confined verification & SBS diff."""
    src = Path(src_path).resolve()
    if not src.is_file():
        return None
    dst = Path(dest_path).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst == src:
        return dst
    if dst.exists():
        dst.unlink()
    try:
        import os as _os
        _os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return dst


def _infer_clone_mode(deconstruct: dict[str, Any], telemetry: dict[str, Any]) -> str:
    """Resolve `clone_mode` from explicit Layer-2 tag or deterministic fallback heuristics."""
    raw = str(deconstruct.get("clone_mode") or "").strip()
    if raw in CLONE_MODES:
        return raw
    blob = " ".join([
        str((deconstruct.get("hook_0_3s") or {}).get("visual_hook") or ""),
        str((deconstruct.get("pacing_and_craft") or {}).get("framing_mode") or ""),
        str((deconstruct.get("steal_for_brand") or {}).get("reusable_skeleton") or ""),
        " ".join(str(b.get("visual") or "") for b in (deconstruct.get("beat_map") or []) if isinstance(b, dict)),
    ]).lower()
    if any(k in blob for k in ("ui ", "browser", "dashboard", "screen", "chart", "diagram", "card", "kinetic", "animation")):
        return "motion_graphics_clone"
    if any(k in blob for k in ("handheld", "unbox", "pouring", "holding product", "selfie", "ugc")):
        return "product_ugc_clone"
    if (telemetry.get("speech") or {}).get("has_speech") and any(k in blob for k in ("speaker", "talking", "presenter", "host", "face", "podcast", "desk")):
        return "talking_head_edit_clone"
    return "cinematic_broll_clone"


def _synthesize_swappable_slots(deconstruct: dict[str, Any]) -> list[dict[str, Any]]:
    """Return structured `swappable_slots`, synthesizing cleanly from `beat_map` + `hook_0_3s` when omitted."""
    existing = deconstruct.get("swappable_slots")
    if isinstance(existing, list) and existing:
        return [s for s in existing if isinstance(s, dict)]
    slots: list[dict[str, Any]] = []
    hook = deconstruct.get("hook_0_3s") or {}
    steal = deconstruct.get("steal_for_brand") or {}
    if hook:
        slots.append({
            "slot_id": "slot_01_hook",
            "t_start": 0.0,
            "t_end": round(float(hook.get("hook_window_s") or 2.5), 2),
            "label": "Opening Hook",
            "kind": "hook_text",
            "original_element": str(hook.get("on_screen_text") or hook.get("spoken_hook") or hook.get("visual_hook") or ""),
            "preserved_mechanic": str(hook.get("hook_mechanic") or ""),
            "proposed_brand_swap": str(steal.get("hook_rewrite_0_3s") or ""),
            "default_mode": "ai_writes",
            "stay_behind": True,
        })
    for idx, b in enumerate(deconstruct.get("beat_map") or [], 2):
        if not isinstance(b, dict):
            continue
        role = str(b.get("role") or "beat").strip().lower()
        if idx == 2 and role == "hook" and slots:
            continue
        kind = "cta_end_frame" if any(k in role for k in ("cta", "close", "end")) else ("ui_screen" if "ui" in str(b.get("visual") or "").lower() else "broll")
        slots.append({
            "slot_id": f"slot_{idx:02d}_{re.sub(r'[^a-z0-9]+', '_', role).strip('_') or 'beat'}",
            "t_start": round(float(b.get("t_start") or 0.0), 2),
            "t_end": round(float(b.get("t_end") or 0.0), 2),
            "label": role.replace("_", " ").title(),
            "kind": kind,
            "original_element": str(b.get("visual") or ""),
            "preserved_mechanic": str(b.get("why_it_retains") or b.get("camera_motion") or ""),
            "proposed_brand_swap": f"Replace with Account {role} visual/proof",
            "default_mode": "generate",
            "stay_behind": True,
        })
    return slots[:16]


def _measured_blueprint(telemetry: dict[str, Any], video: Path) -> dict[str, Any]:
    """Build a reusable timing study without retaining any Reference media or copy.

    A cut is a shot boundary. It says nothing about hook, story role, speech or approval.
    """
    with video.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    duration = float(telemetry["duration_s"])
    cuts = sorted({float(c) for c in telemetry.get("scene_cuts", []) if 0 < float(c) < duration})
    count = telemetry.get("cut_count", len(cuts))
    # A truncated cut list must never turn the remainder into one long, invented hold.
    bounds = [0.0, *cuts] + ([duration] if count == len(cuts) else [])
    shots = [{"t0_s": a, "t1_s": b, "role": "shot"} for a, b in zip(bounds, bounds[1:]) if a < b]
    audio = telemetry.get("audio_dna") or {}
    framing = telemetry.get("framing") or {}
    caption = telemetry.get("caption_band") or {}
    if caption.get("detected") and (
        not caption.get("y_bottom_pct") or caption.get("y_top_pct") is None
        or caption["y_bottom_pct"] - caption["y_top_pct"] > 15
    ):
        caption = {"detected": False}
    return {
        "version": 2, "status": "measured_only", "accepted_count": 0,
        "primary_reference": {"sha256": digest, "duration_s": duration},
        **({"cue_changes": telemetry["cue_changes"]} if telemetry.get("cue_changes") else {}),
        "aspect": telemetry.get("aspect"), "fps_rational": telemetry.get("fps_rational"),
        "frame_count": telemetry.get("frame_count"),
        "visual_look": telemetry.get("visual_look") or {},
        "motion_energy": telemetry.get("motion_energy") or {},
        "camera_motion": telemetry.get("camera_motion") or {},
        "framing": framing,
        "caption_band": {k: v for k, v in caption.items() if k != "switch_times_s"},
        "audio_dna": {
            "has_audio": telemetry.get("has_audio"),
            "integrated_lufs": telemetry.get("integrated_lufs"), "lra": telemetry.get("lra"),
            # Mixed spectral bands do not isolate a voice, music or SFX.
            **({"relative_levels_db": levels} if (levels := _level_shape(audio)) else {}),
            **({"bpm": audio["bpm"], "tempo_source": "spectral_estimate"} if audio.get("bpm") else {}),
        },
        "stays_behind": ["faces and voices", "original copy and marks", "footage and soundtrack"],
        "blueprint": {
            "cuts_per_min": telemetry.get("cuts_per_min"), "median_shot_s": telemetry.get("median_shot_s"),
            "max_static_hold_s": telemetry.get("max_static_hold_s"),
            "avg_cut_interval_s": round(duration / (count + 1), 3),
            "cut_count": count, "cut_times_s": cuts, "cuts_truncated": count > len(cuts),
            **({"turns": [{key: turn[key] for key in ("from_s", "to_s", "what", "where")} for turn in telemetry["turns"]]} if telemetry.get("turns") else {}),
            **({"movement": telemetry["movement"]} if telemetry.get("movement") else {}),
            "beat_map": shots, "framing_mode": framing.get("mode"),
        },
    }


def _to_reference_blueprint(deconstruct: dict[str, Any], telemetry: dict[str, Any], *, source_meta: dict[str, Any]) -> dict[str, Any]:
    """Build a `reference_blueprint.json` v2 object usable by `core/guide.py`, `core/video_verify.py`, and `tools/critic.py`."""
    hook = deconstruct.get("hook_0_3s") or {}
    pacing = deconstruct.get("pacing_and_craft") or {}
    audio = deconstruct.get("audio_check") or {}
    sp = telemetry.get("speech") or {}
    adna_raw = telemetry.get("audio_dna") if isinstance(telemetry.get("audio_dna"), dict) else {}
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

    clone_mode = _infer_clone_mode(deconstruct, telemetry)
    swappable_slots = _synthesize_swappable_slots(deconstruct)
    vl = telemetry.get("visual_look") if isinstance(telemetry.get("visual_look"), dict) else {}
    cb = telemetry.get("caption_band") if isinstance(telemetry.get("caption_band"), dict) else {}
    cc = telemetry.get("classified_cuts") if isinstance(telemetry.get("classified_cuts"), dict) else {}
    me = telemetry.get("motion_energy") if isinstance(telemetry.get("motion_energy"), dict) else {}

    audio_dna_bp: dict[str, Any] = {
        "integrated_lufs": telemetry.get("integrated_lufs"),
        "spoken_wpm": round(float(sp.get("wpm") or 0.0), 1) if sp.get("has_speech") else 0.0,
        "speech_start_s": sp.get("speech_start_s"),
        "music_has_drums": bool(pacing.get("music_has_drums", False)),
    }
    if adna_raw.get("enabled"):
        ratios = adna_raw.get("ratios_db") or {}
        audio_dna_bp.update({
            "voice_to_bgm_db": ratios.get("voice_to_bgm_db"),
            "sfx_to_voice_db": ratios.get("sfx_to_voice_db"),
            "bpm": adna_raw.get("bpm"),
            "vocal_register": adna_raw.get("vocal_register"),
            "archetype": adna_raw.get("archetype"),
            "sfx_events_count": adna_raw.get("sfx_events_count"),
        })

    style_dna = deconstruct.get("style_dna") if isinstance(deconstruct.get("style_dna"), dict) else {}
    stays_behind = [str(s).strip() for s in (deconstruct.get("stays_behind") or []) if str(s).strip()]
    steal = deconstruct.get("steal_for_brand") if isinstance(deconstruct.get("steal_for_brand"), dict) else {}
    virality_drivers = [
        {"factor": str(it.get("factor") or ""), "tag": str(it.get("tag") or "")}
        for it in (deconstruct.get("why_it_went_viral") or [])
        if isinstance(it, dict) and str(it.get("tag") or "") in ("DRIVER", "CONFOUND")
    ]

    return {
        "version": 2,
        "aspect": telemetry.get("aspect") or "9:16",
        "surface": pacing.get("surface_polarity") or vl.get("surface_polarity") or "dark",
        "clone_mode": clone_mode,
        "status": "ready",
        "accepted_count": 1,
        "fps_rational": telemetry.get("fps_rational") or f"{round(float(telemetry.get('fps') or 30))}/1",
        "frame_count": int(telemetry.get("frame_count") or 0),
        "primary_reference": {
            "id": source_meta.get("id") or telemetry.get("filename"),
            "network": source_meta.get("extractor") or "local_file",
            "source_url": source_meta.get("source_url") or "",
            "local_video": telemetry.get("file"),
            "duration_s": telemetry.get("duration_s"),
        },
        "visual_look": vl,
        "motion_energy": me,
        "camera_motion": telemetry.get("camera_motion") or {},
        "framing": telemetry.get("framing") or {},
        "caption_band": cb,
        "classified_cuts": cc,
        "audio_dna": audio_dna_bp,
        "swappable_slots": swappable_slots,
        "stays_behind": stays_behind,
        "virality_signals": virality_drivers,
        "style_dna": style_dna,
        "steal_for_brand": steal,
        "blueprint": {
            "clone_mode": clone_mode,
            "hook_mechanic": hook.get("hook_mechanic") or hook.get("visual_hook") or "",
            "hook_window_s": round(float(hook.get("hook_window_s") or 2.5), 2),
            "opening_text_overlay": hook.get("on_screen_text") or "",
            "caption_style": pacing.get("caption_style") or pacing.get("caption_strategy") or "",
            "caption_y_pct": cb.get("y_top_pct"),
            "caption_line_height_px": cb.get("median_line_height_px"),
            "spoken_wpm_estimate": round(float(sp.get("wpm") or 0.0)) if sp.get("has_speech") else 0,
            "cuts_per_min": telemetry.get("cuts_per_min"),
            "median_shot_s": telemetry.get("median_shot_s"),
            "avg_cut_interval_s": round(float(telemetry.get("duration_s") or 0.0) / (int(telemetry.get("cut_count") or 0) + 1), 3),
            "cut_times_s": telemetry.get("scene_cuts") or [],
            "music_mood": audio.get("music_and_sfx") or "",
            "music_has_drums": bool(pacing.get("music_has_drums", False)),
            "end_frame_mode": pacing.get("end_frame_mode") or "none",
            "palette_surface": pacing.get("surface_polarity") or vl.get("surface_polarity") or "dark",
            "dominant_hexes": vl.get("dominant_hexes") or [],
            "framing_mode": pacing.get("framing_mode") or "full_bleed",
            "visual_change_cadence_s": pacing.get("visual_change_cadence_s"),
            "beat_map": beats,
        },
    }


def _slice_video_chunk(src: Path, dst: Path, start_s: float, duration_s: float) -> Path:
    """Slice a sub-window `[start_s, start_s + duration_s]` into a compact analysis proxy MP4."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    audio_adapter._run_ffmpeg(
        [
            "-y", "-loglevel", "error",
            "-ss", f"{start_s:.3f}", "-t", f"{duration_s:.3f}",
            "-i", str(src),
            "-vf", "scale='min(640,iw)':-2",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "64k", "-ac", "1",
            "-movflags", "+faststart",
            str(dst),
        ],
        timeout=120,
    )
    return dst


def _merge_chunk_deconstructions(chunks: list[tuple[float, dict[str, Any]]]) -> dict[str, Any]:
    """Merge sequential chunk deconstructions into one unified full-timeline analysis with global timestamps."""
    if not chunks:
        raise RuntimeError("No chunk analyses to merge.")
    base_off, base = chunks[0]
    merged = dict(base)
    beats: list[dict[str, Any]] = []
    slots: list[dict[str, Any]] = []
    virality: list[dict[str, Any]] = []
    seen_factors: set[str] = set()
    stays: list[str] = []
    seen_stays: set[str] = set()
    quotes: list[str] = []
    slot_idx = 0

    for off, item in chunks:
        for b in item.get("beat_map") or []:
            if not isinstance(b, dict):
                continue
            nb = dict(b)
            nb["t_start"] = round(float(b.get("t_start") or 0.0) + off, 2)
            nb["t_end"] = round(float(b.get("t_end") or 0.0) + off, 2)
            beats.append(nb)
        for s in item.get("swappable_slots") or []:
            if not isinstance(s, dict):
                continue
            slot_idx += 1
            ns = dict(s)
            ns["slot_id"] = f"slot_{slot_idx:02d}"
            ns["t_start"] = round(float(s.get("t_start") or 0.0) + off, 2)
            ns["t_end"] = round(float(s.get("t_end") or 0.0) + off, 2)
            slots.append(ns)
        for v in item.get("why_it_went_viral") or []:
            if not isinstance(v, dict):
                continue
            key = str(v.get("factor") or "").strip().lower()
            if key and key not in seen_factors:
                seen_factors.add(key)
                virality.append(v)
        for st in item.get("stays_behind") or []:
            k = str(st).strip().lower()
            if k and k not in seen_stays:
                seen_stays.add(k)
                stays.append(str(st).strip())
        for q in (item.get("audio_check") or {}).get("verbatim_spoken_quotes") or []:
            if str(q).strip() and str(q).strip() not in quotes:
                quotes.append(str(q).strip())

    merged["beat_map"] = beats
    if slots:
        merged["swappable_slots"] = slots[:24]
    if virality:
        merged["why_it_went_viral"] = virality
    merged["stays_behind"] = stays
    if isinstance(merged.get("audio_check"), dict):
        merged["audio_check"] = {**merged["audio_check"], "verbatim_spoken_quotes": quotes[:12]}
    return merged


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
    cue_region: list[float] | None = None,
    move: dict[str, Any] | None = None,
    model: str = DEFAULT_ANALYSIS_MODEL,
    thinking: str = DEFAULT_THINKING,
    work_dir: Path | None = None,
) -> dict[str, Any]:
    """Reverse-engineer an external trending/viral video (local MP4 or URL) into a Blueprint v2 + Remix Brief."""
    bill = Bill()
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

        eff_transcribe = False if telemetry_only else bool(transcribe)
        eff_ext_audio = False if telemetry_only else bool(deep_audio and env.get("BYTEPLUS_API_KEY").strip())
        sheets_dir = (scratch.parent / "contact_sheets") if (telemetry_only and work_dir is not None) else ((scratch / "contact_sheets") if telemetry_only else None)
        telemetry = measure_video_telemetry(
            video_path,
            transcribe=eff_transcribe,
            deep_audio=deep_audio,
            allow_external_deep_audio=eff_ext_audio,
            language=language,
            work_dir=scratch / "layer1",
            contact_sheets_dir=sheets_dir,
            turns_dir=sheets_dir or scratch / "turns",
            bill=bill,
            **({"cue_region": cue_region} if cue_region is not None else {}),
            **({"move": move} if move is not None else {}),
        )

        if telemetry_only:
            cov = {
                "checked": [
                    f"{telemetry.get('duration_s')}s timeline geometry, FPS, estimated cuts and black/freeze spans",
                    *([f"{len(telemetry['turns'])} turn(s), also where no cut is: when something appears, leaves or changes, and where in the picture"] if telemetry.get("turns") else []),
                    *([f"{len(telemetry['movement'])} stretch(es) of movement: when each starts, and how it speeds up and slows down"] if telemetry.get("movement") else []),
                    *(["EBU R128 loudness"] if telemetry.get("integrated_lufs") is not None else []),
                    *(["Local spectral estimates from the mixed audio"] if (telemetry.get("audio_dna") or {}).get("enabled") else []),
                    *([f"Generated {len(telemetry['contact_sheets'])} contact sheet(s), every {telemetry.get('contact_sheet_step_s')}s"] if telemetry.get("contact_sheets") else []),
                ],
                "not_checked": [
                    *([f"Turns inside the shots ({telemetry['turns_unread']}): a drawn film can tell most of its story without a cut, so read them from the contact sheets"] if telemetry.get("turns_unread") else []),
                    "Object continuity, appearing/disappearing props, stray light, hand-prop contact, gaze, and on-screen text (inspect contact sheets visually)",
                    "Spoken word accuracy / ASR transcription (disabled in free offline telemetry_only mode)",
                    "Layer-2 multimodal creative teardown",
                ],
            }
            return {
                "mode": "deconstruct",
                "telemetry_only": True,
                "source": source_meta,
                "telemetry": telemetry,
                "coverage": cov,
                "analysis": None,
                "reference_blueprint": _measured_blueprint(telemetry, video_path),
                "model": None,
                "cost_usd": 0.0,
                "tokens": {},
            }

        target_platform = target_platform.strip() or "tiktok"
        t_block = format_telemetry_block(telemetry, label="VIRAL REFERENCE VIDEO")
        brand_clause = f"Target brand for remix: `{brand_name}`." if brand_name else "Target brand for remix: general creator / SaaS / consumer brand."
        ctx_clause = f"\nBrand positioning & guardrails:\n{brand_context.strip()}\n" if brand_context.strip() else ""
        lang_clause = (
            f"Write all prose fields in `{output_language}` (keep JSON keys and enum tags strictly in English)."
            if output_language and output_language.lower() != "en"
            else "Write all prose fields in clear, direct English."
        )

        base_rules = (
            "Act as a senior Viral Video Reverse-Engineer & Creative Director.\n"
            f"Target platform: `{target_platform}`. {brand_clause}\n{ctx_clause}"
            f"{lang_clause}\n\n"
            "Watch AND listen to the entire video segment from start to final frame.\n"
            "STRICT RULES:\n"
            "1. HONESTY: Report ONLY spoken words, SFX, music, and visual actions you actually hear/see or that appear in LAYER-1 TELEMETRY. Never invent audio cues or captions.\n"
            "2. FULL-VIDEO BEAT GRANULARITY: Create one entry in `beat_map` for EVERY distinct visual state change, cut cluster, or numbered point (do NOT collapse the body into 1-2 lazy blocks).\n"
            "3. COUNTERFACTUAL VIRALITY TEST: In `why_it_went_viral`, classify every factor strictly as `DRIVER`, `SUPPORTING`, `INCIDENTAL`, or `CONFOUND` (celebrity halo or news luck that does not transfer).\n"
            "4. CLONE MODE, SWAPPABLE SLOTS & REUSABLE STYLE DNA: Pick `clone_mode` (`talking_head_edit_clone`, `motion_graphics_clone`, `product_ugc_clone`, `cinematic_broll_clone`), list every brand-swappable window in `swappable_slots`, and distill subject-free visual craft into `style_dna` (`drawn`, `colours`, `finish`, `avoid`, `feel` — naming ZERO creators, channels, or brands).\n"
            "5. GUARDRAILS FOR `steal_for_brand`: Never fabricate fake claims, fake testimonials, or copyrighted assets. Produce a concrete, immediately shootable remix concept and 0-3s hook.\n\n"
            f"{t_block}\n\n"
        )

        total_dur = float(telemetry.get("duration_s") or 30.0)
        chunk_results: list[tuple[float, dict[str, Any]]] = []
        merged_usage: dict[str, int] = {}

        if total_dur <= MAX_ANALYSIS_PROXY_SECONDS + 1.0:
            proxy_mp4 = critic_adapter.prepare_critic_clip(
                video_path,
                scratch / "deconstruct_proxy.mp4",
                max_s=MAX_ANALYSIS_PROXY_SECONDS,
            )
            with bill.one(_reading(min(total_dur, MAX_ANALYSIS_PROXY_SECONDS))[0]) as cost:
                res = google_provider.analyze_video(
                    proxy_mp4,
                    system="You are a ruthless, evidence-first viral video deconstructor and creative director. Return strict JSON.",
                    prompt=base_rules + "Return strict JSON matching the schema.",
                    schema=DECONSTRUCT_SCHEMA,
                    model=model,
                    max_tokens=DEFAULT_MAX_TOKENS,
                    thinking=thinking,
                    seconds=min(total_dur, MAX_ANALYSIS_PROXY_SECONDS),
                )
                cost[0] = float(res.get("usd") or 0.0)
            parsed_single = res.get("answer")
            if not isinstance(parsed_single, dict):
                raise RuntimeError("Multimodal deconstructor returned non-object JSON payload.")
            parsed = parsed_single
            merged_usage = dict(res.get("usage") or {})
        else:
            n_chunks = min(MAX_LONGFORM_CHUNKS, int(math.ceil(total_dur / MAX_ANALYSIS_PROXY_SECONDS)))
            for idx in range(n_chunks):
                ch_start = idx * MAX_ANALYSIS_PROXY_SECONDS
                ch_dur = min(MAX_ANALYSIS_PROXY_SECONDS, max(1.0, total_dur - ch_start))
                ch_path = _slice_video_chunk(video_path, scratch / f"deconstruct_chunk_{idx:02d}.mp4", ch_start, ch_dur)
                ch_note = (
                    f"CHUNK {idx + 1}/{n_chunks}: This clip covers global window {ch_start:.1f}s–{ch_start + ch_dur:.1f}s "
                    f"(use local 0.0–{ch_dur:.1f}s timestamps in your JSON; offsets are added automatically).\n"
                )
                with bill.one(_reading(ch_dur)[0]) as cost:
                    res = google_provider.analyze_video(
                        ch_path,
                        system="You are a ruthless, evidence-first viral video deconstructor and creative director. Return strict JSON.",
                        prompt=base_rules + ch_note + "Return strict JSON matching the schema.",
                        schema=DECONSTRUCT_SCHEMA,
                        model=model,
                        max_tokens=DEFAULT_MAX_TOKENS,
                        thinking=thinking,
                        seconds=ch_dur,
                    )
                    cost[0] = float(res.get("usd") or 0.0)
                ans = res.get("answer")
                if not isinstance(ans, dict):
                    raise RuntimeError(f"Multimodal deconstructor returned non-object JSON payload on chunk {idx + 1}.")
                chunk_results.append((ch_start, ans))
                for k, v in (res.get("usage") or {}).items():
                    if isinstance(v, (int, float)):
                        merged_usage[k] = merged_usage.get(k, 0) + int(v)
            parsed = _merge_chunk_deconstructions(chunk_results)

        blueprint = _to_reference_blueprint(parsed, telemetry, source_meta=source_meta)
        total_cost = round(bill.paid + bill.unsure, 6)
        return {
            "mode": "deconstruct",
            "telemetry_only": False,
            "source": source_meta,
            "telemetry": telemetry,
            "analysis": parsed,
            "reference_blueprint": blueprint,
            "chunks_analyzed": max(1, len(chunk_results)),
            "model": model,
            "thinking": thinking,
            "cost_usd": total_cost,
            **({"cost_unsure_usd": round(bill.unsure, 6)} if bill.unsure else {}),
            "tokens": merged_usage,
        }
    except Exception as no:
        bill.on(no)
        raise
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
    raw_score = out.get("overall_score")
    low_score = isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool) and float(raw_score) < 8.0
    if (has_p0 or low_score) and out.get("verdict") == "SHIP":
        out["verdict"] = "FIX_AND_SHIP"
    return out


def _merge_chunk_reviews(chunks: list[tuple[float, dict[str, Any]]]) -> dict[str, Any]:
    """Merge multi-chunk review outputs into one full-timeline review with global timestamps."""
    if not chunks:
        raise RuntimeError("No chunk reviews to merge.")
    _, base = chunks[0]
    merged = dict(base)
    beats: list[dict[str, Any]] = []
    defects: list[dict[str, Any]] = []
    fixes: list[dict[str, Any]] = []
    rewrites: list[dict[str, Any]] = []
    strengths: list[str] = []
    seen_s: set[str] = set()
    seen_d: set[str] = set()
    seen_rw: set[str] = set()

    def _fmt_offset(off: float, ts: str) -> str:
        if off <= 0.0:
            return ts
        m, s = divmod(int(off), 60)
        return f"[chunk {m}:{s:02d}+] {ts}".strip()

    for off, item in chunks:
        for st in item.get("strengths") or []:
            k = str(st).strip().lower()
            if k and k not in seen_s:
                seen_s.add(k)
                strengths.append(str(st).strip())
        for b in item.get("beat_by_beat_review") or []:
            if isinstance(b, dict):
                nb = dict(b)
                nb["t_start"] = round(float(b.get("t_start") or 0.0) + off, 2)
                nb["t_end"] = round(float(b.get("t_end") or 0.0) + off, 2)
                beats.append(nb)
        for d in item.get("blocking_defects") or []:
            if isinstance(d, dict):
                k = f"{d.get('category')}|{str(d.get('issue') or '')[:60]}".lower()
                if k not in seen_d:
                    seen_d.add(k)
                    nd = dict(d)
                    nd["timestamp"] = _fmt_offset(off, str(d.get("timestamp") or ""))
                    defects.append(nd)
        for fx in item.get("fix_instructions") or []:
            if isinstance(fx, dict):
                nf = dict(fx)
                nf["timestamp"] = _fmt_offset(off, str(fx.get("timestamp") or ""))
                fixes.append(nf)
        for rw in item.get("constructive_rewrites") or []:
            if isinstance(rw, dict):
                k = f"{rw.get('element')}|{str(rw.get('viral_upgrade_example') or '')[:50]}".lower()
                if k not in seen_rw:
                    seen_rw.add(k)
                    rewrites.append(dict(rw))

    merged["strengths"] = strengths[:6]
    merged["beat_by_beat_review"] = beats
    merged["blocking_defects"] = defects
    merged["fix_instructions"] = fixes[:10]
    if rewrites:
        merged["constructive_rewrites"] = rewrites[:6]
    if any(str(d.get("severity") or "").lower() == "p0_blocker" for d in defects):
        if merged.get("verdict") == "SHIP":
            merged["verdict"] = "FIX_AND_SHIP"
    return merged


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
    live_catalog_models: list[str] | None = None,
    competitor_benchmarks: list[dict[str, Any]] | None = None,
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
    bill = Bill()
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

        eff_transcribe = False if telemetry_only else bool(transcribe)
        eff_ext_audio = False if telemetry_only else bool(deep_audio and env.get("BYTEPLUS_API_KEY").strip())
        sheets_dir = (scratch.parent / "contact_sheets") if (telemetry_only and work_dir is not None) else ((scratch / "contact_sheets") if telemetry_only else None)
        draft_telemetry = measure_video_telemetry(
            draft_mp4,
            transcribe=eff_transcribe,
            deep_audio=deep_audio,
            allow_external_deep_audio=eff_ext_audio,
            language=language,
            work_dir=scratch / "layer1_draft",
            contact_sheets_dir=sheets_dir,
            bill=bill,
        )
        ref_telemetry: dict[str, Any] | None = None
        ref_delta: dict[str, Any] | None = None
        ref_parity: dict[str, Any] | None = None
        if ref_mp4 is not None:
            ref_telemetry = measure_video_telemetry(
                ref_mp4,
                transcribe=eff_transcribe,
                deep_audio=False,
                allow_external_deep_audio=False,
                language=language,
                work_dir=scratch / "layer1_ref",
                bill=bill,
            )
            ref_delta = _compare_telemetries(draft_telemetry, ref_telemetry)
            try:
                ref_parity = video_measure.compare_videos_parity(
                    draft_mp4,
                    ref_mp4,
                    sbs_out=(scratch.parent / "sbs_vs_ref.mp4") if work_dir is not None else None,
                    sheet_dir=scratch.parent / "beside" if work_dir is not None else scratch / "beside",
                )
            except Exception:
                ref_parity = None
        elif telemetry_only and isinstance(reference_blueprint, dict):
            ref_delta = _compare_measurements(draft_telemetry, reference_blueprint)

        if telemetry_only:
            cov = {
                "checked": [
                    f"{draft_telemetry.get('duration_s')}s timeline geometry, FPS, estimated cuts and black/freeze spans",
                    *(["EBU R128 loudness"] if draft_telemetry.get("integrated_lufs") is not None else []),
                    *(["Local spectral estimates from the mixed audio"] if (draft_telemetry.get("audio_dna") or {}).get("enabled") else []),
                    *([f"Generated {len(draft_telemetry['contact_sheets'])} contact sheet(s) for host-agent visual inspection"] if draft_telemetry.get("contact_sheets") else []),
                    *(["Numeric deltas against the saved primary Reference. Missing measurements remain unknown."] if ref_delta and not ref_mp4 else []),
                ],
                "not_checked": [
                    "Visual continuity, appearing props, stray light, partial-frame freezes, hand/eye anatomy, and text spelling (inspect contact sheets with host vision)",
                    "Speech pronunciation and verbatim transcript (disabled in free offline telemetry_only mode)",
                    "Paid Layer-2 audiovisual creative audit",
                ],
            }
            return {
                "mode": "review",
                "telemetry_only": True,
                "verdict": "MEASURED_ONLY",
                "video": str(draft_mp4),
                "reference_video": str(ref_mp4) if ref_mp4 else None,
                "creator": creator_name,
                "telemetry": draft_telemetry,
                "coverage": cov,
                "reference_telemetry": ref_telemetry,
                "reference_delta": ref_delta,
                **({"reference_parity": ref_parity} if ref_parity is not None else {}),
                "review": None,
                "model": None,
                "cost_usd": 0.0,
                "tokens": {},
            }

        target_platform = target_platform.strip() or "tiktok"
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
        if ref_parity:
            delta_block += f"\nQUANTITATIVE CV PARITY (DRAFT VS REF):\n{json.dumps(ref_parity, indent=2)}\n"
        bp_block = (
            f"\nREFERENCE BLUEPRINT TARGET:\n{json.dumps(reference_blueprint, ensure_ascii=False)[:2600]}\n"
            if isinstance(reference_blueprint, dict) and reference_blueprint
            else ""
        )
        brief_block = f"\nASSIGNED BRIEF / GOAL:\n{brief.strip()}\n" if brief.strip() else ""
        guard_block = f"\nBRAND GUARDRAILS:\n{brand_guardrails.strip()}\n" if brand_guardrails.strip() else ""
        catalog_block = (
            "\nVERIFIED LIVE PRODUCTION MODELS (GROUND TRUTH — NEVER claim these models are nonexistent or unlaunched due to training-cutoff limits):\n"
            + ", ".join(str(m).strip() for m in live_catalog_models if str(m).strip())[:3000]
            + "\n"
            if live_catalog_models
            else ""
        )
        bench_block = (
            "\nVIRAL COMPETITOR BENCHMARKS (use these proven winners to diagnose the exact causal virality gap & stealable mechanic):\n"
            + json.dumps(competitor_benchmarks, ensure_ascii=False)[:3200]
            + "\n"
            if competitor_benchmarks
            else ""
        )
        lang_note = (
            f"Spoken video language: `{language}`" + (f" ({dialect} dialect)" if dialect else "") + ". NEVER penalize non-English speech for not being English."
            if language
            else "Video may be in any language — NEVER penalize non-English speech for not being English."
        )
        out_lang_note = (
            f"Write all human-facing prose (`summary_one_liner`, `strengths`, `notes`, `issue`, `action`, `why_it_matters`, `virality_diagnosis`, `competitor_gap`, `constructive_rewrites`, `next_video_drill`) in `{output_language}` (keep JSON keys and enum values strictly in English)."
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
                else "You are watching ONE video (the DRAFT UNDER REVIEW). Evaluate it ruthlessly against viral competitor standards in the same format."
            )
        )

        base_prompt = (
            "Act as a senior GTM Viral Content Strategist & Creative Director coaching a team creator to make genuinely viral videos.\n"
            f"Platform: `{target_platform}` · Brand: `{brand_name or 'unspecified'}` · Style: `{style_slug or 'unspecified'}` · Creator: `{creator_name or 'unspecified'}`.\n"
            f"{ref_clause}\n{lang_note}\n{out_lang_note}\n"
            f"{brief_block}{guard_block}{catalog_block}{bench_block}\n"
            "CORE MISSION (VIRALITY CAUSE + COMPETITOR GAP + CONSTRUCTIVE EXAMPLES FROM THEIR WORK):\n"
            "Technical defects are hygiene; your #1 job is to diagnose WHY this video will or will NOT go viral, pinpoint the EXACT gap vs. viral competitors in the same format, and hand the creator concrete Before -> After upgrade examples built directly from THEIR OWN video/topic so their next shoot jumps a level.\n\n"
            "MANDATORY FULL-VIDEO AUDIT RULES:\n"
            "1. VIRALITY CAUSE (`virality_diagnosis`): Explain causally what makes viewers stop or swipe in 0–3s, what retains them mid-video, what triggers Shares/Saves/Comments/DMs, and name the SINGLE #1 bottleneck capping reach.\n"
            "2. COMPETITOR GAP (`competitor_gap`): Compare directly against the closest viral benchmark (from VIRAL COMPETITOR BENCHMARKS or VIDEO 2) — name the exact causal viral mechanic the winner nailed that this video misses, plus 1 stealable mechanic (zero IP copying).\n"
            "3. CONSTRUCTIVE REWRITES (`constructive_rewrites` + `next_video_drill`): Give 2–4 concrete Before -> After examples grounded directly in THIS creator's exact footage/script (exact opening frame/cut, exact 4–6 word on-screen hook, exact spoken line or DM/share CTA) and 1 memorable habit (`next_video_drill`) for their next video.\n"
            "4. WATCH & LISTEN TO EVERY SECOND (0.0s to final frame) — NEVER stop after the 3-second hook! Cover the entire timeline in `beat_by_beat_review`.\n"
            "5. GROUND TRUTH HONESTY: Do NOT contradict LAYER-1 TELEMETRY and do NOT invent audio cues, voiceover, or captions not actually present.\n"
            "6. AI PHYSICS, ANATOMY & CRAFT CHECK: Inspect every motion beat for AI generation artifacts — detached/floating limbs, morphing props/faces, flickering clothing, warped hands, unreadable garbled AI text, or dead static holds > 5s.\n"
            "7. SAFE ZONES & CAPTIONS: On 9:16 video, flag captions/UI sitting below 82% height (covered by TikTok/Reels HUD), tiny illegible text, or text colliding with faces.\n"
            "8. AUDIO & RETENTION: Check dead intro silence, late spoken hook (>2-3s), unnatural TTS pauses, bad music/voice balance (`voice_to_bgm_db`), speech cutoff (`speech_fill > 0.97`), and dead silent tail at the end.\n"
            "9. ACTIONABLE FIX SHEET: Every item in `fix_instructions` must name an exact timestamp (`0:08`, `0:00-0:03`, `0:32-0:38`), effort (`zero_cost_edit` vs `regenerate_clip` vs `reshoot`), and an exact instruction an editor can execute in minutes.\n"
            "10. VERDICT THRESHOLDS: `SHIP` = score >= 8.0 and ZERO `p0_blocker` defects; `FIX_AND_SHIP` = salvageable via targeted edits/clip swap; `RESHOOT` = broken core hook/concept/audio requiring rebuild.\n\n"
            f"{t_draft}\n{t_ref}{delta_block}{bp_block}\n"
        )

        dur_val = float(draft_telemetry.get("duration_s") or 30.0)
        merged_usage: dict[str, int] = {}
        chunks_analyzed = 1
        max_full_cap = MAX_ANALYSIS_PROXY_SECONDS * MAX_LONGFORM_CHUNKS
        ref_s = sum(seconds or 0.0 for _, seconds in extra_videos)

        if dur_val <= MAX_ANALYSIS_PROXY_SECONDS + 1.0:
            draft_proxy = critic_adapter.prepare_critic_clip(
                draft_mp4,
                scratch / "review_draft_proxy.mp4",
                max_s=MAX_ANALYSIS_PROXY_SECONDS,
            )
            with bill.one(_reading(min(dur_val, MAX_ANALYSIS_PROXY_SECONDS) + ref_s)[0]) as cost:
                res = google_provider.analyze_video(
                    draft_proxy,
                    system="You are a ruthless, constructive Creative Director auditing a video from 0.0s to final frame. Return strict JSON.",
                    prompt=base_prompt + "Return strict JSON matching the schema.",
                    schema=REVIEW_SCHEMA,
                    model=model,
                    max_tokens=DEFAULT_MAX_TOKENS,
                    thinking=thinking,
                    seconds=min(dur_val, MAX_ANALYSIS_PROXY_SECONDS),
                    extra_videos=extra_videos,
                )
                cost[0] = float(res.get("usd") or 0.0)
            parsed = res.get("answer")
            if not isinstance(parsed, dict):
                raise RuntimeError("Multimodal reviewer returned non-object JSON payload.")
            merged_usage = dict(res.get("usage") or {})
        else:
            n_chunks = min(MAX_LONGFORM_CHUNKS, int(math.ceil(dur_val / MAX_ANALYSIS_PROXY_SECONDS)))
            chunks_analyzed = n_chunks
            chunk_results: list[tuple[float, dict[str, Any]]] = []
            for idx in range(n_chunks):
                ch_start = idx * MAX_ANALYSIS_PROXY_SECONDS
                ch_dur = min(MAX_ANALYSIS_PROXY_SECONDS, max(1.0, dur_val - ch_start))
                ch_path = _slice_video_chunk(draft_mp4, scratch / f"review_chunk_{idx:02d}.mp4", ch_start, ch_dur)
                ch_note = (
                    f"CHUNK {idx + 1}/{n_chunks}: This clip covers global window {ch_start:.1f}s–{ch_start + ch_dur:.1f}s "
                    f"(use local 0.0–{ch_dur:.1f}s timestamps in `beat_by_beat_review`; global offsets are added automatically).\n"
                )
                with bill.one(_reading(ch_dur + (ref_s if idx == 0 else 0.0))[0]) as cost:
                    res = google_provider.analyze_video(
                        ch_path,
                        system="You are a ruthless, constructive Creative Director auditing a video segment. Return strict JSON.",
                        prompt=base_prompt + ch_note + "Return strict JSON matching the schema.",
                        schema=REVIEW_SCHEMA,
                        model=model,
                        max_tokens=DEFAULT_MAX_TOKENS,
                        thinking=thinking,
                        seconds=ch_dur,
                        extra_videos=extra_videos if idx == 0 else [],
                    )
                    cost[0] = float(res.get("usd") or 0.0)
                ans = res.get("answer")
                if not isinstance(ans, dict):
                    raise RuntimeError(f"Multimodal reviewer returned non-object JSON payload on chunk {idx + 1}.")
                chunk_results.append((ch_start, ans))
                for k, v in (res.get("usage") or {}).items():
                    if isinstance(v, (int, float)):
                        merged_usage[k] = int(merged_usage.get(k, 0)) + int(v)
            parsed = _merge_chunk_reviews(chunk_results)

        guarded = _apply_review_hard_guards(parsed, draft_telemetry)
        covered_s = min(dur_val, max_full_cap)
        truncated_at = max_full_cap if dur_val > max_full_cap + 0.5 else None
        not_checked_paid: list[str] = []
        if truncated_at is not None:
            not_checked_paid.append(
                f"Video frames and audio past {truncated_at:.0f}s (total duration {dur_val:.1f}s exceeds {MAX_LONGFORM_CHUNKS}-chunk {max_full_cap:.0f}s cap)"
            )
        if not (draft_telemetry.get("speech") or {}).get("has_speech"):
            not_checked_paid.append("Word-level ASR transcript timestamps (relied on native audio track only)")
        cov_paid = {
            "checked": [
                f"Layer-1 telemetry across full {dur_val:.1f}s timeline",
                f"Layer-2 audiovisual audit across 0.0–{covered_s:.1f}s ({chunks_analyzed} chunk(s))",
            ],
            "not_checked": not_checked_paid,
            **({"truncated_at_s": truncated_at} if truncated_at is not None else {}),
        }
        total_cost = round(bill.paid + bill.unsure, 6)
        return {
            "mode": "review",
            "telemetry_only": False,
            "video": str(draft_mp4),
            "reference_video": str(ref_mp4) if ref_mp4 else None,
            "creator": creator_name,
            "brand": brand_name,
            "platform": target_platform,
            "telemetry": draft_telemetry,
            "coverage": cov_paid,
            "chunks_analyzed": chunks_analyzed,
            **({"truncated_at_s": truncated_at} if truncated_at is not None else {}),
            "reference_telemetry": ref_telemetry,
            "reference_delta": ref_delta,
            **({"reference_parity": ref_parity} if ref_parity is not None else {}),
            "review": guarded,
            "model": model,
            "thinking": thinking,
            "cost_usd": total_cost,
            **({"cost_unsure_usd": round(bill.unsure, 6)} if bill.unsure else {}),
            "tokens": merged_usage,
        }
    except Exception as no:
        bill.on(no)
        raise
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
    pace = f"{sp['wpm']} WPM" if sp.get("has_speech") and sp.get("wpm") else "WPM unknown"
    title = src.get("title") or tel.get("filename") or "Reference Video"

    lines = [
        f"# Viral Video Deconstruction — {title}",
        "",
        f"- **Source:** {src.get('webpage_url') or src.get('source_url') or tel.get('file')}",
        f"- **Measured Telemetry:** `{tel.get('duration_s')}s` · `{tel.get('width')}x{tel.get('height')}` (`{tel.get('aspect')}`) · "
        f"`{tel.get('cut_count')}` cuts (`{tel.get('cuts_per_min')}/min`, median `{tel.get('median_shot_s')}s`) · "
        f"`{pace}` · `{tel.get('integrated_lufs')} LUFS`",
    ]
    adna = tel.get("audio_dna")
    if isinstance(adna, dict) and adna.get("enabled"):
        src_label = "Local spectral estimates ($0.00, mixed bands only)" if adna.get("source") == "local_ffmpeg_spectral" else "Audio DNA (Seed Audio 1.5)"
        lines.append(
            f"- **{src_label}:** `{json.dumps(adna.get('ratios_db'))}` · "
            f"archetype `{adna.get('archetype')}` · BPM `{adna.get('bpm')}` · vocal `{adna.get('vocal_register')}`"
        )
    vl = tel.get("visual_look")
    if isinstance(vl, dict) and vl.get("frames"):
        lines.append(
            f"- **Visual Look (CV Measured):** `{vl.get('surface_polarity')}` · luma `{vl.get('luma')}` · "
            f"contrast `{vl.get('contrast')}` · warmth `{vl.get('warmth')}` · palette `{', '.join(vl.get('dominant_hexes') or [])}`"
        )
    cb = tel.get("caption_band")
    if isinstance(cb, dict) and cb.get("detected"):
        lines.append(
            f"- **Estimated caption band:** `{cb.get('region')}` (`{cb.get('y_top_pct')}–{cb.get('y_bottom_pct')}%`, "
            f"~`{cb.get('median_line_height_px')}px` line height)"
        )
    if isinstance(an, dict) and an.get("clone_mode"):
        lines.append(f"- **Detected Clone Mode:** `{an.get('clone_mode')}`")
    if report.get("model"):
        lines.append(f"- **Model:** `{report.get('model')}` (`thinking={report.get('thinking')}`, `${float(report.get('cost_usd') or 0):.4f}`)")
    lines.append("")

    if tel.get("turns"):
        lines += ["## Turns", "", "| Seconds | What | Where |", "|---|---|---|",
                  *(f"| {turn['from_s']:.2f} to {turn['to_s']:.2f} | {', '.join(turn['what'])} | {turn['where']} |" for turn in tel["turns"]), ""]
    if tel.get("movement"):
        lines += ["## Movement", "", "| Seconds | How far (picture widths) | Curve | `keys` for `OpenClipsMoves.through` |", "|---|---|---|---|",
                  *(f"| {one['from_s']:.2f} to {one['to_s']:.2f} | {one['widths']:.2f} | {one.get('ease') or 'many things at once'} | {json.dumps(one['keys']) if one.get('keys') else '-'} |"
                    for one in tel["movement"]), ""]
    if not isinstance(an, dict):
        lines.append("_Telemetry only. Confirm framing, caption styling, sound and story roles before transferring them._")
        for section in ("checked", "not_checked"):
            lines.append(f"\n## {section.replace('_', ' ').title()}\n")
            lines.extend(f"- {entry}" for entry in (report.get("coverage") or {}).get(section, []))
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

    slots = an.get("swappable_slots") or []
    if slots:
        lines += [
            "",
            "## 7. What to Swap (Brand Slot Matrix)",
            "| Window | Slot | Kind | Preserved Mechanic | Proposed Brand Swap | Mode |",
            "|---|---|---|---|---|---|",
        ]
        for sl in slots:
            if not isinstance(sl, dict):
                continue
            lines.append(
                f"| `{float(sl.get('t_start') or 0):.1f}–{float(sl.get('t_end') or 0):.1f}s` | "
                f"{str(sl.get('label', '')).replace('|', '/')} | `{sl.get('kind', '')}` | "
                f"{str(sl.get('preserved_mechanic', '')).replace('|', '/')} | "
                f"{str(sl.get('proposed_brand_swap', '')).replace('|', '/')} | `{sl.get('default_mode', 'ai_writes')}` |"
            )

    sdna = an.get("style_dna")
    if isinstance(sdna, dict) and any(sdna.values()):
        lines += [
            "",
            "## 8. Reusable Style Board DNA (Subject-Free)",
            f"- **Drawn:** {sdna.get('drawn', '')}",
            f"- **Colours:** {sdna.get('colours', '')}",
            f"- **Finish:** {sdna.get('finish', '')}",
            f"- **Avoid:** {sdna.get('avoid', '')}",
            f"- **Feel:** {sdna.get('feel', '')}",
        ]

    return "\n".join(lines) + "\n"


def render_review_markdown(report: dict[str, Any]) -> str:
    """Render a `review_video` result into a creator-ready Fix Sheet."""
    tel = report.get("telemetry") or {}
    rev = report.get("review")
    sp = tel.get("speech") or {}
    pace = f"{sp['wpm']} WPM" if sp.get("has_speech") and sp.get("wpm") else "WPM unknown"
    creator = report.get("creator") or "Creator"

    def _fmt_sec(val: Any) -> str:
        return "none" if val is None else f"{val}s"

    lines = [
        f"# Video Review & Fix Sheet — {tel.get('filename', 'video.mp4')}",
        "",
        f"- **Creator / Platform:** `{creator}` · `{report.get('platform', 'tiktok')}`",
        f"- **Measured Telemetry:** `{tel.get('duration_s')}s` · `{tel.get('width')}x{tel.get('height')}` (`{tel.get('aspect')}`) · "
        f"`{tel.get('cut_count')}` cuts (`{tel.get('cuts_per_min')}/min`, max hold `{tel.get('max_static_hold_s')}s`) · "
        f"`{pace}` (first word `{_fmt_sec(sp.get('speech_start_s'))}`) · `{tel.get('integrated_lufs')} LUFS` / `{tel.get('true_peak_db')} dBTP`",
    ]
    if report.get("reference_delta"):
        lines.append("- **Reference Delta (Draft vs Ref):** " + " · ".join(
            f"{key} `{row['draft']} vs {row['reference']}`"
            for key, row in report["reference_delta"].items() if row.get("reference") is not None
        ))
    if isinstance(report.get("reference_parity"), dict):
        rp = report["reference_parity"]
        lp, ep, cuts = rp.get("look_parity") or {}, rp.get("energy_parity") or {}, rp.get("cuts_parity") or {}
        lines.append(
            f"- **Beside the example:** `{cuts.get('matched')}` of `{cuts.get('ref_cuts')}` cuts matched · "
            f"luma `{lp.get('luma_ratio')}x` · warmth `{lp.get('warmth_diff'):+.1f}` · "
            f"motion energy `{ep.get('energy_ratio')}x`"
            + (f" · SBS: `{rp['sbs_file']}`" if rp.get("sbs_file") else "")
        )
        lines += [f"  - {note}" for note in video_measure.parity_notes(rp)]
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
        lines.append("## Verdict: `MEASURED_ONLY` (Local Deterministic Telemetry)")
        sheets = tel.get("contact_sheets") or []
        if sheets:
            lines.append("")
            lines.append("### Contact Sheets for Visual Inspection ($0)")
            for spath in sheets:
                lines.append(f"- `{spath}`")
        cov = report.get("coverage") if isinstance(report.get("coverage"), dict) else None
        if cov:
            lines.append("")
            lines.append("### Coverage (Checked vs. Not Checked)")
            for item in cov.get("checked") or ():
                lines.append(f"- ✓ {item}")
            for item in cov.get("not_checked") or ():
                lines.append(f"- – NOT CHECKED: {item}")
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

    vd = rev.get("virality_diagnosis") or {}
    if isinstance(vd, dict) and any(vd.values()):
        lines += [
            "",
            f"### Why It Will / Won't Go Viral (`{vd.get('viral_potential', 'n/a')}`)",
            f"- **Primary Viral Bottleneck:** {vd.get('primary_viral_bottleneck', '')}",
            f"- **0–3s Scroll-Stop Cause:** {vd.get('scroll_stop_0_3s_cause', '')}",
            f"- **Retention Engine:** {vd.get('retention_engine', '')}",
            f"- **Share / Save Trigger:** {vd.get('share_save_trigger', '')}",
            f"- **Comment / DM Trigger:** {vd.get('comment_dm_trigger', '')}",
        ]

    cg = rev.get("competitor_gap") or {}
    if isinstance(cg, dict) and any(cg.values()):
        lines += [
            "",
            "### Gap vs. Viral Competitors",
            f"- **Closest Viral Benchmark:** {cg.get('closest_viral_benchmark', '')}",
            f"- **What the Viral Winner Does Better:** {cg.get('what_competitor_does_better', '')}",
            f"- **Stealable Mechanic (Zero IP Copy):** {cg.get('stealable_mechanic', '')}",
        ]

    rewrites = rev.get("constructive_rewrites") or []
    if isinstance(rewrites, list) and rewrites:
        lines += [
            "",
            "### Constructive Rewrites From Your Video (Before -> Viral Upgrade)",
            "| Element | What You Did | Viral Upgrade Example (Shoot This) | Expected Metric Lift |",
            "|---|---|---|---|",
        ]
        for rw in rewrites:
            if not isinstance(rw, dict):
                continue
            lines.append(
                f"| **{str(rw.get('element', '')).replace('|', '/')}** | "
                f"{str(rw.get('what_you_did', '')).replace('|', '/')} | "
                f"{str(rw.get('viral_upgrade_example', '')).replace('|', '/')} | "
                f"`{str(rw.get('expected_metric_lift', '')).replace('|', '/')}` |"
            )

    if rev.get("next_video_drill"):
        lines += ["", f"### 1 Drill for Your Next Video", f"> {rev.get('next_video_drill')}"]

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
