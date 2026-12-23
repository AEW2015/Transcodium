"""Bind synthesis, routed netlist and SRAM image to the exact matching P6 driver and host configuration."""
from shared import *
import argparse,re
def stage(a,prefix,tag,route,modes,complete=False,live=None):
    assert __debug__ and a in 'FH' and prefix.isalnum() and len(modes)==len(set(modes))
    assert re.fullmatch('[a-z]+',tag) and re.fullmatch(tag+'[a-z]*[0-9]+',route)
    assert all(code(k) for k in modes) and (live is None or live in modes)
    src=ROOT/'again/bench'/('focus'+a+'.json')
    old=read(src)
    for k,h in old['pinned'].items():assert digest(ROOT/k)==h,k
    assert tag in ('stretch','radio')
    parent=N if tag=='radio' else ROOT/'improve'
    candidate=parent/'cad'/a/tag/'candidate.json'
    d=read(candidate)
    assert d['arch']==a and d['motion'] and d['pad']==64 and d['H2C']==old['input_bytes']==1150976
    path=ROOT/a/'build'/route
    mapping=path.parent/('map_'+tag)
    for key in ['dma_bench_wide.sv','lpc7_encode.sv']:
        assert digest(mapping/'inputs'/key)==digest(ROOT/old['mapping']/'inputs'/key)
    before=(ROOT/old['mapping']/'inputs/ingress_pair.sv').read_text()
    if tag=='radio':
        before=before.replace("budget<=16'd3269; step_q12<=16'd7163;","budget<=16'd3186; step_q12<=16'd7163;")
    assert (mapping/'inputs/ingress_pair.sv').read_text()==before
    image=digest(path/'routed.bit')
    assert (path/'SHA256SUMS').read_text().strip()==image+'  routed.bit'
    check=read(path/'audit.json')
    assert Path(check['route']['path']).resolve()==path.resolve()
    for name in ('routed.bit','routed.udb','routed.twr','par.log','drc.log'):
        assert check['route']['hashes'][name]==digest(path/name)
    assert not check['issues'] and check['again']['candidate']==digest(candidate)
    assert check['again']['map']==digest(mapping/'inputs.sha256') and check['again']['check']==digest(parent/'bench/audit.py')
    assert (path/'routed.twr').read_text().count('Timing Errors: 0 endpoints')==3
    script=BASE/('session'+a+tag+'.sh')
    subprocess.run(['bash','-n',script],check=True)
    assert digest(BASE/'flight.py') in script.read_text()
    fs=[BASE/k for k in ('run.py','shared.py','stage_design.py','policy.py','flight.py','limit.py','filter.cpp','filter.so','paced'+a+'.py','submit'+a+'.py','audit.py','cad.py')]
    fs+=[script,src,N/'logs/sources.log',ROOT/'again/sol/vector/filter-avx2.so',candidate,path/'audit.json',mapping/'inputs.sha256']
    fs.extend(parent/k for k in d['pins'])
    fs.extend([N/'terra/filter.so',N/'terra/oracle.so',N/'terra/filter.cpp'])
    if not complete:old['scenes']=['01','02']
    old['payload_kbps']=784
    old.update(prefix=prefix,complete=complete,camera=live,modes=modes,route=str(path.relative_to(ROOT)),mapping=str(mapping.relative_to(ROOT)),image=image)
    old['pinned'].update({str(f.relative_to(ROOT)):digest(f) for f in fs})
    dest=BASE/(prefix+'.json')
    if dest.exists():assert read(dest)==old
    else:save(dest,old)
    checked(config(prefix))
    print(prefix,len(list(trials(old))),sum(n for _,_,n,_ in trials(old)),image)
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for key in ('a','prefix','tag','route'):p.add_argument(key)
    p.add_argument('modes',nargs='+');p.add_argument('--complete',action='store_true');p.add_argument('--live')
    stage(**vars(p.parse_args()))
