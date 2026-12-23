"""Verify the unsplit DMA path against codec-only output without a physical FPGA."""
from pathlib import Path
import subprocess
import hashlib
import lpc7a
from board import SHAPES
from encode import encode

def main():
    dst=Path('build/dma')
    dst.mkdir(parents=True,exist_ok=True)
    paths=[]
    cmd=['build/req/Vdma_bench_wide']
    for i,((w,h),fps) in enumerate([(SHAPES[0],30),(SHAPES[0],30),(SHAPES[1],30),(SHAPES[2],30),(SHAPES[3],30),(SHAPES[4],30),(SHAPES[0],24),(SHAPES[1],20),(SHAPES[0],15)]):
        # Unique deterministic high-entropy input and a contrasting lower-entropy second frame.
        raw=bytes((i*29+(j//7)*13)%256 for j in range(w*h*3//2)) if i%2 else hashlib.shake_256(bytes([i])).digest(w*h*3//2)
        prefix=dst/str(i)
        prefix.with_suffix('.i420').write_bytes(raw)
        tiled=lpc7a.pack(raw,w,h)
        if lpc7a.np is not None:
            old=lpc7a.np
            lpc7a.np=None
            assert tiled==lpc7a.pack(raw,w,h)
            lpc7a.np=old
        prefix.with_suffix('.tiled').write_bytes(tiled)
        fid=lpc7a.frame_id(0x1234567890+i,w,h,fps)
        paths.append((prefix,fid,w,h,fps))
        cmd.extend([str(prefix.with_suffix('.tiled')),str(prefix.with_suffix('.env')),hex(fid)])
    subprocess.run(cmd,check=True)
    for prefix,fid,w,h,fps in paths:
        envelope=prefix.with_suffix('.env').read_bytes()
        pkt=lpc7a.parse(envelope,fid)
        encode(prefix.with_suffix('.i420'),w,h,fps,prefix)
        if pkt!=prefix.with_suffix('.obu').read_bytes(): raise ValueError(f'tile mismatch {prefix}')
        for data,bad in [(envelope,fid+1),(envelope[:-1],fid),(b'\2'+envelope[1:],fid),(envelope[:-2]+b'\x01\0',fid)]:
            try: lpc7a.parse(data,bad)
            except ValueError: continue
            raise ValueError('failed to reject malformed envelope')
        print(f'PASS {prefix} {w}x{h}@{fps} {len(pkt)} bytes, OBU parity {hashlib.sha256(pkt).hexdigest()}')
if __name__=='__main__':
    main()
