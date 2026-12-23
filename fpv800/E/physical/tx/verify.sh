#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B stage.py
iv=${IVROOT:-$HOME/gamebub-streaming-prototype/tools/sysroot/usr}
ivl="$iv/lib/x86_64-linux-gnu/ivl"
yo=${YOROOT:-$HOME/gamebub-tools/yowasp-jpeg}
env PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$yo" YOWASP_MOUNT="/tx=$PWD" "$yo/bin/yowasp-yosys" -s /tx/prove.ys >build/prove.log 2>&1
grep 'Equivalence successfully proven' build/prove.log
TMPDIR=$PWD/build "$iv/bin/iverilog" -B "$ivl" -g2012 -s check_tx -o build/compare build/reference.sv build/candidate.sv compare.sv
nice -n 15 "$iv/bin/vvp" -M "$ivl" build/compare | tee build/sim.log
grep -q '^PASS' build/sim.log
sha256sum stage.py verify.sh compare.sv prove.ys bridge.patch build/{reference,candidate,bridge_top}.sv build/{prove,sim}.log >build/sha256.txt
