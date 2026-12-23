"""Summarize opportunities for a clean restart. This is an index calculation without packet loss."""
from results import *

def main():
    rows=[]
    for name in ('control','final'):
        docs=read(OUT/(name+'_sessions.json'))
        for a in 'FH':
            for scope in ('flight','suite'):
                data=[x for x in docs if x['arch']==a and (scope=='suite' or x['scene'] in ('01','02'))]
                assert len(data)==(2 if scope=='flight' else 16)
                gaps=[];remaining=[];key_sizes=[];inter_sizes=[];cuts=0;tail=0
                for rec in data:
                    d=N/rec['file']
                    v=read(d/'audit.json')
                    keys=v['keys']
                    assert keys[0]==0 and len(keys)==rec['keys']
                    assert all(c in keys for c in v['cuts'])
                    cuts+=len(v['cuts'])
                    sizes=read(d/'scores.json')['bytes']
                    for j,b in enumerate(sizes):
                        (key_sizes if j in keys else inter_sizes).append(b)
                    for left,right in zip(keys,keys[1:]):
                        gaps.append(right-left)
                        remaining.extend(range(1,right-left+1))
                    tail+=len(sizes)-keys[-1]
                n=len(inter_sizes)+len(key_sizes)
                assert len(remaining)+tail==n and max(gaps)<=period(data[0]['entry'])
                rows.append(dict(run=name,arch=a,scope=scope,pictures=n,keys=len(key_sizes),
                    initial=len(data),cuts=cuts,periodic=len(key_sizes)-cuts-len(data),
                    inter=len(inter_sizes),mean_key_B=mean(key_sizes),mean_inter_B=mean(inter_sizes),
                    key_bytes_percent=100*sum(key_sizes)/(sum(key_sizes)+sum(inter_sizes)),
                    interval_limit=period(data[0]['entry']),max_observed_interval=max(gaps),
                    mean_to_next_s=mean(remaining)/30,p95_to_next_s=report.p95(remaining)/30,tail_excluded=tail))
    report.write('cadence',rows)

if __name__=='__main__':main()
