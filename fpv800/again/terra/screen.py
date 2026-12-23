from pathlib import Path
import csv,os,sys,json,time,hashlib,argparse
import numpy as np
from metric import Metric,decoder,FIELDS,SIZE
from receiver import Filter
HERE=Path(__file__).resolve().parent
ORIG=Path.home()/'Videos/certuspro-suite/unique/raw'
BASE=(0,)*8
PRESETS={
    'none':BASE,
    'mild':(3,48,12,2,40,0,0,0),
    'medium':(4,64,14,2,48,0,0,0),
    'strong':(6,96,16,2,64,0,0,0),
    'deep':(6,144,16,2,96,0,0,0),
    'sharp':(4,64,14,2,48,3,8,12),
    'crisp':(6,96,16,2,64,3,8,12),
    'boost':(6,96,16,2,64,5,8,12),
    'blur':(4,64,14,2,48,2,-8,12)}
def trial(clip,n,profile='mixcdef-5-{i}-90-g1-aq15-cdef0'):
    group=profile.format(i=clip)
    ctl=HERE/'results'/group
    stream=HERE/'build/streams'/(group+'.obu')
    rec=json.loads((ctl/'results.json').read_text())
    assert hashlib.sha256(stream.read_bytes()).hexdigest()==rec['obu_sha256']
    assert n<=rec['frames']<=90 and not rec['late']
    data=[]
    with decoder(stream) as dec:
        for i in range(rec['frames']):
            frame=dec.stdout.read(SIZE);assert len(frame)==SIZE
            if i<=n:data.append(frame)
        assert not dec.stdout.read(1) and dec.wait()==0
    with (ctl/'stream.csv').open()as f:base=list(csv.DictReader(f))[:n]
    return data,base
def screen(clip,n,presets,tag,profile='mixcdef-5-{i}-90-g1-aq15-cdef0'):
    samples,base=trial(clip,n,profile)
    src=ORIG/f'{clip}.i420'
    path=HERE/'results'/f'{tag}-{clip}.csv'
    rows=[]
    for label,params in presets.items():
        f=Filter(params=params)
        f.apply(samples[0])
        ms=[];meter=Metric(src)
        for frame in samples:
            t=time.perf_counter_ns();y=f.apply(frame);ms.append((time.perf_counter_ns()-t)/1e6)
            meter.write(y)
        result=meter.finish(len(samples))[:n];ms=ms[:n]
        if label=='none':
            expected=np.array([[float(v[k]) for k in ('vmaf','neg','ssim')]for v in base])
            print('control max error',np.amax(np.abs(result[:,:3]-expected)),flush=True)
            assert np.max(np.abs(result[:,:3]-expected))<1e-5
        row=dict(label=label,scene=clip,n=n,params=' '.join(map(str,params)),**dict(zip(FIELDS,np.mean(result,axis=0))),
                 p50=np.median(ms),p95=np.percentile(ms,95),late=sum(float(q['delay_ms'])+s>50 for q,s in zip(base,ms)))
        print(*[round(float(v),5) if k not in ('label','scene','params')else v for k,v in row.items()],flush=True)
        rows.append(row)
        with path.open('w')as file:
            writer=csv.DictWriter(file,fieldnames=row.keys());writer.writeheader();writer.writerows(rows)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--clips',nargs='+',default=['01','02'])
    p.add_argument('--presets',nargs='+',default=list(PRESETS))
    p.add_argument('--tag',default='trial')
    p.add_argument('-n',type=int,default=30)
    x=p.parse_args()
    for clip in x.clips:screen(clip,x.n,{k:PRESETS[k]for k in x.presets},x.tag)
