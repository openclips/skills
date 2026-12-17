"""Canonical SceneSpec v1 Solver, 2D Grid/Wall Extractor, Overlay Verifier & GLB Validator.

Pure adapter module (zero imports from `core/`). Compiles a compact 2D percentage blueprint
(or metric scene) into a canonical metric `SceneSpec v1` JSON consumed identically by both
Three.js r187 Studio (`kit/3d/studio_engine.js`) and Blender 5.x Cycles (`kit/3d/blender_floorplan.py`).
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import cv2
import numpy as np


def pct_to_m(pt: list[float], frame: dict) -> list[float]:
    """Convert `[x_pct, y_pct]` (top-left origin, 0..100) to metric `[x_m, y_m]` (+Y north)."""
    x0, y0, x1, y1 = frame["x0_pct"], frame["y0_pct"], frame["x1_pct"], frame["y1_pct"]
    wm, hm = frame["width_m"], frame["height_m"]
    xm = (pt[0] - x0) / (x1 - x0) * wm
    ym = (y1 - pt[1]) / (y1 - y0) * hm
    return [round(float(xm), 4), round(float(ym), 4)]


def m_to_px(pt: list[float], frame: dict, w_px: int, h_px: int) -> tuple[float, float]:
    """Bijective inverse: metric `[x_m, y_m]` -> exact 2D source image pixel `(u, v)`."""
    x0, y0, x1, y1 = frame["x0_pct"], frame["y0_pct"], frame["x1_pct"], frame["y1_pct"]
    wm, hm = frame["width_m"], frame["height_m"]
    xp = x0 + (pt[0] / wm) * (x1 - x0)
    yp = y1 - (pt[1] / hm) * (y1 - y0)
    return (xp / 100.0 * w_px, yp / 100.0 * h_px)


def rect_pct_to_poly_m(r: list[float], frame: dict) -> list[list[float]]:
    """`[x0_pct, y0_pct, x1_pct, y1_pct]` (`y0` top, `y1` bottom) -> CCW metric polygon."""
    x0, y0, x1, y1 = r
    return [
        pct_to_m([x0, y1], frame),
        pct_to_m([x1, y1], frame),
        pct_to_m([x1, y0], frame),
        pct_to_m([x0, y0], frame),
    ]


def poly_pct_to_m(pts: list[list[float]], frame: dict) -> list[list[float]]:
    """Convert polygon in pct coords to CCW metric polygon."""
    out = [pct_to_m(p, frame) for p in pts]
    area2 = sum(
        out[i][0] * out[(i + 1) % len(out)][1] - out[(i + 1) % len(out)][0] * out[i][1]
        for i in range(len(out))
    )
    if area2 < 0:
        out.reverse()
    return out


def _proj_t(a: np.ndarray, b: np.ndarray, p: np.ndarray) -> tuple[float, float]:
    ab = b - a
    length = float(np.hypot(ab[0], ab[1]))
    if length < 1e-6:
        return 0.0, float(np.hypot(*(p - a)))
    u = ab / length
    ap = p - a
    s = float(ap @ u)
    perp = abs(float(ap[0] * (-u[1]) + ap[1] * u[0]))
    return s / length, perp


def generate_grid_and_wall_mask(img_path: Path, out_dir: Path) -> dict:
    """Create a calibrated `[0..100]` coordinate grid and OpenCV dark wall mask for 2D inspection."""
    bgr = cv2.imread(str(img_path))
    if bgr is None:
        raise ValueError(f"Cannot read floor plan image: {img_path}")
    h, w = bgr.shape[:2]
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Calibrated 2% / 10% overlay grid for exact coordinate reading
    scale = max(1.0, 1400.0 / max(w, h))
    rw, rh = int(round(w * scale)), int(round(h * scale))
    grid = cv2.resize(bgr, (rw, rh), interpolation=cv2.INTER_CUBIC if scale > 1.0 else cv2.INTER_AREA)
    for pct in range(0, 101, 2):
        major = pct % 10 == 0
        col = (0, 60, 220) if major else (195, 195, 195)
        th = 2 if major else 1
        x = int(round(pct / 100.0 * (rw - 1)))
        y = int(round(pct / 100.0 * (rh - 1)))
        cv2.line(grid, (x, 0), (x, rh - 1), col, th)
        cv2.line(grid, (0, y), (rw - 1, y), col, th)
        if major:
            cv2.putText(grid, str(pct), (min(rw - 28, x + 3), 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 200), 1, cv2.LINE_AA)
            cv2.putText(grid, str(pct), (4, max(16, y - 3)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 200), 1, cv2.LINE_AA)
    grid_path = out_dir / "grid.png"
    cv2.imwrite(str(grid_path), grid)

    # 2. Structural dark wall mask for quantitative 2D<->3D verification
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    dark = (gray < 115).astype(np.uint8) * 255
    k_open = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    walls = cv2.morphologyEx(dark, cv2.MORPH_OPEN, k_open)
    mask_path = out_dir / "wall_mask.png"
    cv2.imwrite(str(mask_path), walls)

    meta = {"width_px": w, "height_px": h, "grid": str(grid_path), "wall_mask": str(mask_path)}
    (out_dir / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def solve_blueprint(bp: dict) -> dict:
    """Compile a pct-based architectural blueprint into a canonical metric SceneSpec v1."""
    frame = bp["source_frame"]
    cut_h = float(bp.get("cut_height_m", 2.6))
    default_t = float(bp.get("wall_default_thickness_m", 0.16))

    raw_walls = []
    for i, w in enumerate(bp["walls"]):
        raw_walls.append({
            "id": w.get("id", f"w{i + 1}"),
            "a": pct_to_m(w["a"], frame),
            "b": pct_to_m(w["b"], frame),
            "thickness": float(w.get("thickness", default_t)),
            "height": float(w.get("height", cut_h)),
            "kind": w.get("kind", "interior"),
        })

    openings_m = []
    for i, op in enumerate(bp.get("openings", [])):
        kind = op["kind"]
        if kind == "door":
            hinge = pct_to_m(op["hinge"], frame)
            latch = pct_to_m(op["latch"], frame)
            swing_pt = pct_to_m(op["swing_to"], frame) if "swing_to" in op else None
            openings_m.append({
                "id": op.get("id", f"door{i + 1}"),
                "kind": "door",
                "a": hinge,
                "b": latch,
                "hinge": hinge,
                "latch": latch,
                "swing_to": swing_pt,
                "open_angle_deg": float(op.get("open_angle_deg", 78.0)),
                "height": float(op.get("height", 2.05)),
                "double": bool(op.get("double", False)),
                "bifold": bool(op.get("bifold", False)),
                "sliding": bool(op.get("sliding", False)),
            })
        elif kind == "window":
            openings_m.append({
                "id": op.get("id", f"win{i + 1}"),
                "kind": "window",
                "a": pct_to_m(op["a"], frame),
                "b": pct_to_m(op["b"], frame),
                "sill": float(op.get("sill", 0.85)),
                "head": float(op.get("head", 2.40)),
                "sliding_glass": bool(op.get("sliding_glass", False)),
            })
        else:
            openings_m.append({
                "id": op.get("id", f"open{i + 1}"),
                "kind": "opening",
                "a": pct_to_m(op["a"], frame),
                "b": pct_to_m(op["b"], frame),
                "sill": 0.0,
                "head": float(op.get("head", cut_h)),
            })

    wall_segments = []
    for w in raw_walls:
        pa, pb = np.array(w["a"], float), np.array(w["b"], float)
        length = float(np.hypot(*(pb - pa)))
        if length < 1e-4:
            continue
        cuts = []
        tol = max(0.22, w["thickness"] * 1.4)
        for op in openings_m:
            qa, qb = np.array(op["a"], float), np.array(op["b"], float)
            ta, da = _proj_t(pa, pb, qa)
            tb, db = _proj_t(pa, pb, qb)
            if da <= tol and db <= tol:
                t0, t1 = min(ta, tb), max(ta, tb)
                if t1 > 0.005 and t0 < 0.995:
                    cuts.append((max(0.0, t0), min(1.0, t1), op))
        cuts.sort(key=lambda c: c[0])
        merged = []
        for t0, t1, op in cuts:
            if merged and t0 < merged[-1][1] - 1e-4:
                merged[-1] = (merged[-1][0], max(merged[-1][1], t1), op)
            else:
                merged.append((t0, t1, op))

        cur = 0.0
        for t0, t1, op in merged:
            if t0 - cur > 0.01 / length:
                s0 = pa + (pb - pa) * cur
                s1 = pa + (pb - pa) * t0
                wall_segments.append({
                    "id": f"{w['id']}_s{len(wall_segments)}",
                    "a": [round(float(s0[0]), 4), round(float(s0[1]), 4)],
                    "b": [round(float(s1[0]), 4), round(float(s1[1]), 4)],
                    "thickness": w["thickness"],
                    "z0": 0.0,
                    "z1": w["height"],
                    "kind": w["kind"],
                })
            if op["kind"] == "window" and op.get("sill", 0.0) > 0.02:
                s0 = pa + (pb - pa) * t0
                s1 = pa + (pb - pa) * t1
                wall_segments.append({
                    "id": f"{w['id']}_sill_{len(wall_segments)}",
                    "a": [round(float(s0[0]), 4), round(float(s0[1]), 4)],
                    "b": [round(float(s1[0]), 4), round(float(s1[1]), 4)],
                    "thickness": w["thickness"],
                    "z0": 0.0,
                    "z1": op["sill"],
                    "kind": "sill",
                })
            cur = t1
        if 1.0 - cur > 0.01 / length:
            s0 = pa + (pb - pa) * cur
            wall_segments.append({
                "id": f"{w['id']}_s{len(wall_segments)}",
                "a": [round(float(s0[0]), 4), round(float(s0[1]), 4)],
                "b": [round(float(pb[0]), 4), round(float(pb[1]), 4)],
                "thickness": w["thickness"],
                "z0": 0.0,
                "z1": w["height"],
                "kind": w["kind"],
            })

    rooms_m = []
    for r in bp["rooms"]:
        poly = rect_pct_to_poly_m(r["rect"], frame) if "rect" in r else poly_pct_to_m(r["poly"], frame)
        rooms_m.append({
            "id": r["id"],
            "name": r["name"],
            "use": r["use"],
            "poly": poly,
            "floor_mat": r.get("floor_mat"),
        })

    slabs_m = []
    for s in bp.get("slabs", []):
        poly = rect_pct_to_poly_m(s["rect"], frame) if "rect" in s else poly_pct_to_m(s["poly"], frame)
        slabs_m.append({
            "poly": poly,
            "z_top": float(s.get("z_top", -0.01)),
            "thickness": float(s.get("thickness", 0.28)),
        })

    cols_m = [
        {
            "cx": pct_to_m(c["at"], frame)[0],
            "cy": pct_to_m(c["at"], frame)[1],
            "w": float(c.get("w", 0.22)),
            "d": float(c.get("d", 0.22)),
            "height": float(c.get("height", cut_h)),
            "kind": c.get("kind", "pillar"),
        }
        for c in bp.get("columns", [])
    ]

    rails_m = [
        {
            "a": pct_to_m(rl["a"], frame),
            "b": pct_to_m(rl["b"], frame),
            "height": float(rl.get("height", 1.05)),
            "kind": rl.get("kind", "glass"),
        }
        for rl in bp.get("railings", [])
    ]

    stairs_m = []
    for st in bp.get("stairs", []):
        rect = rect_pct_to_poly_m(st["rect"], frame)
        xs, ys = [p[0] for p in rect], [p[1] for p in rect]
        stairs_m.append({
            "id": st.get("id", f"stair{len(stairs_m) + 1}"),
            "x0": round(min(xs), 4),
            "y0": round(min(ys), 4),
            "x1": round(max(xs), 4),
            "y1": round(max(ys), 4),
            "direction": st.get("direction", "north"),
            "steps": int(st.get("steps", 8)),
            "kind": st.get("kind", "indoor"),
        })

    objects_m = []
    for idx, obj in enumerate(bp.get("objects", []), 1):
        if "rect" in obj:
            x0p, y0p, x1p, y1p = obj["rect"]
            p_bl = pct_to_m([x0p, y1p], frame)
            p_tr = pct_to_m([x1p, y0p], frame)
            cx = round((p_bl[0] + p_tr[0]) / 2.0, 4)
            cy = round((p_bl[1] + p_tr[1]) / 2.0, 4)
            box_w = round(abs(p_tr[0] - p_bl[0]), 4)
            box_d = round(abs(p_tr[1] - p_bl[1]), 4)
            ang = float(obj.get("angle_deg", 0.0))
            w_m, d_m = (box_d, box_w) if abs((ang % 180.0) - 90.0) < 30.0 else (box_w, box_d)
        else:
            cx, cy = pct_to_m(obj["at"], frame)
            w_m, d_m = float(obj["w"]), float(obj["d"])
            ang = float(obj.get("angle_deg", 0.0))

        variant = dict(obj.get("variant") or {})
        if "poly_pct" in variant:
            variant["poly"] = poly_pct_to_m(variant.pop("poly_pct"), frame)
        if "sink_pct" in variant:
            variant["sink"] = [pct_to_m(p, frame) for p in variant.pop("sink_pct")]
        if "hob_pct" in variant:
            variant["hob"] = [pct_to_m(p, frame) for p in variant.pop("hob_pct")]
        if "fridge_rect" in variant:
            variant["fridge"] = [rect_pct_to_poly_m(r, frame) for r in variant.pop("fridge_rect")]

        objects_m.append({
            "id": obj.get("id", f"obj_{idx}"),
            "type": obj["type"],
            "room": obj.get("room", ""),
            "cx": cx,
            "cy": cy,
            "w": round(w_m, 4),
            "d": round(d_m, 4),
            "angle_deg": ang,
            "variant": variant,
            "pass_index": 1000 + idx,
        })

    all_pts = [p for r in rooms_m for p in r["poly"]] + [w["a"] for w in wall_segments] + [w["b"] for w in wall_segments]
    if not all_pts:
        raise ValueError("Blueprint must contain at least one room or wall")
    xs, ys = [p[0] for p in all_pts], [p[1] for p in all_pts]

    return {
        "version": 1,
        "id": bp["id"],
        "title": bp["title"],
        "style": bp.get("style", "emerald-garden"),
        "cut_height_m": cut_h,
        "source_frame": frame,
        "bounds_m": {
            "xmin": round(min(xs), 4),
            "xmax": round(max(xs), 4),
            "ymin": round(min(ys), 4),
            "ymax": round(max(ys), 4),
        },
        "slabs": slabs_m,
        "rooms": rooms_m,
        "walls": wall_segments,
        "openings": openings_m,
        "columns": cols_m,
        "railings": rails_m,
        "stairs": stairs_m,
        "objects": objects_m,
    }


def verify_overlay(scene: dict, img_path: Path, wall_mask_path: Path | None, out_img: Path) -> dict:
    """Draw the solved metric SceneSpec over the original 2D plan and measure wall alignment."""
    bgr = cv2.imread(str(img_path))
    if bgr is None:
        raise ValueError(f"Cannot read floor plan image: {img_path}")
    h, w = bgr.shape[:2]
    frame = scene["source_frame"]

    scale = max(1.0, 1400.0 / max(w, h))
    rw, rh = int(round(w * scale)), int(round(h * scale))
    base = cv2.resize(bgr, (rw, rh), interpolation=cv2.INTER_CUBIC if scale > 1.0 else cv2.INTER_AREA)
    canvas = (base.astype(np.float32) * 0.55 + 255.0 * 0.45).astype(np.uint8)

    def to_px(pt_m: list[float]) -> tuple[int, int]:
        u, v = m_to_px(pt_m, frame, rw, rh)
        return (int(round(u)), int(round(v)))

    use_col = {
        "bed": (240, 210, 175), "living": (180, 235, 250), "dining": (185, 240, 230),
        "kitchen": (150, 200, 255), "bath": (210, 200, 245), "laundry": (235, 230, 190),
        "hall": (220, 220, 220), "out": (190, 235, 195), "porch": (205, 225, 205),
        "balcony": (195, 230, 205), "stairs": (210, 210, 235),
    }
    tint_layer = canvas.copy()
    for rm in scene["rooms"]:
        pts = np.array([to_px(p) for p in rm["poly"]], np.int32)
        cv2.fillPoly(tint_layer, [pts], use_col.get(rm["use"], (220, 220, 220)))
    canvas = cv2.addWeighted(tint_layer, 0.30, canvas, 0.70, 0.0)

    pred_walls = np.zeros((h, w), np.uint8)
    px_per_m = ((frame["x1_pct"] - frame["x0_pct"]) / 100.0 * w) / frame["width_m"]
    for seg in scene["walls"]:
        if seg["z1"] < 1.5:
            cv2.line(canvas, to_px(seg["a"]), to_px(seg["b"]), (220, 180, 0), max(2, int(round(seg["thickness"] * px_per_m * scale))))
            continue
        th_px = max(2, int(round(seg["thickness"] * px_per_m * scale)))
        cv2.line(canvas, to_px(seg["a"]), to_px(seg["b"]), (200, 0, 210), th_px)
        q0 = tuple(int(round(v)) for v in m_to_px(seg["a"], frame, w, h))
        q1 = tuple(int(round(v)) for v in m_to_px(seg["b"], frame, w, h))
        cv2.line(pred_walls, q0, q1, 255, max(2, int(round(seg["thickness"] * px_per_m))))

    for op in scene["openings"]:
        if op["kind"] == "window":
            cv2.line(canvas, to_px(op["a"]), to_px(op["b"]), (255, 110, 0), max(3, int(round(0.10 * px_per_m * scale))))
        elif op["kind"] == "door":
            cv2.line(canvas, to_px(op["hinge"]), to_px(op["latch"]), (0, 190, 60), 2)
            if op.get("swing_to"):
                cv2.line(canvas, to_px(op["hinge"]), to_px(op["swing_to"]), (0, 140, 255), 3)

    for obj in scene["objects"]:
        cx, cy, ow, od = obj["cx"], obj["cy"], obj["w"], obj["d"]
        rad = -math.radians(obj["angle_deg"])
        ca, sa = math.cos(rad), math.sin(rad)

        def xform(lx: float, ly: float) -> list[float]:
            return [cx + lx * ca - ly * sa, cy + lx * sa + ly * ca]

        if obj.get("variant", {}).get("poly"):
            pts = np.array([to_px(p) for p in obj["variant"]["poly"]], np.int32)
            cv2.polylines(canvas, [pts], True, (20, 90, 220), 2)
        else:
            corners = [xform(-ow / 2, -od / 2), xform(ow / 2, -od / 2), xform(ow / 2, od / 2), xform(-ow / 2, od / 2)]
            pts = np.array([to_px(p) for p in corners], np.int32)
            cv2.polylines(canvas, [pts], True, (20, 90, 220), 2)
            cv2.line(canvas, to_px(corners[2]), to_px(corners[3]), (0, 0, 230), 3)
        cv2.putText(canvas, obj["type"][:6], to_px([cx, cy]), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (10, 40, 140), 1, cv2.LINE_AA)

    out_img.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_img), canvas)

    metrics: dict = {
        "walls_count": len(scene["walls"]),
        "rooms_count": len(scene["rooms"]),
        "openings_count": len(scene["openings"]),
        "objects_count": len(scene["objects"]),
    }
    if wall_mask_path and wall_mask_path.is_file():
        gt = (cv2.imread(str(wall_mask_path), cv2.IMREAD_GRAYSCALE) > 127).astype(np.uint8)
        tol_px = max(3, int(round(0.18 * px_per_m)))
        kernel = np.ones((2 * tol_px + 1, 2 * tol_px + 1), np.uint8)
        gt_d = cv2.dilate(gt, kernel) > 0
        pr_d = cv2.dilate(pred_walls, kernel) > 0
        pr = pred_walls > 0
        gt_b = gt > 0
        box = np.zeros((h, w), bool)
        x0p = int(frame["x0_pct"] / 100.0 * w) - tol_px
        x1p = int(frame["x1_pct"] / 100.0 * w) + tol_px
        y0p = int(frame["y0_pct"] / 100.0 * h) - tol_px
        y1p = int(frame["y1_pct"] / 100.0 * h) + tol_px
        box[max(0, y0p):min(h, y1p), max(0, x0p):min(w, x1p)] = True
        gt_in = gt_b & box
        precision = float((pr & gt_d).sum() / max(1, pr.sum()))
        recall = float((gt_in & pr_d).sum() / max(1, gt_in.sum()))
        f1 = 2 * precision * recall / max(1e-6, precision + recall)
        metrics.update({
            "wall_precision_within_18cm": round(precision, 4),
            "wall_recall_within_18cm": round(recall, 4),
            "wall_f1_within_18cm": round(f1, 4),
        })
    return metrics


def validate_glb(path: Path) -> dict:
    """Validate glTF 2.0 binary `.glb` header, chunk layout, and structural counts."""
    data = Path(path).read_bytes()
    if len(data) < 28:
        raise ValueError(f"Invalid GLB (too small: {len(data)} bytes): {path}")
    magic, version, total_len = struct.unpack_from("<4sII", data, 0)
    if magic != b"glTF":
        raise ValueError(f"Invalid GLB magic {magic!r}: {path}")
    if version != 2:
        raise ValueError(f"Unsupported glTF version {version}: {path}")
    if total_len != len(data):
        raise ValueError(f"GLB length mismatch ({total_len} != {len(data)}): {path}")
    json_len, chunk_type = struct.unpack_from("<I4s", data, 12)
    if chunk_type != b"JSON":
        raise ValueError(f"First GLB chunk is not JSON ({chunk_type!r}): {path}")
    doc = json.loads(data[20:20 + json_len].decode("utf-8"))
    return {
        "valid": True,
        "bytes": len(data),
        "version": doc.get("asset", {}).get("version"),
        "generator": doc.get("asset", {}).get("generator"),
        "meshes": len(doc.get("meshes") or ()),
        "nodes": len(doc.get("nodes") or ()),
        "materials": len(doc.get("materials") or ()),
    }


def merge_look_config(base_cfg: dict, override_cfg: dict | None) -> dict:
    """Deep-merge a custom Board/Reference look override onto the default Emerald look config."""
    if not override_cfg:
        return json.loads(json.dumps(base_cfg))
    out = json.loads(json.dumps(base_cfg))
    for key in ("name", "title", "background", "preset", "theme_override"):
        if key in override_cfg and override_cfg[key] is not None:
            out[key] = override_cfg[key]
    for section in ("camera", "palette", "floor_mat_by_use"):
        if isinstance(override_cfg.get(section), dict):
            merged = dict(out.get(section) or {})
            merged.update(override_cfg[section])
            out[section] = merged
            if section == "palette":
                out["palette_overrides"] = dict(override_cfg[section])
                if "theme_override" not in override_cfg:
                    out["theme_override"] = True
    return out
