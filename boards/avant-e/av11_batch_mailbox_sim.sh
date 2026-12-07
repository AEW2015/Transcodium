#!/usr/bin/env bash
# SPDX-License-Identifier: 0BSD
set -euo pipefail

if [[ $# != 1 ]]; then
    printf 'Usage: %s OUTPUT_DIR\n' "$0" >&2
    exit 2
fi

board=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
mkdir -- "$1"
output=$(realpath -- "$1")
flags=(-GINPUT_BYTES=131072 -GUSB_PACKET_WORDS=256 -GMAX_PICTURE_BYTES=262144 -GBATCH_STALL_CYCLES=256
       "-GTRACE_BLOCK=1'b1" "-GPROFILE=1'b1" "-GSHORT_REPLY=1'b1" "-GEARLY_INPUT=1'b1"
       "-GWORD_COUNT_INPUT=1'b1" "-GPREFETCH_INPUT=1'b1")
tests="-DSUPERSPEED_MAILBOX_TEST -DWORD_COUNT_128K_MAILBOX_TEST -DTRACE_MAILBOX_TEST -DPROFILE_MAILBOX_TEST -DPICTURE_LIMIT_MAILBOX_TEST -DCOMPACT_MAILBOX_TEST"

for batching in 0 1; do
    cflags=$tests
    if [[ $batching == 1 ]]; then
        cflags+=" -DBATCH_MAILBOX_TEST"
    fi
    build="$output/mailbox-$batching"
    verilator --cc --exe --build --assert -Wno-fatal -j "${JOBS:-2}" --top-module avant_stream_mailbox \
        --Mdir "$build" "${flags[@]}" "-GBATCH_INPUT=1'b$batching" -CFLAGS "$cflags" \
        "$board/avant_stream_mailbox.sv" "$board/stream_mailbox_tb.cpp" > "$build.build.log" 2>&1
    "$build/Vavant_stream_mailbox"
done
