"""Bounded training-prefix trials of full F + priced search. Never saves media."""
import argparse, csv, hashlib, json, os, struct, statistics as st, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
for name in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS','OMP_THREAD_LIMIT'):
    os.environ[name]='1'
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from duel.sol.policy import Policy
from B.encode import packet
from F.bench.key_policy import KeyPolicy
from F.verify.check_last import validate, CODECS
FF=Path(sys.executable).with_name('ffmpeg')
BASE=[str(FF),'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
RAW=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
w,h=854,480
size=w*h*3//2
core=HERE/'build/obj/Vcore'
classes=('zero','nearest','new_axis','new_both','new_large')
fields=['frame','searches','columns','depth','pressure']+[field for c in classes for field in (c,c+'_bits')]
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def trial(q,paired=False):
    scene,g,c,a,n=q
    if a is not None and not 0<=a<=15:raise ValueError("invalid AQ code")
    core=HERE/('build/joint/obj/Vcore' if a is not None else 'build/obj/Vcore')
    if paired:
        if a is None:raise ValueError("paired bench requires AQ mode")
        core=HERE/'build/paired/obj/Vcore'
    command=[core,str(c)]+([str(a)] if a is not None else [])
    prefix='' if a is None else f'a{a}' 
    if not 1<=n<=90 or not 1<=int(scene)<=16:raise ValueError('training prefixes only')
    if not 1<=g<255 or not 0<=c<=15:raise ValueError('outside control range')
    d=HERE/'results'/('paired' if paired else '')/f'{prefix}g{g}c{c}-{n:02}'/scene
    d.mkdir(parents=True,exist_ok=True)
    if not paired and (d/'encode.json').exists():
        old=json.loads((d/'encode.json').read_text())
        assert old['core']==sha(core) and old['csv']==sha(d/'frames.csv')
        return old
    ref=Path.home()/'Videos/certuspro-suite/unique/raw'/f'{scene}.i420'
    raw=subprocess.check_output([*BASE,*RAW,ref,'-vf',f'scale={w}:{h}:flags=lanczos,setsar=1','-frames:v',str(n),'-threads','1','-f','rawvideo','-'])
    assert len(raw)==n*size
    native=hashlib.sha256(raw).hexdigest()
    opt=Policy(w,h)
    cadence=KeyPolicy(period=90,auto_cut=True)
    t=time.monotonic()
    rows=[]
    conditioned=hashlib.sha256()
    checks=[]
    with tempfile.TemporaryDirectory(dir=HERE/'build') as tmp:
        td=Path(tmp)
        stream=td/'out.obu'
        with stream.open('wb') as bit,(td/'mv.csv').open('w') as diag,subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=diag) as proc:
            for i in range(n):
                src=raw[i*size:(i+1)*size]
                key=cadence.select((w,h),src)
                pic,gain=opt.apply(src)
                assert gain==5
                conditioned.update(pic)
                proc.stdin.write(bytes([key,g]))
                proc.stdin.write(pic)
                proc.stdin.flush()
                header=proc.stdout.read(40)
                if len(header)!=40:
                    raise RuntimeError((proc.wait(),(td/'mv.csv').read_text()[-500:]))
                length,cycles,first,k,rb,wb=struct.unpack_from('<6I',header)
                check=header[24:][::-1].hex()
                checks.append(check)
                assert k==key and wb==487424 and rb==(0 if k else wb)
                tile=proc.stdout.read(length)
                assert len(tile)==length
                payload=packet(tile,w,h,160,key)
                bit.write(payload)
                cadence.accept((w,h),key)
                rows.append(dict(frame=i,key=k,gain=g,cost=c,bytes=len(payload),cycles=cycles,first=first,last_check128=check))
            proc.stdin.close()
            if proc.wait()!=0: raise RuntimeError((proc.returncode,(td/'mv.csv').read_text()[-500:]))
        runtime=time.monotonic()-t
        extra=['reordered','changed','changed_g5','to_zero','to_nearest','to_new','from_new','choices'] if paired else []
        mv=list(csv.DictReader((td/'mv.csv').read_text().splitlines(),fieldnames=fields+extra))
        choices=[]
        for r,v in zip(rows,mv,strict=True):
            assert r['frame']==int(v.pop('frame'))
            if paired:
                choices.append(bytes.fromhex(v.pop('choices')))
                assert len(choices[-1])==int(v['searches'])
                assert int(v['changed'])==sum(int(v[k]) for k in ('to_zero','to_nearest','to_new'))
                if c==0:assert not int(v['changed']) and not int(v['reordered'])
            r.update({k:(float(val) if k.endswith('_bits') else int(val)) for k,val in v.items()})
            assert r['searches']==sum(r[k] for k in classes)==(0 if r['key'] else 1792)
            assert r['columns']==144*r['searches']
        meta=validate(stream,w,h,checks,ff=FF)
        original=ROOT/'duel/sol/runs/final-90'/scene/'encode.json'
        if n==90 and original.exists():
            m=json.loads(original.read_text())
            assert native==m['native_sha256'] and conditioned.hexdigest()==m['conditioned_sha256']
            if g==5 and c==0 and not a:
                assert all(m[k]==meta[k] for k in ('obu_sha256','decoded_sha256','frame_record_hashes_sha256'))
                controls=list(csv.DictReader((original.parent/'stream.csv').read_text().splitlines()))
                assert all(str(r[k])==a[k] for r,a in zip(rows,controls,strict=True) for k in ('cycles','first','bytes','key','last_check128'))
                meta['identical_to_archived_sol']=True
        cmd=[*BASE,'-r','30','-c:v','libdav1d','-f','obu','-i',stream,'-threads','1',*RAW,ref,
            '-filter_complex_threads','1','-filter_complex',
            rf"[0:v]crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1[d];[d][1:v]libvmaf=model='version=vmaf_v0.6.1\:name=vmaf|version=vmaf_v0.6.1neg\:name=neg':n_threads=1:log_fmt=json:log_path=vmaf.json:shortest=1:repeatlast=0:feature=name=float_ssim",
            '-frames:v',str(n),'-threads','1','-f','null','-']
        subprocess.run(cmd,cwd=td,check=True)
        metrics=json.loads((td/'vmaf.json').read_text())['frames']
        for i,(r,m) in enumerate(zip(rows,metrics,strict=True)):
            assert m['frameNum']==i
            r.update({k:m['metrics'][k] for k in ['vmaf','neg','float_ssim']})
    sizes=[r['bytes'] for r in rows]
    windows=[sum(sizes[i:i+30]) for i in range(n-29)]
    for i,r in enumerate(rows):r['rolling_30']=windows[i-29] if i>=29 else ''
    with (d/'frames.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
    stats={k:round(st.mean(r[k] for r in rows),6) for k in ['vmaf','neg','float_ssim','cycles']}
    stats.update(kbps=round(.24*sum(sizes)/n,3),max_bytes=max(sizes),oversize=sum(x>3333 for x in sizes),
        max_window=max(windows,default=None),excess_windows=sum(z>100000 for z in windows),
        depth=max(r['depth'] for r in rows))
    stats.update({k:round(sum(r[k] for r in rows),6) for k in fields[1:] if k!='depth'})
    meta.update(scene=scene,source=str(ref),gain=g,cost=c,aq=a,native_sha256=native,conditioned_sha256=conditioned.hexdigest(),
                key_frames=[r['frame'] for r in rows if r['key']],core=sha(core),policy=sha(ROOT/'duel/sol/policy.py'),detail=sha(ROOT/'duel/sol/detail.so'),wall_s=runtime,
                csv=sha(d/'frames.csv'),decoders=CODECS,stats=stats)
    if paired:
        meta['choices_sha256']=hashlib.sha256(b''.join(choices)).hexdigest()
        prior=HERE/'results'/d.parent.name/scene/'encode.json'
        if prior.exists():
            m=json.loads(prior.read_text())
            assert all(meta[k]==m[k] for k in ['obu_sha256','decoded_sha256','frame_record_hashes_sha256','stats'])
            meta['verified_against_joint']=True
    (d/'encode.json').write_text(json.dumps(meta,indent=2))
    print(scene,g,c,stats['vmaf'],stats['neg'],stats['float_ssim'],stats['kbps'],stats['max_window'],f'{runtime:.1f}s',flush=True)
    return (meta,choices,rows) if paired else meta
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('variants',nargs='+',help='gain:cost pairs for motion-only or gain:cost:aq for frozen mix')
    a.add_argument('--frames',type=int,default=90)
    a.add_argument('--clips',default='01,02')
    a.add_argument('--jobs',type=int,choices=range(1,5),default=2)
    o=a.parse_args()
    def settings(v):
        return tuple(map(int,v.split(':')))+((None,) if v.count(':')==1 else ())
    args=[(scene,*settings(v),o.frames) for v in o.variants for scene in o.clips.split(',')]
    assert len(set(args))==len(args)
    with ThreadPoolExecutor(max_workers=o.jobs) as p:
        reports=list(p.map(trial,args))
    for v in o.variants:
        rows=[m['stats'] for m in reports if (m['gain'],m['cost'],m.get('aq'))==settings(v)]
        print(v,*[round(st.mean(x[k] for x in rows),6) for k in ('vmaf','neg','float_ssim','kbps')],flush=True)
