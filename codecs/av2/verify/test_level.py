"""Check AV2 v1.0.0 level bounds for every valid tile, independent of clips."""
from fractions import Fraction
from functools import cache
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"model"))
import encoder
import av2_packet
from av2_range import _INCREMENTS

UNIT = 256  # upper cost rounded up to 1/256 bit


@cache
def cost(s, cdf):
    # §8.2.6. Within a fixed R >> 8 bin all internal edges are constant.
    # The first symbol's minimum probability is at the low end of the bin,
    # every other symbol's minimum is at the high end.
    n = len(cdf) + 1
    def ratio(r):
        def edge(j):
            pp = ((32768 - cdf[j]) >> 7) * 16 + _INCREMENTS[n][j]
            return (((r >> 8) * pp) >> 7) * 8
        top = r if s == 0 else edge(s-1)
        bottom = 0 if s == n-1 else edge(s)
        return Fraction(top-bottom, r)
    p = min(ratio(256*b + (255 if s else 0)) for b in range(128, 256))
    # ceil(-UNIT * log2(p)), evaluated exactly
    return ((p.denominator**UNIT - 1) // p.numerator**UNIT).bit_length()


def binary(s, *choices):
    return max(cost(s, (c,)) for c in choices)


def plane(p, key):
    z = [(18946 if key else 31891,), encoder.U_ZERO[not key],
         encoder.V_ZERO[0] + encoder.V_ZERO[1]][p]
    prefix = binary(0, *z) + cost(0, encoder.EOB[2 if p else int(not key)])
    if not p and not key:
        prefix += binary(1, 16384)
    prefix += UNIT if p else max(binary(s, 13632, 19041, 15831) for s in (0,1))
    def magnitude(n):
        bits = cost(min(n-1,4), encoder.BASE[p != 0])
        if not p and n >= 5:
            bits += cost(min(n-5,3), (7943,14193,20775))
        extra = n - (5 if p else 8)
        return bits + (len(list(encoder.high_range(extra))) * UNIT if extra >= 0 else 0)
    return max(binary(1,*z), prefix + max(magnitude(n) for n in range(1,334 if p else 667)))


def bound(key):
    # Basic horizontal/vertical tree, 16 leaves in each SB64.
    sb = sum((1<<d)*max(binary(1,a)+binary(d%2,b) for a,b in table)
             for d,table in enumerate(encoder.SPLIT))
    leaf = binary(0,24961)
    if key:
        leaf += (cost(0,(28863,31022,31724)) +
                 cost(0,(15175,20075,21728,24098,26405,27655,28860)) +
                 cost(0,(9363,20957,22865,24753,26411,27983,30428)))
    else:
        leaf += binary(1,1522) + max(binary(s,25865,14316,4598) for s in (0,1))
        leaf += max(cost(0,c) for c in [(10043,11100),(21561,21758),(25411,25714)])
        leaf += binary(0,15721,21115,19567)
    leaf += sum(plane(p,key) for p in range(3))
    # Rfinal/Rinitial < 2, then a termination bit and byte alignment.
    bits = (510*(sb + 16*leaf) + UNIT-1)//UNIT + 2
    tile = (bits+7)//8
    return tile, len(encoder.packet(bytes(tile), int(not key)))


def availability(bits, period, freq):
    # Annex E resource availability. Single immediate output DFG per TU.
    # For 1 DPB slot + 2 extra buffers the default initial display delay
    # is 3 frames. A frame taken at a key also changes the anchor slot.
    tick = 1 / freq
    dec = Fraction(1920 * 1088, 77856768)
    startup = Fraction(70000, 90000)
    arrival = Fraction(0)
    anchor = None
    pool = [Fraction(0)] * 3
    free_at = startup
    first = startup + 3*dec
    margin = first
    for i in range(480):
        available, k = min((when,j) for j,when in enumerate(pool) if j != anchor)
        removal = max(free_at,available)
        arrival = max(arrival,removal-1) + Fraction(bits,30000000)
        assert arrival <= removal, (i, 'underflow')
        margin = min(margin, removal-arrival)
        free_at = removal + dec
        pool[k] = first + i*tick
        assert free_at <= pool[k], (i, 'display late')
        if i % period == 0:
            anchor = k
    return margin


def test_level():
    # First two bytes after length and OBU tag contain id 0, profile 0,
    # single_picture_header_flag 0, level 4, high tier, color and depth prefix.
    assert av2_packet._sequence()[2:4] == bytes.fromhex('804d')
    key, inter = bound(True), bound(False)
    assert key == (109266,109299) and inter == (109286,109298)
    worst = max(key[1],inter[1])
    picture = 1920 * 1088
    assert 1065024 < picture <= 2359296 and 1920 <= 2560
    # Table A.2 factor 15. With no global intrabc, FrameParsingTime
    # is at least picture/MaxDecodeRate, so the minimum legal allowance
    # is obtained with that interval even if the DPB never stalls.
    assert worst <= (picture*15 >> 3) // 4
    symbols = 510*(30 + 16*(5 + 28 + 24 + 24))
    assert symbols <= picture*15*(Fraction(8,9*4) + Fraction(1,48))
    for hz in (Fraction(30), Fraction(30004,1000)):
        assert picture * hz <= 70778880 and 8*worst*hz <= 30000000
        assert 1/hz >= Fraction(77856768,900*70778880)
        # The 1s arrival window bounds smoothing storage to 30 Mb.
        # Within any group of n >= 4 consecutive removals only two
        # earlier pictures can still be queued at the last removal.
        # At least n-3 have been presented, spanning >= (n-4)/hz.
        # Bounds hold for all n if the slope and first four pass.
        assert Fraction(8*worst*4,30000000) <= Fraction(70000,90000)
        margin = min(availability(8*worst, period, hz) for period in (1,2,30,120))
        print(f'AV2_LEVEL_BOUND fps={float(hz):.3f} key={key} inter={inter} '
              f'symbols={symbols} bits_per_sec={float(8*worst*hz):.2f} '
              f'model_arrival_margin_ms={float(margin*1000):.3f}')


if __name__ == '__main__':
    test_level()
