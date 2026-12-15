"""AV2 Annex A.4 and E bounds for complete AC tiles at fixed external cadence."""
from fractions import Fraction
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'model'))
import ac_symbols
import encoder
import av2_packet

PICTURE = 1920*1088
BITRATE = 160_000_000
DECODE = Fraction(PICTURE, 547_430_400)
STARTUP = Fraction(70_000, 90_000)


def max_symbols():
    # AC high-range magnitudes cannot exceed 127-6. Running averages are
    # bounded by the largest previous AC magnitude, with DC coded last.
    def bits(limit):
        return max(len(list(ac_symbols.high_range(k, avg)))
                   for k in range(limit+1) for avg in range(122))
    ac = bits(127-6)
    dc = bits(666-8)
    uv = max(len(list(encoder.high_range(k))) for k in range(333-5+1))
    assert (ac, dc, uv) == (16, 22, 20)
    # Luma presence, EOB group + five offset bits, transform symbol.
    # Each luma coefficient has at most base, range, sign and escape.
    # Each UV plane has presence, EOB, base, sign and escape.
    y = 1 + 6 + 1 + 35*(3+ac) + 3+dc
    return 510*(30 + 16*(5 + y + 2*(4+uv)))


def check_buffers(bits, rate, period):
    # Model a closed key and subsequent single-reference frames using
    # three decoder buffers. The anchor is released only upon another key.
    pool = [Fraction(0)]*3
    anchor = None
    arrival = Fraction(0)
    free = STARTUP
    for i in range(480):
        available, slot = min((t,j) for j,t in enumerate(pool) if j != anchor)
        removal = max(free, available)
        arrival = max(arrival, removal-1) + Fraction(bits, BITRATE)
        assert arrival <= removal
        free = removal+DECODE
        pool[slot] = STARTUP + 3*DECODE + i/rate
        assert free <= pool[slot]
        if i % period == 0:
            anchor = slot


def test_ac_level():
    # Profile 0, level 5.1 High. Allow one additional held output byte.
    assert av2_packet._sequence(ac=True)[2:4] == bytes.fromhex('807d')
    source = (ROOT/'rtl/av2_stream.sv').read_text()
    limit = re.search(r"too_large\s*=\s*AC\s*&&\s*bytes\s*>=\s*19'd(\d+)", source)
    assert limit
    tile_bytes = int(limit.group(1))+1
    assert tile_bytes <= (1 << 19)-1
    native = max(len(encoder.packet(bytes(tile_bytes), i, ac=True)) for i in (0, 1, 119))
    symbols = max_symbols()
    assert 1920 <= 4975 and PICTURE <= 8_912_896
    assert 1920 <= 4096 and PICTURE <= 4096*2304
    assert native <= (PICTURE*15 >> 3)//4
    assert symbols <= PICTURE*15*(Fraction(8,36)+Fraction(1,48))
    for rate in (Fraction(30), Fraction(30004,1000)):
        assert PICTURE*rate <= 534_773_760 and DECODE <= 1/rate
        assert DECODE >= Fraction(547_430_400, 900*534_773_760)
        assert native*8*rate <= BITRATE
        assert Fraction(native*8*4, BITRATE) <= STARTUP
        # Within n removals at least n-3 previous pictures must have
        # displayed, spanning >= (n-4)/rate. A 1s arrival interval maps
        # to at most 2s of removals under the 1s smoothing window.
        headers = int(rate*2+4)
        assert headers <= 900 and headers*PICTURE <= 547_430_400
        for period in (1, 2, 30, 120):
            check_buffers(native*8, rate, period)
        print(f'AV2_AC_LEVEL_PASS hz={float(rate):.3f} symbols={symbols} '
              f'native={native} bps={float(native*8*rate):.3f}')


if __name__ == '__main__':
    test_ac_level()
