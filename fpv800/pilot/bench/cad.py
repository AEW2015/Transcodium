"""Recreate the two budget changes from a verified 11-position map."""
from pathlib import Path
from hashlib import sha256
import sys,shutil,re,json,subprocess,tempfile,contextlib,io
A=Path(__file__).resolve().parents[1]
ROOT=A.parent
sys.path.insert(0,str(ROOT))
from G.audit import manifest
from improve.astra import stage as astra
from pilot.sol.stage import stage
def sha(p):return sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text())
def parent(a):
    h,c={'F':('48b27c81d7db79479182c31ae7a0eb21516b1791c163572e43dac2b3e9c707c2','a7927d74a85b2f377f9c79d108b2b3289900221be597625d04d7e3afec3ec112'),
         'H':('1f2f06e10e396431aa8bca5f262788dc81fcb30f0bf710c1bb7b9fb2d267d491','ab6de6cbe4957ea1ff636fdce7a1f3ebc21a7cdcc418dc9e10d7ce2f2963051f')}[a]
    m=ROOT/a/'build/map_stretch'
    src=ROOT/'improve/cad'/a/'stretch'
    assert sha(m/'inputs.sha256')==h and sha(src/'candidate.json')==c
    assert sha(A/'sol/stage.py')=='62bda997694942c8b72680632c4305567672c137bc0cde87cb02edfb62b278f3'
    base=manifest(m)
    assert base==read(src/'candidate.json')['expected']
    return src,m,base
def apply(d,a,pad,motion):
    assert pad==64 and motion==1
    assert set(stage(d))=={'last_stream.sv','ingress_pair.sv'}
    return astra.layout(pad)
def files(d,base):
    return {k:sha(d/'rtl'/Path(k).name if k.startswith('inputs/') else d/'fpga'/k) for k in base}
def prepare(a,name,pad,motion):
    assert __debug__ and re.fullmatch('[a-z]+',name) and motion in (0,1)
    src,m,base=parent(a)
    out=A/'cad'/a/name
    assert not (ROOT/a/'build'/('map_'+name)).exists()
    out.mkdir(parents=True)
    for f in ('rtl','fpga'):shutil.copytree(src/f,out/f)
    assert files(out,base)==base
    g=apply(out/'rtl',a,pad,motion)
    expected=files(out,base)
    for f in ('finish.sh','route.sh'):
        t=(src/f).read_text().replace('../improve/bench/audit.py','../pilot/bench/audit.py')
        assert '../pilot/bench/audit.py' in t
        (out/f).write_text(t)
    pins=['bench/cad.py','bench/audit.py']+(['sol/stage.py'] if motion else [])
    x=dict(arch=a,tag=name,expected=expected,baseline=sha(m/'inputs.sha256'),padding=6,motion=motion,
           pins={k:sha(A/k)for k in pins},pad=pad,H2C=g.h2c,packets=g.packets)
    (out/'candidate.json').write_text(json.dumps(x,indent=2)+'\n')
    print(a,name,g,[k for k in expected if expected[k]!=base[k]])
def verify(m):
    a=m.parent.parent.name
    assert a in ('F','H') and m.parent==ROOT/a/'build' and m.name.startswith('map_')
    config=A/'cad'/a/m.name[4:]/'candidate.json'
    d=read(config);src,p,base=parent(a)
    assert sha(p/'inputs.sha256')==d['baseline'] and d['arch']==a and d['tag']==m.name[4:]
    for k,h in d['pins'].items():assert sha(A/k)==h,k
    got=manifest(m)
    assert got==d['expected'] and got.keys()==base.keys()
    with tempfile.TemporaryDirectory(dir=A/'scratch') as tmp,contextlib.redirect_stdout(io.StringIO()):
        path=Path(tmp)/'rtl'
        shutil.copytree(p/'inputs',path)
        g=apply(path,a,d['pad'],d['motion'])
        assert d['H2C']==g.h2c and d['packets']==g.packets
        assert all((sha(path/Path(k).name) if k.startswith('inputs/') else base[k])==v for k,v in got.items())
    prior=ROOT/'improve/bench/audit.py'
    r=subprocess.run([sys.executable,'-B',prior,'--map',p],capture_output=True,check=True)
    assert not json.loads(r.stdout)['issues']
    return a,d,g,base,got,config
if __name__=='__main__':prepare(*sys.argv[1:3],*map(int,sys.argv[3:]))
