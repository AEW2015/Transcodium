#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B stage.py
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$PWD/build/rtl,destination=/rtl,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /rtl cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --top-module probe --Mdir /out/obj_dir probe.sv \
  dma_bench_wide.sv dma_bench.sv pilot_scaler.sv -f rtl.f /rtl/requester.cpp \
  > /out/verilate.log 2>&1 || { tail -n 55 /out/verilate.log; exit 1; }
'
sha256sum build/obj_dir/Vprobe >build/binary.sha256
