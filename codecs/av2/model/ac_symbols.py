"""AV2 v1.0.0 nonzero luma transform block, Q80 or Q128, frozen CDFs.

One 16x16 DCT_DCT per leaf. No TCQ, FSC, IST, or parity hiding.
Coefficients are signed levels in scan order including DC at zero.
The caller supplies txb_skip and the DC sign context from adjacent DC levels.
"""

# get_scan(txSz, TX_CLASS_2D), first 64 positions only.
SCAN = tuple(16*(d-u) + u for d in range(11) for u in range(d+1))[:64]

# §9 default coefficient CDFs, q context 0 / txSzCtx 2 / tcq state 0.
# Only the reachable 2D entries are needed.
EOB = ((321, 2376, 5427, 7836, 12726, 18552, 21084),
       (1954, 2587, 3867, 5133, 7560, 10574, 14742))
EOB_EXTRA = 16391
LAST_LF = (
    (9881, 28329, 30354, 31217),
    (30815, 32135, 32360, 32446),
)
LAST = (
    (10923, 21845),
    (32658, 32751),
    (32701, 32753),
)
BASE_LF = (
    (18644, 30427, 32255, 32544, 32664),
    (4549, 25234, 29518, 31595, 31998),
    (12259, 24561, 28578, 30638, 31755),
    (5548, 13583, 19991, 25062, 27790),
    (2511, 8771, 13709, 18515, 21631),
    (1456, 6940, 12018, 15507, 18576),
    (1456, 5488, 8386, 12251, 14583),
    (2172, 4278, 6935, 10386, 13380),
    (854, 2756, 4422, 6402, 8143),
    (27597, 32474, 32665, 32730, 32734),
    (16858, 28844, 31500, 32377, 32690),
    (17412, 28372, 31092, 32127, 32538),
    (6754, 18144, 24912, 28603, 30596),
    (4015, 12511, 19603, 24562, 27900),
    (3458, 10380, 16144, 21113, 24683),
    (1682, 5432, 8769, 12173, 14844),
    (28336, 32620, 32715, 32736, 32740),
    (23033, 31648, 32521, 32700, 32732),
    (17992, 29745, 32048, 32579, 32724),
    (9671, 22972, 28881, 31303, 32233),
    (3245, 10146, 15682, 20055, 23306),
)
BASE = (
    (28697, 32692, 32748),
    (24783, 32374, 32712),
    (19000, 30799, 32442),
    (10656, 24633, 30053),
    (4024, 11749, 17822),
    (29761, 32708, 32748),
    (24756, 32428, 32722),
    (18650, 30593, 32394),
    (10280, 24576, 29914),
    (3976, 12847, 19261),
    (30346, 32725, 32748),
    (24866, 32414, 32726),
    (18664, 30690, 32404),
    (10302, 24628, 30393),
    (5108, 14969, 22262),
)
BR_LF = (
    (7943, 14193, 20775),
    (14297, 22400, 26238),
    (10557, 18683, 22550),
    (8289, 16068, 18454),
    (5258, 10730, 13709),
    (3933, 8166, 10680),
    (2465, 5325, 6625),
    (10865, 16430, 19691),
    (14571, 22733, 26106),
    (14072, 23021, 25971),
    (11558, 20253, 23235),
    (8603, 16200, 19466),
    (6641, 13086, 16612),
    (4240, 9043, 11946),
)
BR = (
    (22305, 28743, 30345),
    (22663, 29948, 31320),
    (19776, 28658, 30435),
    (15436, 25313, 28181),
    (11214, 20671, 24854),
    (8548, 16982, 21766),
    (5729, 11993, 17176),
)


# AV2 §9 defaults for 91 <= base_q_idx <= 140 (motion inter pictures).
EOB_EXTRA_Q1 = 18326
EOB_Q1 = (
    (790, 1184, 2218, 5022, 11432, 20289, 23689),
    (2998, 3363, 4528, 6371, 9250, 13525, 18730),
)
LAST_LF_Q1 = (
    (27239, 31085, 31883, 32247),
    (31836, 32524, 32640, 32686),
)
LAST_Q1 = (
    (10923, 21845),
    (32624, 32752),
    (32688, 32756),
)
BASE_LF_Q1 = (
    (22472, 31406, 32415, 32617, 32686),
    (4579, 20789, 27200, 30357, 31565),
    (10553, 22962, 27982, 30214, 31394),
    (5244, 13272, 19764, 24354, 27332),
    (3263, 9944, 15196, 19855, 22889),
    (1953, 7145, 11524, 15201, 18227),
    (1722, 5876, 9313, 13099, 15693),
    (1665, 4813, 7575, 10457, 12877),
    (1050, 3459, 5369, 7424, 9155),
    (25676, 31984, 32605, 32712, 32732),
    (13894, 27451, 31145, 32228, 32639),
    (14722, 26873, 30554, 31901, 32382),
    (6399, 16967, 23871, 27811, 30028),
    (4205, 12741, 19447, 23962, 26806),
    (3566, 10323, 16256, 20824, 24096),
    (1775, 5940, 9908, 13605, 16182),
    (26506, 32458, 32715, 32736, 32740),
    (20516, 31118, 32508, 32699, 32732),
    (15612, 28327, 31610, 32454, 32687),
    (8459, 21222, 27807, 30732, 31943),
    (4168, 12043, 18257, 22879, 26034),
)
BASE_Q1 = (
    (27264, 32622, 32748),
    (22849, 32019, 32682),
    (17618, 30067, 32261),
    (10036, 24382, 29998),
    (5051, 14703, 21347),
    (29595, 32710, 32748),
    (24721, 32388, 32722),
    (18729, 30720, 32485),
    (10807, 25638, 30749),
    (5546, 16487, 23567),
    (30695, 32738, 32748),
    (26547, 32580, 32747),
    (20996, 31697, 32662),
    (13209, 28091, 31805),
    (7389, 20059, 27005),
)
BR_LF_Q1 = (
    (11992, 17977, 23847),
    (14229, 22329, 26075),
    (11443, 20390, 22820),
    (8397, 16223, 19264),
    (5827, 11883, 14653),
    (4416, 9159, 11664),
    (2812, 6024, 7386),
    (16755, 23759, 26700),
    (17293, 25940, 28518),
    (15547, 25297, 27304),
    (12584, 22225, 24378),
    (9185, 17517, 19977),
    (7015, 13961, 16744),
    (4509, 9609, 11858),
)
BR_Q1 = (
    (24190, 30560, 31576),
    (24366, 30921, 31758),
    (21555, 29858, 31096),
    (16661, 26574, 28953),
    (11988, 21738, 25479),
    (8920, 17446, 22214),
    (5802, 12294, 17499),
)


def high_range(value, average):
    """Truncated Rice, followed by order m+1 Exp-Golomb on overflow."""
    m = max(1, average.bit_length() - 1)
    cap = min(m + 4, 6)
    if value >= cap << m:
        code = bin(value - (cap << m) + (2 << m))[2:]
        bits = "0" * (cap + len(code) - m - 2) + code
    else:
        bits = "0" * (value >> m) + "1" + format(value % (1 << m), f"0{m}b")
    for bit in bits:
        yield int(bit), None


def symbols(coeffs, key, sign_cdf, qctx=0):
    """Emit (symbol, cumulative Q15 thresholds), with None for bypass bits."""
    if qctx not in (0, 1) or (key and qctx):
        raise ValueError("expected context 0 or inter-only context 1")
    if not 1 <= len(coeffs) <= 64:
        raise ValueError("expected 1..64 scan positions")
    last = next((i for i in reversed(range(len(coeffs))) if coeffs[i]), None)
    if last is None:
        raise ValueError("all-zero blocks have no coefficient symbols")
    # EOB is last+1. The most significant offset bit has a context.
    group = last.bit_length()
    yield group, (EOB_Q1 if qctx else EOB)[not key]
    extra = (EOB_EXTRA_Q1 if qctx else EOB_EXTRA,)
    for shift in reversed(range(group - 1)):
        yield (last >> shift) & 1, extra if shift == group-2 else None
    if not key:
        yield 1, (16384,)  # DCT_DCT, reduced_tx_set 2

    # Magnitudes in reverse scan order. Each neighbor occurs later in scan.
    last_lf, last_hf = (LAST_LF_Q1, LAST_Q1) if qctx else (LAST_LF, LAST)
    base_lf, base_hf = (BASE_LF_Q1, BASE_Q1) if qctx else (BASE_LF, BASE)
    br_lf, br_hf = (BR_LF_Q1, BR_Q1) if qctx else (BR_LF, BR)
    grid = {SCAN[i]: min(5, abs(coeffs[i])) for i in range(last+1)}
    for i in range(last, -1, -1):
        pos = SCAN[i]
        d = pos // 16 + pos % 16
        lf = d < 4
        level = abs(coeffs[i])
        limit = 5 if lf else 3
        neighbors = [grid.get(pos+step, 0) for step in (1, 16, 17, 2, 32)]
        if i == last:
            ctx = 0 if not i else 1 if i <= 32 else 2
            yield min(level, limit)-1, (last_lf if lf else last_hf)[ctx]
        else:
            ctx = (sum(min(limit, v) for v in neighbors) + 1) >> 1
            if lf:
                ctx = min(ctx, 8) if d == 0 else (
                    9+min(ctx, 6) if d == 1 else 16+min(ctx, 4))
            else:
                ctx = min(ctx, 4) + (0 if d < 6 else 5 if d < 8 else 10)
            yield min(level, limit), (base_lf if lf else base_hf)[ctx]
        if level >= limit:
            br_ctx = min(6, (sum(neighbors[:3])+1) >> 1)
            if lf and i:
                br_ctx += 7
            yield min(level-limit, 3), (br_lf if lf else br_hf)[br_ctx]

    average = 0
    for i in range(last, -1, -1):
        value = coeffs[i]
        if not value:
            continue
        yield int(value < 0), None if i else (sign_cdf,)
        hr = abs(value) - (8 if i < 10 else 6)
        if hr >= 0:
            yield from high_range(hr, average)
            average = (average + hr) >> 1
