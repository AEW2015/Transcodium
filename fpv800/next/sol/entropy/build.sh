#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/rtl
cp -r ../build/joint/rtl/. build/rtl/
cp ../build/joint/core.sv ../build/joint/driver.cpp build/
python3 -B stage.py build/rtl
(cd build/rtl; sha256sum $(cat core.f) ingress_pair.sv core.f ../core.sv ../driver.cpp) >build/sources.sha256
docker run --rm --pull never --network none --memory 2200m --memory-swap 2200m --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --output-split 6000 --top-module core --Mdir /out/obj /out/core.sv \
  -f core.f /out/driver.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
'
(cd build/rtl; sha256sum --check --quiet ../sources.sha256)
sha256sum build/obj/Vcore >build/binary.sha256
