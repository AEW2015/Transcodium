"""Independent single-tile model for four touching 64x64 AV1 keyframe blocks."""

import argparse
from pathlib import Path
import random

from model import INTER_COMMANDS, KEY_PREFIX, bit, dc_symbols, quant, range_bytes, reconstruct

WIDTH = HEIGHT = 128
KEY_LEAD = bytes.fromhex("12000a0a0000000337ffe3ac004032")
KEY_HEADER = bytes.fromhex("188d00000080")
INTER_HEADER = bytes.fromhex("34c020000046340000020000")
CHROMA_SKIP_CONTEXT = (0x6BFC, 0x36E1, 0x10CC)
Y_SIGN_CONTEXT = (0x4180, 0x4D00, 0x3680)
UV_SIGN_CONTEXT = (0x4480, 0x4D80, 0x3C80)


def scalar_sign(value):
    return (value > 0) - (value < 0)


def leb128(value):
    b = bytearray()
    while value >= 128:
        b.append((value & 127) | 128)
        value >>= 7
    b.append(value)
    return b


def inter_prefix(neighbor_count):
    prefix = [INTER_COMMANDS[0], bit(0, 0x449), INTER_COMMANDS[2]]
    if neighbor_count == 0:
        return prefix + INTER_COMMANDS[3:]
    # All adjacent blocks are single-reference NEARESTMV with zero vectors.
    # Their mode contexts depend on the number of spatial neighbors.
    return prefix + [bit(0, 0xBD0), bit(0, 0x626), bit(0, 0x369),
                     bit(1, 0x6DBC if neighbor_count == 2 else 0x5F3E),
                     bit(1, 0x7781),
                     bit(0, 0x322D if neighbor_count == 2 else 0x1032),
                     bit(0, 0xA50)]


def encode(means, reference=None, width=128, height=128):
    """Encode one tile in raster superblock order."""
    inter = reference is not None and all(abs(a-b) <= 32 for new, old in zip(means, reference)
                                          for a,b in zip(new,old))
    lead = KEY_LEAD
    if (width, height) == (1920, 1080):
        lead = bytes.fromhex("12000a0b00000042abbfc371d6002032")
    elif (width, height) != (128, 128):
        raise ValueError(f"No validated header for {width}x{height}")
    columns = (width+63)//64
    colors, levels, commands = [], [], []
    for j, entries in enumerate(means):
        left = [] if j % columns == 0 else [j - 1]
        above = [] if j < columns else [j - columns]
        neighbors = left + above
        active_rows = min(64, height - (j // columns) * 64)
        commands.extend(inter_prefix(len(neighbors)) if inter else KEY_PREFIX)
        block_colors, block_levels = [], []
        for p, mean in enumerate(entries):
            surrounding = [colors[nb][p] for nb in neighbors]
            pred = ((sum(surrounding) + len(neighbors)//2) // len(neighbors) if neighbors else 128)
            if inter:
                pred = reference[j][p]
            adjacent_levels = [levels[nb][p] for nb in neighbors]
            sign_sum = sum(scalar_sign(levels[nb][p]) * active_rows for nb in left) +                        sum(scalar_sign(levels[nb][p]) * 64 for nb in above)
            index = 1 if sign_sum < 0 else 2 if sign_sum > 0 else 0
            sign = (UV_SIGN_CONTEXT if p else Y_SIGN_CONTEXT)[index]
            skip = CHROMA_SKIP_CONTEXT[sum(v != 0 for v in adjacent_levels)] if p else 0x1063
            level = quant(mean, p != 0, pred)
            commands.extend(dc_symbols(level, p != 0, sign_cutoff=sign, skip_cutoff=skip))
            block_levels.append(level)
            block_colors.append(reconstruct(level, p != 0, pred))
        levels.append(block_levels)
        colors.append(block_colors)
    payload = (INTER_HEADER if inter else KEY_HEADER) + range_bytes(commands)
    return (b"\x12\x00\x32" if inter else lead) + leb128(len(payload)) + payload, colors, inter


def flatten(colors):
    return b"".join(
        b"".join((bytes([colors[2*y][p]]) * w + bytes([colors[2*y+1][p]]) * w) * w
                 for y in (0, 1))
        for p, w in enumerate((64, 32, 32))
    )


def main(path, inter):
    rng = random.Random(60013)
    tests = [
        [[55, 75, 177], [201, 155, 41], [55, 75, 177], [201, 155, 41]],
        [[128, 128, 128]] * 4,
        [[128, 127, 129], [128, 126, 130], [129, 128, 128], [127, 128, 128]],
        [[0, 0, 0], [255, 255, 255], [255, 0, 255], [0, 255, 0]],
    ]
    tests.extend([[[rng.randrange(256) for p in range(3)] for b in range(4)] for i in range(64)])
    if inter:
        groups = []
        for k, means in enumerate(tests):
            groups.append(means)
            if k < 4:
                groups.append([[max(0, min(255, v + j + 1)) for j, v in enumerate(triple)]
                               for triple in means])
                groups.append([[max(0, min(255, v - j - 1)) for j, v in enumerate(triple)]
                               for triple in means])
        tests = groups
    path.mkdir(parents=True, exist_ok=True)
    with (path/"input.nv12").open("wb") as source, (path/"oracle.obu").open("wb") as output, \
            (path/"oracle.yuv").open("wb") as expected, (path/"units.txt").open("w") as units:
        reference = None
        for means in tests:
            packet, colors, uses_ref = encode(means, reference)
            if inter:
                reference = colors
            yuv = flatten(means)
            y = WIDTH * HEIGHT
            uv = bytearray(y//2)
            uv[0::2] = yuv[y:y+y//4]
            uv[1::2] = yuv[y+y//4:]
            source.write(yuv[:y] + uv)
            output.write(packet)
            expected.write(flatten(colors))
            print(len(packet), int(uses_ref), bytes(sum(colors, []))[::-1].hex(), file=units)
    print(f"GRID_AV1_MODEL_PASS frames={len(tests)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--inter-residuals", action="store_true")
    args = parser.parse_args()
    main(args.directory, args.inter_residuals)
