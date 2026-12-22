"""Emerald Garden Procedural 3D Floor Plan Builder & Renderer for Blender 5.x.

Consumes canonical SceneSpec v1 (`scene.json`) + Look Palette (`emerald_look.json`).
Can be invoked BOTH:
  1. Directly inside a warm `rust-blender-mcp` headless Blender instance (`build_and_render(...)`), OR
  2. Standalone CLI: `Blender -b --factory-startup -P blender_floorplan.py -- scene.json out_dir`

Outputs:
  - scene.blend          (editable native Blender project)
  - model_blender.glb    (clean glTF 2.0 binary 3D model)
  - render_cycles.png    (Cycles GPU/Metal Emerald Garden presentation render)
  - render_eevee.png     (EEVEE-Next high-speed render for server A/B comparison)
  - camera.json          (exact projection + world_to_camera matrices)
  - timing_blender.json  (per-stage millisecond benchmarks)
"""
from __future__ import annotations

import json
import math
import random
import sys
import time
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector, geometry, noise


# --------------------------------------------------------------------------- Materials (Emerald Garden Look)
def _srgb_to_linear(hex_str: str) -> tuple[float, float, float, float]:
    h = hex_str.lstrip("#")
    srgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb) + (1.0,)


class LookMaterials:
    def __init__(self, look_cfg: dict):
        self.cfg = look_cfg
        self.p = look_cfg["palette"]
        self._cache: dict[str, bpy.types.Material] = {}

    def _principled(self, name: str, colour: str, rough: float = 0.7, **kw):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        b = m.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = _srgb_to_linear(colour)
        b.inputs["Roughness"].default_value = rough
        for k, v in kw.items():
            if k in b.inputs:
                b.inputs[k].default_value = v
        return m, b

    def _boards(self, name: str, a: str, b: str, joint: str, width: float, length: float, rough: float, grain: bool = False):
        m, bsdf = self._principled(name, a, rough)
        nt = m.node_tree
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        br = nt.nodes.new("ShaderNodeTexBrick")
        br.offset, br.squash = 0.5, 1.0
        br.inputs["Color1"].default_value = _srgb_to_linear(a)
        br.inputs["Color2"].default_value = _srgb_to_linear(b)
        br.inputs["Mortar"].default_value = _srgb_to_linear(joint)
        br.inputs["Scale"].default_value = 1.0
        br.inputs["Mortar Size"].default_value = 0.004
        br.inputs["Brick Width"].default_value = length
        br.inputs["Row Height"].default_value = width
        nt.links.new(geo.outputs["Position"], br.inputs["Vector"])

        ns = nt.nodes.new("ShaderNodeTexNoise")
        if grain:
            gm = nt.nodes.new("ShaderNodeMapping")
            gm.inputs["Scale"].default_value = (1.0, 22.0, 1.0)
            nt.links.new(geo.outputs["Position"], gm.inputs["Vector"])
            ns.inputs["Scale"].default_value = 2.2
            ns.inputs["Detail"].default_value = 5.0
            nt.links.new(gm.outputs["Vector"], ns.inputs["Vector"])
        else:
            ns.inputs["Scale"].default_value = 3.0
            nt.links.new(geo.outputs["Position"], ns.inputs["Vector"])

        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = 0.24 if grain else 0.10
        nt.links.new(br.outputs["Color"], mix.inputs["A"])
        nt.links.new(ns.outputs["Color"], mix.inputs["B"])
        nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
        return m

    def _veined(self, name: str, colour: str, vein: str):
        m, bsdf = self._principled(name, colour, 0.18)
        nt = m.node_tree
        pos = nt.nodes.new("ShaderNodeNewGeometry").outputs["Position"]
        wave = nt.nodes.new("ShaderNodeTexWave")
        wave.inputs["Scale"].default_value = 0.9
        wave.inputs["Distortion"].default_value = 9.0
        wave.inputs["Detail"].default_value = 4.0
        nt.links.new(pos, wave.inputs["Vector"])
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position, ramp.color_ramp.elements[0].color = 0.0, _srgb_to_linear(vein)
        ramp.color_ramp.elements[1].position, ramp.color_ramp.elements[1].color = 0.22, _srgb_to_linear(colour)
        nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        return m

    def _fabric(self, name: str, colour: str):
        m, bsdf = self._principled(name, colour, 0.85, **{"Sheen Weight": 0.25, "Sheen Roughness": 0.5})
        nt = m.node_tree
        tex = nt.nodes.new("ShaderNodeTexNoise")
        tex.inputs["Scale"].default_value = 380.0
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.12
        nt.links.new(tex.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
        return m

    def _wood(self, name: str, colour: str):
        m, bsdf = self._principled(name, colour, 0.48)
        nt = m.node_tree
        wave = nt.nodes.new("ShaderNodeTexWave")
        wave.inputs["Scale"].default_value = 3.0
        wave.inputs["Distortion"].default_value = 6.0
        wave.inputs["Detail"].default_value = 3.0
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = 0.06
        mix.inputs["A"].default_value = _srgb_to_linear(colour)
        nt.links.new(wave.outputs["Color"], mix.inputs["B"])
        nt.links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
        return m

    def _glass(self, name: str):
        m, bsdf = self._principled(name, self.p["glass"], 0.06, **{"Transmission Weight": 0.82, "IOR": 1.45, "Alpha": 0.35})
        nt = m.node_tree
        out = nt.nodes["Material Output"]
        lp = nt.nodes.new("ShaderNodeLightPath")
        tr = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(lp.outputs["Is Shadow Ray"], mix.inputs["Fac"])
        nt.links.new(bsdf.outputs["BSDF"], mix.inputs[1])
        nt.links.new(tr.outputs["BSDF"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
        return m

    def get(self, name: str) -> bpy.types.Material:
        if name in self._cache:
            return self._cache[name]
        p = self.p
        full = f"EG_{name}"
        if name == "oak":
            m = self._boards(full, p["oak"], p["oak_dark"], p["oak_joint"], 0.16, 1.2, 0.55, grain=True)
        elif name == "tile":
            m = self._boards(full, p["tile"], p["tile"], p["tile_joint"], 0.60, 0.60, 0.35)
        elif name == "stone":
            m = self._boards(full, p["stone"], p["stone"], p["stone_joint"], 0.75, 0.75, 0.45)
        elif name == "paving":
            m = self._boards(full, p["paving"], p["paving"], p["paving_joint"], 0.45, 0.45, 0.58)
        elif name == "deck":
            m = self._boards(full, p["deck"], p["deck_joint"], p["deck_joint"], 0.14, 2.2, 0.68, grain=True)
        elif name == "counter":
            m = self._veined(full, p["counter"], p["vein"])
        elif name == "glass":
            m = self._glass(full)
        elif name.startswith("fabric_") or name in ("linen_white", "throw", "rug", "sage", "sage_dark"):
            m = self._fabric(full, p[name])
        elif name.startswith("wood_") or name == "door":
            m = self._wood(full, p[name])
        else:
            rough = {
                "wall": 0.90, "wall_top": 0.95, "slab": 0.92, "ceramic": 0.15,
                "chrome": 0.18, "steel": 0.25, "hob": 0.14, "screen": 0.18,
                "appliance": 0.28, "frame": 0.45,
            }.get(name, 0.70)
            kw = {"Metallic": 1.0} if name in ("chrome", "steel") else {}
            m, _ = self._principled(full, p.get(name, "#CCCCCC"), rough, **kw)
        self._cache[name] = m
        return m


# --------------------------------------------------------------------------- Shell Geometry
def _prism_obj(name: str, poly: list[list[float]], z0: float, z1: float,
               side_mat: bpy.types.Material, top_mat: bpy.types.Material, coll, pass_index: int = 1):
    bm = bmesh.new()
    tris = geometry.tessellate_polygon([[Vector((x, y, 0.0)) for x, y in poly]])
    top_v = [bm.verts.new((x, y, z1)) for x, y in poly]
    for t in tris:
        try:
            f = bm.faces.new([top_v[i] for i in t])
            f.material_index = 1
        except ValueError:
            pass
    if z1 - z0 > 1e-4:
        bot_v = [bm.verts.new((x, y, z0)) for x, y in poly]
        for t in tris:
            try:
                f = bm.faces.new([bot_v[i] for i in reversed(t)])
                f.material_index = 0
            except ValueError:
                pass
        lo = [bm.verts.new((x, y, z0)) for x, y in poly]
        hi = [bm.verts.new((x, y, z1)) for x, y in poly]
        n = len(poly)
        for i in range(n):
            try:
                f = bm.faces.new((lo[i], lo[(i + 1) % n], hi[(i + 1) % n], hi[i]))
                f.material_index = 0
            except ValueError:
                pass
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        if f.material_index == 1 and f.normal.z < 0:
            f.normal_flip()
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    me.materials.append(side_mat)
    me.materials.append(top_mat)
    ob.pass_index = pass_index
    coll.objects.link(ob)
    return ob


def _segment_box_poly(a: list[float], b: list[float], thickness: float, extend: float = 0.0) -> list[list[float]]:
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 1e-5:
        return []
    ux, uy = dx / L, dy / L
    nx, ny = -uy * (thickness / 2.0), ux * (thickness / 2.0)
    ax, ay = a[0] - ux * extend, a[1] - uy * extend
    bx, by = b[0] + ux * extend, b[1] + uy * extend
    return [[ax - nx, ay - ny], [bx - nx, by - ny], [bx + nx, by + ny], [ax + nx, ay + ny]]


def _add_bm_box(bm, cx, cy, cz, sx, sy, sz, rot_z=0.0, mat_idx=0):
    g = bmesh.ops.create_cube(bm, size=1.0)
    verts = g["verts"]
    bmesh.ops.scale(bm, vec=(max(sx, 1e-3), max(sy, 1e-3), max(sz, 1e-3)), verts=verts)
    if abs(rot_z) > 1e-6:
        bmesh.ops.rotate(bm, verts=verts, cent=(0, 0, 0), matrix=Matrix.Rotation(rot_z, 3, "Z"))
    bmesh.ops.translate(bm, vec=(cx, cy, cz), verts=verts)
    if mat_idx:
        vset = set(verts)
        for f in bm.faces:
            if all(v in vset for v in f.verts):
                f.material_index = mat_idx


def build_shell(scene: dict, mats: LookMaterials, coll):
    cut = float(scene.get("cut_height_m", 2.6))
    floor_map = mats.cfg["floor_mat_by_use"]

    # 1. Floor slabs
    for i, sl in enumerate(scene.get("slabs", [])):
        z1 = sl.get("z_top", -0.01)
        z0 = z1 - sl.get("thickness", 0.28)
        _prism_obj(f"SLAB_{i}", sl["poly"], z0, z1, mats.get("slab"), mats.get("slab"), coll, pass_index=4)

    # 2. Room floors (each room gets its Emerald Garden surface)
    for rm in scene.get("rooms", []):
        mname = rm.get("floor_mat") or floor_map.get(rm["use"], "oak")
        z_off = 0.002 if rm["use"] in ("bath", "laundry", "balcony", "porch", "stairs") else 0.0
        _prism_obj(f"ROOM_{rm['id']}", rm["poly"], z_off - 0.012, z_off, mats.get(mname), mats.get(mname), coll, pass_index=4)

    # 3. Walls (batched into ONE fast bmesh per material pair for ultra-fast builds & clean GLB!)
    bm_walls = bmesh.new()
    for idx, seg in enumerate(scene.get("walls", [])):
        a, b = seg["a"], seg["b"]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        if L < 1e-4:
            continue
        th = float(seg["thickness"])
        is_vert = abs(dy) > abs(dx)
        is_sill = float(seg["z1"]) <= 1.5
        # Deterministic micro-stagger prevents Cycles BVH coplanar Z-fighting at wall corners,
        # T-junctions, and sills while remaining visually watertight (sub-pixel at 1600px).
        eps = (idx + 1) * 0.00008
        z0 = float(seg["z0"]) + (0.0010 if is_vert else 0.0) + eps * 0.6
        z1 = float(seg["z1"]) - (0.0020 if is_vert else 0.0) - eps
        th_eff = max(0.04, th - (0.0020 if is_vert else 0.0) - (0.0030 if is_sill else 0.0) - eps)
        ext = th * 0.44 if not is_sill else 0.0
        cx, cy = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
        cz = (z0 + z1) / 2.0
        ang = math.atan2(dy, dx)
        _add_bm_box(bm_walls, cx, cy, cz, L + 2 * ext, th_eff, max(0.01, z1 - z0), rot_z=ang, mat_idx=0)
    bmesh.ops.recalc_face_normals(bm_walls, faces=bm_walls.faces)
    for f in bm_walls.faces:
        if f.normal.z > 0.85:
            f.material_index = 1  # cut cap top
    me_w = bpy.data.meshes.new("WALLS")
    bm_walls.to_mesh(me_w)
    bm_walls.free()
    ob_w = bpy.data.objects.new("WALLS", me_w)
    me_w.materials.append(mats.get("wall"))
    me_w.materials.append(mats.get("wall_top"))
    ob_w.pass_index = 1
    coll.objects.link(ob_w)

    # 4. Windows (frames + glass) and Doors (open oak leaves + subtle jambs)
    bm_frame = bmesh.new()
    bm_glass = bmesh.new()
    bm_doors = bmesh.new()

    for op in scene.get("openings", []):
        if op["kind"] == "window":
            a, b = op["a"], op["b"]
            dx, dy = b[0] - a[0], b[1] - a[1]
            L = math.hypot(dx, dy)
            if L < 0.05:
                continue
            ang = math.atan2(dy, dx)
            cx, cy = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
            sill, head = float(op.get("sill", 0.85)), float(op.get("head", 2.38))
            h = max(0.1, head - sill)
            # Outer aluminum sill/head bars & side jambs
            _add_bm_box(bm_frame, cx, cy, sill + 0.025, L, 0.12, 0.05, rot_z=ang)
            _add_bm_box(bm_frame, cx, cy, head - 0.025, L, 0.12, 0.05, rot_z=ang)
            ux, uy = dx / L, dy / L
            for end_p in (a, b):
                _add_bm_box(bm_frame, end_p[0], end_p[1], sill + h / 2.0, 0.05, 0.12, h, rot_z=ang)
            # Center mullion for wider windows
            if L > 1.1:
                _add_bm_box(bm_frame, cx, cy, sill + h / 2.0, 0.04, 0.09, h, rot_z=ang)
            # Glass pane
            _add_bm_box(bm_glass, cx, cy, sill + h / 2.0, max(0.05, L - 0.06), 0.02, max(0.05, h - 0.06), rot_z=ang)

        elif op["kind"] == "door":
            hinge = op["hinge"]
            latch = op["latch"]
            w_door = math.hypot(latch[0] - hinge[0], latch[1] - hinge[1])
            if w_door < 0.25:
                continue
            dh = float(op.get("height", 2.05))
            if op.get("swing_to"):
                sx, sy = op["swing_to"][0] - hinge[0], op["swing_to"][1] - hinge[1]
                ang_leaf = math.atan2(sy, sx)
                # Slightly open at 75 deg look if swing_to is perpendicular
                lx = hinge[0] + math.cos(ang_leaf) * (w_door * 0.5)
                ly = hinge[1] + math.sin(ang_leaf) * (w_door * 0.5)
                _add_bm_box(bm_doors, lx, ly, dh / 2.0, w_door * 0.96, 0.045, dh, rot_z=ang_leaf)
            # Thin oak frame jambs aligned with the wall axis
            ang_wall = math.atan2(latch[1] - hinge[1], latch[0] - hinge[0])
            _add_bm_box(bm_doors, hinge[0], hinge[1], dh / 2.0, 0.045, 0.15, dh, rot_z=ang_wall)
            _add_bm_box(bm_doors, latch[0], latch[1], dh / 2.0, 0.045, 0.15, dh, rot_z=ang_wall)

    # 5. Glass railings
    for rl in scene.get("railings", []):
        a, b = rl["a"], rl["b"]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L = math.hypot(dx, dy)
        if L < 0.05:
            continue
        ang = math.atan2(dy, dx)
        cx, cy = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
        rh = float(rl.get("height", 1.05))
        _add_bm_box(bm_glass, cx, cy, rh / 2.0, L, 0.025, rh - 0.06, rot_z=ang)
        _add_bm_box(bm_frame, cx, cy, rh - 0.025, L, 0.05, 0.045, rot_z=ang)
        _add_bm_box(bm_frame, cx, cy, 0.03, L, 0.05, 0.06, rot_z=ang)

    for name, bm, mname, pidx in (
        ("FRAMES", bm_frame, "frame", 2),
        ("GLASS", bm_glass, "glass", 2),
        ("DOORS", bm_doors, "door", 3),
    ):
        if len(bm.verts):
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            me = bpy.data.meshes.new(name)
            bm.to_mesh(me)
            ob = bpy.data.objects.new(name, me)
            me.materials.append(mats.get(mname))
            ob.pass_index = pidx
            coll.objects.link(ob)
        bm.free()

    # 6. Columns & decorative wood slats
    bm_pil = bmesh.new()
    bm_slat = bmesh.new()
    for c in scene.get("columns", []):
        ch = float(c.get("height", cut))
        target_bm = bm_slat if c.get("kind") == "slat" else bm_pil
        _add_bm_box(target_bm, c["cx"], c["cy"], ch / 2.0, c["w"], c["d"], ch)
    for name, bm, mname in (("PILLARS", bm_pil, "wall"), ("SLATS", bm_slat, "wood_mid")):
        if len(bm.verts):
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            me = bpy.data.meshes.new(name)
            bm.to_mesh(me)
            ob = bpy.data.objects.new(name, me)
            me.materials.append(mats.get(mname))
            ob.pass_index = 1
            coll.objects.link(ob)
        bm.free()

    # 7. Stairs (crisp risers + warm oak treads for indoor stairs, stone paving for outdoor)
    for st in scene.get("stairs", []):
        bm_st = bmesh.new()
        bm_tr = bmesh.new()
        n = max(2, int(st["steps"]))
        x0, y0, x1, y1 = st["x0"], st["y0"], st["x1"], st["y1"]
        w, h = x1 - x0, y1 - y0
        d = st["direction"]
        indoor = st["kind"] != "outdoor"
        total_rise = 0.45 if not indoor else min(1.55, n * 0.18)
        z_base = -0.45 if not indoor else 0.0
        tread_th = 0.035 if indoor else 0.0
        for i in range(n):
            frac = (i + 1) / n
            z_top = z_base + frac * total_rise
            riser_h = max(0.04, z_top - tread_th - z_base)
            if d == "north":
                sy = h / n
                cy = y0 + (i + 0.5) * sy
                _add_bm_box(bm_st, (x0 + x1) / 2.0, cy, z_base + riser_h / 2.0, w - 0.01, sy * 0.94, riser_h)
                if indoor:
                    _add_bm_box(bm_tr, (x0 + x1) / 2.0, cy - 0.008, z_top - tread_th / 2.0, w, sy * 0.99, tread_th)
            elif d == "south":
                sy = h / n
                cy = y1 - (i + 0.5) * sy
                _add_bm_box(bm_st, (x0 + x1) / 2.0, cy, z_base + riser_h / 2.0, w - 0.01, sy * 0.94, riser_h)
                if indoor:
                    _add_bm_box(bm_tr, (x0 + x1) / 2.0, cy + 0.008, z_top - tread_th / 2.0, w, sy * 0.99, tread_th)
            elif d == "east":
                sx = w / n
                cx = x0 + (i + 0.5) * sx
                _add_bm_box(bm_st, cx, (y0 + y1) / 2.0, z_base + riser_h / 2.0, sx * 0.94, h - 0.01, riser_h)
                if indoor:
                    _add_bm_box(bm_tr, cx - 0.008, (y0 + y1) / 2.0, z_top - tread_th / 2.0, sx * 0.99, h, tread_th)
            else:  # west
                sx = w / n
                cx = x1 - (i + 0.5) * sx
                _add_bm_box(bm_st, cx, (y0 + y1) / 2.0, z_base + riser_h / 2.0, sx * 0.94, h - 0.01, riser_h)
                if indoor:
                    _add_bm_box(bm_tr, cx + 0.008, (y0 + y1) / 2.0, z_top - tread_th / 2.0, sx * 0.99, h, tread_th)
        bmesh.ops.recalc_face_normals(bm_st, faces=bm_st.faces)
        me = bpy.data.meshes.new(f"STAIR_{st['id']}")
        bm_st.to_mesh(me)
        bm_st.free()
        ob = bpy.data.objects.new(me.name, me)
        me.materials.append(mats.get("paving" if not indoor else "stone"))
        ob.pass_index = 6
        coll.objects.link(ob)
        if len(bm_tr.verts):
            bmesh.ops.recalc_face_normals(bm_tr, faces=bm_tr.faces)
            me_t = bpy.data.meshes.new(f"STAIR_TREADS_{st['id']}")
            bm_tr.to_mesh(me_t)
            ob_t = bpy.data.objects.new(me_t.name, me_t)
            me_t.materials.append(mats.get("wood_light"))
            ob_t.pass_index = 6
            coll.objects.link(ob_t)
        bm_tr.free()


# --------------------------------------------------------------------------- Parametric Furniture (Emerald Style)
class FurnItem:
    def __init__(self, o: dict, mats: LookMaterials, coll):
        self.o = o
        self.mats = mats
        self.coll = coll
        self.w = float(o["w"])
        self.d = float(o["d"])
        self.root = bpy.data.objects.new(f"FURN_{o['id']}", None)
        self.root.location = (o["cx"], o["cy"], 0.0)
        self.root.rotation_euler = (0.0, 0.0, -math.radians(o["angle_deg"]))
        self.root.pass_index = o["pass_index"]
        coll.objects.link(self.root)
        inv = (Matrix.Translation((o["cx"], o["cy"], 0.0)) @ Matrix.Rotation(-math.radians(o["angle_deg"]), 4, "Z")).inverted()
        self.to_local = lambda x, y: (inv @ Vector((x, y, 0.0))).to_2d()

    def part(self, name: str, bm, mat_name: str, bevel: float = 0.0, seg: int = 3, smooth: bool = False):
        me = bpy.data.meshes.new(f"F_{self.o['id']}_{name}")
        bm.to_mesh(me)
        bm.free()
        if smooth:
            me.shade_smooth()
        ob = bpy.data.objects.new(me.name, me)
        ob.data.materials.append(self.mats.get(mat_name))
        ob.parent = self.root
        ob.pass_index = self.o["pass_index"]
        if bevel > 0.002:
            mod = ob.modifiers.new("bevel", "BEVEL")
            mod.width, mod.segments, mod.limit_method = bevel, seg, "ANGLE"
        self.coll.objects.link(ob)
        return ob

    def box(self, name, x0, y0, z0, x1, y1, z1, mat_name, bevel=0.0, seg=3, smooth=False):
        sx, sy, sz = max(x1 - x0, 1e-3), max(y1 - y0, 1e-3), max(z1 - z0, 1e-3)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)
        bmesh.ops.translate(bm, vec=((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2), verts=bm.verts)
        return self.part(name, bm, mat_name, min(bevel, 0.42 * min(sx, sy, sz)), seg, smooth)

    def cyl(self, name, cx, cy, z0, z1, rx, ry, mat_name, verts=28, bevel=0.0):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, segments=verts, radius1=1.0, radius2=1.0, depth=1.0)
        bmesh.ops.scale(bm, vec=(rx, ry, max(z1 - z0, 1e-3)), verts=bm.verts)
        bmesh.ops.translate(bm, vec=(cx, cy, (z0 + z1) / 2), verts=bm.verts)
        return self.part(name, bm, mat_name, min(bevel, 0.42 * (z1 - z0)), 2, smooth=True)

    def prism(self, name, pts, z0, z1, mat_name, bevel=0.0):
        bm = bmesh.new()
        tris = geometry.tessellate_polygon([[Vector((x, y, 0.0)) for x, y in pts]])
        top_v = [bm.verts.new((x, y, z1)) for x, y in pts]
        bot_v = [bm.verts.new((x, y, z0)) for x, y in pts]
        for t in tris:
            try:
                bm.faces.new([top_v[i] for i in t])
                bm.faces.new([bot_v[i] for i in reversed(t)])
            except ValueError:
                pass
        lo = [bm.verts.new((x, y, z0)) for x, y in pts]
        hi = [bm.verts.new((x, y, z1)) for x, y in pts]
        n = len(pts)
        for i in range(n):
            try:
                bm.faces.new((lo[i], lo[(i + 1) % n], hi[(i + 1) % n], hi[i]))
            except ValueError:
                pass
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        return self.part(name, bm, mat_name, bevel, 2)

    def local_poly(self):
        p = self.o.get("variant", {}).get("poly")
        return [tuple(self.to_local(x, y)) for x, y in p] if p else None


def _build_bed(it: FurnItem):
    w, d = it.w, it.d
    hb, yh = 0.08, d / 2.0
    it.box("headboard", -w / 2 - 0.03, yh - hb, 0.0, w / 2 + 0.03, yh, 1.05, "fabric_beige", 0.025)
    it.box("base", -w / 2, -d / 2, 0.0, w / 2, yh - hb, 0.28, "wood_light", 0.012)
    it.box("mattress", -w / 2 + 0.02, -d / 2 + 0.02, 0.28, w / 2 - 0.02, yh - hb - 0.01, 0.48, "linen_white", 0.05, 3, smooth=True)
    it.box("duvet", -w / 2 + 0.005, -d / 2 + 0.005, 0.46, w / 2 - 0.005, yh - hb - 0.52, 0.55, "linen_white", 0.04, 3, smooth=True)
    it.box("throw", -w / 2 - 0.01, -d / 2 - 0.01, 0.49, w / 2 + 0.01, -d / 2 + 0.42, 0.575, "sage", 0.03, 3, smooth=True)
    n = int(it.o.get("variant", {}).get("pillows", 1 if w < 1.25 else 2))
    pw = (w - 0.16) / n - 0.06
    for i in range(n):
        px = -w / 2 + 0.08 + (i + 0.5) * (w - 0.16) / n
        it.box(f"p{i}", px - pw / 2, yh - hb - 0.42, 0.48, px + pw / 2, yh - hb - 0.06, 0.64,
               "linen_white" if i % 2 == 0 or n == 1 else "fabric_cream", 0.06, 3, smooth=True)
    if n >= 2:
        it.box("cushion", -0.20, yh - hb - 0.50, 0.53, 0.20, yh - hb - 0.35, 0.68, "sage", 0.05, 3, smooth=True)


def _build_nightstand(it: FurnItem):
    w, d = max(it.w, 0.36), max(it.d, 0.36)
    it.box("body", -w / 2, -d / 2, 0.0, w / 2, d / 2, 0.48, "wood_mid", 0.01)
    r = max(min(w, d) * 0.24, 0.09)
    it.cyl("lbase", 0, 0, 0.48, 0.62, 0.035, 0.035, "pot", 16)
    it.cyl("lshade", 0, 0, 0.58, 0.76, r, r, "lamp", 24)


def _build_wardrobe(it: FurnItem):
    """Open-top Emerald Garden wardrobe with hanging clothes."""
    w, d, h, t = it.w, it.d, 2.15, 0.025
    it.box("back", -w / 2, d / 2 - t, 0.0, w / 2, d / 2, h, "cabinet", 0.005)
    it.box("left", -w / 2, -d / 2, 0.0, -w / 2 + t, d / 2, h, "cabinet", 0.005)
    it.box("right", w / 2 - t, -d / 2, 0.0, w / 2, d / 2, h, "cabinet", 0.005)
    it.box("bot", -w / 2, -d / 2, 0.0, w / 2, d / 2, 0.08, "cabinet")
    it.box("rail", -w / 2 + t, -0.01, 1.78, w / 2 - t, 0.01, 1.80, "chrome")
    tones = ("fabric_cream", "fabric_beige", "linen_white", "fabric_taupe", "sage")
    n = max(3, int((w - 2 * t) / 0.095))
    for i in range(n):
        if i % 7 == 3:
            continue
        x = -w / 2 + t + (i + 0.5) * (w - 2 * t) / n
        it.box(f"cl{i}", x - 0.018, -d / 2 + 0.06, 0.95 + 0.08 * ((i * 5) % 3),
               x + 0.018, d / 2 - 0.06, 1.76, tones[(i * 3) % len(tones)], 0.008)


def _build_sofa(it: FurnItem):
    w, d = it.w, it.d
    p = it.local_poly()
    seat_h, back_h = 0.42, 0.76
    if p and len(p) > 4:
        it.prism("base", p, 0.05, seat_h - 0.12, "fabric_cream", 0.025)
        it.prism("seat", p, seat_h - 0.12, seat_h, "fabric_cream", 0.04)
        # Put backrest along the two longest outer edges
        xs, ys = [q[0] for q in p], [q[1] for q in p]
        cx_p, cy_p = sum(xs) / len(xs), sum(ys) / len(ys)
        edges = []
        for i in range(len(p)):
            a, b = p[i], p[(i + 1) % len(p)]
            edges.append((math.hypot(b[0] - a[0], b[1] - a[1]), a, b))
        edges.sort(key=lambda e: -e[0])
        for k, (L, a, b) in enumerate(edges[:2]):
            nx, ny = (b[1] - a[1]) / L, -(b[0] - a[0]) / L
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            if nx * (cx_p - mx) + ny * (cy_p - my) < 0:
                nx, ny = -nx, -ny
            q = [a, b, (b[0] + nx * 0.22, b[1] + ny * 0.22), (a[0] + nx * 0.22, a[1] + ny * 0.22)]
            it.prism(f"back{k}", q, seat_h - 0.12, back_h, "fabric_cream", 0.04)
            for j, t in enumerate((0.25, 0.75) if L > 1.6 else (0.5,)):
                px, py = a[0] + (b[0] - a[0]) * t + nx * 0.30, a[1] + (b[1] - a[1]) * t + ny * 0.30
                it.box(f"pil{k}_{j}", px - 0.18, py - 0.18, seat_h, px + 0.18, py + 0.18, seat_h + 0.28,
                       ("sage", "fabric_beige", "linen_white")[(k + j) % 3], 0.05, 3, smooth=True)
        return
    arm = 0.16 if w > 1.2 else 0.10
    it.box("base", -w / 2, -d / 2, 0.05, w / 2, d / 2, seat_h - 0.12, "fabric_cream", 0.025)
    it.box("back", -w / 2, d / 2 - 0.22, seat_h - 0.12, w / 2, d / 2, back_h, "fabric_cream", 0.05, 3, smooth=True)
    it.box("arm_l", -w / 2, -d / 2, seat_h - 0.12, -w / 2 + arm, d / 2, 0.62, "fabric_cream", 0.04, 3, smooth=True)
    it.box("arm_r", w / 2 - arm, -d / 2, seat_h - 0.12, w / 2, d / 2, 0.62, "fabric_cream", 0.04, 3, smooth=True)
    n = max(1, round((w - 2 * arm) / 0.75))
    cw = (w - 2 * arm) / n
    for i in range(n):
        x = -w / 2 + arm + i * cw
        it.box(f"s{i}", x + 0.01, -d / 2 + 0.02, seat_h - 0.12, x + cw - 0.01, d / 2 - 0.22, seat_h, "fabric_cream", 0.045, 3, smooth=True)
    if w > 1.2:
        for i, px in enumerate((-w / 2 + arm + 0.26, w / 2 - arm - 0.26)):
            it.box(f"pil{i}", px - 0.18, d / 2 - 0.35, seat_h, px + 0.18, d / 2 - 0.20, seat_h + 0.32,
                   "sage" if i == 0 else "fabric_beige", 0.05, 3, smooth=True)


def _build_armchair(it: FurnItem):
    w, d = it.w, it.d
    it.box("base", -w / 2, -d / 2, 0.06, w / 2, d / 2, 0.28, "fabric_beige", 0.03)
    it.box("seat", -w / 2 + 0.10, -d / 2 + 0.03, 0.28, w / 2 - 0.10, d / 2 - 0.16, 0.42, "fabric_cream", 0.045, 3, smooth=True)
    it.box("back", -w / 2, d / 2 - 0.17, 0.28, w / 2, d / 2, 0.75, "fabric_cream", 0.05, 3, smooth=True)
    it.box("arm_l", -w / 2, -d / 2, 0.28, -w / 2 + 0.10, d / 2, 0.58, "fabric_cream", 0.04, 3, smooth=True)
    it.box("arm_r", w / 2 - 0.10, -d / 2, 0.28, w / 2, d / 2, 0.58, "fabric_cream", 0.04, 3, smooth=True)


def _build_kitchen(it: FurnItem):
    v = it.o.get("variant", {})
    island = bool(v.get("island"))
    p = it.local_poly() or [(-it.w / 2, -it.d / 2), (it.w / 2, -it.d / 2), (it.w / 2, it.d / 2), (-it.w / 2, it.d / 2)]
    it.prism("plinth", p, 0.0, 0.10, "metal_dark")
    it.prism("fronts", p, 0.10, 0.86, "cabinet" if island else "wood_light", 0.004)
    it.prism("worktop", p, 0.86, 0.90, "counter", 0.004)
    for i, (sx, sy) in enumerate(v.get("sink", [])):
        x, y = it.to_local(sx, sy)
        it.box(f"sink{i}", x - 0.26, y - 0.20, 0.895, x + 0.26, y + 0.20, 0.905, "steel", 0.005)
        it.box(f"sink_in{i}", x - 0.22, y - 0.16, 0.902, x + 0.22, y + 0.16, 0.909, "cavity", 0.008)
        it.cyl(f"tap{i}", x, y + 0.20, 0.90, 1.15, 0.016, 0.016, "chrome", 12)
    for i, (hx, hy) in enumerate(v.get("hob", [])):
        x, y = it.to_local(hx, hy)
        it.box(f"hob{i}", x - 0.29, y - 0.25, 0.90, x + 0.29, y + 0.25, 0.910, "hob", 0.004)


def _build_dining_set(it: FurnItem):
    v = it.o.get("variant", {})
    tw = float(v.get("table_w_m", it.w))
    td = float(v.get("table_d_m", it.d))
    seats = int(v.get("seats", 6))
    it.box("top", -tw / 2, -td / 2, 0.71, tw / 2, td / 2, 0.75, "wood_light", 0.01)
    lx, ly = tw / 2 - 0.08, td / 2 - 0.08
    for i, (x, y) in enumerate(((-lx, -ly), (lx, -ly), (-lx, ly), (lx, ly))):
        it.box(f"leg{i}", x - 0.025, y - 0.025, 0.0, x + 0.025, y + 0.025, 0.71, "wood_mid")

    def add_chair(name, cx, cy, away_rad):
        bm = bmesh.new()
        for x0, y0, z0, x1, y1, z1 in ((-0.21, -0.21, 0.42, 0.21, 0.21, 0.47), (-0.21, 0.16, 0.47, 0.21, 0.21, 0.84)):
            g = bmesh.ops.create_cube(bm, size=1.0)["verts"]
            bmesh.ops.scale(bm, vec=(x1 - x0, y1 - y0, z1 - z0), verts=g)
            bmesh.ops.translate(bm, vec=((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2), verts=g)
        bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(away_rad - math.pi / 2, 3, "Z"))
        bmesh.ops.translate(bm, vec=(cx, cy, 0.0), verts=bm.verts)
        it.part(name, bm, "fabric_cream", 0.018, 2)
        it.cyl(f"{name}_l", cx, cy, 0.0, 0.42, 0.03, 0.03, "wood_mid", 12)

    side_n = 2 if seats >= 4 else 1
    for sgn in (-1, 1):
        for k in range(side_n):
            cx = -tw / 2 + (k + 0.5) * (tw / side_n)
            cy = sgn * (td / 2 + 0.26)
            add_chair(f"ch_{sgn}_{k}", cx, cy, math.pi / 2 if sgn > 0 else -math.pi / 2)
    if seats >= 6:
        add_chair("ch_w", -(tw / 2 + 0.26), 0.0, math.pi)
        add_chair("ch_e", (tw / 2 + 0.26), 0.0, 0.0)


def _build_plant(it: FurnItem):
    r = min(it.w, it.d) * 0.32
    it.cyl("pot", 0, 0, 0.0, 0.34, r, r, "pot", 20, 0.01)
    bm = bmesh.new()
    rnd = random.Random(hash(it.o["id"]) & 0xFFFF)
    for _ in range(18):
        a = rnd.uniform(0, 2 * math.pi)
        lean = rnd.uniform(0.14, r * 1.45)
        h = rnd.uniform(0.55, 0.95)
        b0 = Vector((math.cos(a) * 0.03, math.sin(a) * 0.03, 0.30))
        tip = Vector((math.cos(a) * lean, math.sin(a) * lean, h))
        side = Vector((-math.sin(a), math.cos(a), 0.0)) * 0.045
        mid = (b0 + tip) * 0.5 + Vector((0, 0, 0.12))
        vs = [bm.verts.new(b0 - side), bm.verts.new(b0 + side), bm.verts.new(mid + side * 0.8), bm.verts.new(mid - side * 0.8)]
        tv = bm.verts.new(tip)
        bm.faces.new(vs)
        bm.faces.new((vs[3], vs[2], tv))
    it.part("leaves", bm, "plant")


def build_furniture(scene: dict, mats: LookMaterials, coll):
    for o in scene.get("objects", []):
        it = FurnItem(o, mats, coll)
        t = o["type"]
        if t == "bed":
            _build_bed(it)
        elif t == "nightstand":
            _build_nightstand(it)
        elif t == "wardrobe":
            _build_wardrobe(it)
        elif t == "sofa":
            _build_sofa(it)
        elif t == "armchair":
            _build_armchair(it)
        elif t == "kitchen":
            _build_kitchen(it)
        elif t == "dining_set":
            _build_dining_set(it)
        elif t == "plant":
            _build_plant(it)
        elif t == "low_table":
            it.box("top", -it.w / 2, -it.d / 2, 0.36, it.w / 2, it.d / 2, 0.40, "wood_light", 0.01)
            lx, ly = it.w / 2 - 0.06, it.d / 2 - 0.06
            for i, (x, y) in enumerate(((-lx, -ly), (lx, -ly), (-lx, ly), (lx, ly))):
                it.box(f"l{i}", x - 0.02, y - 0.02, 0.0, x + 0.02, y + 0.02, 0.36, "wood_mid")
        elif t == "side_table":
            r = min(it.w, it.d) * 0.46
            it.cyl("top", 0, 0, 0.48, 0.52, r, r, "wood_light", 24, 0.008)
            it.cyl("stem", 0, 0, 0.0, 0.48, 0.03, 0.03, "metal_dark", 12)
        elif t == "stool":
            r = min(it.w, it.d) * 0.46
            it.cyl("seat", 0, 0, 0.62, 0.68, r, r, "fabric_beige", 20, 0.01)
            it.cyl("stem", 0, 0, 0.0, 0.62, 0.024, 0.024, "metal_dark", 12)
        elif t == "rug":
            it.box("rug", -it.w / 2, -it.d / 2, 0.003, it.w / 2, it.d / 2, 0.015, "rug", 0.004)
        elif t == "unit":
            it.box("body", -it.w / 2, -it.d / 2, 0.0, it.w / 2, it.d / 2, 0.72, "wood_light", 0.01)
        elif t == "tv":
            it.box("scr", -it.w / 2, it.d / 2 - 0.05, 0.78, it.w / 2, it.d / 2, 1.52, "screen", 0.005)
        elif t == "fridge":
            it.box("body", -it.w / 2, -it.d / 2, 0.0, it.w / 2, it.d / 2, 1.95, "appliance", 0.015)
        elif t == "desk":
            it.box("top", -it.w / 2, -it.d / 2, 0.72, it.w / 2, it.d / 2, 0.76, "wood_light", 0.006)
            it.box("ll", -it.w / 2, -it.d / 2 + 0.04, 0.0, -it.w / 2 + 0.04, it.d / 2 - 0.04, 0.72, "wood_mid")
            it.box("lr", it.w / 2 - 0.04, -it.d / 2 + 0.04, 0.0, it.w / 2, it.d / 2 - 0.04, 0.72, "wood_mid")
            it.box("lap", -0.17, -0.05, 0.76, 0.17, 0.17, 0.78, "metal_dark", 0.004)
        elif t == "wc":
            w, d = min(it.w, 0.42), min(it.d, 0.62)
            it.box("tank", -w / 2, d / 2 - 0.18, 0.34, w / 2, d / 2, 0.78, "ceramic", 0.02)
            it.cyl("bowl", 0, -0.06, 0.0, 0.40, w * 0.46, d * 0.40, "ceramic", 28, 0.015)
            it.cyl("lid", 0, -0.06, 0.40, 0.43, w * 0.44, d * 0.38, "ceramic", 28, 0.008)
        elif t == "basin":
            it.box("van", -it.w / 2, -it.d / 2, 0.38, it.w / 2, it.d / 2, 0.82, "wood_mid", 0.008)
            it.box("top", -it.w / 2, -it.d / 2, 0.82, it.w / 2, it.d / 2, 0.85, "ceramic", 0.006)
            bw, bd = min(0.24, it.w * 0.38), min(0.18, it.d * 0.38)
            it.box("bowl", -bw, -bd, 0.85, bw, bd, 0.94, "ceramic", 0.03, 3, smooth=True)
            it.box("in", -bw + 0.03, -bd + 0.03, 0.935, bw - 0.03, bd - 0.03, 0.945, "cavity", 0.02)
            it.cyl("tap", 0, it.d / 2 - 0.05, 0.85, 1.06, 0.015, 0.015, "chrome", 12)
        elif t == "bathtub":
            it.box("tub", -it.w / 2, -it.d / 2, 0.0, it.w / 2, it.d / 2, 0.56, "ceramic", 0.04, 3)
            it.box("in", -it.w / 2 + 0.07, -it.d / 2 + 0.07, 0.40, it.w / 2 - 0.07, it.d / 2 - 0.07, 0.565, "cavity", 0.08, 4, smooth=True)
        elif t == "shower":
            it.box("tray", -it.w / 2, -it.d / 2, 0.0, it.w / 2, it.d / 2, 0.06, "ceramic", 0.01)
            it.box("glass", -it.w / 2, -it.d / 2, 0.06, it.w / 2, -it.d / 2 + 0.025, 2.05, "glass")
            it.cyl("drain", 0, 0, 0.055, 0.068, 0.05, 0.05, "chrome", 16)
            it.cyl("head", 0, it.d / 2 - 0.14, 1.85, 1.88, 0.10, 0.10, "chrome", 20)
        elif t == "washer":
            it.box("body", -it.w / 2, -it.d / 2, 0.0, it.w / 2, it.d / 2, 0.85, "appliance", 0.015)
            it.cyl("dial", 0, 0, 0.85, 0.865, min(it.w, it.d) * 0.28, min(it.w, it.d) * 0.28, "cavity", 24)


# --------------------------------------------------------------------------- Camera, Lighting, Rendering
def setup_camera_and_light(scene: dict, look_cfg: dict, size: tuple[int, int]):
    b = scene["bounds_m"]
    cx, cy = (b["xmin"] + b["xmax"]) / 2.0, (b["ymin"] + b["ymax"]) / 2.0
    cut = float(scene.get("cut_height_m", 2.6))
    target = Vector((cx, cy, cut * 0.38))

    cam_cfg = look_cfg["camera"]
    pitch_rad = math.radians(float(cam_cfg["pitch_deg"]))
    lens = float(cam_cfg["lens_mm"])
    sensor_w = float(cam_cfg["sensor_width_mm"])
    margin = float(cam_cfg["margin"])
    sensor_h = sensor_w * size[1] / size[0]

    pts = [Vector((x, y, z)) for x in (b["xmin"], b["xmax"]) for y in (b["ymin"], b["ymax"]) for z in (-0.3, cut)]
    cam = bpy.data.objects.new("EG_CAMERA", bpy.data.cameras.new("EG_CAMERA"))
    bpy.context.scene.collection.objects.link(cam)
    cam.data.lens = lens
    cam.data.sensor_fit = "HORIZONTAL"
    cam.data.sensor_width = sensor_w
    cam.data.clip_start, cam.data.clip_end = 0.5, 1000.0
    cam.rotation_mode = "QUATERNION"

    # Camera looks North (+Y up in image) from South at 73 deg pitch below horizon
    u = Vector((0.0, 1.0, 0.0))

    def place(dist: float):
        cam.location = target - u * dist * math.cos(pitch_rad) + Vector((0.0, 0.0, dist * math.sin(pitch_rad)))
        cam.rotation_quaternion = (target - cam.location).to_track_quat("-Z", "Y")
        inv = (Matrix.Translation(cam.location) @ cam.rotation_quaternion.to_matrix().to_4x4()).inverted()
        xy = [inv @ q for q in pts]
        xs = [-v.x / v.z * lens for v in xy]
        ys = [-v.y / v.z * lens for v in xy]
        return xs, ys

    lo, hi = 4.0, 400.0
    for _ in range(55):
        dist = (lo + hi) / 2.0
        xs, ys = place(dist)
        fill = max((max(xs) - min(xs)) / sensor_w, (max(ys) - min(ys)) / sensor_h) / (1.0 - 2.0 * margin)
        lo, hi = (dist, hi) if fill > 1.0 else (lo, dist)
    xs, ys = place(dist)
    cam.data.shift_x = (max(xs) + min(xs)) / 2.0 / sensor_w
    cam.data.shift_y = (max(ys) + min(ys)) / 2.0 / sensor_w

    sc = bpy.context.scene
    sc.camera = cam

    # Soft studio daylight (exact Emerald Garden setup)
    w = bpy.data.worlds.new("EG_DAYLIGHT")
    w.use_nodes = True
    w.node_tree.nodes["Background"].inputs[0].default_value = (0.90, 0.89, 0.87, 1.0)
    w.node_tree.nodes["Background"].inputs[1].default_value = 1.25
    sc.world = w

    sun = bpy.data.objects.new("EG_SUN", bpy.data.lights.new("EG_SUN", "SUN"))
    sun.data.energy = 1.85
    sun.data.angle = math.radians(24.0)
    a, e = math.radians(-40.0), math.radians(62.0)
    sun.rotation_mode = "QUATERNION"
    sun.rotation_quaternion = Vector((math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e))).to_track_quat("Z", "Y")
    sc.collection.objects.link(sun)

    # Shadow catcher ground under slab
    pad = 25.0
    zg = -0.30
    me_g = bpy.data.meshes.new("EG_GROUND")
    me_g.from_pydata([(b["xmin"] - pad, b["ymin"] - pad, zg), (b["xmax"] + pad, b["ymin"] - pad, zg),
                      (b["xmax"] + pad, b["ymax"] + pad, zg), (b["xmin"] - pad, b["ymax"] + pad, zg)], [], [(0, 1, 2, 3)])
    ob_g = bpy.data.objects.new("EG_GROUND", me_g)
    sc.collection.objects.link(ob_g)
    ob_g.is_shadow_catcher = True

    bpy.context.view_layer.update()
    return cam, ob_g


def _composite_over_bg(path: Path, bg_hex: str):
    import numpy as np
    img = bpy.data.images.load(str(path))
    px = np.empty(len(img.pixels), np.float32)
    img.pixels.foreach_get(px)
    px = px.reshape(-1, 4)
    a = px[:, 3:4]
    bg = np.array([int(bg_hex.lstrip("#")[i:i + 2], 16) / 255.0 for i in (0, 2, 4)], np.float32)
    px[:, :3] = px[:, :3] * a + bg * (1.0 - a)
    px[:, 3] = 1.0
    img.pixels.foreach_set(px.ravel())
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def _merge_look(base_cfg: dict, override_cfg: dict | None) -> dict:
    if not override_cfg:
        return base_cfg
    out = dict(base_cfg)
    for k in ("name", "title", "background", "preset"):
        if k in override_cfg and override_cfg[k] is not None:
            out[k] = override_cfg[k]
    for sub in ("camera", "palette", "floor_mat_by_use"):
        merged = dict(base_cfg.get(sub) or {})
        if isinstance(override_cfg.get(sub), dict):
            merged.update(override_cfg[sub])
        out[sub] = merged
    return out


def build_and_render(scene_path: str, look_path: str, out_dir: str,
                     cycles_samples: int = 32, long_edge: int = 1600, render_eevee: bool = False,
                     use_gpu: bool = False, look_override_path: str | None = None) -> dict:
    t_total = time.perf_counter()
    scene = json.loads(Path(scene_path).read_text(encoding="utf-8"))
    look_cfg = json.loads(Path(look_path).read_text(encoding="utf-8"))
    if look_override_path and Path(look_override_path).is_file():
        look_cfg = _merge_look(look_cfg, json.loads(Path(look_override_path).read_text(encoding="utf-8")))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # Reset scene cleanly (keeps warm Blender instance fast!)
    t0 = time.perf_counter()
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene

    # Aspect-matched resolution based on floorplan footprint (1600px long edge for crisp speed+quality)
    b = scene["bounds_m"]
    fw, fh = (b["xmax"] - b["xmin"]), (b["ymax"] - b["ymin"])
    aspect = (fw + 1.2) / (fh + 1.2)
    if aspect >= 1.0:
        rw, rh = long_edge, int(round(long_edge / aspect / 2.0)) * 2
    else:
        rh, rw = long_edge, int(round(long_edge * aspect / 2.0)) * 2
    rw, rh = max(768, rw), max(768, rh)
    size = (rw, rh)

    coll = bpy.data.collections.new("FLOORPLAN")
    sc.collection.children.link(coll)
    mats = LookMaterials(look_cfg)
    build_shell(scene, mats, coll)
    build_furniture(scene, mats, coll)
    cam, catcher = setup_camera_and_light(scene, look_cfg, size)
    dt_build = (time.perf_counter() - t0) * 1000.0

    # Save native .blend
    t0 = time.perf_counter()
    blend_path = out / "scene.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    dt_blend = (time.perf_counter() - t0) * 1000.0

    # Export clean GLB (exclude shadow catcher so GLB viewer is clean!)
    t0 = time.perf_counter()
    catcher.hide_viewport = True
    catcher.hide_render = True
    glb_path = out / "model_blender.glb"
    bpy.ops.export_scene.gltf(
        filepath=str(glb_path),
        export_format="GLB",
        use_visible=True,
        export_materials="EXPORT",
        export_cameras=False,
        export_lights=False,
    )
    catcher.hide_viewport = False
    catcher.hide_render = False
    dt_glb = (time.perf_counter() - t0) * 1000.0

    # Common color management & resolution
    sc.render.resolution_x, sc.render.resolution_y = size
    sc.render.resolution_percentage = 100
    sc.render.film_transparent = True
    sc.render.image_settings.color_mode = "RGBA"
    sc.view_settings.view_transform = "AgX"
    looks = [i.identifier for i in sc.view_settings.bl_rna.properties["look"].enum_items]
    sc.view_settings.look = "AgX - Medium High Contrast" if "AgX - Medium High Contrast" in looks else "None"
    sc.view_settings.exposure = 0.15

    # Render Cycles (CPU + OIDN CPU-safe for headless Linux/macOS servers; GPU opt-in via use_gpu=True)
    t0 = time.perf_counter()
    sc.render.engine = "CYCLES"
    if use_gpu:
        sc.cycles.device = "CPU"
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            for backend in ("OPTIX", "CUDA", "HIP", "METAL"):
                try:
                    prefs.compute_device_type = backend
                    prefs.refresh_devices()
                except Exception:
                    continue
                matched = [d for d in prefs.devices if d.type == backend]
                if matched:
                    for d in prefs.devices:
                        d.use = (d.type == backend)
                    sc.cycles.device = "GPU"
                    break
        except Exception:
            sc.cycles.device = "CPU"
    else:
        sc.cycles.device = "CPU"
    sc.cycles.samples = cycles_samples
    sc.cycles.use_adaptive_sampling = True
    sc.cycles.adaptive_threshold = 0.03
    sc.cycles.use_denoising = True
    if hasattr(sc.cycles, "denoising_use_gpu"):
        sc.cycles.denoising_use_gpu = bool(use_gpu)
    sc.cycles.max_bounces = 6
    sc.cycles.diffuse_bounces = 3
    sc.cycles.glossy_bounces = 2
    sc.cycles.transparent_max_bounces = 16
    cycles_path = out / "render_cycles.png"
    sc.render.filepath = str(cycles_path)
    bpy.ops.render.render(write_still=True)
    _composite_over_bg(cycles_path, look_cfg["background"])
    dt_cycles = (time.perf_counter() - t0) * 1000.0

    # Render EEVEE-Next (optional fast server benchmark)
    dt_eevee = None
    eevee_path = out / "render_eevee.png"
    if render_eevee:
        t0 = time.perf_counter()
        engines = [i.identifier for i in sc.render.bl_rna.properties["engine"].enum_items]
        eevee_id = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in engines else "BLENDER_EEVEE"
        sc.render.engine = eevee_id
        # EEVEE has no shadow catcher; use cream world background & cream ground plane
        sc.render.film_transparent = False
        sc.render.image_settings.color_mode = "RGB"
        catcher.is_shadow_catcher = False
        bg_mat = bpy.data.materials.new("EG_EEVEE_BG")
        bg_mat.use_nodes = True
        bsdf = bg_mat.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = _srgb_to_linear(look_cfg["background"])
        bsdf.inputs["Roughness"].default_value = 1.0
        catcher.data.materials.append(bg_mat)
        sc.world.node_tree.nodes["Background"].inputs[0].default_value = _srgb_to_linear(look_cfg["background"])
        sc.render.filepath = str(eevee_path)
        try:
            bpy.ops.render.render(write_still=True)
            dt_eevee = round((time.perf_counter() - t0) * 1000.0, 2)
        except Exception as e:
            dt_eevee = f"error: {e}"

    # Write camera JSON
    dg = bpy.context.evaluated_depsgraph_get()
    cam_meta = {
        "size": list(size),
        "lens_mm": cam.data.lens,
        "pitch_deg": look_cfg["camera"]["pitch_deg"],
        "location": [round(v, 4) for v in cam.location],
        "world_to_camera": [[round(v, 6) for v in row] for row in cam.matrix_world.inverted()],
        "projection": [[round(v, 6) for v in row] for row in cam.calc_matrix_camera(dg, x=size[0], y=size[1])],
    }
    (out / "camera.json").write_text(json.dumps(cam_meta, indent=2) + "\n")

    timing = {
        "id": scene["id"],
        "resolution": list(size),
        "cycles_device": sc.cycles.device,
        "cycles_samples": cycles_samples,
        "build_ms": round(dt_build, 2),
        "blend_save_ms": round(dt_blend, 2),
        "glb_export_ms": round(dt_glb, 2),
        "cycles_render_ms": round(dt_cycles, 2),
        "eevee_render_ms": dt_eevee,
        "total_ms": round((time.perf_counter() - t_total) * 1000.0, 2),
        "blend_kb": round(blend_path.stat().st_size / 1024.0, 1),
        "glb_kb": round(glb_path.stat().st_size / 1024.0, 1),
        "mesh_objects": sum(1 for o in bpy.data.objects if o.type == "MESH"),
    }
    (out / "timing_blender.json").write_text(json.dumps(timing, indent=2) + "\n")
    return timing


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:]
    res = build_and_render(argv[0], argv[1], argv[2])
    print(json.dumps(res, indent=2))
