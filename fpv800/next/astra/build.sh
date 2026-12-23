#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
profile=$1
mkdir -p "build/$profile"
python3 -B - "$profile" <<'PY'
from pathlib import Path
from overlay import apply,MODES,change
from shutil import copy
import sys
m=sys.argv[1]
assert m in MODES or m in ('sweep','runtime','fixed8','fixed9','gate')
src=Path('../../duel/sol')
out=Path('build')/m
rtl=out/'rtl';rtl.mkdir(exist_ok=True)
for f in ['driver.cpp','core.sv']:copy(src/f,out/f)
for f in ['core.f',*(src/'build/rtl/core.f').read_text().splitlines()]:copy(src/'build/rtl'/f,rtl/f)
if m in ('runtime','gate'):
    copy('../../F/build/map/inputs/ingress_pair.sv',rtl)
    c=out/'core.sv'
    s=c.read_text()
    s=change(s,"code!=8'hff","1'b1")
    s=s[:s.index('   gain <=')]+"   gain <= 8'd4;\n"+s[s.index(' motion_last memory'):]
    s=change(s,'fpv_last lane (.rate_hint,','fpv_last lane (.aq_mode(code[3:0]),.rate_hint,')
    c.write_text(s)
if m.startswith('fixed'):from fallback import apply
apply(rtl,'runtime' if m=='gate' else m)
if m=='gate':
    # Standalone simulation ablation. Not part of the frozen runtime overlay.
    w=rtl/'last_worker.sv'
    w.write_text(change(w.read_text(),'aq_flat && !aq_mild && rate_diagonal < 14',
                         'aq_flat && !aq_mild && rate_diagonal >= 2 && rate_diagonal < 14'))
if m=='sweep':
    # Test-only profile travels through unused high budget bits. Feed
    # the unmodified 480p budget and step to the actual controller.
    c=out/'core.sv'
    s=c.read_text()
    s=change(s,".step_q12(16'd7163)",".step_q12({code[6:0],9'b0})")
    s=change(s,'code!=8\'hff',"1'b1")
    s=s[:s.index('   gain <=')]+"   gain <= 8'd4;\n"+s[s.index(' motion_last memory'):]
    c.write_text(s)
    p=rtl/'fpv_last.sv'
    s=change(p.read_text(),'.sb_y_last, .step_q12,',".sb_y_last, .step_q12(16'd7163),")
    s=change(s,".rate_tile_budget({4'b0,budget})",".rate_tile_budget({step_q12[15:9],budget[12:0]})")
    p.write_text(s)
PY
cd "build/$profile"
(cd rtl; sha256sum $(cat core.f) core.f) >sources.sha256
sha256sum core.sv driver.cpp >driver.sha256
docker run --rm --pull never --network none --memory 2300m --memory-swap 2300m --cpus 2 \
    --user "$(id -u):$(id -g)" --cap-drop ALL --read-only --tmpfs /tmp:rw,size=64m \
    --mount "type=bind,source=$PWD,destination=/out" \
    --entrypoint /bin/bash -w /out/rtl cpnx-rtl-cosim:26.04 -ec '
nice -n 10 verilator --cc --exe --build -j 2 -Wno-fatal -CFLAGS "-O3 -march=native" \
  --output-split 6000 --top-module core --Mdir /out/obj /out/core.sv \
  -f core.f /out/driver.cpp > /out/verilate.log 2>&1 || { tail -n 20 /out/verilate.log; exit 1; }
cp /out/obj/Vcore /out/Vcore
'
(cd rtl; sha256sum --check --quiet ../sources.sha256)
sha256sum --check --quiet driver.sha256
sha256sum Vcore >binary.sha256
