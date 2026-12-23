"""Matched, source-clock VMAF, VMAF NEG and SSIM. Never use a filtered reference."""
from pathlib import Path
import os,sys,csv,subprocess,tempfile,time,json,argparse,concurrent.futures as ft,multiprocessing as mp
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
for v in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS'):os.environ[v]='1'
from duel.common import *
from duel.meter import decode_memmap, measure_stream, BASE
from C.bench.evaluate import long_run,recompute
from E.bench.verify_extra import video,camera,expected_header,table
from E.bench.verify_lpddr import telemetry
from F.bench.key_policy import KeyPolicy
from statistics import mean
import numpy as np

def grade(d,smoke=False):
    start=time.monotonic()
    m=read(d/'encode.json')
    if not smoke and (d/'quality.json').exists():
        assert all((d/p).exists() for p in ('scores.json','score.json'))
        return 'cached '+str(d)
    if m['live']:recompute(d)
    sinks=[]
    def cb(*args):
        pics,both=decode_memmap(*args)
        sinks.append(pics)
        return pics,both
    with tempfile.TemporaryDirectory(dir=ROOT/'work') as folder:
        t=Path(folder)
        for p in ('stream.obu','stream.csv','encode.json'):(t/p).symlink_to(d/p)
        long_run(t,cb,measure_stream)
        r,tr=read(t/'score.json'),read(t/'scores.json')
        if smoke:
            old=read(d/'scores.json')
            for k in ('held_vmaf','held_ssim','d50_vmaf','d50_ssim'):
                assert max(abs(float(v)-float(w)) for v,w in zip(old[k],tr[k],strict=True))<1e-5,k
        pics,=sinks
        for k,metric in [('held_neg',pics.initial_neg),('d50_neg',pics.neg)]:
            assert len(metric)==m['timeline']
            tr[k]=metric;r[k]=mean(metric)
        if not smoke:
            (d/'scores.json').write_text(json.dumps(tr))
            (d/'score.json').write_text(json.dumps(r))
            (d/'quality.json').write_text(json.dumps({k:digest(d/k) for k in ('encode.json','stream.obu','stream.csv','score.json','scores.json')}))
    return f"{d.relative_to(E)} {m['timeline']} VMAF {r['d50_vmaf']:.4f} NEG {r['d50_neg']:.4f} SSIM {r['d50_ssim']:.5f} {time.monotonic()-start:.2f}s"

def audit(d,smoke=False):
    """Recompute submitted bytes, key cadence and gain. Reconstruct LAST offline from both independent decoders."""
    out=d/'audit.json'
    if out.exists() and not smoke:return 'cached '+str(d)
    m=read(d/'encode.json')
    a=m['arch']; group=d.parent.parent.name
    rows=table(d/'stream.csv')
    key=KeyPolicy(period=90,auto_cut=True)
    x='control' if smoke else m['entry']
    if not smoke:
        assert group==name(a,x,m['live']) and m['policy_lock']==verify_lock(a)
        assert m['image']==ROUTES[a][2] and m['period']==90 and m['auto_cut']
        assert m['runner']==digest(HERE/('run'+a)/'capture.py')
        assert m['adapter']==digest(ROOT/a/('lpc7'+a.lower()+'.py'))
        assert m['tiler']==digest(ROOT/'D/fast/build/tiler.so')
        assert m['transfer']==digest(ROOT/a/'build/paired_submit.py')
    assert (W,H,30)==(m['width'],m['height'],m['fps'])
    assert (digest(d/'stream.csv'),digest(d/'stream.obu'))==(m['trace_sha256'],m['obu_sha256'])
    assert len(rows)==len(m['source_frames']) and len(rows)>0 and m['scene']==d.name
    stats=telemetry(rows,W,H) if a=='H' else {}
    src=camera(d,m,rows) if m['live'] else video(m,rows,group)
    p=entry(x)
    checks=[];keys=[];cuts=[]
    rawhash=sha256();fhash=sha256()
    ident=17 if m['live'] else int(d.name)
    uv_abs=[];uv_sq=[]
    args=[*BASE,'-c:v','libdav1d','-f','obu','-i',d/'stream.obu','-vf',f'crop={W}:{H}:0:0',
          '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    with (d/'stream.obu').open('rb') as bits, subprocess.Popen(args,stdout=subprocess.PIPE) as proc:
        try:
            for i,(r,raw) in enumerate(zip(rows,src,strict=True)):
                k=key.select((W,H),raw)
                fed,gain=run_frame(p,raw)
                fid=((1+32*k)<<56)|(gain<<48)|(ident<<24)|i
                if not smoke:
                    assert int(r['gain'])==gain and int(r['policy_ns'])>0
                    assert int(r['pack_start_ns'])-int(r['start_ns'])>=int(r['policy_ns'])
                    assert float(r['ready_ms'])==(int(r['done_ns'])-int(r['start_ns']))/1e6
                    assert fed[W*H:]==memoryview(raw).cast('B')[W*H:],(i,'chroma changed')
                assert int(r['frame_id'])==fid and int(r['frame'])==i and int(r['key'])==k
                assert (int(r['requests']),int(r['read_bytes']),int(r['write_bytes']),int(r['q']))==(1,0,0,160)
                n=int(r['bytes'])
                payload=bits.read(n)
                assert len(payload)==n and payload.startswith(expected_header(n,W,H,k))
                rawhash.update(raw);fhash.update(fed)
                if k:keys.append(i)
                if key.reason=='cut':cuts.append(i)
                key.accept((W,H),k)
                checks.append(r['last_check128'])
                rec=proc.stdout.read(BYTES)
                assert len(rec)==BYTES
                def uv(b):return np.frombuffer(b,np.uint8,offset=W*H)
                error=np.subtract(uv(raw),uv(rec),dtype=np.int16)
                uv_abs.append(int(np.abs(error).sum()))
                uv_sq.append(int(np.square(error,dtype=np.int32).sum()))
            assert not bits.read(1) and not proc.stdout.read(1) and proc.wait()==0
        finally:
            if proc.poll() is None:proc.kill()
    assert m['native_sha256']==rawhash.hexdigest()
    if not smoke:assert keys==m['keys'] and fhash.hexdigest()==m['submitted_sha256']
    validate=import_module(a+'.verify.check_last').validate
    result=validate(d/'stream.obu',W,H,checks)
    assert m['obu_sha256']==result['obu_sha256']
    if a=='H':assert result['last_bytes']==stats['written_bytes']==stats['verified_bytes']
    result.update(stats,keys=keys,cuts=cuts,uv_abs=uv_abs,uv_sq=uv_sq,submitted=fhash.hexdigest(),raw=rawhash.hexdigest())
    if not smoke:out.write_text(json.dumps(result))
    return f"{d.relative_to(E)} {len(rows)} verified {len(keys)} keys UV MAE {sum(uv_abs)/(len(rows)*W*H/2):.4f}"

def taskscan(d):
    from E.bench.scan import scan
    if (d/'windows.json').exists():return 'cached '+str(d)
    data=scan(d)
    (d/'windows.json').write_text(json.dumps(data))
    return str(d.relative_to(E))+' 10 windows'

def run(command,a,j):
    if command=='smoke':
        for letter in a:
            d=E/('board'+letter+'-refresh-full')/(letter+'-480p30')/'02'
            print(audit(d,True),flush=True)
            print(grade(d,True),flush=True)
        return
    items=[]
    for letter in a:
        groups=[name(letter,x) for x in (*AGENTS,'control')]
        if command!='tasks':groups.append(name(letter,PEERS[letter][0],True))
        for group in groups:
            cases=sorted((E/group).glob('*/*/encode.json'))
            assert len(cases)==(1 if 'live' in group else 16)
            items.extend(c.parent for c in cases)
    start=time.monotonic()
    print(command,len(items),j,flush=True)
    with ft.ProcessPoolExecutor(max_workers=j,mp_context=mp.get_context('spawn')) as pool:
        jobs=[pool.submit(dict(score=grade,verify=audit,tasks=taskscan)[command],d) for d in sorted(items,key=lambda d:d.name)]
        for job in ft.as_completed(jobs):print(job.result(),flush=True)
    print('PASS',time.monotonic()-start,flush=True)

if __name__=='__main__':
    assert __debug__
    ap=argparse.ArgumentParser()
    ap.add_argument('mode',choices=['score','verify','tasks','smoke'])
    ap.add_argument('-a',default='FH')
    ap.add_argument('-j',type=int,default=4)
    args=ap.parse_args()
    run(args.mode,args.a,args.j)
