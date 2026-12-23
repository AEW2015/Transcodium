#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
[[ $1 == K || $1 == H ]]
cd "$1"
[[ $(sha256sum build/dma/rtl/bridge.pdc | cut -d' ' -f1) == dec41bc3af58d1898b9871161b5c978bb16a66113a4ec723a7c2fd8ec88c47f9 ]]
[[ $(sha256sum build/dma/rtl/dma_bench_wide.sv | cut -d' ' -f1) == 084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b ]]
build/dma/fpga/build.sh map --ip-dir "$PWD/build/dma/ip" --out "$PWD/build/map5" --docker lattice-radiant-2026.1:latest --license-file "$HOME/lattice/lic.dat"
