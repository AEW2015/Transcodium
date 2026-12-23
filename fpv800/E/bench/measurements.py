"""Build evidence tables. Separate simulation, physical replay, and live USB camera runs."""
import json,csv,sys,statistics as st
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from totals import E,SCENES,collect,group_rows,savecsv,sha,np,jread
from C.bench.analyze import pooled_camera
from vision.score import summarize
OUT=ROOT/'E/results'
def dump(name,data):
    (OUT/name).write_text(json.dumps(data,indent=1,allow_nan=False)+'\n')
def table(name,data):
    savecsv(OUT/(name+'.csv'),data)
    dump(name+'.json',data)
def read(p):return list(csv.DictReader(p.open()))
def source_record(m):
    return (m['scene'],m['height'],m['frames'],m['first'],m['fps'])
def label(group):
    if group.startswith('rtl'):return 'RTL model'
    if '-live' in group:return 'Live camera'
    return 'FPGA replay'
def margins(profile,cases):
    """Hold the actual encoded bytes fixed. Charge overhead on the same FIFO."""
    results=[]
    traces=[jread(E/q['group']/f"{q['arch']}-{q['height']}p30"/q['scene']/'scores.json') for q in cases]
    for factor in (1.00,1.03,1.05):
        lat=[];excess=0;windows=0
        for t in traces:
            end=0
            assert t['selected']==list(range(len(t['bytes'])))
            bits=np.cumsum([0]+t['bytes'],dtype=np.int64)
            roll=bits[30:]-bits[:-30]
            excess+=int(np.count_nonzero(roll*factor>100000))
            windows+=len(roll)
            for j,(size,ready) in enumerate(zip(t['bytes'],t['packet_ms'],strict=True)):
                end=max(end,ready)+size*.01*factor
                lat.append(end-j*1000/30)
        assert len(lat)==profile['coded']==14850 and windows==14386
        x=np.asarray(lat)
        y=dict(group=profile['group'],height=profile['height'],overhead_pct=round(100*(factor-1)),
               pictures=len(lat),windows=windows,excess_windows=excess,p95_ms=float(np.percentile(x,95)),
               p99_ms=float(np.percentile(x,99)),margin_p95_ms=float(50-np.percentile(x,95)),
               late=int(np.sum(x>50)),late_plus_3ms=int(np.sum(x>47)),late_plus_5ms=int(np.sum(x>45)))
        if factor==1:
            assert abs(y['p95_ms']-profile['delay_p95'])<1e-6
            assert y['late']==profile['d50_late'] and y['excess_windows']==profile['window_fail']
        results.append(y)
    return results
def main():
    details=[];cams=[];profiles=[];common={};telemetry=[];recovery=[];sensitivity=[]
    table('rates',group_rows(collect('boardC')))
    legacy=[r for r in collect('board-live') if r['arch']=='A' and r['fps']==30]
    assert sorted(r['height'] for r in legacy)==[360,480,540,720,1080]
    for r in legacy:
        m=jread(E/'board-live'/f"A-{r['height']}p30/cam/encode.json")
        assert m['live'] and m['timeline']==r['frames']==90 and m['obu_sha256']==r['stream_sha256']
    table('all-key-camera',legacy)
    groups=['board','boardC','boardD','boardD-extended','boardC-full']
    for a in 'EFGHJK':
        groups.extend(sorted(x.name for x in E.glob(f'board{a}*') if x.is_dir()))
        groups.extend(sorted(x.name for x in E.glob(f'rtl{a}*') if x.is_dir()))
    for group in groups:
        rows=collect(group)
        if group=='board':rows=[q for q in rows if q['arch']=='A' and q['fps']==30]
        rows=[q for q in rows if q['fps']==30]
        for q in rows:
            a,h,i=q['arch'],q['height'],q['scene']
            p=E/group/f'{a}-{h}p30'/i
            m=jread(p/'encode.json')
            assert sha(p/'stream.csv')==m['trace_sha256'] and m['obu_sha256']==q['stream_sha256']
            q['evidence']=label(group)
            native=OUT/'native'/(m['obu_sha256']+'-'+m['native_sha256']+'.json')
            if native.exists():
                scores=jread(native)
                assert len(scores['vmaf'])==q['coded']
                q.update(native_vmaf=st.mean(scores['vmaf']),native_ssim=st.mean(scores['float_ssim']))
            if i!='cam':
                val=(q['src_sha256'],q['native_sha256'])
                assert common.setdefault(source_record(q),val)==val,(group,i,h)
            if a in 'EFGHJK':
                items=read(p/'stream.csv')
                assert all(int(v['requests'])==1 and int(v['read_bytes'])==int(v['write_bytes'])==0 for v in items)
                b=((m['width']+63)//64)*((h+63)//64)*16*272
                n=len(items);keys=sum(int(v['key']) for v in items)
                if 'cpu_ns' in items[0]:
                    q['cpu_ms']=st.mean(int(v['cpu_ns']) for v in items)/1e6
                q['sequence_image']=m.get('image') or m['binary_sha256']
                q['throughput_target']=n*1000/sum(float(v['ready_ms']) for v in items)
                q.update(keys=keys,logical_ref_MBps=b*(2*n-keys)*30/n/1e6,reference_pcie_bytes=0)
                if 'throughput_fps' in q:q['observed_logical_MBps']=q['logical_ref_MBps']*q['throughput_fps']/30
                if a in 'GHK':
                    sim=group.startswith('rtl')
                    for v in items:
                        assert int(v['prior' if sim else 'prior_beats'])*32==(0 if int(v['key']) else b)
                        assert int(v['written' if sim else 'write_beats'])*32==b
                        assert int(v['verified' if sim else 'verify_beats'])*32==b
                    q.update(axi_MBps=b*(3*n-keys)*30/n/1e6)
                    if 'throughput_fps' in q:q['observed_axi_MBps']=q['axi_MBps']*q['throughput_fps']/30
                    if 'snapshot_ns' in items[0]:
                        poll=[int(v['snapshot_ns'])*1e-6 for v in items]
                        q.update(snapshot_ms=st.mean(poll),snapshot_p95_ms=float(np.percentile(poll,95)))
                    telemetry.append(dict(group=group,scene=i,height=h,frames=n,model=sim,
                        prior_B=(n-keys)*b,written_B=n*b,verified_B=n*b,axi_MBps=q['axi_MBps'],
                        max_latency_cycles=max(int(v['max_latency' if sim else 'max_first_latency']) for v in items),
                        worst_frame_p99_cycles=max(int(v['p99_prior']) for v in items) if sim else None,
                        observed_axi_MBps=q.get('observed_axi_MBps'),
                        read_wait=sum(int(v['read_wait']) for v in items),
                        refresh_pause=sum(int(v['refresh_pause']) for v in items) if sim else None,
                        stalls=sum(int(v['write_wait']) for v in items)))
                if group.endswith(('-repair','-cut')):
                    times=[int(v['frame']) for v in items if int(v['key'])]
                    recovery.append(dict(group=group,scene=i,keys=' '.join(map(str,times)),kbps=q['kbps'],
                             held=q['held_vmaf'],d50=q['d50_vmaf'],d50_late=q['d50_late']))
            if m.get('live',False):cams.append(q)
            else:details.append(q)
        for profile in group_rows(rows):
            a,h=profile['arch'],profile['height']
            sub=[q for q in rows if q['scene']!='cam' and q['arch']==a and q['height']==h]
            assert len(sub)==16
            for k in ['logical_ref_MBps','axi_MBps','cpu_ms','snapshot_ms','observed_logical_MBps','observed_axi_MBps']:
                if k in sub[0]:profile[k]=st.mean(q[k] for q in sub)
            profile.update(evidence=label(group),scenes=len(sub),p99_ms=float(np.percentile([z for q in sub for z in jread(E/group/f'{a}-{h}p30'/q['scene']/'scores.json')['service_ms']],99)))
            if group.startswith('rtl'):
                data=[jread(E/group/f'{a}-{h}p30'/q['scene']/'scores.json')['deadline_tasks'] for q in sub]
                profile.update({'d50_'+k:v for k,v in summarize(data).items()})
            profile['d50_article_ref']=sub[-1]['d50_word_ref']
            profile['d50_article_match']=sub[-1]['d50_word_match']
            profile['d50_object_frames']=sum(q['d50_object_frames'] for q in sub)
            profile['d50_track_windows']=sum(q['d50_track_windows'] for q in sub)
            profile['d50_ocr_frames']=sum(q['d50_ocr_frames'] for q in sub)
            if group.endswith('-full') and a in 'EFGHJK':sensitivity.extend(margins(profile,sub))
            profiles.append(profile)
    table('margin',sensitivity)
    table('profiles',profiles);table('scenes',details);table('memory',telemetry);table('refresh',recovery)
    regular=[v for v in cams if not v['group'].endswith('-live90')]
    refreshed=[v for v in cams if v['group'].endswith('-live90') and '-retest-' not in v['group']]
    cameras=pooled_camera(regular)
    for q in pooled_camera(refreshed):
        q['arch']+='9/90' if q['arch'] in ('F','H') else '90'
        cameras.append(q)
    for q in pooled_camera([v for v in cams if '-retest-' in v['group']]):
        q['arch']+='90 repeat'
        cameras.append(q)
    for q in cameras+cams:
        if q['height']==1080:q['resize']='Identity'
    table('camera',cameras);table('camera-runs',cams)
    for v in profiles:
        print(v['group'],v['arch'],v['height'],*(round(v[t],3) for t in ['kbps','held_vmaf','d50_vmaf','held_ssim','p95_ms','delay_p95','d50_late','window_fail']))
if __name__=='__main__':main()
