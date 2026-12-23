"""Freeze reviewed bitstream, host path, filter, driver and trial list before engaging the bench."""
from shared import *
import argparse,re
def stage(a,prefix,mapping,route,modes,camera=None,complete=False):
    assert __debug__ and prefix.isalnum() and a in ('F','H')
    assert re.fullmatch('map_[a-z]+',mapping) and re.fullmatch('[a-z]+[0-9]+',route)
    assert route.startswith(mapping[4:])
    assert mapping=='map_mix'
    short=False
    assert not camera or camera in modes
    assert len(modes)==len(set(modes)) and all(code(k) for k in modes)
    path=ROOT/a/'build'/route
    image=digest(path/'routed.bit')
    if not short:assert image==read(ROOT/'next/link'/('price'+a+'.json'))['image']
    assert (path/'SHA256SUMS').read_text().strip()==image+'  routed.bit'
    assert not read(path/'audit.json')['issues']
    runner=BASE/('session'+a+'vector'+'.sh')
    subprocess.run(['bash','-n',runner],check=True)
    cad=N if short else ROOT/'next'
    files=[BASE/x for x in ('run.py','shared.py','stage_vector.py','flight.py','policy.py','filter.cpp','filter.so','limit.py','paced'+a+'.py')]
    files += [runner,N/'logs/sources.log',cad/'bench/audit.py',cad/'bench/cad.py',cad/'cad'/a/mapping[4:]/'candidate.json',path/'audit.json']
    files += [N/'sol/vector/filter-avx2.so',N/'sol/vector/filter.cpp',N/'sol/vector/equivalence.json']
    driver='47704A471F952A5A2167B2B'
    d=dict(a=a,prefix=prefix,route=str(path.relative_to(ROOT)),mapping=f'{a}/build/{mapping}',image=image,paced=True,
            lock=verify_lock(a),modes=modes,complete=complete,camera=camera,short=short,srcversion=driver,
            input_bytes=1150976 if short else 3133440,pinned={str(p.relative_to(ROOT)):digest(p) for p in files})
    r=BASE/f'{prefix}.json'
    if r.exists():assert read(r)==d
    else:save(r,d)
    checked(config(prefix))
    print(prefix,len(list(trials(d))),sum(i[2] for i in trials(d)),image)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('a','prefix','map','route'):p.add_argument(key)
    p.add_argument('modes',nargs='+');p.add_argument('--live');p.add_argument('--complete',action='store_true')
    x=p.parse_args()
    stage(x.a,x.prefix,x.map,x.route,x.modes,x.live,x.complete)
