"""Exploratory flight-only pairs on the already verified F and H images."""
from receiver_report import *

LABELS=['g001c5q15k'+s for s in ('90a','45a','60a','60d')]

def prepare():
    for a in 'FH':
        original=config('radio'+a)
        checked(original)
        d=original.copy()
        assert d['complete'] and not d.get('camera') and d['modes']==['g001c5q15k45j']
        d.update(scenes=['01','02'],prefix='extra'+a,modes=LABELS if a=='F' else LABELS[::-1])
        target=BASE/(d['prefix']+'.json')
        if target.exists():assert d==read(target)
        else:save(target,d)
        print(checked(config(d['prefix'])),d['prefix'],len(list(trials(d))))

def summarize_extras():
    compile('extra',['extraF','extraH'],flights=True)
    table=[];details=[]
    for stem in ('control','extra','final'):
        source=read(OUT/(stem+'_sessions.json'))
        for a in 'FH':
            for lab in sorted({x['entry'] for x in source if x['arch']==a}):
                entries=[x for x in source if x['arch']==a and x['entry']==lab and x['scene'] in ('01','02')]
                assert [x['scene']for x in entries]==['01','02']
                q=[];data=[]
                for ep in entries:
                    d=N/ep['file']
                    item=load_item(d)
                    rx=read(d/'receiver.json')
                    assert all(rx[k]==v for k,v in read(N/'astra/frozen.json').items())
                    assert rx['obu_sha256']==ep['bitstream_sha256']
                    q.append(item)
                    data.append((ep,d,rx,item[2]))
                for part in ('full','holdout'):
                    r=extra(q,part+'_flight')
                    track=tracking(data,part,'flight')
                    for method in ('current','filter'):
                        z=combine(data,part,method,'flight')
                        key=dict(run=stem,arch=a,entry=lab,scope=part+'_flight',process=method)
                        table.append(dict(**key,keys=r['keys'],source_kbps=r['kbps'],peak_30_bytes=r['max_rolling_bytes'],
                            worst_packet=r['peak_bytes'],vmaf=r['held_vmaf'],neg=r['held_neg'],ssim=r['held_ssim'],
                            raw_d50=r['d50_vmaf'],plain_tracks=track['plain'],motion_tracks=track['motion'],track_targets=track['track_ref'],
                            **{k:z[k] for k in ('d50_vmaf','d50_neg','d50_ssim','delay_p95','late','after5','word_match','object_match')}))
                        for ep,d,rx,t in data:
                            score=rx[part][method]
                            details.append(dict(**key,scene=ep['scene'],**{k:score[k]for k in ('d50_vmaf','d50_neg','d50_ssim','ms_p95','late')}))
    assert len(table)==48
    report.write('flight_comparison',table)
    report.write('flight_details',details)
    for q in table:
        if q['process']=='filter' and q['scope']=='holdout_flight':
            print(q['arch'],q['run'],q['entry'][-3:],*[round(q[k],4)for k in ('d50_vmaf','d50_neg','d50_ssim','plain_tracks','late')])

if __name__=='__main__':
    if sys.argv[1:]==['--stage']:prepare()
    else:summarize_extras()
