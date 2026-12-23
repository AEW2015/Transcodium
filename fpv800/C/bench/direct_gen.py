"""Build a camera-only runner from the RAM retest, preserving the measured original."""
from pathlib import Path
C=Path(__file__).resolve().parents[1]
s=(C/'build/ram_capture.py').read_text()
def edit(before,after):
    global s
    assert s.count(before)==1,before
    s=s.replace(before,after)
edit('confirmC-ram','confirmC-direct')
edit("from sweep import E,","from C.bench.direct_submit import Direct\nfrom sweep import E,")
edit("    frames=[]","    direct=Direct(w,h)\n    frames=[]")
edit("        payload=mod.pack(raw,w,h)\n        sub=send_lpc7(fd,payload,fid,split=False)","        sub=direct.submit(fd,raw,fid)")
edit("""                def get():
                    frame=reader()
                    captured.append({k:frame[k] for k in ('frame_id','ticks','hz','dequeue_ns')})
                    full.write(frame['raw'])
                    captured[-1]['stored_ns']=time.monotonic_ns()
                    return frame""","""                pending=None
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
                    return frame""")
edit("native=prep(bytes(frame['raw'])) if t.fast else convert(frame['raw'],w,h)","native=direct.resize(frame['raw'])")
edit("                record.update(raw_log=", """                save_pending()
                record['host']='reusable tiler'
                record['tiler_sha256']=sha(ROOT/'C/fast/build/tiler.so')
                record.update(raw_log=""")
edit("        verify_inputs(run)","""        verify_inputs(run)
        with source('cam')[0].open('rb') as fp:
            frame=np.frombuffer(fp.read(SIZE),np.uint8)
            for w,h in mod.SHAPES:
                ctx=Direct(w,h)
                native=ctx.resize(frame)
                assert native==convert(frame,w,h)
                assert ctx.tiler.pack(native).raw==mod.pack(native,w,h)""")
(C/'build/direct_capture.py').write_text(s)
session=(C/'build/ram_session.sh').read_text().replace('ram_capture.py','direct_capture.py').replace('session-ram$arch-','session-direct$arch-')
(C/'build/direct_session.sh').write_text(session)
