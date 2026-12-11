#!/usr/bin/env python3
"""Zero-cost (`$0`) CLI wrapper around `adapters/scene_analysis.py` for Poster & Motion Composition.

Inspects all generated video takes (and optional music bed) inside a run folder and writes
`edit/scene_analysis.json` with real picture cuts, YuNet face/chin boxes, 3x5 clear zones,
light/dark surface polarity, recommended poster/caption anchors, and music phrase onsets.

Example:
    .venv/bin/python tools/scene_analyze.py <run_dir>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from adapters import scene_analysis, video_engine  # noqa: E402


def _load_words(path: Path | None) -> list[dict] | None:
    if path is None or not path.is_file():
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(doc, list):
        return [w for w in doc if isinstance(w, dict)]
    if isinstance(doc, dict):
        if isinstance(doc.get("words"), list):
            return [w for w in doc["words"] if isinstance(w, dict)]
        # Also support compiled timeline.json captions -> words
        caps = ((doc.get("tracks") or {}).get("captions") or ())
        out: list[dict] = []
        for cap in caps:
            if isinstance(cap, dict) and isinstance(cap.get("words"), list):
                out.extend(w for w in cap["words"] if isinstance(w, dict))
            elif isinstance(cap, dict) and cap.get("text"):
                out.append({"word": cap["text"], "start": cap.get("start", 0.0), "end": cap.get("end", 0.0)})
        return out or None
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze generated run clips & music into edit/scene_analysis.json ($0), or build word-labeled frame grids."
    )
    parser.add_argument("run_dir", type=Path, help="Path to a run directory (containing raw/ and edit/) or a video file with --grid.")
    parser.add_argument("--out", type=Path, help="Output JSON path (or grid output directory when --grid is set).")
    parser.add_argument("--grid", action="store_true", help="Build word-labeled contact-sheet grids (timestamp + transcript below each frame).")
    parser.add_argument("--video", type=Path, help="Explicit video path for --grid (defaults to run_dir if a file, or first raw/out MP4).")
    parser.add_argument("--transcript", type=Path, help="Optional word-timestamps JSON or timeline.json for --grid captions.")
    parser.add_argument("--start", type=float, default=0.0, help="Grid start time in seconds.")
    parser.add_argument("--end", type=float, default=None, help="Grid end time in seconds.")
    parser.add_argument("--every", type=float, default=None, help="Sample one frame every N seconds.")
    parser.add_argument("--every-frame", action="store_true", help="Sample every frame in the requested range (up to 240 frames).")
    parser.add_argument("--around", type=str, default=None, help="Locate spoken phrase in transcript and sample +/- --padding seconds around it.")
    parser.add_argument("--padding", type=float, default=1.0, help="Seconds of padding before/after --around phrase.")
    parser.add_argument("--cols", type=int, default=4, help="Grid columns per sheet.")
    parser.add_argument("--rows", type=int, default=3, help="Grid rows per sheet.")
    parser.add_argument("--cell", type=int, default=480, help="Cell width in pixels.")
    args = parser.parse_args(argv)

    target = args.run_dir.resolve()
    if args.grid:
        vid = args.video.resolve() if args.video else (target if target.is_file() else None)
        if vid is None:
            for cand_dir in (target / "out", target / "raw"):
                if cand_dir.is_dir():
                    mp4s = sorted(cand_dir.glob("*.mp4"))
                    if mp4s:
                        vid = mp4s[0]
                        break
        if vid is None or not vid.is_file():
            raise SystemExit(f"No video found for --grid under {target}")
        out_dir = args.out.resolve() if args.out else ((target / "edit" / "grids") if target.is_dir() else (vid.parent / "grids"))
        words = _load_words(args.transcript.resolve()) if args.transcript else None
        if words is None and target.is_dir():
            words = _load_words(target / "edit" / "timeline.json")
        res = video_engine.build_transcript_grid(
            vid,
            out_dir,
            words=words,
            start_s=args.start,
            end_s=args.end,
            every_s=args.every,
            every_frame=args.every_frame,
            around_phrase=args.around,
            padding_s=args.padding,
            cols=args.cols,
            rows=args.rows,
            cell_w=args.cell,
        )
        print(json.dumps(res, indent=2))
        return 0

    run_dir = target
    raw_dir = run_dir / "raw"
    videos = sorted(p for p in raw_dir.glob("*.mp4")) if raw_dir.is_dir() else []
    music = next((p for p in sorted(raw_dir.glob("*.mp3"))), None) if raw_dir.is_dir() else None
    out_path = args.out or (run_dir / "edit" / "scene_analysis.json")
    report = scene_analysis.analyze_run_media(videos, music_path=music, out_json=out_path)
    print(json.dumps({
        "out": str(out_path),
        "clip_count": report["clip_count"],
        "surface_polarity": report["surface_polarity"],
        "median_luma": report["median_luma"],
        "music_first_onset_s": (report.get("music") or {}).get("first_onset_s"),
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
