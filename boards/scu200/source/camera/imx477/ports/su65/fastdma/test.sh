#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=${1:?usage: test.sh original-paired-fast-stage}
work="$(mktemp -d "${TMPDIR:-/tmp}/su65-sim.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/rtl/common" "$work/vivado"
cp "$src"/rtl/common/{pcie_queued_codec_transport,codec_clock_bridge,queued_codec_bar,queued_codec_cq_cc,av1_paired_source_output}.sv "$work/rtl/common/"
cp "$src"/vivado/{lpddr_interface,full_shell}.tcl "$work/vivado/"
if ! grep -q CAM3_REQUEST "$work/rtl/common/pcie_queued_codec_transport.sv"; then
    python3 -B "$here/../transport/apply.py" "$work"
fi
if ! grep -q take_line "$work/rtl/common/pcie_queued_codec_transport.sv"; then
    python3 -B "$here/apply.py" "$work"
fi
cd "$work/rtl/common"
# Icarus lacks whole-array assignment. Expand only the simulation copy.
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
sed -e 's/logic \[7:0\] av1_data/logic [67:0] av1_data/' \
    -e "s/av1_data = pixel(base+i);/av1_data = {4'd1,56'd0,pixel(base+i)};/" \
    -e "s/.INPUT_WIDTH(288),/.RESULT_WIDTH(68), .INPUT_WIDTH(288),/" \
    "$here/../transport/cam3_dma_tb.sv" > "$work/byte.sv"
if grep -q prefetching pcie_queued_codec_transport.sv; then
    # Simultaneous two-slot operation is covered by prefetch.sh.
    sed -i -e '/^        submit(1,4,32,DST);$/d' \
        -e '/^        reap(0,67,0);$/a\        submit(1,4,32,DST);' "$work/byte.sv"
fi
for lines in 131072 2; do
    "${iv[@]}" -g2012 -s cam3_dma_tb -Pcam3_dma_tb.LINES=$lines -o "$work/sim" *.sv "$work/byte.sv"
    "${vv[@]}" "$work/sim"
done
# Reuse the BAR driver and command responder, replacing the test sequence.
sed '/^        repeat (3) tick();$/,$d' "$work/byte.sv" | sed -e '$d' \
    -e 's/\.CAPACITY_BEATS(LINES), .INPUT_CAPACITY_BEATS(LINES)/.CAPACITY_BEATS(131072), .INPUT_CAPACITY_BEATS(131072)/' \
    -e 's/#2000000;/#20000000;/' > "$work/paired.sv"
cat "$here/paired_test.svh" >> "$work/paired.sv"
for lines in 2 131072; do
    "${iv[@]}" -g2012 -s cam3_dma_tb -Pcam3_dma_tb.LINES=$lines -o "$work/sim" *.sv "$work/paired.sv"
    "${vv[@]}" "$work/sim"
done
