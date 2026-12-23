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
    s=s.replace(cmd,'next/bench/run.py "$candidate" "$sha" "$arch" "$out" "$prefix"')
    if custom:
        ref='review/audit.py' if a=='F' else 'G/audit.py'
        assert ref in s
        s=s.replace(ref,'next/bench/audit.py')
    return s
def stage(a,prefix,custom,mapping,route,modes,camera,complete,scenes):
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
    if custom:files.append(BASE/'audit.py')
    d=dict(a=a,prefix=prefix,route=str(path.relative_to(ROOT)),mapping=f'{a}/build/{mapping}',image=image,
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
        arg=p.parse_args()
        stage(arg.a,arg.prefix,arg.custom,arg.map,arg.route,arg.modes,arg.live,arg.complete,arg.scenes)
