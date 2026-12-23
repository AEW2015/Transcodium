#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
nice -n 15 "$PY" -B score.py "$@"
nice -n 15 "$PY" -B check_schedule.py
nice -n 15 "$PY" -B audit.py
