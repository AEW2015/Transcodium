"""Check exact staged inputs, the module's instruction delta and retained simulation records."""
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
import driver
from stage import HERE,H2C,WORDS,C2H,PACKETS,AFTER,BASE,MIX,DMA,INGRESS,digest,validate
from prepare import prepare,SOL

def read(path): return json.loads(path.read_text())
def sha(path): return digest(path.read_bytes())
def cmd(*args): return subprocess.check_output(args,text=True).strip()

def module():
    folder=HERE/'driver'
    a=driver.SOURCE/'lpc7.ko'
    b=folder/'lpc7.ko'
    assert sha(a)==driver.BASE['lpc7.ko'] and sha(b)=='e7e5e578b302bcbcefa11eb5613a17e4de059ff0825264f7f325b71b03756ef3'
    with TemporaryDirectory(dir=HERE,prefix='driver.') as tmp:
        d=Path(tmp)
        driver.stage(d)
        assert all(sha(folder/n)==sha(d/n) for n in ('inputs.json','lpc7.patch'))
    version=lambda p:cmd('modinfo','-F','srcversion',p)
    assert version(a)=='47704A471F952A5A2167B2B' and version(b)=='CCD145D6D9E72C7E28D5C68'
    assert cmd('modinfo','-F','vermagic',a)==cmd('modinfo','-F','vermagic',b)
    delta=[]
    left,right=[cmd('objdump','-dr',p).splitlines()[1:] for p in (a,b)]
    for old,new in zip(left,right,strict=True):
        if old==new: continue
        x,y=old.split('\t'),new.split('\t')
        assert x[0]==y[0] and len(x)==len(y)==3
        delta.append([x[-1],y[-1]])
    assert len(delta)==3
    for (old,new),before,after in zip(delta,[3133440,3133440,783360],[H2C,H2C,WORDS]):
        assert old.replace(hex(before),hex(after))==new
    return dict(sha256=sha(b),srcversion=version(b),stock=version(a),
                vermagic=cmd('modinfo','-F','vermagic',b),instruction_changes=delta)

def monitor(arch,mode=None,before=False):
    folder=HERE/(arch+('_before' if before else f'_p{mode}' if mode is not None else ''))
    with TemporaryDirectory(dir=HERE,prefix='sim.') as tmp:
        path=Path(tmp)
        prepare(path,arch,before=before,mode=mode)
        expected={item.name:sha(item) for item in path.iterdir()}
    recorded={s.split()[1]:s.split()[0] for s in (folder/'inputs.sha256').read_text().splitlines()}
    assert expected==recorded
    binary=(folder/'binary.sha256').read_text().split()[0]
    if (folder/'Vprobe').exists(): assert sha(folder/'Vprobe')==binary
    return recorded,binary

def collect(arch,mode):
    folder=HERE/(arch if mode is None else f'{arch}_p{mode}')
    recorded,binary=monitor(arch,mode)
    before,old_binary=monitor(arch,before=True)
    modified={n for n in before if before[n]!=recorded[n]}
    assert set(recorded)==set(before)
    assert modified=={DMA,INGRESS,'requester.cpp'}|({'last_stream.sv'} if mode is not None else set())
    assert all(recorded[n]==h for n,h in AFTER[arch].items())
    old=read(HERE/arch/'before.json')
    trial=read(folder/'pair.json')
    if mode is None:
        assert old['decode']==trial['decode']
        for frame in trial['frames']: assert all(frame['compared_to_full_length_board'].values())
    for result in (old,trial):
        assert result['decode']['pictures']==2 and result['decode']['last_bytes']==2*1792*272
        assert all(0<r['bytes']<=3333 for r in result['frames'])
    def cycles(r):
        passes=[row for row in r['trace'] if row.startswith('PASS ')]
        assert len(passes)==2
        for row in passes:
            assert int(row.split()[5])>0 and int(row.split()[7])>0
            assert row.endswith('prefix_beats 61440')
        return [int(row.split()[3]) for row in passes]
    a,b=cycles(old),cycles(trial)
    faults=['OLD_SIZE','cold','first_pad','last_pad','guard_head','guard_tail','reset_inter']
    if arch=='H': faults+=['BAD_READBACK','BAD_PRIOR']
    for name in faults:
        fault=read(folder/(name+'.json'))
        assert fault['rejected'] and fault['arch']==arch and fault.get('sol_mode')==mode
        trace=fault['trace'][-1]
        assert trace.startswith('status error ') and trace.endswith('status=82' if name=='OLD_SIZE' else 'status=81')
        if name=='OLD_SIZE': assert 'reads=0 returned=0 writes=0' in trace
        if name=='guard_tail': assert f'reads={WORDS} returned={WORDS} writes=122880' in trace
    return dict(policy=mode,inputs=sha(folder/'inputs.sha256'),binary_sha256=binary,old_binary_sha256=old_binary,
        stream_rtl=recorded['last_stream.sv'],obu_sha256=trial['decode']['obu_sha256'],
        before_cycles=a,short_cycles=b,save_ms=[(i-j)/250000 for i,j in zip(a,b)],
        obu_bytes=[r['bytes'] for r in trial['frames']],rejections=faults)

def main():
    assert __debug__
    base=dict(driver=module(),h2c_bytes=H2C,h2c_packets=PACKETS,c2h_bytes=C2H,
              test='Bando frame indices 0 and 1, native 854x480p30, g001c5q15, no device',runs={})
    assert H2C==1150976 and C2H==524288
    for arch in BASE: validate(MIX/arch/'mix/rtl',arch)
    modes=[None]+sorted(int(p.name.split('_p')[1]) for p in HERE.glob('F_p*') if (p/'pair.json').is_file())
    for mode in modes:
        group={a:collect(a,mode) for a in 'FH'}
        assert group['F']['obu_sha256']==group['H']['obu_sha256']
        name='short' if mode is None else f'P{mode}'
        if mode is not None: group['sol_stage']=SOL
        base['runs'][name]=group
    (HERE/'verified.json').write_text(json.dumps(base,indent=2)+'\n')
    print('Verified',list(base['runs']))

if __name__=='__main__': main()
