#!/usr/bin/env python3
"""Run a native I420 sequence on the Verilated LAST core, then wrap AV1 OBUs."""
from pathlib import Path
import argparse, csv, struct, subprocess, sys
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parents[1]/"host"))
from validate import KEY, bits, pack, leb

# Transcodium pcie_av1/build/av1-prototypes/quad/rate/qindex.py.
INTER = bytes.fromhex("38000000083bf821b82ffd4000000200")

def packet(tile,w,h,q,key):
    cols,rows=(w+63)//64,(h+63)//64
    dims='1'*((cols-1).bit_length()+(rows-1).bit_length())
    render=f'{w-1:016b}{h-1:016b}'
    prefix=b'\x12\0'
    if key:
        seq=bits(bytes.fromhex('00000042abbfc3f0000020'))
        prefix+=b'\x0a\x0b'+pack(seq[:38]+f'{64*cols-1:011b}{64*rows-1:011b}'+seq[60:])
        src=bits(KEY)
        hdr=pack(src[:7]+render+src[39:41]+dims+f'{q:08b}'+src[59:83])
    else:
        # Refresh slot zero after each LAST frame, as in the local temporal harness.
        src=bits(INTER)
        hdr=pack(src[:7]+'00000001'+src[15:37]+render+src[69:76]+dims+f'{q:08b}'+src[94:126])
    return prefix+b'\x32'+leb(len(hdr)+len(tile))+hdr+tile

def encode(src,w,h,fps,prefix,q=160,period=None):
    prefix=Path(prefix)
    prefix.parent.mkdir(parents=True,exist_ok=True)
    trace=Path(str(prefix)+'.tiles')
    subprocess.run([str(here/'build/obj_dir/Vfpv_last'),str(src),str(w),str(h),str(fps),str(q),str(period or fps),str(trace)],check=True)
    with open(str(prefix)+'.csv','w') as data,open(str(prefix)+'.obu','wb') as obu,trace.open('rb') as f:
        log=csv.writer(data)
        log.writerow(('frame','bytes','cycles','first_byte_cycle','q','tile_bytes','tile_budget','key','read_bytes','write_bytes'))
        frames=0
        while head:=f.read(24):
            n,t,first,key,rd,wr=struct.unpack('<IIIIII',head)
            tile=f.read(n)
            if not n or len(tile)!=n: raise ValueError('incomplete tile')
            pkt=packet(tile,w,h,q,key)
            obu.write(pkt)
            log.writerow((frames,len(pkt),t,first,q,n,100000//fps-64,key,rd,wr))
            frames+=1
        if not frames: raise ValueError('no pictures')
if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('src')
    for key in ('w','h','fps'): ap.add_argument(key,type=int)
    ap.add_argument('prefix')
    ap.add_argument('--q',type=int,choices=[120,160],default=160)
    ap.add_argument('--period',type=int,help="key interval in frames, defaults to one second")
    encode(**vars(ap.parse_args()))
