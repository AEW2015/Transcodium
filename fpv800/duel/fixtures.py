"""Offline LPC7 test. Fake replies only validate transport, never quality."""
import sys,ctypes as ct,json,struct,tempfile,contextlib,time
from pathlib import Path
from unittest.mock import patch
from statistics import median
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.common import *
from E.bench.verify_extra import table, expected_header
from C.bench.full import SUITE
from types import SimpleNamespace

def run(a,pol):
    app=import_module(f'duel.run{a}.capture')
    target=app.Trial(name(a,pol),'02',H,30,30)
    native=memoryview(target.native.read_bytes())
    assert len(native)==30*BYTES
    fixture=E/('rtlF-mv9' if a=='F' else 'rtlH-shared-mv9')/f'{a}-480p30'/'02'
    rows=table(fixture/'stream.csv')
    previous=read(fixture/'encode.json')
    assert previous['native_sha256']==sha256(native).hexdigest()
    assert previous['obu_sha256']==digest(fixture/'stream.obu')
    assert previous['trace_sha256']==digest(fixture/'stream.csv')
    packets=(fixture/'stream.obu').read_bytes()
    baseline=entry(pol)
    counter=offset=0
    sent=sha256()
    def ioctl(fd,cmd,request=None,mutable=None):
        nonlocal counter,offset
        assert fd==9265
        if cmd==app.lpc7.LPC7_RESET:return 0
        assert cmd==app.lpc7.LPC7_FRAME and mutable
        ip,op,fid,*tail=app.lpc7.FRAME.unpack(request)
        i=counter;counter+=1
        r=rows[i];key=int(r['key'])
        fed,gain=run_frame(baseline,native[i*BYTES:(i+1)*BYTES])
        sent.update(fed)
        assert not any(tail) and fid==((key<<61)|(1<<56)|(gain<<48)|(2<<24)|i)
        assert ct.string_at(ip,3133440)==app.mod.pack(fed,W,H)
        n=int(r['bytes'])
        pkt=packets[offset:offset+n];offset+=n
        header=expected_header(n,W,H,key)
        assert pkt.startswith(header)
        tile=pkt[len(header):]
        env=bytearray(app.mod.C2H)
        start=app.mod.PREFIX
        env[start:start+len(tile)]=tile
        end=start+32+((len(tile)+7)//8)*8
        env[end-32:end-16]=int(r['last_check128'],16).to_bytes(16,'little')
        struct.pack_into('<QHBBI',env,end-16,fid,len(tile),key,160,0x43383030)
        struct.pack_into('<IIQ',env,len(env)-16,0x37525043,end,0)
        ct.memmove(op,bytes(env),len(env))
        app.lpc7.FRAME.pack_into(request,0,ip,op,fid,1,2,0,783360,131072)
        return 0
    def snapshot(fd,sub,previous):
        assert fd==9265 and previous==(counter-1 or None)
        fid=app.ddr_reader._completion(sub,previous)
        words={0:0x3743504c,9:16,1:2,14:0,12:fid&0xffffffff,13:fid>>32}
        for index,k in enumerate(('generation','prior','written','verified','replies','max_latency','read_wait','write_wait'),32):
            words[index]=int(rows[counter-1][k])
        return app.ddr_reader.t._sample(words.__getitem__,fid,previous)
    with tempfile.TemporaryDirectory(dir=HERE) as t,contextlib.ExitStack() as stack:
        for owner,name_,stub in [(app,'E',Path(t)),(app.fcntl,'ioctl',ioctl),
                    (app,'input_record',lambda trial:previous),(app,'verify_lock',lambda arch:'fixture')]:
            stack.enter_context(patch.object(owner,name_,stub))
        if a=='H':stack.enter_context(patch.object(app.ddr_reader,'snapshot',snapshot))
        last=app.execute(9265,target,'offline fixture',None)
        assert last==(30 if a=='H' else None)
        meta=read(target.target/'encode.json')
        assert counter==30 and meta['keys']==[0] and meta['native_sha256']==previous['native_sha256']
        assert meta['submitted_sha256']==sent.hexdigest()
        assert (target.target/'stream.obu').read_bytes()==packets
        return dict(policy=pol,submissions=counter,submitted_sha256=sent.hexdigest())

def check(a,final):
    app=import_module(f'duel.run{a}.capture')
    plan=list(app.trials(True))
    assert len(set(t.target for t in plan))==len(plan)==49
    assert sum(t.n for t in plan)==45510
    assert not any(t.target.exists() for t in plan)
    for t in plan[1:]:
        assert app.input_record(t)['frames']==str(t.n)
    tests=[run(a,which) for which in (['control',*PEERS[a]] if final else ['control'])]
    if not final:return
    files=[HERE/'stage.py',HERE/'common.py',HERE/'fixtures.py',HERE/f'run{a}/session.sh',HERE/f'run{a}/capture.py',
           ROOT/'D/fast/build/tiler.so',ROOT/'D/fast/pack.py',ROOT/a/f'lpc7{a.lower()}.py',ROOT/'B/encode.py',
           ROOT/a/'bench/key_policy.py',ROOT/a/'build/paired_submit.py',ROOT/'B/build/camera_area.so',
           ROOT/'C/results/inputs.csv',ROOT/'reports/manifest.csv']
    if a=='H':files.append(ROOT/'E/adapter/reader.py')
    record=dict(arch=a,image=ROUTES[a][2],files={str(p.relative_to(ROOT)):digest(p) for p in files},
        policies=policy_files(),tests=tests,scope='Stub replies only. Native inputs, gains and all DMA payload bytes checked.',status='PASS')
    (HERE/f'run{a}/lock.json').write_text(json.dumps(record,indent=2)+'\n')
    verify_lock(a)

if __name__=='__main__':
    assert __debug__
    for a in 'FH':check(a,'--final' in sys.argv)
    print('PASS', 'final entries' if '--final' in sys.argv else 'controls only')
