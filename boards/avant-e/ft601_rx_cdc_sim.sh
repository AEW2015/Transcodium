#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if [[ $# != 2 ]]; then
    printf 'Usage: %s REFERENCE_DIR BUILD_DIR\n' "$0" >&2
    exit 2
fi
board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
reference=$(realpath -e -- "$1")
output=$(realpath -m -- "$2")
mkdir -- "$output"
verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-2}" \
    --top-module ft601_rx_cdc_tb --Mdir "$output/obj" \
    "$board/ft601_rx_cdc_tb.sv" "$board/ft601_rx_cdc_tb.cpp" \
    "$reference/design/demos/ov5647/ft601_bridge.v" "$board/avant_usb_mailbox.sv" \
    > "$output/build.log" 2>&1
"$output/obj/Vft601_rx_cdc_tb" | tee "$output/replay.log"
