#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
[[ $1 == K || $1 == H ]]
cd "$1"
[[ $(sha256sum build/apb/rtl/bridge.pdc | cut -d' ' -f1) == dec41bc3af58d1898b9871161b5c978bb16a66113a4ec723a7c2fd8ec88c47f9 ]]
[[ $(sha256sum build/apb/rtl/dma_bench_wide.sv | cut -d' ' -f1) == a7a796b8494de654419a0200b38308f6115cb620befec3e9bd11ca7864a9528d ]]
build/apb/fpga/build.sh map --ip-dir "$PWD/build/apb/ip" --out "$PWD/build/map4" --docker lattice-radiant-2026.1:latest --license-file "$HOME/lattice/lic.dat"
