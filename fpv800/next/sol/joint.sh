#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build/joint/rtl
python3 -B - <<'PY'
from pathlib import Path
import hashlib,json,shutil
stage=Path('../cad/F/mix')
meta=json.loads((stage/'candidate.json').read_text())
assert meta['tag']=='mix' and meta['a']=='F' and meta['motion'] and meta['aq']=='runtime'
out=Path('build/joint')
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
core=Path('core.sv').read_text().replace(' input logic [3:0] cost_code,',' input logic [3:0] cost_code,aq_mode,').replace(' fpv_last lane (.rate_hint,',' fpv_last lane (.aq_mode,.rate_hint,')
(out/'core.sv').write_text(core)
driver=Path('driver.cpp').read_text().replace('if(argc!=2','if(argc!=3').replace('d.cost_code=atoi(argv[1]);','d.cost_code=atoi(argv[1]);d.aq_mode=atoi(argv[2]);')
(out/'driver.cpp').write_text(driver)
PY
(cd build/joint/rtl; sha256sum $(cat core.f) ingress_pair.sv core.f ../core.sv ../driver.cpp) >build/joint/sources.sha256
docker run --rm --pull never --network none --memory 2200m --memory-swap 2200m --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD/build/joint,destination=/out" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --output-split 6000 --top-module core --Mdir /out/obj /out/core.sv \
  -f core.f /out/driver.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
'
(cd build/joint/rtl; sha256sum --check --quiet ../sources.sha256)
sha256sum build/joint/obj/Vcore >build/joint/binary.sha256
