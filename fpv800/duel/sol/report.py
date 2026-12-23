"""Make a compact immutable-source receipt and compare the two 16-clip runs."""
from trial import ROOT,HERE,sha,core,FF,json,csv,hashlib,st,np,Policy,KeyPolicy,data,size,w,h
from assess import summarize
from pathlib import Path

def read(path):
    return json.loads(path.read_text())

def write(name, records):
    path=HERE/name
    with path.open('w',newline='') as f:
        out=csv.DictWriter(f,fieldnames=list(records[0]))
        out.writeheader()
        out.writerows(records)
    return sha(path)

def checked_sources():
    out={}
    for file in (HERE/'build/sources.sha256').read_text().splitlines():
        digest,name=file.split()
        assert digest==sha(HERE/'build/rtl'/name)
        if name not in ('pilot_scaler.sv','core.f'):
            assert digest==sha(ROOT/'F/build/map/inputs'/name)
            out[name]=digest
    return out

def main():
    reports=[];checks=[];receipts=[];pre=[];cycles=[]
    sources=checked_sources()
    assert sha(core)==(HERE/'build/binary.sha256').read_text().split()[0]
    for idx in range(1,17):
        scene=f'{idx:02d}'
        controls=None
        for mode in ('base','final'):
            path=HERE/'runs'/(mode+'-90')/scene
            meta=read(path/'encode.json')
            a=read(path/'assessment.json')
            s=a['stats']
            with (path/'stream.csv').open() as f:rows=list(csv.DictReader(f))
            assert meta['trace_sha256']==sha(path/'stream.csv') and meta['obu_sha256']==sha(path/'stream.obu')
            assert meta['pictures']==len(rows)==s['n']==90 and meta['last_bytes']==90*487424
            assert mode==s['variant']==meta['variant'] and s['scene']==scene and meta['core']==sha(core)
            assert meta['key_frames']==[j for j,r in enumerate(rows) if int(r['key'])]
            assert all(int(r['frame'])==j and int(r['gain'])==(9 if mode=='base' else 5) for j,r in enumerate(rows))
            lengths=[int(r['bytes']) for r in rows]
            windows=[sum(lengths[i:i+30]) for i in range(61)]
            assert lengths==a['bytes'] and windows==a['rolling_bytes']
            assert sum(lengths)==(path/'stream.obu').stat().st_size
            assert max(lengths)==s['max_bytes']<=3333 and max(windows)==s['max_rolling']<=100000
            assert not (s['over_picture'] or s['excess_windows'])
            assert s['late']==sum(x-j*1000/30>50 for j,x in enumerate(a['arrival_ms']))
            assert s['d50_neg']==st.mean(a['d50']['neg'])
            assert s['d50_vmaf']==st.mean(a['d50']['vmaf'])
            assert s['d50_ssim']==st.mean(a['d50']['float_ssim'])
            if mode=='base':
                assert meta['native_sha256']==meta['conditioned_sha256']
                controls=meta
            else:
                assert meta['policy']==sha(HERE/'policy.py')
                assert all(meta[k]==controls[k] for k in ('native_sha256','source','key_frames'))
                filt=Policy(w,h)
                policy=KeyPolicy(90,auto_cut=True)
                native=hashlib.sha256()
                conditioned=hashlib.sha256()
                with data(scene)[0].open('rb') as src:
                    for r in rows:
                        raw=src.read(size)
                        key=policy.select((w,h),raw)
                        assert int(r['key'])==int(key)
                        out,gain=filt.apply(memoryview(raw))
                        assert gain==int(r['gain']) and out[w*h:]==raw[w*h:]
                        policy.accept((w,h),key)
                        native.update(raw)
                        conditioned.update(out)
                assert native.hexdigest()==controls['native_sha256']
                assert conditioned.hexdigest()==meta['conditioned_sha256']
                pre.extend(float(r['preprocess_ns'])/1e6 for r in rows)
                cycles.extend(int(r['cycles']) for r in rows)
            records=['stream.obu','stream.csv','encode.json','vmaf.json','held.json','assessment.json']
            if (path/'d50.json').exists():records.append('d50.json')
            receipts.append(dict(scene=scene,variant=mode,
                files={str((path/file).relative_to(HERE)):sha(path/file) for file in records}))
            reports.append(s)
            for j,r in enumerate(rows):
                checks.append(dict(scene=scene,variant=mode,frame=j,**{k:r[k] for k in
                     ('key','gain','cycles','preprocess_ns','bytes','last_check128')},
                     bits=8*lengths[j],window_bytes=windows[j-29] if j>=29 else '',
                     ready_ms=a['ready_ms'][j],arrival_ms=a['arrival_ms'][j],delay_ms=a['arrival_ms'][j]-j*1000/30,shown=a['d50_shown'][j],
                     d50_vmaf=a['d50']['vmaf'][j],d50_neg=a['d50']['neg'][j],d50_ssim=a['d50']['float_ssim'][j]))
    totals=[]
    for mode in ('base','final'):
        for subset in ('flight','all'):
            records=[s for s in reports if s['variant']==mode and (subset=='all' or s['scene'] in ('01','02'))]
            totals.append(summarize(records,subset))
    hashes={n:write(n,t) for n,t in [('frames.csv',checks),('scenes.csv',reports),('summary.csv',totals)]}
    files=['detail.cpp','detail.so','policy.py','driver.cpp','core.sv','detail.sh','build.sh','profile_filter.py',
           'profile.json','verify.py','reproduce.sh','build/sources.sha256','build/binary.sha256','build/driver.sha256','trial.py',
           'assess.py','explore.py','report.py','requester.py']
    fixed=['vision/score.py','F/bench/key_policy.py','F/verify/check_last.py','F/build/route1/routed.bit',
           'F/lpc7f.py','B/encode.py','C/results/inputs.csv']
    proof=dict(status='PASS',scope='Training prefixes only, indices 0 through 89. F mapped RTL with direct source.',
               timing='Modeled for comparison. Physical F9/90 replay service plus host prefilter and 800 kb/s FIFO.',
               profile='Native I420 854x480 30 fps',decoders=['libdav1d','libaom-av1'],ffmpeg=sha(FF),
               mapped=sources,csv=hashes,simulator=sha(core),files={p:sha(HERE/p) for p in files},
               dependencies={p:sha(ROOT/p) for p in fixed},budget_Bps=100000,limit_B=3333,
               cycles_50_95_100=np.percentile(cycles,[50,95,100]).tolist(),
               pre_ms_50_95_99_100=np.percentile(pre,[50,95,99,100]).tolist(),
               requester={scene:read(HERE/'requester'/scene/'receipt.json') for scene in ('01','02')},
               cases=receipts,totals=totals)
    (HERE/'receipt.json').write_text(json.dumps(proof,indent=2)+'\n')
    for t in totals:print(t)
if __name__=='__main__':main()
