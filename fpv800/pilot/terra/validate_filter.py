"""ABI, integer parity, independent gain map oracle and measured native prep timing."""
import ctypes as ct,hashlib,sys,json,time,os,subprocess
from pathlib import Path
import numpy as np
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1];sys.path.insert(0,str(ROOT))
from duel.sol.policy import _strength
FF=Path(sys.executable).with_name('ffmpeg')
FR=854*480*3//2
Y=854*480
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def load(p):
    f=ct.CDLL(str(p)).adjust
    f.argtypes=[ct.c_void_p]*2+[ct.c_int,ct.c_int,ct.c_void_p,ct.c_int]
    f.restype=None
    return f
control=ROOT/'again/sol/vector/filter-avx2.so'
paths={'j':HERE/'filter.so','oracle':HERE/'oracle.so','e':control}
methods={k:load(p)for k,p in paths.items()}
class Prep:
    def __init__(self,name):
        self.state=np.zeros((60,107),dtype=np.uint8)
        self.out=np.empty(FR,np.uint8)
        self.first=True
        self.dst,self.buf=self.out.ctypes.data,self.state.ctypes.data
        self.func=methods[name]
        self.code=ord('e' if name=='e'else 'j')
    def apply(self,raw,force=0):
        p=np.frombuffer(raw,dtype=np.uint8).ctypes.data
        self.func(p,self.dst,self.code,force or _strength(p),self.buf,int(self.first))
        self.first=False
        return memoryview(self.out)
def oracle(raw,previous,gain,first):
    src=np.frombuffer(raw,dtype=np.uint8)[:Y].reshape(480,854).astype(np.int32)
    y,x=np.ogrid[4:480:8,4:854:8]
    x=np.minimum(x,850)
    a,b,c,d,e,f,g,h,i=[src[y+r,x+k]for r in (-3,0,3)for k in (-3,0,3)]
    grid=(4*e+b+d+f+h+4)//8
    contrast=np.maximum(abs(f-d),abs(h-b))
    amount=gain+np.clip(np.trunc((contrast-17)/4).astype(np.int32),-4,4)
    dx=np.stack([b+e-a-d,c+f-b-e,e+h-d-g,f+i-e-h])
    dy=np.stack([d+e-a-b,e+f-b-c,g+h-d-e,h+i-e-f])
    det=np.maximum(abs(dx[0]*dy[3]-dx[3]*dy[0]),abs(dx[1]*dy[2]-dx[2]*dy[1]))
    total=(abs(dx)+abs(dy)).sum(axis=0)
    coherent=abs(dx.sum(axis=0))+abs(dy.sum(axis=0))
    mask=(4*coherent>=3*total)&(contrast>=18)
    jump=np.zeros_like(grid)
    if not first:
        prev=previous.astype(np.int32)
        for r in range(0,60,4):
            for k in range(0,107,8):
                p=min(k,99)
                region=grid[r:r+4,p:p+8]
                cost=min(abs(region-prev[j:j+4,t:t+8]).sum()
                    for j in range(max(0,r-2),min(56,r+2)+1)
                    for t in range(max(0,p-2),min(99,p+2)+1))
                jump[r:r+4,k:k+8]=(cost+16)//32
    loss=np.clip((jump-8)//3,0,10)
    gainmap=np.where(det>10*(total+32),np.minimum(21,amount+2),
                     np.maximum(0,amount-np.where(mask,loss//4,loss+loss//2)))
    gainplane=gainmap.repeat(8,0).repeat(8,1)[:,:854]
    box=np.pad(src,3,mode='reflect')
    mean=(sum(box[j:j+480,k:k+854]for j in range(7)for k in range(7))+24)//49
    lift=np.clip(((src-mean)*gainplane+8)//16,-2*gainplane,2*gainplane)
    return np.clip(src+lift,16,235).astype(np.uint8).tobytes()+raw[Y:],grid.astype(np.uint8)
def parity():
    rng=np.random.default_rng(784)
    a,b=Prep('j'),Prep('oracle')
    state=rng.integers(0,256,size=a.state.shape,dtype=np.uint8)
    a.state[:]=state;b.state[:]=255-state
    y,x=np.indices((480,854))
    trials=[np.full(FR,k,np.uint8).tobytes()for k in (0,16,128,235,255)]
    trials+=[np.where((x>=x0)&(y>8),220,36).astype(np.uint8).tobytes()+bytes([128])*(FR-Y) for x0 in (400,416,424)]
    trials+=[rng.integers(0,256,size=FR,dtype=np.uint8).tobytes()for i in range(10)]
    for i,raw in enumerate(trials):
        base=12+i%5
        prev=a.state.copy();first=a.first
        assert a.apply(raw,base)==b.apply(raw,base)
        assert np.array_equal(a.state,b.state)
        ref,probes=oracle(raw,prev,base,first)
        assert a.out.tobytes()==ref and np.array_equal(probes,a.state)
    return len(trials)
def native(scene,n):
    src=Path.home()/'Videos/certuspro-suite/unique/raw'/(scene+'.i420')
    cmd=[str(FF),'-hide_banner','-nostdin','-v','error','-threads','1','-filter_threads','1','-f','rawvideo',
        '-pixel_format','yuv420p','-video_size','1920x1080','-framerate','30','-i',str(src),'-vf',
        'scale=854:480:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-']
    with subprocess.Popen(cmd,stdout=subprocess.PIPE)as p:
        for _ in range(n):
            raw=p.stdout.read(FR);assert len(raw)==FR
            yield raw
        assert not p.stdout.read(1) and p.wait()==0
def timed(scene,n):
    times={k:[]for k in ('e','j')}
    filters={k:Prep(k)for k in ('e','j','oracle')}
    hashes={k:hashlib.sha256()for k in ('raw','e','j')}
    for j,raw in enumerate(native(scene,n)):
        for k in ('e','j')[::1 if j%2 else -1]:
            f=filters[k]
            begin=time.perf_counter_ns()
            rec=f.apply(raw)
            elapsed=time.perf_counter_ns()-begin
            times[k].append(elapsed)
            assert memoryview(raw)[Y:]==rec[Y:]
            hashes[k].update(rec)
        assert filters['oracle'].apply(raw)==memoryview(filters['j'].out)
        assert all(np.array_equal(f.state,filters['j'].state)for f in filters.values())
        hashes['raw'].update(raw)
    return dict(scene=scene,n=n,hashes={k:h.hexdigest()for k,h in hashes.items()},ns=times,
         elapsed_ms={k:dict(median=np.median(v)/1e6,p95=np.percentile(v,95)/1e6)for k,v in times.items()})
if __name__=='__main__':
    assert __debug__
    v=dict(files={k:sha(p)for k,p in paths.items()},oracle=parity(),trials=[timed(scene,90)for scene in ('01','02','03')])
    print(v['oracle'],[(s['scene'],s['elapsed_ms'])for s in v['trials']])
    (HERE/'results'/'filters.json').write_text(json.dumps(v,indent=2)+'\n')
