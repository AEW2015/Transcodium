#!/usr/bin/env bash
# Run on a throwaway copy, leaving the candidate untouched.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
src="${1:?usage: test.sh pristine-staged-candidate-root}"
work="$(mktemp -d "${TMPDIR:-/tmp}/su65-sim.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/rtl/common" "$work/vivado"
cp "$src"/rtl/common/{pcie_queued_codec_transport,codec_clock_bridge,queued_codec_bar,queued_codec_cq_cc}.sv "$work/rtl/common/"
cp "$src"/vivado/{lpddr_interface,full_shell}.tcl "$work/vivado/"
python3 "$here/apply.py" "$work"
cd "$work/rtl/common"
# Icarus 12 lacks whole-array assignment. Expand only the simulation copy.
sed -i 's/cq\[slot\] <= cq_payload;/for (int i=0; i<CQ_WORDS; i++) cq[slot][i] <= cq_payload[i];/' queued_codec_bar.sv
iv=(iverilog)
vv=(vvp)
root=${SCU200_IVERILOG_ROOT:-}
if [[ -n "$root" && -x "$root/bin/iverilog" ]]; then IVL=${IVL:-"$root"}; fi
if [[ -n "${IVL:-}" ]]; then
    lib="$IVL/lib/x86_64-linux-gnu/ivl"
    iv=("$IVL/bin/iverilog" -B "$lib")
    vv=("$IVL/bin/vvp" -M "$lib")
fi
for lines in 131072 2; do
    "${iv[@]}" -g2012 -s cam3_dma_tb -Pcam3_dma_tb.LINES=$lines -o "$work/sim" *.sv "$here/cam3_dma_tb.sv"
    "${vv[@]}" "$work/sim"
done
