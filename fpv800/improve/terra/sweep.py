"""Train on native F decoded clips, testing constant per-picture parameters.

Use only prefixes. Concatenate four evenly spaced 13-frame runs per source,
discarding both boundary samples for scores to avoid discontinuous VMAF motion
context. Use the 11 interior frames for standard optical flow as well.
No deadlines are simulated in this initial parameter screen.
"""
import argparse, csv, hashlib, json, os, sys, time, subprocess, concurrent.futures
from pathlib import Path
for key in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','OMP_THREAD_LIMIT'):
    os.environ[key]='1'
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BASE=ROOT/'again/terra'
sys.path[:0]=[str(BASE),str(ROOT)]
from metric import Metric, decoder, SIZE, FIELDS, DIMS, RAW, BASE as FF
from receiver import Filter, DEFAULT
from vision.score import score, summarize

CANDIDATES={
    'copy':(0,)*8,
    'deblock':(2,32,14,1,48,0,0,0),
    'four':(2,32,14,1,48,1,4,12),
    'current':DEFAULT,
    'twelve':(2,32,14,1,48,1,12,12),
    'sixteen':(2,32,14,1,48,1,16,12),
    'taper':(2,44,14,1,48,1,12,8),
    'limit':(2,32,14,1,48,1,12,5),
    'low':(2,36,14,1,48,1,8,6),
    'wide':(3,38,14,1,48,1,12,9),
    'strong':(3,44,14,1,48,1,16,8),
    'local5':(2,36,14,1,48,2,4,6),
    'rawboost':(0,0,0,0,48,1,8,12),
}
UP=[*FF,*RAW,DIMS,'-framerate','30','-i','pipe:0','-vf','scale=1920:1080:flags=bicubic,setsar=1',
    '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
REF=3110400
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def read_windows(d,ticks):
    m=json.loads((d/'encode.json').read_text())
    n=m['timeline']
    assert 23<=n<=270 and m['source_frames']==list(range(n)) and m['start']==0
    assert m['arch'] in 'FH' and m['fps']==30 and (m['width'],m['height'])==(854,480)
    assert m['obu_sha256']==sha(d/'stream.obu') and m['trace_sha256']==sha(d/'stream.csv')
    assert ticks==sorted(set(ticks)) and ticks[0]>0 and ticks[-1]+11<n
    indices=[j for k in ticks for j in range(k-1,k+12)]
    assert indices==sorted(set(indices))
    frames=[]
    with decoder(d/'stream.obu')as dec:
        for j in range(n):
            x=dec.stdout.read(SIZE)
            assert len(x)==SIZE
            if j in indices:frames.append(x)
        assert len(frames)==13*len(ticks) and not dec.stdout.read(1) and dec.wait()==0
    fd=os.memfd_create('screen')
    src=Path(f'/proc/{os.getpid()}/fd/{fd}')
    hashes=[]
    with open(m['source'],'rb')as ref:
        for k in ticks:
            ref.seek((k-1)*REF)
            raw=ref.read(13*REF)
            assert len(raw)==13*REF and os.write(fd,raw)==len(raw)
            hashes.append(hashlib.sha256(raw).hexdigest())
    return m,frames,fd,src,hashes
def evaluate(job):
    name,params,frames,src=job
    f=Filter(params=params);f.apply(frames[0])
    meter=Metric(src)
    times=[];outputs=[]
    try:
        for k,frame in enumerate(frames):
            begin=time.perf_counter_ns()
            out=f.apply(frame)
            times.append((time.perf_counter_ns()-begin)/1e6)
            meter.write(out)
            if 0<k%13<12:outputs.append(bytes(out))
        q=meter.finish(len(frames)).reshape(-1,13,len(FIELDS))[:,1:12]
    finally:
        if meter.proc.poll() is None:meter.proc.kill();meter.proc.wait()
    return name,params,q,outputs,times
def run(d,ticks,labels,jobs,tasks,dest):
    meta,frames,fd,src,hashes=read_windows(d,ticks)
    rows=[];raw=[]
    fields=('track_match','track_ref','track_found','object_ref','object_match','object_pred','word_ref','word_match')
    try:
        with concurrent.futures.ThreadPoolExecutor(jobs)as pool,src.open('rb')as original:
            for name,params,q,outputs,times in pool.map(evaluate,[(nm,CANDIDATES[nm],frames,src)for nm in labels]):
                windows=[]
                for i,k in enumerate(ticks):
                    original.seek((i*13+1)*REF)
                    source=original.read(11*REF)
                    rec=subprocess.check_output(UP,input=b''.join(outputs[i*11:i*11+11]))
                    assert len(source)==len(rec)==11*REF
                    row=score(source,rec,frames=[0],steps=10,objects=tasks,ocr=tasks)
                    windows.append(dict(tick=k,source_sha256=hashes[i],**row,**dict(zip(FIELDS,q[i].mean(axis=0)))))
                counts=summarize(windows)
                row=dict(arch=meta['arch'],scene=meta['scene'],name=name,params=' '.join(map(str,params)),ticks=len(ticks)*11,
                         **dict(zip(FIELDS,q.mean(axis=(0,1)))),p50_ms=np.percentile(times,50),p95_ms=np.percentile(times,95),
                         **{k:counts[k] for k in fields})
                rows.append(row);raw.append(dict(**row,windows=windows,elapsed_ms=times))
                print(d.name,name,' '.join(f'{r:.5f}' for r in q.mean(axis=(0,1))[:3]),row['track_match'],row['track_ref'],flush=True)
    finally:os.close(fd)
    dest.mkdir(exist_ok=True)
    with (dest/(meta['arch']+meta['scene']+'.json')).open('x') as f:
        json.dump(dict(windows=ticks,task_scan=tasks,experiment=meta['experiment'],entry=meta['entry'],
                    identities={p.name:sha(p) for p in (d/'encode.json',d/'stream.csv',d/'stream.obu',BASE/'metric.py',
                       BASE/'receiver.py',BASE/'post.so',ROOT/'vision/score.py',Path(__file__))},results=raw),f,indent=1)
    with (dest/(meta['arch']+meta['scene']+'.csv')).open('x')as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
if __name__=='__main__':
    assert __debug__
    ap=argparse.ArgumentParser()
    ap.add_argument('trials',type=Path,nargs='+')
    ap.add_argument('--out',required=True,type=Path)
    ap.add_argument('--ticks',type=int,nargs='+',default=[9,78,147,216])
    ap.add_argument('--labels',nargs='+',choices=CANDIDATES,default=list(CANDIDATES))
    ap.add_argument('-j',type=int,choices=(1,2,3),default=2)
    ap.add_argument('--tasks',action='store_true')
    a=ap.parse_args()
    for d in a.trials:run(d,a.ticks,a.labels,a.j,a.tasks,a.out)
