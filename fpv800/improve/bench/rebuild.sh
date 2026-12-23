#!/usr/bin/env bash
# Replay numerical checks only. This script never accesses the board or reconstructs video files.
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${PY:-$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python}"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$PY" -B improve/bench/test.py
"$PY" -B improve/bench/limit.py
"$PY" -B improve/sol/verify.py
"$PY" -B improve/astra/audit.py
"$PY" -B improve/terra/verify.py
"$PY" -B improve/bench/baseline.py
"$PY" -B improve/bench/results.py tune tuneF tuneH --screen
"$PY" -B improve/bench/compare.py
read -r f h <improve/results/selection.txt
[[ $f =~ ^[a-z]+F$ && $h =~ ^[a-z]+H$ ]]
"$PY" -B improve/bench/results.py final "$f" "$h"
"$PY" -B improve/bench/receiver_report.py final
"$PY" -B improve/bench/check.py
"$PY" -B improve/bench/repeat.py
"$PY" -B improve/bench/routes.py
"$PY" -B improve/bench/capacity.py
python3 -B improve/bench/charts.py
python3 -B improve/bench/radar.py
"$PY" -B improve/bench/book.py
"$PY" -B improve/bench/package.py
