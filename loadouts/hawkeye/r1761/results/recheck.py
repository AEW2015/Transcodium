import csv,hashlib,subprocess,shutil,concurrent.futures,json,time
from pathlib import Path
base=Path(__file__).resolve().parent
bin=base/'model/obj/Vhawkeye_pio_replay_tb'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def one(pair):
 name,i=pair
 d=base/f'sim-{name}-{i}'
 assert d.exists()
 p=base/name/f'{i}.prores'
 assert sha(p)==list(csv.DictReader((base/f'{name}.csv').open()))[i]['sha256']
 rc=int((d/'exit').read_text())
 log=(d/'trace.log').read_text()
 assert rc==0 and 'CLOSE_NO_REARM_PASS' in log and 'M6_PROBE_PASS base_id=e60ab64f981afdf1' in log and 'BME_OFF flags=00000000 drain=0000001f' in log,log[-400:]
 o=d/'out-0.hevc'
 if i==0:assert sha(o)==sha(base/f'strict{name}/frame-0.hevc')
 row=dict(name=name,index=i,input=sha(p),expected=sha(o),bytes=o.stat().st_size)
 print(row,flush=True)
 return row
with concurrent.futures.ThreadPoolExecutor(8) as pool:
 for name,n in [('camera',135)]:
  rows=list(pool.map(one,[(name,i*(n-1)//7) for i in range(8)]))
  (base/f'{name}-oracle.json').write_text(json.dumps(rows,indent=2)+'\n')
