#!/usr/bin/env bash
set -euo pipefail
here=$(cd -- "$(dirname -- "$0")" && pwd)
tree=$(realpath -e "${1:?supply a staged SU65P candidate}")
out=$(mktemp -d "$tree/bridge.XXXXXXXX")
echo "Bridge simulation $out"
cp "$tree/rtl/common/codec_clock_bridge.sv" "$here/bridge_tb.sv" "$out/"
width=$(sed -nE 's/.*parameter int RESULT_WIDTH = ([0-9]+).*/\1/p' "$tree/rtl/common/pcie_queued_codec_transport.sv")
[[ $width == 8 || $width == 68 ]]
printf 'localparam int RW = %s;\n' "$width" > "$out/test_width.svh"
cd "$out"
src=$XILINX_VIVADO/data
xvlog "$src/verilog/src/glbl.v" > compile.log 2>&1
xvlog --sv "$src"/ip/xpm/{xpm_cdc/hdl/xpm_cdc,xpm_memory/hdl/xpm_memory,xpm_fifo/hdl/xpm_fifo}.sv \
    codec_clock_bridge.sv bridge_tb.sv >> compile.log 2>&1
xelab bridge_tb glbl -L unisims_ver -mt off -s bridge > elaborate.log 2>&1
timeout 60s xsim bridge -runall -log xsim.log
grep -q "^SU65_BRIDGE_PASS" xsim.log
! grep -Eq "^(Fatal|Error|ERROR):" xsim.log
