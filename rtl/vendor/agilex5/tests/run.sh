#!/usr/bin/env bash
set -euo pipefail

if (( $# > 2 )); then
    echo "Usage: $0 [build_directory [motion_trace.tsv]]" >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
rtl=$(dirname "$here")
out=${1:-$(mktemp -d)}
mkdir -p "$out"
echo "Tensor filter regression output: $out"
args=()
if (( $# == 2 )); then
    args+=("+trace=$2")
fi

for backend in 0 1 2; do
    build="$out/backend-$backend"
    "${VERILATOR:-verilator}" --binary --timing --assert --top-module filter_tb \
        -GBACKEND="$backend" --Mdir "$build" \
        "$rtl/hevc_luma_pair.sv" "$rtl/hevc_luma_resident.sv" \
        "$here/tensor_gate_model.sv" "$here/filter_tb.sv"
    "$build/Vfilter_tb" "${args[@]}" | tee "$build/result.log"
    grep -q "^FILTER_PASS backend=$backend " "$build/result.log"
    if (( $# == 2 )); then
        grep -q "^TRACE_PASS backend=$backend " "$build/result.log"
    fi
done
