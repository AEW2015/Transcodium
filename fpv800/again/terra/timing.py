"""Conservative sensitivity models only. No new transfer or filter RTL is implied.
Read immutable g1c5aq15 traces. Assume no overlap in the background-service
sensitivity except that the link can send an already encoded AV1 payload."""
from pathlib import Path
import json,csv,hashlib,math,statistics as st
from collections import deque
from bisect import bisect_right
HERE=Path(__file__).resolve().parent
OUT=HERE/'results'
OLD=HERE.parents[1]/'next/terra/results'
def read(p):return json.loads(p.read_text())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def rows(p):
    with p.open()as f:return list(csv.DictReader(f))
def save(p,items):
    with p.open('w')as f:w=csv.DictWriter(f,fieldnames=items[0].keys());w.writeheader();w.writerows(items)
def p95(v):return st.quantiles(v,n=100,method='inclusive')[94]
def flight(i,p):
    d=OUT/f'mixcdef-5-{i}-90-g1-aq15-cdef{p}'
    m=read(d/'results.json')
    assert m['trace_sha256']==sha(d/'stream.csv')
    r=rows(d/'stream.csv')
    assert len(r)==90 and m['frames']==90 and m['pictures']==90 and m['late']==0
    assert m['last_bytes']==90*487424 and m['binary_sha256']==(HERE/'binary.sha256').read_text().split()[0]
    assert all(int(x['bytes'])<=3333 for x in r)
    assert all(sum(int(x['bytes'])for x in r[j:j+30])<=100000 for j in range(61))
    return m,r
def schedule(r,cycles,model,lanes,pad,extra):
    ms=[];late=[];dur=[];jobs=[];peak=0;busy=link=0;wire=deque();buf=0;waits=[];idle=[]
    active=[1792-int(x['skipped'])for x in r]
    for j,x in enumerate(r):
        t=j*1000/30
        # Hardware encode time and nominal 2.4 ms host allowance from the direct test.
        service=float(x['service_ms'])-pad
        assert service>0
        job=lambda a:math.ceil(4*a/lanes)*cycles*0.000012
        waits.append(max(0,busy-t))
        start=max(t,busy)
        if model=='serial' and not int(x['key']):service+=job(active[j-1])
        ready=start+service
        # Model the 800000 bit/s wall-clock admission policy for complete packets.
        # This charges all AV1 bytes for a full second after the tail.
        size=int(x['bytes'])
        while wire and wire[0][0]<=ready:buf-=wire.popleft()[1]
        if buf+size>100000:
            while buf+size>100000:
                ready=max(ready,wire[0][0]);buf-=wire.popleft()[1]
        wire.append((ready+1000,size));buf+=size;peak=max(peak,buf)
        link=max(link,ready)+size*.01
        background=(job(active[j])+extra if model=='background' else 0.)
        jobs.append(background)
        busy=ready+background
        idle.append(t+1000/30-busy)
        ms.append(link-t)
        dur.append(ready-t)
    return dict(model=model,lanes=lanes,transport_credit_ms=pad,reserve_ms=extra,frames=len(r),peak_admitted_B=peak,
        background_peak_ms=max(jobs),headroom_min_ms=min(idle),p95_ready_ms=p95(dur),p95_delay_ms=p95(ms),
        max_delay_ms=max(ms),deferred_starts=sum(x>1e-6 for x in waits),late=sum(x>50 for x in ms),late_plus5=sum(x>45 for x in ms))
def confirm(i,entry,base):
    # Apply actual receiver elapsed times to the admitted (never raw) AV1
    # timestamps. Reuse scores only if every output tick is identical.
    admitted=rows(OUT/f'mixcdef-5-{i}-90-g1-aq15-cdef0/admitted.csv')
    res=read(OUT/f'{entry}-{i}.json')
    assert res['obu_sha256']==base['obu_sha256']and res['picture_count']==90
    for f,h in res['identities'].items():assert sha(HERE/f)==h
    for key in ('filter','copy'):
        finished=0;ends=[];delays=[];changes=[]
        for j,(packet,ns) in enumerate(zip(admitted,res['elapsed_ns'][key],strict=True)):
            finished=max(finished,float(packet['arrival_ms']))+ns/1e6
            ends.append(finished)
            t=j*1000/30
            idx=bisect_right(ends,t+50)-1
            if idx!=j:changes.append([j,idx])
            delays.append(finished-t)
        q=res['full'][key]
        assert changes==res['display_changes'][key]
        assert q['late']==sum(d>50 for d in delays)
        assert q['late_plus5']==sum(d>45 for d in delays)
    return res
def main():
    proofs=[read(p)for p in OLD.glob('*/kernel.json')]
    assert len(proofs)==2 and set(r['nominal_cycles']for r in proofs)=={176}
    summary=[];delay=[]
    for scene in ['01','02']:
        base,a=flight(scene,0);cdef,r=flight(scene,51)
        assert [x['frame_id']for x in a]==[x['frame_id']for x in r]
        assert base['source_sha256']==cdef['source_sha256']and base['filtered_sha256']==cdef['filtered_sha256']
        paired=confirm(scene,'paired',base)
        guarded=confirm(scene,'guarded',base)
        for choice,u,rate in [('base',base,base),('in_loop_ideal',cdef,cdef),('receiver',paired['full']['filter'],base),
                              ('receiver_second_run',guarded['full']['filter'],base)]:
            summary.append(dict(scene=scene,test=choice,frames=90,
                **{k:u[k]for k in ['d50_vmaf','d50_neg','d50_ssim','psnr_y','psnr_cb','psnr_cr','late']},
                **{k:rate[k]for k in ['bps','peak_frame_bytes','max_rolling_bytes','obu_sha256']}))
        def run(model,lanes,pad,reserve):
            delay.append(dict(scene=scene,**schedule(r,176,model,lanes,pad,reserve)))
        for pad in (0.,(3133440-1150976)*.000004):
            run('ideal',0,pad,0.)
            for k in (1,2,4):run('serial',k,pad,0.)
            for k in (1,2):
                for reserve in (2.,4.,6.):run('background',k,pad,reserve)
    save(OUT/'summary.csv',summary)
    save(OUT/'cdef-latency.csv',delay)
    for s in delay[:len(delay)//2]:
        o=next(t for t in delay if t['scene']=='02'and all(t[k]==s[k]for k in ('model','lanes','transport_credit_ms','reserve_ms')))
        print(s['model'],s['lanes'],round(s['transport_credit_ms'],3),s['reserve_ms'],s['late']+o['late'],s['late_plus5']+o['late_plus5'],s['deferred_starts']+o['deferred_starts'],round(min(s['headroom_min_ms'],o['headroom_min_ms']),3))
if __name__=='__main__':main()
