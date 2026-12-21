#!/usr/bin/env python3
"""Predecode the native P1 ProRes RUN book from the reservoir prefix."""

from argparse import ArgumentParser
import json
from pathlib import Path
import re
from runpy import run_path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
replace = run_path(str(HERE / "stage.py"))["replace"]
PLACEMENT = run_path(str(HERE / "stage_placement.py"))
BASE, digest = PLACEMENT["BASE"], PLACEMENT["digest"]
COMMON = HERE.parents[2] / "quartus/common-pr/tests"
BOOK_HELPERS = run_path(str(COMMON / "v17_level_lookup.py"))
INTERVAL = BOOK_HELPERS["interval"]
CODEWORD = BOOK_HELPERS["codeword"]
BENCH = COMMON / "level_equivalence_tb.sv"
RECEIPT = HERE / "run-prefix-comparison.json"
SOURCE = "codec-rtl/prores_coefficients.sv"
SOURCE_SHA = "a41c3540051caf99eb7e5c9a4f0545e867ced67944c44a7ad1b59008d85944a4"
TOP = "hawkeye_prores_av1_fit.sv"
QSF = "hawkeye_prores_av1_fit.qsf"
PREPARATIONS = {
    "fit-project": "6c49057106f3bc45886bdb0080f31ef691af3de486ca5709574177bd28c1014e",
    "model-project": "b863d231a7063b652c87089ae4f750ed78c8b6d91aeb8837fe58676fef7dadbc",
}
RUN_BOOKS = ((2, 0, 1), (1, 0, 1), (0, 0, 1), (1, 1, 2), (0, 1, 2), (0, 2, 3))
RESULTS = ("book(2, 0, 1, 0)", "book(1, 0, 1, 0)", "EXP0", "book(1, 1, 2, 0)", "EXP1", "EXP2")
LIMITS = (1, 3, 4, 8, 14)
HEAD_BITS = 9
MASK = (1 << 18) - 1


def group(value):
    for index, limit in enumerate(LIMITS):
        if value <= limit:
            return index
    return len(LIMITS)


def compact_prefixes(words):
    prefixes = set(words)
    for width in range(HEAD_BITS, 0, -1):
        for word in sorted(x for x in prefixes if len(x) == width and x.endswith("0")):
            sibling = word[:-1] + "1"
            if sibling in prefixes:
                prefixes.remove(word)
                prefixes.remove(sibling)
                prefixes.add(word[:-1])
    return sorted(prefixes)


def make_lookup():
    patterns = [[] for _ in LIMITS]
    tables = {}
    for book in RUN_BOOKS:
        last, order, _ = book
        key = f"{last:02b}_{order:02b}"
        table = [len(LIMITS)] * (1 << HEAD_BITS)
        for bucket in range(len(LIMITS)):
            words = [CODEWORD(book, value) for value in range(15) if group(value) == bucket]
            for word in compact_prefixes(words):
                patterns[bucket].append(f"13'b{key}_{word.ljust(HEAD_BITS, '?')}")
                low, high = (int(word.ljust(HEAD_BITS, c), 2) for c in "01")
                for head in range(low, high + 1):
                    if table[head] != len(LIMITS):
                        raise ValueError("RUN prefix classes overlap")
                    table[head] = bucket
        tables[book] = table

    normal, wide = 0, 0
    for book, table in tables.items():
        for prefix in range(17):
            width, base = INTERVAL(book, prefix)
            length = prefix + 1 + width
            for tail in range(1 << width):
                code = (1 << width) | tail
                expected = group((base + tail) & MASK)
                if width > 17:
                    if book != RUN_BOOKS[-1] or prefix != 16:
                        raise ValueError("unexpected wide RUN book")
                    actual = group((tail - 4) & MASK) if tail < 32 else len(LIMITS)
                    if actual != expected:
                        raise ValueError("wrapped wide RUN suffix selects a different book")
                    wide += 1
                else:
                    if length >= HEAD_BITS:
                        heads = (code >> (length - HEAD_BITS),)
                    else:
                        first = code << (HEAD_BITS - length)
                        heads = range(first, first + (1 << (HEAD_BITS - length)))
                    if any(table[head] != expected for head in heads):
                        raise ValueError("RUN prefix selects a different book")
                    normal += 1

    lines = ["    function automatic codebook_t next_run_prefix_table(input logic [1:0] book_last, book_order,",
             "                                                       input logic [63:29] head);",
             "        // All RUN symbols that change the next book need at most nine bits.",
             "        unique casez ({book_last, book_order, head[63:55]})"]
    for bucket, entries in enumerate(patterns):
        for start in range(0, len(entries), 3):
            suffix = f": next_run_prefix_table = {RESULTS[bucket]};" if start + 3 >= len(entries) else ","
            lines.append("            " + ", ".join(entries[start:start+3]) + suffix)
    lines.extend(["            default: begin",
                  "                // Preserve the original wrapped symbol for an over-wide EXP2 token.",
                  "                // The later token retirement still rejects its wide suffix.",
                  "                if (book_last == 0 && book_order == 2 && head[63:47] == 17'd1 && head[46:34] == 0)",
                  "                    next_run_prefix_table = next_run_table({13'd0, head[33:29]} - 18'd4);",
                  "                else next_run_prefix_table = EXP2;",
                  "            end", "        endcase", "    endfunction", "", ""])
    return "\n".join(lines), normal, wide


def candidate(original):
    if digest(original) != SOURCE_SHA:
        raise ValueError("expected the exact P1 coefficient decoder")
    function, normal, wide = make_lookup()
    anchor = "    function automatic codebook_t next_level_table(input logic [17:0] value);"
    source = replace(original.decode(), anchor, function + anchor)
    source = replace(source, "run_table <= next_run_table(decoded_symbol);",
                     "run_table <= next_run_prefix_table(rice_last, rice_order[1:0], reservoir[63:29]);")
    return source.encode(), normal, wide


def vectors():
    for book, selector in zip(RUN_BOOKS, (0, 2, 4, 5, 9, 15), strict=True):
        start = "1000001000" + CODEWORD((0, 0, 1), selector) + "10"
        for value in (*range(18), 31, 63):
            yield 0, start + CODEWORD(book, value) + "10"
    for tail in (*range(16), *range((1 << 18) - 8, 1 << 18)):
        yield 4, start + "0" * 16 + "1" + f"{tail:018b}" + "10"
    yield 3, start + "0" * 40


def compare_source(original, output, verilator):
    updated, normal, wide = candidate(original)
    output.mkdir()
    rtl = output / Path(SOURCE).name
    reference = output / "reference_coefficients.sv"
    rtl.write_bytes(updated)
    reference.write_text(replace(original.decode(), "module prores_coefficients (", "module prores_coefficients_v16 ("))
    stream = output / "run-vectors.txt"
    rows = [f'{(len(bits) + 7) // 8} {status} {int(bits.ljust(128, "0"), 2):032x}' for status, bits in vectors()]
    stream.write_text("\n".join(rows) + "\n")
    tool = Path(shutil.which(verilator) or verilator).resolve(strict=True)
    environment = run_path(str(HERE.parents[1] / "hevc-native-replay/replay.py"))["verilator_environment"](tool)
    obj = output / "obj"
    with (output / "build.log").open("w") as log:
        subprocess.run([tool, "--binary", "--timing", "--assert", "-j", "1", "--top-module", BENCH.stem,
                        "--timescale-override", "1ns/1ps", "--Mdir", obj, reference, rtl, BENCH], env=environment,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    run = subprocess.run([obj / f"V{BENCH.stem}", f"+vectors={stream}"], cwd=output, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    (output / "run.log").write_text(run.stdout)
    run.check_returncode()
    observed = re.search(r"^LEVEL_PREFIX_HANDSHAKE_PASS (.+)$", run.stdout, re.M)
    if not observed:
        raise ValueError("the P1 RUN handshake and malformed-code comparison did not finish")
    return {"source_sha256": digest(original), "candidate_sha256": digest(updated),
            "normal_codewords": normal, "wide_codewords": wide, "testbench_sha256": digest(BENCH.read_bytes()),
            "vectors_sha256": digest(stream.read_bytes()), "observed": observed.group(1)}


def compare(control, output, verilator):
    assert_base(control, "model-project")
    observed = compare_source((control / SOURCE).read_bytes(), output, verilator)
    proof = {"scope": "native P1 ProRes RUN table, exhaustive classification and exact streamed differential",
             "base_id": BASE, "physical_hardware": False, **observed}
    (output / "result.json").write_text(json.dumps(proof, indent=2) + "\n")
    if RECEIPT.exists() and json.loads(RECEIPT.read_text()) != proof:
        raise ValueError("the P1 RUN comparison differs from the checked receipt")
    print(output / "result.json")


def assert_base(project, kind):
    preparation = (project / "preparation.json").read_bytes()
    verify = run_path(str(HERE.parent / "audit_timing.py"))["verify_sources"]
    if digest(preparation) != PREPARATIONS[kind] or verify(project, "p1") != BASE:
        raise ValueError(f"expected the exact seed-2 P1 {kind}")
    return json.loads(preparation)


def stage(control, output):
    updated, normal, wide = candidate((control / "fit-project" / SOURCE).read_bytes())
    proof = json.loads(RECEIPT.read_text())
    if (proof["candidate_sha256"] != digest(updated) or proof["testbench_sha256"] != digest(BENCH.read_bytes()) or
            proof["normal_codewords"] != normal or proof["wide_codewords"] != wide):
        raise ValueError("P1 RUN classifier differs from the directed comparison")
    decks = {kind: assert_base(control / kind, kind) for kind in PREPARATIONS}
    identity = {"parent": BASE, "p1_run_prefix_source_sha256": digest(updated),
                "quartus_qsf_sha256": decks["fit-project"]["direct_files"][QSF]}
    base = digest(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode())
    output.mkdir()
    for kind, prep in decks.items():
        for relative, expected in prep["direct_files"].items():
            data = (control / kind / relative).read_bytes()
            if relative == QSF and digest(data) != expected:
                data = b"".join(line for line in data.splitlines(keepends=True)
                                if not line.startswith(b"set_global_assignment -name LAST_QUARTUS_VERSION "))
            elif relative == SOURCE:
                data = updated
            elif relative == TOP:
                data = replace(data.decode(), BASE, base).encode()
            path = output / kind / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            prep["direct_files"][relative] = digest(data)
        prep.update(expected_base_id=base, predecessor_base_id=BASE, base_id_preimage=identity)
        (output / kind / "preparation.json").write_text(json.dumps(prep, indent=2) + "\n")
    print(base)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("compare", "stage"))
    parser.add_argument("control", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    if args.action == "compare":
        compare(args.control.resolve(), args.output.resolve(), args.verilator)
    else:
        stage(args.control.resolve(), args.output.resolve())
