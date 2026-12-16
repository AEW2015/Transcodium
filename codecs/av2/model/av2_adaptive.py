"""Within-tile AV2 v1.0.0 §8.2 probability adaptation for Q80/Q128.

The restricted syntax uses distinct initial CDFs in each quantizer bank,
except for the two inter transform contexts. The generator checks uniqueness.
No tile inherits probabilities from an earlier picture.
"""
from functools import lru_cache


@lru_cache(maxsize=2)
def initial_rows(q1):
    """Return the complete ascending Q15 distributions by hardware row."""
    import ac_symbols as ac
    import encoder as enc

    def bank(module, name):
        return getattr(module, name + ('_Q1' if q1 else ''))

    rows = {}
    for name in ('BASE_LF', 'BASE', 'LAST_LF', 'LAST', 'BR_LF', 'BR', 'EOB'):
        entries = bank(ac, name)
        for cdf in entries[1:] if name == 'LAST' else entries:
            rows[len(rows)] = cdf
    assert len(rows) == 63
    rows[63] = (bank(ac, 'EOB_EXTRA'),)
    for i, sign in enumerate(bank(enc, 'DC_SIGN')):
        rows[64+i] = (sign,)
    if q1:
        rows[67] = rows[68] = (16384,)
    for depth, table in enumerate(enc.SPLIT):
        for edges, (split, direction) in enumerate(table):
            # The last split depends on above only. At this depth the
            # split CDF is shared with the previous level.
            ctx = edges >> 1 if depth == 3 else edges
            index = 69 + 4*(depth//2) + (edges & 2 if depth == 3 else edges)
            if rows.setdefault(index, (split,)) != (split,):
                raise ValueError('Inconsistent partition split context')
            rows[77 + 4*depth + ctx] = (direction,)
    rows[93] = (24961,)
    if q1:
        rows[97] = (1522,)
        rows[98], rows[99], rows[100] = (25865,), (14316,), (4598,)
        rows[101], rows[102], rows[103] = (10043, 11100), (21561, 21758), (25411, 25714)
        rows[104], rows[105], rows[106] = (15721,), (21115,), (19567,)
    else:
        rows[94] = (28863, 31022, 31724)
        rows[95] = (15175, 20075, 21728, 24098, 26405, 27655, 28860)
        rows[96] = (9363, 20957, 22865, 24753, 26411, 27983, 30428)
    rows[107] = (bank(enc, 'Y_ZERO')[q1],)
    for i, zero in enumerate(bank(enc, 'U_ZERO')[q1]):
        rows[108+i] = (zero,)
    for u, group in enumerate(bank(enc, 'V_ZERO')):
        for i, zero in enumerate(group):
            rows[111 + 3*u + i] = (zero,)
    rows[117] = bank(enc, 'EOB')[2]
    rows[118] = bank(enc, 'BASE')[1]
    return rows


def update(cdf, symbol, rate):
    """AV2 §8.2 uses ascending thresholds. Apply one truncating shift per edge."""
    return tuple(v - (v >> rate) if i < symbol else v + ((32768-v) >> rate)
                 for i, v in enumerate(cdf))


def adapt(tokens, q1):
    """Update each distribution only after using it for the current symbol."""
    from av2_rates import RATES

    current = initial_rows(q1).copy()
    index = {cdf: row for row, cdf in current.items()}
    counts = [0]*119
    rates = RATES[q1]
    tail = remaining = 0
    for symbol, default in tokens:
        if remaining:
            # EOB extra bits consist of a context bit, then bypass bits.
            tail = (tail << 1) | symbol
            remaining -= 1
        if default is None:
            yield symbol, None
            continue
        row = index[default]
        if row == 62:
            # Inter luma EOB group. Reassemble EOB-1 in coding order.
            tail = int(symbol != 0)
            remaining = max(0, symbol-1)
        elif row in (67, 68):
            # AVM get_lp2tx_ctx for 16x16. Both rows start at 16384.
            # The high diagonal context is unreachable with 36 coefficients.
            row = 67 + int(tail % 16 + tail // 16 < 2)
        cdf = current[row]
        yield symbol, cdf
        count = counts[row]
        rate = rates[row][(count >= 16) + (count >= 32)]
        current[row] = update(cdf, symbol, rate)
        if count < 32:
            counts[row] += 1
