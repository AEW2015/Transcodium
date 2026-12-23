#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 stage.py
mkdir -p build
docker run --rm --pull never --network none --memory 3g --memory-swap 3g --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$(realpath ../..),destination=/source,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/source/fpv800/B/build" \
    --entrypoint /bin/bash -w /source/fpv800/B cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
    --top-module fpv_last --Mdir build/obj_dir -f sources.f "$PWD/driver.cpp" \
    >build/verilate.log 2>&1 || { tail -n 50 build/verilate.log; exit 1; }
'
