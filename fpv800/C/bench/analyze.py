"""Compare the physical C campaign to archived, input-matched A and B runs."""
from pathlib import Path
import sys,csv,json,hashlib,shutil
from statistics import mean,median
from collections import defaultdict
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from totals import E,ROOT,SCENES,collect,group_rows,jread,savecsv,np,sha
from vision.score import summarize
from C.bench.evaluate import GROUPS,LIVE,RETEST

C=ROOT/'C'
D=C/'results'
def dump(name,data):(D/name).write_text(json.dumps(data,indent=2)+'\n')
def load(name):
    with Path(name).open() as f:return list(csv.DictReader(f))

def pooled_camera(rows):
    pooled=defaultdict(list)
    for x in rows:
        g=x['group']
        p=E/g/f"{x['arch']}-{x['height']}p30"/'cam'
        meta=jread(p/'encode.json')
        assert meta['live'] and x['scene']=='cam'
        x['resize']=meta['capture']['resize']
        raw=meta['capture']['raw']
        x['logging']='RAM' if 'raw_log' in meta['capture'] else 'inline'
        x['input_gap_max_ms']=max(b['dequeue_ns']-a['dequeue_ns'] for a,b in zip(raw,raw[1:]))/1e6
        trace=jread(p/'scores.json')
        x['arrival_gap_max_ms']=float(np.diff(trace['arrival_ms']).max())
        packets=load(p/'stream.csv')
        x['pre_dma_max_ms']=max(int(v['ioctl_start_ns'])-int(v['start_ns']) for v in packets)/1e6
        x['dma_max_ms']=max(float(v['dma_ms']) for v in packets)
        if x['logging']=='RAM':
            x['store_max_ms']=max(a['stored_ns']-a['dequeue_ns'] for a in raw)/1e6
        key=x['arch'],x['height'],x['resize'],x['frames'],x['logging']
        pooled[key].append((x,jread(p/'scores.json')))
    out=[]
    for (arch,h,resize,n,logging),batch in sorted(pooled.items()):
        def add(k):return sum(x[k] for x,t in batch)
        def avg(k):return mean(x[k] for x,t in batch)
        def q(k,p):return float(np.percentile([v for x,t in batch for v in t[k]],p))
        z=dict(arch=arch,height=h,resize=resize,logging=logging,run_frames=n,runs=len(batch),frames=add('frames'),coded=add('coded'),
               gaps=add('gaps'),incomplete=add('usb_incomplete'),skips=add('encode_skips'),decoder_drops=add('decoder_drops'),
               kbps=sum(x['kbps']*x['wall_s'] for x,t in batch)/add('wall_s'),peak_kbps=max(x['peak_kbps'] for x,t in batch),
               over=add('window_fail'),input_fps=avg('camera_fps'),actual_fps=avg('actual_fps'),wall_fps=add('coded')/add('wall_s'),seconds=add('wall_s'),
               ready_ms=q('service_ms',95),delay_p50=q('delay_ms',50),wire_ms=q('delay_ms',95),p99_ms=q('delay_ms',99),
               max_ready=max(x['max_ms'] for x,t in batch),max_in_gap=max(x['input_gap_max_ms'] for x,t in batch),max_wire_gap=max(x['arrival_gap_max_ms'] for x,t in batch),late=add('d50_late'),unused=add('d50_unused'),blank=add('d50_blank'),fresh=add('d50_fresh'),late33=add('d33_late'),
               late67=add('d67_late'),vmaf=avg('held_vmaf'),d50_vmaf=avg('d50_vmaf'),ssim=avg('held_ssim'),d50_ssim=avg('d50_ssim'),
               **summarize([t['deadline_tasks'] for x,t in batch]))
        out.append(z)
    return out

def paired(rows):
    """One delta per scene. Resampling is descriptive for these 16 clips."""
    rng=np.random.default_rng(800)
    ix=rng.integers(0,16,size=(20000,16))
    pairs=[];delta=[]
    m={ (x['group'],x['arch'],x['fps'],x['height'],x['scene']):x for x in rows }
    for span,base,cg in [('short','board','boardC'),('extended','confirm','boardC-extended')]:
        for h in (360,480):
            for rate in ([30,24,20,15] if span=='short' else [30]):
                batch=[]
                for scene in list(SCENES)[:-1]:
                    b=m[base,'B',rate,h,scene];c=m[cg,'C',rate,h,scene]
                    for name in ('first','src_sha256','native_sha256','frames','coded','track_ref','word_ref','object_ref'):
                        assert b[name]==c[name],(name,scene,h,rate)
                    row=dict(window=span,height=h,fps=rate,scene=scene,video=c['video'],same_obu=b['stream_sha256']==c['stream_sha256'],
                             same_decode=b['deco_sha256']==c['deco_sha256'],src_sha256=c['src_sha256'],native_sha256=c['native_sha256'])
                    for name in ['held_vmaf','held_ssim','d50_vmaf','d50_ssim','kbps','service_ms','p95_ms','delay_p95','d50_late',
                                 'd50_track_match','d50_object_match','d50_word_match']:
                        row['B_'+name]=b[name];row['C_'+name]=c[name];row['delta_'+name]=c[name]-b[name]
                    pairs.append(row);batch.append(row)
                change=dict(window=span,height=h,fps=rate,identical=sum(x['same_obu'] for x in batch),same_decode=sum(x['same_decode'] for x in batch))
                for key in ('held_vmaf','held_ssim','d50_vmaf','d50_ssim','kbps','service_ms'):
                    data=np.array([x['delta_'+key] for x in batch])
                    low,high=np.percentile(data[ix].mean(axis=1),[2.5,97.5])
                    for tag,val in (('mean',data.mean()),('absolute',np.abs(data).mean()),('low',low),('high',high),('min',data.min()),('max',data.max())):
                        change[key+'_'+tag]=float(val)
                delta.append(change)
    return pairs,delta

def build():
    primary=[x for x in collect('board') if x['height']<=480]
    raw=primary+collect('confirm')+collect('boardC')+collect('boardC-extended')+collect('boardC-full')
    live=[x for i in range(1,7) for x in collect(f'confirm-live{i}')]+[x for group in LIVE+['boardC-endurance']+RETEST for x in collect(group)]
    session=[s for s in E.glob('session-C-*/trial-receipt.json') if s.with_name('rollback-receipt.json').exists()][-1].parent
    proof=jread(session/'trial-receipt.json')
    prev=jread(session/'rollback-receipt.json')
    assert all(r['load_verified'] and r['exit']==0 and not r['flash_programmed'] and r['part']=='LFCPNX-100' for r in (proof,prev))
    assert prev['sha256']=='0058ee7b9bfc811aa6d1dab2d18d9cd085d8281d392f8a3feaf1c09e1df202a9'
    assert sha(Path(proof['image']))==proof['sha256']
    for name in ('trial-receipt.json','rollback-receipt.json','audit.json','capture.log','initial.log','return.log'):
        shutil.copyfile(session/name,D/name)
    for name in ['restore-C.log','inventory-C.log']:
        shutil.copyfile(E/name,D/name)
    rerun=next(s.parent for s in E.glob('session-ramC-*/trial-receipt.json') if s.with_name('rollback-receipt.json').exists())
    for source,name in [(proof,'trial'),(prev,'rollback')]:
        p=rerun/f'{name}-receipt.json'
        new=jread(p)
        assert new['sha256']==source['sha256'] and new['exit']==0 and new['load_verified'] and not new['flash_programmed']
        shutil.copyfile(p,D/('ram-'+p.name))
    shutil.copyfile(E/'restore-ramC.log',D/'restore-ramC.log')
    shutil.copyfile(rerun/'capture.log',D/'ram-capture.log')
    checks=jread(D/'checks.json')
    last=jread(D/'last.json')
    assert not checks['issues'] and last['status']=='PASS'
    crows=[x for x in raw+live if x['arch']=='C']
    assert len(crows)==210 and len(live)==16
    assert sum(x['coded'] for x in crows)==sum(g['pictures'] for g in last['groups'].values())
    manifest={(r['scene'],int(r['height'])):r for r in load(D/'inputs.csv')}
    for x in crows:
        g=x['group'];p=E/g/f"C-{x['height']}p{x['fps']}"/x['scene']
        m=jread(p/'encode.json')
        assert m['image']==proof['sha256'] and m['adapter']==sha(C/'lpc7c.py')
        assert checks['groups'][g]['encodes']==checks['groups'][g]['verified']==last['groups'][g]['passed']
        assert x['stream_sha256']==last['groups'][g]['reports'][p.parent.name+'/'+p.name]['obu_sha256']
        x['b_sim_equal']=m.get('b_core_equal')
        if g=='boardC-full':
            v=manifest[x['scene'],x['height']]
            assert x['src_sha256']==v['src_sha256'] and x['native_sha256']==v['native_sha256']
        elif not m['live']:
            group='extended' if x['frames']==90 else 'sim' if x['fps']==30 else 'alt'
            peer=E/group/f"B-{x['height']}p{x['fps']}"/x['scene']
            assert x['b_sim_equal']==((p/'stream.obu').read_bytes()==(peer/'stream.obu').read_bytes())
        assert x['read_MBps']==x['write_MBps']==0.
    stats=group_rows(raw)
    for p in stats:
        if p['arch']=='C':
            p.pop('core_matches')
            p['onchip_ref_MBps']=((p['fps']*2-1)*{360:261120,480:487424}[p['height']])/1e6
    camera=pooled_camera(live)
    pairs,delta=paired(raw)
    for key,table in [('profiles',stats),('scenes',raw),('camera',camera),('sessions',live),('paired',pairs),('deltas',delta)]:
        savecsv(D/(key+'.csv'),table)
        if key!='paired':dump(key+'.json',table)
    for item in ('suite.csv','manifest.csv'):shutil.copyfile(ROOT/'reports'/item,D/item)
    savecsv(D/'implementation.csv',load(ROOT/'reports/implementation.csv')+load(C/'implementation.csv'))
    dump('summary.json',dict(sha256=proof['sha256'],restored=prev['sha256'],session=session.name,
        cases=len(crows),raw=sum(x['frames'] for x in crows),encoded=sum(x['coded'] for x in crows),
        decoder_drops=sum(x['decoder_drops'] for x in crows),over_rate=sum(x['window_fail'] for x in crows),
        gaps=sum(x.get('gaps',0) for x in crows),skips=sum(x['encode_skips'] for x in crows),over_picture=sum(x['over_picture'] for x in crows),
        last_bytes=sum(g['last_bytes'] for g in last['groups'].values()),checks=last['decoders']))
    for p in stats:
        if p['fps']==30:print(*(round(p[k],4) if isinstance(p[k],float) else p[k] for k in ['group','arch','height','kbps','worst_kbps','held_vmaf','held_ssim','d50_vmaf','p95_ms','delay_p95','d50_late','d50_track_match','d50_object_match','d50_word_match']))
    print((D/'summary.json').read_text())
if __name__=='__main__':build()
