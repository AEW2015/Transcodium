#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B harness.py "$1"
cd "build/$1"
extra=()
if [[ -f cdef.hpp ]]; then extra+=(cdef.hpp); fi
sha256sum "${extra[@]}" $(cat files.f) fast.sv driver.cpp port.hpp > inputs.sha256
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 1 \
   --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=128m \
   --mount "type=bind,source=$PWD,destination=/out" \
   --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 1 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --output-split 6000 --top-module fast --Mdir /out/obj fast.sv \
  -f files.f /out/driver.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
'
sha256sum --check --quiet inputs.sha256
sha256sum obj/Vfast > binary.sha256
