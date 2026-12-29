"""Verify source identity, descriptor formatting, benchmark arithmetic and artifact links."""
from pathlib import Path
import csv,hashlib,math,re,statistics as st,struct,sys,subprocess
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from host.encode import request,SIZE
from fixture import frames
if not __debug__:raise SystemExit('Enable Python assertions')
def rows(name):
    with (root/'results'/name).open()as f:return list(csv.DictReader(f))
subprocess.run([sys.executable,'-B',root/'fpga/stage.py'],check=True)
for line in (root/'sources.sha256').read_text().splitlines():
    digest,path=line.split()
    assert hashlib.sha256((root/path).read_bytes()).hexdigest()==digest,path
for path in root.rglob('*.md'):
    if 'build' in path.relative_to(root).parts:continue
    for link in re.findall(r'\]\(([^)]+)\)',path.read_text()):
        if '://' not in link:assert (path.parent/link.split('#')[0]).exists(),link
raw=next(frames())
for i in (0,1,29,30):
    packet=request(raw,i,100,10379)
    assert len(packet)==SIZE and packet[32:32+len(raw)]==raw
    assert struct.unpack_from('<I',packet,28)[0]==(0x34010000+10379 if i%30==0 else 1)
starts=rows('starts.csv')
anchor={r['scene']:r for r in starts if r['mode']=='avm'}
assert len(anchor)==38
for a in rows('quality.csv'):
    group=[r for r in starts if r['mode']==a['mode']]
    assert len(group)==38 and {r['scene']for r in group}==set(anchor)
    labels=sorted({r['title']for r in group})
    assert len(labels)==4
    for r in group:
        other=anchor[r['scene']]
        n=int(r['size'])
        limit=int(other['size'])
        assert r['source']==other['source'] and r['title']==other['title'] and int(r['cap'])==limit
        assert int(r['strict'])==int(9975<=n<=limit<=10500 and n*50>=49*limit and int(r['queue'])<=2100)
    for field in ('vmaf','neg','size','Y','U','V','ssim'):
        avg=st.mean(st.mean(float(r[field])for r in group if r['title']==t)for t in labels)
        assert abs(avg-float(a[field]))<1e-7,(field,a['mode'])
    for field in ('near','miss','count','strict','double','heading'):
        assert sum(int(r[field])for r in group)==int(a[field])
    assert int(a['count'])==18685
times=rows('timing.csv')
for r in rows('hardware.csv'):
    g=[t for t in times if t['run']==r['run'] and (r['subset']=='full'or t['matched']=='1')]
    v=sorted(float(t['ms'])for t in g)
    assert len(v)==int(r['frames']) and sum(t*30>1000 for t in v)==int(r['late'])
    assert abs(st.mean(v)-float(r['mean']))<1e-8
    assert v[math.ceil(len(v)*.99)-1]==float(r['p99'])and v[-1]==float(r['maximum'])
print('Verified',len(starts),'paired rows and',len(times),'hardware frames')
clocks=rows('half2-clocks.csv')
dma=rows('half2-dma.csv')
profiles={r['scene']:r for r in starts if r['mode']=='half2'}
assert len(clocks)==1140 and len(dma)==240
pairs={}
for s in anchor:
    group=[r for r in clocks if r['scene']==s]
    assert [int(r['frame']) for r in group]==list(range(30))
    assert sum(int(r['size']) for r in group)==int(profiles[s]['size'])
    assert max(int(r['core']) for r in group)==int(profiles[s]['core'])
    for r in group:
        n,g,w=[int(r[k])for k in ('blocks','groups','wins')]
        assert 0<=w<=n<=120 and g<=n<=8*g
        active=int(r['active'])
        assert int(r['stage_clocks'])==active*(19212+576*n+165*g+56*w+79*(n<120))
        assert int(r['reads'])==active*(4800+144*n)
        assert int(r['core'])-int(r['foil_core'])==int(r['difference'])
        pairs[s,r['frame']]=r
assert len({r['scene']for r in dma})==8 and len({(r['scene'],r['frame'])for r in dma})==240
for r in dma:
    t=pairs[r['scene'],r['frame']]
    assert r['size']==t['size'] and r['core']==t['core']
    assert int(r['clocks'])-int(t['foil_dma_clocks'])==int(r['difference'])
    assert float(r['ms'])*30<=1000 and int(r['peak'])<=2100
print('Verified',len(clocks),'Half2 core records and',len(dma),'simulated DMA records')
coast=rows('coast2-clocks.csv')
assert len(coast)==1140
coast_starts={r['scene']:r for r in starts if r['mode']=='coast2'}
for s in anchor:
    group=[r for r in coast if r['scene']==s]
    assert [int(r['frame'])for r in group]==list(range(30))
    assert max(int(r['core'])for r in group)==int(coast_starts[s]['core'])
    for r in group:
        n,g,w,c=[int(r[k])for k in ('blocks','groups','wins','stage')]
        assert int(r['core'])-int(pairs[s,r['frame']]['foil_core'])==int(r['delta'])
        assert 0<=w<=n<=120 and g<=n<=8*g
        base=9916+576*n+86*g+w
        assert (c==0 and n==0) or any(c==base+max(55*j-1,0) for j in range(min(8,w)+1))
print('Verified',len(coast),'Coast2 core records')
coast_dma=rows('coast2-dma.csv')
assert len(coast_dma)==240 and len({r['scene']for r in coast_dma})==8
assert len({(r['scene'],r['frame'])for r in coast_dma})==240
measured={(r['scene'],r['frame']):r['core'] for r in coast}
for s in {r['scene']for r in coast_dma}:
    subset=[r for r in coast_dma if r['scene']==s]
    assert sum(int(r['size'])for r in subset)==int(coast_starts[s]['size'])
    for r in subset:
        key=s,r['frame']
        assert measured[key]==r['core'] and float(r['ms'])*30<=1000 and int(r['peak'])<=2100
        assert int(r['clocks'])-int(pairs[key]['foil_dma_clocks'])==int(r['difference'])
print('Verified',len(coast_dma),'Coast2 DMA records')
