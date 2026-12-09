#!/usr/bin/env python3
"""Compare sealed and chained chroma workers on exact independent bin-port vectors."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
from runpy import run_path
from shutil import disk_usage
import subprocess
import sys

from stage_chroma_sign_first import CHAIN, CONTROL_LEVEL, HERE, OWNER, change, replacements


LUMA = HERE.parent / "luma8_sign_first"
sys.path.insert(0, str(LUMA))
from test_luma8_sign_first import OLD_BENCH, bench_source, level_bins


TOP = "chroma_sign_first_tb"
WRAPPER = LUMA / "luma8_sign_first_tb.sv"
PAIRED = HERE.parent / "header_lookahead/sony-au0-header-lookahead-i16-pair-vcl4.json"
PAIRED_SHA = "f77937fbb5dd1eedb4a8ad0a7c06ef7ffa6ade8f262e49aad466d8c4664e0362"
# Progressive 4x4 raster scan, including the DC pixel at scan position zero.
SCAN = (0, 1, 4, 8, 5, 2, 3, 6, 9, 12, 13, 10, 7, 11, 14, 15)


def digest(data):
    return sha256(data).hexdigest()


def wrapper(text):
    text = text.replace("luma8_sign_first_tb", TOP).replace("avc_cabac_luma8_residual", OWNER.removesuffix(".sv"))
    text = text.replace("logic [3:0] coded_pattern", "logic [1:0] coded_pattern").replace("logic [1:0] block_index", "logic [3:0] block_index")
    text = text.replace("logic [63:0] block_significant", "logic [14:0] block_significant")
    text = text.replace("logic [1023:0] block_levels", "logic [255:0] block_levels")
    return text.replace("        .coded_pattern,", """        .coded_pattern, .left_available(1'b0), .left_pcm(1'b0), .top_available(1'b0), .top_pcm(1'b0),
        .left_dc_coded(2'd0), .top_dc_coded(2'd0), .left_ac_coded(4'd0), .top_ac_coded(4'd0),""")


def driver(text):
    text = bench_source(text)
    text = text.replace("luma8_sign_first_tb", TOP).replace("LUMA8", "CHROMA").replace("luma8", "chroma")
    text = text.replace("std::array<int, 64>", "std::array<int, 16>").replace("std::array<Block, 4>", "std::array<Block, 10>")
    return text.replace("index == 3 || error", "index == 9 || error").replace("index < 4;", "index < 10;").replace("pattern ^ 15", "pattern ^ 3")


def block(mask, cbf, is_dc, magnitudes, seed, positive_limit=False):
    if cbf is None:
        return [], [0] * 16
    terminal = 3 if is_dc else 14
    sig_base, last_base, level_base = (149, 210, 257) if is_dc else (152, 213, 266)
    bins = [(0, cbf, int(bool(mask)), int(bool(mask)), 0, 0)]
    if mask:
        for position in range(terminal):
            significant = int(bool(mask & (1 << position)))
            bins.append((0, sig_base + position, significant, int(significant or position < terminal - 1), 0, 0))
            if significant:
                last = int(mask >> (position + 1) == 0)
                bins.append((0, last_base + position, last, int(not last and position < terminal - 1), 0, 0))
                if last:
                    break
    positions = [position for position in range(terminal, -1, -1) if mask & (1 << position)]
    levels = [0] * 16
    eq1 = gt1 = 0
    for index, position in enumerate(positions):
        magnitude = magnitudes[index % len(magnitudes)]
        negative = 0 if positive_limit else int(magnitude == 32768 or (position ^ seed) & 1)
        more = index + 1 < len(positions) and not positive_limit
        for mode, context, *rest in level_bins(magnitude, negative, eq1, gt1, more):
            bins.append((mode, context + level_base - 426 if mode == 0 else 0, *rest))
        levels[position if is_dc else SCAN[position + 1]] = -magnitude if negative else magnitude
        eq1 += int(magnitude == 1)
        gt1 += int(magnitude > 1)
        if positive_limit:
            break
    return bins, levels


def make_vectors(path):
    random = Random(380112)
    full = [15, 15] + [32767] * 8
    mixed = (1, 2, 14, 15, 16, 31, 32, 131, 1024, 32767, 32768)
    groups = [(0, [0] * 10, mixed, -1, -1), (1, [15, 8] + [0] * 8, mixed, -1, -1),
              (2, full, (1,), -1, -1), (2, full, (2,), -1, -1), (2, full, mixed, -1, -1),
              (2, full, (32768,), 2, -2)]
    for _ in range(24):
        masks = [random.getrandbits(4 if index < 2 else 15) & random.getrandbits(4 if index < 2 else 15) for index in range(10)]
        groups.append((2, masks, mixed, -1, -1))
    for fault_index in (0, 2):
        end = len(block(full[fault_index], 100 if fault_index == 0 else 104, fault_index == 0, mixed, 0)[0])
        groups.extend((2, full, mixed, fault_index, fault_bin) for fault_bin in range(0, end, 7))
    counts = {key: 0 for key in ("macroblocks", "blocks", "compared_bins", "map_successors", "sign_successors",
                                  "injected_errors", "invalid_signed_results")}
    with path.open("x") as stream:
        for group, (pattern, masks, magnitudes, fault_index, fault_bin) in enumerate(groups):
            counts["macroblocks"] += 1
            print(pattern, file=stream)
            for index, mask in enumerate(masks):
                if index < 2:
                    cbf = 100 if pattern else None
                else:
                    ac_index = index - 2
                    left = bool(masks[index - 1]) if ac_index & 1 else True
                    above = bool(masks[index - 2]) if ac_index & 2 else True
                    cbf = 101 + 2 * int(above) + int(left) if pattern == 2 else None
                fault = fault_bin if index == fault_index else -1
                bins, levels = block(mask, cbf, index < 2, magnitudes, group, positive_limit=fault == -2)
                print(f"{mask:x}", fault, len(bins), file=stream)
                for command in bins:
                    print(*command, file=stream)
                print(*levels, file=stream)
                if fault_index >= 0 and index > fault_index:
                    continue
                retiring = bins[:fault] if fault >= 0 else bins
                counts["blocks"] += 1
                counts["compared_bins"] += len(retiring) + int(fault >= 0)
                counts["map_successors"] += sum(entry[3] for entry in retiring)
                counts["sign_successors"] += sum(entry[5] for entry in retiring)
                counts["injected_errors"] += int(fault >= 0)
                counts["invalid_signed_results"] += int(fault == -2)
    return counts


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("owner", type=Path)
    parser.add_argument("chain", type=Path)
    parser.add_argument("control_level", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    baseline = json.loads(PAIRED.read_bytes())["source_sha256"]
    files = {CHAIN: args.chain.read_bytes(), CONTROL_LEVEL: args.control_level.read_bytes(), OWNER: args.owner.read_bytes()}
    if digest(PAIRED.read_bytes()) != PAIRED_SHA or any(digest(body) != baseline[name] for name, body in files.items()):
        raise ValueError("directed chroma worker or coefficient source differs from paired native control")
    if disk_usage(args.output.parent).free < 8 * 1024**3 + 64 * 1024**2:
        raise ValueError("directed chroma compile needs free storage")
    memory = int(next(line.split()[1] for line in Path("/proc/meminfo").read_text().splitlines() if line.startswith("MemAvailable:")))
    if memory < 12 * 1024**2 + 512 * 1024:
        raise ValueError("directed chroma compile needs available memory")
    args.output.mkdir(mode=0o700)
    control = change(files[OWNER].decode(), "module avc_cabac_chroma420_residual (", "module avc_cabac_chroma420_residual_control (")
    inputs = {**files, **replacements(files[OWNER]), "avc_cabac_chroma420_residual_control.sv": control.encode(),
              f"{TOP}.sv": wrapper(WRAPPER.read_text()).encode(), f"{TOP}.cpp": driver(OLD_BENCH.read_text()).encode()}
    for name, body in inputs.items():
        (args.output / name).write_bytes(body)
    vectors = args.output / "chroma-vectors.txt"
    expected = make_vectors(vectors)
    tools = run_path(str(HERE.parents[4] / "tests/hevc-native-replay/replay.py"))
    verilator = tools["resolve_tool"](args.verilator)
    obj = args.output / "obj"
    resources = args.output / "build.resources"
    with (args.output / "build.log").open("xb") as log:
        subprocess.run(["/usr/bin/time", "-f", "maxrss_kib=%M elapsed_seconds=%e", "-o", resources,
                        verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1", "--Mdir", obj,
                        "--top-module", TOP, *(args.output / name for name in inputs)], env=tools["verilator_environment"](verilator),
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=100)
    print("Chroma directed C++ linked", flush=True)
    observations = {}
    for enabled in (0, 1):
        for stalls in (0, 3):
            line = subprocess.check_output([obj / f"V{TOP}", vectors, str(stalls), str(enabled)], text=True, timeout=30)
            values = {key: int(value) for key, value in re.findall(r"(\w+)=(\d+)", line)}
            if (not line.startswith("CHROMA_SIGN_FIRST_PASS") or
                    any(values[name] != expected[name] for name in expected if name != "map_successors") or
                    values["map_turnovers"] + values["map_fallbacks"] != expected["map_successors"] or
                    values["sign_turnovers"] + values["sign_fallbacks"] != enabled * expected["sign_successors"] or
                    bool(values["sign_fallbacks"]) != bool(enabled and stalls) or
                    values["sign_serial_gaps"] != int(not enabled and not stalls) * expected["sign_successors"]):
                raise ValueError(f"directed chroma transcript differs: {line.strip()}")
            observations[f"enabled_{enabled}_stalls_{stalls}"] = values
            print(line.strip(), flush=True)
    result = {"schema": "hawkeye-sony-chroma-sign-first-directed-v1", "physical": False, "control_sha256": PAIRED_SHA,
              "source_sha256": {name: digest(body) for name, body in inputs.items()}, "vectors_sha256": digest(vectors.read_bytes()),
              "observations": observations, "build_resources": resources.read_text().strip()}
    (args.output / "sony-au0-chroma-sign-first-directed.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
