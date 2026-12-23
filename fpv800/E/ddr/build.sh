#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
cp ../../C/build/staged/rtl/stream_cdc.sv build/
sha256sum last_axi.sv test.cpp port.hpp build/stream_cdc.sv build.sh >build/sources.sha256
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$PWD,destination=/code,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /code cpnx-rtl-cosim:26.04 -ec '
for spec in "0x1000000 aligned" "0x1000fe0 split"; do
   set -- $spec
   verilator --cc --exe --build -j 2 -Wno-fatal -GTIMEOUT=512 -GBASE=$(( $1 )) \
     -CFLAGS "-O3 -DSTORE_BASE=$1" --top-module last_axi --Mdir /out/$2 \
     last_axi.sv /out/stream_cdc.sv /code/test.cpp >/out/$2.log 2>&1 || { tail -n 55 /out/$2.log; exit 1; }
done
'
sha256sum --check --quiet build/sources.sha256
sha256sum build/{aligned,split}/Vlast_axi >build/binaries.sha256
