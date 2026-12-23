"""Stage a frozen next-generation build without modifying a prior release."""
import sys,re,json,shutil
from pathlib import Path
from hashlib import sha256
A=Path(__file__).resolve().parents[1]
ROOT=A.parent
sys.path.insert(0,str(ROOT))
from G.audit import manifest
from again.astra.stage import apply, AFTER, WORDS,H2C

def sha(p):return sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text())
def controls(a):
    old=ROOT/a/'build/map_mix'
    assert sha(old/'inputs.sha256')=={'F':'4696827ff6bf8e324d5f5534b5edf4cce254bc46133e1dc484317b002824bb00','H':'24792a7cecdd3f78228f60869f0ae733ad4bd9dc592de52465465d2bf6aa45d6'}[a]
    assert sha(A/'astra/stage.py')=='00744b59b3e890d042aecce567630e383ed623c01489df8c0d9c103a22ad487b'
    assert sha(A/'astra/transport.json')=='c6895b04ab5c170bc4b17c7ef61a5dbaabbe05d87f575ea857245ba20ecd4d68'
    assert H2C==1150976 and WORDS==287744
    return manifest(old)
def prepare(a,name,mode=None):
    assert __debug__ and re.fullmatch('[a-z]+',name) and a in ('F','H')
    control=controls(a)
    source=ROOT/'next/cad'/a/'mix'
    out=A/'cad'/a/name
    assert not (ROOT/a/'build'/('map_'+name)).exists()
    out.mkdir(parents=True)
    for d in ('rtl','fpga'):shutil.copytree(source/d,out/d)
    rtl=out/'rtl'
    assert all(sha(rtl/Path(k).name if k.startswith('inputs/') else out/'fpga'/k)==h for k,h in control.items())
    apply(rtl,a)
    pins={};policy=None
    if mode is not None:
        from again.sol.stage import stage
        policy=int(mode)
        stage(rtl,policy)
        pins['sol/stage.py']=sha(A/'sol/stage.py')
    changed=dict(control)
    for k,h in AFTER[a].items():
        assert sha(rtl/k)==h
        changed['inputs/'+k]=h
    if mode is not None:changed['inputs/last_stream.sv']=sha(rtl/'last_stream.sv')
    for f in ('route.sh','finish.sh','fpga/build.sh'):
        text=(source/f).read_text().replace('../next/bench/audit.py','../again/bench/audit.py')
        text=text.replace('--network host --cpus 2','--network host --cpuset-cpus 0-5,8-13 --cpus 2')
        assert '--cpuset-cpus 0-5,8-13' in text
        (out/f).write_text(text)
    cfg=dict(arch=a,tag=name,expected=changed,baseline=sha(ROOT/a/'build/map_mix/inputs.sha256'),padding=policy,pins=pins,H2C=H2C)
    (out/'candidate.json').write_text(json.dumps(cfg,indent=2)+'\n')
    print(a,name,policy,[(k,v[:12]) for k,v in changed.items() if v!=control[k]])
if __name__=='__main__':prepare(*sys.argv[1:])
