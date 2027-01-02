"""Contract tests for the unified multi-platform plugin manifests (Claude Code, Codex / ChatGPT Work,
Grok Build / Grok Bot, and Antigravity).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from pathlib import Path

import yaml

import core
from core import tools

ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = ROOT / "plugins" / "openclips"

AGENT_PLUGINS_1_0_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json"
AGENT_PLUGINS_1_0_MCP_SCHEMA = "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json"
AGENT_PLUGINS_ALLOWED_KEYS = frozenset({
    "$schema",
    "name",
    "version",
    "description",
    "author",
    "homepage",
    "repository",
    "license",
    "keywords",
    "extensions",
})
EXPECTED_SKILLS = ("ad-variants", "add-captions-to-video", "change-anything-in-a-video", "edit-video-file", "extend-video", "openclips", "openclips-3d-to-video", "openclips-compare-models", "openclips-product-ad", "openclips-setup", "openclips-tiktok-shop", "openclips-ugc-video", "openclips-verdict", "openclips-video-review", "openclips-viral-clone", "openclips-youtube-shorts", "remake-an-ad", "remove-background", "resize-video-for-every-format", "review-an-ad", "talking-head-from-photo", "translate-image-ad", "upscale-image", "upscale-video", "video-ad-from-product-link")
LOCAL_PATH_RE = re.compile(r"(?:/Users/|/home/|C:\\\\Users\\\\)")


def _load_json(path: Path) -> dict:
    assert path.is_file(), f"missing manifest: {path.relative_to(ROOT)}"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"{path.relative_to(ROOT)} must be a JSON object"
    return data


def _parse_frontmatter(path: Path) -> tuple[dict, str]:
    raw = path.read_text(encoding="utf-8")
    assert raw.startswith("---\n"), f"{path.relative_to(ROOT)} must start with YAML frontmatter"
    _, head, body = raw.split("---\n", 2)
    meta = yaml.safe_load(head)
    assert isinstance(meta, dict), f"{path.relative_to(ROOT)} frontmatter must be a YAML mapping"
    return meta, body


def test_pyproject_exposes_openclips_mcp_script():
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = cfg["project"].get("scripts") or {}
    assert scripts.get("openclips-mcp") == "core.mcp:main"


def test_marketplace_manifests_point_to_unified_plugin():
    # Claude Code & Grok Build marketplace
    claude_mp = _load_json(ROOT / ".claude-plugin" / "marketplace.json")
    assert claude_mp["name"] == "openclips"
    assert claude_mp["metadata"]["version"] == core.__version__
    assert claude_mp["metadata"]["pluginRoot"] == "./plugins"
    claude_entries = claude_mp["plugins"]
    assert len(claude_entries) == 1
    entry = claude_entries[0]
    assert entry["name"] == "openclips"
    assert entry["version"] == core.__version__
    assert entry["repository"] == "https://github.com/openclips/skills"
    assert (ROOT / entry["source"]).resolve() == PLUGIN_DIR.resolve()

    # OpenAI Codex & ChatGPT Work marketplace
    codex_mp = _load_json(ROOT / ".agents" / "plugins" / "marketplace.json")
    assert codex_mp["name"] == "openclips"
    assert codex_mp["interface"]["displayName"] == "OpenClips"
    codex_entries = codex_mp["plugins"]
    assert len(codex_entries) == 1
    centry = codex_entries[0]
    assert centry["name"] == "openclips"
    assert centry["source"]["source"] == "local"
    assert (ROOT / centry["source"]["path"]).resolve() == PLUGIN_DIR.resolve()

    # Antigravity workspace plugin registry
    agy_reg = _load_json(ROOT / ".agents" / "plugins.json")
    paths = [e["path"] for e in agy_reg.get("entries") or []]
    assert "plugins" in paths
    assert (ROOT / "plugins" / "openclips" / "plugin.json").is_file()

    # Cursor plugin marketplace
    cursor_mp = _load_json(ROOT / ".cursor-plugin" / "marketplace.json")
    assert cursor_mp["name"] == "openclips"
    cursor_entries = cursor_mp["plugins"]
    assert len(cursor_entries) == 1
    assert cursor_entries[0]["name"] == "openclips"
    assert (ROOT / cursor_entries[0]["source"]).resolve() == PLUGIN_DIR.resolve()


def test_plugin_manifests_schema_and_version_parity():
    # Root portable Agent Plugins 1.0.0 + Antigravity manifest
    root_manifest = _load_json(PLUGIN_DIR / "plugin.json")
    assert root_manifest["$schema"] == AGENT_PLUGINS_1_0_SCHEMA
    assert root_manifest["name"] == "openclips"
    assert root_manifest["version"] == core.__version__
    assert root_manifest["repository"] == "https://github.com/openclips/skills"
    assert root_manifest["license"] == "MIT"
    extra_keys = set(root_manifest) - AGENT_PLUGINS_ALLOWED_KEYS
    assert extra_keys == set(), f"Agent Plugins 1.0.0 closed schema forbids top-level keys: {sorted(extra_keys)}"
    openai_ext = root_manifest.get("extensions", {}).get("com.openai")
    assert isinstance(openai_ext, dict)
    assert openai_ext["interface"]["displayName"] == "OpenClips"
    assert openai_ext["requires_local_executor"] is True

    # Claude Code & Grok Build plugin manifest
    claude_manifest = _load_json(PLUGIN_DIR / ".claude-plugin" / "plugin.json")
    assert claude_manifest["name"] == "openclips"
    assert claude_manifest["version"] == core.__version__
    assert claude_manifest["repository"] == "https://github.com/openclips/skills"
    assert claude_manifest["license"] == "MIT"
    assert claude_manifest.get("icon") == ".claude-plugin/icon.png"
    assert (PLUGIN_DIR / claude_manifest["icon"]).is_file()
    user_cfg = claude_manifest.get("userConfig") or {}
    assert set(user_cfg) == {"openclips_api_key"}
    assert user_cfg["openclips_api_key"]["sensitive"] is True
    assert user_cfg["openclips_api_key"]["required"] is False

    # Cursor plugin manifest
    cursor_manifest = _load_json(PLUGIN_DIR / ".cursor-plugin" / "plugin.json")
    assert cursor_manifest["name"] == "openclips"
    assert cursor_manifest["version"] == core.__version__
    assert cursor_manifest["repository"] == "https://github.com/openclips/skills"
    assert cursor_manifest["license"] == "MIT"
    assert (PLUGIN_DIR / cursor_manifest["logo"]).is_file()
    assert (PLUGIN_DIR / cursor_manifest["mcpServers"]).is_file()

    # Gemini CLI extension manifest
    gemini_ext = _load_json(ROOT / "gemini-extension.json")
    assert gemini_ext["name"] == "openclips"
    assert gemini_ext["version"] == core.__version__
    assert (ROOT / gemini_ext["contextFileName"]).is_file()
    assert "oc-mcp" in (gemini_ext.get("mcpServers") or {})
    assert any(s.get("envVar") == "OPENCLIPS_API_KEY" for s in (gemini_ext.get("settings") or []))


def test_mcp_configs_aligned_and_within_antigravity_tool_name_limit():
    claude_mcp = _load_json(PLUGIN_DIR / ".mcp.json")
    portable_mcp = _load_json(PLUGIN_DIR / "mcp.json")
    agy_mcp = _load_json(PLUGIN_DIR / "mcp_config.json")

    assert portable_mcp["$schema"] == AGENT_PLUGINS_1_0_MCP_SCHEMA

    claude_servers = claude_mcp["mcpServers"]
    portable_servers = portable_mcp["mcpServers"]
    agy_servers = agy_mcp["mcpServers"]

    assert set(claude_servers) == set(portable_servers) == set(agy_servers) == {"oc-mcp"}

    assert claude_servers["oc-mcp"]["command"] == "bash"
    assert claude_servers["oc-mcp"]["args"] == ["${CLAUDE_PLUGIN_ROOT}/scripts/run-mcp.sh"]
    assert portable_servers["oc-mcp"]["command"] == "bash"
    assert portable_servers["oc-mcp"]["args"] == ["${PLUGIN_ROOT}/scripts/run-mcp.sh"]
    assert portable_servers["oc-mcp"]["cwd"] == "${PLUGIN_ROOT}"
    assert agy_servers["oc-mcp"]["command"] == "bash"
    assert agy_servers["oc-mcp"]["args"] == ["${PLUGIN_ROOT}/scripts/run-mcp.sh"]

    # Antigravity prefixes tools as `mcp_<plugin>_<server>_<tool>` and rejects names > 64 chars
    # (warning when prefix exceeds 32 chars).
    prefix = "mcp_openclips_oc-mcp_"
    assert len(prefix) <= 32, f"prefix too long ({len(prefix)} chars): {prefix}"
    tool_names = [row["name"] for row in tools.rows()]
    assert len(tool_names) == 9
    for tool_name in tool_names:
        assert len(prefix + tool_name) <= 64


def test_launcher_script_is_executable_and_valid_bash():
    launcher = PLUGIN_DIR / "scripts" / "run-mcp.sh"
    assert launcher.is_file()
    assert os.access(launcher, os.X_OK), "run-mcp.sh must be executable"
    launcher_text = launcher.read_text(encoding="utf-8")
    assert "https://github.com/openclips/skills.git" in launcher_text
    assert "@v${PLUGIN_VERSION}" in launcher_text
    assert "/opt/homebrew/bin" in launcher_text
    assert "kill -0" in launcher_text
    check = subprocess.run(
        ["bash", "-n", str(launcher)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert check.returncode == 0, check.stderr


def test_public_release_badges_and_plan_actions_match_the_runtime():
    for name in ("README.md", "README.zh-CN.md"):
        readme = (ROOT / name).read_text(encoding="utf-8")
        assert f"badge/release-v{core.__version__}-" in readme
    assert f"## [{core.__version__}]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    contract = yaml.safe_load((ROOT / "core/tools.yaml").read_text(encoding="utf-8"))
    plan = next(tool for tool in contract["tools"] if tool["name"] == "plan")
    main = (ROOT / "README.md").read_text(encoding="utf-8")
    row = next(line for line in main.splitlines() if line.startswith("| `plan` |"))
    assert all(f"`{action}`" in row for action in plan["arguments"]["action"]["enum"])


def test_root_installer_script_is_executable_valid_and_version_synced():
    installer = ROOT / "install.sh"
    assert installer.is_file()
    assert os.access(installer, os.X_OK), "install.sh must be executable"
    text = installer.read_text(encoding="utf-8")
    assert f'OPENCLIPS_VERSION="{core.__version__}"' in text
    usage = subprocess.check_output(["bash", str(installer), "--help"], text=True, stdin=subprocess.DEVNULL)
    assert f"default: openclips-core[mcp]=={core.__version__})" in usage
    assert f"default: {core.__version__})" in usage
    assert not LOCAL_PATH_RE.search(text), "install.sh must not contain machine-local paths"
    check = subprocess.run(
        ["bash", "-n", str(installer)],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert check.returncode == 0, check.stderr
    dry = subprocess.run(
        ["bash", str(installer), "--dry-run", "--client", "codex"],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert dry.returncode == 0, dry.stderr
    assert f"v{core.__version__}" in dry.stdout
    assert "Codex CLI" in dry.stdout

    dry_skip = subprocess.run(
        ["bash", str(installer), "--dry-run", "--skip-plugin"],
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert dry_skip.returncode == 0, dry_skip.stderr
    assert "skip plugin registration" in dry_skip.stdout
    assert "Claude Code" not in dry_skip.stdout


def test_launcher_workspace_survives_plugin_uninstall_and_preserves_legacy(tmp_path):
    launcher = PLUGIN_DIR / "scripts" / "run-mcp.sh"
    xdg = tmp_path / "xdg"
    plugin_data = tmp_path / "claude-plugin-data"
    prefix = launcher.read_text(encoding="utf-8").split("# Tier 1:", 1)[0]
    probe_file = tmp_path / "probe_ws.sh"
    probe_file.write_text(prefix + '\nprintf "%s\\n%s\\n" "$DATA_DIR" "$WORKSPACE"\n', encoding="utf-8")

    # Fresh install: Workspace defaults to shared XDG dir (outside ephemeral plugin data)
    env_fresh = {
        "HOME": str(tmp_path),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "XDG_DATA_HOME": str(xdg),
        "CLAUDE_PLUGIN_DATA": str(plugin_data),
        "OPENCLIPS_NO_PATH_AUGMENT": "1",
    }
    res_fresh = subprocess.run(
        ["bash", str(probe_file)],
        env=env_fresh,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert res_fresh.returncode == 0, res_fresh.stderr
    data_dir_out, ws_out = res_fresh.stdout.strip().splitlines()
    assert Path(data_dir_out) == plugin_data
    assert Path(ws_out) == xdg / "openclips" / "workspace"

    # Legacy migration: if legacy plugin-data workspace holds accounts, safely copy to shared XDG workspace
    # so uninstalling the plugin can never delete existing Accounts/Boards/Memory.
    legacy_acc = plugin_data / "workspace" / "accounts" / "a_legacy01"
    legacy_acc.mkdir(parents=True, exist_ok=True)
    (legacy_acc / "account.json").write_text('{"id":"a_legacy01","name":"Legacy"}\n', encoding="utf-8")
    res_legacy = subprocess.run(
        ["bash", str(probe_file)],
        env=env_fresh,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert res_legacy.returncode == 0, res_legacy.stderr
    _, ws_legacy = res_legacy.stdout.strip().splitlines()
    assert Path(ws_legacy) == xdg / "openclips" / "workspace"
    assert (xdg / "openclips" / "workspace" / "accounts" / "a_legacy01" / "account.json").is_file()


def test_launcher_clears_stale_dead_pid_lock_immediately(tmp_path):
    launcher = PLUGIN_DIR / "scripts" / "run-mcp.sh"
    data_dir = tmp_path / "data"
    lock_dir = data_dir / ".install.lock"
    lock_dir.mkdir(parents=True)
    (lock_dir / "pid").write_text("999999", encoding="utf-8")

    # Copy plugin dir outside repo checkout so Tier 1 doesn't exec before lock helpers load
    prefix = launcher.read_text(encoding="utf-8").split("if _needs_install;", 1)[0]
    prefix = prefix.replace("# Tier 1:", "# Tier 1 skipped\nif false; then\n#").replace(
        "# Tier 2:", "fi\n# Tier 2:"
    )
    probe_file = tmp_path / "probe_lock.sh"
    probe_file.write_text(
        prefix + '\n_acquire_lock\ncat "${LOCK_DIR}/pid"\n_release_lock\ntrap - EXIT INT TERM HUP\n',
        encoding="utf-8",
    )
    res = subprocess.run(
        ["bash", str(probe_file)],
        env={
            "HOME": str(tmp_path),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "OPENCLIPS_PLUGIN_DATA": str(data_dir),
            "OPENCLIPS_NO_PATH_AUGMENT": "1",
        },
        capture_output=True,
        text=True,
        timeout=10,
        stdin=subprocess.DEVNULL,
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip().isdigit()
    assert not lock_dir.exists()


def test_shared_skills_frontmatter_and_no_top_level_legacy_skills():
    assert not (ROOT / "skills").exists(), "top-level legacy skills/ directory must stay banned"

    skills_root = PLUGIN_DIR / "skills"
    found = sorted(p.name for p in skills_root.iterdir() if p.is_dir())
    assert found == list(EXPECTED_SKILLS)

    for skill_name in EXPECTED_SKILLS:
        skill_md = skills_root / skill_name / "SKILL.md"
        assert skill_md.is_file()
        meta, body = _parse_frontmatter(skill_md)
        assert meta.get("name") == skill_name
        assert isinstance(meta.get("description"), str) and meta["description"].strip()
        assert body.strip()


def test_plugin_files_contain_no_machine_local_paths():
    roots = (
        ROOT / ".claude-plugin",
        ROOT / ".agents",
        ROOT / "plugins",
    )
    offenders: list[str] = []
    for base in roots:
        for path in sorted(base.rglob("*")):
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if LOCAL_PATH_RE.search(text):
                offenders.append(path.relative_to(ROOT).as_posix())
    assert offenders == [], f"machine-local path found in plugin files: {offenders}"


def test_mcp_registry_server_json_and_smithery_manifest_parity():
    server_json = _load_json(ROOT / "server.json")
    assert server_json["$schema"] == "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json"
    assert server_json["name"] == "io.github.openclips/skills"
    assert server_json["title"] == "OpenClips"
    assert server_json["version"] == core.__version__
    assert len(server_json["description"]) <= 100
    assert server_json["repository"]["url"] == "https://github.com/openclips/skills"

    packages = server_json.get("packages") or []
    assert len(packages) == 1
    pkg = packages[0]
    assert pkg["registryType"] == "pypi"
    assert pkg["identifier"] == "openclips-core"
    assert pkg["version"] == core.__version__
    assert pkg["transport"]["type"] == "stdio"
    env_by_name = {e["name"]: e for e in pkg.get("environmentVariables") or []}
    assert list(env_by_name.keys()) == ["OPENCLIPS_API_KEY"]
    assert env_by_name["OPENCLIPS_API_KEY"]["isRequired"] is False
    assert env_by_name["OPENCLIPS_API_KEY"]["isSecret"] is True

    # PyPI README must carry the Official MCP Registry ownership verification comment.
    readme_text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"<!-- mcp-name: {server_json['name']} -->" in readme_text

    # Smithery stdio launcher config
    smithery_path = ROOT / "smithery.yaml"
    assert smithery_path.is_file()
    smithery = yaml.safe_load(smithery_path.read_text(encoding="utf-8"))
    start = smithery["startCommand"]
    assert start["type"] == "stdio"
    props = start["configSchema"]["properties"]
    assert "openclipsApiKey" in props
    assert "openclipsApiKey" not in (start["configSchema"].get("required") or [])
    assert "openclips-mcp" in start["commandFunction"]
    assert "OPENCLIPS_API_KEY" in start["commandFunction"]


def test_agent_setup_prompt_and_user_config_api_key_link():
    prompt_md = ROOT / "agent-setup" / "prompt.md"
    assert prompt_md.is_file()
    text = prompt_md.read_text(encoding="utf-8")
    assert "https://openclips.ai/agent-setup/prompt.md" in text
    assert "https://openclips.ai/settings/api" in text
    assert "claude plugin marketplace add openclips/skills" in text
    assert "claude plugin install openclips@openclips" in text
    assert "/plugin configure openclips@openclips" in text
    assert "openclips-director@openclips-director-marketplace" in text
    assert "codex plugin marketplace add openclips/skills" in text
    assert "codex plugin add openclips@openclips" in text
    assert "Do **not** use `curl | bash` inside an agent session" in text

    claude_plugin = _load_json(PLUGIN_DIR / ".claude-plugin" / "plugin.json")
    api_opt = claude_plugin["userConfig"]["openclips_api_key"]
    assert "https://openclips.ai/settings/api" in api_opt["description"]
    assert api_opt["sensitive"] is True
    assert api_opt["required"] is False


def test_local_managed_ffmpeg_resolver_and_sha256_bootstrap(tmp_path, monkeypatch):
    import gzip
    import hashlib
    from adapters import audio, renderer

    managed_bin = tmp_path / "openclips" / "bin"
    monkeypatch.setenv("OPENCLIPS_BIN_DIR", str(managed_bin))
    monkeypatch.setattr(audio.shutil, "which", lambda _name, **_kw: None)

    # Initially missing and not installing
    st_missing = audio.tools_status()
    assert st_missing["ok"] is False
    assert st_missing["missing"] == ["ffmpeg", "ffprobe"]
    assert "installing" not in st_missing

    # Active lock with current live PID marks installing=True
    lock_dir = managed_bin.parent / ".ffmpeg.lock"
    lock_dir.mkdir(parents=True)
    (lock_dir / "pid").write_text(str(os.getpid()), encoding="utf-8")
    st_installing = audio.tools_status()
    assert st_installing["ok"] is False
    assert st_installing.get("installing") is True
    (lock_dir / "pid").unlink()
    lock_dir.rmdir()

    # Build synthetic gzipped binaries and serve them via monkeypatched urlopen (zero sockets)
    fake_bins = {
        "ffmpeg-darwin-arm64.gz": gzip.compress(b"#!/bin/sh\necho fake-ffmpeg\n"),
        "ffprobe-darwin-arm64.gz": gzip.compress(b"#!/bin/sh\necho fake-ffprobe\n"),
    }
    digests = {k: hashlib.sha256(v).hexdigest() for k, v in fake_bins.items()}
    monkeypatch.setattr(audio, "platform_static_key", lambda **_kw: "darwin-arm64")
    monkeypatch.setattr(audio, "_FFMPEG_STATIC_SHA256", digests)

    class _FakeResp:
        def __init__(self, payload: bytes):
            self._buf = payload
            self._pos = 0

        def read(self, n: int = -1) -> bytes:
            if self._pos >= len(self._buf):
                return b""
            end = len(self._buf) if n < 0 else self._pos + n
            chunk = self._buf[self._pos:end]
            self._pos = end
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

    monkeypatch.setattr(
        audio.urllib.request,
        "urlopen",
        lambda req, timeout=120: _FakeResp(fake_bins[req.full_url.rsplit("/", 1)[-1]]),
    )

    res = audio.ensure_local_media_tools(managed_bin, force_local=True)
    assert res["ok"] is True
    assert res["installed"] == ["ffmpeg", "ffprobe"]
    assert Path(res["ffmpeg"]).is_file()
    assert Path(res["ffprobe"]).is_file()

    # Subsequent tools_status & renderer.environment() discover managed binaries automatically
    st_ready = audio.tools_status()
    assert st_ready["ok"] is True
    assert st_ready["ffmpeg"]["path"] == str(managed_bin / audio._binary_filename("ffmpeg"))
    assert st_ready["ffprobe"]["path"] == str(managed_bin / audio._binary_filename("ffprobe"))

    monkeypatch.delenv("HYPERFRAMES_FFMPEG_PATH", raising=False)
    monkeypatch.delenv("HYPERFRAMES_FFPROBE_PATH", raising=False)
    hf_env = renderer.environment(work_dir=tmp_path)
    assert hf_env["HYPERFRAMES_FFMPEG_PATH"] == str(managed_bin / audio._binary_filename("ffmpeg"))
    assert hf_env["HYPERFRAMES_FFPROBE_PATH"] == str(managed_bin / audio._binary_filename("ffprobe"))
    assert str(managed_bin) in hf_env["PATH"].split(os.pathsep)

    # Corrupt SHA-256 digest must fail loudly and leave no binary behind
    bad_bin = tmp_path / "corrupt" / "bin"
    monkeypatch.setattr(audio, "_FFMPEG_STATIC_SHA256", {k: "0" * 64 for k in fake_bins})
    try:
        audio.ensure_local_media_tools(bad_bin, force_local=True)
        assert False, "expected RuntimeError on SHA-256 mismatch"
    except RuntimeError as exc:
        assert "SHA-256 mismatch" in str(exc)
    assert not (bad_bin / audio._binary_filename("ffmpeg")).exists()


def test_cold_plugin_with_no_python_or_uv_reports_fix_and_keeps_stdout_clean(tmp_path):
    import shutil

    # A plugin-only cache without a checkout, runtime, uv, Python, or GUI PATH hints.
    plugin = tmp_path / "plugin"
    shutil.copytree(PLUGIN_DIR, plugin)
    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    for name in ("dirname", "mkdir", "cat", "head", "sed", "rm", "date"):
        (binary_dir / name).symlink_to(shutil.which(name))
    result = subprocess.run(
        ["bash", str(plugin / "scripts/run-mcp.sh")],
        executable=shutil.which("bash"),
        env={"HOME": str(tmp_path), "PATH": str(binary_dir), "OPENCLIPS_NO_PATH_AUGMENT": "1"},
        capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=5,
    )
    assert result.returncode == 1 and result.stdout == ""
    assert "uv or Python 3.12+" in result.stderr and "install.sh" in result.stderr
    assert not (tmp_path / ".local/share/openclips/.install.lock").exists()


def test_installer_routes_codex_to_explicit_paths_and_preserves_other_settings(tmp_path):
    """Stand in for package installation and the Codex CLI, using real launcher and file I/O."""
    import sys

    binary_dir = tmp_path / "bin"
    binary_dir.mkdir()
    xdg = tmp_path / "user data"
    workspace = tmp_path / "a $(false) Workspace"
    plugin_data = tmp_path / "codex" / "plugin data"
    registry = [{
        "name": "oc-mcp", "enabled": True,
        "transport": {"args": [str(PLUGIN_DIR / "scripts/run-mcp.sh")], "env": {
            "PLUGIN_ROOT": str(PLUGIN_DIR), "PLUGIN_DATA": str(plugin_data),
            "OPENCLIPS_PLUGIN_DATA": str(plugin_data),
        }},
    }]
    scripts = {
        "codex": 'if [ "$1" = mcp ]; then printf "%s\\n" "$MCP_LIST"; fi',
        "uv": """
if [ "$1" = venv ]; then
    mkdir -p "$5/bin"
    ln -sf "$BIN/fake-python" "$5/bin/python"
fi
""",
        "fake-python": """
case "$*" in
  *"print(core.__version__)"*) echo "$OC_TEST_VERSION" ;;
  *) exec "$TEST_PYTHON" "$@" ;;
esac
""",
        "npx": "exit 1",
        "ffmpeg": "exit 0",
        "ffprobe": "exit 0",
    }
    for name, code in scripts.items():
        script = binary_dir / name
        script.write_text("#!/bin/sh\n" + code + "\n")
        script.chmod(0o700)
    env = {
        "HOME": str(tmp_path), "PATH": f"{binary_dir}:/usr/bin:/bin", "BIN": str(binary_dir),
        "OC_TEST_VERSION": core.__version__, "TEST_PYTHON": sys.executable, "MCP_LIST": json.dumps(registry),
        "OPENCLIPS_NO_PATH_AUGMENT": "1", "OPENCLIPS_NONINTERACTIVE": "1",
        "OPENCLIPS_API_KEY": "dummy-inherited", "XDG_DATA_HOME": str(xdg),
        "OPENCLIPS_WORKSPACE": str(workspace),
    }

    def install(*options, key=""):
        proc = subprocess.run(
            ["bash", str(ROOT / "install.sh"), "--client", "codex", *options],
            env=env, input=key, capture_output=True, text=True, timeout=10,
        )
        assert proc.returncode == 0, proc.stderr
        assert "dummy-" not in proc.stdout + proc.stderr

    install()
    settings = xdg / "openclips/.env"
    assert not settings.exists(), "an inherited key must stay process-only"
    paths = plugin_data / ".openclips-paths"
    assert paths.read_text().splitlines() == [str(xdg), str(workspace)]
    # The registered launcher receives no custom variables from Codex.
    prefix = (PLUGIN_DIR / "scripts/run-mcp.sh").read_text().split("# Tier 1:", 1)[0]
    probe = tmp_path / "probe.sh"
    probe.write_text(prefix + '\nprintf "%s\\n%s\\n" "$SHARED_DATA_DIR" "$WORKSPACE"\n')
    plugin_env = {
        "HOME": str(tmp_path), "PATH": env["PATH"], "OPENCLIPS_NO_PATH_AUGMENT": "1",
        **registry[0]["transport"]["env"],
    }
    response = subprocess.run(["bash", str(probe)], env=plugin_env, text=True, capture_output=True, check=True)
    assert response.stdout.splitlines() == [str(xdg / "openclips"), str(workspace)]
    npm_cache = tmp_path / "npm $(false) cache"
    xdg_cache = tmp_path / "cache"
    env.update(NPM_CONFIG_CACHE=str(npm_cache), XDG_CACHE_HOME=str(xdg_cache))
    install()
    assert paths.read_text().splitlines() == [str(xdg), str(workspace), str(npm_cache), str(xdg_cache)]
    assert paths.stat().st_mode & 0o777 == 0o600
    probe.write_text(prefix + '\nprintf "%s\\n%s\\n" "${npm_config_cache:-$NPM_CONFIG_CACHE}" "$XDG_CACHE_HOME"\n')

    def probe_cache(**override):
        return subprocess.run(["bash", str(probe)], env={**plugin_env, **override}, text=True,
                              capture_output=True, check=True).stdout.splitlines()

    assert probe_cache() == [str(npm_cache), str(xdg_cache)]
    assert probe_cache(NPM_CONFIG_CACHE="/new/npm", XDG_CACHE_HOME="/new/cache") == ["/new/npm", "/new/cache"]
    env["npm_config_cache"] = "/opt/other"
    install()
    assert probe_cache() == ["/opt/other", str(xdg_cache)]
    del env["npm_config_cache"], env["NPM_CONFIG_CACHE"], env["XDG_CACHE_HOME"]
    settings.write_text("# preserve\nOTHER=keep\nexport OPENCLIPS_API_KEY = prior\n")
    install("--api-key-stdin", key="dummy-new\n")
    assert settings.read_text() == "# preserve\nOTHER=keep\nOPENCLIPS_API_KEY=dummy-new\n"
    assert settings.stat().st_mode & 0o777 == 0o600
    del env["XDG_DATA_HOME"], env["OPENCLIPS_WORKSPACE"]
    install()
    assert not paths.exists(), "reinstalling without overrides must clear stale Codex paths"
    assert workspace.is_dir()


def test_installer_missing_cli_and_option_values_do_not_report_success(tmp_path):
    cmd = ["bash", str(ROOT / "install.sh")]
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "OPENCLIPS_NO_PATH_AUGMENT": "1"}
    for args, error in [
        (["--spec"], "requires a value"), (["--api-key", "--dry-run"], "requires a value"),
        (["--client", "codex"], "Requested CLI"), (["--api-key-stdin", "--skip-plugin"], "needs a key"),
    ]:
        proc = subprocess.run(cmd + args, env=env, input="", text=True, capture_output=True, timeout=5)
        assert proc.returncode != 0 and error in proc.stderr
    assert not (tmp_path / ".local").exists()


def test_installer_warms_renderer_during_python_setup_then_waits(tmp_path):
    """Coordinate on files instead of measuring wall time. A serial install deadlocks here."""
    scripts = {
        "npx": r"""
[ -z "${OPENCLIPS_API_KEY:-}" ] && [ -z "${API_KEY:-}" ] || exit 31
if read -r unexpected; then exit 32; fi
touch "$HOME/node-ready"
count=0
while [ ! -f "$HOME/python-ready" ]; do
    count=$((count + 1)); [ "$count" -lt 200 ] || exit 33
    sleep .02
done
touch "$HOME/node-verified"
""",
        "uv": r"""
if [ "$1" = venv ]; then
    mkdir -p "$5/bin"
    ln -s "$HOME/bin/test-python" "$5/bin/python"
    count=0
    while [ ! -f "$HOME/node-ready" ]; do
        count=$((count + 1)); [ "$count" -lt 200 ] || exit 34
        sleep .02
    done
else
    touch "$HOME/python-ready"
fi
""",
        "test-python": 'echo "$VERSION"',
        "ffmpeg": "exit 0",
        "ffprobe": "exit 0",
    }
    binary = tmp_path / "bin"
    binary.mkdir()
    for name, program in scripts.items():
        path = binary / name
        path.write_text("#!/bin/sh\nset -eu\n" + program + "\n")
        path.chmod(0o700)
    env = {"HOME": str(tmp_path), "PATH": f"{binary}:/usr/bin:/bin", "VERSION": core.__version__,
           "OPENCLIPS_API_KEY": "dummy-inherited", "API_KEY": "unrelated", "OPENCLIPS_NO_PATH_AUGMENT": "1"}
    result = subprocess.run(["bash", str(ROOT / "install.sh"), "--client", "none"], env=env,
                            input="remaining piped script\n", text=True, capture_output=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "node-verified").is_file()
    assert len(list((tmp_path / ".local/share/openclips").glob(".hyperframes-*-ready"))) == 1
    assert "[OK] Render engine: HyperFrames" in result.stdout
    assert "dummy-inherited" not in result.stdout + result.stderr
    assert not (tmp_path / ".local/share/openclips/.env").exists()
