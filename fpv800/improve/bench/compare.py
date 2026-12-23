"""Summarize full paced bench runs and measure every active AQ fallback transition."""
from results import *
def compare():
    assert __debug__
    matrix=[];modes=[];choices=[];used=set()
    prefixes={read(p)['experiment'] for p in (N/'records').glob('*/*/*/encode.json')}
    assert prefixes=={read(p)['prefix'] for p in BASE.glob('*.json') if 'prefix' in read(p)}
    for prefix in sorted(prefixes):
        cfg=config(prefix)
        if cfg.get('repeat'):
            assert prefix=='repeatF' and cfg['repeat']=='wideF' and cfg['scenes']==['03']
            continue
        if not cfg['complete']:continue
        a=cfg['a']
        for lab,i,n,live in trials(cfg):
            if live:continue
            folder0=N/'records'/folder(cfg,lab,i)
            assert (folder0/'verified.json').exists(),folder0
        choices.append((prefix,cfg))
    assert choices
    for prefix,cfg in sorted(choices,key=lambda c:({'host':9,'wide':11,'fine':15}[c[0][:-1]],c[0][-1])):
        assert not cfg['camera']
        tag=prefix
        report_set=OUT/(tag+'_summary.json')
        compile(tag,[prefix])
        import receiver_report
        receiver_report.main(tag)
        rcv=read(OUT/(tag+'_receiver.json'))
        hardware,=read(OUT/(tag+'_hardware.json'))
        for r in read(report_set):
            a=r['arch'];scope=r['scope']
            branch={x['process']:x for x in rcv if x['scope']==scope}
            assert set(branch)=={'copy','filter','track','current'}
            item={k:r[k] for k in ('arch','entry','scope','scored_frames','d50_vmaf','d50_neg','d50_ssim','kbps','track_ref','track_match','object_ref','object_match','word_ref','word_match','dma_p95','service_p95','delay_p95','delay_max','late','after5','peak_payload_second','max_rolling_bytes','encode_skips','decoder_drops')}
            item.update(experiment=prefix,route=cfg['route'],timing_scope='full recordings before receiver',display_scope=scope,
                late_scored=r['late_scored'],repeats=r['repeats'],blank=r['blank'],unused=r['unused'],
                display_repeats=branch['filter']['repeats'],display_blank=branch['filter']['blank'],
                display_unused=branch['filter']['unused'],old_display=branch['current']['d50_vmaf'],
                new_display=branch['filter']['d50_vmaf'],display_neg=branch['filter']['d50_neg'],display_ssim=branch['filter']['d50_ssim'],
                display_p95=branch['filter']['delay_p95'],display_late=branch['filter']['late'],display_late_plus5=branch['filter']['after5'],
                tracking_branch=branch['track']['track_match'],tracks_on_display=branch['filter']['track_match'],
                detected=branch['filter']['object_match'],words=branch['filter']['word_match'],LUT4=hardware['LUT4'],EBR=hardware['EBR'])
            matrix.append(item)
        used.add(prefix)
    for prefix in ['tuneF','tuneH',*sorted(used)]:
        cfg=config(prefix)
        for label,i,n,live in trials(cfg):
            if live or not label.endswith('a'):continue
            f=N/'records'/folder(cfg,label,i)
            payloads=[];fallback=False;flips=0;total=0
            for r in csv.DictReader((f/'stream.csv').open()):
                before=fallback
                if r['key']=='1':fallback=False;payloads.clear()
                elif fallback and len(payloads)>=8 and sum(payloads[-8:])>2450*8:fallback=False
                elif not fallback and len(payloads)>=16 and sum(payloads[-16:])<1800*16:fallback=True
                assert (int(r['frame_id'])>>40)&255==80+(9 if fallback else 15)
                flips+=int(before!=fallback);total+=int(fallback)
                payloads.append(int(r['bytes']))
            assert int(r['frame'])+1==n
            modes.append(dict(experiment=prefix,arch=cfg['a'],scene=i,name=PICS[i]['name'],pictures=n,fallback=total,changes=flips))
    report.write('adaptive',modes)
    report.write('comparison',matrix)
    print('PASS',sorted(used))
if __name__=='__main__':compare()
