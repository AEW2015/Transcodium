#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
build=${1:-build/hawkeye-sfp}
mkdir -p -- "$build"
iverilog_args=()
if [[ -n ${IVERILOG_BASE:-} ]]; then
    iverilog_args=(-B "$IVERILOG_BASE")
fi
iverilog_bin=${IVERILOG_BIN:-iverilog}
vvp_bin=${VVP_BIN:-vvp}
sources=transcoder/sfp
board=sfp_fabric_probe

"$iverilog_bin" "${iverilog_args[@]}" -V > "$build/iverilog-version.log" 2>&1

"$iverilog_bin" "${iverilog_args[@]}" -g2012 -s sfp_frame_test_tb -o "$build/starter.vvp" \
    "$board/sfp_frame_test.sv" "$board/sfp_frame_test_tb.sv"
"$vvp_bin" "$build/starter.vvp" | tee "$build/starter.log"

"$iverilog_bin" "${iverilog_args[@]}" -g2012 -s sfp_board_dual_tb -o "$build/board-dual.vvp" \
    "$board/sfp_frame_test.sv" "$sources/sfp_board_dual_tb.sv"
"$vvp_bin" "$build/board-dual.vvp" | tee "$build/board-dual.log"

"$iverilog_bin" "${iverilog_args[@]}" -g2012 -Wall -s sfp_dual_port_tb -o "$build/dual-port.vvp" \
    "$sources/sfp_xgmii_rx_model.sv" "$sources/sfp_dual_port_tb.sv"
python3 "$sources/frame_vectors.py" "$build/vectors"
for scenario in lossless fault overload; do
    "$vvp_bin" "$build/dual-port.vvp" "+case=$build/vectors/$scenario" | tee "$build/$scenario.log"
done

sha256sum "$build"/vectors/*/*.txt "$build"/vectors/*/*.json \
    "$build"/{starter,board-dual,lossless,fault,overload}.log > "$build/SHA256SUMS"
