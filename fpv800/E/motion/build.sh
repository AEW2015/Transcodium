#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/rtl
cp ../../D/build/staged/rtl/{last_ram.sv,strip_store.sv,ingress_pair.sv,rtl.f} build/rtl/
python3 -B stage.py build/rtl
docker run --rm --pull never --network none --memory 1500m --memory-swap 1500m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=128m \
    --mount "type=bind,source=$(realpath ../../..),destination=/source,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /source/fpv800/E/motion cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 1 --top-module test_top --Mdir /out/obj \
   /out/rtl/{last_ram,strip_store,motion_cache,motion_last,aligned_sad}.sv \
   ../../../rtl/pilot_scaler.sv test_top.sv "$PWD/test.cpp" >/out/verilate.log 2>&1 || { tail -n 50 /out/verilate.log; exit 1; }
/out/obj/Vtest_top' >build/tests.csv
cat build/tests.csv
cp build/tests.csv tests.csv
