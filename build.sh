#!/usr/bin/env bash
# Build a standalone simulation. Does not use a PCIe device.
set -euo pipefail
cd "$(dirname "$0")"
profile=${1:-guard}
case $profile in guard|foil) ;; *) echo "usage: $0 guard|foil" >&2; exit 2;; esac
mkdir -p "build/$profile"
verilator --cc --assert --exe --build -j "${JOBS:-2}" -CFLAGS "-O3 -std=c++17" \
  -DSWITCH13 -DDIST10 -DBENCH33 -DPIPE13 --top-module core13 \
  --Mdir "$PWD/build/$profile/obj" rtl/common/*.sv rtl/"$profile"/*.sv "$PWD/tests/core.cpp"
