"""Check queue buildup from the measured timestamps and group consecutive missed deadlines."""
import csv,json,sys
from pathlib import Path
from itertools import groupby
from statistics import median
from results import OUT, N, read, digest, report

def inspect(path):
    m=read(path/'encode.json')
    assert digest(path/'stream.csv')==m['trace_sha256']
    rows=list(csv.DictReader((path/'stream.csv').open()))
    first=int(rows[0]['scheduled_ns'])
    deadline=0.
    times=[]
    for row in rows:
        packet=int(row['bytes'])
        head=int(row['head_bytes'])
        if head:deadline=max(deadline,(int(row['first_ns'])-first)*1e-6)+head/98
        deadline=max(deadline,(int(row['done_ns'])-first)*1e-6)+(packet-head)/98
        times.append(deadline-(int(row['scheduled_ns'])-first)*1e-6)
    if (path/'verified.json').exists():
        s=read(path/'scores.json')
        assert all(abs(x-y)<1e-6 for x,y in zip(times,s['delay_ms'],strict=True))
    for late,frames in groupby(range(len(rows)),key=lambda j:times[j]>50):
        if not late:continue
        sequence=list(frames)
        j=sequence[0]
        r=rows[j]
        def span(x,y):return (int(r[y+'_ns'])-int(r[x+'_ns']))*1e-6
        yield dict(experiment=m['experiment'],store=m['arch'],profile=m['entry'][-3:],scene=m['scene'],
            first=j,last=sequence[-1],pictures=len(sequence),max_delay_ms=max(times[k]for k in sequence),
            prior_ms=times[j-1] if j else None,first_ms=times[j],first_bytes=int(r['bytes']),
            start_lag_ms=span('scheduled','start'),dma_ms=float(r['dma_ms']),
            clip_dma_median_ms=median(float(x['dma_ms']) for x in rows),
            pre_gate_ms=span('start','produced'),gate_ms=span('produced','done'))

def summarize(paths):
    return [b for p in sorted(paths) for b in inspect(p)]
if __name__=='__main__':
    allruns=[]
    for prefix in ('tune','final','extra'):
        items=read(OUT/(prefix+'_sessions.json'))
        data=summarize(N/e['file'] for e in items)
        assert sum(b['pictures'] for b in data)==sum(s['late']for s in read(OUT/(prefix+'_summary.json')) if s['scope'] in ('screen_flight','full_flight','full_suite') and (prefix!='final' or s['scope']=='full_suite'))
        allruns.extend(data)
    report.write('bursts',allruns)
    print('Verified',len(allruns),'late bursts across all revised-image experiments')
    late=[]
    for rec in read(OUT/'final_sessions.json'):
        d=N/rec['file']
        rx=read(d/'receiver.json')
        raw=read(d/'scores.json')
        for path in ('current','filter'):
            done=0.;total=0
            for j,(arrival,ns) in enumerate(zip(raw['arrival_ms'],rx['elapsed_ns'][path],strict=True)):
                start=max(arrival,done)
                done=start+ns/1e6
                scheduled=j*1000/30
                if done-scheduled>50:
                    total+=1
                    late.append(dict(arch=rec['arch'],scene=rec['scene'],frame=j,process=path,
                        arrival_ms=arrival-scheduled,waiting_ms=start-arrival,service_ms=ns/1e6,
                        display_ms=done-scheduled))
            assert total==rx['full'][path]['late']
    report.write('display_late',late)
