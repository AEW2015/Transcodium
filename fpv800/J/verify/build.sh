#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
rtl=$(realpath ../build/staged/rtl)
test -s "$rtl/last_ram.sv"
grep -Fxq last_ram.sv "$rtl/rtl.f"
mkdir -p build
(cd "$rtl"; sha256sum dma_bench_wide.sv dma_bench.sv pilot_scaler.sv rtl.f $(cat rtl.f)) >build/sources.sha256
sha256sum requester.cpp probe.sv >build/monitor.sha256
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 1.5 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=128m \
    --mount "type=bind,source=$rtl,destination=/rtl,readonly" \
    --mount "type=bind,source=$PWD,destination=/verify,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /rtl cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O2 -march=native" \
  --top-module probe --Mdir /out/obj /verify/probe.sv \
  dma_bench_wide.sv dma_bench.sv pilot_scaler.sv -f rtl.f /verify/requester.cpp \
  > /out/verilate.log 2>&1 || { tail -n 35 /out/verilate.log; exit 1; }
'
(cd "$rtl"; sha256sum --check --quiet "$OLDPWD/build/sources.sha256")
sha256sum --check --quiet build/monitor.sha256
sha256sum build/obj/Vprobe >build/binary.sha256
