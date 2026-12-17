"""Blender 5.x Floor Plan Adapter (`rust-blender-mcp` warm daemon + direct `blender -b` fallback).

Pure adapter module (zero imports from `core/`). Runs with a sanitized environment so provider
API keys never reach Blender or MCP child processes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from adapters import paths

KEEP_ENV = (
    "PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "USER", "LOGNAME", "SHELL",
    "OPENCLIPS_BLENDER_BIN", "OPENCLIPS_RUST_BLENDER_MCP_BIN",
    "BLENDER_USER_CONFIG", "BLENDER_USER_SCRIPTS", "BLENDER_SYSTEM_SCRIPTS",
)
KEEP_ENV_PREFIXES = ("LC_", "XDG_", "CUDA_", "NVIDIA_", "HIP_", "CYCLES_")


class Scene3DError(RuntimeError):
    """Raised when a 3D build or render step fails."""


def _clean_env() -> dict[str, str]:
    env = {
        k: v for k, v in os.environ.items()
        if k in KEEP_ENV or k.startswith(KEEP_ENV_PREFIXES)
    }
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def find_rust_blender_mcp() -> Path | None:
    """Resolve `rust-blender-mcp` binary from env override or PATH."""
    explicit = os.environ.get("OPENCLIPS_RUST_BLENDER_MCP_BIN", "").strip()
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return p
    found = shutil.which("rust-blender-mcp")
    return Path(found) if found else None


def find_blender_bin() -> Path | None:
    """Resolve Blender executable from env override, PATH, or standard macOS app bundle."""
    explicit = os.environ.get("OPENCLIPS_BLENDER_BIN", "").strip()
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return p
    for name in ("blender", "Blender"):
        found = shutil.which(name)
        if found:
            return Path(found)
    mac_default = Path("/Applications/Blender.app/Contents/MacOS/Blender")
    if mac_default.is_file():
        return mac_default
    return None


class RustBlenderSession:
    """Persistent warm headless Blender session over `rust-blender-mcp` stdio JSON-RPC.

    Amortizes Blender startup (`~650 ms`) across an entire batch of floor plans; each subsequent
    plan resets the scene in `<1 ms`, builds geometry in `~60-140 ms`, exports `.blend` + `.glb`,
    and renders Cycles without cold-start overhead.
    """

    def __init__(self, mcp_bin: Path | None = None, *, timeout_s: float = 180.0):
        self.mcp_bin = mcp_bin or find_rust_blender_mcp()
        self.timeout_s = timeout_s
        self._proc: subprocess.Popen | None = None
        self._req_id = 0
        self.warm_launch_ms: float | None = None

    def __enter__(self) -> "RustBlenderSession":
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def start(self) -> dict:
        if self.mcp_bin is None or not self.mcp_bin.is_file():
            raise Scene3DError("`rust-blender-mcp` binary not found (set OPENCLIPS_RUST_BLENDER_MCP_BIN or add to PATH)")
        env = _clean_env()
        blender_bin = find_blender_bin()
        if blender_bin is not None:
            env["BLENDER_PATH"] = str(blender_bin)
        env["BMCP_FACTORY_STARTUP"] = "1"
        self._proc = subprocess.Popen(
            [str(self.mcp_bin), "--exec", "full", "--factory-startup"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            env=env,
        )
        self._rpc("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "openclips-scene3d", "version": "1.0.0"},
        })
        self._notify("notifications/initialized", {})
        t0 = time.perf_counter()
        res = self.call_tool("session", {"action": "launch", "headless": True})
        self.warm_launch_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return res

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            self.call_tool("session", {"action": "close"})
        except Exception:
            pass
        try:
            self._proc.terminate()
            self._proc.wait(timeout=5)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        self._proc = None

    def _notify(self, method: str, params: dict) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise Scene3DError("RustBlenderSession is not started")
        self._proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, "params": params}) + "\n")
        self._proc.stdin.flush()

    def _rpc(self, method: str, params: dict) -> dict:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise Scene3DError("RustBlenderSession is not started")
        self._req_id += 1
        rid = self._req_id
        self._proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}) + "\n")
        self._proc.stdin.flush()
        while True:
            line = self._proc.stdout.readline()
            if not line:
                err = self._proc.stderr.read() if self._proc.stderr else ""
                raise Scene3DError(f"rust-blender-mcp exited unexpectedly: {err[:400]}")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == rid:
                if "error" in msg:
                    raise Scene3DError(f"rust-blender-mcp RPC error: {msg['error']}")
                return msg.get("result") or {}

    def call_tool(self, name: str, arguments: dict) -> dict:
        res = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if res.get("isError"):
            txt = " ".join(c.get("text", "") for c in res.get("content") or () if isinstance(c, dict))
            raise Scene3DError(f"rust-blender-mcp tool `{name}` error: {txt}")
        return res

    def render_floorplan(
        self,
        scene_path: Path,
        out_dir: Path,
        *,
        look_path: Path | None = None,
        look_override_path: Path | None = None,
        cycles_samples: int = 32,
        long_edge: int = 1600,
        render_eevee: bool = False,
        use_gpu: bool = False,
    ) -> dict:
        script_dir = paths.scene3d_dir()
        look_file = look_path or (script_dir / "emerald_look.json")
        out_dir.mkdir(parents=True, exist_ok=True)
        code = (
            f"import importlib, sys; "
            f"p={str(script_dir)!r}; "
            f"sys.path.insert(0, p) if p not in sys.path else None; "
            f"import blender_floorplan; importlib.reload(blender_floorplan); "
            f"blender_floorplan.build_and_render("
            f"{str(scene_path)!r}, {str(look_file)!r}, {str(out_dir)!r}, "
            f"cycles_samples={int(cycles_samples)}, long_edge={int(long_edge)}, "
            f"render_eevee={bool(render_eevee)}, use_gpu={bool(use_gpu)}, "
            f"look_override_path={str(look_override_path) if look_override_path else None!r})"
        )
        t0 = time.perf_counter()
        self.call_tool("exec", {"code": code})
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        timing_path = out_dir / "timing_blender.json"
        if not timing_path.is_file():
            raise Scene3DError(f"Blender render completed without writing {timing_path}")
        timing = json.loads(timing_path.read_text(encoding="utf-8"))
        timing["backend"] = "rust-blender-mcp"
        timing["mcp_roundtrip_ms"] = dt_ms
        if self.warm_launch_ms is not None:
            timing["warm_launch_ms"] = self.warm_launch_ms
        return timing


def render_blender(
    scene_path: Path,
    out_dir: Path,
    *,
    look_override: dict | None = None,
    cycles_samples: int = 32,
    long_edge: int = 1600,
    render_eevee: bool = False,
    use_gpu: bool = False,
    backend: str = "auto",
    session: RustBlenderSession | None = None,
) -> dict:
    """Build `.blend`, export `.glb`, and render Cycles PNG from canonical `SceneSpec v1` JSON."""
    scene_path = Path(scene_path).resolve()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    script_dir = paths.scene3d_dir()
    look_path = script_dir / "emerald_look.json"
    blender_script = script_dir / "blender_floorplan.py"

    override_file: Path | None = None
    tmp_dir: tempfile.TemporaryDirectory | None = None
    if look_override:
        tmp_dir = tempfile.TemporaryDirectory(prefix="oc_look_")
        override_file = Path(tmp_dir.name) / "look_override.json"
        override_file.write_text(json.dumps(look_override, indent=2), encoding="utf-8")

    try:
        if session is not None:
            return session.render_floorplan(
                scene_path,
                out_dir,
                look_path=look_path,
                look_override_path=override_file,
                cycles_samples=cycles_samples,
                long_edge=long_edge,
                render_eevee=render_eevee,
                use_gpu=use_gpu,
            )

        mcp_bin = find_rust_blender_mcp() if backend in ("auto", "mcp", "rust-blender-mcp") else None
        if mcp_bin is not None:
            with RustBlenderSession(mcp_bin) as sess:
                return sess.render_floorplan(
                    scene_path,
                    out_dir,
                    look_path=look_path,
                    look_override_path=override_file,
                    cycles_samples=cycles_samples,
                    long_edge=long_edge,
                    render_eevee=render_eevee,
                    use_gpu=use_gpu,
                )

        if backend in ("mcp", "rust-blender-mcp"):
            raise Scene3DError("`rust-blender-mcp` requested explicitly but not found")

        blender_bin = find_blender_bin()
        if blender_bin is None:
            raise Scene3DError("Blender executable not found (set OPENCLIPS_BLENDER_BIN or install Blender 5.x)")

        t0 = time.perf_counter()
        py_expr = (
            f"import sys; sys.path.insert(0, {str(script_dir)!r}); "
            f"import blender_floorplan; "
            f"blender_floorplan.build_and_render("
            f"{str(scene_path)!r}, {str(look_path)!r}, {str(out_dir)!r}, "
            f"cycles_samples={int(cycles_samples)}, long_edge={int(long_edge)}, "
            f"render_eevee={bool(render_eevee)}, use_gpu={bool(use_gpu)}, "
            f"look_override_path={str(override_file) if override_file else None!r})"
        )
        proc = subprocess.run(
            [str(blender_bin), "-b", "--factory-startup", "--python-expr", py_expr],
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            env=_clean_env(),
            timeout=240,
            check=False,
        )
        if proc.returncode != 0:
            raise Scene3DError(f"Blender CLI failed (rc={proc.returncode}): {proc.stderr[-600:] or proc.stdout[-600:]}")
        timing_path = out_dir / "timing_blender.json"
        if not timing_path.is_file():
            raise Scene3DError(f"Blender CLI finished without writing {timing_path}")
        timing = json.loads(timing_path.read_text(encoding="utf-8"))
        timing["backend"] = "blender-cli"
        timing["subprocess_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        return timing
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()
