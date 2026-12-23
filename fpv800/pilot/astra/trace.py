"""Independent 784 kb/s serialization and per-branch display replay."""
from bisect import bisect_right
import numpy as np

def validate(meta,t,rows,rate=98):
    if rate!=98 or meta['net_kbps']!=784:raise ValueError('expected 784 kb/s AV1')
    n=meta['timeline']; ids=t['selected']
    if not (len(rows)==len(t['arrival_ms'])==len(t['bytes'])==len(t['delay_ms'])==len(ids)>0):
        raise ValueError('truncated coded picture trace')
    if not (len(t['d50_source'])==len(t['d50_ssim'])==len(t['d50_vmaf'])==len(t['d50_neg'])==n):
        raise ValueError('truncated reference timeline')
    if not (ids==sorted(set(ids))==meta['source_frames'] and 0<=ids[0] and ids[-1]<n):
        raise ValueError('source index order')
    live=meta['live'];paced=meta.get('paced',False)
    if live:
        zero=meta['capture']['raw'][0]['dequeue_ns']
        stamps=[(r['dequeue_ns']-zero)*1e-6 for r in meta['capture']['raw']]
    else:
        stamps=[j*1000/30 for j in range(n)]
        if paced:zero=int(rows[0]['scheduled_ns'])
    if len(stamps)!=n or stamps!=sorted(stamps):raise ValueError('capture timeline')
    link=done=0.; arrivals=[]
    for k,b,r in zip(ids,t['bytes'],rows,strict=True):
        if int(r['bytes'])!=b or b<=0:raise ValueError('payload mismatch')
        if paced or live:
            done=(int(r['done_ns'])-zero)/1e6
        else:
            done=max(done,stamps[k])+float(r['ready_ms'])
        head=int(r.get('head_bytes',0))
        if not 0<=head<b:raise ValueError('invalid split')
        if head:
            if not ((paced or live) and meta.get('split')):raise ValueError('incompatible release')
            first=(int(r['first_ns'])-zero)/1e6
            if first<stamps[k]-1e-6 or first>done:raise ValueError('invalid first fragment')
            link=max(link,first)+head/rate
        if done<stamps[k]-1e-6:raise ValueError('ready precedes source')
        link=max(link,done)+(b-head)/rate
        arrivals.append(link)
    if not np.allclose(t['arrival_ms'],arrivals,rtol=0,atol=1e-7):raise ValueError('arrival mismatch, expected 98 B/ms')
    if not np.allclose(t['delay_ms'],[x-stamps[k]for x,k in zip(arrivals,ids,strict=True)],rtol=0,atol=1e-7):
        raise ValueError('delay mismatch')
    if shown(ids,arrivals,stamps)!=t['d50_source']:raise ValueError('incorrect reference schedule')
    return stamps

def shown(ids,arrival,stamps):
    seq=[-1]+ids
    return [seq[min(bisect_right(ids,i),bisect_right(arrival,x+50))] for i,x in enumerate(stamps)]

def verify_queues(out,t,stamps):
    for key,ns in out['elapsed_ns'].items():
        done=[];last=0.
        for x,dt in zip(t['arrival_ms'],ns,strict=True):
            if dt<=0:raise ValueError('nonpositive receiver time')
            last=max(last,x)+dt/1e6
            done.append(last)
        schedule=shown(t['selected'],done,stamps)
        changes=[[i,x] for i,x in enumerate(schedule) if x!=t['d50_source'][i]]
        if changes!=out['display_changes'][key]:raise ValueError('receiver display mismatch')
        for part,lo in [('full',0),('holdout',540)]:
            if part not in out:continue
            q=out[part][key]
            spans=[x-stamps[i]for x,i in zip(done,t['selected'],strict=True)if i>=lo]
            if abs(np.percentile(spans,95)-q['ms_p95'])>1e-6:raise ValueError('latency p95')
            for name,target in [('late',50),('late_plus5',45)]:
                if sum(v>target for v in spans)!=q[name]:raise ValueError('late counts')
            if q['fresh']!=sum(k==v for k,v in enumerate(schedule) if k>=lo):raise ValueError('fresh')
            if q['repeats']!=sum(v!=-1 and k>0 and schedule[k-1]==v for k,v in enumerate(schedule) if k>=lo):raise ValueError('repeats')
            if q['blank']!=schedule[lo:].count(-1):raise ValueError('blank')
