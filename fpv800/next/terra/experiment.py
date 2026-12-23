"""Short H LPDDR4 motion experiments. Numbers are simulation, never board data.
Call with the camera notebook Python and -B. Generated imagery is temporary.
"""
import argparse,bisect,csv,ctypes as ct,json,os,sys,hashlib,tempfile,subprocess,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
os.environ.update(OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',OMP_THREAD_LIMIT='1')
import numpy as np
from H import lpc7h
from H.bench.key_policy import KeyPolicy
from H.verify.check_last import validate,check128
from D.fast.pack import Tiler
from review.last import Repack
from duel.sol.policy import Policy
BIN=ROOT/'duel/terra/fast/build/obj/Vfast'
FF=Path(sys.executable).with_name('ffmpeg')
ORIG=Path.home()/'Videos/certuspro-suite/unique/raw'
W,H=854,480
FR=W*H*3//2
SIZE=1920*1080*3//2
FFCMD=[FF,'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
RAW=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
OPTIONS='center nine x11 x15 wide25 half13 half17 half25 step4 step2 age2 age2_grid age2_select golden golden_grid golden_select'.split()
FIELDS='blocks pixels best_sad selected_sad native_sad bits priced tested moved older wide fine last_failed older_failed offered inherited'.split()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def writecsv(path,data):
    with path.open('w') as f:
        wr=csv.DictWriter(f,fieldnames=data[0]);wr.writeheader();wr.writerows(data)
def score(p,orig,n,indices):
    # Score displayed picture vs unaltered 1080p source only. Bounded reference.
    with orig.open('rb') as f, (p/'ref.tmp').open('wb') as ref:
        for _ in range(n):
            assert ref.write(f.read(SIZE))==SIZE
    cmd=[*FFCMD,*RAW,'pipe:0','-threads','1',*RAW,'ref.tmp',
        '-filter_complex_threads','1','-filter_complex',
        '[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1\\\\:name=normal|version=vmaf_v0.6.1neg\\\\:name=neg:n_threads=1:log_fmt=json:log_path=m.json:shortest=1:repeatlast=0:feature=name=float_ssim|name=psnr',
        '-threads','1','-f','null','-']
    dec=[*FFCMD,'-c:v','libdav1d','-f','obu','-i','stream.obu','-vf',f'crop={W}:{H}:0:0,scale=1920:1080:flags=bicubic,setsar=1',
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
    scores=json.loads((p/'m.json').read_text())['frames']
    assert len(scores)==n
    return [[s['metrics'][key] if ind>=0 else 0 for s,ind in zip(scores,indices)] for key in ('normal','neg','float_ssim','psnr_y','psnr_cb','psnr_cr')]
def screen(p,rows,refs,raw,prep):
    c=ct.CDLL(str(HERE/'build/probe.so'))
    sweep=c.sweep;sweep.argtypes=[ct.c_void_p]*6;sweep.restype=None
    packer=Repack(W,H);prev=two=gold=None
    results=[]
    for j,(r,path) in enumerate(zip(rows,refs)):
        packer.y[:]=np.frombuffer(path.read_bytes(),np.uint8).reshape(-1,272)[:,:256].reshape(packer.y.shape)
        recon=np.frombuffer(packer.raw,np.uint8,count=896*512).reshape(512,896).copy()
        if not r['key']:
            original=np.frombuffer(raw,np.uint8,count=W*H,offset=FR*j)
            src=np.frombuffer(prep[j],np.uint8,count=W*H)
            out=np.zeros((16,2,16),np.uint64)
            sweep(src.ctypes.data,original.ctypes.data,prev.ctypes.data,two.ctypes.data if two is not None else None,
                  gold.ctypes.data if gold is not prev else None,out.ctypes.data)
            assert out[1,0,8]==r['moved'],(j,out[1,0,8],r['moved'])
            assert (out[:,:,0]==1620).all() and (out[:,:,1]==409920).all()
            for option,mat in zip(OPTIONS,out):
                for mode,v in zip(('gate4','price64'),mat):
                    results.append(dict(frame=j,option=option,mode=mode,**dict(zip(FIELDS,v.tolist()))))
            two=prev
        else:gold=recon;two=None
        prev=recon
    writecsv(p/'predict.csv',results)
def run(job):
    mode,idx,n,cost,aq,preset,gain=job
    assert 1<=gain<128 and (mode!='base' or gain==5)
    model=mode=='mixcdef'
    assert 0<=preset<64 and (model or preset==0)
    assert 0<=aq<=15 and (mode.startswith('mix') or aq==0)
    assert 2<=n<=90 and 1<=int(idx)<=16 and 0<=cost<=15
    tic=time.monotonic()
    p=HERE/'results'/f'{mode}-{cost}-{idx}-{n}'
    if gain!=5:p=p.with_name(p.name+f'-g{gain}')
    if aq:p=p.with_name(p.name+f'-aq{aq}')
    if model:p=p.with_name(p.name+f'-cdef{preset}')
    p.mkdir(exist_ok=True,parents=True)
    binary=BIN if mode=='base' else HERE/'build'/mode/'obj/Vfast'
    if (p/'results.json').exists():
        prior=json.loads((p/'results.json').read_text())
        assert sha(binary)==prior['binary_sha256'] and sha(p/'stream.csv')==prior['trace_sha256']
        print(p.name,'cached',flush=True);return
    assert mode!='base' or cost==0
    pre=Policy(W,H);cad=KeyPolicy(period=90,auto_cut=True);tiler=Tiler(W,H)
    rows=[];ref=[];checks=[];ids=[];prep=[]
    orig=ORIG/f'{idx}.i420'
    with orig.open('rb') as f:
        raw=subprocess.check_output([*FFCMD,*RAW,'pipe:0','-vf','scale=854:480:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-'],stdin=f)
    assert len(raw)==FR*n
    if n>=30:
        archived=ROOT/f'evidence/rtlH-shared-mv9/H-480p30/{idx}/encode.json'
        if archived.exists():assert hashlib.sha256(raw[:FR*30]).hexdigest()==json.loads(archived.read_text())['native_sha256']
    with tempfile.TemporaryDirectory(dir=p) as tmp:
        d=Path(tmp);cmd=[binary]
        for j in range(n):
            b=memoryview(raw)[FR*j:FR*(j+1)]
            k=cad.select((W,H),b)
            fed,default_gain=pre.apply(b);assert default_gain==5
            prep.append(bytes(fed))
            fid=lpc7h.frame_id((gain<<48)|(cost<<44)|(aq<<40)|(int(idx)<<24)|j,W,H,30,k)
            ids.append(fid)
            ip=d/f'{j}.tiled';ip.write_bytes(tiler.pack(fed))
            cmd.extend((ip,d/f'{j}.env',hex(fid),'0'))
            rows.append(dict(frame=j,key=int(k),gain=gain,frame_id=fid))
            cad.accept((W,H),k)
        sim=subprocess.run(cmd,capture_output=True,text=True,timeout=1600,cwd=d,env=dict(os.environ,CDEF_PRESET=str(preset)))
        (p/'simulation.log').write_text(sim.stderr+sim.stdout)
        if sim.returncode:raise RuntimeError(sim.stderr[-500:])
        lines=iter(sim.stderr.strip().splitlines())
        with (d/'stream.obu').open('wb') as stream:
            for j,(r,fid) in enumerate(zip(rows,ids)):
                payload,check=lpc7h.parse_checked((d/f'{j}.env').read_bytes(),fid)
                observed=d/f'{j}.env.last'
                if model:
                    from directional import cdef_packet
                    # Preserve RTL checks on the unfiltered memory interface.
                    assert check128(np.frombuffer(observed.read_bytes(),np.uint8))==check
                    r['writer_check128']=check
                    observed=d/f'{j}.env.filtered'
                    check=check128(np.frombuffer(observed.read_bytes(),np.uint8))
                    payload=cdef_packet(payload,r['key'],preset)
                stream.write(payload);checks.append(check);ref.append(observed)
                for tag in ('AXI','PASS'):
                    mark,f,*values=next(lines).split()
                    assert mark==tag and int(f,16)==fid
                    r.update({k:int(v) for k,v in zip(values[::2],values[1::2])})
                assert r['verified']==r['written']==15232 and r['prior']==(0 if r['key'] else 15232)
                assert r['generation']==j+1
                r.update(bytes=len(payload),last_check128=check,axi_bytes=32*(r['prior']+r['verified']+r['written']))
            assert not list(lines)
        proof=validate(d/'stream.obu',W,H,checks,reference=ref)
        if mode=='base':screen(p,rows,ref,raw,prep)
        sizes=[r['bytes'] for r in rows]
        windows=[sum(sizes[k-29:k+1]) for k in range(29,n)]
        e=l=0;arr=[];delay=[]
        for j,r in enumerate(rows):
            t=j*1000/30
            # Direct harness includes modeled LPC7 feed and AXI stalls.
            # 2.4 ms fixed host allowance yields about 15 ms total service.
            service=r['codec_cycles']*3/250000.+2.4
            e=max(t,e)+service
            l=max(e,l)+r['bytes']*.01
            arr.append(l);delay.append(l-t)
            r.update(service_ms=service,delay_ms=l-t,window_bytes=windows[j-29] if j>=29 else None,
                     over_cap=int(30*r['bytes']>100000))
        show=[min(j,bisect.bisect_right(arr,j*1000/30+50)-1) for j in range(n)]
        v,neg,s,py,pcb,pcr=score(d,orig,n,show)
    for j,r in enumerate(rows):r.update(displayed=show[j],vmaf=v[j],neg=neg[j],ssim=s[j],psnr_y=py[j],psnr_cb=pcb[j],psnr_cr=pcr[j])
    writecsv(p/'stream.csv',rows)
    res=dict(scene=idx,start=0,frames=n,width=W,height=H,mode=mode,cost=cost,aq=aq,gain=gain,cdef_preset=preset,cdef_ideal_timing=model,source_sha256=hashlib.sha256(raw).hexdigest(),
             filtered_sha256=hashlib.sha256(b''.join(prep)).hexdigest(),binary_sha256=sha(binary),script_sha256=sha(Path(__file__)),
             trace_sha256=sha(p/'stream.csv'),d50_vmaf=np.mean(v),d50_neg=np.mean(neg),d50_ssim=np.mean(s),psnr_y=np.mean(py),psnr_cb=np.mean(pcb),psnr_cr=np.mean(pcr),late=sum(x>50 for x in delay),
             delay_p95=np.percentile(delay,95),service_p95=np.percentile([r['service_ms'] for r in rows],95),
             bps=sum(sizes)*240/n,peak_frame_bytes=max(sizes),over_cap=sum(r['over_cap'] for r in rows),windows=len(windows),
             max_rolling_bytes=max(windows,default=None),failed_windows=sum(z>100000 for z in windows),axi_MBps=sum(r['axi_bytes'] for r in rows)*.00003/n,
             simulation_and_score_s=time.monotonic()-tic,**proof)
    (p/'results.json').write_text(json.dumps(res,indent=2))
    print(p.name,*(round(res[m],5) for m in ('d50_vmaf','d50_neg','d50_ssim','late','bps','service_p95','simulation_and_score_s')),flush=True)
    assert res['over_cap']==0 and res['failed_windows']==0
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('mode',nargs='?',default='base')
    ap.add_argument('--scene',nargs='+',default=['01','02'])
    ap.add_argument('--gain',type=int,default=5)
    ap.add_argument('--preset',type=int,default=0)
    ap.add_argument('--aq',type=int,default=0)
    ap.add_argument('--cost',type=int,default=0)
    ap.add_argument('-n',type=int,default=30)
    ap.add_argument('-j',type=int,choices=range(1,3),default=2)
    args=ap.parse_args()
    if args.mode not in ('base','mix','mixfine','mixcdef','priced15','priced11','mix15','priced','x11','x15','mixstrips','mixtwo') or any(i not in {f'{k:02}' for k in range(1,17)} for i in args.scene):raise ValueError('expected a test mode and two-digit scene IDs')
    if args.mode in ('mixtwo','mixstrips'):
        # This process runs one mode only. Keep the unmodified validation
        # logic and both decoders. Replace only the 17th beat unpacker.
        import H.verify.check_last as verifier
        from strips import Strips,Columns
        verifier.Repack=Strips if args.mode=='mixstrips' else Columns
    with ThreadPoolExecutor(args.j) as pool:
        list(pool.map(run,[(args.mode,i,args.n,args.cost,args.aq,args.preset,args.gain) for i in args.scene]))
