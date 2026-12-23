"""Independent paired screen on one H/F capture, without any hardware access.

Pass a completed trial directory containing stream.obu, stream.csv, encode.json
and scores.json plus the original I420 source. Run before deleting raw media.
The timeline uses measured packet service and a modeled FIFO on the AV1 link.
Measure both native identity-copy and filtering on the *same* decoded pictures.
Give each treatment its own serial queue, clocked only by its own elapsed times.
The established unmodified deadline calculation is also retained separately.
"""
from pathlib import Path
import time,sys,json,hashlib,csv,argparse,bisect,collections,os
for key in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS'):os.environ[key]='1'
import numpy as np
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from receiver import DEFAULT,Filter,LIB
from metric import Metric,decoder,FIELDS,SIZE,BLANK
ZERO=(0,)*8

def read(path):return json.loads(path.read_text())
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def original(src,timeline,live,stamps,arrival,selected,check):
    assert selected==sorted(set(selected)) and len(selected)==len(arrival)
    assert len(stamps)==timeline and selected[-1]<timeline and stamps==sorted(stamps)
    assert src.stat().st_size>=timeline*3110400
    if live:assert src.stat().st_size==timeline*3110400
    shown=[-1,*selected]
    schedule=[shown[min(bisect.bisect_right(selected,k),bisect.bisect_right(arrival,ts+50))]for k,ts in enumerate(stamps)]
    if check is not None:assert schedule==check
    return schedule
def summary(q,stamps,selected,schedule,completion,elapsed,start):
    delays=np.array([t-stamps[k]for t,k in zip(completion,selected)if k>=start])
    shown=schedule[start:]
    result=dict(ticks=len(shown),pictures=len(delays),fresh=sum(k==x for k,x in enumerate(shown,start)),
                late=int(np.sum(delays>50)),late_plus5=int(np.sum(delays>45)),blank=shown.count(-1),
                repeats=sum(k>=start and k>0 and v>=0 and v==schedule[k-1] for k,v in enumerate(schedule)),
                ms_p95=float(np.percentile(delays,95)),ms_max=float(max(delays)))
    if elapsed is not None:
        use=[v/1e6 for k,v in zip(selected,elapsed) if k>=start]
        result.update({f'receiver_p{p}_ms':float(np.percentile(use,p))for p in (50,95,99)})
        result.update(receiver_max_ms=max(use))
    result.update({k:float(np.mean(q[start:,j])) for j,k in enumerate(('d50_vmaf','d50_neg','d50_ssim','psnr_y','psnr_cb','psnr_cr')[:q.shape[1]])})
    return result

class Service:
    def __init__(self,params,src):
        self.pool=[Filter(params=params) for _ in range(3)]
        self.params=params
        self.done=[];self.elapsed=[];self.shown=[]
        self.waiting=collections.deque()
        self.current=(-1,None,BLANK)
        self.meter=Metric(src)
        for f in self.pool:f.apply(BLANK)
    def add(self,j,t,frame):
        f=self.pool.pop() if self.pool else Filter(params=self.params)
        begin=time.perf_counter_ns()
        output=f.apply(frame)
        elapsed=time.perf_counter_ns()-begin
        self.elapsed.append(elapsed)
        self.done.append(max(self.done[-1] if self.done else 0,t)+elapsed/1e6)
        self.waiting.append((j,f,output,self.done[-1]))
    def tick(self,stamp):
        while self.waiting and self.waiting[0][3]<=stamp+50:
            old=self.current[1]
            if old is not None:self.pool.append(old)
            self.current=self.waiting.popleft()
        self.shown.append(self.current[0])
        self.meter.write(self.current[2])
    def finish(self,n):
        q=self.meter.finish(n)
        q[np.array(self.shown)<0]=0
        return q

def measure(stream,src,meta,t,baseline,params=DEFAULT,tasks=False):
    live=meta['live'];timeline=meta['timeline']
    selected=t['selected'];arrival=t['arrival_ms']
    assert selected==meta['source_frames']
    if live:
        raw=meta['capture']['raw']
        stamps=[(r['dequeue_ns']-raw[0]['dequeue_ns'])*1e-6 for r in raw]
    else:stamps=[j*1000/30 for j in range(timeline)]
    original_shown=original(src,timeline,live,stamps,arrival,selected,t['d50_source'])
    assert len(baseline)==timeline and len(t['bytes'])==len(selected)
    assert digest(stream)==meta['obu_sha256']
    assert stream.stat().st_size==sum(t['bytes'])
    out=dict(version=1,arch=meta['arch'],scene=meta['scene'],entry=meta['entry'],live=live,
             picture_count=len(selected),timeline=timeline,obu_sha256=meta['obu_sha256'],params=list(params),
             identities={p.name:digest(p)for p in (HERE/'post.cpp',LIB,HERE/'score.py',HERE/'receiver.py',HERE/'metric.py')},
             source=str(src),total_av1_bytes=sum(t['bytes']),reference_clock='USB dequeue' if live else '30 Hz')
    windows=set()
    if tasks:
        import vision_tasks
        windows={i for j in vision_tasks.start_ticks(meta)for i in range(j,j+11)}
        out['identities']['vision_tasks.py']=digest(HERE/'vision_tasks.py')
    controls={'copy':Service(ZERO,src),'filter':Service(params,src)}
    jobs=list(controls.values());i=0
    slices={k:{}for k in controls}
    try:
        with decoder(stream)as dec:
            for k,stamp in enumerate(stamps):
                if i<len(selected) and selected[i]==k:
                    frame=dec.stdout.read(SIZE);assert len(frame)==SIZE
                    for job in jobs[::1 if i%2 else -1]:job.add(k,arrival[i],frame)
                    i+=1
                for key,job in controls.items():
                    job.tick(stamp)
                    if k in windows:slices[key][k]=bytes(job.current[2])
            assert i==len(selected) and not dec.stdout.read(1) and dec.wait()==0
        measurements={k:j.finish(timeline)for k,j in controls.items()}
    finally:
        for job in jobs:
            proc=job.meter.proc
            if proc.poll() is None:proc.kill();proc.wait()
    if original_shown==controls['copy'].shown:
        assert np.max(np.abs(measurements['copy'][:,:3]-baseline))<1e-5
    for start in ([0,540] if not live and timeline>540 and src.stat().st_size==timeline*3110400 else [0]):
        q={'original':summary(baseline,stamps,selected,original_shown,arrival,None,start)}
        for key,job in controls.items():
            q[key]=summary(measurements[key],stamps,selected,job.shown,job.done,job.elapsed,start)
        for against in ('original','copy'):
            q['delta_vs_'+against]={k:q['filter'][k]-q[against][k] for k in ('late','late_plus5','fresh','d50_vmaf','d50_neg','d50_ssim','ms_p95')}
        out['full' if start==0 else 'holdout']=q
    if tasks:vision_tasks.scan(src,meta,slices,out)
    out['elapsed_ns']={k:j.elapsed for k,j in controls.items()}
    out['display_changes']={k:[[i,src]for i,src in enumerate(j.shown) if src!=original_shown[i]] for k,j in controls.items()}
    return out

def trial(d,tasks=False):
    meta=read(d/'encode.json');t=read(d/'scores.json')
    assert meta['arch']in ('F','H')and(meta['width'],meta['height'],meta['fps'])==(854,480,30)
    assert meta['trace_sha256']==digest(d/'stream.csv') and meta['start']==0
    src=Path(meta['source'])
    if meta['live'] and not src.exists():src=d/'live.i420'
    assert sum(t['bytes'])==(d/'stream.obu').stat().st_size
    with (d/'stream.csv').open() as f:
        rows=list(csv.DictReader(f))
    assert [int(r['bytes'])for r in rows]==t['bytes']
    assert [int(r['frame'])for r in rows] in (t['selected'],list(range(len(rows))))
    if (d/'quality.json').is_file():
        for file,sha in read(d/'quality.json').items():assert digest(d/file)==sha
    assert all(abs(arr-delay-(k*1000/30 if not meta['live'] else (meta['capture']['raw'][k]['dequeue_ns']-meta['capture']['raw'][0]['dequeue_ns'])/1e6))<1e-5
        for arr,k,delay in zip(t['arrival_ms'],t['selected'],t['delay_ms'],strict=True))
    baseline=np.array([t[k] for k in ('d50_vmaf','d50_neg','d50_ssim')]).T
    out=measure(d/'stream.obu',src,meta,t,baseline,tasks=tasks)
    if (d/'score.json').exists():
        prev=read(d/'score.json')
        assert prev['stream_sha256']==out['obu_sha256']
        out['source_sha256']=prev['src_sha256']
    out['source_receipts']={k:digest(d/k)for k in ('encode.json','stream.csv','scores.json')}
    return out
def output(results,path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x')as f:json.dump(results,f,separators=(',',':'));f.write('\n')
    for scope in ('full','holdout'):
        if scope in results:print(results['arch'],results['scene'],scope,results[scope]['delta_vs_original'],
                                    'p95',round(results[scope]['filter']['receiver_p95_ms'],4),flush=True)
if __name__=='__main__':
    assert __debug__
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('trial',type=Path)
    a.add_argument('--output',type=Path,required=True)
    a.add_argument('--tasks',action='store_true',help='matched task windows and pooled counts')
    x=a.parse_args()
    assert not x.output.exists()
    output(trial(x.trial,x.tasks),x.output)
