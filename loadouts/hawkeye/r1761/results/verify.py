"""Read from the evidence directory. Check the packet ledger and compute transport and source clock rates."""
from pathlib import Path
import json,csv,hashlib
def load(p):return json.loads(Path(p).read_bytes())
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
seen=set()
for name,n,fps,start in [('camera',135,30000/1001,784),('bunny',900,30,919)]:
 r=load(name+'-result.json')
 a=load(name+'-packets.json')
 src=list(csv.DictReader(open(name+'.csv')))
 refs=load(name+'-oracle.json')
 assert len(src)==len(a)==n==r['pictures']==r['decoded_frames']
 assert sha(name+'.csv')==r['input_manifest_sha256'] and sha(name+'-packets.json')==r['packet_ledger_sha256']
 assert r['first']==start and r['last']==start+n-1 and r['peak_pending']<=6
 for i,(p,q) in enumerate(zip(src,a)):
  assert int(p['index'])==i==q['index'] and q['sequence']==start+i
  assert p['sha256'] not in seen and 0<int(p['size'])<=2097152 and 0<q['bytes']<=524256
  seen.add(p['sha256'])
  assert i==0 or (q['device_ns']>a[i-1]['device_ns'] and q['host_ns']>a[i-1]['host_ns'])
 assert [z['index'] for z in refs]==r['sparse_matches']==[i*(n-1)//7 for i in range(8)]
 for z in refs:
  i=z['index']
  assert z['input']==src[i]['sha256'] and z['expected']==a[i]['sha256'] and z['bytes']==a[i]['bytes']
 assert r['input_bytes']==sum(int(x['size']) for x in src)
 assert r['output_bytes']==sum(x['bytes'] for x in a)
 t=a[-1]['host_ns']/1e9
 assert t==r['capture_seconds'] and t<=r['wall_seconds'] and n/t==r['capture_fps']
 assert n/r['wall_seconds']==r['wall_fps']
 print(name,n,'frames',n/fps,'s source',n/t,'fps',r['wall_fps'],'stream fps',r['output_bytes']*8*fps/n/1e6,'Mbps',r['input_bytes']/t/1e6,'MB/s H2C')
m=load('mixed.json')
assert m['pictures']==m['verified_exact']==2070 and m['first']==1819 and m['last']==3888
assert abs(sum(m['capture_segments_seconds'])-m['capture_seconds'])<1e-8
assert m['status']['state']=='idle' and m['status']['completed']==m['status']['accepted']=='3889'
for k in ('input_bytes','output_bytes'):
 assert m[k]==2*sum(load(name+'-result.json')[k] for name in ('camera','bunny'))
for k in ('wall','capture'):
 assert 2070/m[k+'_seconds']==m[k+'_fps']
print('mixed',m['capture_fps'],m['wall_fps'],m['capture_seconds']-2070/300,'seconds above budget')
p=Path('continuous2070-packets.json')
if p.exists():
 assert sha(p)==m['packet_ledger_sha256']
 packets=load(p)
 orig=(load('camera-packets.json')+load('bunny-packets.json'))*2
 assert len(packets)==len(orig)==2070
 for i,(a,b) in enumerate(zip(packets,orig)):
  assert a['index']==i and a['sequence']==1819+i
  assert a['bytes']==b['bytes'] and a['sha256']==b['sha256']
  assert i==0 or (a['device_ns']>packets[i-1]['device_ns'] and a['host_ns']>packets[i-1]['host_ns'])
 assert packets[-1]['host_ns']/1e9==m['capture_seconds']
 print('mixed packet hashes and timestamps verified')
import statistics
for name in ('camera','bunny'):
 r=load(name+'-result.json')
 q=load(name+'-quality.json')
 data=list(csv.DictReader(open(name+'-quality.csv')))
 assert q['hevc_sha256']==r['output_sha256']
 assert q['frames']==r['pictures'] and [int(d['index']) for d in data]==list(range(q['frames']))
 assert statistics.mean(float(d['vmaf']) for d in data)==q['vmaf']
 assert statistics.mean(float(d['ssim_all']) for d in data)==q['ssim']
 assert sha(name+'-decoded.framehash')==r['decoded_framehash_sha256']
 assert sha(name+'-oracle.json')==r['rtl_oracle_sha256']
 print(name,q['vmaf'],q['ssim'])
