"""All durable artifacts are measurements. Store transport data only on a private tmpfs."""
import sys,os,csv,json,subprocess,functools,itertools
from pathlib import Path
from importlib import import_module
from hashlib import sha256
BASE=Path(__file__).resolve().parent
N=BASE.parent
ROOT=N.parent
sys.path.insert(0,str(ROOT))
from duel.common import digest,read,verify_lock,ROUTES,W,H,BYTES,entry,run_frame
from sweep import source,FF,SIZE
TMP=Path('/tmp/fpv800-pilot-1223')
OUT=N/'results'
PICS={r['scene']:r for r in csv.DictReader((ROOT/'C/results/inputs.csv').open()) if r['height']=='480'}
assert len(PICS)==16
sol=entry('sol')
def ram():
    TMP.mkdir(mode=0o700,exist_ok=True)
    assert TMP.resolve()==TMP and TMP.stat().st_uid==os.getuid() and TMP.stat().st_mode&0o077==0
    assert subprocess.check_output(['stat','-fc','%T',TMP]).strip()==b'tmpfs'
def encode_id(gain,cost,scene,j):
    return (gain<<48)|(cost<<40)|(scene<<24)|j
def variant(label):return label[-1] if label[-1] in 'mewrajbd' else ''
def period(label):
    assert label[-4]=='k' and label[-1] in 'ajbd' and label[-3:-1] in ('45','60','90')
    return int(label[-3:-1])
def code(label):
    period(label)
    label=label[:-4]+label[-1]
    if variant(label):label=label[:-1]
    assert label[0]=='g' and label[4]=='c' and label[1:4].isdigit()
    bits,_,aq=label[5:].partition('q')
    gain,cost,mode=int(label[1:4]),int(bits),int(aq or 0)
    assert 1<=gain<=254 and 0<=cost<=15 and 0<=mode<=15
    assert label==tag(gain,cost)+(f'q{mode}' if mode else '')
    return gain,(cost<<4)|mode
def tag(g,c):return f'g{g:03}c{c}'
def config(prefix):
    d=read(BASE/(prefix+'.json'))
    assert d['prefix']==prefix and prefix.isalnum() and d['a'] in ('F','H')
    assert len(d['modes']) and all(code(k) for k in d['modes'])
    return d
def group(d,label,live):return d['prefix']+'-'+label+('-live90' if live else '-full')
def trials(d):
    if d.get('camera'):
        yield (d['camera'],'cam',960,True)
    tests=d['modes']
    for i,(idx,r) in enumerate(PICS.items()):
        n=int(r['frames']) if d['complete'] else (270 if i<2 else 90)
        if idx not in d.get('scenes',PICS):continue
        order=tests[i%len(tests):]+tests[:i%len(tests)]
        if d['a']=='H' and not d['complete']:order=order[::-1]
        for lab in order:yield lab,idx,n,False
def folder(d,lab,idx):
    return Path(group(d,lab,idx=='cam'))/(d['a']+'-480p30')/idx
@functools.lru_cache(1)
def native(idx,n):
    rec=PICS[idx]
    p=source(idx)[0]
    assert n<=int(rec['frames']) and p.stat().st_size==SIZE*int(rec['frames'])
    args=[FF,'-hide_banner','-nostdin','-v','error','-threads','1','-filter_threads','1','-f','rawvideo',
        '-video_size','1920x1080','-pix_fmt','yuv420p','-framerate','30','-i',p,'-vf',
        'scale=854:480:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-']
    data=memoryview(bytearray(n*BYTES))
    with subprocess.Popen(args,stdout=subprocess.PIPE) as proc:
        try:
            assert proc.stdout.readinto(data)==len(data)
            assert not proc.stdout.read(1) and proc.wait()==0
        finally:
            if proc.poll() is None:proc.kill()
    assert len(data)==n*BYTES
    if n==int(rec['frames']):assert sha256(data).hexdigest()==rec['native_sha256']
    prev=read(ROOT/'evidence'/'boardF-mv9'/'F-480p30'/idx/'encode.json')
    assert sha256(data[:30*BYTES]).hexdigest()==prev['native_sha256']
    return data
def save(p,x):
    t=p.with_suffix('.pending')
    t.write_text(json.dumps(x,indent=1)+'\n');t.replace(p)
def checked(d):
    a=d['a']
    assert d['lock']==verify_lock(a)
    for name,h in d['pinned'].items():assert digest(ROOT/name)==h,name
    assert d['image']==digest(ROOT/d['route']/'routed.bit')
    sourcecheck=(N/'logs/sources.log').read_text().splitlines()
    assert sourcecheck==[f"{i}.i420 {r['frames']} OK" for i,r in PICS.items()]
    return digest(BASE/(d['prefix']+'.json'))
def receipt(d):
    a=d['a']
    test=read(ROOT/a/'results/cadence-test.json')
    assert test['status']=='PASS' and test['policy']==digest(ROOT/a/'bench/key_policy.py')
    for f,h in test['files'].items():assert digest(ROOT/f)==h,f
    return test
def access(r):
    return {k:read(r/f'{k}.json') for k in ('encode','scores','score','audit')}
