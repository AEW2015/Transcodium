"""Open-loop native luma error for one frame-wide vector versus per-block decisions."""
import os
# Restrict the process and its decoder child to a single CPU. The process
# only retains one pair of pictures and a 9 x 1620 cost surface.
os.nice(max(0,19-os.nice(0)))
if hasattr(os,'sched_setaffinity'):
    os.sched_setaffinity(0,{max(os.sched_getaffinity(0))})
for key in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS'):
    os.environ[key]='1'
from pathlib import Path
import hashlib, csv, ctypes as ct, json, subprocess, resource, sys, time
import numpy as np

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
FF=Path(sys.executable).with_name('ffmpeg')
W,H,RW,RH=854,480,896,512
OFF=[(0,0),(-16,0),(16,0),(0,-16),(0,16),(-16,-16),(16,-16),(-16,16),(16,16)]
GRID=OFF+[(x,y) for y in range(-32,33,16) for x in range(-32,33,16) if (x,y) not in OFF]
GRID+=[(x,y) for y in range(-8,9,2) for x in range(-8,9,2) if x or y]
assert len(GRID)==105
XY=np.array(GRID,np.int32)
K=ct.CDLL(str(HERE/'build/cost.so')).costs
K.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_void_p,ct.c_void_p]
K.restype=None
PATCH=np.tile(np.minimum(16,W-np.arange(0,W,16))*16,30)
INDEX=np.arange(PATCH.size)
SAMPLE=(np.arange(2,30,5)[:,None]*54+np.arange(2,54,6)[None,:]).flatten()
assert len(SAMPLE)==54 and PATCH.sum()==W*H
def sha(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()

def costs(raw,prev):
    assert len(raw)==W*H*3//2 and len(prev)==RW*RH*3//2
    surface=np.empty((9,1620),np.uint32); totals=np.empty(len(GRID),np.uint32)
    K(raw,prev,XY.ctypes.data,len(GRID),surface.ctypes.data,totals.ctypes.data)
    assert np.array_equal(surface.sum(1),totals[:9])
    return surface.astype(np.int32),totals

def verify(raw,prev):
    # Scalar candidate loop, vectorized native pixel plane, independent
    # border handling for the partial 6-column rightmost patches.
    y=np.frombuffer(raw,np.uint8,W*H).reshape(H,W).astype(np.int16)
    old=np.frombuffer(prev,np.uint8,RW*RH).reshape(RH,RW)[:H,:W]
    x0=np.arange(0,W,16); y0=np.arange(0,H,16)
    surface,totals=costs(raw,prev)
    for j,(dx,dy) in enumerate(GRID):
        err=np.abs(y-np.roll(old,(-dy,-dx),axis=(0,1)))
        s=np.add.reduceat(np.add.reduceat(err,y0,axis=0),x0,axis=1)
        if j==0: center=s
        valid=((y0+dy>=0)&(y0+dy+16<=H))[:,None] & ((x0+dx>=0)&(np.minimum(x0+16,W)+dx<=W))[None,:]
        target=np.where(valid,s,center)
        assert int(target.sum())==int(totals[j]),(j,dx,dy)
        if j<9:assert np.array_equal(target.ravel(),surface[j])

def measure(raw,prev,prior,prior_fine):
    c,t=costs(raw,prev)
    g=int(t[:9].argmin())
    g25=int(t[:25].argmin())
    fine=25+int(t[25:].argmin())
    fine=0 if t[0]<=t[fine] else fine
    sparse=int(c[:,SAMPLE].sum(1).argmin())
    local=c.argmin(0); optimum=c[local,INDEX]
    gate=np.where(c[0]-optimum>=2*PATCH,local,0)
    gated=c[gate,INDEX]
    # Differential choice exposes how many extra vectors are needed to
    # repair a measured global predictor when the controller has the frame.
    corr=c[g]-optimum>=2*PATCH
    refined=np.where(corr,optimum,c[g])
    row=dict(center=int(t[0]),global9=int(t[g]),previous9=int(t[prior]),sample54=int(t[sparse]),
             global25=int(t[g25]),fine81=int(t[fine]),previous81=int(t[prior_fine]),
             local9=int(optimum.sum()),local9_gain2=int(gated.sum()),global_plus_local=int(refined.sum()),
             nonzero_local=int(np.count_nonzero(local)),nonzero_gain2=int(np.count_nonzero(gate)),
             corrections=int(np.count_nonzero(corr)),global_active=int(g!=0),
             global_repeated=int(g==prior and g!=0),global_prior_worse=int(t[prior]>t[0]),
             fine_active=int(fine!=0),fine_repeated=int(fine==prior_fine and fine!=0),
             fine_prior_worse=int(t[prior_fine]>t[0]),sample_worse=int(t[sparse]>t[0]),
             global_dx=GRID[g][0],global_dy=GRID[g][1],fine_dx=GRID[fine][0],fine_dy=GRID[fine][1])
    assert row['local9']<=row['local9_gain2']<=row['center']
    assert row['local9']<=row['global_plus_local']<=row['global9']<=row['center']
    return row,g,fine

METRICS='center global9 previous9 sample54 global25 fine81 previous81 local9 local9_gain2 global_plus_local'.split()
COUNTS='nonzero_local nonzero_gain2 corrections global_active global_repeated global_prior_worse fine_active fine_repeated fine_prior_worse sample_worse'.split()
def aggregate(rows):
    sums={k:sum(r[k] for r in rows) for k in METRICS+COUNTS}
    n=len(rows)
    return dict(inter=n,visible_blocks=n*1620,**sums,
        **{k+'_pct':round(100*(sums['center']-sums[k])/sums['center'],6) for k in METRICS[1:]},
        center_mae=round(sums['center']/(n*W*H),6),
        local_mae=round(sums['local9']/(n*W*H),6),
        global_mae=round(sums['global9']/(n*W*H),6))

def save(name,rows):
    with (HERE/name).open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)

def clip(group,scene,proof):
    arch=group[5]
    path=f'{arch}-480p30/{scene}'
    check=proof['reports'][path]
    folder=ROOT/'evidence'/group/path
    meta=json.loads((folder/'encode.json').read_text())
    n=meta['timeline']; native=ROOT/'work'/f'{scene}-480p30-{n}.i420'
    obu=folder/'stream.obu'
    trace=folder/'stream.csv'
    assert meta['width']==W and meta['height']==H and meta['fps']==30
    assert meta['source_frames']==list(range(n)) and check['pictures']==n
    assert sha(obu)==check['obu_sha256']==meta['obu_sha256']
    assert sha(trace)==check['trace_sha256']==meta['trace_sha256']
    with trace.open() as f: keys=[int(x['key']) for x in csv.DictReader(f)]
    assert len(keys)==n and keys[0] and sum(keys)==check['keys'] and keys==[int(i%30==0) for i in range(n)]
    src_hash=hashlib.sha256(); decoded_hash=hashlib.sha256()
    cmd=[FF,'-nostdin','-v','error','-xerror','-threads','1','-filter_threads','1',
         '-c:v','libdav1d','-f','obu','-i',obu,'-fps_mode','passthrough','-pix_fmt','yuv420p','-threads','1','-f','rawvideo','-']
    rows=[]
    with native.open('rb') as src,subprocess.Popen(cmd,stdout=subprocess.PIPE) as dec:
        try:
            for i,key in enumerate(keys):
                raw=src.read(W*H*3//2); src_hash.update(raw)
                pixels=dec.stdout.read(RW*RH*3//2); decoded_hash.update(pixels)
                assert len(pixels)==RW*RH*3//2 and len(raw)==W*H*3//2
                if key: prior=prior_fine=0
                else:
                    if scene=='01' and i==1: verify(raw,previous)
                    result,prior,prior_fine=measure(raw,previous,prior,prior_fine)
                    rows.append(dict(group=group,scene=scene,frame=i,**result))
                previous=pixels
            assert not src.read(1) and not dec.stdout.read(1) and dec.wait()==0
        except Exception:
            dec.kill()
            raise
    assert src_hash.hexdigest()==meta['native_sha256']
    assert decoded_hash.hexdigest()==check['decoded_sha256']
    return rows,dict(group=group,scene=scene,name=meta['name'],start=meta['start'],frames=n,keys=sum(keys),
        native_sha256=src_hash.hexdigest(),obu_sha256=meta['obu_sha256'],decoded_sha256=decoded_hash.hexdigest(),
        **aggregate(rows))

def main():
    started=time.monotonic()
    subprocess.run(['sha256sum','--check','--quiet','build/sources.sha256'],cwd=HERE,check=True)
    receipts={}
    for group,proof_name in (('boardD-extended','paired-D-last.json'),('boardC-full','last.json')):
        evidence=ROOT/'C/results'/proof_name
        proof=json.loads(evidence.read_text())
        assert sha(FF)==proof['ffmpeg_sha256']
        scenes=[]; frames=[]
        for j in range(1,17):
            scene=f'{j:02d}'
            rows,stats=clip(group,scene,proof['groups'][group])
            scenes.append(stats); frames.extend(rows)
            print(group,scene,len(rows),stats['global9_pct'],stats['local9_pct'],round(time.monotonic()-started,2),flush=True)
        save(f'{group}-frames.csv',frames); save(f'{group}-clips.csv',scenes)
        totals=aggregate(frames)
        summary=[dict(mode=k,sad=totals[k],mae=round(totals[k]/(len(frames)*W*H),6),
                     reduction_pct=totals.get(k+'_pct',0),relative_to_local_pct=round(
                         100*(totals['center']-totals[k])/(totals['center']-totals['local9']),6),
                     clips_improved=sum(s[k]<s['center'] for s in scenes),
                     clips_worse=sum(s[k]>s['center'] for s in scenes),
                     frames_worse=sum(s[k]>s['center'] for s in frames))
                 for k in METRICS]
        save(f'{group}-summary.csv',summary)
        receipts[group]=dict(clips=len(scenes),pictures=sum(s['frames'] for s in scenes),
            keys=sum(s['keys'] for s in scenes),reference_receipt_sha256=sha(evidence),
            csv={k:sha(HERE/f'{group}-{k}.csv') for k in ['clips','frames','summary']},**totals)
        print(totals,flush=True)
    cpu=[resource.getrusage(i) for i in [resource.RUSAGE_SELF,resource.RUSAGE_CHILDREN]]
    (HERE/'results.json').write_text(json.dumps(dict(scope='native 854x480 open-loop luma SAD on C/D archived previous reconstructions',
       groups=receipts,samples=GRID,ffmpeg_sha256=sha(FF),source_sha256=sha(HERE/'cost.cpp'),
       library_sha256=sha(HERE/'build/cost.so'),analysis_sha256=sha(Path(__file__)),
       wall_s=round(time.monotonic()-started,3),cpu_s=round(sum(x.ru_utime+x.ru_stime for x in cpu),3),
       peak_rss_conservative_kib=sum(x.ru_maxrss for x in cpu),affinity=sorted(os.sched_getaffinity(0)),nice=os.nice(0)),indent=2)+'\n')
if __name__=='__main__': main()
