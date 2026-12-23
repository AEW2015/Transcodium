#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
sha256sum --check --quiet two.sha256
py=$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python
for mode in mixtwo mix; do
  "$py" -B experiment.py "$mode" --gain 1 --cost 5 --aq 15 -n 90 --scene 01 02 -j 2
done
python3 -B aq.py
