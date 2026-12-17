#!/usr/bin/env bash
# Run against the actual staged design (including its private profile ID).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src=$(realpath "${1:?provide the hardware stage}")
out=$(realpath -m "${2:?provide a test build directory}")
mkdir -p "$out"
(cd "$src" && sha256sum --quiet -c source.sha256)
sed '/^module bench (/,$d' "$here/../../sim/bench.sv" > "$out/fifo.sv"
verilator --cc --exe --build -O3 -j 3 -Wno-fatal --top-module cam8_yuy8 \
    -CFLAGS '-O3 -march=native -DNDEBUG' -MAKEFLAGS 'OPT_FAST=-O3' \
    --Mdir "$out/obj" "$src"/rtl/drone/*.sv "$out/fifo.sv" \
    "$here/yuy8.cpp" -o "$out/test-yuy8" >"$out/build.log" 2>&1 || {
    tail -30 "$out/build.log"; exit 1; }
