"""Tuning-only paired comparisons. Never read reference frames beyond tick 269."""
import argparse,csv,hashlib,json,os,subprocess,sys,time
import concurrent.futures as ft
from pathlib import Path
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from improve.terra.sweep import read_windows,UP,REF
from metric import Metric,decoder,SIZE,FIELDS
from pilot.astra.receiver import Filter,LIB,OLD_LIB,GROUPS
from pilot.astra.settings import CURRENT,TRACK,MILD
from pilot.astra.trace import validate
from pilot.astra import motion
from vision.score import summarize,corners,follow,i420,H,tracks
import numpy as np

HASH=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
READ=lambda p:json.loads(p.read_bytes())
CASES={'steep12':CURRENT,'mild12':MILD}
CASES.update({f'r{rule}t{t}':CURRENT+(rule,t)
              for rule,t in [(1,12),(1,16),(1,22),(2,14),(2,24),(3,16),(5,12),(6,16),(7,12)]})
TICKS=[9,78,147,216]
MODES=['plain','similarity','translation','phase']
def check(d):
    marker=HERE.parent/'records'/d.parent.parent.name/d.parent.name/d.name/'verified.json'
    contents=READ(marker)
    assert {'stream.csv','encode.json','score.json','scores.json','quality.json'}<=contents.keys()
    for p,h in contents.items():assert HASH(d/p)==h
    meta=READ(d/'encode.json')
    src=Path(meta['source'])
    info=READ(d/'score.json')
    assert meta['timeline']==270 and meta['source_frames']==list(range(270))
    assert meta['start']==0 and meta['live']==False and meta['scene'] in ('01','02')
    assert HASH(d/'stream.obu')==meta['obu_sha256']==info['stream_sha256']
    with (d/'stream.csv').open()as f:validate(meta,READ(d/'scores.json'),list(csv.DictReader(f)))
    h=hashlib.sha256()
    with src.open('rb')as f:
        for j in range(270):
            part=f.read(REF)
            assert len(part)==REF
            h.update(part)
    assert h.hexdigest()==info['src_sha256']
    identity=dict(arch=meta['arch'],scene=meta['scene'],entry=meta['entry'],experiment=meta['experiment'],
        obu=meta['obu_sha256'],src=info['src_sha256'],receipt=HASH(marker),files={
            str(p.relative_to(ROOT)):HASH(p)for p in (Path(__file__),HERE/'adaptive.cpp',LIB,OLD_LIB,
            HERE/'receiver.py',HERE/'motion.py',ROOT/'vision/score.py',ROOT/'again/terra/metric.py',ROOT/'improve/terra/sweep.py')})
    return meta,identity

def run(fixture,identity,ticks,cases,jobs):
    m,frames,fd,src,hashes=read_windows(fixture,ticks)
    def measure(label):
        params=CASES[label]
        f=Filter(params=params)
        f.apply(frames[0])
        times=[];counts=[]
        meter=Metric(src)
        try:
            for x in frames:
                begin=time.perf_counter_ns()
                y=f.apply(x)
                times.append((time.perf_counter_ns()-begin)*1e-6)
                if f.mild_count is not None:counts.append(f.mild_count)
                meter.write(y)
            q=meter.finish(len(frames)).reshape(-1,13,len(FIELDS))[:,1:12]
        finally:
            if meter.proc.poll() is None:meter.proc.kill();meter.proc.wait()
        row=dict(label=label,params=params,ticks=ticks,frames=len(ticks)*11,
                 **dict(zip(FIELDS,q.mean(axis=(0,1)),strict=True)),
                 p95_ms=float(np.percentile(times,95)),fraction=float(np.mean(counts)/GROUPS)if counts else float(label=='mild12'),
                 windows=q.mean(axis=1).tolist())
        print(m['entry'],m['scene'],label,' '.join(f'{row[k]:.5f}'for k in ['vmaf','neg','float_ssim','p95_ms','fraction']),flush=True)
        return row
    try:
        with ft.ThreadPoolExecutor(max_workers=jobs)as pool:
            rows=list(pool.map(measure,cases))
    finally:os.close(fd)
    return dict(ids=identity,reference_windows=hashes,fields=FIELDS,cases=rows)

def track(d,meta,identity,modes):
    f=Filter(params=TRACK)
    rows={mode:[]for mode in modes}
    times={mode:[]for mode in modes}
    with decoder(d/'stream.obu')as dec,open(meta['source'],'rb')as source:
        for tick in range(0,264,11):
            x=[dec.stdout.read(SIZE)for i in range(11)]
            assert all(len(item)==SIZE for item in x)
            native=b''.join(bytes(f.apply(frame))for frame in x)
            disp=subprocess.check_output(UP,input=native)
            truth=source.read(11*REF)
            assert len(disp)==len(truth)==REF*11
            src=i420(truth)[:,:H];obs=i420(disp)[:,:H]
            ref=follow(src,corners(src[0]))
            for mode in modes:
                result=motion.follow(obs,mode)
                q=motion.compare(ref,result)
                if mode=='plain':assert q==tracks(src,obs)
                costs=result[3]
                times[mode].extend(costs['step_ns'])
                rows[mode].append(dict(tick=tick,**q,active=sum(costs['used']),corners_ns=costs['corners_ns'],
                    median_ns=float(np.median(costs['step_ns'])),coarse_ns=float(np.median(costs['coarse_ns']))))
        assert len(dec.stdout.read())==6*SIZE and dec.wait()==0
    summary=[]
    for mode in modes:
        total=summarize(rows[mode])
        item=dict(mode=mode,**{k:v for k,v in total.items()if k.startswith('track')},
                  active=sum(r['active']for r in rows[mode]),p95_ms=float(np.percentile(times[mode],95)*1e-6),
                  median_ms=float(np.median(times[mode])*1e-6))
        print(meta['entry'],d.name,mode,item,flush=True)
        summary.append(item)
    return dict(ids=identity,track_params=TRACK,summary=summary,windows=rows)

if __name__=='__main__':
    if not __debug__:raise RuntimeError('run with assertions')
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('dirs',type=Path,nargs='+')
    p.add_argument('--jobs',type=int,choices=[1,2],default=2)
    p.add_argument('--out',type=Path,required=True)
    p.add_argument('--labels',choices=list(CASES),nargs='+',default=list(CASES))
    p.add_argument('--modes',choices=MODES,nargs='+',default=MODES)
    p.add_argument('--ticks',type=int,nargs='+',default=TICKS)
    p.add_argument('--motion',action='store_true')
    opts=p.parse_args()
    assert HERE in opts.out.resolve().parents
    opts.out.mkdir(exist_ok=True)
    for d in opts.dirs:
        meta,ids=check(d)
        name=f"{ids['arch']}-{ids['entry']}-{ids['scene']}.json"
        path=opts.out/name
        assert not path.exists()
        result=(track(d,meta,ids,opts.modes)if opts.motion else run(d,ids,opts.ticks,opts.labels,opts.jobs))
        with path.open('x')as out:json.dump(result,out,indent=1)
