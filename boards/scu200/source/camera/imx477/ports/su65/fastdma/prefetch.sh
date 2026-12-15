#!/usr/bin/env bash
# Reuse the transport's wire-level BAR and RC drivers for two queued jobs.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=${1:?usage: prefetch.sh paired-fast-stage}
work="$(mktemp -d "${TMPDIR:-/tmp}/su65-prefetch.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/rtl/common" "$work/vivado"
cp "$src"/rtl/common/{pcie_queued_codec_transport,codec_clock_bridge,queued_codec_bar,queued_codec_cq_cc,av1_paired_source_output}.sv "$work/rtl/common/"
cp "$src"/vivado/{lpddr_interface,full_shell}.tcl "$work/vivado/"
mover="$work/rtl/common/pcie_queued_codec_transport.sv"
if ! grep -q CAM3_REQUEST "$mover"; then
    python3 -B "$here/../transport/apply.py" "$work"
fi
if ! grep -q take_line "$mover"; then python3 -B "$here/apply.py" "$work"; fi
if ! grep -q prefetching "$mover"; then
    python3 -B "$here/../realtime.py" --prefetch-only "$work"
fi
cd "$work/rtl/common"
sed -i 's/cq\[slot\] <= cq_payload;/for (int i=0; i<CQ_WORDS; i++) cq[slot][i] <= cq_payload[i];/' queued_codec_bar.sv
# Odd descriptors use a separate source page. The second completion
# may already be visible before the host retires the first one.
sed '/^        repeat (3) tick();$/,$d' "$here/../transport/cam3_dma_tb.sv" | sed -e '$d' \
    -e 's/logic \[7:0\] av1_data/logic [67:0] av1_data/' \
    -e "s/av1_data = pixel(base+i);/av1_data = {4'd1,56'd0,pixel(base+i)};/" \
    -e "s/.INPUT_WIDTH(288),/.RESULT_WIDTH(68), .INPUT_WIDTH(288),/" \
    -e 's/mmio(1,base+20,SRC\[31:0\]);/mmio(1,base+20,SRC[31:0]+4096*(seq\&1));/' \
    -e 's/mmio(0,20,seq+1);/mmio(0,20,expected_tail);/' > "$work/main.sv"
cat "$here/prefetch_test.svh" >> "$work/main.sv"
iv=(iverilog)
vv=(vvp)
root=${SCU200_IVERILOG_ROOT:-}
if [[ -n "$root" && -x "$root/bin/iverilog" ]]; then IVL=${IVL:-"$root"}; fi
if [[ -n "${IVL:-}" ]]; then
    lib="$IVL/lib/x86_64-linux-gnu/ivl"
    iv=("$IVL/bin/iverilog" -B "$lib")
    vv=("$IVL/bin/vvp" -M "$lib")
fi
"${iv[@]}" -g2012 -s cam3_dma_tb -o "$work/sim" *.sv "$work/main.sv"
"${vv[@]}" "$work/sim"
