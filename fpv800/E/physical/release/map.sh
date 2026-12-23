#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
[[ $1 == K || $1 == H ]]
cd "$1"
[[ $(sha256sum build/release/rtl/bridge.pdc | cut -d' ' -f1) == 55ba70240988259456855cacbd83c0d72bdbe0d88cc1ef3bf0936ff44ce8113d ]]
[[ $(sha256sum build/release/rtl/dma_bench_wide.sv | cut -d' ' -f1) == a7a796b8494de654419a0200b38308f6115cb620befec3e9bd11ca7864a9528d ]]
build/release/fpga/build.sh map --ip-dir "$PWD/build/ip" --out "$PWD/build/map3" --docker lattice-radiant-2026.1:latest --license-file "$HOME/lattice/lic.dat"
