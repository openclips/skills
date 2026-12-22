"""Three.js r187 Studio WebGL2 Floor Plan Adapter (`N8AO 2.1` + 48-sample Softbox GI + `AgX` + PBR).

Pure adapter module (zero imports from `core/`). Uses offline vendored Three.js r187 & N8AO 2.1
from `kit/vendor/three-studio/` with a sanitized environment (zero provider API keys).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from adapters import paths
from adapters.scene3d.blender import Scene3DError
from adapters.scene3d.solver import merge_look_config

STUDIO_RUNNER = Path(__file__).resolve().with_name("three_runner.mjs")
VIEWER_MODULES = ("three.module.js", "three.core.js", "Pass.js", "N8AO.js", "postprocessing_stub.js")
KEEP_ENV = (
    "PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "USER", "LOGNAME", "SHELL",
    "CHROME_PATH", "PUPPETEER_EXECUTABLE_PATH", "OPENCLIPS_PUPPETEER_PATH",
    "npm_config_cache", "NPM_CONFIG_CACHE",
)
KEEP_ENV_PREFIXES = ("LC_", "XDG_")


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k in KEEP_ENV or k.startswith(KEEP_ENV_PREFIXES)}
    env["PUPPETEER_SKIP_DOWNLOAD"] = "1"
    env["NO_UPDATE_NOTIFIER"] = "1"
    return env


def find_node_bin() -> Path | None:
    found = shutil.which("node")
    return Path(found) if found else None


def find_chrome_bin() -> Path | None:
    """Resolve Chrome/Chromium binary from env overrides, PATH, or standard OS locations."""
    for env_key in ("CHROME_PATH", "PUPPETEER_EXECUTABLE_PATH"):
        raw = os.environ.get(env_key, "").strip()
        if raw and Path(raw).expanduser().is_file():
            return Path(raw).expanduser()
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable"):
        found = shutil.which(name)
        if found:
            return Path(found)
    for cand in (
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/google-chrome"),
    ):
        if cand.is_file():
            return cand
    return None


def find_puppeteer_module() -> Path | None:
    """Resolve an installed `puppeteer-core` or `puppeteer` module without network downloads."""
    explicit = os.environ.get("OPENCLIPS_PUPPETEER_PATH", "").strip()
    if explicit and Path(explicit).expanduser().exists():
        return Path(explicit).expanduser()
    repo_root = paths.REPO_ROOT
    for pkg in ("puppeteer-core", "puppeteer"):
        cand = repo_root / "node_modules" / pkg
        if cand.is_dir():
            return cand
    # Check npm _npx cache (e.g. pre-cached beside hyperframes in cloud-render-worker or local dev)
    cache_roots: list[Path] = []
    for env_key in ("npm_config_cache", "NPM_CONFIG_CACHE"):
        raw = os.environ.get(env_key, "").strip()
        if raw:
            cache_roots.append(Path(raw).expanduser())
    home = os.environ.get("HOME", "").strip()
    if home:
        cache_roots.append(Path(home) / ".npm")
    for root in cache_roots:
        npx_dir = root / "_npx"
        if not npx_dir.is_dir():
            continue
        for pkg in ("puppeteer-core", "puppeteer"):
            for hit in sorted(npx_dir.glob(f"*/node_modules/{pkg}")):
                if hit.is_dir():
                    return hit
    return None


def _write_viewer_bundle(scene_path: Path, look_cfg: dict, out_dir: Path) -> Path:
    """Copy a self-contained offline Studio viewer folder into `out_dir/viewer_three/`."""
    kit3d = paths.scene3d_dir()
    vendor = paths.three_studio_vendor_dir()
    vdir = out_dir / "viewer_three"
    v_vendor = vdir / "vendor"
    v_vendor.mkdir(parents=True, exist_ok=True)
    for name in ("viewer.html", "studio_engine.js"):
        shutil.copy2(kit3d / name, vdir / name)
    for name in VIEWER_MODULES:
        shutil.copy2(vendor / name, v_vendor / name)
    shutil.copy2(scene_path, vdir / "scene.json")
    (vdir / "emerald_look.json").write_text(json.dumps(look_cfg, indent=2) + "\n", encoding="utf-8")
    return vdir / "viewer.html"


def render_three_batch(jobs: list[dict], *, timeout_s: float = 180.0) -> dict:
    """Render one or more floor plans in ONE warm headless Chrome/Chromium instance."""
    if not STUDIO_RUNNER.is_file():
        raise Scene3DError(f"Missing {STUDIO_RUNNER.name}. Reinstall the complete openclips-core package.")
    node_bin = find_node_bin()
    if node_bin is None:
        raise Scene3DError("Node.js binary not found on PATH")
    chrome_bin = find_chrome_bin()
    if chrome_bin is None:
        raise Scene3DError("Chrome/Chromium executable not found (set CHROME_PATH or PUPPETEER_EXECUTABLE_PATH)")
    pup_mod = find_puppeteer_module()
    if pup_mod is None:
        raise Scene3DError("`puppeteer-core` module not found (set OPENCLIPS_PUPPETEER_PATH or install puppeteer-core)")

    kit3d = paths.scene3d_dir()
    vendor = paths.three_studio_vendor_dir()
    base_look = json.loads((kit3d / "emerald_look.json").read_text(encoding="utf-8"))

    prepared_jobs = []
    viewer_paths: dict[int, Path] = {}
    for idx, j in enumerate(jobs):
        look_cfg = merge_look_config(base_look, j.get("look_override"))
        scene_p = Path(j["scene_path"]).resolve()
        out_p = Path(j["out_dir"]).resolve()
        out_p.mkdir(parents=True, exist_ok=True)
        if j.get("write_viewer", True):
            viewer_paths[idx] = _write_viewer_bundle(scene_p, look_cfg, out_p)
        prepared_jobs.append({
            "scene_path": str(scene_p),
            "out_dir": str(out_p),
            "look_cfg": look_cfg,
            "preset": j.get("preset") or look_cfg.get("preset") or "emerald_studio",
            "samples": int(j.get("samples", 48)),
            "long_edge": int(j.get("long_edge", 1600)),
            "export_glb": bool(j.get("export_glb", True)),
            "png_name": j.get("png_name", "render_three.png"),
            "glb_name": j.get("glb_name", "model_three.glb"),
        })

    with tempfile.TemporaryDirectory(prefix="oc_three_") as tmp:
        manifest_p = Path(tmp) / "manifest.json"
        result_p = Path(tmp) / "result.json"
        manifest_p.write_text(json.dumps({
            "kit3d_dir": str(kit3d),
            "vendor_dir": str(vendor),
            "chrome_path": str(chrome_bin),
            "puppeteer_path": str(pup_mod),
            "result_path": str(result_p),
            "jobs": prepared_jobs,
        }), encoding="utf-8")

        proc = subprocess.run(
            [str(node_bin), str(STUDIO_RUNNER), str(manifest_p)],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            env=_clean_env(),
            timeout=timeout_s,
            check=False,
        )
        if proc.returncode != 0 or not result_p.is_file():
            raise Scene3DError(
                f"Three.js Studio render failed (rc={proc.returncode}): {(proc.stderr or proc.stdout)[-800:]}"
            )
        payload = json.loads(result_p.read_text(encoding="utf-8"))
        for idx, row in enumerate(payload.get("results") or ()):
            if idx in viewer_paths:
                row["viewer_path"] = str(viewer_paths[idx])
        return payload


def render_three_studio(
    scene_path: Path,
    out_dir: Path,
    *,
    look_override: dict | None = None,
    preset: str = "emerald_studio",
    samples: int = 48,
    long_edge: int = 1600,
    export_glb: bool = True,
    write_viewer: bool = True,
) -> dict:
    """Render one canonical `SceneSpec v1` floor plan with Three.js r187 Studio WebGL2."""
    res = render_three_batch([{
        "scene_path": str(scene_path),
        "out_dir": str(out_dir),
        "look_override": look_override,
        "preset": preset,
        "samples": samples,
        "long_edge": long_edge,
        "export_glb": export_glb,
        "write_viewer": write_viewer,
    }])
    return res["results"][0]
