#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mode=${1:-H11}
[[ "$mode" =~ ^H(9|11)$ ]] || exit 2
python3 -B hmodel.py "$mode"
(cd build/$mode/rtl; sha256sum $(cat core.f) core.f ../fast.sv ../driver.cpp ../port.hpp) >build/$mode/sources.sha256
docker run --rm --pull never --network none --memory 2000m --memory-swap 2000m --cpus 2 --cpuset-cpus 2,3 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build/$mode,destination=/out" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --output-split 6000 --top-module fast --Mdir /out/obj /out/fast.sv \
  -f core.f /out/driver.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
'
(cd build/$mode/rtl; sha256sum --check --quiet ../sources.sha256)
sha256sum build/$mode/obj/Vfast >build/$mode/binary.sha256
