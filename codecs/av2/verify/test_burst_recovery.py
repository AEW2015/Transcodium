"""Exercise both rolling byte thresholds, abort a busy key, and verify recovery.

All input pixels are generated below. Use --simulator to reuse the camera
binary saved by AV2_BURST=1 AV2_SIMULATOR=... bash stream.sh ... --timed.
"""
import argparse
import csv
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from sequence import ROOT, packet, write_ivf
from ac_encoder import ACEncoder


def checker(invert_rows=0):
    # Align every 16x16 block with the DCT, leaving the entire last block row neutral.
    def plane(side):
        a, b = bytes([24])*side, bytes([232])*side
        rows = ((a+b)*(60*side), (b+a)*(60*side))
        return (b''.join(rows[(i % 2) ^ (i < invert_rows)] for i in range(67))
                + bytes([128])*(120*side*side))

    return plane(16) + plane(8)*2


def texture(chroma):
    # A faint vertical stripe produces unit AC in scan positions 14 and 20.
    # A +4 change in U survives the usual deadzone, but not the tight one.
    y = (bytes([131]) + bytes([128])*15)*(120*1072) + bytes([128])*(16*1920)
    u = bytes([chroma])*(960*536) + bytes([128])*(960*8)
    return y + u + bytes([128])*(960*544)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check(work, simulator, decoder):
    # Three large key/inter pairs, then a partial inversion. The probing key
    # starts between the thresholds and crosses the second on retirement.
    a, b = checker(), checker(67)
    probe = [texture(128), texture(132)]
    warm = [a, b]*3 + [a, checker(20)]
    prefix = warm + probe + [a]  # The large second inter requests another key.
    fault = len(prefix)
    pictures = prefix + [b] + probe
    cold, stress = work/'cold', work/'stress'
    src = work/'source.i420'
    src.write_bytes(b''.join(probe))
    flags = ['--timed', '--stalls']
    if simulator is None:
        simulator = work/'sim'
        env = dict(os.environ, AV2_BURST='1', AV2_SIMULATOR=str(simulator))
        subprocess.run(['bash', ROOT/'verify/stream.sh', src, cold, *flags, '--skip-idle'],
                       env=env, check=True)
    else:
        subprocess.run([simulator, src, cold, *flags, '--skip-idle'], check=True)
    with src.open('wb') as f:
        f.writelines(pictures)
    print('BURST_INPUT_SHA256', sha256(src.read_bytes()).hexdigest(), flush=True)
    subprocess.run([simulator, src, stress, *flags, '--fault', str(fault)], check=True)
    with (stress/'metrics.csv').open() as f:
        rows = list(csv.DictReader(f))
    require(len(rows) == len(pictures), 'Missing RTL metrics')
    # Measure accepted tile bytes, excluding headers and estimated skip credits.
    def recent(i):
        return sum(int(r['bytes']) for r in rows[max(0,i-29):i])

    before_key, before_inter = recent(len(warm)), recent(len(warm)+1)
    require(614400 <= before_key < 704512 <= before_inter, 'Missing threshold transition')
    require(recent(fault) >= 704512, 'Budget relaxed before fault')
    encoded, expected = [], sha256()
    model = ACEncoder(motion=True, burst=True)
    for i, (row, raw) in enumerate(zip(rows, pictures)):
        path = stress/f'{i:04d}.tile'
        require(int(row['frame']) == i and int(row['byte_stalls']) > 0 and
                0 < int(row['fifo_peak']) <= 1024, f'Missing timed backpressure at {i}')
        if i == fault:
            require(model.index == 0 and row['key'] == '1' and row['status'] == 'abort'
                    and int(row['first_cycle']) >= 0 and int(row['bytes']) == 0
                    and not path.exists(), 'Expected a partial key discarded on fault')
            model = ACEncoder(motion=True, burst=True)
            continue
        idx, tile, _, recon = model.encode(raw)
        actual = path.read_bytes()
        require(row['status'] == 'ok' and int(row['key']) == (idx == 0)
                and int(row['bytes']) == len(actual) and actual == tile,
                f'RTL and model differ at {i}')
        expected.update(recon)
        encoded.append(packet(actual, idx, ac=True, motion=True))
    for j in range(2):
        clean = (cold/f'{j:04d}.tile').read_bytes()
        reduced = (stress/f'{len(warm)+j:04d}.tile').read_bytes()
        restored = (stress/f'{fault+1+j:04d}.tile').read_bytes()
        require(len(reduced) < len(clean) and restored == clean,
                f'Probe {j} did not respond to pressure and return to cold-start bytes')
    # Stock-decode every accepted picture as a single stream across the gap.
    ivf, decoded = work/'accepted.ivf', work/'decoded.i420'
    write_ivf(ivf, encoded)
    run = subprocess.run([decoder, '--threads=1', '--rawvideo', '-o', decoded, ivf],
                         check=True, capture_output=True)
    require(b'warning' not in run.stderr.lower(), run.stderr.decode(errors='replace'))
    require(sha256(decoded.read_bytes()).digest() == expected.digest(), 'AVM decode mismatch')
    print(f'BURST_RECOVERY_PASS key_history={before_key} inter_history={before_inter} '
          f'abort_history={recent(fault)} avm_frames={len(encoded)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--simulator', type=Path, help='Saved AV2_BURST=1 camera simulator')
    parser.add_argument('--avmdec', type=Path, default=ROOT/'tools/build/bin/avmdec')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='av2-burst-recovery-') as td:
        check(Path(td), args.simulator.resolve() if args.simulator else None, args.avmdec)
