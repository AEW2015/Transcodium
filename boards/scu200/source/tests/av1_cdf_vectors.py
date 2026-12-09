"""Generate adaptive inverse-CDF states and a matching AV1 tile."""

from pathlib import Path

from model import cdf, range_bytes


def random_words():
    state = 0x5C278A31
    mask = (1 << 32) - 1
    while True:
        state ^= (state << 13) & mask
        state ^= state >> 17
        state ^= (state << 5) & mask
        yield state


def packed(values):
    return "".join(f"{value:04x}" for value in reversed(values + [0] * (16 - len(values))))


def main():
    words = random_words()
    contexts = {size: [32768 * (size - index - 1) // size for index in range(size)]
                for size in range(2, 17)}
    counts = dict.fromkeys(contexts, 0)
    commands = []
    lines = []
    for _ in range(4096):
        size = 2 + next(words) % 15
        symbol = next(words) % size
        adapt = next(words) % 5 != 0
        probabilities = contexts[size]
        before = packed(probabilities)
        count = counts[size]
        low, high, _, _ = command = cdf(probabilities, symbol)
        commands.append(command)
        if adapt:
            rate = 4 + (count >> 4) + (size > 3)
            for index, value in enumerate(probabilities[:-1]):
                probabilities[index] += ((32768 - value) >> rate) if index < symbol else -(value >> rate)
            counts[size] = min(32, count + 1)
        lines.append(f"{size - 1} {symbol} {int(adapt)} {count} {before} "
                     f"{counts[size]} {low:x} {high:x} {packed(probabilities)}\n")

    Path("cdf-vectors.txt").write_text("".join(lines))
    Path("cdf-tile.hex").write_text("".join(f"{byte:02x}\n" for byte in range_bytes(commands)))


if __name__ == "__main__":
    main()
