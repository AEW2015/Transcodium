#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B quant_search.py --stage
docker run --rm --pull never --network none --cpus 2 --memory 3g --memory-swap 3g \
 --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
 --mount "type=bind,source=$PWD/sim.cpp,destination=/src/sim.cpp,readonly" --mount "type=bind,source=$PWD/build/quant,destination=/src/quant" \
 --entrypoint /bin/bash cpnx-rtl-cosim:26.04 -ec '
 for q in 190 210 224 240; do
 cd /src/quant/$q/rtl
 verilator --cc --exe --build -j 2 -O3 -Wno-fatal --top-module fpv_a --Mdir /src/quant/$q/obj \
 -DLATTICE_LUT4 core.sv strip_store.sv su65*.sv av1*.sv entropy_step.sv generated_dct.sv quant_lane.sv tile_bytes.sv block_cutoff.sv policy.sv /src/sim.cpp
 done' >build/quant/sim.log 2>&1 || { tail -50 build/quant/sim.log; exit 1; }
