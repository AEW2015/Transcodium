"""Replay independently hand-constructed serialized and split timestamps."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from pilot.astra.trace import validate,verify_queues
from pilot.astra.score import Service
from pilot.astra.receiver import PARAMS
from metric import BLANK
import copy
def example(live):
    ids=[0,2] if live else [0,1]
    stamps=[0,5.,10.] if live else [0,1000/30]
    n=len(stamps)
    m=dict(net_kbps=784,timeline=n,source_frames=ids,live=live,paced=not live,split=True,
           capture=dict(raw=[dict(dequeue_ns=round(t*1e6))for t in stamps]))
    rows=[dict(bytes=3920,head_bytes=0,scheduled_ns=0,done_ns=10*10**6),
          dict(bytes=1960,head_bytes=980,first_ns=45*10**6,done_ns=70*10**6)]
    t=dict(selected=ids,bytes=[3920,1960],arrival_ms=[50.,80.],delay_ms=[50.,80.-stamps[-1]],
           d50_source=[0,0,0] if live else [0,1],d50_ssim=[.8]*n,d50_vmaf=[50]*n,d50_neg=[50]*n)
    assert validate(m,t,rows)==stamps
    failures=0
    for kind in ('rate','time','head','done','missing','latency','selection','overflow','blank','speed'):
        a,b,c=map(copy.deepcopy,(m,t,rows))
        if kind=='rate':a['net_kbps']=800
        if kind=='time':b['arrival_ms'][-1]=79.8
        if kind=='head':c[1]['head_bytes']=0
        if kind=='done':c[1]['done_ns']=69*10**6
        if kind=='missing':b['selected'].pop()
        if kind=='latency':b['delay_ms'][-1]+=.1
        if kind=='selection':b['d50_source'][0]=-1
        if kind=='overflow':c[1]['head_bytes']=1961
        if kind=='blank':b['d50_vmaf'].pop()
        if kind=='speed':c.pop()
        try:validate(a,b,c)
        except ValueError:failures+=1
    assert failures==10
    print('PASS live' if live else 'PASS paced',failures,'faults')
for live in (False,True):example(live)
s=Service(PARAMS,None)
for k in range(15):s.add(k,200+k,BLANK)
assert len(s.region_counts)==len(s.elapsed)==15
s.tick(1000.);assert s.shown==[14]
print('PASS burst 15 independent queued filters')
