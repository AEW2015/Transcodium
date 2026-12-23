#!/usr/bin/env python3
"""Run the unchanged F map modules for native 854x480 and score AV1 packets."""
from pathlib import Path
import time, json, hashlib, sys, csv, subprocess, struct, os, itertools, bisect, statistics as st
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','OMP_THREAD_LIMIT'): os.environ[k]='1'
from concurrent.futures import ThreadPoolExecutor
from explore import Policy as SweepPolicy, np
from policy import Policy
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT))
from B.encode import packet
from F.bench.key_policy import KeyPolicy
from F.verify.check_last import validate
FF=Path(sys.executable).with_name('ffmpeg')
BASE=[str(FF),'-hide_banner','-nostdin','-xerror','-v','error','-threads','1','-filter_threads','1']
RAW=['-f','rawvideo','-pix_fmt','yuv420p','-video_size','1920x1080','-framerate','30','-i']
w,h=854,480
size=w*h*3//2
core=HERE/'build/obj/Vcore'
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def data(scene):
    with (ROOT/'C/results/inputs.csv').open() as f:
        row=next(r for r in csv.DictReader(f) if r['scene']==scene and r['height']=='480')
    return ROOT/'work'/f"{scene}-480p30-{row['frames']}.i420",Path.home()/'Videos/certuspro-suite/unique/raw'/f'{scene}.i420'
def trial(arg):
    scene,variant,n=arg
    d=HERE/'runs'/f'{variant}-{n:02}'/scene
    d.mkdir(parents=True,exist_ok=True)
    raw_yuv,ref=data(scene)
    if not (d/'encode.json').exists():
        if not 1<=n<=90:raise ValueError('training is limited to the first 90 pictures')
        opt=Policy(w,h) if variant=='final' else SweepPolicy(w,h,variant)
        cadence=KeyPolicy(period=90,auto_cut=True)
        t=time.monotonic()
        rows=[]
        native=hashlib.sha256()
        conditioned=hashlib.sha256()
        checks=[]
        with raw_yuv.open('rb') as raw,(d/'stream.obu').open('wb') as bit,subprocess.Popen([core],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
            for i in range(n):
                src=raw.read(size)
                assert len(src)==size
                native.update(src)
                key=cadence.select((w,h),src)
                start=time.perf_counter_ns()
                pic,gain=opt.apply(src)
                ns=time.perf_counter_ns()-start
                conditioned.update(pic)
                proc.stdin.write(bytes([key,gain]))
                proc.stdin.write(pic)
                proc.stdin.flush()
                header=proc.stdout.read(40)
                length,cycles,first,k,rb,wb=struct.unpack_from('<6I',header)
                check=header[24:][::-1].hex()
                checks.append(check)
                assert k==key and wb==487424 and rb==(0 if k else wb)
                tile=proc.stdout.read(length)
                assert len(tile)==length
                payload=packet(tile,w,h,160,key)
                bit.write(payload)
                cadence.accept((w,h),key)
                rows.append(dict(frame=i,key=k,gain=gain,bytes=len(payload),cycles=cycles,first=first,preprocess_ns=ns,last_check128=check))
            proc.stdin.close()
            assert proc.wait()==0
        runtime=time.monotonic()-t
        with (d/'stream.csv').open('w') as f:
            writer=csv.DictWriter(f,fieldnames=rows[0]);writer.writeheader();writer.writerows(rows)
        meta=validate(d/'stream.obu',w,h,checks,ff=FF)
        meta.update(source=str(ref),variant=variant,native_sha256=native.hexdigest(),conditioned_sha256=conditioned.hexdigest(),
                    key_frames=[r['frame'] for r in rows if r['key']],core=sha(core),policy=sha(HERE/('policy.py' if variant=='final' else 'explore.py')),wall_s=runtime,
                    trace_sha256=sha(d/'stream.csv'))
        (d/'encode.json').write_text(json.dumps(meta,indent=2))
    else:
        meta=json.loads((d/'encode.json').read_text())
        assert meta['core']==sha(core) and meta['trace_sha256']==sha(d/'stream.csv') and meta['obu_sha256']==sha(d/'stream.obu')
    result=score(d,ref,meta)
    print(scene,variant,result['vmaf'],result['ssim'],result['kbps'],result['max_bytes'],f"{meta['wall_s']:.2f}s",flush=True)
    return result
def score(d,ref,meta):
    with (d/'stream.csv').open() as f:rows=list(csv.DictReader(f))
    n=len(rows)
    sizes=[int(r['bytes']) for r in rows]
    assert n==meta['pictures'] and sum(sizes)==(d/'stream.obu').stat().st_size
    if not (d/'vmaf.json').exists():
        cmd=[*BASE,'-r','30','-c:v','libdav1d','-f','obu','-i',d/'stream.obu','-threads','1',*RAW,ref,
            '-filter_complex_threads','1','-filter_complex',
            f'[0:v]crop={w}:{h}:0:0,scale=1920:1080:flags=bicubic,setsar=1[d];[d][1:v]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path=vmaf.json:shortest=1:repeatlast=0:feature=name=float_ssim',
            '-frames:v',str(n),'-threads','1','-f','null','-']
        subprocess.run(cmd,cwd=d,check=True)
    m=json.loads((d/'vmaf.json').read_text())['frames']
    assert len(m)==n,(len(m),n)
    v=[x['metrics']['vmaf'] for x in m]
    s=[x['metrics']['float_ssim'] for x in m]
    windows=[sum(sizes[i:i+30]) for i in range(n-29)]
    return dict(scene=d.name,variant=meta['variant'],n=n,vmaf=round(st.mean(v),5),ssim=round(st.mean(s),6),
       kbps=round(.24*sum(sizes)/n,3),max_bytes=max(sizes),oversize=sum(x>3333 for x in sizes),
       max_window=max(windows,default=None),excess_windows=sum(z>100000 for z in windows))
if __name__=='__main__':
    n=int(sys.argv[1])
    scenes=sys.argv[2].split(',')
    variants=sys.argv[3:]
    with ThreadPoolExecutor(max_workers=int(os.environ.get('SOL_JOBS','5'))) as pool:
        results=list(pool.map(trial,[(s,v,n) for v in variants for s in scenes]))
    for variant in variants:
        rows=[q for q in results if q['variant']==variant]
        print('total',variant,*[round(st.mean(x[k] for x in rows),5) for k in ('vmaf','ssim','kbps')],sum(x['oversize'] for x in rows))
