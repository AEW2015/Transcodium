#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
exec taskset --cpu-list 3,4 "$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python" -B verify.py "$@"
