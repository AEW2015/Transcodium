"""AV2 entropy-only verification. Run directly, --rtl and --avm add external checks."""

import argparse
import hashlib
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "model"))
import av2_range as coder  # noqa: E402


def cases():
    rng = random.Random(0xA02)
    # Exercise every bit position of the termination marker and long ff runs.
    for n in range(1, 18):
        yield [(0, None)] * n
        yield [(1, None)] * n
    yield [(0, None)] * 8 + [(1, None)] * (40 * 8) + [(0, None)] * 24
    # Include adjacent CDFs that collapse after EC_PROB_SHIFT, both extremes,
    # and every valid index in each Prob_Inc row.
    for n in range(2, 9):
        for edges in [tuple(range(1, n)), tuple(range(32769 - n, 32768)),
                      (128,) * (n - 1), tuple(32768 * i // n for i in range(1, n))]:
            yield [(s, edges) for s in range(n)] * 17
    for length in [1, 2, 3, 5, 17, 31, 128, 1024, 4096, 32768]:
        tokens = []
        for _ in range(length):
            n = rng.randrange(1, 9)
            if n == 1:
                tokens.append((rng.randrange(2), None))
            else:
                cdf = tuple(sorted(rng.sample(range(1, 32768), n - 1)))
                tokens.append((rng.randrange(n), cdf))
        yield tokens


def test_model():
    for tokens in cases():
        payload = coder.encode(tokens)
        expected, contexts = zip(*tokens)
        assert coder.decode(payload, contexts) == list(expected)
        for bad in (payload[:-1], payload + b"\x01"):
            try:
                coder.decode(bad, contexts)
            except ValueError:
                continue
            raise AssertionError("accepted invalid termination")
    for token in [(1, ()), (2, (16384,)), (1, (2, 1)), (-1, None), (0, (0,))]:
        try:
            coder.encode([token])
        except ValueError:
            continue
        raise AssertionError("accepted invalid CDF or symbol")


def write_tokens(path, partitions):
    with path.open("w") as f:
        for tokens in partitions:
            for i, (s, cdf) in enumerate(tokens):
                n = 0 if cdf is None else len(cdf) + 1
                prev = cdf[s-1] if cdf and s else 0
                cur = cdf[s] if cdf and s < n-1 else 0
                print(int(i + 1 == len(tokens)), int(cdf is None), s, n, prev, cur, file=f)


def simulate(work, partitions, expected, fast=False):
    write_tokens(work / "tokens.txt", partitions)
    subprocess.run(["iverilog", "-g2012", "-Wall", "-s", "av2_range_tb",
                    f"-Pav2_range_tb.FAST={int(fast)}", "-o", "sim",
                    ROOT / "rtl/av2_range.sv", ROOT / "verify/av2_range_tb.sv"],
                   cwd=work, check=True)
    for switches in ([], ["+stalls"]):
        subprocess.run(["vvp", "sim", *switches], cwd=work, check=True)
        lines = (work / "rtl.txt").read_text().splitlines()
        assert len(lines) == len(partitions), (len(lines), len(partitions))
        actual = []
        for i, line in enumerate(lines):
            data, count, first, total = line.split()
            payload = bytes.fromhex(data)
            assert int(count) == len(partitions[i])
            if payload != expected[i]:
                byte = next((j for j, (a, b) in enumerate(zip(payload, expected[i]))
                             if a != b), min(len(payload), len(expected[i])))
                raise AssertionError(f"partition {i} byte {byte} "
                                     f"rtl={payload[byte:byte+8].hex()} "
                                     f"model={expected[i][byte:byte+8].hex()}")
            actual.append(payload)
        print(f"FAST={int(fast)} last random partition tokens={count} bytes={len(payload)} "
              f"first_cycle={first} total_cycles={total} stalls={bool(switches)}",
              flush=True)
    return actual


def stock_avm(work, partitions, payloads, src, build):
    """Check the actual RTL bytes when invoked together with --rtl."""
    subprocess.run(["cc", "-std=c11", "-O2", "-I", src, "-I", build,
                    ROOT / "verify/av2_range_avm.c", build / "libavm.a",
                    "-lm", "-o", "oracle"], cwd=work, check=True)
    with (work / "avm.txt").open("w+") as f:
        for tokens, payload in zip(partitions, payloads):
            print(len(payload), len(tokens), payload.hex(), file=f)
            for s, cdf in tokens:
                print(s, 0 if cdf is None else len(cdf) + 1, *(cdf or ()), file=f)
        f.seek(0)
        subprocess.run(["./oracle"], stdin=f, check=True, cwd=work)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rtl", action="store_true")
    parser.add_argument("--avm", action="store_true")
    parser.add_argument("--src", type=Path, default=ROOT / "tools/build/avm")
    parser.add_argument("--build", type=Path, default=ROOT / "tools/build/bin")
    args = parser.parse_args()
    test_model()
    vectors = list(cases())
    data = [coder.encode(t) for t in vectors]
    print(f"AV2_RANGE_MODEL_PASS partitions={len(data)} tokens={sum(map(len, vectors))} "
          f"sha256={hashlib.sha256(b''.join(data)).hexdigest()}", flush=True)
    with tempfile.TemporaryDirectory(prefix="av2-range-") as td:
        if args.rtl:
            data = simulate(Path(td), vectors, data)
            data = simulate(Path(td), vectors, data, fast=True)
        if args.avm:
            stock_avm(Path(td), vectors, data, args.src.resolve(), args.build.resolve())
