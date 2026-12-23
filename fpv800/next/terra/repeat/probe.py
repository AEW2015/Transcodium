"""Reproduce a source or AXI timing perturbation with the signed H application RTL."""
from pathlib import Path
import csv,json,os,sys,hashlib,tempfile,subprocess
from hashlib import sha256
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(ROOT))
os.environ.update(OPENBLAS_NUM_THREADS='1',OMP_NUM_THREADS='1',OMP_THREAD_LIMIT='1')
from H import lpc7h
from H.verify.check_last import validate,CODECS
from duel.sol.policy import Policy
W,H=854,480
FRAME=W*H*3//2
BIN=HERE/'work/obj/Vfast'
FF=Path(sys.executable).with_name('ffmpeg')
def digest(data):return sha256(data).hexdigest()
def rows(path):
    with path.open() as f:return list(csv.DictReader(f))
def write(path,rows):
    with path.open('w') as f:
        wr=csv.DictWriter(f,fieldnames=rows[0].keys());wr.writeheader();wr.writerows(rows)
def prepare(d,scene,n):
    orig=Path.home()/f'Videos/certuspro-suite/unique/raw/{scene}.i420'
    with orig.open('rb') as f:
        raw=subprocess.check_output([FF,'-hide_banner','-nostdin','-v','error','-threads','1','-filter_threads','1',
        '-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i','pipe:0',
        '-vf','scale=854:480:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-'],stdin=f)
    assert len(raw)==FRAME*n
    pre=Policy(W,H)
    cmd=[BIN];meta=[];ids=[]
    for i in range(n):
        source=raw[i*FRAME:(i+1)*FRAME];fed,_=pre.apply(source)
        fid=lpc7h.frame_id((1<<48)|(5<<44)|(15<<40)|(int(scene)<<24)|i,W,H,30,i==0)
        tiled=lpc7h.pack(fed,W,H)
        assert len(tiled)==3133440
        ip=d/f'{i}.tiled';ip.write_bytes(tiled)
        cmd.extend([ip,d/f'{i}.env',hex(fid),'0'])
        meta.append(dict(scene=scene,frame=i,frame_id=fid,native_sha256=digest(source),filtered_sha256=digest(fed),tiled_sha256=digest(tiled)))
        ids.append(fid)
    return cmd,meta,ids
def run(d,entry,cmd,meta,ids,**opts):
    env={k:v for k,v in os.environ.items() if k not in ('AXI_GAP','AXI_SEED','HOST_CYCLE','HOST_PERIOD','HOST_PHASE','HOST_GAP')}
    env.update({k:str(v)for k,v in opts.items()})
    sim=subprocess.run(cmd,cwd=d,capture_output=True,text=True,env=env,timeout=90)
    if sim.returncode:raise RuntimeError(sim.stderr)
    out=[];checks=[];refs=[];sequence=[];lines=iter(sim.stderr.splitlines())
    stream=d/'stream.obu'
    with stream.open('wb')as f:
        for i,fid in enumerate(ids):
            pkt,check=lpc7h.parse_checked((d/f'{i}.env').read_bytes(),fid)
            f.write(pkt)
            checks.append(check);ref=d/f'{i}.env.last';refs.append(ref)
            records=ref.read_bytes();assert len(records)==487424
            r=dict(case=entry,**meta[i],bytes=len(pkt),check128=check,obu_sha256=digest(pkt),last_sha256=digest(records))
            for label in ('AXI','PASS'):
                t,h,*rest=next(lines).split()
                assert t==label and int(h,16)==fid
                r.update({k:int(v)for k,v in zip(rest[::2],rest[1::2])})
            assert r['written']==r['verified']==15232 and r['prior']==(0 if i==0 else 15232)
            assert r['generation']==i+1 and r['bytes']<=3333
            trace=rows(d/f'{i}.env.csv');assert len(trace)==1792
            target=0
            for j,q in enumerate(trace):
                assert int(q['block'])==j
                assert int(q['hint'])==(15 if int(q['actual'])>=3269 else int(q['pressure']))
                assert int(q['pressure'])==min(max(int(q['excess'])//65536,0),14)
                assert int(q['target'])==target
                target+=9216 if 128<=int(q['x'])<768 and 128<=int(q['y'])<384 else 6023
            r['source_wait']=sum(int(row['source_wait'])for row in trace)
            r['trace_sha256']=digest((d/f'{i}.env.csv').read_bytes())
            sequence.append((trace,records))
            out.append(r)
    assert not list(lines)
    proof=validate(stream,W,H,checks,reference=refs)
    print(entry,[(x['bytes'],x['check128'][:10],x['source_wait'],x['write_stalls'])for x in out],flush=True)
    return out,sequence,dict(case=entry,controls=opts,**proof)
