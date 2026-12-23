"""Create and independently regenerate the list of changes from the previous signed pair."""
from pathlib import Path
from hashlib import sha256
import sys,shutil,re,json,subprocess,tempfile,contextlib,io
A=Path(__file__).resolve().parents[1]
ROOT=A.parent
sys.path.insert(0,str(ROOT))
from G.audit import manifest
from improve.astra import stage as astra
def sha(p):return sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text())
def parent(a):
    name,h,c={'F':('view','b20f94c1857fee783c4fc7ce6b4a4469b06a5caaa276cb594992da7ae49991fa','46ece24d40ad6b55e6690261eeea8450796f166feec673ea3ad3aa61e5fd8ff1'),
              'H':('ready','41d45a0e68ec1baca5c202aa27c492eedf2aaae1d2488a24301b9b22bd91c0e5','8f4315692562bc9b30a321c03a2d017d49431d3ae74098acb4b066cf29c1965d')}[a]
    m=ROOT/a/'build'/('map_'+name)
    src=ROOT/'again/cad'/a/name
    assert sha(m/'inputs.sha256')==h and sha(src/'candidate.json')==c
    assert sha(A/'astra/stage.py')=='0233d6a8ac56b07cfeccf35e48aaecef976bfbd8b8812889754a5f5f3359d183'
    base=manifest(m)
    assert base==read(src/'candidate.json')['expected']
    return src,m,base
def apply(d,a,pad,motion):
    astra.apply(d,a,pad)
    if motion:
        from fine_pinned import stage
        stage(d)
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
        t=(src/f).read_text().replace('../again/alternate/audit.py','../improve/bench/finecheck.py').replace('../again/bench/audit.py','../improve/bench/finecheck.py')
        assert '../improve/bench/finecheck.py' in t
        (out/f).write_text(t)
    pins=['astra/stage.py','bench/finecad.py']+(['sol/stage.py','bench/fine_pinned.py'] if motion else [])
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
    prior=ROOT/('again/bench/audit.py' if a=='F' else 'again/alternate/audit.py')
    r=subprocess.run([sys.executable,'-B',prior,'--map',p],capture_output=True,check=True)
    assert not json.loads(r.stdout)['issues']
    return a,d,g,base,got,config
if __name__=='__main__':prepare(*sys.argv[1:3],*map(int,sys.argv[3:]))
