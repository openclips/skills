"""Zero-cost (`$0`) deterministic computer-vision measurement & reference-parity adapter.

Pure adapter (`adapters/`): zero imports from `core/`. Provides local OpenCV / NumPy / FFmpeg
measurements for viral video deconstruction, reusable Style Board extraction, and quantitative
clone-vs-reference verification:

1. `probe_rational_fps`: exact rational FPS (`30000/1001`), frame count, floor-rounded frame times.
2. `classify_cuts_from_frames` / `detect_classified_cuts`: hard cuts, soft punch-ins/jump cuts,
   flash rejection, whip/fast-move rejection, and animation-on-twos (`is_held`) awareness.
3. `measure_look_from_frames` / `measure_look` / `compare_look`: luma, contrast, saturation,
   warmth, B&W share, surface polarity, and dominant backdrop/frame hex swatches.
4. `measure_ink` & `estimate_caption_band`: local-contrast ink bounding box, line heights (px),
   and automatic caption-band pixel switch detection.
5. `measure_roi_events_from_frames` / `measure_roi_events`: frame-level ROI appear/disappear/
   change/flash/hold event timeline.
6. `fit_motion_curve` / `measure_motion_curve`: foreground box tracking + GSAP ease fitting
   (`power1..4`, `sine`, `expo`, `circ`, `back.out`, `elastic.out`, overshoot/anticipation %).
7. `measure_motion_energy` / `compare_motion_energy`: motion cadence energy curve comparison.
8. `measure_av_sync`: mouth-ROI luma motion vs 16 kHz audio envelope cross-correlation lag (ms).
9. `build_side_by_side_video` & `compare_videos_parity`: synchronized side-by-side MP4 export
   (`ORIGINAL | REMIX`), and the cuts and moments of an example that a remake misses.
"""
from __future__ import annotations

import json
import math
import statistics
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any, Callable, Iterable

import cv2
import numpy as np

from adapters import audio as audio_adapter
from adapters import face, pace, turns, video_engine

# Cut classifier constants (calibrated on 64x36 area-averaged greyscale signatures)
# The method and these thresholds come from HyperFrames (HeyGen, Apache License 2.0), rewritten in Python and
# changed here. See THIRD_PARTY_NOTICES.md.
SIG_W = 64
SIG_H = 36
CUT_LEVEL = 12.0
CUT_RATIO = 4.0
SOFT_LEVEL = 10.0
SOFT_RATIO = 8.0
SOFT_ALONE = 4.0
NEIGHBOURS = 12
HELD_CHANGE = 0.5
MIN_MOVING_BURSTS = 4
HELD_SHARE = 0.6
HELD_RATIO = 3.0
MAX_CUT_FRAMES = 3
FLASH_FRAMES = 4
RETURNED = 0.4
SAME_TONES = 0.8
IN_MOTION = 0.3

# A cut of a remake that is further from the example's than this is named: more than one frame at 30 frames a second
CUT_OFF_S = 0.05

# Look / parity tolerances
LOOK_FLOOR = {"luma": 15.0, "contrast": 10.0, "saturation": 0.08}
INK_CONTRAST = 60.0
MIN_INK_PIXELS = 30
SYNC_BROADCAST_RANGE_MS = (-125.0, 45.0)
ENERGY_RATIO_RANGE = (0.75, 1.35)


# ---------------------------------------------------------------------------
# 1. Exact Frame / Rational FPS Math
# ---------------------------------------------------------------------------

def frame_time_floor(frame: int, fps: float) -> float:
    """Return `frame / fps` floored to 6 decimals so timestamps never land 1 frame late."""
    if fps <= 0.0 or frame <= 0:
        return 0.0
    return math.floor((float(frame) / float(fps)) * 1_000_000.0) / 1_000_000.0


def probe_rational_fps(video_path: Path) -> dict[str, Any]:
    """Read exact rational FPS (`r_frame_rate`), frame count, and duration via `ffprobe`."""
    src = Path(video_path).resolve()
    info = video_engine.probe_video(src)
    fps_val = float(info.get("fps") or 0.0)
    dur_val = float(info.get("duration_s") or 0.0)
    rational = f"{round(fps_val)}/1" if fps_val > 0 else "30/1"
    nb_frames = int(round(dur_val * fps_val)) if (dur_val > 0 and fps_val > 0) else 0
    try:
        ffprobe_bin = audio_adapter._command_binary("ffprobe")
        proc = subprocess.run(
            [
                ffprobe_bin, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=r_frame_rate,avg_frame_rate,nb_frames,width,height",
                "-show_entries", "format=duration",
                "-of", "json", str(src),
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            raw = json.loads(proc.stdout)
            streams = raw.get("streams") or []
            if streams and isinstance(streams[0], dict):
                st = streams[0]
                raw_rate = str(st.get("r_frame_rate") or st.get("avg_frame_rate") or "").strip()
                if "/" in raw_rate:
                    num_s, den_s = raw_rate.split("/", 1)
                    num, den = int(num_s), int(den_s)
                    if num > 0 and den > 0:
                        rational = f"{num}/{den}"
                        fps_val = num / float(den)
                raw_nb = st.get("nb_frames")
                if raw_nb is not None and str(raw_nb).isdigit() and int(raw_nb) > 0:
                    nb_frames = int(raw_nb)
    except Exception:
        pass
    exact_dur = round(nb_frames / fps_val, 6) if (nb_frames > 0 and fps_val > 0) else round(dur_val, 6)
    return {
        "fps_rational": rational,
        "fps": round(fps_val, 4) if fps_val > 0 else 30.0,
        "frame_count": nb_frames,
        "duration_exact_s": exact_dur,
        "width": int(info.get("width") or 0),
        "height": int(info.get("height") or 0),
    }


# ---------------------------------------------------------------------------
# 2. Classified Cut Detection (Hard, Soft Punch-In, Flash, Fast Whip)
# ---------------------------------------------------------------------------

def _to_signature(frame: np.ndarray) -> np.ndarray:
    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    if gray.dtype == np.uint8 and h >= 480 and w >= 480:
        # A non-integer area resize of every 1080p frame can exhaust the MCP
        # deadline. Interpolate the summed-area table at tile corners, then
        # difference adjacent corners to integrate fractional edge pixels.
        depth = cv2.CV_32S if h * w * 255 <= 2**31 - 1 else cv2.CV_64F
        sums = cv2.integral(gray, sdepth=depth)
        xs, ys = np.linspace(0, w, SIG_W + 1), np.linspace(0, h, SIG_H + 1)
        x, y = xs.astype(int), ys.astype(int)
        x1, y1 = np.minimum(x + 1, w), np.minimum(y + 1, h)
        dx, dy = xs - x, (ys - y)[:, None]
        top = sums[np.ix_(y, x)] * (1 - dx) + sums[np.ix_(y, x1)] * dx
        bottom = sums[np.ix_(y1, x)] * (1 - dx) + sums[np.ix_(y1, x1)] * dx
        corners = top * (1 - dy) + bottom * dy
        totals = np.diff(np.diff(corners, axis=1), axis=0)
        return np.rint(totals / (h * w / (SIG_W * SIG_H))).astype(np.float32)
    small = cv2.resize(gray, (SIG_W, SIG_H), interpolation=cv2.INTER_AREA)
    return small.astype(np.float32)


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return float(s[len(s) // 2])


def _neighbours(diffs: list[float], i: int, end: int | None = None) -> list[float]:
    stop = i + 1 if end is None else end
    return diffs[max(1, i - NEIGHBOURS):i] + diffs[stop:stop + NEIGHBOURS]


def _is_held(around: list[float]) -> bool:
    """Detect animation-on-twos (move/hold bursts) where raw median collapses to ~0."""
    if not around:
        return False
    moving = [d for d in around if d >= HELD_CHANGE]
    bursts = sum(
        1 for idx, d in enumerate(around)
        if d >= HELD_CHANGE and (around[idx - 1] if idx > 0 else 0.0) < HELD_CHANGE
    )
    return bursts >= MIN_MOVING_BURSTS and len(moving) <= HELD_SHARE * len(around)


def _typical_of(around: list[float]) -> float:
    if _is_held(around):
        moving = [d for d in around if d >= HELD_CHANGE]
        return max(1.0, _median(moving))
    return max(1.0, _median(around))


def _shared_tones(a: np.ndarray, b: np.ndarray) -> float:
    """Histogram intersection (0..1) on 16-bin luma histograms to spot whip pans in same scene."""
    ha = np.histogram(a, bins=16, range=(0.0, 256.0))[0].astype(np.float64)
    hb = np.histogram(b, bins=16, range=(0.0, 256.0))[0].astype(np.float64)
    total = float(ha.sum()) or 1.0
    return float(np.minimum(ha, hb).sum() / total)


def classify_cuts_from_frames(frames: Iterable[np.ndarray], fps: float) -> dict[str, Any]:
    """Classify every visual cut event across decoded frames (`hard`, `soft_punch_in`, `flash`, `fast_whip`)."""
    rate = float(fps) if (fps and fps > 0) else 30.0
    sigs: list[np.ndarray] = [_to_signature(f) for f in frames]
    n = len(sigs)
    if n < 2:
        dur_s = round(n / rate, 3)
        return {
            "frame_count": n,
            "fps": round(rate, 4),
            "duration_s": dur_s,
            "cuts": [],
            "all_events": [],
            "cut_timestamps": [],
            "cut_count": 0,
            "hard_count": 0,
            "soft_count": 0,
            "flash_count": 0,
            "fast_count": 0,
            "cuts_per_min": 0.0,
            "median_shot_s": dur_s,
            "max_static_hold_s": dur_s,
        }

    diffs = [0.0] + [float(np.abs(sigs[i] - sigs[i - 1]).mean()) for i in range(1, n)]

    raw_hits: list[dict[str, Any]] = []
    for i in range(1, n):
        d = diffs[i]
        around = _neighbours(diffs, i)
        ratio = HELD_RATIO if _is_held(around) else CUT_RATIO
        if d >= CUT_LEVEL and d >= ratio * _typical_of(around):
            raw_hits.append({"frame": i, "change": d, "soft": False})
        else:
            max_around = max(around) if around else 0.0
            med_around = max(1.0, _median(around))
            if d >= SOFT_LEVEL and d >= SOFT_RATIO * med_around and d >= SOFT_ALONE * max_around:
                raw_hits.append({"frame": i, "change": d, "soft": True})

    # Merge consecutive hit frames into multi-frame spans (e.g., 2-frame dissolves / whips)
    merged: list[dict[str, Any]] = []
    for h in raw_hits:
        if merged and h["frame"] == merged[-1]["frame"] + merged[-1]["frames"]:
            merged[-1]["frames"] += 1
            merged[-1]["change"] = max(merged[-1]["change"], h["change"])
            if not h["soft"]:
                merged[-1]["soft"] = False
        else:
            merged.append({"frame": h["frame"], "frames": 1, "change": h["change"], "soft": h["soft"]})

    all_events: list[dict[str, Any]] = []
    for c in merged:
        fr = c["frame"]
        end = fr + c["frames"]
        change = float(c["change"])
        kind: str = "soft_punch_in" if c["soft"] else "hard"

        if c["frames"] > MAX_CUT_FRAMES:
            before = sigs[max(0, fr - 1)]
            whip_same = all(
                _shared_tones(before, sigs[k]) >= SAME_TONES
                for k in range(fr, min(n, end + 1))
            )
            if _is_held(_neighbours(diffs, fr, end)) or whip_same:
                kind = "fast_whip"
        else:
            # Flash check: picture returns close to pre-flash frame within FLASH_FRAMES
            returned = False
            for k in range(1, FLASH_FRAMES + 1):
                if fr - 1 >= 0 and end - 1 + k < n:
                    if float(np.abs(sigs[fr - 1] - sigs[end - 1 + k]).mean()) < RETURNED * change:
                        returned = True
                        break
                if fr - k >= 0 and end < n:
                    if float(np.abs(sigs[fr - k] - sigs[end]).mean()) < RETURNED * change:
                        returned = True
                        break
            if returned:
                kind = "flash"
            else:
                prev_d = diffs[fr - 1] if fr - 1 >= 1 else 0.0
                next_d = diffs[end] if end < n else 0.0
                if min(prev_d, next_d) >= IN_MOTION * change and fr - 1 >= 0 and end - 1 < n:
                    if _shared_tones(sigs[fr - 1], sigs[end - 1]) >= SAME_TONES:
                        kind = "fast_whip"

        all_events.append({
            "frame": fr,
            "frames": c["frames"],
            "t_s": frame_time_floor(fr, rate),
            "kind": kind,
            "change": round(change, 2),
        })

    real_cuts = [e for e in all_events if e["kind"] in ("hard", "soft_punch_in")]
    dur_s = round(n / rate, 3)
    cut_ts = [round(e["t_s"], 3) for e in real_cuts if 0.20 < e["t_s"] < max(0.25, dur_s - 0.20)]
    bounds = [0.0, *cut_ts, dur_s] if dur_s > 0 else [0.0]
    shot_durs = [round(b - a, 3) for a, b in zip(bounds, bounds[1:]) if b - a > 0.05]
    cuts_per_min = round((len(cut_ts) / max(1.0, dur_s)) * 60.0, 1) if dur_s > 0 else 0.0
    median_shot = round(statistics.median(shot_durs), 2) if shot_durs else round(dur_s, 2)
    max_hold = round(max(shot_durs), 2) if shot_durs else round(dur_s, 2)

    return {
        "frame_count": n,
        "fps": round(rate, 4),
        "duration_s": dur_s,
        "cuts": real_cuts,
        "all_events": all_events,
        "cut_timestamps": cut_ts,
        "cut_count": len(cut_ts),
        "hard_count": sum(1 for e in all_events if e["kind"] == "hard"),
        "soft_count": sum(1 for e in all_events if e["kind"] == "soft_punch_in"),
        "flash_count": sum(1 for e in all_events if e["kind"] == "flash"),
        "fast_count": sum(1 for e in all_events if e["kind"] == "fast_whip"),
        "cuts_per_min": cuts_per_min,
        "median_shot_s": median_shot,
        "max_static_hold_s": max_hold,
    }


class _CueChanges:
    """Find settled label changes on a moving background, using a bounded amount of memory."""

    def __init__(self, region: list[float], fps: float):
        self.region = region
        self.fps = fps
        self.previous = self.anchor = None
        self.start = self.still = self.count = 0
        self.changes: list[dict] = []

    def inspect(self, frame: np.ndarray, index: int) -> None:
        x, y, width, height = self.region
        h, w = frame.shape[:2]
        crop = frame[round(y*h):round((y+height)*h), round(x*w):round((x+width)*w)]
        if min(crop.shape[:2]) < 2:
            raise ValueError("Choose a cue_region at least two pixels wide and high.")
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(gray, (192, 20), interpolation=cv2.INTER_AREA).astype(np.float32)
        # A blurred background changes colour under an unchanged line of text.
        # Compare local contrast instead of brightness or absolute RGB.
        edge = small - cv2.GaussianBlur(small, (0, 0), 1.5)
        sig = edge / max(8.0, float(np.sqrt(np.mean(edge**2))))
        if self.previous is not None:
            distance = float(np.mean((sig - self.previous)**2))
            if self.anchor is None and self.still >= 2 and distance > .42:
                self.start, self.anchor = index, self.previous
            self.still = self.still + 1 if distance < .08 else 0
            if self.anchor is not None:
                if index - self.start > max(4, round(self.fps * .4)):
                    self.anchor = None  # Continuous motion, no settled replacement.
                elif self.still >= 2:
                    if float(np.mean((sig - self.anchor)**2)) > .42:
                        self.count += 1
                        if len(self.changes) < 80:
                            self.changes.append({"frame": self.start, "t_s": frame_time_floor(self.start, self.fps)})
                    self.anchor = None
        self.previous = sig


def detect_classified_cuts(
    video_path: Path, *, max_seconds: float = 300.0, samples: list[np.ndarray] | None = None,
    cue_region: list[float] | None = None,
) -> dict[str, Any]:
    """Classify cuts and optionally retain 24 evenly sampled frames on complete scans.

    Retaining the same frames as _sample_video_frames avoids 24 separate seeks
    into compressed footage. A partial scan leaves sampling to the caller.
    """
    cap = cv2.VideoCapture(str(Path(video_path).resolve()))
    try:
        if not cap.isOpened():
            return classify_cuts_from_frames([], 30.0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        limit = int(round(max_seconds * fps)) if max_seconds > 0 else 0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        collect = total > 0 and (not limit or total <= limit)
        step = max(1, total // 24)
        cues = _CueChanges(cue_region, fps) if cue_region is not None else None

        def _gen():
            count = 0
            ok, frame = cap.read()
            while ok and frame is not None:
                if cues is not None:
                    cues.inspect(frame, count)
                if samples is not None and collect and count % step == 0 and len(samples) < 24:
                    samples.append(frame)
                yield frame
                count += 1
                if limit and count >= limit:
                    break
                ok, frame = cap.read()

        result = classify_cuts_from_frames(_gen(), fps)
        if cues is not None:
            result["cue_changes"] = {
                "region_xywh": cues.region, "events": cues.changes, "count": cues.count,
                "scanned_frames": result["frame_count"],
                "truncated": cues.count > len(cues.changes) or bool(limit and (total > limit or not total)),
            }
        return result
    finally:
        cap.release()


# ---------------------------------------------------------------------------
# 3. Visual Look, Palette & Polarity Measurement
# ---------------------------------------------------------------------------

def _rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


def _dominant_hexes(frames_bgr: list[np.ndarray], count: int = 4) -> list[str]:
    """Extract top representative hex swatches via lightweight 5-bit RGB histogram quantization."""
    if not frames_bgr:
        return []
    bins: dict[tuple[int, int, int], int] = {}
    for frame in frames_bgr:
        small = cv2.resize(frame, (64, 64), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).reshape(-1, 3)
        q = (rgb // 16) * 16 + 8
        uniq, counts = np.unique(q, axis=0, return_counts=True)
        for col, cnt in zip(uniq, counts):
            key = (int(col[0]), int(col[1]), int(col[2]))
            bins[key] = bins.get(key, 0) + int(cnt)
    ranked = sorted(bins.items(), key=lambda kv: kv[1], reverse=True)
    picked: list[tuple[int, int, int]] = []
    for col, _ in ranked:
        if all(
            math.hypot(col[0] - p[0], col[1] - p[1], col[2] - p[2]) >= 42.0
            for p in picked
        ):
            picked.append(col)
            if len(picked) >= count:
                break
    return [_rgb_to_hex(*c) for c in picked]


def measure_look_from_frames(frames_bgr: list[np.ndarray]) -> dict[str, Any]:
    """Measure luma, contrast, saturation, warmth, B&W share, polarity, and dominant hexes."""
    if not frames_bgr:
        return {
            "frames": 0,
            "luma": 0.0,
            "contrast": 0.0,
            "saturation": 0.0,
            "bw_share": 0.0,
            "warmth": 0.0,
            "surface_polarity": "dark",
            "dominant_hexes": [],
        }

    per_luma: list[float] = []
    per_contrast: list[float] = []
    per_sat: list[float] = []
    per_warm: list[float] = []
    bw_count = 0

    for frame in frames_bgr:
        small = cv2.resize(frame, (128, 128), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB).astype(np.float32)
        r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
        y = 0.299 * r + 0.587 * g + 0.114 * b
        mx = np.maximum(np.maximum(r, g), b)
        mn = np.minimum(np.minimum(r, g), b)
        sat = np.where(mx > 0.0, (mx - mn) / np.maximum(mx, 1e-6), 0.0)
        warm = r - b

        mid = (y > 40.0) & (y < 220.0)
        mid_n = int(mid.sum())
        tinted_n = int((mid & ((mx - mn) > 25.0)).sum())
        if tinted_n < 0.02 * max(1, mid_n):
            bw_count += 1

        per_luma.append(float(y.mean()))
        per_contrast.append(float(y.std()))
        per_sat.append(float(sat.mean()))
        per_warm.append(float(warm.mean()))

    n = len(frames_bgr)
    mean_luma = round(sum(per_luma) / n, 1)
    if mean_luma >= 150.0:
        polarity = "light"
    elif mean_luma <= 95.0:
        polarity = "dark"
    else:
        polarity = "mixed"

    return {
        "frames": n,
        "luma": mean_luma,
        "contrast": round(sum(per_contrast) / n, 1),
        "saturation": round(sum(per_sat) / n, 3),
        "bw_share": round(bw_count / n, 2),
        "warmth": round(sum(per_warm) / n, 1),
        "surface_polarity": polarity,
        "dominant_hexes": _dominant_hexes(frames_bgr, count=4),
    }


def _sample_video_frames(video_path: Path, *, max_samples: int = 24) -> tuple[list[np.ndarray], float]:
    cap = cv2.VideoCapture(str(Path(video_path).resolve()))
    try:
        if not cap.isOpened():
            return [], 30.0
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        frames: list[np.ndarray] = []
        if total > 0:
            step = max(1, total // max(1, max_samples))
            for idx in range(0, total, step):
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
                ok, frame = cap.read()
                if ok and frame is not None:
                    frames.append(frame)
                if len(frames) >= max_samples:
                    break
        else:
            ok, frame = cap.read()
            while ok and frame is not None and len(frames) < max_samples:
                frames.append(frame)
                ok, frame = cap.read()
        return frames, fps
    finally:
        cap.release()


def measure_ground_behind_words(video_path: Path, words: list[dict[str, Any]]) -> list[float | None]:
    """How bright the picture is behind some words of a finished film: for each `{at_s, box}` the
    relative luminance (0 to 1, as WCAG counts contrast) of the box `[left, top, right, bottom]` in
    pixels, or None where no frame could be read. Letters fill a small part of their box, so its
    median is the ground, with whatever shade the film draws there."""
    cap = cv2.VideoCapture(str(Path(video_path).resolve()))
    out: list[float | None] = []
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0) if cap.isOpened() else 30.0
        for one in words:
            left, top, right, bottom = (max(0, int(v)) for v in one["box"])
            cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, round(float(one["at_s"]) * fps)))
            ok, frame = cap.read()
            crop = frame[top:bottom, left:right] if ok and frame is not None else None
            if crop is None or crop.size == 0:
                out.append(None)
                continue
            linear = (crop[:, :, ::-1].astype(np.float32) / 255.0)
            linear = np.where(linear <= 0.04045, linear / 12.92, ((linear + 0.055) / 1.055) ** 2.4)
            out.append(round(float(np.median(linear @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32))), 4))
    finally:
        cap.release()
    return out


def measure_look(video_path: Path, *, max_samples: int = 24) -> dict[str, Any]:
    """Measure visual look profile of a local video file at `$0`."""
    frames, _ = _sample_video_frames(video_path, max_samples=max_samples)
    return measure_look_from_frames(frames)


def compare_look(ref_look: dict[str, Any], yours_look: dict[str, Any]) -> dict[str, Any]:
    """Compare rendered visual look against reference look (`ratios` near 1.0 and `diffs` near 0.0)."""
    def _ratio(key: str) -> float:
        floor = LOOK_FLOOR[key]
        rv = max(floor, float(ref_look.get(key) or 0.0))
        yv = max(floor, float(yours_look.get(key) or 0.0))
        return round(yv / rv, 2)

    luma_r = _ratio("luma")
    cont_r = _ratio("contrast")
    sat_r = _ratio("saturation")
    bw_d = round(float(yours_look.get("bw_share") or 0.0) - float(ref_look.get("bw_share") or 0.0), 2)
    warm_d = round(float(yours_look.get("warmth") or 0.0) - float(ref_look.get("warmth") or 0.0), 1)
    same = (
        abs(luma_r - 1.0) <= 0.15
        and abs(cont_r - 1.0) <= 0.25
        and abs(sat_r - 1.0) <= 0.25
        and abs(warm_d) <= 12.0
    )
    return {
        "luma_ratio": luma_r,
        "contrast_ratio": cont_r,
        "saturation_ratio": sat_r,
        "bw_share_diff": bw_d,
        "warmth_diff": warm_d,
        "same_look": same,
    }


# ---------------------------------------------------------------------------
# 4. Ink Measurement & Automatic Caption-Band ROI Detection
# ---------------------------------------------------------------------------

def _bands(indices: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for n in indices:
        if out and out[-1][1] == n - 1:
            out[-1] = (out[-1][0], n)
        else:
            out.append((n, n))
    return out


def measure_ink(
    frame_bgr: np.ndarray,
    roi: tuple[int, int, int, int] | None = None,
    *,
    contrast_threshold: float = INK_CONTRAST,
) -> dict[str, Any] | None:
    """Measure exact foreground ink bounding box and line heights (px) inside `roi` (x, y, w, h)."""
    h_img, w_img = frame_bgr.shape[:2]
    if roi is None:
        x0, y0, w, h = 0, 0, w_img, h_img
    else:
        x0 = max(0, min(w_img - 1, int(roi[0])))
        y0 = max(0, min(h_img - 1, int(roi[1])))
        w = max(1, min(w_img - x0, int(roi[2])))
        h = max(1, min(h_img - y0, int(roi[3])))
    crop = frame_bgr[y0:y0 + h, x0:x0 + w]
    if crop.size == 0:
        return None
    # Estimate local neighborhood background via median blur (odd kernel sized to ROI height)
    k = max(5, min(31, (max(8, h // 3) | 1)))
    bg = cv2.medianBlur(crop, k).astype(np.float32)
    diff = np.linalg.norm(crop.astype(np.float32) - bg, axis=2)
    ink_mask = diff > float(contrast_threshold)
    count = int(ink_mask.sum())
    if count < MIN_INK_PIXELS:
        return None
    ys, xs = np.where(ink_mask)
    min_x, max_x = int(xs.min()), int(xs.max())
    min_y, max_y = int(ys.min()), int(ys.max())
    active_rows = sorted(set(int(r) for r in ys))
    line_bands = [
        {"y": y0 + a, "height": b - a + 1}
        for a, b in _bands(active_rows)
        if (b - a + 1) >= 4
    ]
    heights = [ln["height"] for ln in line_bands]
    return {
        "bounds": [x0 + min_x, y0 + min_y, max_x - min_x + 1, max_y - min_y + 1],
        "share": round(count / float(max(1, w * h)), 4),
        "lines": line_bands,
        "line_count": len(line_bands),
        "median_line_height_px": int(round(statistics.median(heights))) if heights else 0,
    }


def measure_overlay_geometry(frames: list[np.ndarray]) -> tuple[dict, dict | None]:
    """Estimate recurring split and caption geometry. Never retain faces or text.

    An isolated bright UI or a busy background can fill one of the broad text
    zones. Look for a narrow row of high contrast glyphs that recurs at the
    same height across the cut instead. Return no candidate on weak evidence.
    """
    if len(frames) < 4:
        return {}, None
    height, width = frames[0].shape[:2]
    scale = min(1.0, 800 / max(height, width))
    w, h = round(width * scale), round(height * scale)
    if min(w, h) < 64:
        return {}, None
    edges, ink, eyes = [], [], []
    kernel = np.ones((5, 5), dtype=np.uint8)
    can_detect = face.available()
    for frame in frames:
        sample = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY)
        edges.append((cv2.absdiff(gray[1:], gray[:-1]) > 12).mean(axis=1))
        center = gray[:, w // 5:w - w // 5]
        ink.append(((center > 185) & (cv2.erode(center, kernel) < 68)).mean(axis=1))
        try:
            box = face.detect_face_box(sample) if can_detect else None
        except cv2.error:
            can_detect, box = False, None
        eyes.append(box["eye_y_ratio"] if box and box["h"] >= 0.10 * h else None)

    # A persistent, nearly full-width seam and a large face on one side
    # distinguish a split composition from a caption rule or a horizon.
    detected = [y for y in eyes if y is not None]
    framing = {"samples": len(frames), "face_samples": len(detected)}
    if detected:
        framing["median_eye_y_pct"] = round(100 * statistics.median(detected), 1)
    lo, hi = int(0.30 * h), int(0.70 * h)
    seam = lo + int(np.argmax(np.median(edges, axis=0)[lo:hi]))
    split_y = (seam + 1) / h
    sides = [
        "below" if y > split_y else "above"
        for y, edge in zip(eyes, edges)
        if edge[seam] >= 0.60 and y is not None and abs(y - split_y) >= 0.07
    ]
    for side in ("above", "below"):
        if sides.count(side) > len(frames) / 2:
            framing.update(mode="split", split_y=round(split_y, 4), face_side=side,
                           split_samples=sides.count(side))
            break

    # The lower quantile suppresses one-off title cards. Ignore horizontal
    # rules, broad textured regions and platform chrome at the frame edges.
    density = np.asarray(ink)
    recurring = np.quantile(density, 0.32, axis=0)
    bands = [(a, b) for a, b in _bands(np.flatnonzero(recurring >= 0.04).tolist())
             if 0.08 * h < a < b < 0.90 * h and max(4, 0.009 * h) <= b - a + 1 <= 0.085 * h]
    if not bands:
        return framing, None
    start, end = max(bands, key=lambda ab: recurring[ab[0]:ab[1] + 1].sum())
    mid = (start + end + 1) / (2 * h)
    return framing, {
        "detected": True, "method": "recurring_contrast",
        "region": "lower_band" if mid >= 0.58 else ("center_band" if mid >= 0.36 else "upper_band"),
        "y_top_pct": round(100 * start / h, 1), "y_bottom_pct": round(100 * (end + 1) / h, 1),
        "median_line_height_px": round((end + 1 - start) * height / h),
        "active_frame_share": round(float((density[:, start:end + 1].mean(axis=1) >= 0.04).mean()), 2),
        "switch_times_s": [],  # sparse samples do not establish word timing
    }


def estimate_caption_band(
    frames_bgr: list[np.ndarray],
    sample_times_s: list[float] | None = None,
) -> dict[str, Any]:
    """Detect the dominant caption/text overlay band across sampled frames and measure line height (px)."""
    if len(frames_bgr) < 2:
        return {"detected": False, "region": "none", "y_top_pct": None, "y_bottom_pct": None, "median_line_height_px": 0, "switch_times_s": []}
    h, w = frames_bgr[0].shape[:2]
    zones = (
        ("lower_band", (int(w * 0.08), int(h * 0.58), int(w * 0.84), int(h * 0.26))),
        ("center_band", (int(w * 0.08), int(h * 0.36), int(w * 0.84), int(h * 0.24))),
        ("upper_band", (int(w * 0.08), int(h * 0.08), int(w * 0.84), int(h * 0.24))),
    )
    best: dict[str, Any] | None = None
    times = sample_times_s or [float(i) for i in range(len(frames_bgr))]

    for zname, roi in zones:
        ink_hits: list[dict[str, Any]] = []
        switch_ts: list[float] = []
        prev_gray: np.ndarray | None = None
        rx, ry, rw, rh = roi
        for idx, frame in enumerate(frames_bgr):
            crop = frame[ry:ry + rh, rx:rx + rw]
            gray = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (120, 48), interpolation=cv2.INTER_AREA).astype(np.float32)
            ink = measure_ink(frame, roi)
            if ink is not None and 0.004 <= ink["share"] <= 0.35 and ink["line_count"] <= 4:
                ink_hits.append(ink)
            if prev_gray is not None:
                delta = float(np.abs(gray - prev_gray).mean())
                if delta >= 6.5 and ink is not None:
                    switch_ts.append(round(float(times[idx]), 2))
            prev_gray = gray

        hit_ratio = len(ink_hits) / float(len(frames_bgr))
        score = hit_ratio * 2.0 + min(1.0, len(switch_ts) / 4.0)
        if hit_ratio >= 0.20 and (best is None or score > best["_score"]):
            line_hs = [ih["median_line_height_px"] for ih in ink_hits if ih["median_line_height_px"] > 0]
            y_tops = [ih["bounds"][1] / float(h) for ih in ink_hits]
            y_bots = [(ih["bounds"][1] + ih["bounds"][3]) / float(h) for ih in ink_hits]
            best = {
                "_score": score,
                "detected": True,
                "region": zname,
                "y_top_pct": round(statistics.median(y_tops) * 100.0, 1),
                "y_bottom_pct": round(statistics.median(y_bots) * 100.0, 1),
                "median_line_height_px": int(round(statistics.median(line_hs))) if line_hs else 0,
                "active_frame_share": round(hit_ratio, 2),
                "switch_times_s": switch_ts[:40],
            }

    if best is None:
        return {"detected": False, "region": "none", "y_top_pct": None, "y_bottom_pct": None, "median_line_height_px": 0, "switch_times_s": []}
    best.pop("_score", None)
    return best


# ---------------------------------------------------------------------------
# 5. Pixel-Level ROI Event Timeline
# ---------------------------------------------------------------------------

def measure_roi_events_from_frames(
    frames_bgr: list[np.ndarray],
    fps: float,
    roi: tuple[int, int, int, int],
    *,
    change_threshold: float = 5.0,
) -> list[dict[str, Any]]:
    """Detect appear, disappear, change, and flash events frame-by-frame inside `roi` (x, y, w, h)."""
    if len(frames_bgr) < 2:
        return []
    rate = float(fps) if fps > 0 else 30.0
    h_img, w_img = frames_bgr[0].shape[:2]
    x0 = max(0, min(w_img - 1, int(roi[0])))
    y0 = max(0, min(h_img - 1, int(roi[1])))
    w = max(1, min(w_img - x0, int(roi[2])))
    h = max(1, min(h_img - y0, int(roi[3])))

    grays: list[np.ndarray] = []
    ink_present: list[bool] = []
    for frame in frames_bgr:
        crop = frame[y0:y0 + h, x0:x0 + w]
        g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        if g.shape[1] > 160:
            nh = max(1, int(round(g.shape[0] * (160.0 / g.shape[1]))))
            g = cv2.resize(g, (160, nh), interpolation=cv2.INTER_AREA)
        grays.append(g.astype(np.float32))
        ink_present.append(measure_ink(frame, (x0, y0, w, h)) is not None)

    events: list[dict[str, Any]] = []
    for i in range(1, len(grays)):
        d = float(np.abs(grays[i] - grays[i - 1]).mean())
        prev_ink, cur_ink = ink_present[i - 1], ink_present[i]
        if not prev_ink and cur_ink:
            ev_type = "appear"
        elif prev_ink and not cur_ink:
            ev_type = "disappear"
        elif d >= change_threshold:
            # 1-2 frame flash returns to pre-change state
            is_flash = False
            for k in (1, 2):
                if i + k < len(grays) and float(np.abs(grays[i - 1] - grays[i + k]).mean()) < 0.35 * d:
                    is_flash = True
                    break
            ev_type = "flash" if is_flash else "change"
        else:
            continue
        events.append({
            "type": ev_type,
            "frame": i,
            "t_s": frame_time_floor(i, rate),
            "change": round(d, 2),
        })
    return events


def measure_roi_events(video_path: Path, roi: tuple[int, int, int, int], *, start_s: float = 0.0, duration_s: float | None = None) -> list[dict[str, Any]]:
    """Run pixel-level ROI event detection on a local video clip."""
    cap = cv2.VideoCapture(str(Path(video_path).resolve()))
    try:
        if not cap.isOpened():
            return []
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        start_f = max(0, int(round(start_s * fps)))
        max_f = int(round(duration_s * fps)) if (duration_s is not None and duration_s > 0) else 0
        if start_f > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)
        frames: list[np.ndarray] = []
        ok, frame = cap.read()
        while ok and frame is not None:
            frames.append(frame)
            if max_f and len(frames) >= max_f:
                break
            ok, frame = cap.read()
        raw = measure_roi_events_from_frames(frames, fps, roi)
        if start_f > 0:
            for ev in raw:
                ev["frame"] += start_f
                ev["t_s"] = frame_time_floor(ev["frame"], fps)
        return raw
    finally:
        cap.release()


# ---------------------------------------------------------------------------
# 6. Motion Curve Extraction & GSAP Ease Fitting
# ---------------------------------------------------------------------------

def _gsap_eases() -> list[tuple[str, Callable[[float], float]]]:
    eases: list[tuple[str, Callable[[float], float]]] = [
        ("none", lambda u: u),
        ("sine.out", lambda u: math.sin((u * math.pi) / 2.0)),
        ("sine.inOut", lambda u: -(math.cos(math.pi * u) - 1.0) / 2.0),
        ("expo.out", lambda u: 1.0 if u >= 1.0 else 1.0 - (2.0 ** (-10.0 * u))),
        ("circ.out", lambda u: math.sqrt(max(0.0, 1.0 - (u - 1.0) ** 2))),
    ]
    for k in (1, 2, 3, 4):
        eases.append((f"power{k}.in", lambda u, p=k + 1: u ** p))
        eases.append((f"power{k}.out", lambda u, p=k + 1: 1.0 - (1.0 - u) ** p))
        eases.append((
            f"power{k}.inOut",
            lambda u, pw=k: (2 ** pw) * (u ** (pw + 1)) if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** (pw + 1)) / 2.0,
        ))
    for i in range(26):
        s = round(0.5 + i * 0.1, 1)
        eases.append((f"back.out({s:.1f})", lambda u, sv=s: 1.0 + (sv + 1.0) * ((u - 1.0) ** 3) + sv * ((u - 1.0) ** 2)))
    for p in (0.2, 0.25, 0.3, 0.4, 0.5):
        eases.append((
            f"elastic.out(1,{p})",
            lambda u, pv=p: 0.0 if u <= 0.0 else (1.0 if u >= 1.0 else (2.0 ** (-10.0 * u)) * math.sin(((u - pv / 4.0) * 2.0 * math.pi) / pv) + 1.0),
        ))
    return eases


_EASES = _gsap_eases()


def fit_motion_curve(values: list[float], fps: float, *, start_s: float = 0.0, prop: str = "x") -> dict[str, Any] | None:
    """Fit a monotonic or overshoot trajectory to the closest named GSAP ease."""
    if len(values) < 4:
        return None
    rate = float(fps) if fps > 0 else 30.0
    v_start, v_end = float(values[0]), float(values[-1])
    span = v_end - v_start
    if abs(span) < 1.5:
        return None

    # Trim only true zero-motion leading/trailing holds (identical consecutive values at endpoints)
    eps = 1e-9
    i0 = 0
    while i0 < len(values) - 3 and abs(values[i0] - v_start) <= eps and abs(values[i0 + 1] - values[i0]) <= eps:
        i0 += 1
    i1 = len(values) - 1
    while i1 > i0 + 2 and abs(values[i1] - v_end) <= eps and abs(values[i1] - values[i1 - 1]) <= eps:
        i1 -= 1

    seg = values[i0:i1 + 1]
    if len(seg) < 3:
        return None
    norm = [(float(v) - v_start) / span for v in seg]
    n_seg = len(norm)
    us = [idx / float(n_seg - 1) for idx in range(n_seg)]

    best_name = "none"
    best_rmse = float("inf")
    for name, fn in _EASES:
        err_sq = sum((norm[idx] - fn(us[idx])) ** 2 for idx in range(n_seg))
        rmse = math.sqrt(err_sq / n_seg)
        if rmse < best_rmse:
            best_rmse = rmse
            best_name = name

    overshoot_pct = round(max(0.0, (max(norm) - 1.0) * 100.0), 1)
    anticipation_pct = round(max(0.0, (-min(norm)) * 100.0), 1)
    return {
        "prop": prop,
        "from": round(v_start, 2),
        "to": round(v_end, 2),
        "start_s": round(start_s + i0 / rate, 4),
        "duration_s": round((i1 - i0) / rate, 4),
        "frames": i1 - i0 + 1,
        "ease": best_name,
        "rmse": round(best_rmse, 4),
        "overshoot_pct": overshoot_pct,
        "anticipation_pct": anticipation_pct,
    }


def measure_motion_curve(
    video_path: Path,
    start_s: float,
    duration_s: float,
    roi: tuple[int, int, int, int],
    *,
    diff_threshold: float = 24.0,
) -> dict[str, Any]:
    """Track a moving foreground element inside `roi` over `[start_s, start_s + duration_s]` and fit GSAP ease(s)."""
    cap = cv2.VideoCapture(str(Path(video_path).resolve()))
    try:
        if not cap.isOpened():
            return {"moves": [], "frames": 0}
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        start_f = max(0, int(round(start_s * fps)))
        n_frames = max(4, int(round(duration_s * fps)))
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)

        rx, ry, rw, rh = [int(v) for v in roi]
        bg: np.ndarray | None = None
        series: dict[str, list[float]] = {"x": [], "y": [], "w": [], "h": []}
        read_n = 0
        for _ in range(n_frames):
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            read_n += 1
            crop = frame[ry:ry + rh, rx:rx + rw].astype(np.float32)
            if crop.size == 0:
                break
            if bg is None:
                border = np.concatenate([crop[0, :], crop[-1, :], crop[:, 0], crop[:, -1]], axis=0)
                bg = np.median(border, axis=0)
            dist = np.linalg.norm(crop - bg[None, None, :], axis=2)
            ys, xs = np.where(dist >= diff_threshold)
            if xs.size >= 8:
                series["x"].append(float(rx + (xs.min() + xs.max()) * 0.5))
                series["y"].append(float(ry + (ys.min() + ys.max()) * 0.5))
                series["w"].append(float(xs.max() - xs.min() + 1))
                series["h"].append(float(ys.max() - ys.min() + 1))

        moves: list[dict[str, Any]] = []
        for prop, vals in series.items():
            fitted = fit_motion_curve(vals, fps, start_s=start_s, prop=prop)
            if fitted is not None:
                moves.append(fitted)
        moves.sort(key=lambda m: abs(m["to"] - m["from"]), reverse=True)
        return {"frames": read_n, "fps": round(fps, 4), "moves": moves}
    finally:
        cap.release()


# ---------------------------------------------------------------------------
# 7. Motion Energy Curve
# ---------------------------------------------------------------------------

def measure_motion_energy_from_frames(frames_bgr: list[np.ndarray]) -> dict[str, Any]:
    """Compute mean and p90 frame-to-frame visual motion energy across sampled frames."""
    if len(frames_bgr) < 2:
        return {"frames": len(frames_bgr), "mean_energy": 0.0, "p90_energy": 0.0, "still_share": 1.0}
    sigs = [_to_signature(f) for f in frames_bgr]
    diffs = [float(np.abs(sigs[i] - sigs[i - 1]).mean()) for i in range(1, len(sigs))]
    sorted_d = sorted(diffs)
    p90_idx = min(len(sorted_d) - 1, int(round(0.90 * (len(sorted_d) - 1))))
    still = sum(1 for d in diffs if d < 0.8) / float(len(diffs))
    return {
        "frames": len(frames_bgr),
        "mean_energy": round(sum(diffs) / float(len(diffs)), 2),
        "p90_energy": round(sorted_d[p90_idx], 2),
        "still_share": round(still, 2),
    }


def measure_motion_energy(video_path: Path, *, max_samples: int = 48) -> dict[str, Any]:
    frames, _ = _sample_video_frames(video_path, max_samples=max_samples)
    return measure_motion_energy_from_frames(frames)


def compare_motion_energy(ref_energy: dict[str, Any], yours_energy: dict[str, Any]) -> dict[str, Any]:
    ref_m = max(0.5, float(ref_energy.get("mean_energy") or 0.0))
    yours_m = float(yours_energy.get("mean_energy") or 0.0)
    ratio = round(yours_m / ref_m, 2)
    return {
        "ref_mean_energy": round(float(ref_energy.get("mean_energy") or 0.0), 2),
        "draft_mean_energy": round(yours_m, 2),
        "energy_ratio": ratio,
        "pass": ENERGY_RATIO_RANGE[0] <= ratio <= ENERGY_RATIO_RANGE[1],
    }


# ---------------------------------------------------------------------------
# 8. Audio/Video Lip-Sync Lag Correlation
# ---------------------------------------------------------------------------

def _pearson(a: np.ndarray, b: np.ndarray) -> float:
    if a.size < 4 or b.size < 4 or a.size != b.size:
        return 0.0
    da = a - float(a.mean())
    db = b - float(b.mean())
    denom = float(np.sqrt(np.sum(da * da) * np.sum(db * db)))
    if denom <= 1e-9:
        return 0.0
    return float(np.sum(da * db) / denom)


def measure_av_sync(
    video_path: Path,
    mouth_roi: tuple[int, int, int, int],
    *,
    start_s: float = 0.0,
    end_s: float | None = None,
    max_lag_ms: int = 400,
) -> dict[str, Any]:
    """Correlate mouth-ROI luma motion against 16 kHz audio envelope change to measure AV lag (ms)."""
    src = Path(video_path).resolve()
    info = video_engine.probe_video(src)
    if not info.get("has_audio"):
        return {"confidence": "none", "pass": None, "best_lag_ms": None, "note": "video has no audio stream"}
    dur = float(info.get("duration_s") or 0.0)
    t_end = min(dur, float(end_s)) if end_s is not None else min(dur, start_s + 12.0)
    span = max(0.0, t_end - start_s)
    if span < 1.5:
        return {"confidence": "none", "pass": None, "best_lag_ms": None, "note": "window shorter than 1.5s"}

    # Extract 16 kHz mono WAV via FFmpeg
    sr = 16000
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = Path(tmp.name)
    try:
        audio_adapter._run_ffmpeg(
            ["-y", "-loglevel", "error", "-ss", f"{start_s:.3f}", "-t", f"{span:.3f}",
             "-i", str(src), "-vn", "-ac", "1", "-ar", str(sr), "-c:a", "pcm_s16le", str(wav_path)],
            timeout=60,
        )
        with wave.open(str(wav_path), "rb") as wf:
            raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    finally:
        wav_path.unlink(missing_ok=True)

    cap = cv2.VideoCapture(str(src))
    try:
        if not cap.isOpened():
            return {"confidence": "none", "pass": None, "best_lag_ms": None, "note": "cannot open video"}
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(start_s * fps)))
        rx, ry, rw, rh = [int(v) for v in mouth_roi]
        n_want = int(round(span * fps))
        prev: np.ndarray | None = None
        mouth_motion: list[float] = []
        for _ in range(n_want):
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            crop = cv2.cvtColor(frame[ry:ry + rh, rx:rx + rw], cv2.COLOR_BGR2GRAY).astype(np.float32)
            if prev is not None:
                mouth_motion.append(float(np.abs(crop - prev).mean()))
            prev = crop
    finally:
        cap.release()

    if len(mouth_motion) < 12:
        return {"confidence": "none", "pass": None, "best_lag_ms": None, "note": "insufficient frames"}

    frame_s = 1.0 / fps
    env: list[float] = []
    for i in range(len(mouth_motion) + 1):
        a = int(i * frame_s * sr)
        b = max(a + 1, int((i + 1) * frame_s * sr))
        chunk = samples[a:b]
        env.append(float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0)
    speech_delta = np.abs(np.diff(np.array(env, dtype=np.float32)))
    motion_arr = np.array(mouth_motion[:speech_delta.size], dtype=np.float32)
    speech_delta = speech_delta[:motion_arr.size]

    reach = max(1, int(round((max_lag_ms / 1000.0) * fps)))
    lags: list[tuple[int, float]] = []
    for lag in range(-reach, reach + 1):
        if lag >= 0:
            s_slice = speech_delta[:speech_delta.size - lag] if lag else speech_delta
            m_slice = motion_arr[lag:]
        else:
            s_slice = speech_delta[-lag:]
            m_slice = motion_arr[:motion_arr.size + lag]
        lags.append((lag, _pearson(s_slice, m_slice)))

    best_lag, peak = max(lags, key=lambda pair: pair[1])
    zero_corr = next((c for lg, c in lags if lg == 0), 0.0)
    other_corrs = [c for lg, c in lags if abs(lg - best_lag) > 2]
    margin = peak - (max(other_corrs) if other_corrs else 0.0)
    best_ms = round((best_lag / fps) * 1000.0, 1)
    if peak >= 0.35 and margin >= 0.08:
        conf = "high"
    elif peak >= 0.22:
        conf = "medium"
    else:
        conf = "low"
    ok_sync = (SYNC_BROADCAST_RANGE_MS[0] <= best_ms <= SYNC_BROADCAST_RANGE_MS[1]) if conf == "high" else True
    return {
        "best_lag_frames": best_lag,
        "best_lag_ms": best_ms,
        "peak_correlation": round(peak, 3),
        "zero_lag_correlation": round(zero_corr, 3),
        "margin": round(margin, 3),
        "confidence": conf,
        "pass": ok_sync,
    }


# ---------------------------------------------------------------------------
# 9. Synchronized Side-by-Side Export & Quantitative Reference Parity
# ---------------------------------------------------------------------------

def build_side_by_side_video(
    ref_path: Path,
    draft_path: Path,
    out_mp4: Path,
    *,
    height: int = 720,
    fps: int = 30,
) -> Path:
    """Render a synchronized side-by-side MP4 (`ORIGINAL | REMIX`) on one clock via FFmpeg `hstack`."""
    ref_src = Path(ref_path).resolve()
    draft_src = Path(draft_path).resolve()
    dst = Path(out_mp4).resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    target_h = max(240, (int(height) // 2) * 2)

    # Scale both to identical even height, pad/sync frame rate, stack horizontally, keep draft audio if present
    vf = (
        f"[0:v]fps={fps},scale=-2:{target_h}:flags=lanczos,setsar=1[left];"
        f"[1:v]fps={fps},scale=-2:{target_h}:flags=lanczos,setsar=1[right];"
        "[left][right]hstack=inputs=2:shortest=0[v]"
    )
    draft_info = video_engine.probe_video(draft_src)
    args = [
        "-y", "-loglevel", "error",
        "-i", str(ref_src),
        "-i", str(draft_src),
        "-filter_complex", vf,
        "-map", "[v]",
    ]
    if draft_info.get("has_audio"):
        args += ["-map", "1:a:0?", "-c:a", "aac", "-b:a", "128k"]
    else:
        args += ["-an"]
    args += [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(dst),
    ]
    audio_adapter._run_ffmpeg(args, timeout=180)
    return dst


def _cuts_beside(example: list[float], film: list[float], tolerance_s: float) -> tuple[list[float], list[float], list[tuple[float, float]]]:
    """The cuts of the example that the film has not, those that only the film has, and the pairs. Each cut has one partner."""
    free, missed, pairs = sorted(film), [], []
    for at in sorted(example):
        partner = next((one for one in free if abs(one - at) <= tolerance_s), None)   # the first that fits, so that a later one stays for the next cut
        if partner is None:
            missed.append(at)
        else:
            free.remove(partner)
            pairs.append((at, partner))
    return missed, free, pairs


def compare_videos_parity(
    draft_path: Path,
    ref_path: Path,
    *,
    sbs_out: Path | None = None,
    sheet_dir: Path | None = None,
    cut_tolerance_s: float = 0.35,
) -> dict[str, Any]:
    """Compare a remake with its example, moment by moment, at `$0`: the cuts that have no partner, where the example
    shows something and the film a plain ground (`sheet_dir` gets the picture), the numbers of look and movement, and
    optionally both films beside each other. There is no score: one number praised films in which nothing came on time."""
    draft_src = Path(draft_path).resolve()
    ref_src = Path(ref_path).resolve()

    draft_cuts = detect_classified_cuts(draft_src)
    ref_cuts = detect_classified_cuts(ref_src)
    draft_frames, _ = _sample_video_frames(draft_src, max_samples=24)
    ref_frames, _ = _sample_video_frames(ref_src, max_samples=24)

    look_parity = compare_look(measure_look_from_frames(ref_frames), measure_look_from_frames(draft_frames))
    energy_parity = compare_motion_energy(measure_motion_energy_from_frames(ref_frames), measure_motion_energy_from_frames(draft_frames))

    dur_ref = float(ref_cuts["duration_s"] or 0.0)
    dur_draft = float(draft_cuts["duration_s"] or 0.0)
    dur_ratio = round(dur_draft / max(0.1, dur_ref), 2) if dur_ref > 0 else 1.0
    film, example = draft_cuts["cut_timestamps"], ref_cuts["cut_timestamps"]
    if sheet_dir is not None and 0 < dur_ref <= pace.MOST_S:
        film, example = pace.cuts_only(draft_src, film), pace.cuts_only(ref_src, example)
    # A film of another length keeps either the seconds of the example or its proportions: the better of both is meant.
    stretched = dur_draft / dur_ref if dur_ref > 0 and dur_draft > 0 else 1.0
    missed, extra, pairs, scale = min(((*_cuts_beside([at * by for at in example], film, cut_tolerance_s), by) for by in (1.0, stretched)), key=lambda one: len(one[0]))
    rows = [{"at_s": round(at, 2), "nearest_s": round(min(film, key=lambda t: abs(t - at)), 2) if film else None} for at in missed]
    # A cut that came, but not on its frame: a viewer feels two frames when the sound lands on the other side.
    off = [{"at_s": round(at, 2), "came_s": round(came, 2)} for at, came in pairs if abs(came - at) > CUT_OFF_S]
    beside = turns.left_empty(ref_src, draft_src, Path(sheet_dir), dur_ref) if sheet_dir is not None and dur_ref > 0 else {}
    # A film that was stretched has other speeds on purpose.
    moving = pace.beside(ref_src, draft_src, example, film, Path(sheet_dir)) if sheet_dir is not None and scale == 1.0 and 0 < dur_ref <= pace.MOST_S else {}

    sbs_written: str | None = None
    if sbs_out is not None:
        try:
            sbs_written = str(build_side_by_side_video(ref_src, draft_src, sbs_out))
        except Exception:
            sbs_written = None

    return {
        "ok": not missed,
        "duration_delta_s": round(dur_draft - dur_ref, 2),
        "duration_ratio": dur_ratio,
        "cuts_parity": {
            "ref_cuts": len(example), "draft_cuts": len(film), "matched": len(example) - len(missed),
            "missed": rows, "extra_s": [round(at, 2) for at in extra], "pass": not missed,
            **({"off": off} if off else {}),
            **({"stretched_by": round(scale, 3)} if scale != 1.0 else {}),
        },
        "look_parity": look_parity,
        "energy_parity": energy_parity,
        **({"empty": beside["empty"]} if beside.get("empty") else {}),
        **({"empty_unread": beside["unread"]} if beside.get("unread") else {}),
        **({"sheet": beside["sheet"]} if beside.get("sheet") else {}),
        **({"movement": moving["movement"]} if moving.get("movement") else {}),
        **({"movement_unread": moving["unread"]} if moving.get("unread") else {}),
        **({"movement_sheet": moving["sheet"]} if moving.get("sheet") else {}),
        **({"sbs_file": sbs_written} if sbs_written is not None else {}),
    }


def parity_notes(parity: dict[str, Any]) -> list[str]:
    """What a comparison found, in sentences with their seconds. Nothing here fails a film: a remake may differ on purpose."""
    notes = []
    for one in (parity.get("cuts_parity") or {}).get("missed") or ():
        near = f"the nearest is at {one['nearest_s']:.2f} s" if one.get("nearest_s") is not None else "the film has no cut at all"
        notes.append(f"The example cuts at {one['at_s']:.2f} s and this film does not: {near}.")
    if off := (parity.get("cuts_parity") or {}).get("off"):
        said = ", ".join(f"{one['came_s']:.2f} s and not at {one['at_s']:.2f} s" for one in off[:8])
        notes.append(f"{'Cuts come' if len(off) > 1 else 'One cut comes'} at {said}. Keep that only when the sound of this film lands there.")
    if extra := (parity.get("cuts_parity") or {}).get("extra_s"):
        notes.append(f"This film cuts at {', '.join(f'{at:.2f}' for at in extra[:8])} s, where the example does not.")
    notes += pace.notes(parity)
    if empty := parity.get("empty"):
        where = ", ".join(f"{a:.2f} to {b:.2f}" for a, b in empty[:8])
        notes.append(f"At {where} s a part of the picture is a plain ground where the example shows something: the rest may well be there. "
                     "Look whether something is missing" + (", late" if any(b - a < 1.0 for a, b in empty) else "") + " or too small. "
                     "In a filmed shot a wall or a sky reads like that too.")
    return notes
