#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
exec taskset -c 0,1 nice -n 10 "$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python" -B measure.py "$@"
