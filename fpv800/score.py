"""Strict dual decode, native-byte accounting and source-tick presentation on a serialized link."""
from sweep import *
from concurrent.futures import ProcessPoolExecutor
from vision.score import score as tasks
from tempfile import TemporaryDirectory
import bisect
import itertools
os.environ['OMP_THREAD_LIMIT']='1'
BASE=[str(FF),'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
def decode(p,w,h,decoder='libdav1d'):
    return subprocess.check_output([*BASE,'-c:v',decoder,'-f','obu','-i',p,'-vf',
        f'crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1','-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-'])
def metrics(ref,pics,indices):
    n=len(indices)
    with TemporaryDirectory(dir=ROOT/'work') as tmp:
        p=Path(tmp)
        (p/'ref.yuv').write_bytes(ref)
        with (p/'dist.yuv').open('wb') as f:
            for j in indices:f.write(pics[j] if j>=0 else bytes([16])*2073600+bytes([128])*1036800)
        args=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
        subprocess.run([*BASE,*args,'dist.yuv','-threads','1',*args,'ref.yuv','-filter_complex_threads','1',
            '-filter_complex','[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path=m.json:shortest=1:repeatlast=0:feature=name=float_ssim',
            '-threads','1','-f','null','-'],check=True,cwd=tmp)
        rows=json.loads((p/'m.json').read_text())['frames']
        assert [x['frameNum'] for x in rows]==list(range(n))
        return [[x['metrics'][key] if j>=0 else 0. for j,x in zip(indices,rows)] for key in ['vmaf','float_ssim']]
def timing(ticks,sizes,service):
    # Independent serial encoder and link servers. Only complete packets enter the FIFO.
    e=l=0.; arrivals=[]; complete=[]; timeline=np.arange(30)*1000/30
    for i,z,d in zip(ticks,sizes,service,strict=True):
        e=max(i*1000/30,e)+d
        l=max(e,l)+z*.01
        complete.append(e)
        arrivals.append(l)
    return complete,arrivals
def score_dir(p):
    if (p/'score.json').exists():return str(p)+' cached'
    t=time.time()
    m=json.loads((p/'encode.json').read_text())
    i=m['scene'];n=m['timeline'];h=m['height'];w=m['width'];r=m['fps']
    ticks=m['source_frames']; nr=len(ticks)
    assert sha(p/'stream.obu')==m['obu_sha256'] and sha(p/'stream.csv')==m['trace_sha256']
    rows=list(csv.DictReader((p/'stream.csv').open()))
    assert len(rows)==nr and [int(x['frame']) for x in rows]==list(range(nr))
    sizes=[int(x['bytes']) for x in rows]
    assert sum(sizes)==(p/'stream.obu').stat().st_size
    inp=[0]*n
    for j,z in zip(ticks,sizes):inp[j]=z
    win=[sum(inp[k-29:k+1]) for k in range(29,n)]
    live=m.get('live',False)
    native=8*sum(sizes)/1000/m['wall_s'] if live else .24*sum(sizes)/n
    origins=[k*1000/30 for k in range(n)]
    if live:
        capture=m['capture']['raw']
        zero=capture[0]['dequeue_ns']
        origins=[(f['dequeue_ns']-zero)/1e6 for f in capture]
        assert len(origins)==n and all(a<b for a,b in zip(origins,origins[1:]))
        stamps=[int(x['done_ns']) for x in rows]
        win=[sum(sizes[a+1:j+1]) for j,t in enumerate(stamps) for a in [bisect.bisect_right(stamps,t-10**9)-1]]
    # Normalize a unit error in the initial A logger from bit/s to kb/s.
    if abs(native*1000-m['kbps'])<1e-5:
        m['kbps']=native
        (p/'encode.json').write_text(json.dumps(m,indent=2))
    assert abs(native-m['kbps'])<1e-5
    rtl='cycles' in rows[0]
    service=[int(x['cycles'])*12e-6 if rtl else float(x['ready_ms']) for x in rows]
    if live:
        comp=[(x-zero)/1e6 for x in stamps]
        arr=[];prev=0
        for ready,z in zip(comp,sizes):
            prev=max(prev,ready)+z*.01
            arr.append(prev)
    else:
        comp,arr=timing(ticks,sizes,service)
    delay=[x-origins[k] for k,x in zip(ticks,arr)]
    frames=decode(p/'stream.obu',w,h)
    assert len(frames)==SIZE*nr
    assert decode(p/'stream.obu',w,h,'libaom-av1')==frames, p
    src,skip=Path(m['source']),m['start']
    with src.open('rb') as f:f.seek(SIZE*skip); ref=f.read(SIZE*n)
    assert len(ref)==SIZE*n
    pics=np.frombuffer(frames,dtype=np.uint8).reshape(nr,-1)
    immediate=[bisect.bisect_right(ticks,k)-1 for k in range(n)]
    applied={}; cols={}
    lookup=lambda idx: [ticks[j] if j>=0 else -1 for j in idx]
    trace=dict(selected=ticks,bytes=sizes,service_ms=service,packet_ms=comp,arrival_ms=arr,delay_ms=delay)
    for budget in [0,50,1000/30,2000/30]:
        indices=immediate if not budget else [min(immediate[k],bisect.bisect_right(arr,origins[k]+budget)-1) for k in range(n)]
        name= 'held' if not budget else 'd'+str(round(budget))
        shown=lookup(indices)
        trace[name+'_source']=shown
        if budget:
            cols.update({name+'_late':sum(d>budget for d in delay),name+'_blank':shown.count(-1),
                         name+'_unused':nr-len(set(shown)-{-1}),name+'_fresh':sum(k==j for k,j in enumerate(shown)),
                         name+'_repeats':sum(a==b and a>=0 for a,b in zip(shown,shown[1:]))})
        if budget not in (0,50):continue
        if tuple(indices) not in applied:applied[tuple(indices)]=metrics(ref,pics,indices)
        for field,data in zip(('vmaf','ssim'),applied[tuple(indices)]):
            trace[name+'_'+field]=data; cols[name+'_'+field]=mean(data)
            if not budget:cols['selected_'+field]=mean(data[j] for j in ticks)
    mid=n//2
    rec=pics[immediate]
    for j,k in enumerate(immediate):
        if k<0:
            rec[j,:2073600]=16
            rec[j,2073600:]=128
    vision=tasks(ref,rec,frames=[mid],steps=min(10,n-1-mid),psm=6 if i=='16' else 11)
    trace['tasks']=vision
    if not rtl:
        sl=slice(mid,mid+11)
        if trace['held_source'][sl]==trace['d50_source'][sl]:
            dvision=vision.copy()
        else:
            # This branch needs only the center window. Avoid duplicating the entire timeline.
            lookup={k:j for j,k in enumerate(ticks)}
            indices=[lookup.get(k,-1) for k in trace['d50_source'][sl]]
            delayed=pics[indices]
            for j,k in enumerate(indices):
                if k<0:
                    delayed[j,:2073600]=16
                    delayed[j,2073600:]=128
            dvision=tasks(ref,delayed,frames=[0],ref_start=mid,steps=len(indices)-1,psm=6 if i=='16' else 11)
        trace['deadline_tasks']=dvision
        assert all(dvision[key]==vision[key] for key in ('object_ref','track_ref','word_ref'))
        cols.update({'d50_'+k:v for k,v in dvision.items()})
    row=dict(arch=m['arch'],height=h,width=w,fps=r,scene=i,video=m['name'],frames=n,coded=nr,
        planned_skips=0 if live else n-nr,encode_skips=n-nr if live else 0,decoded=nr,decoder_drops=0,encoded_fps=m['wall_fps'] if live else nr*30/n,kbps=native,peak_kbps=max(win)*.008 if win else None,
        window_fail=sum(x>100000 for x in win),peak_bytes=max(sizes),over_picture=sum(x*r>100000 for x in sizes),
        service_ms=mean(service),p95_ms=float(np.percentile(service,95)),max_ms=max(service),receipt_fps=m['actual_fps'] if not rtl else nr*1000/sum(service),
        delay_p50=float(np.percentile(delay,50)),delay_p95=float(np.percentile(delay,95)),delay_max=max(delay),
        read_MBps=sum(int(x.get('read_bytes',0)) for x in rows)*(1/m["wall_s"] if live else 30/n)/1e6,
        write_MBps=sum(int(x.get('write_bytes',0)) for x in rows)*(1/m["wall_s"] if live else 30/n)/1e6,
        **cols,**vision,src_sha256=hashlib.sha256(ref).hexdigest(),deco_sha256=hashlib.sha256(frames).hexdigest(),stream_sha256=m['obu_sha256'])
    (p/'scores.json').write_text(json.dumps(trace,indent=1))
    (p/'score.json').write_text(json.dumps(row,indent=1))
    return f"{p.parent.name} {i} {native:.1f} kb/s {row['held_vmaf']:.2f} / {row['d50_vmaf']:.2f} VMAF {time.time()-t:.1f}s"
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--group',default='sim')
    ap.add_argument('-j',type=int,default=2)
    ap.add_argument('--wait-for',type=int,default=0)
    a=ap.parse_args()
    import multiprocessing as mp
    with ProcessPoolExecutor(a.j,mp_context=mp.get_context("spawn")) as exc:
        seen=set()
        while True:
            pending=sorted(set(x.parent for x in (E/a.group).glob('*/*/encode.json') if not x.with_name('score.json').exists())-seen)
            if pending:
                for msg in exc.map(score_dir,pending):print(msg,flush=True)
                seen.update(pending)
            elif len(list((E/a.group).glob('*/*/score.json')))>=a.wait_for:break
            else:time.sleep(5)
