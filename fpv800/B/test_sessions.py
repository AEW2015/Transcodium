"""Replay each three-frame DMA sequence without resetting between pictures."""
from pathlib import Path
import os,subprocess
import lpc7u
os.chdir(Path(__file__).parent)
p=Path('build/dma2')
for w,h in lpc7u.SHAPES:
    n=((w+63)//64)*((h+63)//64)*16
    count=(n+1919)//1920
    fid=lpc7u.frame_id(0xffff0000,w,h)
    args=[p/'Vdma_bench_wide']
    for i in range(3):
        for j in range(count):
            args.extend([p/f'test{h}-{i}-{j}.in',p/f'test{h}-{i}-{j}.repeat'])
    subprocess.run(args,env={**os.environ,'FPV_B_HI':str(fid>>32)},check=True)
    for i in range(3):
        messages=[(p/f'test{h}-{i}-{j}.repeat').read_bytes() for j in range(count)]
        packet,ref=lpc7u.combine(messages,fid)
        for j,message in enumerate(messages):
            original=(p/f'test{h}-{i}-{j}.out').read_bytes()
            assert original==message, (w,h,i,j,len(packet),len(ref))
    print('PASS contiguous key/inter/inter',w,h,count*3,flush=True)
