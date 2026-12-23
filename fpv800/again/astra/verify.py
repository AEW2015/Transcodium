"""Replay a native key/inter pair through both requesters with transfer faults."""
import csv
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from stage import *
sys.path.insert(0,str(ROOT))
from next.link.shared import native, BYTES, W, H
from duel.common import run_frame,entry
from F import lpc7f
from H import lpc7h
from F.verify.check_last import validate
from D.fast.pack import Tiler
from functools import lru_cache

@lru_cache(maxsize=1)
def frames():
    raw=native('01',30)
    pol=entry('sol')
    tiler=Tiler(W,H)
    frames=[]
    for j in range(2):
        src=raw[j*BYTES:(j+1)*BYTES]
        fed,_=run_frame(pol,src)
        packed=tiler.pack(fed).raw
        assert packed==lpc7f.pack(fed,W,H)==lpc7h.pack(fed,W,H)
        assert packed[1792*640:]==b'\x80'*(len(packed)-1792*640)
        assert len(packed[:H2C])==H2C
        frames.append(packed)
    return frames

def check(case):
    arch,name=case
    mode=os.environ.get("SOL_MODE","")
    profile=HERE/(arch+("_p"+str(int(mode)) if mode else ""))
    if name=="before":
        assert not mode
        profile=HERE/(arch+"_before")
    nbytes=3133440 if name=="before" else H2C
    exe=profile/'Vprobe'
    assert digest(exe.read_bytes())==(profile/'binary.sha256').read_text().split()[0]
    mod=lpc7f if arch=='F' else lpc7h
    old=ROOT/'next/records'/f'pilot{arch}-g001c5q15-full'/f'{arch}-480p30'/'01'/'stream.csv'
    with old.open() as f:
        rows=list(csv.DictReader(f))[:2]
    indices={'pair':[0,1],'before':[0,1],'cold':[1],'reset_inter':[0,1],'BAD_PRIOR':[0,1]}.get(name,[0])
    env={k:v for k,v in os.environ.items() if k not in ('BAD_READBACK','BAD_PRIOR','OLD_SIZE')}
    if name in ('BAD_READBACK','BAD_PRIOR','OLD_SIZE'): env[name]='1'
    corrupt={'first_pad':384,'last_pad':1792*640-1,'guard_head':1792*640,'guard_tail':H2C-1}.get(name)
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        work=Path(tmp)
        cmd=[exe]
        paths=[]
        for j in indices:
            raw=bytearray(frames()[j][:nbytes])
            if corrupt is not None: raw[corrupt]^=1
            src=work/f'{j}.tiled'
            src.write_bytes(raw)
            dst=work/f'{j}.env'
            fid=int(rows[j]['frame_id'])
            assert fid==mod.frame_id((1<<48)|(5<<44)|(15<<40)|(1<<24)|j,W,H,30,key=(j==0))
            cmd.extend([src,dst,hex(fid),str(int(name=='reset_inter' and j==1))])
            paths.append((j,dst,fid))
        proc=subprocess.run(cmd,env=env,capture_output=True,text=True,timeout=120)
        trace=proc.stderr.strip().splitlines()
        result=dict(case=name,arch=arch,trace=trace,sol_mode=int(mode) if mode else None)
        print(arch,name,proc.returncode,trace[-1] if trace else proc.stdout,flush=True)
        if name in ('pair','before'):
            assert proc.returncode==0 and sum(l.startswith('PASS ') for l in trace)==2,trace
            packets=[];checks=[];refs=[];metrics=[]
            for j,dst,fid in paths:
                packet,chk=mod.parse_checked(dst.read_bytes(),fid)
                assert 0<len(packet)<=3333
                packets.append(packet);checks.append(chk)
                refs.append(Path(str(dst)+'.last'))
                assert refs[-1].stat().st_size==1792*272
                metrics.append(dict(frame=j,input_sha256=digest(frames()[j][:nbytes]),fid=hex(fid),
                    bytes=len(packet),last_check128=chk,compared_to_full_length_board=dict(
                    length_match=len(packet)==int(rows[j]['bytes']),last_match=chk==rows[j]['last_check128'])))
            stream=work/'stream.obu'
            stream.write_bytes(b''.join(packets))
            result['decode']=validate(stream,W,H,checks,reference=refs)
            result['frames']=metrics
            result['source_trace_sha256']=digest(old.read_bytes())
        else:
            dst=paths[-1][1]
            err=re.fullmatch(r'status error ticks=(\d+) reads=(\d+) returned=(\d+) writes=(\d+) status=([a-f0-9]+)', trace[-1])
            assert proc.returncode==1 and err and not dst.exists() and not Path(str(dst)+'.last').exists(),trace
            ticks,issued,returned,writes=map(int,err.groups()[:4])
            assert 0<=returned<=issued<=WORDS and 0<=writes<=122880
            if name=='OLD_SIZE':
                assert issued==returned==writes==0 and err.group(5)=='82',trace
            else:
                assert err.group(5)=='81',trace
            if name in ('cold','first_pad','reset_inter'): assert writes==0
            if name in ('guard_tail','guard_head','last_pad'): assert writes>0
            result['rejected']=True
        return result

if __name__=='__main__':
    assert __debug__
    frames()
    names=sys.argv[1:] or ['pair','OLD_SIZE','cold','first_pad','last_pad','guard_head','guard_tail','reset_inter','BAD_READBACK','BAD_PRIOR']
    cases=[(a,n) for n in names for a in ('F','H') if a=='H' or not n.startswith('BAD_')]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for r in pool.map(check,cases):
            dir_name=r['arch']+('_p'+str(r['sol_mode']) if r['sol_mode'] is not None else '')
            (HERE/dir_name/(r['case']+'.json')).write_text(json.dumps(r,indent=2)+'\n')
