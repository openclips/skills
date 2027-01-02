#!/usr/bin/env bash
set -euo pipefail

# One-command OpenClips installer for Claude Code and OpenAI Codex CLI (macOS / Linux).
# Safe to re-run to repair or upgrade; never touches existing Workspace Accounts, Boards, or Runs.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
#   bash install.sh [--client auto|claude|codex|all|none] [--api-key-stdin] [--source <owner/repo|path>] [--spec <pip-spec>] [--skip-plugin] [--demo] [--dry-run]

OPENCLIPS_VERSION="0.25.2"
HF_VERSION="0.9.75"
MARKETPLACE_SOURCE="${OPENCLIPS_MARKETPLACE_SOURCE:-openclips/skills}"
REPO_URL="${OPENCLIPS_REPO_URL:-https://github.com/openclips/skills.git}"
# An exported variable of this name must not pass the stdin key to installers.
unset API_KEY
API_KEY=""
KEY_STDIN=0
CUSTOM_SPEC="${OPENCLIPS_CORE_SPEC:-}"
CLIENT="auto"
DRY_RUN=0
DEMO=0

usage() {
  cat <<'EOF'
OpenClips One-Command Installer (Claude Code & OpenAI Codex CLI)

Usage:
  curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
  bash install.sh [options]

Options:
  --client <target>    Plugin target: auto (default: any detected claude/codex), claude, codex, all, or none
  --api-key <key>      Save OPENCLIPS_API_KEY for the selected clients (prefer --api-key-stdin)
  --api-key-stdin      Save a key from stdin. An inherited key alone is never persisted.
  --source <source>    Plugin marketplace source (default: openclips/skills)
  --spec <spec>        Override Python package spec (default: openclips-core[mcp]==0.25.2)
  --version <ver>      Override target version (default: 0.25.2)
  --skip-plugin        Alias for --client none (only prepare Python runtime, Workspace, and HyperFrames)
  --demo               Report sign-in for registered clients and verify a free 9-second MP4
                       in a separate demo Workspace (no sign-in or media key required)
  --dry-run            Print planned steps without modifying disk
  -h, --help           Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --client|--api-key|--source|--spec|--version)
      if [[ -z "${2:-}" || "$2" == --* ]]; then
        echo "[openclips] $1 requires a value. See --help." >&2
        exit 2
      fi
      ;;
    --api-key=|--source=|--spec=|--version=)
      echo "[openclips] ${1%=} requires a value. See --help." >&2
      exit 2
      ;;
  esac
  case "$1" in
    --client)
      CLIENT="${2:-}"
      shift 2
      ;;
    --client=*)
      CLIENT="${1#*=}"
      shift
      ;;
    --api-key)
      API_KEY="${2:-}"
      shift 2
      ;;
    --api-key=*)
      API_KEY="${1#*=}"
      shift
      ;;
    --api-key-stdin)
      KEY_STDIN=1
      shift
      ;;
    --source)
      MARKETPLACE_SOURCE="${2:-}"
      shift 2
      ;;
    --source=*)
      MARKETPLACE_SOURCE="${1#*=}"
      shift
      ;;
    --spec)
      CUSTOM_SPEC="$2"
      shift 2
      ;;
    --spec=*)
      CUSTOM_SPEC="${1#*=}"
      shift
      ;;
    --version)
      OPENCLIPS_VERSION="${2:-}"
      shift 2
      ;;
    --version=*)
      OPENCLIPS_VERSION="${1#*=}"
      shift
      ;;
    --skip-plugin)
      CLIENT="none"
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    --demo)
      DEMO=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "[openclips] Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

PACKAGE_SPEC="${CUSTOM_SPEC:-openclips-core[mcp]==${OPENCLIPS_VERSION}}"
if [[ "${PACKAGE_SPEC}" == *.whl && -f "${PACKAGE_SPEC}" ]]; then
  PACKAGE_SPEC="${PACKAGE_SPEC}[mcp]"
fi

case "${CLIENT}" in
  auto|claude|codex|all|none) ;;
  *)
    echo "[openclips] Invalid --client value: ${CLIENT} (expected auto, claude, codex, all, or none)" >&2
    exit 2
    ;;
esac

# Augment PATH with common macOS/Linux user tool locations so GUI shells find existing installs.
if [[ "${OPENCLIPS_NO_PATH_AUGMENT:-0}" != "1" ]]; then
  _append_path_if_dir() {
    local d="$1"
    [[ -d "${d}" ]] || return 0
    case ":${PATH:-}:" in
      *":${d}:"*) ;;
      *) PATH="${PATH:+${PATH}:}${d}" ;;
    esac
  }
  _append_path_if_dir "${HOME:-}/.local/bin"
  _append_path_if_dir "/opt/homebrew/bin"
  _append_path_if_dir "/opt/homebrew/sbin"
  _append_path_if_dir "/usr/local/bin"
  _append_path_if_dir "${HOME:-}/.cargo/bin"
  _append_path_if_dir "${HOME:-}/.volta/bin"
  _append_path_if_dir "${HOME:-}/.asdf/shims"
  _append_path_if_dir "${HOME:-}/.local/share/mise/shims"
  _append_path_if_dir "${HOME:-}/.fnm/aliases/default/bin"
  if [[ -d "${HOME:-}/.nvm/versions/node" ]]; then
    _nvm_latest="$(ls -1d "${HOME}/.nvm/versions/node"/*/bin 2>/dev/null | sort -V | tail -n 1 || true)"
    [[ -n "${_nvm_latest}" ]] && _append_path_if_dir "${_nvm_latest}"
  fi
  export PATH
fi

SHARED_DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/openclips"
SHARED_BIN_DIR="${OPENCLIPS_BIN_DIR:-${SHARED_DATA_DIR}/bin}"
WORKSPACE="${OPENCLIPS_WORKSPACE:-${SHARED_DATA_DIR}/workspace}"
VENV_DIR="${SHARED_DATA_DIR}/venv"
STAMP_FILE="${SHARED_DATA_DIR}/.installed-spec"
HF_STAMP="${SHARED_DATA_DIR}/.hyperframes-${HF_VERSION}-ready"
SHARED_ENV_FILE="${SHARED_DATA_DIR}/.env"
case ":${PATH:-}:" in
  *":${SHARED_BIN_DIR}:"*) ;;
  *) PATH="${SHARED_BIN_DIR}${PATH:+:${PATH}}"; export PATH ;;
esac

_venv_python() {
  if [[ -x "${VENV_DIR}/Scripts/python.exe" ]]; then
    echo "${VENV_DIR}/Scripts/python.exe"
  else
    echo "${VENV_DIR}/bin/python"
  fi
}

_find_python312() {
  local cand=""
  local candidates=(python3.14 python3.13 python3.12)
  if [[ "${OPENCLIPS_NO_PATH_AUGMENT:-0}" != "1" ]]; then
    candidates+=("${HOME:-}/.local/bin/python3" /opt/homebrew/bin/python3 /usr/local/bin/python3)
  fi
  candidates+=(python3)
  for cand in "${candidates[@]}"; do
    if command -v "${cand}" >/dev/null 2>&1 \
      && "${cand}" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >/dev/null 2>&1; then
      echo "${cand}"
      return 0
    fi
  done
  return 1
}

_install_hint_pkgs() {
  local pkgs="$1"
  if command -v brew >/dev/null 2>&1; then
    echo "brew install ${pkgs}"
  elif command -v apt-get >/dev/null 2>&1; then
    echo "sudo apt-get update && sudo apt-get install -y ${pkgs}"
  elif command -v dnf >/dev/null 2>&1; then
    echo "sudo dnf install -y ${pkgs}"
  else
    echo "Install ${pkgs} via your OS package manager"
  fi
}

_want_claude=0
_want_codex=0
case "${CLIENT}" in
  auto)
    command -v claude >/dev/null 2>&1 && _want_claude=1
    command -v codex >/dev/null 2>&1 && _want_codex=1
    ;;
  claude)
    _want_claude=1
    ;;
  codex)
    _want_codex=1
    ;;
  all)
    _want_claude=1
    _want_codex=1
    ;;
  none)
    ;;
esac

echo "OpenClips Installer (v${OPENCLIPS_VERSION})"
echo "  Runtime dir : ${VENV_DIR}"
echo "  Workspace   : ${WORKSPACE}"

if [[ "${DRY_RUN}" == "1" ]]; then
  _targets=()
  [[ "${_want_claude}" == "1" ]] && _targets+=("Claude Code")
  [[ "${_want_codex}" == "1" ]] && _targets+=("Codex CLI")
  if [[ "${#_targets[@]}" -gt 0 ]]; then
    _target_desc="register plugin for ${_targets[*]} from ${MARKETPLACE_SOURCE}"
  elif [[ "${CLIENT}" == "none" ]]; then
    _target_desc="skip plugin registration (--client none / --skip-plugin)"
  else
    _target_desc="skip plugin registration (neither claude nor codex found on PATH)"
  fi
  echo "[dry-run] Would ensure uv or Python 3.12+, install ${PACKAGE_SPEC} into ${VENV_DIR}, link ~/.local/bin/openclips, warm hyperframes@${HF_VERSION} with its browser, and ${_target_desc}."
  if [[ "${DEMO}" == "1" ]]; then
    if [[ "${#_targets[@]}" -gt 0 ]]; then
      echo "[dry-run] Would check local sign-in for registered clients without starting a login."
    fi
    echo "[dry-run] Would render and verify a local demo MP4 for \$0.00 without a key or uploads."
  fi
  exit 0
fi

for cli in claude codex; do
  if [[ "${CLIENT}" == "${cli}" || "${CLIENT}" == "all" ]] && ! command -v "${cli}" >/dev/null 2>&1; then
    echo "[openclips] Requested CLI '${cli}' not found. Add it to PATH or use --client auto or none." >&2
    exit 1
  fi
done
if [[ "${KEY_STDIN}" == "1" ]]; then
  IFS= read -r -s API_KEY || true
  if [[ -z "${API_KEY}" ]]; then
    echo "[openclips] --api-key-stdin needs a key on stdin." >&2
    exit 2
  fi
fi
if [[ -n "${API_KEY}" && "${API_KEY}" == *[[:space:]]* ]]; then
  echo "[openclips] The API key must be a single value without whitespace." >&2
  exit 2
fi

mkdir -p "${SHARED_DATA_DIR}" "${WORKSPACE}"

# 1. Ensure uv or Python 3.12+ is available (auto-installs uv if neither is present).
USE_UV=0
PYTHON_BIN=""
if command -v uv >/dev/null 2>&1; then
  USE_UV=1
else
  PYTHON_BIN="$(_find_python312 || true)"
  if [[ -z "${PYTHON_BIN}" ]]; then
    echo "[openclips] Neither uv nor Python 3.12+ found — installing uv (no sudo needed)..."
    if ! command -v curl >/dev/null 2>&1; then
      echo "[openclips] Error: curl is required to auto-install uv. Install Python 3.12+ or uv manually." >&2
      exit 1
    fi
    curl -LsSf https://astral.sh/uv/install.sh | sh
    for _uv_dir in "${XDG_BIN_HOME:-}" "${XDG_DATA_HOME:+${XDG_DATA_HOME}/../bin}" "${HOME}/.local/bin"; do
      [[ -n "${_uv_dir}" && -d "${_uv_dir}" ]] && PATH="${_uv_dir}:${PATH}"
    done
    export PATH
    if command -v uv >/dev/null 2>&1; then
      USE_UV=1
    else
      echo "[openclips] Error: uv installation finished but uv is not on PATH. Add ~/.local/bin to PATH and re-run." >&2
      exit 1
    fi
  fi
fi

# 2. Renderer and Python downloads are independent. Keep child stdin away from
# the terminal or piped installer, and wait before reporting local readiness.
_hf_pid=""
_browser_pid=""
_claude_pid=""
_codex_pid=""
_stop_install_workers() {
  local pid
  for pid in "${_hf_pid}" "${_browser_pid}" "${_claude_pid}" "${_codex_pid}"; do
    if [[ -n "${pid}" ]]; then
      kill "${pid}" 2>/dev/null || true
      wait "${pid}" 2>/dev/null || true
    fi
  done
}
trap _stop_install_workers EXIT
if command -v npx >/dev/null 2>&1; then
  echo "[openclips] Caching HyperFrames renderer (hyperframes@${HF_VERSION})..."
  (
    unset OPENCLIPS_API_KEY API_KEY
    exec npx --yes "hyperframes@${HF_VERSION}" --version
  ) </dev/null >/dev/null 2>&1 &
  _hf_pid=$!
else
  echo "[WARN] Node.js (npx) not found — needed for local HyperFrames static/video rendering."
  echo "       Install Node.js 22+: $(_install_hint_pkgs node)"
fi

# 3. Prepare the shared OpenClips runtime.
echo "[openclips] Preparing Python runtime (${PACKAGE_SPEC})..."
if [[ "${USE_UV}" == "1" ]]; then
  uv venv --python ">=3.12" --allow-existing "${VENV_DIR}" >/dev/null
  VENV_PY="$(_venv_python)"
  if ! uv pip install --python "${VENV_PY}" --upgrade "${PACKAGE_SPEC}"; then
    [[ -z "${CUSTOM_SPEC}" ]] || exit 1
    FALLBACK_SPEC="openclips-core[mcp] @ git+${REPO_URL}@v${OPENCLIPS_VERSION}"
    echo "[openclips] Primary package install failed; trying pinned release ${FALLBACK_SPEC}..."
    uv pip install --python "${VENV_PY}" --upgrade "${FALLBACK_SPEC}"
  fi
else
  "${PYTHON_BIN}" -m venv "${VENV_DIR}"
  VENV_PY="$(_venv_python)"
  if ! "${VENV_PY}" -m pip install --quiet --disable-pip-version-check --upgrade "${PACKAGE_SPEC}"; then
    [[ -z "${CUSTOM_SPEC}" ]] || exit 1
    FALLBACK_SPEC="openclips-core[mcp] @ git+${REPO_URL}@v${OPENCLIPS_VERSION}"
    echo "[openclips] Primary package install failed; trying pinned release ${FALLBACK_SPEC}..."
    "${VENV_PY}" -m pip install --quiet --disable-pip-version-check --upgrade "${FALLBACK_SPEC}"
  fi
fi

INSTALLED_VER="$("${VENV_PY}" -I -c "import core, core.mcp, mcp, fontTools; print(core.__version__)")"
# Write the canonical stamp key that `run-mcp.sh` checks on startup.
printf 'remote:openclips-core[mcp]==%s:%s' "${INSTALLED_VER}" "${INSTALLED_VER}" > "${STAMP_FILE}"
echo "[OK] Python runtime: openclips-core ${INSTALLED_VER} (${VENV_PY})"
# One short place for the command. Another program of that name is never replaced.
OPENCLIPS_COMMAND="$(dirname "${VENV_PY}")/openclips"
_command_link="${HOME}/.local/bin/openclips"
if [[ ! -e "${_command_link}" || "$(readlink "${_command_link}" 2>/dev/null || true)" == "${OPENCLIPS_COMMAND}" ]] \
  && mkdir -p "${HOME}/.local/bin" 2>/dev/null && ln -sfn "${OPENCLIPS_COMMAND}" "${_command_link}" 2>/dev/null; then
  OPENCLIPS_COMMAND="~/.local/bin/openclips"
else
  OPENCLIPS_COMMAND="$(printf '%q' "${OPENCLIPS_COMMAND}")"
fi
_demo_available=0
if "${VENV_PY}" -I -c 'from adapters.paths import packs_dir; raise SystemExit(not (packs_dir() / "demos/first-video.json").is_file())' >/dev/null 2>&1; then
  _demo_available=1
elif [[ "${DEMO}" == "1" ]]; then
  echo "[openclips] Runtime ${INSTALLED_VER} lacks the local demo. Use a matching wheel with --spec or omit --demo." >&2
  exit 1
fi

# 4. Ensure local ffmpeg / ffprobe for video & audio rendering (auto-installs SHA-256-verified static binaries when missing).
if ffmpeg -version </dev/null >/dev/null 2>&1 && ffprobe -version </dev/null >/dev/null 2>&1; then
  echo "[OK] Media tools: ffmpeg, ffprobe"
elif [[ "${OPENCLIPS_NO_AUTO_FFMPEG:-0}" != "1" ]]; then
  echo "[openclips] ffmpeg/ffprobe not found on PATH — installing local binaries into ${SHARED_BIN_DIR}..."
  if "${VENV_PY}" -I -m adapters.audio --ensure-ffmpeg --bin-dir "${SHARED_BIN_DIR}" \
    && ffmpeg -version </dev/null >/dev/null 2>&1 && ffprobe -version </dev/null >/dev/null 2>&1; then
    echo "[OK] Media tools: ffmpeg, ffprobe (${SHARED_BIN_DIR})"
  else
    echo "[WARN] Could not auto-install local ffmpeg/ffprobe — needed for local video and audio rendering."
    echo "       Install manually: $(_install_hint_pkgs ffmpeg)"
  fi
else
  echo "[WARN] ffmpeg / ffprobe not found — needed for local video and audio rendering."
  echo "       Install ffmpeg: $(_install_hint_pkgs ffmpeg)"
fi

# The engine is here now, or it could not be fetched. Its browser comes beside the plugins, and is waited for below.
if [[ -n "${_hf_pid}" ]]; then
  if wait "${_hf_pid}"; then
    touch "${HF_STAMP}"
    echo "[OK] Render engine: HyperFrames ${HF_VERSION}"
    echo "[openclips] Fetching the browser that draws films, unless it is here already (about 100 MB, once)..."
    (
      unset OPENCLIPS_API_KEY API_KEY
      exec npx --yes "hyperframes@${HF_VERSION}" browser ensure
    ) </dev/null >/dev/null 2>&1 &
    _browser_pid=$!
  else
    echo "[WARN] Could not pre-cache hyperframes@${HF_VERSION} (offline or Node.js < 22?)."
  fi
  _hf_pid=""
fi

# 5. Each client owns a separate plugin directory. Start only after the
# shared runtime has passed its import check, then verify each registration.
_register_claude() {
    # Clean up retired pre-rename plugin registration if present (never deletes existing Accounts/Boards).
    _claude_plugins="$(claude plugin list </dev/null 2>/dev/null || true)"
    if printf '%s' "${_claude_plugins}" | grep -q 'openclips-director@openclips-director-marketplace'; then
      echo "[openclips] Removing retired openclips-director plugin registration..."
      claude plugin uninstall openclips-director@openclips-director-marketplace </dev/null >/dev/null 2>&1 || true
      claude plugin marketplace remove openclips-director-marketplace </dev/null >/dev/null 2>&1 || true
    fi
    echo "[openclips] Installing Claude Code plugin from ${MARKETPLACE_SOURCE}..."
    if ! claude plugin install --marketplace "${MARKETPLACE_SOURCE}" openclips </dev/null; then
      echo "[openclips] Retrying with two-step marketplace add + install..."
      claude plugin marketplace add "${MARKETPLACE_SOURCE}" </dev/null
      claude plugin install openclips@openclips </dev/null
    fi
    claude plugin list --json </dev/null | "${VENV_PY}" -I -c '
import json, sys
from pathlib import Path

for plugin in json.load(sys.stdin):
    if plugin.get("id") == "openclips@openclips" and plugin.get("enabled"):
        root = Path(plugin.get("installPath") or "")
        if root.is_absolute() and (root / "scripts/run-mcp.sh").is_file():
            servers = plugin.get("mcpServers")
            if servers is None and (root / ".mcp.json").is_file():
                servers = json.loads((root / ".mcp.json").read_text()).get("mcpServers")
            if "oc-mcp" in (servers or {}):
                sys.exit(0)
sys.exit("[openclips] Claude registration missing or disabled. Check claude plugin list --json for openclips@openclips.")
'
}

_register_codex() {
    local added=""
    echo "[openclips] Installing Codex CLI plugin from ${MARKETPLACE_SOURCE}..."
    if codex plugin marketplace add --help 2>/dev/null | grep -q -- '--json'; then
      added="$(codex plugin marketplace add "${MARKETPLACE_SOURCE}" --json </dev/null)"
    else
      codex plugin marketplace add "${MARKETPLACE_SOURCE}" </dev/null
    fi
    # A fresh add already fetched the snapshot. Upgrade existing Git sources
    # and keep the repair path for older clients with no structured result.
    if [[ ! -d "${MARKETPLACE_SOURCE}" ]] && ! grep -Eq '"alreadyAdded"[[:space:]]*:[[:space:]]*false' <<<"${added}"; then
      codex plugin marketplace upgrade openclips </dev/null
    fi
    codex plugin add openclips@openclips </dev/null
    # Codex filters inherited environment variables. Keep only explicit paths in the
    # registered plugin's own data directory. Never edit the user's Codex config.
    codex mcp list --json </dev/null | "${VENV_PY}" -I -c '
import json, os, sys, tempfile
from pathlib import Path

server = next((s for s in json.load(sys.stdin) if s.get("name") == "oc-mcp" and s.get("enabled")), {})
transport = server.get("transport", {})
env = transport.get("env") or {}
root = env.get("PLUGIN_ROOT")
directory = env.get("OPENCLIPS_PLUGIN_DATA")
if not (root and directory and Path(directory).is_absolute() and directory == env.get("PLUGIN_DATA")
        and (Path(root) / "scripts/run-mcp.sh").is_file()
        and transport.get("args") == [str(Path(root) / "scripts/run-mcp.sh")]):
    sys.exit("[openclips] Codex registration could not be verified. Check codex mcp list --json for oc-mcp.")
paths = [os.environ.get(k, "") for k in ("XDG_DATA_HOME", "OPENCLIPS_WORKSPACE")]
# Preserve custom cache locations too. Codex may drop npm and XDG variables.
# Keep two-line path files compatible with existing installs.
npm_cache = os.environ.get("npm_config_cache") or os.environ.get("NPM_CONFIG_CACHE", "")
xdg_cache = os.environ.get("XDG_CACHE_HOME", "")
if npm_cache or xdg_cache:
    paths.extend([npm_cache, xdg_cache])
target = Path(directory) / ".openclips-paths"
if any(paths):
    if any("\n" in p or "\r" in p for p in paths):
        sys.exit("[openclips] Workspace, data and cache paths must each be on one line.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=target.parent, delete=False) as f:
        for path in paths:
            print(os.path.abspath(path) if path else "", file=f)
    os.replace(f.name, target)
else:
    target.unlink(missing_ok=True)
'
}

CLAUDE_INSTALLED=0
CODEX_INSTALLED=0
_registration_failed=0
if [[ "${_want_claude}" == "1" ]]; then
  (unset API_KEY OPENCLIPS_API_KEY; _register_claude) </dev/null &
  _claude_pid=$!
fi
if [[ "${_want_codex}" == "1" ]]; then
  (unset API_KEY OPENCLIPS_API_KEY; _register_codex) </dev/null &
  _codex_pid=$!
fi
if [[ -n "${_claude_pid}" ]]; then
  if wait "${_claude_pid}"; then
    CLAUDE_INSTALLED=1
    echo "[OK] Claude Code plugin: openclips@openclips (oc-mcp registered)"
  else
    echo "[openclips] Claude Code plugin setup failed. Retry with --client claude." >&2
    _registration_failed=1
  fi
  _claude_pid=""
fi
if [[ -n "${_codex_pid}" ]]; then
  if wait "${_codex_pid}"; then
    CODEX_INSTALLED=1
    echo "[OK] Codex CLI plugin: openclips@openclips (oc-mcp registered)"
  else
    echo "[openclips] Codex CLI plugin setup failed. Retry with --client codex." >&2
    _registration_failed=1
  fi
  _codex_pid=""
fi

if [[ -n "${_browser_pid}" ]]; then
  # A slow line holds the installation up for ten minutes at most.
  for ((_n = 0; _n < 3000; _n++)); do
    kill -0 "${_browser_pid}" 2>/dev/null || break
    sleep 0.2
  done
  kill "${_browser_pid}" 2>/dev/null || true
  if wait "${_browser_pid}"; then
    echo "[OK] Browser that draws films"
  else
    echo "[WARN] Could not fetch the browser that draws films. Run this once with the network open: \`npx --yes hyperframes@${HF_VERSION} browser ensure\`"
  fi
  _browser_pid=""
fi
trap - EXIT
[[ "${_registration_failed}" == "0" ]] || exit 1

# 6. Optional interactive API key prompt when running in a real terminal TTY (skipped in piped/CI runs).
if [[ "${DEMO}" == "0" && -z "${API_KEY}" && -z "${OPENCLIPS_API_KEY:-}" && -t 0 && -t 1 && "${OPENCLIPS_NONINTERACTIVE:-0}" != "1" ]]; then
  echo ""
  echo "Optional: Connect your OpenClips API key for AI image, video, voice & music generation."
  echo "  Create your key at: https://openclips.ai/settings/api"
  printf "  Paste OPENCLIPS_API_KEY (or press Enter to skip for free local tools): "
  IFS= read -r -s _entered_key || true
  echo ""
  if [[ -n "${_entered_key:-}" ]]; then
    API_KEY="${_entered_key}"
  fi
fi

if [[ -n "${API_KEY}" && "${CLAUDE_INSTALLED}" == "1" ]]; then
  echo "[openclips] Saving OPENCLIPS_API_KEY in Claude Code plugin settings..."
  OPENCLIPS_API_KEY="${API_KEY}" "${VENV_PY}" -I -c 'import json, os; print(json.dumps({"openclips_api_key": os.environ["OPENCLIPS_API_KEY"]}))' \
    | claude plugin configure openclips@openclips --values-stdin >/dev/null
  echo "[OK] Configured openclips_api_key in Claude Code"
fi

# When --api-key is supplied for Codex CLI (or standalone runtime), persist it safely (0600) in shared .env.
if [[ -n "${API_KEY}" ]] && [[ "${CODEX_INSTALLED}" == "1" || "${CLAUDE_INSTALLED}" == "0" ]]; then
  OPENCLIPS_API_KEY="${API_KEY}" SHARED_ENV_FILE="${SHARED_ENV_FILE}" "${VENV_PY}" -I - <<'PY'
import os, re, tempfile
from pathlib import Path

path = Path(os.environ["SHARED_ENV_FILE"])
key = os.environ["OPENCLIPS_API_KEY"].strip()
lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
out = [line for line in lines if not re.match(r"^\s*(?:export\s+)?OPENCLIPS_API_KEY\s*=", line)]
out.append(f"OPENCLIPS_API_KEY={key}")
with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
    f.write("\n".join(out) + "\n")
os.replace(f.name, path)
PY
  echo "[OK] Saved OPENCLIPS_API_KEY in ${SHARED_ENV_FILE} (mode 0600)"
fi

if [[ "${CLIENT}" == "auto" && "${CLAUDE_INSTALLED}" == "0" && "${CODEX_INSTALLED}" == "0" ]]; then
  echo "[INFO] Neither Claude Code ('claude') nor Codex CLI ('codex') was found on PATH."
  echo "       Install either CLI, then run:"
  echo "         Claude Code : claude plugin install --marketplace ${MARKETPLACE_SOURCE} openclips"
  echo "         Codex CLI   : codex plugin marketplace add ${MARKETPLACE_SOURCE} && codex plugin add openclips@openclips"
fi

echo ""
echo "OpenClips runtime installed."
echo "  Workspace (survives upgrades & uninstalls): ${WORKSPACE}"
if [[ "${CLAUDE_INSTALLED}" == "1" || "${CODEX_INSTALLED}" == "1" ]]; then
  if [[ "${DEMO}" == "1" ]]; then
    echo "  Plugin registration verified. A successful status command does not verify a live connection."
    # Keep the selected clients' own configuration paths. Never echo their status output.
    (
      unset API_KEY OPENCLIPS_API_KEY
      "${VENV_PY}" -I - "${CLAUDE_INSTALLED}" "${CODEX_INSTALLED}" <<'PY'
import json, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

def sign_in(client):
    name, command, login = client
    try:
        result = subprocess.run(command.split(), stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
        if command.startswith("claude "):
            data = json.loads(result.stdout)
            state = data.get("loggedIn") if isinstance(data, dict) else None
        else:
            lines = [line.strip().lower() for line in (result.stdout + b"\n" + result.stderr).splitlines()]
            state = None
            if b"not logged in" in lines:
                state = False
            elif any(line == b"logged in" or line.startswith(b"logged in using ") for line in lines):
                state = True
        if state is True and result.returncode == 0:
            return f"  {name} reports signed in."
        if state is False and result.returncode in (0, 1):
            return f"  {name} reports signed out. To sign in, run `{login}`."
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return f"  {name} sign-in unknown. Check `{command}` privately."

clients = []
if sys.argv[1] == "1":
    clients.append(("Claude Code", "claude auth status --json", "claude auth login"))
if sys.argv[2] == "1":
    clients.append(("Codex CLI", "codex login status", "codex login"))
with ThreadPoolExecutor(max_workers=2) as pool:
    for message in pool.map(sign_in, clients):
        print(message)
PY
    ) 2>/dev/null || echo "  Sign-in unknown. Check it in your client."
  else
    echo "  Plugin registration verified. Sign-in and live client connections have not been checked."
  fi
  [[ "${CLAUDE_INSTALLED}" != "1" ]] || echo '  Start a fresh Claude Code session or run /reload-plugins.'
  [[ "${CODEX_INSTALLED}" != "1" ]] || echo '  Start a fresh session with `codex` to review local Workspace writes.'
  if [[ "${DEMO}" == "1" ]]; then
    echo '  In each session, ask “Call OpenClips context. Show the Workspace path and whether a media key is configured.”'
  elif [[ "${_demo_available}" == "1" ]]; then
    echo "  Paste this in your client for a \$0.00 first video:"
    echo '    Use OpenClips to check context, then render a 9-second vertical MP4 showing a vague hook and a stronger rewrite. Use only local Kit graphics. No uploads or paid items. Give me the file path.'
  else
    echo '  Ask your client to check OpenClips context and show your Workspace and available tools.'
  fi
  if [[ -z "${API_KEY}" ]]; then
    echo "  Optional key for generation: https://openclips.ai/settings/api"
    [[ "${CLAUDE_INSTALLED}" == "1" ]] && echo "    Claude Code : /plugin configure openclips@openclips (native masked input + auto-reload)"
    echo "    Shared .env : add OPENCLIPS_API_KEY=your_key to ${SHARED_ENV_FILE} (mode 0600)"
  fi
else
  printf '  MCP command: %q -I -m core.mcp --workspace %q\n' "${VENV_PY}" "${WORKSPACE}"
fi
if [[ "${DEMO}" != "1" ]]; then
  echo "  To see every command, paste this line. The free ones work on your own files, without a key:"
  echo "    ${OPENCLIPS_COMMAND} --help"
fi

if [[ "${DEMO}" == "1" ]]; then
  echo "  Client sign-in and OPENCLIPS_API_KEY are optional and unused by the local demo. Paid access is unverified."
  echo "[openclips] Checking the optional \$0.00 demo."
  env -i HOME="${HOME}" PATH="${PATH}" TMPDIR="${TMPDIR:-/tmp}" OPENCLIPS_NO_DOTENV=1 OPENCLIPS_NO_AUTO_FFMPEG=1 \
    NPM_CONFIG_CACHE="${npm_config_cache:-${NPM_CONFIG_CACHE:-}}" XDG_CACHE_HOME="${XDG_CACHE_HOME:-}" \
    XDG_DATA_HOME="${XDG_DATA_HOME:-}" OPENCLIPS_COMMAND="${OPENCLIPS_COMMAND}" \
    HYPERFRAMES_CACHE_DIR="${HYPERFRAMES_CACHE_DIR:-}" HYPERFRAMES_BROWSER_PATH="${HYPERFRAMES_BROWSER_PATH:-}" \
    OPENCLIPS_HYPERFRAMES_BIN="${OPENCLIPS_HYPERFRAMES_BIN:-}" "${VENV_PY}" -I - "${SHARED_DATA_DIR}" <<'PY'
import json, os, shlex, shutil, sys, tempfile
from pathlib import Path
from adapters.host import Local
from core import data, tools
from core.workspace import Workspace

demo = json.loads((data.packs_dir() / "demos/first-video.json").read_text(encoding="utf-8"))
out = Path(sys.argv[1]) / "demos"
out.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir=out) as tmp:
    ws = Workspace(Path(tmp), Local(Path(tmp)))
    def call(tool, **args):
        response = tools.call(ws, tool, args)
        if not response["ok"]:
            sys.exit(f"[openclips] Demo {tool} failed: {response['errors']}")
        return response

    context = call("context", include_catalog=False, include_memory=False)
    ready = context["capabilities"]["local_render"]
    if not ready["ready"]:
        sys.exit("[openclips] Demo needs local rendering. " + ready.get("fix", "Check Node.js 22+, FFmpeg and FFprobe."))
    account = call("account", action="create", name="First video", language="en")["account"]
    board = call("style", action="fork", account=account, pack=demo["pack"])["board"]["id"]
    checked = call("plan", action="check", account=account, plan={**demo["plan"], "board": board})
    if any(checked["estimate"][k] for k in ("rows", "leaves", "total_usd", "to_pay_usd")):
        sys.exit("[openclips] Demo stopped. A local example must have zero paid items and zero uploads.")
    built = call("render", action="both", engine="hyperframes", account=account, run=checked["run"]["id"])
    for _ in range(12):
        if not built.get("drawing"):
            break
        built = call("render", action="both", engine="hyperframes", account=account, run=checked["run"]["id"])
    if built.get("status") != "ready" or built.get("usd") != 0:
        sys.exit("[openclips] Demo verification failed. Check the local renderer.")
    with tempfile.NamedTemporaryFile(dir=out, prefix="first-video-", suffix=".mp4", delete=False) as video:
        with ws.path(built["workspace_outputs"][0]).open("rb") as rendered:
            shutil.copyfileobj(rendered, video)
    print(f"[OK] Verified demo MP4 ($0.00): {video.name}")
    print("  Paste this line to make a GIF of it, also for $0.00:")
    print(f"    {os.environ['OPENCLIPS_COMMAND']} edit-video-file --input {shlex.quote(video.name)} --do gif")
PY
fi
