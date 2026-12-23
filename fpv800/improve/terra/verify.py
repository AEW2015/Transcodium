"""Review the retained compact receiver evidence without reopening any media."""
import csv, json, hashlib, statistics, math
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
from settings import PARAMS,TRACK
def read(p):return json.loads(p.read_text())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(name,data):
    with (HERE/name).open('w')as f:
        w=csv.DictWriter(f,fieldnames=data[0]);w.writeheader();w.writerows(data)
def main():
    with (HERE/'screen.csv').open() as f:rows=list(csv.DictReader(f))
    assert len(rows)==41 and len(set(row['params']for row in rows))==len(rows)
    chosen=max((r for r in rows if r['eligible']=='1'),key=lambda row:float(row['vmaf']))
    assert tuple(map(int,chosen['params'].split()))==PARAMS
    assert chosen['name']=='steep12'
    track=[]
    for arch in 'FH':
        tests=[read(HERE/'tracking'/f'{arch}{scene}.json')for scene in ('01','02')]
        assert all(tuple(t['params']['denoise_no_deblock'])==TRACK for t in tests)
        for a,b in zip(*(t['results'] for t in tests),strict=True):
            key=a['method']
            assert b['method']==key
            q=dict(arch=arch,method=key,**{k:a[k]+b[k]for k in ('track_ref','track_match','track_found','track_windows')})
            assert q['track_windows']==48
            track.append({**q,'pct':q['track_match']*100/q['track_ref']})
    assert max((r for r in track if r['arch']=='F'),key=lambda r:r['track_match'])['method']=='denoise_no_deblock'
    save('tracking.csv',track)
    out=[]
    for name in ('F03','H01','H02'):
        r=read(HERE/'confirm'/f'{name}.json')
        assert tuple(r['track_params'])==TRACK and tuple(r['params'])==PARAMS
        assert all(sha(ROOT/path)==digest for path,digest in r['identities'].items())
        q=r['full']
        assert q['split_tasks']['track_match']==q['track']['tasks']['track_match']
        assert q['split_tasks']['word_match']==q['filter']['tasks']['word_match']
        assert q['split_tasks']['object_match']==q['filter']['tasks']['object_match']
        for key in ('copy','current','filter','track'):
            a=q[key]
            assert len(r['elapsed_ns'][key])==r['timeline']
            assert math.isclose(statistics.quantiles(r['elapsed_ns'][key],method='inclusive',n=100)[94]/1e6,a['receiver_p95_ms'])
            out.append(dict(trial=name,process=key,
                **{m:a.get(m) for m in ('ticks','d50_vmaf','d50_neg','d50_ssim','psnr_y','psnr_cb','psnr_cr','receiver_p95_ms','ms_p95','fresh','late','late_plus5')},
                **{m:a['tasks'][m] for m in ('track_ref','track_match','track_found','word_ref','word_match','object_ref','object_match')}))
    save('confirmation.csv',out)
    for name in ('copy','current','filter'):
        a,b=[r for r in out if r['trial'].startswith('H') and r['process']==name]
        print(name,*(round((a[k]+b[k])/2,6) for k in ('d50_vmaf','d50_neg','d50_ssim','psnr_y')))
    times=read(HERE/'budget.json')
    assert len(times['inputs'])==2 and sorted(t['digest'] for t in times['inputs'])==sorted(t['source_trace']for t in read(HERE/'ring.json'))
    print('PASS')
if __name__=='__main__':main()
