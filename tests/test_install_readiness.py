"""Local first-run diagnostics. All credential files and tools are synthetic."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from adapters import audio, env, renderer, video_engine
from adapters.renderer import node as find_node
from core import tools
from tests import corekit

ROOT = Path(__file__).resolve().parents[1]


def test_process_only_mode_disables_even_cached_and_explicit_files(monkeypatch, tmp_path):
    explicit = tmp_path / "test-only.env"
    explicit.write_text("GOOGLE_API_KEY=file-only\nOPENCLIPS_API_KEY=stale\n")
    monkeypatch.setenv("OPENCLIPS_ENV_FILE", str(explicit))
    monkeypatch.delenv("OPENCLIPS_NO_DOTENV", raising=False)
    env.reload()
    assert env.get("GOOGLE_API_KEY") == "file-only"
    monkeypatch.setenv("OPENCLIPS_NO_DOTENV", "1")
    monkeypatch.setattr(env, "_dotenv", lambda: pytest.fail("file discovery must be bypassed"))
    ws = corekit.stage(tmp_path / "ws")
    free = tools.call(ws, "context", {"include_catalog": False})
    assert free["ok"] and free["env_paths"] == []
    assert not any(provider["ready"] for provider in free["providers"].values())
    monkeypatch.setenv("OPENCLIPS_API_KEY", "dummy-process-only")
    single = tools.call(ws, "context", {"include_catalog": False})
    assert single["ok"] and single["env_paths"] == []
    assert {name for name, p in single["providers"].items() if p["ready"]} == {"openclips_api"}
    assert single["capabilities"]["ai_generation"]["ready"]
    assert "not been checked" in single["capabilities"]["ai_generation"]["note"]
    assert all(v not in json.dumps(single) for v in ("dummy-process-only", "file-only", "stale"))


def test_unrelated_file_touch_cannot_reactivate_an_old_key(monkeypatch, tmp_path):
    root_file = tmp_path / ".env"
    root_file.write_text("OPENCLIPS_API_KEY=old-file-key\n")
    extra = tmp_path / "explicit.env"
    extra.write_text("OTHER=value\n")
    monkeypatch.delenv("OPENCLIPS_NO_DOTENV", raising=False)
    monkeypatch.setenv("OPENCLIPS_ENV_FILE", str(extra))
    monkeypatch.setenv("OPENCLIPS_API_KEY", "active-at-launch")
    monkeypatch.setitem(env._STARTUP_ENV, "OPENCLIPS_API_KEY", "active-at-launch")
    before = env._PROCESS_START_NS - 10_000_000_000
    after = env._PROCESS_START_NS + 10_000_000_000
    os.utime(root_file, ns=(before, before))
    os.utime(extra, ns=(after, after))
    env.reload()
    assert env.get("OPENCLIPS_API_KEY") == "active-at-launch"
    assert env.get("OTHER") == "value"
    monkeypatch.setenv("OPENCLIPS_API_KEY", "${OPENCLIPS_API_KEY}")
    assert env.get("OPENCLIPS_API_KEY") == "old-file-key"
    root_file.write_bytes(b"\xff\xff")
    assert env.get("OPENCLIPS_API_KEY") == ""


def test_fallback_engine_does_not_mask_missing_primary(monkeypatch, tmp_path):
    monkeypatch.setattr(renderer, "node", lambda: None)
    monkeypatch.setattr(video_engine, "effectcraft_ready", lambda: {"engine": "fallback", "ok": True})
    monkeypatch.setattr(audio, "tools_status", lambda: {"ok": True})
    ctx = tools.call(corekit.stage(tmp_path / "ws"), "context", {"include_catalog": False})
    assert ctx["ok"] and ctx["engines"]["fallback"]["ready"]
    assert not ctx["capabilities"]["local_render"]["ready"]
    assert "Node.js" in ctx["capabilities"]["local_render"]["fix"]


def test_broken_executable_is_detected_and_rechecked_without_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("OPENCLIPS_API_KEY", "dummy-process-only")
    for name in ("ffmpeg", "ffprobe", "yt-dlp"):
        exe = tmp_path / name
        exe.write_text('#!/bin/sh\ntest -z "$OPENCLIPS_API_KEY"\n')
        exe.chmod(0o700)
    assert audio.tools_status()["ok"]
    (tmp_path / "ffprobe").write_text("#!/bin/sh\nexit 1\n")
    (tmp_path / "yt-dlp").write_text("#!/bin/sh\nexit 1\n")
    result = audio.tools_status()
    assert not result["ok"] and result["missing"] == ["ffprobe"]
    assert not result["yt_dlp"]["ok"] and "version check" in result["fix"]
    assert "dummy-process-only" not in json.dumps(result)


def test_pinned_renderer_can_run_with_node_and_no_npx(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OPENCLIPS_BIN_DIR", str(tmp_path))
    node = tmp_path / "node"
    node.write_text("#!/bin/sh\nexit 0\n")
    node.chmod(0o700)
    monkeypatch.setattr(renderer, "local_bin", lambda: tmp_path / "hyperframes")
    assert find_node() == str(node)
    monkeypatch.setattr(renderer, "local_bin", lambda: None)
    assert find_node() is None


def test_npx_without_node_says_that_node_is_missing(monkeypatch, tmp_path):
    """`npx` is a script that Node.js runs: found alone it cannot draw, and a refused render says what is missing."""
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OPENCLIPS_BIN_DIR", str(tmp_path))
    (tmp_path / "npx").write_text("#!/usr/bin/env node\n")
    (tmp_path / "npx").chmod(0o700)
    assert find_node() is None
    monkeypatch.setattr(renderer, "node", find_node)
    with pytest.raises(video_engine.EngineError) as no:
        video_engine.choose_engine({"canvas": {"width": 1080, "height": 1920}, "tracks": {"beats": [{"device": "scene", "scene": "scenes/a.html", "start": 0, "end": 2}]}})
    assert "Node.js" in str(no.value) and "Install Node.js 22" in no.value.fix


def test_doctor_reports_incomplete_runtime_without_import_traceback(tmp_path):
    proc = subprocess.run(
        [sys.executable, "-S", str(ROOT / "tools" / "doctor.py")], cwd=tmp_path,
        env={"HOME": str(tmp_path), "OPENCLIPS_NO_DOTENV": "1"}, capture_output=True, text=True,
    )
    assert proc.returncode == 1 and "make setup" in proc.stdout
    assert "Traceback" not in proc.stderr


def test_a_machine_without_the_browser_is_not_ready(monkeypatch):
    monkeypatch.setattr(renderer, "node", lambda: "/bin/node")

    def run(args, cwd, timeout=None):
        said = (0, renderer.VERSION, "") if args == ["--version"] else (1, "", "Chrome not found. Run: npx hyperframes browser ensure")
        return subprocess.CompletedProcess(args, *said)
    monkeypatch.setattr(renderer, "run", run)
    told = renderer.ready()
    assert not told["ok"] and "browser" in told["why"] and renderer.BROWSER in told["fix"]
    monkeypatch.setattr(renderer, "run", lambda args, cwd, timeout=None: subprocess.CompletedProcess(args, 0, renderer.VERSION if args == ["--version"] else "/Applications/Chrome", ""))
    assert renderer.ready()["ok"]


def test_a_node_of_nvm_is_found_when_the_path_has_none(monkeypatch, tmp_path):
    for version in ("v9.11.2", "v22.3.0", "v20.1.0"):
        folder = tmp_path / ".nvm" / "versions" / "node" / version / "bin"
        folder.mkdir(parents=True)
        for name in ("node", "npx"):
            (folder / name).write_text("#!/bin/sh\nexit 0\n")
            (folder / name).chmod(0o700)
    monkeypatch.delenv("NVM_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setenv("OPENCLIPS_BIN_DIR", str(tmp_path / "empty"))
    assert "v22.3.0" in str(find_node())


def test_a_page_that_the_browser_could_not_open_is_named_beside_the_lint():
    done = subprocess.CompletedProcess([], 1, "Lint: 0 error(s), 2 warning(s)", "page.goto: net::ERR_ACCESS_DENIED at http://127.0.0.1:9/")
    assert "net::ERR_ACCESS_DENIED" in renderer.report(done)


@pytest.mark.parametrize("ask", ["--help", "-h"])
def test_each_command_tells_its_own_arguments(capsys, ask):
    from core import cli
    assert cli.main(["render", ask]) == 0
    said = capsys.readouterr().out
    assert said.startswith("  render\n") and "--action" in said and "--payload" not in said
