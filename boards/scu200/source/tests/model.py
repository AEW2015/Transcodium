"""Independent byte and reconstruction model for the two-DC-tile sequence."""

import argparse
from pathlib import Path
import random

WIDTH = 128
HEIGHT = 64
PIXELS = WIDTH * HEIGHT
NV12_BYTES = PIXELS * 3 // 2
SEQUENCE = bytes.fromhex("0a0a000000032fffc7580080")
KEY_HEADER = bytes.fromhex("18c34000002000")
INTER_HEADER = bytes.fromhex("34c0400000470d000000800000")
INTER_REFRESH_HEADER = bytes.fromhex("34c0200000470d000000800000")

# CDFs are AV1 inverse Q15 bounds. Adaptation is disabled in the sequence.
KEY_PREFIX = [(32768, 0x3157, 0, 9), (32768, 0x449, 0, 1),
              (32768, 0x431C, 0, 12), (32768, 0x2799, 0, 12)]
INTER_COMMANDS = [(32768, 0x3157, 0, 9), (0x449, 0, 1, 1),
                  (0x7CDA, 0, 1, 1), (32768, 0x3DB3, 0, 1),
                  (32768, 0x3341, 0, 1), (32768, 0x1F3B, 0, 1),
                  (0x221D, 0, 1, 1), (0x7781, 0, 1, 1),
                  (32768, 0x225A, 0, 1)]


def cdf(values, symbol):
    return ((32768, *values)[symbol], values[symbol], symbol, len(values) - 1)


def bit(value, cutoff=16384):
    return cdf((cutoff, 0), value)


def dc_symbols(level, chroma, *, sign_cutoff=None, skip_cutoff=None):
    magnitude = abs(level)
    if skip_cutoff is None:
        skip_cutoff = 0x6BFC if chroma else 0x1063
    yield bit(level == 0, skip_cutoff)
    if level == 0:
        return
    yield (32768, 0x5A97 if chroma else 0x7520, 0, 10)
    yield (0xE4F if chroma else 0x72CA, 0, 2, 2)
    for start in range(0, 12, 3):
        symbol = min(magnitude - 3 - start, 3)
        yield cdf((0x4FCD, 0x3C4F, 0x3154, 0) if chroma else (0x5CB0, 0x463E, 0x3848, 0), symbol)
        if symbol < 3:
            break
    if sign_cutoff is None:
        sign_cutoff = 0x4480 if chroma else 0x4180
    yield bit(level < 0, sign_cutoff)
    if magnitude >= 15:
        tail = bin(magnitude - 14)[2:]
        yield from (bit(0) for _ in tail[1:])
        yield from (bit(int(b)) for b in tail)


def range_bytes(commands):
    # Unlimited carry arithmetic, independently of the RTL byte writer.
    low, width, shifts = 0, 32768, 0
    for fl, fh, value, max_value in commands:
        upper = width if fl == 32768 else ((width >> 8) * (fl >> 6) >> 1) + 4 * (max_value - value + 1)
        lower = ((width >> 8) * (fh >> 6) >> 1) + 4 * (max_value - value)
        low += width - upper
        width = upper - lower
        shift = 16 - width.bit_length()
        low <<= shift
        width <<= shift
        shifts += shift
    size = (shifts + 8) // 8
    endpoint = ((low + 16383) & ~16383) | 16384
    return (endpoint >> (shifts + 15 - 8 * size)).to_bytes(size, "big")


def tile(levels, inter=False):
    if inter and not any(levels):
        return range_bytes(INTER_COMMANDS)
    prefix = KEY_PREFIX
    if inter:
        prefix = [INTER_COMMANDS[0], bit(0, 0x449), *INTER_COMMANDS[2:]]
    return range_bytes([*prefix, *(symbol for p, level in enumerate(levels)
                                   for symbol in dc_symbols(level, p != 0))])


def packet(tile_pair, inter, refresh=False):
    left, right = tile_pair
    header = KEY_HEADER
    if inter:
        header = INTER_REFRESH_HEADER if refresh else INTER_HEADER
    payload = header + bytes([len(left) - 1]) + left + right
    assert len(payload) < 128
    return b"\x12\x00" + (b"" if inter else SEQUENCE) + b"\x32" + bytes([len(payload)]) + payload


def quant(mean, chroma, predictor=128):
    diff = mean - predictor
    if not diff:
        return 0
    # Smallest emitted nonzero coefficient is 3. For a one-sample
    # chroma difference ceil-to-3 is still the nearest reconstruction.
    mag = max(3, (abs(diff) * (256 if chroma else 512) + 49) // 99)
    return -mag if diff < 0 else mag


def reconstruct(level, chroma, predictor=128):
    dcv = (abs(level) * 99) >> (1 if chroma else 2)
    if level < 0:
        dcv = -dcv
    row = ((dcv * 2896 + 2048) >> 12)
    col_input = (row + 2) >> 2
    col = (col_input * 2896 + 2048) >> 12
    return max(0, min(255, predictor + ((col + 8) >> 4)))


def tile_means(frame):
    luma, chroma = frame[:PIXELS], frame[PIXELS:]
    return [tuple((sum(plane) + len(plane)//2) // len(plane) for plane in (
        bytes(v for i, v in enumerate(luma) if i % WIDTH // 64 == t),
        bytes(v for i, v in enumerate(chroma) if i % WIDTH // 64 == t and i % 2 == 0),
        bytes(v for i, v in enumerate(chroma) if i % WIDTH // 64 == t and i % 2 == 1),
    )) for t in (0, 1)]


def planar(colors):
    return b"".join((bytes([colors[0][p]]) * width + bytes([colors[1][p]]) * width) * height
                    for p, (width, height) in enumerate(((64, 64), (32, 32), (32, 32))))


def encode(frame, previous, inter_residuals=False):
    means = tile_means(frame)
    if inter_residuals:
        inter = previous is not None and all(abs(a - b) <= 32
                 for current, prior in zip(means, previous)
                 for a, b in zip(current, prior))
        predictors = previous if inter else [(128, 128, 128)] * 2
        levels = [tuple(quant(v, p != 0, predictors[t][p]) for p, v in enumerate(m))
                  for t, m in enumerate(means)]
        colors = [tuple(reconstruct(v, p != 0, predictors[t][p]) for p, v in enumerate(m))
                  for t, m in enumerate(levels)]
        return packet([tile(l, inter) for l in levels], inter, True), colors, inter
    levels = [tuple(quant(v, p != 0) for p, v in enumerate(m)) for m in means]
    colors = [tuple(reconstruct(v, p != 0) for p, v in enumerate(m)) for m in levels]
    inter = colors == previous
    return packet([range_bytes(INTER_COMMANDS)] * 2 if inter else list(map(tile, levels)), inter), colors, inter


def fixtures(path, inter_residuals):
    rng = random.Random(102317)
    groups = [[(55, 75, 177), (201, 155, 41)],
              [(207, 33, 202), (13, 172, 98)],
              [(128, 128, 128), (127, 129, 129)],
              [(0, 0, 255), (255, 255, 0)],
              [(192, 128, 124), (128, 221, 128)]]
    groups.extend([[(rng.randrange(256), rng.randrange(256), rng.randrange(256)) for _ in range(2)]
                    for _ in range(60)])
    frames = []
    for i, pair in enumerate(groups):
        repeats = 3 if i < 5 else 1
        for n in range(repeats):
            if inter_residuals and i < 3 and n:
                colors = [tuple(max(0, min(255, v + (j+1)*(1 if n == 1 else -1)))
                                for j, v in enumerate(triple)) if t == 0 or n == 2 else triple
                          for t, triple in enumerate(pair)]
            else:
                colors = pair
            # Add balanced perturbations whose sum is zero. Frames have
            # identical DC values but the non-DC samples differ.
            samples = bytearray(planar(colors))
            for p, (start, end, width) in enumerate(((0, PIXELS, WIDTH),
                              (PIXELS, PIXELS+PIXELS//4, WIDTH//2),
                              (PIXELS+PIXELS//4, NV12_BYTES, WIDTH//2))):
                for j in range(start, end, 2):
                    c = colors[((j-start) % width) // (width//2)][p]
                    noise = rng.randrange(min(9, c, 255-c) + 1)
                    samples[j] += noise
                    samples[j+1] -= noise
            uv = bytearray(PIXELS//2)
            uv[0::2] = samples[PIXELS:PIXELS+PIXELS//4]
            uv[1::2] = samples[PIXELS+PIXELS//4:]
            frames.append(bytes(samples[:PIXELS] + uv))
    path.mkdir(parents=True, exist_ok=True)
    previous = None
    with (path/"input.nv12").open("wb") as inp, (path/"oracle.obu").open("wb") as out, \
            (path/"oracle.yuv").open("wb") as yuv, (path/"units.txt").open("w") as units:
        for frame in frames:
            data, colors, inter = encode(frame, previous, inter_residuals)
            inp.write(frame)
            yuv.write(planar(colors))
            out.write(data)
            print(len(data), int(inter), bytes(sum(colors, ()))[::-1].hex(), file=units)
            previous = colors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--inter-residuals", action="store_true")
    args = parser.parse_args()
    fixtures(args.directory, args.inter_residuals)
