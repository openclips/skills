"""Contract tests for the OpenAI Codex plugin manifest (`plugins/openclips/.codex-plugin/plugin.json`)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import core

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = ROOT / "plugins" / "openclips"
CODEX_MANIFEST = PLUGIN_DIR / ".codex-plugin" / "plugin.json"

LOCAL_PATH_RE = re.compile(r"(?:/Users/|/home/|C:\\Users\\)")
HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
HARDCODED_PRICE_OR_COUNT_RE = re.compile(
    r"(?:⚡|\$\s*\d|\b\d+(?:\.\d+)?\s*credits?\b|\b\d+\+\s*models?\b)",
    re.IGNORECASE,
)
BANNED_COPY_PHRASES = (
    "not affiliated",
    "distinct from",
    "openclips.ai/mcp/",
    "free unlimited",
)


def _load_json(path: Path) -> dict:
    assert path.is_file(), f"missing manifest: {path.relative_to(ROOT)}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{path.relative_to(ROOT)} must be a JSON object"
    return data


def _resolve_codex_relative_path(raw: str) -> Path:
    """Enforce OpenAI Codex `resolve_manifest_path` rules: must start with `./`, not be `./`,
    contain no `..`, and stay inside `PLUGIN_DIR`."""
    assert isinstance(raw, str) and raw.startswith("./"), f"path must start with `./`: {raw!r}"
    rel = raw.removeprefix("./")
    assert rel, "path must not be bare `./`"
    assert ".." not in Path(rel).parts, f"path must not escape plugin root: {raw!r}"
    resolved = (PLUGIN_DIR / rel).resolve()
    assert resolved.is_relative_to(PLUGIN_DIR.resolve()), f"path escapes plugin root: {raw!r}"
    return resolved


def test_codex_plugin_manifest_schema_and_version_parity():
    manifest = _load_json(CODEX_MANIFEST)

    assert manifest["name"] == "openclips"
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", manifest["name"])
    assert len(manifest["name"]) <= 64
    assert manifest["version"] == core.__version__
    assert isinstance(manifest["description"], str) and manifest["description"].strip()
    assert manifest["license"] == "MIT"
    assert manifest["repository"] == "https://github.com/openclips/skills"

    author = manifest.get("author")
    assert isinstance(author, dict)
    assert author["name"] == "OpenClips"
    assert author["email"] == "support@openclips.ai"
    assert author["url"] == "https://openclips.ai"

    keywords = manifest.get("keywords")
    assert isinstance(keywords, list) and len(keywords) >= 5
    assert all(isinstance(k, str) and k == k.lower() and k.strip() == k and k for k in keywords)
    assert len(set(keywords)) == len(keywords)

    interface = manifest.get("interface")
    assert isinstance(interface, dict)
    assert interface["displayName"] == "OpenClips"
    assert interface["developerName"] == "OpenClips"
    assert isinstance(interface["shortDescription"], str) and 10 <= len(interface["shortDescription"]) <= 80
    assert isinstance(interface["longDescription"], str) and len(interface["longDescription"]) >= 40
    assert interface["category"] == "Media & Design"
    assert interface["capabilities"] == ["Interactive", "Read", "Write"]
    assert HEX_COLOR_RE.fullmatch(interface["brandColor"])

    prompts = interface.get("defaultPrompt")
    assert isinstance(prompts, list) and 1 <= len(prompts) <= 3
    for prompt in prompts:
        assert isinstance(prompt, str) and prompt.strip() == prompt
        assert 10 <= len(prompt) <= 128

    screenshots = interface.get("screenshots")
    assert isinstance(screenshots, list)
    for shot in screenshots:
        resolved = _resolve_codex_relative_path(shot)
        assert resolved.is_file() and resolved.suffix.lower() == ".png"


def test_codex_plugin_manifest_paths_and_marketplace_alignment():
    manifest = _load_json(CODEX_MANIFEST)
    interface = manifest["interface"]

    skills_dir = _resolve_codex_relative_path(manifest["skills"])
    assert skills_dir.is_dir()
    assert any(skills_dir.glob("*/SKILL.md")), "skills directory must contain at least one SKILL.md"

    mcp_path = _resolve_codex_relative_path(manifest["mcpServers"])
    assert mcp_path == (PLUGIN_DIR / "mcp.json").resolve()
    assert mcp_path.is_file()
    mcp_cfg = _load_json(mcp_path)
    oc_mcp = mcp_cfg["mcpServers"]["oc-mcp"]
    assert "${PLUGIN_ROOT}" in " ".join(oc_mcp["args"])
    assert "${CLAUDE_PLUGIN_ROOT}" not in json.dumps(mcp_cfg)

    for icon_field in ("composerIcon", "logo"):
        icon_path = _resolve_codex_relative_path(interface[icon_field])
        assert icon_path.is_file(), f"missing {icon_field}: {interface[icon_field]}"
        header = icon_path.read_bytes()[:8]
        assert header == b"\x89PNG\r\n\x1a\n", f"{icon_field} must be a valid PNG image"

    marketplace = _load_json(ROOT / ".agents" / "plugins" / "marketplace.json")
    assert marketplace["name"] == manifest["name"]
    assert marketplace["interface"]["displayName"] == interface["displayName"]
    entry = next(p for p in marketplace["plugins"] if p["name"] == manifest["name"])
    assert entry["source"]["source"] == "local"
    assert (ROOT / entry["source"]["path"]).resolve() == PLUGIN_DIR.resolve()
    assert entry["category"] == interface["category"]


def test_codex_plugin_manifest_urls_and_brand_guardrails():
    manifest = _load_json(CODEX_MANIFEST)
    interface = manifest["interface"]

    expected_urls = {
        "author.url": (manifest["author"]["url"], "https://openclips.ai"),
        "homepage": (manifest["homepage"], "https://openclips.ai/mcp"),
        "repository": (manifest["repository"], "https://github.com/openclips/skills"),
        "interface.websiteURL": (interface["websiteURL"], "https://openclips.ai"),
        "interface.privacyPolicyURL": (interface["privacyPolicyURL"], "https://openclips.ai/legal/privacy"),
        "interface.termsOfServiceURL": (interface["termsOfServiceURL"], "https://openclips.ai/legal/terms"),
    }
    for field, (actual, expected) in expected_urls.items():
        assert actual == expected, f"{field} expected {expected!r}, got {actual!r}"
        assert actual.startswith("https://")
        assert not actual.endswith("/"), f"{field} must be slashless: {actual!r}"

    raw_text = CODEX_MANIFEST.read_text(encoding="utf-8")
    low = raw_text.lower()
    for phrase in BANNED_COPY_PHRASES:
        assert phrase not in low, f"manifest contains forbidden phrase `{phrase}`"
    assert "\u2014" not in raw_text, "manifest must not contain em dashes"
    assert ";" not in raw_text, "manifest must not contain semicolons"
    assert not LOCAL_PATH_RE.search(raw_text), "manifest must not contain machine-local paths"
    assert not HARDCODED_PRICE_OR_COUNT_RE.search(raw_text), "manifest must not hardcode model counts or prices"


def test_portable_plugin_json_openai_interface_matches_codex_manifest():
    codex = _load_json(CODEX_MANIFEST)
    portable = _load_json(PLUGIN_DIR / "plugin.json")
    openai_ext = (portable.get("extensions") or {}).get("com.openai") or {}
    assert openai_ext.get("requires_local_executor") is True
    assert openai_ext.get("interface") == codex["interface"]
