"""Pin the code and board image before each reversible session."""
from shared import *
import argparse
def wrapper(a,custom):
    prior=ROOT/'duel'/('run'+a)/'session.sh'
    verify_lock(a)
    s=prior.read_text()
    s=s.replace('out=$PWD/evidence/session-duel$arch-',"""prefix=${1:?prefix}
[[ "$prefix" =~ ^[a-zA-Z0-9]+$ && $# -eq 1 ]]
out=$PWD/next/logs/session-$prefix-""")
    cmd=f'duel/run{a}/capture.py "$candidate" "$sha" "$@"'
    assert s.count(cmd)==2
    s=s.replace(cmd,'next/link/run.py "$candidate" "$sha" "$arch" "$out" "$prefix"')
    if custom:
        ref='review/audit.py' if a=='F' else 'G/audit.py'
        assert ref in s
        s=s.replace(ref,'next/bench/audit.py')
    return s
def paced(a):
    data=(ROOT/'duel'/('run'+a)/'capture.py').read_text()
    loop='            for j in range(len(selected)):\n                submit(mem[j*size:(j+1)*size],time.monotonic_ns())'
    assert data.count(loop)==1
    data=data.replace(loop,'''            first_ns=time.monotonic_ns()
            for j in range(len(selected)):
                target_ns=first_ns+(j*10**9)//rate
                wait_ns=target_ns-time.monotonic_ns()
                if wait_ns>0:time.sleep(wait_ns*1e-9)
                submit(mem[j*size:(j+1)*size],time.monotonic_ns())
                frames[-1]['scheduled_ns']=target_ns''')
    assert data.count('        done=time.monotonic_ns()')==1 and data.count('    def submit(raw,stamp,captured=None):')==1
    data=data.replace('    def submit(raw,stamp,captured=None):','''    from next.link.limit import PayloadCap
    release=PayloadCap()
    def submit(raw,stamp,captured=None):''')
    data=data.replace('        done=time.monotonic_ns()','''        produced=time.monotonic_ns()
        first_ns,head_bytes,done=release.emit(packet,output.write)''')
    assert data.count('        output.write(packet)')==1
    data=data.replace('        output.write(packet)','')
    data=data.replace('start_ns=stamp,done_ns=done','start_ns=stamp,produced_ns=produced,first_ns=first_ns,head_bytes=head_bytes,done_ns=done')
    path=BASE/('paced'+a+'.py')
    if path.exists():assert path.read_text()==data
    else:path.write_text(data)
    return path
def stage(a,prefix,custom,mapping,route,modes,camera,complete,scenes,pace=False):
    assert prefix.isalnum() and a in 'FH'
    assert custom or (mapping,route)==ROUTES[a][:2]
    path=ROOT/a/'build'/route
    image=digest(path/'routed.bit')
    assert (custom or image==ROUTES[a][2]) and (path/'SHA256SUMS').read_text().strip()==image+'  routed.bit'
    runner=BASE/('session'+a+('new' if custom else '')+'.sh')
    result=wrapper(a,custom)
    if runner.exists():assert runner.read_text()==result
    else:runner.write_text(result)
    subprocess.run(['bash','-n',runner],check=True)
    files=[BASE/x for x in ('run.py','shared.py','stage.py')]+[runner,N/'logs/sources.log']
    if custom:files.extend([N/'bench/audit.py',N/'bench/cad.py',N/'cad'/a/mapping[4:]/'candidate.json'])
    assert pace
    files.extend((paced(a),BASE/'limit.py'))
    assert not camera or camera in modes
    d=dict(a=a,prefix=prefix,route=str(path.relative_to(ROOT)),mapping=f'{a}/build/{mapping}',image=image,paced=pace,
            lock=verify_lock(a),modes=modes,complete=complete,camera=camera,custom=custom,
            pinned={str(p.relative_to(ROOT)):digest(p) for p in files})
    if scenes:d['scenes']=scenes
    r=BASE/f'{prefix}.json'
    if r.exists():assert read(r)==d
    else:save(r,d)
    checked(config(prefix))
    print(prefix,len(list(trials(d))),sum(i[2] for i in trials(d)),image)
if __name__=='__main__':
    if len(sys.argv)==1:
        for a in 'FH':
            stage(a,'pressure'+a,False,*ROUTES[a][:2],[tag(g,0) for g in (5,9,133,137)],None,False,None)
    else:
        p=argparse.ArgumentParser()
        for key in ('a','prefix','map','route'):p.add_argument(key)
        p.add_argument('modes',nargs='+');p.add_argument('--live');p.add_argument('--complete',action='store_true')
        p.add_argument('--custom',action='store_true');p.add_argument('--scenes',nargs='+')
        p.add_argument('--pace',action='store_true')
        arg=p.parse_args()
        stage(arg.a,arg.prefix,arg.custom,arg.map,arg.route,arg.modes,arg.live,arg.complete,arg.scenes,arg.pace)
