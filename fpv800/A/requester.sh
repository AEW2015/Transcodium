#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B board.py
python3 -B requester.py
docker run --rm --pull never --network none --cpus 2 --memory 3g --memory-swap 3g \
 --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
 --mount "type=bind,source=$PWD/build,destination=/src" \
 --workdir /src/staged/rtl --entrypoint /bin/bash cpnx-rtl-cosim:26.04 -ec '
 verilator --cc --exe --build -j 2 -O3 -Wno-fatal --top-module dma_bench_wide --Mdir /src/req \
 dma_bench_wide.sv dma_bench.sv pilot_scaler.sv -f rtl.f /src/requester.cpp' \
 >build/requester.log 2>&1 || { tail -50 build/requester.log; exit 1; }
