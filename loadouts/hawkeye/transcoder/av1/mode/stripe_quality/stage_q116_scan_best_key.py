#!/usr/bin/env python3
"""Stage and compare the q116 last-nonzero scan-key recurrence."""

from argparse import ArgumentParser
import json
from pathlib import Path
from runpy import run_path

from replay_wide_av1_transport import HAWKEYE, replace
from stage_p1_wide_av1 import paired_sources, sha
from test_p1_q116_idct import simulation


CONTROL = "bfeef5f38c34c5ba727eab4b3a8a356a18f209726496a89308689ef9e3326892"
SCAN = "codec-rtl/p1-stripe/av1_coeff_scan.sv"
CONTROL_SCAN_SHA = "919906d95d9245791eca2847846eaa5c9942c931f969f30cb16ed9655b855747"
SCAN_TESTS = Path(__file__).resolve().parents[2] / "scan"
PROFILE = "registered-best-scan-key"


def sources(project):
    original = (project / SCAN).read_bytes()
    if sha(original) != CONTROL_SCAN_SHA:
        raise ValueError("the q116 coefficient scan differs from the routed control")
    text = original.decode()
    text = replace(text, """    logic [4:0] load_x, load_y, last_x, last_y, candidate_x, candidate_y;
    logic nonzero, candidate_nonzero, proper_group;""", """    logic [4:0] load_x, load_y, last_x, last_y, group_last_x;
    logic [10:0] last_key, group_key;
    logic [3:0] group_nonzero_mask;
    logic [1:0] group_last_lane;
    logic nonzero, candidate_nonzero, group_wins, proper_group;""")
    text = replace(text, """    assign last_diagonal = {1'b0, last_x} + {1'b0, last_y};

    always_comb begin : last_nonzero
        candidate_x = last_x;
        candidate_y = last_y;
        candidate_nonzero = nonzero;
        for (int lane = 0; lane < 4; lane++) begin
            if (in_level[lane] != 0 && (!candidate_nonzero ||
                scan_key(load_x + 5'(lane), load_y) > scan_key(candidate_x, candidate_y))) begin
                candidate_nonzero = 1'b1;
                candidate_x = load_x + 5'(lane);
                candidate_y = load_y;
            end
        end
    end""", """    assign last_diagonal = last_key[10:5];

    // The four consecutive x positions at one y have increasing scan
    // diagonals. Choose the last nonzero lane before comparing group keys.
    for (genvar lane = 0; lane < 4; lane++) begin : group_presence
        assign group_nonzero_mask[lane] = in_level[lane] != 0;
    end
    always_comb begin
        casez (group_nonzero_mask)
            4'b1???: group_last_lane = 2'd3;
            4'b01??: group_last_lane = 2'd2;
            4'b001?: group_last_lane = 2'd1;
            default: group_last_lane = 2'd0;
        endcase
    end
    assign group_last_x = {load_x[4:2], group_last_lane};
    assign group_key = scan_key(group_last_x, load_y);
    assign candidate_nonzero = nonzero || (|group_nonzero_mask);
    assign group_wins = (|group_nonzero_mask) && (!nonzero || group_key > last_key);""")
    text = replace(text, "            last_y <= '0;\n            nonzero <= 1'b0;",
                   "            last_y <= '0;\n            last_key <= '0;\n            nonzero <= 1'b0;")
    text = replace(text, """                    last_x <= candidate_x;
                    last_y <= candidate_y;
                    nonzero <= candidate_nonzero;""", """                    if (group_wins) begin
                        last_x <= group_last_x;
                        last_y <= load_y;
                        last_key <= group_key;
                    end
                    nonzero <= candidate_nonzero;""")
    return {SCAN: text.encode()}


def cycle_miter():
    bench = (SCAN_TESTS / "av1_coeff_scan_tb.sv").read_text()
    bench = replace(bench, "    av1_coeff_scan #(.SIZE(SIZE)) dut (.*);", """    av1_coeff_scan #(.SIZE(SIZE)) dut (.*);

    logic reference_in_ready, reference_block_valid, reference_block_error;
    logic [10:0] reference_block_eob;
    logic reference_coeff_valid, reference_coeff_last;
    logic signed [20:0] reference_coeff_level;
    logic [9:0] reference_coeff_index;
    logic [4:0] reference_coeff_x, reference_coeff_y;
    av1_coeff_scan_control #(.SIZE(SIZE)) reference (
        .clk, .rst, .in_valid, .in_ready(reference_in_ready), .in_x, .in_y, .in_last, .in_level,
        .block_valid(reference_block_valid), .block_ready, .block_eob(reference_block_eob),
        .block_error(reference_block_error), .coeff_valid(reference_coeff_valid), .coeff_ready,
        .coeff_level(reference_coeff_level), .coeff_index(reference_coeff_index),
        .coeff_x(reference_coeff_x), .coeff_y(reference_coeff_y), .coeff_last(reference_coeff_last)
    );
    always @(posedge clk) begin
        if (!rst) begin
            if ({in_ready, block_valid, coeff_valid} !== {reference_in_ready, reference_block_valid, reference_coeff_valid})
                $fatal(1, "scan changed the input or output schedule at cycle %0d", cycle);
            if (block_valid && {block_eob, block_error} !== {reference_block_eob, reference_block_error})
                $fatal(1, "scan changed end-of-block metadata at cycle %0d", cycle);
            if (coeff_valid && {coeff_x, coeff_y, coeff_index, coeff_level, coeff_last} !==
                {reference_coeff_x, reference_coeff_y, reference_coeff_index, reference_coeff_level, reference_coeff_last})
                $fatal(1, "scan changed reverse coefficient delivery at cycle %0d", cycle);
        end
    end""")
    bench = replace(bench, "    int fixture, group_count, read_ok;", "    int fixture, group_count, read_ok, zero_levels = 0;")
    bench = replace(bench, "    int input_x, input_y, last, expected_eob, expected_error, x, y, level;",
                    "    int expected_eob, expected_error, level;\n"
                    "    logic [4:0] input_x, input_y, x, y;\n    logic last;")
    bench = replace(bench, "    logic [83:0] levels;", "    logic [83:0] levels, parsed_levels;")
    bench = replace(bench, 'input_x, input_y, last, levels) != 4)',
                    'input_x, input_y, last, parsed_levels) != 4)')
    bench = replace(bench, "                in_valid = 1;",
                    "                levels = parsed_levels;\n                in_valid = 1;")
    bench = replace(bench, "    for (genvar lane = 0; lane < 4; lane++) assign in_level[lane] = levels[lane*21+:21];",
                    "    for (genvar lane = 0; lane < 4; lane++) begin : lane_inputs\n"
                    "        assign in_level[lane] = levels[lane*21+:21];\n    end")
    bench = replace(bench, "                coefficients++;",
                    "                coefficients++;\n                if (level == 0) zero_levels++;")
    bench = replace(bench, "cycle++ > 25000", "cycle++ > 100000")
    return replace(bench, """        $display("TEST_PASS size=%0d blocks=%0d coefficients=%0d stalled_cycles=%0d", SIZE, blocks, coefficients, stall_cycles);""",
                   """        $display("Q116_SCAN_EXACT size=%0d blocks=%0d coefficients=%0d stalled_cycles=%0d zero_levels=%0d cycles=%0d",
                 SIZE, blocks, coefficients, stall_cycles, zero_levels, cycle);""")


def append_blocks(output, size, order):
    def emit(block):
        mask = (1 << 21) - 1
        eob = max((index + 1 for index, address in enumerate(order) if block[address]), default=0)
        output.write(f"{len(block) // 4} {eob} 0\n")
        for i in range(0, len(block), 4):
            word = sum((value & mask) << (21 * lane) for lane, value in enumerate(block[i:i+4]))
            output.write(f"{i % size} {i // size} {int(i == len(block) - 4)} {word:021x}\n")
        for address in reversed(order[:eob]):
            output.write(f"{address % size} {address // size} {block[address]}\n")

    count = size * size
    masked = [0] * count
    for group in range(count // 4):
        for lane in range(4):
            if (group % 16) & (1 << lane):
                masked[4*group + lane] = (1 << 20) - 1 if lane % 2 else -(1 << 20)
    emit(masked)
    for diagonal in (4, 5, size, size + 1):
        block = [0] * count
        # Opposite ends of one diagonal arrive in different raster rows.
        x = min(diagonal, size - 1)
        y = diagonal - x
        block[size*y + x] = 3
        block[size*x + y] = -7
        emit(block)


def rank_groups(order, size):
    ranks = {position: rank for rank, position in enumerate(order)}
    groups = 0
    for start in range(0, size * size, 4):
        lane_ranks = [ranks[start+lane] for lane in range(4)]
        if lane_ranks != sorted(lane_ranks):
            raise ValueError("libaom scan ranks do not increase within a natural group")
        groups += 1
    return groups


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ("candidate", "output"):
        parser.add_argument(name, type=lambda path: Path(path).resolve())
    parser.add_argument("--libaom-source", required=True, type=lambda path: Path(path).resolve(strict=True))
    parser.add_argument("--verilator", default="verilator")
    args = parser.parse_args()

    base, preparation, _ = paired_sources(args.candidate)
    model = args.candidate / "model-project"
    source = sources(model)
    if (base != CONTROL or source != sources(args.candidate / "fit-project") or
            any(preparation[deck]["direct_files"][SCAN] != CONTROL_SCAN_SHA for deck in preparation)):
        raise ValueError("expected the exact bfeef5f3 fit and model scan sources")
    output = args.output
    output.mkdir(mode=0o700)
    staged = output / SCAN
    staged.parent.mkdir(parents=True)
    staged.write_bytes(source[SCAN])
    original = (model / SCAN).read_text()
    baseline = output / "av1_coeff_scan_control.sv"
    baseline.write_text(replace(original, "module av1_coeff_scan #(", "module av1_coeff_scan_control #("))
    bench = output / "av1_coeff_scan_tb.sv"
    bench.write_text(cycle_miter())

    scan_tables = args.libaom_source / "av1/common/scan.c"
    reference = run_path(str(SCAN_TESTS / "test_av1_coeff_scan.py"))
    tools = run_path(str(HAWKEYE / "tests/hevc-native-replay/replay.py"))
    tool = tools["resolve_tool"](args.verilator)
    environment = tools["verilator_environment"](tool)
    model_results = {}
    for size in (16, 32):
        order = reference["oracle"](scan_tables.read_text(), size)
        fixture = output / f"fixture-{size}.txt"
        with fixture.open("w") as writer:
            reference["vectors"](writer, size, order)
            append_blocks(writer, size, order)
        test = output / f"test-{size}" / bench.name
        test.parent.mkdir()
        test.write_text(replace(bench.read_text(), '        if (!$value$plusargs("VECTORS=%s", filename)) $fatal(1, "scan fixture required");',
                                f"        filename = {json.dumps(str(fixture))};"))
        result = simulation(tool, environment, output / f"model-{size}", "av1_coeff_scan_tb", size,
                            (staged, baseline, test), ("--binary", "--timing", "-Wno-BLKSEQ", "-Wno-TIMESCALEMOD"))
        if result["blocks"] != 14 or not result["coefficients"] or not result["stalled_cycles"] or not result["zero_levels"]:
            raise ValueError("incomplete coefficient, reverse-zero or stall coverage")
        model_results[size] = {**result, "libaom_monotonic_four_lane_groups": rank_groups(order, size),
                               "fixture_sha256": sha(fixture.read_bytes())}
    receipt = {"scope": "Exact q116 scan and cycle comparison with the routed bfeef5f3 source",
               "physical_hardware": False, "routed_timing": False, "control_base_id": base, "profile": PROFILE,
               "original_scan_sha256": CONTROL_SCAN_SHA, "candidate_scan_sha256": sha(source[SCAN]),
               "model_preparation_sha256": sha((model / "preparation.json").read_bytes()),
               "libaom_scan_table_sha256": sha(scan_tables.read_bytes()), "cycle_miter_sha256": sha(bench.read_bytes()),
               "results": model_results}
    (output / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
