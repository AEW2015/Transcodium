#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build results
docker run --rm --pull never --network none --memory 1500m --memory-swap 1500m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD,destination=/test,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 1 -CFLAGS "-O3 -march=native" \
  --top-module selector --Mdir /out/unit /test/selector.sv /test/aligned_sad.sv /test/selector.cpp \
  > /out/unit.log 2>&1 || { tail -n 20 /out/unit.log; exit 1; }
'
build/unit/Vselector | tee results/selector.log
