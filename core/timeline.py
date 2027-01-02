"""Pure Level-0 Timeline Compiler & Manner Engine (`core/timeline.py`).

Compiles a deterministic `timeline.json` for one video output size from a checked plan,
manifest rows, board look/manner files, bundled shelf fonts, and optional account settings.

This module is strictly Level 0 and data-driven:
- Never opens sockets, starts child processes, or imports `lib`, `runners`, or `core.steps.*`.
- Never hardcodes any provider, model, style, format, sheet, size, layout, or font name.
- Encodes standard editing invariants:
  - Phone legibility floor (`>= 30 px` at 1080 short side, scaled proportionally).
  - Presenter framing holds (`>= 4.0 s` between `full` and `split` band; never circular/tiny).
  - Lower stage never sits empty under a `split` band for more than `1.0 s`.
  - Cover blur transitions (`0.8 s` rush, `2.0 s` settle).
  - Rising end-card sheet pushing the speaker out cleanly (zero black gap).
  - Sentence-case product/UI labels while preserving short uppercase codes/acronyms.
  - Aspect-ratio alignment audit against forked board lineage.
  - Bundled font shelf resolution (`core/fonts.py`) with zero machine fonts.
  - `grain` locked to `False` (no per-frame noise inflating output bitrate/size).
"""
from __future__ import annotations

import copy
import functools
import math
import re
from collections.abc import Callable
from pathlib import Path

import yaml

from adapters import audio as audio_adapter, face, footage, video_engine
from core import anchors, catalog, data, files, fonts, frames, joins, media, outputs, seam_gate, shape, talk
from core.answer import Refused, fault
from core.talk import remap_words_by_cuts
from core.workspace import Workspace

# --- Constants & Schema -------------------------------------------------------------------------

TIMELINE_VERSION = 1
TIMELINE_FILENAME = "timeline.json"

DEFAULT_FPS = 30
MIN_FONT_PX_AT_1080 = 30
MAX_EMPTY_STAGE_S = 1.0
DEFAULT_HOLD_SHAPE_S = 4.0
BLUR_RUSH_S = 0.8
BLUR_SETTLE_S = 2.0

EYE_BAND: tuple[float, float] = (0.28, 0.37)
DEFAULT_END_CARD_S = 4.0
DEFAULT_END_PUSH_S = 0.65
DEFAULT_END_FADE_S = 0.6
DEFAULT_NATIVE_GAIN_DB = 0.0
DEFAULT_NATIVE_CROSSFADE_S = 0.04
DEFAULT_NATIVE_DUCK_DB = -10.0
DEFAULT_NATIVE_HIGHPASS_HZ = 80.0
DEFAULT_AUTOMATION_ATTACK_S = 0.05
DEFAULT_AUTOMATION_RELEASE_S = 0.05

KIT_SFX_ALLOWED_POLICIES: frozenset[str] = frozenset({"kit_allowed", "minimal"})
KIT_SFX_FORBIDDEN_POLICIES: frozenset[str] = frozenset({"diegetic_only", "none"})
_KIT_SOUND_SUFFIX_RE = re.compile(r"-\d+$")

CUT_BY = 2   # goes up when the same plan gives another cut or place of a recording
CAPTION_GROUNDS: tuple[str, ...] = ("box", "outline", "none")
CAPTION_STRESSES: tuple[str, ...] = ("chip", "accent", "none", "joined-box")
CAPTION_MOTIONS: tuple[str, ...] = ("editorial", "kinetic", "calm")
GRADE_DEFAULTS: dict[str, float] = {
    "contrast": 1.0,
    "saturation": 1.0,
    "warmth": 0.0,
    "vignette": 20.0,
}
_GRADE_BOUNDS: dict[str, tuple[float, float]] = {
    "contrast": (0.5, 2.0),
    "saturation": (0.0, 2.0),
    "warmth": (-1.0, 1.0),
    "vignette": (0.0, 100.0),
}

HTML_DEVICES: frozenset[str] = frozenset({"screen", "card", "cards"})
ALLOWED_SHAPES: frozenset[str] = frozenset({"full", "split", "card"})
END_CARD_PLACEMENTS: tuple[str, ...] = catalog.END_CARD_PLACEMENTS
SPLIT_Y_MIN: float = catalog.SPLIT_Y_MIN
SPLIT_Y_MAX: float = catalog.SPLIT_Y_MAX
STAGE_PLACEMENTS: frozenset[str] = frozenset({"room", "stage", "lower"})
COVER_PLACEMENTS: frozenset[str] = frozenset({"full", "cover"})
TOP_PLACEMENTS: frozenset[str] = frozenset({"upper", "top", "top-center", "top-safe", "upper-safe"})   # as the engine draws them

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n", re.S)
_SENTENCE_END_RE = re.compile(r"[.!?…]$")
_CLAUSE_END_RE = re.compile(r"[,;:]$")
_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


# --- Internal colour, frontmatter & path helpers ------------------------------------------------


def _luminance(colour: str) -> float:
    """WCAG relative luminance in [0, 1] for a `#rrggbb` hex colour."""
    parts = [int(colour[i:i + 2], 16) / 255.0 for i in (1, 3, 5)]
    r, g, b = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _blend(a: str, b: str, t: float) -> str:
    return "#" + "".join(
        f"{round(int(a[i:i + 2], 16) * (1.0 - t) + int(b[i:i + 2], 16) * t):02x}"
        for i in (1, 3, 5)
    )


def _on_accent(accent: str, ink: str, paper: str) -> str:
    """Pick whichever of `ink` or `paper` yields stronger WCAG contrast on `accent`."""
    return max((ink, paper), key=lambda colour: _contrast(colour, accent))


def _hi_dark(accent: str, *, ground: str = "#111827", min_contrast: float = 5.5) -> str:
    """Keep `accent` unchanged when it already meets contrast against dark caption/ink grounds;
    otherwise brighten gently until it clears `min_contrast`."""
    hi = accent.lower()
    dark_ref = ground.lower() if _HEX_RE.fullmatch(str(ground or "").strip()) and _luminance(ground) < 0.2 else "#111827"
    outline_ref = "#0c0d10"
    for _ in range(24):
        if _contrast(hi, dark_ref) >= min_contrast and _contrast(hi, outline_ref) >= min_contrast:
            break
        hi = _blend(hi, "#ffffff", 0.12)
    return hi


def _read_frontmatter(ws: Workspace, path: Path) -> dict:
    """Parse YAML frontmatter from a markdown file inside `ws`, returning `{}` if absent/invalid."""
    if not path.is_file():
        return {}
    try:
        raw = ws.read_text(path)
    except (OSError, ValueError):
        return {}
    match = _FRONTMATTER_RE.match(raw)
    if not match:
        return {}
    try:
        parsed = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _safe_source(ws: Workspace, raw_path: str | None, *, run_id: str | None = None, field: str = "source") -> str | None:
    """Resolve a workspace-relative asset/raw path while blocking traversal and absolute paths."""
    if raw_path is None:
        return None
    if not isinstance(raw_path, str):
        raise Refused(
            fault("file", field, "media path must be a relative string inside the workspace", raw_path,
                  "Provide a safe workspace-relative path.")
        )
    cleaned = raw_path.strip()
    if not cleaned:
        return None
    if _SCHEME_RE.match(cleaned) or cleaned.startswith(("/", "\\")) or "\x00" in cleaned:
        raise Refused(
            fault("file", field, "media path stays confined inside the workspace (no absolute paths or URLs)",
                  cleaned, "Use a relative path inside the workspace run or board folder.")
        )
    if ws.account_id:
        acct_prefix = f"accounts/{ws.account_id}/"
        if cleaned.startswith(acct_prefix):
            cleaned = cleaned[len(acct_prefix):]
    parts = Path(cleaned).parts
    if not parts or ".." in parts:
        raise Refused(
            fault("file", field, "media path stays confined inside the workspace (no `..` traversal)",
                  cleaned, "Remove any `..` segments from the path.")
        )
    try:
        if run_id and not (cleaned.startswith("runs/") or cleaned.startswith("boards/")):
            run_candidate = ws.path("runs", run_id, cleaned)
            ws_candidate = ws.path(cleaned)
            resolved = run_candidate if run_candidate.is_file() or not ws_candidate.is_file() else ws_candidate
        else:
            resolved = ws.path(cleaned)
    except ValueError:
        raise Refused(
            fault("file", field, "media path stays confined inside the workspace", cleaned,
                  "Provide a valid path inside the workspace.")
        ) from None
    return ws.rel(resolved)


_ASPECT_RATIO_RE = re.compile(r"^\d+:\d+$")


def _extract_shape(segment: dict) -> str | None:
    """Extract normalized presenter framing shape name from a visual segment dict.

    Ignores aspect-ratio strings (e.g. `9:16`, `16:9`) on raw plan items so a clip's
    canvas aspect ratio is never mistaken for a presenter framing shape.
    """
    raw = segment.get("framing")
    if isinstance(raw, dict):
        raw = raw.get("shape") or raw.get("mode")
    if raw is None:
        cand = segment.get("shape")
        if cand is not None and not _ASPECT_RATIO_RE.fullmatch(str(cand).strip()):
            raw = cand
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text or _ASPECT_RATIO_RE.fullmatch(text):
        return None
    return text


def _clean_num(val: float) -> int | float:
    rounded = round(float(val), 4)
    return int(rounded) if rounded.is_integer() else rounded


def _normalize_shade_override(raw, field: str) -> dict | None:
    """Validate and normalize an optional `{colour|color, opacity}` scrim or shade override."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise Refused(
            fault("shape", field, f"`{field}` is an object with optional `colour` (#rrggbb) and `opacity` (0..1 or 0..100)",
                  raw, f"Write `{field}` as {{\"colour\": \"#f9f5f0\", \"opacity\": 0.3}}.")
        )
    allowed = ("colour", "color", "opacity")
    unknown = [k for k in raw if k not in allowed]
    if unknown:
        raise Refused(
            fault("shape", f"{field}.{unknown[0]}", f"`{field}` accepts only `colour` and `opacity`",
                  unknown[0], f"Remove `{unknown[0]}` from `{field}`.", allowed=list(allowed))
        )
    out: dict = {}
    raw_col = raw.get("colour") if raw.get("colour") is not None else raw.get("color")
    if raw_col is not None:
        if not isinstance(raw_col, str) or not _HEX_RE.fullmatch(raw_col.strip()):
            raise Refused(
                fault("shape", f"{field}.colour", f"`{field}.colour` is a 6-digit hex colour such as #f9f5f0",
                      raw_col, f"Provide `{field}.colour` as `#rrggbb`.")
            )
        out["colour"] = raw_col.strip().lower()
    if raw.get("opacity") is not None:
        op = raw["opacity"]
        if isinstance(op, bool) or not isinstance(op, (int, float)) or not math.isfinite(float(op)):
            raise Refused(
                fault("shape", f"{field}.opacity", f"`{field}.opacity` is a finite number in [0.0, 100.0]",
                      op, f"Set `{field}.opacity` to a number such as 0.30 (or 0 for no scrim).")
            )
        fop = float(op)
        if fop < 0.0 or fop > 100.0:
            raise Refused(
                fault("shape", f"{field}.opacity", f"`{field}.opacity` lies in [0.0, 100.0]",
                      fop, f"Set `{field}.opacity` between 0.0 and 1.0 (or 0 and 100).")
            )
        out["opacity"] = round(fop, 4)
    return out or None


def _framing(segment: dict, where: str) -> dict | str | None:
    """A segment's framing as the engine takes it: its shape name, or a structured framing dict
    carrying `scale` (legacy), `zoom` (relative multiplier >= 1.0 on top of cover fit),
    `offset_px` / `offset_x_px`, `focus` (`[x, y]`, the point of the picture that a crop keeps in sight, as shares
    of its width and height), or rounded footage `card` geometry (`rect: [x, y, w, h]`, `radius`)."""
    raw = segment.get("framing")
    rich_keys = {"scale", "zoom", "offset_px", "offset_x_px", "rect", "radius", "punch", "focus"}
    shape_name = _extract_shape(segment)
    if not isinstance(raw, dict) or (shape_name != "card" and not (rich_keys & raw.keys())):
        return shape_name

    out: dict = {**raw, "shape": shape_name}
    if raw.get("focus") is not None:
        point = raw["focus"]
        if not (isinstance(point, list) and len(point) == 2 and all(
                isinstance(v, (int, float)) and not isinstance(v, bool) and 0.0 <= float(v) <= 1.0 for v in point)):
            raise Refused(fault("shape", f"{where}.framing", "framing `focus` is a point `[x, y]` of the picture, each from 0 to 1", point,
                                f"Write `{where}.framing` as {{\"shape\": \"full\", \"focus\": [0.7, 0.35]}} for something on the right."))
        out["focus"] = [round(float(v), 4) for v in point]

    # Legacy `scale` (0 < scale <= 4.0) — 100% backward compatible
    has_scale = "scale" in raw and raw["scale"] is not None
    has_zoom = "zoom" in raw and raw["zoom"] is not None
    if has_scale:
        raw_s = raw["scale"]
        if isinstance(raw_s, bool):
            scale = 0.0
        else:
            try:
                scale = float(raw_s)
            except (TypeError, ValueError):
                scale = 0.0
        if not (math.isfinite(scale) and 0.0 < scale <= 4.0):
            raise Refused(fault("shape", f"{where}.framing", "framing `scale` is a number above 0 and up to 4 (1.35 is a "
                                "punch-in), and `offset_px` a number of pixels", raw,
                                f"Write `{where}.framing` as {{\"shape\": \"full\", \"scale\": 1.35, \"offset_px\": -120}}."))
        out["scale"] = scale
    elif not has_zoom and shape_name != "card" and "offset_px" in raw:
        out["scale"] = 1.0

    # Relative `zoom` (>= 1.0 and <= 4.0, applied ON TOP of automatic cover fit)
    if has_zoom:
        raw_z = raw["zoom"]
        if isinstance(raw_z, bool) or not isinstance(raw_z, (int, float)) or not math.isfinite(float(raw_z)):
            raise Refused(fault("shape", f"{where}.framing.zoom",
                                "framing `zoom` is a multiplier >= 1.0 and <= 4.0 applied on top of automatic cover fit",
                                raw_z, f"Set `{where}.framing.zoom` to a number in [1.0, 4.0] (for example 1.3)."))
        z_val = float(raw_z)
        if not (1.0 <= z_val <= 4.0):
            raise Refused(fault("shape", f"{where}.framing.zoom",
                                "framing `zoom` is a multiplier >= 1.0 and <= 4.0 applied on top of automatic cover fit",
                                z_val, f"Set `{where}.framing.zoom` to a number in [1.0, 4.0] (for example 1.3)."))
        out["zoom"] = round(z_val, 4)

    # Vertical/horizontal offsets in output pixels
    if "offset_px" in raw and raw["offset_px"] is not None:
        raw_off = raw["offset_px"]
        if isinstance(raw_off, bool) or not isinstance(raw_off, (int, float)) or not math.isfinite(float(raw_off)):
            raise Refused(fault("shape", f"{where}.framing.offset_px", "framing `offset_px` is a finite number of pixels",
                                raw_off, f"Set `{where}.framing.offset_px` to a finite pixel offset such as -120."))
        out["offset_px"] = float(raw_off)
    else:
        out["offset_px"] = 0.0

    if "offset_x_px" in raw and raw["offset_x_px"] is not None:
        raw_ox = raw["offset_x_px"]
        if isinstance(raw_ox, bool) or not isinstance(raw_ox, (int, float)) or not math.isfinite(float(raw_ox)):
            raise Refused(fault("shape", f"{where}.framing.offset_x_px", "framing `offset_x_px` is a finite number of pixels",
                                raw_ox, f"Set `{where}.framing.offset_x_px` to a finite pixel offset."))
        out["offset_x_px"] = float(raw_ox)

    # Rounded footage `card` geometry (`rect: [x, y, w, h]`, `radius`)
    if shape_name == "card" or "rect" in raw:
        raw_rect = raw.get("rect")
        if (
            not isinstance(raw_rect, (list, tuple))
            or len(raw_rect) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) for v in raw_rect)
        ):
            raise Refused(fault("shape", f"{where}.framing.rect",
                                "card framing requires `rect` as [x, y, width, height] with finite numbers",
                                raw_rect,
                                f"Write `{where}.framing` as {{\"shape\": \"card\", \"rect\": [54, 250, 972, 1215], \"radius\": 128}}."))
        rx, ry, rw, rh = (float(v) for v in raw_rect)
        if rx < 0.0 or ry < 0.0 or rw <= 0.0 or rh <= 0.0:
            raise Refused(fault("shape", f"{where}.framing.rect",
                                "card framing `rect` has x >= 0, y >= 0, width > 0, and height > 0",
                                raw_rect,
                                f"Give `{where}.framing.rect` non-negative origin and positive [w, h]."))
        out["rect"] = [_clean_num(rx), _clean_num(ry), _clean_num(rw), _clean_num(rh)]
        raw_rad = raw.get("radius", 0.0)
        if isinstance(raw_rad, bool) or not isinstance(raw_rad, (int, float)) or not math.isfinite(float(raw_rad)) or float(raw_rad) < 0.0:
            raise Refused(fault("shape", f"{where}.framing.radius",
                                "card framing `radius` is a non-negative corner radius in pixels",
                                raw_rad, f"Set `{where}.framing.radius` to a number >= 0 (for example 128)."))
        out["radius"] = _clean_num(float(raw_rad))

    return out


def _ratio_str(width: int, height: int) -> str:
    cut = math.gcd(width, height) or 1
    return f"{width // cut}:{height // cut}"


def _same_aspect(a: str, b: str) -> bool:
    try:
        return abs(frames.ratio(a) - frames.ratio(b)) < 0.005
    except (ValueError, ZeroDivisionError):
        return a.strip() == b.strip()


def min_font_px(width: int, height: int) -> int:
    """Minimum legible font size in px scaled proportionally from `MIN_FONT_PX_AT_1080`."""
    short = min(int(width), int(height))
    return max(1, math.ceil(MIN_FONT_PX_AT_1080 * short / 1080))


# --- 1. sentence_case_label ---------------------------------------------------------------------


def _is_alnum_code(token: str) -> bool:
    """True for mixed letter+digit uppercase codes like `ISO-9001`, `B2B`, `Q4`, `TL9`, `V2`."""
    letters = [c for c in token if c.isalpha()]
    digits = [c for c in token if c.isdigit()]
    return bool(letters) and bool(digits) and all(c.isupper() for c in letters)


def sentence_case_label(text: str) -> str:
    """Convert ALL-CAPS product/UI labels to sentence case while keeping short codes/acronyms.

    Short uppercase codes/acronyms with `<= 4` alphabetic letters (`ISO`, `API`, `USD`, `QR`,
    `AI`, `B2B`, `ISO-9001`) are preserved verbatim. Mixed-case or lowercase text is untouched.
    Inside longer ALL-CAPS labels, mixed letter+digit code tokens (e.g. `ISO-9001`, `B2B`) stay
    uppercase while ordinary shouting words become clean sentence case.
    """
    if not isinstance(text, str) or not text:
        return text
    letters = [c for c in text if c.isalpha()]
    if not letters or not all(c.isupper() for c in letters):
        return text
    if len(letters) <= 4:
        return text

    parts = re.split(r"(\s+)", text)
    out: list[str] = []
    capitalized_first = False
    for part in parts:
        if not part or part.isspace():
            out.append(part)
            continue
        if _is_alnum_code(part):
            out.append(part)
            if any(c.isalpha() for c in part):
                capitalized_first = True
            continue
        lowered = part.lower()
        if not capitalized_first:
            chars = list(lowered)
            for idx, ch in enumerate(chars):
                if ch.isalpha():
                    chars[idx] = ch.upper()
                    capitalized_first = True
                    break
            out.append("".join(chars))
        else:
            out.append(lowered)
    return "".join(out)


# --- 2. load_manner -----------------------------------------------------------------------------


def _neutral_manner() -> dict:
    """Sensible neutral defaults conforming strictly to `catalog.MANNER_SCHEMA`."""
    return {
        "version": catalog.MANNER_VERSION,
        "pacing": {
            "cuts_per_minute": 18,
            "shot_seconds_min": 1.8,
            "shot_seconds_max": 4.5,
            "pause_max_s": 0.25,
        },
        "captions": {
            "enabled": True,
            "words_per_block": 3,
            "style": "boxed-chip",
            "position": "lower-safe",
        },
        "transitions": {
            "default": "hard-cut",
            "cover_rush_s": BLUR_RUSH_S,
            "cover_settle_s": BLUR_SETTLE_S,
        },
        "sound": {
            "music_energy": "medium",
            "duck_db": -16,
            "master_lufs": -14,
            "sfx_policy": catalog.DEFAULT_SFX_POLICY,
        },
        "hooks": {
            "max_words": 10,
            "preferred_kinds": ["curiosity-gap", "bold-claim", "visual-proof"],
        },
    }


def load_manner(ws: Workspace, board_id: str) -> dict:
    """Read and validate `boards/<board_id>/manner.yaml`, or return neutral defaults."""
    path = catalog.manner_file(ws, board_id)
    if not path.is_file():
        return _neutral_manner()
    where = ws.rel(path)
    try:
        parsed = yaml.safe_load(ws.read_text(path))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise Refused(
            fault("shape", where, "manner.yaml is valid UTF-8 YAML", str(exc), f"Repair {where}.")
        ) from None
    return catalog.validate_manner(parsed, where)


# --- 3. load_graphics_look ----------------------------------------------------------------------


def load_graphics_look(ws: Workspace, board_id: str) -> dict:
    """Resolve board colours (`accent`, `ink`, `paper`, `on_accent`, `hi_dark`) and caption/panel tokens.

    Reads `boards/<board_id>/style/look.json` (via `frames.look`) and optional `graphics`
    frontmatter from `boards/<board_id>/style.md` without hardcoding any style or font name.
    """
    base_colours, warning = frames.look(ws, board_id)
    head = _read_frontmatter(ws, files.style_file(ws, board_id))
    gfx = head.get("graphics") if isinstance(head.get("graphics"), dict) else {}

    # If look.json was missing/unreadable, allow valid hex overrides from style.md graphics frontmatter
    if warning is not None:
        for key in ("accent", "ink", "paper"):
            candidate = gfx.get(key)
            if isinstance(candidate, str) and _HEX_RE.fullmatch(candidate):
                base_colours[key] = candidate.lower()

    accent = str(base_colours["accent"]).lower()
    ink = str(base_colours["ink"]).lower()
    paper = str(base_colours["paper"]).lower()

    kit_page = data.page(data.STILL)
    kit_display_font = kit_page["type"]["display"]

    raw_caps = gfx.get("captions") if isinstance(gfx.get("captions"), dict) else {}
    cap_scrim: dict | None = None
    if isinstance(raw_caps.get("scrim"), dict):
        try:
            cap_scrim = _normalize_shade_override(raw_caps["scrim"], "graphics.captions.scrim")
        except Refused:
            cap_scrim = None
    captions_tokens = {
        "words": int(raw_caps.get("words", 3)),
        "ground": str(raw_caps.get("ground", "box")),
        "stress": str(raw_caps.get("stress", "chip")),
        "font": str(raw_caps.get("font") or base_colours.get("font") or kit_display_font),
        "weight": int(raw_caps.get("weight", 760)),
        **({"motion": str(raw_caps["motion"])} if raw_caps.get("motion") else {}),
        **({"scrim": cap_scrim} if cap_scrim else {}),
    }
    raw_panel = gfx.get("panel") if isinstance(gfx.get("panel"), dict) else {}
    panel_tokens = {
        "corner": int(raw_panel.get("corner", 24)),
    }
    look_head = head.get("look") if isinstance(head.get("look"), dict) else {}
    raw_end_frame = gfx.get("end_frame") if gfx.get("end_frame") is not None else (look_head.get("end_frame") or head.get("end_frame"))
    end_frame_shade: dict | None = None
    end_frame_placement: str | None = None
    end_frame_logo_px: int | None = None
    if isinstance(raw_end_frame, dict):
        ef_mode = str(raw_end_frame.get("mode") or "").strip()
        end_frame = ef_mode if ef_mode in catalog.END_FRAME_MODES else catalog.DEFAULT_END_FRAME
        if isinstance(raw_end_frame.get("shade"), dict):
            try:
                end_frame_shade = _normalize_shade_override(raw_end_frame["shade"], "graphics.end_frame.shade")
            except Refused:
                end_frame_shade = None
        raw_pl = str(raw_end_frame.get("placement") or "").strip().lower()
        if raw_pl in END_CARD_PLACEMENTS:
            end_frame_placement = raw_pl
        raw_lp = raw_end_frame.get("logo_px")
        if isinstance(raw_lp, (int, float)) and not isinstance(raw_lp, bool) and 24 <= float(raw_lp) <= 480:
            end_frame_logo_px = int(round(float(raw_lp)))
    else:
        end_frame = str(raw_end_frame).strip() if isinstance(raw_end_frame, str) and str(raw_end_frame).strip() in catalog.END_FRAME_MODES else catalog.DEFAULT_END_FRAME
    if end_frame_shade is None and isinstance(gfx.get("end_frame_shade"), dict):
        try:
            end_frame_shade = _normalize_shade_override(gfx["end_frame_shade"], "graphics.end_frame_shade")
        except Refused:
            end_frame_shade = None

    raw_split_y = gfx.get("split_y") if gfx.get("split_y") is not None else head.get("split_y")
    gfx_split_y: float | None = None
    if isinstance(raw_split_y, (int, float)) and not isinstance(raw_split_y, bool):
        f_sy = float(raw_split_y)
        if math.isfinite(f_sy) and SPLIT_Y_MIN <= f_sy <= SPLIT_Y_MAX:
            gfx_split_y = round(f_sy, 4)

    raw_gl = gfx.get("ground_luma") if gfx.get("ground_luma") is not None else head.get("ground_luma")
    if raw_gl is None:
        style_yaml_p = ws.path("boards", board_id, "style.yaml")
        if style_yaml_p.is_file():
            try:
                sy_doc = yaml.safe_load(ws.read_text(style_yaml_p))
            except (OSError, ValueError, yaml.YAMLError):
                sy_doc = None
            if isinstance(sy_doc, dict) and isinstance(sy_doc.get("look"), dict):
                raw_gl = sy_doc["look"].get("ground_luma")
    ground_luma: float | None = None
    if isinstance(raw_gl, (int, float)) and not isinstance(raw_gl, bool):
        f_gl = float(raw_gl)
        if math.isfinite(f_gl) and 0.0 <= f_gl <= 255.0:
            ground_luma = round(f_gl, 2)

    raw_surface = str(gfx.get("surface") or head.get("surface") or "").strip().lower()
    if raw_surface not in ("light", "dark"):
        feel_low = str(gfx.get("feel") or "").lower()
        raw_surface = "light" if any(tok in feel_low for tok in ("light", "airy", "ivory", "daylight", "bright clinic")) and _luminance(paper) > 0.78 else "dark"

    raw_stress_col = raw_caps.get("stress_colour") or raw_caps.get("stress_color")
    pinned_stress = (
        str(raw_stress_col).strip().lower()
        if isinstance(raw_stress_col, str) and _HEX_RE.fullmatch(raw_stress_col.strip())
        else None
    )
    if pinned_stress:
        captions_tokens["stress_colour"] = pinned_stress

    return {
        "colours": {
            "accent": accent,
            "ink": ink,
            "paper": paper,
            "on_accent": _on_accent(accent, ink, paper),
            "hi_dark": pinned_stress or _hi_dark(accent, ground=ink),
        },
        "feel": str(gfx.get("feel") or ""),
        "surface": raw_surface,
        "end_frame": end_frame,
        **({"end_frame_shade": end_frame_shade} if end_frame_shade else {}),
        **({"end_frame_placement": end_frame_placement} if end_frame_placement else {}),
        **({"end_frame_logo_px": end_frame_logo_px} if end_frame_logo_px is not None else {}),
        **({"split_y": gfx_split_y} if gfx_split_y is not None else {}),
        **({"ground_luma": ground_luma} if ground_luma is not None else {}),
        **({"font": base_colours["font"]} if base_colours.get("font") else {}),
        "captions": captions_tokens,
        "panel": panel_tokens,
        "warning": warning,
    }


# --- 4. check_aspect_alignment ------------------------------------------------------------------


def check_aspect_alignment(
    ws: Workspace,
    board_id: str,
    plan: dict,
    *,
    packs_root: Path | None = None,
) -> list[str]:
    """Warn if a forked board's pack default aspect disagrees with the plan's sizes or item shapes.

    Never raises: returns `[]` when aligned or when the board has no forked pack / default aspect.
    """
    try:
        if not isinstance(plan, dict) or not isinstance(board_id, str) or not board_id:
            return []

        pack_slug: str | None = None
        expected_aspect: str | None = None
        channel_aspects: list[str] = []

        # 1. Inspect lineage.json
        lineage_path = catalog.lineage_file(ws, board_id)
        if lineage_path.is_file():
            try:
                lineage = ws.read_json(lineage_path)
            except (OSError, ValueError):
                lineage = None
            if isinstance(lineage, dict):
                derived = lineage.get("derived_from")
                if isinstance(derived, dict) and isinstance(derived.get("pack"), str):
                    pack_slug = derived["pack"]

        # 2. Fallback to style.md frontmatter
        style_head = _read_frontmatter(ws, files.style_file(ws, board_id))
        if not pack_slug:
            derived = style_head.get("derived_from")
            if isinstance(derived, dict) and isinstance(derived.get("pack"), str):
                pack_slug = derived["pack"]

        # 3. Resolve default aspect from catalog pack (or style.md frontmatter fallback)
        if pack_slug:
            try:
                pack = catalog.load_pack(pack_slug, packs_root=packs_root)
                expected_aspect = pack.get("defaults", {}).get("aspect")
                channel_aspects = [catalog.CHANNEL_ASPECTS[c] for c in pack.get("channels") or () if c in catalog.CHANNEL_ASPECTS]
            except (Refused, OSError, ValueError, KeyError, TypeError):
                expected_aspect = None

        # AI-native preset-composed static creatives declare their own social aspect (e.g. 4:5 / 1:1)
        # independently of a board's default video aspect.
        if plan.get("kind") == "static" and any(
            isinstance(it, dict) and (it.get("preset") or it.get("mode") in ("compose", "rerender"))
            for it in (plan.get("items") or ())
        ):
            return []

        if not expected_aspect:
            defaults = style_head.get("defaults") if isinstance(style_head.get("defaults"), dict) else {}
            raw_aspect = defaults.get("aspect") or style_head.get("aspect")
            if isinstance(raw_aspect, str) and catalog.ASPECT_RE.fullmatch(raw_aspect.strip()):
                expected_aspect = raw_aspect.strip()

        if not expected_aspect:
            return []
        # A pack that lists channels of both shapes is made for both, whichever is its default.
        fits = [expected_aspect, *channel_aspects]

        source_label = f"pack `{pack_slug}`" if pack_slug else f"board `{board_id}`"
        warnings: list[str] = []
        planned: list[str] = []     # the shapes of the plan's own sizes that suit the pack: an item is measured by them

        for size_name in plan.get("sizes") or ():
            if not isinstance(size_name, str):
                continue
            rec = frames.size(size_name)
            if not rec or not rec.get("shape"):
                continue
            got_shape = str(rec["shape"])
            if any(_same_aspect(fit, got_shape) for fit in fits):
                planned.append(got_shape)
            else:
                warnings.append(
                    f"Aspect mismatch: board `{board_id}` ({source_label}) defaults to `{expected_aspect}`, "
                    f"but plan size `{size_name}` is `{got_shape}`. Align `plan.sizes` to `{expected_aspect}` "
                    f"or fork/switch to a board whose style matches `{got_shape}`."
                )

        for item in plan.get("items") or ():
            if not isinstance(item, dict):
                continue
            got_shape = item.get("shape")
            if not isinstance(got_shape, str) or not catalog.ASPECT_RE.fullmatch(got_shape.strip()):
                continue
            wanted = planned or [expected_aspect]
            if not any(_same_aspect(shape, got_shape) for shape in wanted):
                item_id = item.get("id") or "item"
                warnings.append(
                    f"Aspect mismatch: board `{board_id}` ({source_label}) defaults to `{expected_aspect}`, "
                    f"but item `{item_id}` uses shape `{got_shape}`. Align the item shape to `{wanted[0]}` "
                    f"or use a board designed for `{got_shape}`."
                )

        return list(dict.fromkeys(warnings))
    except Exception:
        return []


# --- 5. chunk_captions --------------------------------------------------------------------------


def _build_emphasis_units(words: list[dict]) -> list[list[dict]]:
    """Group timed words into atomic units so marked emphasis phrases and explicit `group` / `block`
    spans stay together in one caption cue."""
    normalized: list[dict] = []
    in_star_span = False
    span_group = 0

    for raw in words:
        if not isinstance(raw, dict):
            continue
        token = str(raw.get("word") if raw.get("word") is not None else raw.get("text") or "").strip()
        if not token:
            continue
        start = max(0.0, float(raw.get("start", 0.0)))
        end = max(start, float(raw.get("end", start)))

        explicit_emph = bool(raw.get("emphasis") or raw.get("emph") or raw.get("stress"))
        phrase_group = raw.get("group") if raw.get("group") is not None else raw.get("block")
        explicit_group = raw.get("emphasis_group")

        # Handle inline *...* emphasis spans (including trailing punctuation like "today*.")
        star_count = token.count("*")
        if not in_star_span and star_count >= 2:
            span_group += 1
            clean = token.replace("*", "")
            is_emph = True
            emph_group_key = explicit_group if explicit_group is not None else f"star:{span_group}"
        elif not in_star_span and star_count == 1:
            span_group += 1
            in_star_span = True
            clean = token.replace("*", "")
            is_emph = True
            emph_group_key = explicit_group if explicit_group is not None else f"star:{span_group}"
        elif in_star_span:
            clean = token.replace("*", "")
            is_emph = True
            emph_group_key = explicit_group if explicit_group is not None else f"star:{span_group}"
            if star_count >= 1:
                in_star_span = False
        else:
            clean = token
            is_emph = explicit_emph
            emph_group_key = explicit_group

        if not clean:
            continue
        unit_group = (
            ("phrase", phrase_group)
            if phrase_group is not None
            else (("emph", emph_group_key) if emph_group_key is not None else None)
        )
        normalized.append({
            "word": clean,
            "start": start,
            "end": end,
            "emphasis": is_emph,
            "role": raw.get("role"),
            "cue_break": bool(raw.get("cue_break")),
            "_group": unit_group,
            "_phrase_group": phrase_group,
        })

    # Group consecutive tokens that share an explicit phrase/emphasis/star group, or consecutive boolean emphasis tokens
    units: list[list[dict]] = []
    for item in normalized:
        if units and not item["cue_break"]:
            prev = units[-1][-1]
            same_role = item.get("role") == prev.get("role")
            same_group = item["_group"] is not None and item["_group"] == prev["_group"]
            both_ungrouped_emph = item["_group"] is None and prev["_group"] is None and item["emphasis"] and prev["emphasis"]
            if same_role and (same_group or both_ungrouped_emph):
                units[-1].append(item)
                continue
        units.append([item])
    return units


_GLUE_WORDS = frozenset({
    # English articles, prepositions, short conjunctions & auxiliaries that bind tightly to the next word
    "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with", "from", "into", "onto",
    "and", "or", "but", "as", "is", "are", "was", "were", "be", "if", "so", "no", "my", "our", "your", "their", "its",
    # BHS prepositions, clitics & conjunctions
    "u", "na", "sa", "od", "do", "za", "po", "iz", "ka", "i", "da", "je", "su", "se", "ne", "ni",
})


def _is_glue_word(token: str) -> bool:
    raw = str(token or "").strip()
    if not raw or raw[-1] in ".!?,;:—–-":
        return False
    return raw.lower() in _GLUE_WORDS


def chunk_captions(
    words: list[dict],
    *,
    max_words: int = 3,
    max_chars: int = 24,
    min_dur_s: float = 0.35,
    cut_times: list[float] | None = None,
    cut_clear_s: float = 0.2,
) -> list[dict]:
    """Convert word-level timestamps into clean, phrase-aware, non-overlapping caption cues.

    Each returned cue has `{text, start, end, words}`. Respects `max_words` and `max_chars`
    while:
    - never splitting a marked emphasis phrase (`*...*` / consecutive `emphasis=True`) or explicit
      `group` / `block` phrase;
    - keeping unpunctuated articles/prepositions (`a`, `the`, `of`, `to`, `in`, ...) attached to
      their following noun/phrase rather than stranding them at the end of a cue;
    - allowing 3 short words when a 2-word fast-speech cue would otherwise flash < 0.30 s;
    - borrowing `min_dur_s` display time from the silent gap *before* a cue first rather than
      stretching past a cut, and clamping cue edges to `cut_clear_s` when `cut_times` are given.
    """
    if not words:
        return []
    limit_words = max(1, int(max_words))
    limit_chars = max(1, int(max_chars))
    floor_dur = max(0.0, float(min_dur_s))

    units = _build_emphasis_units(words)
    if not units:
        return []

    sorted_cuts = sorted(float(t) for t in (cut_times or ()) if float(t) > 0.0)
    clear_s = max(0.0, float(cut_clear_s))

    buckets: list[list[dict]] = []
    current: list[dict] = []

    for unit in units:
        if current:
            cur_pg = next((w["_phrase_group"] for w in reversed(current) if w.get("_phrase_group") is not None), None)
            unit_pg = unit[0].get("_phrase_group")
            different_phrase_group = cur_pg is not None and unit_pg is not None and cur_pg != unit_pg
            explicit_break = bool(unit[0].get("cue_break"))
            role_changed = current[-1].get("role") != unit[0].get("role")
            cut_between = bool(
                sorted_cuts
                and any(current[-1]["start"] + 0.02 < ct < unit[0]["end"] - 0.02 for ct in sorted_cuts)
            )
            hard_split = different_phrase_group or explicit_break or role_changed or cut_between
            gap = unit[0]["start"] - current[-1]["end"]
            candidate_words = len(current) + len(unit)
            candidate_text = " ".join(w["word"] for w in (*current, *unit))
            cur_span = current[-1]["end"] - current[0]["start"]
            # Allow 3 short words at fast speech when a 2-word cue would flash < 0.30 s and still fits max_chars.
            fast_short_allow = (
                limit_words == 2
                and len(current) == 2
                and len(unit) == 1
                and cur_span < 0.30
                and gap <= 0.18
                and len(candidate_text) <= limit_chars
                and not hard_split
                and not _CLAUSE_END_RE.search(current[-1]["word"])
                and not _SENTENCE_END_RE.search(current[-1]["word"])
            )
            if (
                hard_split
                or gap > 0.6
                or (candidate_words > limit_words and not fast_short_allow)
                or len(candidate_text) > limit_chars
            ):
                # Phrase-aware carryover: avoid leaving an unpunctuated article/preposition stranded
                # at the tail of a multi-word bucket when the next unit continues immediately.
                carry: list[dict] = []
                if (
                    not hard_split
                    and gap <= 0.40
                    and len(current) >= 2
                    and current[-1].get("_group") is None
                    and not current[-1].get("emphasis")
                    and _is_glue_word(current[-1]["word"])
                    and (len(unit) + 1) <= max(limit_words, 3)
                    and len(" ".join(w["word"] for w in (current[-1], *unit))) <= limit_chars
                ):
                    carry = [current.pop()]
                buckets.append(current)
                current = carry
        current.extend(unit)
        tail_word = current[-1]["word"]
        if _SENTENCE_END_RE.search(tail_word) or (len(current) >= 2 and _CLAUSE_END_RE.search(tail_word)):
            buckets.append(current)
            current = []

    if current:
        buckets.append(current)

    cues: list[dict] = []

    for idx_b, bucket in enumerate(buckets):
        raw_start = round(bucket[0]["start"], 3)
        raw_end = round(bucket[-1]["end"], 3)
        start = raw_start
        end = raw_end
        if end - start < floor_dur:
            need = floor_dur - (end - start)
            prev_end = cues[-1]["end"] if cues else 0.0
            # Borrow from silent gap before the cue first (never crossing a cut or prev cue).
            earliest = prev_end
            for ct in sorted_cuts:
                if ct <= raw_start:
                    earliest = max(earliest, ct + clear_s)
            avail_before = max(0.0, raw_start - earliest)
            borrow = min(need, avail_before)
            if borrow > 1e-4:
                start = round(raw_start - borrow, 3)
                need = max(0.0, floor_dur - (end - start))
            if need > 1e-4:
                end = round(raw_end + need, 3)

        # Clamp cue edges away from planned cuts by `cut_clear_s` when `cut_times` are provided.
        if sorted_cuts and clear_s > 0.0:
            next_cut = next((ct for ct in sorted_cuts if ct > raw_start + 1e-4), None)
            if next_cut is not None and raw_end <= next_cut + 0.02 and end > next_cut - clear_s:
                clamped_end = round(max(raw_start + 0.05, min(end, next_cut - clear_s)), 3)
                if clamped_end < end:
                    end = clamped_end
            prev_cut = max((ct for ct in sorted_cuts if ct <= raw_start + 0.02), default=None)
            if prev_cut is not None and start < prev_cut + clear_s and raw_end > prev_cut + clear_s + 0.05:
                start = round(min(raw_end - 0.05, prev_cut + clear_s), 3)

        cue_words = [
            {
                "word": w["word"],
                "start": round(w["start"], 3),
                "end": round(w["end"], 3),
                **({"emphasis": True} if w["emphasis"] else {}),
            }
            for w in bucket
        ]
        cue_role = next((w.get("role") for w in bucket if w.get("role")), None)
        cues.append({
            "text": " ".join(w["word"] for w in bucket),
            "start": start,
            "end": end,
            "words": cue_words,
            **({"role": cue_role} if cue_role else {}),
        })

    # Snap strictly non-overlapping intervals
    for i in range(len(cues) - 1):
        cur, nxt = cues[i], cues[i + 1]
        if nxt["start"] < cur["start"]:
            nxt["start"] = cur["start"]
        if cur["end"] > nxt["start"]:
            cur["end"] = round(nxt["start"], 3)
        if cur["end"] < cur["start"]:
            cur["end"] = cur["start"]
    if cues and cues[-1]["end"] < cues[-1]["start"]:
        cues[-1]["end"] = cues[-1]["start"]

    return cues


# --- 6. check_shape_holds -----------------------------------------------------------------------


def check_shape_holds(
    segments: list[dict],
    *,
    min_hold_s: float = DEFAULT_HOLD_SHAPE_S,
) -> list[dict]:
    """Audit presenter framing shape transitions (`full` vs `split` band).

    Flags any disallowed framing shape (e.g. circular, round, tiny, pip) and any shape hold
    shorter than `min_hold_s` when the framing changes shape.
    """
    violations: list[dict] = []
    runs: list[dict] = []

    for idx, seg in enumerate(segments or ()):
        if not isinstance(seg, dict):
            continue
        seg_id = str(seg.get("id") or f"seg-{idx + 1:02d}")
        start = float(seg.get("start", 0.0))
        end = float(seg["end"]) if "end" in seg else start + float(seg.get("duration_s", 0.0))
        if end < start:
            end = start

        shape_name = _extract_shape(seg)
        if shape_name is None or shape_name == "none":
            continue

        if shape_name not in ALLOWED_SHAPES:
            violations.append({
                "code": "disallowed_shape",
                "segment_id": seg_id,
                "shape": shape_name,
                "start": round(start, 3),
                "end": round(end, 3),
                "message": (
                    f"Disallowed presenter framing shape `{shape_name}` on `{seg_id}` "
                    f"({start:.2f}s-{end:.2f}s): only `full` and `split` band are allowed. "
                    "Declare the clip in `edit.visuals` with its `start`, `end`, and `framing: full`."
                ),
            })
            continue

        if runs and runs[-1]["shape"] == shape_name and start <= runs[-1]["end"] + 0.05:
            runs[-1]["end"] = max(runs[-1]["end"], end)
            runs[-1]["segment_ids"].append(seg_id)
        else:
            runs.append({
                "shape": shape_name,
                "start": start,
                "end": end,
                "segment_ids": [seg_id],
            })

    if len(runs) >= 2:
        for run in runs:
            dur = round(run["end"] - run["start"], 3)
            if dur + 1e-6 < min_hold_s:
                violations.append({
                    "code": "short_shape_hold",
                    "shape": run["shape"],
                    "start": round(run["start"], 3),
                    "end": round(run["end"], 3),
                    "duration_s": dur,
                    "min_hold_s": float(min_hold_s),
                    "segment_ids": list(run["segment_ids"]),
                    "message": (
                        f"Presenter framing shape `{run['shape']}` held for {dur:.2f}s "
                        f"({run['start']:.2f}s-{run['end']:.2f}s), under the {min_hold_s:.1f}s minimum."
                    ),
                })

    return violations


# --- 7. check_empty_stage -----------------------------------------------------------------------


def _merge_spans(spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    ordered = sorted((a, b) for a, b in spans if b > a)
    if not ordered:
        return []
    merged = [ordered[0]]
    for a, b in ordered[1:]:
        prev_a, prev_b = merged[-1]
        if a <= prev_b + 1e-6:
            merged[-1] = (prev_a, max(prev_b, b))
        else:
            merged.append((a, b))
    return merged


def _subtract_spans(
    targets: list[tuple[float, float]],
    covers: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    gaps: list[tuple[float, float]] = []
    for t_start, t_end in targets:
        cursor = t_start
        for c_start, c_end in covers:
            if c_end <= cursor:
                continue
            if c_start >= t_end:
                break
            if c_start > cursor:
                gaps.append((cursor, min(c_start, t_end)))
            cursor = max(cursor, c_end)
            if cursor >= t_end:
                break
        if cursor < t_end:
            gaps.append((cursor, t_end))
    return gaps


def check_empty_stage(
    segments: list[dict],
    beats: list[dict],
    *,
    max_empty_s: float = MAX_EMPTY_STAGE_S,
) -> list[dict]:
    """Find intervals where the speaker is in `split` band while no beat fills the lower stage > `max_empty_s`."""
    split_raw: list[tuple[float, float]] = []
    for seg in segments or ():
        if not isinstance(seg, dict):
            continue
        if _extract_shape(seg) != "split":
            continue
        start = float(seg.get("start", 0.0))
        end = float(seg["end"]) if "end" in seg else start + float(seg.get("duration_s", 0.0))
        if end > start:
            split_raw.append((start, end))

    split_spans = _merge_spans(split_raw)
    if not split_spans:
        return []

    stage_raw: list[tuple[float, float]] = []
    for beat in beats or ():
        if not isinstance(beat, dict):
            continue
        placement = str(beat.get("placement") or beat.get("region") or beat.get("zone") or "room").strip().lower()
        if placement not in STAGE_PLACEMENTS and placement not in COVER_PLACEMENTS:
            continue
        start = float(beat.get("start", 0.0))
        end = float(beat["end"]) if "end" in beat else start + float(beat.get("duration_s", 0.0))
        if end > start:
            stage_raw.append((start, end))

    filled_spans = _merge_spans(stage_raw)
    gaps = _subtract_spans(split_spans, filled_spans)

    out: list[dict] = []
    for g_start, g_end in gaps:
        dur = round(g_end - g_start, 3)
        if dur > max_empty_s + 1e-6:
            has_adjacent_beat = any(
                abs(f_end - g_start) <= 0.5 or abs(f_start - g_end) <= 0.5
                for f_start, f_end in filled_spans
            )
            suggestion = "echo" if (has_adjacent_beat and dur <= 3.0) else "setting"
            out.append({
                "start": round(g_start, 3),
                "end": round(g_end, 3),
                "duration_s": dur,
                "suggestion": suggestion,
                "message": (
                    f"Lower stage under split band sits empty for {dur:.2f}s "
                    f"({g_start:.2f}s-{g_end:.2f}s > {max_empty_s:.1f}s); fill with `{suggestion}` backdrop."
                ),
            })
    return out


def motion_blur_degrees(raw: object, field: str = "edit.motion_blur") -> float:
    """`edit.motion_blur` as the angle of the shutter: `true` is a film camera's 180 degrees, 0 is none."""
    if raw is None or raw is False:
        return 0.0
    if raw is True:
        return float(video_engine.BLUR_SHUTTER_DEG)
    if isinstance(raw, (int, float)) and 0 <= float(raw) <= 360:
        return float(raw)
    raise Refused(fault("shape", field, "Motion blur is on, off, or the angle of the shutter from 0 to 360 degrees.", raw,
                        f"Write `true` for {video_engine.BLUR_SHUTTER_DEG} degrees, `false`, or a number such as 90 for less blur."))


# --- 8. compile_timeline ------------------------------------------------------------------------


def _resolve_shelf_fonts(ws: Workspace, preferred_display: str | None, *, script_sample: str = "", own: str | None = None) -> dict[str, dict]:
    """Resolve `display` and `carry` font shelf records via `core/fonts.py` (never machine fonts), and `own`: the font that a
    Board sets for all that is read large, when it has every letter of the film."""
    kit_tokens = data.page(data.STILL)["type"]
    asked_by_role = {
        "display": preferred_display if (preferred_display and data.font(preferred_display)) else kit_tokens["display"],
        "carry": outputs.carry_font_for(script_sample) or kit_tokens["carry"],
    }
    if own and (record := data.font(own)) and not fonts.lacks(record, script_sample):
        asked_by_role["own"] = own
    resolved: dict[str, dict] = {}
    for role, font_name in asked_by_role.items():
        pick = fonts.choose(ws, font_name, download=False)
        rec = pick["set"]
        face_info = fonts.face(rec) if rec else None
        resolved[role] = {
            "asked": pick["asked"],
            "font": rec["font"] if rec else None,
            "family": rec["family"] if rec else None,
            "file": rec["file"] if rec else None,
            "sha256": rec["sha256"] if rec else None,
            "style": face_info["style"] if face_info else None,
            "weight": [face_info["low"], face_info["high"]] if face_info else None,
            "shelf_path": f"fonts/{rec['file']}" if rec else None,
            "available": pick["file"] is not None,
            "warning": pick["warning"],
        }
    return resolved


def _normalize_beat_items(raw_items) -> list:
    out: list = []
    for entry in raw_items or ():
        if isinstance(entry, str):
            out.append(sentence_case_label(entry))
        elif isinstance(entry, dict):
            cleaned = copy.deepcopy(entry)
            for key in ("label", "title", "headline", "text"):
                if isinstance(cleaned.get(key), str):
                    cleaned[key] = sentence_case_label(cleaned[key])
            out.append(cleaned)
        else:
            out.append(entry)
    return out


PRESENTER_FRAMINGS = ("full", "off")   # a span where the presenter fills the frame, or leaves it; elsewhere it stays in its card


def _presenter_framing(raw) -> list[dict]:
    """The spans of a timeline where the presenter leaves its card, in order: `full` fills the
    frame, `off` hides the card. Each span is `{start, end, presenter}` in the timeline's seconds."""
    spans = []
    for i, span in enumerate(raw if isinstance(raw, list) else [raw]):
        where = f"framing[{i}]"
        if not isinstance(span, dict) or span.get("presenter") not in PRESENTER_FRAMINGS:
            raise Refused(fault("shape", where, "a framing span sets `presenter` to one of: full, off", span,
                                f"Write `{where}` as {{\"start\": 0, \"end\": 6, \"presenter\": \"full\"}}.",
                                allowed=list(PRESENTER_FRAMINGS)))
        start, end = round(float(span.get("start", 0.0)), 3), round(float(span.get("end", 0.0)), 3)
        if end <= start or (spans and start < spans[-1]["end"]):
            raise Refused(fault("shape", where, "framing spans run forward and never overlap", [start, end],
                                f"Give `{where}` an `end` after its `start`, after the span before it."))
        spans.append({"start": start, "end": end, "presenter": span["presenter"]})
    return spans


def _with_scene(ws: Workspace, run_id: str | None, beat: dict) -> dict:
    """A beat that mounts a scene file: its file and media as workspace paths, each with its
    checksum, so that a changed scene is a changed timeline. The scene's root carries the beat's
    id, which the engine needs to time it."""
    if "scene" not in beat:
        return beat
    where = f"beats[{beat['id']}]"
    scene = _safe_source(ws, beat["scene"], run_id=run_id, field=f"{where}.scene")
    path = ws.path(scene)
    if not path.is_file():
        raise Refused(fault("file", f"{where}.scene", "a scene beat names an HTML scene file in the workspace", beat["scene"],
                            "Write the scene file first, or fix its path."))
    tag = r"""\bdata-composition-id\s*=\s*["']""" + re.escape(beat["id"]) + r"""["']"""
    markup = path.read_text(encoding="utf-8")
    if not re.search(tag, markup):
        raise Refused(fault("shape", f"{where}.scene", "a scene's root element carries the beat's id as its "
                            "`data-composition-id`, and its timeline is `window.__timelines[<that id>]`", beat["scene"],
                            f"Set `data-composition-id=\"{beat['id']}\"` on the scene's root and register its timeline under it."))
    if seam_gate.needs_external_timeline(markup):
        raise Refused(fault("shape", f"{where}.scene", "The offline Kit does not provide gsap.timeline.",
                            beat["scene"], "Use const tl = window.OpenClipsTimeline.timeline({paused:true}). "
                            f"Register window.__timelines[{beat['id']!r}] = tl. "
                            "Use opacity to switch text layers, or update text in a seekable onUpdate callback."))
    media = []
    for j, raw in enumerate(beat["media"]):
        if not isinstance(raw, str) or not raw.strip():
            raise Refused(fault("file", f"{where}.media[{j}]", "Expected a local media path.", raw,
                                "List Account-relative paths as nonempty strings."))
        found = _safe_source(ws, raw, run_id=run_id, field=f"{where}.media[{j}]")
        if not ws.path(found).is_file():
            raise Refused(fault("file", f"{where}.media[{j}]", "a scene's media file is in the workspace", raw, "Fix the path."))
        media.append({"file": found, "sha256": files.sha256(ws.path(found))})
    return {**beat, "scene": scene, "scene_sha256": files.sha256(path), "media": media}


def _compile_widget_beat(
    raw: dict,
    beat_idx: int,
    *,
    beat_start: float,
    beat_end: float,
    resolved_anchors: dict | None = None,
) -> tuple[str, dict]:
    """Validate a declarative `kit/video/widgets/<slug>` beat and resolve any anchored item timings."""
    slug = str(raw["widget"]).strip()
    known = data.video_widgets()
    meta = data.video_widget(slug)
    if meta is None:
        raise Refused(fault(
            "reference", f"edit.beats[{beat_idx}].widget",
            "`widget` names a video widget shipped in `kit/video/widgets/`",
            slug,
            f"Use one of: {', '.join(known)}." if known else "No video widgets are installed in `kit/video/widgets/`.",
            allowed=known,
        ))
    raw_vars = raw.get("widget_vars") if raw.get("widget_vars") is not None else (raw.get("vars") or {})
    if not isinstance(raw_vars, dict):
        raise Refused(fault(
            "shape", f"edit.beats[{beat_idx}].widget_vars",
            "`widget_vars` must be an object",
            type(raw_vars).__name__,
            "Pass widget parameters as a JSON object.",
        ))
    schema_vars = meta.get("vars") if isinstance(meta.get("vars"), dict) else {}
    unknown_keys = sorted(set(raw_vars.keys()) - set(schema_vars.keys()))
    if unknown_keys:
        raise Refused(fault(
            "shape", f"edit.beats[{beat_idx}].widget_vars.{unknown_keys[0]}",
            f"widget `{slug}` takes only its declared vars",
            unknown_keys[0],
            f"Remove `{unknown_keys[0]}`. Allowed vars: {', '.join(sorted(schema_vars.keys()))}.",
            allowed=sorted(schema_vars.keys()),
        ))
    resolved: dict = {}
    for key, spec_v in schema_vars.items():
        if not isinstance(spec_v, dict):
            continue
        if key not in raw_vars or raw_vars[key] is None:
            if spec_v.get("required"):
                raise Refused(fault(
                    "shape", f"edit.beats[{beat_idx}].widget_vars.{key}",
                    f"widget `{slug}` requires `{key}`",
                    None,
                    f"Supply `widget_vars.{key}` ({spec_v.get('description') or spec_v.get('type', 'value')}).",
                ))
            if "default" in spec_v:
                resolved[key] = copy.deepcopy(spec_v["default"])
            continue
        val = copy.deepcopy(raw_vars[key])
        # Timed text lists accept concise strings and explicit cue objects.
        # Validate the declared item schema before resolving any anchors.
        if spec_v.get("type") == "array" and isinstance(spec_v.get("items"), dict):
            if isinstance(val, list) and "text" in spec_v["items"].get("properties", {}):
                val = [{"text": row} if isinstance(row, str) else row for row in val]
            if errors := shape.faults(val, spec_v, field=f"edit.beats[{beat_idx}].widget_vars.{key}",
                                      what="widget list"):
                raise Refused(*errors)
        if isinstance(spec_v.get("enum"), list) and val not in spec_v["enum"]:
            raise Refused(fault(
                "shape", f"edit.beats[{beat_idx}].widget_vars.{key}",
                f"`widget_vars.{key}` must be one of: {', '.join(str(x) for x in spec_v['enum'])}",
                val,
                f"Set `widget_vars.{key}` to one of: {', '.join(str(x) for x in spec_v['enum'])}.",
                allowed=list(spec_v["enum"]),
            ))
        if isinstance(val, list):
            resolved_list: list = []
            times = [row.get("at") for row in val if isinstance(row, dict)
                     and isinstance(row.get("at"), (float, int)) and not isinstance(row.get("at"), bool)]
            # A sequence explicitly starting at zero inside a later beat is
            # local to that beat. Never clamp several offsets to the same start.
            local_times = seam_gate.counts_from_its_beat(times, beat_start, beat_end)
            for jdx, entry in enumerate(val):
                if not isinstance(entry, dict):
                    resolved_list.append(entry)
                    continue
                item_out = dict(entry)
                if local_times and isinstance(item_out.get("at"), (int, float)):
                    item_out["at"] = round(beat_start + item_out["at"], 3)
                if item_out.get("at_moment"):
                    inst_t, inst_ref = anchors.resolve_instant(item_out, resolved_anchors)
                    if inst_ref and inst_ref.startswith("missing_"):
                        _, miss = inst_ref.split(":", 1)
                        raise Refused(fault(
                            "reference", f"edit.beats[{beat_idx}].widget_vars.{key}[{jdx}].at_moment",
                            f"widget item references undeclared semantic moment `{miss}`",
                            miss,
                            f"Declare `@{{{miss}!}}` in `edit.script` or pass an explicit `at` second.",
                        ))
                    if inst_t is not None:
                        item_out["at"] = round(max(beat_start, min(beat_end, inst_t)), 3)
                elif item_out.get("during_selection"):
                    ws_t, we_t, w_ref = anchors.resolve_window(item_out, resolved_anchors, default_duration_s=1.0)
                    if w_ref and w_ref.startswith("missing_"):
                        _, miss = w_ref.split(":", 1)
                        raise Refused(fault(
                            "reference", f"edit.beats[{beat_idx}].widget_vars.{key}[{jdx}].during_selection",
                            f"widget item references undeclared semantic selection `{miss}`",
                            miss,
                            f"Declare `@{{{miss}}}...@{{/{miss}}}` in `edit.script` or pass explicit `at`.",
                        ))
                    if ws_t is not None:
                        item_out["at"] = round(max(beat_start, min(beat_end, ws_t)), 3)
                        item_out["start"] = item_out["at"]
                        if we_t is not None:
                            item_out["end"] = round(max(item_out["at"], min(beat_end, we_t)), 3)
                resolved_list.append(item_out)
            resolved[key] = resolved_list
        else:
            resolved[key] = val
    return slug, resolved


def _screens(raw: object, field: str, lasts: float) -> list[dict]:
    """The screens of a scene that never cuts (`beats[].screens`): their names, the seconds of the scene from which to which each
    one is at rest, and what it `shows`, by the `id` of an element, with the box in which the scene draws it when no element stands there."""
    if not isinstance(raw, list) or not raw:
        raise Refused(fault("shape", field, "`screens` is a list, one entry for each screen that a viewer sees after another one", raw, "Write `[{\"id\": \"price\", \"rests\": [4.1, 5.2], \"shows\": [\"price-line\"]}]`."))
    out, since = [], 0.0
    for n, one in enumerate(raw):
        where, one = f"{field}[{n}]", one if isinstance(one, dict) else {}
        rests, shows = one.get("rests"), one.get("shows") or {}
        if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", str(one.get("id") or "")) or any(one["id"] == other["id"] for other in out):
            raise Refused(fault("shape", f"{where}.id", "each screen has a short name of its own", one.get("id"), "Use letters, digits and dashes, such as `price`."))
        if not (isinstance(rests, list) and len(rests) == 2 and all(isinstance(s, (int, float)) and not isinstance(s, bool) for s in rests) and since <= rests[0] < rests[1]):
            raise Refused(fault("shape", f"{where}.rests", "`rests` is the second at which the screen comes to rest and the one at which it moves on, after those of the screen before", rests,
                                "Count from the start of the scene, and name only the time in which nothing moves on its way."))
        shows = shows if isinstance(shows, dict) else {name: None for name in shows} if isinstance(shows, list) else None
        if shows is None or not all(isinstance(name, str) and (box is None or isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in box)) for name, box in shows.items()):
            raise Refused(fault("shape", f"{where}.shows", "`shows` lists the `id` of each element whose words or picture stand on the screen, or gives each its box", one.get("shows"),
                                "Write `[\"price-line\"]`, or `{\"price-line\": [84, 610, 900, 120]}` for words that the scene draws itself: left, top, width and height in pixels of the film."))
        since = min(lasts, round(float(rests[1]), 3))
        out.append({"id": str(one["id"]), "rests": [round(float(rests[0]), 3), since], "shows": shows})
        if out[-1]["rests"][0] >= since:
            raise Refused(fault("shape", f"{where}.rests", f"the screen rests while its beat is on, which lasts {lasts:g} s", rests, "Take it out, or let the beat last longer."))
    return out


def _compile_beats(plan: dict, *, resolved_anchors: dict | None = None) -> list[dict]:
    raw_beats = plan.get("beats") or ()
    compiled: list[dict] = []
    for idx, raw in enumerate(raw_beats, 1):
        if not isinstance(raw, dict):
            continue
        # Older guides called the Account-relative scene path `html`. Do not
        # silently turn that scene into an empty text beat. Inline HTML is not a file.
        alias = raw.get("html")
        scene = raw.get("scene")
        if isinstance(alias, str) and alias.strip().lower().endswith(".html"):
            if scene and scene != alias:
                raise Refused(fault("shape", f"edit.beats[{idx - 1}].scene", "Conflicting scene paths.", alias,
                                    "Keep one Account-relative HTML filename in `scene`."))
            scene = alias
        beat_id = str(raw.get("id") or f"beat-{idx:02d}")
        if scene:
            if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", beat_id):
                raise Refused(fault("shape", f"edit.beats[{idx - 1}].id", "Use a simple scene id.", beat_id,
                                    "Use a short name such as demo-1 matching data-composition-id."))
            if raw.get("widget") or ("media" in raw and not isinstance(raw["media"], list)):
                raise Refused(fault("shape", f"edit.beats[{idx - 1}]", "Use one scene with a list of media.", None,
                                    "Put any widget in a separate beat and list the scene's local files in media."))
        device = str(raw.get("device") or ("scene" if scene else "text")).strip().lower()
        placement = str(raw.get("placement") or raw.get("region") or raw.get("zone") or "room").strip().lower()
        anc_s, anc_e, anc_ref = anchors.resolve_window(
            raw, resolved_anchors, default_duration_s=float(raw.get("duration_s", 2.0)),
        )
        if anc_ref and anc_ref.startswith("missing_"):
            kind_lbl, miss_name = anc_ref.split(":", 1)
            raise Refused(fault(
                "reference", f"edit.beats[{idx - 1}]",
                f"beat `{beat_id}` references undeclared semantic anchor `{miss_name}` ({kind_lbl})",
                miss_name,
                f"Declare `{miss_name}` in `edit.script` or use explicit `start`/`end` seconds.",
            ))
        if anc_s is not None and anc_e is not None:
            start, end = anc_s, anc_e
        else:
            # Accept at and start_s from editing clients. Explicit start
            # remains canonical. A duration-only widget sequence plays in order.
            implicit = compiled[-1]["end"] if (
                compiled and raw.get("widget") and "duration_s" in raw and "end" not in raw
                and "end_s" not in raw and compiled[-1].get("widget")
            ) else 0.0
            start = round(max(0.0, float(raw.get("start", raw.get("at", raw.get("start_s", implicit))))), 3)
            if "end" in raw or "end_s" in raw:
                end = round(max(start, float(raw.get("end", raw.get("end_s")))), 3)
            else:
                end = round(start + max(0.1, float(raw.get("duration_s", 2.0))), 3)
        widget_slug: str | None = None
        widget_vars: dict | None = None
        if raw.get("widget"):
            widget_slug, widget_vars = _compile_widget_beat(
                raw, idx - 1, beat_start=start, beat_end=end, resolved_anchors=resolved_anchors,
            )
        headline = sentence_case_label(str(raw.get("headline") or ""))
        body = sentence_case_label(str(raw.get("body") or ""))
        items = _normalize_beat_items(raw.get("items"))
        beat_needs_html = bool(raw.get("needs_html")) or (device in HTML_DEVICES) or bool(scene) or bool(widget_slug)
        fill_mode = str(raw.get("fill_mode") or "").strip().lower()
        compiled.append({
            "id": beat_id,
            "device": device,
            "placement": placement,
            "start": start,
            "end": end,
            **({"anchor": anc_ref} if anc_ref else {}),
            **({"widget": widget_slug, "widget_vars": widget_vars} if widget_slug else {}),
            "headline": headline,
            "body": body,
            "items": items,
            "needs_html": beat_needs_html,
            "fill_mode": fill_mode,
            **({"scene": scene, "media": list(raw.get("media") or ())} if scene else {}),
            **({"screens": _screens(raw["screens"], f"edit.beats[{idx - 1}].screens", end - start)} if scene and raw.get("screens") else {}),
            **({"svg": str(raw["svg"])} if isinstance(raw.get("svg"), str) and raw["svg"].strip() else {}),
            **({"kicker": sentence_case_label(str(raw["kicker"]))} if raw.get("kicker") else {}),
            **({"value": str(raw["value"])} if raw.get("value") is not None else {}),
            **({"label": sentence_case_label(str(raw["label"]))} if raw.get("label") else {}),
            **({"num": str(raw["num"])} if raw.get("num") is not None else {}),
            **({"font": str(raw["font"])} if raw.get("font") else {}),
            **({"size_px": int(raw["size_px"])} if isinstance(raw.get("size_px"), (int, float)) else {}),
            **({"x": float(raw["x"])} if isinstance(raw.get("x"), (int, float)) else {}),
            **({"y": float(raw["y"])} if isinstance(raw.get("y"), (int, float)) else {}),
            **({"z_layer": str(raw["z_layer"]).strip().lower()} if raw.get("z_layer") else {}),
        })

    names = [name for beat in compiled for name in (beat["id"], *(one["id"] for one in beat.get("screens") or ()))]
    if (twice := next((one["id"] for beat in compiled for one in beat.get("screens") or () if names.count(one["id"]) > 1 or one["id"] == "end_card"), None)):
        raise Refused(fault("shape", "edit.beats", f"the screen `{twice}` has the name of another scene, and `edit.longer` names one of them", twice, "Give each screen a name of its own in the film."))
    compiled.sort(key=lambda b: (b["start"], b["end"], b["id"]))

    # Auto-synthesize a Frame-0 opening hook beat when `brief.frame0_text` is provided and no opening
    # beat exists yet (unless `auto_hook: false`), so short edits with a declared brief hook never render blank.
    if plan.get("auto_hook") is not False and not any(b["start"] <= 0.5 for b in compiled):
        brief = plan.get("brief") if isinstance(plan.get("brief"), dict) else {}
        frame0 = str(brief.get("frame0_text") or "").strip()
        if frame0:
            compiled.insert(0, {
                "id": "frame0-hook",
                "device": "hook",
                "placement": "top",
                "start": 0.0,
                "end": 2.5,
                "headline": sentence_case_label(frame0),
                "body": "",
                "items": [],
                "needs_html": False,
                "fill_mode": "overlay",
                "auto_generated": True,
            })

    # Assign default fill_mode cleanly once beats are ordered
    stage_indices = [i for i, b in enumerate(compiled) if b["placement"] in STAGE_PLACEMENTS]
    for pos, idx in enumerate(stage_indices):
        if compiled[idx]["fill_mode"]:
            continue
        if pos + 1 < len(stage_indices):
            nxt = compiled[stage_indices[pos + 1]]
            gap = nxt["start"] - compiled[idx]["end"]
            compiled[idx]["fill_mode"] = "scroll" if gap <= MAX_EMPTY_STAGE_S else "echo"
        else:
            compiled[idx]["fill_mode"] = "stage"

    for beat in compiled:
        if not beat["fill_mode"]:
            beat["fill_mode"] = "cover" if beat["placement"] in COVER_PLACEMENTS else "overlay"

    return compiled


def _compile_visual_audio(seg: dict, where: str) -> dict:
    """Validate and compile optional per-visual audio controls (`audio_gain_db`, `audio_mute`, `audio_pre_s`, `audio_post_s`)."""
    present = {k: seg[k] for k in files.VISUAL_AUDIO_PROPERTIES if k in seg and seg[k] is not None}
    if not present:
        return {}
    if (errors := shape.faults(present, {"type": "object", "properties": files.VISUAL_AUDIO_PROPERTIES}, field=where, what=where)):
        raise Refused(*errors)
    out: dict = {}
    if "audio_gain_db" in present:
        out["audio_gain_db"] = round(float(present["audio_gain_db"]), 3)
    if "audio_mute" in present:
        out["audio_mute"] = bool(present["audio_mute"])
    if "audio_pre_s" in present:
        out["audio_pre_s"] = round(float(present["audio_pre_s"]), 3)
    if "audio_post_s" in present:
        out["audio_post_s"] = round(float(present["audio_post_s"]), 3)
    return out


def visual_item(seg: dict, index: int, ids: set[str]) -> str | None:
    """Resolve the manifest binding for a visual in both planning and assembly."""
    source = seg.get("source")
    if source is not None:
        # A source can be a plan item id (like trims), or an explicit file that wins over item/id.
        return source if isinstance(source, str) and source in ids else None
    key = str(seg.get("id") or f"vis-{index:02d}")
    return key if key in ids else str(seg.get("item") or "").strip() or None


def _compile_visuals(
    ws: Workspace,
    run_id: str,
    plan: dict,
    manifest_rows: dict[str, dict],
    manner: dict,
    beats: list[dict],
    *,
    is_vertical: bool,
    presenter_mode: str,
    resolved_anchors: dict | None = None,
    speaking: set[str] | None = None,
    waits: bool = False,
) -> list[dict]:
    """The visuals on the film's clock. `speaking` holds the files whose words the marks are on, in a film with several
    spoken parts: there a picture that hangs on a word lies over the talk, and the clip after it does not wait for it.
    With `waits`, a visual whose mark has no second yet is left out."""
    pacing = manner["pacing"]
    default_still_s = round((float(pacing["shot_seconds_min"]) + float(pacing["shot_seconds_max"])) / 2.0, 3)
    default_transition = str(manner["transitions"]["default"])
    rush_s = float(manner["transitions"].get("cover_rush_s", BLUR_RUSH_S))
    settle_s = float(manner["transitions"].get("cover_settle_s", BLUR_SETTLE_S))

    cover_spans = [(b["start"], b["end"]) for b in beats if b["placement"] in COVER_PLACEMENTS]
    stage_spans = [(b["start"], b["end"]) for b in beats if b["placement"] in STAGE_PLACEMENTS]
    has_presenter = presenter_mode in ("real_person", "virtual_figure")

    raw_visuals = plan.get("visuals")
    entries: list[dict] = []

    if isinstance(raw_visuals, list) and raw_visuals:
        plan_media_ids = {
            str(it.get("id")) for it in (plan.get("items") or ())
            if isinstance(it, dict) and it.get("job") in ("video", "image", "presenter") and it.get("id")
        }
        known_ids = plan_media_ids | manifest_rows.keys()
        cursor = 0.0
        for idx, seg in enumerate(raw_visuals, 1):
            if not isinstance(seg, dict):
                continue
            seg_id = str(seg.get("id") or f"vis-{idx:02d}")
            item_ref = str(seg.get("item") or "").strip()
            bound = visual_item(seg, idx, known_ids)
            row = manifest_rows.get(bound, {}) if bound else {}
            raw_src = row.get("file") if bound else seg.get("source")
            source = _safe_source(ws, raw_src, run_id=run_id, field=f"visuals[{idx - 1}].source")
            explicit_uncollected = (
                bool(item_ref)
                or ("source" in seg)
                or (seg_id in plan_media_ids)
            )
            if source is None and explicit_uncollected:
                named = item_ref or seg_id
                raise Refused(fault(
                    "missing",
                    f"edit.visuals[{idx - 1}].source",
                    "each visual segment resolves to a generated or workspace media file",
                    None,
                    f"Segment `{seg_id}` (item `{named}`) has no source file in the run manifest yet. "
                    "Call `generate` (and `job` `action: wait`) to collect finished takes into the manifest, "
                    "or set an explicit workspace path in `source`.",
                ))
            inferred = "image" if source and Path(source).suffix.lower() in video_engine.STILL_EXTS else "video"
            kind = str(seg.get("kind") or row.get("job") or inferred)
            in_s = round(max(0.0, float(seg["in_s"])), 3) if seg.get("in_s") else 0.0
            out_s = round(max(in_s + 0.05, float(seg["out_s"])), 3) if isinstance(seg.get("out_s"), (int, float)) and not isinstance(seg.get("out_s"), bool) else None
            raw_speed = seg.get("speed")
            speed = round(max(0.25, min(4.0, float(raw_speed))), 4) if isinstance(raw_speed, (int, float)) and not isinstance(raw_speed, bool) else 1.0
            raw_hold = seg.get("hold_s")
            hold_s = round(max(0.0, min(10.0, float(raw_hold))), 3) if isinstance(raw_hold, (int, float)) and not isinstance(raw_hold, bool) else 0.0
            drop_last_frame = bool(seg.get("drop_last_frame", False))
            raw_sharp = seg.get("sharpen")
            sharpen = raw_sharp if isinstance(raw_sharp, bool) else (round(max(0.0, min(1.5, float(raw_sharp))), 3) if isinstance(raw_sharp, (int, float)) else False)
            src_len = float(row.get("seconds") or default_still_s)
            eff_out = out_s if out_s is not None else src_len
            if drop_last_frame:
                src_fps = float((row.get("flf_qa") or {}).get("fps") or row.get("fps") or 30.0)
                if src_fps <= 0.0:
                    src_fps = 30.0
                eff_out = max(in_s + 0.05, eff_out - (1.0 / src_fps))
            computed_dur = round(max(0.1, max(0.05, eff_out - in_s) / speed + hold_s), 3)
            anc_s, anc_e, anc_ref = anchors.resolve_window(
                seg, resolved_anchors, default_duration_s=float(seg.get("duration_s", seg.get("seconds", computed_dur))),
            )
            if anc_ref and anc_ref.startswith("missing_"):
                if waits:
                    continue
                kind_lbl, miss_name = anc_ref.split(":", 1)
                raise Refused(fault(
                    "reference", f"edit.visuals[{idx - 1}]",
                    f"visual `{seg_id}` references undeclared semantic anchor `{miss_name}` ({kind_lbl})",
                    miss_name,
                    f"Declare `{miss_name}` in `edit.script` or set explicit `start`/`end` seconds.",
                ))
            if anc_s is not None and anc_e is not None:
                start, end = anc_s, anc_e
            else:
                start = round(float(seg["start"]), 3) if "start" in seg else round(cursor, 3)
                if "end" in seg:
                    end = round(max(start, float(seg["end"])), 3)
                elif "duration_s" in seg or "seconds" in seg:
                    dur_val = seg.get("duration_s", seg.get("seconds"))
                    end = round(start + max(0.1, float(dur_val)), 3)
                else:
                    end = round(start + computed_dur, 3)
            if speaking is None or not anc_ref or source in speaking:
                cursor = max(cursor, end)
            framing = _framing(seg, f"visuals[{idx - 1}]")
            camera = str(seg.get("camera") or ("slow_drift" if kind == "image" else "static"))
            matte = _safe_source(ws, seg.get("matte"), run_id=run_id, field=f"visuals[{idx - 1}].matte")
            entries.append({
                "id": seg_id,
                "source": source,
                "kind": kind,
                "start": start,
                "end": end,
                "duration_s": round(end - start, 3),
                **({"anchor": anc_ref} if anc_ref else {}),
                "framing": framing,
                "camera": camera,
                "transition_in": seg.get("transition_in"),
                "transition_out": seg.get("transition_out"),
                **({"in_s": in_s} if in_s > 0.0 else {}),   # where in its file the segment starts
                **({"out_s": out_s} if out_s is not None else {}),
                **({"speed": speed} if abs(speed - 1.0) > 1e-4 else {}),
                **({"hold_s": hold_s} if hold_s > 0.0 else {}),
                **({"drop_last_frame": True} if drop_last_frame else {}),
                **({"sharpen": sharpen} if sharpen else {}),
                **({"matte": matte} if matte else {}),
                **_compile_visual_audio(seg, f"visuals[{idx - 1}]"),
            })
    else:
        items = plan.get("items") or ()
        # Skip image items that only serve as video keyframes (`frame`/`end_frame`) or intermediate
        # chained-edit/crop/paste sources feeding other items, and skip media already mounted in scene beats.
        keyframe_or_chain_ids: set[str] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("job") == "video":
                for k in ("frame", "end_frame"):
                    if isinstance(item.get(k), str):
                        keyframe_or_chain_ids.add(item[k])
            elif item.get("job") == "image":
                if isinstance(item.get("source_image"), str):
                    keyframe_or_chain_ids.add(item["source_image"])
                if isinstance(item.get("paste"), dict):
                    for k in ("wide", "close", "from_crop"):
                        if isinstance(item["paste"].get(k), str):
                            keyframe_or_chain_ids.add(item["paste"][k])
        beat_media_refs: set[str] = set()
        for b in beats or ():
            if not isinstance(b, dict):
                continue
            for m in b.get("media") or ():
                if isinstance(m, dict) and isinstance(m.get("file"), str):
                    beat_media_refs.add(m["file"])
                    beat_media_refs.add(Path(m["file"]).name)
                elif isinstance(m, str) and m.strip():
                    beat_media_refs.add(m.strip())
                    beat_media_refs.add(Path(m.strip()).name)

        def _used_in_beat_media(item_id: str) -> bool:
            if not beat_media_refs:
                return False
            if item_id in beat_media_refs:
                return True
            row = manifest_rows.get(item_id) or {}
            row_file = str(row.get("file") or "").strip()
            if not row_file:
                return False
            resolved = _safe_source(ws, row_file, run_id=run_id, field=f"manifest_rows.{item_id}.file")
            return bool(
                row_file in beat_media_refs
                or Path(row_file).name in beat_media_refs
                or (resolved and resolved in beat_media_refs)
            )

        visual_items = [
            item for item in items
            if isinstance(item, dict) and item.get("job") in ("video", "image")
            and not (item.get("job") == "image" and item.get("id") in keyframe_or_chain_ids)
            and not _used_in_beat_media(str(item.get("id") or ""))
        ]

        cursor = 0.0
        for idx, item in enumerate(visual_items, 1):
            item_id = str(item.get("id") or f"vis-{idx:02d}")
            row = manifest_rows.get(item_id) or {}
            source = _safe_source(ws, row.get("file"), run_id=run_id, field=f"manifest_rows.{item_id}.file")
            kind = str(item["job"])
            if kind == "video":
                shots = item.get("shots") or ()
                shot_sum = sum(float(s.get("seconds", 0.0)) for s in shots if isinstance(s, dict))
                dur_val = row.get("seconds") or item.get("seconds") or shot_sum or default_still_s
                first_cam = next((s.get("camera") for s in shots if isinstance(s, dict) and s.get("camera")), None)
                camera = str(item.get("camera") or first_cam or "static")
            else:
                dur_val = item.get("seconds") or item.get("duration_s") or row.get("seconds") or default_still_s
                camera = str(item.get("camera") or "slow_drift")
            start = round(cursor, 3)
            duration_s = round(max(0.1, float(dur_val)), 3)
            end = round(start + duration_s, 3)
            cursor = end
            entries.append({
                "id": item_id,
                "source": source,
                **({"unresolved_item": True} if source is None else {}),
                "kind": kind,
                "start": start,
                "end": end,
                "duration_s": duration_s,
                "framing": _framing(item, f"items[{idx - 1}]") if "framing" in item else None,
                "camera": camera,
                "transition_in": item.get("transition_in"),
                "transition_out": item.get("transition_out"),
                **_compile_visual_audio(item, f"items[{idx - 1}]"),
            })

        # Fallback: if plan had no visual items, consume ordered visual rows from manifest_rows
        if not entries:
            for item_id, row in manifest_rows.items():
                if not isinstance(row, dict) or row.get("job") not in ("video", "image"):
                    continue
                if _used_in_beat_media(item_id):
                    continue
                source = _safe_source(ws, row.get("file"), run_id=run_id, field=f"manifest_rows.{item_id}.file")
                kind = str(row["job"])
                dur_val = row.get("seconds") or default_still_s
                start = round(cursor, 3)
                duration_s = round(max(0.1, float(dur_val)), 3)
                end = round(start + duration_s, 3)
                cursor = end
                entries.append({
                    "id": item_id,
                    "source": source,
                    "kind": kind,
                    "start": start,
                    "end": end,
                    "duration_s": duration_s,
                    "framing": None,
                    "camera": "slow_drift" if kind == "image" else "static",
                    "transition_in": None,
                    "transition_out": None,
                })

    # Resolve default framing and transition metadata deterministically
    for idx, entry in enumerate(entries):
        framing = entry["framing"]
        if (framing.get("shape") if isinstance(framing, dict) else framing) is None:
            overlaps_stage = any(s < entry["end"] and e > entry["start"] for s, e in stage_spans)
            shape = "split" if (is_vertical and has_presenter and overlaps_stage) else "full"
            entry["framing"] = {**framing, "shape": shape} if isinstance(framing, dict) else shape

        starts_after_cover = any(abs(entry["start"] - c_end) <= 0.05 or abs(entry["start"] - c_start) <= 0.05 for c_start, c_end in cover_spans)
        ends_into_cover = any(abs(entry["end"] - c_start) <= 0.05 for c_start, _ in cover_spans)

        if entry["transition_in"] is None:
            if idx == 0:
                entry["transition_in"] = {"kind": "none", "duration_s": 0.0}
            elif starts_after_cover:
                entry["transition_in"] = {"kind": "blur_settle", "duration_s": settle_s}
            else:
                entry["transition_in"] = {"kind": default_transition, "duration_s": 0.0}

        if entry["transition_out"] is None:
            if ends_into_cover:
                entry["transition_out"] = {"kind": "blur_rush", "duration_s": rush_s}
            elif idx + 1 < len(entries):
                entry["transition_out"] = {"kind": default_transition, "duration_s": 0.0}
            else:
                entry["transition_out"] = {"kind": "none", "duration_s": 0.0}

    return entries


def letters(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


_HAS_DIGIT_RE = re.compile(r"\d")
_SYMBOL_IN_TOKEN_RE = re.compile(r"[$€£¥%]")
_STANDALONE_SYM_RE = re.compile(r"^[$€£¥%]+[.,!?:;]*$")
_LEADING_SYM_RE = re.compile(r"^[$€£¥]+$")
_SYMBOL_SPOKEN = frozenset({
    "dollar", "dollars", "cent", "cents", "euro", "euros", "eura", "evra", "evro", "evri", "euri", "pound", "pounds",
    "percent", "percentage", "posto", "procenat", "procenata",
})
_UNIT_TOKENS = frozenset({
    "mg", "mcg", "ug", "g", "kg", "ml", "l", "km", "m", "cm", "mm",
    "s", "ms", "sec", "min", "hr", "hrs", "h", "usd", "eur", "gbp",
    "gb", "mb", "kb", "tb", "hz", "khz", "db", "dbtp", "lufs",
    "px", "fps", "kcal", "cal", "oz", "lb", "lbs", "ft", "mi", "mph", "kmh",
})
_SPOKEN_NUM_WORDS = frozenset({
    # English number, decimal, currency & unit words
    "a", "an", "and", "zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen",
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    "hundred", "thousand", "million", "billion", "trillion",
    "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth",
    "point", "dot", "comma", "half", "quarter", "minus", "plus", "to", "dash", "by", "times",
    "dollar", "dollars", "cent", "cents", "euro", "euros", "pound", "pounds", "percent", "percentage",
    "milligram", "milligrams", "microgram", "micrograms", "gram", "grams", "kilogram", "kilograms",
    "milliliter", "milliliters", "millilitre", "millilitres", "liter", "liters", "litre", "litres",
    "kilometer", "kilometers", "kilometre", "kilometres", "meter", "meters", "metre", "metres",
    "centimeter", "centimeters", "millimeter", "millimeters", "second", "seconds", "minute", "minutes",
    "hour", "hours", "gigabyte", "gigabytes", "megabyte", "megabytes", "kilobyte", "kilobytes",
    "terabyte", "terabytes", "hertz", "kilohertz", "decibel", "decibels", "calorie", "calories",
    "ounce", "ounces", "inch", "inches", "foot", "feet", "mile", "miles", "pixel", "pixels",
    # BHS (sr/hr/bs/cnr) number, decimal, currency & unit words
    "nula", "jedan", "jedna", "jedno", "dva", "dvije", "dve", "tri", "četiri", "cetiri", "pet",
    "šest", "sest", "sedam", "osam", "devet", "deset", "jedanaest", "dvanaest", "trinaest",
    "četrnaest", "cetrnaest", "petnaest", "šesnaest", "sesnaest", "sedamnaest", "osamnaest", "devetnaest",
    "dvadeset", "trideset", "četrdeset", "cetrdeset", "pedeset", "šezdeset", "sezdeset",
    "sedamdeset", "osamdeset", "devedeset", "sto", "stotina", "stotine", "dvjesta", "dvesta",
    "dvjesto", "trista", "tristo", "četiristo", "cetiristo", "petsto", "šeststo", "seststo",
    "sedamsto", "osamsto", "devetsto", "hiljada", "hiljade", "hiljadu", "tisuća", "tisuca",
    "tisuće", "tisuce", "tisuću", "tisucu", "milion", "miliona", "milijun", "milijuna",
    "milijarda", "milijarde", "zarez", "tačka", "tacka", "cijelih", "celih", "pola", "i",
    "eura", "evra", "euro", "evro", "dolara", "dolar", "posto", "procenat", "procenata",
    "miligram", "miligrama", "gram", "grama", "kilogram", "kilograma", "kilometar", "kilometara",
    "metar", "metara", "litar", "litara", "sekund", "sekundi", "sekunde", "minut", "minuta", "sat", "sati",
})


def _is_spoken_num(raw_word: str) -> bool:
    """Whether an ASR token represents digits or spoken number/currency/unit words (including hyphenated compounds)."""
    parts = [p for p in re.split(r"[-/]+", str(raw_word or "")) if letters(p)]
    if not parts:
        return False
    return all(bool(_HAS_DIGIT_RE.search(p)) or letters(p) in _SPOKEN_NUM_WORDS for p in parts)


_YAT_RE = re.compile(r"i?je")


def _same_word(word: str) -> str:
    """A word's letters as two spellings of one spoken word share them: the ijekavian and the ekavian
    form of a word ("cijelom" and "celom", "ljeta" and "leta") become the same. A transcript often
    writes the other one than the line, and nobody said another word. "Nije" (is not) and "ne" (no) are
    two words, and stay two."""
    said = letters(word)
    return _YAT_RE.sub("e", said) if len(said) > 2 and said != "nije" else said


def _merge_spaced_symbols(raw_tokens: list[str]) -> list[str]:
    """Attach standalone currency/percent symbols (`1.600 €`, `60 %`, `$ 1,965`) onto their adjacent number token
    so stripping punctuation-only tokens never drops visible currency/percent symbols during caption alignment."""
    merged: list[str] = []
    idx = 0
    while idx < len(raw_tokens):
        tok = raw_tokens[idx]
        if _STANDALONE_SYM_RE.match(tok) and merged and _HAS_DIGIT_RE.search(merged[-1]):
            merged[-1] = f"{merged[-1]} {tok}"
            idx += 1
            continue
        if _LEADING_SYM_RE.match(tok) and idx + 1 < len(raw_tokens) and _HAS_DIGIT_RE.search(raw_tokens[idx + 1]):
            merged.append(f"{tok} {raw_tokens[idx + 1]}")
            idx += 2
            continue
        merged.append(tok)
        idx += 1
    return merged


def spelled(words: list[dict], says: str | None) -> list[dict]:
    """The words heard, spelled as the line is written when the take says it: a word the reader
    splits in two ("Open Clips") is the line's one word again ("OpenClips"), and two words the
    reader runs together ("know-how") are the line's two ("know how,"). Script tokens containing
    digits, currency, or units ("$1,965", "1.600 €", "1,000 mg", "14.9%", "32") align against the spoken
    number-word run up to the next agreeing word, keeping script formatting and punctuation. A word that
    differs only as two dialects write it (`_same_word`) is written as the line has it.
    Annotated scripts containing Semantic Anchors, Dual Text, Role tags, or `||`
    ask `core/anchors.align_words` (ADR-0014)."""
    if says:
        parsed = anchors.parse_script(says)
        if parsed["has_markup"]:
            return anchors.align_words(parsed, words)["words"]
    heard = [w for w in words if letters(w["word"])]
    line = [w for w in _merge_spaced_symbols((says or "").split()) if letters(w)]
    agree = lambda a, b: a.startswith(b) or b.startswith(a)   # noqa: E731
    out, i, j = [], 0, 0
    while i < len(heard) and j < len(line):
        i0, j0, a, b, i, j = i, j, letters(heard[i]["word"]), letters(line[j]), i + 1, j + 1
        if _same_word(a) == _same_word(b):
            a = b
        while a != b and agree(a, b) and (i < len(heard) if len(a) < len(b) else j < len(line)):
            if len(a) < len(b):
                a, i = a + letters(heard[i]["word"]), i + 1
            else:
                b, j = b + letters(line[j]), j + 1
        shown = " ".join(line[j0:j])
        if a == b:
            # Absorb trailing spoken currency/percent word when ASR wrote digits + symbol word ("1965 dollars" -> "$1,965")
            if (
                j == j0 + 1
                and _HAS_DIGIT_RE.search(line[j0])
                and _SYMBOL_IN_TOKEN_RE.search(line[j0])
                and i < len(heard)
                and letters(heard[i]["word"]) in _SYMBOL_SPOKEN
                and (j == len(line) or not agree(letters(heard[i]["word"]), letters(line[j])))
            ):
                i += 1
        else:
            matched_num = False
            if _HAS_DIGIT_RE.search(line[j0]):
                j_targets = [j0 + 1]
                if j0 + 1 < len(line) and letters(line[j0 + 1]) in _UNIT_TOKENS:
                    j_targets.append(j0 + 2)
                for j_next in j_targets:
                    if j_next < len(line):
                        target_letters = letters(line[j_next])
                        for k in range(i0 + 1, min(len(heard), i0 + 13)):
                            if not agree(letters(heard[k]["word"]), target_letters):
                                continue
                            span = heard[i0:k]
                            all_num = all(_is_spoken_num(w["word"]) for w in span)
                            next_double_ok = (
                                (k - i0) <= 4
                                and (
                                    j_next + 1 == len(line)
                                    or (k + 1 < len(heard) and agree(letters(heard[k + 1]["word"]), letters(line[j_next + 1])))
                                )
                            )
                            if all_num or next_double_ok:
                                i, j = k, j_next
                                shown = " ".join(line[j0:j_next])
                                matched_num = True
                                break
                    else:
                        k = i0
                        while k < len(heard) and (k - i0) < 12 and _is_spoken_num(heard[k]["word"]):
                            k += 1
                        if k > i0:
                            i, j = k, j_next
                            shown = " ".join(line[j0:j_next])
                            matched_num = True
                    if matched_num:
                        break
            if not matched_num:   # spelled otherwise: one word heard for one word of the line
                i, j = i0 + 1, j0 + 1
                if not (i == len(heard) and j == len(line) or i < len(heard) and j < len(line)
                        and agree(_same_word(heard[i]["word"]), _same_word(line[j]))):
                    return words
                shown = re.sub(r"\W+$", "", heard[i0]["word"]) + re.search(r"\W*$", line[j0]).group()
        out.append({**heard[i0], "word": shown, "end": heard[i - 1]["end"]})
    return out + heard[i:] if line and j == len(line) else words


_DIRECTION_RE = re.compile(r"\[[^\W\d_][^\[\]]*\]")


def _spoken_line(plan: dict, speech_id: str | None) -> tuple[str | None, bool]:
    """The line that a transcript is of, and whether a voice read exactly that line: a `voice` item is
    made from its `text`, and a presenter driven by one says the same. Then the words are known, and
    the transcript only says when. A person or a model that films speech can say something else than
    its `says`, so there the words that were heard stay."""
    items = {str(it["id"]): it for it in plan.get("items") or () if isinstance(it, dict) and it.get("id")}
    speech = items.get(str(speech_id)) or {}
    source, seen = items.get(str(speech.get("ref"))) or {}, set()
    while source.get("job") == "presenter" and isinstance(source.get("audio_ref"), str) and source["id"] not in seen:
        seen.add(source["id"])
        source = items.get(source["audio_ref"]) or {}
    if source.get("job") == "voice" and str(source.get("text") or "").strip():
        # A direction such as `[whispers]` is performed and never said. A number in brackets is a word.
        return _DIRECTION_RE.sub(" ", str(speech.get("says") or source["text"])), True
    return speech.get("says") or source.get("says"), False


def _as_written(words: list[dict], line: str | None, exact: bool) -> list[dict]:
    """The words of a transcript as captions show them. When a voice read exactly the line, each word is
    the line's and takes its time from the transcript (`anchors.align_words`), however the reader
    spelled it. Else they are spelled as the line where the take says it (`spelled`)."""
    if not line or not words:
        return words
    if exact:
        aligned = anchors.align_words(anchors.parse_script(line), words)
        if aligned["matched"]:
            return aligned["words"]
    return spelled(words, line)


def _load_speech_words(
    ws: Workspace,
    run_id: str,
    plan: dict,
    manifest_rows: dict[str, dict],
) -> tuple[list[dict], str | None]:
    """Resolve ASR word timestamps from an explicit `audio.speech_file` or a `speech` manifest row,
    spelled as the speech item's script (`says`) when it has one."""
    raw_audio = plan.get("audio") if isinstance(plan.get("audio"), dict) else {}
    speech_raw, says, exact = raw_audio.get("speech_file"), None, False
    if speech_raw is None:
        speech_id, speech_row = next(((k, r) for k, r in manifest_rows.items() if isinstance(r, dict) and r.get("job") == "speech"), (None, None))
        speech_raw = speech_row.get("file") if speech_row else None
        says, exact = _spoken_line(plan, speech_id)
    speech_file = _safe_source(ws, speech_raw, run_id=run_id, field="audio.speech_file")

    if isinstance(plan.get("words"), list) and plan["words"]:
        return plan["words"], speech_file
    if not speech_file:
        return [], None
    path = ws.path(speech_file)
    if not path.is_file():
        return [], speech_file
    try:
        doc = ws.read_json(path)
    except (OSError, ValueError):
        return [], speech_file
    raw_words = doc.get("words") if isinstance(doc, dict) else (doc if isinstance(doc, list) else [])
    words = [w for w in (raw_words or ()) if isinstance(w, dict) and (w.get("word") or w.get("text"))]
    return _as_written(words, says, exact), speech_file


def _resolve_speech_and_anchors(
    ws: Workspace,
    run_id: str,
    spec: dict,
    manifest_rows: dict[str, dict],
    *,
    trim_cuts: list[dict] | None = None,
    fallback_duration_s: float | None = None,
) -> tuple[list[dict], str | None, dict | None]:
    """Resolve timed speech words AND project Semantic Anchors (`edit.script` / `says` / `voice.text`).

    When an annotated script exists (`has_markup`) and timed ASR/explicit words are available, aligns
    them via `core/anchors.align_words` so both captions (display text, roles, `||` cue breaks) and
    `selections`/`moments` share one authoritative clock. When no ASR words exist yet, falls back to
    proportional `estimate_anchors` so dry planning and preview compilation still resolve anchors.
    """
    raw_audio = spec.get("audio") if isinstance(spec.get("audio"), dict) else {}
    speech_raw = raw_audio.get("speech_file")
    says, exact = None, False
    if speech_raw is None:
        speech_id, speech_row = next(
            ((k, r) for k, r in manifest_rows.items() if isinstance(r, dict) and r.get("job") == "speech"),
            (None, None),
        )
        speech_raw = speech_row.get("file") if speech_row else None
        says, exact = _spoken_line(spec, speech_id)
    speech_file = _safe_source(ws, speech_raw, run_id=run_id, field="audio.speech_file")

    # Load raw timed words (before spelling) so DP aligner sees untouched ASR timings
    raw_timed: list[dict] = []
    if isinstance(spec.get("words"), list) and spec["words"]:
        raw_timed = [w for w in spec["words"] if isinstance(w, dict) and (w.get("word") or w.get("text"))]
    elif speech_file:
        path = ws.path(speech_file)
        if path.is_file():
            try:
                doc = ws.read_json(path)
            except (OSError, ValueError):
                doc = None
            raw_list = doc.get("words") if isinstance(doc, dict) else (doc if isinstance(doc, list) else [])
            raw_timed = [w for w in (raw_list or ()) if isinstance(w, dict) and (w.get("word") or w.get("text"))]

    script_text = anchors.find_plan_script(spec)
    parsed = anchors.parse_script(script_text) if script_text else None
    own_words = isinstance(spec.get("words"), list) and bool(spec["words"])
    if raw_timed and not own_words and not (parsed and parsed["has_markup"]):
        # The words are written as the line has them while all of them are there. After the trims a part
        # of the line is gone, and it would be filled in again.
        raw_timed = _as_written(raw_timed, says, exact)
    if raw_timed and not own_words and all(w.get("start") is not None and w.get("end") is not None for w in raw_timed):
        pres = spec.get("presenter") if isinstance(spec.get("presenter"), dict) else {}
        heard = (_read_clip(ws, run_id, spec, manifest_rows) or _named_voice(ws, run_id, spec, manifest_rows)
                 or _safe_source(ws, pres.get("source") or pres.get("file"), run_id=run_id))
        raw_timed = audio_adapter.believable(raw_timed, ws.path(heard) if heard else None)
    if trim_cuts and raw_timed:
        raw_timed = remap_words_by_cuts(raw_timed, trim_cuts, source=_spoken_source(ws, run_id, spec, manifest_rows, trim_cuts))

    has_anchors = bool(parsed and (parsed["selections"] or parsed["moments"]))

    if parsed and parsed["has_markup"]:
        if parsed["errors"]:
            first = parsed["errors"][0]
            raise Refused(fault(
                "shape", "edit.script", first["message"], first["token"],
                "Fix the semantic anchor or dual-text syntax in `edit.script`.",
            ))
        if raw_timed:
            aligned = anchors.align_words(parsed, raw_timed, duration_s=fallback_duration_s)
            resolved_anc = aligned["anchors"] if has_anchors else None
            if aligned.get("other") and (used := anchors.collect_anchor_refs({"edit": spec})):
                line = next((one["field"] for one in talk.scripts(spec) if one["parsed"]["has_markup"]), "edit.script")
                raise Refused(*[other_words(ref["field"], aligned["other"], line, ref["name"]) for ref in used])
            return aligned["words"], speech_file, resolved_anc
        est = anchors.estimate_anchors(parsed, duration_s=float(fallback_duration_s or 0.0))
        resolved_anc = est["anchors"] if has_anchors else None
        return [], speech_file, resolved_anc

    if raw_timed:
        return raw_timed, speech_file, None
    return [], speech_file, None


# --- 7b. Films in which several people speak, or one person in several clips ---------------------------------------------
#
# `_resolve_speech_and_anchors` reads one voice that runs from the start of the film. Everything else is read here: each
# spoken part (`core/talk`) from its own transcript, and then placed where the film plays its file.


def stretched(available_s: float, slot_s: float) -> float | None:
    """The speed at which a clip that is a little too short for its slot is played, so that it does not freeze at the end."""
    if slot_s <= 0.25 or available_s <= 0.05 or available_s >= slot_s - 0.12:
        return None
    share = available_s / slot_s
    return round(share, 4) if 0.65 <= share < 0.98 else None


def timed_words(ws: Workspace, rel: str | None) -> list[dict]:
    """The words of a transcript in the Workspace that have seconds, or none when it cannot be read."""
    path = ws.path(rel) if rel else None
    if path is None or not path.is_file():
        return []
    try:
        doc = ws.read_json(path)
    except (OSError, ValueError):
        return []
    raw = doc.get("words") if isinstance(doc, dict) else doc
    return [w for w in (raw if isinstance(raw, list) else ()) if isinstance(w, dict) and (w.get("word") or w.get("text"))
            and w.get("start") is not None and w.get("end") is not None]


def spoken_parts(ws: Workspace, run_id: str, plan: dict, rows: dict[str, dict]) -> list[dict]:
    """The spoken parts of a plan with their `files`, the path of their `transcript`, and how many `seconds` they last."""
    items = {str(item["id"]): item for item in plan.get("items") or () if isinstance(item, dict) and item.get("id")}
    out = []
    for part in talk.parts(plan):
        made = [rows[name] for name in part["items"] if isinstance(rows.get(name), dict)]
        found = [_safe_source(ws, row.get("file"), run_id=run_id, field="items.file") for row in made]
        found.append(_safe_source(ws, part["source"], run_id=run_id, field="speech.source"))
        lasts = next((float(row["seconds"]) for row in made if isinstance(row.get("seconds"), (int, float)) and row["seconds"] > 0), None)
        source = next((path for path in found if path), None)
        transcript = _safe_source(ws, (rows.get(part["reads"]) or {}).get("file"), run_id=run_id, field="speech.file")
        lasts = lasts or (_media_seconds(ws, source) if source else None) or next(
            (float(items[name]["seconds"]) for name in part["items"] if (items.get(name) or {}).get("seconds")), None) or max(
            (float(w["end"]) for w in timed_words(ws, transcript)), default=None) or len(talk.read(part)["spoken_tokens"]) / 2.6
        out.append({**part, "files": [path for path in dict.fromkeys(found) if path], "seconds": lasts, "transcript": transcript})
    return out


def _was_read(ws: Workspace, part: dict) -> bool:
    return bool(part["transcript"]) and ws.path(part["transcript"]).is_file()


def _read_part(ws: Workspace, part: dict, given: list[dict] | None = None) -> dict:
    """A part in the seconds of its own file: its `words` as captions show them, the seconds of each word of its script
    (`times`), and whether those are only `guessed`, or the recording says `other` words. `given` replaces its transcript."""
    parsed = talk.read(part) if part["script"] else None
    marked = bool(parsed and parsed["has_markup"])
    if marked and parsed["errors"]:
        raise Refused(fault("shape", part["field"], parsed["errors"][0]["message"], parsed["errors"][0]["token"],
                            "Fix the marks or the text in `<shown | spoken>` of this line."))
    heard = given if given is not None else timed_words(ws, part["transcript"])
    heard = audio_adapter.believable(heard, ws.path(part["files"][0]) if part["files"] else None) if heard else []
    out = {"parsed": parsed, "words": [], "times": [], "guessed": False, "other": None}
    if marked and not heard and given is None and _was_read(ws, part):
        out.update(other={"heard": "", "expected": anchors.short(t["text"] for t in parsed["spoken_tokens"])})
    elif heard and marked:
        aligned = anchors.align_words(parsed, heard, duration_s=part["seconds"])
        out.update(words=aligned["words"], times=aligned["spoken_times"], other=aligned.get("other"))
    elif heard:
        out.update(words=_as_written(heard, talk.spoken(part), part["voiced"]))
    elif marked:
        out.update(times=anchors.estimate_anchors(parsed, duration_s=float(part["seconds"] or 0.0))["spoken_times"], guessed=True)
    return out


def _joined_places(ws: Workspace, run_id: str, spec: dict, found: list[dict]) -> dict[str, list[dict]]:
    """Where each part lies on a track that was made of them: the presenter's joined parts, or the recordings that an
    episode was cut to. The record beside the track says it. Empty when the film has no such track."""
    raw = (spec.get("audio") if isinstance(spec.get("audio"), dict) else {}).get("speech_file")
    rel = _safe_source(ws, raw, run_id=run_id, field="audio.speech_file")
    path = ws.path(rel) if rel else None
    try:
        doc = ws.read_json(path) if path is not None and path.is_file() else None
    except (OSError, ValueError):
        doc = None
    listed = [one for one in (doc.get("parts") if isinstance(doc, dict) else None) or () if isinstance(one, dict)]
    places: dict[str, list[dict]] = {}
    for one in listed:
        if one.get("cut"):
            part = next((p for p in found if one.get("id") in p["items"]), None)
            here = talk.spot(float(one["start"]), float(one["cut"][0]), float(one["cut"][1]))
        elif one.get("source"):
            part = next((p for p in found if one["source"] in p["files"]), None)
            here = talk.spot(float(one["at"]), float(one["src_in"]), float(one["src_out"]))
        else:
            continue
        if part:
            places.setdefault(part["id"], []).append(here)
    return places


def _voices(
    ws: Workspace, run_id: str, spec: dict, rows: dict[str, dict], *, plan: dict, plan_rows: dict[str, dict], native: bool, lay: Callable,
    trim_cuts: list[dict], recording: str | None, offset_s: float = 0.0,
) -> dict | None:
    """What is said in the film, and at which second, when more than one spoken part is heard in it, or one that does not run
    from its start. None for the one voice that does: `_resolve_speech_and_anchors` reads that one.

    `plan` holds the items that may speak, and `spec` the film or the chapter. `lay(marks, files)` gives its visuals, without
    those whose mark has no second yet. `recording` is the person's own clip when its sound is the voice."""
    found = spoken_parts(ws, run_id, plan, plan_rows)
    if not found:
        return None
    raw_audio = spec.get("audio") if isinstance(spec.get("audio"), dict) else {}
    joined = _joined_places(ws, run_id, spec, found)
    given = [w for w in spec["words"] if isinstance(w, dict) and (w.get("word") or w.get("text")) and w.get("start") is not None
             and w.get("end") is not None] if isinstance(spec.get("words"), list) and spec["words"] else None
    if given is None and raw_audio.get("speech_file") and not joined:       # one transcript of the whole film, on its clock
        given = timed_words(ws, _safe_source(ws, raw_audio["speech_file"], run_id=run_id, field="audio.speech_file"))
    heard = _heard(ws, run_id, spec, rows, found, joined, native=native, trim_cuts=trim_cuts, recording=recording, offset_s=offset_s)
    asked = {ref["name"] for ref in anchors.collect_anchor_refs({"edit": spec})}
    whole = talk.film_script(plan)
    film_line = parsed if whole and (parsed := anchors.parse_script(whole))["has_markup"] else None
    files_ = {path for part in found for path in part["files"]}
    lines: dict[str, dict] = {}
    marks: dict = {"selections": {}, "moments": {}}
    for turn in range(len(found) + 3):      # a clip may start on a word of another clip: place them until nothing moves any more
        places = {**heard["fixed"], **(_places_shown(found, heard, lay(marks, files_), native=native) if heard["beside"] else {})}
        live = [part for part in found if places.get(part["id"])]
        if turn == 0 and (_one_voice(spec, rows, found, live, places, asked, fixed=heard["fixed"], given=given is not None) if plan_rows is rows
                          else not live and not asked):     # a chapter has no other reader of its clips
            return None
        now: dict = {"selections": {}, "moments": {}}
        gone: dict[str, tuple[dict, float]] = {}
        spoken: list[tuple[object, list[dict]]] = []
        for part in live:
            there = places[part["id"]]
            if given is not None or part["id"] not in lines:
                lines[part["id"]] = _read_part(ws, part, None if given is None else talk.back(given, there))
            line = lines[part["id"]]
            if line["times"] and not whole:
                here, lost = talk.marks(line["parsed"], line["times"], there)
                now = {kind: {**now[kind], **here[kind]} for kind in now}
                gone.update({name: (part, at) for name, at in lost.items()})
            spoken += [((part["id"], n), talk.by_whom(talk.remap_words_by_cuts(line["words"], one), part["speaker"] if len(live) > 1 else None))
                       for n, one in enumerate(talk.passes(there))]
        if given is not None:       # what the plan says beside its parts stays
            inside = [p for part in live for p in places[part["id"]]]
            spoken.append((None, [w for w in given if not any(p["at"] <= (w["start"] + w["end"]) / 2 < p["end"] for p in inside)]))
        captions, other, guessed = talk.in_turn(spoken), None, []
        if film_line and live:
            ends = max(p["end"] for part in live for p in places[part["id"]])
            aligned = anchors.align_words(film_line, captions, duration_s=ends)
            now, other, guessed = aligned["anchors"], aligned.get("other"), [] if captions or not asked else ["a clip of this film"]
            captions = aligned["words"]
        if now == marks:
            break
        marks = now
    else:
        raise Refused(fault("reference", "edit.visuals", "a clip starts at a second that does not hang on itself",
                            [part["id"] for part in live], "Two clips wait for each other: one starts on a word of the other, which comes after it in "
                            "the list. Give the one that speaks first its `start`, or put it first in `edit.visuals`."))
    _all_heard(spec, found, live, places, marks, gone, lines, whole=other)
    guessed += [f"`{part['id']}`" for part in live if not whole and lines[part["id"]]["guessed"] and asked & set(talk.names(lines[part["id"]]["parsed"]))]
    first = next((part for part in found if heard["voice"] in part["files"]), None) or next((part for part in live if part["transcript"]), None)
    disabled = raw_audio.get("speech_file") == ""       # the captions are written by hand
    return {
        "words": [] if disabled else captions,
        "speech_file": None if disabled else _safe_source(ws, raw_audio.get("speech_file"), run_id=run_id, field="audio.speech_file") or (first or {}).get("transcript"),
        "anchors": marks if marks["selections"] or marks["moments"] else None, "parts": live, "files": files_, "muted": heard["muted"],
        "warnings": [f"No `speech` item reads {name}, so the seconds of its marks are only guessed from how long the words are. "
                     "Add a `speech` item whose `ref` is the clip that speaks." for name in guessed],
        "shown": [name for name in places if name not in heard["fixed"]],
        "own_sound": heard["own_sound"] and raw_audio.get("native_audio") is None,
    }


def _heard(
    ws: Workspace, run_id: str, spec: dict, rows: dict[str, dict], found: list[dict], joined: dict[str, list[dict]], *, native: bool,
    trim_cuts: list[dict], recording: str | None, offset_s: float,
) -> dict:
    """What the film sounds of: the `voice` track, the parts whose places it `fixed`, whether the clips `beside` it are heard,
    and whether their `own_sound` is all there is. `muted` are voices that are heard in their Presenter Takes instead."""
    raw_audio = spec.get("audio") if isinstance(spec.get("audio"), dict) else {}
    by_file = {path: part for part in found for path in part["files"]}
    mixed = bool(raw_audio.get("mix_file"))
    named = _safe_source(ws, raw_audio.get("voice_file"), run_id=run_id, field="audio.voice_file")
    made = next((row.get("file") for row in rows.values() if isinstance(row, dict) and row.get("job") == "voice"), None)
    voice, muted = named or _safe_source(ws, made, run_id=run_id, field="audio.voice_file"), set()
    if voice and not named and not mixed:
        shown = {visual_item(seg, n, set(rows)) for n, seg in enumerate(spec.get("visuals") or (), 1) if isinstance(seg, dict)}
        takes = {part["id"] for part in found if part["voiced"] and shown & {name for name in part["items"] if name != part["id"]}}
        if len(takes) > 1:      # several Presenter Takes after each other
            voice, muted = None, takes
    trimmed = {cut["source"] for cut in trim_cuts}
    voice = voice or (recording if recording and not trimmed else None)
    fixed = dict(joined)
    if not joined and (not voice or native or mixed or voice in trimmed):
        for cut in trim_cuts:
            if cut["source"] in by_file:
                fixed.setdefault(by_file[cut["source"]]["id"], []).append(talk.spot(float(cut["at"]), float(cut["src_in"]), float(cut["src_out"])))
    if not joined and voice in by_file and voice not in trimmed:
        start = offset_s if voice == recording else 0.0
        fixed[by_file[voice]["id"]] = [talk.spot(0.0, start, max(start, float(by_file[voice]["seconds"] or 0.0)))]
    alone = not (voice or trimmed or joined or mixed or native)
    by_hand = bool(named) and voice not in by_file and voice not in trimmed      # somebody joined the voices: each lies under its picture
    return {"voice": voice, "muted": muted, "fixed": fixed, "beside": mixed or native or alone or by_hand, "own_sound": alone}


def _places_shown(found: list[dict], heard: dict, visuals: list[dict], *, native: bool) -> dict[str, list[dict]]:
    """Where the visuals play the clips in which somebody speaks. A clip that is not made yet is known by its item."""
    whose = {name: part for part in found for name in part["items"]} | {path: part for part in found for path in part["files"]}
    out: dict[str, list[dict]] = {}
    for seg in visuals:
        part = whose.get(seg.get("source") or seg.get("id"))
        if not part or part["id"] in heard["fixed"] or seg.get("kind") in ("image", "still") or seg.get("audio_mute"):
            continue
        start, end, into = float(seg["start"]), float(seg["end"]), float(seg.get("in_s") or 0.0)
        until = min(float(x) for x in (seg.get("out_s"), part["seconds"], 1e9) if x)
        slot = end - start - float(seg.get("hold_s") or 0.0)
        speed = float(seg.get("speed") or 1.0) if seg.get("speed") or seg.get("hold_s") else stretched(until - into, slot) or 1.0
        overlaps = native and speed == 1.0      # its sound may begin before its picture, and end after it
        before = min(into, start, float(seg.get("audio_pre_s") or 0.0)) if overlaps else 0.0
        stop = min(until, into + slot * speed + (float(seg.get("audio_post_s") or 0.0) if overlaps else 0.0))
        if stop > into:
            out.setdefault(part["id"], []).append(talk.spot(start - before, into - before, stop, speed))
    return out


def says_otherwise(ws: Workspace, run_id: str, plan: dict, rows: dict[str, dict]) -> list[dict]:
    """The scripts with marks whose recording says something else: `{field, heard, expected}` for each."""
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    given = _safe_source(ws, (edit.get("audio") if isinstance(edit.get("audio"), dict) else {}).get("speech_file"), run_id=run_id, field="audio.speech_file")
    lines = [script for script in talk.scripts(plan) if script["parsed"]["has_markup"] and script["parsed"]["ok"]]
    if edit.get("words") or not lines:
        return []
    read = {part["id"]: timed_words(ws, part["transcript"]) for part in spoken_parts(ws, run_id, plan, rows) if _was_read(ws, part)}
    out = []
    for line in lines:      # one script of the whole film stands beside each of its takes, and a line beside its own
        takes = [timed_words(ws, given)] if given and len(lines) == 1 else [read[line["id"]]] if line["id"] in read else list(read.values()) if not line["id"] else []
        if line["id"] and [] in takes:
            out.append({"field": line["field"], "heard": "", "expected": anchors.short(t["text"] for t in line["parsed"]["spoken_tokens"])})
        out += [{"field": line["field"], **other} for take in takes if take and (other := anchors.align_words(line["parsed"], take).get("other"))]
    return out


def on_the_track(ws: Workspace, run_id: str, spec: dict, plan: dict, rows: dict[str, dict]) -> dict | None:
    """The words and the marks of several parts on a track that was made of them, for an episode, which has them on its own clock."""
    found = spoken_parts(ws, run_id, plan, rows)
    if not _joined_places(ws, run_id, spec, found):
        return None
    return _voices(ws, run_id, {**spec, "visuals": []}, rows, plan=plan, plan_rows=rows, native=False, lay=lambda *_: [], trim_cuts=[], recording=None)


def _one_voice(
    spec: dict, rows: dict, found: list[dict], live: list[dict], places: dict, asked: set[str], *, fixed: dict, given: bool,
) -> bool:
    """Whether one voice runs from the start of the film, whose script and transcript are the first ones of the plan."""
    marked = {part["id"]: talk.read(part) for part in found if part["script"]}
    markup = any(one["has_markup"] for one in marked.values())
    if not (given or markup or any(part["transcript"] for part in live) or talk.film_script(spec)):
        return True     # nobody read a word and nothing hangs on one
    if given and (talk.film_script(spec) or not markup):
        return True     # one script or none, over words at the seconds of the film
    if len(live) > 1 and all(part["id"] in fixed and part["items"] for part in live) and not markup:
        return True     # joined clips of a presenter: the record beside their track has every word as captions show it
    if len(live) > 1:
        return False
    if not live:
        return asked <= set(talk.names(anchors.parse_script(anchors.find_plan_script(spec) or "")))
    (part,) = live
    if any(asked & set(talk.names(one)) for name, one in marked.items() if name != part["id"]):
        return False    # a mark of a part that is not heard, or that waits for a word itself
    if part["id"] not in fixed and not given and any(p["speed"] != 1.0 or abs(p["src_in"] - p["at"]) > 0.05 for p in places[part["id"]]):
        return False
    script = anchors.find_plan_script(spec)
    reads = next((name for name, row in rows.items() if isinstance(row, dict) and row.get("job") == "speech"), None)
    return reads in (part["reads"], None) and (script in (part["script"], talk.film_script(spec)) or not anchors.parse_script(script or "")["has_markup"])


def _all_heard(
    spec: dict, found: list[dict], live: list[dict], places: dict, marks: dict, gone: dict, lines: dict, *, whole: dict | None,
) -> None:
    """Refuse a picture, a beat, a sound or a join on a mark whose word the film does not say, and tell why it does not."""
    whose = {} if whole else {name: part for part in found if part["script"] for name in talk.names(talk.read(part))}
    faults = []
    for ref in anchors.collect_anchor_refs({"edit": spec}):
        name, part = ref["name"], whose.get(ref["name"])
        other = whole or (part and (lines.get(part["id"]) or {}).get("other"))
        if other:
            faults.append(other_words(ref["field"], other, part["field"] if part else "edit.script", name))
        elif part is None or name in marks["selections"] or name in marks["moments"]:
            continue        # a name that no line has, or of the other kind, is refused where it is used
        elif name in gone:
            told = ", ".join(f"{p['src_in']:.1f} to {p['src_out']:.1f} s" for p in places[part["id"]])
            faults.append(fault("reference", ref["field"], f"`{name}` hangs on a word of `{part['id']}` that is in the film",
                                f"the word is at {gone[name][1]:.1f} s of `{part['id']}`, and the film plays {told} of it",
                                f"Let `{part['id']}` play until its word is heard (`in_s`, `out_s`), or move the mark to a word that stays."))
        elif part["voiced"] and part["items"] == [part["id"]]:
            faults.append(fault("reference", ref["field"], f"`{name}` is said in `{part['id']}`, and a film plays one voice track", name,
                                f"Put the words of `{part['id']}` into the `voice` item that is heard, or let a Presenter Take say them and show it in `edit.visuals`."))
        else:
            own = any(isinstance(seg, dict) and part["id"] in (seg.get("item"), seg.get("id"), seg.get("source"))
                      and {seg.get("during_selection"), seg.get("at_moment")} & set(talk.names(talk.read(part))) for seg in spec.get("visuals") or ())
            faults.append(fault(
                "reference", ref["field"], f"`{part['id']}` does not start on its own word `{name}`" if own else
                f"`{name}` is said in `{part['id']}`, and `{part['id']}` is heard in this film or chapter", name,
                f"Give `{part['id']}` a `start`, or hang it on a word of another clip." if own else
                f"Show `{part['id']}` in `edit.visuals` with its sound (`edit.audio.native_audio: {{\"enabled\": true}}` beside a voice-over), "
                "or move the mark to a line that is heard."))
    if faults:
        raise Refused(*faults)


def _quoted(said: str) -> str:
    return f'"{said}"' if said else "not one word"


def other_words(field: str, other: dict, script: str, name: str | None = None) -> dict:
    """The fault of a recording that says something else than its script: its marks lie on words that nobody says."""
    return fault("reference", field, f"the recording says the words of `{script}`" + (f", on which `{name}` hangs" if name else ""),
                 f"heard: {_quoted(other['heard'])}; expected: {_quoted(other['expected'])}",
                 f"Listen to it. Write what is said in `{script}`, or make the take again. Until then give `start` and `end` in seconds.")


def _inline_stress(text: str, words: list) -> tuple[str, list]:
    """A caption's inline `*keyword*` marks: its text without them, and its words with each marked word stressed.
    The cue's own `words` keep their fields and are matched in order; with none, the words come from the text."""
    tokens: list[tuple[str, bool]] = []
    inside = False
    for tok in text.split():
        hit = False
        for ch in tok:
            inside = not inside if ch == "*" else inside
            hit = hit or (inside and ch != "*")
        if tok.replace("*", ""):
            tokens.append((tok.replace("*", ""), hit))
    unmarked = " ".join(t for t, _ in tokens)
    if not words:
        return unmarked, [{"text": t, **({"stress": True} if hit else {})} for t, hit in tokens]
    hot = [t for t, hit in tokens if hit]
    marked = []
    for w in words:
        said = str(w.get("text", w.get("word", ""))) if isinstance(w, dict) else str(w)
        if hot and said.replace("*", "") == hot[0]:
            hot.pop(0)
            w = {**w, "stress": True} if isinstance(w, dict) else {"text": said, "stress": True}
        marked.append(w)
    return unmarked, marked


def _project_measured_cuts(visuals: list[dict], manifest_rows: dict[str, dict]) -> set[float]:
    """Project internal `shots_measured` cuts of source takes onto the compiled timeline clock."""
    cuts: set[float] = set()
    by_file: dict[str, dict] = {}
    for row in (manifest_rows or {}).values():
        if isinstance(row, dict) and isinstance(row.get("file"), str):
            by_file[row["file"]] = row
            by_file[Path(row["file"]).name] = row

    for v in visuals or ():
        if not isinstance(v, dict) or v.get("kind") not in ("video", "presenter"):
            continue
        row = (manifest_rows or {}).get(str(v.get("id") or ""))
        if not isinstance(row, dict):
            src = str(v.get("source") or "")
            row = by_file.get(src) or by_file.get(Path(src).name)
        if not isinstance(row, dict):
            continue
        spans = row.get("shots_measured")
        if not isinstance(spans, list) or len(spans) < 2:
            continue
        v_start = float(v.get("start") or 0.0)
        v_end = float(v.get("end") or v_start)
        if v_end <= v_start:
            continue
        in_s = float(v.get("in_s") or 0.0)
        speed = float(v.get("speed") or 1.0)
        if speed <= 0.0:
            speed = 1.0
        src_end = in_s + (v_end - v_start) * speed
        for pair in spans[:-1]:
            if (
                isinstance(pair, list)
                and len(pair) == 2
                and isinstance(pair[1], (int, float))
                and not isinstance(pair[1], bool)
            ):
                cut_src = float(pair[1])
                if in_s + 0.05 < cut_src < src_end - 0.05:
                    tl_t = round(v_start + (cut_src - in_s) / speed, 3)
                    if v_start + 0.05 < tl_t < v_end - 0.05:
                        cuts.add(tl_t)
    return cuts


def _in_their_box(words: list, start: float, end: float) -> list:
    """The words of a caption whose box came earlier or goes later: each at the second in which it is said, or at the
    edge of the box, where it can still be read. `said` keeps the spoken seconds for the cuts that come after."""
    latest = max(start, end - 0.3)   # a word that comes later than this is gone before it is read
    out = []
    for w in words:
        if not (isinstance(w, dict) and w.get("start") is not None and w.get("end") is not None):
            out.append(w)
            continue
        said = list(w.get("said") or (float(w["start"]), float(w["end"])))
        a = round(min(latest, max(start, said[0])), 3)
        b = round(min(end, max(a + 0.05, said[1])), 3)
        out.append({**{k: v for k, v in w.items() if k != "said"}, "start": a, "end": b, **({"said": said} if [a, b] != said else {})})
    return out


def _shift_captions_clear_of_cuts(
    cues: list[dict],
    cuts: list[float],
    *,
    film_s: float,
    end_frame_s: float | None = None,
    clear_s: float = 0.2,
) -> list[dict]:
    """Reposition any caption cue that crosses or comes within `clear_s` of a known cut into the
    nearest valid single-shot window (mirroring `video_verify._window`), keeping cues non-overlapping. The words in a
    cue keep the seconds in which they are said: only the box around them comes earlier or goes later."""
    clean_cuts = sorted({round(float(c), 3) for c in (cuts or ()) if float(c) > 0.0})
    if not cues or not clean_cuts or film_s <= 0.0:
        return cues
    limit = float(end_frame_s) if (end_frame_s is not None and 0.0 < float(end_frame_s) < film_s) else float(film_s)
    edges = [0.0, *sorted(c for c in clean_cuts if 0.0 < c < limit), limit]
    if len(edges) < 2:
        return cues

    shifted: list[dict] = []
    for i, cue in enumerate(cues):
        start = round(float(cue.get("start") or 0.0), 3)
        end = round(float(cue.get("end") or start), 3)
        if end <= start:
            shifted.append(cue)
            continue
        near = [c for c in clean_cuts if round(start - clear_s, 3) < round(c, 3) < round(end + clear_s, 3)]
        if not near:
            shifted.append(cue)
            continue

        length = end - start
        best = None
        for a, b in zip(edges, edges[1:]):
            lo = round(a + clear_s, 3) if a > 0.0 else a
            hi = round(b - clear_s, 3) if b < film_s else b
            avail = hi - lo
            if a >= end or b <= start or avail <= 0.05:
                continue
            room = min(length, avail)
            at = min(max(start, lo), hi - room)
            short = room < length - 1e-6
            rank = (short, -room if short else 0.0, abs(at - start))
            if best is None or rank < best[0]:
                best = (rank, round(at, 3), round(at + room, 3))

        if best is not None:
            _, new_s, new_e = best
            # It moves only as far as its neighbours leave room to read it. A word said across a cut stays where it is said.
            follows = float(cues[i + 1].get("start") or 0.0) if i + 1 < len(cues) else film_s
            before = float(shifted[-1]["end"]) if shifted else 0.0
            room_s, room_e = max(new_s, before), min(new_e, follows) if follows > start else new_e
            new_s, new_e = (room_s, room_e) if room_e - room_s >= min(0.3, length) - 1e-6 else (max(start, min(before, end - 0.05)), end)
            if new_e > new_s + 0.04:
                cue = {**cue, "start": new_s, "end": new_e, **({"words": _in_their_box(cue["words"], new_s, new_e)} if cue.get("words") else {})}
        shifted.append(cue)

    # Restore strict monotonic non-overlapping order without pushing any cue back across a cut.
    shifted.sort(key=lambda c: (float(c["start"]), float(c["end"])))
    for i in range(len(shifted) - 1):
        cur, nxt = shifted[i], shifted[i + 1]
        if float(cur["end"]) > float(nxt["start"]):
            mid = round(max(float(cur["start"]) + 0.05, float(nxt["start"])), 3)
            shifted[i] = {**cur, "end": mid}
            if float(shifted[i + 1]["start"]) < float(shifted[i]["end"]):
                shifted[i + 1] = {**nxt, "start": shifted[i]["end"], "end": max(float(nxt["end"]), round(shifted[i]["end"] + 0.05, 3))}
    return shifted


def _compile_captions(
    plan: dict,
    manner: dict,
    graphics: dict,
    *,
    width: int,
    height: int,
    safe: list[int],
    splits: list[tuple[float, float]] | None = None,
    hydrated_words: list[dict] | None = None,
    split_y: float | None = None,
    cut_times: list[float] | None = None,
    top_words: list[tuple[float, float]] = (),
) -> list[dict]:
    """The caption cues of a film with their look and place. `top_words` are the spans in which a hook or a
    title stands at the top: a caption that belongs there goes to the bottom of the safe box meanwhile."""
    cap_manner = manner["captions"]
    enabled = bool(plan.get("captions_enabled")) if "captions_enabled" in plan else bool(cap_manner["enabled"])
    if not enabled:
        return []

    max_words = int(cap_manner.get("words_per_block") or cap_manner.get("max_words") or 3)
    max_chars = int(plan.get("caption_max_chars") or (20 if width < height else 34))

    cap_cfg = plan.get("captions") if isinstance(plan.get("captions"), dict) else {}
    cap_list = (
        plan["captions"]
        if isinstance(plan.get("captions"), list)
        else (cap_cfg.get("cues") if isinstance(cap_cfg.get("cues"), list) else [])
    )

    word_list = hydrated_words if hydrated_words else (plan["words"] if isinstance(plan.get("words"), list) else [])
    if word_list:
        raw_cues = chunk_captions(word_list, max_words=max_words, max_chars=max_chars, cut_times=cut_times)
    elif cap_list:
        raw_cues = []
        for cue in cap_list:
            if not isinstance(cue, dict) or not str(cue.get("text") or "").strip():
                continue
            s = round(max(0.0, float(cue.get("start", 0.0))), 3)
            e = round(max(s, float(cue.get("end", s + 0.35))), 3)
            text, words = str(cue["text"]).strip(), list(cue.get("words") or ())
            if "*" in text:   # inline `*keyword*` marks stress their words
                text, words = _inline_stress(text, words)
            raw_cues.append({
                "text": text,
                "start": s,
                "end": e,
                "words": words,
                **{key: cue[key] for key in ("ground", "stress", "motion", "scrim", "role") if cue.get(key) is not None},
            })
        for i in range(len(raw_cues) - 1):
            if raw_cues[i]["end"] > raw_cues[i + 1]["start"]:
                raw_cues[i]["end"] = raw_cues[i + 1]["start"]
    else:
        return []

    short = min(width, height)
    floor_px = min_font_px(width, height)
    default_px = round((64 if width < height else 56) * short / 1080)
    requested_px = plan.get("caption_font_px")
    if requested_px is None:
        requested_px = (graphics.get("captions") or {}).get("font_px")
    font_px = max(floor_px, int(requested_px) if requested_px is not None else default_px)

    safe_l, safe_t, safe_r, safe_b = safe
    safe_h = max(1, safe_b - safe_t)
    box_h = min(safe_h, max(font_px, round(font_px * 1.6)))
    half_h = box_h // 2
    pos_mode = str(cap_manner.get("position") or "lower-safe").strip().lower()

    # where a scene that draws its own split puts the seam, as a share of the height, or as steps
    # [[seconds, share], ...] when the split moves: each caption sits on the seam in force at its start
    seam = plan.get("seam")
    steps = sorted(seam) if isinstance(seam, list) else [[0.0, seam]] if seam is not None else []
    pinned_y = cap_manner.get("center_y")
    on_seam = height > width and (
        ("seam" in pos_mode and pinned_y is None and (bool(splits) or bool(steps)))
        or (pinned_y is not None and bool(steps))
    )
    min_y, max_y = safe_t + half_h, safe_b - (box_h - half_h)
    center_x = round((safe_l + safe_r) / 2)

    default_seam_share = float(split_y) if split_y is not None else 0.40

    def position(start: float, end: float) -> dict:
        share = next((s for at, s in reversed(steps) if start >= float(at)), steps[0][1] if steps else default_seam_share)
        upper = pos_mode == "upper-safe" and not any(start < to and end > at for at, to in top_words)
        edge_y = safe_t + half_h + 10 if upper else safe_b - half_h - 10   # the top or the bottom of the safe box
        # Between two splits the person fills the frame, and the seam would run across the face: below the chin there.
        rides = on_seam and (bool(steps) or pinned_y is not None or any(a - 0.05 <= start < b for a, b in splits or ()))
        target = share if rides else pinned_y
        center_y = max(min_y, min(round(height * float(target)) if target is not None else edge_y, max_y))
        box_top = max(safe_t, center_y - half_h)
        anchor = ("lower-safe" if pos_mode == "upper-safe" and not upper else pos_mode) if pinned_y is None else ("seam" if on_seam else "center_y")
        return {"anchor": anchor, "x": center_x, "y": center_y, "box": [safe_l, box_top, safe_r, min(safe_b, box_top + box_h)]}

    gfx_caps = graphics.get("captions") if isinstance(graphics.get("captions"), dict) else {}
    default_ground = str(plan.get("caption_ground") or cap_cfg.get("ground") or gfx_caps.get("ground") or "box").strip().lower()
    if default_ground not in CAPTION_GROUNDS:
        raise Refused(
            fault("shape", "caption_ground", f"caption ground is one of: {', '.join(CAPTION_GROUNDS)}",
                  default_ground, f"Set `caption_ground` to one of: {', '.join(CAPTION_GROUNDS)}.",
                  allowed=list(CAPTION_GROUNDS))
        )
    default_stress = str(plan.get("caption_stress") or cap_cfg.get("stress") or gfx_caps.get("stress") or "chip").strip().lower()
    if default_stress not in CAPTION_STRESSES:
        raise Refused(
            fault("shape", "caption_stress", f"caption stress is one of: {', '.join(CAPTION_STRESSES)}",
                  default_stress, f"Set `caption_stress` to one of: {', '.join(CAPTION_STRESSES)}.",
                  allowed=list(CAPTION_STRESSES))
        )
    # how the words move; with none set, the renderer picks by ground (`editorial` with none, else `kinetic`)
    default_motion = str(plan.get("caption_motion") or cap_cfg.get("motion") or gfx_caps.get("motion") or "").strip().lower()

    def motion_of(asked: str, where: str) -> str:
        if asked and asked not in CAPTION_MOTIONS:
            raise Refused(
                fault("shape", where, f"caption motion is one of: {', '.join(CAPTION_MOTIONS)}",
                      asked, f"Set `{where.rsplit('.', 1)[-1]}` to one of: {', '.join(CAPTION_MOTIONS)}.",
                      allowed=list(CAPTION_MOTIONS))
            )
        return asked

    motion_of(default_motion, "caption_motion")

    raw_roles = (
        plan.get("caption_roles")
        if isinstance(plan.get("caption_roles"), dict)
        else (cap_cfg.get("roles") if isinstance(cap_cfg.get("roles"), dict) else (gfx_caps.get("roles") if isinstance(gfx_caps.get("roles"), dict) else {}))
    )
    role_styles: dict[str, dict] = {
        str(k).strip().upper(): dict(v)
        for k, v in raw_roles.items()
        if isinstance(k, str) and k.strip() and isinstance(v, dict)
    }

    compiled_cues: list[dict] = []
    cap_weight = int(plan.get("caption_weight") or cap_cfg.get("weight") or gfx_caps.get("weight") or 760)
    default_scrim = _normalize_shade_override(
        plan.get("caption_scrim")
        if plan.get("caption_scrim") is not None
        else (cap_cfg.get("scrim") if cap_cfg.get("scrim") is not None else gfx_caps.get("scrim")),
        "caption_scrim",
    )
    for cue in raw_cues:
        cue_role = str(cue.get("role") or "").strip().upper() or None
        rcfg = role_styles.get(cue_role, {}) if cue_role else {}
        cue_ground = str(cue.get("ground") or rcfg.get("ground") or default_ground).strip().lower()
        if cue_ground not in CAPTION_GROUNDS:
            raise Refused(
                fault("shape", "captions.ground", f"caption ground is one of: {', '.join(CAPTION_GROUNDS)}",
                      cue_ground, f"Set `ground` to one of: {', '.join(CAPTION_GROUNDS)}.",
                      allowed=list(CAPTION_GROUNDS))
            )
        cue_stress = str(cue.get("stress") or rcfg.get("stress") or default_stress).strip().lower()
        if cue_stress not in CAPTION_STRESSES:
            raise Refused(
                fault("shape", "captions.stress", f"caption stress is one of: {', '.join(CAPTION_STRESSES)}",
                      cue_stress, f"Set `stress` to one of: {', '.join(CAPTION_STRESSES)}.",
                      allowed=list(CAPTION_STRESSES))
            )
        cue_motion = motion_of(str(cue.get("motion") or rcfg.get("motion") or default_motion).strip().lower(), "captions.motion")
        raw_cue_scrim = cue.get("scrim") if cue.get("scrim") is not None else rcfg.get("scrim")
        cue_scrim = _normalize_shade_override(raw_cue_scrim, "captions.scrim") if raw_cue_scrim is not None else default_scrim
        role_style_out = {
            k: str(rcfg[k]).strip()
            for k in ("accent", "ink", "align")
            if isinstance(rcfg.get(k), str) and str(rcfg[k]).strip()
        }
        compiled_cues.append({
            "text": cue["text"],
            "start": cue["start"],
            "end": cue["end"],
            "words": cue.get("words", []),
            "font_px": font_px,
            "weight": cap_weight,
            "style": str(cap_manner.get("style") or "boxed-chip"),
            "ground": cue_ground,   # what stands behind the words
            "stress": cue_stress,   # how stressed words are emphasized
            **({"motion": cue_motion} if cue_motion else {}),   # how the words move
            **({"role": cue_role} if cue_role else {}),
            **({"role_style": role_style_out} if role_style_out else {}),
            **({"scrim": copy.deepcopy(cue_scrim)} if cue_scrim else {}),
            "position": position(cue["start"], cue["end"]),
        })
    return compiled_cues


def _compile_caption_region_track(
    ws: Workspace,
    spec: dict,
    *,
    avatar_source: str | None,
    visuals: list[dict],
    fps: int,
) -> dict | None:
    """Compile optional per-frame speaker head-tracking region track for captions (`null` hides cue)."""
    cap_cfg = spec.get("captions") if isinstance(spec.get("captions"), dict) else {}
    raw_track = spec.get("caption_region_track") if spec.get("caption_region_track") is not None else cap_cfg.get("region_track")
    track_fps = float(spec.get("caption_region_fps") or cap_cfg.get("region_fps") or fps or DEFAULT_FPS)
    anchor_pos = str(spec.get("caption_region_anchor") or cap_cfg.get("region_anchor") or "below").strip().lower()
    if anchor_pos not in ("below", "above"):
        anchor_pos = "below"

    if raw_track is not None:
        if not isinstance(raw_track, list) or not raw_track:
            raise Refused(fault(
                "shape", "edit.captions.region_track",
                "`region_track` must be a non-empty list of `[x, y, w, h]` normalized boxes or `null`",
                raw_track,
                "Provide normalized `[x, y, w, h]` entries in `[0, 1]` or `null` for occluded frames.",
            ))
        clean: list[list[float] | None] = []
        for i, entry in enumerate(raw_track):
            if entry is None:
                clean.append(None)
                continue
            if (
                not isinstance(entry, list)
                or len(entry) != 4
                or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in entry)
            ):
                raise Refused(fault(
                    "shape", f"edit.captions.region_track[{i}]",
                    "each non-null `region_track` entry must be `[x, y, w, h]` numbers",
                    entry,
                    "Pass four normalized numbers `[x, y, w, h]` or `null`.",
                ))
            clean.append([round(max(0.0, min(1.0, float(v))), 4) for v in entry])
        return {"fps": round(max(1.0, track_fps), 3), "anchor": anchor_pos, "regions": clean}

    want_head_track = bool(spec.get("caption_head_track") or cap_cfg.get("head_track"))
    if not want_head_track:
        return None
    src_rel = avatar_source or next((v.get("source") for v in visuals if v.get("kind") == "video" and v.get("source")), None)
    if not src_rel:
        return None
    try:
        src_path = ws.path(src_rel)
    except ValueError:
        return None
    if not src_path.is_file():
        return None
    regions = face.track_speaker_regions(src_path, fps=max(1, int(round(track_fps))))
    if not regions:
        return None
    return {"fps": round(max(1.0, track_fps), 3), "anchor": anchor_pos, "regions": regions}


def kit_sound_kinds() -> list[str]:
    """Return sorted unique base SFX kinds bundled in `kit/sounds/`."""
    return sorted({_KIT_SOUND_SUFFIX_RE.sub("", stem) for stem in data.sounds()})


def resolve_kit_sound(kind: str) -> tuple[str, Path] | None:
    """Deterministically resolve a bundled Kit SFX kind or exact take stem to `(stem, path)`.

    Matches an exact stem first, then the lowest naturally numbered take `<kind>-<n>`.
    """
    if not isinstance(kind, str):
        return None
    cleaned = kind.strip().lower()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        return None
    available = data.sounds()
    if cleaned in available:
        path = data.sound(cleaned)
        return (cleaned, path) if path is not None else None
    prefix = f"{cleaned}-"
    candidates = [stem for stem in available if stem.startswith(prefix)]
    if not candidates:
        return None

    def _sort_key(stem: str) -> tuple[int, int, str]:
        tail = stem[len(prefix):]
        return (0, int(tail), stem) if tail.isdigit() else (1, 0, stem)

    chosen = min(candidates, key=_sort_key)
    path = data.sound(chosen)
    return (chosen, path) if path is not None else None


def start_for_hit(hit_at: float, hit_s: float) -> dict:
    """Where a sound starts so that it hits at `hit_at`: its own lead-in of `hit_s` runs before that.
    `from_s` drops the part of the lead-in that would come before the film."""
    early = round(max(0.0, hit_s - hit_at), 3)
    return {"at": round(max(0.0, hit_at - hit_s), 3), "hit_at": round(hit_at, 3), "hit_s": round(hit_s, 3),
            **({"from_s": early} if early else {})}


def moved_sfx(cue: dict, move: Callable[[float], float]) -> dict:
    """A compiled sound on another clock, such as the film after a cut. A hit is moved by its hit."""
    if cue.get("hit_at") is None or cue.get("hit_s") is None:
        return {**cue, "at": move(float(cue.get("at") or 0.0))}
    rest = {key: value for key, value in cue.items() if key != "from_s"}
    return {**rest, **start_for_hit(move(float(cue["hit_at"])), float(cue["hit_s"]))}


@functools.lru_cache(maxsize=256)
def _measured_hit(path: Path, size: int, changed_ns: int) -> float | None:
    """`hit_point` of a file, read once for as long as the file stays as it is."""
    return audio_adapter.hit_point(path)


def _hit_s(path: Path | None, known: float | None) -> float:
    """How far into its file a sound hits: as given, else as measured. A file that is not made yet
    is measured when the film is built."""
    if known is not None:
        return float(known)
    try:
        if path is None or not path.is_file():
            return 0.0
        now = path.stat()
        return float(_measured_hit(path, now.st_size, now.st_mtime_ns) or 0.0)
    except (OSError, RuntimeError, ValueError):
        return 0.0


def _kit_hit_s(stem: str | None) -> float | None:
    """Where a sound of the Kit hits, as its catalog says."""
    return next((s["hit_s"] for s in data.sound_catalog() if s["name"] == stem), None) if stem else None


def _ends_before_its_hit(where: str, entry: dict, hit_s: float, lasts: float) -> dict:
    return fault("shape", where, f"This sound hits {hit_s:.3f} s into its file, and the cue ends it after {lasts:.3f} s, before the hit.",
                 entry, f"Let it last longer than {hit_s:.3f} s, or choose a sound that hits sooner.")


def validate_sfx_entries(
    raw_sfx: list,
    *,
    sfx_policy: str,
    field_prefix: str = "edit.audio.sfx",
) -> list[dict]:
    """Validate `sfx` entries against shape rules and Manner `sound.sfx_policy`."""
    errors: list[dict] = []
    policy = str(sfx_policy or catalog.DEFAULT_SFX_POLICY).strip().lower()
    for idx, entry in enumerate(raw_sfx or ()):
        where = f"{field_prefix}[{idx}]"
        if not isinstance(entry, dict):
            errors.append(
                fault("shape", where, "each SFX entry is an object", type(entry).__name__,
                      f"Write `{where}` as an object with `kind` or `file` and `at`.")
            )
            continue
        at = entry.get("at", entry.get("at_s", 0.0))
        if "at_s" in entry and entry["at_s"] != at:
            errors.append(fault("shape", f"{where}.at_s", "The two sound start times disagree.",
                                entry["at_s"], "Keep just one start time in seconds, at or at_s."))
        starts = [k for k in ("at", "at_s", "at_moment", "during_selection") if entry.get(k) is not None]
        hits = [k for k in ("hit_at", "hit_moment") if entry.get(k) is not None]
        if len(hits) > 1 or (hits and starts):
            errors.append(fault("shape", where, "A sound is placed once: by its start or by its hit.", [*hits, *starts],
                                "Keep hit_at (or hit_moment) to land the sound on that moment, or at to start its file there."))
        elif entry.get("hit_s") is not None and not hits:
            errors.append(fault("shape", f"{where}.hit_s", "hit_s says where a sound hits, and only a hit uses it.",
                                entry["hit_s"], "Time the sound with hit_at or hit_moment, or remove hit_s."))
        if hits:
            at = entry.get("hit_at", 0.0)
        bounds = [k for k in ("end_s", "duration_s", "max_duration_s") if entry.get(k) is not None]
        if len(bounds) > 1:
            errors.append(fault("shape", where, "A sound has one end time.", bounds,
                                "Use exactly one of end_s, duration_s or max_duration_s."))
        elif (isinstance(entry.get("end_s"), (int, float)) and isinstance(at, (int, float))
                and entry["end_s"] <= at):
            errors.append(fault("shape", f"{where}.end_s", "The sound must end after it starts.",
                                entry["end_s"], "Set end_s later than at."))
        has_file = isinstance(entry.get("file"), str) and bool(entry["file"].strip())
        has_kind = isinstance(entry.get("kind"), str) and bool(entry["kind"].strip())
        if hits:    # what the plan and the Kit already know. A file of the Account is measured when the film is compiled.
            stem = (resolve_kit_sound(entry["kind"]) or (None,))[0] if has_kind and not has_file else None
            known = entry["hit_s"] if entry.get("hit_s") is not None else _kit_hit_s(stem)
            lasts = entry.get("duration_s", entry.get("max_duration_s"))
            if isinstance(known, (int, float)) and isinstance(lasts, (int, float)) and lasts <= known:
                errors.append(_ends_before_its_hit(where, entry, float(known), float(lasts)))
        if not has_file and not has_kind:
            allowed = kit_sound_kinds()
            errors.append(
                fault("shape", where, "an SFX entry names either a workspace `file` or a bundled Kit `kind`",
                      entry,
                      f"Add `kind` (one of: {', '.join(allowed)}) or a workspace `file` path to `{where}`.")
            )
            continue
        if has_kind and not has_file:
            if policy in KIT_SFX_FORBIDDEN_POLICIES:
                errors.append(
                    fault("policy", where,
                          f"board Manner `sound.sfx_policy` is `{policy}`, which forbids kind-only Kit SFX",
                          entry["kind"],
                          f"Remove `{where}` (rely on preserved `native_audio` or an explicit diegetic `file`), "
                          "or patch the board's Manner `sound.sfx_policy` to `kit_allowed` or `minimal`.")
                )
            elif resolve_kit_sound(entry["kind"]) is None:
                allowed = kit_sound_kinds()
                errors.append(
                    fault("reference", f"{where}.kind",
                          "a kind-only SFX entry names a sound kind bundled in the Kit",
                          entry["kind"],
                          f"Set `{where}.kind` to one of: {', '.join(allowed)}; or supply an explicit workspace `file`.",
                          allowed=allowed)
                )
    return errors


def _compile_music_cues(
    ws: Workspace,
    run_id: str,
    raw_audio: dict,
    manifest_rows: dict[str, dict],
) -> list[dict] | None:
    """Validate and compile optional ordered `audio.music_cues`."""
    if "music_cues" not in raw_audio or raw_audio["music_cues"] is None:
        return None
    raw_cues = raw_audio["music_cues"]
    if (errors := shape.faults(
        raw_cues,
        {"type": "array", "items": files.MUSIC_CUE},
        field="audio.music_cues",
        what="audio.music_cues",
    )):
        raise Refused(*errors)
    if not raw_cues:
        return None

    compiled: list[tuple[float, int, dict]] = []
    for idx, cue in enumerate(raw_cues):
        raw_ref = str(cue["file"]).strip()
        row = manifest_rows.get(raw_ref)
        if not isinstance(row, dict):
            row = next((r for r in manifest_rows.values() if isinstance(r, dict) and r.get("file") == raw_ref), None)
        if isinstance(row, dict) and isinstance(row.get("file"), str) and row["file"].strip():
            raw_ref = row["file"]
        resolved_file = _safe_source(ws, raw_ref, run_id=run_id, field=f"audio.music_cues[{idx}].file")
        at_s = round(max(0.0, float(cue.get("at_s", 0.0))), 3)

        # derive `from_s` automatically from `land_lift_at_s` or `land_end_at_s` when `from_s` is omitted.
        resolved_from_s: float
        derived_meta: dict = {}
        if cue.get("from_s") is not None:
            resolved_from_s = round(max(0.0, float(cue["from_s"])), 3)
        elif cue.get("land_lift_at_s") is not None or cue.get("land_end_at_s") is not None:
            analysis = row.get("music_analysis") if isinstance(row, dict) and isinstance(row.get("music_analysis"), dict) else None
            if analysis is None and resolved_file:
                cand_path = ws.path(resolved_file)
                if cand_path.is_file():
                    try:
                        analysis = audio_adapter.analyze_music_structure(cand_path)
                    except Exception:
                        analysis = None
            resolved_from_s = 0.0
            if isinstance(analysis, dict):
                if cue.get("land_lift_at_s") is not None and analysis.get("lift_s") is not None:
                    land_lift = float(cue["land_lift_at_s"])
                    resolved_from_s = round(max(0.0, float(analysis["lift_s"]) - max(0.0, land_lift - at_s)), 3)
                    derived_meta["land_lift_at_s"] = round(land_lift, 3)
                elif cue.get("land_end_at_s") is not None and analysis.get("end_s") is not None:
                    land_end = float(cue["land_end_at_s"])
                    resolved_from_s = round(max(0.0, float(analysis["end_s"]) - max(0.0, land_end - at_s)), 3)
                    derived_meta["land_end_at_s"] = round(land_end, 3)
        else:
            resolved_from_s = 0.0

        entry = {
            "file": resolved_file,
            "from_s": resolved_from_s,
            "at_s": at_s,
            **derived_meta,
            **({"duration_s": round(float(cue["duration_s"]), 3)} if cue.get("duration_s") is not None else {}),
            "gain_db": round(float(cue.get("gain_db", 0.0)), 3),
            "fade_in_s": round(max(0.0, float(cue.get("fade_in_s", 0.0))), 3),
            "fade_out_s": round(max(0.0, float(cue.get("fade_out_s", 0.0))), 3),
        }
        compiled.append((at_s, idx, entry))
    compiled.sort(key=lambda pair: (pair[0], pair[1]))
    return [entry for _, _, entry in compiled]


def _compile_mix_automation(raw_audio: dict) -> list[dict] | None:
    """Validate and compile optional ordered `audio.mix_automation` gain windows."""
    if "mix_automation" not in raw_audio or raw_audio["mix_automation"] is None:
        return None
    raw_auto = raw_audio["mix_automation"]
    if (errors := shape.faults(
        raw_auto,
        {"type": "array", "items": files.MIX_AUTOMATION},
        field="audio.mix_automation",
        what="audio.mix_automation",
    )):
        raise Refused(*errors)
    if not raw_auto:
        return None

    compiled: list[dict] = []
    for idx, win in enumerate(raw_auto):
        start_s = round(float(win["start_s"]), 3)
        end_s = round(float(win["end_s"]), 3)
        if end_s <= start_s:
            raise Refused(
                fault("shape", f"audio.mix_automation[{idx}].end_s",
                      "mix_automation `end_s` must be greater than `start_s`",
                      end_s,
                      f"Set `audio.mix_automation[{idx}].end_s` greater than {start_s}.")
            )
        reason = str(win.get("reason") or "").strip()
        compiled.append({
            "stem": str(win["stem"]).strip().lower(),
            "start_s": start_s,
            "end_s": end_s,
            "attack_s": round(float(win.get("attack_s", DEFAULT_AUTOMATION_ATTACK_S)), 3),
            "release_s": round(float(win.get("release_s", DEFAULT_AUTOMATION_RELEASE_S)), 3),
            "gain_db": round(float(win["gain_db"]), 3),
            **({"reason": reason} if reason else {}),
        })
    compiled.sort(key=lambda w: (w["start_s"], w["end_s"], w["stem"]))
    return compiled


def _compile_native_audio(raw_audio: dict, sound: dict) -> dict | None:
    """Compile optional `audio.native_audio` settings, returning `None` when omitted and not preserved by Manner."""
    if "native_audio" not in raw_audio or raw_audio["native_audio"] is None:
        if str(sound.get("native_audio") or "").strip().lower() != "preserve":
            return None
        raw_native: dict = {"enabled": True}
    else:
        raw_native = raw_audio["native_audio"]
        if isinstance(raw_native, bool):
            raw_native = {"enabled": raw_native}
        if (errors := shape.faults(raw_native, files.NATIVE_AUDIO, field="audio.native_audio", what="audio.native_audio")):
            raise Refused(*errors)
    return {
        "enabled": bool(raw_native.get("enabled", True)),
        "gain_db": round(float(raw_native.get("gain_db", DEFAULT_NATIVE_GAIN_DB)), 3),
        "crossfade_s": round(float(raw_native.get("crossfade_s", DEFAULT_NATIVE_CROSSFADE_S)), 4),
        "duck_under_voice_db": round(float(raw_native.get("duck_under_voice_db", DEFAULT_NATIVE_DUCK_DB)), 3),
        "highpass_hz": round(float(raw_native.get("highpass_hz", DEFAULT_NATIVE_HIGHPASS_HZ)), 3),
    }


def _compile_audio(
    ws: Workspace,
    run_id: str,
    plan: dict,
    manifest_rows: dict[str, dict],
    manner: dict,
    visuals: list[dict],
    beats: list[dict],
    *,
    speech_file: str | None = None,
    resolved_anchors: dict | None = None,
    own_voice: str | None = None,
) -> dict:
    """`own_voice` is the recording that speaks in this film: its sound is the voice when nothing else is."""
    raw_audio = plan.get("audio") if isinstance(plan.get("audio"), dict) else {}
    sound = manner["sound"]

    voice_row = next((r for r in manifest_rows.values() if isinstance(r, dict) and r.get("job") == "voice"), None)
    explicit_voice_raw = raw_audio.get("voice_file")
    voice_raw = explicit_voice_raw if explicit_voice_raw is not None else (voice_row.get("file") if voice_row else own_voice)
    voice_file = _safe_source(ws, voice_raw, run_id=run_id, field="audio.voice_file")
    # when `edit.audio.voice_file` explicitly replaces the manifest voice take, measure that file's
    # real duration instead of inheriting the untrimmed manifest `voice_row["seconds"]`.
    voice_seconds: float | None = None
    if (explicit_voice_raw is not None or voice_row is None) and voice_file:
        vf_path = ws.path(voice_file)
        if vf_path.is_file():
            try:
                blob = vf_path.read_bytes()
                measured_vf = media.measure_audio(blob) if media.audio(blob[:16]) else None
                if measured_vf and measured_vf.get("seconds"):
                    voice_seconds = round(float(measured_vf["seconds"]), 3)
            except OSError:
                pass
            if voice_seconds is None:
                try:
                    probed = audio_adapter.probe_duration(vf_path)
                    if probed and probed > 0:
                        voice_seconds = round(float(probed), 3)
                except Exception:
                    pass
    if voice_seconds is None:
        voice_seconds = (
            round(float(voice_row["seconds"]), 3)
            if isinstance(voice_row, dict) and isinstance(voice_row.get("seconds"), (int, float)) and float(voice_row["seconds"]) > 0
            else None
        )

    music_cues = _compile_music_cues(ws, run_id, raw_audio, manifest_rows)
    mix_automation = _compile_mix_automation(raw_audio)

    music_raw = raw_audio.get("music_file")
    if music_raw is None and not music_cues:
        music_row = next((r for r in manifest_rows.values() if isinstance(r, dict) and r.get("job") == "music"), None)
        music_raw = music_row.get("file") if music_row else None
    music_file = _safe_source(ws, music_raw, run_id=run_id, field="audio.music_file")
    mix_file = _safe_source(ws, raw_audio.get("mix_file"), run_id=run_id, field="audio.mix_file")

    raw_sfx = raw_audio.get("sfx")
    sfx_list: list[dict] = []
    if raw_sfx is not None:
        if (sfx_shape_errors := shape.faults(
            raw_sfx,
            {"type": "array", "items": files.SFX_ENTRY},
            field="audio.sfx",
            what="audio.sfx",
        )):
            raise Refused(*sfx_shape_errors)
        sfx_policy = str(sound.get("sfx_policy") or catalog.DEFAULT_SFX_POLICY).strip().lower()
        if (sfx_errors := validate_sfx_entries(raw_sfx, sfx_policy=sfx_policy, field_prefix="audio.sfx")):
            raise Refused(*sfx_errors)
        for idx, entry in enumerate(raw_sfx):
            has_file = isinstance(entry.get("file"), str) and bool(entry["file"].strip())
            anc_at, anc_ref = anchors.resolve_instant(entry, resolved_anchors)
            if anc_ref and anc_ref.startswith("missing_"):
                kind_lbl, miss_name = anc_ref.split(":", 1)
                raise Refused(fault(
                    "reference", f"audio.sfx[{idx}]",
                    f"SFX entry references undeclared semantic anchor `{miss_name}` ({kind_lbl})",
                    miss_name,
                    f"Declare `{miss_name}` in `edit.script` or set explicit `at` seconds.",
                ))
            on_hit = entry.get("hit_at") is not None or entry.get("hit_moment") is not None
            if anc_at is None and entry.get("hit_moment") is not None:
                raise Refused(fault("reference", f"audio.sfx[{idx}].hit_moment", "The sound hits on a moment that is not spoken in this film or chapter.",
                                    entry["hit_moment"], "Mark the moment in the words that are spoken here, or give its second with `hit_at`."))
            start = entry.get("hit_at") if entry.get("hit_at") is not None else entry.get("at", entry.get("at_s", 0.0))
            at_s = anc_at if anc_at is not None else round(max(0.0, float(start)), 3)
            sfx_file = kit_stem = kit_path = None
            if has_file:
                sfx_file = _safe_source(ws, entry["file"], run_id=run_id, field=f"audio.sfx[{idx}].file")
            else:
                resolved = resolve_kit_sound(str(entry["kind"]))
                assert resolved is not None
                kit_stem, kit_path = resolved
            placed: dict = {"at": at_s}
            if on_hit:
                known = entry.get("hit_s") if entry.get("hit_s") is not None else _kit_hit_s(kit_stem)
                own_path = kit_path or (ws.path(sfx_file) if sfx_file else None)
                length = audio_adapter.probe_duration(own_path) if entry.get("hit_s") is not None and own_path else None
                if length is not None and float(entry["hit_s"]) >= length:
                    raise Refused(fault("shape", f"audio.sfx[{idx}].hit_s", f"This sound lasts {length:.3f} s, so it cannot hit after that.",
                                        entry["hit_s"], "Give a second inside the sound, or leave hit_s out and it is measured."))
                placed = start_for_hit(at_s, _hit_s(own_path, known))
            duration = entry.get("duration_s", entry.get("max_duration_s"))
            if entry.get("end_s") is not None:
                duration = round(float(entry["end_s"]) - at_s + placed.get("hit_s", 0.0), 3)
                if duration < 0.01:
                    raise Refused(fault("shape", f"audio.sfx[{idx}].end_s",
                                        "A sound must last at least 0.01 seconds after its resolved start.",
                                        entry["end_s"], "Use duration_s or a later end_s."))
            if on_hit and duration is not None and float(duration) <= placed["hit_s"]:
                raise Refused(_ends_before_its_hit(f"audio.sfx[{idx}]", entry, placed["hit_s"], float(duration)))
            extras = {
                **({"anchor": anc_ref} if anc_ref else {}),
                **({"duration_s": round(float(duration), 3)} if duration is not None else {}),
                **({"fade_out_s": round(float(entry["fade_out_s"]), 4)} if entry.get("fade_out_s") is not None else {}),
                **({"gain_db": round(float(entry["gain_db"]), 3)} if entry.get("gain_db") is not None else {}),
            }
            if has_file:
                sfx_list.append({
                    "kind": str(entry.get("kind") or "sfx"),
                    **placed,
                    "file": sfx_file,
                    **extras,
                })
            else:
                sfx_list.append({
                    "kind": str(entry["kind"]).strip().lower(),
                    **placed,
                    "kit_sound": kit_stem,
                    "file": f"kit/sounds/{kit_stem}.wav",
                    "sha256": files.sha256(kit_path),
                    **extras,
                })
        sfx_list.sort(key=lambda s: (s["at"], s["kind"], s.get("file") or ""))

    if raw_audio.get("hook_end_s") is not None:
        hook_end_s = round(max(0.0, float(raw_audio["hook_end_s"])), 3)
    else:
        hook_beat = next((b for b in beats if b["device"] == "hook"), None)
        if hook_beat:
            hook_end_s = hook_beat["end"]
        elif visuals:
            hook_end_s = round(min(visuals[0]["end"], 4.0), 3)
        else:
            hook_end_s = 0.0

    native_audio = _compile_native_audio(raw_audio, sound)
    keep_takes = raw_audio.get("keep_takes") or plan.get("keep_takes") or ()
    extra_audio: dict = {}
    if raw_audio.get("lra") is not None:
        raw_lra = raw_audio["lra"]
        if isinstance(raw_lra, bool) or not isinstance(raw_lra, (int, float)) or not (1.0 <= float(raw_lra) <= 20.0):
            raise Refused(
                fault("shape", "audio.lra", "audio `lra` target lies in [1.0, 20.0] LU",
                      raw_lra, "Set `audio.lra` to a number between 1.0 and 20.0 (e.g. 15.0 for dynamic ambient films).")
            )
        extra_audio["lra"] = round(float(raw_lra), 2)
    if raw_audio.get("linear_master") is not None:
        extra_audio["linear_master"] = bool(raw_audio["linear_master"])
    return {
        "voice_file": voice_file,
        "music_file": music_file,
        **({"music_in_s": round(max(0.0, float(raw_audio["music_in_s"])), 3)} if raw_audio.get("music_in_s") else {}),
        **({"music_cues": music_cues} if music_cues else {}),
        **({"mix_automation": mix_automation} if mix_automation else {}),
        **({"mix_file": mix_file} if mix_file else {}),
        **({"speech_file": speech_file} if speech_file else {}),
        **({"voice_seconds": voice_seconds} if voice_seconds is not None else {}),
        **({"native_audio": native_audio} if native_audio is not None else {}),
        "sfx": sfx_list,
        "target_lufs": float(raw_audio.get("target_lufs") if raw_audio.get("target_lufs") is not None else sound["master_lufs"]),
        "music_duck_db": float(raw_audio.get("music_duck_db") if raw_audio.get("music_duck_db") is not None else sound["duck_db"]),
        "hook_end_s": hook_end_s,
        "align_drop": bool(raw_audio.get("align_drop", True)),
        "clean_voice": bool(raw_audio.get("clean_voice", True)),
        **extra_audio,
        **(
            {
                "tight_cut": True,
                "pause_max_s": float(
                    raw_audio.get("pause_max_s")
                    if raw_audio.get("pause_max_s") is not None
                    else (plan.get("pause_max_s") if plan.get("pause_max_s") is not None else manner["pacing"]["pause_max_s"])
                ),
                **({"keep_takes": [round(float(t), 3) for t in keep_takes]} if keep_takes else {}),
            }
            if (plan.get("tight_cut") or raw_audio.get("tight_cut"))
            else {}
        ),
    }


def _compile_grade(plan: dict) -> dict | None:
    """Validate and normalize optional lightweight tonal `edit.grade` (strictly zero grain/noise)."""
    raw = plan.get("grade")
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise Refused(
            fault("shape", "edit.grade", "edit.grade is an object with contrast, saturation, warmth, vignette",
                  raw, "Provide `edit.grade` as a mapping of tonal numbers (no grain or noise).")
        )
    unknown = [k for k in raw if k not in GRADE_DEFAULTS]
    if unknown:
        raise Refused(
            fault("shape", f"edit.grade.{unknown[0]}",
                  f"edit.grade accepts only lightweight tonal keys ({', '.join(GRADE_DEFAULTS)}); no grain or noise",
                  unknown[0], f"Use only keys from: {', '.join(GRADE_DEFAULTS)}.",
                  allowed=list(GRADE_DEFAULTS))
        )
    out: dict[str, float] = {}
    for key, default in GRADE_DEFAULTS.items():
        val = raw.get(key, default)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            raise Refused(
                fault("shape", f"edit.grade.{key}", f"edit.grade.{key} is a finite number",
                      val, f"Set `edit.grade.{key}` to a number within {_GRADE_BOUNDS[key]}.")
            )
        fval = float(val)
        lo, hi = _GRADE_BOUNDS[key]
        if fval < lo or fval > hi:
            raise Refused(
                fault("shape", f"edit.grade.{key}", f"edit.grade.{key} lies in [{lo}, {hi}]",
                      fval, f"Set `edit.grade.{key}` between {lo} and {hi}.")
            )
        out[key] = round(fval, 4)
    return out


def _compile_split_y(spec: dict, manner: dict, graphics: dict) -> float | None:
    """Resolve and validate optional vertical split seam share `split_y` in `[0.30, 0.70]`."""
    raw = spec.get("split_y")
    where = "edit.split_y"
    if raw is None:
        raw = manner.get("split_y")
        where = "manner.split_y"
    if raw is None:
        raw = graphics.get("split_y")
        where = "graphics.split_y"
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
        raise Refused(
            fault("shape", where, f"`{where}` is a float share of frame height in [{SPLIT_Y_MIN}, {SPLIT_Y_MAX}]",
                  raw, f"Set `{where}` to a number between {SPLIT_Y_MIN} and {SPLIT_Y_MAX} (for example 0.56).")
        )
    val = float(raw)
    if val < SPLIT_Y_MIN or val > SPLIT_Y_MAX:
        raise Refused(
            fault("shape", where, f"`{where}` lies in [{SPLIT_Y_MIN}, {SPLIT_Y_MAX}]",
                  val, f"Set `{where}` between {SPLIT_Y_MIN} and {SPLIT_Y_MAX} (for example 0.56).")
        )
    return round(val, 4)


def fade_black_end_span(timeline: dict) -> tuple[float, float] | None:
    """Return `(start_s, end_s)` when `end_card` is enabled with `mode == "fade_black"` and has
    a visible logo or headline layer, else `None`.

    Used by verification so intended dark closing holds with branding/copy are not flagged as
    unintended black gaps while truly empty dark screens still fail.
    """
    if not isinstance(timeline, dict):
        return None
    tracks = timeline.get("tracks") if isinstance(timeline.get("tracks"), dict) else {}
    end_card = tracks.get("end_card") if isinstance(tracks.get("end_card"), dict) else timeline.get("end_card")
    if not isinstance(end_card, dict) or not end_card.get("enabled"):
        return None
    mode = str(end_card.get("mode") or "").strip().lower()
    if mode != "fade_black":
        return None
    has_logo = bool(str(end_card.get("logo_file") or end_card.get("logo") or "").strip())
    has_headline = bool(str(end_card.get("headline") or "").strip())
    if not (has_logo or has_headline):
        return None
    start_s = max(0.0, float(end_card.get("start", end_card.get("t0", 0.0))))
    dur_s = max(0.0, float(end_card.get("duration_s", end_card.get("duration", 0.0))))
    tl_end = max(0.0, float(timeline.get("duration_s") or timeline.get("duration") or 0.0))
    if end_card.get("t1") is not None:
        ec_end = float(end_card["t1"])
    elif dur_s > 0.0:
        ec_end = start_s + dur_s
    else:
        ec_end = tl_end
    end_s = max(ec_end, tl_end) if tl_end > start_s else ec_end
    if end_s <= start_s:
        return None
    return (round(start_s, 3), round(end_s, 3))


END_CARD_POINTS = 3   # the most promise lines that a sheet draws


def _card_lines(raw: dict, field: str) -> list[str]:
    held = raw.get(field)
    return [text for line in ([held] if isinstance(held, str) else held if isinstance(held, (list, tuple)) else ())
            if (text := str(line).strip())]


def end_card_points(raw: dict) -> list[str]:
    """The promise lines of a closing card, under either name that a plan gives them."""
    lines = _card_lines(raw, "bullets")
    return [*lines, *(line for line in _card_lines(raw, "points") if line not in lines)]


def end_card_left_out(raw: dict, mode: str) -> list[str]:
    """The lines that a plan writes on its closing card and that this mode does not draw, as they are written.

    A sheet draws the headline, the ask, up to three points and the address. Every other mode is a
    quiet closing by design: one line and the address, or one ask and the address on the pill."""
    points = end_card_points(raw)
    if mode == "sheet":
        return [*points[END_CARD_POINTS:], *_card_lines(raw, "sub")]
    pill = mode == "clean_action_pill"
    asks = _card_lines(raw, "cta")
    return [*(_card_lines(raw, "headline") if pill and asks else []), *([] if pill else asks), *points, *_card_lines(raw, "sub")]


def _compile_end_card(
    ws: Workspace,
    run_id: str,
    board_id: str,
    plan: dict,
    talk_end_s: float,
    *,
    board_end_frame: str | None = None,
    board_end_frame_shade: dict | None = None,
    board_end_frame_placement: str | None = None,
    board_end_frame_logo_px: int | None = None,
) -> dict:
    raw = plan.get("end_card")
    if not isinstance(raw, dict) or raw.get("enabled") is False:
        return {
            "enabled": False,
            "mode": "none",
            "sheet": False,
            "start": round(talk_end_s, 3),
            "duration_s": 0.0,
            "push_s": 0.0,
            "logo_file": None,
            "headline": "",
            "cta": "",
            "bullets": [],
            "url": "",
        }

    if raw.get("mode") is not None:
        raw_mode = raw["mode"]
        if not isinstance(raw_mode, str) or raw_mode.strip() not in catalog.END_FRAME_MODES:
            raise Refused(
                fault("shape", "end_card.mode", f"end_card.mode is one of: {', '.join(catalog.END_FRAME_MODES)}",
                      raw_mode, f"Set `end_card.mode` to one of: {', '.join(catalog.END_FRAME_MODES)}.",
                      allowed=list(catalog.END_FRAME_MODES))
            )
        mode = raw_mode.strip()
    elif "sheet" in raw and raw["sheet"] is not None:
        mode = "sheet" if bool(raw["sheet"]) else "minimal_overlay"
    else:
        mode = board_end_frame if board_end_frame in catalog.END_FRAME_MODES else catalog.DEFAULT_END_FRAME

    duration_s = round(max(0.5, float(raw.get("duration_s", DEFAULT_END_CARD_S))), 3)
    push_s = round(min(duration_s, max(0.1, float(raw.get("push_s", DEFAULT_END_PUSH_S)))), 3)
    fade_s = round(min(duration_s, max(0.1, float(raw.get("fade_s", DEFAULT_END_FADE_S)))), 3)

    logo_file: str | None = None
    if isinstance(raw.get("logo_asset"), str) and raw["logo_asset"].strip():
        asset = files.asset(ws, board_id, raw["logo_asset"].strip())
        if asset and files.exact(asset):
            logo_file = ws.rel(files.exact_file(ws, board_id, asset))
    elif raw.get("logo_file") is not None:
        logo_file = _safe_source(ws, raw["logo_file"], run_id=run_id, field="end_card.logo_file")
    elif "logo_file" not in raw and "logo_asset" not in raw and raw.get("logo") is not False:
        # Auto-hydrate a kept exact logo asset on the board when `end_card` omits explicit logo fields.
        try:
            aids = files.asset_ids(ws, board_id)
        except (Refused, OSError, ValueError):
            aids = []
        logo_candidates = [a for a in aids if a == "logo"] + [a for a in aids if a != "logo" and "logo" in a]
        for cand_id in logo_candidates:
            cand = files.asset(ws, board_id, cand_id)
            if cand and files.exact(cand):
                logo_file = ws.rel(files.exact_file(ws, board_id, cand))
                break

    sheet = mode == "sheet"
    extends_film = mode in ("sheet", "fade_black", "kinetic_poster_close")
    bullets = [sentence_case_label(line) for line in end_card_points(raw)[:END_CARD_POINTS]] if sheet else []
    cta = sentence_case_label(str(raw.get("cta") or "")) if mode in ("sheet", "clean_action_pill") else ""
    anchor = str(raw.get("anchor") or "").strip().lower()
    if anchor not in ("top", "bottom", "center", "split_top_bottom"):
        anchor = ""
    raw_logo_pct = raw.get("logo_max_w_pct")
    logo_max_w_pct = (
        round(min(0.85, max(0.2, float(raw_logo_pct))), 3)
        if isinstance(raw_logo_pct, (int, float)) and not isinstance(raw_logo_pct, bool)
        else None
    )
    raw_placement = raw.get("placement") if raw.get("placement") is not None else raw.get("position")
    placement: str | None = None
    if raw_placement is not None:
        if not isinstance(raw_placement, str) or raw_placement.strip().lower() not in END_CARD_PLACEMENTS:
            raise Refused(
                fault("shape", "end_card.placement",
                      f"end_card.placement is one of: {', '.join(END_CARD_PLACEMENTS)}",
                      raw_placement,
                      f"Set `end_card.placement` to one of: {', '.join(END_CARD_PLACEMENTS)}.",
                      allowed=list(END_CARD_PLACEMENTS))
            )
        placement = raw_placement.strip().lower()
    elif board_end_frame_placement in END_CARD_PLACEMENTS:
        placement = board_end_frame_placement

    raw_logo_px = raw.get("logo_px")
    logo_px: int | None = None
    if raw_logo_px is not None:
        if isinstance(raw_logo_px, bool) or not isinstance(raw_logo_px, (int, float)) or not math.isfinite(float(raw_logo_px)):
            raise Refused(
                fault("shape", "end_card.logo_px", "end_card.logo_px is a number of pixels in [24, 480]",
                      raw_logo_px, "Set `end_card.logo_px` to an integer pixel height between 24 and 480.")
            )
        f_lp = float(raw_logo_px)
        if not (24.0 <= f_lp <= 480.0):
            raise Refused(
                fault("shape", "end_card.logo_px", "end_card.logo_px lies in [24, 480]",
                      f_lp, "Set `end_card.logo_px` between 24 and 480.")
            )
        logo_px = int(round(f_lp))
    elif board_end_frame_logo_px is not None:
        logo_px = int(board_end_frame_logo_px)

    shade = (
        _normalize_shade_override(raw["shade"], "end_card.shade")
        if raw.get("shade") is not None
        else copy.deepcopy(board_end_frame_shade)
    )
    raw_fb = raw.get("face_boxes")
    face_boxes = [copy.deepcopy(b) for b in raw_fb] if isinstance(raw_fb, list) and raw_fb else None
    return {
        "enabled": True,
        "mode": mode,
        "sheet": sheet,
        "start": round(talk_end_s if extends_film else max(0.0, talk_end_s - duration_s), 3),
        "duration_s": duration_s,
        "push_s": push_s,
        **({"fade_s": fade_s} if mode in ("fade_black", "kinetic_poster_close", "depth_reveal_close") else {}),
        **({"anchor": anchor} if anchor else {}),
        **({"placement": placement} if placement else {}),
        **({"logo_px": logo_px} if logo_px is not None else {}),
        **({"logo_max_w_pct": logo_max_w_pct} if logo_max_w_pct is not None else {}),
        **({"shade": shade} if shade else {}),
        **({"face_boxes": face_boxes} if face_boxes else {}),
        "logo_file": logo_file,
        "headline": sentence_case_label(str(raw.get("headline") or "")),
        "cta": cta,
        "bullets": bullets,
        "url": str(raw.get("url") or "").strip(),
    }


def _positive_fps(raw) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    val = float(raw)
    return round(val, 3) if math.isfinite(val) and val > 0.0 else None


def _measure_presenter_fps(
    ws: Workspace,
    run_id: str,
    *,
    raw_pres: dict,
    resolved_pres_row: dict | None,
    avatar_source: str | None,
    spec: dict,
    rows_map: dict,
) -> tuple[float | None, str | None]:
    """Resolve measured presenter take FPS from `presenter` metadata, manifest rows, or probed video."""
    direct = _positive_fps(raw_pres.get("fps"))
    if direct is not None:
        return direct, str(avatar_source or raw_pres.get("item") or "presenter")
    if isinstance(resolved_pres_row, dict):
        row_fps = _positive_fps(resolved_pres_row.get("fps"))
        if row_fps is not None:
            return row_fps, str(avatar_source or resolved_pres_row.get("item") or resolved_pres_row.get("file") or "presenter")

    pres_ids = {
        str(it["id"])
        for it in (spec.get("items") or ())
        if isinstance(it, dict) and it.get("job") == "presenter" and it.get("id")
    }
    for pid in sorted(pres_ids):
        row = rows_map.get(pid)
        if isinstance(row, dict):
            row_fps = _positive_fps(row.get("fps"))
            if row_fps is not None:
                return row_fps, str(avatar_source or row.get("file") or pid)

    candidates: list[str] = [avatar_source] if avatar_source else []
    for seg in (spec.get("visuals") or ()) if isinstance(spec.get("visuals"), list) else ():
        if not isinstance(seg, dict):
            continue
        seg_kind = str(seg.get("kind") or "").strip().lower()
        seg_ref = str(seg.get("item") or seg.get("id") or "").strip()
        if seg_kind != "presenter" and seg_ref not in pres_ids:
            continue
        seg_fps = _positive_fps(seg.get("fps"))
        if seg_fps is not None:
            return seg_fps, str(seg.get("source") or seg_ref or "presenter")
        seg_row = rows_map.get(seg_ref) if seg_ref else None
        if isinstance(seg_row, dict):
            row_fps = _positive_fps(seg_row.get("fps"))
            if row_fps is not None:
                return row_fps, str(seg_row.get("file") or seg_ref)
        raw_seg_src = seg.get("source") if seg.get("source") is not None else (seg_row.get("file") if isinstance(seg_row, dict) else None)
        if raw_seg_src:
            try:
                safe_seg = _safe_source(ws, raw_seg_src, run_id=run_id, field="presenter.source")
            except Refused:
                safe_seg = None
            if safe_seg and safe_seg not in candidates:
                candidates.append(safe_seg)

    for cand in candidates:
        try:
            cand_path = ws.path(cand)
        except ValueError:
            continue
        if not cand_path.is_file():
            continue
        try:
            info = video_engine.probe_video(cand_path)
        except Exception:
            info = None
        probed_fps = _positive_fps((info or {}).get("fps")) if isinstance(info, dict) else None
        if probed_fps is not None:
            return probed_fps, cand

    return None, avatar_source


def _longer(raw: object) -> dict[str, float]:
    """`edit.longer`: the seconds by which a scene lasts longer, or shorter below zero, by the id of its beat (`core/lengths.py`)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(by, (int, float)) and not isinstance(by, bool) and math.isfinite(by) for by in raw.values()):
        raise Refused(fault("shape", "edit.longer", "`longer` gives seconds by the id of a beat", raw, "Write for example `{\"open\": 0.5, \"price\": -0.5}`."))
    return {str(name): round(float(by), 2) for name, by in raw.items() if by}


def compile_timeline(
    ws: Workspace,
    run_id: str,
    *,
    plan: dict,
    manifest_rows: dict[str, dict],
    account: dict | None = None,
    size_record: dict,
    packs_root: Path | None = None,
    spoken: dict | None = None,
    speaking: tuple[dict, dict[str, dict]] | None = None,
) -> dict:
    """Compile a deterministic `timeline.json` dict for one video output size. `spoken` holds the moments
    and selections of a voice that runs over the whole episode, on the clock of this one chapter. `speaking` is
    the plan and the manifest rows whose items may speak here, when they are not those of `plan`: a chapter names only its clips."""
    if not isinstance(plan, dict) or not isinstance(plan.get("board"), str) or not plan["board"]:
        raise Refused(fault("shape", "plan.board", "plan names its board id", plan.get("board") if isinstance(plan, dict) else None,
                            "Provide a valid plan dict with `board`."))
    if not isinstance(size_record, dict) or not isinstance(size_record.get("px"), list) or len(size_record["px"]) != 2:
        raise Refused(fault("shape", "size_record.px", "size_record provides [width, height] in pixels",
                            size_record.get("px") if isinstance(size_record, dict) else None,
                            "Pass a valid size record from `core.frames.size(...)`."))

    width, height = int(size_record["px"][0]), int(size_record["px"][1])
    if width < 1 or height < 1:
        raise Refused(fault("shape", "size_record.px", "canvas dimensions are positive integers",
                            size_record["px"], "Provide positive [width, height] pixels."))

    safe = [int(v) for v in (size_record.get("safe") or [0, 0, width, height])]
    if len(safe) != 4 or not (0 <= safe[0] < safe[2] <= width and 0 <= safe[1] < safe[3] <= height):
        raise Refused(fault("shape", "size_record.safe", "safe box lies inside canvas [left, top, right, bottom]",
                            safe, "Provide a valid `safe` box inside `px`."))
    raw_vstage = size_record.get("visual_stage")
    visual_stage = (
        [int(v) for v in raw_vstage]
        if isinstance(raw_vstage, list) and len(raw_vstage) == 4
        and 0 <= int(raw_vstage[0]) < int(raw_vstage[2]) <= width
        and 0 <= int(raw_vstage[1]) < int(raw_vstage[3]) <= height
        else list(safe)
    )

    edit_block = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    spec = {
        **plan,
        **{k: v for k, v in edit_block.items() if k not in ("version", "kind", "format", "board", "sizes", "items")},
    }
    board_id = plan["board"]
    fmt = str(plan.get("format") or "")
    has_explicit_fps = ("fps" in edit_block and edit_block["fps"] is not None) or ("fps" in plan and plan["fps"] is not None)
    fps = int(spec.get("fps") or size_record.get("fps") or DEFAULT_FPS)
    shape_str = str(size_record.get("shape") or _ratio_str(width, height))
    covered = copy.deepcopy(size_record.get("covered") or [])
    min_cap = int(size_record.get("min_cap") or max(1, round(min(width, height) * 0.0204)))

    canvas = {
        "width": width,
        "height": height,
        "fps": fps,
        "shape": shape_str,
        "safe": safe,
        "visual_stage": visual_stage,
        "covered": covered,
        "min_cap": min_cap,
    }
    if (shutter := motion_blur_degrees(spec.get("motion_blur"))):
        canvas["motion_blur"] = shutter

    graphics = load_graphics_look(ws, board_id)
    manner = load_manner(ws, board_id)
    split_y = _compile_split_y(spec, manner, graphics)
    if split_y is not None:
        canvas["split_y"] = split_y
    script_parts: list[str] = [
        str(plan.get("language") or ""),
        str((account or {}).get("language") or ""),
    ]
    for cap in (spec.get("captions") or ()):
        if isinstance(cap, dict) and cap.get("text"):
            script_parts.append(str(cap["text"]))
    for w in (spec.get("words") or ()):
        if isinstance(w, dict) and (w.get("word") or w.get("text")):
            script_parts.append(str(w.get("word") or w.get("text")))
    end_c = spec.get("end_card") if isinstance(spec.get("end_card"), dict) else {}
    if end_c.get("headline"):
        script_parts.append(str(end_c["headline"]))
    resolved_fonts = _resolve_shelf_fonts(
        ws, (graphics.get("captions") or {}).get("font"), script_sample=" ".join(p for p in script_parts if p), own=graphics.get("font"),
    )

    rows_map = manifest_rows if isinstance(manifest_rows, dict) else {}

    acc = account if isinstance(account, dict) else {}
    raw_pres = spec.get("presenter") if isinstance(spec.get("presenter"), dict) else {}
    override_pm = str(spec.get("presenter_mode") or raw_pres.get("mode") or "").strip()
    valid_pms = ("real_person", "virtual_figure", "faceless_narrator", "footage_only")
    if override_pm and override_pm not in valid_pms:
        raise Refused(
            fault("shape", "edit.presenter_mode", "presenter_mode is one of the supported modes", override_pm,
                  f"Use one of: {', '.join(valid_pms)}.", allowed=list(valid_pms))
        )
    presenter_mode = override_pm or str(acc.get("presenter_mode") or "footage_only")
    pres_item_id = raw_pres.get("item") if isinstance(raw_pres.get("item"), str) else None
    raw_avatar = (
        raw_pres.get("source")
        or raw_pres.get("file")
        or spec.get("avatar_file")
        or spec.get("avatar")
    )
    resolved_pres_row = None
    if pres_item_id and isinstance(rows_map.get(pres_item_id), dict):
        resolved_pres_row = rows_map[pres_item_id]
        if not raw_avatar:
            raw_avatar = resolved_pres_row.get("file")
    if resolved_pres_row is None:
        auto_pres_row = next(
            (
                r for r in rows_map.values()
                if isinstance(r, dict) and r.get("job") == "presenter"
                and (not raw_avatar or r.get("file") == raw_avatar)
            ),
            None,
        ) or (
            next(
                (r for r in rows_map.values() if isinstance(r, dict) and r.get("job") == "presenter" and r.get("file")),
                None,
            )
            if not raw_avatar
            else None
        )
        if auto_pres_row is not None:
            resolved_pres_row = auto_pres_row
            if not raw_avatar:
                raw_avatar = auto_pres_row.get("file")
    presenter_seconds = (
        round(float(resolved_pres_row["seconds"]), 3)
        if isinstance(resolved_pres_row, dict)
        and isinstance(resolved_pres_row.get("seconds"), (int, float))
        and float(resolved_pres_row["seconds"]) > 0
        else None
    )
    avatar_source = _safe_source(ws, raw_avatar, run_id=run_id, field="presenter.source")
    pres_fps, pres_fps_label = _measure_presenter_fps(
        ws,
        run_id,
        raw_pres=raw_pres,
        resolved_pres_row=resolved_pres_row,
        avatar_source=avatar_source,
        spec=spec,
        rows_map=rows_map,
    )
    fps_warnings: list[str] = []
    if has_explicit_fps:
        if pres_fps is not None and abs(float(fps) - float(pres_fps)) >= 0.5:
            fps_warnings.append(
                f"Film `edit.fps` is set to {fps} fps while presenter take `{pres_fps_label or 'presenter'}` "
                f"measures {pres_fps:g} fps: rendering at {fps} fps will repeat or drop frames on the talking head. "
                f"Omit `edit.fps` or set `edit.fps: {max(1, int(round(pres_fps)))}`."
            )
    elif pres_fps is not None:
        fps = max(1, int(round(pres_fps)))
        canvas["fps"] = fps
    explicit_pres_layout = str(raw_pres.get("layout") or spec.get("presenter_layout") or "").strip().lower()
    if explicit_pres_layout:
        presenter_layout = explicit_pres_layout
    elif width >= height and (avatar_source or presenter_mode in ("real_person", "virtual_figure")):
        presenter_layout = "avatar-right"
    elif height > width and (avatar_source or presenter_mode in ("real_person", "virtual_figure")):
        presenter_layout = "split-top"
    else:
        presenter_layout = "none"
    presenter_matte = _safe_source(ws, raw_pres.get("matte"), run_id=run_id, field="presenter.matte")
    # hash presenter source bytes so re-encoding a take under the same filename invalidates timeline/chapter caches
    presenter_sha = raw_pres.get("sha256")
    if avatar_source and not presenter_sha:
        try:
            pres_path = ws.path(avatar_source)
            if pres_path.is_file():
                presenter_sha = files.sha256(pres_path)
        except (OSError, ValueError):
            presenter_sha = None
    presenter = {
        "mode": presenter_mode,
        "layout": presenter_layout,
        "eye_band": [EYE_BAND[0], EYE_BAND[1]],
        "voice": copy.deepcopy(acc["voice"]) if isinstance(acc.get("voice"), dict) else {"strategy": "none"},
        **({"source": avatar_source} if avatar_source else {}),
        **({"matte": presenter_matte} if presenter_matte else {}),
        **({"sha256": presenter_sha} if avatar_source and presenter_sha else {}),
        **({"offset_s": round(float(raw_pres["offset_s"]), 3)} if raw_pres.get("offset_s") else {}),
        **({"framing": _presenter_framing(spec["framing"])} if spec.get("framing") else {}),
        **({"split_y": split_y} if split_y is not None else {}),
    }

    trim_cuts: list[dict] = []
    raw_trims = spec.get("trims")
    late_s = float(presenter.get("offset_s") or 0.0)
    if (late_s and not raw_trims and avatar_source and resolved_pres_row is None and "sync_to_voice" not in spec
            and _named_voice(ws, run_id, spec, rows_map) in (None, avatar_source) and (lasts := _media_seconds(ws, avatar_source))):
        # A film (not a chapter, whose voice runs under the whole episode) that starts late in a recording
        # keeps the rest of it: picture, sound and words.
        raw_trims = [{"source": avatar_source, "in_s": late_s, "out_s": lasts}]
        presenter.pop("offset_s")
    if isinstance(raw_trims, list) and raw_trims:
        resolved_trims: list[dict] = []
        for idx, entry in enumerate(raw_trims):
            if not isinstance(entry, dict):
                continue
            raw_src = str(entry.get("source") or "").strip()
            row = rows_map.get(raw_src)
            named = row.get("file") if isinstance(row, dict) and row.get("file") else raw_src
            src = _safe_source(ws, named, run_id=run_id, field=f"trims[{idx}].source")
            if not src:
                continue
            lasts = _media_seconds(ws, src)
            end = float(entry.get("out_s") or 0.0)
            resolved_trims.append({**entry, "source": src, **({"out_s": lasts} if lasts and lasts < end < lasts + 0.6 else {})})
        if resolved_trims:
            trim_cuts = build_trim_cuts(resolved_trims, fps=fps)

    # Resolve speech words & Semantic Anchors BEFORE beats, visuals, captions, and audio (ADR-0014)
    voice_row_dur = next(
        (
            float(r["seconds"]) for r in rows_map.values()
            if isinstance(r, dict) and r.get("job") == "voice"
            and isinstance(r.get("seconds"), (int, float)) and float(r["seconds"]) > 0
        ),
        None,
    )
    fallback_dur = presenter_seconds or voice_row_dur or (float(spec["talk_s"]) if spec.get("talk_s") else None)
    has_explicit_visuals = bool(spec.get("visuals") or spec.get("footage"))
    # A take that a model made, or the joined parts of a presenter, come with a voice track of their own.
    filmed = resolved_pres_row is None and not spec.get("talk_s")

    def lay(marks: dict, files_: set[str]) -> list[dict]:
        if trim_cuts and not has_explicit_visuals:
            return []
        mounted = [{"placement": "", "start": 0.0, "end": 0.0, "media": beat.get("media")} for beat in spec.get("beats") or () if isinstance(beat, dict)]
        return _compile_visuals(ws, run_id, spec, rows_map, manner, mounted, is_vertical=height > width, presenter_mode=presenter_mode,
                                resolved_anchors=marks, speaking=files_, waits=True)

    voices = _voices(
        ws, run_id, spec, rows_map, plan=speaking[0] if speaking else spec, plan_rows=speaking[1] if speaking else rows_map, lay=lay, trim_cuts=trim_cuts,
        native=bool((_compile_native_audio(spec.get("audio") if isinstance(spec.get("audio"), dict) else {}, manner["sound"]) or {}).get("enabled")),
        recording=avatar_source if filmed else None, offset_s=float(presenter.get("offset_s") or 0.0),
    )
    if voices:
        speech_words, speech_file, resolved_anchors = voices["words"], voices["speech_file"], voices["anchors"]
        rows_map = {name: row for name, row in rows_map.items() if name not in voices["muted"]}
    else:
        speech_words, speech_file, resolved_anchors = _resolve_speech_and_anchors(
            ws, run_id, spec, rows_map, trim_cuts=trim_cuts, fallback_duration_s=fallback_dur,
        )
    resolved_anchors = resolved_anchors or spoken

    beats = [_with_scene(ws, run_id, beat) for beat in _compile_beats(spec, resolved_anchors=resolved_anchors)]

    raw_audio_spec = spec.get("audio") if isinstance(spec.get("audio"), dict) else {}
    if trim_cuts and avatar_source and any(c["source"] == avatar_source for c in trim_cuts):
        presenter["trims"] = trim_cuts
    visuals = [] if (trim_cuts and not has_explicit_visuals) else _compile_visuals(
        ws,
        run_id,
        spec,
        rows_map,
        manner,
        beats,
        is_vertical=(height > width),
        presenter_mode=presenter_mode,
        resolved_anchors=resolved_anchors,
        speaking=voices["files"] if voices else None,
    )
    if filmed and avatar_source:
        presenter["filmed"] = True   # the person's own recording: `render verify` cannot ask for another take
    if presenter.get("filmed") and presenter_layout == "avatar-right" and not explicit_pres_layout and not spec.get("framing"):
        whole = spec.get("sync_to_voice", True)   # a chapter ends with what is in it, and the recording goes on
        lasts = (sum(float(c["duration_s"]) for c in trim_cuts) or (whole and _media_seconds(ws, avatar_source))
                 or max((float(x["end"]) for x in (*visuals, *beats, *speech_words)), default=0.0))
        presenter.update(_filling_the_frame(ws, avatar_source, [*visuals, *beats], lasts))
    clips_speak = bool(voices and voices["shown"] and not trim_cuts and not (filmed and avatar_source))   # each clip has its own sound
    recording, own_voice, recording_warnings = ([], None, []) if clips_speak else _recording(
        ws, run_id, spec, rows_map, visuals, beats, trim_cuts=trim_cuts, presenter_source=avatar_source,
        filmed=filmed, presenter_s=presenter_seconds, offset_s=float(presenter.get("offset_s") or 0.0),
        reads=bool(speech_file), native=bool((_compile_native_audio(raw_audio_spec, manner["sound"]) or {}).get("enabled")),
    )
    # A 16:9 or 1:1 film draws the presenter from `presenter.source`. A tall one draws only what is on
    # the visuals track, so there the recording goes on it, under the visuals that the plan names.
    named_voice = _safe_source(ws, raw_audio_spec.get("voice_file"), run_id=run_id, field="audio.voice_file")
    sources = {c["source"] for c in recording}
    stands_alone = not visuals or (filmed and (bool(own_voice) or named_voice in sources or avatar_source in sources))
    if (recording and stands_alone and (height > width or avatar_source not in sources)
            and _showing(recording, visuals, beats, trimmed=bool(trim_cuts)) in ("nowhere", "in step")):
        visuals = _with_recording(
            recording, visuals, beats, prefix="trim" if trim_cuts else "recording",
            beside_stage=height > width and presenter_mode in ("real_person", "virtual_figure"),
            off=[(s["start"], s["end"]) for s in presenter.get("framing") or () if s["presenter"] == "off"],
        )
    splits = [(float(v["start"]), float(v["end"])) for v in visuals if _extract_shape(v) == "split"]
    cap_enabled = bool(spec.get("captions_enabled")) if "captions_enabled" in spec else bool(manner["captions"]["enabled"])
    has_hand_captions = isinstance(spec.get("captions"), list) and any(
        isinstance(c, dict) and str(c.get("text") or "").strip() for c in spec["captions"]
    )
    has_explicit_words = isinstance(spec.get("words"), list) and bool(spec["words"])
    has_speech_row = any(isinstance(r, dict) and r.get("job") == "speech" for r in rows_map.values()) or bool(speech_file)
    caption_warnings: list[str] = []
    if cap_enabled and has_hand_captions:
        if has_explicit_words:
            caption_warnings.append(
                "Both `edit.words` and `edit.captions` are provided: `edit.words` takes precedence and "
                "hand-written `edit.captions` cues are ignored."
            )
        elif speech_words or has_speech_row:
            caption_warnings.append(
                "Hydrated `speech` transcript words take precedence over `edit.captions`, so hand-written "
                "`edit.captions` cues are ignored. Remove the `speech` source or target `edit.words` "
                "(using `group` / `block` for phrase grouping)."
            )
    # Where a talking recording was cut, the picture hardly changes: the captions run on over it.
    runs_on = {v["start"] for before, v in zip(visuals, visuals[1:]) if (own_voice or named_voice in sources) and v.get("recording") and before.get("recording")
               and v["source"] == before["source"] and abs(before["end"] - v["start"]) < 0.02
               and _extract_shape(v) == _extract_shape(before)}
    planned_cuts_raw: set[float] = (
        {round(v["start"], 3) for v in visuals if v["start"] > 0.0 and v["start"] not in runs_on}
        | _project_measured_cuts(visuals, rows_map)
    )
    for b in beats:
        is_vis_b = bool(b.get("scene") or b.get("needs_html") or b.get("placement") in (STAGE_PLACEMENTS | COVER_PLACEMENTS))
        if not is_vis_b:
            continue
        if b["start"] > 0.0:
            planned_cuts_raw.add(round(b["start"], 3))
        if b["end"] > 0.0:
            planned_cuts_raw.add(round(b["end"], 3))
    for span in presenter.get("framing") or ():
        if isinstance(span, dict):
            for edge in (span.get("start"), span.get("end")):
                if isinstance(edge, (int, float)) and float(edge) > 0.0:
                    planned_cuts_raw.add(round(float(edge), 3))
    planned_cuts_for_caps = sorted(planned_cuts_raw)
    captions = _compile_captions(
        spec, manner, graphics, width=width, height=height, safe=safe,
        splits=splits, hydrated_words=speech_words, split_y=split_y,
        cut_times=planned_cuts_for_caps or None,
        top_words=[(b["start"], b["end"]) for b in beats if b.get("placement") in TOP_PLACEMENTS],
    )
    caption_region_track = _compile_caption_region_track(
        ws, spec, avatar_source=avatar_source, visuals=visuals, fps=fps,
    )
    audio = _compile_audio(
        ws, run_id, spec, rows_map, manner, visuals, beats,
        speech_file=speech_file, resolved_anchors=resolved_anchors, own_voice=own_voice,
    )
    if voices:
        whose = {path: part["id"] for part in voices["parts"] if part["id"] in voices["shown"] for path in part["files"]}
        for v in visuals:
            if v.get("source") in whose and not v.get("audio_mute") and v.get("kind") not in ("image", "still"):
                v["spoken_part"] = whose[v["source"]]
            elif voices["own_sound"]:
                v["audio_mute"] = True      # only the clips in which somebody speaks are heard: this one may be a street
        if voices["own_sound"] and whose:
            audio["native_audio"] = _compile_native_audio({"native_audio": True}, manner["sound"])
    named_parts = recording
    recording = _settle_recording(
        recording, visuals, beats, audio, trimmed=bool(trim_cuts), filmed_presenter=filmed and bool(avatar_source),
        warnings=recording_warnings,
    )

    trim_total_s = round(sum(float(c["duration_s"]) for c in trim_cuts), 3) if trim_cuts else None
    voice_end = (
        [trim_total_s]
        if (trim_total_s is not None and trim_total_s > 0.0 and any(c["source"] in (avatar_source, audio.get("voice_file")) for c in trim_cuts))
        else ([audio["voice_seconds"]] if (audio.get("voice_seconds") and spec.get("sync_to_voice", True)) else [])
    )
    presenter_end = [trim_total_s] if (trim_total_s is not None and avatar_source and presenter.get("trims")) else (
        [presenter_seconds] if presenter_seconds is not None else []
    )
    talk_end_s = round(
        max(
            [0.0]
            + [v["end"] for v in visuals]
            + [b["end"] for b in beats]
            + [c["end"] for c in captions]
            + voice_end
            + presenter_end
        ),
        3,
    )
    late: list[str] = []
    if spec.get("talk_s"):   # the length of the talk that the presenter's parts give: nothing may lengthen it
        talk_end_s = round(float(spec["talk_s"]), 3)
        late = [f"`{one['id']}` ends at {one['end']:.2f} s, after the talk ends at {talk_end_s:.2f} s: it is cut there"
                for one in [*visuals, *beats] if one["end"] > talk_end_s + 0.05]
    end_card = _compile_end_card(
        ws, run_id, board_id, spec, talk_end_s,
        board_end_frame=graphics.get("end_frame"),
        board_end_frame_shade=graphics.get("end_frame_shade"),
        board_end_frame_placement=graphics.get("end_frame_placement"),
        board_end_frame_logo_px=graphics.get("end_frame_logo_px"),
    )
    extends_film = end_card["enabled"] and end_card.get("mode") in ("sheet", "fade_black", "kinetic_poster_close")
    duration_s = round(talk_end_s + (end_card["duration_s"] if extends_film else 0.0), 3)
    grade = _compile_grade(spec)
    surface = str(spec.get("surface") or graphics.get("surface") or "dark").strip().lower()
    if surface not in ("light", "dark"):
        surface = "dark"

    caps_need_html = any(
        c.get("stress") == "joined-box" or bool(c.get("role_style"))
        for c in captions
    ) or bool(caption_region_track)
    film_joins = joins.compile_joins(spec.get("joins"), resolved_anchors=resolved_anchors)
    needs_html = (width >= height) or any(b["needs_html"] for b in beats) or caps_need_html or bool(film_joins)

    aspect_warnings = check_aspect_alignment(ws, board_id, plan, packs_root=packs_root)
    if not aspect_warnings and not plan.get("sizes"):
        size_label = str(size_record.get("name") or f"{width}x{height}")
        aspect_warnings = check_aspect_alignment(ws, board_id, {**plan, "sizes": [size_label]}, packs_root=packs_root)

    raw_cuts: set[float] = (
        {round(v["start"], 3) for v in visuals if v["start"] > 0.0 and v["start"] not in runs_on}
        | _project_measured_cuts(visuals, rows_map)
    )
    if extends_film and talk_end_s > 0.0:
        raw_cuts.add(round(talk_end_s, 3))
    # include scene/stage beat transitions and presenter framing moves
    # (merging timestamps within 0.3 s) so cut strips & caption-cut checks cover scene-led films.
    for b in beats:
        is_visual_beat = bool(b.get("scene") or b.get("needs_html") or b.get("placement") in (STAGE_PLACEMENTS | COVER_PLACEMENTS))
        if not is_visual_beat:
            continue
        if 0.0 < b["start"] < talk_end_s:
            raw_cuts.add(round(b["start"], 3))
        if 0.0 < b["end"] < talk_end_s:
            raw_cuts.add(round(b["end"], 3))
    for span in presenter.get("framing") or ():
        if not isinstance(span, dict):
            continue
        for edge in (span.get("start"), span.get("end")):
            if isinstance(edge, (int, float)) and 0.0 < float(edge) < talk_end_s:
                raw_cuts.add(round(float(edge), 3))
    late = [*late, *joins.off_cut(film_joins, sorted(raw_cuts))]
    cut_times: list[float] = []
    for t in sorted(raw_cuts):
        if not cut_times or (t - cut_times[-1]) >= 0.3:
            cut_times.append(t)

    # Final deterministic cut-clearance pass over ALL compiled captions (word-chunked and
    # hand-authored) using the complete cut list including `end_card["start"]` so rendered films
    # never carry captions across known cuts unless explicitly opted out.
    if captions and not spec.get("captions_allow_cut_crossing"):
        end_frame_start = float(end_card["start"]) if end_card.get("enabled") else None
        all_cap_cuts = sorted({
            *cut_times,
            *([round(end_frame_start, 3)] if end_frame_start is not None and 0.0 < end_frame_start < duration_s else []),
        })
        if all_cap_cuts:
            captions = _shift_captions_clear_of_cuts(
                captions,
                all_cap_cuts,
                film_s=duration_s,
                end_frame_s=end_frame_start,
                clear_s=0.2,
            )

    missing_visual_sources = [v["id"] for v in visuals if not v.get("source") and v.get("unresolved_item")]
    diagnostics = {
        "shape_hold_warnings": check_shape_holds(visuals, min_hold_s=DEFAULT_HOLD_SHAPE_S) + late,
        "empty_stage_gaps": check_empty_stage(visuals, beats, max_empty_s=MAX_EMPTY_STAGE_S),
        "missing_visual_sources": missing_visual_sources,
        "aspect_warnings": aspect_warnings,
        "fps_warnings": fps_warnings,
        "caption_warnings": caption_warnings,
        **({"recording_warnings": recording_warnings} if recording_warnings else {}),
        **({"speech_warnings": voices["warnings"]} if voices and voices["warnings"] else {}),
        "beat_count": len(beats),
        "cut_times": cut_times,
    }

    cap_scrim_cfg = (graphics.get("captions") or {}).get("scrim")
    ef_shade_cfg = graphics.get("end_frame_shade")
    gfx_overrides: dict = {}
    if cap_scrim_cfg:
        gfx_overrides["captions"] = {"scrim": copy.deepcopy(cap_scrim_cfg)}
    if ef_shade_cfg:
        gfx_overrides["end_frame"] = {"shade": copy.deepcopy(ef_shade_cfg)}

    body = {
        "version": TIMELINE_VERSION,
        "run_id": run_id,
        "board_id": board_id,
        "format": fmt,
        "canvas": canvas,
        "colours": graphics["colours"],
        "surface": surface,
        **({"ground_luma": graphics["ground_luma"]} if graphics.get("ground_luma") is not None else {}),
        **({"split_y": split_y} if split_y is not None else {}),
        **({"graphics": gfx_overrides} if gfx_overrides else {}),
        "fonts": resolved_fonts,
        "manner": manner,
        "presenter": presenter,
        "tracks": {
            "visuals": visuals,
            "beats": beats,
            "captions": captions,
            "audio": audio,
            "end_card": end_card,
            **({"joins": film_joins} if film_joins else {}),
            **({"caption_region_track": caption_region_track} if caption_region_track else {}),
            **({"trims": trim_cuts} if trim_cuts else {}),
        },
        **({"recording": recording, "spoken_source": _spoken_source(ws, run_id, spec, rows_map, recording)} if recording else
           {"recording_uncut": named_parts} if named_parts and filmed else {}),
        **({"anchors": resolved_anchors} if resolved_anchors else {}),
        **({"spoken_parts": {part["id"]: {k: part[k] for k in ("files", "transcript", "seconds")} for part in voices["parts"]}} if voices else {}),
        **({"grade": grade} if grade is not None else {}),
        **({"longer": longer} if (longer := _longer(spec.get("longer"))) else {}),
        "duration_s": duration_s,
        "needs_html": needs_html,
        "grain": False,
        "diagnostics": diagnostics,
    }
    # Include content SHA-256 of referenced local media/audio files in the timeline digest so editing
    # a voice/music/SFX/visual/scene file in place always invalidates stale rendered MP4 caches.
    media_hashes: dict[str, str] = {}
    candidate_rels: list[str] = []
    for k in ("voice_file", "music_file", "mix_file", "speech_file"):
        if isinstance(audio.get(k), str) and audio[k]:
            candidate_rels.append(audio[k])
    for cue in audio.get("music_cues") or ():
        if isinstance(cue, dict) and isinstance(cue.get("file"), str) and cue["file"]:
            candidate_rels.append(cue["file"])
    for sfx_e in audio.get("sfx") or ():
        if isinstance(sfx_e, dict) and isinstance(sfx_e.get("file"), str) and sfx_e["file"]:
            candidate_rels.append(sfx_e["file"])
    for vis in (*visuals, *trim_cuts):
        if isinstance(vis, dict) and isinstance(vis.get("source"), str) and vis["source"]:
            candidate_rels.append(vis["source"])
    for rel_m in sorted(set(candidate_rels)):
        try:
            mp = ws.path(rel_m)
            if mp.is_file():
                media_hashes[rel_m] = files.sha256(mp)
        except (OSError, ValueError):
            pass
    # A film of the person's own recording is made again when an update cuts or places recordings another way.
    cut_by = {"recordings_cut_by": CUT_BY} if recording or (named_parts and filmed) else {}
    digest_input = {"body": body, "media_hashes": media_hashes, **cut_by} if media_hashes or cut_by else body
    return {**body, "digest": files.digest(digest_input)}


# --- 8a. The person's own recording: one picture with one sound ------------------------------------
#
# A clip in which somebody talks is on the film as one thing. Its parts say which seconds of which file
# are in the film, and where: `[{source, src_in, src_out, at, duration_s}]`. `core/recording` cuts the
# picture and the sound by the same list, so the lips stay on the voice.


def _recording(
    ws: Workspace, run_id: str, spec: dict, rows: dict[str, dict], visuals: list[dict], beats: list[dict], *,
    trim_cuts: list[dict], presenter_source: str | None, filmed: bool, presenter_s: float | None,
    offset_s: float, reads: bool, native: bool,
) -> tuple[list[dict], str | None, list[str]]:
    """The recording's parts in film time, the file whose sound is the voice when the plan names none,
    and what a person should know about it.

    `filmed` is false for a Presenter Take that a model made: its voice is a track of its own, which was
    cut before the take was made, so it is only shown here. `reads` says that the plan has a transcript.
    Footage that nobody reads is never taken for a voice: it may be a street.
    """
    raw_audio = spec.get("audio") if isinstance(spec.get("audio"), dict) else {}
    named = _safe_source(ws, raw_audio.get("voice_file"), run_id=run_id, field="audio.voice_file")
    other_voice = bool(named or raw_audio.get("mix_file")) or any(
        isinstance(r, dict) and r.get("job") == "voice" for r in rows.values())
    warnings: list[str] = []

    def whole(source: str, seconds: float | None, start: float = 0.0) -> list[dict]:
        length = seconds or _media_seconds(ws, source)
        if not length or length <= start:
            return []
        return [{"source": source, "src_in": round(start, 4), "src_out": round(length, 4), "at": 0.0,
                 "duration_s": round(length - start, 4), "crossfade_s": 0.015}]

    if trim_cuts:
        parts = trim_cuts
        speaks = presenter_source if any(c["source"] == presenter_source for c in parts) else (
            _read_clip(ws, run_id, spec, rows) or parts[0]["source"])
        if speaks != presenter_source and (native or not reads):
            if not (native or other_voice) and _has_sound(ws, speaks):
                warnings.append(
                    f"The sound of `{speaks}` is not in the film. When somebody talks in it, name it in "
                    "`edit.presenter.source` or `edit.audio.voice_file`, or add a `speech` item that reads it."
                )
            return parts, None, warnings
        if speaks not in {c["source"] for c in parts}:
            return parts, None, warnings
    elif presenter_source:
        parts = whole(presenter_source, presenter_s, offset_s)
        # Shots that the plan cut by hand out of the clip are not the clip: its sound would not fit them.
        speaks = presenter_source if filmed and _showing(parts, visuals, beats, trimmed=False) != "by hand" else None
    else:
        speaks = named or _read_clip(ws, run_id, spec, rows)
        parts = whole(speaks, None) if speaks and any(v.get("source") == speaks for v in visuals) else []
        shown = [float(v["end"]) for v in visuals if _in_step(v, parts, trimmed=False)]
        if not shown or (native and not named):
            return [], None, warnings
        if not named:   # only the seconds that are on the screen are heard
            parts = [{**parts[0], "src_out": round(min(parts[0]["src_out"], max(shown)), 4),
                      "duration_s": round(min(parts[0]["duration_s"], max(shown)), 4)}]
    if not parts or other_voice or not speaks or not _has_sound(ws, speaks):
        return parts, None, warnings
    return parts, speaks, warnings


def _spoken_source(ws: Workspace, run_id: str, spec: dict, rows: dict[str, dict], parts: list[dict]) -> str | None:
    """Which of several trimmed files the transcript is of; None when there is one file, or no way to tell."""
    sources = {c["source"] for c in parts}
    if len(sources) < 2:
        return None
    pres = spec.get("presenter") if isinstance(spec.get("presenter"), dict) else {}
    raw_audio = spec.get("audio") if isinstance(spec.get("audio"), dict) else {}
    told = [_read_clip(ws, run_id, spec, rows)] + [
        _safe_source(ws, raw, run_id=run_id) for raw in (pres.get("source") or pres.get("file"), raw_audio.get("voice_file"))]
    return next((s for s in told if s in sources), None)


def _named_voice(ws: Workspace, run_id: str, spec: dict, rows: dict[str, dict]) -> str | None:
    """The voice that the plan names or that was made for it; None when it has none."""
    raw_audio = spec.get("audio") if isinstance(spec.get("audio"), dict) else {}
    made = next((r.get("file") for r in rows.values() if isinstance(r, dict) and r.get("job") == "voice"), None)
    return _safe_source(ws, raw_audio.get("voice_file") or raw_audio.get("mix_file") or made, run_id=run_id, field="audio.voice_file")


def _filling_the_frame(ws: Workspace, source: str, shown: list[dict], lasts: float) -> dict:
    """The framing of a wide recording in a wide film: it fills the frame, and moves into the card only while something
    of `shown` is beside it: whatever is not beside it would lie behind it. A generated presenter stands in the card all along; a person's own wide shot has no reason to."""
    clip = footage.shown(ws.path(source))
    if not clip or clip["width"] < clip["height"] * 1.2:
        return {}
    beside = sorted((float(x["start"]), float(x["end"])) for x in shown)
    spans, at = [], 0.0
    for start, end in [*beside, (lasts, lasts)]:
        if start - at >= DEFAULT_HOLD_SHAPE_S:
            spans.append({"start": round(at, 3), "end": round(start, 3), "presenter": "full"})
        at = max(at, end)
    return {"framing": spans} if spans else {}


def _read_clip(ws: Workspace, run_id: str, spec: dict, rows: dict[str, dict]) -> str | None:
    """The clip that a `speech` item reads: the one in which somebody talks."""
    for item in spec.get("items") or ():
        if isinstance(item, dict) and item.get("job") == "speech":
            source = (rows.get(str(item.get("ref"))) or {}).get("file") or item.get("source")
            return _safe_source(ws, source, run_id=run_id, field="speech.source")
    return None


def _settle_recording(
    parts: list[dict], visuals: list[dict], beats: list[dict], audio: dict, *,
    trimmed: bool, filmed_presenter: bool, warnings: list[str],
) -> list[dict]:
    """The recording that the build cuts, once the voice is known; empty when there is nothing to cut.

    Each visual that shows the recording in step with its own sound is marked `recording`, and gives no
    second copy of that sound beside the voice.
    """
    own = bool(parts) and audio.get("voice_file") in {c["source"] for c in parts}
    tight = bool(audio.get("tight_cut"))
    if own and tight and (showing := _showing(parts, visuals, beats, trimmed=trimmed)) in ("in a scene", "by hand"):
        warnings.append(
            f"`tight_cut` left the recording as it is, because the film shows it {showing}, where the picture cannot follow "
            "the cuts. Name it in `edit.presenter.source` and leave it out of the visuals and scenes, or cut it with `edit.trims`."
        )
        audio.pop("tight_cut")
        tight = False
    for v in visuals:
        if own and _in_step(v, parts, trimmed=trimmed):
            v["recording"] = True
        if own and v.get("recording"):
            v["audio_mute"] = True
    if tight and filmed_presenter and not own and not audio.get("mix_file"):
        warnings.append(
            "`tight_cut` left the presenter as it is: the voice is a file of its own, and cutting one without the "
            "other would part the lips from the words. For a recording that you filmed, leave `edit.audio.voice_file` "
            "out: its own sound is the voice, and both are cut together."
        )
    return parts if trimmed or (own and tight) else []


def _in_step(visual: dict, parts: list[dict], *, trimmed: bool) -> bool:
    """A visual that shows the recording at the seconds that are heard: its picture belongs to that sound.
    With `trims`, one that names the trimmed file and no `in_s` means the recording as it was trimmed."""
    if visual.get("kind") not in ("video", "presenter") or "speed" in visual:
        return False
    in_s, start = float(visual.get("in_s") or 0.0), float(visual["start"])
    for part in parts:
        if visual.get("source") != part["source"]:
            continue
        if trimmed and not in_s:
            return True
        if (-0.05 <= start - float(part["at"]) < float(part["duration_s"])
                and abs(in_s - (float(part["src_in"]) + start - float(part["at"]))) <= 0.05):
            return True
    return False


def _showing(parts: list[dict], visuals: list[dict], beats: list[dict], *, trimmed: bool) -> str:
    """How the plan itself puts the recording on the screen: `nowhere`, `in step` with its sound, `in a scene` that
    mounts the file, or `by hand`, as shots that start at other seconds than the sound does."""
    sources = {c["source"] for c in parts}
    media = [m.get("file") if isinstance(m, dict) else m for b in beats for m in b.get("media") or ()]
    if any(isinstance(m, str) and Path(m).name in {Path(s).name for s in sources} for m in media):
        return "in a scene"
    shots = [v for v in visuals if v.get("source") in sources]
    if not shots:
        return "nowhere"
    return "in step" if all(_in_step(v, parts, trimmed=trimmed) for v in shots) else "by hand"


def _with_recording(
    parts: list[dict], visuals: list[dict], beats: list[dict], *,
    prefix: str, beside_stage: bool, off: list[tuple[float, float]],
) -> list[dict]:
    """The visuals with the recording in every moment that none of them fills. Where a beat takes the stage of a
    tall film, the recording moves to the split band, as a presenter does."""
    busy = [(v["start"], v["end"]) for v in visuals] + list(off)
    stage = [(b["start"], b["end"]) for b in beats if b["placement"] in STAGE_PLACEMENTS] if beside_stage else []
    none = {"kind": "none", "duration_s": 0.0}
    out: list[dict] = []
    for part in parts:
        t0, t1 = float(part["at"]), float(part["at"]) + float(part["duration_s"])
        edges = sorted({t0, t1, *(round(t, 4) for span in (*busy, *stage) for t in span if t0 < t < t1)})
        open_shot: dict | None = None
        for a, b in zip(edges, edges[1:]):
            mid = (a + b) / 2.0
            if b - a < 0.034 or any(s <= mid < e for s, e in busy):   # under a frame, or another picture is there
                open_shot = None
                continue
            shape = "split" if any(s <= mid < e for s, e in stage) else "full"
            src_in = float(part["src_in"]) + a - t0
            if open_shot is None or open_shot["framing"]["shape"] != shape:
                open_shot = {
                    "id": f"{prefix}-{len(out) + 1}", "kind": "video", "source": part["source"], "recording": True,
                    "start": round(a, 3), "in_s": round(src_in, 3), "framing": {"shape": shape}, "camera": "static",
                    "transition_in": dict(none), "transition_out": dict(none),
                }
                out.append(open_shot)
            open_shot["end"] = round(b, 3)
            open_shot["duration_s"] = round(b - open_shot["start"], 3)
    return sorted([*visuals, *out], key=lambda v: v["start"])


def show_cut_recording(
    ws: Workspace, plan: dict, tl: dict, *, picture: str, picture_sha256: str, voice: str | None, seconds: float,
    warnings: list[str],
) -> dict:
    """The timeline on the recording as it was cut. The new file runs at the film's own seconds, so a visual that
    shows it starts in it where it starts in the film. Neighbours that only the old cuts parted are one shot; a
    punch-in keeps its own."""
    def look(v: dict) -> dict:
        return {k: x for k, x in v.items() if k not in ("id", "start", "end", "duration_s", "in_s", "anchor")}

    sources = {part["source"] for part in tl["recording"]}
    tracks = dict(tl["tracks"])
    mattes: list[str] = []
    visuals: list[dict] = []
    for v in tracks.get("visuals") or ():
        if not v.get("recording"):
            visuals.append(v)
            continue
        mattes += [v["matte"]] if v.get("matte") else []
        shot = {**{k: x for k, x in v.items() if k not in ("in_s", "out_s", "matte")}, "source": picture,
                **({"in_s": v["start"]} if v["start"] > 0.0 else {})}
        last = visuals[-1] if visuals else None
        if last and look(last) == look(shot) and abs(last["end"] - shot["start"]) < 0.02:
            visuals[-1] = {**last, "end": shot["end"], "duration_s": round(shot["end"] - last["start"], 3)}
            continue
        visuals.append(shot)
    tracks["visuals"] = visuals
    audio = dict(tracks.get("audio") or {})
    if voice and audio.get("voice_file") in sources:
        audio["voice_file"], audio["voice_seconds"] = voice, round(seconds, 3)
    tracks["audio"] = audio
    presenter = dict(tl.get("presenter") or {})
    if presenter.get("source") in sources:
        mattes += [presenter["matte"]] if presenter.get("matte") else []
        presenter = {**{k: x for k, x in presenter.items() if k not in ("offset_s", "matte")},
                     "source": picture, "sha256": picture_sha256}
    if mattes:
        warnings.append(
            f"The matte {', '.join(f'`{m}`' for m in dict.fromkeys(mattes))} follows the recording before its cuts, so it is left "
            f"out. For type behind the person, cut the recording first: make the matte from `{picture}`, and use that file as "
            "`edit.presenter.source` without `trims` and `tight_cut`."
        )
    edit = plan.get("edit") if isinstance(plan.get("edit"), dict) else {}
    if tracks.get("caption_region_track") and (heads := _compile_caption_region_track(
            ws, edit, avatar_source=picture, visuals=visuals, fps=int(tl["canvas"]["fps"]))):
        tracks["caption_region_track"] = heads   # the captions follow the head in the file that is shown
    return {**tl, "presenter": presenter, "tracks": tracks}


def _media_seconds(ws: Workspace, rel: str) -> float | None:
    try:
        return audio_adapter.probe_duration(ws.path(rel))
    except Exception:
        return None


def _has_sound(ws: Workspace, rel: str) -> bool:
    try:
        return audio_adapter.probe_audio_stream(ws.path(rel)) is not None
    except (OSError, ValueError):
        return False


# --- 8b. Cut-list remapping for tight_cut and declarative edit.trims --------


def build_trim_cuts(trims: list[dict], *, fps: int = DEFAULT_FPS) -> list[dict]:
    """Convert declarative `edit.trims` keep-ranges `[{source, in_s, out_s}]` into a contiguous cut list."""
    cuts: list[dict] = []
    at_s = 0.0
    for entry in trims or ():
        if not isinstance(entry, dict):
            continue
        src = str(entry.get("source") or "").strip()
        in_s = float(entry.get("in_s", entry.get("src_in", 0.0)))
        out_s = float(entry.get("out_s", entry.get("src_out", 0.0)))
        if not src or out_s <= in_s:
            continue
        dur = out_s - in_s
        cuts.append({
            "source": src,
            "src_in": round(in_s, 4),
            "src_out": round(out_s, 4),
            "at": round(at_s, 4),
            "duration_s": round(dur, 4),
            "crossfade_s": round(max(0.0, float(entry.get("crossfade_s", 0.015))), 4),
        })
        at_s += dur
    return cuts


def map_time_by_cuts(t: float, cuts: list[dict], *, original_s: float | None = None) -> float:
    """Monotonic piecewise map from pre-cut source time `t` to post-cut timeline time.

    - Inside a kept segment `[src_in, src_out]`: maps linearly to `at + (t - src_in)`.
    - Inside a removed gap before a segment: snaps to that segment's output start `at`.
    - After the final kept segment: clamps trailing removed silence within `original_s` to
      the end of the last kept segment, and preserves any post-talk extension (such as an end card).
    """
    if not cuts:
        return round(max(0.0, float(t)), 3)
    val = float(t)
    for seg in cuts:
        s0, s1, out0 = float(seg["src_in"]), float(seg["src_out"]), float(seg["at"])
        if val < s0:
            return round(max(0.0, out0), 3)
        if val <= s1:
            return round(max(0.0, out0 + (val - s0)), 3)
    last = cuts[-1]
    last_src_end = float(last["src_out"])
    last_out_end = float(last["at"]) + (last_src_end - float(last["src_in"]))
    if original_s is not None and val <= float(original_s) + 0.05:
        return round(max(0.0, last_out_end), 3)
    base_src = max(last_src_end, float(original_s)) if original_s is not None else last_src_end
    return round(max(0.0, last_out_end + max(0.0, val - base_src)), 3)


def time_before_cuts(t: float, cuts: list[dict], *, ending: bool = False) -> float:
    """The second that the plan counts for second `t` of the film: the way back through `map_time_by_cuts`. A moment
    where two kept stretches meet belongs to the later one, or to the earlier when something ends there."""
    for i, seg in enumerate(cuts or ()):
        at, lasts = float(seg["at"]), float(seg["src_out"]) - float(seg["src_in"])
        if t < at + lasts - 1e-3 or (ending and t <= at + lasts + 1e-3) or i == len(cuts) - 1:
            return round(float(seg["src_in"]) + max(0.0, t - at), 2)
    return round(float(t), 2)


def _extends_film(end_card: dict) -> bool:
    return bool(end_card.get("enabled")) and end_card.get("mode") in ("sheet", "fade_black", "kinetic_poster_close")


def talk_end(tl: dict) -> float:
    """Where the film ends before a card that comes after it."""
    end_card = (tl.get("tracks") or {}).get("end_card") or {}
    return max(0.0, float(tl.get("duration_s") or 0.0) - (float(end_card.get("duration_s") or 0.0) if _extends_film(end_card) else 0.0))


def remap_timeline_by_cuts(
    tl: dict,
    cuts: list[dict],
    *,
    trimmed_s: float | None = None,
    original_s: float | None = None,
    audio_track: dict | None = None,
) -> dict:
    """Remap EVERY track of a compiled timeline (`captions`, `visuals`, `beats`, `audio.sfx`,
    `audio.music_cues`, `audio.mix_automation`, `end_card.start`, and `duration_s`) through
    the exact same `tight_cut` cut list so pauses removed from voice never desync the film."""
    if not cuts:
        if audio_track is None:
            return tl
        tracks = {**(tl.get("tracks") or {}), "audio": audio_track}
        body = {k: v for k, v in tl.items() if k != "digest"}
        body["tracks"] = tracks
        return {**body, "digest": files.digest(body)}

    tracks = dict(tl.get("tracks") or {})
    new_audio = dict(audio_track if audio_track is not None else (tracks.get("audio") or {}))
    orig_s = float(original_s) if original_s is not None else (
        float(new_audio["voice_seconds"]) if isinstance(new_audio.get("voice_seconds"), (int, float)) else None
    )

    # 1. Captions (drop cues whose spoken words were all removed, e.g. dropped retakes)
    new_captions: list[dict] = []
    for cap in tracks.get("captions") or ():
        if not isinstance(cap, dict):
            continue
        c_words = [{**{k: v for k, v in w.items() if k != "said"}, **dict(zip(("start", "end"), w.get("said") or ()))}
                   for w in (cap.get("words") or ()) if isinstance(w, dict)]   # at the seconds in which they are said
        if c_words and any(w.get("start") is not None for w in c_words):
            remapped_w = remap_words_by_cuts(c_words, cuts)
            if not remapped_w:
                continue
            ns = round(min(float(w["start"]) for w in remapped_w), 3)
            ne = round(max(ns + 0.1, max(float(w["end"]) for w in remapped_w)), 3)
            if any("said" in w for w in cap["words"] if isinstance(w, dict)) and len(remapped_w) == len(c_words):
                ns, ne = (map_time_by_cuts(float(cap[edge]), cuts, original_s=orig_s) for edge in ("start", "end"))   # off the cut, as it was
                ne = round(max(ns + 0.1, ne), 3)
                remapped_w = _in_their_box(remapped_w, ns, ne)
            new_captions.append({**cap, "start": ns, "end": ne, "words": remapped_w})
        else:
            cs0, ce0 = float(cap.get("start", 0.0)), float(cap.get("end", 0.0))
            mid = 0.5 * (cs0 + ce0)
            if not any(float(s["src_in"]) - 0.05 <= mid <= float(s["src_out"]) + 0.05 for s in cuts):
                continue
            ns = map_time_by_cuts(cs0, cuts, original_s=orig_s)
            ne = round(max(ns + 0.1, map_time_by_cuts(ce0, cuts, original_s=orig_s)), 3)
            new_captions.append({**cap, "start": ns, "end": ne})
    for i, after in enumerate(new_captions[1:]):   # one caption at a time
        cap = new_captions[i]
        if after["start"] < cap["end"]:
            if after["start"] - cap["start"] < 0.3 and after["end"] - cap["end"] >= 0.3:   # the first would only flash
                after["start"] = cap["end"]
            else:
                cap["end"] = round(max(cap["start"] + 0.05, after["start"]), 3)
                after["start"] = max(after["start"], cap["end"])
            for one in (cap, after):
                if one.get("words"):
                    one["words"] = _in_their_box(one["words"], one["start"], one["end"])

    # 2. Visuals
    new_visuals: list[dict] = []
    for vis in tracks.get("visuals") or ():
        if not isinstance(vis, dict):
            continue
        ns = map_time_by_cuts(float(vis.get("start", 0.0)), cuts, original_s=orig_s)
        ne = map_time_by_cuts(float(vis.get("end", 0.0)), cuts, original_s=orig_s)
        if ne - ns <= 0.02:
            continue
        new_visuals.append({**vis, "start": ns, "end": ne, "duration_s": round(ne - ns, 3)})

    # 3. Beats
    new_beats: list[dict] = []
    for beat in tracks.get("beats") or ():
        if not isinstance(beat, dict):
            continue
        ns = map_time_by_cuts(float(beat.get("start", 0.0)), cuts, original_s=orig_s)
        ne = map_time_by_cuts(float(beat.get("end", 0.0)), cuts, original_s=orig_s)
        if ne - ns <= 0.02:
            continue
        moved = {**beat, "start": ns, "end": ne}
        if isinstance(beat.get("widget_vars"), dict):     # each row of a widget comes at its own second of the film
            moved["widget_vars"] = {key: [{**row, **{edge: map_time_by_cuts(float(row[edge]), cuts, original_s=orig_s) for edge in ("at", "start", "end")
                                                     if isinstance(row.get(edge), (int, float)) and not isinstance(row[edge], bool)}} if isinstance(row, dict) else row for row in value]
                                    if isinstance(value, list) else value for key, value in beat["widget_vars"].items()}
        new_beats.append(moved)

    # 4. Audio SFX, music_cues, mix_automation, and voice_seconds
    if isinstance(new_audio.get("sfx"), list):
        new_audio["sfx"] = [
            moved_sfx(e, lambda t: map_time_by_cuts(t, cuts, original_s=orig_s))
            if isinstance(e, dict) and e.get("at") is not None else e
            for e in new_audio["sfx"]
        ]
    if isinstance(new_audio.get("music_cues"), list):
        def cue(c: dict) -> dict:
            at, lasts = float(c["at_s"]), c.get("duration_s")
            now = map_time_by_cuts(at, cuts, original_s=orig_s)
            more = map_time_by_cuts(at + float(lasts), cuts, original_s=orig_s) - now - float(lasts) if lasts is not None else 0.0
            return {**c, "at_s": now, **({"duration_s": round(float(lasts) + more, 3)} if more > 0 else {})}     # it plays on while a scene is held
        new_audio["music_cues"] = [cue(c) if isinstance(c, dict) and c.get("at_s") is not None else c for c in new_audio["music_cues"]]
    if isinstance(new_audio.get("mix_automation"), list):
        remapped_auto: list[dict] = []
        for win in new_audio["mix_automation"]:
            if not isinstance(win, dict) or win.get("start_s") is None or win.get("end_s") is None:
                remapped_auto.append(win)
                continue
            ws0 = map_time_by_cuts(float(win["start_s"]), cuts, original_s=orig_s)
            we0 = map_time_by_cuts(float(win["end_s"]), cuts, original_s=orig_s)
            if we0 > ws0 + 0.01:
                remapped_auto.append({**win, "start_s": ws0, "end_s": we0})
        new_audio["mix_automation"] = remapped_auto
    if trimmed_s is not None and float(trimmed_s) > 0.0:
        new_audio["voice_seconds"] = round(float(trimmed_s), 3)

    # 5. End card & total duration
    end_card = dict(tracks.get("end_card") or {})
    extends_film = _extends_film(end_card)
    old_talk_end = talk_end(tl)
    mapped_talk_end = map_time_by_cuts(old_talk_end, cuts, original_s=orig_s)
    last_cut_end = round(float(cuts[-1]["at"]) + (float(cuts[-1]["src_out"]) - float(cuts[-1]["src_in"])), 3)
    new_talk_end = round(
        max(
            [mapped_talk_end, last_cut_end]
            + ([float(trimmed_s)] if trimmed_s is not None else [])
            + [v["end"] for v in new_visuals]
            + [b["end"] for b in new_beats]
            + [c["end"] for c in new_captions]
        ),
        3,
    )
    if end_card.get("enabled"):
        card_dur = float(end_card.get("duration_s") or DEFAULT_END_CARD_S)
        end_card["start"] = round(new_talk_end if extends_film else max(0.0, new_talk_end - card_dur), 3)
    new_duration_s = round(new_talk_end + (float(end_card.get("duration_s") or 0.0) if extends_film else 0.0), 3)

    new_tracks = {
        **tracks,
        "visuals": new_visuals,
        "beats": new_beats,
        "captions": new_captions,
        "audio": new_audio,
        "end_card": end_card,
        **({"joins": joins.moved(tracks["joins"], lambda t: map_time_by_cuts(t, cuts, original_s=orig_s))} if tracks.get("joins") else {}),
    }
    diag = dict(tl.get("diagnostics") or {})
    diag["cut_times"] = sorted(
        {round(v["start"], 3) for v in new_visuals if v["start"] > 0.0}
        | ({round(new_talk_end, 3)} if extends_film and new_talk_end > 0.0 else set())
    )
    if tracks.get("joins"):     # what was said about a join names its old second
        before = joins.off_cut(tracks["joins"], list((tl.get("diagnostics") or {}).get("cut_times") or ()))
        diag["shape_hold_warnings"] = [*(w for w in diag.get("shape_hold_warnings") or () if w not in before),
                                       *joins.off_cut(new_tracks["joins"], diag["cut_times"])]
    body = {k: v for k, v in tl.items() if k != "digest"}
    if isinstance(body.get("anchors"), dict):
        old_anc = body["anchors"]
        new_sels = {}
        for k, win in (old_anc.get("selections") or {}).items():
            if isinstance(win, dict) and win.get("start") is not None and win.get("end") is not None:
                s0 = map_time_by_cuts(float(win["start"]), cuts, original_s=orig_s)
                e0 = max(s0, map_time_by_cuts(float(win["end"]), cuts, original_s=orig_s))
                new_sels[k] = {"start": s0, "end": e0}
        new_moms = {
            k: map_time_by_cuts(float(v), cuts, original_s=orig_s)
            for k, v in (old_anc.get("moments") or {}).items()
            if isinstance(v, (int, float))
        }
        body["anchors"] = {"selections": new_sels, "moments": new_moms}
    if isinstance(body.get("presenter"), dict) and body["presenter"].get("framing"):
        spans = [{**span, "start": map_time_by_cuts(float(span["start"]), cuts, original_s=orig_s),
                  "end": map_time_by_cuts(float(span["end"]), cuts, original_s=orig_s)} for span in body["presenter"]["framing"]]
        body["presenter"] = {**body["presenter"], "framing": [span for span in spans if span["end"] - span["start"] > 0.02]}
    body["tracks"] = new_tracks
    body["duration_s"] = new_duration_s
    body["diagnostics"] = diag
    return {**body, "digest": files.digest(body)}


# --- 9. Persistence -----------------------------------------------------------------------------


def timeline_file(ws: Workspace, run_id: str) -> Path:
    """Path to `runs/<run_id>/timeline.json` confined inside `ws`."""
    return ws.path("runs", run_id, TIMELINE_FILENAME)


def save_timeline(ws: Workspace, run_id: str, timeline: dict) -> Path:
    """Write `runs/<run_id>/timeline.json` atomically via `ws.write_json`."""
    if not isinstance(timeline, dict) or timeline.get("version") != TIMELINE_VERSION:
        raise ValueError(f"refusing to write invalid timeline: expected version {TIMELINE_VERSION}")
    if timeline.get("run_id") != run_id:
        raise ValueError(f"refusing to write timeline with run_id={timeline.get('run_id')!r} into run {run_id!r}")
    return ws.write_json(timeline_file(ws, run_id), timeline)


def read_timeline(ws: Workspace, run_id: str) -> dict | None:
    """Read `runs/<run_id>/timeline.json` if present, else `None`."""
    path = timeline_file(ws, run_id)
    if not path.is_file():
        return None
    where = ws.rel(path)
    try:
        doc = ws.read_json(path)
    except ValueError:
        raise Refused(
            fault("shape", where, "timeline.json is one JSON object", None,
                  "Recompile the timeline from the plan and manifest.")
        ) from None
    if not isinstance(doc, dict) or doc.get("version") != TIMELINE_VERSION:
        got = doc.get("version") if isinstance(doc, dict) else None
        raise Refused(
            fault("version", where, f"this version reads timeline version {TIMELINE_VERSION}", got,
                  "Recompile the timeline with this version.", allowed=[TIMELINE_VERSION])
        )
    return doc
