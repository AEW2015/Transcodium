"""Reconcile all LPDDR4 frame counters against volatile load sessions in order."""
from pathlib import Path
from collections import Counter
import json,csv,sys,re
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from E.bench.verify_lpddr import telemetry
from E.bench.measurements import ROOT,OUT,E,jread,table,sha

def reconcile(session):
    base=ROOT/session['folder']
    load=jread(base/'trial-receipt.json')
    assert load['load_verified'] and not load['flash_programmed'] and load['exit']==0
    assert session['restored'] and load['sha256']==sha(Path(load['image']))==session['image']
    total=Counter()
    trials=[]
    for line in (base/'capture.log').read_text().splitlines():
        entry=re.match(r'^(board[HK]\S+) (\d+) packets\b',line)
        if not entry:continue
        folder=E/entry[1]
        meta=jread(folder/'encode.json')
        assert meta['image']==session['image'] and meta['arch']==session['arch']
        assert meta['trace_sha256']==sha(folder/'stream.csv')
        with (folder/'stream.csv').open() as f:rows=list(csv.DictReader(f))
        assert len(rows)==int(entry[2])==len(meta['source_frames'])
        stats=telemetry(rows,meta['width'],meta['height'])
        assert stats['generation_start']==1+total['pictures'],(entry[1],stats['generation_start'],total)
        assert stats['generation_end']==len(rows)+total['pictures']
        assert all(int(row['requests'])==1 and int(row['read_bytes'])==int(row['write_bytes'])==0 for row in rows)
        total.update(pictures=len(rows),keys=sum(int(row['key']) for row in rows),captures=1,
                     responses=sum(int(row['write_replies']) for row in rows))
        total.update({k:v for k,v in stats.items() if k.endswith('_bytes')})
        trials.append(dict(session=base.name,scene=entry[1],pictures=len(rows),
                           max_first_cycles=max(int(row['max_first_latency']) for row in rows),**stats))
    assert trials and total['written_bytes']==total['verified_bytes']
    return dict(arch=session['arch'],session=base.name,image=session['image'],**total,
                max_first_cycles=max(r['max_first_cycles'] for r in trials)),trials

if __name__=='__main__':
    sessions=[];events=[]
    for s in jread(OUT/'sessions.json'):
        if s['arch'] not in 'HK':continue
        summary,rows=reconcile(s)
        sessions.append(summary)
        events.extend(rows)
    recorded={str(Path(x['path']).relative_to('evidence')) for x in jread(OUT/'input-manifest.json')
              if x['arch'] in 'HK' and x['image']}
    assert len(events)==len(recorded) and {r['scene'] for r in events}==recorded
    if sessions:
        table('generations',events)
        table('commits',sessions)
