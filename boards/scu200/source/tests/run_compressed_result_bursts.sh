#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
out=${1:?Supply a new result directory}
frame_bytes=${2:-32797}
response_cycles=${3:-24}
[[ $frame_bytes =~ ^[1-9][0-9]*$ && $response_cycles =~ ^[1-9][0-9]*$ ]]
if [[ -n ${VIVADO_ROOT:-} ]]; then export PATH="$VIVADO_ROOT/bin:$PATH"; fi
mkdir -- "$out"
cd "$out"

timeout 30s xvlog --sv "$root/tests/compressed_result_burst_tb.sv" \
    "$root"/rtl/common/{bytes_packet,axi_video_dual,packet_ddr_buffer,compressed_result_slots}.sv \
    >compile.log 2>&1
for pair in 1:1 16:1 1:16 16:16; do
    write=${pair%:*}
    read=${pair#*:}
    name="result_w${write}_r${read}"
    timeout 45s xelab compressed_result_burst_tb -mt off -generic_top "WRITE_BEATS=$write" \
        -generic_top "READ_BEATS=$read" -generic_top "FRAME_BYTES=$frame_bytes" \
        -generic_top "RESPONSE_CYCLES=$response_cycles" -s "$name" >"$name.elab.log" 2>&1
    timeout --kill-after=5s 240s xsim "$name" -runall -log "$name.log" >"$name.stdout" 2>&1
    grep '^RESULT_BURST_PASS ' "$name.log"
done
