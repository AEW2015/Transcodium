"""Check the vectorized adapter, corruption rejection and packing times offline."""
import os
from pathlib import Path
from time import perf_counter
import statistics
import lpc7u as b
import numpy as np
os.chdir(Path(__file__).parent)
for w,h in b.SHAPES:
    path=Path(f'build/dma2/test{h}')
    size=w*h*3//2
    fid=b.frame_id(0xffff0000,w,h,30)
    raw=Path(str(path)+'.i420').read_bytes()
    ref=None
    for frame in range(3):
        cfg=[Path(f'{path}-{frame}-{k}.out').read_bytes() for k in range(((((w+63)//64)*((h+63)//64)*16)+1919)//1920)]
        pixels=memoryview(raw)[size*frame:size*(frame+1)]
        t=b.transactions(pixels,w,h,ref)
        for k,part in enumerate(t):
            assert Path(f'{path}-{frame}-{k}.in').read_bytes()==part
        packet,new=b.combine(cfg,fid)
        b.np=None
        assert b.transactions(pixels,w,h,ref)==t
        assert b.combine(cfg,fid)==(packet,new)
        b.np=np
        ref=new
    for bad in [cfg[:-1],cfg+cfg,cfg[:-1]+[bytes(524288)]]+([cfg[::-1]] if len(cfg)>1 else []):
        try:
            b.combine(bad,fid)
            raise AssertionError('accepted invalid segment')
        except ValueError: pass
    pack,parse=[],[]
    for trial in range(35):
        start=perf_counter()
        t=b.transactions(pixels,w,h,ref)
        mid=perf_counter()
        packet,new=b.combine(cfg,fid)
        end=perf_counter()
        pack.append((mid-start)*1e3)
        parse.append((end-mid)*1e3)
    print(f'{h}p PASS all DMA vectors, median pack {statistics.median(pack):.3f} ms + combine {statistics.median(parse):.3f} ms',flush=True)
