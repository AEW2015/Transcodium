"""Derive the typeset rows from the checked numerical reports. Requires the fpv800 workspace."""
from pathlib import Path
import json,statistics,csv
HERE=Path(__file__).resolve().parent
DATA=HERE.parent/'results'
GEN=HERE/'generated'
GEN.mkdir(exist_ok=True)
def get(name):
    return json.loads((DATA/(name+'.json')).read_bytes())
def one(name,**kw):
    q,=[r for r in get(name)if all(r[k]==v for k,v in kw.items())]
    return q
def write(name,s):
    (GEN/(name+'.tex')).write_text(s.rstrip()+'\n')
def rows(name,rs):
    assert rs
    write(name,'\n'.join(' & '.join(map(str,r))+r'\\'for r in rs))
def f(v,n=2):return f'{v:,.{n}f}'
def display(a,s='full_suite',p='filter',run='final'):return one(run+'_receiver',arch=a,scope=s,process=p)
write('hctrl',f(display('H','full_flight','current','control')['delay_p95']))
suite=[];tasks=[];tracking=[];measure=[];matches=[]
for a in 'FH':
    r=one('final_summary',arch=a,scope='full_suite')
    assert r['packets']==14850 and r['keys']==350 and r['cuts']==31 and r['late']==0
    assert r['max_rolling_bytes']<=98000 and r['target_over_3250']==2
    assert r['peak_payload_second']==98000 and r['peak_completed_second']<=98000
    assert not r['decoder_drops'] and not r['encode_skips'] and round(r['receipt_fps'],3)==29.998
    measure.append([a,f(r['kbps']),f(r['receipt_fps'],3),f(r['dma_p95']),f(r['service_p95']),f(r['delay_p95']),f(r['max_rolling_bytes'],0)])
    for label,q in [('Unfiltered',r),('Fixed',display(a,p='current')),('Regional',display(a))]:
        suite.append([a+' / '+label,f(q['d50_vmaf']),f(q['d50_neg']),f(q['d50_ssim'],4),f(q['delay_p95']),q['late']])
    z=display(a);tk=one('final_tracking',arch=a,scope='full_suite')
    assert (z['track_ref'],z['object_ref'],z['word_ref'])==(23279,576,4442)
    tasks.append([a,*[f(n,0) for n in (z['track_match'],tk['plain'],tk['motion'],z['object_match'],z['word_match'])]])
    tracking.append([a,f(tk['found'],0),f(tk['plain'],0),f(tk['plain_p95_ms']),f(tk['motion_p95_ms']),f(tk['coarse_p95_ms']),f(tk['accepted'],0)])
    for scene in ('01','02'):
        v=one('final_receiver_clips',arch=a,scene=scene,scope='holdout_clip',process='filter')
        t=one('final_tracking_clips',arch=a,scene=scene,scope='holdout_clip')
        if scene=='02':assert t['plain']==v['object_match']==0 and t['track_ref']==168 and v['object_ref']==8
    for scope in ['full_flight','holdout_flight']:
        z=display(a,scope)
        assert z['late']==0 and z['delay_p95']<42
    assert round(display(a,'holdout_flight')['d50_vmaf'],2)=={'F':20.61,'H':20.62}[a]
for stem,rs in [('suite',suite),('tasks',tasks),('tracking',tracking),('throughput',measure)]:rows(stem,rs)
def sensitivity():
    lines=[]
    for v in [800,784,780,776,768,760,752]:
        d=[one('capacity',run='final',arch=a,scope='flight',net_kbps=v) for a in 'FH']
        lines.append([v,f(d[0]['reserved_percent'],1) + r'\%',*[f(x['delay_p95_ms'])for x in d],
                      *[f(x['late_50'],0)for x in d]])
    rows('sensitivity',lines)
sensitivity()
r=get('final_matched')
assert len(r)==16
for field in ['different_keys','different_aq','inter_mismatch_after_equal_last','different_lengths','same_OBU']:
    write(field,f(sum(x[field]for x in r),0))
print('Matched recordings',[(k,sum(q[k] for q in r))for k in ('different_keys','different_aq','inter_mismatch_after_equal_last','different_lengths','same_OBU')])
if (DATA/'flight_comparison.json').is_file():
    values=[]
    for code in ['90a','45a','45j','60a','60d']:
        z=[]
        for a in 'FH':
            def row(scope):return one('flight_comparison',run='final' if code=='45j' else 'extra',arch=a,
                process='filter',scope=scope,entry='g001c5q15k'+code)
            h=row('holdout_flight')
            z.append((h,row('full_flight')))
        values.append([code,z[0][0]['keys'],*[f(q['vmaf'])for q,y in z],
            *[f(q['d50_vmaf'])for q,y in z],*[f(q['d50_neg'])for q,y in z],*[y['late']for q,y in z]])
    rows('diagnostics',values)
    print('Diagnostics',values)
if (DATA/'receipts.json').is_file():
    receipts=get('receipts')
    assert sum(x['streams']for x in receipts)==144 and sum(x['frames']for x in receipts)==94680
    assert all(x['streams']==x['removed_streams']for x in receipts)
print('Checked paper estimates and generated tables.')
