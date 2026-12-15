"""Timed post-ISP replay of simultaneous full-screen changes in all three planes."""
import argparse
import csv
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def flash(value):
    # The J31 source pads the bottom of each plane with 128.
    return b''.join(bytes([value]) * (width * height) + bytes([128]) * (width * pad)
                    for width, height, pad in ((1920,1080,8), (960,540,4), (960,540,4)))


def replay(work, levels, stalls, avmdec):
    data = b''.join(flash(v) for v in levels)
    src = work/'source.i420'
    src.write_bytes(data)
    out = work/'rtl'
    print('I420', levels, sha256(data).hexdigest(), flush=True)
    subprocess.run(['bash', HERE/'stream.sh', src, out, '--burst',
                    *(['--stalls'] if stalls else [])], check=True)
    subprocess.run([sys.executable, '-B', HERE/'sequence.py', work/'decoded',
                    '--source', src, '--rtl', out, '--avmdec', avmdec], check=True)
    with (out/'metrics.csv').open() as f:
        rows = list(csv.DictReader(f))
    if len(rows) != len(levels):
        raise ValueError('Missing picture')
    for row in rows:
        if (row['status'] != 'ok' or int(row['fifo_peak']) > 1024 or
                not 0 <= int(row['first_cycle']) < int(row['last_pixel_cycle'])
                < int(row['last_cycle']) < int(row['period_cycles'])):
            raise ValueError(row)
    print('AV2_BURST_PASS', levels, 'stalls', stalls)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avmdec', type=Path, default=HERE.parent/'tools/build/bin/avmdec')
    args = parser.parse_args()
    for values, stalled in (((128, 16, 235), False), ((0, 255, 255, 0), True)):
        with TemporaryDirectory(prefix='av2-burst-') as td:
            replay(Path(td), values, stalled, args.avmdec)
