"""AV2 8-bit luma DCT_DCT inverse for the first 64 scan positions at Q80."""
from collections.abc import Sequence

# AV2 v1.0.0 §§5.20.7.30 and 7.15.2.1. Fold Dct_Kernel16 into its
# first quadrant. These are integer kernel entries, not rounded cosines.
_QUADRANT = (0, 90, 89, 87, 83, 80, 75, 70, 64, 57, 50, 43, 35, 26, 18, 9)


def _kernel(f, x):
    if not f:
        return 64
    angle = ((2*x + 1)*f) % 64
    angle = min(angle, 64-angle)
    return _QUADRANT[angle] if angle < 16 else -_QUADRANT[32-angle]


KERNEL = tuple(tuple(_kernel(f, x) for x in range(16)) for f in range(16))
SCAN = tuple((d-u, u) for d in range(11) for u in range(d+1))[:64]


def predict(top_sum: int | None, left_sum: int | None) -> int:
    """DC_PRED, §7.13.2.10. Missing edges must be None, not zero."""
    if top_sum is None:
        return 128 if left_sum is None else (int(left_sum)+8) >> 4
    if left_sum is None:
        return (int(top_sum)+8) >> 4
    return (int(top_sum) + int(left_sum) + 16) >> 5


def inverse(pred: int, dc: int, ac: Sequence[int]) -> bytes:
    """Return a 16x16 reconstructed key block in raster order, DC omitted from ac."""
    # Equal AC/DC steps, Q80, no matrices, TCQ or secondary transform.
    # §§7.14.4 and 7.15.4.1 specify separate clipping and rounding per pass.
    if len(ac) > 63:
        raise ValueError('Only the first 64 scan positions are supported')
    pred, dc = int(pred), int(dc)
    if not 0 <= pred <= 255 or not -666 <= dc <= 666:
        raise ValueError('Prediction or DC outside the Q80 encoder range')
    if not any(ac):
        return bytes([min(255, max(0, pred + ((49*dc+64) >> 7)))])*256
    rows = {0: [64*49*dc]*16}
    for (v, u), value in zip(SCAN[1:], ac):
        if not value:
            continue
        if not -128 <= value <= 127:
            raise ValueError('Expected signed 8-bit AC')
        row = rows.setdefault(v, [0]*16)
        dq = 49*int(value)
        for x, k in enumerate(KERNEL[u]):
            row[x] += k*dq
    # A single final clip to the sample range also covers residual clipping
    # to [-256,255], because pred is always an unsigned 8-bit integer.
    out = [4096 + (pred << 13)]*256
    for v, row in rows.items():
        mid = [min(32767, max(-32768, (s+32) >> 6)) for s in row]
        for y, k in enumerate(KERNEL[v]):
            start = y*16
            for x, val in enumerate(mid):
                out[start+x] += k*val
    return bytes(0 if s < 0 else 255 if s >= 256 << 13 else s >> 13 for s in out)


def edges(pred: int, dc: int, ac: Sequence[int]) -> tuple[int, int]:
    """Return the bottom-row sum and right-column sum in RTL port order."""
    pixels = inverse(pred, dc, ac)
    return sum(pixels[-16:]), sum(pixels[15::16])
