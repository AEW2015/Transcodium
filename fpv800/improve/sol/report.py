"""Verify compact flight evidence and emit comparable paired-prefix measurements."""
from pathlib import Path
from hashlib import sha256
import csv,json,statistics as st
HERE=Path(__file__).resolve().parent
RESULTS=HERE/'results'
def read(path):return json.loads(path.read_text())
def sum_hash(path):return sha256(path.read_bytes()).hexdigest()

def rows_for(d,scene):
    p=d/scene
    q=read(p/'encode.json')
    meta=HERE/'build'/d.name.split('-')[0]/'binary.sha256'
    assert q['core']==meta.read_text().split()[0] and q['csv']==sum_hash(p/'frames.csv')
    assert q['scene']==scene and q['gain']==1 and q['aq']==15
    n=int(d.name.split('-')[-1])
    assert q['pictures']==n and q['last_bytes']==487424*n
    rows=list(csv.DictReader((p/'frames.csv').read_text().splitlines()))
    assert len(rows)==n
    sizes=[]
    for i,r in enumerate(rows):
        assert int(r['frame'])==i
        inter=1-int(r['key'])
        assert int(r['columns'])==inter*1792*16*q['mode']
        if 'pressure' in r:
            assert int(r['searches'])==int(r['replayed'])==inter*1792
            assert sum(int(r.get(k,0)) for k in ('diff36','diff40','minus48','plus48','minus64','plus64'))==int(r['offset4'])
            r['codec_cycles']=r['cycles']
        else:
            assert int(r['prior'])==inter*15232 and int(r['written'])==int(r['verified'])==15232
            assert int(r['codec_cycles'])*3==int(r['cycles'])
        sizes.append(int(r['bytes']))
        if i>=29:assert int(r['rolling_30'])==sum(sizes[-30:])
        else:assert not r['rolling_30']
    assert max(sizes)==q['stats']['max_bytes']
    assert q['key_frames']==[i for i,r in enumerate(rows) if int(r['key'])]
    if n>=30:
        # Each comparison has the same whole picture, external filter and keys.
        ref=read(RESULTS/f'F11-c5-{n}'/scene/'encode.json')
        assert ref['conditioned_sha256']==q['conditioned_sha256']
        assert ref['key_frames']==q['key_frames']
    return rows

def summarize(d,scenes):
    rows=sum([rows_for(d,s) for s in scenes],[])
    kbps=st.mean(int(r['bytes']) for r in rows)*.24
    windows=[int(r['rolling_30']) for r in rows if r['rolling_30']]
    out=dict(variant=d.name,scene='+'.join(scenes),pictures=len(rows))
    for k in ('vmaf','neg','float_ssim','codec_cycles'):
        out[k]=round(st.mean(float(r[k]) for r in rows),6)
    out['inter_cycles']=round(st.mean(int(r['codec_cycles']) for r in rows if r['key']=='0'),3)
    out['peak_cycles']=max(int(r['codec_cycles']) for r in rows)
    out['mean_ms_at_83_333MHz']=round(out['codec_cycles']*3/250000,6)
    out['kbps']=round(kbps,3)
    out['peak_bytes']=max(int(r['bytes']) for r in rows)
    out['peak_rolling_30']=max(windows,default='')
    out['oversize']=sum(int(r['bytes'])>3333 for r in rows)
    out['excess_windows']=sum(w>100000 for w in windows)
    out['inter_blocks']=sum(int(r['columns'])//(16*int(d.name[1:].split('-')[0])) for r in rows)
    for k in ('left32','right32','left4','right4','left8','right8','offset4'):
        out[k]=sum(int(r.get(k,0)) for r in rows)
    return out
def write(path,rows):
    with path.open('w') as f:
        w=csv.DictWriter(f,fieldnames=rows[0]);w.writeheader();w.writerows(rows)
if __name__=='__main__':
    paths=sorted(p for p in RESULTS.iterdir() if p.is_dir() and all((p/s/'encode.json').exists() for s in ('01','02')))
    paired=[summarize(p,('01','02')) for p in paths]
    write(RESULTS/'paired.csv',paired)
    write(RESULTS/'scenes.csv',[summarize(p,[s]) for p in paths for s in ('01','02')])
    for r in paired: print(*(v for v in list(r.values())[:15]))
