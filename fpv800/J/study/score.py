"""Measure J core traces, compare every LAST word, then score native and common rasters."""
import argparse
import csv
from hashlib import sha256
import json
import math
import os
import resource
from statistics import mean
import struct
import subprocess
import sys
import time
from prepare import (HERE,ROOT,BUILD,SUITE,BASE,FF,W,H,START,N,RAW,LAST,SIM,
                     raw_args,encode,source,require,sha)

sys.path.insert(0,str(ROOT))
from review.last import Repack
from B.encode import packet

OUT=HERE/'results'
NAMES={r['id']:r['video'] for r in csv.DictReader((SUITE/'suite.csv').open())}

def packets(d,out):
    trace=[]
    with (d/'tiles.bin').open('rb') as f,(out/'stream.obu').open('wb') as stream:
        for j in range(N):
            n,t,first,key,read,write=struct.unpack('<6I',f.read(24))
            tile=f.read(n)
            require(key==(j%30==0) and len(tile)==n and 0<n<=8192 and write==LAST and
                    read==(0 if key else LAST),'incorrect frame accounting')
            obu=packet(tile,W,H,160,key)
            trace.append(dict(index=j,source=START+j,bytes=len(obu),tile_bytes=n,core_cycles=t,
                           first_byte=first,key=key,ref_read=read,ref_written=write))
            stream.write(obu)
        require(not f.read(1),'extra tiles')
    return trace

def verify(d,out,codec):
    # Compare all 272 bytes/block including the reconstructed right and
    # bottom padding. Only the generated LAST records are used by the core.
    p=Repack(W,H)
    cmd=[*BASE,'-c:v',codec,'-f','obu','-i',out/'stream.obu','-fps_mode','passthrough',
         '-threads','1','-pix_fmt','yuv420p','-f','rawvideo','-']
    decoded=sha256(); checks=[]
    with (d/'last.bin').open('rb') as refs,subprocess.Popen(cmd,stdout=subprocess.PIPE) as decoder:
        for j in range(N):
            require(decoder.stdout.readinto(p.raw)==len(p.raw),f'{codec}: incomplete frame {j}')
            checks.append(p.digest())
            require(refs.read(LAST)==p.records.tobytes(),f'{codec}: wrong reconstruction {j}')
            decoded.update(p.raw)
        require(not decoder.stdout.read(1) and not refs.read(1) and decoder.wait()==0,'decoder size mismatch')
    return decoded.hexdigest(),checks

def metrics(scene,d,out,native):
    where='native' if native else 'common'
    w,h=(W,H) if native else (1920,1080)
    target=d/'native.i420' if native else source(scene)
    vf='crop=960:540:0:0'+('' if native else ',scale=1920:1080:flags=bicubic')
    graph=(f'[0:v]{vf},setsar=1,settb=1/30,setpts=N[a];[1:v]setsar=1,settb=1/30,setpts=N[b];'
           f'[a][b]libvmaf=model=version=vmaf_v0.6.1:n_threads=1:log_fmt=json:log_path={where}.json:'
           'shortest=1:repeatlast=0:feature=name=float_ssim')
    with target.open('rb') as src:
        if not native:
            src.seek(START*RAW)
        subprocess.run([*BASE,'-c:v','libdav1d','-f','obu','-i',out/'stream.obu',
            '-threads','1',*raw_args(w,h),'pipe:0','-filter_complex_threads','1',
            '-filter_complex',graph,'-fps_mode','passthrough','-enc_time_base','1:30','-frames:v',str(N),'-threads','1','-f','null','-'],
            cwd=out,stdin=src,check=True)
    rows=json.loads((out/f'{where}.json').read_text())['frames']
    require([r['frameNum'] for r in rows]==list(range(N)),f'{where}: different frame count')
    return [(r['metrics']['vmaf'],r['metrics']['float_ssim']) for r in rows]

def score(scene):
    out=OUT/scene
    out.mkdir(parents=True,exist_ok=True)
    d=encode(scene)
    rows=packets(d,out)
    a=verify(d,out,'libdav1d')
    require(a==verify(d,out,'libaom-av1'),'independent decoders disagree')
    normal=metrics(scene,d,out,False)
    native=metrics(scene,d,out,True)
    sizes=[r['bytes'] for r in rows]
    rolling=[sum(sizes[k:k+30]) for k in range(N-29)]
    for k,row in enumerate(rows):
        row.update(last_sha256=a[1][k],vmaf=normal[k][0],ssim=normal[k][1],
                   native_vmaf=native[k][0],native_ssim=native[k][1],
                   window_bytes=rolling[k-29] if k>=29 else '')
    with (out/'stream.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    raw_hash=sha256()
    with source(scene).open('rb') as f:
        f.seek(START*RAW)
        for _ in range(N):
            frame=f.read(RAW)
            require(len(frame)==RAW,'input truncated')
            raw_hash.update(frame)
    stats=dict(scene=scene,name=NAMES[scene],frames=N,start=START,output_bytes=sum(sizes),
               kbps=sum(sizes)*.24/N,peak_picture_bytes=max(sizes),
               peak_rolling_bytes=max(rolling),over_budget_windows=sum(v>100000 for v in rolling),
               vmaf=mean(x for x,y in normal),ssim=mean(y for x,y in normal),
               native_vmaf=mean(x for x,y in native),native_ssim=mean(y for x,y in native),
               reference_verified_bytes=LAST*N,decoded_sha256=a[0],last_sha256=sha(d/'last.bin'),
               input_sha256=raw_hash.hexdigest(),native_sha256=sha(d/'native.i420'),
               stream_sha256=sha(out/'stream.obu'),trace_sha256=sha(out/'stream.csv'),
               binary_sha256=sha(SIM),ffmpeg_sha256=sha(FF))
    (out/'stats.json').write_text(json.dumps(stats,indent=2)+'\n')
    print(scene,f'{stats["kbps"]:.2f} kb/s, 1080-scale {stats["vmaf"]:.3f}/{stats["ssim"]:.5f}, native {stats["native_vmaf"]:.3f}/{stats["native_ssim"]:.5f}, max RSS {resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss} KiB',flush=True)
    return stats

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('scenes',nargs='*',default=['01','16','02','03','04'])
    args=parser.parse_args()
    require(os.getpriority(os.PRIO_PROCESS,0)>=15,'run at nice 15')
    for root,name in [(BUILD/'rtl','sources'),(HERE,'driver'),(HERE,'binary')]:
        subprocess.run(['sha256sum','--check','--quiet',BUILD/f'{name}.sha256'],cwd=root,check=True)
    for idx in args.scenes:
        require(idx in NAMES,'unknown scene')
        if not (OUT/idx/'stats.json').exists():
            score(idx)
        rows=[json.loads(p.read_text()) for p in sorted(OUT.glob('*/stats.json'))]
        require(all(r['binary_sha256']==sha(SIM) for r in rows),'different binary')
        with (OUT/'summary.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

if __name__=='__main__':
    main()
