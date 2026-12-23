"""Replay measured prefix and tail admissions through a constant-rate link.

Run after results.py control and final. Each recording starts with an empty FIFO.
The recorded 98 kB/s gate and packet sizes remain fixed at every replay rate.
Delays exclude receiver processing. The original 784 kb/s replay must recover
the full recorded schedule, displayed source indexes and pre-display summary.
"""
import argparse
from bisect import bisect_right
import csv
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RATES = (800, 796, 792, 784, 780, 776, 768, 760, 752, 744, 720)
SCENES = [f'{i:02}' for i in range(1, 17)]

def read(p):
    return json.loads(p.read_text())

def digest(p):
    return sha256(p.read_bytes()).hexdigest()

def serialize(items, kbps):
    clock = 0.0
    delays = []
    for first, head, done, body, tick in items:
        if head:
            clock = max(first, clock) + head * 8 / kbps
        clock = max(done, clock) + body * 8 / kbps
        delays.append(clock - tick)
    return delays

def trace(d, session):
    receipt = d/'verified.json'
    assert digest(receipt) == session['receipts']
    manifest = read(receipt)
    for name in ('stream.csv', 'scores.json'):
        assert digest(d/name) == manifest[name]
    with (d/'stream.csv').open() as f:
        rows = list(csv.DictReader(f))
    times = read(d/'scores.json')
    assert len(rows) == session['frames'] == len(times['bytes']) > 0
    assert times['selected'] == list(range(len(rows)))
    start = int(rows[0]['scheduled_ns'])
    items = []
    last = start
    for i, r in enumerate(rows):
        n, head = int(r['bytes']), int(r['head_bytes'])
        first, done = int(r['first_ns']), int(r['done_ns'])
        assert int(r['scheduled_ns']) == start + i*10**9//30
        assert 0 <= head < n and n == times['bytes'][i]
        assert last <= first <= done
        last = done
        items.append(((first-start)/1e6, head, (done-start)/1e6, n-head, i*1000/30))
    delays = serialize(items, 784)
    arrival = [dt+item[-1] for dt, item in zip(delays, items, strict=True)]
    assert np.allclose(delays, times['delay_ms'], rtol=0, atol=1e-6)
    assert np.allclose(arrival, times['arrival_ms'], rtol=0, atol=1e-6)
    shown = [min(i, bisect_right(arrival, item[-1]+50)-1) for i,item in enumerate(items)]
    assert shown == times['d50_source'], d
    return items

def check_summary(row, summary):
    ref, = [s for s in summary if s['arch']==row['arch'] and s['scope']=='full_'+row['scope']]
    assert ref['entry'] == row['entry'] and ref['net_kbps'] == row['net_kbps'] == 784
    assert ref['packets'] == row['frames']
    assert ref['split_count'] == row['split_packets']
    assert abs(ref['delay_p95']-row['delay_p95_ms']) < 1e-6
    assert abs(ref['delay_max']-row['max_ms']) < 1e-6
    assert ref['late'] == row['late_50'] and ref['after5'] == row['late_plus5']

def sweep(root=ROOT):
    out = root/'results'
    results = []
    identities = {}
    for run in ('control','final'):
        sessions = read(out/(run+'_sessions.json'))
        summary = read(out/(run+'_summary.json'))
        for arch in 'FH':
            group = sorted((s for s in sessions if s['arch']==arch and s['scene']!='cam'),
                           key=lambda s:s['scene'])
            assert [s['scene'] for s in group] == SCENES
            entry, = {s['entry'] for s in group}
            for s in group:
                stamp = (s['frames'], s['source_sha256'], s['input_sha256'])
                assert identities.setdefault(s['scene'],stamp) == stamp
            streams = [trace(root/s['file'], s) for s in group]
            splits = [sum(item[1]>0 for item in batch) for batch in streams]
            previous = None
            for rate in RATES:
                trials = [serialize(batch,rate) for batch in streams]
                pooled = np.concatenate(trials)
                assert previous is None or np.all(pooled >= previous-1e-7)
                previous = pooled
                for scope, count, values in (('flight',2,np.concatenate(trials[:2])),
                                              ('suite',16,pooled)):
                    row = dict(run=run,arch=arch,scope=scope,net_kbps=rate,
                               reserved_percent=(800-rate)/8,frames=len(values),
                               delay_p95_ms=float(np.percentile(values,95)),
                               max_ms=float(np.max(values)),late_50=int(np.sum(values>50)),
                               late_plus5=int(np.sum(values>45)),entry=entry,
                               split_packets=sum(splits[:count]))
                    if rate==784:
                        check_summary(row,summary)
                    results.append(row)
    assert len(results)==88
    return results

def main(root=ROOT):
    assert __debug__
    rows = sweep(root)
    out = root/'results'
    (out/'capacity.json').write_text(json.dumps(rows,indent=1,allow_nan=False)+'\n')
    with (out/'capacity.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print('PASS 88 FIFO sensitivity rows. 784 kb/s matches all frame, selection and delay checks.')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pilot',type=Path,default=ROOT,help='pilot folder with records/ and results/')
    main(p.parse_args().pilot)
