#!/usr/bin/env python3
"""OpenClips Video Lab CLI — Full-Video Creative Review & Trending Video Deconstructor.

Two modes backed by one deterministic Layer-1 (FFprobe/FFmpeg/OpenCV/ASR + optional Seed Audio 1.5)
+ native audiovisual Layer-2 (`gemini-4-argon`, thinking=medium) engine:

1. `deconstruct`: Reverse-engineer any trending/viral video (local MP4 or public TikTok/YT/IG/X URL)
   into a timestamped Hook + Beat Map + Counterfactual Virality Analysis + Remix Brief +
   `reference_blueprint.json`.
2. `review`: Audit any team/creator/rendered video end-to-end (0.0s to final frame — never just 3s),
   optionally side-by-side against a viral reference MP4 or `reference_blueprint.json`, outputting
   a prioritized Creator Fix Sheet (`SHIP / FIX_AND_SHIP / RESHOOT`).

Examples:
    python -m tools.video_lab deconstruct https://www.youtube.com/shorts/... --brand "Acme" --out-dir ./out
    python -m tools.video_lab deconstruct ref.mp4 --deep-audio --save-blueprint ./reference_blueprint.json
    python -m tools.video_lab review draft.mp4 --reference ref.mp4 --creator "Alex" --platform tiktok
    python -m tools.video_lab review draft.mp4 --telemetry-only
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters import video_lab  # noqa: E402


def _read_maybe_file(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    p = Path(val).expanduser()
    if p.is_file():
        return p.read_text(encoding="utf-8")
    return val


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="OpenClips Video Lab: full-video creative review and trending/viral video deconstructor."
    )
    sub = parser.add_subparsers(dest="mode", required=True)

    # --- deconstruct ---
    p_dec = sub.add_parser("deconstruct", help="Deconstruct an external trending/viral video (URL or MP4) into a Blueprint + Remix Brief.")
    p_dec.add_argument("source", help="Local MP4 file path or public TikTok / YouTube / Instagram / X URL.")
    p_dec.add_argument("--brand", default="", help="Target brand name for the remix brief.")
    p_dec.add_argument("--brand-context", default="", help="Inline text or path to a brand/guardrails markdown file.")
    p_dec.add_argument("--platform", default="tiktok", help="Target platform (tiktok, reels, shorts, youtube, linkedin).")
    p_dec.add_argument("--language", default="", help="Spoken language hint for ASR (e.g. en, sr, hr, cnr).")
    p_dec.add_argument("--output-language", default="en", help="Language for human-facing prose output (e.g. en, bhs, sr).")
    p_dec.add_argument("--deep-audio", action="store_true", help="Run BytePlus Seed Audio 1.5 3-stem separation (speaker/sfx/bgm).")
    p_dec.add_argument("--no-transcribe", action="store_true", help="Skip external ASR pass (rely only on Gemini native audio).")
    p_dec.add_argument("--telemetry-only", action="store_true", help="Run only $0 local Layer-1 deterministic telemetry.")
    p_dec.add_argument("--model", default=video_lab.DEFAULT_ANALYSIS_MODEL, help="Multimodal analysis model ID.")
    p_dec.add_argument("--thinking", default=video_lab.DEFAULT_THINKING, help="Gemini thinking level (low, medium, high).")
    p_dec.add_argument("--save-blueprint", type=Path, help="Optional extra path to save `reference_blueprint.json`.")
    p_dec.add_argument("--out-dir", type=Path, help="Output directory for JSON, Markdown, and blueprint files.")

    # --- review ---
    p_rev = sub.add_parser("review", help="Review a video end-to-end (0.0s to end) and generate a Creator Fix Sheet.")
    p_rev.add_argument("video", help="Local MP4 file path or public video URL to review.")
    p_rev.add_argument("--reference", default=None, help="Optional viral reference MP4, URL, or `reference_blueprint.json`.")
    p_rev.add_argument("--brief", default="", help="Inline text or path to the assigned creative brief.")
    p_rev.add_argument("--creator", default="", help="Creator name for the Fix Sheet header.")
    p_rev.add_argument("--style", default="", help="Optional Style Pack slug.")
    p_rev.add_argument("--brand", default="", help="Brand name.")
    p_rev.add_argument("--brand-guardrails", default="", help="Inline text or path to brand guardrails.")
    p_rev.add_argument("--platform", default="tiktok", help="Target platform (tiktok, reels, shorts, youtube, linkedin).")
    p_rev.add_argument("--language", default="", help="Spoken video language (e.g. en, sr-Latn, cnr-Latn).")
    p_rev.add_argument("--dialect", default="", help="Optional dialect hint (e.g. ijekavian, ekavian).")
    p_rev.add_argument("--output-language", default="en", help="Language for Fix Sheet prose (e.g. en, bhs, sr).")
    p_rev.add_argument("--deep-audio", action="store_true", help="Run BytePlus Seed Audio 1.5 3-stem separation.")
    p_rev.add_argument("--no-transcribe", action="store_true", help="Skip external ASR pass.")
    p_rev.add_argument("--telemetry-only", action="store_true", help="Run only $0 local Layer-1 deterministic checks.")
    p_rev.add_argument("--model", default=video_lab.DEFAULT_ANALYSIS_MODEL, help="Multimodal analysis model ID.")
    p_rev.add_argument("--thinking", default=video_lab.DEFAULT_THINKING, help="Gemini thinking level (low, medium, high).")
    p_rev.add_argument("--out-dir", type=Path, help="Output directory for JSON and Markdown Fix Sheet.")

    args = parser.parse_args(argv)

    if args.mode == "deconstruct":
        out_dir = (args.out_dir or (Path.cwd() / "video_lab_out" / "deconstruct")).resolve()
        out_dir.mkdir(parents=True, exist_ok=True)
        report = video_lab.deconstruct_video(
            args.source,
            brand_name=args.brand,
            brand_context=_read_maybe_file(args.brand_context),
            target_platform=args.platform,
            language=args.language,
            output_language=args.output_language,
            deep_audio=args.deep_audio,
            transcribe=not args.no_transcribe,
            telemetry_only=args.telemetry_only,
            model=args.model,
            thinking=args.thinking,
            work_dir=out_dir / "work",
        )
        md = video_lab.render_deconstruct_markdown(report)
        (out_dir / "deconstruct.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (out_dir / "deconstruct.md").write_text(md, encoding="utf-8")
        if isinstance(report.get("reference_blueprint"), dict):
            bp_txt = json.dumps(report["reference_blueprint"], indent=2, ensure_ascii=False) + "\n"
            (out_dir / "reference_blueprint.json").write_text(bp_txt, encoding="utf-8")
            if args.save_blueprint:
                args.save_blueprint.resolve().parent.mkdir(parents=True, exist_ok=True)
                args.save_blueprint.resolve().write_text(bp_txt, encoding="utf-8")
        print(md)
        print(f"[saved] {out_dir / 'deconstruct.md'} | {out_dir / 'deconstruct.json'}")
        return 0

    out_dir = (args.out_dir or (Path.cwd() / "video_lab_out" / "review")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    report = video_lab.review_video(
        args.video,
        reference_path=args.reference,
        brief=_read_maybe_file(args.brief),
        creator_name=args.creator,
        style_slug=args.style,
        brand_name=args.brand,
        brand_guardrails=_read_maybe_file(args.brand_guardrails),
        target_platform=args.platform,
        language=args.language,
        dialect=args.dialect,
        output_language=args.output_language,
        deep_audio=args.deep_audio,
        transcribe=not args.no_transcribe,
        telemetry_only=args.telemetry_only,
        model=args.model,
        thinking=args.thinking,
        work_dir=out_dir / "work",
    )
    md = video_lab.render_review_markdown(report)
    (out_dir / "review.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "review.md").write_text(md, encoding="utf-8")
    print(md)
    print(f"[saved] {out_dir / 'review.md'} | {out_dir / 'review.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
