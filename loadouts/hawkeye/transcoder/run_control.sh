#!/usr/bin/env bash
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
out=${1:-build/hawkeye-integration/control}
mkdir -p "$out"
compile=("${IVERILOG:-iverilog}")
runtime=("${VVP:-vvp}")
if [[ -n ${IVERILOG_LIBDIR:-} ]]; then
    compile+=(-B "$IVERILOG_LIBDIR")
    runtime+=(-M "$IVERILOG_LIBDIR")
fi
"${compile[@]}" -g2012 -s persona_switch_tb -o "$out/persona-switch.vvp" \
    transcoder/persona_switch.sv transcoder/persona_switch_tb.sv
"${runtime[@]}" "$out/persona-switch.vvp" | tee "$out/persona-switch.log"

"${compile[@]}" -g2012 -s frame_gate_tb -o "$out/frame-gate.vvp" \
    transcoder/hawkeye_frame_pkg.sv transcoder/persona_switch.sv \
    transcoder/frame_gate.sv transcoder/frame_gate_tb.sv
"${runtime[@]}" "$out/frame-gate.vvp" | tee "$out/frame-gate.log"

"${compile[@]}" -g2012 -s frame_gate_two_slots_tb -o "$out/frame-gate-two-slots.vvp" \
    transcoder/hawkeye_frame_pkg.sv transcoder/frame_gate_two_slots.sv transcoder/frame_gate_two_slots_tb.sv
"${runtime[@]}" "$out/frame-gate-two-slots.vvp" | tee "$out/frame-gate-two-slots.log"
