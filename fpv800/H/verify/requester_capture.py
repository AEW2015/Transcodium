import sys,json,hashlib
from pathlib import Path
HERE=Path(__file__).resolve().parent
BUILD=HERE/'build'
ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE.parent))
tree=ROOT/'E/ddr/matched/build/shared-H'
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
