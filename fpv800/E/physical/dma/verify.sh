#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d build/H ]; then python3 -B stage.py --prepare; fi
python3 -B prepare.py
(cd build/sim; sha256sum *.sv test.cpp >inputs.sha256)
awk '/^MemAvailable:/{print; if ($2<=3145728) exit 75}' /proc/meminfo
docker run --rm --pull never --network none --memory 460m --memory-swap 460m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build/sim,destination=/out" \
    --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
nice -n 15 verilator --cc --exe --build -j 1 --top-module compare --Mdir /out/obj \
    blocks.sv stream_cdc.sv result_cdc.sv dma_bar.sv compare.sv /out/test.cpp >/out/verilate.log 2>&1 || { tail -40 /out/verilate.log; exit 1; }
nice -n 15 /out/obj/Vcompare' >build/sim/tests.csv
(cd build/sim; sha256sum --check --quiet inputs.sha256)
cp build/sim/tests.csv tests.csv
cat tests.csv
