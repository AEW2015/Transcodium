"""Restricted AV2 DC model, 8-bit, qindex 80, no deltas, matrices or TCQ."""

QINDEX = 80
# AV2 v1.0.0 §7.14.2. Index ((80 - 1) % 24) + 1 is 8, exponent 3.
_QSTEP = 49  # ((49 << 3) >> QUANT_TABLE_BITS), exactly
_MAX_LEVEL = (666, 333)


def level(delta: int, chroma: bool) -> int:
    """Nearest signed coefficient for a rounded pixel mean minus prediction."""
    if not -255 <= delta <= 255:
        raise ValueError("expected an 8-bit sample difference")
    # Forward DC scales are 8 times the transform width. The nearest
    # quantizer has no ties because the denominator is odd.
    magnitude = (abs(delta) * (64 if chroma else 128) + _QSTEP // 2) // _QSTEP
    return -magnitude if delta < 0 else magnitude


def residual(level: int, chroma: bool) -> int:
    """Exact decoded 16x16 Y or 8x8 UV DC residual, before prediction add."""
    if abs(level) > _MAX_LEVEL[chroma]:
        raise ValueError("DC level outside this encoder's operating range")
    dq = _QSTEP * level
    # §§7.14.4, 7.15.2.1 and 7.15.4.1. The DCT kernel DC entry is
    # 64 in both dimensions. Round2 always adds a positive half step,
    # including on negative input. Keep the UV intermediate rounding.
    if chroma:
        row = (dq + 1) >> 1
        return (row + 16) >> 5
    return (dq + 64) >> 7
