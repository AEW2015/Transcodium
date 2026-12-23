"""Prove the reroute used the accepted map, parent placement and identical final timing constraints."""
from pathlib import Path
import re,json,hashlib,collections
ROOT=Path(__file__).resolve().parents[2];B=ROOT/'H/build'
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
db='certuspro-nx/impl/dual_impl_map.udb'
records={}
for f in ['ready7','readyp7']:
    p=B/f
    assert digest(p/db)==digest(B/'map_ready'/db)
    s=(p/'routed.twr').read_text()
    content=s.split('\n1.1  SDC Constraints')[1].split('\n1.2  Constraint Coverage')[0]
    lines=[l.strip() for l in content.splitlines() if re.match('^(create|set)_[a-z_]+ ',l.strip())]
    if f=='ready7':previous=content
    assert lines and previous==content
    records[f]=dict(commands=len(lines),constraints=hashlib.sha256(content.encode()).hexdigest(),command_counts=dict(collections.Counter(x.split()[0] for x in lines)),timing=digest(p/'routed.twr'),database=digest(p/'routed.udb'),map=digest(p/db),timing_errors=list(map(int,re.findall(r'Timing Errors: (\d+) endpoints',s))))
assert records['ready7']['database']==digest(B/'readyp7/placed.udb')
assert records['readyp7']['timing_errors']==[0]*3 and records['ready7']['timing_errors']==[1,0,0]
assert 'Performance Grade:   8_High-Performance_1.0V' in (B/'readyp7/par.log').read_text()
assert 'Setup at Speed Grade 9_High-Performance_1.0V' in s
(ROOT/'again/results/route_lineage.json').write_text(json.dumps(records,indent=2)+'\n')
print('PASS same map, checked placement and identical constraint section',len(lines))
