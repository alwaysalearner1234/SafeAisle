#!/usr/bin/env bash
# SafeAisle one-shot launcher: deps -> demo videos -> dashboard build -> API.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

PORT="${PORT:-12000}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
VENV="${VENV:-.venv}"

echo "==> SafeAisle starting (port ${PORT})"

if [ ! -d "${VENV}" ]; then
  echo "==> creating virtualenv ${VENV}"
  "${PYTHON_BIN}" -m venv "${VENV}"
fi
# shellcheck disable=SC1091
source "${VENV}/bin/activate"

if [ ! -f "${VENV}/.deps-ok" ] || [ requirements.txt -nt "${VENV}/.deps-ok" ]; then
  echo "==> installing python dependencies"
  python -m pip install --quiet --upgrade pip
  python -m pip install --quiet -r requirements.txt
  if [ "${INSTALL_FULL_STACK:-0}" = "1" ]; then
    echo "==> installing optional YOLOv8 / ByteTrack / OSNet stack"
    python -m pip install --quiet -r requirements-full.txt
  fi
  touch "${VENV}/.deps-ok"
fi

if [ ! -f videos/cam_01_aisle.mp4 ] || [ ! -f videos/cam_02_corridor_checkout.mp4 ] || [ ! -f videos/cam_03_staff_exit.mp4 ]; then
  echo "==> generating synthetic demo videos"
  python -m cv_pipeline.generate_sample_videos
fi

if [ ! -f frontend/dist/index.html ]; then
  echo "==> building dashboard"
  ( cd frontend \
      && (npm ci --no-audit --no-fund >/dev/null 2>&1 || npm install --no-audit --no-fund) \
      && npm run build )
fi

echo "==> dashboard:  http://localhost:${PORT}"
echo "==> API docs:   http://localhost:${PORT}/docs"
exec uvicorn backend.main:app --host 0.0.0.0 --port "${PORT}" --log-level "${SAFEAISLE_LOG_LEVEL:-info}"
