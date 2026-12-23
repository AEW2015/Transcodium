"""Staged H11, AXI responder, reference and dual-decoder replay. Simulation only.

H11 uses 11-vector motion, gain one, motion price five, Q160, 30 Hz native
854x480. Fixed AQ15 in matched e/j runs. Interleave AQ9 in the separate
stress probe to cover fallback assertions. Never retain video or references.
"""
from pathlib import Path
import argparse,csv,hashlib,statistics as st,json,os,sys,subprocess,tempfile,time
from concurrent.futures import ThreadPoolExecutor
from validate_filter import Prep,HERE,ROOT,native,FF,sha,paths,_strength
import numpy as np
sys.path.insert(0,str(ROOT/'improve/sol'))
from stress import pictures
from H.lpc7h import pack,frame_id,parse_checked
from H.verify.check_last import validate
from H.bench.key_policy import KeyPolicy
W,H=854,480
FR=3*W*H//2
OLD=ROOT/'improve/sol/results/H11-c5-30'
CORE=HERE/'build/H11/obj/Vfast'
BASE=[str(FF),'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
RAW=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
def inspect(job):
    scene,code,n=job
    assert scene in ('stress','01','02') and code in ('e','j','b','d')
    stress=scene=='stress'
    d=HERE/'results'/('stress-aq9' if stress else f'H11-{code}-{scene}-{n}')
    d.mkdir(exist_ok=True)
    if (d/'encode.json').exists():
        old=json.loads((d/'encode.json').read_text())
        assert old['core']==sha(CORE)and old['csv']==sha(d/'frames.csv')
        return old
    start=time.monotonic()
    keys=[];conditioned=hashlib.sha256();orig=hashlib.sha256()
    boost={'e':0,'b':2,'d':4,'j':0}[code]
    method='j' if code=='j' else 'e'
    prep=Prep(method);cadence=KeyPolicy(period=90,auto_cut=True)
    with tempfile.TemporaryDirectory(dir=HERE/'build')as td:
        tmp=Path(td);cmd=[CORE];outs=[]
        src=pictures() if stress else native(scene,n)
        for j,s in enumerate(src):
            if stress:
                raw=s[2:];fed=raw;key=bool(s[0]);aq=9 if j%2==0 else 15
            else:
                raw=s;key=cadence.select((W,H),raw);aq=15
                amount=_strength(np.frombuffer(raw,dtype=np.uint8).ctypes.data)
                fed=prep.apply(raw,force=amount+boost)
                cadence.accept((W,H),key)
            assert len(raw)==FR and fed[W*H:]==raw[W*H:]
            orig.update(raw);conditioned.update(fed)
            if key:keys.append(j)
            fid=frame_id((1<<48)|(5<<44)|(aq<<40)|j,W,H,30,key)
            inp=tmp/f'in{j}'
            inp.write_bytes(pack(fed,W,H)[:1150976])
            env=tmp/f'env{j}'
            cmd.extend([inp,env,hex(fid),'0'])
            outs.append((env,fid))
        assert len(outs)==n
        sim=subprocess.run(cmd,cwd=tmp,text=True,capture_output=True,timeout=700)
        if sim.returncode:raise RuntimeError((scene,code,sim.stderr[-1000:]))
        records={}
        for line in sim.stderr.strip().splitlines():
            mark,xid,*rest=line.split()
            assert mark in ('MV','AXI','PASS','BUDGET')
            r=records.setdefault(int(xid,16),{})
            for k,v in zip(rest[::2],rest[1::2],strict=True):
                assert k not in r
                r[k]=int(v)
        checks=[];refs=[];sizes=[];rows=[]
        stream=tmp/'out.obu'
        with stream.open('wb')as f:
            for j,(env,fid)in enumerate(outs):
                obu,hsh=parse_checked(env.read_bytes(),fid)
                f.write(obu);checks.append(hsh);refs.append(Path(str(env)+'.last'))
                r=records[fid]
                key=(fid>>61)&1
                assert r['step']==7163 and r['budget']==3186
                aq=(fid>>40)&15
                assert r['target']==(640*12288+980*4547+172*1024 if aq==15 else 640*9216+1152*5728)
                assert r['prior']==(1-key)*15232 and r['written']==r['verified']==15232
                assert r['columns']==(1-key)*1792*176 and r['writes']==30464
                assert r['generation']==j+1 and r['reads']==r['prior']*2
                sizes.append(len(obu))
                r.update(frame=j,fid=fid,aq=aq,key=key,bytes=sizes[-1],last_check128=hsh,
                         rolling_30=sum(sizes[-30:])if j>=29 else '',axi_bytes=32*(r['prior']+r['written']+r['verified']))
                rows.append(r)
        validation=validate(stream,W,H,checks,ff=FF,reference=refs)
        assert validation['last_bytes']==n*487424
        if not stress:
            source=Path.home()/'Videos/certuspro-suite/unique/raw'/f'{scene}.i420'
            cmd=[*BASE,'-r','30','-c:v','libdav1d','-f','obu','-i',stream,'-threads','1',*RAW,source,
                '-filter_complex_threads','1','-filter_complex',
                rf"[0:v]crop={W}:{H}:0:0,scale=1920:1080:flags=bicubic,setsar=1[d];[d][1:v]libvmaf=model='version=vmaf_v0.6.1\:name=vmaf|version=vmaf_v0.6.1neg\:name=neg':n_threads=1:log_fmt=json:log_path=vmaf.json:shortest=1:repeatlast=0:feature=name=float_ssim",
                '-frames:v',str(n),'-threads','1','-f','null','-']
            subprocess.run(cmd,cwd=tmp,check=True)
            observations=json.loads((tmp/'vmaf.json').read_text())['frames']
            for i,(r,metric)in enumerate(zip(rows,observations,strict=True)):
                assert metric['frameNum']==i
                r.update({k:metric['metrics'][k]for k in ('vmaf','neg','float_ssim')})
            if n>=60:
                from pilot.sol.track import windows
                validation['windows']=windows(stream,source,n,BASE)
    if not stress and n==60:
        keypath=ROOT/'pilot/sol/results'/('F11-c5-p90-60-edge'+str(boost))/scene/'encode.json'
        if keypath.exists():
            m=json.loads(keypath.read_text())
            assert m['native_sha256']==orig.hexdigest() and m['key_frames']==keys
            if code!='j':assert m['conditioned_sha256']==conditioned.hexdigest()
            assert [r['track_ref'] for r in m['windows']]==[r['track_ref'] for r in validation['windows']]
    if not stress and n==30:
        old=json.loads((OLD/scene/'encode.json').read_text())
        assert old['key_frames']==keys
        if code=='e':assert conditioned.hexdigest()==old['conditioned_sha256']
    fields=['codec_cycles','read_wait','write_wait','axi_bytes']+([]if stress else ['vmaf','neg','float_ssim'])
    stats={k:st.mean(r[k]for r in rows)for k in fields}
    stats.update(peak_bytes=max(sizes),above3250=sum(k>3250 for k in sizes),
                 rolling_peak=max((sum(sizes[i:i+30])for i in range(n-29)),default=None),
                 kbps=sum(sizes)*0.24/n,clock_ms=stats['codec_cycles']*.000012,
                 left32=sum(r['left32']for r in rows),right32=sum(r['right32']for r in rows))
    with (d/'frames.csv').open('w')as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    validation.update(scene=scene,conditioning='synthetic' if stress else code,mode=11,core=sha(CORE),
        source=orig.hexdigest(),conditioned=conditioned.hexdigest(),config=sha(paths[method]) if not stress else None,
        cost=5,gain=1,key_frames=keys,csv=sha(d/'frames.csv'),stats=stats)
    (d/'encode.json').write_text(json.dumps(validation,indent=2)+'\n')
    print(d.name,n,'frames',stats,'elapsed',round(time.monotonic()-start,2),flush=True)
    return validation
if __name__=='__main__':
    assert __debug__
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('-j',type=int,choices=(1,2),default=2)
    ap.add_argument('-n',type=int,choices=(30,60,90),default=30)
    ap.add_argument('--methods',nargs='+',choices=('e','j','b','d'),default=['e','j'])
    a=ap.parse_args()
    inspect(('stress','e',6))
    with ThreadPoolExecutor(a.j)as workers:
        data=list(workers.map(inspect,[(i,k,a.n)for i in ('01','02')for k in a.methods]))
    for i in ('01','02'):
        assert len(set((r['source'],tuple(r['key_frames']))for r in data if r['scene']==i))==1
    assert all(r['stats']['rolling_peak']<=98000 for r in data)
