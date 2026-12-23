#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
# Use Transcodium's exact reference model as a passive assertion monitor.
sed -e 's/Vfpv_last/Vonchip_top/g' \
    -e 's/if (w<320/if (!((w==854 \&\& h==480)||(w==640 \&\& h==360)) || w<320/' \
    -e 's/d.available=d.wr_ready=1/d.available=1/' -e 's/d.rd_valid=d.row_valid=0/d.row_valid=0/' \
    -e 's/d.row_valid=d.rd_valid=0/d.row_valid=0/' \
    -e '/bool rd_hold=false/d' -e '/d.rd_valid=!d.key/d' -e '/if (d.rd_valid) memcpy/d' \
    -e '/d.wr_ready=!stalls/d' -e '/rd_hold=d.rd_valid/d' \
    -e 's/if (d.rd_ready \&\& d.rd_valid) reads++;/if (d.rd_ready \&\& d.rd_valid) { if(reads>=previous.size() || memcmp(\&d.rd_data[0],previous[reads].data(),16)) return 55; reads++; }/' \
    ../B/driver.cpp >build/bench.cpp
grep -q 'return 55' build/bench.cpp
sed -n '/^\x60ifdef VERILATOR/,$p' ../../rtl/pilot_scaler.sv | sed -n '/^module SP512K/,/^endmodule/p' >build/sp.sv
test -s build/sp.sv
docker run --rm --pull never --network none --memory 4g --memory-swap 4g --cpus 4 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$(realpath ../..),destination=/source,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/source/fpv800/onchip/build" \
    --entrypoint /bin/bash -w /source/fpv800/B cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 4 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --top-module onchip_top --Mdir ../onchip/build/obj_dir -f sources.f \
  ../onchip/last_ram.sv ../onchip/top.sv ../onchip/build/sp.sv /source/fpv800/onchip/build/bench.cpp \
  >../onchip/build/verilate.log 2>&1 || { tail -n 35 ../onchip/build/verilate.log; exit 1; }
'
