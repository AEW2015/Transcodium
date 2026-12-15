#!/usr/bin/env python3
"""Regenerate the complete Q80 constant-residual map inside worker.sv."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
DCT = runpy.run_path(str(HERE.parent/"dct/apply.py"))
START = "    // BEGIN GENERATED Q80 DC ROM"
END = "    // END GENERATED Q80 DC ROM"


def clip(x):
    return max(-32768, min(32767,x))


def transform(program, vector):
    for stage in program:
        out = []
        for saturate, terms in stage:
            value = (sum(vector[k]*c for k,c in terms)+4096) >> 13
            assert -131072 <= value < 131072
            out.append(clip(value) if saturate else value)
        vector = out
    return vector


def entries(asset):
    if sha256(asset.read_bytes()).hexdigest() != DCT["SHA"]:
        raise ValueError("unexpected DCT reference")
    source = asset.read_text()
    for n in (16, 8):
        col = DCT["instructions"](source,n,False,13)
        row = DCT["instructions"](source,n,False,12 if n==16 else 13)
        inv = DCT["instructions"](source,n,True,12)
        shift = 2 if n==16 else 1
        for r in range(-255,256):
            a = transform(col, [4*r]*n)
            assert not any(a[1:])
            b = transform(row, [((a[0]+(1<<(shift-1))) >> shift)]*n)
            assert not any(b[1:])
            magnitude = abs(b[0])
            level = 0 if magnitude*2 < 74 else (min(magnitude+37,32767)*885) >> 16
            if b[0] < 0:
                level = -level
            c = transform(inv,[clip(level*74)] + [0]*(n-1))
            assert len(set(c)) == 1
            d = transform(inv,[clip((c[0]+(1<<(shift-1))) >> shift)] + [0]*(n-1))
            assert len(set(d)) == 1
            delta = (d[0]+8)>>4
            assert -512 <= level < 512 and -512 <= delta < 512
            yield n,r,level,delta


def rom(asset):
    words = [0]*1024
    for n,r,level,delta in entries(asset):
        words[(512 if n==8 else 0)+(r&511)] = (level&1023)<<10 | (delta&1023)
    lines=[START, '    (* rom_style="distributed" *) logic [19:0] constant_block [0:1023];',
           '    initial begin']
    for i,word in enumerate(words):
        lines.append(f"        constant_block[{i}] = 20'h{word:05x};")
    return "\n".join(lines + ['    end',END])


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--asset",type=Path,default=DCT["ASSETS"]/"generated_dct.sv")
    p.add_argument("--check",action="store_true")
    args=p.parse_args()
    path=HERE/"worker.sv"
    rtl=path.read_text()
    generated=rtl[:rtl.index(START)] + rom(args.asset) + rtl[rtl.index(END)+len(END):]
    if args.check:
        if rtl != generated:
            raise ValueError("stale Q80 table")
    else:
        path.write_text(generated)
