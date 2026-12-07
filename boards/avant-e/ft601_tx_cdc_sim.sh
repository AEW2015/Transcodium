#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if [[ $# != 3 ]]; then
    printf 'Usage: %s REFERENCE_DIR BUILD_DIR mailbox|fifo\n' "$0" >&2
    exit 2
fi
case $3 in
    mailbox) fifo=0 ;;
    fifo) fifo=1 ;;
    *) printf 'Unknown FT601 transmit path %s\n' "$3" >&2; exit 2 ;;
esac
board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
reference=$(realpath -e -- "$1")
output=$(realpath -m -- "$2")
mkdir -- "$output"
verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-2}" \
    --top-module ft601_tx_cdc_tb --Mdir "$output/obj" \
    "-GFAST_TX=1'b$fifo" -CFLAGS "-DFT601_TX_FIFO_TEST=$fifo" \
    "$board/ft601_tx_cdc_tb.sv" "$board/ft601_tx_cdc_tb.cpp" \
    "$reference/design/demos/ov5647/ft601_bridge.v" "$board/avant_usb_mailbox.sv" \
    > "$output/build.log" 2>&1
"$output/obj/Vft601_tx_cdc_tb" | tee "$output/replay.log"
