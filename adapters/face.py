"""YuNet face detection and platform safe-zone vertical framing adapter.

Pure adapter: zero imports from `core/`. Enforces the platform safe-zone framing rule:
a presenter's eyes stay strictly inside `EYE_BAND = (0.28, 0.37)` (28% to 37% of frame height)
in every steady full-frame shot, counting the highest head position and not just the median,
so the face never sits under platform top chrome.
"""
from __future__ import annotations

import functools
import math
from pathlib import Path

import cv2
import numpy as np

from adapters import paths

_DEFAULT_MODEL_PATH = paths.yunet_model_path()
MODEL_PATH = _DEFAULT_MODEL_PATH
EYE_BAND: tuple[float, float] = (0.28, 0.37)
_DETECT_MAX_W = 540
_DEFAULT_SCORE_THRESHOLD = 0.7
MOUTH = (0.66, 0.86)   # where in the box of a face the mouth is, from the top


def model_path() -> Path:
    """Resolve the bundled YuNet ONNX model path via the shared 3-tier data-root resolver."""
    if MODEL_PATH != _DEFAULT_MODEL_PATH:
        return Path(MODEL_PATH)
    return paths.yunet_model_path()


def available() -> bool:
    """Return True when the local YuNet ONNX model file and OpenCV FaceDetectorYN are present."""
    return model_path().is_file() and hasattr(cv2, "FaceDetectorYN")


@functools.lru_cache(maxsize=4)
def _create_detector(model_path: str, score_threshold: float) -> cv2.FaceDetectorYN:
    return cv2.FaceDetectorYN.create(model_path, "", (_DETECT_MAX_W, _DETECT_MAX_W), score_threshold, 0.3, 5000)


def detect_face_boxes(frame_bgr: np.ndarray, *, score_threshold: float = _DEFAULT_SCORE_THRESHOLD) -> list[dict]:
    """Detect all faces in a BGR frame using YuNet, sorted largest-area first.

    Returns a list of `{x, y, w, h, eye_y, eye_y_ratio, score}` dicts in original frame pixels,
    or `[]` when no face is detected or the YuNet model is unavailable.
    """
    if frame_bgr is None or not isinstance(frame_bgr, np.ndarray) or frame_bgr.ndim < 2:
        return []
    h, w = int(frame_bgr.shape[0]), int(frame_bgr.shape[1])
    if h <= 0 or w <= 0 or not available():
        return []

    if w > _DETECT_MAX_W:
        dw = _DETECT_MAX_W
        dh = max(1, round(_DETECT_MAX_W * h / w))
        sample = cv2.resize(frame_bgr, (dw, dh), interpolation=cv2.INTER_AREA)
    else:
        dw, dh = w, h
        sample = frame_bgr

    det = _create_detector(str(model_path()), float(score_threshold))
    det.setInputSize((dw, dh))
    _, found = det.detect(sample)
    if found is None or len(found) == 0:
        return []

    sx, sy = w / dw, h / dh
    boxes: list[dict] = []
    for f in sorted(found, key=lambda r: float(r[2]) * float(r[3]), reverse=True):
        x = float(f[0]) * sx
        y = float(f[1]) * sy
        fw = float(f[2]) * sx
        fh = float(f[3]) * sy
        eye_y = ((float(f[5]) + float(f[7])) / 2.0) * sy
        score = float(f[14]) if len(f) > 14 else 1.0
        boxes.append({
            "x": round(x, 1),
            "y": round(y, 1),
            "w": round(fw, 1),
            "h": round(fh, 1),
            "eye_y": round(eye_y, 1),
            "eye_y_ratio": round(eye_y / h, 4),
            "score": round(score, 4),
        })
    return boxes


def detect_face_box(frame_bgr: np.ndarray, *, score_threshold: float = _DEFAULT_SCORE_THRESHOLD) -> dict | None:
    """Detect the primary (largest-area) face in a BGR frame using YuNet.

    Returns `{x, y, w, h, eye_y, eye_y_ratio, score}` in original frame pixels, or `None` when
    no face is detected or the YuNet model is unavailable.
    """
    boxes = detect_face_boxes(frame_bgr, score_threshold=score_threshold)
    return boxes[0] if boxes else None


def compute_safe_framing(
    eye_ratios: list[float],
    *,
    source_h: int,
    target_h: int,
    eye_band: tuple[float, float] = EYE_BAND,
) -> dict:
    """Compute vertical pan/offset so even the highest head position stays inside `eye_band`.

    Remember y=0 is the top edge of the frame, so the highest head position corresponds to the
    smallest `eye_ratio`. Positive `offset_px` pans the footage downward so eyes move lower into
    the safe band; negative `offset_px` pans upward.

    Returns:
        `{offset_px, target_eye_ratio, min_eye_ratio, max_eye_ratio, outside_frames, ok, scale}`
    """
    band_lo, band_hi = float(eye_band[0]), float(eye_band[1])
    if band_lo >= band_hi:
        raise ValueError(f"eye_band lower bound ({band_lo}) must be < upper bound ({band_hi})")
    if source_h <= 0 or target_h <= 0:
        raise ValueError(f"source_h ({source_h}) and target_h ({target_h}) must be positive")

    mid = (band_lo + band_hi) / 2.0
    if not eye_ratios:
        return {
            "offset_px": 0.0,
            "target_eye_ratio": round(mid, 4),
            "min_eye_ratio": None,
            "max_eye_ratio": None,
            "outside_frames": 0,
            "ok": False,
            "scale": 1.0,
        }

    vals = [float(r) for r in eye_ratios]
    min_raw = min(vals)
    max_raw = max(vals)
    median_raw = float(np.median(vals))
    span = max_raw - min_raw
    band_span = band_hi - band_lo

    if band_lo <= min_raw and max_raw <= band_hi:
        delta = 0.0
    elif span <= band_span:
        delta = mid - median_raw
        if min_raw + delta < band_lo:
            delta = band_lo - min_raw
        if max_raw + delta > band_hi:
            delta = band_hi - max_raw
    else:
        # Head motion exceeds band height: strictly anchor highest head at top of safe band
        # so the face never slides under platform top chrome.
        delta = band_lo - min_raw

    offset_px = round(delta * target_h, 2)
    # Guard against 0.01 px rounding nudging the highest head micro-fractions above `band_lo`.
    if min_raw + offset_px / target_h < band_lo - 1e-6 and delta > 0:
        offset_px = math.ceil(delta * target_h * 100.0) / 100.0
    elif max_raw + offset_px / target_h > band_hi + 1e-6 and delta < 0 and span <= band_span:
        offset_px = math.floor(delta * target_h * 100.0) / 100.0

    effective_delta = offset_px / target_h
    adjusted = [r + effective_delta for r in vals]
    min_adj = min(adjusted)
    max_adj = max(adjusted)
    target_adj = median_raw + effective_delta

    eps = 1e-5
    outside_frames = sum(1 for r in adjusted if r < band_lo - eps or r > band_hi + eps)

    # Required zoom scale to cover frame after vertical pan without exposing blank edges.
    native_slack = max(0.0, (source_h - target_h) / 2.0)
    extra_pan = max(0.0, abs(offset_px) - native_slack)
    scale = round(1.0 + (2.0 * extra_pan / target_h), 4) if extra_pan > 0 else 1.0

    return {
        "offset_px": round(offset_px, 2),
        "target_eye_ratio": round(target_adj, 4),
        "min_eye_ratio": round(min_adj, 4),
        "max_eye_ratio": round(max_adj, 4),
        "outside_frames": outside_frames,
        "ok": outside_frames == 0,
        "scale": scale,
    }


def _span_mode_at(t: float, framing_spans: list[dict] | None, *, default: str = "card") -> str:
    """Return active presenter span mode (`full`, `off`, or `card`) at timestamp `t`."""
    for span in framing_spans or ():
        if not isinstance(span, dict):
            continue
        s0, s1 = float(span.get("start", 0.0)), float(span.get("end", 0.0))
        if s0 - 1e-6 <= t < s1 + 1e-6:
            return str(span.get("presenter") or span.get("mode") or default).strip().lower()
    return default


def audit_video_eyes(
    video_path: Path,
    *,
    sample_fps: float = 2.0,
    eye_band: tuple[float, float] = EYE_BAND,
    card_rect: tuple[float, float] | None = None,
    framing_spans: list[dict] | None = None,
) -> dict:
    """Audit eye placement across sampled frames of a rendered video file.

    When `card_rect=(top_ratio, height_ratio)` is supplied (e.g. `(0.095, 0.81)` for `avatar-right`),
    frames inside `card` spans measure eye height relative to the card (`(eye_y - top) / height`),
    `full` spans measure relative to the full frame, and `off` spans are skipped.

    Returns `{sampled, detected, outside_frames, min_eye_ratio, max_eye_ratio, eye_ratios, ok}`.
    """
    path = Path(video_path)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        cap.release()
        raise RuntimeError(f"Cannot open video for eye framing audit: {path}")

    sampled = 0
    ratios: list[float] = []
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        step = max(1, int(round(fps / sample_fps))) if sample_fps > 0 else 1
        frame_idx = 0
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            if frame_idx % step == 0:
                t = frame_idx / fps if fps > 0 else 0.0
                if card_rect is not None:
                    mode = _span_mode_at(t, framing_spans, default="card")
                elif framing_spans:
                    mode = _span_mode_at(t, framing_spans, default="full")
                else:
                    mode = "full"
                if mode == "off":
                    frame_idx += 1
                    continue
                sampled += 1
                box = detect_face_box(frame)
                if box is not None:
                    raw_ratio = float(box["eye_y_ratio"])
                    if card_rect is not None and mode == "card":
                        top_r, height_r = float(card_rect[0]), max(1e-4, float(card_rect[1]))
                        ratios.append((raw_ratio - top_r) / height_r)
                    else:
                        ratios.append(raw_ratio)
            frame_idx += 1
    finally:
        cap.release()

    band_lo, band_hi = float(eye_band[0]), float(eye_band[1])
    eps = 1e-5
    outside_frames = sum(1 for r in ratios if r < band_lo - eps or r > band_hi + eps)
    return {
        "sampled": sampled,
        "detected": len(ratios),
        "outside_frames": outside_frames,
        "min_eye_ratio": round(min(ratios), 4) if ratios else None,
        "max_eye_ratio": round(max(ratios), 4) if ratios else None,
        "eye_ratios": [round(r, 4) for r in ratios],
        "ok": bool(ratios) and outside_frames == 0,
    }


DEFAULT_CAPTION_BAND: tuple[float, float] = (0.58, 0.72)


def check_face_in_caption_band(
    path: Path | str,
    *,
    caption_band: tuple[float, float] = DEFAULT_CAPTION_BAND,
    is_video: bool = False,
    sample_count: int = 5,
    score_threshold: float = _DEFAULT_SCORE_THRESHOLD,
) -> dict:
    """Detect whether a face or mouth overlaps the normalized vertical caption band.

    Works on both still keyframe images (`is_video=False`) and video takes (`is_video=True`,
    sampling up to `sample_count` evenly spaced frames). Pure OpenCV + YuNet; never raises on
    unreadable files or when YuNet is unavailable.
    """
    lo, hi = float(caption_band[0]), float(caption_band[1])
    empty = {
        "available": available(),
        "sampled": 0,
        "detected": 0,
        "colliding_frames": 0,
        "collides": False,
        "caption_band": [round(lo, 4), round(hi, 4)],
        "max_face_bottom_ratio": None,
        "collisions": [],
    }
    if not empty["available"]:
        return empty

    frames_with_t: list[tuple[float | None, np.ndarray]] = []
    target = Path(path)
    if not target.is_file():
        return empty
    if is_video:
        cap = cv2.VideoCapture(str(target))
        try:
            if not cap.isOpened():
                return empty
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            if total > 0:
                n = max(1, min(int(sample_count), total))
                indices = sorted({int(round(i * (total - 1) / max(1, n - 1))) for i in range(n)}) if n > 1 else [0]
                for idx in indices:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                    ok, frame = cap.read()
                    if ok and frame is not None:
                        frames_with_t.append((round(idx / fps, 2) if fps > 0 else 0.0, frame))
            else:
                ok, frame = cap.read()
                if ok and frame is not None:
                    frames_with_t.append((0.0, frame))
        finally:
            cap.release()
    else:
        img = cv2.imread(str(target), cv2.IMREAD_COLOR)
        if img is not None:
            frames_with_t.append((None, img))

    detected = 0
    collisions: list[dict] = []
    max_bottom: float | None = None
    for t_s, frame in frames_with_t:
        h = int(frame.shape[0]) if frame is not None and frame.ndim >= 2 else 0
        if h <= 0:
            continue
        box = detect_face_box(frame, score_threshold=score_threshold)
        if box is None:
            continue
        detected += 1
        top_r = float(box["y"]) / h
        bot_r = (float(box["y"]) + float(box["h"])) / h
        max_bottom = bot_r if max_bottom is None else max(max_bottom, bot_r)
        if bot_r > lo and top_r < hi:
            collisions.append({
                **({"t_s": t_s} if t_s is not None else {}),
                "face_top_ratio": round(top_r, 4),
                "face_bottom_ratio": round(bot_r, 4),
                "eye_y_ratio": box["eye_y_ratio"],
            })

    return {
        "available": True,
        "sampled": len(frames_with_t),
        "detected": detected,
        "colliding_frames": len(collisions),
        "collides": bool(collisions),
        "caption_band": [round(lo, 4), round(hi, 4)],
        "max_face_bottom_ratio": round(max_bottom, 4) if max_bottom is not None else None,
        "collisions": collisions[:5],
    }


def mouths_covered(path: Path | str, captions: list[tuple[float, float, float]], *, looks: int = 8) -> list[float]:
    """The seconds of a tall film in which a caption lies on the mouth. `captions` is, for each one that is looked at,
    a second in which it shows and where its box starts and ends, as shares of the height."""
    if not captions or not available():
        return []
    step = max(1, math.ceil(len(captions) / looks))
    covered: list[float] = []
    film = cv2.VideoCapture(str(path))
    try:
        fps = float(film.get(cv2.CAP_PROP_FPS) or 30.0)
        for at, top, bottom in captions[::step]:
            film.set(cv2.CAP_PROP_POS_FRAMES, int(round(at * fps)))
            ok, frame = film.read()
            box = detect_face_box(frame) if ok and frame is not None else None
            if box:
                starts, ends = (box["y"] + share * box["h"] for share in MOUTH)
                if top * frame.shape[0] < ends and bottom * frame.shape[0] > starts:
                    covered.append(round(at, 2))
    finally:
        film.release()
    return covered


def track_speaker_regions(
    video_path: Path,
    *,
    fps: int = 30,
    pad: tuple[float, float, float, float] = (0.25, 0.35, 0.25, 0.15),
    max_frames: int = 1800,
    score_threshold: float = _DEFAULT_SCORE_THRESHOLD,
) -> list[list[float] | None]:
    """Track the primary speaker's normalized `[x, y, w, h]` region per frame using bundled YuNet.

    Returns a list of length `N` (sampled at `fps`, capped at `max_frames`), where each entry is
    either `[x, y, w, h]` in `[0.0, 1.0]` coordinates padded by `(left, top, right, bottom)`
    fractions of the detected face box, OR `None` when the speaker is undetected / occluded.
    Strictly never fabricates or interpolates missing bounding boxes.
    """
    target = Path(video_path)
    if not target.is_file() or not available():
        return []
    cap = cv2.VideoCapture(str(target))
    if not cap.isOpened():
        cap.release()
        return []

    pad_l, pad_t, pad_r, pad_b = (float(p) for p in pad)
    regions: list[list[float] | None] = []
    try:
        src_fps = float(cap.get(cv2.CAP_PROP_FPS) or fps or 30.0)
        if src_fps <= 0:
            src_fps = float(fps or 30)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        out_fps = max(1.0, float(fps or 30))
        duration_s = (total / src_fps) if total > 0 else 0.0
        n_samples = min(int(max_frames), max(1, int(round(duration_s * out_fps)))) if duration_s > 0 else 1

        for i in range(n_samples):
            t_s = i / out_fps
            src_idx = int(round(t_s * src_fps))
            if total > 0:
                src_idx = max(0, min(total - 1, src_idx))
            cap.set(cv2.CAP_PROP_POS_FRAMES, src_idx)
            ok, frame = cap.read()
            if not ok or frame is None or frame.ndim < 2:
                regions.append(None)
                continue
            fh, fw = int(frame.shape[0]), int(frame.shape[1])
            if fh <= 0 or fw <= 0:
                regions.append(None)
                continue
            box = detect_face_box(frame, score_threshold=score_threshold)
            if box is None:
                regions.append(None)
                continue
            bx, by, bw, bh = float(box["x"]), float(box["y"]), float(box["w"]), float(box["h"])
            x0 = max(0.0, (bx - pad_l * bw) / fw)
            y0 = max(0.0, (by - pad_t * bh) / fh)
            x1 = min(1.0, (bx + (1.0 + pad_r) * bw) / fw)
            y1 = min(1.0, (by + (1.0 + pad_b) * bh) / fh)
            regions.append([round(x0, 4), round(y0, 4), round(max(0.0, x1 - x0), 4), round(max(0.0, y1 - y0), 4)])
    finally:
        cap.release()
    return regions
