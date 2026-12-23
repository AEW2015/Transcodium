#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/ram-test
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$(realpath ../..),destination=/source,readonly" \
    --mount "type=bind,source=$PWD/build/ram-test,destination=/out" \
    --entrypoint /bin/bash -w /source/fpv800/C cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 1 -Wno-fatal --top-module last_ram --Mdir /out \
   last_ram.sv ../../rtl/pilot_scaler.sv "$PWD/ram_test.cpp" >/out/verilate.log 2>&1 || { tail -n 35 /out/verilate.log; exit 1; }
/out/Vlast_ram' | tee build/ram-test/results.log
