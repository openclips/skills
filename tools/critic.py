#!/usr/bin/env python3
"""Pre-Verdict Gemini Critic CLI (`tools/critic.py`).

Watches a rendered `output.mp4` side-by-side with an optional accepted Reference
video using `gemini-4-argon` and outputs a structured 5-dimension critique + actionable `$0`
local fixes before asking a human for a Verdict.

Examples:
    .venv/bin/python tools/critic.py --output path/to/output.mp4 --style faceless-story --brand "Northwind"
    .venv/bin/python tools/critic.py --output path/to/final.mp4 --reference path/to/ref.mp4 --out-json path/to/critic.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters import critic as critic_adapter  # noqa: E402


def _load_style_blueprint(style_slug: str) -> tuple[dict | None, Path | None]:
    """Return `(blueprint_dict, top_accepted_reference_mp4)` from `_library/style_research/<style>/`."""
    if not style_slug:
        return None, None
    bp_path = ROOT / "_library" / "style_research" / style_slug / "reference_blueprint.json"
    if not bp_path.is_file():
        return None, None
    try:
        bp = json.loads(bp_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    if not isinstance(bp, dict):
        return None, None
    accepted = bp.get("accepted_references") or []
    ref_mp4: Path | None = None
    if accepted and isinstance(accepted[0], dict):
        rel = accepted[0].get("local_video")
        if rel:
            cand = (ROOT / str(rel)).resolve()
            if cand.is_file():
                ref_mp4 = cand
    return bp, ref_mp4


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pre-Verdict Gemini Multimodal Critic (visual, speech, sound).")
    parser.add_argument("--output", required=True, type=Path, help="Rendered output MP4 to critique.")
    parser.add_argument("--mode", choices=("visual", "speech", "sound"), default="visual", help="Audit mode (default: visual).")
    parser.add_argument("--reference", type=Path, help="Optional reference MP4 (defaults to accepted local ref for --style if present).")
    parser.add_argument("--style", default="", help="Style Pack slug (e.g. faceless-story).")
    parser.add_argument("--brand", default="", help="Brand / Account display name.")
    parser.add_argument("--language", default="", help="Spoken language for `--mode speech` (e.g. sr-Latn, cnr-Latn, en).")
    parser.add_argument("--dialect", default="", help="Optional dialect hint for `--mode speech` (e.g. ijekavian, ekavian).")
    parser.add_argument("--script", default="", help="Expected spoken script text for `--mode speech`.")
    parser.add_argument("--transcript", default="", help="Optional script-blind transcript for `--mode speech`.")
    parser.add_argument("--model", default=critic_adapter.DEFAULT_CRITIC_MODEL, help="Gemini model ID.")
    parser.add_argument("--out-json", type=Path, help="Optional path to write critic JSON report (defaults to <output dir>/critic.json).")
    args = parser.parse_args(argv)

    blueprint, auto_ref = _load_style_blueprint(args.style)
    ref_mp4 = args.reference if args.reference is not None else auto_ref

    if args.mode == "speech":
        if not args.language:
            parser.error("--mode speech requires --language (e.g. --language sr-Latn --dialect ekavian)")
        result = critic_adapter.critique_speech(
            args.output,
            language=args.language,
            dialect=args.dialect,
            expected_script=args.script,
            transcript=args.transcript,
            model=args.model,
        )
    elif args.mode == "sound":
        result = critic_adapter.critique_sound(
            args.output,
            reference_mp4=ref_mp4,
            style_slug=args.style,
            language=args.language,
            dialect=args.dialect,
            model=args.model,
        )
    else:
        result = critic_adapter.critique_render(
            args.output,
            reference_mp4=ref_mp4,
            style_slug=args.style,
            brand_name=args.brand,
            blueprint=blueprint,
            language=args.language,
            dialect=args.dialect,
            model=args.model,
        )

    default_name = "critic.json" if args.mode == "visual" else f"critic_{args.mode}.json"
    out_json = args.out_json or (args.output.resolve().parent / default_name)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(
        f"CRITIC [{args.mode.upper()}] VERDICT: {str(result.get('verdict', '')).upper()} "
        f"({float(result.get('overall_score') or 0):.1f}/10, ${float(result.get('cost_usd') or 0):.4f})"
    )
    if args.mode == "speech":
        for fw in result.get("flagged_words") or []:
            print(f"  ! [{fw.get('issue')}] \"{fw.get('word')}\": {fw.get('detail')}")
    elif args.mode == "sound":
        print(f"  - voice={result.get('voice_clarity')}/10 sfx={result.get('sfx_pleasantness')}/10 music={result.get('music_balance')}/10 match={result.get('archetype_match')}")
        for cue in result.get("harsh_or_synthetic_cues") or []:
            print(f"  ! harsh/synthetic: {cue}")
    else:
        for axis in ("hook_0_2s", "reference_fidelity", "typography_and_layout", "audio_and_pacing", "closing_frame"):
            item = result.get(axis) or {}
            print(f"  - {axis}: {item.get('score')}/10 — {item.get('notes', '')[:120]}")
        fixes = result.get("local_zero_cost_fixes") or []
        if fixes:
            print(f"  $0 local fixes ({len(fixes)}):")
            for fx in fixes:
                print(f"    * [{fx.get('target')}] {fx.get('action')}: {fx.get('detail')}")
    print(f"Saved -> {out_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
