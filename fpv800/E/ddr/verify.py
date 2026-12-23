"""Run the standalone scheduling tests and publish counter evidence."""
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess

HERE=Path(__file__).resolve().parent
BUILD=HERE/'build'
REPLAY=HERE.parents[1]/'C/verify/build/capture'
OUT=HERE/'standalone'

def digest(p): return sha256(p.read_bytes()).hexdigest()

def run(motion,split):
    scenario=('motion' if motion else 'aligned')+('-split' if split else '')
    if scenario=='aligned-split': scenario='split'
    exe=BUILD/scenario/('Vmotion_axi' if motion else 'Vlast_axi')
    prefix='motion-' if motion else ''
    for part in ('sources','binaries'):
        subprocess.run(['sha256sum','--check','--quiet',BUILD/f'{prefix}{part}.sha256'],cwd=HERE,check=True)
    proc=subprocess.run([exe,REPLAY],capture_output=True,text=True,check=True,timeout=120)
    report=OUT/(scenario+'.csv')
    report.write_text(proc.stdout)
    (OUT/(scenario+'.log')).write_text(proc.stderr)
    rows=list(csv.DictReader(proc.stdout.splitlines()))
    failed=sum(x.startswith('PASS ') for x in proc.stderr.splitlines())-1
    assert len(rows)==(16 if motion else 21)
    assert failed==(10 if motion else 21)
    assert all(int(r['write_beats'])*32==int(r['bytes'])==int(r['verify_beats'])*32 for r in rows)
    assert all(int(r['prior_beats'])*32==(0 if (r.get('key')=='1' or r['mode']=='key') else int(r['bytes'])) for r in rows)
    assert all(r['write_replies']==r['write_bursts']==r['verify_bursts'] for r in rows)
    if motion: assert all(sum(int(r[k]) for k in 'center left right up down upleft upright downleft downright'.split())*272==int(r['prior_beats'])*32 for r in rows)
    print(scenario,len(rows),'complete',failed,'negative',flush=True)
    return dict(frames=len(rows),negatives=failed,source_sha256=digest(BUILD/f'{prefix}sources.sha256'),
            sources={n:h for h,n in map(str.split,(BUILD/f'{prefix}sources.sha256').read_text().splitlines())},
            fixture_sha256={f'{h}p30/{i}.env.last':digest(REPLAY/f'{h}p30/{i}.env.last') for h in (360,480) for i in range(4 if motion else 3)},
            exe_sha256=digest(exe),csv_sha256=digest(report),log_sha256=digest(OUT/(scenario+'.log')))

def main():
    OUT.mkdir(exist_ok=True)
    tests={k:run(m,s) for k,m,s in [('aligned',0,0),('split',0,1),('motion',1,0),('motion-split',1,1)]}
    with (OUT/'bandwidth.csv').open('w') as f:
        w=csv.writer(f)
        w.writerow('width,height,coded_w,coded_h,bytes_per_picture,prior_bursts_sequential,prior_bursts_paired,write_bursts,verify_bursts,logical_bytes_per_sec,verified_bytes_per_sec'.split(','))
        for width,height in [(640,360),(854,480),(960,540),(1280,720),(1920,1080)]:
            x,y=(((k+63)//64)*64 for k in (width,height))
            n=x*y//256*272
            count=(n+2047)//2048
            pairs=sum(1+(32*j%4096+544>4096) for j in range(0,n//32,17)) if height<=480 else ''
            w.writerow([width,height,x,y,n,count,pairs,count,count,n*59,n*89])
    metadata=dict(scope='RTL with deterministic AXI subordinate, no physical PHY or timing estimate',codec_hz=250000000/3,
                 axi_hz=150000000,timeout_ticks=512,tests=tests,frames=sum(d['frames'] for d in tests.values()),
                 negatives=sum(d['negatives'] for d in tests.values()),bandwidth_sha256=digest(OUT/'bandwidth.csv'))
    (OUT/'results.json').write_text(json.dumps(metadata,indent=2)+'\n')
if __name__=='__main__': main()
