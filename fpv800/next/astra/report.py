"""Regenerate compact RTL evidence from the scored training prefixes."""
from pathlib import Path
from statistics import mean
from hashlib import sha256
import csv,json
HERE=Path(__file__).resolve().parent
RES=HERE/'results'
def load(name,scene,n):
    p=RES/f'{name}-{scene}-{n}.json'
    r=json.loads(p.read_text())
    assert (r['trial'],r['scene'],r['n'],r['pictures'])==(name,scene,n,n)
    sizes=[row[2] for row in r['rows']]
    assert len(sizes)==n and r['max_bytes']==max(sizes)
    assert r['window_peak']==max(sum(sizes[i:i+30]) for i in range(n-29))
    return r

def paired(variant,n,scenes=('01','02')):
    base='bypass' if n==30 else 'base'
    runs=[load(variant,i,n) for i in scenes]
    refs=[load(base,i,n) for i in scenes]
    for r,b in zip(runs,refs):
        assert all(r[k]==b[k] for k in ['scene','native_sha256','conditioned_sha256','n'])
        assert [x[:2] for x in r['rows']]==[x[:2] for x in b['rows']]
        if variant=='rt0':
            assert all(r[k]==b[k] for k in ('obu_sha256','decoded_sha256','frame_record_hashes_sha256','rows'))
    row=dict(trial=variant,frames=n*len(runs))
    for k in ('vmaf','neg','float_ssim','kbps'):
        row[k]=mean(r[k] for r in runs)
        row['d_'+k]=mean(r[k]-b[k] for r,b in zip(runs,refs))
    for k in ('max_bytes','window_peak'):row[k]=max(r[k] for r in runs)
    for k in ('oversize','excess_windows'):row[k]=sum(r[k] for r in runs)
    for r,b in zip(runs,refs):
        for k in ('vmaf','neg','float_ssim'):row['d_'+k+'_'+r['scene']]=r[k]-b[k]
    return {k:round(v,6) if type(v)==float else v for k,v in row.items()}

for n,suite in [(30,'screen'),(90,'runtime'),(90,'gate')]:
    names=sorted(p.name.split('-')[0] for p in RES.glob(f'*-01-{n}.json') if (RES/p.name.replace('-01-','-02-')).is_file())
    if suite=='gate':
        names=[x for x in names if x.startswith('gate')]
        if not names:continue
        names+=['rt15','base']
    else:names=[x for x in names if not x.startswith('gate')]
    rows=[paired(v,n) for v in names]
    rows.sort(key=lambda x:-x['vmaf'])
    print(suite,len(rows))
    with (RES/(suite+'.csv')).open('w') as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
    for r in rows:print(r['trial'],*(r[k] for k in ('d_vmaf','d_neg','d_float_ssim','kbps','max_bytes','window_peak')))
