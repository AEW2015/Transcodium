#!/usr/bin/env python3
"""Test the isolated LUMA8 map successor with pinned FFmpeg CABAC and scan tables."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re
from runpy import run_path
import subprocess
import sys

from stage_luma8_map_turnover import successor


HERE = Path(__file__).resolve().parent
AVC = HERE.parents[2]
RESIDUAL = AVC / "residual"
TOP = "avc_cabac_luma8_residual"
LEVEL = "avc_cabac_i16_dc_level.sv"
CONTROL = HERE.parent / "map_hot_context/sony-au0-i16-map-hot-context-vcl4.json"
TABLES = RESIDUAL / "original-i8-macroblock.json"
RESULT = "sony-au0-luma8-map-turnover-directed.json"
sys.path.insert(0, str(RESIDUAL))
from test_original_i8_macroblock import source_tables


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def block(mask, table, sign_seed):
    sig, last, raster = table
    positions = [i for i in range(64) if mask & (1 << i)]
    levels = [0] * 64
    bins = []
    if positions:
        terminal = positions[-1]
        for pos in range(min(terminal + 1, 63)):
            significant = int(pos in positions)
            bins.append((0, 402 + sig[pos], significant))
            if significant:
                bins.append((0, 417 + last[pos], int(pos == terminal)))
    requests = [(*entry, int(index + 1 < len(bins)), 0) for index, entry in enumerate(bins)]
    for equal_one, pos in enumerate(reversed(positions)):
        negative = (pos ^ sign_seed) & 1
        # Magnitude one takes the first decision followed by a bypass sign.
        requests.extend(((0, 426 + min(equal_one + 1, 4), 0, 0, 1), (1, 0, negative, 0, 0)))
        levels[raster[pos]] = -1 if negative else 1
    return requests, levels, len(bins)


def make_vectors(path, table):
    rng = Random(8712)
    masks = [[0] * 4]
    for position in range(64):
        four = [0] * 4
        four[position % 4] = 1 << position
        masks.append(four)
    full = (1 << 64) - 1
    masks.extend([[full, 0xaaaaaaaaaaaaaaaa, 0x5555555555555555, full],
                  [1, 1 << 63, (1 << 62) | (1 << 63), (1 << 61) | (1 << 62)]])
    masks.extend([[rng.getrandbits(64) & rng.getrandbits(64) for _ in range(4)] for _ in range(48)])
    fault_bins = block(full, table, 0)[2]
    totals = {"macroblocks": 0, "blocks": 0, "compared_bins": 0, "map_successors": 0, "injected_errors": 0}
    with path.open("x") as out:
        cases = [(case, -1) for case in masks] + [([full, 0, 0, 0], fault) for fault in range(fault_bins)]
        for test, (case, fault) in enumerate(cases):
            totals["macroblocks"] += 1
            print(sum((1 << index) for index, mask in enumerate(case) if mask), file=out)
            for index, mask in enumerate(case):
                bins, levels, _ = block(mask, table, test)
                first_error = fault if index == 0 else -1
                print(f"{mask:x}", first_error, len(bins), file=out)
                for command in bins:
                    print(*command, file=out)
                print(*levels, file=out)
                if fault < 0 or index == 0:
                    totals["blocks"] += 1
                    if first_error >= 0:
                        totals["compared_bins"] += first_error + 1
                        totals["map_successors"] += sum(entry[3] for entry in bins[:first_error])
                        totals["injected_errors"] += 1
                    else:
                        totals["compared_bins"] += len(bins)
                        totals["map_successors"] += sum(entry[3] for entry in bins)
    return totals


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("ffmpeg_source", "level_source", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()
    control, original = (json.loads(path.read_text()) for path in (CONTROL, TABLES))
    table, table_hashes = source_tables(args.ffmpeg_source)
    source = RESIDUAL / f"{TOP}.sv"
    require(table_hashes == original["ffmpeg_reference_tables_sha256"], "FFmpeg context and inverse-scan tables differ")
    require(digest(args.level_source) == control["source_sha256"][LEVEL] and
            digest(source) == control["source_sha256"][source.name], "native VCL4 control leaves differ")
    args.output.mkdir(mode=0o700)
    path = args.output / source.name
    path.write_text(successor(source.read_text()))
    vectors = args.output / "luma8-vectors.txt"
    expected = make_vectors(vectors, table)
    bench = HERE / f"{TOP.removeprefix('avc_cabac_').removesuffix('_residual')}_map_turnover_tb.cpp"
    helpers = run_path(str(AVC.parents[1] / "tests/hevc-native-replay/replay.py"))
    verilator = helpers["resolve_tool"](args.verilator)
    with (args.output / "build.log").open("xb") as log:
        subprocess.run([verilator, "--cc", "--exe", "--build", "--Wall", "-Wno-PINCONNECTEMPTY", "-j", "1",
                        "--Mdir", args.output / "obj", "--top-module", TOP, path, args.level_source, bench],
                       env=helpers["verilator_environment"](verilator), stdout=log, stderr=subprocess.STDOUT,
                       check=True, timeout=100)
    observed = []
    for stalls in (0, 3):
        trace = subprocess.check_output([args.output / f"obj/V{TOP}", vectors, str(stalls)], text=True, timeout=60)
        values = {key: int(number) for key, number in re.findall(r"(\w+)=(\d+)", trace)}
        require(trace.startswith("LUMA8_MAP_TURNOVER_PASS") and all(values[k] == expected[k] for k in
                ("macroblocks", "blocks", "compared_bins", "injected_errors")) and values["stalls"] == stalls and
                values["map_turnovers"] + values["map_fallbacks"] == expected["map_successors"] and
                bool(values["map_fallbacks"]) == bool(stalls), "directed LUMA8 map coverage differs")
        (args.output / f"stalls-{stalls}.log").write_text(trace)
        observed.append(values)
        print(trace.strip(), flush=True)
    outcome = {"schema": "hawkeye-sony-au0-luma8-map-turnover-directed-v1", "native_slice_replayed": False,
               "physical": False, "control_slice_sha256": digest(CONTROL), "control_luma8_sha256": digest(source),
               "candidate_luma8_sha256": digest(path), "level_sha256": digest(args.level_source),
               "bench_sha256": digest(bench), "source_table_sha256": table_hashes, "vectors_sha256": digest(vectors),
               "observations": observed}
    (args.output / RESULT).write_text(json.dumps(outcome, indent=2) + "\n")


if __name__ == "__main__":
    main()
