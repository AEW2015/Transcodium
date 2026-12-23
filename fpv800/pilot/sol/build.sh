#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mode=${1:-F11}
[[ "$mode" =~ ^F11$ ]] || exit 2
python3 -B prepare.py "$mode"
(cd build/$mode/rtl; sha256sum ingress_pair.sv $(cat core.f) core.f ../core.sv ../driver.cpp) >build/$mode/sources.sha256
docker run --rm --pull never --network none --memory 2600m --memory-swap 2600m --cpus 2 --cpuset-cpus 3,4 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build/$mode,destination=/out" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --output-split 6000 --top-module core --Mdir /out/obj /out/core.sv \
  -f core.f /out/driver.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
'
(cd build/$mode/rtl; sha256sum --check --quiet ../sources.sha256)
sha256sum build/$mode/obj/Vcore >build/$mode/binary.sha256
