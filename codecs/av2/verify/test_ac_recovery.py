"""Expect aborts on forced faults and on an unthrottled, full-band noise key."""
import argparse
import csv
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from sequence import FRAME, vectors

HERE = Path(__file__).resolve().parent


def verify(path, slot, reason, key):
    with (path/'metrics.csv').open() as f:
        rows = list(csv.DictReader(f))
    if (len(rows) != slot+2 or rows[slot]['status'] != reason or
            (path/f'{slot:04d}.tile').exists() or rows[slot+1]['status'] != 'ok' or
            rows[slot+1]['key'] != '1' or (path/f'{slot+1:04d}.tile').read_bytes() != key):
        raise ValueError(f'Expected a clean recovery after {reason}, got {rows}')
    if reason == 'overflow' and int(rows[slot]['fifo_peak']) != 1024:
        raise ValueError('Expected the camera FIFO to be full')


def test(work, binary):
    source = work/'three.i420'
    source.write_bytes(b''.join(vectors(False)))
    if binary is None:
        binary = work/'sensor'
        subprocess.run(['bash', HERE/'stream.sh', source, work/'baseline', '--timed'],
                       env=dict(os.environ, AV2_AC='1', AV2_SIMULATOR=str(binary)), check=True)
    else:
        subprocess.run([binary, source, work/'baseline', '--timed'], check=True)
    key = (work/'baseline/0000.tile').read_bytes()
    for mode, reason in (('fault', 'abort'), ('reset', 'reset'), ('overflow', 'overflow')):
        subprocess.run([binary, source, work/mode, '--burst', '--'+mode, '1'], check=True)
        verify(work/mode, 1, reason, key)
    # Reproduce the random raster of the deterministic nine-picture proof.
    noise = bytearray(next(v for i, v in enumerate(vectors(True)) if i == 6))
    for offset, n in ((2073600, 15360), (2607360, 3840), (3129600, 3840)):
        noise[offset:offset+n] = bytes([128])*n
    source.write_bytes(noise+bytes([128])*FRAME)
    for mode, flags in (('timed', []), ('burst', ['--stalls'])):
        out = work/('noise-'+mode)
        subprocess.run([binary, source, out, '--'+mode, *flags, '--expect-overflow', '0'], check=True)
        verify(out, 0, 'overflow', key)
    print('AC_RECOVERY_PASS')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--simulator', type=Path, help='Saved AV2_AC=1 camera simulation')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='ac-fault-') as td:
        test(Path(td), args.simulator.resolve() if args.simulator else None)
