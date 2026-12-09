#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
out=${SCU200_AV1_WINDOW_OUT:-"$root/work/av1-window-store"}
read_credits=${SCU200_AV1_WINDOW_READ_CREDITS:-4}
mkdir -p "$out"
cd "$out"
xvlog --sv "$root/rtl/common/av1_window_store.sv" "$root/tests/av1_window_store_tb.sv" \
    > compile.log 2>&1
xelab av1_window_store_tb -generic_top "READ_CREDITS=$read_credits" -mt off -s av1_window_store \
    > elaborate.log 2>&1
timeout 30s xsim av1_window_store -runall -log xsim.log
grep -q '^AV1_WINDOW_STORE_PASS ' xsim.log
