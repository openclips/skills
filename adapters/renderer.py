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

import argparse
import contextlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ENGINE = "hyperframes"
VERSION = "0.9.75"   # pinned renderer version verified against the bundled kit
COMMAND = ["npx", "--no-install", f"{ENGINE}@{VERSION}"]
BROWSER = f"npx --yes {ENGINE}@{VERSION} browser ensure"   # what fetches the browser that draws
INSTALL = f"npx --yes {ENGINE}@{VERSION} --version"   # what puts the engine on a machine, once, with the network open
DEFAULT_EXTRACT_CACHE_MAX_MB = "512"
_EXTRACT_CACHE_DISABLED = frozenset({"off", "none", "false", "0"})
_HISTORY_ID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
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
        "HYPERFRAMES_BROWSER_PATH", "HYPERFRAMES_CACHE_DIR", "HYPERFRAMES_RENDER_LOCK_DIR",
        "HYPERFRAMES_EXTRACT_CACHE_DIR", "HYPERFRAMES_EXTRACT_CACHE_MAX_MB", "HYPERFRAMES_HISTORY_ROOT",
        "HYPERFRAMES_FFMPEG_PATH", "HYPERFRAMES_FFPROBE_PATH", "HYPERFRAMES_RENDER_DETACHED",
        "OPENCLIPS_HYPERFRAMES_BIN", "OPENCLIPS_BIN_DIR")
KEEP_STARTS = ("LC_", "XDG_", "PRODUCER_")
READY_S = 15    # the longest the engine may take to say its version: one call answers within 30 seconds
STILL_S = 150   # the longest one still may take
CHECK_S = (30, 120)   # the longest a page's words are read, for a short film and for a long one; what was found by then is told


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


def player_script() -> Path:
    """The engine's own script that plays a page in a browser, from the engine on this machine: whatever a scene
    does when it is drawn, it does under this script too. Nothing of it is copied into this repository."""
    for folder in _packages():
        script = folder / "dist" / "hyperframe.runtime.iife.js"
        if script.is_file():
            return script
    raise Failed(f"{ENGINE}@{VERSION} is not on this machine, and its player is part of it", f"Run `{INSTALL}` once with the network open.")


def _packages():
    """The folders in which the pinned engine can lie. On a Mac and on Linux what starts it is a link into its folder.
    On Windows npm writes a small start file instead, and the folder is known only by its place beside it."""
    found = local_bin()
    yield from found.resolve().parents if found else ()
    homes = [Path(__file__).resolve().parent.parent]
    if started := shutil.which(ENGINE):
        homes.append(Path(started).parent)
    caches = [os.environ.get("npm_config_cache"), os.environ.get("NPM_CONFIG_CACHE")]
    caches += [f"{os.environ['LOCALAPPDATA']}/npm-cache"] if os.environ.get("LOCALAPPDATA") else []
    for cache in filter(None, caches):
        homes += sorted((Path(cache).expanduser() / "_npx").glob("*"))
    for home in homes:
        folder = home / "node_modules" / ENGINE
        try:
            if json.loads((folder / "package.json").read_text(encoding="utf-8")).get("version") == VERSION:
                yield folder
        except (OSError, ValueError, AttributeError):
            continue


def _is_private_dir_chain(candidate: Path, *, check_leaf: bool = True) -> bool:
    """Verify `candidate` and its existing ancestors satisfy HyperFrames' private-cache security check.

    HyperFrames refuses to install or execute Chrome from any directory owned by another non-root
    user, or group/world-writable unless it is a sticky ancestor (such as `/tmp`) strictly above
    the cache root. Checking before choosing a shared cache guarantees HyperFrames never aborts
    with `CacheFolderNotPrivate` on hosts with a group-writable `~/.cache`.
    """
    if not hasattr(os, "getuid"):
        return True
    uid = os.getuid()
    resolved_cand = candidate.expanduser()
    try:
        roots = [resolved_cand.absolute(), resolved_cand.resolve()]
    except OSError:
        roots = [resolved_cand.absolute()]

    for root in roots:
        chain = [root, *root.parents] if check_leaf else list(root.parents)
        for idx, cur in enumerate(chain):
            inside_root = check_leaf and idx == 0
            try:
                st = os.lstat(cur)
            except OSError:
                continue
            if st.st_uid not in (uid, 0):
                return False
            if stat.S_ISLNK(st.st_mode):
                continue
            if (st.st_mode & 0o022) != 0:
                is_sticky_dir = stat.S_ISDIR(st.st_mode) and bool(st.st_mode & stat.S_ISVTX)
                if inside_root or not is_sticky_dir:
                    return False
    return True


def _writable_dir(candidate: Path, *, private: bool = False) -> Path | None:
    """Create `candidate` (restricting new directories to `0o700` when `private=True`) if writable."""
    try:
        target = candidate.expanduser()
        if private and not _is_private_dir_chain(target, check_leaf=False):
            return None
        if private and hasattr(os, "getuid"):
            missing: list[Path] = []
            cur = target
            while not cur.exists() and cur != cur.parent:
                missing.append(cur)
                cur = cur.parent
            for folder in reversed(missing):
                folder.mkdir(mode=0o700, exist_ok=True)
                try:
                    st = os.lstat(folder)
                    if st.st_uid == os.getuid() and (st.st_mode & 0o022) != 0:
                        os.chmod(folder, st.st_mode & ~0o022)
                except OSError:
                    pass
            target.mkdir(mode=0o700, exist_ok=True)
            st_leaf = os.lstat(target)
            if st_leaf.st_uid == os.getuid() and (st_leaf.st_mode & 0o022) != 0:
                os.chmod(target, st_leaf.st_mode & ~0o022)
            if not _is_private_dir_chain(target, check_leaf=True):
                return None
        else:
            target.mkdir(parents=True, exist_ok=True)
        if os.access(target, os.W_OK):
            return target
    except OSError:
        pass
    return None


def _shared_cache_candidates(env_map: dict[str, str] | None = None) -> list[Path]:
    """Ordered user-shared HyperFrames cache locations so Chrome is downloaded ONCE across all runs."""
    src = env_map if env_map is not None else os.environ
    candidates: list[Path] = []
    xdg_cache = str(src.get("XDG_CACHE_HOME") or "").strip()
    home = str(src.get("HOME") or "").strip()
    xdg_data = str(src.get("XDG_DATA_HOME") or "").strip()

    # 1. Canonical HyperFrames user cache (~/.cache/hyperframes or $XDG_CACHE_HOME/hyperframes):
    #    reuses any Chrome binary already downloaded by standalone HyperFrames or `install.sh`.
    if xdg_cache:
        candidates.append(Path(xdg_cache).expanduser() / ENGINE)
    elif home:
        candidates.append(Path(home).expanduser() / ".cache" / ENGINE)

    # 2. Private OpenClips shared data cache (handles Linux hosts where ~/.cache is group-writable).
    if xdg_data:
        candidates.append(Path(xdg_data).expanduser() / "openclips" / "hyperframes-cache")
    elif home:
        candidates.append(Path(home).expanduser() / ".local" / "share" / "openclips" / "hyperframes-cache")

    # 3. Shared user-scoped temp cache (works in read-only-$HOME sandboxes while still shared across runs).
    uid_tag = str(os.getuid()) if hasattr(os, "getuid") else "user"
    candidates.append(Path(tempfile.gettempdir()) / f"openclips-hyperframes-cache-{uid_tag}")

    seen: set[Path] = set()
    unique: list[Path] = []
    for cand in candidates:
        if cand not in seen:
            seen.add(cand)
            unique.append(cand)
    return unique


def shared_cache_dir(env_map: dict[str, str] | None = None, *, create: bool = True) -> Path | None:
    """Resolve the single persistent shared HyperFrames cache directory for this user."""
    src = env_map if env_map is not None else os.environ
    explicit = str(src.get("HYPERFRAMES_CACHE_DIR") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        return (_writable_dir(path, private=True) or path) if create else path
    for cand in _shared_cache_candidates(src):
        if create:
            chosen = _writable_dir(cand, private=True)
            if chosen is not None:
                return chosen
        elif _is_private_dir_chain(cand, check_leaf=cand.exists()):
            return cand
    return None


def _nvm_node() -> Path | None:
    """The folder of the newest Node.js that nvm keeps in the home folder."""
    home = Path(os.environ.get("NVM_DIR") or Path(os.path.expanduser("~")) / ".nvm") / "versions" / "node"
    try:
        kept = [one / "bin" for one in home.iterdir() if (one / "bin" / "node").exists()]
    except OSError:
        return None
    return max(kept, key=lambda one: [int(n) for n in re.findall(r"\d+", one.parent.name)], default=None)


def environment(*, work_dir: Path | None = None) -> dict:
    """The environment of the engine's process, using ONE shared private cache across all runs.

    Falls back to `work_dir/.hyperframes-cache` ONLY when every shared cache location is unwritable
    (e.g. a strictly isolated sandbox with read-only `$HOME` and `$TMPDIR`), preventing per-run
    duplication of `chrome-headless-shell` (~205 MB) and extracted video frames.
    """
    kept = {name: value for name, value in os.environ.items() if name in KEEP or name.startswith(KEEP_STARTS)}
    env_map = {**kept, **SWITCHES}
    if not str(env_map.get("HYPERFRAMES_CACHE_DIR") or "").strip():
        chosen = shared_cache_dir(env_map, create=True)
        if chosen is None and work_dir is not None:
            chosen = _writable_dir(Path(work_dir) / ".hyperframes-cache", private=True)
        if chosen is None:
            fallback = (
                (Path(work_dir) / ".hyperframes-cache")
                if work_dir is not None
                else (Path(tempfile.gettempdir()) / "openclips-hyperframes-cache")
            )
            chosen = _writable_dir(fallback) or fallback
        env_map["HYPERFRAMES_CACHE_DIR"] = str(chosen)

    cache_root = Path(env_map["HYPERFRAMES_CACHE_DIR"])
    if not str(env_map.get("HYPERFRAMES_RENDER_LOCK_DIR") or "").strip():
        lock_cand = cache_root / "locks"
        chosen_lock = _writable_dir(lock_cand, private=True) or _writable_dir(
            Path(tempfile.gettempdir()) / "openclips-hyperframes-locks", private=True
        )
        env_map["HYPERFRAMES_RENDER_LOCK_DIR"] = str(chosen_lock or lock_cand)

    raw_extract = str(env_map.get("HYPERFRAMES_EXTRACT_CACHE_DIR") or "").strip()
    if not raw_extract:
        extract_cand = cache_root / "extract"
        chosen_extract = _writable_dir(extract_cand, private=True) or _writable_dir(
            Path(tempfile.gettempdir()) / "openclips-hyperframes-extract", private=True
        )
        env_map["HYPERFRAMES_EXTRACT_CACHE_DIR"] = str(chosen_extract or extract_cand)
    elif raw_extract.lower() not in _EXTRACT_CACHE_DISABLED:
        _writable_dir(Path(raw_extract), private=True)

    if not str(env_map.get("HYPERFRAMES_EXTRACT_CACHE_MAX_MB") or "").strip():
        env_map["HYPERFRAMES_EXTRACT_CACHE_MAX_MB"] = DEFAULT_EXTRACT_CACHE_MAX_MB

    # Surface OpenClips-managed local ffmpeg/ffprobe binaries so HyperFrames works without Homebrew/apt.
    from adapters.audio import local_media_bin_dir, resolve_media_binary

    managed_bin = local_media_bin_dir()
    try:
        there = managed_bin.is_dir()
    except OSError:   # a sandbox that hides the home folder
        there = False
    if there:
        cur_path = str(env_map.get("PATH") or "")
        parts = cur_path.split(os.pathsep) if cur_path else []
        if str(managed_bin) not in parts:
            env_map["PATH"] = f"{managed_bin}{os.pathsep}{cur_path}" if cur_path else str(managed_bin)
    # Node.js of a version manager is on the PATH of a shell and not on that of an app: the installer looks there too
    if shutil.which("node", path=env_map.get("PATH")) is None and (own := _nvm_node()):
        env_map["PATH"] = f"{env_map['PATH']}{os.pathsep}{own}" if env_map.get("PATH") else str(own)
    if not str(env_map.get("HYPERFRAMES_FFMPEG_PATH") or "").strip():
        resolved_ff = resolve_media_binary("ffmpeg")
        if resolved_ff:
            env_map["HYPERFRAMES_FFMPEG_PATH"] = resolved_ff
    if not str(env_map.get("HYPERFRAMES_FFPROBE_PATH") or "").strip():
        resolved_fp = resolve_media_binary("ffprobe")
        if resolved_fp:
            env_map["HYPERFRAMES_FFPROBE_PATH"] = resolved_fp
    return env_map


def _dir_size_bytes(path: Path) -> int:
    total = 0
    try:
        for root, _, filenames in os.walk(path):
            for name in filenames:
                fp = Path(root) / name
                try:
                    if not fp.is_symlink():
                        total += fp.stat().st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def cleanup_project_history(comp_dir: Path, *, cache_dir: Path | None = None) -> int:
    """Remove the ephemeral HyperFrames project-history blob entry recorded for `comp_dir`.

    HyperFrames snapshots every rendered project folder into `$HYPERFRAMES_CACHE_DIR/history/<uuid>/blobs`
    and retains gone folders for 14 days. Ephemeral OpenClips `comp/` folders never use HyperFrames undo
    history, so pruning their history entry immediately prevents gigabytes of duplicate media/font blobs.
    Returns bytes freed.
    """
    id_file = Path(comp_dir) / ".hyperframes" / "history-id"
    try:
        hist_id = id_file.read_text(encoding="utf-8").strip()
    except OSError:
        return 0
    if not _HISTORY_ID_RE.fullmatch(hist_id):
        return 0
    root = cache_dir if cache_dir is not None else shared_cache_dir(create=False)
    if root is None:
        return 0
    history_root = Path(root) / "history"
    target = history_root / hist_id
    try:
        if not target.is_dir() or target.is_symlink():
            return 0
        if target.resolve().parent != history_root.resolve():
            return 0
    except OSError:
        return 0
    freed = _dir_size_bytes(target)
    shutil.rmtree(target, ignore_errors=True)
    return freed


def cleanup_legacy_caches(
    workspace_root: Path | None = None,
    *,
    cache_dir: Path | None = None,
    dry_run: bool = False,
    min_age_s: float = 600.0,
) -> dict:
    """Safely reclaim legacy per-run `.hyperframes-cache` directories and orphaned HyperFrames history blobs.

    - Only removes `.hyperframes-cache` directories located under `runs/*/edit/` inside `workspace_root`
      (never touches user assets, `raw/`, `out/`, or plans) and skips directories modified within `min_age_s`.
    - Only removes entries in `<shared_cache>/history/<uuid>` whose recorded `project.json` `dir` no longer
      exists on disk, leaving every active standalone HyperFrames project untouched.
    """
    now = time.time()
    legacy_dirs: list[dict] = []
    orphan_histories: list[dict] = []

    if workspace_root is not None:
        ws_path = Path(workspace_root).expanduser()
        if ws_path.is_dir():
            for root_str, dirnames, _ in os.walk(ws_path):
                if ".hyperframes-cache" not in dirnames:
                    continue
                dirnames.remove(".hyperframes-cache")
                cand = Path(root_str) / ".hyperframes-cache"
                if cand.is_symlink():
                    continue
                try:
                    rel_parts = cand.relative_to(ws_path).parts
                except ValueError:
                    continue
                # Confine strictly to `runs/<run_id>/edit/.../.hyperframes-cache`
                if not any(
                    rel_parts[i] == "runs" and i + 2 < len(rel_parts) and rel_parts[i + 2] == "edit"
                    for i in range(len(rel_parts))
                ):
                    continue
                try:
                    mtime = cand.stat().st_mtime
                except OSError:
                    continue
                if min_age_s > 0.0 and (now - mtime) < min_age_s:
                    continue
                size_b = _dir_size_bytes(cand)
                if not dry_run:
                    shutil.rmtree(cand, ignore_errors=True)
                legacy_dirs.append({"path": str(cand), "bytes": size_b})

    root = cache_dir if cache_dir is not None else shared_cache_dir(create=False)
    if root is not None:
        history_root = Path(root) / "history"
        if history_root.is_dir() and not history_root.is_symlink():
            try:
                entries = sorted(history_root.iterdir())
            except OSError:
                entries = []
            for entry in entries:
                if not entry.is_dir() or entry.is_symlink() or not _HISTORY_ID_RE.fullmatch(entry.name):
                    continue
                proj_file = entry / "project.json"
                if not proj_file.is_file():
                    continue
                try:
                    mtime = proj_file.stat().st_mtime
                    if min_age_s > 0.0 and (now - mtime) < min_age_s:
                        continue
                    doc = json.loads(proj_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                proj_dir = doc.get("dir") if isinstance(doc, dict) else None
                if not isinstance(proj_dir, str) or not proj_dir.strip():
                    continue
                if Path(proj_dir).exists():
                    continue
                size_b = _dir_size_bytes(entry)
                if not dry_run:
                    shutil.rmtree(entry, ignore_errors=True)
                orphan_histories.append({"path": str(entry), "project_dir": proj_dir, "bytes": size_b})

    bytes_freed = sum(item["bytes"] for item in legacy_dirs) + sum(item["bytes"] for item in orphan_histories)
    return {
        "dry_run": bool(dry_run),
        "cache_dir": str(root) if root is not None else "",
        "legacy_run_caches": legacy_dirs,
        "orphaned_histories": orphan_histories,
        "removed_dirs": len(legacy_dirs) + len(orphan_histories),
        "bytes_freed": bytes_freed,
    }


def run(args: list[str], cwd: Path, timeout: float = STILL_S) -> subprocess.CompletedProcess:
    """Start the engine once. Every test replaces this."""
    return subprocess.run([*command(), *args], cwd=cwd, env=environment(work_dir=cwd), capture_output=True, text=True, timeout=timeout)


_DRAWS_IN_3D = re.compile(r"""\bthree(?:\.module|\.core)?(?:\.min)?\.js\b|\bWebGLRenderer\b|["'`](?:experimental-)?webgl2?["'`]""")


def graphics(comp_dir: Path) -> list[str]:
    """Which part of the computer draws the page of a film. On a Mac a scene in 3D goes to its graphics chip, which draws
    it several times as fast, when the engine finds that the browser may use it. The stills and the film ask here, so
    that a still shows what the film will hold: a chip can show a faint line that the processor hides. Every other page
    takes as long either way, and stays with the processor, whose picture is the same on each computer."""
    if sys.platform == "darwin":
        for page in sorted(Path(comp_dir).rglob("*.html")):
            with contextlib.suppress(OSError):
                if _DRAWS_IN_3D.search(page.read_text(encoding="utf-8", errors="ignore")):
                    return []
    return ["--no-browser-gpu"]


# What the engine calls the faults of words that a film may hold, and what they are here. Its other findings are
# left out on purpose: `text_occluded` named 43 of the 192 films of the bench, whose scenes stack their layers,
# `clipped_text` named buttons whose words can all be read, and it calls each film silent, since the sound is laid
# under the picture afterwards.
WORD_FAULTS = {"text_box_overflow": "cut", "content_overlap": "overlap", "contrast_aa_failure": "faint"}
# What it answers with when it stopped before it had read the whole film. The answer has the shape of a clean one.
CHECK_STOPPED = ("check_budget_reached", "check_deadline", "check_runtime_failure", "media_copies_unfinished")


def check_words(comp_dir: Path, film_s: float) -> dict:
    """The words of a film's page that a viewer cannot read, as the engine finds them in its own browser:
    `{"faults": [{"kind", "words", "at_s", "held_s", "seen", "ratio"?}]}`, with `unread` and the reason beside them
    when the page was not read to its end. It never raises: a film is not held up because its page could not be read.
    Cut words are looked for once a second. The contrast is read at five moments, however long the film is. Words
    that a scene draws on a canvas are not seen."""
    samples = max(9, min(CHECK_S[1], round(film_s)))
    budget = max(CHECK_S[0], min(CHECK_S[1], round(film_s)))
    try:
        done = run(["check", ".", "--json", "--no-craft", "--no-browser-gpu", "--no-cache", "--safe-zone", "off",
                    "--samples", str(samples), "--budget", f"{budget}s"], cwd=comp_dir, timeout=budget * 2)
        said = json.loads(done.stdout)
        stopped = "the browser did not start" if said.get("browserSkipped") else next(
            (str(f.get("message") or f["code"])[:160] for f in said["runtime"]["findings"] if f.get("code") in CHECK_STOPPED), None)
        found = [f for part in ("layout", "contrast") for f in said[part]["findings"]]
        faults = []
        for f in found:
            kind = WORD_FAULTS.get(f.get("code"))
            if kind is None or f.get("severity") != "error":
                continue
            times = [float(t) for t in f.get("times") or [f.get("time") or 0.0]]
            seen = int(f.get("occurrences") or len(times))
            held = float(f["heldMs"]) / 1000 if f.get("heldMs") else times[-1] - times[0] if kind == "faint" else (seen - 1) * film_s / samples
            faults.append({"kind": kind, "words": " ".join(str(f.get("text") or "").split())[:80], "at_s": round(float(f.get("time") or times[0]), 2),
                           "held_s": round(held, 2), "seen": seen,
                           **({"ratio": float(f["ratio"])} if f.get("ratio") else {})})
        return {"faults": faults, **({"unread": stopped} if stopped else {})}
    except Exception as e:   # an engine that ended early, an answer in another shape, a timeout
        return {"faults": [], "unread": f"{type(e).__name__}: {str(e)[:160]}"}


def report(done: subprocess.CompletedProcess) -> str:
    """What the engine printed, for a message: each error line (✗) with its fix and then the count,
    so that the errors never fall behind its warnings; the last 600 characters when it printed none."""
    said = (done.stdout + done.stderr).strip()
    lines = [ln.strip() for ln in said.splitlines()]
    errors = [ln for before, ln in zip(["", *lines], lines) if "✗" in ln or ("✗" in before and ln.startswith("Fix:"))]
    stopped = list(dict.fromkeys(found[0] for ln in lines if (found := re.search(r"net::ERR_\w+", ln))))   # the browser could not open the page, and the lint knows nothing of it
    return " ".join(errors + stopped + [ln for ln in lines if "error(s)" in ln][-1:]) if errors or stopped else said[-600:]


_NO_BROWSER = re.compile(r"browser ensure|Chrome (?:binary )?not found|No verified browser")


def fix(*done, then: str = "") -> str:
    """What to do after the engine stopped: its browser is missing, or else the engine itself is looked at."""
    said = " ".join(f"{one.stdout or ''} {one.stderr or ''}" for one in done)
    if _NO_BROWSER.search(said):
        return f"The browser that draws the film is missing. Run `{BROWSER}` once with the network open, then make the same call again."
    return f"Run `{INSTALL}` once with the network open, then call again.{f' {then}' if then else ''}"


def node() -> str | None:
    """An installed HyperFrames binary needs Node.js but does not require npx. `npx` alone is a script that Node.js runs."""
    path = environment().get("PATH")
    runs = shutil.which("node", path=path)
    return runs and (shutil.which("npx", path=path) or (runs if local_bin() else None))


def ready() -> dict:
    """Whether this machine can draw: the engine, at its fixed version, is on it. The answer
    names the engine and the version, and when it cannot draw, why and the fix."""
    base = {"engine": ENGINE, "version": VERSION}
    if node() is None:
        return {**base, "ok": False, "why": "Node.js (`node` and `npx`) was not found on PATH: the engine runs on it",
                "fix": f"Install Node.js 22 or newer (or add it to PATH), then run `{INSTALL}` once with the network open."}
    with tempfile.TemporaryDirectory() as scratch:   # an empty folder: the engine reads the folder it runs in
        with ThreadPoolExecutor(1) as beside:
            browser = beside.submit(run, ["browser", "path"], Path(scratch), timeout=READY_S)   # at the same time, so that the question takes no longer
            try:
                done = run(["--version"], Path(scratch), timeout=READY_S)
            except (OSError, subprocess.TimeoutExpired) as e:
                return {**base, "ok": False, "why": f"the engine did not start: {e}", "fix": f"Run `{INSTALL}` once with the network open."}
        try:
            found = browser.result()
        except Exception:   # whatever stopped the question, the render itself will tell about its browser
            found = None
    if done.returncode != 0 or VERSION not in done.stdout:
        return {**base, "ok": False, "why": f"{ENGINE} {VERSION} is not on this machine",
                "fix": f"Run `{INSTALL}` once with the network open: it puts the engine on this machine. Nothing of a "
                       "user's is sent."}
    if found is not None and _NO_BROWSER.search(f"{found.stdout or ''} {found.stderr or ''}"):
        return {**base, "ok": False, "why": "the browser that draws the film is missing", "fix": fix(found)}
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
    finally:
        cleanup_project_history(comp)
    files = sorted(out.glob("frame-*.png")) if out.is_dir() else []
    if done.returncode != 0 or len(files) != len(at):
        raise Failed(f"{ENGINE} drew {len(files)} of {len(at)} stills: {report(done)}",
                     fix(done, then="When it fails again, report this fault."))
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
    cli_args += ["--no-end", "--describe", "false", *graphics(comp), "--json", "-o", str(out)]

    try:
        done = run(cli_args, comp, timeout=STILL_S)
    except subprocess.TimeoutExpired:
        raise Failed(
            f"{ENGINE} snapshot took longer than {STILL_S} s",
            "Narrow `inspect.at_s`/`inspect.frames` and call again.",
        ) from None
    except OSError as e:
        raise Failed(f"{ENGINE} did not start: {e}", f"Run `{INSTALL}` once with the network open.") from None
    finally:
        cleanup_project_history(comp)

    pngs = sorted(out.glob("*.png")) if out.is_dir() else []
    if done.returncode != 0 or not pngs:
        raise Failed(
            f"{ENGINE} snapshot failed ({len(pngs)} PNG(s)): {report(done)}",
            fix(done, then="Look at the values in `inspect` too."),
        )
    return {"engine": ENGINE, "version": _version(done.stdout), "files": pngs, "out_dir": out}


def _version(printed: str) -> str:
    """The version that the engine itself reports with its answer, or the fixed one when it reports none."""
    found = re.search(r'"_meta"\s*:\s*\{[^{}]*?"version"\s*:\s*"([^"]+)"', printed)
    return found.group(1) if found else VERSION


_DEFAULT_STILLS = stills


def can_draw_stills() -> bool:
    """True with a caller-supplied renderer, a real npx binary or a pinned local executable."""
    if stills is not _DEFAULT_STILLS:
        return True
    npx = node()
    return bool(npx and Path(npx).is_file())


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="OpenClips HyperFrames renderer cache utility.")
    parser.add_argument("--clean-cache", action="store_true", help="Remove legacy per-run .hyperframes-cache dirs and orphaned project histories.")
    parser.add_argument("--workspace", default="", help="Workspace root to sweep for legacy per-run .hyperframes-cache directories.")
    parser.add_argument("--dry-run", action="store_true", help="Report reclaimable cache bytes without deleting anything.")
    parser.add_argument("--min-age-s", type=float, default=600.0, help="Skip cache entries modified within this many seconds (default: 600).")
    parser.add_argument("--quiet", action="store_true", help="Suppress stdout summary.")
    args = parser.parse_args(argv)
    if not args.clean_cache:
        parser.print_help()
        return 0
    ws_arg = args.workspace.strip() or str(os.environ.get("OPENCLIPS_WORKSPACE") or "").strip()
    ws_path = Path(ws_arg).expanduser() if ws_arg else None
    res = cleanup_legacy_caches(ws_path, dry_run=args.dry_run, min_age_s=max(0.0, float(args.min_age_s)))
    if not args.quiet:
        mb = res["bytes_freed"] / (1024 * 1024)
        verb = "Would reclaim" if args.dry_run else "Reclaimed"
        print(
            f"[openclips] {verb} {mb:.1f} MB "
            f"({len(res['legacy_run_caches'])} per-run cache(s), {len(res['orphaned_histories'])} orphaned history entry(s))."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
