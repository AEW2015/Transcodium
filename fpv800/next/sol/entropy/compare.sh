#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 -B - <<'PY'
from pathlib import Path
for name in ('av1_residual_tile.sv','av1_adaptive_tile.sv','av1_cdf_bank.sv'):
 src=(Path('../build/joint/rtl')/name).read_text()
 for token in ('av1_residual_tile','av1_adaptive_tile','av1_cdf_bank'):
  src=src.replace(token,'old_'+token)
 (Path('build/rtl')/('old_'+name)).write_text(src)
PY
docker run --rm --pull never --network none --memory 1900m --memory-swap 1900m --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --mount "type=bind,source=$PWD,destination=/test,readonly" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O2" \
  --top-module compare --Mdir /out/stress /test/compare.sv \
  old_av1*.sv av1_cdf_bank.sv av1_adaptive_tile.sv av1_residual_tile.sv tile_bytes.sv entropy_step.sv \
  /test/compare.cpp > /out/stress.log 2>&1 || { tail -n 20 /out/stress.log; exit 1; }
'
build/stress/Vcompare | tee stress.log
