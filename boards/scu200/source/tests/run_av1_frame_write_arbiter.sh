#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
out=${SCU200_AV1_WRITE_ARBITER_OUT:-"$root/work/av1-frame-write-arbiter"}
mkdir -p "$out"
cd "$out"
xvlog --sv "$root/rtl/common/av1_frame_write_arbiter.sv" "$root/tests/av1_frame_write_arbiter_tb.sv" \
    > compile.log 2>&1
xelab av1_frame_write_arbiter_tb -mt off -s av1_frame_write_arbiter > elaborate.log 2>&1
timeout 20s xsim av1_frame_write_arbiter -runall -log xsim.log
grep -q '^AV1_FRAME_WRITE_ARBITER_PASS ' xsim.log
