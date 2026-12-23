"""Isolate the budget change on the two byte-identical 30-picture control inputs."""
import csv,statistics,sys
from report import R,ROOT,sha,load,data

def compare(scene):
    m,after=data(R/f'H11-e-{scene}-30',load(R/'identity.json'))
    old=ROOT/f'improve/sol/results/H11-c5-30/{scene}'
    meta=load(old/'encode.json')
    assert meta['csv']==sha(old/'frames.csv')
    assert meta['conditioned_sha256']==m['conditioned']
    assert meta['key_frames']==m['key_frames'] and meta['aq']==15
    for k in ('pictures','scene','gain','cost','mode'):
        assert meta[k]==m[k]
    with (old/'frames.csv').open()as f:before=list(csv.DictReader(f))
    for budget,frames,rec in [(3269,before,meta),(3186,after,m)]:
        n=len(frames)
        assert n==30
        sizes=[int(r['bytes'])for r in frames]
        yield dict(scene=scene,tile=budget,pictures=n,kbps=8*sum(sizes)/1000,
           max_packet=max(sizes),above3250=sum(x>3250 for x in sizes),
           bytes_30=sum(sizes),headroom=98000-sum(sizes),
           **{k:statistics.mean(float(r[k])for r in frames) for k in ('vmaf','neg','float_ssim')},
           core=rec['core'],csv=rec['csv'])
if __name__=='__main__':
    assert __debug__
    rows=[r for scene in ('01','02')for r in compare(scene)]
    with (R/'budget.csv').open('w')as f:
        w=csv.DictWriter(f,fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)
    print((R/'budget.csv').read_text())
