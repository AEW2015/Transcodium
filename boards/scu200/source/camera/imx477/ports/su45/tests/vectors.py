"""Synthetic independent references for the block classifier and 18-bit RAM."""
from pathlib import Path
import random


def blocks(rng):
    # Exact range thresholds, signed direction thresholds, and saturation.
    for value in [9, 10, 39, 40, 255]:
        for axis in [0, 1]:
            for negative in [0, 1]:
                yield bytes(value if (((x, y)[axis] < 8) ^ negative) else 0
                            for y in range(16) for x in range(16))
    for low in [0, 200]:
        for delta in [23, 24, 25]:
            for sign in [-1, 1]:
                for axis in [0, 1]:
                    yield bytes(low + [25, 0, 45, 25 + sign*delta][(x, y)[axis] // 4]
                                for y in range(16) for x in range(16))
    for i in range(2000):
        step = i % 67
        axis = rng.randrange(2)
        reverse = rng.randrange(2)
        if i % 4 == 0:
            yield rng.randbytes(256)
        else:
            yield bytes(40 + step * (((x, y)[axis] < 8) ^ reverse) + rng.randrange(10)
                        for y in range(16) for x in range(16))


def classify(data):
    """Compare sums of 4x4 cells and differences between opposite edges."""
    cells = [sum(data[i + j] for i in range(x + 16*y, x + 16*y + 64, 16)
                 for j in range(4)) for y in range(0, 16, 4) for x in range(0, 16, 4)]
    span = max(cells) - min(cells)
    if span < 10*16:
        return 64
    dx = sum(cells[3::4]) - sum(cells[::4])
    dy = sum(cells[12:]) - sum(cells[:4])
    return 48 if span >= 40*16 and max(abs(dx), abs(dy)) >= 24*64 else 56


def cutoff_vectors():
    rng = random.Random(19471)
    cycle = 0
    pending = {}
    expect = 56
    answers = set()
    with Path("cycles.txt").open("w") as wave:
        def tick(reset=0, valid=0, y=0, data=None):
            nonlocal cycle, expect
            if reset:
                pending.clear()
                expect = 56
            else:
                expect = pending.pop(cycle, expect)
            if data is None:
                data = rng.randbytes(16)
                y = rng.randrange(16)
            wave.write(f"{reset} {valid} {y} {data[::-1].hex()} {expect}\n")
            cycle += 1

        tick(reset=1)
        for i, data in enumerate(blocks(rng)):
            answer = classify(data)
            answers.add(answer)
            for y in range(16):
                if i % 2:
                    for _ in range(rng.randrange(4)):
                        tick()
                tick(valid=1, y=y, data=data[16*y:16*y+16])
            pending[cycle - 1 + 7] = answer
            if i % 173 == 0:
                tick()
                tick(reset=1)
        for _ in range(8):
            tick()
    assert answers == {48, 56, 64}


def store_vectors():
    """Fill the 88 KiB budget exactly, including the partial final RAM word."""
    rng = random.Random(2705)
    blocks = 8160
    capacity = 88 * 1024 * 8
    # Exactly 52 bits per all-zero record including its 24-bit header.
    extra = capacity - blocks * 52
    values = [0] * (blocks * 28)

    def put(i, value):
        nonlocal extra
        values[i] = value
        extra -= 2 * abs(value).bit_length() if abs(value) < 32 else 15

    put(-1, -512)  # Escape spans the two final physical words.
    for i in range(1024):
        put(i, i-512)
    for i in range(1024, 7000):
        put(i, 1 << rng.randrange(6))
    i = 7000
    if extra % 2:
        put(i, -100)
        i += 1
    while extra >= 30:
        put(i, 32)
        put(i+1, -32)
        i += 2
    while extra > 0:
        put(i, 1)
        i += 1
    assert extra == 0 and i < len(values)-1

    bits = bytearray()

    def append(value, width):
        bits.extend((value >> n) & 1 for n in range(width))

    with Path("records.hex").open("w") as records:
        for block in range(blocks):
            dc, u, v = (rng.randrange(256) for _ in range(3))
            append(u, 8)
            append(v, 8)
            append(dc, 8)
            data = ((dc << 16) | (u << 8) | v) << 280
            for k in range(28):
                value = values[block*28+k]
                n = abs(value).bit_length()
                if n >= 6:
                    append(0, 6)
                    append(value, 10)
                else:
                    append(0, n)
                    append(1, 1)
                    if n:
                        append(value < 0, 1)
                        append(abs(value), n-1)
                data |= (value & 1023) << (10*k)
            print(f"{data:076x}", file=records)
    assert len(bits) == capacity
    with Path("memory.hex").open("w") as ram:
        for i in range(0, capacity, 18):
            word = sum(b << j for j, b in enumerate(bits[i:i+18]))
            print(f"{word:05x}", file=ram)


if __name__ == "__main__":
    cutoff_vectors()
    store_vectors()
