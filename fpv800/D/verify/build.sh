#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
rtl=$(realpath ../build/staged/rtl)
test -s "$rtl/last_ram.sv"
grep -Fxq last_ram.sv "$rtl/rtl.f"
mkdir -p build
(cd "$rtl"; sha256sum dma_bench_wide.sv dma_bench.sv pilot_scaler.sv rtl.f $(cat rtl.f)) >build/sources.sha256
sha256sum requester.cpp probe.sv check.c >build/monitor.sha256
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$rtl,destination=/rtl,readonly" \
    --mount "type=bind,source=$PWD,destination=/verify,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /rtl cpnx-rtl-cosim:26.04 -ec '
gcc -O3 -fPIC -shared /verify/check.c -o /out/libcheck.so
verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --top-module probe --Mdir /out/obj_dir /verify/probe.sv \
  dma_bench_wide.sv dma_bench.sv pilot_scaler.sv -f rtl.f /verify/requester.cpp \
  > /out/verilate.log 2>&1 || { tail -n 55 /out/verilate.log; exit 1; }
'
(cd "$rtl"; sha256sum --check --quiet "$OLDPWD/build/sources.sha256")
sha256sum --check --quiet build/monitor.sha256
sha256sum build/obj_dir/Vprobe build/libcheck.so >build/binaries.sha256
