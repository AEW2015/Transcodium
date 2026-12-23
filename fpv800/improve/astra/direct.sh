#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
taskset --cpu-list 5 "$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python" -B direct.py
