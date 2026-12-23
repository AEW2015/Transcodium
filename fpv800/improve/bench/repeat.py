"""Repeat a single complete 11-position run after a host wakeup stall. Keep both results."""
from shared import *
def prepare():
    d=config('wideF')
    checked(d)
    assert d['route']=='F/build/stretch1' and d['complete'] and not d['camera']
    assert d['modes']==['g001c5q15a']
    d.update(prefix='repeatF',scenes=['03'],repeat='wideF')
    d['pinned']['improve/bench/wideF.json']=digest(BASE/'wideF.json')
    d['pinned']['improve/bench/repeat.py']=digest(Path(__file__))
    dest=BASE/'repeatF.json'
    if dest.exists():assert read(dest)==d
    else:save(dest,d)
    assert list(trials(d))==[('g001c5q15a','03',900,False)]
    print(checked(config('repeatF')))
def report_repeat():
    from results import load_item,extra,report
    rows=[]
    for prefix in ('wideF','repeatF'):
        cfg=config(prefix)
        checked(cfg)
        folder0=N/'records'/folder(cfg,cfg['modes'][0],'03')
        item=load_item(folder0)
        m,r,t,v,trace,windows=item
        stamp=(v['raw'],v['submitted'],v['keys'],v['cuts'],m['image'])
        if not rows:first=stamp
        assert first==stamp
        start=[(int(x['start_ns'])-int(x['scheduled_ns']))/1e6 for x in trace]
        j=start.index(max(start))
        q=extra([item],'full')
        rx=read(folder0/'receiver.json')['full']['filter']
        assert len(start)==900 and q['checks_30']==871 and 0==q['fail_30']==q['decoder_drops']==q['encode_skips']
        rows.append(dict(experiment=prefix,file=str(folder0.relative_to(N)),scene='03',name=PICS['03']['name'],
            bits=m['obu_sha256'],max_start_frame=j,max_start_lag_ms=start[j],dma_here_ms=float(trace[j]['dma_ms']),
            **{k:q[k] for k in ('kbps','dma_p95','delay_p95','delay_max','late','after5','repeats','unused','d50_vmaf','d50_neg','d50_ssim')},
            display_late=rx['late'],display_vmaf=rx['d50_vmaf']))
    report.write('repeat',rows)
    for r in rows:print(r['experiment'],r['max_start_lag_ms'],r['delay_p95'],r['late'],r['display_late'])
if __name__=='__main__':
    assert __debug__
    if sys.argv[1:]==['--stage']:prepare()
    else:report_repeat()
