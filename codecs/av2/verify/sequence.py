"""Create, packetize and stock-decode paired model or simulated frames."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import random
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "model"))
from encoder import Encoder, FRAME, packet, expand
VISIBLE = 1920 * 1080 * 3 // 2


def vectors(stress):
    neutral = bytes([128])*FRAME
    yield neutral
    square = bytearray(neutral)
    for y in range(416, 672):
        square[y*1920+832:y*1920+1088] = bytes([224])*256
    yield square
    yield neutral
    if stress:
        rng = random.Random(477)
        for k in range(3):
            blocks = [tuple(rng.randrange(256) for _ in range(3)) for _ in range(8160)]
            yield expand(blocks, crop=False)
        yield rng.randbytes(FRAME)
        yield bytes([16])*FRAME
        yield bytes([235])*FRAME


def write_ivf(out, packets):
    with out.open('wb') as f:
        f.write(struct.pack('<4sHH4sHHIIII', b'DKIF', 0, 32, b'AV02', 1920, 1088, 30, 1, len(packets), 0))
        for i, p in enumerate(packets):
            f.write(struct.pack('<IQ', len(p), i))
            f.write(p)


def check(args):
    work = args.work
    work.mkdir(exist_ok=True, parents=True)
    src = args.source or work/'three.i420'
    if not args.source:
        src.write_bytes(b''.join(vectors(args.stress)))
    if args.adaptive:
        args.detail = True
    if args.detail:
        args.burst = True
    if args.burst:
        args.motion = True
    if args.motion:
        args.ac = True
    if args.ac:
        from ac_encoder import ACEncoder
        from functools import partial
        factory = partial(ACEncoder, motion=args.motion, burst=args.burst, detail=args.detail,
                          adaptive=args.adaptive)
    else:
        factory = Encoder
    model = factory(args.deadzone)
    data, details = [], []
    if args.rtl:
        with (args.rtl/'metrics.csv').open() as metrics:
            measurements = list(csv.DictReader(metrics))
    with src.open('rb') as f:
        while (not args.frames or len(data) < args.frames) and (raw := f.read(FRAME)):
            i = len(data)
            idx, tile, native, recon = model.encode(raw)
            name = f'{i:04d}.tile'
            if args.rtl:
                row = measurements[i]
                actual = (args.rtl/name).read_bytes()
                if (int(row['frame']), row['status'], int(row['key']), int(row['bytes'])) != (
                        i, 'ok', int(idx == 0), len(actual)):
                    raise ValueError(f'Unexpected RTL metadata at frame {i}: {row}')
                if actual != tile:
                    j = next((k for k,(a,b) in enumerate(zip(actual,tile)) if a != b),min(len(tile),len(actual)))
                    raise ValueError(f'frame {i}, tile offset {j}, RTL {actual[j:j+8].hex()}, model {tile[j:j+8].hex()}')
                native = packet(actual,idx,ac=args.ac,motion=args.motion,adaptive=args.adaptive)
            else:
                (work/name).write_bytes(tile)
            data.append(native)
            details.append(dict(index=i, key=idx==0, tile=len(tile), packet=len(native),
                                input_sha256=hashlib.sha256(raw).hexdigest(),
                                decoded_sha256=hashlib.sha256(recon).hexdigest()))
    if not data or (not args.source and [p["key"] for p in details[:3]] != [True, False, False]):
        raise ValueError("missing key-inter-inter sequence")
    if args.rtl and len(measurements) != len(data):
        raise ValueError(f'Found {len(measurements)} RTL records for {len(data)} inputs')
    stream = work/'stream.ivf'
    write_ivf(stream, data)
    out = work/'decoded.i420'
    result = subprocess.run([args.avmdec,'--rawvideo','-o',out,stream], check=True, capture_output=True)
    if b'Warning' in result.stderr:
        raise ValueError(result.stderr.decode())
    size = out.stat().st_size
    if size != len(data)*VISIBLE:
        raise ValueError(f'visible output {size}, expected {len(data)*VISIBLE}')
    digest = hashlib.sha256()
    with out.open('rb') as visible:
        for i, frame in enumerate(details):
            decoded = visible.read(VISIBLE)
            digest.update(decoded)
            if hashlib.sha256(decoded).hexdigest() == frame['decoded_sha256']:
                continue
            # Replay only on failure to keep long camera comparisons memory bounded.
            replay = factory(args.deadzone)
            with src.open('rb') as source:
                for _ in range(i+1):
                    expected = replay.encode(source.read(FRAME))[3]
            j = next(k for k,(a,b) in enumerate(zip(decoded,expected)) if a!=b)
            plane, pos, stride = ('Y',j,1920) if j < 2073600 else (
                ('U',j-2073600,960) if j < 2592000 else ('V',j-2592000,960))
            raise ValueError(f'frame {i} {plane} x={pos%stride} y={pos//stride} model={expected[j]} stock={decoded[j]}')
    report = dict(source='RTL' if args.rtl else 'model', frames=details,
                  ivf_sha256=hashlib.sha256(stream.read_bytes()).hexdigest(),
                  visible_sha256=digest.hexdigest())
    (work/'verified.json').write_text(json.dumps(report,indent=2)+'\n')
    print(report["source"],len(data),'AVM_MATCH',report['ivf_sha256'],[len(p) for p in data[:10]])


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('work',type=Path)
    p.add_argument('--avmdec',type=Path,default=ROOT/'tools/build/bin/avmdec')
    p.add_argument('--source',type=Path)
    p.add_argument('--ac',action='store_true')
    p.add_argument('--adaptive',action='store_true',help='detail with within-tile CDF updates')
    p.add_argument('--detail',action='store_true',help='selective key coefficients and motion control')
    p.add_argument('--burst',action='store_true',help='64x64 skip and rolling rate control')
    p.add_argument('--motion',action='store_true',help='AC key at Q80 and inter at Q128')
    p.add_argument('--stress',action='store_true')
    p.add_argument('--frames',type=int)
    p.add_argument('--rtl',type=Path)
    p.add_argument('--deadzone',type=int,default=2)
    check(p.parse_args())
