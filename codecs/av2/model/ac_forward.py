"""Fixed-point 16x16 forward DCT and nearest-level Q80 AC quantizer.

The RTL consumes camera pixels directly. A constant predictor affects DC
only, which the predictor computes independently from the exact luma sum.
"""

from ac_inverse import KERNEL, SCAN


STEP = 49 << 13


def _frequencies(n):
    if n not in (36, 55):
        raise ValueError('select n=36 or n=55 including DC')
    return 8 if n == 36 else 10


def quantize(value):
    """Symmetric nearest-level rounding, saturating at magnitude 127."""
    value = int(value)
    level = min(127, (abs(value) + STEP//2) // STEP)
    return -level if value < 0 else level


def forward(pixels, n=36):
    """Return an AC tuple in scan order for a flat or nested 16x16 Y block."""
    width = _frequencies(n)
    if len(pixels) == 256:
        pixels = [pixels[i:i+16] for i in range(0, 256, 16)]
    if len(pixels) != 16 or any(len(row) != 16 for row in pixels):
        raise ValueError('expected 16x16 luma')
    rows = [tuple(map(int, row)) for row in pixels]
    # Two full-precision dot products. Horizontal results fit signed 19
    # bits and vertical results fit signed 29 bits, including a white DC.
    h = [[sum(k*x for k, x in zip(KERNEL[u], row)) for row in rows]
         for u in range(width)]
    return tuple(quantize(sum(k*x for k, x in zip(KERNEL[v], h[u])))
                 for v, u in SCAN[1:n])


def blocks(raw, n=36):
    """Vectorized padded Y or I420 bytes -> (68,120,n-1) signed int8 levels."""
    import numpy as np

    width = _frequencies(n)
    y = np.frombuffer(raw, dtype=np.uint8, count=1920*1088)
    tile = y.reshape(68, 16, 120, 16).transpose(0, 2, 1, 3)
    k = np.array(KERNEL[:width], dtype=np.int32)
    transformed = k @ (tile @ k.T)
    v, u = zip(*SCAN[1:n])
    a = transformed[:, :, v, u]
    q = np.minimum(127, (np.abs(a)+STEP//2)//STEP)
    return np.where(a < 0, -q, q).astype(np.int8)
