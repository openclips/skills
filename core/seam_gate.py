"""Deterministic Offline Seam-Gate Linter for Video Timelines & HTML/CSS/GSAP Scenes.

Catches visual seam bugs at `$0` before Chromium renders a single frame:
1. White-flash guard (`seam_transparent_root`): `#root` / `body` must carry an opaque ground
   unless explicitly marked `data-transparent-overlay="true"`.
2. Vector Law continuity (`seam_vector_law`): consecutive animated scenes across a seam must
   preserve axis, direction sign (including Z scale-sign), and mirrored ease polarity
   (`*.in` exit -> `*.out` enter) when motion vectors are declared.
3. Dead-frame gap guard (`seam_dead_gap`): catches 1-15 frame (`0.015s < gap < 0.50s`) empty
   visual gaps between consecutive visual clips that flash black or white.
4. Track/band collision guard (`seam_overlay_collision`): catches overlapping concurrent overlays
   or widgets competing for the same vertical screen band.
5. Offline & seek-safety guards (`seam_external_load`, `seam_nondeterministic_js`,
   `seam_idle_wobble`, `seam_per_frame_noise`, `seam_machine_font`).

Level 0 `core/` module: pure stdlib only, zero hardcoded providers/models/styles/widgets/fonts.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# External resource URL patterns inside HTML/CSS attributes or rules
_EXTERNAL_URL_RE = re.compile(
    r"""(?:(?:src|href)\s*=\s*["']\s*(?:https?:|//)|@import\s+(?:url\()?["']?\s*(?:https?:|//)|url\(\s*["']?\s*(?:https?:|//))""",
    re.I,
)
_SCRIPT_BLOCK_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.I | re.S)
_STYLE_BLOCK_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.I | re.S)
_NONDET_JS_RE = re.compile(r"\b(?:Math\.random|Date\.now|requestAnimationFrame)\s*\(|new\s+Date\s*\(")
_WOBBLE_JS_RE = re.compile(r"\brepeat\s*:\s*-1\b|\byoyo\s*:\s*true\b")
_WOBBLE_CSS_RE = re.compile(r"\banimation(?:-iteration-count)?\s*:[^;}]*\binfinite\b", re.I)
_NOISE_BLOAT_RE = re.compile(
    r"(?:setAttribute\s*\(\s*['\"]seed['\"]|feTurbulence[^>]*(?:animate|seed\s*=\s*['\"]\s*\$\{)|createImageData\s*\()",
    re.I | re.S,
)
_TRANSPARENT_ROOT_RE = re.compile(
    r"(?:#root|html|body|\.stage|\.scene)\s*\{[^}]*background(?:-color)?\s*:\s*(?:transparent|rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*0(?:\.0+)?\s*\))",
    re.I | re.S,
)
_OPAQUE_GROUND_RE = re.compile(
    r"(?:#root|html|body|\.stage|\.scene|\[data-composition\])\s*\{[^}]*background(?:-color)?\s*:\s*(?!transparent\b|none\b|rgba\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*,\s*0(?:\.0+)?\s*\))[^;}]+",
    re.I | re.S,
)
_FONT_FAMILY_RE = re.compile(r"font-family\s*:\s*([^;}{]+)", re.I)
_MACHINE_FONT_RE = re.compile(
    r"\b(?:arial|helvetica|times\s+new\s+roman|segoe\s+ui|-apple-system|blinkmacsystemfont|system-ui|georgia|verdana|tahoma|courier\s+new)\b",
    re.I,
)
_DATA_ATTR_RE = re.compile(r'data-(exit|enter)-(axis|dir|ease)\s*=\s*["\']([^"\']+)["\']', re.I)

_VALID_AXES = frozenset({"x", "y", "z"})
_DEAD_GAP_MIN_S = 0.015
_DEAD_GAP_MAX_S = 0.50
_SEAM_TOUCH_MAX_S = 0.12
_OVERLAP_MIN_S = 0.15


def _issue(code: str, severity: str, scene_id: str, message: str, fix: str, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "code": code,
        "severity": severity,
        "scene_id": scene_id,
        "message": message,
        "fix": fix,
    }
    if extra:
        out.update(extra)
    return out


def extract_html_vectors(html_text: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Parse optional `data-enter-*` and `data-exit-*` Vector Law attributes from an HTML scene."""
    enter: dict[str, Any] = {}
    exit_: dict[str, Any] = {}
    for side, key, raw_val in _DATA_ATTR_RE.findall(html_text or ""):
        target = enter if side.lower() == "enter" else exit_
        val = raw_val.strip().lower()
        if key.lower() == "axis" and val in _VALID_AXES:
            target["axis"] = val
        elif key.lower() == "dir":
            try:
                num = int(val)
                if num in (-1, 1):
                    target["dir"] = num
            except ValueError:
                if val in ("pos", "+", "in", "right", "down", "forward"):
                    target["dir"] = 1
                elif val in ("neg", "-", "out", "left", "up", "backward"):
                    target["dir"] = -1
        elif key.lower() == "ease" and val:
            target["ease"] = val
    return (enter or None), (exit_ or None)


def lint_html_scene(html_text: str, *, scene_id: str = "scene") -> dict[str, Any]:
    """Lint one HTML/CSS/GSAP scene document offline for seam, seek-safety, and offline defects."""
    raw = str(html_text or "")
    issues: list[dict[str, Any]] = []
    if not raw.strip():
        return {"ok": True, "scene_id": scene_id, "errors": 0, "warnings": 0, "issues": []}

    allow_transparent = 'data-transparent-overlay="true"' in raw or "data-transparent-overlay='true'" in raw
    allow_loop = 'data-allow-loop="true"' in raw or "data-allow-loop='true'" in raw

    # 1. White-flash guard on full-document scenes or explicit transparent root rules
    if not allow_transparent:
        is_full_doc = bool(re.search(r"<(?:html|body)\b|#root\b", raw, re.I))
        if _TRANSPARENT_ROOT_RE.search(raw):
            issues.append(
                _issue(
                    "seam_transparent_root",
                    "error",
                    scene_id,
                    f"Scene `{scene_id}` sets a transparent root/body background, risking 1-2 frame white flashes across cuts.",
                    "Set an explicit opaque ground colour (e.g. `background: var(--paper)` on `#root` / `body`) or opt in with `data-transparent-overlay=\"true\"` for an alpha overlay.",
                )
            )
        elif is_full_doc and not _OPAQUE_GROUND_RE.search(raw):
            issues.append(
                _issue(
                    "seam_transparent_root",
                    "error",
                    scene_id,
                    f"Full-document scene `{scene_id}` declares no opaque `#root` / `body` background (white-flash risk).",
                    "Add an opaque `background` colour on `#root` or `body` (using Board CSS token `var(--paper)`).",
                )
            )

    # 2. Offline-only external resource check
    if (ext := _EXTERNAL_URL_RE.search(raw)):
        issues.append(
            _issue(
                "seam_external_load",
                "error",
                scene_id,
                f"Scene `{scene_id}` loads an external URL (`{ext.group(0).strip()}`), breaking offline deterministic rendering.",
                "Bundle local assets or use offline Kit vendor modules and Board CSS tokens instead of external URLs.",
            )
        )

    # 3. Seek-safe deterministic JS check
    scripts = "\n".join(_SCRIPT_BLOCK_RE.findall(raw))
    if scripts:
        if (nd := _NONDET_JS_RE.search(scripts)):
            issues.append(
                _issue(
                    "seam_nondeterministic_js",
                    "error",
                    scene_id,
                    f"Scene `{scene_id}` calls non-deterministic `{nd.group(0).strip()}` inside `<script>`, breaking seek-by-frame determinism.",
                    "Drive every animation purely from timeline progress `t` and fixed PRNG seeds; never use `Math.random()`, `Date.now()`, or `requestAnimationFrame()`.",
                )
            )
        if not allow_loop and (wob := _WOBBLE_JS_RE.search(scripts)):
            issues.append(
                _issue(
                    "seam_idle_wobble",
                    "warning",
                    scene_id,
                    f"Scene `{scene_id}` uses infinite/yoyo loop (`{wob.group(0).strip()}`) without explicit opt-in.",
                    "Use finite, beat-locked motion curves or add `data-allow-loop=\"true\"` if a continuous subtle loop is intentional.",
                )
            )

    # 4. CSS infinite wobble & machine/OS fonts
    styles = "\n".join(_STYLE_BLOCK_RE.findall(raw))
    if styles:
        if not allow_loop and _WOBBLE_CSS_RE.search(styles):
            issues.append(
                _issue(
                    "seam_idle_wobble",
                    "warning",
                    scene_id,
                    f"Scene `{scene_id}` declares an `infinite` CSS animation that risks unmotivated idle wobble.",
                    "Bind motion to timeline timestamps via GSAP rather than infinite CSS loops, or opt in with `data-allow-loop=\"true\"`.",
                )
            )
        for m in _FONT_FAMILY_RE.finditer(styles):
            fam = m.group(1).strip()
            if _MACHINE_FONT_RE.search(fam):
                issues.append(
                    _issue(
                        "seam_machine_font",
                        "warning",
                        scene_id,
                        f"Scene `{scene_id}` references OS/machine font in `font-family: {fam}`.",
                        "Use Board typography tokens (`var(--display)` / `var(--carry)`) backed by bundled Kit fonts.",
                    )
                )
                break

    # 5. Per-frame noise / grain bloat guard
    if _NOISE_BLOAT_RE.search(raw):
        issues.append(
            _issue(
                "seam_per_frame_noise",
                "warning",
                scene_id,
                f"Scene `{scene_id}` animates per-frame noise/grain, which bloats output file size and breaks clean compression.",
                "Fix SVG `feTurbulence` to a static `seed` or remove per-frame pixel noise.",
            )
        )

    err_count = sum(1 for it in issues if it["severity"] == "error")
    warn_count = sum(1 for it in issues if it["severity"] == "warning")
    return {
        "ok": err_count == 0,
        "scene_id": scene_id,
        "errors": err_count,
        "warnings": warn_count,
        "issues": issues,
    }


def _beat_interval(entry: dict[str, Any]) -> tuple[float, float] | None:
    """Extract normalized `(start_s, end_s)` from a beat or visual entry."""
    start = entry.get("start_s")
    if start is None:
        start = entry.get("at")
    if start is None:
        start = entry.get("t0")
    if start is None:
        return None
    try:
        t0 = float(start)
    except (TypeError, ValueError):
        return None
    end = entry.get("end_s")
    if end is None:
        end = entry.get("t1")
    if end is not None:
        try:
            t1 = float(end)
        except (TypeError, ValueError):
            t1 = t0
    elif entry.get("duration_s") is not None:
        try:
            t1 = t0 + float(entry["duration_s"])
        except (TypeError, ValueError):
            t1 = t0
    elif entry.get("duration") is not None:
        try:
            t1 = t0 + float(entry["duration"])
        except (TypeError, ValueError):
            t1 = t0
    else:
        t1 = t0
    return (t0, t1) if t1 > t0 else None


def _ease_polarity(ease_name: str | None) -> str | None:
    """Classify a GSAP/CSS ease string into `in`, `out`, or `inout`."""
    if not isinstance(ease_name, str) or not ease_name.strip():
        return None
    low = ease_name.strip().lower()
    if "inout" in low or "in-out" in low:
        return "inout"
    if ".in" in low or low.endswith("in") or low.startswith("ease-in"):
        return "in"
    if ".out" in low or low.endswith("out") or low.startswith("ease-out"):
        return "out"
    return None


def _beat_zone(beat: dict[str, Any]) -> str | None:
    """Resolve an overlay/widget/scene beat's screen zone for collision detection."""
    btype = str(beat.get("type") or "").strip().lower()
    if btype in ("caption", "captions", "subtitle", "sfx", "sound", "music"):
        return None
    for key in ("zone", "position", "band", "placement"):
        raw = beat.get(key)
        if isinstance(raw, str) and raw.strip():
            low = raw.strip().lower()
            if low in ("top", "upper", "header", "upper_band"):
                return "top"
            if low in ("bottom", "lower", "footer", "lower_third"):
                return "bottom"
            if low in ("center", "middle", "mid"):
                return "center"
            if low in ("full", "fullscreen", "stage"):
                return "full"
            return low
    # Full-frame scene beats occupy `full` unless explicit zone is set
    if btype == "scene" or beat.get("widget") or beat.get("scene") or beat.get("html"):
        return "full"
    return None


def _vector_from_beat(beat: dict[str, Any], key: str) -> dict[str, Any] | None:
    raw = beat.get(key)
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    axis = str(raw.get("axis") or "").strip().lower()
    if axis in _VALID_AXES:
        out["axis"] = axis
    if raw.get("dir") in (-1, 1):
        out["dir"] = int(raw["dir"])
    ease = str(raw.get("ease") or "").strip()
    if ease:
        out["ease"] = ease
    return out or None


def _resolve_scene_html(beat: dict[str, Any], ws: Any | None) -> str | None:
    if isinstance(beat.get("html"), str) and beat["html"].strip():
        return beat["html"]
    rel = beat.get("scene") or beat.get("html_file")
    if isinstance(rel, str) and rel.strip().lower().endswith(".html") and ws is not None:
        try:
            path = ws.path(rel.strip())
        except Exception:
            path = None
        if isinstance(path, Path) and path.is_file():
            try:
                return path.read_text(encoding="utf-8")
            except OSError:
                return None
    return None


def lint_timeline_seams(timeline_doc: dict[str, Any], *, ws: Any | None = None) -> dict[str, Any]:
    """Run deterministic offline seam checks across a timeline or `plan.edit` document."""
    doc = timeline_doc if isinstance(timeline_doc, dict) else {}
    tracks = doc.get("tracks") if isinstance(doc.get("tracks"), dict) else {}
    raw_visuals = tracks.get("visuals") if isinstance(tracks.get("visuals"), list) else doc.get("visuals")
    raw_beats = tracks.get("beats") if isinstance(tracks.get("beats"), list) else doc.get("beats")
    visuals = [v for v in (raw_visuals or ()) if isinstance(v, dict)]
    beats = [b for b in (raw_beats or ()) if isinstance(b, dict)]

    issues: list[dict[str, Any]] = []

    # 1. Dead-frame gap check on sequential visual clips
    timed_vis: list[tuple[float, float, dict[str, Any]]] = []
    for idx, vis in enumerate(visuals):
        iv = _beat_interval(vis)
        if iv is not None:
            timed_vis.append((iv[0], iv[1], vis))
    timed_vis.sort(key=lambda item: (item[0], item[1]))
    for idx in range(len(timed_vis) - 1):
        _, end_a, vis_a = timed_vis[idx]
        start_b, _, vis_b = timed_vis[idx + 1]
        gap = round(start_b - end_a, 4)
        if _DEAD_GAP_MIN_S < gap < _DEAD_GAP_MAX_S:
            id_a = str(vis_a.get("id") or vis_a.get("source") or f"visual_{idx}")
            id_b = str(vis_b.get("id") or vis_b.get("source") or f"visual_{idx + 1}")
            issues.append(
                _issue(
                    "seam_dead_gap",
                    "error",
                    f"{id_a}->{id_b}",
                    f"Empty {gap:.3f}s visual gap between `{id_a}` (ends {end_a:.3f}s) and `{id_b}` (starts {start_b:.3f}s) risks a flash frame.",
                    f"Snap `{id_b}` start time to `{end_a:.3f}s` or extend `{id_a}` to `{start_b:.3f}s`.",
                    gap_s=gap,
                    at_s=end_a,
                )
            )

    # 2. Per-beat HTML scene linting + Vector Law + overlay collision extraction
    beat_records: list[dict[str, Any]] = []
    for idx, beat in enumerate(beats):
        bid = str(beat.get("id") or f"beat_{idx}")
        html_text = _resolve_scene_html(beat, ws)
        html_enter: dict[str, Any] | None = None
        html_exit: dict[str, Any] | None = None
        if html_text is not None:
            html_res = lint_html_scene(html_text, scene_id=bid)
            issues.extend(html_res["issues"])
            html_enter, html_exit = extract_html_vectors(html_text)

        iv = _beat_interval(beat)
        enter_vec = _vector_from_beat(beat, "enter_vector") or html_enter
        exit_vec = _vector_from_beat(beat, "exit_vector") or html_exit
        if iv is not None:
            beat_records.append(
                {
                    "id": bid,
                    "t0": iv[0],
                    "t1": iv[1],
                    "zone": _beat_zone(beat),
                    "enter": enter_vec,
                    "exit": exit_vec,
                }
            )

    beat_records.sort(key=lambda r: (r["t0"], r["t1"]))

    # 3. Vector Law continuity across consecutive touching scenes
    for idx in range(len(beat_records) - 1):
        a = beat_records[idx]
        b = beat_records[idx + 1]
        if abs(b["t0"] - a["t1"]) > _SEAM_TOUCH_MAX_S:
            continue
        ex, en = a["exit"], b["enter"]
        if not ex or not en:
            continue
        seam_id = f"{a['id']}->{b['id']}"
        if ex.get("axis") and en.get("axis") and ex["axis"] != en["axis"]:
            issues.append(
                _issue(
                    "seam_vector_law",
                    "warning",
                    seam_id,
                    f"Vector Law axis break across `{seam_id}`: exit axis `{ex['axis']}` meets enter axis `{en['axis']}`.",
                    f"Match enter axis of `{b['id']}` to `{ex['axis']}` (or use an intentional hard cut without directional whip vectors).",
                    at_s=a["t1"],
                )
            )
        elif ex.get("axis") and ex.get("axis") == en.get("axis"):
            if ex.get("dir") is not None and en.get("dir") is not None and ex["dir"] != en["dir"]:
                issues.append(
                    _issue(
                        "seam_vector_law",
                        "error",
                        seam_id,
                        f"Vector Law direction reversal across `{seam_id}` on axis `{ex['axis']}` (exit dir {ex['dir']:+d} vs enter dir {en['dir']:+d}).",
                        f"Align `{b['id']}` enter direction to `{ex['dir']:+d}` so momentum carries smoothly through the seam.",
                        at_s=a["t1"],
                    )
                )
            pol_ex = _ease_polarity(ex.get("ease"))
            pol_en = _ease_polarity(en.get("ease"))
            if pol_ex == "out" and pol_en == "in":
                issues.append(
                    _issue(
                        "seam_vector_law",
                        "warning",
                        seam_id,
                        f"Vector Law ease inversion across `{seam_id}`: exit uses decelerating `{ex.get('ease')}` into accelerating `{en.get('ease')}` (stalls at the cut).",
                        "Mirror the cut with an accelerating `.in` exit (`power3.in` / `power4.in`) into a decelerating `.out` enter (`power3.out` / `power4.out`).",
                        at_s=a["t1"],
                    )
                )

    # 4. Concurrent overlay/widget zone collision guard
    for i in range(len(beat_records)):
        a = beat_records[i]
        if not a["zone"]:
            continue
        for j in range(i + 1, len(beat_records)):
            b = beat_records[j]
            if b["t0"] >= a["t1"]:
                break
            if not b["zone"]:
                continue
            overlap = round(min(a["t1"], b["t1"]) - max(a["t0"], b["t0"]), 4)
            if overlap <= _OVERLAP_MIN_S:
                continue
            same_band = a["zone"] == b["zone"] or "full" in (a["zone"], b["zone"])
            if same_band:
                issues.append(
                    _issue(
                        "seam_overlay_collision",
                        "warning",
                        f"{a['id']}+{b['id']}",
                        f"Beats `{a['id']}` ({a['zone']}) and `{b['id']}` ({b['zone']}) overlap for {overlap:.2f}s in the same screen zone.",
                        f"Separate `{a['id']}` and `{b['id']}` in time or assign distinct vertical bands (`top` vs `bottom`).",
                        overlap_s=overlap,
                        at_s=b["t0"],
                    )
                )

    err_count = sum(1 for it in issues if it["severity"] == "error")
    warn_count = sum(1 for it in issues if it["severity"] == "warning")
    return {
        "ok": err_count == 0,
        "errors": err_count,
        "warnings": warn_count,
        "issues": issues,
    }
