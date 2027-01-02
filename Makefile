VENV := .venv
PYTHON := $(VENV)/bin/python

.PHONY: setup doctor check

setup:
	@set -e; \
	if command -v uv >/dev/null 2>&1; then \
	  echo "[openclips] Creating $(VENV) with uv (Python >=3.12)..."; \
	  uv venv --python ">=3.12" --allow-existing "$(VENV)"; \
	  uv pip install --python "$(PYTHON)" -r requirements.txt; \
	else \
	  PY=""; \
	  for cand in python3.14 python3.13 python3.12 python3; do \
	    if command -v "$$cand" >/dev/null 2>&1 && "$$cand" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)" >/dev/null 2>&1; then \
	      PY="$$cand"; break; \
	    fi; \
	  done; \
	  if [ -z "$$PY" ]; then \
	    echo "[openclips] Error: Python 3.12+ or uv is required on PATH." >&2; exit 1; \
	  fi; \
	  echo "[openclips] Creating $(VENV) with $$PY..."; \
	  "$$PY" -m venv "$(VENV)"; \
	  "$(PYTHON)" -m pip install --upgrade pip; \
	  "$(PYTHON)" -m pip install -r requirements.txt; \
	fi; \
	if command -v npx >/dev/null 2>&1; then \
	  echo "[openclips] Caching HyperFrames renderer (hyperframes@0.9.75)..."; \
	  npx --yes hyperframes@0.9.75 --version >/dev/null 2>&1 || echo "[openclips] Warning: could not pre-cache hyperframes@0.9.75 (offline?); run 'npx --yes hyperframes@0.9.75 --version' once online."; \
	else \
	  echo "[openclips] Note: Node.js (npx) not found — install Node.js 22+ for local HyperFrames video/static rendering."; \
	fi
	@if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then \
	  echo "[openclips] Installing local ffmpeg/ffprobe (no Homebrew/sudo needed)..."; \
	  $(PYTHON) -m adapters.audio --ensure-ffmpeg || echo "[openclips] Warning: could not auto-install local ffmpeg/ffprobe (offline?); install ffmpeg manually."; \
	fi
	@if [ -f .githooks/install.sh ]; then sh .githooks/install.sh; fi
	@$(PYTHON) tools/doctor.py

doctor:
	@test -x "$(PYTHON)" || { echo "[FAIL] Missing local Python runtime. Run make setup first."; exit 1; }
	@$(PYTHON) tools/doctor.py

check:
	$(PYTHON) tools/validate.py
	@if $(PYTHON) -c "import xdist" >/dev/null 2>&1; then \
	  $(PYTHON) -m pytest -n auto -q \
	    --ignore=tests/test_core_drawing.py \
	    --ignore=tests/test_core_clients.py \
	    --ignore=tests/test_phase2a_async_video_render.py && \
	  $(PYTHON) -m pytest -q \
	    tests/test_core_drawing.py \
	    tests/test_core_clients.py \
	    tests/test_phase2a_async_video_render.py; \
	else \
	  $(PYTHON) -m pytest -q; \
	fi
