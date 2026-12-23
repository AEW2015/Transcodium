#!/bin/bash
# Prefix-only simulation with the full matched H PCIe requester.
set -euo pipefail
cd "$(dirname "$0")"
PY=${PY:-"$HOME/amd-docker/scu200/pcie-lite-dma/build/camera/notebook-venv/bin/python"}
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$PY" -B - <<'PY'
import itertools
from concurrent.futures import ThreadPoolExecutor
import compare
import tune as t
assert t.sha(t.BIN)=='e2686f2226fdb9ad94ab33e75b825d78dcc48e222b9e64bc0e82b6bf79260159'
t.Original=t.Trial
t.Trial=compare.PolicyAdapter
jobs=[('dma-final',f'{i:02}',0,60 if i<=2 else 30,854,480) for i in range(1,17)]
with ThreadPoolExecutor(4) as pool:list(pool.map(t.run,jobs))
PY
