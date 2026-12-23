"""Compare only matched native frames and like cadences. Keep compact counts and score summaries."""
from pathlib import Path
from hashlib import sha256
from statistics import mean
import csv,json
ROOT=Path(__file__).resolve().parent
DB=ROOT/'results'
def sha(p):
    return sha256(p.read_bytes()).hexdigest()
def load(p):
    scene=json.loads((p/'encode.json').read_text())
    assert scene['core']==(ROOT/'build/F11/binary.sha256').read_text().split()[0]
    assert scene['csv']==sha(p/'frames.csv')
    assert scene['decoders']==['libdav1d','libaom-av1']
    frames=list(csv.DictReader((p/'frames.csv').open()))
    assert len(frames)==scene['pictures'] and scene['last_bytes']==len(frames)*487424
    assert all(int(f['frame'])==i for i,f in enumerate(frames))
    for i in range(29,len(frames)):
        assert sum(int(z['bytes']) for z in frames[i-29:i+1])==int(frames[i]['rolling_30'])
    return scene,frames
def compare(d):
    clips=[load(d/c) for c in ('01','02')]
    scenes=[s for s,_ in clips]
    frames=[f for _,rs in clips for f in rs]
    n=scenes[0]['pictures']
    ref='F11-c5-p90-'+str(n)+('-edge0' if 'windows'in scenes[0] else '')
    for s,rs in clips:
        b,_=load(DB/ref/s['scene'])
        assert all(s[k]==b[k] for k in ('pictures','native_sha256','filter','detail','core'))
        if s['period']==b['period']:assert s['key_frames']==b['key_frames']
        if s.get('boost',0)==0:assert s['conditioned_sha256']==b['conditioned_sha256']
        assert [z['track_ref'] for z in s.get('windows',[])]==[z['track_ref'] for z in b.get('windows',[])]
    r=dict(label=d.name,pictures=2*n,aq9=sum(int(f['aq'])==9 for f in frames))
    for k in ('vmaf','neg','float_ssim','cycles'):
        r[k]=round(mean(float(f[k]) for f in frames),6)
    sizes=[int(f['bytes']) for f in frames]
    peak=max(int(f['rolling_30']) for f in frames if f['rolling_30'])
    r.update(kbps=round(.24*sum(sizes)/len(frames),3),max_bytes=max(sizes),
        above_target=sum(b>3250 for b in sizes),above_3266=sum(b>3266 for b in sizes),
        max_window=peak,above_window=sum(int(f['rolling_30'] or 0)>98000 for f in frames),
        last_bytes=sum(s['last_bytes'] for s in scenes))
    windows=[w for s in scenes for w in s.get('windows',[])]
    r.update({k:sum(w[k] for w in windows) if windows else '' for k in ('track_ref','track_match','track_found')})
    return r
def main():
    rows=[compare(d) for d in sorted(DB.glob('F11-*')) if all((d/c/'encode.json').exists() for c in ('01','02'))]
    for r in rows:print(*r.values())
    with (DB/'paired.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
if __name__=='__main__':main()
