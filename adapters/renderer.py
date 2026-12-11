"""The renderer: the one place of the platform that starts an engine, and the one place that
names it, at one fixed version. A newer version is refused until a person has looked at the
kit's outputs made with it.

HyperFrames renders static HTML layouts and video compositions deterministically at a pinned
version; EffectCraft remains an optional fallback for vertical non-HTML video timelines.

The engine sends nothing out. It is started only if it is already on this machine (no install
at draw time), with its describe step off, its usage reports off, and in an environment that
holds no key of a provider: only the names of `KEEP` pass. It runs inside the folder of the page
it draws, never in a folder that could hold a user's `.env`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ENGINE = "hyperframes"
VERSION = "0.9.75"   # pinned renderer version verified against the bundled kit
COMMAND = ["npx", "--no-install", f"{ENGINE}@{VERSION}"]
INSTALL = f"npx --yes {ENGINE}@{VERSION} --version"   # what puts the engine on a machine, once, with the network open
# The engine's own roads to the network, each closed: its usage reports, its look for a newer version at the
# package registry, the install that would follow, and its look for newer skills.
SWITCHES = {"DO_NOT_TRACK": "1", "HYPERFRAMES_NO_TELEMETRY": "1", "HYPERFRAMES_NO_UPDATE_CHECK": "1",
            "HYPERFRAMES_NO_AUTO_INSTALL": "1", "HYPERFRAMES_SKIP_SKILLS": "1", "NO_UPDATE_NOTIFIER": "1",
            # Node's runner too: without this it asks the registry about a package that it already has, and with
            # the network closed it waits for a timeout before answering.
            "npm_config_offline": "true", "npm_config_update_notifier": "false"}
# What the engine's process may see of the environment: where programs and caches are, and its
# own settings. No other name passes, so no key of a provider reaches it.
KEEP = ("PATH", "HOME", "TMPDIR", "TEMP", "TMP", "LANG", "USER", "LOGNAME", "SHELL", "npm_config_cache", "NPM_CONFIG_CACHE",
        "PUPPETEER_EXECUTABLE_PATH", "PUPPETEER_CACHE_DIR", "CHROME_PATH",
        "HYPERFRAMES_CACHE_DIR", "HYPERFRAMES_RENDER_LOCK_DIR", "HYPERFRAMES_EXTRACT_CACHE_DIR",
        "HYPERFRAMES_FFMPEG_PATH", "HYPERFRAMES_FFPROBE_PATH",
        "OPENCLIPS_HYPERFRAMES_BIN", "OPENCLIPS_BIN_DIR")
KEEP_STARTS = ("LC_", "XDG_", "PRODUCER_")
READY_S = 15    # the longest the engine may take to say its version: one call answers within 30 seconds
STILL_S = 150   # the longest one still may take


class Failed(Exception):
    """The engine did not draw. The words say why, and `fix` what repairs it."""

    def __init__(self, why: str, fix: str):
        super().__init__(why)
        self.fix = fix


def _pkg_version_matches(bin_path: Path, version: str = VERSION) -> bool:
    """Verify a candidate local `hyperframes` binary belongs to the pinned `VERSION`."""
    try:
        resolved = bin_path.resolve()
    except OSError:
        return False
    for parent in (resolved.parent, *resolved.parents):
        pkg = parent / "package.json"
        if pkg.is_file():
            try:
                doc = json.loads(pkg.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            if isinstance(doc, dict) and doc.get("name") == ENGINE:
                return str(doc.get("version") or "").strip() == version
    return False


def local_bin() -> Path | None:
    """Resolve a pinned local `hyperframes` binary so sandboxed runs avoid `npx` registry/cache writes.

    Checks in order:
    1. Explicit `OPENCLIPS_HYPERFRAMES_BIN` environment override (when pointing to an existing file).
    2. Repo-local `node_modules/.bin/hyperframes` matching `VERSION`.
    3. Cached npm `_npx/*/node_modules/.bin/hyperframes` matching `VERSION` (even when a newer
       version was also cached alongside it).
    """
    explicit = str(os.environ.get("OPENCLIPS_HYPERFRAMES_BIN") or "").strip()
    if explicit:
        cand = Path(explicit).expanduser()
        if cand.is_file():
            return cand

    repo_bin = Path(__file__).resolve().parent.parent / "node_modules" / ".bin" / ENGINE
    if repo_bin.is_file() and _pkg_version_matches(repo_bin):
        return repo_bin

    global_bin = shutil.which(ENGINE)
    if global_bin:
        cand = Path(global_bin)
        if cand.is_file() and _pkg_version_matches(cand):
            return cand

    cache_roots: list[Path] = []
    for key in ("npm_config_cache", "NPM_CONFIG_CACHE"):
        raw = str(os.environ.get(key) or "").strip()
        if raw:
            cache_roots.append(Path(raw).expanduser())
    home = str(os.environ.get("HOME") or "").strip()
    if home:
        cache_roots.append(Path(home) / ".npm")
    seen_roots: set[Path] = set()
    for root in cache_roots:
        if root in seen_roots:
            continue
        seen_roots.add(root)
        npx_dir = root / "_npx"
        if not npx_dir.is_dir():
            continue
        try:
            entries = sorted(npx_dir.iterdir())
        except OSError:
            continue
        for entry in entries:
            cand = entry / "node_modules" / ".bin" / ENGINE
            if cand.is_file() and _pkg_version_matches(cand):
                return cand
    return None


def command() -> list[str]:
    """Command prefix used to invoke HyperFrames: pinned local binary when found, else `COMMAND`."""
    pinned = local_bin()
    return [str(pinned)] if pinned is not None else list(COMMAND)


def _writable_dir(candidate: Path) -> Path | None:
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        if os.access(candidate, os.W_OK):
            return candidate
    except OSError:
        pass
    return None


def environment(*, work_dir: Path | None = None) -> dict:
    """The environment of the engine's process, with writable cache & lock dirs for sandboxed runs."""
    kept = {name: value for name, value in os.environ.items() if name in KEEP or name.startswith(KEEP_STARTS)}
    env_map = {**kept, **SWITCHES}
    fallback_cache = (
        (Path(work_dir) / ".hyperframes-cache")
        if work_dir is not None
        else (Path(tempfile.gettempdir()) / "openclips-hyperframes-cache")
    )
    if not str(env_map.get("HYPERFRAMES_CACHE_DIR") or "").strip():
        chosen = _writable_dir(fallback_cache) or _writable_dir(Path(tempfile.gettempdir()) / "openclips-hyperframes-cache")
        env_map["HYPERFRAMES_CACHE_DIR"] = str(chosen or fallback_cache)
    if not str(env_map.get("HYPERFRAMES_RENDER_LOCK_DIR") or "").strip():
        lock_cand = Path(env_map["HYPERFRAMES_CACHE_DIR"]) / "locks"
        chosen_lock = _writable_dir(lock_cand) or _writable_dir(Path(tempfile.gettempdir()) / "openclips-hyperframes-locks")
        env_map["HYPERFRAMES_RENDER_LOCK_DIR"] = str(chosen_lock or lock_cand)
    if not str(env_map.get("HYPERFRAMES_EXTRACT_CACHE_DIR") or "").strip():
        extract_cand = Path(env_map["HYPERFRAMES_CACHE_DIR"]) / "extract"
        chosen_extract = _writable_dir(extract_cand) or _writable_dir(Path(tempfile.gettempdir()) / "openclips-hyperframes-extract")
        env_map["HYPERFRAMES_EXTRACT_CACHE_DIR"] = str(chosen_extract or extract_cand)
    # Surface OpenClips-managed local ffmpeg/ffprobe binaries so HyperFrames works without Homebrew/apt.
    from adapters.audio import local_media_bin_dir, resolve_media_binary

    managed_bin = local_media_bin_dir()
    if managed_bin.is_dir():
        cur_path = str(env_map.get("PATH") or "")
        parts = cur_path.split(os.pathsep) if cur_path else []
        if str(managed_bin) not in parts:
            env_map["PATH"] = f"{managed_bin}{os.pathsep}{cur_path}" if cur_path else str(managed_bin)
    if not str(env_map.get("HYPERFRAMES_FFMPEG_PATH") or "").strip():
        resolved_ff = resolve_media_binary("ffmpeg")
        if resolved_ff:
            env_map["HYPERFRAMES_FFMPEG_PATH"] = resolved_ff
    if not str(env_map.get("HYPERFRAMES_FFPROBE_PATH") or "").strip():
        resolved_fp = resolve_media_binary("ffprobe")
        if resolved_fp:
            env_map["HYPERFRAMES_FFPROBE_PATH"] = resolved_fp
    return env_map


def run(args: list[str], cwd: Path, timeout: float = STILL_S) -> subprocess.CompletedProcess:
    """Start the engine once. Every test replaces this."""
    return subprocess.run([*command(), *args], cwd=cwd, env=environment(work_dir=cwd), capture_output=True, text=True, timeout=timeout)


def report(done: subprocess.CompletedProcess) -> str:
    """What the engine printed, for a message: each error line (✗) with its fix and then the count,
    so that the errors never fall behind its warnings; the last 600 characters when it printed none."""
    said = (done.stdout + done.stderr).strip()
    lines = [ln.strip() for ln in said.splitlines()]
    errors = [ln for before, ln in zip(["", *lines], lines) if "✗" in ln or ("✗" in before and ln.startswith("Fix:"))]
    return " ".join(errors + [ln for ln in lines if "error(s)" in ln][-1:]) if errors else said[-600:]


def node() -> str | None:
    """Where Node.js's runner is on this machine, or None."""
    return shutil.which("npx", path=environment().get("PATH"))


def ready() -> dict:
    """Whether this machine can draw: the engine, at its fixed version, is on it. The answer
    names the engine and the version, and when it cannot draw, why and the fix."""
    base = {"engine": ENGINE, "version": VERSION}
    if node() is None:
        return {**base, "ok": False, "why": "Node.js (`npx`) was not found on PATH: the engine runs on it",
                "fix": f"Install Node.js 22 or newer (or add it to PATH), then run `{INSTALL}` once with the network open."}
    with tempfile.TemporaryDirectory() as scratch:   # an empty folder: the engine reads the folder it runs in
        try:
            done = run(["--version"], Path(scratch), timeout=READY_S)
        except (OSError, subprocess.TimeoutExpired) as e:
            return {**base, "ok": False, "why": f"the engine did not start: {e}", "fix": f"Run `{INSTALL}` once with the network open."}
    if done.returncode != 0 or VERSION not in done.stdout:
        return {**base, "ok": False, "why": f"{ENGINE} {VERSION} is not on this machine",
                "fix": f"Run `{INSTALL}` once with the network open: it puts the engine on this machine. Nothing of a "
                       "user's is sent."}
    return {**base, "ok": True}


def stills(comp: Path, at: list[float], out: Path) -> dict:
    """Take one still of the page in `comp` at each moment of `at`, into the folder `out`. The
    answer names the engine and its version, and the files in the order of the moments."""
    if out.exists():
        shutil.rmtree(out)
    try:
        done = run(["snapshot", ".", "--at", ",".join(f"{t:g}" for t in at), "--no-end", "--describe", "false", "--no-browser-gpu",
                    "--json", "-o", str(out)], comp)
    except subprocess.TimeoutExpired:
        raise Failed(f"{ENGINE} took longer than {STILL_S} s for one page", "Call again. When it fails again, report this fault.") from None
    except OSError as e:
        raise Failed(f"{ENGINE} did not start: {e}", f"Run `{INSTALL}` once with the network open.") from None
    files = sorted(out.glob("frame-*.png")) if out.is_dir() else []
    if done.returncode != 0 or len(files) != len(at):
        raise Failed(f"{ENGINE} drew {len(files)} of {len(at)} stills: {report(done)}",
                     f"Run `{INSTALL}` once with the network open, then call again. When it fails again, report this fault.")
    return {"engine": ENGINE, "version": _version(done.stdout), "files": files}


def video_snapshots(
    comp: Path,
    out: Path,
    *,
    at: list[float] | None = None,
    range_s: tuple[float, float] | None = None,
    frames: int | None = None,
    zoom: str | None = None,
    zoom_scale: float | None = None,
    against: Path | None = None,
    review: bool = False,
) -> dict:
    """Capture fast partial inspection stills / review sheets / against-reference comparisons via HyperFrames."""
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)
    cli_args = ["snapshot", "."]
    if at:
        cli_args += ["--at", ",".join(f"{float(t):g}" for t in at)]
    elif range_s is not None:
        cli_args += ["--range", f"{float(range_s[0]):g},{float(range_s[1]):g}"]
        if frames is not None:
            cli_args += ["--frames", str(int(frames))]
    elif frames is not None:
        cli_args += ["--frames", str(int(frames))]
    if zoom:
        cli_args += ["--zoom", str(zoom)]
        if zoom_scale is not None:
            cli_args += ["--zoom-scale", f"{float(zoom_scale):g}"]
    if against is not None:
        cli_args += ["--against", str(Path(against).resolve())]
    if review:
        cli_args.append("--review")
    cli_args += ["--no-end", "--describe", "false", "--no-browser-gpu", "--json", "-o", str(out)]

    try:
        done = run(cli_args, comp, timeout=STILL_S)
    except subprocess.TimeoutExpired:
        raise Failed(
            f"{ENGINE} snapshot took longer than {STILL_S} s",
            "Narrow `inspect.at_s`/`inspect.frames` and call again.",
        ) from None
    except OSError as e:
        raise Failed(f"{ENGINE} did not start: {e}", f"Run `{INSTALL}` once with the network open.") from None

    pngs = sorted(out.glob("*.png")) if out.is_dir() else []
    if done.returncode != 0 or not pngs:
        raise Failed(
            f"{ENGINE} snapshot failed ({len(pngs)} PNG(s)): {report(done)}",
            f"Verify `{INSTALL}` and check `inspect` parameters; retry.",
        )
    return {"engine": ENGINE, "version": _version(done.stdout), "files": pngs, "out_dir": out}


def _version(printed: str) -> str:
    """The version that the engine itself reports with its answer, or the fixed one when it reports none."""
    found = re.search(r'"_meta"\s*:\s*\{[^{}]*?"version"\s*:\s*"([^"]+)"', printed)
    return found.group(1) if found else VERSION


_DEFAULT_STILLS = stills


def can_draw_stills() -> bool:
    """True when `stills` was replaced by a caller or when a real `npx` binary is present on disk."""
    if stills is not _DEFAULT_STILLS:
        return True
    npx = node()
    return bool(npx and Path(npx).is_file())
