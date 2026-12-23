"""Freeze reviewed bitstream, host path, filter, driver and trial list before engaging the bench."""
from shared import *
import argparse,re
def stage(a,prefix,mapping,route,modes,camera=None,complete=False):
    assert __debug__ and prefix.isalnum() and a in ('F','H')
    assert re.fullmatch('map_[a-z]+',mapping) and re.fullmatch('[a-z]+[0-9]+',route)
    assert a=='H' and mapping=='map_credit' and route.startswith('credit')
    short=mapping!='map_mix'
    assert not camera or camera in modes
    assert len(modes)==len(set(modes)) and all(code(k) for k in modes)
    path=ROOT/a/'build'/route
    image=digest(path/'routed.bit')
    if not short:assert image==read(ROOT/'next/link'/('price'+a+'.json'))['image']
    assert (path/'SHA256SUMS').read_text().strip()==image+'  routed.bit'
    assert not read(path/'audit.json')['issues']
    runner=BASE/'sessionHcredit.sh'
    subprocess.run(['bash','-n',runner],check=True)
    cad=N if short else ROOT/'next'
    files=[BASE/x for x in ('run.py','shared.py','stage_credit.py','flight.py','policy.py','filter.cpp','filter.so','limit.py','paced'+a+'.py')]
    files += [runner,N/'logs/sources.log',N/'credit/audit.py',N/'credit/stage_credit.py',N/'astra/ready/stage.py',N/'astra/credit/stage.py',N/'astra/credit/verified.json',N/'results/credit_netlist.json',N/'astra/ready/verified.json',cad/'bench/cad.py',cad/'cad'/a/mapping[4:]/'candidate.json',path/'audit.json']
    driver='47704A471F952A5A2167B2B'
    if short:
        ko=N/'astra/driver/lpc7.ko'
        driver='CCD145D6D9E72C7E28D5C68'
        assert digest(ko)=='e7e5e578b302bcbcefa11eb5613a17e4de059ff0825264f7f325b71b03756ef3'
        files.extend([BASE/('submit'+a+'.py'),BASE/'load.sh',ko,N/'astra/driver/SHA256SUMS',N/'astra/transport.json'])
        subprocess.run(['bash','-n',BASE/'load.sh'],check=True)
        assert read(path/'audit.json')['again']['input_bytes']==1150976
        assert read(N/'astra/verified.json')['driver']['sha256']==digest(ko)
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
