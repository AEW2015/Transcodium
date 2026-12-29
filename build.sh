#!/usr/bin/env bash
# Build a standalone simulation. Does not use a PCIe device.
set -euo pipefail
cd "$(dirname "$0")"
profile=${1:-guard}
case $profile in guard|foil|half2|coast2) ;; *) echo "usage: $0 guard|foil|half2|coast2" >&2; exit 2;; esac
mkdir -p "build/$profile"
rtl=(rtl/common/*.sv rtl/"$profile"/*.sv)
if [[ $profile == coast2 ]]; then
  rtl=(rtl/coast2/*.sv)
  for module in rtl/common/*.sv rtl/half2/*.sv rtl/foil/*.sv; do
    if [[ $module != rtl/foil/core13.sv && ! -f rtl/coast2/${module##*/} ]]; then rtl+=("$module"); fi
  done
elif [[ $profile == half2 ]]; then
  for module in rtl/foil/*.sv; do
    if [[ $module != rtl/foil/core13.sv ]]; then rtl+=("$module"); fi
  done
fi
verilator --cc --assert --exe --build -j "${JOBS:-2}" -CFLAGS "-O3 -std=c++17" \
  -DSWITCH13 -DDIST10 -DBENCH33 -DPIPE13 --top-module core13 \
  --Mdir "$PWD/build/$profile/obj" "${rtl[@]}" "$PWD/tests/core.cpp"
