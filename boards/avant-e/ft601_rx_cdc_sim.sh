#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if [[ $# != 2 && $# != 3 ]]; then
    printf 'Usage: %s REFERENCE_DIR BUILD_DIR [mailbox|fifo|fifo-registered]\n' "$0" >&2
    exit 2
fi
case ${3:-mailbox} in
    mailbox) fifo=0; registered=0 ;;
    fifo) fifo=1; registered=0 ;;
    fifo-registered) fifo=1; registered=1 ;;
    *) printf 'Unknown FT601 receive path %s\n' "$3" >&2; exit 2 ;;
esac
board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
reference=$(realpath -e -- "$1")
output=$(realpath -m -- "$2")
mkdir -- "$output"
verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-2}" \
    --top-module ft601_rx_cdc_tb --Mdir "$output/obj" \
    "-GFAST_RX=1'b$fifo" "-GREGISTER_OUTPUT=1'b$registered" \
    -CFLAGS "-DFT601_RX_FIFO_TEST=$fifo -DFT601_FIFO_REGISTER_TEST=$registered" \
    "$board/ft601_rx_cdc_tb.sv" "$board/ft601_rx_cdc_tb.cpp" \
    "$reference/design/demos/ov5647/ft601_bridge.v" "$board/avant_usb_mailbox.sv" \
    > "$output/build.log" 2>&1
"$output/obj/Vft601_rx_cdc_tb" | tee "$output/replay.log"
