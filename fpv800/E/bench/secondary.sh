#!/bin/bash
# Idempotent scoring of the native requester runs. No hardware.
set -euo pipefail
cd "$(dirname "$0")/../.."
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
groups=(rtlH-shared rtlJ-shared rtlE rtlF rtlG-shared rtlK-shared)
nice -n 10 "$py" -B E/bench/score_runs.py -j "${1:-2}" --large 1 "${groups[@]}" >E/build/score-requesters.log
nice -n 10 "$py" -B E/bench/native_metrics.py "${groups[@]}" >E/build/native-requesters.log
python3 -B E/bench/protocol.py "${groups[@]}" >E/results/requester-protocol.json
