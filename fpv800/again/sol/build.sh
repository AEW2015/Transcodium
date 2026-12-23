#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mode=${1:-sweep}
[[ "$mode" =~ ^(sweep|[0-9]|1[0-5])$ ]] || { echo "usage: bash build.sh {sweep|0..15}" >&2; exit 2; }
mkdir -p "build/$mode/rtl"
python3 -B - "$mode" <<'PY'
from pathlib import Path
import hashlib,json,shutil
stage=Path('../../next/cad/F/mix')
meta=json.loads((stage/'candidate.json').read_text())
assert meta['tag']=='mix' and meta['a']=='F' and meta['motion'] and meta['aq']=='runtime'
import sys
from stage import stage as modify
mode=sys.argv[1]
out=Path('build')/mode
files=[Path(f).name for f in Path('../../B/sources.f').read_text().splitlines()]+['last_ram.sv','strip_store.sv','motion_last.sv','motion_cache.sv','aligned_sad.sv','fpv_mv_syntax.sv']
for name in files+['ingress_pair.sv']:
    src=stage/'rtl'/name
    assert hashlib.sha256(src.read_bytes()).hexdigest()==meta['expected']['inputs/'+name]
    shutil.copy(src,out/'rtl'/name)
# Reuse only Verilator SP512K model, no scaling module.
sim=Path('../../F/build/staged/rtl/pilot_scaler.sv').read_text()
(out/'rtl/SP512K.sv').write_text(sim[sim.rindex(chr(96)+'ifdef VERILATOR'):])
files.append('SP512K.sv')
(out/'rtl/core.f').write_text('\n'.join(files)+'\n')
modify(out/'rtl',mode)
core=Path('core.sv').read_text()
if mode=='sweep':
    f=out/'rtl/fpv_last.sv'
    f.write_text(f.read_text().replace('input logic [3:0] aq_mode,','input logic [3:0] aq_mode,budget_mode,').replace("{4'b0,budget}","{budget_mode,budget}"))
    core=core.replace('fpv_last lane (.aq_mode,','fpv_last lane (.budget_mode,.aq_mode,')
(out/'core.sv').write_text(core)
shutil.copy('driver.cpp',out/'driver.cpp')
PY
(cd build/$mode/rtl; sha256sum $(cat core.f) ingress_pair.sv core.f ../core.sv ../driver.cpp) >build/$mode/sources.sha256
docker run --rm --pull never --network none --memory 1100m --memory-swap 1100m --cpus 2 --cpuset-cpus 0,1 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build/$mode,destination=/out" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --output-split 6000 --top-module core --Mdir /out/obj /out/core.sv \
  -f core.f /out/driver.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
'
(cd build/$mode/rtl; sha256sum --check --quiet ../sources.sha256)
sha256sum build/$mode/obj/Vcore >build/$mode/binary.sha256
