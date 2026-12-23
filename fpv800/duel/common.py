"""Common native frame policy and prespecified contest rules."""
from pathlib import Path
from importlib import import_module
from hashlib import sha256
import json
HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
E=ROOT/'evidence'
W,H=854,480
BYTES=W*H*3//2
PEERS={'F':('sol','terra'),'H':('terra','sol')}
ROUTES={'F':('map','route1','83aa2cbdaaf647d3de6f66d3ce1fe6cbe7f723cf36b025946d95b3d810f1c1c1'),
        'H':('map6','route63','04062876528a740d0b869ae2192c729e90934e23e158f82d1b1828bec6d42b06')}
SAVED='0058ee7b9bfc811aa6d1dab2d18d9cd085d8281d392f8a3feaf1c09e1df202a9'
AGENTS=('sol','terra')
def read(path):return json.loads(Path(path).read_text())
def digest(path):
    with Path(path).open('rb') as f:
        import hashlib
        return hashlib.file_digest(f,'sha256').hexdigest()
def read_only(raw):
    b=memoryview(raw).cast('B').toreadonly()
    assert b.nbytes==BYTES
    return b
class Control:
    def apply(self,raw):return raw,9
def entry(which):
    if which=='control':return Control()
    assert which in AGENTS
    return import_module('duel.'+which+'.policy').Policy(W,H)
def run_frame(policy,raw):
    fed,g=policy.apply(read_only(raw))
    assert int(g)==g and 0<=int(g)<=255
    return read_only(fed),int(g)
def name(arch,which,live=False):
    assert arch in PEERS and which in ('control',*AGENTS)
    return f"duel{arch}-{which}-"+("live90" if live else "full")
def policy_files():
    result={}
    for team in AGENTS:
        for p in [HERE/team/'policy.py',*sorted((HERE/team).glob('*.so')),*sorted((HERE/team).glob('*.cpp'))]:
            result[str(p.relative_to(ROOT))]=digest(p)
    return result
def verify_lock(a):
    data=read(HERE/('run'+a)/'lock.json')
    assert data['arch']==a and data['image']==ROUTES[a][2] and data['status']=='PASS'
    for path,expected in data['files'].items():
        assert digest(ROOT/path)==expected,path
    assert data['policies']==policy_files()
    return digest(HERE/('run'+a)/'lock.json')
def held(j):
    # Neither the training prefix nor the old three-second, offset-405 test.
    return j>=90 and not 405<=j<495
