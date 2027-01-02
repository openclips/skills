"""Tests for top-level Renderer Kit (`kit/`), three-tier asset-root resolution
(`OPENCLIPS_DATA_DIR` -> checkout root -> bundled package data), and standalone `openclips-core`
wheel packaging for external backends.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import tomllib
import zipfile
from pathlib import Path

import pytest

from adapters import cloud_renderer, face, paths, video_engine
from core import data

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_LAYOUTS = (
    "bento-stat",
    "carousel-cover",
    "carousel-cta",
    "carousel-slide",
    "comparison-card",
    "editorial-light",
    "over-picture",
    "quote-card",
    "social-proof-card",
    "split-editorial",
    "thumbnail-hero",
)
EXPECTED_FONTS = (
    "baskervville-italic",
    "cormorant-garamond-italic",
    "inter-variable",
    "jetbrains-mono",
    "lora",
    "oswald-variable",
    "plus-jakarta-sans",
    "tiktok-sans",
)
EXPECTED_SOUND_COUNT = 47

_STANDALONE_PROBE = textwrap.dedent(
    """
    import json
    import sys
    from pathlib import Path

    # Verify the repository checkout is not on sys.path.
    repo_root = Path(sys.argv[1]).resolve()
    site_root = Path(sys.argv[2]).resolve()
    assert str(repo_root) not in [str(Path(p).resolve()) for p in sys.path if p], sys.path

    from adapters import cloud_renderer, face, paths, video_engine
    from adapters.scene3d.three import STUDIO_RUNNER, VIEWER_MODULES
    from core import data, draw, fonts, frames, tools

    assert STUDIO_RUNNER == site_root / "adapters/scene3d/three_runner.mjs"
    assert STUDIO_RUNNER.is_file()
    assert all((paths.three_studio_vendor_dir() / name).is_file() for name in VIEWER_MODULES)

    assert "lib" not in sys.modules

    resolved_root = paths.data_root()
    assert resolved_root == (site_root / "adapters" / "_bundled").resolve(), resolved_root
    assert data.data_root() == resolved_root

    page = data.static_page()
    assert page["page"] == "static" and "%%BODY%%" in page["html"]
    assert data.page(data.STILL)["html"] == page["html"]

    layouts = data.layouts()
    assert layouts == [
        "bento-stat",
        "carousel-cover",
        "carousel-cta",
        "carousel-slide",
        "comparison-card",
        "editorial-light",
        "over-picture",
        "quote-card",
        "social-proof-card",
        "split-editorial",
        "thumbnail-hero",
    ], layouts
    for name in layouts:
        loaded = data.layout(name)
        assert loaded is not None and loaded["layout"] == name and loaded["html"]

    font_names = data.fonts()
    assert set(font_names) >= {"baskervville-italic", "cormorant-garamond-italic", "inter-variable"}, font_names
    for name in font_names:
        rec = data.font(name)
        assert rec is not None
        assert (data.fonts_dir() / rec["file"]).is_file()

    sounds = data.sounds()
    assert len(sounds) == 47, sounds
    assert (data.sounds_dir() / "SOURCES.md").is_file()
    assert data.sound(sounds[0]).is_file()

    assert (data.vendor_dir() / "timeline.js").is_file()
    assert not (data.vendor_dir() / "gsap.min.js").exists()
    assert (data.models_dir() / "face_detection_yunet_2023mar.onnx").is_file()
    assert (data.kit_dir() / "README.md").is_file()
    assert (data.video_dir() / "README.md").is_file()

    assert face.model_path() == (resolved_root / "kit" / "models" / "face_detection_yunet_2023mar.onnx")
    assert face.available() is True

    assert video_engine.kit_fonts_dir() == (resolved_root / "kit" / "fonts")
    assert video_engine.kit_vendor_dir() == (resolved_root / "kit" / "vendor")
    ec_env = video_engine.effectcraft_env()
    assert Path(ec_env["EFFECTCRAFT_FONT_DIRS"]) == (resolved_root / "kit" / "fonts").resolve()

    manifest = cloud_renderer.worker_manifest()
    assert manifest["all_fonts_verified"] is True
    assert manifest["font_shelf"]["container_path"] == "/app/kit/fonts"

    assert data.styles()
    assert data.formats()
    assert data.sheets()
    assert data.sizes()
    assert data.guides()
    reg = data.registry()
    assert reg.get("models") and reg.get("tasks")
    tool_rows = tools.rows()
    assert len(tool_rows) == 9, [r["name"] for r in tool_rows]

    print(json.dumps({
        "data_root": str(resolved_root),
        "layouts": layouts,
        "fonts": font_names,
        "sounds": len(sounds),
        "styles": data.styles(),
        "formats": data.formats(),
        "tools": len(tool_rows),
    }))
    """
)


def _find_uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "uv"
    return str(candidate) if candidate.is_file() else None


def _run_standalone_probe(site_dir: Path, outside_cwd: Path, *, extra_env: dict[str, str] | None = None) -> dict:
    outside_cwd.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", str(outside_cwd)),
        "PYTHONPATH": str(site_dir),
    }
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        [sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(site_dir)!r})\n{_STANDALONE_PROBE}",
         str(ROOT), str(site_dir)],
        cwd=outside_cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, f"standalone probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    return json.loads(proc.stdout.strip().splitlines()[-1])


# --- 1. Top-level Kit structure & zero legacy path references -----------------------------------


def test_top_level_kit_structure_and_legacy_folders_removed():
    assert (ROOT / "kit").is_dir()
    assert not (ROOT / "skills").exists(), "legacy skills/ directory must be deleted"
    assert not (ROOT / "assets").exists(), "legacy assets/ directory must be deleted"

    assert (ROOT / "kit" / "README.md").is_file()
    assert (ROOT / "kit" / "static" / "page.html").is_file()
    assert sorted(p.stem for p in (ROOT / "kit" / "static" / "layouts").glob("*.html")) == list(EXPECTED_LAYOUTS)
    assert (ROOT / "kit" / "video" / "README.md").is_file()
    video_readme = (ROOT / "kit" / "video" / "README.md").read_text(encoding="utf-8")
    assert "adapters/video_engine.py" in video_readme
    for layout_name in ("avatar-right", "cards", "screen", "hook", "title", "stat", "list", "end_card"):
        assert layout_name in video_readme

    kit_readme = (ROOT / "kit" / "README.md").read_text(encoding="utf-8")
    assert "packs/" in kit_readme and "kit/" in kit_readme

    assert sorted(p.stem for p in (ROOT / "kit" / "fonts").glob("*.yaml")) == list(EXPECTED_FONTS)
    assert len(list((ROOT / "kit" / "sounds").glob("*.wav"))) == EXPECTED_SOUND_COUNT
    assert (ROOT / "kit" / "sounds" / "SOURCES.md").is_file()
    assert (ROOT / "kit" / "vendor" / "timeline.js").is_file()
    assert not (ROOT / "kit" / "vendor" / "gsap.min.js").exists()
    assert (ROOT / "kit" / "models" / "face_detection_yunet_2023mar.onnx").is_file()
    assert (ROOT / "kit" / "models" / "LICENSE-yunet.txt").is_file()
    assert (ROOT / "kit" / "models" / "README.md").is_file()


def test_zero_legacy_skills_or_assets_models_paths_in_runtime_tree():
    offenders: list[str] = []
    for folder in ("core", "adapters", "tools", "deploy"):
        for path in sorted((ROOT / folder).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo"):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for needle in ("skills/", "assets/models"):
                if needle in text:
                    offenders.append(f"{path.relative_to(ROOT).as_posix()}: contains `{needle}`")
    assert offenders == []


# --- 2. Three-tier asset-root resolver (Tier 2 checkout & Tier 1 OPENCLIPS_DATA_DIR) ------------


def test_tier2_checkout_root_resolution(monkeypatch):
    monkeypatch.delenv(paths.DATA_DIR_ENV, raising=False)

    assert paths.data_root() == ROOT
    assert data.data_root() == ROOT
    assert data.packs_dir() == ROOT / "packs"
    assert data.kit_dir() == ROOT / "kit"
    assert data.registry_path() == ROOT / "config" / "models.yaml"
    assert data.static_page_path() == ROOT / "kit" / "static" / "page.html"
    assert data.static_layouts_dir() == ROOT / "kit" / "static" / "layouts"
    assert data.video_dir() == ROOT / "kit" / "video"
    assert data.fonts_dir() == ROOT / "kit" / "fonts"
    assert data.sounds_dir() == ROOT / "kit" / "sounds"
    assert data.vendor_dir() == ROOT / "kit" / "vendor"
    assert data.models_dir() == ROOT / "kit" / "models"

    assert data.static_page()["page"] == "static"
    assert data.layouts() == list(EXPECTED_LAYOUTS)
    assert data.fonts() == list(EXPECTED_FONTS)
    assert len(data.sounds()) == EXPECTED_SOUND_COUNT
    assert data.sound("chime-1") == ROOT / "kit" / "sounds" / "chime-1.wav"
    assert (data.vendor_dir() / "timeline.js").is_file()
    assert not (data.vendor_dir() / "gsap.min.js").exists()
    assert face.model_path() == ROOT / "kit" / "models" / "face_detection_yunet_2023mar.onnx"
    assert face.available() is True
    assert video_engine.kit_fonts_dir() == ROOT / "kit" / "fonts"
    assert video_engine.kit_vendor_dir() == ROOT / "kit" / "vendor"
    assert cloud_renderer.worker_manifest()["all_fonts_verified"] is True


def test_tier1_env_override_takes_priority_over_checkout_and_bundled(tmp_path, monkeypatch):
    override = tmp_path / "custom-data"
    shutil.copytree(ROOT / "packs", override / "packs")
    shutil.copytree(ROOT / "kit", override / "kit")
    (override / "config").mkdir(parents=True)
    shutil.copy2(ROOT / "config" / "models.yaml", override / "config" / "models.yaml")

    # Plant sentinel assets only present in the Tier 1 override directory.
    sentinel_layout = override / "kit" / "static" / "layouts" / "override-banner.html"
    sentinel_layout.write_text(
        '<!--layout {"layout": "override-banner", "what": "Override test", "when": "test", '
        '"slots": {"headline": {"type": "text", "required": true, "max": 20, "rows": 1, "face": "display"}}, '
        '"room": {"wide": ["Subject right.", "Left calm."]}, "evidence": "test"} -->\n'
        '<div data-slot="headline"></div>\n',
        encoding="utf-8",
    )
    for wav in (override / "kit" / "sounds").glob("*.wav"):
        wav.unlink()
    (override / "kit" / "sounds" / "override-ping.wav").write_bytes(b"RIFF")
    reg_text = (override / "config" / "models.yaml").read_text(encoding="utf-8")
    (override / "config" / "models.yaml").write_text(
        reg_text + "\n  override-sentinel:\n    provider: google\n    does: [image]\n",
        encoding="utf-8",
    )

    # Whitespace-only env var falls back cleanly to Tier 2 checkout root.
    monkeypatch.setenv(paths.DATA_DIR_ENV, "   ")
    assert paths.data_root() == ROOT

    monkeypatch.setenv(paths.DATA_DIR_ENV, str(override))
    assert paths.data_root() == override.resolve()
    assert data.data_root() == override.resolve()
    assert data.kit_dir() == override.resolve() / "kit"
    assert data.packs_dir() == override.resolve() / "packs"
    assert data.registry_path() == override.resolve() / "config" / "models.yaml"
    assert "override-banner" in data.layouts()
    assert data.layout("override-banner")["what"] == "Override test"
    assert data.sounds() == ["override-ping"]
    assert data.sound("override-ping") == override.resolve() / "kit" / "sounds" / "override-ping.wav"
    assert data.model("override-sentinel") is not None
    assert face.model_path() == override.resolve() / "kit" / "models" / "face_detection_yunet_2023mar.onnx"
    assert video_engine.kit_fonts_dir() == override.resolve() / "kit" / "fonts"
    assert Path(video_engine.effectcraft_env()["EFFECTCRAFT_FONT_DIRS"]) == (override / "kit" / "fonts").resolve()
    assert cloud_renderer.worker_manifest()["all_fonts_verified"] is True


# --- 3. Packaging metadata & Tier 3 standalone wheel import outside repo checkout ---------------


def test_pyproject_bundles_packs_kit_and_models_registry_without_host_secrets():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = cfg["project"]
    st = cfg["tool"]["setuptools"]

    assert project["name"] == "openclips-core"
    assert "Programming Language :: Python :: 3.12" in project["classifiers"]
    assert "Programming Language :: Python :: 3.13" in project["classifiers"]
    assert all(pkg.split(".")[0] != "app" for pkg in st["packages"])

    for needed_pkg in (
        "core",
        "core.steps",
        "adapters",
        "adapters.providers",
        "adapters.scene3d",
        "adapters._bundled",
        "adapters._bundled.packs",
        "adapters._bundled.kit",
        "adapters._bundled.config",
    ):
        assert needed_pkg in st["packages"]

    pkg_dir = st["package-dir"]
    assert pkg_dir["adapters._bundled.packs"] == "packs"
    assert pkg_dir["adapters._bundled.kit"] == "kit"
    assert pkg_dir["adapters._bundled.config"] == "config"

    pkg_data = st["package-data"]
    assert "tools.yaml" in pkg_data["core"]
    assert "three_runner.mjs" in pkg_data["adapters.scene3d"]
    assert pkg_data["adapters._bundled.config"] == ["models.yaml"]
    assert pkg_data["adapters._bundled.packs"]
    assert pkg_data["adapters._bundled.kit"]


def test_tier3_standalone_import_from_declarative_wheel_layout_outside_repo(tmp_path):
    """Assemble the exact site-packages layout declared in `pyproject.toml` outside the git
    checkout and prove Tier 3 bundled-data resolution works with zero repo-root dependency."""
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    st = cfg["tool"]["setuptools"]
    pkg_dir = st["package-dir"]
    pkg_data = st["package-data"]

    site_dir = tmp_path / "isolated-site-packages"
    for pkg in ("core", "adapters"):
        shutil.copytree(ROOT / pkg, site_dir / pkg, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))

    for pkg_name, rel_src in pkg_dir.items():
        src_root = ROOT / rel_src
        dst_root = site_dir / Path(*pkg_name.split("."))
        for pattern in pkg_data[pkg_name]:
            for match in src_root.glob(pattern):
                if match.is_file():
                    rel = match.relative_to(src_root)
                    dest = dst_root / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(match, dest)

    # Confirm no repo-root data dirs exist at top level of site-packages (strictly Tier 3!).
    assert not (site_dir / "packs").exists()
    assert not (site_dir / "kit").exists()
    assert not (site_dir / "config").exists()
    assert not (site_dir / "adapters" / "_bundled" / "config" / "host.yaml").exists()

    summary = _run_standalone_probe(site_dir, tmp_path / "outside-cwd")
    assert Path(summary["data_root"]) == (site_dir / "adapters" / "_bundled").resolve()
    assert summary["layouts"] == list(EXPECTED_LAYOUTS)
    assert summary["sounds"] == EXPECTED_SOUND_COUNT
    assert summary["tools"] >= 9


def test_real_wheel_build_bundles_all_data_and_imports_standalone_outside_repo(tmp_path):
    """Build a real PEP 517 wheel from a clean source copy (planting a dummy `config/host.yaml`
    to verify it is excluded), inspect every bundled path in the `.whl` zip archive, extract it
    into an isolated directory outside the repo, and prove standalone Tier 3 imports succeed."""
    uv_bin = _find_uv()
    if uv_bin is None:
        pytest.skip("uv not installed in environment; declarative wheel layout test covers Tier 3")

    src_copy = tmp_path / "src"
    src_copy.mkdir()
    for root_file in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(ROOT / root_file, src_copy / root_file)
    for folder in ("core", "adapters", "packs", "kit"):
        shutil.copytree(ROOT / folder, src_copy / folder, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (src_copy / "config").mkdir()
    shutil.copy2(ROOT / "config" / "models.yaml", src_copy / "config" / "models.yaml")
    # Plant a fake host-specific file to prove the wheel never leaks config/host.yaml.
    (src_copy / "config" / "host.yaml").write_text("models:\n  secret-model:\n    api_id: do-not-ship\n", encoding="utf-8")

    dist_dir = tmp_path / "dist"
    proc = subprocess.run(
        [uv_bin, "build", "--wheel", "--offline", "--out-dir", str(dist_dir), str(src_copy)],
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0 and "offline" in (proc.stderr + proc.stdout).lower():
        pytest.skip(f"setuptools build backend not cached offline: {proc.stderr.strip()[:200]}")
    assert proc.returncode == 0, f"uv build --wheel failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"

    wheels = list(dist_dir.glob("openclips_core-*.whl"))
    assert len(wheels) == 1, wheels
    wheel_path = wheels[0]

    with zipfile.ZipFile(wheel_path) as zf:
        names = set(zf.namelist())

    assert "core/tools.yaml" in names
    assert "adapters/scene3d/three_runner.mjs" in names
    assert "adapters/_bundled/config/models.yaml" in names
    assert not any(n.endswith("host.yaml") for n in names), "config/host.yaml must never be bundled in wheel"
    assert not any("gsap" in n.lower() for n in names), "proprietary GSAP must never be bundled in wheel"
    assert not any(n.startswith("skills/") or "/skills/" in n for n in names)
    assert not any(n.startswith("assets/") or "/assets/" in n for n in names)

    for required in (
        "adapters/_bundled/kit/README.md",
        "adapters/_bundled/kit/static/page.html",
        "adapters/_bundled/kit/video/README.md",
        "adapters/_bundled/kit/vendor/timeline.js",
        "adapters/_bundled/kit/sounds/SOURCES.md",
        "adapters/_bundled/kit/models/face_detection_yunet_2023mar.onnx",
        "adapters/_bundled/kit/models/LICENSE-yunet.txt",
        "adapters/_bundled/kit/models/README.md",
        "adapters/_bundled/packs/demos/first-video.json",
        "adapters/_bundled/packs/agent-tools/add-captions-to-video.yaml",
        "adapters/_bundled/packs/agent-tools/change-anything-in-a-video.yaml",
        "adapters/_bundled/packs/agent-tools/extend-video.yaml",
        "adapters/_bundled/packs/agent-tools/resize-video-for-every-format.yaml",
        "adapters/_bundled/kit/models/text_detection_en_ppocrv3_2023may.onnx",
        "adapters/_bundled/kit/models/u2netp.onnx",
        "adapters/_bundled/kit/models/LICENSE-ppocr.txt",
        "adapters/_bundled/kit/models/LICENSE-u2net.txt",
        "adapters/_bundled/packs/agent-tools/remove-background.yaml",
        "adapters/_bundled/packs/agent-tools/review-an-ad.yaml",
        "adapters/_bundled/packs/agent-tools/talking-head-from-photo.yaml",
        "adapters/_bundled/packs/agent-tools/translate-image-ad.yaml",
        "adapters/_bundled/packs/agent-tools/upscale-image.yaml",
        "adapters/_bundled/packs/agent-tools/upscale-video.yaml",
        "adapters/_bundled/packs/agent-tools/ad-variants.yaml",
        "adapters/_bundled/packs/agent-tools/remake-an-ad.yaml",
        "adapters/_bundled/kit/models/letters.npy",
        "adapters/_bundled/packs/agent-tools/video-ad-from-product-link.yaml",
        "adapters/_bundled/packs/guides/style.md",
        "adapters/_bundled/packs/styles/plain/style.md",
    ):
        assert required in names, f"missing from wheel: {required}"

    for layout_name in EXPECTED_LAYOUTS:
        assert f"adapters/_bundled/kit/static/layouts/{layout_name}.html" in names
    for font_name in EXPECTED_FONTS:
        assert f"adapters/_bundled/kit/fonts/{font_name}.ttf" in names
        assert f"adapters/_bundled/kit/fonts/{font_name}.yaml" in names
    wavs_in_wheel = [n for n in names if n.startswith("adapters/_bundled/kit/sounds/") and n.endswith(".wav")]
    assert len(wavs_in_wheel) == EXPECTED_SOUND_COUNT

    # Extract the real wheel into an isolated site-packages folder outside the repo and run the probe!
    wheel_site = tmp_path / "wheel-site-packages"
    with zipfile.ZipFile(wheel_path) as zf:
        zf.extractall(wheel_site)

    summary = _run_standalone_probe(wheel_site, tmp_path / "outside-wheel-cwd")
    assert Path(summary["data_root"]) == (wheel_site / "adapters" / "_bundled").resolve()
    assert summary["layouts"] == list(EXPECTED_LAYOUTS)
    assert summary["sounds"] == EXPECTED_SOUND_COUNT
    assert summary["tools"] == 9

    # Confirm Tier 1 (OPENCLIPS_DATA_DIR) overrides Tier 3 even inside a standalone wheel install.
    override_dir = tmp_path / "wheel-override"
    override_dir.mkdir()
    check_override = subprocess.run(
        [
            sys.executable, "-I", "-c",
            f"import sys; sys.path.insert(0, {str(wheel_site)!r}); from adapters import paths; print(paths.data_root())",
        ],
        cwd=tmp_path / "outside-wheel-cwd",
        env={
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", str(tmp_path)),
            paths.DATA_DIR_ENV: str(override_dir),
        },
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    assert check_override.returncode == 0, check_override.stderr
    assert Path(check_override.stdout.strip()) == override_dir.resolve()
