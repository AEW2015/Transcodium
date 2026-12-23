#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../build/kernel
cp cdef8.sv check.cpp ../cdef.hpp ../../../E/ddr/matched/build/shared-H/verify/port.hpp ../build/kernel/
cd ../build/kernel
sha256sum cdef8.sv check.cpp cdef.hpp port.hpp > inputs.sha256
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=128m \
    --mount "type=bind,source=$PWD,destination=/out" \
    --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 1 -CFLAGS "-O3 -march=native" \
  --top-module cdef8 --Mdir /out/obj cdef8.sv /out/check.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
'
sha256sum --check --quiet inputs.sha256
sha256sum obj/Vcdef8 > binary.sha256
