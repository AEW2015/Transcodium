"""Unsplit stock LPC7, no driver or programming operations here. See session.sh."""
import contextlib,fcntl,time,struct,importlib,sys,os,csv,json,hashlib,argparse
from pathlib import Path
from sweep import *
from score import decode
import cv2
cv2.setNumThreads(1)
ROOT=Path(__file__).resolve().parent
H=Path.home()
Q=H/'Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro/pcie_av1/build/av1-prototypes/quad'
sys.path[:0]=[str(ROOT.parent/'linux'),str(Q.parents[3]/'demo')]
import lpc7,crosslink_runner
from B.fast_submit import submit as send_lpc7
from direct_camera import camera
PROOF=H/'lattice-routes/certus-lpc7.4sDfkq7n/resident-proof'
NODE=Path('/dev/lpc7-0000:07:00.0')
def convert(raw,w,h):
    if h==1080:return raw
    result=[]
    for start,z in [(0,1),(2073600,2),(2592000,2)]:
        plane=np.frombuffer(raw,np.uint8,2073600//z**2,start).reshape(1080//z,-1)
        result.append(cv2.resize(plane,(w//z,h//z),interpolation=cv2.INTER_AREA).tobytes())
    return b''.join(result)
def load_driver(arch,wide=False):
    sys.path.insert(0,str(ROOT/arch))
    mod=importlib.import_module('lpc7u' if wide else 'lpc7'+arch.lower())
    assert Path(mod.__file__).resolve().parent==ROOT/arch
    return mod
def execute(arch,fd,mod,d,idx,h,rate,n,digest,live=False,fast_area=None):
    w=GEOM[h]
    d.mkdir(parents=True,exist_ok=False)
    frames=[]; rawhash=hashlib.sha256();last=None
    refs=[]
    fcntl.ioctl(fd,lpc7.LPC7_RESET)
    def submit(raw,number,stamp,camera=None):
        nonlocal last
        j=len(frames)
        fid=mod.frame_id((number<<24)|j,w,h,rate)
        key=arch=='A' or j%rate==0
        if hasattr(mod,'transactions'):tiles=mod.transactions(raw,w,h,None if key else last)
        else:tiles=[mod.pack(raw,w,h) if arch=='A' else mod.pack(raw,w,h,None if key else last)]
        subs=[send_lpc7(fd,buf,fid,split=False) for buf in tiles]
        if any(sub.c2h_words!=131072 for sub in subs):raise RuntimeError('unexpected transfer length')
        sub=subs[0]
        if arch=='A':
            packet=mod.parse(sub.envelope,fid)
        else:
            if hasattr(mod,'combine'):packet,last=mod.combine([s.envelope for s in subs],fid)
            else:packet,last=mod.parse(sub.envelope,fid)
            if (packet[2]==10)!=key:raise RuntimeError('unexpected key/inter')
        done=time.monotonic_ns()
        if last is not None:refs.append(last)
        f.write(packet)
        rawhash.update(raw)
        frames.append(dict(frame=j,frame_id=fid,bytes=len(packet),ready_ms=(done-stamp)/1e6,
            requests=len(subs),dma_ms=sum(s.dma_ns for s in subs)/1e6,ioctl_start_ns=sub.ioctl_start_ns,ioctl_end_ns=subs[-1].ioctl_return_ns,
            start_ns=stamp,done_ns=done,read_bytes=0 if key else len(last),
            write_bytes=len(last)//272*(264 if len(subs)>1 else 272) if last else 0,key=int(key),q=160,
            camera_id=camera['frame_id'] if camera else '',camera_ticks=camera['ticks'] if camera else ''))
    with (d/'stream.obu').open('xb') as f:
        if live:
            with contextlib.closing(camera()) as reader, (d/'live.i420').open('xb') as raw:
                captured=[]
                def acquire():
                    frame=reader()
                    captured.append({k:frame[k] for k in ('frame_id','ticks','hz','dequeue_ns')})
                    raw.write(frame['raw'])
                    return frame
                def consume(frame):
                    if fast_area:
                        assert (w,h)==(854,480)
                        native=fast_area(bytes(frame['raw']))
                    else:native=convert(frame['raw'],w,h)
                    submit(native,17,frame['dequeue_ns'],frame)
                record=crosslink_runner.async_capture(acquire,n,consume,strict=False,queue_size=1,drop_stale=True)
                record['encode_skips']=record.pop('preview_skipped')
                record['incomplete_usb_slots']=reader.incomplete
                record['usb_failure_counts']=dict(reader.failure_counts)
                assert len(captured)==n and len(frames)+record['encode_skips']==n
                record['raw']=captured
                record['resize']='AVX2 area' if fast_area else 'OpenCV area' if h<1080 else 'identity'
                if fast_area:record['library_sha256']=sha(ROOT/'B/build/camera_area.so')
                if hasattr(reader,"rows"):
                    (d/"camera-slots.json").write_text(json.dumps(reader.rows,indent=1))
            src,skip=d/'live.i420',0
            timeline={t['frame_id']:j for j,t in enumerate(captured)}
            selected=[timeline[f['camera_id']] for f in frames]
        else:
            selected=ids(rate,n)
            src,skip=source(idx)
            if n==90: skip=405
            size=w*h*3//2
            mem=path(idx,h,rate,n).read_bytes()
            assert len(mem)==len(selected)*size
            record={}
            for j in range(len(selected)):
                submit(memoryview(mem)[j*size:(j+1)*size],17 if idx=='cam' else int(idx),time.monotonic_ns())
    if refs:
        for row,ref in zip(frames,refs,strict=True): row["last_sha256"]=hashlib.sha256(ref).hexdigest()
        refs.clear()
    with (d/'stream.csv').open('x') as f:
        wr=csv.DictWriter(f,fieldnames=list(frames[0]));wr.writeheader();wr.writerows(frames)
    obusha=sha(d/'stream.obu')
    reference=E/('extended' if n==90 else 'sim' if rate==30 else 'alt')/d.parent.name/idx/'stream.obu'
    stats=dict(arch=arch,height=h,width=w,scene=idx,name=SCENES[idx],source=str(src),start=skip,native_sha256=rawhash.hexdigest(),
        source_frames=selected,fps=rate,timeline=n,live=live,capture=record,image=digest,adapter=sha(Path(mod.__file__)),
        kbps=.24*sum(x['bytes'] for x in frames)/n,obu_sha256=obusha,trace_sha256=sha(d/'stream.csv'),
        same_as_core=(sha(reference)==obusha if not live and reference.exists() else None),
        dma_p95=float(np.percentile([x['dma_ms'] for x in frames],95)),complete_p95=float(np.percentile([x['ready_ms'] for x in frames],95)),
        actual_fps=(len(frames)-1)*1e9/(frames[-1]['done_ns']-frames[0]['done_ns']))
    if live:
        wall=(frames[-1]['done_ns']-captured[0]['dequeue_ns'])*1e-9
        stats.update(kbps=8*sum(x['bytes'] for x in frames)/(1000*wall),wall_s=wall,
            wall_fps=len(frames)/wall)
    (d/'encode.json').write_text(json.dumps(stats,indent=2))
    print(d.relative_to(E),'live' if live else 'file','codec kb/s %.2f actual fps %.1f DMA p95 %.2f ready p95 %.2f'%(stats['kbps'],stats['actual_fps'],stats['dma_p95'],stats['complete_p95']),stats['same_as_core'],{k:v for k,v in record.items() if k!='raw'},flush=True)
    if not live and idx=='01':
        decoded=decode(d/'stream.obu',w,h)
        if len(decoded)!=len(selected)*SIZE or decode(d/'stream.obu',w,h,'libaom-av1')!=decoded:
            raise ValueError('decode failure')
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('arch',choices=['A','B'])
    ap.add_argument('route',type=Path)
    ap.add_argument('digest')
    ap.add_argument('--rates',type=int,nargs='+',default=[30,24,20,15])
    ap.add_argument('--camera-frames',type=int,default=90)
    ap.add_argument('--group',default='board')
    ap.add_argument('--confirm',action='store_true',help='Isolated B 360p and 480p trials plus host AVX2 camera checks')
    ap.add_argument('--extended',action='store_true',help='Include the matched three-second 360p and 480p trials after the primary runs')
    ap.add_argument('--wide',action='store_true')
    a=ap.parse_args()
    arch=a.arch
    mod=load_driver(arch,a.wide)
    with (H/'.cache/lattice-camera/camera.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert __debug__ and sha(a.route/'routed.bit')==a.digest and PROOF.read_text().strip()==str(a.route.resolve())
        assert Path('/sys/module/lpc7/srcversion').read_text().strip()=='47704A471F952A5A2167B2B'
        assert os.uname().nodename=='geto' and Path('/sys/module/lpc7/refcnt').read_text().strip()=='0'
        fd=os.open(NODE,os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:
            if a.confirm:
                assert arch=='B' and a.wide and a.group=='confirm' and not a.extended
                from B.camera_prep import HostArea480
                faster=HostArea480()
                for num,(h,fast) in enumerate([(360,False),(480,False),(480,True),(480,True),(480,False),(360,False)],1):
                    name=f'B-{h}p30'
                    execute(arch,fd,mod,E/f'confirm-live{num}'/name/'cam','cam',h,30,90,a.digest,True,faster if fast else None)
                for j,idx in enumerate(list(SCENES)[:-1]):
                    for h in ((360,480) if j%2==0 else (480,360)):
                        name=f'B-{h}p30'
                        base=json.loads((E/'extended'/name/idx/'encode.json').read_text())
                        assert sha(path(idx,h,30,90))==base['native_sha256'] and base['start']==405
                        execute(arch,fd,mod,E/a.group/name/idx,idx,h,30,90,a.digest)
                fcntl.ioctl(fd,lpc7.LPC7_RESET)
                return
            for rate in a.rates:
                for w,h in mod.SHAPES:
                    if rate!=30 and h>480:continue
                    name=f'{arch}-{h}p{rate}'
                    for idx in SCENES:
                        p=prepare(idx,h,rate,30)
                        execute(arch,fd,mod,E/a.group/name/idx,idx,h,rate,30,a.digest)
                    if rate==30 and a.camera_frames:
                        execute(arch,fd,mod,E/(a.group+'-live')/name/'cam','cam',h,rate,a.camera_frames,a.digest,True)
            if a.extended:
                for h in (360,480):
                    name=f'{arch}-{h}p30'
                    for idx in list(SCENES)[:-1]:
                        p=path(idx,h,30,90)
                        base=json.loads((E/'extended'/name/idx/'encode.json').read_text())
                        assert sha(p)==base['native_sha256'] and base['start']==405
                        execute(arch,fd,mod,E/(a.group+'-extended')/name/idx,idx,h,30,90,a.digest)
            fcntl.ioctl(fd,lpc7.LPC7_RESET)
        finally:os.close(fd)
if __name__=='__main__':main()
