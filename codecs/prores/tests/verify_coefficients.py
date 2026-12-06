"""Generate synthetic ProRes components and replay the deployed Agilex 5 coefficient decoder."""

import argparse
import os
from pathlib import Path
import random
import struct
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent

# RDD 36 section 7.1. Tuples hold last Rice quotient, Rice order and exp order.
EXP = [(0, order, order + 1) for order in range(6)]
DC = [EXP[0], EXP[1], (1, 2, 3), EXP[3]]
RUN = [(2, 0, 1)] * 2 + [(1, 0, 1)] * 2 + [EXP[0]] + [(1, 1, 2)] * 4 + [EXP[1]] * 6 + [EXP[2]]
LEVEL = [(2, 0, 2), (1, 0, 1), (2, 0, 1), EXP[0]] + [EXP[1]] * 4 + [EXP[2]]


def code(value, book):
    """Encode the known integer by choosing its Rice or exponential range."""
    last, rice, exp = book
    threshold = (last + 1) << rice
    if value < threshold:
        zeros = value >> rice
        length = rice
        suffix = value % (1 << rice)
    else:
        adjusted = value - threshold + (1 << exp)
        length = adjusted.bit_length() - 1
        zeros = last + 1 + length - exp
        suffix = adjusted - (1 << length)
    return "0" * zeros + "1" + (format(suffix, f"0{length}b") if length else "")


def unsigned(value):
    return 2 * value if value >= 0 else -2 * value - 1


def pack(bits):
    padding = (-len(bits)) % 8
    return int(bits + "0" * padding, 2).to_bytes((len(bits) + padding) // 8, "big")


def component(dcs, acs):
    """Encode specified coefficients. Their input positions and values are the oracle."""
    bits = [code(unsigned(dcs[0]), EXP[5])]
    previous_delta = 3
    for previous, dc in zip(dcs, dcs[1:]):
        delta = dc - previous
        symbol = unsigned(-delta if previous_delta < 0 else delta)
        bits.append(code(symbol, DC[min(abs(previous_delta), 3)]))
        previous_delta = delta
    previous_run, previous_level = 4, 1
    next_index = len(dcs)
    for index, coefficient in acs:
        run = index - next_index
        level = abs(coefficient) - 1
        assert run >= 0 and level >= 0
        bits.extend((code(run, RUN[min(previous_run, 15)]), code(level, LEVEL[min(previous_level, 8)]),
                     "1" if coefficient < 0 else "0"))
        previous_run, previous_level = run, level
        next_index = index + 1
    return len(dcs).bit_length() - 1, 0, pack("".join(bits)), list(enumerate(dcs)) + acs


def cases():
    # Two DCs and 126 consecutive nonzero levels, with both signs and the final legal slot.
    dense = [(i, 1 if i % 2 == 0 else -1) for i in range(2, 128)]
    yield component([0, 0], dense)
    yield component([0, 0], [(2, 1), (3, 5), (4, -2)])
    yield component([1, 0], [(5, 5), (18, -130), (127, 32767)])
    yield component([-32768, -32768, 32767, 32767], [])
    yield component([0] * 32, [(2047, -1)])
    _, _, valid, expected = component([0, 0], [])
    # Up to three trailing zero bytes are legal. Exercise both ends of the limit.
    yield (1, 0, valid + bytes(3), expected)
    yield (1, 3, valid + bytes(4), expected)
    yield (1, 3, valid[:1], expected[:1])
    yield (1, 3, bytes(8), [])
    # Invalid block counts and input word lengths have distinct terminal statuses.
    yield (0, 1, b"", [])
    yield (6, 1, b"", [])
    yield (1, 2, bytes([0]), [])
    yield (1, 2, bytes([5]), [])
    _, _, overflow, all_events = component([0, 0], dense + [(128, 1)])
    yield (1, 4, overflow, all_events[:-1])
    yield (1, 4, component([0, 0], [(128, 3)])[2], expected)

    rng = random.Random(3571)
    for log2_blocks in range(1, 6):
        blocks = 1 << log2_blocks
        for _ in range(12):
            dcs = [rng.randrange(-500, 501) for _ in range(blocks)]
            positions = sorted(rng.sample(range(blocks, 64 * blocks), 60))
            acs = [(i, rng.choice((-1, 1)) * rng.randrange(1, 401)) for i in positions]
            yield component(dcs, acs)


def write_vectors(path):
    case_count = event_count = 0
    with path.open("wb") as out:
        for group, (log2_blocks, status, payload, expected) in enumerate(cases()):
            case_count += 1
            event_count += len(expected)
            out.write(struct.pack("<HBBHH", group, log2_blocks, status, len(payload), len(expected)))
            out.write(payload)
            for index, value in expected:
                out.write(struct.pack("<Hh", index, value))
    return case_count, event_count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="transcodium-prores-") as temp:
        work = Path(temp)
        rtl = HERE.parents[2] / "boards/agilex5/quartus/design/codec/prores_coefficients.sv"
        sim_dir = work / "obj"
        version = subprocess.check_output([args.verilator, "--version"], text=True).strip()
        subprocess.run([args.verilator, "--assert", "--cc", "--exe", "--build", "--Mdir", sim_dir,
                        "--top-module", "prores_coefficients", "-CFLAGS", "-std=c++17", rtl,
                        HERE / "prores_coefficients_tb.cpp"], check=True)
        vectors = work / "vectors.bin"
        expected = write_vectors(vectors)
        output = subprocess.check_output([sim_dir / "Vprores_coefficients", vectors], text=True)
        counts = [tuple(map(int, row.split())) for row in output.splitlines()]
        if counts != [expected, expected]:
            raise RuntimeError(f"expected {expected} cases and coefficients in each mode, observed {counts}")
        print(f"{version}\n{expected[0]} cases, {expected[1]} coefficients per mode")


if __name__ == "__main__":
    main()
