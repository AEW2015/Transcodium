#!/bin/bash
# Additional lower cadence profiles with the same source time and nominal wire rate.
set -euo pipefail
cd "$(dirname "$0")"
PY=$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python
while [[ $(find evidence/sim -name encode.json | wc -l) -lt 125 ]]; do sleep 5; done
for a in B A; do
  "$PY" -B sweep.py "$a" --heights 360 480 --rates 24 20 15 --group alt -j 5 >"evidence/alt-$a.log" 2>&1
done
