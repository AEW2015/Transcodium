"""Generate separate native I420 inputs on the host. Encode them with the two RTL simulators."""
import subprocess, sys, os, hashlib, json, csv, time, argparse, uuid
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
import numpy as np
from statistics import mean
ROOT=Path(__file__).resolve().parent
U=Path.home()/'Videos/certuspro-suite/unique'
FF=Path(sys.executable).with_name('ffmpeg')
SIZE=3110400
GEOM={360:640,480:854,540:960,720:1280,1080:1920}
E=ROOT/'evidence'
NATIVE=ROOT/'work'
SCENES={r['id']:r['video'] for r in csv.DictReader((U/'suite.csv').open())}
SCENES['cam']='CrossLinkU camera'
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def source(idx):
    return (U/'raw'/f'{idx}.i420',0) if idx!='cam' else (E/'control/cam/input.i420',40)
def ids(rate,n): return [j*30//rate for j in range(rate*n//30)]
def path(idx,h,rate,n):return NATIVE/f'{idx}-{h}p{rate}-{n}.i420'
def prepare(idx,h,rate,n):
    p=path(idx,h,rate,n)
    w=GEOM[h]
    src,skip=source(idx)
    chosen=ids(rate,n)
    if idx=='cam':
        a=json.loads((E/'control/cam/trace.json').read_text())[skip:skip+n]
        assert len(a)==n and a[-1]['input']['frame_id']-a[0]['input']['frame_id']==n-1
    p.parent.mkdir(exist_ok=True)
    if not p.exists():
        tmp=p.with_suffix(f'.tmp.{uuid.uuid4().hex}')
        if rate!=30:
            base=path(idx,h,30,n)
            step=w*h*3//2
            with base.open('rb') as r,tmp.open('wb') as f:
                for i in chosen:
                    r.seek(i*step); f.write(r.read(step))
        else:
            with src.open('rb') as r, tmp.open('wb') as f:
                r.seek(skip*SIZE)
                if h==1080:
                    for _ in range(n):f.write(r.read(SIZE))
                else:
                    subprocess.run([FF,'-nostdin','-v','error','-threads','1','-filter_threads','1','-f','rawvideo',
                        '-video_size','1920x1080','-pix_fmt','yuv420p','-framerate','30','-i','pipe:0','-vf',
                        f'scale={w}:{h}:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-'],
                        stdin=r,stdout=f,check=True)
        assert tmp.stat().st_size==len(chosen)*w*h*3//2
        tmp.replace(p)
    assert p.stat().st_size==len(chosen)*w*h*3//2
    return p
def one(arch,idx,h,rate,n,extra,group):
    src=prepare(idx,h,rate,n)
    if arch=='prep': return str(src)
    out=E/group/f'{arch}-{h}p{rate}'/idx
    out.mkdir(parents=True,exist_ok=True)
    if (out/'encode.json').exists():return 'skip '+str(out)
    spec=ROOT/arch/'encode.py'
    cmd=[sys.executable,'-B',str(spec),str(src),str(GEOM[h]),str(h),str(rate),str(out/'stream')]+extra
    binary=ROOT/arch/'build/obj_dir'/('Vfpv_a' if arch=='A' else 'Vfpv_last')
    d=dict(scene=idx,name=SCENES[idx],source=str(source(idx)[0]),start=source(idx)[1],timeline=n,arch=arch,
        height=h,width=GEOM[h],fps=rate,source_frames=ids(rate,n),native_sha256=sha(src),adapter=sha(spec),simulator=sha(binary),cmd=cmd)
    t=time.perf_counter()
    with (out/'encode.log').open('w') as f: subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,check=True)
    d['wall_s']=time.perf_counter()-t
    rows=list(csv.DictReader((out/'stream.csv').open()))
    sizes=[int(r['bytes']) for r in rows]
    assert len(rows)==len(d['source_frames']) and sum(sizes)==(out/'stream.obu').stat().st_size
    d.update(kbps=.24*sum(sizes)/n,obu_sha256=sha(out/'stream.obu'),trace_sha256=sha(out/'stream.csv'))
    (out/'encode.json').write_text(json.dumps(d,indent=2))
    return f"{arch} {idx} {h}p{rate} {d['kbps']:.2f} kb/s {d['wall_s']:.1f}s"
def run(jobs,fn,workers):
    failures=[]
    with ThreadPoolExecutor(workers) as ex:
        queue={ex.submit(fn,*task):task for task in jobs}
        for f in as_completed(queue):
            try:print(f.result(),flush=True)
            except Exception as e:
                import traceback
                traceback.print_exc()
                failures.append(queue[f])
    if failures:raise RuntimeError(failures)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('arch',choices=('A','B','prep'))
    parser.add_argument('--rates',type=int,nargs='+',default=[30])
    parser.add_argument('--heights',type=int,nargs='+',default=list(GEOM))
    parser.add_argument('--scenes',nargs='+',default=list(SCENES))
    parser.add_argument('--frames',type=int,default=30)
    parser.add_argument('-j',type=int,default=4)
    parser.add_argument('--group',default='sim')
    a,extra=parser.parse_known_args()
    run([(a.arch,i,h,r,a.frames,extra,a.group) for r in a.rates for i in a.scenes for h in a.heights],one,a.j)
