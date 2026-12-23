#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/selector
docker run --rm --pull never --network none --memory 768m --memory-swap 768m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=96m \
    --mount "type=bind,source=$PWD,destination=/src,readonly" \
    --mount "type=bind,source=$PWD/build/selector,destination=/out" \
    --entrypoint /bin/bash -w /src cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 1 -CFLAGS "-O3" --top-module aligned_sad --Mdir /out \
   aligned_sad.sv /src/test_selector.cpp >/out/verilate.log 2>&1 || { tail -n 35 /out/verilate.log; exit 1; }
'
