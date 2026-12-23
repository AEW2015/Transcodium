#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
python3 -B motion.py
cp ../../C/build/staged/rtl/stream_cdc.sv build/
cp ../motion/motion_cache.sv build/
python3 -B - <<'PY'
from pathlib import Path
import sys
sys.path.insert(0,'../motion')
import stage
Path('build/aligned_sad.sv').write_text(stage.selector(Path('../../C/motion/aligned_sad.sv').read_text()))
PY
sha256sum motion.py motion.sh motion_axi.sv motion_port.hpp motion_test.cpp build/{aligned_sad,motion_cache,stream_cdc}.sv >build/motion-sources.sha256
docker run --rm --pull never --network none --memory 2g --memory-swap 2g --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=256m \
    --mount "type=bind,source=$PWD,destination=/code,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /code cpnx-rtl-cosim:26.04 -ec '
for spec in "0x1000000 motion" "0x1000fe0 motion-split"; do
   set -- $spec
   verilator --cc --exe --build -j 2 -Wno-fatal -GTIMEOUT=512 -GBASE=$(( $1 )) \
     -CFLAGS "-O3 -DSTORE_BASE=$1" --top-module motion_axi --Mdir /out/$2 \
     motion_axi.sv /out/{stream_cdc,motion_cache,aligned_sad}.sv /code/motion_test.cpp >/out/$2.log 2>&1 || { tail -n 55 /out/$2.log; exit 1; }
done
'
sha256sum --check --quiet build/motion-sources.sha256
sha256sum build/{motion,motion-split}/Vmotion_axi >build/motion-binaries.sha256
