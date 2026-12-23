#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
sha256sum --check --quiet two.sha256
py=$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python
"$py" -B experiment.py mixtwo --gain 1 --cost 5 --aq 15 -n 30 --scene {03..16} -j 2
python3 -B suite.py
