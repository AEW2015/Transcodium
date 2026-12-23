"""Stage the matched G/H host paths and simulation fixture using the shared-clock build."""
from pathlib import Path
import re,shutil,sys,json
from stage import stage,ROOT
a=sys.argv[1]
assert a in ('G','H')
base=ROOT/a; verify=base/'verify';(verify/'build').mkdir(exist_ok=True)
shutil.copy2(ROOT/'E/verify/build/libcheck.so',verify/'build/libcheck.so')
for src in ['lpc7e.py','verify/check_last.py','verify/check_camera.py','verify/camera_fixture.py']:
    text=(ROOT/'E'/src).read_text().replace('lpc7e','lpc7'+a.lower()).replace('on-chip','LPDDR4')
    text=re.sub(r'\bE\b',a,text)
    text=text.replace('external LAST transfer','PCIe reference transfer')
    (base/src.replace('lpc7e','lpc7'+a.lower())).write_text(text)
(verify/'requester_capture.py').write_text('''import sys,json,hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent
BUILD=HERE/'build'
ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE.parent))
tree=ROOT/'E/ddr/matched/build/shared-'''+a+''''
SIM=tree/'obj/Vprobe'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def fixed_source():
    compare=ROOT/HERE.parent.name/'build/staged/rtl'
    src=tree/'rtl'
    common={}
    for name in ['dma_bench_wide.sv','dma_bench.sv']+(src/'rtl.f').read_text().split():
        assert sha(src/name)==sha(compare/name),name
        common[name]=sha(src/name)
    result=dict(shared=common,binary=sha(SIM),clk_mhz=250/3)
    (HERE/'results.json').write_text(json.dumps(result,indent=2))
''')
stage(a)
p=base/'build/paired_capture.py'
s=p.read_text().replace('from C.bench.full import SUITE','from C.bench.full import SUITE\nfrom E.adapter.telemetry import snapshot')
s=s.replace('        output.write(packet)','''        if fd>=0:
            telemetry=snapshot(fd,sub,frames[-1]["generation"] if j else None)
        else:telemetry={}
        output.write(packet)''').replace('last_check128=check))','last_check128=check,**telemetry))')
s=s.replace('        assert len(run)==','        assert len(run)==')
p.write_text(s)
p=base/'build/paired_session.sh'
p.write_text(p.read_text().replace('review/audit.py','G/audit.py'))
