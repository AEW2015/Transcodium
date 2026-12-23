"""Native-only on-chip LAST trials. A matching C SRAM image must already be active."""
import contextlib,csv,fcntl,hashlib,json,os,sys,time,argparse
from pathlib import Path
from dataclasses import dataclass

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench.full import SUITE
from sweep import E,SCENES,SIZE,GEOM,ids,path,source,sha
from score import decode
from board_run import camera,convert,crosslink_runner,send_lpc7,PROOF,NODE,lpc7
from B.camera_prep import HostArea480
from C import lpc7c as mod
import numpy as np

@dataclass(frozen=True)
class Trial:
    group:str
    idx:str
    height:int
    rate:int=30
    n:int=30
    live:bool=False
    fast:bool=False
    @property
    def target(self):
        return E/self.group/f'C-{self.height}p{self.rate}'/self.idx
    @property
    def reference(self):
        if self.live or self.group=="boardC-full":return None
        data='extended' if self.n==90 else 'sim' if self.rate==30 else 'alt'
        return E/data/f'B-{self.height}p{self.rate}'/self.idx
    @property
    def native(self):
        return path(self.idx,self.height,self.rate,self.n)

def trials(full=False):
    for idx in SCENES:
        for h in (480,360):
            yield Trial('boardC',idx,h)
    for j,(h,fast) in enumerate([(360,False),(480,False),(480,True),(480,True),(480,False),(360,False)],1):
        yield Trial(f'boardC-live{j}','cam',h,30,90,True,fast)
    for j,idx in enumerate(list(SCENES)[:-1]):
        for h in ((360,480) if j%2==0 else (480,360)):
            yield Trial('boardC-extended',idx,h,30,90)
    for rate in (24,20,15):
        for idx in SCENES:
            for h in (480,360):
                yield Trial('boardC',idx,h,rate)
    yield Trial('boardC-endurance','cam',480,30,960,True,True)

    if full:
        for j,entry in enumerate(SUITE):
            for h in ((360,480) if j%2==0 else (480,360)):
                yield Trial('boardC-full',entry['id'],h,30,int(entry['frames']))

def input_record(t):
    with (ROOT/'C/results/inputs.csv').open() as f:
        rows=[r for r in csv.DictReader(f) if r['scene']==t.idx and int(r['height'])==t.height]
    assert len(rows)==1 and int(rows[0]['frames'])==t.n and t.rate==30
    with (ROOT/'reports/manifest.csv').open() as f:
        source_digest=next(r['sha256'] for r in csv.DictReader(f) if r['id']==t.idx)
    assert rows[0]['src_sha256']==source_digest
    return rows[0]

def verify_inputs(planned):
    for t in planned:
        if t.target.exists():raise FileExistsError(t.target)
        if t.live:continue
        if t.group=='boardC-full':
            data=input_record(t)
            assert t.native.stat().st_size==GEOM[t.height]*t.height*3//2*t.n
            assert sha(t.native)==data['native_sha256']
            print(t.target.relative_to(E),data['native_sha256'])
            continue
        baseline=json.loads((t.reference/'encode.json').read_text())
        src,start=source(t.idx)
        assert (t.height,t.rate,t.n)==(baseline['height'],baseline['fps'],baseline['timeline'])
        assert baseline['start']==(405 if t.n==90 else start) and src==Path(baseline['source'])
        assert baseline['source_frames']==ids(t.rate,t.n)
        assert t.native.stat().st_size==len(ids(t.rate,t.n))*GEOM[t.height]*t.height*3//2
        assert sha(t.native)==baseline['native_sha256']
        print(t.target.relative_to(E),baseline['native_sha256'])
    prep=HostArea480()
    assert sha(ROOT/'B/build/camera_area.so')=='9c0bf1581dc360a5a756cdc8c8dde0b02f190b1e8f536a3d6e5cb3f6739b293f'
    with source('cam')[0].open('rb') as cam:
        frame=cam.read(SIZE)
        assert prep(frame)==convert(frame,854,480)
    print('Verified native sources and 480p host preparation',len(planned))

def execute(fd,t,digest,prep):
    d=t.target
    d.mkdir(parents=True,exist_ok=False)
    rate,h=t.rate,t.height
    w=GEOM[h]
    frames=[]
    native_hash=hashlib.sha256()
    record={}
    number=17 if t.idx=='cam' else int(t.idx)
    fcntl.ioctl(fd,lpc7.LPC7_RESET)

    def submit(raw,stamp,captured=None):
        j=len(frames)
        key=j%rate==0
        fid=mod.frame_id((number<<24)|j,w,h,rate,key=key)
        payload=mod.pack(raw,w,h)
        sub=send_lpc7(fd,payload,fid,split=False)
        if sub.c2h_words!=131072:raise RuntimeError('unexpected transfer length')
        packet,check=mod.parse_checked(sub.envelope,fid)
        done=time.monotonic_ns()
        if (packet[2]==10)!=key:raise RuntimeError('OBU key flag mismatch')
        output.write(packet)
        native_hash.update(raw)
        frames.append(dict(frame=j,frame_id=fid,bytes=len(packet),ready_ms=(done-stamp)/1e6,
            requests=1,dma_ms=sub.dma_ns/1e6,ioctl_start_ns=sub.ioctl_start_ns,ioctl_end_ns=sub.ioctl_return_ns,
            start_ns=stamp,done_ns=done,read_bytes=0,write_bytes=0,key=int(key),q=160,
            camera_id=captured['frame_id'] if captured else '',camera_ticks=captured['ticks'] if captured else '',
            last_check128=check))

    with (d/'stream.obu').open('xb') as output:
        if t.live:
            captured=[]
            src=d/'live.i420'
            start=0
            with contextlib.closing(camera()) as reader,src.open('xb') as full:
                def get():
                    frame=reader()
                    captured.append({k:frame[k] for k in ('frame_id','ticks','hz','dequeue_ns')})
                    full.write(frame['raw'])
                    return frame
                def send(frame):
                    native=prep(bytes(frame['raw'])) if t.fast else convert(frame['raw'],w,h)
                    submit(native,frame['dequeue_ns'],frame)
                record=crosslink_runner.async_capture(get,t.n,send,strict=False,queue_size=1,drop_stale=True)
                record.update(encode_skips=record.pop('preview_skipped'),incomplete_usb_slots=reader.incomplete,
                    usb_failure_counts=dict(reader.failure_counts),raw=captured,resize='AVX2 area' if t.fast else 'OpenCV area')
                if t.fast:record['library_sha256']=sha(ROOT/'B/build/camera_area.so')
                assert len(captured)==t.n and len(frames)+record['encode_skips']==t.n
                (d/'camera-slots.json').write_text(json.dumps(reader.rows,indent=1))
            idmap={f['frame_id']:j for j,f in enumerate(captured)}
            selected=[idmap[f['camera_id']] for f in frames]
        else:
            selected=ids(rate,t.n)
            src,start=source(t.idx)
            if t.n==90:start=405
            size=w*h*3//2
            mem=memoryview(t.native.read_bytes())
            assert len(mem)==size*len(selected)
            for j in range(len(selected)):
                submit(mem[j*size:(j+1)*size],time.monotonic_ns())
    with (d/'stream.csv').open('x') as stream:
        table=csv.DictWriter(stream,fieldnames=list(frames[0]))
        table.writeheader();table.writerows(frames)
    stats=dict(arch='C',height=h,width=w,scene=t.idx,name=SCENES[t.idx],source=str(src),start=start,
        native_sha256=native_hash.hexdigest(),source_frames=selected,fps=rate,timeline=t.n,live=t.live,capture=record,
        image=digest,adapter=sha(Path(mod.__file__)),kbps=.24*sum(x['bytes'] for x in frames)/t.n,
        obu_sha256=sha(d/'stream.obu'),trace_sha256=sha(d/'stream.csv'),same_as_core=None,
        dma_p95=float(np.percentile([x['dma_ms'] for x in frames],95)),complete_p95=float(np.percentile([x['ready_ms'] for x in frames],95)),
        actual_fps=(len(frames)-1)*1e9/(frames[-1]['done_ns']-frames[0]['done_ns']))
    if t.live:
        wall=(frames[-1]['done_ns']-captured[0]['dequeue_ns'])*1e-9
        stats.update(kbps=.008*sum(x['bytes'] for x in frames)/wall,wall_s=wall,wall_fps=len(frames)/wall)
    elif t.group=='boardC-full':
        assert stats['native_sha256']==input_record(t)['native_sha256']
    else:
        base=json.loads((t.reference/'encode.json').read_text())
        assert base['native_sha256']==stats['native_sha256']
        stats.update(b_core_equal=stats['obu_sha256']==base['obu_sha256'])
    (d/'encode.json').write_text(json.dumps(stats,indent=1))
    print(d.relative_to(E),len(frames),'packets %.2f kb/s %.2f completions/s DMA p95 %.2f ms ready p95 %.2f ms'%
          (stats['kbps'],stats['actual_fps'],stats['dma_p95'],stats['complete_p95']),
          'camera gaps',record.get('source_gaps',0),'skips',record.get('encode_skips',0),flush=True)
    if not t.live and t.idx=='01' and t.n<=90:
        el=decode(d/'stream.obu',w,h)
        if len(el)!=SIZE*len(selected) or el!=decode(d/'stream.obu',w,h,'libaom-av1'):
            raise ValueError('decoder disagreement')

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('route',type=Path)
    ap.add_argument('digest')
    ap.add_argument('--preflight',action='store_true')
    ap.add_argument('--full',action='store_true',help='Add all 29,700 full-length replay pictures')
    a=ap.parse_args()
    assert __debug__ and sha(a.route/'routed.bit')==a.digest
    run=list(trials(a.full))
    if a.preflight:
        verify_inputs(run)
        return
    with (Path.home()/'.cache/lattice-camera/camera.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert PROOF.read_text().strip()==str(a.route.resolve())
        assert Path('/sys/module/lpc7/srcversion').read_text().strip()=='47704A471F952A5A2167B2B'
        assert os.uname().nodename=='geto' and Path('/sys/module/lpc7/refcnt').read_text().strip()=='0'
        prep=HostArea480()
        fd=os.open(NODE,os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:
            for trial in run:execute(fd,trial,a.digest,prep)
            fcntl.ioctl(fd,lpc7.LPC7_RESET)
        finally:os.close(fd)

if __name__=='__main__':main()
