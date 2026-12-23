"""Rebuild tables from verified physical measurements, excluding tuning prefixes in the reserved comparisons."""
from shared import *
import numpy as np
from duel import report as report
from duel.common import SAVED
from statistics import mean
from bisect import bisect_right
import argparse,math
OUT.mkdir(exist_ok=True)
report.OUT=OUT
report.held=lambda tick:tick>=540
def load_item(dst):
    for f,h in read(dst/'verified.json').items():assert digest(dst/f)==h
    m,r,t,v=(read(dst/(x+'.json')) for x in ('encode','score','scores','audit'))
    a=m['arch']; idx=m['scene'];label=m['entry'];exp=m['experiment']
    cfg=config(exp)
    assert digest(ROOT/cfg['route']/'routed.bit')==cfg['image']==m['image']
    assert v['pictures']==r['coded']==r['decoded']==len(t['selected'])
    assert v['obu_sha256']==m['obu_sha256']==r['stream_sha256']==read(dst/'quality.json')['stream.obu']
    assert v['keys']==m['keys'] and m['native_sha256']==v['raw'] and v['submitted']==m['submitted_sha256']
    assert not (dst/'stream.obu').exists() and not (dst/'live.i420').exists()
    assert m['policy_lock']==verify_lock(a) and a==cfg['a']
    if not m['live'] and m['timeline']==int(PICS[idx]['frames']):
        assert r['src_sha256']==PICS[idx]['src_sha256'] and m['native_sha256']==PICS[idx]['native_sha256']
    with (dst/'stream.csv').open() as f:rows=list(csv.DictReader(f))
    assert len(rows)==len(t['bytes'])==v['pictures']
    assert [int(x['bytes']) for x in rows]==t['bytes']
    assert [float(x['ready_ms']) for x in rows]==t['service_ms']
    if m.get('paced'):
        start=int(rows[0]['scheduled_ns'])
        expected=[(int(x['done_ns'])-start)/1e6 for x in rows]
    elif m['live']:
        start=m['capture']['raw'][0]['dequeue_ns']
        expected=[(int(x['done_ns'])-start)/1e6 for x in rows]
    else:
        expected=[];t0=0.
        for j,x in enumerate(rows):
            t0=max(j*1000/30,t0)+float(x['ready_ms'])
            expected.append(t0)
    arrival=[];link=0.0
    for ready,b,x in zip(expected,t['bytes'],rows):
        if m.get('split') and int(x['head_bytes']):
            head=int(x['head_bytes'])
            link=max(link,(int(x['first_ns'])-start)/1e6)+head/98
            b-=head
        link=max(link,ready)+b/98;arrival.append(link)
    assert np.allclose(t['arrival_ms'],arrival,atol=1e-7,rtol=0)
    ticks=([(f['dequeue_ns']-start)/1e6 for f in m['capture']['raw']] if m['live'] else [j*1000/30 for j in range(m['timeline'])])
    assert all(abs(arrival[j]-ticks[k]-t['delay_ms'][j])<1e-6 for j,k in enumerate(t['selected']))
    shown=[-1,*t['selected']]
    assert t['d50_source']==[shown[min(bisect_right(t['selected'],j),bisect_right(arrival,stamp+50))] for j,stamp in enumerate(ticks)]
    wins=read(dst/'windows.json') if (dst/'windows.json').exists() else []
    if not wins and not m['live']:wins=[dict(tick=m['timeline']//2,**t['deadline_tasks'])]
    return m,r,t,v,rows,wins
def hardware(m):
    a=m['arch'];session=N/'logs'/m['session']
    origin=read(session/'audit.json')
    assert not origin['issues']
    for k,h in (('trial',m['image']),('rollback',SAVED)):
        data=read(session/(k+'-receipt.json'))
        assert data['exit']==0 and data['sha256']==digest(data['image'])==h
        assert data['load_verified'] and not data['flash_programmed'] and data['part']=='LFCPNX-100'
    route=origin['route']; directory=Path(route['path'])
    c=route.get('timing',route)['corners']
    slack={k+'_ns':v['worst']['slack_ns'] for k,v in c.items()}
    assert min(slack.values())>=0 and len(slack)==3
    assert (directory/'routed.twr').read_text().count('Timing Errors: 0 endpoints')==3
    assert 'drc returned with no errors or warnings' in (directory/'drc.log').read_text()
    fields=['SLICE registers','LUT4s','Block RAMs','Large RAMs','Multipliers (18x18)','ACC54']
    usage=dict(zip(['FF','LUT4','EBR','LRAM','MULT18','ACC54'],[origin['map']['resources'][f]['used'] for f in fields]))
    return dict(arch=a,route=str(directory.relative_to(ROOT)),bitstream=m['image'],
       **usage,**slack,report=digest(directory/'routed.twr'),drc=digest(directory/'drc.log'),
       codec_MHz=c['setup_hot']['codec_clk']['target_MHz'],dma_MHz=c['setup_hot']['dma_clk']['target_MHz'])
def extra(items,scope):
    q=report.aggregate(items,scope)
    q['pace']='live' if items[0][0]['live'] else '30 Hz' if items[0][0].get('paced') else 'unpaced'
    q['image']=items[0][0]['image']
    assert all(m['image']==q['image'] for m,*_ in items)
    q['camera_gaps']=sum(m['capture'].get('source_gaps',0) for m,*_ in items)
    q['incomplete_usb_slots']=sum(m['capture'].get('incomplete_usb_slots',0) for m,*_ in items)
    q['late_scored']=sum(int(ms>50) for m,r,t,*_ in items for j,ms in enumerate(t['delay_ms']) if not scope.startswith('holdout') or t['selected'][j]>=540)
    q['late33']=sum(r['d33_late'] for m,r,*_ in items)
    q['late67']=sum(r['d67_late'] for m,r,*_ in items)
    q['blank']=sum(r['d50_blank'] for m,r,*_ in items)
    q['unused']=sum(r['d50_unused'] for m,r,*_ in items)
    if not any(m['live']for m,*_ in items):
        assert q['unused']==q['blank']+q['repeats']
    q['max_rolling_bytes']=round(q['peak_30_kbps']*125)
    q['peak_completed_second']=max(sum(t['bytes'][bisect_right(ts,end-10**9):j+1]) for m,r,t,v,rows,w in items
        for ts in [[int(x['done_ns']) for x in rows]] for j,end in enumerate(ts)) if q['pace']!='unpaced' else None
    q['wire_peak_ms']=q['peak_bytes']/98
    q['guarded']=bool(items[0][0].get('guard'))
    if q['guarded']:
        assert q['peak_completed_second']<=98000
        q['split_count']=sum(int(x.get('head_bytes',0))>0 for m,r,t,v,rows,w in items for x in rows)
        q['peak_payload_second']=0
        for m,r,t,v,rows,w in items:
            ts=[];count=[0]
            for x in rows:
                head=int(x.get('head_bytes',0))
                for when,b in [(int(x.get('first_ns',0)),head),(int(x['done_ns']),int(x['bytes'])-head)]:
                    if b:
                        ts.append(when);count.append(count[-1]+b)
                        q['peak_payload_second']=max(q['peak_payload_second'],count[-1]-count[bisect_right(ts,when-10**9)])
            assert ts==sorted(ts)
        assert q['peak_payload_second']<=98000
        waits=[(int(x['done_ns'])-int(x['produced_ns']))/1e6 for m,r,t,v,rows,w in items for x in rows]
        q['gate_ms_max']=max(waits)
        q['gate_ms_p95']=report.p95(waits)
        q['gate_over_100us']=sum(x>.1 for x in waits)
        q['raw_ready_p95']=report.p95((int(x['produced_ns'])-int(x['start_ns']))/1e6 for m,r,t,v,rows,w in items for x in rows)
    q['schedule_p95']=report.p95((int(x['start_ns'])-int(x['scheduled_ns']))*1e-6 for m,r,t,v,rows,w in items for x in rows) if q['pace']=='30 Hz' else None
    q['cadence']=period(q['entry'])
    q['net_kbps']=784
    q['target_over_3250']=sum(b>3250 for _,_,t,*_ in items for b in t['bytes'])
    q['over_3266']=sum(b>3266 for _,_,t,*_ in items for b in t['bytes'])
    q['rolling_over_98k']=sum(sum(t['bytes'][j:j+30])>98000 for _,_,t,*_ in items for j in range(len(t['bytes'])-29))
    return q
def compile(stem,exps,pressure=False,cameras=(),flights=False):
    entries={};images={};events=[];rows=[];summary=[];live=[];inputs={}
    for exp in exps+list(cameras):
        for dst in sorted((N/'records').glob(exp+'-*/*/*')):
            if not (dst/'verified.json').exists():continue
            if exp in cameras and dst.name!='cam':continue
            item=load_item(dst)
            m,r,t,v,stream,_=item
            assert m['experiment']==exp
            a,p,i=m['arch'],m['entry'],m['scene']
            if m['image'] not in images:images[m['image']]=hardware(m)
            event=dict(session=m['session'],arch=a,scene=i,entry=p,frames=v['pictures'],
                       source_sha256=r['src_sha256'],input_sha256=v['raw'],filtered_sha256=v['submitted'],
                       bitstream_sha256=v['obu_sha256'],decoder_sha256=v['decoded_sha256'],keys=len(v['keys']),cuts=len(v['cuts']),
                       file=str(dst.relative_to(N)),receipts=digest(dst/'verified.json'),generation_start=v.get('generation_start'),
                       generation_end=v.get('generation_end'),bytes_written=v.get('written_bytes'),bytes_readback=v.get('verified_bytes'),bytes_prior=v.get('prior_bytes'))
            events.append(event)
            if m['live']:
                live.append(extra([item],'camera'))
            else:
                identity=(v['raw'],r['src_sha256'])
                assert inputs.setdefault(('keys',i,period(p)),v['keys'])==v['keys']
                variant_id=(i,'e' if variant(p)=='a' else variant(p))
                assert inputs.setdefault(variant_id,v['submitted'])==v['submitted']
                assert inputs.setdefault(i,identity)==identity
                group=entries.setdefault((a,p),{})
                assert i not in group,(a,p,i)
                group[i]=item
    for (a,p),items in entries.items():
        assert set(items)==({'01','02'} if pressure or flights else set(PICS)),(a,p,set(PICS)-set(items))
        for focus in (['screen'] if pressure else ['full','holdout']):
            for i in items:rows.append(dict(scene=i,name=PICS[i]['name'],**extra([items[i]],focus)))
            for suffix,ids in [('flight',('01','02'))]+([] if pressure or flights else [('suite',PICS)]):
                summary.append(extra([items[i] for i in ids],focus+'_'+suffix))
    for session in {e['session'] for e in events if e['arch']=='H'}:
        seq=sorted((e for e in events if e['session']==session),key=lambda e:e['generation_start'])
        prior=0
        for e in seq:
            assert e['generation_start']==prior+1 and e['generation_end']==prior+e['frames']
            prior=e['generation_end']
    assert entries
    for name,data in [('sessions',events),('hardware',list(images.values())),('summary',summary),('scenes',rows),('camera',live)]:
        if data:report.write(stem+'_'+name,data)
    for d in summary+live:
        print(d['arch'],d['entry'],d['scope'],'%.3f %.3f %.5f  %.1f / %.1f kb/s  %.2fms p95 %d late'%(d['d50_vmaf'],d['d50_neg'],d['d50_ssim'],d['kbps'],d['peak_kbps'],d['delay_p95'],d['late']))
if __name__=='__main__':
    assert __debug__
    p=argparse.ArgumentParser()
    p.add_argument('name')
    p.add_argument('experiments',nargs='+')
    p.add_argument('--screen',action='store_true')
    p.add_argument('--cameras',nargs='+',default=[])
    x=p.parse_args()
    compile(x.name,x.experiments,x.screen,x.cameras)
