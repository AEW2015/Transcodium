#!/usr/bin/env python3
"""Stream native I420 through a Verilated on-chip-only Transcodium Z lane."""
from pathlib import Path
import argparse, csv, struct, subprocess, sys
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parents[1]/'host'))
from validate import KEY,bits,pack,leb

def packet(tile,w,h,q):
    # host/validate.py syntax for any visible raster within the padded canvas.
    cols,rows=(w+63)//64,(h+63)//64
    seq=bits(bytes.fromhex('00000042abbfc3f0000020'))
    seq=pack(seq[:38]+f'{64*cols-1:011b}{64*rows-1:011b}'+seq[60:])
    dims='1'*((cols-1).bit_length()+(rows-1).bit_length())
    src=bits(KEY)
    hdr=pack(src[:7]+f'{w-1:016b}{h-1:016b}'+src[39:41]+dims+f'{q:08b}'+src[59:83])
    return b'\x12\0\x0a\x0b'+seq+b'\x32'+leb(len(hdr)+len(tile))+hdr+tile

def budget_for(fps):
    # 30 header bytes and 53 bytes for in-flight coefficients/entropy flush.
    return 100000//fps-83

def encode(src,w,h,fps,prefix,q=160,budget=None):
    if not budget:
        budget=budget_for(fps)
    prefix=Path(prefix)
    prefix.parent.mkdir(exist_ok=True,parents=True)
    trace=Path(str(prefix)+'.tiles')
    subprocess.run([str(here/'build/obj_dir/Vfpv_a'),str(src),str(w),str(h),str(budget),str(q),str(trace)],check=True)
    with open(str(prefix)+'.csv','w') as data,open(str(prefix)+'.obu','wb') as obu, trace.open('rb') as f:
        log=csv.writer(data)
        log.writerow(('frame','bytes','cycles','first_byte_cycle','q','tile_bytes','tile_budget'))
        frames=0
        while head:=f.read(12):
            n,t,first=struct.unpack('<III',head)
            tile=f.read(n)
            if not n or len(tile)!=n: raise ValueError('incomplete tile')
            pkt=packet(tile,w,h,q)
            obu.write(pkt)
            log.writerow((frames,len(pkt),t,first,q,n,budget))
            frames+=1
        if not frames: raise ValueError('no pictures')

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('src')
    for key in ('w','h','fps'): ap.add_argument(key,type=int)
    ap.add_argument('prefix')
    ap.add_argument('--q',type=int,choices=[120,160],default=160)
    ap.add_argument('--budget',type=int)
    encode(**vars(ap.parse_args()))
