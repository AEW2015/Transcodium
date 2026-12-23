#!/bin/bash
set -eu -o pipefail
cd "$(dirname "$0")"
for n in 11 15; do
    python3 -B oracle.py "$n"
    p=build/oracle$n
    (cd "$p"; sha256sum selector.sv selector.cpp aligned_sad.sv > inputs.sha256)
    docker run --rm --pull never --network none --memory 1280m --memory-swap 1280m --cpus 1 --cpuset-cpus 1 \
        --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
        --mount "type=bind,source=$PWD/$p,destination=/out" \
        --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
        nice -n 10 verilator --cc --exe --build -j 1 -CFLAGS "-O3 -march=native" \
          --top-module selector --Mdir /out/unit /out/selector.sv /out/aligned_sad.sv /out/selector.cpp \
          > /out/unit.log 2>&1 || { tail -n 20 /out/unit.log; exit 1; }'
    taskset -c 1 "$p/unit/Vselector" | tee "results/oracle$n.log"
done
