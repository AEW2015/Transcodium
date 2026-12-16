"""Public motion and exposure test for the AV2 detail camera simulator."""
import argparse
import csv
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from sequence import ROOT


def flat(value, blocks=0):
    # Leave the first strip and neutral bottom padding intact. Changing only
    # the middle rows isolates inter cost from the brightness detector.
    y = bytearray([value]) * (1920*1080)
    start = 16*1920
    y[start:start+256*blocks] = bytes([164]) * (256*blocks)
    return bytes(y) + bytes([128]) * (8*1920 + 2*960*544)


def run(simulator, adaptive=False):
    small, large = flat(128, 5520), flat(128, 6360)
    neutral, bright = flat(128), flat(144)
    pictures = [
        neutral, neutral, neutral, small, large, neutral,  # rising cost requests key 5
        bright, bright, neutral,                        # same-picture keys 6 and 8
        small, large, large, small, neutral,            # too young, equal, then falling
    ]
    with TemporaryDirectory(prefix='av2-detail-') as scratch:
        folder = Path(scratch)
        src, rtl = folder/'source.i420', folder/'rtl'
        with src.open('wb') as f:
            for p in pictures:
                f.write(p)
        subprocess.run([simulator, src, rtl, '--timed', '--stalls', '--skip-idle'], check=True)
        with (rtl/'metrics.csv').open() as f:
            rows = list(csv.DictReader(f))
        keys = [i for i, row in enumerate(rows) if int(row['key'])]
        if keys != [0, 5, 6, 8] or len(rows) != len(pictures):
            raise ValueError(f'Unexpected detail refreshes {keys}')
        costs = [int(r['bytes']) for r in rows]
        if adaptive:
            # The refresh at 5 must still occur when the actual adaptive
            # packets are too small to trigger either pressure threshold.
            from ac_encoder import ACEncoder
            baseline = ACEncoder(motion=True, burst=True, detail=True)
            if max(costs[3:5]) >= 17408:
                raise ValueError('Expected short adaptive inter tiles')
            costs = [len(baseline.encode(raw)[1]) for raw in pictures[:5]]
        if not 17408 <= costs[3] < costs[4] < 22528:
            raise ValueError('Test must exercise the intermediate pressure range')
        if any(row['status'] != 'ok' or int(row['pixel_stalls']) for row in rows):
            raise ValueError('Timed input failed or stalled')
        if any(int(rows[i]['first_cycle']) >= 50000 for i in keys):
            raise ValueError('Key waited for an entire superblock')
        subprocess.run([sys.executable, '-B', ROOT/'verify/sequence.py',
                        folder/'checked', '--adaptive' if adaptive else '--detail',
                        '--source', src, '--rtl', rtl], check=True)
        print(f'DETAIL_SEQUENCE_PASS frames={len(rows)} keys={keys}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--simulator', required=True, type=Path,
                        help='Timed executable built by stream.sh with AV2_DETAIL=1')
    parser.add_argument('--adaptive', action='store_true', help='Use an AV2_ADAPTIVE=1 simulator')
    args = parser.parse_args()
    run(args.simulator.resolve(strict=True), args.adaptive)
