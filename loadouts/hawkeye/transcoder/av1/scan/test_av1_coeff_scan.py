#!/usr/bin/env python3
"""Compare the ready/valid AV1 coefficient scan to libaom's scan arrays."""

import argparse
from bisect import bisect_right
from pathlib import Path
from random import Random
import re
import subprocess
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent


def oracle(source, size):
    count = size * size
    pattern = rf"default_scan_{size}x{size}\[{count}\]\)\s*=\s*\{{([^}}]+)\}}"
    block = re.search(pattern, source)
    if not block:
        raise ValueError(f"libaom {size}×{size} DCT scan table missing")
    order = [int(entry) for entry in re.findall(r"\d+", block[1])]
    if sorted(order) != list(range(count)):
        raise ValueError(f"invalid libaom {size}×{size} scan table")
    # libaom stores the forward-transform output at x*size+y. RTL input uses y*size+x.
    return [size * (address % size) + address // size for address in order]


def vectors(output, size, order):
    rng = Random(31097)
    mask = (1 << 21) - 1
    count = size * size
    blocks = [[rng.randrange(-(1 << 20), 1 << 20) if rng.randrange(7) == 0 else 0
               for _ in order] for _ in range(6)]
    blocks.insert(0, [0] * count)
    blocks[1][order[-1]] = -(1 << 20)
    blocks[2] = [42] + [0] * (count - 1)
    for block_number, block in enumerate(blocks):
        if block_number in (0, 4):
            # Wrong first group and a premature last transfer also verify restart.
            x, last = (4, 0) if block_number == 0 else (0, 1)
            output.write(f"1 0 1\n{x} 0 {last} 0\n")
        eob = max((index + 1 for index, address in enumerate(order) if block[address]), default=0)
        output.write(f"{count // 4} {eob} 0\n")
        for group in range(0, count, 4):
            word = sum((value & mask) << (21 * lane) for lane, value in enumerate(block[group:group + 4]))
            output.write(f"{group % size} {group // size} {int(group == count - 4)} {word:021x}\n")
        for address in reversed(order[:eob]):
            output.write(f"{address % size} {address // size} {block[address]}\n")


def eob_vectors(output, size, source):
    def table(name):
        match = re.search(rf"{name}\[12\]\s*=\s*\{{([^}}]+)\}}", source)
        if not match:
            raise ValueError(f"libaom {name} table missing")
        return [int(entry) for entry in re.findall(r"\d+", match[1])]

    starts = table("av1_eob_group_start")
    bits = table("av1_eob_offset_bits")
    alphabet = 9 if size == 16 else 11
    for chroma in (0, 1):
        for eob in range(size * size + 2):
            symbols = []
            if eob > size * size:
                symbols.append((3, 0, 0, 0))
            elif eob:
                group = bisect_right(starts, eob) - 1
                symbols.append((0, group - 1, alphabet, 0))
                offset = eob - starts[group]
                offset_bits = bits[group]
                for index in reversed(range(offset_bits)):
                    coded = index == offset_bits - 1
                    symbols.append((1 if coded else 2, (offset >> index) & 1, 2, group - 3 if coded else 0))
            output.write(f"{eob} {chroma} {len(symbols)}\n")
            for index, (kind, symbol, count, context) in enumerate(symbols):
                last = int(index + 1 == len(symbols))
                output.write(f"{kind << 14 | symbol << 10 | count << 6 | context << 2 | chroma << 1 | last:04x}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libaom", type=Path, help="libaom source tree")
    parser.add_argument("--libaom-build", type=Path, help="also compare contexts against the compiled libaom C functions")
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--iverilog", default="iverilog")
    parser.add_argument("--iverilog-base", type=Path)
    parser.add_argument("--vvp", default="vvp")
    args = parser.parse_args()
    scans = (args.libaom / "av1/common/scan.c").read_text()
    contexts = (args.libaom / "av1/common/txb_common.c").read_text()
    base = ["-B", args.iverilog_base] if args.iverilog_base else []
    with TemporaryDirectory(prefix="hawkeye-av1-scan-") as directory:
        work = Path(directory)
        fixture, binary, reference = work / "coefficients.txt", work / "replay", work / "reference"
        if args.libaom_build:
            subprocess.run([args.cc, "-std=c99", "-O2", "-I", args.libaom, "-I", args.libaom_build,
                            HERE / "av1_coeff_context_ref.c", args.libaom_build / "libaom.a", "-lm", "-pthread",
                            "-o", reference], check=True)
        modules = ["av1_coeff_scan", "av1_eob_symbols"]
        if args.libaom_build:
            modules.append("av1_coeff_context")
        for size in (16, 32):
            for module in modules:
                with fixture.open("w") as output:
                    if module == "av1_coeff_scan":
                        vectors(output, size, oracle(scans, size))
                    elif module == "av1_eob_symbols":
                        eob_vectors(output, size, contexts)
                    else:
                        subprocess.run([reference, str(size)], stdout=output, check=True)
                top = f"{module}_tb"
                subprocess.run([args.iverilog, *base, "-g2012", "-s", top, f"-P{top}.SIZE={size}", "-o", binary,
                                HERE / f"{module}.sv", HERE / f"{top}.sv"], check=True)
                subprocess.run([args.vvp, binary, f"+VECTORS={fixture}"], check=True)


if __name__ == "__main__":
    main()
