"""Create isolated host-only derivatives from reviewed preflight and capture code.
No device access. Never edit the archived runners, images or previous sessions.
"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.common import *
PINS={
'F':('2b59110d65881aa6b22b332a610fbb0798a4d4bb11833645b887b84b48910961','c44c5b225d71244af13c9027c61ed4bb194d84fdb24756bf97510e34f16b31b4'),
'H':('28beb60b611458d40d639b0881ffcd98212dcb56ac62a1a6fb49ffdb7fe7d501','16650dee3628b43beb7d1efab76c40568da1dffb785896e6f318ed3d24fe1b81')}
def change(s,old,new,n=1):
    assert s.count(old)==n,(old,s.count(old))
    return s.replace(old,new)
def build(a):
    dest=HERE/('run'+a)
    dest.mkdir(exist_ok=True)
    pre,cap=(ROOT/a/'build'/('cadence_'+s) for s in ('session.sh','capture.py'))
    assert (digest(pre),digest(cap))==PINS[a]
    wrapper=change(pre.read_text(),'session-paired$arch','session-duel$arch')
    wrapper=change(wrapper,f'{a}/build/cadence_capture.py',f'duel/run{a}/capture.py',2)
    (dest/'session.sh').write_text(wrapper)
    s=cap.read_text()
    s=s[:s.index('def trials(')]+'''from duel.common import PEERS,ROUTES,entry,run_frame,name,verify_lock
ARCH='''+repr(a)+'''
def trials(full=False):
    own,rival=PEERS[ARCH]
    yield Trial(name(ARCH,own,True),'cam',480,30,960,True,True)
    if full:
        for i,r in enumerate(SUITE):
            # Full factorial test. Rotate all six permutations to vary run order.
            order=((own,rival,'control'),('control',rival,own),(rival,own,'control'),
                   ('control',own,rival),(own,'control',rival),(rival,'control',own))[i%6]
            for kind in order:
                yield Trial(name(ARCH,kind),r['id'],480,30,int(r['frames']))

'''+s[s.index(f'from {a}.bench.key_policy'):]
    s=change(s,f"detect=t.group in ('board{a}-refresh-full','board{a}-live90')",'''detect=True
    which=t.group.split('-')[1] if t.group!='mock' else 'control'
    contestant=entry(which)
    submitted=hashlib.sha256()''')
    s=change(s,'        fid=mod.frame_id(','''        tick=time.monotonic_ns()
        filtered,gain=run_frame(contestant,raw)
        if t.group=='mock':gain=0
        policy_ns=time.monotonic_ns()-tick
        fid=mod.frame_id(''')
    s=change(s,'sub=direct.submit(fd,raw,fid)','sub=direct.submit(fd,filtered,fid)')
    s=change(s,'        native_hash.update(raw)','''        native_hash.update(raw)
        submitted.update(filtered)''')
    s=change(s,'pack_start_ns=packed_start,cpu_ns=cpu_ns','gain=gain,policy_ns=policy_ns,pack_start_ns=packed_start,cpu_ns=cpu_ns')
    s=change(s,"sha(Path(__file__).with_name('paired_submit.py'))",f"sha(ROOT/'{a}/build/paired_submit.py')")
    s=change(s,"    stats['gain_code']=gain","""    stats['gain_code']=frames[0]['gain'] if len({v['gain'] for v in frames})==1 else None
    stats.update(entry=which,submitted_sha256=submitted.hexdigest(),
                 policy_lock=verify_lock(ARCH) if t.group!='mock' else None)""")
    s=s[:s.index('    run=list(trials(')]+'''    assert a.full and not a.variants and not a.only_full
    assert a.route.resolve()==ROOT/ARCH/'build'/ROUTES[ARCH][1] and a.digest==ROUTES[ARCH][2]
    verify_lock(ARCH)
    run=list(trials(True))
    assert len(run)==49 and len(set(t.target for t in run))==49
    if a.preflight:
        import shutil
        assert shutil.disk_usage(ROOT).free>24*1024**3 and int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])>8*1024**2
'''+s[s.index('        receipt=json.loads'):]
    s=change(s,'        verify_inputs(run)','''        verify_inputs(run)
        for policy in PEERS[ARCH]:
            run_frame(entry(policy),bytes([128])*(854*480*3//2))''')
    compile(s,str(dest/'capture.py'),'exec')
    (dest/'capture.py').write_text(s)
    print(a, digest(dest/'capture.py'), digest(dest/'session.sh'))
if __name__=='__main__':
    for a in 'FH':build(a)
