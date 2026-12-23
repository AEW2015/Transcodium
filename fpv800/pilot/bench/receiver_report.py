"""Pool real FPGA output replays with queueing and the measured receiver elapsed times."""
from results import *
from vision.score import summarize
def combine(items,part,method,focus):
    recs=[];lat=[];times=[];counts=[]
    lo=540 if part=='holdout' else 0
    for ep,d,rx,t in items:
        q=rx[part][method]
        recs.append(q)
        dt=rx['elapsed_ns'][method]
        done=0
        spans=[]
        for delay,i,ns in zip(t['arrival_ms'],t['selected'],dt,strict=True):
            done=max(delay,done)+ns/1e6
            if i>=lo:
                spans.append(done-i*1000/30)
                times.append(ns*1e-6)
        assert abs(report.p95(spans)-q['ms_p95'])<1e-6
        assert sum(v>50 for v in spans)==q['late'] and sum(v>45 for v in spans)==q['late_plus5']
        lat.extend(spans)
        counts.append(q['tasks'])
    return dict(arch=items[0][0]['arch'],scope=part+'_'+focus,process=method,scenes=len(items),frames=len(lat),
        repeats=sum(q['repeats'] for q in recs),blank=sum(q['blank'] for q in recs),
        unused=sum(q['pictures']-q['ticks']+q['blank']+q['repeats'] for q in recs) if part=='full' else None,
        **{k:(mean(q[k] for q in recs) if method!='track' else None) for k in ('d50_vmaf','d50_neg','d50_ssim','psnr_y','psnr_cb','psnr_cr')},
        late=sum(v>50 for v in lat),after5=sum(v>45 for v in lat),delay_p95=report.p95(lat),
        receiver_p95=report.p95(times),**summarize(counts))
def tracking(items,part,focus):
    # Same input queue and same ground truth for both tracking tests.
    counts={};steps={};corners={};used=[]
    for mode in ('plain','motion'):
        counts[mode]=[];steps[mode]=[];corners[mode]=[]
    coarse=[]
    for ep,d,rx,t in items:
        combined=zip(rx['windows']['track'],rx['windows']['motion'],rx['motion_elapsed_ns'],strict=True)
        for w0,w1,timer in combined:
            assert w0['tick']==w1['tick']==timer['tick']
            assert w0['source_sha256']==w1['source_sha256']
            assert w0['track_ref']==w1['track_ref'] and w0['track_found']==w1['track_found']
            if part=='holdout' and w0['tick']<540:continue
            for mode,window in [('plain',w0),('motion',w1)]:
                counts[mode].append(window)
                ns=timer[mode]
                assert len(ns['step_ns'])==10
                steps[mode].extend(x/1e6 for x in ns['step_ns'])
                corners[mode].append(ns['corners_ns']/1e6)
            used.extend(timer['motion']['used'])
            coarse.extend(x/1e6 for x in timer['motion']['coarse_ns'])
    pair=[summarize(counts[k]) for k in ('plain','motion')]
    a,b=pair
    return dict(arch=items[0][0]['arch'],scope=part+'_'+focus,windows=len(counts['plain']),steps=len(used),
        track_ref=a['track_ref'],found=a['track_found'],plain=a['track_match'],motion=b['track_match'],
        change=b['track_match']-a['track_match'],accepted=sum(used),coarse_p95_ms=report.p95(coarse),
        **{m+'_corners_ms':report.p95(corners[m]) for m in corners},**{m+'_p95_ms':report.p95(steps[m]) for m in steps})
def main(stem):
    sessions=read(OUT/(stem+'_sessions.json'))
    summary=[];per=[];track=[];detail=[]
    for a in sorted(set(k['arch'] for k in sessions)):
        data=[]
        for ep in sessions:
            if ep['arch']!=a or ep['scene']=='cam':continue
            d=N/ep['file']
            assert digest(d/'verified.json')==ep['receipts']
            rx=read(d/'receiver.json')
            assert digest(d/'receiver.json')==read(d/'verified.json')['receiver.json']
            for k,h in rx['source_receipts'].items():assert digest(d/k)==h
            assert rx['obu_sha256']==ep['bitstream_sha256'] and ep['source_sha256']==rx['source_sha256']
            t=read(d/'scores.json')
            for part,lo in [('full',0),('holdout',540)]:
                for k in ('d50_vmaf','d50_neg','d50_ssim'):
                    assert abs(rx[part]['original'][k]-mean(t[k][lo:]))<1e-6
            data.append((ep,d,rx,t))
        assert [item[0]['scene'] for item in data]==list(PICS)
        for part in ['full','holdout']:
            for f,rs in [('flight',data[:2]),('suite',data)]:
                track.append(tracking(rs,part,f))
            for row in data:
                i=row[0]['scene']
                detail.append(dict(scene=i,name=PICS[i]['name'],**tracking([row],part,'clip')))
            for method in ['copy','current','filter','track']:
                for f,rs in [('flight',data[:2]),('suite',data)]:
                    summary.append(combine(rs,part,method,f))
                for row in data:
                    i=row[0]['scene']
                    per.append(dict(scene=i,name=PICS[i]['name'],**combine([row],part,method,'clip')))
    report.write(stem+'_tracking',track)
    report.write(stem+'_tracking_clips',detail)
    report.write(stem+'_receiver',summary)
    report.write(stem+'_receiver_clips',per)
    for q in summary:
        if 'flight' in q['scope']:print(q['arch'],q['scope'],q['process'],round(q['d50_vmaf'],3) if q['d50_vmaf']!=None else '-',round(q['delay_p95'],3),q['late'],q['track_match'])
if __name__=='__main__':main(sys.argv[1])
