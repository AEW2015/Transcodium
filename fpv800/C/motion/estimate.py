"""Sizing arithmetic, no physical speed or resource claim for the selector."""
from pathlib import Path
from math import ceil
import json,csv

P=Path(__file__).resolve().parent
mapped=json.loads((P.parent/"implementation.json").read_text())["map"]["resources"]
cycles=json.loads((P/"selector.json").read_text())["cycles_per_block"]
assert cycles==169
EBR=mapped["Block RAMs"]["used"]
LRAM=mapped["Large RAMs"]["used"]
F=250e6/3
N=56*32
HZ=30
B=272
def write(path,items):
    with (P/path).open("w",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(items[0]))
        w.writeheader()
        w.writerows(items)

def cost(c):
    ticks=16*c
    return dict(columns_per_block=ticks,cycles_per_picture=ticks*N,
                best_case_ms=round(ticks*N*1000/F,4),
                lane_differences_Mps=round(256*c*N*HZ/1e6,4),
                candidate_Y_MBps=round(256*c*N*HZ/1e6,4),
                minimum_lanes_at_30=ceil(256*c*N*HZ/F))

with (P/"summary.csv").open() as f:
    rows=[dict(mode=t["mode"],candidates=int(t["candidates"]),**cost(int(t["candidates"])))
          for t in csv.DictReader(f)]
write("work.csv",rows)
stages=[]
for r in (16,32,48,64):
    c=(2*r//16+1)**2
    nrows=4+2*(r//16)
    stripe_bytes=nrows*56*B
    # Dense contiguous packing allowing records to cross depth bank boundaries.
    ebrs=4*ceil(stripe_bytes/(16*512))
    lrams=2*ceil(stripe_bytes/(2*65536))
    for width in (128,64):
        beat_cycles=128//width
        count=ebrs if width==128 else lrams
        total=(EBR if width==128 else LRAM)+count
        fits=total<=mapped["Block RAMs" if width==128 else "Large RAMs"]["capacity"]
        # Two extra 17-beat operations. Fill the stripe once from LAST and
        # replay the chosen block to the worker. Account for one extra cycle
        # per column of a 64-bit port to assemble the 128-bit selector input.
        ticks=cycles-9*16+beat_cycles*(c*16+17*2)
        stages.append(dict(radius=r,candidates=c,cache_word_bits=width,block_rows=nrows,
              cache_bytes=stripe_bytes,macro="EBR" if width==128 else "LRAM",
              added=count,incl_current_C=total,fits_macro_count=int(fits),
              baseline_pair_MBps=round(B*2*N*HZ/1e6,5),
              stripe_read_MBps=round((c*256+B)*N*HZ/1e6,5),
              stripe_write_MBps=round(B*N*HZ/1e6,5),
              ideal_peak_MBps=round(F*width/8/1e6,5),
              modeled_cycles_per_block=ticks,modeled_ms=round(ticks*N*1000/F,5)))
write("stripe.csv",stages)
