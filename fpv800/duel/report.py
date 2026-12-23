"""Produce matched tables solely from the physical sessions. Run after scorecard verification."""
from pathlib import Path
import sys,csv,json,re,os,math,statistics as st
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from duel.common import *
from vision.score import summarize
import numpy as np
OUT=HERE/'results'
OUT.mkdir(exist_ok=True)
SCENES=[f'{i:02}' for i in range(1,17)]
QUAL=('held_vmaf','held_neg','held_ssim','d50_vmaf','d50_neg','d50_ssim')
retired={}
if (OUT/'removed-current.csv').is_file():
    with (OUT/'removed-current.csv').open() as f:
        retired={r['path']:r for r in csv.DictReader(f)}
    assert len(retired)==98
def write(name,rows):
    (OUT/(name+'.json')).write_text(json.dumps(rows,indent=1,allow_nan=False)+'\n')
    with (OUT/(name+'.csv')).open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader();w.writerows(rows)
def directory(a,p,i):
    return E/name(a,p,i=='cam')/(a+'-480p30')/i
def load(a,p,i):
    d=directory(a,p,i)
    m,r,t,ev=[read(d/(x+'.json')) for x in ('encode','score','scores','audit')]
    for file,expected in read(d/'quality.json').items():
        if file=='stream.obu' and retired and not (d/file).exists():
            note=retired[str((d/file).relative_to(ROOT))]
            assert note['prior_sha256']==expected==m['obu_sha256']
            assert int(note['bytes_before'])==sum(t['bytes']) and int(note['bytes_after'])==0
        else:assert digest(d/file)==expected
    assert m['image']==ROUTES[a][2] and r['stream_sha256']==ev['obu_sha256']==m['obu_sha256']
    assert m['native_sha256']==ev['raw'] and m['submitted_sha256']==ev['submitted']
    assert m['keys']==ev['keys'] and len(t['selected'])==ev['pictures']==r['decoded']
    assert m['entry']==p and m['scene']==r['scene']==i and m['arch']==a and m['policy_lock']==verify_lock(a)
    if i!='cam':
        with (ROOT/'reports/manifest.csv').open() as f:
            ref,=[x for x in csv.DictReader(f) if x['id']==i]
        assert ref['sha256']==r['src_sha256']
    with (d/'stream.csv').open() as f:rows=list(csv.DictReader(f))
    assert len(rows)==ev['pictures'] and r['coded']==len(rows)
    windows=read(d/'windows.json') if i!='cam' else []
    return (m,r,t,ev,rows,windows)
def mean(x):return float(st.mean(x))
def p95(x):return float(np.percentile(list(x),95))
def aggregate(items,scope):
    a,p=items[0][0]['arch'],items[0][0]['entry']
    q={k:[] for k in QUAL}
    focus=scope.startswith('holdout')
    present=duration=skips=fresh=repeat=uv_abs=uv_sq=keys=cuts=drops=total_bytes=peak=fail=checks=late=delay5=delay3=readwrite=logic=packets=transfers=secs=uv_count=0
    budget30=[];ready=[];delay=[];cpu=[];prep=[];wins=[];gain=Counter();peaks=[];excess=0
    for m,r,t,ev,rows,windows in items:
        assert m['arch']==a and m['entry']==p
        n=m['timeline'];use=[i for i in range(n) if held(i) or not focus]
        present+=len(use)
        for k in QUAL:q[k].append(mean(t[k][j] for j in use))
        for win in windows:
            if not focus or all(held(j) for j in range(win['tick'],win['tick']+11)):wins.append(win)
        if m['live']:wins.append(t['deadline_tasks'])
        indexes=[j for j,v in enumerate(t['selected']) if held(v) or not focus]
        uv_count+=len(indexes)*W*H//2
        uv_abs+=sum(ev['uv_abs'][j] for j in indexes)
        uv_sq+=sum(ev['uv_sq'][j] for j in indexes)
        # Compliance and latency use complete contiguous recordings, even for quality subsets.
        duration+=m['wall_s'] if m['live'] else n/30
        secs+=(len(rows)-1)/m['actual_fps']
        packets+=len(rows)
        keys+=len(m['keys']);cuts+=len(ev['cuts'])
        drops+=r['decoder_drops'];skips+=r['encode_skips']
        total_bytes+=sum(t['bytes'])
        peak=max(peak,r['peak_bytes']);peaks.append(r['peak_kbps'])
        checks+=len(rows) if m['live'] else len(rows)-29
        fail+=r['window_fail'];excess+=r['over_picture']
        budget30.extend(sum(t['bytes'][j:j+30]) for j in range(len(rows)-29))
        fresh+=r['d50_fresh'];repeat+=r['d50_repeats']
        ready.extend(t['service_ms']);delay.extend(t['delay_ms'])
        prep.extend(int(x['policy_ns'])*1e-6 for x in rows)
        cpu.extend(int(x['cpu_ns'])*1e-6 for x in rows)
        gain.update(int(x['gain']) for x in rows)
        prior=ev['last_bytes']*(len(rows)-len(m['keys']))//len(rows)
        logic+=ev['last_bytes']+prior
        if a=='H':
            assert prior==ev['prior_bytes']
            readwrite+=prior+ev['written_bytes']+ev['verified_bytes']
    assert len(ready)==len(delay)==packets
    return dict(arch=a,entry=p,scope=scope,scenes=len(items),scored_frames=present,
        **{k:mean(v) for k,v in q.items()},uv_mae=uv_abs/uv_count,uv_psnr=10*math.log10(255**2*uv_count/uv_sq),
        **summarize(wins),packets=packets,keys=keys,cuts=cuts,inter=packets-keys,
        kbps=.008*total_bytes/duration,peak_kbps=max(peaks),window_fail=fail,checks=checks,peak_bytes=peak,over_picture=excess,
        peak_30_kbps=.008*max(budget30),checks_30=len(budget30),fail_30=sum(v>100000 for v in budget30),
        service_p95=p95(ready),dma_p95=p95(float(row['dma_ms']) for _,_,_,_,rows,_ in items for row in rows),
        delay_p95=p95(delay),delay_max=max(delay),prep_p95=p95(prep),cpu_mean=mean(cpu),
        after3=sum(d>47 for d in delay),after5=sum(d>45 for d in delay),late=sum(d>50 for d in delay),
        fresh=fresh,repeats=repeat,encode_skips=skips,decoder_drops=drops,
        receipt_fps=(packets-len(items))/secs,encoded_fps=packets/duration,
        logical_MBps=logic/duration/1e6,axi_MBps=readwrite/duration/1e6,gains=' '.join(f'{k}x{v}' for k,v in sorted(gain.items())))
def sessions():
    sessions=[];events=[];impl=[]
    for a in 'FH':
        matches=[s for s in E.glob('session-duel'+a+'-*') if (s/'trial-receipt.json').exists()]
        base,=matches
        for phase,expected in [('trial',ROUTES[a][2]),('rollback',SAVED)]:
            path=base/(phase+'-receipt.json')
            doc=read(path)
            assert doc['load_verified'] and not doc['flash_programmed'] and doc['exit']==0
            assert doc['sha256']==digest(doc['image'])==expected and doc['part']=='LFCPNX-100'
        num=0;seq=[]
        for line in (base/'capture.log').read_text().splitlines():
            event=re.match(r'^(duel[FH]\S+) (\d+) packets\b',line)
            if not event:continue
            d=E/event[1];ev=read(d/'audit.json');m=read(d/'encode.json')
            assert m['image']==ROUTES[a][2] and ev['pictures']==int(event[2])
            if a=='H':
                assert ev['generation_start']==num+1 and ev['generation_end']==num+ev['pictures']
            seq.append(event[1]);num+=ev['pictures']
            events.append(dict(arch=a,session=base.name,case=event[1],scene=m['scene'],entry=m['entry'],packets=ev['pictures'],
                raw=ev['raw'],submitted=ev['submitted'],stream=ev['obu_sha256'],audit=digest(d/'audit.json'),
                receipt=digest(d/'encode.json'),trace=digest(d/'stream.csv'),score=digest(d/'scores.json'),
                decoded=ev['decoded_sha256'],first=ev.get('generation_start'),last=ev.get('generation_end'),
                ddr_prior_bytes=ev.get('prior_bytes',0),ddr_writes=ev.get('written_bytes',0),ddr_readback=ev.get('verified_bytes',0)))
        assert len(set(seq))==len(seq)==49
        sessions.append(dict(arch=a,folder=str(base.relative_to(ROOT)),image=ROUTES[a][2],restored=SAVED,cases=len(seq),
                             packets=num,lock=verify_lock(a),trial=digest(base/'trial-receipt.json'),rollback=digest(base/'rollback-receipt.json')))
        info,=[r for r in read(ROOT/'E/results/implementation.json') if r.get('sha256')==ROUTES[a][2]]
        assert info['violations']==info['mpw_errors']==0
        assert digest(ROOT/info['directory']/'routed.twr')==info['timing_sha256']
        impl.append(info)
    write('implementation',impl);write('sessions',sessions);write('cases',events)
def main():
    sessions()
    cases=[];groups=[];camera=[];windows=[];comparisons=[];results={}
    for a in 'FH':
        for p in (*AGENTS,'control'):
            items=[]
            for i in SCENES:
                item=load(a,p,i);items.append(item)
                m,r,t,ev,rows,wins=item
                prior=results.setdefault(i,{})
                assert all(m['native_sha256']==o['native_sha256'] and m['keys']==o['keys'] for o in prior.values())
                if a=='H':assert m['submitted_sha256']==prior['F',p]['submitted_sha256']
                prior[a,p]=m
                windows.extend(dict(entry=p,held=all(held(j) for j in range(win['tick'],win['tick']+11)),**win) for win in wins)
                for scope in ['holdout','complete']:
                    cases.append(dict(scene=i,title=m['name'],**aggregate([item],scope)))
            for scope,part in [('holdout-flight',items[:2]),('holdout-suite',items),('complete-flight',items[:2]),('complete-suite',items)]:
                groups.append(aggregate(part,scope))
        live=load(a,PEERS[a][0],'cam')
        m=live[0]
        camera.append(dict(source_gaps=m['capture']['source_gaps'],usb_incomplete=m['capture']['incomplete_usb_slots'],
                           source_fps=m['capture']['source_fps'],**aggregate([live],'camera')))
    rng=np.random.default_rng(800000)
    for scope in ('holdout','complete'):
        data={(v['arch'],v['entry'],v['scene']):v for v in cases if v['scope']==scope}
        for before,after in [(('F','sol'),('H','terra'))]+[(('F',p),('H',p)) for p in (*AGENTS,'control')]+[((a,'control'),(a,p)) for a in 'FH' for p in AGENTS]:
            sel=rng.integers(0,16,size=(20000,16))
            for k in QUAL:
                diff=np.array([data[(*after,i)][k]-data[(*before,i)][k] for i in SCENES])
                lo,hi=np.percentile(diff[sel].mean(axis=1),[2.5,97.5])
                comparisons.append(dict(scope=scope,before='/'.join(before),after='/'.join(after),metric=k,delta=float(diff.mean()),
                    lower=float(lo),upper=float(hi),positive=int((diff>0).sum()),negative=int((diff<0).sum()),
                    flight01=float(diff[0]),flight02=float(diff[1])))
    write('scenes',cases);write('summary',groups);write('camera',camera);write('windows',windows);write('paired',comparisons)
    for r in groups+camera:
        if r['scope'].startswith('complete'):continue
        print(r['scope'],r['arch'],r['entry'],*(round(r[k],4) for k in ('d50_vmaf','d50_neg','d50_ssim','kbps','late','window_fail','track_match')))
if __name__=='__main__':main()
