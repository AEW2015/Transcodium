"""Re-run the rapid-track proxy on aligned raw source and stock-decoded I420."""
import argparse,json,math,subprocess
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('source',type=Path)
p.add_argument('decoded',type=Path)
a=p.parse_args()
if any(x.stat().st_size!=3456000 for x in (a.source,a.decoded)):p.error('expected 30 frames per input')
exe=Path(__file__).resolve().parents[1]/'build/patches'
lines=subprocess.check_output([exe],input=a.source.read_bytes()+a.decoded.read_bytes())
history={};near=miss=heading=pairs=doubles=triples=three=0
for row in lines.splitlines():
    f,x,y,u,v,c,m,i,j=map(int,row.split())
    e=math.hypot(i-u,j-v)
    near+=e<=1;miss+=e>3
    d=u*i+v*j
    heading+=d<=0 or 2*d*d<(u*u+v*v)*(i*i+j*j)
    prev=(f-1,16*((x+u+8)//16),16*((y+v+8)//16))
    history[f,x,y]=e,prev
    if prev in history:
        pairs+=1
        old,prior=history[prev]
        doubles+=e>3 and old>3
        if prior in history:
            triples+=1
            three+=e>3 and old>3 and history[prior][0]>3
print(json.dumps(dict(count=len(history),near=near,miss=miss,heading=heading,pairs=pairs,double=doubles,triples=triples,triple=three)))
