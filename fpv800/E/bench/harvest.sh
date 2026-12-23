#!/bin/bash
# Rebuild derived CSVs and charts from the recordings and already scored scenes.
# This script is offline. No bitstream loading, device access or simulation.
set -euo pipefail
cd "$(dirname "$0")/../.."
py="$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
"$py" -B E/bench/measurements.py >E/build/measure.log
"$py" -B E/bench/matched.py
python3 -B E/bench/implementation.py >E/build/routes.log
"$py" -B E/bench/evidence.py
"$py" -B E/bench/commits.py
"$py" -B E/bench/modes.py
python3 -B E/bench/phases.py
python3 -B E/bench/plot.py >E/build/plot.log
python3 -B E/bench/impact.py
if [[ ${1:-} == --book ]]; then "$py" -B E/bench/book.py; fi
