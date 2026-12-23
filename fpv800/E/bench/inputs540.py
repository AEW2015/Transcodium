"""Create all complete 540p30 inputs once, off FPGA, using the suite's Lanczos rule."""
from pathlib import Path
import os,sys
os.environ['OPENBLAS_NUM_THREADS']='1'
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench.full import SUITE,U,prepare,sha,SIZE,csv,GEOM,savecsv
rows=[]
src540={v['scene']:v for v in csv.DictReader((ROOT/'C/results/inputs.csv').open()) if v['height']=='480'}
for r in SUITE:
    i=r['id']
    n=int(r['frames'])
    old=src540[i]
    src=U/'raw'/f'{i}.i420'
    assert n==int(old['frames']) and src.stat().st_size==n*SIZE and sha(src)==old['src_sha256']
    f=prepare(i,540,30,n)
    native=ROOT/'work'/f'{i}-540p30-30.i420'
    with f.open('rb') as raw:assert raw.read(native.stat().st_size)==native.read_bytes()
    rows.append(dict(old,height=540,native_sha256=sha(f)))
    print(i,n,flush=True)
assert len(rows)==16 and sum(int(v['frames']) for v in rows)==14850
savecsv(ROOT/'E/results/inputs540.csv',rows)
