"""Generate synthetic ProRes components and replay the portable coefficient RTL."""

import argparse
import hashlib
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
    # Two DCs and 126 paired zero-run levels, with both signs and the final legal slot.
    dense = [(i, 1 if i % 2 == 0 else -1) for i in range(2, 128)]
    yield "dense-pairs", component([0, 0], dense)
    yield "rice-order-transition", component([0, 0], [(2, 1), (3, 5), (4, -2)])
    yield "fallback-runs-and-levels", component([1, 0], [(5, 5), (18, -130), (127, 32767)])
    yield "dc-limits-and-signs", component([-32768, -32768, 32767, 32767], [])
    yield "largest-scan-index", component([0] * 32, [(2047, -1)])
    _, _, valid, expected = component([0, 0], [])
    yield "legal-padding", (1, 0, valid + bytes(3), expected)
    yield "excess-padding", (1, 3, valid + bytes(4), expected)
    yield "truncated-dc", (1, 3, valid[:1], expected[:1])
    yield "empty-prefix", (1, 3, bytes(8), [])
    yield "small-block-count", (0, 1, b"", [])
    yield "large-block-count", (6, 1, b"", [])
    yield "empty-word", (1, 2, bytes([0]), [])
    yield "overwide-word", (1, 2, bytes([5]), [])
    _, _, overflow, all_events = component([0, 0], dense + [(128, 1)])
    yield "paired-scan-overflow", (1, 4, overflow, all_events[:-1])
    yield "long-run-overflow", (1, 4, component([0, 0], [(128, 3)])[2], expected)

    rng = random.Random(3571)
    for log2_blocks in range(1, 6):
        blocks = 1 << log2_blocks
        for _ in range(12):
            dcs = [rng.randrange(-500, 501) for _ in range(blocks)]
            positions = sorted(rng.sample(range(blocks, 64 * blocks), 60))
            acs = [(i, rng.choice((-1, 1)) * rng.randrange(1, 401)) for i in positions]
            yield f"random-{blocks}-blocks", component(dcs, acs)


def write_vectors(path):
    names = []
    with path.open("wb") as out:
        for group, (name, (log2_blocks, status, payload, expected)) in enumerate(cases()):
            names.append(name)
            out.write(struct.pack("<HBBHH", group, log2_blocks, status, len(payload), len(expected)))
            out.write(payload)
            for index, value in expected:
                out.write(struct.pack("<Hh", index, value))
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verilator", default=os.environ.get("VERILATOR", "verilator"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="transcodium-prores-") as temp:
        work = Path(temp)
        rtl = HERE.parent / "rtl/prores_coefficients.sv"
        sim_dir = work / "obj"
        version = subprocess.check_output([args.verilator, "--version"], text=True).strip()
        subprocess.run([args.verilator, "--assert", "--cc", "--exe", "--build", "--Mdir", sim_dir,
                        "--top-module", "prores_coefficients", "-CFLAGS", "-std=c++17", rtl,
                        HERE / "prores_coefficients_tb.cpp"], check=True)
        vectors = work / "vectors.bin"
        names = write_vectors(vectors)
        output = subprocess.check_output([sim_dir / "Vprores_coefficients", vectors], text=True)
        counts = {(mode, group): fields for mode, group, *fields in
                  (list(map(int, row.split())) for row in output.splitlines())}
        assert len(counts) == 2 * len(names)
        for group in range(len(names)):
            assert counts[0, group][0] == counts[1, group][0] == 1
            assert counts[0, group][2] == counts[1, group][2]
        dense = names.index("dense-pairs")
        dense_cycles = counts[0, dense][3]
        if dense_cycles > 140 or counts[1, dense][5] == 0:
            raise RuntimeError("paired fast path or output-stall coverage regressed")
        events = sum(counts[0, group][2] for group in range(len(names)))
        print(f"{version}\n{len(names)} cases, {events} coefficients per mode, dense case {dense_cycles} cycles")
        print(f"Vectors SHA-256 {hashlib.sha256(vectors.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
