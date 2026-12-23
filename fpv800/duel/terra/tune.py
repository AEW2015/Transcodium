"""Short causal Verilator screen. All transient files stay under duel/terra."""
import argparse,bisect,csv,json,os,sys,hashlib,tempfile,subprocess,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
os.environ.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',OMP_THREAD_LIMIT='1')
import numpy as np
from experiments import Trial
from H import lpc7h
from H.bench.key_policy import KeyPolicy
from H.verify.check_last import validate
from D.fast.pack import Tiler
BIN=ROOT/'E/ddr/matched/build/shared-H/obj/Vprobe'
FF=Path(sys.executable).with_name('ffmpeg')
ORIG=Path.home()/'Videos/certuspro-suite/unique/raw'
SIZE=1920*1080*3//2
FFCMD=[FF,'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
def sha(x):return hashlib.sha256(x.read_bytes()).hexdigest()
def score(p,w,h,orig,start,n,indices):
    raw=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
    with orig.open('rb') as f:
        f.seek(start*SIZE)
        with (p/'ref.tmp').open('wb') as ref:
            for _ in range(n):
                assert ref.write(f.read(SIZE))==SIZE
    cmd=[*FFCMD,*raw,'pipe:0','-threads','1',*raw,'ref.tmp',
        '-filter_complex_threads','1','-filter_complex',
        '[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path=m.json:shortest=1:repeatlast=0:feature=name=float_ssim',
        '-threads','1','-f','null','-']
    dec=[*FFCMD,'-c:v','libdav1d','-f','obu','-i','stream.obu','-vf',f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1',
        '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    with subprocess.Popen(cmd,cwd=p,stdin=subprocess.PIPE) as meter,subprocess.Popen(dec,cwd=p,stdout=subprocess.PIPE) as proc:
        k=0
        for j in range(-1,n):
            yuv=bytes([16])*2073600+bytes([128])*1036800 if j<0 else proc.stdout.read(SIZE)
            assert len(yuv)==SIZE
            while k<n and indices[k]==j:
                meter.stdin.write(yuv)
                k+=1
        assert k==n
        meter.stdin.close()
        assert not proc.stdout.read(1)
        assert proc.wait(timeout=15)==0 and meter.wait(timeout=15)==0
    (p/'ref.tmp').unlink()
    scores=json.loads((p/'m.json').read_text())['frames']
    assert len(scores)==n
    return [[s['metrics'][key] if ind>=0 else 0 for s,ind in zip(scores,indices)] for key in ('vmaf','float_ssim')]

def run(job):
    mode,idx,start,n,w,h=job
    assert 0<=start<start+n<=90
    tic=time.monotonic()
    p=HERE/'runs'/f'{mode}-{h}-{idx}-{start:02d}-{n:02d}'
    p.mkdir(exist_ok=True,parents=True)
    if (p/'results.json').exists():
        print(p.name,'cached',flush=True)
        return
    pre=Trial(w,h,mode)
    key=KeyPolicy(period=90)
    tiler=Tiler(w,h)
    rows=[];ref=[];checks=[];ids=[]
    src=ROOT/f'work/{idx}-{h}p30-{1350 if idx=="01" else 900}.i420'
    with src.open("rb") as native,(ROOT/f"work/{idx}-{h}p30-30.i420").open("rb") as refsrc:
        assert native.read(w*h*3//2)==refsrc.read(w*h*3//2)
    raw_hash=hashlib.sha256()
    pre_hash=hashlib.sha256()
    with tempfile.TemporaryDirectory(dir=p) as tmp:
        folder=Path(tmp)
        cmd=[BIN]
        with src.open('rb') as src_file:
            src_file.seek(start*w*h*3//2)
            for j in range(n):
                b=src_file.read(w*h*3//2)
                raw_hash.update(b)
                t0=time.perf_counter_ns()
                k=key.select((w,h),b)
                raw,gain=pre.apply(b)
                t1=time.perf_counter_ns()
                tiled=tiler.pack(raw)
                t2=time.perf_counter_ns()
                key.accept((w,h),k)
                fid=lpc7h.frame_id((gain<<48)|(int(idx)<<24)|j,w,h,30,k)
                ids.append(fid)
                ip=folder/f'{j}.tiled'
                ip.write_bytes(tiled)
                pre_hash.update(raw)
                cmd.extend((ip,folder/f'{j}.env',hex(fid),'0'))
                rows.append(dict(frame=j,key=int(k),gain=gain,frame_id=fid,prep_us=(t1-t0)/1e3,pack_us=(t2-t1)/1e3))
        run=subprocess.run(cmd,capture_output=True,text=True,timeout=1600,cwd=folder)
        (p/'simulation.log').write_text(run.stderr+run.stdout)
        if run.returncode:raise RuntimeError(run.stderr[-500:])
        lines=iter(run.stderr.strip().splitlines())
        with (p/'stream.obu').open('wb') as file:
            for j,(r,fid) in enumerate(zip(rows,ids)):
                payload,check=lpc7h.parse_checked((folder/f'{j}.env').read_bytes(),fid)
                file.write(payload)
                checks.append(check)
                ref.append(folder/f'{j}.env.last')
                for tag in ('AXI','PASS'):
                    mark,f,*values=next(lines).split()
                    assert mark==tag and int(f,16)==fid
                    r.update({k:int(v) for k,v in zip(values[::2],values[1::2])})
                z=((w+63)//64)*((h+63)//64)*136
                assert r['verified']==r['written']==z and r['prior']==(0 if r['key'] else z)
                assert r['generation']==j+1
                r.update(bytes=len(payload),last_check128=check,axi_bytes=32*(r['prior']+r['verified']+r['written']))
            assert not list(lines)
        proof=validate(p/'stream.obu',w,h,checks,reference=ref)
    sizes=[r['bytes'] for r in rows]
    assert sum(sizes)==(p/'stream.obu').stat().st_size
    windows=[sum(sizes[k-29:k+1]) for k in range(29,n)]
    e=l=0;arr=[];delay=[]
    for j,r in enumerate(rows):
        t=j*1000/30
        # 250 MHz simulation clock plus conservative 1.4 ms non-DMA host budget.
        service=r['cycles']/250000.+1.4+(r['prep_us']+r['pack_us'])*.001
        e=max(t,e)+service
        l=max(e,l)+r['bytes']*.01
        arr.append(l)
        delay.append(l-t)
        r.update(packet_ready_us=service*1000,delay_ms=l-t,window_bytes=windows[j-29] if j>=29 else None,
                 over_cap=int(30*r['bytes']>100000))
    show=[min(j,bisect.bisect_right(arr,j*1000/30+50)-1) for j in range(n)]
    v,s=score(p,w,h,ORIG/f'{idx}.i420',start,n,show)
    for j,r in enumerate(rows):r.update(displayed=show[j],vmaf=v[j],ssim=s[j])
    with (p/'stream.csv').open('w') as fp:
        writer=csv.DictWriter(fp,fieldnames=rows[0])
        writer.writeheader();writer.writerows(rows)
    res=dict(scene=idx,start=start,frames=n,width=w,height=h,mode=mode,source_sha256=raw_hash.hexdigest(),filtered_sha256=pre_hash.hexdigest(),
             binary_sha256=sha(BIN),script_sha256=sha(Path(__file__)),trial_sha256=sha(HERE/'experiments.py'),trace_sha256=sha(p/'stream.csv'),
             d50_vmaf=np.mean(v),d50_ssim=np.mean(s),late=sum(x>50 for x in delay),delay_p95=np.percentile(delay,95),prep_us=np.mean([r['prep_us'] for r in rows]),
             bps=sum(sizes)*240/n,peak_frame_bytes=max(sizes),over_cap=sum(r['over_cap'] for r in rows),windows=len(windows),max_rolling_bytes=max(windows,default=None),
             failed_windows=sum(z>100000 for z in windows),axi_MBps=sum(r['axi_bytes'] for r in rows)*.00003/n,
             simulation_and_score_s=time.monotonic()-tic,**proof)
    (p/'results.json').write_text(json.dumps(res,indent=2))
    print(p.name,*(round(res[m],5) for m in ('d50_vmaf','d50_ssim','late','bps','prep_us','simulation_and_score_s')),flush=True)
    assert res['over_cap']==0 and res['failed_windows']==0

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('modes',nargs='+')
    ap.add_argument('--scene',nargs='+',default=['01','02'])
    ap.add_argument('--start',type=int,default=0)
    ap.add_argument('-n',type=int,default=30)
    ap.add_argument('-j',type=int,choices=range(1,6),default=4)
    ap.add_argument('--height',type=int,choices=(360,480),default=480)
    a=ap.parse_args()
    with ThreadPoolExecutor(a.j) as t:
        list(t.map(run,[(mode,idx,a.start,a.n,640 if a.height==360 else 854,a.height) for idx in a.scene for mode in a.modes]))
