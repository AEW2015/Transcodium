#!/bin/bash
# Standalone selector and actual F map memory RTL. No board, place or route.
set -euo pipefail
cd "$(dirname "$0")"
check_memory() {
    awk '/^MemFree:/{f=$2}/^MemAvailable:/{a=$2} END {
        print "MemFree",f,"KiB, MemAvailable",a,"KiB"
        if (a<=4194304) exit 75
    }' /proc/meminfo
}
check_memory
mkdir -p build/rtl
for name in last_ram strip_store motion_cache motion_last aligned_sad; do
    f="$name.sv"
    cmp "../../../F/build/map/inputs/$f" "../build/rtl/$f"
    cp "../../../F/build/map/inputs/$f" "build/rtl/$f"
done
cp ../test.cpp ../test_top.sv ../../../../rtl/pilot_scaler.sv build/rtl/
python3 -B stage.py build/rtl
cmp build/rtl/motion_cache.sv variant/motion_cache.sv
(cd build/rtl && sha256sum *.sv *.cpp) > build/inputs.sha256
check_memory
docker run --rm --pull never --network none --memory 460m --memory-swap 460m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 15 verilator --cc --exe --build -j 1 --top-module test_top --Mdir /out/obj \
   {last_ram,strip_store,motion_cache,motion_last,aligned_sad}.sv pilot_scaler.sv \
   test_top.sv "$PWD/test.cpp" >/out/verilate.log 2>&1 || { tail -n 30 /out/verilate.log; exit 1; }
nice -n 15 /out/obj/Vtest_top' >build/tests.csv
(cd build/rtl && sha256sum --check --quiet ../inputs.sha256)
cmp build/tests.csv ../tests.csv
cp build/tests.csv tests.csv
sha256sum tests.csv ../tests.csv
