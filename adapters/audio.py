"""Audio DSP, native video clip audio extraction, tight-cut speech detection, and EBU R128 mixdown adapter.

Pure adapter: zero imports from `core/`. All FFmpeg and FFprobe subprocess calls pass through
`_run_ffmpeg` and `_run_ffprobe` so unit tests can mock external binaries deterministically while
pure DSP math runs on real NumPy arrays.

Capabilities:
- 48 kHz stereo float64 PCM processing
- Two-pass EBU R128 loudness normalization (default -14.0 LUFS, -2.0 dBTP)
- Native video clip audio extraction with FFprobe stream probing, J/L-cut windows (`audio_pre_s`,
  `audio_post_s`), high-pass filtering, per-visual gain/mute, and raised-cosine crossfades
- Deterministic three-tier mix priority (Voice > Native Foley/SFX > Music Bed)
- Shared room reverb with 12 ms dry pre-delay for unified SFX
- Beat-drop detection aligned to hook end (`hook_end_s - music_drop_s`)
- Audio-energy speech-edge cut points, pause trimming to natural breath, retake phrase removal
  (a line broken off or said again within 45 s, keeping the last take), and
  whole-video-frame boundary snapping (`1 / fps`).
"""
from __future__ import annotations

import difflib
import gzip
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
import wave
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

import numpy as np

from adapters import footage

SR = 48000
DEFAULT_TARGET_LUFS = -14.0
DEFAULT_DUCK_DB = -16.0
DEFAULT_TRUE_PEAK_DB = -2.0   # head-room for the AAC encode of the film, which adds about 1 dB
DEFAULT_NATIVE_GAIN_DB = 0.0
DEFAULT_NATIVE_CROSSFADE_S = 0.04
DEFAULT_NATIVE_DUCK_DB = -10.0
DEFAULT_NATIVE_HIGHPASS_HZ = 80.0
DEFAULT_AUTOMATION_ATTACK_S = 0.05
DEFAULT_AUTOMATION_RELEASE_S = 0.05

# Tight-cut & explainer-mix constants
HOP_S = 0.01            # 10 ms energy analysis window
LOUD_UNDER = 14.0       # speech threshold below median word level (dB)
FLOOR_OVER = 8.0        # speech threshold above median room floor (dB)
VOICE_OVER = 22.0       # how far (dB) under its loudest sounds a voice still speaks
REACH_S = 0.3           # max search radius from ASR word timestamp for real speech edge
QUIET_S = 0.05          # consecutive quiet duration marking edge of speech
PHRASE_GAP_S = 0.45     # pause separating phrases for retake detection
RETAKE_SLIP = 8         # one word in this many may be heard another way in two takes of a line
STUMBLE_WORDS = 4       # the longest phrase between two takes that counts as a stumble ("sorry, once more")
RESTART_WORDS = (5, 45) # how many words are said again without a pause when that is a new take
REPEAT_WORDS = 5        # a finished line this long, said again at once, is a new take, and a shorter one is said for effect
LONG_LINE = 8           # nobody says a line this long twice for effect
FILLERS = frozenset({"uh", "uhm", "um", "umm", "er", "erm", "eh", "ah", "hm", "hmm", "mm"})
ONCE_MORE = frozenset({   # what people say to the camera before they start a line over, folded as `_fold_word` does
    "sorry", "again", "oops", "wait", "pardon", "izvini", "izvinite", "izvinjavam", "oprostite", "ponovo", "opet", "jednom", "ispocetka",
    "cekaj", "nochmal", "entschuldigung", "perdon", "perdona", "desculpa", "desculpe", "scusa", "scusate", "encore", "recommence"})
SAY_S = 0.065           # how long one letter of a word takes to say, at most
UNREAD_UNDER = 10.0     # how far under the words (dB) sound still counts as speech without words
ASIDE_S = 2.0           # the longest sound without words that a left-out take takes along
UNREAD_S = 0.8          # sound as loud as speech, for this long, that the transcript has no words for
_SENTENCE_END = re.compile(r"(?<!\.)[.!?][\"\u201d\u2019')]*$")   # three dots or a dash are a line that was broken off
RETAKE_REACH = (8, 45.0)  # max (phrases, seconds) lookahead for retakes
FADE_S = 0.008          # crossfade length at audio joins (seconds)
LAST_TAIL_S = 0.25      # natural decay tail kept after the final spoken word

VOICE_LUFS = -16.0
NATIVE_LUFS = -20.0
BED_LUFS = -22.0
DEFAULT_MASTER_LRA = 11.0
DEFAULT_VOICELESS_LRA = 15.0   # wider LRA target for voice-less ambient/editorial films
LIMITED_DB = 6.0               # the most that the limiter takes off a peak of such a film
BED_FX_DUCK_DB = -4.0
BED_NATIVE_DUCK_DB = -3.0
FX_DUCK_DB = -5.0
FX_ROOM_DB = -16.0


class NoAudioStemsError(ValueError):
    """Raised when `build_mixdown` has no extractable audio stems to master."""

# Transparent studio voice cleanup: removes sub-65 Hz rumble, trims low-mid mud, adds gentle
# presence, and tames sibilance WITHOUT an aggressive noise gate (`agate` chops natural breath
# intakes and soft word endings) or heavy compression (which squashes LRA to ~1 LU and makes TTS
# sound metallic/robotic).
GATE = "highpass=f=65:poles=2"
VOICE_EQ = (
    "equalizer=f=220:t=q:w=1.2:g=-1.2,equalizer=f=3200:t=q:w=1.2:g=0.8,"
    "deesser=i=0.35"
)
BED_EQ = (
    "highpass=f=30:poles=2,equalizer=f=70:t=q:w=1.0:g=-4,"
    "equalizer=f=300:t=q:w=1.2:g=-2,equalizer=f=3000:t=q:w=1.0:g=-3"
)

# Multi-script word folding (Latin diacritics + Serbian Cyrillic -> Latin) for retake comparison.
_FOLD_MAP = {
    "đ": "dj", "ß": "ss", "ø": "o", "ł": "l",
    "ђ": "dj", "љ": "lj", "њ": "nj", "џ": "dz",
    **dict(zip("абвгдежзијклмнопрстћуфхцчш", "abvgdezzijklmnoprstcufhccs")),
}


FFMPEG_STATIC_RELEASE = "b6.1.1"
FFMPEG_STATIC_BASE_URL = f"https://github.com/eugeneware/ffmpeg-static/releases/download/{FFMPEG_STATIC_RELEASE}"
_FFMPEG_STATIC_SHA256: dict[str, str] = {
    "ffmpeg-darwin-arm64.gz": "8923876afa8db5585022d7860ec7e589af192f441c56793971276d450ed3bbfa",
    "ffprobe-darwin-arm64.gz": "d986a8ec7b030899fe66a8a288ed809a3543338705a3ce178cfb85869c5d80be",
    "ffmpeg-darwin-x64.gz": "929b375c1182d956c51f7ac25e0b2b0411fb01f6f407aa15c9758efeb4242106",
    "ffprobe-darwin-x64.gz": "d4da574d6e2e197bd259b47d69cf262df9e312af24ad960444f6d806d3d4c186",
    "ffmpeg-linux-arm64.gz": "754a678672298bc68156adff58aa7385a592c2b30b1d0ae8750c45c915c4bac0",
    "ffprobe-linux-arm64.gz": "2ab6aba60ee84412dff9188720703376cb4e7aaf7e0b5e43aa8249f2acae5bf8",
    "ffmpeg-linux-x64.gz": "bfe8a8fc511530457b528c48d77b5737527b504a3797a9bc4866aeca69c2dffa",
    "ffprobe-linux-x64.gz": "25d9b6ccb05e3d9de9e04e31e2506d8dd7f9f0418981965ac6df12e8d3afd067",
    "ffmpeg-win32-x64.gz": "8883a3dffbd0a16cf4ef95206ea05283f78908dbfb118f73c83f4951dcc06d77",
    "ffprobe-win32-x64.gz": "f309e6223ad89d2fe54bccd420a7709b66fd27540674e92309578ed491a43c8d",
}


def local_media_bin_dir() -> Path:
    """Persistent user-local directory for OpenClips-managed static `ffmpeg`/`ffprobe` binaries."""
    override = str(os.environ.get("OPENCLIPS_BIN_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    xdg = str(os.environ.get("XDG_DATA_HOME") or "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return base / "openclips" / "bin"


def _binary_filename(name: str) -> str:
    return f"{name}.exe" if os.name == "nt" else name


def _is_executable_file(path: Path) -> bool:
    if not path.is_file():
        return False
    if os.name == "nt":
        return True
    return os.access(path, os.X_OK)


def resolve_media_binary(name: str) -> str | None:
    """Locate `ffmpeg` or `ffprobe` on PATH or inside OpenClips' managed local bin directory."""
    found = shutil.which(name)
    if found:
        return found
    candidate = local_media_bin_dir() / _binary_filename(name)
    if _is_executable_file(candidate):
        return str(candidate)
    return None


def resolve_yt_dlp() -> str | None:
    """Locate `yt-dlp` on PATH, beside the active Python runtime, or in OpenClips' managed bin dir."""
    found = shutil.which("yt-dlp")
    if found:
        return found
    filename = _binary_filename("yt-dlp")
    # Keep symlinked venv paths intact (`Path(sys.executable).parent`) so venv/bin/yt-dlp is found.
    for directory in (Path(sys.executable).parent, Path(sys.executable).resolve().parent, local_media_bin_dir()):
        candidate = directory / filename
        if _is_executable_file(candidate):
            return str(candidate)
    return None


def _command_binary(name: str) -> str:
    """Return `name` when on PATH (or unavailable), else the managed local binary path."""
    if shutil.which(name):
        return name
    candidate = local_media_bin_dir() / _binary_filename(name)
    if _is_executable_file(candidate):
        return str(candidate)
    return name


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _ffmpeg_install_in_progress(bin_dir: Path | None = None) -> bool:
    target = (bin_dir or local_media_bin_dir()).parent / ".ffmpeg.lock" / "pid"
    if not target.is_file():
        return False
    try:
        pid = int(target.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return _pid_alive(pid)


def platform_static_key(*, sys_platform: str | None = None, machine: str | None = None) -> str | None:
    """Map OS + CPU architecture to the `ffmpeg-static` release asset key."""
    plat = (sys_platform or sys.platform).lower()
    arch = (machine or platform.machine()).lower()
    if plat == "darwin":
        if arch in {"arm64", "aarch64"}:
            return "darwin-arm64"
        if arch in {"x86_64", "amd64"}:
            return "darwin-x64"
        return None
    if plat.startswith("linux"):
        if arch in {"arm64", "aarch64"}:
            return "linux-arm64"
        if arch in {"x86_64", "amd64"}:
            return "linux-x64"
        return None
    if plat in {"win32", "cygwin", "msys"}:
        if arch in {"x86_64", "amd64"}:
            return "win32-x64"
        return None
    return None


def _download_and_verify_gz(url: str, expected_sha256: str, dest: Path, *, timeout: int = 120) -> None:
    """Download a gzipped static binary, verify its SHA-256 digest, and atomically install to `dest`."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    gz_fd, gz_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".gz.tmp", dir=str(dest.parent))
    bin_fd, bin_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".bin.tmp", dir=str(dest.parent))
    gz_path = Path(gz_name)
    bin_path = Path(bin_name)
    os.close(gz_fd)
    os.close(bin_fd)
    try:
        hasher = hashlib.sha256()
        req = urllib.request.Request(url, headers={"User-Agent": "OpenClips/ffmpeg-bootstrap"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, gz_path.open("wb") as out_gz:
            while True:
                chunk = resp.read(1024 * 256)
                if not chunk:
                    break
                hasher.update(chunk)
                out_gz.write(chunk)
        actual = hasher.hexdigest().lower()
        if actual != expected_sha256.lower():
            raise RuntimeError(
                f"SHA-256 mismatch for {url}: expected {expected_sha256}, got {actual}"
            )
        with gzip.open(gz_path, "rb") as src, bin_path.open("wb") as out_bin:
            shutil.copyfileobj(src, out_bin, length=1024 * 256)
        if os.name != "nt":
            os.chmod(bin_path, 0o755)
        os.replace(bin_path, dest)
    finally:
        for tmp in (gz_path, bin_path):
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass


def ensure_local_media_tools(
    bin_dir: Path | None = None,
    *,
    base_url: str = FFMPEG_STATIC_BASE_URL,
    timeout: int = 120,
    force_local: bool = False,
) -> dict[str, object]:
    """Ensure local `ffmpeg` and `ffprobe` exist, auto-installing SHA-256-verified static binaries when missing.

    Never requires Homebrew, apt, or sudo. Safe to call concurrently across processes.
    """
    target_dir = Path(bin_dir).expanduser() if bin_dir is not None else local_media_bin_dir()

    def _existing(name: str) -> str | None:
        if not force_local and bin_dir is None:
            found = resolve_media_binary(name)
            if found:
                return found
        cand = target_dir / _binary_filename(name)
        return str(cand) if _is_executable_file(cand) else None

    if _existing("ffmpeg") and _existing("ffprobe"):
        return {
            "ok": True,
            "installed": [],
            "ffmpeg": _existing("ffmpeg"),
            "ffprobe": _existing("ffprobe"),
            "bin_dir": str(target_dir),
        }

    plat_key = platform_static_key()
    if not plat_key:
        return {
            "ok": False,
            "error": f"No static ffmpeg build available for {sys.platform}/{platform.machine()}",
            "fix": "Install ffmpeg manually (`brew install ffmpeg`, `sudo apt install ffmpeg`, or `winget install Gyan.FFmpeg`).",
        }

    target_dir.mkdir(parents=True, exist_ok=True)
    lock_dir = target_dir.parent / ".ffmpeg.lock"
    pid_file = lock_dir / "pid"
    waited = 0
    while True:
        try:
            lock_dir.mkdir(exist_ok=False)
            break
        except FileExistsError:
            stale = False
            if pid_file.is_file():
                try:
                    owner_pid = int(pid_file.read_text(encoding="utf-8").strip())
                    if not _pid_alive(owner_pid):
                        stale = True
                except (OSError, ValueError):
                    stale = waited >= 5
            elif waited >= 5:
                stale = True
            if stale or waited >= 90:
                shutil.rmtree(lock_dir, ignore_errors=True)
                waited = 0
                continue
            time.sleep(1)
            waited += 1

    try:
        try:
            pid_file.write_text(str(os.getpid()), encoding="utf-8")
        except OSError:
            pass
        installed: list[str] = []
        for name in ("ffmpeg", "ffprobe"):
            if _existing(name):
                continue
            asset = f"{name}-{plat_key}.gz"
            expected = _FFMPEG_STATIC_SHA256.get(asset)
            if not expected:
                return {
                    "ok": False,
                    "error": f"Missing pinned digest for {asset}",
                    "fix": "Install ffmpeg manually via your OS package manager.",
                }
            dest = target_dir / _binary_filename(name)
            _download_and_verify_gz(f"{base_url.rstrip('/')}/{asset}", expected, dest, timeout=timeout)
            installed.append(name)
        return {
            "ok": bool(_existing("ffmpeg") and _existing("ffprobe")),
            "installed": installed,
            "ffmpeg": _existing("ffmpeg"),
            "ffprobe": _existing("ffprobe"),
            "bin_dir": str(target_dir),
            "platform": plat_key,
        }
    finally:
        shutil.rmtree(lock_dir, ignore_errors=True)


@lru_cache(maxsize=32)
def _check_version(cmd: tuple[str, ...], env: tuple[tuple[str, str], ...], _mtime: int) -> None:
    """Reuse a successful probe until the executable or its environment changes."""
    subprocess.run(
        cmd, env=dict(env), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, timeout=2, check=True,
    )


def _probe_tool(path: str | None, *args: str) -> dict:
    """Check the actual executable, without forwarding credentials or consuming MCP input."""
    if not path:
        return {"ok": False, "path": None}
    safe_env = tuple((k, os.environ[k]) for k in ("HOME", "PATH", "LANG", "TMPDIR", "SYSTEMROOT") if k in os.environ)
    try:
        _check_version((path, *args), safe_env, os.stat(path).st_mtime_ns)
        return {"ok": True, "path": path}
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "path": path, "why": "The executable failed its version check."}


def tools_status() -> dict[str, object]:
    """Read-only availability summary for local FFmpeg/FFprobe (and optional yt-dlp) binaries."""
    media = {name: _probe_tool(resolve_media_binary(name), "-version") for name in ("ffmpeg", "ffprobe")}
    ytdlp = _probe_tool(resolve_yt_dlp(), "--ignore-config", "--no-plugin-dirs", "--version")
    missing = [name for name, info in media.items() if not info["ok"]]
    broken = [name for name in missing if media[name]["path"]]
    out: dict[str, object] = {
        "ok": not missing,
        **media,
        "yt_dlp": {
            **ytdlp,
            **({} if ytdlp["ok"] else {"note": "Optional: install `yt-dlp` (`brew install yt-dlp` or `pip install yt-dlp`) to analyze remote video URLs."}),
        },
        "missing": missing,
    }
    if missing:
        if broken:
            out["fix"] = f"Reinstall FFmpeg or fix PATH. Failed version check for {', '.join(broken)}."
        elif _ffmpeg_install_in_progress():
            out["installing"] = True
            out["fix"] = (
                "OpenClips is finishing automatic local ffmpeg/ffprobe setup (~3 s). "
                "Re-run `context` in a moment."
            )
        else:
            out["fix"] = (
                "Run `python -m adapters.audio --ensure-ffmpeg` for automatic local install "
                "(no Homebrew/sudo needed), or install via `brew install ffmpeg` / `sudo apt install ffmpeg` / `winget install Gyan.FFmpeg`."
            )
    return out


@lru_cache(maxsize=1)
def own_clock() -> str:
    """What `-enc_time_base` calls the clock of the film that is read: `demux` since ffmpeg 6.1, and `-1` in the 6.0 that is fetched for a Mac without one."""
    found = re.match(r"ffmpeg version n?(\d+)\.(\d+)", _run_ffmpeg(["-version"]).stdout or "")
    return "-1" if found and (int(found[1]), int(found[2])) < (6, 1) else "demux"


def _run_ffmpeg(args: list[str], *, binary: bool = False, timeout: int = 1800) -> subprocess.CompletedProcess:
    """Single seam for all FFmpeg subprocess calls. Mocked in unit tests."""
    ffmpeg_bin = _command_binary("ffmpeg")
    cmd = [str(a) for a in args]
    if not cmd or cmd[0] not in {"ffmpeg", ffmpeg_bin}:
        cmd = [ffmpeg_bin, *cmd]
    elif cmd[0] == "ffmpeg" and ffmpeg_bin != "ffmpeg":
        cmd[0] = ffmpeg_bin
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=not binary,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode(errors="replace") if binary else (proc.stderr or "")
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}): {err.strip()[-600:]}")
    return proc


def _run_ffprobe(args: list[str], *, timeout: int = 60) -> subprocess.CompletedProcess:
    """Single seam for all FFprobe subprocess calls. Mocked in unit tests."""
    ffprobe_bin = _command_binary("ffprobe")
    cmd = [str(a) for a in args]
    if not cmd or cmd[0] not in {"ffprobe", ffprobe_bin}:
        cmd = [ffprobe_bin, *cmd]
    elif cmd[0] == "ffprobe" and ffprobe_bin != "ffprobe":
        cmd[0] = ffprobe_bin
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed (exit {proc.returncode}): {(proc.stderr or '').strip()[-600:]}")
    return proc


def _parse_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _fold_word(word: str) -> str:
    """Fold a word to lowercase ASCII-normalized form for script-agnostic retake matching."""
    cleaned = re.sub(r"[^\w]", "", str(word or ""), flags=re.UNICODE).casefold()
    mapped = "".join(_FOLD_MAP.get(ch, ch) for ch in cleaned)
    return "".join(c for c in unicodedata.normalize("NFD", mapped) if unicodedata.category(c) != "Mn")


def _to_stereo(samples: np.ndarray) -> np.ndarray:
    """Normalize 1D `(n,)` or 2D `(channels, n)` array to stereo `(2, n)` float64."""
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim == 1:
        return np.vstack([arr, arr])
    if arr.ndim == 2:
        if arr.shape[0] == 1:
            return np.vstack([arr[0], arr[0]])
        if arr.shape[0] >= 2:
            return arr[:2].copy()
    raise ValueError(f"Expected 1D or 2D PCM array, got shape {arr.shape}")


def _to_mono(samples: np.ndarray) -> np.ndarray:
    """Normalize 1D `(n,)` or 2D `(channels, n)` array to 1D `(n,)` float64."""
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim == 1:
        return arr
    if arr.ndim == 2:
        return arr.mean(axis=0)
    raise ValueError(f"Expected 1D or 2D PCM array, got shape {arr.shape}")


def _fit(samples: np.ndarray, n: int) -> np.ndarray:
    if samples.shape[1] >= n:
        return samples[:, :n].copy()
    return np.pad(samples, ((0, 0), (0, n - samples.shape[1])))


def db2lin(x: float) -> float:
    """Convert decibels to linear amplitude gain."""
    return float(10.0 ** (float(x) / 20.0))


def read_pcm(path: Path, channels: int = 2) -> np.ndarray:
    """Decode any audio/video file to float64 PCM array of shape `(channels, n)` at 48 kHz."""
    proc = _run_ffmpeg(
        ["-v", "error", "-i", str(path), "-vn", "-f", "f32le", "-ac", str(channels), "-ar", str(SR), "-"],
        binary=True,
    )
    raw = proc.stdout or b""
    if not raw:
        return np.zeros((channels, 0), dtype=np.float64)
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, channels).T.astype(np.float64)


HIT_LANDS = ("full", "first", "end")   # where a sound hits: at full strength, on its first stroke, or as it ends
_HIT_WINDOW_S = 0.03                    # one hit is as loud as its loudest 30 ms
_HIT_DROP_DB = {"full": 3.0, "first": 24.0, "end": 6.0}


def hit_point(path: Path, lands: str = "full") -> float | None:
    """The seconds into a sound at which it hits, so that a cue can put that moment on the picture.

    `full` is the moment it reaches full strength: a tap at once, a whoosh in its middle. `first` is
    the first stroke of a run, such as typing. `end` is the moment a rise breaks off. None is silence.
    """
    pcm = read_pcm(Path(path), channels=1)[0]
    hop, window = SR // 200, int(SR * _HIT_WINDOW_S)
    if not pcm.size:
        return None
    power = np.concatenate([[0.0], np.cumsum(np.concatenate([np.zeros(window // 2), pcm ** 2, np.zeros(window)]))])
    starts = np.arange(0, pcm.size, hop)
    loud = (power[starts + window] - power[starts]) / window
    if loud.max() <= 1e-9:
        return None
    strong = np.flatnonzero(loud >= loud.max() * 10 ** (-_HIT_DROP_DB[lands] / 10))
    return round(int(strong[-1 if lands == "end" else 0]) * hop / SR, 3)


def write_wav(path: Path, samples: np.ndarray) -> Path:
    """Write float PCM `(channels, n)` or `(n,)` to a 16-bit 48 kHz WAV file."""
    dst = Path(path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[np.newaxis, :]
    elif arr.ndim != 2:
        raise ValueError(f"Expected 1D or 2D PCM array, got shape {arr.shape}")
    pcm16 = (np.clip(arr, -1.0, 1.0).T * 32767.0).astype("<i2")
    with wave.open(str(dst), "wb") as wav:
        wav.setnchannels(arr.shape[0])
        wav.setsampwidth(2)
        wav.setframerate(SR)
        wav.writeframes(pcm16.tobytes())
    return dst


def loudnorm(
    src: Path,
    dst: Path,
    *,
    target: float = DEFAULT_TARGET_LUFS,
    pre: str = "",
    lra: float = 11.0,
) -> dict:
    """Two-pass EBU R128 loudness normalization preserving linear dynamics.

    True peak is capped at `DEFAULT_TRUE_PEAK_DB` (-2.0 dBTP).
    Returns `{file, measured_i, measured_tp, measured_lra, target_lufs}`.
    """
    src_path, dst_path = Path(src), Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    chain = f"{pre}," if pre else ""
    tp = DEFAULT_TRUE_PEAK_DB

    pass1 = _run_ffmpeg([
        "-hide_banner", "-nostats", "-i", str(src_path),
        "-af", f"{chain}loudnorm=I={target}:TP={tp}:LRA={lra}:print_format=json",
        "-f", "null", "-",
    ])
    stderr = pass1.stderr or ""
    if "{" not in stderr or "}" not in stderr:
        raise RuntimeError(f"loudnorm pass 1 returned no JSON measurements: {stderr[-300:]}")
    stats = json.loads(stderr[stderr.rindex("{"):stderr.rindex("}") + 1])
    if _parse_float(stats.get("input_i")) is None or _parse_float(stats.get("input_tp")) is None:
        # Silence has no loudness to bring to a target: it measures `-inf`, which the second pass refuses.
        _run_ffmpeg(["-v", "error", "-y", "-i", str(src_path), "-af", f"{chain}aresample={SR}", "-ac", "2", "-c:a", "pcm_s16le",
                     str(dst_path)])
        return {"file": str(dst_path), "measured_i": None, "measured_tp": None, "measured_lra": None, "target_lufs": float(target)}

    _run_ffmpeg([
        "-v", "error", "-y", "-i", str(src_path),
        "-af", (
            f"{chain}loudnorm=I={target}:TP={tp}:LRA={lra}:"
            f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
            f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
            f"offset={stats['target_offset']}:linear=true,aresample={SR}"
        ),
        "-ac", "2", "-c:a", "pcm_s16le", str(dst_path),
    ])
    return {
        "file": str(dst_path),
        "measured_i": _parse_float(stats.get("input_i")),
        "measured_tp": _parse_float(stats.get("input_tp")),
        "measured_lra": _parse_float(stats.get("input_lra")),
        "target_lufs": float(target),
    }


def measure_loudness(path: Path) -> dict:
    """Measure integrated LUFS, true peak (dBFS/dBTP), and LRA (LU) via FFmpeg `ebur128`."""
    proc = _run_ffmpeg([
        "-hide_banner", "-nostats", "-i", str(path), "-vn",
        "-af", "ebur128=peak=true", "-f", "null", "-",
    ])
    stderr = proc.stderr or ""
    summary_idx = stderr.rfind("Summary:")
    tail = stderr[summary_idx:] if summary_idx != -1 else stderr
    lufs_m = re.search(r"I:\s+(-?[0-9.]+)\s+LUFS", tail)
    peak_m = re.search(r"Peak:\s+(-?[0-9.]+)\s+dBFS", tail)
    lra_m = re.search(r"LRA:\s+(-?[0-9.]+)\s+LU", tail)
    return {
        "integrated_lufs": float(lufs_m.group(1)) if lufs_m else None,
        "true_peak_db": float(peak_m.group(1)) if peak_m else None,
        "lra": float(lra_m.group(1)) if lra_m else None,
    }


def envelope(samples: np.ndarray, attack: float = 0.03, release: float = 0.35) -> np.ndarray:
    """Per-sample speech/sound activity envelope in `[0.0, 1.0]`.

    Rises over `attack` seconds and falls over `release` seconds; used to duck the music bed.
    """
    arr = np.asarray(samples, dtype=np.float64)
    if arr.ndim == 1:
        arr = arr[np.newaxis, :]
    n_samples = arr.shape[1]
    if n_samples == 0:
        return np.zeros(0, dtype=np.float64)

    hop = 240  # 5 ms blocks at 48 kHz
    mono = np.abs(arr).mean(axis=0)
    n_blocks = len(mono) // hop
    if n_blocks == 0:
        level = float(np.clip((20.0 * np.log10(float(mono.mean()) + 1e-6) + 42.0) / 12.0, 0.0, 1.0))
        return np.full(n_samples, level, dtype=np.float64)

    blocks = mono[:n_blocks * hop].reshape(-1, hop).mean(axis=1)
    active = np.clip((20.0 * np.log10(blocks + 1e-6) + 42.0) / 12.0, 0.0, 1.0)
    out = np.zeros_like(active)
    prev = 0.0
    ka = math.exp(-hop / (max(attack, 1e-6) * SR))
    kr = math.exp(-hop / (max(release, 1e-6) * SR))
    for i, val in enumerate(active):
        prev = ka * prev + (1.0 - ka) * val if val > prev else kr * prev + (1.0 - kr) * val
        out[i] = prev
    repeated = np.repeat(out, hop)
    pad = max(0, n_samples - len(repeated))
    return np.pad(repeated, (0, pad))[:n_samples]


def space(samples: np.ndarray, wet_db: float = -18.0, decay: float = 0.9, seed: int = 7) -> np.ndarray:
    """Apply shared room reverb (decaying noise IR with 12 ms dry pre-delay) to unify SFX."""
    arr = np.asarray(samples, dtype=np.float64)
    was_1d = arr.ndim == 1
    if was_1d:
        arr = arr[np.newaxis, :]
    channels, n_samples = arr.shape
    if n_samples == 0:
        return arr[0].copy() if was_1d else arr.copy()

    pre_delay = int(0.012 * SR)
    k = max(int(decay * SR), pre_delay + 1)
    rng = np.random.default_rng(seed)
    ir = rng.standard_normal((channels, k)) * np.exp(-6.9 * np.arange(k) / k)  # -60 dB at `decay`
    ir[:, :pre_delay] = 0.0
    norm = np.sqrt((ir ** 2).sum(axis=1, keepdims=True))
    ir /= np.maximum(norm, 1e-12)

    fft_len = 1 << max(1, (n_samples + k - 2)).bit_length()
    wet = np.fft.irfft(np.fft.rfft(arr, fft_len) * np.fft.rfft(ir, fft_len), fft_len)[:, :n_samples]
    result = arr + wet * db2lin(wet_db)
    return result[0] if was_1d else result


def put(out: np.ndarray, samples: np.ndarray, at: float) -> None:
    """Mix `samples` in place into `out` starting at `at` seconds; out-of-range tails are clipped."""
    src = np.asarray(samples, dtype=np.float64)
    if src.ndim == 1:
        src = np.tile(src, (out.shape[0], 1))
    elif src.shape[0] == 1 and out.shape[0] > 1:
        src = np.tile(src, (out.shape[0], 1))

    k = int(round(at * SR))
    if k < 0:
        src = src[:, -k:]
        k = 0
    n = min(src.shape[1], out.shape[1] - k)
    if n > 0:
        out[:, k:k + n] += src[:out.shape[0], :n]


def detect_drop_from_pcm(
    mono: np.ndarray,
    *,
    within: float = 90.0,
    rise_db: float = 12.0,
    sr: int = SR,
) -> float | None:
    """Detect the sharpest 2s-after vs 2s-before energy rise (beat drop) from mono PCM.

    Returns seconds into the track (rounded to 0.01 s) or `None` when no drop >= `rise_db`
    occurs after the initial 4 seconds (avoiding the song's own opening silence).
    """
    x = _to_mono(mono)
    hop = max(1, sr // 100)  # 10 ms frames
    w = 200                  # 2.0 s window on each side
    n = min(len(x), int(within * sr)) // hop
    if n < 3 * w + 1:
        return None
    frames = x[:n * hop].reshape(-1, hop)
    db = np.maximum(-60.0, 20.0 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9))
    sums = np.concatenate([[0.0], np.cumsum(db)])
    at = np.arange(2 * w, n - w + 1)
    rise = (sums[at + w] - 2.0 * sums[at] + sums[at - w]) / w
    best_idx = int(np.argmax(rise))
    return round(float(at[best_idx]) / 100.0, 2) if float(rise[best_idx]) >= rise_db else None


def detect_drop(path: Path, *, within: float = 90.0, rise_db: float = 12.0) -> float | None:
    """Locate a song's beat drop in seconds, or `None` if none meets `rise_db`."""
    mono = read_pcm(path, channels=1)[0]
    return detect_drop_from_pcm(mono, within=within, rise_db=rise_db, sr=SR)


ENDS_S = 6.0            # so much of the end of a film is listened to
ENDS_QUIET_DB = -45.0   # below this nobody hears anything on a phone
ENDS_DEAD_S = 0.12      # a sound that is gone within this time did not fade


def how_it_ends(path: Path, film_s: float) -> dict | None:
    """How the sound of a film ends: `silent_s` between its last sound and the end of the picture, and `dead` when it was
    loud a moment before and simply stopped. None when nothing can be heard there."""
    try:
        pcm = _run_ffmpeg(["-v", "error", "-ss", f"{max(0.0, film_s - ENDS_S):.3f}", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000",
                           "-f", "s16le", "-"], binary=True, timeout=60).stdout
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return None
    if not isinstance(pcm, bytes):
        return None
    hop = 160
    heard = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2").astype(np.float64) / 32768.0
    if len(heard) < 50 * hop:
        return None
    level = 20 * np.log10(np.sqrt((heard[:len(heard) // hop * hop].reshape(-1, hop) ** 2).mean(axis=1)) + 1e-6)
    loud = np.nonzero(level > ENDS_QUIET_DB)[0]
    if not len(loud):
        return None
    last = int(loud[-1])
    before = float(np.median(level[max(0, last - 75):max(1, last - 25)]))   # from 1.5 to 0.5 s before: a fade must not measure itself
    full = np.nonzero(level[:last + 1] > before - 8.0)[0]
    fell_s = (last + 1 - int(full[-1])) * hop / 8000 if len(full) else 0.0
    silent_s = min(ENDS_S, film_s) - (last + 1) * hop / 8000
    return {"silent_s": round(max(0.0, silent_s), 2), "before_db": round(before, 1), "dead": before > -28.0 and fell_s <= ENDS_DEAD_S}


def _read_wav_mono_fast(path: Path) -> tuple[np.ndarray, int] | None:
    """Fast stdlib `wave` mono decode (works without FFmpeg for WAV files)."""
    try:
        with wave.open(str(path), "rb") as wf:
            nch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            n = wf.getnframes()
            if sr <= 0 or n <= 0 or sw not in (1, 2, 4):
                return None
            raw = wf.readframes(n)
    except (OSError, wave.Error, EOFError):
        return None
    if sw == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sw == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float64) - 128.0) / 128.0
    else:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0
    if nch > 1:
        trim = (len(data) // nch) * nch
        data = data[:trim].reshape(-1, nch).mean(axis=1)
    return data, int(sr)


def analyze_music_pcm(
    mono: np.ndarray,
    *,
    sr: int = SR,
    requested_s: float | None = None,
) -> dict:
    """Measure a music take's length, opening silence, lift/phrase onsets, active end, and loudness."""
    x = _to_mono(mono)
    rate = max(1, int(sr))
    dur_s = round(len(x) / float(rate), 3)
    if len(x) < max(1, rate // 20):
        return {
            "duration_s": dur_s,
            "opening_silence_s": dur_s,
            "lift_s": None,
            "onsets_s": [],
            "end_s": 0.0,
            "tail_silence_s": dur_s,
            "mean_dbfs": -96.0,
            "peak_dbfs": -96.0,
            "warnings": [],
        }

    hop = max(1, int(round(rate * 0.05)))  # 50 ms frames
    n_frames = len(x) // hop
    frames = x[: n_frames * hop].reshape(n_frames, hop)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    db = np.maximum(-96.0, 20.0 * np.log10(rms + 1e-9))
    peak_db = round(float(20.0 * np.log10(float(np.max(np.abs(x))) + 1e-9)), 1)
    mean_db = round(float(20.0 * np.log10(float(np.sqrt(np.mean(x ** 2))) + 1e-9)), 1)

    active_thr = max(-42.0, min(-26.0, peak_db - 24.0))
    # Opening silence: first frame with >= 3 consecutive active frames (150 ms)
    opening_s = dur_s
    run_ok = 0
    for idx, lv in enumerate(db):
        if lv >= active_thr:
            run_ok += 1
            if run_ok >= 3:
                opening_s = round(max(0.0, (idx - 2) * hop / float(rate)), 3)
                break
        else:
            run_ok = 0

    # Active ending: last frame above -40 dBFS (or active_thr - 4 dB)
    end_thr = max(-46.0, active_thr - 4.0)
    active_indices = np.where(db >= end_thr)[0]
    end_s = round(float((int(active_indices[-1]) + 1) * hop) / float(rate), 3) if active_indices.size else 0.0
    end_s = min(dur_s, end_s)
    tail_silence_s = round(max(0.0, dur_s - end_s), 3)

    # Lift detection: search after opening silence so silence->intro entry never masks the real groove/lift drop
    offset_samples = int(round(opening_s * rate))
    x_active = x[offset_samples:] if offset_samples < len(x) else x
    rel_lift = detect_drop_from_pcm(x_active, within=max(10.0, dur_s - opening_s), rise_db=12.0, sr=rate)
    if rel_lift is None:
        rel_lift = detect_drop_from_pcm(x_active, within=max(10.0, dur_s - opening_s), rise_db=6.0, sr=rate)
    lift_s = round(opening_s + rel_lift, 2) if rel_lift is not None else None

    # Major phrase/section onsets: smoothed positive dB flux peaks spaced >= 2.0 s apart
    flux = np.maximum(0.0, np.diff(db, prepend=db[0]))
    min_gap_frames = max(1, int(round(2.0 * rate / hop)))
    onsets: list[float] = []
    if opening_s < dur_s and opening_s > 0.05:
        onsets.append(opening_s)
    flux_thr = max(4.5, float(np.percentile(flux, 88)))
    for i in range(1, n_frames - 1):
        if db[i] < active_thr:
            continue
        if flux[i] >= flux_thr and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1]:
            t = round(i * hop / float(rate), 3)
            if not onsets or (t - onsets[-1]) >= (min_gap_frames * hop / float(rate)):
                onsets.append(t)
                if len(onsets) >= 12:
                    break
    if lift_s is not None and all(abs(lift_s - o) >= 1.0 for o in onsets):
        onsets = sorted([*onsets, lift_s])[:12]

    warnings: list[str] = []
    if requested_s is not None and float(requested_s) > 0:
        diff = round(dur_s - float(requested_s), 2)
        if abs(diff) > 2.0:
            warnings.append(
                f"Music take length is {dur_s:.2f} s vs requested {float(requested_s):.2f} s "
                f"(delta {diff:+.2f} s > 2.0 s); set `music_cues.from_s` or `land_lift_at_s`/`land_end_at_s`."
            )
    if opening_s > 2.0:
        warnings.append(
            f"Music take has {opening_s:.2f} s of near-silent opening before the first phrase; "
            f"start at `from_s: {max(0.0, round(opening_s - 0.15, 2))}` or align via `land_lift_at_s`."
        )

    return {
        "duration_s": dur_s,
        "opening_silence_s": opening_s,
        "lift_s": lift_s,
        "onsets_s": onsets,
        "end_s": end_s,
        "tail_silence_s": tail_silence_s,
        "mean_dbfs": mean_db,
        "peak_dbfs": peak_db,
        "warnings": warnings,
    }


def analyze_music_structure(path: Path | str, *, requested_s: float | None = None) -> dict | None:
    """Decode an audio file (fast stdlib WAV or FFmpeg fallback) and run `analyze_music_pcm`."""
    target = Path(path)
    if not target.is_file():
        return None
    fast = _read_wav_mono_fast(target)
    if fast is not None:
        mono, sr = fast
        return analyze_music_pcm(mono, sr=sr, requested_s=requested_s)
    try:
        mono = read_pcm(target, channels=1)[0]
    except Exception:
        return None
    return analyze_music_pcm(mono, sr=SR, requested_s=requested_s)


def measure_bed_below_voice(voice: np.ndarray, bed: np.ndarray, hop: int = 4800) -> float | None:
    """Median dB separation of `voice` over `bed` in 0.1 s windows where both are active."""
    v_mono = _to_mono(voice)
    b_mono = _to_mono(bed)
    n = min(len(v_mono), len(b_mono)) // hop * hop
    if n <= 0:
        return None
    v_db = 20.0 * np.log10(np.sqrt((v_mono[:n].reshape(-1, hop) ** 2).mean(axis=1)) + 1e-9)
    b_db = 20.0 * np.log10(np.sqrt((b_mono[:n].reshape(-1, hop) ** 2).mean(axis=1)) + 1e-9)
    both = (v_db > -32.0) & (b_db > -80.0)
    return round(float(np.median(v_db[both] - b_db[both])), 1) if both.any() else None


def _audio_level_db(mono: np.ndarray) -> np.ndarray:
    hop = int(SR * HOP_S)
    k = len(mono) // hop * hop
    if k <= 0:
        return np.zeros(0, dtype=np.float64)
    return 20.0 * np.log10(np.sqrt((mono[:k].reshape(-1, hop).astype(np.float64) ** 2).mean(axis=1)) + 1e-9)


def _word(w: dict) -> str:
    return str(w.get("word") or w.get("text") or "")


def _letters(w: dict) -> int:
    """About how many letters of a word are said aloud: "$500" is five hundred dollars."""
    return sum(6 if c.isdigit() else 7 if c in "$€£%&" else 1 for c in _word(w))


def believable(words: list[dict], sound: Path | None = None) -> list[dict]:
    """The words with times that somebody could have said them in. A recogniser that skips a passage gives its seconds to
    the word beside it ("is" for 5.7 s): such a word stands at the end of its time, and the rest has no words. With
    `sound` it stands at the start when the voice is there and has stopped by the end."""
    level = None
    out = []
    for w in words:
        start, end = float(w["start"]), float(w["end"])
        said = SAY_S * _letters(w)
        if end - start <= max(1.8, 2.0 * said + 0.8):
            out.append(w)
            continue
        said = max(0.3, said)
        if level is None and sound is not None:
            try:
                level = _audio_level_db(read_pcm(Path(sound), channels=1)[0])
            except Exception:   # no sound that can be read: the end it is
                sound = None
        first, last = ((level[int(t / HOP_S):int((t + said) / HOP_S)] for t in (start, end - said)) if level is not None else ((), ()))
        if len(first) and len(last) and np.percentile(first, 75) > np.percentile(last, 75) + 10.0:
            out.append({**w, "end": round(start + said, 3)})
        else:
            out.append({**w, "start": round(end - said, 3)})
    return out


def _phrases(words: list[dict], gap: float = PHRASE_GAP_S) -> list[tuple[int, int]]:
    """The words in phrases, as (first, last): a pause ends one, and so does a full stop, or a line that starts over
    in the same breath ("it came from our visit to an, it came from our visit to an old school")."""
    if not words:
        return []
    folded = [_fold_word(_word(w)) for w in words]
    ends = {len(words)}
    ends |= {i for i in range(1, len(words)) if float(words[i]["start"]) - float(words[i - 1]["end"]) >= gap
             or _SENTENCE_END.search(_word(words[i - 1]))}
    least, most = RESTART_WORDS
    for i in range(len(words)):
        for n in range(least, min(most, (len(words) - i) // 2) + 1):
            line = folded[i:i + n]
            if (line[0] and line == folded[i + n:i + 2 * n] and len(set(line)) >= 0.7 * n
                    and not _SENTENCE_END.search(_word(words[i + n - 1]))):
                ends |= {i, i + n}
                break
    cuts = sorted(ends - {0})
    return [(a, b - 1) for a, b in zip([0, *cuts], cuts)]


def _same_word(one: list[str], other: list[str]) -> bool:
    """True when two spellings are one word: "Wikipedia" and "Wikipedias", "tag sam" and "tagsam". A number is a word
    of its own, and so is "can't" beside "can", and any pair that is only a little alike."""
    x, y = "".join(one), "".join(other)
    return x == y or (
        x[:1] == y[:1] and not any(c.isdigit() for c in x + y) and x.endswith("nt") == y.endswith("nt")
        and difflib.SequenceMatcher(None, x, y, False).ratio() >= 0.8)


def _said_until(line: list[str], then: list[str], *, broken: bool) -> int | None:
    """How many words of `then` say `line` again, or None. A word may be spelled another way, one of the two may hold a
    filler or a stutter, and with `broken` the last word may be cut short. Another word makes another line ("for
    beginners", "for professionals"). Only in a long passage may a few words be heard wrong."""
    def slip_of_the_tongue(text: list[str], a: int, b: int) -> bool:
        return all(text[i] in FILLERS or (i and text[i] == text[i - 1]) or (i + 1 < len(text) and text[i] == text[i + 1])
                   for i in range(a, b))

    n, wrong, most = len(line), 0, max(1, len(line) // RETAKE_SLIP)
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, line, then, False).get_opcodes():
        one, other = line[a0:a1], then[b0:b1]
        if op == "equal":
            if a1 == n:
                return b1 if wrong <= most else None
        elif op == "replace" and a1 == n:   # the end of the line, and all that `then` goes on with
            if broken and len(one) == 1 and len(one[0]) >= 2 and other[0].startswith(one[0]):
                return b0 + 1
            size = next((k for k in (len(one), len(one) + 1, len(one) - 1) if 0 < k <= len(other) and _same_word(one, other[:k])), 0)
            return b0 + size if size and wrong < most else None
        elif op == "replace":
            same = _same_word(one, other)
            if not same and (len(one) == len(other) or n < 2 * RETAKE_SLIP or any(c.isdigit() for w in one + other for c in w)):
                return None
            wrong += 1 if same else len(one)
        elif not (slip_of_the_tongue(line, a0, a1) if op == "delete" else a0 and slip_of_the_tongue(then, b0, b1)):
            return None
    return None


def find_retakes(words: list[dict], keep_takes: list[float] | tuple[float, ...] = ()) -> list[dict]:
    """Each line that was said more than once: its takes, those that stay, and the words to drop.

    A take is left out only when all of it is said again right after it: broken off and started over, or repeated
    whole. Only an "um" or a "sorry, once more" may lie between. Lines that are only alike, a short line said twice for
    effect and a line that comes back later all stay. A doubt keeps both: a person can see a line that is said
    twice, and cannot see one that is gone.

    The last take stays, unless seconds in `keep_takes` fall inside others: then those stay. Each group is
    `{"takes": [{"at_s", "end_s", "said"}], "kept": [<index>, ...], "drops": [(first word, last word), ...]}`.
    """
    def text(a: int, b: int) -> str:
        return " ".join(_word(w) for w in words[a:b + 1])

    runs = _phrases(words)
    folded = [_fold_word(_word(w)) for w in words]
    stops = [bool(_SENTENCE_END.search(_word(w))) for w in words]
    marked = [bool(re.search(r"[^\w\s][\"\u201d\u2019')]*$", _word(w))) for w in words]   # a comma, a stop, a dash
    ends = {b for _, b in runs}
    paused = {i for i in range(1, len(words)) if float(words[i]["start"]) - float(words[i - 1]["end"]) >= PHRASE_GAP_S}

    def said_again(a: int, b: int, c: int) -> bool:
        """The words a..b are said again from word `c` on."""
        n = b - a + 1
        if not folded[a]:
            return False
        for skip in range(3):   # "So, send us your notes"
            if skip and (n < REPEAT_WORDS or c + skip >= len(words) or not _word(words[c + skip - 1]).endswith(",")):
                continue
            until = _said_until(folded[a:b + 1], folded[c + skip:c + skip + n + n // RETAKE_SLIP + 2], broken=not stops[b])
            if until is None:
                continue
            last = c + skip + until - 1
            goes_on = not marked[last] and last not in ends
            broken_off = goes_on and not stops[b] and not (marked[b] and _word(words[b]).endswith(","))
            if broken_off and (c in paused or c > b + 1):
                return n >= 2
            if goes_on and not stops[b]:
                return n >= RESTART_WORDS[0]
            return n >= (REPEAT_WORDS if c in paused or stops[b] or c > b + 1 else LONG_LINE)
        return False

    def aside(k: int) -> bool:
        """Phrase `k` is said to the camera and not to the viewer: "um", "sorry, once more"."""
        said = set(folded[runs[k][0]:runs[k][1] + 1])
        return said <= FILLERS or (runs[k][1] - runs[k][0] < STUMBLE_WORDS and bool(said & ONCE_MORE))

    def next_take(k: int) -> int | None:
        """The phrase that starts phrase `k`, and all that follows it up to there, over again."""
        for j in range(k + 1, min(len(runs), k + 1 + RETAKE_REACH[0])):
            a, c = runs[k][0], runs[j][0]
            if float(words[c]["start"]) - float(words[a]["start"]) > RETAKE_REACH[1]:
                return None
            if said_again(a, c - 1, c):
                return j
            if j - k > 1 and aside(j - 1) and said_again(a, runs[j - 2][1], c):
                return j
        return None

    groups: list[dict] = []
    k = 0
    while k < len(runs):
        same = [k]
        while (later := next_take(same[-1])) is not None:
            same.append(later)
        if len(same) == 1:
            k += 1
            continue
        # A take runs to the next one: a stumble after it belongs to it. The last is its own phrase.
        spans = [(runs[a][0], runs[b][0] - 1) for a, b in zip(same, same[1:])] + [runs[same[-1]]]
        kept = [i for i, (a, b) in enumerate(spans) if any(
            float(words[a]["start"]) - 0.05 <= float(t) <= float(words[b]["end"]) + 0.05 for t in keep_takes)] or [len(spans) - 1]
        groups.append({
            "takes": [{"at_s": round(float(words[a]["start"]), 3), "end_s": round(float(words[b]["end"]), 3), "said": text(a, b)}
                      for a, b in spans],
            "kept": kept,
            "drops": [span for i, span in enumerate(spans) if i not in kept],
        })
        k = same[-1] + 1
    return groups


def _speech_threshold(lv: np.ndarray, words: list[dict], unread: list[tuple[float, float]] = ()) -> float:
    """The level (dB) between speech and the room, from the words' own times. `unread` is speech without words."""
    said = np.zeros(len(lv), dtype=bool)
    for start, end in [*((float(w["start"]), float(w["end"])) for w in words), *unread]:
        i0 = max(0, int(start / HOP_S))
        i1 = min(len(lv), int(end / HOP_S) + 1)
        said[i0:i1] = True
    if not said.any() or said.all():
        return -32.0
    return float(max(np.median(lv[said]) - LOUD_UNDER, np.median(lv[~said]) + FLOOR_OVER))


def _speech_edges(
    lv: np.ndarray, first: dict, last: dict, thr: float, *, before: float = 0.0, after: float = math.inf,
) -> tuple[float, float]:
    """Refine a speech run's start and end in actual audio energy (never blindly trusting ASR). A recogniser
    stretches a word over the pause beside it, so quiet sound at an edge is cut, but never inside the time that
    the word itself takes to say: the end of a sentence is often said under the breath. `before` and `after` are where
    a take that is left out ends and starts: with no pause beside it, the search would bring its last word back."""
    n = len(lv)
    still = max(1, int(QUIET_S / HOP_S))

    def lasts(word: dict) -> float:
        return min(float(word["end"]) - float(word["start"]), SAY_S * _letters(word))

    i = min(max(0, int(float(first["start"]) / HOP_S)), n - 1)
    if lv[i] > thr:
        lo = max(0, int((float(first["start"]) - REACH_S) / HOP_S), min(i, math.ceil(before / HOP_S)))
        while i > lo and not (lv[max(0, i - still):i] <= thr).all():
            i -= 1
    else:
        cap = min(n - 1, max(i, int((float(first["end"]) - lasts(first)) / HOP_S)))
        while i < cap and lv[i] <= thr:
            i += 1

    j = min(max(0, int(float(last["end"]) / HOP_S)), n - 1)
    if lv[j] > thr:
        hi = max(j, int(min(n, (float(last["end"]) + REACH_S) / HOP_S, after / HOP_S)))
        while j < hi and not (lv[j:j + still] <= thr).all():
            j += 1
    else:
        floor = min(j, max(0, int((float(last["start"]) + lasts(last)) / HOP_S)))
        while j > floor and lv[j - 1] <= thr:
            j -= 1
    return i * HOP_S, j * HOP_S


def unread_speech(lv: np.ndarray, words: list[dict], dropped: list[tuple[int, int]] = ()) -> list[tuple[float, float]]:
    """Stretches of sound as loud as speech in which the transcript has no word: a recogniser drops the last
    sentence, or one of two takes. Each is (start, end) in seconds. A take that is left out takes a stumble after it
    along, and what lasts longer than `ASIDE_S` stays: it may be a sentence of its own."""
    said = np.zeros(len(lv), dtype=bool)
    for w in words:
        said[max(0, int(float(w["start"]) / HOP_S)):int(float(w["end"]) / HOP_S) + 1] = True
    if not said.any():
        return []
    # Near the level of the words, so that music under them does not count, and above the room. Somebody who hardly
    # pauses leaves little of the room to hear.
    loud = lv > max(np.median(lv[said]) - UNREAD_UNDER, np.percentile(lv, 5) + FLOOR_OVER)
    for w in words:
        loud[max(0, int((float(w["start"]) - 0.15) / HOP_S)):max(0, int((float(w["end"]) + 0.15) / HOP_S))] = False
    left_out = [(float(words[a]["start"]), float(words[b + 1]["start"] if b + 1 < len(words) else words[b]["end"])) for a, b in dropped]
    out: list[tuple[int, int]] = []
    for i in np.flatnonzero(loud):
        if out and i - out[-1][1] <= int(PHRASE_GAP_S / HOP_S):
            out[-1] = (out[-1][0], int(i))
        else:
            out.append((int(i), int(i)))
    return [(a * HOP_S, (b + 1) * HOP_S) for a, b in out
            if (b + 1 - a) * HOP_S >= (ASIDE_S if any(start <= a * HOP_S < end for start, end in left_out) else UNREAD_S)
            and loud[a:b + 1].mean() >= 0.4]


def find_tight_cuts(
    mono_pcm: np.ndarray,
    words: list[dict],
    *,
    fps: int = 30,
    max_pause_s: float = 0.25,
    breath_s: float = 0.12,
    keep_takes: list[float] | tuple[float, ...] = (),
    retakes: bool = True,
) -> list[dict]:
    """Compute frame-exact tight-cut segments from audio energy and ASR word timestamps.

    - Drops the earlier takes of a line that was said again (`find_retakes`), keeping the final take,
      or those that the seconds in `keep_takes` fall in. A generated voice has none: `retakes` is false.
    - Keeps sound as loud as speech that the words leave out (`unread_speech`): these cuts have no `words`.
    - Trims dead silences longer than `max_pause_s` down to a natural `breath_s` (`pre + tail`).
    - Locates true speech onset/offset in `mono_pcm` audio energy instead of trusting ASR edges.
    - Snaps every `src_in`, `src_out`, and output `at` boundary to exact whole frames (`1 / fps`).
    """
    if not words or fps <= 0:
        return []
    mono = _to_mono(mono_pcm)
    lv = _audio_level_db(mono)
    if len(lv) == 0:
        return []

    dropped = [span for group in (find_retakes(words, keep_takes) if retakes else ()) for span in group["drops"]]
    gone = {i for a, b in dropped for i in range(a, b + 1)}
    kept = [i for i in range(len(words)) if i not in gone]
    if not kept:
        return []

    runs: list[list[int]] = []
    for idx in kept:
        near = (
            bool(runs)
            and idx == runs[-1][-1] + 1
            and float(words[idx]["start"]) - float(words[idx - 1]["end"]) < max_pause_s
        )
        if near:
            runs[-1].append(idx)
        else:
            runs.append([idx])

    pre = max(0.0, breath_s * 0.45)
    tail = max(0.0, breath_s - pre)
    unread = unread_speech(lv, words, dropped)
    thr = _speech_threshold(lv, words, unread)
    total_s = len(lv) * HOP_S

    rough: list[list] = []
    for run in runs:
        before = float(words[run[0] - 1]["end"]) if run[0] - 1 in gone else 0.0
        after = float(words[run[-1] + 1]["start"]) if run[-1] + 1 in gone else total_s
        on, off = _speech_edges(lv, words[run[0]], words[run[-1]], thr, before=before, after=after)
        if off <= on:
            on, off = float(words[run[0]]["start"]), float(words[run[-1]]["end"])
        rough.append([min(on, max(before, on - pre)), max(off, min(after, off + tail)), run[0], run[-1]])

    if rough:
        last_extra = max(tail, LAST_TAIL_S) - tail
        rough[-1][1] = min(total_s, rough[-1][1] + last_extra)

    for a, b in unread:   # the first and the last sound of a sentence are its quietest
        after = min((float(w["start"]) for w in words if float(w["start"]) >= b - 0.15), default=total_s)
        before = max((float(w["end"]) for w in words if float(w["end"]) <= a + 0.15), default=0.0)
        a, b = max(before, a - 0.15), min(after, b + REACH_S)
        rough.append([max(0.0, a - pre), min(total_s, b + tail), None, None])
    rough.sort(key=lambda one: one[0])

    merged: list[list] = []
    for a, b, i0, i1 in rough:
        last = merged[-1] if merged else None
        if last and a <= last[1] and (i0 is None or last[3] is None or i0 == last[3] + 1):
            last[1] = max(b, last[1])
            last[2], last[3] = (i0 if last[2] is None else last[2]), (last[3] if i1 is None else i1)
        else:
            merged.append([a, b, i0, i1])

    out: list[dict] = []
    at_frame = end_frame = 0
    said = -1   # the last word that is in
    for a, b, i0, i1 in merged:
        f0 = max(end_frame, math.floor(a * fps))
        f1 = math.ceil(b * fps)
        if f1 - f0 < 2:
            continue
        is_take = bool(out) and i0 is not None and i0 != said + 1
        prev = out[-1] if out else None
        if prev and f0 == end_frame and not is_take:
            prev["out_frame"] = f1
            prev["src_out"] = f1 / fps
            prev["frames"] = prev["out_frame"] - prev["in_frame"]
            if i1 is not None:
                prev["words"] = [prev["words"][0] if "words" in prev else i0, i1]
        else:
            out.append({
                "src_in": f0 / fps,
                "src_out": f1 / fps,
                "in_frame": f0,
                "out_frame": f1,
                "frames": f1 - f0,
                "at": at_frame / fps,
                "at_frame": at_frame,
                **({"words": [i0, i1]} if i0 is not None else {}),
                "after": "" if not out else ("take" if is_take else "pause"),
            })
        said = said if i1 is None else i1
        at_frame += f1 - f0
        end_frame = f1
    return out


def _spoken(lv: np.ndarray, silence_db: float = -36.0) -> np.ndarray:
    """Where somebody speaks, by the level alone. In a quiet recording the end of a sentence lies under any fixed level: there the room
    and the voice are the measure. The voice too, because a breath in true silence is far above the room and is still no speech."""
    return lv > min(silence_db, max(float(np.percentile(lv, 20)) + FLOOR_OVER, float(np.percentile(lv, 95)) - VOICE_OVER))


def heard(path: Path) -> tuple[np.ndarray, np.ndarray] | None:
    """The level (dB) of a voice in steps of `HOP_S`, and in which of them somebody speaks. None for a file without a sound."""
    try:
        lv = _audio_level_db(read_pcm(Path(path), channels=1)[0])
    except (OSError, RuntimeError, ValueError):
        return None
    return (lv, _spoken(lv)) if len(lv) else None


def trim_long_silences(
    mono_pcm: np.ndarray,
    *,
    fps: int = 30,
    max_pause_s: float = 0.25,
    breath_s: float = 0.12,
    silence_db: float = -36.0,
) -> list[dict]:
    """Energy-based tight-cut segment detector when ASR word timestamps are not yet available.

    Finds active speech islands separated by dead silences longer than `max_pause_s`, trims each
    long pause down to a natural `breath_s`, and snaps boundaries to exact whole frames (`1 / fps`).
    """
    mono = _to_mono(mono_pcm)
    lv = _audio_level_db(mono)
    if len(lv) == 0 or fps <= 0:
        return []
    active = _spoken(lv, float(silence_db))
    if not active.any():
        return []

    total_s = len(lv) * HOP_S
    min_gap_frames = max(1, int(round(max_pause_s / HOP_S)))
    pre = max(0.0, breath_s * 0.45)
    tail = max(0.0, breath_s - pre)

    islands: list[list[float]] = []
    idx = 0
    n = len(active)
    while idx < n:
        if not active[idx]:
            idx += 1
            continue
        start = idx
        while idx < n:
            if active[idx]:
                idx += 1
                continue
            quiet_run = idx
            while quiet_run < n and not active[quiet_run]:
                quiet_run += 1
            if quiet_run < n and (quiet_run - idx) < min_gap_frames:
                idx = quiet_run
            else:
                break
        islands.append([max(0.0, start * HOP_S - pre), min(total_s, idx * HOP_S + tail)])

    if islands:
        islands[-1][1] = min(total_s, islands[-1][1] + max(0.0, LAST_TAIL_S - tail))

    out: list[dict] = []
    at_frame = 0
    end_frame = 0
    for a, b in islands:
        f0 = max(end_frame, math.floor(a * fps))
        f1 = math.ceil(b * fps)
        if f1 - f0 < 2:
            continue
        if out and f0 == end_frame:
            prev = out[-1]
            prev["out_frame"] = f1
            prev["src_out"] = f1 / fps
            prev["frames"] = prev["out_frame"] - prev["in_frame"]
        else:
            out.append({
                "src_in": f0 / fps,
                "src_out": f1 / fps,
                "in_frame": f0,
                "out_frame": f1,
                "frames": f1 - f0,
                "at": at_frame / fps,
                "at_frame": at_frame,
                "after": "" if not out else "pause",
            })
        at_frame += f1 - f0
        end_frame = f1
    return out


def tight_cut_list(
    voice_path: Path,
    *,
    words: list[dict] | None = None,
    fps: int = 30,
    max_pause_s: float = 0.25,
    breath_s: float = 0.12,
    keep_takes: list[float] | tuple[float, ...] = (),
    retakes: bool = True,
) -> dict:
    """What `tight_cut` keeps of a voice track, with nothing written: the cuts, the lines said more than
    once (`find_retakes`; none without words, or when a job made the voice), and the length before and after."""
    mono = read_pcm(Path(voice_path), channels=1)[0]
    word_list = [w for w in (words or ()) if isinstance(w, dict) and w.get("start") is not None and w.get("end") is not None]
    cuts: list[dict] = []
    if len(mono):
        cuts = (
            find_tight_cuts(mono, word_list, fps=fps, max_pause_s=max_pause_s, breath_s=breath_s, keep_takes=keep_takes, retakes=retakes)
            if word_list
            else trim_long_silences(mono, fps=fps, max_pause_s=max_pause_s, breath_s=breath_s)
        )
    original_s = round(len(mono) / SR, 3)
    again = find_retakes(word_list, keep_takes) if word_list and retakes else []
    return {
        "cuts": cuts,
        "retakes": again,
        "unread": unread_speech(_audio_level_db(mono), word_list, [d for g in again for d in g["drops"]]) if word_list and len(mono) else [],
        "original_s": original_s,
        "trimmed_s": round(sum(int(c["frames"]) for c in cuts) / fps, 3) if cuts else original_s,
    }


def apply_tight_cuts(
    voice_path: Path,
    dst_wav: Path,
    *,
    words: list[dict] | None = None,
    fps: int = 30,
    max_pause_s: float = 0.25,
    breath_s: float = 0.12,
    keep_takes: list[float] | tuple[float, ...] = (),
    retakes: bool = True,
) -> dict:
    """Apply frame-exact tight cuts to a voice track, splice with click-free crossfades, and remap word timestamps.

    Uses `find_tight_cuts()` (energy-refined ASR edges + retake removal + pause trimming) when `words`
    are supplied, falling back cleanly to `trim_long_silences()` when running before ASR / lip-sync.
    """
    src = Path(voice_path)
    dst = Path(dst_wav)
    mono = read_pcm(src, channels=1)[0]
    original_s = round(len(mono) / SR, 3) if len(mono) else 0.0
    if len(mono) == 0:
        write_wav(dst, mono)
        return {
            "file": str(dst), "cuts": [], "words": list(words or ()),
            "original_s": 0.0, "trimmed_s": 0.0, "removed_s": 0.0,
        }

    word_list = [dict(w) for w in (words or ()) if isinstance(w, dict)]
    cuts = (
        find_tight_cuts(mono, word_list, fps=fps, max_pause_s=max_pause_s, breath_s=breath_s, keep_takes=keep_takes, retakes=retakes)
        if word_list
        else trim_long_silences(mono, fps=fps, max_pause_s=max_pause_s, breath_s=breath_s)
    )
    if not cuts:
        write_wav(dst, mono)
        return {
            "file": str(dst), "cuts": [], "words": word_list,
            "original_s": original_s, "trimmed_s": original_s, "removed_s": 0.0,
        }

    total_frames = sum(int(c["frames"]) for c in cuts)
    total_samples = max(1, int(round(total_frames / fps * SR)))
    spliced = np.zeros(total_samples, dtype=np.float64)
    fade_s = min(FADE_S, 0.008)

    remapped_words: list[dict] = []
    for seg in cuts:
        i0 = max(0, min(len(mono), int(round(float(seg["src_in"]) * SR))))
        i1 = max(i0, min(len(mono), int(round(float(seg["src_out"]) * SR))))
        chunk = mono[i0:i1].copy()
        if len(chunk) > 4:
            chunk = _apply_raised_cosine_fades(chunk, fade_in_s=fade_s, fade_out_s=fade_s, sr=SR)
        put(spliced[np.newaxis, :], chunk, float(seg["at"]))

        if word_list and "words" in seg:
            w0, w1 = int(seg["words"][0]), int(seg["words"][1])
            offset = float(seg["at"]) - float(seg["src_in"])
            for w in word_list[w0 : w1 + 1]:
                remapped_words.append({
                    **w,
                    "start": round(max(0.0, float(w["start"]) + offset), 3),
                    "end": round(max(0.0, float(w["end"]) + offset), 3),
                })

    write_wav(dst, spliced)
    trimmed_s = round(len(spliced) / SR, 3)
    return {
        "file": str(dst),
        "cuts": cuts,
        "words": remapped_words if word_list else [],
        "retakes": find_retakes(word_list, keep_takes) if word_list and retakes else [],
        "original_s": original_s,
        "trimmed_s": trimmed_s,
        "removed_s": round(max(0.0, original_s - trimmed_s), 3),
    }


def spread(src: Path, dst_wav: Path, cuts: list[dict]) -> float:
    """A sound at new seconds: each stretch of it (`src_in` to `src_out`) starts `at` its place, and between two of them it is
    silent. Gives how long the new file is."""
    pcm = read_pcm(Path(src), channels=2)
    laid = np.zeros((2, max(1, int(round(max(c["at"] + c["src_out"] - c["src_in"] for c in cuts) * SR)))), dtype=np.float64)
    for n, cut in enumerate(cuts):
        piece = pcm[:, int(round(cut["src_in"] * SR)):int(round(cut["src_out"] * SR))]
        if piece.shape[1] > 4:
            put(laid, _apply_cue_fades(piece, fade_in_s=FADE_S if n else 0.0, fade_out_s=FADE_S if n < len(cuts) - 1 else 0.0, sr=SR), cut["at"])
    write_wav(Path(dst_wav), laid)
    return laid.shape[1] / SR


def _keep_ranges(segments: list[dict], crossfade_s: float) -> list[dict]:
    """The keep-ranges `[{source, src_in/in_s, src_out/out_s}]` one after another, each with its place `at` in the film."""
    if not segments:
        raise ValueError("trim_media_segments requires at least one keep-range segment")
    cuts: list[dict] = []
    at_s = 0.0
    for seg in segments:
        src = Path(seg["source"])
        if not src.is_file():
            raise FileNotFoundError(f"trim source not found: {src}")
        s_in = float(seg.get("src_in", seg.get("in_s", 0.0)))
        s_out = float(seg.get("src_out", seg.get("out_s", 0.0)))
        if s_out <= s_in:
            raise ValueError(f"trim segment out_s ({s_out}) must be greater than in_s ({s_in})")
        cuts.append({
            "source": str(src),
            "src_in": round(s_in, 4),
            "src_out": round(s_out, 4),
            "at": round(at_s, 4),
            "duration_s": round(s_out - s_in, 4),
            "crossfade_s": max(0.0, float(seg.get("crossfade_s", crossfade_s))),
        })
        at_s += s_out - s_in
    return cuts


def splice_audio(segments: list[dict], dst_wav: Path, *, crossfade_s: float = 0.015) -> dict:
    """The sound of the keep-ranges alone, spliced sample-accurately at 48 kHz stereo with click-free fades."""
    cuts = _keep_ranges(segments, crossfade_s)
    total_s = cuts[-1]["at"] + cuts[-1]["duration_s"]
    spliced_audio = np.zeros((2, max(1, int(round(total_s * SR)))), dtype=np.float64)
    pcm_cache: dict[str, np.ndarray] = {}
    has_audio = False

    for idx, cut in enumerate(cuts):
        key = cut["source"]
        if key not in pcm_cache:
            try:
                pcm_cache[key] = read_pcm(Path(key), channels=2)
            except Exception:
                pcm_cache[key] = np.zeros((2, 0), dtype=np.float64)
        pcm = pcm_cache[key]
        if pcm.shape[1] == 0:
            continue
        has_audio = True
        i0 = max(0, min(pcm.shape[1], int(round(cut["src_in"] * SR))))
        i1 = max(i0, min(pcm.shape[1], int(round(cut["src_out"] * SR))))
        chunk = pcm[:, i0:i1].copy()
        if chunk.shape[1] > 4:
            xf = min(cut["crossfade_s"], cut["duration_s"] * 0.25)
            fi = xf if idx > 0 else min(0.005, xf)
            fo = xf if idx < len(cuts) - 1 else min(0.005, xf)
            chunk = _apply_cue_fades(chunk, fade_in_s=fi, fade_out_s=fo, sr=SR)
        put(spliced_audio, chunk, cut["at"])

    out = Path(dst_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    write_wav(out, spliced_audio)
    return {"file": str(out), "has_audio": has_audio, "cuts": cuts, "duration_s": round(total_s, 3)}


def trim_media_segments(
    segments: list[dict],
    dst_mp4: Path,
    *,
    dst_wav: Path | None = None,
    crossfade_s: float = 0.015,
    fps: int = 30,
    frame: tuple[int, int] | None = None,
    lift: dict[str, float] | None = None,
) -> dict:
    """Cut real video + native audio keep-ranges `[{source, src_in/in_s, src_out/out_s}]` with
    short raised-cosine room-tone crossfades at every join.

    The sound is spliced sample-accurately (`splice_audio`). The picture gets the same length in
    whole frames, counted from the start of the film and not range by range, so that a phone clip
    at 29.97 fps with sixty cuts still ends on the last word. Ranges that run forward through one
    file are read in a single pass over it. `frame` is the size of the film: a clip that is much larger is made
    smaller, and files of different sizes are each cropped to fill it. An HDR clip becomes SDR (`adapters.footage`).
    `lift` names the files whose picture moves up, each with the share of its height.
    """
    dst_video = Path(dst_mp4)
    dst_video.parent.mkdir(parents=True, exist_ok=True)
    audio_out = Path(dst_wav) if dst_wav is not None else dst_video.with_suffix(".wav")
    sound = splice_audio(segments, audio_out, crossfade_s=crossfade_s)
    cuts, rate = sound["cuts"], max(1, int(fps))

    frames: list[tuple[int, int]] = []   # the first frame of each range in its file, and how many it gives
    for cut in cuts:
        first = int(round(cut["src_in"] * rate))
        count = int(round((cut["at"] + cut["duration_s"]) * rate)) - int(round(cut["at"] * rate))
        frames.append((first, count))
    one_pass = len({c["source"] for c in cuts}) == 1 and all(
        a + n <= b for (a, n), (b, _) in zip(frames, frames[1:])
    )
    steady = f"fps={rate}:start_time=0"
    cmd: list[str] = ["-y", "-v", "error"]
    if one_pass:
        cmd += ["-i", cuts[0]["source"]]
        keep = "+".join(f"between(n,{a},{a + n - 1})" for a, n in frames if n > 0)
        looks = [*footage.ready(Path(cuts[0]["source"]), frame), "format=yuv420p"]
        if (share := (lift or {}).get(cuts[0]["source"])):
            looks += [footage.lifted(footage.kept_size(Path(cuts[0]["source"]), frame), share, "0")]
        graph = f"[0:v]{steady},select='{keep}',setpts=N/({rate}*TB),{','.join(looks)}[vout]"
        audio_input_idx = 1
    else:
        filter_parts: list[str] = []
        used = [(c, n) for c, (_, n) in zip(cuts, frames) if n > 0]
        clips = {src: footage.shown(Path(src)) for src in dict.fromkeys(c["source"] for c in cuts)}
        sizes = {(clip.get("width"), clip.get("height")) for clip in clips.values()}
        w, h = (n // 2 * 2 for n in (frame or next(((c["width"], c["height"]) for c in clips.values() if c), (0, 0))))
        fit = [f"scale={w}:{h}:force_original_aspect_ratio=increase", f"crop={w}:{h}", "setsar=1"] if len(sizes) > 1 and w else []
        looks = {src: "".join(f",{one}" for one in [*footage.ready(Path(src), frame), *fit, "format=yuv420p"]) for src in clips}
        for idx, (cut, n) in enumerate(used):
            cmd += ["-ss", f"{cut['src_in']:.4f}", "-i", cut["source"]]
            share = (lift or {}).get(cut["source"])
            up = "," + footage.lifted((w, h) if fit else footage.kept_size(Path(cut["source"]), frame), share, str(idx)) if share else ""
            filter_parts.append(f"[{idx}:v]{steady},trim=end_frame={n},setpts=PTS-STARTPTS{looks[cut['source']]}{up}[v{idx}]")
        joined = "".join(f"[v{i}]" for i in range(len(used)))
        graph = ";".join([*filter_parts, f"{joined}concat=n={len(used)}:v=1:a=0,format=yuv420p[vout]"])
        audio_input_idx = len(used)
    cmd += [
        "-i", str(audio_out),
        "-filter_complex", graph,
        "-map", "[vout]",
        "-map", f"{audio_input_idx}:a",
        "-r", str(rate),
        "-map_metadata", "-1", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", str(SR),
        str(dst_video),   # no `-shortest`: it holds the whole picture back in memory until the sound ends
    ]
    _run_ffmpeg(cmd)
    return {
        "file": str(dst_video),
        "audio_file": str(audio_out),
        "has_audio": sound["has_audio"],
        "cuts": cuts,
        "duration_s": sound["duration_s"],
    }


def probe_audio_stream(path: Path) -> dict | None:
    """Probe a media file via `_run_ffprobe` for a valid audio stream.

    Returns `{codec_name, channels, sample_rate, duration_s}` or `None` when missing, unreadable,
    or lacking a valid audio stream.
    """
    target = Path(path)
    if not target.is_file():
        return None
    try:
        proc = _run_ffprobe([
            "-v", "error",
            "-select_streams", "a:0",
            "-show_entries", "stream=codec_type,codec_name,channels,sample_rate,duration:format=duration",
            "-of", "json",
            str(target),
        ])
        info = json.loads(proc.stdout or "{}")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return None
    if not isinstance(info, dict):
        return None
    streams = [
        s for s in (info.get("streams") or ())
        if isinstance(s, dict) and s.get("codec_type", "audio") == "audio"
    ]
    if not streams:
        return None
    stream = streams[0]
    codec = str(stream.get("codec_name") or "").strip()
    if codec.lower() == "none":
        return None
    raw_ch = stream.get("channels")
    if raw_ch is not None:
        try:
            channels = int(raw_ch)
        except (TypeError, ValueError):
            return None
        if channels <= 0:
            return None
    else:
        channels = 2
    raw_sr = stream.get("sample_rate")
    sample_rate: int | None = None
    if raw_sr is not None:
        try:
            sample_rate = int(float(raw_sr))
        except (TypeError, ValueError):
            sample_rate = None
        if sample_rate is not None and sample_rate <= 0:
            return None
    fmt = info.get("format") if isinstance(info.get("format"), dict) else {}
    dur = _parse_float(stream.get("duration"))
    if dur is None or dur <= 0.0:
        dur = _parse_float(fmt.get("duration"))
    if dur is not None and dur <= 0.0:
        dur = None
    return {
        "codec_name": codec,
        "channels": channels,
        "sample_rate": sample_rate,
        "duration_s": round(dur, 4) if dur is not None else None,
    }


def _apply_raised_cosine_fades(
    samples: np.ndarray,
    *,
    fade_in_s: float = DEFAULT_NATIVE_CROSSFADE_S,
    fade_out_s: float = DEFAULT_NATIVE_CROSSFADE_S,
    sr: int = SR,
) -> np.ndarray:
    """Apply smooth raised-cosine fade-in and fade-out ramps to prevent boundary clicks."""
    out = np.asarray(samples, dtype=np.float64).copy()
    if out.ndim == 1:
        n = out.shape[0]
    elif out.ndim == 2:
        n = out.shape[1]
    else:
        raise ValueError(f"Expected 1D or 2D PCM array, got shape {out.shape}")
    if n < 2:
        return out

    n_in = min(max(0, int(round(float(fade_in_s) * sr))), n // 2)
    n_out = min(max(0, int(round(float(fade_out_s) * sr))), n // 2)
    if n_in > 0:
        ramp_in = 0.5 * (1.0 - np.cos(np.pi * np.arange(n_in, dtype=np.float64) / n_in))
        if out.ndim == 1:
            out[:n_in] *= ramp_in
        else:
            out[:, :n_in] *= ramp_in
    if n_out > 0:
        ramp_out = 0.5 * (1.0 - np.cos(np.pi * np.arange(n_out, dtype=np.float64) / n_out))[::-1]
        if out.ndim == 1:
            out[n - n_out:] *= ramp_out
        else:
            out[:, n - n_out:] *= ramp_out
    return out


def extract_visual_audio_stem(
    visuals: list[dict],
    *,
    duration_s: float,
    media_root: Path | None = None,
    gain_db: float = DEFAULT_NATIVE_GAIN_DB,
    crossfade_s: float = DEFAULT_NATIVE_CROSSFADE_S,
    highpass_hz: float = DEFAULT_NATIVE_HIGHPASS_HZ,
) -> tuple[np.ndarray | None, dict]:
    """Extract and composite timeline-aligned native audio from video visuals with J/L cuts.

    For each non-muted video visual with a valid audio stream (probed via `_run_ffprobe`), decodes
    `[in_s - audio_pre_s, in_s + span + audio_post_s]` (clamped safely to source start/end and
    timeline bounds while keeping frame sync) to 48 kHz stereo float64 PCM with optional high-pass
    filtering, raised-cosine fade-in/fade-out edges (`crossfade_s`, default `0.04 s`), and
    per-visual `audio_gain_db`. Returns `(stereo_pcm_or_None, stats)`.
    """
    total_s = max(0.0, float(duration_s))
    n = max(0, int(round(total_s * SR)))
    stats: dict = {
        "extracted_count": 0,
        "skipped_muted": 0,
        "skipped_silent": 0,
        "skipped_non_video": 0,
        "skipped_missing": 0,
        "skipped_error": 0,
        "segments": [],
    }
    if n == 0 or not visuals:
        return None, stats

    stem = np.zeros((2, n), dtype=np.float64)
    cf = max(0.0, float(crossfade_s))
    hp = max(0.0, float(highpass_hz))
    root = Path(media_root) if media_root is not None else None

    for idx, vis in enumerate(visuals):
        if not isinstance(vis, dict):
            continue
        kind = str(vis.get("kind") or "video").strip().lower()
        if kind in ("image", "still"):
            stats["skipped_non_video"] += 1
            continue
        if vis.get("audio_mute"):
            stats["skipped_muted"] += 1
            continue

        raw_src = vis.get("source") or vis.get("src") or vis.get("file") or vis.get("path")
        if not raw_src:
            stats["skipped_missing"] += 1
            continue
        src_path = Path(raw_src)
        if not src_path.is_absolute() and root is not None:
            src_path = root / src_path
        if not src_path.is_file():
            stats["skipped_missing"] += 1
            continue

        stream_info = probe_audio_stream(src_path)
        if stream_info is None:
            stats["skipped_silent"] += 1
            continue

        vis_start = max(0.0, float(vis.get("start", 0.0)))
        if "end" in vis and vis["end"] is not None:
            vis_end = max(vis_start, float(vis["end"]))
        else:
            vis_end = vis_start + max(0.0, float(vis.get("duration_s", vis.get("seconds", 0.0))))
        span = max(0.0, vis_end - vis_start)
        if span <= 0.0:
            continue

        in_s = max(0.0, float(vis.get("in_s") or 0.0))
        pre_s = max(0.0, float(vis.get("audio_pre_s") or 0.0))
        post_s = max(0.0, float(vis.get("audio_post_s") or 0.0))

        src_start = max(0.0, in_s - pre_s)
        actual_pre = in_s - src_start
        src_end = in_s + span + post_s
        probed_dur = stream_info.get("duration_s")
        if probed_dur is not None and probed_dur > 0.0:
            src_end = min(src_end, float(probed_dur))

        place_at = vis_start - actual_pre
        if place_at < 0.0:
            src_start += -place_at
            place_at = 0.0

        if place_at >= total_s:
            continue
        src_dur = min(src_end - src_start, total_s - place_at)
        if src_dur <= 1e-4:
            continue

        cmd = [
            "-v", "error",
            "-ss", f"{src_start:.4f}",
            "-i", str(src_path),
            "-t", f"{src_dur:.4f}",
            "-vn",
        ]
        if hp > 0.0:
            cmd += ["-af", f"highpass=f={hp:g}:poles=2"]
        cmd += ["-f", "f32le", "-ac", "2", "-ar", str(SR), "-"]

        try:
            proc = _run_ffmpeg(cmd, binary=True)
        except RuntimeError:
            stats["skipped_error"] += 1
            continue

        raw = proc.stdout or b""
        frame_bytes = 2 * 4  # stereo float32
        usable = (len(raw) // frame_bytes) * frame_bytes
        if usable == 0:
            stats["skipped_silent"] += 1
            continue

        seg = np.frombuffer(raw[:usable], dtype=np.float32).reshape(-1, 2).T.astype(np.float64)
        max_samples = int(round(src_dur * SR))
        if seg.shape[1] > max_samples > 0:
            seg = seg[:, :max_samples]
        if seg.shape[1] == 0:
            stats["skipped_silent"] += 1
            continue

        seg = _apply_raised_cosine_fades(seg, fade_in_s=cf, fade_out_s=cf, sr=SR)
        vis_gain_db = float(vis.get("audio_gain_db") or 0.0)
        if vis_gain_db != 0.0:
            seg *= db2lin(vis_gain_db)

        put(stem, seg, place_at)
        stats["extracted_count"] += 1
        stats["segments"].append({
            "id": str(vis.get("id") or f"vis-{idx + 1:02d}"),
            "place_at": round(place_at, 4),
            "src_start": round(src_start, 4),
            "src_dur": round(seg.shape[1] / SR, 4),
            "audio_gain_db": round(vis_gain_db, 3),
        })

    if stats["extracted_count"] == 0:
        return None, stats

    global_gain = float(gain_db)
    if global_gain != 0.0:
        stem *= db2lin(global_gain)
    return stem, stats


LOOP_LOOKS_S = 1.5      # so much of the music on both sides of a jump has to be alike
LOOP_FADE_S = 0.04


def goes_on(pcm: np.ndarray, more_s: float) -> np.ndarray:
    """Music that lasts at least `more_s` longer: it jumps back once, to the place that goes on most alike, so that the beat stays and
    the end comes as it was. What is much too short jumps back several times."""
    hop, side, fade = int(SR * HOP_S), int(LOOP_LOOKS_S / HOP_S), int(LOOP_FADE_S * SR)
    rise = np.sin(np.linspace(0, np.pi / 2, fade))
    while more_s > 1e-3:
        lv = _audio_level_db(pcm.mean(axis=0))
        n, wide = len(lv), 2 * side
        least = min(math.ceil(more_s / HOP_S), n // 2)
        at, back = n * 2 // 3, min(least, n // 2)
        best = 0.0
        for far in range(least, min(least + 4 * side, n - 2 * wide)):
            here, there = (np.lib.stride_tricks.sliding_window_view(one, wide)[::5] for one in (lv[far:], lv[:-far]))
            here, there = (one - one.mean(axis=1, keepdims=True) for one in (here, there))
            alike = (here * there).sum(axis=1) / np.maximum(1e-6, np.sqrt((here ** 2).sum(axis=1) * (there ** 2).sum(axis=1)))
            alike[-side // 5:] = alike[:max(0, n // 3 - far - side) // 5] = 0.0   # not in the first sounds, which open the film, nor in the last, which fade
            if alike[top := int(np.argmax(alike))] > best + 1e-3:     # two bars fit as well as one: the shorter jump, on every computer
                best, at, back = float(alike[top]), far + top * 5 + side, far
        cut, again = at * hop, (at - back) * hop
        joint = pcm[:, cut:cut + fade] * rise[::-1] + pcm[:, again:again + fade] * rise
        pcm = np.concatenate([pcm[:, :cut], joint, pcm[:, again + fade:]], axis=1)
        more_s -= back * HOP_S
    return pcm


RING_N = 8192           # so many samples say which tones ring when music waits


def waits(pcm: np.ndarray, at_s: float, by_s: float) -> np.ndarray:
    """Music that waits at a moment for so many seconds: what sounds there rings on and dies away, with no new stroke, and then
    the music goes on where it stopped. Below zero it leaves out as many seconds before the moment."""
    at, by, fade = int(round(at_s * SR)), int(round(by_s * SR)), int(LOOP_FADE_S * SR)
    if by == 0 or not RING_N < at < pcm.shape[1] - fade or at + by < fade:
        return pcm if by <= 0 or at < pcm.shape[1] - fade else np.concatenate([pcm, np.zeros((pcm.shape[0], by))], axis=1)
    fall = np.cos(np.linspace(0, np.pi / 2, fade))
    if by < 0:
        joint = pcm[:, at + by:at + by + fade] * fall + pcm[:, at:at + fade] * fall[::-1]
        return np.concatenate([pcm[:, :at + by], joint, pcm[:, at + fade:]], axis=1)
    window, hop, chance = np.hanning(RING_N), RING_N // 4, np.random.default_rng(1)     # always the same chance, so the same film sounds the same
    before = pcm[:, at - RING_N:at]
    tones, ring = np.abs(np.fft.rfft(before * window, axis=1)), np.zeros((pcm.shape[0], by + fade + 2 * RING_N))
    for start in range(0, by + fade + RING_N, hop):
        phase = np.exp(2j * np.pi * chance.random(tones.shape[1]))
        ring[:, start:start + RING_N] += np.fft.irfft(tones * phase, RING_N, axis=1) * window
    ring = ring[:, RING_N:RING_N + by + fade]
    ring *= np.sqrt((before[:, -RING_N // 4:] ** 2).mean() / max(1e-12, (ring ** 2).mean())) * 10.0 ** (-9.0 / 20.0 * np.arange(ring.shape[1]) / SR)     # nine decibels a second
    ring[:, :fade] = ring[:, :fade] * fall[::-1] + pcm[:, at:at + fade] * fall
    ring[:, by:] = ring[:, by:] * fall + pcm[:, at:at + fade] * fall[::-1]
    return np.concatenate([pcm[:, :at], ring, pcm[:, at + fade:]], axis=1)


def _apply_cue_fades(
    samples: np.ndarray,
    *,
    fade_in_s: float = 0.0,
    fade_out_s: float = 0.0,
    sr: int = SR,
) -> np.ndarray:
    """Apply smooth raised-cosine fade-in and fade-out ramps to a music cue without truncating asymmetric fades."""
    out = np.asarray(samples, dtype=np.float64).copy()
    if out.ndim == 1:
        n = out.shape[0]
    elif out.ndim == 2:
        n = out.shape[1]
    else:
        raise ValueError(f"Expected 1D or 2D PCM array, got shape {out.shape}")
    if n < 2:
        return out

    n_in = min(max(0, int(round(float(fade_in_s) * sr))), n)
    n_out = min(max(0, int(round(float(fade_out_s) * sr))), n)
    if n_in + n_out > n and (n_in + n_out) > 0:
        scale = n / float(n_in + n_out)
        n_in = int(math.floor(n_in * scale))
        n_out = max(0, n - n_in)

    if n_in > 0:
        ramp_in = 0.5 * (1.0 - np.cos(np.pi * np.arange(n_in, dtype=np.float64) / n_in))
        if out.ndim == 1:
            out[:n_in] *= ramp_in
        else:
            out[:, :n_in] *= ramp_in
    if n_out > 0:
        ramp_out = 0.5 * (1.0 - np.cos(np.pi * np.arange(n_out, dtype=np.float64) / n_out))[::-1]
        if out.ndim == 1:
            out[n - n_out:] *= ramp_out
        else:
            out[:, n - n_out:] *= ramp_out
    return out


def render_music_cues(
    cues: list[dict],
    *,
    duration_s: float,
    media_root: Path | None = None,
    clean_bed: bool = False,
    work_dir: Path | None = None,
) -> tuple[np.ndarray | None, dict]:
    """Render an ordered list of music cues onto a stereo 48 kHz float64 timeline stem.

    Each cue supports `{file|pcm, from_s, at_s, duration_s, gain_db, fade_in_s, fade_out_s}`.
    Overlapping cues crossfade naturally by summing their faded segments. Returns `(stem_or_None, stats)`.
    """
    total_s = max(0.0, float(duration_s))
    n = max(0, int(round(total_s * SR)))
    stats: dict = {
        "rendered_count": 0,
        "skipped_missing": 0,
        "skipped_empty": 0,
        "cues": [],
    }
    if n == 0 or not cues:
        return None, stats

    stem = np.zeros((2, n), dtype=np.float64)
    root = Path(media_root) if media_root is not None else None
    decoded_cache: dict[Path, np.ndarray] = {}
    scratch = Path(work_dir) if work_dir is not None else None

    for idx, cue in enumerate(cues):
        if not isinstance(cue, dict):
            continue
        if cue.get("pcm") is not None:
            src_pcm = _to_stereo(cue["pcm"])
        else:
            raw_file = cue.get("file") or cue.get("source") or cue.get("path")
            if not raw_file:
                stats["skipped_missing"] += 1
                continue
            src_path = Path(raw_file)
            if not src_path.is_absolute() and root is not None:
                src_path = root / src_path
            if not src_path.is_file():
                stats["skipped_missing"] += 1
                continue
            key = src_path.resolve()
            if key not in decoded_cache:
                if clean_bed and scratch is not None:
                    scratch.mkdir(parents=True, exist_ok=True)
                    cleaned = scratch / f"cue-bed-{len(decoded_cache)}.wav"
                    loudnorm(src_path, cleaned, target=BED_LUFS, pre=BED_EQ)
                    decoded_cache[key] = read_pcm(cleaned, channels=2)
                else:
                    decoded_cache[key] = read_pcm(src_path, channels=2)
            src_pcm = decoded_cache[key]

        if src_pcm.shape[1] == 0:
            stats["skipped_empty"] += 1
            continue

        from_s = max(0.0, float(cue.get("from_s") or 0.0))
        at_s = max(0.0, float(cue.get("at_s") or 0.0))
        at_idx = int(round(at_s * SR))
        if at_idx >= n:
            stats["skipped_empty"] += 1
            continue

        start_idx = int(round(from_s * SR))
        if start_idx >= src_pcm.shape[1]:
            stats["skipped_empty"] += 1
            continue

        remaining_tl = n - at_idx
        raw_dur = cue.get("duration_s")
        if raw_dur is not None:
            want_samples = min(max(0, int(round(float(raw_dur) * SR))), remaining_tl)
        else:
            want_samples = remaining_tl
        end_idx = min(src_pcm.shape[1], start_idx + want_samples)
        if end_idx <= start_idx:
            stats["skipped_empty"] += 1
            continue

        seg = src_pcm[:, start_idx:end_idx].copy()
        gain_db = float(cue.get("gain_db") or 0.0)
        if gain_db != 0.0:
            seg *= db2lin(gain_db)

        fade_in_s = max(0.0, float(cue.get("fade_in_s") or 0.0))
        fade_out_s = max(0.0, float(cue.get("fade_out_s") or 0.0))
        if fade_in_s > 0.0 or fade_out_s > 0.0:
            seg = _apply_cue_fades(seg, fade_in_s=fade_in_s, fade_out_s=fade_out_s, sr=SR)

        put(stem, seg, at_s)
        stats["rendered_count"] += 1
        stats["cues"].append({
            "index": idx,
            "from_s": round(from_s, 4),
            "at_s": round(at_s, 4),
            "duration_s": round(seg.shape[1] / SR, 4),
            "gain_db": round(gain_db, 3),
            "fade_in_s": round(fade_in_s, 4),
            "fade_out_s": round(fade_out_s, 4),
        })

    if stats["rendered_count"] == 0:
        return None, stats
    return stem, stats


def automation_gain_curve(
    n_samples: int,
    windows: list[dict] | None,
    *,
    stem: str,
    sr: int = SR,
) -> tuple[np.ndarray, int]:
    """Compute a per-sample linear gain curve for all `mix_automation` windows targeting `stem`.

    Each window `{stem, start_s, end_s, attack_s, release_s, gain_db}` applies a smooth
    raised-cosine attack -> flat hold -> raised-cosine release curve in dB inside `[start_s, end_s]`.
    Returns `(linear_gain_1d, applied_window_count)`.
    """
    n = max(0, int(n_samples))
    if n == 0 or not windows:
        return np.ones(n, dtype=np.float64), 0

    target = str(stem or "").strip().lower()
    db_curve = np.zeros(n, dtype=np.float64)
    applied = 0
    total_s = n / float(sr)

    for win in windows:
        if not isinstance(win, dict):
            continue
        if str(win.get("stem") or "").strip().lower() != target:
            continue
        start_s = float(win.get("start_s", 0.0))
        end_s = float(win.get("end_s", 0.0))
        if end_s <= start_s or end_s <= 0.0 or start_s >= total_s:
            continue

        span = end_s - start_s
        attack_s = max(0.0, float(win.get("attack_s", DEFAULT_AUTOMATION_ATTACK_S)))
        release_s = max(0.0, float(win.get("release_s", DEFAULT_AUTOMATION_RELEASE_S)))
        if attack_s + release_s > span and (attack_s + release_s) > 0.0:
            scale = span / (attack_s + release_s)
            attack_s *= scale
            release_s *= scale
        gain_db = float(win.get("gain_db", 0.0))

        i0 = max(0, int(math.floor(start_s * sr)))
        i1 = min(n, int(math.ceil(end_s * sr)))
        if i1 <= i0:
            continue

        t = np.arange(i0, i1, dtype=np.float64) / float(sr)
        w = np.zeros(i1 - i0, dtype=np.float64)

        hold_start = start_s + attack_s
        hold_end = end_s - release_s

        if attack_s > 0.0:
            m_att = (t >= start_s) & (t < hold_start)
            if m_att.any():
                w[m_att] = 0.5 * (1.0 - np.cos(np.pi * (t[m_att] - start_s) / attack_s))
        m_hold = (t >= hold_start) & (t <= hold_end)
        if m_hold.any():
            w[m_hold] = 1.0
        if release_s > 0.0:
            m_rel = (t > hold_end) & (t <= end_s)
            if m_rel.any():
                w[m_rel] = 0.5 * (1.0 + np.cos(np.pi * (t[m_rel] - hold_end) / release_s))

        db_curve[i0:i1] += w * gain_db
        applied += 1

    if applied == 0:
        return np.ones(n, dtype=np.float64), 0
    return np.power(10.0, db_curve / 20.0), applied


def apply_mix_automation(
    samples: np.ndarray,
    windows: list[dict] | None,
    *,
    stem: str,
    sr: int = SR,
) -> tuple[np.ndarray, int]:
    """Apply `mix_automation` gain envelopes targeting `stem` to 1D or 2D PCM samples."""
    arr = np.asarray(samples, dtype=np.float64)
    n = arr.shape[0] if arr.ndim == 1 else arr.shape[1]
    curve, applied = automation_gain_curve(n, windows, stem=stem, sr=sr)
    if applied == 0:
        return arr.copy(), 0
    return (arr * curve, applied)


def mix_tracks(
    voice: np.ndarray | None,
    *,
    music: np.ndarray | None = None,
    music_cues: list[dict] | None = None,
    mix_automation: list[dict] | None = None,
    sfx: list[tuple] = (),
    native_pcm: np.ndarray | None = None,
    duration_s: float,
    duck_db: float = DEFAULT_DUCK_DB,
    native_duck_db: float = DEFAULT_NATIVE_DUCK_DB,
    native_gain_db: float = DEFAULT_NATIVE_GAIN_DB,
    music_gain_db: float = -8.0,
    hook_end_s: float | None = None,
    music_drop_s: float | None = None,
    music_in_s: float = 0.0,
) -> tuple[np.ndarray, dict]:
    """Mix voice + native clip audio + ducked music bed (single track or multi-cue) + room-unified SFX.

    Enforces deterministic three-tier mix priority:
    1. Voice (highest priority, unducked).
    2. Native clip foley/ambience & SFX (moderately ducked by `native_duck_db` / `FX_DUCK_DB` under voice).
    3. Music bed (ducks deepest by `duck_db` under voice, and gently under active SFX and native foley).

    Applies optional `mix_automation` smooth attack/hold/release gain envelopes to the targeted stem
    (`voice`, `sfx`, `native`, `music`) prior to final summing and loudness normalization.
    """
    n = max(0, int(round(float(duration_s) * SR)))
    if n == 0:
        empty = np.zeros((2, 0), dtype=np.float64)
        return empty, {
            "bed_below_voice_db": None,
            "native_below_voice_db": None,
            "peak_db": -120.0,
            "duration_s": 0.0,
            "music_offset_s": None,
            "music_cues_mixed": 0,
            "automation_windows_applied": 0,
            "sfx_count": 0,
            "has_native": False,
        }

    auto_windows = list(mix_automation or ())
    auto_applied = 0

    # Tier 1: Voice
    voice_stem = _fit(_to_stereo(voice), n) if voice is not None else np.zeros((2, n), dtype=np.float64)
    if voice is not None and auto_windows:
        voice_stem, cnt = apply_mix_automation(voice_stem, auto_windows, stem="voice", sr=SR)
        auto_applied += cnt
    voice_env = envelope(voice_stem) if voice is not None else np.zeros(n, dtype=np.float64)

    # Tier 2a: SFX (room-unified, moderately ducked under voice)
    sfx_list = list(sfx or ())
    fx_stem = np.zeros((2, n), dtype=np.float64)
    for item in sfx_list:
        clip, at_s = item[0], float(item[1])
        clip_stereo = _to_stereo(clip)
        if len(item) >= 3 and item[2] is not None:
            clip_stereo = clip_stereo * db2lin(float(item[2]))
        put(fx_stem, clip_stereo, at_s)
    if sfx_list:
        fx_stem = space(fx_stem, wet_db=FX_ROOM_DB)
        if auto_windows:
            fx_stem, cnt = apply_mix_automation(fx_stem, auto_windows, stem="sfx", sr=SR)
            auto_applied += cnt
        if voice is not None:
            fx_stem *= 1.0 - voice_env * (1.0 - db2lin(FX_DUCK_DB))

    # Tier 2b: Native video clip foley/ambience (moderately ducked under voice)
    native_stem = np.zeros((2, n), dtype=np.float64)
    native_env = np.zeros(n, dtype=np.float64)
    if native_pcm is not None:
        native_stem = _fit(_to_stereo(native_pcm), n) * db2lin(native_gain_db)
        if auto_windows:
            native_stem, cnt = apply_mix_automation(native_stem, auto_windows, stem="native", sr=SR)
            auto_applied += cnt
        if voice is not None:
            native_stem *= 1.0 - voice_env * (1.0 - db2lin(native_duck_db))
        native_env = envelope(native_stem)

    # Tier 3: Music bed (multi-cue `music_cues` or legacy single-track `music`)
    music_stem = np.zeros((2, n), dtype=np.float64)
    music_offset_s: float | None = None
    music_cues_mixed = 0
    has_music = False

    if music_cues:
        cued_stem, cue_stats = render_music_cues(music_cues, duration_s=float(duration_s))
        if cued_stem is not None:
            music_stem = cued_stem * db2lin(music_gain_db)
            music_cues_mixed = int(cue_stats["rendered_count"])
            has_music = True
    elif music is not None:
        music_raw = _to_stereo(music) * db2lin(music_gain_db)
        if hook_end_s is not None and music_drop_s is not None:
            music_offset_s = float(hook_end_s) - float(music_drop_s)
        else:
            music_offset_s = -max(0.0, float(music_in_s))
        put(music_stem, music_raw, music_offset_s)

        t = np.arange(n, dtype=np.float64) / SR
        start = max(0.0, music_offset_s)
        fade_in_s = min(0.05 if music_drop_s is not None else 0.15, max(0.01, duration_s * 0.05))
        fade_out_s = min(1.2 if duration_s >= 6.0 else duration_s * 0.1, max(0.01, duration_s * 0.2))
        fade = np.clip((t - start) / fade_in_s, 0.0, 1.0) * np.clip((duration_s - t) / fade_out_s, 0.0, 1.0)
        music_stem *= fade
        has_music = True

    if has_music:
        if auto_windows:
            music_stem, cnt = apply_mix_automation(music_stem, auto_windows, stem="music", sr=SR)
            auto_applied += cnt
        if voice is not None:
            music_stem *= 1.0 - voice_env * (1.0 - db2lin(duck_db))
        if sfx_list:
            music_stem *= 1.0 - envelope(fx_stem) * (1.0 - db2lin(BED_FX_DUCK_DB))
        if native_pcm is not None:
            non_voice = (1.0 - voice_env) if voice is not None else 1.0
            music_stem *= 1.0 - (native_env * non_voice) * (1.0 - db2lin(BED_NATIVE_DUCK_DB))

    mixed = voice_stem + native_stem + music_stem + fx_stem
    peak_lin = float(np.max(np.abs(mixed)))
    ceiling = db2lin(DEFAULT_TRUE_PEAK_DB)
    if peak_lin > 1.0:
        mixed = mixed * (ceiling / peak_lin)
        peak_lin = float(np.max(np.abs(mixed)))

    peak_db = round(float(20.0 * np.log10(peak_lin)), 2) if peak_lin > 1e-12 else -120.0
    bed_below = measure_bed_below_voice(voice_stem, music_stem) if (voice is not None and has_music) else None
    native_below = measure_bed_below_voice(voice_stem, native_stem) if (voice is not None and native_pcm is not None) else None

    stats = {
        "bed_below_voice_db": bed_below,
        "native_below_voice_db": native_below,
        "peak_db": peak_db,
        "duration_s": round(n / SR, 4),
        "music_offset_s": round(music_offset_s, 4) if music_offset_s is not None else None,
        "music_cues_mixed": music_cues_mixed,
        "automation_windows_applied": auto_applied,
        "sfx_count": len(sfx_list),
        "has_native": native_pcm is not None,
    }
    return mixed, stats


def transcode_wav(src: Path, dst: Path, *, channels: int = 1, speed: float = 1.0) -> Path:
    """Transcode any audio/video file to 48 kHz 16-bit PCM WAV via `_run_ffmpeg`. The container is named, not
    guessed from `dst`'s suffix: a job collects into a `.part` file, and ffmpeg knows no format by that suffix."""
    dst_path = Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg([
        "-y", "-v", "error", "-i", str(src), "-vn",
        *(["-af", f"atempo={float(speed):g}"] if speed != 1.0 else []),
        "-ac", str(channels), "-ar", str(SR), "-c:a", "pcm_s16le", "-f", "wav", str(dst_path),
    ])
    return dst_path


def slice_wav(src: Path, dst: Path, *, start_s: float, duration_s: float, channels: int = 2) -> Path:
    """Extract a time window `[start_s, start_s + duration_s]` from an audio file as 48 kHz WAV."""
    dst_path = Path(dst)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg([
        "-y", "-v", "error",
        "-ss", f"{max(0.0, float(start_s)):.3f}",
        "-t", f"{max(0.05, float(duration_s)):.3f}",
        "-i", str(src), "-vn",
        "-ac", str(channels), "-ar", str(SR), "-c:a", "pcm_s16le", str(dst_path),
    ])
    return dst_path


def probe_duration(path: Path) -> float | None:
    """Return audio/media duration in seconds (stdlib `wave` for WAV, `ffprobe` otherwise)."""
    target = Path(path)
    if not target.is_file():
        return None
    try:
        head = target.read_bytes()[:12]
        if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
            with wave.open(str(target), "rb") as w:
                rate = w.getframerate()
                if rate > 0:
                    return round(w.getnframes() / rate, 3)
    except (OSError, wave.Error):
        pass
    try:
        proc = _run_ffprobe(
            ["-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(target)],
            timeout=30,
        )
        if proc.stdout.strip():
            val = float(proc.stdout.strip())
            if math.isfinite(val) and val > 0:
                return round(val, 3)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    return None


def _apply_true_peak_limiter(
    samples: np.ndarray,
    *,
    ceiling_db: float = DEFAULT_TRUE_PEAK_DB,
    sr: int = SR,
) -> np.ndarray:
    """Transparent lookahead true-peak ceiling limiter leaving passages below `ceiling_db` untouched."""
    arr = _to_stereo(samples)
    n = arr.shape[1]
    if n == 0:
        return arr
    ceil_lin = db2lin(float(ceiling_db))
    peak_env = np.max(np.abs(arr), axis=0)
    if float(np.max(peak_env)) <= ceil_lin:
        return arr.copy()

    inst_gain = np.where(peak_env > ceil_lin, ceil_lin / np.maximum(peak_env, 1e-12), 1.0)
    hop = max(1, int(round(0.005 * sr)))  # 5 ms blocks
    n_blocks = max(1, (n + hop - 1) // hop)
    padded = np.pad(inst_gain, (0, n_blocks * hop - n), constant_values=1.0)
    blk_min = padded.reshape(n_blocks, hop).min(axis=1)
    # 1-block lookahead so attack catches peak cleanly without hard clipping
    if n_blocks > 1:
        blk_min[:-1] = np.minimum(blk_min[:-1], blk_min[1:])
    kr = math.exp(-hop / (0.05 * sr))  # 50 ms smooth release
    smooth_blk = np.ones(n_blocks, dtype=np.float64)
    g = 1.0
    for i, target_g in enumerate(blk_min):
        g = float(target_g) if target_g < g else kr * g + (1.0 - kr) * float(target_g)
        smooth_blk[i] = g
    smooth_gain = np.minimum(np.repeat(smooth_blk, hop)[:n], inst_gain)
    return np.clip(arr * smooth_gain, -ceil_lin, ceil_lin)


def _converge_loudness(
    out: Path,
    *,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    ceiling_db: float = DEFAULT_TRUE_PEAK_DB,
    tol_lu: float = 1.0,
    max_iters: int = 3,
) -> tuple[dict, bool]:
    """Verify mastered WAV against `target_lufs` / `ceiling_db` and iteratively correct if off-target.

    Two-pass linear `loudnorm` can undershoot on wide-LRA or transient-heavy tracks (e.g. landing
    at -18.6 LUFS against -14.0 LUFS to respect -2.0 dBTP linearly). When integrated loudness misses
    target by more than `tol_lu` (or true peak exceeds `-1.5 dBTP`), applies makeup linear gain
    through the 5 ms lookahead true-peak limiter and re-measures until within tolerance.
    """
    measured = measure_loudness(out)
    corrected = False
    for _ in range(max_iters):
        cur_i = measured.get("integrated_lufs")
        cur_tp = measured.get("true_peak_db")
        if cur_i is None or not math.isfinite(float(cur_i)):
            break
        i_err = float(target_lufs) - float(cur_i)
        tp_over = cur_tp is not None and math.isfinite(float(cur_tp)) and float(cur_tp) > -1.5
        if abs(i_err) <= tol_lu and not tp_over:
            break
        try:
            pcm = read_pcm(out, channels=2)
        except (OSError, RuntimeError, ValueError):
            break
        if pcm.size == 0 or float(np.max(np.abs(pcm))) < 1e-6:
            break
        gain_db = max(-18.0, min(18.0, i_err))
        limited = _apply_true_peak_limiter(pcm * db2lin(gain_db), ceiling_db=ceiling_db, sr=SR)
        write_wav(out, limited)
        corrected = True
        try:
            measured = measure_loudness(out)
        except (OSError, RuntimeError, ValueError):
            break
    return measured, corrected


def _one_gain_holds(raw_mix: Path, target_lufs: float) -> bool:
    """Whether a film without a voice keeps its quiet and its loud parts only with one gain for all of it. `loudnorm` does that
    itself while no peak comes over the ceiling. When one would, it levels second by second and says nothing: a music bed
    with effects went from 4.4 LU between quiet and loud to 1.7. Up to `LIMITED_DB` over the ceiling the limiter takes the
    peaks alone. Above that it would be heard."""
    try:
        found = measure_loudness(raw_mix)
    except (OSError, RuntimeError, ValueError):
        return False
    loud, peak = found.get("integrated_lufs"), found.get("true_peak_db")
    if loud is None or peak is None or not (math.isfinite(loud) and math.isfinite(peak)):
        return False
    return 0.0 < peak + (target_lufs - loud) - DEFAULT_TRUE_PEAK_DB <= LIMITED_DB


def _master_linear_gain(
    mixed: np.ndarray,
    raw_mix: Path,
    out: Path,
    *,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    ceiling_db: float = DEFAULT_TRUE_PEAK_DB,
) -> dict:
    """Master a mix with one uniform linear gain + `-2.0 dBTP` ceiling limiter (zero dynamic compression)."""
    try:
        pre = measure_loudness(raw_mix)
    except Exception:
        pre = {"integrated_lufs": None, "true_peak_db": None, "lra": None}
    src_lufs = pre.get("integrated_lufs")
    if src_lufs is None or not math.isfinite(float(src_lufs)):
        rms = float(np.sqrt(np.mean(np.asarray(mixed, dtype=np.float64) ** 2)))
        src_lufs = float(20.0 * np.log10(max(rms, 1e-9)))
    gain_db = round(max(-24.0, min(24.0, float(target_lufs) - float(src_lufs))), 2)
    mastered = _apply_true_peak_limiter(mixed * db2lin(gain_db), ceiling_db=ceiling_db, sr=SR)
    write_wav(out, mastered)
    peak_lin = float(np.max(np.abs(mastered))) if mastered.size else 0.0
    peak_db = round(float(20.0 * np.log10(peak_lin)), 2) if peak_lin > 1e-12 else -120.0
    return {
        "file": str(out),
        "measured_i": round(float(src_lufs) + gain_db, 2),
        "measured_tp": peak_db,
        "measured_lra": pre.get("lra"),
        "target_lufs": float(target_lufs),
        "applied_gain_db": gain_db,
    }


def build_mixdown(
    out_wav: Path,
    *,
    voice_path: Path | None = None,
    music_path: Path | None = None,
    music_cues: list[dict] | None = None,
    mix_automation: list[dict] | None = None,
    sfx_paths: list[tuple] = (),
    native_pcm: np.ndarray | None = None,
    native_visuals: list[dict] | None = None,
    native_audio: dict | None = None,
    media_root: Path | None = None,
    duration_s: float | None = None,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    duck_db: float = DEFAULT_DUCK_DB,
    hook_end_s: float | None = None,
    align_drop: bool = True,
    clean_voice: bool = True,
    work_dir: Path | None = None,
    music_in_s: float = 0.0,
    lra: float | None = None,
    linear_master: bool = False,
    music_more_s: float = 0.0,
    music_waits: Iterable[tuple[float, float]] = (),
) -> dict:
    """Master a complete film audio track: clean voice + native clip audio + ducked music + SFX -> `-14 LUFS` WAV.

    Pipeline:
    1. Voice stem: high-pass gate + speech EQ + two-pass `loudnorm` to `-16 LUFS` (when `clean_voice`).
    2. Native clip audio stem: extracted from `native_visuals` when `native_audio.enabled` is true
       (or supplied directly via `native_pcm`), high-pass filtered with raised-cosine J/L edges,
       and pre-levelled to `-20 LUFS` ONLY when `clean_voice` and a voice stem is present (when
       `voice_pcm is None`, native audio preserves its natural ambient/opening dynamics).
    3. Music bed: multi-cue `music_cues` (per-cue `from_s`, `at_s`, `duration_s`, `gain_db`,
       `fade_in_s`, `fade_out_s`) or legacy single-track `music_path` + `music_in_s` / beat-drop
       alignment, with `BED_EQ` + two-pass `loudnorm` to `-22 LUFS` when `clean_voice`.
    4. Mix stems with three-tier priority (`Voice > Native Foley/SFX > Music Bed`) and optional
       `mix_automation` smooth attack/hold/release gain envelopes in `mix_tracks`.
    5. Final master into `out_wav`:
       - `linear_master=True` -> single linear gain + `-2.0 dBTP` ceiling limiter (`master_mode="linear_gain"`).
       - Otherwise two-pass EBU R128 `loudnorm` to `target_lufs` (-14.0 LUFS, -2.0 dBTP) with `lra`
         defaulting to `11.0` with voice (`"loudnorm_linear"`) or wider `15.0` when `voice_pcm is None`
         (`"loudnorm_wide_lra"`).
       - Without a voice, one gain and the limiter as well when `loudnorm` could not keep the dynamics (`_one_gain_holds`).
    6. Return measured loudness, `master_mode`, and separation telemetry for `video_verify`.
    """
    out = Path(out_wav)
    out.parent.mkdir(parents=True, exist_ok=True)
    owned_scratch = work_dir is None
    scratch = Path(work_dir) if work_dir is not None else out.parent / f".mix-{out.stem}"
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        return _build_mixdown_in_scratch(
            out,
            scratch,
            voice_path=voice_path,
            music_path=music_path,
            music_cues=music_cues,
            mix_automation=mix_automation,
            sfx_paths=sfx_paths,
            native_pcm=native_pcm,
            native_visuals=native_visuals,
            native_audio=native_audio,
            media_root=media_root,
            duration_s=duration_s,
            target_lufs=target_lufs,
            duck_db=duck_db,
            hook_end_s=hook_end_s,
            align_drop=align_drop,
            clean_voice=clean_voice,
            music_in_s=music_in_s,
            lra=lra,
            linear_master=linear_master,
            music_more_s=music_more_s,
            music_waits=music_waits,
        )
    finally:
        if owned_scratch:
            shutil.rmtree(scratch, ignore_errors=True)


def _build_mixdown_in_scratch(
    out: Path,
    scratch: Path,
    *,
    voice_path: Path | None = None,
    music_path: Path | None = None,
    music_cues: list[dict] | None = None,
    mix_automation: list[dict] | None = None,
    sfx_paths: list[tuple] = (),
    native_pcm: np.ndarray | None = None,
    native_visuals: list[dict] | None = None,
    native_audio: dict | None = None,
    media_root: Path | None = None,
    duration_s: float | None = None,
    target_lufs: float = DEFAULT_TARGET_LUFS,
    duck_db: float = DEFAULT_DUCK_DB,
    hook_end_s: float | None = None,
    align_drop: bool = True,
    clean_voice: bool = True,
    music_in_s: float = 0.0,
    lra: float | None = None,
    linear_master: bool = False,
    music_more_s: float = 0.0,
    music_waits: Iterable[tuple[float, float]] = (),
) -> dict:

    voice_pcm: np.ndarray | None = None
    music_pcm: np.ndarray | None = None
    music_drop_s: float | None = None
    prepared_cues: list[dict] = []
    cue_ends: list[float] = []

    if voice_path is not None and Path(voice_path).is_file():
        v_src = Path(voice_path)
        if clean_voice:
            v_clean = scratch / "voice-clean.wav"
            loudnorm(v_src, v_clean, target=VOICE_LUFS, pre=f"{GATE},{VOICE_EQ}")
            voice_pcm = read_pcm(v_clean, channels=2)
        else:
            voice_pcm = read_pcm(v_src, channels=2)

    if music_cues:
        root = Path(media_root) if media_root is not None else None
        cue_cache: dict[Path, np.ndarray] = {}
        for cue in music_cues:
            if not isinstance(cue, dict):
                continue
            if cue.get("pcm") is not None:
                pcm = _to_stereo(cue["pcm"])
            else:
                raw_file = cue.get("file") or cue.get("source") or cue.get("path")
                if not raw_file:
                    continue
                src_path = Path(raw_file)
                if not src_path.is_absolute() and root is not None:
                    src_path = root / src_path
                if not src_path.is_file():
                    continue
                key = src_path.resolve()
                if key not in cue_cache:
                    if clean_voice:
                        c_clean = scratch / f"cue-bed-{len(cue_cache)}.wav"
                        loudnorm(src_path, c_clean, target=BED_LUFS, pre=BED_EQ)
                        cue_cache[key] = read_pcm(c_clean, channels=2)
                    else:
                        cue_cache[key] = read_pcm(src_path, channels=2)
                pcm = cue_cache[key]
            if pcm.shape[1] == 0:
                continue
            prepared_cues.append({**cue, "pcm": pcm})
            at_s = max(0.0, float(cue.get("at_s") or 0.0))
            from_s = max(0.0, float(cue.get("from_s") or 0.0))
            avail_s = max(0.0, pcm.shape[1] / SR - from_s)
            span_s = min(float(cue["duration_s"]), avail_s) if cue.get("duration_s") is not None else avail_s
            cue_ends.append(at_s + span_s)
    elif music_path is not None and Path(music_path).is_file():
        m_src = Path(music_path)
        if clean_voice:
            m_clean = scratch / "bed-clean.wav"
            loudnorm(m_src, m_clean, target=BED_LUFS, pre=BED_EQ)
            music_pcm = read_pcm(m_clean, channels=2)
        else:
            music_pcm = read_pcm(m_src, channels=2)
        if align_drop and not music_in_s and hook_end_s is not None and float(hook_end_s) > 0.0:
            music_drop_s = detect_drop_from_pcm(music_pcm)

    sfx_clips: list[tuple] = []
    for item in sfx_paths or ():
        sfx_file, at_s = item[0], float(item[1])
        if Path(sfx_file).is_file():
            pcm = read_pcm(Path(sfx_file), channels=2)
            # Optional 4th element `max_duration_s` trims long SFX (e.g. typing loops) cleanly
            # with a raised-cosine tail so UI foley never bleeds across shot boundaries.
            max_dur_s = item[3] if len(item) >= 4 else None
            fade_out_s = float(item[4]) if (len(item) >= 5 and item[4] is not None) else 0.04
            max_n = int(round(float(max_dur_s) * SR)) if max_dur_s is not None else pcm.shape[1]
            trimmed = 0 < max_n < pcm.shape[1]
            if trimmed:
                pcm = pcm[:, :max_n]
            # Optional 6th element `from_s`: a hit so close to the start of the film that the sound's lead-in does not fit.
            head_n = int(round(float(item[5]) * SR)) if len(item) >= 6 and item[5] else 0
            if head_n:
                pcm = _apply_cue_fades(pcm[:, head_n:], fade_in_s=0.005, fade_out_s=0.0, sr=SR)
            if trimmed or (len(item) >= 5 and item[4] is not None):
                tail = min(fade_out_s, pcm.shape[1] / SR * 0.45)
                pcm = _apply_cue_fades(pcm, fade_in_s=0.0, fade_out_s=tail, sr=SR)
            if len(item) >= 3 and item[2] is not None:
                sfx_clips.append((pcm, at_s, float(item[2])))
            else:
                sfx_clips.append((pcm, at_s))

    native_cfg = native_audio if isinstance(native_audio, dict) else {}
    native_enabled = bool(native_cfg.get("enabled", native_pcm is not None or bool(native_visuals)))
    if not native_enabled:
        native_pcm = None
    native_gain_db = float(native_cfg.get("gain_db", DEFAULT_NATIVE_GAIN_DB))
    native_duck_db = float(native_cfg.get("duck_under_voice_db", DEFAULT_NATIVE_DUCK_DB))
    native_crossfade_s = float(native_cfg.get("crossfade_s", DEFAULT_NATIVE_CROSSFADE_S))
    native_highpass_hz = float(native_cfg.get("highpass_hz", DEFAULT_NATIVE_HIGHPASS_HZ))

    visual_ends = [
        float(v["end"]) if "end" in v and v["end"] is not None
        else float(v.get("start", 0.0)) + float(v.get("duration_s", v.get("seconds", 0.0)))
        for v in (native_visuals or ())
        if isinstance(v, dict)
    ]
    pre_stem_lengths = [
        arr.shape[1] / SR
        for arr in (voice_pcm, music_pcm, native_pcm)
        if arr is not None and arr.shape[1] > 0
    ]
    total_s = (
        float(duration_s)
        if (duration_s is not None and float(duration_s) > 0.0)
        else max([*pre_stem_lengths, *cue_ends, *visual_ends], default=1.0)
    )

    starts = float(hook_end_s) - music_drop_s if hook_end_s is not None and music_drop_s is not None else -float(music_in_s)
    for at_s, by_s in sorted(music_waits, reverse=True) if music_pcm is not None else ():
        music_pcm = waits(music_pcm, at_s - starts, by_s)
    if music_pcm is not None and music_more_s > 0:   # scenes were made longer: the music goes on with them, and stops where it did when it was short before
        if (short_s := total_s - starts - music_pcm.shape[1] / SR) > 0:
            music_pcm = goes_on(music_pcm, min(short_s, float(music_more_s)))

    native_clips_mixed = 1 if native_pcm is not None else 0
    if native_pcm is None and native_enabled and native_visuals:
        extracted, extract_stats = extract_visual_audio_stem(
            native_visuals,
            duration_s=total_s,
            media_root=media_root,
            gain_db=0.0,
            crossfade_s=native_crossfade_s,
            highpass_hz=native_highpass_hz,
        )
        native_pcm = extracted
        native_clips_mixed = int(extract_stats["extracted_count"])

    # only pre-level native take audio to NATIVE_LUFS (-20 LUFS) when balancing under a voice track;
    # on voice-less films, preserve natural ambient/opening dynamics relative to music instead of pumping room tone.
    if clean_voice and voice_pcm is not None and native_pcm is not None and float(np.max(np.abs(native_pcm))) > 1e-6:
        n_raw = scratch / "native-raw.wav"
        n_clean = scratch / "native-clean.wav"
        write_wav(n_raw, native_pcm)
        try:
            loudnorm(n_raw, n_clean, target=NATIVE_LUFS)
            native_pcm = read_pcm(n_clean, channels=2)
        except RuntimeError:
            pass

    if voice_pcm is None and music_pcm is None and not prepared_cues and not sfx_clips and native_pcm is None:
        raise NoAudioStemsError("build_mixdown requires at least one existing audio stem (voice, music, sfx, or native)")

    # When stems are pre-levelled to VOICE_LUFS (-16), NATIVE_LUFS (-20), and BED_LUFS (-22),
    # `music_gain_db=0.0` keeps bed 6 dB under voice in pauses and ~22 dB under voice while speaking.
    bed_gain = 0.0 if (voice_pcm is not None and clean_voice) else (-8.0 if voice_pcm is not None else 0.0)
    mixed, stats = mix_tracks(
        voice_pcm,
        music=music_pcm,
        music_cues=prepared_cues or None,
        mix_automation=mix_automation,
        sfx=sfx_clips,
        native_pcm=native_pcm,
        duration_s=total_s,
        duck_db=float(duck_db),
        native_duck_db=native_duck_db,
        native_gain_db=native_gain_db,
        music_gain_db=bed_gain,
        hook_end_s=float(hook_end_s) if hook_end_s is not None else None,
        music_drop_s=music_drop_s,
        music_in_s=float(music_in_s),
    )

    raw_mix = scratch / "mix-raw.wav"
    write_wav(raw_mix, mixed)
    if linear_master or (voice_pcm is None and lra is None and _one_gain_holds(raw_mix, float(target_lufs))):
        eff_lra: float | None = None
        master_mode = "linear_gain"
        norm = _master_linear_gain(mixed, raw_mix, out, target_lufs=float(target_lufs), ceiling_db=DEFAULT_TRUE_PEAK_DB)
        applied_gain_db = norm.get("applied_gain_db")
    else:
        eff_lra = float(lra) if lra is not None else (DEFAULT_VOICELESS_LRA if voice_pcm is None else DEFAULT_MASTER_LRA)
        master_mode = "loudnorm_wide_lra" if eff_lra > DEFAULT_MASTER_LRA else "loudnorm_linear"
        norm = loudnorm(raw_mix, out, target=float(target_lufs), lra=eff_lra)
        applied_gain_db = (
            round(float(target_lufs) - float(norm["measured_i"]), 2)
            if norm.get("measured_i") is not None
            else None
        )
    measured, corrected = _converge_loudness(
        out,
        target_lufs=float(target_lufs),
        ceiling_db=DEFAULT_TRUE_PEAK_DB,
    )
    if corrected and not master_mode.endswith("_corrected"):
        master_mode = f"{master_mode}_corrected"
    return {
        "file": str(out),
        "duration_s": round(total_s, 3),
        "target_lufs": float(target_lufs),
        "integrated_lufs": measured["integrated_lufs"] if measured["integrated_lufs"] is not None else norm["measured_i"],
        "true_peak_db": measured["true_peak_db"] if measured["true_peak_db"] is not None else norm["measured_tp"],
        "lra": measured["lra"] if measured["lra"] is not None else norm["measured_lra"],
        "master_mode": master_mode,
        "master_lra": round(eff_lra, 2) if eff_lra is not None else None,
        "applied_gain_db": applied_gain_db,
        "bed_below_voice_db": stats["bed_below_voice_db"],
        "native_below_voice_db": stats["native_below_voice_db"],
        "music_drop_s": music_drop_s,
        "music_offset_s": stats["music_offset_s"],
        "music_cues_mixed": stats["music_cues_mixed"],
        "automation_windows_applied": stats["automation_windows_applied"],
        "has_voice": voice_pcm is not None,
        "has_music": (music_pcm is not None) or bool(stats["music_cues_mixed"]),
        "has_native": native_pcm is not None,
        "native_clips_mixed": native_clips_mixed,
        "sfx_count": stats["sfx_count"],
    }


def _cli(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description="OpenClips audio/media tools helper.")
    ap.add_argument("--ensure-ffmpeg", action="store_true", help="Ensure local ffmpeg/ffprobe binaries are installed")
    ap.add_argument("--bin-dir", default=None, help="Target directory for managed local binaries")
    ap.add_argument("--force-local", action="store_true", help="Install into --bin-dir even if system ffmpeg is on PATH")
    ap.add_argument("--json", action="store_true", help="Print JSON output")
    ap.add_argument("--quiet", action="store_true", help="Suppress human status output")
    args = ap.parse_args(argv)
    if args.ensure_ffmpeg:
        try:
            res = ensure_local_media_tools(
                Path(args.bin_dir) if args.bin_dir else None,
                force_local=args.force_local,
            )
        except Exception as exc:
            res = {"ok": False, "error": str(exc)}
        if args.json:
            print(json.dumps(res))
        elif not args.quiet:
            if res.get("ok"):
                installed = res.get("installed") or []
                if installed:
                    print(f"[OK] Installed local {', '.join(installed)} into {res.get('bin_dir')}")
                else:
                    print(f"[OK] Media tools ready: {res.get('ffmpeg')}")
            else:
                print(f"[WARN] Could not auto-install ffmpeg/ffprobe: {res.get('error')}", file=sys.stderr)
        return 0 if res.get("ok") else 1
    status = tools_status()
    print(json.dumps(status, indent=2))
    return 0 if status.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
