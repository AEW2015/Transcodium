"""Compare native F/H requests, packets, and LAST across pad geometries."""
from stage import *
import os,sys,re,tempfile,subprocess,csv,ctypes
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0,str(ROOT))
from next.link.shared import native, BYTES, W, H
from duel.common import run_frame, entry
from F import lpc7f
from H import lpc7h
from F.verify.check_last import validate as validate_decode
from improve.astra.pack import Tiler
from D.fast.pack import Tiler as Prior
EDGE=sys.argv[1]=='edge' if len(sys.argv)>1 else False
if EDGE:
    sys.path.insert(0,str(ROOT/'again/bench'))
    from policy import Gain

@lru_cache(maxsize=1)
def frames():
    raw=native('01',30)
    pol=Gain('g001c5q15e') if EDGE else entry('sol')
    prior=Prior(W,H)
    tilers={pad:Tiler(W,H,pad) for pad in (0,32,64)}
    result={pad:[] for pad in tilers}
    for j in range(2):
        fed,_=run_frame(pol,raw[j*BYTES:(j+1)*BYTES])
        base=prior.pack(fed).raw
        assert base==lpc7f.pack(fed,W,H)==lpc7h.pack(fed,W,H)
        for pad,t in tilers.items():
            g=layout(pad)
            old=b''.join(base[i:i+g.stride] for i in range(0,1792*640,640))+b'\x80'*4096
            buf=t.pack(fed)
            assert ctypes.sizeof(buf)==g.h2c and buf.raw==old
            result[pad].append(buf.raw)
    return result

def check(case):
    tag,name=case
    arch=tag[0]
    pad=int(tag[1:].split('_')[0])
    g=layout(pad)
    profile=HERE/tag
    exe=profile/'Vprobe'
    assert digest(exe.read_bytes())==(profile/'binary.sha256').read_text().split()[0]
    mod=lpc7f if arch=='F' else lpc7h
    reference=ROOT/'again/astra'/(arch+'_p6')/'pair.json'
    assert digest(reference.read_bytes())==dict(F='daf9ae03e9fa245f3df2db55ef9495425fdb9534902469a140346c1f77906c80',H='1f20a9419cf585d6dd6ac9e7abfd8d138208049be2d3f4b0bbc95c9ad1e09538')[arch]
    expected=json.loads(reference.read_text())
    indices={'pair':[0,1],'cold':[1],'reset_inter':[0,1],'BAD_PRIOR':[0,1]}.get(name,[0])
    flags=('BAD_READBACK','BAD_PRIOR','OLD_SIZE','PREVIOUS_SIZE')
    env={k:v for k,v in os.environ.items() if k not in flags}
    if name in flags:env[name]='1'
    corrupt={'first_pad':384,'last_pad':1792*g.stride-1,'guard_head':1792*g.stride,'guard_tail':g.h2c-1}.get(name)
    if not pad:assert name not in ('first_pad','last_pad')
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        work=Path(tmp)
        cmd=[exe]
        paths=[]
        for j in indices:
            raw=bytearray(frames()[pad][j])
            if corrupt is not None:raw[corrupt]^=1
            src=work/f'{j}.tiled'
            src.write_bytes(raw)
            dst=work/f'{j}.env'
            fid=mod.frame_id((1<<48)|(5<<44)|(15<<40)|(1<<24)|j,W,H,30,key=(j==0))
            assert hex(fid)==expected['frames'][j]['fid']
            cmd.extend([src,dst,hex(fid),str(int(name=='reset_inter' and j==1))])
            paths.append((j,dst,fid))
        proc=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=120)
        trace=proc.stderr.strip().splitlines()
        long_moves=[l for l in trace if l.startswith('LONG ')]
        trace=[l for l in trace if not l.startswith('LONG ')]
        result=dict(case=name,arch=arch,pad=pad,trace=trace,sol_mode=6)
        if tag.endswith('_sol'):
            result['long_motion']={str(k):sum(l.startswith(f'LONG {k} ') for l in long_moves) for k in (9,10)}
        print(tag,name,proc.returncode,trace[-1] if trace else proc.stdout,flush=True)
        if name=='pair':
            assert proc.returncode==0 and sum(l.startswith('PASS ') for l in trace)==2,trace
            packets=[];checks=[];refs=[];metrics=[]
            for j,dst,fid in paths:
                packet,chk=mod.parse_checked(dst.read_bytes(),fid)
                assert 0<len(packet)<=3333
                packets.append(packet);checks.append(chk)
                refs.append(Path(str(dst)+'.last'))
                assert refs[-1].stat().st_size==1792*272
                metrics.append(dict(frame=j,input_sha256=digest(frames()[pad][j]),fid=hex(fid),
                    bytes=len(packet),last_check128=chk))
            stream=work/'stream.obu'
            stream.write_bytes(b''.join(packets))
            result['decode']=validate_decode(stream,W,H,checks,reference=refs)
            result['frames']=metrics
            result['cycles']=[int(x.split()[3]) for x in trace if x.startswith('PASS ')]
            result['equal_prior']=result['decode']==expected['decode'] and all(
                m['bytes']==b['bytes'] and m['last_check128']==b['last_check128'] for m,b in zip(metrics,expected['frames']))
            print(tag,result['cycles'],result['equal_prior'],result['decode']['obu_sha256'],flush=True)
            if EDGE:
                old=ROOT/'again/records'/('focus'+arch+'-g001c5q15e-full')/(arch+'-480p30')/'01/stream.csv'
                with old.open() as f:
                    rows=list(csv.DictReader(f))[:2]
                result['edge']=True
                result['matched_board']=[int(row['bytes'])==m['bytes'] and row['last_check128']==m['last_check128']
                                          for row,m in zip(rows,metrics)]
            elif pad==64 and '_' not in tag:
                assert result['equal_prior']
                assert trace==expected['trace']
        else:
            dst=paths[-1][1]
            err=re.fullmatch(r'status error ticks=(\d+) reads=(\d+) returned=(\d+) writes=(\d+) status=([a-f0-9]+)', trace[-1])
            assert proc.returncode==1 and err and not dst.exists() and not Path(str(dst)+'.last').exists(),trace
            ticks,issued,returned,writes=map(int,err.groups()[:4])
            assert 0<=returned<=issued<=g.words and 0<=writes<=122880
            if name in ('OLD_SIZE','PREVIOUS_SIZE'):
                assert issued==returned==writes==0 and err.group(5)=='82',trace
            else:
                assert err.group(5)=='81',trace
            if name in ('cold','first_pad','reset_inter'): assert writes==0
            if name in ('guard_tail','guard_head','last_pad'): assert writes>0
            result['rejected']=True
        (profile/(('edge' if EDGE else name)+'.json')).write_text(json.dumps(result,indent=2)+'\n')
        return result

if __name__=='__main__':
    assert __debug__
    frames()
    cases=[]
    for tag in sys.argv[2:]:
        pad=int(tag[1:].split('_')[0])
        names=['pair'] if sys.argv[1] in ('pair','edge') else ['OLD_SIZE','cold','guard_head','guard_tail','reset_inter']
        if sys.argv[1]=='faults':
            if pad!=64:names+=['PREVIOUS_SIZE']
            if pad:names+=['first_pad','last_pad']
            if tag.startswith('H'):names+=['BAD_READBACK','BAD_PRIOR']
        cases.extend((tag,n) for n in names)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(check,cases))
