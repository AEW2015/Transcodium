#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
rtl=$(realpath -e build/staged/rtl)
mkdir -p build/lifecycle
cmp last_ram.sv "$rtl/last_ram.sv"
cmp "$rtl/ingress_pair.sv" build/map/inputs/ingress_pair.sv
docker run --rm --pull never --network none --memory 3g --memory-swap 3g --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$rtl,destination=/rtl,readonly" \
    --mount "type=bind,source=$PWD,destination=/bench,readonly" \
    --mount "type=bind,source=$PWD/build/lifecycle,destination=/out" \
    --entrypoint /bin/bash -w /rtl cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 2 -Wno-fatal --top-module lifecycle --Mdir /out \
   /bench/lifecycle.sv pilot_scaler.sv -f rtl.f /bench/lifecycle.cpp >/out/verilate.log 2>&1 || { tail -n 35 /out/verilate.log; exit 1; }
/out/Vlifecycle' | tee build/lifecycle/results.log
