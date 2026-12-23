#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B prepare.py
cp test.cpp build/
(cd build; sha256sum result_cdc.sv pop_old.sv pop_new.sv compare.sv test.cpp) >build/inputs.sha256
awk '/^MemAvailable:/{print; if ($2<=4194304) exit 75}' /proc/meminfo
docker run --rm --pull never --network none --memory 460m --memory-swap 460m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /out cpnx-rtl-cosim:26.04 -ec '
nice -n 15 verilator --cc --exe --build -j 1 --top-module compare --Mdir /out/obj \
    result_cdc.sv pop_old.sv pop_new.sv compare.sv /out/test.cpp > /out/verilate.log 2>&1 || { tail -40 /out/verilate.log; exit 1; }
nice -n 15 /out/obj/Vcompare' >build/tests.csv
(cd build; sha256sum --check --quiet inputs.sha256)
cp build/tests.csv tests.csv
python3 -B check.py
