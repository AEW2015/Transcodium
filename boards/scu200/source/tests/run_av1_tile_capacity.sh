#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p "$root/work"
out=${SCU200_TILE_CAPACITY_OUT:-$(mktemp -d "$root/work/av1-tile-capacity.XXXXXX")}
mkdir -p "$out"
cd "$out"

PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$root/tests" python3 "$root/tests/av1_tile_capacity_vectors.py" | tee vectors.log
vivado_root=$(dirname "$(dirname "$(realpath "$(command -v vivado)")")")
xvlog --sv "$vivado_root/data/ip/xpm/xpm_memory/hdl/xpm_memory.sv" > compile.log 2>&1
xvlog "$vivado_root/data/verilog/src/glbl.v" >> compile.log 2>&1
xvlog --sv "$root"/rtl/common/{tile_bytes,entropy_step,av1_frame_packet,av1_hd_headers}.sv \
    "$root/tests/av1_tile_capacity_tb.sv" >> compile.log 2>&1
xelab av1_tile_capacity_tb glbl -L unisims_ver -mt off -s tile_capacity > elaborate.log 2>&1
timeout --kill-after=5s 180s xsim tile_capacity -runall -log xsim.log
grep -q '^AV1_TILE_CAPACITY_PASS ' xsim.log
cmp golden.obu encoded.obu
