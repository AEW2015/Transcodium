from pathlib import Path
from hashlib import sha256
import json,sys
A=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(A.parent))
from again.bench.cad import prepare,sha,read
def ready():
    assert sha(A/'astra/ready/stage.py')=='2a6e869dc592900cfe62ae8846b1bac138572337cfbbedb9436d60256b133031'
    assert sha(A/'astra/ready/verified.json')=='33957693f833da4194191d70ab66d4b8de80d136be32942a101d451ee2c7d501'
    from again.astra.ready import stage
    prepare('H','ready',6)
    base=A/'cad/H/ready'
    cfg=base/'candidate.json'
    d=read(cfg)
    assert d['expected']['inputs/'+stage.DMA]==stage.BEFORE
    d['expected']['inputs/'+stage.DMA]=stage.apply(base/'rtl')
    for name in ('astra/ready/stage.py','astra/ready/verified.json','alternate/stage_ready.py'):
        d['pins'][name]=sha(A/name)
    cfg.write_text(json.dumps(d,indent=2)+'\n')
    for k in ('finish.sh','route.sh'):
        p=base/k
        s=p.read_text()
        assert s.count('../again/bench/audit.py')==1
        p.write_text(s.replace('../again/bench/audit.py','../again/alternate/audit.py'))
    print('Ready map',stage.AFTER)
if __name__=='__main__':ready()
