"""Record the two routed A seeds and requester verification from actual reports."""
import json, hashlib, re, subprocess, sys
from pathlib import Path

here=Path(__file__).resolve().parent
def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
def route(seed, name):
    run=here/'build'/name
    command=[sys.executable,'-B',str(here.parent/'review/audit.py'),str(run),'--map',str(here/'build/map')]
    if not (run/'routed.bit').exists(): command+=['--before-drc']
    result=subprocess.run(command,capture_output=True,check=False)
    d=json.loads(result.stdout)
    if 'route' not in d or 'hashes' not in d['route']:
        raise ValueError(d['issues'])
    if result.returncode: assert d['issues']==['Timing failed for setup_hot'] and seed==8
    par=(run/'par.log').read_text()
    if (run/'recovered.log').exists():
        assert digest(run/'par.log')==digest(run/'recovered.log')
    attrs={'seed':seed,'report':name,'issues':d['issues'],'scope':d['scope'],
           'utilization':d['map']['resources'],'input_hash':d['map']['manifest_sha256'],
           'map_udb_sha256':d['map']['map_udb_sha256'],'STA':d['route']['corners'],
           'coverage':d['route']['constraint_coverage_pct'],
           'uncovered_terminals':d['route']['connections']['uncovered_physical_terminals'],
           'hashes':d['route']['hashes']}
    attrs['slices']=int(re.findall(r'^ +SLICE +(\d+)/39936',par,re.M)[-1])
    return attrs

if __name__=='__main__':
    dma=(here/'build/dma.log').read_text()
    faults=(here/'build/faults.log').read_text()
    ids=re.findall(r'PASS frame (\w+) cycles (\d+) reordered (\d+) stalls (\d+)',dma)
    obs=re.findall(r'PASS build/dma/(\d+) (\S+) (\d+) bytes, OBU parity (\w+)',dma)
    assert len(ids)==len(obs)==9 and len(faults.splitlines())==4
    records=[]
    for i,((fid,t,r,s),(n,mode,size,sha)) in enumerate(zip(ids,obs)):
        assert int(n)==i and digest(here/f'build/dma/{i}.obu')==sha
        records.append(dict(mode=mode,id_hex=fid,dma_cycles=int(t),requester_ms=int(t)/250000,
                             reorders=int(r),stalls=int(s),obu_bytes=int(size),obu_sha256=sha))
    out={'routes':[route(5,'route'),route(8,'route8')],'requester_runs':records,
         'faults':faults.splitlines(),'fault_scope':'Stopped on error status bit before publishing a valid record.'}
    (here/'experiments/implementation.json').write_text(json.dumps(out,indent=2)+'\n')
