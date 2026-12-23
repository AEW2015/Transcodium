#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/core
sed "s/ram(.frame_reset/ram(.drained(),.frame_reset/" ../onchip/top.sv >build/core/top.sv
# Use Transcodium's exact reference model as a passive assertion monitor.
sed -e 's/Vfpv_last/Vonchip_top/g' \
    -e 's/if (w<320/if (!((w==854 \&\& h==480)||(w==640 \&\& h==360)) || w<320/' \
    -e 's/d.available=d.wr_ready=1/d.available=1/' -e 's/d.rd_valid=d.row_valid=0/d.row_valid=0/' \
    -e 's/d.row_valid=d.rd_valid=0/d.row_valid=0/' \
    -e '/bool rd_hold=false/d' -e '/d.rd_valid=!d.key/d' -e '/if (d.rd_valid) memcpy/d' \
    -e '/d.wr_ready=!stalls/d' -e '/rd_hold=d.rd_valid/d' \
    -e 's/if (d.rd_ready \&\& d.rd_valid) reads++;/if (d.rd_ready \&\& d.rd_valid) { if(reads>=previous.size() || memcmp(\&d.rd_data[0],previous[reads].data(),16)) return 55; reads++; }/' \
    ../B/driver.cpp >build/core/bench.cpp
grep -q 'return 55' build/core/bench.cpp
sed -n '/^\x60ifdef VERILATOR/,$p' ../../rtl/pilot_scaler.sv | sed -n '/^module SP512K/,/^endmodule/p' >build/core/sp.sv
test -s build/core/sp.sv
docker run --rm --pull never --network none --memory 4g --memory-swap 4g --cpus 4 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$(realpath ../..),destination=/source,readonly" \
    --mount "type=bind,source=$PWD/build/core,destination=/source/fpv800/C/build/core" \
    --entrypoint /bin/bash -w /source/fpv800/B cpnx-rtl-cosim:26.04 -ec '
verilator --cc --exe --build -j 4 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --top-module onchip_top --Mdir ../C/build/core/obj_dir -f sources.f \
  ../C/last_ram.sv ../C/build/core/top.sv ../C/build/core/sp.sv /source/fpv800/C/build/core/bench.cpp \
  >../C/build/core/verilate.log 2>&1 || { tail -n 35 ../C/build/core/verilate.log; exit 1; }
'
