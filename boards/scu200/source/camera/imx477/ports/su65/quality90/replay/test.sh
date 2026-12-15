#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=${1:?usage: test.sh replay-stage}
work="$(mktemp -d "${TMPDIR:-/tmp}/su65-sim.XXXXXXXX")"
trap 'rm -rf -- "$work"' EXIT
mkdir -p "$work/rtl/common" "$work/vivado"
cp "$src"/rtl/common/{pcie_queued_codec_transport,queued_codec_bar,queued_codec_cq_cc}.sv "$work/rtl/common/"
cp "$src"/vivado/{lpddr_interface,full_shell}.tcl "$work/vivado/"
if grep -q i421_read_window "$work/rtl/common/pcie_queued_codec_transport.sv"; then
    cp "$src"/rtl/common/i421_read_window.sv "$work/rtl/common/"
else
    python3 -B "$here/apply.py" "$work"
fi
cd "$work/rtl/common"
# Expand whole-array assignment only in the simulation copy for Icarus.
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
"${iv[@]}" -g2012 -tnull -s pcie_queued_codec_transport *.sv
# Share the cam3 BAR/RQ test driver, with separate frame sources per slot.
sed '/^        repeat (3) tick();$/,$d' "$here/../../transport/cam3_dma_tb.sv" | sed -e '$d' \
    -e 's/parameter int LINES = 131072/parameter int WINDOW = 2/' \
    -e 's/\.CAPACITY_BEATS(LINES), .INPUT_CAPACITY_BEATS(LINES)/.CAPACITY_BEATS(10240), .INPUT_CAPACITY_BEATS(131072)/' \
    -e "s/\.INPUT_FOURCC(REQUEST)/.INPUT_FOURCC(32'h31323469), .READ_WINDOW(WINDOW)/" \
    -e 's/base+20,SRC\[31:0\]/base+20,SRC[31:0]+FRAME*(seq\&1)+misalign/' \
    -e '/^    task automatic launch;/,/^    endtask/d' \
    -e 's/#2000000;/#200000000;/' > "$work/test.sv"
# Reuse the existing RC straddling stimulus and alternate with unsplit packets.
sed -n '/^    task automatic completion(/,/^    endtask/p' "$here/../../../tests/transport/window_tb.sv" | \
    sed 's/if (size > 64)/if (size > 64 \&\& (index%3 != 0 || size < 128))/' >> "$work/test.sv"
cat "$here/replay_test.svh" >> "$work/test.sv"
frame=${FRAME:-8192}
sed -i "s/localparam int FRAME_BYTES = 3133440;/localparam int FRAME_BYTES = $frame;/" pcie_queued_codec_transport.sv
for width in ${WINDOWS:-2 4 8}; do
    "${iv[@]}" -g2012 -s cam3_dma_tb -I "$here" -DFRAME_BYTES="$frame" -Pcam3_dma_tb.WINDOW=$width -o "$work/sim" *.sv "$work/test.sv"
    "${vv[@]}" "$work/sim"
done
