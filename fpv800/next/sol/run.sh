#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
exec "$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python" -B measure.py "$@"
