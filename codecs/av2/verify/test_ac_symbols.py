"""Check the AC symbol generator under stalls and compare a full GOP to AVM."""
import argparse
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "model"))
import ac_inverse
import ac_symbols
import av2_range
import encoder
import gen_ac_tables
from sequence import VISIBLE, write_ivf


def vectors(n):
    rng = random.Random(477+n)
    for dc in (1, -2, 4, -5, 7, 8, -9, 17, -18, 666, -666, 1023, -1024):
        yield [dc]+[0]*(n-1)
    for i in range(1, n):
        for val in (-1, 3, -5, 6, 8, 127, -128):
            yield [0]*i + [val] + [0]*(n-i-1)
    for i in range(128):
        length = rng.randrange(1,n+1)
        row = [rng.choice([0,0,1,-1,rng.randrange(-8,9),rng.randrange(-128,128)])
               for _ in range(length)]
        row[-1] = row[-1] or 1
        row[0] = rng.choice([row[0],rng.randrange(-666,667)])
        row[-1] = row[-1] or -1
        yield row+[0]*(n-length)
    # Cross each Rice adaptation boundary and then force an escape.
    for value in (7, 8, 15, 16, 31, 32, 63, 64, 119):
        yield [-666]+[127]*(n-2)+[value+(8 if n<=10 else 6)]


def rtl_check(work, n, *, motion=False):
    stream = work/'vectors.txt'
    total = 0
    with stream.open('w') as out:
        for j, values in enumerate(vectors(n)):
            key = bool(j%2)
            qctx = int(motion and not key)
            cdf = (encoder.DC_SIGN_Q1 if qctx else encoder.DC_SIGN)[j%3]
            tokens = list(ac_symbols.symbols(values,key,cdf,qctx))
            ac = sum((v & 255) << (8*i) for i,v in enumerate(values[1:]))
            print(int(key),cdf,f'{values[0]&2047:x}',f'{ac:x}',len(tokens),file=out)
            total += len(tokens)
            for s, probs in tokens:
                if probs is None:
                    print(s,0,0,0,file=out)
                else:
                    print(s,len(probs)+1,probs[s-1] if s else 0,
                          probs[s] if s<len(probs) else 0,file=out)
    sim = work/'sim'
    subprocess.run(['iverilog','-g2012','-s','av2_ac_symbols_tb',
                    f'-Pav2_ac_symbols_tb.N={n}',f'-Pav2_ac_symbols_tb.MOTION={int(motion)}',
                    '-o',sim,
                    ROOT/'rtl/av2_ac_symbols.sv',ROOT/'rtl/av2_ac_tables.sv',
                    ROOT/'verify/av2_ac_symbols_tb.sv'],check=True)
    result = subprocess.run(['vvp',sim,f'+input={stream}'],capture_output=True,text=True)
    if result.returncode:
        raise RuntimeError(result.stdout+result.stderr)
    row = result.stdout.splitlines()[0].split()
    if row[:3] != ['AC_SYMBOLS_OK',str(j+1),str(total)]:
        raise RuntimeError(result.stdout)
    print(f'N={n} motion={motion} {j+1} blocks {total} tokens {row[3]} clocks including stalls')


def decode_check(work, avmdec):
    """Vary EOB and signs at all 64 scan positions, including nonzero AC at DC=0."""
    packets = []
    expected = bytearray()
    neutral = bytes([128])*256
    anchor = [neutral]*8160
    for index in range(3):
        blocks = [(0,0,0,0)]*8160
        # AC on bottom key rows leaves a flat reference for the inter tests.
        for j,values in enumerate(vectors(64)):
            blocks[(60 if index == 0 else 6*index)*120+j] = (
                max(-666,min(666,values[0])),0,0,*values[1:])
        if index == 2:
            blocks.reverse()
            # Keep inter residuals strictly above the key detail.
            blocks = blocks[120*10:]+[(0,0,0,0)]*(120*10)
        tile = av2_range.encode(encoder.symbols(blocks,index==0))
        packets.append(encoder.packet(tile,index))
        pixels = anchor.copy()
        for x,y,_ in encoder.positions():
            j = 120*y+x
            if index:
                if not any(blocks[j]):
                    continue
                assert anchor[j] == neutral
                pred = 128
            else:
                pred = ac_inverse.predict(sum(pixels[j-120][-16:]) if y else None,
                                          sum(pixels[j-1][15::16]) if x else None)
            pixels[j] = ac_inverse.inverse(pred,blocks[j][0],blocks[j][3:])
        if not index:
            anchor = pixels
        for y in range(1080):
            offset = (y//16)*120
            a = (y%16)*16
            for block in pixels[offset:offset+120]:
                expected.extend(block[a:a+16])
        expected.extend(bytes([128])*(VISIBLE//3))
    movie, raw = work/'kpp.ivf', work/'decoded.yuv'
    write_ivf(movie,packets)
    result = subprocess.run([avmdec,'--rawvideo','-o',raw,movie],capture_output=True)
    if result.returncode or b'Warning' in result.stderr:
        raise RuntimeError(result.stderr.decode())
    decoded = raw.read_bytes()
    if decoded != expected:
        i = next((i for i,(x,y) in enumerate(zip(decoded,expected)) if x!=y),
                 min(len(decoded),len(expected)))
        raise ValueError(f'AVM difference at frame {i//VISIBLE} offset {i%VISIBLE}')
    print('AVM KPP visible samples matched',len(decoded))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--avmdec',type=Path)
    p.add_argument('--n',type=int,nargs='*',default=[2,36,64])
    args = p.parse_args()
    if (ROOT/'rtl/av2_ac_tables.sv').read_text() != gen_ac_tables.render():
        raise ValueError('stale AC probability tables')
    with tempfile.TemporaryDirectory() as d:
        for n in args.n:
            rtl_check(Path(d),n)
            rtl_check(Path(d),n,motion=True)
        if args.avmdec:
            decode_check(Path(d),args.avmdec)
