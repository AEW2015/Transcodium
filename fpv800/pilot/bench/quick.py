"""Independent timing and sliding window check for a guarded test, before VMAF completes."""
from shared import *
from bisect import bisect_right as right
from statistics import mean
import numpy as np
def check(experiment):
    items=[]
    for home in (TMP,N/'records'):
        for d in sorted(home.glob(experiment+'-*/?*/*/stream.csv')):
            if not (d.parent/'encode.json').exists():continue
            m=read(d.parent/'encode.json')
            assert digest(d)==m['trace_sha256']
            data=list(csv.DictReader(d.open()))
            n=len(data)
            assert n==len(m['source_frames'])
            t=[int(x['done_ns']) for x in data]
            raw=[int(x['produced_ns']) for x in data]
            b=[int(x['bytes']) for x in data]
            delays=[]
            link=0
            for row,ts,z in zip(data,t,b):
                head=int(row.get('head_bytes',0))
                if head:
                    link=max(link,int(row['first_ns']))+1e6*head/98
                    z-=head
                link=max(link,ts)+1e6*z/98
                delays.append((link-int(row.get('scheduled_ns') or row['start_ns']))/1e6)
            def peak(ts):return max(sum(b[right(ts,u-10**9):i+1]) for i,u in enumerate(ts))
            rolling=max(sum(b[j-29:j+1]) for j in range(29,n))
            assert peak(t)<=98000
            items.append((m['scene'],n,sum(b),peak(t),peak(raw),rolling,max(b),delays,m['entry']))
    assert len(set((i[0],i[-1]) for i in items))==len(items)
    for scope,condition in [('camera',lambda x:x=='cam'),('flight',lambda x:x in ('01','02')),('suite',lambda x:x!='cam')]:
        rr=[i for i in items if condition(i[0])]
        if not rr:continue
        v=[x for r in rr for x in r[-2]]
        print(experiment,scope,len(rr),len(v),'ready / raw / 30 / packet',*(max(z[k] for z in rr) for k in range(3,7)),
              'p95 %.3f'%(np.percentile(v,95)),'late',sum(t>50 for t in v))
if __name__=='__main__':
    for arg in sys.argv[1:]:check(arg)
