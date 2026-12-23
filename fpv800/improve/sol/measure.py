"""Bounded training-prefix trials of full F + priced search. Never saves media."""
import argparse, csv, hashlib, json, os, struct, statistics as st, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
for name in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','OMP_THREAD_LIMIT'):
    os.environ[name]='1'
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from duel.sol.policy import _strength
import ctypes as ct
import numpy as np
from stress import Record
FILTER=ROOT/'again/sol/vector/filter-avx2.so'
_adjust=ct.CDLL(str(FILTER)).adjust
_adjust.argtypes=[ct.c_void_p,ct.c_void_p,ct.c_int,ct.c_int,ct.c_void_p,ct.c_int]
_adjust.restype=None
class Conditioner:
    def __init__(self):
        self.dst=np.empty(854*480*3//2,dtype=np.uint8)
        self.samples=np.zeros((60,107),dtype=np.uint8)
        self.first=True
    def apply(self,src):
        p=np.frombuffer(src,dtype=np.uint8).ctypes.data
        _adjust(p,self.dst.ctypes.data,ord('e'),_strength(p),self.samples.ctypes.data,int(self.first))
        self.first=False
        return memoryview(self.dst)
from B.encode import packet
from F.bench.key_policy import KeyPolicy
from F.verify.check_last import validate, CODECS
FF=Path(sys.executable).with_name('ffmpeg')
BASE=[str(FF),'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
RAW=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
w,h=854,480
size=w*h*3//2

classes=('zero','nearest','new_axis','new_both','new_large')
fields=['frame','searches','columns','depth','pressure']+[field for c in classes for field in (c,c+'_bits')]
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
fields+=['funds','omitted','left32','right32','minus48','plus48','minus64','plus64','offset4','replayed']
def trial(q):
    scene,m,c,n=q
    a,g=15,1
    assert m in (9,11,15)
    trace=fields.copy()
    decoder=validate
    if m==15:
        from strips import validate as decoder
        trace+=['left4','right4','left8','right8','diff36','diff40']
    build=f'F{m}'
    core=HERE/'build'/build/'obj/Vcore'
    command=[core,str(c),str(a),str(m)]
    if not 1<=n<=270 or not 1<=int(scene)<=16:raise ValueError('training prefixes only')
    if not 0<=c<=15:raise ValueError('outside control range')
    d=HERE/'results'/f'{build}-c{c}-{n:02}'/scene
    d.mkdir(parents=True,exist_ok=True)
    if (d/'encode.json').exists():
        old=json.loads((d/'encode.json').read_text())
        assert old['core']==sha(core) and old['csv']==sha(d/'frames.csv')
        return old
    center,outer,pad,omit=12288,4894,1024,True
    ref=Path.home()/'Videos/certuspro-suite/unique/raw'/f'{scene}.i420'
    raw=subprocess.check_output([*BASE,*RAW,ref,'-vf',f'scale={w}:{h}:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-'])
    assert len(raw)==n*size
    native=hashlib.sha256(raw).hexdigest()
    opt=Conditioner()
    cadence=KeyPolicy(period=90,auto_cut=True)
    t=time.monotonic()
    rows=[]
    conditioned=hashlib.sha256()
    checks=[]
    with tempfile.TemporaryDirectory(dir=HERE/'build') as tmp:
        td=Path(tmp)
        stream=td/'out.obu'
        with stream.open('wb') as bit,(td/'mv.csv').open('w') as diag,subprocess.Popen(command,env={**os.environ,'RECORDS':str(td/'last')},stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=diag) as proc:
            for i in range(n):
                src=raw[i*size:(i+1)*size]
                key=cadence.select((w,h),src)
                pic=opt.apply(src)
                conditioned.update(pic)
                proc.stdin.write(bytes([key,g]))
                proc.stdin.write(pic)
                proc.stdin.flush()
                header=proc.stdout.read(40)
                if len(header)!=40:
                    raise RuntimeError((proc.wait(),(td/'mv.csv').read_text()[-500:]))
                length,cycles,first,k,rb,wb=struct.unpack_from('<6I',header)
                check=header[24:][::-1].hex()
                checks.append(check)
                assert k==key and wb==487424 and rb==(0 if k else wb)
                tile=proc.stdout.read(length)
                assert len(tile)==length
                payload=packet(tile,w,h,160,key)
                bit.write(payload)
                cadence.accept((w,h),key)
                rows.append(dict(frame=i,key=k,gain=g,cost=c,bytes=len(payload),cycles=cycles,first=first,last_check128=check))
            proc.stdin.close()
            if proc.wait()!=0: raise RuntimeError((proc.returncode,(td/'mv.csv').read_text()[-500:]))
        runtime=time.monotonic()-t
        mv=list(csv.DictReader((td/'mv.csv').read_text().splitlines(),fieldnames=trace))
        for r,v in zip(rows,mv,strict=True):
            assert r['frame']==int(v.pop('frame'))
            assert int(v['funds'])==center*640+outer*980+pad*172
            assert int(v['omitted'])==172*int(omit)
            r.update({k:(float(val) if k.endswith('_bits') else int(val)) for k,val in v.items()})
            assert r['searches']==sum(r[k] for k in classes)==(0 if r['key'] else 1792)
            assert r['columns']==16*m*r['searches'] and r['replayed']==r['searches']
        assert (td/'last').stat().st_size==487424*n
        meta=decoder(stream,w,h,checks,ff=FF,reference=[Record(td/'last',i) for i in range(n)])
        if n>=30:
            rec=ROOT/'evidence'/'boardF-mv9'/'F-480p30'/scene/'encode.json'
            if rec.exists():assert json.loads(rec.read_text())['native_sha256']==hashlib.sha256(raw[:30*size]).hexdigest()
        cmd=[*BASE,'-r','30','-c:v','libdav1d','-f','obu','-i',stream,'-threads','1',*RAW,ref,
            '-filter_complex_threads','1','-filter_complex',
            rf"[0:v]crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1[d];[d][1:v]libvmaf=model='version=vmaf_v0.6.1\:name=vmaf|version=vmaf_v0.6.1neg\:name=neg':n_threads=1:log_fmt=json:log_path=vmaf.json:shortest=1:repeatlast=0:feature=name=float_ssim",
            '-frames:v',str(n),'-threads','1','-f','null','-']
        subprocess.run(cmd,cwd=td,check=True)
        metrics=json.loads((td/'vmaf.json').read_text())['frames']
        for i,(r,metric) in enumerate(zip(rows,metrics,strict=True)):
            assert metric['frameNum']==i
            r.update({k:metric['metrics'][k] for k in ['vmaf','neg','float_ssim']})
    sizes=[r['bytes'] for r in rows]
    windows=[sum(sizes[i:i+30]) for i in range(n-29)]
    for i,r in enumerate(rows):r['rolling_30']=windows[i-29] if i>=29 else ''
    with (d/'frames.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    stats={k:round(st.mean(r[k] for r in rows),6) for k in ['vmaf','neg','float_ssim','cycles']}
    stats.update(kbps=round(.24*sum(sizes)/n,3),max_bytes=max(sizes),oversize=sum(x>3333 for x in sizes),
        max_window=max(windows,default=None),excess_windows=sum(z>100000 for z in windows),
        depth=max(r['depth'] for r in rows))
    stats.update({k:round(sum(r[k] for r in rows),6) for k in trace[1:] if k!='depth'})
    meta.update(mode=m,scene=scene,source=str(ref),gain=g,cost=c,aq=a,native_sha256=native,conditioned_sha256=conditioned.hexdigest(),
                key_frames=[r['frame'] for r in rows if r['key']],core=sha(core),filter=sha(FILTER),detail=sha(ROOT/'duel/sol/detail.so'),wall_s=runtime,
                csv=sha(d/'frames.csv'),decoders=CODECS,stats=stats)
    (d/'encode.json').write_text(json.dumps(meta,indent=2))
    print(scene,m,c,stats['vmaf'],stats['neg'],stats['float_ssim'],stats['kbps'],stats['max_window'],f'{runtime:.1f}s',flush=True)
    return meta
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('variants',nargs='+',help='candidates:cost pairs')
    a.add_argument('--frames',type=int,default=90)
    a.add_argument('--clips',default='01,02')
    a.add_argument('--jobs',type=int,choices=range(1,4),default=3)
    o=a.parse_args()
    def settings(v):
        return tuple(map(int,v.split(':')))
    args=[(scene,*settings(v),o.frames) for v in o.variants for scene in o.clips.split(',')]
    assert len(set(args))==len(args)
    with ThreadPoolExecutor(max_workers=o.jobs) as p:
        reports=list(p.map(trial,args))
    for v in o.variants:
        rows=[m['stats'] for m in reports if (m['mode'],m['cost'])==settings(v)]
        print(v,*[round(st.mean(x[k] for x in rows),6) for k in ('vmaf','neg','float_ssim','kbps')],flush=True)
