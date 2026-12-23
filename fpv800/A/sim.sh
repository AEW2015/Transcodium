#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
python3 stage.py
docker run --rm --pull never --network none --cpus 2 --memory 3g --memory-swap 3g \
 --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
 --mount "type=bind,source=$PWD,destination=/src,readonly" --mount "type=bind,source=$PWD/build,destination=/src/build" \
 --workdir /src/build/staged/rtl --entrypoint /bin/bash cpnx-rtl-cosim:26.04 -ec '
 verilator --cc --exe --build -j 2 -O3 -Wno-fatal --top-module fpv_a --Mdir /src/build/obj_dir \
 -DLATTICE_LUT4 core.sv strip_store.sv su65*.sv av1*.sv entropy_step.sv generated_dct.sv quant_lane.sv tile_bytes.sv block_cutoff.sv policy.sv /src/sim.cpp' \
 >build/sim.log 2>&1 || { tail -50 build/sim.log; exit 1; }
