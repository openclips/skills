#!/usr/bin/env bash
set -euo pipefail

# Unified stdio MCP launcher for OpenClips (Claude Code, Codex, Grok Build, Antigravity).
# stdout is strictly reserved for MCP JSON-RPC frames; every bootstrap log goes to stderr and mcp-startup.log.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLUGIN_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_CANDIDATE="$(cd "${PLUGIN_ROOT}/../.." 2>/dev/null && pwd || true)"

# Augment minimal GUI/non-login PATHs (macOS/Linux) so Homebrew, uv, Node, and ffmpeg are discovered
# without overriding explicit entries already on PATH.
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

# Clear unexpanded template placeholders so explicit shell env vars and defaults remain intact.
case "${OPENCLIPS_PLUGIN_DATA:-}" in *'${'*'}'*) unset OPENCLIPS_PLUGIN_DATA ;; esac
case "${CLAUDE_PLUGIN_DATA:-}" in *'${'*'}'*) unset CLAUDE_PLUGIN_DATA ;; esac
case "${PLUGIN_DATA:-}" in *'${'*'}'*) unset PLUGIN_DATA ;; esac
case "${CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_KEY:-}" in *'${'*'}'*) unset CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_KEY ;; esac
case "${CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_BASE:-}" in *'${'*'}'*) unset CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_BASE ;; esac

# Codex drops non-standard variables from plugin launches. The installer records only
# explicitly selected directories. Read them as plain data, never as shell code.
if [[ -n "${PLUGIN_DATA:-}" && "${OPENCLIPS_PLUGIN_DATA:-}" == "${PLUGIN_DATA}" \
      && -f "${PLUGIN_DATA}/.openclips-paths" ]]; then
  {
    IFS= read -r _xdg || _xdg=""
    IFS= read -r _workspace || _workspace=""
    IFS= read -r _npm_cache || _npm_cache=""
    IFS= read -r _xdg_cache || _xdg_cache=""
  } < "${PLUGIN_DATA}/.openclips-paths"
  if [[ -z "${XDG_DATA_HOME:-}" && "${_xdg}" == /* ]]; then export XDG_DATA_HOME="${_xdg}"; fi
  if [[ -z "${OPENCLIPS_WORKSPACE:-}" && "${_workspace}" == /* ]]; then export OPENCLIPS_WORKSPACE="${_workspace}"; fi
  if [[ -z "${npm_config_cache:-}${NPM_CONFIG_CACHE:-}" && "${_npm_cache}" == /* ]]; then
    export npm_config_cache="${_npm_cache}"
  fi
  if [[ -z "${XDG_CACHE_HOME:-}" && "${_xdg_cache}" == /* ]]; then export XDG_CACHE_HOME="${_xdg_cache}"; fi
fi

# Ephemeral runtime/cache dir (can be cleared on plugin uninstall) vs persistent shared Workspace
# (survives upgrades, uninstalls, and reinstalls, and is shared across Claude Code, Codex, Grok, Antigravity).
SHARED_DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/openclips"
SHARED_BIN_DIR="${OPENCLIPS_BIN_DIR:-${SHARED_DATA_DIR}/bin}"
DATA_DIR="${OPENCLIPS_PLUGIN_DATA:-${CLAUDE_PLUGIN_DATA:-${PLUGIN_DATA:-${SHARED_DATA_DIR}}}}"

# Always keep OpenClips' managed local bin dir on PATH so auto-installed ffmpeg/ffprobe are
# discovered immediately (including mid-session once background bootstrap completes).
mkdir -p "${SHARED_BIN_DIR}" 2>/dev/null || true
case ":${PATH:-}:" in
  *":${SHARED_BIN_DIR}:"*) ;;
  *) PATH="${SHARED_BIN_DIR}${PATH:+:${PATH}}"; export PATH ;;
esac

_has_workspace_data() {
  local d="$1"
  [[ -d "${d}/accounts" || -d "${d}/boards" || -d "${d}/runs" || -f "${d}/USER.md" || -f "${d}/.env" ]]
}

if [[ -n "${OPENCLIPS_WORKSPACE:-}" ]]; then
  WORKSPACE="${OPENCLIPS_WORKSPACE}"
elif [[ "${DATA_DIR}" != "${SHARED_DATA_DIR}" ]] \
  && _has_workspace_data "${DATA_DIR}/workspace" \
  && ! _has_workspace_data "${SHARED_DATA_DIR}/workspace"; then
  # One-time safe migration for existing v0.5.0-v0.5.2 users: copy Workspace out of ephemeral
  # plugin data into the persistent shared Workspace so plugin uninstall never deletes Accounts/Boards.
  # Drop legacy per-run `.hyperframes-cache` directories before copying so gigabytes of cached Chrome
  # binaries are never duplicated during migration.
  find "${DATA_DIR}/workspace" -type d -name '.hyperframes-cache' -path '*/runs/*/edit/*' -prune -exec rm -rf {} + 2>/dev/null || true
  mkdir -p "${SHARED_DATA_DIR}/workspace"
  if cp -a "${DATA_DIR}/workspace/." "${SHARED_DATA_DIR}/workspace/" 2>/dev/null; then
    WORKSPACE="${SHARED_DATA_DIR}/workspace"
    printf 'migrated to %s\n' "${WORKSPACE}" > "${DATA_DIR}/.workspace-migrated" 2>/dev/null || true
  else
    WORKSPACE="${DATA_DIR}/workspace"
  fi
else
  WORKSPACE="${SHARED_DATA_DIR}/workspace"
fi

export OPENCLIPS_PLUGIN_DATA="${DATA_DIR}"
export OPENCLIPS_WORKSPACE="${WORKSPACE}"
mkdir -p "${DATA_DIR}" "${WORKSPACE}"

STARTUP_LOG="${DATA_DIR}/mcp-startup.log"
_log() {
  printf '%s\n' "$*" >&2
  printf '[%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo now)" "$*" >> "${STARTUP_LOG}" 2>/dev/null || true
}

# Promote Claude userConfig options when shell env vars are not explicitly set.
if [[ -z "${OPENCLIPS_API_KEY:-}" && -n "${CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_KEY:-}" ]]; then
  export OPENCLIPS_API_KEY="${CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_KEY}"
fi
if [[ -z "${OPENCLIPS_API_BASE:-}" && -n "${CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_BASE:-}" ]]; then
  export OPENCLIPS_API_BASE="${CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_BASE}"
fi
export OPENCLIPS_API_BASE="${OPENCLIPS_API_BASE:-https://api.openclips.ai}"

HF_VERSION="0.9.75"
HF_STAMP="${SHARED_DATA_DIR}/.hyperframes-${HF_VERSION}-ready"
HF_LOG="${DATA_DIR}/hyperframes-warmup.log"
FFMPEG_LOG="${DATA_DIR}/ffmpeg-warmup.log"

_warm_hyperframes_bg() {
  if [[ -f "${HF_STAMP}" || -f "${DATA_DIR}/.hyperframes-${HF_VERSION}-ready" ]]; then
    return 0
  fi
  if ! command -v npx >/dev/null 2>&1; then
    return 0
  fi
  mkdir -p "${SHARED_DATA_DIR}" 2>/dev/null || true
  (
    unset OPENCLIPS_API_KEY CLAUDE_PLUGIN_OPTION_OPENCLIPS_API_KEY
    if npx --yes "hyperframes@${HF_VERSION}" --version >>"${HF_LOG}" 2>&1; then
      touch "${HF_STAMP}" "${DATA_DIR}/.hyperframes-${HF_VERSION}-ready" 2>/dev/null || true
    fi
  ) </dev/null >/dev/null 2>&1 &
}

_warm_ffmpeg_bg() {
  local py="$1"
  if [[ "${OPENCLIPS_NO_AUTO_FFMPEG:-0}" == "1" ]]; then
    return 0
  fi
  if command -v ffmpeg >/dev/null 2>&1 && command -v ffprobe >/dev/null 2>&1; then
    return 0
  fi
  mkdir -p "${SHARED_BIN_DIR}" 2>/dev/null || true
  (
    "${py}" "${PY_MODE}" -m adapters.audio --ensure-ffmpeg --bin-dir "${SHARED_BIN_DIR}" >>"${FFMPEG_LOG}" 2>&1 || true
  ) </dev/null >/dev/null 2>&1 &
}

_clean_legacy_caches_bg() {
  local py="$1"
  if [[ "${OPENCLIPS_NO_AUTO_CACHE_CLEAN:-0}" == "1" ]]; then
    return 0
  fi
  local stamp="${SHARED_DATA_DIR}/.cache-clean-stamp"
  # Sweep at most once every 24h in a detached background task (skips entries <10 min old).
  if [[ -f "${stamp}" && -n "$(find "${stamp}" -mtime -1 2>/dev/null || true)" ]]; then
    return 0
  fi
  mkdir -p "${SHARED_DATA_DIR}" 2>/dev/null || true
  touch "${stamp}" 2>/dev/null || true
  (
    "${py}" "${PY_MODE}" -m adapters.renderer --clean-cache --workspace "${WORKSPACE}" --quiet >/dev/null 2>&1 || true
    if [[ "${DATA_DIR}" != "${SHARED_DATA_DIR}" && -d "${DATA_DIR}/workspace" ]]; then
      "${py}" "${PY_MODE}" -m adapters.renderer --clean-cache --workspace "${DATA_DIR}/workspace" --quiet >/dev/null 2>&1 || true
    fi
  ) </dev/null >/dev/null 2>&1 &
}

_read_plugin_version() {
  local manifest=""
  for candidate in "${PLUGIN_ROOT}/plugin.json" "${PLUGIN_ROOT}/.claude-plugin/plugin.json"; do
    if [[ -f "${candidate}" ]]; then
      manifest="${candidate}"
      break
    fi
  done
  if [[ -n "${manifest}" ]]; then
    sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "${manifest}" | head -n 1
  else
    echo "0.0.0"
  fi
}

_is_repo_checkout() {
  [[ -n "${REPO_CANDIDATE}" \
    && -f "${REPO_CANDIDATE}/pyproject.toml" \
    && -f "${REPO_CANDIDATE}/core/mcp.py" \
    && -d "${REPO_CANDIDATE}/packs" \
    && -d "${REPO_CANDIDATE}/kit" ]]
}

_venv_python() {
  local vdir="$1"
  if [[ -x "${vdir}/Scripts/python.exe" ]]; then
    echo "${vdir}/Scripts/python.exe"
  else
    echo "${vdir}/bin/python"
  fi
}

_exec_venv() {
  local vdir="$1"
  shift
  local py
  py="$(_venv_python "${vdir}")"
  _warm_hyperframes_bg
  _warm_ffmpeg_bg "${py}"
  _clean_legacy_caches_bg "${py}"
  exec "${py}" "${PY_MODE}" -m core.mcp --workspace "${WORKSPACE}" "$@"
}

# Keep the caller's working directory for .env lookup, never for importing Python code.
PY_MODE=-I
# Tier 1: Running from a local repository checkout with an already-configured `.venv`.
if _is_repo_checkout && [[ -z "${OPENCLIPS_CORE_SPEC:-}" ]]; then
  CHECKOUT_PY="$(_venv_python "${REPO_CANDIDATE}/.venv")"
  if [[ -x "${CHECKOUT_PY}" ]] \
    && PYTHONPATH="${REPO_CANDIDATE}" "${CHECKOUT_PY}" -P -c "import core.mcp, mcp, fontTools" >/dev/null 2>&1; then
    export PYTHONPATH="${REPO_CANDIDATE}"
    PY_MODE=-P
    _exec_venv "${REPO_CANDIDATE}/.venv" "$@"
  fi
fi

# Tier 2: Persistent cached venv (reuses pre-warmed shared venv if matching, else installs into DATA_DIR/venv).
PLUGIN_VERSION="$(_read_plugin_version)"
REPO_URL="${OPENCLIPS_REPO_URL:-https://github.com/openclips/skills.git}"
INSTALL_EDITABLE=0
if _is_repo_checkout && [[ -z "${OPENCLIPS_CORE_SPEC:-}" ]]; then
  PACKAGE_SPEC="${REPO_CANDIDATE}[mcp]"
  INSTALL_EDITABLE=1
  STAMP_KEY="checkout:${REPO_CANDIDATE}:${PLUGIN_VERSION}"
else
  PACKAGE_SPEC="${OPENCLIPS_CORE_SPEC:-openclips-core[mcp]==${PLUGIN_VERSION}}"
  if [[ -n "${OPENCLIPS_CORE_SPEC:-}" ]]; then
    if [[ "${PACKAGE_SPEC}" == *.whl && -f "${PACKAGE_SPEC}" ]]; then
      PACKAGE_SPEC="${PACKAGE_SPEC}[mcp]"
    fi
  elif [[ -n "${OPENCLIPS_CORE_REF:-}" ]]; then
    FALLBACK_SPEC="openclips-core[mcp] @ git+${REPO_URL}@${OPENCLIPS_CORE_REF}"
  else
    FALLBACK_SPEC="openclips-core[mcp] @ git+${REPO_URL}@v${PLUGIN_VERSION}"
  fi
  STAMP_KEY="remote:${PACKAGE_SPEC}:${PLUGIN_VERSION}"
fi

_venv_ready() {
  local vdir="$1"
  local stamp="$2"
  local py
  py="$(_venv_python "${vdir}")"
  [[ -x "${py}" ]] || return 1
  [[ -f "${stamp}" ]] || return 1
  [[ "$(cat "${stamp}" 2>/dev/null || true)" == "${3:-${STAMP_KEY}}" ]] || return 1
  "${py}" -I -c "import core.mcp, mcp, fontTools" >/dev/null 2>&1
}

# Fast path: reuse a pre-warmed shared venv (created by `install.sh` or another host) when versions match.
SHARED_STAMP="${STAMP_KEY}"
if [[ "${INSTALL_EDITABLE}" == "1" && -n "${CLAUDE_PLUGIN_DATA:-}" ]]; then
  # Claude may load a marketplace plugin directly from its repository.
  SHARED_STAMP="remote:openclips-core[mcp]==${PLUGIN_VERSION}:${PLUGIN_VERSION}"
fi
if [[ "${DATA_DIR}" != "${SHARED_DATA_DIR}" ]] \
  && _venv_ready "${SHARED_DATA_DIR}/venv" "${SHARED_DATA_DIR}/.installed-spec" "${SHARED_STAMP}"; then
  _exec_venv "${SHARED_DATA_DIR}/venv" "$@"
fi

VENV_DIR="${DATA_DIR}/venv"
STAMP_FILE="${DATA_DIR}/.installed-spec"
LOCK_DIR="${DATA_DIR}/.install.lock"

_needs_install() {
  ! _venv_ready "${VENV_DIR}" "${STAMP_FILE}"
}

_release_lock() {
  rm -rf "${LOCK_DIR}" 2>/dev/null || true
}

_lock_is_stale() {
  local waited="$1"
  local pid_file="${LOCK_DIR}/pid"
  if [[ -f "${pid_file}" ]]; then
    local owner_pid
    owner_pid="$(cat "${pid_file}" 2>/dev/null || true)"
    if [[ "${owner_pid}" =~ ^[0-9]+$ ]]; then
      # If the recorded PID is no longer alive, the lock was orphaned by a crash or SIGKILL.
      kill -0 "${owner_pid}" 2>/dev/null || return 0
      return 1
    fi
  fi
  # No valid PID recorded (legacy lock or crash before writing pid): clear after 5 s grace period.
  (( waited >= 5 ))
}

_acquire_lock() {
  local waited=0
  while ! mkdir "${LOCK_DIR}" 2>/dev/null; do
    if [[ ! -w "${DATA_DIR}" ]] || (( waited >= 60 )); then
      _log "[openclips] Could not acquire ${LOCK_DIR}. Check write access or retry after the other install finishes."
      exit 1
    fi
    if _lock_is_stale "${waited}"; then
      _log "[openclips] Clearing stale install lock ${LOCK_DIR} (waited ${waited}s)"
      rm -rf "${LOCK_DIR}" || exit 1
      continue
    fi
    if (( waited == 0 || waited % 5 == 0 )); then
      _log "[openclips] Waiting for another OpenClips install to finish (${waited}s)..."
    fi
    sleep 1
    waited=$((waited + 1))
  done
  printf '%s' "$$" > "${LOCK_DIR}/pid" 2>/dev/null || true
  trap '_release_lock' EXIT INT TERM HUP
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

_install_spec() {
  local use_uv="$1"
  local spec="$2"
  local py
  py="$(_venv_python "${VENV_DIR}")"
  if [[ "${use_uv}" == "1" ]]; then
    if [[ "${INSTALL_EDITABLE}" == "1" ]]; then
      uv pip install --python "${py}" --editable "${spec}" >>"${STARTUP_LOG}" 2>&1
    else
      uv pip install --python "${py}" --upgrade "${spec}" >>"${STARTUP_LOG}" 2>&1
    fi
  else
    if [[ "${INSTALL_EDITABLE}" == "1" ]]; then
      "${py}" -m pip install --quiet --disable-pip-version-check --editable "${spec}" >>"${STARTUP_LOG}" 2>&1
    else
      "${py}" -m pip install --quiet --disable-pip-version-check --upgrade "${spec}" >>"${STARTUP_LOG}" 2>&1
    fi
  fi
}

if _needs_install; then
  _acquire_lock
  if _needs_install; then
    _log "[openclips] Installing runtime (${PLUGIN_VERSION}) into ${VENV_DIR}..."
    USE_UV=0
    if command -v uv >/dev/null 2>&1; then
      USE_UV=1
      uv venv --python ">=3.12" --allow-existing "${VENV_DIR}" >>"${STARTUP_LOG}" 2>&1
    else
      PYTHON_BIN="$(_find_python312 || true)"
      if [[ -z "${PYTHON_BIN}" ]]; then
        _log "[openclips] Error: uv or Python 3.12+ not found on PATH."
        _log "[openclips] Fix: run 'curl -fsSL https://raw.githubusercontent.com/openclips/skills/main/install.sh | bash' (or install uv: 'curl -LsSf https://astral.sh/uv/install.sh | sh')."
        exit 1
      fi
      "${PYTHON_BIN}" -m venv "${VENV_DIR}" >>"${STARTUP_LOG}" 2>&1
    fi
    if ! _install_spec "${USE_UV}" "${PACKAGE_SPEC}"; then
      if [[ -n "${FALLBACK_SPEC:-}" ]]; then
        _log "[openclips] Primary package install failed (see ${STARTUP_LOG}); trying pinned release ${FALLBACK_SPEC}..."
        if ! _install_spec "${USE_UV}" "${FALLBACK_SPEC}"; then
          _log "[openclips] Error: failed to install OpenClips runtime. Inspect ${STARTUP_LOG}."
          exit 1
        fi
      else
        _log "[openclips] Error: failed to install OpenClips runtime from ${PACKAGE_SPEC}. Inspect ${STARTUP_LOG}."
        exit 1
      fi
    fi
    printf '%s' "${STAMP_KEY}" > "${STAMP_FILE}"
  fi
  _release_lock
  trap - EXIT INT TERM HUP
fi

_exec_venv "${VENV_DIR}" "$@"
