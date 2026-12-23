"""Existing signed images. Lock reviewed parent and the candidate host path."""
from shared import *
import argparse
def stage(a,prefix,modes,complete=False,live=None):
    assert __debug__ and a in 'FH' and prefix.isalnum() and len(modes)==len(set(modes))
    assert all(code(k) for k in modes) and (live is None or live in modes)
    src=ROOT/'again/bench'/('focus'+a+'.json')
    d=read(src)
    assert d['image']==digest(ROOT/d['route']/'routed.bit')
    for k,h in d['pinned'].items():assert digest(ROOT/k)==h,k
    script=BASE/('sessionFshort.sh' if a=='F' else 'sessionHready.sh')
    subprocess.run(['bash','-n',script],check=True)
    assert digest(BASE/'flight.py') in script.read_text()
    fs=[BASE/k for k in ('run.py','shared.py','stage.py','policy.py','flight.py','limit.py','filter.cpp','filter.so','paced'+a+'.py','submit'+a+'.py')]
    fs+=[script,src,N/'logs/sources.log',ROOT/'again/sol/vector/filter-avx2.so']
    d.update(prefix=prefix,complete=complete,camera=live,modes=modes)
    d['pinned'].update({str(f.relative_to(ROOT)):digest(f) for f in fs})
    path=BASE/(prefix+'.json')
    if path.exists():assert read(path)==d
    else:save(path,d)
    checked(config(prefix))
    print(prefix,len(list(trials(d))),sum(n for _,_,n,_ in trials(d)),d['image'])
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('a',choices=['F','H']);p.add_argument('prefix');p.add_argument('modes',nargs='+')
    p.add_argument('--complete',action='store_true');p.add_argument('--live')
    stage(**vars(p.parse_args()))
