"""Compare adaptive RTL and the frozen byte counter to independent tile traces."""
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory

from gen_adaptive import ROOT
from av2_adaptive import initial_rows
from av2_range import encode
from av2_rates import RATES


def stimulus(rows, rng, q1):
    # Repeated accesses cross both count thresholds without intervening
    # context changes. Include long runs of bypass bits and carry bytes.
    for i in range(128):
        yield 63, int(i < 64)
    for bit in (1, 0):
        for _ in range(1025):
            yield None, bit
    for i in range(48):
        order = list(rows)
        rng.shuffle(order)
        for row in order:
            n = len(rows[row])+1
            yield row, i if i < n else rng.randrange(n)
            if rng.randrange(4) == 0:
                for _ in range(rng.randrange(1, 8)):
                    yield None, rng.randrange(2)
    if q1:
        yield None, 1
    else:
        yield 61, 7


def edges(cdf, symbol):
    return ((cdf[symbol-1] if symbol else 0) << 15) | (cdf[symbol] if symbol < len(cdf) else 0)


def vectors(work, q1):
    rows = initial_rows(q1)
    inverse = {row: [32768-x for x in cdf] for row, cdf in rows.items()}
    counts = dict.fromkeys(rows, 0)
    rng = random.Random(477+q1)
    frozen, adapted = [], []
    with (work/'tokens.hex').open('w') as out:
        for row, s in stimulus(rows, rng, q1):
            if row is None:
                frozen.append((s, None))
                adapted.append((s, None))
                # A bypass bit may carry any ID, even a recently updated row.
                word = (1 << 76) | (rng.randrange(128) << 69) | (s << 65) | (2 << 60)
            else:
                before = inverse[row]
                cdf = tuple(32768-x for x in before)
                frozen.append((s, rows[row]))
                adapted.append((s, cdf))
                word = (row << 69) | (s << 65) | ((len(cdf)+1) << 60)
                word |= (edges(rows[row], s) << 30) | edges(cdf, s)
                # AVM uses descending probabilities. This does not call
                # the model's ascending-CDF adaptation or row selection.
                rate = RATES[q1][row][min(2, counts[row]//16)]
                for i, value in enumerate(before):
                    target = 32768 if i < s else 0
                    delta = abs(target-value) // (1 << rate)
                    before[i] += delta if target else -delta
                counts[row] += 1
            out.write(f'{word:020x}\n')
    assert min(counts.values()) >= 48
    coded = encode(adapted)
    (work/'bytes.hex').write_text(''.join(f'{b:02x}\n' for b in coded))
    return len(adapted), len(coded), len(encode(frozen))


def test_adaptive_rtl():
    rtl = ROOT/'rtl'
    with TemporaryDirectory(prefix='av2-cdf-rtl-') as tmp:
        work = Path(tmp)
        sim = work/'sim'
        subprocess.run(['iverilog', '-g2012', '-s', 'av2_adaptive_tb', '-o', sim,
                        rtl/'av2_adaptive_tables.sv', rtl/'av2_adaptive.sv',
                        rtl/'av2_range.sv', ROOT/'verify/av2_adaptive_tb.sv'], check=True)
        for bank in (0, 1):
            count, coded, frozen = vectors(work, bank)
            subprocess.run(['vvp', sim, f'+BANK={bank}', f'+COUNT={count}',
                            f'+CODED={coded}', f'+FROZEN={frozen}'], cwd=work, check=True)


if __name__ == '__main__':
    test_adaptive_rtl()
