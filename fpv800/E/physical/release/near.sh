#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
[[ $1 == K || $1 == H ]]
base=$1/build
python3 -B E/physical/cdc/near_reset.py "$base/dma" "$base/near"
python3 -B - "$base" <<'PY'
from pathlib import Path
from hashlib import sha256
from E.physical.tx.stage import patch
import sys
b=Path(sys.argv[1])
f=b/'near/rtl/bridge_top.sv'
f.write_text(patch(f.read_text()))
for name,digest in [('bridge_top.sv','0f3828088ecfc9c0bd2ae2994520e9de15540af0011514c55b350096f3e2c9e4'),
                    ('board_top.sv','022311df6d15b48ab84d97b15feba2b8cdcefa7549c5aa7abf9856c6fd8eeffb'),
                    ('dma_bench_wide.sv','084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b'),
                    ('bridge.pdc','dec41bc3af58d1898b9871161b5c978bb16a66113a4ec723a7c2fd8ec88c47f9')]:
    assert sha256((f.parent/name).read_bytes()).hexdigest()==digest,name
PY
cd "$1"
build/near/fpga/build.sh map --ip-dir "$PWD/build/near/ip" --out "$PWD/build/map6" --docker lattice-radiant-2026.1:latest --license-file "$HOME/lattice/lic.dat"
