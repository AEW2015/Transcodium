#!/usr/bin/env python3
"""Compare the exact control and isolated LUMA8 SIGN successor on one Verilator build."""

from argparse import ArgumentParser
import json
from pathlib import Path
from random import Random
import re
from runpy import run_path
from shutil import disk_usage
import subprocess

from stage_luma8_sign_first import AVC, BASE, HERE, LEVEL, OWNER, change, controls, digest, sources
from test_luma8_map_turnover import TABLES, block as map_block, source_tables


TOP = "luma8_sign_first_tb"
OLD_BENCH = HERE.parent / "luma8_map_turnover/luma8_map_turnover_tb.cpp"


def level_bins(magnitude, negative, equal_one, greater_one, next_level):
    first = 426 + (0 if greater_one else 1 + min(equal_one, 3))
    continuation = 431 + min(greater_one, 4)
    bins = [(0, first, int(magnitude != 1), 0, 1, 0)]
    if magnitude > 1:
        bins.extend((0, continuation, 1, 0, 1, 0) for _ in range(min(magnitude - 2, 13)))
        if magnitude < 15:
            bins.append((0, continuation, 0, 0, 1, 0))
        else:
            code = magnitude - 14
            order = code.bit_length() - 1
            escaped = [1] * order + [0] + [(code >> place) & 1 for place in reversed(range(order))]
            bins.extend((1, 0, bit, 0, 1, 0) for bit in escaped)
    bins.append((1, 0, negative, 0, 0, int(next_level)))
    return bins


def block(mask, table, magnitudes, seed, *, reject_positive_limit=False):
    previous, _, count = map_block(mask, table, seed)
    bins = [(*entry, 0) for entry in previous[:count]]
    positions = [index for index in reversed(range(64)) if mask >> index & 1]
    levels = [0] * 64
    eq1, gt1 = 0, 0
    for index, position in enumerate(positions):
        magnitude = magnitudes[index % len(magnitudes)]
        negative = 0 if reject_positive_limit else int(magnitude == 32768 or (position ^ seed) & 1)
        bins.extend(level_bins(magnitude, negative, eq1, gt1, index + 1 < len(positions) and not reject_positive_limit))
        levels[table[2][position]] = -magnitude if negative else magnitude
        eq1 += int(magnitude == 1)
        gt1 += int(magnitude > 1)
        if reject_positive_limit:
            break
    return bins, levels


def make_vectors(path, table):
    random = Random(8712)
    full = (1 << 64) - 1
    mixed = (1, 2, 3, 14, 15, 16, 17, 23, 30, 31, 32, 131, 1024, 32767, 32768)
    base = [
        ([0, 0, 0, 0], mixed, -1),
        ([full, full ^ 1, full >> 1, full], (1,), -1),
        ([full, full, full, full], (2,), -1),
        ([full, 1 << 63, (1 << 62) | (1 << 63), (1 << 61) | (1 << 62)], mixed, -1),
        ([full, 0, 0, 0], (32768,), -2),
    ]
    base.extend(([random.getrandbits(64) & random.getrandbits(64) for _ in range(4)], mixed, -1) for _ in range(32))
    error_count = len(block(full, table, mixed, 0)[0])
    base.extend(([full, 0, 0, 0], mixed, index) for index in range(0, error_count, 5))
    counts = {key: 0 for key in ("macroblocks", "blocks", "compared_bins", "map_successors", "sign_successors",
                                  "injected_errors", "invalid_signed_results")}
    with path.open("x") as output:
        for seq, (masks, magnitudes, fault) in enumerate(base):
            counts["macroblocks"] += 1
            print(sum(1 << index for index, mask in enumerate(masks) if mask), file=output)
            for index, mask in enumerate(masks):
                error = fault if index == 0 else -1
                bins, levels = block(mask, table, magnitudes, seq, reject_positive_limit=error == -2)
                print(f"{mask:x}", error, len(bins), file=output)
                for command in bins:
                    print(*command, file=output)
                print(*levels, file=output)
                if fault != -1 and index != 0:
                    continue
                retiring = bins[:error] if error >= 0 else bins
                counts["blocks"] += 1
                counts["compared_bins"] += len(retiring) + int(error >= 0)
                counts["map_successors"] += sum(entry[3] for entry in retiring)
                counts["sign_successors"] += sum(entry[5] for entry in retiring)
                counts["injected_errors"] += int(error >= 0)
                counts["invalid_signed_results"] += int(error == -2)
    return counts


def bench_source(text):
    text = text.replace("Vavc_cabac_luma8_residual", "Vluma8_sign_first_tb")
    text = change(text, "bool replace_map, replace_level;", "bool replace_map, replace_level, replace_sign;")
    text = change(text, ">> bin.replace_map >> bin.replace_level;", ">> bin.replace_map >> bin.replace_level >> bin.replace_sign;")
    text = change(text, "map_fallbacks = 0, injected_errors = 0;", """map_fallbacks = 0, injected_errors = 0;
    unsigned sign_successors = 0, sign_turnovers = 0, sign_fallbacks = 0, sign_serial_gaps = 0;
    unsigned repeated_regular_contexts = 0, invalid_signed_results = 0;""")
    text = change(text, "void tick(Vluma8_sign_first_tb& dut) {", """uint64_t cycle = 0;

void tick(Vluma8_sign_first_tb& dut) {
    ++cycle;""")
    text = change(text, "    bool pending = false;", """    bool pending = false;
    int previous_regular = -1;
    uint64_t previous_sign = 0;""")
    text = change(text, "            dut.bin_req_ready = 1;\n            tick(dut);", """            dut.bin_req_ready = 1;
            if (previous_sign && !dut.turnover_enabled && !stalls) {
                check(cycle - previous_sign == 3, "sealed control did not keep its three-edge SIGN gap");
                ++counts.sign_serial_gaps;
            }
            tick(dut);""")
    text = change(text, "        const bool continuation = !accepted_error && (bin.replace_map || bin.replace_level);", """        const bool after_sign = bin.replace_sign && !accepted_error;
        const bool continuation = !accepted_error && (bin.replace_map || bin.replace_level ||
                                                     (dut.turnover_enabled && after_sign));
        previous_sign = after_sign ? cycle : 0;
        if (bin.mode == 0 && !accepted_error) {
            counts.repeated_regular_contexts += previous_regular == int(bin.context);
            previous_regular = bin.context;
        }""")
    text = change(text, "        ++counts.compared_bins;", """        if (after_sign) {
            ++counts.sign_successors;
            if (dut.turnover_enabled) {
                if (admit) ++counts.sign_turnovers;
                else ++counts.sign_fallbacks;
            }
        }
        ++counts.compared_bins;""")
    text = change(text, "    for (unsigned hold = 0; hold <= stalls; ++hold) {", """    counts.invalid_signed_results += block.fault == -2;
    for (unsigned hold = 0; hold <= stalls; ++hold) {""")
    text = change(text, "const bool error = block.fault >= 0;", "const bool error = block.fault != -1;")
    text = change(text, "    check(argc == 3, \"expected vectors and stall count\");",
                  "    check(argc == 4, \"expected vectors, stall count and turnover switch\");")
    text = change(text, "    dut.rst = 1;", "    dut.rst = 1;\n    dut.turnover_enabled = std::stoul(argv[3]);")
    text = change(text, "            if (blocks[index].fault >= 0) break;", "            if (blocks[index].fault != -1) break;")
    text = change(text, "LUMA8_MAP_TURNOVER_PASS", "LUMA8_SIGN_FIRST_PASS")
    return change(text, """              << " stalls=" << stalls << '\\n';""", """              << " sign_successors=" << counts.sign_successors << " sign_turnovers=" << counts.sign_turnovers
              << " sign_fallbacks=" << counts.sign_fallbacks << " sign_serial_gaps=" << counts.sign_serial_gaps
              << " repeated_regular_contexts=" << counts.repeated_regular_contexts
              << " invalid_signed_results=" << counts.invalid_signed_results << " cycles=" << cycle
              << " stalls=" << stalls << '\\n';""")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("ffmpeg_source", type=lambda value: Path(value).resolve())
    parser.add_argument("output", type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    if memory < 12 * 1024**2 or disk_usage(args.output.parent).free < 8 * 1024**3 + 64 * 1024**2:
        raise ValueError("the one-worker LUMA8 build lacks memory or storage headroom")
    table, table_sha = source_tables(args.ffmpeg_source)
    if table_sha != json.loads(TABLES.read_bytes())["ffmpeg_reference_tables_sha256"]:
        raise ValueError("expected the independent FFmpeg LUMA8 context and scan tables")
    args.output.mkdir(mode=0o700)
    owner, unary, _ = controls()
    original = change(owner, "module avc_cabac_luma8_residual (", "module avc_cabac_luma8_residual_control (")
    variants = {**sources(), "avc_cabac_luma8_residual_control.sv": original.encode(), LEVEL: unary.encode()}
    for filename, payload in variants.items():
        (args.output / filename).write_bytes(payload)
    cpp = args.output / f"{TOP}.cpp"
    cpp.write_text(bench_source(OLD_BENCH.read_text()))
    vectors = args.output / "luma8-level-vectors.txt"
    expected = make_vectors(vectors, table)
    tool = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = tool["resolve_tool"](args.verilator)
    obj = args.output / "obj"
    resources = args.output / "build.resources"
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(["/usr/bin/time", "-v", "-o", resources, verilator, "--cc", "--exe", "--build", "--Wall",
                        "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", obj, "--top-module", TOP,
                        HERE / f"{TOP}.sv", *(args.output / name for name in variants), cpp],
                       env=tool["verilator_environment"](verilator), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=100)
    print("LUMA8 leaf compiler linked", flush=True)
    observations = {}
    for mode in (0, 1):
        for stalls in (0, 3):
            trace = subprocess.check_output([obj / f"V{TOP}", vectors, str(stalls), str(mode)], text=True, timeout=30)
            values = {key: int(number) for key, number in re.findall(r"(\w+)=(\d+)", trace)}
            significant = ("macroblocks", "blocks", "compared_bins", "sign_successors", "injected_errors", "invalid_signed_results")
            if (not trace.startswith("LUMA8_SIGN_FIRST_PASS") or
                    any(values[key] != expected[key] for key in significant) or
                    values["map_turnovers"] + values["map_fallbacks"] != expected["map_successors"] or
                    not values["repeated_regular_contexts"] or
                    values["sign_turnovers"] + values["sign_fallbacks"] != mode * expected["sign_successors"] or
                    values["sign_serial_gaps"] != int(mode == 0 and stalls == 0) * expected["sign_successors"] or
                    (mode and bool(values["sign_fallbacks"]) != bool(stalls))):
                raise ValueError(f"exact LUMA8 directed coverage differs: {trace.strip()}")
            observations[f"{'turnover' if mode else 'control'}_stalls_{stalls}"] = values
            print(trace.strip(), flush=True)
    evidence = {"scope": "Source-pinned LUMA8 block and bin-port comparison for opt-in SIGN-to-FIRST turnover",
                "physical": False, "native_slice_replayed": False, "control_receipt_sha256": digest(BASE.read_bytes()),
                "input_vectors_sha256": digest(vectors.read_bytes()), "reference_ffmpeg_tables_sha256": table_sha,
                "source_sha256": {name: digest(data) for name, data in variants.items()},
                "testbench_sha256": {path.name: digest(path.read_bytes()) for path in (HERE / f"{TOP}.sv", cpp, OLD_BENCH)},
                "observations": observations}
    (args.output / "result.json").write_text(json.dumps(evidence, indent=2) + "\n")


if __name__ == "__main__":
    main()
