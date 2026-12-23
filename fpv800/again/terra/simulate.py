"""Run the existing H g1c5aq15 CDEF model and import both decoder proofs.
Only compact metrics are kept. Local scratch .obu files support receiver tuning."""
from pathlib import Path
import sys,os,subprocess,hashlib,json,argparse
from concurrent.futures import ThreadPoolExecutor
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OLD=ROOT/'next/terra'
sys.path.insert(0,str(OLD))
import experiment
from stage import one
def adapt():
    # Reuse the checked harness, decoder comparisons and AV1 syntax unmodified.
    # Preset 0 provides the unfiltered control, including its original frame header.
    src=(OLD/'experiment.py').read_text()
    src=one(src,'payload=cdef_packet(payload,r[\'key\'],preset)','if preset:payload=cdef_packet(payload,r[\'key\'],preset)')
    src=one(src,"        proof=validate(d/'stream.obu',W,H,checks,reference=ref)","""        proof=validate(d/'stream.obu',W,H,checks,reference=ref)
        scratch=HERE/'build'/'streams'
        scratch.mkdir(exist_ok=True)
        (scratch/(p.name+'.obu')).write_bytes((d/'stream.obu').read_bytes())
        if n==90 and not preset and idx in ('01','02'):
            old=HERE.parents[1]/'next/terra/results'/f'mix-5-{idx}-90-g1-aq15/results.json'
            prev=json.loads(old.read_text())
            assert all(proof[k]==prev[k] for k in ('obu_sha256','decoded_sha256'))
        """)
    src=one(src,"(p/'simulation.log').write_text(sim.stderr+sim.stdout)",'pass')
    ns=dict(__name__='simulate_h',__file__=str(HERE/'simulate.py'))
    exec(compile(src,'experiment.py','exec'),ns)
    assert ns['HERE']==HERE
    return ns['run']
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--scenes',nargs='+',default=['01','02'])
    parser.add_argument('--presets',nargs='+',type=int,default=[0,51])
    parser.add_argument('-n',type=int,default=90)
    parser.add_argument('-j',type=int,choices=(1,2,3),default=2)
    a=parser.parse_args()
    assert __debug__ and set(os.sched_getaffinity(0))<={6,7,14}
    assert all(1<=int(i)<=16 and i==f'{int(i):02}' for i in a.scenes)
    assert 2<=a.n<=90
    run=adapt()
    with ThreadPoolExecutor(max_workers=a.j) as pool:
        list(pool.map(run,[('mixcdef',i,a.n,5,15,p,1)for p in a.presets for i in a.scenes]))
