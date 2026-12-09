#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
out=${SCU200_AV1_WINDOWED_WORD_OUT:-"$root/work/av1-windowed-word-ddr"}
mkdir -p "$out"
cd "$out"
xvlog --sv "$root/rtl/common/pitched_word_ddr.sv" "$root/rtl/common/av1_window_store.sv" \
    "$root/rtl/common/av1_windowed_word_ddr.sv" "$root/tests/queued_shared_ddr_model.sv" \
    "$root/tests/av1_windowed_word_ddr_tb.sv" > compile.log 2>&1
xelab av1_windowed_word_ddr_tb -mt off -s av1_windowed_word_ddr > elaborate.log 2>&1
timeout 30s xsim av1_windowed_word_ddr -runall -log xsim.log
grep -q '^AV1_WINDOWED_WORD_DDR_PASS ' xsim.log
