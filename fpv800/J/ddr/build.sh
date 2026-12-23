#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
python3 -B stage.py --sim >build/generation.json
cd build
(cd rtl; sha256sum dma_bench_wide.sv dma_bench.sv pilot_scaler.sv rtl.f $(cat rtl.f)) >sources.sha256
sha256sum verify/{probe.sv,requester.cpp,port.hpp} >monitor.sha256
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 1.5 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$PWD/rtl,destination=/rtl,readonly" \
    --mount "type=bind,source=$PWD/verify,destination=/verify,readonly" \
    --mount "type=bind,source=$PWD,destination=/out" \
    --entrypoint /bin/bash -w /rtl cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O2 -march=native" \
  --top-module probe --Mdir /out/obj /verify/probe.sv \
  dma_bench_wide.sv dma_bench.sv pilot_scaler.sv -f rtl.f /verify/requester.cpp \
  > /out/verilate.log 2>&1 || { tail -n 55 /out/verilate.log; exit 1; }
'
(cd rtl; sha256sum --check --quiet ../sources.sha256)
sha256sum --check --quiet monitor.sha256
sha256sum obj/Vprobe >binary.sha256
