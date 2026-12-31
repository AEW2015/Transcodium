from pathlib import Path
import sys,json,hashlib,subprocess,csv,re
name=sys.argv[1]
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
rows=json.loads(Path(name+'-oracle.json').read_text())
data=list(csv.DictReader(open(name+'.csv')))
assert [r['index'] for r in rows]==[i*(len(data)-1)//7 for i in range(8)]
ref=Path('strict'+name)
assert (ref/'exit').read_text().strip()=='0'
assert sha(ref/'out-0.hevc')==sha(ref/'frame-0.hevc')==rows[0]['expected']
assert rows[0]['expected']=={'camera':'2ff8e88fb985b6187e961452e9e10998e41e0663ad1e2658e5871a6a3ad1cb25','bunny':'cce412900daae6779d57955c708e6f6f86630e14f2e8e09c125aaeda8a936114'}[name]
for r in rows:
 i=r['index'];d=Path(f'sim-{name}-{i}')
 assert r['input']==data[i]['sha256']==sha(d/'frame-0.prores')
 assert r['expected']==sha(d/'out-0.hevc')
 assert r['bytes']==(d/'out-0.hevc').stat().st_size<=524256
 log=(d/'trace.log').read_text()
 assert 'M6_PROBE_PASS base_id=e60ab64f981afdf1f6904786cfc7a6a09b6efacf623d2ecef24d215eda1b41a3' in log and 'CLOSE_NO_REARM_PASS' in log and 'BME_OFF flags=00000000 drain=0000001f' in log and (d/'exit').read_text().strip()=='0'
 subprocess.run([sys.argv[2],'-v','error','-xerror','-i',d/'out-0.hevc','-f','null','-'],check=True)
print(name,sha(Path(name+'-oracle.json')))
