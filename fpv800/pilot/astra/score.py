"""Paired receiver replay for the 854x480 hardware study. No media written.

Reuses the exact archived identity VMAF/NEG/SSIM only when the identity
copy's measured completion queue selects every original tick identically.
PSNR always uses the original libvmaf feature at 1080p. --verify reruns the
identity metrics even for a matching display, and is slower.
"""
from pathlib import Path
import argparse, collections, csv, json, os, subprocess, sys
for key in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS','OMP_THREAD_LIMIT'):
    os.environ[key]='1'
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BASE=ROOT/'again/terra'
sys.path[:0]=[str(BASE),str(ROOT)]
from again.terra import score as base
from pilot.astra.receiver import DEFAULT,LIB,OLD_LIB,GROUPS
from pilot.astra.optimized import Filter,FAST
from pilot.astra.trace import validate,verify_queues
from metric import Metric,decoder,FIELDS,SIZE,BLANK,BASE as FF,RAW,DIMS
from pilot.astra.settings import PARAMS, TRACK, MOTION
from again.terra.score import digest,read,output,original,summary,ZERO

class Psnr:
    def __init__(self,src):
        self.fd=os.memfd_create('receiver-psnr')
        cmd=[*FF,*RAW,DIMS,'-framerate','30','-i','pipe:0','-threads','1',*RAW,'1920x1080','-framerate','30','-i',src,
             '-filter_complex_threads','1','-filter_complex',
             '[0:v]scale=1920:1080:flags=bicubic,setsar=1[v];'
             "[v][1:v]libvmaf=model='':n_threads=1:log_fmt=json:"
             f'log_path=/proc/self/fd/{self.fd}:shortest=1:repeatlast=0:feature=name=psnr',
             '-threads','1','-f','null','-']
        self.proc=subprocess.Popen(cmd,stdin=subprocess.PIPE,pass_fds=(self.fd,))
    write=Metric.write
    def finish(self,n):
        self.proc.stdin.close()
        assert self.proc.wait()==0
        os.lseek(self.fd,0,0)
        with os.fdopen(self.fd,'rb') as log:rows=json.load(log)['frames']
        assert len(rows)==n
        return np.array([[row['metrics'][k] for k in FIELDS[3:]] for row in rows],dtype=float)

class TrackMeter:
    """No VMAF for a tracker-only branch."""
    def write(self,frame):pass
    def finish(self,n):return np.empty((n,0))

class Service(base.Service):
    def __init__(self,params,src,fast=False):
        self.pool=[Filter(params=params) for _ in range(3)]
        self.params=params
        self.done=[];self.elapsed=[];self.shown=[]
        self.waiting=collections.deque()
        self.current=(-1,None,BLANK)
        self.meter=TrackMeter() if src is None else (Psnr if fast else Metric)(src)
        self.region_counts=[]
        for f in self.pool:f.apply(BLANK)
    def add(self,j,t,frame):
        # An arbitrarily long burst can exhaust the warm pool. Always allocate
        # the same profile in that case, even for a ten-field regional preset.
        if not self.pool:self.pool.append(Filter(params=self.params))
        super().add(j,t,frame)
        n=self.waiting[-1][1].mild_count
        if n is not None:self.region_counts.append(n)

def refresh(stream,src,selected,shown):
    """One changed display tick can affect adjacent VMAF motion features."""
    meter=Metric(src)
    try:
        with decoder(stream) as dec:
            j=-1;frame=BLANK;remaining=iter(selected)
            for sel in shown:
                while sel>j:
                    j=next(remaining)
                    frame=dec.stdout.read(SIZE);assert len(frame)==SIZE
                assert j==sel
                meter.write(frame)
            while dec.stdout.read(SIZE):pass
            assert dec.wait()==0
        q=meter.finish(len(shown))
        q[np.array(shown)<0]=0
        return q
    finally:
        if meter.proc.poll() is None:meter.proc.kill();meter.proc.wait()

def measure(stream,src,meta,t,baseline,params=PARAMS,tasks=False,verify=False,control=False):
    live=meta['live'];timeline=meta['timeline']
    selected=t['selected'];arrival=t['arrival_ms']
    assert selected==meta['source_frames'] and arrival==sorted(arrival)
    if live:
        raw=meta['capture']['raw']
        stamps=[(r['dequeue_ns']-raw[0]['dequeue_ns'])*1e-6 for r in raw]
    else:stamps=[j*1000/30 for j in range(timeline)]
    original_shown=original(src,timeline,live,stamps,arrival,selected,t['d50_source'])
    assert len(baseline)==timeline and len(t['bytes'])==len(selected)
    assert digest(stream)==meta['obu_sha256'] and stream.stat().st_size==sum(t['bytes'])
    ids=[BASE/'post.cpp',LIB,OLD_LIB,FAST,HERE/'fast.cpp',HERE/'optimized.py',HERE/'adaptive.cpp',HERE/'receiver.py',HERE/'trace.py',BASE/'score.py',BASE/'receiver.py',BASE/'metric.py',HERE/'score.py',HERE/'settings.py']
    out=dict(version=3,av1_bps=784000,arch=meta['arch'],scene=meta['scene'],entry=meta['entry'],live=live,
             picture_count=len(selected),timeline=timeline,obu_sha256=meta['obu_sha256'],params=list(params),
             source=str(src),total_av1_bytes=sum(t['bytes']),reference_clock='USB dequeue' if live else '30 Hz')
    windows=set()
    if tasks:
        import vision_tasks
        from pilot.astra import track_branch
        windows={i for j in vision_tasks.start_ticks(meta)for i in range(j,j+11)}
        ids.extend([BASE/'vision_tasks.py',ROOT/'vision/score.py',HERE/'track_branch.py',HERE/'motion.py'])
    out['identities']={str(p.relative_to(ROOT)):digest(p)for p in ids}
    controls={'copy':Service(ZERO,src,not verify),'filter':Service(params,src)}
    if control:
        controls['current']=Service(DEFAULT,src)
        out['current_params']=list(DEFAULT)
    if tasks:
        controls['track']=Service(TRACK,None)
        out['track_params']=list(TRACK)
    jobs=list(controls.values());i=0
    slices={k:{}for k in controls}
    try:
        with decoder(stream)as dec:
            for k,stamp in enumerate(stamps):
                if i<len(selected) and selected[i]==k:
                    frame=dec.stdout.read(SIZE);assert len(frame)==SIZE
                    pos=i%len(jobs)
                    for job in jobs[pos:]+jobs[:pos]:job.add(k,arrival[i],frame)
                    i+=1
                for key,job in controls.items():
                    job.tick(stamp)
                    if k in windows:slices[key][k]=bytes(job.current[2])
            assert i==len(selected) and not dec.stdout.read(1) and dec.wait()==0
        measurements={k:j.finish(timeline)for k,j in controls.items()}
    finally:
        for job in jobs:
            if isinstance(job.meter,TrackMeter):continue
            proc=job.meter.proc
            if proc.poll() is None:proc.kill();proc.wait()
    same=original_shown==controls['copy'].shown
    out['reused_copy_vmaf_neg_ssim']=same and not verify
    if not verify:
        if same:measurements['copy']=np.column_stack([baseline,measurements['copy']])
        else:
            independent=refresh(stream,src,selected,controls['copy'].shown)
            assert np.max(np.abs(independent[:,3:]-measurements['copy']))<1e-5
            measurements['copy']=independent
    if same:assert np.max(np.abs(measurements['copy'][:,:3]-baseline))<1e-5
    for start in ([0,540] if not live and timeline>540 and src.stat().st_size==timeline*3110400 else [0]):
        q={'original':summary(baseline,stamps,selected,original_shown,arrival,None,start)}
        for key,job in controls.items():
            q[key]=summary(measurements[key],stamps,selected,job.shown,job.done,job.elapsed,start)
        for against in ('original','copy','current'):
            if against not in q:continue
            q['delta_vs_'+against]={k:q['filter'][k]-q[against][k] for k in ('late','late_plus5','fresh','d50_vmaf','d50_neg','d50_ssim','ms_p95')}
        out['full' if start==0 else 'holdout']=q
    counts=controls['filter'].region_counts
    if counts:
        assert len(counts)==len(selected)
        out['mild_fraction']=sum(counts)/(len(counts)*GROUPS)
    if tasks:
        out['motion_method']=MOTION
        track_sequence=slices.pop('track')
        vision_tasks.scan(src,meta,slices,out)
        track_branch.scan(src,meta,track_sequence,out)
        out['split_paths']={'tracking':'track','detector':'filter','ocr':'filter','display':'filter'}
    out['elapsed_ns']={k:j.elapsed for k,j in controls.items()}
    out['display_changes']={k:[[i,src]for i,src in enumerate(j.shown) if src!=original_shown[i]] for k,j in controls.items()}
    return out

def trial(d,tasks=False,params=PARAMS,verify=False,control=False):
    if not __debug__:raise RuntimeError('receiver requires Python assertions')
    meta=read(d/'encode.json');t=read(d/'scores.json')
    assert meta['arch']in ('F','H')and(meta['width'],meta['height'],meta['fps'])==(854,480,30)
    assert meta['trace_sha256']==digest(d/'stream.csv') and meta['start']==0
    src=Path(meta['source'])
    if meta['live'] and not src.exists():src=d/'live.i420'
    assert sum(t['bytes'])==(d/'stream.obu').stat().st_size
    with (d/'stream.csv').open()as f:rows=list(csv.DictReader(f))
    assert [int(r['bytes'])for r in rows]==t['bytes']
    assert [int(r['frame'])for r in rows] in (t['selected'],list(range(len(rows))))
    stamps=validate(meta,t,rows)
    if (d/'quality.json').is_file():
        for file,sha in read(d/'quality.json').items():assert digest(d/file)==sha
    assert all(abs(arr-delay-(k*1000/30 if not meta['live'] else (meta['capture']['raw'][k]['dequeue_ns']-meta['capture']['raw'][0]['dequeue_ns'])/1e6))<1e-5
        for arr,k,delay in zip(t['arrival_ms'],t['selected'],t['delay_ms'],strict=True))
    baseline=np.array([t[k] for k in ('d50_vmaf','d50_neg','d50_ssim')]).T
    out=measure(d/'stream.obu',src,meta,t,baseline,params,tasks,verify,control)
    verify_queues(out,t,stamps)
    if (d/'score.json').exists():
        prev=read(d/'score.json')
        assert prev['stream_sha256']==out['obu_sha256']
        out['source_sha256']=prev['src_sha256']
    out['source_receipts']={k:digest(d/k)for k in ('encode.json','stream.csv','scores.json')}
    return out
if __name__=='__main__':
    if not __debug__:raise RuntimeError('receiver requires Python assertions')
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('trial',type=Path)
    ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--tasks',action='store_true')
    ap.add_argument('--verify',action='store_true',help='Remeasure all copy metrics')
    ap.add_argument('--control',action='store_true',help='Add previous display path as current')
    x=ap.parse_args()
    assert not x.output.exists()
    output(trial(x.trial,x.tasks,verify=x.verify,control=x.control),x.output)
