"""Deterministic three-tier platform data and Renderer Kit path resolver.

Pure adapter: zero imports from `core/`. Shared by `core/data.py` and `adapters/`
(`adapters/face.py`, `adapters/video_engine.py`, `adapters/cloud_renderer.py`).

Resolution priority (evaluated dynamically on each call so environment overrides and test
fixtures take effect immediately without restarting the process):
1. Explicit `OPENCLIPS_DATA_DIR` environment variable when set and non-empty.
2. Repository checkout root (when `packs/`, `kit/`, and `config/models.yaml` exist beside the
   checkout root — covering local checkouts, editable installs, and container deployments).
3. Bundled package data installed with `openclips-core` (`adapters/_bundled/` — covering wheel
   installs in external host backends running outside any git checkout).
"""
from __future__ import annotations

import os
from pathlib import Path

DATA_DIR_ENV = "OPENCLIPS_DATA_DIR"
REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLED_ROOT = Path(__file__).resolve().parent / "_bundled"
YUNET_MODEL_FILE = "face_detection_yunet_2023mar.onnx"


def has_platform_data(root: Path) -> bool:
    """Return True when `root` holds the platform Catalog, Renderer Kit, and model registry."""
    return (
        (root / "packs").is_dir()
        and (root / "kit").is_dir()
        and (root / "config" / "models.yaml").is_file()
    )


def data_root() -> Path:
    """Resolve the active platform data root across the 3 deterministic tiers."""
    override = os.environ.get(DATA_DIR_ENV, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    if has_platform_data(REPO_ROOT):
        return REPO_ROOT
    if has_platform_data(BUNDLED_ROOT):
        return BUNDLED_ROOT
    return REPO_ROOT


def packs_dir() -> Path:
    """Platform Catalog directory (`packs/`)."""
    return data_root() / "packs"


def kit_dir() -> Path:
    """Platform Renderer Kit directory (`kit/`)."""
    return data_root() / "kit"


def registry_path() -> Path:
    """Model registry YAML path (`config/models.yaml`)."""
    return data_root() / "config" / "models.yaml"


def static_dir() -> Path:
    """Static frame renderer directory (`kit/static/`)."""
    return kit_dir() / "static"


def static_page_path() -> Path:
    """Static frame HTML shell (`kit/static/page.html`)."""
    return static_dir() / "page.html"


def static_layouts_dir() -> Path:
    """Brand-neutral static Layouts directory (`kit/static/layouts/`)."""
    return static_dir() / "layouts"


def video_dir() -> Path:
    """Video Layouts directory (`kit/video/`)."""
    return kit_dir() / "video"


def video_widgets_dir() -> Path:
    """Reusable brand-neutral Video Widgets directory (`kit/video/widgets/`)."""
    return video_dir() / "widgets"


def fonts_dir() -> Path:
    """Bundled desktop font shelf (`kit/fonts/`)."""
    return kit_dir() / "fonts"


def sounds_dir() -> Path:
    """Normalized sound effects library (`kit/sounds/`)."""
    return kit_dir() / "sounds"


def vendor_dir() -> Path:
    """Offline browser runtime libraries (`kit/vendor/`)."""
    return kit_dir() / "vendor"


def three_studio_vendor_dir() -> Path:
    """Offline Three.js r187 + N8AO Studio runtime (`kit/vendor/three-studio/`)."""
    return vendor_dir() / "three-studio"


def scene3d_dir() -> Path:
    """Procedural 3D floor-plan kit (`kit/3d/`)."""
    return kit_dir() / "3d"


def models_dir() -> Path:
    """Local CV/ML runtime models (`kit/models/`)."""
    return kit_dir() / "models"


def yunet_model_path() -> Path:
    """Bundled YuNet face-detection ONNX model (`kit/models/face_detection_yunet_2023mar.onnx`)."""
    return models_dir() / YUNET_MODEL_FILE
