"""Measure real SRAM runs. Reuse duel/scorecard.py with per-run receipts, mode IDs and native prefix checks."""
from shared import *
from policy import Gain
import tempfile,shutil,argparse,concurrent.futures as ft,multiprocessing as mp
from duel import scorecard as card
import radio_eval as ev
card.long_run=ev.long_run
from duel.meter import BASE as DEC
from E.bench.verify_extra import camera,expected_header,table
from E.bench.verify_lpddr import telemetry
from F.bench.key_policy import KeyPolicy
import numpy as np
card.E=ev.E=TMP
def video_frames(idx,n):
    src=source(idx)[0]
    args=[FF,'-hide_banner','-nostdin','-v','error','-threads','1','-filter_threads','1','-f','rawvideo',
        '-video_size','1920x1080','-pix_fmt','yuv420p','-framerate','30','-i',src,'-vf',
        'scale=854:480:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-']
    with subprocess.Popen(args,stdout=subprocess.PIPE) as proc:
        try:
            for j in range(n):
                data=proc.stdout.read(BYTES)
                assert len(data)==BYTES
                yield data
            assert not proc.stdout.read(1) and proc.wait()==0
        finally:
            if proc.poll() is None:proc.kill()
def audit(d,smoke=False):
    """Recompute submitted bytes, key cadence and gain. Reconstruct LAST offline from both independent decoders."""
    out=d/'audit.json'

    m=read(d/'encode.json')
    a=m['arch']; group=d.parent.parent.name
    rows=table(d/'stream.csv')
    from bisect import bisect_right
    ready=[int(r['done_ns']) for r in rows]
    packets=[int(r['bytes']) for r in rows]
    assert m['guard'] and ready==sorted(set(ready))
    assert all(int(r['ioctl_end_ns'])<=int(r['produced_ns'])<=int(r['done_ns']) for r in rows)
    assert all(sum(packets[bisect_right(ready,t-10**9):j+1])<=98000 for j,t in enumerate(ready))
    arrivals=[];volumes=[]
    for x in rows:
        head=int(x['head_bytes'])
        assert int(x['produced_ns'])<=int(x['first_ns'])<=int(x['done_ns'])
        assert 0<=head<int(x['bytes'])
        for t,z in [(int(x['first_ns']),head),(int(x['done_ns']),int(x['bytes'])-head)]:
            if z:
                arrivals.append(t);volumes.append(z)
                assert sum(volumes[bisect_right(arrivals,t-10**9):])<=98000
    assert arrivals==sorted(arrivals)
    key=KeyPolicy(period=period(m['entry']),auto_cut=True)
    x=m['entry']
    cfg=config(m['experiment'])
    receipt=N/'logs'/m['session']
    for name,expected in [('trial',m['image']),('rollback','0058ee7b9bfc811aa6d1dab2d18d9cd085d8281d392f8a3feaf1c09e1df202a9')]:
        rec=read(receipt/(name+'-receipt.json'))
        assert rec['sha256']==expected and rec['load_verified'] and rec['part']=='LFCPNX-100' and not rec['flash_programmed'] and rec['exit']==0
    assert m['round_lock']==read(receipt/'preflight.json')['config']==digest(BASE/(cfg['prefix']+'.json'))
    assert m['active_runner']==cfg['pinned']['pilot/bench/run.py']
    assert not smoke and d.relative_to(TMP)==folder(cfg,x,d.name)
    assert (x,d.name,m['timeline'],m['live']) in trials(cfg)
    gain=m['gain_code']
    assert (gain,(m['cost_code']<<4)|m['aq_code'])==code(x) and m['filter_id']==variant(x)
    if not smoke:
        assert m['policy_lock']==verify_lock(a)
        assert m['image']==cfg['image'] and m['period']==period(x) and m['net_kbps']==784 and m['auto_cut']
        assert m['runner']==(cfg['pinned']['pilot/bench/paced'+a+'.py'] if cfg['paced'] else digest(ROOT/'duel'/('run'+a)/'capture.py'))
        assert m['adapter']==digest(ROOT/a/('lpc7'+a.lower()+'.py'))
        assert m['tiler']==digest(ROOT/'D/fast/build/tiler.so')
        assert m['transfer']==digest(BASE/('submit'+a+'.py') if cfg['short'] else ROOT/a/'build/paired_submit.py')
        assert m['transport_bytes']==cfg['input_bytes'] and cfg['pinned']['pilot/bench/policy.py']==digest(BASE/'policy.py')
        assert digest(BASE/'filter.so')==cfg['pinned']['pilot/bench/filter.so']
    assert (W,H,30)==(m['width'],m['height'],m['fps'])
    assert (digest(d/'stream.csv'),digest(d/'stream.obu'))==(m['trace_sha256'],m['obu_sha256'])
    assert len(rows)==len(m['source_frames']) and len(rows)>0 and m['scene']==d.name
    stats=telemetry(rows,W,H) if a=='H' else {}
    if m['live']:
        src=camera(d,m,rows)
    else:
        assert m['source']==str(source(d.name)[0]) and m['start']==0 and list(range(m['timeline']))==m['source_frames']
        src=video_frames(d.name,m['timeline'])
    p=Gain(x)
    checks=[];keys=[];cuts=[]
    rawhash=sha256();fhash=sha256()
    ident=17 if m['live'] else int(d.name)
    uv_abs=[];uv_sq=[]
    args=[*DEC,'-c:v','libdav1d','-f','obu','-i',d/'stream.obu','-vf',f'crop={W}:{H}:0:0',
          '-fps_mode','passthrough','-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    with (d/'stream.obu').open('rb') as bits, subprocess.Popen(args,stdout=subprocess.PIPE) as proc:
        try:
            for i,(r,raw) in enumerate(zip(rows,src,strict=True)):
                k=key.select((W,H),raw)
                fed,_=run_frame(p,raw)
                fid=((1+32*k)<<56)|(gain<<48)|(p.select(k)<<40)|(ident<<24)|i
                if not smoke:
                    assert int(r['gain'])==gain and int(r['policy_ns'])>0
                    assert int(r['pack_start_ns'])-int(r['start_ns'])>=int(r['policy_ns'])
                    assert float(r['ready_ms'])==(int(r['done_ns'])-int(r['start_ns']))/1e6
                    assert fed[W*H:]==memoryview(raw).cast('B')[W*H:],(i,'chroma changed')
                assert int(r['frame_id'])==fid and int(r['frame'])==i and int(r['key'])==k
                assert (int(r['requests']),int(r['read_bytes']),int(r['write_bytes']),int(r['q']))==(1,0,0,160)
                n=int(r['bytes'])
                p.accept(n)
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
    check=import_module(a+'.verify.check_last')
    orig=check.Repack
    try:
        if cfg['mapping'].endswith('/map_finer'):
            from next.terra.strips import Strips
            assert digest(ROOT/'next/terra/strips.py')=='b77ee6b3fd77cda2033b627f3a465d981e91205ebacf24e54feee619a9918601'
            check.Repack=Strips
        result=check.validate(d/'stream.obu',W,H,checks)
    finally:check.Repack=orig
    assert m['obu_sha256']==result['obu_sha256']
    if a=='H':assert result['last_bytes']==stats['written_bytes']==stats['verified_bytes']
    result.update(stats,keys=keys,cuts=cuts,uv_abs=uv_abs,uv_sq=uv_sq,submitted=fhash.hexdigest(),raw=rawhash.hexdigest())
    if not smoke:out.write_text(json.dumps(result))
    return f"{d.relative_to(TMP)} {len(rows)} verified {len(keys)} keys UV MAE {sum(uv_abs)/(len(rows)*W*H/2):.4f}"


def grade(d):
    m=read(d/'encode.json')
    from score import timing
    ev.timing=timing
    if m.get('paced'):
        rows=table(d/'stream.csv')
        zero=int(rows[0]['scheduled_ns'])
        assert all(int(r['scheduled_ns'])==zero+j*10**9//30 and int(r['start_ns'])>=int(r['scheduled_ns']) for j,r in enumerate(rows))
        def actual(ticks,sizes,service):
            ends=[(int(r['done_ns'])-zero)/1e6 for r in rows]
            delivered=[];link=0.
            for t,z,x in zip(ends,sizes,rows,strict=True):
                head=int(x['head_bytes'])
                if head:link=max((int(x['first_ns'])-zero)/1e6,link)+head/98
                link=max(t,link)+(z-head)/98
                delivered.append(link)
            return ends,delivered
        ev.timing=actual
    n=m['timeline']
    if Path(m['source']).stat().st_size==n*SIZE:
        msg=card.grade(d)
        if not m['live']:card.taskscan(d)
        return msg
    assert not m['live'] and m['start']==0 and n in (270,90)
    with tempfile.TemporaryDirectory(dir='/dev/shm') as tmp:
        t=Path(tmp)
        p=t/'ref'
        for f in ('stream.csv','stream.obu'):(t/f).symlink_to(d/f)
        with open(m['source'],'rb') as src,p.open('xb') as ref:
            for k in range(n):assert ref.write(src.read(SIZE))==SIZE
        m['source']=str(p)
        save(t/'encode.json',m)
        old=card.E
        try:
            card.E=t.parent
            msg=card.grade(t)
        finally:card.E=old
        for f in ('scores.json','score.json'):shutil.copy(t/f,d/f)
        save(d/'quality.json',{k:digest(d/k) for k in read(t/'quality.json')})
        return msg.replace(t.name,str(d.relative_to(TMP)))
def retire(d,dest):
    assert d.resolve()==d and TMP in d.parents and not d.is_symlink()
    keep=read(dest/'verified.json')
    assert set(f.name for f in d.iterdir())==set(keep)|{'stream.obu'}
    assert all(digest(d/k)==digest(dest/k)==h for k,h in keep.items())
    assert digest(d/'stream.obu')==read(dest/'encode.json')['obu_sha256']
    for f in d.iterdir():f.unlink()
    d.rmdir()
def work(rel):
    d=TMP/rel
    dest=N/'records'/rel
    if (dest/'verified.json').exists():
        for f,h in read(dest/'verified.json').items():assert digest(dest/f)==h
        return 'cached '+str(rel)
    audit(d)
    native.cache_clear()
    message=grade(d)
    m=read(d/'encode.json')
    cfg=config(m['experiment'])
    if cfg['complete']:
        receiver=d/'receiver.json'
        partial=d/'receiver.pending'
        if not receiver.exists():
            if partial.exists() and partial.is_file() and not partial.is_symlink():partial.unlink()
            subprocess.run([sys.executable,'-B',N/'astra/score.py',d,'--output',partial,'--tasks','--control'],check=True)
            partial.replace(receiver)
        result=read(receiver)
        assert {'copy','filter','current','track'}==set(result['elapsed_ns'])
        assert result['obu_sha256']==m['obu_sha256']
        for k,h in result['source_receipts'].items():assert digest(d/k)==h
        if cfg['complete'] and not m['live']:assert 'holdout' in result
    for f,h in read(d/'quality.json').items():assert digest(d/f)==h
    dest.mkdir(parents=True,exist_ok=True)
    keep={}
    for f in d.iterdir():
        if f.suffix in ('.json','.csv'):
            keep[f.name]=digest(f)
            shutil.copyfile(f,dest/f.name)
            assert keep[f.name]==digest(dest/f.name)
        else:assert f.name in ('live.i420','stream.obu')
    assert {'stream.csv','encode.json','audit.json','score.json','scores.json','quality.json'}<=keep.keys()
    save(dest/'verified.json',keep)
    if not cfg['complete'] and m['entry'] in ('g001c5q15k90a','g001c5q15k60j'):
        return 'calibration '+message
    assert d.resolve()==d and TMP in d.parents
    for f in d.iterdir():f.unlink()
    d.rmdir()
    return message
if __name__=='__main__':
    assert __debug__
    ap=argparse.ArgumentParser()
    ap.add_argument('prefix',nargs='+')
    ap.add_argument('-j',type=int,default=2)
    ap.add_argument('--scenes',nargs='+')
    ap.add_argument('--one',action='store_true')
    x=ap.parse_args()
    ram()
    paths=[]
    for prefix in x.prefix:
        cfg=config(prefix)
        for label,i,n,live in trials(cfg):
            if not x.scenes or i in x.scenes:paths.append(folder(cfg,label,i))
    assert paths
    if x.one:print(work(paths[0]))
    else:
        with ft.ProcessPoolExecutor(x.j,mp_context=mp.get_context('spawn')) as pool:
            for f in ft.as_completed([pool.submit(work,r) for r in paths]):print(f.result(),flush=True)
        print('PASS',len(paths))
