"""Vary the net link budget while holding recorded packet admissions fixed."""
from pathlib import Path
import csv,json,hashlib
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'results'
def read(p):return json.loads(p.read_text())
def trace(d):
    h=read(d/'verified.json')
    for name in ('stream.csv','scores.json'):
        assert hashlib.sha256((d/name).read_bytes()).hexdigest()==h[name]
    rows=list(csv.DictReader((d/'stream.csv').open()))
    times=read(d/'scores.json')
    start=int(rows[0]['scheduled_ns'])
    assert times['selected']==list(range(len(rows)))
    items=[]
    for i,r in enumerate(rows):
        b=int(r['bytes'])
        head=int(r['head_bytes'])
        assert 0<=head<=b and b==times['bytes'][i]
        items.append(((int(r['first_ns'])-start)/1e6,head,(int(r['done_ns'])-start)/1e6,b-head,i*1000/30))
    assert np.allclose(serialize(items,800),times['delay_ms'],rtol=0,atol=1e-6)
    return items

def serialize(items,kbps):
    clock=0
    delays=[]
    for first,head,done,body,tick in items:
        if head:clock=max(first,clock)+head*8/kbps
        clock=max(done,clock)+body*8/kbps
        delays.append(clock-tick)
    return delays

def sweep(sessions):
    result=[]
    for a in 'FH':
        group=[s for s in sessions if s['arch']==a and s['scene']!='cam']
        assert [s['scene'] for s in group]==[f'{x:02}' for x in range(1,17)]
        streams=[trace(ROOT/s['file']) for s in group]
        prev=None
        for rate in (800,796,792,784,776,768,760,752,744,736,720):
            trials=[serialize(batch,rate) for batch in streams]
            all_times=np.concatenate(trials)
            assert prev is None or np.all(all_times>=prev-1e-7)
            prev=all_times
            for scope,values in (('flight',np.concatenate(trials[:2])),('suite',all_times)):
                result.append(dict(arch=a,scope=scope,net_kbps=rate,reserved_percent=(800-rate)/8,
                    frames=len(values),delay_p95_ms=float(np.percentile(values,95)),max_ms=float(np.max(values)),
                    late_50=int(np.sum(values>50)),late_plus5=int(np.sum(values>45))))
    return result

if __name__=='__main__':
    assert __debug__
    out=sweep(read(OUT/'final_sessions.json'))
    assert len(out)==44
    with (OUT/'capacity.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(out[0]))
        w.writeheader()
        w.writerows(out)
    print('PASS two-stage admission replay at 11 net link rates for each memory path')
