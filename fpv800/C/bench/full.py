"""Generate native 30 Hz inputs for complete C playbacks. Host only."""
import sys
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from sweep import U,prepare,sha,SIZE,csv,GEOM
from totals import savecsv
D=ROOT/'C/results'
SUITE=list(csv.DictReader((U/'suite.csv').open()))

def build(row):
    scene=row['id']
    n=int(row['frames'])
    p=U/'raw'/f'{scene}.i420'
    assert p.stat().st_size==n*SIZE
    digest=sha(p)
    checks=[]
    for h in [360,480]:
        native=prepare(scene,h,30,n)
        sz=h*GEOM[h]*3//2
        with native.open('rb') as f:
            for start,frames in [(0,30),(405,90)]:
                f.seek(sz*start)
                assert f.read(sz*frames)==(ROOT/f'work/{scene}-{h}p30-{frames}.i420').read_bytes()
        checks.append(dict(scene=scene,name=row['video'],frames=n,height=h,src_sha256=digest,native_sha256=sha(native)))
        print(scene,n,h,checks[-1]['native_sha256'],flush=True)
    return checks

if __name__=='__main__':
    with ThreadPoolExecutor(2) as pool:
        data=[r for group in pool.map(build,SUITE) for r in group]
    assert sum(x['frames'] for x in data)==29700 and len(data)==32
    savecsv(D/'inputs.csv',data)
