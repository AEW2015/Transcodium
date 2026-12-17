#!/usr/bin/env bash
# Run with Verilator 5 and a C++17 compiler. All build products are temporary.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
verilator --cc --exe --build --Mdir "$work" -j 2 --top-module cam8_playback -Wall \
    "$here/../rtl/cam8_playback.sv" "$here/playback.cpp"
"$work/Vcam8_playback"
