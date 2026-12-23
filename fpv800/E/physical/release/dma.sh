#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
for a in K H; do
    out=$a/build/dma
    sim=$a/build/sim-dma
    [[ ! -e "$out" && ! -e "$sim" ]]
    cp -a "$a/build/apb" "$out"
    mkdir "$sim"
    cp -a "$a/build/sim-release"/{rtl,verify} "$sim/"
    for d in "$out" "$sim";do
        python3 -B E/physical/dma/stage.py "$d/rtl"
        [[ $(sha256sum "$d/rtl/dma_bench_wide.sv" |cut -d' ' -f1) == 084ebf610f0fa24210d7cada876a2ab5f125fc37070b5757dfa7c3c548a0282b ]]
    done
done
