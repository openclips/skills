#!/usr/bin/env python3
"""Fast (<1s) OpenClips local environment health check (`make doctor`).

Verifies Python version, runtime imports (including `fontTools`), `ffmpeg`/`ffprobe`,
render engines (HyperFrames / EffectCraft), and configured media providers without running
the test suite or printing any secret values.
"""
from __future__ import annotations

import argparse
import importlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters import env as adapter_env, renderer  # noqa: E402
from core import data, plans  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenClips local environment health check.")
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Reclaim legacy per-run .hyperframes-cache directories and orphaned HyperFrames history blobs.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="With --clean, report reclaimable bytes without deleting anything.",
    )
    parser.add_argument(
        "--workspace",
        default="",
        help="Workspace root to inspect/clean (defaults to OPENCLIPS_WORKSPACE or ~/.local/share/openclips/workspace).",
    )
    args = parser.parse_args(argv)

    ok_core = True
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    py_ok = sys.version_info >= (3, 12)
    print(f"[{'OK' if py_ok else 'FAIL'}] Python {py_ver} ({sys.executable})")
    if not py_ok:
        ok_core = False

    missing_mods: list[str] = []
    for mod in ("yaml", "numpy", "cv2", "fontTools", "mcp"):
        try:
            importlib.import_module(mod)
        except Exception:
            missing_mods.append(mod)
    if missing_mods:
        print(f"[FAIL] Missing Python packages: {', '.join(missing_mods)} — run `make setup`")
        ok_core = False
    else:
        print("[OK] Python packages: pyyaml, numpy, opencv-python-headless, fontTools, mcp")

    media = plans.media_tools_status()
    missing_bins = list(media.get("missing") or ())
    if missing_bins:
        print(f"[WARN] Missing media tools on PATH: {', '.join(missing_bins)} ({media.get('fix') or 'needed for video/audio rendering'})")
    else:
        print("[OK] Media tools: ffmpeg, ffprobe")

    engines = plans.engines_status()
    hf = engines.get("hyperframes") or {}
    ec = engines.get("effectcraft") or {}
    if hf.get("ready") or hf.get("ok"):
        print(f"[OK] Render engine: HyperFrames {hf.get('version') or renderer.VERSION}")
    elif ec.get("ready") or ec.get("ok"):
        print(f"[WARN] Render engine: EffectCraft {ec.get('version')} (HyperFrames missing — run `{renderer.INSTALL}`)")
    else:
        print(f"[WARN] Render engine: none ready — run `{renderer.INSTALL}` (requires Node.js / npx)")

    shared_cache = renderer.shared_cache_dir(create=False)
    if shared_cache is not None:
        print(f"[INFO] Shared HyperFrames cache: {shared_cache} (run `python -m adapters.renderer --clean-cache` to reclaim legacy caches)")

    providers = data.providers_status()
    ready_p = [name for name, st in providers.items() if st.get("ready")]
    missing_p = {name: st.get("missing_keys") or [] for name, st in providers.items() if not st.get("ready")}
    if ready_p:
        print(f"[OK] Configured providers: {', '.join(ready_p)}")
    else:
        print("[INFO] Configured providers: none yet (free planning/local render works; set OPENCLIPS_API_KEY in `.env` for paid generation)")
    if missing_p:
        summary = ", ".join(f"{p} ({'/'.join(keys)})" for p, keys in missing_p.items())
        print(f"[INFO] Optional unconfigured providers: {summary}")
    print(f"[INFO] Live `.env` search paths: {', '.join(adapter_env.search_paths())}")

    if args.clean:
        ws_raw = args.workspace.strip() or str(os.environ.get("OPENCLIPS_WORKSPACE") or "").strip()
        if not ws_raw:
            xdg = str(os.environ.get("XDG_DATA_HOME") or "").strip()
            ws_raw = str((Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")) / "openclips" / "workspace")
        cleaned = renderer.cleanup_legacy_caches(Path(ws_raw).expanduser(), dry_run=args.dry_run, min_age_s=0.0)
        mb = cleaned["bytes_freed"] / (1024 * 1024)
        verb = "Would reclaim" if args.dry_run else "Reclaimed"
        print(
            f"[OK] Cache cleanup: {verb} {mb:.1f} MB "
            f"({len(cleaned['legacy_run_caches'])} per-run cache(s), "
            f"{len(cleaned['orphaned_histories'])} orphaned history entry(s))"
        )

    return 0 if ok_core else 1


if __name__ == "__main__":
    raise SystemExit(main())
