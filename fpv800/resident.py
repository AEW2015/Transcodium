"""Capture an independently tagged control. No programming, no driver changes."""
import sys,os,csv,json,hashlib,fcntl,subprocess,time,datetime
from contextlib import ExitStack, closing
from pathlib import Path
import numpy as np
H=Path.home()
C=H/'Transcodium-Lattice-AV1-AV2/loadouts/lattice-av1-av2/bench/certuspro'
Q=C/'pcie_av1/build/av1-prototypes/quad'
U=H/'Videos/certuspro-suite/unique'
sys.path.insert(0,str(Q))
import bench_quad as b
def run(out, n=60, suite=30):
    route=Q/'r7s8'
    assert __debug__ and os.uname().nodename=='geto'
    out.mkdir(parents=True,exist_ok=False)
    with (H/'.cache/lattice-camera/camera.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        digest=b.require_image(route)
        dev=Path('/sys/bus/pci/devices/0000:07:00.0')
        assert (dev/'driver').resolve().name=='lpc7' and (dev/'current_link_width').read_text().strip()=='4' and (dev/'current_link_speed').read_text().startswith('8.0 GT/s')
        assert (Path('/sys/module/lpc7/refcnt').read_text().strip()=='0')
        assert Path(b.camera).resolve()==Path('/dev/video0')
        subprocess.run(['sha256sum','--check',b.proof.parent/'driver.sha256'],check=True)
        for i in [17]+list(range(1,17)):
            name='cam' if i==17 else '%02d'%i
            d=out/name
            d.mkdir()
            with ExitStack() as stack:
                use=stack.enter_context
                if i==17:
                    source=use(closing(b.open_cn2(b.camera)))
                    file=use((d/'input.i420').open('xb'))
                else:
                    file=use((U/'raw'/f'{name}.i420').open('rb'))
                hw=use(b.lpc.Device())
                hw.reset_session()
                streams=[use((d/f'{cap}M.obu').open('xb')) for cap in (20,10,5,2)]
                trace=[]
                for j in range(n if i==17 else suite):
                    if i==17:
                        frame=source()
                        raw=frame.pop('raw')
                        file.write(raw)
                    else:
                        raw=file.read(3110400)
                        frame=dict(dequeue_ns=time.monotonic_ns())
                    buf,_=b.convert_frame(raw,'visible')
                    fid=(i<<32)+j
                    envelope,m=hw.transfer(fid,buf)
                    finish=time.monotonic_ns()
                    assert m['frame_id']==fid and m['status']==2 and m['h2c_words']==783360 and m['c2h_words']==131072,m
                    packets=b.packets(envelope,fid)
                    assert [bool(x) for x in packets]==[j%k==0 for k in (1,1,3,6)]
                    for f,p in zip(streams,packets): f.write(p)
                    trace.append(dict(input=frame,driver=m,index=j,native_bytes=list(map(len,packets)),done_ns=finish,parsed_ns=time.monotonic_ns()))
                stats=dict(image=digest,mode='resident r7s8 reference only',time=datetime.datetime.now().astimezone().isoformat(),count=len(trace),
                    dma_ms=np.percentile([t['driver']['dma_ns']/1e6 for t in trace],[50,95,100]).tolist(),
                    raw_to_packet_ms=np.percentile([(t['parsed_ns']-t['input']['dequeue_ns'])/1e6 for t in trace],[50,95,100]).tolist(),
                    fps=(len(trace)-1)*1e9/(trace[-1]['parsed_ns']-trace[0]['parsed_ns']),
                    kbps=(np.sum([t['native_bytes'] for t in trace],axis=0)*.24/len(trace)).tolist())
                if i==17:
                    a,c=[x['input'] for x in (trace[0],trace[-1])]
                    stats.update(incomplete=source.incomplete,source_fps=(c['frame_id']-a['frame_id'])*a['hz']/(c['ticks']-a['ticks']),
                        gaps=c['frame_id']-a['frame_id']+1-len(trace))
                (d/'trace.json').write_text(json.dumps(trace,indent=2))
                (d/'summary.json').write_text(json.dumps(stats,indent=2))
                print(name,stats,flush=True)
        assert b.require_image(route)==digest
if __name__=='__main__':run(Path(sys.argv[1]),120,30)
