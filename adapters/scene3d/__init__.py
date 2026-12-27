"""Dual-Engine Procedural 3D Floor Plan Adapter (`Three.js r187 Studio` + `Blender 5.x Cycles`).

Pure adapter package (zero imports from `core/`). Compiles a 2D floor-plan blueprint into one
canonical metric `SceneSpec v1` JSON, verifies 2D<->3D alignment, and renders identically via:
- `three`: Three.js r187 WebGL2 Studio (`N8AO 2.1` + 48-sample Softbox GI + `AgX` + PBR + `.glb` + interactive HTML)
- `blender`: Blender 5.x Cycles + OIDN via warm `rust-blender-mcp` (or `blender -b` fallback) + `.blend` + `.glb`
- `both`: Runs both engines side-by-side from the exact same `SceneSpec v1`
- `auto`: Uses `three` when Chromium + Node are available (server-fast default), falling back to `blender`
"""
from __future__ import annotations

import json
from pathlib import Path

from adapters import paths
from adapters.scene3d.blender import (
    RustBlenderSession,
    Scene3DError,
    find_blender_bin,
    find_rust_blender_mcp,
    render_blender,
)
from adapters.scene3d.solver import (
    generate_grid_and_wall_mask,
    merge_look_config,
    solve_blueprint,
    validate_glb,
    verify_overlay,
)
from adapters.scene3d.three import (
    STUDIO_RUNNER,
    VIEWER_MODULES,
    find_chrome_bin,
    find_node_bin,
    find_puppeteer_module,
    render_three_batch,
    render_three_studio,
)

__all__ = [
    "RustBlenderSession",
    "Scene3DError",
    "capabilities",
    "compile_blueprint",
    "default_look_config",
    "generate_grid_and_wall_mask",
    "merge_look_config",
    "render_blender",
    "render_floorplan",
    "render_three_batch",
    "render_three_studio",
    "solve_blueprint",
    "validate_glb",
    "verify_overlay",
]


def default_look_config() -> dict:
    """Load the shipped default Emerald Garden architectural cutaway look config."""
    return json.loads((paths.scene3d_dir() / "emerald_look.json").read_text(encoding="utf-8"))


def capabilities() -> dict:
    """Report locally available 3D engines and bundled Kit assets without spawning processes."""
    kit3d = paths.scene3d_dir()
    vendor = paths.three_studio_vendor_dir()
    chrome = find_chrome_bin()
    node = find_node_bin()
    pup = find_puppeteer_module()
    mcp = find_rust_blender_mcp()
    blender = find_blender_bin()
    kit_ok = all((kit3d / f).is_file() for f in ("emerald_look.json", "studio_engine.js", "viewer.html", "blender_floorplan.py"))
    vendor_ok = all((vendor / f).is_file() for f in VIEWER_MODULES)
    return {
        "kit_3d_ready": kit_ok,
        "three_vendor_ready": vendor_ok,
        "three_studio_ready": bool(kit_ok and vendor_ok and STUDIO_RUNNER.is_file() and node and chrome and pup),
        "blender_mcp_ready": bool(kit_ok and mcp),
        "blender_cli_ready": bool(kit_ok and blender),
        "binaries": {
            "node": str(node) if node else None,
            "chrome": str(chrome) if chrome else None,
            "puppeteer": str(pup) if pup else None,
            "rust_blender_mcp": str(mcp) if mcp else None,
            "blender": str(blender) if blender else None,
        },
    }


def compile_blueprint(
    blueprint: dict,
    out_dir: Path,
    *,
    image_path: Path | None = None,
) -> dict:
    """Compile a 2D blueprint into `scene.json` and optionally verify 2D<->3D wall alignment."""
    out = Path(out_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    scene = solve_blueprint(blueprint)
    scene_path = out / "scene.json"
    scene_path.write_text(json.dumps(scene, indent=2) + "\n", encoding="utf-8")

    result: dict = {"scene_path": str(scene_path), "scene": scene}
    src_img = image_path
    if src_img is None and isinstance(blueprint.get("source_frame"), dict) and blueprint["source_frame"].get("image"):
        cand = Path(blueprint["source_frame"]["image"])
        if cand.is_file():
            src_img = cand

    if src_img is not None and src_img.is_file():
        mask_path = out / "wall_mask.png"
        if not mask_path.is_file():
            generate_grid_and_wall_mask(src_img, out)
        overlay_path = out / "overlay_check.png"
        verify = verify_overlay(scene, src_img, mask_path if mask_path.is_file() else None, overlay_path)
        verify_path = out / "verify.json"
        verify_path.write_text(json.dumps(verify, indent=2) + "\n", encoding="utf-8")
        result["overlay_path"] = str(overlay_path)
        result["verify_path"] = str(verify_path)
        result["verify"] = verify
    return result


def render_floorplan(
    scene_path: Path,
    out_dir: Path,
    *,
    engine: str = "auto",
    look_override: dict | None = None,
    preset: str = "emerald_studio",
    three_samples: int = 48,
    cycles_samples: int = 32,
    long_edge: int = 1600,
    use_gpu: bool = False,
    blender_session: RustBlenderSession | None = None,
) -> dict:
    """Render a `SceneSpec v1` floor plan using `three`, `blender`, `both`, or `auto`."""
    if engine not in ("auto", "three", "blender", "both"):
        raise Scene3DError(f"Unsupported 3D engine `{engine}`; choose auto, three, blender, or both")

    chosen = engine
    if engine == "auto":
        caps = capabilities()
        if caps["three_studio_ready"]:
            chosen = "three"
        elif caps["blender_mcp_ready"] or caps["blender_cli_ready"]:
            chosen = "blender"
        else:
            raise Scene3DError("Neither Three.js Studio (Node+Chromium+puppeteer-core) nor Blender is available")

    out: dict = {"engine": chosen, "outputs": {}}
    if chosen in ("three", "both"):
        out["outputs"]["three"] = render_three_studio(
            scene_path,
            out_dir,
            look_override=look_override,
            preset=preset,
            samples=three_samples,
            long_edge=long_edge,
        )
    if chosen in ("blender", "both"):
        out["outputs"]["blender"] = render_blender(
            scene_path,
            out_dir,
            look_override=look_override,
            cycles_samples=cycles_samples,
            long_edge=long_edge,
            use_gpu=use_gpu,
            session=blender_session,
        )
    return out
