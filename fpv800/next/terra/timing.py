"""Paired AQ15 latency sensitivity. Never claims new hardware timing.
Apply the simulated change in codec time to historical H per-picture service
from only the first 90 pictures of the corresponding native benchmark. Add
separate fixed margins for conditioning, staging and host jitter. No loss
simulation, transport overhead, radio, receiver or display cost is included.
"""
from itertools import islice
import csv,statistics as st
from aq import ROOT,summarize
from aggregate import save
def delivery(service,payload):
    free=link=0
    delays=[]
    for j,(ms,size) in enumerate(zip(service,payload)):
        t=j*1000/30
        free=max(t,free)+ms
        link=max(free,link)+size*.01
        delays.append(link-t)
    return delays
def analyze():
    results=[]
    for scene in ['01','02']:
        archive=ROOT.parents[2]/'evidence/boardH-refresh-full/H-480p30'/scene/'stream.csv'
        with archive.open() as f:hist=list(islice(csv.DictReader(f),90))
        assert len(hist)==90
        meta,base=summarize('mix',scene)
        assert [r['key'] for r in base]==[r['key'] for r in hist]
        assert [int(r['frame']) for r in hist]==list(range(90))
        for mode in ['mix','mixtwo']:
            meta,r=summarize(mode,scene)
            payload=[int(q['bytes']) for q in r]
            for source,margin in [('direct',0)]+[('archived-H',n*.5) for n in range(7)]:
                if source=='direct':service=[float(q['service_ms'])for q in r]
                else:service=[float(h['ready_ms'])+margin+(int(t['codec_cycles'])-int(b['codec_cycles']))*.000012 for h,b,t in zip(hist,base,r)]
                delay=delivery(service,payload)
                if source=='direct':
                    assert max(abs(x-float(t['delay_ms'])) for x,t in zip(delay,r))<.0001
                late=[j for j,x in enumerate(delay) if x>50]
                results.append(dict(scene=scene,mode=mode,source=source,margin_ms=margin,service_p95_ms=st.quantiles(service,n=100,method='inclusive')[94],
                                    deadline_p95_ms=st.quantiles(delay,n=100,method='inclusive')[94],worst_ms=max(delay),
                                    late=len(late),frames=' '.join(map(str,late))))
    save('timing.csv',results)
if __name__=='__main__':analyze()
