"""Refresh the 16-row IEEE table from complete, matched hardware recordings."""
from pathlib import Path
import json
p=Path(__file__).resolve().parent
r=p.parents[1]/'results'
def get(name):
    return json.loads((r/(name+'.json')).read_text())
def scores(name,branch):
    items=[row for row in get(name+'_receiver_clips') if row['scope']=='full_clip' and row['process']==branch]
    d={(row['scene'],row['arch']):row for row in items}
    assert len(d)==len(items)==32
    return d
base=scores('control','current')
new=scores('final','filter')
rates={row['scene']:row for row in get('final_scenes') if row['scope']=='full' and row['arch']=='F'}
assert len(rates)==16
lines=[]
for i in sorted(rates):
    a=[q[i,k] for k in 'FH' for q in (base,new)]
    assert len({(r['name'],r['frames']) for r in a})==1
    lines.append(' & '.join([a[0]['name']]+[f"{r['d50_vmaf']:.2f}" for r in a]+[str(round(rates[i]['kbps']))])+r'\\')
assert sum(new[i,'F']['d50_vmaf']>base[i,'F']['d50_vmaf'] for i in rates)==10
(p.parent/'generated/recordings.tex').write_text('\n'.join(lines)+'\n')
print('16 paired recording scores checked')
