"""AV2 v1.0.0 §8.2 entropy payloads. CDF selection is the caller's job.

A token is (symbol, boundaries). Supply the N-1 ascending Q15 boundaries
before the symbol is coded. Use None for a single MSB-first literal bit.
No adaptation is implicit, so this supports both fixed and traced contexts.
"""

# §9.2, https://av2.aomedia.org/v1.0.0/attachments/prob_inc.h
_INCREMENTS = {
    2: (8, 0),
    3: (10, 5, 0),
    4: (12, 8, 4, 0),
    5: (12, 9, 6, 3, 0),
    6: (13, 10, 8, 5, 2, 0),
    7: (13, 11, 9, 6, 4, 2, 0),
    8: (14, 12, 10, 8, 6, 4, 2, 0),
}


def _validate(cdf):
    if cdf is None:
        return 2
    if not 1 <= len(cdf) <= 7:
        raise ValueError("expected 1..7 CDF boundaries")
    prev = 0
    for edge in cdf:
        if not 0 < edge < 32768 or edge < prev:
            raise ValueError(f"bad Q15 CDF {cdf!r}")
        prev = edge
    return len(cdf) + 1


def encode(tokens):
    """Return a single byte-aligned arithmetic partition, including trailing bit.

    The reference keeps an arbitrary-precision interval. It never generates
    pre-carry bytes, so it exercises the RTL streaming carry logic independently.
    """
    base, width, consumed = 0, 32768, 0
    # Batch the high bits of this exact integer. Avoid repeatedly shifting
    # the entire tile on every bypass bit of a detailed picture.
    prefix = count = 0
    for i, (s, cdf) in enumerate(tokens):
        if consumed - count >= 1024:
            cut = consumed - count - 1024 + 15
            prefix = (prefix << 1024) + (base >> cut)
            base &= (1 << cut) - 1
            count += 1024
        n = _validate(cdf)
        if not 0 <= s < n:
            raise ValueError(f"token {i} symbol {s} outside alphabet {n}")
        if cdf is None:
            base = 2 * base + s * width
            consumed += 1
            continue

        def edge(j):
            inverse = 32768 - cdf[j]
            weight = 16 * (inverse // 128) + _INCREMENTS[n][j]
            return 8 * ((width // 256) * weight // 128)

        top = width if s == 0 else edge(s - 1)
        bottom = 0 if s == n - 1 else edge(s)
        base += width - top
        width = top - bottom
        shift = 16 - width.bit_length()
        base <<= shift
        width <<= shift
        consumed += shift
    # Select the least point inside the interval with bit 14 set and
    # all lower bits clear. Exactly one follows the consumed bits.
    base += prefix << (consumed - count + 15)
    bits = ((base + 16383) >> 14) | 1
    pad = -(consumed + 1) % 8
    return (bits << pad).to_bytes((consumed + 1 + pad) // 8, "big")


class Decoder:
    """Incremental §8.2 decoder for tests which select contexts as they go."""

    def __init__(self, payload):
        self._data = payload
        self._pos = 0
        self._width = 32768
        self._value = self._read_inverted(15)

    def _read_inverted(self, count):
        result = 0
        for _ in range(count):
            byte, bit = divmod(self._pos, 8)
            data = self._data[byte] if byte < len(self._data) else 0
            result = 2 * result + (1 ^ ((data >> (7 - bit)) & 1))
            self._pos += 1
        return result

    def read(self, cdf):
        n = _validate(cdf)
        if cdf is None:
            half = self._width >> 1
            symbol = int(self._value < half)
            if not symbol:
                self._value -= half
            self._value = (self._value << 1) | self._read_inverted(1)
            return symbol

        previous = self._width
        for symbol in range(n):
            f = 32768 - cdf[symbol] if symbol + 1 < n else 0
            pp = ((f >> 7) << 4) + _INCREMENTS[n][symbol]
            current = (((self._width >> 8) * pp) >> 7) << 3
            if self._value >= current:
                self._value -= current
                self._width = previous - current
                while self._width < 32768:
                    self._width *= 2
                    self._value = 2 * self._value + self._read_inverted(1)
                return symbol
            previous = current
        raise ValueError("invalid arithmetic interval")

    def finish(self):
        byte, offset = divmod(self._pos - 15, 8)
        marker = 128 >> offset
        if byte >= len(self._data) or self._data[byte] & (2 * marker - 1) != marker:
            raise ValueError("missing or invalid trailing bit")
        if any(self._data[byte + 1:]):
            raise ValueError("nonzero partition padding")


def decode(payload, contexts):
    """Read one symbol per supplied CDF (or None), checking the partition end."""
    reader = Decoder(payload)
    symbols = [reader.read(cdf) for cdf in contexts]
    reader.finish()
    return symbols
