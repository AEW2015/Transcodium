#!/usr/bin/env bash
# Replay padded I420 against the streaming encoder or the full post-ISP ingress.
set -euo pipefail
if (( $# < 2 )); then
    echo "Usage: $0 INPUT.i420 NEW_OUTDIR [--timed | --burst] [--skip-idle] [--stalls] [--fault N] [--reset N] [--overflow N | --expect-overflow N]" >&2
    exit 2
fi
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
camera=$(realpath "$here/../../../boards/scu200/source/camera/imx477")
work=$(mktemp -d "${TMPDIR:-/tmp}/av2-stream.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
top=av2_stream
extra=()
for arg in "${@:3}"; do
    if [[ $arg == --timed || $arg == --burst || $arg == --overflow || $arg == --expect-overflow ]]; then
        top=av2_camera_replay
        # Exercise the real FIFO, chroma averaging and padding. The exposed
        # count is for testbench occupancy measurement only.
        cat >"$work/$top.sv" <<'SV'
`timescale 1ns/1ps
module av2_camera_replay #(parameter bit AC=0, MOTION=0, BURST=0, DETAIL=0, ADAPTIVE=0) (
    input logic clk, reset,
    input logic word_valid, word_sof, word_eol, camera_fault,
    input logic [31:0] word_data,
    input logic [63:0] word_frame_id, word_capture_ticks,
    output logic pixel_valid, pixel_ready, source_valid, source_good, source_ready,
    output logic [1:0] pixel_plane,
    output logic [10:0] pixel_x, pixel_y,
    output logic [31:0] pixel_data,
    output logic [63:0] source_frame_id, source_capture_ticks,
    output logic [10:0] fifo_count,
    output logic byte_valid, byte_key, byte_first, byte_last, byte_abort,
    output logic [7:0] byte_data,
    input logic byte_ready
);
    logic error;
    imx477_stream_ingress ingress (.*);
    assign fifo_count = ingress.count;
    av2_stream #(.AC(AC),.MOTION(MOTION),.BURST(BURST),.DETAIL(DETAIL),.ADAPTIVE(ADAPTIVE)) encoder (.*);
endmodule
SV
        extra+=("$camera/rtl/imx477_av1_source.sv"
               "$camera/ports/su45/camera/rtl/imx477_stream_ingress.sv"
               "$work/$top.sv" -CFLAGS -DAV2_CAMERA)
        break
    fi
done
if [[ ${AV2_ADAPTIVE:-0} == 1 ]]; then
    AV2_DETAIL=1
    extra+=("-GADAPTIVE=1'b1")
fi
if [[ ${AV2_DETAIL:-0} == 1 ]]; then
    AV2_BURST=1
    extra+=("-GDETAIL=1'b1")
fi
if [[ ${AV2_BURST:-0} == 1 ]]; then
    AV2_MOTION=1
    extra+=("-GBURST=1'b1")
fi
if [[ ${AV2_MOTION:-0} == 1 ]]; then
    AV2_AC=1
    extra+=("-GMOTION=1'b1")
fi
if [[ ${AV2_AC:-0} == 1 ]]; then extra+=("-GAC=1'b1"); fi
verilator --cc --exe --build -j "${JOBS:-2}" --top-module "$top" --Mdir "$work/obj" \
    -CFLAGS -std=c++17 -Wno-fatal -I"$here/../rtl" "$here"/../rtl/*.sv \
    "${extra[@]}" "$here/stream.cpp" > "$work/compile.log" 2>&1 || {
        tail -80 "$work/compile.log" >&2
        exit 1
    }
grep -E '^%Warning-' "$work/compile.log" >&2 || true
if [[ -n ${AV2_SIMULATOR:-} ]]; then
    [[ ! -e $AV2_SIMULATOR ]] || { echo "Simulator already exists"; exit 1; }
    cp "$work/obj/V$top" "$AV2_SIMULATOR"
fi
"$work/obj/V$top" "$@"
