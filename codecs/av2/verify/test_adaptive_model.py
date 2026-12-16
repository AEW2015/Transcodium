"""Check AV2 §8.2 adaptation, generated constants and bit-exact AVM output."""
import argparse
from hashlib import sha256
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory

from gen_adaptive import ROOT, render, render_rates
from av2_adaptive import adapt, initial_rows, update
from av2_range import encode
from encoder import packet, symbols
from sequence import VISIBLE, write_ivf


def test_headers():
    # Order hints 0, 1 and 119. Only disable_cdf_update changes.
    for idx, header, bit in (
        (0, '01081604807d00355dfe1ff89000000ea000000002837012840610f002a00480', 14),
        (1, '0108081cf807e030001080', 26),
        (119, '0108081cf9dfe030001080', 26),
    ):
        frozen = bytes.fromhex(header)
        assert packet(b'\x80', idx, ac=True, motion=True) == frozen
        adaptive = bytearray(frozen)
        adaptive[-(7 if idx else 5) + bit//8] ^= 128 >> (bit%8)
        assert packet(b'\x80', idx, ac=True, motion=True, adaptive=True) == adaptive


def test_rates():
    # A middle symbol pulls the two sides of the CDF in opposite directions.
    assert update((10043, 11100), 1, 4) == (9416, 12454)
    # Row 63 uses shifts 4, 5 and 6 in both banks. Count only the
    # arithmetic symbols in this row, ignoring bypass bits and other rows.
    rows = initial_rows(0)
    tokens = [(1, rows[63]), (0, None), (0, rows[93])]*70
    first = list(adapt(tokens, 0))
    assert first == list(adapt(tokens, 0))  # independent tile restart
    assert all(t == (0, None) for t in first[1::3])
    assert [first[3*i][1][0] for i in (0, 1, 15, 16, 17, 31, 32, 33, 63, 69)] == [
        16391, 15367, 6230, 5841, 5659, 3634, 3521, 3466, 2172, 1980]


def test_tx_context():
    rows = initial_rows(1)
    tokens, offsets = [], []
    # The EOB group and extra bits reconstruct the last scan position.
    # The first three low-diagonal cases are 0, 1 and 16, not 0, 1 and 2.
    for tail in (0, 1, 2, 16, 17, 32):
        group = tail.bit_length()
        tokens.append((group, rows[62]))
        for j in reversed(range(group-1)):
            tokens.append(((tail >> j) & 1, rows[63] if j == group-2 else None))
        offsets.append(len(tokens))
        tokens.append((1, (16384,)))
    coded = list(adapt(tokens, 1))
    assert [coded[i][1][0] for i in offsets] == [16384, 15360, 16384, 14400, 15360, 14400]


def test_rom():
    assert render() == (ROOT/'rtl/av2_adaptive_tables.sv').read_text()


def picture(order):
    # Alternate empty superblocks, sparse residues and dense signed levels.
    # Exercise every reachable EOB including 16, 32 and 35.
    rng = random.Random(477 + order)
    zero = (0,)*38
    blocks = []
    for i in range(8160):
        x, y = i % 120, i // 120
        if order == 2 or (x//4 + 3*(y//4)) % 4 == 0:
            blocks.append(zero)
            continue
        tail = i % 36
        ac = [rng.choice((0, 0, 0, -3, -1, 1, 2, 6)) for _ in range(tail)]
        if ac:
            ac[-1] = rng.choice((-64, -1, 1, 32))
        dc = rng.choice((-16, -1, 0, 1, 16))
        uv = (rng.choice((-9, 0, 2)), rng.choice((-7, 0, 5)))
        blocks.append((dc, *uv, *ac, *([0]*(35-tail))))
    return blocks


def compare_decode(decoder):
    streams = [[], []]
    for idx in range(3):
        levels = picture(idx)
        for adaptive, units in enumerate(streams):
            tile = encode(symbols(levels, idx == 0, qctx=int(idx != 0),
                                  burst=True, adaptive=bool(adaptive)))
            units.append(packet(tile, idx, ac=True, motion=True, adaptive=bool(adaptive)))
    assert len(streams[1][-1]) < len(streams[0][-1])
    with TemporaryDirectory(prefix='av2-cdf-') as td:
        stream = Path(td)/'test.ivf'
        digests = []
        for units in streams:
            write_ivf(stream, units*2)
            run = subprocess.run([decoder, '--threads=1', '--rawvideo', '-o', '-', stream],
                                 capture_output=True, check=True)
            if b'warning' in run.stderr.lower() or len(run.stdout) != 6*VISIBLE:
                raise ValueError(run.stderr.decode(errors='replace'))
            assert run.stdout[:3*VISIBLE] == run.stdout[3*VISIBLE:]
            digests.append(sha256(run.stdout).hexdigest())
        if digests[0] != digests[1]:
            raise ValueError('The two entropy profiles changed reconstructed samples')
    print('AV2_ADAPTIVE_AVM_PASS', [list(map(len, p)) for p in streams], digests[0])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avmdec', type=Path, default=ROOT/'tools/build/bin/avmdec')
    parser.add_argument('--avm', type=Path, default=ROOT/'tools/build/avm')
    args = parser.parse_args()
    test_headers()
    test_rates()
    test_tx_context()
    test_rom()
    assert render_rates(args.avm) == (ROOT/'model/av2_rates.py').read_text()
    compare_decode(args.avmdec)
