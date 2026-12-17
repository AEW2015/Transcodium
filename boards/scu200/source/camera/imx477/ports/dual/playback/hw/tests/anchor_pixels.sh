#!/usr/bin/env bash
# Build against the same Drone 2 stage as anchor.sh, using Verilator 5.
# bash "$P/hw/tests/anchor_pixels.sh" "$B" "$O/pixels"
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
stage=$(realpath "${1:?provide the Drone 2 hardware stage}")
out=$(realpath -m "${2:?provide a test build directory}")
mkdir -p "$out"
cmp "$stage/source.sha256" "$here/../vivado/drone2.sha256"
(cd "$stage" && sha256sum --quiet -c source.sha256)
verilator --binary --timing -j 2 -Wno-fatal --top-module anchor_pixels --Mdir "$out/obj" \
    "$stage"/rtl/drone/{su65_anchor_worker,policy,block_cutoff,generated_dct,quant_lane}.sv \
    "$here/anchor_pixels.sv" > "$out/build.log" 2>&1 || { tail -30 "$out/build.log"; exit 1; }
(cd "$out" && sha256sum obj/Vanchor_pixels > pixels.sha256)
