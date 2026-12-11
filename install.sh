#!/usr/bin/env bash
set -euo pipefail

# One-command OpenClips installer for Claude Code and OpenAI Codex CLI (macOS / Linux).
# Safe to re-run to repair or upgrade; never touches existing Workspace Accounts, Boards, or Runs.
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
#   bash install.sh [--client auto|claude|codex|all|none] [--api-key <key>] [--source <owner/repo|path>] [--spec <pip-spec>] [--skip-plugin] [--dry-run]

OPENCLIPS_VERSION="0.5.4"
HF_VERSION="0.9.75"
MARKETPLACE_SOURCE="${OPENCLIPS_MARKETPLACE_SOURCE:-openclips/skills}"
PACKAGE_SPEC="${OPENCLIPS_CORE_SPEC:-openclips-core[mcp]==${OPENCLIPS_VERSION}}"
REPO_URL="${OPENCLIPS_REPO_URL:-https://github.com/openclips/skills.git}"
API_KEY="${OPENCLIPS_API_KEY:-}"
CLIENT="auto"
DRY_RUN=0

usage() {
  cat <<'EOF'
OpenClips One-Command Installer (Claude Code & OpenAI Codex CLI)

Usage:
  curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash
  bash install.sh [options]

Options:
  --client <target>    Plugin target: auto (default: any detected claude/codex), claude, codex, all, or none
  --api-key <key>      Configure OPENCLIPS_API_KEY (optional; free tools work without one)
  --source <source>    Plugin marketplace source (default: openclips/skills)
  --spec <spec>        Override Python package spec (default: openclips-core[mcp]==0.5.4)
  --version <ver>      Override target version (default: 0.5.4)
  --skip-plugin        Alias for --client none (only prepare Python runtime, Workspace, and HyperFrames)
  --dry-run            Print planned steps without modifying disk
  -h, --help           Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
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
    --source)
      MARKETPLACE_SOURCE="${2:-}"
      shift 2
      ;;
    --source=*)
      MARKETPLACE_SOURCE="${1#*=}"
      shift
      ;;
    --spec)
      PACKAGE_SPEC="${2:-}"
      shift 2
      ;;
    --spec=*)
      PACKAGE_SPEC="${1#*=}"
      shift
      ;;
    --version)
      OPENCLIPS_VERSION="${2:-}"
      PACKAGE_SPEC="openclips-core[mcp]==${OPENCLIPS_VERSION}"
      shift 2
      ;;
    --skip-plugin)
      CLIENT="none"
      shift
      ;;
    --dry-run)
      DRY_RUN=1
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
  echo "[dry-run] Would ensure uv or Python 3.12+, install ${PACKAGE_SPEC} into ${VENV_DIR}, warm hyperframes@${HF_VERSION}, and ${_target_desc}."
  exit 0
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
    PATH="${HOME}/.local/bin:${PATH}"
    export PATH
    if command -v uv >/dev/null 2>&1; then
      USE_UV=1
    else
      echo "[openclips] Error: uv installation finished but uv is not on PATH. Add ~/.local/bin to PATH and re-run." >&2
      exit 1
    fi
  fi
fi

# 2. Pre-install OpenClips runtime into shared venv so first MCP startup takes <1s.
echo "[openclips] Preparing Python runtime (${PACKAGE_SPEC})..."
if [[ "${USE_UV}" == "1" ]]; then
  uv venv --python ">=3.12" --allow-existing "${VENV_DIR}" >/dev/null
  VENV_PY="$(_venv_python)"
  if ! uv pip install --python "${VENV_PY}" --upgrade "${PACKAGE_SPEC}"; then
    FALLBACK_SPEC="openclips-core[mcp] @ git+${REPO_URL}@v${OPENCLIPS_VERSION}"
    echo "[openclips] Primary package install failed; trying pinned release ${FALLBACK_SPEC}..."
    uv pip install --python "${VENV_PY}" --upgrade "${FALLBACK_SPEC}"
  fi
else
  "${PYTHON_BIN}" -m venv "${VENV_DIR}"
  VENV_PY="$(_venv_python)"
  if ! "${VENV_PY}" -m pip install --quiet --disable-pip-version-check --upgrade "${PACKAGE_SPEC}"; then
    FALLBACK_SPEC="openclips-core[mcp] @ git+${REPO_URL}@v${OPENCLIPS_VERSION}"
    echo "[openclips] Primary package install failed; trying pinned release ${FALLBACK_SPEC}..."
    "${VENV_PY}" -m pip install --quiet --disable-pip-version-check --upgrade "${FALLBACK_SPEC}"
  fi
fi

INSTALLED_VER="$("${VENV_PY}" -c "import core, core.mcp, mcp, fontTools; print(core.__version__)")"
# Write the canonical stamp key that `run-mcp.sh` checks on startup.
printf 'remote:openclips-core[mcp]==%s:%s' "${INSTALLED_VER}" "${INSTALLED_VER}" > "${STAMP_FILE}"
echo "[OK] Python runtime: openclips-core ${INSTALLED_VER} (${VENV_PY})"

# 3. Pre-cache HyperFrames renderer when Node.js (npx) is available.
if command -v npx >/dev/null 2>&1; then
  echo "[openclips] Caching HyperFrames renderer (hyperframes@${HF_VERSION})..."
  if npx --yes "hyperframes@${HF_VERSION}" --version >/dev/null 2>&1; then
    touch "${HF_STAMP}"
    echo "[OK] Render engine: HyperFrames ${HF_VERSION}"
  else
    echo "[WARN] Could not pre-cache hyperframes@${HF_VERSION} (offline or Node.js < 22?)."
  fi
else
  echo "[WARN] Node.js (npx) not found — needed for local HyperFrames static/video rendering."
  echo "       Install Node.js 22+: $(_install_hint_pkgs node)"
fi

# 4. Ensure local ffmpeg / ffprobe for video & audio rendering (auto-installs SHA-256-verified static binaries when missing).
if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then
  echo "[OK] Media tools: ffmpeg, ffprobe"
elif [[ "${OPENCLIPS_NO_AUTO_FFMPEG:-0}" != "1" ]]; then
  echo "[openclips] ffmpeg/ffprobe not found on PATH — installing local binaries into ${SHARED_BIN_DIR}..."
  if "${VENV_PY}" -m adapters.audio --ensure-ffmpeg --bin-dir "${SHARED_BIN_DIR}"; then
    echo "[OK] Media tools: ffmpeg, ffprobe (${SHARED_BIN_DIR})"
  else
    echo "[WARN] Could not auto-install local ffmpeg/ffprobe — needed for local video and audio rendering."
    echo "       Install manually: $(_install_hint_pkgs ffmpeg)"
  fi
else
  echo "[WARN] ffmpeg / ffprobe not found — needed for local video and audio rendering."
  echo "       Install ffmpeg: $(_install_hint_pkgs ffmpeg)"
fi

# 5. Register plugin for detected/selected CLIs (Claude Code and/or OpenAI Codex CLI).
CLAUDE_INSTALLED=0
CODEX_INSTALLED=0

if [[ "${_want_claude}" == "1" ]]; then
  if command -v claude >/dev/null 2>&1; then
    # Clean up retired pre-rename plugin registration if present (never deletes existing Accounts/Boards).
    _claude_plugins="$(claude plugin list </dev/null 2>/dev/null || true)"
    if printf '%s' "${_claude_plugins}" | grep -q 'openclips-director@openclips-director-marketplace'; then
      echo "[openclips] Removing retired openclips-director plugin registration..."
      claude plugin uninstall openclips-director@openclips-director-marketplace </dev/null >/dev/null 2>&1 || true
      claude plugin marketplace remove openclips-director-marketplace </dev/null >/dev/null 2>&1 || true
    fi
    echo "[openclips] Installing Claude Code plugin from ${MARKETPLACE_SOURCE}..."
    if claude plugin install --marketplace "${MARKETPLACE_SOURCE}" openclips </dev/null; then
      CLAUDE_INSTALLED=1
    else
      echo "[openclips] Retrying with two-step marketplace add + install..."
      claude plugin marketplace add "${MARKETPLACE_SOURCE}" </dev/null
      claude plugin install openclips@openclips </dev/null
      CLAUDE_INSTALLED=1
    fi
    echo "[OK] Claude Code plugin: openclips@openclips"
  else
    echo "[WARN] Claude Code CLI ('claude') not found on PATH — skipped Claude Code plugin."
  fi
fi

if [[ "${_want_codex}" == "1" ]]; then
  if command -v codex >/dev/null 2>&1; then
    echo "[openclips] Installing Codex CLI plugin from ${MARKETPLACE_SOURCE}..."
    codex plugin marketplace add "${MARKETPLACE_SOURCE}" </dev/null
    codex plugin marketplace upgrade openclips </dev/null >/dev/null 2>&1 || true
    codex plugin add openclips@openclips </dev/null
    CODEX_INSTALLED=1
    echo "[OK] Codex CLI plugin: openclips@openclips"
  else
    echo "[WARN] Codex CLI ('codex') not found on PATH — skipped Codex CLI plugin."
  fi
fi

# 6. Optional interactive API key prompt when running in a real terminal TTY (skipped in piped/CI runs).
if [[ -z "${API_KEY}" && -t 0 && -t 1 && "${OPENCLIPS_NONINTERACTIVE:-0}" != "1" ]]; then
  echo ""
  echo "Optional: Connect your OpenClips API key for AI image, video, voice & music generation."
  echo "  Create your key at: https://openclips.ai/settings/api/"
  printf "  Paste OPENCLIPS_API_KEY (or press Enter to skip for free local tools): "
  IFS= read -r -s _entered_key || true
  echo ""
  if [[ -n "${_entered_key:-}" ]]; then
    API_KEY="${_entered_key}"
  fi
fi

if [[ -n "${API_KEY}" && "${CLAUDE_INSTALLED}" == "1" ]]; then
  echo "[openclips] Saving OPENCLIPS_API_KEY in Claude Code plugin settings..."
  OPENCLIPS_API_KEY="${API_KEY}" "${VENV_PY}" -c 'import json, os; print(json.dumps({"openclips_api_key": os.environ["OPENCLIPS_API_KEY"]}))' \
    | claude plugin configure openclips@openclips --values-stdin >/dev/null
  echo "[OK] Configured openclips_api_key in Claude Code"
fi

# When --api-key is supplied for Codex CLI (or standalone runtime), persist it safely (0600) in shared .env.
if [[ -n "${API_KEY}" ]] && [[ "${CODEX_INSTALLED}" == "1" || "${CLAUDE_INSTALLED}" == "0" ]]; then
  OPENCLIPS_API_KEY="${API_KEY}" SHARED_ENV_FILE="${SHARED_ENV_FILE}" "${VENV_PY}" - <<'PY'
import os
from pathlib import Path

path = Path(os.environ["SHARED_ENV_FILE"])
key = os.environ["OPENCLIPS_API_KEY"].strip()
lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
out = []
replaced = False
for line in lines:
    if line.strip().startswith("OPENCLIPS_API_KEY="):
        out.append(f"OPENCLIPS_API_KEY={key}")
        replaced = True
    else:
        out.append(line)
if not replaced:
    out.append(f"OPENCLIPS_API_KEY={key}")
path.write_text("\n".join(out) + "\n", encoding="utf-8")
os.chmod(path, 0o600)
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
echo "OpenClips is ready!"
echo "  Workspace (survives upgrades & uninstalls): ${WORKSPACE}"
if [[ "${CLAUDE_INSTALLED}" == "1" || "${CODEX_INSTALLED}" == "1" ]]; then
  echo "  Next step: open Claude Code or Codex CLI and try:"
  echo "    \"Use OpenClips to inspect context, set up my brand Account, and show Style Packs.\""
  if [[ -z "${API_KEY}" ]]; then
    echo "  Optional API key (free planning & local rendering work now; get a key at https://openclips.ai/settings/api/):"
    [[ "${CLAUDE_INSTALLED}" == "1" ]] && echo "    Claude Code : /plugin configure openclips@openclips (native masked input + auto-reload)"
    echo "    Shared .env : add OPENCLIPS_API_KEY=your_key to ${SHARED_ENV_FILE} (works in both Claude Code & Codex CLI, live reload)"
  fi
fi
