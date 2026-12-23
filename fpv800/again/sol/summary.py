"""Paired quality summary against frozen native F mix from the same indexed prefixes."""
from pathlib import Path
import json,csv,statistics as st
from hashlib import sha256
HERE=Path(__file__).resolve().parent
BASE=HERE.parents[1]/'next/sol/results/a15g1c5-90'
metrics='vmaf neg float_ssim bytes cycles'.split()
def read(p,n):
    raw=p.read_bytes()
    assert sha256(raw).hexdigest()==json.loads((p.parent/'encode.json').read_text())['csv']
    r=list(csv.DictReader(raw.decode().splitlines()))[:n]
    assert len(r)==n
    return r
def averages(rows):
    return {k:st.mean(float(r[k]) for r in rows) for k in metrics}
def stats(p,scenes=('01','02')):
    n=int(p.name.split('-')[-1])
    ref=[];res=[]
    for s in scenes:
        b=BASE/s/'frames.csv'
        if n!=90 or not b.exists():
            b=HERE/'results'/f'sweep-p0c5-{n:02}'/s/'frames.csv'
        t=p/s/'frames.csv'
        if not t.exists() or not (t.parent/'encode.json').exists() or not b.exists():return
        a=read(b,n);q=read(t,n)
        assert [(r['frame'],r['key']) for r in q]==[(r['frame'],r['key']) for r in a]
        ref+=a;res+=q
    out={'variant':p.name,'scenes':'+'.join(scenes)}
    v,r=averages(res),averages(ref)
    out.update({k:round(v[k],6) for k in metrics})
    out.update({'d_'+k:round(v[k]-r[k],6) for k in metrics})
    out.update({'kbps':round(v['bytes']*.24,3),'peak':max(int(t['bytes']) for t in res),
        'rolling':max((int(t['rolling_30']) for t in res if t['rolling_30']),default='-'),
        'cycles_max':max(int(t['cycles']) for t in res)})
    return out
if __name__=='__main__':
    import sys
    scenes=('01','02') if len(sys.argv)==1 else sys.argv[1:]
    rows=[q for p in sorted((HERE/'results').iterdir()) if (q:=stats(p,scenes))]
    w=csv.DictWriter(sys.stdout,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
