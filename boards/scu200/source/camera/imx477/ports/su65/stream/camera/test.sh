#!/usr/bin/env bash
# Test the unthrottled YUYV input and the planar handoff, including recovery.
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
root=${SCU200_IVERILOG_ROOT:-}
if [[ -n $root ]]; then
    root=$(realpath -e "$root")
    lib="$root/lib/x86_64-linux-gnu/ivl"
    compile=("$root/bin/iverilog" -B "$lib")
    simulate=("$root/bin/vvp" -M "$lib")
else
    compile=(iverilog)
    simulate=(vvp)
fi
image=$(mktemp "${TMPDIR:-/tmp}/su65-ingress.XXXXXXXX")
trap 'rm -f -- "$image"' EXIT
"${compile[@]}" -g2012 -s ingress_tb -o "$image" "$here/../../../../rtl/imx477_av1_source.sv" \
    "$here/imx477_stream_ingress.sv" "$here/ingress_tb.sv"
"${simulate[@]}" "$image"
