"""Dual-engine video rendering, FFprobe/FFmpeg measurement, and cut-review strip adapter.

Pure adapter: zero imports from `core/`. Implements HyperFrames-first video routing:
- HyperFrames (`adapters/renderer.py`, `renderer.ENGINE`) is the primary default engine (`auto`)
  for vertical (`9:16`), square (`1:1`), and landscape (`16:9`) edited films, HTML/UI beats
  (`needs_html` or `device in ("screen", "card")`), and Cloud Linux worker containers.
- EffectCraft (`effectcraft-cli` 0.25.1) is retained strictly as an optional/deprecated fallback:
  explicit `requested="effectcraft"` for vertical non-HTML timelines, or automatic fallback when
  HyperFrames is unavailable on a host where `effectcraft-cli` is installed.
- Every font comes from the kit shelf (`kit/fonts/` copied beside the HyperFrames page or via
  `EFFECTCRAFT_FONT_DIRS`), never machine fonts.
- Clean subprocess environments strip ALL provider API keys and telemetry.
- Zero per-frame grain/noise effects over the frame (keeps file size clean and prevents bitrate bloat).
- Captions are strictly >= 30 px: boxed, outlined, or bare on a soft shade; they move `editorial`
  (words rise into focus one by one, `*marked*` keywords in mixed type), `kinetic` (words snap up, stressed ones pop)
  or `calm` (one fade), the same in both engines so keywords stand out clearly.
- Cut review contact strips tile frames around every cut boundary to catch 1–2 frame defects.
"""
from __future__ import annotations

import contextlib
import functools
import hashlib
import html
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from adapters import audio as audio_adapter
from adapters import footage, paths, personal, renderer

EFFECTCRAFT_TOOL = "effectcraft-cli"
EFFECTCRAFT_VERSION = "0.25.1"
HYPERFRAMES_ENGINE = renderer.ENGINE
HYPERFRAMES_VERSION = renderer.VERSION

_DEFAULT_KIT_DIR = paths.kit_dir()
_DEFAULT_KIT_FONTS_DIR = paths.fonts_dir()
KIT_DIR = _DEFAULT_KIT_DIR
KIT_FONTS_DIR = _DEFAULT_KIT_FONTS_DIR
HTML_ONLY_DEVICES = frozenset({"screen", "card", "cards"})


def kit_dir() -> Path:
    """Resolve the active Renderer Kit directory via the shared 3-tier resolver."""
    return Path(KIT_DIR) if KIT_DIR != _DEFAULT_KIT_DIR else paths.kit_dir()


def kit_fonts_dir() -> Path:
    """Resolve the bundled desktop font shelf (`kit/fonts/`)."""
    if KIT_FONTS_DIR != _DEFAULT_KIT_FONTS_DIR:
        return Path(KIT_FONTS_DIR)
    return kit_dir() / "fonts"


def kit_vendor_dir() -> Path:
    """Resolve the offline browser vendor scripts directory (`kit/vendor/`)."""
    return kit_dir() / "vendor"


def kit_video_widgets_dir() -> Path:
    """Resolve the reusable brand-neutral Video Widgets directory (`kit/video/widgets/`)."""
    return kit_dir() / "video" / "widgets"

MIN_CAPTION_PX = 30
STILL_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".svg"})
PICTURE_KBPS = 40000
READY_S = 15
RENDER_S = 600
FADE_S = 0.6   # how long words with no box take to fade in or out (s)
CAPTION_MOTIONS = ("editorial", "kinetic", "calm")
KEY_SCALE = 1.23   # how much larger a stressed keyword is set than its lead words (mixed type)
# How each word comes in: (seconds after the word before it, seconds it takes)
WORD_TIMES = {"editorial": (0.11, 0.62), "kinetic": (0.06, 0.30)}

_JS_EASINGS = (
    "function cl(x){return Math.min(Math.max(x,0),1);} "
    "function eo(x){x=cl(x);return x>=1?1:1-Math.pow(2,-10*x);} "
    "function io(x){x=cl(x);return x<0.5?4*x*x*x:1-Math.pow(-2*x+2,3)/2;} "
    "function ei(x){x=cl(x);return x*x;} "
    "function p3(x){x=cl(x);return 1-Math.pow(1-x,3);} "
)


class EngineError(Exception):
    """Video rendering engine error carrying an actionable `fix`."""

    def __init__(self, why: str, fix: str = ""):
        super().__init__(why)
        self.why = why
        self.fix = fix


def effectcraft_env(work_dir: Path | None = None, *, fonts_dir: Path | None = None) -> dict[str, str]:
    """Build a clean environment for `effectcraft-cli`: zero API keys, bundled kit font shelf."""
    kept = {
        name: value
        for name, value in os.environ.items()
        if name in renderer.KEEP or name.startswith(renderer.KEEP_STARTS)
    }
    env = {
        **kept,
        "DO_NOT_TRACK": "1",
        "EFFECTCRAFT_FONT_DIRS": str((fonts_dir or kit_fonts_dir()).resolve()),
    }
    if work_dir is not None:
        env["EFFECTCRAFT_CONFIG_DIR"] = str((Path(work_dir) / "settings").resolve())
    return env


def _which_effectcraft() -> str | None:
    return shutil.which(EFFECTCRAFT_TOOL, path=effectcraft_env().get("PATH"))


def _run_effectcraft(
    args: list[str],
    cwd: Path,
    *,
    timeout: float = RENDER_S,
    fonts_dir: Path | None = None,
) -> subprocess.CompletedProcess:
    """Single seam for `effectcraft-cli` invocations. Mocked in unit tests."""
    exe = _which_effectcraft()
    if not exe:
        raise EngineError(
            f"{EFFECTCRAFT_TOOL} is not on PATH",
            f"Install {EFFECTCRAFT_TOOL} {EFFECTCRAFT_VERSION} or pass requested='hyperframes'.",
        )
    return subprocess.run(
        [exe, *[str(a) for a in args]],
        cwd=cwd,
        env=effectcraft_env(cwd, fonts_dir=fonts_dir),
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )


def _run_ffmpeg(args: list[str], *, timeout: float = RENDER_S) -> subprocess.CompletedProcess:
    """Single seam for FFmpeg invocations. Mocked in unit tests."""
    from adapters.audio import _command_binary

    ffmpeg_bin = _command_binary("ffmpeg")
    cmd = [str(a) for a in args]
    if not cmd or cmd[0] not in {"ffmpeg", ffmpeg_bin}:
        cmd = [ffmpeg_bin, *cmd]
    elif cmd[0] == "ffmpeg" and ffmpeg_bin != "ffmpeg":
        cmd[0] = ffmpeg_bin
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}): {(proc.stderr or '').strip()[-600:]}")
    return proc


def _run_ffprobe(args: list[str], *, timeout: float = 60) -> subprocess.CompletedProcess:
    """Single seam for FFprobe invocations. Mocked in unit tests."""
    from adapters.audio import _command_binary

    ffprobe_bin = _command_binary("ffprobe")
    cmd = [str(a) for a in args]
    if not cmd or cmd[0] not in {"ffprobe", ffprobe_bin}:
        cmd = [ffprobe_bin, *cmd]
    elif cmd[0] == "ffprobe" and ffprobe_bin != "ffprobe":
        cmd[0] = ffprobe_bin
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed (exit {proc.returncode}): {(proc.stderr or '').strip()[-600:]}")
    return proc


def effectcraft_ready() -> dict:
    """Check whether `effectcraft-cli` at the pinned version is available on this host.

    Returns `{engine, version, ok, why, fix}` using a clean environment (zero API keys,
    `EFFECTCRAFT_FONT_DIRS` pointed to the kit font shelf).
    """
    base = {"engine": EFFECTCRAFT_TOOL, "version": EFFECTCRAFT_VERSION}
    if _which_effectcraft() is None:
        return {
            **base,
            "ok": False,
            "why": f"{EFFECTCRAFT_TOOL} is not on PATH",
            "fix": f"Install {EFFECTCRAFT_TOOL} {EFFECTCRAFT_VERSION} on PATH, or use requested='auto' / 'hyperframes'.",
        }
    with tempfile.TemporaryDirectory() as scratch:
        try:
            done = _run_effectcraft(["--version"], Path(scratch), timeout=READY_S)
        except (OSError, EngineError, subprocess.TimeoutExpired) as exc:
            return {
                **base,
                "ok": False,
                "why": f"{EFFECTCRAFT_TOOL} did not start: {exc}",
                "fix": f"Reinstall {EFFECTCRAFT_TOOL} {EFFECTCRAFT_VERSION} or use requested='hyperframes'.",
            }
    stdout = (done.stdout or "").strip()
    if done.returncode != 0 or EFFECTCRAFT_VERSION not in stdout:
        got = " ".join(stdout.split()[-1:]) or "unknown"
        return {
            **base,
            "ok": False,
            "why": f"{EFFECTCRAFT_TOOL} is version {got}; expected {EFFECTCRAFT_VERSION}",
            "fix": f"Install {EFFECTCRAFT_TOOL} {EFFECTCRAFT_VERSION} or use requested='hyperframes'.",
        }
    return {**base, "ok": True, "why": "", "fix": ""}


def _canvas_dims(timeline: dict) -> tuple[int, int, int]:
    canvas = timeline.get("canvas") if isinstance(timeline.get("canvas"), dict) else {}
    w = int(timeline.get("width") or canvas.get("width") or 1080)
    h = int(timeline.get("height") or canvas.get("height") or 1920)
    fps = int(timeline.get("fps") or canvas.get("fps") or 30)
    return w, h, fps


def _timeline_beats(timeline: dict) -> list[dict]:
    raw = timeline.get("beats")
    if raw is None and isinstance(timeline.get("tracks"), dict):
        raw = timeline["tracks"].get("beats")
    return [b for b in (raw or ()) if isinstance(b, dict)]


def _timeline_captions(timeline: dict) -> list[dict]:
    raw = timeline.get("captions")
    if raw is None and isinstance(timeline.get("tracks"), dict):
        raw = timeline["tracks"].get("captions")
    return [c for c in (raw or ()) if isinstance(c, dict)]


def _timeline_end_card(timeline: dict) -> dict | None:
    ec = timeline.get("end_card") or timeline.get("end")
    if ec is None and isinstance(timeline.get("tracks"), dict):
        ec = timeline["tracks"].get("end_card")
    if isinstance(ec, dict) and ec.get("enabled") is not False:
        return ec
    return None


END_FRAME_MODES = frozenset({
    "sheet",
    "minimal_overlay",
    "fade_black",
    "kinetic_poster_close",
    "minimal_subject_aware",
    "depth_reveal_close",
    "clean_action_pill",
})


def _resolve_end_frame_mode(end_card: dict | None) -> str | None:
    """Resolve closing presentation mode with full backward compatibility for `sheet: bool`."""
    if not isinstance(end_card, dict) or end_card.get("enabled") is False:
        return None
    raw_mode = end_card.get("mode")
    if isinstance(raw_mode, str) and raw_mode.strip():
        mode = raw_mode.strip().lower()
        if mode == "none":
            return None
        if mode in END_FRAME_MODES:
            return mode
    if end_card.get("sheet") is False:
        return "minimal_overlay"
    if end_card.get("headline"):
        return "sheet"
    return None


def _has_cyrillic(text: str) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in str(text or ""))


def _is_light_surface(timeline: dict) -> bool:
    """True when the timeline explicitly declares a Light-Mode / bright daylight surface."""
    surf = str(timeline.get("surface") or timeline.get("scene_polarity") or "").strip().lower()
    if surf == "light":
        return True
    if surf == "dark":
        return False
    palette = timeline.get("palette") or timeline.get("colours") or timeline.get("colors") or {}
    return str(palette.get("surface") or "").strip().lower() == "light"


def _resolve_split_y_px(timeline: dict, h: int) -> int:
    """Resolve vertical split seam `split_y` in pixels from timeline ratio `[0.30, 0.70]` or pixel value."""
    raw = timeline.get("split_y")
    if raw is None and isinstance(timeline.get("canvas"), dict):
        raw = timeline["canvas"].get("split_y")
    if raw is None and isinstance(timeline.get("presenter"), dict):
        raw = timeline["presenter"].get("split_y")
    if raw is None and isinstance(timeline.get("manner"), dict):
        raw = timeline["manner"].get("split_y")
    if raw is None:
        return round(h * 0.44)
    val = float(raw)
    if 0.0 < val <= 1.0:
        return round(h * val)
    return max(1, min(h - 1, int(round(val))))


def _resolve_shade_spec(raw: object) -> tuple[str | None, float | None]:
    """Parse an optional `{colour|color, opacity}` scrim/shade override into `(hex_or_None, opacity_pct_or_None)`.

    Opacity in `(0.0, 1.0]` is normalized to percentage `(0, 100]`; `0.0` disables the scrim; values
    in `(1.0, 100.0]` are kept directly as percentage `[0, 100]`.
    """
    if not isinstance(raw, dict):
        return None, None
    col_raw = raw.get("colour") if raw.get("colour") is not None else raw.get("color")
    colour = str(col_raw).strip().lower() if isinstance(col_raw, str) and col_raw.strip() else None
    op_raw = raw.get("opacity")
    opacity_pct: float | None = None
    if op_raw is not None and not isinstance(op_raw, bool):
        try:
            fop = float(op_raw)
        except (TypeError, ValueError):
            fop = -1.0
        if math.isfinite(fop) and fop >= 0.0:
            opacity_pct = round(fop * 100.0 if fop <= 1.0 else min(100.0, fop), 3)
    return colour, opacity_pct


def _hex_to_rgba(hex_color: str, alpha: float) -> str:
    clean = str(hex_color or "#000000").strip().lstrip("#")
    if len(clean) == 3:
        clean = "".join(ch * 2 for ch in clean)
    if len(clean) != 6:
        clean = "000000"
    r, g, b = (int(clean[i:i + 2], 16) for i in (0, 2, 4))
    a = max(0.0, min(1.0, float(alpha)))
    return f"rgba({r}, {g}, {b}, {a:.3f})"


def _timeline_caption_scrim(timeline: dict, cap: dict | None = None) -> tuple[str | None, float | None]:
    """Resolve optional `captions.scrim` (`colour`, `opacity`) override for a caption cue or timeline."""
    gfx = timeline.get("graphics") if isinstance(timeline.get("graphics"), dict) else {}
    gfx_caps = gfx.get("captions") if isinstance(gfx.get("captions"), dict) else {}
    for candidate in (
        cap.get("scrim") if isinstance(cap, dict) else None,
        timeline.get("caption_scrim"),
        gfx_caps.get("scrim"),
    ):
        col, op = _resolve_shade_spec(candidate)
        if col is not None or op is not None:
            return col, op
    return None, None


def _timeline_end_shade(timeline: dict, end_frame: dict | None = None) -> tuple[str | None, float | None]:
    """Resolve optional `end_frame.shade` (`colour`, `opacity`) override for an end frame or timeline."""
    gfx = timeline.get("graphics") if isinstance(timeline.get("graphics"), dict) else {}
    gfx_ef = gfx.get("end_frame") if isinstance(gfx.get("end_frame"), dict) else {}
    for candidate in (
        end_frame.get("shade") if isinstance(end_frame, dict) else None,
        gfx.get("end_frame_shade"),
        gfx_ef.get("shade"),
    ):
        col, op = _resolve_shade_spec(candidate)
        if col is not None or op is not None:
            return col, op
    return None, None


def measure_caption_luma_drop(
    source_luma: float,
    rendered_luma: float,
    *,
    max_drop_pct: float = 15.0,
) -> dict:
    """Measure percentage luminance darkening between source footage and rendered frame under text.

    Positive `drop_pct` indicates `rendered_luma` is darker than `source_luma`. Brightening (for example,
    a soft paper-tinted scrim on a light daylight surface) reports `drop_pct <= 0.0` and passes (`ok=True`).
    Flags `ok=False` when `drop_pct > max_drop_pct`.
    """
    src = float(source_luma)
    ren = float(rendered_luma)
    limit = max(0.0, float(max_drop_pct))
    drop_pct = 0.0 if src <= 1e-6 else ((src - ren) / src) * 100.0
    ok = drop_pct <= limit + 1e-9
    return {
        "source_luma": round(src, 2),
        "rendered_luma": round(ren, 2),
        "drop_pct": round(drop_pct, 2),
        "max_drop_pct": round(limit, 2),
        "ok": ok,
        "warning": (
            ""
            if ok
            else (
                f"Rendered luminance dropped {drop_pct:.1f}% under text "
                f"({src:.1f} -> {ren:.1f}, limit <= {limit:.1f}%): "
                "use a polarity-aware paper scrim or tight text shadow on light surfaces."
            )
        ),
    }


def _box_xywh(box: tuple[float, float, float, float] | list[float] | dict) -> tuple[float, float, float, float]:
    """Normalize a `(x, y, w, h)` sequence or `{x, y, w, h}` dict into `(x, y, w, h)` floats."""
    if isinstance(box, dict):
        return (
            float(box.get("x", 0.0)),
            float(box.get("y", 0.0)),
            max(0.0, float(box.get("w", 0.0))),
            max(0.0, float(box.get("h", 0.0))),
        )
    x, y, w, h = box
    return float(x), float(y), max(0.0, float(w)), max(0.0, float(h))


def check_end_card_face_overlap(
    end_card_rect: tuple[float, float, float, float] | list[float] | dict,
    face_boxes: list[tuple[float, float, float, float] | dict],
) -> dict:
    """Check whether an end-frame stack rectangle `(x, y, w, h)` overlaps any detected face box `(x, y, w, h)`.

    Returns `{overlaps, ok, overlap_count, max_overlap_pct, hits, warning}`.
    """
    ex, ey, ew, eh = _box_xywh(end_card_rect)
    hits: list[dict] = []
    if ew > 0.0 and eh > 0.0:
        for raw_fb in face_boxes or ():
            fx, fy, fw, fh = _box_xywh(raw_fb)
            if fw <= 0.0 or fh <= 0.0:
                continue
            ix0 = max(ex, fx)
            iy0 = max(ey, fy)
            ix1 = min(ex + ew, fx + fw)
            iy1 = min(ey + eh, fy + fh)
            iw = max(0.0, ix1 - ix0)
            ih = max(0.0, iy1 - iy0)
            area = iw * ih
            if area > 0.0:
                pct = round(area / max(1e-6, fw * fh) * 100.0, 2)
                hits.append({
                    "face_box": [round(fx, 1), round(fy, 1), round(fw, 1), round(fh, 1)],
                    "intersection": [round(ix0, 1), round(iy0, 1), round(iw, 1), round(ih, 1)],
                    "overlap_area_px": round(area, 1),
                    "overlap_pct_of_face": pct,
                })
    max_pct = max((h["overlap_pct_of_face"] for h in hits), default=0.0)
    return {
        "overlaps": bool(hits),
        "ok": not hits,
        "overlap_count": len(hits),
        "max_overlap_pct": max_pct,
        "hits": hits,
        "warning": (
            ""
            if not hits
            else (
                f"End-frame stack overlaps {len(hits)} detected face(s) "
                f"(up to {max_pct:.1f}% of face area): shift end_card.placement to `upper_band` or `bottom`."
            )
        ),
    }


def solve_end_card_placement(
    face_boxes: list[tuple[float, float, float, float] | dict],
    canvas_h: int,
    *,
    requested: str = "auto",
) -> dict:
    """Solve subject-aware placement for `minimal_overlay` end frames from closing-shot face boxes.

    Boxes are `(x, y, w, h)` in canvas pixels. Under `requested="auto"`:
    - Keeps `"top"` when no face occupies the top 45% of `canvas_h`.
    - When a face sits in the top 45%, selects `"upper_band"` (`y` ~280-440 at 1920 height, scaled
      proportionally) if clear of faces, else `"bottom"` (`64%-88%` of `canvas_h`), or whichever clear
      band minimizes vertical face overlap.
    - Explicit `"top"`, `"bottom"`, and `"upper_band"` requests are honoured while still reporting
      `face_in_top_45` and `clear_of_faces`.
    """
    h = max(1, int(canvas_h))
    scale = h / 1920.0
    req = str(requested or "auto").strip().lower()
    if req not in ("auto", "top", "bottom", "upper_band"):
        req = "auto"

    faces = [b for b in (_box_xywh(fb) for fb in (face_boxes or ())) if b[2] > 0.0 and b[3] > 0.0]
    bands: dict[str, tuple[int, int, int, int]] = {
        "top": (round(h * 0.13), round(h * 0.42), round(190 * scale), round(64 * scale)),
        "upper_band": (round(280 * scale), round(440 * scale), round(84 * scale), round(20 * scale)),
        "bottom": (round(h * 0.64), round(h * 0.88), round(132 * scale), round(36 * scale)),
    }

    def _band_overlap_px(y0: int, y1: int) -> float:
        return sum(max(0.0, min(float(y1), fy + fh) - max(float(y0), fy)) for _, fy, _, fh in faces)

    face_in_top_45 = any(fy < h * 0.45 for _, fy, _, _ in faces)

    if req in ("top", "bottom", "upper_band"):
        chosen = req
        reason = f"explicitly requested placement `{req}`"
    elif not face_in_top_45:
        chosen = "top"
        reason = "top 45% of closing frame is clear of detected faces"
    else:
        ub_ov = _band_overlap_px(bands["upper_band"][0], bands["upper_band"][1])
        bot_ov = _band_overlap_px(bands["bottom"][0], bands["bottom"][1])
        if ub_ov <= 0.0:
            chosen = "upper_band"
            reason = "face occupies top 45%; upper_band sits cleanly above detected face(s)"
        elif bot_ov <= 0.0:
            chosen = "bottom"
            reason = "face overlaps upper_band; shifted minimal overlay stack to clear bottom band"
        elif ub_ov < bot_ov:
            chosen = "upper_band"
            reason = "face spans upper frame; upper_band minimizes overlap"
        else:
            chosen = "bottom"
            reason = "face spans upper frame; bottom band minimizes overlap"

    y_top, y_bottom, logo_px, gap_px = bands[chosen]
    clear_of_faces = _band_overlap_px(y_top, y_bottom) <= 0.0
    return {
        "requested": req,
        "placement": chosen,
        "y_top": y_top,
        "y_bottom": y_bottom,
        "y_range": [y_top, y_bottom],
        "logo_px": max(24, logo_px),
        "gap_px": max(8, gap_px),
        "compact": chosen != "top",
        "face_in_top_45": face_in_top_45,
        "clear_of_faces": clear_of_faces,
        "reason": reason,
    }


def solve_card_framing(
    eye_ys: list[float],
    *,
    source_size: tuple[int, int],
    card_rect: tuple[float, float, float, float],
    canvas_h: int,
    radius: float = 0.0,
    eye_band: tuple[float, float] = (0.28, 0.37),
    punch: float = 1.0,
    max_zoom: float = 4.0,
) -> dict:
    """Solve `(zoom, offset_px)` for a rounded footage `card` so sampled eye y-coordinates stay inside `eye_band`.

    - `eye_ys`: per-frame eye y values in source pixels (`> 1.0`) or normalized source ratios (`<= 1.0`).
    - `source_size`: `(src_w, src_h)` of the footage clip.
    - `card_rect`: `[x, y, w, h]` of the card on the target canvas.
    - `punch`: minimum relative zoom multiplier `>= 1.0` (e.g. `1.15` for alternating jump-cut punch-ins).

    Returns `{framing, cover_scale, effective_scale, zoom, offset_px, min_eye_ratio, max_eye_ratio, outside_frames, ok}`
    where `framing` can be dropped directly into `edit.visuals[i]["framing"]`.
    """
    src_w, src_h = int(source_size[0]), int(source_size[1])
    if src_w <= 0 or src_h <= 0:
        raise ValueError(f"source_size must be positive, got {source_size}")
    rx, ry, rw, rh = (float(v) for v in card_rect)
    if rw <= 0.0 or rh <= 0.0 or int(canvas_h) <= 0:
        raise ValueError(f"card_rect width/height and canvas_h must be positive, got {card_rect}, {canvas_h}")
    band_lo, band_hi = float(eye_band[0]), float(eye_band[1])
    if band_lo >= band_hi:
        raise ValueError(f"eye_band lower ({band_lo}) must be < upper ({band_hi})")

    ch = float(canvas_h)
    cover = max(rw / src_w, rh / src_h)
    min_zoom = max(1.0, float(punch))
    cap_zoom = max(min_zoom, float(max_zoom))
    card_cy = ry + rh / 2.0
    rad = max(0.0, float(radius))

    if not eye_ys:
        eff_scale = cover * min_zoom
        return {
            "framing": {
                "shape": "card",
                "rect": [round(rx, 2), round(ry, 2), round(rw, 2), round(rh, 2)],
                "radius": round(rad, 2),
                "zoom": round(min_zoom, 4),
                "offset_px": 0.0,
            },
            "cover_scale": round(cover, 4),
            "effective_scale": round(eff_scale, 4),
            "zoom": round(min_zoom, 4),
            "offset_px": 0.0,
            "min_eye_ratio": None,
            "max_eye_ratio": None,
            "outside_frames": 0,
            "ok": False,
        }

    sy_vals = [float(v) * src_h if 0.0 <= float(v) <= 1.0 else float(v) for v in eye_ys]
    sy_min, sy_max = min(sy_vals), max(sy_vals)
    sy_med = float(np.median(sy_vals))
    target_lo = band_lo * ch
    target_hi = band_hi * ch
    target_mid = 0.5 * (target_lo + target_hi)

    # Minimum effective scale needed so vertical pan slack keeps every eye inside [target_lo, target_hi]
    req_scale = cover * min_zoom
    # Eyes too low -> need upward pan (-slack): canvas_y(sy_max) = ry + rh - (src_h - sy_max) * eff_scale <= target_hi
    if src_h - sy_max > 1e-6 and (ry + rh) > target_hi:
        need_up = ((ry + rh) - target_hi) / (src_h - sy_max)
        if need_up > req_scale:
            req_scale = need_up * 1.005  # tiny headroom against rounding
    # Eyes too high -> need downward pan (+slack): canvas_y(sy_min) = ry + sy_min * eff_scale >= target_lo
    if sy_min > 1e-6 and target_lo > ry:
        need_down = (target_lo - ry) / sy_min
        if need_down > req_scale:
            req_scale = need_down * 1.005

    zoom = max(min_zoom, min(cap_zoom, req_scale / cover))
    eff_scale = cover * zoom
    slack = max(0.0, (src_h * eff_scale - rh) / 2.0)

    y_min_0 = card_cy + (sy_min - src_h / 2.0) * eff_scale
    y_max_0 = card_cy + (sy_max - src_h / 2.0) * eff_scale
    y_med_0 = card_cy + (sy_med - src_h / 2.0) * eff_scale

    lo_off = max(-slack, target_lo - y_min_0)
    hi_off = min(slack, target_hi - y_max_0)
    if lo_off <= hi_off:
        desired = target_mid - y_med_0
        offset_px = max(lo_off, min(hi_off, desired))
    else:
        # Head motion exceeds band or zoom cap: prioritize anchoring highest head at top of safe band
        offset_px = max(-slack, min(slack, target_lo - y_min_0))

    offset_px = round(max(-slack, min(slack, offset_px)), 2)
    out_ratios = [(card_cy + offset_px + (sy - src_h / 2.0) * eff_scale) / ch for sy in sy_vals]
    eps = 1e-4
    outside = sum(1 for r in out_ratios if r < band_lo - eps or r > band_hi + eps)

    return {
        "framing": {
            "shape": "card",
            "rect": [int(rx) if rx.is_integer() else round(rx, 2),
                     int(ry) if ry.is_integer() else round(ry, 2),
                     int(rw) if rw.is_integer() else round(rw, 2),
                     int(rh) if rh.is_integer() else round(rh, 2)],
            "radius": int(rad) if rad.is_integer() else round(rad, 2),
            "zoom": round(zoom, 4),
            "offset_px": offset_px,
        },
        "cover_scale": round(cover, 4),
        "effective_scale": round(eff_scale, 4),
        "zoom": round(zoom, 4),
        "offset_px": offset_px,
        "min_eye_ratio": round(min(out_ratios), 4),
        "max_eye_ratio": round(max(out_ratios), 4),
        "outside_frames": outside,
        "ok": outside == 0,
    }


def _caption_word_starts(cap: dict, cap_text: str) -> list[float] | None:
    """Extract per-word Scribe start timestamps aligned 1-to-1 with `cap_text.split()`, or `None`."""
    tokens = cap_text.split()
    raw_words = cap.get("words") or ()
    if not tokens or not isinstance(raw_words, list) or len(raw_words) != len(tokens):
        return None
    starts: list[float] = []
    for w in raw_words:
        if not isinstance(w, dict) or w.get("start") is None:
            return None
        try:
            starts.append(round(float(w["start"]), 4))
        except (TypeError, ValueError):
            return None
    # Verify monotonic order and meaningful spread (otherwise fall back to stagger)
    if any(b < a - 0.01 for a, b in zip(starts, starts[1:])):
        return None
    return starts


_TOP_PLACEMENTS = frozenset({"upper", "top", "top-center", "top-safe", "upper-safe"})
_BOTTOM_PLACEMENTS = frozenset({"bottom", "bottom-center", "bottom-safe", "lower-safe"})
_CENTER_PLACEMENTS = frozenset({"center", "middle"})


def _load_kit_font_records() -> list[dict]:
    """Read every font record on `kit/fonts/` with normalized style and weight metadata."""
    shelf = kit_fonts_dir()
    defaults = [
        {"slug": "inter-variable", "file": "inter-variable.ttf", "family": "Inter", "style": "normal", "weight": [100, 900]},
        {"slug": "baskervville-italic", "file": "baskervville-italic.ttf", "family": "Baskervville", "style": "italic", "weight": [400, 700]},
        {"slug": "cormorant-garamond-italic", "file": "cormorant-garamond-italic.ttf", "family": "Cormorant Garamond", "style": "italic", "weight": [300, 700]},
    ]
    records: list[dict] = []
    seen_files: set[str] = set()
    if shelf.is_dir():
        import yaml as _yaml
        for yml in sorted(shelf.glob("*.yaml")):
            try:
                rec = _yaml.safe_load(yml.read_text(encoding="utf-8")) or {}
            except Exception:
                continue
            fname = str(rec.get("file") or "")
            fam = str(rec.get("family") or "")
            if not fname or not fam or fname in seen_files:
                continue
            seen_files.add(fname)
            styles = rec.get("styles") or [{"style": "normal", "weight": [100, 900]}]
            st = styles[0] if isinstance(styles, list) and styles else {"style": "normal", "weight": [100, 900]}
            fstyle = str(st.get("style") or "normal")
            w_rng = st.get("weight") if isinstance(st.get("weight"), list) and len(st.get("weight")) == 2 else [100, 900]
            records.append({
                "slug": yml.stem,
                "file": fname,
                "family": fam,
                "style": fstyle,
                "weight": [int(w_rng[0]), int(w_rng[1])],
            })
    for d in defaults:
        if d["file"] not in seen_files and (not shelf.is_dir() or (shelf / d["file"]).is_file()):
            records.append(d)
            seen_files.add(d["file"])
    return records


def _needed_kit_fonts(timeline: dict, *, all_text: str | None = None) -> list[dict]:
    """Return ONLY the kit font records actually referenced by `timeline` (never shipping unused faces)."""
    records = _load_kit_font_records()
    if not records:
        return []
    by_file = {r["file"].lower(): r for r in records}
    by_slug = {r["slug"].lower(): r for r in records}
    by_family: dict[str, list[dict]] = {}
    for r in records:
        by_family.setdefault(r["family"].lower(), []).append(r)

    chosen: dict[str, dict] = {}

    def _add_rec(rec: dict | None) -> None:
        if rec is not None:
            chosen[rec["file"]] = rec

    def _add_by_ref(val: object, *, want_style: str | None = None) -> None:
        if isinstance(val, dict):
            if val.get("file"):
                _add_rec(by_file.get(Path(str(val["file"])).name.lower()))
            if val.get("slug") or val.get("font"):
                key = str(val.get("slug") or val.get("font")).strip().lower()
                _add_rec(by_slug.get(key))
            if val.get("family"):
                fam = str(val["family"]).strip().lower()
                cands = by_family.get(fam) or []
                st = str(val.get("style") or want_style or "").strip().lower()
                matched = [c for c in cands if c["style"].lower() == st] if st else cands
                for c in (matched or cands):
                    _add_rec(c)
        elif isinstance(val, str) and val.strip():
            s = val.strip().lower()
            if s in by_file:
                _add_rec(by_file[s])
            elif s in by_slug:
                _add_rec(by_slug[s])
            elif s in by_family:
                for c in by_family[s]:
                    _add_rec(c)

    # 1. Base carry font (`Inter`) used on `html, body` and `--carry`
    _add_by_ref("inter-variable.ttf")

    # 2. Explicitly resolved timeline fonts (`display`, `carry`, etc.)
    fonts_map = timeline.get("fonts")
    if isinstance(fonts_map, dict):
        for slot_val in fonts_map.values():
            _add_by_ref(slot_val)

    # 3. Beat-level explicit `font` overrides, widgets, behind-subject default (`Oswald`), and kinetic/depth end cards
    beats_list = _timeline_beats(timeline)
    caps_list = _timeline_captions(timeline)
    active_end = _timeline_end_card(timeline) or {}
    end_mode_name = str(active_end.get("mode") or "").strip().lower()
    if active_end.get("enabled") and end_mode_name in ("kinetic_poster_close", "depth_reveal_close"):
        _add_by_ref("Oswald")
    for beat in beats_list:
        if beat.get("font"):
            _add_by_ref(beat["font"])
        if str(beat.get("placement") or "").strip().lower() in ("behind-subject", "behind-head"):
            _add_by_ref(beat.get("font") or "Oswald")

    # 4. Italic emphasis serif (`Baskervville` for Latin, `Cormorant Garamond` for Cyrillic) ONLY when used
    if all_text is None:
        all_text = " ".join(
            [str(c.get("text") or "") for c in caps_list]
            + [str((b.get("vars") or b).get("text") or (b.get("vars") or b).get("headline") or "") for b in beats_list]
            + [str(active_end.get("headline") or "")]
        )
    has_em = (
        "*" in all_text
        or any(
            any(isinstance(w, dict) and (w.get("stress") or w.get("emphasis") or w.get("emph")) for w in (c.get("words") or ()))
            for c in caps_list
        )
    )
    display_rec = (fonts_map.get("display") if isinstance(fonts_map, dict) else None) or {}
    display_is_italic = isinstance(display_rec, dict) and str(display_rec.get("style") or "").lower() == "italic"
    if has_em and not display_is_italic:
        if _has_cyrillic(all_text):
            _add_by_ref("cormorant-garamond-italic.ttf")
        else:
            _add_by_ref("baskervville-italic.ttf")

    # 5. Scan custom raw HTML / external scene HTML files / widget templates for any direct shelf font references
    extra_blobs: list[str] = []
    if isinstance(timeline.get("html"), str) and timeline["html"]:
        extra_blobs.append(timeline["html"])
    for beat in beats_list:
        if beat.get("scene"):
            scene_abs = _resolve_media_path(beat["scene"], timeline)
            if scene_abs and Path(scene_abs).is_file():
                try:
                    extra_blobs.append(Path(scene_abs).read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    pass
        if beat.get("widget"):
            w_slug = str(beat["widget"]).strip()
            w_html = kit_video_widgets_dir() / f"{w_slug}.html"
            if w_html.is_file():
                try:
                    extra_blobs.append(w_html.read_text(encoding="utf-8", errors="ignore"))
                except OSError:
                    pass
    if extra_blobs:
        blob_low = "\n".join(extra_blobs).lower()
        for r in records:
            if r["file"].lower() in blob_low or r["family"].lower() in blob_low:
                _add_rec(r)

    return [r for r in records if r["file"] in chosen]


def _kit_font_faces_css(records: list[dict] | None = None) -> str:
    """Generate offline `@font-face` rules for the active kit font records."""
    items = _load_kit_font_records() if records is None else records
    rules: list[str] = []
    for rec in items:
        fname = rec["file"]
        fam = rec["family"]
        fstyle = rec.get("style") or "normal"
        w_rng = rec.get("weight") or [100, 900]
        fmt = "opentype" if fname.lower().endswith(".otf") else "truetype"
        rules.append(
            f'      @font-face {{ font-family: "{fam}"; src: url("fonts/{fname}") format("{fmt}"); '
            f'font-style: {fstyle}; font-weight: {int(w_rng[0])} {int(w_rng[1])}; font-display: block; }}'
        )
    return "\n".join(rules)


def _resolve_grade(timeline: dict) -> dict | None:
    """Resolve optional lightweight tonal `grade` (strictly zero grain/noise)."""
    raw = timeline.get("grade")
    if not isinstance(raw, dict):
        return None
    return {
        "contrast": max(0.5, min(2.0, float(raw.get("contrast", 1.0)))),
        "saturation": max(0.0, min(2.0, float(raw.get("saturation", 1.0)))),
        "warmth": max(-1.0, min(1.0, float(raw.get("warmth", 0.0)))),
        "vignette": max(0.0, min(100.0, float(raw.get("vignette", 20.0)))),
    }


def _caption_text_and_ranges(cap: dict) -> tuple[str, list[tuple[int, int]]]:
    """Extract caption display text and stressed character ranges (honoring stress/emphasis/emph/role)."""
    words = [
        (
            str(x.get("text", x.get("word", ""))),
            bool(x.get("stress") or x.get("emphasis") or x.get("emph") or x.get("role")),
        )
        if isinstance(x, dict)
        else (str(x), False)
        for x in cap.get("words") or ()
    ]
    cap_text = str(cap["text"]) if "text" in cap else " ".join(word for word, _ in words)
    hi_ranges: list[tuple[int, int]] = []
    cursor = 0
    for word, stressed in words:
        at = cap_text.find(word, cursor) if word else -1
        if at >= 0:
            if stressed:
                hi_ranges.append((at, at + len(word)))
            cursor = at + len(word)
    return cap_text, hi_ranges


def _caption_motion(cap: dict, ground: str) -> str:
    """How a caption's words move: the caption's own `motion`, else `editorial` for words with no box and
    `kinetic` for boxed or outlined words. `calm` keeps one plain fade."""
    asked = str(cap.get("motion") or "").strip().lower()
    return asked if asked in CAPTION_MOTIONS else ("editorial" if ground == "none" else "kinetic")


def _word_index(text: str, at: int) -> int:
    """The 1-based index of the word holding character `at`, counted as a text animator counts words."""
    return len(text[:at].split()) + (1 if at == 0 or text[at - 1].isspace() else 0)


def _light(colour: str) -> bool:
    """Whether a hex colour is light enough to set words in over footage."""
    c = colour.lstrip("#")
    return len(c) == 6 and sum(int(c[i:i + 2], 16) for i in (0, 2, 4)) > 600


def _chip_spans(text: str, ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The stressed ranges as chips: ranges with only spaces between them share one chip, so that two
    stressed words side by side ("Cold Brew") stand on one chip and never on two that touch."""
    spans: list[tuple[int, int]] = []
    for a, b in ranges:
        if spans and not text[spans[-1][1]:a].strip():
            spans[-1] = (spans[-1][0], b)
        else:
            spans.append((a, b))
    return spans


def _render_caption_html(cap_text: str, hi_ranges: list[tuple[int, int]], stress: str) -> str:
    """Render escaped caption HTML honoring `stress` mode (`chip` | `accent` | `joined-box` | `none`)."""
    if stress == "joined-box":
        # Each word stays selectable/measurable for multi-line joined-box pill geometry
        return html.escape(cap_text)
    if stress == "none" or not hi_ranges:
        return html.escape(cap_text)
    cls = "cap-stress-chip" if stress == "chip" else "cap-stress-accent"
    out: list[str] = []
    pos = 0
    for a, b in _chip_spans(cap_text, hi_ranges) if stress == "chip" else hi_ranges:
        if a > pos:
            out.append(html.escape(cap_text[pos:a]))
        out.append(f'<span class="{cls}">{html.escape(cap_text[a:b])}</span>')
        pos = b
    if pos < len(cap_text):
        out.append(html.escape(cap_text[pos:]))
    return "".join(out)


def _render_joins(timeline: dict) -> tuple[str, str]:
    """The markup and the CSS of the film's joins (`tracks.joins`), each drawn by its own file in
    `kit/video/joins/`. A number of its settings becomes a CSS variable, a word a `data-` attribute."""
    rows = (timeline.get("tracks") or {}).get("joins") or timeline.get("joins") or []
    width, height, fps = _canvas_dims(timeline)
    css: dict[str, str] = {}
    out = []
    for n, join in enumerate(rows):
        kind = str(join["kind"])
        raw = (kit_dir() / "video" / "joins" / f"{kind}.html").read_text(encoding="utf-8")
        css[kind] = "\n".join(part.strip() for part in re.findall(r"<style[^>]*>(.*?)</style>", raw, flags=re.S | re.I))
        look, words = [], []
        for key, value in (join.get("settings") or {}).items():
            name = re.sub(r"[^a-z0-9]+", "-", str(key).lower())
            if isinstance(value, str):
                words.append(f' data-{name}="{html.escape(value)}"')
            else:
                numbers = {f"--{name}-{i}": v for i, v in enumerate(value)} if isinstance(value, list) else {f"--{name}": value}
                look += [f"{var}:{float(v):g}" for var, v in numbers.items()]
        rim = "var(--paper)" if join["color"] == "accent" else "var(--accent)"
        look += [f"--c:var(--{join['color']})", f"--rim-c:{rim}", f"--short:{min(width, height)}px", f"--wide:{width}px", f"--high:{height}px"]
        # The frame is covered for a whole frame on each side of the cut, however the cut falls between two frames.
        out.append(f'    <div id="oc-join-{n}" class="oc-join" data-t0="{float(join["start"]):.4f}" data-t1="{float(join["end"]):.4f}" '
                   f'data-at="{float(join["at"]):.4f}" data-lid="{1 / fps:.4f}"{"".join(words)} style="{";".join(look)}">'
                   f'{re.sub(r"<style[^>]*>.*?</style>", "", raw, flags=re.S | re.I).strip()}</div>')
    return "\n".join(out), "\n".join(css.values())


_JOIN_CSS = """
      .oc-join { position: absolute; inset: 0; z-index: 6; overflow: hidden; pointer-events: none; --in: 0; --out: 0; --after: 0; }
"""
_JOIN_SCRIPT = """document.querySelectorAll(".oc-join").forEach((el) => {
          const [t0, t1, at, lid] = [el.dataset.t0, el.dataset.t1, el.dataset.at, el.dataset.lid].map(Number);
          OpenClipsTimeline.set(el, { opacity: 0, "--in": 0, "--out": 0, "--after": 0 });
          tl.set(el, { opacity: 1 }, t0);
          tl.fromTo(el, { "--in": 0 }, { "--in": 1, duration: Math.max(.05, at - lid - t0), ease: "power1.in", immediateRender: false }, t0);
          tl.set(el, { "--after": 1 }, at);
          tl.fromTo(el, { "--out": 0 }, { "--out": 1, duration: Math.max(.05, t1 - at - lid), ease: "power1.out", immediateRender: false }, at + lid);
          tl.set(el, { opacity: 0 }, t1);
        });
        """


def _render_video_widget(slug: str, widget_vars: dict, *, t0: float, t1: float,
                         large_symbol: bool = False) -> tuple[str, str]:
    """Load `kit/video/widgets/<slug>.html` and render escaped semantic HTML + extracted scoped CSS."""
    wpath = kit_video_widgets_dir() / f"{slug}.html"
    if not wpath.is_file():
        return "", ""
    raw_doc = wpath.read_text(encoding="utf-8")
    css_parts = re.findall(r"<style[^>]*>(.*?)</style>", raw_doc, flags=re.S | re.I)
    css = "\n".join(part.strip() for part in css_parts if part.strip())
    tpl = re.sub(r"<style[^>]*>.*?</style>", "", raw_doc, flags=re.S | re.I).strip()

    v = widget_vars if isinstance(widget_vars, dict) else {}
    span = max(0.2, float(t1) - float(t0))

    def _item_at(entry: dict, idx: int, total: int) -> float:
        if isinstance(entry.get("at"), (int, float)):
            return round(max(float(t0), min(float(t1), float(entry["at"]))), 4)
        step = min(0.32, span / max(1, total + 1))
        return round(float(t0) + 0.08 + idx * step, 4)

    subs: dict[str, str] = {}
    if slug == "ranking-board":
        preset = html.escape(str(v.get("preset") or "top3"))
        title = html.escape(str(v.get("title") or ""))
        sub = html.escape(str(v.get("subtitle") or ""))
        hdr = ""
        if title or sub:
            hdr = (
                f'<div class="w-rb-head">'
                f'{f"<div class=w-rb-sub>{sub}</div>" if sub else ""}'
                f'{f"<h2 class=w-rb-title>{title}</h2>" if title else ""}'
                f'</div>'
            )
        rows = [it for it in (v.get("items") or ()) if isinstance(it, dict)]
        row_html: list[str] = []
        for i, it in enumerate(rows[:6]):
            rank_lbl = html.escape(str(it.get("tier") or it.get("rank") or (i + 1)))
            lbl = html.escape(str(it.get("label") or it.get("title") or it.get("text") or ""))
            meta = html.escape(str(it.get("sub") or it.get("meta") or ""))
            badge = html.escape(str(it.get("badge") or ""))
            at = _item_at(it, i, len(rows))
            row_html.append(
                f'<div class="w-rb-row" data-reveal-at="{at:.4f}">'
                f'<span class="w-rb-rank">{rank_lbl}</span>'
                f'<div class="w-rb-copy"><div class="w-rb-label">{lbl}</div>'
                f'{f"<div class=w-rb-meta>{meta}</div>" if meta else ""}</div>'
                f'{f"<span class=w-rb-badge>{badge}</span>" if badge else ""}'
                f'</div>'
            )
        subs = {"preset": preset, "header_html": hdr, "items_html": "".join(row_html)}
    elif slug == "comment-sticker":
        author = str(v.get("author") or "Viewer").strip()
        av = str(v.get("avatar_text") or (author.lstrip("@")[:2].upper() if author else "V"))
        meta = html.escape(str(v.get("meta") or ""))
        badge = html.escape(str(v.get("badge") or ""))
        subs = {
            "avatar_text": html.escape(av),
            "author": html.escape(author),
            "meta_html": f'<span class="w-cs-meta">{meta}</span>' if meta else "",
            "badge_html": f'<span class="w-cs-badge">{badge}</span>' if badge else "",
            "comment": html.escape(str(v.get("comment") or "")),
        }
    elif slug == "depth-card-stack":
        title = html.escape(str(v.get("title") or ""))
        cards = [c for c in (v.get("cards") or ()) if isinstance(c, dict)]
        cards_html: list[str] = []
        for i, c in enumerate(cards[:5]):
            kicker = html.escape(str(c.get("kicker") or ""))
            head = html.escape(str(c.get("headline") or c.get("title") or ""))
            body = html.escape(str(c.get("body") or ""))
            stat = html.escape(str(c.get("stat") or ""))
            at = _item_at(c, i, len(cards))
            solo_at = at if isinstance(c.get("at"), (int, float)) else t0 + (t1 - t0) * i / min(5, len(cards))
            cards_html.append(
                f'<div class="w-dcs-card" data-reveal-at="{at:.4f}" data-card-index="{i}" data-solo-at="{solo_at:.4f}">'
                f'<div class="w-dcs-copy">'
                f'{f"<div class=w-dcs-kicker>{kicker}</div>" if kicker else ""}'
                f'<div class="w-dcs-headline">{head}</div>'
                f'{f"<div class=w-dcs-body>{body}</div>" if body else ""}'
                f'</div>'
                f'{f"<div class=w-dcs-stat>{stat}</div>" if stat else ""}'
                f'</div>'
            )
        subs = {
            "title_html": f'<h2 class="w-dcs-title">{title}</h2>' if title else "",
            "cards_html": "".join(cards_html),
        }
    elif slug == "emoji-reveal":
        title = html.escape(str(v.get("title") or ""))
        items = [it for it in (v.get("items") or ()) if isinstance(it, dict)]
        tiles_html: list[str] = []
        for i, it in enumerate(items[:6]):
            sym = html.escape(str(it.get("symbol") or "★"))
            ph = html.escape(str(it.get("placeholder") or "?"))
            lbl = html.escape(str(it.get("label") or ""))
            flash_cls = " has-flash" if it.get("flash") else ""
            at = _item_at(it, i, len(items))
            tiles_html.append(
                f'<div class="w-er-tile{flash_cls}" data-reveal-at="{at:.4f}">'
                f'<div class="w-er-slot"><span class="w-er-placeholder">{ph}</span>'
                f'<span class="w-er-symbol">{sym}</span></div>'
                f'{f"<div class=w-er-label>{lbl}</div>" if lbl else ""}'
                f'</div>'
            )
        subs = {
            "title_html": f'<h2 class="w-er-title">{title}</h2>' if title else "",
            "items_html": "".join(tiles_html),
        }
    elif slug == "stacked-hook-box":
        raw_lines = v.get("lines")
        if isinstance(raw_lines, str):
            line_items = [ln.strip() for ln in raw_lines.splitlines() if ln.strip()]
        elif isinstance(raw_lines, (list, tuple)):
            line_items = [str(ln).strip() for ln in raw_lines if str(ln).strip()]
        else:
            line_items = []
        top_pct = max(6.0, min(78.0, float(v.get("top_pct", 20.1))))
        size_vmin = max(2.8, min(24.0 if large_symbol else 11.0, float(v.get("size_vmin", 6.1))))
        align = str(v.get("align") or "center").strip().lower()
        align_cls = "align-left" if align == "left" else "align-center"
        lines_html = "".join(
            f'<span class="w-shb-line">{html.escape(ln)}</span>'
            for ln in line_items[:3]
        )
        subs = {
            "top_pct": f"{top_pct:.2f}",
            "size_vmin": f"{size_vmin:.2f}",
            "align_cls": align_cls,
            "lines_html": lines_html,
        }
    elif slug == "kinetic-type-swap":
        kicker = html.escape(str(v.get("kicker") or ""))
        prefix = html.escape(str(v.get("prefix") or ""))
        suffix = html.escape(str(v.get("suffix") or ""))
        spotlight = v.get("mode") == "spotlight"
        raw_words = v.get("words") or ()
        words_html: list[str] = []
        for i, entry in enumerate(raw_words[:8]):
            if isinstance(entry, dict):
                txt = html.escape(str(entry.get("text") or entry.get("label") or ""))
                hl_cls = " is-accent" if entry.get("highlight") else ""
                at = _item_at(entry, i, len(raw_words))
            else:
                txt = html.escape(str(entry))
                hl_cls = " is-accent" if i == len(raw_words) - 1 else ""
                at = _item_at({}, i, len(raw_words))
            if spotlight and not (isinstance(entry, dict) and "at" in entry):
                at = t0 + span * i / min(len(raw_words), 8)
            if txt:
                words_html.append(f'<span class="w-kts-word{hl_cls}" data-reveal-at="{at:.4f}">{txt}</span>')
        subs = {
            "mode_class": " is-spotlight" if spotlight else "",
            "progress_html": ('<div class="w-kts-progress">' + '<i></i>' * len(words_html) + '</div>') if spotlight else "",
            "kicker_html": f'<div class="w-kts-kicker">{kicker}</div>' if kicker else "",
            "prefix_html": f'<div class="w-kts-prefix">{prefix}</div>' if prefix else "",
            "words_html": "".join(words_html),
            "suffix_html": f'<div class="w-kts-suffix">{suffix}</div>' if suffix else "",
        }
    elif slug == "product-stage":
        shape = v.get("silhouette")
        entries = v["words"] if isinstance(v.get("words"), list) else []
        captions: list[tuple[float, str]] = []
        for i, entry in enumerate(entries):
            item = entry if isinstance(entry, dict) else {"text": entry}
            txt = str(item.get("text") or "").strip()
            if not txt:
                continue
            at = _item_at(item, i, len(entries)) if "at" in item else t0 + (t1 - t0) * i / len(entries)
            captions.append((at, html.escape(txt)))
        captions.sort(key=lambda pair: pair[0])
        subs = {
            "silhouette": shape if shape in ("bottle", "box") else "can",
            "label": html.escape(str(v.get("label") or "").strip()),
            "kicker": html.escape(str(v.get("kicker") or "").strip()),
            "words_html": "".join(
                f'<div class="wps-word" dir="auto" data-reveal-at="{at:.4f}">{txt}</div>'
                for at, txt in captions
            ),
        }
    elif slug == "bar-chart-race":
        title = html.escape(str(v.get("title") or ""))
        sub = html.escape(str(v.get("subtitle") or ""))
        hdr = ""
        if title or sub:
            hdr = (
                f'<div class="w-bcr-head">'
                f'{f"<div class=w-bcr-sub>{sub}</div>" if sub else ""}'
                f'{f"<h2 class=w-bcr-title>{title}</h2>" if title else ""}'
                f'</div>'
            )
        bars = [b for b in (v.get("bars") or ()) if isinstance(b, dict)]
        max_val = max((float(b.get("value") or 0.0) for b in bars), default=1.0) or 1.0
        bars_html: list[str] = []
        for i, b in enumerate(bars[:6]):
            lbl = html.escape(str(b.get("label") or ""))
            val = float(b.get("value") or 0.0)
            pct = float(b.get("pct")) if b.get("pct") is not None else (val / max_val) * 100.0
            pct = max(4.0, min(100.0, pct))
            disp = html.escape(str(b.get("display") or (int(val) if val.is_integer() else round(val, 2))))
            hl_cls = " is-accent" if (b.get("highlight") or i == 0) else ""
            at = _item_at(b, i, len(bars))
            bars_html.append(
                f'<div class="w-bcr-row{hl_cls}" data-reveal-at="{at:.4f}">'
                f'<div class="w-bcr-meta"><span class="w-bcr-label">{lbl}</span>'
                f'<span class="w-bcr-val">{disp}</span></div>'
                f'<div class="w-bcr-track"><div class="w-bcr-fill" style="width:{pct:.1f}%" data-reveal-at="{at:.4f}"></div></div>'
                f'</div>'
            )
        subs = {"header_html": hdr, "bars_html": "".join(bars_html)}
    elif slug == "ai-chat-exchange":
        title = html.escape(str(v.get("title") or "Session"))
        model_lbl = html.escape(str(v.get("model_label") or ""))
        hdr = (
            f'<div class="w-ace-bar"><span class="w-ace-title">{title}</span>'
            f'{f"<span class=w-ace-pill>{model_lbl}</span>" if model_lbl else ""}</div>'
        )
        msgs = [m for m in (v.get("messages") or ()) if isinstance(m, dict)]
        msgs_html: list[str] = []
        for i, m in enumerate(msgs[:6]):
            role = "user" if str(m.get("role") or "user").strip().lower() == "user" else "assistant"
            txt = html.escape(str(m.get("text") or ""))
            at = _item_at(m, i, len(msgs))
            msgs_html.append(f'<div class="w-ace-msg role-{role}" data-reveal-at="{at:.4f}">{txt}</div>')
        subs = {"header_html": hdr, "messages_html": "".join(msgs_html)}
    elif slug == "glass-title":
        kicker = html.escape(str(v.get("kicker") or ""))
        badge = html.escape(str(v.get("badge") or ""))
        top_html = ""
        if kicker or badge:
            top_html = (
                f'<div class="w-gt-top">'
                f'{f"<span class=w-gt-kicker>{kicker}</span>" if kicker else "<span></span>"}'
                f'{f"<span class=w-gt-badge>{badge}</span>" if badge else ""}'
                f'</div>'
            )
        sub = html.escape(str(v.get("subline") or ""))
        subs = {
            "top_html": top_html,
            "headline": html.escape(str(v.get("headline") or "")),
            "subline_html": f'<p class="w-gt-subline">{sub}</p>' if sub else "",
        }
    elif slug == "stat-counter-roll":
        kicker = html.escape(str(v.get("kicker") or ""))
        unit = html.escape(str(v.get("unit") or ""))
        delta = html.escape(str(v.get("delta") or ""))
        cap = html.escape(str(v.get("caption") or ""))
        subs = {
            "kicker_html": f'<div class="w-scr-kicker">{kicker}</div>' if kicker else "",
            "value": html.escape(str(v.get("value") or "")),
            "unit_html": f'<span class="w-scr-unit">{unit}</span>' if unit else "",
            "delta_html": f'<div class="w-scr-delta">{delta}</div>' if delta else "",
            "caption_html": f'<p class="w-scr-caption">{cap}</p>' if cap else "",
        }
    elif slug == "code-diff-highlight":
        fname = html.escape(str(v.get("filename") or ""))
        title = html.escape(str(v.get("title") or ""))
        hdr = ""
        if fname or title:
            hdr = (
                f'<div class="w-cdh-head">'
                f'<span class="w-cdh-file">{fname or title}</span>'
                f'{f"<span class=w-cdh-tag>{title}</span>" if (fname and title) else ""}'
                f'</div>'
            )
        lines = [ln for ln in (v.get("lines") or ()) if isinstance(ln, dict)]
        lines_html: list[str] = []
        for i, ln in enumerate(lines[:8]):
            kind = str(ln.get("kind") or "context").strip().lower()
            if kind not in ("context", "del", "add"):
                kind = "context"
            sign = "+" if kind == "add" else ("-" if kind == "del" else " ")
            txt = html.escape(str(ln.get("text") or ""))
            at = _item_at(ln, i, len(lines))
            lines_html.append(
                f'<div class="w-cdh-line kind-{kind}" data-reveal-at="{at:.4f}">'
                f'<span class="w-cdh-sign">{sign}</span><span>{txt}</span></div>'
            )
        subs = {"header_html": hdr, "lines_html": "".join(lines_html)}
    elif slug == "split-before-after":
        title = html.escape(str(v.get("title") or ""))
        b_note = html.escape(str(v.get("before_note") or ""))
        a_note = html.escape(str(v.get("after_note") or ""))
        verdict = html.escape(str(v.get("verdict_badge") or ""))
        after_at = round(float(t0) + min(0.55, span * 0.35), 4)
        subs = {
            "title_html": f'<h2 class="w-sba-title">{title}</h2>' if title else "",
            "before_label": html.escape(str(v.get("before_label") or "Before")),
            "before_value": html.escape(str(v.get("before_value") or "")),
            "before_note_html": f'<div class="w-sba-note">{b_note}</div>' if b_note else "",
            "after_label": html.escape(str(v.get("after_label") or "After")),
            "after_value": html.escape(str(v.get("after_value") or "")),
            "after_note_html": f'<div class="w-sba-note">{a_note}</div>' if a_note else "",
            "after_at": f"{after_at:.4f}",
            "verdict_html": f'<div class="w-sba-verdict">{verdict}</div>' if verdict else "",
        }
    elif slug == "floating-notification-stack":
        title = html.escape(str(v.get("title") or ""))
        items = [it for it in (v.get("items") or ()) if isinstance(it, dict)]
        cards_html: list[str] = []
        for i, it in enumerate(items[:5]):
            app = html.escape(str(it.get("app") or "Alert"))
            t_lbl = html.escape(str(it.get("time") or it.get("badge") or "now"))
            head = html.escape(str(it.get("title") or ""))
            body = html.escape(str(it.get("body") or ""))
            at = _item_at(it, i, len(items))
            cards_html.append(
                f'<div class="w-fns-card" data-reveal-at="{at:.4f}">'
                f'<div class="w-fns-top"><span class="w-fns-app"><span class="w-fns-dot"></span>{app}</span>'
                f'<span class="w-fns-time">{t_lbl}</span></div>'
                f'{f"<div class=w-fns-headline>{head}</div>" if head else ""}'
                f'{f"<div class=w-fns-body>{body}</div>" if body else ""}'
                f'</div>'
            )
        subs = {
            "title_html": f'<h2 class="w-fns-title">{title}</h2>' if title else "",
            "items_html": "".join(cards_html),
        }
    else:
        for k, val in v.items():
            if isinstance(val, (str, int, float)):
                subs[str(k)] = html.escape(str(val))

    rendered = re.sub(r"\{\{([a-zA-Z0-9_]+)\}\}", lambda m: subs.get(m.group(1), ""), tpl)
    return rendered, css


def _scene_beats(timeline: dict) -> list[dict]:
    """The beats that mount an HTML scene file: HyperFrames draws them, whichever engine composes the film."""
    return [b for b in _timeline_beats(timeline) if b.get("scene")]


def _without_scenes(timeline: dict) -> dict:
    """The timeline with its scene beats taken out, so that it needs HTML only for what is left."""
    beats = [b for b in _timeline_beats(timeline) if not b.get("scene")]
    out = {**timeline, "needs_html": any(b.get("needs_html") for b in beats) or bool((timeline.get("tracks") or {}).get("joins"))}
    if timeline.get("beats") is not None:
        out["beats"] = beats
    else:
        out["tracks"] = {**(timeline.get("tracks") or {}), "beats": beats}
    return out


def _without_sound(timeline: dict) -> dict:
    """The timeline as the page of the film holds it. The sound is laid under the finished picture. It is not on the page, and neither
    is the digest that it is part of, so nothing that is drawn can hang on it, and another sound needs no new picture (`_drawing_digest`)."""
    tracks = timeline.get("tracks")
    if isinstance(tracks, dict):
        shown = [{k: v for k, v in one.items() if not k.startswith("audio_")} if isinstance(one, dict) else one for one in tracks.get("visuals") or ()]
        tracks = {**{k: v for k, v in tracks.items() if k != "audio"}, **({"visuals": shown} if "visuals" in tracks else {})}
    return {k: tracks if k == "tracks" else v for k, v in timeline.items() if k not in ("_media_root", "digest", "audio", "audio_path")}


def _timeline_needs_html(timeline: dict) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if timeline.get("needs_html"):
        reasons.append("timeline.needs_html is true")
    for beat in _timeline_beats(timeline):
        if beat.get("needs_html"):
            reasons.append(f"beat {beat.get('id', '?')} requires HTML")
        elif beat.get("device") in HTML_ONLY_DEVICES:
            reasons.append(f"beat {beat.get('id', '?')} uses HTML-only device '{beat['device']}'")
    return bool(reasons), reasons


def choose_engine(
    timeline: dict,
    *,
    requested: str = "auto",
    effectcraft_ok: bool | None = None,
    hyperframes_ok: bool | None = None,
) -> dict:
    """Choose between HyperFrames (primary default) and EffectCraft (optional/deprecated fallback).

    Enforces HyperFrames-first routing:
    - `requested="auto"` selects HyperFrames (`renderer.ENGINE`) for vertical (`9:16`), square (`1:1`),
      and landscape (`16:9`) timelines, falling back cleanly to EffectCraft (`fallback=True`) only when
      HyperFrames is unavailable on a host where EffectCraft is installed and the timeline is vertical
      and non-HTML.
    - `requested="effectcraft"` remains callable as an explicit opt-in / deprecated fallback for
      vertical non-HTML timelines.

    Returns `{engine: "hyperframes" | "effectcraft", reason: str, fallback: bool}`.
    """
    req = (requested or "auto").strip().lower()
    if req not in ("auto", "effectcraft", "hyperframes"):
        raise EngineError(
            f"Unknown video engine '{requested}'",
            "Pass requested='auto', 'hyperframes', or 'effectcraft'.",
        )

    width, height, _ = _canvas_dims(timeline)
    is_landscape = width >= height
    scenes = [] if is_landscape else _scene_beats(timeline)   # drawn to clips by HyperFrames first when EffectCraft composes
    needs_html, html_reasons = _timeline_needs_html(_without_scenes(timeline) if scenes else timeline)

    def _ec_ready() -> bool:
        return bool(effectcraft_ready()["ok"]) if effectcraft_ok is None else bool(effectcraft_ok)

    def _hf_ready() -> bool:
        return bool(renderer.ready()["ok"]) if hyperframes_ok is None else bool(hyperframes_ok)

    def _hf_why() -> str:
        why = None if hyperframes_ok is not None else renderer.ready().get("why")
        return f": {why}" if why else ""

    def _hf_fix() -> str:
        return (None if hyperframes_ok is not None else renderer.ready().get("fix")) or f"Run `{renderer.INSTALL}` once with the network open."

    if req == "hyperframes":
        if not _hf_ready():
            raise EngineError(
                f"Requested engine 'hyperframes' ({HYPERFRAMES_VERSION}) is not ready on this host{_hf_why()}.", _hf_fix(),
            )
        return {"engine": HYPERFRAMES_ENGINE, "reason": "explicitly requested hyperframes", "fallback": False}

    if req == "effectcraft":
        if is_landscape:
            raise EngineError(
                f"EffectCraft cannot render landscape frames ({width}x{height}): landscape films require HyperFrames.",
                "Use requested='hyperframes' or requested='auto'.",
            )
        if needs_html:
            raise EngineError(
                f"EffectCraft cannot render HTML/UI compositions ({'; '.join(html_reasons)}).",
                "Use requested='hyperframes' or requested='auto'.",
            )
        if not _ec_ready():
            raise EngineError(
                f"Requested engine 'effectcraft' ({EFFECTCRAFT_VERSION}) is not ready on this host.",
                f"Install {EFFECTCRAFT_TOOL} {EFFECTCRAFT_VERSION} on PATH, or use requested='auto' / 'hyperframes'.",
            )
        if scenes and not _hf_ready():
            raise EngineError(
                f"HyperFrames ({HYPERFRAMES_VERSION}) draws the scene beats to clips, but it is not ready{_hf_why()}.", _hf_fix(),
            )
        reason = "explicitly requested effectcraft (optional/deprecated fallback)"
        if scenes:
            reason += f"; HyperFrames renders its {len(scenes)} scene beat(s) to clips first"
        return {"engine": "effectcraft", "reason": reason, "fallback": False}

    # requested == "auto": HyperFrames-first across vertical (9:16), square (1:1), and landscape (16:9)
    if _hf_ready():
        why_parts = []
        if width > height:
            why_parts.append(f"landscape frame ({width}x{height})")
        elif width == height:
            why_parts.append(f"square frame ({width}x{height})")
        else:
            why_parts.append(f"vertical frame ({width}x{height})")
        if needs_html:
            why_parts.append("; ".join(html_reasons))
        reason = f"default engine ({HYPERFRAMES_ENGINE}) for {', '.join(why_parts)}"
        return {"engine": HYPERFRAMES_ENGINE, "reason": reason, "fallback": False}

    # HyperFrames is unavailable: check whether timeline requires HyperFrames or can fall back to EffectCraft
    if is_landscape or needs_html:
        why_parts = []
        if is_landscape:
            why_parts.append(f"landscape frame ({width}x{height})" if width > height else f"square frame ({width}x{height})")
        if needs_html:
            why_parts.append("; ".join(html_reasons))
        reason = f"HyperFrames required for {', '.join(why_parts)}"
        raise EngineError(
            f"{reason}, but HyperFrames ({HYPERFRAMES_VERSION}) is not ready{_hf_why()}.", _hf_fix(),
        )

    if scenes:
        raise EngineError(
            f"HyperFrames ({HYPERFRAMES_VERSION}) draws the scene beats, but it is not ready{_hf_why()}.", _hf_fix(),
        )

    if _ec_ready():
        return {
            "engine": "effectcraft",
            "reason": f"{HYPERFRAMES_ENGINE} unavailable on host; falling back to {EFFECTCRAFT_TOOL} (optional/deprecated fallback)",
            "fallback": True,
        }

    raise EngineError(
        f"Neither {HYPERFRAMES_ENGINE} {HYPERFRAMES_VERSION} nor {EFFECTCRAFT_TOOL} {EFFECTCRAFT_VERSION} is ready.",
        f"Run `{renderer.INSTALL}` or install {EFFECTCRAFT_TOOL} {EFFECTCRAFT_VERSION}.",
    )


def _mix_hex(a: str, b: str, t: float) -> str:
    a_clean = a.lstrip("#")
    b_clean = b.lstrip("#")
    if len(a_clean) != 6:
        a_clean = "111827"
    if len(b_clean) != 6:
        b_clean = "000000"
    return "#" + "".join(
        f"{round(int(a_clean[i:i + 2], 16) * (1.0 - t) + int(b_clean[i:i + 2], 16) * t):02x}"
        for i in (0, 2, 4)
    )


def _marked_text(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Parse `*marked*` phrases into plain text and highlight character ranges."""
    out: list[str] = []
    ranges: list[tuple[int, int]] = []
    start: int | None = None
    for ch in str(text or ""):
        if ch in "*_":
            if start is None:
                start = len(out)
            else:
                ranges.append((start, len(out)))
                start = None
        else:
            out.append("\u00a0" if ch == " " and start is not None else ch)
    return "".join(out), ranges


def _timeline_duration(timeline: dict) -> float:
    if timeline.get("duration_s") is not None:
        return max(0.1, float(timeline["duration_s"]))
    if timeline.get("duration") is not None:
        return max(0.1, float(timeline["duration"]))
    end = 0.0
    for seq_key in ("clips", "shots", "beats", "captions"):
        for item in timeline.get(seq_key) or ():
            if isinstance(item, dict):
                t1 = item.get("t1", item.get("end"))
                if t1 is None and item.get("duration") is not None:
                    t1 = float(item.get("t0", item.get("start", 0.0))) + float(item["duration"])
                if t1 is not None:
                    end = max(end, float(t1))
    end_card = timeline.get("end_card") or timeline.get("end")
    if isinstance(end_card, dict):
        t0 = float(end_card.get("t0", end_card.get("start", end)))
        end = max(end, float(end_card.get("t1", t0 + float(end_card.get("duration", 3.0)))))
    return max(1.0, round(end, 4))


def _timeline_clips(timeline: dict) -> list[dict]:
    clips = list(timeline.get("clips") or timeline.get("shots") or ())
    if not clips and isinstance(timeline.get("tracks"), dict):
        clips = list(timeline["tracks"].get("video") or timeline["tracks"].get("visuals") or ())
    if not clips and timeline.get("aroll"):
        clips = [{"id": "aroll", "src": str(timeline["aroll"]), "t0": 0.0, "t1": _timeline_duration(timeline)}]
    return [c for c in clips if isinstance(c, dict)]


def _resolve_media_path(raw: object, timeline: dict) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    p = Path(raw.strip())
    if p.is_absolute():
        return str(p)
    media_root = timeline.get("_media_root")
    if media_root:
        candidate = (Path(str(media_root)) / p).resolve()
        return str(candidate)
    return str(p)


def _resolve_safe_box(timeline: dict, w: int, h: int) -> tuple[int, int, int, int]:
    raw_safe = timeline.get("safe")
    if raw_safe is None and isinstance(timeline.get("canvas"), dict):
        raw_safe = timeline["canvas"].get("safe")
    if isinstance(raw_safe, (list, tuple)) and len(raw_safe) == 4:
        return int(raw_safe[0]), int(raw_safe[1]), int(raw_safe[2]), int(raw_safe[3])
    if isinstance(raw_safe, dict):
        return (
            int(raw_safe.get("left", round(w * 0.08))),
            int(raw_safe.get("top", round(h * 0.13))),
            int(raw_safe.get("right", round(w * 0.85))),
            int(raw_safe.get("bottom", round(h * 0.78))),
        )
    return round(w * 0.08), round(h * 0.13), round(w * 0.85), round(h * 0.78)


def _resolve_visual_stage(timeline: dict, w: int, h: int) -> tuple[int, int, int, int]:
    """Resolve `canvas.visual_stage` (broader visual/chart bounds) falling back to `safe`."""
    raw = timeline.get("visual_stage")
    if raw is None and isinstance(timeline.get("canvas"), dict):
        raw = timeline["canvas"].get("visual_stage")
    if isinstance(raw, (list, tuple)) and len(raw) == 4:
        return int(raw[0]), int(raw[1]), int(raw[2]), int(raw[3])
    return _resolve_safe_box(timeline, w, h)


def _resolve_fonts(timeline: dict, *, sample_text: str = "") -> tuple[str, str, str]:
    fonts = timeline.get("fonts") or {}
    sans = fonts.get("sans")
    if not sans and isinstance(fonts.get("display"), dict):
        sans = fonts["display"].get("family")
    serif = fonts.get("serif")
    if not serif and isinstance(fonts.get("carry"), dict):
        serif = fonts["carry"].get("family")
    # Latin text uses Baskervville Italic; Cormorant Garamond is Cyrillic fallback.
    if str(serif or "") == "Cormorant Garamond" and not _has_cyrillic(sample_text):
        serif = "Baskervville"
    serif_style = str(fonts.get("serif_style") or "SemiBold Italic")
    return str(sans or "Inter"), str(serif or "Baskervville"), serif_style


def build_effectcraft_commands(timeline: dict) -> list[dict]:
    """Compile a v2 `timeline.json` dict into deterministic EffectCraft CLI JSON commands.

    Guarantees:
    - Dark accent-lit solid stage background (never blurred footage ground).
    - Footage/still layers with Ken Burns motion, safe-crop vertical framing, or split-band mask.
    - Hook, title, stat, list, and full-frame text beats.
    - Captions strictly >= 30 px (`MIN_CAPTION_PX`): boxed, outlined, or (`ground: none`) on a soft shade with a soft
      shadow; moving `editorial`, `kinetic` or `calm` (the caption's `motion`, else by its ground).
    - Rising end-card sheet pushing out the final speaker frame, or (`sheet: false`) an end frame over the last shot.
    - Subtle Vignette finish ONLY — strictly ZERO per-frame grain or noise effects.
    """
    w, h, fps = _canvas_dims(timeline)
    duration = _timeline_duration(timeline)
    comp_name = str(timeline.get("name") or "Film")

    palette = timeline.get("palette") or timeline.get("colours") or timeline.get("colors") or {}
    accent = str(palette.get("accent") or "#3b82f6")
    ink = str(palette.get("ink") or "#111827")
    on_accent = str(palette.get("on_accent") or "#ffffff")
    hi = str(palette.get("hi_dark") or _mix_hex(accent, "#ffffff", 0.35))
    base = _mix_hex(ink, "#000000", 0.54)
    glass = _mix_hex(base, "#ffffff", 0.04)
    card_bg = _mix_hex(base, accent, 0.08)
    light_col = _mix_hex(accent, "#000000", 0.2)
    dim = _mix_hex("#ffffff", base, 0.22)
    outline_col = _mix_hex(hi, base, 0.45)

    all_text_blob = " ".join([
        *(str(c.get("text") or "") for c in _timeline_captions(timeline)),
        *(str(b.get("headline") or b.get("text") or "") for b in _timeline_beats(timeline)),
        str((_timeline_end_card(timeline) or {}).get("headline") or ""),
    ])
    sans, serif, serif_style = _resolve_fonts(timeline, sample_text=all_text_blob)
    display = (timeline.get("fonts") or {}).get("display")
    italic_display = isinstance(display, dict) and display.get("style") == "italic"
    bare_face = "SemiBold Italic" if italic_display else "Bold"   # words with no box
    paper = str(palette.get("paper") or "#ffffff")
    light_surface = _is_light_surface(timeline)
    lead_fill = ink if light_surface else (paper if _light(paper) else "#ffffff")   # light mode uses dark ink; dark mode uses light paper
    key_colour = accent if light_surface else hi
    key_font, key_style = (sans, bare_face) if italic_display else (serif, serif_style)   # a stressed keyword's face
    safe_left, safe_top, safe_right, safe_bottom = _resolve_safe_box(timeline, w, h)
    vstage_left, vstage_top, vstage_right, vstage_bottom = _resolve_visual_stage(timeline, w, h)
    col_w = max(200, safe_right - safe_left)
    # Proportional scale relative to 1080px short side so 720x1280 and 1080x1920 render identically
    sc = min(w, h) / 1080.0
    split_y = _resolve_split_y_px(timeline, h)
    cap_y = int(timeline.get("caption_y", round(h * 0.855)))

    cmds: list[dict] = []
    moving: list[str] = []

    def add(command: str, **params) -> None:
        cmds.append({"command": command, "params": params})

    def expr(layer: str, path: str, code: str) -> None:
        add("prop.setExpression", layer=layer, path=path, expression=_JS_EASINGS + code)

    def span(layer: str, t0: float, t1: float) -> None:
        add("layer.timing", layers=[layer], **{"in": max(0.0, round(t0, 4)), "out": min(duration, round(t1, 4))})

    def add_shape(
        name: str, kind: str, x: float, y: float, sw: float, sh: float, fill: str,
        *, radius: float = 0, opacity: float = 100, edge: bool = False,
    ) -> None:
        p: dict = {"kind": kind, "name": name, "size": [round(sw, 1), round(sh, 1)], "fill": fill, "position": [round(x, 1), round(y, 1)]}
        if edge:
            p.update(stroke="#ffffff", strokeOpacity=14, strokeWidth=2)
        add("layer.newShape", **p)
        if radius:
            add("prop.set", layer=name, path="contents/group/contents/rect/roundness", value=radius)
        if opacity != 100:
            add("prop.set", layer=name, path="transform/opacity", value=opacity)

    def add_glow(name: str, x: float, y: float, sw: float, sh: float, opacity: float = 42) -> None:
        add_shape(name, "ellipse", x, y, sw, sh, light_col, opacity=opacity)
        add("effect.apply", effect="Gaussian Blur", layers=[name])
        add("prop.set", layer=name, path="effects/#1/blurriness", value=260)

    def add_text(
        name: str, text: str, x: float, y: float, size: float, *,
        fill: str = "#ffffff", use_serif: bool = False, weight: str = "Bold",
        justify: str = "left", box: list[float] | None = None,
        marks: list[tuple[int, int]] = (), colour_ranges: list[tuple[int, int]] = (),
        colour_fill: str | None = None, outline: bool = False,
        stroke_fill: str | None = None, stroke_width: float = 0.0,
        font: str | None = None, tracking: int | None = None,
    ) -> None:
        eff_size = max(MIN_CAPTION_PX, round(float(size), 1))
        family, style = (serif, serif_style) if use_serif else (font or sans, weight)
        p: dict = {
            "text": text,
            "name": name,
            "font": family,
            "style": style,
            "size": eff_size,
            "justify": justify,
            "tracking": tracking if tracking is not None else 0 if use_serif else -22,
        }
        if box is not None:
            p["box"] = [round(v, 1) for v in box]
        else:
            p["position"] = [round(x, 1), round(y, 1)]
        if outline:
            p.update(applyFill=False, applyStroke=True, stroke=outline_col, strokeWidth=3)
        else:
            p["fill"] = fill
            if stroke_fill is not None:
                p.update(
                    applyFill=True,
                    applyStroke=True,
                    stroke=stroke_fill,
                    strokeWidth=round(float(stroke_width), 1),
                    strokeOverFill=False,
                    lineJoin="round",
                )
        add("layer.newText", **p)
        for a, b in marks:
            add(
                "layer.setText", layer=name, range=[a, b],
                font=serif, style=serif_style, fill=hi, size=round(eff_size * 1.14, 1), tracking=0,
            )
        for a, b in colour_ranges:
            add("layer.setText", layer=name, range=[a, b], fill=colour_fill or hi)

    def soften(name: str) -> None:   # a soft shadow under words that stand on the picture with no box
        add("effect.apply", effect="Drop Shadow", layers=[name])
        for path, value in (("opacity", 70), ("direction", 180), ("distance", round(4 * sc, 1)), ("softness", round(28 * sc))):
            add("prop.set", layer=name, path=f"effects/#1/{path}", value=value)

    def add_shade(name: str, edge: float, below: bool, peak: float, t0: float, t1: float | None, fade: float,
                  *, color: str | None = None, opacity: float | None = None) -> None:
        """A soft polarity-aware gradient shade from `edge` to the frame's bottom (`below`) or top.

        Dark surfaces use `#000000`; Light-Mode surfaces use warm Board `paper` at gentle opacity
        (never black!) so bright daylight scenes keep their airy luminance. Explicit `color` / `opacity`
        overrides (from Style `captions.scrim` or `end_frame.shade`) are honoured; `opacity == 0` emits
        no shade layer.
        """
        if opacity is not None:
            eff_peak = max(0.0, min(100.0, float(opacity) * 100.0 if float(opacity) <= 1.0 else float(opacity)))
        elif light_surface and color is None:
            eff_peak = min(float(peak), 34.0)
        else:
            eff_peak = float(peak)
        if eff_peak <= 0.0:
            return
        soft = round(h * 0.2)
        shade_col = color or (paper if light_surface else "#000000")
        add("layer.newSolid", name=name, color=shade_col, width=w, height=h + soft)
        add("prop.set", layer=name, path="transform/position", value=[round(w / 2.0, 1), round((edge - soft if below else edge - h) + (h + soft) / 2.0, 1)])
        add("layer.addMask", layer=name, shape="rect", rect=[0, soft if below else 0, w, h])
        add("prop.set", layer=name, path="masks/mask/feather", value=[0, soft])
        out = f",1-io((time-{t1 - fade:.4f})/{fade:.4f})" if t1 is not None else ",1"
        expr(name, "transform/opacity", f"{round(eff_peak, 2):g}*Math.min(io((time-{t0:.4f})/{fade:.4f}){out})")
        span(name, t0, duration if t1 is None else t1)

    def _caption_lead_weight(raw_weight: str | int | float | None) -> str:
        """Map numeric Style `look.captions.weight` (or a named weight) to the bundled Inter style."""
        if raw_weight is None:
            return "Regular"
        if isinstance(raw_weight, (int, float)) and not isinstance(raw_weight, bool):
            num = int(round(float(raw_weight)))
        elif isinstance(raw_weight, str) and raw_weight.strip().isdigit():
            num = int(raw_weight.strip())
        elif isinstance(raw_weight, str):
            return raw_weight.strip() or "Regular"
        else:
            return "Regular"
        if num >= 650:
            return "Bold"
        if num >= 550:
            return "SemiBold"
        if num >= 450:
            return "Medium"
        return "Regular"

    def add_words(
        name: str, text: str, keys: list[tuple[int, int]], x: float, y: float, size: float, *,
        box: list[float] | None = None, keys_only: bool = False, tracking: int = 16,
        lead_weight: str | int | None = None, lead_size: float | None = None, caption: bool = False,
    ) -> None:
        """Mixed type: the lead words in the Kit's sans honoring the Style's weight and readable lead size, each
        stressed range `KEY_SCALE` times larger in the italic display face (or the serif), in the keyword colour;
        with no stressed range, the display face alone, and for a `caption` the lead words when that face is italic. `keys_only` leaves every other character unfilled: the twin
        that a keyword's soft halo is blurred from."""
        eff_weight = _caption_lead_weight(lead_weight)
        if not keys:
            if italic_display and caption:
                add_text(name, text, x, y, size, fill=lead_fill, font="Inter", weight=eff_weight if lead_weight is not None else "Bold",
                         justify="center", box=box, tracking=tracking)
                return
            non_key_weight = bare_face if (italic_display or lead_weight is None) else eff_weight
            add_text(name, text, x, y, size, fill=lead_fill, weight=non_key_weight, justify="center", box=box)
            return
        eff_lead_px = float(lead_size) if lead_size is not None else (float(size) / KEY_SCALE)
        eff_key_px = max(MIN_CAPTION_PX, round(eff_lead_px * KEY_SCALE if lead_size is not None else float(size), 1))
        add_text(name, text, x, y, eff_lead_px, fill=lead_fill, font=sans if not italic_display else "Inter",
                 weight=eff_weight, justify="center", box=box, tracking=tracking)
        for a, b in keys:
            add("layer.setText", layer=name, range=[a, b], font=key_font, style=key_style,
                size=eff_key_px, fill=key_colour, tracking=0)
        if keys_only:
            edges = [0, *(i for ab in keys for i in ab), len(text)]
            for a, b in zip(edges[::2], edges[1::2]):
                if b > a:
                    add("layer.setText", layer=name, range=[a, b], applyFill=False)

    def animate_words(
        name: str, t0: float, *, rise: float, blur: float, stagger: float, dur: float,
        track: float = 0.0, track_s: float = 1.0, word_starts: list[float] | None = None,
    ) -> None:
        """Each word comes in on its exact Scribe timestamp (`word_starts`) when available, else `stagger` s
        after the word before it, over `dur` s: from `rise` px lower, `blur` px soft and clear, to sharp."""
        a = "text/animators/animator"
        add("layer.addTextAnimator", layer=name, properties=["position", "opacity", *(["blur"] if blur else [])])
        add("layer.addTextSelector", layer=name, animator=1, kind="expression")
        add("prop.set", layer=name, path=f"{a}/properties/position", value=[0, round(rise, 1), 0])
        add("prop.set", layer=name, path=f"{a}/properties/opacity", value=0)
        if blur:
            add("prop.set", layer=name, path=f"{a}/properties/blur", value=[round(blur, 1)] * 2)
        add("prop.set", layer=name, path=f"{a}/selectors/expressionSelector/basedOn", value=2)   # words
        if word_starts:
            ts_js = json.dumps([round(float(s), 4) for s in word_starts])
            expr(name, f"{a}/selectors/expressionSelector/amount",
                 f"var ts={ts_js}; var wt=ts[Math.min(Math.max(textIndex-1,0),ts.length-1)]; "
                 f"var a=100*(1-p3((time-wt)/{max(0.08, dur):.4f})); [a,a,a]")
        else:
            expr(name, f"{a}/selectors/expressionSelector/amount",
                 f"var a=100*(1-p3((time-{t0:.4f}-(textIndex-1)*{stagger:.4f})/{dur:.4f})); [a,a,a]")
        if track:
            add("layer.addTextAnimator", layer=name, properties=["tracking"])
            expr(name, f"{a}#2/properties/tracking", f"{track:.2f}*(1-p3((time-{t0:.4f})/{track_s:.4f}))")

    def live(name: str, t0: float, t1: float, *, grow: float, drift: float, leave: float = 0.0,
             out: float = 0.0, opacity: str = "100") -> None:
        """While the words hold, they grow by `grow` and drift `drift` px up, slowly, with the moving shot. With
        `out`, they rise `leave` px more and fade out over the last `out` s before `t1`."""
        life = max(0.1, t1 - t0)
        held = f"io((time-{t0:.4f})/{life:.4f})"
        expr(name, "transform/scale", f"var s=value[0]*(1+{grow:.4f}*{held}); [s,s]")
        gone = f"p3((time-{t1 - out:.4f})/{out:.4f})" if out else "0"
        expr(name, "transform/position", f"[value[0], value[1]-{drift:.1f}*{held}-{leave:.1f}*{gone}]")
        fading = f"*(1-io((time-{t1 - out:.4f})/{out:.4f}))" if out else ""
        if out or opacity != "100":
            expr(name, "transform/opacity", f"{opacity}{fading}")

    def halo(name: str, land: float, size: float, *, peak: float) -> str:
        """Blurs the keyword twin `name` into a soft bloom of the keyword colour; returns its opacity, which swells
        as the stressed words land at `land`, then settles."""
        add("effect.apply", effect="Gaussian Blur", layers=[name])
        add("prop.set", layer=name, path="effects/#1/blurriness", value=round(size * 0.3, 1))
        return f"{peak}*eo((time-{land - 0.2:.4f})/0.5)*(1-0.45*io((time-{land + 0.3:.4f})/0.9))"

    def hairline(name: str, y: float, width: float, at: float, t1: float, out: float = 0.0) -> None:
        """A 2 px rule in the keyword colour that draws out from its centre at `at` (and draws back in to leave)."""
        add_shape(name, "rect", w / 2.0, y, width, max(2, round(2 * sc)), hi, opacity=85)
        back = f"*(1-io((time-{t1 - out:.4f})/{out:.4f}))" if out else ""
        expr(name, "transform/scale", f"[100*p3((time-{at:.4f})/0.75){back}, 100]")
        span(name, at, t1)

    def underline(name: str, text: str, keys: list[tuple[int, int]], y: float, size: float,
                  at: float, t1: float, out: float, seen: str, *,
                  lead_weight: str | int | None = None, lead_size: float | None = None) -> None:
        """The hairline under the line `name`'s last keyword, moving with the line. Two unseen twins measure the
        word's place: the line up to the word's end, and the word alone."""
        a, b = keys[-1]
        upto, word, rule = f"{name}.upto", f"{name}.kw", f"{name}.rule"
        add_words(upto, text[:b], [k for k in keys if k[1] <= b], w / 2.0, y, size,
                  lead_weight=lead_weight, lead_size=lead_size)
        add_words(word, text[a:b], [(0, b - a)], w / 2.0, y, size,
                  lead_weight=lead_weight, lead_size=lead_size)
        for twin in (upto, word):
            add("prop.set", layer=twin, path="transform/opacity", value=0)
            span(twin, at, t1)
        hairline(rule, y, size, at, t1, out)
        rect = 'thisComp.layer("{}").sourceRectAtTime({},false)'
        expr(rule, "contents/group/contents/rect/size", f"[{rect.format(word, seen)}.width*0.9, {max(2, round(2 * sc))}]")
        expr(rule, "transform/position",
             f'var t=thisComp.layer("{name}"), f={rect.format(name, seen)}, u={rect.format(upto, seen)}, '
             f"k={rect.format(word, seen)}, s=t.transform.scale[0]/100; "
             f"[t.transform.position[0]+(f.left+u.width-k.width/2)*s, t.transform.position[1]+{size * 0.48:.1f}*s]")

    # 1. Composition & accent-lit solid stage background
    add("comp.new", name=comp_name, width=w, height=h, frameRate=fps, duration=duration, background=base)
    add("layer.newSolid", name="stage.ground", color=base, width=w, height=h)
    add_glow("stage.light", w * 0.68, h * 0.64, w * 0.59, w * 0.59, opacity=42)
    span("stage.ground", 0.0, duration)
    span("stage.light", 0.0, duration)

    # 2. Footage & still layers (with Ken Burns / safe-crop / split-band framing)
    clips = _timeline_clips(timeline)
    import_paths: list[str] = []
    clip_mattes: dict[int, str] = {}
    pres_matte_abs = _resolve_media_path((timeline.get("presenter") or {}).get("matte"), timeline)
    for idx, clip in enumerate(clips):
        src = _resolve_media_path(clip.get("src") or clip.get("source") or clip.get("file") or clip.get("path"), timeline)
        if src and src not in import_paths:
            import_paths.append(src)
        m_src = _resolve_media_path(clip.get("matte"), timeline) or pres_matte_abs
        if m_src:
            clip_mattes[idx] = m_src
            if m_src not in import_paths:
                import_paths.append(m_src)
    scene_clips = [c for c in timeline.get("scene_clips") or () if isinstance(c, dict)]
    import_paths += [c["source"] for c in scene_clips if c["source"] not in import_paths]
    end_card = _timeline_end_card(timeline)
    end_logo_src = _resolve_media_path(end_card.get("logo") or end_card.get("logo_file"), timeline) if isinstance(end_card, dict) else None
    if end_logo_src and end_logo_src not in import_paths:
        import_paths.append(end_logo_src)
    if import_paths:
        add("file.import", paths=import_paths)

    # End presentation modes: sheet, minimal_overlay, fade_black, kinetic_poster_close, minimal_subject_aware,
    # depth_reveal_close, clean_action_pill.
    end_mode = _resolve_end_frame_mode(end_card)
    sheet = end_card if end_mode == "sheet" and isinstance(end_card, dict) and end_card.get("headline") else None
    end_frame = end_card if end_mode in ("minimal_overlay", "minimal_subject_aware") else None
    fade_frame = end_card if end_mode in ("fade_black", "kinetic_poster_close") else None
    depth_frame = end_card if end_mode == "depth_reveal_close" else None
    pill_frame = end_card if end_mode == "clean_action_pill" else None
    sheet_at = float(sheet.get("t0", sheet.get("start", max(0.0, duration - 3.0)))) if sheet else None
    sheet_push = float(sheet.get("push", sheet.get("push_s", 0.55))) if sheet else 0.0
    fade_at = float(fade_frame.get("t0", fade_frame.get("start", max(0.0, duration - 4.0)))) if fade_frame else None
    fade_dur = float(fade_frame.get("fade_s", FADE_S)) if fade_frame else 0.0

    has_split_clip = False
    for idx, clip in enumerate(clips):
        src = _resolve_media_path(clip.get("src") or clip.get("source") or clip.get("file") or clip.get("path"), timeline)
        if not src:
            continue
        t0 = float(clip.get("t0", clip.get("start", 0.0)))
        t1 = float(clip.get("t1", clip.get("end", t0 + float(clip.get("duration", clip.get("duration_s", duration - t0))))))
        if t1 <= t0:
            continue
        # the end sheet or fade_black transitions over the last shot, never over an empty frame
        if sheet_at is not None and t1 >= sheet_at - 0.05:
            v1 = min(duration, max(t1, sheet_at + sheet_push))
        elif fade_at is not None and t1 >= fade_at - 0.05:
            v1 = min(duration, max(t1, fade_at + fade_dur))
        else:
            v1 = t1
        item_name = Path(str(src)).name
        layer_name = f"clip{idx:02d}.{item_name}"   # one name per shot: two shots of one file are two layers, each timed alone
        kind = str(clip.get("kind") or ("still" if Path(item_name).suffix.lower() in STILL_EXTS else "video"))
        still = kind in ("still", "image")
        starts = t0 if still else t0 - float(clip.get("in_s") or 0.0)   # where the file's first frame falls in the film
        add_params: dict = {"item": item_name, "time": round(starts, 4)}
        if still:
            add_params["duration"] = round(v1 - t0 + 0.1, 4)
        add("layer.addItem", **add_params)
        add("layer.rename", name=layer_name)   # with no layer given, it renames the layer just added

        raw_framing = clip.get("framing")
        framing = raw_framing if isinstance(raw_framing, dict) else {"split": str(raw_framing or "").lower() == "split"}
        shape_name = str(framing.get("shape") or ("split" if (framing.get("split") or clip.get("layout") == "split") else "full")).strip().lower()
        is_split = shape_name == "split"
        raw_card_rect = framing.get("rect") if shape_name == "card" else None
        is_card = (
            shape_name == "card"
            and isinstance(raw_card_rect, (list, tuple))
            and len(raw_card_rect) == 4
        )
        if is_split:
            has_split_clip = True
        offset_px = float(framing.get("offset_px", 0.0))
        offset_x_px = float(framing.get("offset_x_px", 0.0))
        has_zoom = framing.get("zoom") is not None
        req_zoom = max(1.0, float(framing["zoom"])) if has_zoom else None
        req_scale = float(framing.get("scale", 1.0))
        target_w, target_h = (float(raw_card_rect[2]), float(raw_card_rect[3])) if is_card else (float(w), float(h))
        base_scale = (req_zoom if req_zoom is not None else req_scale) * 100.0
        # Guarantee full-bleed cover scaling multiplied by `framing.zoom` or legacy `framing.scale`!
        src_path = Path(str(src))
        source_s = 0.0
        if src_path.is_file():
            try:
                if still:
                    im = cv2.imread(str(src_path))
                    dims = (im.shape[1], im.shape[0]) if im is not None else (0, 0)
                else:
                    info = probe_video(src_path)
                    dims, source_s = (info["width"], info["height"]), info["duration_s"]
                if dims[0] > 0 and dims[1] > 0:
                    cover = max(target_w / dims[0], target_h / dims[1]) * 100.0
                    if req_zoom is not None:
                        base_scale = cover * req_zoom
                    elif is_card:
                        base_scale = max(cover, cover * req_scale)
                    elif abs(cover - 100.0) > 0.5:
                        base_scale = max(cover, cover * req_scale)
            except Exception:
                pass
        if source_s > 0 and v1 > starts + source_s + 0.001:   # the shot runs past its file's end: hold its last frame
            add("layer.enableTimeRemap", layers=[layer_name], value=True)
            add("prop.setExpression", layer=layer_name, path="timeRemap",
                expression=f"Math.min(Math.max(time-({starts:.4f}),0),{source_s - 1.0 / fps:.4f})")
        motion = str(clip.get("motion") or ("ken_burns" if still else "static"))
        clip_dur = max(0.1, t1 - t0)

        if motion in ("ken_burns", "zoom_in"):
            expr(layer_name, "transform/scale", f"var s={base_scale:.2f}*(1+0.08*cl((time-{t0:.4f})/{clip_dur:.4f})); [s,s]")
        elif motion == "zoom_out":
            expr(layer_name, "transform/scale", f"var s={base_scale:.2f}*(1.08-0.08*cl((time-{t0:.4f})/{clip_dur:.4f})); [s,s]")
        elif base_scale != 100.0:
            add("prop.set", layer=layer_name, path="transform/scale", value=[round(base_scale, 2), round(base_scale, 2)])

        if is_card:
            rx, ry, rw, rh = (float(v) for v in raw_card_rect)
            card_cx = rx + rw / 2.0
            card_cy = ry + rh / 2.0
            card_radius = max(0.0, float(framing.get("radius", 0.0)))
            add("prop.set", layer=layer_name, path="transform/position", value=[round(card_cx + offset_x_px, 1), round(card_cy + offset_px, 1)])
            span(layer_name, t0, v1)
            matte_name = f"{layer_name}.cardmatte"
            add_shape(matte_name, "rounded", card_cx, card_cy, rw, rh, "#ffffff", radius=round(card_radius, 1))
            span(matte_name, t0, v1)
            add("layer.setTrackMatte", layer=layer_name, matte=matte_name, kind="alpha")
        else:
            if offset_px != 0.0 or offset_x_px != 0.0:
                add("prop.set", layer=layer_name, path="transform/position", value=[round(w / 2.0 + offset_x_px, 1), round(h / 2.0 + offset_px, 1)])

            if is_split:
                add("layer.addMask", layer=layer_name, shape="rect", rect=[0, 0, w, split_y])
                add("prop.set", layer=layer_name, path="masks/mask/feather", value=[0, round(60 * sc)])

            span(layer_name, t0, v1)
        moving.append(layer_name)

    # 3. Visual beats (hook, title, stat, list, text, floating, behind-subject) — proportionally scaled by `sc`
    beats_list = _timeline_beats(timeline)
    active_beat_spans: list[tuple[float, float, float]] = []

    ec_beats = [b for b in beats_list if str(b.get("device") or "title").lower() not in HTML_ONLY_DEVICES and not b.get("needs_html")]
    # Soft lower-third backdrop scrim ONLY for dark-surface lower/room full-frame beats (never on light surface or pure upper/floating/behind beats!)
    needs_lower_veil = any(
        str(b.get("placement") or "room").lower() not in (*_TOP_PLACEMENTS, "floating", "behind-subject", "behind-head")
        and str(b.get("device") or "title").lower() not in ("floating", "badge")
        for b in ec_beats
    )
    if not has_split_clip and not light_surface and ec_beats and needs_lower_veil:
        veil_h = round(h * 0.56)
        add_shape("stage.veil", "rect", w / 2.0, h - veil_h * 0.42, w + round(80 * sc), veil_h, base, opacity=74)
        add("effect.apply", effect="Gaussian Blur", layers=["stage.veil"])
        add("prop.set", layer="stage.veil", path="effects/#1/blurriness", value=round(140 * sc))
        span("stage.veil", 0.0, duration)

    behind_beats = [b for b in ec_beats if str(b.get("placement") or "").lower() in ("behind-subject", "behind-head")]
    front_beats = [b for b in ec_beats if b not in behind_beats]

    # 3a. Text-behind-subject sandwich (large condensed display headline behind foreground matte)
    if behind_beats:
        for idx, beat in enumerate(behind_beats):
            bid = str(beat.get("id") or f"bh{idx}")
            k = f"b.{bid}"
            t0 = float(beat.get("t0", beat.get("start", 0.0)))
            t1 = float(beat.get("t1", beat.get("end", min(duration, t0 + 3.0))))
            if t1 <= t0:
                continue
            v = beat.get("vars") or beat
            words_txt, marks = _marked_text(str(v.get("text") or v.get("headline") or "").upper())
            bh_font = str(beat.get("font") or "Oswald")
            bh_sz = max(MIN_CAPTION_PX, int(beat.get("size_px") or round(176 * sc)))
            bh_y = float(beat.get("y") or round(h * 0.28))
            add_text(f"{k}.behind", words_txt, w / 2.0, bh_y, bh_sz, fill=lead_fill, font=bh_font, weight="Bold",
                     justify="center", marks=marks, tracking=-10)
            expr(f"{k}.behind", "transform/scale", f"var s=100*(0.92+0.08*eo((time-{t0:.4f})/0.35)); [s,s]")
            expr(f"{k}.behind", "transform/opacity", f"100*eo((time-{t0:.4f})/0.25)*(1-cl((time-{t1:.4f}+0.18)/0.18))")
            span(f"{k}.behind", t0, t1)
        # Sandwich foreground subject layer + luma track matte ABOVE behind-subject text
        bh_t0 = min(float(b.get("t0", b.get("start", 0.0))) for b in behind_beats)
        bh_t1 = max(float(b.get("t1", b.get("end", duration))) for b in behind_beats)
        for c_idx, matte_src in clip_mattes.items():
            clip = clips[c_idx]
            src = _resolve_media_path(clip.get("src") or clip.get("source") or clip.get("file") or clip.get("path"), timeline)
            if not src:
                continue
            ct0 = float(clip.get("t0", clip.get("start", 0.0)))
            ct1 = float(clip.get("t1", clip.get("end", duration)))
            if ct1 <= bh_t0 or ct0 >= bh_t1:
                continue
            starts = ct0 - float(clip.get("in_s") or 0.0)
            fg_name = f"clip{c_idx:02d}.fg"
            mt_name = f"clip{c_idx:02d}.matte"
            add("layer.addItem", item=Path(str(src)).name, time=round(starts, 4))
            add("layer.rename", name=fg_name)
            span(fg_name, max(ct0, bh_t0), min(ct1, bh_t1))
            add("layer.addItem", item=Path(str(matte_src)).name, time=round(starts, 4))
            add("layer.rename", name=mt_name)
            span(mt_name, max(ct0, bh_t0), min(ct1, bh_t1))
            add("layer.setTrackMatte", layer=fg_name, matte=mt_name, kind="luma")

    for idx, beat in enumerate(front_beats):
        device = str(beat.get("device") or "title").lower()
        placement = str(beat.get("placement") or "room").lower()
        bid = str(beat.get("id") or f"b{idx}")
        k = f"b.{bid}"
        t0 = float(beat.get("t0", beat.get("start", 0.0)))
        t1 = float(beat.get("t1", beat.get("end", min(duration, t0 + 3.0))))
        if t1 <= t0:
            continue
        land = float(beat.get("land", t0 + min(0.5, (t1 - t0) * 0.3)))
        v = beat.get("vars") or beat
        primary_text = str(v.get("text") or v.get("headline") or "")

        if device in ("floating", "badge") or beat.get("svg"):
            fx = float(beat.get("x") or (w * 0.74 if idx % 2 == 0 else w * 0.26))
            fy = float(beat.get("y") or round(vstage_top + (vstage_bottom - vstage_top) * 0.24))
            if beat.get("svg"):
                add("edit.pasteSvg", svg=str(beat["svg"]), name=f"{k}.svg")
                expr(f"{k}.svg", "transform/position", f"[{fx:.1f}, {fy:.1f}+Math.sin((time-{t0:.4f})*3.2)*{8 * sc:.1f}]")
                expr(f"{k}.svg", "transform/scale", f"var s=100*eo((time-{t0:.4f})/0.32); [s,s]")
                expr(f"{k}.svg", "transform/opacity", f"100*eo((time-{t0:.4f})/0.22)*(1-cl((time-{t1:.4f}+0.18)/0.18))")
                span(f"{k}.svg", t0, t1)
            else:
                badge_w = min(round(col_w * 0.56), max(round(240 * sc), round(len(primary_text) * 26 * sc + 80 * sc)))
                badge_h = round(108 * sc)
                badge_bg = paper if light_surface else card_bg
                badge_txt = ink if light_surface else "#ffffff"
                float_y = f"{fy:.1f}+Math.sin((time-{t0:.4f})*2.8)*{6 * sc:.1f}"
                add_shape(f"{k}.badge", "rounded", fx, fy, badge_w, badge_h, badge_bg, radius=round(24 * sc), opacity=94, edge=not light_surface)
                expr(f"{k}.badge", "transform/position", f"[{fx:.1f}, {float_y}]")
                expr(f"{k}.badge", "transform/scale", f"var s=100*(0.82+0.18*eo((time-{t0:.4f})/0.32)); [s,s]")
                expr(f"{k}.badge", "transform/opacity", f"94*eo((time-{t0:.4f})/0.22)*(1-cl((time-{t1:.4f}+0.15)/0.15))")
                span(f"{k}.badge", t0, t1)
                if primary_text:
                    txt_b, marks_b = _marked_text(primary_text)
                    add_text(f"{k}.btxt", txt_b, fx, fy + round(14 * sc), max(MIN_CAPTION_PX, round(42 * sc)),
                             fill=badge_txt, justify="center", marks=marks_b)
                    expr(f"{k}.btxt", "transform/position", f"[{fx:.1f}, {float_y}+{round(14 * sc)}]")
                    expr(f"{k}.btxt", "transform/opacity", f"100*eo((time-{t0:.4f})/0.24)*(1-cl((time-{t1:.4f}+0.15)/0.15))")
                    span(f"{k}.btxt", t0, t1)
            continue

        if placement in _TOP_PLACEMENTS and device in ("hook", "title", "text"):
            # Clean centered upper editorial hook directly over full-frame footage (zero black lower card!)
            ux = w / 2.0
            uy = float(beat.get("y") or (safe_top + round(88 * sc)))
            words_u, marks_u = _marked_text(primary_text)
            u_sz = max(MIN_CAPTION_PX, int(beat.get("size_px") or round(78 * sc)))
            add_words(f"{k}.upper", words_u, marks_u, 0, 0, u_sz,
                      box=[safe_left, uy - round(u_sz * 0.5), col_w, round(u_sz * 2.6)], lead_weight="Bold")
            if not light_surface:
                soften(f"{k}.upper")
            animate_words(f"{k}.upper", t0, rise=20 * sc, blur=8 * sc, stagger=0.06, dur=0.35)
            expr(f"{k}.upper", "transform/opacity", f"100*(1-cl((time-{t1:.4f}+0.18)/0.18))")
            span(f"{k}.upper", t0, t1)
            active_beat_spans.append((t0, t1, uy))
            continue

        if device == "hook":
            cx, cy = w / 2.0, round(h * 0.67)
            wide = round(col_w * 0.92)
            card_h = round(148 * sc)
            rad = round(26 * sc)
            bar_w = max(round(120 * sc), wide - round(84 * sc))
            bar_h = max(3, round(5 * sc))
            text_sz = max(MIN_CAPTION_PX, round(72 * sc))
            items = list(v.get("items") or ([{"text": primary_text, "at": t0}] if primary_text else []))
            slide_in = f"var up={round(28 * sc)}*(1-eo((time-{t0:.4f})/0.4)); "
            add_shape(f"{k}.glass", "rounded", cx, cy, wide, card_h, card_bg, radius=rad, opacity=92, edge=True)
            expr(f"{k}.glass", "transform/position", slide_in + f"[{cx}, {cy}+up]")
            expr(f"{k}.glass", "transform/opacity", f"92*eo((time-{t0:.4f})/0.35)*(1-cl((time-{t1:.4f}+0.15)/0.15))")
            span(f"{k}.glass", t0, t1)
            bar_y = cy + card_h / 2.0 - round(16 * sc)
            add_shape(f"{k}.bar", "rect", cx, bar_y, bar_w, bar_h, accent)
            expr(f"{k}.bar", "transform/position", slide_in + f"[{cx}, {bar_y}+up]")
            expr(f"{k}.bar", "transform/scale", f"[100*cl((time-{t0:.4f})/{max(0.2, t1 - t0):.4f}), 100]")
            span(f"{k}.bar", t0, t1)
            for i, it in enumerate(items):
                txt, marks = _marked_text(it.get("text", "") if isinstance(it, dict) else str(it))
                on = float(it.get("at", t0)) if isinstance(it, dict) else t0
                off = float(items[i + 1].get("at", t1)) if (i + 1 < len(items) and isinstance(items[i + 1], dict)) else t1
                ty = cy + round(text_sz * 0.24)
                add_text(f"{k}.p{i}", txt, cx, ty, text_sz, justify="center", marks=marks)
                expr(f"{k}.p{i}", "transform/position", slide_in + f"[{cx}, {ty}+up]")
                expr(f"{k}.p{i}", "transform/opacity", f"100*eo((time-{on:.4f})/0.3)*(1-cl((time-{off:.4f}+0.15)/0.15))")
                span(f"{k}.p{i}", on, off)
                moving.append(f"{k}.p{i}")
            active_beat_spans.append((t0, t1, cy))

        elif device == "stat":
            val_str = str(v.get("value") or primary_text or "0")
            label_str = str(v.get("label") or v.get("body") or "")
            top_y = split_y + round(200 * sc)
            add_text(f"{k}.value", val_str, safe_left, top_y, max(MIN_CAPTION_PX, round(170 * sc)))
            whole = re.fullmatch(r"(\D*)(\d+)(\D*)", val_str)
            if whole:
                pre_s, num_s, post_s = whole.groups()
                expr(f"{k}.value", "text/sourceText", f"{json.dumps(pre_s)}+Math.round({int(num_s)}*eo((time-{t0:.4f})/0.9))+{json.dumps(post_s)}")
            span(f"{k}.value", t0, t1)
            add_shape(f"{k}.rule", "rect", safe_left + round(72 * sc), top_y + round(44 * sc), round(144 * sc), max(3, round(4 * sc)), accent)
            span(f"{k}.rule", t0, t1)
            if label_str:
                add_text(f"{k}.label", label_str, safe_left, top_y + round(110 * sc), max(MIN_CAPTION_PX, round(46 * sc)), fill=dim, weight="Medium")
                span(f"{k}.label", t0, t1)
            moving.append(f"{k}.value")
            active_beat_spans.append((t0, t1, top_y))

        elif device == "list":
            y0 = split_y + round(120 * sc)
            list_head = v.get("title") or v.get("headline")
            if list_head:
                add_text(f"{k}.head", str(list_head), safe_left, y0, max(MIN_CAPTION_PX, round(60 * sc)), fill=hi, use_serif=True)
                span(f"{k}.head", t0, t1)
                y0 += round(84 * sc)
            items = list(v.get("items") or ())
            for i, it in enumerate(items):
                txt = str(it.get("text", "")) if isinstance(it, dict) else str(it)
                at = float(it.get("at", t0 + 0.35 * i)) if isinstance(it, dict) else t0 + 0.35 * i
                row_y = y0 + round(80 * sc) * i
                badge = round(56 * sc)
                add_shape(f"{k}.m{i}", "rounded", safe_left + badge / 2.0, row_y - round(14 * sc), badge, badge, accent, radius=round(14 * sc))
                add_text(f"{k}.n{i}", str(i + 1), safe_left + badge / 2.0, row_y - round(2 * sc), max(MIN_CAPTION_PX, round(34 * sc)), fill=on_accent, justify="center")
                add_text(f"{k}.i{i}", txt, safe_left + round(82 * sc), row_y, max(MIN_CAPTION_PX, round(46 * sc)))
                for lname in (f"{k}.m{i}", f"{k}.n{i}", f"{k}.i{i}"):
                    expr(lname, "transform/opacity", f"100*eo((time-{at:.4f})/0.3)")
                    span(lname, at, t1)
                    moving.append(lname)
            active_beat_spans.append((t0, t1, y0 + round(80 * sc)))

        elif device == "text":
            add("layer.newSolid", name=f"{k}.ground", color=base, width=w, height=h)
            add_glow(f"{k}.light", w / 2.0, h * 0.45, w * 0.58, h * 0.52, opacity=48)
            span(f"{k}.ground", t0, t1)
            span(f"{k}.light", t0, t1)
            rows = [_marked_text(r.strip()) for r in primary_text.split(" / ") if r.strip()]
            step_y = round(140 * sc)
            y0 = (safe_top + safe_bottom) / 2.0 - (step_y / 2.0) * max(0, len(rows) - 1)
            for i, (words, marks) in enumerate(rows):
                add_text(
                    f"{k}.r{i}", words, safe_left, y0 + step_y * i, max(MIN_CAPTION_PX, round(118 * sc)),
                    fill=hi if marks else "#ffffff", use_serif=bool(marks),
                )
                expr(f"{k}.r{i}", "transform/opacity", f"100*eo((time-{land:.4f})/0.45)")
                span(f"{k}.r{i}", t0, t1)
                moving.append(f"{k}.r{i}")
            active_beat_spans.append((t0, t1, (safe_top + safe_bottom) / 2.0))

        else:  # title (default beat)
            words, marks = _marked_text(primary_text)
            if not has_split_clip:
                # Full-frame vertical footage: crisp elevated dark card in lower-third (never raw unbacked text!)
                cx, cy = w / 2.0, round(h * 0.67)
                wide = round(col_w * 0.94)
                card_h = round(184 * sc)
                rad = round(28 * sc)
                pad_x = round(42 * sc)
                text_sz = max(MIN_CAPTION_PX, round(66 * sc))
                slide_in = f"var up={round(30 * sc)}*(1-eo((time-{t0:.4f})/0.42)); "
                add_shape(f"{k}.card", "rounded", cx, cy, wide, card_h, card_bg, radius=rad, opacity=92, edge=True)
                expr(f"{k}.card", "transform/position", slide_in + f"[{cx}, {cy}+up]")
                expr(f"{k}.card", "transform/opacity", f"92*eo((time-{t0:.4f})/0.35)*(1-cl((time-{t1:.4f}+0.15)/0.15))")
                span(f"{k}.card", t0, t1)
                rule_w = round(68 * sc)
                rule_x = cx - wide / 2.0 + pad_x + rule_w / 2.0
                rule_y = cy - card_h / 2.0 + round(34 * sc)
                add_shape(f"{k}.rule", "rect", rule_x, rule_y, rule_w, max(4, round(5 * sc)), accent)
                expr(f"{k}.rule", "transform/position", slide_in + f"[{rule_x}, {rule_y}+up]")
                expr(f"{k}.rule", "transform/opacity", f"100*eo((time-{t0:.4f})/0.35)*(1-cl((time-{t1:.4f}+0.15)/0.15))")
                span(f"{k}.rule", t0, t1)
                bx = cx - wide / 2.0 + pad_x
                by = rule_y + round(24 * sc)
                add_text(f"{k}.line", words, 0, 0, text_sz, marks=marks, box=[bx, by, wide - 2 * pad_x, card_h - round(60 * sc)])
                expr(f"{k}.line", "transform/position", slide_in + "[value[0], value[1]+up]")
                expr(f"{k}.line", "transform/opacity", f"100*eo((time-{t0:.4f})/0.4)*(1-cl((time-{t1:.4f}+0.15)/0.15))")
                span(f"{k}.line", t0, t1)
                moving.extend([f"{k}.card", f"{k}.line"])
                active_beat_spans.append((t0, t1, cy))
            else:
                # Split-band stage layout: proportional typography on dark stage + safe-bounded outline echo
                top_y = split_y + round(72 * sc)
                if v.get("num"):
                    add_text(f"{k}.num", str(v["num"]), safe_left, top_y + round(90 * sc), max(MIN_CAPTION_PX, round(150 * sc)), fill=hi)
                    span(f"{k}.num", t0, t1)
                    add_shape(f"{k}.rule", "rect", (safe_left + round(140 * sc) + safe_right) / 2.0, top_y + round(36 * sc), col_w - round(160 * sc), 2, hi, opacity=30)
                    span(f"{k}.rule", t0, t1)
                    top_y += round(150 * sc)
                add_text(f"{k}.line", words, 0, 0, max(MIN_CAPTION_PX, round(96 * sc)), marks=marks, box=[safe_left, top_y, col_w, round(540 * sc)])
                expr(f"{k}.line", "transform/opacity", f"100*eo((time-{t0:.4f})/0.5)")
                span(f"{k}.line", t0, t1)
                moving.append(f"{k}.line")
                if marks:
                    echo_words = words[marks[0][0]:marks[0][1]]
                    add_text(f"{k}.echo", echo_words, safe_left, top_y + round(360 * sc), max(MIN_CAPTION_PX, round(155 * sc)), use_serif=True, outline=True)
                    expr(f"{k}.echo", "transform/opacity", f"100*eo((time-{t0 + 0.4:.4f})/0.8)")
                    span(f"{k}.echo", t0 + 0.4, t1)
                active_beat_spans.append((t0, t1, top_y + round(120 * sc)))

    # 3b. Scene beats, drawn to clips by HyperFrames: each fills the frame for its beat's span
    for clip in scene_clips:
        add("layer.addItem", item=Path(clip["source"]).name, time=round(float(clip["start"]), 4))
        span(Path(clip["source"]).name, float(clip["start"]), float(clip["end"]))

    # 4. Lightweight tonal grade & Vignette finish — STRICTLY ZERO per-frame grain or noise
    grade = _resolve_grade(timeline)
    if grade is None:
        add("layer.newAdjustment", name="finish")
        add("effect.apply", effect="Vignette", layers=["finish"])
        add("prop.set", layer="finish", path="effects/#1/amount", value=32)
    else:
        need_vignette = grade["vignette"] > 1e-4
        need_tonal = (
            abs(grade["contrast"] - 1.0) > 1e-4
            or abs(grade["saturation"] - 1.0) > 1e-4
            or abs(grade["warmth"]) > 1e-4
        )
        if need_vignette or need_tonal:
            add("layer.newAdjustment", name="finish")
            eff_idx = 0
            if need_vignette:
                eff_idx += 1
                add("effect.apply", effect="Vignette", layers=["finish"])
                add("prop.set", layer="finish", path=f"effects/#{eff_idx}/amount", value=round(grade["vignette"], 2))
            if need_tonal:
                eff_idx += 1
                add("effect.apply", effect="Color Grading", layers=["finish"])
                if abs(grade["contrast"] - 1.0) > 1e-4:
                    add("prop.set", layer="finish", path=f"effects/#{eff_idx}/basicCorrection/tone/contrast",
                        value=round((grade["contrast"] - 1.0) * 100.0, 2))
                if abs(grade["saturation"] - 1.0) > 1e-4:
                    add("prop.set", layer="finish", path=f"effects/#{eff_idx}/basicCorrection/saturation",
                        value=round(grade["saturation"] * 100.0, 2))
                if abs(grade["warmth"]) > 1e-4:
                    add("prop.set", layer="finish", path=f"effects/#{eff_idx}/basicCorrection/whiteBalance/temperature",
                        value=round(grade["warmth"] * 100.0, 2))

    # 5a. Rising end-card sheet (`mode: sheet`)
    if sheet is not None and sheet_at is not None:
        et0, push = sheet_at, sheet_push
        et1 = float(sheet.get("t1", et0 + float(sheet.get("duration_s", max(0.5, duration - et0)))))
        rise = f"var up={h}*(1-io((time-{et0:.4f})/{max(0.1, push):.4f})); "
        add("layer.newSolid", name="end.ground", color=base, width=w, height=h)
        expr("end.ground", "transform/position", rise + f"[{w / 2.0}, {h / 2.0}+up]")
        add_glow("end.light", w / 2.0, h * 0.42, w * 0.7, h * 0.57, opacity=44)
        expr("end.light", "transform/position", rise + f"[{w / 2.0}, {h * 0.42}+up]")

        y = safe_top + round(180 * sc)
        end_layers = ["end.ground", "end.light"]
        if end_logo_src:   # as tall as the HyperFrames sheet's logo, its left edge on the safe box
            logo_name = Path(end_logo_src).name
            px = cv2.imread(str(end_logo_src), cv2.IMREAD_UNCHANGED)
            lh, lw = px.shape[:2] if px is not None else (round(90 * sc), round(240 * sc))
            s = min(76 * sc / lh, col_w / lw) if px is not None else 1.0
            add("layer.addItem", item=logo_name, time=round(et0, 4), duration=round(et1 - et0, 4))
            add("prop.set", layer=logo_name, path="transform/scale", value=[round(100 * s, 2)] * 2)
            expr(logo_name, "transform/position", rise + f"[{safe_left + lw * s / 2:.1f}, {y + lh * s / 2:.1f}+up]")
            end_layers.append(logo_name)
            y += round(120 * sc)

        head_words, head_marks = _marked_text(str(end_card["headline"]))
        add_text("end.head", head_words, 0, 0, max(MIN_CAPTION_PX, round(88 * sc)), marks=head_marks, box=[safe_left, y, col_w, round(420 * sc)])
        expr("end.head", "transform/position", rise + "[value[0], value[1]+up]")
        end_layers.append("end.head")

        y += round(240 * sc)
        add_shape("end.rule", "rect", safe_left + round(72 * sc), y, round(144 * sc), max(3, round(4 * sc)), accent)
        expr("end.rule", "transform/position", rise + f"[{safe_left + round(72 * sc)}, {y}+up]")
        end_layers.append("end.rule")

        sub_line = end_card.get("sub") or end_card.get("cta")
        if sub_line:
            y += round(52 * sc)
            add_text("end.sub", str(sub_line), safe_left, y, max(MIN_CAPTION_PX, round(40 * sc)), fill=dim, weight="Medium")
            expr("end.sub", "transform/position", rise + f"[{safe_left}, {y}+up]")
            end_layers.append("end.sub")

        pts = end_card.get("points") or end_card.get("bullets") or ()
        for i, pt in enumerate(list(pts)[:3]):
            y += round(78 * sc)
            add_shape(f"end.t{i}", "ellipse", safe_left + round(28 * sc), y - round(14 * sc), round(52 * sc), round(52 * sc), accent)   # the Board accent, never a fixed green
            add_text(f"end.p{i}", str(pt), safe_left + round(74 * sc), y, max(MIN_CAPTION_PX, round(44 * sc)))
            expr(f"end.t{i}", "transform/position", rise + f"[{safe_left + round(28 * sc)}, {y - round(14 * sc)}+up]")
            expr(f"end.p{i}", "transform/position", rise + f"[{safe_left + round(74 * sc)}, {y}+up]")
            end_layers.extend([f"end.t{i}", f"end.p{i}"])

        if end_card.get("url"):
            y += round(104 * sc)
            add_shape("end.go", "rounded", w / 2.0, y, col_w, round(100 * sc), accent, radius=round(28 * sc))
            add_text("end.url", str(end_card["url"]), safe_left + round(32 * sc), y + round(14 * sc), max(MIN_CAPTION_PX, round(44 * sc)), fill=on_accent)
            expr("end.go", "transform/position", rise + f"[{w / 2.0}, {y}+up]")
            expr("end.url", "transform/position", rise + f"[{safe_left + round(32 * sc)}, {y + round(14 * sc)}+up]")
            end_layers.extend(["end.go", "end.url"])

        for lname in end_layers:
            span(lname, et0, et1)

    def end_words(et0: float, at: float, et1: float, logo: str | None, rule_y: float | None, head: tuple | None,
                  url: tuple | None, *, shadow: bool, rule_delay: float = 0.6, head_delay: float = 0.8,
                  url_delay: float = 1.65, logo_dur: float = 0.9, url_x: float | None = None) -> None:
        """The end frame's choreography from `at` (its layers stand from `et0` to `et1`): the logo rises and
        settles into focus, a hairline draws out from its centre, the line's words rise into focus one by one (its
        marked words larger, in the keyword colour, with a soft halo) and the address tracks in. `head` is
        (text, marks, box, px); `url` is (text, y, px)."""
        ldur = round(max(0.25, float(logo_dur)), 4)
        ldur_s = f"{ldur:g}"
        pos_dur_s = f"{round(max(ldur, 1.1), 4):g}"
        sc_dur_s = f"{round(max(ldur, 1.2), 4):g}"
        if logo:
            span(logo, et0, et1)
            add("effect.apply", effect="Gaussian Blur", layers=[logo])
            expr(logo, "effects/#1/blurriness", f"{10 * sc:.1f}*(1-p3((time-{at:.4f})/{ldur_s}))")
            expr(logo, "transform/opacity", f"100*io((time-{at:.4f})/{ldur_s})")
            expr(logo, "transform/position", f"[value[0], value[1]+{22 * sc:.1f}*(1-p3((time-{at:.4f})/{pos_dur_s}))]")
            expr(logo, "transform/scale", f"var s=value[0]*(0.96+0.04*p3((time-{at:.4f})/{sc_dur_s})); [s,s]")
        if rule_y is not None:
            hairline("end.hairline", rule_y, round(150 * sc), at + rule_delay, et1)
        if head:
            text, marks, box, px = head
            t_head, (stagger, dur) = at + head_delay, (0.10, 0.75)
            words = dict(rise=26 * sc, blur=16 * sc, stagger=stagger, dur=dur,
                         track=round((px / KEY_SCALE if marks else px) * 0.028, 2))
            if marks:
                land = t_head + (_word_index(text, marks[-1][0]) - 1) * stagger + dur
                add_words("end.head.halo", text, marks, 0, 0, px, box=box, keys_only=True)
                animate_words("end.head.halo", t_head, **words)
                live("end.head.halo", t_head, et1, grow=0.012, drift=0, opacity=halo("end.head.halo", land, px, peak=60))
                span("end.head.halo", et0, et1)
            add_words("end.head", text, marks, 0, 0, px, box=box)
            if shadow:
                soften("end.head")
            animate_words("end.head", t_head, **words)
            live("end.head", t_head, et1, grow=0.012, drift=0)
            span("end.head", et0, et1)
        if url:
            text, y, px = url
            t_url = at + url_delay
            ux = w / 2.0 if url_x is None else float(url_x)
            add_text("end.url", text, ux, y, px, fill=lead_fill, font="Inter", weight="Medium", justify="center", tracking=260)
            if shadow:
                soften("end.url")
            add("layer.addTextAnimator", layer="end.url", properties=["tracking"])   # tracks in from 420 to 260
            expr("end.url", "text/animators/animator/properties/tracking", f"{px * 0.16:.2f}*(1-p3((time-{t_url:.4f})/1.2))")
            expr("end.url", "transform/opacity", f"100*io((time-{t_url:.4f})/0.9)")
            expr("end.url", "transform/position", f"[value[0], value[1]+{10 * sc:.1f}*(1-p3((time-{t_url:.4f})/1.1))]")
            span("end.url", et0, et1)

    # 5b. Minimal overlay / subject-aware end frame (`mode: minimal_overlay | minimal_subject_aware`):
    # No sheet, bullets, or clutter; logo width/height-capped cleanly, polarity-aware scrim, placement & face-aware support.
    if end_frame is not None:
        ft0 = float(end_frame.get("t0", end_frame.get("start", max(0.0, duration - 4.0))))
        ef_shade_col, ef_shade_op = _timeline_end_shade(timeline, end_frame)
        raw_placement = str(end_frame.get("placement") or end_frame.get("position") or "").strip().lower()
        raw_anchor = str(end_frame.get("anchor") or "").strip().lower()
        solved_logo_px: float | None = None
        if raw_placement == "auto" and isinstance(end_frame.get("face_boxes"), list) and end_frame["face_boxes"]:
            solved = solve_end_card_placement(end_frame["face_boxes"], h, requested="auto")
            eff_placement = solved["placement"]
            solved_logo_px = float(solved["logo_px"])
        elif raw_placement in ("top", "bottom", "upper_band"):
            eff_placement = raw_placement
        elif raw_anchor in ("top", "bottom", "center", "split_top_bottom"):
            eff_placement = raw_anchor
        else:
            eff_placement = "top"

        raw_max_w = end_frame.get("logo_max_w_pct")
        if raw_max_w is not None:
            max_w_pct = float(raw_max_w) / 100.0 if float(raw_max_w) > 1.0 else float(raw_max_w)
        else:
            max_w_pct = 0.52 if end_mode == "minimal_subject_aware" else 0.65
        max_logo_w = (w - 2 * safe_left) * max_w_pct
        raw_logo_px = end_frame.get("logo_px")
        if raw_logo_px is not None:
            logo_target_h = float(raw_logo_px) * sc
        elif eff_placement == "upper_band":
            logo_target_h = round(84 * sc)
        elif solved_logo_px is not None:
            logo_target_h = solved_logo_px
        else:
            logo_target_h = 190 * sc

        if eff_placement == "upper_band":
            # compact single-row header lockup inside upper band (y ~280-440 at 1080x1920, scaled proportionally)
            ub_top = round(h * 280 / 1920)
            ub_bot = round(h * 440 / 1920)
            ub_mid = round((ub_top + ub_bot) / 2.0)
            add_shade("end.shade", ub_bot + round(32 * sc), False, 54, ft0, None, 2 * FADE_S, color=ef_shade_col, opacity=ef_shade_op)
            logo, head, url, url_x = None, None, None, None
            text_x = float(safe_left)
            text_w = float(col_w)
            if end_logo_src:
                logo = Path(end_logo_src).name
                px = cv2.imread(str(end_logo_src), cv2.IMREAD_UNCHANGED)
                lh, lw = px.shape[:2] if px is not None else (round(84 * sc), round(180 * sc))
                max_ub_h = min(logo_target_h, round(104 * sc))
                max_ub_w = min(max_logo_w, round(col_w * 0.28))
                s = min(max_ub_h / lh, max_ub_w / lw) if px is not None else 1.0
                draw_w = lw * s
                add("layer.addItem", item=logo, time=round(ft0, 4), duration=round(duration - ft0, 4))
                add("prop.set", layer=logo, path="transform/scale", value=[round(100 * s, 2)] * 2)
                add("prop.set", layer=logo, path="transform/position", value=[round(safe_left + draw_w / 2.0, 1), round(ub_mid, 1)])
                text_x = safe_left + draw_w + round(24 * sc)
                text_w = max(200.0, safe_right - text_x)
                url_x = text_x + text_w / 2.0
            if end_frame.get("headline"):
                head_px = max(MIN_CAPTION_PX, round(40 * sc))
                text, marks = _marked_text(str(end_frame["headline"]))
                head = (text, marks, [text_x, ub_top + round(14 * sc), text_w, round(90 * sc)], head_px)
            if end_frame.get("url"):
                url = (str(end_frame["url"]).upper(), ub_bot - round(18 * sc), max(MIN_CAPTION_PX, round(30 * sc)))
            end_words(ft0, ft0 + 0.25, duration, logo, None, head, url, shadow=not light_surface, url_x=url_x)
        else:
            anchor = eff_placement
            if anchor == "bottom":
                add_shade("end.shade", round(h * 0.52), True, 62, ft0, None, 2 * FADE_S, color=ef_shade_col, opacity=ef_shade_op)
            elif anchor == "split_top_bottom":
                add_shade("end.shade.top", round(h * 0.36), False, 54, ft0, None, 2 * FADE_S, color=ef_shade_col, opacity=ef_shade_op)
                add_shade("end.shade", round(h * 0.66), True, 58, ft0, None, 2 * FADE_S, color=ef_shade_col, opacity=ef_shade_op)
            else:
                add_shade("end.shade", round(h * 0.5), False, 62, ft0, None, 2 * FADE_S, color=ef_shade_col, opacity=ef_shade_op)

            y_start = round(h * 0.64) if anchor == "bottom" else (round((safe_top + safe_bottom) * 0.42) if anchor == "center" else safe_top)
            y, logo, rule_y, head, url = y_start, None, None, None, None
            if end_logo_src:
                logo = Path(end_logo_src).name
                px = cv2.imread(str(end_logo_src), cv2.IMREAD_UNCHANGED)
                lh, lw = px.shape[:2] if px is not None else (round(170 * sc), round(300 * sc))
                s = min(logo_target_h / lh, max_logo_w / lw) if px is not None else 1.0
                logo_y = safe_top if anchor == "split_top_bottom" else y
                add("layer.addItem", item=logo, time=round(ft0, 4), duration=round(duration - ft0, 4))
                add("prop.set", layer=logo, path="transform/scale", value=[round(100 * s, 2)] * 2)
                add("prop.set", layer=logo, path="transform/position", value=[round(w / 2.0, 1), round(logo_y + lh * s / 2, 1)])
                gap = round((80 if end_frame.get("headline") else 56) * sc)
                if anchor == "split_top_bottom":
                    y = round(vstage_bottom - 260 * sc)
                    rule_y = y - round(36 * sc) if end_frame.get("headline") else None
                else:
                    rule_y = y + lh * s + gap / 2.0 if end_frame.get("headline") else None
                    y += round(lh * s + gap)
            if end_frame.get("headline"):
                head_px = max(MIN_CAPTION_PX, round(64 * sc))
                text, marks = _marked_text(str(end_frame["headline"]))
                head = (text, marks, [safe_left, y, w - 2 * safe_left, round(head_px * 2.6)], head_px)
                y += round(head_px * 2.6 + 48 * sc)
            if end_frame.get("url"):   # the address in spaced capitals of the Kit's sans
                url = (str(end_frame["url"]).upper(), y, max(MIN_CAPTION_PX, round(30 * sc)))
            end_words(ft0, ft0 + 0.25, duration, logo, rule_y, head, url, shadow=not light_surface)

    # 5c. Fade-to-dark / kinetic_poster_close end frame (`mode: fade_black | kinetic_poster_close`):
    # Rich deep Board ink (or warm paper in Light Mode) + subtle glow (never pure #000000 triggering blackdetect!)
    if fade_frame is not None and fade_at is not None:
        ft0 = fade_at
        et1 = min(duration, float(fade_frame.get("t1", ft0 + float(fade_frame.get("duration_s", max(0.5, duration - ft0))))))
        is_poster = end_mode == "kinetic_poster_close"
        fade_bg = paper if (is_poster and light_surface) else (_mix_hex(base, "#141822", 0.30))
        add("layer.newSolid", name="end.backdrop", color=fade_bg, width=w, height=h)
        expr("end.backdrop", "transform/opacity", f"100*io((time-{ft0:.4f})/{max(0.1, fade_dur):.4f})")
        span("end.backdrop", ft0, et1)
        add_glow("end.glow", w / 2.0, h * 0.44, w * 0.65, h * 0.45, opacity=22 if is_poster else 16)
        expr("end.glow", "transform/opacity", f"{22 if is_poster else 16}*io((time-{ft0:.4f})/{max(0.1, fade_dur):.4f})")
        span("end.glow", ft0, et1)

        head_px = max(MIN_CAPTION_PX, round((82 if is_poster else 64) * sc))
        url_px = max(MIN_CAPTION_PX, round(30 * sc))
        gap_y = round(48 * sc)
        max_logo_w = (w - 2 * safe_left) * float(fade_frame.get("logo_max_w_pct") or 0.56)
        logo_dims: tuple[float, float, float] | None = None
        blocks: list[tuple[str, float]] = []
        if end_logo_src:
            px = cv2.imread(str(end_logo_src), cv2.IMREAD_UNCHANGED)
            lh, lw = px.shape[:2] if px is not None else (round(170 * sc), round(300 * sc))
            fade_logo_h = float(fade_frame["logo_px"]) * sc if fade_frame.get("logo_px") is not None else 160 * sc
            s = min(fade_logo_h / lh, max_logo_w / lw) if px is not None else 1.0
            logo_dims = (lw, lh, s)
            blocks.append(("logo", round(lh * s)))
        if fade_frame.get("headline"):
            blocks.append(("head", round(head_px * 2.4)))
        if fade_frame.get("url"):
            blocks.append(("url", float(url_px)))

        total_h = sum(bh for _, bh in blocks) + gap_y * max(0, len(blocks) - 1)
        y = max(safe_top, round((safe_top + safe_bottom) / 2.0 - total_h / 2.0))
        logo, rule_y, head, url = None, None, None, None
        if end_logo_src and logo_dims is not None:
            lw, lh, s = logo_dims
            logo = Path(end_logo_src).name
            add("layer.addItem", item=logo, time=round(ft0, 4), duration=round(et1 - ft0, 4))
            add("prop.set", layer=logo, path="transform/scale", value=[round(100 * s, 2)] * 2)
            add("prop.set", layer=logo, path="transform/position", value=[round(w / 2.0, 1), round(y + lh * s / 2.0, 1)])
            rule_y = y + round(lh * s) + gap_y / 2.0 if fade_frame.get("headline") else None
            y += round(lh * s) + gap_y
        if fade_frame.get("headline"):
            text, marks = _marked_text(str(fade_frame["headline"]))
            head = (text, marks, [safe_left, y, w - 2 * safe_left, round(head_px * 2.4)], head_px)
            y += round(head_px * 2.4) + gap_y
        if fade_frame.get("url"):
            url = (str(fade_frame["url"]).upper(), y, url_px)
        # start logo simultaneously with backdrop dissolve at ft0 so zero empty dark frames occur;
        # headline/line follows ~0.45 s after ft0 (or immediately at ft0 when no logo is present).
        end_words(
            ft0,
            ft0,
            et1,
            logo,
            rule_y,
            head,
            url,
            shadow=False,
            rule_delay=0.35,
            head_delay=0.45 if logo else 0.0,
            url_delay=1.15 if logo else 0.85,
            logo_dur=max(0.45, min(0.85, fade_dur)),
        )

    # 5d. Depth reveal close (`mode: depth_reveal_close`): lens rack-blur on closing shot + centered word-by-word signature
    if depth_frame is not None:
        ft0 = float(depth_frame.get("t0", depth_frame.get("start", max(0.0, duration - 4.0))))
        add("layer.newAdjustment", name="end.depth.blur")
        add("effect.apply", effect="Gaussian Blur", layers=["end.depth.blur"])
        expr("end.depth.blur", "effects/#1/blurriness", f"{16 * sc:.1f}*io((time-{ft0:.4f})/0.85)")
        span("end.depth.blur", ft0, duration)
        add_shade("end.shade", round(h * 0.15), True, 44, ft0, None, 0.85)
        y, logo, rule_y, head, url = round((safe_top + safe_bottom) * 0.36), None, None, None, None
        max_logo_w = (w - 2 * safe_left) * float(depth_frame.get("logo_max_w_pct") or 0.52)
        if end_logo_src:
            logo = Path(end_logo_src).name
            px = cv2.imread(str(end_logo_src), cv2.IMREAD_UNCHANGED)
            lh, lw = px.shape[:2] if px is not None else (round(160 * sc), round(280 * sc))
            s = min(160 * sc / lh, max_logo_w / lw) if px is not None else 1.0
            add("layer.addItem", item=logo, time=round(ft0, 4), duration=round(duration - ft0, 4))
            add("prop.set", layer=logo, path="transform/scale", value=[round(100 * s, 2)] * 2)
            add("prop.set", layer=logo, path="transform/position", value=[round(w / 2.0, 1), round(y + lh * s / 2.0, 1)])
            rule_y = y + lh * s + round(36 * sc) if depth_frame.get("headline") else None
            y += round(lh * s + 72 * sc)
        if depth_frame.get("headline"):
            head_px = max(MIN_CAPTION_PX, round(68 * sc))
            text, marks = _marked_text(str(depth_frame["headline"]))
            head = (text, marks, [safe_left, y, w - 2 * safe_left, round(head_px * 2.4)], head_px)
            y += round(head_px * 2.4 + 42 * sc)
        if depth_frame.get("url"):
            url = (str(depth_frame["url"]).upper(), y, max(MIN_CAPTION_PX, round(30 * sc)))
        end_words(ft0, ft0 + 0.25, duration, logo, rule_y, head, url, shadow=not light_surface)

    # 5e. Clean action pill (`mode: clean_action_pill`): modern creator/DTC close — 1 punchy line + single accent pill
    if pill_frame is not None:
        ft0 = float(pill_frame.get("t0", pill_frame.get("start", max(0.0, duration - 3.5))))
        add_shade("end.shade", round(h * 0.55), True, 56, ft0, None, 0.7)
        y = round(vstage_bottom - 360 * sc)
        logo, rule_y, head = None, None, None
        max_logo_w = (w - 2 * safe_left) * float(pill_frame.get("logo_max_w_pct") or 0.44)
        if end_logo_src:
            logo = Path(end_logo_src).name
            px = cv2.imread(str(end_logo_src), cv2.IMREAD_UNCHANGED)
            lh, lw = px.shape[:2] if px is not None else (round(110 * sc), round(220 * sc))
            s = min(104 * sc / lh, max_logo_w / lw) if px is not None else 1.0
            add("layer.addItem", item=logo, time=round(ft0, 4), duration=round(duration - ft0, 4))
            add("prop.set", layer=logo, path="transform/scale", value=[round(100 * s, 2)] * 2)
            add("prop.set", layer=logo, path="transform/position", value=[round(w / 2.0, 1), round(y + lh * s / 2.0, 1)])
            y += round(lh * s + 44 * sc)
        if pill_frame.get("headline"):
            head_px = max(MIN_CAPTION_PX, round(58 * sc))
            text, marks = _marked_text(str(pill_frame["headline"]))
            head = (text, marks, [safe_left, y, w - 2 * safe_left, round(head_px * 2.2)], head_px)
            y += round(head_px * 2.1 + 36 * sc)
        end_words(ft0, ft0 + 0.15, duration, logo, None, head, None, shadow=not light_surface)
        pill_label = str(pill_frame.get("cta") or pill_frame.get("url") or "").strip()
        if pill_label:
            pill_w = min(col_w, max(round(280 * sc), round(len(pill_label) * 26 * sc + 96 * sc)))
            pill_h = round(84 * sc)
            t_pill = ft0 + 0.55
            add_shape("end.pill", "rounded", w / 2.0, y + pill_h / 2.0, pill_w, pill_h, accent, radius=round(42 * sc))
            expr("end.pill", "transform/scale", f"var s=100*(0.88+0.12*eo((time-{t_pill:.4f})/0.35)); [s,s]")
            expr("end.pill", "transform/opacity", f"100*eo((time-{t_pill:.4f})/0.3)")
            span("end.pill", ft0, duration)
            add_text("end.pill.txt", pill_label, w / 2.0, y + pill_h / 2.0 + round(13 * sc), max(MIN_CAPTION_PX, round(38 * sc)),
                     fill=on_accent, weight="Bold", justify="center")
            expr("end.pill.txt", "transform/opacity", f"100*eo((time-{t_pill:.4f})/0.3)")
            span("end.pill.txt", ft0, duration)

    # 6. Captions: full parity across `ground` (`box` | `outline` | `none`), `stress` (`chip` | `accent` | `none`)
    # and `motion` (`editorial` | `kinetic` | `calm`)
    for idx, cap in enumerate(_timeline_captions(timeline)):
        ct0 = float(cap.get("t0", cap.get("start", 0.0)))
        ct1 = float(cap.get("t1", cap.get("end", ct0 + 1.0)))
        if ct1 <= ct0:
            continue
        raw_cap_sz = cap.get("size") or cap.get("font_px")
        cap_size = max(MIN_CAPTION_PX, int(raw_cap_sz) if raw_cap_sz is not None else round(48 * sc))
        pos_obj = cap.get("position") if isinstance(cap.get("position"), dict) else {}
        cy = int(cap.get("y", pos_obj.get("y", cap_y)))
        # Keep captions strictly clear of any overlapping beat card (zero collision!)
        for bt0, bt1, by in active_beat_spans:
            if bt0 < ct1 and bt1 > ct0 and abs(cy - by) < round(190 * sc):
                cy = round(h * 0.855) if by < h * 0.76 else round(h * 0.14)

        cap_text, raw_hi_ranges = _caption_text_and_ranges(cap)
        if not cap_text.strip():
            continue

        cap_ground = str(cap.get("ground") or "box").strip().lower()
        cap_stress = str(cap.get("stress") or "chip").strip().lower()
        cap_motion = _caption_motion(cap, cap_ground)
        hi_ranges = [] if cap_stress == "none" else raw_hi_ranges
        colour_fill = on_accent if cap_stress == "chip" else key_colour
        word_starts = _caption_word_starts(cap, cap_text)
        raw_cap_weight = (
            cap.get("weight")
            or ((timeline.get("graphics") or {}).get("captions") or {}).get("weight")
            or ((timeline.get("look") or {}).get("captions") or {}).get("weight")
        )
        cap_weight_num = int(raw_cap_weight or 0)
        cap_lead_weight: str | None = _caption_lead_weight(cap_weight_num) if cap_weight_num > 0 else None
        cap_lead_size: float | None = float(cap_size) if cap_weight_num > 0 else None

        txt_name = f"cap{idx}"
        fade = min(FADE_S, (ct1 - ct0) / 3.0)
        base_y = cy + round(cap_size * 0.34)
        stagger, dur = WORD_TIMES.get(cap_motion, (0.0, 0.0))
        # the words are measured once every one has settled, so a box or chip never wobbles as they come in
        settle_t = (word_starts[-1] + dur + 0.25) if word_starts else (ct0 + max(0, len(cap_text.split()) - 1) * stagger + 1.0)
        seen = "time" if cap_motion == "calm" else f"Math.max(time,{settle_t:.4f})"
        out = min(0.42, (ct1 - ct0) / 4.0) if cap_motion == "editorial" else 0.0   # editorial words leave as they came
        # mixed type: bare editorial words set their stressed keywords apart in the italic face and keyword colour
        keys = hi_ranges if (cap_motion, cap_stress, cap_ground) == ("editorial", "accent", "none") else []
        eff_track_px = cap_lead_size if (keys and cap_lead_size is not None) else (cap_size / KEY_SCALE if keys else cap_size)
        words = dict(rise=26 * sc, blur=16 * sc, stagger=stagger, dur=dur,
                     track=round(eff_track_px * 0.028, 2),
                     word_starts=word_starts)
        if keys:
            kw_idx = _word_index(cap_text, keys[-1][0])
            land = (word_starts[min(kw_idx - 1, len(word_starts) - 1)] + dur) if word_starts else (ct0 + (kw_idx - 1) * stagger + dur)
        else:
            land = ct0
        chips = _chip_spans(cap_text, hi_ranges) if cap_stress == "chip" else []
        chip_h = round(cap_size * 1.26)
        # size chip padding proportionally (~0.30 em per side) so stressed chips never crowd adjacent words
        chip_pad = round(max(34 * sc, cap_size * 0.60))

        def _add_stress_chips() -> None:   # under the words; each is sized and placed once the line is set
            for j, (a, b) in enumerate(chips):
                init_w = max(round(64 * sc), round((b - a) * cap_size * 0.64 + chip_pad))
                add_shape(f"{txt_name}.chip{j}", "rounded", w / 2.0, cy, init_w, chip_h, accent, radius=round(12 * sc))

        def _wire_stress_chips(*, with_fade: bool = False, with_pop: bool = False) -> None:
            """Each chip measures its words as the keyword hairline does: two unseen twins of the line, set as it is
            set, hold the line up to the chip's end and the chip's words alone. The chip fits its words in any face
            and moves with the line."""
            line = next(c["params"] for c in reversed(cmds) if c["command"] == "layer.newText" and c["params"]["name"] == txt_name)
            rect = 'thisComp.layer("{}").sourceRectAtTime(' + seen + ",false)"
            for j, (a, b) in enumerate(chips):
                chip_name, upto, word = f"{txt_name}.chip{j}", f"{txt_name}.upto{j}", f"{txt_name}.kw{j}"
                for twin, text in ((upto, cap_text[:b]), (word, cap_text[a:b])):
                    add("layer.newText", **{**line, "name": twin, "text": text})
                    add("prop.set", layer=twin, path="transform/opacity", value=0)
                    span(twin, ct0, ct1)
                on_line = f'var t=thisComp.layer("{txt_name}"), k={rect.format(word)}, s=t.transform.scale[0]/100; '
                expr(chip_name, "contents/group/contents/rect/size",
                     on_line + f"[Math.min(k.width*s+{chip_pad}, {w - round(40 * sc)}), {chip_h}]")
                expr(chip_name, "transform/position",
                     on_line + f"var f={rect.format(txt_name)}, u={rect.format(upto)}; "
                     f"[t.transform.position[0]+(f.left+u.width-k.width/2)*s, t.transform.position[1]-{base_y - cy}*s]")
                w_idx = _word_index(cap_text, a)
                at = word_starts[min(w_idx - 1, len(word_starts) - 1)] if word_starts else (ct0 + (w_idx - 1) * stagger)
                if cap_motion != "calm":   # each chip comes in with its word, and an editorial one leaves with its line
                    leave = f"*(1-io((time-{ct1 - out:.4f})/{out:.4f}))" if out else ""
                    expr(chip_name, "transform/opacity", f"100*eo((time-{at:.4f})/{dur / 2:.4f}){leave}")
                    expr(chip_name, "transform/scale", f"var s=100*(0.85+0.15*eo((time-{at:.4f})/{dur:.4f})); [s,s]")
                elif with_fade:
                    expr(chip_name, "transform/opacity", f"100*Math.min(io((time-{ct0:.4f})/{fade:.4f}),1-io((time-{ct1 - fade:.4f})/{fade:.4f}))")
                elif with_pop:
                    expr(chip_name, "transform/scale", f"var s=100*(0.92+0.08*eo((time-{ct0:.4f})/0.14)); [s,s]")
                span(chip_name, ct0, ct1)

        # what stands behind the words: a soft polarity-aware shade from the nearer edge (`none`), a glass box (`box`), or nothing
        if cap_ground == "none":
            upper = cy < h / 2.0
            scrim_col, scrim_op = _timeline_caption_scrim(timeline, cap)
            add_shade(f"cap{idx}.shade", cy + round(h * 0.16) if upper else cy - round(h * 0.16), not upper, 45, ct0, ct1, fade,
                      color=scrim_col, opacity=scrim_op)
        box_name, box_h, pad_box = f"cap{idx}.box", round(cap_size * 1.62), round(56 * sc)
        if cap_ground == "box":
            add_shape(box_name, "rounded", w / 2.0, cy, min(w - round(40 * sc), max(round(200 * sc), len(cap_text) * cap_size * 0.60 + pad_box)), box_h, glass, radius=round(18 * sc), edge=True)
        _add_stress_chips()
        if keys:   # the stressed words' soft halo, under the words themselves
            add_words(f"{txt_name}.halo", cap_text, keys, w / 2.0, base_y, cap_size,
                      keys_only=True, lead_weight=cap_lead_weight, lead_size=cap_lead_size)
            animate_words(f"{txt_name}.halo", ct0, **words)
            live(f"{txt_name}.halo", ct0, ct1, grow=0.015, drift=4 * sc, leave=12 * sc, out=out,
                 opacity=halo(f"{txt_name}.halo", land, cap_size, peak=70))
            span(f"{txt_name}.halo", ct0, ct1)

        # the words: bare editorial words in the display face (mixed type with keywords), else the display face or
        # the white words with a dark outline or on their box, the stressed words coloured
        if cap_ground == "none" and cap_motion == "editorial":
            add_words(txt_name, cap_text, keys, w / 2.0, base_y, cap_size,
                      lead_weight=cap_lead_weight, lead_size=cap_lead_size, caption=True)
            for a, b in [] if keys else hi_ranges:
                add("layer.setText", layer=txt_name, range=[a, b], fill=colour_fill)
        elif cap_ground == "none" and italic_display and not hi_ranges and cap_motion != "calm":   # no keyword: the lead words alone
            add_words(txt_name, cap_text, [], w / 2.0, base_y, cap_size, lead_weight=cap_lead_weight, caption=True)
        elif cap_ground == "none":
            non_ed_weight = bare_face if (italic_display or cap_lead_weight is None) else cap_lead_weight
            add_text(txt_name, cap_text, w / 2.0, base_y, cap_size, fill=lead_fill, weight=non_ed_weight, justify="center",
                     colour_ranges=hi_ranges, colour_fill=colour_fill)
        elif cap_ground == "outline":   # crisp dark outer stroke around white fill, no box
            add_text(txt_name, cap_text, w / 2.0, base_y, cap_size, justify="center",
                     colour_ranges=hi_ranges, colour_fill=colour_fill,
                     stroke_fill="#0a0b0f", stroke_width=max(4.0, round(6 * sc, 1)))
        else:
            add_text(txt_name, cap_text, w / 2.0, base_y, cap_size, justify="center",
                     colour_ranges=hi_ranges, colour_fill=colour_fill)
        if cap_ground != "box" and not light_surface:
            soften(txt_name)

        # how the words move
        if cap_motion == "editorial":   # rise into focus word by word, live with the shot, leave upward softly
            animate_words(txt_name, ct0, **words)
            live(txt_name, ct0, ct1, grow=0.015, drift=4 * sc, leave=12 * sc, out=out)
            add("effect.apply", effect="Gaussian Blur", layers=[txt_name])
            blur_eff_idx = 1 if (cap_ground == "box" or light_surface) else 2
            expr(txt_name, f"effects/#{blur_eff_idx}/blurriness",
                 f"{6 * sc:.1f}*ei((time-{ct1 - out:.4f})/{out:.4f})")
            if keys:
                underline(txt_name, cap_text, keys, base_y, cap_size, land - 0.15, ct1, out, seen,
                          lead_weight=cap_lead_weight, lead_size=cap_lead_size)
        elif cap_motion == "kinetic":   # snap up word by word; each stressed word pops past its size and settles
            animate_words(txt_name, ct0, rise=18 * sc, blur=0, stagger=stagger, dur=dur, word_starts=word_starts)
            hot = sorted({_word_index(cap_text, a) for a, _ in hi_ranges})
            if hot:
                a2 = "text/animators/animator#2"
                add("prop.set", layer=txt_name, path="text/moreOptions/anchorGrouping", value=1)   # a word scales whole
                add("layer.addTextAnimator", layer=txt_name, properties=["scale"])
                add("layer.addTextSelector", layer=txt_name, animator=2, kind="expression")
                add("prop.set", layer=txt_name, path=f"{a2}/properties/scale", value=[72, 72, 100])
                add("prop.set", layer=txt_name, path=f"{a2}/selectors/expressionSelector/basedOn", value=2)
                if word_starts:
                    ts_js = json.dumps([round(float(s), 4) for s in word_starts])
                    expr(txt_name, f"{a2}/selectors/expressionSelector/amount",
                         f"var a=0, ts={ts_js}; if({json.dumps(hot)}.indexOf(textIndex)>=0){{"
                         f"var wt=ts[Math.min(Math.max(textIndex-1,0),ts.length-1)]; "
                         f"var x=cl((time-wt)/0.42)-1; a=-100*(3.6*x*x*x+2.6*x*x);}} [a,a,a]")
                else:
                    expr(txt_name, f"{a2}/selectors/expressionSelector/amount",
                         f"var a=0; if({json.dumps(hot)}.indexOf(textIndex)>=0){{"
                         f"var x=cl((time-{ct0:.4f}-(textIndex-1)*{stagger:.4f})/0.42)-1; a=-100*(3.6*x*x*x+2.6*x*x);}} [a,a,a]")
        elif cap_ground == "none":   # calm: one plain fade in and out
            expr(txt_name, "transform/opacity", f"100*Math.min(io((time-{ct0:.4f})/{fade:.4f}),1-io((time-{ct1 - fade:.4f})/{fade:.4f}))")

        if cap_ground == "box":
            expr(box_name, "contents/group/contents/rect/size", f'var r=thisComp.layer("{txt_name}").sourceRectAtTime({seen},false); [Math.min(r.width+{pad_box},{w - round(40 * sc)}), {box_h}]')
            expr(box_name, "transform/scale", f"var s=100*(0.92+0.08*eo((time-{ct0:.4f})/0.14)); [s,s]")
            if out:
                expr(box_name, "transform/opacity", f"100*(1-io((time-{ct1 - out:.4f})/{out:.4f}))")
            span(box_name, ct0, ct1)
        _wire_stress_chips(with_fade=cap_ground == "none", with_pop=cap_ground == "box")
        span(txt_name, ct0, ct1)

    # 7. Motion blur on moving layers only (captions stay razor-sharp)
    add("comp.setSwitch", switch="motionBlur", value=True)
    if moving:
        add("layer.setSwitch", layers=moving, switch="motionBlur", value=True)

    return cmds


def _resolve_audio_path(timeline: dict) -> Path | None:
    audio_ref = timeline.get("audio") or timeline.get("audio_path")
    if audio_ref is None and isinstance(timeline.get("tracks"), dict):
        audio_ref = timeline["tracks"].get("audio")
    if isinstance(audio_ref, dict):
        audio_ref = audio_ref.get("mix_file") or audio_ref.get("voice_file") or audio_ref.get("music_file")
    resolved = _resolve_media_path(audio_ref, timeline)
    if not resolved:
        return None
    p = Path(resolved)
    return p if p.is_file() else None


def _encode_final(
    silent_mp4: Path,
    audio_path: Path | None,
    out_mp4: Path,
    timeline: dict,
    *,
    range_s: tuple[float, float] | None = None,
    graph: str | None = None,
    over: list[Path] | None = None,
    skip: int = 0,
) -> None:
    """The finished file: the timeline's length in whole frames (an engine may draw one frame more,
    which would move every later chapter of an episode off its voice), with the audio when there is one.
    When `range_s=(s0, s1)` is provided for fast partial previews, slices the audio track to `[s0, s1]`.
    `graph` is a filter from the drawn picture `[0:v]` to the film's own `[v]` (motion blur), and
    `over` are the clips that it lays over that picture, `[1:v]` and on. `skip` drops the first frames of a
    picture that needs no graph."""
    _, _, fps = _canvas_dims(timeline)
    if range_s is not None:
        span_s = max(0.05, float(range_s[1]) - float(range_s[0]))
        frames = ["-frames:v", str(max(1, round(span_s * fps)))]
        audio_trim = ["-ss", f"{max(0.0, float(range_s[0])):.4f}", "-t", f"{span_s:.4f}"]
    else:
        frames = ["-frames:v", str(round(_timeline_duration(timeline) * fps))]
        audio_trim = []
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    drawn, colour, limit = ["-map", "0:v:0"], [], {}
    if graph:
        drawn = ["-filter_complex", graph, "-map", "[v]"]
        colour = ["-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                  "-r", str(fps)]
        limit = {"timeout": RENDER_S * 4}
    elif skip:
        drawn += ["-vf", f"trim=start_frame={skip},setpts=PTS-STARTPTS"]
    clips = [arg for clip in over or () for arg in ("-i", str(clip))]
    if audio_path is not None:
        _run_ffmpeg([
            "-y", "-v", "error", "-i", str(silent_mp4), *clips, *audio_trim, "-i", str(audio_path),
            *drawn, "-map", f"{1 + len(over or ())}:a:0", *frames, *colour,
            "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "256k", "-ar", str(audio_adapter.SR),
            "-shortest", "-movflags", "+faststart", str(out_mp4),
        ], **limit)
    else:
        _run_ffmpeg([
            "-y", "-v", "error", "-i", str(silent_mp4), *clips, *(drawn if graph or skip else []), *frames, *colour,
            "-an", "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(out_mp4),
        ], **limit)


def render_effectcraft(timeline: dict, work_dir: Path, out_mp4: Path) -> dict:
    """Build EffectCraft commands, render silent picture with bundled kit fonts, and mux audio."""
    work = Path(work_dir).resolve()
    out = Path(out_mp4).resolve()
    work.mkdir(parents=True, exist_ok=True)
    out.parent.mkdir(parents=True, exist_ok=True)

    cmds = build_effectcraft_commands(timeline)
    commands_path = work / "commands.json"
    project_path = work / "film.ecproj"
    silent_mp4 = work / "picture.mp4"
    comp_name = str(timeline.get("name") or "Film")

    commands_path.write_text(json.dumps(cmds, indent=2, ensure_ascii=False))

    build_proc = _run_effectcraft(
        ["run", "--commands", str(commands_path), "--empty", "--save-as", str(project_path)],
        cwd=work,
    )
    if build_proc.returncode != 0:
        raise EngineError(
            f"{EFFECTCRAFT_TOOL} run failed: {(build_proc.stdout + build_proc.stderr).strip()[-600:]}",
            "Check commands.json and kit font shelf.",
        )

    render_proc = _run_effectcraft(
        [
            "render", "--comp", comp_name, "--out", str(silent_mp4),
            "--format", "h264", "--bitrate", str(PICTURE_KBPS), "--audio", "off",
            "--project", str(project_path),
        ],
        cwd=work,
    )
    if render_proc.returncode != 0:
        raise EngineError(
            f"{EFFECTCRAFT_TOOL} render failed: {(render_proc.stdout + render_proc.stderr).strip()[-600:]}",
            "Verify project layers and retry, or fall back to HyperFrames.",
        )

    _encode_final(silent_mp4, _resolve_audio_path(timeline), out, timeline)
    silent_mp4.unlink(missing_ok=True)
    shutil.rmtree(work / "scenes", ignore_errors=True)
    return {
        "engine": "effectcraft",
        "version": EFFECTCRAFT_VERSION,
        "file": str(out),
        "commands_file": str(commands_path),
        "project_file": str(project_path),
        "bytes": out.stat().st_size if out.is_file() else 0,
    }


_SVG_ICONS: dict[str, tuple[str, str]] = {
    # icon_name: (default_color, inner_svg_markup_24x24)
    "video": (
        "#ef6347",
        '<rect x="2" y="6" width="14" height="12" rx="2.6" fill="currentColor"/>'
        '<path d="M16 10.2l5.2-3.1A1 1 0 0 1 22.7 8v8a1 1 0 0 1-1.5.9L16 13.8v-3.6z" fill="currentColor"/>',
    ),
    "scissors": (
        "#5b8def",
        '<circle cx="6.5" cy="6.5" r="3" fill="none" stroke="currentColor" stroke-width="2.2"/>'
        '<circle cx="6.5" cy="17.5" r="3" fill="none" stroke="currentColor" stroke-width="2.2"/>'
        '<path d="M20 4.5L8.6 15.2M14.2 14.2L20 19.5M8.6 8.8L12.1 12" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/>',
    ),
    "image": (
        "#29c76f",
        '<rect x="3" y="4" width="18" height="16" rx="3" fill="none" stroke="currentColor" stroke-width="2.1"/>'
        '<circle cx="8.5" cy="9.5" r="1.6" fill="currentColor"/>'
        '<path d="M21 15.5l-4.5-4.5-6.5 6.5M14 14l-2.5-2.5L5 18" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "chart": (
        "#5b8def",
        '<path d="M4 19h16M7 16V11M12 16V6M17 16V9" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"/>',
    ),
    "spark": (
        "#f59e0b",
        '<path d="M12 2.5l2.2 6.8 6.8 2.2-6.8 2.2L12 20.5l-2.2-6.8L3 11.5l6.8-2.2L12 2.5z" fill="currentColor"/>',
    ),
    "layers": (
        "#a78bfa",
        '<path d="M12 3l9 4.8-9 4.8-9-4.8L12 3z" fill="currentColor" opacity="0.9"/>'
        '<path d="M3 12.6l9 4.8 9-4.8M3 16.8l9 4.8 9-4.8" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "check": (
        "#29c76f",
        '<circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2.1"/>'
        '<path d="M8 12.3l2.7 2.7L16.3 9.4" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "bolt": (
        "#f59e0b",
        '<path d="M13 2L4.5 13.5h6L9.5 22l9.5-11.5h-6L13 2z" fill="currentColor"/>',
    ),
    "mic": (
        "#ef6347",
        '<rect x="9" y="3" width="6" height="11" rx="3" fill="currentColor"/>'
        '<path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3.5M8.5 21.5h7" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round"/>',
    ),
    "globe": (
        "#5b8def",
        '<circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2.1"/>'
        '<ellipse cx="12" cy="12" rx="4" ry="9" fill="none" stroke="currentColor" stroke-width="1.9"/>'
        '<path d="M3.5 9h17M3.5 15h17" fill="none" stroke="currentColor" stroke-width="1.9"/>',
    ),
    "code": (
        "#a78bfa",
        '<path d="M8.5 7.5L4 12l4.5 4.5M15.5 7.5L20 12l-4.5 4.5M13.5 5.5l-3 13" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "shield": (
        "#29c76f",
        '<path d="M12 3l7.5 3v5.5c0 4.8-3.2 8.2-7.5 9.8-4.3-1.6-7.5-5-7.5-9.8V6L12 3z" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linejoin="round"/>'
        '<path d="M9 12.2l2 2 4.2-4.2" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "play": (
        "#ef6347",
        '<polygon points="7,4.5 20,12 7,19.5" fill="currentColor"/>',
    ),
}


_TRAILING_EM_PUNCT_RE = re.compile(r"^([.,!?:;]+)(.*)$", re.S)


def _render_marked_html(text: str) -> str:
    """Render `*marked*` phrases as `<em class="serif-em">...</em>` with strict HTML escaping.

    Pulls immediately trailing punctuation (e.g. `. , ! ? : ;`) inside the italic span so
    headlines like `'Hear the full *episode*.'` have no visual gap before an upright stop.
    Converts explicit newline breaks (`\\n`) to `<br/>` so written balanced two-line breaks render faithfully.
    """
    def _esc_br(chunk: str) -> str:
        return html.escape(chunk).replace("\r\n", "\n").replace("\n", "<br/>")

    raw = str(text or "")
    parts = re.split(r"(\*[^*]+\*)", raw)
    out: list[str] = []
    i = 0
    while i < len(parts):
        part = parts[i]
        if len(part) >= 3 and part.startswith("*") and part.endswith("*"):
            inner = part[1:-1]
            if i + 1 < len(parts):
                m = _TRAILING_EM_PUNCT_RE.match(parts[i + 1])
                if m:
                    inner += m.group(1)
                    parts[i + 1] = m.group(2)
            out.append(f'<em class="serif-em">{_esc_br(inner)}</em>')
        else:
            out.append(_esc_br(part))
        i += 1
    return "".join(out)


def _render_icon_svg(icon_name: str, color_override: str | None = None) -> str:
    key = str(icon_name or "spark").strip().lower()
    default_col, inner = _SVG_ICONS.get(key, _SVG_ICONS["spark"])
    col = html.escape(str(color_override or default_col))
    return f'<svg class="card-icon" viewBox="0 0 24 24" style="color:{col}" aria-hidden="true">{inner}</svg>'


def _kept_in_sight(src: Path, focus: list[float], box: tuple[float, float]) -> str:
    """The CSS `object-position` of a clip that fills `box` with the point `focus` of its picture in sight; empty when
    the clip cannot be read."""
    clip = footage.shown(src)
    return footage.crop_position(focus, clip["width"] / clip["height"], box) if clip else ""


def _card_moves(framing: list[dict], talk_end: float) -> tuple[str, list[dict]]:
    """The presenter card's look at the start, and its moves: `full` fills the frame, `off` hides the card, and between
    spans it sits in the card. A move plays over the look that shows the most scene (off, then card, never full), so
    the stage beside the card never stands empty while it grows or shrinks."""
    looks, at = [], 0.0
    for span in framing:
        if span["start"] >= talk_end - 0.05:
            break   # a move to what comes after the film would be seen at its end
        if span["start"] > at + 0.05:
            looks.append((at, span["start"], "card"))
        looks.append((span["start"], span["end"], span["presenter"]))
        at = span["end"]
    if at < talk_end - 0.05:   # a span to the end stays: the end sheet covers it
        looks.append((at, talk_end, "card"))
    rank, moves = {"full": 0, "card": 1, "off": 2}, []
    for (t0, t, a), (_, t1, b) in zip(looks, looks[1:]):
        if a != b:
            # finish card->off fades before the `off` cutaway begins so two presenters never overlap
            before = rank[a] > rank[b] or b == "off"
            s = min(0.6 if "full" in (a, b) else 0.35, ((t - t0) if before else (t1 - t)) / 2)
            moves.append({"at": round(t - s if before else t, 4), "from": a, "to": b, "s": round(s, 4)})
    return (looks[0][2] if looks else "card"), moves


def _srgb_rel_lum_rgb(r: float, g: float, b: float) -> float:
    def _lin(ch: float) -> float:
        return ch / 12.92 if ch <= 0.03928 else ((ch + 0.055) / 1.055) ** 2.4
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def _srgb_rel_lum_hex(hex_color: str) -> float | None:
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6:
        return None
    try:
        r, g, b = (int(raw[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return None
    return _srgb_rel_lum_rgb(r, g, b)


def _wcag_contrast_ratio(lum_a: float, lum_b: float) -> float:
    hi, lo = max(lum_a, lum_b), min(lum_a, lum_b)
    return (hi + 0.05) / (lo + 0.05)


def _auto_on_accent(accent_hex: str) -> str:
    lum = _srgb_rel_lum_hex(accent_hex)
    if lum is None:
        return "#ffffff"
    # Use crisp dark ink only on genuinely bright accents (gold, yellow, mint, light pastel);
    # keep crisp white bold text on saturated mid/deep brand colours (crimson red, cobalt, emerald).
    return "#0c0d10" if lum >= 0.34 else "#ffffff"


def _vivid_dark_highlight(hex_color: str, *, bg_hex: str = "#0c0d10", min_contrast: float = 5.5) -> str:
    """Derive a crisp, luminous highlight colour on dark backgrounds with WCAG luminance protection.

    Preserves vivid hue saturation for naturally bright colours (e.g. gold `#d99b26`), while lifting
    deep low-luminance reds/blues/greens (e.g. `#f52124` on dark navy) until contrast reaches
    `>= min_contrast` so italic keywords stay legible through 4:2:0 video compression.
    """
    import colorsys
    raw = str(hex_color or "#e86f51").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(c * 2 for c in raw)
    if len(raw) != 6:
        return "#ffd84d"
    try:
        r, g, b = (int(raw[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return "#ffd84d"
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s > 0.12:
        s = max(s, 0.80)
    v = max(v, 0.98)
    nr, ng, nb = colorsys.hsv_to_rgb(h, min(1.0, s), min(1.0, v))
    bg_lum = _srgb_rel_lum_hex(bg_hex)
    ref_lum = bg_lum if (bg_lum is not None and bg_lum < 0.15) else 0.019
    for _ in range(16):
        if _wcag_contrast_ratio(_srgb_rel_lum_rgb(nr, ng, nb), ref_lum) >= float(min_contrast):
            break
        nr = nr + (1.0 - nr) * 0.09
        ng = ng + (1.0 - ng) * 0.09
        nb = nb + (1.0 - nb) * 0.09
    return f"#{round(nr * 255):02x}{round(ng * 255):02x}{round(nb * 255):02x}"


def _stage_media_file(src: Path | str, dst: Path) -> None:
    """Stage a media asset into a HyperFrames comp folder without duplicating bytes on disk when possible.

    Prefers a POSIX hardlink (`os.link`, which looks like a normal file to HyperFrames and never trips
    symlink guards) and falls back to `shutil.copy2` across filesystems or restricted mounts. A photo is staged
    without what a phone wrote beside it: the second picture in it for an HDR screen stops the render on ffmpeg 9.
    """
    src_path = Path(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink(missing_ok=True)
    if src_path.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
        blob = src_path.read_bytes()
        try:
            clean = personal.picture(blob)
        except personal.Unreadable:
            clean = blob   # it stays on this machine, and the page shows what it can
        if clean != blob:
            dst.write_bytes(clean)
            return
    try:
        os.link(src_path, dst)
    except OSError:
        shutil.copy2(src_path, dst)


def _stage_widget_classes(beat: dict, beats: list[dict], *, bare: bool, portrait: bool = False) -> str:
    """Fill an otherwise empty frame. Preserve overlays, presenters, scenes and split layouts."""
    if not bare or beat.get("placement") not in (None, "", "room", "full", "cover", "stage"):
        return ""
    slug = beat.get("widget")
    settings = beat.get("widget_vars") or {}
    if slug == "stacked-hook-box":
        lines = settings.get("lines")
        line = lines[0] if isinstance(lines, list) and len(lines) == 1 else lines
        # A single pictograph can be the subject. Keep the regular cap on captions.
        if (isinstance(line, str) and re.fullmatch(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]\uFE0F?", line.strip())
                and float(settings.get("size_vmin", 6.1)) > 11):
            return " oc-symbol"
        return ""
    if slug == "kinetic-type-swap" and settings.get("mode") != "spotlight":
        return ""
    full = ("product-stage", "kinetic-type-swap", "depth-card-stack", "split-before-after")
    portrait_only = portrait and slug in (
        "glass-title", "stat-counter-roll", "bar-chart-race", "ai-chat-exchange", "ranking-board",
    )
    if slug not in full and not portrait_only:
        return ""

    def span(item):
        start = float(item.get("t0", item.get("start", 0)))
        return start, float(item.get("t1", item.get("end", start + 2)))

    start, end = span(beat)
    overlay = False
    for other in beats:
        if other is beat:
            continue
        left, right = span(other)
        if right <= start or end <= left:
            continue
        if portrait_only or other.get("scene") or other.get("widget") in full:
            return ""
        overlay = True
    return " oc-solo has-overlay" if overlay else " oc-solo"


def _widget_sequences(beats: list[dict], stages: dict[int, str]) -> dict[int, tuple[float, float]]:
    """Link only consecutive, unobstructed portrait text Layouts. Keep the authored beat order."""
    eligible = {"glass-title", "stat-counter-roll", "kinetic-type-swap",
                "bar-chart-race", "ai-chat-exchange", "ranking-board", "split-before-after"}
    shots = []
    for i, stage in stages.items():
        beat = beats[i]
        if stage != " oc-solo" or beat["widget"] not in eligible or beat.get("z_layer"):
            continue
        start = float(beat.get("t0", beat.get("start", 0)))
        end = float(beat.get("t1", beat.get("end", start + 2)))
        if end > start:
            shots.append((start, end, i))
    shots.sort()
    runs: dict[int, tuple[float, float]] = {}
    first = 0
    for j, (_, end, _) in enumerate(shots):
        if j + 1 < len(shots) and abs(shots[j + 1][0] - end) < 1e-9:
            continue
        if first < j:
            for _, _, index in shots[first:j + 1]:
                runs[index] = (shots[first][0], end)
        first = j + 1
    return runs


# One moving field spans an entire sequence. Individual widgets keep their own type,
# authored timing, and hit areas. Unlinked shots retain their original backgrounds.
_SEQUENCE_CSS = """
      .beat[data-sequence] > [data-widget] { background: transparent; }
      .beat[data-sequence] > [data-widget]::before,
      .beat[data-sequence] > [data-widget]::after,
      .beat[data-sequence] .w-kts-progress:not(:has(i + i)) { display: none; }
      .oc-field {
        --light: color-mix(in srgb, var(--hi-dark) 82%, var(--paper));
        --turn: calc(13deg * var(--seconds) + 38deg * var(--turns));
        position: absolute; inset: 0; z-index: 2; pointer-events: none; overflow: hidden;
        background:
          radial-gradient(ellipse 90% 62% at 74% 100%, color-mix(in srgb, var(--accent) 24%, transparent), transparent),
          linear-gradient(148deg, var(--base), var(--ink) 45%, var(--base));
      }
      .oc-field::before, .oc-field::after {
        content: "";
        position: absolute; width: 148%; aspect-ratio: 1; border-radius: 50%;
        border: .28vmin solid color-mix(in srgb, var(--light) 72%, transparent);
        box-shadow: 0 0 14vmin color-mix(in srgb, var(--accent) 20%, transparent);
        background:
          repeating-radial-gradient(closest-side, transparent 0 2.2%, color-mix(in srgb, var(--paper) 18%, transparent) 2.25% 2.44%),
          conic-gradient(from 0deg, var(--light), var(--accent) 6%, var(--ink) 23%, var(--base) 33%,
            var(--accent) 46%, var(--light) 50%, var(--accent) 56%, var(--ink) 72%, var(--base) 82%, var(--light));
      }
      .oc-field::before {
        right: -64%; bottom: 89%; opacity: .62;
        transform: translateX(calc(14% * sin(var(--turn)))) rotate(calc(42deg - var(--turn)));
      }
      .oc-field::after {
        left: -24%; top: 76%;
        transform: translate(calc(-15% * cos(var(--turn))), calc(-4% * sin(var(--turn)))) rotate(calc(var(--turn) - 28deg));
      }
      .beat[data-sequence] .w-kinetic-type-swap.is-spotlight { padding: var(--flow-room); }
      .beat[data-sequence] .w-kts-word { white-space: pre-line; }
      .beat[data-sequence] .w-kts-progress {
        top: 72%;
        background: radial-gradient(closest-side, transparent 99.2%,
          color-mix(in srgb, var(--paper) 44%, transparent) 99.4% 99.7%, transparent 99.9%);
      }
      .beat[data-sequence] .w-kts-progress::before { display: none; }
      .beat[data-sequence] .oc-line {
        translate: 0 calc(var(--carry-y, 0px) + var(--glide-y, 0px));
        clip-path: inset(calc(var(--trim-top, 0%) - .1em) -.14em calc(var(--trim-bottom, 0%) - .1em));
      }
"""


_SEQUENCE_SCRIPT = """
        const connected = Array.from(document.querySelectorAll(".beat[data-sequence]"))
          .sort((a, b) => +a.dataset.t0 - +b.dataset.t0);
        const safeBox = JSON.parse(document.getElementById("timeline-data").textContent).canvas?.safe;
        let field, cuts;
        connected.forEach((el, index) => {
          const [start, end] = el.dataset.sequence.split(" ").map(Number);
          const at = +el.dataset.t0, until = +el.dataset.t1;
          if (at === start) {
            field = document.createElement("div");
            field.className = "oc-field";
            el.parentNode.insertBefore(field, el.parentNode.querySelector(".beat"));
            cuts = 0;
            OpenClipsTimeline.set(field, { opacity: 0, "--turns": 0, "--seconds": 0 });
            tl.set(field, { opacity: 1 }, start);
            tl.fromTo(field, { "--seconds": 0 }, { "--seconds": end - start,
              duration: end - start, ease: "none", immediateRender: false }, start);
            if (end < +el.parentNode.dataset.duration) tl.set(field, { opacity: 0 }, end);
          } else {
            // The arc is fastest at the cut. Never let two neighbouring turns overlap.
            const half = Math.min(.43, .38 * (until - at), .38 * (at - +connected[index - 1].dataset.t0));
            tl.fromTo(field, { "--turns": cuts }, { "--turns": ++cuts,
              duration: 2 * half, ease: "sine.inOut", immediateRender: false }, at - half);
          }
          const w = el.clientWidth, h = el.clientHeight;
          const [l, t, r, b] = safeBox || [0, 0, w, h];
          const room = [Math.max(t, h * .136), Math.max(w - r, w * .092),
            Math.max(h - b, h * .22), Math.max(l, w * .092)];
          el.style.setProperty("--flow-room", room.map(n => n + "px").join(" "));
        });
        function stageSequenceCopy() {
          // Where two titles have a caption below them, hand off that bar at
          // the same centre line. The text switches exactly on its own beat.
          const captions = new Map();
          let last;
          connected.forEach(el => {
            const bar = el.querySelector(".w-scr-caption, .w-gt-subline");
            if (!bar) { last = null; return; }
            const center = bar.offsetTop + bar.offsetHeight / 2;
            const pad = parseFloat(getComputedStyle(bar.parentNode).paddingBottom);
            const limit = el.clientHeight - pad - bar.offsetHeight / 2;
            const current = {center, limit, end: +el.dataset.t1};
            if (last && last.end === +el.dataset.t0) {
              const target = Math.max(last.center, center);
              // Skip a handoff when it would put the two lines too close.
              if (target <= Math.min(limit, last.limit)) {
                current.arrive = target - center;
                last.leave = target - last.center;
              }
            }
            captions.set(bar, current);
            last = current;
          });
          connected.forEach(el => {
            const [start, end] = el.dataset.sequence.split(" ").map(Number);
            const at = +el.dataset.t0, until = +el.dataset.t1;
            const shot = el.firstElementChild, edge = el.clientWidth;
            const style = getComputedStyle(shot);
            const blocks = Array.from(shot.children).filter(n => !n.matches(".w-kts-progress"));
            const top = parseFloat(style.paddingTop), bottom = el.clientHeight - parseFloat(style.paddingBottom);
            // Font ascenders and descenders can extend beyond a tight line box.
            // Include them when bounding the travel, even for scaled snapshots.
            const host = el.getBoundingClientRect(), scale = el.clientHeight / host.height;
            const range = document.createRange();
            range.setStartBefore(blocks[0]);
            range.setEndAfter(blocks.at(-1));
            const glyphs = range.getBoundingClientRect();
            const up = Math.max(0, Math.min(blocks[0].offsetTop, (glyphs.top - host.top) * scale) - top - 2);
            const down = Math.max(0, bottom - 2 - Math.max((glyphs.bottom - host.top) * scale,
              blocks.at(-1).offsetTop + blocks.at(-1).offsetHeight));
            const linkedBar = captions.get(blocks.at(-1));
            const space = linkedBar?.arrive != null ? parseFloat(style.rowGap) * .76 : down;
            // Groups always advance in reading order. One bounded glide carries the
            // reading beat. Always retain at least one complete headline line.
            // Never split a figure, its unit, or a link into moving glyphs.
            function travel(node, pos, a = at, b = until) {
              const span = b - a;
              if (span <= 0) return;
              const enter = Math.min(.46, span * .30), leave = Math.min(.31, span * .22);
              const drift = Math.min(up * .24, down * .24, edge * .017);
              const bar = captions.get(node);
              const from = bar?.arrive != null ? bar.arrive - drift :
                Math.min(space - drift, down - drift, edge * (.07 + .035 * pos) * (a === start ? .42 : 1));
              const to = bar?.leave != null ? -bar.leave - drift :
                Math.min(up - drift, edge * (.105 - .035 * pos) * leave / enter);
              let trim = "0%";
              if (!/[0-9/@]/.test(node.textContent)) {
                if (node.matches(".w-gt-top, .w-scr-kicker, .w-kts-kicker, .w-kts-suffix")) trim = "96%";
                if (node.matches(".w-gt-headline, .w-kts-word")) {
                  const lines = Math.round(node.offsetHeight / parseFloat(getComputedStyle(node).lineHeight));
                  if (lines >= 2) trim = 100 / lines + "%";
                }
              }
              node.classList.add("oc-line");
              const initial = { "--carry-y": from + "px", "--trim-bottom": a > start ? trim : "0%" };
              OpenClipsTimeline.set(node, { ...initial, "--glide-y": drift + "px", "--trim-top": "0%" });
              tl.fromTo(node, initial, { "--carry-y": "0px", "--trim-bottom": "0%",
                duration: enter, ease: "power2.out", immediateRender: false }, a);
              tl.fromTo(node, { "--glide-y": drift + "px" }, { "--glide-y": -drift + "px",
                duration: span, ease: "sine.inOut", immediateRender: false }, a);
              if (b < end) tl.fromTo(node, { "--carry-y": "0px", "--trim-top": "0%" },
                { "--carry-y": -to + "px", "--trim-top": trim,
                  duration: leave, ease: "power2.in", immediateRender: false }, b - leave);
            }
            blocks.forEach((node, i) => {
              const pos = i / Math.max(1, blocks.length - 1);
              if (node.matches(".w-kts-stack")) {
                const cues = Array.from(node.children).sort((a, b) => +a.dataset.revealAt - +b.dataset.revealAt);
                cues.forEach((word, j) => travel(word, pos, +word.dataset.revealAt,
                  j + 1 < cues.length ? +cues[j + 1].dataset.revealAt : until));
              } else {
                travel(node, pos);
              }
            });
            // Messages and ranks keep their own reveal clocks. The mask is local
            // to each row, so a late item never slides over earlier copy.
            shot.querySelectorAll(".w-rb-row, .w-ace-msg").forEach(row => {
              const time = +row.dataset.revealAt;
              const intro = { "--trim-bottom": "115%", "--carry-y": Math.min(edge * .014, down * .13) + "px" };
              row.classList.add("oc-line");
              OpenClipsTimeline.set(row, { ...intro, "--glide-y": "0px", opacity: 0 });
              tl.set(row, { opacity: 1 }, time);
              tl.fromTo(row, intro, { "--trim-bottom": "0%", "--carry-y": "0px",
                duration: Math.min(.36, Math.max(0, until - time) * .38),
                ease: "power2.out", immediateRender: false }, time);
            });
          });
        }
        """


def _build_hyperframes_html(timeline: dict, *, comp_dir: Path | None = None) -> str:
    w, h, fps = _canvas_dims(timeline)
    duration = _timeline_duration(timeline)
    palette = timeline.get("palette") or timeline.get("colours") or timeline.get("colors") or {}
    light_surface = _is_light_surface(timeline)
    raw_accent = str(palette.get("accent") or "#e86f51")
    raw_ink = str(palette.get("ink") or "#111827")
    raw_paper = str(palette.get("paper") or "#f8fafc")
    accent = html.escape(raw_accent)
    ink = html.escape(raw_ink)
    paper = html.escape(raw_paper)
    on_accent = html.escape(str(palette.get("on_accent") or _auto_on_accent(raw_accent)))
    dark_bg_ref = raw_ink if (not _light(raw_ink)) else "#0c0d10"
    hi_dark = html.escape(str(palette.get("hi_dark") or _vivid_dark_highlight(raw_accent, bg_hex=dark_bg_ref)))
    raw_base = _mix_hex(raw_ink, "#000000", 0.54)
    base = html.escape(raw_base)
    fade_bg_hex = _mix_hex(raw_paper, "#ffffff", 0.14) if light_surface else _mix_hex(raw_base, "#141822", 0.30)
    fade_bg = html.escape(fade_bg_hex)
    lang = html.escape(str(timeline.get("language") or "en"))
    data_json = json.dumps(_without_sound(timeline), ensure_ascii=False).replace("</", "<\\/")

    pres = timeline.get("presenter") if isinstance(timeline.get("presenter"), dict) else {}
    pres_layout = str(pres.get("layout") or timeline.get("presenter_layout") or "").strip().lower()
    avatar_raw = pres.get("source") or timeline.get("avatar_file") or timeline.get("avatar")
    avatar_abs = _resolve_media_path(avatar_raw, timeline) if avatar_raw else None
    matte_abs = _resolve_media_path(pres.get("matte"), timeline) if pres.get("matte") else None
    is_landscape = w >= h
    is_full_presenter = is_landscape and pres_layout in ("full-overlay", "behind-head", "full", "documentary", "full-bleed")
    use_avatar_right = is_landscape and not is_full_presenter and (pres_layout == "avatar-right" or (not pres_layout and bool(avatar_abs)))
    use_full_presenter = is_full_presenter and bool(avatar_abs)

    sight: dict[str, str] = {}   # where the presenter's picture is cropped, in the card and over the whole frame
    media_out = (comp_dir / "media") if comp_dir is not None else None
    raw_end_card = _timeline_end_card(timeline)
    end_mode = _resolve_end_frame_mode(raw_end_card)
    end_frame = raw_end_card if end_mode in ("minimal_overlay", "minimal_subject_aware") else None
    fade_frame = raw_end_card if end_mode in ("fade_black", "kinetic_poster_close") else None
    depth_frame = raw_end_card if end_mode == "depth_reveal_close" else None
    pill_frame = raw_end_card if end_mode == "clean_action_pill" else None
    end_card = raw_end_card if end_mode == "sheet" and isinstance(raw_end_card, dict) and raw_end_card.get("headline") else None
    fade_at = float(fade_frame.get("t0", fade_frame.get("start", max(0.0, duration - 4.0)))) if fade_frame else duration
    fade_dur = float(fade_frame.get("fade_s", FADE_S)) if fade_frame else 0.0
    talk_end = (
        float(end_card.get("t0", end_card.get("start", max(0.0, duration - 4.0))))
        if end_card
        else (fade_at if fade_frame else duration)
    )
    push = float(end_card.get("push_s") or 0.65) if end_card else (fade_dur if fade_frame else 0.0)
    framing = list(pres.get("framing") or ()) if use_avatar_right else []
    start_look, card_moves = _card_moves(framing, talk_end)

    # Copy & embed presenter media: either right-side portrait card (`avatar-right`) or full-bleed (`full-overlay` / `behind-head`)
    avatar_html = ""
    matte_html = ""
    if use_avatar_right or use_full_presenter:
        avatar_rel = ""
        avatar_is_video = False
        if avatar_abs and Path(avatar_abs).is_file():
            ap = Path(avatar_abs)
            avatar_is_video = ap.suffix.lower() in (".mp4", ".mov", ".webm")
            avatar_rel = ap.name
            if media_out is not None:
                media_out.mkdir(parents=True, exist_ok=True)
                dst_name = f"avatar-{ap.name}"
                _stage_media_file(ap, media_out / dst_name)
                avatar_rel = f"media/{dst_name}"
        if avatar_rel:
            esc_av = html.escape(avatar_rel)
            if pres.get("focus") and not matte_abs and (full := _kept_in_sight(Path(avatar_abs), pres["focus"], (w, h))):
                card = _kept_in_sight(Path(avatar_abs), pres["focus"], (w * 0.31, h * 0.81))
                sight = {"card": card, "off": card, "full": full}
            sight_attr = f' style="object-position:{sight[start_look if use_avatar_right else "full"]}"' if sight else ""
            if avatar_is_video:   # timed, so that HyperFrames plays it; muted, because the voice comes from the mix
                media_tag = (f'<video id="presenter-video" class="avatar-media" src="{esc_av}" muted playsinline data-start="0" '
                             f'data-duration="{min(duration, talk_end + push):.4f}" '   # on until the end sheet covers it
                             f'data-media-start="{float(pres.get("offset_s") or 0.0):.4f}"{sight_attr}></video>')
            else:
                media_tag = f'<img class="avatar-media" src="{esc_av}" alt="" />'
        else:
            media_tag = '<div class="avatar-placeholder"></div>'
        if use_full_presenter:
            avatar_html = f'    <div id="presenter-full" class="presenter-full">{media_tag}</div>'
            if matte_abs and Path(matte_abs).is_file():
                mp = Path(matte_abs)
                matte_rel = mp.name
                if media_out is not None:
                    media_out.mkdir(parents=True, exist_ok=True)
                    dst_matte = f"matte-{mp.name}"
                    _stage_media_file(mp, media_out / dst_matte)
                    matte_rel = f"media/{dst_matte}"
                esc_m = html.escape(matte_rel)
                matte_html = (
                    f'    <video id="presenter-matte" class="matte-source" src="{esc_m}" muted playsinline data-start="0" '
                    f'data-duration="{min(duration, talk_end + push):.4f}" data-media-start="{float(pres.get("offset_s") or 0.0):.4f}"></video>\n'
                    f'    <canvas id="fg-matte-canvas" class="fg-matte-canvas" width="{w}" height="{h}"></canvas>'
                )
        else:
            avatar_html = f'    <aside id="avatar-card" class="avatar-card">{media_tag}</aside>'

    split_y_px = _resolve_split_y_px(timeline, h)
    visuals_html = []
    for idx, clip in enumerate(_timeline_clips(timeline)):
        src = _resolve_media_path(clip.get("src") or clip.get("source") or clip.get("file") or clip.get("path"), timeline)
        if not src:
            continue
        src_path = Path(src)
        if not src_path.is_file():
            continue
        t0 = float(clip.get("t0", clip.get("start", 0.0)))
        t1 = float(clip.get("t1", clip.get("end", t0 + float(clip.get("duration", clip.get("duration_s", duration - t0))))))
        if t1 <= t0:
            continue
        if (end_card or fade_frame) and t1 >= talk_end - 0.05:
            v1 = min(duration, max(t1, talk_end + push))
        else:
            v1 = t1
        rel_src = src_path.name
        if media_out is not None:
            media_out.mkdir(parents=True, exist_ok=True)
            dst_name = f"m{idx:02d}-{src_path.name}"
            _stage_media_file(src_path, media_out / dst_name)
            rel_src = f"media/{dst_name}"
        is_img = src_path.suffix.lower() in STILL_EXTS
        esc_src = html.escape(rel_src)

        raw_framing = clip.get("framing")
        vis_framing = raw_framing if isinstance(raw_framing, dict) else {"shape": str(raw_framing or "full").strip().lower()}
        shape_name = str(vis_framing.get("shape") or ("split" if vis_framing.get("split") else "full")).strip().lower()
        raw_card_rect = vis_framing.get("rect") if shape_name == "card" else None
        is_card = shape_name == "card" and isinstance(raw_card_rect, (list, tuple)) and len(raw_card_rect) == 4
        vis_cls = "vis vis-card" if is_card else "vis"
        vis_styles: list[str] = []
        if is_card:
            rx, ry, rw, rh = (float(v) for v in raw_card_rect)
            rad = max(0.0, float(vis_framing.get("radius", 0.0)))
            vis_styles.append(
                f"left:{rx:g}px;top:{ry:g}px;width:{rw:g}px;height:{rh:g}px;right:auto;bottom:auto;border-radius:{rad:g}px"
            )
        elif shape_name == "split":
            vis_styles.append(f"height:{split_y_px}px;bottom:auto")
        vis_style_attr = f' style="{";".join(vis_styles)}"' if vis_styles else ""

        zoom_val = float(vis_framing["zoom"]) if vis_framing.get("zoom") is not None else (
            float(vis_framing["scale"]) if (is_card and vis_framing.get("scale") is not None) else 1.0
        )
        ox = float(vis_framing.get("offset_x_px", 0.0))
        oy = float(vis_framing.get("offset_px", 0.0))
        media_styles: list[str] = []
        if vis_framing.get("focus"):
            box = ((float(raw_card_rect[2]), float(raw_card_rect[3])) if is_card else (w, split_y_px) if shape_name == "split"
                   else (w * 0.535, h * 0.81) if use_avatar_right else (w, h))
            if at := _kept_in_sight(src_path, vis_framing["focus"], box):
                media_styles.append(f"object-position:{at}")
        if abs(zoom_val - 1.0) > 1e-4 or abs(ox) > 1e-4 or abs(oy) > 1e-4:
            media_styles.append(f"transform:translate({ox:.1f}px,{oy:.1f}px) scale({zoom_val:.4f});transform-origin:center center")
        media_style_attr = f' style="{";".join(media_styles)}"' if media_styles else ""

        raw_op = clip.get("opacity")
        try:
            vis_op = max(0.0, min(1.0, float(raw_op))) if raw_op is not None else 1.0
        except (TypeError, ValueError):
            vis_op = 1.0
        vis_kind = "still" if is_img else "video"
        vis_cam = html.escape(str(clip.get("camera") or "").strip().lower())
        hand_attr = ""
        if vis_cam == "handheld":
            held = _hand((float(raw_card_rect[2]), float(raw_card_rect[3])) if is_card else (w, split_y_px) if shape_name == "split"
                         else (w * 0.535, h * 0.81) if use_avatar_right else (w, h), idx)
            hand_attr = f' data-hand="{html.escape(json.dumps(held))}"'
        inner = (f'<img class="vis-media" src="{esc_src}" alt=""{media_style_attr} />' if is_img else
                 f'<video id="vis-{idx}" class="vis-media" src="{esc_src}" muted playsinline data-start="{t0:.4f}" '
                 f'data-duration="{v1 - t0:.4f}" data-media-start="{float(clip.get("in_s") or 0.0):.4f}"{media_style_attr}></video>')
        visuals_html.append(
            f'    <div id="visbox-{idx}" class="{vis_cls}"{vis_style_attr} data-t0="{t0:.4f}" data-t1="{v1:.4f}" '
            f'data-opacity="{vis_op:.3f}" data-kind="{vis_kind}" data-camera="{vis_cam}"{hand_attr}>{inner}</div>'
        )
    hand_js = ("const HAND = " + json.dumps({k: _hand_record()[k] for k in ("fps", "x", "y", "roll")}, separators=(",", ":")) + ";"
               if any(" data-hand=" in one for one in visuals_html) else "")

    joins_html, joins_css = _render_joins(timeline)
    beats_html = []
    widget_css_map: dict[str, str] = {}
    icon_cycle = ("video", "scissors", "image", "chart")
    beats = _timeline_beats(timeline)
    bare = not avatar_raw and not _timeline_clips(timeline)
    stages = {i: _stage_widget_classes(b, beats, bare=bare, portrait=h > w)
              for i, b in enumerate(beats) if b.get("widget")}
    sequences = _widget_sequences(beats, stages) if h > w else {}
    for idx, beat in enumerate(beats):
        bid = html.escape(str(beat.get("id") or f"b{idx}"))
        dev = str(beat.get("device") or "title").strip().lower()
        placement = str(beat.get("placement") or "").strip().lower()
        z_layer = str(beat.get("z_layer") or "").strip().lower()
        over_pres = (
            placement in ("overlay", "full", "cover", "floating", "badge")
            or placement in _TOP_PLACEMENTS
            or placement in _BOTTOM_PLACEMENTS
            or placement in _CENTER_PLACEMENTS
            or z_layer in ("over", "top", "front")
        )
        behind_subj = placement in ("behind-subject", "behind-head", "behind") or z_layer == "behind"
        pos_cls = (
            " pos-behind-subject" if behind_subj else
            (" pos-upper over-presenter" if placement in _TOP_PLACEMENTS else
             (" pos-lower over-presenter" if placement in _BOTTOM_PLACEMENTS else
              (" pos-center over-presenter" if placement in _CENTER_PLACEMENTS else
               (" over-presenter" if over_pres else ""))))
        )
        t0 = float(beat.get("t0", beat.get("start", 0.0)))
        t1 = float(beat.get("t1", beat.get("end", t0 + 2.0)))
        v = beat.get("vars") or beat
        headline_html = _render_marked_html(str(v.get("text") or v.get("headline") or ""))
        body_html = _render_marked_html(str(v.get("body") or ""))
        items = list(v.get("items") or ())

        if beat.get("widget"):
            w_slug = str(beat["widget"]).strip()
            stage = stages[idx]
            linked = ""
            if idx in sequences:
                start, stop = sequences[idx]
                linked = f' data-sequence="{start:.4f} {stop:.4f}"'
            w_markup, w_css = _render_video_widget(w_slug, beat.get("widget_vars") or {}, t0=t0, t1=t1,
                                                  large_symbol=stage == " oc-symbol")
            if w_css and w_slug not in widget_css_map:
                widget_css_map[w_slug] = w_css
            beats_html.append(
                f'    <section id="{bid}" class="beat d-widget w-host-{html.escape(w_slug)}{pos_cls}{stage}" '
                f'data-widget="{html.escape(w_slug)}" data-t0="{t0:.4f}" data-t1="{t1:.4f}"{linked}>{w_markup}</section>'
            )
            continue

        if beat.get("scene"):
            scene_abs = _resolve_media_path(beat["scene"], timeline)
            if comp_dir is not None and scene_abs:
                (comp_dir / "scenes").mkdir(parents=True, exist_ok=True)
                shutil.copy2(scene_abs, comp_dir / "scenes" / f"{bid}.html")
                for media in beat.get("media") or ():
                    found = _resolve_media_path(media["file"] if isinstance(media, dict) else media, timeline)
                    if found and media_out is not None:
                        media_out.mkdir(parents=True, exist_ok=True)
                        _stage_media_file(found, media_out / Path(found).name)
            until = min(duration, talk_end + push) if (end_card or fade_frame) and t1 >= talk_end - 0.05 else t1   # on until the end sheet/fade covers it
            scene_cls = "scene-host over-presenter" if over_pres else "scene-host"
            beats_html.append(
                f'    <div id="{bid}" class="{scene_cls}" data-composition-id="{bid}" data-composition-src="scenes/{bid}.html" '
                f'data-start="{t0:.4f}" data-duration="{until - t0:.4f}" data-width="{w}" data-height="{h}"'
                + (f' data-clock-map="{html.escape(json.dumps(beat["clock"]))}"' if beat.get("clock") else "") + '></div>'
            )
        elif dev in ("floating", "badge", "svg") or beat.get("svg"):
            svg_markup = str(beat.get("svg") or v.get("svg") or "").strip()
            kicker_txt = html.escape(str(v.get("kicker") or v.get("label") or ""))
            val_txt = html.escape(str(v.get("value") or ""))
            pos_styles: list[str] = []
            if beat.get("x") is not None:
                xv = beat["x"]
                pos_styles.append(f"left:{xv}px" if isinstance(xv, (int, float)) and float(xv) > 1.0 else f"left:{float(xv) * 100:.1f}%")
            if beat.get("y") is not None:
                yv = beat["y"]
                pos_styles.append(f"top:{yv}px" if isinstance(yv, (int, float)) and float(yv) > 1.0 else f"top:{float(yv) * 100:.1f}%")
            style_attr = f' style="{";".join(pos_styles)}"' if pos_styles else ""
            badge_inner = svg_markup if svg_markup.startswith("<svg") else (
                f'<div class="floating-pill">'
                f'{f"<span class=floating-kicker>{kicker_txt}</span>" if kicker_txt else ""}'
                f'{f"<strong class=floating-val>{val_txt}</strong>" if val_txt else ""}'
                f'{f"<span class=floating-text>{headline_html}</span>" if headline_html else ""}'
                f'</div>'
            )
            beats_html.append(
                f'    <section id="{bid}" class="beat d-floating over-presenter{pos_cls}"{style_attr} data-t0="{t0:.4f}" data-t1="{t1:.4f}">{badge_inner}</section>'
            )
        elif behind_subj:
            b_font = html.escape(str(beat.get("font") or "Oswald"))
            b_px = int(beat.get("size_px") or round(min(w, h) * 0.20))
            beats_html.append(
                f'    <section id="{bid}" class="beat d-behind pos-behind-subject" data-t0="{t0:.4f}" data-t1="{t1:.4f}">'
                f'<div class="behind-word" style="font-family:&quot;{b_font}&quot;, &quot;Inter&quot;, sans-serif;font-size:{b_px}px">{headline_html}</div>'
                f'</section>'
            )
        elif dev in ("cards", "card"):
            tiles: list[str] = []
            for j, it in enumerate(items[:4]):
                if isinstance(it, dict):
                    icon_name = str(it.get("icon") or icon_cycle[j % len(icon_cycle)])
                    icon_col = it.get("color")
                    label = html.escape(str(it.get("label") or it.get("title") or it.get("text") or ""))
                    sub = html.escape(str(it.get("sub") or it.get("value") or ""))
                else:
                    icon_name = icon_cycle[j % len(icon_cycle)]
                    icon_col = None
                    label = html.escape(str(it))
                    sub = ""
                svg = _render_icon_svg(icon_name, icon_col)
                sub_tag = f'<div class="icon-tile-sub">{sub}</div>' if sub else ""
                tiles.append(
                    f'<div class="icon-tile">{svg}<div class="icon-tile-label">{label}</div>{sub_tag}</div>'
                )
            cols = max(1, min(4, len(tiles) or 3))
            inner = (
                f'<div class="mg-stage">'
                f'<h1 class="mg-headline">{headline_html}</h1>'
                f'{f"<p class=mg-body>{body_html}</p>" if body_html else ""}'
                f'<div class="icon-grid" style="--cols:{cols}">{"".join(tiles)}</div>'
                f'</div>'
            )
            beats_html.append(
                f'    <section id="{bid}" class="beat d-cards{pos_cls}" data-t0="{t0:.4f}" data-t1="{t1:.4f}">{inner}</section>'
            )
        elif dev == "screen":
            rows_html = []
            for it in items[:4]:
                lbl = html.escape(str(it.get("label") or it.get("text") or it) if isinstance(it, dict) else str(it))
                val = html.escape(str(it.get("value") or "")) if isinstance(it, dict) and it.get("value") else ""
                val_tag = f'<span class="ui-row-val">{val}</span>' if val else ""
                rows_html.append(f'<div class="ui-row"><span class="ui-check">✓</span><span class="ui-row-label">{lbl}</span>{val_tag}</div>')
            inner = (
                f'<div class="mg-stage">'
                f'<h1 class="mg-headline">{headline_html}</h1>'
                f'<div class="ui-window">'
                f'<div class="ui-bar"><span class="dot r"></span><span class="dot y"></span><span class="dot g"></span>'
                f'<span class="ui-bar-title">workspace</span></div>'
                f'{f"<p class=ui-sub>{body_html}</p>" if body_html else ""}'
                f'<div class="ui-rows">{"".join(rows_html)}</div>'
                f'</div></div>'
            )
            beats_html.append(
                f'    <section id="{bid}" class="beat d-screen{pos_cls}" data-t0="{t0:.4f}" data-t1="{t1:.4f}">{inner}</section>'
            )
        else:
            li_html = "".join(
                f'<li><span class="li-check">✓</span><span>{html.escape(str(it.get("text", it.get("label", it)) if isinstance(it, dict) else it))}</span></li>'
                for it in items[:4]
            )
            kicker_txt = html.escape(str(v.get("kicker") or ""))
            inner = (
                f'<div class="mg-stage">'
                f'{f"<div class=mg-kicker>{kicker_txt}</div>" if kicker_txt else ""}'
                f'<div class="mg-rule"></div>'
                f'<h1 class="mg-headline">{headline_html}</h1>'
                f'{f"<p class=mg-body>{body_html}</p>" if body_html else ""}'
                f'{f"<ul class=mg-list>{li_html}</ul>" if li_html else ""}'
                f'</div>'
            )
            beats_html.append(
                f'    <section id="{bid}" class="beat d-{html.escape(dev)}{pos_cls}" data-t0="{t0:.4f}" data-t1="{t1:.4f}">{inner}</section>'
            )

    active_end = end_card or end_frame or fade_frame or depth_frame or pill_frame or {}
    raw_logo_max = active_end.get("logo_max_w_pct")
    if raw_logo_max is not None:
        logo_max_w_pct = float(raw_logo_max) if float(raw_logo_max) > 1.0 else float(raw_logo_max) * 100.0
    else:
        logo_max_w_pct = 52.0 if end_mode == "minimal_subject_aware" else 65.0
    logo_abs = _resolve_media_path(active_end.get("logo") or active_end.get("logo_file"), timeline)
    logo_tag = ""
    if logo_abs and Path(logo_abs).is_file():
        if media_out is not None:
            media_out.mkdir(parents=True, exist_ok=True)
            _stage_media_file(logo_abs, media_out / f"end-logo{Path(logo_abs).suffix.lower()}")
            logo_tag = f'<img class="end-logo" src="media/end-logo{Path(logo_abs).suffix.lower()}" alt="" />'
        else:
            logo_tag = f'<img class="end-logo" src="{html.escape(Path(logo_abs).name)}" alt="" />'
    end_frame_logo_px: int | None = None
    if end_frame:   # minimal_overlay | minimal_subject_aware: logo + 1 editorial line + URL over moving footage with polarity-aware scrim
        frame_head = _render_marked_html(str(end_frame.get("headline") or ""))
        frame_url = html.escape(str(end_frame.get("url") or "").upper())
        raw_pl = str(end_frame.get("placement") or end_frame.get("position") or "").strip().lower()
        raw_an = str(end_frame.get("anchor") or "").strip().lower()
        solved_lp: int | None = None
        if raw_pl == "auto" and isinstance(end_frame.get("face_boxes"), list) and end_frame["face_boxes"]:
            solved_hf = solve_end_card_placement(end_frame["face_boxes"], h, requested="auto")
            eff_pl = solved_hf["placement"]
            solved_lp = int(solved_hf["logo_px"])
        elif raw_pl in ("top", "bottom", "upper_band"):
            eff_pl = raw_pl
        elif raw_an in ("top", "bottom", "center", "split_top_bottom"):
            eff_pl = raw_an
        else:
            eff_pl = "top"
        if end_frame.get("logo_px") is not None:
            end_frame_logo_px = int(round(float(end_frame["logo_px"]) * (min(w, h) / 1080.0)))
        elif eff_pl == "upper_band":
            end_frame_logo_px = round(84 * (min(w, h) / 1080.0))
        elif solved_lp is not None:
            end_frame_logo_px = solved_lp

        if eff_pl == "upper_band":
            anchor_cls = " placement-upper_band"
            stack_html = (
                f'<div class="frame-stack">{logo_tag}<div class="upper-band-copy">'
                f'{f"<h1 class=frame-head>{frame_head}</h1>" if frame_head else ""}'
                f'{f"<div class=frame-url>{frame_url}</div>" if frame_url else ""}</div></div>'
            )
        elif eff_pl == "split_top_bottom":
            anchor_cls = " anchor-split_top_bottom"
            rule_tag = '<i class="end-rule"></i>' if logo_tag and frame_head else ""
            stack_html = (
                f'<div class="frame-stack split-top">{logo_tag}{rule_tag}</div>'
                f'<div class="frame-stack split-bottom">'
                f'{f"<h1 class=frame-head>{frame_head}</h1>" if frame_head else ""}'
                f'{f"<div class=frame-url>{frame_url}</div>" if frame_url else ""}</div>'
            )
        else:
            anchor_cls = f" anchor-{html.escape(eff_pl)}" if eff_pl in ("bottom", "center") else ""
            rule_tag = '<i class="end-rule"></i>' if logo_tag and frame_head else ""
            stack_html = (
                f'<div class="frame-stack">{logo_tag}{rule_tag}'
                f'{f"<h1 class=frame-head>{frame_head}</h1>" if frame_head else ""}'
                f'{f"<div class=frame-url>{frame_url}</div>" if frame_url else ""}</div>'
            )
        end_html = (
            f'    <section id="end-frame" class="end-frame{anchor_cls}" data-t0="{float(end_frame.get("t0", end_frame.get("start", max(0.0, duration - 4.0)))):.4f}">'
            f'<div class="frame-shade"></div>{stack_html}</section>'
        )
    elif fade_frame:   # fade_black | kinetic_poster_close: rich non-black brand backdrop + word-by-word choreography
        ft0 = fade_at
        et1 = min(duration, round(float(fade_frame.get("t1", ft0 + float(fade_frame.get("duration_s", max(0.5, duration - ft0))))), 4))
        fade_head = _render_marked_html(str(fade_frame.get("headline") or ""))
        fade_url = html.escape(str(fade_frame.get("url") or "").upper())
        rule_tag = '<i class="end-rule"></i>' if logo_tag and fade_head else ""
        kinetic_cls = " kinetic-poster" if end_mode == "kinetic_poster_close" else ""
        end_html = (
            f'    <section id="end-fade" class="end-fade{kinetic_cls}" data-t0="{ft0:.4f}" data-t1="{et1:.4f}" data-fade="{fade_dur:.3f}" data-mode="{html.escape(str(end_mode))}">'
            f'<div class="fade-backdrop"></div><div class="fade-stack">{logo_tag}{rule_tag}'
            f'{f"<h1 class=\"fade-head\">{fade_head}</h1>" if fade_head else ""}'
            f'{f"<div class=\"fade-url\">{fade_url}</div>" if fade_url else ""}</div></section>'
        )
    elif depth_frame:   # depth_reveal_close: moving footage softened + large subtle watermark + editorial word-by-word reveal
        dt0 = float(depth_frame.get("t0", depth_frame.get("start", max(0.0, duration - 3.6))))
        dt1 = min(duration, round(float(depth_frame.get("t1", dt0 + float(depth_frame.get("duration_s", max(0.5, duration - dt0))))), 4))
        d_head = _render_marked_html(str(depth_frame.get("headline") or ""))
        d_url = html.escape(str(depth_frame.get("url") or "").upper())
        raw_wm = re.sub(r"\*+", "", str(depth_frame.get("headline") or depth_frame.get("url") or "")).strip()
        wm_word = html.escape((raw_wm.split()[0] if raw_wm else "").upper())
        rule_tag = '<i class="end-rule"></i>' if logo_tag and d_head else ""
        end_html = (
            f'    <section id="end-depth" class="end-depth" data-t0="{dt0:.4f}" data-t1="{dt1:.4f}">'
            f'<div class="depth-shade"></div>'
            f'{f"<div class=depth-wm>{wm_word}</div>" if wm_word else ""}'
            f'<div class="depth-stack">{logo_tag}{rule_tag}'
            f'{f"<h1 class=frame-head>{d_head}</h1>" if d_head else ""}'
            f'{f"<div class=frame-url>{d_url}</div>" if d_url else ""}</div></section>'
        )
    elif pill_frame:   # clean_action_pill: presenter/final shot alive + sleek bottom-third frosted CTA pill
        pt0 = float(pill_frame.get("t0", pill_frame.get("start", max(0.0, duration - 3.2))))
        pt1 = min(duration, round(float(pill_frame.get("t1", pt0 + float(pill_frame.get("duration_s", max(0.5, duration - pt0))))), 4))
        p_cta = _render_marked_html(str(pill_frame.get("cta") or pill_frame.get("headline") or ""))
        p_url = html.escape(str(pill_frame.get("url") or ""))
        end_html = (
            f'    <section id="end-pill" class="end-pill" data-t0="{pt0:.4f}" data-t1="{pt1:.4f}">'
            f'<div class="action-pill">{logo_tag}'
            f'<div class="pill-copy">'
            f'{f"<div class=pill-cta>{p_cta}</div>" if p_cta else ""}'
            f'{f"<div class=pill-url>{p_url}</div>" if p_url else ""}'
            f'</div></div></section>'
        )
    elif end_card:
        et0 = talk_end
        et1 = round(et0 + float(end_card.get("duration_s", max(0.5, duration - et0))), 4)
        ec_head = _render_marked_html(str(end_card["headline"]))
        ec_cta = html.escape(str(end_card.get("cta") or end_card.get("sub") or ""))
        ec_url = html.escape(str(end_card.get("url") or ""))
        ec_pts = "".join(
            f'<li><span class="li-check">✓</span><span>{html.escape(str(p))}</span></li>'
            for p in list(end_card.get("bullets") or end_card.get("points") or ())[:3]
        )
        stack_row_cls = (
            " end-row-stack"
            if (ec_cta and ec_url and (len(ec_url) >= 18 or (h > w and (len(ec_cta) + len(ec_url)) >= 24)))
            else ""
        )
        end_html = (
            f'    <section id="end-card" class="end-sheet" data-t0="{et0:.4f}" data-t1="{et1:.4f}" '
            f'data-push="{push:.3f}"><div class="end-inner">{logo_tag}'
            f'<h1 class="end-head">{ec_head}</h1>'
            f'{f"<ul class=mg-list>{ec_pts}</ul>" if ec_pts else ""}'
            f'<div class="end-row{stack_row_cls}">{f"<span class=end-cta>{ec_cta}</span>" if ec_cta else ""}'
            f'{f"<span class=end-url>{ec_url}</span>" if ec_url else ""}</div></div></section>'
        )
    else:
        end_html = ""

    safe_box = (timeline.get("canvas") or {}).get("safe")
    if h > w:
        if isinstance(safe_box, (list, tuple)) and len(safe_box) >= 4:
            cap_bottom_pct = round(max(18.0, min(28.0, (h - float(safe_box[3])) / h * 100.0)), 1)
            end_safe_top_px = max(round(h * 0.13), int(round(float(safe_box[1]) + min(w, h) * 0.015)))
            end_safe_bot_px = max(round(h * 0.11), int(round((h - float(safe_box[3])) + min(w, h) * 0.020)))
        else:
            cap_bottom_pct = 20.0
            end_safe_top_px = round(h * 0.13)
            end_safe_bot_px = round(h * 0.21)
    else:
        cap_bottom_pct = 8.0
        end_safe_top_px = round(h * 0.13)
        end_safe_bot_px = round(h * 0.11)
    default_cap_bot_px = round(h * cap_bottom_pct / 100.0)

    caps_html = []
    for idx, cap in enumerate(_timeline_captions(timeline)):
        ct0 = float(cap.get("t0", cap.get("start", 0.0)))
        ct1 = float(cap.get("t1", cap.get("end", ct0 + 1.0)))
        size = max(MIN_CAPTION_PX, int(cap.get("size") or cap.get("font_px") or 54))
        cap_text, hi_ranges = _caption_text_and_ranges(cap)
        cap_ground = str(cap.get("ground") or "box").strip().lower()
        cap_stress = str(cap.get("stress") or "chip").strip().lower()
        rendered_text = _render_caption_html(cap_text, hi_ranges, cap_stress)
        ground_cls = " bare" if cap_ground == "none" else (" outline" if cap_ground == "outline" else "")
        pos = cap.get("position") if isinstance(cap.get("position"), dict) else {}
        has_explicit_y = ("y" in cap and cap["y"] is not None) or ("y" in pos and pos["y"] is not None)
        raw_y = float(cap.get("y", pos.get("y", h))) if has_explicit_y else float(h)
        is_upper = has_explicit_y and raw_y < h / 2.0
        if is_upper:
            top_px = max(0, round(raw_y - size * 0.6))
            pos_css = f";top:{top_px}px;bottom:auto;--cap-top:{top_px}px"   # words high in the frame
        elif has_explicit_y and raw_y < h:
            min_bot = round(h * 0.14) if h > w else round(h * 0.06)
            bot_px = max(min_bot, round(h - raw_y - size * 0.5))
            pos_css = f";bottom:{bot_px}px;--cap-bot:{bot_px}px"
        else:
            pos_css = ""
        raw_hf_weight = (
            cap.get("weight")
            or ((timeline.get("graphics") or {}).get("captions") or {}).get("weight")
            or ((timeline.get("look") or {}).get("captions") or {}).get("weight")
        )
        hf_weight_num = int(raw_hf_weight or 0)
        if hf_weight_num > 0:
            eff_hf_weight = max(700, hf_weight_num) if hf_weight_num >= 650 else hf_weight_num
            weight_css = f";--lead-weight:{eff_hf_weight};--lead-size:100%"
        else:
            weight_css = ""
        w_starts = _caption_word_starts(cap, cap_text)
        ws_attr = ""
        if w_starts:
            # Normalize to absolute timeline seconds whether caller supplied absolute Scribe times or relative offsets
            norm_ws = [round(s if s >= ct0 - 0.25 else ct0 + max(0.0, s), 4) for s in w_starts]
            ws_attr = f" data-word-starts='{json.dumps(norm_ws)}'"
        role_name = str(cap.get("role") or "").strip().upper()
        role_style = cap.get("role_style") if isinstance(cap.get("role_style"), dict) else {}
        role_css_parts: list[str] = []
        if role_style.get("accent"):
            r_acc = html.escape(str(role_style["accent"]))
            r_on = html.escape(_auto_on_accent(str(role_style["accent"])))
            r_hi = html.escape(_vivid_dark_highlight(str(role_style["accent"]), bg_hex=dark_bg_ref))
            role_css_parts.append(f";--accent:{r_acc};--on-accent:{r_on};--hi-dark:{r_hi}")
        if role_style.get("ink"):
            role_css_parts.append(f";--lead:{html.escape(str(role_style['ink']))};color:{html.escape(str(role_style['ink']))}")
        if role_style.get("align") in ("left", "center", "right"):
            role_css_parts.append(f";text-align:{role_style['align']}")
        role_css = "".join(role_css_parts)
        role_cls = f" cap-role-{html.escape(role_name.lower())}" if role_name else ""
        role_attr = f' data-role="{html.escape(role_name)}"' if role_name else ""
        jb_cls = " cap-joined-box" if cap_stress == "joined-box" else ""
        stress_attr = f' data-stress="{html.escape(cap_stress)}"'
        cap_inner = (
            f'<span class="jb-bg" aria-hidden="true"></span><span class="jb-fg">{rendered_text}</span>'
            if cap_stress == "joined-box"
            else f'<span>{rendered_text}</span>'
        )
        caps_html.append(
            f'    <div id="cap-{idx}" class="cap{ground_cls}{" upper" if is_upper else ""}{role_cls}{jb_cls}" '
            f'style="font-size:{size}px{pos_css}{weight_css}{role_css}" data-t0="{ct0:.4f}" data-t1="{ct1:.4f}"'
            f'{role_attr}{stress_attr} data-motion="{_caption_motion(cap, cap_ground)}"{ws_attr}>{cap_inner}</div>'
        )
    cap_region_track = ((timeline.get("tracks") or {}).get("caption_region_track")
                        if isinstance(timeline.get("tracks"), dict) else None)
    cap_region_json = json.dumps(cap_region_track, ensure_ascii=False).replace("</", "<\\/") if cap_region_track else "null"
    widget_css = ("\n" + "\n".join(widget_css_map.values())) if widget_css_map else ""

    if h > w and safe_box and "kinetic-type-swap" in widget_css_map:
        # A solo spotlight starts with 10% side margins. Respect tighter authored
        # bounds before the existing font fit, without changing overlays or linked shots.
        left, _, right, _ = _resolve_safe_box(timeline, w, h)
        if left > w * .1 or w - right > w * .1:
            widget_css += (
                "\n.beat.oc-solo:not(.has-overlay):not([data-sequence]) > .w-kinetic-type-swap.is-spotlight {"
                f" padding-left: max(10%, {left}px); padding-right: max(10%, {w - right}px); }}"
            )

    # Lightweight zero-grain tonal grade via CSS filter + translucent overlays (strictly ZERO noise/grain!)
    grade = _resolve_grade(timeline)
    vis_filter_parts: list[str] = []
    grade_html_parts: list[str] = []
    grade_css_parts: list[str] = []
    if grade is not None:
        if abs(grade["contrast"] - 1.0) > 1e-4:
            vis_filter_parts.append(f"contrast({grade['contrast']:.3f})")
        if abs(grade["saturation"] - 1.0) > 1e-4:
            vis_filter_parts.append(f"saturate({grade['saturation']:.3f})")
        if abs(grade["warmth"]) > 1e-4:
            if grade["warmth"] > 0:
                vis_filter_parts.append(f"sepia({min(0.45, grade['warmth'] * 0.25):.3f})")
                warm_rgba = f"rgba(255, 180, 95, {min(0.35, grade['warmth'] * 0.25):.3f})"
            else:
                vis_filter_parts.append(f"hue-rotate({max(-24.0, grade['warmth'] * 16.0):.2f}deg)")
                warm_rgba = f"rgba(90, 160, 255, {min(0.35, abs(grade['warmth']) * 0.25):.3f})"
            grade_html_parts.append('    <div class="grade-warmth"></div>')
            grade_css_parts.append(
                f"      .grade-warmth {{ position: absolute; inset: 0; z-index: 2; pointer-events: none; "
                f"background: {warm_rgba}; mix-blend-mode: soft-light; }}"
            )
        if grade["vignette"] > 1e-4:
            vig_alpha = min(0.85, (grade["vignette"] / 100.0) * 0.72)
            grade_html_parts.append('    <div class="grade-vignette"></div>')
            grade_css_parts.append(
                f"      .grade-vignette {{ position: absolute; inset: 0; z-index: 2; pointer-events: none; "
                f"background: radial-gradient(ellipse at center, transparent 48%, rgba(0, 0, 0, {vig_alpha:.3f}) 100%); }}"
            )
    vis_filter_css = f" filter: {' '.join(vis_filter_parts)};" if vis_filter_parts else ""
    # Polarity-aware scrim / shade override CSS & compact upper_band / logo_px CSS
    sc_hf = min(w, h) / 1080.0
    safe_l_hf, _, safe_r_hf, _ = _resolve_safe_box(timeline, w, h)
    ub_top_hf = round(h * 280 / 1920)
    ub_h_hf = round(h * 440 / 1920) - ub_top_hf
    shade_override_css_parts: list[str] = []

    first_bare_cap = next((c for c in _timeline_captions(timeline) if str(c.get("ground") or "box").strip().lower() == "none"), None)
    cap_scrim_col, cap_scrim_op = _timeline_caption_scrim(timeline, first_bare_cap)
    if cap_scrim_col is not None or cap_scrim_op is not None:
        if cap_scrim_op is not None and cap_scrim_op <= 0.0:
            shade_override_css_parts.append("      .cap.bare::before, .cap.bare.upper::before { display: none; }")
        else:
            sc_hex = cap_scrim_col or (raw_paper if light_surface else "#000000")
            sc_alpha = (cap_scrim_op / 100.0) if cap_scrim_op is not None else (0.34 if light_surface else 0.45)
            rgba_cap = _hex_to_rgba(sc_hex, sc_alpha)
            rgba_zero = _hex_to_rgba(sc_hex, 0.0)
            shade_override_css_parts.append(
                f"      .cap.bare::before, .surface-light .cap.bare::before {{ background: linear-gradient(0deg, {rgba_cap}, {rgba_zero}); }}"
            )
            shade_override_css_parts.append(
                f"      .cap.bare.upper::before, .surface-light .cap.bare.upper::before {{ background: linear-gradient(180deg, {rgba_cap}, {rgba_zero}); }}"
            )

    ef_sh_col, ef_sh_op = _timeline_end_shade(timeline, end_frame)
    if ef_sh_col is not None or ef_sh_op is not None:
        if ef_sh_op is not None and ef_sh_op <= 0.0:
            shade_override_css_parts.append("      .end-frame .frame-shade, .surface-light .end-frame .frame-shade { display: none; }")
        else:
            ef_hex = ef_sh_col or (raw_paper if light_surface else "#000000")
            ef_alpha = (ef_sh_op / 100.0) if ef_sh_op is not None else (0.38 if light_surface else 0.62)
            rgba_ef = _hex_to_rgba(ef_hex, ef_alpha)
            rgba_ef0 = _hex_to_rgba(ef_hex, 0.0)
            shade_override_css_parts.append(
                f"      .frame-shade, .surface-light .frame-shade {{ background: linear-gradient(180deg, {rgba_ef}, {rgba_ef0}); }}"
            )
            shade_override_css_parts.append(
                f"      .end-frame.anchor-bottom .frame-shade, .surface-light .end-frame.anchor-bottom .frame-shade {{ background: linear-gradient(0deg, {rgba_ef}, {rgba_ef0}); }}"
            )
            shade_override_css_parts.append(
                f"      .end-frame.anchor-split_top_bottom .frame-shade, .surface-light .end-frame.anchor-split_top_bottom .frame-shade {{ background: linear-gradient(180deg, {rgba_ef} 0%, transparent 32%, transparent 66%, {rgba_ef} 100%); }}"
            )

    if end_frame_logo_px is not None:
        shade_override_css_parts.append(
            f"      .frame-stack .end-logo {{ height: {max(24, end_frame_logo_px)}px; }}"
        )

    shade_override_css_parts.append(
        f"      .end-frame.placement-upper_band .frame-shade {{ height: 28%; }}\n"
        f"      .end-frame.placement-upper_band .frame-stack {{ top: {ub_top_hf}px; height: {ub_h_hf}px; left: {safe_l_hf}px; right: {max(0, w - safe_r_hf)}px; "
        f"flex-direction: row; align-items: center; justify-content: center; gap: {round(24 * sc_hf)}px; text-align: left; overflow: hidden; }}\n"
        f"      .end-frame.placement-upper_band .end-logo {{ height: {min(end_frame_logo_px or round(84 * sc_hf), round(104 * sc_hf))}px; width: auto; max-width: 28%; flex: none; }}\n"
        f"      .end-frame.placement-upper_band .upper-band-copy {{ display: flex; flex-direction: column; gap: {round(6 * sc_hf)}px; min-width: 0; }}\n"
        f"      .end-frame.placement-upper_band .frame-head {{ font-size: {max(30, round(40 * sc_hf))}px; line-height: 1.12; }}\n"
        f"      .end-frame.placement-upper_band .frame-url {{ font-size: {max(30, round(30 * sc_hf))}px; letter-spacing: 0.16em; }}"
    )
    grade_css = ("\n" + "\n".join(grade_css_parts + shade_override_css_parts)) if (grade_css_parts or shade_override_css_parts) else ""
    grade_html = ("\n" + "\n".join(grade_html_parts)) if grade_html_parts else ""

    all_text = " ".join(
        [str(c.get("text") or "") for c in _timeline_captions(timeline)]
        + [str((b.get("vars") or b).get("text") or (b.get("vars") or b).get("headline") or "") for b in _timeline_beats(timeline)]
        + [str(active_end.get("headline") or "")]
    )
    has_cyr = _has_cyrillic(all_text)
    needed_fonts = _needed_kit_fonts(timeline, all_text=all_text)
    declared_families = {r["family"] for r in needed_fonts}
    display = (timeline.get("fonts") or {}).get("display")
    disp_fam = display.get("family") if isinstance(display, dict) and display.get("family") else None
    bare_font = f'"{disp_fam}", serif' if (disp_fam and disp_fam in declared_families) else '"Inter", sans-serif'
    bare_style = "italic" if isinstance(display, dict) and display.get("style") == "italic" else "normal"
    serif_order = ("Cormorant Garamond", "Baskervville") if has_cyr else ("Baskervville", "Cormorant Garamond")
    declared_serifs = [f'"{fam}"' for fam in serif_order if fam in declared_families]
    default_serif = f"{', '.join(declared_serifs)}, serif" if declared_serifs else bare_font
    poster_fams = [f'"{fam}"' for fam in ("Oswald", "Plus Jakarta Sans", "Inter") if fam in declared_families]
    poster_font = f"{', '.join(poster_fams)}, sans-serif" if poster_fams else '"Inter", sans-serif'
    depth_wm_fams = [f'"{fam}"' for fam in ("Oswald", "Inter") if fam in declared_families]
    depth_wm_font = f"{', '.join(depth_wm_fams)}, sans-serif" if depth_wm_fams else '"Inter", sans-serif'
    key_face = bare_font if bare_style == "italic" else default_serif   # a keyword's face
    # An italic display face is the keyword's. A voice marks no keyword, so its captions are lead words
    # alone, and those stay in the sans: a whole line in a thin italic is lost over a bright picture.
    # `calm` is chosen by whoever writes the film, for a few quiet lines, and keeps the display face.
    lone_lead_css = (
        '.cap.bare:not([data-motion="calm"]):not(:has(.cap-stress-accent)):not(:has(.cap-stress-chip)) > span { font-family: "Inter", sans-serif; '
        "font-style: normal; font-weight: var(--lead-weight, 700); letter-spacing: 0.016em; }"
    ) if bare_style == "italic" else ""
    # A Board with a font of its own sets all that is read large in it. A box of captions in an italic is hard to read, and stays.
    own = (timeline.get("fonts") or {}).get("own") or {}
    leans = own.get("style") == "italic"
    own_css = (f'\n      .end-head, .frame-head, .fade-head, .pill-cta{"" if leans else ", #oc-captions .cap"} {{ font-family: "{own["family"]}", "Inter", sans-serif; '
               f'font-style: {"italic" if leans else "normal"}; }} .end-head {{ text-wrap: balance; }}') if own.get("family") in declared_families else ""
    short = min(w, h)
    min_px = max(30, int((timeline.get("canvas") or {}).get("min_cap") or 0))   # no word smaller, on a phone
    head_px = round(short * (0.056 if use_avatar_right else 0.066))
    body_px = round(short * 0.028)
    tile_label_px = round(short * 0.026)
    comp_classes = [
        "layout-avatar-right" if use_avatar_right else (
            f"layout-{html.escape(pres_layout)}" if use_full_presenter else "layout-full"
        )
    ]
    if light_surface:
        comp_classes.append("surface-light")
    comp_class = " ".join(comp_classes)
    font_faces_css = _kit_font_faces_css(needed_fonts)
    upper_top_px = max(round(h * 0.07), int(round(float(safe_box[1]) + min(w, h) * 0.015))) if (isinstance(safe_box, (list, tuple)) and len(safe_box) >= 4 and h > w) else round(h * 0.07)
    lower_bot_px = max(round(h * 0.14), int(round((h - float(safe_box[3])) + min(w, h) * 0.02))) if (isinstance(safe_box, (list, tuple)) and len(safe_box) >= 4 and h > w) else round(h * 0.10)

    return f"""<!doctype html>
<html lang="{lang}">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="{w}, {h}" />
    <meta http-equiv="Content-Security-Policy" content="default-src 'self' 'unsafe-inline' data:;" />
    <script src="vendor/timeline.js"></script>
    <style>
{font_faces_css}
      :root {{
        --accent: {accent};
        --ink: {ink};
        --paper: {paper};
        --base: {base};
        --display: {bare_font};
        --carry: "Inter", sans-serif;
        --on-accent: {on_accent};
        --hi-dark: {hi_dark};
        --lead: {raw_ink if light_surface else (raw_paper if _light(raw_paper) else "#ffffff")};
        --surface-top: #262932;
        --surface-bot: #17191f;
        --hairline: rgba(255, 255, 255, 0.11);
      }}
      * {{ margin: 0; padding: 0; box-sizing: border-box; }}
      html, body {{ width: {w}px; height: {h}px; overflow: hidden; background: {paper if light_surface else "#0c0d10"}; color: {ink if light_surface else "var(--paper)"}; font-family: "Inter", sans-serif; -webkit-font-smoothing: antialiased; }}
      #composition {{
        position: relative; width: 100%; height: 100%; overflow: hidden;
        background:
          radial-gradient(58% 68% at 24% 48%, rgba(44, 49, 60, 0.52) 0%, rgba(18, 20, 26, 0.25) 55%, transparent 100%),
          radial-gradient(45% 50% at 80% 50%, color-mix(in srgb, var(--accent) 10%, transparent), transparent 72%),
          #0d0e12;
      }}
      #composition.surface-light {{
        background:
          radial-gradient(62% 72% at 25% 42%, color-mix(in srgb, var(--accent) 8%, transparent), transparent 74%),
          var(--paper);
        color: var(--ink);
      }}
      .vis {{ position: absolute; inset: 0; overflow: hidden; opacity: 0; }}
      .vis-media {{ width: 100%; height: 100%; object-fit: cover; display: block;{vis_filter_css} }}
      .layout-avatar-right .vis {{
        left: 6.5%; right: 40%; top: 9.5%; bottom: 9.5%; border-radius: {round(short * 0.026)}px;
        border: 1px solid rgba(255, 255, 255, 0.12); box-shadow: 0 28px 72px rgba(0, 0, 0, 0.55);
      }}
      .scene-host {{ position: absolute; inset: 0; z-index: 3; }}
      .scene-host.over-presenter {{ z-index: 5; }}
      .veil {{ position: absolute; inset: 0; background: linear-gradient(120deg, rgba(11, 12, 16, 0.88) 0%, rgba(11, 12, 16, 0.56) 58%, rgba(11, 12, 16, 0.78) 100%); }}
      .surface-light .veil {{ background: linear-gradient(120deg, color-mix(in srgb, var(--paper) 82%, transparent) 0%, color-mix(in srgb, var(--paper) 42%, transparent) 58%, color-mix(in srgb, var(--paper) 68%, transparent) 100%); }}
      .layout-avatar-right .veil, .layout-full-overlay .veil, .layout-behind-head .veil, .layout-full .veil:empty {{ display: none; }}

      /* Full-bleed presenter (`full-overlay` / `behind-head`) + optional foreground subject matte canvas */
      .presenter-full {{ position: absolute; inset: 0; z-index: 1; overflow: hidden; }}
      .matte-source {{ position: absolute; width: 1px; height: 1px; opacity: 0; pointer-events: none; }}
      .fg-matte-canvas {{ position: absolute; inset: 0; width: 100%; height: 100%; z-index: 4; pointer-events: none; }}

      /* 16:9 Avatar-Right portrait card */
      .avatar-card {{
        position: absolute;
        right: 5.5%;
        top: 9.5%;
        bottom: 9.5%;
        width: 31%;
        border-radius: {round(short * 0.026)}px;
        overflow: hidden;
        border: 2px solid rgba(255, 255, 255, 0.22);
        background: #14161c;
        box-shadow: 0 28px 72px rgba(0, 0, 0, 0.65), 0 0 0 1px rgba(255, 255, 255, 0.06);
        z-index: 4;
      }}
      .avatar-media {{ width: 100%; height: 100%; object-fit: cover; object-position: 50% 22%; display: block; }}
      .avatar-placeholder {{ width: 100%; height: 100%; background: linear-gradient(180deg, #252832 0%, #15171e 100%); }}

      /* Motion-graphics stage (left 54% in avatar-right mode, full width in full-overlay / over-presenter) */
      .beat {{
        position: absolute;
        top: 9%;
        bottom: 9%;
        left: 6.5%;
        right: 6.5%;
        display: flex;
        align-items: center;
        justify-content: flex-start;
        opacity: 0;
        z-index: 3;
      }}
      .layout-avatar-right .beat {{ right: 40%; }}
      .beat.over-presenter {{ z-index: 5; left: 6.5%; right: 6.5%; }}
      .beat.pos-upper {{ top: {upper_top_px}px; bottom: auto; align-items: flex-start; justify-content: center; text-align: center; }}
      .beat.pos-upper .mg-stage {{ align-items: center; }}
      .beat.pos-upper .mg-rule {{ display: none; }}
      .beat.pos-lower {{ top: auto; bottom: {lower_bot_px}px; align-items: flex-end; justify-content: center; text-align: center; }}
      .beat.pos-lower .mg-stage {{ align-items: center; }}
      .beat.pos-center {{ top: 9%; bottom: 9%; align-items: center; justify-content: center; text-align: center; }}
      .beat.pos-center .mg-stage {{ align-items: center; }}
      .beat.pos-behind-subject {{ inset: 0; z-index: 3; align-items: center; justify-content: center; text-align: center; pointer-events: none; }}
      .behind-word {{
        font-weight: 800; line-height: 0.96; letter-spacing: -0.02em; text-transform: uppercase;
        color: var(--accent); opacity: 0.94; text-shadow: 0 12px 42px rgba(0, 0, 0, 0.42);
      }}
      .beat.d-floating {{
        top: 12%; bottom: auto; left: auto; right: 6.5%; width: auto;
        justify-content: flex-end; align-items: flex-start;
      }}
      .floating-pill {{
        display: inline-flex; flex-direction: column; gap: 4px;
        padding: {round(short * 0.018)}px {round(short * 0.028)}px;
        border-radius: {round(short * 0.020)}px;
        background: rgba(16, 19, 27, 0.86);
        border: 1.5px solid color-mix(in srgb, var(--accent) 55%, rgba(255, 255, 255, 0.18));
        box-shadow: 0 18px 42px rgba(0, 0, 0, 0.48);
        color: #f8fafc;
      }}
      .surface-light .floating-pill {{
        background: color-mix(in srgb, var(--paper) 92%, #ffffff);
        color: var(--ink);
        border-color: color-mix(in srgb, var(--accent) 45%, rgba(17, 24, 39, 0.14));
        box-shadow: 0 14px 36px rgba(17, 24, 39, 0.16);
      }}
      .floating-kicker {{ font-size: {max(18, round(short * 0.017))}px; font-weight: 700; letter-spacing: 0.12em; text-transform: uppercase; color: var(--accent); }}
      .floating-val {{ font-size: {max(30, round(short * 0.042))}px; font-weight: 800; line-height: 1.04; letter-spacing: -0.02em; }}
      .floating-text {{ font-size: {max(22, round(short * 0.024))}px; font-weight: 600; line-height: 1.25; }}
      .mg-stage {{ width: 100%; display: flex; flex-direction: column; gap: {round(short * 0.036)}px; }}
      .mg-kicker {{ font-size: {round(short * 0.020)}px; font-weight: 700; letter-spacing: 0.14em; text-transform: uppercase; color: var(--accent); }}
      .mg-rule {{ width: {round(short * 0.065)}px; height: 4px; border-radius: 99px; background: var(--accent); }}
      .mg-headline {{
        font-size: {head_px}px;
        font-weight: 800;
        line-height: 1.08;
        letter-spacing: -0.028em;
        color: {ink if light_surface else "#f8fafc"};
      }}
      .serif-em {{
        font-family: {default_serif};
        font-style: italic;
        font-weight: 600;
        letter-spacing: -0.005em;
        color: var(--hi-dark);
        padding-right: 0.06em;
      }}
      .surface-light .serif-em {{ color: var(--accent); }}
      .mg-body {{
        font-size: {body_px}px;
        line-height: 1.42;
        color: {"rgba(17, 24, 39, 0.78)" if light_surface else "rgba(248, 250, 252, 0.78)"};
        max-width: 92%;
      }}

      /* Tactile elevated dark icon cards grid */
      .icon-grid {{
        display: grid;
        grid-template-columns: repeat(var(--cols, 3), minmax(0, 1fr));
        gap: {round(short * 0.024)}px;
        width: 100%;
        margin-top: {round(short * 0.012)}px;
      }}
      .icon-tile {{
        aspect-ratio: 1 / 1.02;
        padding: {round(short * 0.032)}px {round(short * 0.020)}px;
        border-radius: {round(short * 0.022)}px;
        background: linear-gradient(180deg, var(--surface-top) 0%, var(--surface-bot) 100%);
        border: 1px solid var(--hairline);
        box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.12), 0 22px 46px rgba(0, 0, 0, 0.50);
        display: flex;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: {round(short * 0.026)}px;
        text-align: center;
      }}
      .card-icon {{ width: {round(short * 0.072)}px; height: {round(short * 0.072)}px; flex: none; }}
      .icon-tile-label {{ font-size: {tile_label_px}px; font-weight: 600; color: rgba(248, 250, 252, 0.90); letter-spacing: -0.01em; }}
      .icon-tile-sub {{ font-size: {round(short * 0.020)}px; font-weight: 500; color: rgba(248, 250, 252, 0.55); margin-top: -{round(short * 0.014)}px; }}

      /* Interactive dark UI screen panel */
      .ui-window {{
        width: 100%;
        border-radius: {round(short * 0.022)}px;
        background: linear-gradient(180deg, #21242d 0%, #15171d 100%);
        border: 1px solid var(--hairline);
        box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.10), 0 26px 54px rgba(0, 0, 0, 0.52);
        overflow: hidden;
      }}
      .ui-bar {{
        display: flex; align-items: center; gap: 10px;
        padding: 18px 24px;
        background: rgba(255, 255, 255, 0.03);
        border-bottom: 1px solid rgba(255, 255, 255, 0.07);
      }}
      .ui-bar .dot {{ width: 12px; height: 12px; border-radius: 50%; }}
      .ui-bar .dot.r {{ background: #ef6347; }}
      .ui-bar .dot.y {{ background: #f59e0b; }}
      .ui-bar .dot.g {{ background: #29c76f; }}
      .ui-bar-title {{ margin-left: 10px; font-size: 18px; font-weight: 600; color: rgba(248, 250, 252, 0.45); letter-spacing: 0.04em; text-transform: uppercase; }}
      .ui-sub {{ padding: 22px 28px 6px; font-size: {round(short * 0.024)}px; color: rgba(248, 250, 252, 0.72); line-height: 1.4; }}
      .ui-rows {{ padding: 18px 28px 28px; display: flex; flex-direction: column; gap: 14px; }}
      .ui-row {{
        display: flex; align-items: center; gap: 16px;
        padding: 16px 20px; border-radius: 14px;
        background: rgba(255, 255, 255, 0.04);
        border: 1px solid rgba(255, 255, 255, 0.06);
        font-size: {round(short * 0.025)}px; font-weight: 600;
      }}
      .ui-check {{ color: #29c76f; font-weight: 800; }}
      .ui-row-label {{ flex: 1; color: #f8fafc; }}
      .ui-row-val {{ color: var(--accent); font-weight: 700; }}

      /* Clean list & end card */
      .mg-list {{ list-style: none; display: flex; flex-direction: column; gap: 16px; margin-top: 6px; }}
      .mg-list li {{
        display: flex; align-items: center; gap: 16px;
        font-size: {round(short * 0.028)}px; font-weight: 600; color: rgba(248, 250, 252, 0.90);
      }}
      .li-check {{
        width: 34px; height: 34px; border-radius: 50%; flex: none;
        display: inline-flex; align-items: center; justify-content: center;
        background: color-mix(in srgb, var(--hi-dark) 20%, transparent); color: var(--hi-dark); font-size: 20px; font-weight: 800;
      }}
      .surface-light .li-check {{ background: color-mix(in srgb, var(--accent) 18%, transparent); color: var(--accent); }}
      /* The end card: the final sheet, rising from below, read top-down and left to right (inherits Board ink) */
      .end-sheet {{
        position: absolute; inset: 0; z-index: 7; opacity: 0;
        background:
          radial-gradient(60% 70% at 18% 30%, color-mix(in srgb, var(--accent) 16%, transparent), transparent 70%),
          linear-gradient(180deg, color-mix(in srgb, var(--ink) 92%, #000000) 0%, color-mix(in srgb, var(--ink) 74%, #000000) 100%);
        display: flex; align-items: center;
      }}
      .surface-light .end-sheet {{
        background:
          radial-gradient(60% 70% at 18% 30%, color-mix(in srgb, var(--accent) 14%, transparent), transparent 70%),
          linear-gradient(180deg, var(--paper) 0%, color-mix(in srgb, var(--paper) 92%, var(--ink)) 100%);
      }}
      .surface-light .end-head, .surface-light .end-sheet .mg-list li, .surface-light .end-url {{ color: var(--ink); }}
      .end-inner {{ margin-left: 8%; max-width: 84%; display: flex; flex-direction: column; gap: {round(short * 0.034)}px; }}
      .end-logo {{ height: {round(short * 0.07)}px; width: auto; max-width: {logo_max_w_pct:.1f}%; object-fit: contain; align-self: flex-start; }}
      .end-head {{ font-size: {round(short * 0.092)}px; font-weight: 800; line-height: 1.04; letter-spacing: -0.03em; color: #f8fafc; }}
      .end-sheet .mg-list li {{ font-size: {max(min_px, round(short * 0.036))}px; }}
      .end-logo, .end-head, .end-sheet .mg-list li, .end-row {{ opacity: 0; }}   /* each comes in once the sheet rises */
      .end-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: {round(short * 0.026)}px; margin-top: 6px; }}
      .end-row.end-row-stack {{ flex-direction: column; align-items: flex-start; gap: {round(short * 0.020)}px; }}
      .end-cta {{
        padding: 18px 38px; border-radius: 999px; background: var(--accent); color: var(--on-accent);
        font-weight: 800; font-size: {round(short * 0.032)}px; white-space: nowrap; flex: none;
      }}
      .end-url {{ font-weight: 700; font-size: {round(short * 0.032)}px; color: rgba(248, 250, 252, 0.88); white-space: nowrap; overflow-wrap: normal; }}
      .cap {{ position: absolute; left: 6.5%; right: 6.5%; bottom: {cap_bottom_pct}%; --cap-bot: {default_cap_bot_px}px; --cap-top: {round(h * 0.14)}px; text-align: center; font-weight: 800; opacity: 0; z-index: 6; }}
      .layout-avatar-right .cap {{ right: 40%; text-align: left; }}
      #oc-captions .cap > span {{ display: inline-block; padding: 12px 26px; border-radius: 18px; background: rgba(12, 14, 19, 0.90); border: 1px solid rgba(255, 255, 255, 0.12); }}
      .surface-light #oc-captions .cap > span {{ background: color-mix(in srgb, var(--paper) 92%, #ffffff); color: var(--ink); border-color: rgba(17, 24, 39, 0.12); }}
      /* Words with no box (`ground: none`): the display face on a soft shade, with polarity-aware scrim */
      .cap.bare {{ font-family: {bare_font}; font-style: {bare_style}; font-weight: var(--lead-weight, 600); }}
      .layout-full .cap.bare, .layout-full-overlay .cap.bare, .layout-behind-head .cap.bare {{ left: 0; right: 0; padding: 0 8%; }}
      .cap.bare::before {{
        content: ""; position: absolute; left: 0; right: 0; bottom: calc(-1 * var(--cap-bot)); height: calc(var(--cap-bot) + {round(h * 0.22)}px); z-index: 0; pointer-events: none;
        background: linear-gradient(0deg, rgba(0, 0, 0, 0.64) 0%, rgba(0, 0, 0, 0.34) 55%, rgba(0, 0, 0, 0) 100%);
      }}
      .cap.bare > span {{ position: relative; z-index: 1; }}
      .surface-light .cap.bare::before {{
        background: linear-gradient(0deg, color-mix(in srgb, var(--paper) 48%, transparent) 0%, color-mix(in srgb, var(--paper) 24%, transparent) 55%, transparent 100%);
      }}
      .cap.bare.upper::before {{ top: calc(-1 * var(--cap-top)); bottom: auto; height: calc(var(--cap-top) + {round(h * 0.22)}px); background: linear-gradient(180deg, rgba(0, 0, 0, 0.64) 0%, rgba(0, 0, 0, 0.34) 55%, rgba(0, 0, 0, 0) 100%); }}
      .surface-light .cap.bare.upper::before {{
        background: linear-gradient(180deg, color-mix(in srgb, var(--paper) 48%, transparent) 0%, color-mix(in srgb, var(--paper) 24%, transparent) 55%, transparent 100%);
      }}
      .cap.bare > span, .frame-head, .frame-url {{ text-shadow: 0 2px 6px rgba(0, 0, 0, 0.88), 0 4px {round(short * 0.028)}px rgba(0, 0, 0, 0.72), 0 0 2px rgba(0, 0, 0, 0.65); }}
      .surface-light .cap.bare > span, .surface-light .frame-head, .surface-light .frame-url {{
        color: var(--ink); text-shadow: 0 2px {round(short * 0.018)}px color-mix(in srgb, var(--paper) 75%, transparent);
      }}
      #oc-captions .cap.bare > span, .surface-light #oc-captions .cap.bare > span {{ padding: 0; border-radius: 0; background: none; border: 0; }}
      /* Outlined captions (`ground: outline`): crisp thick dark outer stroke around pure bright fill, no box */
      #oc-captions .cap.outline > span, .surface-light #oc-captions .cap.outline > span {{
        padding: 0; border-radius: 0; background: none; border: 0; color: #ffffff;
        -webkit-text-stroke: {max(4, round(short * 0.0085))}px #06070a;
        paint-order: stroke fill;
        text-shadow: 0 {max(3, round(short * 0.004))}px {round(short * 0.016)}px rgba(0, 0, 0, 0.92), 0 0 3px #06070a;
      }}
      /* Stressed word modes (`stress: chip | accent | none`) — wider chip padding & margins prevent neighbour crowding */
      .cap-stress-chip {{
        display: inline-block; background: var(--accent); color: var(--on-accent);
        padding: 0.06em 0.32em; margin: 0 0.24em; border-radius: 0.22em;
        -webkit-text-stroke: 0; text-shadow: none;
      }}
      .cap-stress-accent {{ color: var(--hi-dark); }}
      .surface-light .cap-stress-accent {{ color: var(--accent); }}
      .cap .cap-stress-accent, .w {{ display: inline-block; }}   /* a word moves alone */
      /* Multi-line Joined-Box caption stress (`stress: joined-box`) */
      .cap-joined-box {{
        background: none !important; border: 0 !important; box-shadow: none !important; padding: 0 !important;
      }}
      .cap-joined-box .jb-bg {{ position: absolute; inset: 0; pointer-events: none; z-index: 0; }}
      .cap-joined-box .jb-fg {{ position: relative; z-index: 1; display: inline; line-height: 1.32; color: var(--on-accent); padding: 0.14em 0.34em; }}
      .cap-joined-box .jb-rect {{ position: absolute; background: var(--accent); border-radius: 0.28em; }}
      .cap-joined-box .jb-bridge {{ position: absolute; background: var(--accent); }}
      .beat.d-widget {{ display: flex; align-items: center; justify-content: center; }}
      .beat.d-widget.oc-solo {{ inset: 0; padding: 0; z-index: 2; overflow: hidden; }}
      /* A standalone list uses one type scale across its header, labels and all timed rows. */
      .oc-solo .w-row-stage {{
        --row-lit: color-mix(in srgb, var(--hi-dark) 82%, var(--paper));
        position: relative;
        isolation: isolate;
        overflow: hidden;
        width: 100%;
        height: 100%;
        max-width: none;
        padding: var(--story-top) var(--story-right) var(--story-bottom) var(--story-left);
        border: 0;
        border-radius: 0;
        justify-content: center;
        gap: .82em;
        text-align: start;
        color: var(--paper);
        background: linear-gradient(148deg, var(--base), var(--ink) 45%, var(--base));
        font-optical-sizing: none;
        line-height: 1.14;
        letter-spacing: -.02em;
      }}
      .oc-solo .w-row-stage::after {{
        content: "";
        position: absolute;
        z-index: 0;
        pointer-events: none;
        width: 150%;
        aspect-ratio: 1;
        top: 78%;
        left: -25%;
        border-radius: 50%;
        border: .3vmin solid var(--row-lit);
        background:
          repeating-radial-gradient(closest-side, transparent 0 2.2%, color-mix(in srgb, var(--paper) 16%, transparent) 2.3% 2.5%),
          conic-gradient(from 200deg, var(--base), var(--accent), var(--ink) 66%, var(--base));
        transform: rotate(calc(-14deg + 46deg * var(--row-phase, 0)));
      }}
      .oc-solo .w-row-stage > * {{ flex: none; z-index: 1; }}
      .oc-solo .w-row-stage :is(.w-bcr-title, .w-ace-title, .w-rb-title) {{
        font-size: max(var(--story-min), 1.45em);
        font-weight: 760;
        line-height: 1.05;
        letter-spacing: -.04em;
        color: var(--paper);
        text-wrap: balance;
      }}
      .oc-solo .w-row-stage :is(.w-rb-sub, .w-bcr-sub, .w-ace-pill, .w-rb-badge) {{
        font-size: max(var(--story-min), .72em);
        font-weight: 650;
        text-transform: none;
        letter-spacing: normal;
        color: var(--row-lit);
      }}
      .beat.d-widget.oc-symbol .w-shb-line {{ background: none; padding: 0; line-height: 1; }}
      {widget_css}{_SEQUENCE_CSS if sequences else ""}{_JOIN_CSS + joins_css if joins_html else ""}
      .cap.bare::before {{ opacity: var(--shade, 1); }}
      /* Mixed type: lead words honor look.captions.weight (Bold >= 650) and full caption size, each keyword {KEY_SCALE}x larger in italic serif */
      .cap.bare[data-motion="editorial"]:has(.cap-stress-accent) > span, .frame-head:has(.serif-em), .fade-head:has(.serif-em) {{
        font-family: "Inter", sans-serif; font-style: normal; font-weight: var(--lead-weight, 700); font-size: var(--lead-size, calc(100% / {KEY_SCALE})); letter-spacing: 0.016em; color: var(--lead);
      }}
      {lone_lead_css}
      .frame-head:has(.serif-em), .fade-head:has(.serif-em) {{ font-size: {round(max(min_px, round(short * 0.059)) / KEY_SCALE)}px; }}
      .cap.bare[data-motion="editorial"] .cap-stress-accent, .frame-head .serif-em, .fade-head .serif-em {{
        font-family: {key_face}; font-style: italic; font-weight: 600; font-size: {KEY_SCALE}em; letter-spacing: 0; white-space: nowrap;
        color: var(--hi-dark); text-shadow: 0 2px 6px rgba(0, 0, 0, 0.90), 0 0 0.32em color-mix(in srgb, var(--hi-dark) 42%, transparent), 0 4px {round(short * 0.028)}px rgba(0, 0, 0, 0.76);
      }}
      .surface-light .cap.bare[data-motion="editorial"] .cap-stress-accent, .surface-light .frame-head .serif-em, .surface-light .fade-head .serif-em {{
        color: var(--accent); text-shadow: 0 2px {round(short * 0.016)}px color-mix(in srgb, var(--paper) 75%, transparent);
      }}
      .cap .ruled {{ position: relative; }}
      .cap .ruled::after {{
        content: ""; position: absolute; left: 5%; right: 5%; bottom: -0.12em; height: {max(2, round(2 * short / 1080))}px;
        background: var(--hi-dark); opacity: 0.85; transform: scaleX(var(--rule, 0));
      }}
      .surface-light .cap .ruled::after, .surface-light .end-rule {{ background: var(--accent); }}
      .end-rule {{ display: block; width: {round(150 * short / 1080)}px; height: {max(2, round(2 * short / 1080))}px; background: var(--hi-dark); opacity: 0.85; transform: scaleX(0); }}
      .frame-stack .end-rule {{ margin: -{round(short * 0.025)}px 0; }}
      .fade-stack .end-rule {{ margin: -{round(short * 0.023)}px 0; }}
      /* Minimal overlay & subject-aware end frame (`minimal_overlay | minimal_subject_aware`) */
      .end-frame {{ position: absolute; inset: 0; z-index: 7; }}
      .frame-shade {{ position: absolute; left: 0; right: 0; top: 0; height: 55%; opacity: 0; background: linear-gradient(180deg, rgba(0, 0, 0, 0.62), rgba(0, 0, 0, 0)); }}
      .surface-light .frame-shade {{ background: linear-gradient(180deg, color-mix(in srgb, var(--paper) 52%, transparent), transparent); }}
      .end-frame.anchor-bottom .frame-shade {{ top: auto; bottom: 0; height: {max(52, round((end_safe_bot_px / max(1, h)) * 100 + 34))}%; background: linear-gradient(0deg, rgba(0, 0, 0, 0.68), rgba(0, 0, 0, 0)); }}
      .surface-light .end-frame.anchor-bottom .frame-shade {{ background: linear-gradient(0deg, color-mix(in srgb, var(--paper) 54%, transparent), transparent); }}
      .end-frame.anchor-split_top_bottom .frame-shade {{ height: 100%; background: linear-gradient(180deg, rgba(0,0,0,0.52) 0%, transparent 32%, transparent 60%, rgba(0,0,0,0.62) 100%); }}
      .surface-light .end-frame.anchor-split_top_bottom .frame-shade {{ background: linear-gradient(180deg, color-mix(in srgb, var(--paper) 78%, transparent) 0%, transparent 32%, transparent 60%, color-mix(in srgb, var(--paper) 82%, transparent) 100%); }}
      .frame-stack {{ position: absolute; left: 8%; right: 8%; top: {end_safe_top_px}px; display: flex; flex-direction: column; align-items: center; gap: {round(short * 0.05)}px; text-align: center; }}
      .end-frame.anchor-bottom .frame-stack {{ top: auto; bottom: {end_safe_bot_px}px; }}
      .end-frame.anchor-center .frame-stack {{ top: 50%; transform: translateY(-50%); }}
      .frame-stack.split-top {{ top: {end_safe_top_px}px; bottom: auto; }}
      .frame-stack.split-bottom {{ top: auto; bottom: {end_safe_bot_px}px; gap: {round(short * 0.028)}px; }}
      .frame-stack .end-logo {{ height: {round(short * 0.14)}px; max-width: {logo_max_w_pct:.1f}%; align-self: center; filter: drop-shadow(0 2px 10px rgba(0, 0, 0, 0.45)); }}
      .surface-light .frame-stack .end-logo, .surface-light .fade-stack .end-logo, .surface-light .depth-stack .end-logo {{ filter: none; }}
      .frame-head {{ font-family: {bare_font}; font-style: {bare_style}; font-weight: 600; font-size: {max(min_px, round(short * 0.059))}px; line-height: 1.2; text-wrap: balance; color: {ink if light_surface else "#fff"}; }}
      .frame-url {{ font-weight: 500; letter-spacing: 0.26em; font-size: {max(min_px, round(short * 0.028))}px; color: {ink if light_surface else "#fff"}; }}
      .frame-head, .frame-url {{ opacity: 0; }}
      /* Fade / Kinetic Poster Close (`fade_black | kinetic_poster_close`): rich tinted slate or warm paper + accent glow */
      .end-fade {{ position: absolute; inset: 0; z-index: 7; display: flex; align-items: center; justify-content: center; }}
      .fade-backdrop {{
        position: absolute; inset: 0; opacity: 0;
        background:
          radial-gradient(64% 64% at 50% 42%, color-mix(in srgb, var(--accent) 18%, transparent), transparent 72%),
          {fade_bg};
      }}
      .fade-stack {{ position: relative; z-index: 1; max-width: 84%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: {round(short * 0.046)}px; text-align: center; }}
      .fade-stack .end-logo {{ height: {round(short * 0.135)}px; max-width: {logo_max_w_pct:.1f}%; align-self: center; filter: drop-shadow(0 2px 10px rgba(0, 0, 0, 0.45)); }}
      .fade-head {{ font-family: {bare_font}; font-style: {bare_style}; font-weight: 600; font-size: {max(min_px, round(short * 0.059))}px; line-height: 1.2; text-wrap: balance; color: {ink if light_surface else "#fff"}; opacity: 0; }}
      .end-fade.kinetic-poster .fade-head {{
        font-family: {poster_font}; font-style: normal; font-weight: 700;
        font-size: {max(min_px, round(short * 0.084))}px; line-height: 1.06; letter-spacing: -0.012em; text-transform: uppercase;
        text-wrap: balance; max-width: 18ch;
      }}
      .fade-url {{ font-weight: 500; letter-spacing: 0.26em; font-size: {max(min_px, round(short * 0.028))}px; color: {"rgba(17, 24, 39, 0.84)" if light_surface else "rgba(255, 255, 255, 0.88)"}; opacity: 0; }}
      /* Depth Reveal Close (`depth_reveal_close`): soft backdrop dim + giant subtle watermark + centered word-by-word reveal */
      .end-depth {{ position: absolute; inset: 0; z-index: 7; display: flex; align-items: center; justify-content: center; overflow: hidden; }}
      .depth-shade {{
        position: absolute; inset: 0; opacity: 0;
        background: {"color-mix(in srgb, var(--paper) 68%, transparent)" if light_surface else "rgba(12, 15, 22, 0.62)"};
        backdrop-filter: blur(8px);
      }}
      .depth-wm {{
        position: absolute; z-index: 0; font-family: {depth_wm_font}; font-weight: 800;
        font-size: {round(short * 0.28)}px; letter-spacing: 0.06em; color: var(--accent); opacity: 0; white-space: nowrap;
      }}
      .depth-stack {{ position: relative; z-index: 1; max-width: 82%; display: flex; flex-direction: column; align-items: center; gap: {round(short * 0.042)}px; text-align: center; }}
      .depth-stack .end-logo {{ height: {round(short * 0.13)}px; max-width: {logo_max_w_pct:.1f}%; align-self: center; filter: drop-shadow(0 2px 10px rgba(0, 0, 0, 0.45)); }}
      /* Clean Action Pill (`clean_action_pill`): presenter stays alive; sleek frosted CTA pill rises in lower third */
      .end-pill {{ position: absolute; left: 6.5%; right: 6.5%; bottom: {end_safe_bot_px}px; z-index: 7; display: flex; justify-content: center; pointer-events: none; }}
      .action-pill {{
        display: inline-flex; align-items: center; gap: {round(short * 0.028)}px; max-width: 92%;
        padding: {round(short * 0.022)}px {round(short * 0.040)}px; border-radius: 999px; opacity: 0;
        background: {"color-mix(in srgb, var(--paper) 92%, #ffffff)" if light_surface else "rgba(15, 18, 26, 0.88)"};
        border: 1.5px solid color-mix(in srgb, var(--accent) 55%, rgba(255, 255, 255, 0.18));
        box-shadow: 0 20px 52px rgba(0, 0, 0, 0.45);
      }}
      .action-pill .end-logo {{ height: {round(short * 0.056)}px; max-width: 34%; opacity: 1; align-self: center; }}
      .pill-copy {{ display: flex; flex-direction: column; gap: 2px; text-align: left; }}
      .pill-cta {{ font-size: {max(min_px, round(short * 0.032))}px; font-weight: 800; color: {ink if light_surface else "#f8fafc"}; line-height: 1.15; }}
      .pill-url {{ font-size: {max(20, round(short * 0.022))}px; font-weight: 700; color: var(--accent); letter-spacing: 0.06em; }}{grade_css}{own_css}
    </style>
  </head>
  <body>
    <div id="composition" class="{comp_class}" data-composition-id="film" data-start="0" data-duration="{duration:.4f}" data-fps="{fps}" data-width="{w}" data-height="{h}">
{chr(10).join(visuals_html)}
    <div class="veil"></div>{grade_html}
{avatar_html if use_full_presenter else ""}
{chr(10).join(beats_html)}
{matte_html}
{avatar_html if use_avatar_right else ""}
{joins_html}
    <div id="oc-captions" class="oc-captions">
{chr(10).join(caps_html)}
    </div>
{end_html}
    </div>
    <script id="timeline-data" type="application/json">{data_json}</script>
    <script>
      {hand_js}
      function build() {{
        const tl = OpenClipsTimeline.timeline({{ paused: true }});
        tl.to({{}}, {{ duration: {duration:.4f} }}, 0);
        document.querySelectorAll(".vis").forEach((el) => {{
          const t0 = parseFloat(el.dataset.t0 || "0");
          const t1 = parseFloat(el.dataset.t1 || "{duration:.4f}");
          const d = Math.max(0.1, t1 - t0);
          const visOp = parseFloat(el.dataset.opacity || "1");
          const visKind = el.dataset.kind || "video";
          const visCam = el.dataset.camera || "";
          if (el.dataset.hand) {{   // a hand holds the camera: the picture inside moves, and its box stands still
            tl.set(el, {{ opacity: visOp, scale: 1.0 }}, t0);
            const held = JSON.parse(el.dataset.hand), inside = el.querySelector(".vis-media"), own = inside.style.transform;
            const n = HAND.x.length, go = {{ s: 0 }}, push = visKind === "still" && !el.classList.contains("vis-card") ? 0.04 : 0;
            const at = (row, f) => {{   // the record is played back and forth, so it has no seam
              const one = (i) => {{ const k = i % (2 * n - 2); return row[k < n ? k : 2 * n - 2 - k]; }};
              const i = Math.floor(f);
              return one(i) + (one(i + 1) - one(i)) * (f - i);
            }};
            const place = () => {{
              const f = held.at + go.s * HAND.fps;
              inside.style.transform = `translate(${{(at(HAND.x, f) * held.l).toFixed(2)}}px, ${{(at(HAND.y, f) * held.l).toFixed(2)}}px) `
                + `rotate(${{(at(HAND.roll, f) * 1e-5).toFixed(6)}}rad) scale(${{(held.s * (1 + push * go.s / d)).toFixed(5)}}) ${{own}}`;
            }};
            place();
            tl.to(go, {{ s: d, duration: d, ease: "none", onUpdate: place }}, t0);
          }} else if (el.classList.contains("vis-card")) {{
            tl.set(el, {{ opacity: visOp }}, t0);
          }} else {{
            tl.set(el, {{ opacity: visOp, scale: 1.0 }}, t0);
            const wantsDrift = (visKind === "still" && visCam !== "static") || visCam === "push" || visCam === "ken_burns";
            if (wantsDrift) {{
              tl.fromTo(el, {{ scale: 1.0 }}, {{ scale: {1.02 if use_avatar_right else 1.04}, duration: d, ease: "none", immediateRender: false }}, t0);
            }}
          }}
          if (t1 < {duration:.4f} - 0.05) tl.set(el, {{ opacity: 0 }}, t1);
        }});
        // Optional foreground subject matte compositor for `behind-head` text depth sandwich
        const fgCanvas = document.getElementById("fg-matte-canvas");
        const presVid = document.getElementById("presenter-video");
        const matteVid = document.getElementById("presenter-matte");
        if (fgCanvas && presVid && matteVid) {{
          const ctx = fgCanvas.getContext("2d");
          const buf = document.createElement("canvas");
          buf.width = fgCanvas.width; buf.height = fgCanvas.height;
          const bctx = buf.getContext("2d");
          const drawCover = (c, vid, cw, ch) => {{
            const vw = vid.videoWidth || cw, vh = vid.videoHeight || ch;
            const scale = Math.max(cw / vw, ch / vh);
            const dw = vw * scale, dh = vh * scale;
            const dx = (cw - dw) * 0.5, dy = (ch - dh) * 0.22;   // matches CSS object-position: 50% 22%
            c.drawImage(vid, dx, dy, dw, dh);
          }};
          const renderMatte = () => {{
            if (presVid.readyState < 2 || matteVid.readyState < 2) return;
            const cw = fgCanvas.width, ch = fgCanvas.height;
            ctx.clearRect(0, 0, cw, ch);
            drawCover(ctx, presVid, cw, ch);
            bctx.clearRect(0, 0, cw, ch);
            drawCover(bctx, matteVid, cw, ch);
            const fg = ctx.getImageData(0, 0, cw, ch);
            const mk = bctx.getImageData(0, 0, cw, ch);
            for (let i = 0; i < fg.data.length; i += 4) fg.data[i + 3] = mk.data[i];
            ctx.putImageData(fg, 0, 0);
          }};
          tl.eventCallback("onUpdate", renderMatte);
          presVid.addEventListener("seeked", renderMatte);
          matteVid.addEventListener("seeked", renderMatte);
        }}
        // The presenter leaves the card where the plan says: `full` fills the frame, `off` hides the card.
        const card = document.getElementById("avatar-card");
        const caps = document.querySelectorAll("#oc-captions .cap");
        if (card) {{
          const inCard = {{ top: "9.5%", bottom: "9.5%", right: "5.5%", width: "31%", borderRadius: {round(short * 0.026)}, borderWidth: 2, opacity: 1, scale: 1 }};
          const looks = {{
            card: inCard,
            full: {{ top: "0%", bottom: "0%", right: "0%", width: "100%", borderRadius: 0, borderWidth: 0, opacity: 1, scale: 1 }},
            off: {{ ...inCard, opacity: 0, scale: 0.96 }},
          }};
          if ("{start_look}" !== "card") OpenClipsTimeline.set(card, looks["{start_look}"]);   // moves come only with the card on the page
          const sight = {json.dumps(sight)};
          {json.dumps(card_moves)}.forEach((m) => {{
            tl.fromTo(card, looks[m.from], {{ ...looks[m.to], duration: m.s, ease: "power3.inOut", immediateRender: false }}, m.at);
            if (sight[m.from] !== sight[m.to]) {{   // the face stays in the crop while the crop changes its shape
              tl.fromTo(card.querySelector(".avatar-media"), {{ objectPosition: sight[m.from] }},
                {{ objectPosition: sight[m.to], duration: m.s, ease: "power3.inOut", immediateRender: false }}, m.at);
            }}
          }});
          {json.dumps(framing)}.forEach((span) => {{
            if (caps.length) {{
              tl.set(caps, {{ right: "6.5%", textAlign: "center" }}, span.start);
              tl.set(caps, {{ right: "40%", textAlign: "left" }}, span.end);
            }}
          }});
        }}
        const sheet = document.getElementById("end-card");
        if (sheet) {{
          const at = parseFloat(sheet.dataset.t0);
          OpenClipsTimeline.set(sheet, {{ yPercent: 100, opacity: 0 }});
          tl.set(sheet, {{ opacity: 1 }}, at);
          tl.fromTo(sheet, {{ yPercent: 100 }}, {{ yPercent: 0, duration: parseFloat(sheet.dataset.push), ease: "power3.out", immediateRender: false }}, at);
          tl.fromTo(sheet.querySelectorAll(".end-logo, .end-head, .mg-list li, .end-row"), {{ opacity: 0, y: 26 }},
            {{ opacity: 1, y: 0, duration: 0.45, stagger: 0.09, ease: "expo.out", immediateRender: false }}, at + 0.25);
        }}
        const k = {short / 1080:.4f};
        const blur = (px) => `blur(${{(px * k).toFixed(1)}}px)`;
        function words(root) {{   // each word in its own span, so it can move alone
          const out = [];
          const walk = (node) => Array.from(node.childNodes).forEach((n) => {{
            if (n.nodeType === 1) return walk(n);
            if (n.nodeType !== 3) return;
            const parts = document.createDocumentFragment();
            n.textContent.split(/(\\s+)/).forEach((part) => {{
              if (!part.trim()) return part && parts.append(part);
              const w = document.createElement("span");
              w.className = "w";
              w.textContent = part;
              parts.append(w);
              out.push(w);
            }});
            n.replaceWith(parts);
          }});
          walk(root);
          return out;
        }}
        function rise(ws, at, stagger, dur, lift, soft, wordStarts) {{   // words rise into place (and focus) one by one or on exact Scribe timestamps
          OpenClipsTimeline.set(ws, {{ opacity: 0, y: lift * k, filter: blur(soft) }});
          if (Array.isArray(wordStarts) && wordStarts.length === ws.length) {{
            ws.forEach((wEl, i) => {{
              const wt = Math.max(at, parseFloat(wordStarts[i]));
              tl.fromTo(wEl, {{ opacity: 0, y: lift * k, filter: blur(soft) }},
                {{ opacity: 1, y: 0, filter: blur(0), duration: dur, ease: "power3.out", immediateRender: false }}, wt);
            }});
            return;
          }}
          tl.fromTo(ws, {{ opacity: 0, y: lift * k, filter: blur(soft) }},
            {{ opacity: 1, y: 0, filter: blur(0), duration: dur, stagger: stagger, ease: "power3.out", immediateRender: false }}, at);
        }}
        function track(el, at) {{   // the line closes in as from 0.028 em wider tracking: each word (or chip) moves in x
          const mid = (r) => r.left + r.width / 2, c = mid(el.getBoundingClientRect());   // (a tween of letter-spacing reflows
          Array.from(el.children).map((u) => [u, (mid(u.getBoundingClientRect()) - c) * 0.05])   // the text: lint refuses it)
            .forEach(([u, dx]) => tl.fromTo(u, {{ x: dx }}, {{ x: 0, duration: 1.0, ease: "power3.out" }}, at));
        }}
        function endWords(root, at, t1, kinetic, opts) {{   // the end frame's word-by-word choreography (scales to duration)
          const cfg = opts || {{}};
          const avail = Math.max(0.8, (t1 || (at + 3.6)) - at);
          const ts = Math.min(1.0, Math.max(0.42, avail / 3.6));
          const logoDur = cfg.logoDur != null ? cfg.logoDur : 1.0;
          const ruleDelay = cfg.ruleDelay != null ? cfg.ruleDelay : 0.45;
          const headDelay = cfg.headDelay != null ? cfg.headDelay : (kinetic ? 0.36 : 0.72);
          const urlDelay = cfg.urlDelay != null ? cfg.urlDelay : (kinetic ? 1.35 : 1.55);
          const eTl = OpenClipsTimeline.timeline();
          const logo = root.querySelector(".end-logo"), rule = root.querySelector(".end-rule");
          const head = root.querySelector(".frame-head, .fade-head"), url = root.querySelector(".frame-url, .fade-url");
          if (logo) eTl.fromTo(logo, {{ opacity: 0, y: 22 * k, scale: 0.96, filter: blur(10) }},
            {{ opacity: 1, y: 0, scale: 1, filter: blur(0), duration: logoDur, ease: "power3.out" }}, 0);
          if (rule) eTl.fromTo(rule, {{ scaleX: 0 }}, {{ scaleX: 1, duration: 0.72, ease: "power3.out" }}, ruleDelay);
          if (head) {{
            const hAt = headDelay;
            eTl.set(head, {{ opacity: 1 }}, hAt);
            if (kinetic) {{
              eTl.fromTo(words(head), {{ opacity: 0, y: 22 * k, scale: 0.97, filter: blur(8) }},
                {{ opacity: 1, y: 0, scale: 1, filter: blur(0), duration: 0.72, stagger: 0.13, ease: "power3.out" }}, hAt);
            }} else {{
              eTl.fromTo(words(head), {{ opacity: 0, y: 24 * k, filter: blur(14) }},
                {{ opacity: 1, y: 0, filter: blur(0), duration: 0.78, stagger: 0.12, ease: "power3.out" }}, hAt);
              track(head, at + hAt * ts);
            }}
            tl.fromTo(head, {{ scale: 1 }}, {{ scale: 1.015, duration: Math.max(0.1, t1 - (at + hAt * ts)), ease: "sine.inOut" }}, at + hAt * ts);
          }}
          if (url) eTl.fromTo(url, {{ opacity: 0, y: 10 * k, filter: blur(6) }},
            {{ opacity: 1, y: 0, filter: blur(0), duration: 1.0, ease: "power3.out" }}, urlDelay);
          if (ts < 1.0) eTl.timeScale(1.0 / ts);
          tl.add(eTl, at);
        }}
        const frame = document.getElementById("end-frame");
        if (frame) {{
          const at = parseFloat(frame.dataset.t0);
          tl.fromTo(frame.querySelector(".frame-shade"), {{ opacity: 0 }}, {{ opacity: 1, duration: {2 * FADE_S}, ease: "power2.inOut", immediateRender: false }}, at);
          endWords(frame, at + 0.25, {duration:.4f}, false);
        }}
        const fadeEnd = document.getElementById("end-fade");
        if (fadeEnd) {{
          const at = parseFloat(fadeEnd.dataset.t0);
          const fs = parseFloat(fadeEnd.dataset.fade || "{FADE_S}");
          const hasLogo = !!fadeEnd.querySelector(".end-logo");
          const logoDur = Math.max(0.45, Math.min(0.85, fs));
          tl.fromTo(fadeEnd.querySelector(".fade-backdrop"), {{ opacity: 0 }}, {{ opacity: 1, duration: fs, ease: "power2.inOut", immediateRender: false }}, at);
          endWords(fadeEnd, at, parseFloat(fadeEnd.dataset.t1), fadeEnd.dataset.mode === "kinetic_poster_close", {{
            logoDur: logoDur,
            ruleDelay: 0.35,
            headDelay: hasLogo ? 0.45 : 0.0,
            urlDelay: hasLogo ? 1.15 : 0.85,
          }});
        }}
        const depthEnd = document.getElementById("end-depth");
        if (depthEnd) {{
          const at = parseFloat(depthEnd.dataset.t0);
          const t1 = parseFloat(depthEnd.dataset.t1);
          tl.fromTo(depthEnd.querySelector(".depth-shade"), {{ opacity: 0 }}, {{ opacity: 1, duration: 0.55, ease: "power2.inOut", immediateRender: false }}, at);
          const wm = depthEnd.querySelector(".depth-wm");
          if (wm) tl.fromTo(wm, {{ opacity: 0, scale: 1.08 }}, {{ opacity: 0.10, scale: 1.0, duration: 1.1, ease: "power3.out", immediateRender: false }}, at + 0.15);
          endWords(depthEnd, at + 0.25, t1, false);
        }}
        const pillEnd = document.getElementById("end-pill");
        if (pillEnd) {{
          const at = parseFloat(pillEnd.dataset.t0);
          const pill = pillEnd.querySelector(".action-pill");
          if (pill) tl.fromTo(pill, {{ opacity: 0, y: 32 * k, scale: 0.94 }},
            {{ opacity: 1, y: 0, scale: 1, duration: 0.52, ease: "back.out(1.6)", immediateRender: false }}, at);
        }}
        {_JOIN_SCRIPT if joins_html else ""}{_SEQUENCE_SCRIPT if sequences else ""}document.querySelectorAll(".beat").forEach((el) => {{
          const t0 = parseFloat(el.dataset.t0 || "0");
          const t1 = parseFloat(el.dataset.t1 || "{duration:.4f}");
          const durIn = Math.min(0.45, Math.max(0.14, (t1 - t0) * 0.22));
          if (el.dataset.widget === "stacked-hook-box") {{
            if (t0 <= 0.01) {{
              OpenClipsTimeline.set(el, {{ opacity: 1, y: 0 }});
            }} else {{
              OpenClipsTimeline.set(el, {{ opacity: 0, y: 0 }});
              tl.set(el, {{ opacity: 1 }}, t0);
            }}
            if (t1 < {duration:.4f} - 0.05) {{
              tl.set(el, {{ opacity: 0 }}, t1);
            }}
            return;
          }}
          const standalone = el.classList.contains("oc-solo");
          if (standalone) {{
            OpenClipsTimeline.set(el, {{ opacity: t0 === 0 ? 1 : 0 }});
            if (t0 > 0) tl.set(el, {{ opacity: 1 }}, t0);
            if (t1 < {duration:.4f}) tl.set(el, {{ opacity: 0 }}, t1);
          }} else if (el.classList.contains("d-floating")) {{
            tl.fromTo(el, {{ opacity: 0, y: 18 * k, scale: 0.88 }}, {{ opacity: 1, y: 0, scale: 1, duration: 0.36, ease: "back.out(2.0)", immediateRender: false }}, t0);
          }} else if (el.classList.contains("pos-behind-subject")) {{
            tl.fromTo(el, {{ opacity: 0, scale: 0.90 }}, {{ opacity: 1, scale: 1.0, duration: 0.42, ease: "expo.out", immediateRender: false }}, t0);
          }} else {{
            tl.fromTo(el, {{ opacity: 0, y: 24 }}, {{ opacity: 1, y: 0, duration: durIn, ease: "expo.out", immediateRender: false }}, t0);
          }}
          const tiles = el.querySelectorAll(".icon-tile, .ui-row");
          if (tiles.length) {{
            OpenClipsTimeline.set(tiles, {{ opacity: 0, y: 28, scale: 0.94 }});
            tl.fromTo(
              tiles,
              {{ opacity: 0, y: 28, scale: 0.94 }},
              {{ opacity: 1, y: 0, scale: 1.0, duration: 0.45, stagger: 0.11, ease: "expo.out", immediateRender: false }},
              t0 + 0.08
            );
          }}
          // Video widget choreography (`kit/video/widgets/`): always `OpenClipsTimeline.set` before `tl.fromTo`
          const stage = el.querySelector(".w-product-stage");
          if (stage) {{
            const cues = stage.querySelectorAll(".wps-word");
            const world = stage.querySelector(".wps-world");
            // Measure the actual Kit faces once after fonts.ready. Leave room for two balanced lines.
            stage.querySelectorAll(".wps-word, .wps-label, .wps-kicker").forEach((line) => {{
              if (!line.textContent) return;
              let size = Math.max({min_px}, parseFloat(getComputedStyle(line).fontSize));
              line.style.fontSize = size + "px";
              while (size > {min_px} && (line.scrollHeight > line.clientHeight + 1 || line.scrollWidth > line.clientWidth + 1)) {{
                size = Math.max({min_px}, size - 2);
                line.style.fontSize = size + "px";
              }}
            }});
            // The package never exits. The new headline is already readable on its first frame.
            let pose = {{ "--wps-turn": -1, "--wps-lift": .4, "--wps-key": .12 }};
            OpenClipsTimeline.set(world, pose);
            cues.forEach((line, i) => {{
              const at = Number(line.dataset.revealAt);
              const end = i + 1 < cues.length ? Number(cues[i + 1].dataset.revealAt) : t1;
              const span = Math.max(0, end - at);
              OpenClipsTimeline.set(line, {{ opacity: 0, yPercent: 6 }});
              tl.set(line, {{ opacity: 1 }}, at);
              tl.fromTo(line, {{ yPercent: 6 }}, {{ yPercent: 0, duration: Math.min(.24, span * .35),
                ease: "power3.out", immediateRender: false }}, at);
              if (i + 1 < cues.length) tl.set(line, {{ opacity: 0 }}, end);
              const last = i > 0 && i === cues.length - 1;
              const next = {{
                "--wps-turn": last ? 0 : i % 2 ? .89 : -.64,
                "--wps-lift": last ? .06 : i % 2 ? .9 : .25,
                "--wps-key": last ? .48 : i % 2 ? 1 : .06
              }};
              tl.fromTo(world, pose, {{ ...next, duration: span, ease: "sine.inOut", immediateRender: false }}, at);
              pose = next;
            }});
          }}
          const rbRows = el.querySelectorAll(".w-rb-row");
          if (rbRows.length && !el.dataset.sequence) {{
            rbRows.forEach((row) => {{
              const at = parseFloat(row.dataset.revealAt || String(t0 + 0.08));
              OpenClipsTimeline.set(row, {{ opacity: 0, y: 22 * k, scale: 0.96 }});
              tl.fromTo(row, {{ opacity: 0, y: 22 * k, scale: 0.96 }},
                {{ opacity: 1, y: 0, scale: 1.0, duration: 0.34, ease: "power3.out", immediateRender: false }}, at);
            }});
          }}
          const bcrFills = el.querySelectorAll(".w-bcr-fill");
          if (bcrFills.length) {{
            bcrFills.forEach((fill) => {{
              const at = parseFloat(fill.dataset.revealAt || String(t0 + 0.1));
              OpenClipsTimeline.set(fill, {{ scaleX: 0 }});
              tl.fromTo(fill, {{ scaleX: 0 }},
                {{ scaleX: 1, duration: 0.48, ease: "power3.out", immediateRender: false }}, at);
            }});
          }}
          const aceMsgs = el.querySelectorAll(".w-ace-msg");
          if (aceMsgs.length && !el.dataset.sequence) {{
            aceMsgs.forEach((msg) => {{
              const at = parseFloat(msg.dataset.revealAt || String(t0 + 0.08));
              OpenClipsTimeline.set(msg, {{ opacity: 0, y: 18 * k, scale: 0.96 }});
              tl.fromTo(msg, {{ opacity: 0, y: 18 * k, scale: 0.96 }},
                {{ opacity: 1, y: 0, scale: 1.0, duration: 0.32, ease: "power3.out", immediateRender: false }}, at);
            }});
          }}
          const rowStage = el.querySelector(".w-row-stage");
          if (standalone && (rowStage || ["depth-card-stack", "split-before-after", "glass-title", "stat-counter-roll"].includes(el.dataset.widget))) {{
            const shot = el.firstElementChild;
            const stack = el.dataset.widget === "depth-card-stack";
            const span = Math.max(0, t1 - t0);
            const w = el.clientWidth, h = el.clientHeight, short = Math.min(w, h);
            const box = el.getBoundingClientRect();
            const safe = JSON.parse(document.getElementById("timeline-data").textContent).canvas?.safe || [0, 0, w, h];
            let top = Math.max(safe[1], h * (h > w ? .136 : .12));
            let bottom = Math.min(safe[3], h * (h > w ? .78 : .86));
            const rest = top;
            let release = t0;
            // Reserve actual text and symbol bounds once. No layout reads during seek.
            if (el.classList.contains("has-overlay")) {{
              document.querySelectorAll(".beat.w-host-stacked-hook-box").forEach(other => {{
                if (+other.dataset.t0 >= t1 || +other.dataset.t1 <= t0) return;
                const r = other.querySelector(".w-stacked-hook-box").getBoundingClientRect();
                const y = (r.top - box.top) * h / box.height, size = r.height * h / box.height;
                if (y + size / 2 < h * .5) {{
                  top = Math.max(top, y + size + (w >= h ? .03 : .055) * short);
                  release = Math.max(release, +other.dataset.t1);
                }} else bottom = Math.min(bottom, y - (w >= h ? .03 : .06) * short);
                if (other.classList.contains("oc-symbol")) shot.style.setProperty("--story-focus", (y + size / 2) + "px");
              }});
            }}
            const close = document.querySelector(".end-frame.anchor-bottom");
            if (close && +close.dataset.t0 < t1) {{
              const copy = close.querySelector(".frame-stack");
              if (copy) bottom = Math.min(bottom, (copy.getBoundingClientRect().top - box.top) * h / box.height - .055 * short);
            }}
            if (stack && bottom - top < .33 * short) shot.classList.add("is-ribbon");
            shot.style.setProperty("--story-min", {min_px} + "px");
            shot.style.setProperty("--story-left", Math.max(safe[0], w * .092) + "px");
            shot.style.setProperty("--story-right", Math.max(w - safe[2], w * .092) + "px");
            shot.style.setProperty("--story-top", top + "px");
            shot.style.setProperty("--story-bottom", (h - bottom) + "px");
            if (rowStage) {{
              // The hidden rows still occupy space. Size the complete list once, before any reveals.
              const blocks = Array.from(shot.children);
              const fields = Array.from(shot.querySelectorAll("*"));
              const fits = px => {{
                shot.style.fontSize = px + "px";
                const gap = parseFloat(getComputedStyle(shot).rowGap);
                const height = blocks.reduce((sum, block) => sum + block.offsetHeight, 0);
                return height + gap * (blocks.length - 1) <= bottom - top &&
                  fields.every(node => node.scrollWidth <= node.clientWidth + 1);
              }};
              let lo = short * .012, hi = short * .066;
              for (let i = 0; i < 9; i++) {{
                const px = (lo + hi) / 2;
                if (fits(px)) lo = px;
                else hi = px;
              }}
              if (!fits(Math.floor(lo))) shot.style.overflowWrap = "anywhere";
              if (el.dataset.sequence) return;
              tl.fromTo(shot, {{ "--row-phase": 0 }},
                {{ "--row-phase": 1, duration: span, ease: "sine.inOut", immediateRender: false }}, t0);
              return;
            }}
            const counter = el.dataset.widget === "stat-counter-roll";
            if (counter || el.dataset.widget === "glass-title") {{
              const title = shot.querySelector(".w-gt-headline, .w-scr-figure");
              const label = shot.querySelector(".w-gt-top, .w-scr-kicker");
              const sub = shot.querySelector(".w-gt-subline, .w-scr-caption");
              const delta = shot.querySelector(".w-scr-delta");
              // Fit once using the actual Kit face. Preserve explicit breaks and literal link text.
              const fit = (line, cap, rows, room) => {{
                if (!line) return;
                line.dir = "auto";
                const css = getComputedStyle(line);
                const pad = parseFloat(css.paddingTop) + parseFloat(css.paddingBottom);
                const width = line.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight);
                const text = document.createRange();
                text.selectNodeContents(line);
                const fits = px => {{
                  line.style.fontSize = px + "px";
                  return text.getBoundingClientRect().width * w / box.width <= width &&
                    line.offsetHeight <= Math.min(room, pad + rows * parseFloat(css.lineHeight) + 1);
                }};
                let lo = {min_px}, hi = Math.max(lo, cap);
                for (let n = 0; n < 9; n++) {{
                  const px = (lo + hi) / 2;
                  if (fits(px)) lo = px;
                  else hi = px;
                }}
                if (!fits(Math.floor(lo))) line.style.overflowWrap = "anywhere";
              }};
              const gap = parseFloat(getComputedStyle(shot).rowGap);
              const room = bottom - top;
              if (counter) {{
                fit(label, .056 * short, 1, room * .18);
                fit(delta, .05 * short, 1, room * .18);
              }}
              fit(sub, .062 * short, 1, room * .28);
              if (sub && parseFloat(sub.style.fontSize) <= Math.max({min_px}, .04 * short)) {{
                // Keep long links legible. Soft wrap points preserve the exact path and case.
                const value = sub.textContent;
                const link = !/\\s/.test(value) && /[/?&]/.test(value);
                if (link) {{
                  sub.replaceChildren();
                  value.split(/(?<=[/?&])/).forEach((part, i) => {{
                    if (i) sub.append(document.createElement("wbr"));
                    sub.append(part);
                  }});
                  sub.style.overflowWrap = "";
                }}
                if (link || counter) fit(sub, .062 * short, 2, room * .32);
              }}
              const left = [label, sub, delta].reduce((h, node) => node ? h - node.offsetHeight - gap : h, room);
              if (counter) {{
                // Measure the literal value and its unit together. Keep a long unit readable below the figure.
                fit(title, .4 * short, 1, left);
                const unit = title.querySelector(".w-scr-unit");
                if (unit && parseFloat(title.style.fontSize) < .16 * short) {{
                  title.classList.add("is-stacked");
                  fit(unit, .09 * short, 2, left * .36);
                  fit(title.querySelector(".w-scr-value"), .36 * short, 1, left - unit.offsetHeight);
                }}
              }} else {{
                const lines = title.textContent.split("\\n").length;
                const rows = lines > 1 ? lines : title.textContent.length <= 12 ? 1 : title.textContent.length > 36 ? 3 : 2;
                fit(title, .25 * short, rows, left);
              }}
              if (el.dataset.sequence) return;
              OpenClipsTimeline.set(shot, {{ "--gt-phase": 0 }});
              tl.fromTo(shot, {{ "--gt-phase": 0 }},
                {{ "--gt-phase": 1, duration: span, ease: "sine.inOut", immediateRender: false }}, t0);
              [label, title, sub, delta].forEach((node, i) => {{
                if (!node) return;
                const lift = .025 * short * (i + 1);
                tl.fromTo(node, {{ y: lift }}, {{ y: 0, duration: Math.min(.58, span * .32),
                  ease: "power3.out", immediateRender: false }}, t0);
              }});
              return;
            }}
            const panels = Array.from(shot.querySelectorAll(stack ? ".w-dcs-card" : ".w-sba-pane"));
            panels.forEach(panel => {{
              const labels = Array.from(panel.children);
              const fits = scale => {{
                panel.style.setProperty("--fit", scale);
                const bounds = panel.getBoundingClientRect();
                return labels.every(label => {{
                  const r = label.getBoundingClientRect();
                  if (el.dataset.sequence && label.classList.contains("w-sba-val")) {{
                    const lines = label.textContent.split("\\n").length;
                    if (lines > 1 && label.offsetHeight > lines * parseFloat(getComputedStyle(label).lineHeight) + 1) return false;
                  }}
                  return label.scrollWidth <= label.clientWidth + 1 &&
                    r.top >= bounds.top + .02 * short && r.bottom <= bounds.bottom - .02 * short;
                }});
              }};
              if (fits(1)) return;
              let lo = .18, hi = 1;
              for (let i = 0; i < 8; i++) {{
                const scale = (lo + hi) / 2;
                if (fits(scale)) lo = scale;
                else hi = scale;
              }}
              if (!fits(lo)) panel.querySelectorAll(".w-dcs-headline,.w-dcs-stat,.w-sba-val").forEach(label => {{
                label.style.overflowWrap = "anywhere";
              }});
            }});
            if (stack) {{
              if (release > t0 && release < t1 && !shot.classList.contains("is-ribbon")) {{
                tl.fromTo(shot, {{ "--story-top": top + "px" }}, {{ "--story-top": rest + "px",
                  duration: Math.min(.45, (t1 - release) * .35), ease: "power3.out", immediateRender: false }}, release);
              }}
              OpenClipsTimeline.set(shot, {{ "--travel": 0 }});
              tl.fromTo(shot, {{ "--travel": 0 }}, {{ "--travel": 1, duration: span, ease: "none", immediateRender: false }}, t0);
              const deck = shot.querySelector(".w-dcs-deck");
              const times = panels.map(card => +card.dataset.soloAt);
              for (let n = 1; n < times.length; n++) times[n] = Math.max(times[n], times[n - 1]);
              OpenClipsTimeline.set(deck, {{ "--turn": 0 }});
              panels.forEach((card, i) => {{
                const at = times[i], step = Math.max(0, (times[i + 1] ?? t1) - at);
                const land = Math.min(.4, .38 * step);
                const side = i % 2 ? 1 : -1;
                // A cut between opaque sheets keeps the active copy legible on every frame.
                OpenClipsTimeline.set(card, {{ opacity: i ? 0 : 1, "--elapsed": 0 }});
                if (i) tl.set(panels[i - 1], {{ opacity: 0 }}, at);
                tl.set(card, {{ opacity: 1 }}, at);
                tl.fromTo(card, {{ yPercent: 3, rotation: side * 2.4, scale: .94 }},
                  {{ yPercent: 0, rotation: 0, scale: 1, duration: land, ease: "power3.out", immediateRender: false }}, at);
                tl.fromTo(deck, {{ "--turn": side }},
                  {{ "--turn": 0, duration: land, ease: "power2.out", immediateRender: false }}, at);
                tl.fromTo(card, {{ "--elapsed": 0 }},
                  {{ "--elapsed": 1, duration: step, ease: "none", immediateRender: false }}, at);
              }});
            }} else {{
              const linked = Boolean(el.dataset.sequence);
              const land = linked ? Math.min(.88, span * .36) : Math.min(.42, span * .26);
              const mark = Math.min(+panels[1].dataset.revealAt, t0 + span * .35);
              OpenClipsTimeline.set(shot, {{ "--handoff": 0, "--drift": 0 }});
              tl.fromTo(shot, {{ "--handoff": 0 }},
                {{ "--handoff": 1, duration: land, ease: linked ? "sine.inOut" : "power2.inOut", immediateRender: false }}, mark - land * .5);
              // Present numeric results whole at the authored cue, including currencies and units.
              if (linked && /[0-9]/.test(panels[1].querySelector(".w-sba-val").textContent)) {{
                panels[1].style.clipPath = "none";
                OpenClipsTimeline.set(panels[1], {{ opacity: 0 }});
                tl.set(panels[1], {{ opacity: 1 }}, mark);
              }}
              if (linked && t1 < +el.dataset.sequence.split(" ")[1]) {{
                const leave = Math.min(.4, span * .2);
                tl.fromTo(shot, {{ "--retire": 0 }}, {{ "--retire": 1, duration: leave,
                  ease: "power2.in", immediateRender: false }}, t1 - leave);
              }}
              tl.fromTo(shot, {{ "--drift": 0 }}, {{ "--drift": 1, duration: span, ease: "none", immediateRender: false }}, t0);
            }}
            return;
          }}
          const dcsCards = Array.from(el.querySelectorAll(".w-dcs-card"));
          if (dcsCards.length) {{
            dcsCards.forEach((card, cIdx) => {{
              const at = parseFloat(card.dataset.revealAt || String(t0 + 0.08 + cIdx * 0.22));
              OpenClipsTimeline.set(card, {{ opacity: 0, y: 34 * k, scale: 0.94 }});
              tl.fromTo(card, {{ opacity: 0, y: 34 * k, scale: 0.94 }},
                {{ opacity: 1, y: 0, scale: 1.0, duration: 0.38, ease: "power3.out", immediateRender: false }}, at);
              if (cIdx > 0) {{
                const prev = dcsCards[cIdx - 1];
                tl.to(prev, {{ scale: 0.96, opacity: 0.84, duration: 0.3, ease: "power2.out", immediateRender: false }}, at);
              }}
            }});
          }}
          const erTiles = el.querySelectorAll(".w-er-tile");
          if (erTiles.length) {{
            erTiles.forEach((tile) => {{
              const at = parseFloat(tile.dataset.revealAt || String(t0 + 0.1));
              const ph = tile.querySelector(".w-er-placeholder");
              const sym = tile.querySelector(".w-er-symbol");
              if (sym) {{
                OpenClipsTimeline.set(sym, {{ opacity: 0, scale: 0.55 }});
                tl.fromTo(sym, {{ opacity: 0, scale: 0.55 }},
                  {{ opacity: 1, scale: 1.0, duration: 0.32, ease: "back.out(2.0)", immediateRender: false }}, at);
              }}
              if (ph) {{
                OpenClipsTimeline.set(ph, {{ opacity: 0.35, scale: 1 }});
                tl.fromTo(ph, {{ opacity: 0.35, scale: 1 }},
                  {{ opacity: 0, scale: 0.7, duration: 0.2, ease: "power2.in", immediateRender: false }}, at);
              }}
            }});
          }}
          const ktsWords = el.querySelectorAll(".w-kts-word");
          const dial = el.querySelector(".w-kinetic-type-swap.is-spotlight .w-kts-progress");
          if (ktsWords.length && el.classList.contains("oc-solo") && dial) {{
            const stack = el.querySelector(".w-kts-stack");
            const ticks = dial.querySelectorAll("i");
            const cues = Array.from(ktsWords, word => ({{ word, at: Number(word.dataset.revealAt) }}))
              .sort((a, b) => a.at - b.at);
            const edge = Math.min(el.clientWidth, el.clientHeight);
            const box = getComputedStyle(stack.parentElement);
            let room = el.clientHeight - parseFloat(box.paddingTop) - parseFloat(box.paddingBottom);
            el.querySelectorAll(".w-kts-kicker, .w-kts-prefix, .w-kts-suffix").forEach(label => {{
              const css = getComputedStyle(label);
              room -= label.offsetHeight + parseFloat(css.marginTop) + parseFloat(css.marginBottom);
            }});
            OpenClipsTimeline.set(dial, {{ "--kts-phase": 0 }});
            cues.forEach(({{ word, at }}, idx) => {{
              // Measure only at build time after Kit fonts load. No reflow during playback.
              word.dir = "auto";
              const parts = words(word);
              let lo = Math.max(30, Math.min(edge * .06, 36)), hi = edge * .32;
              const rows = (parts.length === 3 && word.textContent.length > 18) || parts.length > 5 ? 3 : 2;
              for (let pass = 0; pass < 9; pass++) {{
                const px = (lo + hi) / 2;
                word.style.fontSize = px + "px";
                if (word.scrollWidth > word.clientWidth || word.offsetHeight > Math.min(room, rows * px + 1)) hi = px;
                else lo = px;
              }}
              word.style.fontSize = Math.floor(lo) + "px";
              if (word.scrollWidth > word.clientWidth) {{
                word.style.overflowWrap = "anywhere";
                parts.forEach(part => part.style.maxWidth = "100%");
              }}
              const until = cues[idx + 1]?.at ?? t1;
              const step = Math.max(0, until - at);
              const from = idx / ktsWords.length, to = (idx + 1) / ktsWords.length;
              ticks[idx]?.style.setProperty("--kts-phase", from);
              tl.fromTo(dial, {{ "--kts-phase": from }},
                {{ "--kts-phase": to, duration: step, ease: "sine.inOut", immediateRender: false }}, at);
              OpenClipsTimeline.set(word, {{ opacity: 0 }});
              tl.set(word, {{ opacity: 1 }}, at);
              if (idx) tl.set(cues[idx - 1].word, {{ opacity: 0 }}, at);
              if (el.dataset.sequence) return;
              const snap = Math.min(.32, step * .36);
              OpenClipsTimeline.set(parts, {{ yPercent: 6, scale: .84 }});
              tl.fromTo(parts, {{ yPercent: 6, scale: .84 }},
                {{ yPercent: 0, scale: 1, duration: snap, stagger: snap * .21 / Math.max(1, parts.length), ease: "power3.out", immediateRender: false }}, at);
              tl.fromTo(word, {{ scale: .967 }},
                {{ scale: 1, duration: step, ease: "sine.inOut", immediateRender: false }}, at);
            }});
          }} else if (ktsWords.length) {{
            const progress = el.querySelectorAll(".w-kts-progress i");
            ktsWords.forEach((word, idx) => {{
              const at = parseFloat(word.dataset.revealAt || String(t0 + 0.08));
              if (progress.length) {{
                OpenClipsTimeline.set(progress[idx], {{ opacity: 0.16 }});
                tl.set(progress[idx], {{ opacity: 1 }}, at);
                if (idx > 0) {{
                  tl.set(ktsWords[idx - 1], {{ opacity: 0 }}, at);
                }}
              }}
              OpenClipsTimeline.set(word, {{ opacity: 0, y: 20 * k, scale: 0.88 }});
              tl.fromTo(word, {{ opacity: 0, y: 20 * k, scale: 0.88 }},
                {{ opacity: 1, y: 0, scale: 1.0, duration: 0.28, ease: "back.out(1.6)", immediateRender: false }}, at);
            }});
          }}
          const cdhLines = el.querySelectorAll(".w-cdh-line");
          if (cdhLines.length) {{
            cdhLines.forEach((ln) => {{
              const at = parseFloat(ln.dataset.revealAt || String(t0 + 0.08));
              OpenClipsTimeline.set(ln, {{ opacity: 0, x: -16 * k }});
              tl.fromTo(ln, {{ opacity: 0, x: -16 * k }},
                {{ opacity: 1, x: 0, duration: 0.26, ease: "power2.out", immediateRender: false }}, at);
            }});
          }}
          const sbaAfter = el.querySelector(".w-sba-pane.is-after");
          if (sbaAfter) {{
            const at = parseFloat(sbaAfter.dataset.revealAt || String(t0 + 0.25));
            OpenClipsTimeline.set(sbaAfter, {{ opacity: 0, x: 24 * k, scale: 0.96 }});
            tl.fromTo(sbaAfter, {{ opacity: 0, x: 24 * k, scale: 0.96 }},
              {{ opacity: 1, x: 0, scale: 1.0, duration: 0.38, ease: "power3.out", immediateRender: false }}, at);
          }}
          const fnsCards = el.querySelectorAll(".w-fns-card");
          if (fnsCards.length) {{
            fnsCards.forEach((card) => {{
              const at = parseFloat(card.dataset.revealAt || String(t0 + 0.08));
              OpenClipsTimeline.set(card, {{ opacity: 0, y: -22 * k, scale: 0.94 }});
              tl.fromTo(card, {{ opacity: 0, y: -22 * k, scale: 0.94 }},
                {{ opacity: 1, y: 0, scale: 1.0, duration: 0.34, ease: "back.out(1.4)", immediateRender: false }}, at);
            }});
          }}
          if (!standalone && t1 < {duration:.4f} - 0.05) {{
            tl.fromTo(el, {{ opacity: 1, y: 0 }}, {{ opacity: 0, y: -14, duration: 0.22, ease: "power2.in", immediateRender: false }}, Math.max(t0 + durIn, t1 - 0.22));
          }}
        }});
        {"stageSequenceCopy();" if sequences else ""}
        function layoutJoinedBox(capEl) {{
          const bg = capEl.querySelector(".jb-bg"), fg = capEl.querySelector(".jb-fg");
          if (!bg || !fg) return;
          bg.innerHTML = "";
          const range = document.createRange();
          range.selectNodeContents(fg);
          const rects = Array.from(range.getClientRects()).filter((r) => r.width > 1 && r.height > 1);
          if (!rects.length) return;
          const host = capEl.getBoundingClientRect();
          const padX = Math.max(10, Math.round(parseFloat(getComputedStyle(capEl).fontSize || "48") * 0.28));
          const padY = Math.max(4, Math.round(parseFloat(getComputedStyle(capEl).fontSize || "48") * 0.10));
          // Merge rects sharing the same visual line
          const lines = [];
          rects.forEach((r) => {{
            const prev = lines[lines.length - 1];
            if (prev && Math.abs(prev.top - r.top) < r.height * 0.45) {{
              prev.left = Math.min(prev.left, r.left);
              prev.right = Math.max(prev.right, r.right);
              prev.top = Math.min(prev.top, r.top);
              prev.bottom = Math.max(prev.bottom, r.bottom);
            }} else {{
              lines.push({{ left: r.left, right: r.right, top: r.top, bottom: r.bottom }});
            }}
          }});
          lines.forEach((ln, i) => {{
            const box = document.createElement("span");
            box.className = "jb-rect";
            box.style.left = (ln.left - host.left - padX) + "px";
            box.style.top = (ln.top - host.top - padY) + "px";
            box.style.width = (ln.right - ln.left + padX * 2) + "px";
            box.style.height = (ln.bottom - ln.top + padY * 2) + "px";
            bg.appendChild(box);
            if (i > 0) {{
              const prev = lines[i - 1];
              const overlapL = Math.max(prev.left, ln.left) - host.left;
              const overlapR = Math.min(prev.right, ln.right) - host.left;
              if (overlapR > overlapL) {{
                const bridge = document.createElement("span");
                bridge.className = "jb-bridge";
                bridge.style.left = overlapL + "px";
                bridge.style.top = (prev.bottom - host.top - padY) + "px";
                bridge.style.width = (overlapR - overlapL) + "px";
                bridge.style.height = Math.max(4, (ln.top - prev.bottom) + padY * 2) + "px";
                bg.appendChild(bridge);
              }}
            }}
          }});
        }}
        const CAP_REGION_TRACK = {cap_region_json};
        document.querySelectorAll(".cap").forEach((el) => {{
          if (el.dataset.stress === "joined-box") {{
            layoutJoinedBox(el);
          }}
          const t0 = parseFloat(el.dataset.t0 || "0");
          const t1 = parseFloat(el.dataset.t1 || "{duration:.4f}");
          const f = Math.min({FADE_S}, (t1 - t0) / 3);
          const bare = el.classList.contains("bare");
          const line = el.querySelector(".jb-fg") || el.firstElementChild;
          const wStarts = el.dataset.wordStarts ? JSON.parse(el.dataset.wordStarts) : null;
          const wordAt = (ws, idx, stagger) => (Array.isArray(wStarts) && wStarts.length === ws.length && idx >= 0 && idx < wStarts.length)
            ? Math.max(t0, parseFloat(wStarts[idx])) : (t0 + Math.max(0, idx) * stagger);
          if (el.dataset.motion === "editorial") {{   // rise into focus word by word (Scribe-synced when timestamps present)
            const ws = words(line), out = Math.min(0.42, (t1 - t0) / 4), [stagger, dur] = {list(WORD_TIMES["editorial"])};
            OpenClipsTimeline.set(el, {{ opacity: 0, y: 0, filter: blur(0) }});
            tl.set(el, {{ opacity: 1, y: 0, filter: blur(0) }}, t0);
            if (bare) {{   // the soft shade fades in and out on its own
              OpenClipsTimeline.set(el, {{ "--shade": 0 }});
              tl.fromTo(el, {{ "--shade": 0 }}, {{ "--shade": 1, duration: f, ease: "power2.inOut", immediateRender: false }}, t0);
              tl.fromTo(el, {{ "--shade": 1 }}, {{ "--shade": 0, duration: f, ease: "power2.inOut", immediateRender: false }}, t1 - f);
            }}
            rise(ws, t0, stagger, dur, 26, 16, wStarts);
            line.querySelectorAll(".cap-stress-chip").forEach((s) => {{   // a chip comes in with its word
              const idx = ws.indexOf(s.querySelector(".w"));
              OpenClipsTimeline.set(s, {{ opacity: 0, scale: 0.85 }});
              tl.fromTo(s, {{ opacity: 0, scale: 0.85 }}, {{ opacity: 1, scale: 1, duration: dur, ease: "power3.out", immediateRender: false }}, wordAt(ws, idx, stagger));
            }});
            track(line, t0);
            tl.fromTo(line, {{ scale: 1, y: 0 }}, {{ scale: 1.015, y: -4 * k, duration: t1 - t0, ease: "sine.inOut", immediateRender: false }}, t0);
            const keys = bare ? line.querySelectorAll(".cap-stress-accent") : [];
            if (keys.length) {{   // the hairline draws out under the last keyword as it lands
              const key = keys[keys.length - 1], kw = key.querySelectorAll(".w");
              key.classList.add("ruled");
              const lastIdx = ws.indexOf(kw[kw.length - 1]);
              OpenClipsTimeline.set(key, {{ "--rule": 0 }});
              tl.fromTo(key, {{ "--rule": 0 }}, {{ "--rule": 1, duration: 0.75, ease: "power3.out", immediateRender: false }}, wordAt(ws, lastIdx, stagger) + dur - 0.15);
            }}
            tl.fromTo(el, {{ opacity: 1, y: 0, filter: blur(0) }}, {{ opacity: 0, y: -12 * k, filter: blur(6), duration: out, ease: "power2.in", immediateRender: false }}, t1 - out);
            return;
          }}
          if (el.dataset.motion === "kinetic") {{   // snap up word by word on Scribe voice cadence; stressed words pop crisply
            const ws = words(line), [stagger, dur] = {list(WORD_TIMES["kinetic"])};
            const snapDur = Math.min(dur, 0.14);
            const boxed = !/bare|outline/.test(el.className);
            OpenClipsTimeline.set(el, {{ opacity: 0 }});
            tl.set(el, {{ opacity: 1 }}, t0);
            if (boxed) {{
              // show full phrase in boxed captions immediately so the box never opens half-empty;
              // highlight each spoken word cleanly on its Scribe timestamp and pop stressed spans.
              tl.fromTo(line, {{ scale: 0.94 }}, {{ scale: 1, duration: 0.14, ease: "power3.out", immediateRender: false }}, t0);
              OpenClipsTimeline.set(ws, {{ opacity: 0.56 }});
              ws.forEach((wEl, i) => {{
                tl.fromTo(wEl, {{ opacity: 0.56 }}, {{ opacity: 1, duration: snapDur, ease: "power2.out", immediateRender: false }}, wordAt(ws, i, stagger));
              }});
            }} else {{
              rise(ws, t0, stagger, snapDur, 16, 0, wStarts);
            }}
            line.querySelectorAll(".cap-stress-chip").forEach((s) => {{
              const idx = ws.indexOf(s.querySelector(".w"));
              OpenClipsTimeline.set(s, {{ opacity: boxed ? 0.72 : 0, scale: 0.84 }});
              tl.fromTo(s, {{ opacity: boxed ? 0.72 : 0, scale: 0.84 }}, {{ opacity: 1, scale: 1, duration: 0.16, ease: "back.out(2.2)", immediateRender: false }}, wordAt(ws, idx, stagger));
            }});
            line.querySelectorAll(".cap-stress-accent").forEach((s) => {{
              const idx = ws.indexOf(s.querySelector(".w"));
              OpenClipsTimeline.set(s, {{ scale: 0.84 }});
              tl.fromTo(s, {{ scale: 0.84 }}, {{ scale: 1, duration: 0.16, ease: "back.out(2.2)", immediateRender: false }}, wordAt(ws, idx, stagger));
            }});
            tl.set(el, {{ opacity: 0 }}, t1);
            return;
          }}
          if (bare) {{   // calm: words with no box fade in and out
            OpenClipsTimeline.set(el, {{ opacity: 0 }});
            tl.fromTo(el, {{ opacity: 0 }}, {{ opacity: 1, duration: f, ease: "power2.inOut", immediateRender: false }}, t0);
            tl.fromTo(el, {{ opacity: 1 }}, {{ opacity: 0, duration: f, ease: "power2.inOut", immediateRender: false }}, t1 - f);
            return;
          }}
          tl.set(el, {{ opacity: 1 }}, t0);
          tl.set(el, {{ opacity: 0 }}, t1);
        }});
        if (CAP_REGION_TRACK && Array.isArray(CAP_REGION_TRACK.regions) && CAP_REGION_TRACK.regions.length) {{
          const rFps = Math.max(1, parseFloat(CAP_REGION_TRACK.fps || "{fps}"));
          const rAnchor = CAP_REGION_TRACK.anchor || "below";
          const allCaps = Array.from(document.querySelectorAll(".cap"));
          let prevKey = null;
          CAP_REGION_TRACK.regions.forEach((box, fIdx) => {{
            const t = fIdx / rFps;
            const key = box ? box.join(",") : "null";
            if (key === prevKey) return;
            prevKey = key;
            if (!box) {{
              tl.set(allCaps, {{ visibility: "hidden" }}, t);
            }} else {{
              const cx = Math.max(0.18, Math.min(0.82, box[0] + box[2] / 2)) * {w};
              const yNorm = rAnchor === "above" ? Math.max(0.14, box[1] - 0.08) : Math.min(0.78, box[1] + box[3] + 0.04);
              const cy = Math.round(yNorm * {h});
              tl.set(allCaps, {{ visibility: "visible", left: Math.round(cx) + "px", right: "auto", top: cy + "px", bottom: "auto", xPercent: -50 }}, t);
            }}
          }});
        }}
        window.__timelines = window.__timelines || {{}};
        window.__timelines["film"] = tl;
      }}
      const pics = Array.from(document.images).map((i) => i.decode().catch(() => {{}}));
      Promise.all([...pics, document.fonts.ready]).then(build);
    </script>
  </body>
</html>
"""


BLUR_CAPTURE_FPS = 240      # the most pictures per second that the engine draws
BLUR_SHUTTER_DEG = 180      # the shutter of a film camera: open for half of each frame
_BLUR_FIRST = 2             # the pictures of each frame in the first drawing: the first and the last moment of the open shutter
_BLUR_SLOWEST = 8           # how many times more pictures a fast stretch gets, at most
_BLUR_MOST = 2              # and how many times the pictures of the whole film all fast frames may take together
_BLUR_GAP_PX = 4            # of a short side of 1080: two pictures further apart than this show as two edges
_BLUR_EDGE = 24             # the grey levels that make an edge
_BLUR_EDGE_SHARE = 0.0005   # the share of the picture that must have moved that far
_BLUR_STILL_SHARE = 0.00003 # the share that may be elsewhere in two pictures that show the same: a dot of 8 by 8 pixels
_BLUR_RUNS = 100            # the most stretches that are laid over the film: each one is a term of a filter
# A second drawing may fail in any of these ways. The film is drawn as a whole then, or stays as it is.
_BLUR_LETS_GO = (subprocess.SubprocessError, OSError, RuntimeError, cv2.error)
_SAFE_FLAGS = ["--low-memory-mode", "--experimental-fast-capture=false", "--no-browser-gpu"]    # one worker, plain screenshots, and the processor alone
_ENGINE_CUTS = (24, 25, 30, 60)     # the rates at which the engine draws a part of a film
_BLUR_SHARP = ("#oc-captions", ".beat", ".end-sheet", ".end-frame", ".end-fade", ".end-depth", ".end-pill")
_FOOTAGE_EXTS = frozenset({".mp4", ".mov", ".webm", ".m4v"})
_TIMELINE_SCRIPT = '<script src="vendor/timeline.js"></script>'
_TIMED_TAG_RE = re.compile(r'<(?P<name>div|video)\b[^>]*?\bdata-start="(?P<start>[\d.]+)" data-duration="(?P<length>[\d.]+)"[^>]*>')


def _blur_plan(timeline: dict, page: str, range_s: tuple[float, float] | None = None) -> dict | None:
    """How a film with `canvas.motion_blur` is drawn: `samples` pictures for each frame that moves, spread
    over the open shutter and averaged. `sharp` are the runs of frames that show footage: those are drawn
    once, since footage has its own blur and two of its frames never mix. `start` and `end` are the frames
    of the film that are drawn, all of them or those of `range_s`. None draws a plain film: one without
    blur, or one in which nothing could blur."""
    shutter = float((timeline.get("canvas") or {}).get("motion_blur") or 0)
    if not (_scene_beats(timeline) or 'class="oc-join"' in page or 'data-kind="still"' in page):
        return None
    _, _, fps = _canvas_dims(timeline)
    samples = 2 ** int(math.log2(max(1, BLUR_CAPTURE_FPS // fps)))
    if shutter <= 0 or samples < 2:
        return None
    footage = [(float(tag["start"]), float(tag["start"]) + float(tag["length"]))
               for tag in _TIMED_TAG_RE.finditer(page) if tag["name"] == "video"]
    for beat in _scene_beats(timeline):
        names = [media["file"] if isinstance(media, dict) else media for media in beat.get("media") or ()]
        if any(Path(str(name)).suffix.lower() in _FOOTAGE_EXTS for name in names):
            footage.append((float(beat.get("t0", beat.get("start", 0.0))), float(beat.get("t1", beat.get("end", 0.0)))))
    total = round(_timeline_duration(timeline) * fps)
    begin, stop = (0, total) if range_s is None else (math.floor(round(range_s[0] * fps, 3)), min(total, _first_frame(range_s[1], fps)))
    sharp: list[list[int]] = []
    for start, end in sorted((max(begin, _first_frame(a, fps)), min(stop, _first_frame(b, fps))) for a, b in footage):
        if sharp and start <= sharp[-1][1]:
            sharp[-1][1] = max(sharp[-1][1], end)
        elif end > start:
            sharp.append([start, end])
    if sharp == [[begin, stop]]:
        return None
    return {"fps": fps, "samples": samples, "shutter": shutter, "sharp": sharp, "total": total, "start": begin, "end": stop}


def _first_frame(second: float, fps: int) -> int:
    """The first frame that shows what starts at this second."""
    return math.ceil(round(second * fps, 3))


def _blur_open(blur: dict, pictures: int) -> float:
    """The part of a frame over which its pictures are spread. Fewer of them than `samples` keep the first and the
    last moment, so that the blur is as long and stands in the same place, and no step shows where their number changes."""
    whole, usual = blur["shutter"] / 360, blur["samples"]
    return whole * (usual - 1) / usual * pictures / (pictures - 1) if pictures < usual else whole


def _blur_page(page: str, blur: dict, pictures: int) -> str:
    """The page of a film that is drawn with its shutter open, with as many `pictures` of each frame. Whatever
    comes on between two frames starts on the frame that would show it first, so no frame mixes two shots."""
    fps = blur["fps"]

    def on_frames(tag: re.Match) -> str:
        start, length = float(tag["start"]), float(tag["length"])
        shown, gone = (_first_frame(at, fps) / fps - 2e-5 for at in (start, start + length))
        text = tag[0].replace(f'data-start="{tag["start"]}" data-duration="{tag["length"]}"',
                              f'data-start="{max(0.0, shown):.6f}" data-duration="{gone - max(0.0, shown):.6f}" data-clock="{start:.6f}"')
        return re.sub(r'data-media-start="([\d.]+)"', lambda m: f'data-media-start="{float(m[1]) + shown - start + 2e-5:.6f}"', text)

    head, body = page.split("<body>", 1)
    root, rest = body.split(">", 1)     # the film itself always starts on its first frame, and its last frame is a whole one
    root = re.sub(r'data-duration="[\d.]+"', f'data-duration="{blur["total"] / fps:.6f}"', root)
    setting = json.dumps({"fps": fps, "open": _blur_open(blur, pictures), "sharp": list(_BLUR_SHARP)})
    return (head.replace(_TIMELINE_SCRIPT, f"{_TIMELINE_SCRIPT}\n    <script>window.__openclipsShutter = {setting};</script>", 1)
            + "<body>" + root + ">" + _TIMED_TAG_RE.sub(on_frames, rest))


def _runs_page(page: str, blur: dict, runs: list[list[int]]) -> str:
    """The page of `_blur_page` with only these runs of frames, `[start, end, pictures]`, one after the other. Each
    frame lasts as long as its pictures take, so a second of this page holds less of the film where more are drawn."""
    fps, rate = blur["fps"], blur["fps"] * blur["samples"]

    def reached(second: float) -> float:
        frame = round((second + 2e-5) * fps)
        return sum((min(max(frame, start), end) - start) * pictures for start, end, pictures in runs) / rate

    length = reached(blur["total"] / fps)

    def laid(tag: re.Match) -> str:
        shown, gone = (reached(at) for at in (float(tag["start"]), float(tag["start"]) + float(tag["length"])))
        shown, gone = (max(0.0, shown - 2e-5), gone - 2e-5) if gone > shown else (length + 1, length + 2)
        return tag[0].replace(f'data-start="{tag["start"]}" data-duration="{tag["length"]}"',
                              f'data-start="{shown:.6f}" data-duration="{gone - shown:.6f}"')

    head, body = page.split("<body>", 1)
    root, rest = body.split(">", 1)
    root = re.sub(r'data-duration="[\d.]+"', f'data-duration="{length:.6f}"', root)
    setting = json.dumps({"rate": rate, "runs": [[*run, round(_blur_open(blur, run[2]), 6)] for run in runs]})
    return (head.replace("window.__openclipsShutter = {", f"window.__openclipsShutter = {setting[:-1]}, ", 1)
            + "<body>" + root + ">" + _TIMED_TAG_RE.sub(laid, rest))


_TO_LIGHT = ("scale=in_color_matrix=bt709:in_range=tv,format=gbrp16le,"
             "lutrgb=r='pow(val/maxval,2.2)*maxval':g='pow(val/maxval,2.2)*maxval':b='pow(val/maxval,2.2)*maxval'")
_FROM_LIGHT = ("lutrgb=r='pow(val/maxval,1/2.2)*maxval':g='pow(val/maxval,1/2.2)*maxval':b='pow(val/maxval,1/2.2)*maxval',"
               "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p")


def _blur_average(pictures: int, fps: int) -> str:
    """The filter that adds up the pictures of each frame. Light adds up in a camera, so this happens in linear light."""
    return ",".join([_TO_LIGHT, *["tblend=all_mode=average,select='not(mod(n,2))'"] * int(math.log2(pictures)), f"settb=1/{fps},setpts=N", _FROM_LIGHT])


def _between(runs) -> str:
    return "+".join(f"between(n,{start},{end - 1})" for start, end in runs)


def _blur_graph(blur: dict, pictures: int, laid: list[list[list[int]]] = (), skip: int = 0) -> str:
    """The filter that turns the drawn pictures, so many of each frame, into the film's frames. The runs of frames
    in `laid` come from clips of their own, `[1:v]` and on, which hold nothing else. The runs of `sharp` keep the
    first picture of each frame. `skip` are the frames that were drawn before the first one that is wanted."""
    fps, start = blur["fps"], blur["start"]
    drawn = f"[0:v]trim=start_frame={skip * pictures}[wanted];[wanted]" if skip else "[0:v]"
    parts = [f"{drawn}split[all][first];[all]{_blur_average(pictures, fps)}[soft0]" if blur["sharp"]
             else f"{drawn}{_blur_average(pictures, fps)}[soft0]"]
    for n, runs in enumerate(laid):
        here = [[a - start, b - start] for a, b, *_ in runs]
        before = [0, *itertools.accumulate(b - a for a, b in here)]     # the frames of the clip before each run
        gaps = zip(before[1:], (after[0] - run[1] for run, after in zip(here, here[1:])))
        place = "".join(f"+gte(N,{held})*{gap}" for held, gap in gaps)
        parts.append(f"[{n + 1}:v]settb=1/{fps},setpts='N+{here[0][0]}{place}'[more{n}];"
                     f"[soft{n}][more{n}]overlay=eof_action=pass:enable='{_between(here)}'[soft{n + 1}]")
    last = f"[soft{len(laid)}]"
    if blur["sharp"]:
        parts.append(f"[first]select='not(mod(n,{pictures}))',settb=1/{fps},setpts=N[sharp];"
                     f"{last}[sharp]overlay=enable='{_between([a - start, b - start] for a, b in blur['sharp'])}'[v]")
    else:
        parts.append(f"{last}null[v]")
    return ";".join(parts)


def _small(picture: np.ndarray, px: float) -> np.ndarray:
    """A picture so small that one of its pixels is `px` of a short side of 1080."""
    scale = 1080 / px / min(picture.shape[:2])
    return (cv2.resize(picture, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else picture).astype(np.int16)


def _small_grey(picture: np.ndarray, px: float = _BLUR_GAP_PX) -> np.ndarray:
    return _small(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), px)


def _moved_far(one: np.ndarray, two: np.ndarray, share: float = _BLUR_EDGE_SHARE, reach: int = 1) -> bool:
    """Whether something moved so far between two pictures of `_small` that their average shows its edge
    twice: a grey, or a part of a colour, of the second that the first has nowhere within `reach` pixels."""
    near = np.ones((2 * reach + 1, 2 * reach + 1), np.uint8)
    out = np.maximum(two - cv2.dilate(one, near), cv2.erode(one, near) - two) > _BLUR_EDGE
    return float((out.any(axis=2) if out.ndim == 3 else out).mean()) > share


def _pass_over(cap: cv2.VideoCapture, pictures: int) -> None:
    for _ in range(pictures):
        cap.grab()


def _moving_runs(picture: Path, blur: dict, skip: int = 0) -> list[list[int]]:
    """The runs of frames in which something moves further than the two pictures of the first drawing can show,
    each `[start, end, pictures]`. Both ends of the open shutter are in it, so whatever moves in a frame is seen."""
    cap = cv2.VideoCapture(str(picture))
    need: dict[int, int] = {}
    try:
        _pass_over(cap, skip * _BLUR_FIRST)
        for frame in range(blur["start"], blur["end"]):
            if any(start <= frame < end for start, end in blur["sharp"]):
                _pass_over(cap, _BLUR_FIRST)
                continue
            one, two = cap.read()[1], cap.read()[1]
            if two is None:
                raise RuntimeError("the first drawing ends too early")
            # What is as light as its ground is seen by its colour, and only from 3 pixels on: a video keeps no finer colour.
            far = _moved_far(_small_grey(one, 2), _small_grey(two, 2), _BLUR_STILL_SHARE) or _moved_far(_small(one, 3), _small(two, 3), _BLUR_STILL_SHARE)
            if far or _moved_far(_small_grey(one, 1), _small_grey(two, 1), _BLUR_STILL_SHARE):
                need[frame] = blur["samples"] if far else max(4, blur["samples"] // 2)
    finally:
        cap.release()
    return _as_runs(need)


def _as_runs(need: dict[int, int]) -> list[list[int]]:
    """Frames and the pictures that each needs, as runs `[start, end, pictures]`. When there are too many of them,
    two neighbours become one where that draws the fewest pictures for nothing."""
    runs: list[list[int]] = []
    for frame, pictures in sorted(need.items()):
        if runs and runs[-1][1:] == [frame, pictures]:
            runs[-1][1] = frame + 1
        else:
            runs.append([frame, frame + 1, pictures])

    def joined(n: int) -> list[int]:
        return [runs[n][0], runs[n + 1][1], max(runs[n][2], runs[n + 1][2])]

    while len(runs) > _BLUR_RUNS:
        n = min(range(len(runs) - 1), key=lambda n: _pictures([joined(n)]) - _pictures(runs[n:n + 2]))
        runs[n:n + 2] = [joined(n)]
    return runs


def _pictures(runs: list[list[int]]) -> int:
    return sum((end - start) * pictures for start, end, pictures in runs)


def _fast_runs(times: dict[int, int], blur: dict) -> list[list[int]]:
    """The runs of frames in which two neighbouring pictures lie too far apart to blend, and how many each of their
    frames gets instead: `times` as many as before, each by its own speed. When all of them together would take more than
    `_BLUR_MOST` whole films, every fast frame gives up half, and half again. So the longest and greatest move of a film
    never shows steps only because shorter ones came first."""
    need, top, most = dict(times), max(times.values(), default=1), _BLUR_MOST * (blur["end"] - blur["start"])
    while top > 1 and sum(need.values()) > most:
        top //= 2
        need = {frame: min(more, top) for frame, more in need.items()}
    return _as_runs({frame: blur["samples"] * more for frame, more in need.items() if more > 1})


def _look_through(cap: cv2.VideoCapture, pictures: int, *, most: int = _BLUR_SLOWEST, first: np.ndarray | None = None,
                  alike: tuple[float, float] = (1, _BLUR_STILL_SHARE)) -> tuple[int, bool]:
    """Read the pictures of one frame. The answer is how many times more of them it needs, so that no edge shows twice
    (a move that eases in is slow in the first pair and fast in the last, so every pair counts), and whether the frame
    starts as in the picture `first`. A scene that runs on a clock of its own stands at another moment there. `alike` is
    the size of what may differ, in pixels of a short side of 1080, and its share of the picture."""
    more, same, before = 1, True, None
    for n in range(pictures):
        if not cap.grab():
            raise RuntimeError("a drawing ends too early")
        if more >= most and (n or first is None):
            continue
        now = cap.retrieve()[1]
        if n == 0 and first is not None:
            same = not _moved_far(_small_grey(first, alike[0]), _small_grey(now, alike[0]), alike[1])
        now = _small_grey(now)
        if before is not None and _moved_far(before, now):
            more = max(more, _BLUR_SLOWEST if _moved_far(before, now, reach=2) else _BLUR_SLOWEST // 2)
        before = now
    return more, same


def _fast_frames(picture: Path, blur: dict, pictures: int, skip: int = 0) -> dict[int, int]:
    """The frames of a film, all drawn with so many `pictures`, that need more of them, and how many times more."""
    cap, times = cv2.VideoCapture(str(picture)), {}
    try:
        _pass_over(cap, skip * pictures)
        for frame in range(blur["start"], blur["end"]):
            found = any(start <= frame < end for start, end in blur["sharp"])
            more, _ = _look_through(cap, pictures, most=1 if found else _BLUR_SLOWEST)
            if more > 1:
                times[frame] = more
    finally:
        cap.release()
    return times


def _draw_runs(name: str, comp_dir: Path, page: str, blur: dict, runs: list[list[int]], beside: tuple[Path, int, int], flags: list[str],
               timeout: float, alike: tuple[float, float]) -> tuple[list[tuple[list[list[int]], Path]], dict[int, int], bool]:
    """Draw these runs of frames in one start of the engine: the runs with the clips that hold their frames, the frames
    that need still more pictures, and whether every frame shows the moment it shows in the film. `beside` is the
    drawing of the film to hold them against, its pictures to a frame, and how many of its frames come before the first
    one that is wanted. A run that shows another moment has no clip."""
    fps, usual = blur["fps"], blur["samples"]
    drawn, clips = comp_dir.parent / f"{name}.mp4", []
    film, each, skip = beside
    try:
        (comp_dir / f"{name}.html").write_text(_runs_page(page, blur, runs), encoding="utf-8")
        done = renderer.run(["render", ".", f"--composition={name}.html", "-o", str(drawn), "--fps", str(fps * usual), "--sdr",
                             *_graphics(comp_dir, flags), *flags, *_workers(_pictures(runs), flags)], cwd=comp_dir, timeout=timeout)
        if done.returncode != 0 or not drawn.is_file():
            raise RuntimeError(renderer.report(done))
        plain, more, times, other = cv2.VideoCapture(str(film)), cv2.VideoCapture(str(drawn)), {}, set()
        at = blur["start"] - skip       # the frame of the film that `plain` stands on
        try:
            for n, (start, end, pictures) in enumerate(runs):
                for frame in range(start, end):
                    _pass_over(plain, (frame - at) * each)
                    first = plain.read()[1]
                    _pass_over(plain, each - 1)
                    at = frame + 1
                    found, same = _look_through(more, pictures, most=_BLUR_SLOWEST if pictures <= usual else 1, first=first, alike=alike)
                    if found > 1:
                        times[frame] = found
                    if not same:
                        other.add(n)
        finally:
            plain.release()
            more.release()
        before = [0, *itertools.accumulate(_pictures([run]) for run in runs)]
        kept: dict[int, list[int]] = {}
        for n, run in enumerate(runs):
            if n not in other:
                kept.setdefault(run[2], []).append(n)
        if kept:
            parts, outs = [f"[0:v]split={len(kept)}{''.join(f'[of{p}]' for p in kept)}"], []
            for pictures, some in kept.items():
                clips.append(([runs[n] for n in some], comp_dir.parent / f"{name}-{pictures}.mkv"))
                parts.append(f"[of{pictures}]select='{_between([before[n], before[n + 1]] for n in some)}',{_blur_average(pictures, fps)}[to{pictures}]")
                outs += ["-map", f"[to{pictures}]", "-r", str(fps), "-c:v", "ffv1", "-colorspace", "bt709", "-color_range", "tv", str(clips[-1][1])]
            _run_ffmpeg(["-y", "-v", "error", "-i", str(drawn), "-filter_complex", ";".join(parts), *outs], timeout=timeout)
        return clips, times, not other
    except _BLUR_LETS_GO:
        for _, clip in clips:
            with contextlib.suppress(OSError):
                clip.unlink(missing_ok=True)
        raise
    finally:
        with contextlib.suppress(OSError):
            drawn.unlink(missing_ok=True)


def _draw_blurred(picture: Path, comp_dir: Path, film: str, blur: dict, flags: list[str], timeout: float,
                  told: dict) -> tuple[int, int, list[tuple[list[list[int]], Path]]]:
    """Draw the page `film` with its shutter open. The first drawing has the two ends of the shutter in each frame, which
    is all that a frame needs in which nothing moves by more than a pixel. The frames that need more are drawn again with
    as many as they need, and those in which that is not enough once more. When a scene runs on a clock of its own, or
    such a drawing fails, every frame is drawn as often as the film's own time allows. The answer is how many pictures
    each frame of `picture` has, how many frames come before the first wanted one, and the clips to lay over it."""
    usual, page = blur["samples"], comp_dir / "index.html"

    def whole(pictures: int) -> int:
        """The film in its own time. The engine cuts a part out of it only at some rates: the others are drawn from the start."""
        part = blur["fps"] * pictures in _ENGINE_CUTS and _worth_a_cut(comp_dir, blur["end"] - blur["start"], blur["total"])
        span = ["--start", f"{blur['start'] / blur['fps']:.6f}", "--end", f"{blur['end'] / blur['fps']:.6f}"] if part else []
        _draw_page(comp_dir, picture, blur["fps"] * pictures, flags, timeout, told, span, pictures=pictures * (blur["end"] - blur["start"] if part else blur["total"]))
        return 0 if part else blur["start"]

    def again(name: str, runs: list[list[int]], alike: tuple[float, float]) -> tuple[list[tuple[list[list[int]], Path]], dict[int, int], bool]:
        if not runs:
            return [], {}, True
        return _draw_runs(name, comp_dir, page.read_text(encoding="utf-8"), blur, runs, (picture, pictures, skip), flags, timeout, alike)

    pictures, skip, laid, times = _BLUR_FIRST, whole(_BLUR_FIRST), [], {}
    if usual > pictures:
        try:
            laid, times, right = again("moving", _moving_runs(picture, blur, skip), (1, _BLUR_STILL_SHARE))
        except _BLUR_LETS_GO:
            right = False
        if not right:
            for _, clip in laid:
                clip.unlink(missing_ok=True)
            page.write_text(_blur_page(film, blur, usual), encoding="utf-8")
            pictures, skip, laid = usual, whole(usual), []
    try:
        if pictures == usual:
            times = _fast_frames(picture, blur, pictures, skip)
        # beside a scene on another clock, a small thing that turns by itself is a smaller fault than a row of copies
        laid += again("fast", _fast_runs(times, blur), (32, 0))[0]
    except _BLUR_LETS_GO:
        pass
    return pictures, skip, laid


def _graphics(comp_dir: Path, flags: list[str]) -> list[str]:
    """What draws this page (`renderer.graphics`), with plain screenshots: the engine's quicker way to take a picture is not
    tried on our scenes. Its safe mode has said both already."""
    if _SAFE_FLAGS[0] in flags:
        return []
    drawn_by = renderer.graphics(comp_dir)
    return drawn_by or ["--experimental-fast-capture=false"]


def _worth_a_cut(comp_dir: Path, wanted: int, total: int) -> bool:
    """Whether the engine draws a part of the film by itself. It does that in one browser and on the processor alone, so for
    a part that is not much shorter than the film, and for a scene in 3D, all of it in several browsers is ready sooner.
    Footage has to be taken apart first, which costs more than the drawing: there a part stays a part."""
    if wanted >= total:
        return False
    if "<video" in (comp_dir / "index.html").read_text(encoding="utf-8"):
        return True
    browsers = min(10, (os.cpu_count() or 1) // 2 + 1)
    return bool(renderer.graphics(comp_dir) and wanted * browsers < total)


def _workers(pictures: int, flags: list[str]) -> list[str]:
    """How many browsers draw at once. The engine takes six at most and leaves half of a large Mac idle: ten draw the
    same pictures in two thirds of the time. For a short piece, on another machine and in its safe mode it decides itself."""
    cores = os.cpu_count() or 1
    if sys.platform != "darwin" or cores < 16 or pictures < 600 or _SAFE_FLAGS[0] in flags:
        return []
    return ["--workers", str(min(10, cores // 2 + 1))]


def _draw_page(comp_dir: Path, picture: Path, rate: int, flags: list[str], timeout: float, told: dict, span: list[str] = (), *, pictures: int = 0) -> None:
    """Draw the page of `comp_dir` at this rate, or a part of it. When the engine can draw only in its safe mode, `flags` hold it
    for the next drawing, and `told` why: that takes several times as long, and nobody could see the reason."""
    args = ["render", ".", "-o", str(picture), "--fps", str(rate), "--sdr"]
    render_proc = renderer.run([*args, *_graphics(comp_dir, flags), *flags, *span, *_workers(pictures, flags)], cwd=comp_dir, timeout=timeout)
    if render_proc.returncode == 0:
        output = f"{render_proc.stdout}\n{render_proc.stderr}".replace("\\x0a", "\n")     # it prints a page's line breaks like that
        if "software gpu" in output and not renderer.graphics(comp_dir):
            told["no_chip"] = True
        if broken := re.search(r"shader error", output, re.I):
            told["shader"] = " ".join(re.findall(r"ERROR: [^\n]*", output[broken.start():])[:2])[:300] or "the engine gave no line"
        return
    # A scene that threw before registering its timeline cannot be fixed by a GPU retry.
    output = f"{render_proc.stdout}\n{render_proc.stderr}"
    if "[FrameCapture:sub_timeline_script_failure]" in output:
        render_log = comp_dir / "render.log"
        render_log.write_text(output, encoding="utf-8")
        detail = next((line.split("composition script error:", 1)[1].strip()[:320]
                       for line in output.splitlines() if "[HyperFrames] composition script error:" in line),
                      "a scene script threw before registering its timeline")
        raise EngineError(
            f"{HYPERFRAMES_ENGINE} scene script failed: {detail}",
            f"Fix the scene script and register window.__timelines[id] before rendering. "
            f"The Kit supplies window.OpenClipsTimeline.timeline({{paused:true}}). See {render_log}.",
        )
    # Detached background workers and constrained sandboxes can fail parallel GPU/fast-capture
    # rendering; retry once in single-worker software-safe mode before giving up.
    retry_proc = renderer.run([*args, *_SAFE_FLAGS, *flags, *span], cwd=comp_dir, timeout=timeout)
    if retry_proc.returncode == 0:
        flags += _SAFE_FLAGS
        told["slowly"] = renderer.report(render_proc)[-200:] or "nothing"
        return
    render_log = comp_dir / "render.log"
    render_log.write_text(
        f"=== attempt 1 (rc={render_proc.returncode}) ===\n"
        f"{render_proc.stdout}\n{render_proc.stderr}\n\n"
        f"=== attempt 2 software-safe (rc={retry_proc.returncode}) ===\n"
        f"{retry_proc.stdout}\n{retry_proc.stderr}\n",
        encoding="utf-8",
    )
    detail = renderer.report(retry_proc) or renderer.report(render_proc)
    raise EngineError(
        f"{HYPERFRAMES_ENGINE} render failed: {detail}",
        renderer.fix(render_proc, retry_proc, then=f"The whole output of the render is in {render_log}."),
    )


def _stage_hyperframes_comp(timeline: dict, work_dir: Path) -> Path:
    """Write a self-contained offline HyperFrames composition folder (HTML + kit fonts + vendor JS)."""
    work = Path(work_dir).resolve()
    comp_dir = work / "comp"
    comp_dir.mkdir(parents=True, exist_ok=True)
    stale_scenes = comp_dir / "scenes"
    if stale_scenes.is_dir():
        shutil.rmtree(stale_scenes, ignore_errors=True)
    for left in comp_dir.glob("*.html"):    # the pages of a build that was stopped: the engine refuses a folder with two films
        left.unlink()

    active_fonts = kit_fonts_dir()
    if active_fonts.is_dir():
        fonts_out = comp_dir / "fonts"
        if fonts_out.is_dir():
            shutil.rmtree(fonts_out, ignore_errors=True)
        fonts_out.mkdir(parents=True, exist_ok=True)
        needed_files = {r["file"] for r in _needed_kit_fonts(timeline)}
        for font_file in sorted(active_fonts.iterdir()):
            if font_file.suffix.lower() in (".ttf", ".otf") and (not needed_files or font_file.name in needed_files):
                shutil.copy2(font_file, fonts_out / font_file.name)
    active_vendor = kit_vendor_dir()
    if active_vendor.is_dir():
        vendor_out = comp_dir / "vendor"
        vendor_out.mkdir(parents=True, exist_ok=True)
        for js_file in sorted(active_vendor.iterdir()):
            if js_file.is_file():
                shutil.copy2(js_file, vendor_out / js_file.name)

    page_html = str(timeline["html"]) if timeline.get("html") else _build_hyperframes_html(timeline, comp_dir=comp_dir)
    (comp_dir / "index.html").write_text(page_html, encoding="utf-8")
    return comp_dir


# The engine takes a still of a page whose scene script failed and says nothing: the still is blank or stuck.
# So the still itself says what went wrong.
_SHOW_ERRORS = """<script>(() => {
  const say = (text) => {
    let box = document.getElementById("oc-script-error");
    if (!box) {
      box = document.createElement("pre");
      box.id = "oc-script-error";
      box.style.cssText = "position:fixed;left:0;right:0;top:0;z-index:2147483647;margin:0;padding:24px;"
        + "background:#b00020;color:#fff;font:600 28px/1.4 monospace;white-space:pre-wrap;overflow-wrap:anywhere";
      document.documentElement.appendChild(box);
      box.textContent = "This scene's script failed:";
    }
    if (!box.textContent.includes(text)) box.textContent += "\\n" + text;
  };
  const told = console.error;
  console.error = (...words) => {
    told.apply(console, words);
    const text = words.map((w) => (w && w.message) || String(w)).join(" ");
    if (/script error/i.test(text)) say(text.replace(/^.*script error:\\s*/i, "").slice(0, 400));
    // a shader that does not compile leaves its thing out of the picture, and nothing else would say so
    else if (/shader error/i.test(text)) say("a shader did not compile: " + ((text.match(/ERROR:.*/g) || [text]).slice(0, 3).join(" ")).slice(0, 400));
  };
  const kit = window.OpenClipsTimeline, make = kit.timeline;
  kit.timeline = (...options) => {
    const tl = make.apply(kit, options), seek = tl.seek;
    tl.seek = function (...at) {
      try { return seek.apply(this, at); } catch (error) { say(String(error.message || error)); throw error; }
    };
    return tl;
  };
  addEventListener("error", (e) => { if (e.message) say(e.message); });
  addEventListener("unhandledrejection", (e) => say(String((e.reason && e.reason.message) || e.reason)));
})()</script>"""


# What every browser plays: a clip of another kind is made anew for the preview. The film itself keeps the clip as it is.
_PLAYED = {("h264", "yuv420p"), ("h264", "yuvj420p"), ("vp8", "yuv420p"), ("vp9", "yuv420p"), ("vp8", "yuva420p"), ("vp9", "yuva420p")}

# The film's end of the string between it and the page that shows it (`core/preview_page.py` holds the other one). The
# film stands in a box without an origin, so the two can only send messages. The page has the sound and its clock. It
# says `stand` (on this second, and the film answers `there` once its clips are) or `go` (`at` was heard at the time
# `when`). In the film a silent stand-in takes the part of the sound: the engine's player follows the time of a sound
# that it finds on the page, and this one tells the time of the page's. While it stands the page may ask it to `find`
# words, each by its number `n`, with the beats in which it is seen: the answer says where they stand in the picture.
_FOLLOW = """(() => {
  for (const kind of [HTMLImageElement, HTMLMediaElement]) {   // a canvas may read only what was asked for as a stranger
    const own = Object.getOwnPropertyDescriptor(kind.prototype, "src");
    Object.defineProperty(kind.prototype, "src", { ...own, set(v) { if (this.crossOrigin === null) this.crossOrigin = "anonymous"; own.set.call(this, v); } });
  }
  let player = null, known = false, heard = null, stood = 0, still = true;
  // A sound that starts tells a time that it has not reached yet, so the film is ahead of it for a moment. The player
  // gives up a sound whose time falls back by more than a frame: the stand-in runs a tenth slower until the lead is gone.
  const time = () => {
    if (!heard) return stood;
    const now = Date.now();
    return heard.at + (now - heard.when) / 1000 + Math.max(0, heard.lead - (now - heard.since) / 10000);
  };
  window.__openclipsSound = (sound, lasts) => {
    const now = { currentTime: time, paused: () => still, ended: () => false, seeking: () => false, readyState: () => 4, networkState: () => 1,
      error: () => null, duration: () => lasts, buffered: () => ({ length: 1, start: () => 0, end: () => lasts }) };
    for (const [name, get] of Object.entries(now)) Object.defineProperty(sound, name, { get, set() {} });
    sound.play = () => { still = false; return Promise.resolve(); };
    sound.pause = () => { still = true; };
  };
  const say = (told) => parent.postMessage({ openclips: told }, "*");
  const wait = setInterval(() => {
    if (!player && window.__playerReady && window.__renderReady && window.__player) {
      player = window.__player;
      window.postMessage({ source: "hf-parent", type: "control", action: "set-web-audio-media-disabled", disabled: true }, "*");   // the stand-in is all it hears
    } else if (known) clearInterval(wait);
    else if (player) say({ ready: true });
  }, 50);
  const there = (n, until) => {
    if (Date.now() < until && [...document.querySelectorAll("video")].some((v) => v.seeking)) setTimeout(there, 10, n, until);
    else say({ there: n });
  };
  const LETTER = /[\\p{L}\\p{N}]/u, CARD = ".end-sheet, .end-frame, .end-fade, .end-depth, .end-pill";
  const letters = (host) => {   // every sign that stands in a scene, however its words are cut into pieces
    const all = [], walk = document.createTreeWalker(host, NodeFilter.SHOW_TEXT);
    for (let node; (node = walk.nextNode());) if (!node.parentElement.closest("script, style, template, title"))
      node.data.split("").forEach((c, i) => { if (c.trim()) all.push({ c: c.toLowerCase(), node, i }); });
    return all;
  };
  const shown = (el) => {
    for (; el; el = el.parentElement) {
      const how = getComputedStyle(el);
      if (how.visibility === "hidden" || how.display === "none" || how.opacity < 0.3) return false;
    }
    return true;
  };
  const inside = (one, step) => LETTER.test(one.c) && LETTER.test(one.node.data[one.i + step] || "");   // `3` is not found in `30`
  const find = (words) => {
    const out = [], scenes = new Map(), taken = new Set();
    const asked = words.flatMap(({ n, beats, lines }) => lines.map((line) => ({ n, beats, line }))).sort((a, b) => b.line.length - a.line.length);   // a name that also begins the address is not the address
    for (const { n, beats, line } of asked) for (const id of beats) {
      if (!scenes.has(id)) scenes.set(id, [...(id === "end_card" ? document.querySelectorAll(CARD) : [document.getElementById(id)])].filter(Boolean).flatMap(letters));
      const all = scenes.get(id), want = line.split("").filter((c) => c.trim()).map((c) => c.toLowerCase());
      const at = want.length ? all.findIndex((first, i) => {
        const last = all[i + want.length - 1];
        return last && want.every((c, k) => all[i + k].c === c && !taken.has(all[i + k])) && !inside(first, -1) && !inside(last, 1) && shown(first.node.parentElement);
      }) : -1;
      if (at < 0) continue;
      for (const one of all.slice(at, at + want.length)) taken.add(one);
      const range = document.createRange(), last = all[at + want.length - 1];
      range.setStart(all[at].node, all[at].i);
      range.setEnd(last.node, last.i + 1);
      const box = range.getBoundingClientRect();
      if (box.width && box.height) out.push([n, box.left, box.top, box.width, box.height]);
    }
    return out;
  };
  addEventListener("message", (e) => {
    const m = e.source === parent && e.data && e.data.openclips;
    if (!m || !player) return;
    known = true;
    if (m.do === "find") return say({ found: find(m.words), n: m.n });
    if (m.do === "stand") {
      heard = null;
      stood = m.at;
      if (player.isPlaying()) player.pause();
      Promise.resolve(player.seek(m.at)).then(() => setTimeout(there, 10, m.n, Date.now() + 1200));
    } else if (m.do === "go") {
      const lead = heard ? time() - m.at - (Date.now() - m.when) / 1000 : 0;
      heard = { at: m.at, when: m.when, since: Date.now(), lead: lead < 1 ? lead : 0 };
      if (!player.isPlaying()) player.play();
    }
  });
})();
"""
# It runs before any script of a scene. The page without an origin keeps a scene out of everything but this: in one
# browser or another it can still take the keyboard and hear what a person types, send the tab back to where it came
# from, and talk to the network around the rules of the server. A film needs none of it. A nested page would have
# these functions anew, so none stays long enough to run.
_BOX = """(() => {
  const nothing = () => {}, apply = Reflect.apply, { remove } = Element.prototype;
  const take = (from, ...names) => { for (const name of names) if (from && name in from) Object.defineProperty(from, name, { value: nothing, writable: false, configurable: false }); };
  take(window, "focus", "RTCPeerConnection", "webkitRTCPeerConnection");
  take(HTMLElement.prototype, "focus");
  take(SVGElement.prototype, "focus");
  take(History.prototype, "go", "back", "forward");
  take(window.Navigation && Navigation.prototype, "back", "forward", "traverseTo");
  take(Document.prototype, "write", "writeln");
  take(Document, "parseHTMLUnsafe");
  take(Element.prototype, "setHTMLUnsafe");
  take(ShadowRoot.prototype, "setHTMLUnsafe");
  const PAGES = "iframe, frame, object, embed, fencedframe", watch = (root, find) => {
    const clear = () => { for (let one; (one = apply(find, root, [PAGES]));) apply(remove, one, []); };
    new MutationObserver(clear).observe(root, { childList: true, subtree: true });
  };
  watch(document, Document.prototype.querySelector);
  const shadow = Element.prototype.attachShadow, inside = DocumentFragment.prototype.querySelector;
  Object.defineProperty(Element.prototype, "attachShadow", { writable: false, configurable: false, value(how) {
    const root = apply(shadow, this, [how]);
    watch(root, inside);
    return root;
  } });
})();
"""
_STAND_IN = "data:audio/wav;base64,UklGRiYAAABXQVZFZm10IBAAAAABAAEAQB8AAIA+AAACABAAZGF0YQIAAAAAAA=="   # one silent sample


def stage_page(timeline: dict, folder: Path) -> Path:
    """The page of a film as it is drawn, in a folder of its own with everything that it needs (`adapters/film_folder.py`)."""
    return _stage_hyperframes_comp(timeline, folder)


def stage_preview(timeline: dict, folder: Path, *, sound: Path | None) -> tuple[dict[str, Path], Path | None]:
    """The film as a page that a browser plays: every file of it by its name in the page, and beside it the sound,
    which the film does not hold. It is the page that is drawn into the finished film, with the engine's own player
    put in, and what follows the clock of the sound (`_FOLLOW`)."""
    comp = _stage_hyperframes_comp(timeline, folder)
    try:
        shutil.copyfile(renderer.player_script(), comp / "player.js")
    except renderer.Failed as exc:
        raise EngineError(str(exc), exc.fix) from None
    (comp / "follow.js").write_text(_BOX + _FOLLOW, encoding="utf-8")
    page = comp / "index.html"
    text = page.read_text(encoding="utf-8").replace("<head>", '<head>\n    <script src="follow.js"></script>\n    <script src="player.js"></script>', 1)
    text = text.replace(_TIMELINE_SCRIPT, _TIMELINE_SCRIPT + _SHOW_ERRORS, 1)
    text = re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>', "", text, count=1)   # the server gives the preview rules of its own
    lasts = f"{_timeline_duration(timeline):.4f}"
    stand_in = (f'<audio id="openclips-sound" src="{_STAND_IN}" data-start="0" data-duration="{lasts}" muted></audio>'
                f'<script>__openclipsSound(document.getElementById("openclips-sound"), {lasts})</script>')
    text = re.sub(r'<div id="composition"[^>]*>', lambda root: f"{root[0]}\n    {stand_in}", text, count=1)
    page.write_text(text, encoding="utf-8")
    for one in (page, *sorted((comp / "scenes").glob("*.html"))):
        one.write_text(_as_a_stranger(one.read_text(encoding="utf-8")), encoding="utf-8")
    files = {path.relative_to(comp).as_posix(): path for path in sorted(comp.rglob("*")) if path.is_file()}
    heard = None
    if sound is not None:
        heard = Path(folder) / f"sound{sound.suffix.lower()}"
        _stage_media_file(sound, heard)
    return {name: _for_browsers(path, _canvas_dims(timeline)[:2]) if path.suffix.lower() in _FOOTAGE_EXTS else path
            for name, path in files.items()}, heard


def _as_a_stranger(page: str) -> str:
    """The pictures and clips of a page asked for with `crossorigin`: in a page without an origin a canvas could not
    read them otherwise, as the one that cuts a person out of the background does. Scripts stay as they are."""
    parts = re.split(r"(<script\b.*?</script\s*>)", page, flags=re.S | re.I)
    parts[::2] = [re.sub(r"\bshadowroot", "data-shadowroot", part, flags=re.I) for part in parts[::2]]   # `_BOX` sees no root that the browser makes
    return "".join(part if i % 2 else re.sub(r"<(img|video|audio)(?=[\s>/])(?![^>]*\bcrossorigin\b)", r"<\1 crossorigin=anonymous", part, flags=re.I)
                   for i, part in enumerate(parts))


_PLAYED_BEFORE: dict[tuple, Path] = {}   # the copies of this process, by their clip: a changed word makes the film anew, and not its clips


def _for_browsers(clip: Path, frame: tuple[int, int]) -> Path:
    """A clip that every browser plays: itself, or a copy when it is of a kind that some do not play, such as HEVC
    or ProRes. One that cannot be read stays as it is, and the page shows what it can."""
    made = clip.with_name(f"{clip.stem}.played.mp4")
    try:
        told = _run_ffprobe(["-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,pix_fmt", "-of", "json", str(clip)])
        stream = (json.loads(told.stdout or "{}").get("streams") or [{}])[0]
        if not stream or (stream.get("codec_name"), stream.get("pix_fmt")) in _PLAYED:
            return clip
        with clip.open("rb") as held:
            one = (hashlib.file_digest(held, "sha256").hexdigest(), frame)
        if (before := _PLAYED_BEFORE.get(one)) and before.is_file():
            _stage_media_file(before, made)
            _PLAYED_BEFORE[one] = made
            return made
        _run_ffmpeg(["-y", "-v", "error", "-i", str(clip), "-an", "-vf", ",".join(footage.ready(clip, frame) or ["null"]), "-c:v", "libx264",
                     "-preset", "veryfast", "-crf", "20", "-g", "30", "-pix_fmt", "yuv420p", "-fps_mode", "passthrough", str(made)])
        _PLAYED_BEFORE[one] = made
        return made
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError):
        made.unlink(missing_ok=True)
        return clip


_HAND_LENS = 1.45   # the focal length of a phone's main camera, in long sides of its picture


def _hand(box: tuple[float, float], n: int) -> dict:
    """What the page needs to move a picture of this size as if a hand held the camera (`kit/video/hand.json`):
    `s`, how much larger it is drawn so that no edge shows, `l`, how many pixels one unit of the record is, and
    `at`, the frame of the record that it starts from, another one for each picture."""
    hand = _hand_record()
    wide, high = box
    unit = _HAND_LENS * max(box) * 1e-5
    need = max(max((abs(x) * unit + abs(r) * 1e-5 * high / 2) / (wide / 2), (abs(y) * unit + abs(r) * 1e-5 * wide / 2) / (high / 2))
               for x, y, r in zip(hand["x"], hand["y"], hand["roll"]))
    return {"s": round(1.004 + need, 4), "l": round(unit, 6), "at": n * 97 % len(hand["x"])}


@functools.cache
def _hand_record() -> dict:
    return json.loads((paths.video_dir() / "hand.json").read_text(encoding="utf-8"))


def snapshot_timeline(
    timeline: dict,
    work_dir: Path,
    out_dir: Path,
    *,
    at: list[float] | None = None,
    range_s: tuple[float, float] | None = None,
    frames: int | None = None,
    zoom: str | None = None,
    zoom_scale: float | None = None,
    against: Path | None = None,
    review: bool = False,
) -> dict:
    """Build an offline HyperFrames composition and capture fast inspection stills / review sheets."""
    comp_dir = _stage_hyperframes_comp(timeline, work_dir)
    page = comp_dir / "index.html"
    page.write_text(page.read_text(encoding="utf-8").replace(_TIMELINE_SCRIPT, _TIMELINE_SCRIPT + _SHOW_ERRORS, 1), encoding="utf-8")
    try:
        res = renderer.video_snapshots(
            comp_dir,
            Path(out_dir).resolve(),
            at=at,
            range_s=range_s,
            frames=frames,
            zoom=zoom,
            zoom_scale=zoom_scale,
            against=against,
            review=review,
        )
    except renderer.Failed as exc:
        raise EngineError(str(exc), exc.fix) from None
    finally:
        shutil.rmtree(comp_dir, ignore_errors=True)
    return {
        "engine": res["engine"],
        "version": res["version"],
        "comp_dir": str(comp_dir),
        "files": [str(p) for p in res["files"]],
    }


snapshot_hyperframes = snapshot_timeline


def render_hyperframes(
    timeline: dict,
    work_dir: Path,
    out_mp4: Path,
    *,
    range_s: tuple[float, float] | None = None,
    quality: str | None = None,
    words: bool = False,
    blurred: bool = False,
    before: tuple[Path, str] | None = None,
) -> dict:
    """Render an HTML composition through `adapters/renderer.py` (clean env, kit fonts) and mux audio.
    `words` has the page's words read while the film is drawn (`renderer.check_words`). `blurred` draws
    a part of the film with its motion blur, which only the finished film has otherwise. `before` is the
    film as it was made last, with the `drawing` that its answer gave: when nothing has changed that the
    picture is made of, that picture stays and only the sound under it is new (`same_picture`)."""
    work = Path(work_dir).resolve()
    out = Path(out_mp4).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    comp_dir = _stage_hyperframes_comp(timeline, work)
    page = comp_dir / "index.html"
    # Blur belongs to the finished film: a preview is for judging the cut, and stays quick, unless it asks for it.
    film = page.read_text(encoding="utf-8")
    finished = range_s is None and quality in (None, "delivery")
    blur = _blur_plan(timeline, film, range_s) if (finished or blurred) and not timeline.get("html") else None
    if blur:
        page.write_text(_blur_page(film, blur, _BLUR_FIRST), encoding="utf-8")
        range_s = range_s and (blur["start"] / blur["fps"], blur["end"] / blur["fps"])

    _, _, fps = _canvas_dims(timeline)
    drawing = _drawing_digest(comp_dir, [blur, fps, quality, _timeline_duration(timeline)]) if finished else ""
    answer = {"engine": "hyperframes", "version": HYPERFRAMES_VERSION, "file": str(out), "comp_dir": str(comp_dir),
              **({"drawing": drawing} if drawing else {})}
    if before and drawing and before[1] == drawing:
        with contextlib.suppress(RuntimeError, OSError, subprocess.SubprocessError):    # the film is drawn then
            _new_sound(before[0], _resolve_audio_path(timeline), out, timeline)
            shutil.rmtree(comp_dir, ignore_errors=True)
            return {**answer, "bytes": out.stat().st_size, "same_picture": True, **({"motion_blur": {"shutter": blur["shutter"]}} if blur else {})}
    silent_mp4 = work / "picture.mp4"
    reader, read, graph, ahead = None, None, None, 0     # `ahead`: the drawn frames that come before the part that is wanted
    laid: list[tuple[list[list[int]], Path]] = []
    told: dict = {}

    try:
        lint_proc = renderer.run(["lint"], cwd=comp_dir, timeout=RENDER_S)
        if lint_proc.returncode != 0:
            lint_log = comp_dir / "lint.txt"
            lint_log.write_text(lint_proc.stdout + lint_proc.stderr, encoding="utf-8")
            raise EngineError(
                f"{HYPERFRAMES_ENGINE} lint failed: {renderer.report(lint_proc)}",
                f"Fix the HyperFrames HTML composition and retry; the whole lint log is in {lint_log}.",
            )

        if words:
            reader = ThreadPoolExecutor(1)
            read = reader.submit(renderer.check_words, comp_dir, _timeline_duration(timeline))
        if quality is None and blur:
            quality = "delivery"    # as good as the usual setting, and its encoder keeps up with that many pictures
        flags = ["--quality", str(quality)] if quality in ("draft", "looks", "delivery") else []
        if blur:
            pictures, skip, laid = _draw_blurred(silent_mp4, comp_dir, film, blur, flags, RENDER_S * blur["samples"], told)
            graph = _blur_graph(blur, pictures, [runs for runs, _ in laid], skip)
        else:
            total, span = round(_timeline_duration(timeline) * fps), []
            if range_s is not None:
                first, last = (round(float(at) * fps) for at in range_s)
                if _worth_a_cut(comp_dir, last - first, total):
                    span = ["--start", f"{float(range_s[0]):g}", "--end", f"{float(range_s[1]):g}"]
                else:
                    ahead = first
            _draw_page(comp_dir, silent_mp4, fps, flags, RENDER_S, told, span, pictures=0 if span else total)
        page_words = read.result() if read else None
    finally:
        if reader:
            reader.shutdown()   # it reads files of `comp_dir`, which goes next
        renderer.cleanup_project_history(comp_dir)

    clips = [clip for _, clip in laid]
    _encode_final(silent_mp4, _resolve_audio_path(timeline), out, timeline, range_s=range_s, graph=graph, over=clips, skip=ahead)
    for path in (silent_mp4, *clips):
        path.unlink(missing_ok=True)
    shutil.rmtree(comp_dir, ignore_errors=True)
    return {
        **answer,
        "bytes": out.stat().st_size if out.is_file() else 0,
        **told,
        **({"words": page_words} if page_words else {}),
        **({"motion_blur": _blur_told(blur, pictures, [run for runs, _ in laid for run in runs])} if blur else {}),
    }


def _drawing_digest(comp_dir: Path, how: list) -> str:
    """What the picture of a film is made of: every file of its page, how it is drawn, and this code. Whatever it leaves
    out would keep an old picture, so it takes in the whole folder and not the parts that are known to matter."""
    said = hashlib.sha256(json.dumps([HYPERFRAMES_VERSION, how], sort_keys=True).encode())
    for path in (Path(__file__), Path(renderer.__file__), *sorted(comp_dir.rglob("*"))):
        name = path.relative_to(comp_dir).as_posix() if path.is_relative_to(comp_dir) else path.name
        if path.is_file() and not name.startswith("."):     # the engine's own notes start with a dot
            with path.open("rb") as held:
                said.update(f"{name}\n{hashlib.file_digest(held, 'sha256').hexdigest()}\n".encode())
    return said.hexdigest()


def _new_sound(film: Path, audio_path: Path | None, out_mp4: Path, timeline: dict) -> None:
    """The film with another sound under its own picture, which is copied and not made anew."""
    _, _, fps = _canvas_dims(timeline)
    made = out_mp4.with_name(f"{out_mp4.stem}.sound.mp4")    # `film` may be the file that it replaces
    sound = ["-c:a", "aac", "-b:a", "256k", "-ar", str(audio_adapter.SR), "-t", f"{round(_timeline_duration(timeline) * fps) / fps:.6f}"]
    try:
        _run_ffmpeg(["-y", "-v", "error", "-i", str(film), *(["-i", str(audio_path)] if audio_path else []), "-map", "0:v:0",
                     *(["-map", "1:a:0", *sound] if audio_path else ["-an"]), "-c:v", "copy", "-movflags", "+faststart", str(made)])
        os.replace(made, out_mp4)
    finally:
        made.unlink(missing_ok=True)


def _blur_told(blur: dict, pictures: int, runs: list[list[int]]) -> dict:
    """What was done: the angle of the shutter, the seconds that stayed sharp, those that took more pictures than usual, and how many were drawn."""
    def seconds(some) -> list[list[float]]:
        joined: list[list[int]] = []        # neighbours that got another number of pictures are one stretch to a person
        for a, z, *_ in sorted(some):
            if joined and a <= joined[-1][1]:
                joined[-1][1] = max(joined[-1][1], z)
            else:
                joined.append([a, z])
        return [[round(a / blur["fps"], 3), round(z / blur["fps"], 3)] for a, z in joined]

    return {"shutter": blur["shutter"], "samples": blur["samples"], "sharp_s": seconds(blur["sharp"]),
            "fast_s": seconds(run for run in runs if run[2] > blur["samples"]),
            "pictures": (blur["end"] - blur["start"]) * pictures + _pictures(runs)}


def _scenes_as_clips(timeline: dict, work_dir: Path, *, preview: bool = False, quality: str | None = None) -> dict:
    """The timeline that EffectCraft composes: each scene beat drawn by HyperFrames to a silent
    clip of the beat's length (`scene_clips`), and the scene beats taken out. A scene still on as
    the end sheet rises is drawn on until the sheet covers the frame, so the sheet never rises over
    an empty frame. A preview is drawn without blur. `scene_blur` says what blur the clips came out with."""
    scenes = _scene_beats(timeline)
    if not scenes:
        return timeline
    w, h, fps = _canvas_dims(timeline)
    ec = _timeline_end_card(timeline) or {}
    ec_mode = _resolve_end_frame_mode(ec)
    rises = float(ec.get("t0", ec.get("start", 0.0))) if ec_mode in ("sheet", "fade_black", "kinetic_poster_close") else None
    hold_s = float(ec.get("push", ec.get("push_s", 0.55))) if ec_mode == "sheet" else float(ec.get("fade_s", FADE_S))
    canvas = {k: v for k, v in (timeline.get("canvas") or {}).items() if not (preview and k == "motion_blur")}
    clips, blurs = [], []
    for beat in scenes:
        t0 = float(beat.get("t0", beat.get("start", 0.0)))
        t1 = float(beat.get("t1", beat.get("end", t0 + 2.0)))
        if rises is not None and t1 >= rises - 0.05:
            t1 = rises + hold_s
        length = round(t1 - t0, 4)
        one = {"canvas": {**canvas, "width": w, "height": h, "fps": fps},
               "colours": timeline.get("palette") or timeline.get("colours") or timeline.get("colors") or {},
               "language": timeline.get("language"), "_media_root": timeline.get("_media_root"), "duration_s": length,
               "tracks": {"beats": [{**{k: v for k, v in beat.items() if k not in ("t0", "t1")}, "start": 0.0, "end": length}],
                          "visuals": [], "captions": [], "audio": {}, "end_card": {"enabled": False}}}
        clip = Path(work_dir).resolve() / "scenes" / f"scene-{beat['id']}.mp4"
        blurs.append(render_hyperframes(one, clip.parent / str(beat["id"]), clip, quality=quality).get("motion_blur"))
        clips.append({"id": f"scene-{beat['id']}", "source": str(clip), "start": t0, "end": round(t0 + length, 4)})
    blurred = next(({"shutter": blur["shutter"]} for blur in blurs if blur), None)
    return {**_without_scenes(timeline), "scene_clips": clips, **({"scene_blur": blurred} if blurred else {})}


def render_timeline(
    timeline: dict,
    work_dir: Path,
    out_mp4: Path,
    *,
    requested_engine: str = "auto",
    range_s: tuple[float, float] | None = None,
    quality: str | None = None,
    blurred: bool = False,
    before: tuple[Path, str] | None = None,
) -> dict:
    """Orchestrate engine selection, video rendering, and audio muxing for a v2 timeline.
    Supports native partial range previews (`range_s=(s0, s1)`, with motion blur when `blurred`) and quality presets
    (`draft|looks|delivery`). `before` is the film as it was made last (`render_hyperframes`)."""
    effective_engine = requested_engine
    if (range_s is not None or quality is not None) and requested_engine == "auto":
        effective_engine = "hyperframes"
    choice = choose_engine(timeline, requested=effective_engine)
    out = Path(out_mp4).resolve()
    if choice["engine"] == "effectcraft":
        apart = _scenes_as_clips(timeline, Path(work_dir), preview=not blurred and (range_s is not None or quality not in (None, "delivery")), quality=quality)
        if range_s is not None:
            full_tmp = Path(work_dir).resolve() / "full-before-slice.mp4"
            try:
                rendered = render_effectcraft(apart, work_dir, full_tmp)
                span_s = max(0.05, float(range_s[1]) - float(range_s[0]))
                out.parent.mkdir(parents=True, exist_ok=True)
                _run_ffmpeg([
                    "-y", "-v", "error", "-ss", f"{max(0.0, float(range_s[0])):.4f}",
                    "-t", f"{span_s:.4f}", "-i", str(full_tmp),
                    "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out),
                ])
                rendered = {**rendered, "file": str(out), "bytes": out.stat().st_size if out.is_file() else 0}
            finally:
                full_tmp.unlink(missing_ok=True)
        else:
            rendered = render_effectcraft(apart, work_dir, out)
        if apart.get("scene_blur"):      # its scenes come as clips, which are blurred already
            rendered = {**rendered, "motion_blur": apart["scene_blur"]}
    else:
        rendered = render_hyperframes(timeline, work_dir, out, range_s=range_s, quality=quality,
                                      words=range_s is None and quality in (None, "delivery"), blurred=blurred, before=before)

    width, height, fps_int = _canvas_dims(timeline)
    fps = float(fps_int)
    duration_s = (float(range_s[1]) - float(range_s[0])) if range_s is not None else _timeline_duration(timeline)
    size_bytes = rendered["bytes"]

    if out.is_file() and size_bytes > 0:
        try:
            probed = probe_video(out)
            if probed["width"] > 0:
                width = probed["width"]
            if probed["height"] > 0:
                height = probed["height"]
            if probed["fps"] > 0:
                fps = probed["fps"]
            if probed["duration_s"] > 0:
                duration_s = probed["duration_s"]
            size_bytes = probed["bytes"]
        except (RuntimeError, OSError, ValueError):
            pass

    return {
        "engine": choice["engine"],
        "version": rendered["version"],
        "reason": choice["reason"],
        "fallback": choice["fallback"],
        **({"motion_blur": rendered["motion_blur"]} if rendered.get("motion_blur") else {}),
        **({"words": rendered["words"]} if rendered.get("words") else {}),
        **{key: rendered[key] for key in ("drawing", "same_picture", "slowly", "no_chip", "shader") if rendered.get(key)},
        "file": str(out),
        "bytes": size_bytes,
        "duration_s": round(duration_s, 3),
        "width": width,
        "height": height,
        "fps": round(fps, 3),
    }


def concat_videos(
    part_paths: list[Path],
    out_mp4: Path,
    *,
    work_dir: Path | None = None,
    target_lufs: float | None = None,
) -> dict:
    """Join ordered rendered chapter MP4 parts seamlessly via FFmpeg concat demuxer.

    Uses lossless video stream copy (`-c copy`) by default; when `target_lufs` is specified,
    keeps video stream copy while applying an episode-wide audio loudness pass so chapter joins
    keep uniform volume (`-14 LUFS` standard).
    """
    parts = [Path(p).resolve() for p in (part_paths or ())]
    if not parts:
        raise EngineError("No video parts provided to concatenate.", "Render at least one chapter part first.")
    missing = [str(p) for p in parts if not p.is_file()]
    if missing:
        raise EngineError(f"Missing video part(s) for concatenation: {', '.join(missing)}", "Rebuild missing chapter parts.")

    out = Path(out_mp4).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(work_dir).resolve() if work_dir is not None else out.parent
    scratch.mkdir(parents=True, exist_ok=True)

    list_file = scratch / "concat_parts.txt"
    lines = []
    for p in parts:
        escaped = str(p).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    raw_concat_wav: Path | None = None
    norm_concat_wav: Path | None = None
    try:
        cmd = ["-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(list_file)]
        if target_lufs is not None:
            raw_concat_wav = scratch / "concat-audio-raw.wav"
            norm_concat_wav = scratch / "concat-audio-norm.wav"
            _run_ffmpeg(
                ["-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(list_file),
                 "-vn", "-ac", "2", "-ar", str(audio_adapter.SR), "-c:a", "pcm_s16le", str(raw_concat_wav)],
                timeout=RENDER_S,
            )
            audio_adapter.loudnorm(raw_concat_wav, norm_concat_wav, target=float(target_lufs))
            audio_adapter._converge_loudness(norm_concat_wav, target_lufs=float(target_lufs))
            cmd = [
                "-y", "-v", "error",
                "-f", "concat", "-safe", "0", "-i", str(list_file),
                "-i", str(norm_concat_wav),
                "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "256k", "-ar", str(audio_adapter.SR),
                "-shortest",
            ]
        else:
            cmd += ["-c", "copy"]
        cmd += ["-movflags", "+faststart", str(out)]

        try:
            _run_ffmpeg(cmd)
        except RuntimeError as exc:
            raise EngineError(f"FFmpeg concat failed: {exc}", "Check chapter MP4 codecs/parameters and retry.") from None
    finally:
        list_file.unlink(missing_ok=True)
        if raw_concat_wav is not None:
            raw_concat_wav.unlink(missing_ok=True)
        if norm_concat_wav is not None:
            norm_concat_wav.unlink(missing_ok=True)

    width, height, fps, duration_s = 0, 0, 0.0, 0.0
    size_bytes = out.stat().st_size if out.is_file() else 0
    if out.is_file() and size_bytes > 0:
        try:
            probed = probe_video(out)
            width = probed["width"]
            height = probed["height"]
            fps = probed["fps"]
            duration_s = probed["duration_s"]
            size_bytes = probed["bytes"]
        except (RuntimeError, OSError, ValueError):
            pass

    return {
        "file": str(out),
        "parts": len(parts),
        "bytes": size_bytes,
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "duration_s": round(duration_s, 3),
    }


def join_takes(takes: list[tuple[Path, float, float]], out_mp4: Path, out_wav: Path) -> dict:
    """Cut each take to its `[start, end]` seconds, widened to whole frames of the first take's rate,
    and join the cuts in order: one silent picture (H.264, the first take's size and frame rate) and
    one 48 kHz mono voice track. Each cut gives the picture and the voice the same whole number of
    frames, so the two stay together however many takes are joined. `cuts` are the seconds cut."""
    if not takes:
        raise EngineError("No takes to join.", "Name the presenter's parts in `edit.presenter.parts`.")
    first = probe_video(Path(takes[0][0]))
    w, h, fps = first["width"], first["height"], first["fps"] or 30.0
    args: list[str] = ["-y", "-v", "error"]
    chain, cuts = [], []
    for i, (path, start, end) in enumerate(takes):
        a, b = math.floor(start * fps + 1e-6), math.ceil(end * fps - 1e-6)
        cuts.append((a / fps, b / fps))
        args += ["-i", str(path)]
        chain.append(f"[{i}:v:0]fps={fps},scale={w}:{h},setsar=1,trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS[v{i}];"
                     f"[{i}:a:0]atrim=start={a / fps:.6f}:end={b / fps:.6f},asetpts=PTS-STARTPTS,apad=whole_dur={(b - a) / fps:.6f},"
                     f"atrim=end={(b - a) / fps:.6f},aresample={audio_adapter.SR},aformat=channel_layouts=mono[a{i}]")
    joined = "".join(f"[v{i}][a{i}]" for i in range(len(takes))) + f"concat=n={len(takes)}:v=1:a=1[v][a]"
    Path(out_mp4).parent.mkdir(parents=True, exist_ok=True)
    try:
        _run_ffmpeg([*args, "-filter_complex", ";".join([*chain, joined]),
                     "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "15", "-pix_fmt", "yuv420p",
                     "-movflags", "+faststart", str(out_mp4),
                     "-map", "[a]", "-vn", "-c:a", "pcm_s16le", str(out_wav)])
    except RuntimeError as exc:
        raise EngineError(f"Joining the presenter's takes failed: {exc}", "Check that every take is a clip with sound.") from None
    return {"file": str(out_mp4), "voice": str(out_wav), "cuts": cuts, "duration_s": round(sum(b - a for a, b in cuts), 3)}


def mux_audio(video_mp4: Path, audio_path: Path, out_mp4: Path) -> dict:
    """Mux a mastered audio track onto a rendered MP4 via lossless video stream copy + AAC 256k."""
    src_video = Path(video_mp4).resolve()
    src_audio = Path(audio_path).resolve()
    out = Path(out_mp4).resolve()
    if not src_video.is_file():
        raise EngineError(f"Missing video file for audio mux: {src_video}", "Render the video track first.")
    if not src_audio.is_file():
        raise EngineError(f"Missing audio file for mux: {src_audio}", "Build the audio mixdown first.")
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        _run_ffmpeg([
            "-y", "-v", "error", "-i", str(src_video), "-i", str(src_audio),
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "copy",
            "-c:a", "aac", "-b:a", "256k", "-ar", str(audio_adapter.SR),
            "-map_metadata", "-1", "-shortest", "-movflags", "+faststart", str(out),
        ])
    except RuntimeError as exc:
        raise EngineError(f"FFmpeg audio mux failed: {exc}", "Check the video and WAV streams and retry.") from None

    width, height, fps, duration_s = 0, 0, 0.0, 0.0
    size_bytes = out.stat().st_size if out.is_file() else 0
    if out.is_file() and size_bytes > 0:
        try:
            probed = probe_video(out)
            width = probed["width"]
            height = probed["height"]
            fps = probed["fps"]
            duration_s = probed["duration_s"]
            size_bytes = probed["bytes"]
        except (RuntimeError, OSError, ValueError):
            pass

    return {
        "file": str(out),
        "bytes": size_bytes,
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "duration_s": round(duration_s, 3),
    }


def probe_video(path: Path) -> dict:
    """Probe a video file via `ffprobe` -> `{width, height, fps, duration_s, has_audio, codec, bytes}`."""
    target = Path(path)
    proc = _run_ffprobe([
        "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(target),
    ])
    info = json.loads(proc.stdout or "{}")
    streams = info.get("streams") or []
    fmt = info.get("format") or {}
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})

    num_s, _, den_s = str(video.get("avg_frame_rate") or "0/1").partition("/")
    den = float(den_s or 1.0)
    fps = round(float(num_s or 0.0) / den, 3) if den else 0.0
    size_bytes = target.stat().st_size if target.is_file() else int(fmt.get("size") or 0)

    return {
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": fps,
        "duration_s": round(float(fmt.get("duration") or 0.0), 3),
        "has_audio": bool(audio),
        **({"audio_s": round(float(audio["duration"]), 3)} if str(audio.get("duration") or "").replace(".", "", 1).isdigit() else {}),
        "codec": str(video.get("codec_name") or ""),
        "bytes": size_bytes,
    }


SCENE_CUT_MIN = 20.0        # the least mean grey change (of 255) from one frame to the next that can be a cut
SCENE_CUT_RATIO = 3.0       # how many times the median change of the frames around it a cut's change is
SCENE_CUT_AROUND_S = 0.5    # how far on each side of a frame those frames reach
CUT_MERGE_S = 0.35          # cuts closer than this are one cut
DIM_LUMA = 45.0             # the mean grey (of 255) under which a frame is near-dark
DIM_MIN_S = 0.5             # the shortest near-dark span that a person is asked to look at
_SCAN_PX = (72, 128)        # the small copy of each frame that the scan compares
_HOLD_SECONDS = 1.25
_SLACK_SECONDS = 3.0        # the shortest stretch that is said to sag; 8 of 90 finished films hold one
_SLACK_SHARE = 0.3          # of the film's own median movement
_SLACK_MIN_MOVE = 0.4       # a film whose median movement is under this is calm all through
_FLASH_STEP = 0.1           # WCAG 2.3.1: a flash is two opposing changes of at least a tenth of full light,
_FLASH_DARKER = 0.8         # whose darker picture is under this,
_FLASH_AREA = 0.25          # over a quarter of the frame. The standard measures a part of a screen that nobody knows here.
_FLASH_TURNS = 7            # Seven such changes within a second are more than three flashes, when that quarter makes seven of
                            # its own: quick cuts between other pictures change each place less often than the frame.
_POP_STEP = 28.0            # how far a pixel jumps (of 255) in a part of the picture that is wrong for a frame or two
_POP_AREA = (0.004, 0.5)    # the share of the frame that jumps: a word, not a glint, and less than another picture
_POP_QUIET = 4              # for how many frames the place is still before the jump, and after it


def _still_matches(first: np.ndarray, now: np.ndarray) -> bool:
    """Compare against the start of the hold so a slow, continuous move adds up.

    The scan is an 8 by 8 grid. A single active region can be the whole point
    of a shot, such as a needle moving over a mostly stationary gauge.
    """
    changed = np.abs(now - first) >= 12
    count = np.count_nonzero(changed)
    if count >= .01 * changed.size:
        return False
    cell = changed.size // 64
    if count < .15 * cell:
        return True
    height, width = changed.shape
    tiles = changed.reshape(8, height // 8, 8, width // 8)
    return bool(tiles.sum(axis=(1, 3)).max() < .15 * cell)


class _Flashes:
    """Counts the changes from dark to light and back that a large part of the frame makes together."""

    def __init__(self, rate: float):
        self.rate, self.turns, self.last = rate, [], 0
        self.low = self.high = self.way = self.own = self.count = None

    def see(self, i: int, grey: np.ndarray) -> None:
        light = (grey / 255.0) ** 2.2
        if self.way is None:
            self.low, self.high, self.way = light.copy(), light.copy(), np.zeros(light.shape, dtype=np.int8)
            self.own, self.count = np.full((_FLASH_TURNS, *light.shape), -9.0, dtype=np.float32), np.zeros(light.shape, dtype=np.int64)
            return
        up = (light - self.low >= _FLASH_STEP) & (self.low < _FLASH_DARKER) & (self.way != 1)
        down = (self.high - light >= _FLASH_STEP) & (light < _FLASH_DARKER) & (self.way != -1)
        self.way[up], self.way[down] = 1, -1
        self.high = np.where(up, light, np.maximum(self.high, light))
        self.low = np.where(down, light, np.minimum(self.low, light))
        self.high[down], self.low[up] = light[down], light[up]
        turned = up | down
        if not turned.any():
            return
        rows, columns = np.nonzero(turned)
        self.own[self.count[turned] % _FLASH_TURNS, rows, columns] = i / self.rate
        self.count[turned] += 1
        for way, share in ((1, up.mean()), (-1, down.mean())):
            if share >= _FLASH_AREA and way != self.last:
                oldest = np.take_along_axis(self.own, (self.count % _FLASH_TURNS)[None], axis=0)[0]
                self.turns.append((i / self.rate, float((oldest >= i / self.rate - 1.0).mean()) >= _FLASH_AREA))
                self.last = way

    def spans(self) -> list[dict]:
        found: list[list[float]] = []
        for (a, _), (b, own) in zip(self.turns, self.turns[_FLASH_TURNS - 1:]):
            if b - a > 1.0 or not own:
                continue
            if found and a <= found[-1][1]:
                found[-1][1] = b
            else:
                found.append([a, b])
        return [{"start_s": round(a, 3), "end_s": round(b, 3)} for a, b in found]


def _part_pops(film: list[np.ndarray]) -> int:
    """How many frames, one or two, a part of the picture is another one for, such as a title that jumps
    and is back; 0 when none does. `film` holds the frames around, with the jump right after the first
    `_POP_QUIET`. The place is still before and after, so a counter or a swipe is no pop, and nothing else
    of that size moves meanwhile, so a shape that crosses the place is none either."""
    before, last = film[_POP_QUIET - 1], film[-_POP_QUIET:]
    for length in (1, 2):
        between, after = film[_POP_QUIET:_POP_QUIET + length], film[_POP_QUIET + length]
        jumps = np.abs(after - before) <= _POP_STEP / 4
        for now in between:
            jumps &= (np.abs(now - before) >= _POP_STEP) & (np.abs(now - after) >= _POP_STEP)
        count = np.count_nonzero(jumps)
        if not _POP_AREA[0] * jumps.size <= count <= _POP_AREA[1] * jumps.size:
            continue
        if np.count_nonzero(np.abs(after - before) >= _POP_STEP / 2) > .25 * count:
            continue
        if all(np.count_nonzero(np.abs(one - before)[jumps] > _POP_STEP / 4) <= .1 * count for one in (*film[:_POP_QUIET - 1], *last)):
            return length
    return 0


def _slack_spans(changes: list[float], cuts: list[float], rate: float) -> list[dict]:
    """The stretches of `_SLACK_SECONDS` or more in which a film moves far less than it does elsewhere.
    Movement is the mean change of the picture over one second, without the cuts."""
    window = max(1, round(rate))
    if len(changes) < 3 * _SLACK_SECONDS * rate:
        return []
    moves = np.asarray(changes, dtype=np.float64)
    for cut in cuts:
        at = round(cut * rate)
        near = np.r_[moves[max(1, at - 3):at], moves[at + 1:at + 4]]
        moves[at] = float(np.median(near)) if near.size else 0.0
    level = np.convolve(moves, np.ones(window), "same") / np.convolve(np.ones(len(moves)), np.ones(window), "same")
    usual = float(np.median(level))
    if usual < _SLACK_MIN_MOVE:
        return []
    spans, start = [], None
    for i, low in enumerate([*(level < _SLACK_SHARE * usual), False]):
        if low and start is None:
            start = i
        elif not low and start is not None:
            if (i - start) / rate >= _SLACK_SECONDS:
                spans.append({"kind": "slack", "start_s": round(start / rate, 3), "end_s": round(i / rate, 3),
                              "duration_s": round((i - start) / rate, 3),
                              "share": round(float(level[start:i].mean()) / usual, 2)})
            start = None
    return spans


def scan_frames(
    frames,
    fps: float,
    *,
    black_spans: list[dict] | None = None,
    dim_luma: float = DIM_LUMA,
) -> dict:
    """The cuts and near-dark spans of a film, read from its frames in order (colour or grey arrays).

    A cut is a frame whose mean grey change from the frame before is at least `SCENE_CUT_MIN` and
    `SCENE_CUT_RATIO` times the median change of the frames within `SCENE_CUT_AROUND_S` of it: a
    hard cut is a lone spike, while a pan, a fade or words that rise change the frames around them
    too. Cuts closer than `CUT_MERGE_S` are one cut, at the first. A near-dark span is a run of at
    least `DIM_MIN_S` of frames whose mean grey is under `dim_luma` (default `DIM_LUMA`); a frame
    inside `black_spans` (the black frames that `measure_video` finds) ends a span, since the black
    row speaks for it.
    The optional `motion_review` list gives a reviewer the times of long holds, of stretches that
    move far less than the rest of the film (`slack`), and of one-frame changes that immediately
    return to the preceding picture. A change of a `part` of it may last two frames.
    These are review points only. A reading hold or an impact frame may be intentional.
    The optional `flashes` are the stretches with more than three flashes within a second.
    """
    rate = float(fps) if fps and fps > 0 else 30.0
    luma_floor = float(dim_luma)
    black = [(float(b["start"]), float(b["start"]) + float(b["duration_s"])) for b in black_spans or ()]
    lumas: list[float] = []
    changes: list[float] = []
    prev = two_back = anchor = None
    near: list[np.ndarray] = []   # the last frames, each averaged, so that a thin line does not flicker in them
    hold_start = 0
    review: list[dict] = []
    flashes = _Flashes(rate)

    def finish_hold(stop: int):
        # Half-open frame interval, including the very last frame of a closing hold.
        length = stop - hold_start
        if length >= 3 and length / rate >= _HOLD_SECONDS:
            review.append({"kind": "hold", "start_s": round(hold_start / rate, 3),
                           "end_s": round(stop / rate, 3), "duration_s": round(length / rate, 3)})

    for i, frame in enumerate(frames):
        small = cv2.resize(frame, _SCAN_PX, interpolation=cv2.INTER_LINEAR)
        grey = (small if small.ndim == 2 else cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)).astype(np.float32)
        lumas.append(float(grey.mean()))
        changes.append(float(np.abs(grey - prev).mean()) if prev is not None else 0.0)
        flashes.see(i, grey)
        if two_back is not None:
            whole = min(changes[-2], changes[-1]) >= SCENE_CUT_MIN and np.abs(grey - two_back).mean() <= .25 * min(changes[-2], changes[-1])
            if whole:
                review.append({"kind": "single_frame_return", "frame": i - 1,
                               "start_s": round((i - 1) / rate, 3), "end_s": round(i / rate, 3)})
        skip = max(1, min(frame.shape[:2]) // 500)   # an average over a 4K frame takes longer than the rest of the scan
        fine = cv2.resize(frame[::skip, ::skip], _SCAN_PX, interpolation=cv2.INTER_AREA)
        near = [*near, (fine if fine.ndim == 2 else cv2.cvtColor(fine, cv2.COLOR_BGR2GRAY)).astype(np.float32)][-(2 * _POP_QUIET + 2):]
        if len(near) == 2 * _POP_QUIET + 2 and (length := _part_pops(near)):
            first = i + 1 - len(near) + _POP_QUIET
            if not any(e.get("frame") == first for e in review[-4:]):   # the whole picture was named already
                review.append({"kind": "single_frame_return", "frame": first, "part": True,
                               "start_s": round(first / rate, 3), "end_s": round((first + length) / rate, 3)})
        two_back, prev = prev, grey
        if anchor is None or not _still_matches(anchor, grey):
            finish_hold(i)
            hold_start, anchor = i, grey
    finish_hold(len(changes))

    half = max(2, round(rate * SCENE_CUT_AROUND_S))
    cuts: list[float] = []
    for i in range(1, len(changes)):
        around = changes[max(1, i - half):i] + changes[i + 1:i + 1 + half]
        spike = changes[i] >= SCENE_CUT_MIN and changes[i] >= SCENE_CUT_RATIO * float(np.median(around or [0.0]))
        if spike and (not cuts or i / rate - cuts[-1] >= CUT_MERGE_S):
            cuts.append(round(i / rate, 3))

    dim: list[dict] = []
    start = None
    for i, luma in enumerate([*lumas, 255.0]):   # a bright frame after the last one ends an open span
        t = i / rate
        dark = luma < luma_floor and not any(a <= t < b for a, b in black)
        if dark and start is None:
            start = i
        elif not dark and start is not None:
            if (i - start) / rate >= DIM_MIN_S:
                dim.append({"start_s": round(start / rate, 3), "end_s": round(t, 3), "duration_s": round((i - start) / rate, 3),
                            "mean_luma": round(float(np.mean(lumas[start:i])), 1)})
            start = None
    # A stretch that is mostly one hold is named by the hold.
    holds = [(span["start_s"], span["end_s"]) for span in review if span["kind"] == "hold"]
    review += [span for span in _slack_spans(changes, cuts, rate)
               if sum(max(0.0, min(b, span["end_s"]) - max(a, span["start_s"])) for a, b in holds) < span["duration_s"] / 2]
    # Leave a black interval to the existing black-frame check.
    review = [span for span in review if not any(
        a < span["end_s"] and span["start_s"] < b for a, b in black)]
    return {"cuts": cuts, "dim_spans": dim, **({"motion_review": review} if review else {}),
            **({"flashes": spans} if (spans := flashes.spans()) else {})}


def scan_video(path: Path, *, black_spans: list[dict] | None = None, dim_luma: float = DIM_LUMA) -> dict:
    """`scan_frames` over every frame of a video file, decoded in this process by OpenCV. A file
    that OpenCV cannot open has no cuts and no near-dark spans."""
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            return {"cuts": [], "dim_spans": []}

        def frames():
            ok, frame = cap.read()
            while ok and frame is not None:
                yield frame
                ok, frame = cap.read()

        return scan_frames(frames(), cap.get(cv2.CAP_PROP_FPS), black_spans=black_spans, dim_luma=dim_luma)
    finally:
        cap.release()


def _parse_black_spans(stderr: str, total_s: float) -> list[dict]:
    starts = [float(s) for s in re.findall(r"black_start:\s*([0-9.]+)", stderr)]
    lengths = [float(d) for d in re.findall(r"black_duration:\s*([0-9.]+)", stderr)]
    lengths += [max(0.0, total_s - s) for s in starts[len(lengths):]]
    return [{"start": round(s, 3), "duration_s": round(d, 3)} for s, d in zip(starts, lengths)]


def measure_video(path: Path, *, black_threshold: float = 0.98, dim_luma: float = DIM_LUMA) -> dict:
    """Measure a rendered video's geometry, bytes, black frames, cuts, near-dark spans
    (`scan_video`), and integrated loudness."""
    target = Path(path)
    info = probe_video(target)
    black_proc = _run_ffmpeg([
        "-hide_banner", "-nostats", "-i", str(target), "-an",
        "-vf", f"blackdetect=d=0.1:pic_th={black_threshold}", "-f", "null", "-",
    ])
    black_spans = _parse_black_spans(black_proc.stderr or "", info["duration_s"])
    loud = audio_adapter.measure_loudness(target) if info["has_audio"] else None
    scanned = scan_video(target, black_spans=black_spans, dim_luma=dim_luma)

    return {
        **info,
        "black_spans": black_spans,
        "has_black_frames": bool(black_spans),
        "scene_cuts": scanned["cuts"],
        "dim_spans": scanned["dim_spans"],
        "motion_review": scanned.get("motion_review", []),
        "flashes": scanned.get("flashes", []),
        "integrated_lufs": loud["integrated_lufs"] if loud else None,
        "true_peak_db": loud["true_peak_db"] if loud else None,
        "lra": loud["lra"] if loud else None,
        "ok": info["width"] > 0 and info["height"] > 0 and info["duration_s"] > 0 and not black_spans,
    }


def cut_review_strips(
    video_path: Path,
    cut_times: list[float],
    out_dir: Path,
    *,
    offsets: tuple[float, ...] = (-0.15, -0.04, 0.0, 0.04, 0.15),
) -> list[Path]:
    """Extract frames around every cut timestamp and tile them into horizontal PNG contact strips.

    Single stills miss 1–2 frame defects across cuts, whereas horizontal frame strips expose them immediately.
    """
    if not cut_times or not offsets:
        return []
    src = Path(video_path)
    dst_dir = Path(out_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    # clear stale strips from earlier builds so a person never reviews mixed frames
    for stale in dst_dir.glob("strip-*.png"):
        stale.unlink(missing_ok=True)

    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        cap.release()
        raise RuntimeError(f"Cannot open video for cut review strips: {src}")

    strips: list[Path] = []
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if w <= 0 or h <= 0:
            raise RuntimeError(f"Video has invalid dimensions ({w}x{h}): {src}")

        tile_w = min(w, 270)
        tile_h = max(1, round(h * tile_w / w))
        gap = 2
        divider = np.full((tile_h, gap, 3), 240, dtype=np.uint8)

        for idx, cut_t in enumerate(cut_times):
            tiles: list[np.ndarray] = []
            for off in offsets:
                sample_t = max(0.0, float(cut_t) + float(off))
                frame_idx = int(round(sample_t * fps))
                if total_frames > 0:
                    frame_idx = max(0, min(total_frames - 1, frame_idx))
                cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
                ok, frame = cap.read()
                if not ok or frame is None:
                    frame = np.zeros((h, w, 3), dtype=np.uint8)
                tile = cv2.resize(frame, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
                if abs(off) < 1e-6:
                    cv2.rectangle(tile, (0, 0), (tile_w - 1, tile_h - 1), (0, 210, 255), 3)
                label = f"{off:+.2f}s"
                cv2.rectangle(tile, (4, 4), (min(tile_w - 4, 108), 28), (12, 12, 16), -1)
                cv2.putText(tile, label, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
                tiles.append(tile)

            spaced: list[np.ndarray] = []
            for pos, tile in enumerate(tiles):
                if pos > 0:
                    spaced.append(divider)
                spaced.append(tile)
            strip_img = np.hstack(spaced)
            out_path = dst_dir / f"strip-{idx:02d}-at-{float(cut_t):.2f}s.png"
            if not cv2.imwrite(str(out_path), strip_img):
                raise RuntimeError(f"Failed to write review strip: {out_path}")
            strips.append(out_path)
    finally:
        cap.release()
    return strips


_ASCII_TRANS = str.maketrans({
    "č": "c", "ć": "c", "š": "s", "ž": "z", "đ": "dj",
    "Č": "C", "Ć": "C", "Š": "S", "Ž": "Z", "Đ": "Dj",
    "€": "EUR", "—": "-", "–": "-", "…": "...", "„": '"', "“": '"', "”": '"', "’": "'",
})


def _ascii_label(text: str, max_chars: int = 44) -> str:
    """Fold Unicode text cleanly to printable ASCII for OpenCV footer strips."""
    raw = str(text or "").translate(_ASCII_TRANS)
    # Transliterate common Serbian/Russian Cyrillic letters when present
    cyr = {
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "ђ": "dj", "е": "e", "ж": "z", "з": "z",
        "и": "i", "ј": "j", "к": "k", "л": "l", "љ": "lj", "м": "m", "н": "n", "њ": "nj", "о": "o",
        "п": "p", "р": "r", "с": "s", "т": "t", "ћ": "c", "у": "u", "ф": "f", "х": "h", "ц": "c",
        "ч": "c", "џ": "dz", "ш": "s", "ы": "y", "э": "e", "ю": "yu", "я": "ya", "й": "j",
    }
    out_chars: list[str] = []
    for ch in raw:
        lo = ch.lower()
        if lo in cyr:
            rep = cyr[lo]
            out_chars.append(rep.capitalize() if ch.isupper() else rep)
        elif 32 <= ord(ch) < 127:
            out_chars.append(ch)
        else:
            out_chars.append(" ")
    cleaned = re.sub(r"\s+", " ", "".join(out_chars)).strip()
    if len(cleaned) > max_chars:
        return cleaned[: max(1, max_chars - 3)].rstrip() + "..."
    return cleaned


def _snippet_at(words: list[dict] | None, t: float, *, window_s: float = 0.6) -> str:
    """Return spoken words around timestamp `t` for a grid cell footer."""
    if not words:
        return ""
    picked: list[str] = []
    for w in words:
        if not isinstance(w, dict):
            continue
        tok = str(w.get("word") or w.get("text") or "").strip()
        if not tok:
            continue
        s = float(w.get("start", w.get("t0", 0.0)))
        e = float(w.get("end", w.get("t1", s)))
        if e >= t - window_s and s <= t + window_s:
            picked.append(tok)
    return " ".join(picked)


def _find_phrase_window(words: list[dict], phrase: str) -> tuple[float, float] | None:
    """Locate the first contiguous match of `phrase` in a word list (case/diacritic-insensitive)."""
    needle = [_ascii_label(tok, 64).lower().strip(".,!?;:\"'()") for tok in phrase.split() if tok.strip()]
    needle = [n for n in needle if n]
    if not needle or not words:
        return None
    norm_words: list[tuple[str, float, float]] = []
    for w in words:
        if not isinstance(w, dict):
            continue
        tok = _ascii_label(str(w.get("word") or w.get("text") or ""), 64).lower().strip(".,!?;:\"'()")
        s = float(w.get("start", w.get("t0", 0.0)))
        e = float(w.get("end", w.get("t1", s)))
        if tok:
            norm_words.append((tok, s, e))
    n = len(needle)
    for idx in range(len(norm_words) - n + 1):
        if all(norm_words[idx + j][0] == needle[j] for j in range(n)):
            return (norm_words[idx][1], norm_words[idx + n - 1][2])
    return None


def build_transcript_grid(
    video_path: Path,
    out_dir: Path,
    *,
    words: list[dict] | None = None,
    start_s: float = 0.0,
    end_s: float | None = None,
    every_s: float | None = None,
    every_frame: bool = False,
    around_phrase: str | None = None,
    padding_s: float = 1.0,
    cols: int = 4,
    rows: int = 3,
    cell_w: int = 480,
) -> dict:
    """Extract evenly spaced or per-frame contact-sheet grids with timestamp + spoken transcript
    in a dark footer strip strictly BELOW each frame cell (never drawn over the picture)."""
    src = Path(video_path)
    dst_dir = Path(out_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    for stale in dst_dir.glob("grid-*.png"):
        stale.unlink(missing_ok=True)

    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        cap.release()
        raise RuntimeError(f"Cannot open video for transcript grid: {src}")

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        if fps <= 0:
            fps = 30.0
        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        if w <= 0 or h <= 0:
            raise RuntimeError(f"Video has invalid dimensions ({w}x{h}): {src}")
        dur_s = (total_frames / fps) if total_frames > 0 else 0.0

        s0 = max(0.0, float(start_s))
        s1 = float(end_s) if end_s is not None else dur_s
        if around_phrase and words:
            found = _find_phrase_window(words, around_phrase)
            if found is not None:
                s0 = max(0.0, found[0] - float(padding_s))
                s1 = min(dur_s if dur_s > 0 else found[1] + float(padding_s), found[1] + float(padding_s))
        if dur_s > 0:
            s1 = min(dur_s, max(s0, s1))
        cols = max(1, int(cols))
        rows = max(1, int(rows))
        per_sheet = cols * rows
        tile_w = max(120, int(cell_w))
        tile_h = max(80, round(h * tile_w / w))
        footer_h = 44

        timestamps: list[float] = []
        if every_frame:
            f0 = max(0, int(round(s0 * fps)))
            f1 = max(f0, int(round(s1 * fps)))
            if total_frames > 0:
                f1 = min(total_frames - 1, f1)
            max_samples = 240
            span_frames = max(1, f1 - f0 + 1)
            step_f = max(1, (span_frames + max_samples - 1) // max_samples)
            timestamps = [round(fi / fps, 4) for fi in range(f0, f1 + 1, step_f)]
        elif every_s is not None and float(every_s) > 0:
            step = float(every_s)
            t = s0
            while t <= s1 + 1e-6 and len(timestamps) < 240:
                timestamps.append(round(t, 4))
                t += step
        else:
            count = per_sheet
            if count == 1 or s1 <= s0:
                timestamps = [round(s0, 4)]
            else:
                timestamps = [round(s0 + (s1 - s0) * i / (count - 1), 4) for i in range(count)]

        if not timestamps:
            timestamps = [round(s0, 4)]

        cells: list[np.ndarray] = []
        for t in timestamps:
            frame_idx = int(round(t * fps))
            if total_frames > 0:
                frame_idx = max(0, min(total_frames - 1, frame_idx))
            cap.set(cv2.CAP_PROP_POS_FRAMES, frame_idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                frame = np.zeros((h, w, 3), dtype=np.uint8)
            resized = cv2.resize(frame, (tile_w, tile_h), interpolation=cv2.INTER_AREA)
            # Footer bar strictly BELOW the frame (frame pixels stay 100% untouched)
            footer = np.full((footer_h, tile_w, 3), (24, 18, 16), dtype=np.uint8)
            ts_text = f"{t:05.2f}s"
            snippet = _ascii_label(_snippet_at(words, t), max_chars=max(16, (tile_w - 92) // 8))
            cv2.putText(footer, ts_text, (8, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (90, 215, 255), 1, cv2.LINE_AA)
            if snippet:
                cv2.putText(footer, snippet, (78, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (240, 242, 245), 1, cv2.LINE_AA)
            cell = np.vstack([resized, footer])
            cells.append(cell)

        gap = 4
        cell_h_total = tile_h + footer_h
        blank_cell = np.full((cell_h_total, tile_w, 3), (12, 12, 16), dtype=np.uint8)
        sheet_paths: list[Path] = []
        for sheet_idx in range(0, len(cells), per_sheet):
            chunk = cells[sheet_idx : sheet_idx + per_sheet]
            while len(chunk) < per_sheet:
                chunk.append(blank_cell)
            grid_rows: list[np.ndarray] = []
            for r in range(rows):
                row_cells = chunk[r * cols : (r + 1) * cols]
                row_parts: list[np.ndarray] = []
                for c_idx, cell in enumerate(row_cells):
                    if c_idx > 0:
                        row_parts.append(np.full((cell_h_total, gap, 3), (38, 38, 44), dtype=np.uint8))
                    row_parts.append(cell)
                row_img = np.hstack(row_parts)
                if r > 0:
                    grid_rows.append(np.full((gap, row_img.shape[1], 3), (38, 38, 44), dtype=np.uint8))
                grid_rows.append(row_img)
            sheet_img = np.vstack(grid_rows)
            out_path = dst_dir / f"grid-{sheet_idx // per_sheet:02d}.png"
            if not cv2.imwrite(str(out_path), sheet_img):
                raise RuntimeError(f"Failed to write transcript grid: {out_path}")
            sheet_paths.append(out_path)
    finally:
        cap.release()

    return {
        "files": [str(p) for p in sheet_paths],
        "timestamps": timestamps,
        "start_s": round(s0, 3),
        "end_s": round(s1, 3),
        "frame_size": [tile_w, tile_h],
        "cell_size": [tile_w, tile_h + footer_h],
        "footer_h": footer_h,
    }


def _atempo_chain(speed: float) -> str:
    """Build a valid FFmpeg `atempo` filter chain for any positive playback speed (0.25..4.0)."""
    sp = max(0.25, min(4.0, float(speed)))
    parts: list[str] = []
    while sp > 2.0:
        parts.append("atempo=2.0")
        sp /= 2.0
    while sp < 0.5:
        parts.append("atempo=0.5")
        sp /= 0.5
    parts.append(f"atempo={sp:.4f}")
    return ",".join(parts)


def hold_in_clip(src_path: str | Path, dst_path: str | Path, holds: list[tuple[int, int, int]], *, fps: int, frame: tuple[int, int], sound: Path | None = None) -> Path:
    """A clip in which somebody speaks, with a pause put in: at each `(frame, how many frames more, how many frames are quiet before it)`
    the picture goes back and forth over the quiet ones, so the person stays alive and the lips stay on the words after it."""
    src, dst = Path(src_path), Path(dst_path)
    parts, joined, since = [f"[0:v]{','.join([f'fps={int(fps)}:start_time=0', *footage.ready(src, frame), 'format=yuv420p'])},split={3 * len(holds) + 1}"
                            + "".join(f"[s{n}]" for n in range(3 * len(holds) + 1))], [], 0
    for n, (at, more, quiet) in enumerate(sorted(holds)):
        times = max(1, math.ceil(more / (2 * max(1, min(quiet, at)))))
        reach = max(1, min(at, more // (2 * times)))     # so many frames back, and forth again
        whole = min(more, 2 * reach * times)
        parts += [f"[s{3 * n}]trim=start_frame={since}:end_frame={at},setpts=PTS-STARTPTS[a{n}]",
                  f"[s{3 * n + 1}]trim=start_frame={at - reach}:end_frame={at},setpts=PTS-STARTPTS,reverse[r{n}]",
                  f"[s{3 * n + 2}]trim=start_frame={at - reach}:end_frame={at},setpts=PTS-STARTPTS[f{n}]",
                  f"[r{n}][f{n}]concat=n=2:v=1:a=0,loop=loop={times - 1}:size={2 * reach}:start=0,trim=end_frame={whole},tpad=stop_mode=clone:stop={more - whole},setpts=N/({int(fps)}*TB)[h{n}]"]
        joined += [f"[a{n}]", f"[h{n}]"]
        since = at
    parts += [f"[s{3 * len(holds)}]trim=start_frame={since},setpts=PTS-STARTPTS[z]", f"{''.join(joined)}[z]concat=n={len(joined) + 1}:v=1:a=0[v]"]
    try:
        _run_ffmpeg(["-y", "-v", "error", "-i", str(src), *(["-i", str(sound)] if sound else []), "-filter_complex", ";".join(parts), "-map", "[v]",
                     *(["-map", "1:a", "-c:a", "aac", "-b:a", "192k"] if sound else []), "-r", str(int(fps)), "-map_metadata", "-1", "-c:v", "libx264",
                     "-preset", "veryfast", "-crf", "17", "-g", "30", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dst)])
    except RuntimeError as exc:
        raise EngineError(f"No pause could be put into {src.name}: {str(exc)[:300]}", "Check that the clip plays from its start to its end.") from None
    return dst


def prepare_visual_clip(
    src_path: str | Path,
    dst_path: str | Path,
    *,
    width: int,
    height: int,
    fps: int = 30,
    in_s: float = 0.0,
    out_s: float | None = None,
    speed: float = 1.0,
    hold_s: float = 0.0,
    drop_last_frame: bool = False,
    sharpen: bool | float = False,
    mute_audio: bool = False,
    whole: bool = False,
) -> dict:
    """Preprocess one visual clip via FFmpeg: trim (`in_s`/`out_s`), optional boundary-frame dedup
    (`drop_last_frame`), playback speed retiming (`speed`), Lanczos upscale + optional `unsharp`
    sharpening, target fps normalization, and optional final-frame clone hold (`hold_s`)."""
    src = Path(src_path)
    dst = Path(dst_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    info = probe_video(src)
    src_dur = float(info.get("duration_s") or 0.0)
    src_fps = float(info.get("fps") or fps or 30.0)
    has_audio = bool(info.get("has_audio")) and not mute_audio

    trim_start = max(0.0, float(in_s or 0.0))
    trim_end = float(out_s) if out_s is not None else src_dur
    if src_dur > 0.0:
        trim_end = min(src_dur, trim_end)
    if drop_last_frame and src_fps > 0.0:
        trim_end = max(trim_start + 0.05, trim_end - (1.0 / src_fps))

    sp = max(0.25, min(4.0, float(speed or 1.0)))
    hold = max(0.0, min(10.0, float(hold_s or 0.0)))
    tgt_fps = max(1, int(round(float(fps or 30))))

    vf_parts: list[str] = []
    if trim_end > trim_start + 1e-4:
        vf_parts.append(f"trim=start={trim_start:.4f}:end={trim_end:.4f}")
    elif trim_start > 0.0:
        vf_parts.append(f"trim=start={trim_start:.4f}")
    vf_parts.append(f"setpts=(PTS-STARTPTS)/{sp:.4f}")
    vf_parts += footage.ready(src, (int(width), int(height)))
    vf_parts.append(f"scale={int(width)}:{int(height)}:force_original_aspect_ratio=increase:force_divisible_by=2:flags=lanczos")
    if not whole:   # `whole`: the page crops the picture to its place, around the `focus` of its framing
        vf_parts.append(f"crop={int(width)}:{int(height)}")
    if sharpen is True:
        vf_parts.append("unsharp=5:5:0.55:5:5:0")
    elif isinstance(sharpen, (int, float)) and not isinstance(sharpen, bool) and float(sharpen) > 0.0:
        amt = max(0.1, min(1.5, float(sharpen)))
        vf_parts.append(f"unsharp=5:5:{amt:.2f}:5:5:0")
    vf_parts.append(f"fps={tgt_fps}")
    if hold > 0.01:
        vf_parts.append(f"tpad=stop_mode=clone:stop_duration={hold:.4f}")
    vf_parts.append("setsar=1,format=yuv420p")

    cmd: list[str] = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(src),
        "-vf", ",".join(vf_parts),
    ]
    if has_audio:
        af_parts: list[str] = []
        if trim_end > trim_start + 1e-4:
            af_parts.append(f"atrim=start={trim_start:.4f}:end={trim_end:.4f}")
        elif trim_start > 0.0:
            af_parts.append(f"atrim=start={trim_start:.4f}")
        af_parts.append("asetpts=PTS-STARTPTS")
        if abs(sp - 1.0) > 1e-3:
            af_parts.append(_atempo_chain(sp))
        if hold > 0.01:
            af_parts.append(f"apad=pad_dur={hold:.4f}")
        cmd += ["-af", ",".join(af_parts), "-ac", "2", "-c:a", "aac", "-b:a", "192k"]   # FFmpeg 9.1 never ends some mono speech at this rate
    else:
        cmd += ["-an"]

    cmd += [
        "-map_metadata", "-1", "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-g", "30",   # the preview jumps in it
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(dst),
    ]
    try:
        _run_ffmpeg(cmd)
    except RuntimeError as exc:
        raise EngineError(
            f"FFmpeg visual preparation failed for {src.name}: {str(exc)[:300]}",
            fix="Check source clip integrity and visual trim/speed parameters.",
        ) from None
    if not dst.is_file():
        raise EngineError(
            f"FFmpeg visual preparation produced no output for {src.name}",
            fix="Check source clip integrity and visual trim/speed parameters.",
        )
    out_info = probe_video(dst)
    return {
        "file": str(dst),
        "duration_s": round(float(out_info.get("duration_s") or 0.0), 3),
        "width": int(out_info.get("width") or width),
        "height": int(out_info.get("height") or height),
        "fps": float(out_info.get("fps") or tgt_fps),
    }


def measure_flf_clip(
    video_path: str | Path,
    *,
    start_frame_path: str | Path | None = None,
    end_frame_path: str | Path | None = None,
) -> dict:
    """Zero-cost local OpenCV QA for First+Last Frame transition clips: measures opening/closing
    frame lock (`start_match`, `end_match`), largest single-frame jump (`max_jump`, `max_jump_at`),
    and dead-still share (`still_share`) so sudden teleports or drift are caught before render."""
    import cv2
    import numpy as np

    src = Path(video_path)
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        return {"ok": False, "warnings": [f"Cannot open FLF clip {src.name} for QA."]}
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        if fps <= 0.0:
            fps = 24.0
        frames_small: list[np.ndarray] = []
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            h, w = frame.shape[:2]
            tw = 160
            th = max(2, int(round(h * (tw / max(1, w)))))
            frames_small.append(cv2.resize(frame, (tw, th), interpolation=cv2.INTER_AREA))
    finally:
        cap.release()

    if len(frames_small) < 2:
        return {"ok": False, "frame_count": len(frames_small), "warnings": ["FLF clip has fewer than 2 readable frames."]}

    tw, th = frames_small[0].shape[1], frames_small[0].shape[0]
    diffs: list[float] = []
    local_diffs: list[float] = []
    grid_rows, grid_cols = 8, 8
    bh = max(1, th // grid_rows)
    bw = max(1, tw // grid_cols)
    crop_h = bh * grid_rows
    crop_w = bw * grid_cols
    for i in range(1, len(frames_small)):
        delta = np.abs(frames_small[i].astype(np.float32) - frames_small[i - 1].astype(np.float32))
        diffs.append(float(delta.mean()))
        blocks = delta[:crop_h, :crop_w].reshape(grid_rows, bh, grid_cols, bw, -1).mean(axis=(1, 3, 4))
        local_diffs.append(float(blocks.max()))
    max_idx = int(np.argmax(diffs))
    max_jump = round(float(diffs[max_idx]), 2)
    max_jump_at = round((max_idx + 1) / fps, 2)
    local_max_idx = int(np.argmax(local_diffs))
    local_max_jump = round(float(local_diffs[local_max_idx]), 2)
    local_max_jump_at = round((local_max_idx + 1) / fps, 2)
    # Count a frame as dead-still only when both the whole frame AND every spatial block are calm,
    # so locked-tripod outdoor shots with static sky + localized build action are not over-flagged.
    still_share = round(
        sum(1 for d, ld in zip(diffs, local_diffs) if d < 0.5 and ld < 2.5) / max(1, len(diffs)),
        3,
    )

    def _frame_diff(target_path: str | Path | None, sample: np.ndarray) -> float | None:
        if not target_path:
            return None
        p = Path(target_path)
        if not p.is_file():
            return None
        ref = cv2.imread(str(p), cv2.IMREAD_COLOR)
        if ref is None:
            return None
        ref_small = cv2.resize(ref, (tw, th), interpolation=cv2.INTER_AREA)
        return round(float(np.abs(ref_small.astype(np.float32) - sample.astype(np.float32)).mean()), 2)

    start_match = _frame_diff(start_frame_path, frames_small[0])
    end_match = _frame_diff(end_frame_path, frames_small[-1])

    qa_warnings: list[str] = []
    if start_match is not None and start_match > 28.0:
        qa_warnings.append(f"opening frame drifted from target start frame (MAD {start_match:.1f} > 28)")
    if end_match is not None and end_match > 28.0:
        qa_warnings.append(f"closing frame drifted from target end frame (MAD {end_match:.1f} > 28)")
    if max_jump > 18.0:
        qa_warnings.append(f"sudden visual jump/pop-in detected at {max_jump_at:.2f} s (MAD {max_jump:.1f} > 18)")
    elif local_max_jump > 35.0:
        qa_warnings.append(
            f"localized snap/pop-in detected at {local_max_jump_at:.2f} s "
            f"(block MAD {local_max_jump:.1f} > 35; trim `out_s` or redo take)"
        )
    if still_share > 0.35:
        qa_warnings.append(
            f"{int(round(still_share * 100))}% of frames are nearly still; trim `in_s`/`out_s` or raise `speed` in `edit.visuals`"
        )

    return {
        "ok": len(qa_warnings) == 0,
        "frame_count": len(frames_small),
        "fps": round(fps, 2),
        "duration_s": round(len(frames_small) / fps, 3),
        **({"start_match": start_match} if start_match is not None else {}),
        **({"end_match": end_match} if end_match is not None else {}),
        "max_jump": max_jump,
        "max_jump_at": max_jump_at,
        "local_max_jump": local_max_jump,
        "local_max_jump_at": local_max_jump_at,
        "still_share": still_share,
        "warnings": qa_warnings,
    }
