"""Pre-Verdict Gemini Multimodal Critic (`adapters/critic.py`).

Watches a rendered `output.mp4` (and optionally an accepted `reference.mp4`) using
`adapters.providers.google.analyze_video()` (`gemini-4-argon`, native video + audio) and returns a
strict structured JSON quality rubric plus actionable `$0` local layout/timing/caption/audio fixes
before presenting the render for human Verdict.

Architecture note: `adapters/` MUST NEVER import `core/`. This module uses only stdlib and
`adapters.providers.google`.
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from adapters.providers import PreSendError, google as google_provider

DEFAULT_CRITIC_MODEL = "gemini-4-argon"
MAX_PROXY_SECONDS = 90.0
MAX_PROXY_BYTES = 14 * 1024 * 1024

CRITIC_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "overall_score": {"type": "NUMBER"},
        "verdict": {"type": "STRING", "enum": ["pass", "local_fix", "regenerate"]},
        "hook_0_2s": {
            "type": "OBJECT",
            "properties": {"score": {"type": "NUMBER"}, "notes": {"type": "STRING"}},
            "required": ["score", "notes"],
        },
        "reference_fidelity": {
            "type": "OBJECT",
            "properties": {"score": {"type": "NUMBER"}, "notes": {"type": "STRING"}},
            "required": ["score", "notes"],
        },
        "typography_and_layout": {
            "type": "OBJECT",
            "properties": {"score": {"type": "NUMBER"}, "notes": {"type": "STRING"}},
            "required": ["score", "notes"],
        },
        "audio_and_pacing": {
            "type": "OBJECT",
            "properties": {"score": {"type": "NUMBER"}, "notes": {"type": "STRING"}},
            "required": ["score", "notes"],
        },
        "closing_frame": {
            "type": "OBJECT",
            "properties": {"score": {"type": "NUMBER"}, "notes": {"type": "STRING"}},
            "required": ["score", "notes"],
        },
        "strengths": {"type": "ARRAY", "items": {"type": "STRING"}},
        "blocking_defects": {"type": "ARRAY", "items": {"type": "STRING"}},
        "ai_slop_detected": {"type": "BOOLEAN"},
        "fabricated_motion_graphics_detected": {"type": "BOOLEAN"},
        "local_zero_cost_fixes": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "target": {
                        "type": "STRING",
                        "enum": [
                            "captions",
                            "hook_overlay",
                            "layout",
                            "framing",
                            "end_frame",
                            "scrim_polarity",
                            "audio_mix",
                            "pacing_cuts",
                            "scene_html",
                        ],
                    },
                    "action": {"type": "STRING"},
                    "detail": {"type": "STRING"},
                },
                "required": ["target", "action", "detail"],
            },
        },
    },
    "required": [
        "overall_score",
        "verdict",
        "hook_0_2s",
        "reference_fidelity",
        "typography_and_layout",
        "audio_and_pacing",
        "closing_frame",
        "strengths",
        "blocking_defects",
        "local_zero_cost_fixes",
    ],
}


class NoProxy(RuntimeError, PreSendError):
    """The small copy that would leave could not be made, so nothing left."""


def prepare_critic_clip(video_path: Path, out_mp4: Path, *, max_s: float = MAX_PROXY_SECONDS) -> Path:
    """Create a lightweight 480p 15fps H.264/AAC proxy (<= 14 MB) preserving audio for Gemini review."""
    src = Path(video_path).resolve()
    dst = Path(out_mp4).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.stat().st_size <= MAX_PROXY_BYTES and max_s >= 300:
        return src
    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-t",
        f"{max(5.0, float(max_s)):.2f}",
        "-vf",
        "fps=15,scale='if(gt(iw,ih),854,-2)':'if(gt(iw,ih),-2,854)':force_original_aspect_ratio=decrease,pad=ceil(iw/2)*2:ceil(ih/2)*2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "28",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-ac",
        "1",
        "-movflags",
        "+faststart",
        str(dst),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, stdin=subprocess.DEVNULL)
    if proc.returncode != 0 or not dst.is_file() or dst.stat().st_size < 1024:
        raise NoProxy(f"Failed to build critic proxy for {src}: {(proc.stderr or '').strip()[-400:]}")
    return dst


def _build_critic_prompt(
    *,
    style_slug: str,
    brand_name: str,
    has_reference: bool,
    blueprint: dict[str, Any] | None = None,
    language: str = "",
    dialect: str = "",
    telemetry_block: str = "",
) -> str:
    bp_snippet = ""
    if isinstance(blueprint, dict) and blueprint:
        bp_snippet = "\nREFERENCE BLUEPRINT SUMMARY:\n" + json.dumps(blueprint, ensure_ascii=False)[:2400]
    tel_snippet = f"\n{telemetry_block.strip()}\n" if telemetry_block and telemetry_block.strip() else ""
    ref_clause = (
        "You are watching TWO videos: Video 1 is OUR RENDERED OUTPUT, and Video 2 is the ACCEPTED REFERENCE BENCHMARK. "
        "Compare our rendered output ruthlessly against the reference's hook punch, visual craft, typography, pacing, audio mix, and closing frame."
        if has_reference
        else "You are watching OUR RENDERED OUTPUT (no reference video supplied). Evaluate it ruthlessly against commercial-grade social/YouTube craft."
    )
    lang_clause = ""
    if language:
        d_str = f" ({dialect} dialect)" if dialect else ""
        lang_clause = f" · Spoken/Copy Language: `{language}`{d_str} (NEVER penalize non-English speech/copy for not being English)."
    return (
        f"Act as a senior Creative Director performing a Pre-Verdict Craft Audit.\n"
        f"Style Pack: `{style_slug or 'unspecified'}` · Account / Brand: `{brand_name or 'unspecified'}`{lang_clause}\n"
        f"{ref_clause}\n\n"
        "Score EVERY dimension from 0.0 to 10.0 and be honest (do NOT inflate scores):\n"
        "1. `hook_0_2s`: Frame-0 visual pattern interrupt + spoken tension hook inside 0.0–2.0 s. Does it stop a cold-feed scroll?\n"
        "2. `reference_fidelity`: Does visual grammar, surface polarity (light vs dark), framing, presenter realism, physical plausibility, and energy match the Style Pack & Reference? Flag as a `blocking_defect` (forcing `verdict: regenerate` for footage/presenter/physics defects (a)–(b), or `local_fix` via `scene_html` / `regenerate` for fabricated motion graphics (c)) if (a) an AI presenter or visual looks plastic/waxy/over-smiling, carries synthetic neon cyan/magenta blockbuster AI glow, or stays static on screen > 10 s without cutaways on a fast creator reel, (b) any shot has an AI physics, anatomy, or hand-prop contact break — such as luggage/bags rolling or gliding by themselves without a hand gripping the extended handle, floating/detached objects, morphing props, or warped hands/limbs, OR (c) motion graphics show fabricated/made-up SaaS fluff instead of a real grounded story — such as invented placeholder dashboards, fake progress checkmarks (`Script ✓ Voice ✓`), floating glassmorphism buzzword pills, fake credit/price cards, or made-up metrics.\n"
        "3. `typography_and_layout`: Phone legibility, safe-zone clearance, zero face/forehead/subject collisions, zero clipped chips/headers, zero dark scrim over bright daylight, word-by-word caption sync. Flag as a `blocking_defect` or `local_zero_cost_fix` if 9:16 captions sit below 82% height (colliding with bottom player bar), look smaller/dimmer than the reference, or if in-scene scrolls/dates/diagram labels are too small to read comfortably on a phone.\n"
        "4. `audio_and_pacing`: Natural human voice cadence, zero robotic pauses/dead air, clean music bed + ducking + foley cohesion. STRICT 4-SECOND INTERACTIVE VISUAL STATE RULE: flag as a `blocking_defect` any UI screen, platform diagram, chart, or static graphic held motionless > 5.0 s without camera zoom/pan, live cursor/typing/state transition, or presenter cutback!\n"
        "5. `closing_frame`: Earned, cohesive close matching the film's visual world (never dead black void or generic corporate bullet sheet unless appropriate; logo sized cleanly, zero subject collision).\n\n"
        "VERDICT RULES:\n"
        "- Set `ai_slop_detected: true` whenever the render shows waxy/plastic presenters, neon cyan/magenta blockbuster glow, obsidian/wet-black CGI stock tropes, volumetric smoke, floating glass shards, or physics/hand-prop breaks — and include each issue in `blocking_defects`.\n"
        "- Set `fabricated_motion_graphics_detected: true` whenever motion graphics show invented placeholder SaaS dashboards, fake progress checkmarks (`Script ✓ Voice ✓`), floating glassmorphism buzzword pills, fake credit/price popups, fabricated notifications, or unverified metrics instead of a real grounded story — and include each issue in `blocking_defects`.\n"
        "- `pass`: overall_score >= 8.0, ZERO blocking_defects, `ai_slop_detected: false`, and `fabricated_motion_graphics_detected: false`.\n"
        "- `local_fix`: underlying footage/voice is usable, and defects can be fixed at $0 locally (caption timing/size, upper hook layout, Light/Dark scrim polarity, closing mode/anchor, audio ducking/tight cuts, Three.js/HTML scene tweak). List concrete actionable items in `local_zero_cost_fixes`.\n"
        "- `regenerate`: fundamental footage, presenter realism, voice quality, or script defect requires paid re-generation.\n"
        f"{bp_snippet}{tel_snippet}\n"
        "Return strict JSON matching the provided schema."
    )


def critique_render(
    output_mp4: Path,
    *,
    reference_mp4: Path | None = None,
    style_slug: str = "",
    brand_name: str = "",
    blueprint: dict[str, Any] | None = None,
    language: str = "",
    dialect: str = "",
    telemetry_block: str = "",
    work_dir: Path | None = None,
    model: str = DEFAULT_CRITIC_MODEL,
    thinking: str = "medium",
    api_key: str | None = None,
) -> dict[str, Any]:
    """Run Pre-Verdict Gemini multimodal critique on `output_mp4` (optionally paired with `reference_mp4`)."""
    out_path = Path(output_mp4).resolve()
    if not out_path.is_file():
        raise FileNotFoundError(f"Output MP4 not found: {out_path}")

    ref_path = Path(reference_mp4).resolve() if reference_mp4 and Path(reference_mp4).is_file() else None
    prompt = _build_critic_prompt(
        style_slug=style_slug,
        brand_name=brand_name,
        has_reference=ref_path is not None,
        blueprint=blueprint,
        language=language,
        dialect=dialect,
        telemetry_block=telemetry_block,
    )

    tmp_ctx = tempfile.TemporaryDirectory() if work_dir is None else None
    try:
        scratch = Path(work_dir).resolve() if work_dir is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
        scratch.mkdir(parents=True, exist_ok=True)
        out_proxy = prepare_critic_clip(out_path, scratch / "critic_output_proxy.mp4")
        extra_videos: list[tuple[Path, float | None]] = []
        if ref_path is not None:
            ref_proxy = prepare_critic_clip(ref_path, scratch / "critic_reference_proxy.mp4")
            extra_videos.append((ref_proxy, None))

        res = google_provider.analyze_video(
            out_proxy,
            system="You are a ruthless senior Creative Director auditing rendered videos. Return strict JSON matching the schema.",
            prompt=prompt,
            schema=CRITIC_RESPONSE_SCHEMA,
            model=model,
            max_tokens=8192,
            thinking=thinking,
            extra_videos=extra_videos,
        )
        parsed = res.get("answer")
        if not isinstance(parsed, dict):
            raise RuntimeError("Gemini critic returned non-object JSON payload.")

        return {
            "style": style_slug,
            "brand": brand_name,
            "output_mp4": str(out_path),
            "reference_mp4": str(ref_path) if ref_path else None,
            "model": model,
            "cost_usd": round(float(res.get("usd") or 0.0), 6),
            "tokens": res.get("usage") or {},
            **parsed,
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


SPEECH_CRITIC_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "natural_native": {"type": "BOOLEAN"},
        "overall_score": {"type": "NUMBER"},
        "verdict": {"type": "STRING", "enum": ["pass", "regenerate"]},
        "detected_language": {"type": "STRING"},
        "detected_dialect": {"type": "STRING"},
        "flagged_words": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "word": {"type": "STRING"},
                    "timestamp_s": {"type": "NUMBER"},
                    "issue": {
                        "type": "STRING",
                        "enum": ["mispronounced", "slurred", "wrong_dialect", "garbled", "missing"],
                    },
                    "detail": {"type": "STRING"},
                },
                "required": ["word", "issue", "detail"],
            },
        },
        "blocking_defects": {"type": "ARRAY", "items": {"type": "STRING"}},
        "notes": {"type": "STRING"},
    },
    "required": [
        "natural_native",
        "overall_score",
        "verdict",
        "flagged_words",
        "blocking_defects",
        "notes",
    ],
}

SOUND_CRITIC_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "overall_score": {"type": "NUMBER"},
        "verdict": {"type": "STRING", "enum": ["pass", "local_fix", "regenerate"]},
        "voice_clarity": {"type": "NUMBER"},
        "sfx_pleasantness": {"type": "NUMBER"},
        "music_balance": {"type": "NUMBER"},
        "archetype_match": {"type": "BOOLEAN"},
        "harsh_or_synthetic_cues": {"type": "ARRAY", "items": {"type": "STRING"}},
        "blocking_defects": {"type": "ARRAY", "items": {"type": "STRING"}},
        "local_zero_cost_fixes": {"type": "ARRAY", "items": {"type": "STRING"}},
        "notes": {"type": "STRING"},
    },
    "required": [
        "overall_score",
        "verdict",
        "voice_clarity",
        "sfx_pleasantness",
        "music_balance",
        "archetype_match",
        "harsh_or_synthetic_cues",
        "blocking_defects",
        "local_zero_cost_fixes",
        "notes",
    ],
}


def critique_speech(
    clip_mp4: Path,
    *,
    language: str,
    dialect: str = "",
    expected_script: str = "",
    transcript: str = "",
    work_dir: Path | None = None,
    model: str = DEFAULT_CRITIC_MODEL,
) -> dict[str, Any]:
    """Dedicated Speech & Dialect Gate (rule 8b).

    Audits spoken native naturalness, mispronunciations, slurs, garbled words, and dialect drift
    (e.g. ekavian vs ijekavian vs ikavian). Any flagged word is automatically treated as blocking.
    """
    out_path = Path(clip_mp4).resolve()
    if not out_path.is_file():
        raise FileNotFoundError(f"Clip MP4 not found: {out_path}")

    dialect_clause = f" ({dialect} dialect)" if dialect else ""
    script_clause = f"\nEXPECTED SCRIPT:\n{expected_script.strip()}\n" if expected_script.strip() else ""
    trans_clause = f"\nSCRIPT-BLIND TRANSCRIPT:\n{transcript.strip()}\n" if transcript.strip() else ""
    prompt = (
        f"You are a ruthless native-language Speech & Dialect Director auditing spoken audio in `{language}`{dialect_clause}.\n"
        "Listen ONLY to the spoken words, pronunciation, prosody, and dialect accuracy.\n"
        "Answer strictly:\n"
        f"1. Does this sound like natural native speech in `{language}`{dialect_clause}?\n"
        "2. Name EVERY single word that is mispronounced, slurred, garbled, missing, or in the wrong dialect "
        "(for example ikavian or ekavian words inside an ijekavian read, foreign accent artifacts, broken brand names or numbers).\n"
        "3. Do NOT gloss over minor errors: every flagged word is blocking and requires `verdict: regenerate`.\n"
        f"{script_clause}{trans_clause}\n"
        "Return strict JSON matching the schema."
    )

    tmp_ctx = tempfile.TemporaryDirectory() if work_dir is None else None
    try:
        scratch = Path(work_dir).resolve() if work_dir is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
        scratch.mkdir(parents=True, exist_ok=True)
        out_proxy = prepare_critic_clip(out_path, scratch / "critic_speech_proxy.mp4")
        res = google_provider.analyze_video(
            out_proxy,
            system="You are a strict native-language speech and dialect auditor. Return strict JSON.",
            prompt=prompt,
            schema=SPEECH_CRITIC_SCHEMA,
            model=model,
            max_tokens=8192,
            thinking="medium",
        )
        parsed = res.get("answer")
        if not isinstance(parsed, dict):
            raise RuntimeError("Gemini speech critic returned non-object JSON payload.")
        flagged = list(parsed.get("flagged_words") or [])
        blocking = list(parsed.get("blocking_defects") or [])
        for fw in flagged:
            if isinstance(fw, dict) and fw.get("word"):
                msg = f"[{fw.get('issue', 'speech')}] \"{fw['word']}\": {fw.get('detail', '')}".strip()
                if msg not in blocking:
                    blocking.append(msg)
        verdict = "regenerate" if (flagged or blocking or not parsed.get("natural_native")) else str(parsed.get("verdict") or "pass")
        return {
            "mode": "speech",
            "language": language,
            "dialect": dialect,
            "output_mp4": str(out_path),
            "model": model,
            "cost_usd": round(float(res.get("usd") or 0.0), 6),
            "tokens": res.get("usage") or {},
            **parsed,
            "flagged_words": flagged,
            "blocking_defects": blocking,
            "verdict": verdict,
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def critique_sound(
    clip_mp4: Path,
    *,
    reference_mp4: Path | None = None,
    style_slug: str = "",
    language: str = "",
    dialect: str = "",
    work_dir: Path | None = None,
    model: str = DEFAULT_CRITIC_MODEL,
) -> dict[str, Any]:
    """Dedicated Sound & Mix Gate (rule 8g)."""
    out_path = Path(clip_mp4).resolve()
    if not out_path.is_file():
        raise FileNotFoundError(f"Clip MP4 not found: {out_path}")
    ref_path = Path(reference_mp4).resolve() if reference_mp4 and Path(reference_mp4).is_file() else None
    ref_note = "Compare Video 1's sound mix directly against Video 2 (Reference)." if ref_path else "Evaluate the audio mix on its own."
    lang_note = (
        f"Expected spoken language: `{language}`" + (f" ({dialect} dialect)" if dialect else "") + ". "
        "NEVER penalize non-English narration for not being English; judge vocal clarity, loudness, and mix balance in its own language.\n"
        if language
        else "Narration may be in any language (English, Serbian, Montenegrin, Croatian, etc.) — NEVER penalize non-English narration for not being English.\n"
    )
    prompt = (
        f"You are a senior Sound Designer auditing the audio mix for Style `{style_slug or 'unspecified'}`.\n"
        f"{ref_note}\n"
        f"{lang_note}"
        "Judge: (1) voice clarity & naturalness, (2) SFX texture pleasantness (real tactile materials vs harsh/synthetic blips/whooshes), "
        "(3) SFX density and volume balance under voice (never overpowering or sharp), (4) music archetype match against reference "
        "(music present iff reference uses music, ducked cleanly under voice; if the Style uses voice-only or voice + subtle tactile foley "
        "with NO music bed, score `music_balance` neutrally >= 8.0 instead of penalizing absent music).\n"
        "Report ONLY audio cues that are clearly audible in the waveform — do NOT invent buzzers, ticks, or SFX that are not clearly heard. "
        "List every harsh, synthetic, or overly loud cue in `harsh_or_synthetic_cues`. Return strict JSON."
    )

    tmp_ctx = tempfile.TemporaryDirectory() if work_dir is None else None
    try:
        scratch = Path(work_dir).resolve() if work_dir is not None else Path(tmp_ctx.name)  # type: ignore[union-attr]
        scratch.mkdir(parents=True, exist_ok=True)
        out_proxy = prepare_critic_clip(out_path, scratch / "critic_sound_proxy.mp4")
        extra_videos: list[tuple[Path, float | None]] = []
        if ref_path is not None:
            extra_videos.append((prepare_critic_clip(ref_path, scratch / "critic_sound_ref_proxy.mp4"), None))
        res = google_provider.analyze_video(
            out_proxy,
            system="You are a senior sound designer and mix auditor. Return strict JSON.",
            prompt=prompt,
            schema=SOUND_CRITIC_SCHEMA,
            model=model,
            max_tokens=8192,
            thinking="medium",
            extra_videos=extra_videos,
        )
        parsed = res.get("answer")
        if not isinstance(parsed, dict):
            raise RuntimeError("Gemini sound critic returned non-object JSON payload.")
        return {
            "mode": "sound",
            "style": style_slug,
            "output_mp4": str(out_path),
            "reference_mp4": str(ref_path) if ref_path else None,
            "model": model,
            "cost_usd": round(float(res.get("usd") or 0.0), 6),
            "tokens": res.get("usage") or {},
            **parsed,
        }
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


def critique_static(
    image_path: Path,
    *,
    system: str,
    prompt: str,
    schema: dict[str, Any],
    reference_paths: list[Path] | tuple[Path, ...] = (),
    model: str = DEFAULT_CRITIC_MODEL,
    record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit one rendered static creative PNG (optionally paired with reference logo/product images)."""
    out_path = Path(image_path).resolve()
    if not out_path.is_file():
        raise FileNotFoundError(f"Static output image not found: {out_path}")
    refs = [Path(p).resolve() for p in reference_paths if p and Path(p).is_file()]
    res = google_provider.analyze_images(
        [out_path, *refs],
        system=system,
        prompt=prompt,
        schema=schema,
        record=record,
        model=model,
        max_tokens=4096,
    )
    parsed = res.get("answer")
    if not isinstance(parsed, dict):
        raise RuntimeError("Static critic returned non-object JSON payload.")
    return {
        "mode": "static",
        "output_png": str(out_path),
        "references": [str(r) for r in refs],
        "model": model,
        "cost_usd": round(float(res.get("usd") or 0.0), 6),
        "tokens": res.get("usage") or {},
        "raw": parsed,
    }
