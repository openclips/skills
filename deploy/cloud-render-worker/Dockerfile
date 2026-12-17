# Cloud Linux Render Worker & Multi-Tenant Streamable HTTP MCP Server
#
# Zero-machine-font Linux container design:
# - Bundled kit font shelf only (`EFFECTCRAFT_FONT_DIRS=/app/kit/fonts`)
# - Every system font deleted and verified (`fc-list | wc -l` == 0) to guarantee zero font drift
# - Pinned HyperFrames (`hyperframes@0.9.75`) pre-cached on Node 22.12.0 with Chromium
# - Optional pinned EffectCraft Linux binary (`EFFECTCRAFT_VERSION=0.25.1`) via build-arg
FROM python:3.12-slim

ARG NODE_VERSION=22.12.0
ARG HYPERFRAMES_VERSION=0.9.75
ARG EFFECTCRAFT_VERSION=0.25.1
# Optional URL to a Linux release tarball/binary of `effectcraft-cli` (pinned to EFFECTCRAFT_VERSION).
# When omitted, the worker automatically falls back to HyperFrames for HTML/vertical renders.
ARG EFFECTCRAFT_DOWNLOAD_URL=""

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/node/bin:${PATH}" \
    PUPPETEER_SKIP_DOWNLOAD=1 \
    PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium \
    CHROME_PATH=/usr/bin/chromium \
    DO_NOT_TRACK=1 \
    HYPERFRAMES_NO_TELEMETRY=1 \
    HYPERFRAMES_NO_UPDATE_CHECK=1 \
    HYPERFRAMES_NO_AUTO_INSTALL=1 \
    HYPERFRAMES_SKIP_SKILLS=1 \
    NO_UPDATE_NOTIFIER=1 \
    EFFECTCRAFT_FONT_DIRS=/app/kit/fonts \
    OPENCLIPS_WORKSPACE=/var/lib/openclips/workspaces

# System packages required for Chromium/HyperFrames, FFmpeg media pipeline, and font verification.
RUN apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends \
        ca-certificates \
        curl \
        xz-utils \
        fontconfig \
        chromium \
        ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install Node.js 22.12.0 and pre-cache pinned hyperframes@0.9.75 into npm's cache.
RUN arch="$(dpkg --print-architecture)" \
    && case "$arch" in \
        amd64) node_arch=x64 ;; \
        arm64) node_arch=arm64 ;; \
        *) echo "Unsupported architecture: $arch" >&2; exit 4 ;; \
    esac \
    && curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${node_arch}.tar.xz" \
        | tar -xJ -C /opt \
    && ln -sfn "/opt/node-v${NODE_VERSION}-linux-${node_arch}" /opt/node \
    && (cd /tmp && npx --yes "hyperframes@${HYPERFRAMES_VERSION}" --version)

# Optionally install pinned effectcraft-cli (0.25.1) for native Linux vertical renders when provided.
RUN if [ -n "${EFFECTCRAFT_DOWNLOAD_URL}" ]; then \
        mkdir -p /tmp/effectcraft \
        && curl -fsSL "${EFFECTCRAFT_DOWNLOAD_URL}" -o /tmp/effectcraft/pkg \
        && (tar -xf /tmp/effectcraft/pkg -C /tmp/effectcraft 2>/dev/null || cp /tmp/effectcraft/pkg /tmp/effectcraft/effectcraft-cli) \
        && bin_path="$(find /tmp/effectcraft -type f -name 'effectcraft-cli' | head -n 1)" \
        && test -n "${bin_path}" \
        && install -m 0755 "${bin_path}" /usr/local/bin/effectcraft-cli \
        && effectcraft-cli --version | grep -q "${EFFECTCRAFT_VERSION}" \
        && rm -rf /tmp/effectcraft; \
    fi

# Strip ALL machine/system fonts so neither EffectCraft nor Chromium can ever fall back to OS fonts.
RUN for folder in /usr/share/fonts /usr/local/share/fonts /root/.fonts /root/.local/share/fonts; do \
        if [ -d "$folder" ]; then find "$folder" -type f -delete; fi; \
    done \
    && fc-cache -f \
    && test "$(fc-list | wc -l)" -eq 0

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY kit/ /app/kit/
COPY . /app
RUN test -d /app/kit/fonts && mkdir -p /var/lib/openclips/workspaces

EXPOSE 8765

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8765/ready || exit 1

CMD ["python", "-m", "core.mcp", "--http", "--host", "0.0.0.0", "--port", "8765"]
