"""Native-only LAST trials. A matching H SRAM image must already be active."""
import contextlib,csv,fcntl,hashlib,json,os,sys,time,argparse
from pathlib import Path
from dataclasses import dataclass

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench.full import SUITE
from E.adapter import reader as ddr_reader
from H.build.paired_submit import Direct
from sweep import E,SCENES,SIZE,GEOM,ids,path,source,sha
from score import decode
from board_run import camera,convert,crosslink_runner,send_lpc7,PROOF,NODE,lpc7
from B.camera_prep import HostArea480
from H import lpc7h as mod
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
        return E/self.group/f'H-{self.height}p{self.rate}'/self.idx
    @property
    def reference(self):
        if self.live or self.group.endswith("-full"):return None
        data='extended' if self.n==90 else 'sim' if self.rate==30 else 'alt'
        return E/data/f'B-{self.height}p{self.rate}'/self.idx
    @property
    def native(self):
        return path(self.idx,self.height,self.rate,self.n)

class RamSpool:
    def __init__(self,path,count):
        self.path=path
        self.buf=memoryview(bytearray(count*SIZE))
        self.offset=0
    def __enter__(self):
        # Dirty one byte per page before enabling streaming.
        for n in range(0,len(self.buf),4096):self.buf[n]=1
        return self
    def write(self,data):
        assert len(data)==SIZE
        self.buf[self.offset:self.offset+SIZE]=data
        self.offset+=SIZE
    def __exit__(self,*args):
        with self.path.open('xb') as f:
            assert f.write(self.buf[:self.offset])==self.offset
        self.buf.release()

from duel.common import PEERS,ROUTES,entry,run_frame,name,verify_lock
ARCH='H'
def trials(full=False):
    own,rival=PEERS[ARCH]
    yield Trial(name(ARCH,own,True),'cam',480,30,960,True,True)
    if full:
        for i,r in enumerate(SUITE):
            # Full factorial test. Rotate all six permutations to vary run order.
            order=((own,rival,'control'),('control',rival,own),(rival,own,'control'),
                   ('control',own,rival),(own,'control',rival),(rival,'control',own))[i%6]
            for kind in order:
                yield Trial(name(ARCH,kind),r['id'],480,30,int(r['frames']))

from H.bench.key_policy import KeyPolicy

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
        if t.group.endswith('-full'):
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

def execute(fd,t,digest,prep,previous_generation=None):
    d=t.target
    d.mkdir(parents=True,exist_ok=False)
    rate,h=t.rate,t.height
    w=GEOM[h]
    direct=Direct(w,h)
    detect=True
    which=t.group.split('-')[1] if t.group!='mock' else 'control'
    contestant=entry(which)
    submitted=hashlib.sha256()
    cadence=KeyPolicy(period=90 if detect else rate,auto_cut=detect)
    gain=0 if t.group=='mock' else 9
    assert mod.__name__=='H.lpc7h'
    frames=[]
    native_hash=hashlib.sha256()
    record={}
    number=17 if t.idx=='cam' else int(t.idx)
    fcntl.ioctl(fd,lpc7.LPC7_RESET)

    from next.link.limit import PayloadCap
    release=PayloadCap()
    def submit(raw,stamp,captured=None):
        cpu_start=time.thread_time_ns()
        j=len(frames)
        key=cadence.select((w,h),raw)
        tick=time.monotonic_ns()
        filtered,gain=run_frame(contestant,raw)
        if t.group=='mock':gain=0
        policy_ns=time.monotonic_ns()-tick
        fid=mod.frame_id((gain<<48)|(number<<24)|j,w,h,rate,key=key)
        packed_start=time.monotonic_ns()
        sub=direct.submit(fd,filtered,fid)
        if sub.c2h_words!=131072:raise RuntimeError('unexpected transfer length')
        packet,check=mod.parse_checked(sub.envelope,fid)
        produced=time.monotonic_ns()
        first_ns,head_bytes,done=release.emit(packet,output.write)
        cpu_ns=time.thread_time_ns()-cpu_start
        if (packet[2]==10)!=key:raise RuntimeError('OBU key flag mismatch')
        cadence.accept((w,h),key)
        # Packet ready time above excludes synchronous diagnostics.
        snapshot_ns=0
        if fd>=0:
            previous=frames[-1]["generation"] if j else previous_generation
            snapshot_start=time.monotonic_ns()
            telemetry=ddr_reader.snapshot(fd,sub,previous)
            snapshot_ns=time.monotonic_ns()-snapshot_start
        else:telemetry={}

        native_hash.update(raw)
        submitted.update(filtered)
        frames.append(dict(frame=j,frame_id=fid,bytes=len(packet),ready_ms=(done-stamp)/1e6,
            gain=gain,policy_ns=policy_ns,pack_start_ns=packed_start,cpu_ns=cpu_ns,requests=1,dma_ms=sub.dma_ns/1e6,ioctl_start_ns=sub.ioctl_start_ns,ioctl_end_ns=sub.ioctl_return_ns,
            start_ns=stamp,produced_ns=produced,first_ns=first_ns,head_bytes=head_bytes,done_ns=done,read_bytes=0,write_bytes=0,key=int(key),q=160,
            camera_id=captured['frame_id'] if captured else '',camera_ticks=captured['ticks'] if captured else '',
            last_check128=check,snapshot_ns=snapshot_ns,**telemetry))

    with (d/'stream.obu').open('xb') as output:
        if t.live:
            captured=[]
            src=d/'live.i420'
            start=0
            with RamSpool(src,t.n) as full,contextlib.closing(camera()) as reader:
                pending=None
                def save_pending():
                    if pending is not None:
                        full.write(pending)
                        captured[-1]['stored_ns']=time.monotonic_ns()
                def get():
                    nonlocal pending
                    save_pending()
                    frame=reader()
                    captured.append({k:frame[k] for k in ('frame_id','ticks','hz','dequeue_ns')})
                    pending=frame['raw']
                    return frame
                def send(frame):
                    native=direct.resize(frame['raw'])
                    submit(native,frame['dequeue_ns'],frame)
                record=crosslink_runner.async_capture(get,t.n,send,strict=False,queue_size=1,drop_stale=True)
                save_pending()
                record['host']='reusable tiler'
                record['tiler_sha256']=sha(ROOT/'D/fast/build/tiler.so')
                record.update(raw_log='preallocated RAM, flushed after camera close',encode_skips=record.pop('preview_skipped'),incomplete_usb_slots=reader.incomplete,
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
            if t.group.endswith('-full'):start=0
            size=w*h*3//2
            mem=memoryview(t.native.read_bytes())
            assert len(mem)==size*len(selected)
            first_ns=time.monotonic_ns()
            for j in range(len(selected)):
                target_ns=first_ns+(j*10**9)//rate
                wait_ns=target_ns-time.monotonic_ns()
                if wait_ns>0:time.sleep(wait_ns*1e-9)
                submit(mem[j*size:(j+1)*size],time.monotonic_ns())
                frames[-1]['scheduled_ns']=target_ns
    with (d/'stream.csv').open('x') as stream:
        table=csv.DictWriter(stream,fieldnames=list(frames[0]))
        table.writeheader();table.writerows(frames)
    stats=dict(arch='H',height=h,width=w,scene=t.idx,name=SCENES[t.idx],source=str(src),start=start,
        native_sha256=native_hash.hexdigest(),source_frames=selected,fps=rate,timeline=t.n,live=t.live,capture=record,
        image=digest,adapter=sha(Path(mod.__file__)),runner=sha(Path(__file__)),transfer=sha(ROOT/'H/build/paired_submit.py'),tiler=sha(ROOT/'D/fast/build/tiler.so'),kbps=.24*sum(x['bytes'] for x in frames)/t.n,
        obu_sha256=sha(d/'stream.obu'),trace_sha256=sha(d/'stream.csv'),same_as_core=None,
        dma_p95=float(np.percentile([x['dma_ms'] for x in frames],95)),complete_p95=float(np.percentile([x['ready_ms'] for x in frames],95)),
        actual_fps=(len(frames)-1)*1e9/(frames[-1]['done_ns']-frames[0]['done_ns']))
    stats['policy_sha256']=sha(ROOT/'H/bench/key_policy.py')
    stats['gain_code']=frames[0]['gain'] if len({v['gain'] for v in frames})==1 else None
    stats.update(entry=which,submitted_sha256=submitted.hexdigest(),
                 policy_lock=verify_lock(ARCH) if t.group!='mock' else None)
    stats['keys']=[v['frame'] for v in frames if v['key']]
    stats.update(period=cadence.period,auto_cut=detect)
    assert stats['keys'][0]==0 and all(0<b-a<=cadence.period for a,b in zip(stats['keys'],stats['keys'][1:]+[len(frames)]))
    if not detect:assert stats['keys']==list(range(0,len(frames),30))
    if t.live:
        wall=(frames[-1]['done_ns']-captured[0]['dequeue_ns'])*1e-9
        stats.update(kbps=.008*sum(x['bytes'] for x in frames)/wall,wall_s=wall,wall_fps=len(frames)/wall)
    elif t.group.endswith('-full'):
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
    return frames[-1].get('generation')

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('route',type=Path)
    ap.add_argument('digest')
    ap.add_argument('--preflight',action='store_true')
    ap.add_argument('--full',action='store_true',help='Add both complete 14,850-picture sweeps')
    ap.add_argument('--variants',action='store_true')
    ap.add_argument('--only-full',action='store_true')
    a=ap.parse_args()
    assert __debug__ and sha(a.route/'routed.bit')==a.digest
    assert a.full and not a.variants and not a.only_full
    assert a.route.resolve()==ROOT/ARCH/'build'/ROUTES[ARCH][1] and a.digest==ROUTES[ARCH][2]
    verify_lock(ARCH)
    run=list(trials(True))
    assert len(run)==49 and len(set(t.target for t in run))==49
    if a.preflight:
        import shutil
        assert shutil.disk_usage(ROOT).free>24*1024**3 and int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])>8*1024**2
        receipt=json.loads((ROOT/'H/results/cadence-test.json').read_text())
        assert receipt['status']=='PASS'
        assert receipt['policy']==sha(ROOT/'H/bench/key_policy.py')
        for f,sha256 in receipt['files'].items():
            assert sha(ROOT/f)==sha256, f
        verify_inputs(run)
        for policy in PEERS[ARCH]:
            run_frame(entry(policy),bytes([128])*(854*480*3//2))
        with source('cam')[0].open('rb') as fp:
            frame=np.frombuffer(fp.read(SIZE),np.uint8)
            for w,h in mod.SHAPES:
                ctx=Direct(w,h)
                native=ctx.resize(frame)
                assert native==convert(frame,w,h)
                assert ctx.tiler.pack(native).raw==mod.pack(native,w,h)
        return
    with (Path.home()/'.cache/lattice-camera/camera.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        assert PROOF.read_text().strip()==str(a.route.resolve())
        assert Path('/sys/module/lpc7/srcversion').read_text().strip()=='47704A471F952A5A2167B2B'
        assert os.uname().nodename=='geto' and Path('/sys/module/lpc7/refcnt').read_text().strip()=='0'
        prep=HostArea480()
        fd=os.open(NODE,os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW)
        try:
            with ddr_reader.session():
                # LPC7_RESET between trials leaves the AXI commit counter intact.
                previous_generation=None
                for trial in run:
                    previous_generation=execute(fd,trial,a.digest,prep,previous_generation)
            fcntl.ioctl(fd,lpc7.LPC7_RESET)
        finally:os.close(fd)

if __name__=='__main__':main()
