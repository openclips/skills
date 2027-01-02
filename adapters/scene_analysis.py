"""Zero-cost (`$0`) local scene, spatial clear-zone, polarity, face, and audio onset analyzer.

Pure adapter: zero imports from `core/`. Runs after media generation and before
poster & motion graphics composition so caption placement, scrim polarity (light vs dark),
closing layout anchors, and music start offsets (`from_s`) are grounded in real rendered frames
and real audio envelopes instead of blind guesses.
"""
from __future__ import annotations

import json
import math
import statistics
from pathlib import Path

import cv2
import numpy as np

from adapters import audio as audio_adapter
from adapters import face as face_adapter
from adapters import video_engine

GRID_COLS = 3
GRID_ROWS = 5
ROW_NAMES = ("top", "upper", "middle", "lower", "bottom")
COL_NAMES = ("left", "center", "right")
LIGHT_SURFACE_LUMA = 145.0   # median luma >= 145/255 signals a Light-Mode surface (never apply #000 black scrim!)


def _frame_zones(frame_bgr: np.ndarray, face_box: dict | None = None) -> dict:
    """Measure luminance, edge busyness (Sobel), and face overlap across a 3x5 spatial grid."""
    h, w = frame_bgr.shape[:2]
    grey = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    gx = cv2.Sobel(grey, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(grey, cv2.CV_32F, 0, 1, ksize=3)
    edge = np.hypot(gx, gy)

    fx0 = fx1 = fy0 = fy1 = -1.0
    if face_box:
        fx0 = float(face_box["x"])
        fy0 = float(face_box["y"])
        fx1 = fx0 + float(face_box["w"])
        fy1 = fy0 + float(face_box["h"])

    grid: list[dict] = []
    for r in range(GRID_ROWS):
        y0 = int(round(r * h / GRID_ROWS))
        y1 = int(round((r + 1) * h / GRID_ROWS))
        for c in range(GRID_COLS):
            x0 = int(round(c * w / GRID_COLS))
            x1 = int(round((c + 1) * w / GRID_COLS))
            patch_luma = float(np.mean(grey[y0:y1, x0:x1])) if y1 > y0 and x1 > x0 else 0.0
            patch_busy = float(np.mean(edge[y0:y1, x0:x1])) if y1 > y0 and x1 > x0 else 0.0
            has_face = bool(face_box and x0 < fx1 and x1 > fx0 and y0 < fy1 and y1 > fy0)
            grid.append({
                "row": ROW_NAMES[r],
                "col": COL_NAMES[c],
                "box_norm": [round(c / GRID_COLS, 3), round(r / GRID_ROWS, 3), round((c + 1) / GRID_COLS, 3), round((r + 1) / GRID_ROWS, 3)],
                "luma": round(patch_luma, 1),
                "busyness": round(patch_busy, 1),
                "has_face": has_face,
            })

    median_luma = round(float(np.median(grey)), 1)
    upper_cells = [g for g in grid if g["row"] in ("top", "upper")]
    lower_cells = [g for g in grid if g["row"] in ("lower", "bottom")]
    upper_busy = statistics.mean(c["busyness"] for c in upper_cells) + (60.0 if any(c["has_face"] for c in upper_cells) else 0.0)
    lower_busy = statistics.mean(c["busyness"] for c in lower_cells) + (60.0 if any(c["has_face"] for c in lower_cells) else 0.0)
    upper_luma = round(statistics.mean(c["luma"] for c in upper_cells), 1)
    lower_luma = round(statistics.mean(c["luma"] for c in lower_cells), 1)

    clear_zones = [
        f"{g['row']}-{g['col']}"
        for g in sorted(grid, key=lambda cell: (cell["has_face"], cell["busyness"]))[:4]
        if not g["has_face"]
    ]
    rec_caption_band = "upper-safe" if (lower_busy > upper_busy + 10.0) else "lower-safe"
    if upper_busy <= lower_busy - 12.0:
        rec_poster_anchor = "top"
    elif lower_busy <= upper_busy - 12.0:
        rec_poster_anchor = "bottom"
    else:
        rec_poster_anchor = "split_top_bottom"

    return {
        "median_luma": median_luma,
        "polarity": "light" if median_luma >= LIGHT_SURFACE_LUMA else "dark",
        "upper_luma": upper_luma,
        "lower_luma": lower_luma,
        "upper_busyness": round(upper_busy, 1),
        "lower_busyness": round(lower_busy, 1),
        "clear_zones": clear_zones,
        "recommended_caption_band": rec_caption_band,
        "recommended_poster_anchor": rec_poster_anchor,
        "grid": grid,
    }


def _detect_face_box(frame_bgr: np.ndarray) -> dict | None:
    """Detect primary face box, eye y-ratio, and chin y-ratio via bundled YuNet."""
    if not face_adapter.available():
        return None
    h, w = frame_bgr.shape[:2]
    box = face_adapter.detect_face_box(frame_bgr)
    if box is None:
        return None
    x, y, bw, bh, eye_y = box["x"], box["y"], box["w"], box["h"], box["eye_y"]
    return {
        "x": round(float(x), 1),
        "y": round(float(y), 1),
        "w": round(float(bw), 1),
        "h": round(float(bh), 1),
        "eye_y_pct": round(100.0 * float(eye_y) / max(1, h), 1),
        "chin_y_pct": round(100.0 * float(y + bh) / max(1, h), 1),
        "face_width_pct": round(100.0 * float(bw) / max(1, w), 1),
    }


def analyze_video_scene(video_path: Path, *, max_shots: int = 32) -> dict:
    """Analyze real picture cuts, per-shot faces, spatial clear zones, and light/dark polarity (`$0`)."""
    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"video file not found: {src}")

    scanned = video_engine.scan_video(src)
    cuts = [float(t) for t in scanned.get("cuts") or ()]
    dim_spans = list(scanned.get("dim_spans") or ())

    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        cap.release()
        raise RuntimeError(f"cannot open video for scene analysis: {src}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        duration_s = round(total_frames / fps, 3) if (fps > 0 and total_frames > 0) else 0.0

        bounds = [0.0, *[c for c in cuts if 0.15 < c < max(0.2, duration_s - 0.15)], duration_s]
        shots: list[dict] = []
        all_lumas: list[float] = []
        face_widths: list[float] = []
        eye_ys: list[float] = []

        for idx, (t0, t1) in enumerate(zip(bounds, bounds[1:]), 1):
            if idx > max_shots or (t1 - t0) < 0.08:
                continue
            mid_t = (t0 + t1) / 2.0
            frame_idx = min(max(0, int(round(mid_t * fps))), max(0, total_frames - 1))
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            fbox = _detect_face_box(frame)
            zones = _frame_zones(frame, fbox)
            all_lumas.append(zones["median_luma"])
            if fbox:
                face_widths.append(fbox["face_width_pct"])
                eye_ys.append(fbox["eye_y_pct"])
            shots.append({
                "shot": idx,
                "start_s": round(t0, 3),
                "end_s": round(t1, 3),
                "duration_s": round(t1 - t0, 3),
                "caption_window": [round(t0 + (0.2 if t0 > 0.0 else 0.0), 3), round(t1 - (0.2 if t1 < duration_s else 0.0), 3)],
                "face": fbox,
                "median_luma": zones["median_luma"],
                "polarity": zones["polarity"],
                "upper_luma": zones["upper_luma"],
                "lower_luma": zones["lower_luma"],
                "clear_zones": zones["clear_zones"],
                "recommended_caption_band": zones["recommended_caption_band"],
                "recommended_poster_anchor": zones["recommended_poster_anchor"],
            })
    finally:
        cap.release()

    med_luma = round(statistics.median(all_lumas), 1) if all_lumas else 0.0
    final_shot = shots[-1] if shots else None
    return {
        "file": str(src),
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "duration_s": duration_s,
        "cuts": cuts,
        "dim_spans": dim_spans,
        "median_luma": med_luma,
        "surface_polarity": "light" if med_luma >= LIGHT_SURFACE_LUMA else "dark",
        "median_face_width_pct": round(statistics.median(face_widths), 1) if face_widths else None,
        "median_eye_y_pct": round(statistics.median(eye_ys), 1) if eye_ys else None,
        "recommended_end_anchor": final_shot["recommended_poster_anchor"] if final_shot else "top",
        "shots": shots,
    }


def analyze_audio_onsets(audio_path: Path, *, audible_db: float = -34.0, rise_db: float = 5.0) -> dict:
    """Measure opening silence, first audible phrase onset (`from_s` candidate), and energy peaks (`$0`)."""
    src = Path(audio_path)
    if not src.is_file():
        raise FileNotFoundError(f"audio file not found: {src}")
    mono = audio_adapter.read_pcm(src, channels=1)[0]
    dur_s = round(len(mono) / audio_adapter.SR, 3) if len(mono) else 0.0
    if len(mono) == 0:
        return {"file": str(src), "duration_s": 0.0, "first_onset_s": 0.0, "drop_s": None, "onsets_s": []}

    hop = int(audio_adapter.SR * 0.05)  # 50 ms blocks
    n_blocks = len(mono) // hop
    if n_blocks == 0:
        return {"file": str(src), "duration_s": dur_s, "first_onset_s": 0.0, "drop_s": None, "onsets_s": []}
    rms = np.sqrt((mono[: n_blocks * hop].reshape(-1, hop) ** 2).mean(axis=1))
    db = 20.0 * np.log10(rms + 1e-9)

    audible_idx = np.where(db >= float(audible_db))[0]
    first_onset_s = round(float(audible_idx[0]) * 0.05, 2) if len(audible_idx) else 0.0

    # Local onset spikes (phrase entries / beat accents separated by >= 1.0 s)
    onsets: list[float] = []
    for i in range(2, len(db)):
        prev_med = float(np.median(db[max(0, i - 6):i]))
        if db[i] >= float(audible_db) and (db[i] - prev_med) >= float(rise_db):
            t = round(i * 0.05, 2)
            if not onsets or (t - onsets[-1]) >= 1.0:
                onsets.append(t)

    drop_s = audio_adapter.detect_drop_from_pcm(mono)
    return {
        "file": str(src),
        "duration_s": dur_s,
        "first_onset_s": first_onset_s,
        "drop_s": drop_s,
        "onsets_s": onsets[:32],
    }


def analyze_run_media(
    video_paths: list[Path],
    *,
    music_path: Path | None = None,
    out_json: Path | None = None,
) -> dict:
    """Analyze every video take and optional music bed of a run into a unified `scene_analysis.json`."""
    clips = [analyze_video_scene(Path(p)) for p in video_paths if Path(p).is_file()]
    music = analyze_audio_onsets(Path(music_path)) if (music_path and Path(music_path).is_file()) else None
    all_lumas = [c["median_luma"] for c in clips if c.get("median_luma") is not None]
    med_luma = round(statistics.median(all_lumas), 1) if all_lumas else 0.0
    report = {
        "version": 1,
        "clip_count": len(clips),
        "surface_polarity": "light" if med_luma >= LIGHT_SURFACE_LUMA else "dark",
        "median_luma": med_luma,
        "clips": clips,
        **({"music": music} if music else {}),
    }
    if out_json is not None:
        dst = Path(out_json)
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report
