#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
PY="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
for mode in "$@";do
    "$PY" -B trial.py "$mode" --regional --binary runtime --scenes 01,02,03,04,05,06,07,08,09,10,11,12,13,14,15,16 -j 2 -n 30
    "$PY" -B rank.py
done
