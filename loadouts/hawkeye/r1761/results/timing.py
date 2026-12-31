import json,statistics
from pathlib import Path
for name in ('camera','bunny','continuous2070'):
 rows=json.loads(Path(name+'-packets.json').read_bytes())
 ts=[r['host_ns'] for r in rows]
 intervals=[(b-a)/1e6 for a,b in zip(ts,ts[1:])]
 rates=[100e9/(t-ts[i]) for i,t in enumerate(ts[100:])]
 print(name,'first ms',ts[0]/1e6,'interior fps',(len(ts)-1)*1e9/(ts[-1]-ts[0]),'median and p95 ms',statistics.median(intervals),statistics.quantiles(intervals,n=100)[94],'rolling 100-gap fps min/max',min(rates),max(rates))
