#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
for arch in "$@"; do
    [[ $arch =~ ^[FH](_before|_p[0-9]+)?$ ]]
    tmp=$(mktemp -d "$PWD/sim.XXXXXXXX")
    trap 'rm -rf -- "$tmp"' EXIT
    python3 -B prepare.py "$tmp" "$arch"
    (cd "$tmp"; sha256sum * >inputs.sha256)
    docker run --rm --pull never --network none --memory 1800m --memory-swap 1800m --cpus 2 --cpuset-cpus 3,4 \
        --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=192m \
        --mount "type=bind,source=$tmp,destination=/out" \
        --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
    nice -n 15 verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O2 -march=native" \
        --output-split 9000 --top-module probe --Mdir /out/obj probe.sv \
        dma_bench_wide.sv dma_bench.sv pilot_scaler.sv -f rtl.f /out/requester.cpp \
        > /out/verilate.log 2>&1 || { tail -n 45 /out/verilate.log; exit 1; }
    '
    (cd "$tmp"; sha256sum --check --quiet inputs.sha256;cd obj; sha256sum Vprobe >../binary.sha256)
    mkdir -p "$arch"
    cp "$tmp"/{inputs.sha256,binary.sha256,obj/Vprobe} "$arch/"
    echo "Built $arch"
    rm -rf -- "$tmp"
    trap - EXIT
done
