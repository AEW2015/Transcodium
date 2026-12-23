"""Offline comparison of unchanged checks on real simulated LPC7 returns and a stub driver."""
from response import *
from host import MODS, CLOCK, stats, reader
import ctypes as ct, tempfile, subprocess, random, os, sys, time
from types import ModuleType, SimpleNamespace
from next.link.shared import native,BYTES,W,H
from duel.common import run_frame,entry
import lpc7
N=lpc7.ENVELOPE_BYTES
assert __debug__

def fixture(a):
    mod=MODS[a]
    model=HERE/(a+'64')
    exe=model/'Vprobe'
    assert digest(exe.read_bytes())==(model/'binary.sha256').read_text().split()[0]
    old=json.loads((model/'pair.json').read_text())
    raw=native('01',30)
    policy=entry('sol')
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        cmd=[exe]
        tests=[]
        for i,f in enumerate(old['frames']):
            native_frame=bytes(run_frame(policy,raw[BYTES*i:BYTES*(i+1)])[0])
            packed=mod.pack(native_frame,W,H)
            src=Path(tmp)/f'in{i}'
            src.write_bytes(packed[:1150976])
            assert digest(src.read_bytes())==f['input_sha256']
            dest=Path(tmp)/f'env{i}'
            cmd.extend((src,dest,f['fid'],'0'))
            tests.append((int(f['fid'],16),native_frame,packed,dest))
        p=subprocess.run(cmd,check=True,capture_output=True,text=True,timeout=120)
        assert p.stderr.strip().splitlines()==old['trace']
        tests=[(fid,frame,packed,dest.read_bytes()) for fid,frame,packed,dest in tests]
        assert digest(b''.join(mod.parse_checked(env,fid)[0] for fid,_,_,env in tests))==old['decode']['obu_sha256']
        return tests

def compare(a):
    mod=MODS[a]
    tests=fixture(a)
    table={v[0]:v[1:] for v in tests}
    verify=True
    delay=0
    fault=None
    def stub(fd,op,req,mutable):
        assert fd==-1 and op==lpc7.LPC7_FRAME and mutable
        ip,op,fid,*rest=lpc7.FRAME.unpack(req)
        assert not any(rest)
        src,packed,env=table[fid]
        if verify:
            assert ct.string_at(ip,lpc7.FRAME_BYTES)==packed
            assert ct.string_at(op,N)==bytes(N)
        if delay:time.sleep(delay)
        ct.memmove(op,env,N)
        fields=[ip,op,fid,100,2,0,287744,131072]
        if fault!=None:fields[fault]^=1
        lpc7.FRAME.pack_into(req,0,*fields)
        return 0
    obj={}
    for key,code in [('stock',original(a)),('fresh',revised(a))]:
        m=ModuleType('_mock_submission_'+key)
        exec(compile(code,key+'.py','exec'),m.__dict__)
        m.fcntl=SimpleNamespace(ioctl=stub)
        assert m.mod==mod
        obj[key]=m.Direct(W,H)
        saved=[]
        for fid,frame,packed,env in tests:
            sub=obj[key].submit(-1,frame,fid)
            assert sub.envelope==env
            assert mod.parse_checked(sub.envelope,fid)==mod.parse_checked(env,fid)
            if a=='H':assert reader._completion(sub,None)==fid
            for prior,body in saved:
                assert prior.envelope==body and prior.envelope is not sub.envelope
            saved.append((sub,env))
        for fault in (0,1,2,4,6,7):
            try:obj[key].submit(-1,frame,fid)
            except ValueError as e:assert str(e)=='bad LPC7 completion'
            else:raise AssertionError(('accepted',fault))
        fault=None
    verify=False
    results={'frames':len(tests),'completion_checks_per_method':6}
    rng=random.Random(941)
    for label,delay,n in [('hot',0,800),('delayed',.005,300)]:
        post={k:[] for k in obj}
        before={k:[] for k in obj}
        prior={k:None for k in obj}
        for i in range(-16,n):
            order=list(obj)
            rng.shuffle(order)
            fid,frame,_,env=tests[0 if i%90==0 else 1]
            outputs=[]
            for key in order:
                t=CLOCK()
                sub=obj[key].submit(-1,frame,fid)
                prior[key]=sub
                if sub.c2h_words!=131072:raise RuntimeError('unexpected transfer length')
                result=mod.parse_checked(sub.envelope,fid)
                stop=CLOCK()
                outputs.append(result)
                if i>=0:
                    post[key].append(stop-sub.ioctl_return_ns)
                    before[key].append(sub.ioctl_start_ns-t)
            assert outputs[0]==outputs[1]
        results[label]={k:dict(n=n,post=stats(post[k]),pre=stats(before[k]),
            aggregate=stats([x+y for x,y in zip(post[k],before[k])])) for k in obj}
        print(a,label,results[label],flush=True)
    return results
if __name__=='__main__':
    results={a:compare(a) for a in MODS}
    (HERE/'direct.json').write_text(json.dumps(results,indent=2)+'\n')
