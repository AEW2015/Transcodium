"""Restricted AV1 model with four 32x32 color blocks per superblock."""

import argparse
import json
import math
from pathlib import Path
import random

from grid_model import inter_prefix as whole_block_inter_prefix, leb128
from model import bit, cdf, range_bytes

WIDTH = HEIGHT = 64
FRAME_BYTES = 6144
KEY_LEAD = bytes.fromhex("12000a0900000002afff8eb00132")
KEY_HEADER = bytes.fromhex("18b400000200")

# Split the 64x64 root into four square children, then code each child intact.
SPLIT = (0x25DA, 0x0C82, 3, 9)
ROOT_CDF_BOUNDS = (SPLIT, (0x5AE7, 0x12D8, 3, 9),
                   (0x5F64, 0x0FF5, 3, 9), (0x7A31, 0x0622, 3, 9))
INTRA = [(0x8000, 0x37E2, 0, 9), bit(0, 0x0449),
         (0x8000, 0x431C, 0, 12), (0x8000, 0x5759, 0, 13)]
INTER_HEADER = bytes.fromhex("34c020000042340000020000")
DCT_DCT = bit(1, 0x7D14)

SKIP = (0x71C0, 0x42B6, 0x1741)
SIGN = ((0x4180, 0x4D00, 0x3680), (0x4480, 0x4D80, 0x3C80))
BASE_RANGE = ((0x5CB0, 0x463E, 0x3848, 0), (0x4AFF, 0x32A8, 0x255A, 0))


def dq(level, chroma):
    quantized = abs(level) * 99 >> (0 if chroma else 1)
    return -quantized if level < 0 else quantized


def sample(level, chroma, pred):
    row = (dq(level, chroma) * 2896 + 2048) >> 12
    col = (((row + 2) >> 2) * 2896 + 2048) >> 12
    return min(255, max(0, pred + ((col + 8) >> 4)))


def symbols(level, adjacent, chroma, inter=False):
    magnitude = abs(level)
    yield bit(not level, SKIP[sum(v != 0 for v, _ in adjacent)] if chroma else 0x0833)
    if not level:
        return
    if inter and not chroma:
        yield DCT_DCT
    yield (0x8000, 0x5306 if chroma else 0x7520, 0, 8 if chroma else 10)
    yield (0x0962 if chroma else 0x349B, 0, 2, 2)
    for base in range(3, 13, 3):
        value = min(3, magnitude - base)
        yield cdf(BASE_RANGE[chroma], value)
        if value < 3:
            break
    neighbor_sign = sum(((v > 0) - (v < 0))*length for v, length in adjacent)
    context = 1 if neighbor_sign < 0 else 2 if neighbor_sign > 0 else 0
    yield bit(level < 0, SIGN[chroma][context])
    if magnitude > 14:
        tail = f"{magnitude - 14:b}"
        yield from (bit(0) for _ in tail[1:])
        yield from (bit(int(v)) for v in tail)


def block_order(columns, rows):
    for y in range(0, rows, 2):
        for x in range(0, columns, 2):
            for local_y, local_x in ((0, 0), (0, 1), (1, 0), (1, 1)):
                yield x+local_x, y+local_y


def inter_prefix(neighbor_count):
    # Reuse single-reference NEARESTMV contexts. At 32x32, decline
    # inter-intra blending. The frame header disables switchable motion.
    prefix = whole_block_inter_prefix(neighbor_count)[2:9]
    return [*INTRA[:2], *prefix, bit(0, 0x09E3)]


def coding_plan(means, width, height, reference):
    columns, rows = width//32, (height+31)//32
    if (width, height) not in ((64, 64), (128, 64), (1920, 1080)) or len(means) != columns * rows:
        raise ValueError(f"Unverified picture {width}x{height} with {len(means)} blocks")
    inter = reference is not None
    if inter and ((width, height) != (1920, 1080) or len(reference) != len(means)):
        raise ValueError("Split inter mode requires a matching 1080p reference")
    levels, colors = [None]*(columns*rows), [None]*(columns*rows)
    commands = []
    for x, y in block_order(columns, rows):
        i = y*columns + x
        if not x % 2 and not y % 2:
            commands.append(ROOT_CDF_BOUNDS[(y > 0) + 2*(x > 0)])
        left = i-1 if x else None
        above = i-columns if y else None
        neighbors = [j for j in (left, above) if j is not None]
        commands.extend(inter_prefix(len(neighbors)) if inter else INTRA)
        coefficients, reconstructed = [], []
        for p, target in enumerate(means[i]):
            chroma = p != 0
            predictions = [colors[j][p] for j in neighbors]
            pred = ((sum(predictions) + len(predictions)//2) // len(predictions)
                    if predictions else 128)
            if inter:
                pred = reference[i][p]
            diff = target - pred
            magnitude = max(3, (abs(diff)*(128 if chroma else 256) + 49)//99) if diff else 0
            level = -magnitude if diff < 0 else magnitude
            edge = [(levels[j][p], min(32, height-32*y) if j == left else 32)
                    for j in neighbors]
            commands.extend(symbols(level, edge, chroma, inter))
            coefficients.append(level)
            reconstructed.append(sample(level, chroma, pred))
        levels[i] = coefficients
        colors[i] = reconstructed
    lead, frame = KEY_LEAD, KEY_HEADER
    if (width, height) == (128, 64):
        lead = bytes.fromhex("12000a0a000000032fffc758008032")
        frame = bytes.fromhex("189a00000100")
    elif (width, height) == (1920, 1080):
        lead = bytes.fromhex("12000a0b00000042abbfc371d6002032")
        frame = bytes.fromhex("188d00000080")
    if inter:
        lead, frame = b"\x12\x00\x32", INTER_HEADER
    return lead, frame, commands, colors


def encode(means, width=WIDTH, height=HEIGHT, reference=None):
    lead, frame, commands, colors = coding_plan(means, width, height, reference)
    payload = frame + range_bytes(commands)
    return lead + leb128(len(payload)) + payload, colors


def plane_data(colors, width=WIDTH):
    columns = width//32
    return b"".join(
        b"".join(b"".join(bytes([colors[columns*y+x][p]])*w for x in range(columns))*w
                 for y in (0, 1))
        for p, w in enumerate((32, 16, 16))
    )


def means_of(yuv, width=WIDTH):
    pos = 0
    columns = width//32
    means = [[0, 0, 0] for _ in range(2*columns)]
    for p, w in enumerate((32, 16, 16)):
        pitch = columns*w
        for j in range(2*columns):
            y, x = divmod(j, columns)
            y0, x0 = y*w, x*w
            total = sum(sum(yuv[pos + r*pitch + x0:pos + r*pitch + x0+w]) for r in range(y0, y0+w))
            means[j][p] = (total + w*w//2) // (w*w)
        pos += 2*w*pitch
    return means


def nv12(yuv, width=WIDTH):
    raw = bytearray(len(yuv))
    count = width*HEIGHT
    raw[:count] = yuv[:count]
    raw[count::2] = yuv[count:count*5//4]
    raw[count+1::2] = yuv[count*5//4:]
    return raw


def fixtures(path, width=WIDTH):
    rng = random.Random(55418)
    columns = width//32
    def planar(colors):
        if columns == 4 and len(colors) == 4:
            first, second, third, fourth = colors
            colors = [first, second, third, fourth, third, second, first, fourth]
        return plane_data(colors, width)

    fixtures = [
        planar([[60, 60, 55], [180, 180, 223], [40, 30, 32], [212, 200, 210]]),
        planar([[128, 128, 128]]*4),
        planar([[128, 129, 128], [129, 129, 127], [129, 127, 128], [127, 128, 128]]),
        planar([[0, 0, 255], [255, 255, 0], [255, 0, 255], [0, 255, 0]]),
    ]
    fixtures.extend(planar([[rng.randrange(256) for _ in range(3)] for _ in range(2*columns)])
                    for _ in range(60))
    # Deterministic gradients and structured texture exercise accumulation
    # from every raster sample and distinguish output from a four-color LUT.
    texture_start = len(fixtures)
    for i in range(16):
        fixtures.append(bytes(
            min(255, max(0, 8+i + x*(3 if p == 0 else 5) + y//2 + ((x^y)&7)*3))
            for p, h in enumerate((64, 32, 32)) for y in range(h) for x in range(h*width//64)
        ))
    path.mkdir(parents=True, exist_ok=True)
    split_errors = whole_errors = n = 0
    with (path/"input.nv12").open("wb") as inp, (path/"oracle.obu").open("wb") as out, \
            (path/"oracle.yuv").open("wb") as yuv, (path/"units.txt").open("w") as units:
        for i, raw in enumerate(fixtures):
            packet, colors = encode(means_of(raw, width), width)
            recon = plane_data(colors, width)
            inp.write(nv12(raw, width))
            out.write(packet)
            yuv.write(recon)
            print(len(packet), 0, bytes(sum(colors, []))[::-1].hex(), file=units)
            if i >= texture_start:
                source = raw[:width*HEIGHT]
                split_errors += sum((a-b)**2 for a,b in zip(source, recon))
                for x in range(0, width, 64):
                    block = b"".join(source[y*width+x:y*width+x+64] for y in range(HEIGHT))
                    flat = (sum(block)+len(block)//2)//len(block)
                    whole_errors += sum((a-flat)**2 for a in block)
                n += len(source)
    result = dict(frames=len(fixtures), textured_frames=len(fixtures)-texture_start,
                  split_luma_sse=split_errors, whole_mean_luma_sse=whole_errors,
                  split_luma_psnr=10*math.log10(255**2*n/split_errors),
                  whole_mean_luma_psnr=10*math.log10(255**2*n/whole_errors))
    (path/"quality.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"SPATIAL_MODEL_PASS {result}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--wide", action="store_true")
    args = parser.parse_args()
    fixtures(args.directory, 128 if args.wide else 64)
