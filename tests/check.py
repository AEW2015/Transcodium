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
