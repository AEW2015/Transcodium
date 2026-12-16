"""Exercise both rolling byte thresholds, abort a busy key, and verify recovery.

All input pixels are generated below. Use --simulator to reuse the camera
binary saved by AV2_BURST=1 AV2_SIMULATOR=... bash stream.sh ... --timed.
For --detail, use AV2_DETAIL=1. For --adaptive, use AV2_ADAPTIVE=1.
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

# Key/inter tile hashes from the two-position pruning experiment, stock-decoded
# with AVM 1.0.0. Pin both pairs independently of the in-tree model.
DETAIL_COLD = (
    'a8c78cfdf5a76d840bfb3583794aebfd3df64e6d2806dd32cfc5f4f28ca47f25',
    '44509f6b59c8f5d416fde17123f3c26c50d31c033bc87d197e6ca2ef33433ea2',
)
DETAIL_PRESSURED = (
    '889d598354a8c09c87d92aaec2812ccac2debfb7a06c302177646aecbb44be2e',
    '43d5c3eb8f880d7ec9c6284019f29e5a0a32c4214210232dfe6c60f34cbc8c5c',
)


def checker(invert_rows=0):
    # Align every 16x16 block with the DCT, leaving the entire last block row neutral.
    def plane(side):
        a, b = bytes([24])*side, bytes([232])*side
        rows = ((a+b)*(60*side), (b+a)*(60*side))
        return (b''.join(rows[(i % 2) ^ (i < invert_rows)] for i in range(67))
                + bytes([128])*(120*side*side))

    return plane(16) + plane(8)*2


def texture(chroma, stripe=131):
    # A faint vertical stripe produces unit AC in scan positions 14 and 20.
    # A +4 change in U survives the usual deadzone, but not the tight one.
    y = (bytes([stripe]) + bytes([128])*15)*(120*1072) + bytes([128])*(16*1920)
    u = bytes([chroma])*(960*536) + bytes([128])*(960*8)
    return y + u + bytes([128])*(960*544)


def detail_texture(inter):
    # A stronger stripe keeps unit AC 14 and 20 eligible until pressure
    # shortens the key scan. Use the first six blocks for causal edge cases.
    raw = bytearray(texture(132 if inter else 128, stripe=135))
    # Both 4x4 patches generate signed units at scans 1, 2, 3 and 5.
    # The first two survive unconditionally. Scan 3 is pruned. Only the ±7
    # patches have a large predecessor (scan 4). On inter, scan 5 is ±4
    # so the magnitude difference exceeds three only for a pruned anchor.
    for block, delta in enumerate((7, 4, -7, -4)):
        if inter:
            delta = 24 if delta > 0 else -24
        for y in range(16):
            start = y*1920 + block*16
            raw[start:start+16] = bytes([128 + (delta if y < 4 else 0)])*4 + bytes([128])*12
    # Move the stripe in two more blocks. Their first large coefficient
    # arrives at scan 9, too late to save scan 5 but early enough for 14.
    for block, delta in enumerate((7, -7), start=4):
        for y in range(16):
            start = y*1920 + block*16
            raw[start] = 128
            raw[start+5] = 128+delta
    return bytes(raw)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def new_model(detail, adaptive=False):
    if detail:
        return ACEncoder(motion=True, burst=True, detail=True, adaptive=adaptive)
    return ACEncoder(motion=True, burst=True)


def check_detail_anchor(model, pressured):
    anchor = model.anchor[1]
    require(anchor[:4, :5].tolist() == [
        [1, 1, 0, 2, 1], [1, 1, 0, 0, 0],
        [-1, -1, 0, -2, -1], [-1, -1, 0, 0, 0],
    ], 'Expected unit AC at scans 1–2, none at 3, and scan 5 only after a strong 4')
    late = 0 if pressured else 1
    require(anchor[4:6, [4, 8, 13]].tolist() == [[0, -2, -late], [0, 2, late]],
            'Incorrect key scan decisions before or after a late large AC')


def check(work, simulator, decoder, detail=False, adaptive=False):
    # Three large key/inter pairs, then a partial inversion. The probing key
    # starts between the thresholds and crosses the second on retirement.
    detail = detail or adaptive
    label = 'ADAPTIVE' if adaptive else 'DETAIL' if detail else 'BURST'
    a, b = checker(), checker(67)
    probe = [detail_texture(False), detail_texture(True)] if detail else [texture(128), texture(132)]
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
        env = dict(os.environ, AV2_BURST='1', AV2_DETAIL=str(int(detail)),
                   AV2_ADAPTIVE=str(int(adaptive)), AV2_SIMULATOR=str(simulator))
        subprocess.run(['bash', ROOT/'verify/stream.sh', src, cold, *flags, '--skip-idle'],
                       env=env, check=True)
    else:
        subprocess.run([simulator, src, cold, *flags, '--skip-idle'], check=True)
    with src.open('wb') as f:
        f.writelines(pictures)
    print(f'{label}_INPUT_SHA256', sha256(src.read_bytes()).hexdigest(), flush=True)
    subprocess.run([simulator, src, stress, *flags, '--fault', str(fault)], check=True)
    with (stress/'metrics.csv').open() as f:
        rows = list(csv.DictReader(f))
    require(len(rows) == len(pictures), 'Missing RTL metrics')
    # Original tile costs drive both profiles. When entropy adaptation
    # is enabled, compute them independently using the frozen encoder.
    costs = [int(r['bytes']) for r in rows]
    if adaptive:
        baseline = new_model(True)
        costs = [len(baseline.encode(raw)[1]) for raw in prefix]
    def recent(i):
        return sum(costs[max(0,i-29):i])

    before_key, before_inter = recent(len(warm)), recent(len(warm)+1)
    require(614400 <= before_key < 704512 <= before_inter, 'Missing threshold transition')
    require(recent(fault) >= 704512, 'Budget relaxed before fault')
    encoded, expected = [], sha256()
    model = new_model(detail, adaptive)
    for i, (row, raw) in enumerate(zip(rows, pictures)):
        path = stress/f'{i:04d}.tile'
        require(int(row['frame']) == i and int(row['byte_stalls']) > 0 and
                0 < int(row['fifo_peak']) <= 1024, f'Missing timed backpressure at {i}')
        if i == fault:
            require(model.index == 0 and row['key'] == '1' and row['status'] == 'abort'
                    and int(row['first_cycle']) >= 0 and int(row['bytes']) == 0
                    and not path.exists(), 'Expected a partial key discarded on fault')
            model = new_model(detail, adaptive)
            continue
        idx, tile, _, recon = model.encode(raw)
        if detail and i in (len(warm), fault+1):
            check_detail_anchor(model, pressured=i == len(warm))
        actual = path.read_bytes()
        require(row['status'] == 'ok' and int(row['key']) == (idx == 0)
                and int(row['bytes']) == len(actual) and actual == tile,
                f'RTL and model differ at {i}')
        expected.update(recon)
        encoded.append(packet(actual, idx, ac=True, motion=True, adaptive=adaptive))
    for j in range(2):
        clean = (cold/f'{j:04d}.tile').read_bytes()
        reduced = (stress/f'{len(warm)+j:04d}.tile').read_bytes()
        restored = (stress/f'{fault+1+j:04d}.tile').read_bytes()
        require(len(reduced) < len(clean) and restored == clean,
                f'Probe {j} did not respond to pressure and return to cold-start bytes')
        if detail and not adaptive:
            require(sha256(clean).hexdigest() == DETAIL_COLD[j]
                    and sha256(reduced).hexdigest() == DETAIL_PRESSURED[j],
                    f'Unexpected detail tile bytes at probe {j}')
    # Stock-decode every accepted picture as a single stream across the gap.
    ivf, decoded = work/'accepted.ivf', work/'decoded.i420'
    write_ivf(ivf, encoded)
    run = subprocess.run([decoder, '--threads=1', '--rawvideo', '-o', decoded, ivf],
                         check=True, capture_output=True)
    require(b'warning' not in run.stderr.lower(), run.stderr.decode(errors='replace'))
    require(sha256(decoded.read_bytes()).digest() == expected.digest(), 'AVM decode mismatch')
    print(f'{label}_RECOVERY_PASS key_history={before_key} inter_history={before_inter} '
          f'abort_history={recent(fault)} avm_frames={len(encoded)}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--simulator', type=Path, help='Saved camera simulator for the chosen profile')
    parser.add_argument('--detail', action='store_true', help='Exercise causal key coefficient pruning')
    parser.add_argument('--adaptive', action='store_true', help='Exercise adaptive entropy and frozen costs')
    parser.add_argument('--avmdec', type=Path, default=ROOT/'tools/build/bin/avmdec')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='av2-burst-recovery-') as td:
        check(Path(td), args.simulator.resolve() if args.simulator else None, args.avmdec,
              args.detail, args.adaptive)
