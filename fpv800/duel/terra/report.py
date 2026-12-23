"""Collect matched full-requester screens. No held-out scenes or device calls."""
from tune import HERE,ROOT,sha,BIN,np,json,csv,bisect,hashlib,argparse,KeyPolicy,lpc7h
from policy import Policy
from pathlib import Path
from contextlib import nullcontext

def require(test,message):
    if not test:raise ValueError(message)

def read(path):return json.loads(path.read_text())
def table(path):
    with path.open() as f:return list(csv.DictReader(f))
def save(name,rows):
    with (HERE/name).open('w') as f:
        out=csv.DictWriter(f,fieldnames=rows[0].keys());out.writeheader();out.writerows(rows)
def path(idx,final,n):
    if not final and int(idx)>2:return ROOT/f'evidence/rtlH-shared-mv9/H-480p30/{idx}'
    folder=HERE/'runs'/f'dma-{"final" if final else "base"}-480-{idx}-00-{n}'
    extra=HERE/'runs'/f'extra-final-480-{idx}-00-{n}'
    if final and not (folder/'results.json').exists() and (extra/'results.json').exists():return extra
    return folder

def verify(idx,final,n):
    d=path(idx,final,n)
    archived=not final and int(idx)>2
    m=read(d/('encode.json' if archived else 'results.json'))
    require(m['scene']==idx and m['start']==0 and m['pictures']==n and m['width']==854 and m['height']==480,'wrong source')
    receipt_only=archived and not (d/'stream.obu').exists()
    if receipt_only:
        saved_score=read(d/'score.json')
        require(saved_score['decoded']==30 and saved_score['decoder_drops']==0 and
                len(m['obu_sha256'])==len(m['decoded_sha256'])==len(m['frame_record_hashes_sha256'])==64,'archived decoder evidence')
    require(sha(d/'stream.csv')==m['trace_sha256'],'frame log hash')
    if not receipt_only:require(sha(d/'stream.obu')==m['obu_sha256'],'AV1 file hash')
    require(sha(BIN)==m['binary_sha256'],'wrong requester')
    rows=table(d/'stream.csv')
    require(len(rows)==n,'missing picture')
    if archived:
        metrics=read(d/'scores.json')
        require(metrics['bytes']==[int(r['bytes']) for r in rows] and metrics['selected']==list(range(n)),'cached control')
        for j,r in enumerate(rows):
            r.update(vmaf=metrics['held_vmaf'][j],ssim=metrics['held_ssim'][j],gain=9,cycles=round(float(r['ready_ms'])*250000),displayed=j)
    assigned=Policy(854,480)
    keys=KeyPolicy(period=90)
    size=854*480*3//2
    rawhash=hashlib.sha256()
    fedhash=hashlib.sha256()
    output=[]
    wire=encoder=0
    with (ROOT/f'work/{idx}-480p30-{1350 if idx=="01" else 900}.i420').open('rb') as f,(nullcontext(None) if receipt_only else (d/'stream.obu').open('rb')) as obu:
        for j,r in enumerate(rows):
            require(j<90,'outside tuning prefix')
            raw=f.read(size)
            require(len(raw)==size,'truncated native source')
            rawhash.update(raw)
            k=keys.select((854,480),raw)
            fed,gain=assigned.apply(raw) if final else (raw,9)
            fedhash.update(fed)
            fid=lpc7h.frame_id((gain<<48)|(int(idx)<<24)|j,854,480,30,k)
            require(int(r['key'])==int(k) and int(r['gain'])==gain and int(r['frame_id'])==fid and int(r['frame'])==j,'bad ids')
            keys.accept((854,480),k)
            count=int(r['bytes'])
            if obu is not None:
                packet=obu.read(count)
                require(len(packet)==count and packet[:3]==(b'\x12\0\x0a' if k else b'\x12\0\x32'),'AV1 framing')
            require(int(r['generation'])==j+1 and int(r['bank'])==(j+1)%2,'slot order')
            traffic={key:int(r[key]) for key in ('prior','written','verified','replies','prior_bursts','write_bursts','verify_bursts','read_wait','write_wait','max_latency','starvation','write_stalls','drain_wait','refresh_pause','cycles','tx_stalls')}
            require(traffic['prior']==(0 if k else 15232) and traffic['written']==traffic['verified']==15232,'beats')
            require(traffic['replies']==traffic['write_bursts']==traffic['verify_bursts']==238 and traffic['prior_bursts']==(0 if k else 1008),'bursts')
            issue=1000*j/30
            ready=traffic['cycles']/250000.+1.9
            encoder=max(issue,encoder)+ready
            wire=max(wire,encoder)+count*.01
            require(wire-issue<=50,'common timing model requires a held-picture schedule')
            window=count+sum(p['bytes'] for p in output[-29:]) if j>=29 else None
            require(30*count<=100000 and (window is None or window<=100000),'rate cap')
            output.append(dict(scene=idx,policy='Terra' if final else 'H9/90',frame=j,key=int(k),gain=gain,
                bytes=count,window_bytes=window,packet_ready_ms=ready,arrival_delay_ms=wire-issue,vmaf=float(r['vmaf']),ssim=float(r['ssim']),
                ref_pcie_bytes=0,axi_bytes=32*(traffic['prior']+traffic['written']+traffic['verified']),**traffic))
        if obu is not None:require(not obu.read(1),'unaccounted OBU data')
    require(rawhash.hexdigest()==m['native_sha256' if archived else 'source_sha256'],'source hash')
    if not archived:require(fedhash.hexdigest()==m['filtered_sha256'],'conditioning replay')
    # Under host contention diagnostic preparation timings can include long CPU
    # descheduling intervals. Preserve those scores and recompute the declared
    # common service-model timeline separately, even when its holds differ.
    if any(int(r['displayed'])!=j for j,r in enumerate(rows)):
        require(not archived and d.is_relative_to(HERE),'expected private replay')
        import tempfile,shutil
        from tune import score,ORIG
        with tempfile.TemporaryDirectory(dir=d) as scratch:
            tmp=Path(scratch)
            shutil.copyfile(d/'stream.obu',tmp/'stream.obu')
            v,s=score(tmp,854,480,ORIG/f'{idx}.i420',0,n,list(range(n)))
        for j,r in enumerate(output):
            r.update(vmaf=v[j],ssim=s[j])
        proof=dict(source_obu_sha256=m['obu_sha256'],host_model_ms=1.9,
                   diagnostic_displayed=[int(r['displayed']) for r in rows],
                   diagnostic_late=m['late'],common_displayed=list(range(n)),
                   common_vmaf=v,common_ssim=s)
        (d/'common-service.json').write_text(json.dumps(proof,indent=2)+'\n')
    return output

def aggregate(rows):
    avg=lambda k:float(np.mean([r[k] for r in rows]))
    peak=lambda k:max(r[k] for r in rows if r[k] is not None)
    return dict(pictures=len(rows),keys=sum(r['key'] for r in rows),vmaf=avg('vmaf'),ssim=avg('ssim'),bps=avg('bytes')*240,
        windows=sum(r['window_bytes'] is not None for r in rows),peak_rolling_bytes=peak('window_bytes'),peak_frame_bytes=peak('bytes'),
        over_cap=sum(r['bytes']>3333 or (r['window_bytes'] or 0)>100000 for r in rows),
        ready_p95_ms=float(np.percentile([r['packet_ready_ms'] for r in rows],95)),
        arrival_p95_ms=float(np.percentile([r['arrival_delay_ms'] for r in rows],95)),late=sum(r['arrival_delay_ms']>50 for r in rows),
        axi_MBps=avg('axi_bytes')*.00003,pcie_reference_bytes=sum(r['ref_pcie_bytes'] for r in rows),
        mean_axi_read_wait_ticks=avg('read_wait'),mean_axi_write_wait_ticks=avg('write_wait'),max_first_ticks=peak('max_latency'),
        prior_beats=sum(r['prior'] for r in rows),write_beats=sum(r['written'] for r in rows),verify_beats=sum(r['verified'] for r in rows))

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--partial',action='store_true')
    a=ap.parse_args()
    all_rows=[];scenes=[];missing=[]
    lock=read(HERE/'check.json')
    for k,digest in lock['sources'].items():require(sha(HERE/k)==digest,'stale hot-path check')
    for i in range(1,17):
        idx=f'{i:02}'
        n=60 if i<=2 else 30
        if a.partial and (not (path(idx,True,n)/'results.json').is_file() or
                          i<=2 and not (path(idx,False,n)/'results.json').is_file()):
            missing.append(idx)
            continue
        pair=[verify(idx,choice,n) for choice in [False,True]]
        for part in pair:
            all_rows.extend(part)
            scenes.append(dict(scene=idx,policy=part[0]['policy'],**aggregate(part)))
    summary=dict(status='PARTIAL' if missing else 'PASS',missing=missing,
        scope='Prefix-only full H requester simulation with stalled AXI model. Host budget 1.9 ms, link 800000 bit/s, deadline 50 ms.',
        requester=sha(BIN),sources=lock['sources'],
        replay_scripts={name:sha(HERE/name) for name in ['tune.py','sweep.sh','detail.py','report.py','compare.py']},
        receipts={})
    for i in range(1,17):
        idx=f'{i:02}'
        if idx in missing:continue
        summary['receipts'][idx]={}
        for final,label in ((False,'H9/90'),(True,'Terra')):
            d=path(idx,final,60 if i<=2 else 30)
            meta=d/('encode.json' if not final and i>2 else 'results.json')
            summary['receipts'][idx][label]=dict(folder=str(d.relative_to(ROOT)),receipt_sha256=sha(meta),
                trace_sha256=sha(d/'stream.csv'),obu_sha256=read(meta)['obu_sha256'],
                obu_rechecked=(d/'stream.obu').exists())
            if (d/'common-service.json').is_file():
                summary['receipts'][idx][label]['rescore_sha256']=sha(d/'common-service.json')
                summary['receipts'][idx][label]['diagnostic_late']=read(d/'common-service.json')['diagnostic_late']
    for label,keep in [('flight',lambda r:int(r['scene'])<=2),('first_30',lambda r:r['frame']<30)]:
        summary[label]={}
        for policy in ['H9/90','Terra']:
            data=[r for r in all_rows if r['policy']==policy and keep(r)]
            if data:summary[label][policy]=aggregate(data)
    if '01' not in missing and '02' not in missing:
        for choice,policy in [(False,'H9/90'),(True,'Terra')]:
            alternate=[path(idx,choice,60)/'alternate.json' for idx in ['01','02']]
            if all(x.is_file() for x in alternate):
                values=[read(x) for x in alternate]
                for name in ['vmaf_neg','rmse_y','rmse_uv','extremes_percent']:
                    summary['flight'][policy][name]=float(np.mean([v[name] for v in values]))
    if all_rows:
        save('frames.csv',all_rows);save('scenes.csv',scenes)
    (HERE/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps(summary,indent=2))
