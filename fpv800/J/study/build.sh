#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/rtl
python3 -B - <<'PY'
from pathlib import Path
from hashlib import sha256
import shutil
src=Path('../build/map/inputs')
out=Path('build/rtl')
files=[Path(f).name for f in Path('../../B/sources.f').read_text().splitlines()]+['last_ram.sv','strip_store.sv']
for f in files:
    if (src/f).read_bytes()!=Path('../build/staged/rtl',f).read_bytes(): raise ValueError(f)
    shutil.copy(src/f,out/f)
shutil.copy('../build/staged/rtl/pilot_scaler.sv',out)
(out/'core.f').write_text('\n'.join(files+['pilot_scaler.sv'])+'\n')
PY
(cd build/rtl; sha256sum $(cat core.f) core.f) >build/sources.sha256
sha256sum core.sv driver.cpp >build/driver.sha256
docker run --rm --pull never --network none --memory 460m --memory-swap 460m --cpus 1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD,destination=/test,readonly" \
    --mount "type=bind,source=$PWD/build,destination=/out" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 15 verilator --cc --exe --build -j 1 -Wno-fatal -CFLAGS "-O2 -march=native" \
  --output-split 6000 --top-module core --Mdir /out/obj /test/core.sv \
  -f core.f /test/driver.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
'
(cd build/rtl; sha256sum --check --quiet ../sources.sha256)
sha256sum --check --quiet build/driver.sha256
sha256sum build/obj/Vcore >build/binary.sha256
