"""Preserve a strict distinction between the initial C campaign and fast-host retests."""
import sys,shutil,json,csv
from statistics import mean
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from C.bench.analyze import D as out,E,ROOT,savecsv,load,jread,dump,pooled_camera,group_rows,collect,sha,np
C=ROOT/'C'
D=ROOT/'D'

def key(r):return (r['height'],r['scene'],r['frames'])
def check_session(arch,group):
    candidates=[s for s in E.glob(f'session-paired{arch}-*/trial-receipt.json') if s.with_name('rollback-receipt.json').exists()]
    assert candidates
    receipt=max(candidates,key=lambda s:s.stat().st_mtime).parent
    verify=jread(out/f'paired-{arch}-last.json')
    checks=jread(out/f'paired-{arch}-protocol.json')
    assert verify['status']=='PASS' and not checks['issues'] and not verify['issues']
    assert sum(q['passed'] for q in verify['groups'].values())==69
    assert sum(q['verified'] for q in checks['groups'].values())==69
    trial=jread(receipt/'trial-receipt.json')
    restore=jread(receipt/'rollback-receipt.json')
    assert all(t['part']=='LFCPNX-100' and t['load_verified'] and not t['flash_programmed'] and t['exit']==0 for t in (trial,restore))
    assert sha(Path(trial['image']))==trial['sha256']
    assert restore['sha256']==jread(out/'summary.json')['restored']
    for f in ['trial-receipt.json','rollback-receipt.json','capture.log','audit.json','inputs.log','initial.log','return.log']:
        shutil.copyfile(receipt/f,out/f'paired-{arch}-{f}')
    for f in ('implementation.json','implementation.csv','results/paired-test.json','verify/results.json'):
        shutil.copyfile(ROOT/arch/f,out/('paired-'+arch+'-'+Path(f).name))
    shutil.copyfile(E/f'restore-paired{arch}.log',out/f'paired-{arch}-restore.log')
    rr=collect(group)+collect(group+'-extended')
    cams=[collect(group+'-live'+str(i))[0] for i in range(1,4)]
    assert len(rr)==66 and len(cams)==3
    for r in rr+cams:
        path=E/r['group']/f"{arch}-{r['height']}p30"/r['scene']
        m=jread(path/'encode.json')
        assert m['image']==trial['sha256']
        assert m['runner']==sha(ROOT/arch/'build/paired_capture.py') and m['transfer']==sha(ROOT/arch/'build/paired_submit.py')
        assert m['adapter']==sha(ROOT/arch/f'lpc7{arch.lower()}.py') and m['tiler']==sha(ROOT/arch/'fast/build/tiler.so')
        assert m['obu_sha256']==verify['groups'][r['group']]['reports'][path.parent.name+'/'+path.name]['obu_sha256']
        assert r['read_MBps']==r['write_MBps']==0.
        r['b_sim_equal']=m.get('b_core_equal')
        log=load(path/'stream.csv')
        assert len(log)==r['coded']
        assert all(int(v['start_ns'])<=int(v['pack_start_ns'])<=int(v['ioctl_start_ns']) for v in log)
        r['median_pack_ms']=float(np.median([(int(v['ioctl_start_ns'])-int(v['pack_start_ns']))*1e-6 for v in log]))
        r['median_dma_ms']=float(np.median([float(v['dma_ms']) for v in log]))
    assert sum(r['coded'] for r in rr+cams)==sum(v['pictures'] for v in verify['groups'].values())
    return rr,cams,dict(arch=arch,sha256=trial['sha256'],restore=restore['sha256'],trials=69,
        pictures=sum(x['coded'] for x in rr+cams),gaps=sum(x['gaps'] for x in cams),skipped=sum(x['encode_skips'] for x in cams),
        dropped=sum(x['decoder_drops'] for x in rr+cams),over_rate=sum(x['window_fail'] for x in rr+cams),over_share=sum(x['over_picture'] for x in rr+cams))

def build(architectures):
    baseline=[r for r in jread(out/'scenes.json') if r['arch']=='B' and r['fps']==30]
    oldc=[r for r in jread(out/'scenes.json') if r['group'] in ('boardC','boardC-extended') and r['fps']==30]
    ref={key(r):r for r in baseline}
    assert len(ref)==len(baseline)==len(oldc)==66
    data=[];cams=[];checks=[];deltas=[]
    for arch,g in [('C','confirmC-fast'),('D','boardD')]:
        if arch not in architectures:continue
        rr,cc,validation=check_session(arch,g)
        data.extend(rr);cams.extend(cc);checks.append(validation)
        for r in rr:
            b=ref[key(r)]
            for field in ('src_sha256','native_sha256','first','coded','d50_object_ref','d50_track_ref','d50_word_ref'):
                assert b[field]==r[field],(field,b['video'],r['arch'])
            row=dict(arch=arch,video=r['video'],scene=r['scene'],height=r['height'],frames=r['frames'],
                     same_obu=r['stream_sha256']==b['stream_sha256'],same_decode=r['deco_sha256']==b['deco_sha256'])
            for k in ['held_vmaf','held_ssim','d50_vmaf','d50_ssim','kbps','p95_ms','delay_p95','d50_late','d50_track_match','d50_object_match','d50_word_match']:
                row[k+'_delta_from_B']=r[k]-b[k]
            deltas.append(row)
    for r in data+oldc+baseline:r['window']='first second' if r['frames']==30 else 'three seconds'
    profiles=group_rows(baseline+oldc+data)
    for p in profiles:
        subset=[r for r in baseline+oldc+data if r['group']==p['group'] and r['arch']==p['arch'] and r['height']==p['height'] and r['scene']!='cam']
        assert len(subset)==16
        p['window']=subset[0]['window']
        p['host']='reuse' if p['group'].startswith(('boardD','confirmC-fast')) else 'original'
        if p['arch'] in ('C','D'):p.pop('core_matches')
        selected=[r for r in deltas if p['arch']==r['arch'] and r['height']==p['height'] and r['frames']==subset[0]['frames'] and r['scene']!='cam']
        if p['host']=='reuse':
            assert len(selected)==16
            p.update(mean_abs_delta_vmaf=mean(abs(x['d50_vmaf_delta_from_B']) for x in selected),same_bytes=sum(x['same_obu'] for x in selected))
            p['median_pack_ms']=mean(r['median_pack_ms'] for r in subset)
        p['dma_median_ms']=float(np.median([float(x['dma_ms']) for r in subset for x in load(E/r['group']/f"{p['arch']}-{p['height']}p30"/r['scene']/'stream.csv')]))
    camera=pooled_camera(cams)
    for p in camera:p['logging']='reuse'
    for name,rows in [('comparison',profiles),('retest-camera',camera),('retest-clips',data),('retest-live',cams),('retest-deltas',deltas),('retest-validation',checks)]:
        savecsv(out/f'{name}.csv',rows)
        dump(name+'.json',rows)
    for p in profiles:
        if p['height']==480:print(*(round(p[x],4) if type(p[x])==float else p[x] for x in ['group','arch','height','held_vmaf','held_ssim','d50_vmaf','kbps','p95_ms','delay_p95','d50_late','dma_median_ms']))
    for p in camera:print('LIVE',*(round(p[x],3) if type(p[x])==float else p[x] for x in ['arch','height','actual_fps','kbps','gaps','skips','ready_ms','wire_ms','late','max_ready']))
    print(checks)
if __name__=='__main__':build(sys.argv[1:] or ['C','D'])
