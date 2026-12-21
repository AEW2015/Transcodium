#!/usr/bin/env python3
"""Verify fixed one- and two-bit AV1 normalization at every token boundary."""

import argparse
import json
from pathlib import Path
from runpy import run_path
import subprocess

from run_stripe_quality import AV1, HAWKEYE, checked_change, digest


CONTROL_SHA = "41354a6acdf1446298f26306e38bb6d2e9f18a64dfcb68006667d550d7cc0595"
TRACE_SHA = "748cd19f101bf688af6f2c1d6be5d64d36eb39a35f2e8591dc1e39de2efd4030"
BENCH_SHA = "8fa69b9b275b73b9dc77510010b47da06ed1d9b9f45a0fe294b4f030032cee17"


def fixed_shift_writer(text):
    return checked_change(text, """                    state <= SPILL;
                end else begin
                    interval <= next_interval;
""", """                    state <= SPILL;
                end else if (next_interval[14]) begin
                    // The fixed one-bit shift uses the same committed interval as SHIFT.
                    low <= interval_low << 1;
                    rng <= next_interval[15:0] << 1;
                    count <= count + 7'sd1;
                    state <= SPILL;
                end else if (next_interval[13]) begin
                    low <= interval_low << 2;
                    rng <= next_interval[15:0] << 2;
                    count <= count + 7'sd2;
                    state <= SPILL;
                end else begin
                    interval <= next_interval;
""")


def checkpoint_bench(source):
    if digest(source) != BENCH_SHA:
        raise ValueError("expected the pinned range trace testbench")
    text = source.read_text()
    text = checked_change(text, '#include "Vav1_tile_range_writer.h"',
                          '#include "Vav1_tile_range_writer.h"\n#include "Vav1_tile_range_writer___024root.h"\n\n#include <array>')
    text = checked_change(text, "    Replay() {", """    Replay(const char *path, bool compare)
        : checkpoint_file(path, std::ios::binary | (compare ? std::ios::in : std::ios::out)), compare(compare) {
        if (!checkpoint_file) throw std::runtime_error("cannot open token checkpoints");""")
    text = checked_change(text, """        tick();
        dut.in_valid = 0;
    }

    void drain""", """        checkpoint();
        tick();
        dut.in_valid = 0;
    }

    void drain""")
    text = checked_change(text, """    uint64_t cycles = 0;

private:""", """    void verify_checkpoints() {
        if (compare && checkpoint_file.peek() != std::char_traits<char>::eof())
            throw std::runtime_error("extra baseline token checkpoints");
        std::cerr << "checkpoints=" << checkpoints << '\\n';
    }

    uint64_t cycles = 0;

private:
    std::fstream checkpoint_file;
    bool compare;
    uint64_t checkpoints = 0;

    void checkpoint() {
        const auto *root = dut.rootp;
        std::array<uint64_t, 2> state = {
            root->av1_tile_range_writer__DOT__low | (uint64_t(root->av1_tile_range_writer__DOT__rng) << 40),
            root->av1_tile_range_writer__DOT__count | (uint64_t(root->av1_tile_range_writer__DOT__used) << 7)
        };
        if (compare) {
            std::array<uint64_t, 2> expected{};
            if (!checkpoint_file.read(reinterpret_cast<char *>(expected.data()), sizeof(expected)) || state != expected)
                throw std::runtime_error("arithmetic differs at token checkpoint " + std::to_string(checkpoints));
        } else if (!checkpoint_file.write(reinterpret_cast<const char *>(state.data()), sizeof(state))) {
            throw std::runtime_error("cannot write token checkpoint");
        }
        ++checkpoints;
    }
""")
    text = checked_change(text, """    if (argc != 3) throw std::runtime_error("expected token trace and tile output prefix");
    std::ifstream input(argv[1]);
    Replay replay;""", """    if (argc != 5 || (std::string(argv[4]) != "record" && std::string(argv[4]) != "compare"))
        throw std::runtime_error("expected token trace, tile prefix, checkpoint file and record or compare");
    std::ifstream input(argv[1]);
    Replay replay(argv[3], std::string(argv[4]) == "compare");""")
    return checked_change(text, '    if (open || tile == 0) throw std::runtime_error("incomplete range trace");',
                          '    if (open || tile == 0) throw std::runtime_error("incomplete range trace");\n    replay.verify_checkpoints();')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("control_writer", "token_trace", "output"):
        parser.add_argument(name, type=lambda value: Path(value).resolve())
    parser.add_argument("--verilator", default="verilator")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    if digest(args.control_writer) != CONTROL_SHA or digest(args.token_trace) != TRACE_SHA:
        raise ValueError("the control range writer or original libaom token vector differs")
    work = args.output
    work.mkdir()
    control, candidate = work / "control", work / "candidate"
    control.mkdir()
    candidate.mkdir()
    baseline = args.control_writer.read_text()
    writer = "av1_tile_range_writer.sv"
    (control / writer).write_text(baseline)
    (candidate / writer).write_text(fixed_shift_writer(baseline))
    bench = work / "av1_range_checkpoint_tb.cpp"
    bench.write_text(checkpoint_bench(AV1 / "scan/av1_range_trace_tb.cpp"))
    if args.prepare_only:
        return

    helper = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = helper["resolve_tool"](args.verilator)
    checkpoints = work / "checkpoints.bin"
    for directory, mode in ((control, "record"), (candidate, "compare")):
        obj = directory / "obj"
        command = [tool, "--cc", "--exe", "--build", "-j", "1", "--Mdir", obj, "--public-flat-rw",
                   "--top-module", "av1_tile_range_writer", "-GCAPACITY=32768", directory / writer, bench]
        helper["run_logged"](command, work, directory / "build.log", helper["verilator_environment"](tool))
        with (directory / "tiles.txt").open("w") as output, (directory / "checkpoints.log").open("w") as log:
            subprocess.run([obj / "Vav1_tile_range_writer", args.token_trace, directory / "tile-", checkpoints, mode],
                           stdout=output, stderr=log, check=True)
    tables = [[tuple(map(int, line.split())) for line in (directory / "tiles.txt").read_text().splitlines()]
              for directory in (control, candidate)]
    base_rows, candidate_rows = tables
    if len(base_rows) != 12 or [row[:3] for row in base_rows] != [row[:3] for row in candidate_rows]:
        raise ValueError("the fixed shifts changed original tile extents or token counts")
    for index in range(len(base_rows)):
        name = f"tile-{index}.bin"
        if digest(control / name) != digest(candidate / name):
            raise ValueError(f"the fixed shifts changed coded tile {index}")
    count = sum(row[1] + 1 for row in base_rows)
    if any((directory / "checkpoints.log").read_text().strip() != f"checkpoints={count}"
           for directory in (control, candidate)) or checkpoints.stat().st_size != 16 * count:
        raise ValueError("the token checkpoint comparison did not cover every symbol and finish")
    base_cycles, candidate_cycles = [sum(row[3] for row in table) for table in tables]
    result = {"scope": "Fixed one-bit and two-bit normalization equivalence on the original libaom token vector",
              "physical_hardware": False, "routed_timing": False,
              "control_writer_sha256": CONTROL_SHA, "candidate_writer_sha256": digest(candidate / writer),
              "trace_sha256": TRACE_SHA, "checkpoint_driver_sha256": digest(bench),
              "checkpoint_stream_sha256": digest(checkpoints), "matching_arithmetic_checkpoints": count,
              "exact_tile_output_bytes": sum(row[2] for row in base_rows), "exact_tiles": len(base_rows),
              "symbols": count - len(base_rows), "control_cycles": base_cycles, "candidate_cycles": candidate_cycles,
              "saved_cycles": base_cycles - candidate_cycles}
    (work / "result.json").write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
