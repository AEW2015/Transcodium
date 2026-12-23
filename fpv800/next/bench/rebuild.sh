#!/usr/bin/env bash
# Recompute the comparison from retained receipts. Never opens the FPGA or the camera.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PY="${PY:-$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$PY" -B next/bench/results.py pressure pressureF retryF pressureH --screen
"$PY" -B next/bench/results.py balance balanceF balanceH --screen
"$PY" -B next/bench/results.py unguarded baseF baseH
"$PY" -B next/bench/results.py whole guardF guardH
"$PY" -B next/bench/results.py wholeH finalH
"$PY" -B next/bench/results.py loaded splitH
"$PY" -B next/bench/results.py base equalF equalH
"$PY" -B next/bench/results.py final pilotF pilotH
"$PY" -B next/bench/compare.py guardF guardH finalH splitH equalF equalH pilotF pilotH
"$PY" -B next/bench/repeat.py
python3 -B next/sol/verify.py
python3 -B next/terra/repeat/audit.py
python3 -B next/bench/charts.py
"$PY" -B next/bench/book.py
"$PY" -B next/bench/verify.py
