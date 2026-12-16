"""Fixed 16x16 AV2 subset. Independent block model and tile syntax oracle."""
from pathlib import Path
import sys

import av2_range
from dc import level, residual

sys.path.insert(0, str(Path(__file__).resolve().parents[3] /
                       "boards/scu200/source/camera/imx477/host"))
from av2_packet import packet

# AV2 v1.0.0 §9 initial Q15 probabilities, coefficient quantizer context 0.
# For the H,V,H,V recursion the context is determined by the two edges.
SPLIT = (
    ((20492, 19330), (8099, 26218), (6963, 15921), (1529, 24318)),
    ((20492, 15278), (8099, 21921), (6963, 10137), (1529, 14621)),
    ((21934, 13854), (11984, 18380), (10440, 10750), (3474, 17505)),
    ((21934, 10594), (21934, 10594), (10440, 7000), (10440, 7000)),
)
EOB = ((321, 2376, 5427, 7836, 12726, 18552, 21084),
       (1954, 2587, 3867, 5133, 7560, 10574, 14742),
       (13125, 16136, 21482, 26341, 29681, 31034))
BASE = ((9881, 28329, 30354, 31217), (28950, 31443, 32009, 32257))
U_ZERO = ((5170, 12844, 22336), (5152, 15362, 24814))
V_ZERO = ((1439, 6191, 14610), (7648, 16148, 24565))
DC_SIGN = (15831, 13632, 19041)
Y_ZERO = (18946, 31891)
# Q context 1 for motion inter pictures. DC sign order is zero, negative, positive.
DC_SIGN_Q1 = (16540, 14804, 18312)
Y_ZERO_Q1 = (31362, 32415)
EOB_Q1 = (
    (790, 1184, 2218, 5022, 11432, 20289, 23689),
    (2998, 3363, 4528, 6371, 9250, 13525, 18730),
    (9398, 11810, 17045, 22537, 27448, 30795),
)
BASE_Q1 = (
    (27239, 31085, 31883, 32247),
    (29843, 32183, 32562, 32675),
)
U_ZERO_Q1 = (
    (5031, 16054, 27047),
    (2774, 14855, 24976),
)
V_ZERO_Q1 = (
    (1341, 7768, 16044),
    (8426, 16919, 25248),
)
FRAME = 1920 * 1088 * 3 // 2


def positions():
    for sy in range(0, 68, 4):
        for sx in range(0, 120, 4):
            for i in range(16):
                yield sx + (i & 1) + ((i >> 1) & 2), sy + ((i >> 1) & 1) + ((i >> 2) & 2), i


def high_range(value):
    # §8, first nonzero level, Rice m=1 with cMax=5 and order-2 escape.
    if value < 10:
        bits = '0' * (value // 2) + '1' + str(value & 1)
    else:
        code = f'{value - 10 + 4:b}'
        bits = '0' * (5 + len(code) - 3) + code
    for bit in bits:
        yield int(bit), None


def inter_mode(x, y, skip, ctx):
    """The same zero-vector mode applies to a skipped 64x64 or a 16x16."""
    yield 1, (1522,)
    yield skip, ((25865, 14316, 4598)[ctx],)
    m = (x > 0) + (y > 0)
    yield 0, ((10043, 11100), (21561, 21758), (25411, 25714))[m]
    yield 0, ((15721, 21115, 19567)[m],)


def symbols(levels, key, qctx=0, *, burst=False, adaptive=False):
    """Generate the tile's symbols with the CDF in effect at each read."""
    tokens = _fixed_symbols(levels, key, qctx, burst=burst)
    if adaptive:
        if qctx != int(not key):
            raise ValueError("adaptive CDFs require Q80 keys and Q128 inters")
        from av2_adaptive import adapt
        yield from adapt(tokens, qctx)
    else:
        yield from tokens


def _fixed_symbols(levels, key, qctx, *, burst):
    """Partition, prediction and residual syntax with frozen coefficient CDFs."""
    if qctx not in (0, 1) or (key and qctx):
        raise ValueError("expected context 0 or inter-only context 1")
    y_zero = (Y_ZERO_Q1 if qctx else Y_ZERO)[not key]
    u_zero = (U_ZERO_Q1 if qctx else U_ZERO)[not key]
    v_zero = V_ZERO_Q1 if qctx else V_ZERO
    dc_sign = DC_SIGN_Q1 if qctx else DC_SIGN
    eob, base = (EOB_Q1, BASE_Q1) if qctx else (EOB, BASE)
    br = (11992, 17977, 23847) if qctx else (7943, 14193, 20775)
    zero = (0, 0, 0)
    merged = [False] * 510
    left = [zero] * 4
    above = [zero] * 120
    for x, y, i in positions():
        sb = (y//4)*30 + x//4
        if burst and not key and i == 0:
            merged[sb] = not any(any(levels[(y+j)*120+x+k]) for j in range(4) for k in range(4))
        if merged[sb] and i:
            continue
        # A 64x64 neighbor does not set the smaller-partition context flag.
        edges = int(x > 0 and (x%4 != 0 or not merged[sb-1]))
        edges += 2*int(y > 0 and (y%4 != 0 or not merged[sb-30]))
        if merged[sb]:
            # §5.20.5 probes bottom-left and top-right first, then the
            # available edge at top-left when only one neighbor exists.
            ctx = int(y > 0 and not any(above[x+3])) + int(x > 0 and not any(left[3]))
            if not x and y:
                ctx += int(not any(above[x]))
            if not y and x:
                ctx += int(not any(left[0]))
            above[x:x+4] = [zero]*4
            left = [zero]*4
            yield 0, (SPLIT[0][edges][0],)
            yield from inter_mode(x, y, 1, ctx)
            continue
        a = above[x] if y else zero
        b = left[y % 4] if x else zero
        block = levels[y * 120 + x]
        above[x] = left[y % 4] = block
        for depth, table in enumerate(SPLIT):
            if i % (16 >> depth) == 0:
                split, vertical = table[edges]
                yield 1, (split,)
                yield depth % 2, (vertical,)
        yield 0, (24961,)
        if key:
            yield 0, (28863, 31022, 31724)
            yield 0, (15175, 20075, 21728, 24098, 26405, 27655, 28860)
            yield 0, (9363, 20957, 22865, 24753, 26411, 27983, 30428)
        else:
            # At an edge AV2 takes both probes on the same adjacent block.
            ctx = int(not any(a)) + int(not any(b)) if x and y else (
                2 * int(not any(a if y else b)) if x or y else 0)
            skip = int(not any(block))
            yield from inter_mode(x, y, skip, ctx)
            if skip:
                continue
        # AC profile appends the Y scan after the existing three DC slots.
        if len(block) > 3:
            import ac_symbols
            coeffs = (block[0],) + block[3:]
            present = any(coeffs)
            yield int(not present), (y_zero,)
            if present:
                vote = sum((v > 0) - (v < 0) for v in (a[0], b[0]))
                yield from ac_symbols.symbols(coeffs, key, dc_sign[1 if vote < 0 else 2 if vote > 0 else 0], qctx)
        for p, signed in enumerate(block[:3]):
            if not p and len(block) > 3:
                continue
            ctx = (a[p] != 0) + (b[p] != 0)
            prob = (y_zero, u_zero[ctx], v_zero[block[1] != 0][ctx])[p]
            yield int(signed == 0), (prob,)
            if not signed:
                continue
            n = abs(signed)
            yield 0, eob[2 if p else int(not key)]
            if not p and not key:
                yield 1, (16384,)
            yield min(n, 5) - 1, base[p != 0]
            if not p and n >= 5:
                yield min(n - 5, 3), br
            vote = sum((v > 0) - (v < 0) for v in (a[p], b[p]))
            yield int(signed < 0), None if p else (dc_sign[1 if vote < 0 else 2 if vote > 0 else 0],)
            threshold = 5 if p else 8
            if n >= threshold:
                yield from high_range(n - threshold)


def means(raw):
    if len(raw) != FRAME:
        raise ValueError("expected padded 1920x1088 I420")
    off = 0
    planes = []
    for side in (16, 8, 8):
        w = 120 * side
        area = side * side
        plane = []
        for y in range(68):
            for x in range(120):
                pos = off + (y * w + x) * side
                s = sum(sum(raw[j:j+side]) for j in range(pos, pos + w*side, w))
                plane.append((s + area // 2) // area)
        planes.append(plane)
        off += w * 68 * side
    return list(zip(*planes))


def expand(recon, crop=True):
    out = bytearray()
    for p, side in enumerate((16, 8, 8)):
        for y in range(68):
            row = b''.join(bytes([v[p]]) * side for v in recon[y*120:(y+1)*120])
            out.extend(row * (side // 2 if crop and y == 67 else side))
    return bytes(out)


class Encoder:
    def __init__(self, deadzone=2):
        self.index = 0
        self.deadzone = deadzone
        self.anchor = None

    def encode(self, raw):
        index = self.index
        source = means(raw)
        recon, levels = [None] * 8160, [None] * 8160
        changes = 0
        for x, y, _ in positions():
            j = y * 120 + x
            if index:
                pred = self.anchor[j]
            elif x and y:
                pred = tuple((a+b+1)//2 for a, b in zip(recon[j-120], recon[j-1]))
            else:
                pred = recon[j-1] if x else recon[j-120] if y else (128,)*3
            diffs = [s-p for s, p in zip(source[j], pred)]
            changes += abs(diffs[0]) >= 6
            levels[j] = tuple(0 if index and abs(d) <= self.deadzone else level(d, p != 0)
                              for p,d in enumerate(diffs))
            recon[j] = tuple(v + residual(l, p != 0)
                             for p,(v,l) in enumerate(zip(pred,levels[j])))
        tile = av2_range.encode(symbols(levels, index == 0))
        self.index += 1
        if not index:
            self.anchor = recon
            self.stable = True
            self.cost = len(tile)
        else:
            self.stable &= changes <= 408 and 20 * len(tile) <= 11 * self.cost
            if len(tile) >= 32768 or self.index >= (120 if self.stable else 30):
                self.index = 0
        return index, tile, packet(tile, index), expand(recon)
