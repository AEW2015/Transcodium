#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B board.py
mkdir -p build/dma2
docker run --rm --pull never --network none --memory 3g --memory-swap 3g --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$PWD/build/staged,destination=/source,readonly" \
    --mount "type=bind,source=$PWD/build/dma2,destination=/out" \
    --entrypoint /bin/bash -w /source/rtl cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 2 -Wno-fatal --top-module dma_bench_wide --Mdir /out \
   dma_bench_wide.sv dma_bench.sv pilot_scaler.sv -f rtl.f /source/board_test.cpp \
   >/out/verilate.log 2>&1 || { tail -n 50 /out/verilate.log; exit 1; }
'
