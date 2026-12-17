#!/usr/bin/env python3
"""Convert an identified source into an I420 reference and exact AXI memory image."""
import argparse, hashlib, json, subprocess, sys
from pathlib import Path
import numpy as np

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def prepare(src, out, start, n, expected=None):
    if start<0 or not 1<=n<=256: raise ValueError('invalid start or frame count')
    media_hash=digest(src)
    if expected and media_hash!=expected: raise ValueError(f'Unexpected source digest for {src}')
    out.mkdir(exist_ok=True,parents=True)
    if any(out.iterdir()): raise FileExistsError(f'Use an empty input directory for {out}')
    raw,ddr=out/'reference.i420',out/'playback.yuyv'
    # Resample by PTS before trimming. Avoid source-specific seeking offsets.
    filt=f'fps=30,trim=start_frame={start}:end_frame={start+n},scale=1920:1080:flags=lanczos:out_range=tv,format=yuv420p'
    cmd=['ffmpeg','-nostdin','-loglevel','error','-xerror','-threads','3','-i',str(src),'-an',
        '-filter_threads','2','-vf',filt,'-fps_mode','passthrough','-threads','1','-f','rawvideo','pipe:1']
    buf=np.empty((1080,960,4),dtype='u1')
    with subprocess.Popen(cmd,stdout=subprocess.PIPE) as proc, raw.open('xb') as ref, ddr.open('xb') as image:
        for i in range(n):
            b=proc.stdout.read(1920*1080*3//2)
            if len(b)!=3110400: raise RuntimeError(f'truncated source at {i}')
            px=np.frombuffer(b,dtype='u1')
            y=px[:2073600].reshape(1080,960,2)
            u,v=px[2073600:].reshape(2,540,960)
            for plane,pad in ((y,8*1920),(u,4*960),(v,4*960)):
                ref.write(plane);ref.write(bytes([128])*pad)
            buf[:,:,0::2]=y
            buf[0::2,:,1]=buf[1::2,:,1]=u
            buf[0::2,:,3]=buf[1::2,:,3]=v
            image.write(buf)
        if proc.stdout.read(1) or proc.wait()!=0: raise RuntimeError('ffmpeg failed or excessive frames')
    if raw.stat().st_size!=n*3133440 or ddr.stat().st_size!=n*4147200: raise RuntimeError('bad output size')
    manifest=dict(source=src.name,sha256=media_hash,start=start,frames=n,filter=filt,
        raw_sha256=digest(raw),ddr_sha256=digest(ddr),size=ddr.stat().st_size,
        slot_bytes=4147200,base='0x80000000',rate=30,format='Y0 Cb Y1 Cr, Cb and Cr vertically repeated')
    (out/'input.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print('PLAYBACK_PREP_PASS',out,n,manifest['ddr_sha256'])

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('source',type=Path)
    p.add_argument('out',type=Path)
    p.add_argument('--start',type=int,default=0,help='zero-based index after conversion to 30 fps')
    p.add_argument('--frames',type=int,default=120)
    p.add_argument('--sha256')
    args=p.parse_args()
    prepare(args.source,args.out,args.start,args.frames,args.sha256)
