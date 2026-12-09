"""Generate and independently encode three procedural I420 test viewports."""

from hashlib import sha256
from pathlib import Path

from cabac_vectors import LPS

# Main-profile parameter sets and the start of the IDR slice header from a
# neutral 128x64 libx265 encode, with 16x16 CTUs, QP 26 and filters disabled.
# Keep the expected header independent of the RTL ROM.
PREFIX = bytes.fromhex(
    "0000000140010c01ffff01600000030090000003000003001e9594090000"
    "000142010101600000030090000003000003001ea0102041659596af0b9a"
    "020000030002000003003c10000000014401c07181a4800000012801af"
)

NEXT_LPS = (
    0, 0, 1, 2, 2, 4, 4, 5, 6, 7, 8, 9, 9, 11, 11, 12,
    13, 13, 15, 15, 16, 16, 18, 18, 19, 19, 21, 21, 22, 22, 23, 24,
    24, 25, 26, 26, 27, 27, 28, 29, 29, 30, 30, 30, 31, 32, 32, 33,
    33, 33, 34, 34, 35, 35, 35, 36, 36, 36, 37, 37, 37, 38, 38, 63,
)


def context(init_value, qp=26):
    slope = (init_value >> 4) * 5 - 45
    intercept = (init_value & 15) * 8 - 16
    index = max(1, min(126, ((slope * qp) >> 4) + intercept))
    return (index - 64, 1) if index >= 64 else (63 - index, 0)


def update(state, value):
    probability, mps = state
    if value == mps:
        return min(62, probability + 1), mps
    return NEXT_LPS[probability], mps ^ (probability == 0)


def encode(commands):
    low, width, remaining = 0, 510, 23
    preceding, deferred = 0xff, 0
    output = bytearray()
    for mode, probability, mps, value in commands:
        if mode == 0:
            lps = LPS[probability][width // 64 - 4]
            width -= lps
            if value != mps:
                low += width
                width = lps
            shift = max(0, 9 - width.bit_length())
        elif mode == 1:
            low = 2 * low + value * width
            shift = 0
            remaining -= 1
        else:
            width -= 2
            if value:
                low += width
                width = 2
            shift = max(0, 9 - width.bit_length())
        width <<= shift
        low <<= shift
        remaining -= shift
        if remaining < 12:
            lead = low >> (24 - remaining)
            remaining += 8
            low &= (1 << (32 - remaining)) - 1
            if lead == 0xff:
                deferred += 1
            else:
                if deferred:
                    output.append(preceding + (lead >> 8))
                    output.extend(bytes([0 if lead >> 8 else 0xff]) * (deferred - 1))
                preceding, deferred = lead & 255, 1
    carry = low >> (32 - remaining)
    if deferred:
        output.append(preceding + carry)
        output.extend(bytes([0 if carry else 0xff]) * (deferred - 1))
    low -= carry << (32 - remaining)
    tail = 24 - remaining
    aligned = (tail + 8) // 8
    final = ((low >> 8) << 1 | 1) << (8 * aligned - tail - 1)
    output.extend(final.to_bytes(aligned, "big"))
    return output


WIDTH, HEIGHT, SIDE = 128, 64, 16
COLUMNS, ROWS = WIDTH // SIDE, HEIGHT // SIDE
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
CONTEXTS = (139, 184, 63, 94, 141, 125, 125, 92, 138, 108, 108, 179, 152)


def planar_reference(reconstructed, width, x0, y0, side, filter_edges):
    """Substitute unavailable samples and predict one unsplit planar transform block."""
    up = [reconstructed[(y0 - 1) * width + min(x0 + x, width - 1)]
          for x in range(side + 2)] if y0 else []
    left = [reconstructed[(y0 + min(y, side - 1)) * width + x0 - 1]
            for y in range(side + 2)] if x0 else []
    corner = reconstructed[(y0 - 1) * width + x0 - 1] if x0 and y0 else (
        left[0] if x0 else up[0] if y0 else 128)
    up = up or [corner] * (side + 2)
    left = left or [corner] * (side + 2)
    if filter_edges:
        def filter_edge(edge):
            taps = [corner, *edge]
            return [(taps[i] + 2 * taps[i + 1] + taps[i + 2] + 2) // 4 for i in range(side + 1)]
        up, left = filter_edge(up), filter_edge(left)
    return [
        ((side - 1 - x) * left[y] + (x + 1) * up[side] +
         (side - 1 - y) * up[x] + (y + 1) * left[side] + side) // (2 * side)
        for y in range(side) for x in range(side)
    ]


def dc_residual(level, chroma):
    # Flat scaling at QP 26 gives dequantization factors of 102 and 204.
    return (level * (204 if chroma else 102) + 65) // 128


def reconstruct(source):
    """Return the ordered CTU levels and row-major reconstruction."""
    sizes = ((WIDTH, HEIGHT, SIDE), (WIDTH // 2, HEIGHT // 2, SIDE // 2),
             (WIDTH // 2, HEIGHT // 2, SIDE // 2))
    blocks = [bytearray(w * h) for w, h, _ in sizes]
    planes = []
    for w, h, _ in sizes:
        planes.append(source[:w * h])
        source = source[w * h:]
    assert not source
    levels = []
    for row in range(ROWS):
        for column in range(COLUMNS):
            for plane, (width, _, side) in enumerate(sizes):
                x0, y0 = column * side, row * side
                addresses = [(y0 + y) * width + x0 + x for y in range(side) for x in range(side)]
                pred = planar_reference(blocks[plane], width, x0, y0, side, plane == 0)
                pixels = [planes[plane][address] for address in addresses]
                residual = sum(pixels) - sum(pred)
                divisor = 204 if plane == 0 else 102
                magnitude = (abs(residual) + divisor // 2) // divisor
                level = -magnitude if residual < 0 else magnitude
                residual = dc_residual(level, plane != 0)
                for address, sample in zip(addresses, pred, strict=True):
                    blocks[plane][address] = min(255, max(0, sample + residual))
                levels.append(level)
    return list(zip(levels[::3], levels[1::3], levels[2::3], strict=True)), b"".join(blocks)


def commands_for(levels):
    syntax = []
    states = [context(value) for value in CONTEXTS]

    def regular(key, value):
        syntax.append((0, *states[key], int(value)))
        states[key] = update(states[key], value)

    def bypass(value):
        syntax.append((1, 0, 0, int(value)))

    for index, (y, cb, cr) in enumerate(levels):
        regular(0, 0)
        regular(1, 1)
        bypass(0)
        regular(2, 0)
        regular(3, cb != 0)
        regular(3, cr != 0)
        regular(4, y != 0)
        for plane, level in enumerate((y, cb, cr)):
            if not level:
                continue
            start = 5 if plane == 0 else 9
            magnitude = abs(level)
            regular(start, 0)
            regular(start + 1, 0)
            regular(start + 2, magnitude > 1)
            if magnitude > 1:
                regular(start + 3, magnitude > 2)
            bypass(level < 0)
            if magnitude >= 3:
                remaining = magnitude - 3
                if remaining < 3:
                    code = "1" * remaining + "0"
                else:
                    suffix_bits = (remaining - 2).bit_length() - 1
                    suffix = remaining - 2 - (1 << suffix_bits)
                    code = "1" * (3 + suffix_bits) + "0"
                    if suffix_bits:
                        code += f"{suffix:0{suffix_bits}b}"
                for bit in code:
                    bypass(bit == "1")
        syntax.append((2, 0, 0, int(index == len(levels) - 1)))
    return syntax


def escape_rbsp(raw):
    output = bytearray()
    zeros = 0
    for byte in raw:
        if zeros == 2 and byte <= 3:
            output.append(3)
            zeros = 0
        output.append(byte)
        zeros = zeros + 1 if byte == 0 else 0
    return bytes(output)


def generate_frames():
    planes = ((WIDTH, HEIGHT), (WIDTH // 2, HEIGHT // 2), (WIDTH // 2, HEIGHT // 2))
    yield bytes([128]) * FRAME_BYTES
    for directions in (((36, 1, 1), (188, -2, 1), (30, 2, 2)),
                       ((215, -1, -1), (40, 2, 1), (211, -2, -1))):
        yield bytes(origin + dx * x + dy * y
                    for (width, height), (origin, dx, dy) in zip(planes, directions, strict=True)
                    for y in range(height) for x in range(width))


def main():
    frames = list(generate_frames())
    packets, reconstructions = [], []
    for index, frame in enumerate(frames):
        levels, pixels = reconstruct(frame)
        if index == 0:
            assert not any(any(block) for block in levels)
        else:
            for plane in zip(*levels, strict=True):
                assert min(plane) < 0 < max(plane)
        packets.append(PREFIX + escape_rbsp(encode(commands_for(levels))))
        reconstructions.append(pixels)
    # The independently generated neutral access unit matched real libx265.
    assert sha256(packets[0]).hexdigest() == "0007d2f022316b679e0f5e199526493e0f276101d43a53a7e8c32d72de437248"
    Path("viewport.i420").write_bytes(b"".join(frames))
    Path("expected.265").write_bytes(b"".join(packets))
    Path("expected.i420").write_bytes(b"".join(reconstructions))
    Path("expected-bytes.txt").write_text("".join(f"{len(packet)}\n" for packet in packets))


if __name__ == "__main__":
    main()
