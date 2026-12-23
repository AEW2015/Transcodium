#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d "$PWD/sim.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
python3 -B prepare.py "$tmp"
(cd "$tmp"; sha256sum * >inputs.sha256)
docker run --rm --pull never --network none --memory 1200m --memory-swap 1200m --cpus 1 --cpuset-cpus 3 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=96m \
    --mount "type=bind,source=$tmp,destination=/out" \
    --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
nice -n 15 verilator --cc --exe --build -j 1 -Wno-fatal -CFLAGS "-O2 -march=native" \
    --output-split 9000 --top-module probe --Mdir /out/obj probe.sv \
    dma_bench_wide.sv dma_bench.sv pilot_scaler.sv -f rtl.f /out/requester.cpp \
    > /out/verilate.log 2>&1 || { tail -n 45 /out/verilate.log; exit 1; }
'
(cd "$tmp"; sha256sum --check --quiet inputs.sha256;cd obj;sha256sum Vprobe >../binary.sha256)
mkdir -p H_p6
cp "$tmp"/{inputs.sha256,binary.sha256,obj/Vprobe} H_p6/
