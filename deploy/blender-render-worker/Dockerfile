# Dedicated Blender 5.x + rust-blender-mcp 3D Floor Plan Render Worker
#
# Kept intentionally separate from `deploy/cloud-render-worker/Dockerfile` so the primary
# Chromium/HyperFrames/Three.js Studio worker stays lightweight and fast-booting while heavy
# Cycles raytraced hero renders and `.blend` generation scale independently on CPU or GPU nodes.
FROM ubuntu:24.04

ARG BLENDER_VERSION=5.3.0
ARG BLENDER_URL=""
ARG RUST_BLENDER_MCP_VERSION=0.5.5

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OPENCLIPS_BLENDER_BIN=/opt/blender/blender \
    OPENCLIPS_RUST_BLENDER_MCP_BIN=/usr/local/bin/rust-blender-mcp \
    OPENCLIPS_WORKSPACE=/var/lib/openclips/workspaces

RUN apt-get update -qq \
    && apt-get install -y -qq --no-install-recommends \
        ca-certificates \
        curl \
        xz-utils \
        python3 \
        python3-pip \
        python3-venv \
        libx11-6 \
        libxi6 \
        libxxf86vm1 \
        libxfixes3 \
        libxrender1 \
        libgl1 \
        libglu1-mesa \
        libsm6 \
        libxkbcommon0 \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# Install Blender (supply BLENDER_URL for pinned Linux tarball release; falls back to official download URL pattern)
RUN arch="$(dpkg --print-architecture)" \
    && case "$arch" in \
        amd64) bl_arch="linux-x64"; mcp_arch="x86_64-unknown-linux-gnu" ;; \
        arm64) bl_arch="linux-arm64"; mcp_arch="aarch64-unknown-linux-gnu" ;; \
        *) echo "Unsupported architecture: $arch" >&2; exit 4 ;; \
    esac \
    && short_ver="$(echo "${BLENDER_VERSION}" | cut -d. -f1-2)" \
    && url="${BLENDER_URL:-https://download.blender.org/release/Blender${short_ver}/blender-${BLENDER_VERSION}-${bl_arch}.tar.xz}" \
    && mkdir -p /opt/blender \
    && curl -fsSL "${url}" | tar -xJ --strip-components=1 -C /opt/blender \
    && /opt/blender/blender --version \
    && curl -fsSL "https://github.com/EL4CTEO/rust-blender-mcp/releases/download/v${RUST_BLENDER_MCP_VERSION}/rust-blender-mcp-${mcp_arch}.tar.gz" \
        -o /tmp/rbm.tar.gz \
    && mkdir -p /tmp/rbm \
    && tar -xzf /tmp/rbm.tar.gz -C /tmp/rbm \
    && bin_path="$(find /tmp/rbm -type f -name 'rust-blender-mcp' | head -n 1)" \
    && install -m 0755 "${bin_path}" /usr/local/bin/rust-blender-mcp \
    && (find /tmp/rbm -type f -name 'libbmcp_bridge.so' -exec install -m 0755 {} /usr/local/lib/ \; || true) \
    && rm -rf /tmp/rbm /tmp/rbm.tar.gz \
    && /usr/local/bin/rust-blender-mcp install --blender /opt/blender/blender || true

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN python3 -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r /app/requirements.txt
ENV PATH="/opt/venv/bin:${PATH}"

COPY . /app
RUN mkdir -p /var/lib/openclips/workspaces

CMD ["python", "-c", "import json; from adapters import scene3d; print(json.dumps(scene3d.capabilities(), indent=2))"]
