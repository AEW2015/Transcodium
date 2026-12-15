"""Check Q80 forward math and compare the strip RTL on one full padded frame."""
import argparse
from pathlib import Path
from random import Random
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'model'))
from ac_forward import STEP, blocks, forward, quantize

YSIZE = 1920*1088
SIZE = 3*YSIZE//2


def test_quantization():
    for q in range(130):
        for delta in (-1, 0, 1):
            value = q*STEP + STEP//2 + delta
            expected = min(q + (delta >= 0), 127)
            assert quantize(value) == expected and quantize(-value) == -expected
    for scaled in range(65536):
        assert min(127, scaled*2675 >> 17) == min(127, scaled//49)


def test_forward():
    # A constant predictor changes DC only. The first two ACs are the
    # vertical and horizontal fundamentals, both signs can saturate.
    for n in (36, 55):
        assert forward(bytes([255])*256, n) == (0,)*(n-1)
        for inv in (0, 255):
            top = bytes([inv ^ 255])*128 + bytes([inv])*128
            left = (bytes([inv ^ 255])*8 + bytes([inv])*8)*16
            peak = -127 if inv else 127
            assert forward(top, n)[:2] == (peak, 0)
            assert forward(left, n)[:2] == (0, peak)
        noise = Random(477).randbytes(256)
        assert forward(noise, n) == tuple(-q for q in forward(bytes(255-x for x in noise), n))


def synthetic():
    raw = bytearray(Random(477).randbytes(SIZE))
    for y in range(1080):
        # Flat, alternating edges in both orientations, then random bytes.
        stripe = bytes([255 if y%16 < 8 else 0])*16
        line = bytes(16) + bytes([255])*16 + stripe + bytes(255-x for x in stripe)
        line += (bytes(8) + bytes([255])*16 + bytes(8))
        raw[y*1920:y*1920+len(line)] = line
    raw[1080*1920:YSIZE] = bytes([128])*(8*1920)
    for off in (YSIZE, YSIZE*5//4):
        raw[off+540*960:off+544*960] = bytes([128])*(4*960)
    return raw


def square(raw, offset, width, side, x, y):
    start = offset + (width*y + x)*side
    return b''.join(raw[i:i+side] for i in range(start, start+side*width, width))


def vectors(raw, n, directory):
    (directory / 'raw.i420').write_bytes(raw)
    try:
        model = blocks(raw, n)
    except ImportError:
        model = None  # NumPy is optional. Always compute the scalar oracle.
    with (directory / 'expected.hex').open('w') as file:
        for y in range(68):
            for x in range(120):
                pixels = square(raw, 0, 1920, 16, x, y)
                total = sum(pixels)
                u, v = ((sum(square(raw, off, 960, 8, x, y))+32)//64
                        for off in (YSIZE, YSIZE*5//4))
                levels = forward(pixels, n)
                if model is not None:
                    assert tuple(model[y, x]) == levels, (x, y)
                data = bytes([(total+128)//256, u, v]) + total.to_bytes(2, 'little')
                data += bytes(q & 255 for q in levels)
                print(data[::-1].hex(), file=file)


def replay(raw, n):
    if len(raw) != SIZE:
        raise ValueError('expected a padded 1920x1088 I420 frame')
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        vectors(raw, n, directory)
        top = 'av2_ac_strips_tb'
        build = subprocess.run([
            'verilator', '--binary', '-j', '2', '--timing', '--top-module', top,
            f'-GN={n}', ROOT/'rtl/av2_ac_forward.sv', ROOT/'rtl/av2_ac_strips.sv',
            ROOT/f'verify/{top}.sv'
        ], cwd=temp, capture_output=True, text=True)
        if build.returncode:
            sys.stderr.write(build.stdout + build.stderr)
            build.check_returncode()
        subprocess.run([directory/'obj_dir'/f'V{top}'], cwd=temp, check=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--n', type=int, choices=(36, 55), default=36)
    p.add_argument('--frame', type=Path, help='padded I420 file, first frame only')
    args = p.parse_args()
    test_quantization()
    test_forward()
    if args.frame:
        with args.frame.open('rb') as stream:
            frame = stream.read(SIZE)
    else:
        frame = synthetic()
    replay(frame, args.n)
