"""Sensitivity of fixed second-reference choices to their index cost.

Reuses the deterministic, causal frame choices already measured. None of these
diagnostic entropy estimates modifies those choices or the actual bitstream.
"""
import csv,math
from collections import Counter,defaultdict
from aggregate import ROOT,save,load
N=56*32   # all coded positions carry single-reference syntax
def index_bits(m):
    p=m/N
    return 0 if p==0 or p==1 else -N*(p*math.log2(p)+(1-p)*math.log2(1-p))
def totals():
    grouped=defaultdict(Counter)
    for path in sorted(ROOT.glob('base-0-??-30/predict.csv')):
        scene=path.parent.name.split('-')[2]
        stream=load(path.parent/'stream.csv')
        rows=load(path);r0={}
        for r in rows:
            if r['option']=='nine' and r['mode']=='price64':
                r0[int(r['frame'])]=int(r['priced'])
        for r in rows:
            opt=r['option']
            if r['mode']!='price64' or not opt.startswith(('age2','golden')):continue
            j=int(r['frame'])
            older=int(r['older']);b=int(r['blocks'])
            available=not int(stream[j-1]['key'])
            assert available or not older
            base=int(r['priced'])-64*((b if available else 0)+2*older)
            nominal=base+64*index_bits(older)
            # Unique rows of one previous picture, accounting for 544-byte
            # horizontal pairs. Each offered position needs its centre.
            offer=int(r['offered'])
            lo=(offer+1)//2
            hi=min(N//2,(6 if opt.endswith(('grid','select')) else 1)*offer)
            assert lo<=hi
            c=Counter(frames=1,coded=N,active=b,older=older,offered=offer,available=int(available),
                      ref_index_bits=index_bits(older),lo=lo,hi=hi,ref=r0[j],optimistic=base,
                      nominal=nominal,conservative=int(r['priced']),hard=int(r['last_failed']),older_hard=int(r['older_failed']))
            for group in [scene,'suite']+(['flight'] if int(scene)<3 else []):grouped[group,opt].update(c)
    result=[]
    for (group,opt),c in grouped.items():
        n=c['frames']
        data=dict(group=group,option=opt,frames=n,eligible=c['available'],offered_pct=100*c['offered']/c['active'],
                  old_pct=100*c['older']/c['active'],hard_choice_pct=100*c['older_hard']/max(1,c['hard']),
                  extra_index_bpf=c['ref_index_bits']/n,
                  breakeven_index_bpf=(c['ref']-c['optimistic'])/(64*n),
                  paired_read_min_per_inter=c['lo']*544/n,paired_read_max_per_inter=c['hi']*544/n)
        for k in ('optimistic','nominal','conservative'):
            data[k+'_priced_gain_pct']=100*(1-c[k]/c['ref']) if c['ref'] else 0
        result.append(data)
        if group in ('flight','suite'):
            print(f"{group:6s} {opt:14s} "+' '.join(f"{data[k+'_priced_gain_pct']:6.2f}" for k in ('optimistic','nominal','conservative')))
    save('reference.csv',result)
if __name__=='__main__':totals()
