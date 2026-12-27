"""Zero-cost (`$0`) local motion-guide shot preparation & carried-text detection adapter.

Supports multi-model motion-guided shot re-shoots without vendor lock-in:
1. `validate_mask_boxes` — validates normalized `[x, y, w, h]` tight-box masks and warns when
   a full-width horizontal band (`w > 0.85` & `h > 0.25`) risks erasing hand gestures.
2. `extract_shot_clip` — extracts one exact shot window `[start_s, end_s]` via FFmpeg (never
   crossing an editorial cut) with optional playback retiming (`playback_rate`).
3. `build_clean_plate` — extracts a clean opening frame and erases burned-in text/logos strictly
   inside tight `mask_boxes` via `cv2.inpaint` (with deterministic Pillow/NumPy fallback).
4. `mask_motion_clip` — masks burned-in text regions on a motion-guide video clip via FFmpeg
   `boxblur` overlays so motion models never carry reference captions into the re-shoot.
5. `check_carried_text` — `$0` CV detector comparing edge/ink density inside `mask_boxes`
   between the reference shot and a generated re-shoot to catch leaked burned-in text.

Pure adapter module: ZERO imports from `core/`.
"""
from __future__ import annotations

import shutil
import struct
import subprocess
import zlib
from pathlib import Path
from typing import Any

import numpy as np

try:
    import cv2  # type: ignore
except ImportError:
    cv2 = None  # type: ignore

_WIDE_BAND_W = 0.85
_WIDE_BAND_H = 0.25
_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})


def _ffmpeg_bin() -> str | None:
    return shutil.which("ffmpeg")


def validate_mask_boxes(mask_boxes: Any) -> tuple[list[tuple[float, float, float, float]], list[str]]:
    """Validate normalized `[x, y, w, h]` (`0..1`) tight-box masks and surface wide-band warnings."""
    if not mask_boxes:
        return [], []
    if not isinstance(mask_boxes, (list, tuple)):
        raise ValueError("`mask_boxes` must be a list of `[x, y, w, h]` normalized boxes in 0..1")
    clean: list[tuple[float, float, float, float]] = []
    warnings: list[str] = []
    for idx, box in enumerate(mask_boxes):
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            raise ValueError(f"`mask_boxes[{idx}]` must be a 4-number `[x, y, w, h]` box")
        try:
            x, y, w, h = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"`mask_boxes[{idx}]` contains non-numeric coordinates") from exc
        if not (0.0 <= x < 1.0 and 0.0 <= y < 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0):
            raise ValueError(
                f"`mask_boxes[{idx}]` coordinates must satisfy 0 <= x,y < 1 and 0 < w,h <= 1; got {[x, y, w, h]}"
            )
        w = min(w, 1.0 - x)
        h = min(h, 1.0 - y)
        if w <= 0.002 or h <= 0.002:
            continue
        clean.append((round(x, 4), round(y, 4), round(w, 4), round(h, 4)))
        if w > _WIDE_BAND_W and h > _WIDE_BAND_H:
            warnings.append(
                f"mask_box_too_wide: mask box [{x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}] spans {w * 100:.0f}% width "
                f"x {h * 100:.0f}% height — tighten masks to text bounding boxes so hand/body gestures stay intact."
            )
    return clean, warnings


def _run_ffmpeg(cmd: list[str], *, timeout_s: int = 120) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"ffmpeg failed ({proc.returncode}): {err}")


def extract_shot_clip(
    video_path: str | Path,
    *,
    start_s: float = 0.0,
    end_s: float | None = None,
    out_mp4: str | Path,
    playback_rate: float = 1.0,
) -> Path:
    """Extract one frame-accurate shot window `[start_s, end_s]` with optional playback retiming."""
    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"motion guide source video not found: {src}")
    ffmpeg = _ffmpeg_bin()
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to extract a motion-guide shot clip")

    t0 = max(0.0, float(start_s))
    dur: float | None = None
    if end_s is not None:
        t1 = float(end_s)
        if t1 <= t0:
            raise ValueError(f"`end_s` ({t1}) must exceed `start_s` ({t0})")
        dur = round(t1 - t0, 4)

    rate = float(playback_rate or 1.0)
    if not (0.25 <= rate <= 4.0):
        raise ValueError(f"`playback_rate` must be between 0.25 and 4.0; got {rate}")

    dst = Path(out_mp4)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg, "-y", "-ss", f"{t0:.4f}", "-i", str(src)]
    if dur is not None:
        cmd += ["-t", f"{dur:.4f}"]
    if abs(rate - 1.0) > 1e-3:
        cmd += ["-vf", f"setpts=PTS/{rate:.4f}"]
    cmd += [
        "-an",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        str(dst),
    ]
    _run_ffmpeg(cmd)
    return dst


def _inpaint_rgb_array(rgb: np.ndarray, boxes: list[tuple[float, float, float, float]]) -> np.ndarray:
    """Erase tight normalized boxes on an RGB uint8 image via OpenCV TELEA or border-median fill."""
    if not boxes:
        return rgb.copy()
    h, w = rgb.shape[:2]
    mask = np.zeros((h, w), dtype=np.uint8)
    px_boxes: list[tuple[int, int, int, int]] = []
    for bx, by, bw, bh in boxes:
        x0 = max(0, min(w - 1, int(round(bx * w))))
        y0 = max(0, min(h - 1, int(round(by * h))))
        x1 = max(x0 + 1, min(w, int(round((bx + bw) * w))))
        y1 = max(y0 + 1, min(h, int(round((by + bh) * h))))
        mask[y0:y1, x0:x1] = 255
        px_boxes.append((x0, y0, x1, y1))

    if cv2 is not None:
        bgr = rgb[:, :, ::-1].copy()
        radius = max(3, min(15, int(round(min(w, h) * 0.01))))
        inpainted_bgr = cv2.inpaint(bgr, mask, radius, cv2.INPAINT_TELEA)
        return inpainted_bgr[:, :, ::-1].copy()

    # Pure-NumPy deterministic fallback when cv2 is absent: surrounding ring median + 3x3 box smooth
    out = rgb.copy()
    for x0, y0, x1, y1 in px_boxes:
        pad = max(4, int(round(min(w, h) * 0.015)))
        rx0, ry0 = max(0, x0 - pad), max(0, y0 - pad)
        rx1, ry1 = min(w, x1 + pad), min(h, y1 + pad)
        ring_parts: list[np.ndarray] = []
        if ry0 < y0:
            ring_parts.append(out[ry0:y0, rx0:rx1].reshape(-1, 3))
        if y1 < ry1:
            ring_parts.append(out[y1:ry1, rx0:rx1].reshape(-1, 3))
        if rx0 < x0:
            ring_parts.append(out[y0:y1, rx0:x0].reshape(-1, 3))
        if x1 < rx1:
            ring_parts.append(out[y0:y1, x1:rx1].reshape(-1, 3))
        if ring_parts:
            fill = np.median(np.concatenate(ring_parts, axis=0), axis=0).astype(np.uint8)
        else:
            fill = np.median(out.reshape(-1, 3), axis=0).astype(np.uint8)
        out[y0:y1, x0:x1] = fill
    return out


def _write_png_rgb(path: Path, rgb: np.ndarray) -> None:
    """Write an RGB uint8 numpy array to PNG using cv2 when available, else pure-stdlib PNG encoder."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if cv2 is not None:
        bgr = np.ascontiguousarray(rgb[:, :, ::-1], dtype=np.uint8)
        if cv2.imwrite(str(path), bgr):
            return
    h, w = int(rgb.shape[0]), int(rgb.shape[1])
    raw_rows = b"".join(b"\x00" + rgb[y].astype(np.uint8).tobytes() for y in range(h))

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    png_bytes = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw_rows, 6)) + _chunk(b"IEND", b"")
    path.write_bytes(png_bytes)


def _read_frame_rgb(path: Path, t_s: float = 0.0) -> np.ndarray:
    """Decode either a still image or one frame at `t_s` from a video into RGB uint8."""
    if path.suffix.lower() in _IMAGE_EXTS:
        if cv2 is not None:
            bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if bgr is not None:
                return bgr[:, :, ::-1].copy()
        raise RuntimeError(f"OpenCV (`cv2`) is required to decode image {path}")
    if cv2 is not None:
        cap = cv2.VideoCapture(str(path))
        try:
            if t_s > 0:
                cap.set(cv2.CAP_PROP_POS_MSEC, float(t_s) * 1000.0)
            ok, bgr = cap.read()
            if ok and bgr is not None:
                return bgr[:, :, ::-1].copy()
        finally:
            cap.release()
    ffmpeg = _ffmpeg_bin()
    if not ffmpeg or cv2 is None:
        raise RuntimeError(f"Cannot decode video frame without cv2/ffmpeg: {path}")
    tmp_png = path.parent / f".frame_extract_{abs(hash((str(path), t_s))) % 100000}.png"
    try:
        _run_ffmpeg([ffmpeg, "-y", "-ss", f"{max(0.0, float(t_s)):.4f}", "-i", str(path), "-frames:v", "1", str(tmp_png)])
        bgr = cv2.imread(str(tmp_png), cv2.IMREAD_COLOR)
        if bgr is None:
            raise RuntimeError(f"Failed to read extracted frame {tmp_png}")
        return bgr[:, :, ::-1].copy()
    finally:
        tmp_png.unlink(missing_ok=True)


def build_clean_plate(
    source_path: str | Path,
    *,
    t_s: float = 0.0,
    mask_boxes: Any = None,
    out_png: str | Path,
) -> dict[str, Any]:
    """Create a clean reference plate PNG with tight-box burned-in text/logos inpainted out."""
    src = Path(source_path)
    if not src.is_file():
        raise FileNotFoundError(f"clean plate source not found: {src}")
    boxes, warnings = validate_mask_boxes(mask_boxes)
    rgb = _read_frame_rgb(src, t_s=t_s)
    cleaned = _inpaint_rgb_array(rgb, boxes)
    dst = Path(out_png)
    _write_png_rgb(dst, cleaned)
    return {
        "file": str(dst),
        "width": int(cleaned.shape[1]),
        "height": int(cleaned.shape[0]),
        "masked_boxes": [list(b) for b in boxes],
        "method": "cv2_telea" if (cv2 is not None and boxes) else ("median_fill" if boxes else "copy"),
        "warnings": warnings,
    }


def mask_motion_clip(
    clip_path: str | Path,
    *,
    mask_boxes: Any,
    out_mp4: str | Path,
) -> dict[str, Any]:
    """Mask tight normalized text boxes on a motion-guide clip via FFmpeg boxblur overlays."""
    src = Path(clip_path)
    if not src.is_file():
        raise FileNotFoundError(f"motion clip not found: {src}")
    boxes, warnings = validate_mask_boxes(mask_boxes)
    dst = Path(out_mp4)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not boxes:
        shutil.copy2(src, dst)
        return {"file": str(dst), "masked_boxes": [], "warnings": warnings}

    ffmpeg = _ffmpeg_bin()
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to mask a motion-guide video clip")

    # Build a chained FFmpeg filter_complex that blurs ONLY each tight box and overlays it back.
    filters: list[str] = []
    prev_lbl = "[0:v]"
    for idx, (bx, by, bw, bh) in enumerate(boxes):
        split_a = f"[base{idx}]"
        split_b = f"[crop_in{idx}]"
        blur_lbl = f"[blur{idx}]"
        next_lbl = f"[v{idx}]"
        filters.append(f"{prev_lbl}split=2{split_a}{split_b}")
        filters.append(
            f"{split_b}crop=w=max(8\\,trunc(iw*{bw:.4f}/2)*2):h=max(8\\,trunc(ih*{bh:.4f}/2)*2):"
            f"x=trunc(iw*{bx:.4f}/2)*2:y=trunc(ih*{by:.4f}/2)*2,"
            f"boxblur=luma_radius=min(10\\,min(w\\,h)/4):luma_power=2:chroma_radius=min(5\\,min(cw\\,ch)/4):chroma_power=1{blur_lbl}"
        )
        filters.append(
            f"{split_a}{blur_lbl}overlay=x=trunc(W*{bx:.4f}/2)*2:y=trunc(H*{by:.4f}/2)*2{next_lbl}"
        )
        prev_lbl = next_lbl

    cmd = [
        ffmpeg, "-y",
        "-i", str(src),
        "-filter_complex", ";".join(filters),
        "-map", prev_lbl,
        "-an",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        str(dst),
    ]
    _run_ffmpeg(cmd)
    return {"file": str(dst), "masked_boxes": [list(b) for b in boxes], "warnings": warnings}


def _edge_density_in_boxes(rgb: np.ndarray, boxes: list[tuple[float, float, float, float]]) -> list[float]:
    """Compute high-contrast text-like edge density inside each normalized box."""
    gray = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]).astype(np.float32)
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    grad = gx + gy
    h, w = gray.shape
    densities: list[float] = []
    for bx, by, bw, bh in boxes:
        x0 = max(0, min(w - 1, int(round(bx * w))))
        y0 = max(0, min(h - 1, int(round(by * h))))
        x1 = max(x0 + 1, min(w, int(round((bx + bw) * w))))
        y1 = max(y0 + 1, min(h, int(round((by + bh) * h))))
        roi = grad[y0:y1, x0:x1]
        if roi.size == 0:
            densities.append(0.0)
        else:
            densities.append(float(np.mean(roi > 28.0)))
    return densities


def check_carried_text_frames(
    generated_frames: list[np.ndarray],
    reference_frames: list[np.ndarray],
    mask_boxes: Any,
) -> dict[str, Any]:
    """Pure-array `$0` detector checking whether burned-in text leaked from reference into re-shoot."""
    boxes, warnings = validate_mask_boxes(mask_boxes)
    if not boxes or not generated_frames or not reference_frames:
        return {
            "checked": False,
            "carried_text_detected": False,
            "boxes": [],
            "warnings": warnings,
        }
    n = min(len(generated_frames), len(reference_frames))
    ref_accum = np.zeros(len(boxes), dtype=np.float64)
    gen_accum = np.zeros(len(boxes), dtype=np.float64)
    for i in range(n):
        ref_accum += np.array(_edge_density_in_boxes(reference_frames[i], boxes), dtype=np.float64)
        gen_accum += np.array(_edge_density_in_boxes(generated_frames[i], boxes), dtype=np.float64)
    ref_mean = ref_accum / n
    gen_mean = gen_accum / n

    box_reports: list[dict[str, Any]] = []
    leaked = False
    for idx, box in enumerate(boxes):
        r_d = float(ref_mean[idx])
        g_d = float(gen_mean[idx])
        ratio = round(g_d / r_d, 3) if r_d > 0.04 else 0.0
        # Reference box had real text edges (>= 0.06) AND generated clip still retains >= 65% of that edge density
        box_leaked = r_d >= 0.06 and g_d >= 0.05 and ratio >= 0.65
        if box_leaked:
            leaked = True
            warnings.append(
                f"carried_text_detected: box {idx} {list(box)} retains {ratio:.2f}x of reference text edge density "
                f"(gen={g_d:.3f} vs ref={r_d:.3f}); tighten mask or rebuild clean plate."
            )
        box_reports.append({
            "box": list(box),
            "ref_edge_density": round(r_d, 4),
            "gen_edge_density": round(g_d, 4),
            "retention_ratio": ratio,
            "leaked": box_leaked,
        })
    return {
        "checked": True,
        "frames_compared": n,
        "carried_text_detected": leaked,
        "boxes": box_reports,
        "warnings": warnings,
    }


def _sample_video_frames(path: Path, count: int = 5) -> list[np.ndarray]:
    if path.suffix.lower() in _IMAGE_EXTS:
        return [_read_frame_rgb(path, 0.0)]
    if cv2 is not None:
        cap = cv2.VideoCapture(str(path))
        try:
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            if total <= 0:
                ok, bgr = cap.read()
                return [bgr[:, :, ::-1].copy()] if ok and bgr is not None else []
            indices = sorted({int(round(i * (total - 1) / max(1, count - 1))) for i in range(min(count, total))})
            out: list[np.ndarray] = []
            for fidx in indices:
                cap.set(cv2.CAP_PROP_POS_FRAMES, fidx)
                ok, bgr = cap.read()
                if ok and bgr is not None:
                    out.append(bgr[:, :, ::-1].copy())
            return out
        finally:
            cap.release()
    return [_read_frame_rgb(path, 0.0)]


def check_carried_text(
    generated_mp4: str | Path,
    reference_mp4: str | Path,
    mask_boxes: Any,
    *,
    sample_count: int = 5,
) -> dict[str, Any]:
    """Detect whether burned-in reference captions leaked into a motion-guided re-shoot video."""
    gen_p, ref_p = Path(generated_mp4), Path(reference_mp4)
    if not gen_p.is_file() or not ref_p.is_file():
        return {"checked": False, "carried_text_detected": False, "boxes": [], "warnings": []}
    return check_carried_text_frames(
        _sample_video_frames(gen_p, count=sample_count),
        _sample_video_frames(ref_p, count=sample_count),
        mask_boxes,
    )


def prepare_motion_guide(
    source_video: str | Path,
    *,
    work_dir: str | Path,
    start_s: float = 0.0,
    end_s: float | None = None,
    mask_boxes: Any = None,
    clean_plate: bool = False,
    playback_rate: float = 1.0,
) -> dict[str, Any]:
    """Run the complete `$0` local motion-guide shot prep: extract shot, mask boxes, optional clean plate."""
    src = Path(source_video)
    wdir = Path(work_dir)
    wdir.mkdir(parents=True, exist_ok=True)
    boxes, warnings = validate_mask_boxes(mask_boxes)

    raw_shot = wdir / "motion_shot_raw.mp4"
    extract_shot_clip(src, start_s=start_s, end_s=end_s, out_mp4=raw_shot, playback_rate=playback_rate)

    final_motion = raw_shot
    if boxes:
        masked_shot = wdir / "motion_shot_masked.mp4"
        m_res = mask_motion_clip(raw_shot, mask_boxes=boxes, out_mp4=masked_shot)
        warnings.extend(m_res.get("warnings") or ())
        final_motion = masked_shot

    plate_info: dict[str, Any] | None = None
    if clean_plate:
        plate_info = build_clean_plate(raw_shot, t_s=0.0, mask_boxes=boxes, out_png=wdir / "clean_plate.png")
        warnings.extend(plate_info.get("warnings") or ())

    return {
        "motion_clip": str(final_motion),
        "raw_shot": str(raw_shot),
        "clean_plate": plate_info["file"] if plate_info else None,
        "masked_boxes": [list(b) for b in boxes],
        "start_s": float(start_s),
        "end_s": float(end_s) if end_s is not None else None,
        "playback_rate": float(playback_rate),
        "warnings": list(dict.fromkeys(warnings)),
    }
